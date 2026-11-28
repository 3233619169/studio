# -*- coding: utf-8 -*-
"""tests/test_delivery_spec_manifest.py — D11 草稿规格 / D12 交付清单。"""
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from studio_core import check_delivery_spec as spec  # noqa: E402
from studio_core import media_provenance  # noqa: E402


def _project(tmp_path, ratio="16:9", draft=True):
    root = tmp_path / "drama"
    for sub in ("scripts", "prompts", "assets", "deliver/ch-001_jianying"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    (root / "drama_meta.json").write_text(json.dumps({"aspect_ratio": ratio}), encoding="utf-8")
    (root / "studio_config.json").write_text(json.dumps({
        "delivery": {"profile": "jianying_draft", "episode_max_sec": 180,
                     "subtitle_mode": "srt", "require_ai_label": True,
                     "require_title_card": True, "min_resolution": "720p"},
        "gates": {"export": "warn", "export_reason": "测试"},
    }), encoding="utf-8")
    (root / "scripts" / "ch-001.md").write_text(
        "## 第 1 章 · 测试\n\n【场景】竹坡 · 清晨\n\n【镜 1】大全景 ｜ 固定 ｜ 60s\n"
        "【动作】雾压着地面。\n叶飞：你好。\n", encoding="utf-8")
    (root / "prompts" / "ch-001.md").write_text("占位分镜\n", encoding="utf-8")
    (root / "04-素材接线单.md").write_text("素材形态：M1\n", encoding="utf-8")
    (root / "assets" / "ref_manifest.json").write_text(
        json.dumps({"schema": "ref-manifest@1", "assets": {}}), encoding="utf-8")
    if draft:
        frame = (1920, 1080) if ratio == "16:9" else (1080, 1920)
        content = {
            "canvas_config": {"ratio": ratio, "width": frame[0], "height": frame[1]},
            "duration": 60_000_000,
            "tracks": [
                {"type": "video", "segments": [
                    {"target_timerange": {"duration": 60_000_000, "start": 0}}]},
                {"type": "text", "segments": [{}, {}, {}]},
            ],
            "materials": {"texts": [
                {"base_content": "EP001 测试"},
                {"base_content": "本片由 AI 生成"},
                {"base_content": "叶飞：你好。"},
            ]},
        }
        (root / "deliver" / "ch-001_jianying" / "draft_content.json").write_text(
            json.dumps(content), encoding="utf-8")
        (root / "deliver" / "ch-001_jianying" / "ch-001.srt").write_text(
            "1\n00:00:00,000 --> 00:00:01,000\n叶飞：你好。\n", encoding="utf-8")
    return str(root)


def test_valid_draft_passes(tmp_path):
    p = _project(tmp_path)
    issues, details = spec.check(p, 1)
    assert details["status"] == "checked"
    assert [lv for lv, _ in issues] == []


def test_missing_draft_is_warn_not_fake_pass(tmp_path):
    p = _project(tmp_path, draft=False)
    issues, details = spec.check(p, 1)
    assert details["status"] == "missing"
    assert issues[0][0] == "WARN"
    assert "未执行" in issues[0][1]


def test_wrong_frame_duration_label_and_srt_fail(tmp_path):
    p = _project(tmp_path, ratio="16:9")
    path = os.path.join(p, "deliver", "ch-001_jianying", "draft_content.json")
    content = json.load(open(path, encoding="utf-8"))
    content["canvas_config"] = {"ratio": "9:16", "width": 1080, "height": 1920}
    content["duration"] = 200_000_000
    content["tracks"][0]["segments"][0]["target_timerange"]["duration"] = 200_000_000
    content["materials"]["texts"] = [{"base_content": "叶飞：你好。"}]
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(content, fh)
    os.remove(os.path.join(p, "deliver", "ch-001_jianying", "ch-001.srt"))

    issues, _ = spec.check(p, 1)
    messages = [msg for _, msg in issues]
    assert any("画布比例" in m for m in messages)
    assert any("画布分辨率" in m for m in messages)
    assert any("总时长" in m for m in messages)
    assert any("SRT 字幕缺失" in m for m in messages)
    assert any("AI 生成" in m for m in messages)
    assert any("片头" in m for m in messages)


def test_build_manifest_records_hashes_and_gates(tmp_path):
    p = _project(tmp_path)
    manifest = spec.build_manifest(p, 1)
    path = os.path.join(p, "deliver", "ch-001_jianying", "manifest.json")
    assert os.path.isfile(path)
    saved = json.load(open(path, encoding="utf-8"))
    assert saved["schema_version"] == 1
    assert saved["project"] == "drama"
    assert saved["chapter"] == 1
    assert saved["source_hash"].startswith("sha256:")
    roles = {a["role"] for a in saved["artifacts"]}
    assert {"draft", "prompt", "subtitle"} <= roles
    assert "wiring" not in roles
    draft_row = next(a for a in saved["artifacts"] if a["role"] == "draft")
    assert draft_row["sha256"] == media_provenance.sha256_file(
        os.path.join(p, "deliver", "ch-001_jianying", "draft_content.json"))
    assert isinstance(saved["gates"], list)
    assert manifest["rule_catalog_version"] >= 1
