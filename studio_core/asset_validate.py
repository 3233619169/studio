#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""studio_core/asset_validate.py — AR1–AR11 纯函数门禁校验引擎。

只接受 `AssetRegistryView`（及可选 `media_index` / `storyboard` / `project_meta`）；
不反向 import `asset_media` / `asset_store` / `asset_timeline`。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

from studio_core import asset_codes, asset_names
from studio_core.contracts import (
    AssetRegistryView,
    Finding,
    FrameKey,
    Identity,
    Look,
    MediaRole,
    RefPlan,
)

MODEL_LIMITS = {
    "h3": 9,
    "seedance20": 9,
    "seedance25": 30,
    "seedance25_flash": 10,
}
HERO_ROLES = frozenset(("appearance", "location", "prop_form", "crowd_uniform"))
FRAME_ROLES = frozenset(("first_frame", "last_frame"))


def _finding(
    code: str,
    level: str,
    message: str,
    *,
    entity_id: Optional[str] = None,
    look_uid: Optional[str] = None,
    role: Optional[MediaRole] = None,
) -> Dict[str, Any]:
    return Finding(
        code=code,
        level=level,  # type: ignore[arg-type]
        message=message,
        entity_id=entity_id,
        look_uid=look_uid,
        role=role,
    ).model_dump()


def validate_registry(view: AssetRegistryView) -> List[Dict[str, Any]]:
    """AR1 / AR2 / AR8 / AR10 — 注册表内部不变量校验。"""
    findings: List[Dict[str, Any]] = []
    seen_base_codes: Dict[str, str] = {}
    confirmed_name_owner: Dict[tuple[str, str], str] = {}

    for eid, ident in sorted(view.identities.items()):
        # AR1 base_code 唯一 & VOICE 约束
        if ident.base_code in seen_base_codes:
            findings.append(
                _finding(
                    "asset.identity.cardinality",
                    "FAIL",
                    f"base_code {ident.base_code} 被多个身份占用 ({seen_base_codes[ident.base_code]} vs {eid})",
                    entity_id=eid,
                )
            )
        seen_base_codes[ident.base_code] = eid

        if ident.kind == "voice" and not ident.no_portrait:
            findings.append(
                _finding(
                    "asset.identity.cardinality",
                    "FAIL",
                    f"VOICE 身份 {eid} 必须设置 no_portrait=true",
                    entity_id=eid,
                )
            )

        canon = [n for n in ident.names if n.kind == "canonical"]
        if len(canon) != 1 or not canon[0].confirmed or canon[0].text != ident.canonical_name:
            findings.append(
                _finding(
                    "asset.identity.cardinality",
                    "FAIL",
                    f"身份 {eid} canonical_name 与 names[kind=canonical] 不一致",
                    entity_id=eid,
                )
            )

        if ident.status == "active" and not ident.merged_into:
            for ne in ident.names:
                if ne.confirmed and ne.kind in ("canonical", "alias"):
                    key = (ident.kind, asset_names.normalize_name(ne.text))
                    prev = confirmed_name_owner.get(key)
                    if prev and prev != eid:
                        prev_ent = view.identities[prev]
                        if eid not in prev_ent.distinct_from and prev not in ident.distinct_from:
                            findings.append(
                                _finding(
                                    "asset.identity.cardinality",
                                    "FAIL",
                                    f"同类别已确认名称重名: {ne.text!r} ({prev} vs {eid})",
                                    entity_id=eid,
                                )
                            )
                    confirmed_name_owner.setdefault(key, eid)

        ent_looks = [l for l in view.looks.values() if l.entity_id == eid]
        if ident.kind == "voice" or ident.no_portrait:
            if ent_looks:
                findings.append(
                    _finding(
                        "asset.identity.cardinality",
                        "FAIL",
                        f"VOICE/无像身份 {eid} 不允许拥有 look",
                        entity_id=eid,
                    )
                )
        elif ident.status == "active" and not ident.merged_into:
            bases = [l for l in ent_looks if l.variant_type == "base" and l.status == "active"]
            if len(bases) != 1:
                findings.append(
                    _finding(
                        "asset.identity.cardinality",
                        "FAIL",
                        f"active 身份 {eid} 必须有且仅有 1 个 active base look（当前 {len(bases)}）",
                        entity_id=eid,
                    )
                )
            elif bases[0].look_id != ident.base_code:
                findings.append(
                    _finding(
                        "asset.look.valid",
                        "FAIL",
                        f"base look_id ({bases[0].look_id}) 必须等于 base_code ({ident.base_code})",
                        entity_id=eid,
                        look_uid=bases[0].uid,
                    )
                )

        if ident.kind == "group":
            for lk in ent_looks:
                if lk.variant_type in ("disguise", "form"):
                    findings.append(
                        _finding(
                            "asset.identity.cardinality",
                            "FAIL",
                            f"GRP 身份 {eid} 不允许 {lk.variant_type} look",
                            entity_id=eid,
                            look_uid=lk.uid,
                        )
                    )

        # AR10: 每父默认 1–5 look 规模告警
        non_base_active = [l for l in ent_looks if l.variant_type != "base" and l.status == "active"]
        if len(non_base_active) > 5:
            findings.append(
                _finding(
                    "asset.budget.scope",
                    "WARN",
                    f"身份 {eid} ({ident.canonical_name}) 活跃衍生造型达 {len(non_base_active)} 个，超出建议上限 5",
                    entity_id=eid,
                )
            )

        # AR8: mark 区间连续
        mark_ids = {m.mark_id for m in ident.marks}
        for m in ident.marks:
            if m.clear is not None:
                if (m.clear.chapter, m.clear.segment or 1) < (m.since.chapter, m.since.segment or 1):
                    findings.append(
                        _finding(
                            "asset.continuity.marks",
                            "FAIL",
                            f"{eid} 伤衣标记 {m.mark_id} clear 早于 since",
                            entity_id=eid,
                        )
                    )
                if m.target == "body" and (not m.clear.event.strip() or not m.clear.evidence.strip()):
                    findings.append(
                        _finding(
                            "asset.continuity.marks",
                            "FAIL",
                            f"{eid} body 标记 {m.mark_id} clear 必须带 event 与 evidence",
                            entity_id=eid,
                        )
                    )

        # AR2: look 合法性
        seen_look_ids: set[str] = set()
        seen_axis_from: set[tuple[str, int, int]] = set()
        for lk in ent_looks:
            if not asset_codes.UID_RE.fullmatch(lk.uid):
                findings.append(
                    _finding("asset.look.valid", "FAIL", f"非法 uid: {lk.uid}", entity_id=eid, look_uid=lk.uid)
                )
            try:
                asset_codes.parse_look_id(lk.look_id, expected_variant=lk.variant_type, expected_base=ident.base_code)
            except asset_codes.InvalidAssetCode as exc:
                findings.append(
                    _finding("asset.look.valid", "FAIL", str(exc), entity_id=eid, look_uid=lk.uid)
                )
            if lk.look_id in seen_look_ids:
                findings.append(
                    _finding("asset.look.valid", "FAIL", f"重复 look_id: {lk.look_id}", entity_id=eid, look_uid=lk.uid)
                )
            seen_look_ids.add(lk.look_id)

            if lk.variant_type != "base":
                parent = view.looks.get(lk.parent_uid or "")
                if not parent or parent.entity_id != eid or parent.variant_type != "base":
                    findings.append(
                        _finding("asset.look.valid", "FAIL", f"非 base look {lk.uid} parent_uid 无效", entity_id=eid, look_uid=lk.uid)
                    )
                elif asset_names.from_key(lk.from_point) < asset_names.from_key(parent.from_point):
                    findings.append(
                        _finding("asset.look.valid", "FAIL", f"look {lk.uid} from 早于 parent.from", entity_id=eid, look_uid=lk.uid)
                    )
                ax = (lk.variant_type, lk.from_point.chapter, lk.from_point.segment or 1)
                if ax in seen_axis_from:
                    findings.append(
                        _finding("asset.look.valid", "FAIL", f"look {lk.uid} 同轴同起止点重复", entity_id=eid, look_uid=lk.uid)
                    )
                seen_axis_from.add(ax)

            if lk.face_ref_uid:
                cur: Optional[str] = lk.face_ref_uid
                visited = {lk.uid}
                while cur:
                    if cur in visited:
                        findings.append(
                            _finding("asset.look.valid", "FAIL", f"look {lk.uid} face_ref_uid 成环", entity_id=eid, look_uid=lk.uid)
                        )
                        break
                    visited.add(cur)
                    ref_lk = view.looks.get(cur)
                    if not ref_lk or ref_lk.entity_id != eid or ref_lk.status != "active":
                        findings.append(
                            _finding("asset.look.valid", "FAIL", f"look {lk.uid} face_ref_uid 无效", entity_id=eid, look_uid=lk.uid)
                        )
                        break
                    if lk.era and ref_lk.era and lk.era != ref_lk.era and cur == lk.face_ref_uid:
                        findings.append(
                            _finding("asset.look.valid", "FAIL", f"look {lk.uid} face_ref_uid era 不一致", entity_id=eid, look_uid=lk.uid)
                        )
                        break
                    cur = ref_lk.face_ref_uid

            add_set = set(lk.marks_added)
            conc_set = set(lk.concealed_marks)
            if add_set & conc_set:
                findings.append(
                    _finding(
                        "asset.continuity.marks",
                        "FAIL",
                        f"look {lk.uid} marks_added 与 concealed_marks 冲突",
                        entity_id=eid,
                        look_uid=lk.uid,
                    )
                )
            unknown_m = (add_set | conc_set) - mark_ids
            if unknown_m:
                findings.append(
                    _finding(
                        "asset.continuity.marks",
                        "FAIL",
                        f"look {lk.uid} 引用未定义 mark: {sorted(unknown_m)}",
                        entity_id=eid,
                        look_uid=lk.uid,
                    )
                )

    return findings


def _is_entity_visible(ident: Identity, chapter: int, *, strict_new: bool) -> bool:
    if ident.merged_into:
        return not strict_new
    if ident.status == "active":
        return True
    if ident.status == "retired" and ident.retired_at_chapter is not None:
        return int(chapter) <= int(ident.retired_at_chapter)
    return False


def _is_look_visible(look: Look, chapter: int) -> bool:
    if look.status == "active":
        return True
    if look.status == "retired" and look.retired_at_chapter is not None:
        return int(chapter) <= int(look.retired_at_chapter)
    return False


def validate_storyboard_casting(
    view: AssetRegistryView,
    chapter: int,
    storyboard: Dict[str, Any],
    *,
    strict_new: bool = True,
) -> List[Dict[str, Any]]:
    """AR3 — 分镜段与逐镜 `cast_overrides` casting 校验。"""
    findings: List[Dict[str, Any]] = []
    segments = (storyboard or {}).get("segments") or []
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        seg_id = int(seg.get("segment_id") or 1)
        subjects = [s for s in (seg.get("subjects") or []) if isinstance(s, dict)]
        subject_eids: set[str] = set()
        seen_eids: set[str] = set()
        for subj in subjects:
            eid = str(subj.get("entity_id") or "").strip()
            if not eid:
                findings.append(
                    _finding("asset.casting.resolved", "FAIL", f"段 {seg_id} subject 缺 entity_id")
                )
                continue
            if eid in seen_eids:
                findings.append(
                    _finding(
                        "asset.casting.segment_change",
                        "FAIL",
                        f"段 {seg_id} 同实体 {eid} 在 subjects 重复出现，请改用 shots[].cast_overrides 或拆段",
                        entity_id=eid,
                    )
                )
                continue
            seen_eids.add(eid)
            ident = view.identities.get(eid)
            if not ident:
                findings.append(
                    _finding("asset.casting.resolved", "FAIL", f"段 {seg_id} 未知 entity_id: {eid}", entity_id=eid)
                )
                continue
            subject_eids.add(eid)

            if ident.merged_into and strict_new:
                findings.append(
                    _finding(
                        "asset.casting.merged_source",
                        "WARN",
                        f"段 {seg_id} 仍引用已合并身份 {eid}，保存时将改写为 {ident.merged_into}",
                        entity_id=eid,
                    )
                )
            elif not _is_entity_visible(ident, chapter, strict_new=strict_new):
                findings.append(
                    _finding(
                        "asset.casting.resolved",
                        "FAIL",
                        f"段 {seg_id} 身份 {eid} 在第 {chapter} 章已退场",
                        entity_id=eid,
                    )
                )
                continue

            if ident.no_portrait or subj.get("text_only"):
                continue

            uid = subj.get("look_uid")
            if not uid:
                if strict_new:
                    findings.append(
                        _finding(
                            "asset.casting.resolved",
                            "FAIL",
                            f"段 {seg_id} 实体 {eid} 缺 look_uid",
                            entity_id=eid,
                        )
                    )
                else:
                    findings.append(
                        _finding(
                            "asset.casting.explicit",
                            "WARN",
                            f"段 {seg_id} 实体 {eid} 缺 look_uid，将按 base 兜底",
                            entity_id=eid,
                        )
                    )
                continue

            lk = view.looks.get(str(uid))
            if not lk:
                findings.append(
                    _finding(
                        "asset.look_uid.unknown",
                        "FAIL",
                        f"段 {seg_id} 未知 look_uid: {uid}",
                        entity_id=eid,
                        look_uid=str(uid),
                    )
                )
                continue
            if lk.entity_id != eid and ident.merged_into != lk.entity_id:
                findings.append(
                    _finding(
                        "asset.casting.resolved",
                        "FAIL",
                        f"段 {seg_id} look_uid {uid} 属于 {lk.entity_id}，与 {eid} 跨实体不匹配",
                        entity_id=eid,
                        look_uid=str(uid),
                    )
                )
                continue
            if not _is_look_visible(lk, chapter):
                findings.append(
                    _finding(
                        "asset.casting.resolved",
                        "FAIL",
                        f"段 {seg_id} look_uid {uid} 在第 {chapter} 章已退场",
                        entity_id=eid,
                        look_uid=str(uid),
                    )
                )

        # 逐镜 cast_overrides 校验
        for sh in seg.get("shots") or []:
            if not isinstance(sh, dict):
                continue
            sh_no = sh.get("no")
            overrides = sh.get("cast_overrides") or []
            seen_ov_eid: set[str] = set()
            for ov in overrides:
                if not isinstance(ov, dict):
                    continue
                ov_eid = str(ov.get("entity_id") or "").strip()
                ov_uid = str(ov.get("look_uid") or "").strip()
                if ov_eid not in subject_eids:
                    findings.append(
                        _finding(
                            "asset.casting.resolved",
                            "FAIL",
                            f"段 {seg_id} 镜 {sh_no} cast_overrides 引用未出场的 entity_id: {ov_eid}",
                            entity_id=ov_eid or None,
                            look_uid=ov_uid or None,
                        )
                    )
                    continue
                if ov_eid in seen_ov_eid:
                    findings.append(
                        _finding(
                            "asset.casting.segment_change",
                            "FAIL",
                            f"段 {seg_id} 镜 {sh_no} 同一实体 {ov_eid} 有多条 cast_overrides",
                            entity_id=ov_eid,
                        )
                    )
                    continue
                seen_ov_eid.add(ov_eid)

                ov_lk = view.looks.get(ov_uid)
                ov_ident = view.identities.get(ov_eid)
                if not ov_lk:
                    findings.append(
                        _finding(
                            "asset.look_uid.unknown",
                            "FAIL",
                            f"段 {seg_id} 镜 {sh_no} 未知 look_uid: {ov_uid}",
                            entity_id=ov_eid,
                            look_uid=ov_uid or None,
                        )
                    )
                elif ov_lk.entity_id != ov_eid and (not ov_ident or ov_ident.merged_into != ov_lk.entity_id):
                    findings.append(
                        _finding(
                            "asset.casting.resolved",
                            "FAIL",
                            f"段 {seg_id} 镜 {sh_no} look_uid {ov_uid} 不属于 {ov_eid}",
                            entity_id=ov_eid,
                            look_uid=ov_uid,
                        )
                    )
                elif not _is_look_visible(ov_lk, chapter):
                    findings.append(
                        _finding(
                            "asset.casting.resolved",
                            "FAIL",
                            f"段 {seg_id} 镜 {sh_no} look_uid {ov_uid} 在第 {chapter} 章已退场",
                            entity_id=ov_eid,
                            look_uid=ov_uid,
                        )
                    )

        # 段内多 look 未由 cast_overrides 解释检查（如 subjects 虽不同 eid 但 action/其他字段无冲突；
        # 若 segment.frame_mode == "first_last" 且有 cast_overrides，属于 AR6 route 冲突）
        if seg.get("frame_mode") == "first_last":
            has_overrides = any(
                bool(sh.get("cast_overrides"))
                for sh in (seg.get("shots") or [])
                if isinstance(sh, dict)
            )
            non_text_subjects = [
                s for s in subjects
                if not s.get("text_only")
                and not (view.identities.get(str(s.get("entity_id") or "")) and view.identities[str(s.get("entity_id"))].no_portrait)
            ]
            if has_overrides or len(non_text_subjects) != 1 or (
                non_text_subjects and view.identities.get(str(non_text_subjects[0].get("entity_id") or ""))
                and view.identities[str(non_text_subjects[0]["entity_id"])].kind != "character"
            ):
                findings.append(
                    _finding(
                        "asset.feed.route_conflict",
                        "FAIL",
                        f"段 {seg_id} frame_mode=first_last 仅允许单角色且禁止 scene/prop 或 cast_overrides",
                    )
                )

    return findings


def validate_evidence_window(
    script_text: str,
    evidence: str,
    anchor: str = "",
    *,
    window_chars: int = 200,
    entity_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """AR4 — 揭露/伤衣增清证据必须在正文出现（若给 anchor，须在 anchor 200 字窗口内）。"""
    ev = str(evidence or "").strip()
    if not ev:
        return [
            _finding(
                "asset.resolution.evidence",
                "FAIL",
                "缺少正文原文依据 (evidence)",
                entity_id=entity_id,
            )
        ]
    body = str(script_text or "")
    if not body:
        return []
    pos = body.find(ev)
    if pos < 0:
        return [
            _finding(
                "asset.resolution.evidence",
                "FAIL",
                f"evidence {ev[:30]!r} 不是剧本正文子串",
                entity_id=entity_id,
            )
        ]
    if anchor:
        lo = max(0, pos - window_chars)
        hi = min(len(body), pos + len(ev) + window_chars)
        if anchor not in body[lo:hi]:
            return [
                _finding(
                    "asset.resolution.evidence",
                    "FAIL",
                    f"evidence 与目标 {anchor!r} 不在 {window_chars} 字窗口内",
                    entity_id=entity_id,
                )
            ]
    return []


def validate_look_lineage(
    view: AssetRegistryView,
    look_uid: str,
    *,
    media_index: Optional[Dict[str, Dict[MediaRole, List[Dict[str, Any]]]]] = None,
    project: Optional[str] = None,
    for_generation: bool = True,
) -> List[Dict[str, Any]]:
    """AR9 — 生成/审图前校验 look lineage、cast_ref、source_lock_hash 与 variation_text。"""
    lk = view.looks.get(look_uid)
    if not lk:
        return [_finding("asset.look_uid.unknown", "FAIL", f"未知 look_uid: {look_uid}", look_uid=look_uid)]
    ident = view.identities.get(lk.entity_id)
    if not ident:
        return [_finding("asset.identity.cardinality", "FAIL", f"look {look_uid} 所属身份不存在", entity_id=lk.entity_id, look_uid=look_uid)]

    findings: List[Dict[str, Any]] = []
    if ident.kind == "character":
        if not ident.cast_ref:
            findings.append(
                _finding("asset.lineage.verified", "FAIL", f"角色 {ident.canonical_name} 缺 cast_ref，禁止生图", entity_id=ident.entity_id, look_uid=look_uid)
            )
        elif project and ident.prompt_locks and ident.prompt_locks.source_lock_hash:
            from studio_core import cast_lock

            rec = cast_lock.record_from_ledger(project, ident.cast_ref)
            if rec is not None and cast_lock.canonical_hash(rec) != ident.prompt_locks.source_lock_hash:
                findings.append(
                    _finding(
                        "asset.prompt.stale",
                        "FAIL" if for_generation else "WARN",
                        f"角色 {ident.canonical_name} prompt_locks 与 ledger.cast 不一致，需重新填充提示词",
                        entity_id=ident.entity_id,
                        look_uid=look_uid,
                    )
                )

    if ident.prompt_locks and ident.prompt_locks.fact_status == "proposal" and for_generation:
        findings.append(
            _finding("asset.lineage.verified", "FAIL", f"{ident.canonical_name} prompt_locks 仍为 proposal 状态", entity_id=ident.entity_id, look_uid=look_uid)
        )

    is_first_era_bootstrap = bool(lk.variant_type != "base" and lk.era and not lk.face_ref_uid and lk.fact_status == "proposal")
    if lk.fact_status == "proposal" and for_generation and not is_first_era_bootstrap:
        findings.append(
            _finding("asset.lineage.verified", "FAIL", f"look {look_uid} 仍为 proposal 状态，需先确认", entity_id=ident.entity_id, look_uid=look_uid)
        )
    elif is_first_era_bootstrap:
        findings.append(
            _finding("asset.lineage.verified", "WARN", f"首个 {lk.era} 年龄造型无同 era face_ref，按 bootstrap 放行", entity_id=ident.entity_id, look_uid=look_uid)
        )

    if lk.variant_type != "base":
        if for_generation and not lk.variation_text.strip():
            findings.append(
                _finding("asset.lineage.verified", "FAIL", f"非 base look {look_uid} 缺 variation_text", entity_id=ident.entity_id, look_uid=look_uid)
            )
        parent = view.looks.get(lk.parent_uid or "")
        if not parent or parent.entity_id != lk.entity_id or parent.status != "active":
            findings.append(
                _finding("asset.lineage.verified", "FAIL", f"非 base look {look_uid} 缺少同实体 active parent", entity_id=ident.entity_id, look_uid=look_uid)
            )
        else:
            if asset_names.from_key(parent.from_point) > asset_names.from_key(lk.from_point):
                findings.append(
                    _finding("asset.lineage.verified", "FAIL", f"parent.from 晚于 child.from ({look_uid})", entity_id=ident.entity_id, look_uid=look_uid)
                )
            if media_index is not None:
                p_entries = (media_index.get(parent.uid) or {}).get("appearance") or []
                has_p_approved = any(e.get("status") == "approved" and e.get("integrity") == "ok" for e in p_entries)
                if not has_p_approved and ident.kind in ("character", "group"):
                    findings.append(
                        _finding(
                            "asset.lineage.verified",
                            "FAIL",
                            f"非 base look {look_uid} 的父图 {parent.uid} 尚未 approved",
                            entity_id=ident.entity_id,
                            look_uid=parent.uid,
                            role="appearance",
                        )
                    )

        if lk.face_ref_uid:
            face = view.looks.get(lk.face_ref_uid)
            if not face or face.entity_id != lk.entity_id or face.status != "active":
                findings.append(
                    _finding("asset.lineage.verified", "FAIL", f"face_ref_uid {lk.face_ref_uid} 非同实体 active look", entity_id=ident.entity_id, look_uid=look_uid)
                )
            elif lk.era and face.era and lk.era != face.era:
                findings.append(
                    _finding("asset.lineage.verified", "FAIL", f"face_ref_uid {lk.face_ref_uid} era 与 {look_uid} 不一致", entity_id=ident.entity_id, look_uid=look_uid)
                )
            elif media_index is not None:
                f_entries = (media_index.get(face.uid) or {}).get("appearance") or []
                if not any(e.get("status") == "approved" and e.get("integrity") == "ok" for e in f_entries):
                    findings.append(
                        _finding(
                            "asset.lineage.verified",
                            "WARN",
                            f"face_ref_uid {face.uid} 尚无 approved appearance",
                            entity_id=ident.entity_id,
                            look_uid=face.uid,
                            role="appearance",
                        )
                    )
    return findings


def validate_media_ready(
    view: AssetRegistryView,
    look_uids: Sequence[str],
    media_index: Dict[str, Dict[MediaRole, List[Dict[str, Any]]]],
    *,
    material_mode: str = "M1",
    for_export: bool = False,
) -> List[Dict[str, Any]]:
    """AR7 + AR11 — 检查选中 look 的 hero video_ready、merge_media_pending 与 provider_policy。"""
    findings: List[Dict[str, Any]] = []
    pending_uids = {
        uid
        for p in view.merge_media_pending
        for uid in p.target_look_uids
    }

    for uid in look_uids:
        lk = view.looks.get(uid)
        ident = view.identities.get(lk.entity_id) if lk else None
        if not lk or not ident:
            continue
        if ident.kind == "voice" or ident.no_portrait:
            continue

        if uid in pending_uids:
            findings.append(
                _finding(
                    "asset.media.ready",
                    "FAIL",
                    f"造型 {uid} 处于换角待失效队列 (merge_media_pending)，禁止出片",
                    entity_id=ident.entity_id,
                    look_uid=uid,
                )
            )
            continue

        role_map = media_index.get(uid) or {}
        hero_role: MediaRole = {
            "character": "appearance",
            "scene": "location",
            "prop": "prop_form",
            "group": "crowd_uniform",
        }.get(ident.kind, "appearance")  # type: ignore[assignment]

        entries = role_map.get(hero_role) or []
        ready = any(
            e.get("is_hero") and e.get("status") == "approved" and e.get("integrity") == "ok"
            for e in entries
        )

        # AR11 provider_policy 检查
        for r, r_entries in role_map.items():
            for e in r_entries:
                if e.get("status") != "approved":
                    continue
                pol = e.get("provider_policy", "unknown")
                if pol == "real_face_unauthorized":
                    findings.append(
                        _finding(
                            "asset.provider.policy",
                            "FAIL",
                            f"{uid} {r} 含未授权真人脸 (real_face_unauthorized)",
                            entity_id=ident.entity_id,
                            look_uid=uid,
                            role=r,
                        )
                    )
                elif pol == "unknown":
                    findings.append(
                        _finding(
                            "asset.provider.policy",
                            "WARN",
                            f"{uid} {r} provider_policy 为 unknown",
                            entity_id=ident.entity_id,
                            look_uid=uid,
                            role=r,
                        )
                    )

        if not ready and material_mode != "M0":
            level = "FAIL" if (material_mode == "M2" or for_export) else "WARN"
            findings.append(
                _finding(
                    "asset.media.ready",
                    level,
                    f"造型 {uid} ({lk.look_id}) 缺 video_ready {hero_role} 主图",
                    entity_id=ident.entity_id,
                    look_uid=uid,
                    role=hero_role,
                )
            )
    return findings


def validate_ref_plan(
    plan: RefPlan | Dict[str, Any],
    *,
    project_aspect_ratio: str = "16:9",
    media_index: Optional[Dict[str, Dict[MediaRole, List[Dict[str, Any]]]]] = None,
) -> List[Dict[str, Any]]:
    """AR6 — 校验 RefPlan 槽位上限、route 互斥、frame_key 与画幅。"""
    findings: List[Dict[str, Any]] = []
    if isinstance(plan, RefPlan):
        p = plan
    else:
        p = RefPlan.model_validate(plan)

    limit = MODEL_LIMITS.get(p.model, 9)
    if len(p.slots) > limit:
        findings.append(
            _finding(
                "asset.feed.lineage_budget",
                "FAIL",
                f"模型 {p.model} 槽位数 {len(p.slots)} 超出上限 {limit}",
            )
        )

    for slot in p.slots:
        if slot.role == "master_sheet":
            findings.append(
                _finding(
                    "asset.feed.budget",
                    "FAIL",
                    f"槽位 {slot.slot} 禁止放入 master_sheet",
                    look_uid=slot.look_uid,
                    role=slot.role,
                )
            )
        if p.route == "frame" and slot.role not in FRAME_ROLES:
            findings.append(
                _finding(
                    "asset.feed.route_conflict",
                    "FAIL",
                    f"route=frame 禁止混入非帧角色 {slot.role}",
                    look_uid=slot.look_uid,
                    role=slot.role,
                )
            )
        if p.route == "reference" and slot.role == "first_frame":
            findings.append(
                _finding(
                    "asset.feed.route_conflict",
                    "FAIL",
                    "route=reference 不允许使用 first_frame",
                    look_uid=slot.look_uid,
                    role=slot.role,
                )
            )
        if slot.role in FRAME_ROLES:
            if not isinstance(slot.frame_key, FrameKey):
                findings.append(
                    _finding(
                        "asset.feed.budget",
                        "FAIL",
                        f"帧槽位 {slot.slot} 缺少 FrameKey 对象",
                        look_uid=slot.look_uid,
                        role=slot.role,
                    )
                )
            if media_index is not None:
                entries = (media_index.get(slot.look_uid) or {}).get(slot.role) or []
                match_e = next((e for e in entries if e.get("media_id") == slot.media_id), None)
                if match_e and match_e.get("aspect_ratio") and match_e["aspect_ratio"] != project_aspect_ratio:
                    findings.append(
                        _finding(
                            "asset.feed.budget",
                            "FAIL",
                            f"帧 {slot.media_id} 画幅 {match_e['aspect_ratio']} 与项目 {project_aspect_ratio} 不一致",
                            look_uid=slot.look_uid,
                            role=slot.role,
                        )
                    )
    return findings


def validate_chapter(
    view: AssetRegistryView,
    chapter: int,
    *,
    storyboard: Optional[Dict[str, Any]] = None,
    media_index: Optional[Dict[str, Dict[MediaRole, List[Dict[str, Any]]]]] = None,
    material_mode: str = "M1",
    for_export: bool = False,
    strict_new: bool = False,
) -> List[Dict[str, Any]]:
    """汇总章级 AR1/AR2/AR3/AR7/AR8/AR9/AR10/AR11 检查。"""
    findings = validate_registry(view)
    if storyboard is not None:
        findings.extend(validate_storyboard_casting(view, chapter, storyboard, strict_new=strict_new))
        used_uids: List[str] = []
        for seg in storyboard.get("segments") or []:
            if not isinstance(seg, dict):
                continue
            for subj in seg.get("subjects") or []:
                if isinstance(subj, dict) and subj.get("look_uid") and not subj.get("text_only"):
                    if subj["look_uid"] not in used_uids:
                        used_uids.append(subj["look_uid"])
            for sh in seg.get("shots") or []:
                if not isinstance(sh, dict):
                    continue
                for ov in sh.get("cast_overrides") or []:
                    if isinstance(ov, dict) and ov.get("look_uid") and ov["look_uid"] not in used_uids:
                        used_uids.append(ov["look_uid"])
        for uid in used_uids:
            findings.extend(validate_look_lineage(view, uid, media_index=media_index, for_generation=False))
        if media_index is not None:
            findings.extend(
                validate_media_ready(view, used_uids, media_index, material_mode=material_mode, for_export=for_export)
            )
    return findings
