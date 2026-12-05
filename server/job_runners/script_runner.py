# -*- coding: utf-8 -*-
"""Script generation / refinement runner.

Migrated 1:1 from ``server/routers/script.py`` streaming endpoints.  The
business rules (backup-before-write, draft render validator, body floor gate,
total-time budget, refine log) are unchanged; only the transport changed from
"yield into the HTTP response" to "emit into the durable job ledger".
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, List

from server.job_runners.base import JobContext, register_handler

logger = logging.getLogger("studio.runner.script")


_RATIO_BASE_SPEC: Dict[str, tuple[str, str]] = {
    "16:9": ("16:9 (横屏)", "1920x1080 @ 24fps"),
    "9:16": ("9:16 (竖屏)", "1080x1920 @ 24fps"),
    "1:1": ("1:1 (方形)", "1080x1080 @ 24fps"),
    "4:3": ("4:3 (横屏)", "1440x1080 @ 24fps"),
    "3:4": ("3:4 (竖屏)", "1080x1440 @ 24fps"),
}


def _target_dir(payload: Dict[str, Any]) -> str:
    from server.state import get_active_project_dir

    return get_active_project_dir(payload.get("project") or payload.get("drama"))


def _load_source_slice(target_dir: str, ep: int) -> str:
    ch_file = os.path.join(target_dir, "chapters", f"ch-{ep:03d}.txt")
    if os.path.isfile(ch_file):
        with open(ch_file, "r", encoding="utf-8") as f:
            return f.read()
    full_source = os.path.join(target_dir, "00-原著全文.txt")
    if os.path.isfile(full_source):
        with open(full_source, "r", encoding="utf-8") as f:
            return f.read()[:3500]
    return ""


async def _generate(ctx: JobContext, *, refine: bool) -> Dict[str, Any]:
    from server.core.prompt_registry import prompt_registry
    from server.core.provider_router import ProviderRouter
    from server.core import studio_rules
    from server.services.script_service import (
        SCRIPT_STREAM_TOTAL_TIMEOUT,
        backup_script_before_write,
        chapter_target_seconds,
        find_script_path,
        record_chapter_ledger,
        script_output_mode,
        story_prompt_context,
    )
    from studio_core import asset_list, llm_trace, storyboard_compiler
    from studio_core.style_lock import EMPTY_LOCK_TEXT, LOCK_FILE
    from studio_core import chapter_budget, draft_to_text, script_draft_schema

    payload = ctx.payload
    target_dir = _target_dir(payload)
    ep = int(payload.get("ep") or 1)
    req_id = str(payload.get("request_id") or f"req-{int(time.time() * 1000)}")
    notes = payload.get("notes") or "请润色对白，强化视听节奏与戏剧张力。"
    source_part = _load_source_slice(target_dir, ep)

    # --- prompt preparation ------------------------------------------------
    if refine:
        existing_script_path = find_script_path(target_dir, ep)
        old_script = ""
        if existing_script_path and os.path.isfile(existing_script_path):
            with open(existing_script_path, "r", encoding="utf-8") as f:
                old_script = f.read()

        _refine_signals: List[str] = []
        try:
            from server.core import signals as _signals
            _refine_signals = _signals.active(_signals.detect_text(old_script))
        except Exception:
            _refine_signals = []
        _prompt_ex = prompt_registry.render_prompt_ex(
            "script_refine",
            {
                "old_script": old_script,
                "notes": notes,
                "source_text": source_part,
                "story_context": story_prompt_context(target_dir, ep),
            },
            project_dir=target_dir,
            target="script_draft",
            signals=_refine_signals,
        )
        system_prompt, user_prompt = _prompt_ex["system"], _prompt_ex["user"]
        output_mode = "text"
    else:
        os.makedirs(os.path.join(target_dir, "scripts"), exist_ok=True)
        base_file = os.path.join(target_dir, "01-影像基底.md")
        if not os.path.isfile(base_file):
            fmt = storyboard_compiler.resolve_project_format(target_dir)
            ratio = str(fmt.get("ratio") or "16:9")
            ratio_label, spec_label = _RATIO_BASE_SPEC.get(
                ratio, (f"{ratio} (横屏)", "1920x1080 @ 24fps")
            )
            with open(base_file, "w", encoding="utf-8") as f:
                f.write(
                    f"# 影像基底\n\n- 画幅比例: {ratio_label}\n- 影调基调: 冷峻克制，高对比度，电影级质感\n"
                    f"- 交付规格: {spec_label}\n"
                )

        # 画风锁骨架：只兜「待填」空壳（锁的成立只能走 /api/style/set 唯一落笔入口）
        style_file = os.path.join(target_dir, LOCK_FILE)
        if not os.path.isfile(style_file):
            with open(style_file, "w", encoding="utf-8", newline="\n") as f:
                f.write(EMPTY_LOCK_TEXT)

        target_seconds = chapter_target_seconds(target_dir, ep, len(source_part))
        _prompt_ex = prompt_registry.render_prompt_ex(
            "script_draft",
            {
                "ep": ep,
                "source_text": source_part,
                "target_seconds": int(target_seconds),
                "story_context": story_prompt_context(target_dir, ep),
            },
            project_dir=target_dir,
            target="script_draft",
            signals=[],
        )
        system_prompt, user_prompt = _prompt_ex["system"], _prompt_ex["user"]
        output_mode = script_output_mode(ProviderRouter(project_dir=target_dir).cfg)
        _refine_signals = []

    router_inst = ProviderRouter(project_dir=target_dir)
    cfg = router_inst.cfg
    target_model = cfg.models.script or cfg.models.text or cfg.model or "spark-x2.6"

    ctx.emit(
        "request_started",
        {"status": "started", "request_id": req_id, "mode": output_mode, "ep": ep},
    )
    ctx.progress(
        0.2,
        (
            f"大模型正在根据修改意见精修第 {ep} 章剧本..."
            if refine
            else f"大模型正在创作第 {ep} 章对白与冲突情节..."
        ),
        stage="script_draft",
    )

    t0 = time.time()
    full_content: List[str] = []
    error_message = ""

    try:
        studio_rules.record_prompt(
            target_dir, ep, "script", "script", "script_draft", system_prompt,
            signals=_refine_signals, job_id=ctx.job_id,
        )
    except Exception as exc:
        logger.warning("rule_usage 记录失败（不阻断剧本链路）: %s", exc)

    from server.core.structured_llm import build_text_agent, run_agent_stream

    if refine:
        validator = draft_to_text.DraftRenderValidator(ep=ep)
        agent = build_text_agent(
            cfg, max_tokens=cfg.script_max_tokens, validate_fn=validator,
            trace_stage="script_refine_stream",
            reasoning_effort=cfg.script_reasoning_effort or None,
            model_name=cfg.models.script or None,
        )
    else:
        # The floor must use the same source slice as the prompt; re-read the
        # chapter file (unchanged during the run) so the gate matches the prompt.
        source_part = _load_source_slice(target_dir, ep)
        target_seconds = chapter_target_seconds(target_dir, ep, len(source_part))
        min_chars = chapter_budget.script_body_floor(target_seconds, len(source_part))
        validator = draft_to_text.DraftRenderValidator(
            ep=ep, min_chars=min_chars, target_seconds=target_seconds)
        agent = build_text_agent(
            cfg, max_tokens=cfg.script_max_tokens, validate_fn=validator,
            trace_stage="script_draft_stream",
            reasoning_effort=cfg.script_reasoning_effort or None,
            model_name=cfg.models.script or None,
            output_schema=script_draft_schema.ScriptDraftSchema if output_mode == "tool" else None,
        )

    try:
        async for kind, chunk in run_agent_stream(agent, system_prompt, user_prompt):
            if ctx.cancelled:
                # Cooperative stop: stop consuming the upstream stream instead of
                # waiting for the asyncio.Task.cancel() from the watchdog.
                raise _Cancelled()
            if time.time() - t0 > SCRIPT_STREAM_TOTAL_TIMEOUT:
                error_message = (
                    f"第 {ep} 章剧本{'精修' if refine else '生成'}总时长超过 "
                    f"{int(SCRIPT_STREAM_TOTAL_TIMEOUT)} 秒仍未完成（模型思考输出过长），"
                    "建议：把设置里的思考档位调低，或改用思考更省的模型后重试"
                )
                break
            if kind == "text":
                full_content.append(chunk)
                # 正文增量只走 emit_delta（150ms/120 字符合并落库）：逐 chunk 再
                # emit 一帧 log 会击穿合并窗口，把 1 chunk 放大成 2 次 WAL 写。
                # 前端 reduceScriptEvent 同时消费 text 与 log 两种事件名。
                ctx.emit_delta("text", chunk, stage="script_draft")
                ctx.heartbeat(f"撰写中 · 已输出 {len(full_content)} 字")
            elif kind == "thinking":
                ctx.emit_delta("thinking", chunk, stage="script_draft")
                ctx.heartbeat("深度思考中...")
            elif kind == "notice":
                # 低频状态提示（如溢出重发 notice）保留 log 通道：不参与正文合并
                ctx.emit(
                    "log",
                    {"stage": "script_draft", "kind": "llm_output", "text": f"[提示: {chunk}]"},
                )
                ctx.heartbeat(chunk, force=True)
    except _Cancelled:
        raise
    except Exception as exc:
        logger.exception("第 %d 章剧本流式%s失败（网关通道异常）", ep, "精修" if refine else "生成")
        error_message = (str(exc) or exc.__class__.__name__).strip()[:300]
        if llm_trace is not None:
            llm_trace.record_preflight_error(
                "script_refine_stream" if refine else "script_draft_stream",
                target_model,
                f"剧本{'精修' if refine else ''}大模型通道异常: {error_message}",
                job_id=ctx.job_id,
            )

    rendered = validator.rendered.strip()
    if not error_message and not rendered:
        logger.error("第 %d 章剧本流式%s未返回任何正文内容（深度推理溢出或网关空响应）",
                     ep, "精修" if refine else "生成")
        error_message = (
            "模型未返回任何精修正文（可能为深度推理溢出或网关空响应），请重试"
            if refine
            else "模型未返回任何剧本正文（可能为深度推理溢出或网关空响应），请重试"
        )
        last_err = (validator.last_errors or [""])[-1].strip()[:200]
        if last_err:
            error_message = f"{error_message}；最后一次校验错误: {last_err}"

    elapsed = time.time() - t0

    if error_message:
        ctx.emit(
            "request_finished",
            {"ok": False, "elapsed_ms": int(elapsed * 1000), "stage": "script_draft"},
        )
        return ctx.fail(
            error_message,
            stage="script_draft",
            ep=ep,
            message=error_message,
        )

    if refine:
        os.makedirs(os.path.join(target_dir, "scripts"), exist_ok=True)
        backup_script_before_write(target_dir, ep)
        out_file = os.path.join(target_dir, "scripts", f"ch-{ep:03d}.md")
        with open(out_file, "w", encoding="utf-8") as f:
            f.write(rendered)
        asset_list.mark_stale(target_dir, ep, reason="script_updated")
        record_chapter_ledger(target_dir, ep)
        studio_dir = os.path.join(target_dir, ".studio")
        os.makedirs(studio_dir, exist_ok=True)
        log_file = os.path.join(studio_dir, "refine-log.json")
        log_data: Dict[str, Any] = {}
        if os.path.isfile(log_file):
            try:
                with open(log_file, "r", encoding="utf-8") as f:
                    log_data = json.load(f)
            except Exception:
                pass
        log_data.setdefault(str(ep), []).append({
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "notes": notes,
            "chars": len(rendered),
        })
        with open(log_file, "w", encoding="utf-8") as f:
            json.dump(log_data, f, ensure_ascii=False, indent=2)
        ctx.progress(1.0, f"第 {ep} 章剧本精修完成，字数: {len(rendered)}", stage="script_draft")
        ctx.emit("request_finished", {"ok": True, "elapsed_ms": int(elapsed * 1000)})
        return ctx.finish(
            {
                "ok": True,
                "stage": "script_draft",
                "script_content": rendered,
                "ep": ep,
                "issues": [],
                "summary": "剧本精修完成",
            }
        )

    backup_script_before_write(target_dir, ep)
    out_file = os.path.join(target_dir, "scripts", f"ch-{ep:03d}.md")
    with open(out_file, "w", encoding="utf-8") as f:
        f.write(rendered)
    asset_list.mark_stale(target_dir, ep, reason="script_updated")
    record_chapter_ledger(target_dir, ep)
    ctx.progress(1.0, f"第 {ep} 章剧本完成，字数: {len(rendered)}", stage="script_draft")
    ctx.emit("request_finished", {"ok": True, "elapsed_ms": int(elapsed * 1000)})
    return ctx.finish(
        {
            "ok": True,
            "stage": "script_draft",
            "script_content": rendered,
            "summary": f"第 {ep} 章剧本写好了",
            "ep": ep,
        }
    )


class _Cancelled(Exception):
    """Internal signal: the job's cancel flag flipped mid-stream."""


@register_handler("script_generation")
async def run_script_generation(ctx: JobContext) -> Dict[str, Any]:
    try:
        return await _generate(ctx, refine=False)
    except _Cancelled:
        # The worker sees ``cancelled`` in the result / the job flag and writes
        # the single terminal ``cancelled`` row, so no event is duplicated here.
        return {"ok": False, "cancelled": True}


@register_handler("script_refine")
async def run_script_refine(ctx: JobContext) -> Dict[str, Any]:
    try:
        return await _generate(ctx, refine=True)
    except _Cancelled:
        return {"ok": False, "cancelled": True}
