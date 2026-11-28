# -*- coding: utf-8 -*-
"""章口径剧本机检门的派生判据（check_script 时长区间函数族）。

R6 之后时长校验退化为剧本内部自洽：计划条目级 target_seconds、60~180 秒硬
区间、90 秒默认值与 estimate/capacity 换算族已全部下线。本文件只锁两类行为：
1. 门禁派生表（shot_total_range / shot_min_for / shot_target_range /
   shot_mode_chars_range / legacy_chars_range）按显式秒数等比换算，且与
   `chapter_budget.seconds_for_chars` 的 5.6 字/秒口径同源（内部自洽）；
2. `check_chapter(..., target_seconds)` 的派生入口四场景（60/90/180 秒显式入参）。
"""

import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

from studio_core import chapter_budget  # noqa: E402
from studio_core import check_script  # noqa: E402


# ───────────────────── 门禁派生表：60/90/180 三行 ─────────────────────

@pytest.mark.parametrize("seconds,total,shot_min,target,shot_mode,legacy", [
    (60, (52.0, 80.0), 13, (55.0, 65.0), (500, 900), (600, 720)),
    (90, (78.0, 120.0), 20, (82.5, 97.5), (750, 1350), (900, 1080)),
    (180, (156.0, 240.0), 39, (165.0, 195.0), (1500, 2700), (1800, 2160)),
])
def test_derived_gates_match_contract_table(seconds, total, shot_min, target,
                                             shot_mode, legacy):
    """派生表逐项相等：五个唯一入口都必须按显式秒数等比换算。"""
    assert check_script.shot_total_range(seconds) == total
    assert check_script.shot_min_for(seconds) == shot_min
    assert check_script.shot_target_range(seconds) == target
    assert check_script.shot_mode_chars_range(seconds) == shot_mode
    assert check_script.legacy_chars_range(seconds) == legacy


def test_base_constants_stay_at_historical_baseline():
    """`_BASE` 常量只作比例来源/文档对账，派生只由入参秒数驱动。"""
    assert check_script.SHOT_TOTAL_RANGE_BASE == (52.0, 80.0)
    assert check_script.SHOT_MIN_BASE == 13
    assert check_script.SHOT_TARGET_RANGE_BASE == (55.0, 65.0)
    assert (check_script.SHOT_MODE_MIN_BASE, check_script.SHOT_MODE_MAX_BASE) == (500, 900)
    assert check_script.DEFAULTS["min"] == 600 and check_script.DEFAULTS["max"] == 720


# ───────────────────── check_chapter：四场景 ─────────────────────

_ACTION = "林晚把旧字条按在供桌上，指节压得发白又松开。"


def _script_of(shots, dur, dialogue_chars=10):
    """一章最小合规剧本：shots 镜 × dur 秒，每镜一条动作 + 一句台词。"""
    rows = ["## 第 1 章 · 供桌上的字条", "", "【场景】陆家祠堂 · 日 · 内", ""]
    for index in range(1, shots + 1):
        rows.append("【镜 %d】中景 ｜ 缓推 ｜ %gs" % (index, dur))
        rows.append("【动作】%s" % _ACTION)
        rows.append("林晚：%s" % ("字" * dialogue_chars))
        rows.append("")
    rows.append("【章末钩子】她把字条按在供桌上，转身走出祠堂。")
    return "\n".join(rows)


def _check(shots, dur, seconds, dialogue_chars=10):
    chapter = check_script.parse_chapters(_script_of(shots, dur, dialogue_chars))[0]
    return check_script.check_chapter(chapter, dict(check_script.DEFAULTS), set(),
                                      target_seconds=seconds)


def _fails(report, keyword):
    return [text for level, text in report["issues"]
            if level == "FAIL" and keyword in text]


def test_check_chapter_60_second_sample_passes_duration_gate():
    """60 秒 13 镜 × 5s = 65 秒：总时长门零 FAIL。"""
    report = _check(13, 5.0, 60)
    assert report["target_seconds"] == 60.0
    assert report["shot_total_range"] == [52.0, 80.0]
    assert report["shot_min"] == 13
    assert report["issues"] == [] or not [
        text for level, text in report["issues"] if level == "FAIL"
    ], report["issues"]


def test_check_chapter_same_script_fails_shot_count_at_90_seconds():
    """同一份 13 镜稿按 90 秒判：镜数门 FAIL（13 < 20），文案写派生下限。"""
    report = _check(13, 5.0, 90)
    assert report["shot_min"] == 20
    hits = _fails(report, "少于 20 镜")
    assert hits, report["issues"]
    assert "还差 7 镜" in hits[0], hits[0]


def test_check_chapter_90_second_sample_passes_all_absolute_gates():
    """90 秒 20 镜 × 4.5s = 90 秒：镜数/总时长/字数三面绝对门零 FAIL。"""
    report = _check(20, 4.5, 90)
    assert (report["shots"], report["dur"]) == (20, 90.0)
    assert report["shot_min"] == 20
    assert report["shot_total_range"] == [78.0, 120.0]
    assert report["shot_mode_range"] == [750, 1350]
    assert report["legacy_range"] == [900, 1080]
    assert [text for level, text in report["issues"] if level == "FAIL"] == [], report["issues"]


def test_check_chapter_180_second_sample_passes_all_absolute_gates():
    """180 秒 39 镜 × 5s = 195 秒：区间上端同样能派生（39 镜、156~240 秒）。"""
    report = _check(39, 5.0, 180)
    assert report["shot_min"] == 39
    assert report["shot_total_range"] == [156.0, 240.0]
    assert [text for level, text in report["issues"] if level == "FAIL"] == [], report["issues"]


def test_check_chapter_missing_duration_message_names_target():
    """缺时长文案按该章 target 说话。"""
    text = _script_of(13, 5.0).replace("｜ 5s", "")
    chapter = check_script.parse_chapters(text)[0]
    report = check_script.check_chapter(chapter, dict(check_script.DEFAULTS), set(),
                                        target_seconds=90)
    hits = [value for level, value in report["issues"]
            if level == "FAIL" and "无法核对" in value]
    assert hits, report["issues"]
    assert "90 秒节奏" in hits[0], hits[0]


def test_duration_truth_source_is_speech_rate():
    """秒↔字换算真源唯一：seconds_for_chars 以 chapter_budget.SPEECH_RATE 收敛。"""
    assert chapter_budget.SPEECH_RATE == 5.6
    assert check_script.SPEECH_RATE == chapter_budget.SPEECH_RATE
    seconds = chapter_budget.seconds_for_chars(560)
    assert seconds == pytest.approx(100.0)
    assert chapter_budget.chars_for_seconds(seconds) == pytest.approx(560)