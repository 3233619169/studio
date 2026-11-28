# -*- coding: utf-8 -*-
"""server/routers/video.py — 视频模型配置、外部成片导入与 Minimax H3 出片路由。"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from typing import Any, Dict, List, Optional

import httpx
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from server.api_contract import contract_router
from pydantic import BaseModel, Field

from server.config import load_config
from studio_core.storyboard_compiler import (
    VALID_RATIOS,
    VALID_RESOLUTIONS,
    load_storyboard,
    ratio_composition,
    resolve_project_format,
    storyboard_duration_issues,
)
from server.state import get_active_project_dir
from studio_core import video_model

router = contract_router(tags=["Video"])


class VideoModelRequest(BaseModel):
    video_model: str = Field(..., description="视频模型标识: seedance25 / seedance20 / h3")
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


def _legacy_studio_model(target_dir: str) -> str:
    """旧项目 ``studio_config.json`` 里的模型值，仅作一次性迁移源。"""
    cfg = _read_studio_config(os.path.join(target_dir, "studio_config.json"))
    models = cfg.get("models") if isinstance(cfg.get("models"), dict) else {}
    raw = str(models.get("video") or cfg.get("video_model") or "").strip()
    if not raw:
        return ""
    lowered = raw.lower()
    if lowered in video_model.VIDEO_MODELS:
        return lowered
    # 旧值可能写 provider 名（MiniMax-H3）或带连字符/版本号的 Seedance。
    if "h3" in lowered or "minimax" in lowered:
        return video_model.VIDEO_MODEL_H3
    if "seedance" in lowered:
        if "2.5" in lowered or "25" in lowered:
            return video_model.VIDEO_MODEL_SEEDANCE25
        return video_model.VIDEO_MODEL_SEEDANCE20
    return ""


def _meta_has_video_model(target_dir: str) -> bool:
    path = os.path.join(target_dir, "drama_meta.json")
    if not os.path.isfile(path):
        return False
    try:
        with open(path, "r", encoding="utf-8") as stream:
            meta = json.load(stream)
    except (OSError, ValueError):
        return False
    return isinstance(meta, dict) and "video_model" in meta


def _chapter_duration_notices(target_dir: str) -> Dict[str, Dict[str, List[str]]]:
    notices: Dict[str, Dict[str, List[str]]] = {}
    storyboard_dir = os.path.join(target_dir, "storyboard")
    if not os.path.isdir(storyboard_dir):
        return notices
    for name in sorted(os.listdir(storyboard_dir)):
        match = re.fullmatch(r"ch-(\d+)\.json", name)
        if not match:
            continue
        chapter = int(match.group(1))
        data = load_storyboard(target_dir, chapter)
        if data is None:
            continue
        errors = [issue.removeprefix("ERROR: ") for issue in storyboard_duration_issues(data, target_dir)]
        notices[str(chapter)] = {"warnings": [], "errors": errors}
    return notices


@router.get("/api/project/video-model")
async def get_video_model(
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    """项目当前视频模型：只认 ``drama_meta.video_model``，三档不折叠。

    旧项目首次读取时把 ``studio_config`` 的旧值迁移一次；没有旧值则返回默认 2.0。
    """
    target_dir = get_active_project_dir(project or drama)
    if not _meta_has_video_model(target_dir):
        legacy = _legacy_studio_model(target_dir)
        if legacy:
            video_model.write_video_model(target_dir, legacy)

    current = video_model.read_video_model(target_dir)
    return {
        "ok": True,
        "video_model": current,
        "raw_model": current,
        "options": list(video_model.video_model_options()),
        "segment_rule": video_model.rule_payload(video_model.segment_rule(current)),
        "episodes": _chapter_duration_notices(target_dir),
    }


@router.post("/api/project/video-model")
async def set_video_model(req: VideoModelRequest):
    """写入 ``drama_meta.video_model``；三档原样保存，不再折叠成 2.0。"""
    target_dir = get_active_project_dir(req.project or req.drama)
    requested = (req.video_model or "").strip().lower()
    if requested not in video_model.VIDEO_MODELS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的视频模型：{req.video_model}；可选 {' / '.join(video_model.VIDEO_MODELS)}",
        )

    chosen = video_model.write_video_model(target_dir, requested)
    # 兼容旧读法：studio_config 只做镜像，不再作为项目选择的真源。
    cfg_path = os.path.join(target_dir, "studio_config.json")
    cfg_data = _read_studio_config(cfg_path)
    models = cfg_data.get("models") if isinstance(cfg_data.get("models"), dict) else {}
    models["video"] = chosen
    cfg_data["models"] = models
    cfg_data["video_model"] = chosen
    _write_studio_config(cfg_path, cfg_data)

    return {
        "ok": True,
        "video_model": chosen,
        "raw_model": chosen,
        "options": list(video_model.video_model_options()),
        "segment_rule": video_model.rule_payload(video_model.segment_rule(chosen)),
        "episodes": _chapter_duration_notices(target_dir),
        "message": f"视频模型切换为 {chosen}",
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
        "message": f"第 {ep} 章第 {segment_id} 段成片视频导入成功",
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
    """Probe the configured ComfyUI instead of returning a hard-coded offline flag."""
    try:
        cfg = load_config(get_active_project_dir())
    except Exception:
        cfg = None
    default_url = (getattr(getattr(cfg, "comfyui", None), "base_url", "") or "http://127.0.0.1:8188")
    url = ((req.comfy_url if req else "") or default_url).strip().rstrip("/")
    if not url:
        return {"ok": False, "online": False, "url": "", "error": "未配置 ComfyUI 地址"}
    if not re.match(r"^https?://", url):
        url = "http://" + url

    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=3.0, trust_env=False) as client:
            response = await client.get(f"{url}/system_stats")
        elapsed = int((time.monotonic() - started) * 1000)
        if response.status_code != 200:
            return {
                "ok": False,
                "online": False,
                "url": url,
                "status_code": response.status_code,
                "elapsed_ms": elapsed,
                "error": response.text[:200] or f"HTTP {response.status_code}",
            }
        return {
            "ok": True,
            "online": True,
            "url": url,
            "status_code": response.status_code,
            "elapsed_ms": elapsed,
            "system_stats": response.json(),
        }
    except Exception as exc:
        elapsed = int((time.monotonic() - started) * 1000)
        return {
            "ok": False,
            "online": False,
            "url": url,
            "elapsed_ms": elapsed,
            "error": str(exc)[:300],
        }
