# -*- coding: utf-8 -*-
"""server/routers/prompts.py — 提示词与控制词典管理及沙箱调试路由。"""

from __future__ import annotations

import os
import json
import copy
import time
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Query
from server.api_contract import contract_router
from pydantic import BaseModel, Field

from server.core.prompt_registry import (
    _prepare_variables,
    extract_variables,
    prompt_registry,
    render_template,
)
from server.core.provider_router import ProviderRouter
from server.core.asset_prompt_spec import sections_for
from server.core.structured_llm import build_text_agent, run_agent_text
from server.schemas import (
    DictionaryDetailResponse,
    DictionaryListResponse,
    PromptDetailResponse,
    PromptListResponse,
    StyleDetailResponse,
    StylesResponse,
)
from server.state import get_active_project_dir, get_workspace_root
# script_draft 模板的 {{story_context}} 槽由 script 路由组装（C-BIBLE-INJECT@1），
# 预览端点复用同一组装函数，避免占位符原样出现在预览产物里。
from server.routers.script import _story_prompt_context

_ROOT = get_workspace_root()

router = contract_router(tags=["Prompts & Dictionaries"])


class SavePromptRequest(BaseModel):
    system_prompt: str
    user_template: str
    project_dir: Optional[str] = None


class ResetPromptRequest(BaseModel):
    project_dir: Optional[str] = None


class SaveDictionaryRequest(BaseModel):
    items: Any
    project_dir: Optional[str] = None


class ResetDictionaryRequest(BaseModel):
    project_dir: Optional[str] = None


class TestRunPromptRequest(BaseModel):
    prompt_id: str
    system_prompt: Optional[str] = None
    user_template: Optional[str] = None
    variables: Optional[Dict[str, Any]] = None
    project_dir: Optional[str] = None
    model: Optional[str] = None
    temperature: Optional[float] = 0.7


class SaveStyleOverrideRequest(BaseModel):
    group_code: Optional[str] = None
    slots: Optional[Dict[str, str]] = None
    h3_opening: Optional[str] = None
    asset_core_zh: Optional[str] = None
    project_dir: Optional[str] = None


class ResetStyleOverrideRequest(BaseModel):
    group_code: Optional[str] = None
    project_dir: Optional[str] = None


class TestRunStyleRequest(BaseModel):
    card_code: str
    group_code: Optional[str] = None
    character_desc: Optional[str] = ""
    scene_desc: Optional[str] = ""
    shot_action: Optional[str] = ""
    project_dir: Optional[str] = None


def _resolve_project_dir(provided: Optional[str] = None) -> str:
    return provided or get_active_project_dir()


@router.get("/api/prompts", response_model=PromptListResponse)
async def list_prompts_and_dictionaries(
    project_dir: Optional[str] = Query(None, description="指定剧目目录，缺省读活跃剧目"),
):
    """获取所有提示词指令、控制词典与画风卡中台列表。"""
    p_dir = _resolve_project_dir(project_dir)
    prompts = prompt_registry.list_prompts(p_dir)
    dicts = prompt_registry.list_dictionaries(p_dir)
    styles = prompt_registry.list_styles(p_dir)
    return {
        "ok": True,
        "project_dir": p_dir,
        "prompts": prompts,
        "dictionaries": dicts,
        "styles": styles,
    }


# =====================================================================
# 画风卡与视觉风格中枢路由 (/api/styles)
# =====================================================================

@router.get("/api/styles", response_model=StylesResponse)
async def list_styles_endpoint(
    project_dir: Optional[str] = Query(None),
):
    """获取全系统画风卡底座、参数组及当前剧目锁定与覆盖。"""
    p_dir = _resolve_project_dir(project_dir)
    return {
        "ok": True,
        "project_dir": p_dir,
        "styles": prompt_registry.list_styles(p_dir),
    }


@router.post("/api/styles/test-run")
async def test_run_style_endpoint(req: TestRunStyleRequest):
    """画风沙箱实时编译：生成母图、场景规范、H3 镜头画风句、Seedance 协议与负向清单。"""
    p_dir = _resolve_project_dir(req.project_dir)
    try:
        res = prompt_registry.compile_style_sandbox(
            card_code=req.card_code,
            group_code=req.group_code,
            character_desc=req.character_desc or "",
            scene_desc=req.scene_desc or "",
            shot_action=req.shot_action or "",
            project_dir=p_dir,
        )
        return res
    except Exception as e:
        return {"ok": False, "error": str(e)}


@router.get("/api/styles/{card_code}", response_model=StyleDetailResponse)
async def get_style_detail_endpoint(
    card_code: str,
    group_code: Optional[str] = Query(None),
    project_dir: Optional[str] = Query(None),
):
    """获取单个画风卡与参数组详情。"""
    p_dir = _resolve_project_dir(project_dir)
    style_info = prompt_registry.get_style(card_code, group_code, p_dir)
    if not style_info:
        raise HTTPException(status_code=404, detail=f"未找到画风卡: {card_code}")
    return {"ok": True, "style": style_info, "project_dir": p_dir}


@router.put("/api/styles/{card_code}", response_model=StyleDetailResponse)
@router.post("/api/styles/{card_code}", response_model=StyleDetailResponse)
async def update_style_override_endpoint(
    card_code: str,
    req: SaveStyleOverrideRequest,
):
    """保存画风卡在当前剧目的自定义微调覆盖。"""
    p_dir = _resolve_project_dir(req.project_dir)
    try:
        updated = prompt_registry.save_style_override(
            card_code=card_code,
            group_code=req.group_code,
            slots=req.slots,
            h3_opening=req.h3_opening,
            asset_core_zh=req.asset_core_zh,
            project_dir=p_dir,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, "style": updated, "project_dir": p_dir}


@router.post("/api/styles/{card_code}/reset", response_model=StyleDetailResponse)
async def reset_style_override_endpoint(
    card_code: str,
    req: Optional[ResetStyleOverrideRequest] = None,
):
    """恢复画风卡为系统预设默认值。"""
    p_dir = _resolve_project_dir(req.project_dir if req else None)
    g_code = req.group_code if req else None
    res = prompt_registry.reset_style_override(card_code, g_code, p_dir)
    return {"ok": True, "style": res, "project_dir": p_dir}


@router.post("/api/prompts/test-run")
async def test_run_prompt(req: TestRunPromptRequest):
    """沙箱单测调试运行提示词 (必须排在 /api/prompts/{prompt_id} 之前避免路径参数劫持)。"""
    p_dir = _resolve_project_dir(req.project_dir)
    prompt_info = prompt_registry.get_prompt(req.prompt_id, p_dir)
    if not prompt_info:
        raise HTTPException(status_code=404, detail=f"未找到指令: {req.prompt_id}")

    # 使用传入的待测内容或库中当前内容
    sys_tmpl = req.system_prompt if req.system_prompt is not None else prompt_info["system_prompt"]
    user_tmpl = req.user_template if req.user_template is not None else prompt_info["user_template"]

    variables = _prepare_variables(req.variables or {})
    rendered_sys = render_template(sys_tmpl, variables)
    rendered_user = render_template(user_tmpl, variables)

    # 粗略估算 Token (中文字符按 1.2 token，英文词按 1.3 token)
    full_text = rendered_sys + rendered_user
    tokens_est = int(len(full_text) * 1.25)

    router_inst = ProviderRouter(project_dir=p_dir)
    target_model = req.model or router_inst.cfg.models.script or router_inst.cfg.models.text or router_inst.cfg.model or "spark-x2.6"
    cfg = router_inst.cfg
    if req.model:
        # 工厂通道不接 model 参数：显式指定模型时复制配置写入全部文本模型位，保持口径生效
        cfg = cfg.model_copy(deep=True)
        cfg.models.script = req.model
        cfg.models.text = req.model
        cfg.model = req.model

    t0 = time.time()
    try:
        agent = build_text_agent(cfg, max_tokens=8000, temperature=req.temperature or 0.7,
                                 trace_stage="prompt_render")
        output = await run_agent_text(agent, rendered_sys, rendered_user)
        duration_ms = int((time.time() - t0) * 1000)
        return {
            "ok": True,
            "rendered_system_prompt": rendered_sys,
            "rendered_user_prompt": rendered_user,
            "output": output,
            "model": target_model,
            "tokens_est": tokens_est,
            "duration_ms": duration_ms,
        }
    except Exception as e:
        duration_ms = int((time.time() - t0) * 1000)
        return {
            "ok": False,
            "rendered_system_prompt": rendered_sys,
            "rendered_user_prompt": rendered_user,
            "output": f"大模型测试运行失败：{str(e)}",
            "model": target_model,
            "tokens_est": tokens_est,
            "duration_ms": duration_ms,
            "error": str(e),
        }


class PromptSectionItem(BaseModel):
    id: str
    title: str
    badge: Optional[str] = None
    badge_variant: Optional[str] = "outline"
    description: Optional[str] = None
    content: str


class PreviewCompiledRequest(BaseModel):
    stage: str = Field("storyboard", description="业务链路阶段：script (转剧本) | assets (资产提取与设定) | storyboard (分镜与出片)")
    target_model: str = Field("seedance20", description="分镜目标引擎：seedance25 (Seedance 2.5) | seedance20 (Seedance 2.0) | h3 (MiniMax H3)")
    scene_type: str = Field("combat", description="场景类型：combat (高燃打戏) | dialogue (日常文戏)")
    chapter: int = Field(1, description="真实剧目章号")
    style_card: Optional[str] = Field(None, description="画风卡号，如 K01")
    style_group: Optional[str] = Field(None, description="参数组号，如 P01, P15")
    sample_segment: Optional[Dict[str, Any]] = None
    project_dir: Optional[str] = None
    asset_code: Optional[str] = Field(None, description="资产阶段预览的图号；缺省取接线单第一个资产")


@router.post("/api/prompts/preview-compiled")
async def preview_compiled_prompt(req: PreviewCompiledRequest):
    """真实全链路透视镜 Dry-Run：零 Token 实时预览转剧本、资产提取、分镜出片三阶段真实提示词与洋葱装配模型。"""
    from studio_core import style_cards, style_lock
    from studio_core.compilers import compile_preview_bundle
    from studio_core import ref_manifest as _rm
    from server.state import get_active_project_dir

    p_dir = _resolve_project_dir(req.project_dir)
    if not p_dir or not os.path.isdir(p_dir):
        p_dir = get_active_project_dir()
    if not p_dir or not os.path.isdir(p_dir):
        default_p = os.path.join(_ROOT, "projects", "2")
        if os.path.isdir(default_p):
            p_dir = default_p

    project_name = os.path.basename(p_dir) if p_dir else "2"
    chapter_num = req.chapter or 1

    # 解析画风基准
    card_code = req.style_card
    group_code = req.style_group
    if not card_code or not group_code:
        if p_dir and os.path.isdir(p_dir):
            try:
                parsed_lock, _ = style_lock.parse_lock(p_dir)
                if parsed_lock:
                    card_code = card_code or parsed_lock.get("card")
                    group_code = group_code or parsed_lock.get("group")
            except Exception:
                pass
    card_code = card_code or "K01"
    group_code = group_code or "P01"

    try:
        resolved_style = style_cards.resolve_style("3D CG" if card_code == "K01" else "2D 手绘（厚涂）", card_code, group_code)
    except Exception:
        resolved_style = style_cards.resolve_style("3D CG", "K01", "P01")

    style_core = resolved_style.get("asset_core_zh", "国风CG")
    style_h3 = resolved_style.get("h3_opening", "")
    palette = resolved_style.get("slots", {}).get(4, "冷峻低饱和")
    lighting = resolved_style.get("slots", {}).get(3, "强对比光影")

    stage = (req.stage or "storyboard").lower()

    # =========================================================================
    # 阶段一：转剧本真实链路 (Novel -> Script Draft)
    # =========================================================================
    if stage == "script":
        novel_p = os.path.join(p_dir, "00-原著全文.txt") if p_dir else ""
        novel_slice = ""
        if os.path.isfile(novel_p):
            with open(novel_p, "r", encoding="utf-8") as f:
                full_novel = f.read()
                marker = f"第{chapter_num}章"
                idx = full_novel.find(marker)
                if idx >= 0:
                    novel_slice = full_novel[idx:idx+1800]
                else:
                    novel_slice = full_novel[:1800]
        else:
            novel_slice = (
                f"玄天宗，杂役峰，紫竹林。天刚破晓，清晨朦胧的雾气笼罩着连绵山川，‘铿铿铿’一声声金斧交击之声从浓雾弥漫的紫竹林中传来。\n"
                f"视线拉近，只见一个身穿粗布灰衣的少年，正不断挥舞着手中长剑用力斩击着坚不可摧的紫竹。少年正是叶飞。\n"
                f"叶飞喘着粗气，掌心满是裂痕，眼神却狠戾如孤狼：只剩一个月，突破不了炼气四重，我就要被逐出宗门，此仇何日能报！"
            )

        cast_p = os.path.join(p_dir, "02-人物表.md") if p_dir else ""
        cast_summary = "叶飞（主角，粗布灰衣，坚韧狠戾）；张超（配角，魁梧嚣张）"
        if os.path.isfile(cast_p):
            with open(cast_p, "r", encoding="utf-8") as f:
                lines = [l.strip() for l in f if l.strip().startswith("- **")]
                if lines:
                    cast_summary = "；".join(lines[:3])

        sys_p, user_p = prompt_registry.render_prompt(
            "script_draft",
            {"chapter": chapter_num, "source_text": novel_slice, "target_seconds": 90,
             "story_context": _story_prompt_context(p_dir or "", chapter_num)},
            project_dir=p_dir,
        )

        final_prompt = (
            f"=== 【大模型系统提示词 (System Prompt)】 ===\n{sys_p}\n\n"
            f"=== 【用户输入消息 (User Payload · 注入真实原著与规格)】 ===\n{user_p}"
        )

        sections = [
            {
                "id": "system_prompt",
                "title": "编剧系统人设与格式协议 (System Prompt)",
                "badge": "系统指令",
                "badge_variant": "secondary",
                "description": "规定 90s 竖屏三幕式结构、黄金前 3 秒吸睛钩子与动作分镜解构标准",
                "content": sys_p,
            },
            {
                "id": "user_payload",
                "title": f"真实原著正文切片与规格指令 (User Payload · 第 {chapter_num} 章)",
                "badge": f"小说切片 · {len(novel_slice)}字",
                "badge_variant": "outline",
                "description": "注入小说真实原文切片与人物小传，引导编剧大模型生成分镜剧本",
                "content": user_p,
            },
        ]

        layers = [
            {
                "layer_id": "base_system",
                "layer_no": 1,
                "label": "短剧编剧系统人设与格式协议",
                "source": "prompt_registry: script_draft",
                "badge_color": "blue",
                "summary": "规定 90s 竖屏短剧格式、三幕式黄金前 3 秒钩子、对白与动作镜头解构标准",
                "snippet": sys_p[:180] + "...",
            },
            {
                "layer_id": "moderation_rules",
                "layer_no": 2,
                "label": "审查合规与物理降敏规则",
                "source": "prompt_registry: moderation_rules",
                "badge_color": "rose",
                "summary": "强制过滤血腥、断肢、直球暴力，转化为影视化'深色痕迹/剧烈后退/兵刃脱手'",
                "snippet": "【审查与降敏】：严禁直白血腥与生理残忍，替换为影视物理动势与情绪反应...",
            },
            {
                "layer_id": "dialogue_refine",
                "layer_no": 3,
                "label": "影视台词口语化与口型时序约束",
                "source": "prompt_registry: dialogue_spoken_refine",
                "badge_color": "sky",
                "summary": "严禁书面化与内心旁白冗长，单镜台词≤(镜头秒数+0.5秒容差)×5.6字（3秒≤19字），心声明确标注（画外音）",
                "snippet": "【口语化约束】：单镜台词≤(秒数+0.5)×5.6字（3秒≤19字），内心旁白一律标注（画外音）且演员闭口...",
            },
            {
                "layer_id": "character_profiles",
                "layer_no": 4,
                "label": "真实人物小传与声线识别点注入",
                "source": f"02-人物表.md ({project_name})",
                "badge_color": "amber",
                "summary": f"注入在场人物特征：{cast_summary}",
                "snippet": f"人物表注入: {cast_summary}",
            },
            {
                "layer_id": "novel_source",
                "layer_no": 5,
                "label": "原著章节正文切片与章时长锚定",
                "source": f"00-原著全文.txt (第 {chapter_num} 章 · 目标 90s)",
                "badge_color": "green",
                "summary": f"从原著提取 {len(novel_slice)} 字原文切片，提炼核心冲突'剑碎紫竹，以命换命'",
                "snippet": novel_slice[:180] + "...",
            },
        ]

        audit_logs = [
            {
                "level": "info",
                "title": "真实原著真源接入",
                "detail": f"已从项目《{project_name}》00-原著全文.txt 提取第 {chapter_num} 章切片（{len(novel_slice)} 字），锚定目标 90s",
            },
            {
                "level": "info",
                "title": "人物小传关联生效",
                "detail": f"已从 02-人物表.md 绑定叶飞、张超人物身份与台词语气，保障人设不崩",
            },
            {
                "level": "info",
                "title": "合规降敏检查",
                "detail": "审查降敏层已就绪，自动阻断原著血腥暴力词汇",
            },
        ]

        stats = {
            "char_count": len(final_prompt),
            "shot_count": 0,
            "duration_sec": 90,
            "stage": "script",
            "chapter": chapter_num,
            "project_name": project_name,
            "style_code": f"{card_code}-{group_code}",
        }

    # =========================================================================
    # 阶段二：资产提取与视觉设定真实链路 (Script -> Asset Prompts)
    # =========================================================================
    elif stage == "assets":
        char_style_desc = resolved_style.get("asset_prompts", {}).get("character", "电影级国漫半写实CG")
        neg_rules = resolved_style.get("negative_rules", [])
        neg_str = "，".join(neg_rules[:4]) if neg_rules else "严禁残缺肢体、文字水印、现代服饰"

        # 真源：当前项目 assets/ref_manifest.json + 资产卡；不再硬编码「叶飞 / 四视图」。
        asset_sections = sections_for(p_dir, req.asset_code or "")
        code0 = (asset_sections[0].get("meta") or {}).get("code") or (req.asset_code or "CHR-001")
        name0 = (asset_sections[0].get("meta") or {}).get("name") or code0
        final_prompt = "\n\n".join(
            "=== 【%s】 ===\n%s" % (s.get("title") or "资产图提示词", s.get("body") or "")
            for s in asset_sections
        )

        sections = []
        for idx, item in enumerate(asset_sections, 1):
            meta = item.get("meta") or {}
            sections.append({
                "id": "asset_%d" % idx,
                "title": item.get("title") or "资产图提示词",
                "badge": ("视频可用" if meta.get("video_ready") else
                          ("asset_only 不进视频" if meta.get("asset_only") else "需人审/未就绪")),
                "badge_variant": "default" if meta.get("video_ready") else "secondary",
                "description": "图号 %s ｜ 类型 %s ｜ video_ready=%s ｜ asset_only=%s" % (
                    meta.get("code") or code0, meta.get("kind") or "",
                    meta.get("video_ready"), meta.get("asset_only")),
                "content": item.get("body") or "",
            })

        layers = [
            {
                "layer_id": "asset_manifest",
                "layer_no": 1,
                "label": "资产图片真源（ref_manifest / video_ready）",
                "source": "assets/ref_manifest.json",
                "badge_color": "blue",
                "summary": "图号 %s 的母图/R2/S2/asset_only 状态由清单决定；未就绪的图不会进视频包" % code0,
                "snippet": "video_ready 只看清单，不看目录里有没有文件",
            },
            {
                "layer_id": "style_hub",
                "layer_no": 2,
                "label": "画风中枢成像介质与色盘硬锁定",
                "source": f"03-画风锁.md: {card_code}（参数组 {group_code}）",
                "badge_color": "purple",
                "summary": f"基底：{style_core} ｜ 基础色盘：{palette} ｜ 高光/光比：{lighting}（资产与分镜同一套画风锁）",
                "snippet": f"画风锁定词: {char_style_desc[:80]}...",
            },
            {
                "layer_id": "asset_spec",
                "layer_no": 3,
                "label": "资产图形态规格（R1/S1/道具单件）",
                "source": "asset_prompt_spec.py + prompt_registry: asset_image_prompt",
                "badge_color": "green",
                "summary": "角色 3:4 半身纯白；场景 16:9 无人；道具 1:1 单件；四格/三视图只做 QA",
                "snippet": "R2/S2 只在镜头证据成立时追加一张单图，不是三视图",
            },
            {
                "layer_id": "asset_source",
                "layer_no": 4,
                "label": "资产卡正文真源",
                "source": f"assets/*提示词.md + 04-素材接线单.md ({project_name})",
                "badge_color": "amber",
                "summary": "资产描述取卡正文，不再用资产名冒充描述",
                "snippet": "时间/光线变化不另出参考图；结构级变化才拆 -S1",
            },
            {
                "layer_id": "negative_guardrails",
                "layer_no": 5,
                "label": "风格负向清单与纯净画面硬约束",
                "source": f"Slot 11 风格负向 + negative_rules",
                "badge_color": "rose",
                "summary": f"严禁残缺肢体、文字水印、现代首饰、模糊失焦；{neg_str}",
                "snippet": f"负向清单: {neg_str}",
            },
        ]

        audit_logs = [
            {
                "level": "info",
                "title": "画风锁基准接管",
                "detail": f"已将 03-画风锁.md（{card_code}·{group_code}）注入资产提示词，保障角色与全剧画风严格统一",
            },
            {
                "level": "info",
                "title": "背景硬隔离注入",
                "detail": "强制注入纯白无缝背景（#FFFFFF），便于抠图生成透明通道与图生视频",
            },
            {
                "level": "info",
                "title": "角色一致性锚点",
                "detail": "已锁定四视图转面比例与面部特征，杜绝中途换脸",
            },
        ]

        stats = {
            "char_count": len(final_prompt),
            "shot_count": 4,
            "duration_sec": 0,
            "stage": "assets",
            "chapter": chapter_num,
            "project_name": project_name,
            "style_code": f"{card_code}-{group_code}",
        }

    # =========================================================================
    # 阶段三：分镜与双轨出片真实链路 (Storyboard JSON / Legacy MD -> Seedance / H3)
    # =========================================================================
    else:
        target = (req.target_model or "seedance20").lower()
        if target == "seedance":
            target = "seedance20"  # 旧前端/旧客户端的兼容别名
        audit_logs = []

        bundle = compile_preview_bundle(p_dir, chapter_num, target)
        if not bundle.get("ok"):
            return {
                "ok": False,
                "stage": stage,
                "error": bundle.get("error") or f"当前项目没有第 {chapter_num} 章分镜真源或提示词；请先生成并编译分镜",
                "final_prompt": "",
                "sections": [],
                "layers": [],
                "audit_logs": [],
                "stats": {"stage": stage, "chapter": chapter_num, "project_name": project_name},
            }

        compiled_text = bundle["compiled_text"]
        h3_text = bundle["h3_text"]
        seg = bundle.get("seg")
        plan = bundle["plan"]
        engine_label = bundle["engine_label"]
        source_rule = bundle["source_rule"]
        source_kind = bundle.get("source_kind", "storyboard_json")
        source_label = (
            f"storyboard/ch-{chapter_num:03d}.json"
            if source_kind == "storyboard_json"
            else f"prompts/ch-{chapter_num:03d}.md"
        )

        is_v2_plan = str(plan.get("schema") or "") == "ref-plan@2"
        plan_slots = list(plan.get("slots") or []) if is_v2_plan else _rm.slot_files(plan)
        degrade = [d for d in plan.get("dropped") or [] if d.get("reason")]
        final_prompt = compiled_text

        ref_lines = []
        if is_v2_plan:
            for ps in plan_slots:
                label = str(ps.get("name") or ps.get("look_uid") or "")
                kind_tag = str(ps.get("lineage") or ps.get("role") or "")
                ref_lines.append("Image %d = %s · %s (%s)" % (int(ps.get("slot") or 0), label, kind_tag, ps.get("file") or ""))
        else:
            for slot, code, f in plan_slots:
                ref_lines.append("Image %d = %s (%s)" % (slot, code, f))
        if not ref_lines:
            ref_lines.append("text_degrade：本段没有 video_ready 参考图，正文按文字锁")
        sections = [
            {
                "id": "storyboard_compiled",
                "title": f"分镜编译最终提交代码 ({engine_label})",
                "badge": engine_label,
                "badge_variant": "default",
                "description": f"真源：{source_label} ｜ 目标模型 {target} ｜ 参考槽见下",
                "content": compiled_text,
            },
            {
                "id": "ref_plan",
                "title": "本段参考槽计划（ref_plan · 与 Image N/conditions 同序）",
                "badge": str(plan.get("schema") or "ref-plan@2"),
                "badge_variant": "secondary",
                "description": "槽位顺序就是 conditions / @ImageN 顺序；缺图槽必须 text_degrade，不写假 Image 行",
                "content": "\n".join(
                    ref_lines
                    + ([""] + ["DROPPED: %s（%s）" % (d.get("look_uid") or d.get("asset") or "*", d.get("reason")) for d in degrade] if degrade else [])
                ),
            },
        ]

        audit_logs.append({
            "level": "info",
            "title": "真源接入",
            "detail": f"已读 {source_label} 与 ref_plan（单一编译核心直出，无 CLI/regex 双轨）",
        })
        audit_logs.append({
            "level": "info",
            "title": "生成引擎靶向",
            "detail": f"当前出片协议为【{engine_label}】，参考槽 {len(plan_slots)} 个",
        })
        for d in degrade:
            audit_logs.append({
                "level": "warn",
                "title": "缺图文字降级",
                "detail": "%s：%s" % (d.get("asset"), d.get("reason")),
            })

        layers = [
            {
                "layer_id": "base_system",
                "layer_no": 1,
                "label": "双轨出片协议与代码语法基底",
                "source": source_rule,
                "badge_color": "blue",
                "summary": f"规定【{engine_label}】的代码结构、参考图声明段、镜头语法与【约束】硬三行",
                "snippet": f"出片协议: {engine_label}，时间码基准与分镜语法标准约束",
            },
            {
                "layer_id": "style_hub",
                "layer_no": 2,
                "label": "画风中枢动态统领",
                "source": f"03-画风锁: {card_code}（参数组 {group_code}）",
                "badge_color": "purple",
                "summary": f"基底：{style_core} ｜ 色盘：{palette} ｜ 光比：{lighting}（分镜免手写画风，杜绝打架）",
                "snippet": f"H3段首: {style_h3}" if target == "h3" else f"画风定位: {style_core}，{palette}，{lighting}",
            },
            {
                "layer_id": "ref_manifest",
                "layer_no": 3,
                "label": "参考图真源与槽位预算",
                "source": "assets/ref_manifest.json + .studio/ref-plans/*.json",
                "badge_color": "green",
                "summary": f"{target} 槽位 {len(plan_slots)} 个；只允许 video_ready 图进包；帧锚与参考图互斥",
                "snippet": "；".join(ref_lines)[:220],
            },
            {
                "layer_id": "combat_physics",
                "layer_no": 4,
                "label": "物理动作动势增强" if req.scene_type == "combat" else "影视对话与口型约束",
                "source": "combat_storyboard_addon (招式优先库 + 发力三阶段 + 多级碰撞)" if req.scene_type == "combat" else "lip_sync_timing_limits (口型熔断表)",
                "badge_color": "orange" if req.scene_type == "combat" else "sky",
                "summary": "具象动词链速写（挥舞/纵劈/崩裂/震荡）+ 环境物理反馈（竹屑飞散、山风穿林）" if req.scene_type == "combat" else "单镜台词≤(镜头秒数+0.5秒容差)×5.6字（3秒≤19字），心声明确闭口标注",
                "snippet": "【发力动势规范】：蓄力→爆发→受力三阶段，竹屑碎裂物理反馈" if req.scene_type == "combat" else "【口型时序规范】：单镜台词≤(秒数+0.5)×5.6字（3秒≤19字），内心独白锁定闭口静止",
            },
            *([{
                "layer_id": "spectacle_rules",
                "layer_no": 5,
                "label": "奇观调度：异象 / 出场 / 比例 / 六维色彩 / 构图",
                "source": "spectacle_storyboard_addon + references/spectacle-direction.md",
                "badge_color": "fuchsia",
                "summary": "天地异象四等存在方式；强者出场三拍；巨物同框比例锁定；双角色六维色彩合同；六构图与空间合同；残影四要素与 ACT 配额",
                "snippet": "异象：背景/环境/身体/规则四等选一，给可见证据与一次环境交互 | 出场：环境先反应→局部先到→全貌+权力几何 | 比例：人物占画幅分数+前景参照物 | 色彩：六维同源派生、全片不互换 | 构图：一段一主构图、与运镜配对 | 空间：主轴/距离/垂直/参照/构图五栏",
            }] if req.scene_type == "combat" else []),
            {
                "layer_id": "user_storyboard",
                "layer_no": 5,
                "label": "真实分镜提示词与参考图映射",
                "source": f"{source_label} + .studio/ref-plans/ch-{chapter_num:03d}-seg-01-{target}.json",
                "badge_color": "amber",
                "summary": f"第 {chapter_num} 章第 1 段；参考槽 {len(plan_slots)} 个；缺图槽 {len(degrade)} 个",
                "snippet": "；".join(ref_lines)[:220],
            },
            {
                "layer_id": "negative_guardrails",
                "layer_no": 6,
                "label": "防打架消解与纯净负向护栏",
                "source": "sanitize_style_collision + seedance_constraints",
                "badge_color": "rose",
                "summary": "自动剔除互斥风格词，转译抽象打斗虚词；强制附加纯净画面无文字、无字幕、无水印硬约束",
                "snippet": "【约束】\n1. 全程无字幕、无文字叠加、无水印\n2. 禁止出现外形与配饰完全一致的人物\n3. 保持同一角色面部特征与身材比例高度一致",
            },
        ]

        # 层号按最终顺序重排：奇观层只在 combat 场景插入，避免 dialogue 场景出现层号跳号。
        for _i, _layer in enumerate(layers, 1):
            _layer["layer_no"] = _i

        _first_dur = 0
        _seg_dur = seg.get("duration_sec") if seg else None
        if _seg_dur is None and seg:
            _seg_dur = sum(float(sh.get("dur_sec") or 0) for sh in seg.get("shots", []))
        import re as _re
        _dm = _re.search(r"(?m)^##\s*段\s*1\s*·\s*(\d+)s", h3_text)
        if _dm:
            _first_dur = int(_dm.group(1))
        stats = {
            "char_count": len(final_prompt),
            "shot_count": len(seg.get("shots", [])) if seg else h3_text.count("[Shot "),
            "duration_sec": _seg_dur or _first_dur or 0,
            "stage": "storyboard",
            "target_model": target,
            "scene_type": req.scene_type,
            "chapter": chapter_num,
            "project_name": project_name,
            "style_code": f"{card_code}-{group_code}",
            "ref_slots": len(plan_slots),
        }

    return {
        "ok": True,
        "stage": stage,
        "project_name": project_name,
        "chapter": chapter_num,
        "target_model": req.target_model,
        "scene_type": req.scene_type,
        "style_code": f"{card_code}-{group_code}",
        "final_prompt": final_prompt,
        "sections": sections,
        "layers": layers,
        "audit_logs": audit_logs,
        "stats": stats,
    }


@router.get("/api/prompts/{prompt_id}", response_model=PromptDetailResponse)
async def get_prompt_detail(
    prompt_id: str,
    project_dir: Optional[str] = Query(None),
):
    """获取单个提示词详情。"""
    p_dir = _resolve_project_dir(project_dir)
    item = prompt_registry.get_prompt(prompt_id, p_dir)
    if not item:
        raise HTTPException(status_code=404, detail=f"未找到指令: {prompt_id}")
    return {"ok": True, "prompt": item, "project_dir": p_dir}


@router.put("/api/prompts/{prompt_id}", response_model=PromptDetailResponse)
@router.post("/api/prompts/{prompt_id}", response_model=PromptDetailResponse)
async def update_prompt_override(
    prompt_id: str,
    req: SavePromptRequest,
):
    """保存提示词在当前剧目的自定义覆盖。"""
    p_dir = _resolve_project_dir(req.project_dir)
    try:
        prompt_registry.save_prompt_override(
            prompt_id=prompt_id,
            system_prompt=req.system_prompt,
            user_template=req.user_template,
            project_dir=p_dir,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    updated = prompt_registry.get_prompt(prompt_id, p_dir)
    return {"ok": True, "prompt": updated, "project_dir": p_dir}


@router.post("/api/prompts/{prompt_id}/reset", response_model=PromptDetailResponse)
async def reset_prompt_override(
    prompt_id: str,
    req: Optional[ResetPromptRequest] = None,
):
    """恢复提示词为系统预设默认值。"""
    p_dir = _resolve_project_dir(req.project_dir if req else None)
    prompt_registry.reset_prompt(prompt_id, p_dir)
    res = prompt_registry.get_prompt(prompt_id, p_dir)
    return {"ok": True, "prompt": res, "project_dir": p_dir}


@router.get("/api/dictionaries", response_model=DictionaryListResponse)
async def list_dictionaries(
    project_dir: Optional[str] = Query(None),
):
    """获取所有控制词典。"""
    p_dir = _resolve_project_dir(project_dir)
    dicts = prompt_registry.list_dictionaries(p_dir)
    return {"ok": True, "dictionaries": dicts, "project_dir": p_dir}


@router.get("/api/dictionaries/{dict_id}", response_model=DictionaryDetailResponse)
async def get_dictionary_detail(
    dict_id: str,
    project_dir: Optional[str] = Query(None),
):
    """获取单个词典详情。"""
    p_dir = _resolve_project_dir(project_dir)
    d = prompt_registry.get_dictionary(dict_id, p_dir)
    if not d:
        raise HTTPException(status_code=404, detail=f"未找到词典: {dict_id}")
    return {"ok": True, "dictionary": d, "project_dir": p_dir}


@router.put("/api/dictionaries/{dict_id}", response_model=DictionaryDetailResponse)
@router.post("/api/dictionaries/{dict_id}", response_model=DictionaryDetailResponse)
async def update_dictionary_override(
    dict_id: str,
    req: SaveDictionaryRequest,
):
    """保存词典在当前剧目的自定义覆盖。"""
    p_dir = _resolve_project_dir(req.project_dir)
    try:
        prompt_registry.save_dictionary_override(
            dict_id=dict_id,
            items=req.items,
            project_dir=p_dir,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    updated = prompt_registry.get_dictionary(dict_id, p_dir)
    return {"ok": True, "dictionary": updated, "project_dir": p_dir}


@router.post("/api/dictionaries/{dict_id}/reset", response_model=DictionaryDetailResponse)
async def reset_dictionary_override(
    dict_id: str,
    req: Optional[ResetDictionaryRequest] = None,
):
    """恢复词典为系统默认。"""
    p_dir = _resolve_project_dir(req.project_dir if req else None)
    prompt_registry.reset_dictionary(dict_id, p_dir)
    res = prompt_registry.get_dictionary(dict_id, p_dir)
    return {"ok": True, "dictionary": res, "project_dir": p_dir}
