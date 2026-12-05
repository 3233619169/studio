#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""studio_core/asset_timeline.py — 时间线投影、look 解析、active_marks、needs 与 asset_deps。

只读消费 `asset_store`、`asset_media`、`storyboard_compiler.load_storyboard`、`project_meta`；
不写磁盘，不 import 旧版资产图管理或渲染模块。
"""

from __future__ import annotations

import hashlib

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
from studio_core.helpers import canonical_json as _canonical_json
from studio_core.contracts import (
    AssetDeps,
    AssetRegistry,
    CharacterTrait,
    Identity,
    Look,
    Mark,
    MediaRole,
    RefNeeds,
)
from studio_core.storyboard_compiler import load_storyboard

_FULL_SIZES = frozenset(("全景", "远景", "大全景"))
_FULL_ACTION_RE = re.compile(
    r"全身|走远|站起|奔驰|走路|行走|步行|走近|走来|走出|走进|离去|迈步|跛|瘸|拄拐|轮椅|义肢|"
    r"奔跑|小跑|踱步|起立|转身走|walk|limp|cane|wheelchair",
    re.IGNORECASE)
# 「涉移动/站立」判定：force_full_body_for_motion 时的宽松动作面
_MOTION_STANCE_RE = re.compile(
    r"走|步|行|跑|奔|冲|退|迈|踏|跨|转|移动|移步|站|立|起身|起立|走来|走近|离去|"
    r"walk|step|run|move|stand|rise|approach|turn|enter|exit",
    re.IGNORECASE)
_SIDE_ACTION_RE = re.compile(r"侧身|侧脸|侧对|斜侧")
_SIDE_MOVE_RE = re.compile(r"横移|环绕")
_BACK_ACTION_RE = re.compile(r"背对|背影|转身离去|走向深处")
# 反打与俯瞰是正交机位：反打=水平公转 180°，俯瞰=只抬俯仰角。分开推导，各自成槽。
_REVERSE_SUB_AREAS = frozenset(("反打", "越轴"))
_HIGH_SUB_AREAS = frozenset(("俯瞰", "俯拍", "高位"))
_REVERSE_MOVE_RE = re.compile(r"越轴|环绕")
_HIGH_MOVE_RE = re.compile(r"俯拍|俯瞰|升降|升起")
_REVERSE_ANGLE_RE = re.compile(r"反打|过肩")
_HIGH_ANGLE_RE = re.compile(r"俯拍|俯视|高机位")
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


def resolve_active_traits_for_entity(
    ident: Identity,
    chapter: int,
    segment: Optional[int] = None,
) -> List[CharacterTrait]:
    """实体视角的活跃 traits：与 `active_marks` 相同的 `[since, clear)` 半开区间。"""
    point = (int(chapter), int(segment or 1))
    rows: List[CharacterTrait] = []
    for t in ident.traits:
        since_pt = (int(t.since.chapter), int(t.since.segment or 1))
        if point < since_pt:
            continue
        if t.clear is not None:
            clear_pt = (int(t.clear.chapter), int(t.clear.segment or 1))
            if point >= clear_pt:
                continue
        rows.append(t)
    return rows


def active_traits(
    registry: AssetRegistry,
    entity_id: str,
    chapter: int,
    segment: Optional[int] = None,
) -> List[CharacterTrait]:
    """registry 视角的活跃 traits（merge 后自动跟随 target 身份）。"""
    ident = _follow_target_identity(registry, entity_id) or registry.identities.get(entity_id)
    if not ident:
        return []
    return resolve_active_traits_for_entity(ident, int(chapter), segment)


# trait 触发场景 → 确定性中英双语动作词（分镜/提示词按镜触发补强用）
_TRAIT_TRIGGER_RES: Dict[str, "re.Pattern[str]"] = {
    "locomotion": re.compile(
        r"走|步|行|跑|奔|冲|退|迈|踏|进|出|转|跨|爬|登|落|瘸|跛|拐|踱|起立|起身|走近|走进|走出|离去|"
        r"\b(walk|walks|walking|step|steps|limp|limps|limping|drag|run|runs|stride|strides|"
        r"enter|enters|exit|exits|turn|turns|cross|approach|retreat|hobble)\b",
        re.IGNORECASE),
    "standing": re.compile(
        r"站|立|停|守|对峙|伫立|\b(stand|stands|standing|rise|rises|wait|halt)\b",
        re.IGNORECASE),
    "hand_action": re.compile(
        r"拿|抓|握|递|接|端|写|举|拔|挥|拍|推|拉|摸|持|拄|"
        r"\b(hold|holds|grab|grabs|pick|write|draw|lift|reach|grip|grips|lean|leaning)\b",
        re.IGNORECASE),
    "speaking": re.compile(
        r"说|讲|喊|叫|问|答|笑|哭|喘|低语|开口|"
        r"\b(speak|speaks|say|says|talk|whisper|shout|murmur)\b",
        re.IGNORECASE),
    "listening": re.compile(
        r"听|侧耳|循声|回头|\b(listen|listens|hear|hears|turn)\b",
        re.IGNORECASE),
    "closeup_face": re.compile(
        r"特写|近景|盯|看|凝视|注视|眯|眨|闭眼|"
        r"\b(close-up|closeup|gaze|look|looks|stare|stares|eyes|eye)\b",
        re.IGNORECASE),
}
_CLOSEUP_SHOT_SIZES = frozenset(("特写", "大特写", "近景"))


def trait_matches_action(trait: CharacterTrait, text: str, shot_size: str = "") -> bool:
    """判断某镜动作文本是否命中 trait 的触发场景（`always` 恒真）。"""
    if "always" in trait.triggers:
        return True
    norm_text = str(text or "")
    if shot_size in _CLOSEUP_SHOT_SIZES and "closeup_face" in trait.triggers:
        return True
    for trigger in trait.triggers:
        if trigger == "always":
            return True
        if trigger == "closeup_face":
            if _TRAIT_TRIGGER_RES["closeup_face"].search(norm_text):
                return True
            continue
        pattern = _TRAIT_TRIGGER_RES.get(trigger)
        if pattern is not None and pattern.search(norm_text):
            return True
    return False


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
    force_full_body_for_motion: bool = False,
) -> RefNeeds:
    """§10.3 确定性推导段级额外参考视图需求（不调用 LLM）。

    `force_full_body_for_motion=True`（本段主体携带 `requires_full_body` 活跃
    trait，由调用方传入）时，任何涉移动/站立的动作镜都强制索取
    `full_body_proportion`（R2 全身参考），避免 R1 半身图补全健康双腿。
    """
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
    high = False
    state_action = False

    sub_area = str(seg.get("sub_area") or "").strip()
    if has_scene and sub_area in _REVERSE_SUB_AREAS:
        reverse = True
    if has_scene and sub_area in _HIGH_SUB_AREAS:
        high = True

    for sh in shots:
        size = str(sh.get("size") or "").strip()
        move = str(sh.get("move") or "").strip()
        action = str(sh.get("action_cn") or "").strip()
        angle = str(sh.get("angle") or "").strip()

        if has_char_or_group and (size in _FULL_SIZES or _FULL_ACTION_RE.search(action)):
            full = True
        if (
            force_full_body_for_motion
            and has_char_or_group
            and (_FULL_ACTION_RE.search(action) or _MOTION_STANCE_RE.search(action))
        ):
            full = True
        if _SIDE_ACTION_RE.search(action) or _SIDE_MOVE_RE.search(move):
            side = True
        if _BACK_ACTION_RE.search(action):
            back = True
        if has_scene and (_REVERSE_MOVE_RE.search(move) or _REVERSE_ANGLE_RE.search(angle)):
            reverse = True
        if has_scene and (_HIGH_MOVE_RE.search(move) or _HIGH_ANGLE_RE.search(angle)):
            high = True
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

    return RefNeeds(full=full, side=side, back=back, reverse=reverse, high=high, state_view=state_view)


def format_storyboard_assets_context(
    project_dir: str,
    chapter: int,
    segment: Optional[int] = None,
    limit: int = 60,
) -> str:
    """分镜导演上下文：全量资产结构化卡片（本章出场优先，取消 [:15]/[:12] 强截断）。

    为每个角色输出持久 traits / 活跃 marks / 音色 / 造型摘要，供分镜 LLM 把
    人物体征落进具体动作与神态；场景/道具输出一行摘要。
    """
    reg = asset_store.load_registry(project_dir, strict=False)
    if not reg.identities:
        return ""

    seg = int(segment or 1)
    in_chapter: List[Identity] = []
    others: List[Identity] = []
    for ident in sorted(reg.identities.values(), key=lambda x: x.base_code):
        if ident.merged_into or ident.status != "active":
            continue
        ent_looks = [lk for lk in reg.looks.values() if lk.entity_id == ident.entity_id]
        visible = bool(ent_looks) and any(int(lk.from_point.chapter) <= int(chapter) for lk in ent_looks)
        has_state = bool(resolve_active_traits_for_entity(ident, int(chapter), seg)) or bool(
            active_marks(reg, ident.entity_id, None, int(chapter), seg)
        )
        if visible or has_state:
            in_chapter.append(ident)
        else:
            others.append(ident)

    ordered = (in_chapter + others)[:max(1, int(limit))]

    def _active_look(eid: str) -> Optional[Look]:
        try:
            res = resolve_look(reg, eid, int(chapter), seg)
        except ValueError:
            res = None
        return res.look if res is not None else None

    lines: List[str] = []
    for ident in ordered:
        code = ident.base_code
        aliases = [n.text for n in ident.names if n.kind != "canonical" and n.text != ident.canonical_name]
        alias_txt = "（别名：%s）" % "、".join(aliases[:4]) if aliases else ""
        if ident.kind in ("character", "group"):
            look = _active_look(ident.entity_id)
            look_txt = "%s %s" % (look.look_id, look.label) if look else "未定妆"
            voice = ident.prompt_locks.voice.strip() if ident.prompt_locks else ""
            aff_txt = ""
            if ident.affiliation is not None:
                org = reg.organizations.get(ident.affiliation.org_id or "")
                org_name = ident.affiliation.org_name or (org.name if org else "")
                rank = ident.affiliation.rank or ""
                status = ident.affiliation.membership_status or "unknown"
                if org_name or rank:
                    aff_txt = f"｜势力：{org_name}/{rank}/{status}"
            costume_txt = ""
            if look is not None and getattr(look, "costume_look_uid", None):
                cos_lk = reg.looks.get(str(look.costume_look_uid))
                cos_ident = reg.identities.get(cos_lk.entity_id) if cos_lk else None
                if cos_ident is not None:
                    costume_txt = f"｜制式服饰：{cos_ident.base_code} {cos_ident.canonical_name}"
            lines.append(
                "- %s：%s%s｜当前造型：%s%s%s｜音色：%s"
                % (code, ident.canonical_name, alias_txt, look_txt, aff_txt, costume_txt, voice or "未定")
            )
            traits = resolve_active_traits_for_entity(ident, int(chapter), seg)
            for t in traits:
                trigger = "+".join(t.triggers)
                lines.append(
                    "  · 持久特征[必须体现在相关动作/神态/声音中]：%s -> %s (trigger=%s%s)"
                    % (t.label_cn, t.visual_cue_cn or t.label_cn, trigger,
                       ", requires_full_body" if t.requires_full_body else "")
                )
            marks = active_marks(reg, ident.entity_id, look, int(chapter), seg)
            for m in marks:
                lines.append("  · 当前阶段状态：%s · %s (%s)" % (m.zone, m.label, m.severity))
            summary = ""
            if look is not None:
                summary = str(look.design_text or "").strip()
            if not summary and ident.prompt_locks:
                summary = str(ident.prompt_locks.face or ident.prompt_locks.body or "").strip()
            if summary:
                lines.append("  · 外观摘要：%s" % summary[:120])
        else:
            look = _active_look(ident.entity_id)
            summary = str(look.design_text or "").strip()[:120] if look is not None else ""
            lines.append("- %s：%s%s｜%s" % (code, ident.canonical_name, alias_txt, summary or "未定妆"))

    return "\n".join(lines)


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
        if getattr(cur, "costume_look_uid", None) and cur.costume_look_uid in reg.looks:
            queue.append(reg.looks[cur.costume_look_uid])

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
        costume_uid = getattr(lk, "costume_look_uid", None)
        costume_lk = reg.looks.get(costume_uid) if costume_uid else None
        costume_digest = _effective_media_digest(idx, costume_uid, int(chapter)) if costume_uid else None
        costume_design_digest = _sha_json(costume_lk.design_text) if costume_lk is not None else None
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
            "costume_look_uid": costume_uid,
            "costume_design_text_digest": costume_design_digest,
            "costume_media_digest": costume_digest,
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
