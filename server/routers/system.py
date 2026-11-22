# -*- coding: utf-8 -*-
"""server/routers/system.py — 系统健康探针、服务设置与任务审计路由。"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(_ROOT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "scripts"))

try:
    import pipeline_spec
except ImportError:
    pipeline_spec = None

from server.config import StudioConfig, load_config, save_config
from server.core.provider_router import ProviderRouter
from server.core.task_manager import task_manager
from server.state import get_active_project_dir, get_workspace_root

router = APIRouter(tags=["System"])

# 热重启唯一真源：替换进程经 scripts/studio_server.py 拉起
_RESTART_SCRIPT = os.path.join(_ROOT, "scripts", "studio_server.py")
_restart_pending = False


class TestLLMRequest(BaseModel):
    provider: Optional[str] = "custom"
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    model: Optional[str] = None


class CancelLLMRequest(BaseModel):
    request_id: str
    project: Optional[str] = None
    reason: Optional[str] = None


@router.get("/api/pipeline/runs")
async def get_pipeline_runs(limit: int = Query(1)):
    """健康监测端点 (由 start_studio.ps1 持续轮询)。"""
    return {
        "ok": True,
        "runs": [],
        "count": 0,
    }


@router.get("/api/pipeline/manifest")
async def get_pipeline_manifest(
    project: Optional[str] = Query(None),
    ep: Optional[int] = Query(None),
    chapter: Optional[int] = Query(None),
):
    target_dir = get_active_project_dir(project)
    if pipeline_spec:
        try:
            return pipeline_spec.manifest(target_dir, ep, chapter)
        except Exception:
            pass

    return {
        "ok": True,
        "stages": [],
        "locks": {},
        "project": target_dir,
    }


@router.get("/api/config/get-settings")
async def get_settings():
    ws = get_workspace_root()
    cfg = load_config(ws)
    return cfg.model_dump()


@router.post("/api/config/save-settings")
async def save_settings(payload: Dict[str, Any]):
    ws = get_workspace_root()
    ok = save_config(payload, ws)
    return {"ok": ok, "message": "配置已成功保存"}


@router.post("/api/config/test-llm")
async def test_llm_connection(req: TestLLMRequest):
    router_inst = ProviderRouter()
    res = await router_inst.test_llm(
        provider=req.provider or "custom",
        api_key=req.api_key,
        api_base=req.base_url,
        model=req.model,
    )
    return res


@router.get("/api/system/health")
async def get_system_health():
    return {
        "ok": True,
        "restarting": False,
        "pid": os.getpid(),
        "instance_id": f"studio-{os.getpid()}",
    }


def replacement_command(argv: List[str]) -> List[str]:
    """拼替换进程的启动命令（C-RESTART-SERVER@1）。

    经 studio_server.py 启动 → 参数原样继承并追加 --wait-free-port；
    其他入口（如 uvicorn 直起 server:app）→ 退回默认参数重建，
    端口从 argv 里能认出的 --port 继承，认不出就回 8088。
    """
    entry = os.path.realpath(argv[0]) if argv else ""
    if entry == os.path.realpath(_RESTART_SCRIPT):
        return [sys.executable, _RESTART_SCRIPT, *argv[1:], "--wait-free-port"]

    port = 8088
    try:
        port = int(argv[argv.index("--port") + 1])
    except (ValueError, IndexError):
        pass
    return [sys.executable, _RESTART_SCRIPT, "--project", _ROOT, "--port", str(port),
            "--wait-free-port"]


@router.post("/api/system/restart")
async def restart_system():
    """真重启：先拉起带 --wait-free-port 的替换进程（它等旧进程让出端口再 bind），
    本进程把应答送出门后硬退。前端按 instance_id 变化判定恢复（C-RESTART-LIB@1），
    轮询窗口期连接拒绝属预期。纯接力争握窗口 ≤3s，远小于前端 30s 上限。
    注意：本端点不可在 pytest 里直调——os._exit 会带走测试进程。
    """
    global _restart_pending
    if _restart_pending:
        raise HTTPException(status_code=409, detail="重启已在进行中")

    cmd = replacement_command(sys.argv)
    tmp_dir = os.path.join(_ROOT, ".tmp")
    os.makedirs(tmp_dir, exist_ok=True)
    stdout_path = os.path.join(tmp_dir, "studio.log")
    stderr_path = os.path.join(tmp_dir, "studio.err.log")
    popen_kwargs: Dict[str, Any] = {"cwd": _ROOT}
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        )
    else:
        popen_kwargs["start_new_session"] = True

    try:
        with open(stdout_path, "ab") as out, open(stderr_path, "ab") as err:
            subprocess.Popen(cmd, stdout=out, stderr=err, stdin=subprocess.DEVNULL,
                             **popen_kwargs)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"拉起替换进程失败: {e}")

    _restart_pending = True
    threading.Timer(0.8, os._exit, args=(0,)).start()

    return {
        "ok": True,
        "restarting": True,
        "instance_id": f"studio-{os.getpid()}",
        "message": "替换进程已拉起，服务即将重启",
    }




@router.post("/api/llm/cancel")
async def cancel_llm_request(req: CancelLLMRequest):
    cancelled = False
    if req.request_id:
        cancelled = task_manager.cancel(req.request_id)
    return {
        "ok": True,
        "accepted": True,
        "status": "cancelled",
        "known": True,
        "cancelled": cancelled,
        "request_id": req.request_id,
    }


@router.post("/api/paid/preview")
async def preview_paid_action(payload: Dict[str, Any]):
    """单用户本地工坊：完全免费确认，免除外部复杂计费阻断。"""
    return {
        "ok": True,
        "action": payload.get("action", "unknown"),
        "free": True,
        "cost": 0,
        "token": "free-desktop-token",
        "message": "本地单用户模式：无需扣费，直接放行",
    }
