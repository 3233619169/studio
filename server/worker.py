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
from server.job_runners import HANDLERS, JobContext, register_handler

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


async def _lease_heartbeat(ctx: JobContext, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=HEARTBEAT_SECONDS)
        except asyncio.TimeoutError:
            if not heartbeat_lease(ctx.job_id, ctx.worker_id, LEASE_SECONDS, db_path=ctx.db_path):
                logger.warning("lease lost for %s", ctx.job_id)
                return


async def _cancel_watcher(ctx: JobContext, handler_task: asyncio.Task[Any]) -> None:
    """Cooperative stop: the DB flag flips within 0.5 s of the user's click."""
    while not handler_task.done():
        await asyncio.sleep(CANCEL_POLL_SECONDS)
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
    handler_name = payload.get("handler") or job.get("type")
    handler = HANDLERS.get(handler_name) if handler_name else None
    if not handler:
        fail_job(
            job_id,
            f"未注册的任务处理器: {handler_name!r}",
            "任务无法执行：缺少 handler",
            db_path=db_path,
        )
        return False

    ctx = JobContext(
        job_id=job_id,
        worker_id=worker_id,
        payload=payload,
        db_path=db_path,
        job_type=str(job.get("type") or handler_name),
        project=job.get("project"),
        ep=job.get("ep"),
    )
    stop = asyncio.Event()

    # 留痕上下文：任务内所有 LLM 调用归档到 <trace_root>/<job_id>/ 目录，
    # finally 配对复位。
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

    beat = asyncio.create_task(_lease_heartbeat(ctx, stop))
    handler_task = asyncio.create_task(handler(ctx))
    watcher = asyncio.create_task(_cancel_watcher(ctx, handler_task))

    try:
        result = await handler_task
        stop.set()
        await beat
        watcher.cancel()
        ctx.close()
        if ctx.cancelled:
            cancel_job_record(job_id, "任务被用户主动取消", db_path=db_path)
            return True
        ok = not (isinstance(result, dict) and result.get("ok") is False)
        if not ok:
            err = str((result or {}).get("error") or "任务内部报告失败")
            if not ctx.terminal_emitted:
                ctx.emit("error", {"ok": False, "error": err, "stage": result.get("stage") or ""},
                         message=err)
            fail_job(job_id, err, "任务执行失败", db_path=db_path, emit_event=False)
            return False
        complete_job(
            job_id, result, "任务执行完成", db_path=db_path,
            emit_event=not ctx.terminal_emitted,
        )
        return True
    except asyncio.CancelledError:
        stop.set()
        await beat
        watcher.cancel()
        ctx.close()
        cancel_job_record(job_id, "任务被取消", db_path=db_path)
        return True
    except Exception as exc:
        stop.set()
        await beat
        watcher.cancel()
        logger.exception("job %s failed", job_id)
        try:
            ctx.close()
            if not ctx.terminal_emitted:
                ctx.emit("error", {"ok": False, "error": str(exc) or type(exc).__name__, "stage": ""},
                         message=str(exc) or type(exc).__name__)
        except Exception:  # noqa: BLE001 - never mask the original failure
            pass
        fail_job(job_id, str(exc) or type(exc).__name__, "任务执行失败", db_path=db_path, emit_event=False)
        return False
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
        release_lease(job["id"], worker_id, requeue=False, db_path=db_path)
    return True


async def _run_claimed(job: Dict[str, Any], worker_id: str, db_path: Optional[str]) -> None:
    try:
        await execute_job(job, worker_id, db_path=db_path)
    finally:
        release_lease(job["id"], worker_id, requeue=False, db_path=db_path)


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
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass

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
