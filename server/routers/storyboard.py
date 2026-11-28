# -*- coding: utf-8 -*-
"""server/routers/storyboard.py — 分镜设计、H3/Seedance 提示词编译、流式生成与参考图打包路由。"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from typing import Any, AsyncGenerator, Callable, Dict, List, Literal, Optional, Tuple
from fastapi import APIRouter, HTTPException, Query, Response
from server.api_contract import contract_router
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from studio_core import asset_codes, asset_store, asset_validate, llm_trace, source_manifest, video_model
from studio_core.contracts import ShotCastOverride, SubjectSlotModel
from studio_core.asset_manager import list_assets, package_segment_reference_images
from studio_core.compilers import (
    ensure_chapter_ref_plans,
    find_prompt_file,
    get_h3_segments_response,
    parse_prompt_text_to_segments,
    segments_from_storyboard_json,
)
from server.core.job_submit import project_key, submit_job
from server.core.provider_router import ProviderRouter
from server.schemas import JobSubmitResponse
from studio_core.storyboard_compiler import (
    batch_coverage_gate,
    compile_chapter_seedance,
    compile_chapter_text,
    compile_segment_text,
    chapter_card_sys_prompt,
    load_storyboard,
    parse_storyboard_card,
    prompt_override_issues,
    replace_segment_block,
    resolve_speaker_codes,
    save_storyboard,
    seg_duration_range_for,
    segment_card_sys_prompt,
    segment_duration_issues,
    split_oversized_segments,
    split_script_into_batches,
    storyboard_business_issues,
    storyboard_duration_issues,
    storyboard_path,
    storyboard_source_issues,
    validate_compiled_text,
)

# 档位真源（studio_core）：兜底拆段的缺省档与镜头编排（C-FALLBACK-RANGE@1）
from studio_core.shot_planner import SHOT_MAX, SHOT_MIN, plan_groups

from server.core.script_state import require_ready as require_script_ready
from server.core.task_manager import task_manager
from server.state import get_active_project_dir

logger = logging.getLogger("storyboard")

router = contract_router(tags=["Storyboard"])

# 全章分镜卡输出预算口径锚点（C-TOKENS@1 / C-AGENT-GEN@1）：整章一张卡的体量 4000 装不下
# （截断根因），批通道输出预算 16000 与 structured_llm 侧 STORYBOARD_MAX_TOKENS 同值；
# 16000 低于 structured_llm 溢出护栏预算上限 100000，安全。
# 其余文本场景（含单段重出，C-SEG-MIGRATE@1）统一 8000 口径（build_text_agent 工厂默认值）。
STORYBOARD_MAX_TOKENS = 16000


def _require_script_ready(project_dir: str, chapter: int) -> None:
    """进分镜前检查剧本状态；block 模式下未 ready 抛 409。"""
    result = require_script_ready(project_dir, chapter)
    if result["ok"]:
        return
    record = result["record"]
    blockers = [i for i in record.get("issues", [])
                if i.get("level") == "FAIL" and i.get("severity") == "blocker"]
    raise HTTPException(status_code=409, detail={
        "code": "script.not_ready",
        "message": f"第 {chapter} 章剧本还有 {len(blockers)} 条 blocker，先修复再进分镜",
        "status": record.get("status"),
        "source_hash": record.get("source_hash"),
        "issues": blockers,
    })


class PreflightPromptsRequest(BaseModel):
    chapter: int = 1
    project: Optional[str] = None
    drama: Optional[str] = None


class EnsurePromptsRequest(BaseModel):
    chapter: int = 1
    project: Optional[str] = None
    drama: Optional[str] = None
    force: bool = False  # 画幅/画风变更后强制重编译（忽略 fresh 早退）


class RecompilePromptsRequest(BaseModel):
    """只重编译提示词产物，不重写 storyboard 真源（画幅/画风变更用）。"""
    chapter: int = 1
    project: Optional[str] = None
    drama: Optional[str] = None


class ImportStoryboardRequest(BaseModel):
    chapter: int = 1
    project: Optional[str] = None
    drama: Optional[str] = None
    raw: Optional[str] = None
    content: Optional[str] = None


class RegenerateSegmentRequest(BaseModel):
    chapter: int = 1
    segment_id: Optional[int] = 1
    project: Optional[str] = None
    drama: Optional[str] = None
    client_request_id: Optional[str] = None


class UpdateSegmentPromptRequest(BaseModel):
    chapter: int = 1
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
    cast_overrides: Optional[List[ShotCastOverride]] = None


class UpdateSegmentCardRequest(BaseModel):
    chapter: int = 1
    segment_id: int = 1
    summary_cn: Optional[str] = None
    soundscape_cn: Optional[str] = None
    music_cn: Optional[str] = None
    subjects: Optional[List[SubjectSlotModel]] = None
    shots: Optional[List[UpdateSegmentCardShot]] = None
    frame_mode: Optional[Literal["reference", "first_last"]] = None
    strict_new: bool = True
    force_clear_override: bool = False
    project: Optional[str] = None
    drama: Optional[str] = None


@router.get("/api/storyboard/h3-segments")
async def get_h3_segments(
    chapter: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    return get_h3_segments_response(target_dir, chapter)


@router.get("/api/storyboard/segment-assets")
async def get_segment_assets(
    chapter: int = Query(1),
    segment_id: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    res = get_h3_segments_response(target_dir, chapter)
    segs = res.get("segments") or []
    target_seg = next((s for s in segs if s["segment_id"] == segment_id), None)
    if not target_seg:
        return {"ok": False, "error": f"未找到第 {chapter} 章第 {segment_id} 段"}

    return {
        "ok": True,
        "chapter": chapter,
        "segment_id": segment_id,
        "ref_images": target_seg.get("ref_images", []),
    }


@router.get("/api/storyboard/export-segment-assets", response_class=Response)
async def export_segment_assets_zip(
    chapter: int = Query(1),
    segment_id: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    """【Seedance 2.0 专属出片利器】将该段引用的所有参考图按 @图片1.png、@图片2.png 命名一键打包下载。"""
    target_dir = get_active_project_dir(project or drama)
    source = load_storyboard(target_dir, chapter) or {}
    source_seg = next((seg for seg in source.get("segments", [])
                       if seg.get("segment_id") == segment_id), None)
    if source_seg is not None:
        last_segment_id = max((int(seg.get("segment_id") or 0) for seg in source.get("segments", [])), default=segment_id)
        rule = video_model.segment_rule(video_model.read_video_model(target_dir))
        delivery_issues = storyboard_business_issues(
            {"segments": [source_seg]}, target_dir)
        delivery_issues += segment_duration_issues(
            source_seg, rule, is_final=(segment_id == last_segment_id))
        if delivery_issues:
            raise HTTPException(status_code=409, detail={
                "code": "storyboard.not_delivery_ready",
                "message": "该段尚未达到出片条件，请先补齐分镜字段与 approved/video_ready 参考图",
                "issues": delivery_issues,
            })
    res = get_h3_segments_response(target_dir, chapter)
    segs = res.get("segments") or []
    target_seg = next((s for s in segs if s["segment_id"] == segment_id), None)
    if not target_seg:
        raise HTTPException(status_code=404, detail=f"未找到第 {chapter} 章第 {segment_id} 段数据")

    ref_images = target_seg.get("ref_images", [])
    duration_label = target_seg.get("duration_label", "")
    seedance_prompt = target_seg.get("seedance_prompt") or target_seg.get("full_prompt", "")

    zip_bytes, filename = package_segment_reference_images(
        project_dir=target_dir,
        ep=chapter,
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
    chapter: Optional[int] = Query(None),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    chapter_to_check = [chapter] if chapter is not None else [1]
    statuses = []

    for chapter_num in chapter_to_check:
        state = _chapter_source_state(target_dir, chapter_num)
        status = state["prompts_status"]
        statuses.append({
            "chapter": chapter_num,
            "status": "compiled" if status == "ok" else status,
            "prompts_status": status,
            "file": os.path.relpath(state["prompts_file"], target_dir).replace("\\", "/") if state["prompts_file"] else "",
            "prompt_file": os.path.relpath(state["prompts_file"], target_dir).replace("\\", "/") if state["prompts_file"] else "",
            "duration_errors": state["duration_errors"],
        })

    return {
        "ok": True,
        "chapters": statuses,
        "statuses": statuses,
        "is_compiled": any(s["status"] == "compiled" for s in statuses),
    }


def _chapter_source_state(target_dir: str, chapter: int) -> Dict[str, Any]:
    """分镜链路真值状态：真源 JSON / 剧本 / 编译产物三个文件的存在性与新鲜度。

    preflight / view / ensure 三个守门路由共用同一口径，不再各说各话。
    """
    source_path = storyboard_path(target_dir, chapter)
    has_source = os.path.isfile(source_path)
    script_path = ""
    for cand in (
        os.path.join(target_dir, "scripts", f"ch-{chapter:03d}.md"),
        os.path.join(target_dir, "scripts", f"ch-{chapter}.md"),
        os.path.join(target_dir, ".studio", "script-drafts", f"ch-{chapter:03d}.md"),
    ):
        if os.path.isfile(cand):
            script_path = cand
            break

    def _mtime(path: str) -> str:
        try:
            return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(os.path.getmtime(path)))
        except OSError:
            return ""

    prompts_file = find_prompt_file(target_dir, chapter)
    if has_source:
        # 有真源时只认 canonical 编译产物（prompts/ch-NNN.md）：deliver/ candidate/ 等旧引擎
        # 兜底文件不得把编译状态顶回 ok——否则 ensure 永远认为产物已齐，真源重编译永远不会发生
        canonical = os.path.join(target_dir, "prompts", f"ch-{chapter:03d}.md")
        prompts_file = canonical if os.path.isfile(canonical) and os.path.getsize(canonical) > 0 else None
    prompts_exists = prompts_file is not None and os.path.isfile(prompts_file) and os.path.getsize(prompts_file) > 0
    prompts_outdated = bool(
        has_source and prompts_exists and
        os.stat(source_path).st_mtime_ns > os.stat(prompts_file).st_mtime_ns)
    source_data = load_storyboard(target_dir, chapter) if has_source else None
    segments = segments_from_storyboard_json(target_dir, chapter) if has_source else []
    duration_errors = storyboard_duration_issues(source_data, target_dir) if source_data else []
    source_errors = storyboard_source_issues(
        source_data, target_dir, stage="authoring") if source_data else []
    delivery_errors = storyboard_source_issues(source_data, target_dir) if source_data else []
    # 编译产物 ok 的口径：文件存在且能解析出段（legacy 项目按旧解析口径同样成立）
    parsed_ok = False
    if prompts_exists:
        if has_source:
            parsed = segments
        else:
            try:
                with open(prompts_file, "r", encoding="utf-8") as f:
                    parsed = parse_prompt_text_to_segments(f.read(), chapter, target_dir)
            except Exception:
                parsed = []
        parsed_ok = any(s.get("full_prompt") for s in parsed)
    prompts_status = "stale" if source_errors or prompts_outdated else (
        "ok" if (prompts_exists and parsed_ok) else "missing")
    prompts_note = ("分镜真源未通过业务门禁：" + "；".join(source_errors) if source_errors else (
        "分镜真源已更新，出片提示词待重新编译" if prompts_outdated else (
            "编译产物可解析" if prompts_status == "ok" else "编译产物缺失或不可解析")))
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
        "prompts_note": prompts_note,
        "duration_errors": duration_errors,
        "source_errors": source_errors,
        "delivery_errors": delivery_errors,
        "source_segment_count": len(segments),
    }


def _ensure_compile_chapter(target_dir: str, chapter: int) -> Dict[str, Any]:
    """编译产物缺失时的确定性补编译：有真源重编译；无真源从剧本兜底建卡再编译。"""
    data = load_storyboard(target_dir, chapter)
    if not data:
        script_text = find_script_text(target_dir, chapter)
        data = build_fallback_storyboard_json(
            script_text, chapter, list_assets(target_dir),
            video_model_value=video_model.read_video_model(target_dir),
            project_dir=target_dir)
    data, h3_text, seedance_text, issues, _validate = _compile_storyboard_candidate(
        target_dir, chapter, data)
    _publish_storyboard_artifacts(target_dir, chapter, data, h3_text, seedance_text)
    return {"data": data, "issues": issues}


@router.post("/api/storyboard/recompile-prompts")
async def recompile_prompts(req: RecompilePromptsRequest):
    """画幅/画风变更后的轻量重编：读现有真源 → 重写 H3 + Seedance 产物，不碰 storyboard JSON。"""
    target_dir = get_active_project_dir(req.project or req.drama)
    _require_script_ready(target_dir, req.chapter)
    data = load_storyboard(target_dir, req.chapter)
    if not data:
        raise HTTPException(status_code=409, detail="当前项目还没有本章中文分镜卡真源，请先重新分镜")
    try:
        _data, h3_text, seedance_text, issues, _validate = _compile_storyboard_candidate(
            target_dir, req.chapter, data)
        _publish_storyboard_artifacts(target_dir, req.chapter, _data, h3_text, seedance_text,
                                      write_source=False)
    except Exception as e:
        logger.error("recompile-prompts 失败 chapter=%s: %s", req.chapter, e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"提示词重编译失败：{e}")
    return {"ok": True, "chapter": req.chapter, "recompiled": True, "issues": issues}


@router.post("/api/storyboard/preflight-prompts")
async def preflight_prompts(req: PreflightPromptsRequest):
    """真预检：按真源/编译产物实态给守门结论，不再恒 passed 的说谎桩。"""
    target_dir = get_active_project_dir(req.project or req.drama)
    state = _chapter_source_state(target_dir, req.chapter)
    has_material = bool(state["has_source"] or state["script_path"] or state["prompts_exists"])
    blockers: List[Dict[str, Any]] = []
    if not has_material:
        blockers.append({
            "level": "FAIL",
            "gate": "source",
            "code": "missing_storyboard_source",
            "message": "缺少剧本与分镜真源：先生成剧本与分镜，才能编译提示词",
            "hint": "先生成剧本，再出分镜；提示词编译只读真源",
            "location": {"chapter": req.chapter},
        })

    prompts_status = state["prompts_status"]
    can_compile = has_material and prompts_status != "ok"
    return {
        "ok": True,
        "chapter": req.chapter,
        "passed": prompts_status == "ok",
        "has_existing": bool(state["prompts_exists"]),
        "prompts_status": prompts_status,
        "prompts_note": state["prompts_note"],
        "can_compile": can_compile,
        "can_view_prompts": bool(state["prompts_exists"]),
        "storyboard_file": state["source_path"],
        "storyboard_missing": not state["has_source"],
        "blockers": blockers,
        "delivery_ready": prompts_status == "ok" and not state["delivery_errors"],
        "delivery_blockers": state["delivery_errors"],
        "warnings": [],
        "missing_fields": [],
    }


@router.post("/api/storyboard/ensure-prompts")
async def ensure_prompts(req: EnsurePromptsRequest):
    """自动补编译（免费、确定性）：产物齐全就跳过；缺失就按真源（或剧本兜底卡）重编译。"""
    target_dir = get_active_project_dir(req.project or req.drama)
    _require_script_ready(target_dir, req.chapter)
    state = _chapter_source_state(target_dir, req.chapter)

    if state["prompts_status"] == "ok" and not req.force:
        p_file = state["prompts_file"]
        return {
            "ok": True,
            "chapter": req.chapter,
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
            "chapter": req.chapter,
            "compiled": False,
            "skipped": True,
            "reason": "blocked",
            "prompts_status": "missing",
            "prompt_file": "",
            "prompt_chars": 0,
            "view": None,
        }

    try:
        result = _ensure_compile_chapter(target_dir, req.chapter)
    except Exception as e:
        logger.error("ensure-prompts 编译失败 chapter=%s: %s", req.chapter, e, exc_info=True)
        return {
            "ok": False,
            "chapter": req.chapter,
            "compiled": False,
            "skipped": False,
            "reason": "compile_failed",
            "prompts_status": "missing",
            "prompt_file": "",
            "prompt_chars": 0,
            "error": f"编译失败: {e}",
        }

    p_file = find_prompt_file(target_dir, req.chapter)
    return {
        "ok": True,
        "chapter": req.chapter,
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
    data = load_storyboard(target_dir, req.chapter)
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
    source_errors = storyboard_source_issues(data, target_dir, stage="authoring")
    if source_errors:
        raise HTTPException(status_code=422, detail="；".join(source_errors))
    save_storyboard(target_dir, req.chapter, data, stage="authoring")
    return {
        "ok": True,
        "chapter": req.chapter,
        "written": len(written),
        "segments": written,
        "skipped": len(skipped),
        "issues": [f"段 {i} 不在真源里，已跳过" for i in skipped],
        "notes": ["导入内容已写入对应段的手改稿（override），与分镜卡不同步"],
    }


@router.get("/api/storyboard/export-messages")
async def export_storyboard_messages(
    chapter: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    """真导出：把每段提示词（override 优先）拼成可复制到外部模型的消息体。"""
    target_dir = get_active_project_dir(project or drama)
    source = load_storyboard(target_dir, chapter)
    if source:
        delivery_issues = storyboard_source_issues(source, target_dir)
        state = _chapter_source_state(target_dir, chapter)
        if state["prompts_status"] != "ok":
            delivery_issues.append("ERROR: 编译产物缺失或已过期，请先重新编译")
        if delivery_issues:
            raise HTTPException(status_code=409, detail={
                "code": "storyboard.not_delivery_ready",
                "message": "分镜尚未达到出片条件，请先补齐字段、参考图并重新编译",
                "issues": delivery_issues,
            })
    res = get_h3_segments_response(target_dir, chapter)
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
    user_p = f"以下是第 {chapter} 章的全部 {len(segs)} 段分镜提示词：\n\n" + "\n\n".join(body_blocks)
    return {
        "ok": True,
        "stage": "storyboard",
        "chapter": chapter,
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


def find_script_text(project_dir: str, chapter: int) -> str:
    """寻找剧本文本"""
    cands = [
        os.path.join(project_dir, "scripts", f"ch-{chapter:03d}.md"),
        os.path.join(project_dir, "scripts", f"ch-{chapter}.md"),
        os.path.join(project_dir, ".studio", "script-drafts", f"ch-{chapter:03d}.md"),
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


def _atomic_write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp-{time.time_ns()}"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _publish_storyboard_artifacts(
    target_dir: str,
    chapter: int,
    data: Dict[str, Any],
    h3_text: str,
    seedance_text: str,
    model: Optional[str] = None,
    *,
    write_source: bool = True,
) -> None:
    paths = {
        os.path.join(target_dir, "prompts", f"ch-{chapter:03d}.md"): h3_text,
        os.path.join(target_dir, "h3", f"h3-prompts-ch{chapter}.md"): h3_text,
        os.path.join(target_dir, "prompts", f"ch-{chapter:03d}.seedance.md"): seedance_text,
    }
    if write_source:
        paths[storyboard_path(target_dir, chapter)] = None
    backups: Dict[str, Optional[bytes]] = {}
    for path in paths:
        if os.path.isfile(path):
            with open(path, "rb") as handle:
                backups[path] = handle.read()
        else:
            backups[path] = None
    staged: Dict[str, str] = {}
    replaced: List[str] = []
    try:
        for path, text in paths.items():
            if text is None:
                continue
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = f"{path}.tmp-{time.time_ns()}"
            with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
            staged[path] = tmp
        if write_source:
            save_storyboard(target_dir, chapter, data, model=model)
            replaced.append(storyboard_path(target_dir, chapter))
        for path, tmp in staged.items():
            os.replace(tmp, path)
            replaced.append(path)
            os.utime(path, None)
    except Exception:
        for path in reversed(replaced):
            previous = backups[path]
            if previous is None:
                if os.path.isfile(path):
                    os.remove(path)
                continue
            os.makedirs(os.path.dirname(path), exist_ok=True)
            restore = f"{path}.restore-{time.time_ns()}"
            with open(restore, "wb") as handle:
                handle.write(previous)
            os.replace(restore, path)
        raise
    finally:
        for tmp in staged.values():
            if os.path.exists(tmp):
                os.remove(tmp)
    try:
        source_manifest.write(target_dir, chapter, "storyboard")
    except Exception:
        logger.warning("source_manifest 写入失败 chapter=%s", chapter, exc_info=True)
    try:
        ensure_chapter_ref_plans(target_dir, data, write=True)
    except Exception:
        logger.warning("ref_plan 同步写入失败 chapter=%s", chapter, exc_info=True)


def _compile_storyboard_candidate(
    target_dir: str, chapter: int, data: Dict[str, Any], model: Optional[str] = None,
    *, authoring: bool = False,
) -> Tuple[Dict[str, Any], str, str, List[str], List[Tuple[str, str]]]:
    resolve_speaker_codes(data, target_dir)
    data, split_issues = split_oversized_segments(data, target_dir)
    split_errors = [issue for issue in split_issues if issue.startswith("ERROR:")]
    if split_errors:
        raise ValueError("；".join(split_errors))
    if authoring:
        delivery_issues = storyboard_business_issues(data, target_dir)
        if delivery_issues:
            notes = ["WARN: 分镜草稿已保存；补齐出片字段与参考图后可重新编译"]
            notes.extend("WARN: " + issue.removeprefix("ERROR: ") for issue in delivery_issues)
            return data, "", "", split_issues + notes, []
    h3_text, compile_issues = compile_chapter_text(data, target_dir)
    seedance_text = compile_chapter_seedance(data, target_dir)
    validate_issues = validate_compiled_text(h3_text, project_dir=target_dir)
    seedance_issues = [(level, message) for level, message in (
        ("ERROR", issue.removeprefix("ERROR: ")) for issue in prompt_override_issues(
            seedance_text, "Seedance 编译产物")
    )]
    blockers = [issue for issue in compile_issues if issue.startswith("ERROR:")]
    blockers.extend(f"{level}: {message}" for level, message in validate_issues + seedance_issues
                    if level in ("ERROR", "FAIL"))
    if blockers:
        raise ValueError("；".join(blockers))
    return data, h3_text, seedance_text, split_issues + compile_issues, validate_issues


def save_prompts_file(project_dir: str, chapter: int, text: str) -> str:
    """持久化保存提示词文件到标准路径"""
    prompts_dir = os.path.join(project_dir, "prompts")
    h3_dir = os.path.join(project_dir, "h3")
    os.makedirs(prompts_dir, exist_ok=True)
    os.makedirs(h3_dir, exist_ok=True)

    p_file = os.path.join(prompts_dir, f"ch-{chapter:03d}.md")
    _atomic_write_text(p_file, text)

    # 兼容写入 h3 目录
    h3_file = os.path.join(h3_dir, f"h3-prompts-ch{chapter}.md")
    try:
        _atomic_write_text(h3_file, text)
    except Exception:
        pass

    try:
        source_manifest.write(project_dir, chapter, "storyboard")
    except Exception:
        logger.warning("source_manifest 写入失败 chapter=%s", chapter, exc_info=True)

    return p_file


def save_seedance_file(project_dir: str, chapter: int, text: str) -> str:
    """Seedance 2.0 中文协议编译产物（派生文件，与 H3 编译稿同层）。"""
    prompts_dir = os.path.join(project_dir, "prompts")
    os.makedirs(prompts_dir, exist_ok=True)
    sd_file = os.path.join(prompts_dir, f"ch-{chapter:03d}.seedance.md")
    _atomic_write_text(sd_file, text)
    return sd_file


def build_fallback_storyboard_text(script_text: str, chapter: int, assets: List[Dict[str, Any]],
                                  video_model_value: Optional[str] = None) -> str:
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
            ["章末悬念与转折反转"],
        ]

    out_lines = []
    rule = video_model.segment_rule(video_model_value)
    duration = int(rule.target_seconds or rule.preferred_min_seconds)
    for s_idx, seg in enumerate(segments_raw[:6], 1):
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


def _persist_storyboard_chapter(target_dir: str, chapter: int, data: Dict[str, Any],
                                model: Optional[str] = None,
                                ) -> Tuple[List[str], List[Tuple[str, str]], bool]:
    """创作期保存真源；仅出片级字段与资产齐备时发布双语提示词。"""
    data, h3_text, seedance_text, compile_issues, validate_issues = _compile_storyboard_candidate(
        target_dir, chapter, data, model=model, authoring=True)
    recompiled = bool(h3_text)
    if recompiled:
        _publish_storyboard_artifacts(target_dir, chapter, data, h3_text, seedance_text, model=model)
    else:
        for seg in data.get("segments", []):
            if isinstance(seg, dict):
                seg["compile_issues"] = compile_issues[:4]
        save_storyboard(target_dir, chapter, data, model=model, stage="authoring")
        # 不写 source_manifest：这一次没有重新产出 prompts/，写清单会把「旧提示词」
        # 记成当前编译产物，交付锁就会误判 fresh。保留上一次编译的旧清单，
        # 让 storyboard 输入哈希自然变 stale，交付门就能拦住。没有旧清单时才落到 WARN。
    return compile_issues, validate_issues, recompiled


def _recompile_segment_to_files(target_dir: str, chapter: int, seg_id: int, data: Dict[str, Any],
                                model: Optional[str] = None,
                                ) -> Tuple[List[str], List[Tuple[str, str]], bool]:
    """单段变更保存整章候选；不完整草稿不覆盖既有出片提示词。"""
    if not any(seg.get("segment_id") == seg_id for seg in data.get("segments", [])):
        raise ValueError(f"真源里没有段 {seg_id}")
    return _persist_storyboard_chapter(target_dir, chapter, data, model=model)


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


def _resolve_fallback_subject(
    asset: Optional[Dict[str, Any]],
    slot: int,
    default_code: str,
    default_name: str,
    reg: Any = None,
) -> Dict[str, Any]:
    raw_code = str(
        (asset or {}).get("look_id") or (asset or {}).get("code") or default_code
    ).strip().upper()
    base_code = default_code
    try:
        _, base_code, _, _ = asset_codes.normalize(raw_code)
    except ValueError:
        pass
    eid = str((asset or {}).get("entity_id") or "").strip()
    uid = str((asset or {}).get("look_uid") or "").strip() or None
    lk_id = str((asset or {}).get("look_id") or raw_code or default_code).strip().upper()
    name = str((asset or {}).get("name") or default_name)

    if reg is not None and getattr(reg, "identities", None):
        ident = reg.identities.get(eid) if eid else None
        if ident is None:
            ident = next(
                (
                    it
                    for it in reg.identities.values()
                    if it.status == "active" and not it.merged_into and it.base_code.upper() == base_code
                ),
                None,
            )
        if ident is not None:
            eid = ident.entity_id
            base_lk = next(
                (
                    lk
                    for lk in reg.looks.values()
                    if lk.entity_id == ident.entity_id
                    and lk.variant_type == "base"
                    and lk.status != "retired"
                ),
                None,
            ) or next((lk for lk in reg.looks.values() if lk.entity_id == ident.entity_id), None)
            if base_lk is not None:
                uid = base_lk.uid
                lk_id = base_lk.look_id
            else:
                lk_id = ident.base_code
            if not (asset or {}).get("name"):
                name = ident.canonical_name
    if not eid:
        eid = asset_codes.entity_id_for(base_code) if asset_codes.BASE_RE.fullmatch(base_code) else f"ENT-{base_code}"

    return {
        "slot": slot,
        "entity_id": eid,
        "look_uid": uid,
        "look_id": lk_id,
        "name": name,
        "casting_evidence": {"source": "fallback"},
    }


def build_fallback_storyboard_json(
    script_text: str, chapter: int, assets: List[Dict[str, Any]],
    seg_lo: Optional[float] = None, seg_hi: Optional[float] = None,
    seg_id_offset: int = 0, *, is_final: bool = True,
    video_model_value: Optional[str] = None,
    project_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """无 LLM 兜底：从剧本【镜 N】行确定性构造中文分镜卡真源（每 3 镜并一段）。

    段长 clamp 从出片档位真源派生（C-FALLBACK-RANGE@1 / R2）：调用方传
    seg_duration_range_for(target_dir) 的展开值；缺省时按默认档
    （video_model.segment_dur_range(None)）取，与存量行为等价。
    seg_id_offset（C-BATCH@1）：批级兜底的段号偏移，产出段 segment_id = 1+offset..N+offset；
    缺省 0 与存量行为等价（合并路径会全章重编，偏移仅用于批间产物连续）。
    """
    if seg_lo is None or seg_hi is None:
        seg_lo, seg_hi = video_model.segment_dur_range(None)
    reg = asset_store.load_registry(project_dir) if project_dir else None
    chr_assets = [a for a in assets if a.get("kind") == "character"]
    scn_assets = [a for a in assets if a.get("kind") == "scene"]
    subjects = [
        _resolve_fallback_subject(
            chr_assets[0] if chr_assets else None, 1, "CHR-001", "主角", reg=reg
        )
    ]
    if scn_assets:
        subjects.append(
            _resolve_fallback_subject(scn_assets[0], 2, "SCN-001", "", reg=reg)
        )

    shots: List[Dict[str, Any]] = []
    cur_shot: Optional[Dict[str, Any]] = None
    for line in (script_text or "").splitlines():
        m = _SCRIPT_SHOT_RE.search(line)
        if m:
            head = _parse_shot_head(m.group(2))
            if head:
                size, move, dur = head
                cur_shot = {"no": len(shots) + 1, "size": size, "move": move,
                            "dur_sec": dur, "action_cn": "", "action_en": "",
                            "dialogue": [], "cast_overrides": []}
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
        shots = [{"no": i, "size": "中景", "move": "缓推", "dur_sec": 3.0,
                  "action_cn": "主角登场，遭遇关键剧情转折，情绪推向冲突高点。",
                  "action_en": "", "dialogue": [], "cast_overrides": []}
                 for i in range(1, 6)]

    # 段概括从镜头动作派生（元文案「兜底拆解」会泄漏进出片提示词，不写）
    def _seg_summary(chunk_shots: List[Dict[str, Any]]) -> str:
        first = (chunk_shots[0].get("action_cn") or "").strip()
        return (first[:32] + "…") if len(first) > 32 else (first or "剧情按剧本镜头推进")

    rule = video_model.segment_rule(video_model_value)
    if rule.target_seconds is not None:
        plan_shots = [{"no": sh["no"], "place": "", "dur": float(sh["dur_sec"]),
                       "action": sh.get("action_cn", ""), "lines": []}
                      for sh in shots]
        groups, plan_notes, plan_error = plan_groups(
            plan_shots, video_model=video_model_value, allow_short_final=is_final)
        if not plan_error:
            source_by_no = {sh["no"]: sh for sh in shots}
            segments: List[Dict[str, Any]] = []
            for group in groups:
                chunk = []
                for planned in group:
                    copied = dict(source_by_no[planned["no"]])
                    copied["dur_sec"] = planned["dur"]
                    chunk.append(copied)
                segments.append({
                    "segment_id": len(segments) + 1 + seg_id_offset,
                    "duration_sec": int(round(sum(sh["dur_sec"] for sh in chunk))),
                    "frame_mode": "reference",
                    "summary_cn": _seg_summary(chunk),
                    "summary_en": "", "subjects": [dict(s) for s in subjects], "shots": chunk,
                    "soundscape_cn": "", "soundscape_en": "",
                    "music_cn": "", "music_en": "", "compile_issues": [],
                    "prompt_override": None, "seedance_override": None,
                })
            return {"version": 1, "chapter": chapter, "style_en": "",
                    "segments": segments, "issues": ["WARN: " + n for n in plan_notes]}
        return {"version": 1, "chapter": chapter, "style_en": "", "segments": [],
                "issues": ["ERROR: " + plan_error]}

    segments = []
    chunk: List[Dict[str, Any]] = []
    for sh in shots:
        chunk.append(sh)
        total = sum(x["dur_sec"] for x in chunk)
        if len(chunk) >= 3 or total >= 12:
            seg_id = len(segments) + 1 + seg_id_offset
            segments.append({
                "segment_id": seg_id, "duration_sec": int(min(int(seg_hi), max(int(seg_lo), round(total)))),
                "frame_mode": "reference",
                "summary_cn": _seg_summary(chunk),
                "summary_en": "", "subjects": [dict(s) for s in subjects], "shots": chunk,
                "soundscape_cn": "", "soundscape_en": "", "music_cn": "", "music_en": "",
                "compile_issues": [], "prompt_override": None, "seedance_override": None,
            })
            chunk = []
    if chunk:
        seg_id = len(segments) + 1 + seg_id_offset
        segments.append({
            "segment_id": seg_id, "duration_sec": int(min(int(seg_hi), max(int(seg_lo), round(sum(x["dur_sec"] for x in chunk))))),
            "frame_mode": "reference",
            "summary_cn": _seg_summary(chunk),
            "summary_en": "", "subjects": [dict(s) for s in subjects], "shots": chunk,
            "soundscape_cn": "", "soundscape_en": "", "music_cn": "", "music_en": "",
            "compile_issues": [], "prompt_override": None, "seedance_override": None,
        })

    return {"version": 1, "chapter": chapter, "style_en": "", "segments": segments}



# 兼容别名：指令真源已上移 core（prompt_registry 动态引用），支持按剧目读取覆盖
def _signals_for(target_dir: str, chapter: int) -> List[str]:
    try:
        from server.core import signals
        return signals.active(signals.detect(target_dir, chapter))
    except Exception:
        return []


def _record_rule_usage(target_dir: str, chapter: int, stage: str, gate: str,
                       system_prompt: str, signals: Optional[List[str]],
                       job_id: Optional[str] = None) -> None:
    """D13：把本次提示词实际挂载的硬契约片段写进任务事件（只存 id/hash）。"""
    try:
        from server.core import studio_rules
        studio_rules.record_prompt(target_dir, chapter, stage, gate,
                                   "storyboard_card_director", system_prompt,
                                   signals=signals or [], job_id=job_id)
    except Exception as exc:
        logger.warning("rule_usage 记录失败（不阻断生成）: %s", exc)


def _chapter_card_sys_prompt(target_dir: Optional[str] = None, signals: Optional[List[str]] = None) -> str:
    if target_dir:
        try:
            from server.core.prompt_registry import prompt_registry
            ex = prompt_registry.render_prompt_ex(
                "storyboard_card_director", {}, target_dir,
                target="storyboard_card_director", signals=signals or [])
            if ex.get("system"):
                return ex["system"]
        except Exception:
            pass
    return chapter_card_sys_prompt(project_dir=target_dir)


def _segment_card_sys_prompt(seg_id: int, target_dir: Optional[str] = None,
                             signals: Optional[List[str]] = None) -> str:
    if target_dir:
        try:
            from server.core.prompt_registry import prompt_registry
            ex = prompt_registry.render_prompt_ex(
                "segment_card_refine", {}, target_dir,
                target="storyboard_card_director", signals=signals or [])
            if ex.get("system"):
                return ex["system"]
        except Exception:
            pass
    return segment_card_sys_prompt(seg_id, project_dir=target_dir)



def _seg_card_reference_text(target_dir: str, chapter: int, seg_id: int) -> str:
    """取该段现有内容作为重出参考：有真源取中文卡文本，否则取协议段块（legacy）。"""
    data = load_storyboard(target_dir, chapter)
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
    p_file = find_prompt_file(target_dir, chapter)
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


def make_batch_validator(target_dir: str, chapter: int,
                         project_dir: Optional[str] = None) -> Callable[[str], Tuple[bool, List[str]]]:
    """C-VALIDATOR@1：批次校验回调（供 structured_llm.run_storyboard_batches 注入）。

    闭包按 parse_storyboard_card → _card_output_usable → batch_coverage_gate 顺序判定，
    ok=False 时 errors 为 ERROR/WARN 文案列表（parse issues + 批覆盖门文案）。
    validate_fn.batch_script 由编排侧在每批开始时绑定该批剧本文本（覆盖门口径入参）；
    validate_fn.batch_data 持有最近一次成功 parse 的产物（C-AGENT@1 校验通过后直接取用，
    免二次解析）；validate_fn.batch_produced 累计已通过批次的段数（fallback_fn 的
    seg_id_offset 来源）。
    """
    name_map = _name_by_code(target_dir)
    parse_dir = project_dir or target_dir
    produced = {"count": 0}

    def validate_fn(raw: str) -> Tuple[bool, List[str]]:
        validate_fn.batch_data = None
        try:
            data, parse_issues = parse_storyboard_card(
                raw, chapter, name_map, project_dir=parse_dir,
                is_final=bool(getattr(validate_fn, "batch_is_final", False)))
        except Exception as exc:
            return False, [f"ERROR: 分镜卡解析异常: {exc}"]
        if not _card_output_usable(data):
            return False, list(parse_issues) + ["ERROR: 分镜卡没有任何段"]
        if any(issue.startswith("ERROR:") for issue in parse_issues):
            return False, list(parse_issues)
        business_issues = storyboard_business_issues(data, parse_dir, stage="authoring")
        if business_issues:
            return False, list(parse_issues) + business_issues
        gate = batch_coverage_gate(data, validate_fn.batch_script, parse_dir)
        gate_msgs = [f"{lv}: {msg}" for lv, msg in gate]
        if any(lv == "ERROR" for lv, _ in gate):
            return False, gate_msgs + list(parse_issues)
        produced["count"] += len((data or {}).get("segments") or [])
        validate_fn.batch_data = data
        return True, gate_msgs + list(parse_issues)

    validate_fn.batch_data = None
    validate_fn.batch_script = ""
    validate_fn.batch_produced = produced
    return validate_fn


def validate_segment_card(target_dir: str, chapter: int, seg_id: int,
                          card_text: str) -> Tuple[bool, List[str], Optional[Dict[str, Any]]]:
    """C-SEG-MIGRATE@1：单段卡纯判定（parse → 段提取（无匹配取首段）→ shots 非空）。

    不改真源不落盘。返回 (ok, errors, parsed_seg)：parsed_seg 为归位后的 new_seg
    （segment_id=seg_id、override 置空）或 None；errors 为 parse issues，
    失败时追加「ERROR: 第 N 段输出未按中文分镜卡格式解析成功」。
    """
    current = load_storyboard(target_dir, chapter) or {}
    current_segments = current.get("segments") or []
    last_segment_id = max((int(s.get("segment_id") or 0) for s in current_segments
                           if isinstance(s, dict)), default=seg_id)
    try:
        parsed, issues = parse_storyboard_card(
            card_text, chapter, _name_by_code(target_dir), project_dir=target_dir,
            is_final=(seg_id == last_segment_id))
    except Exception as exc:
        return False, [f"ERROR: 分镜卡解析异常: {exc}"], None
    seg_list = (parsed or {}).get("segments", [])
    new_seg = next((s for s in seg_list if s.get("segment_id") == seg_id), None) or (seg_list[0] if seg_list else None)
    if not new_seg or not new_seg.get("shots"):
        return False, list(issues) + [f"ERROR: 第 {seg_id} 段输出未按中文分镜卡格式解析成功"], None
    if any(issue.startswith("ERROR:") for issue in issues):
        return False, list(issues), None
    business_issues = storyboard_business_issues(
        {"segments": [new_seg]}, target_dir, stage="authoring")
    if business_issues:
        return False, list(issues) + business_issues, None
    new_seg["segment_id"] = seg_id
    new_seg["prompt_override"] = None
    new_seg["seedance_override"] = None
    return True, list(issues), new_seg


def _persist_regenerated_segment(target_dir: str, chapter: int, seg_id: int,
                                 new_seg: Dict[str, Any],
                                 model: Optional[str] = None) -> Tuple[Dict[str, Any], List[str], bool]:
    """C-SEG-MIGRATE@1 第二段：校验通过后一次落盘（真源该段替换 + 单段重编译两份产物）。

    真源不存在时先用剧本兜底拆解建底稿，再用新卡覆盖该段（避免真源只有一段、其余段消失）。
    返回 (data, persist_issues)。
    """
    data = load_storyboard(target_dir, chapter)
    if not data:
        data = build_fallback_storyboard_json(
            find_script_text(target_dir, chapter), chapter, list_assets(target_dir),
            video_model_value=video_model.read_video_model(target_dir),
            project_dir=target_dir)
    segs = [s for s in data.get("segments", []) if s.get("segment_id") != seg_id]
    segs.append(new_seg)
    segs.sort(key=lambda s: s.get("segment_id") or 0)
    data["segments"] = segs

    resolve_speaker_codes(data, target_dir)
    compile_issues, validate_issues, recompiled = _recompile_segment_to_files(
        target_dir, chapter, seg_id, data, model=model)
    return data, compile_issues + [f"{lv}: {msg}" for lv, msg in validate_issues], recompiled


def _apply_regenerated_segment_card(target_dir: str, chapter: int, seg_id: int, card_text: str,
                                    model: Optional[str] = None,
                                    ) -> Tuple[Optional[Dict[str, Any]], List[str], bool]:
    """单段重出后处理：validate_segment_card 纯判定 → 通过后一次落盘编译（两段式）。

    解析判定与落盘拆离（C-SEG-MIGRATE@1）：判定失败返回 (None, issues) 不写盘。
    """
    ok, issues, new_seg = validate_segment_card(target_dir, chapter, seg_id, card_text)
    if not ok or new_seg is None:
        return None, issues, False
    data, persist_issues, recompiled = _persist_regenerated_segment(
        target_dir, chapter, seg_id, new_seg, model=model)
    return data, issues + persist_issues, recompiled


def _require_prompt_duration(prompt: str, segment_id: int, is_final: bool, project_dir: str) -> None:
    rule = video_model.segment_rule(video_model.read_video_model(project_dir))
    if rule.target_seconds is None:
        return
    match = re.search(r"段\s*%d\s*[·:：]\s*(\d+(?:\.\d+)?)\s*s" % segment_id, prompt)
    duration = float(match.group(1)) if match else 0.0
    if not video_model.duration_matches_rule(rule, duration, is_final=is_final):
        expected = ("%g~%g" % (rule.min_seconds, rule.target_seconds)
                    if is_final else "%g" % rule.target_seconds)
        raise HTTPException(status_code=409, detail=(
            "第 %d 段手改稿时长必须为 %s 秒；当前为 %gs" %
            (segment_id, expected, duration)))


@router.post("/api/storyboard/update-segment-prompt")
async def update_segment_prompt(req: UpdateSegmentPromptRequest):
    """保存指定段提示词手改稿（override 语义，不改编译产物文件）。

    有真源（storyboard JSON）时：写 segments[n].prompt_override / seedance_override，
    prompt 留空表示清除 override 回到编译稿。无真源时保持旧语义：直接改写提示词文件
    （legacy 项目未迁移前的兼容路径）。
    """
    target_dir = get_active_project_dir(req.project or req.drama)
    track = "seedance" if req.track == "seedance" else "h3"
    data = load_storyboard(target_dir, req.chapter)

    if data:
        seg = next((s for s in data.get("segments", []) if s.get("segment_id") == req.segment_id), None)
        if seg is None:
            raise HTTPException(status_code=404, detail=f"真源里没有段 {req.segment_id}，请先重新分镜")
        prompt = (req.prompt or "").strip()
        if not prompt:
            seg["prompt_override" if track == "h3" else "seedance_override"] = None
            message = f"第 {req.chapter} 章第 {req.segment_id} 段手改稿已清除，回到编译稿"
        else:
            last_segment_id = max((int(s.get("segment_id") or 0) for s in data.get("segments", [])
                                   if isinstance(s, dict)), default=req.segment_id)
            _require_prompt_duration(prompt, req.segment_id,
                                     req.segment_id == last_segment_id, target_dir)
            seg["prompt_override" if track == "h3" else "seedance_override"] = prompt
            message = f"第 {req.chapter} 章第 {req.segment_id} 段手改稿已保存（与分镜卡不同步）"
        try:
            source_path = storyboard_path(target_dir, req.chapter)
            prompts_path = os.path.join(target_dir, "prompts", f"ch-{req.chapter:03d}.md")
            prompts_were_current = bool(
                os.path.isfile(prompts_path) and
                os.stat(source_path).st_mtime_ns <= os.stat(prompts_path).st_mtime_ns
            )
            save_storyboard(target_dir, req.chapter, data, stage="authoring")
            if prompts_were_current:
                for path in (
                    prompts_path,
                    os.path.join(target_dir, "prompts", f"ch-{req.chapter:03d}.seedance.md"),
                    os.path.join(target_dir, "h3", f"h3-prompts-ch{req.chapter}.md"),
                ):
                    if os.path.isfile(path):
                        os.utime(path, None)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        res = get_h3_segments_response(target_dir, req.chapter)
        return {
            "ok": True,
            "chapter": req.chapter,
            "segment_id": req.segment_id,
            "track": track,
            "message": message,
            "segments": res.get("segments", []),
        }

    # legacy 兼容：无真源时保持旧行为（改写提示词文件）
    p_file = find_prompt_file(target_dir, req.chapter)
    if p_file and os.path.isfile(p_file):
        with open(p_file, "r", encoding="utf-8") as f:
            full_text = f.read()
    else:
        script_text = find_script_text(target_dir, req.chapter)
        all_assets = list_assets(target_dir)
        full_text = build_fallback_storyboard_text(
            script_text, req.chapter, all_assets,
            video_model_value=video_model.read_video_model(target_dir))

    if track == "seedance":
        raise HTTPException(status_code=409, detail="当前项目还没有中文分镜卡真源，请先重新分镜后再手改 Seedance 提示词")

    new_seg_text = req.prompt.strip() + "\n\n" if re.match(rf"^##?\s*段\s+{req.segment_id}", req.prompt.strip()) else req.prompt.strip()
    segment_titles = re.findall(r"(?m)^##?\s*段\s+(\d+)\s*[·:：]", full_text)
    last_segment_id = max((int(value) for value in segment_titles), default=req.segment_id)
    _require_prompt_duration(new_seg_text, req.segment_id,
                             req.segment_id == last_segment_id, target_dir)
    override_errors = prompt_override_issues(new_seg_text, f"第 {req.segment_id} 段手改稿")
    if override_errors:
        raise HTTPException(status_code=422, detail="；".join(override_errors))
    full_text = replace_segment_block(full_text, req.segment_id, new_seg_text)
    save_prompts_file(target_dir, req.chapter, full_text)
    res = get_h3_segments_response(target_dir, req.chapter)
    return {
        "ok": True,
        "chapter": req.chapter,
        "segment_id": req.segment_id,
        "track": track,
        "message": f"第 {req.chapter} 章第 {req.segment_id} 段提示词已保存更新",
        "segments": res.get("segments", []),
    }


@router.post("/api/storyboard/update-segment-card")
async def update_segment_card(req: UpdateSegmentCardRequest):
    """保存分镜卡字段修改（即梦式：编辑中文卡 → 更新真源 → 自动重编译该段提示词）。

    该段存在手改稿时默认 409 返回 needs_override_clear=true；force_clear_override=true
    才清掉 override 并重编译。
    """
    target_dir = get_active_project_dir(req.project or req.drama)
    data = load_storyboard(target_dir, req.chapter)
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
            "chapter": req.chapter,
            "segment_id": req.segment_id,
            "message": f"第 {req.segment_id} 段有手改稿；保存分镜卡将覆盖手改稿并重新编译，请确认",
        }
    if has_override:
        # 分镜卡改动生效即覆盖手改稿（前端确认后才走到这里）
        seg["prompt_override"] = None
        seg["seedance_override"] = None

    # 应用 patch（只更新提供的字段）
    for cn_field, en_field in (
        ("summary_cn", "summary_en"),
        ("soundscape_cn", "soundscape_en"),
        ("music_cn", "music_en"),
    ):
        value = getattr(req, cn_field)
        if value is not None:
            value = value.strip()
            if value != str(seg.get(cn_field) or "").strip():
                seg[cn_field] = value
                seg[en_field] = ""
    reg = asset_store.load_registry(target_dir)
    if req.frame_mode is not None:
        seg["frame_mode"] = req.frame_mode

    if req.subjects is not None:
        next_subjects: List[Dict[str, Any]] = []
        for s in req.subjects:
            for label_val in (s.look_id,):
                if label_val is not None and str(label_val).strip():
                    try:
                        asset_codes.normalize(str(label_val).strip())
                    except ValueError as exc:
                        raise HTTPException(
                            status_code=422,
                            detail=f"资产代码 {label_val} 格式不合法（应为 CHR-001 或 CHR-001-O1 等标准编码）",
                        ) from exc
            slot_payload = s.model_dump(exclude_none=True)
            next_subjects.append(slot_payload)
        if not next_subjects:
            raise HTTPException(status_code=422, detail="至少保留一个主体槽位")
        if next_subjects != seg.get("subjects"):
            seg["subjects"] = next_subjects
            for shot in seg.get("shots", []):
                if isinstance(shot, dict):
                    shot["action_en"] = ""
    if req.shots is not None:
        existing = {sh.get("no"): sh for sh in seg.get("shots", [])}
        new_shots: List[Dict[str, Any]] = []
        for sh_patch in req.shots:
            base = dict(existing.get(sh_patch.no) or {
                "no": sh_patch.no, "size": "中景", "move": "固定机位",
                "dur_sec": 4.0, "action_cn": "", "action_en": "",
                "dialogue": [], "cast_overrides": [],
            })
            visual_changed = False
            if sh_patch.size is not None:
                value = sh_patch.size.strip()
                if value != base.get("size"):
                    base["size"] = value
                    visual_changed = True
            if sh_patch.move is not None:
                value = sh_patch.move.strip()
                if value != base.get("move"):
                    base["move"] = value
                    visual_changed = True
            if sh_patch.dur_sec is not None:
                duration = float(sh_patch.dur_sec)
                if not SHOT_MIN - 1e-9 <= duration <= SHOT_MAX + 1e-9:
                    raise HTTPException(status_code=422, detail=(
                        "单镜时长须在 %g~%g 秒内" % (SHOT_MIN, SHOT_MAX)))
                if duration != float(base.get("dur_sec") or 0):
                    visual_changed = True
                base["dur_sec"] = duration
            if sh_patch.action_cn is not None:
                value = sh_patch.action_cn.strip()
                if value != str(base.get("action_cn") or "").strip():
                    visual_changed = True
                base["action_cn"] = value
            if sh_patch.cast_overrides is not None:
                next_overrides = [ov.model_dump(exclude_none=True) for ov in sh_patch.cast_overrides]
                for ov_dict in next_overrides:
                    if ov_dict.get("look_id"):
                        try:
                            asset_codes.normalize(str(ov_dict["look_id"]).strip())
                        except ValueError as exc:
                            raise HTTPException(
                                status_code=422,
                                detail=f"cast_overrides look_id {ov_dict['look_id']} 格式不合法",
                            ) from exc
                if next_overrides != base.get("cast_overrides"):
                    base["cast_overrides"] = next_overrides
            else:
                base.setdefault("cast_overrides", [])
            if visual_changed:
                base["action_en"] = ""
            if sh_patch.dialogue is not None:
                cleaned_dialogue = []
                for d in sh_patch.dialogue:
                    line = (d.get("line") or "").strip()
                    if not line:
                        continue
                    cleaned_dialogue.append({
                        "speaker": (d.get("speaker") or "").strip() or "主角",
                        "speaker_code": d.get("speaker_code"),
                        "mode": d.get("mode") if d.get("mode") in ("inner", "voiceover", "on_screen", "media") else "on_screen",
                        "media": (d.get("media") or "").strip(),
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
        rule = video_model.segment_rule(video_model.read_video_model(target_dir))
        if rule.target_seconds is not None:
            seg["duration_sec"] = int(round(total))
            last_segment_id = max((int(s.get("segment_id") or 0) for s in data.get("segments", [])
                                   if isinstance(s, dict)), default=req.segment_id)
            duration_errors = segment_duration_issues(
                seg, rule, is_final=(req.segment_id == last_segment_id))
            if duration_errors:
                raise HTTPException(status_code=422, detail="；".join(duration_errors))
        else:
            seg["duration_sec"] = int(min(rule.max_seconds, max(rule.min_seconds, round(total))))

    casting_warns: List[str] = []
    if reg.identities and (
        req.subjects is not None
        or any(sh.cast_overrides is not None for sh in (req.shots or []))
        or any(isinstance(sh, dict) and sh.get("cast_overrides") for sh in seg.get("shots", []))
    ):
        casting_findings = asset_validate.validate_storyboard_casting(
            reg, req.chapter, {"segments": [seg]}, strict_new=req.strict_new
        )
        casting_fails = [f for f in casting_findings if f.get("level") == "FAIL"]
        if casting_fails:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": casting_fails[0].get("code", "asset.casting.invalid"),
                    "message": "；".join(f.get("message", "") for f in casting_fails),
                    "findings": casting_fails,
                },
            )
        casting_warns = [
            f"WARN: {f.get('message', '')}"
            for f in casting_findings
            if f.get("level") != "FAIL"
        ]
        # merged source 自动改写为 merge target（保持 look_uid 原值不变）
        def _resolve_target_eid(eid: str) -> str:
            cur = eid
            seen = {cur}
            while cur in reg.identities and reg.identities[cur].merged_into:
                nxt = reg.identities[cur].merged_into
                if not nxt or nxt in seen:
                    break
                seen.add(nxt)
                cur = nxt
            return cur

        for subj in seg.get("subjects") or []:
            if not isinstance(subj, dict):
                continue
            eid = str(subj.get("entity_id") or "").strip()
            target_eid = _resolve_target_eid(eid)
            if target_eid != eid:
                subj["entity_id"] = target_eid
                uid = str(subj.get("look_uid") or "").strip()
                if uid and uid in reg.looks:
                    subj["look_id"] = reg.looks[uid].look_id
        for sh in seg.get("shots") or []:
            if not isinstance(sh, dict):
                continue
            for ov in sh.get("cast_overrides") or []:
                if not isinstance(ov, dict):
                    continue
                eid = str(ov.get("entity_id") or "").strip()
                target_eid = _resolve_target_eid(eid)
                if target_eid != eid:
                    ov["entity_id"] = target_eid
                    uid = str(ov.get("look_uid") or "").strip()
                    if uid and uid in reg.looks:
                        ov["look_id"] = reg.looks[uid].look_id

    seg["compile_issues"] = list(casting_warns)
    resolve_speaker_codes(data, target_dir)
    try:
        compile_issues, validate_issues, recompiled = _recompile_segment_to_files(
            target_dir, req.chapter, req.segment_id, data)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    combined_issues = list(casting_warns) + list(compile_issues) + [f"{lv}: {msg}" for lv, msg in validate_issues]
    seg["compile_issues"] = list(casting_warns) + list(compile_issues) + [f"{lv}: {msg}" for lv, msg in validate_issues[:4]]
    if casting_warns:
        save_storyboard(
            target_dir, req.chapter, data,
            stage="delivery" if recompiled else "authoring",
        )

    res = get_h3_segments_response(target_dir, req.chapter)
    return {
        "ok": True,
        "chapter": req.chapter,
        "segment_id": req.segment_id,
        "message": (f"第 {req.chapter} 章第 {req.segment_id} 段分镜卡已保存并重新编译" if recompiled else
                    f"第 {req.chapter} 章第 {req.segment_id} 段草稿已保存；补齐出片字段与参考图后可编译"),
        "recompiled": recompiled,
        "issues": combined_issues,
        "segments": res.get("segments", []),
    }


@router.post("/api/storyboard/regenerate-segment", deprecated=True)
async def regenerate_segment(req: RegenerateSegmentRequest):
    """【deprecated 旧同步路由】单段重新规划分镜（中文分镜卡）。

    C-SEG-MIGRATE@1：生成经 PydanticAI 通用通道（build_text_agent + run_agent_text），
    单段卡校验进 output_validator（校验失败自动回喂重试），校验通过后一次落盘编译。

    前端已改走 durable 任务总线（POST /api/storyboard/regenerate-segment/jobs +
    GET /api/tasks/{id}/events），可断线续传、可取消；本路由保留兼容旧调用方，
    无测试依赖其同步返回。请求内执行缺少台账与取消语义，新功能不要接入这里。
    """
    from server.core.structured_llm import LLMValidationError, build_text_agent, run_agent_text

    target_dir = get_active_project_dir(req.project or req.drama)
    all_assets = list_assets(target_dir)
    script_text = find_script_text(target_dir, req.chapter)

    seg_id = req.segment_id or 1
    assets_hint = "\n".join([f"- {a['code']}: {a.get('name', '')} ({a.get('role', '')})" for a in all_assets[:12]])

    sys_p = _segment_card_sys_prompt(seg_id, target_dir=target_dir,
                                     signals=_signals_for(target_dir, req.chapter))
    user_p = _segment_card_user_prompt(seg_id, script_text, assets_hint,
                                       _seg_card_reference_text(target_dir, req.chapter, seg_id),
                                       target_dir=target_dir)

    router_inst = ProviderRouter(project_dir=target_dir)
    cfg = router_inst.cfg
    target_model = cfg.models.text or cfg.model or "spark-x2.6"
    drama_key = os.path.basename(target_dir)

    def validate_fn(raw: str) -> Tuple[bool, List[str]]:
        # 单段卡校验（parse + 段提取 + shots 非空）进 validator，重试自动回喂；
        # 解析产物经闭包属性传递（C-AGENT-GEN@1 产物传递约定），成功路径免二次解析。
        validate_fn.parsed_seg = None
        ok, errors, parsed_seg = validate_segment_card(target_dir, req.chapter, seg_id, raw)
        if ok:
            validate_fn.parsed_seg = parsed_seg
            validate_fn.last_issues = list(errors)
        return ok, errors

    validate_fn.parsed_seg = None
    validate_fn.last_issues = []

    async with task_manager.track_context(
        job_type="storyboard_segment",
        title=f"第 {req.chapter} 章第 {seg_id} 段分镜重出",
        detail=f"剧目: {drama_key} | 模型: {target_model}",
        project=req.project or drama_key,
        ep=req.chapter,
        segment_id=seg_id,
        kind="llm",
        model=target_model,
        payload={
            "stage": "storyboard",
            "project": req.project or drama_key,
            "chapter": req.chapter,
            "segment_id": seg_id,
        },
    ) as task_ctx:
        _record_rule_usage(target_dir, req.chapter, "storyboard", "h3", sys_p,
                           _signals_for(target_dir, req.chapter), job_id=task_ctx.job_id)
        await task_ctx.report_progress(0.2, "大模型正在构思分镜镜头与运镜...")
        try:
            agent = build_text_agent(cfg, max_tokens=8000, validate_fn=validate_fn,
                                     trace_stage="segment_refine")
            new_seg_content = (await run_agent_text(agent, sys_p, user_p)).strip()
        except LLMValidationError as e:
            logger.error(f"大模型重出第 {seg_id} 段校验重试耗尽: {e}", exc_info=True)
            errs = getattr(e, "errors", None) or [str(e)]
            task_ctx.set_result({"ok": False, "segment_id": seg_id, "error": errs[-1]})
            return {
                "ok": False,
                "chapter": req.chapter,
                "segment_id": seg_id,
                "error": errs[-1],
            }
        except Exception as e:
            logger.error(f"大模型重出第 {seg_id} 段失败: {e}", exc_info=True)
            task_ctx.set_result({"ok": False, "segment_id": seg_id, "error": str(e)})
            return {
                "ok": False,
                "chapter": req.chapter,
                "segment_id": seg_id,
                "error": f"大模型生成失败: {str(e)}，请检查模型 API 配置或网络连接",
            }

        if not new_seg_content:
            task_ctx.set_result({"ok": False, "segment_id": seg_id, "error": "大模型返回内容为空"})
            return {
                "ok": False,
                "chapter": req.chapter,
                "segment_id": seg_id,
                "error": "大模型返回内容为空，未生成有效分镜提示词",
            }

        await task_ctx.report_progress(0.7, "正在解析中文分镜卡并重编译提示词...")
        new_seg = validate_fn.parsed_seg
        try:
            if new_seg is None:
                # 防御：validator 已放行但闭包产物缺失（正常不会发生），退回完整两段式入口
                data, all_issues, recompiled = _apply_regenerated_segment_card(
                    target_dir, req.chapter, seg_id, new_seg_content, model=target_model)
                if data is None:
                    return {
                        "ok": False,
                        "chapter": req.chapter,
                        "segment_id": seg_id,
                        "error": "；".join(all_issues[-2:]) or "输出未按中文分镜卡格式解析成功",
                    }
            else:
                data, persist_issues, recompiled = _persist_regenerated_segment(
                    target_dir, req.chapter, seg_id, new_seg, model=target_model)
                all_issues = list(validate_fn.last_issues) + persist_issues
        except ValueError as exc:
            task_ctx.set_result({"ok": False, "segment_id": seg_id, "error": str(exc)})
            return {"ok": False, "chapter": req.chapter, "segment_id": seg_id,
                    "error": f"分镜未通过业务门禁，旧产物未覆盖：{exc}"}

        res = get_h3_segments_response(target_dir, req.chapter)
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
            "chapter": req.chapter,
            "segment_id": seg_id,
            "segment": target_seg,
            "prompt": target_seg.get("full_prompt", "") if target_seg else new_seg_content,
            "message": (f"第 {req.chapter} 章第 {seg_id} 段已由大模型成功重新生成并编译" if recompiled else
                        f"第 {req.chapter} 章第 {seg_id} 段草稿已生成；补齐出片字段与参考图后可编译"),
            "recompiled": recompiled,
            "issues": all_issues,
            "segments": segs,
        }


@router.post("/api/drama/storyboard/jobs", response_model=JobSubmitResponse)
async def submit_storyboard_jobs(req: Dict[str, Any]):
    """投递整章分镜任务；API 侧先跑剧本就绪门，避免把注定失败的任务塞进队列。"""
    drama_name = req.get("dramaPath") or req.get("project") or req.get("drama")
    target_dir = get_active_project_dir(drama_name)
    chapter = int(req.get("chapter") or 1)
    _require_script_ready(target_dir, chapter)
    request_id = req.get("client_request_id") or req.get("request_id")
    return submit_job(
        job_type="storyboard_stream",
        handler="storyboard_stream",
        project=drama_name,
        ep=chapter,
        client_request_id=request_id,
        dedupe_key=f"storyboard:{project_key(drama_name)}:{chapter}",
        kind="llm",
        max_attempts=1,
        message=f"第 {chapter} 章分镜生成任务已入队",
        payload={"chapter": chapter, "script_content": req.get("script_content") or ""},
    )


@router.post("/api/storyboard/regenerate-segment/jobs", response_model=JobSubmitResponse)
async def submit_regenerate_segment_jobs(req: RegenerateSegmentRequest):
    """投递单段重出任务（付费模型调用，max_attempts=1）。"""
    drama_name = req.project or req.drama
    seg_id = int(req.segment_id or 1)
    return submit_job(
        job_type="storyboard_segment",
        handler="storyboard_segment",
        project=drama_name,
        ep=int(req.chapter),
        segment_id=seg_id,
        client_request_id=req.client_request_id,
        dedupe_key=f"storyboard_seg:{project_key(drama_name)}:{int(req.chapter)}:{seg_id}",
        kind="llm",
        max_attempts=1,
        message=f"第 {int(req.chapter)} 章第 {seg_id} 段重出任务已入队",
        payload={"chapter": int(req.chapter), "segment_id": seg_id},
    )






@router.get("/api/storyboard/view")
async def get_storyboard_view(
    chapter: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    """分镜 tab 的统一只读视图（对齐前端 StoryboardView 契约，字段按真源实态填诚实值）。

    artifacts.storyboard 指向新真源 storyboard/ch-NNN.json（旧 model/ep-NNN.json 判断位已退役）。
    """
    target_dir = get_active_project_dir(project or drama)
    state = _chapter_source_state(target_dir, chapter)
    p_res = get_h3_segments_response(target_dir, chapter)
    segs = p_res.get("segments", [])
    prompts_status = state["prompts_status"]
    has_material = bool(state["has_source"] or state["script_path"] or state["prompts_exists"])
    can_compile = has_material and prompts_status != "ok"

    # 产物自描述溯源 + 剧本漂移：真源 JSON 里盖过 generated_at / model（save_storyboard 落盘时写）；
    # 「是不是最新的」的真答案是相对源内容的——剧本比真源新即漂移（epoch 比较，1s 容差防同写竞态）。
    source_data = load_storyboard(target_dir, chapter) or {}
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

    return {
        "ok": True,
        "chapter": chapter,
        "script": {
            "path": state["script_path"],
            "mtime": state["script_mtime"],
        },
        "display": {"shots": []},
        "artifacts": {
            "storyboard": {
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
                "note": state["prompts_note"],
                "mtime": state["prompts_mtime"],
            },
        },
        "prompts_status": prompts_status,
        "prompts_note": state["prompts_note"],
        "stale": stale,
        "stale_reason": "剧本比当前分镜卡新，分镜可能基于旧稿" if stale else "",
        "readiness": readiness,
        "can_compile": can_compile,
        "can_compile_free": can_compile,
        "can_view_prompts": bool(state["prompts_exists"]),
        "allowed_actions": ["compile_prompts"] if can_compile else [],
        "blockers": [],
        "delivery_ready": prompts_status == "ok" and not state["delivery_errors"],
        "delivery_blockers": state["delivery_errors"],
        "warnings": [],
        "missing_fields": [],
        "message": f"真源 {'存在' if state['has_source'] else '缺失'}；编译产物 {prompts_status}",
        # 既有消费字段保留
        "segments": segs,
        "status": "ready" if p_res.get("count", 0) > 0 else "uncompiled",
    }
