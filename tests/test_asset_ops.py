# -*- coding: utf-8 -*-
"""Task 2.3 — asset_ops merge/split 跨域编排测试。"""

from __future__ import annotations

import json
import os
import pytest

from studio_core import asset_media, asset_ops, asset_store, asset_validate, fsio
from studio_core.contracts import FrameKey, LookMedia, MediaEntry, RefManifest


def _seed_two_identities_with_media(tmp_path) -> tuple[str, dict[str, str]]:
    proj = str(tmp_path / "ops_proj")
    os.makedirs(os.path.join(proj, "assets", "objects"), exist_ok=True)
    asset_store.ensure_empty_v2(proj)
    asset_store.mutate_batch(
        proj,
        expected_revision=0,
        ops=[
            {
                "op": "add_identity",
                "entity_id": "ENT-CHR-001",
                "base_code": "CHR-001",
                "kind": "character",
                "canonical_name": "叶飞",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "base",
                "label": "常服",
                "from": {"chapter": 3, "segment": 1},
                "design_text": "target常服",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "outfit",
                "label": "target礼服",
                "from": {"chapter": 4, "segment": 1},
                "variation_text": "target礼服",
            },
            {
                "op": "add_identity",
                "entity_id": "ENT-CHR-002",
                "base_code": "CHR-002",
                "kind": "character",
                "canonical_name": "少年叶飞",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-002",
                "variant_type": "base",
                "label": "少年装",
                "from": {"chapter": 1, "segment": 1},
                "design_text": "source少年",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-002",
                "variant_type": "state",
                "label": "source战损",
                "from": {"chapter": 2, "segment": 2},
                "variation_text": "肩伤",
            },
        ],
    )
    reg = asset_store.load_registry(proj)
    uids = {
        "tgt_base": next(lk.uid for lk in reg.looks.values() if lk.look_id == "CHR-001"),
        "tgt_o1": next(lk.uid for lk in reg.looks.values() if lk.look_id == "CHR-001-O1"),
        "src_base": next(lk.uid for lk in reg.looks.values() if lk.look_id == "CHR-002"),
        "src_s1": next(lk.uid for lk in reg.looks.values() if lk.look_id == "CHR-002-S1"),
    }

    sha = asset_media.sha256_bytes(b"fake-png-bytes")
    rel = f"assets/objects/{sha}.png"
    with open(os.path.join(proj, rel.replace("/", os.sep)), "wb") as f:
        f.write(b"fake-png-bytes")

    def _entry(mid: str, role: str, *, slot_eligible: bool = True, fk: FrameKey | None = None) -> MediaEntry:
        return MediaEntry(
            media_id=mid,
            object_id=f"OBJ-{sha[:12]}",
            version=1,
            sha256=sha,
            file=rel,
            role=role,  # type: ignore[arg-type]
            slot_eligible=slot_eligible,
            aspect_ratio="16:9",
            status="approved",
            integrity="ok",
            frame_key=fk,
            created_at="2026-11-26T00:00:00+08:00",
        )

    mf = RefManifest(
        schema_version=2,
        media_revision=1,
        looks={
            uids["tgt_base"]: LookMedia(
                hero_media_id="MED-000001",
                roles={
                    "appearance": [_entry("MED-000001", "appearance")],
                    "side": [_entry("MED-000002", "side")],
                    "back": [_entry("MED-000003", "back")],
                    "first_frame": [_entry("MED-000004", "first_frame", fk=FrameKey(chapter=1, segment=1, kind="first_frame"))],
                    "master_sheet": [_entry("MED-000005", "master_sheet", slot_eligible=False)],
                },
            ),
            uids["src_base"]: LookMedia(
                hero_media_id="MED-000006",
                roles={
                    "appearance": [_entry("MED-000006", "appearance")],
                    "side": [_entry("MED-000007", "side")],
                },
            ),
            uids["src_s1"]: LookMedia(
                hero_media_id="MED-000008",
                roles={
                    "appearance": [_entry("MED-000008", "appearance")],
                    "state_view": [_entry("MED-000009", "state_view")],
                },
            ),
        },
    )
    asset_media.save_manifest_v2(proj, mf)
    return proj, uids


def test_merge_source_base_earlier_than_target_and_from_per_look(tmp_path):
    proj, uids = _seed_two_identities_with_media(tmp_path)
    reg = asset_store.load_registry(proj)

    # source base from=ch1 < target base from=ch3; cast_choice=target 不动媒体
    res = asset_ops.apply_merge(
        proj,
        expected_revision=reg.revision,
        source_entity_id="ENT-CHR-002",
        target_entity_id="ENT-CHR-001",
        cast_choice="target",
    )
    reg2 = asset_store.load_registry(proj)
    assert res["cast_invalidation"] is None
    assert reg2.identities["ENT-CHR-002"].merged_into == "ENT-CHR-001"
    # uid 不变，look_id 重命名落 target 下一个数字空位
    assert reg2.looks[uids["src_base"]].entity_id == "ENT-CHR-001"
    # source_base variant becomes outfit/state under target; non-base from=ch2 kept >= new target base, not forced to ch3
    assert reg2.looks[uids["src_base"]].look_id.startswith("CHR-001-")
    assert "B" not in reg2.looks[uids["src_base"]].look_id
    # 逐 look 取 max(from, new_target_base_from) -> ch1 & ch2 stay ch1 / ch2, OR target base took min
    # 具体以 asset_names.merge_plan 为准：非 base from 绝不会小于 target base 的新 from
    tgt_base_from = (reg2.looks[uids["tgt_base"]].from_point.chapter, reg2.looks[uids["tgt_base"]].from_point.segment or 1)
    src_s1_from = (reg2.looks[uids["src_s1"]].from_point.chapter, reg2.looks[uids["src_s1"]].from_point.segment or 1)
    assert src_s1_from >= tgt_base_from
    # cast_choice=target 不动 tgt_base 媒体
    idx = asset_media.index(proj)
    assert idx[uids["tgt_base"]]["appearance"][0]["status"] == "approved"


def test_merge_cast_swap_all_slot_eligible_roles_stale_and_failure_blocks_ar7(tmp_path, monkeypatch):
    proj, uids = _seed_two_identities_with_media(tmp_path)
    reg = asset_store.load_registry(proj)

    # 模拟 invalidate_for_cast_change 失败 → merge_media_pending 保留 → AR7 阻断直到 clear
    def boom(*_args, **_kwargs):
        raise RuntimeError("模拟媒体锁异常")

    monkeypatch.setattr(asset_media, "invalidate_for_cast_change", boom)
    with pytest.raises(RuntimeError, match="模拟媒体锁异常"):
        asset_ops.apply_merge(
            proj,
            expected_revision=reg.revision,
            source_entity_id="ENT-CHR-002",
            target_entity_id="ENT-CHR-001",
            cast_choice="source",
        )

    reg_pending = asset_store.load_registry(proj)
    assert len(reg_pending.merge_media_pending) == 1
    pending = reg_pending.merge_media_pending[0]
    ar7 = asset_validate.validate_media_ready(
        reg_pending,
        [uids["tgt_base"]],
        asset_media.index(proj),
        material_mode="M2",
    )
    assert any(f["code"] == "asset.media.ready" and f["level"] == "FAIL" for f in ar7)

    # 恢复后调 apply_merge_cast：全部 slot_eligible role（side/back/first_frame/appearance）置 stale、hero null、provenance=cast_invalidate
    monkeypatch.undo()
    cast_res = asset_ops.apply_merge_cast(proj, pending.merge_id)
    assert cast_res["pending_cleared"] is True
    assert cast_res["idempotent"] is False

    reg_done = asset_store.load_registry(proj)
    assert reg_done.merge_media_pending == []

    mf = asset_media.load_manifest_v2(proj)
    lm = mf.looks[uids["tgt_base"]]
    assert lm.hero_media_id is None
    assert lm.roles["appearance"][0].status == "stale"
    assert lm.roles["side"][0].status == "stale"
    assert lm.roles["back"][0].status == "stale"
    assert lm.roles["first_frame"][0].status == "stale"
    # master_sheet (slot_eligible=False) 不被误置 stale
    assert lm.roles["master_sheet"][0].status == "approved"

    prov = fsio.read_json(os.path.join(proj, "assets", "asset_provenance.json"))
    cast_provs = [r for r in prov["artifacts"] if r.get("provider") == "cast_invalidate"]
    assert len(cast_provs) == 4  # appearance + side + back + first_frame

    # 重复调 apply_merge_cast 幂等
    again = asset_ops.apply_merge_cast(proj, pending.merge_id)
    assert again["idempotent"] is True


def test_split_clones_visual_roles_needs_review_and_idempotent(tmp_path):
    proj, uids = _seed_two_identities_with_media(tmp_path)
    reg = asset_store.load_registry(proj)

    res = asset_ops.apply_split(
        proj,
        expected_revision=reg.revision,
        source_entity_id="ENT-CHR-002",
        new_canonical="叶飞替身",
        look_uids=[uids["src_s1"]],
        plan_hash="split-hash-001",
    )
    assert res["idempotent"] is False
    new_eid = res["new_entity_id"]
    new_base_uid = res["new_base_uid"]
    new_s1_uid = res["clone_map"][uids["src_s1"]]

    mf = asset_media.load_manifest_v2(proj)
    # 新 base 克隆源 base 媒体，所有视觉 role 为 needs_review、hero_media_id=None、version=1、supersedes=None
    base_lm = mf.looks[new_base_uid]
    assert base_lm.hero_media_id is None
    assert base_lm.roles["appearance"][0].status == "needs_review"
    assert base_lm.roles["appearance"][0].version == 1
    assert base_lm.roles["appearance"][0].supersedes is None
    assert base_lm.roles["side"][0].status == "needs_review"

    s1_lm = mf.looks[new_s1_uid]
    assert s1_lm.hero_media_id is None
    assert s1_lm.roles["appearance"][0].status == "needs_review"
    assert s1_lm.roles["state_view"][0].status == "needs_review"
    assert len({
        base_lm.roles["appearance"][0].media_id,
        base_lm.roles["side"][0].media_id,
        s1_lm.roles["appearance"][0].media_id,
        s1_lm.roles["state_view"][0].media_id,
    }) == 4

    prov = fsio.read_json(os.path.join(proj, "assets", "asset_provenance.json"))
    clone_provs = [r for r in prov["artifacts"] if r.get("provider") == "clone"]
    assert len(clone_provs) == 4

    # 同一 plan_hash 重复执行幂等，不重复建 identity 也不重复发 MED
    again = asset_ops.apply_split(
        proj,
        expected_revision=reg.revision,
        source_entity_id="ENT-CHR-002",
        new_canonical="叶飞替身",
        look_uids=[uids["src_s1"]],
        plan_hash="split-hash-001",
    )
    assert again["idempotent"] is True
    assert again["new_entity_id"] == new_eid
    assert again["cloned_media"]["idempotent"] is True
    mf_after = asset_media.load_manifest_v2(proj)
    assert len(mf_after.looks[new_base_uid].roles["appearance"]) == 1
