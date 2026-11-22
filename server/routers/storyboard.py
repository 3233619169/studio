# -*- coding: utf-8 -*-
"""server/routers/storyboard.py — 分镜设计、H3/Seedance 提示词编译、流式生成与参考图打包路由。"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple
from fastapi import APIRouter, HTTPException, Query, Response
from server.api_contract import contract_router
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(_ROOT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "scripts"))

from server.core.asset_manager import list_assets, package_segment_reference_images
from server.core.compilers import (
    find_prompt_file,
    get_h3_segments_response,
    parse_prompt_text_to_segments,
    segments_from_storyboard_json,
)
from server.core.provider_router import ProviderRouter
from server.core.storyboard_compiler import (
    ChineseStreamFilter,
    card_retry_feedback,
    compile_episode_seedance,
    compile_episode_text,
    compile_segment_text,
    episode_card_sys_prompt,
    load_storyboard,
    parse_storyboard_card,
    replace_segment_block,
    resolve_speaker_codes,
    save_storyboard,
    segment_card_sys_prompt,
    storyboard_path,
    validate_compiled_text,
)

from server.core.task_manager import task_manager
from server.state import get_active_project_dir

logger = logging.getLogger("storyboard")

router = contract_router(tags=["Storyboard"])


class PreflightPromptsRequest(BaseModel):
    ep: int = 1
    project: Optional[str] = None
    drama: Optional[str] = None


class EnsurePromptsRequest(BaseModel):
    ep: int = 1
    project: Optional[str] = None
    drama: Optional[str] = None
    force: bool = False  # 画幅/画风变更后强制重编译（忽略 fresh 早退）


class RecompilePromptsRequest(BaseModel):
    """只重编译提示词产物，不重写 storyboard 真源（画幅/画风变更用）。"""
    ep: int = 1
    project: Optional[str] = None
    drama: Optional[str] = None


class ImportStoryboardRequest(BaseModel):
    ep: int = 1
    project: Optional[str] = None
    drama: Optional[str] = None
    raw: Optional[str] = None
    content: Optional[str] = None


class RegenerateSegmentRequest(BaseModel):
    ep: int = 1
    segment_id: Optional[int] = 1
    project: Optional[str] = None
    drama: Optional[str] = None


class UpdateSegmentPromptRequest(BaseModel):
    ep: int = 1
    segment_id: int = 1
    prompt: str = ""
    track: str = "h3"  # "h3" | "seedance"
    project: Optional[str] = None
    drama: Optional[str] = None


class UpdateSegmentCardShot(BaseModel):
    no: int
    size: Optional[str] = None
    move: Optional[str] = None
    dur_sec: Optional[float] = None
    action_cn: Optional[str] = None
    dialogue: Optional[List[Dict[str, Any]]] = None


class UpdateSegmentCardRequest(BaseModel):
    ep: int = 1
    segment_id: int = 1
    summary_cn: Optional[str] = None
    soundscape_cn: Optional[str] = None
    music_cn: Optional[str] = None
    subjects: Optional[List[Dict[str, Any]]] = None
    shots: Optional[List[UpdateSegmentCardShot]] = None
    force_clear_override: bool = False
    project: Optional[str] = None
    drama: Optional[str] = None


@router.get("/api/storyboard/h3-segments")
async def get_h3_segments(
    ep: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    return get_h3_segments_response(target_dir, ep)


@router.get("/api/storyboard/segment-assets")
async def get_segment_assets(
    ep: int = Query(1),
    segment_id: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    res = get_h3_segments_response(target_dir, ep)
    segs = res.get("segments") or []
    target_seg = next((s for s in segs if s["segment_id"] == segment_id), None)
    if not target_seg:
        return {"ok": False, "error": f"未找到第 {ep} 集第 {segment_id} 段"}

    return {
        "ok": True,
        "ep": ep,
        "segment_id": segment_id,
        "ref_images": target_seg.get("ref_images", []),
    }


@router.get("/api/storyboard/export-segment-assets", response_class=Response)
async def export_segment_assets_zip(
    ep: int = Query(1),
    segment_id: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    """【Seedance 2.0 专属出片利器】将该段引用的所有参考图按 @图片1.png、@图片2.png 命名一键打包下载。"""
    target_dir = get_active_project_dir(project or drama)
    res = get_h3_segments_response(target_dir, ep)
    segs = res.get("segments") or []
    target_seg = next((s for s in segs if s["segment_id"] == segment_id), None)
    if not target_seg:
        raise HTTPException(status_code=404, detail=f"未找到第 {ep} 集第 {segment_id} 段数据")

    ref_images = target_seg.get("ref_images", [])
    duration_label = target_seg.get("duration_label", "")
    seedance_prompt = target_seg.get("seedance_prompt") or target_seg.get("full_prompt", "")

    zip_bytes, filename = package_segment_reference_images(
        project_dir=target_dir,
        ep=ep,
        segment_id=segment_id,
        ref_images=ref_images,
        duration_label=duration_label,
        prompt_text=seedance_prompt,
    )

    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/api/storyboard/prompts-status")
async def get_prompts_status(
    ep: Optional[int] = Query(None),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    ep_to_check = [ep] if ep is not None else [1]
    statuses = []

    for ep_num in ep_to_check:
        p_file = find_prompt_file(target_dir, ep_num)
        exists = p_file is not None and os.path.isfile(p_file) and os.path.getsize(p_file) > 0
        statuses.append({
            "ep": ep_num,
            "status": "compiled" if exists else "missing",
            "prompts_status": "ok" if exists else "missing",
            "file": os.path.relpath(p_file, target_dir).replace("\\", "/") if p_file else "",
            "prompt_file": os.path.relpath(p_file, target_dir).replace("\\", "/") if p_file else "",
        })

    return {
        "ok": True,
        "episodes": statuses,
        "statuses": statuses,
        "is_compiled": any(s["status"] == "compiled" for s in statuses),
    }


def _episode_source_state(target_dir: str, ep: int) -> Dict[str, Any]:
    """分镜链路真值状态：真源 JSON / 剧本 / 编译产物三个文件的存在性与新鲜度。

    preflight / view / ensure 三个守门路由共用同一口径，不再各说各话。
    """
    source_path = storyboard_path(target_dir, ep)
    has_source = os.path.isfile(source_path)
    script_path = ""
    for cand in (
        os.path.join(target_dir, "scripts", f"ep-{ep:03d}.md"),
        os.path.join(target_dir, "scripts", f"ep-{ep}.md"),
        os.path.join(target_dir, ".studio", "script-drafts", f"ep-{ep:03d}.md"),
    ):
        if os.path.isfile(cand):
            script_path = cand
            break

    def _mtime(path: str) -> str:
        try:
            return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(os.path.getmtime(path)))
        except OSError:
            return ""

    prompts_file = find_prompt_file(target_dir, ep)
    if has_source:
        # 有真源时只认 canonical 编译产物（prompts/ep-NNN.md）：deliver/ candidate/ 等旧引擎
        # 兜底文件不得把编译状态顶回 ok——否则 ensure 永远认为产物已齐，真源重编译永远不会发生
        canonical = os.path.join(target_dir, "prompts", f"ep-{ep:03d}.md")
        prompts_file = canonical if os.path.isfile(canonical) and os.path.getsize(canonical) > 0 else None
    prompts_exists = prompts_file is not None and os.path.isfile(prompts_file) and os.path.getsize(prompts_file) > 0
    segments = segments_from_storyboard_json(target_dir, ep) if has_source else []
    # 编译产物 ok 的口径：文件存在且能解析出段（legacy 项目按旧解析口径同样成立）
    parsed_ok = False
    if prompts_exists:
        if has_source:
            parsed = segments
        else:
            try:
                with open(prompts_file, "r", encoding="utf-8") as f:
                    parsed = parse_prompt_text_to_segments(f.read(), ep, target_dir)
            except Exception:
                parsed = []
        parsed_ok = any(s.get("full_prompt") for s in parsed)
    prompts_status = "ok" if (prompts_exists and parsed_ok) else "missing"
    return {
        "source_path": source_path if has_source else "",
        "has_source": has_source,
        "source_mtime": _mtime(source_path) if has_source else "",
        "script_path": script_path,
        "script_mtime": _mtime(script_path) if script_path else "",
        "prompts_file": prompts_file or "",
        "prompts_exists": prompts_exists,
        "prompts_mtime": _mtime(prompts_file) if prompts_file and prompts_exists else "",
        "prompts_status": prompts_status,
        "source_segment_count": len(segments),
    }


def _ensure_compile_episode(target_dir: str, ep: int) -> Dict[str, Any]:
    """编译产物缺失时的确定性补编译：有真源重编译；无真源从剧本兜底建卡再编译。"""
    data = load_storyboard(target_dir, ep)
    if not data:
        script_text = find_script_text(target_dir, ep)
        data = build_fallback_storyboard_json(script_text, ep, list_assets(target_dir))
    resolve_speaker_codes(data, target_dir)
    save_storyboard(target_dir, ep, data)
    h3_text, compile_issues = compile_episode_text(data, target_dir)
    save_prompts_file(target_dir, ep, h3_text)
    save_seedance_file(target_dir, ep, compile_episode_seedance(data, target_dir))
    return {"data": data, "issues": compile_issues}


@router.post("/api/storyboard/recompile-prompts")
async def recompile_prompts(req: RecompilePromptsRequest):
    """画幅/画风变更后的轻量重编：读现有真源 → 重写 H3 + Seedance 产物，不碰 storyboard JSON。"""
    target_dir = get_active_project_dir(req.project or req.drama)
    data = load_storyboard(target_dir, req.ep)
    if not data:
        raise HTTPException(status_code=409, detail="当前项目还没有本集中文分镜卡真源，请先重新分镜")
    try:
        h3_text, issues = compile_episode_text(data, target_dir)
        save_prompts_file(target_dir, req.ep, h3_text)
        save_seedance_file(target_dir, req.ep, compile_episode_seedance(data, target_dir))
    except Exception as e:
        logger.error("recompile-prompts 失败 ep=%s: %s", req.ep, e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"提示词重编译失败：{e}")
    return {"ok": True, "ep": req.ep, "recompiled": True, "issues": issues}


@router.post("/api/storyboard/preflight-prompts")
async def preflight_prompts(req: PreflightPromptsRequest):
    """真预检：按真源/编译产物实态给守门结论，不再恒 passed 的说谎桩。"""
    target_dir = get_active_project_dir(req.project or req.drama)
    state = _episode_source_state(target_dir, req.ep)
    has_material = bool(state["has_source"] or state["script_path"] or state["prompts_exists"])
    blockers: List[str] = []
    if not has_material:
        blockers.append("缺少剧本与分镜真源：先生成剧本与分镜，才能编译提示词")

    prompts_status = state["prompts_status"]
    can_compile = has_material and prompts_status != "ok"
    return {
        "ok": True,
        "ep": req.ep,
        "passed": prompts_status == "ok",
        "has_existing": bool(state["prompts_exists"]),
        "prompts_status": prompts_status,
        "prompts_note": "编译产物可解析" if prompts_status == "ok" else "编译产物缺失或不可解析",
        "can_compile": can_compile,
        # 新链路没有「TODO 槽补全」语义：补全/刷新/重建三个旧引擎动作全部退役
        "can_complete": False,
        "can_refresh": False,
        "can_rebuild_model": False,
        "can_view_prompts": bool(state["prompts_exists"]),
        "model_file": state["source_path"],
        "model_missing": not state["has_source"],
        "blockers": blockers,
        "warnings": [],
        "missing_fields": [],
    }


@router.post("/api/storyboard/ensure-prompts")
async def ensure_prompts(req: EnsurePromptsRequest):
    """自动补编译（免费、确定性）：产物齐全就跳过；缺失就按真源（或剧本兜底卡）重编译。"""
    target_dir = get_active_project_dir(req.project or req.drama)
    state = _episode_source_state(target_dir, req.ep)

    if state["prompts_status"] == "ok" and not req.force:
        p_file = state["prompts_file"]
        return {
            "ok": True,
            "ep": req.ep,
            "compiled": False,
            "skipped": True,
            "reason": "fresh",
            "prompts_status": "ok",
            "prompt_file": p_file,
            "prompt_chars": os.path.getsize(p_file) if p_file and os.path.isfile(p_file) else 0,
        }

    if not (state["has_source"] or state["script_path"]):
        return {
            "ok": True,
            "ep": req.ep,
            "compiled": False,
            "skipped": True,
            "reason": "blocked",
            "prompts_status": "missing",
            "prompt_file": "",
            "prompt_chars": 0,
            "view": None,
        }

    try:
        result = _ensure_compile_episode(target_dir, req.ep)
    except Exception as e:
        logger.error("ensure-prompts 编译失败 ep=%s: %s", req.ep, e, exc_info=True)
        return {
            "ok": False,
            "ep": req.ep,
            "compiled": False,
            "skipped": False,
            "reason": "compile_failed",
            "prompts_status": "missing",
            "prompt_file": "",
            "prompt_chars": 0,
            "error": f"编译失败: {e}",
        }

    p_file = find_prompt_file(target_dir, req.ep)
    return {
        "ok": True,
        "ep": req.ep,
        "compiled": True,
        "skipped": False,
        "reason": "compiled",
        "prompts_status": "ok",
        "prompt_file": p_file or "",
        "prompt_chars": os.path.getsize(p_file) if p_file and os.path.isfile(p_file) else 0,
        "issues": result["issues"],
    }


@router.post("/api/storyboard/import")
async def import_storyboard(req: ImportStoryboardRequest):
    """导入外部分镜结果：按段块写进真源的 prompt_override（手改稿轨），不再写 h3/ 孤儿文件。"""
    target_dir = get_active_project_dir(req.project or req.drama)
    content = (req.content or req.raw or "").strip()
    data = load_storyboard(target_dir, req.ep)
    if not data:
        raise HTTPException(status_code=409, detail="当前项目还没有中文分镜卡真源，请先重新分镜再导入外部结果")
    if not content:
        raise HTTPException(status_code=422, detail="导入内容为空")

    seg_pattern = re.compile(r"(?m)^(##?\s*段\s+(\d+)\s*[·:：]\s*\d+\s*s\s*$.*?)(?=(?:^##?\s*段\s+\d+\s*[·:：]\s*\d+\s*s\s*$)|\Z)", re.DOTALL)
    known_ids = {s.get("segment_id") for s in data.get("segments", [])}
    written: List[int] = []
    skipped: List[int] = []
    for m in seg_pattern.finditer(content):
        seg_id = int(m.group(2))
        if seg_id not in known_ids:
            skipped.append(seg_id)
            continue
        seg = next(s for s in data["segments"] if s.get("segment_id") == seg_id)
        seg["prompt_override"] = m.group(1).strip()
        written.append(seg_id)

    if not written:
        raise HTTPException(status_code=422, detail="导入内容里没有可识别的「## 段 N · Xs」段块，或段号都不在真源里")
    save_storyboard(target_dir, req.ep, data)
    return {
        "ok": True,
        "ep": req.ep,
        "written": len(written),
        "segments": written,
        "skipped": len(skipped),
        "issues": [f"段 {i} 不在真源里，已跳过" for i in skipped],
        "notes": ["导入内容已写入对应段的手改稿（override），与分镜卡不同步"],
    }


@router.get("/api/storyboard/export-messages")
async def export_storyboard_messages(
    ep: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    """真导出：把每段提示词（override 优先）拼成可复制到外部模型的消息体。"""
    target_dir = get_active_project_dir(project or drama)
    res = get_h3_segments_response(target_dir, ep)
    segs = res.get("segments") or []
    if not segs:
        raise HTTPException(status_code=409, detail="还没有可导出的分镜提示词，请先生成/编译分镜")

    try:
        from server.core.prompt_registry import prompt_registry
        prompt_item = prompt_registry.get_prompt("seedance_compiler_rules", target_dir)
        if prompt_item and prompt_item.get("system_prompt"):
            sys_p = prompt_item["system_prompt"]
        else:
            sys_p = "你是短剧视听分镜执行器。按输入的分段提示词逐段生成视频，不要改写协议结构与台词原文。"
    except Exception:
        sys_p = "你是短剧视听分镜执行器。按输入的分段提示词逐段生成视频，不要改写协议结构与台词原文。"
    body_blocks = [
        f"## 段 {s['segment_id']} · {s.get('duration_label', '')}\n\n{s.get('full_prompt', '')}".strip()
        for s in segs
    ]
    user_p = f"以下是第 {ep} 集的全部 {len(segs)} 段分镜提示词：\n\n" + "\n\n".join(body_blocks)
    return {
        "ok": True,
        "stage": "storyboard",
        "ep": ep,
        "messages": [
            {"role": "system", "content": sys_p},
            {"role": "user", "content": user_p},
        ],
        "chars": {"system": len(sys_p), "user": len(user_p), "total": len(sys_p) + len(user_p)},
        "source_chars": len(user_p),
        "source_included_chars": len(user_p),
        "source_truncated": False,
        "source_ratio": 1.0,
        "source_covered_ratio": 1.0,
        "analysis_chars": 0,
        "contexts": [],
        "note": f"exported {len(segs)} segments (override first)",
    }


def find_script_text(project_dir: str, ep: int) -> str:
    """寻找剧本文本"""
    cands = [
        os.path.join(project_dir, "scripts", f"ep-{ep:03d}.md"),
        os.path.join(project_dir, "scripts", f"ep-{ep}.md"),
        os.path.join(project_dir, ".studio", "script-drafts", f"ep-{ep:03d}.md"),
    ]
    for c in cands:
        if os.path.isfile(c):
            try:
                with open(c, "r", encoding="utf-8") as f:
                    txt = f.read().strip()
                if txt:
                    return txt
            except Exception:
                pass
    return ""


def save_prompts_file(project_dir: str, ep: int, text: str) -> str:
    """持久化保存提示词文件到标准路径"""
    prompts_dir = os.path.join(project_dir, "prompts")
    h3_dir = os.path.join(project_dir, "h3")
    os.makedirs(prompts_dir, exist_ok=True)
    os.makedirs(h3_dir, exist_ok=True)

    p_file = os.path.join(prompts_dir, f"ep-{ep:03d}.md")
    with open(p_file, "w", encoding="utf-8") as f:
        f.write(text)

    # 兼容写入 h3 目录
    h3_file = os.path.join(h3_dir, f"h3-prompts-ep{ep}.md")
    try:
        with open(h3_file, "w", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass

    return p_file


def save_seedance_file(project_dir: str, ep: int, text: str) -> str:
    """Seedance 2.0 中文协议编译产物（派生文件，与 H3 编译稿同层）。"""
    prompts_dir = os.path.join(project_dir, "prompts")
    os.makedirs(prompts_dir, exist_ok=True)
    sd_file = os.path.join(prompts_dir, f"ep-{ep:03d}.seedance.md")
    with open(sd_file, "w", encoding="utf-8") as f:
        f.write(text)
    return sd_file


def build_fallback_storyboard_text(script_text: str, ep: int, assets: List[Dict[str, Any]]) -> str:
    """【legacy】旧协议文本生成器：仅供未迁移项目（无真源）的提示词手改兜底路径使用。"""
    chr_assets = [a for a in assets if a.get("kind") == "character"]
    scn_assets = [a for a in assets if a.get("kind") == "scene"]

    c1 = chr_assets[0]["code"] if chr_assets else "CHR-001"
    c1_name = chr_assets[0].get("name", "主角") if chr_assets else "主角"
    c2 = chr_assets[1]["code"] if len(chr_assets) > 1 else (chr_assets[0]["code"] if chr_assets else "CHR-002")
    c2_name = chr_assets[1].get("name", "配角") if len(chr_assets) > 1 else "配角"
    s1 = scn_assets[0]["code"] if scn_assets else "SCN-001"
    s1_name = scn_assets[0].get("name", "主场景") if scn_assets else "主场景"

    shot_blocks = re.findall(
        r"(?:【镜\s*\d+】|\[Shot\s*\d+\])(.*?)(?=(?:【镜\s*\d+】|\[Shot\s*\d+\]|$))",
        script_text,
        re.DOTALL,
    )

    segments_raw = []
    if shot_blocks:
        chunk_size = 4
        for idx in range(0, len(shot_blocks), chunk_size):
            segments_raw.append(shot_blocks[idx:idx + chunk_size])
    else:
        lines = [ln.strip() for ln in script_text.splitlines() if ln.strip() and not ln.startswith("#")]
        chunk_size = max(2, len(lines) // 4) or 2
        for idx in range(0, len(lines), chunk_size):
            segments_raw.append(lines[idx:idx + chunk_size])

    if not segments_raw:
        segments_raw = [
            ["开场环境渲染与人物登场"],
            ["核心冲突爆发与对话对峙"],
            ["危机加剧与情绪高潮"],
            ["集末悬念与转折反转"],
        ]

    out_lines = []
    for s_idx, seg in enumerate(segments_raw[:6], 1):
        duration = 15 if s_idx in (1, len(segments_raw[:6])) else 12
        out_lines.append(f"## 段 {s_idx} · {duration}s\n")
        out_lines.append("[subject_definitions]")
        out_lines.append(f"Image 1 = {c1} ({c1_name})")
        if c2 != c1:
            out_lines.append(f"Image 2 = {c2} ({c2_name})")
        out_lines.append(f"Image 3 = {s1} ({s1_name})\n")

        out_lines.append("[summary]")
        summary_text = f"第 {s_idx} 幕：围绕剧情展开交锋，视听紧凑呈现冲突与反转。"
        out_lines.append(summary_text + "\n")

        out_lines.append("[detailed_description]")
        for sh_idx, sh_content in enumerate(seg[:4], 1):
            clean_sh = sh_content.strip()
            sh_size = "中景" if sh_idx % 2 == 1 else "特写"
            sh_move = "缓推" if sh_idx % 2 == 1 else "固定"
            out_lines.append(f"[Shot {sh_idx}] {sh_size} {sh_move} {duration // max(1, len(seg[:4]))}s")
            desc_text = clean_sh[:120] if clean_sh else "神色肃穆，动作张力十足。"
            out_lines.append(f"画面聚焦 Image 1 与 Image 2，{desc_text}")
            out_lines.append(f"<d> {c1_name}：绝不退让半步！\n")

        out_lines.append("[overall_soundscape]")
        out_lines.append("环境音肃穆回荡，脚步声与动作声效清脆有力。\n")

        out_lines.append("[non_diegetic_music]")
        out_lines.append("节奏紧凑的管弦乐推进，在关键动作节点出现重音卡点。\n")
        out_lines.append("\n")

    return "\n".join(out_lines)


def _name_by_code(project_dir: str) -> Dict[str, str]:
    return {a.get("code", ""): a.get("name", "") for a in list_assets(project_dir) if a.get("code")}


def _persist_storyboard_episode(target_dir: str, ep: int, data: Dict[str, Any], model: Optional[str] = None) -> Tuple[List[str], List[str]]:
    """真源落盘 → 整集编译（H3 + Seedance）→ 校验。返回 (compile_issues, validate_issues)。"""
    resolve_speaker_codes(data, target_dir)
    save_storyboard(target_dir, ep, data, model=model)
    h3_text, issues = compile_episode_text(data, target_dir)
    save_prompts_file(target_dir, ep, h3_text)
    save_seedance_file(target_dir, ep, compile_episode_seedance(data, target_dir))
    validate_issues = [(lv, msg) for lv, msg in validate_compiled_text(h3_text)]
    return issues, validate_issues


def _recompile_segment_to_files(target_dir: str, ep: int, seg_id: int, data: Dict[str, Any], model: Optional[str] = None) -> Tuple[List[str], List[str]]:
    """单段重编译并替换两份编译产物里的段块（真源已更新）。"""
    h3_body, sd_body, issues = compile_segment_text(data, seg_id, target_dir)
    if not h3_body:
        return issues, []
    seg = next((s for s in data.get("segments", []) if s.get("segment_id") == seg_id), None)
    duration = int((seg or {}).get("duration_sec") or 12)
    h3_block = f"## 段 {seg_id} · {duration}s\n\n{h3_body.strip()}"
    sd_block = f"## 段 {seg_id} · {duration}s\n\n{(sd_body or '').strip()}"

    p_file = find_prompt_file(target_dir, ep)
    if p_file and os.path.isfile(p_file):
        with open(p_file, "r", encoding="utf-8") as f:
            full_text = f.read()
        save_prompts_file(target_dir, ep, replace_segment_block(full_text, seg_id, h3_block))
    else:
        save_prompts_file(target_dir, ep, h3_block)

    sd_file = os.path.join(target_dir, "prompts", f"ep-{ep:03d}.seedance.md")
    if os.path.isfile(sd_file):
        with open(sd_file, "r", encoding="utf-8") as f:
            sd_text = f.read()
        save_seedance_file(target_dir, ep, replace_segment_block(sd_text, seg_id, sd_block))
    else:
        save_seedance_file(target_dir, ep, f"第 {ep} 集 · Seedance 2.0 提示词（Studio 中文分镜卡编译产物）\n\n{sd_block}")

    save_storyboard(target_dir, ep, data, model=model)
    validate_issues: List[Tuple[str, str]] = []
    p_check = find_prompt_file(target_dir, ep)
    if p_check and os.path.isfile(p_check):
        with open(p_check, "r", encoding="utf-8") as f:
            validate_issues = list(validate_compiled_text(f.read()))
    return issues, validate_issues


_SCRIPT_SHOT_RE = re.compile(r"【镜\s*(\d+)\s*】(.*)$")
_SCRIPT_ACTION_RE = re.compile(r"【动作】([^\n]*)")
_SCRIPT_LINE_RE = re.compile(r"(?:（(画外音|心声)）)?([\u4e00-\u9fa5A-Za-z0-9_·]{1,12})[:：]([^\n]+)")


def _parse_shot_head(rest: str) -> Optional[Tuple[str, str, float]]:
    """解析「【镜 N】」后的景别/运镜/时长。两种剧本方言都认：
    ① 官方格式竖线三段式「全景 ｜ 缓推 ｜ 4s」（竖线两侧可有空格）；
    ② 旧巨石空格式「特写 缓推 5s」（空白分词，末段是秒数）。"""
    rest = rest.strip()
    m = re.match(r"([^｜|\n]*?)\s*[｜|]\s*([^｜|\n]*?)\s*[｜|]\s*([\d.]+)\s*s", rest)
    if m:
        return (m.group(1).strip() or "中景", m.group(2).strip() or "固定机位", float(m.group(3)))
    toks = rest.split()
    if toks:
        dur_m = re.fullmatch(r"([\d.]+)\s*s?", toks[-1])
        if dur_m and len(toks) >= 2:
            return (toks[0], toks[1], float(dur_m.group(1)))
        if dur_m and len(toks) == 1:
            return ("中景", "固定机位", float(dur_m.group(1)))
    return None


def build_fallback_storyboard_json(script_text: str, ep: int, assets: List[Dict[str, Any]]) -> Dict[str, Any]:
    """无 LLM 兜底：从剧本【镜 N】行确定性构造中文分镜卡真源（每 3 镜并一段）。"""
    chr_assets = [a for a in assets if a.get("kind") == "character"]
    scn_assets = [a for a in assets if a.get("kind") == "scene"]
    subjects = [{"slot": 1, "code": (chr_assets[0]["code"] if chr_assets else "CHR-001"),
                 "name": (chr_assets[0].get("name") if chr_assets else "主角")}]
    if scn_assets:
        subjects.append({"slot": 2, "code": scn_assets[0]["code"], "name": scn_assets[0].get("name", "")})

    shots: List[Dict[str, Any]] = []
    cur_shot: Optional[Dict[str, Any]] = None
    for line in (script_text or "").splitlines():
        m = _SCRIPT_SHOT_RE.search(line)
        if m:
            head = _parse_shot_head(m.group(2))
            if head:
                size, move, dur = head
                cur_shot = {"no": len(shots) + 1, "size": size, "move": move,
                            "dur_sec": dur, "action_cn": "", "action_en": "", "dialogue": []}
                shots.append(cur_shot)
            continue
        m = _SCRIPT_ACTION_RE.search(line)
        if m and cur_shot is not None:
            cur_shot["action_cn"] = m.group(1).strip()
            continue
        m = _SCRIPT_LINE_RE.search(line)
        if m and cur_shot is not None:
            cur_shot["dialogue"].append({
                "speaker": m.group(2).strip(), "speaker_code": None,
                "mode": "voiceover" if m.group(1) == "画外音" else ("inner" if m.group(1) == "心声" else "on_screen"),
                "line": m.group(3).strip(),
            })
            continue
        # 裸叙述行（无【动作】前缀的画面描述）：并进当前镜头的动作
        s = line.strip()
        if s and not s.startswith("【") and cur_shot is not None:
            cur_shot["action_cn"] = (cur_shot["action_cn"] + " " + s).strip()

    if not shots:
        # 兜底也要兜得体面：罐头镜头只在剧本完全没有镜头行时出现
        shots = [{"no": 1, "size": "中景", "move": "缓推", "dur_sec": 12.0,
                  "action_cn": "主角登场，遭遇关键剧情转折，情绪推向冲突高点。", "action_en": "", "dialogue": []}]

    # 段概括从镜头动作派生（元文案「兜底拆解」会泄漏进出片提示词，不写）
    def _seg_summary(chunk_shots: List[Dict[str, Any]]) -> str:
        first = (chunk_shots[0].get("action_cn") or "").strip()
        return (first[:32] + "…") if len(first) > 32 else (first or "剧情按剧本镜头推进")

    segments: List[Dict[str, Any]] = []
    chunk: List[Dict[str, Any]] = []
    for sh in shots:
        chunk.append(sh)
        total = sum(x["dur_sec"] for x in chunk)
        if len(chunk) >= 3 or total >= 12:
            seg_id = len(segments) + 1
            segments.append({
                "segment_id": seg_id, "duration_sec": int(min(15, max(4, round(total)))),
                "summary_cn": _seg_summary(chunk),
                "summary_en": "", "subjects": subjects, "shots": chunk,
                "soundscape_cn": "", "soundscape_en": "", "music_cn": "", "music_en": "",
                "compile_issues": [], "prompt_override": None, "seedance_override": None,
            })
            chunk = []
    if chunk:
        seg_id = len(segments) + 1
        segments.append({
            "segment_id": seg_id, "duration_sec": int(min(15, max(4, round(sum(x["dur_sec"] for x in chunk))))),
            "summary_cn": _seg_summary(chunk),
            "summary_en": "", "subjects": subjects, "shots": chunk,
            "soundscape_cn": "", "soundscape_en": "", "music_cn": "", "music_en": "",
            "compile_issues": [], "prompt_override": None, "seedance_override": None,
        })

    return {"version": 1, "ep": ep, "style_en": "", "segments": segments}



# 兼容别名：指令真源已上移 core（prompt_registry 动态引用），支持按剧目读取覆盖
def _episode_card_sys_prompt(target_dir: Optional[str] = None) -> str:
    if target_dir:
        try:
            from server.core.prompt_registry import prompt_registry
            p = prompt_registry.get_prompt("storyboard_card_director", target_dir)
            if p and p.get("system_prompt"):
                return p["system_prompt"]
        except Exception:
            pass
    return episode_card_sys_prompt()


def _segment_card_sys_prompt(seg_id: int, target_dir: Optional[str] = None) -> str:
    if target_dir:
        try:
            from server.core.prompt_registry import prompt_registry
            p = prompt_registry.get_prompt("segment_card_refine", target_dir)
            if p and p.get("system_prompt"):
                return p["system_prompt"]
        except Exception:
            pass
    return segment_card_sys_prompt(seg_id)


def _card_retry_feedback(issues: List[str]) -> str:
    return card_retry_feedback(issues)


def _seg_card_reference_text(target_dir: str, ep: int, seg_id: int) -> str:
    """取该段现有内容作为重出参考：有真源取中文卡文本，否则取协议段块（legacy）。"""
    data = load_storyboard(target_dir, ep)
    if data:
        seg = next((s for s in data.get("segments", []) if s.get("segment_id") == seg_id), None)
        if seg:
            lines = [f"【概括】 {seg.get('summary_cn', '')}"]
            for sh in seg.get("shots", []):
                lines.append(f"【镜 {sh.get('no')}】 {sh.get('size')}｜{sh.get('move')}｜{sh.get('dur_sec'):g}s")
                if sh.get("action_cn"):
                    lines.append(f"画面：{sh['action_cn']}")
                for d in sh.get("dialogue", []):
                    label = {"inner": "心声", "voiceover": "画外音"}.get(d.get("mode"), "")
                    head = f"{d.get('speaker')}（{label}）" if label else d.get("speaker", "")
                    lines.append(f"台词 {head}：{d.get('line', '')}")
            return "\n".join(lines)
    p_file = find_prompt_file(target_dir, ep)
    if p_file and os.path.isfile(p_file):
        try:
            with open(p_file, "r", encoding="utf-8") as f:
                full_text = f.read()
            m = re.search(
                rf"(?m)^##?\s*段\s+{seg_id}\s*[·:：]\s*\d+\s*s\s*$.*?(?=(?:^##?\s*段\s+\d+\s*[·:：]\s*\d+\s*s\s*$)|\Z)",
                full_text,
                re.DOTALL,
            )
            if m:
                return m.group(0).strip()
        except Exception:
            pass
    return ""


def _segment_card_user_prompt(
    seg_id: int, script_text: str, assets_hint: str, current_ref: str, target_dir: Optional[str] = None
) -> str:
    if target_dir:
        try:
            from server.core.prompt_registry import prompt_registry
            _, user_p = prompt_registry.render_prompt(
                "segment_card_refine",
                {
                    "script_text": (script_text[:1200] if script_text else "主角遭遇关键剧情转折"),
                    "assets_hint": assets_hint,
                    "current_ref": (current_ref[:900] if current_ref else ""),
                },
                project_dir=target_dir,
            )
            if user_p:
                return user_p
        except Exception:
            pass
    parts = [f"【剧本剧情参考】\n{script_text[:1200] if script_text else '主角遭遇关键剧情转折'}\n"]
    if assets_hint:
        parts.append(f"【可用资产库】\n{assets_hint}\n")
    if current_ref:
        parts.append(f"【上一版分镜（请在此基础上进行镜头升级，强化运镜张力与冲突）】\n{current_ref[:900]}\n")
    parts.append(f"请立即重新生成第 {seg_id} 段的全新中文分镜卡：")
    return "\n".join(parts)


def _card_output_usable(data: Optional[Dict[str, Any]]) -> bool:
    """解析结果可用判据：至少一段且每段都有镜头行。"""
    return bool(data and data.get("segments")) and any(s.get("shots") for s in data["segments"])


def _apply_regenerated_segment_card(target_dir: str, ep: int, seg_id: int, card_text: str, model: Optional[str] = None) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """单段重出后处理：解析中文卡 → 更新真源（该段手改稿一并作废）→ 单段重编译两份产物。

    真源不存在时先用剧本兜底拆解建底稿，再用新卡覆盖该段（避免真源只有一段、其余段消失）。
    返回 (data, issues)；data 为 None 表示解析失败。
    """
    parsed, issues = parse_storyboard_card(card_text, ep, _name_by_code(target_dir))
    seg_list = (parsed or {}).get("segments", [])
    new_seg = next((s for s in seg_list if s.get("segment_id") == seg_id), None) or (seg_list[0] if seg_list else None)
    if not new_seg or not new_seg.get("shots"):
        return None, issues + [f"ERROR: 第 {seg_id} 段输出未按中文分镜卡格式解析成功"]
    new_seg["segment_id"] = seg_id
    new_seg["prompt_override"] = None
    new_seg["seedance_override"] = None

    data = load_storyboard(target_dir, ep)
    if not data:
        data = build_fallback_storyboard_json(find_script_text(target_dir, ep), ep, list_assets(target_dir))
    segs = [s for s in data.get("segments", []) if s.get("segment_id") != seg_id]
    segs.append(new_seg)
    segs.sort(key=lambda s: s.get("segment_id") or 0)
    data["segments"] = segs

    resolve_speaker_codes(data, target_dir)
    compile_issues, validate_issues = _recompile_segment_to_files(target_dir, ep, seg_id, data, model=model)
    all_issues = issues + compile_issues + [f"{lv}: {msg}" for lv, msg in validate_issues]
    return data, all_issues


@router.post("/api/storyboard/update-segment-prompt")
async def update_segment_prompt(req: UpdateSegmentPromptRequest):
    """保存指定段提示词手改稿（override 语义，不改编译产物文件）。

    有真源（storyboard JSON）时：写 segments[n].prompt_override / seedance_override，
    prompt 留空表示清除 override 回到编译稿。无真源时保持旧语义：直接改写提示词文件
    （legacy 项目未迁移前的兼容路径）。
    """
    target_dir = get_active_project_dir(req.project or req.drama)
    track = "seedance" if req.track == "seedance" else "h3"
    data = load_storyboard(target_dir, req.ep)

    if data:
        seg = next((s for s in data.get("segments", []) if s.get("segment_id") == req.segment_id), None)
        if seg is None:
            raise HTTPException(status_code=404, detail=f"真源里没有段 {req.segment_id}，请先重新分镜")
        prompt = (req.prompt or "").strip()
        if not prompt:
            seg["prompt_override" if track == "h3" else "seedance_override"] = None
            message = f"第 {req.ep} 集第 {req.segment_id} 段手改稿已清除，回到编译稿"
        else:
            seg["prompt_override" if track == "h3" else "seedance_override"] = prompt
            message = f"第 {req.ep} 集第 {req.segment_id} 段手改稿已保存（与分镜卡不同步）"
        save_storyboard(target_dir, req.ep, data)
        res = get_h3_segments_response(target_dir, req.ep)
        return {
            "ok": True,
            "ep": req.ep,
            "segment_id": req.segment_id,
            "track": track,
            "message": message,
            "segments": res.get("segments", []),
        }

    # legacy 兼容：无真源时保持旧行为（改写提示词文件）
    p_file = find_prompt_file(target_dir, req.ep)
    if not p_file or not os.path.isfile(p_file):
        # 尝试自动从剧本创建初始提示词
        script_text = find_script_text(target_dir, req.ep)
        all_assets = list_assets(target_dir)
        fallback_text = build_fallback_storyboard_text(script_text, req.ep, all_assets)
        p_file = save_prompts_file(target_dir, req.ep, fallback_text)

    with open(p_file, "r", encoding="utf-8") as f:
        full_text = f.read()

    if track == "seedance":
        raise HTTPException(status_code=409, detail="当前项目还没有中文分镜卡真源，请先重新分镜后再手改 Seedance 提示词")

    new_seg_text = req.prompt.strip() + "\n\n" if re.match(rf"^##?\s*段\s+{req.segment_id}", req.prompt.strip()) else req.prompt.strip()
    full_text = replace_segment_block(full_text, req.segment_id, new_seg_text)
    save_prompts_file(target_dir, req.ep, full_text)
    res = get_h3_segments_response(target_dir, req.ep)
    return {
        "ok": True,
        "ep": req.ep,
        "segment_id": req.segment_id,
        "track": track,
        "message": f"第 {req.ep} 集第 {req.segment_id} 段提示词已保存更新",
        "segments": res.get("segments", []),
    }


@router.post("/api/storyboard/update-segment-card")
async def update_segment_card(req: UpdateSegmentCardRequest):
    """保存分镜卡字段修改（即梦式：编辑中文卡 → 更新真源 → 自动重编译该段提示词）。

    该段存在手改稿时默认 409 返回 needs_override_clear=true；force_clear_override=true
    才清掉 override 并重编译。
    """
    target_dir = get_active_project_dir(req.project or req.drama)
    data = load_storyboard(target_dir, req.ep)
    if not data:
        raise HTTPException(status_code=409, detail="当前项目还没有中文分镜卡真源，请先重新分镜")

    seg = next((s for s in data.get("segments", []) if s.get("segment_id") == req.segment_id), None)
    if seg is None:
        raise HTTPException(status_code=404, detail=f"真源里没有段 {req.segment_id}")

    has_override = bool(seg.get("prompt_override") or seg.get("seedance_override"))
    if has_override and not req.force_clear_override:
        return {
            "ok": False,
            "needs_override_clear": True,
            "ep": req.ep,
            "segment_id": req.segment_id,
            "message": f"第 {req.segment_id} 段有手改稿；保存分镜卡将覆盖手改稿并重新编译，请确认",
        }
    if has_override:
        # 分镜卡改动生效即覆盖手改稿（前端确认后才走到这里）
        seg["prompt_override"] = None
        seg["seedance_override"] = None

    # 应用 patch（只更新提供的字段）
    if req.summary_cn is not None:
        seg["summary_cn"] = req.summary_cn.strip()
    if req.soundscape_cn is not None:
        seg["soundscape_cn"] = req.soundscape_cn.strip()
    if req.music_cn is not None:
        seg["music_cn"] = req.music_cn.strip()
    if req.subjects is not None:
        cleaned_subjects = []
        valid_codes = set(_name_by_code(target_dir))
        for s in req.subjects:
            code = (s.get("code") or "").strip().upper()
            if not code:
                continue
            if not re.fullmatch(r"[A-Z]{2,4}-\d{2,4}", code):
                raise HTTPException(status_code=422, detail=f"资产代码 {code} 格式不合法（应为 CHR-001 / SCN-001 这类代码）")
            if valid_codes and code not in valid_codes:
                raise HTTPException(status_code=422, detail=f"未知资产代码 {code}，请从资产库选择")
            cleaned_subjects.append({
                "slot": int(s.get("slot") or len(cleaned_subjects) + 1),
                "code": code,
                "name": s.get("name") or "",
            })
        if not cleaned_subjects:
            raise HTTPException(status_code=422, detail="至少保留一个主体槽位")
        seg["subjects"] = cleaned_subjects
    if req.shots is not None:
        existing = {sh.get("no"): sh for sh in seg.get("shots", [])}
        new_shots: List[Dict[str, Any]] = []
        for sh_patch in req.shots:
            base = dict(existing.get(sh_patch.no) or {
                "no": sh_patch.no, "size": "中景", "move": "固定机位",
                "dur_sec": 4.0, "action_cn": "", "action_en": "", "dialogue": [],
            })
            if sh_patch.size is not None:
                base["size"] = sh_patch.size.strip()
            if sh_patch.move is not None:
                base["move"] = sh_patch.move.strip()
            if sh_patch.dur_sec is not None:
                base["dur_sec"] = max(0.5, float(sh_patch.dur_sec))
            if sh_patch.action_cn is not None:
                base["action_cn"] = sh_patch.action_cn.strip()
            if sh_patch.dialogue is not None:
                cleaned_dialogue = []
                for d in sh_patch.dialogue:
                    line = (d.get("line") or "").strip()
                    if not line:
                        continue
                    cleaned_dialogue.append({
                        "speaker": (d.get("speaker") or "").strip() or "主角",
                        "speaker_code": d.get("speaker_code"),
                        "mode": d.get("mode") if d.get("mode") in ("inner", "voiceover", "on_screen") else "on_screen",
                        "emotion": (d.get("emotion") or "").strip(),
                        "line": line,
                    })
                base["dialogue"] = cleaned_dialogue
            new_shots.append(base)
        if not new_shots:
            raise HTTPException(status_code=422, detail="至少保留一个镜头")
        new_shots.sort(key=lambda x: x.get("no") or 0)
        for i, sh in enumerate(new_shots):
            sh["no"] = i + 1
        seg["shots"] = new_shots
        total = sum(float(sh.get("dur_sec") or 0) for sh in new_shots)
        seg["duration_sec"] = int(min(15, max(4, round(total))))

    seg["compile_issues"] = []
    resolve_speaker_codes(data, target_dir)
    compile_issues, validate_issues = _recompile_segment_to_files(target_dir, req.ep, req.segment_id, data)
    seg["compile_issues"] = compile_issues + [f"{lv}: {msg}" for lv, msg in validate_issues[:4]]

    res = get_h3_segments_response(target_dir, req.ep)
    return {
        "ok": True,
        "ep": req.ep,
        "segment_id": req.segment_id,
        "message": f"第 {req.ep} 集第 {req.segment_id} 段分镜卡已保存并重新编译",
        "recompiled": True,
        "issues": compile_issues + [f"{lv}: {msg}" for lv, msg in validate_issues],
        "segments": res.get("segments", []),
    }


@router.post("/api/storyboard/regenerate-segment")
async def regenerate_segment(req: RegenerateSegmentRequest):
    """单段重新规划分镜（中文分镜卡），真实请求大模型生成并重编译该段双语提示词。"""
    target_dir = get_active_project_dir(req.project or req.drama)
    all_assets = list_assets(target_dir)
    script_text = find_script_text(target_dir, req.ep)

    seg_id = req.segment_id or 1
    assets_hint = "\n".join([f"- {a['code']}: {a.get('name', '')} ({a.get('role', '')})" for a in all_assets[:12]])

    sys_p = _segment_card_sys_prompt(seg_id, target_dir=target_dir)
    user_p = _segment_card_user_prompt(seg_id, script_text, assets_hint,
                                       _seg_card_reference_text(target_dir, req.ep, seg_id),
                                       target_dir=target_dir)

    router_inst = ProviderRouter(project_dir=target_dir)
    target_model = router_inst.cfg.models.text or router_inst.cfg.model or "spark-x2.6"
    drama_key = os.path.basename(target_dir)

    async with task_manager.track_context(
        job_type="storyboard_segment",
        title=f"第 {req.ep} 集第 {seg_id} 段分镜重出",
        detail=f"剧目: {drama_key} | 模型: {target_model}",
        project=req.project or drama_key,
        ep=req.ep,
        segment_id=seg_id,
        kind="llm",
        model=target_model,
        payload={
            "stage": "storyboard",
            "project": req.project or drama_key,
            "ep": req.ep,
            "segment_id": seg_id,
        },
    ) as task_ctx:
        await task_ctx.report_progress(0.2, "大模型正在构思分镜镜头与运镜...")
        try:
            new_seg_content = await router_inst.complete_text(
                prompt=user_p,
                system_prompt=sys_p,
                max_tokens=4000,
            )
        except Exception as e:
            logger.error(f"大模型重出第 {seg_id} 段失败: {e}", exc_info=True)
            return {
                "ok": False,
                "ep": req.ep,
                "segment_id": seg_id,
                "error": f"大模型生成失败: {str(e)}，请检查模型 API 配置或网络连接",
            }

        new_seg_content = (new_seg_content or "").strip()
        if not new_seg_content:
            return {
                "ok": False,
                "ep": req.ep,
                "segment_id": seg_id,
                "error": "大模型返回内容为空，未生成有效分镜提示词",
            }

        await task_ctx.report_progress(0.7, "正在解析中文分镜卡并重编译提示词...")
        data, all_issues = _apply_regenerated_segment_card(target_dir, req.ep, seg_id, new_seg_content, model=target_model)
        if data is None:
            # 有界重试：把解析问题喂回模型再试一次（传输成功但格式漂移是高发故障）
            retry_prompt = user_p + "\n\n" + _card_retry_feedback(all_issues)
            logger.warning(
                "storyboard ep=%s seg=%s 第 1 次输出未按中文卡解析（已带反馈重试）。原始输出前 400 字: %r",
                req.ep, seg_id, new_seg_content[:400],
            )
            try:
                new_seg_content = (await router_inst.complete_text(prompt=retry_prompt, system_prompt=sys_p, max_tokens=4000) or "").strip()
            except Exception as e:
                logger.error(f"重试请求失败: {e}", exc_info=True)
                new_seg_content = ""
            if new_seg_content:
                data, all_issues = _apply_regenerated_segment_card(target_dir, req.ep, seg_id, new_seg_content, model=target_model)
        if data is None:
            return {
                "ok": False,
                "ep": req.ep,
                "segment_id": seg_id,
                "error": "；".join(all_issues[-2:]) or "两次输出均未按中文分镜卡格式解析成功",
            }

        res = get_h3_segments_response(target_dir, req.ep)
        segs = res.get("segments") or []
        target_seg = next((s for s in segs if s["segment_id"] == seg_id), None)

        task_ctx.set_result({
            "segment_id": seg_id,
            "chars": len(new_seg_content),
            "shots": len(target_seg.get("shots", [])) if target_seg else 0,
            "issues": len(all_issues),
        })

        return {
            "ok": True,
            "ep": req.ep,
            "segment_id": seg_id,
            "segment": target_seg,
            "prompt": target_seg.get("full_prompt", "") if target_seg else new_seg_content,
            "message": f"第 {req.ep} 集第 {seg_id} 段已由大模型成功重新生成",
            "issues": all_issues,
            "segments": segs,
        }


@router.post("/api/storyboard/regenerate-segment-stream", operation_id="storyboard_regenerate_segment_stream", response_class=StreamingResponse)
@router.post("/api/storyboard/regenerate-segment/stream", response_class=StreamingResponse)
async def regenerate_segment_stream(req: RegenerateSegmentRequest):
    """单段重新规划分镜（中文分镜卡流式输出 + [EN] 槽位静默收集），完成后重编译该段。"""
    target_dir = get_active_project_dir(req.project or req.drama)
    all_assets = list_assets(target_dir)
    script_text = find_script_text(target_dir, req.ep)

    seg_id = req.segment_id or 1
    req_id = f"regen-seg-{int(time.time()*1000)}"
    assets_hint = "\n".join([f"- {a['code']}: {a.get('name', '')} ({a.get('role', '')})" for a in all_assets[:12]])

    sys_p = _segment_card_sys_prompt(seg_id, target_dir=target_dir)
    user_p = _segment_card_user_prompt(seg_id, script_text, assets_hint,
                                       _seg_card_reference_text(target_dir, req.ep, seg_id),
                                       target_dir=target_dir)

    async def sse_generator() -> AsyncGenerator[str, None]:
        t0 = time.time()
        yield f"event: request_started\ndata: {json.dumps({'status': 'started', 'request_id': req_id, 'ep': req.ep, 'segment_id': seg_id}, ensure_ascii=False)}\n\n"
        yield f"event: progress\ndata: {json.dumps({'stage': 'storyboard', 'message': f'正在为第 {seg_id} 段重新构思视听分镜...'}, ensure_ascii=False)}\n\n"

        router_inst = ProviderRouter(project_dir=target_dir)
        target_model = router_inst.cfg.models.text or router_inst.cfg.model or "spark-x2.6"
        drama_key = os.path.basename(target_dir)

        full_thinking = ""
        full_output = ""
        cn_filter = ChineseStreamFilter()

        async with task_manager.track_context(
            job_type="storyboard_segment",
            title=f"第 {req.ep} 集第 {seg_id} 段分镜重出",
            detail=f"剧目: {drama_key} | 模型: {target_model}",
            project=req.project or drama_key,
            ep=req.ep,
            segment_id=seg_id,
            kind="llm",
            model=target_model,
            payload={
                "stage": "storyboard",
                "project": req.project or drama_key,
                "ep": req.ep,
                "segment_id": seg_id,
                "request_id": req_id,
            },
        ) as task_ctx:
            await task_ctx.report_progress(0.1, f"大模型正在深度思考第 {seg_id} 段视听设计...")
            try:
                async for kind, chunk in router_inst.stream_reasoning_and_text(
                    prompt=user_p,
                    system_prompt=sys_p,
                    max_tokens=4000,
                    on_activity=task_ctx.heartbeat_sync,
                ):
                    if kind == "thinking":
                        full_thinking += chunk
                        yield f"event: thinking\ndata: {json.dumps({'text': chunk}, ensure_ascii=False)}\n\n"
                        await task_ctx.heartbeat("深度思考中...")
                    elif kind == "notice":
                        # 运行期提示（如溢出重发）：画布可见 + 任务卡片同步，不再纯静默；force 防被节流吞掉
                        yield f"event: text\ndata: {json.dumps({'text': f'\\n[提示: {chunk}]\\n'}, ensure_ascii=False)}\n\n"
                        await task_ctx.heartbeat(chunk, force=True)
                    else:
                        full_output += chunk
                        visible = cn_filter.feed(chunk)
                        if visible:
                            yield f"event: text\ndata: {json.dumps({'text': visible}, ensure_ascii=False)}\n\n"
                        await task_ctx.heartbeat(f"重出第 {seg_id} 段 · 已输出 {len(full_output)} 字")
            except Exception as e:
                logger.error(f"大模型重出第 {seg_id} 段流式失败: {e}", exc_info=True)
                yield f"event: error\ndata: {json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"
                return

            tail = cn_filter.flush()
            if tail:
                yield f"event: text\ndata: {json.dumps({'text': tail}, ensure_ascii=False)}\n\n"

            new_seg_content = full_output.strip()
            if not new_seg_content:
                yield f"event: error\ndata: {json.dumps({'error': '大模型返回分镜正文为空'}, ensure_ascii=False)}\n\n"
                return

            await task_ctx.report_progress(0.7, "正在解析中文分镜卡并重编译提示词...")
            data, all_issues = _apply_regenerated_segment_card(target_dir, req.ep, seg_id, new_seg_content, model=target_model)
            if data is None:
                # 有界重试：带解析问题反馈再流式生成一次
                logger.warning(
                    "storyboard ep=%s seg=%s 第 1 次输出未按中文卡解析（已带反馈重试）。原始输出前 400 字: %r",
                    req.ep, seg_id, new_seg_content[:400],
                )
                retry_prompt = user_p + "\n\n" + _card_retry_feedback(all_issues)
                await task_ctx.report_progress(0.35, "第一次输出未按分镜卡解析，正在带反馈重试...")
                retry_filter = ChineseStreamFilter()
                retry_output = ""
                try:
                    async for kind, chunk in router_inst.stream_reasoning_and_text(
                        prompt=retry_prompt,
                        system_prompt=sys_p,
                        max_tokens=4000,
                        on_activity=task_ctx.heartbeat_sync,
                    ):
                        if kind == "thinking":
                            yield f"event: thinking\ndata: {json.dumps({'text': chunk}, ensure_ascii=False)}\n\n"
                            await task_ctx.heartbeat("深度思考中...")
                        elif kind == "notice":
                            yield f"event: text\ndata: {json.dumps({'text': f'\\n[提示: {chunk}]\\n'}, ensure_ascii=False)}\n\n"
                            await task_ctx.heartbeat(chunk, force=True)
                        else:
                            retry_output += chunk
                            visible = retry_filter.feed(chunk)
                            if visible:
                                yield f"event: text\ndata: {json.dumps({'text': visible}, ensure_ascii=False)}\n\n"
                            await task_ctx.heartbeat(f"带反馈重试中 · 已输出 {len(retry_output)} 字")
                    rt = retry_filter.flush()
                    if rt:
                        yield f"event: text\ndata: {json.dumps({'text': rt}, ensure_ascii=False)}\n\n"
                except Exception as e:
                    logger.error(f"重试流式请求失败: {e}", exc_info=True)
                new_seg_content = retry_output.strip() or new_seg_content
                if retry_output.strip():
                    data, all_issues = _apply_regenerated_segment_card(target_dir, req.ep, seg_id, new_seg_content, model=target_model)
            if data is None:
                yield f"event: error\ndata: {json.dumps({'error': '；'.join(all_issues[-2:]) or '两次输出均未按中文分镜卡格式解析成功'}, ensure_ascii=False)}\n\n"
                return

            res = get_h3_segments_response(target_dir, req.ep)
            segs = res.get("segments") or []
            target_seg = next((s for s in segs if s["segment_id"] == seg_id), None)
            elapsed = time.time() - t0

            task_ctx.set_result({
                "segment_id": seg_id,
                "chars": len(new_seg_content),
                "thinking_chars": len(full_thinking),
                "shots": len(target_seg.get("shots", [])) if target_seg else 0,
                "issues": len(all_issues),
            })
            await task_ctx.report_progress(1.0, f"第 {seg_id} 段分镜重出完成")

            done_payload = {
                "ok": True,
                "ep": req.ep,
                "segment_id": seg_id,
                "segment": target_seg,
                "prompt": target_seg.get("full_prompt", "") if target_seg else new_seg_content,
                "thinking": full_thinking,
                "elapsed_ms": int(elapsed * 1000),
                "message": f"第 {req.ep} 集第 {seg_id} 段已重新生成",
                "issues": all_issues,
                "segments": segs,
            }
            yield f"event: done\ndata: {json.dumps(done_payload, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/api/drama/storyboard/stream", response_class=StreamingResponse)
@router.post("/api/drama/storyboard")
async def generate_storyboard_stream(req: Dict[str, Any]):
    """流式生成分镜并编译提示词 (SSE)。真实调用大模型并实时组装提示词与分段。"""
    drama_name = req.get("dramaPath") or req.get("project") or req.get("drama")
    target_dir = get_active_project_dir(drama_name)
    ep = int(req.get("ep") or 1)
    req_id = req.get("request_id") or f"req-{int(time.time()*1000)}"

    script_content = req.get("script_content") or req.get("script") or ""
    if not script_content:
        script_content = find_script_text(target_dir, ep)
    if not script_content:
        script_content = f"第 {ep} 集正文：主角登场，在议事大厅遭遇重大冲突，誓死抗争并力挽狂澜。"

    all_assets = list_assets(target_dir)
    assets_desc = "\n".join(
        [f"- {a.get('code')}: {a.get('name')} ({a.get('role', '')}, {a.get('kind', '')})" for a in all_assets[:15]]
    ) or "- CHR-001: 主角 (冷峻坚毅)\n- CHR-002: 配角 (傲慢冷艳)\n- SCN-001: 议事大厅 (室内)"

    async def sse_generator() -> AsyncGenerator[str, None]:
        t0 = time.time()
        yield f"event: request_started\ndata: {json.dumps({'status': 'started', 'request_id': req_id}, ensure_ascii=False)}\n\n"
        yield f"event: progress\ndata: {json.dumps({'stage': 'storyboard', 'message': f'短剧视听总监正在规划第 {ep} 集分段镜头与提示词...'}, ensure_ascii=False)}\n\n"

        sys_p = _episode_card_sys_prompt(target_dir=target_dir)
        try:
            from server.core.prompt_registry import prompt_registry
            _, user_p = prompt_registry.render_prompt(
                "storyboard_card_director",
                {
                    "ep": ep,
                    "script_content": script_content,
                    "assets_desc": assets_desc,
                },
                project_dir=target_dir,
            )
        except Exception:
            user_p = (
                f"【第 {ep} 集短剧剧本】\n{script_content}\n\n"
                f"【可用资产清单】\n{assets_desc}\n\n"
                f"请开始为第 {ep} 集输出完整的短剧分段分镜表："
            )

        full_output = ""
        router_inst = ProviderRouter(project_dir=target_dir)
        target_model = router_inst.cfg.models.text or router_inst.cfg.model or "spark-x2.6"
        drama_key = os.path.basename(target_dir)

        async with task_manager.track_context(
            job_type="storyboard_stream",
            title=f"第 {ep} 集全集视听分镜生成",
            detail=f"剧目: {drama_key} | 模型: {target_model}",
            project=drama_name or drama_key,
            ep=ep,
            kind="llm",
            model=target_model,
            payload={
                "stage": "storyboard",
                "project": drama_name or drama_key,
                "ep": ep,
                "request_id": req_id,
            },
        ) as task_ctx:
            await task_ctx.report_progress(0.1, f"短剧视听总监正在规划第 {ep} 集分段镜头与提示词...")

            # 有界重试：第一次输出解析失败时，带错误反馈重试一次；仍失败走剧本兜底拆解。
            data: Optional[Dict[str, Any]] = None
            flow_issues: List[str] = []
            attempt_prompt = user_p
            for attempt in range(2):
                cn_filter = ChineseStreamFilter()
                full_output = ""
                try:
                    async for kind, chunk in router_inst.stream_reasoning_and_text(prompt=attempt_prompt, system_prompt=sys_p, max_tokens=4000, on_activity=task_ctx.heartbeat_sync):
                        if kind == "thinking":
                            yield f"event: thinking\ndata: {json.dumps({'text': chunk}, ensure_ascii=False)}\n\n"
                            await task_ctx.heartbeat("深度思考中...")
                        elif kind == "notice":
                            # 运行期提示（如溢出重发）：画布可见 + 任务卡片同步，不再纯静默；force 防被节流吞掉
                            yield f"event: text\ndata: {json.dumps({'text': f'\\n[提示: {chunk}]\\n'}, ensure_ascii=False)}\n\n"
                            await task_ctx.heartbeat(chunk, force=True)
                        else:
                            full_output += chunk
                            visible = cn_filter.feed(chunk)
                            if visible:
                                yield f"event: text\ndata: {json.dumps({'text': visible}, ensure_ascii=False)}\n\n"
                            await task_ctx.heartbeat(f"模型输出中 · 已输出 {len(full_output)} 字")
                except Exception as e:
                    logger.error(f"流式分镜大模型生成失败: {e}", exc_info=True)
                    yield f"event: text\ndata: {json.dumps({'text': f'\\n[提示: 大模型响应异常: {e}，将启用基于剧本与资产的兜底拆解]\\n'}, ensure_ascii=False)}\n\n"
                    break  # 传输层异常不重试：网络/配额问题重试同样会挂
                tail = cn_filter.flush()
                if tail:
                    yield f"event: text\ndata: {json.dumps({'text': tail}, ensure_ascii=False)}\n\n"

                attempt_data, attempt_issues = parse_storyboard_card(full_output, ep, _name_by_code(target_dir))
                if _card_output_usable(attempt_data):
                    data, flow_issues = attempt_data, attempt_issues
                    break
                if attempt == 0:
                    flow_issues = attempt_issues
                    logger.warning(
                        "storyboard ep=%s 第 1 次输出未按中文卡解析（已带反馈重试）。原始输出前 600 字: %r",
                        ep, full_output[:600],
                    )
                    yield f"event: text\ndata: {json.dumps({'text': '\\n[提示: 第一次输出格式未达标，正在带错误反馈重试一次…]\\n'}, ensure_ascii=False)}\n\n"
                    await task_ctx.report_progress(0.35, "第一次输出格式未达标，正在带错误反馈重试...")
                    attempt_prompt = user_p + "\n\n" + _card_retry_feedback(attempt_issues)

            if not _card_output_usable(data):
                data = build_fallback_storyboard_json(script_content, ep, all_assets)
                flow_issues.append("WARN: 两次输出均未按中文分镜卡格式解析成功，已按剧本镜头行兜底拆解")
                if full_output:
                    logger.warning(
                        "storyboard ep=%s 两次输出均解析失败（已兜底）。末次原始输出前 600 字: %r", ep, full_output[:600],
                    )
                yield f"event: text\ndata: {json.dumps({'text': '\\n[提示: 两次输出格式均未达标，已按剧本镜头行兜底拆解，可逐段「重出」精修]\\n'}, ensure_ascii=False)}\n\n"

            await task_ctx.report_progress(0.85, "正在编译分镜卡与双语提示词...")
            compile_issues, validate_issues = _persist_storyboard_episode(target_dir, ep, data, model=target_model)
            all_issues = flow_issues + compile_issues + [f"{lv}: {msg}" for lv, msg in validate_issues]
            if all_issues:
                logger.warning("第 %d 集分镜编译提示: %s", ep, " | ".join(all_issues[:8]))

            res = get_h3_segments_response(target_dir, ep)
            segs = res.get("segments") or []
            await task_ctx.report_progress(1.0, f"第 {ep} 集分镜编译完毕，共 {len(segs)} 段")
            task_ctx.set_result({"ep": ep, "segments": len(segs), "issues": len(all_issues)})

        elapsed = time.time() - t0
        yield f"event: request_finished\ndata: {json.dumps({'ok': True, 'elapsed_ms': int(elapsed * 1000)}, ensure_ascii=False)}\n\n"
        yield f"event: done\ndata: {json.dumps({'ok': True, 'stage': 'storyboard', 'ep': ep, 'segments': segs, 'summary': f'第 {ep} 集中文分镜卡编译完毕，共 {len(segs)} 段', 'issues': all_issues}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/api/storyboard/view")
async def get_storyboard_view(
    ep: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    """分镜 tab 的统一只读视图（对齐前端 StoryboardView 契约，字段按真源实态填诚实值）。

    artifacts.model 指向新真源 storyboard/ep-NNN.json（旧 model/ep-NNN.json 判断位已退役）；
    can_complete / can_rebuild_model 恒 False——新链路无 TODO 槽补全、无旧引擎重建。
    """
    target_dir = get_active_project_dir(project or drama)
    state = _episode_source_state(target_dir, ep)
    p_res = get_h3_segments_response(target_dir, ep)
    segs = p_res.get("segments", [])
    prompts_status = state["prompts_status"]
    has_material = bool(state["has_source"] or state["script_path"] or state["prompts_exists"])
    can_compile = has_material and prompts_status != "ok"

    # 产物自描述溯源 + 剧本漂移：真源 JSON 里盖过 generated_at / model（save_storyboard 落盘时写）；
    # 「是不是最新的」的真答案是相对源内容的——剧本比真源新即漂移（epoch 比较，1s 容差防同写竞态）。
    source_data = load_storyboard(target_dir, ep) or {}
    model_name = str(source_data.get("model") or "")
    generated_at = str(source_data.get("generated_at") or "")
    script_epoch = (
        os.path.getmtime(state["script_path"])
        if state["script_path"] and os.path.isfile(state["script_path"])
        else 0.0
    )
    source_epoch = os.path.getmtime(state["source_path"]) if state["has_source"] else 0.0
    stale = bool(script_epoch > 0 and source_epoch > 0 and script_epoch > source_epoch + 1.0)

    readiness = "compiled" if prompts_status == "ok" else ("ready_to_compile" if has_material else "draft")
    if readiness == "draft":
        next_action = "generate_storyboard"
    elif can_compile:
        next_action = "compile_prompts"
    else:
        next_action = "none"

    return {
        "ok": True,
        "ep": ep,
        "script": {
            "path": state["script_path"],
            "mtime": state["script_mtime"],
        },
        "display": {"shots": []},
        "artifacts": {
            "model": {
                "exists": state["has_source"],
                "path": state["source_path"],
                "load_error": "",
                "complete": state["has_source"],
                "missing_field_count": 0,
                "mtime": state["source_mtime"],
                "generated_at": generated_at,
                "model": model_name,
            },
            "prompts": {
                "exists": state["prompts_exists"],
                "path": state["prompts_file"],
                "chars": os.path.getsize(state["prompts_file"]) if state["prompts_file"] and os.path.isfile(state["prompts_file"]) else 0,
                "status": prompts_status,
                "note": "编译产物可解析" if prompts_status == "ok" else "编译产物缺失或不可解析",
                "mtime": state["prompts_mtime"],
            },
            "lock": {"exists": False, "path": "", "compiled_at": "", "complete": None, "gate": {}},
        },
        "prompts_status": prompts_status,
        "prompts_note": "编译产物可解析" if prompts_status == "ok" else "编译产物缺失或不可解析",
        "stale": stale,
        "stale_reason": "剧本比当前分镜卡新，分镜可能基于旧稿" if stale else "",
        "readiness": readiness,
        "can_compile": can_compile,
        "can_compile_free": can_compile,
        "can_complete": False,
        "can_rebuild_model": False,
        "can_view_prompts": bool(state["prompts_exists"]),
        "allowed_actions": ["compile_prompts"] if can_compile else [],
        "next_action": next_action,
        "blockers": [],
        "warnings": [],
        "missing_fields": [],
        "message": f"真源 {'存在' if state['has_source'] else '缺失'}；编译产物 {prompts_status}",
        # 既有消费字段保留
        "segments": segs,
        "status": "ready" if p_res.get("count", 0) > 0 else "uncompiled",
    }
