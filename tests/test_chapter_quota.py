# -*- coding: utf-8 -*-
"""批次配额 `scripts/chapter_quota.py`（episode_quota 章口径改名版）的验收测试。

测的是配额计算器的地基行为（纯函数、无 IO、无模型调用，全部为确定性断言）：
- `per_chapter_source_chars` 是单章原文容量唯一入口，容量只从
  `chapter_budget.chars_for_seconds` 派生，不新造字/秒系数，下限 1400；
- `allocate` 在 smart 下按容量推导、在 custom 下保证 `sum == N` 且每批 1~10；
- 目标章数超出「批次数 × 上限/下限」时**抛 ValueError，文案逐字**（不静默凑数）；
- `rebalance` 只重跑最后一批，补不齐时 `ok=False`（调用方据此失败，不落盘）。

注意：拆集时代的「非法秒数回退 90 / 越界夹到 60~180」已随 R6 下线，
容量函数只接受清洗后的正数秒数，不再有夹取行为断言。
"""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from studio_core import chapter_budget  # noqa: E402
from studio_core import chapter_quota  # noqa: E402


# ─────────────────────── per_chapter_source_chars ───────────────────────────

def test_per_chapter_source_chars_uses_budget_single_source():
    """容量只从 `chapter_budget.chars_for_seconds` 派生：不新造字/秒系数。"""
    floor = 1400
    expected_90 = max(floor, int(round(chapter_budget.chars_for_seconds(90))))
    expected_60 = max(floor, int(round(chapter_budget.chars_for_seconds(60))))

    assert chapter_quota.per_chapter_source_chars(90) == expected_90
    assert chapter_quota.per_chapter_source_chars(60) == expected_60


def test_per_chapter_source_chars_never_below_floor():
    """下限 1400：任何合法秒数得到的容量都不低于单章最低原料字数。"""
    floor = 1400
    for seconds in (60, 75, 90, 120, 180):
        assert chapter_quota.per_chapter_source_chars(seconds) >= floor


def test_per_chapter_source_chars_scales_with_seconds():
    """容量随秒数单调不减（换算真源等比，不另立系数）。"""
    assert chapter_quota.per_chapter_source_chars(120) \
        >= chapter_quota.per_chapter_source_chars(90) \
        >= chapter_quota.per_chapter_source_chars(60)


# ──────────────────────────────── allocate ──────────────────────────────────

def test_allocate_smart_derives_quota_from_capacity():
    """smart（无目标章数）：q[i] = clamp(round(chars_i / per_ep), 1, 10)。"""
    per_ep = chapter_quota.per_chapter_source_chars(90)
    chars = [per_ep * 1, per_ep * 3, per_ep * 30]
    quotas = chapter_quota.allocate(chars, target_seconds=90)

    assert quotas == [1, 3, 10]           # 1 取下限、30 被上限 10 截断
    assert all(chapter_quota.QUOTA_MIN <= q <= chapter_quota.QUOTA_MAX for q in quotas)


def test_allocate_smart_zero_chars_batch_still_gets_one_chapter():
    """chars_i 为 0 时取 1：配额不小于 1。"""
    per_ep = chapter_quota.per_chapter_source_chars(90)
    assert chapter_quota.allocate([0, per_ep * 3], target_seconds=90) == [1, 3]


def test_allocate_empty_input_returns_empty_without_raising():
    """空输入 → []；调用方据 len(batches)==0 自行报错，本函数不抛。"""
    assert chapter_quota.allocate([], target_seconds=90) == []
    assert chapter_quota.allocate([], target_seconds=90, target_chapters=12) == []


def test_allocate_custom_returns_exact_quotas():
    """custom 的标准形状：3 批等量原文、指定 12 章 → 每批 4 章。"""
    assert chapter_quota.allocate([10000, 10000, 10000], target_seconds=90,
                                  target_chapters=12) == [4, 4, 4]
    # 原文严重不均：后两批只能各拿 1 章，其余全部给大批。
    assert chapter_quota.allocate([5000, 5000, 20000], target_seconds=90,
                                  target_chapters=7) == [1, 1, 5]


@pytest.mark.parametrize("chars,target", [
    ([10000, 10000, 10000], 3),
    ([10000, 10000, 10000], 12),
    ([10000, 10000, 10000], 30),
    ([5000, 5000, 20000], 7),
    ([1, 100000], 2),
    ([5000, 6000, 7000], 12),
    ([1000, 2000, 3000, 4000], 9),
    ([0, 0, 0], 3),
    ([5000], 1),
    ([5000], 10),
])
def test_allocate_custom_sum_always_equals_target(chars, target):
    """custom 的核心保证：各批配额之和**恒等于**指定章数，且每项落在 1~10。"""
    quotas = chapter_quota.allocate(chars, target_seconds=90, target_chapters=target)
    assert len(quotas) == len(chars)
    assert sum(quotas) == target
    assert all(chapter_quota.QUOTA_MIN <= q <= chapter_quota.QUOTA_MAX for q in quotas)


def test_allocate_is_idempotent():
    """纯函数：同参必同结果（同一调用连着两次逐项相等）。"""
    first = chapter_quota.allocate([5000, 5000, 20000], target_seconds=90,
                                   target_chapters=7)
    second = chapter_quota.allocate([5000, 5000, 20000], target_seconds=90,
                                    target_chapters=7)
    assert first == second


def test_allocate_single_batch_boundaries_accept_1_and_10():
    """单批边界：1 章与 10 章合法；11 章超出单批上限 → ValueError。"""
    assert chapter_quota.allocate([5000], target_seconds=90, target_chapters=1) == [1]
    assert chapter_quota.allocate([5000], target_seconds=90, target_chapters=10) == [10]

    with pytest.raises(ValueError) as error:
        chapter_quota.allocate([5000], target_seconds=90, target_chapters=11)
    assert str(error.value) == "指定 11 章超出批次可承载上限（每批不超过 10 章，共 1 批）"


def test_allocate_custom_below_batch_count_raises_with_exact_message():
    """批数 > N：每批至少 1 章，凑不满即失败（文案逐字对应契约）。"""
    with pytest.raises(ValueError) as error:
        chapter_quota.allocate([5000, 5000, 5000], target_seconds=90,
                               target_chapters=2)
    assert str(error.value) == "指定 2 章少于批次数（共 3 批，每批至少 1 章）"


def test_allocate_custom_above_capacity_raises_with_exact_message():
    """N > 批数 × 10：超过批次可承载上限即失败（文案逐字对应契约）。"""
    with pytest.raises(ValueError) as error:
        chapter_quota.allocate([5000, 5000, 5000], target_seconds=90,
                               target_chapters=31)
    assert str(error.value) == "指定 31 章超出批次可承载上限（每批不超过 10 章，共 3 批）"


@pytest.mark.parametrize("bad_target", ["3", 2.5, 0, -1, True])
def test_allocate_custom_rejects_non_positive_integer_target(bad_target):
    """失败语义：非正整数（字符串 / 小数 / 0 / 负 / 布尔）一律 ValueError。"""
    with pytest.raises(ValueError) as error:
        chapter_quota.allocate([5000, 5000], target_seconds=90,
                               target_chapters=bad_target)
    assert str(error.value) == "章数必须是正整数"


# ──────────────────────────────── rebalance ─────────────────────────────────

def test_rebalance_smart_never_reruns():
    """smart 没有硬目标：恒 ok、不重跑、配额原样返回。"""
    result = chapter_quota.rebalance([3, 3, 3], [2, 5, 1])
    assert result == {"ok": True, "rerun": [], "quotas": [3, 3, 3], "error": ""}


def test_rebalance_no_diff_keeps_quotas_and_does_not_rerun():
    """diff == 0：不重跑，配额原样返回（幂等）。"""
    result = chapter_quota.rebalance([4, 4, 4], [4, 4, 4], target_chapters=12)
    assert result["ok"] is True
    assert result["rerun"] == []
    assert result["quotas"] == [4, 4, 4]
    assert result["error"] == ""
    # 再算一次结果不变。
    assert chapter_quota.rebalance([4, 4, 4], [4, 4, 4], target_chapters=12) == result


def test_rebalance_patches_last_batch_when_deficit_fits():
    """可补：最后一批少 1 章 → 只重跑最后一批，自洽到目标。

    自洽判据是「前批实际产出 + 最后一批新配额 == N」，不是「配额之和 == N」：
    最后一批的新配额由 `N - sum(actual[:-1])` 推出，前几批配额原地不动。
    """
    actual = [4, 4, 3]
    result = chapter_quota.rebalance([4, 4, 4], actual, target_chapters=12)
    assert result["ok"] is True
    assert result["rerun"] == [3]                       # 最后一批的 1 起索引
    assert result["quotas"][:2] == [4, 4]               # 前几批不动
    assert sum(actual[:-1]) + result["quotas"][-1] == 12
    assert result["error"] == ""


def test_rebalance_patches_last_batch_when_first_batch_is_short():
    """可补：首批少 1 章（最后一批按配额产满）→ 新配额仍由差额推出。"""
    actual = [3, 4, 4]
    result = chapter_quota.rebalance([4, 4, 4], actual, target_chapters=12)
    assert result["ok"] is True
    assert result["rerun"] == [3]
    assert result["quotas"][:2] == [4, 4]
    assert result["quotas"][-1] == 5
    assert sum(actual[:-1]) + result["quotas"][-1] == 12


def test_rebalance_surplus_is_absorbed_by_last_batch():
    """可补（产出多于目标）：最后一批新配额下调，自洽回到目标。"""
    actual = [4, 4, 6]
    result = chapter_quota.rebalance([4, 4, 4], actual, target_chapters=12)
    assert result["ok"] is True
    assert result["rerun"] == [3]
    assert result["quotas"][:2] == [4, 4]
    assert result["quotas"][-1] == 4
    assert sum(actual[:-1]) + result["quotas"][-1] == 12


def test_rebalance_fails_when_prefix_already_exceeds_batch_capacity():
    """不可补（前批已产出 20 章，还差 12 章 > 单批上限 10）：ok=False 且 quotas=None。"""
    result = chapter_quota.rebalance([10, 10, 10], [10, 10, 10], target_chapters=32)
    assert result["ok"] is False
    assert result["rerun"] == []
    assert result["quotas"] is None
    assert result["error"] == "指定 32 章，按批次最多只能产出 30 章"


def test_rebalance_fails_when_target_below_produced_prefix():
    """不可补（目标比前批已产出的还少）：最后一批已减到下限仍超出 → ok=False。"""
    result = chapter_quota.rebalance([4, 4, 4], [4, 4, 4], target_chapters=3)
    assert result["ok"] is False
    assert result["rerun"] == []
    assert result["quotas"] is None
    assert result["error"] == "指定 3 章，按批次最多只能产出 9 章"


def test_rebalance_without_batches_reports_failure():
    """失败语义：没有批次可重跑时不假装成功（不抛，返回 ok=False）。"""
    result = chapter_quota.rebalance([], [], target_chapters=3)
    assert result["ok"] is False
    assert result["rerun"] == []
    assert result["quotas"] is None
    assert result["error"] == "指定 3 章，按批次最多只能产出 0 章"


@pytest.mark.parametrize("bad_target", ["3", 2.5, 0, True])
def test_rebalance_rejects_non_positive_integer_target(bad_target):
    """失败语义：非正整数目标同样 ValueError，不进入差额计算。"""
    with pytest.raises(ValueError) as error:
        chapter_quota.rebalance([4, 4, 4], [4, 4, 4], target_chapters=bad_target)
    assert str(error.value) == "章数必须是正整数"