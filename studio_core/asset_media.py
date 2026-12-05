#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""studio_core/asset_media.py — 媒体对象、ref_manifest v2 与 ref_plan 唯一真源。

Phase 1A 先提供唯一读入口 (`index` / `exists` / `get` / `video_ready` / `qa_digest`)；
Phase 2 Task 3.1/3.2 在同文件补齐 `ingest` / `review` / `set_hero` / `clone_pointers` /
`invalidate_for_cast_change` / `check` / `repair` / `gc_report` / `gc` / `build_ref_plan`。

依赖边界：禁止 import `asset_store` / `asset_timeline` / `asset_render` / `asset_validate`。
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Literal, Optional, Sequence, Tuple

from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError

from studio_core import fsio
from studio_core.contracts import (
    Finding,
    FrameKey,
    LookMedia,
    MediaEntry,
    MediaRole,
    OrphanMedia,
    ProviderPolicy,
    RefManifest,
    RefNeeds,
    RefPlan,
    RefSlotModel,
)

MANIFEST_REL = os.path.join("assets", "ref_manifest.json")
OBJECTS_REL = os.path.join("assets", "objects")
EVENTS_REL = os.path.join("assets", "media_events.jsonl")
PROVENANCE_REL = os.path.join("assets", "asset_provenance.json")

_SHA64_RE = re.compile(r"^[0-9a-f]{64}$")
ALLOWED_IMAGE_EXT = ("png", "jpg", "jpeg", "webp", "bmp", "tiff", "gif")
FORMAT_TO_EXT: Dict[str, str] = {
    "PNG": "png",
    "JPEG": "jpg",
    "WEBP": "webp",
    "BMP": "bmp",
    "TIFF": "tiff",
    "GIF": "gif",
}
DHASH_WARN_THRESHOLD = 18
VALID_PROVIDER_POLICIES = frozenset(
    ("unknown", "anime", "real_face_authorized", "real_face_unauthorized", "trusted_model_output")
)


class AssetMediaError(ValueError):
    """媒体域不变量错误（HTTP 422）。"""

    def __init__(
        self,
        message: str,
        findings: Optional[List[Dict[str, Any]]] = None,
        code: str = "asset.media.invalid",
    ):
        super().__init__(message)
        self.code = code
        self.findings = findings or [{"code": code, "level": "FAIL", "message": message}]


class AssetMediaRevisionConflict(RuntimeError):
    """媒体审图 / hero CAS 冲突（HTTP 409）。"""

    def __init__(self, message: str, code: str = "asset.media.revision_conflict"):
        super().__init__(message)
        self.code = code

HERO_ROLES = frozenset(("appearance", "location", "prop_form", "crowd_uniform"))
SLOT_ELIGIBLE_DEFAULT: Dict[str, bool] = {
    "appearance": True,
    "state_view": True,
    "location": True,
    "location_reverse": True,
    "location_high": True,
    "full_body_proportion": True,
    "three_quarter": True,
    "back": True,
    "side": True,
    "detail": True,
    "prop_form": True,
    "crowd_uniform": True,
    "first_frame": True,
    "last_frame": True,
    "master_sheet": False,
}
ROLE_ALLOWED_BY_KIND: Dict[str, frozenset[str]] = {
    "character": frozenset(
        (
            "appearance",
            "state_view",
            "full_body_proportion",
            "three_quarter",
            "back",
            "side",
            "first_frame",
            "last_frame",
            "master_sheet",
        )
    ),
    "scene": frozenset(("location", "location_reverse", "location_high", "first_frame", "last_frame", "master_sheet")),
    "prop": frozenset(("prop_form", "first_frame", "last_frame", "master_sheet")),
    "group": frozenset(("crowd_uniform", "state_view", "first_frame", "last_frame", "master_sheet")),
    "costume": frozenset(("appearance", "back", "detail", "state_view", "first_frame", "last_frame", "master_sheet")),
    "voice": frozenset(),
}


def manifest_path(project: str) -> str:
    return os.path.join(str(project or ""), MANIFEST_REL)


def objects_dir(project: str) -> str:
    return os.path.join(str(project or ""), OBJECTS_REL)


def objects_rel_path(sha: str, ext: str = "png") -> str:
    norm_sha = str(sha or "").lower().removeprefix("sha256:")
    if not _SHA64_RE.fullmatch(norm_sha):
        raise AssetMediaError(f"非法 sha256: {sha}", code="asset.media.sha_invalid")
    norm_ext = str(ext or "png").lower().lstrip(".")
    if norm_ext not in ALLOWED_IMAGE_EXT:
        raise AssetMediaError(f"不支持的图片格式: {ext}", code="asset.media.format_invalid")
    return f"assets/objects/{norm_sha}.{norm_ext}"


def objects_path(project: str, sha: str, ext: str = "png") -> str:
    rel = objects_rel_path(sha, ext)
    return os.path.join(str(project or ""), rel.replace("/", os.sep))


def load_manifest_v2(project: str) -> RefManifest:
    """读取 v2 ref_manifest JSON；缺失或 v1 未迁移时返回空 RefManifest。"""
    raw = fsio.read_json(manifest_path(project), default=None)
    if not isinstance(raw, dict):
        return RefManifest()
    if raw.get("schema_version") != 2:
        return RefManifest()
    try:
        return RefManifest.model_validate(raw)
    except ValidationError:
        return RefManifest()


def _verify_object_integrity(project: str, entry: MediaEntry) -> str:
    if entry.integrity == "orphaned":
        return "orphaned"
    rel = str(entry.file or "").replace("\\", "/").lstrip("/")
    if not rel:
        return "missing"
    abs_path = os.path.join(str(project or ""), rel.replace("/", os.sep))
    if not os.path.isfile(abs_path):
        return "missing"
    return entry.integrity


def index(project: str) -> Dict[str, Dict[MediaRole, List[Dict[str, Any]]]]:
    """唯一媒体读入口：`{look_uid: {role: [entry_dict...]}}`（不解析别名）。"""
    mf = load_manifest_v2(project)
    out: Dict[str, Dict[MediaRole, List[Dict[str, Any]]]] = {}
    for look_uid, look_media in mf.looks.items():
        role_map: Dict[MediaRole, List[Dict[str, Any]]] = {}
        hero_id = look_media.hero_media_id
        for role, entries in look_media.roles.items():
            rows: List[Dict[str, Any]] = []
            for entry in entries:
                effective_integrity = _verify_object_integrity(project, entry)
                is_hero = bool(hero_id and entry.media_id == hero_id and role in HERO_ROLES)
                is_ready = bool(
                    entry.status == "approved"
                    and effective_integrity == "ok"
                    and (is_hero or role not in HERO_ROLES)
                    and entry.slot_eligible
                )
                d = entry.model_dump()
                d["integrity"] = effective_integrity
                d["is_hero"] = is_hero
                d["video_ready"] = (
                    bool(is_hero and entry.status == "approved" and effective_integrity == "ok")
                    if role in HERO_ROLES
                    else is_ready
                )
                rows.append(d)
            if rows:
                role_map[role] = rows
        if role_map or hero_id:
            out[look_uid] = role_map
    return out


def exists(
    project: str,
    look_uid: str,
    role: MediaRole,
    frame_key: Optional[FrameKey | Dict[str, Any]] = None,
) -> bool:
    return get(project, look_uid, role, frame_key=frame_key) is not None


def get(
    project: str,
    look_uid: str,
    role: MediaRole,
    frame_key: Optional[FrameKey | Dict[str, Any]] = None,
    *,
    media_index: Optional[Dict[str, Dict[MediaRole, List[Dict[str, Any]]]]] = None,
) -> Optional[Dict[str, Any]]:
    """按 `look_uid + role`（及可选 `frame_key`）取当前最佳可用条目（approved > latest）。"""
    idx = media_index if media_index is not None else index(project)
    entries = (idx.get(look_uid) or {}).get(role) or []
    if frame_key is not None:
        fk = frame_key.model_dump() if isinstance(frame_key, FrameKey) else dict(frame_key)
        entries = [
            e
            for e in entries
            if e.get("frame_key") == {"chapter": int(fk["chapter"]), "segment": int(fk["segment"]), "kind": fk["kind"]}
        ]
    if not entries:
        return None
    approved = [e for e in entries if e.get("status") == "approved" and e.get("integrity") == "ok"]
    if approved:
        hero = next((e for e in approved if e.get("is_hero")), None)
        return hero or approved[-1]
    return entries[-1]


def video_ready(
    project: str,
    look_uid: str,
    *,
    media_index: Optional[Dict[str, Dict[MediaRole, List[Dict[str, Any]]]]] = None,
) -> bool:
    """§3.5 唯一 `video_ready` 定义：hero_media_id 非空且对应 entry approved + ok。"""
    mf = load_manifest_v2(project)
    lm = mf.looks.get(look_uid)
    if not lm or not lm.hero_media_id:
        return False
    idx = media_index if media_index is not None else index(project)
    role_map = idx.get(look_uid) or {}
    for role in HERO_ROLES:
        for e in role_map.get(role) or []:
            if e.get("media_id") == lm.hero_media_id:
                return e.get("status") == "approved" and e.get("integrity") == "ok"
    return False


def qa_digest(
    project: str,
    look_uids: Optional[List[str]] = None,
    *,
    media_index: Optional[Dict[str, Dict[MediaRole, List[Dict[str, Any]]]]] = None,
) -> List[Dict[str, Any]]:
    """收集 `master_sheet` / `slot_eligible=false` 与最新 AR5 感知比对摘要（不进 asset_deps 编译闭包）。"""
    idx = media_index if media_index is not None else index(project)
    target_uids = sorted(look_uids) if look_uids is not None else sorted(idx.keys())
    target_set = set(target_uids) if look_uids is not None else None
    out: List[Dict[str, Any]] = []
    for uid in target_uids:
        role_map = idx.get(uid) or {}
        for role, entries in sorted(role_map.items()):
            for e in entries:
                if role == "master_sheet" or not e.get("slot_eligible", True):
                    out.append(
                        {
                            "look_uid": uid,
                            "role": role,
                            "media_id": e.get("media_id"),
                            "sha256": e.get("sha256"),
                            "status": e.get("status"),
                        }
                    )
    latest_perceptual: Dict[str, Dict[str, Any]] = {}
    for ev in _read_media_events(project):
        if ev.get("type") != "media.review":
            continue
        payload = ev.get("payload") or {}
        uid = str(payload.get("look_uid") or "")
        perc = payload.get("perceptual")
        if not uid or not isinstance(perc, dict):
            continue
        if target_set is not None and uid not in target_set:
            continue
        latest_perceptual[uid] = {
            "kind": "perceptual",
            "look_uid": uid,
            "role": "appearance",
            "media_id": perc.get("media_id"),
            "dhash": perc.get("dhash"),
            "base_dhash": perc.get("base_dhash"),
            "distance": perc.get("distance"),
            "warn": bool(perc.get("warn")),
        }
    for uid in sorted(latest_perceptual):
        out.append(latest_perceptual[uid])
    return out


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def save_manifest_v2(project: str, manifest: RefManifest) -> None:
    """仅用于在已持 `media` 锁时原子写回 v2 ref_manifest JSON。"""
    fsio.atomic_json(manifest_path(project), manifest.model_dump(mode="json"))


def _events_path(project: str) -> str:
    return os.path.join(str(project or ""), EVENTS_REL)


def _read_media_events(project: str) -> List[Dict[str, Any]]:
    path = _events_path(project)
    if not os.path.isfile(path):
        return []
    out: List[Dict[str, Any]] = []
    for ln in fsio.read_text(path, default="").splitlines():
        s = ln.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                out.append(obj)
        except ValueError:
            continue
    return out


def _append_media_event(project: str, event_type: str, payload: Dict[str, Any], *, actor: str = "ops") -> None:
    path = _events_path(project)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    rec = {
        "event_id": f"MEV-{uuid.uuid4().hex[:12]}",
        "at": _now_iso(),
        "type": event_type,
        "payload": payload,
        "actor": actor,
    }
    line = json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n"
    existing = fsio.read_text(path, default="")
    fsio.write_atomic(path, existing + line)


def _record_ops_provenance(project: str, rows: List[Dict[str, Any]]) -> None:
    """在 `assets/asset_provenance.json` 记录 / 更新溯源条目（仅作媒体变更审计）。"""
    if not rows:
        return
    path = os.path.join(str(project or ""), PROVENANCE_REL)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = fsio.read_json(path, default=None)
    if not isinstance(data, dict):
        data = {"schema_version": "2.0", "artifacts": []}
    artifacts = data.setdefault("artifacts", [])
    by_req = {str(a.get("request_id") or ""): i for i, a in enumerate(artifacts) if isinstance(a, dict) and a.get("request_id")}
    for row in rows:
        req_id = str(row.get("request_id") or "")
        if req_id and req_id in by_req:
            idx = by_req[req_id]
            merged = dict(artifacts[idx])
            merged.update(row)
            artifacts[idx] = merged
        else:
            if req_id:
                by_req[req_id] = len(artifacts)
            artifacts.append(row)
    fsio.atomic_json(path, data, sort_keys=True)


def _existing_media_ids(mf: RefManifest) -> set[str]:
    seen: set[str] = set()
    for lm in mf.looks.values():
        for entries in lm.roles.values():
            for e in entries:
                if e.media_id:
                    seen.add(str(e.media_id))
    for orp in mf.orphans:
        if orp.media_id:
            seen.add(str(orp.media_id))
    return seen


def _next_media_seq(mf: RefManifest) -> int:
    max_seq = 0
    for mid in _existing_media_ids(mf):
        m = re.fullmatch(r"MED-(\d+)", mid)
        if m:
            max_seq = max(max_seq, int(m.group(1)))
    return max_seq + 1


def _alloc_media_id(mf: RefManifest, existing: Optional[set[str]] = None) -> str:
    seen = existing if existing is not None else _existing_media_ids(mf)
    seq = _next_media_seq(mf)
    while f"MED-{seq:06d}" in seen:
        seq += 1
    mid = f"MED-{seq:06d}"
    seen.add(mid)
    return mid


def clone_pointers(
    project: str,
    uid_map: Dict[str, str],
    *,
    idempotency_key: Optional[str] = None,
    actor: str = "ops",
) -> Dict[str, Any]:
    """在 media 锁内按 `uid_map: {src_uid: new_uid}` 克隆媒体指针（仅视觉 role、全 `needs_review`、无 hero）。

    每个 `(new_uid, role)` 生成新 `MED-`、强制 `version=1`、`supersedes=None`，
    `provenance` 写 `provider="clone"`。带 `idempotency_key` 时幂等。
    """
    with fsio.lock_file(project, "media"):
        if idempotency_key:
            for ev in reversed(_read_media_events(project)):
                if ev.get("type") == "media.clone" and (ev.get("payload") or {}).get("idempotency_key") == idempotency_key:
                    return {**(ev.get("payload") or {}), "idempotent": True}

        mf = load_manifest_v2(project)
        seq = _next_media_seq(mf)
        now_s = _now_iso()
        cloned_entries: List[Dict[str, str]] = []
        prov_rows: List[Dict[str, Any]] = []

        for src_uid, new_uid in uid_map.items():
            if not src_uid or not new_uid:
                continue
            src_lm = mf.looks.get(src_uid)
            if not src_lm or not src_lm.roles:
                mf.looks.setdefault(new_uid, LookMedia(hero_media_id=None, roles={}))
                continue
            if new_uid in mf.looks and mf.looks[new_uid].roles:
                # 已被前置幂等操作填充：不重复追加指针
                continue
            new_roles: Dict[MediaRole, List[MediaEntry]] = {}
            for role, entries in src_lm.roles.items():
                if not entries:
                    continue
                if role in ("first_frame", "last_frame"):
                    picks_by_fk: Dict[str, MediaEntry] = {}
                    for e in entries:
                        fk_k = (
                            f"{e.frame_key.chapter}:{e.frame_key.segment}:{e.frame_key.kind}"
                            if e.frame_key is not None
                            else ""
                        )
                        picks_by_fk[fk_k] = e
                    picks = list(picks_by_fk.values())
                else:
                    hero_entry = next((e for e in entries if e.media_id == src_lm.hero_media_id), None)
                    approved = [e for e in entries if e.status == "approved" and e.integrity == "ok"]
                    pick = hero_entry or (approved[-1] if approved else entries[-1])
                    picks = [pick]

                role_list: List[MediaEntry] = []
                for src_entry in picks:
                    new_mid = f"MED-{seq:06d}"
                    seq += 1
                    req_id = f"req_clone_{uuid.uuid4().hex[:12]}"
                    cloned_entry = MediaEntry(
                        media_id=new_mid,
                        object_id=src_entry.object_id,
                        version=1,
                        sha256=src_entry.sha256,
                        file=src_entry.file,
                        role=role,
                        ref_id=src_entry.ref_id,
                        slot_eligible=src_entry.slot_eligible,
                        aspect_ratio=src_entry.aspect_ratio,
                        status="needs_review",
                        integrity=src_entry.integrity,
                        supersedes=None,
                        frame_key=src_entry.frame_key.model_copy(deep=True) if src_entry.frame_key else None,
                        created_at=now_s,
                        reviewed_at=None,
                        provenance_request_id=req_id,
                        provider_policy=src_entry.provider_policy,
                    )
                    role_list.append(cloned_entry)
                    cloned_entries.append({"look_uid": new_uid, "role": role, "media_id": new_mid})
                    prov_rows.append(
                        {
                            "request_id": req_id,
                            "provider": "clone",
                            "model": "clone",
                            "look_uid": new_uid,
                            "source_look_uid": src_uid,
                            "role": role,
                            "media_id": new_mid,
                            "source_media_id": src_entry.media_id,
                            "status": "needs_review",
                            "created_at": now_s,
                        }
                    )
                if role_list:
                    new_roles[role] = role_list
            mf.looks[new_uid] = LookMedia(hero_media_id=None, roles=new_roles)

        if cloned_entries:
            mf.media_revision = int(mf.media_revision or 0) + 1
        save_manifest_v2(project, mf)
        _record_ops_provenance(project, prov_rows)
        payload: Dict[str, Any] = {
            "idempotency_key": idempotency_key,
            "uid_map": dict(uid_map),
            "cloned": cloned_entries,
            "media_revision": mf.media_revision,
        }
        _append_media_event(project, "media.clone", payload, actor=actor)
        return {**payload, "idempotent": False}


def invalidate_for_cast_change(
    project: str,
    look_uids: Sequence[str],
    *,
    merge_id: str = "",
    actor: str = "ops",
) -> Dict[str, Any]:
    """在 media 锁内对全部 `slot_eligible` role 置 `stale`、清 hero、`provenance` 写 `cast_invalidate`。"""
    target_uids = [str(u) for u in look_uids if str(u).strip()]
    with fsio.lock_file(project, "media"):
        if merge_id:
            for ev in reversed(_read_media_events(project)):
                if ev.get("type") == "media.cast_invalidate" and (ev.get("payload") or {}).get("merge_id") == merge_id:
                    return {**(ev.get("payload") or {}), "idempotent": True}

        mf = load_manifest_v2(project)
        now_s = _now_iso()
        invalidated: List[Dict[str, str]] = []
        prov_rows: List[Dict[str, Any]] = []
        all_eligible_roles = frozenset(r for r, ok in SLOT_ELIGIBLE_DEFAULT.items() if ok)

        for uid in target_uids:
            lm = mf.looks.get(uid)
            if not lm:
                continue
            lm.hero_media_id = None
            for role, entries in lm.roles.items():
                if role not in all_eligible_roles:
                    continue
                for entry in entries:
                    if not entry.slot_eligible:
                        continue
                    if entry.status != "stale":
                        entry.status = "stale"
                    req_id = f"req_cast_inv_{uuid.uuid4().hex[:12]}"
                    entry.provenance_request_id = req_id
                    invalidated.append({"look_uid": uid, "role": role, "media_id": entry.media_id})
                    prov_rows.append(
                        {
                            "request_id": req_id,
                            "provider": "cast_invalidate",
                            "model": "cast_invalidate",
                            "merge_id": merge_id,
                            "look_uid": uid,
                            "role": role,
                            "media_id": entry.media_id,
                            "status": "stale",
                            "created_at": now_s,
                        }
                    )

        mf.media_revision = int(mf.media_revision or 0) + 1
        save_manifest_v2(project, mf)
        _record_ops_provenance(project, prov_rows)
        payload: Dict[str, Any] = {
            "merge_id": merge_id,
            "look_uids": target_uids,
            "invalidated": invalidated,
            "media_revision": mf.media_revision,
        }
        _append_media_event(project, "media.cast_invalidate", payload, actor=actor)
        return {**payload, "idempotent": False}


# ─────────────── 唯一入库 / 审图 / hero / 修复 / 清理 (Task 3.1) ───────────────


def _load_registry_lazy(project: str, *, strict: bool = True) -> Any:
    from studio_core import asset_store

    return asset_store.load_registry(project, strict=strict)


def _check_not_migrating_lazy(project: str) -> None:
    from studio_core import asset_store

    asset_store._check_not_migrating(project)


def _finding_row(
    code: str,
    level: Literal["FAIL", "WARN", "INFO"],
    message: str,
    *,
    entity_id: Optional[str] = None,
    look_uid: Optional[str] = None,
    role: Optional[MediaRole] = None,
) -> Dict[str, Any]:
    return Finding(
        code=code,
        level=level,
        message=message,
        entity_id=entity_id,
        look_uid=look_uid,
        role=role,
    ).model_dump()


def _sniff_image(data: bytes) -> Tuple[str, int, int, str]:
    """校验图片字节并返回 `(ext, width, height, aspect_ratio)`。"""
    if not data:
        raise AssetMediaError("图片字节为空", code="asset.media.corrupt_image")
    try:
        with Image.open(io.BytesIO(data)) as im:
            fmt = str(im.format or "").upper()
            im.verify()
        with Image.open(io.BytesIO(data)) as im2:
            width, height = im2.size
            fmt2 = str(im2.format or fmt or "").upper()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise AssetMediaError(f"无法解析的图片内容: {exc}", code="asset.media.corrupt_image") from exc

    ext = FORMAT_TO_EXT.get(fmt2)
    if not ext or ext not in ALLOWED_IMAGE_EXT:
        raise AssetMediaError(f"不支持的图片格式: {fmt2 or 'unknown'}", code="asset.media.format_invalid")
    if width <= 0 or height <= 0:
        raise AssetMediaError("图片宽高非法", code="asset.media.corrupt_image")
    divisor = math.gcd(int(width), int(height)) or 1
    ratio = f"{int(width) // divisor}:{int(height) // divisor}"
    return ext, int(width), int(height), ratio


def _compute_dhash_hex(source: str | bytes) -> Optional[str]:
    """计算 8x8 横向梯度感知哈希（16 位 hex）；失败返回 None。"""
    try:
        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
        ctx = Image.open(io.BytesIO(source)) if isinstance(source, (bytes, bytearray)) else Image.open(source)
        with ctx as im:
            gray = im.convert("L").resize((9, 8), resample)
            pixels = list(gray.getdata())
        bits = 0
        for row in range(8):
            offset = row * 9
            for col in range(8):
                bits = (bits << 1) | (1 if pixels[offset + col] > pixels[offset + col + 1] else 0)
        return f"{bits:016x}"
    except Exception:
        return None


def _hamming_distance(h1: str, h2: str) -> int:
    return (int(h1, 16) ^ int(h2, 16)).bit_count()


def _validate_look_and_role(reg: Any, look_uid: str, role: str) -> Tuple[Any, Any]:
    look = (getattr(reg, "looks", None) or {}).get(look_uid)
    if not look:
        raise AssetMediaError(
            f"未知造型 look_uid: {look_uid}",
            findings=[_finding_row("asset.media.look_unknown", "FAIL", f"未知造型 look_uid: {look_uid}", look_uid=look_uid)],
            code="asset.media.look_unknown",
        )
    ident = (getattr(reg, "identities", None) or {}).get(look.entity_id)
    if not ident:
        raise AssetMediaError(
            f"造型 {look_uid} 所属实体不存在: {look.entity_id}",
            findings=[_finding_row("asset.media.look_unknown", "FAIL", f"造型所属实体不存在: {look.entity_id}", entity_id=look.entity_id, look_uid=look_uid)],
            code="asset.media.look_unknown",
        )
    allowed = ROLE_ALLOWED_BY_KIND.get(ident.kind, frozenset())
    if role not in SLOT_ELIGIBLE_DEFAULT or role not in allowed:
        raise AssetMediaError(
            f"role={role} 不适用于 kind={ident.kind}",
            findings=[
                _finding_row(
                    "asset.media.role_kind",
                    "FAIL",
                    f"role={role} 不适用于 kind={ident.kind}",
                    entity_id=ident.entity_id,
                    look_uid=look_uid,
                )
            ],
            code="asset.media.role_kind",
        )
    return look, ident


def _normalize_frame_key(
    role: str,
    frame_key: Optional[FrameKey | Dict[str, Any]],
    *,
    look_uid: str,
    entity_id: Optional[str] = None,
) -> Optional[FrameKey]:
    if role in ("first_frame", "last_frame"):
        if frame_key is None:
            raise AssetMediaError(
                f"role={role} 必须提供 frame_key",
                findings=[_finding_row("asset.media.frame_key", "FAIL", f"role={role} 必须提供 frame_key", entity_id=entity_id, look_uid=look_uid, role=role)],  # type: ignore[arg-type]
                code="asset.media.frame_key",
            )
        try:
            fk = frame_key if isinstance(frame_key, FrameKey) else FrameKey.model_validate(frame_key)
        except ValidationError as exc:
            raise AssetMediaError(
                f"frame_key 非法: {exc}",
                findings=[_finding_row("asset.media.frame_key", "FAIL", f"frame_key 非法: {exc}", entity_id=entity_id, look_uid=look_uid, role=role)],  # type: ignore[arg-type]
                code="asset.media.frame_key",
            ) from exc
        if fk.kind != role:
            raise AssetMediaError(
                f"frame_key.kind={fk.kind} 与 role={role} 不一致",
                findings=[_finding_row("asset.media.frame_key", "FAIL", f"frame_key.kind={fk.kind} 与 role={role} 不一致", entity_id=entity_id, look_uid=look_uid, role=role)],  # type: ignore[arg-type]
                code="asset.media.frame_key",
            )
        return fk
    if frame_key is not None:
        raise AssetMediaError(
            f"role={role} 不允许携带 frame_key",
            findings=[_finding_row("asset.media.frame_key", "FAIL", f"role={role} 不允许携带 frame_key", entity_id=entity_id, look_uid=look_uid, role=role)],  # type: ignore[arg-type]
            code="asset.media.frame_key",
        )
    return None


def _abs_from_rel(project: str, rel: str) -> str:
    norm = str(rel or "").replace("\\", "/").lstrip("/")
    return os.path.join(str(project or ""), norm.replace("/", os.sep))


def _file_sha256(abs_path: str) -> Optional[str]:
    if not abs_path or not os.path.isfile(abs_path):
        return None
    h = hashlib.sha256()
    with open(abs_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _normalize_sha_cmp(val: Optional[str]) -> str:
    return str(val or "").strip().lower().removeprefix("sha256:")


def ingest(
    project: str,
    data: bytes,
    look_uid: str,
    role: MediaRole,
    *,
    frame_key: Optional[FrameKey | Dict[str, Any]] = None,
    provider_policy: ProviderPolicy = "unknown",
    ref_id: str = "",
    slot_eligible: Optional[bool] = None,
    aspect_ratio: str = "",
    provenance_request_id: str = "",
    provider: str = "upload",
    model: str = "upload",
    prompt: str = "",
    actor: str = "api",
    registry: Any = None,
    auto_approve: bool = False,
) -> Dict[str, Any]:
    """唯一媒体入库入口：Pillow sniff → sha256 内容寻址 → objects → `needs_review` + provenance。

    `auto_approve=True` 时条目直接 `approved`（C-INGEST-AUTO-APPROVE@1）：provenance
    记 `accepted`，并按角色互斥规则自动抢 hero / 将旧条目置 `superseded`。
    """
    if registry is None:
        _check_not_migrating_lazy(project)
        reg = _load_registry_lazy(project, strict=True)
    else:
        reg = registry

    look, ident = _validate_look_and_role(reg, look_uid, str(role))
    fk = _normalize_frame_key(str(role), frame_key, look_uid=look_uid, entity_id=ident.entity_id)

    policy = str(provider_policy or "unknown")
    if policy not in VALID_PROVIDER_POLICIES:
        raise AssetMediaError(f"非法 provider_policy: {policy}", code="asset.provider.policy")
    warnings: List[Dict[str, Any]] = []
    if policy == "real_face_unauthorized":
        raise AssetMediaError(
            "未授权真人人脸素材禁止入库",
            findings=[
                _finding_row(
                    "asset.provider.policy",
                    "FAIL",
                    "provider_policy=real_face_unauthorized 禁止入库",
                    entity_id=ident.entity_id,
                    look_uid=look_uid,
                    role=role,
                )
            ],
            code="asset.provider.policy",
        )
    if policy == "unknown":
        warnings.append(
            _finding_row(
                "asset.provider.policy",
                "WARN",
                "provider_policy=unknown，建议明确标注 anime / trusted_model_output / real_face_authorized",
                entity_id=ident.entity_id,
                look_uid=look_uid,
                role=role,
            )
        )

    ext, width, height, computed_ratio = _sniff_image(data)
    sha = sha256_bytes(data)
    obj_rel = objects_rel_path(sha, ext)
    obj_abs = objects_path(project, sha, ext)
    reused = os.path.isfile(obj_abs)
    if not reused:
        os.makedirs(os.path.dirname(obj_abs), exist_ok=True)
        fsio.write_bytes_atomic(obj_abs, data)

    final_ratio = str(aspect_ratio or "").strip() or computed_ratio

    with fsio.lock_file(project, "media"):
        mf = load_manifest_v2(project)
        lm = mf.looks.setdefault(look_uid, LookMedia(hero_media_id=None, roles={}))
        existing_entries = lm.roles.get(role) or []
        next_version = max((int(e.version) for e in existing_entries), default=0) + 1
        media_id = _alloc_media_id(mf)

        supersedes: Optional[str] = None
        if fk is not None:
            same_fk = [e for e in existing_entries if e.frame_key == fk]
            if same_fk:
                supersedes = same_fk[-1].media_id
        elif existing_entries:
            supersedes = existing_entries[-1].media_id

        now_s = _now_iso()
        req_id = str(provenance_request_id or "").strip() or f"req_ingest_{uuid.uuid4().hex[:12]}"
        entry = MediaEntry(
            media_id=media_id,
            object_id=f"OBJ-{sha}",
            version=next_version,
            sha256=sha,
            file=obj_rel,
            role=role,
            ref_id=str(ref_id or ""),
            slot_eligible=SLOT_ELIGIBLE_DEFAULT[role] if slot_eligible is None else bool(slot_eligible),
            aspect_ratio=final_ratio,
            status="approved" if auto_approve else "needs_review",
            integrity="ok",
            supersedes=supersedes,
            frame_key=fk,
            created_at=now_s,
            reviewed_at=now_s if auto_approve else None,
            provenance_request_id=req_id,
            provider_policy=policy,  # type: ignore[arg-type]
        )
        lm.roles.setdefault(role, []).append(entry)
        if auto_approve:
            # C-INGEST-AUTO-APPROVE@1 互斥替换分支（均不含新条目自身）：帧角色按同
            # frame_key 置 superseded；hero 角色直接抢占主图、历史同 role 条目保留
            # approved（仅不再是 hero，供「版本与引用」一键切回）；其余视角同 role
            # 旧 approved 条目置 superseded。
            if role in ("first_frame", "last_frame") and fk is not None:
                for other in lm.roles.get(role) or []:
                    if (
                        other.media_id != media_id
                        and other.status == "approved"
                        and other.frame_key == fk
                    ):
                        other.status = "superseded"
            elif role in HERO_ROLES:
                lm.hero_media_id = media_id
            else:
                for other in lm.roles.get(role) or []:
                    if other.media_id != media_id and other.status == "approved":
                        other.status = "superseded"
        mf.media_revision = int(mf.media_revision or 0) + 1
        save_manifest_v2(project, mf)

        prov_row = {
            "request_id": req_id,
            "provider": provider,
            "model": model,
            "entity_id": ident.entity_id,
            "look_uid": look_uid,
            "role": role,
            "media_id": media_id,
            "object_id": entry.object_id,
            "asset_code": look.look_id,
            "view": role,
            "status": "accepted" if auto_approve else "needs_review",
            "provider_policy": policy,
            "prompt": prompt,
            "created_at": now_s,
            "artifact": {
                "path": obj_rel,
                "sha256": f"sha256:{sha}",
                "size_bytes": len(data),
                "width": width,
                "height": height,
                "verified_at": now_s,
            },
        }
        _record_ops_provenance(project, [prov_row])
        entry_dict = entry.model_dump(mode="json")
        ingest_payload: Dict[str, Any] = {
            "look_uid": look_uid,
            "role": role,
            "media_id": media_id,
            "object_id": entry.object_id,
            "sha256": sha,
            "version": next_version,
            "reused_object": reused,
            "provider_policy": policy,
            "media_revision": mf.media_revision,
        }
        if auto_approve:
            ingest_payload["status"] = "approved"
        _append_media_event(
            project,
            "media.ingest",
            ingest_payload,
            actor=actor,
        )
        return {
            **entry_dict,
            "entry": entry_dict,
            "media_revision": mf.media_revision,
            "reused_object": reused,
            "width": width,
            "height": height,
            "findings": warnings,
        }


def _find_entry_in_look(
    lm: Optional[LookMedia],
    media_id: str,
    role: Optional[MediaRole] = None,
) -> Optional[Tuple[MediaRole, MediaEntry]]:
    if not lm:
        return None
    if role is not None:
        for e in lm.roles.get(role) or []:
            if e.media_id == media_id:
                return role, e
        return None
    for r, entries in lm.roles.items():
        for e in entries:
            if e.media_id == media_id:
                return r, e
    return None


def review(
    project: str,
    look_uid: str,
    media_id: str,
    decision: str,
    *,
    role: Optional[MediaRole] = None,
    expected_sha256: Optional[str] = None,
    expected_media_revision: Optional[int] = None,
    expected_registry_revision: Optional[int] = None,
    reason: str = "",
    actor: str = "review",
    registry: Any = None,
) -> Dict[str, Any]:
    """审图：approve/reject；维护 hero 唯一性、superseded、AR5 dHash 比对与 provenance。"""
    norm_dec = {"approve": "approved", "approved": "approved", "reject": "rejected", "rejected": "rejected"}.get(
        str(decision or "").strip().lower()
    )
    if not norm_dec:
        raise AssetMediaError(f"非法审图决策 decision: {decision}", code="asset.media.decision_invalid")

    if registry is None:
        _check_not_migrating_lazy(project)
        reg = _load_registry_lazy(project, strict=True)
    else:
        reg = registry

    if expected_registry_revision is not None and int(reg.revision) != int(expected_registry_revision):
        raise AssetMediaRevisionConflict(
            f"资产注册表版本已变更为 {reg.revision}（预期 {expected_registry_revision}）"
        )

    look = reg.looks.get(look_uid)
    if not look:
        raise AssetMediaError(f"未知造型 look_uid: {look_uid}", code="asset.media.look_unknown")
    ident = reg.identities.get(look.entity_id)
    if not ident:
        raise AssetMediaError(f"造型所属实体不存在: {look.entity_id}", code="asset.media.look_unknown")
    if role is not None:
        _validate_look_and_role(reg, look_uid, str(role))

    with fsio.lock_file(project, "media"):
        mf = load_manifest_v2(project)
        if expected_media_revision is not None and int(mf.media_revision) != int(expected_media_revision):
            raise AssetMediaRevisionConflict(
                f"媒体清单版本已变更为 {mf.media_revision}（预期 {expected_media_revision}）"
            )
        lm = mf.looks.get(look_uid)
        found = _find_entry_in_look(lm, media_id, role=role)
        if not found or lm is None:
            raise AssetMediaError(f"未找到媒体条目: look_uid={look_uid}, media_id={media_id}", code="asset.media.not_found")
        entry_role, entry = found
        _validate_look_and_role(reg, look_uid, str(entry_role))

        if expected_sha256 is not None and str(expected_sha256).strip():
            if _normalize_sha_cmp(expected_sha256) != _normalize_sha_cmp(entry.sha256):
                raise AssetMediaRevisionConflict("目标图片哈希已变化，请刷新后再审图")

        abs_path = _abs_from_rel(project, entry.file)
        disk_sha = _file_sha256(abs_path)
        findings: List[Dict[str, Any]] = []
        perceptual: Optional[Dict[str, Any]] = None

        if norm_dec == "approved":
            if not disk_sha:
                raise AssetMediaError(f"对象文件不存在，无法通过审图: {entry.file}", code="asset.media.missing")
            if _normalize_sha_cmp(disk_sha) != _normalize_sha_cmp(entry.sha256):
                raise AssetMediaError(f"对象文件哈希校验失败: {entry.file}", code="asset.media.hash_mismatch")
            if entry.provider_policy == "real_face_unauthorized":
                raise AssetMediaError(
                    "provider_policy=real_face_unauthorized 禁止通过审图",
                    findings=[_finding_row("asset.provider.policy", "FAIL", "未授权真人脸禁止通过审图", entity_id=ident.entity_id, look_uid=look_uid, role=entry_role)],
                    code="asset.provider.policy",
                )
            if entry.provider_policy == "unknown":
                findings.append(
                    _finding_row(
                        "asset.provider.policy",
                        "WARN",
                        "provider_policy=unknown，建议标注真实来源授权策略",
                        entity_id=ident.entity_id,
                        look_uid=look_uid,
                        role=entry_role,
                    )
                )

        now_s = _now_iso()
        entry.reviewed_at = now_s
        if norm_dec == "rejected":
            entry.status = "rejected"
            if lm.hero_media_id == entry.media_id:
                lm.hero_media_id = None
        else:
            entry.status = "approved"
            entry.integrity = "ok"
            if entry_role in ("first_frame", "last_frame"):
                for other in lm.roles.get(entry_role) or []:
                    if other.media_id != entry.media_id and other.frame_key == entry.frame_key and other.status == "approved":
                        other.status = "superseded"
            elif entry_role == "appearance":
                old_hero_id = lm.hero_media_id
                if old_hero_id and old_hero_id != entry.media_id:
                    old_pair = _find_entry_in_look(lm, old_hero_id)
                    if old_pair and old_pair[1].status == "approved":
                        old_pair[1].status = "superseded"
                lm.hero_media_id = entry.media_id

                curr_dhash = _compute_dhash_hex(abs_path)
                base_look = next(
                    (
                        lk
                        for lk in reg.looks.values()
                        if lk.entity_id == ident.entity_id and lk.variant_type == "base"
                    ),
                    None,
                )
                if curr_dhash:
                    perceptual = {
                        "look_uid": look_uid,
                        "media_id": entry.media_id,
                        "dhash": curr_dhash,
                        "base_look_uid": base_look.uid if base_look else None,
                        "base_media_id": None,
                        "base_dhash": None,
                        "distance": None,
                        "threshold": DHASH_WARN_THRESHOLD,
                        "warn": False,
                    }
                    if base_look and base_look.uid != look_uid:
                        base_lm = mf.looks.get(base_look.uid)
                        base_pair = _find_entry_in_look(base_lm, base_lm.hero_media_id, role="appearance") if (base_lm and base_lm.hero_media_id) else None
                        if base_pair is None and base_lm:
                            app_ok = [e for e in (base_lm.roles.get("appearance") or []) if e.status == "approved" and e.integrity == "ok"]
                            if app_ok:
                                base_pair = ("appearance", app_ok[-1])
                        if base_pair:
                            base_abs = _abs_from_rel(project, base_pair[1].file)
                            base_dhash = _compute_dhash_hex(base_abs)
                            if base_dhash:
                                dist = _hamming_distance(curr_dhash, base_dhash)
                                warn = dist > DHASH_WARN_THRESHOLD
                                perceptual.update(
                                    {
                                        "base_media_id": base_pair[1].media_id,
                                        "base_dhash": base_dhash,
                                        "distance": dist,
                                        "warn": warn,
                                    }
                                )
                                if warn:
                                    findings.append(
                                        _finding_row(
                                            "asset.media.perceptual",
                                            "WARN",
                                            f"appearance dHash 与 base 造型视觉偏差较大 ({dist}/64 > {DHASH_WARN_THRESHOLD})",
                                            entity_id=ident.entity_id,
                                            look_uid=look_uid,
                                            role="appearance",
                                        )
                                    )
            elif entry_role in HERO_ROLES:
                if not lm.hero_media_id:
                    lm.hero_media_id = entry.media_id
                else:
                    old_pair = _find_entry_in_look(lm, lm.hero_media_id)
                    if not old_pair or old_pair[1].status != "approved" or old_pair[1].integrity != "ok":
                        lm.hero_media_id = entry.media_id
            else:
                for other in lm.roles.get(entry_role) or []:
                    if other.media_id != entry.media_id and other.status == "approved":
                        other.status = "superseded"

        mf.media_revision = int(mf.media_revision or 0) + 1
        save_manifest_v2(project, mf)

        prov_req_id = entry.provenance_request_id or f"req_review_{uuid.uuid4().hex[:12]}"
        _record_ops_provenance(
            project,
            [
                {
                    "request_id": prov_req_id,
                    "entity_id": ident.entity_id,
                    "look_uid": look_uid,
                    "role": entry_role,
                    "media_id": entry.media_id,
                    "status": "accepted" if norm_dec == "approved" else "rejected",
                    "review": {
                        "decision": norm_dec,
                        "reason": str(reason or "").strip(),
                        "reviewed_at": now_s,
                        "artifact_sha256": f"sha256:{entry.sha256}",
                        "perceptual": perceptual,
                        "findings": findings,
                    },
                    "updated_at": now_s,
                }
            ],
        )
        _append_media_event(
            project,
            "media.review",
            {
                "look_uid": look_uid,
                "role": entry_role,
                "media_id": entry.media_id,
                "decision": norm_dec,
                "reason": str(reason or "").strip(),
                "hero_media_id": lm.hero_media_id,
                "perceptual": perceptual,
                "findings": findings,
                "media_revision": mf.media_revision,
            },
            actor=actor,
        )
        is_ready = bool(
            lm.hero_media_id
            and (pair := _find_entry_in_look(lm, lm.hero_media_id))
            and pair[1].status == "approved"
            and pair[1].integrity == "ok"
        )
        entry_dict = entry.model_dump(mode="json")
        return {
            **entry_dict,
            "entry": entry_dict,
            "hero_media_id": lm.hero_media_id,
            "video_ready": is_ready,
            "media_revision": mf.media_revision,
            "findings": findings,
            "perceptual": perceptual,
        }


def set_hero(
    project: str,
    look_uid: str,
    media_id: str,
    *,
    expected_media_revision: Optional[int] = None,
    actor: str = "api",
    registry: Any = None,
) -> Dict[str, Any]:
    """显式切换 hero_media_id：仅接受 `approved` 且文件完好的 hero-bearing role。"""
    if registry is None:
        _check_not_migrating_lazy(project)
        reg = _load_registry_lazy(project, strict=True)
    else:
        reg = registry

    look = reg.looks.get(look_uid)
    if not look:
        raise AssetMediaError(f"未知造型 look_uid: {look_uid}", code="asset.media.look_unknown")
    ident = reg.identities.get(look.entity_id)
    if not ident:
        raise AssetMediaError(f"造型所属实体不存在: {look.entity_id}", code="asset.media.look_unknown")

    with fsio.lock_file(project, "media"):
        mf = load_manifest_v2(project)
        if expected_media_revision is not None and int(mf.media_revision) != int(expected_media_revision):
            raise AssetMediaRevisionConflict(
                f"媒体清单版本已变更为 {mf.media_revision}（预期 {expected_media_revision}）"
            )
        lm = mf.looks.get(look_uid)
        found = _find_entry_in_look(lm, media_id)
        if not found or lm is None:
            raise AssetMediaError(f"未找到媒体条目: look_uid={look_uid}, media_id={media_id}", code="asset.media.not_found")
        entry_role, entry = found
        if entry_role not in HERO_ROLES or entry_role not in ROLE_ALLOWED_BY_KIND.get(ident.kind, frozenset()):
            raise AssetMediaError(
                f"role={entry_role} 不允许设为 hero（kind={ident.kind}）",
                code="asset.media.role_kind",
            )
        if entry.status != "approved" or _verify_object_integrity(project, entry) != "ok":
            raise AssetMediaError(
                f"只有 approved 且文件完好的条目可设为 hero（当前 status={entry.status}, integrity={entry.integrity}）",
                code="asset.media.hero_requires_approved",
            )
        if entry.provider_policy == "real_face_unauthorized":
            raise AssetMediaError("未授权真人脸条目不能设为 hero", code="asset.provider.policy")

        prev_hero = lm.hero_media_id
        lm.hero_media_id = entry.media_id
        mf.media_revision = int(mf.media_revision or 0) + 1
        save_manifest_v2(project, mf)
        _append_media_event(
            project,
            "media.set_hero",
            {
                "look_uid": look_uid,
                "role": entry_role,
                "media_id": entry.media_id,
                "previous_hero_media_id": prev_hero,
                "media_revision": mf.media_revision,
            },
            actor=actor,
        )
        entry_dict = entry.model_dump(mode="json")
        return {
            **entry_dict,
            "entry": entry_dict,
            "hero_media_id": lm.hero_media_id,
            "previous_hero_media_id": prev_hero,
            "media_revision": mf.media_revision,
        }


def drop_look_media(project: str, look_uid: str, *, actor: str = "api") -> Dict[str, Any]:
    """移除某 look_uid 的全部媒体指针（不删 `assets/objects/` 物理文件）。"""
    _check_not_migrating_lazy(project)
    with fsio.lock_file(project, "media"):
        mf = load_manifest_v2(project)
        lm = mf.looks.pop(look_uid, None)
        removed = sum(len(entries) for entries in lm.roles.values()) if lm else 0
        if lm is not None:
            mf.media_revision = int(mf.media_revision or 0) + 1
            save_manifest_v2(project, mf)
            _append_media_event(
                project,
                "media.drop_look",
                {"look_uid": look_uid, "removed_count": removed, "media_revision": mf.media_revision},
                actor=actor,
            )
        return {"look_uid": look_uid, "removed_count": removed, "media_revision": mf.media_revision}


def drop(project: str, look_uid: str, media_id: str, *, actor: str = "api") -> Dict[str, Any]:
    """移除指定 `media_id` 媒体指针（若曾为 hero 则清空 `hero_media_id`）。"""
    _check_not_migrating_lazy(project)
    with fsio.lock_file(project, "media"):
        mf = load_manifest_v2(project)
        lm = mf.looks.get(look_uid)
        if not lm:
            return {"look_uid": look_uid, "media_id": media_id, "removed": False, "media_revision": mf.media_revision}
        removed_role: Optional[MediaRole] = None
        for r in list(lm.roles.keys()):
            entries = lm.roles[r]
            kept = [e for e in entries if e.media_id != media_id]
            if len(kept) != len(entries):
                removed_role = r
                if kept:
                    lm.roles[r] = kept
                else:
                    del lm.roles[r]
                break
        if removed_role is None:
            return {"look_uid": look_uid, "media_id": media_id, "removed": False, "media_revision": mf.media_revision}
        if lm.hero_media_id == media_id:
            lm.hero_media_id = None
        mf.media_revision = int(mf.media_revision or 0) + 1
        save_manifest_v2(project, mf)
        _append_media_event(
            project,
            "media.drop",
            {"look_uid": look_uid, "role": removed_role, "media_id": media_id, "media_revision": mf.media_revision},
            actor=actor,
        )
        return {
            "look_uid": look_uid,
            "role": removed_role,
            "media_id": media_id,
            "removed": True,
            "media_revision": mf.media_revision,
        }


def _scan_objects_dir(project: str) -> Dict[str, str]:
    """返回 `{rel_path: abs_path}`，枚举 `assets/objects/` 下的全部文件。"""
    root = objects_dir(project)
    if not os.path.isdir(root):
        return {}
    out: Dict[str, str] = {}
    for fn in sorted(os.listdir(root)):
        if fn.startswith("."):
            continue
        abs_p = os.path.join(root, fn)
        if os.path.isfile(abs_p):
            out[f"assets/objects/{fn}"] = abs_p
    return out


def check(project: str, *, registry: Any = None) -> Dict[str, Any]:
    """只读完整性与一致性体检（不改任何文件）。"""
    mf = load_manifest_v2(project)
    reg = registry
    if reg is None:
        try:
            reg = _load_registry_lazy(project, strict=False)
        except Exception:
            reg = None
    reg_looks = getattr(reg, "looks", None) or {}
    findings: List[Dict[str, Any]] = []
    missing: List[Dict[str, Any]] = []
    hash_mismatches: List[Dict[str, Any]] = []
    referenced_rels: set[str] = set()
    orphan_rels: set[str] = {str(o.file or "").replace("\\", "/").lstrip("/") for o in mf.orphans if o.file}

    for uid, lm in sorted(mf.looks.items()):
        if reg_looks and uid not in reg_looks:
            findings.append(
                _finding_row("asset.media.orphan_look", "WARN", f"ref_manifest 含注册表中不存在的 look_uid: {uid}", look_uid=uid)
            )
        approved_frames: set[Tuple[str, int, int, str]] = set()
        for role, entries in sorted(lm.roles.items()):
            for e in entries:
                rel = str(e.file or "").replace("\\", "/").lstrip("/")
                if rel:
                    referenced_rels.add(rel)
                abs_p = _abs_from_rel(project, rel)
                disk_sha = _file_sha256(abs_p)
                if not disk_sha:
                    missing.append({"look_uid": uid, "role": role, "media_id": e.media_id, "file": rel})
                    findings.append(
                        _finding_row("asset.media.missing", "FAIL", f"媒体对象缺失: {rel}", look_uid=uid, role=role)
                    )
                elif _normalize_sha_cmp(disk_sha) != _normalize_sha_cmp(e.sha256):
                    hash_mismatches.append(
                        {"look_uid": uid, "role": role, "media_id": e.media_id, "file": rel, "expected": e.sha256, "actual": disk_sha}
                    )
                    findings.append(
                        _finding_row("asset.media.hash_mismatch", "FAIL", f"媒体对象哈希不一致: {rel}", look_uid=uid, role=role)
                    )
                if e.status == "approved" and e.frame_key is not None:
                    fk_tup = (str(role), int(e.frame_key.chapter), int(e.frame_key.segment), str(e.frame_key.kind))
                    if fk_tup in approved_frames:
                        findings.append(
                            _finding_row("asset.media.duplicate_frame", "FAIL", f"同一 frame_key 存在多个 approved 条目: {fk_tup}", look_uid=uid, role=role)
                        )
                    approved_frames.add(fk_tup)
                if e.provider_policy == "real_face_unauthorized":
                    findings.append(
                        _finding_row("asset.provider.policy", "FAIL", f"条目 {e.media_id} 为未授权真人脸", look_uid=uid, role=role)
                    )
                elif e.provider_policy == "unknown":
                    findings.append(
                        _finding_row("asset.provider.policy", "WARN", f"条目 {e.media_id} provider_policy=unknown", look_uid=uid, role=role)
                    )

        if lm.hero_media_id:
            hp = _find_entry_in_look(lm, lm.hero_media_id)
            if not hp:
                findings.append(
                    _finding_row("asset.media.hero_broken", "FAIL", f"hero_media_id={lm.hero_media_id} 在 roles 中不存在", look_uid=uid)
                )
            elif hp[1].status != "approved" or _verify_object_integrity(project, hp[1]) != "ok":
                findings.append(
                    _finding_row("asset.media.hero_broken", "FAIL", f"hero_media_id={lm.hero_media_id} 状态非 approved/ok", look_uid=uid, role=hp[0])
                )

    all_objects = _scan_objects_dir(project)
    dangling_objects = sorted(rel for rel in all_objects if rel not in referenced_rels and rel not in orphan_rels)
    for rel in dangling_objects:
        findings.append(_finding_row("asset.media.dangling_object", "WARN", f"未被引用的 objects 文件: {rel}"))

    fail_count = sum(1 for f in findings if f.get("level") == "FAIL")
    return {
        "ok": fail_count == 0 and not dangling_objects,
        "media_revision": mf.media_revision,
        "missing": missing,
        "hash_mismatches": hash_mismatches,
        "dangling_objects": dangling_objects,
        "orphans": [o.model_dump(mode="json") for o in mf.orphans],
        "findings": findings,
    }


def repair(
    project: str,
    *,
    dry_run: bool = False,
    actor: str = "repair",
    registry: Any = None,
) -> Dict[str, Any]:
    """修复缺失文件标志 / 哈希损坏条目 / 未引用 objects 与未知 look 进入 `orphans`。"""
    if not dry_run:
        _check_not_migrating_lazy(project)
    reg = registry
    if reg is None:
        try:
            reg = _load_registry_lazy(project, strict=False)
        except Exception:
            reg = None
    reg_looks = getattr(reg, "looks", None) or {}
    has_reg_looks = bool(reg_looks)

    with fsio.lock_file(project, "media"):
        mf = load_manifest_v2(project)
        repaired_missing: List[Dict[str, str]] = []
        restored_ok: List[Dict[str, str]] = []
        corrupted: List[Dict[str, str]] = []
        orphaned_looks: List[str] = []
        quarantined_objects: List[Dict[str, str]] = []
        referenced_rels: set[str] = set()
        seen_ids = _existing_media_ids(mf)

        for uid in sorted(list(mf.looks.keys())):
            lm = mf.looks[uid]
            if has_reg_looks and uid not in reg_looks:
                orphaned_looks.append(uid)
                for role, entries in lm.roles.items():
                    for e in entries:
                        rel = str(e.file or "").replace("\\", "/").lstrip("/")
                        mf.orphans.append(
                            OrphanMedia(
                                media_id=e.media_id,
                                object_id=e.object_id,
                                sha256=e.sha256,
                                file=rel,
                                look_uid=uid,
                                role=role,
                                status=e.status,
                                integrity="orphaned",
                                reason="look_uid_missing",
                            )
                        )
                if not dry_run:
                    del mf.looks[uid]
                continue

            for role, entries in lm.roles.items():
                for e in entries:
                    rel = str(e.file or "").replace("\\", "/").lstrip("/")
                    if rel:
                        referenced_rels.add(rel)
                    abs_p = _abs_from_rel(project, rel)
                    disk_sha = _file_sha256(abs_p)
                    if not disk_sha:
                        if e.integrity != "missing":
                            repaired_missing.append({"look_uid": uid, "role": role, "media_id": e.media_id, "file": rel})
                            if not dry_run:
                                e.integrity = "missing"
                        if lm.hero_media_id == e.media_id and not dry_run:
                            lm.hero_media_id = None
                    elif _normalize_sha_cmp(disk_sha) != _normalize_sha_cmp(e.sha256):
                        if e.integrity != "orphaned":
                            corrupted.append({"look_uid": uid, "role": role, "media_id": e.media_id, "file": rel})
                            if not dry_run:
                                e.integrity = "orphaned"
                        if lm.hero_media_id == e.media_id and not dry_run:
                            lm.hero_media_id = None
                    elif e.integrity == "missing":
                        restored_ok.append({"look_uid": uid, "role": role, "media_id": e.media_id, "file": rel})
                        if not dry_run:
                            e.integrity = "ok"

        orphan_rels = {str(o.file or "").replace("\\", "/").lstrip("/") for o in mf.orphans if o.file}
        for rel, abs_p in _scan_objects_dir(project).items():
            if rel in referenced_rels or rel in orphan_rels:
                continue
            disk_sha = _file_sha256(abs_p) or hashlib.sha256(rel.encode("utf-8")).hexdigest()
            new_mid = _alloc_media_id(mf, seen_ids)
            quarantined_objects.append({"media_id": new_mid, "file": rel, "sha256": disk_sha})
            if not dry_run:
                mf.orphans.append(
                    OrphanMedia(
                        media_id=new_mid,
                        object_id=f"OBJ-{disk_sha}",
                        sha256=disk_sha,
                        file=rel,
                        look_uid=None,
                        role=None,
                        status="needs_review",
                        integrity="orphaned",
                        reason="unreferenced_object",
                    )
                )

        changed = bool(repaired_missing or restored_ok or corrupted or orphaned_looks or quarantined_objects)
        if not dry_run and changed:
            mf.media_revision = int(mf.media_revision or 0) + 1
            save_manifest_v2(project, mf)
            _append_media_event(
                project,
                "media.repair",
                {
                    "repaired_missing": len(repaired_missing),
                    "restored_ok": len(restored_ok),
                    "corrupted": len(corrupted),
                    "orphaned_looks": orphaned_looks,
                    "quarantined_objects": len(quarantined_objects),
                    "media_revision": mf.media_revision,
                },
                actor=actor,
            )

        return {
            "dry_run": bool(dry_run),
            "changed": changed,
            "media_revision": mf.media_revision,
            "repaired_missing": repaired_missing,
            "restored_ok": restored_ok,
            "corrupted": corrupted,
            "orphaned_looks": orphaned_looks,
            "quarantined_objects": quarantined_objects,
            "orphans_count": len(mf.orphans) + (len(quarantined_objects) if dry_run else 0),
        }


def gc_report(project: str) -> Dict[str, Any]:
    """只报告未被 `looks` 引用的 objects 与 orphans，绝不删除任何文件。"""
    mf = load_manifest_v2(project)
    referenced_rels: set[str] = set()
    for lm in mf.looks.values():
        for entries in lm.roles.values():
            for e in entries:
                if e.file:
                    referenced_rels.add(str(e.file).replace("\\", "/").lstrip("/"))

    orphan_by_file: Dict[str, List[OrphanMedia]] = {}
    for o in mf.orphans:
        rel = str(o.file or "").replace("\\", "/").lstrip("/")
        if rel:
            orphan_by_file.setdefault(rel, []).append(o)

    all_objects = _scan_objects_dir(project)
    unreferenced: List[Dict[str, Any]] = []
    orphan_files: List[Dict[str, Any]] = []
    reclaimable_bytes = 0

    for rel, abs_p in all_objects.items():
        if rel in referenced_rels:
            continue
        size = os.path.getsize(abs_p)
        reclaimable_bytes += size
        if rel in orphan_by_file:
            reasons = sorted({o.reason or "orphan" for o in orphan_by_file[rel]})
            orphan_files.append({"file": rel, "size_bytes": size, "reasons": reasons})
        else:
            unreferenced.append({"file": rel, "size_bytes": size})

    return {
        "media_revision": mf.media_revision,
        "unreferenced_objects": unreferenced,
        "orphan_objects": orphan_files,
        "total_reclaimable_bytes": reclaimable_bytes,
    }


def gc(
    project: str,
    *,
    confirm: bool = False,
    include_orphans: bool = False,
    actor: str = "gc",
) -> Dict[str, Any]:
    """垃圾清理：未显式 `confirm=True` 只返回报告不删文件；确认后仅删未引用的 objects。"""
    if not confirm:
        report = gc_report(project)
        return {**report, "confirmed": False, "deleted": [], "freed_bytes": 0}

    _check_not_migrating_lazy(project)
    with fsio.lock_file(project, "media"):
        mf = load_manifest_v2(project)
        referenced_rels: set[str] = set()
        for lm in mf.looks.values():
            for entries in lm.roles.values():
                for e in entries:
                    if e.file:
                        referenced_rels.add(str(e.file).replace("\\", "/").lstrip("/"))

        orphan_reasons_by_file: Dict[str, set[str]] = {}
        for o in mf.orphans:
            rel = str(o.file or "").replace("\\", "/").lstrip("/")
            if rel:
                orphan_reasons_by_file.setdefault(rel, set()).add(o.reason or "")

        deleted: List[str] = []
        freed_bytes = 0
        for rel, abs_p in _scan_objects_dir(project).items():
            if rel in referenced_rels:
                continue
            reasons = orphan_reasons_by_file.get(rel)
            if reasons is not None and not include_orphans and not (reasons <= {"unreferenced_object"}):
                continue
            try:
                size = os.path.getsize(abs_p)
                os.remove(abs_p)
                deleted.append(rel)
                freed_bytes += size
            except OSError:
                continue

        if deleted:
            deleted_set = set(deleted)
            mf.orphans = [
                o
                for o in mf.orphans
                if str(o.file or "").replace("\\", "/").lstrip("/") not in deleted_set
            ]
            mf.media_revision = int(mf.media_revision or 0) + 1
            save_manifest_v2(project, mf)
            _append_media_event(
                project,
                "media.gc",
                {"deleted": deleted, "freed_bytes": freed_bytes, "include_orphans": bool(include_orphans), "media_revision": mf.media_revision},
                actor=actor,
            )

        return {
            "confirmed": True,
            "media_revision": mf.media_revision,
            "deleted": deleted,
            "freed_bytes": freed_bytes,
            "remaining_orphans": len(mf.orphans),
        }


# ─────────────── RefPlan 编译规划 (§3.6, Task 3.2) ───────────────

MODELS = ("h3", "seedance25", "seedance20", "seedance25_flash")
MODEL_LIMITS: Dict[str, int] = {
    "h3": 9,
    "seedance20": 9,
    "seedance25": 30,
    "seedance25_flash": 10,
}

_HERO_ROLE_FOR_KIND: Dict[str, MediaRole] = {
    "character": "appearance",
    "scene": "location",
    "prop": "prop_form",
    "group": "crowd_uniform",
    "costume": "appearance",
}

_REF_NAME_BY_ROLE: Dict[str, str] = {
    "appearance": "APPEARANCE",
    "location": "LOCATION",
    "prop_form": "PROP_FORM",
    "crowd_uniform": "CROWD_UNIFORM",
    "full_body_proportion": "FULL_BODY",
    "side": "SIDE",
    "three_quarter": "THREE_QUARTER",
    "back": "BACK",
    "detail": "DETAIL",
    "location_reverse": "LOCATION_REVERSE",
    "location_high": "LOCATION_HIGH",
    "state_view": "STATE_VIEW",
    "first_frame": "FIRST_FRAME",
    "last_frame": "LAST_FRAME",
}


def plan_dir(project: str) -> str:
    return os.path.join(str(project or ""), ".studio", "ref-plans")


def plan_path(project: str, chapter: int, segment: int, model: str) -> str:
    return os.path.join(plan_dir(project), f"ch-{int(chapter):03d}-seg-{int(segment):02d}-{model}.json")


def write_ref_plan(project: str, plan: RefPlan | Dict[str, Any]) -> str:
    payload = plan.model_dump(by_alias=True, mode="json") if isinstance(plan, RefPlan) else dict(plan)
    path = plan_path(project, int(payload["chapter"]), int(payload["segment"]), str(payload["model"]))
    fsio.atomic_json(path, payload)
    return path


def load_ref_plan(project: str, chapter: int, segment: int, model: str) -> Optional[Dict[str, Any]]:
    raw = fsio.read_json(plan_path(project, chapter, segment, model), default=None)
    return raw if isinstance(raw, dict) else None


def _normalize_video_model(model: str) -> str:
    m = str(model or "seedance25").strip().lower()
    if m == "seedance":
        m = "seedance20"
    if m not in MODEL_LIMITS:
        raise AssetMediaError(f"不支持的视频模型: {model}", code="asset.feed.model_unknown")
    return m


def _ledger_cast_ranks(project: str) -> Dict[str, str]:
    ledger = fsio.read_json(os.path.join(str(project or ""), "ledger.json"), default={})
    ranks: Dict[str, str] = {}
    for ch in (ledger or {}).get("characters") or []:
        if not isinstance(ch, dict):
            continue
        name = str(ch.get("name") or "").strip()
        role_txt = str(ch.get("role") or "").strip()
        if not name:
            continue
        if any(k in role_txt for k in ("主角", "男主", "女主", "核心")):
            ranks[name] = "lead"
        elif any(k in role_txt for k in ("群演", "背景", "路人")):
            ranks[name] = "background"
        else:
            ranks[name] = "support"
    return ranks


def _entity_rank(ident: Any, ledger_ranks: Dict[str, str]) -> str:
    if ident.kind != "character":
        return str(ident.kind)
    for key in (str(getattr(ident, "cast_ref", "") or "").strip(), str(ident.canonical_name or "").strip()):
        if key and key in ledger_ranks:
            return ledger_ranks[key]
    return "support"


def _effective_identity_for_look(reg: Any, lk: Any) -> Any:
    ident = reg.identities.get(lk.entity_id)
    if ident and ident.merged_into and ident.merged_into in reg.identities:
        return reg.identities[ident.merged_into]
    return ident


def _approved_hero_entry(
    idx: Dict[str, Dict[MediaRole, List[Dict[str, Any]]]],
    look_uid: str,
    hero_role: MediaRole,
) -> Optional[Dict[str, Any]]:
    entries = (idx.get(look_uid) or {}).get(hero_role) or []
    hero = next(
        (
            e
            for e in entries
            if e.get("is_hero") and e.get("status") == "approved" and e.get("integrity") == "ok" and e.get("slot_eligible", True)
        ),
        None,
    )
    return hero


def _approved_role_entry(
    idx: Dict[str, Dict[MediaRole, List[Dict[str, Any]]]],
    look_uid: str,
    role: MediaRole,
    *,
    frame_key: Optional[FrameKey | Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    entries = (idx.get(look_uid) or {}).get(role) or []
    fk_dict = None
    if frame_key is not None:
        fk_obj = frame_key if isinstance(frame_key, FrameKey) else FrameKey.model_validate(frame_key)
        fk_dict = {"chapter": fk_obj.chapter, "segment": fk_obj.segment, "kind": fk_obj.kind}
    approved = [
        e
        for e in entries
        if e.get("status") == "approved"
        and e.get("integrity") == "ok"
        and e.get("slot_eligible", True)
        and (fk_dict is None or e.get("frame_key") == fk_dict)
    ]
    return approved[-1] if approved else None


def _check_entry_policy(entry: Dict[str, Any], ident: Any, look_uid: str, role: MediaRole) -> None:
    pol = str(entry.get("provider_policy") or "unknown")
    if pol == "real_face_unauthorized":
        raise AssetMediaError(
            f"造型 {look_uid} 媒体 {entry.get('media_id')} provider_policy=real_face_unauthorized，禁止进入 ref_plan",
            findings=[
                _finding_row(
                    "asset.provider.policy",
                    "FAIL",
                    f"未授权真人脸禁止进入 ref_plan ({look_uid}/{role})",
                    entity_id=getattr(ident, "entity_id", None),
                    look_uid=look_uid,
                    role=role,
                )
            ],
            code="asset.provider.policy",
        )


def _assign_unique_display_names(slot_look_uids: Sequence[str], reg: Any) -> Dict[str, str]:
    """§3.6 步骤 6：`name` 展示名唯一且绝不含 `look_id`/`code`。"""
    uids_in_order: List[str] = []
    for u in slot_look_uids:
        if u not in uids_in_order:
            uids_in_order.append(u)

    looks_by_eid: Dict[str, List[str]] = {}
    for uid in uids_in_order:
        lk = reg.looks.get(uid)
        eid = lk.entity_id if lk else uid
        looks_by_eid.setdefault(eid, []).append(uid)

    raw_names: Dict[str, str] = {}
    variant_counters: Dict[Tuple[str, str], int] = {}
    for uid in uids_in_order:
        lk = reg.looks.get(uid)
        if not lk:
            raw_names[uid] = "未知主体"
            continue
        ident = reg.identities.get(lk.entity_id)
        canon = str(getattr(ident, "canonical_name", "") or "").strip() or "未命名主体"
        eid_looks = looks_by_eid.get(lk.entity_id) or [uid]
        if len(eid_looks) <= 1:
            raw_names[uid] = canon
        else:
            lbl = str(lk.label or "").strip()
            if lbl:
                raw_names[uid] = f"{canon}·{lbl}"
            else:
                key = (lk.entity_id, str(lk.variant_type or "look"))
                variant_counters[key] = variant_counters.get(key, 0) + 1
                raw_names[uid] = f"{canon}·{lk.variant_type}{variant_counters[key]}"

    used_names: Dict[str, int] = {}
    out: Dict[str, str] = {}
    for uid in uids_in_order:
        base = raw_names[uid]
        cnt = used_names.get(base, 0) + 1
        used_names[base] = cnt
        out[uid] = base if cnt == 1 else f"{base}(造型{cnt})"
    return out


def _resolve_seg_look(reg: Any, eid: str, look_uid: Optional[str], chapter: int) -> Optional[Any]:
    if look_uid:
        lk = reg.looks.get(str(look_uid))
        if not lk:
            raise AssetMediaError(f"未知 look_uid: {look_uid}", code="asset.look_uid.unknown")
        ident = reg.identities.get(lk.entity_id)
        if lk.entity_id != eid and (not ident or ident.merged_into != eid):
            src_ident = reg.identities.get(eid)
            if not (src_ident and src_ident.merged_into == lk.entity_id):
                raise AssetMediaError(
                    f"look_uid {look_uid} 不属于实体 {eid}",
                    code="asset.casting.resolved",
                )
        return lk
    # 未指明 look_uid：回退实体 base look（旧分镜兼容）
    candidates = [
        lk
        for lk in reg.looks.values()
        if lk.entity_id == eid and (lk.status == "active" or (lk.retired_at_chapter is not None and chapter <= lk.retired_at_chapter))
    ]
    base = next((lk for lk in candidates if lk.variant_type == "base"), None)
    return base or (candidates[0] if candidates else None)


def build_ref_plan(
    project: str,
    chapter: int,
    segment: int,
    model: str,
    *,
    storyboard_seg: Optional[Dict[str, Any]] = None,
    storyboard: Optional[Dict[str, Any]] = None,
    needs: Optional[RefNeeds | Dict[str, Any]] = None,
    prev_segment_last_frames: Optional[Dict[str, Dict[str, Any]]] = None,
    registry: Any = None,
    media_index: Optional[Dict[str, Dict[MediaRole, List[Dict[str, Any]]]]] = None,
    meta: Optional[Dict[str, Any]] = None,
) -> RefPlan:
    """§3.6 唯一 `RefPlan` (`ref-plan@2`) 派生实现；`needs` 由调用方从 `asset_timeline` 传入。"""
    from studio_core import project_meta

    model_key = _normalize_video_model(model)
    limit = MODEL_LIMITS[model_key]
    reg = registry if registry is not None else _load_registry_lazy(project, strict=True)
    idx = media_index if media_index is not None else index(project)
    meta_dict = meta if meta is not None else project_meta.read(project)
    material_mode = str(meta_dict.get("asset_material_mode") or "M1").upper()
    project_ratio = str(meta_dict.get("aspect_ratio") or "16:9").strip()

    seg = storyboard_seg
    if seg is None:
        sb = storyboard if storyboard is not None else fsio.read_json(
            os.path.join(str(project or ""), "storyboard", f"ch-{int(chapter):03d}.json"),
            default={},
        )
        if isinstance(sb, dict):
            seg = next(
                (s for s in (sb.get("segments") or []) if isinstance(s, dict) and int(s.get("segment_id") or 0) == int(segment)),
                None,
            )
    seg = seg if isinstance(seg, dict) else {"segment_id": int(segment), "subjects": [], "shots": [], "frame_mode": "reference"}
    needs_obj = needs if isinstance(needs, RefNeeds) else RefNeeds.model_validate(needs or {})

    raw_subjects = [s for s in (seg.get("subjects") or []) if isinstance(s, dict)]
    shots = [sh for sh in (seg.get("shots") or []) if isinstance(sh, dict)]
    frame_mode = str(seg.get("frame_mode") or "reference").strip() or "reference"

    # 解析 segment subjects（保留声明顺序）
    ledger_ranks = _ledger_cast_ranks(project)
    visual_subjects: List[Tuple[str, Any, Dict[str, Any]]] = []
    subj_by_eid: Dict[str, Dict[str, Any]] = {}
    for subj in raw_subjects:
        if subj.get("text_only"):
            continue
        eid = str(subj.get("entity_id") or "").strip()
        if not eid:
            continue
        ident = reg.identities.get(eid)
        if not ident:
            raise AssetMediaError(f"段 {segment} 引用未知 entity_id: {eid}", code="asset.casting.resolved")
        if ident.merged_into and ident.merged_into in reg.identities:
            ident = reg.identities[ident.merged_into]
            eid = ident.entity_id
        if ident.no_portrait or ident.kind == "voice":
            continue
        if eid not in subj_by_eid:
            subj_by_eid[eid] = subj
            visual_subjects.append((eid, ident, subj))

    # Route = frame_mode == "first_last" -> route="frame"
    if frame_mode == "first_last":
        has_overrides = any(bool(sh.get("cast_overrides")) for sh in shots)
        if has_overrides or len(visual_subjects) != 1:
            raise AssetMediaError(
                f"第 {chapter} 章第 {segment} 段 frame_mode=first_last 仅允许单角色主体且不可有其他主体或 cast_overrides",
                code="asset.feed.route_conflict",
            )
        eid, ident, subj = visual_subjects[0]
        rank = _entity_rank(ident, ledger_ranks)
        if ident.kind != "character" or rank == "background" or str(subj.get("role") or "").lower() in ("support", "crowd", "prop", "scene"):
            raise AssetMediaError(
                f"第 {chapter} 章第 {segment} 段 frame_mode=first_last 要求唯一 character lead 主体 (got kind={ident.kind}, rank={rank})",
                code="asset.feed.route_conflict",
            )
        lk = _resolve_seg_look(reg, eid, subj.get("look_uid"), int(chapter))
        if not lk:
            raise AssetMediaError(f"段 {segment} 角色 {eid} 无法解析 look", code="asset.casting.resolved")

        dropped: List[Dict[str, Any]] = []
        ff_fk = FrameKey(chapter=int(chapter), segment=int(segment), kind="first_frame")
        ff_entry = _approved_role_entry(idx, lk.uid, "first_frame", frame_key=ff_fk)
        if not ff_entry:
            raise AssetMediaError(
                f"第 {chapter} 章第 {segment} 段 route=frame 缺少已过审 first_frame",
                code="asset.feed.frame_missing",
            )
        _check_entry_policy(ff_entry, ident, lk.uid, "first_frame")
        if ff_entry.get("aspect_ratio") and ff_entry["aspect_ratio"] != project_ratio:
            raise AssetMediaError(
                f"first_frame 画幅 {ff_entry['aspect_ratio']} 与项目 {project_ratio} 不一致",
                code="asset.feed.budget",
            )

        candidates: List[Dict[str, Any]] = [
            {
                "subject": 1,
                "look": lk,
                "ident": ident,
                "ref": "FIRST_FRAME",
                "role": "first_frame",
                "lineage": None,
                "entry": ff_entry,
                "frame_key": ff_fk,
                "source": "frame",
            }
        ]
        if int(segment) > 1:
            lf_fk = FrameKey(chapter=int(chapter), segment=int(segment) - 1, kind="last_frame")
            lf_entry = (prev_segment_last_frames or {}).get(lk.uid) or _approved_role_entry(
                idx, lk.uid, "last_frame", frame_key=lf_fk
            )
            if lf_entry and lf_entry.get("status") == "approved" and lf_entry.get("integrity") == "ok":
                _check_entry_policy(lf_entry, ident, lk.uid, "last_frame")
                if lf_entry.get("aspect_ratio") and lf_entry["aspect_ratio"] != project_ratio:
                    raise AssetMediaError(
                        f"last_frame 画幅 {lf_entry['aspect_ratio']} 与项目 {project_ratio} 不一致",
                        code="asset.feed.budget",
                    )
                candidates.append(
                    {
                        "subject": 1,
                        "look": lk,
                        "ident": ident,
                        "ref": "LAST_FRAME",
                        "role": "last_frame",
                        "lineage": None,
                        "entry": lf_entry,
                        "frame_key": FrameKey.model_validate(lf_entry["frame_key"]) if lf_entry.get("frame_key") else lf_fk,
                        "source": "frame",
                    }
                )
            else:
                dropped.append(
                    {
                        "look_uid": lk.uid,
                        "role": "last_frame",
                        "reason": f"第 {chapter} 章第 {int(segment) - 1} 段 last_frame 缺失（WARN，可单用 first_frame）",
                    }
                )

        if len(candidates) > limit:
            raise AssetMediaError(
                f"模型 {model_key} frame 槽位数 {len(candidates)} 超出上限 {limit}",
                code="asset.feed.lineage_budget",
            )
        names_map = _assign_unique_display_names([c["look"].uid for c in candidates], reg)
        slots = [
            RefSlotModel(
                slot=i,
                subject=c["subject"],
                name=names_map[c["look"].uid],
                look_uid=c["look"].uid,
                look_id=c["look"].look_id,
                ref=c["ref"],
                role=c["role"],
                lineage=c["lineage"],
                media_id=c["entry"]["media_id"],
                version=int(c["entry"]["version"]),
                sha256=c["entry"]["sha256"],
                file=c["entry"]["file"],
                frame_key=c["frame_key"],
                video_ready=video_ready(project, c["look"].uid, media_index=idx),
                source=c["source"],

            )
            for i, c in enumerate(candidates, start=1)
        ]
        return RefPlan(
            project=os.path.basename(os.path.abspath(str(project or ""))),
            chapter=int(chapter),
            segment=int(segment),
            model=model_key,
            route="frame",
            slots=slots,
            dropped=dropped,
            route_exclusive="frame route: no reference images",
        )

    # route == "reference"
    # 按 shot 收集实际使用的 look（无 override 用默认；有 override 用 override；无 shot 用默认）
    used_pairs: List[Tuple[str, Any, Any, int]] = []  # (eid, ident, look, first_order)
    seen_uids: set[str] = set()
    order_idx = 0

    if not shots:
        for eid, ident, subj in visual_subjects:
            lk = _resolve_seg_look(reg, eid, subj.get("look_uid"), int(chapter))
            if lk and lk.uid not in seen_uids:
                seen_uids.add(lk.uid)
                used_pairs.append((lk.entity_id, _effective_identity_for_look(reg, lk), lk, order_idx))
                order_idx += 1
    else:
        for sh in shots:
            ov_by_eid: Dict[str, Dict[str, Any]] = {}
            for ov in sh.get("cast_overrides") or []:
                if not isinstance(ov, dict):
                    continue
                ov_eid = str(ov.get("entity_id") or "").strip()
                if not ov_eid:
                    continue
                ov_ident = reg.identities.get(ov_eid)
                if ov_ident and ov_ident.merged_into:
                    ov_eid = ov_ident.merged_into
                if ov_eid not in subj_by_eid:
                    raise AssetMediaError(
                        f"shot {sh.get('no')} cast_overrides 引用不在段 subjects 的实体 {ov_eid}",
                        code="asset.casting.resolved",
                    )
                ov_by_eid[ov_eid] = ov
            for eid, ident, subj in visual_subjects:
                if eid in ov_by_eid:
                    lk = _resolve_seg_look(reg, eid, ov_by_eid[eid].get("look_uid"), int(chapter))
                else:
                    lk = _resolve_seg_look(reg, eid, subj.get("look_uid"), int(chapter))
                if lk and lk.uid not in seen_uids:
                    seen_uids.add(lk.uid)
                    used_pairs.append((lk.entity_id, _effective_identity_for_look(reg, lk), lk, order_idx))
                    order_idx += 1

    # 判定每个出现实体的 cast_rank；若剧本角色表无明确主角，兜底首个 character 为 lead
    ranks_by_eid: Dict[str, str] = {}
    has_explicit_lead = False
    for eid, ident, _lk, _ord in used_pairs:
        r = _entity_rank(ident, ledger_ranks)
        ranks_by_eid[eid] = r
        if r == "lead":
            has_explicit_lead = True
    if not has_explicit_lead:
        for eid, ident, _lk, _ord in used_pairs:
            if ident.kind == "character":
                ranks_by_eid[eid] = "lead"
                break

    _RANK_ORDER = {"lead": 0, "scene": 1, "support": 2, "prop": 3, "group": 4, "background": 5}
    used_pairs.sort(key=lambda item: (_RANK_ORDER.get(ranks_by_eid.get(item[0], "support"), 4), item[3]))

    # 为实体的首次出现分配 subject 号 1..9
    subject_num_by_eid: Dict[str, int] = {}
    for eid, _ident, _lk, _ord in used_pairs:
        if eid not in subject_num_by_eid:
            next_num = len(subject_num_by_eid) + 1
            if next_num > 9:
                raise AssetMediaError("单段可视化实体数超出 9 个上限", code="asset.feed.lineage_budget")
            subject_num_by_eid[eid] = next_num

    # 构建候选槽列表（含强制槽与可丢弃优先级）
    # evict_prio: 0=mandatory (never drop), 1=primary_scene, 2=lead_extra, 3=scene_extra,
    #             4=support_hero, 5=prop, 6=r2_s2_optional
    raw_candidates: List[Dict[str, Any]] = []
    dropped: List[Dict[str, Any]] = []
    scene_count_seen = 0
    seen_cand_keys: set[Tuple[str, str, Optional[str], Optional[Tuple[int, int, str]]]] = set()

    def _add_candidate(
        *,
        subject_num: int,
        look_obj: Any,
        ident_obj: Any,
        ref_label: str,
        role: MediaRole,
        lineage: Optional[Literal["parent", "face_ref"]],
        entry: Dict[str, Any],
        source: Literal["hero", "approved", "frame", "parent_hero", "face_ref_hero"],
        evict_prio: float,
        drop_reason: str,
        frame_key_obj: Optional[FrameKey] = None,
    ) -> None:
        _check_entry_policy(entry, ident_obj, look_obj.uid, role)
        if not entry.get("slot_eligible", True) or role == "master_sheet":
            return
        fk_key = (
            (frame_key_obj.chapter, frame_key_obj.segment, frame_key_obj.kind)
            if frame_key_obj is not None
            else None
        )
        dedup_k = (look_obj.uid, role, lineage, fk_key)
        if dedup_k in seen_cand_keys:
            return
        seen_cand_keys.add(dedup_k)
        raw_candidates.append(
            {
                "subject": subject_num,
                "look": look_obj,
                "ident": ident_obj,
                "ref": ref_label,
                "role": role,
                "lineage": lineage,
                "entry": entry,
                "frame_key": frame_key_obj,
                "source": source,
                "evict_prio": evict_prio,
                "drop_reason": drop_reason,
                "seq": len(raw_candidates),
            }
        )

    for eid, ident, lk, _ord in used_pairs:
        subj_no = subject_num_by_eid[eid]
        rank = ranks_by_eid.get(eid, "support")
        hero_role: MediaRole = _HERO_ROLE_FOR_KIND.get(ident.kind, "appearance")
        is_lead = (rank == "lead")
        is_scene = (ident.kind == "scene")
        scene_idx = -1
        if is_scene:
            scene_idx = scene_count_seen
            scene_count_seen += 1

        # 4.1 Lineage (parent / face_ref) for non-base look
        if lk.variant_type != "base":
            parent_lk = reg.looks.get(lk.parent_uid or "")
            if not parent_lk or parent_lk.entity_id != lk.entity_id:
                raise AssetMediaError(
                    f"非 base 造型 {lk.uid} 缺少同实体 parent_uid",
                    code="asset.lineage.verified",
                )
            p_ident = _effective_identity_for_look(reg, parent_lk) or ident
            p_entry = _approved_hero_entry(idx, parent_lk.uid, hero_role)
            if p_entry:
                _add_candidate(
                    subject_num=subj_no,
                    look_obj=parent_lk,
                    ident_obj=p_ident,
                    ref_label="PARENT",
                    role=hero_role,
                    lineage="parent",
                    entry=p_entry,
                    source="parent_hero",
                    evict_prio=0,
                    drop_reason="mandatory lineage parent",
                )
            elif material_mode == "M2":
                raise AssetMediaError(
                    f"非 base 造型 {lk.look_id} 的 parent {parent_lk.look_id} 缺已过审 {hero_role} 主图",
                    code="asset.lineage.verified",
                )
            else:
                dropped.append(
                    {
                        "look_uid": parent_lk.uid,
                        "role": hero_role,
                        "reason": f"parent {parent_lk.look_id} 缺 approved {hero_role}（{material_mode} 降级放行）",
                    }
                )

            if lk.face_ref_uid and lk.face_ref_uid != lk.parent_uid:
                face_lk = reg.looks.get(lk.face_ref_uid)
                if not face_lk or face_lk.entity_id != lk.entity_id:
                    raise AssetMediaError(
                        f"face_ref_uid {lk.face_ref_uid} 非同实体造型",
                        code="asset.lineage.verified",
                    )
                f_ident = _effective_identity_for_look(reg, face_lk) or ident
                f_entry = _approved_hero_entry(idx, face_lk.uid, hero_role)
                if f_entry:
                    _add_candidate(
                        subject_num=subj_no,
                        look_obj=face_lk,
                        ident_obj=f_ident,
                        ref_label="FACE_REF",
                        role=hero_role,
                        lineage="face_ref",
                        entry=f_entry,
                        source="face_ref_hero",
                        evict_prio=0,
                        drop_reason="mandatory lineage face_ref",
                    )
                else:
                    dropped.append(
                        {
                            "look_uid": face_lk.uid,
                            "role": hero_role,
                            "reason": f"face_ref {face_lk.look_id} 缺 approved {hero_role}（WARN 跳过）",
                        }
                    )

        # 4.2 当前 look 的 hero 槽
        hero_entry = _approved_hero_entry(idx, lk.uid, hero_role)
        if hero_entry:
            if is_lead:
                h_prio = 0
            elif ident.kind == "prop":
                h_prio = 5
            elif ident.kind in ("group",) or rank in ("support", "background"):
                h_prio = 4
            elif is_scene:
                h_prio = 1 if scene_idx == 0 else 3
            else:
                h_prio = 4
            _add_candidate(
                subject_num=subj_no,
                look_obj=lk,
                ident_obj=ident,
                ref_label=_REF_NAME_BY_ROLE.get(hero_role, "APPEARANCE"),
                role=hero_role,
                lineage=None,
                entry=hero_entry,
                source="hero",
                evict_prio=h_prio,
                drop_reason=f"over budget: {rank or ident.kind} hero",
            )
        else:
            if material_mode == "M2":
                raise AssetMediaError(
                    f"M2 模式造型 {lk.look_id} ({lk.uid}) 缺 video_ready {hero_role} 主图",
                    code="asset.media.ready",
                )
            dropped.append(
                {
                    "look_uid": lk.uid,
                    "role": hero_role,
                    "reason": f"造型 {lk.look_id} 缺 video_ready {hero_role} 主图（{material_mode} 文字降级）",
                }
            )

        # 4.3 route=reference 下，上一段同 look 的 last_frame 作为普通 reference_image
        if int(segment) > 1:
            lf_fk = FrameKey(chapter=int(chapter), segment=int(segment) - 1, kind="last_frame")
            lf_entry = (prev_segment_last_frames or {}).get(lk.uid) or _approved_role_entry(
                idx, lk.uid, "last_frame", frame_key=lf_fk
            )
            if lf_entry and lf_entry.get("status") == "approved" and lf_entry.get("integrity") == "ok":
                if lf_entry.get("aspect_ratio") and lf_entry["aspect_ratio"] != project_ratio:
                    raise AssetMediaError(
                        f"last_frame 画幅 {lf_entry['aspect_ratio']} 与项目 {project_ratio} 不一致",
                        code="asset.feed.budget",
                    )
                lf_fk_obj = FrameKey.model_validate(lf_entry["frame_key"]) if lf_entry.get("frame_key") else lf_fk
                opt_prio = 2 if is_lead else (3 if is_scene else 6)
                _add_candidate(
                    subject_num=subj_no,
                    look_obj=lk,
                    ident_obj=ident,
                    ref_label="LAST_FRAME",
                    role="last_frame",
                    lineage=None,
                    entry=lf_entry,
                    source="frame",
                    evict_prio=opt_prio,
                    drop_reason="over budget: prev segment last_frame reference",
                    frame_key_obj=lf_fk_obj,
                )

        # 4.4 按 needs 加可选视图（无 needs 不得加）
        def _opt_prio() -> float:
            if is_lead:
                return 2.0
            if is_scene:
                return 3.0
            return 6.0

        if needs_obj.full and ident.kind in ("character", "group"):
            fe = _approved_role_entry(idx, lk.uid, "full_body_proportion")
            if fe:
                _add_candidate(
                    subject_num=subj_no,
                    look_obj=lk,
                    ident_obj=ident,
                    ref_label="FULL_BODY",
                    role="full_body_proportion",
                    lineage=None,
                    entry=fe,
                    source="approved",
                    evict_prio=_opt_prio(),
                    drop_reason="over budget: R2 optional full_body_proportion",
                )
        if needs_obj.side and ident.kind == "character":
            se = _approved_role_entry(idx, lk.uid, "side")
            side_role: MediaRole = "side"
            if se is None:
                se = _approved_role_entry(idx, lk.uid, "three_quarter")
                side_role = "three_quarter"
            if se:
                _add_candidate(
                    subject_num=subj_no,
                    look_obj=lk,
                    ident_obj=ident,
                    ref_label=_REF_NAME_BY_ROLE[side_role],
                    role=side_role,
                    lineage=None,
                    entry=se,
                    source="approved",
                    evict_prio=_opt_prio(),
                    drop_reason=f"over budget: R2 optional {side_role}",
                )
        if needs_obj.back and ident.kind == "character":
            be = _approved_role_entry(idx, lk.uid, "back")
            if be:
                _add_candidate(
                    subject_num=subj_no,
                    look_obj=lk,
                    ident_obj=ident,
                    ref_label="BACK",
                    role="back",
                    lineage=None,
                    entry=be,
                    source="approved",
                    evict_prio=_opt_prio(),
                    drop_reason="over budget: R2 optional back",
                )
        if needs_obj.reverse and ident.kind == "scene":
            re_entry = _approved_role_entry(idx, lk.uid, "location_reverse")
            if re_entry:
                _add_candidate(
                    subject_num=subj_no,
                    look_obj=lk,
                    ident_obj=ident,
                    ref_label="LOCATION_REVERSE",
                    role="location_reverse",
                    lineage=None,
                    entry=re_entry,
                    source="approved",
                    evict_prio=3.0,
                    drop_reason="over budget: S2 optional location_reverse",
                )
        if needs_obj.high and ident.kind == "scene":
            hi_entry = _approved_role_entry(idx, lk.uid, "location_high")
            if hi_entry:
                _add_candidate(
                    subject_num=subj_no,
                    look_obj=lk,
                    ident_obj=ident,
                    ref_label="LOCATION_HIGH",
                    role="location_high",
                    lineage=None,
                    entry=hi_entry,
                    source="approved",
                    evict_prio=3.0,
                    drop_reason="over budget: S2 optional location_high",
                )
        if needs_obj.state_view and ident.kind in ("character", "group"):
            sv = _approved_role_entry(idx, lk.uid, "state_view")
            if sv:
                _add_candidate(
                    subject_num=subj_no,
                    look_obj=lk,
                    ident_obj=ident,
                    ref_label="STATE_VIEW",
                    role="state_view",
                    lineage=None,
                    entry=sv,
                    source="approved",
                    evict_prio=_opt_prio(),
                    drop_reason="over budget: state_view optional",
                )

    # 5. 超限按顺序裁剪：evict_prio 大 → 小；同优先级后进先出 (-seq)
    kept = list(raw_candidates)
    if len(kept) > limit:
        droppable_indices = [
            i for i, c in enumerate(kept) if float(c["evict_prio"]) > 0
        ]
        # 丢弃顺序：R2/S2 可选(6) → 道具(5) → 配角(4) → 场景额外(3) → 主角额外(2) → 主场景(1)
        droppable_indices.sort(key=lambda idx_i: (-float(kept[idx_i]["evict_prio"]), -int(kept[idx_i]["seq"])))
        to_drop: set[int] = set()
        remaining = len(kept)
        for idx_i in droppable_indices:
            if remaining <= limit:
                break
            to_drop.add(idx_i)
            remaining -= 1
            c_drop = kept[idx_i]
            dropped.append(
                {
                    "look_uid": c_drop["look"].uid,
                    "role": c_drop["role"],
                    "reason": c_drop["drop_reason"],
                }
            )
        kept = [c for i, c in enumerate(kept) if i not in to_drop]

    if len(kept) > limit:
        raise AssetMediaError(
            f"模型 {model_key} 必保血统/主角槽位数 ({len(kept)}) 超出上限 {limit}，即使裁掉全部可选槽仍超预算",
            findings=[
                _finding_row(
                    "asset.feed.lineage_budget",
                    "FAIL",
                    f"模型 {model_key} 必保槽位数 {len(kept)} > 上限 {limit}",
                )
            ],
            code="asset.feed.lineage_budget",
        )

    names_map = _assign_unique_display_names([c["look"].uid for c in kept], reg)
    slots = [
        RefSlotModel(
            slot=i,
            subject=c["subject"],
            name=names_map[c["look"].uid],
            look_uid=c["look"].uid,
            look_id=c["look"].look_id,
            ref=c["ref"],
            role=c["role"],
            lineage=c["lineage"],
            media_id=c["entry"]["media_id"],
            version=int(c["entry"]["version"]),
            sha256=c["entry"]["sha256"],
            file=c["entry"]["file"],
            frame_key=c["frame_key"],
            video_ready=video_ready(project, c["look"].uid, media_index=idx),
            source=c["source"],

        )
        for i, c in enumerate(kept, start=1)
    ]
    return RefPlan(
        project=os.path.basename(os.path.abspath(str(project or ""))),
        chapter=int(chapter),
        segment=int(segment),
        model=model_key,
        route="reference",
        slots=slots,
        dropped=dropped,
        route_exclusive="no first_frame/last_frame",
    )
