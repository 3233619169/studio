# -*- coding: utf-8 -*-
"""Task 2.2 — asset_extract 提案契约 / proposal_key / group_id / apply_proposals 测试。"""

from __future__ import annotations

import os
import pytest

from studio_core import asset_extract, asset_store
from studio_core.contracts import AssetExtractProposalSchema


def _make_v2_project(tmp_path) -> str:
    proj = str(tmp_path / "extract_v2")
    os.makedirs(os.path.join(proj, "assets"), exist_ok=True)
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
                "from": {"chapter": 1, "segment": 1},
                "design_text": "青衫少年",
            },
        ],
    )
    return proj


def test_schema_appearance_backward_compat_and_kind_changes():
    # 旧字段 appearance 读入时自动兼容为 cast
    schema = AssetExtractProposalSchema.model_validate(
        {
            "proposed_identities": [
                {
                    "client_ref": "c1",
                    "canonical_name": "柳依依",
                    "kind": "character",
                    "appearance": "白衣银簪，冷清面容",
                    "chapter": 2,
                    "evidence": "第2章柳依依登场",
                }
            ],
            "proposed_looks": [
                {
                    "proposed_identity_ref": "c1",
                    "variant_type": "state",
                    "label": "战损",
                    "from": {"chapter": 2, "segment": 3},
                    "variation_text": "袖口撕裂",
                    "chapter": 2,
                    "segment": 3,
                    "evidence": "第2章第3段受伤",
                }
            ],
            "proposed_kind_changes": [
                {
                    "entity_id": "ENT-PRP-001",
                    "from_kind": "prop",
                    "to_kind": "character",
                    "chapter": 2,
                    "evidence": "剑灵化形开口",
                }
            ],
        }
    )
    assert schema.proposed_identities[0].cast == "白衣银簪，冷清面容"
    assert len(schema.proposed_kind_changes) == 1
    assert schema.proposed_looks[0].proposed_identity_ref == "c1"

    # merge_candidates 兼容旧 appearance 与新 cast
    merged = asset_extract.merge_candidates(
        {},
        {
            "characters": [
                {"name": "甲", "appearance": "旧字段外观", "aliases": []},
                {"name": "乙", "cast": "新字段造型", "aliases": []},
            ]
        },
    )
    by_name = {c["name"]: c for c in merged["characters"]}
    assert by_name["甲"]["cast"] == "旧字段外观"
    assert by_name["乙"]["cast"] == "新字段造型"


def test_proposal_key_and_group_id_invariant_across_client_ref_renumber():
    batch_a = {
        "proposed_identities": [
            {
                "client_ref": "tmp_id_1",
                "canonical_name": "张超（反派）",
                "kind": "character",
                "cast": "黑衣壮汉",
                "chapter": 3,
                "segment": 1,
                "evidence": "第3章张超上台",
            }
        ],
        "proposed_looks": [
            {
                "proposed_identity_ref": "tmp_id_1",
                "variant_type": "outfit",
                "label": "黑甲夜行",
                "from": {"chapter": 3, "segment": 2},
                "variation_text": "玄铁轻甲",
                "chapter": 3,
                "segment": 2,
                "evidence": "第3章换夜行甲",
            }
        ],
    }
    batch_b = {
        "proposed_identities": [{**batch_a["proposed_identities"][0], "client_ref": "tmp_ref_999"}],
        "proposed_looks": [{**batch_a["proposed_looks"][0], "proposed_identity_ref": "tmp_ref_999"}],
    }

    props_a = asset_extract.build_proposals(batch_a, chapter=3, created_at="2026-11-26T00:00:00+00:00")
    props_b = asset_extract.build_proposals(batch_b, chapter=3, created_at="2026-11-26T00:00:00+00:00")

    assert [p.proposal_key for p in props_a] == [p.proposal_key for p in props_b]
    assert [p.group_id for p in props_a] == [p.group_id for p in props_b]
    # 同组 new_identity + new_look 共享同一个稳定 group_id
    assert props_a[0].group_id is not None
    assert props_a[0].group_id == props_a[1].group_id


def test_apply_proposals_group_atomic_and_kind_change_manual_only(tmp_path):
    proj = _make_v2_project(tmp_path)
    reg = asset_store.load_registry(proj)

    props = asset_extract.build_proposals(
        {
            "proposed_identities": [
                {
                    "client_ref": "id_lvy",
                    "canonical_name": "柳依依",
                    "kind": "character",
                    "cast": "白裙长剑",
                    "chapter": 2,
                    "evidence": "第2章柳依依初次登场",
                }
            ],
            "proposed_looks": [
                {
                    "proposed_identity_ref": "id_lvy",
                    "variant_type": "state",
                    "label": "中毒苍白",
                    "from": {"chapter": 2, "segment": 2},
                    "variation_text": "唇色发青，扶剑单膝跪",
                    "chapter": 2,
                    "segment": 2,
                    "evidence": "第2章中了毒镖",
                }
            ],
            "proposed_kind_changes": [
                {
                    "entity_id": "ENT-CHR-001",
                    "from_kind": "character",
                    "to_kind": "group",
                    "chapter": 2,
                    "evidence": "化出分身群像",
                }
            ],
        },
        chapter=2,
        registry=reg,
    )
    assert len(props) == 3
    id_prop = next(p for p in props if p.kind == "new_identity")
    lk_prop = next(p for p in props if p.kind == "new_look")
    kc_prop = next(p for p in props if p.kind == "kind_change")

    asset_store.upsert_proposals(proj, expected_revision=reg.revision, proposals=props)
    reg = asset_store.load_registry(proj)

    # kind_change 必须 422 manual_only
    with pytest.raises(asset_store.AssetValidationError) as exc_kc:
        asset_extract.apply_proposals(
            proj,
            expected_revision=reg.revision,
            proposal_keys=[kc_prop.proposal_key],
            decision="accepted",
        )
    assert exc_kc.value.code == "asset.kind_change.manual_only"

    # auto_low_risk 不自动应用 new_identity，也不自动应用依赖未批准身份的 new_look，也不应用 kind_change
    auto_res = asset_extract.apply_proposals(
        proj,
        expected_revision=reg.revision,
        auto_low_risk=True,
    )
    assert auto_res.revision == reg.revision

    # 只传 new_identity key 时，apply_proposals 整组 accept 并将同组 new_look 一并落地且不留悬空 look
    res = asset_extract.apply_proposals(
        proj,
        expected_revision=reg.revision,
        proposal_keys=[id_prop.proposal_key],
        decision="accepted",
    )
    reg_after = asset_store.load_registry(proj)
    assert reg_after.revision == res.revision
    new_eids = [eid for eid, ident in reg_after.identities.items() if ident.canonical_name == "柳依依"]
    assert len(new_eids) == 1
    new_eid = new_eids[0]
    looks_for_new = [lk for lk in reg_after.looks.values() if lk.entity_id == new_eid]
    assert len(looks_for_new) == 2  # base + state
    assert any(lk.variant_type == "state" and lk.label == "中毒苍白" for lk in looks_for_new)

    p_map = {p.proposal_key: p for p in reg_after.proposals}
    assert p_map[id_prop.proposal_key].status == "accepted"
    assert p_map[lk_prop.proposal_key].status == "accepted"
    assert p_map[lk_prop.proposal_key].resolved_identity_ref == new_eid
    assert p_map[kc_prop.proposal_key].status == "proposed"

    # §3.8：accepted/rejected 的 key 不再生成新提案
    rebuilt = asset_extract.build_proposals(
        {
            "proposed_identities": [
                {
                    "client_ref": "other_ref",
                    "canonical_name": "柳依依",
                    "kind": "character",
                    "cast": "白裙长剑",
                    "chapter": 2,
                    "evidence": "第2章柳依依初次登场",
                }
            ]
        },
        chapter=2,
        registry=reg_after,
    )
    assert rebuilt == []


def test_apply_proposals_auto_low_risk_for_existing_entity_look(tmp_path):
    proj = _make_v2_project(tmp_path)
    reg = asset_store.load_registry(proj)

    props = asset_extract.build_proposals(
        {
            "proposed_looks": [
                {
                    "entity_id": "ENT-CHR-001",
                    "variant_type": "outfit",
                    "label": "黑衣潜行服",
                    "from": {"chapter": 2, "segment": 1},
                    "variation_text": "紧身玄色夜行衣配蒙面巾",
                    "chapter": 2,
                    "segment": 1,
                    "evidence": "第2章叶飞换上夜行衣潜入",
                },
                {
                    "entity_id": "ENT-CHR-001",
                    "variant_type": "state",
                    "label": "缺据待定态",
                    "from": {"chapter": 2, "segment": 2},
                    "variation_text": "",
                    "chapter": 2,
                    "segment": 2,
                    "evidence": "",
                },
            ]
        },
        chapter=2,
        registry=reg,
    )
    asset_store.upsert_proposals(proj, expected_revision=reg.revision, proposals=props)
    reg = asset_store.load_registry(proj)

    res = asset_extract.apply_proposals(proj, expected_revision=reg.revision, auto_low_risk=True)
    reg_after = asset_store.load_registry(proj)
    assert res.revision > reg.revision
    assert any(lk.look_id == "CHR-001-O1" and lk.label == "黑衣潜行服" for lk in reg_after.looks.values())
    assert not any(lk.label == "缺据待定态" for lk in reg_after.looks.values())


def test_rule_extract_only_matches_known_characters(tmp_path):
    """动作行里出现场景名/道具名时，不得把它们补成人物。"""
    script = (
        "## 第 1 章 · 古神塔\n\n"
        "【场景】古神塔 · 日 · 内\n\n"
        "【动作】叶飞目光死死盯住古神塔外，掌心托出三颗凝气丹。\n\n"
        "叶飞：塔内的东西，终于要醒了。\n"
    )
    known = [
        {"kind": "scene", "canonical_name": "古神塔", "names": ["古神塔"]},
        {"kind": "prop", "canonical_name": "凝气丹", "names": ["凝气丹"]},
        {"kind": "character", "canonical_name": "叶飞", "names": ["叶飞"]},
    ]
    result = asset_extract.extract_rule_assets(script, 1, known)
    names = {item["name"] for item in result["characters"]}
    assert names == {"叶飞"}
    assert {item["name"] for item in result["scenes"]} == {"古神塔"}


def test_apply_extracted_assets_rejects_cross_kind_and_merges_scene_family(tmp_path):
    """场景名被模型当人物 → 跳过；古神塔前/内 → 父场景 look；prompt_locks 保留。"""
    proj = str(tmp_path / "asset_family")
    os.makedirs(os.path.join(proj, "assets"), exist_ok=True)
    asset_store.ensure_empty_v2(proj)
    asset_store.mutate_batch(
        proj,
        expected_revision=0,
        ops=[
            {
                "op": "add_identity",
                "entity_id": "ENT-SCN-003",
                "base_code": "SCN-003",
                "kind": "scene",
                "canonical_name": "古神塔",
                "prompt_locks": {"outfit_form": "SCN-003-PROMPT"},
            },
            {
                "op": "add_look",
                "entity_id": "ENT-SCN-003",
                "variant_type": "base",
                "label": "主景",
                "from": {"chapter": 1, "segment": 1},
                "design_text": "日 / 金色强光与辉煌暖金",
            },
            {
                "op": "add_identity",
                "entity_id": "ENT-SCN-002",
                "base_code": "SCN-002",
                "kind": "scene",
                "canonical_name": "星河",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-SCN-002",
                "variant_type": "base",
                "label": "主景",
                "from": {"chapter": 1, "segment": 1},
                "design_text": "璀璨星河",
            },
            {
                "op": "add_identity",
                "entity_id": "ENT-PRP-002",
                "base_code": "PRP-002",
                "kind": "prop",
                "canonical_name": "凝气丹",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-PRP-002",
                "variant_type": "base",
                "label": "默认",
                "from": {"chapter": 1, "segment": 1},
                "design_text": "洁白丹丸",
            },
        ],
    )

    extracted = {
        "characters": [
            {"name": "古神塔", "cast": "误当人物"},
            {"name": "星河", "cast": "误当人物"},
            {"name": "凝气丹", "cast": "误当人物"},
            {"name": "叶飞", "cast": "青衫少年"},
        ],
        "scenes": [
            {"name": "古神塔前", "lighting": "日间", "mood": "璀璨星河与耀眼金色光柱"},
            {"name": "古神塔内", "lighting": "日", "mood": "金碧辉煌，神圣威严"},
        ],
        "props": [],
    }
    res = asset_extract.apply_extracted_assets(proj, 2, extracted, force=False)
    assert {item["name"] for item in res["skipped"]} == {"古神塔", "星河", "凝气丹"}

    reg = asset_store.load_registry(proj)
    scenes = [i for i in reg.identities.values() if i.kind == "scene" and i.canonical_name.startswith("古神塔")]
    assert len(scenes) == 1
    scene = scenes[0]
    assert scene.base_code == "SCN-003"
    assert "古神塔前" in {n.text for n in scene.names}
    assert "古神塔内" in {n.text for n in scene.names}
    assert scene.prompt_locks and scene.prompt_locks.outfit_form == "SCN-003-PROMPT"
    looks = [lk for lk in reg.looks.values() if lk.entity_id == scene.entity_id]
    assert {lk.label for lk in looks} >= {"主景", "古神塔前", "古神塔内"}
    # 误当人物的三条不得生成 CHR
    assert not any(i.canonical_name in {"古神塔", "星河", "凝气丹"} for i in reg.identities.values() if i.kind == "character")


def test_apply_extracted_assets_prefers_scene_over_same_batch_character(tmp_path):
    """空 registry 首提时，模型把同一名字同时报成人物和场景 → 只保留场景。"""
    proj = str(tmp_path / "asset_batch_cross")
    os.makedirs(os.path.join(proj, "assets"), exist_ok=True)
    asset_store.ensure_empty_v2(proj)

    extracted = {
        "characters": [{"name": "古神塔", "cast": "误当人物"}, {"name": "叶飞", "cast": "青衫少年"}],
        "scenes": [{"name": "古神塔", "lighting": "日间", "mood": "金碧辉煌"}],
        "props": [],
    }
    res = asset_extract.apply_extracted_assets(proj, 1, extracted, force=False)

    assert {item["name"] for item in res["skipped"]} == {"古神塔"}
    reg = asset_store.load_registry(proj)
    assert [i.canonical_name for i in reg.identities.values() if i.kind == "scene"] == ["古神塔"]
    assert [i.canonical_name for i in reg.identities.values() if i.kind == "character"] == ["叶飞"]


def test_apply_extracted_assets_uses_scene_family_to_drop_model_character(tmp_path):
    """模型报人物「古神塔」+ 场景「古神塔前」→ 场景族胜出，不裂 CHR。"""
    proj = str(tmp_path / "asset_batch_scene_family")
    os.makedirs(os.path.join(proj, "assets"), exist_ok=True)
    asset_store.ensure_empty_v2(proj)

    extracted = {
        "characters": [
            {"name": "古神塔", "cast": "误当人物", "source": "model"},
            {"name": "叶飞", "cast": "青衫少年", "source": "model"},
        ],
        "scenes": [{"name": "古神塔前", "lighting": "日间", "mood": "金碧辉煌", "source": "model"}],
        "props": [],
    }
    res = asset_extract.apply_extracted_assets(proj, 1, extracted, force=False)

    assert {item["name"] for item in res["skipped"]} == {"古神塔"}
    reg = asset_store.load_registry(proj)
    assert [i.canonical_name for i in reg.identities.values() if i.kind == "scene"] == ["古神塔"]
    assert [i.canonical_name for i in reg.identities.values() if i.kind == "character"] == ["叶飞"]


def _seed_unnamed_character(project: str, name: str, design: str) -> None:
    os.makedirs(os.path.join(project, "assets"), exist_ok=True)
    asset_store.ensure_empty_v2(project)
    asset_store.mutate_batch(
        project,
        expected_revision=0,
        ops=[
            {
                "op": "add_identity",
                "entity_id": "ENT-CHR-001",
                "base_code": "CHR-001",
                "kind": "character",
                "canonical_name": name,
                "names": [{"text": name, "kind": "canonical", "source": "script",
                           "chapter": 1, "confirmed": True}],
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "base",
                "label": "常服",
                "from": {"chapter": 1, "segment": 1},
                "design_text": design,
            },
        ],
    )


def test_apply_extracted_assets_promotes_real_name_from_candidate_alias(tmp_path):
    """第 1 章「黑衣人」→ 第 2 章真名「叶飞」并带旧代称别名：同一 CHR，不新发号。"""
    proj = str(tmp_path / "asset_alias_rename")
    _seed_unnamed_character(proj, "黑衣人", "黑袍蒙面")

    res = asset_extract.apply_extracted_assets(
        proj, 2,
        {"characters": [{"name": "叶飞", "cast": "青衫少年", "aliases": ["黑衣人"]}],
         "scenes": [], "props": []},
        force=False,
    )
    assert res["created"] == []
    reg = asset_store.load_registry(proj)
    chars = [i for i in reg.identities.values() if i.kind == "character"]
    assert len(chars) == 1
    assert chars[0].base_code == "CHR-001"
    assert chars[0].canonical_name == "叶飞"
    assert {(n.text, n.kind) for n in chars[0].names} == {("叶飞", "canonical"), ("黑衣人", "epithet")}


def test_apply_extracted_assets_keeps_revealed_name_when_candidate_is_alias(tmp_path):
    """已揭示真名「叶飞」后，模型又用代称「黑衣人」+ 别名「叶飞」：不把真名改回代称。"""
    proj = str(tmp_path / "asset_alias_reverse")
    _seed_unnamed_character(proj, "叶飞", "青衫少年")

    res = asset_extract.apply_extracted_assets(
        proj, 2,
        {"characters": [{"name": "黑衣人", "cast": "黑袍", "aliases": ["叶飞"]}],
         "scenes": [], "props": []},
        force=False,
    )
    assert res["created"] == []
    reg = asset_store.load_registry(proj)
    chars = [i for i in reg.identities.values() if i.kind == "character"]
    assert len(chars) == 1
    assert chars[0].canonical_name == "叶飞"
    assert {(n.text, n.kind) for n in chars[0].names} == {("叶飞", "canonical"), ("黑衣人", "epithet")}


def test_apply_extracted_assets_cross_chapter_reuses_codes_and_adds_new(tmp_path):
    """第 2 章既有资产沿用原图号，本章新资产才发新号，不重复建卡。"""
    proj = str(tmp_path / "asset_cross_chapter")
    os.makedirs(os.path.join(proj, "assets"), exist_ok=True)
    asset_store.ensure_empty_v2(proj)

    ch1 = {
        "characters": [{"name": "叶飞", "cast": "青衫少年"}],
        "scenes": [{"name": "紫竹林", "lighting": "清晨", "mood": "薄雾"}],
        "props": [{"name": "断剑", "material": "铁"}],
    }
    asset_extract.apply_extracted_assets(proj, 1, ch1, force=False)
    reg1 = asset_store.load_registry(proj)
    codes1 = {i.kind: i.base_code for i in reg1.identities.values()}
    assert codes1 == {"character": "CHR-001", "scene": "SCN-001", "prop": "PRP-001"}

    ch2 = {
        "characters": [{"name": "叶飞", "cast": "青衫少年"}],
        "scenes": [{"name": "紫竹林", "lighting": "黄昏", "mood": "薄雾"}],
        "props": [{"name": "断剑", "material": "铁"}],
    }
    # 本章新增张超 / 凝气丹
    ch2["characters"].append({"name": "张超", "cast": "反派"})
    ch2["props"].append({"name": "凝气丹", "material": "丹药"})
    asset_extract.apply_extracted_assets(proj, 2, ch2, force=False)

    reg2 = asset_store.load_registry(proj)
    by_name = {(i.kind, i.canonical_name): i.base_code for i in reg2.identities.values()}
    assert by_name[("character", "叶飞")] == "CHR-001"
    assert by_name[("scene", "紫竹林")] == "SCN-001"
    assert by_name[("prop", "断剑")] == "PRP-001"
    assert by_name[("character", "张超")] == "CHR-002"
    assert by_name[("prop", "凝气丹")] == "PRP-002"
    assert len([i for i in reg2.identities.values() if i.canonical_name == "叶飞"]) == 1
    assert len([i for i in reg2.identities.values() if i.canonical_name == "紫竹林"]) == 1
    assert len([i for i in reg2.identities.values() if i.canonical_name == "断剑"]) == 1


