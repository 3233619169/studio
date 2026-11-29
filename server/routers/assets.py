# -*- coding: utf-8 -*-
"""server/routers/assets.py — 角色/场景/道具资产管理、双轨生图与流式提取路由。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import time
from datetime import datetime
from typing import Any, AsyncGenerator, Callable, Dict, List, Literal, Optional, Tuple
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from server.api_contract import contract_router
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from studio_core import (
    asset_codes,
    asset_extract,
    asset_list,
    asset_media,
    asset_migrate,
    asset_ops,
    asset_prompt,
    asset_render,
    asset_store,

    confirm_gate,
    llm_trace,
    ref_manifest as ref_manifest_mod,
)


from studio_core.contracts import (
    AssetBatchMutationRequest,
    AssetBatchMutationResponse,
    AssetListResponse,
    AssetMediaItemResponse,

    AssetRegistry,
    FrameKey,
    MediaRole,
)
from server.core.asset_prompt_spec import (
    asset_state,
    card_text,
    spec_for,
    validate_asset_prompt,

)
from server.core.provider_router import ProviderRouter
from server.core.db import create_job
from server.core.structured_llm import build_text_agent, run_agent_stream, run_agent_sync, run_agent_text
from server.core.job_submit import ensure_worker_online, events_url, project_key, submit_job
from server.core.task_manager import TaskContext, task_manager
from server.schemas import EnqueueResponse, JobSubmitResponse
from server.state import get_active_project_dir

logger = logging.getLogger("assets_router")
PROMPT_HEARTBEAT_SECONDS = 10.0

router = contract_router(tags=["Assets"])


class LockAssetRequest(BaseModel):
    chapter: int
    project: Optional[str] = None
    drama: Optional[str] = None


class GenerateAssetImageRequest(BaseModel):
    project: Optional[str] = None
    drama: Optional[str] = None
    code: Optional[str] = None
    look_uid: Optional[str] = None
    role: Optional[MediaRole] = None
    prompt: str = ""
    prompt_sha: str = ""
    model: str = ""
    attempt: int = 1
    provider_policy: str = "trusted_model_output"
    confirm_token: Optional[str] = None
    # 浏览器为同一次提交生成的幂等 id：重复提交附着同一任务，重抽走新 id。
    client_request_id: Optional[str] = None
    # 付费门指纹沿用既有 code/view 载荷，避免已签发的确认令牌失效。
    view: str = "master"


class GenerateAssetPromptRequest(BaseModel):
    code: Optional[str] = None
    name: Optional[str] = None
    kind: Optional[str] = "character"
    target_field: Optional[str] = "master_prompt"
    instruction: Optional[str] = None
    project: Optional[str] = None
    drama: Optional[str] = None


class UpdateAssetPromptRequest(BaseModel):
    code: str
    name: Optional[str] = None
    kind: Optional[str] = None
    master_prompt: Optional[str] = None
    four_panel_prompt: Optional[str] = None
    character_spec_prompt: Optional[str] = None
    prompt: Optional[str] = None
    role: Optional[MediaRole] = None
    look_uid: Optional[str] = None
    force_fields: List[str] = Field(default_factory=list,
                                    description="显式确认覆盖的 needs_input 字段")
    project: Optional[str] = None
    drama: Optional[str] = None




class ImportAssetPromptRequest(BaseModel):
    project: Optional[str] = None
    drama: Optional[str] = None
    chapter: int = 1
    raw: Optional[str] = None


class ResolveProposalsRequest(BaseModel):
    proposal_keys: List[str] = Field(min_length=1)
    expected_revision: int = Field(ge=0)
    decision: Literal["accepted", "rejected"] = "accepted"
    resolved_identity_ref: Optional[str] = None
    project: Optional[str] = None
    drama: Optional[str] = None



class ReviewAssetMediaRequest(BaseModel):
    look_uid: str
    role: Optional[MediaRole] = None
    media_id: str
    expected_sha256: Optional[str] = None
    expected_media_revision: Optional[int] = None
    expected_registry_revision: Optional[int] = None
    decision: Literal["approve", "reject", "approved", "rejected"]
    reason: str = ""
    project: Optional[str] = None
    drama: Optional[str] = None


class SetAssetHeroRequest(BaseModel):
    look_uid: str
    media_id: str
    expected_media_revision: Optional[int] = None
    project: Optional[str] = None
    drama: Optional[str] = None


class AssetGcRequest(BaseModel):
    confirm: bool = False
    include_orphans: bool = False
    project: Optional[str] = None
    drama: Optional[str] = None


class AssetRepairRequest(BaseModel):
    dry_run: bool = False
    project: Optional[str] = None
    drama: Optional[str] = None


class MergeCastRequest(BaseModel):
    merge_id: str
    target_look_uids: List[str] = Field(default_factory=list)
    project: Optional[str] = None
    drama: Optional[str] = None


class SplitAssetRequest(BaseModel):
    source_entity_id: str
    new_canonical: str
    clone_look_uids: List[str] = Field(default_factory=list)
    plan_hash: Optional[str] = None
    project: Optional[str] = None
    drama: Optional[str] = None


def _asset_kind_and_name(project_dir: str, code: str) -> Dict[str, str]:
    """从 v2 registry 反查 legacy code 对应的 kind/name（04 接线单退役后的唯一来源）。"""
    try:
        reg = asset_store.load_registry(project_dir, strict=False)
    except Exception:
        return {}
    ident = next(
        (i for i in reg.identities.values() if i.base_code == str(code or "").strip().upper()),
        None,
    )
    if ident is None:
        clean_code = str(code or "").strip().upper()
        matched_look = next(
            (lk for lk in reg.looks.values() if clean_code and lk.look_id.upper() == clean_code),
            None,
        )
        if matched_look is not None:
            parent = reg.identities.get(matched_look.entity_id)
            if parent is not None:
                return {
                    "kind": parent.kind,
                    "name": (f"{parent.canonical_name}·{matched_look.label}" if matched_look.label else matched_look.look_id),
                }
    if ident is None:
        return {}
    return {"kind": ident.kind, "name": ident.canonical_name or ""}


def _prompt_state(project_dir: str, code: str, name: str, kind: str) -> Dict[str, str]:
    try:
        return asset_prompt.prompt_state(project_dir, code, name, kind)
    except Exception:
        return {"state": "missing", "master_prompt": "", "block_title": ""}


def _media_url_for(file_rel: str) -> str:
    rel = str(file_rel or "").replace("\\", "/").lstrip("/")
    if rel.startswith("assets/objects/"):
        return f"/assets/objects/{os.path.basename(rel)}"
    return f"/{rel}" if rel else ""


def _resolve_media_list(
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
                        (l for l in registry.looks.values() if l.entity_id == ident.entity_id and l.variant_type == "base"),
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
                "url": _media_url_for(file_rel),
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


def _build_media_index_response(
    media_idx: Dict[str, Any],
) -> Dict[str, Dict[MediaRole, List[AssetMediaItemResponse]]]:
    out: Dict[str, Dict[MediaRole, List[AssetMediaItemResponse]]] = {}
    for look_uid, role_map in media_idx.items():
        roles_out: Dict[MediaRole, List[AssetMediaItemResponse]] = {}
        for role, entries in role_map.items():
            items_out: List[AssetMediaItemResponse] = []
            for e in entries:
                fk_raw = e.get("frame_key")
                fk = FrameKey.model_validate(fk_raw) if isinstance(fk_raw, dict) else None
                items_out.append(
                    AssetMediaItemResponse(
                        look_uid=look_uid,
                        role=role,
                        media_id=str(e.get("media_id") or ""),
                        object_id=str(e.get("object_id") or ""),
                        version=max(1, int(e.get("version") or 1)),
                        sha256=str(e.get("sha256") or ""),
                        file=_media_url_for(str(e.get("file") or "")),
                        status=e.get("status") or "needs_review",
                        integrity=e.get("integrity") or "ok",
                        aspect_ratio=str(e.get("aspect_ratio") or ""),
                        provider_policy=e.get("provider_policy") or "unknown",
                        frame_key=fk,
                        video_ready=bool(e.get("video_ready")),
                        created_at=str(e.get("created_at") or ""),
                        reviewed_at=e.get("reviewed_at"),
                    )
                )
            if items_out:
                roles_out[role] = items_out
        if roles_out:
            out[look_uid] = roles_out
    return out


@router.get("/api/assets/list", response_model=AssetListResponse)
async def get_assets_list(
    chapter: Optional[int] = Query(None),
    ep: Optional[int] = Query(None),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    chapter_no = chapter or ep or 1
    reg = asset_store.load_registry(target_dir, strict=False)
    media_idx = asset_media.index(target_dir)

    return AssetListResponse(
        revision=int(reg.revision or 0),
        identities=list(reg.identities.values()),
        looks=list(reg.looks.values()),
        media_index=_build_media_index_response(media_idx),
        proposals=list(reg.proposals),
        organizations=dict(reg.organizations or {}),
        diagnostics={
            "chapter": chapter_no,

            "list": asset_list.list_diagnostics(target_dir),
        },
    )


def _translate_store_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (asset_store.AssetRevisionConflict, asset_store.AssetMigrationBusy, asset_store.AssetMigrationRequired)):
        code = "asset.migration_required" if isinstance(exc, asset_store.AssetMigrationRequired) else (
            "asset.migration_busy" if isinstance(exc, asset_store.AssetMigrationBusy) else "asset.revision_conflict"
        )
        return HTTPException(status_code=409, detail={"code": code, "message": str(exc)})
    if isinstance(exc, asset_store.AssetValidationError):
        return HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": str(exc), "findings": exc.findings},
        )
    if isinstance(exc, (asset_codes.InvalidAssetCode, ValidationError, ValueError)):
        return HTTPException(
            status_code=422,
            detail={"code": "asset.validation.failed", "message": str(exc)},
        )
    return HTTPException(status_code=500, detail=str(exc))


def _sync_asset_projections(project_dir: str) -> None:
    registry = asset_store.load_registry(project_dir, strict=False)
    for kind in ("character", "scene", "prop", "group"):
        asset_render.render_prompt_md(project_dir, kind, registry=registry, write=True)
    asset_render.render_wiring_projection(project_dir, registry=registry, write=True)


def _translate_media_error(exc: Exception) -> HTTPException:
    if isinstance(exc, asset_media.AssetMediaRevisionConflict):
        return HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)})
    if isinstance(exc, asset_media.AssetMediaError):
        return HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": str(exc), "findings": exc.findings},
        )
    if isinstance(exc, FileNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    return _translate_store_error(exc)


def _media_item_response(
    project_dir: str, look_uid: str, role: str, media_id: str
) -> AssetMediaItemResponse:
    """从 `asset_media.index` 取匹配条目，按契约投影为统一的媒体响应。"""
    entries = (asset_media.index(project_dir).get(look_uid) or {}).get(role) or []
    for entry in entries:
        if entry.get("media_id") != media_id:
            continue
        data = {key: entry.get(key) for key in AssetMediaItemResponse.model_fields if key in entry}
        data.update({"look_uid": look_uid, "role": role})
        return AssetMediaItemResponse.model_validate(data)
    raise _translate_media_error(
        asset_media.AssetMediaError(
            f"未找到媒体条目: look_uid={look_uid}, media_id={media_id}",
            code="asset.media.not_found",
        )
    )


@router.post("/api/assets/mutate", response_model=AssetBatchMutationResponse)
async def mutate_assets(
    req: AssetBatchMutationRequest,
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    try:
        result = asset_store.mutate_batch(
            target_dir,
            expected_revision=req.expected_revision,
            ops=req.ops,
            plan_hash=req.plan_hash,
        )
        if any(str(op.op) in {"add_identity", "update_identity", "add_look", "update_look", "retire_look", "rekey_look"} for op in req.ops):
            _sync_asset_projections(target_dir)
        return result
    except Exception as exc:
        raise _translate_store_error(exc) from exc


@router.post("/api/assets/proposals/resolve", response_model=AssetBatchMutationResponse)
async def resolve_proposals(
    req: ResolveProposalsRequest,
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(req.project or req.drama or project or drama)
    try:
        return asset_extract.apply_proposals(
            target_dir,
            expected_revision=req.expected_revision,
            proposal_keys=req.proposal_keys,
            decision=req.decision,
            resolved_identity_ref=req.resolved_identity_ref,
            auto_low_risk=False,
            actor="api",
        )
    except Exception as exc:
        raise _translate_store_error(exc) from exc



def _read_text_file(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def _load_extraction_sources(project_dir: str, current_chapter: int) -> Dict[str, str]:
    """资产提取双通道源：本章原著切片与剧本调度补充，绝不读取书名简介。"""
    from studio_core import asset_prompt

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



def _extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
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


def _parse_json_from_llm(raw_text: str) -> Dict[str, Any]:
    return _extract_json_object(raw_text) or {"characters": [], "scenes": [], "props": []}


def _enrich_item_view(
    project_dir: str,
    view_item: Dict[str, Any],
    *,
    reg: Optional[AssetRegistry] = None,
    media_idx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    code = view_item.get("code", "")
    imgs = _resolve_media_list(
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
    prompt = _prompt_state(project_dir, code, str(item.get("name") or ""), str(item.get("kind") or ""))
    item["has_prompt"] = prompt["state"] == "ready"
    item["prompt_status"] = prompt["state"]
    item["master_prompt"] = prompt.get("master_prompt") or ""
    if not item.get("description") and item["master_prompt"]:
        item["description"] = item["master_prompt"]
    item["source"] = item.get("source") or "rule"
    return item


def _fill_prompts_sync(project_dir: str, chapter: int, data: Dict[str, Any],
                       force: bool = False) -> tuple[Dict[str, int], List[str]]:
    """同步执行一次资产提示词补全（调用方放进线程，避免阻塞 SSE 事件循环）。

    `asset_prompt.fill_prompts` 是同步的确定性写回器；模型调用由这里注入。
    没有有效模型配置时它按批失败并写 notes，不会把已经写回的块回滚。
    """
    notes: List[str] = []


    router_inst = ProviderRouter(project_dir=project_dir)
    agent = build_text_agent(router_inst.cfg, max_tokens=8000, trace_stage="asset_extract")

    def call_model(_info: Dict[str, Any], messages: List[Dict[str, str]]) -> str:
        system_prompt = next((m.get("content", "") for m in messages
                              if m.get("role") == "system"), "")
        user_prompt = next((m.get("content", "") for m in messages
                            if m.get("role") == "user"), "")
        # 回调运行在 to_thread 工作线程（无事件循环），走同步原语并完整留痕
        return run_agent_sync(agent, system_prompt, user_prompt)

    try:
        counts, fill_notes = asset_prompt.fill_prompts(
            project_dir, chapter, data, call_model, force=force)
        notes.extend(fill_notes)
        return counts, notes
    except Exception as exc:
        notes.append(f"资产提示词生成失败：{str(exc)[:120]}")
        return {"ok": 0, "failed": 0}, notes


async def _fill_prompts(
    project_dir: str,
    chapter: int,
    data: Dict[str, Any],
    force: bool = False,
    *,
    on_event: Optional[Callable[[str, Any], None]] = None,
    reasoning_effort: Optional[str] = None,
) -> tuple[Dict[str, int], List[str]]:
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
            max_tokens=12000,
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


def _prune_removed_assets(project_dir: str, removed_items: List[Dict[str, Any]],
                          current_data: Dict[str, Any]) -> List[str]:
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


@router.post("/api/assets/extract/jobs", response_model=JobSubmitResponse)
async def submit_asset_extract_jobs(req: Dict[str, Any]):
    """投递资产提取任务（多章一次性提取也只产生一个 durable job）。"""
    drama_name = req.get("dramaPath") or req.get("project") or req.get("drama")
    chapter = int(req.get("chapter") or 1)
    chapters_param = req.get("chapters")
    force = bool(req.get("force"))
    chapters = chapters_param if isinstance(chapters_param, list) else [chapter]
    scope = ",".join(str(int(c)) for c in chapters) if chapters else str(chapter)
    request_id = req.get("client_request_id") or req.get("request_id")
    return submit_job(
        job_type="asset_extract",
        handler="asset_extract",
        project=drama_name,
        ep=chapter,
        client_request_id=request_id,
        dedupe_key=f"asset_extract:{project_key(drama_name)}:{scope}:{'force' if force else 'normal'}",
        kind="llm",
        message=f"资产提取任务已入队（第 {scope} 章）",
        payload={"chapter": chapter, "chapters": chapters_param, "force": force},
    )





@router.post("/api/assets/list/lock")
async def lock_asset(req: LockAssetRequest):
    raise HTTPException(
        status_code=410,
        detail="旧资产章节锁定接口已退役，v2 采用 look_uid 引用与不可变造型版本",
    )


@router.post("/api/assets/list/unlock")
async def unlock_asset(req: LockAssetRequest):
    raise HTTPException(
        status_code=410,
        detail="旧资产章节锁定接口已退役，v2 采用 look_uid 引用与不可变造型版本",
    )


@router.get("/api/assets/prompts/export")
async def export_asset_prompts(
    chapter: int = Query(1),
    stage: str = Query("prompt"),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    from server.core.prompt_registry import prompt_registry

    target_dir = get_active_project_dir(project or drama)
    data = asset_list._project_registry(target_dir)
    registry = asset_store.load_registry(target_dir, strict=False)
    known = {"character": [], "scene": [], "prop": []}
    for ident in registry.identities.values():
        if ident.status != "active" or ident.merged_into or ident.kind not in known:
            continue
        aliases = [name.text for name in ident.names if name.kind != "canonical"]
        known[ident.kind].append(
            ident.base_code + " " + ident.canonical_name
            + ("（别名：%s）" % "、".join(aliases[:4]) if aliases else "")
        )
    batches: List[Dict[str, Any]] = []
    source_text = asset_prompt._load_chapter_source_text(target_dir, chapter)
    script_text = _load_extraction_sources(target_dir, chapter)["script"]
    if stage == "extract":
        chunks = asset_extract.split_extraction_chunks(source_text) or [source_text]
        for index, chunk in enumerate(chunks, 1):
            system, user = prompt_registry.render_prompt(
                "asset_extract_chapter",
                {
                    "chapter": chapter, "chunk_index": index, "chunk_total": len(chunks),
                    "chunk_text": chunk, "script_context": script_text or "无",
                    "known_characters": "\n".join(known["character"]) or "暂无",
                    "known_scenes": "\n".join(known["scene"]) or "暂无",
                    "known_props": "\n".join(known["prop"]) or "暂无",
                    "organization_context": "\n".join(
                        json.dumps(org.model_dump(mode="json"), ensure_ascii=False)
                        for org in registry.organizations.values()
                    ) or "暂无",
                    "hints_block": "无",
                },
                project_dir=target_dir,
            )
            batches.append({
                "batch": "extract", "items": [],
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            })
    else:
        targets = asset_prompt.prompt_targets(target_dir, data, chapter, force=False)
        for batch_key, kinds in (
            (asset_prompt.PROMPT_BATCH_CHARACTER, ("character", "group")),
            (asset_prompt.PROMPT_BATCH_SCENE_PROP, ("scene", "prop")),
        ):
            selected = [item for item in targets if item["kind"] in kinds]
            size = asset_prompt.PROMPT_BATCH_CHUNK_SIZE
            for start in range(0, len(selected), size):
                items = selected[start:start + size]
                batches.append({
                    "batch": batch_key, "items": items,
                    "messages": asset_prompt.build_messages(target_dir, chapter, batch_key, items, data),
                })
    for batch in batches:
        batch["chars"] = sum(len(str(message.get("content") or "")) for message in batch["messages"])
    messages = batches[0]["messages"] if batches else []
    return {
        "ok": True,
        "stage": stage,
        "chapter": chapter,
        "messages": messages,
        "batches": batches,
        "batch_total": len(batches),
        "chars": {
            "system": len(str(messages[0].get("content") or "")) if messages else 0,
            "user": len(str(messages[1].get("content") or "")) if len(messages) > 1 else 0,
            "total": sum(batch["chars"] for batch in batches),
        },
        "source_chars": len(source_text) + len(script_text),
        "source_included_chars": len(source_text) + len(script_text),
        "source_truncated": False,
        "notes": [],
    }


@router.post("/api/assets/prompts/import")
async def import_asset_prompts(req: ImportAssetPromptRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    rows = asset_prompt.parse_jsonl(req.raw or "")
    if not rows:
        raise HTTPException(status_code=422, detail={
            "code": "asset.import.empty", "message": "没有解析到合法 JSONL 对象",
        })
    data = asset_list._project_registry(target_dir)
    counts, notes = asset_prompt.import_rows(target_dir, req.chapter, data, rows)
    written = int(counts.get("ok") or 0)
    failed = int(counts.get("failed") or 0)
    if written:
        _sync_asset_projections(target_dir)
    return {
        "ok": written > 0 and failed == 0,
        "chapter": req.chapter,
        "written": written,
        "failed": failed,
        "notes": notes,
        "notes_count": len(notes),
    }


@router.post("/api/assets/generate-image", response_model=EnqueueResponse)
async def generate_asset_image(req: GenerateAssetImageRequest):
    """【生图轨道 A】校验付费确认后只入队 `asset_image` job；供应商调用与入库由 worker 执行。

    Fail-Before-Spend：参数校验与 Worker 存活检查都在 `confirm_gate.consume`
    之前——校验失败 / Worker 离线绝不核销一次性付费令牌。
    """
    target_dir = get_active_project_dir(req.project or req.drama)

    look_uid = str(req.look_uid or "").strip()
    if not look_uid or req.role is None:
        raise HTTPException(
            status_code=422,
            detail={"code": "asset.validation.failed", "message": "look_uid 与 role 为生图必填"},
        )

    ensure_worker_online()

    _record, why = confirm_gate.consume(
        req.confirm_token, "asset-image",
        {"code": req.code, "view": req.view}, target_dir)
    if _record is None:
        raise HTTPException(
            status_code=402,
            detail={"code": "confirm_required", "message": why,
                    "action": "先调 /api/paid/preview 预览并确认费用，再执行"},
        )

    project_dir = os.path.abspath(target_dir)
    registry = asset_store.load_registry(target_dir, strict=False)
    target_look = registry.looks.get(look_uid)
    target_identity = registry.identities.get(target_look.entity_id) if target_look else None
    prompt = str(req.prompt or "").strip()
    role = str(req.role)
    look_uid = req.look_uid or ""
    payload = {
        "handler": "asset_image",
        "project_dir": project_dir,
        "look_uid": look_uid,
        "role": role,
        "prompt": prompt,
        "prompt_sha": req.prompt_sha,
        "model": req.model,
        "attempt": int(req.attempt),
        "provider_policy": req.provider_policy,
    }
    # 静态 idempotency_key（project|look|role|prompt_sha|model|attempt）会跨终态锁死
    # 同一造型的重抽：任务完成后哈希不变，再点「重抽」永远附着旧行。
    # 同次提交幂等改由 client_request_id 承担；同造型并行的去重由
    # active_dedupe_key 在 queued/running 期负责，任务到终态即释放，可立即重抽。
    job = create_job(
        job_type="asset_image",
        project=os.path.basename(project_dir),
        payload=payload,
        client_request_id=req.client_request_id,
        message=f"资产生图: {look_uid}" if role == asset_prompt.hero_role_for_kind(
            target_identity.kind if target_identity else "character"
        ) else f"资产生图: {look_uid} ({role})",
        max_attempts=1,
        kind="image",
        active_dedupe_key=f"asset_image:{os.path.basename(project_dir)}:{look_uid}:{role}",
    )
    return {"ok": True, "job": job, "job_id": job["id"], "events_url": events_url(job["id"])}


@router.post("/api/assets/upload", response_model=AssetMediaItemResponse)
@router.post("/api/assets/upload-replace", response_model=AssetMediaItemResponse)
async def upload_asset_image(
    file: UploadFile = File(...),
    look_uid: str = Form(...),
    role: MediaRole = Form(...),
    provider_policy: str = Form("unknown"),
    project: Optional[str] = Form(None),
    drama: Optional[str] = Form(None),
    frame_key: Optional[str] = Form(None),
):
    """【生图轨道 B】用户直接上传参考图，统一经 `asset_media.ingest` 内容寻址入库。"""
    target_dir = get_active_project_dir(project or drama)
    data = await file.read()
    if not data:
        raise HTTPException(
            status_code=400,
            detail={"code": "asset.media.empty", "message": "上传的文件内容为空"},
        )
    try:
        frame_key_value = json.loads(frame_key) if frame_key else None
        row = asset_media.ingest(
            target_dir,
            data,
            look_uid,
            role,
            frame_key=frame_key_value,
            provider_policy=provider_policy,
            provider="upload",
            actor="api",
        )
    except Exception as exc:
        raise _translate_media_error(exc) from exc
    return _media_item_response(target_dir, look_uid, role, str(row["media_id"]))


@router.post("/api/assets/review", response_model=AssetMediaItemResponse)
async def review_asset_media(req: ReviewAssetMediaRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    try:
        row = asset_media.review(
            target_dir,
            req.look_uid,
            req.media_id,
            req.decision,
            role=req.role,
            expected_sha256=req.expected_sha256,
            expected_media_revision=req.expected_media_revision,
            expected_registry_revision=req.expected_registry_revision,
            reason=req.reason,
            actor="api",
        )
    except Exception as exc:
        raise _translate_media_error(exc) from exc
    return _media_item_response(target_dir, req.look_uid, str(row.get("role") or req.role or ""), req.media_id)


@router.post("/api/assets/set-hero", response_model=AssetMediaItemResponse)
async def set_asset_hero(req: SetAssetHeroRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    try:
        row = asset_media.set_hero(
            target_dir,
            req.look_uid,
            req.media_id,
            expected_media_revision=req.expected_media_revision,
            actor="api",
        )
    except Exception as exc:
        raise _translate_media_error(exc) from exc
    return _media_item_response(target_dir, req.look_uid, str(row.get("role") or ""), req.media_id)


@router.get("/api/assets/check")
async def check_asset_media(
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    try:
        return asset_media.check(target_dir)
    except Exception as exc:
        raise _translate_media_error(exc) from exc


@router.get("/api/assets/gc-report")
async def asset_gc_report(
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    try:
        return asset_media.gc_report(target_dir)
    except Exception as exc:
        raise _translate_media_error(exc) from exc


@router.post("/api/assets/gc")
async def asset_gc(req: AssetGcRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    try:
        return asset_media.gc(
            target_dir,
            confirm=req.confirm,
            include_orphans=req.include_orphans,
            actor="api",
        )
    except Exception as exc:
        raise _translate_media_error(exc) from exc


@router.post("/api/assets/repair")
async def repair_asset_media(req: AssetRepairRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    try:
        return asset_media.repair(target_dir, dry_run=req.dry_run, actor="api")
    except Exception as exc:
        raise _translate_media_error(exc) from exc


@router.post("/api/assets/merge-cast")
async def merge_cast_media(req: MergeCastRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    try:
        return asset_ops.apply_merge_cast(
            target_dir,
            req.merge_id,
            target_look_uids=req.target_look_uids or None,
            actor="api",
        )
    except Exception as exc:
        raise _translate_media_error(exc) from exc


@router.post("/api/assets/split")
async def split_asset_media(req: SplitAssetRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    try:
        revision = asset_store.load_registry(target_dir, strict=True).revision
        # 空 plan_hash 时在 API 侧确定性生成：既保证同参数重复提交幂等，
        # 也不依赖 core 内部的哈希实现。
        plan_hash = str(req.plan_hash or "").strip() or "sha256:" + hashlib.sha256(
            json.dumps(
                {
                    "source": req.source_entity_id,
                    "new_canonical": req.new_canonical,
                    "look_uids": list(req.clone_look_uids),
                    "expected_revision": revision,
                },
                ensure_ascii=False,
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        return asset_ops.apply_split(
            target_dir,
            revision,
            req.source_entity_id,
            req.new_canonical,
            req.clone_look_uids,
            plan_hash=plan_hash,
            actor="api",
        )
    except Exception as exc:
        raise _translate_media_error(exc) from exc


@router.post("/api/assets/generate-prompt", deprecated=True)
async def generate_asset_prompt(req: GenerateAssetPromptRequest):
    """【deprecated 旧同步路由】前端已改走任务总线；保留兼容旧调用方，不再演进。

    前端工作台没有任何调用方（生图走 /api/assets/generate-image durable job），
    也无测试依赖其同步返回。请求内大模型调用缺少 durable 任务的可取消语义，
    新功能一律不要接入这里。
    """
    target_dir = get_active_project_dir(req.project or req.drama)
    router_inst = ProviderRouter(project_dir=target_dir)
    target_model = router_inst.cfg.models.text or router_inst.cfg.model or "spark-x2.6"
    drama_key = os.path.basename(target_dir)

    try:
        from server.core.prompt_registry import prompt_registry
        ex = prompt_registry.render_prompt_ex(
            "asset_image_prompt",
            {
                "asset_code": req.code or "",
                "asset_name": req.name or "",
                "asset_kind": req.kind or "character",
                "asset_desc": card_text(target_dir, req.code or "", req.name or "", req.kind or "character"),
                "asset_spec": spec_for(req.kind or "character"),
            },
            project_dir=target_dir,
            target="asset_prompt",
            signals=[],
        )
        sys_prompt, user_prompt = ex["system"], ex["user"]
    except Exception:
        sys_prompt = "你是一位精通 Stable Diffusion / FLUX.1 生图提示词的艺术家。请输出高质量的英文提示词，不要有多余闲聊。"
        user_prompt = f"请为资产【{req.code or ''} {req.name or ''}】（类型: {req.kind}）生成生图提示词。要求体现次世代 CG 质感，五官分明，服饰考究。"

    async with task_manager.track_context(
        job_type="asset_prompt",
        title=f"资产提示词生成: {req.code}",
        detail=f"剧目: {drama_key} | 模型: {target_model}",
        project=req.project or drama_key,
        kind="llm",
        model=target_model,
        payload={
            "stage": "assets",
            "project": req.project or drama_key,
            "code": req.code,
        },
    ) as task_ctx:
        try:
            from server.core import studio_rules
            studio_rules.record_prompt(target_dir, int(getattr(req, "chapter", 1) or 1), "assets", "consistency",
                                       "asset_prompt", sys_prompt, signals=[],
                                       job_id=task_ctx.job_id)
        except Exception as exc:
            logger.warning("rule_usage 记录失败（不阻断资产生成）: %s", exc)
        await task_ctx.report_progress(0.2, f"大模型正在构思 {req.code} 视觉特征提示词...")
        try:
            def _validate_asset_prompt_text(raw_text: str) -> Tuple[bool, List[str]]:
                """既有 validate_asset_prompt 的通过/失败作为 validator 判定，问题文案回喂重试。"""
                candidate = asset_prompt.plain_prompt_text(raw_text)
                validation = validate_asset_prompt(
                    target_dir, req.code or "", req.name or "", req.kind or "character", candidate
                )
                _validate_asset_prompt_text.validation = validation
                if not validation["ok"]:
                    errors = [f"缺少 {field}" for field in validation["missing"]]
                    return False, errors or ["提示词校验未通过"]
                return True, []
            _validate_asset_prompt_text.validation = None

            agent = build_text_agent(router_inst.cfg, max_tokens=8000,
                                     validate_fn=_validate_asset_prompt_text,
                                     trace_stage="asset_prompt")
            await run_agent_text(agent, sys_prompt, user_prompt)
            validation = _validate_asset_prompt_text.validation
            prompt_text = validation["text"]
            await task_ctx.report_progress(1.0, f"资产 {req.code} 提示词已生成")
            task_ctx.set_result({"code": req.code, "chars": len(prompt_text)})
            return {
                "ok": True,
                "code": req.code,
                "prompt": prompt_text,
                "master_prompt": prompt_text,
                "four_panel_prompt": "",
                "prompt_master": prompt_text,
                "prompt_4panel": "",
                "validation": validation,
                "message": "提示词生成成功",
            }
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"生成提示词失败: {e}")


@router.post("/api/assets/update_prompt")
async def update_asset_prompt(req: UpdateAssetPromptRequest):
    """把生成正文 upsert 到 `## 角色：X` 里的提示词小节（不再追加 `### CHR-`）。"""
    target_dir = get_active_project_dir(req.project or req.drama)
    info = _asset_kind_and_name(target_dir, req.code)
    kind = (req.kind or info.get("kind")
            or ("scene" if req.code.upper().startswith("SCN") else
                "prop" if req.code.upper().startswith(("PRP", "PROP")) else "character")).lower()
    name = req.name or info.get("name") or req.code
    body = (req.prompt or req.master_prompt or req.four_panel_prompt or
            req.character_spec_prompt or "").strip()
    if not body:
        raise HTTPException(status_code=422, detail={
            "code": "asset.empty_prompt", "message": "提示词正文为空，没有写入任何内容",
            "fields": ["prompt"],
        })

    if req.role and req.role not in asset_media.ROLE_ALLOWED_BY_KIND.get(kind, frozenset()):
        raise HTTPException(status_code=422, detail={
            "code": "asset.validation.failed",
            "message": f"role={req.role} 不适用于 kind={kind}",
        })
    hero_role = asset_prompt.hero_role_for_kind(kind)
    is_hero = req.role is None or req.role == hero_role
    validation = validate_asset_prompt(target_dir, req.code, name, kind, body)
    missing = [f for f in validation["needs_input"] if f not in set(req.force_fields or [])]
    if is_hero and missing:
        raise HTTPException(status_code=422, detail={
            "code": "asset.needs_input",
            "message": "这些字段必须来自原文/资产卡，不能用生成内容替代",
            "fields": missing,
            "validation": validation,
        })

    try:
        result = asset_prompt.write_prompt_section(
            target_dir, kind, name, req.code, validation["text"], role=req.role, look_uid=req.look_uid
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    _sync_asset_projections(target_dir)
    return {
        "ok": True,
        "code": req.code,
        "kind": kind,
        "name": name,
        "role": req.role or hero_role,
        "look_uid": req.look_uid,
        "file": os.path.relpath(result["path"], target_dir).replace("\\", "/"),
        "upsert": {
            "created_block": result["created_block"],
            "replaced_section": result["replaced_section"],
            "before_hash": result["before_hash"],
            "after_hash": result["after_hash"],
        },
        "validation": validation,
        "message": "提示词保存成功",
    }
