# -*- coding: utf-8 -*-
"""Storyboard runners (chapter batches + single segment regeneration)."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

from server.job_runners.base import JobContext, register_handler

logger = logging.getLogger("studio.runner.storyboard")


def _fail_guard(ctx: JobContext, chapter: int, detail: Dict[str, Any]) -> Dict[str, Any]:
    return ctx.fail(
        str(detail.get("message") or "剧本未就绪"),
        stage="storyboard",
        chapter=chapter,
        code=detail.get("code"),
        issues=detail.get("issues") or [],
    )


@register_handler("storyboard_stream")
async def run_storyboard_stream(ctx: JobContext) -> Dict[str, Any]:
    from server.core.provider_router import ProviderRouter
    from server.core.script_state import require_ready
    from server.core.structured_llm import run_storyboard_batches
    from server.state import get_active_project_dir
    from studio_core import asset_timeline, llm_trace, video_model
    from studio_core.asset_manager import list_assets
    from studio_core.compilers import get_h3_segments_response
    from studio_core.storyboard_compiler import (
        seg_duration_range_for,
        split_script_into_batches,
    )

    from server.services.storyboard_service import (
        build_fallback_storyboard_json,
        card_output_usable as _card_output_usable,
        chapter_card_system_prompt as _chapter_card_sys_prompt,
        find_script_text,
        make_batch_validator,
        persist_chapter as _persist_storyboard_chapter,
        record_rule_usage as _record_rule_usage,
        signals_for as _signals_for,
    )

    payload = ctx.payload
    target_dir = get_active_project_dir(
        payload.get("project") or payload.get("drama") or payload.get("dramaPath")
    )
    chapter = int(payload.get("chapter") or 1)
    req_id = str(payload.get("request_id") or f"req-{int(time.time() * 1000)}")

    guard = require_ready(target_dir, chapter)
    if not guard.get("ok"):
        record = guard.get("record") or {}
        blockers = [i for i in record.get("issues", [])
                    if i.get("level") == "FAIL" and i.get("severity") == "blocker"]
        return _fail_guard(ctx, chapter, {
            "code": "script.not_ready",
            "message": f"第 {chapter} 章剧本还有 {len(blockers)} 条 blocker，先修复再进分镜",
            "issues": blockers,
        })

    script_content = payload.get("script_content") or payload.get("script") or ""
    if not script_content:
        script_content = find_script_text(target_dir, chapter)
    if not str(script_content or "").strip():
        return ctx.fail(
            f"第 {chapter} 章剧本文件不存在或为空，请先完成剧本生成",
            stage="storyboard",
            chapter=chapter,
            code="script.missing",
        )

    all_assets = list_assets(target_dir)
    # 全量资产结构化卡片（本章出场优先）：角色带持久 traits/marks/音色，取消 [:15] 强截断
    assets_desc = asset_timeline.format_storyboard_assets_context(target_dir, chapter)
    if not assets_desc:
        assets_desc = "- （暂无已建档资产，按剧本出场人物直接分镜）"

    t0 = time.time()
    ctx.emit("request_started", {"status": "started", "request_id": req_id, "chapter": chapter})
    ctx.progress(
        0.1,
        f"短剧视听总监正在规划第 {chapter} 章分段镜头与提示词...",
        stage="storyboard",
        chapter=chapter,
    )

    batches = split_script_into_batches(script_content)
    total_batches = len(batches)
    sys_p = _chapter_card_sys_prompt(target_dir=target_dir, signals=_signals_for(target_dir, chapter))
    try:
        from server.core.prompt_registry import prompt_registry
        _, base_prompt = prompt_registry.render_prompt(
            "storyboard_card_director",
            {"chapter": chapter, "script_content": "", "assets_desc": assets_desc},
            project_dir=target_dir,
        )
    except Exception:
        base_prompt = (
            f"【第 {chapter} 章短剧剧本】\n\n"
            f"【可用资产清单】\n{assets_desc}\n\n"
            f"请开始为第 {chapter} 章输出完整的短剧分段分镜表："
        )

    router_inst = ProviderRouter(project_dir=target_dir)
    cfg = router_inst.cfg
    target_model = cfg.models.text or cfg.model or "spark-x2.6"

    _record_rule_usage(target_dir, chapter, "storyboard", "h3", sys_p,
                       _signals_for(target_dir, chapter), job_id=ctx.job_id)

    validate_fn = make_batch_validator(target_dir, chapter, target_dir)
    seg_lo, seg_hi = seg_duration_range_for(target_dir)
    project_video_model = video_model.read_video_model(target_dir)

    def fallback_fn(batch_text: str) -> Dict[str, Any]:
        return build_fallback_storyboard_json(
            batch_text, chapter, all_assets, seg_lo, seg_hi,
            seg_id_offset=validate_fn.batch_produced["count"],
            is_final=bool(getattr(validate_fn, "batch_is_final", False)),
            video_model_value=project_video_model,
            project_dir=target_dir)

    data: Optional[Dict[str, Any]] = None
    flow_issues: List[str] = []
    text_len = 0

    try:
        async for kind, item in run_storyboard_batches(
            batches, sys_p, base_prompt, validate_fn,
            project_dir=target_dir, fallback_fn=fallback_fn,
        ):
            if ctx.cancelled:
                raise _Cancelled()
            if kind == "text":
                text_len += len(item)
                ctx.emit_delta("text", item)
                ctx.heartbeat(f"模型输出中 · 已输出 {text_len} 字")
            elif kind == "thinking":
                ctx.emit_delta("thinking", item)
                ctx.heartbeat("深度思考中...")
            elif kind == "notice":
                ctx.emit_delta("text", f"\n[提示: {item}]\n")
                ctx.heartbeat(item, force=True)
            elif kind == "batch":
                b_idx = int((item or {}).get("index") or 0)
                b_total = int((item or {}).get("total") or total_batches)
                b_msg = str((item or {}).get("message") or f"第 {b_idx}/{b_total} 批分镜生成中")
                if 1 <= b_idx <= len(batches):
                    validate_fn.batch_script = batches[b_idx - 1]
                ctx.emit("batch", {"index": b_idx, "total": b_total, "message": b_msg})
                ctx.progress(
                    min(0.85, 0.1 + 0.75 * (b_idx - 1) / max(b_total, 1)),
                    b_msg,
                    stage="storyboard",
                    chapter=chapter,
                )
            elif kind == "result":
                data = (item or {}).get("data")
                flow_issues = list((item or {}).get("issues") or [])
    except _Cancelled:
        return {"ok": False, "cancelled": True}
    except Exception as exc:
        logger.error("分镜批通道异常: %s", exc, exc_info=True)
        ctx.emit_delta("text", f"\n[提示: 生成通道异常: {exc}，将启用基于剧本与资产的兜底拆解]\n")
        flow_issues.append(f"ERROR: 网关通道异常: {exc}")
        if llm_trace is not None:
            llm_trace.record_preflight_error(
                "storyboard_stream", target_model,
                f"分镜大模型通道异常 ({exc})，已启用兜底拆解",
                job_id=ctx.job_id,
            )

    if not _card_output_usable(data):
        data = build_fallback_storyboard_json(
            script_content, chapter, all_assets, seg_lo, seg_hi,
            video_model_value=project_video_model,
            project_dir=target_dir)
        flow_issues.append("WARN: 批次产出均未按中文分镜卡格式解析成功，已按剧本镜头行兜底拆解")
        ctx.emit_delta("text", "\n[提示: 批次输出未达标，已按剧本镜头行兜底拆解，可逐段「重出」精修]\n")

    ctx.progress(0.85, "正在编译分镜卡与双语提示词...", stage="storyboard", chapter=chapter)
    try:
        compile_issues, validate_issues, recompiled = _persist_storyboard_chapter(
            target_dir, chapter, data, model=target_model)
    except ValueError as exc:
        message = f"分镜未通过业务门禁，旧真源与旧提示词均未覆盖：{exc}"
        logger.error("第 %d 章分镜写前门禁失败: %s", chapter, exc)
        return ctx.fail(message, stage="storyboard", chapter=chapter)

    all_issues = flow_issues + compile_issues + [f"{lv}: {msg}" for lv, msg in validate_issues]
    if all_issues:
        logger.warning("第 %d 章分镜编译提示: %s", chapter, " | ".join(all_issues[:8]))

    segs = (get_h3_segments_response(target_dir, chapter).get("segments") or [])

    ctx.progress(
        1.0,
        (f"第 {chapter} 章分镜编译完毕，共 {len(segs)} 段" if recompiled else
         f"第 {chapter} 章分镜草稿已保存，共 {len(segs)} 段；补齐出片字段与参考图后可编译"),
        stage="storyboard",
        chapter=chapter,
    )
    task_result: Dict[str, Any] = {
        "chapter": chapter, "segments": len(segs), "issues": len(all_issues),
        "recompiled": recompiled,
    }
    degraded = (not _card_output_usable(data)) or any("网关通道异常" in iss for iss in all_issues)
    if degraded:
        task_result["degraded"] = True
        task_result["degraded_reason"] = "大模型分镜生成通道异常，已由本地规则与资产兜底拆解"

    elapsed = time.time() - t0
    ctx.emit("request_finished", {"ok": True, "elapsed_ms": int(elapsed * 1000)})
    done_payload = {
        "ok": True,
        "stage": "storyboard",
        "chapter": chapter,
        "segments": segs,
        "recompiled": recompiled,
        "summary": (
            f"第 {chapter} 章中文分镜卡编译完毕，共 {len(segs)} 段" if recompiled else
            f"第 {chapter} 章中文分镜草稿已保存，共 {len(segs)} 段"
        ),
        "issues": all_issues,
    }
    return ctx.finish(done_payload, result=task_result)


@register_handler("storyboard_segment")
async def run_storyboard_segment(ctx: JobContext) -> Dict[str, Any]:
    from server.core.provider_router import ProviderRouter
    from server.core.structured_llm import LLMValidationError, build_text_agent, run_agent_stream
    from server.state import get_active_project_dir
    from studio_core import asset_timeline
    from studio_core.asset_manager import list_assets
    from studio_core.compilers import get_h3_segments_response

    from server.services.storyboard_service import (
        apply_regenerated_segment_card as _apply_regenerated_segment_card,
        find_script_text,
        persist_regenerated_segment as _persist_regenerated_segment,
        record_rule_usage as _record_rule_usage,
        seg_card_reference_text as _seg_card_reference_text,
        segment_card_system_prompt as _segment_card_sys_prompt,
        segment_card_user_prompt as _segment_card_user_prompt,
        signals_for as _signals_for,
        validate_segment_card,
    )

    payload = ctx.payload
    target_dir = get_active_project_dir(
        payload.get("project") or payload.get("drama") or payload.get("dramaPath")
    )
    chapter = int(payload.get("chapter") or 1)
    seg_id = int(payload.get("segment_id") or 1)
    req_id = str(payload.get("request_id") or f"regen-seg-{int(time.time() * 1000)}")

    all_assets = list_assets(target_dir)
    script_text = find_script_text(target_dir, chapter)
    # 本段资产上下文：全量卡片（本章出场优先），取消 [:12] 强截断
    assets_hint = asset_timeline.format_storyboard_assets_context(target_dir, chapter, seg_id)

    sys_p = _segment_card_sys_prompt(seg_id, target_dir=target_dir,
                                     signals=_signals_for(target_dir, chapter))
    user_p = _segment_card_user_prompt(
        seg_id, script_text, assets_hint,
        _seg_card_reference_text(target_dir, chapter, seg_id),
        target_dir=target_dir)

    def validate_fn(raw: str) -> Any:
        validate_fn.parsed_seg = None
        ok, errors, parsed_seg = validate_segment_card(target_dir, chapter, seg_id, raw)
        if ok:
            validate_fn.parsed_seg = parsed_seg
            validate_fn.last_issues = list(errors)
        return ok, errors

    validate_fn.parsed_seg = None
    validate_fn.last_issues = []

    ctx.emit("request_started", {
        "status": "started", "request_id": req_id,
        "chapter": chapter, "segment_id": seg_id,
    })
    ctx.progress(
        0.1,
        f"正在为第 {seg_id} 段重新构思视听分镜...",
        stage="storyboard",
        chapter=chapter,
        segment_id=seg_id,
    )

    router_inst = ProviderRouter(project_dir=target_dir)
    cfg = router_inst.cfg
    target_model = cfg.models.text or cfg.model or "spark-x2.6"
    t0 = time.time()
    full_thinking = ""
    full_output = ""

    _record_rule_usage(target_dir, chapter, "storyboard", "h3", sys_p,
                       _signals_for(target_dir, chapter), job_id=ctx.job_id)

    try:
        agent = build_text_agent(cfg, validate_fn=validate_fn,
                                 trace_stage="segment_refine")
        async for kind, chunk in run_agent_stream(agent, sys_p, user_p):
            if ctx.cancelled:
                raise _Cancelled()
            if kind == "thinking":
                full_thinking += chunk
                ctx.emit_delta("thinking", chunk)
                ctx.heartbeat("深度思考中...")
            elif kind == "notice":
                ctx.emit_delta("text", f"\n[提示: {chunk}]\n")
                ctx.heartbeat(chunk, force=True)
            else:
                full_output += chunk
                ctx.emit_delta("text", chunk)
                ctx.heartbeat(f"重出第 {seg_id} 段 · 已输出 {len(full_output)} 字")
    except _Cancelled:
        return {"ok": False, "cancelled": True}
    except LLMValidationError as exc:
        logger.error("大模型重出第 %d 段校验重试耗尽: %s", seg_id, exc, exc_info=True)
        errs = getattr(exc, "errors", None) or [str(exc)]
        return ctx.fail(errs[-1], segment_id=seg_id, chapter=chapter)
    except Exception as exc:
        logger.error("大模型重出第 %d 段流式失败: %s", seg_id, exc, exc_info=True)
        return ctx.fail(str(exc), segment_id=seg_id, chapter=chapter)

    new_seg_content = full_output.strip()
    if not new_seg_content:
        return ctx.fail("大模型返回分镜正文为空", segment_id=seg_id, chapter=chapter)

    ctx.progress(0.7, "正在解析中文分镜卡并重编译提示词...",
                 stage="storyboard", chapter=chapter, segment_id=seg_id)
    new_seg = validate_fn.parsed_seg
    try:
        if new_seg is None:
            data, all_issues, recompiled = _apply_regenerated_segment_card(
                target_dir, chapter, seg_id, new_seg_content, model=target_model)
            if data is None:
                return ctx.fail(
                    "；".join(all_issues[-2:]) or "输出未按中文分镜卡格式解析成功",
                    segment_id=seg_id, chapter=chapter,
                )
        else:
            data, persist_issues, recompiled = _persist_regenerated_segment(
                target_dir, chapter, seg_id, new_seg, model=target_model)
            all_issues = list(validate_fn.last_issues) + persist_issues
    except ValueError as exc:
        return ctx.fail(
            f"分镜未通过业务门禁，旧产物未覆盖：{exc}",
            segment_id=seg_id, chapter=chapter,
        )

    res = get_h3_segments_response(target_dir, chapter)
    segs = res.get("segments") or []
    target_seg = next((s for s in segs if s["segment_id"] == seg_id), None)
    elapsed = time.time() - t0

    result = {
        "segment_id": seg_id,
        "chars": len(new_seg_content),
        "thinking_chars": len(full_thinking),
        "shots": len(target_seg.get("shots", [])) if target_seg else 0,
        "issues": len(all_issues),
    }
    ctx.progress(1.0, f"第 {seg_id} 段分镜重出完成",
                 stage="storyboard", chapter=chapter, segment_id=seg_id)
    done_payload = {
        "ok": True,
        "chapter": chapter,
        "segment_id": seg_id,
        "segment": target_seg,
        "prompt": target_seg.get("full_prompt", "") if target_seg else new_seg_content,
        "thinking": full_thinking,
        "elapsed_ms": int(elapsed * 1000),
        "message": (
            f"第 {chapter} 章第 {seg_id} 段已重新生成并编译" if recompiled else
            f"第 {chapter} 章第 {seg_id} 段草稿已生成；补齐出片字段与参考图后可编译"
        ),
        "recompiled": recompiled,
        "issues": all_issues,
        "segments": segs,
    }
    return ctx.finish(done_payload, result=result)


class _Cancelled(Exception):
    """Internal signal: the job's cancel flag flipped mid-stream."""
