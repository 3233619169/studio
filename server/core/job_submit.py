# -*- coding: utf-8 -*-
"""Durable submit helpers shared by the stage routers.

Every AI stage follows one shape: validate the request, insert (or attach to)
one ledger job, return ``job_id + events_url``.  The HTTP request never runs the
model; the browser then subscribes to ``/api/tasks/{id}/events``.
"""

from __future__ import annotations

import threading
import uuid
from typing import Any, Dict, Optional

from fastapi import HTTPException

from server.core.db import create_or_attach_job, project_key, workers_online

# All paid AI stages run at most once: an expired lease must never re-trigger a
# second model call (that would silently double-charge the user).
PAID_MAX_ATTEMPTS = 1

WORKER_OFFLINE_DETAIL = {
    "code": "worker.offline",
    "message": (
        "后台执行进程（Worker）未启动或已离线，无法启动生成任务。"
        "请先运行 scripts/start_worker.ps1 后重试。"
    ),
}
WORKER_RESTARTING_DETAIL = {
    "code": "worker.restarting",
    "message": "Worker 正在重启，请稍后重新提交任务。",
}

_worker_restart_lock = threading.Lock()
_worker_restart_pending = False


def worker_restart_pending() -> bool:
    with _worker_restart_lock:
        return _worker_restart_pending


def set_worker_restart_pending(pending: bool) -> None:
    global _worker_restart_pending
    with _worker_restart_lock:
        _worker_restart_pending = bool(pending)


def ensure_worker_online(db_path: Optional[str] = None) -> None:
    """Fail-Fast Dead-Queue 熔断：没有活跃 Worker 就拒绝入队。

    向 SQLite 插入注定卡死的 queued 记录只会让用户对着「进行中」空转，
    还可能消耗付费令牌；这里直接 503 让前端给出可执行的指引。
    """
    if worker_restart_pending():
        raise HTTPException(status_code=503, detail=dict(WORKER_RESTARTING_DETAIL))
    if not workers_online(db_path=db_path):
        raise HTTPException(status_code=503, detail=dict(WORKER_OFFLINE_DETAIL))


def new_request_id(prefix: str = "req") -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def events_url(job_id: str) -> str:
    return f"/api/tasks/{job_id}/events"


def submit_job(
    *,
    job_type: str,
    handler: str,
    project: Any,
    payload: Optional[Dict[str, Any]] = None,
    ep: Optional[int] = None,
    segment_id: Optional[int] = None,
    dedupe_key: Optional[str] = None,
    client_request_id: Optional[str] = None,
    request_id_prefix: str = "req",
    kind: str = "llm",
    max_attempts: int = PAID_MAX_ATTEMPTS,
    message: str = "任务已入队",
    db_path: Optional[str] = None,
    require_worker: bool = True,
) -> Dict[str, Any]:
    """Insert (or attach to) the stage job and return the submit envelope."""
    # Dead-Queue 熔断先于任何台账写入：没有活跃 Worker 的入队请求一律 503，
    # 不插注定卡死的 queued 行（attach-to-existing 的复用路径不受影响）。
    if require_worker:
        ensure_worker_online(db_path=db_path)
    project_name = project_key(project) or None
    request_id = client_request_id or new_request_id(request_id_prefix)
    body: Dict[str, Any] = {
        "handler": handler,
        "project": project_name,
        "ep": ep,
        "request_id": request_id,
    }
    body.update(payload or {})
    job, reused = create_or_attach_job(
        job_type,
        project=project_name,
        ep=ep,
        segment_id=segment_id,
        payload=body,
        client_request_id=client_request_id,
        active_dedupe_key=dedupe_key,
        max_attempts=max_attempts,
        kind=kind,
        message=message,
        db_path=db_path,
    )
    job_id = job.get("id") or job.get("job_id") or ""
    return {
        "ok": True,
        "job_id": job_id,
        "reused": reused,
        "events_url": events_url(job_id),
        "job": job,
    }
