# -*- coding: utf-8 -*-
"""tests/test_asset_contracts.py — Task 0.4 §3.1-§3.9 Pydantic v2 契约测试。"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from studio_core import contracts


def test_minimal_project_fixture_round_trip(minimal_project):
    raw_reg = json.loads((minimal_project / "assets" / ".asset_list.json").read_text(encoding="utf-8"))
    reg = contracts.AssetRegistry.model_validate(raw_reg)
    dumped = reg.model_dump(by_alias=True)
    reg2 = contracts.AssetRegistry.model_validate(dumped)
    assert reg2 == reg
    assert reg.looks["LK-000001"].from_point.chapter == 1

    raw_mf = json.loads((minimal_project / "assets" / "ref_manifest.json").read_text(encoding="utf-8"))
    mf = contracts.RefManifest.model_validate(raw_mf)
    assert contracts.RefManifest.model_validate(mf.model_dump()) == mf

    raw_sb = json.loads((minimal_project / "storyboard" / "ch-001.json").read_text(encoding="utf-8"))
    seg = contracts.StoryboardSegment.model_validate(raw_sb["segments"][0])
    assert seg.subjects[0].look_uid == "LK-000001"
    assert seg.frame_mode == "reference"


def test_frame_key_must_be_object_not_string():
    fk = contracts.FrameKey(chapter=1, segment=2, kind="first_frame")
    assert fk.model_dump() == {"chapter": 1, "segment": 2, "kind": "first_frame"}

    with pytest.raises(ValidationError):
        contracts.FrameKey.model_validate("ch-001-seg-02-first_frame")

    with pytest.raises(ValidationError):
        contracts.RefSlotModel.model_validate(
            {
                "slot": 1,
                "subject": 1,
                "name": "叶飞",
                "look_uid": "LK-000001",
                "ref": "FIRST_FRAME",
                "role": "first_frame",
                "media_id": "MED-0123456789ab",
                "version": 1,
                "sha256": "a" * 64,
                "file": "assets/objects/" + "a" * 64 + ".png",
                "frame_key": "ch-001-seg-01-first",
                "video_ready": True,
                "source": "frame",
            }
        )


def test_media_roles_and_statuses_strict():
    assert "state_view" in contracts.MediaRole.__args__
    assert "state" not in contracts.MediaRole.__args__
    assert "frame" not in contracts.MediaRole.__args__
    assert "stale" in contracts.MediaStatus.__args__
    assert "stale" in contracts.ProvenanceStatus.__args__

    with pytest.raises(ValidationError):
        contracts.AssetMediaItemResponse.model_validate(
            {
                "look_uid": "LK-000001",
                "role": "state",
                "media_id": "MED-0123456789ab",
                "object_id": "OBJ-" + "a" * 64,
                "version": 1,
                "sha256": "a" * 64,
                "file": "assets/objects/" + "a" * 64 + ".png",
                "status": "approved",
                "integrity": "ok",
            }
        )

    # first_frame 必须带 frame_key，非 frame 不得带 frame_key
    with pytest.raises(ValidationError):
        contracts.MediaEntry.model_validate(
            {
                "media_id": "MED-0123456789ab",
                "object_id": "OBJ-" + "a" * 64,
                "version": 1,
                "sha256": "a" * 64,
                "file": "assets/objects/" + "a" * 64 + ".png",
                "role": "first_frame",
                "slot_eligible": True,
                "aspect_ratio": "16:9",
                "status": "needs_review",
                "created_at": "2026-11-26T12:00:00+08:00",
            }
        )

    with pytest.raises(ValidationError):
        contracts.MediaEntry.model_validate(
            {
                "media_id": "MED-0123456789ab",
                "object_id": "OBJ-" + "a" * 64,
                "version": 1,
                "sha256": "a" * 64,
                "file": "assets/objects/" + "a" * 64 + ".png",
                "role": "appearance",
                "slot_eligible": True,
                "aspect_ratio": "3:4",
                "status": "stale",
                "frame_key": {"chapter": 1, "segment": 1, "kind": "first_frame"},
                "created_at": "2026-11-26T12:00:00+08:00",
            }
        )


def test_look_o1b_rejected_and_from_alias_round_trip():
    look = contracts.Look.model_validate(
        {
            "uid": "LK-000002",
            "entity_id": "ENT-CHR-001",
            "look_id": "CHR-001-O2",
            "variant_type": "outfit",
            "label": "战袍",
            "from": {"chapter": 2, "segment": 1},
            "parent_uid": "LK-000001",
        }
    )
    assert look.from_point.chapter == 2
    assert look.model_dump(by_alias=True)["from"] == {"chapter": 2, "segment": 1}

    # populate_by_name=True 也接受 from_point
    look2 = contracts.Look(
        uid="LK-000002",
        entity_id="ENT-CHR-001",
        look_id="CHR-001-O2",
        variant_type="outfit",
        label="战袍",
        from_point=contracts.FromPoint(chapter=2, segment=1),
        parent_uid="LK-000001",
    )
    assert look2 == look

    with pytest.raises(ValidationError):
        contracts.Look.model_validate(
            {
                "uid": "LK-000002",
                "entity_id": "ENT-CHR-001",
                "look_id": "CHR-001-O1B",
                "variant_type": "outfit",
                "label": "战袍",
                "from": {"chapter": 2},
                "parent_uid": "LK-000001",
            }
        )


def test_extra_forbid_and_ref_slot_no_asset_field():
    assert "asset" not in contracts.RefSlotModel.model_fields
    assert "code" not in contracts.RefSlotModel.model_fields
    assert "code" not in contracts.SubjectSlotModel.model_fields

    with pytest.raises(ValidationError):
        contracts.SubjectSlotModel.model_validate(
            {"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": "LK-000001", "unexpected": 1}
        )

    with pytest.raises(ValidationError):
        contracts.ShotCastOverride.model_validate(
            {"entity_id": "ENT-CHR-001", "look_uid": "LK-000001", "extra_field": "x"}
        )

    with pytest.raises(ValidationError):
        contracts.Identity.model_validate(
            {
                "entity_id": "ENT-CHR-001",
                "base_code": "CHR-001",
                "kind": "character",
                "canonical_name": "叶飞",
                "legacy_extra": True,
            }
        )

    with pytest.raises(ValidationError):
        contracts.AssetBatchMutationRequest.model_validate(
            {
                "expected_revision": 1,
                "ops": [{"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "outfit", "label": "x", "from": {"chapter": 1}, "bad_extra": 1}],
            }
        )


def test_organization_affiliation_and_view_prompts_round_trip():
    org = contracts.OrganizationSpec(
        org_id="ORG-001",
        name="玄天宗",
        aliases=["玄天"],
        rank_uniforms=[contracts.OrganizationRankUniform(rank="杂役弟子", palette="粗布灰衣")],
    )
    affiliation = contracts.CharacterAffiliation(
        org_id="ORG-001", org_name="玄天宗", rank="杂役弟子",
        membership_status="member", evidence="原文",
    )
    locks = contracts.PromptLocks(
        master_prompt="中性母图",
        view_prompts={"appearance": "中性母图", "back": "背面全身"},
    )
    request = contracts.AssetBatchMutationRequest.model_validate({
        "expected_revision": 0,
        "ops": [{
            "op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001",
            "kind": "character", "canonical_name": "张超", "affiliation": affiliation.model_dump(),
            "prompt_locks": locks.model_dump(),
        }],
    })
    restored = contracts.AssetBatchMutationRequest.model_validate(request.model_dump())
    assert restored.ops[0].affiliation == affiliation
    assert restored.ops[0].prompt_locks.view_prompts["back"] == "背面全身"

    upsert = contracts.UpsertOrganizationOp(op="upsert_organization", organization=org)
    assert contracts.UpsertOrganizationOp.model_validate(upsert.model_dump()) == upsert
    assert contracts.AssetListResponse(
        revision=0, identities=[], looks=[], media_index={}, proposals=[], organizations={"ORG-001": org},
    ).organizations["ORG-001"].name == "玄天宗"


def test_batch_ops_and_response_models_round_trip():
    req = contracts.AssetBatchMutationRequest.model_validate(
        {
            "expected_revision": 0,
            "ops": [
                {
                    "op": "add_identity",
                    "entity_id": "ENT-CHR-001",
                    "base_code": "CHR-001",
                    "kind": "character",
                    "canonical_name": "叶飞",
                    "client_ref": "new:1",
                },
                {
                    "op": "add_look",
                    "entity_id": "ENT-CHR-001",
                    "variant_type": "base",
                    "label": "默认",
                    "from": {"chapter": 1},
                    "uid": None,
                },
            ],
        }
    )
    assert len(req.ops) == 2

    plan = contracts.RefPlan.model_validate(
        {
            "schema": "ref-plan@2",
            "project": "p",
            "chapter": 1,
            "segment": 1,
            "model": "seedance25",
            "route": "reference",
            "slots": [
                {
                    "slot": 1,
                    "subject": 1,
                    "name": "叶飞",
                    "look_uid": "LK-000001",
                    "look_id": "CHR-001",
                    "ref": "APPEARANCE",
                    "role": "appearance",
                    "lineage": None,
                    "media_id": "MED-0123456789ab",
                    "version": 1,
                    "sha256": "a" * 64,
                    "file": "assets/objects/" + "a" * 64 + ".png",
                    "video_ready": True,
                    "source": "hero",
                }
            ],
            "dropped": [],
            "route_exclusive": "no first_frame/last_frame",
        }
    )
    assert plan.model_dump(by_alias=True)["schema"] == "ref-plan@2"
    assert plan.slots[0].name == "叶飞"

    deps = contracts.AssetDeps(
        identities={"ENT-CHR-001": {"kind": "character"}},
        looks={"LK-000001": {"entity_id": "ENT-CHR-001"}},
        media={"LK-000001": {"roles_digest": "sha256:" + "0" * 64}},
        asset_digest="sha256:" + "1" * 64,
    )
    sm = contracts.SourceManifest(
        chapters={
            "1": contracts.ChapterRecord(
                files={"03-画风锁.md": "sha256:" + "2" * 64},
                asset_deps=deps,
                prompt_sha256="sha256:" + "3" * 64,
                prompt_chars=123,
            )
        }
    )
    assert contracts.SourceManifest.model_validate(sm.model_dump()) == sm
