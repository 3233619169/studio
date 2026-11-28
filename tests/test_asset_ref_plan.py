# -*- coding: utf-8 -*-
"""tests/test_asset_ref_plan.py — Task 3.2 `asset_media.build_ref_plan` 与 `derive_ref_needs` 测试。"""

from __future__ import annotations

import io
import json
import os

import pytest
from PIL import Image

from studio_core import asset_media, asset_store, asset_timeline, project_meta


def _png_bytes(width: int = 16, height: int = 9, color=(30, 50, 70)) -> bytes:
    im = Image.new("RGB", (width, height), color)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _approve(proj: str, uid: str, role: str, color=(20, 30, 40), *, frame_key=None, policy="anime"):
    res = asset_media.ingest(
        proj,
        _png_bytes(16, 9, color),
        uid,
        role,  # type: ignore[arg-type]
        frame_key=frame_key,
        provider_policy=policy,  # type: ignore[arg-type]
    )
    return asset_media.review(proj, uid, res["media_id"], "approved")


def _setup_rich_project(tmp_path):
    proj = str(tmp_path / "ref_plan_proj")
    os.makedirs(os.path.join(proj, "storyboard"), exist_ok=True)
    project_meta.update(proj, {"asset_material_mode": "M1", "video_model": "seedance20", "aspect_ratio": "16:9"})
    asset_store.mutate_batch(
        proj,
        expected_revision=0,
        ops=[
            {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001", "kind": "character", "canonical_name": "林渊"},
            {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base", "label": "青年", "from": {"chapter": 1}, "design_text": "青衣", "era": "teen"},
            {"op": "add_identity", "entity_id": "ENT-CHR-002", "base_code": "CHR-002", "kind": "character", "canonical_name": "沈清"},
            {"op": "add_look", "entity_id": "ENT-CHR-002", "variant_type": "base", "label": "白衣", "from": {"chapter": 1}, "design_text": "白裙"},
            {"op": "add_identity", "entity_id": "ENT-CHR-003", "base_code": "CHR-003", "kind": "character", "canonical_name": "墨老"},
            {"op": "add_look", "entity_id": "ENT-CHR-003", "variant_type": "base", "label": "黑袍", "from": {"chapter": 1}, "design_text": "黑袍"},
            {"op": "add_identity", "entity_id": "ENT-SCN-001", "base_code": "SCN-001", "kind": "scene", "canonical_name": "古刹"},
            {"op": "add_look", "entity_id": "ENT-SCN-001", "variant_type": "base", "label": "雨夜", "from": {"chapter": 1}, "design_text": "破败佛堂"},
            {"op": "add_identity", "entity_id": "ENT-PRP-001", "base_code": "PRP-001", "kind": "prop", "canonical_name": "古剑"},
            {"op": "add_look", "entity_id": "ENT-PRP-001", "variant_type": "base", "label": "未出鞘", "from": {"chapter": 1}, "design_text": "青铜古剑"},
        ],
    )
    reg = asset_store.load_registry(proj, strict=True)
    chr1_base = next(u for u, lk in reg.looks.items() if lk.entity_id == "ENT-CHR-001" and lk.variant_type == "base")
    asset_store.mutate_batch(
        proj,
        expected_revision=reg.revision,
        ops=[
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "form",
                "label": "中年",
                "from": {"chapter": 2},
                "parent_uid": chr1_base,
                "variation_text": "鬓角微霜",
                "era": "adult",
            }
        ],
    )
    reg2 = asset_store.load_registry(proj, strict=True)
    chr1_age = next(u for u, lk in reg2.looks.items() if lk.entity_id == "ENT-CHR-001" and lk.variant_type == "form")
    asset_store.mutate_batch(
        proj,
        expected_revision=reg2.revision,
        ops=[
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "outfit",
                "label": "战袍",
                "from": {"chapter": 2},
                "parent_uid": chr1_base,
                "face_ref_uid": chr1_age,
                "variation_text": "披黑金战袍",
                "era": "adult",
            }
        ],
    )
    reg3 = asset_store.load_registry(proj, strict=True)
    uids = {
        "chr1_base": chr1_base,
        "chr1_age": chr1_age,
        "chr1_outfit": next(u for u, lk in reg3.looks.items() if lk.entity_id == "ENT-CHR-001" and lk.variant_type == "outfit"),
        "chr2_base": next(u for u, lk in reg3.looks.items() if lk.entity_id == "ENT-CHR-002"),
        "chr3_base": next(u for u, lk in reg3.looks.items() if lk.entity_id == "ENT-CHR-003"),
        "scn1_base": next(u for u, lk in reg3.looks.items() if lk.entity_id == "ENT-SCN-001"),
        "prp1_base": next(u for u, lk in reg3.looks.items() if lk.entity_id == "ENT-PRP-001"),
    }
    (os.path.join(proj, "ledger.json"))
    with open(os.path.join(proj, "ledger.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                "characters": [
                    {"name": "林渊", "role": "主角"},
                    {"name": "沈清", "role": "配角"},
                    {"name": "墨老", "role": "配角"},
                ]
            },
            fh,
            ensure_ascii=False,
        )
    return proj, uids


def test_lineage_parent_and_face_ref_within_9_limit_and_over_budget_drops_r2_s2(tmp_path):
    proj, u = _setup_rich_project(tmp_path)
    _approve(proj, u["chr1_base"], "appearance", (10, 10, 10))
    _approve(proj, u["chr1_age"], "appearance", (20, 20, 20))
    _approve(proj, u["chr1_outfit"], "appearance", (30, 30, 30))
    _approve(proj, u["chr1_outfit"], "full_body_proportion", (31, 31, 31))
    _approve(proj, u["chr1_outfit"], "side", (32, 32, 32))
    _approve(proj, u["chr1_outfit"], "state_view", (33, 33, 33))
    _approve(proj, u["chr2_base"], "appearance", (40, 40, 40))
    _approve(proj, u["chr2_base"], "side", (41, 41, 41))
    _approve(proj, u["chr3_base"], "appearance", (50, 50, 50))
    _approve(proj, u["scn1_base"], "location", (60, 60, 60))
    _approve(proj, u["scn1_base"], "location_reverse", (61, 61, 61))
    _approve(proj, u["prp1_base"], "prop_form", (70, 70, 70))

    sb = {
        "chapter": 2,
        "segments": [
            {
                "segment_id": 1,
                "frame_mode": "reference",
                "sub_area": "反打",
                "subjects": [
                    {"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": u["chr1_outfit"], "look_id": "CHR-001-O1"},
                    {"slot": 2, "entity_id": "ENT-SCN-001", "look_uid": u["scn1_base"], "look_id": "SCN-001"},
                    {"slot": 3, "entity_id": "ENT-CHR-002", "look_uid": u["chr2_base"], "look_id": "CHR-002"},
                    {"slot": 4, "entity_id": "ENT-CHR-003", "look_uid": u["chr3_base"], "look_id": "CHR-003"},
                    {"slot": 5, "entity_id": "ENT-PRP-001", "look_uid": u["prp1_base"], "look_id": "PRP-001"},
                ],
                "shots": [
                    {"no": 1, "size": "全景", "move": "横移", "action_cn": "林渊侧身伤口渗血", "cast_overrides": []}
                ],
            }
        ],
    }
    needs = asset_timeline.derive_ref_needs(proj, 2, 1, storyboard=sb)
    assert needs.full and needs.side and needs.reverse and needs.state_view

    plan = asset_media.build_ref_plan(proj, 2, 1, "seedance20", storyboard=sb, needs=needs)
    assert plan.route == "reference"
    assert len(plan.slots) <= 9
    # 必保：parent, face_ref, lead hero
    assert any(s.lineage == "parent" and s.look_uid == u["chr1_base"] for s in plan.slots)
    assert any(s.lineage == "face_ref" and s.look_uid == u["chr1_age"] for s in plan.slots)
    assert any(s.source == "hero" and s.look_uid == u["chr1_outfit"] for s in plan.slots)
    # 超过 9 的配角可选 R2/props 等被写入 dropped
    assert len(plan.dropped) >= 1
    assert any(d["role"] in ("side", "prop_form", "appearance", "location_reverse") for d in plan.dropped)
    # name 不含 look_id / base_code 且唯一
    for s in plan.slots:
        assert "CHR-" not in s.name and "SCN-" not in s.name and "PRP-" not in s.name
        assert s.slot >= 1
    assert [s.slot for s in plan.slots] == list(range(1, len(plan.slots) + 1))

    # 30 图档位全部保留（无裁剪）
    plan_big = asset_media.build_ref_plan(proj, 2, 1, "seedance25", storyboard=sb, needs=needs)
    assert len(plan_big.slots) == 12
    assert any(s.role == "location_reverse" for s in plan_big.slots)
    assert any(s.role == "state_view" for s in plan_big.slots)


def test_needs_reverse_picks_s2_and_state_view_only_when_approved(tmp_path):
    proj, u = _setup_rich_project(tmp_path)
    _approve(proj, u["chr1_base"], "appearance", (10, 10, 10))
    _approve(proj, u["scn1_base"], "location", (20, 20, 20))
    _approve(proj, u["scn1_base"], "location_reverse", (21, 21, 21))
    # state_view 仅 ingest（未 approve）不得加入 ref_plan
    asset_media.ingest(proj, _png_bytes(16, 9, (99, 10, 10)), u["chr1_base"], "state_view", provider_policy="anime")

    sb = {
        "chapter": 1,
        "segments": [
            {
                "segment_id": 1,
                "sub_area": "反打",
                "subjects": [
                    {"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": u["chr1_base"]},
                    {"slot": 2, "entity_id": "ENT-SCN-001", "look_uid": u["scn1_base"]},
                ],
                "shots": [{"no": 1, "size": "中景", "move": "固定", "action_cn": "林渊伤口发作"}],
            }
        ],
    }
    needs = asset_timeline.derive_ref_needs(proj, 1, 1, storyboard=sb)
    assert needs.reverse is True
    assert needs.state_view is False  # 未 approved

    plan = asset_media.build_ref_plan(proj, 1, 1, "h3", storyboard=sb, needs=needs)
    assert any(s.role == "location_reverse" for s in plan.slots)
    assert not any(s.role == "state_view" for s in plan.slots)

    # 无 needs.reverse 不加 location_reverse
    plan_no_needs = asset_media.build_ref_plan(proj, 1, 1, "h3", storyboard=sb, needs={})
    assert not any(s.role == "location_reverse" for s in plan_no_needs.slots)


def test_frame_route_constraints_and_prev_last_frame_in_reference_route(tmp_path):
    proj, u = _setup_rich_project(tmp_path)
    _approve(proj, u["chr1_base"], "appearance", (10, 10, 10))
    _approve(proj, u["scn1_base"], "location", (20, 20, 20))
    _approve(proj, u["chr1_base"], "last_frame", (15, 15, 15), frame_key={"chapter": 1, "segment": 1, "kind": "last_frame"})
    _approve(proj, u["chr1_base"], "first_frame", (16, 16, 16), frame_key={"chapter": 1, "segment": 2, "kind": "first_frame"})

    # 1) frame_mode=first_last 带其他 cast -> 422 route_conflict
    sb_conflict = {
        "chapter": 1,
        "segments": [
            {
                "segment_id": 2,
                "frame_mode": "first_last",
                "subjects": [
                    {"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": u["chr1_base"]},
                    {"slot": 2, "entity_id": "ENT-SCN-001", "look_uid": u["scn1_base"]},
                ],
                "shots": [],
            }
        ],
    }
    with pytest.raises(asset_media.AssetMediaError) as exc_rc:
        asset_media.build_ref_plan(proj, 1, 2, "seedance25", storyboard=sb_conflict)
    assert exc_rc.value.code == "asset.feed.route_conflict"

    # 2) frame_mode=first_last 单人无 override -> route=frame，含 first_frame + prev last_frame
    sb_frame_ok = {
        "chapter": 1,
        "segments": [
            {
                "segment_id": 2,
                "frame_mode": "first_last",
                "subjects": [{"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": u["chr1_base"]}],
                "shots": [{"no": 1, "cast_overrides": []}],
            }
        ],
    }
    plan_frame = asset_media.build_ref_plan(proj, 1, 2, "seedance25", storyboard=sb_frame_ok)
    assert plan_frame.route == "frame"
    assert [s.role for s in plan_frame.slots] == ["first_frame", "last_frame"]
    assert all(s.frame_key is not None for s in plan_frame.slots)

    # 3) 默认 reference 路线，上一段 last_frame 作为普通 reference_image 加入（不含 first_frame）
    sb_ref = {
        "chapter": 1,
        "segments": [
            {
                "segment_id": 2,
                "frame_mode": "reference",
                "subjects": [{"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": u["chr1_base"]}],
                "shots": [{"no": 1, "cast_overrides": []}],
            }
        ],
    }
    plan_ref = asset_media.build_ref_plan(proj, 1, 2, "seedance25", storyboard=sb_ref)
    assert plan_ref.route == "reference"
    assert any(s.role == "last_frame" and s.source == "frame" for s in plan_ref.slots)
    assert not any(s.role == "first_frame" for s in plan_ref.slots)

    # 4) route=frame 第 1 段缺 last_frame 仍可单用 first_frame（仅 dropped WARN），缺 first_frame 报错 422
    _approve(proj, u["chr1_base"], "first_frame", (17, 17, 17), frame_key={"chapter": 1, "segment": 1, "kind": "first_frame"})
    plan_s1_frame = asset_media.build_ref_plan(
        proj,
        1,
        1,
        "seedance25",
        storyboard={
            "chapter": 1,
            "segments": [
                {
                    "segment_id": 1,
                    "frame_mode": "first_last",
                    "subjects": [{"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": u["chr1_base"]}],
                    "shots": [],
                }
            ],
        },
    )
    assert [s.role for s in plan_s1_frame.slots] == ["first_frame"]

    with pytest.raises(asset_media.AssetMediaError) as exc_fm:
        asset_media.build_ref_plan(
            proj,
            1,
            3,
            "seedance25",
            storyboard={
                "chapter": 1,
                "segments": [
                    {
                        "segment_id": 3,
                        "frame_mode": "first_last",
                        "subjects": [{"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": u["chr1_base"]}],
                        "shots": [],
                    }
                ],
            },
        )
    assert exc_fm.value.code == "asset.feed.frame_missing"


def test_real_face_unauthorized_and_lineage_budget_422(tmp_path):
    proj, u = _setup_rich_project(tmp_path)
    _approve(proj, u["chr1_base"], "appearance", (10, 10, 10))
    _approve(proj, u["chr1_age"], "appearance", (20, 20, 20))
    _approve(proj, u["chr1_outfit"], "appearance", (30, 30, 30))

    # 强行塞入 unauthorized 条目测试 build_ref_plan 拦截
    mf = asset_media.load_manifest_v2(proj)
    mf.looks[u["chr1_outfit"]].roles["appearance"][0].provider_policy = "real_face_unauthorized"
    asset_media.save_manifest_v2(proj, mf)

    sb = {
        "chapter": 2,
        "segments": [
            {"segment_id": 1, "subjects": [{"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": u["chr1_outfit"]}], "shots": []}
        ],
    }
    with pytest.raises(asset_media.AssetMediaError) as exc_pol:
        asset_media.build_ref_plan(proj, 2, 1, "seedance25", storyboard=sb)
    assert exc_pol.value.code == "asset.provider.policy"


def test_mandatory_lineage_exceeds_limit_raises_lineage_budget(tmp_path):
    proj = str(tmp_path / "budget_422")
    os.makedirs(os.path.join(proj, "storyboard"), exist_ok=True)
    project_meta.update(proj, {"asset_material_mode": "M1", "video_model": "h3", "aspect_ratio": "16:9"})
    ops = []
    ledger_chars = []
    for i in range(1, 6):
        eid = f"ENT-CHR-{i:03d}"
        code = f"CHR-{i:03d}"
        name = f"主角{i}"
        ops.append({"op": "add_identity", "entity_id": eid, "base_code": code, "kind": "character", "canonical_name": name})
        ops.append({"op": "add_look", "entity_id": eid, "variant_type": "base", "label": "常服", "from": {"chapter": 1}, "design_text": "衣"})
        ledger_chars.append({"name": name, "role": "主角"})
    asset_store.mutate_batch(proj, expected_revision=0, ops=ops)
    reg = asset_store.load_registry(proj, strict=True)
    ops2 = []
    for i in range(1, 6):
        eid = f"ENT-CHR-{i:03d}"
        base_u = next(u for u, lk in reg.looks.items() if lk.entity_id == eid and lk.variant_type == "base")
        ops2.append(
            {
                "op": "add_look",
                "entity_id": eid,
                "variant_type": "outfit",
                "label": "战衣",
                "from": {"chapter": 2},
                "parent_uid": base_u,
                "variation_text": "战甲",
            }
        )
    asset_store.mutate_batch(proj, expected_revision=reg.revision, ops=ops2)
    reg2 = asset_store.load_registry(proj, strict=True)
    with open(os.path.join(proj, "ledger.json"), "w", encoding="utf-8") as fh:
        json.dump({"characters": ledger_chars}, fh, ensure_ascii=False)
    subjects = []
    for idx_i in range(1, 6):
        eid = f"ENT-CHR-{idx_i:03d}"
        base_u = next(u for u, lk in reg2.looks.items() if lk.entity_id == eid and lk.variant_type == "base")
        out_u = next(u for u, lk in reg2.looks.items() if lk.entity_id == eid and lk.variant_type == "outfit")
        _approve(proj, base_u, "appearance", (idx_i * 10, 10, 10))
        _approve(proj, out_u, "appearance", (idx_i * 10 + 5, 20, 20))
        subjects.append({"slot": idx_i, "entity_id": eid, "look_uid": out_u})

    # 5 个 lead 非 base 造型 -> 每个占 parent + hero = 10 个必保槽位 > h3(9) -> 422 asset.feed.lineage_budget
    with pytest.raises(asset_media.AssetMediaError) as exc_bd:
        asset_media.build_ref_plan(
            proj,
            2,
            1,
            "h3",
            storyboard={"chapter": 2, "segments": [{"segment_id": 1, "subjects": subjects, "shots": []}]},
        )
    assert exc_bd.value.code == "asset.feed.lineage_budget"

