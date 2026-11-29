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

from server.core.provider_router import ProviderRouter
from server.core.structured_llm import build_text_agent, run_agent_stream, run_agent_sync
from studio_core import asset_list, asset_media, asset_prompt, asset_store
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
