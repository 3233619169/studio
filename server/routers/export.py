# -*- coding: utf-8 -*-
"""server/routers/export.py — 剪映专业版原生草稿直出与工程目录浏览路由。"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any, Dict, Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(_ROOT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "scripts"))

try:
    import export_jianying
except ImportError:
    export_jianying = None

from server.state import get_active_project_dir

router = APIRouter(tags=["Export"])


class ExportJianyingRequest(BaseModel):
    ep: int = Field(default=1, description="集号")
    project: Optional[str] = None
    drama: Optional[str] = None


class OpenFolderRequest(BaseModel):
    path: Optional[str] = None
    project: Optional[str] = None
    drama: Optional[str] = None


@router.post("/api/export/jianying")
async def export_jianying_draft(req: ExportJianyingRequest):
    """一键直出剪映专业版原生草稿（自动装配已导入的 MP4 视频与对白字幕轨）。"""
    target_dir = get_active_project_dir(req.project or req.drama)

    if not export_jianying:
        raise HTTPException(status_code=500, detail="未找到 export_jianying 导出引擎")

    try:
        draft_dir = export_jianying.export_jianying_project(
            project_dir=target_dir,
            episode_num=req.ep,
            install_to_app=True,
        )
        return {
            "ok": True,
            "ep": req.ep,
            "draft_dir": str(draft_dir),
            "message": f"第 {req.ep} 集剪映草稿已成功装配并直出到剪映草稿库",
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"导出剪映草稿失败: {e}")


@router.post("/api/delivery/open-folder")
async def open_folder(req: OpenFolderRequest):
    """在 Windows 资源管理器中打开交付目录。"""
    target_dir = get_active_project_dir(req.project or req.drama)
    folder = req.path or os.path.join(target_dir, "deliver", "videos")

    if not os.path.isabs(folder):
        folder = os.path.join(target_dir, folder)

    os.makedirs(folder, exist_ok=True)
    real_folder = os.path.realpath(folder)

    try:
        if os.name == "nt":
            os.startfile(real_folder)
        else:
            subprocess.run(["xdg-open", real_folder], check=False)
        return {"ok": True, "path": real_folder}
    except Exception as e:
        return {"ok": False, "error": str(e), "path": real_folder}
