# -*- coding: utf-8 -*-
"""Task 2.1 — 分镜 casting / PATCH / fallback / compiler 测试。"""

from __future__ import annotations

import json
import os
import shutil

import pytest
from fastapi import HTTPException

from server.routers.storyboard import (
    UpdateSegmentCardRequest,
    UpdateSegmentCardShot,
    build_fallback_storyboard_json,
    update_segment_card,
)
from studio_core import asset_store, shot_contract
from studio_core.contracts import ShotCastOverride, SubjectSlotModel
from studio_core.storyboard_compiler import (
    compile_seedance_segment,
    load_storyboard,
    parse_storyboard_card,
    resolve_speaker_codes,
    save_storyboard,
)


def _seed_v2_project(tmp_path) -> tuple[str, dict[str, str]]:
    proj = str(tmp_path / "casting_proj")
    os.makedirs(os.path.join(proj, "scripts"), exist_ok=True)
    os.makedirs(os.path.join(proj, "assets"), exist_ok=True)
    with open(os.path.join(proj, "scripts", "ch-001.md"), "w", encoding="utf-8") as f:
        f.write(
            "## 第 1 章 · 雨夜交锋\n"
            "【场景】青云茶馆\n"
            "【镜 1】中景 固定 4s\n"
            "【动作】叶飞端坐饮茶。\n"
            "叶飞：来者何人？\n"
            "【镜 2】特写 慢推 4s\n"
            "【动作】叶飞袖口微动。\n"
            "叶飞：接招！\n"
            "【镜 3】全景 固定 4s\n"
            "【动作】茶馆烛火摇曳。\n"
        )
    with open(os.path.join(proj, "studio_config.json"), "w", encoding="utf-8") as f:
        json.dump(
            {
                "api_base": "https://mock.invalid/v1",
                "api_key": "mock-key",
                "models": {"text": "mock-text", "video": "seedance25"},
            },
            f,
            ensure_ascii=False,
        )
    asset_store.ensure_empty_v2(proj)
    reg = asset_store.mutate_batch(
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
                "label": "青衫常服",
                "from": {"chapter": 1, "segment": 1},
                "design_text": "青色长衫",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "state",
                "label": "战损染血",
                "from": {"chapter": 1, "segment": 1},
                "variation_text": "袖口撕裂带血",
            },
            {
                "op": "add_identity",
                "entity_id": "ENT-CHR-002",
                "base_code": "CHR-002",
                "kind": "character",
                "canonical_name": "张超",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-002",
                "variant_type": "base",
                "label": "黑衣",
                "from": {"chapter": 1, "segment": 1},
                "design_text": "黑色劲装",
            },
            {
                "op": "add_identity",
                "entity_id": "ENT-SCN-001",
                "base_code": "SCN-001",
                "kind": "scene",
                "canonical_name": "青云茶馆",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-SCN-001",
                "variant_type": "base",
                "label": "夜雨内景",
                "from": {"chapter": 1, "segment": 1},
                "design_text": "木质茶楼大厅",
            },
            {
                "op": "add_identity",
                "entity_id": "ENT-CHR-003",
                "base_code": "CHR-003",
                "kind": "character",
                "canonical_name": "叶无名",
                "no_portrait": True,
            },
        ],
    )
    reg = asset_store.load_registry(proj)
    uids = {
        "chr1_base": next(lk.uid for lk in reg.looks.values() if lk.entity_id == "ENT-CHR-001" and lk.look_id == "CHR-001"),
        "chr1_s1": next(lk.uid for lk in reg.looks.values() if lk.entity_id == "ENT-CHR-001" and lk.look_id == "CHR-001-S1"),
        "chr2_base": next(lk.uid for lk in reg.looks.values() if lk.entity_id == "ENT-CHR-002" and lk.look_id == "CHR-002"),
        "scn1_base": next(lk.uid for lk in reg.looks.values() if lk.entity_id == "ENT-SCN-001" and lk.look_id == "SCN-001"),
    }
    return proj, uids


def _seed_storyboard(proj: str, uids: dict[str, str]) -> None:
    data = {
        "version": 1,
        "chapter": 1,
        "style_en": "Stylized cinematic CG",
        "segments": [
            {
                "segment_id": 1,
                "duration_sec": 12,
                "frame_mode": "reference",
                "summary_cn": "叶飞在茶馆饮茶迎敌",
                "summary_en": "",
                "subjects": [
                    {
                        "slot": 1,
                        "entity_id": "ENT-CHR-001",
                        "look_uid": uids["chr1_base"],
                        "look_id": "CHR-001",
                        "name": "叶飞",
                    },
                    {
                        "slot": 2,
                        "entity_id": "ENT-SCN-001",
                        "look_uid": uids["scn1_base"],
                        "look_id": "SCN-001",
                        "name": "青云茶馆",
                    },
                ],
                "shots": [
                    {
                        "no": 1,
                        "size": "中景",
                        "move": "固定机位",
                        "dur_sec": 4.0,
                        "action_cn": "叶飞端坐饮茶。",
                        "action_en": "",
                        "dialogue": [{"speaker": "叶飞", "speaker_code": "CHR-001", "mode": "on_screen", "line": "来者何人？"}],
                        "cast_overrides": [],
                    },
                    {
                        "no": 2,
                        "size": "特写",
                        "move": "缓推",
                        "dur_sec": 4.0,
                        "action_cn": "叶飞亮出短剑。",
                        "action_en": "",
                        "dialogue": [],
                        "cast_overrides": [],
                    },
                    {
                        "no": 3,
                        "size": "全景",
                        "move": "固定机位",
                        "dur_sec": 4.0,
                        "action_cn": "茶馆烛火摇曳。",
                        "action_en": "",
                        "dialogue": [],
                        "cast_overrides": [],
                    },
                ],
                "soundscape_cn": "雨声茶杯轻碰",
                "soundscape_en": "",
                "music_cn": "低沉弦乐",
                "music_en": "",
                "compile_issues": [],
                "prompt_override": None,
                "seedance_override": None,
            }
        ],
    }
    save_storyboard(proj, 1, data, stage="authoring")


@pytest.mark.anyio
async def test_update_segment_card_preserves_look_uid_and_accepts_legacy_s_and_cast_overrides(tmp_path):
    proj, uids = _seed_v2_project(tmp_path)
    _seed_storyboard(proj, uids)

    # 1. 保存后 look_uid 字节不变，且不输出 code
    req = UpdateSegmentCardRequest(
        chapter=1,
        segment_id=1,
        subjects=[
            SubjectSlotModel(
                slot=1,
                entity_id="ENT-CHR-001",
                look_uid=uids["chr1_s1"],
                look_id="CHR-001-S1",
                name="叶飞",
            ),
            SubjectSlotModel(
                slot=2,
                entity_id="ENT-SCN-001",
                look_uid=uids["scn1_base"],
                look_id="SCN-001",
                name="青云茶馆",
            ),
        ],
        shots=[
            UpdateSegmentCardShot(no=1, dur_sec=4.0),
            UpdateSegmentCardShot(
                no=2,
                dur_sec=4.0,
                cast_overrides=[
                    ShotCastOverride(
                        entity_id="ENT-CHR-001",
                        look_uid=uids["chr1_base"],
                        look_id="CHR-001",
                        evidence="开打前常服对比",
                    )
                ],
            ),
            UpdateSegmentCardShot(no=3, dur_sec=4.0),
        ],
        frame_mode="reference",
        project=proj,
    )
    res = await update_segment_card(req)
    assert res["ok"] is True

    saved = load_storyboard(proj, 1)
    seg = saved["segments"][0]
    assert seg["subjects"][0]["look_uid"] == uids["chr1_s1"]
    assert seg["subjects"][0]["look_id"] == "CHR-001-S1"
    assert "code" not in seg["subjects"][0]
    assert seg["shots"][1]["cast_overrides"][0]["look_uid"] == uids["chr1_base"]

    # 2. 旧 -S 无 look_uid 在 strict_new=False 下不 422
    legacy_s_req = UpdateSegmentCardRequest(
        chapter=1,
        segment_id=1,
        strict_new=False,
        subjects=[
            SubjectSlotModel(
                slot=1,
                entity_id="ENT-CHR-001",

                look_id="CHR-001-S1",
                name="叶飞",
            ),
        ],
        project=proj,
    )
    res_legacy = await update_segment_card(legacy_s_req)
    assert res_legacy["ok"] is True


@pytest.mark.anyio
async def test_update_segment_card_strict_casting_rejections(tmp_path):
    proj, uids = _seed_v2_project(tmp_path)
    _seed_storyboard(proj, uids)

    # strict_new=True 缺 look_uid（非 no_portrait/text_only）-> 422
    with pytest.raises(HTTPException) as exc_missing:
        await update_segment_card(
            UpdateSegmentCardRequest(
                chapter=1,
                segment_id=1,
                subjects=[SubjectSlotModel(slot=1, entity_id="ENT-CHR-001", look_id="CHR-001", name="叶飞")],
                project=proj,
            )
        )
    assert exc_missing.value.status_code == 422

    # no_portrait 身份允许缺 look_uid
    res_np = await update_segment_card(
        UpdateSegmentCardRequest(
            chapter=1,
            segment_id=1,
            subjects=[SubjectSlotModel(slot=1, entity_id="ENT-CHR-003", look_id="CHR-003", name="叶无名")],
            shots=[UpdateSegmentCardShot(no=1, dur_sec=4.0, dialogue=[]), UpdateSegmentCardShot(no=2, dur_sec=4.0), UpdateSegmentCardShot(no=3, dur_sec=4.0)],
            project=proj,
        )
    )
    assert res_np["ok"] is True

    # 跨 entity look_uid -> 422
    with pytest.raises(HTTPException) as exc_cross:
        await update_segment_card(
            UpdateSegmentCardRequest(
                chapter=1,
                segment_id=1,
                subjects=[
                    SubjectSlotModel(
                        slot=1,
                        entity_id="ENT-CHR-001",
                        look_uid=uids["chr2_base"],
                        look_id="CHR-002",
                        name="叶飞",
                    )
                ],
                project=proj,
            )
        )
    assert exc_cross.value.status_code == 422

    # 段内同一 entity 放两个 look（无 override）-> 422
    with pytest.raises(HTTPException) as exc_dup:
        await update_segment_card(
            UpdateSegmentCardRequest(
                chapter=1,
                segment_id=1,
                subjects=[
                    SubjectSlotModel(slot=1, entity_id="ENT-CHR-001", look_uid=uids["chr1_base"], look_id="CHR-001", name="叶飞"),
                    SubjectSlotModel(slot=2, entity_id="ENT-CHR-001", look_uid=uids["chr1_s1"], look_id="CHR-001-S1", name="叶飞战损"),
                ],
                project=proj,
            )
        )
    assert exc_dup.value.status_code == 422
    assert exc_dup.value.detail["code"] == "asset.casting.segment_change"

    # shot override 引用未知/未出场 entity -> 422
    with pytest.raises(HTTPException) as exc_ov:
        await update_segment_card(
            UpdateSegmentCardRequest(
                chapter=1,
                segment_id=1,
                subjects=[
                    SubjectSlotModel(slot=1, entity_id="ENT-CHR-001", look_uid=uids["chr1_base"], look_id="CHR-001", name="叶飞"),
                ],
                shots=[
                    UpdateSegmentCardShot(
                        no=1,
                        dur_sec=4.0,
                        cast_overrides=[ShotCastOverride(entity_id="ENT-CHR-999", look_uid=uids["chr2_base"])],
                    ),
                    UpdateSegmentCardShot(no=2, dur_sec=4.0),
                    UpdateSegmentCardShot(no=3, dur_sec=4.0),
                ],
                project=proj,
            )
        )
    assert exc_ov.value.status_code == 422


@pytest.mark.anyio
async def test_update_segment_card_merged_source_warns_and_rewrites_target(tmp_path):
    proj, uids = _seed_v2_project(tmp_path)
    _seed_storyboard(proj, uids)

    # 先 merge ENT-CHR-002 -> ENT-CHR-001
    reg = asset_store.load_registry(proj)
    asset_store.apply_merge_plan(
        proj,
        expected_revision=reg.revision,
        source_entity_id="ENT-CHR-002",
        target_entity_id="ENT-CHR-001",
        cast_choice="target",
    )
    reg2 = asset_store.load_registry(proj)
    rekeyed_chr2_uid = uids["chr2_base"]
    rekeyed_look = reg2.looks[rekeyed_chr2_uid]
    assert rekeyed_look.entity_id == "ENT-CHR-001"

    res = await update_segment_card(
        UpdateSegmentCardRequest(
            chapter=1,
            segment_id=1,
            subjects=[
                SubjectSlotModel(
                    slot=1,
                    entity_id="ENT-CHR-002",
                    look_uid=rekeyed_chr2_uid,
                    look_id="CHR-002",
                    name="叶飞",
                ),
            ],
            project=proj,
        )
    )
    assert res["ok"] is True
    assert any("已合并身份" in msg or "WARN" in msg for msg in res["issues"])

    saved = load_storyboard(proj, 1)
    subj = saved["segments"][0]["subjects"][0]
    assert subj["entity_id"] == "ENT-CHR-001"
    assert subj["look_uid"] == rekeyed_chr2_uid
    assert subj["look_id"] == rekeyed_look.look_id


def test_fallback_parse_speaker_and_shot_contract_v2(tmp_path):
    proj, uids = _seed_v2_project(tmp_path)
    script_text = open(os.path.join(proj, "scripts", "ch-001.md"), encoding="utf-8").read()
    fb = build_fallback_storyboard_json(
        script_text,
        1,
        [
            {"code": "CHR-001", "name": "叶飞", "kind": "character", "entity_id": "ENT-CHR-001", "look_uid": uids["chr1_base"], "look_id": "CHR-001"},
            {"code": "SCN-001", "name": "青云茶馆", "kind": "scene", "entity_id": "ENT-SCN-001", "look_uid": uids["scn1_base"], "look_id": "SCN-001"},
        ],
        project_dir=proj,
    )
    seg = fb["segments"][0]
    assert seg["frame_mode"] == "reference"
    assert seg["subjects"][0]["entity_id"] == "ENT-CHR-001"
    assert seg["subjects"][0]["look_uid"] == uids["chr1_base"]
    assert seg["subjects"][0]["look_id"] == "CHR-001"
    assert "code" not in seg["subjects"][0]
    assert seg["shots"][0]["cast_overrides"] == []

    card = (
        "[EN] style: Stylized CG.\n\n"
        "## 段 1 · 12s\n\n"
        "【主体】 Image 1 = CHR-001-S1（叶飞）；Image 2 = SCN-001（青云茶馆）\n"
        "【概括】 叶飞带伤迎敌。\n"
        "【镜 1】 中景｜固定机位｜4s\n"
        "画面：叶飞袖口撕裂站立，张超冷笑。\n"
        "台词 叶飞：来者何人？\n"
        "台词 张超：取你性命！\n"
        "【镜 2】 特写｜缓推｜4s\n"
        "画面：叶飞握剑。\n"
        "【镜 3】 全景｜固定机位｜4s\n"
        "画面：青云茶馆雨声淅沥。\n"
        "【声音】 雨声\n"
        "【配乐】 弦乐\n\n"
        "[EN] summary: Tension in the teahouse.\n"
        "[EN] shot 1: A medium shot of <Subject 1> facing Zhang Chao.\n"
        "[EN] shot 2: Close-up of <Subject 1>.\n"
        "[EN] shot 3: Wide shot of <Subject 2>.\n"
        "[EN] soundscape: rain\n"
        "[EN] music: tense strings\n"
    )
    parsed, issues = parse_storyboard_card(card, 1, {"CHR-001-S1": "叶飞", "SCN-001": "青云茶馆"}, project_dir=proj)
    assert not any(i.startswith("ERROR:") for i in issues), issues
    p_seg = parsed["segments"][0]
    assert p_seg["frame_mode"] == "reference"
    assert p_seg["subjects"][0]["look_uid"] == uids["chr1_s1"]
    assert p_seg["subjects"][0]["look_id"] == "CHR-001-S1"
    assert "code" not in p_seg["subjects"][0]
    assert p_seg["shots"][0]["cast_overrides"] == []

    resolve_speaker_codes(parsed, proj)
    # 叶飞不重复补槽（仍复用 CHR-001-S1）；张超按 v2 binding 自动补第 3 槽
    assert [s["look_id"] for s in p_seg["subjects"]] == ["CHR-001-S1", "SCN-001", "CHR-002"]
    assert all("code" not in s for s in p_seg["subjects"])
    assert p_seg["subjects"][2]["look_uid"] == uids["chr2_base"]
    assert p_seg["shots"][0]["dialogue"][0]["speaker_code"] == "CHR-001-S1"
    assert p_seg["shots"][0]["dialogue"][1]["speaker_code"] == "CHR-002"

    # Seedance 编译识别 look_id 且 render_card_lines 不输出 "?"
    prompt_txt, _ = compile_seedance_segment(
        p_seg,
        {"CHR-001-S1": {"name": "叶飞", "kind": "character"}, "SCN-001": {"name": "青云茶馆", "kind": "scene"}, "CHR-002": {"name": "张超", "kind": "character"}},
        project_dir=proj,
    )
    assert "叶飞（@图片1）" in prompt_txt
    card_lines = shot_contract.render_card_lines(
        {"cast": [{"look_id": "CHR-001-S1", "variant": "state", "occurrences": 1}]},
        {"CHR-001-S1": 1},
        {"CHR-001-S1": "Ye Fei"},
    )
    assert any("Ye Fei" in ln for ln in card_lines)
    assert not any("?" in ln for ln in card_lines)
