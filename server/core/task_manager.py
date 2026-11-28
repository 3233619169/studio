# -*- coding: utf-8 -*-
"""server/core/task_manager.py — 请求内任务生命周期与事件订阅。

SQLite 仍是唯一真相源：任务台账、进度、事件都落库。长时间的后台执行不在
API 进程里跑，而是由独立 ``server.worker`` 通过 lease 领取 ``/api/tasks/enqueue``
写入的任务。本模块只负责两件事：

- 为同步请求内的长调用（大模型/生图）登记可见的任务生命周期，并把取消信号
  同时映射到本地协程与数据库取消标记；
- 从 SQLite 增量读取事件，供 SSE 断点续传。
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import logging
import os
import sys
import threading
import time
from typing import Any, AsyncGenerator, Dict, Optional

from server.core.db import (
    add_job_event,
    cancel_job_record,
    complete_job,
    create_job,
    fail_job,
    get_job,
    heartbeat_job,
    is_cancel_requested,
    list_job_events,
    set_job_running,
    update_job_progress,
    workers_online,
)

logger = logging.getLogger("studio.task_manager")

# 流式心跳的最小间隔（秒）：节流让流式循环里每个 chunk 都能放心调 heartbeat
HEARTBEAT_MIN_INTERVAL_SECONDS = 5.0

# SSE 应用层节流心跳：任务 running 但持续这么久没有新事件入库时，向订阅流
# 输出一帧 `event: heartbeat`（不写 job_events 表）。前端据此续命业务空闲
# 看门狗，与 HTTP 层 15s 的 `: ping` 注释帧（只保 TCP）彻底解耦。
STREAM_HEARTBEAT_IDLE_SECONDS = 12.0

# LLM 调用留痕（studio_core 内核）：contextvar 单例，加载失败静默降级为 no-op。
try:
    from studio_core import llm_trace
except Exception:
    llm_trace = None  # type: ignore[assignment]


class TaskContext:
    """任务执行上下文句柄，提供进度上报、取消判断与执行结果挂载。"""

    def __init__(self, job_id: str, tm: TaskManager):
        self.job_id = job_id
        self.tm = tm
        self.result: Optional[Dict[str, Any]] = None
        self._last_beat = 0.0

    async def report_progress(self, progress: float, message: Optional[str] = None) -> None:
        await self.tm.report_progress(self.job_id, progress, message)

    async def report_stage(self, stage: str, message: Optional[str] = None,
                           data: Optional[Dict[str, Any]] = None) -> None:
        """阶段事件：任务中心按 stage 排序，不等同于进度百分比。"""
        self.tm.report_stage(self.job_id, stage, message, data)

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
        # 进程内唤醒原语：job_id → 订阅等待者集合（(event, loop) 元组，可哈希）。
        # 同进程写入（进度/阶段/取消）写完即 notify_job 毫秒级唤醒；
        # 跨进程 Worker 写入不经过这里，由 subscribe 的自适应轮询感知。
        self._job_waiters: Dict[str, set] = {}

    def notify_job(self, job_id: str) -> None:
        """唤醒该 job 的所有订阅等待者（无等待者时是零成本空操作）。"""
        with self._lock:
            waiters = list(self._job_waiters.get(job_id) or ())
        for event, loop in waiters:
            try:
                # asyncio.Event.set() 不是线程安全的：统一投递到等待者创建的
                # loop 上执行，同线程 / 跨线程两条路径都正确。
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                # 订阅方 loop 已关闭：等待者随其协程一起消亡，无需唤醒
                pass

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
        delegated: bool = False,
    ):
        """【统一任务生命周期总线】异步上下文管理器（仅用于请求内任务）。

        ``delegated=True`` 表示该任务的真执行方在独立 Worker 进程里：客户端断开
        只结束本次订阅，绝不能把后台付费任务标成取消（durable SSE D1）。
        请求内任务（如单次提示词生成）没有独立执行方，断开时仍如实落 cancelled。
        """
        combined_payload = dict(payload or {})
        combined_payload.update({
            "kind": kind,
            "title": title,
            "detail": detail,
            "model": model or "default",
        })
        if delegated:
            combined_payload["delegated"] = True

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
        stage = str(combined_payload.get("stage") or job_type)
        self.report_stage(job_id, stage, message=title,
                          data={"job_type": job_type, "stage": stage})

        curr_task = asyncio.current_task()
        with self._lock:
            self._cancel_flags[job_id] = False
            if curr_task:
                self._active_tasks[job_id] = curr_task

        # 注入留痕归属（对齐 server/worker.py：进入设 token、finally 配对复位）：
        # 任务内所有 LLM 调用的 trace 经 contextvar 携带本任务 job_id，归档到
        # <trace_root>/<job_id>/ 目录。注入失败只导致缺归属（落 _adhoc 兜底），
        # 绝不阻断任务创建与执行；token 必须是局部变量随上下文进出，禁止模块级保存。
        trace_token: Any = None
        if llm_trace is not None:
            try:
                trace_token = llm_trace.set_context(job_id=job_id)
            except Exception:
                trace_token = None

        ctx = TaskContext(job_id, self)
        try:
            yield ctx
            # 终态如实（C-FAILSTATE@1）：执行方 set_result({"ok": False, ...}) 报告
            # 失败时必须落 failed，不得显示「完成」；ok 为 True/None/缺失/非 dict
            # 维持既有完成行为不变。
            result = ctx.result if isinstance(ctx.result, dict) else None
            if self.is_cancelled(job_id):
                cancel_job_record(job_id, "任务被用户主动取消")
            elif result is not None and result.get("ok") is False:
                err_msg = str(result.get("error") or "任务内部报告失败").strip()[:300]
                fail_job(job_id, err_msg, f"{title} 失败: {err_msg}")
            else:
                complete_job(job_id, ctx.result or {}, f"{title} 完成")
        except asyncio.CancelledError:
            logger.info("任务 %s 被用户主动取消", job_id)
            cancel_job_record(job_id, "任务被用户主动取消")
            raise
        except GeneratorExit:
            if delegated:
                # 客户端从订阅流断开：后台 Worker 里的任务继续跑，这里只结束监听。
                logger.debug("客户端从流断开，后台任务 %s 继续运行", job_id)
            else:
                # SSE / 流式响应被客户端断开：请求内任务确实随之终止，如实落终态。
                logger.info("任务 %s 因客户端断开而结束", job_id)
                cancel_job_record(job_id, "客户端断开，任务已停止")
            raise
        except Exception as e:
            logger.exception("任务 %s 异常中断: %s", job_id, e)
            err_msg = str(e) or type(e).__name__
            fail_job(job_id, err_msg, f"{title} 失败: {err_msg}")
            raise
        finally:
            if trace_token is not None and llm_trace is not None:
                try:
                    llm_trace.reset_context(trace_token)
                except Exception:
                    pass
            with self._lock:
                self._active_tasks.pop(job_id, None)
                self._cancel_flags.pop(job_id, None)

    def is_cancelled(self, job_id: str) -> bool:
        """检查任务是否被标记为取消（数据库标记或本地协程已被取消）。"""
        with self._lock:
            local_flag = self._cancel_flags.get(job_id, False)
        return local_flag or is_cancel_requested(job_id)

    async def report_progress(self, job_id: str, progress: float, message: Optional[str] = None) -> None:
        """任务执行中汇报进度并落盘到 SQLite。"""
        update_job_progress(job_id, progress, message)
        self.notify_job(job_id)

    def report_stage(self, job_id: str, stage: str, message: Optional[str] = None,
                     data: Optional[Dict[str, Any]] = None) -> None:
        """写 `event_type=stage`；失败只记日志，任务照常跑。"""
        payload = dict(data or {})
        payload.setdefault("stage", stage)
        try:
            add_job_event(job_id, "stage", message=message or stage, data=payload)
        except Exception as exc:  # noqa: BLE001
            logger.warning("stage 事件写入失败（不阻断任务）: %s", exc)
        self.notify_job(job_id)

    def cancel(self, job_id: str) -> bool:
        """主动取消：先落数据库标记，再取消本进程内正在等待的请求协程。"""
        job = get_job(job_id)
        if not job or job["status"] not in ("queued", "running"):
            return False

        with self._lock:
            self._cancel_flags[job_id] = True
            task = self._active_tasks.get(job_id)

        cancel_job_record(job_id, "任务取消（离线）")
        if task and not task.done():
            task_loop = task.get_loop()
            task_loop.call_soon_threadsafe(task.cancel)
        self.notify_job(job_id)
        return True

    def cancel_local_task(self, job_id: str) -> bool:
        """只打断本进程内的请求协程，不写终态（终态由 track_context 自己落）。

        Worker 任务的执行协程不在 ``_active_tasks`` 里，调用无副作用。
        """
        with self._lock:
            task = self._active_tasks.get(job_id)
            if task is not None and not task.done():
                self._cancel_flags[job_id] = True
        if task is None or task.done():
            return False
        try:
            task.get_loop().call_soon_threadsafe(task.cancel)
        except RuntimeError:
            return False
        self.notify_job(job_id)
        return True

    async def subscribe(
        self,
        job_id: str,
        poll_interval: float = 0.2,
        since_id: int = 0,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """通过 SQLite WAL 增量订阅任务事件流（线程安全、支持断点重连）。

        ``since_id`` 是续传游标：只回放 id 大于它的事件，因此 10 000 帧的
        剧本不会在每次重连时从头重放。

        读取节奏：
        - 每次醒来先按 200/批把积压事件**全部排空**再进入状态检查——超过一页
          的积压（断线期间涌入 250 帧）绝不截断；
        - 终态后同样循环排空到返回空列表才收流，终态帧永远不会被一页 limit 丢掉；
        - 同进程写入经 ``notify_job`` 毫秒级唤醒；跨进程 Worker 写入靠自适应
          轮询（刚收到事件 0.15s，连续空轮询指数退避至 0.5s）。
        """
        last_id = max(0, int(since_id))
        last_event_at = time.time()
        waiter = (asyncio.Event(), asyncio.get_running_loop())
        with self._lock:
            self._job_waiters.setdefault(job_id, set()).add(waiter)
        interval = min(0.5, max(0.15, float(poll_interval)))
        try:
            while True:
                # 活跃排空循环：批与批之间不 sleep，直到不足一整批才跳出
                got_events = False
                while True:
                    events = list_job_events(job_id, since_id=last_id, limit=200)
                    if not events:
                        break
                    got_events = True
                    for ev in events:
                        last_id = max(last_id, ev["id"])
                        yield {
                            "id": ev["id"],
                            "job_id": job_id,
                            "event_type": ev["event_type"],
                            "message": ev["message"],
                            "data": ev.get("data") or {},
                            "created_at": ev["created_at"],
                        }
                        if ev["event_type"] in ("done", "error", "cancelled") or (
                            ev["event_type"] == "status"
                            and (ev.get("data") or {}).get("status") in ("done", "failed", "cancelled")
                        ):
                            return
                    if len(events) < 200:
                        break

                job = get_job(job_id)
                if not job or job["status"] in ("done", "failed", "cancelled"):
                    # 终态完整排空（核心）：必须循环读到空列表为止才 return，
                    # 只读一页就退出会在积压超过一页时静默丢掉终态帧。
                    while True:
                        remaining = list_job_events(job_id, since_id=last_id, limit=200)
                        if not remaining:
                            break
                        for ev in remaining:
                            last_id = max(last_id, ev["id"])
                            yield {
                                "id": ev["id"],
                                "job_id": job_id,
                                "event_type": ev["event_type"],
                                "message": ev["message"],
                                "data": ev.get("data") or {},
                                "created_at": ev["created_at"],
                            }
                            if ev["event_type"] in ("done", "error", "cancelled") or (
                                ev["event_type"] == "status"
                                and (ev.get("data") or {}).get("status") in ("done", "failed", "cancelled")
                            ):
                                return
                    return

                if got_events:
                    last_event_at = time.time()

                # 应用层节流心跳：只针对真实活跃执行态（running 且未结束、有 Worker 在线）。
                # queued 未被领取时严禁伪造 heartbeat——排队等待必须原样暴露给前端的
                # 排队超时看门狗，不能被假心跳掩护成「还在执行」。
                if (
                    job["status"] == "running"
                    and time.time() - last_event_at >= STREAM_HEARTBEAT_IDLE_SECONDS
                    and workers_online()
                ):
                    data: Dict[str, Any] = {
                        "heartbeat": True,
                        "ts": time.time(),
                        # 带上 job_id 与流内 request_id：断线重连的客户端不重收
                        # request_started 也能把心跳折算成任务活性。
                        "job_id": job_id,
                    }
                    payload = job.get("payload")
                    if isinstance(payload, str):
                        try:
                            payload = json.loads(payload)
                        except Exception:
                            payload = {}
                    if isinstance(payload, dict):
                        request_id = str(payload.get("request_id") or "").strip()
                        if request_id:
                            data["request_id"] = request_id
                    yield {
                        "id": last_id,
                        "job_id": job_id,
                        "event_type": "heartbeat",
                        "message": "",
                        "data": data,
                        "created_at": time.time(),
                    }
                    last_event_at = time.time()

                # 等待下一轮：同进程写入经 notify_job 立即唤醒；否则按自适应间隔轮询
                interval = 0.15 if got_events else min(0.5, interval * 2)
                waiter_event, _waiter_loop = waiter
                waiter_event.clear()
                try:
                    await asyncio.wait_for(waiter_event.wait(), timeout=interval)
                except asyncio.TimeoutError:
                    pass
        finally:
            with self._lock:
                waiters = self._job_waiters.get(job_id)
                if waiters is not None:
                    waiters.discard(waiter)
                    if not waiters:
                        self._job_waiters.pop(job_id, None)


# 全局单例
task_manager = TaskManager()
