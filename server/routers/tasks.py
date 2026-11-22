# -*- coding: utf-8 -*-
"""server/routers/tasks.py — 统一任务查询、取消与 SSE 事件流路由。"""

from __future__ import annotations

import json
import time
from typing import Any, AsyncGenerator, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Query
from server.api_contract import contract_router
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from server.core.db import create_job, get_job, list_jobs
from server.core.task_manager import task_manager
from server.schemas import (
    EnqueueResponse,
    JobRecord,
    OkResponse,
    StudioTaskListResponse,
    TaskCancelResponse,
    TaskClearResponse,
    TaskDetailResponse,
    TaskQueryResponse,
)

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
    ep: Optional[int] = Query(None, description="集数"),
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
                detail = f"第 {item.get('ep')} 集 第 {item.get('segment_id')} 段"
            elif item.get("ep"):
                detail = f"第 {item.get('ep')} 集"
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
            "status_label": "进行中" if mapped_status == "running" else "已完成" if mapped_status == "done" else "失败" if mapped_status == "error" else "已取消",
            "progress": int((item.get("progress") or 0.0) * 100),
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
                "stage": payload.get("stage") or ("storyboard" if "storyboard" in raw_type else "script" if "script" in raw_type else "assets"),
                "kind": kind_mapped,
                "title": title,
                "request_id": item.get("id"),
                # 流内 request_id（SSE 事件里回传的那个）：前端据此把「画布在滚」折算成任务活性
                "stream_request_id": str(payload.get("request_id") or ""),
            },
        })

    return {
        "ok": True,
        "running": counts["running"],
        "counts": counts,
        "tasks": studio_tasks,
        "server_time": now,
    }


@router.post("/clear", response_model=TaskClearResponse)
async def clear_tasks_legacy():
    from server.core.db import clear_finished_jobs

    removed = clear_finished_jobs()
    return {"ok": True, "removed": removed, "message": f"已清理 {removed} 条已完结任务台账"}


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
    """请求取消指定任务。"""
    success = task_manager.cancel(job_id)
    return {
        "ok": True,
        "cancelled": success,
        "message": "已发送取消指令" if success else "任务未在运行或无需取消",
    }


@router.get("/{job_id}/events")
async def stream_task_events(job_id: str):
    """通过 SSE 实时订阅任务事件流。"""
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"任务 {job_id} 不存在")

    async def event_generator() -> AsyncGenerator[Dict[str, str], None]:
        async for event in task_manager.subscribe(job_id):
            yield {"data": json.dumps(event, ensure_ascii=False)}

    return EventSourceResponse(
        event_generator(),
        ping=15,
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
