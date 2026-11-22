#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_episode_capacity_calibration.py — 本项目容量自校准（C-CAPACITY-CALIBRATION@1）。

口径：只用**本项目已写剧本集**的 used 字数做基准（median / p25 / p75），样本不足 3 集
时返回 `insufficient=True` 且三值为 0——不发明参考值。分位是 nearest-rank、不插值；
偶数样本取偏小中位（`sorted[(n-1)//2]`）。函数是纯函数：无 IO、无全局状态、同参同结果。
"""

import sys

import pytest

sys.path.insert(0, "scripts")

import episode_budget  # noqa: E402
import episode_plan  # noqa: E402


def test_fewer_than_three_samples_is_insufficient():
    """0/1/2 集 → 不给参考值（三值 0），且始终标注这是建议不是判据。"""
    for accepted in ([], [1200], [1200, 2400]):
        ref = episode_budget.capacity_reference_from_accepted(accepted)
        assert ref == {
            "n": len(accepted), "median": 0, "p25": 0, "p75": 0,
            "insufficient": True, "is_suggestion": True,
        }, ref


@pytest.mark.parametrize("bad", [None, 12, 12.5, "abc", {"a": 1200}, object()])
def test_non_sequence_input_counts_as_empty(bad):
    ref = episode_budget.capacity_reference_from_accepted(bad)
    assert ref["n"] == 0
    assert ref["insufficient"] is True
    assert ref["median"] == ref["p25"] == ref["p75"] == 0


def test_non_positive_values_are_dropped():
    """0 与负数不是「已写集的字数」，丢弃后只剩 3 个有效样本。"""
    ref = episode_budget.capacity_reference_from_accepted([0, -100, 1200, 2400, 3600, 0])
    assert ref["n"] == 3
    assert ref["insufficient"] is False
    assert ref["median"] == 2400


@pytest.mark.parametrize("values,expected", [
    ([1000, 2000, 3000],
     {"n": 3, "median": 2000, "p25": 1000, "p75": 3000}),
    ([1000, 2000, 3000, 4000],
     {"n": 4, "median": 2000, "p25": 1000, "p75": 3000}),
    ([1000, 2000, 3000, 4000, 5000, 6000],
     {"n": 6, "median": 3000, "p25": 2000, "p75": 5000}),
    ([10, 20, 30, 40, 50],
     {"n": 5, "median": 30, "p25": 20, "p75": 40}),
    # 输入顺序不影响结果（内部先排序）
    ([50, 10, 40, 20, 30],
     {"n": 5, "median": 30, "p25": 20, "p75": 40}),
])
def test_nearest_rank_percentiles(values, expected):
    """nearest-rank 不插值；偶数样本取偏小中位（4 集时是 2000 而不是 2500）。"""
    ref = episode_budget.capacity_reference_from_accepted(values)
    for key, value in expected.items():
        assert ref[key] == value, (key, ref)
    assert ref["insufficient"] is False
    assert ref["is_suggestion"] is True


def test_float_samples_are_counted_as_valid():
    ref = episode_budget.capacity_reference_from_accepted([1200.0, 2400.5, 3600.0])
    assert ref["n"] == 3
    assert ref["insufficient"] is False


def test_pure_function_does_not_mutate_or_drift():
    values = [3000, 1000, 2000]
    first = episode_budget.capacity_reference_from_accepted(values)
    second = episode_budget.capacity_reference_from_accepted(values)
    assert first == second
    assert values == [3000, 1000, 2000], "纯函数不得改写输入"


# ───────────────── 展示链路：只在传入时新增 calibration 键 ─────────────────

def test_capacity_report_adds_calibration_only_when_chars_are_given():
    """不传 accepted_chars → 输出与旧版逐键一致；传了才多一个 calibration。"""
    plan = {"target_seconds": 90.0}

    plain = episode_plan.episode_capacity_report(plan, "")
    assert "calibration" not in plain

    calibrated = episode_plan.episode_capacity_report(
        plan, "", accepted_chars=[1200, 2400, 3600])
    assert calibrated["calibration"] == \
        episode_budget.capacity_reference_from_accepted([1200, 2400, 3600])
    assert calibrated["calibration"]["median"] == 2400
    assert {key: value for key, value in calibrated.items() if key != "calibration"} == plain