# -*- coding: utf-8 -*-
"""Job event write buffer (durable SSE, phase 1).

Streaming a 2 000-chunk script straight into ``job_events`` means 2 000 SQLite
WAL transactions.  This buffer merges consecutive ``text`` / ``thinking`` deltas
(150 ms window or 120 characters, whichever comes first) and flushes the queue
before every control frame, so replay order stays exactly
``delta … delta → stage/progress → done/error``.

The buffer is synchronous on purpose: the whole repository layer is sync
SQLAlchemy, and a batched WAL write costs ~1 ms.  Runners are async but call
``emit()`` without awaiting a thread hop, which keeps event order deterministic.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional

from server.core.db import append_job_events, update_job_progress

DELTA_EVENT_TYPES = ("text", "thinking")


class JobEventBuffer:
    """Merge high-frequency deltas, flush control frames in strict order.

    窗口语义（150ms / 120 字符，先到先刷）：
    - ``_window_opened_at`` 追踪「缓冲区从空变为非空」的时刻，而不是上次 flush
      的时刻——长思考停顿前的不足 120 字尾帧不会滞留内存等下一次事件；
    - 存在运行中的 asyncio loop 时注册一次性 ``call_later`` 尾帧刷盘定时器，
      模型停止吐字后尾帧也会自动落库；无 loop 的同步调用（单测 / 线程内联）
      完全兼容，行为与旧版一致。
    """

    def __init__(
        self,
        job_id: str,
        *,
        job_type: str = "",
        project: Optional[str] = None,
        ep: Optional[int] = None,
        db_path: Optional[str] = None,
        flush_interval_ms: int = 150,
        max_chars: int = 120,
    ) -> None:
        self.job_id = job_id
        self.job_type = job_type
        self.project = project
        self.ep = ep
        self.db_path = db_path
        self.flush_interval_ms = max(1, int(flush_interval_ms))
        self.max_chars = max(1, int(max_chars))
        self._seq = 0
        self._delta_type: Optional[str] = None
        self._delta_text: List[str] = []
        self._delta_extra: Dict[str, Any] = {}
        self._delta_chars = 0
        self._window_opened_at: Optional[float] = None
        self._flush_timer: Optional[asyncio.TimerHandle] = None

    # -- wire envelope -----------------------------------------------------

    def _envelope(self, event_type: str, payload: Optional[Dict[str, Any]], message: Optional[str]) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "job_id": self.job_id,
            "seq": self._seq,
            "event": event_type,
            "job_type": self.job_type,
            "project": self.project,
            "ep": self.ep,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
        }
        if message:
            data.setdefault("message", message)
        if payload:
            data.update(payload)
        self._seq += 1
        return data

    # -- timer -------------------------------------------------------------

    def _arm_flush_timer(self) -> None:
        """注册一次性尾帧刷盘定时器；没有运行中的 loop（同步单测）时静默跳过。"""
        if self._flush_timer is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._flush_timer = loop.call_later(
            self.flush_interval_ms / 1000.0, self._on_timer_flush
        )

    def _on_timer_flush(self) -> None:
        self._flush_timer = None
        self.flush()

    # -- deltas ------------------------------------------------------------

    def emit_delta(self, event_type: str, text: str, **extra: Any) -> None:
        """Append a ``text``/``thinking`` increment; flush when the window closes."""
        if not text:
            return
        if event_type not in DELTA_EVENT_TYPES:
            raise ValueError(f"emit_delta 只接受 {DELTA_EVENT_TYPES}，收到 {event_type!r}")
        if self._delta_type != event_type:
            self.flush()
            self._delta_type = event_type
            self._delta_text = []
            self._delta_chars = 0
        if self._window_opened_at is None:
            # 缓冲区由空变为非空：窗口计时从此刻起算，并挂一次性尾帧定时器
            self._window_opened_at = time.time()
            self._arm_flush_timer()
        self._delta_text.append(text)
        self._delta_chars += len(text)
        if extra:
            # Deltas are merged text-only frames on the wire; per-chunk metadata
            # (stage/chapter) is identical across the merge window by contract.
            self._delta_extra.update(extra)
        if self._delta_chars >= self.max_chars or (
            (time.time() - self._window_opened_at) * 1000 >= self.flush_interval_ms
        ):
            self.flush()

    # -- control frames ----------------------------------------------------

    def emit(
        self,
        event_type: str,
        payload: Optional[Dict[str, Any]] = None,
        *,
        message: Optional[str] = None,
    ) -> int:
        """Write a control event after draining pending deltas (strict order)."""
        self.flush()
        data = self._envelope(event_type, payload, message)
        append_job_events(
            self.job_id,
            [(event_type, message, data)],
            db_path=self.db_path,
        )
        return self._seq

    def progress(self, value: float, message: Optional[str] = None, **extra: Any) -> None:
        """Update ``jobs.progress`` and emit one ``progress`` frame."""
        self.flush()
        try:
            update_job_progress(self.job_id, value, message, db_path=self.db_path, emit_event=False)
        except Exception:
            # Progress is advisory; the artifact and terminal state are the truth.
            pass
        data: Dict[str, Any] = {"progress": max(0.0, min(1.0, float(value)))}
        data.update(extra)
        self.emit("progress", data, message=message)

    # -- flush -------------------------------------------------------------

    def flush(self) -> None:
        # 无论是否提前返回都要收掉窗口与定时器：控制帧、字符上限触发或 close
        # 之后，窗口必须从零重开，悬挂的 timer handle 不允许再触发旧缓冲。
        if self._flush_timer is not None:
            self._flush_timer.cancel()
            self._flush_timer = None
        self._window_opened_at = None
        if not self._delta_text or self._delta_type is None:
            return
        event_type = self._delta_type
        text = "".join(self._delta_text)
        payload: Dict[str, Any] = {"text": text}
        payload.update(self._delta_extra)
        self._delta_text = []
        self._delta_chars = 0
        self._delta_type = None
        self._delta_extra = {}
        data = self._envelope(event_type, payload, None)
        append_job_events(
            self.job_id,
            [(event_type, None, data)],
            db_path=self.db_path,
        )

    def close(self) -> None:
        self.flush()
