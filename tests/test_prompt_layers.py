# -*- coding: utf-8 -*-
"""tests/test_prompt_layers.py — D6 三层合成：创作覆盖 + 硬契约 + 项目批注。"""
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from server.core.prompt_registry import prompt_registry  # noqa: E402


def _project(tmp_path):
    root = tmp_path / "drama"
    (root / ".studio").mkdir(parents=True)
    (root / ".studio" / "prompts_override.json").write_text(json.dumps({
        "script_draft": {"system_prompt": "你的创作文案", "user_template": "写第{{ep}}集"},
    }, ensure_ascii=False), encoding="utf-8")
    (root / ".studio" / "prompt_annotations.json").write_text(json.dumps({
        "script_draft": "项目批注：本剧节奏偏快。",
    }, ensure_ascii=False), encoding="utf-8")
    return str(root)


def test_override_keeps_contract_and_annotation(tmp_path):
    p = _project(tmp_path)
    ex = prompt_registry.render_prompt_ex(
        "script_draft", {"ep": 1}, project_dir=p,
        target="script_draft", signals=[],
    )
    assert ex["system"].startswith("你的创作文案")
    assert "【硬契约层 · 不可覆盖】" in ex["system"]
    assert "【项目批注层】" in ex["system"]
    assert "项目批注：本剧节奏偏快。" in ex["system"]
    assert ex["user"] == "写第1集"
    layers = [b["layer"] for b in ex["blocks"]]
    assert layers[0] == "creative"
    assert "contract" in layers
    assert "annotation" in layers
    creative = ex["blocks"][0]
    assert creative["source"] == "project"
    assert any(b["id"] == "script.format" for b in ex["blocks"] if b["layer"] == "contract")


def test_old_render_prompt_signature_stays_legacy(tmp_path):
    p = _project(tmp_path)
    system_prompt, user_prompt = prompt_registry.render_prompt(
        "script_draft", {"ep": 2}, project_dir=p)
    assert system_prompt == "你的创作文案"
    assert "【硬契约层 · 不可覆盖】" not in system_prompt
    assert user_prompt == "写第2集"


def test_rules_mode_off_rolls_back_to_creative_only(tmp_path, monkeypatch):
    p = _project(tmp_path)
    monkeypatch.setenv("STUDIO_RULES_MODE", "off")
    ex = prompt_registry.render_prompt_ex(
        "script_draft", {"ep": 1}, project_dir=p,
        target="script_draft", signals=[],
    )
    assert ex["system"].startswith("你的创作文案")
    assert "【硬契约层 · 不可覆盖】" not in ex["system"]
    assert [b["layer"] for b in ex["blocks"] if b["layer"] != "annotation"] == ["creative"]


def test_asset_prompt_target_has_its_own_contract(tmp_path):
    ex = prompt_registry.render_prompt_ex(
        "asset_image_prompt", {"asset_code": "CHR-001", "asset_name": "叶飞",
                               "asset_kind": "character", "asset_desc": "少年",
                               "asset_spec": ""},
        target="asset_prompt", signals=[])
    assert "【硬契约层 · 不可覆盖】" in ex["system"]
    assert any(b["id"] == "asset.prompt.spec" for b in ex["blocks"]
               if b["layer"] == "contract")
