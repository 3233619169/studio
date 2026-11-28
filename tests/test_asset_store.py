# -*- coding: utf-8 -*-
"""tests/test_asset_store.py — Task 1.1 asset_store v2 测试。"""

from __future__ import annotations

import json

import pytest

from studio_core import asset_store
from studio_core.contracts import FromPoint, Mark, NameEntry


def test_load_registry_empty_corrupt_and_strict(tmp_path):
    proj = str(tmp_path / "proj")
    reg = asset_store.load_registry(proj, strict=False)
    assert reg.version == 2
    assert reg.identities == {}

    with pytest.raises(asset_store.AssetRegistryCorrupt):
        asset_store.load_registry(proj, strict=True)

    (tmp_path / "proj" / "assets").mkdir(parents=True)
    (tmp_path / "proj" / "assets" / ".asset_list.json").write_text("{corrupt", encoding="utf-8")
    with pytest.raises(asset_store.AssetRegistryCorrupt):
        asset_store.load_registry(proj, strict=False)


def test_batch_add_identity_and_add_look_and_revision_conflict(tmp_path):
    proj = str(tmp_path / "proj")
    res = asset_store.mutate_batch(
        proj,
        0,
        [
            {
                "op": "add_identity",
                "entity_id": "ENT-CHR-001",
                "base_code": "CHR-001",
                "kind": "character",
                "canonical_name": "叶飞",
                "client_ref": "c1",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "base",
                "label": "常服",
                "from": {"chapter": 1},
                "uid": None,
                "client_ref": "l1",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "outfit",
                "label": "战袍",
                "from": {"chapter": 2, "segment": 1},
                "uid": None,
                "client_ref": "l2",
            },
        ],
    )
    assert res.revision == 1
    assert len(res.created) == 3
    assert res.created[1]["look_uid"] == "LK-000001"
    assert res.created[1]["look_id"] == "CHR-001"
    assert res.created[2]["look_uid"] == "LK-000002"
    assert res.created[2]["look_id"] == "CHR-001-O1"

    reg = asset_store.load_registry(proj, strict=True)
    assert reg.next_look_seq == 3
    assert reg.looks["LK-000002"].parent_uid == "LK-000001"

    # revision 冲突 409
    with pytest.raises(asset_store.AssetRevisionConflict):
        asset_store.mutate_batch(
            proj,
            0,
            [{"op": "add_name", "entity_id": "ENT-CHR-001", "name": NameEntry(text="小飞", kind="alias", chapter=1).model_dump()}],
        )

    events = asset_store.read_events(proj)
    assert len(events) == 1
    assert events[0]["type"] == "batch"
    assert events[0]["before_revision"] == 0
    assert events[0]["after_revision"] == 1
    assert asset_store.verify_events(proj) == []


def test_merge_preserves_uid_clamps_from_and_avoids_duplicate_base(tmp_path):
    proj = str(tmp_path / "proj")
    asset_store.mutate_batch(
        proj,
        0,
        [
            {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001", "kind": "character", "canonical_name": "叶飞"},
            {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base", "label": "常服", "from": {"chapter": 10}},
            {"op": "add_identity", "entity_id": "ENT-CHR-002", "base_code": "CHR-002", "kind": "character", "canonical_name": "黑袍人"},
            {"op": "add_look", "entity_id": "ENT-CHR-002", "variant_type": "base", "label": "黑袍", "from": {"chapter": 2}},
            {"op": "add_look", "entity_id": "ENT-CHR-002", "variant_type": "state", "label": "重伤", "from": {"chapter": 5}},
        ],
    )
    before = asset_store.load_registry(proj, strict=True)
    src_base_uid = next(l.uid for l in before.looks.values() if l.entity_id == "ENT-CHR-002" and l.variant_type == "base")
    src_state_uid = next(l.uid for l in before.looks.values() if l.entity_id == "ENT-CHR-002" and l.variant_type == "state")

    merged = asset_store.apply_merge_plan(proj, 1, "ENT-CHR-002", "ENT-CHR-001")
    assert merged["revision"] == 2

    after = asset_store.load_registry(proj, strict=True)
    assert after.identities["ENT-CHR-002"].status == "retired"
    assert after.identities["ENT-CHR-002"].merged_into == "ENT-CHR-001"
    # uid 不变，归属改为 target，无重复 base
    assert after.looks[src_base_uid].entity_id == "ENT-CHR-001"
    assert after.looks[src_base_uid].variant_type == "outfit"
    assert after.looks[src_base_uid].look_id == "CHR-001-O1"
    assert after.looks[src_base_uid].from_point == FromPoint(chapter=10)
    assert after.looks[src_state_uid].entity_id == "ENT-CHR-001"
    assert after.looks[src_state_uid].look_id == "CHR-001-S1"
    assert after.looks[src_state_uid].from_point == FromPoint(chapter=10)

    active_bases = [l for l in after.looks.values() if l.entity_id == "ENT-CHR-001" and l.variant_type == "base"]
    assert len(active_bases) == 1

    events = asset_store.read_events(proj)
    assert any(e["type"] == "identity.merge" for e in events)
    assert any(e["type"] == "look.rekey" for e in events)
    merge_ev = next(e for e in events if e["type"] == "identity.merge")
    assert merge_ev["payload"]["original_from"][src_base_uid] == {"chapter": 2, "segment": None}


def test_history_keeps_max_three_versions_and_known_entity_index(tmp_path):
    proj = str(tmp_path / "proj")
    r = asset_store.mutate_batch(
        proj,
        0,
        [
            {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001", "kind": "character", "canonical_name": "叶飞"},
            {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base", "label": "默认", "from": {"chapter": 1}},
        ],
    ).revision
    for i in range(1, 6):
        r = asset_store.mutate_batch(
            proj,
            r,
            [{"op": "add_mark", "entity_id": "ENT-CHR-001", "mark": Mark(mark_id=f"M-{i:02d}", target="body", zone="hand_r", kind="scar", label=f"伤{i}", severity="light", since=FromPoint(chapter=i)).model_dump()}],
        ).revision

    hfiles = list((tmp_path / "proj" / ".studio" / "registry_history").glob("registry-v*.json"))
    assert len(hfiles) == 3

    reg = asset_store.load_registry(proj, strict=True)
    idx = asset_store.known_entity_index(reg)
    assert len(idx) == 1
    assert idx[0]["entity_id"] == "ENT-CHR-001"
