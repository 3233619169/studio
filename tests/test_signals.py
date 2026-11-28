# -*- coding: utf-8 -*-
"""tests/test_signals.py — D10 七信号与条件挂载（含反例）。"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from server.core import signals  # noqa: E402
from server.core import studio_rules  # noqa: E402


def test_pure_dialogue_has_no_conditional_signal():
    text = "## 第 1 章 · 试镜\n\n【场景】室内\n\n【镜 1】中景 ｜ 固定 ｜ 4s\n【动作】两人对坐。\n叶飞：你好。\n张超：走吧。\n"
    out = signals.detect_text(text)
    assert out["combat"]["hit"] is False
    assert out["group"]["hit"] is False
    assert out["vo"]["hit"] is False
    assert out["prop_chain"]["hit"] is False
    assert out["dialogue_heavy"]["hit"] is False
    assert signals.active(out) == []
    assert studio_rules.fragments_for("storyboard_card_director", []) == []


def test_combat_group_vo_prop_heavy_emotion():
    combat = "## 第 1 章\n【镜 1】全景\n【动作】叶飞挥剑斩向张超，张超格挡后踢中他。"
    assert signals.detect_text(combat)["combat"]["hit"] is True

    group = "## 段 1 · 10s\nCHR-001 CHR-002 CHR-003 三人并排。"
    assert signals.detect_text(group)["group"]["hit"] is True

    vo = "## 第 1 章\n叶飞（心声）：我不能死。\n"
    assert signals.detect_text(vo)["vo"]["hit"] is True

    prop = "【镜 1】PRP-001 断剑。\n【镜 2】PRP-001 断剑再出现。\n"
    assert signals.detect_text(prop)["prop_chain"]["hit"] is True

    heavy = "\n".join("角色%d：台词%d。" % (i, i) for i in range(8))
    assert signals.detect_text(heavy)["dialogue_heavy"]["hit"] is True

    assert signals.detect_text("叶飞愤怒地咬牙。")["emotion"]["hit"] is True


def test_detect_uses_storyboard_segments_and_is_stable():
    segments = [
        {"subjects": ["CHR-001", "CHR-002", "CHR-003"], "shots": [{"action": "PRP-001 出现在手边"}]},
        {"subjects": ["CHR-001"], "shots": [{"action": "PRP-001 再次出现"}]},
    ]
    first = signals.detect("", 1, text="", segments=segments)
    second = signals.detect("", 1, text="", segments=segments)
    assert first == second
    assert first["group"]["hit"] is True
    assert first["prop_chain"]["hit"] is True


def test_fragments_are_conditional_and_budgeted():
    pure = studio_rules.fragments_for("storyboard_card_director", [])
    combat = studio_rules.fragments_for("storyboard_card_director", ["combat"])
    assert "action.beat" not in {f["id"] for f in pure}
    assert "action.beat" in {f["id"] for f in combat}
    assert sum(len(f["text"].encode("utf-8")) for f in combat) <= 1024


def test_render_fragment_resolves_numeric_placeholders(tmp_path):
    (tmp_path / "studio_config.json").write_text(
        '{"delivery": {"episode_target_sec": 90, "episode_max_sec": 180}}', encoding="utf-8")
    text = studio_rules.render_fragment_text(
        "镜头总数 {{shot_total_range}}，最少 {{shot_min_for}}，语速 {{speech_rate}} 字/秒",
        str(tmp_path))
    assert "{{" not in text
    assert "字/秒" in text
