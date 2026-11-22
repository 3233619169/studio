#!/usr/bin/env python3
"""C-SCENE-GATE@1 — 分场轻门禁回归（pytest 层；脚本内 --self-test 的互补）。

运行：python -m pytest tests/test_scene_gate.py
契约：
  T1 场次解析：地点/时段/内外三段，`·` 与 `｜` 两种分隔符都认
  T2 FAIL 四条：没有场景头 / 场景头缺地点 / 空场 / 钩子之后还有内容
  T3 WARN 三条：相邻同场 / 哑场 / 看不到转折迹象——只提示，不拦
  T4 指纹语义：改台词不变，改地点/场次必变（确认点靠它绑定「用户看到的那一版」）
  T5 定稿定位：定稿优先、逐镜稿兜底，两处都没有时给出可读原因
"""

import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.normpath(os.path.join(HERE, "..", "scripts"))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import scene_gate as sg  # noqa: E402

_DRAFT = """## 第 1 集 · 竹林的疯子

【场景】 紫竹林 · 日 · 外

【动作】叶飞一剑接一剑斩向紫竹，剑刃磕在竹身铿铿作响。
（心声）叶飞（咬牙）：一个月，只剩一个月！
【动作】他崩裂的手掌渗血，仍攥紧长剑继续斩竹。

【场景】 杂役峰山道 · 黄昏 · 外

【动作】张超晃着拳头逼近，两名弟子分站两侧堵住退路。
张超（轻蔑）：凝气丹拖欠三天，要老子帮你长记性？
叶飞（怒极）：我绝不交！
【动作】叶飞长剑出鞘猛斩，张超翻手横挡，双剑相撞爆出震响。

【集末钩子】古神塔究竟会给他什么能力
"""


def _codes(report, level=None):
    return [d["code"] for d in report["diagnostics"] if level is None or d["level"] == level]


# ── T1 场次解析 ───────────────────────────────────────────────────────
def test_scene_header_parsing_both_separators():
    report = sg.check(_DRAFT, 1)
    assert report["ok"], report["diagnostics"]
    assert [s["place"] for s in report["scenes"]] == ["紫竹林", "杂役峰山道"]
    assert [s["time"] for s in report["scenes"]] == ["日", "黄昏"]
    assert [s["inout"] for s in report["scenes"]] == ["外", "外"]

    pipe = sg.check("## 第 2 集\n\n【场景】祠堂｜夜｜内\n\n【动作】他跪下。\n"
                    "（心声）他（颤）：爹……\n\n【集末钩子】灯灭了。\n", 2)
    assert pipe["scenes"][0]["place"] == "祠堂"
    assert pipe["scenes"][0]["time"] == "夜"
    assert pipe["scenes"][0]["inout"] == "内"


def test_non_real_space_counts_as_written_time():
    """`未知空间` 也是合法时段：非现实空间的戏不必编一个「夜」出来。"""
    report = sg.check("## 第 3 集\n\n【场景】星河与金色巨塔 · 未知空间 · 内\n\n"
                      "【动作】塔门轰然开启。\n【动作】金光笼罩而下。\n"
                      "（心声）叶飞（惊震）：这是那座塔！\n\n【集末钩子】他走进塔门。\n", 3)
    assert "scene.no_time" not in _codes(report)


# ── T2 FAIL 四条 ─────────────────────────────────────────────────────
def test_missing_scene_header_fails():
    report = sg.check("## 第 1 集\n\n【动作】他一拳砸开门。\n\n【集末钩子】门倒了。\n", 1)
    assert not report["ok"]
    assert "scene.missing" in _codes(report, "FAIL")


def test_scene_header_without_place_fails():
    report = sg.check("## 第 1 集\n\n【场景】\n\n【动作】他推门进来。\n\n【集末钩子】门开了。\n", 1)
    assert "scene.no_place" in _codes(report, "FAIL")


def test_empty_scene_fails():
    report = sg.check("## 第 1 集\n\n【场景】祠堂 · 夜 · 内\n\n【集末钩子】灯灭了。\n", 1)
    assert "scene.empty" in _codes(report, "FAIL")


def test_content_after_hook_fails():
    report = sg.check("## 第 1 集\n\n【场景】祠堂 · 夜 · 内\n\n【动作】他跪下。\n\n"
                      "【集末钩子】门外有脚步。\n【动作】他又站起来。\n", 1)
    assert "scene.after_hook" in _codes(report, "FAIL")


def test_episode_mismatch_fails():
    """写错集号：定稿里根本没有这一集，确认了也会拆出别人的场。"""
    report = sg.check(_DRAFT, 9)
    assert "scene.ep_mismatch" in _codes(report, "FAIL")


# ── T3 WARN 三条（只提示，不拦） ────────────────────────────────────────
def test_adjacent_same_scene_only_warns():
    report = sg.check("## 第 1 集\n\n【场景】祠堂 · 夜 · 内\n\n【动作】他跪下。\n【动作】他抬头。\n"
                      "（心声）他（颤）：爹……\n\n【场景】祠堂 · 夜 · 内\n\n【动作】他扑向灵位。\n"
                      "（心声）他（吼）：我不甘心！\n\n【集末钩子】灵位倒了。\n", 1)
    assert report["ok"], "同场被切成两场只该 WARN"
    assert "scene.mergeable" in _codes(report, "WARN")


def test_silent_scene_only_warns():
    report = sg.check("## 第 1 集\n\n【场景】山道 · 日 · 外\n\n【动作】他快步上山。\n"
                      "【动作】他停下脚步。\n【动作】他转身下山。\n\n【集末钩子】山门开了。\n", 1)
    assert report["ok"]
    assert "scene.silent" in _codes(report, "WARN")


def test_no_turn_hint_only_warns():
    """一场里情绪与动作都在原地重复 → 提示「没有转折点」，但不拦。"""
    report = sg.check("## 第 1 集\n\n【场景】书房 · 日 · 内\n\n【动作】他坐下翻书。\n"
                      "【动作】他继续翻书。\n（画外音）旁白：天色渐暗。\n\n【集末钩子】灯灭了。\n", 1)
    assert report["ok"]
    assert "scene.no_turn" in _codes(report, "WARN")


def test_short_scene_never_flagged_for_turn():
    """单动作的过场不该被「转折点」提示骚扰：只有 ≥2 个动作才判。"""
    report = sg.check("## 第 1 集\n\n【场景】走廊 · 日 · 内\n\n【动作】他走过走廊。\n\n"
                      "【场景】大厅 · 日 · 内\n\n【动作】他推门进入。\n（画外音）众人：来了。\n\n"
                      "【集末钩子】门在身后合上。\n", 1)
    assert "scene.no_turn" not in _codes(report)


def test_missing_time_and_inout_warn():
    report = sg.check("## 第 1 集\n\n【场景】祠堂\n\n【动作】他跪下。\n"
                      "（心声）他（颤）：爹……\n\n【集末钩子】灯灭了。\n", 1)
    assert report["ok"], "缺时段/内外只是 WARN，不该拦"
    assert "scene.no_time" in _codes(report, "WARN")
    assert "scene.no_inout" in _codes(report, "WARN")


def test_missing_time_never_fakes_mergeable():
    """时段未知时不判「同一场被切成两场」：空值 == 空值 会让整集每对相邻场都中招。

    2026-11-21 复盘：一集 5 场全缺时段，弹窗里 9 条 WARN 有 8 条来自这一条根因。
    """
    draft = """## 第 1 集

【场景】玄天宗杂役峰 · 外

【动作】叶飞挥剑斩竹。
叶飞（咬牙）：一个月，只剩一个月！

【场景】玄天宗杂役峰 · 外

【动作】他继续斩竹。
叶飞（低吼）：不够，还不够！

【集末钩子】古神塔开了
"""
    report = sg.check(draft, 1)
    assert report["ok"]
    assert "scene.no_time" in _codes(report, "WARN")
    assert "scene.mergeable" not in _codes(report), report["diagnostics"]


def test_rollup_collapses_same_code_to_one_line():
    """同码归并：5 场缺时段应是一行「5 场没写时段」，不是五行。"""
    draft = """## 第 1 集

【场景】杂役峰 · 外

【动作】他一剑斩竹。

【场景】杂役峰 · 外

【动作】他再斩一剑。

【场景】杂役峰 · 外

【动作】他收剑。

【集末钩子】塔门开了
"""
    report = sg.check(draft, 1)
    summary = [g for g in report["diagnostics_summary"] if g["code"] == "scene.no_time"]
    assert len(summary) == 1, report["diagnostics_summary"]
    assert summary[0]["count"] == 3
    assert "3 场没写时段" in summary[0]["message"]
    assert "scene.mergeable" not in _codes(report)


# ── T4 指纹语义 ───────────────────────────────────────────────────────
def test_hash_ignores_dialogue_edits():
    """改一句台词不改镜头结构，不该逼用户重新确认一遍分场。"""
    base = sg.check(_DRAFT, 1)["scene_plan_hash"]
    edited = sg.check(_DRAFT.replace("我绝不交！", "我死也不交！"), 1)["scene_plan_hash"]
    assert base == edited


def test_hash_changes_with_place_or_scene_count():
    base = sg.check(_DRAFT, 1)["scene_plan_hash"]
    moved = sg.check(_DRAFT.replace("紫竹林", "山门"), 1)["scene_plan_hash"]
    assert base != moved, "改地点必须让确认失效"
    split = sg.check(_DRAFT.replace("【集末钩子】", "【场景】塔前 · 夜 · 外\n\n"
                                    "【动作】他走进塔门。\n\n【集末钩子】"), 1)["scene_plan_hash"]
    assert base != split, "加减场次必须让确认失效"


# ── T5 定稿定位 ───────────────────────────────────────────────────────
def test_report_prefers_draft_then_script(tmp_path):
    project = str(tmp_path)
    draft_dir = os.path.join(project, ".studio", "script-drafts")
    scripts_dir = os.path.join(project, "scripts")
    os.makedirs(draft_dir)
    os.makedirs(scripts_dir)

    data, error = sg.report(project, 1)
    assert data is None and "还没有定稿" in error

    # 只有逐镜稿时兜底读它（场次结构同一份语法）
    with open(os.path.join(scripts_dir, "ep-001.md"), "w", encoding="utf-8") as f:
        f.write(_DRAFT.replace("【动作】叶飞一剑", "【镜 1】全景 · 平视 ｜ 固定 ｜ 3s\n【动作】叶飞一剑"))
    data, error = sg.report(project, 1)
    assert error is None and data["source"] == "ep-001.md"
    assert data["scenes"][0]["shots"] == 1, "逐镜稿的镜数要计入分场清单"

    # 有定稿时以定稿为准（确认点看的是拆镜头的那一份输入）
    with open(os.path.join(draft_dir, "ep-001.md"), "w", encoding="utf-8") as f:
        f.write(_DRAFT)
    data, error = sg.report(project, 1)
    assert error is None and data["source"] == "ep-001.md"
    assert all(s["shots"] == 0 for s in data["scenes"]), "定稿里没有【镜】行"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
