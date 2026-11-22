# -*- coding: utf-8 -*-
"""Out-of-process job worker.

The API process only writes a job row and returns.  This worker claims a job
with a short lease, executes a registered handler and renews the lease while it
runs.  If the process dies the lease expires and another worker can reclaim the
job, which is the crash-recovery property the old in-process threads lacked.

Handlers are registered by name in ``HANDLERS``.  They receive the decoded
payload plus a small context object and return a JSON-serialisable dict.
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
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional

from server.core.db import (
    claim_job,
    complete_job,
    fail_job,
    get_job,
    heartbeat_lease,
    is_cancel_requested,
    release_lease,
    update_job_progress,
)

logger = logging.getLogger("studio.worker")

LEASE_SECONDS = float(os.environ.get("STUDIO_WORKER_LEASE_SECONDS", "60"))
HEARTBEAT_SECONDS = max(5.0, LEASE_SECONDS / 3)


@dataclass
class JobContext:
    job_id: str
    worker_id: str
    payload: Dict[str, Any]
    db_path: Optional[str] = None

    @property
    def cancelled(self) -> bool:
        return is_cancel_requested(self.job_id, db_path=self.db_path)

    def progress(self, value: float, message: Optional[str] = None) -> None:
        update_job_progress(self.job_id, value, message, db_path=self.db_path)


Handler = Callable[[JobContext], Awaitable[Dict[str, Any]]]
HANDLERS: Dict[str, Handler] = {}


def register_handler(name: str) -> Callable[[Handler], Handler]:
    def decorator(func: Handler) -> Handler:
        HANDLERS[name] = func
        return func

    return decorator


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


async def _lease_heartbeat(ctx: JobContext, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=HEARTBEAT_SECONDS)
        except asyncio.TimeoutError:
            if not heartbeat_lease(ctx.job_id, ctx.worker_id, LEASE_SECONDS, db_path=ctx.db_path):
                logger.warning("lease lost for %s", ctx.job_id)
                return


async def execute_job(job: Dict[str, Any], worker_id: str, db_path: Optional[str] = None) -> bool:
    job_id = job["id"]
    payload = job.get("payload") or {}
    if isinstance(payload, str):
        import json

        try:
            payload = json.loads(payload)
        except Exception:
            payload = {}
    handler_name = payload.get("handler")
    handler = HANDLERS.get(handler_name) if handler_name else None
    if not handler:
        fail_job(
            job_id,
            f"未注册的任务处理器: {handler_name!r}",
            "任务无法执行：缺少 handler",
            db_path=db_path,
        )
        return False

    ctx = JobContext(job_id=job_id, worker_id=worker_id, payload=payload, db_path=db_path)
    stop = asyncio.Event()
    beat = asyncio.create_task(_lease_heartbeat(ctx, stop))
    try:
        result = await handler(ctx)
        stop.set()
        await beat
        if ctx.cancelled:
            from server.core.db import cancel_job_record

            cancel_job_record(job_id, "任务被用户主动取消", db_path=db_path)
            return True
        complete_job(job_id, result, "任务执行完成", db_path=db_path)
        return True
    except asyncio.CancelledError:
        stop.set()
        await beat
        from server.core.db import cancel_job_record

        cancel_job_record(job_id, "任务被取消", db_path=db_path)
        raise
    except Exception as exc:
        stop.set()
        await beat
        logger.exception("job %s failed", job_id)
        fail_job(job_id, str(exc) or type(exc).__name__, "任务执行失败", db_path=db_path)
        return False
    finally:
        stop.set()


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


async def run_forever(worker_id: str, poll_interval: float = 1.0, db_path: Optional[str] = None) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass

    logger.info("worker %s started", worker_id)
    while not stop.is_set():
        did_work = await run_once(worker_id, db_path=db_path)
        if not did_work:
            try:
                await asyncio.wait_for(stop.wait(), timeout=poll_interval)
            except asyncio.TimeoutError:
                pass
    logger.info("worker %s stopped", worker_id)


def _default_worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Novel Short Drama job worker")
    parser.add_argument("--once", action="store_true", help="claim and run at most one job")
    parser.add_argument("--poll", type=float, default=1.0)
    parser.add_argument("--db", default=None, help="override SQLite path (tests)")
    parser.add_argument("--worker-id", default=None)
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
