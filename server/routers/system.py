# -*- coding: utf-8 -*-
"""server/routers/system.py — health, settings, pricing preview, and task cancel."""

from __future__ import annotations

import os
import signal
import socket
import sys
import threading
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from server.api_contract import contract_router
from pydantic import BaseModel

try:
    from studio_core import confirm_gate, pipeline_spec
except ImportError:
    confirm_gate = None
    pipeline_spec = None

from server.config import load_config, save_config
from server import worker_supervisor
from server.core import job_submit
from server.core.db import cancel_by_id_or_request_id, list_jobs, workers_online
from server.core.pricing import quote
from server.core.provider_router import ProviderRouter
from server.core.task_manager import task_manager
from server.runtime import INSTANCE_ID, RESTART_EXIT_CODE
from server.schemas import OkResponse, PaidPreview, RestartResponse, SettingsResponse, WorkerRestartResponse
from server.state import get_active_project_dir, get_workspace_root

router = contract_router(tags=["System"])

_restart_lock = threading.Lock()
_restart_pending = False
_worker_restart_lock = threading.Lock()


def restart_pending() -> bool:
    with _restart_lock:
        return _restart_pending


def _exit_for_restart() -> None:
    """Hard-exit after the response flushes; supervisor restarts the API process."""
    os._exit(RESTART_EXIT_CODE)


def _schedule_exit(delay: float = 1.0) -> None:
    timer = threading.Timer(delay, _exit_for_restart)
    timer.daemon = True
    timer.start()


def _dev_reload_enabled() -> bool:
    if os.environ.get("STUDIO_DEV_RELOAD", "").strip().lower() in {"1", "true", "yes"}:
        return True
    # 环境变量经 uvicorn reload 子进程可能丢失；启动器同时落一个模式标记兜底。
    marker = os.path.join(get_workspace_root(), ".studio", "dev-reload.mode")
    return os.path.isfile(marker)


def _trigger_dev_reload() -> str:
    """开发模式重启：写一个被 uvicorn --reload-include 监听的文件。

    uvicorn 的 reloader 父进程会吞掉子进程的退出码 75，直接 `os._exit(75)`
    会让端口挂死、监督器也等不到退出；所以 dev 模式改用热重载触发器。
    """
    path = os.path.join(get_workspace_root(), ".studio", "restart.trigger")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write("%.6f\n" % time.time())
    return path


class TestLLMRequest(BaseModel):
    provider: Optional[str] = "custom"
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    model: Optional[str] = None


class CancelLLMRequest(BaseModel):
    request_id: str
    project: Optional[str] = None
    reason: Optional[str] = None


@router.get("/api/pipeline/manifest")
async def get_pipeline_manifest(
    project: Optional[str] = Query(None),
    ep: Optional[int] = Query(None),
    chapter: Optional[int] = Query(None),
):
    target_dir = get_active_project_dir(project)
    if pipeline_spec:
        try:
            # T3 新签名 manifest(project, ch, target_seconds=None)：ep Query 参数按
            # 既有 API 面保留，但 pipeline manifest 与旧拆分逻辑无关，只按章号取真源。
            return pipeline_spec.manifest(target_dir, chapter)
        except Exception:
            pass
    return {
        "ok": False,
        "spec_version": "",
        "project": target_dir,
        "numbers": {},
        "styles": {},
        "slots": [],
        "slot_placeholder": "",
    }


def _signal_local_worker_processes(workers: List[Dict[str, Any]]) -> None:
    local_hostname = socket.gethostname()
    errors = []
    for worker in workers:
        if worker.get("hostname") != local_hostname:
            continue
        pid = int(worker.get("pid") or 0)
        if pid <= 0 or pid == os.getpid():
            continue
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            continue
        except OSError as exc:
            errors.append(f"pid={pid}: {exc}")
    if errors:
        raise RuntimeError("；".join(errors))


@router.post("/api/system/restart", response_model=RestartResponse)
async def restart_system():
    """请求 API 进程退出并由启动器重启。

    本地 `start_web.ps1` 捕获 75 退出码后重新拉起；Docker Compose 用
    `restart: unless-stopped` 重启容器。worker 是独立进程，不会因本端点中断。
    """
    global _restart_pending
    with _restart_lock:
        if _restart_pending:
            raise HTTPException(status_code=409, detail="重启已在进行中")
        _restart_pending = True

    dev_reload = _dev_reload_enabled()
    if dev_reload:
        _trigger_dev_reload()
    else:
        _schedule_exit()
    return {
        "ok": True,
        "restarting": True,
        "instance_id": INSTANCE_ID,
        "message": ("API 服务即将重启（开发热重载）；worker 中的排队任务继续执行"
                    if dev_reload else "API 服务即将重启；worker 中的排队任务继续执行"),
    }


@router.post("/api/system/restart-worker", response_model=WorkerRestartResponse)
async def restart_worker():
    """仅在台账为空时重启 Worker；新提交在切换窗口内熔断，防止重复付费。"""
    with _worker_restart_lock:
        if job_submit.worker_restart_pending():
            raise HTTPException(status_code=409, detail="Worker 重启已在进行中")

        online = workers_online()
        if not online:
            raise HTTPException(status_code=409, detail="Worker 当前不在线，无法重启")

        job_submit.set_worker_restart_pending(True)
        try:
            queued, _ = list_jobs(status="queued", limit=1)
            running, _ = list_jobs(status="running", limit=1)
            if queued or running:
                raise HTTPException(
                    status_code=409,
                    detail="Worker 队列仍有排队中或运行中的任务，请等待任务清空后再重启",
                )

            worker_ids = [worker["worker_id"] for worker in online]
            worker_supervisor.request_worker_restart(worker_ids)
            worker_supervisor.note_worker_restart()
            _signal_local_worker_processes(online)

            return {
                "ok": True,
                "restarting": True,
                "worker_count": len(online),
                "message": "Worker 重启已请求；API 与页面保持在线",
            }
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Worker 重启失败：{exc}") from exc
        finally:
            job_submit.set_worker_restart_pending(False)


@router.get("/api/config/get-settings", response_model=SettingsResponse)
async def read_settings(project: Optional[str] = Query(None)):
    cfg = load_config(get_active_project_dir(project))
    data = cfg.model_dump()
    has_text = bool(data.pop("api_key", ""))
    has_image = bool(data.pop("image_api_key", ""))
    data["api_key_set"] = has_text
    data["image_api_key_set"] = has_image
    data["has_api_key"] = has_text
    data["has_image_api_key"] = has_image
    return {"ok": True, "config": data, **data}


@router.post("/api/config/save-settings", response_model=OkResponse)
async def write_settings(payload: Dict[str, Any], project: Optional[str] = Query(None)):
    try:
        save_config(payload, get_active_project_dir(project))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"配置校验失败: {exc}") from exc
    return {"ok": True, "message": "配置已成功保存"}


@router.post("/api/config/test-llm")
async def test_llm_connection(req: TestLLMRequest):
    return await ProviderRouter().test_llm(
        provider=req.provider or "custom",
        api_key=req.api_key,
        api_base=req.base_url,
        model=req.model,
    )


@router.post("/api/llm/cancel")
async def cancel_llm_request(req: CancelLLMRequest):
    """真实取消：按 job_id 或 client_request_id 定位账本任务。

    - queued → 立即终态 cancelled（永远不会被 worker 取走）
    - running → 写 cancel_requested，worker 0.5s 内打断协程并落终态
    - 找不到 → 记为 pending_cancel，随后到达的同 request_id 任务出生即取消
      （停止键与提交请求竞态时不再谎报成功）
    """
    identifier = (req.request_id or "").strip()
    if not identifier:
        return {
            "ok": False,
            "accepted": False,
            "known": False,
            "cancelled": False,
            "status": "invalid_request",
            "request_id": "",
        }
    result = cancel_by_id_or_request_id(identifier, req.reason or "用户取消")
    return {
        "ok": True,
        "accepted": True,
        "status": result.get("status") or "unknown",
        "known": bool(result.get("found")),
        "cancelled": bool(result.get("cancelled")),
        "pending_recorded": bool(result.get("pending_recorded")),
        "job_id": result.get("job_id"),
        "request_id": identifier,
    }


def _clean_params(payload: Dict[str, Any]) -> Dict[str, Any]:
    if isinstance(payload.get("params"), dict):
        return dict(payload["params"])
    return {
        key: value
        for key, value in payload.items()
        if key not in {"action", "project", "drama", "items", "batch"}
    }


def _preview_one(action: str, params: Dict[str, Any], project: str) -> Dict[str, Any]:
    work_order, cost, problems = quote(action, params)
    token = ""
    expires_at = 0.0
    if not problems and confirm_gate is not None:
        record = confirm_gate.issue(project, action, params, work_order=work_order, cost=cost)
        token = record["token"]
        expires_at = record["expires_at"]
    return {
        "ok": not problems and bool(token),
        "action": action,
        "params": params,
        "problems": problems,
        "work_order": work_order,
        "cost": cost,
        "confirm_token": token,
        "token_expires_at": expires_at,
        "token_ttl_sec": confirm_gate.TTL_SECONDS if confirm_gate else 0,
    }


@router.post("/api/paid/preview", response_model=PaidPreview)
async def preview_paid_action(payload: Dict[str, Any]):
    action = str(payload.get("action") or "").strip()
    project = get_active_project_dir(payload.get("project") or payload.get("drama"))
    if not action:
        raise HTTPException(status_code=400, detail="缺少 action")

    items = payload.get("items")
    if isinstance(items, list) and items:
        previews = []
        for item in items:
            if not isinstance(item, dict):
                continue
            params = _clean_params({**payload, **item})
            previews.append(_preview_one(action, params, project))
        blocked = sum(1 for item in previews if not item["ok"])
        return {
            "ok": blocked == 0,
            "action": action,
            "batch": True,
            "count": len(previews),
            "blocked_count": blocked,
            "previews": previews,
            "drama": project,
        }

    params = _clean_params(payload)
    result = _preview_one(action, params, project)
    return {**result, "batch": False, "count": 1, "blocked_count": 0 if result["ok"] else 1, "drama": project}
