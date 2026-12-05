# -*- coding: utf-8 -*-
"""Shared asset extraction, prompt generation, projection, and pruning use cases.

Routers and job runners depend on this service, never on each other. Model calls
still go through ``server.core.structured_llm`` so the active ``JobContext`` can
apply lease/external-call fencing in both worker and inline execution paths.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from pydantic import ValidationError

from server.core.provider_router import ProviderRouter
from server.core.structured_llm import build_text_agent, run_agent_stream, run_agent_sync
from studio_core import (
    asset_extract,
    asset_list,
    asset_media,
    asset_migrate,
    asset_prompt,
    asset_render,
    asset_store,
    check_script,
)
from studio_core.contracts import AssetRegistry
from studio_core import ref_manifest as ref_manifest_mod

PROMPT_HEARTBEAT_SECONDS = 10.0


def render_batch_system_prompt(prompt_id: str, project_dir: str) -> str:
    """Inject the project's registry override into the otherwise pure core compiler."""
    from server.core.prompt_registry import prompt_registry

    system, _user = prompt_registry.render_prompt(
        prompt_id, {}, project_dir=project_dir or None,
    )
    return system


def build_messages(
    project: str,
    chapter: int,
    batch: str,
    items: List[Dict[str, str]],
    data: Dict[str, Any],
) -> List[Dict[str, str]]:
    return asset_prompt.build_messages(
        project, chapter, batch, items, data,
        system_prompt_renderer=render_batch_system_prompt,
    )


def prompt_state(project_dir: str, code: str, name: str, kind: str) -> Dict[str, str]:
    try:
        return asset_prompt.prompt_state(project_dir, code, name, kind)
    except Exception:
        return {"state": "missing", "master_prompt": "", "block_title": ""}


def media_url_for(file_rel: str) -> str:
    rel = str(file_rel or "").replace("\\", "/").lstrip("/")
    if rel.startswith("assets/objects/"):
        return f"/assets/objects/{os.path.basename(rel)}"
    return f"/{rel}" if rel else ""


def resolve_media_list(
    project_dir: str,
    code: str,
    *,
    look_uid: str = "",
    reg: Optional[AssetRegistry] = None,
    media_idx: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    registry = reg if reg is not None else asset_store.load_registry(project_dir, strict=False)
    idx = media_idx if media_idx is not None else asset_media.index(project_dir)
    target_uid = str(look_uid or "").strip()
    clean_code = str(code or "").strip().upper()
    if not target_uid and clean_code:
        for lk in registry.looks.values():
            if lk.look_id == clean_code:
                target_uid = lk.uid
                break
        if not target_uid:
            for ident in registry.identities.values():
                if ident.base_code == clean_code:
                    base = next(
                        (l for l in registry.looks.values()
                         if l.entity_id == ident.entity_id and l.variant_type == "base"),
                        None,
                    )
                    if base:
                        target_uid = base.uid
                    break
    if not target_uid or target_uid not in idx:
        return []
    out: List[Dict[str, Any]] = []
    for role, entries in (idx.get(target_uid) or {}).items():
        for entry in entries:
            file_rel = str(entry.get("file") or "")
            out.append({
                "id": entry.get("media_id") or "",
                "sub_type": role,
                "label": role,
                "filename": os.path.basename(file_rel),
                "url": media_url_for(file_rel),
                "path": file_rel,
                "role": role,
                "status": entry.get("status") or "needs_review",
                "integrity": entry.get("integrity") or "ok",
                "is_hero": bool(entry.get("is_hero")),
                "video_ready": bool(entry.get("video_ready")),
                "asset_only": not bool(entry.get("slot_eligible", True)),
            })
    out.sort(key=lambda x: (0 if x.get("is_hero") else (1 if x.get("video_ready") else 2), str(x.get("role"))))
    return out


def enrich_item_view(
    project_dir: str,
    view_item: Dict[str, Any],
    *,
    reg: Optional[AssetRegistry] = None,
    media_idx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    code = view_item.get("code", "")
    imgs = resolve_media_list(
        project_dir,
        code,
        look_uid=str(view_item.get("look_uid") or ""),
        reg=reg,
        media_idx=media_idx,
    )
    primary = imgs[0] if imgs else None
    url = primary.get("url", "") if primary else ""
    is_locked = view_item.get("state") in ("LOCKED", "LOCK", "已锁定") or bool(view_item.get("locked"))

    item = dict(view_item)
    item["images"] = imgs
    item["image_url"] = url
    item["has_image"] = bool(url)
    item["locked"] = is_locked
    prompt = prompt_state(project_dir, code, str(item.get("name") or ""), str(item.get("kind") or ""))
    item["has_prompt"] = prompt["state"] == "ready"
    item["prompt_status"] = prompt["state"]
    item["master_prompt"] = prompt.get("master_prompt") or ""
    if not item.get("description") and item["master_prompt"]:
        item["description"] = item["master_prompt"]
    item["source"] = item.get("source") or "rule"
    return item


def _read_text_file(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def load_extraction_sources(project_dir: str, current_chapter: int) -> Dict[str, str]:
    """资产提取双通道源：本章原著切片与剧本调度补充，绝不读取书名简介。"""
    novel = asset_prompt._load_chapter_source_text(project_dir, current_chapter)
    script = ""
    for p in (
        os.path.join(project_dir, "scripts", f"ch-{current_chapter:03d}.md"),
        os.path.join(project_dir, "scripts", f"ch-{current_chapter}.md"),
    ):
        if os.path.isfile(p):
            script = _read_text_file(p)
            if script:
                break
    return {"novel": novel, "script": script}


def _identity_alias_lines(ident: Any) -> List[str]:
    return [
        n.text for n in ident.names
        if n.kind != "canonical" and n.text != ident.canonical_name
    ]


def build_extract_context(project_dir: str, chapter: int) -> Dict[str, Any]:
    """按钮提取与外部导出版共享的唯一上下文真源（纯读：不写盘、不调模型）。

    口径与 ``server.job_runners.asset_runner`` 按钮流程逐字段对齐：已建档角色
    roster（最多 4 个别名）、按 kind 过滤的场景/道具行、组织上下文、体征线索
    名池、按场景行与道具名过滤的剧本上下文。
    """
    sources = load_extraction_sources(project_dir, chapter)
    novel_text = sources["novel"]
    script_text = sources["script"]
    primary_text = novel_text or script_text

    registry = asset_store.load_registry(project_dir, strict=False)
    roster_lines: List[str] = []
    known_scene_lines: List[str] = []
    known_prop_lines: List[str] = []
    hint_name_pool: List[str] = []
    prop_names: List[str] = []
    for ident in registry.identities.values():
        if ident.status != "active" or ident.merged_into:
            continue
        aliases = _identity_alias_lines(ident)
        alias_suffix = ("（别名：%s）" % "、".join(aliases[:4])) if aliases else ""
        if ident.kind == "character":
            roster_lines.append(ident.canonical_name + alias_suffix)
            hint_name_pool.append(ident.canonical_name)
            hint_name_pool.extend(n.text for n in ident.names if n.text)
        elif ident.kind == "scene":
            known_scene_lines.append(ident.base_code + " " + ident.canonical_name + alias_suffix)
        elif ident.kind == "prop":
            known_prop_lines.append(ident.base_code + " " + ident.canonical_name + alias_suffix)
            prop_names.append(ident.canonical_name)

    org_lines: List[str] = [
        json.dumps(org.model_dump(mode="json"), ensure_ascii=False)
        for org in registry.organizations.values()
    ]
    organization_context = "\n".join(org_lines) if org_lines else "暂无"
    hint_name_pool_sorted = sorted(set(hint_name_pool), key=len, reverse=True)
    script_context = "\n".join(
        line.strip() for line in script_text.splitlines()
        if check_script.SCENE_RE.match(line)
        or any(name and name in line for name in prop_names)
    ) or "无"

    return {
        "chapter": chapter,
        "registry": registry,
        "sources": sources,
        "novel_text": novel_text,
        "script_text": script_text,
        "primary_text": primary_text,
        "roster_lines": roster_lines,
        "known_scene_lines": known_scene_lines,
        "known_prop_lines": known_prop_lines,
        "organization_context": organization_context,
        "hint_name_pool_sorted": hint_name_pool_sorted,
        "script_context": script_context,
        "known_characters_text": "\n".join(roster_lines) if roster_lines else "暂无",
        "known_scenes_text": "\n".join(known_scene_lines) if known_scene_lines else "暂无",
        "known_props_text": "\n".join(known_prop_lines) if known_prop_lines else "暂无",
        "chapter_slice_chars": len(novel_text),
    }


def format_trait_hints_block(chunk_hints: List[Dict[str, Any]]) -> str:
    """把体征线索扫描结果格式化为提示词 hints_block（最多 40 条，空则「无」）。"""
    hint_lines = [
        "- [关键词:%s] %s%s" % (
            h["keyword"], h["evidence"],
            ("（提到：%s）" % "、".join(h["names"][:3])) if h.get("names") else "",
        )
        for h in (chunk_hints or [])[:40]
    ]
    return "\n".join(hint_lines) if hint_lines else "无"


def build_extract_prompt_batches(project_dir: str, chapter: int) -> Dict[str, Any]:
    """按共享上下文构建外部导出用的提取提示词分块（离线、不调模型）。"""
    from server.core.prompt_registry import prompt_registry

    ctx = build_extract_context(project_dir, chapter)
    primary_text = ctx["primary_text"]
    chunks = asset_extract.split_extraction_chunks(primary_text) or [primary_text]
    total = len(chunks)

    system_prompt, _ = prompt_registry.render_prompt(
        "asset_extract_chapter", {}, project_dir=project_dir,
    )
    batches: List[Dict[str, Any]] = []
    for idx, chunk_text in enumerate(chunks, 1):
        chunk_hints = asset_extract.scan_trait_hints(chunk_text, ctx["hint_name_pool_sorted"])
        _system, user_prompt = prompt_registry.render_prompt(
            "asset_extract_chapter",
            {
                "chapter": chapter,
                "chunk_index": idx,
                "chunk_total": total,
                "chunk_text": chunk_text,
                "script_context": ctx["script_context"],
                "known_characters": ctx["known_characters_text"],
                "known_scenes": ctx["known_scenes_text"],
                "known_props": ctx["known_props_text"],
                "organization_context": ctx["organization_context"],
                "hints_block": format_trait_hints_block(chunk_hints),
            },
            project_dir=project_dir,
        )
        batches.append({
            "batch": "extract",
            "chunk_index": idx,
            "chunk_total": total,
            "items": [],
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        })

    return {
        "batches": batches,
        "primary_text": primary_text,
        "script_text": ctx["script_text"],
        "novel_text": ctx["novel_text"],
        "chapter_slice_chars": ctx["chapter_slice_chars"],
    }


def parse_extracted_asset_batches(raw_text: str) -> List[Dict[str, Any]]:
    """解析外部粘贴的提取结果：单对象 / 数组 / 连续多对象 / ```json 围栏。

    每个对象经 ``ExtractedAssetBatchSchema`` 校验；无合法对象或任一校验失败即抛
    ``ValueError``，异常 ``errors`` 属性携带逐条错误列表，供路由层转 422。
    本函数纯解析不写盘，必须在任何注册表写入之前调用。
    """
    text = str(raw_text or "").strip()
    text = re.sub(r"^```(?:json|JSON)?\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"\s*```$", "", text, flags=re.MULTILINE).strip()

    raw_items: List[Any] = []
    if text:
        try:
            data = json.loads(text)
            if isinstance(data, list):
                raw_items = list(data)
            elif isinstance(data, dict):
                raw_items = [data]
        except Exception:
            raw_items = []
    if not raw_items:
        decoder = json.JSONDecoder()
        index = 0
        while index < len(text):
            start = text.find("{", index)
            if start < 0:
                break
            try:
                obj, end = decoder.raw_decode(text, start)
            except (ValueError, TypeError):
                index = start + 1
                continue
            if isinstance(obj, list):
                raw_items.extend(obj)
            elif isinstance(obj, dict):
                raw_items.append(obj)
            index = end

    errors: List[str] = []
    results: List[Dict[str, Any]] = []
    if not raw_items:
        errors.append("未找到合法的 JSON 对象（支持单个对象、数组、连续对象或 ```json 围栏）")
    for pos, obj in enumerate(raw_items):
        if not isinstance(obj, dict):
            errors.append("第 %d 项不是 JSON 对象" % (pos + 1))
            continue
        try:
            validated = asset_extract.ExtractedAssetBatchSchema.model_validate(obj)
            results.append(validated.model_dump(mode="json"))
        except ValidationError as exc:
            errors.append("第 %d 项校验失败：%s" % (pos + 1, exc))

    if errors:
        err = ValueError("资产提取结果校验未通过：" + "；".join(errors))
        err.errors = errors  # type: ignore[attr-defined]
        raise err
    return results


def sync_asset_projections(project_dir: str) -> None:
    """注册表 → 只读 Markdown / 接线单投影（含 costume），口径与按钮落盘链路一致。"""
    registry = asset_store.load_registry(project_dir, strict=False)
    for kind in ("character", "scene", "prop", "group", "costume"):
        asset_render.render_prompt_md(project_dir, kind, registry=registry, write=True)
    asset_render.render_wiring_projection(project_dir, registry=registry, write=True)


def import_extracted_assets(
    project_dir: str,
    chapter: int,
    raw_text: str,
    *,
    force: bool = False,
) -> Dict[str, Any]:
    """把外部提取结果按与按钮提取等价的链路落盘：规则兜底 → 归并 → 写注册表 → 提案队列 → 投影。

    写前先完成全部 JSON 解析与 schema 校验，非法输入不落注册表、不污染提案队列。
    """
    chunk_results = parse_extracted_asset_batches(raw_text)

    if asset_store.is_legacy_v1(project_dir):
        report = asset_migrate.dry_run(project_dir)
        asset_migrate.apply(project_dir, plan_hash=report.get("plan_hash"), confirm=True)

    if len(chunk_results) > 1:
        model_assets = asset_extract.merge_chunk_extractions(chunk_results)
    elif chunk_results:
        model_assets = chunk_results[0]
    else:
        model_assets = {"characters": [], "scenes": [], "props": [], "organizations": []}

    sources = load_extraction_sources(project_dir, chapter)
    registry = asset_store.load_registry(project_dir, strict=False)
    known_entities = asset_store.known_entity_index(registry)
    rule_assets = asset_extract.extract_rule_assets(
        sources["script"], chapter, known_entities,
    )
    merged = asset_extract.merge_candidates(rule_assets, model_assets)
    applied = asset_extract.apply_extracted_assets(
        project_dir, chapter, merged, force=force, actor="external_import",
    )

    pending_proposals = list(applied.get("pending_proposals") or [])
    revision = int(applied.get("revision") or 0)
    if pending_proposals:
        upsert_res = asset_store.upsert_proposals(
            project_dir, revision, pending_proposals, actor="external_import",
        )
        revision = int(upsert_res.revision)
        applied["revision"] = revision

    sync_asset_projections(project_dir)

    notes = list(applied.get("notes") or [])
    return {
        "ok": True,
        "stage": "extract",
        "chapter": chapter,
        "revision": revision,
        "written": len(applied.get("created") or []),
        "created": list(applied.get("created") or []),
        "removed": list(applied.get("removed") or []),
        "skipped": list(applied.get("skipped") or []),
        "proposals_created": len(pending_proposals),
        "notes": notes,
        "notes_count": len(notes),
    }


def extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    """从模型输出中提取首个合法 JSON 对象；不可提取/不可解析时返回 None。

    三级提取策略（整体 loads → 剥代码围栏 → 正则截取首尾花括号）供
    output_validator 判定「JSON 块可提取、可解析」使用，失败与「合法但为空」可区分。
    """
    text = (raw_text or "").strip()
    if not text:
        return None

    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except Exception:
        pass

    cleaned = re.sub(r"^```(?:json)?\s*", "", text, flags=re.MULTILINE)
    cleaned = re.sub(r"\s*```$", "", cleaned, flags=re.MULTILINE).strip()
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data
    except Exception:
        pass

    match = re.search(r"\{[\s\S]*\}", text)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, dict):
                return data
        except Exception:
            pass

    return None


def parse_json_from_llm(raw_text: str) -> Dict[str, Any]:
    return extract_json_object(raw_text) or {"characters": [], "scenes": [], "props": []}


def fill_prompts_sync(
    project_dir: str,
    chapter: int,
    data: Dict[str, Any],
    force: bool = False,
) -> Tuple[Dict[str, int], List[str]]:
    """同步执行一次资产提示词补全（调用方放进线程，避免阻塞 SSE 事件循环）。

    ``asset_prompt.fill_prompts`` 是同步的确定性写回器；模型调用由这里注入。
    没有有效模型配置时它按批失败并写 notes，不会把已经写回的块回滚。
    """
    notes: List[str] = []

    router_inst = ProviderRouter(project_dir=project_dir)
    agent = build_text_agent(router_inst.cfg, trace_stage="asset_extract")

    def call_model(_info: Dict[str, Any], messages: List[Dict[str, str]]) -> str:
        system_prompt = next((m.get("content", "") for m in messages
                              if m.get("role") == "system"), "")
        user_prompt = next((m.get("content", "") for m in messages
                            if m.get("role") == "user"), "")
        # 回调运行在 to_thread 工作线程（无事件循环），走同步原语并完整留痕
        return run_agent_sync(agent, system_prompt, user_prompt)

    try:
        counts, fill_notes = asset_prompt.fill_prompts(
            project_dir, chapter, data, call_model, force=force,
            system_prompt_renderer=render_batch_system_prompt,
        )
        notes.extend(fill_notes)
        return counts, notes
    except Exception as exc:
        notes.append(f"资产提示词生成失败：{str(exc)[:120]}")
        return {"ok": 0, "failed": 0}, notes


async def fill_prompts(
    project_dir: str,
    chapter: int,
    data: Dict[str, Any],
    force: bool = False,
    *,
    on_event: Optional[Callable[[str, Any], None]] = None,
    reasoning_effort: Optional[str] = None,
) -> Tuple[Dict[str, int], List[str]]:
    loop = asyncio.get_running_loop()
    notes: List[str] = []
    router_inst = ProviderRouter(project_dir=project_dir)
    reg = asset_store.load_registry(project_dir, strict=False)
    ident_by_code = {ident.base_code: ident for ident in reg.identities.values()}

    def _emit(kind: str, payload: Any) -> None:
        if on_event is None:
            return
        try:
            on_event(kind, payload)
        except Exception:
            pass

    async def _emit_async(kind: str, payload: Any) -> None:
        _emit(kind, payload)

    def _emit_from_thread(kind: str, payload: Any) -> None:
        if on_event is not None:
            asyncio.run_coroutine_threadsafe(_emit_async(kind, payload), loop).result()

    async def _consume_batch_stream(
        agent: Any,
        system_prompt: str,
        user_prompt: str,
        batch: str,
    ) -> str:
        last_push = loop.time()
        text_parts: List[str] = []

        async def _heartbeat() -> None:
            nonlocal last_push
            while True:
                await asyncio.sleep(PROMPT_HEARTBEAT_SECONDS)
                if loop.time() - last_push >= PROMPT_HEARTBEAT_SECONDS:
                    _emit("heartbeat", {
                        "message": f"正在推演{asset_prompt._BATCH_LABEL.get(batch, '')}视觉与材质细节...",
                    })

        heartbeat_task = asyncio.create_task(_heartbeat())
        try:
            async for kind, chunk in run_agent_stream(agent, system_prompt, user_prompt):
                if kind == "thinking" and chunk:
                    last_push = loop.time()
                    _emit("thinking", chunk)
                elif kind == "text":
                    last_push = loop.time()
                    text_parts.append(str(chunk))
                elif kind == "notice":
                    last_push = loop.time()
                    _emit("progress", {"message": str(chunk), "phase": "prompt"})
            return "".join(text_parts)
        finally:
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except asyncio.CancelledError:
                pass

    def call_model(info: Dict[str, Any], messages: List[Dict[str, str]]) -> str:
        batch = str(info.get("batch") or "")
        items = list(info.get("items") or [])
        batch_codes = {str(item.get("code") or "").strip().upper() for item in items}
        accepted_rows: Dict[str, Dict[str, Any]] = {}
        validation_attempts = 0

        def _validate_batch_jsonl(raw_text: str) -> Tuple[bool, List[str]]:
            nonlocal validation_attempts
            validation_attempts += 1
            rows = asset_prompt.parse_jsonl(raw_text)
            if not rows:
                return False, ["未输出任何合法 JSONL 对象，请逐行输出纯 JSON"]
            by_code = {
                str(row.get("code") or "").strip().upper(): row
                for row in rows if str(row.get("code") or "").strip()
            }
            errors: List[str] = []
            valid_count = 0
            for code in sorted(batch_codes):
                row = by_code.get(code)
                if row is None:
                    errors.append(f"缺少图号 {code} 的 JSONL 行")
                    continue
                ident = ident_by_code.get(code)
                if ident is None:
                    errors.append(f"{code}: registry 中不存在对应资产")
                    continue
                block = asset_prompt._memory_skeleton_block(
                    project_dir, ident.kind, code, ident.canonical_name, registry=reg,
                )
                if ident.kind == "character":
                    rendered, reason = asset_prompt._render_character(
                        code, ident.canonical_name, block, row,
                        project=project_dir,
                        static_traits=asset_prompt._trait_static_cues(ident.traits),
                    )
                else:
                    rendered, reason = asset_prompt.render_block(
                        ident.kind, code, ident.canonical_name, block, row, project=project_dir,
                    )
                if rendered is None:
                    errors.append(f"{code}: {reason}")
                    continue
                reason = asset_prompt._validate_block(ident.kind, ident.canonical_name, rendered)
                if reason:
                    errors.append(f"{code}: {reason}")
                    continue
                accepted_rows[code] = row
                valid_count += 1
            if not errors:
                return True, []
            return False, errors[:6]

        output_schema = (
            asset_prompt.CharacterPromptBatchSchema
            if batch == asset_prompt.PROMPT_BATCH_CHARACTER
            else asset_prompt.ScenePropPromptBatchSchema
        )
        agent = build_text_agent(
            router_inst.cfg,
            retries=2,
            validate_fn=_validate_batch_jsonl,
            output_schema=output_schema,
            trace_stage="asset_prompt",
            trace_gate_name="asset_prompt_batch",
            reasoning_effort=reasoning_effort or getattr(
                router_inst.cfg, "script_reasoning_effort", ""
            ) or None,
        )
        system_prompt = next(
            (str(message.get("content") or "") for message in messages if message.get("role") == "system"),
            "",
        )
        user_prompt = next(
            (str(message.get("content") or "") for message in messages if message.get("role") == "user"),
            "",
        )
        try:
            raw = asyncio.run_coroutine_threadsafe(
                _consume_batch_stream(agent, system_prompt, user_prompt, batch), loop,
            ).result()
        except Exception as exc:
            if not accepted_rows:
                raise
            if asset_prompt.is_account_balance_error(exc):
                for code, row in accepted_rows.items():
                    ident = ident_by_code[code]
                    asset_prompt._write_one(
                        project_dir,
                        {"code": code, "kind": ident.kind, "name": ident.canonical_name},
                        row,
                    )
                raise InterruptedError
            raw = ""
        final_rows = dict(accepted_rows)
        for row in asset_prompt.parse_jsonl(raw):
            code = str(row.get("code") or "").strip().upper()
            if code in batch_codes and code not in final_rows:
                final_rows[code] = row
        return "\n".join(json.dumps(final_rows[code], ensure_ascii=False) for code in sorted(final_rows))

    def on_batch_start(info: Dict[str, Any]) -> None:
        count = len(info.get("items") or [])
        label = asset_prompt._BATCH_LABEL.get(str(info.get("batch") or ""), "资产")
        _emit_from_thread("progress", {
            "progress": 0.7,
            "message": f"正在生成{label}视觉提示词（共 {count} 项）...",
            "phase": "prompt",
            "batch": info.get("batch"),
        })

    def on_batch_finish(info: Dict[str, Any], _ok: bool, written: int) -> None:
        _emit_from_thread("progress", {
            "progress": 0.82,
            "message": f"本批提示词已写入 {written} 项...",
            "phase": "prompt",
            "batch": info.get("batch"),
        })

    try:
        counts, fill_notes = await asyncio.to_thread(
            asset_prompt.fill_prompts,
            project_dir,
            chapter,
            data,
            call_model,
            on_batch_start=on_batch_start,
            on_batch_finish=on_batch_finish,
            force=force,
            system_prompt_renderer=render_batch_system_prompt,
        )
        notes.extend(fill_notes)
        return counts, notes
    except Exception as exc:
        notes.append(f"资产提示词生成失败：{str(exc)[:120]}")
        return {"ok": 0, "failed": 0}, notes


def _archive_ref_images(project_dir: str, codes: List[str], stamp: str) -> List[str]:
    """把被清除图号的参考图移到 .tmp/backups，不直接删除用户资产。"""
    ref_dir = os.path.join(project_dir, "assets", "ref")
    if not os.path.isdir(ref_dir):
        return []
    wanted = {str(c or "").strip().upper() for c in codes if str(c or "").strip()}
    moved: List[str] = []
    backup_dir = os.path.join(project_dir, ".tmp", "backups", "re-extract-%s" % stamp,
                              "assets", "ref")
    for filename in sorted(os.listdir(ref_dir)):
        path = os.path.join(ref_dir, filename)
        if not os.path.isfile(path):
            continue
        stem = os.path.splitext(filename)[0].upper()
        code = next((c for c in wanted
                     if stem == c or stem.startswith(c + "-") or stem.startswith(c + "_")
                     or stem.startswith(c + ".")), "")
        if not code:
            continue
        os.makedirs(backup_dir, exist_ok=True)
        shutil.move(path, os.path.join(backup_dir, filename))
        moved.append(filename)
    return moved


def prune_removed_assets(
    project_dir: str,
    removed_items: List[Dict[str, Any]],
    current_data: Dict[str, Any],
) -> List[str]:
    """重新提取后清理旧图：同图号仍是同一实体才保留，否则移图并摘 manifest。"""
    current = {str(it.get("code") or "").upper(): it for it in current_data.get("items") or []}
    codes: List[str] = []
    for old in removed_items or []:
        code = str(old.get("code") or "").strip().upper()
        if not code:
            continue
        new = current.get(code)
        if new and asset_list.entity_core(new.get("name")) == asset_list.entity_core(old.get("name")):
            continue
        codes.append(code)
    if not codes:
        return []
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    notes: List[str] = []
    try:
        moved = _archive_ref_images(project_dir, codes, stamp)
        ref_manifest_mod.drop_assets(project_dir, codes)
    except OSError as exc:
        notes.append("旧图清理失败（清单已重建，图仍在原处）：%s" % str(exc)[:120])
        return notes
    if moved:
        notes.append("重新提取已清除旧图 %s，备份在 .tmp/backups/re-extract-%s"
                     % ("、".join(moved), stamp))
    return notes
