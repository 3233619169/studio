# -*- coding: utf-8 -*-
"""Runner context and handler registry shared by the API and the worker.

Every long AI stage (script / assets / storyboard / plan / image) is executed by
one of these runners.  Runners never touch an HTTP response: they receive a
:class:`JobContext` and write every user-visible frame through
``ctx.emit`` / ``ctx.emit_delta`` / ``ctx.progress``, which land in
``job_events``.  A browser can therefore drop its connection at any moment and
re-attach later without killing (or double-charging) the paid model call.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, Iterator, Optional, Union

from server.core.db import (
    begin_external_call,
    finish_external_call,
    heartbeat_job,
    is_cancel_requested,
)
from server.core.job_events import JobEventBuffer

logger = logging.getLogger(__name__)

HEARTBEAT_MIN_INTERVAL_SECONDS = 5.0


class ExternalCallBlocked(RuntimeError):
    """A paid operation was not dispatched because its durable guard rejected it."""

    def __init__(self, info: Dict[str, Any]):
        self.info = dict(info)
        super().__init__(
            f"external_call_blocked: {info.get('reason') or 'blocked'} "
            f"(request_id={info.get('request_id') or '-'})"
        )


FailureStatus = Union[str, Callable[[BaseException], str]]


@asynccontextmanager
async def external_call_guard(
    ctx: "JobContext",
    call_key: str,
    *,
    failure_status: FailureStatus = "unknown",
) -> AsyncIterator[Optional[Dict[str, Any]]]:
    """Reserve, execute, and durably close one fenced provider operation."""
    if not ctx.fenced:
        # Explicit inline/admin compatibility path.  Worker execution always has
        # an epoch and therefore cannot take this branch.
        yield None
        return
    if ctx.external_call_uncertain or ctx.external_call_blocked:
        ctx.mark_external_call_blocked()
        raise ExternalCallBlocked(
            {"allowed": False, "reason": "prior_external_call_unresolved", "status": "unknown"}
        )
    record = begin_external_call(
        ctx.job_id,
        call_key,
        ctx.worker_id,
        int(ctx.lease_epoch),
        db_path=ctx.db_path,
    )
    if not record.get("allowed"):
        if record.get("status") in ("dispatched", "unknown"):
            ctx.mark_external_call_uncertain()
        ctx.mark_external_call_blocked()
        if record.get("reason") == "lease_lost":
            ctx.mark_lease_lost()
        raise ExternalCallBlocked(record)
    try:
        yield record
    except BaseException as exc:
        status = failure_status(exc) if callable(failure_status) else failure_status
        if status not in ("failed", "unknown"):
            status = "unknown"
        if status == "unknown":
            ctx.mark_external_call_uncertain()
        try:
            finish_external_call(
                ctx.job_id,
                call_key,
                ctx.worker_id,
                int(ctx.lease_epoch),
                status,
                db_path=ctx.db_path,
                error=(str(exc) or type(exc).__name__)[:2000],
            )
        except Exception:  # noqa: BLE001 - preserve the provider/cancel exception
            logger.exception("failed to persist external-call failure for %s", ctx.job_id)
        raise
    else:
        try:
            confirmed = finish_external_call(
                ctx.job_id,
                call_key,
                ctx.worker_id,
                int(ctx.lease_epoch),
                "succeeded",
                db_path=ctx.db_path,
            )
        except Exception as exc:  # noqa: BLE001 - do not use an unfenced result
            ctx.mark_external_call_uncertain()
            ctx.mark_external_call_blocked()
            raise ExternalCallBlocked(
                {"allowed": False, "reason": "durable_write_failed", "request_id": record.get("request_id")}
            ) from exc
        if not confirmed:
            ctx.mark_external_call_uncertain()
            ctx.mark_external_call_blocked()
            ctx.mark_lease_lost()
            raise ExternalCallBlocked(
                {"allowed": False, "reason": "lease_lost", "request_id": record.get("request_id")}
            )


@contextmanager
def external_call_guard_sync(
    ctx: "JobContext",
    call_key: str,
    *,
    failure_status: FailureStatus = "unknown",
) -> Iterator[Optional[Dict[str, Any]]]:
    """Synchronous counterpart used by ``run_agent_sync`` worker paths."""
    if not ctx.fenced:
        yield None
        return
    if ctx.external_call_uncertain or ctx.external_call_blocked:
        ctx.mark_external_call_blocked()
        raise ExternalCallBlocked(
            {"allowed": False, "reason": "prior_external_call_unresolved", "status": "unknown"}
        )
    record = begin_external_call(
        ctx.job_id,
        call_key,
        ctx.worker_id,
        int(ctx.lease_epoch),
        db_path=ctx.db_path,
    )
    if not record.get("allowed"):
        if record.get("status") in ("dispatched", "unknown"):
            ctx.mark_external_call_uncertain()
        ctx.mark_external_call_blocked()
        if record.get("reason") == "lease_lost":
            ctx.mark_lease_lost()
        raise ExternalCallBlocked(record)
    try:
        yield record
    except BaseException as exc:
        status = failure_status(exc) if callable(failure_status) else failure_status
        if status not in ("failed", "unknown"):
            status = "unknown"
        if status == "unknown":
            ctx.mark_external_call_uncertain()
        try:
            finish_external_call(
                ctx.job_id,
                call_key,
                ctx.worker_id,
                int(ctx.lease_epoch),
                status,
                db_path=ctx.db_path,
                error=(str(exc) or type(exc).__name__)[:2000],
            )
        except Exception:  # noqa: BLE001
            logger.exception("failed to persist external-call failure for %s", ctx.job_id)
        raise
    else:
        try:
            confirmed = finish_external_call(
                ctx.job_id,
                call_key,
                ctx.worker_id,
                int(ctx.lease_epoch),
                "succeeded",
                db_path=ctx.db_path,
            )
        except Exception as exc:  # noqa: BLE001 - do not use an unfenced result
            ctx.mark_external_call_uncertain()
            ctx.mark_external_call_blocked()
            raise ExternalCallBlocked(
                {"allowed": False, "reason": "durable_write_failed", "request_id": record.get("request_id")}
            ) from exc
        if not confirmed:
            ctx.mark_external_call_uncertain()
            ctx.mark_external_call_blocked()
            ctx.mark_lease_lost()
            raise ExternalCallBlocked(
                {"allowed": False, "reason": "lease_lost", "request_id": record.get("request_id")}
            )


_current_job_context: ContextVar[Optional["JobContext"]] = ContextVar(
    "studio_current_job_context", default=None
)


def current_job_context() -> Optional["JobContext"]:
    return _current_job_context.get()


@contextmanager
def activate_job_context(ctx: "JobContext") -> Iterator[None]:
    token = _current_job_context.set(ctx)
    try:
        yield
    finally:
        _current_job_context.reset(token)


@dataclass
class JobContext:
    """Execution handle for one job (worker process or in-process test run)."""

    job_id: str
    payload: Dict[str, Any] = field(default_factory=dict)
    worker_id: str = "inline"
    lease_epoch: Optional[int] = None
    db_path: Optional[str] = None
    job_type: str = ""
    project: Optional[str] = None
    ep: Optional[int] = None
    result: Optional[Dict[str, Any]] = None
    terminal_emitted: bool = False
    _buffer: Optional[JobEventBuffer] = None
    _last_beat: float = 0.0
    _lease_lost: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    _external_call_sequence: int = 0
    _external_call_uncertain: bool = False
    _external_call_blocked: bool = False

    @property
    def external_call_uncertain(self) -> bool:
        return self._external_call_uncertain

    @property
    def external_call_blocked(self) -> bool:
        return self._external_call_blocked

    def mark_external_call_uncertain(self) -> None:
        self._external_call_uncertain = True

    def mark_external_call_blocked(self) -> None:
        self._external_call_blocked = True

    @property
    def fenced(self) -> bool:
        return self.worker_id != "inline" and self.lease_epoch is not None

    @property
    def lease_lost(self) -> bool:
        return self._lease_lost.is_set()

    def mark_lease_lost(self) -> None:
        self._lease_lost.set()

    def next_call_key(self, provider: str, stage: str, identity: str = "") -> str:
        """Stable per execution sequence, unique across repeated identical prompts."""
        self._external_call_sequence += 1
        digest = hashlib.sha256(str(identity).encode("utf-8")).hexdigest()[:20]
        return f"{provider}:{stage}:{digest}:{self._external_call_sequence}"

    @property
    def buffer(self) -> JobEventBuffer:
        if self._buffer is None:
            self._buffer = JobEventBuffer(
                self.job_id,
                job_type=self.job_type or self.payload.get("handler", ""),
                project=self.project,
                ep=self.ep,
                db_path=self.db_path,
            )
        return self._buffer

    # -- events ------------------------------------------------------------

    def emit(self, event_type: str, payload: Optional[Dict[str, Any]] = None,
             message: Optional[str] = None) -> None:
        if self.lease_lost:
            return
        self.buffer.emit(event_type, payload, message=message)

    def emit_delta(self, event_type: str, text: str, **extra: Any) -> None:
        if self.lease_lost:
            return
        self.buffer.emit_delta(event_type, text, **extra)

    def progress(self, value: float, message: Optional[str] = None, **extra: Any) -> None:
        if self.lease_lost:
            return
        self.buffer.progress(value, message, **extra)

    def heartbeat(self, message: Optional[str] = None, force: bool = False) -> bool:
        """Row-only liveness beat (never writes an event, keeps task list cheap)."""
        now = time.time()
        if not force and now - self._last_beat < HEARTBEAT_MIN_INTERVAL_SECONDS:
            return False
        self._last_beat = now
        if self.fenced:
            ok = heartbeat_job(
                self.job_id,
                message,
                db_path=self.db_path,
                lease_owner=self.worker_id,
                lease_epoch=int(self.lease_epoch),
            )
        else:
            ok = heartbeat_job(self.job_id, message, db_path=self.db_path)
        if not ok:
            self.mark_lease_lost()
        return ok

    def external_call(
        self,
        call_key: str,
        *,
        failure_status: FailureStatus = "unknown",
    ) -> Any:
        """Async guard for image/video/other paid provider integrations."""
        return external_call_guard(self, call_key, failure_status=failure_status)

    def external_call_sync(
        self,
        call_key: str,
        *,
        failure_status: FailureStatus = "unknown",
    ) -> Any:
        return external_call_guard_sync(self, call_key, failure_status=failure_status)

    # -- terminal frames ---------------------------------------------------

    def finish(self, payload: Dict[str, Any], message: Optional[str] = None,
               result: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Emit exactly one ``done`` frame and hand the ledger result back."""
        self.result = dict(result if result is not None else payload)
        self.emit("done", payload, message=message)
        self.terminal_emitted = True
        return self.result

    def fail(self, error: str, stage: str = "", **extra: Any) -> Dict[str, Any]:
        """Emit exactly one ``error`` frame（终态 failed，由 worker 落库）。"""
        payload: Dict[str, Any] = {"ok": False, "error": error, "stage": stage}
        payload.update(extra)
        self.result = dict(payload)
        self.emit("error", payload, message=error)
        self.terminal_emitted = True
        return self.result

    def cancel_with(self, payload: Optional[Dict[str, Any]] = None,
                    message: str = "任务已被用户取消") -> Dict[str, Any]:
        """Emit one ``cancelled`` frame carrying whatever partial artifact exists."""
        body = dict(payload or {})
        body.setdefault("cancelled", True)
        body.setdefault("ok", False)
        self.result = body
        self.emit("cancelled", body, message=message)
        self.terminal_emitted = True
        return self.result

    # -- control -----------------------------------------------------------

    def set_result(self, result: Dict[str, Any]) -> None:
        self.result = result

    @property
    def cancelled(self) -> bool:
        return self.lease_lost or is_cancel_requested(self.job_id, db_path=self.db_path)

    def close(self) -> None:
        if self._buffer is not None:
            self._buffer.close()


Handler = Callable[[JobContext], Awaitable[Dict[str, Any]]]
HANDLERS: Dict[str, Handler] = {}


def register_handler(name: str) -> Callable[[Handler], Handler]:
    def decorator(func: Handler) -> Handler:
        HANDLERS[name] = func
        return func

    return decorator
