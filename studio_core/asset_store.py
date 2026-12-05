#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""asset_store.py — `assets/.asset_list.json` v2 唯一真源写者与快照管理。

约束：
- 只在 `fsio.lock_file(project, "registry")` 内写 `.asset_list.json`、历史快照和事件日志；
- 不调用 `asset_media` / `asset_timeline` / `asset_list`；
- 每次落盘先写 `.studio/registry_history/registry-v<rev>.json`（保留 3 版），再写快照，最后写事件日志。
"""

from __future__ import annotations

import datetime
import json
import os
import re
import uuid
from typing import Any, Dict, List, Optional, Sequence

from pydantic import ValidationError

from studio_core import asset_codes, asset_names, fsio, hashutil
from studio_core.helpers import now_iso as _now_iso
from studio_core.contracts import (
    AddDistinctFromOp,
    AddIdentityOp,
    AddLookOp,
    AddMarkOp,
    AddNameOp,
    AddTraitOp,
    AssetBatchMutationRequest,
    AssetBatchMutationResponse,
    AssetRegistry,
    CharacterTrait,
    ClearMarkOp,
    ClearTraitOp,
    ConfirmNameOp,
    Identity,
    Look,
    Mark,
    MergeIdentityOp,
    MergeMediaPending,
    NameEntry,
    OrganizationSpec,
    Proposal,
    RekeyLookOp,
    RekindIdentityOp,
    RemoveDistinctFromOp,
    RemoveTraitOp,
    RetireLookOp,
    SetProposalOp,
    SplitIdentityOp,
    UpdateIdentityOp,
    UpdateLookOp,
    UpdateTraitOp,
    UpsertOrganizationOp,
)

LIST_REL = os.path.join("assets", ".asset_list.json")
EVENTS_REL = os.path.join("assets", "registry_events.jsonl")
HISTORY_REL = os.path.join(".studio", "registry_history")
MIGRATION_REL = os.path.join(".studio", "migration.json")
HISTORY_KEEP = 3


class AssetRegistryCorrupt(ValueError):
    """`.asset_list.json` JSON 损坏或 schema 违法（HTTP 500）。"""


class AssetMigrationRequired(RuntimeError):
    """存在 v1 `.asset_list.json`，需先显式执行迁移（HTTP 409）。"""


class AssetRevisionConflict(RuntimeError):
    """CAS `expected_revision` 不匹配（HTTP 409）。"""


class AssetMigrationBusy(RuntimeError):
    """迁移态 `in_progress` 期间禁止常规写（HTTP 409）。"""


class AssetValidationError(ValueError):
    """域不变量校验失败（HTTP 422）。"""

    def __init__(self, message: str, findings: Optional[List[Dict[str, Any]]] = None, code: str = "asset.validation.failed"):
        super().__init__(message)
        self.findings = findings or [{"code": code, "level": "FAIL", "message": message}]
        self.code = code



def registry_path(project: str) -> str:
    return os.path.join(str(project or ""), LIST_REL)


def events_path(project: str) -> str:
    return os.path.join(str(project or ""), EVENTS_REL)


def history_dir(project: str) -> str:
    return os.path.join(str(project or ""), HISTORY_REL)


def _check_not_migrating(project: str) -> None:
    mig_path = os.path.join(str(project or ""), MIGRATION_REL)
    data = fsio.read_json(mig_path, default=None)
    if not isinstance(data, dict):
        return
    if data.get("state") != "in_progress":
        return
    exp = data.get("expires_at")
    if exp:
        try:
            exp_dt = datetime.datetime.fromisoformat(str(exp))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=datetime.timezone.utc)
            if datetime.datetime.now(exp_dt.tzinfo) > exp_dt:
                return
        except ValueError:
            pass
    raise AssetMigrationBusy("迁移正在进行中，禁止并发修改资产注册表")


def _read_raw_registry(project: str, *, strict: bool) -> Optional[Dict[str, Any]]:
    path = registry_path(project)
    if not os.path.isfile(path):
        if strict:
            raise AssetRegistryCorrupt(f"资产注册表不存在: {path}")
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise AssetRegistryCorrupt(f"资产注册表 JSON 损坏: {exc}") from exc
    if not isinstance(raw, dict):
        raise AssetRegistryCorrupt("资产注册表顶层必须是 JSON 对象")
    return raw


def load_registry(project: str, strict: bool = False) -> AssetRegistry:
    """加载 v2 注册表；损坏抛 `AssetRegistryCorrupt`，`strict=True` 时缺文件或 v1 也抛。"""
    raw = _read_raw_registry(project, strict=strict)
    if raw is None:
        return AssetRegistry()
    if raw.get("version") == 1:
        if strict:
            raise AssetMigrationRequired("检测到 v1 资产清单，请先执行迁移")
        return AssetRegistry()
    try:
        return AssetRegistry.model_validate(raw)
    except ValidationError as exc:
        raise AssetRegistryCorrupt(f"资产注册表 schema 校验失败: {exc}") from exc


def is_legacy_v1(project: str) -> bool:
    path = registry_path(project)
    if not os.path.isfile(path):
        return False
    raw = fsio.read_json(path, default=None)
    return isinstance(raw, dict) and raw.get("version") == 1


def _write_history_snapshot(project: str, rev: int) -> None:
    path = registry_path(project)
    if not os.path.isfile(path):
        return
    hdir = history_dir(project)
    os.makedirs(hdir, exist_ok=True)
    snap_path = os.path.join(hdir, f"registry-v{int(rev)}.json")
    try:
        with open(path, "rb") as rf:
            data = rf.read()
        fsio.write_bytes_atomic(snap_path, data)
    except OSError:
        return
    files: List[tuple[int, str]] = []
    for name in os.listdir(hdir):
        m = re.fullmatch(r"registry-v(\d+)\.json", name)
        if m:
            files.append((int(m.group(1)), os.path.join(hdir, name)))
    files.sort(key=lambda pair: pair[0])
    while len(files) > HISTORY_KEEP:
        _r, old_path = files.pop(0)
        try:
            os.remove(old_path)
        except OSError:
            pass


def read_events(project: str) -> List[Dict[str, Any]]:
    path = events_path(project)
    if not os.path.isfile(path):
        return []
    rows: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                    if isinstance(item, dict):
                        rows.append(item)
                except ValueError:
                    continue
    except OSError:
        return []
    return rows


def event_head(project: str) -> Optional[str]:
    events = read_events(project)
    return str(events[-1]["event_id"]) if events and "event_id" in events[-1] else None


def _append_event(
    project: str,
    event_type: str,
    before_revision: int,
    after_revision: int,
    payload: Dict[str, Any],
    actor: str = "api",
) -> str:
    existing = read_events(project)
    next_seq = len(existing) + 1
    ev_id = f"EV-{next_seq:06d}"
    entry = {
        "event_id": ev_id,
        "at": _now_iso(),
        "type": event_type,
        "before_revision": int(before_revision),
        "after_revision": int(after_revision),
        "payload": payload,
        "actor": actor,
    }
    epath = events_path(project)
    os.makedirs(os.path.dirname(epath), exist_ok=True)
    line = json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
    old = fsio.read_text(epath, default="", swallow_decode=True)
    fsio.write_atomic(epath, old + line)
    return ev_id


def _save_snapshot(project: str, registry: AssetRegistry, before_rev: int) -> None:
    _write_history_snapshot(project, before_rev)
    payload = registry.model_dump(by_alias=True)
    fsio.atomic_json(registry_path(project), payload)


def ensure_empty_v2(project: str) -> AssetRegistry:
    """无注册表时初始化空 v2；已有 v2 直接返回；存在 v1 抛 `AssetMigrationRequired`。"""
    with fsio.lock_file(project, "registry"):
        path = registry_path(project)
        if not os.path.isfile(path):
            reg = AssetRegistry()
            fsio.atomic_json(path, reg.model_dump(by_alias=True))
            return reg
        return load_registry(project, strict=True)


def replace_registry(
    project: str,
    registry: AssetRegistry,
    *,
    event_type: str = "migration",
    payload: Optional[Dict[str, Any]] = None,
    actor: str = "migration",
) -> AssetRegistry:
    """迁移专用：持 registry 锁直接替换快照并写历史与审计事件。"""
    with fsio.lock_file(project, "registry"):
        old_rev = 0
        path = registry_path(project)
        if os.path.isfile(path):
            raw = fsio.read_json(path, default={})
            if isinstance(raw, dict):
                old_rev = int(raw.get("revision") or 0)
        validated = AssetRegistry.model_validate(registry.model_dump(by_alias=True))
        _save_snapshot(project, validated, old_rev)
        _append_event(
            project,
            event_type,
            old_rev,
            validated.revision,
            payload or {"identities": len(validated.identities), "looks": len(validated.looks)},
            actor=actor,
        )
        return validated


def next_trait_id(ident: Identity) -> str:
    """生成该身份下一个递增 `T-NN` trait 编号。"""
    max_no = 0
    for t in ident.traits:
        m = re.fullmatch(r"T-(\d+)", t.trait_id)
        if m:
            max_no = max(max_no, int(m.group(1)))
    return f"T-{max_no + 1:02d}"


def _check_registry_invariants(reg: AssetRegistry) -> None:
    """写前硬不变量（L1-L8, I1-I3, C2），防止坏状态落盘。"""
    confirmed_names: Dict[tuple[str, str], str] = {}
    used_base_codes: set[str] = set()
    for org_id, org in reg.organizations.items():
        if org.org_id != org_id:
            raise AssetValidationError(
                f"组织键名与 org_id 不一致: {org_id} != {org.org_id}",
                code="asset.identity.cardinality",
            )
    for eid, ident in reg.identities.items():
        if ident.base_code in used_base_codes:
            raise AssetValidationError(f"base_code 重复: {ident.base_code}", code="asset.identity.cardinality")
        used_base_codes.add(ident.base_code)

        if ident.kind == "voice" and not ident.no_portrait:
            raise AssetValidationError(f"VOICE 身份 {eid} 必须设置 no_portrait=true", code="asset.identity.cardinality")

        # I1: canonical 唯一
        canon_entries = [n for n in ident.names if n.kind == "canonical"]
        if len(canon_entries) != 1 or not canon_entries[0].confirmed or canon_entries[0].text != ident.canonical_name:
            raise AssetValidationError(
                f"身份 {eid} 必须有且仅有一条已确认 canonical_name='{ident.canonical_name}'",
                code="asset.identity.cardinality",
            )

        # I2: active + confirmed canonical/alias norm 在同 kind 内唯一（distinct_from 与泛指称谓除外）
        if ident.status == "active" and not ident.merged_into:
            for ne in ident.names:
                if (
                    ne.confirmed
                    and ne.kind in ("canonical", "alias")
                    and not (ident.kind == "character" and asset_names.is_generic_epithet(ne.text))
                ):
                    key = (ident.kind, asset_names.normalize_name(ne.text))
                    prev_eid = confirmed_names.get(key)
                    if prev_eid and prev_eid != eid:
                        prev_ident = reg.identities[prev_eid]
                        if eid not in prev_ident.distinct_from and prev_eid not in ident.distinct_from:
                            raise AssetValidationError(
                                f"同类型下已确认名称冲突: {ne.text!r} ({prev_eid} vs {eid})",
                                code="asset.identity.cardinality",
                            )
                    confirmed_names.setdefault(key, eid)

        # L1 & L5: base 数量校验
        ent_looks = [l for l in reg.looks.values() if l.entity_id == eid]
        if ident.kind == "voice" or ident.no_portrait:
            if ent_looks:
                raise AssetValidationError(f"无像/VOICE 身份 {eid} 不允许拥有 look", code="asset.identity.cardinality")
        elif ident.status == "active" and not ident.merged_into:
            active_bases = [l for l in ent_looks if l.variant_type == "base" and l.status == "active"]
            if len(active_bases) != 1:
                raise AssetValidationError(
                    f"active 身份 {eid} 必须有且仅有一个 active base look（当前 {len(active_bases)}）",
                    code="asset.identity.cardinality",
                )
            if active_bases[0].look_id != ident.base_code:
                raise AssetValidationError(
                    f"base look_id ({active_bases[0].look_id}) 必须等于 base_code ({ident.base_code})",
                    code="asset.look.valid",
                )

        if ident.kind == "group":
            for lk in ent_looks:
                if lk.variant_type in ("disguise", "form"):
                    raise AssetValidationError(f"群像 {eid} 不允许 {lk.variant_type} look", code="asset.identity.cardinality")
        if ident.kind == "costume":
            for lk in ent_looks:
                if lk.variant_type in ("outfit", "disguise", "form"):
                    raise AssetValidationError(f"服饰 {eid} 不允许 {lk.variant_type} look", code="asset.identity.cardinality")

        # Mark 连续性（C2）
        mark_ids = {m.mark_id for m in ident.marks}
        for m in ident.marks:
            if m.clear:
                if (m.clear.chapter, m.clear.segment or 1) < (m.since.chapter, m.since.segment or 1):
                    raise AssetValidationError(
                        f"{eid} mark {m.mark_id} clear 点早于 since 点",
                        code="asset.continuity.marks",
                    )

        # Trait 连续性：trait_id 组内唯一 + clear 不得早于 since
        seen_trait_ids: set[str] = set()
        for tr in ident.traits:
            if tr.trait_id in seen_trait_ids:
                raise AssetValidationError(
                    f"{eid} trait_id 重复: {tr.trait_id}",
                    code="asset.continuity.traits",
                )
            seen_trait_ids.add(tr.trait_id)
            if tr.clear is not None:
                if (tr.clear.chapter, tr.clear.segment or 0) < (tr.since.chapter, tr.since.segment or 0):
                    raise AssetValidationError(
                        f"{eid} trait {tr.trait_id} clear 点早于 since 点",
                        code="asset.continuity.traits",
                    )

        # Look 校验 (L2, L3, L4)
        seen_look_ids: set[str] = set()
        seen_axis_from: set[tuple[str, int, int]] = set()
        for lk in ent_looks:
            if lk.look_id in seen_look_ids:
                raise AssetValidationError(f"{eid} 存在重复 look_id: {lk.look_id}", code="asset.look.valid")
            seen_look_ids.add(lk.look_id)
            asset_codes.parse_look_id(lk.look_id, expected_variant=lk.variant_type, expected_base=ident.base_code)

            if lk.variant_type != "base":
                parent = reg.looks.get(lk.parent_uid or "")
                if not parent or parent.entity_id != eid or parent.variant_type != "base":
                    raise AssetValidationError(f"look {lk.uid} parent_uid 无效", code="asset.look.valid")
                if asset_names.from_key(lk.from_point) < asset_names.from_key(parent.from_point):
                    raise AssetValidationError(
                        f"look {lk.uid} from 早于 parent.from",
                        code="asset.look.valid",
                    )
                axis_key = (lk.variant_type, lk.from_point.chapter, lk.from_point.segment or 1)
                if axis_key in seen_axis_from:
                    raise AssetValidationError(
                        f"look {lk.uid} 同轴同起止点重复: {axis_key}",
                        code="asset.look.valid",
                    )
                seen_axis_from.add(axis_key)

            if lk.face_ref_uid:
                cur_ref: Optional[str] = lk.face_ref_uid
                visited = {lk.uid}
                while cur_ref:
                    if cur_ref in visited:
                        raise AssetValidationError(f"look {lk.uid} face_ref_uid 存在环", code="asset.look.valid")
                    visited.add(cur_ref)
                    ref_lk = reg.looks.get(cur_ref)
                    if not ref_lk or ref_lk.entity_id != eid or ref_lk.status != "active":
                        raise AssetValidationError(f"look {lk.uid} face_ref_uid 无效或非同实体 active", code="asset.look.valid")
                    if lk.era and ref_lk.era and lk.era != ref_lk.era and cur_ref == lk.face_ref_uid:
                        raise AssetValidationError(f"look {lk.uid} face_ref era 不一致", code="asset.look.valid")
                    cur_ref = ref_lk.face_ref_uid

            add_set = set(lk.marks_added)
            conc_set = set(lk.concealed_marks)
            if add_set & conc_set:
                raise AssetValidationError(f"look {lk.uid} marks_added 与 concealed_marks 存在交集", code="asset.continuity.marks")
            missing_marks = (add_set | conc_set) - mark_ids
            if missing_marks:
                raise AssetValidationError(f"look {lk.uid} 引用不存在的 mark: {sorted(missing_marks)}", code="asset.continuity.marks")
            if lk.costume_look_uid:
                if lk.costume_look_uid == lk.uid:
                    raise AssetValidationError(
                        f"look {lk.uid} 的 costume_look_uid 不能引用自身",
                        code="asset.look.valid",
                    )
                cos_lk = reg.looks.get(lk.costume_look_uid)
                if cos_lk is None:
                    raise AssetValidationError(
                        f"look {lk.uid} 引用不存在的 costume_look_uid: {lk.costume_look_uid}",
                        code="asset.look.valid",
                    )
                cos_ident = reg.identities.get(cos_lk.entity_id)
                if cos_ident is None or cos_ident.kind != "costume":
                    raise AssetValidationError(
                        f"look {lk.uid} 的 costume_look_uid ({lk.costume_look_uid}) 必须指向 kind='costume' 资产",
                        code="asset.look.valid",
                    )


def _apply_merge_on_registry(
    working: AssetRegistry,
    source_entity_id: str,
    target_entity_id: str,
    cast_choice: str = "target",
) -> Dict[str, Any]:
    plan = asset_names.merge_plan(working, source_entity_id, target_entity_id, cast_choice=cast_choice)
    src = working.identities[source_entity_id]
    tgt = working.identities[target_entity_id]

    # 1) looks 迁移（uid 不变、改 entity_id / look_id / parent_uid / from 下限）
    rekey_map: Dict[str, Dict[str, str]] = {}
    original_from_map: Dict[str, Any] = {}
    for mv in plan["look_moves"]:
        lk = working.looks[mv["uid"]]
        rekey_map[lk.uid] = {"old_look_id": mv["old_look_id"], "new_look_id": mv["new_look_id"]}
        if mv["original_from"] is not None:
            original_from_map[lk.uid] = mv["original_from"]
        lk.entity_id = target_entity_id
        lk.look_id = mv["new_look_id"]
        lk.variant_type = mv["new_variant_type"]
        lk.parent_uid = mv["new_parent_uid"]
        lk.from_point = Look.model_validate(
            {**lk.model_dump(by_alias=True), "from": mv["new_from"]}
        ).from_point

    # 2) marks 重编号并刷新 look 引用
    existing_nums = []
    for m in tgt.marks:
        mm = re.fullmatch(r"M-(\d+)", m.mark_id)
        if mm:
            existing_nums.append(int(mm.group(1)))
    next_m = max(existing_nums, default=0) + 1
    mark_id_map: Dict[str, str] = {}
    for m in src.marks:
        new_mid = f"M-{next_m:02d}"
        next_m += 1
        mark_id_map[m.mark_id] = new_mid
        tgt.marks.append(Mark(**{**m.model_dump(), "mark_id": new_mid}))
    if mark_id_map:
        for mv in plan["look_moves"]:
            lk = working.looks[mv["uid"]]
            lk.marks_added = [mark_id_map.get(mid, mid) for mid in lk.marks_added]
            lk.concealed_marks = [mark_id_map.get(mid, mid) for mid in lk.concealed_marks]

    # 2b) traits 按 label_cn 去重迁移并整体重编 T-01, T-02...
    merged_traits: List[CharacterTrait] = list(tgt.traits)
    seen_labels = {t.label_cn.strip() for t in merged_traits}
    for t in src.traits:
        label = t.label_cn.strip()
        if not label or label in seen_labels:
            continue
        seen_labels.add(label)
        merged_traits.append(t.model_copy(deep=True))
    tgt.traits = [
        CharacterTrait(**{**t.model_dump(), "trait_id": f"T-{idx:02d}"})
        for idx, t in enumerate(merged_traits, start=1)
    ]

    # 3) names 合并（source canonical -> alias/disguise）
    tgt_norms = {asset_names.normalize_name(n.text): n for n in tgt.names}
    for ne in src.names:
        norm = asset_names.normalize_name(ne.text)
        if not norm or norm in tgt_norms:
            continue
        new_kind = "alias" if ne.kind == "canonical" else ne.kind
        tgt.names.append(
            NameEntry(
                text=ne.text,
                kind=new_kind,
                source=ne.source,
                chapter=ne.chapter,
                evidence=ne.evidence,
                confidence=ne.confidence,
                confirmed=ne.confirmed,
            )
        )
        tgt_norms[norm] = tgt.names[-1]

    # 4) distinct_from 清理
    for ident in working.identities.values():
        if source_entity_id in ident.distinct_from:
            ident.distinct_from = [x for x in ident.distinct_from if x != source_entity_id]

    # 5) source 置 retired + merged_into
    src.status = "retired"
    src.retired_at_chapter = None
    src.merged_into = target_entity_id

    # 6) cast_choice=source 记录 merge_media_pending
    merge_id = f"MRG-{uuid.uuid4().hex[:12]}"
    if cast_choice == "source":
        tgt.cast_ref = src.cast_ref
        if tgt.prompt_locks is not None:
            tgt.prompt_locks.source_lock_hash = None
        working.merge_media_pending.append(
            MergeMediaPending(
                merge_id=merge_id,
                source_entity_id=source_entity_id,
                target_entity_id=target_entity_id,
                target_look_uids=plan["target_orig_look_uids"],
                created_at=_now_iso(),
            )
        )

    return {
        "merge_id": merge_id,
        "source_entity_id": source_entity_id,
        "target_entity_id": target_entity_id,
        "cast_choice": cast_choice,
        "rekey": rekey_map,
        "original_from": original_from_map,
        "target_orig_look_uids": plan["target_orig_look_uids"],
        "plan_hash": plan["plan_hash"],
    }


def _next_base_code(working: AssetRegistry, kind: str) -> str:
    prefix = asset_codes.prefix_for_kind(kind)
    max_no = 0
    for ident in working.identities.values():
        if ident.base_code.startswith(prefix + "-"):
            try:
                max_no = max(max_no, int(ident.base_code.split("-", 1)[1]))
            except ValueError:
                pass
    return f"{prefix}-{max_no + 1:03d}"


def _apply_split_on_registry(
    working: AssetRegistry,
    source_entity_id: str,
    new_canonical: str,
    look_uids: Sequence[str],
) -> Dict[str, Any]:
    src = working.identities.get(source_entity_id)
    if not src:
        raise AssetValidationError(f"source_entity_id 不存在: {source_entity_id}")
    if src.merged_into or src.status == "retired":
        raise AssetValidationError(f"身份 {source_entity_id} 已退场或已合并，不可拆分")

    now = _now_iso()
    new_base_code = _next_base_code(working, src.kind)
    new_eid = asset_codes.entity_id_for(new_base_code)
    new_names = [
        NameEntry(
            text=new_canonical,
            kind="canonical",
            source="script",
            chapter=1,
            evidence="split",
            confirmed=True,
        )
    ]
    new_ident = Identity(
        entity_id=new_eid,
        base_code=new_base_code,
        kind=src.kind,
        canonical_name=new_canonical,
        names=new_names,
        cast_ref=src.cast_ref,
        no_portrait=src.no_portrait,
        group_count=src.group_count.model_copy(deep=True) if src.group_count else None,
        prompt_locks=(
            src.prompt_locks.model_copy(update={"source_lock_hash": None}, deep=True)
            if src.prompt_locks
            else None
        ),
        distinct_from=[source_entity_id],
        updated_at=now,
    )
    if new_eid not in src.distinct_from:
        src.distinct_from.append(new_eid)
        src.updated_at = now
    working.identities[new_eid] = new_ident

    src_base = next(
        (l for l in working.looks.values() if l.entity_id == source_entity_id and l.variant_type == "base" and l.status == "active"),
        None,
    )
    selected_looks = [working.looks[u] for u in look_uids if u in working.looks and working.looks[u].entity_id == source_entity_id]
    if not selected_looks:
        raise AssetValidationError("split 至少选择一个属于 source 的有效 look_uid")

    clone_map: Dict[str, str] = {}
    created_looks: List[Dict[str, str]] = []

    # 始终先分配新 base look（如选中列表中含源 base，则源 base 对应克隆为新 base）
    base_from = src_base.from_point.model_copy(deep=True) if src_base else selected_looks[0].from_point.model_copy(deep=True)
    new_base_uid = asset_codes.alloc_uid(working.next_look_seq)
    working.next_look_seq += 1
    new_base_look = Look(
        uid=new_base_uid,
        entity_id=new_eid,
        look_id=new_base_code,
        variant_type="base",
        label=src_base.label if src_base else new_canonical,
        design_text=src_base.design_text if src_base else "",
        variation_text="",
        from_point=base_from,
        parent_uid=None,
        face_ref_uid=None,
        era=src_base.era if src_base else None,
        fact_status=src_base.fact_status if src_base else "script",
        updated_at=now,
    )
    working.looks[new_base_uid] = new_base_look
    if src_base:
        clone_map[src_base.uid] = new_base_uid
    created_looks.append({"entity_id": new_eid, "look_uid": new_base_uid, "look_id": new_base_code})

    # 克隆涉及的 marks 并重编号
    needed_mark_ids = set()
    for lk in selected_looks:
        needed_mark_ids.update(lk.marks_added)
        needed_mark_ids.update(lk.concealed_marks)
    mark_map: Dict[str, str] = {}
    seq = 1
    for m in src.marks:
        if m.mark_id in needed_mark_ids:
            new_mid = f"M-{seq:02d}"
            seq += 1
            mark_map[m.mark_id] = new_mid
            new_ident.marks.append(Mark(**{**m.model_dump(), "mark_id": new_mid}))

    # traits 深拷贝克隆并重编 T-01...，保持新身份独立
    new_ident.traits = [
        CharacterTrait(**{**t.model_dump(), "trait_id": f"T-{idx:02d}"})
        for idx, t in enumerate(src.traits, start=1)
    ]

    existing_ids = {new_base_code}
    for lk in selected_looks:
        if lk.variant_type == "base":
            continue
        new_uid = asset_codes.alloc_uid(working.next_look_seq)
        working.next_look_seq += 1
        new_look_id = asset_codes.alloc_look_id(new_ident, lk.variant_type, existing_ids)
        existing_ids.add(new_look_id)
        cloned = Look(
            uid=new_uid,
            entity_id=new_eid,
            look_id=new_look_id,
            variant_type=lk.variant_type,
            label=lk.label,
            design_text=lk.design_text,
            variation_text=lk.variation_text,
            from_point=lk.from_point.model_copy(deep=True),
            parent_uid=new_base_uid,
            face_ref_uid=None,
            marks_added=[mark_map.get(mid, mid) for mid in lk.marks_added],
            concealed_marks=[mark_map.get(mid, mid) for mid in lk.concealed_marks],
            conceal=lk.conceal,
            era=lk.era,
            fact_status=lk.fact_status,
            updated_at=now,
        )
        working.looks[new_uid] = cloned
        clone_map[lk.uid] = new_uid
        created_looks.append({"entity_id": new_eid, "look_uid": new_uid, "look_id": new_look_id})

    # 补全 face_ref_uid 映射
    for lk in selected_looks:
        if lk.uid in clone_map and lk.face_ref_uid and lk.face_ref_uid in clone_map:
            working.looks[clone_map[lk.uid]].face_ref_uid = clone_map[lk.face_ref_uid]

    return {
        "source_entity_id": source_entity_id,
        "new_entity_id": new_eid,
        "new_base_code": new_base_code,
        "new_base_uid": new_base_uid,
        "clone_map": clone_map,
        "created_looks": created_looks,
    }


def _apply_single_op(
    working: AssetRegistry,
    op_obj: Any,
    created: List[Dict[str, Any]],
) -> str:
    if isinstance(op_obj, AddIdentityOp):
        if op_obj.entity_id in working.identities:
            raise AssetValidationError(f"entity_id 已存在: {op_obj.entity_id}", code="asset.identity.cardinality")
        names = list(op_obj.names)
        if not any(n.kind == "canonical" for n in names):
            names.insert(
                0,
                NameEntry(
                    text=op_obj.canonical_name,
                    kind="canonical",
                    source="script",
                    chapter=1,
                    confirmed=True,
                ),
            )
        no_portrait = True if op_obj.kind == "voice" else op_obj.no_portrait
        ident = Identity(
            entity_id=op_obj.entity_id,
            base_code=op_obj.base_code,
            kind=op_obj.kind,
            canonical_name=op_obj.canonical_name,
            names=names,
            cast_ref=op_obj.cast_ref,
            no_portrait=no_portrait,
            group_count=op_obj.group_count,
            prompt_locks=op_obj.prompt_locks,
            distinct_from=list(op_obj.distinct_from),
            affiliation=op_obj.affiliation,
            updated_at=_now_iso(),
        )
        working.identities[ident.entity_id] = ident
        rec: Dict[str, Any] = {"entity_id": ident.entity_id}
        if op_obj.client_ref:
            rec["client_ref"] = op_obj.client_ref
        created.append(rec)
        return "identity.add"

    if isinstance(op_obj, UpdateIdentityOp):
        ident = working.identities.get(op_obj.entity_id)
        if not ident:
            raise AssetValidationError(f"未知 entity_id: {op_obj.entity_id}", code="asset.identity.cardinality")
        allowed = {
            "canonical_name", "cast_ref", "no_portrait", "group_count",
            "prompt_locks", "status", "retired_at_chapter", "distinct_from", "affiliation", "updated_at",
        }
        bad = set(op_obj.patch.keys()) - allowed
        if bad:
            raise AssetValidationError(f"update_identity 不允许修改字段: {sorted(bad)}", code="asset.identity.cardinality")
        data = ident.model_dump()
        data.update(op_obj.patch)
        data["updated_at"] = _now_iso()
        if "canonical_name" in op_obj.patch:
            new_cn = str(op_obj.patch["canonical_name"])
            updated_names = []
            found_c = False
            for n in data["names"]:
                if n["kind"] == "canonical":
                    n["text"] = new_cn
                    n["confirmed"] = True
                    found_c = True
                updated_names.append(n)
            if not found_c:
                updated_names.insert(0, NameEntry(text=new_cn, kind="canonical", chapter=1, confirmed=True).model_dump())
            data["names"] = updated_names
        working.identities[op_obj.entity_id] = Identity.model_validate(data)
        return "identity.retire" if op_obj.patch.get("status") == "retired" else "identity.update"

    if isinstance(op_obj, RekindIdentityOp):
        ident = working.identities.get(op_obj.entity_id)
        if not ident:
            raise AssetValidationError(f"未知 entity_id: {op_obj.entity_id}", code="asset.identity.cardinality")
        data = ident.model_dump()
        data["kind"] = op_obj.kind
        data["updated_at"] = _now_iso()
        working.identities[op_obj.entity_id] = Identity.model_validate(data)
        return "identity.rekind"

    if isinstance(op_obj, AddLookOp):
        ident = working.identities.get(op_obj.entity_id)
        if not ident:
            raise AssetValidationError(f"未知 entity_id: {op_obj.entity_id}", code="asset.look.valid")
        if ident.kind == "voice" or ident.no_portrait:
            raise AssetValidationError(f"{op_obj.entity_id} 为无像/VOICE，禁止建 look", code="asset.identity.cardinality")

        uid = asset_codes.alloc_uid(working.next_look_seq)
        working.next_look_seq += 1

        ent_look_ids = [l.look_id for l in working.looks.values() if l.entity_id == ident.entity_id]
        if op_obj.look_id:
            asset_codes.parse_look_id(op_obj.look_id, expected_variant=op_obj.variant_type, expected_base=ident.base_code)
            if op_obj.look_id in ent_look_ids:
                raise AssetValidationError(f"look_id 已存在: {op_obj.look_id}", code="asset.look.valid")
            look_id = op_obj.look_id
        else:
            look_id = asset_codes.alloc_look_id(ident, op_obj.variant_type, ent_look_ids)

        parent_uid = op_obj.parent_uid
        if op_obj.variant_type != "base" and not parent_uid:
            base = next(
                (l for l in working.looks.values() if l.entity_id == ident.entity_id and l.variant_type == "base" and l.status == "active"),
                None,
            )
            if not base:
                raise AssetValidationError(f"{ident.entity_id} 缺 active base look", code="asset.look.valid")
            parent_uid = base.uid

        look = Look(
            uid=uid,
            entity_id=ident.entity_id,
            look_id=look_id,
            variant_type=op_obj.variant_type,
            label=op_obj.label,
            design_text=op_obj.design_text,
            variation_text=op_obj.variation_text,
            from_point=op_obj.from_point,
            parent_uid=parent_uid,
            face_ref_uid=op_obj.face_ref_uid,
            costume_look_uid=op_obj.costume_look_uid,
            marks_added=list(op_obj.marks_added),
            concealed_marks=list(op_obj.concealed_marks),
            conceal=op_obj.conceal,
            era=op_obj.era,
            fact_status=op_obj.fact_status,
            updated_at=_now_iso(),
        )
        working.looks[uid] = look
        rec = {"entity_id": ident.entity_id, "look_uid": uid, "look_id": look_id}
        if op_obj.client_ref:
            rec["client_ref"] = op_obj.client_ref
        created.append(rec)
        return "look.add"

    if isinstance(op_obj, UpdateLookOp):
        lk = working.looks.get(op_obj.look_uid)
        if not lk:
            raise AssetValidationError(f"未知 look_uid: {op_obj.look_uid}", code="asset.look.valid")
        allowed = {
            "label", "design_text", "variation_text", "from", "from_point",
            "parent_uid", "face_ref_uid", "costume_look_uid", "marks_added", "concealed_marks",
            "conceal", "era", "fact_status", "status", "retired_at_chapter", "master_prompt", "view_prompts", "updated_at",
        }
        bad = set(op_obj.patch.keys()) - allowed
        if bad:
            raise AssetValidationError(f"update_look 不允许修改字段: {sorted(bad)}", code="asset.look.valid")
        data = lk.model_dump(by_alias=True)
        for k, v in op_obj.patch.items():
            key = "from" if k == "from_point" else k
            data[key] = v
        data["updated_at"] = _now_iso()
        working.looks[op_obj.look_uid] = Look.model_validate(data)
        return "look.update"

    if isinstance(op_obj, UpsertOrganizationOp):
        org = op_obj.organization.model_copy(update={"updated_at": _now_iso()})
        working.organizations[org.org_id] = org
        return "organization.upsert"

    if isinstance(op_obj, RekeyLookOp):
        lk = working.looks.get(op_obj.look_uid)
        if not lk:
            raise AssetValidationError(f"未知 look_uid: {op_obj.look_uid}", code="asset.look.valid")
        if lk.variant_type == "base":
            raise AssetValidationError("base look 不允许单独改 look_id", code="asset.look.valid")
        ident = working.identities[lk.entity_id]
        asset_codes.parse_look_id(op_obj.new_look_id, expected_variant=lk.variant_type, expected_base=ident.base_code)
        if any(other.uid != lk.uid and other.entity_id == lk.entity_id and other.look_id == op_obj.new_look_id for other in working.looks.values()):
            raise AssetValidationError(f"目标 look_id 已被占用: {op_obj.new_look_id}", code="asset.look.valid")
        lk.look_id = op_obj.new_look_id
        lk.updated_at = _now_iso()
        return "look.rekey"

    if isinstance(op_obj, RetireLookOp):
        lk = working.looks.get(op_obj.look_uid)
        if not lk:
            raise AssetValidationError(f"未知 look_uid: {op_obj.look_uid}", code="asset.look.valid")
        if lk.variant_type == "base":
            raise AssetValidationError("base look 不允许单独 retire，请 retire 整个 identity", code="asset.identity.cardinality")
        lk.status = "retired"
        lk.retired_at_chapter = op_obj.retired_at_chapter
        lk.updated_at = _now_iso()
        return "look.retire"

    if isinstance(op_obj, AddNameOp):
        ident = working.identities.get(op_obj.entity_id)
        if not ident:
            raise AssetValidationError(f"未知 entity_id: {op_obj.entity_id}", code="asset.identity.cardinality")
        norm = asset_names.normalize_name(op_obj.name.text)
        if not any(asset_names.normalize_name(n.text) == norm and n.kind == op_obj.name.kind for n in ident.names):
            ident.names.append(op_obj.name)
        ident.updated_at = _now_iso()
        return "name.add"

    if isinstance(op_obj, ConfirmNameOp):
        ident = working.identities.get(op_obj.entity_id)
        if not ident:
            raise AssetValidationError(f"未知 entity_id: {op_obj.entity_id}", code="asset.identity.cardinality")
        norm = asset_names.normalize_name(op_obj.text)
        hit = next((n for n in ident.names if asset_names.normalize_name(n.text) == norm), None)
        if not hit:
            raise AssetValidationError(f"{op_obj.entity_id} 未登记名称 {op_obj.text!r}", code="asset.identity.cardinality")
        hit.confirmed = True
        ident.updated_at = _now_iso()
        return "name.confirm"

    if isinstance(op_obj, AddMarkOp):
        ident = working.identities.get(op_obj.entity_id)
        if not ident:
            raise AssetValidationError(f"未知 entity_id: {op_obj.entity_id}", code="asset.continuity.marks")
        if any(m.mark_id == op_obj.mark.mark_id for m in ident.marks):
            raise AssetValidationError(f"mark_id 重复: {op_obj.mark.mark_id}", code="asset.continuity.marks")
        ident.marks.append(op_obj.mark)
        ident.updated_at = _now_iso()
        return "mark.add"

    if isinstance(op_obj, ClearMarkOp):
        ident = working.identities.get(op_obj.entity_id)
        if not ident:
            raise AssetValidationError(f"未知 entity_id: {op_obj.entity_id}", code="asset.continuity.marks")
        mk = next((m for m in ident.marks if m.mark_id == op_obj.mark_id), None)
        if not mk:
            raise AssetValidationError(f"未知 mark_id: {op_obj.mark_id}", code="asset.continuity.marks")
        mk.clear = op_obj.clear
        ident.updated_at = _now_iso()
        return "mark.clear"

    if isinstance(op_obj, AddTraitOp):
        ident = working.identities.get(op_obj.entity_id)
        if not ident:
            raise AssetValidationError(f"未知 entity_id: {op_obj.entity_id}", code="asset.continuity.traits")
        if ident.kind != "character":
            raise AssetValidationError(
                f"仅 character 实体支持 traits: {op_obj.entity_id} ({ident.kind})",
                code="asset.continuity.traits",
            )
        if any(t.trait_id == op_obj.trait.trait_id for t in ident.traits):
            raise AssetValidationError(
                f"trait_id 重复: {op_obj.trait.trait_id}",
                code="asset.continuity.traits",
            )
        ident.traits.append(op_obj.trait)
        ident.updated_at = _now_iso()
        return "trait.add"

    if isinstance(op_obj, UpdateTraitOp):
        ident = working.identities.get(op_obj.entity_id)
        if not ident:
            raise AssetValidationError(f"未知 entity_id: {op_obj.entity_id}", code="asset.continuity.traits")
        tr = next((t for t in ident.traits if t.trait_id == op_obj.trait_id), None)
        if not tr:
            raise AssetValidationError(f"未知 trait_id: {op_obj.trait_id}", code="asset.continuity.traits")
        updates: Dict[str, Any] = {}
        for name in (
            "category",
            "label_cn",
            "visual_cue_cn",
            "kinematic_en",
            "triggers",
            "requires_full_body",
            "since",
            "evidence",
            "fact_status",
        ):
            if name in op_obj.model_fields_set:
                updates[name] = getattr(op_obj, name)
        if op_obj.clear is not None and "clear" in op_obj.model_fields_set:
            updates["clear"] = op_obj.clear
        if op_obj.clear_end:
            if op_obj.clear is None:
                raise AssetValidationError(
                    "clear_end=true 需要同时提供 clear MarkPoint",
                    code="asset.continuity.traits",
                )
            updates["clear"] = op_obj.clear
        if updates:
            data = tr.model_dump()
            data.update(updates)
            idx = ident.traits.index(tr)
            ident.traits[idx] = CharacterTrait.model_validate(data)
        return "trait.update"

    if isinstance(op_obj, ClearTraitOp):
        ident = working.identities.get(op_obj.entity_id)
        if not ident:
            raise AssetValidationError(f"未知 entity_id: {op_obj.entity_id}", code="asset.continuity.traits")
        tr = next((t for t in ident.traits if t.trait_id == op_obj.trait_id), None)
        if not tr:
            raise AssetValidationError(f"未知 trait_id: {op_obj.trait_id}", code="asset.continuity.traits")
        data = tr.model_dump()
        data["clear"] = op_obj.clear.model_dump()
        idx = ident.traits.index(tr)
        ident.traits[idx] = CharacterTrait.model_validate(data)
        return "trait.clear"

    if isinstance(op_obj, RemoveTraitOp):
        ident = working.identities.get(op_obj.entity_id)
        if not ident:
            raise AssetValidationError(f"未知 entity_id: {op_obj.entity_id}", code="asset.continuity.traits")
        tr = next((t for t in ident.traits if t.trait_id == op_obj.trait_id), None)
        if not tr:
            raise AssetValidationError(f"未知 trait_id: {op_obj.trait_id}", code="asset.continuity.traits")
        ident.traits.remove(tr)
        return "trait.remove"

    if isinstance(op_obj, MergeIdentityOp):
        _apply_merge_on_registry(working, op_obj.source_entity_id, op_obj.target_entity_id, op_obj.cast_choice)
        return "identity.merge"

    if isinstance(op_obj, SplitIdentityOp):
        res = _apply_split_on_registry(working, op_obj.source_entity_id, op_obj.new_canonical, op_obj.look_uids)
        created.extend(res["created_looks"])
        return "identity.split"

    if isinstance(op_obj, SetProposalOp):
        prop = next((p for p in working.proposals if p.proposal_key == op_obj.proposal_key), None)
        if not prop:
            raise AssetValidationError(f"未知 proposal_key: {op_obj.proposal_key}", code="asset.proposal.unknown")
        prop.status = op_obj.status
        if op_obj.resolved_identity_ref is not None:
            prop.resolved_identity_ref = op_obj.resolved_identity_ref
        return "proposal.resolve"

    if isinstance(op_obj, AddDistinctFromOp):
        if op_obj.entity_id == op_obj.other_entity_id:
            raise AssetValidationError("entity_id 与 other_entity_id 不能相同", code="asset.identity.cardinality")
        ident_a = working.identities.get(op_obj.entity_id)
        ident_b = working.identities.get(op_obj.other_entity_id)
        if not ident_a or not ident_b:
            raise AssetValidationError(
                f"未知 entity_id: {op_obj.entity_id} / {op_obj.other_entity_id}",
                code="asset.identity.cardinality",
            )
        if op_obj.other_entity_id not in ident_a.distinct_from:
            ident_a.distinct_from.append(op_obj.other_entity_id)
        if op_obj.entity_id not in ident_b.distinct_from:
            ident_b.distinct_from.append(op_obj.entity_id)
        now_iso = _now_iso()
        ident_a.updated_at = now_iso
        ident_b.updated_at = now_iso
        return "identity.distinct_add"

    if isinstance(op_obj, RemoveDistinctFromOp):
        ident_a = working.identities.get(op_obj.entity_id)
        ident_b = working.identities.get(op_obj.other_entity_id)
        if not ident_a or not ident_b:
            raise AssetValidationError(
                f"未知 entity_id: {op_obj.entity_id} / {op_obj.other_entity_id}",
                code="asset.identity.cardinality",
            )
        if op_obj.other_entity_id in ident_a.distinct_from:
            ident_a.distinct_from = [x for x in ident_a.distinct_from if x != op_obj.other_entity_id]
        if op_obj.entity_id in ident_b.distinct_from:
            ident_b.distinct_from = [x for x in ident_b.distinct_from if x != op_obj.entity_id]
        now_iso = _now_iso()
        ident_a.updated_at = now_iso
        ident_b.updated_at = now_iso
        return "identity.distinct_remove"

    raise AssetValidationError(f"未知 op: {op_obj!r}")


def mutate_batch(
    project: str,
    expected_revision: int,
    ops: Sequence[Any],
    *,
    plan_hash: Optional[str] = None,
    actor: str = "api",
    check_migration_lock: bool = True,
) -> AssetBatchMutationResponse:
    """在 registry 锁内一次校验、顺序应用并写入快照与事件（单一原子修订）。"""
    if check_migration_lock:
        _check_not_migrating(project)

    req = AssetBatchMutationRequest.model_validate(
        {
            "expected_revision": expected_revision,
            "plan_hash": plan_hash,
            "ops": list(ops),
        }
    )

    with fsio.lock_file(project, "registry"):
        path = registry_path(project)
        if not os.path.isfile(path) and req.expected_revision == 0:
            current = AssetRegistry(revision=0)
        else:
            current = load_registry(project, strict=True)
        if current.revision != req.expected_revision:
            raise AssetRevisionConflict(
                f"资产注册表版本冲突: expected={req.expected_revision}, actual={current.revision}"
            )

        working = current.model_copy(deep=True)
        created: List[Dict[str, Any]] = []
        event_types: List[str] = []
        for op_obj in req.ops:
            event_types.append(_apply_single_op(working, op_obj, created))

        _check_registry_invariants(working)

        working.revision = current.revision + 1
        _save_snapshot(project, working, current.revision)
        ev_type = event_types[0] if len(event_types) == 1 else "batch"
        _append_event(
            project,
            ev_type,
            current.revision,
            working.revision,
            {"ops": [o.model_dump(by_alias=True) for o in req.ops], "plan_hash": req.plan_hash, "created": created},
            actor=actor,
        )
        return AssetBatchMutationResponse(revision=working.revision, created=created, findings=[])


def mutate(
    project: str,
    expected_revision: int,
    ops: Sequence[Any],
    actor: str = "api",
) -> AssetBatchMutationResponse:
    """兼容别名：委托 `mutate_batch`。"""
    return mutate_batch(project, expected_revision, ops, actor=actor)


def apply_merge_plan(
    project: str,
    expected_revision: int,
    source_entity_id: str,
    target_entity_id: str,
    cast_choice: str = "target",
    *,
    actor: str = "api",
) -> Dict[str, Any]:
    """在 registry 锁内执行身份合并（uid 不变、look_id 重命名、from 取 max、不碰媒体）。"""
    _check_not_migrating(project)
    with fsio.lock_file(project, "registry"):
        current = load_registry(project, strict=True)
        if current.revision != expected_revision:
            raise AssetRevisionConflict(
                f"资产注册表版本冲突: expected={expected_revision}, actual={current.revision}"
            )
        working = current.model_copy(deep=True)
        info = _apply_merge_on_registry(working, source_entity_id, target_entity_id, cast_choice=cast_choice)
        _check_registry_invariants(working)
        working.revision = current.revision + 1
        _save_snapshot(project, working, current.revision)
        _append_event(project, "identity.merge", current.revision, working.revision, info, actor=actor)
        if info["rekey"]:
            _append_event(project, "look.rekey", working.revision, working.revision, {"rekey": info["rekey"]}, actor=actor)
        return {"revision": working.revision, **info}


def apply_split_plan(
    project: str,
    expected_revision: int,
    source_entity_id: str,
    new_canonical: str,
    look_uids: Sequence[str],
    *,
    plan_hash: Optional[str] = None,
    actor: str = "ops",
) -> Dict[str, Any]:
    """在 registry 锁内执行身份拆分（分配新 entity/base 与克隆 selected looks，支持 plan_hash 幂等）。"""
    _check_not_migrating(project)
    if plan_hash:
        for ev in reversed(read_events(project)):
            if ev.get("type") == "identity.split" and (ev.get("payload") or {}).get("plan_hash") == plan_hash:
                cur = load_registry(project, strict=True)
                cached = dict(ev.get("payload") or {})
                cached["revision"] = cur.revision
                cached["idempotent"] = True
                return cached

    with fsio.lock_file(project, "registry"):
        current = load_registry(project, strict=True)
        if plan_hash:
            for ev in reversed(read_events(project)):
                if ev.get("type") == "identity.split" and (ev.get("payload") or {}).get("plan_hash") == plan_hash:
                    cached = dict(ev.get("payload") or {})
                    cached["revision"] = current.revision
                    cached["idempotent"] = True
                    return cached
        if current.revision != expected_revision:
            raise AssetRevisionConflict(
                f"资产注册表版本冲突: expected={expected_revision}, actual={current.revision}"
            )
        working = current.model_copy(deep=True)
        info = _apply_split_on_registry(working, source_entity_id, new_canonical, look_uids)
        _check_registry_invariants(working)
        working.revision = current.revision + 1
        eff_hash = plan_hash or "sha256:" + hashutil.sha256_text(
            json.dumps(
                {
                    "source": source_entity_id,
                    "new_canonical": new_canonical,
                    "look_uids": list(look_uids),
                    "expected_revision": expected_revision,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        payload = {**info, "plan_hash": eff_hash}
        _save_snapshot(project, working, current.revision)
        _append_event(project, "identity.split", current.revision, working.revision, payload, actor=actor)
        return {"revision": working.revision, "idempotent": False, **payload}


def clear_merge_media_pending(project: str, merge_id: str, *, actor: str = "ops") -> bool:
    """media invalidate 完成后清除指定的 merge_media_pending 条目。"""
    with fsio.lock_file(project, "registry"):
        current = load_registry(project, strict=True)
        kept = [p for p in current.merge_media_pending if p.merge_id != merge_id]
        if len(kept) == len(current.merge_media_pending):
            return False
        working = current.model_copy(deep=True)
        working.merge_media_pending = kept
        working.revision = current.revision + 1
        _save_snapshot(project, working, current.revision)
        _append_event(project, "source.sync", current.revision, working.revision, {"cleared_merge_id": merge_id}, actor=actor)
        return True


def upsert_proposals(
    project: str,
    expected_revision: int,
    proposals: Sequence[Proposal],
    *,
    extra_ops: Sequence[Any] = (),
    actor: str = "extract",
) -> AssetBatchMutationResponse:
    """按 `proposal_key` 去重 upsert 顶层提案；accepted/rejected 的 key 不再生成新提案。"""
    _check_not_migrating(project)
    with fsio.lock_file(project, "registry"):
        path = registry_path(project)
        if not os.path.isfile(path) and expected_revision == 0:
            current = AssetRegistry(revision=0)
        else:
            current = load_registry(project, strict=True)
        if current.revision != expected_revision:
            raise AssetRevisionConflict(
                f"资产注册表版本冲突: expected={expected_revision}, actual={current.revision}"
            )
        working = current.model_copy(deep=True)
        created: List[Dict[str, Any]] = []
        for op_obj in AssetBatchMutationRequest(expected_revision=expected_revision, ops=list(extra_ops)).ops:
            _apply_single_op(working, op_obj, created)

        by_key = {p.proposal_key: idx for idx, p in enumerate(working.proposals)}
        added_or_updated = []
        for prop in proposals:
            idx = by_key.get(prop.proposal_key)
            if idx is not None:
                existing = working.proposals[idx]
                if existing.status in ("accepted", "rejected"):
                    continue
                working.proposals[idx] = prop
                added_or_updated.append(prop.proposal_key)
            else:
                by_key[prop.proposal_key] = len(working.proposals)
                working.proposals.append(prop)
                added_or_updated.append(prop.proposal_key)

        _check_registry_invariants(working)
        working.revision = current.revision + 1
        _save_snapshot(project, working, current.revision)
        _append_event(
            project,
            "proposal.add" if not extra_ops else "batch",
            current.revision,
            working.revision,
            {"proposal_keys": added_or_updated, "created": created},
            actor=actor,
        )
        return AssetBatchMutationResponse(revision=working.revision, created=created, findings=[])


def known_entity_index(
    registry: AssetRegistry,
    kinds: Optional[Sequence[str]] = None,
    active_only: bool = True,
) -> List[Dict[str, Any]]:
    """直接从 AssetRegistry 派生实体索引，不读 `asset_list`。"""
    res = asset_names.known_entity_index(registry, "", kinds=kinds, active_only=active_only, limit=10000)
    return res["candidates"]


def verify_events(project: str) -> List[Dict[str, Any]]:
    """只读校验事件日志与快照一致性（不重写快照）。"""
    findings: List[Dict[str, Any]] = []
    events = read_events(project)
    for idx, ev in enumerate(events):
        if idx > 0:
            prev_after = int(events[idx - 1].get("after_revision", 0))
            cur_before = int(ev.get("before_revision", 0))
            if cur_before != prev_after:
                findings.append(
                    {
                        "code": "asset.events.gap",
                        "level": "WARN",
                        "message": f"事件 {ev.get('event_id')} before_revision={cur_before} 与上条 after={prev_after} 不连续",
                    }
                )
    try:
        reg = load_registry(project, strict=False)
    except AssetRegistryCorrupt as exc:
        findings.append({"code": "asset.registry.corrupt", "level": "FAIL", "message": str(exc)})
        return findings

    if events and int(events[-1].get("after_revision", 0)) != reg.revision:
        findings.append(
            {
                "code": "asset.events.audit_gap",
                "level": "WARN",
                "message": f"事件头 revision={events[-1].get('after_revision')} 落后于快照 revision={reg.revision}",
            }
        )
    max_uid_seq = 0
    for uid in reg.looks:
        m = re.fullmatch(r"LK-(\d{6})", uid)
        if m:
            max_uid_seq = max(max_uid_seq, int(m.group(1)))
    if reg.next_look_seq <= max_uid_seq:
        findings.append(
            {
                "code": "asset.uid.seq_mismatch",
                "level": "FAIL",
                "message": f"next_look_seq={reg.next_look_seq} 小于等于最大已有 uid 序号 {max_uid_seq}",
            }
        )
    return findings
