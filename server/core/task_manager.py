# -*- coding: utf-8 -*-
"""server/core/task_manager.py — 异步后台任务生命周期与事件调度器。

连接 SQLite 持久层与 FastAPI 异步运行时：
- 独立后台守护线程运行专用事件循环，保障长任务不随单个 HTTP 请求断开而中断
- 进程内协程任务注册表，提供主动取消 (Cancellation) 能力
- 基于 SQLite WAL 增量事件流，提供崩溃可恢复的 SSE 实时推送
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import logging
import threading
import time
from typing import Any, AsyncGenerator, Awaitable, Callable, Dict, List, Optional

from server.core.db import (
    cancel_job_record,
    complete_job,
    create_job,
    fail_job,
    get_job,
    heartbeat_job,
    list_job_events,
    set_job_running,
    update_job_progress,
)

logger = logging.getLogger("studio.task_manager")

# 流式心跳的最小间隔（秒）：节流让流式循环里每个 chunk 都能放心调 heartbeat
HEARTBEAT_MIN_INTERVAL_SECONDS = 5.0


class TaskContext:
    """任务执行上下文句柄，提供进度上报、取消判断与执行结果挂载。"""

    def __init__(self, job_id: str, tm: TaskManager):
        self.job_id = job_id
        self.tm = tm
        self.result: Optional[Dict[str, Any]] = None
        self._last_beat = 0.0

    async def report_progress(self, progress: float, message: Optional[str] = None) -> None:
        await self.tm.report_progress(self.job_id, progress, message)

    async def heartbeat(self, message: Optional[str] = None, force: bool = False) -> bool:
        """流式生成心跳：节流刷新台账更新时间，让任务中心知道「模型还在吐字」。

        流式循环里每个 chunk 都可以调：距上次成功心跳不足
        HEARTBEAT_MIN_INTERVAL_SECONDS 时是零成本空操作，不会刷爆事件流。
        ``force=True`` 绕过节流（状态转换类消息不许被吞，如溢出重发 notice）。"""
        return self.heartbeat_sync(message, force=force)

    def heartbeat_sync(self, message: Optional[str] = None, force: bool = False) -> bool:
        """同步版心跳：节流逻辑同 heartbeat。供 on_activity 回调等非 async 上下文调用。"""
        now = time.time()
        if not force and now - self._last_beat < HEARTBEAT_MIN_INTERVAL_SECONDS:
            return False
        self._last_beat = now
        return heartbeat_job(self.job_id, message)

    def is_cancelled(self) -> bool:
        return self.tm.is_cancelled(self.job_id)

    def set_result(self, result: Dict[str, Any]) -> None:
        self.result = result


class TaskManager:
    """全局单例任务调度器。"""

    def __init__(self) -> None:
        self._active_tasks: Dict[str, asyncio.Task[Any]] = {}
        self._cancel_flags: Dict[str, bool] = {}
        self._lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._worker_thread: Optional[threading.Thread] = None

    @asynccontextmanager
    async def track_context(
        self,
        job_type: str,
        title: str,
        detail: str = "",
        project: Optional[str] = None,
        ep: Optional[int] = None,
        segment_id: Optional[int] = None,
        kind: str = "llm",
        model: Optional[str] = None,
        payload: Optional[Dict[str, Any]] = None,
    ):
        """【2026 统一任务生命周期总线】异步上下文管理器：
        
        在当前请求协程中自动注册、跟踪、上报并完结任务。
        解决大模型/生图等长请求在任务中心不可见、无法中断、无法追踪的痛点。
        """
        combined_payload = dict(payload or {})
        combined_payload.update({
            "kind": kind,
            "title": title,
            "detail": detail,
            "model": model or "default",
        })

        job = create_job(
            job_type=job_type,
            project=project,
            ep=ep,
            segment_id=segment_id,
            payload=combined_payload,
            message=title,
        )
        job_id = job["id"]
        set_job_running(job_id, f"{title} 执行中...")

        curr_task = asyncio.current_task()
        with self._lock:
            self._cancel_flags[job_id] = False
            if curr_task:
                self._active_tasks[job_id] = curr_task

        ctx = TaskContext(job_id, self)
        try:
            yield ctx
            if self.is_cancelled(job_id):
                cancel_job_record(job_id, "任务被用户主动取消")
            else:
                complete_job(job_id, ctx.result or {}, f"{title} 完成")
        except asyncio.CancelledError:
            logger.info("任务 %s 被用户主动取消", job_id)
            cancel_job_record(job_id, "任务被用户主动取消")
            raise
        except Exception as e:
            logger.exception("任务 %s 异常中断: %s", job_id, e)
            err_msg = str(e) or type(e).__name__
            fail_job(job_id, err_msg, f"{title} 失败: {err_msg}")
            raise
        finally:
            with self._lock:
                self._active_tasks.pop(job_id, None)
                self._cancel_flags.pop(job_id, None)

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        """确保专用的后台事件循环与守护线程已启动。"""
        with self._lock:
            if self._loop is None or not self._loop.is_running():
                ready_evt = threading.Event()

                def _run_worker(loop: asyncio.AbstractEventLoop):
                    asyncio.set_event_loop(loop)
                    ready_evt.set()
                    loop.run_forever()

                self._loop = asyncio.new_event_loop()
                self._worker_thread = threading.Thread(
                    target=_run_worker,
                    args=(self._loop,),
                    daemon=True,
                    name="StudioTaskWorkerThread",
                )
                self._worker_thread.start()
                ready_evt.wait(timeout=3.0)

            return self._loop

    def is_cancelled(self, job_id: str) -> bool:
        """检查任务是否被标记为取消。"""
        with self._lock:
            return self._cancel_flags.get(job_id, False)

    async def report_progress(self, job_id: str, progress: float, message: Optional[str] = None) -> None:
        """任务执行中汇报进度并落盘到 SQLite。"""
        update_job_progress(job_id, progress, message)

    async def _execute_job(
        self,
        job_id: str,
        task_func: Callable[[str, TaskManager], Awaitable[Dict[str, Any]]],
    ) -> None:
        """在后台循环中执行任务协程，自动更新状态机。"""
        set_job_running(job_id, "任务开始执行...")

        try:
            result = await task_func(job_id, self)
            # 执行中可能被标记了取消
            if self.is_cancelled(job_id):
                cancel_job_record(job_id, "任务被用户主动取消")
            else:
                complete_job(job_id, result, "任务执行完成")
        except asyncio.CancelledError:
            logger.info("任务 %s 被用户取消", job_id)
            cancel_job_record(job_id, "任务被用户主动取消")
        except Exception as e:
            logger.exception("任务 %s 执行发生未捕获异常: %s", job_id, e)
            err_msg = str(e) or type(e).__name__
            fail_job(job_id, err_msg, f"任务异常中断: {err_msg}")
        finally:
            with self._lock:
                self._active_tasks.pop(job_id, None)
                self._cancel_flags.pop(job_id, None)

    def submit(
        self,
        job_type: str,
        task_func: Callable[[str, TaskManager], Awaitable[Dict[str, Any]]],
        project: Optional[str] = None,
        ep: Optional[int] = None,
        segment_id: Optional[int] = None,
        payload: Optional[Dict[str, Any]] = None,
        idempotency_key: Optional[str] = None,
        message: str = "任务已提交",
    ) -> Dict[str, Any]:
        """将任务写入 SQLite 并提交到独立守护事件循环。"""
        job = create_job(
            job_type=job_type,
            project=project,
            ep=ep,
            segment_id=segment_id,
            payload=payload,
            idempotency_key=idempotency_key,
            message=message,
        )
        job_id = job["id"]

        # 若已存在且处于终态，则不重复调度
        if job["status"] in ("done", "running"):
            return job

        loop = self._ensure_loop()

        with self._lock:
            self._cancel_flags[job_id] = False

        # 在专用后台线程中创建并启动任务
        def _schedule():
            task = loop.create_task(self._execute_job(job_id, task_func))
            with self._lock:
                self._active_tasks[job_id] = task

        loop.call_soon_threadsafe(_schedule)
        return job

    def cancel(self, job_id: str) -> bool:
        """主动取消任务。兼容跨线程事件循环与主协程循环取消。"""
        with self._lock:
            self._cancel_flags[job_id] = True
            task = self._active_tasks.get(job_id)

        if task and not task.done():
            task_loop = task.get_loop()
            task_loop.call_soon_threadsafe(task.cancel)
            return True

        # 若任务离线或已被调度，置 DB 状态
        job = get_job(job_id)
        if job and job["status"] in ("queued", "running"):
            cancel_job_record(job_id, "任务取消（离线）")
            return True

        return False

    async def subscribe(self, job_id: str, poll_interval: float = 0.2) -> AsyncGenerator[Dict[str, Any], None]:
        """通过 SQLite WAL 增量订阅任务事件流（线程安全、支持断点重连）。"""
        last_id = 0
        while True:
            events = list_job_events(job_id, since_id=last_id, limit=100)
            for ev in events:
                last_id = max(last_id, ev["id"])
                yield {
                    "job_id": job_id,
                    "event_type": ev["event_type"],
                    "message": ev["message"],
                    "data": ev.get("data") or {},
                    "created_at": ev["created_at"],
                }
                if ev["event_type"] in ("done", "error") or (
                    ev["event_type"] == "status"
                    and (ev.get("data") or {}).get("status") in ("done", "failed", "cancelled")
                ):
                    return

            job = get_job(job_id)
            if not job or job["status"] in ("done", "failed", "cancelled"):
                # 排空剩余事件后退出
                remaining = list_job_events(job_id, since_id=last_id, limit=100)
                for ev in remaining:
                    yield {
                        "job_id": job_id,
                        "event_type": ev["event_type"],
                        "message": ev["message"],
                        "data": ev.get("data") or {},
                        "created_at": ev["created_at"],
                    }
                return

            await asyncio.sleep(poll_interval)


# 全局单例
task_manager = TaskManager()
