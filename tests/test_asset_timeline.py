# -*- coding: utf-8 -*-
"""tests/test_asset_timeline.py — Task 1.2 cast_lock / asset_timeline 测试。"""

from __future__ import annotations

import json

import pytest

from studio_core import asset_store, asset_timeline, cast_lock
from studio_core.contracts import FromPoint, Mark, MarkPoint


def _seed_timeline_proj(tmp_path):
    proj = str(tmp_path / "proj")
    (tmp_path / "proj" / "storyboard").mkdir(parents=True)
    (tmp_path / "proj" / "assets" / "objects").mkdir(parents=True)
    (tmp_path / "proj" / "ledger.json").write_text(
        json.dumps(
            {
                "project": "t",
                "characters": [
                    {
                        "name": "叶飞",
                        "role": "主角",
                        "cast": {
                            "cluster": "cn",
                            "sex": "男",
                            "age_band": "18 岁",
                            "build": "175cm 精瘦",
                            "head_ratio": "7.0",
                            "hair": "黑色束发",
                            "marks": ["左眉尾小疤"],
                            "wardrobe": "青衫",
                            "anti_drift": ["西装"],
                            "en": {
                                "build": "175cm lean",
                                "hair": "black topknot",
                                "wardrobe": "blue tunic",
                                "marks": "scar at left brow tail",
                            },
                        },
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    asset_store.mutate_batch(
        proj,
        0,
        [
            {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001", "kind": "character", "canonical_name": "叶飞", "cast_ref": "叶飞"},
            {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base", "label": "青衫常服", "from": {"chapter": 1}},
            {"op": "add_mark", "entity_id": "ENT-CHR-001", "mark": Mark(mark_id="M-01", target="outfit", zone="outer", kind="tear", label="左袖裂口", severity="medium", since=FromPoint(chapter=2, segment=1)).model_dump()},
            {"op": "add_mark", "entity_id": "ENT-CHR-001", "mark": Mark(mark_id="M-02", target="body", zone="hand_r", kind="wound", label="手背伤口", severity="light", since=FromPoint(chapter=3, segment=1), clear=MarkPoint(event="痊愈", chapter=6, segment=1, evidence="伤口愈合")).model_dump()},
            {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "outfit", "label": "战损", "from": {"chapter": 2, "segment": 1}, "marks_added": ["M-01"], "variation_text": "torn left sleeve"},
            {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "disguise", "label": "黑袍蒙面", "from": {"chapter": 5, "segment": 1}, "conceal": True, "concealed_marks": ["M-01"], "variation_text": "black hood"},
            {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "state", "label": "少年叶飞", "from": {"chapter": 1}, "era": "child", "variation_text": "10yo boy"},
        ],
    )
    return proj, tmp_path / "proj"


def test_cast_lock_render_lock_and_record(tmp_path):
    proj, _p = _seed_timeline_proj(tmp_path)
    reg = asset_store.load_registry(proj, strict=True)
    rec = cast_lock.record_from_ledger(proj, "叶飞")
    assert isinstance(rec, dict)
    assert rec["cluster_code"] == "cn"
    lock_str = cast_lock.render_lock(proj, reg.identities["ENT-CHR-001"], reg)
    assert "East Asian Chinese face" in lock_str
    assert cast_lock.canonical_hash(rec).startswith("sha256:")


def test_resolve_look_explicit_era_base_invalid_and_marks_clear_exclusive(tmp_path):
    proj, _p = _seed_timeline_proj(tmp_path)
    reg = asset_store.load_registry(proj, strict=True)

    # explicit look_uid
    r_exp = asset_timeline.resolve_look(reg, "ENT-CHR-001", 2, 1, look_uid="LK-000002")
    assert r_exp and r_exp.look.uid == "LK-000002"
    assert [m.mark_id for m in r_exp.active_marks] == ["M-01"]

    # Ch3 body mark M-02 自动注入；D1 conceal 只遮 M-01 不遮 M-02
    r_dis = asset_timeline.resolve_look(reg, "ENT-CHR-001", 5, 1, look_uid="LK-000003")
    assert r_dis and [m.mark_id for m in r_dis.active_marks] == ["M-02"]

    # Ch6 段 1 clear 独占：M-02 在第 6 章第 1 段已清除
    r_cleared = asset_timeline.resolve_look(reg, "ENT-CHR-001", 6, 1, look_uid="LK-000001")
    assert r_cleared and r_cleared.active_marks == []

    # flashback + era=child -> LK-000004；缺 era -> None；无 era 闪回 -> base
    r_era = asset_timeline.resolve_look(reg, "ENT-CHR-001", 4, 1, segment_mode="flashback", segment_era="child")
    assert r_era and r_era.look.uid == "LK-000004"
    assert asset_timeline.resolve_look(reg, "ENT-CHR-001", 4, 1, segment_mode="flashback", segment_era="elder") is None
    r_fb_base = asset_timeline.resolve_look(reg, "ENT-CHR-001", 4, 1, segment_mode="flashback", segment_era=None)
    assert r_fb_base and r_fb_base.look.uid == "LK-000001"

    # invalid look_uid -> ValueError
    with pytest.raises(ValueError):
        asset_timeline.resolve_look(reg, "ENT-CHR-001", 1, 1, look_uid="LK-999999")
    with pytest.raises(ValueError):
        asset_timeline.resolve_look(reg, "ENT-CHR-001", 1, 1, look_uid="bad")


def test_appearances_for_shot_override_union_and_merge_source_deps(tmp_path):
    proj, p = _seed_timeline_proj(tmp_path)
    # 段 1：镜 1 用默认 LK-000001，镜 2 覆盖 LK-000002 -> union 含两者
    (p / "storyboard" / "ch-002.json").write_text(
        json.dumps(
            {
                "chapter": 2,
                "segments": [
                    {
                        "segment_id": 1,
                        "subjects": [{"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": "LK-000001", "name": "叶飞"}],
                        "shots": [
                            {"no": 1, "size": "中景", "action_cn": "站立", "cast_overrides": []},
                            {"no": 2, "size": "全景", "action_cn": "全身出剑", "cast_overrides": [{"entity_id": "ENT-CHR-001", "look_uid": "LK-000002"}]},
                        ],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    apps = asset_timeline.appearances_for(proj, 2)
    assert [lk.uid for lk, _s in apps] == ["LK-000001", "LK-000002"]

    # 段内所有镜都覆盖 -> 默认 look 不进 union
    (p / "storyboard" / "ch-003.json").write_text(
        json.dumps(
            {
                "chapter": 3,
                "segments": [
                    {
                        "segment_id": 1,
                        "subjects": [{"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": "LK-000001", "name": "叶飞"}],
                        "shots": [
                            {"no": 1, "size": "近景", "action_cn": "侧身看", "cast_overrides": [{"entity_id": "ENT-CHR-001", "look_uid": "LK-000002"}]},
                        ],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assert [lk.uid for lk, _s in asset_timeline.appearances_for(proj, 3)] == ["LK-000002"]

    # 改 look_id -> asset_deps 不变 (fresh)；改 look variation_text -> asset_deps 变 (stale)
    d1 = asset_timeline.chapter_asset_deps(proj, 3)
    assert "ENT-CHR-001" in d1["identities"]
    assert "LK-000002" in d1["looks"]
    assert "LK-000001" in d1["looks"]  # parent_uid 也纳入依赖切片

    reg = asset_store.load_registry(proj, strict=True)
    asset_store.mutate_batch(proj, reg.revision, [{"op": "rekey_look", "look_uid": "LK-000002", "new_look_id": "CHR-001-O9"}])
    d2 = asset_timeline.chapter_asset_deps(proj, 3)
    assert d1["asset_digest"] == d2["asset_digest"]

    reg = asset_store.load_registry(proj, strict=True)
    asset_store.mutate_batch(proj, reg.revision, [{"op": "update_look", "look_uid": "LK-000002", "patch": {"variation_text": "bloody torn sleeve"}}])
    d3 = asset_timeline.chapter_asset_deps(proj, 3)
    assert d3["asset_digest"] != d1["asset_digest"]


def test_asset_deps_keys_target_after_merge_and_derive_ref_needs(tmp_path):
    proj, p = _seed_timeline_proj(tmp_path)
    reg = asset_store.load_registry(proj, strict=True)
    asset_store.mutate_batch(
        proj,
        reg.revision,
        [
            {"op": "add_identity", "entity_id": "ENT-CHR-002", "base_code": "CHR-002", "kind": "character", "canonical_name": "神秘客"},
            {"op": "add_look", "entity_id": "ENT-CHR-002", "variant_type": "base", "label": "黑衣", "from": {"chapter": 1}},
        ],
    )
    reg2 = asset_store.load_registry(proj, strict=True)
    src_uid = next(l.uid for l in reg2.looks.values() if l.entity_id == "ENT-CHR-002")

    # 旧分镜仍持旧 entity_id = ENT-CHR-002
    (p / "storyboard" / "ch-001.json").write_text(
        json.dumps(
            {
                "chapter": 1,
                "segments": [
                    {
                        "segment_id": 1,
                        "sub_area": "反打",
                        "subjects": [{"slot": 1, "entity_id": "ENT-CHR-002", "look_uid": src_uid, "name": "神秘客"}],
                        "shots": [{"no": 1, "size": "全景", "move": "环绕", "action_cn": "背对转身离去"}],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    asset_store.apply_merge_plan(proj, reg2.revision, "ENT-CHR-002", "ENT-CHR-001")
    deps = asset_timeline.chapter_asset_deps(proj, 1)
    # identities 键必须是 target (ENT-CHR-001)，而不是 source (ENT-CHR-002)
    assert "ENT-CHR-001" in deps["identities"]
    assert "ENT-CHR-002" not in deps["identities"]

    needs = asset_timeline.derive_ref_needs(proj, 1, 1)
    assert needs.full is True
    assert needs.side is True
    assert needs.back is True
    assert needs.reverse is False  # 本段只有 character，无 scene
