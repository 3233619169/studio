# -*- coding: utf-8 -*-
"""Out-of-process job worker with a category-aware concurrency pool.

The API process only writes a job row and returns.  This worker claims a job
with a lease, runs a registered runner, streams its frames into ``job_events``
and renews the lease while it runs.  If the process dies the lease expires and
the reaper either requeues a safe job or fails a paid one (``max_attempts=1``)
so a crash can never silently charge twice.

Scheduling pools keep one slow LLM job from starving image or video work:

===========  ==============================  =======
pool          env                             default
===========  ==============================  =======
llm           STUDIO_WORKER_LLM_CONCURRENCY     2
image         STUDIO_WORKER_IMAGE_CONCURRENCY   3
video         STUDIO_WORKER_VIDEO_CONCURRENCY   2
default       STUDIO_WORKER_DEFAULT_CONCURRENCY 4
===========  ==============================  =======
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import socket
import time
import uuid
from typing import Any, Dict, Optional

from server import worker_supervisor
from server.core.db import (
    cancel_job_record,
    claim_job,
    complete_job,
    fail_job,
    heartbeat_lease,
    is_cancel_requested,
    release_lease,
    upsert_worker_heartbeat,
)
from server.job_runners import HANDLERS, JobContext, activate_job_context, register_handler

logger = logging.getLogger("studio.worker")

LEASE_SECONDS = float(os.environ.get("STUDIO_WORKER_LEASE_SECONDS", "60"))
HEARTBEAT_SECONDS = max(5.0, LEASE_SECONDS / 3)
CANCEL_POLL_SECONDS = 0.5
WORKER_HEARTBEAT_SECONDS = 5.0
POOL_NAMES = ("llm", "image", "video", "default")


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, str(default))))
    except ValueError:
        return default


def _pool_limits() -> Dict[str, int]:
    return {
        "llm": _env_int("STUDIO_WORKER_LLM_CONCURRENCY", 2),
        "image": _env_int("STUDIO_WORKER_IMAGE_CONCURRENCY", 3),
        "video": _env_int("STUDIO_WORKER_VIDEO_CONCURRENCY", 2),
        "default": _env_int("STUDIO_WORKER_DEFAULT_CONCURRENCY", 4),
    }


# ---------------------------------------------------------------------------
# Built-in maintenance handlers
# ---------------------------------------------------------------------------


@register_handler("system.echo")
async def _echo(ctx: JobContext) -> Dict[str, Any]:
    ctx.progress(0.5, "回显中")
    await asyncio.sleep(0)
    return {"echo": ctx.payload.get("value"), "worker": ctx.worker_id}


@register_handler("maintenance.cleanup")
async def _cleanup(ctx: JobContext) -> Dict[str, Any]:
    from server.core.db import clear_finished_jobs

    removed = clear_finished_jobs(db_path=ctx.db_path)
    return {"removed": removed}


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


async def _lease_heartbeat(
    ctx: JobContext,
    stop: asyncio.Event,
    handler_task: asyncio.Task[Any],
) -> None:
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=HEARTBEAT_SECONDS)
        except asyncio.TimeoutError:
            try:
                owned = heartbeat_lease(
                    ctx.job_id,
                    ctx.worker_id,
                    LEASE_SECONDS,
                    db_path=ctx.db_path,
                    lease_epoch=int(ctx.lease_epoch),
                )
            except Exception:  # noqa: BLE001 - fail closed before more side effects
                logger.exception("lease heartbeat failed for %s", ctx.job_id)
                owned = False
            if not owned:
                ctx.mark_lease_lost()
                logger.warning("lease lost for %s; cancelling handler", ctx.job_id)
                handler_task.cancel()
                return


async def _cancel_watcher(ctx: JobContext, handler_task: asyncio.Task[Any]) -> None:
    """Cooperative stop: DB cancellation and lease loss both interrupt the handler."""
    while not handler_task.done():
        await asyncio.sleep(CANCEL_POLL_SECONDS)
        if ctx.lease_lost:
            handler_task.cancel()
            return
        try:
            if is_cancel_requested(ctx.job_id, db_path=ctx.db_path):
                handler_task.cancel()
                return
        except Exception:  # noqa: BLE001 - a transient DB error must not stop watching
            continue


async def execute_job(job: Dict[str, Any], worker_id: str, db_path: Optional[str] = None) -> bool:
    job_id = job["id"]
    payload = job.get("payload") or {}
    if isinstance(payload, str):
        import json

        try:
            payload = json.loads(payload)
        except Exception:
            payload = {}

    # ``run_once``/pool pass an already claimed row.  Direct in-process callers
    # are brought through the same claim CAS instead of receiving an unfenced
    # execution path.
    if not (
        job.get("status") == "running"
        and job.get("lease_owner") == worker_id
        and job.get("lease_epoch") is not None
    ):
        claimed = claim_job(
            worker_id,
            LEASE_SECONDS,
            db_path=db_path,
            only_job_id=job_id,
        )
        if not claimed:
            return False
        job = claimed

    lease_epoch = int(job.get("lease_epoch") or 0)
    handler_name = payload.get("handler") or job.get("type")
    handler = HANDLERS.get(handler_name) if handler_name else None
    fence = {
        "lease_owner": worker_id,
        "lease_epoch": lease_epoch,
        "db_path": db_path,
    }
    if not handler:
        fail_job(
            job_id,
            f"未注册的任务处理器: {handler_name!r}",
            "任务无法执行：缺少 handler",
            **fence,
        )
        return False

    ctx = JobContext(
        job_id=job_id,
        worker_id=worker_id,
        lease_epoch=lease_epoch,
        payload=payload,
        db_path=db_path,
        job_type=str(job.get("type") or handler_name),
        project=job.get("project"),
        ep=job.get("ep"),
    )
    if not heartbeat_lease(
        job_id,
        worker_id,
        LEASE_SECONDS,
        db_path=db_path,
        lease_epoch=lease_epoch,
    ):
        ctx.mark_lease_lost()
        return False

    # 留痕上下文：任务内所有 LLM 调用归档到 <trace_root>/<job_id>/ 目录。
    trace_token: Any = None
    try:
        from studio_core import llm_trace
    except Exception:  # pragma: no cover - trace is optional
        llm_trace = None  # type: ignore[assignment]
    if llm_trace is not None:
        try:
            trace_token = llm_trace.set_context(job_id=job_id)
        except Exception:
            trace_token = None

    stop = asyncio.Event()
    with activate_job_context(ctx):
        handler_task = asyncio.create_task(handler(ctx))
        beat = asyncio.create_task(_lease_heartbeat(ctx, stop, handler_task))
        watcher = asyncio.create_task(_cancel_watcher(ctx, handler_task))

        async def cleanup() -> None:
            stop.set()
            watcher.cancel()
            await asyncio.gather(beat, watcher, return_exceptions=True)
            ctx.close()

        try:
            result = await handler_task
            if ctx.lease_lost:
                await cleanup()
                return False
            if ctx.external_call_uncertain:
                await cleanup()
                return bool(fail_job(
                    job_id,
                    "external_call.unknown: 付费调用结果不确定，已停止后续调用，请人工对账",
                    "任务待人工对账",
                    emit_event=True,
                    **fence,
                ))
            if ctx.external_call_blocked:
                await cleanup()
                return bool(fail_job(
                    job_id,
                    "external_call.blocked: 重复或失效的付费调用已拦截",
                    "任务未继续执行",
                    emit_event=not ctx.terminal_emitted,
                    **fence,
                ))
            if ctx.cancelled:
                await cleanup()
                return bool(cancel_job_record(job_id, "任务被用户主动取消", **fence))
            ok = not (isinstance(result, dict) and result.get("ok") is False)
            if not ok:
                body = result if isinstance(result, dict) else {}
                err = str(body.get("error") or "任务内部报告失败")
                if not ctx.terminal_emitted:
                    ctx.emit(
                        "error",
                        {"ok": False, "error": err, "stage": body.get("stage") or ""},
                        message=err,
                    )
                await cleanup()
                return bool(fail_job(job_id, err, "任务执行失败", emit_event=False, **fence))
            await cleanup()
            return bool(complete_job(
                job_id,
                result,
                "任务执行完成",
                emit_event=not ctx.terminal_emitted,
                **fence,
            ))
        except asyncio.CancelledError:
            await cleanup()
            if ctx.lease_lost:
                logger.warning("handler for %s stopped after lease loss", job_id)
                return False
            return bool(cancel_job_record(job_id, "任务被取消", **fence))
        except Exception as exc:
            logger.exception("job %s failed", job_id)
            error = (
                "external_call.unknown: 付费调用结果不确定，已停止后续调用，请人工对账"
                if ctx.external_call_uncertain
                else str(exc) or type(exc).__name__
            )
            try:
                if not ctx.terminal_emitted:
                    ctx.emit(
                        "error",
                        {"ok": False, "error": error, "stage": ""},
                        message=error,
                    )
                await cleanup()
            except Exception:  # noqa: BLE001 - never mask the original failure
                pass
            return bool(fail_job(
                job_id,
                error,
                "任务执行失败",
                emit_event=False,
                **fence,
            ))
        finally:
            stop.set()
            if trace_token is not None and llm_trace is not None:
                try:
                    llm_trace.reset_context(trace_token)
                except Exception:
                    pass


async def run_once(worker_id: str, db_path: Optional[str] = None) -> bool:
    job = claim_job(worker_id, LEASE_SECONDS, db_path=db_path)
    if not job:
        return False
    try:
        await execute_job(job, worker_id, db_path=db_path)
    finally:
        # The completion path clears the lease; release is a no-op then.
        release_lease(
            job["id"],
            worker_id,
            lease_epoch=int(job.get("lease_epoch") or 0),
            requeue=False,
            db_path=db_path,
        )
    return True


async def _run_claimed(job: Dict[str, Any], worker_id: str, db_path: Optional[str]) -> None:
    try:
        await execute_job(job, worker_id, db_path=db_path)
    finally:
        release_lease(
            job["id"],
            worker_id,
            lease_epoch=int(job.get("lease_epoch") or 0),
            requeue=False,
            db_path=db_path,
        )


def _install_stop_handlers(loop: asyncio.AbstractEventLoop, stop: asyncio.Event) -> None:
    """把「要求我停」的三种入口统一收束到 stop 事件。

    Windows 上 ``loop.add_signal_handler`` 不可用（NotImplementedError），
    ``os.kill(SIGTERM)`` 又会被翻译成 TerminateProcess；唯一能用的优雅入口
    是控制台 CTRL_BREAK（``signal.SIGBREAK``）。既然事件循环跑在主线程，
    信号处理器只做 ``call_soon_threadsafe``，不在处理器里跑业务逻辑。
    """
    candidates = [signal.SIGINT, signal.SIGTERM]
    sigbreak = getattr(signal, "SIGBREAK", None)
    if sigbreak is not None:
        candidates.append(sigbreak)
    for sig in candidates:
        try:
            loop.add_signal_handler(sig, stop.set)
            continue
        except (NotImplementedError, RuntimeError, ValueError):
            pass
        try:
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
        except (OSError, ValueError, RuntimeError):
            continue


async def run_pool(
    worker_id: str,
    poll_interval: float = 1.0,
    db_path: Optional[str] = None,
    limits: Optional[Dict[str, int]] = None,
    stop_event: Optional[asyncio.Event] = None,
) -> None:
    """Concurrent scheduling loop; one asyncio task per claimed job."""
    limits = limits or _pool_limits()
    total_slots = sum(limits.values())
    in_flight: Dict[str, asyncio.Task[Any]] = {}
    kinds: Dict[str, str] = {}
    stop = stop_event or asyncio.Event()
    loop = asyncio.get_running_loop()
    _install_stop_handlers(loop, stop)

    logger.info("worker %s started (pools=%s)", worker_id, limits)
    last_worker_beat = 0.0
    while not stop.is_set():
        now = time.time()
        if now - last_worker_beat >= WORKER_HEARTBEAT_SECONDS:
            last_worker_beat = now
            try:
                upsert_worker_heartbeat(
                    worker_id,
                    pid=os.getpid(),
                    hostname=socket.gethostname(),
                    concurrency=total_slots,
                    active_count=len(in_flight),
                    db_path=db_path,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("worker heartbeat failed: %s", exc)

        # Drop finished tasks and free their slots.
        for job_id, task in list(in_flight.items()):
            if task.done():
                in_flight.pop(job_id, None)
                kinds.pop(job_id, None)

        restart_requested = worker_supervisor.worker_restart_requested(worker_id)
        if restart_requested and not in_flight:
            logger.info("worker %s restart requested", worker_id)
            break

        for kind, limit in limits.items():
            if restart_requested:
                break
            active = sum(1 for value in kinds.values() if value == kind)
            while active < limit:
                job = claim_job(worker_id, LEASE_SECONDS, db_path=db_path, kinds=[kind])
                if not job:
                    break
                task = asyncio.create_task(_run_claimed(job, worker_id, db_path))
                in_flight[job["id"]] = task
                kinds[job["id"]] = kind
                active += 1

        if not in_flight:
            try:
                await asyncio.wait_for(stop.wait(), timeout=poll_interval)
            except asyncio.TimeoutError:
                pass
        else:
            await asyncio.sleep(0.2)

    if in_flight:
        logger.info("worker %s draining %d running jobs", worker_id, len(in_flight))
        await asyncio.gather(*in_flight.values(), return_exceptions=True)
    logger.info("worker %s stopped", worker_id)


async def run_forever(worker_id: str, poll_interval: float = 1.0, db_path: Optional[str] = None) -> None:
    """Backward-compatible name for the pool scheduler."""
    await run_pool(worker_id, poll_interval=poll_interval, db_path=db_path)


def _default_worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Novel Short Drama job worker")
    parser.add_argument("--once", action="store_true", help="claim and run at most one job")
    parser.add_argument("--poll", type=float, default=1.0)
    parser.add_argument("--db", default=None, help="override SQLite path (tests)")
    parser.add_argument("--worker-id", default=None)
    parser.add_argument("--concurrency", type=int, default=None,
                        help="total slot budget across pools (informational)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    worker_id = args.worker_id or _default_worker_id()
    if args.once:
        ok = asyncio.run(run_once(worker_id, db_path=args.db))
        return 0 if ok else 1
    asyncio.run(run_forever(worker_id, poll_interval=args.poll, db_path=args.db))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
