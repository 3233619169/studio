# -*- coding: utf-8 -*-
"""server/config.py — 强类型项目与全局配置管理器 (Pydantic v2)。"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class ModelsConfig(BaseModel):
    text: str = Field(default="", description="主要文本/编剧模型")
    script: str = Field(default="", description="分章剧本专用模型 (留空沿用 text)")
    reasoning: str = Field(default="deepseek-ai/DeepSeek-R1", description="章节规划推理模型")
    image: str = Field(default="black-forest-labs/FLUX.1-dev", description="资产生图模型")
    audio: str = Field(default="native-audiovisual", description="音频生成机制 (原生音视频)")
    video: str = Field(
        default="seedance20",
        description="兼容镜像/提供商默认；项目实际选择以 drama_meta.json.video_model 为准",
    )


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
    # 剧本生成思考深度（openai_reasoning_effort，none/low/medium/high/max）；空 = 不传沿用网关默认。
    # 深度推理模型（spark-x2.6）思考与正文共享输出预算：Chat 通道该参数收下但不生效，
    # Responses 通道真实生效（2026-11-24 探针实测 none→0 思考 token、low→385），长文创作建议 low 压思考
    script_reasoning_effort: str = ""
    # 文本通道输出预算（C-BUDGET@3 不设限语义，替换 C-BUDGET@2 的设大值路线）：
    # None/0/负值 = 不传 max_tokens 参数（模型自然写完，不设限）；>0 = 显式传值
    # （既有行为，保留给需要硬上限的场合：溢出护栏全部生效——正文空提档 +
    # length 异常提档，cap 100000 封顶）。
    # 探针实证（2026-11-24）：Responses 通道不传 max_output_tokens，真实原文创作任务
    # 3772 token 自然完成（status=completed、incomplete_details=None）——网关无小默认值
    # 拦截。行业主流（OpenAI Playground / LangChain / Vercel AI SDK）对长文本创作默认
    # 不传该参数：计费按实际生成 token，上限不省成本，截断事故源恰恰是设小。
    script_max_tokens: Optional[int] = None
    # 文本通道协议：openai_responses（默认，讯飞 Responses 端点，reasoning.effort 真实生效）
    # 或 openai_chat（既有 Chat Completions）；其余值按 openai_chat 处理并告警
    script_protocol: str = "openai_responses"
    # Responses 端点 base（空 = 由 api_base 派生：/v2 结尾 → /v1）；OpenAI SDK 在其后拼 /responses
    script_responses_api_base: str = ""
    # 剧本生成输出模式（C-OUTMODE@1）：tool = Responses 通道 tool-call 强制
    # ScriptDraftSchema 结构化输出（生成期第 0 层约束，正文无逐字流）；
    # text = 既有逐字流 + 事后校验（应急回退）。未知值按 text 处理并告警。
    script_output_mode: str = "tool"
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
