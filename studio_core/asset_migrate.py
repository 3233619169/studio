#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""studio_core/asset_migrate.py — v1→v2 资产与工作台一次性幂等迁移引擎（§10）。

提供 `status` / `plan` / `dry_run` / `apply` / `rollback` 五个编排入口：
- `dry_run(project)` 全程只读，生成映射、冲突、`legacy_frame_unmapped` 与 `plan_hash` 报告；
- `apply(project)` 持外层 `project_write` 锁，写 `.studio/migration.json`（24h TTL）并备份到
  `.tmp/backups/registry-v1-<stamp>/`，按 §10.2 顺序推进并支持 `plan_hash` 幂等与一键 `rollback`。
"""

from __future__ import annotations

import datetime
import glob
import hashlib
import json
import os
import re
import shutil
import uuid
from typing import Any, Dict, List, Optional, Tuple

from studio_core import (
    asset_codes,
    asset_list,
    asset_media,
    asset_names,
    asset_store,
    asset_timeline,
    asset_validate,
    asset_wiring,
    fsio,
    project_meta,
    ref_manifest,
    source_manifest,
)
from studio_core.contracts import (
    AssetRegistry,
    AssetRegistryView,
    FromPoint,
    FrameKey,
    Identity,
    Look,
    LookMedia,
    MediaEntry,
    NameEntry,
    OrphanMedia,
    PromptLocks,
    Proposal,
    RefManifest,
)
from studio_core.helpers import now_iso as _now_iso

MIGRATION_REL = os.path.join(".studio", "migration.json")
MIGRATION_TTL_HOURS = 24

_GENERIC_GROUP_NAMES = frozenset(("弟子", "家丁", "侍卫", "路人", "百姓", "众人", "群演", "士兵", "卫兵"))
_FRAME_NAME_RE = re.compile(r"(?:ch|ep)[-_]?0*(\d+).*?seg[-_]?0*(\d+).*?(first|last)", re.I)

_HERO_ROLE_BY_KIND = {
    "character": "appearance",
    "scene": "location",
    "prop": "prop_form",
    "group": "crowd_uniform",
}

_EXT_FROM_SIGS = (
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"\xff\xd8\xff", ".jpg"),
    (b"RIFF", ".webp"),
    (b"BM", ".bmp"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
)


def _now() -> datetime.datetime:
    return datetime.datetime.now().astimezone()



def migration_path(project: str) -> str:
    return os.path.join(str(project or ""), MIGRATION_REL)


def _canonical_sha(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _is_expired(expires_at: Optional[str]) -> bool:
    if not expires_at:
        return False
    try:
        dt = datetime.datetime.fromisoformat(str(expires_at))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return datetime.datetime.now(dt.tzinfo) > dt
    except ValueError:
        return False


def _sniff_ext(data: bytes, fallback: str = ".png") -> str:
    for sig, ext in _EXT_FROM_SIGS:
        if data.startswith(sig):
            if sig == b"RIFF" and b"WEBP" not in data[:16]:
                continue
            return ext
    fb = fallback.lower()
    if fb in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".gif"):
        return ".jpg" if fb == ".jpeg" else fb
    return ".png"


def _normalize_legacy_code(raw_code: str) -> Tuple[str, str, str]:
    """返回 (normalized_code, base_code, variant_type)。"""
    cleaned = str(raw_code or "").strip().upper()
    if cleaned.startswith("PROP-"):
        cleaned = "PRP-" + cleaned[5:]
    _eid, base_code, vtype, n = asset_codes.normalize(cleaned)
    if vtype == "base":
        return base_code, base_code, "base"
    suffix = asset_codes.VARIANT_TO_SUFFIX[vtype]
    return f"{base_code}-{suffix}{n}", base_code, vtype


def _is_v2_ready(project: str) -> bool:
    reg_raw = fsio.read_json(asset_store.registry_path(project), default=None)
    mf_raw = fsio.read_json(asset_media.manifest_path(project), default=None)
    if not isinstance(reg_raw, dict) or reg_raw.get("schema_version") != 2:
        return False
    if os.path.isfile(asset_media.manifest_path(project)):
        if not isinstance(mf_raw, dict) or mf_raw.get("schema_version") != 2:
            return False
    return True


def status(project: str) -> Dict[str, Any]:
    """读取 `.studio/migration.json` 与磁盘现状，自动将超时 >24h 的 in_progress 标 failed。"""
    path = migration_path(project)
    disk = fsio.read_json(path, default=None)
    if isinstance(disk, dict):
        out = dict(disk)
        if out.get("state") == "in_progress" and _is_expired(out.get("expires_at")):
            out["state"] = "failed"
            out["error"] = out.get("error") or "migration_ttl_expired"
            out["expired_at"] = _now_iso()
            with fsio.lock_file(project, "migration"):
                fsio.atomic_json(path, out)
        return out

    has_v1_list = asset_store.is_legacy_v1(project)
    mf_raw = fsio.read_json(asset_media.manifest_path(project), default=None)
    has_v1_mf = isinstance(mf_raw, dict) and mf_raw.get("schema_version") != 2 and bool(mf_raw.get("assets") or mf_raw.get("schema"))
    state = "required" if (has_v1_list or has_v1_mf) else ("done" if _is_v2_ready(project) else "required")
    return {
        "schema_version": 2,
        "state": state,
        "steps": [],
        "started_at": None,
        "expires_at": None,
        "error": None,
        "plan_hash": None,
    }


def _read_v1_wiring_fallback(project: str) -> List[Dict[str, Any]]:
    rows, _notes = asset_list._wiring_asset_rows(project)
    out: List[Dict[str, Any]] = []
    for row in rows:
        out.append({
            "code": row["code"],
            "kind": row["kind"],
            "name": row["name"],
            "aliases": list(row.get("aliases") or []),
            "purpose": row.get("purpose") or "",
            "description": "",
            "first_chapter": 1,
            "chapters": [1],
            "source": "wiring",
        })
    return out


def _map_v1_role(raw_role: str, raw_id: str, kind: str, *, is_asset_only: bool = False) -> str:
    rid = str(raw_id or "").strip().upper()
    role = str(raw_role or "").strip().lower()
    if is_asset_only or rid in ("ASSET_ONLY", "FOUR_PANEL", "THREEVIEW", "GRID", "MASTER_SHEET") or role in ("asset_only", "master_sheet"):
        return "master_sheet"
    if rid in ("R2-SIDE", "SIDE") or role == "side":
        return "side"
    if rid in ("R2-3Q", "3Q", "THREE_QUARTER") or role in ("three_quarter", "3q"):
        return "three_quarter"
    if rid in ("R2-FULL", "FULL", "FULL_BODY") or role in ("full_body_proportion", "full"):
        return "full_body_proportion"
    if rid in ("R2-BACK", "BACK") or role == "back":
        return "back"
    # 历史 S2-TOP/TOP 是俯瞰机位，归位到独立 location_high 槽；反打与俯瞰不再混槽。
    if rid in ("S2-TOP", "TOP") or role in ("location_high", "top"):
        return "location_high"
    if rid in ("S2-REVERSE", "REVERSE") or role in ("location_reverse", "reverse"):
        return "location_reverse"
    if rid in ("STATE", "S1_STATE") or role in ("state", "state_view"):
        return "state_view"
    if rid == "FIRST_FRAME" or role == "first_frame":
        return "first_frame"
    if rid == "LAST_FRAME" or role == "last_frame":
        return "last_frame"
    if role == "frame" or rid == "FRAME":
        return "frame"
    if role in asset_media.ROLE_ALLOWED_BY_KIND.get(kind, frozenset()):
        return role
    return _HERO_ROLE_BY_KIND.get(kind, "appearance")


def _parse_frame_key(item: Dict[str, Any], rel_path: str) -> Optional[FrameKey]:
    raw_fk = item.get("frame_key")
    if isinstance(raw_fk, dict):
        try:
            kind = str(raw_fk.get("kind") or "")
            if kind in ("first_frame", "last_frame"):
                return FrameKey(
                    chapter=int(raw_fk["chapter"]),
                    segment=int(raw_fk["segment"]),
                    kind=kind,  # type: ignore[arg-type]
                )
        except (KeyError, TypeError, ValueError):
            pass
    name = os.path.basename(str(rel_path or ""))
    m = _FRAME_NAME_RE.search(name)
    if m:
        fk_kind = "first_frame" if m.group(3).lower() == "first" else "last_frame"
        return FrameKey(chapter=int(m.group(1)), segment=int(m.group(2)), kind=fk_kind)  # type: ignore[arg-type]
    return None


def _prompt_locks_for_identity(
    canonical_name: str,
    kind: str,
    parsed_assets: Dict[str, Dict[str, Any]],
) -> PromptLocks:
    entry = asset_wiring.asset_entry(parsed_assets, canonical_name, asset_codes.prefix_for_kind(kind) + "-001")
    if not entry:
        entry = parsed_assets.get(asset_wiring.norm_name(canonical_name), {})
    lock_en = str(entry.get("lock") or "").strip()
    short_en = str(entry.get("short") or "").strip()
    voice_en = str(entry.get("voice_en") or "").strip()
    space_en = str(entry.get("space_en") or "").strip()
    shape_en = str(entry.get("shape") or "").strip()
    silhouette = short_en or lock_en or space_en or shape_en
    return PromptLocks(
        face=lock_en if kind == "character" else "",
        outfit_form=lock_en if kind == "character" else (space_en or shape_en),
        silhouette=silhouette,
        voice=voice_en,
        fact_status="script" if any((lock_en, short_en, voice_en, space_en, shape_en)) else "proposal",
    )


def _deterministic_media_id(seed: str) -> str:
    h = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]
    return f"MED-{h}"


def _build_plan(project: str) -> Dict[str, Any]:
    """只读计算迁移计划与全部产物预览（不写任何磁盘文件）。"""
    reg_path = asset_store.registry_path(project)
    raw_list = fsio.read_json(reg_path, default=None)
    already_v2_reg = isinstance(raw_list, dict) and raw_list.get("schema_version") == 2

    raw_mf = fsio.read_json(asset_media.manifest_path(project), default=None)
    already_v2_mf = isinstance(raw_mf, dict) and raw_mf.get("schema_version") == 2

    raw_prov = fsio.read_json(os.path.join(project, "assets", "asset_provenance.json"), default={}) or {}
    meta_json = fsio.read_json(os.path.join(project, "assets", ".metadata.json"), default={}) or {}
    image_ratios = meta_json.get("image_ratios") if isinstance(meta_json.get("image_ratios"), dict) else {}
    studio_cfg = fsio.read_json(os.path.join(project, "studio_config.json"), default={}) or {}
    raw_drama_meta = fsio.read_json(os.path.join(project, "drama_meta.json"), default={}) or {}
    raw_sm = source_manifest.read(project)

    # Read storyboard files
    sb_dir = os.path.join(project, "storyboard")
    sb_files: Dict[int, Dict[str, Any]] = {}
    for p in sorted(glob.glob(os.path.join(sb_dir, "ch-*.json"))):
        m = re.match(r"^ch-(\d+)\.json$", os.path.basename(p))
        if not m:
            continue
        ch = int(m.group(1))
        data = fsio.read_json(p, default=None)
        if isinstance(data, dict):
            sb_files[ch] = data

    parsed_md_assets = asset_wiring.parse_assets(project)

    # Step 1: collect v1 items
    v1_items: List[Dict[str, Any]] = []
    if already_v2_reg:
        existing_reg = AssetRegistry.model_validate(raw_list)
        # Project back only to compute deterministic hash & check if anything remains unmigrated
    elif isinstance(raw_list, dict) and isinstance(raw_list.get("items"), list):
        v1_items = [it for it in raw_list["items"] if isinstance(it, dict)]
    if not already_v2_reg and not v1_items:
        v1_items = _read_v1_wiring_fallback(project)

    # Enrich aliases from 04-素材接线单.md when empty in v1 items
    wiring_aliases = asset_wiring.parse_alias_rows(project)

    conflicts: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    synthesized_bases: List[Dict[str, Any]] = []
    uid_mapping: Dict[str, Dict[str, Any]] = {}

    if already_v2_reg:
        reg_v2 = existing_reg
        for eid, ident in reg_v2.identities.items():
            ent_looks = [l for l in reg_v2.looks.values() if l.entity_id == eid and l.status == "active"]
            base = next((l for l in ent_looks if l.variant_type == "base"), None)
            if base:
                uid_mapping[ident.base_code] = {
                    "entity_id": eid,
                    "look_uid": base.uid,
                    "look_id": base.look_id,
                    "kind": ident.kind,
                    "name": ident.canonical_name,
                }
            for lk in ent_looks:
                uid_mapping[lk.look_id] = {
                    "entity_id": eid,
                    "look_uid": lk.uid,
                    "look_id": lk.look_id,
                    "kind": ident.kind,
                    "name": ident.canonical_name,
                }
    else:
        identities: Dict[str, Identity] = {}
        looks: Dict[str, Look] = {}
        seq = 1
        base_uid_by_eid: Dict[str, str] = {}

        # Sort so base items are processed before variants
        def _item_sort_key(it: Dict[str, Any]) -> Tuple[int, str]:
            c = str(it.get("code") or "").strip().upper()
            return (1 if re.search(r"-[OSDF]\d+$", c) else 0, c)

        sorted_items = sorted(v1_items, key=_item_sort_key)
        pending_variants: List[Tuple[Dict[str, Any], str, str, str, str]] = []

        for it in sorted_items:
            raw_code = str(it.get("code") or "").strip().upper()
            name = str(it.get("name") or "").strip()
            if not raw_code:
                continue
            try:
                norm_code, base_code, vtype = _normalize_legacy_code(raw_code)
            except asset_codes.InvalidAssetCode as exc:
                conflicts.append({
                    "type": "invalid_code",
                    "code": raw_code,
                    "name": name,
                    "message": str(exc),
                })
                continue

            eid = asset_codes.entity_id_for(base_code)
            kind = str(it.get("kind") or asset_codes.kind_for_code(base_code)).strip().lower()
            if kind == "property":
                kind = "prop"
            expected_kind = asset_codes.kind_for_code(base_code)
            if kind != expected_kind:
                conflicts.append({
                    "type": "kind_mismatch",
                    "code": raw_code,
                    "name": name,
                    "message": f"{raw_code} 声称 kind={kind}，与前缀 {expected_kind} 不符",
                })
                kind = expected_kind

            first_ch = max(1, int(it.get("first_chapter") or (it.get("chapters") or [1])[0] or 1))
            aliases_list: List[str] = []
            seen_norm_names = {asset_names.normalize_name(name)} if name else set()
            for al in list(it.get("aliases") or []) + list(wiring_aliases.get(raw_code) or wiring_aliases.get(base_code) or []):
                al_clean = str(al or "").strip()
                al_norm = asset_names.normalize_name(al_clean)
                if al_clean and al_norm and al_norm not in seen_norm_names:
                    seen_norm_names.add(al_norm)
                    aliases_list.append(al_clean)

            if vtype == "base":
                if eid in identities:
                    conflicts.append({
                        "type": "duplicate_base",
                        "code": raw_code,
                        "entity_id": eid,
                        "message": f"重复基态图号 {raw_code} -> {eid}",
                    })
                    continue
                canonical = name or base_code
                names = [
                    NameEntry(
                        text=canonical,
                        kind="canonical",
                        source=str(it.get("source") or "migration"),
                        chapter=first_ch,
                        confirmed=True,
                    )
                ]
                for al_clean in aliases_list:
                    names.append(
                        NameEntry(
                            text=al_clean,
                            kind="alias",
                            source=str(it.get("source") or "migration"),
                            chapter=first_ch,
                            confirmed=True,
                        )
                    )
                identities[eid] = Identity(
                    entity_id=eid,
                    base_code=base_code,
                    kind=kind,  # type: ignore[arg-type]
                    canonical_name=canonical,
                    names=names,
                    cast_ref=canonical if kind == "character" else None,
                    no_portrait=(kind == "voice"),
                    prompt_locks=_prompt_locks_for_identity(canonical, kind, parsed_md_assets),
                )
                if kind == "character" and canonical in _GENERIC_GROUP_NAMES and not str(it.get("description") or "").strip():
                    warnings.append({
                        "type": "kind_change_candidate",
                        "code": base_code,
                        "entity_id": eid,
                        "name": canonical,
                        "message": f"{base_code}「{canonical}」无描写的通用群像名，建议迁移后人工核实是否转 GRP（manual_only）",
                    })
                if kind == "scene" and "·" in canonical:
                    warnings.append({
                        "type": "scene_time_suffix",
                        "code": base_code,
                        "entity_id": eid,
                        "name": canonical,
                        "message": f"{base_code}「{canonical}」含时段后缀，保留为主场景并在分镜/look 按需细分",
                    })
                if kind != "voice":
                    uid = asset_codes.alloc_uid(seq)
                    seq += 1
                    base_uid_by_eid[eid] = uid
                    looks[uid] = Look(
                        uid=uid,
                        entity_id=eid,
                        look_id=base_code,
                        variant_type="base",
                        label="常服" if kind == "character" else canonical,
                        **{"from": FromPoint(chapter=first_ch, segment=1)},
                        design_text=str(it.get("description") or ""),
                    )
                    mapping_row = {
                        "entity_id": eid,
                        "look_uid": uid,
                        "look_id": base_code,
                        "kind": kind,
                        "name": canonical,
                    }
                    uid_mapping[raw_code] = mapping_row
                    uid_mapping[norm_code] = mapping_row
                else:
                    uid_mapping[raw_code] = {
                        "entity_id": eid,
                        "look_uid": None,
                        "look_id": None,
                        "kind": kind,
                        "name": canonical,
                    }
            else:
                pending_variants.append((it, raw_code, norm_code, base_code, vtype))

        for it, raw_code, norm_code, base_code, vtype in pending_variants:
            eid = asset_codes.entity_id_for(base_code)
            kind = asset_codes.kind_for_code(base_code)
            name = str(it.get("name") or raw_code).strip()
            first_ch = max(1, int(it.get("first_chapter") or (it.get("chapters") or [1])[0] or 1))
            if eid not in identities:
                base_name = name.split("·", 1)[0].strip() if "·" in name else base_code
                identities[eid] = Identity(
                    entity_id=eid,
                    base_code=base_code,
                    kind=kind,  # type: ignore[arg-type]
                    canonical_name=base_name,
                    names=[NameEntry(text=base_name, kind="canonical", source="migration", chapter=first_ch, confirmed=True)],
                    cast_ref=base_name if kind == "character" else None,
                    no_portrait=(kind == "voice"),
                    prompt_locks=_prompt_locks_for_identity(base_name, kind, parsed_md_assets),
                )
                if kind != "voice":
                    base_uid = asset_codes.alloc_uid(seq)
                    seq += 1
                    base_uid_by_eid[eid] = base_uid
                    looks[base_uid] = Look(
                        uid=base_uid,
                        entity_id=eid,
                        look_id=base_code,
                        variant_type="base",
                        label="常服" if kind == "character" else base_name,
                        **{"from": FromPoint(chapter=first_ch, segment=1)},
                        design_text="",
                    )
                    uid_mapping[base_code] = {
                        "entity_id": eid,
                        "look_uid": base_uid,
                        "look_id": base_code,
                        "kind": kind,
                        "name": base_name,
                    }
                    synthesized_bases.append({"entity_id": eid, "base_code": base_code, "look_uid": base_uid, "from_variant": raw_code})

            if kind == "voice":
                conflicts.append({
                    "type": "voice_variant",
                    "code": raw_code,
                    "message": f"VOICE 资产不允许派生造型 {raw_code}",
                })
                continue

            existing_lids = [l.look_id for l in looks.values() if l.entity_id == eid]
            look_id = norm_code if norm_code not in existing_lids else asset_codes.alloc_look_id(identities[eid], vtype, existing_lids)
            uid = asset_codes.alloc_uid(seq)
            seq += 1
            parent_uid = base_uid_by_eid.get(eid)
            parent_from = looks[parent_uid].from_point.chapter if parent_uid and parent_uid in looks else 1
            lk_from = max(first_ch, parent_from)
            label = name.split("·", 1)[1].strip() if "·" in name else name
            looks[uid] = Look(
                uid=uid,
                entity_id=eid,
                look_id=look_id,
                variant_type=vtype,  # type: ignore[arg-type]
                label=label or look_id,
                parent_uid=parent_uid,
                **{"from": FromPoint(chapter=lk_from, segment=1)},
                design_text=looks[parent_uid].design_text if parent_uid and parent_uid in looks else "",
                variation_text=str(it.get("description") or label),
            )
            mapping_row = {
                "entity_id": eid,
                "look_uid": uid,
                "look_id": look_id,
                "kind": kind,
                "name": identities[eid].canonical_name,
            }
            uid_mapping[raw_code] = mapping_row
            uid_mapping[norm_code] = mapping_row
            if look_id != norm_code:
                uid_mapping[look_id] = mapping_row

        reg_v2 = AssetRegistry(
            version=2,
            schema_version=2,
            revision=1,
            next_look_seq=seq,
            identities=identities,
            looks=looks,
            proposals=[],
            merge_media_pending=[],
        )

    # Step 4: project_meta values (read-only compute using same fallback rules)
    meta_target = project_meta.read(project)

    # Step 6: storyboard backfill plan
    sb_changes: Dict[int, Dict[str, Any]] = {}
    backfill_proposals: List[Proposal] = []
    existing_pkeys = {p.proposal_key for p in reg_v2.proposals}

    for ch, board in sorted(sb_files.items()):
        updated_board = json.loads(json.dumps(board, ensure_ascii=False))
        touched_count = 0
        for seg in updated_board.get("segments") or []:
            if not isinstance(seg, dict):
                continue
            seg_id = int(seg.get("segment_id") or 1)
            if "frame_mode" not in seg or not seg.get("frame_mode"):
                seg["frame_mode"] = "reference"
                touched_count += 1
            for sh in seg.get("shots") or []:
                if isinstance(sh, dict) and "cast_overrides" not in sh:
                    sh["cast_overrides"] = []
                    touched_count += 1
            for subj in seg.get("subjects") or []:
                if not isinstance(subj, dict):
                    continue
                if subj.get("text_only"):
                    continue
                cur_uid = str(subj.get("look_uid") or "").strip()
                if cur_uid and cur_uid in reg_v2.looks:
                    continue
                raw_code = str(subj.get("code") or "").strip().upper()
                subj_name = str(subj.get("name") or "").strip()
                norm_raw = raw_code
                if raw_code.startswith("PROP-"):
                    norm_raw = "PRP-" + raw_code[5:]
                mapped = uid_mapping.get(raw_code) or uid_mapping.get(norm_raw)
                # Variant missing -> fallback to base ONLY if variant code had base in registry
                if not mapped and norm_raw:
                    try:
                        _, b_code, _ = _normalize_legacy_code(norm_raw)
                        mapped = uid_mapping.get(b_code)
                        if mapped:
                            warnings.append({
                                "type": "storyboard_variant_fallback_base",
                                "chapter": ch,
                                "segment": seg_id,
                                "code": raw_code,
                                "mapped_look_uid": mapped["look_uid"],
                                "message": f"ch-{ch:03d} 段 {seg_id} 找不到变体 {raw_code}，回退到 base {mapped['look_uid']}",
                            })
                    except asset_codes.InvalidAssetCode:
                        mapped = None

                if mapped:
                    subj["entity_id"] = mapped["entity_id"]
                    if mapped["look_uid"]:
                        subj["look_uid"] = mapped["look_uid"]
                    if mapped["look_id"]:
                        subj["look_id"] = mapped["look_id"]
                    subj["casting_evidence"] = {"source": "migration"}
                    touched_count += 1
                else:
                    # Unresolved base -> emit proposal, do NOT silently fabricate base
                    kind_guess = "character"
                    if norm_raw:
                        try:
                            kind_guess = asset_codes.kind_for_code(norm_raw)
                        except asset_codes.InvalidAssetCode:
                            kind_guess = "character"
                    label_name = subj_name or raw_code or f"ch{ch}_seg{seg_id}_slot{subj.get('slot')}"
                    key_seed = f"new_identity|{ch}|{seg_id}|{asset_names.normalize_name(label_name)}"
                    pkey = "PK-" + hashlib.sha256(key_seed.encode("utf-8")).hexdigest()[:16]
                    if pkey not in existing_pkeys:
                        existing_pkeys.add(pkey)
                        backfill_proposals.append(
                            Proposal(
                                proposal_id=f"PROP-{uuid.uuid4().hex[:10]}",
                                proposal_key=pkey,
                                kind="new_identity",
                                status="proposed",
                                payload={
                                    "chapter": ch,
                                    "segment": seg_id,
                                    "code": raw_code,
                                    "canonical_name": label_name,
                                    "kind": kind_guess,
                                },
                                evidence=f"storyboard/ch-{ch:03d}.json segment {seg_id}",
                                confidence=0.5,
                                group_id="G-" + hashlib.sha256(f"new_identity|{ch}|{label_name}".encode("utf-8")).hexdigest()[:16],
                                created_at=_now_iso(),
                            )
                        )
                    conflicts.append({
                        "type": "storyboard_unresolved_asset",
                        "chapter": ch,
                        "segment": seg_id,
                        "code": raw_code,
                        "name": subj_name,
                        "proposal_key": pkey,
                        "message": f"ch-{ch:03d} 段 {seg_id} 主体 {raw_code or subj_name} 无基态映射，已转 proposal",
                    })
        if touched_count:
            sb_changes[ch] = updated_board

    if backfill_proposals and not already_v2_reg:
        reg_v2 = reg_v2.model_copy(update={"proposals": list(reg_v2.proposals) + backfill_proposals})

    # Step 7: Media plan (from v1 ref_manifest, OR provenance when manifest is empty)
    media_imports: List[Dict[str, Any]] = []
    orphans: List[Dict[str, Any]] = []
    missing_media: List[Dict[str, Any]] = []
    looks_media: Dict[str, LookMedia] = {}
    object_writes: Dict[str, str] = {}  # obj_rel -> abs_source_path

    if already_v2_mf:
        existing_mf = RefManifest.model_validate(raw_mf)
        looks_media = dict(existing_mf.looks)
        orphans = [o.model_dump() for o in existing_mf.orphans]
    else:
        v1_assets = (raw_mf.get("assets") or {}) if isinstance(raw_mf, dict) else {}
        candidates: List[Dict[str, Any]] = []

        if v1_assets:
            for code_key, entry in sorted(v1_assets.items()):
                if not isinstance(entry, dict):
                    continue
                ent_kind = str(entry.get("kind") or "")
                master = entry.get("master")
                if isinstance(master, dict):
                    candidates.append({
                        "code": code_key,
                        "kind": ent_kind,
                        "item": master,
                        "asset_only": False,
                        "source": "ref_manifest",
                    })
                for r in entry.get("refs") or []:
                    if isinstance(r, dict):
                        candidates.append({
                            "code": code_key,
                            "kind": ent_kind,
                            "item": r,
                            "asset_only": bool(r.get("asset_only")),
                            "source": "ref_manifest",
                        })
                for ao in entry.get("asset_only") or []:
                    if isinstance(ao, dict):
                        candidates.append({
                            "code": code_key,
                            "kind": ent_kind,
                            "item": ao,
                            "asset_only": True,
                            "source": "ref_manifest",
                        })
        else:
            # Empty ref_manifest -> rebuild ALL roles from provenance artifacts
            for row in raw_prov.get("artifacts") or []:
                if not isinstance(row, dict):
                    continue
                art = row.get("artifact") or {}
                rel = str(art.get("path") or "").replace("\\", "/")
                st = str(row.get("status") or "needs_review").lower()
                if st == "accepted":
                    st = "approved"
                elif st not in ("approved", "rejected", "needs_review"):
                    st = "needs_review"
                view = str(row.get("view") or ((row.get("parameter_snapshot") or {}).get("sub_type")) or "master")
                candidates.append({
                    "code": str(row.get("asset_code") or "").strip().upper(),
                    "kind": "",
                    "item": {
                        "id": view,
                        "file": rel,
                        "role": view,
                        "status": st,
                        "created_at": str(row.get("created_at") or _now_iso()),
                        "request_id": row.get("request_id"),
                        "provider": row.get("provider"),
                        "frame_key": row.get("frame_key"),
                    },
                    "asset_only": view in ("four_panel", "threeview", "asset_only", "master_sheet"),
                    "source": "provenance_rebuild",
                })

        version_counter: Dict[Tuple[str, str], int] = {}
        seen_shas_per_slot: set[Tuple[str, str, str, Optional[str]]] = set()

        for cand in candidates:
            raw_code = str(cand["code"] or "").strip().upper()
            item = cand["item"]
            file_rel = str(item.get("file") or "").replace("\\", "/").lstrip("/")
            if not raw_code or not file_rel:
                continue
            mapped = uid_mapping.get(raw_code)
            if not mapped and raw_code.startswith("PROP-"):
                mapped = uid_mapping.get("PRP-" + raw_code[5:])
            if not mapped:
                orphans.append(
                    OrphanMedia(
                        media_id=_deterministic_media_id(f"orphan|{raw_code}|{file_rel}"),
                        object_id="OBJ-" + hashlib.sha256(file_rel.encode("utf-8")).hexdigest(),
                        sha256=hashlib.sha256(file_rel.encode("utf-8")).hexdigest(),
                        file=file_rel,
                        look_uid=None,
                        role=None,
                        status="needs_review",
                        integrity="orphaned",
                        reason=f"legacy_code_unmapped:{raw_code}",
                    ).model_dump()
                )
                continue

            kind = mapped["kind"]
            look_uid = mapped["look_uid"]
            if not look_uid:
                continue

            abs_src = os.path.join(project, file_rel.replace("/", os.sep))
            if not os.path.isfile(abs_src):
                missing_media.append({
                    "legacy_code": raw_code,
                    "look_uid": look_uid,
                    "file": file_rel,
                    "source": cand["source"],
                    "status": str(item.get("status") or ""),
                })
                warnings.append({
                    "type": "media_file_missing",
                    "code": raw_code,
                    "look_uid": look_uid,
                    "file": file_rel,
                    "message": f"清单或 provenance 引用的文件不存在于磁盘: {file_rel}",
                })
                continue

            with open(abs_src, "rb") as f:
                raw_bytes = f.read()
            sha = hashlib.sha256(raw_bytes).hexdigest()
            ext = _sniff_ext(raw_bytes, os.path.splitext(file_rel)[1] or ".png")
            obj_rel = f"assets/objects/{sha}{ext}"
            object_writes[obj_rel] = abs_src

            role = _map_v1_role(
                str(item.get("role") or ""),
                str(item.get("id") or ""),
                kind,
                is_asset_only=bool(cand["asset_only"]),
            )
            frame_key: Optional[FrameKey] = None
            if role in ("frame", "first_frame", "last_frame"):
                frame_key = _parse_frame_key(item, file_rel)
                if frame_key is None:
                    orphans.append(
                        OrphanMedia(
                            media_id=_deterministic_media_id(f"orphan|{look_uid}|{sha}|{file_rel}"),
                            object_id=f"OBJ-{sha}",
                            sha256=sha,
                            file=obj_rel,
                            look_uid=look_uid,
                            role=None,
                            status="needs_review",
                            integrity="orphaned",
                            reason="legacy_frame_unmapped",
                        ).model_dump()
                    )
                    continue
                role = frame_key.kind

            if role not in asset_media.ROLE_ALLOWED_BY_KIND.get(kind, frozenset()):
                orphans.append(
                    OrphanMedia(
                        media_id=_deterministic_media_id(f"orphan_role|{look_uid}|{sha}|{role}"),
                        object_id=f"OBJ-{sha}",
                        sha256=sha,
                        file=obj_rel,
                        look_uid=look_uid,
                        role=None,
                        status="needs_review",
                        integrity="orphaned",
                        reason=f"role_kind_mismatch:{kind}:{role}",
                    ).model_dump()
                )
                continue

            fk_key = frame_key.model_dump_json() if frame_key else None
            dedupe_k = (look_uid, role, sha, fk_key)
            if dedupe_k in seen_shas_per_slot:
                continue
            seen_shas_per_slot.add(dedupe_k)

            v = version_counter.get((look_uid, role), 0) + 1
            version_counter[(look_uid, role)] = v

            raw_st = str(item.get("status") or "approved").lower()
            status_v2 = "approved" if raw_st in ("approved", "accepted") else ("rejected" if raw_st == "rejected" else "needs_review")
            ratio = str(
                image_ratios.get(raw_code)
                or image_ratios.get(mapped["look_id"] or "")
                or ("3:4" if kind == "character" else ("1:1" if kind == "prop" else "16:9"))
            )
            media_id = _deterministic_media_id(f"{look_uid}|{role}|{v}|{sha}")
            slot_eligible = False if role == "master_sheet" else asset_media.SLOT_ELIGIBLE_DEFAULT.get(role, True)

            entry = MediaEntry(
                media_id=media_id,
                object_id=f"OBJ-{sha}",
                version=v,
                sha256=sha,
                file=obj_rel,
                ref_id=str(item.get("id") or ""),
                role=role,  # type: ignore[arg-type]
                status=status_v2,  # type: ignore[arg-type]
                integrity="ok",
                aspect_ratio=ratio,
                slot_eligible=slot_eligible,
                frame_key=frame_key,
                created_at=str(item.get("created_at") or _now_iso()),
                provenance_request_id=str(item.get("request_id") or ""),
            )
            lm = looks_media.setdefault(look_uid, LookMedia())
            lm.roles.setdefault(role, []).append(entry)  # type: ignore[arg-type]
            if not lm.hero_media_id and role in asset_media.HERO_ROLES and status_v2 == "approved":
                lm.hero_media_id = media_id
            media_imports.append({
                "look_uid": look_uid,
                "legacy_code": raw_code,
                "role": role,
                "status": status_v2,
                "src": file_rel,
                "object_rel": obj_rel,
                "media_id": media_id,
                "is_hero": lm.hero_media_id == media_id,
            })

    mf_v2 = RefManifest(
        schema_version=2,
        media_revision=1,
        looks=looks_media,
        orphans=orphans,
    )

    # Validate constructed v2 registry cleanly via pure AR validators
    view = AssetRegistryView(identities=reg_v2.identities, looks=reg_v2.looks, revision=reg_v2.revision)
    validation_findings = asset_validate.validate_registry(view)

    # Plan hash captures all substantive v1 inputs + already_v2 markers
    plan_signature = {
        "schema_version": 2,
        "already_v2": bool(already_v2_reg and already_v2_mf and not sb_changes),
        "identities": {eid: ident.model_dump() for eid, ident in sorted(reg_v2.identities.items())},
        "looks": {uid: lk.model_dump(by_alias=True) for uid, lk in sorted(reg_v2.looks.items())},
        "media_looks": {uid: lm.model_dump() for uid, lm in sorted(mf_v2.looks.items())},
        "orphans": orphans,
        "sb_chapters": sorted(sb_changes.keys()),
        "project_meta": meta_target,
        "raw_sm_schema": raw_sm.get("schema_version") if isinstance(raw_sm, dict) else None,
        "legacy_reg_flag": already_v2_reg,
    }
    plan_hash = _canonical_sha(plan_signature)

    return {
        "plan_hash": plan_hash,
        "already_v2": bool(already_v2_reg and already_v2_mf and not sb_changes and int(raw_sm.get("schema_version") or 0) == 2 if raw_sm else already_v2_reg and already_v2_mf and not sb_changes),
        "project": os.path.basename(os.path.normpath(project)),
        "project_meta": meta_target,
        "uid_mapping": uid_mapping,
        "synthesized_bases": synthesized_bases,
        "conflicts": conflicts,
        "warnings": warnings,
        "validation_findings": validation_findings,
        "counts": {
            "identities": len(reg_v2.identities),
            "looks": len(reg_v2.looks),
            "media_entries": len(media_imports),
            "orphans": len(orphans),
            "missing_media": len(missing_media),
            "storyboard_chapters_to_backfill": sorted(sb_changes.keys()),
            "conflicts": len(conflicts),
            "warnings": len(warnings),
        },
        "orphans": orphans,
        "missing_media": missing_media,
        "media_imports": media_imports,
        "provenance_summary": {
            "artifacts": len(raw_prov.get("artifacts") or []),
            "has_regeneration": bool(raw_prov.get("regeneration") or raw_prov.get("prompt_regeneration")),
        },
        "studio_config_migrated": {
            "video_model": ((studio_cfg.get("models") or {}).get("video") if isinstance(studio_cfg.get("models"), dict) else None),
            "aspect_ratio": ((studio_cfg.get("format") or {}).get("ratio") if isinstance(studio_cfg.get("format"), dict) else None),
            "drama_meta_existing": dict(raw_drama_meta) if isinstance(raw_drama_meta, dict) else {},
        },
        "_internal": {
            "reg_v2": reg_v2,
            "mf_v2": mf_v2,
            "object_writes": object_writes,
            "sb_changes": sb_changes,
            "raw_prov": raw_prov,
            "sb_files": sb_files,
        },
    }


def plan(project: str) -> Dict[str, Any]:
    """生成迁移计划（只读，含内部模型对象供 apply 消费）。"""
    return _build_plan(project)


def dry_run(project: str) -> Dict[str, Any]:
    """只读预演报告：返回 JSON 友好的映射、冲突、orphan 与 plan_hash，不修改磁盘。"""
    data = _build_plan(project)
    report = {k: v for k, v in data.items() if k != "_internal"}
    report["migration_status"] = status(project)
    return report


def _create_backup(project: str, stamp: str) -> Dict[str, Any]:
    backup_dir = os.path.join(project, ".tmp", "backups", f"registry-v1-{stamp}")
    os.makedirs(backup_dir, exist_ok=True)
    targets: List[str] = [
        "assets/.asset_list.json",
        "04-素材接线单.md",
        "assets/ref_manifest.json",
        "assets/asset_provenance.json",
        "drama_meta.json",
        ".studio/source_manifest.json",
    ]
    sb_dir = os.path.join(project, "storyboard")
    if os.path.isdir(sb_dir):
        for fn in sorted(os.listdir(sb_dir)):
            if re.match(r"^ch-\d+\.json$", fn):
                targets.append(f"storyboard/{fn}")

    copied: List[str] = []
    missing_before: List[str] = []
    for rel in targets:
        src = os.path.join(project, rel.replace("/", os.sep))
        if os.path.isfile(src):
            dst = os.path.join(backup_dir, rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(rel)
        else:
            missing_before.append(rel)

    manifest = {"stamp": stamp, "copied": copied, "missing_before": missing_before}
    fsio.atomic_json(os.path.join(backup_dir, "_backup_manifest.json"), manifest)
    return {"backup_dir": os.path.relpath(backup_dir, project).replace("\\", "/"), **manifest}


def apply(
    project: str,
    *,
    plan_hash: Optional[str] = None,
    confirm: bool = True,
) -> Dict[str, Any]:
    """按 §10.2 执行 v1→v2 迁移（持有外层 project_write 锁，支持 plan_hash 幂等）。"""
    if not confirm:
        raise ValueError("迁移需要 confirm=true 显式确认；请先执行 dry_run")

    with fsio.lock_file(project, "project_write"):
        cur_status = status(project)
        computed = _build_plan(project)
        target_hash = computed["plan_hash"]

        if cur_status.get("state") == "in_progress":
            raise asset_store.AssetMigrationBusy("迁移正在进行中，禁止重入")

        if cur_status.get("state") == "done" and (
            _is_v2_ready(project)
            and (plan_hash is None or cur_status.get("plan_hash") == plan_hash or target_hash == plan_hash)
        ):
            report = {k: v for k, v in computed.items() if k != "_internal"}
            report["ok"] = True
            report["idempotent"] = True
            report["migration_status"] = cur_status
            return report

        if plan_hash is not None and plan_hash != target_hash and not computed["already_v2"]:
            raise asset_store.AssetRevisionConflict(
                f"迁移计划已过期（expected plan_hash={plan_hash}，current={target_hash}），请重新 dry_run"
            )

        if computed["already_v2"] and cur_status.get("state") == "done":
            report = {k: v for k, v in computed.items() if k != "_internal"}
            report["ok"] = True
            report["idempotent"] = True
            report["migration_status"] = cur_status
            return report

        stamp = _now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        backup_info = _create_backup(project, stamp)
        started_dt = _now()
        expires_dt = started_dt + datetime.timedelta(hours=MIGRATION_TTL_HOURS)
        mig_state: Dict[str, Any] = {
            "schema_version": 2,
            "state": "in_progress",
            "plan_hash": target_hash,
            "backup_dir": backup_info["backup_dir"],
            "steps": [],
            "started_at": started_dt.isoformat(timespec="seconds"),
            "expires_at": expires_dt.isoformat(timespec="seconds"),
            "error": None,
        }
        with fsio.lock_file(project, "migration"):
            fsio.atomic_json(migration_path(project), mig_state)

        internal = computed["_internal"]
        reg_v2: AssetRegistry = internal["reg_v2"]
        mf_v2: RefManifest = internal["mf_v2"]
        object_writes: Dict[str, str] = internal["object_writes"]
        sb_changes: Dict[int, Dict[str, Any]] = internal["sb_changes"]
        raw_prov: Dict[str, Any] = internal["raw_prov"]
        proj_warnings = list(computed["warnings"])

        try:
            # Step 4: project_meta（持 drama_meta 叶子锁）
            project_meta.update(project, computed["project_meta"])
            mig_state["steps"].append("project_meta")

            # Step 5: registry v2（持 registry 叶子锁）
            if not asset_store.load_registry(project, strict=False).identities or asset_store.is_legacy_v1(project):
                asset_store.replace_registry(
                    project,
                    reg_v2,
                    event_type="migration.v1_to_v2",
                    payload={"plan_hash": target_hash},
                    actor="migration",
                )
            elif backfill_needed := (reg_v2.proposals and len(reg_v2.proposals) > len(asset_store.load_registry(project, strict=False).proposals)):
                if backfill_needed:
                    asset_store.replace_registry(
                        project,
                        reg_v2,
                        event_type="migration.proposals",
                        payload={"plan_hash": target_hash},
                        actor="migration",
                    )
            mig_state["steps"].append("registry_v2")

            # Step 6: storyboard backfill（持 storyboard 叶子锁）
            if sb_changes:
                with fsio.lock_file(project, "storyboard"):
                    for ch, board_data in sorted(sb_changes.items()):
                        sb_p = os.path.join(project, "storyboard", f"ch-{int(ch):03d}.json")
                        fsio.atomic_json(sb_p, board_data)
            mig_state["steps"].append("storyboard_backfill")

            # Step 7: objects + ref_manifest v2 + asset_provenance（持 media 叶子锁）
            with fsio.lock_file(project, "media"):
                for obj_rel, src_abs in object_writes.items():
                    dst_abs = os.path.join(project, obj_rel.replace("/", os.sep))
                    if not os.path.isfile(dst_abs) and os.path.isfile(src_abs):
                        with open(src_abs, "rb") as rf:
                            fsio.write_bytes_atomic(dst_abs, rf.read())
                fsio.atomic_json(asset_media.manifest_path(project), mf_v2.model_dump())

                prov_out = dict(raw_prov) if isinstance(raw_prov, dict) else {}
                if "regeneration" in prov_out and "prompt_regeneration" not in prov_out:
                    prov_out["prompt_regeneration"] = prov_out.pop("regeneration")
                else:
                    prov_out.pop("regeneration", None)
                prov_out["schema_version"] = "2.0"
                prov_out["migrated_at"] = _now_iso()
                fsio.atomic_json(os.path.join(project, "assets", "asset_provenance.json"), prov_out, sort_keys=True)
            mig_state["steps"].append("media_v2")

            # Step 8: source_manifest v2（内部持 source_manifest 叶子锁）
            sm_existing = source_manifest.read(project)
            sm_chapters = {
                int(k)
                for k in (sm_existing.get("chapters") or {}).keys()
                if str(k).isdigit()
            } | set(internal["sb_files"].keys())
            fresh_reg = asset_store.load_registry(project, strict=False)
            fresh_media = asset_media.index(project)
            for ch in sorted(sm_chapters):
                deps = asset_timeline.chapter_asset_deps(
                    project,
                    ch,
                    registry=fresh_reg,
                    media_index=fresh_media,
                )
                files = source_manifest.current_files(project, ch)
                source_manifest.commit_chapter(
                    project,
                    ch,
                    files=files,
                    asset_deps=deps,
                    compiler_version="migration-v2",
                )
            mig_state["steps"].append("source_manifest_v2")

            # Step 9: projections（04 + 02 best effort；失败只进 WARN）
            try:
                projected_list = asset_list._project_registry(project)
                asset_list.render_wiring_sheet(project, projected_list)
            except Exception as exc:
                proj_warnings.append({"type": "projection_wiring", "message": f"04 投影失败（不影响迁移）: {exc}"})
            try:
                if os.path.isfile(os.path.join(project, "ledger.json")):
                    from studio_core import build_cast

                    build_cast.cmd_build(project)
            except Exception as exc:
                proj_warnings.append({"type": "projection_cast", "message": f"02 投影失败（不影响迁移）: {exc}"})
            mig_state["steps"].append("projections")

            mig_state["state"] = "done"
            mig_state["finished_at"] = _now_iso()
            mig_state["warnings"] = proj_warnings
            with fsio.lock_file(project, "migration"):
                fsio.atomic_json(migration_path(project), mig_state)

        except Exception as exc:
            mig_state["state"] = "failed"
            mig_state["error"] = str(exc)
            mig_state["failed_at"] = _now_iso()
            with fsio.lock_file(project, "migration"):
                fsio.atomic_json(migration_path(project), mig_state)
            raise

        report = {k: v for k, v in computed.items() if k != "_internal"}
        report["warnings"] = proj_warnings
        report["ok"] = True
        report["idempotent"] = False
        report["backup_dir"] = backup_info["backup_dir"]
        report["migration_status"] = mig_state
        return report


def rollback(project: str, *, backup_dir: Optional[str] = None) -> Dict[str, Any]:
    """§10.2 第 11 步：从备份恢复 JSON/04/drama_meta/source_manifest/storyboard；保留 objects 与原图，migration=failed。"""
    with fsio.lock_file(project, "project_write"):
        cur = fsio.read_json(migration_path(project), default={}) or {}
        rel_bdir = backup_dir or cur.get("backup_dir")
        if not rel_bdir:
            root_bak = os.path.join(project, ".tmp", "backups")
            cands = sorted(glob.glob(os.path.join(root_bak, "registry-v1-*")))
            if not cands:
                raise FileNotFoundError("未找到可用的迁移备份目录（.tmp/backups/registry-v1-*）")
            abs_bdir = cands[-1]
            rel_bdir = os.path.relpath(abs_bdir, project).replace("\\", "/")
        else:
            abs_bdir = rel_bdir if os.path.isabs(rel_bdir) else os.path.join(project, rel_bdir.replace("/", os.sep))

        if not os.path.isdir(abs_bdir):
            raise FileNotFoundError(f"备份目录不存在: {abs_bdir}")

        manifest = fsio.read_json(os.path.join(abs_bdir, "_backup_manifest.json"), default={}) or {}
        restored: List[str] = []
        removed: List[str] = []

        for rel in manifest.get("copied") or []:
            src = os.path.join(abs_bdir, rel.replace("/", os.sep))
            dst = os.path.join(project, rel.replace("/", os.sep))
            if os.path.isfile(src):
                with open(src, "rb") as rf:
                    fsio.write_bytes_atomic(dst, rf.read())
                restored.append(rel)

        for rel in manifest.get("missing_before") or []:
            dst = os.path.join(project, rel.replace("/", os.sep))
            if os.path.isfile(dst):
                os.remove(dst)
                removed.append(rel)

        # Fallback if _backup_manifest missing: restore any non-manifest files found inside abs_bdir
        if not manifest:
            for root_d, _dirs, files in os.walk(abs_bdir):
                for fn in files:
                    if fn == "_backup_manifest.json":
                        continue
                    src = os.path.join(root_d, fn)
                    rel = os.path.relpath(src, abs_bdir).replace("\\", "/")
                    dst = os.path.join(project, rel.replace("/", os.sep))
                    with open(src, "rb") as rf:
                        fsio.write_bytes_atomic(dst, rf.read())
                    restored.append(rel)

        next_state = dict(cur) if isinstance(cur, dict) else {}
        next_state.update({
            "schema_version": 2,
            "state": "failed",
            "error": "rolled_back",
            "rolled_back_at": _now_iso(),
            "backup_dir": rel_bdir,
        })
        with fsio.lock_file(project, "migration"):
            fsio.atomic_json(migration_path(project), next_state)

        return {
            "ok": True,
            "state": "failed",
            "restored": restored,
            "removed_new_files": removed,
            "backup_dir": rel_bdir,
        }
