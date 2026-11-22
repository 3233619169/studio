# -*- coding: utf-8 -*-
"""server/routers/video.py — 视频模型配置、外部成片导入与 Minimax H3 出片路由。"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from server.api_contract import contract_router
from pydantic import BaseModel, Field

from server.core.provider_router import ProviderRouter
from server.core.storyboard_compiler import (
    VALID_RATIOS,
    VALID_RESOLUTIONS,
    ratio_composition,
    resolve_project_format,
)
from server.state import get_active_project_dir

router = contract_router(tags=["Video"])


class VideoModelRequest(BaseModel):
    video_model: str = Field(..., description="视频模型标识: seedance20 或 h3")
    project: Optional[str] = None
    drama: Optional[str] = None


class FormatRequest(BaseModel):
    project: Optional[str] = None
    drama: Optional[str] = None
    ratio: str = Field(..., description="16:9 / 4:3 / 1:1 / 3:4 / 9:16 / 21:9")
    resolution: str = Field(default="720p", description="480p / 720p / 1080p / 4k")


class ComfyTestRequest(BaseModel):
    comfy_url: Optional[str] = "http://127.0.0.1:8188"


class GenerateVideoRequest(BaseModel):
    project: Optional[str] = None
    ep: int = 1
    segment_id: int = 1
    prompt: str = ""
    engine: str = "minimax-h3"
    active_refs: Optional[Dict[str, str]] = None
    seconds: Optional[int] = 10


@router.get("/api/project/video-model")
async def get_video_model(
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    cfg_file = os.path.join(target_dir, "studio_config.json")
    model_name = "seedance20"

    if os.path.isfile(cfg_file):
        try:
            with open(cfg_file, "r", encoding="utf-8") as f:
                c = json.load(f)
            model_name = c.get("models", {}).get("video") or c.get("video_model") or "seedance20"
        except Exception:
            pass

    clean_key = "seedance20" if "seedance" in model_name.lower() else "h3"
    return {
        "ok": True,
        "video_model": clean_key,
        "raw_model": model_name,
    }


@router.post("/api/project/video-model")
async def set_video_model(req: VideoModelRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    cfg_file = os.path.join(target_dir, "studio_config.json")
    
    cfg_data = {}
    if os.path.isfile(cfg_file):
        try:
            with open(cfg_file, "r", encoding="utf-8") as f:
                cfg_data = json.load(f)
        except Exception:
            pass

    if "models" not in cfg_data:
        cfg_data["models"] = {}
    
    chosen = "seedance20" if "seedance" in req.video_model.lower() else "MiniMax-H3"
    cfg_data["models"]["video"] = chosen
    cfg_data["video_model"] = chosen

    with open(cfg_file, "w", encoding="utf-8") as f:
        json.dump(cfg_data, f, ensure_ascii=False, indent=2)

    return {
        "ok": True,
        "video_model": req.video_model,
        "message": f"视频模型切换为 {req.video_model}",
    }


def _read_studio_config(path: str) -> Dict[str, Any]:
    """保留未知键的读改写：studio_config 里还有别的模块在用，不做整包 model_dump。"""
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _write_studio_config(path: str, data: Dict[str, Any]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


@router.get("/api/project/format")
async def get_project_format(
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    fmt = resolve_project_format(target_dir)
    return {
        "ok": True,
        "ratio": fmt["ratio"],
        "resolution": fmt["resolution"],
        "composition": ratio_composition(fmt["ratio"]),
    }


@router.post("/api/project/format")
async def set_project_format(req: FormatRequest):
    ratio = (req.ratio or "").strip()
    resolution = (req.resolution or "").strip()
    if ratio not in VALID_RATIOS:
        raise HTTPException(status_code=400, detail=f"不支持的画幅比例：{ratio}")
    if resolution not in VALID_RESOLUTIONS:
        raise HTTPException(status_code=400, detail=f"不支持的分辨率：{resolution}")

    target_dir = get_active_project_dir(req.project or req.drama)
    cfg_path = os.path.join(target_dir, "studio_config.json")
    cfg = _read_studio_config(cfg_path)
    cfg["format"] = {"ratio": ratio, "resolution": resolution}
    _write_studio_config(cfg_path, cfg)
    return {
        "ok": True,
        "ratio": ratio,
        "resolution": resolution,
        "composition": ratio_composition(ratio),
        "message": f"画幅切换为 {ratio} / {resolution}",
    }


@router.post("/api/video/import-segment")
async def import_segment_video(
    file: UploadFile = File(...),
    ep: int = Form(...),
    segment_id: int = Form(...),
    project: Optional[str] = Form(None),
    drama: Optional[str] = Form(None),
):
    """【外部出片回填核心】支持用户在豆包/即梦等网页生成视频后直接拖拽到卡片，自动归一并注入剪映草稿。"""
    target_dir = get_active_project_dir(project or drama)
    v_dir = os.path.join(target_dir, "deliver", "videos")
    os.makedirs(v_dir, exist_ok=True)

    filename = f"seg_{ep:03d}_{segment_id:02d}.mp4"
    target_file = os.path.join(v_dir, filename)

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="上传的视频文件内容为空")

    with open(target_file, "wb") as f:
        f.write(content)

    rel_url = f"/deliver/videos/{filename}?v={int(time.time() * 1000)}"
    return {
        "ok": True,
        "video_url": rel_url,
        "target_file": os.path.relpath(target_file, target_dir).replace("\\", "/"),
        "message": f"第 {ep} 集第 {segment_id} 段成片视频导入成功",
    }


@router.post("/api/audio-video/generate-segment-video")
async def generate_segment_video(req: GenerateVideoRequest):
    """出片引擎未接线：诚实 fail-fast，不再假成功返回从未写盘的视频 URL。

    真引擎（即梦 API / ComfyUI 工作流）接入是独立专项；当前手动出片路径：
    导出本段参考图包（/storyboard/export-segment-assets），带提示词到视频模型网页端提交。
    """
    return {
        "ok": False,
        "ep": req.ep,
        "segment_id": req.segment_id,
        "error": "出片引擎尚未接线（fail-fast）：API 直出暂不可用。请下载本段参考图包，带提示词到即梦/H3 网页端手动提交。",
        "hint": "可用：下载参考图（export-segment-assets）+ 复制提示词；导入成片（import-segment）链路不受影响。",
    }


@router.get("/api/comfy/status")
@router.post("/api/comfy/test")
async def test_comfy_status(req: Optional[ComfyTestRequest] = None):
    return {
        "ok": False,
        "online": False,
        "error": "未连接本地 ComfyUI",
    }
