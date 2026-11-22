# -*- coding: utf-8 -*-
"""server/config.py — 强类型项目与全局配置管理器 (Pydantic v2)。"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class ModelsConfig(BaseModel):
    text: str = Field(default="", description="主要文本/编剧模型")
    script: str = Field(default="", description="分集剧本专用模型 (留空沿用 text)")
    reasoning: str = Field(default="deepseek-ai/DeepSeek-R1", description="分集规划推理模型")
    image: str = Field(default="black-forest-labs/FLUX.1-dev", description="资产生图模型")
    audio: str = Field(default="native-audiovisual", description="音频生成机制 (原生音视频)")
    video: str = Field(default="MiniMax-H3", description="视频大模型")


class FormatConfig(BaseModel):
    """成片画幅：提示词正文的「格式」行与前端提交设置共用这一份真源。"""
    ratio: str = Field(default="16:9", description="画幅比例 16:9 / 4:3 / 1:1 / 3:4 / 9:16 / 21:9")
    resolution: str = Field(default="720p", description="分辨率 480p / 720p / 1080p / 4k")


class ComfyUIConfig(BaseModel):
    enabled: bool = False
    base_url: str = "http://127.0.0.1:8188"
    workflow: Dict[str, Any] = Field(default_factory=dict)
    prompt_node: str = ""
    image_nodes: List[str] = Field(default_factory=list)
    duration_node: str = ""
    ratio_node: str = ""


class StudioConfig(BaseModel):
    api_base: str = "https://api.openai.com/v1"
    api_key: str = ""
    image_api_base: str = ""
    image_api_key: str = ""
    image_api_format: str = "auto"
    image_size_mode: str = "auto"
    image_resolution: str = "2k"
    image_size: str = "1024x1024"
    image_quality: str = "auto"
    image_stream: bool = True
    image_partial_images: int = 2
    models: ModelsConfig = Field(default_factory=ModelsConfig)
    format: FormatConfig = Field(default_factory=FormatConfig)
    reasoning_profile: str = "auto"
    reasoning_wire: str = ""
    script_reasoning_profile: str = ""
    script_max_tokens: int = 8000
    comfyui: ComfyUIConfig = Field(default_factory=ComfyUIConfig)
    provider: str = "custom"
    model: str = ""
    disable_image_model: bool = False
    comfy_url: str = "http://127.0.0.1:8188"


def get_config_path(root_dir: str) -> str:
    return os.path.join(root_dir, "studio_config.json")


def _apply_env_overrides(cfg: StudioConfig) -> StudioConfig:
    """Secrets come from the process environment; JSON keeps non-secret defaults."""
    from server.settings import get_settings

    settings = get_settings()
    if settings.text_api_base:
        cfg.api_base = settings.text_api_base
    if settings.text_api_key:
        cfg.api_key = settings.text_api_key
    if settings.image_api_base:
        cfg.image_api_base = settings.image_api_base
    if settings.image_api_key:
        cfg.image_api_key = settings.image_api_key
    return cfg


def load_config(root_dir: str) -> StudioConfig:
    cfg_path = get_config_path(root_dir)
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return _apply_env_overrides(StudioConfig.model_validate(data))
        except Exception:
            pass
    return _apply_env_overrides(StudioConfig())


def save_config(cfg: StudioConfig | Dict[str, Any], root_dir: str) -> bool:
    cfg_path = get_config_path(root_dir)
    if isinstance(cfg, StudioConfig):
        data = cfg.model_dump()
    else:
        # validate through StudioConfig to ensure shape
        data = StudioConfig.model_validate(cfg).model_dump()

    # Never write secrets back into project JSON when the env is the source of truth.
    from server.settings import get_settings
    settings = get_settings()
    if settings.text_api_key:
        data["api_key"] = ""
    if settings.image_api_key:
        data["image_api_key"] = ""

    tmp_path = cfg_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, cfg_path)
    return True
