# -*- coding: utf-8 -*-
"""tests/test_ref_plan_compile.py — Task 3.3 编译器 / seedance / check_ref_manifest / asset_render 端到端测试。"""

from __future__ import annotations

import io
import os

from PIL import Image

from studio_core import (
    asset_media,
    asset_prompt,
    asset_render,
    asset_store,
    build_seedance,
    cast_lock,
    check_assets_lock,
    check_ref_manifest,
    compilers,
    project_meta,
)


def _png_bytes(width: int = 16, height: int = 9, color=(30, 60, 90)) -> bytes:
    im = Image.new("RGB", (width, height), color)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _approve(proj: str, uid: str, role: str, color=(20, 40, 60), *, frame_key=None):
    res = asset_media.ingest(
        proj, _png_bytes(16, 9, color), uid, role, frame_key=frame_key, provider_policy="anime"  # type: ignore[arg-type]
    )
    return asset_media.review(proj, uid, res["media_id"], "approved")


def _seed_v2_compile_project(tmp_path):
    proj = str(tmp_path / "compile_proj")
    for sub in ("storyboard", "scripts"):
        os.makedirs(os.path.join(proj, sub), exist_ok=True)
    project_meta.update(proj, {"asset_material_mode": "M1", "video_model": "seedance25", "aspect_ratio": "16:9"})
    with open(os.path.join(proj, "03-画风锁.md"), "w", encoding="utf-8") as fh:
        fh.write("STYLE: anime cel shading, crisp ink outline.\n")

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
                "prompt_locks": {
                    "outfit_detail": "Ye Fei: a 17-year-old Chinese young man, sharp jawline, cyan robe.",
                    "voice": "Voice: low and clear; measured pace; composed.",
                    "fact_status": "confirmed",
                },
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "base",
                "label": "常服",
                "from": {"chapter": 1},
                "design_text": "青衣",
            },
            {
                "op": "add_identity",
                "entity_id": "ENT-SCN-001",
                "base_code": "SCN-001",
                "kind": "scene",
                "canonical_name": "紫竹林",
                "prompt_locks": {
                    "outfit_detail": "A misty purple bamboo grove, stone path center, old stone on the left.",
                    "outfit_form": "16:9 场景母版，深景深，清晰，画面绝对无人",
                    "fact_status": "confirmed",
                },
            },
            {
                "op": "add_look",
                "entity_id": "ENT-SCN-001",
                "variant_type": "base",
                "label": "晨雾",
                "from": {"chapter": 1},
                "design_text": "竹林小径",
            },
        ],
    )
    reg = asset_store.load_registry(proj, strict=True)
    chr_base = next(u for u, lk in reg.looks.items() if lk.entity_id == "ENT-CHR-001")
    scn_base = next(u for u, lk in reg.looks.items() if lk.entity_id == "ENT-SCN-001")
    asset_store.mutate_batch(
        proj,
        expected_revision=reg.revision,
        ops=[
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "outfit",
                "label": "战袍",
                "from": {"chapter": 1},
                "parent_uid": chr_base,
                "variation_text": "玄黑战袍",
            }
        ],
    )
    reg2 = asset_store.load_registry(proj, strict=True)
    chr_outfit = next(u for u, lk in reg2.looks.items() if lk.entity_id == "ENT-CHR-001" and lk.variant_type == "outfit")

    _approve(proj, chr_base, "appearance", (10, 10, 10))
    _approve(proj, chr_outfit, "appearance", (25, 25, 25))
    _approve(proj, scn_base, "location", (40, 40, 40))

    sb = {
        "version": 1,
        "chapter": 1,
        "style_en": "anime cel shading",
        "segments": [
            {
                "segment_id": 1,
                "duration_sec": 6,
                "frame_mode": "reference",
                "summary_cn": "叶飞在紫竹林内对峙，第2镜换战袍",
                "summary_en": "Ye Fei confronts inside the bamboo grove.",
                "subjects": [
                    {
                        "slot": 1,
                        "entity_id": "ENT-CHR-001",
                        "look_uid": chr_base,
                        "look_id": "CHR-001",
                        "name": "叶飞",
                    },
                    {
                        "slot": 2,
                        "entity_id": "ENT-SCN-001",
                        "look_uid": scn_base,
                        "look_id": "SCN-001",
                        "name": "紫竹林",
                    },
                ],
                "shots": [
                    {
                        "no": 1,
                        "size": "中景",
                        "move": "固定",
                        "dur_sec": 3.0,
                        "action_cn": "叶飞持剑立于紫竹林。",
                        "action_en": "<Subject 1> stands with sword in <Subject 2>.",
                        "cast_overrides": [],
                        "dialogue": [],
                    },
                    {
                        "no": 2,
                        "size": "特写",
                        "move": "推",
                        "dur_sec": 3.0,
                        "action_cn": "叶飞换上玄黑战袍凝望。",
                        "action_en": "At 00:03.000, the camera cuts to <Subject 1> gripping the hilt.",
                        "cast_overrides": [{"entity_id": "ENT-CHR-001", "look_uid": chr_outfit}],
                        "dialogue": [],
                    },
                ],
                "soundscape_cn": "风声",
                "soundscape_en": "wind",
                "music_cn": "弦乐",
                "music_en": "strings",
            }
        ],
    }
    asset_media.fsio.atomic_json(os.path.join(proj, "storyboard", "ch-001.json"), sb)
    return proj, chr_base, chr_outfit, scn_base, sb


def test_compilers_and_build_seedance_shot_override_and_no_code(tmp_path):
    proj, chr_base, chr_outfit, scn_base, sb = _seed_v2_compile_project(tmp_path)
    plans = compilers.ensure_chapter_ref_plans(proj, sb, write=True)
    plan25 = plans["seedance25"][1]
    assert plan25["schema"] == "ref-plan@2"
    # slot 包含 base(parent) + outfit(hero) + scene(location)
    assert any(s.get("lineage") == "parent" and s.get("look_uid") == chr_base for s in plan25["slots"])
    assert any(s.get("source") == "hero" and s.get("look_uid") == chr_outfit for s in plan25["slots"])

    bundle = compilers.compile_preview_bundle(proj, 1, "seedance25")
    assert bundle["ok"] is True, bundle
    text = bundle["compiled_text"]
    # @ImageN = name · (lineage or role) · basename，绝不含 CHR-001 / SCN-001 / CHR-001-O1
    assert "@Image" in text
    assert "CHR-001" not in text and "SCN-001" not in text
    assert "· appearance ·" in text or "· parent ·" in text

    # 按镜 cast_overrides：Shot 1 用常服槽位，Shot 2 映射到战袍 look 的槽位
    outfit_slot = next(s["slot"] for s in plan25["slots"] if s["look_uid"] == chr_outfit and s.get("lineage") is None)
    base_slot = next(s["slot"] for s in plan25["slots"] if s["look_uid"] == chr_base and s.get("lineage") is None)
    shot1_line = next(ln for ln in text.splitlines() if ln.startswith("Shot 1 "))
    shot2_line = next(ln for ln in text.splitlines() if ln.startswith("Shot 2 "))
    assert f"@Image{base_slot}" in shot1_line
    assert f"@Image{outfit_slot}" in shot2_line

    # ref_images 直接从 plan slots 取，URL 走 /assets/objects/
    segs = compilers.segments_from_storyboard_json(proj, 1)
    assert segs and all(r["image_url"].startswith("/assets/objects/") for r in segs[0]["ref_images"])


def test_frame_route_has_no_reference_and_check_ref_manifest_ar6_messages(tmp_path):
    proj, chr_base, _chr_outfit, _scn_base, _sb = _seed_v2_compile_project(tmp_path)
    _approve(proj, chr_base, "first_frame", (88, 88, 88), frame_key={"chapter": 1, "segment": 1, "kind": "first_frame"})
    sb_frame = {
        "version": 1,
        "chapter": 1,
        "segments": [
            {
                "segment_id": 1,
                "duration_sec": 5,
                "frame_mode": "first_last",
                "summary_cn": "叶飞独自拔剑",
                "summary_en": "Ye Fei draws blade.",
                "subjects": [{"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": chr_base, "name": "叶飞"}],
                "shots": [
                    {
                        "no": 1,
                        "size": "中景",
                        "move": "固定",
                        "dur_sec": 5.0,
                        "action_cn": "叶飞拔剑",
                        "action_en": "<Subject 1> draws his sword.",
                        "cast_overrides": [],
                        "dialogue": [],
                    }
                ],
                "soundscape_en": "wind",
                "music_en": "strings",
            }
        ],
    }
    plan = asset_media.build_ref_plan(proj, 1, 1, "seedance25", storyboard=sb_frame).model_dump(by_alias=True, mode="json")
    assert plan["route"] == "frame"

    h3_sample = """## 段 1 · 5s

[subject_definitions]
<Subject 1> is A, Ye Fei: a young man.

[summary]
ye fei draws blade.

[retention_analysis]
<Subject 1>: fully_preserved

[detailed_description]
Stylized anime CG.
[Shot 1] <Subject 1> draws his sword.

[overall_soundscape]
wind

[non_diegetic_music]
strings
"""
    sd_frame, err = build_seedance.adapt(h3_sample, 1, "seedance25", ref_plan=plan, storyboard_seg=sb_frame)
    assert not err, err
    assert "first_frame" in sd_frame
    assert "reference_image" not in sd_frame and "reference" not in sd_frame.lower()

    # check_ref_manifest AR6: frame_key 字符串 / route 互斥 / 超预算 -> 明确 422 文案
    bad_fk_plan = {
        **plan,
        "slots": [{**plan["slots"][0], "frame_key": "ch1-seg1-first"}],
    }
    issues_fk = check_ref_manifest.check_plan(proj, bad_fk_plan)
    assert any(lv == "FAIL" and "frame_key" in msg and "422" in msg for lv, _r, msg in issues_fk)

    bad_mix_plan = {
        **plan,
        "slots": [{**plan["slots"][0], "role": "appearance", "frame_key": None}],
    }
    issues_mix = check_ref_manifest.check_plan(proj, bad_mix_plan)
    assert any(lv == "FAIL" and r == "asset.feed.route_conflict" and "422" in msg for lv, r, msg in issues_mix)

    bad_budget_plan = {
        **plan,
        "route": "reference",
        "model": "h3",
        "slots": [
            {
                "slot": i,
                "subject": 1,
                "name": f"人{i}",
                "look_uid": chr_base,
                "role": "appearance",
                "media_id": f"MED-{i:06d}",
                "version": 1,
                "sha256": "a" * 64,
                "file": plan["slots"][0]["file"],
                "video_ready": True,
                "source": "hero",
            }
            for i in range(1, 11)
        ],
    }
    issues_bd = check_ref_manifest.check_plan(proj, bad_budget_plan)
    assert any(lv == "FAIL" and r == "asset.feed.lineage_budget" and "422" in msg for lv, r, msg in issues_bd)


def test_asset_render_projection_prompt_locks_and_wiring_codes_no_04(tmp_path):
    proj, _b, _o, _s, _sb = _seed_v2_compile_project(tmp_path)
    # 故意写一个假的 04-素材接线单，验证 wiring_codes 与 check_assets_lock 完全忽略它
    with open(os.path.join(proj, "04-素材接线单.md"), "w", encoding="utf-8") as fh:
        fh.write("| CHR-999 | 假角色 | 角色 | 假 |\n")
    codes = cast_lock.wiring_codes(proj)
    assert codes.get("叶飞") == "CHR-001"
    assert "假角色" not in codes

    # asset_prompt.write_prompt_section 写入 registry prompt_locks，不生成资产 MD 也不生成 regeneration
    res = asset_prompt.write_prompt_section(proj, "scene", "紫竹林", "SCN-001", "紫竹林母图提示词，深景深，画面绝对无人")
    assert res["path"].endswith(".asset_list.json")
    assert not os.path.exists(os.path.join(proj, "assets", "场景提示词.md"))
    prov_doc = asset_media.fsio.read_json(os.path.join(proj, "assets", "asset_provenance.json"), default={}) or {}
    assert "regeneration" not in prov_doc

    proj_md = asset_render.render_prompt_md(proj, "character", write=False)
    assert "## 角色：叶飞" in proj_md
    wiring_md = asset_render.render_wiring_projection(proj, write=False)
    assert "CHR-001-O1" in wiring_md and "资产契约：v2" in wiring_md
    issues, _err = check_assets_lock.check_project(proj)
    assert not any("假角色" in m for _c, _lvl, m in issues)
    assert any(code == "A1" and lvl == "FAIL" and "叶飞" in m for code, lvl, m in issues)
