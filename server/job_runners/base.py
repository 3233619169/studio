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

import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, Optional

from server.core.db import heartbeat_job, is_cancel_requested
from server.core.job_events import JobEventBuffer

HEARTBEAT_MIN_INTERVAL_SECONDS = 5.0


@dataclass
class JobContext:
    """Execution handle for one job (worker process or in-process test run)."""

    job_id: str
    payload: Dict[str, Any] = field(default_factory=dict)
    worker_id: str = "inline"
    db_path: Optional[str] = None
    job_type: str = ""
    project: Optional[str] = None
    ep: Optional[int] = None
    result: Optional[Dict[str, Any]] = None
    terminal_emitted: bool = False
    _buffer: Optional[JobEventBuffer] = None
    _last_beat: float = 0.0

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
        self.buffer.emit(event_type, payload, message=message)

    def emit_delta(self, event_type: str, text: str, **extra: Any) -> None:
        self.buffer.emit_delta(event_type, text, **extra)

    def progress(self, value: float, message: Optional[str] = None, **extra: Any) -> None:
        self.buffer.progress(value, message, **extra)

    def heartbeat(self, message: Optional[str] = None, force: bool = False) -> bool:
        """Row-only liveness beat (never writes an event, keeps task list cheap)."""
        now = time.time()
        if not force and now - self._last_beat < HEARTBEAT_MIN_INTERVAL_SECONDS:
            return False
        self._last_beat = now
        return heartbeat_job(self.job_id, message, db_path=self.db_path)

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
        return is_cancel_requested(self.job_id, db_path=self.db_path)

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
