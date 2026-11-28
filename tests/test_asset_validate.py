# -*- coding: utf-8 -*-
"""tests/test_asset_validate.py — Task 1.3 asset_validate AR1–AR11 测试。"""

from __future__ import annotations

import json

import pytest

from studio_core import asset_store, asset_validate
from studio_core.contracts import AssetRegistry, FrameKey, Look, RefPlan, RefSlotModel


def _make_base_registry() -> AssetRegistry:
    return AssetRegistry.model_validate(
        {
            "version": 2,
            "schema_version": 2,
            "revision": 1,
            "next_look_seq": 3,
            "identities": {
                "ENT-CHR-001": {
                    "entity_id": "ENT-CHR-001",
                    "base_code": "CHR-001",
                    "kind": "character",
                    "canonical_name": "叶飞",
                    "names": [{"text": "叶飞", "kind": "canonical", "chapter": 1, "confirmed": True}],
                    "cast_ref": "叶飞",
                    "marks": [],
                    "distinct_from": [],
                }
            },
            "looks": {
                "LK-000001": {
                    "uid": "LK-000001",
                    "entity_id": "ENT-CHR-001",
                    "look_id": "CHR-001",
                    "variant_type": "base",
                    "label": "默认",
                    "from": {"chapter": 1},
                    "parent_uid": None,
                },
                "LK-000002": {
                    "uid": "LK-000002",
                    "entity_id": "ENT-CHR-001",
                    "look_id": "CHR-001-O1",
                    "variant_type": "outfit",
                    "label": "战甲",
                    "variation_text": "iron armor",
                    "from": {"chapter": 2},
                    "parent_uid": "LK-000001",
                },
            },
        }
    )


def test_o1b_and_frame_key_string_rejected_and_ar2():
    # Look 模型与 AR2 均拒绝 CHR-001-O1B
    with pytest.raises(ValueError):
        Look.model_validate(
            {
                "uid": "LK-000003",
                "entity_id": "ENT-CHR-001",
                "look_id": "CHR-001-O1B",
                "variant_type": "outfit",
                "label": "bad",
                "from": {"chapter": 2},
                "parent_uid": "LK-000001",
            }
        )

    reg = _make_base_registry()
    reg_raw = reg.model_dump(by_alias=True)
    # 绕过 Pydantic 构造非法 look_id 的视图以测试 AR2 纯函数
    bad_look = Look.model_construct(
        uid="LK-000003",
        entity_id="ENT-CHR-001",
        look_id="CHR-001-O1B",
        variant_type="outfit",
        label="bad",
        from_point=reg.looks["LK-000001"].from_point,
        parent_uid="LK-000001",
        marks_added=[],
        concealed_marks=[],
        conceal=False,
        fact_status="script",
        status="active",
    )
    reg.looks["LK-000003"] = bad_look
    findings = asset_validate.validate_registry(reg)
    assert any(f["code"] == "asset.look.valid" and f["level"] == "FAIL" for f in findings)


def test_ar3_shot_override_unknown_entity_and_route_frame_conflict():
    reg = _make_base_registry()
    sb_unknown_ov = {
        "segments": [
            {
                "segment_id": 1,
                "subjects": [{"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": "LK-000001", "name": "叶飞"}],
                "shots": [
                    {"no": 1, "cast_overrides": [{"entity_id": "ENT-CHR-999", "look_uid": "LK-000001"}]}
                ],
            }
        ]
    }
    f_ov = asset_validate.validate_storyboard_casting(reg, 1, sb_unknown_ov, strict_new=True)
    assert any(f["code"] == "asset.casting.resolved" and f["level"] == "FAIL" for f in f_ov)

    sb_frame_conflict = {
        "segments": [
            {
                "segment_id": 1,
                "frame_mode": "first_last",
                "subjects": [{"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": "LK-000001", "name": "叶飞"}],
                "shots": [
                    {"no": 1, "cast_overrides": [{"entity_id": "ENT-CHR-001", "look_uid": "LK-000002"}]}
                ],
            }
        ]
    }
    f_rt = asset_validate.validate_storyboard_casting(reg, 1, sb_frame_conflict, strict_new=True)
    assert any(f["code"] == "asset.feed.route_conflict" and f["level"] == "FAIL" for f in f_rt)


def test_ar6_route_frame_with_reference_and_ar9_missing_parent_media():
    reg = _make_base_registry()
    plan = RefPlan(
        project="p",
        chapter=2,
        segment=1,
        model="h3",
        route="frame",
        slots=[
            RefSlotModel(
                slot=1,
                subject=1,
                name="叶飞",
                look_uid="LK-000001",
                ref="APPEARANCE",
                role="appearance",
                media_id="MED-111111111111",
                version=1,
                sha256="a" * 64,
                file="assets/objects/" + "a" * 64 + ".png",
                video_ready=True,
                source="hero",
            )
        ],
    )
    f_plan = asset_validate.validate_ref_plan(plan)
    assert any(f["code"] == "asset.feed.route_conflict" and f["level"] == "FAIL" for f in f_plan)

    # 非 base 缺父图 approved media -> AR9 FAIL
    f_ar9 = asset_validate.validate_look_lineage(reg, "LK-000002", media_index={}, for_generation=True)
    assert any(f["code"] == "asset.lineage.verified" and f["level"] == "FAIL" for f in f_ar9)


def test_ar4_evidence_ar7_ready_and_ar11_provider_policy():
    reg = _make_base_registry()
    assert asset_validate.validate_evidence_window("叶飞推门进来，左袖被划破。", "左袖被划破", "叶飞") == []
    bad_ev = asset_validate.validate_evidence_window("叶飞推门进来。", "不存在的原文", "叶飞")
    assert bad_ev[0]["code"] == "asset.resolution.evidence"

    media_idx = {
        "LK-000001": {
            "appearance": [
                {
                    "media_id": "MED-111111111111",
                    "status": "approved",
                    "integrity": "ok",
                    "is_hero": True,
                    "provider_policy": "real_face_unauthorized",
                }
            ]
        }
    }
    f_media = asset_validate.validate_media_ready(reg, ["LK-000001", "LK-000002"], media_idx, material_mode="M2")
    assert any(f["code"] == "asset.provider.policy" and f["level"] == "FAIL" for f in f_media)
    assert any(f["code"] == "asset.media.ready" and f["level"] == "FAIL" and f["look_uid"] == "LK-000002" for f in f_media)
