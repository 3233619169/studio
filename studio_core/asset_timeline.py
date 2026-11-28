#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""studio_core/asset_timeline.py — 时间线投影、look 解析、active_marks、needs 与 asset_deps。

只读消费 `asset_store`、`asset_media`、`storyboard_compiler.load_storyboard`、`project_meta`；
不写磁盘，不 import 旧版资产图管理或渲染模块。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from studio_core import (
    asset_codes,
    asset_media,
    asset_names,
    asset_store,
    fsio,
)
from studio_core.contracts import (
    AssetDeps,
    AssetRegistry,
    Identity,
    Look,
    Mark,
    MediaRole,
    RefNeeds,
)
from studio_core.storyboard_compiler import load_storyboard

_FULL_SIZES = frozenset(("全景", "远景", "大全景"))
_FULL_ACTION_RE = re.compile(r"全身|走远|站起|奔驰")
_SIDE_ACTION_RE = re.compile(r"侧身|侧脸|侧对|斜侧")
_SIDE_MOVE_RE = re.compile(r"横移|环绕")
_BACK_ACTION_RE = re.compile(r"背对|背影|转身离去|走向深处")
_REVERSE_SUB_AREAS = frozenset(("反打", "越轴", "俯瞰"))
_REVERSE_MOVE_RE = re.compile(r"越轴|俯拍|环绕")
_STATE_VIEW_ACTION_RE = re.compile(r"伤口|血|绷带|伤痕|狼狈|疲惫")


@dataclass
class LookResolution:
    """`resolve_look` 返回值。"""

    look: Look
    source: str  # "explicit" | "era" | "base"
    active_marks: List[Mark]
    parent: Optional[Look]
    face_ref: Optional[Look]
    entity: Identity


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha_json(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _entity_visible(ident: Identity, chapter: int, *, allow_merged: bool = True) -> bool:
    if ident.merged_into:
        return allow_merged
    if ident.status == "active":
        return True
    if ident.status == "retired" and ident.retired_at_chapter is not None:
        return int(chapter) <= int(ident.retired_at_chapter)
    return False


def _look_visible(look: Look, chapter: int) -> bool:
    if look.status == "active":
        return True
    if look.status == "retired" and look.retired_at_chapter is not None:
        return int(chapter) <= int(look.retired_at_chapter)
    return False


def _follow_target_identity(registry: AssetRegistry, entity_id: str) -> Optional[Identity]:
    cur_id: Optional[str] = entity_id
    visited: set[str] = set()
    while cur_id and cur_id not in visited:
        visited.add(cur_id)
        ident = registry.identities.get(cur_id)
        if not ident:
            return None
        if not ident.merged_into:
            return ident
        cur_id = ident.merged_into
    return None


def parent_of(registry: AssetRegistry, look: Look) -> Optional[Look]:
    if not look.parent_uid:
        return None
    return registry.looks.get(look.parent_uid)


def face_ref_of(registry: AssetRegistry, look: Look) -> Optional[Look]:
    if look.face_ref_uid:
        return registry.looks.get(look.face_ref_uid)
    return parent_of(registry, look)


def active_marks(
    registry: AssetRegistry,
    entity_id: str,
    look: Optional[Look],
    chapter: int,
    segment: int = 1,
) -> List[Mark]:
    """§3.2 伤衣连续性求值：body 全造型生效；outfit 仅列在 look.marks_added 生效；clear 独占。"""
    target_eid = look.entity_id if look is not None else entity_id
    ident = _follow_target_identity(registry, target_eid) or registry.identities.get(target_eid)
    if not ident:
        return []
    point = (int(chapter), int(segment or 1))
    rows: List[Mark] = []
    for m in ident.marks:
        since_pt = (int(m.since.chapter), int(m.since.segment or 1))
        if point < since_pt:
            continue
        if m.clear is not None:
            clear_pt = (int(m.clear.chapter), int(m.clear.segment or 1))
            if point >= clear_pt:
                continue
        rows.append(m)

    body = [m for m in rows if m.target == "body"]
    added = set(look.marks_added or []) if look is not None else set()
    outfit = [m for m in rows if m.target == "outfit" and m.mark_id in added]
    concealed = set(look.concealed_marks or []) if look is not None else set()
    return [m for m in (body + outfit) if m.mark_id not in concealed]


def _extract_override(
    entity_id: str,
    look_overrides: Any,
    overrides: Any,
) -> Dict[str, Any]:
    for src in (look_overrides, overrides):
        if not src:
            continue
        if isinstance(src, dict):
            if "look_uid" in src or "era" in src:
                return dict(src)
            if entity_id in src:
                val = src[entity_id]
                if isinstance(val, str):
                    return {"look_uid": val}
                if isinstance(val, dict):
                    return dict(val)
        elif isinstance(src, list):
            for item in src:
                eid = item.get("entity_id") if isinstance(item, dict) else getattr(item, "entity_id", None)
                if eid == entity_id:
                    uid = item.get("look_uid") if isinstance(item, dict) else getattr(item, "look_uid", None)
                    return {"look_uid": uid}
    return {}


def resolve_look(
    registry: AssetRegistry,
    entity_id: str,
    chapter: int,
    segment: int = 1,
    look_uid: Optional[str] = None,
    look_overrides: Optional[Any] = None,
    *,
    subject: Optional[Dict[str, Any]] = None,
    overrides: Optional[Any] = None,
    segment_mode: str = "linear",
    segment_era: Optional[str] = None,
    strict_new: bool = False,
) -> Optional[LookResolution]:
    """解析段/镜使用的造型。

    优先级：explicit uid（override > subject/arg）> flashback+era > base。
    传入不存在或跨实体的无效 `look_uid` 时抛 `ValueError`。
    """
    ident = registry.identities.get(entity_id)
    if not ident:
        return None
    if strict_new and ident.merged_into:
        return None
    if not _entity_visible(ident, chapter, allow_merged=not strict_new):
        return None

    ov = _extract_override(entity_id, look_overrides, overrides)
    explicit = ov.get("look_uid") or look_uid or (subject or {}).get("look_uid")

    if explicit is not None:
        if not isinstance(explicit, str) or not asset_codes.UID_RE.fullmatch(explicit):
            raise ValueError(f"非法 look_uid: {explicit!r}")
        look = registry.looks.get(explicit)
        if not look:
            raise ValueError(f"未知 look_uid: {explicit!r}")
        if look.entity_id != entity_id:
            if strict_new or ident.merged_into != look.entity_id:
                resolved_target = _follow_target_identity(registry, entity_id)
                if strict_new or not resolved_target or resolved_target.entity_id != look.entity_id:
                    raise ValueError(f"look_uid {explicit} 不属于实体 {entity_id}")
        if not _look_visible(look, chapter):
            return None
        resolved_ent = registry.identities.get(look.entity_id) or ident
        if not _entity_visible(resolved_ent, chapter, allow_merged=True):
            return None
        return LookResolution(
            look=look,
            source="explicit",
            active_marks=active_marks(registry, look.entity_id, look, chapter, segment),
            parent=parent_of(registry, look),
            face_ref=face_ref_of(registry, look),
            entity=resolved_ent,
        )

    target_ident = _follow_target_identity(registry, entity_id) if ident.merged_into else ident
    if not target_ident or not _entity_visible(target_ident, chapter, allow_merged=True):
        return None
    if target_ident.kind == "voice" or target_ident.no_portrait:
        return None

    target_looks = [l for l in registry.looks.values() if l.entity_id == target_ident.entity_id]

    mode = (segment_mode or "linear").strip().lower()
    era = ov.get("era") or segment_era
    if mode == "flashback" and era:
        candidates = [l for l in target_looks if _look_visible(l, chapter) and l.era == era]
        if not candidates:
            return None
        era_base = next((l for l in candidates if l.variant_type == "base"), None)
        if era_base is not None:
            chosen = era_base
        elif len(candidates) == 1:
            chosen = candidates[0]
        else:
            return None
        return LookResolution(
            look=chosen,
            source="era",
            active_marks=active_marks(registry, chosen.entity_id, chosen, chapter, segment),
            parent=parent_of(registry, chosen),
            face_ref=face_ref_of(registry, chosen),
            entity=target_ident,
        )

    base = next(
        (l for l in target_looks if l.variant_type == "base" and _look_visible(l, chapter)),
        None,
    )
    if base is None:
        return None
    return LookResolution(
        look=base,
        source="base",
        active_marks=active_marks(registry, base.entity_id, base, chapter, segment),
        parent=None,
        face_ref=None,
        entity=target_ident,
    )


def _ordered_entity_looks(registry: AssetRegistry, entity_id: str) -> List[Look]:
    target = _follow_target_identity(registry, entity_id) or registry.identities.get(entity_id)
    if not target:
        return []
    looks = [l for l in registry.looks.values() if l.entity_id == target.entity_id]
    looks.sort(key=lambda l: (int(l.from_point.chapter), int(l.from_point.segment or 1), l.uid))
    return looks


def change_no(registry: AssetRegistry, look_uid: str) -> Optional[int]:
    lk = registry.looks.get(look_uid)
    if not lk:
        return None
    ordered = _ordered_entity_looks(registry, lk.entity_id)
    for idx, item in enumerate(ordered, 1):
        if item.uid == look_uid:
            return idx
    return None


def to(registry: AssetRegistry, look_uid: str) -> Optional[Look]:
    lk = registry.looks.get(look_uid)
    if not lk:
        return None
    ordered = _ordered_entity_looks(registry, lk.entity_id)
    for idx, item in enumerate(ordered):
        if item.uid == look_uid and idx + 1 < len(ordered):
            return ordered[idx + 1]
    return None


def _resolve_subject_entity_id(registry: AssetRegistry, subj: Dict[str, Any]) -> str:
    eid = str(subj.get("entity_id") or "").strip()
    if eid:
        return eid
    code = str(subj.get("code") or "").strip().upper()
    if not code:
        return ""
    try:
        _, base_code, _, _ = asset_codes.normalize(code)
        cand = asset_codes.entity_id_for(base_code)
        if cand in registry.identities:
            return cand
    except asset_codes.InvalidAssetCode:
        pass
    return ""


def segment_used_casts(
    registry: AssetRegistry,
    chapter: int,
    seg: Dict[str, Any],
) -> List[Tuple[Look, Dict[str, Any]]]:
    """按 shot 实际使用的 look（无 override 用默认；有 override 用 override；无 shot 用默认）。

    同一 entity 多个实际使用 look 各自一条；默认 look 若全段都被覆盖则不纳入。
    """
    seg_id = int(seg.get("segment_id") or 1)
    seg_mode = str(seg.get("timeline_mode") or "linear")
    seg_era = seg.get("era")
    subjects = [s for s in (seg.get("subjects") or []) if isinstance(s, dict)]
    shots = [sh for sh in (seg.get("shots") or []) if isinstance(sh, dict)]

    subj_by_eid: Dict[str, Dict[str, Any]] = {}
    ordered_eids: List[str] = []
    for subj in subjects:
        eid = _resolve_subject_entity_id(registry, subj)
        if not eid:
            continue
        if subj.get("text_only"):
            continue
        ident = registry.identities.get(eid)
        if ident and ident.no_portrait:
            continue
        if eid not in subj_by_eid:
            subj_by_eid[eid] = dict(subj, entity_id=eid)
            ordered_eids.append(eid)

    used_pairs: List[Tuple[str, Optional[str], Dict[str, Any]]] = []
    seen_pair: set[Tuple[str, Optional[str]]] = set()

    if not shots:
        for eid in ordered_eids:
            subj = subj_by_eid[eid]
            key = (eid, subj.get("look_uid"))
            if key not in seen_pair:
                seen_pair.add(key)
                used_pairs.append((eid, subj.get("look_uid"), subj))
    else:
        for sh in shots:
            overrides_list = sh.get("cast_overrides") or []
            ov_by_eid: Dict[str, Dict[str, Any]] = {}
            for ov in overrides_list:
                if isinstance(ov, dict) and ov.get("entity_id"):
                    ov_by_eid[str(ov["entity_id"])] = ov
            for eid in ordered_eids:
                subj = subj_by_eid[eid]
                if eid in ov_by_eid:
                    ov = ov_by_eid[eid]
                    uid = ov.get("look_uid")
                    key = (eid, uid)
                    if key not in seen_pair:
                        seen_pair.add(key)
                        merged_subj = dict(subj, look_uid=uid, look_id=ov.get("look_id") or subj.get("look_id"))
                        used_pairs.append((eid, uid, merged_subj))
                else:
                    uid = subj.get("look_uid")
                    key = (eid, uid)
                    if key not in seen_pair:
                        seen_pair.add(key)
                        used_pairs.append((eid, uid, subj))

    resolved: List[Tuple[Look, Dict[str, Any]]] = []
    for eid, uid, subj in used_pairs:
        try:
            res = resolve_look(
                registry,
                eid,
                chapter,
                seg_id,
                look_uid=uid,
                subject=subj,
                segment_mode=seg_mode,
                segment_era=seg_era,
                strict_new=False,
            )
        except ValueError:
            continue
        if res is not None:
            out_subj = dict(subj)
            out_subj["look_uid"] = res.look.uid
            out_subj["look_id"] = res.look.look_id
            out_subj.setdefault("segment_id", seg_id)
            resolved.append((res.look, out_subj))
    return resolved


def appearances_for(
    project: str,
    chapter: int,
    *,
    registry: Optional[AssetRegistry] = None,
    storyboard: Optional[Dict[str, Any]] = None,
) -> List[Tuple[Look, Dict[str, Any]]]:
    """计算本章实际使用的 `[(look, subject)]`（不落盘；按 look.uid 去重并保留顺序）。"""
    reg = registry if registry is not None else asset_store.load_registry(project, strict=False)
    sb = storyboard if storyboard is not None else load_storyboard(project, int(chapter))
    if not isinstance(sb, dict):
        return []
    out: List[Tuple[Look, Dict[str, Any]]] = []
    seen_uids: Dict[str, int] = {}
    for seg in sb.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        seg_id = int(seg.get("segment_id") or 1)
        for lk, subj in segment_used_casts(reg, int(chapter), seg):
            if lk.uid in seen_uids:
                idx = seen_uids[lk.uid]
                segs = out[idx][1].setdefault("used_in_segments", [out[idx][1].get("segment_id", 1)])
                if seg_id not in segs:
                    segs.append(seg_id)
                continue
            subj_copy = dict(subj)
            subj_copy["used_in_segments"] = [seg_id]
            seen_uids[lk.uid] = len(out)
            out.append((lk, subj_copy))
    return out


def suggest_looks(
    project: str,
    chapter: int,
    segment: int,
    entity_id: str,
    *,
    script_text: str = "",
    registry: Optional[AssetRegistry] = None,
) -> List[Dict[str, Any]]:
    """根据 from / marks / era（及可选脚本文本）给出造型候选与 evidence；不写盘。"""
    reg = registry if registry is not None else asset_store.load_registry(project, strict=False)
    ident = _follow_target_identity(reg, entity_id) or reg.identities.get(entity_id)
    if not ident or ident.kind == "voice" or ident.no_portrait:
        return []

    sb = load_storyboard(project, int(chapter)) or {}
    seg = next(
        (s for s in (sb.get("segments") or []) if isinstance(s, dict) and int(s.get("segment_id") or 0) == int(segment)),
        {},
    )
    seg_mode = str(seg.get("timeline_mode") or "linear")
    seg_era = seg.get("era")
    point = (int(chapter), int(segment or 1))

    active_mark_ids = {
        m.mark_id for m in active_marks(reg, ident.entity_id, None, chapter, segment)
    }
    candidates: List[Dict[str, Any]] = []
    for lk in _ordered_entity_looks(reg, ident.entity_id):
        if not _look_visible(lk, chapter):
            continue
        score = 0
        reasons: List[str] = []
        lk_pt = (int(lk.from_point.chapter), int(lk.from_point.segment or 1))
        if lk_pt <= point:
            score += 1
            reasons.append(f"from Ch{lk.from_point.chapter}")
        if seg_mode == "flashback" and seg_era and lk.era == seg_era:
            score += 5
            reasons.append(f"era={seg_era}")
        matched_marks = active_mark_ids & set(lk.marks_added or [])
        if matched_marks:
            score += 3
            reasons.append(f"marks={','.join(sorted(matched_marks))}")
        if script_text and lk.label and lk.label in script_text:
            score += 2
            reasons.append(f"script:{lk.label}")
        if lk.variant_type == "base":
            score += 1
            reasons.append("base")
        candidates.append(
            {
                "look_uid": lk.uid,
                "look_id": lk.look_id,
                "variant_type": lk.variant_type,
                "label": lk.label,
                "score": score,
                "evidence": "；".join(reasons) or "available",
            }
        )
    candidates.sort(key=lambda c: (-c["score"], c["look_uid"]))
    return candidates


def derive_ref_needs(
    project: str,
    chapter: int,
    segment: int,
    *,
    storyboard: Optional[Dict[str, Any]] = None,
    registry: Optional[AssetRegistry] = None,
    media_index: Optional[Dict[str, Dict[MediaRole, List[Dict[str, Any]]]]] = None,
) -> RefNeeds:
    """§10.3 确定性推导段级额外参考视图需求（不调用 LLM）。"""
    sb = storyboard if storyboard is not None else load_storyboard(project, int(chapter))
    if not isinstance(sb, dict):
        return RefNeeds()
    seg = next(
        (s for s in (sb.get("segments") or []) if isinstance(s, dict) and int(s.get("segment_id") or 0) == int(segment)),
        None,
    )
    if not seg:
        return RefNeeds()

    reg = registry if registry is not None else asset_store.load_registry(project, strict=False)
    subjects = [s for s in (seg.get("subjects") or []) if isinstance(s, dict) and not s.get("text_only")]
    kinds = set()
    used_uids: List[str] = []
    for subj in subjects:
        eid = _resolve_subject_entity_id(reg, subj)
        ident = reg.identities.get(eid) if eid else None
        if ident:
            kinds.add(ident.kind)
        elif subj.get("code"):
            try:
                kinds.add(asset_codes.kind_for_code(str(subj["code"])))
            except asset_codes.InvalidAssetCode:
                pass
        if subj.get("look_uid"):
            used_uids.append(str(subj["look_uid"]))

    shots = [sh for sh in (seg.get("shots") or []) if isinstance(sh, dict)]
    for sh in shots:
        for ov in sh.get("cast_overrides") or []:
            if isinstance(ov, dict) and ov.get("look_uid"):
                used_uids.append(str(ov["look_uid"]))

    has_char_or_group = (not subjects) or bool(kinds & {"character", "group"})
    has_scene = (not subjects) or ("scene" in kinds)

    full = False
    side = False
    back = False
    reverse = False
    state_action = False

    sub_area = str(seg.get("sub_area") or "").strip()
    if has_scene and sub_area in _REVERSE_SUB_AREAS:
        reverse = True

    for sh in shots:
        size = str(sh.get("size") or "").strip()
        move = str(sh.get("move") or "").strip()
        action = str(sh.get("action_cn") or "").strip()

        if has_char_or_group and (size in _FULL_SIZES or _FULL_ACTION_RE.search(action)):
            full = True
        if _SIDE_ACTION_RE.search(action) or _SIDE_MOVE_RE.search(move):
            side = True
        if _BACK_ACTION_RE.search(action):
            back = True
        if has_scene and _REVERSE_MOVE_RE.search(move):
            reverse = True
        if _STATE_VIEW_ACTION_RE.search(action):
            state_action = True

    state_view = False
    if state_action and used_uids:
        idx = media_index if media_index is not None else asset_media.index(project)
        for uid in used_uids:
            entry = asset_media.get(project, uid, "state_view", media_index=idx)
            if entry and entry.get("status") == "approved" and entry.get("integrity") == "ok":
                state_view = True
                break

    return RefNeeds(full=full, side=side, back=back, reverse=reverse, state_view=state_view)


def _cast_rank_for(project: str, ident: Identity) -> str:
    if ident.kind == "voice":
        return "voice"
    if ident.kind == "group":
        return "group"
    if ident.kind != "character":
        return ident.kind
    ledger = fsio.read_json(os.path.join(str(project or ""), "ledger.json"), default={})
    role_text = ""
    ref = str(ident.cast_ref or ident.canonical_name or "").strip()
    for ch in (ledger or {}).get("characters") or []:
        if isinstance(ch, dict) and str(ch.get("name") or "").strip() == ref:
            role_text = str(ch.get("role") or "")
            break
    if any(k in role_text for k in ("主角", "男主", "女主", "核心")):
        return "lead"
    if any(k in role_text for k in ("群演", "背景", "路人")):
        return "background"
    if any(k in role_text for k in ("配角", "反派", "重要")):
        return "support"
    return "support"


def _effective_media_digest(
    media_index: Dict[str, Dict[MediaRole, List[Dict[str, Any]]]],
    look_uid: str,
    chapter: int,
) -> Optional[str]:
    role_map = media_index.get(look_uid) or {}
    effective_rows: List[Dict[str, Any]] = []
    for role, entries in sorted(role_map.items()):
        for e in entries:
            if e.get("status") != "approved" or e.get("integrity") != "ok":
                continue
            if not e.get("slot_eligible", True):
                continue
            fk = e.get("frame_key")
            if role in ("first_frame", "last_frame"):
                if not isinstance(fk, dict) or int(fk.get("chapter") or 0) != int(chapter):
                    continue
            effective_rows.append(
                {
                    "role": role,
                    "media_id": e.get("media_id"),
                    "version": e.get("version"),
                    "sha256": e.get("sha256"),
                    "frame_key": fk,
                    "is_hero": bool(e.get("is_hero")),
                }
            )
    if not effective_rows:
        return None
    effective_rows.sort(key=lambda r: (str(r["role"]), str(r["media_id"])))
    return _sha_json(effective_rows)


def chapter_asset_deps(
    project: str,
    chapter: int,
    *,
    registry: Optional[AssetRegistry] = None,
    media_index: Optional[Dict[str, Dict[MediaRole, List[Dict[str, Any]]]]] = None,
) -> Dict[str, Any]:
    """§3.7 计算章节级 `asset_deps` 内容摘要。

    - `identities` 键一律取 `look.entity_id`（merge 后旧章自动随 target）；
    - 只覆盖本章实际使用的 looks 及其 `parent_uid` / `face_ref_uid`；
    - `from` / `look_id` / `code` / `master_sheet` 不进 digest。
    """
    reg = registry if registry is not None else asset_store.load_registry(project, strict=False)
    idx = media_index if media_index is not None else asset_media.index(project)
    used_casts = appearances_for(project, int(chapter), registry=reg)

    looks_to_include: Dict[str, Look] = {}
    queue: List[Look] = [lk for lk, _subj in used_casts]
    while queue:
        cur = queue.pop(0)
        if cur.uid in looks_to_include:
            continue
        looks_to_include[cur.uid] = cur
        if cur.parent_uid and cur.parent_uid in reg.looks:
            queue.append(reg.looks[cur.parent_uid])
        if cur.face_ref_uid and cur.face_ref_uid in reg.looks:
            queue.append(reg.looks[cur.face_ref_uid])

    identities_out: Dict[str, Dict[str, Any]] = {}
    looks_out: Dict[str, Dict[str, Any]] = {}
    media_out: Dict[str, Dict[str, Any]] = {}

    for uid in sorted(looks_to_include):
        lk = looks_to_include[uid]
        eid = lk.entity_id
        ident = reg.identities.get(eid)
        if ident and eid not in identities_out:
            if ident.cast_ref:
                from studio_core import cast_lock

                rec = cast_lock.record_from_ledger(project, ident.cast_ref)
                lock_hash = cast_lock.canonical_hash(rec) if rec is not None else None
            else:
                lock_hash = None
            voice_val = ident.prompt_locks.voice if ident.prompt_locks else ""
            pl_val = ident.prompt_locks.model_dump() if ident.prompt_locks else None
            gc_val = ident.group_count.model_dump() if ident.group_count else None
            identities_out[eid] = {
                "kind": ident.kind,
                "no_portrait": ident.no_portrait,
                "names_digest": asset_names.names_digest(ident.names),
                "lock_hash": lock_hash,
                "voice_digest": _sha_json(voice_val),
                "prompt_locks_digest": _sha_json(pl_val),
                "group_count_digest": _sha_json(gc_val),
                "cast_rank": _cast_rank_for(project, ident),
                "visible_in_chapter": _entity_visible(ident, int(chapter), allow_merged=False),
            }

        parent_digest = _effective_media_digest(idx, lk.parent_uid, int(chapter)) if lk.parent_uid else None
        face_digest = _effective_media_digest(idx, lk.face_ref_uid, int(chapter)) if lk.face_ref_uid else None
        looks_out[uid] = {
            "entity_id": eid,
            "variant_type": lk.variant_type,
            "design_text_digest": _sha_json(lk.design_text),
            "variation_text_digest": _sha_json(lk.variation_text),
            "marks_added": sorted(lk.marks_added or []),
            "concealed_marks": sorted(lk.concealed_marks or []),
            "conceal": bool(lk.conceal),
            "parent_uid": lk.parent_uid,
            "parent_media_digest": parent_digest,
            "face_ref_uid": lk.face_ref_uid,
            "face_ref_media_digest": face_digest,
            "era": lk.era,
            "fact_status": lk.fact_status,
            "visible_in_chapter": _look_visible(lk, int(chapter)),
        }

        roles_digest = _effective_media_digest(idx, uid, int(chapter))
        if roles_digest is not None:
            media_out[uid] = {"roles_digest": roles_digest}

    body = {
        "schema_version": 2,
        "identities": identities_out,
        "looks": looks_out,
        "media": media_out,
    }
    asset_digest = _sha_json(body)
    model = AssetDeps(
        schema_version=2,
        identities=identities_out,
        looks=looks_out,
        media=media_out,
        asset_digest=asset_digest,
    )
    return model.model_dump()
