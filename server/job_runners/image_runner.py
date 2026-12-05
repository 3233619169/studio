# -*- coding: utf-8 -*-
"""Asset image runner: provider call + ``asset_media.ingest`` single write path.

The heavy work was already in ``server/worker.py``; this module only adds the
durable event contract (progress frames + one terminal ``done`` carrying the
media entry) so the gallery can show "generating" instead of a fake success.
"""

from __future__ import annotations

import base64
import logging
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

from server.job_runners.base import JobContext, register_handler

logger = logging.getLogger("studio.runner.asset_image")


def _resolve_prompt_from_registry(project_dir: str, look_uid: str, role: str) -> Tuple[str, str, str]:
    from studio_core import asset_prompt, asset_store

    reg = asset_store.load_registry(project_dir, strict=False)
    lk = reg.looks.get(look_uid)
    ident = reg.identities.get(lk.entity_id) if lk else None
    kind = ident.kind if ident else "character"
    base_code = ident.base_code if ident else ""
    prompt = asset_prompt.resolve_view_prompt(
        reg, base_code, look_uid=look_uid, role=role, project=project_dir,
    )
    return kind, prompt, asset_prompt.target_image_size_for_role(kind, role)


def _best_reference_data_uri(
    project_dir: str,
    idx: Dict[str, Any],
    look_uid: Optional[str],
    role: str,
) -> Optional[str]:
    if not look_uid:
        return None
    entries = idx.get(look_uid, {}).get(role, [])
    candidates = sorted(
        entries,
        key=lambda entry: (
            0 if entry.get("is_hero") and entry.get("status") == "approved" and entry.get("integrity") == "ok"
            else 1 if entry.get("status") == "approved" and entry.get("integrity") == "ok"
            else 2 if entry.get("status") != "rejected" and entry.get("integrity") == "ok"
            else 3
        ),
    )
    for entry in candidates:
        if entry.get("status") == "rejected" or entry.get("integrity") != "ok":
            continue
        file_rel = str(entry.get("file") or "").replace("\\", "/").lstrip("/")
        ext = os.path.splitext(file_rel)[1].lower().lstrip(".")
        if ext == "jpeg":
            ext = "jpg"
        if ext not in ("png", "jpg", "webp"):
            continue
        file_path = os.path.join(project_dir, file_rel.replace("/", os.sep))
        if not os.path.isfile(file_path):
            continue
        with open(file_path, "rb") as fh:
            data = fh.read()
        return f"data:image/{ext};base64,{base64.b64encode(data).decode('ascii')}"
    return None


def _first_reference_data_uri(
    project_dir: str,
    idx: Dict[str, Any],
    look_uids: Sequence[Optional[str]],
    role: str,
) -> Optional[str]:
    seen: set[str] = set()
    for look_uid in look_uids:
        if not look_uid or look_uid in seen:
            continue
        seen.add(look_uid)
        uri = _best_reference_data_uri(project_dir, idx, look_uid, role)
        if uri:
            return uri
    return None


def _dedup_uris(uris: Sequence[Optional[str]]) -> List[str]:
    out: List[str] = []
    for uri in uris:
        if uri and uri not in out:
            out.append(uri)
    return out


def _resolve_reference_data_uris(project_dir: str, look_uid: str, role: str, kind: str) -> List[str]:
    from studio_core import asset_media, asset_prompt, asset_store

    reg = asset_store.load_registry(project_dir, strict=False)
    idx = asset_media.index(project_dir)
    lk = reg.looks.get(look_uid)
    if not lk:
        return []
    hero_role = asset_prompt.hero_role_for_kind(kind)

    costume_uris: List[str] = []
    costume_uid = getattr(lk, "costume_look_uid", None)
    if kind == "character" and costume_uid:
        if role == "back":
            cos_uri = _best_reference_data_uri(project_dir, idx, costume_uid, "back") or _best_reference_data_uri(
                project_dir, idx, costume_uid, "appearance"
            )
        else:
            cos_uri = _best_reference_data_uri(project_dir, idx, costume_uid, "appearance")
        if cos_uri:
            costume_uris.append(cos_uri)
        else:
            logger.info(
                "角色造型 %s 绑定了制式服饰 %s，但该服饰尚无可用母图，本次仅用文本约束生成",
                look_uid,
                costume_uid,
            )

    if kind == "character" and role in ("back", "side"):
        # 全身衍生视角统一双参考：半身母图锁脸，正面全身锁服制/衣摆/鞋履。
        # 半身图没有下半身，单参考时模型只能编造裤装与鞋——与 back 同源的信息量缺口。
        appearance = _first_reference_data_uri(
            project_dir, idx, [look_uid, lk.face_ref_uid, lk.parent_uid], "appearance",
        )
        full_body = _first_reference_data_uri(
            project_dir, idx, [look_uid, lk.parent_uid], "full_body_proportion",
        )
        if not appearance or not full_body:
            return [uri for uri in (appearance, full_body) if uri]
        return _dedup_uris([appearance, full_body, *costume_uris])

    if kind == "character" and role == "full_body_proportion" and lk.variant_type != "base":
        appearance = _first_reference_data_uri(
            project_dir, idx, [look_uid, lk.face_ref_uid], "appearance",
        )
        parent_full_body = _first_reference_data_uri(
            project_dir, idx, [lk.parent_uid], "full_body_proportion",
        )
        if not appearance and not parent_full_body:
            return []
        return _dedup_uris([appearance, parent_full_body, *costume_uris])

    if role == hero_role:
        if lk.variant_type == "base":
            return list(costume_uris)
        uri = _first_reference_data_uri(
            project_dir, idx, [lk.face_ref_uid, lk.parent_uid], hero_role,
        )
        if not uri:
            return []
        return _dedup_uris([uri, *costume_uris])

    uri = _first_reference_data_uri(
        project_dir, idx, [look_uid, lk.face_ref_uid, lk.parent_uid], hero_role,
    )
    if not uri:
        return []
    return _dedup_uris([uri, *costume_uris])


@register_handler("asset_image")
async def run_asset_image(ctx: JobContext) -> Dict[str, Any]:
    from server.core.provider_router import ProviderRouter
    from studio_core import asset_media, asset_prompt, asset_store
    from studio_core.contracts import AssetMediaItemResponse

    payload = ctx.payload
    project_dir = str(payload.get("project_dir") or "")
    look_uid = str(payload.get("look_uid") or "")
    role = str(payload.get("role") or "")
    if not project_dir or not look_uid or not role:
        return ctx.fail(
            "asset_image payload 缺少 project_dir / look_uid / role",
            stage="asset_image",
        )

    kind, resolved_prompt, target_size = _resolve_prompt_from_registry(project_dir, look_uid, role)
    prompt = str(payload.get("prompt") or "").strip() or resolved_prompt
    if not prompt:
        return ctx.fail(
            "生图提示词为空，请先建立主母图或保存当前视角提示词",
            stage="asset_image", look_uid=look_uid, role=role,
        )
    model = str(payload.get("model") or "")
    reg = asset_store.load_registry(project_dir, strict=False)
    lk = reg.looks.get(look_uid)
    ident = reg.identities.get(lk.entity_id) if lk is not None else None
    if asset_prompt._TEMPLATE_META_LEAK_RE.search(prompt):
        label = f"{ident.base_code} {ident.canonical_name}" if ident is not None else look_uid
        return ctx.fail(
            f"{label} 的 {role} 提示词仍含模板指导语或占位符，已拦截生图请求",
            stage="asset_image", look_uid=look_uid, role=role,
        )
    is_derived = (role != asset_prompt.hero_role_for_kind(kind)) or (
        lk is not None and lk.variant_type != "base"
    )
    ref_uris = _resolve_reference_data_uris(project_dir, look_uid, role, kind)
    if kind == "character" and role in ("back", "side") and len(ref_uris) < 2:
        return ctx.fail(
            f"生成全身衍生视角（{role}）前需同时存在「母图 · 半身锁脸（appearance）」与「全身正面（full_body_proportion）」，"
            "防止服化道正反穿帮；请先补齐全身正面或外部手工图生图上传",
            stage="asset_image", look_uid=look_uid, role=role,
        )
    if is_derived and not ref_uris:
        return ctx.fail(
            f"生成衍生视角/变体造型（{role}）前需先存在可用的母图参考；请先生成或上传主母图，"
            "或直接在外部完成图生图后上传至当前视角槽位",
            stage="asset_image", look_uid=look_uid, role=role,
        )

    ctx.progress(0.1, "正在调用生图模型渲染视觉形象", stage="asset_image", look_uid=look_uid, role=role)
    router_inst = ProviderRouter(project_dir=project_dir)
    call_key = ctx.next_call_key("image", "asset_image", f"{look_uid}:{role}")
    async with ctx.external_call(call_key):
        if ref_uris:
            image = await router_inst.generate_image(
                prompt=prompt, size=target_size, model=model or None, reference_images=ref_uris,
            )
        else:
            image = await router_inst.generate_image(
                prompt=prompt, size=target_size, model=model or None,
            )

    ctx.progress(0.8, "正在入库媒体文件", stage="asset_image", look_uid=look_uid, role=role)
    row = asset_media.ingest(
        project_dir,
        image,
        look_uid,
        role,
        provider_policy=str(payload.get("provider_policy") or "unknown"),
        aspect_ratio=asset_prompt.aspect_ratio_for_size(target_size),
        provider="provider",
        model=model,
        prompt=prompt,
        provenance_request_id=ctx.job_id,
        actor="worker",
        auto_approve=True,
    )
    entry = next(
        (
            e
            for e in (asset_media.index(project_dir).get(look_uid) or {}).get(role) or []
            if e.get("media_id") == row.get("media_id")
        ),
        None,
    )
    data = dict(entry or row)
    data.update({"look_uid": look_uid, "role": role})
    fields = AssetMediaItemResponse.model_fields
    media = AssetMediaItemResponse.model_validate(
        {key: data.get(key) for key in fields if key in data}
    ).model_dump(mode="json")
    result = {"ok": True, "media": media, "job_id": ctx.job_id, "look_uid": look_uid, "role": role}
    ctx.progress(1.0, "视觉形象已生成并入库", stage="asset_image", look_uid=look_uid, role=role)
    return ctx.finish(result, result=result)
