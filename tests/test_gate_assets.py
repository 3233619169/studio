# -*- coding: utf-8 -*-
"""tests/test_gate_assets.py — Task 3.4 门禁 / 交付 / 规则回归。"""
from __future__ import annotations

import io
import json
from pathlib import Path

from PIL import Image

from studio_core import (
    asset_media,
    asset_render,
    asset_store,
    check_delivery,
    check_delivery_spec,
    gate_engine,
    project_meta,
    rule_registry,
    source_manifest,
)


def _png_bytes(w: int = 16, h: int = 9, color=(255, 255, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def _seed_v2_project(tmp_path: Path, *, mode: str = "M1", with_media: bool = False) -> tuple[Path, str, str]:
    p = tmp_path / "gate_proj"
    for sub in ("scripts", "prompts", "storyboard", "assets", "deliver/ch-001_jianying"):
        (p / sub).mkdir(parents=True, exist_ok=True)

    project_meta.update(str(p), {"asset_material_mode": mode, "video_model": "seedance25", "aspect_ratio": "16:9"})
    (p / "03-画风锁.md").write_text(
        "# 画风锁\n\n影像基底：3D CG\n\n画风卡：K01 3D 国漫半写实（参数组 P01）\n\n"
        "## 资产图画风句\n\n```\n3D CG stylized, 85mm compression, deep focus, bright even exposure, pure white seamless background, no fog.\n```\n\n"
        "## STYLE 块\n\n```\n3D CG stylized, soft frontal key light, 16:9.\n```\n",
        encoding="utf-8",
    )
    (p / "studio_config.json").write_text(
        json.dumps(
            {
                "delivery": {
                    "profile": "jianying_draft",
                    "episode_max_sec": 180,
                    "subtitle_mode": "srt",
                    "require_ai_label": True,
                    "require_title_card": True,
                    "min_resolution": "720p",
                },
                "models": {"video": "h3"},
                "format": {"ratio": "16:9"},
            }
        ),
        encoding="utf-8",
    )
    (p / "scripts" / "ch-001.md").write_text(
        "## 第 1 章 · 测试\n\n【场景】紫竹林 · 日 · 外\n\n【镜 1】中景 ｜ 固定 ｜ 6s\n\n"
        "【动作】叶飞举剑。\n\n叶飞：站住。\n\n【章末钩子】剑尖抵住石门。\n",
        encoding="utf-8",
    )

    asset_store.mutate_batch(
        str(p),
        expected_revision=0,
        ops=[
            {
                "op": "add_identity",
                "entity_id": "ENT-CHR-001",
                "base_code": "CHR-001",
                "kind": "character",
                "canonical_name": "叶飞",
                "cast_ref": "叶飞",
                "prompt_locks": {
                    "face": "24岁男，高马尾",
                    "hair": "黑色高马尾",
                    "body": "180cm 修长体型",
                    "outfit_form": "玄色长衫",
                    "outfit_detail": "Ye Fei, 24-year-old man, high black ponytail, charcoal robe.",
                    "silhouette": "tall robe silhouette",
                    "voice": "low steady baritone",
                    "fact_status": "confirmed",
                },
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "base",
                "label": "常服",
                "from": {"chapter": 1},
                "design_text": "玄色长衫",
            },
            {
                "op": "add_identity",
                "entity_id": "ENT-SCN-001",
                "base_code": "SCN-001",
                "kind": "scene",
                "canonical_name": "紫竹林",
                "prompt_locks": {
                    "face": "紫竹林，东南窄道",
                    "outfit_form": "紫竹林母版 16:9 无人 深景深 明亮均匀曝光",
                    "outfit_detail": "Bamboo grove path on the north ridge.",
                    "fact_status": "confirmed",
                },
            },
            {
                "op": "add_look",
                "entity_id": "ENT-SCN-001",
                "variant_type": "base",
                "label": "日景",
                "from": {"chapter": 1},
                "design_text": "竹林小径",
            },
        ],
    )
    reg = asset_store.load_registry(str(p), strict=True)
    chr_uid = next(u for u, lk in reg.looks.items() if lk.entity_id == "ENT-CHR-001")
    scn_uid = next(u for u, lk in reg.looks.items() if lk.entity_id == "ENT-SCN-001")

    sb = {
        "version": 1,
        "chapter": 1,
        "segments": [
            {
                "segment_id": 1,
                "duration_sec": 6,
                "summary_cn": "紫竹林拔剑",
                "subjects": [
                    {"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": chr_uid, "look_id": "CHR-001", "name": "叶飞"},
                    {"slot": 2, "entity_id": "ENT-SCN-001", "look_uid": scn_uid, "look_id": "SCN-001", "name": "紫竹林"},
                ],
                "shots": [
                    {
                        "no": 1,
                        "size": "中景",
                        "move": "固定",
                        "dur_sec": 6,
                        "action_cn": "叶飞举剑。",
                        "action_en": "Ye Fei raises his sword in the bamboo grove.",
                        "dialogue": [{"speaker": "叶飞", "line": "站住。"}],
                        "cast_overrides": [],
                    }
                ],
            }
        ],
    }
    (p / "storyboard" / "ch-001.json").write_text(json.dumps(sb, ensure_ascii=False, indent=2), encoding="utf-8")

    # 满足 check_delivery / h3 的合规提示词与剪映草稿
    prompt_text = (
        "[subject_definitions]\n<Subject 1>: Ye Fei.\n\n"
        "[Shot 1] Ye Fei raises his sword.\n"
        + ("padding words " * 40)
        + "\n<d>[Chinese] 站住。</d>\n"
    )
    (p / "prompts" / "ch-001.md").write_text(prompt_text, encoding="utf-8")

    if with_media:
        c = asset_media.ingest(str(p), _png_bytes(16, 9), chr_uid, "appearance", provider_policy="anime")
        asset_media.review(str(p), chr_uid, c["media_id"], "approved")
        s = asset_media.ingest(str(p), _png_bytes(16, 9), scn_uid, "location", provider_policy="anime")
        asset_media.review(str(p), scn_uid, s["media_id"], "approved")

    content = {
        "canvas_config": {"ratio": "16:9", "width": 1920, "height": 1080},
        "duration": 6_000_000,
        "tracks": [
            {"type": "video", "segments": [{"target_timerange": {"duration": 6_000_000, "start": 0}}]},
            {"type": "text", "segments": [{}, {}, {}]},
        ],
        "materials": {
            "texts": [
                {"base_content": "EP001 测试"},
                {"base_content": "本片由 AI 生成"},
                {"base_content": "站住。"},
            ]
        },
    }
    (p / "deliver" / "ch-001_jianying" / "draft_content.json").write_text(json.dumps(content), encoding="utf-8")
    (p / "deliver" / "ch-001_jianying" / "ch-001.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,000\n站住。\n", encoding="utf-8"
    )
    source_manifest.write(str(p), 1, "test")
    return p, chr_uid, scn_uid


def test_missing_wiring_md_never_fails_and_no_projection_warn(tmp_path: Path):
    p, _, _ = _seed_v2_project(tmp_path, mode="M1", with_media=False)
    assert not (p / "04-素材接线单.md").exists()

    pre = gate_engine.preflight(str(p), 1)
    assert not [d for d in pre if d["level"] == "FAIL"], pre
    assert not [d for d in pre if d["code"] == "asset.projection.drift"], pre

    issues, _ = check_delivery.check_project(str(p), [1])
    assert not [m for lv, m in issues if lv == "FAIL"], issues
    assert not [m for lv, m in issues if "只读接线单投影" in m], issues


def test_missing_media_m1_warn_m2_fail(tmp_path: Path):
    p, chr_uid, scn_uid = _seed_v2_project(tmp_path, mode="M1", with_media=False)

    # M1 缺图 -> preflight & delivery 均仅 WARN，不 FAIL
    pre_m1 = gate_engine.preflight(str(p), 1)
    m1_ar7 = [d for d in pre_m1 if d["code"] == "asset.media.ready"]
    assert m1_ar7 and all(d["level"] == "WARN" for d in m1_ar7), m1_ar7
    assert not [d for d in pre_m1 if d["level"] == "FAIL"], pre_m1

    deliv_m1 = gate_engine.delivery_diagnostics(str(p), 1)
    deliv_m1_ar7 = [d for d in deliv_m1 if d["code"] == "asset.media.ready"]
    assert deliv_m1_ar7 and all(d["level"] == "WARN" for d in deliv_m1_ar7), deliv_m1_ar7
    assert not [d for d in deliv_m1 if d["level"] == "FAIL"], deliv_m1

    # 切到 M2 缺图 -> preflight & delivery 均 FAIL 并映射到 blocker contract.wiring_unregistered
    project_meta.update(str(p), {"asset_material_mode": "M2"})
    pre_m2 = gate_engine.preflight(str(p), 1)
    m2_fails = [d for d in pre_m2 if d["level"] == "FAIL" and d["code"] == "asset.media.ready"]
    assert m2_fails, pre_m2
    assert all(d.get("rule_id") == "contract.wiring_unregistered" for d in m2_fails), m2_fails

    deliv_m2 = gate_engine.delivery_diagnostics(str(p), 1)
    deliv_m2_fails = [d for d in deliv_m2 if d["level"] == "FAIL" and d["code"] == "asset.media.ready"]
    assert deliv_m2_fails, deliv_m2
    assert all(d.get("rule_id") == "contract.wiring_unregistered" for d in deliv_m2_fails), deliv_m2_fails

    # 补齐并审过媒体 -> AR7 FAIL 清零
    c = asset_media.ingest(str(p), _png_bytes(16, 9), chr_uid, "appearance", provider_policy="anime")
    asset_media.review(str(p), chr_uid, c["media_id"], "approved")
    s = asset_media.ingest(str(p), _png_bytes(16, 9), scn_uid, "location", provider_policy="anime")
    asset_media.review(str(p), scn_uid, s["media_id"], "approved")
    source_manifest.write(str(p), 1, "test")

    assert not [d for d in gate_engine.preflight(str(p), 1) if d["level"] == "FAIL"]
    assert not [d for d in gate_engine.delivery_diagnostics(str(p), 1) if d["level"] == "FAIL"]


def test_ar3_ar7_ar9_block_both_preflight_and_delivery(tmp_path: Path):
    p, chr_uid, _ = _seed_v2_project(tmp_path, mode="M1", with_media=True)
    reg = asset_store.load_registry(str(p), strict=True)

    # AR9: 新增非 base look 但 parent (or child) 缺 parent_approved：退回新建角色未审过 parent -> AR9 FAIL
    asset_store.mutate_batch(
        str(p),
        expected_revision=reg.revision,
        ops=[
            {
                "op": "add_identity",
                "entity_id": "ENT-CHR-002",
                "base_code": "CHR-002",
                "kind": "character",
                "canonical_name": "沈昭",
                "cast_ref": "沈昭",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-002",
                "variant_type": "base",
                "label": "常服",
                "from": {"chapter": 1},
                "design_text": "白衣",
            },
        ],
    )
    reg2 = asset_store.load_registry(str(p), strict=True)
    c2_base = next(u for u, lk in reg2.looks.items() if lk.entity_id == "ENT-CHR-002")
    res = asset_store.mutate_batch(
        str(p),
        expected_revision=reg2.revision,
        ops=[
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-002",
                "variant_type": "outfit",
                "label": "战损",
                "from": {"chapter": 1},
                "parent_uid": c2_base,
                "variation_text": "torn sleeve",
            }
        ],
    )
    c2_outfit = next(x["look_uid"] for x in res.created if x.get("look_uid"))

    # AR3 (unknown entity in cast_overrides) + AR9 (use c2_outfit without parent approved)
    sb_path = p / "storyboard" / "ch-001.json"
    sb = json.loads(sb_path.read_text(encoding="utf-8"))
    sb["segments"][0]["subjects"].append(
        {"slot": 3, "entity_id": "ENT-CHR-002", "look_uid": c2_outfit, "look_id": "CHR-002-O1", "name": "沈昭"}
    )
    sb["segments"][0]["shots"][0]["cast_overrides"] = [
        {"entity_id": "ENT-CHR-999", "look_uid": chr_uid}
    ]
    sb_path.write_text(json.dumps(sb, ensure_ascii=False, indent=2), encoding="utf-8")
    source_manifest.write(str(p), 1, "test")

    pre = gate_engine.preflight(str(p), 1)
    assert any(d["level"] == "FAIL" and d["code"] == "asset.casting.resolved" for d in pre), pre
    assert any(d["level"] == "FAIL" and d["code"] == "asset.lineage.verified" for d in pre), pre

    deliv = gate_engine.delivery_diagnostics(str(p), 1)
    assert any(d["level"] == "FAIL" and d["code"] == "asset.casting.resolved" for d in deliv), deliv
    assert any(d["level"] == "FAIL" and d["code"] == "asset.lineage.verified" for d in deliv), deliv
    for d in deliv:
        if d["level"] == "FAIL" and d["code"].startswith("asset."):
            assert d.get("rule_id") == "contract.wiring_unregistered"

    # for_export=True 时即使 M1 缺媒体也触发 AR7 FAIL
    issues_exp, _ = check_delivery.check_project(str(p), [1], for_export=True)
    assert any(lv == "FAIL" and "video_ready" in m for lv, m in issues_exp), issues_exp


def test_projection_files_never_drive_gate_results(tmp_path: Path):
    p, _, _ = _seed_v2_project(tmp_path, mode="M1", with_media=True)
    # 磁盘上的 04 / 提示词 MD 写成过期内容；门禁不得再读它们做判定
    (p / "04-素材接线单.md").write_text("# 过期接线单\n| CHR-999 | 假人 | | |\n", encoding="utf-8")
    (p / "assets" / "人物提示词.md").write_text("# 过期提示词\n", encoding="utf-8")
    before_reg = (p / "assets" / ".asset_list.json").read_text(encoding="utf-8")

    assert not hasattr(asset_render, "check_projection")
    assert not hasattr(gate_engine, "check_projection")
    pre = gate_engine.preflight(str(p), 1)
    assert not [d for d in pre if d["level"] == "FAIL"], pre
    assert not [d for d in pre if d["code"] == "asset.projection.drift"], pre
    issues, _ = check_delivery.check_project(str(p), [1])
    assert not [m for lv, m in issues if lv == "FAIL"], issues
    assert not [m for lv, m in issues if "投影不一致" in m], issues
    # 门禁只读，不改写注册表
    assert (p / "assets" / ".asset_list.json").read_text(encoding="utf-8") == before_reg


def test_delivery_spec_reads_studio_config_and_rule_blockers_fixed(tmp_path: Path):
    p, _, _ = _seed_v2_project(tmp_path, mode="M1", with_media=True)
    # 确认 studio_config.delivery 仍然生效（episode_max_sec=5 -> 6s 必 FAIL）
    cfg_path = p / "studio_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["delivery"]["episode_max_sec"] = 5
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

    spec_issues, details = check_delivery_spec.check(str(p), 1)
    assert details["expected"]["ratio"] == "16:9"
    assert any(lv == "FAIL" and "总时长" in m for lv, m in spec_issues), spec_issues

    # manifest 使用 .asset_list.json 与 drama_meta.json（不需要 04 存在）
    assert not (p / "04-素材接线单.md").exists()
    manifest = check_delivery_spec.build_manifest(str(p), 1)
    roles = {a["role"] for a in manifest["artifacts"]}
    assert {"registry", "project_meta", "draft", "prompt", "subtitle"} <= roles
    assert len(rule_registry.blockers()) == 7
