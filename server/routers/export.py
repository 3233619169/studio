# -*- coding: utf-8 -*-
"""server/routers/export.py — web-safe Jianying draft export."""

from __future__ import annotations

import os
import sys
from typing import Optional

from fastapi import APIRouter, HTTPException
from server.api_contract import contract_router
from pydantic import BaseModel, Field

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(_ROOT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "scripts"))

try:
    import export_jianying
except ImportError:
    export_jianying = None

from server.state import get_active_project_dir

router = contract_router(tags=["Export"])


class ExportJianyingRequest(BaseModel):
    ep: int = Field(default=1, description="集号")
    project: Optional[str] = None
    drama: Optional[str] = None


@router.post("/api/export/jianying")
async def export_jianying_draft(req: ExportJianyingRequest):
    """Build a Jianying draft inside the project deliver/ directory.

    Web mode never writes into the user's Jianying app folder; the browser
    downloads the generated draft package instead.
    """
    target_dir = get_active_project_dir(req.project or req.drama)
    if not export_jianying:
        raise HTTPException(status_code=500, detail="未找到 export_jianying 导出引擎")

    out_dir = os.path.join(target_dir, "deliver", f"ep-{req.ep:03d}_jianying")
    try:
        ok, payload = export_jianying.export_jianying_project(
            project_dir=target_dir,
            episode_num=req.ep,
            out_dir=out_dir,
            install_to_app=False,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"导出剪映草稿失败: {exc}") from exc
    if not ok:
        raise HTTPException(status_code=400, detail=str(payload))
    return {
        "ok": True,
        "ep": req.ep,
        "draft_dir": os.path.relpath(payload["out_dir"], target_dir),
        "draft_name": payload.get("draft_name"),
        "fcpxml_path": os.path.relpath(payload["fcpxml_path"], target_dir),
        "srt_path": os.path.relpath(payload["srt_path"], target_dir),
        "total_shots": payload.get("total_shots"),
        "total_duration": payload.get("total_duration"),
        "message": f"第 {req.ep} 集剪映草稿已生成，可从交付目录下载",
    }
