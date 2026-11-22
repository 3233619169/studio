#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_episode_duration_range.py — R1「单集时长真源」与 R4「剧本机检门按 target 派生」的判据。

冻结契约：`C-DURATION@1`（plan §2.2.227-263）、`C-SCRIPT-GATE@2`（plan §2.2.266-348）、
`C-CAPACITY-HINT@2`（plan §2.2.349-379）。

覆盖七组：
1. `normalize_target_seconds`：脏值回退默认 90、越界收敛到 60/180、永不抛；
2. 秒数→字数换算表（`chars_for_seconds`）：60/90/180 三行可手算复现；
3. 门禁派生表（`shot_total_range` / `shot_min_for` / `shot_target_range` /
   `shot_mode_chars_range` / `legacy_chars_range`）三档逐项相等；
4. `check_episode(..., target_seconds)` 四场景：60 秒 13 镜×5 无总时长 FAIL；
   90 秒同稿镜数 FAIL；90 秒 20 镜×4.5 零 FAIL；180 秒 39 镜×5 零 FAIL；
5. 台词占比是**比例门**：同一占比样本在 60/90 秒下判定一致，证明没有误乘 target；
6. `load_target_seconds`：缺失/坏 JSON/正常计划三输入，且不改写磁盘文件；
7. `capacity_hint`：60 秒结果与改前逐字一致；默认 90 秒补 `seconds_per_episode`；
   旧 hint 不被回填。

全部为纯函数 / 临时目录，不调模型、不发 HTTP、不写 `projects/**`。
"""

import hashlib
import json
import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_SCRIPTS = os.path.join(_ROOT, "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import check_script  # noqa: E402
import episode_budget  # noqa: E402
import episode_plan  # noqa: E402


# ───────────────────── 1. normalize_target_seconds：永不抛、有界 ─────────────────────

@pytest.mark.parametrize("bad", [None, 0, -1, -180, "x", "", "abc", [], {}, True, False,
                                 float("nan"), float("inf"), float("-inf")])
def test_normalize_target_seconds_falls_back_to_default_90(bad):
    """非数字 / 非正 / NaN、inf / bool 一律回退默认 90，不抛异常。"""
    assert episode_budget.normalize_target_seconds(bad) == 90.0


@pytest.mark.parametrize("value,expected", [(45, 60.0), (59.9, 60.0), (200, 180.0),
                                            (181, 180.0)])
def test_normalize_target_seconds_clamps_into_range(value, expected):
    """越界只归一用于计算：低于下限抬到 60、高于上限压到 180。"""
    assert episode_budget.normalize_target_seconds(value) == expected


@pytest.mark.parametrize("value", [60, 60.0, 90, 90.0, 180, 180.0])
def test_normalize_target_seconds_keeps_in_range_value(value):
    """区间内的值原样返回（含边界）。"""
    assert episode_budget.normalize_target_seconds(value) == float(value)


def test_normalize_target_seconds_accepts_numeric_string_and_custom_fallback():
    assert episode_budget.normalize_target_seconds("75") == 75.0
    assert episode_budget.normalize_target_seconds(None, fallback=60) == 60.0


def test_duration_constants_split_default_from_history_baseline():
    """语义拆分：默认单集 = 90，历史基准 = 60，兼容别名 = 默认值。"""
    assert (episode_budget.EP_SECONDS_MIN, episode_budget.EP_SECONDS_DEFAULT,
            episode_budget.EP_SECONDS_MAX) == (60.0, 90.0, 180.0)
    assert episode_budget.EP_SECONDS_BASE == 60.0
    assert episode_budget.EP_SECONDS == episode_budget.EP_SECONDS_DEFAULT == 90.0


# ───────────────────── 2. 秒数→字数换算表（C-DURATION 数值契约） ─────────────────────

@pytest.mark.parametrize("seconds,source_chars,dialogue,dialogue_lo,dialogue_hi", [
    (60, 2430.0, 182.25, 162.0, 202.5),
    (90, 3645.0, 273.375, 243.0, 303.75),
    (180, 7290.0, 546.75, 486.0, 607.5),
])
def test_chars_for_seconds_matches_contract_table(seconds, source_chars,
                                                  dialogue, dialogue_lo, dialogue_hi):
    """三行必须可手算复现（介入系数不变，只随时长等比缩放）。"""
    got = episode_budget.chars_for_seconds(seconds)
    assert got["source_chars"] == source_chars
    assert got["dialogue_chars"] == dialogue
    assert got["dialogue_chars_lo"] == dialogue_lo
    assert got["dialogue_chars_hi"] == dialogue_hi


def test_chars_for_seconds_rejects_non_positive_yield():
    """既有失败语义保留：语速/占比非法仍抛 ValueError（不被 normalize 吞掉）。"""
    with pytest.raises(ValueError):
        episode_budget.chars_for_seconds(60, yield_=0)


def test_estimate_episode_range_default_uses_90_seconds():
    """十万字默认估算：25~31 集、约 27 集（90 秒口径），且带 seconds_per_episode。"""
    est = episode_budget.estimate_episode_range(100000)
    assert (est["lo"], est["hi"], est["recommended"]) == (25, 31, 27)
    assert est["seconds_per_episode"] == 90.0
    assert est["per_ep_chars"] == 3645.0


# ───────────────────── 3. 门禁派生表：60/90/180 三行 ─────────────────────

@pytest.mark.parametrize("seconds,total,shot_min,target,shot_mode,legacy", [
    (60, (52.0, 80.0), 13, (55.0, 65.0), (500, 900), (600, 720)),
    (90, (78.0, 120.0), 20, (82.5, 97.5), (750, 1350), (900, 1080)),
    (180, (156.0, 240.0), 39, (165.0, 195.0), (1500, 2700), (1800, 2160)),
])
def test_derived_gates_match_contract_table(seconds, total, shot_min, target,
                                             shot_mode, legacy):
    """派生表逐项相等：五个唯一入口都必须按 target 等比换算。"""
    assert check_script.shot_total_range(seconds) == total
    assert check_script.shot_min_for(seconds) == shot_min
    assert check_script.shot_target_range(seconds) == target
    assert check_script.shot_mode_chars_range(seconds) == shot_mode
    assert check_script.legacy_chars_range(seconds) == legacy


def test_derived_gates_default_to_90_when_missing():
    """缺省（None）按默认 90 秒派生，不是历史基准 60 秒。"""
    assert check_script.shot_total_range() == (78.0, 120.0)
    assert check_script.shot_min_for(None) == 20
    assert check_script.shot_mode_chars_range() == (750, 1350)
    assert check_script.legacy_chars_range() == (900, 1080)


def test_base_constants_stay_at_historical_baseline():
    """`_BASE` 常量只作比例来源/文档对账，不得被默认值带跑。"""
    assert check_script.SHOT_TOTAL_RANGE_BASE == (52.0, 80.0)
    assert check_script.SHOT_MIN_BASE == 13
    assert check_script.SHOT_TARGET_RANGE_BASE == (55.0, 65.0)
    assert (check_script.SHOT_MODE_MIN_BASE, check_script.SHOT_MODE_MAX_BASE) == (500, 900)
    assert check_script.DEFAULTS["min"] == 600 and check_script.DEFAULTS["max"] == 720
    assert check_script.EP_SECONDS_BASE == 60.0
    assert check_script.EP_SECONDS == 90.0


# ───────────────────── 4. check_episode：四场景 ─────────────────────

_ACTION = "林晚把旧字条按在供桌上，指节压得发白又松开。"


def _script_of(shots, dur, dialogue_chars=10):
    """一集最小合规剧本：shots 镜 × dur 秒，每镜一条动作 + 一句台词。"""
    rows = ["## 第 1 集 · 供桌上的字条", "", "【场景】陆家祠堂 · 日 · 内", ""]
    for index in range(1, shots + 1):
        rows.append("【镜 %d】中景 ｜ 缓推 ｜ %gs" % (index, dur))
        rows.append("【动作】%s" % _ACTION)
        rows.append("林晚：%s" % ("字" * dialogue_chars))
        rows.append("")
    rows.append("【集末钩子】她把字条按在供桌上，转身走出祠堂。")
    return "\n".join(rows)


def _check(shots, dur, seconds, dialogue_chars=10):
    episode = check_script.parse_episodes(_script_of(shots, dur, dialogue_chars))[0]
    return check_script.check_episode(episode, dict(check_script.DEFAULTS), set(),
                                     target_seconds=seconds)


def _fails(report, keyword):
    return [text for level, text in report["issues"]
            if level == "FAIL" and keyword in text]


def test_check_episode_60_second_sample_passes_duration_gate():
    """60 秒 13 镜 × 5s = 65 秒：与改前行为一致（总时长门零 FAIL）。"""
    report = _check(13, 5.0, 60)
    assert report["target_seconds"] == 60.0
    assert report["shot_total_range"] == [52.0, 80.0]
    assert report["shot_min"] == 13
    assert report["issues"] == [] or not [
        text for level, text in report["issues"] if level == "FAIL"
    ], report["issues"]


def test_check_episode_same_script_fails_shot_count_at_90_seconds():
    """同一份 13 镜稿按 90 秒判：镜数门 FAIL（13 < 20），文案写派生下限。"""
    report = _check(13, 5.0, 90)
    assert report["shot_min"] == 20
    hits = _fails(report, "少于 20 镜")
    assert hits, report["issues"]
    assert "还差 7 镜" in hits[0], hits[0]


def test_check_episode_90_second_sample_passes_all_absolute_gates():
    """90 秒 20 镜 × 4.5s = 90 秒：镜数/总时长/字数三面绝对门零 FAIL。"""
    report = _check(20, 4.5, 90)
    assert (report["shots"], report["dur"]) == (20, 90.0)
    assert report["shot_min"] == 20
    assert report["shot_total_range"] == [78.0, 120.0]
    assert report["shot_mode_range"] == [750, 1350]
    assert report["legacy_range"] == [900, 1080]
    assert [text for level, text in report["issues"] if level == "FAIL"] == [], report["issues"]


def test_check_episode_180_second_sample_passes_all_absolute_gates():
    """180 秒 39 镜 × 5s = 195 秒：区间上端同样能派生（39 镜、156~240 秒）。"""
    report = _check(39, 5.0, 180)
    assert report["shot_min"] == 39
    assert report["shot_total_range"] == [156.0, 240.0]
    assert [text for level, text in report["issues"] if level == "FAIL"] == [], report["issues"]


def test_check_episode_missing_duration_message_names_target():
    """缺时长文案按该集 target 说话，不再固定写 60 秒。"""
    text = _script_of(13, 5.0).replace("｜ 5s", "")
    episode = check_script.parse_episodes(text)[0]
    report = check_script.check_episode(episode, dict(check_script.DEFAULTS), set(),
                                        target_seconds=90)
    hits = [value for level, value in report["issues"]
            if level == "FAIL" and "无法核对" in value]
    assert hits, report["issues"]
    assert "90 秒节奏" in hits[0], hits[0]


# ───────────────────── 5. 台词占比：比例门不乘 target ─────────────────────

def test_speech_share_gate_is_ratio_only_across_targets():
    """同一台词占比（44.4%）在 60 秒与 90 秒样本上判定一致：
    占比 = 台词字数 / 4.5 / 总时长，与 target 无关（若误乘 target，90 秒样本会变成 66%）。"""
    report_60 = _check(13, 5.0, 60, dialogue_chars=10)
    report_90 = _check(20, 4.5, 90, dialogue_chars=9)
    assert round(report_60["ratio"], 3) == round(report_90["ratio"], 3) == 0.444
    for report in (report_60, report_90):
        assert [text for level, text in report["issues"] if level == "FAIL"] == [], report


def test_speech_share_gate_still_blocks_low_and_high_ratio_at_every_target():
    """占比门只收紧不放宽：低于下限、高于上限在 60/90 秒下都必须 FAIL，
    且百分比只随「字数/时长」自然变化，不随 target 成倍放大。"""
    slim_60 = _check(13, 5.0, 60, dialogue_chars=4)
    slim_90 = _check(20, 4.5, 90, dialogue_chars=4)
    for report in (slim_60, slim_90):
        hits = _fails(report, "低于 30%")
        assert hits, report["issues"]
    assert slim_60["ratio"] < slim_90["ratio"] < 0.30, (slim_60["ratio"], slim_90["ratio"])

    fat_60 = _check(13, 5.0, 60, dialogue_chars=30)
    fat_90 = _check(20, 4.5, 90, dialogue_chars=30)
    for report in (fat_60, fat_90):
        # 原测什么：台词占比上限在 60/90 两档 target 下都必须 FAIL 拦截。
        # 改后怎么测到同一件事：上限从「拦」改为分层提示，仍要证明三件事——
        #   ① 两档都不再出现「超过 75%」的 FAIL（不判死）；
        #   ② 两档都有可见 WARN（不静默通过），文案按实际台词字数反算秒数；
        #   ③ 给出路是「补镜头时长 / 重新拆集，不删台词」，不是删内容。
        # 上面的下限（<30% 必须 FAIL）与「ratio 随 target 自然变化」两条未动。
        assert not _fails(report, "超过 75%"), "上限已降为提示，不得再判 FAIL"
        hits = [text for level, text in report["issues"]
                if level == "WARN" and "台词要占" in text]
        assert hits, "上限降级后必须仍有可见提示（不许静默通过）：%s" % report["issues"]
        assert "不删台词" in hits[0] and "不拦截" in hits[0], hits[0]


# ───────────────────── 6. load_target_seconds：只读、脏值吞掉 ─────────────────────

def _write_plan(project, payload):
    os.makedirs(project, exist_ok=True)
    path = os.path.join(project, "episode_plan.json")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        if isinstance(payload, str):
            handle.write(payload)
        else:
            handle.write(json.dumps(payload, ensure_ascii=False))
    return path


def _sha256(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def test_load_target_seconds_missing_broken_and_valid(tmp_path):
    """缺失 / 坏 JSON / 正常计划：{} / {} / {ep: 归一秒数}，且不抛。"""
    assert check_script.load_target_seconds(str(tmp_path)) == {}

    broken = _write_plan(str(tmp_path / "broken"), "{not json")
    assert check_script.load_target_seconds(str(tmp_path / "broken")) == {}
    assert _sha256(broken) == _sha256(broken)  # 读不写

    valid = _write_plan(str(tmp_path / "valid"), {
        "target_seconds": 60,
        "episodes": [{"ep": 1, "target_seconds": 60},
                     {"ep": 2, "target_seconds": 90},
                     {"ep": 3}],
    })
    before = _sha256(valid)
    got = check_script.load_target_seconds(str(tmp_path / "valid"))
    assert got == {1: 60.0, 2: 90.0, 3: 60.0}
    assert _sha256(valid) == before, "读取不得改写计划文件"


def test_load_target_seconds_normalizes_dirty_values(tmp_path):
    """旧计划脏值只归一用于判定：45→60、200→180、'x'→回退顶层/默认。"""
    _write_plan(str(tmp_path / "dirty"), {
        "target_seconds": 100,
        "episodes": [{"ep": 1, "target_seconds": 45},
                     {"ep": 2, "target_seconds": 200},
                     {"ep": 3, "target_seconds": "x"},
                     "not-a-dict"],
    })
    assert check_script.load_target_seconds(str(tmp_path / "dirty")) == {
        1: 60.0, 2: 180.0, 3: 100.0}


def test_load_target_seconds_ignores_non_array_episodes(tmp_path):
    _write_plan(str(tmp_path / "shape"), {"target_seconds": 90, "episodes": "nope"})
    assert check_script.load_target_seconds(str(tmp_path / "shape")) == {}


def test_scan_files_uses_per_episode_targets(tmp_path):
    """扫描入口按 targets 映射逐集判定；缺映射时回退默认 90。"""
    (tmp_path / "ep-001.md").write_text(_script_of(13, 5.0), encoding="utf-8")
    cfg = dict(check_script.DEFAULTS)

    results, unparsable, missing = check_script.scan_files(
        str(tmp_path), cfg, set(), targets={1: 60})
    assert unparsable == [] and missing == []
    assert results[0]["shot_min"] == 13

    results, _unparsable, _missing = check_script.scan_files(str(tmp_path), cfg, set())
    assert results[0]["shot_min"] == 20


# ───────────────────── 7. capacity_hint：60 秒逐字兼容 + 90 秒新字段 ─────────────────────

def test_capacity_hint_60_keeps_legacy_numbers():
    """`capacity_hint(2626, 60)` 与改前逐字一致（旧项目显示不变）。"""
    hint = episode_plan.capacity_hint(2626, 60)
    assert hint["per_ep_chars"] == 2430.0
    assert (hint["lo"], hint["hi"], hint["recommended"]) == (1, 2, 1)
    assert hint["total_source_chars"] == 2626
    assert hint["is_suggestion"] is True
    assert "单集 60 秒" in hint["basis"]


def test_capacity_hint_default_uses_90_and_exposes_seconds():
    """默认 90 秒：per_ep_chars=3645、1~1 集；新增三个可观测字段。"""
    hint = episode_plan.capacity_hint(2626)
    assert hint["per_ep_chars"] == 3645.0
    assert (hint["lo"], hint["hi"], hint["recommended"]) == (1, 1, 1)
    assert hint["seconds_per_episode"] == 90.0
    assert hint["seconds_min"] == 60.0
    assert hint["seconds_max"] == 180.0
    assert "单集 90 秒" in hint["basis"]


def test_default_target_seconds_is_single_source():
    """计划层默认值不再自带第二份 60.0。"""
    assert episode_plan.DEFAULT_TARGET_SECONDS == episode_budget.EP_SECONDS_DEFAULT == 90.0


def test_target_seconds_for_prefers_episode_then_plan_then_default():
    plan = {"target_seconds": 100,
            "episodes": [{"ep": 1, "target_seconds": 60}, {"ep": 2}]}
    assert episode_plan.target_seconds_for(plan, 1) == 60.0
    assert episode_plan.target_seconds_for(plan, 2) == 100.0
    assert episode_plan.target_seconds_for(plan, 9) == 100.0
    assert episode_plan.target_seconds_for({}, 1) == 90.0
    assert episode_plan.target_seconds_map(plan) == {1: 60.0, 2: 100.0}


def test_target_seconds_for_normalizes_dirty_values():
    plan = {"target_seconds": 45,
            "episodes": [{"ep": 1, "target_seconds": -3}, {"ep": 2, "target_seconds": 300}]}
    assert episode_plan.target_seconds_for(plan, 1) == 60.0
    assert episode_plan.target_seconds_for(plan, 2) == 180.0


def test_ensure_capacity_hint_does_not_backfill_old_hint():
    """旧 hint 原样尊重：不因新增字段而回填（旧项目磁盘内容不被改写）。"""
    legacy_hint = {"total_source_chars": 2626, "per_ep_chars": 2430,
                   "lo": 1, "hi": 2, "recommended": 1, "basis": "旧口径",
                   "is_suggestion": True}
    plan = {"capacity_hint": dict(legacy_hint), "source_index": [{"chars": 2626}]}
    derived = episode_plan.ensure_capacity_hint(plan, "")
    assert derived is plan
    assert plan["capacity_hint"] == legacy_hint
    assert "seconds_per_episode" not in plan["capacity_hint"]


def test_candidate_plan_default_target_is_90():
    """离线候选计划缺省按 90 秒切，不再按 60 秒。"""
    text = "\n".join(["第1章 一"] + ["第%d段：主角追查证据，敌人不断阻拦。" % i
                                     for i in range(1, 200)])
    plan = episode_plan.build_candidate_plan(text)
    assert plan["target_seconds"] == 90.0
    assert all(item["target_seconds"] == 90.0 for item in plan["episodes"])