# -*- coding: utf-8 -*-
"""server/routers/tasks.py — 统一任务查询、取消与 SSE 事件流路由。"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, AsyncGenerator, Dict, List, Optional
from fastapi import HTTPException, Query, Request
from server.api_contract import contract_router
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from server.core.db import (
    cancel_by_id_or_request_id,
    create_job,
    get_global_stream_snapshot,
    get_job,
    latest_global_event_id,
    list_global_task_events,
    list_jobs,
    workers_online,
)
from server.core.task_manager import task_manager
from server.schemas import (
    EnqueueResponse,
    LlmTraceDetailResponse,
    LlmTraceListResponse,
    StudioTaskListResponse,
    TaskCancelResponse,
    TaskClearResponse,
    TaskDetailResponse,
    TaskQueryResponse,
)

from studio_core import llm_trace  # 留痕查询器（C-TRACE-MODULE@1）

router = contract_router(prefix="/api/tasks", tags=["Tasks"])


class TaskItem(BaseModel):
    id: str
    type: str
    project: Optional[str] = None
    ep: Optional[int] = None
    segment_id: Optional[int] = None
    status: str
    progress: float
    message: Optional[str] = None
    created_at: float
    updated_at: float
    error: Optional[str] = None


class EnqueueRequest(BaseModel):
    handler: str = Field(..., min_length=1, description="worker 注册的处理器名，如 system.echo")
    payload: Dict[str, Any] = Field(default_factory=dict)
    project: Optional[str] = None
    ep: Optional[int] = None
    segment_id: Optional[int] = None
    idempotency_key: Optional[str] = None
    message: str = "任务已入队"


@router.post("/enqueue", response_model=EnqueueResponse)
async def enqueue_task(body: EnqueueRequest):
    """Write a durable job for the out-of-process worker.

    The API never executes the handler itself; it only returns the ledger row.
    """
    payload = dict(body.payload)
    payload["handler"] = body.handler
    job = create_job(
        job_type=body.handler,
        project=body.project,
        ep=body.ep,
        segment_id=body.segment_id,
        payload=payload,
        idempotency_key=body.idempotency_key,
        message=body.message,
    )
    return {"ok": True, "job": job}


@router.get("", response_model=TaskQueryResponse)
async def query_tasks(
    project: Optional[str] = Query(None, description="剧目名称或路径"),
    ep: Optional[int] = Query(None, description="章号"),
    type: Optional[str] = Query(None, description="任务类型"),
    status: Optional[str] = Query(None, description="任务状态: queued, running, done, failed, cancelled"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """查询任务列表。"""
    actual_project = project if isinstance(project, str) else None
    actual_ep = ep if isinstance(ep, int) else None
    actual_type = type if isinstance(type, str) else None
    actual_status = status if isinstance(status, str) else None
    actual_limit = limit if isinstance(limit, int) else 50
    actual_offset = offset if isinstance(offset, int) else 0
    items, total = list_jobs(
        project=actual_project,
        ep=actual_ep,
        job_type=actual_type,
        status=actual_status,
        limit=actual_limit,
        offset=actual_offset,
    )
    return {
        "ok": True,
        "total": total,
        "items": items,
        "limit": limit,
        "offset": offset,
    }


@router.get("/list", response_model=StudioTaskListResponse)
async def get_tasks_list_legacy(
    project: Optional[str] = Query(None),
    kind: Optional[str] = Query(None),
):
    """适配前端 StudioTaskListResponse 结构的台账查询。"""
    actual_project = project if isinstance(project, str) else None
    actual_kind = kind if isinstance(kind, str) else None
    items, total = list_jobs(project=actual_project, job_type=actual_kind, limit=100)
    now = time.time()
    online = workers_online()

    counts = {
        "running": 0,
        "done": 0,
        "error": 0,
        "submitted": 0,
        "needs_query": 0,
        "cancel_requested": 0,
        "cancelled": 0,
    }

    studio_tasks = []
    for item in items:
        st = item.get("status")
        mapped_status = (
            "running"
            if st == "running"
            else "done"
            if st == "done"
            else "error"
            if st == "failed"
            else "cancelled"
            if st == "cancelled"
            else "submitted"
        )
        counts[mapped_status] = counts.get(mapped_status, 0) + 1

        raw_type = item.get("type", "")
        payload = item.get("payload") or {}
        kind_mapped = payload.get("kind")
        if not kind_mapped:
            kind_mapped = "video" if "video" in raw_type else "image" if "image" in raw_type else "llm"

        kind_label_map = {
            "llm": "大模型",
            "video": "视频",
            "image": "生图",
            "audio": "配音",
            "system": "系统",
        }
        kind_label = kind_label_map.get(kind_mapped, "大模型")

        title = payload.get("title") or item.get("message") or raw_type
        detail = payload.get("detail")
        if not detail:
            if item.get("ep") and item.get("segment_id"):
                detail = f"第 {item.get('ep')} 章 第 {item.get('segment_id')} 段"
            elif item.get("ep"):
                detail = f"第 {item.get('ep')} 章"
            else:
                detail = item.get("project") or ""

        model_name = payload.get("model") or payload.get("engine") or "default"

        studio_tasks.append({
            "id": item["id"],
            "kind": kind_mapped,
            "kind_label": kind_label,
            "title": title,
            "detail": detail,
            "model": model_name,
            "status": mapped_status,
            # queued 在账本里就是「已入队，等 Worker 领取」：标成「已取消」是误导性文案
            "status_label": (
                "进行中" if mapped_status == "running"
                else "已完成" if mapped_status == "done"
                else "失败" if mapped_status == "error"
                else "已取消" if mapped_status == "cancelled"
                else "已入队"
            ),
            # 契约口径 0..100：账本 progress 是 0..1，只在这里换算一次。
            "progress": round(float(item.get("progress") or 0.0) * 100),
            "done": 1 if mapped_status == "done" else 0,
            "total": 1,
            "note": item.get("message") or "",
            "error": item.get("error") or "",
            "elapsed": int(item.get("updated_at", now) - item.get("created_at", now)),
            "started_at": int(item.get("created_at", now)),
            "updated_at": int(item.get("updated_at", now)),
            "finished_at": int(item.get("updated_at", now)) if mapped_status in ("done", "error", "cancelled") else None,
            "meta": {
                "project": item.get("project"),
                "ep": item.get("ep"),
                "segment_id": item.get("segment_id"),
                # script_generation/script_refine 的 F5 重附着依赖 meta.stage == "script_draft"，
                # chapter_plan 对应 chapter_direct；payload 显式写过的 stage 永远优先。
                "stage": payload.get("stage") or (
                    "storyboard" if "storyboard" in raw_type
                    else "script_draft" if "script" in raw_type
                    else "chapter_direct" if "chapter_plan" in raw_type
                    else "assets"
                ),
                "kind": kind_mapped,
                "title": title,
                "request_id": item.get("id"),
                # 流内 request_id（SSE 事件里回传的那个）：前端据此把「画布在滚」折算成任务活性
                "stream_request_id": str(payload.get("request_id") or ""),
                "degraded": bool(payload.get("degraded")),
                "degraded_reason": str(payload.get("degraded_reason") or ""),
            },
        })

    return {
        "ok": True,
        "running": counts["running"],
        "counts": counts,
        "tasks": studio_tasks,
        "server_time": now,
        "worker_online": bool(online),
        "worker_count": len(online),
    }


@router.post("/clear", response_model=TaskClearResponse)
async def clear_tasks_legacy():
    from server.core.db import clear_finished_jobs

    removed = clear_finished_jobs()
    return {"ok": True, "removed": removed, "message": f"已清理 {removed} 条已完结任务台账"}


def _trace_status_of(item: Dict[str, Any]) -> str:
    """展示态派生：begin 占位（status=error 且未收口 completed_at=0）= 进行中。

    llm_trace.begin 的占位记录与真实失败同用 status="error"，直接透传会把
    正在流式思考的调用渲染成「失败 0ms」误导排障；留痕存储格式不动，仅展示层派生。
    """
    status = str(item.get("status") or "")
    if status == "error" and not float(item.get("completed_at") or 0.0):
        return "running"
    return status


def _trace_summary_payload(item: Dict[str, Any]) -> Dict[str, Any]:
    """摘要 dict → LlmTraceSummary 兼容载荷；缺字段安全兜底，绝不让旧记录炸 500。"""
    gate = item.get("gate")
    gate_ok = bool(gate.get("ok")) if isinstance(gate, dict) and "ok" in gate else None
    return {
        "trace_id": str(item.get("trace_id") or ""),
        "stage": str(item.get("stage") or ""),
        "model": str(item.get("model") or ""),
        "status": _trace_status_of(item),
        "duration_ms": int(item.get("duration_ms") or 0),
        "started_at": float(item.get("started_at") or 0.0),
        "completed_at": float(item.get("completed_at") or 0.0),
        "gate_ok": gate_ok,
        "error": str(item.get("error") or ""),
        "raw_chars": int(item.get("raw_chars") or 0),
        "has_messages": bool(item.get("has_messages")),
        "prompt_tokens": int(item.get("prompt_tokens") or 0),
        "completion_tokens": int(item.get("completion_tokens") or 0),
        "total_tokens": int(item.get("total_tokens") or 0),
    }


def _trace_detail_payload(trace: Dict[str, Any]) -> Dict[str, Any]:
    """全文 dict → LlmTraceDetail 兼容载荷，字段与 llm_trace 记录 JSON 一一对应。"""
    return {
        "trace_id": str(trace.get("trace_id") or ""),
        "job_id": str(trace.get("job_id") or ""),
        "run_id": str(trace.get("run_id") or ""),
        "stage": str(trace.get("stage") or ""),
        "model": str(trace.get("model") or ""),
        "base_url": str(trace.get("base_url") or ""),
        "temperature": trace.get("temperature"),
        "schema_name": str(trace.get("schema_name") or ""),
        "messages": trace.get("messages"),
        "raw_output": str(trace.get("raw_output") or ""),
        "status": _trace_status_of(trace),
        "error": str(trace.get("error") or ""),
        "finish_reason": str(trace.get("finish_reason") or ""),
        "cache_hit": bool(trace.get("cache_hit")),
        "attempts": int(trace.get("attempts") or 0),
        "duration_ms": int(trace.get("duration_ms") or 0),
        "started_at": float(trace.get("started_at") or 0.0),
        "completed_at": float(trace.get("completed_at") or 0.0),
        "gate": trace.get("gate"),
        "prompt_tokens": int(trace.get("prompt_tokens") or 0),
        "completion_tokens": int(trace.get("completion_tokens") or 0),
        "total_tokens": int(trace.get("total_tokens") or 0),
    }


# 注意：/llm-traces/{trace_id} 必须声明在 /{job_id} 之前，避免静态段被路径参数吞掉。
@router.get("/llm-traces/{trace_id}", response_model=LlmTraceDetailResponse)
async def get_llm_trace_detail(trace_id: str):
    """获取单条模型调用留痕全文。"""
    detail = llm_trace.trace_detail(trace_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"调用留痕 {trace_id} 不存在")
    return {"ok": True, "trace": _trace_detail_payload(detail)}


@router.get("/{job_id}/llm-traces", response_model=LlmTraceListResponse)
async def get_task_llm_traces(job_id: str):
    """列出指定任务的模型调用留痕摘要（llm_trace 内 started_at 降序）。"""
    job = get_job(job_id)
    alt_ids: List[str] = []
    if job:
        payload = job.get("payload") or {}
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except Exception:
                payload = {}
        if isinstance(payload, dict):
            req_id = payload.get("request_id")
            if req_id and str(req_id) != job_id:
                alt_ids.append(str(req_id))
    traces = llm_trace.traces_for_job(job_id, alt_ids=alt_ids)
    items = [_trace_summary_payload(item) for item in (traces or [])]
    return {"ok": True, "job_id": job_id, "total": len(items), "items": items}


@router.get("/events", response_class=EventSourceResponse)
async def stream_global_task_events(
    request: Request,
    project: Optional[str] = Query(None),
    after: int = Query(0, ge=0),
) -> EventSourceResponse:
    """全局任务生命周期流：snapshot + status-level ``task_update`` frames.

    Deliberately excludes ``thinking`` / ``text`` prose; the batch/task lists only
    need state changes.  The cursor is the global ``job_events.id``, so a
    reconnect with ``Last-Event-ID`` replays exactly what was missed.

    NOTE: declared before ``/{job_id}`` so ``/api/tasks/events`` is not swallowed
    by the detail route.
    """
    cursor = _parse_since_id(request, after)

    async def event_generator() -> AsyncGenerator[Dict[str, str], None]:
        nonlocal cursor
        last_frame_at = time.time()
        if cursor <= 0:
            # 单事务快照：cursor 与 tasks 同一读事务取齐，消除两次独立事务的竞态窗口
            cursor, tasks = get_global_stream_snapshot(project=project, limit=50)
            online = workers_online()
            yield _sse_frame(
                cursor,
                "snapshot",
                {
                    "event": "snapshot",
                    "cursor": cursor,
                    "worker_online": bool(online),
                    "workers": online,
                    "tasks": tasks,
                    "timestamp": time.time(),
                },
                retry_ms=2000,
            )
            last_frame_at = time.time()
        else:
            # 断线重连：游标可能已失效（clear_finished_jobs / 换库导致
            # cursor > latest_global_event_id）。此时立即下发一帧新 snapshot
            # 并重置游标，绝不永久空等。
            latest_id = latest_global_event_id()
            if cursor > latest_id:
                cursor, tasks = get_global_stream_snapshot(project=project, limit=50)
                online = workers_online()
                yield _sse_frame(
                    cursor,
                    "snapshot",
                    {
                        "event": "snapshot",
                        "cursor": cursor,
                        "worker_online": bool(online),
                        "workers": online,
                        "tasks": tasks,
                        "timestamp": time.time(),
                    },
                    retry_ms=2000,
                )
                last_frame_at = time.time()
        while True:
            # 批量排空：批与批之间不 sleep，直到不足一整批才进入等待
            while True:
                events = list_global_task_events(cursor, project=project, limit=200)
                for item in events:
                    cursor = int(item["id"])
                    data = dict(item.get("data") or {})
                    data.update(
                        {
                            "id": item["id"],
                            "event": item["event_type"],
                            "job_id": item["job_id"],
                            "job_type": item["job_type"],
                            "kind": item.get("kind"),
                            "project": item.get("project"),
                            "ep": item.get("ep"),
                            "segment_id": item.get("segment_id"),
                            "status": item.get("status"),
                            "progress": item.get("progress"),
                            "message": item.get("message"),
                            "updated_at": item.get("updated_at"),
                        }
                    )
                    yield _sse_frame(int(item["id"]), "task_update", data)
                    last_frame_at = time.time()
                if len(events) < 200:
                    break
            # 观察流保活（见 GLOBAL_STREAM_HEARTBEAT_SECONDS 注释）：只在真的
            # 空闲时补帧；id=当前游标，重连按 Last-Event-ID 续传不会重放心跳。
            if time.time() - last_frame_at >= GLOBAL_STREAM_HEARTBEAT_SECONDS:
                yield _sse_frame(
                    cursor,
                    "heartbeat",
                    {"heartbeat": True, "ts": time.time(), "cursor": cursor},
                )
                last_frame_at = time.time()
            # 断开检测交给 sse-starlette 的 _listen_for_disconnect task group：
            # 生成器内再调 request.is_disconnected() 会与它争抢 ASGI receive()。
            await asyncio.sleep(1.0)

    return EventSourceResponse(
        event_generator(),
        ping=15,
        headers=_SSE_HEADERS,
        send_timeout=30.0,
        shutdown_grace_period=2.0,
    )


@router.get("/{job_id}", response_model=TaskDetailResponse)
async def get_task_detail(job_id: str):
    """获取指定任务详情。"""
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"任务 {job_id} 不存在")
    return {
        "ok": True,
        "job": job,
    }


@router.post("/{job_id}/cancel", response_model=TaskCancelResponse)
async def cancel_task_endpoint(job_id: str):
    """请求取消指定任务（queued 立即终态，running 交给 Worker 协程打断）。"""
    result = cancel_by_id_or_request_id(job_id, "用户取消")
    # 请求内任务（track_context）没有独立 Worker：数据库标记之外还要打断本进程协程。
    # Worker 任务不在 _active_tasks 里，这里只翻标志，终态仍由执行方落账。
    task_manager.cancel_local_task(job_id)
    return {
        "ok": True,
        "cancelled": bool(result.get("cancelled")),
        "message": "已发送取消指令" if result.get("cancelled") else "任务未在运行或无需取消",
        "status": result.get("status"),
    }


def _parse_since_id(request: Request, after: int) -> int:
    """Cursor priority: ``Last-Event-ID`` header > ``?after=`` > 0.

    Malformed or absurd header values degrade to the query param / 0 instead of
    failing the connection — a resume must never 500.
    """
    header = (request.headers.get("last-event-id") or "").strip()
    if header:
        try:
            value = int(header)
        except ValueError:
            value = -1
        if value >= 0:
            return value
    return max(0, int(after or 0))


def _sse_frame(
    event_id: int,
    event_type: str,
    data: Dict[str, Any],
    *,
    retry_ms: Optional[int] = None,
) -> Dict[str, str]:
    """一帧 WHATWG SSE 事件；默认不再带 ``retry``（每帧 2000ms 会让浏览器
    的自动重连退避失效），只在显式传入时写入（如首帧 snapshot / 流起始帧）。"""
    frame = {
        "id": str(event_id),
        "event": event_type,
        "data": json.dumps(data, ensure_ascii=False),
    }
    if retry_ms is not None:
        # sse-starlette 的 ServerSentEvent 只接受 int（str 会 TypeError）
        frame["retry"] = int(retry_ms)
    return frame


_SSE_HEADERS = {
    # no-store：SSE 响应绝不允许进任何缓存层（no-cache 只保证重验证，
    # 中间缓存仍可能把整条流攒成一坨再发）。
    "Cache-Control": "no-cache, no-store, no-transform",
    "X-Accel-Buffering": "no",
    "Connection": "keep-alive",
}

# 全局观察流的应用层保活：空闲 ≥15s 就补一帧 event:heartbeat（id=当前游标，
# 不写账本）。与 per-job 流的 running-gated 心跳（task_manager.subscribe）刻意
# 不同：观察流的「安静」是常态——没有任务变化时本来就没事发生——所以这里
# 不对任何任务的执行状态作声明，只证明「这条流还活着」。前端靠它区分
# 「连接死了」（触发重连）和「业务没进展」（idle 看门狗不应误伤观察流）。
# 15s 与 EventSourceResponse(ping=15) 的传输层 `: ping` 对齐，双保险。
GLOBAL_STREAM_HEARTBEAT_SECONDS = 15.0


@router.get("/{job_id}/events", response_class=EventSourceResponse)
async def stream_task_events(
    job_id: str,
    request: Request,
    after: int = Query(0, ge=0),
) -> EventSourceResponse:
    """Resumable per-job SSE stream (WHATWG ``id:`` + ``Last-Event-ID``).

    Closing this connection only ends the subscription; the Worker keeps running
    the paid job.
    """
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"任务 {job_id} 不存在")
    since_id = _parse_since_id(request, after)

    async def event_generator() -> AsyncGenerator[Dict[str, str], None]:
        first_frame = True
        async for event in task_manager.subscribe(job_id, since_id=since_id):
            data = dict(event.get("data") or {})
            data.setdefault("job_id", job_id)
            data.setdefault("event", event["event_type"])
            if event.get("message") and "message" not in data:
                data["message"] = event["message"]
            # 仅流起始第一帧带 retry（浏览器重连基线），其余帧不重复携带
            yield _sse_frame(
                int(event["id"]),
                str(event["event_type"]),
                data,
                retry_ms=2000 if first_frame else None,
            )
            first_frame = False

    return EventSourceResponse(
        event_generator(),
        ping=15,
        headers=_SSE_HEADERS,
        send_timeout=30.0,
        shutdown_grace_period=2.0,
    )

