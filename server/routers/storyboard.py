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

from studio_core import asset_codes, asset_store, asset_validate, source_manifest, video_model
from studio_core.contracts import ShotCastOverride, SubjectSlotModel
from studio_core.asset_manager import list_assets, package_segment_reference_images
from studio_core.compilers import (
    find_prompt_file,
    get_h3_segments_response,
    parse_prompt_text_to_segments,
    segments_from_storyboard_json,
)
from server.core.job_submit import project_key, submit_job
from server.core.provider_router import ProviderRouter
from server.schemas import JobSubmitResponse
from studio_core.storyboard_compiler import (
    load_storyboard,
    prompt_override_issues,
    replace_segment_block,
    resolve_speaker_codes,
    segment_duration_issues,
    storyboard_business_issues,
    storyboard_duration_issues,
    storyboard_path,
    storyboard_source_issues,
)

# 档位真源（studio_core）：单段编辑的镜头时长边界。
from studio_core.shot_planner import SHOT_MAX, SHOT_MIN

from server.core.script_state import require_ready as require_script_ready
from server.core.task_manager import task_manager
from server.state import get_active_project_dir
from server.services import storyboard_service

# HTTP adapters share the same use cases as durable job runners.
find_script_text = storyboard_service.find_script_text
_publish_storyboard_artifacts = storyboard_service.publish_artifacts
_compile_storyboard_candidate = storyboard_service.compile_candidate
save_prompts_file = storyboard_service.save_prompts
save_seedance_file = storyboard_service.save_seedance
build_fallback_storyboard_text = storyboard_service.build_fallback_storyboard_text
_persist_storyboard_chapter = storyboard_service.persist_chapter
_recompile_segment_to_files = storyboard_service.recompile_segment
build_fallback_storyboard_json = storyboard_service.build_fallback_storyboard_json
_signals_for = storyboard_service.signals_for
_record_rule_usage = storyboard_service.record_rule_usage
_chapter_card_sys_prompt = storyboard_service.chapter_card_system_prompt
_segment_card_sys_prompt = storyboard_service.segment_card_system_prompt
_seg_card_reference_text = storyboard_service.seg_card_reference_text
_segment_card_user_prompt = storyboard_service.segment_card_user_prompt
_card_output_usable = storyboard_service.card_output_usable
make_batch_validator = storyboard_service.make_batch_validator
validate_segment_card = storyboard_service.validate_segment_card
_persist_regenerated_segment = storyboard_service.persist_regenerated_segment
_apply_regenerated_segment_card = storyboard_service.apply_regenerated_segment_card
_ensure_compile_chapter = storyboard_service.ensure_compile_chapter

logger = logging.getLogger("storyboard")

router = contract_router(tags=["Storyboard"])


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


_CHANGED_NOTE_PATTERNS: Tuple[Tuple[str, str], ...] = (
    ("storyboard/ch-", "分镜卡已更新"),
    ("scripts/ch-", "剧本正稿已更新"),
    ("03-画风锁.md", "画风锁已变更"),
    ("project_meta", "出片模型/画幅等参数已变更"),
    ("asset_deps", "资产外观锁/参考图已变更"),
    ("prompts/ch-", "编译产物被外部改动"),
)


def _changed_note(changed: List[str]) -> str:
    """manifest 变化键 → 人话徽标文案；未识别键原样展示，同类去重保序。"""
    notes: List[str] = []
    for key in changed or []:
        for pat, text in _CHANGED_NOTE_PATTERNS:
            if pat in key:
                if text not in notes:
                    notes.append(text)
                break
        else:
            if key not in notes:
                notes.append(key)
    return "；".join(notes)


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
    # 判鲜统一走 source_manifest v2（内容哈希 + asset_deps），mtime 字段仅作展示元数据；
    # manifest 无记录的存量项目（legacy）维持现状：canonical 产物在时不算过时，不强迫重编。
    manifest_changed: List[str] = []
    prompts_outdated = False
    if has_source and prompts_exists:
        manifest_status, manifest_changed = source_manifest.status(target_dir, chapter)
        prompts_outdated = manifest_status == "stale"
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
    if source_errors:
        prompts_note = "分镜真源未通过业务门禁：" + "；".join(source_errors)
    elif prompts_outdated:
        prompts_note = _changed_note(manifest_changed) or "分镜真源已更新，出片提示词待重新编译"
    else:
        prompts_note = "编译产物可解析" if prompts_status == "ok" else "编译产物缺失或不可解析"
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
    storyboard_service.save_source(target_dir, req.chapter, data, stage="authoring")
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




















_SCRIPT_SHOT_RE = re.compile(r"【镜\s*(\d+)\s*】(.*)$")
_SCRIPT_ACTION_RE = re.compile(r"【动作】([^\n]*)")
_SCRIPT_LINE_RE = re.compile(r"(?:（(画外音|心声)）)?([\u4e00-\u9fa5A-Za-z0-9_·]{1,12})[:：]([^\n]+)")









# 兼容别名：指令真源已上移 core（prompt_registry 动态引用），支持按剧目读取覆盖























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
            # 手改稿保存即提交源清单（commit_manifest）：提示词视图以 override 优先，
            # 无需 mtime 字节重写来伪装产物新鲜，manifest 判鲜口径下该章直接回到 fresh。
            storyboard_service.save_source(
                target_dir, req.chapter, data, stage="authoring", commit_manifest=True
            )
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
        storyboard_service.save_source(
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
            agent = build_text_agent(cfg, validate_fn=validate_fn,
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
