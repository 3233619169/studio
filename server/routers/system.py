# -*- coding: utf-8 -*-
"""server/routers/system.py — health, settings, pricing preview, and task cancel."""

from __future__ import annotations

import os
import sys
import time
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query
from server.api_contract import contract_router
from pydantic import BaseModel

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(_ROOT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "scripts"))

try:
    import confirm_gate
    import pipeline_spec
except ImportError:
    confirm_gate = None
    pipeline_spec = None

from server.config import load_config, save_config
from server.core.pricing import quote
from server.core.provider_router import ProviderRouter
from server.core.task_manager import task_manager
from server.schemas import OkResponse, PaidPreview, PipelineRunsResponse, SettingsResponse
from server.state import get_active_project_dir, get_workspace_root

router = contract_router(tags=["System"])


class TestLLMRequest(BaseModel):
    provider: Optional[str] = "custom"
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    model: Optional[str] = None


class CancelLLMRequest(BaseModel):
    request_id: str
    project: Optional[str] = None
    reason: Optional[str] = None


@router.get("/api/pipeline/runs", response_model=PipelineRunsResponse)
async def get_pipeline_runs(limit: int = Query(1)):
    return {"ok": True, "runs": [], "count": 0}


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
    return {"ok": True, "stages": [], "locks": {}, "project": target_dir}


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
    cancelled = task_manager.cancel(req.request_id) if req.request_id else False
    return {
        "ok": True,
        "accepted": True,
        "status": "cancelled",
        "known": True,
        "cancelled": cancelled,
        "request_id": req.request_id,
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
