# -*- coding: utf-8 -*-
"""批次集数配额 `scripts/episode_quota.py`（契约 `C-EPISODE-QUOTA@1`）的验收测试。

测的是「指定 N 集就一定产出 N 集」这条链的地基：
- `per_episode_source_chars` 是单集容量**唯一入口**，下限 1400、非法秒数按 90；
- `allocate` 在 smart 下按容量推导、在 custom 下保证 `sum == N` 且每批 1~10；
- 目标集数超出「批次数 × 上限/下限」时**抛 ValueError，文案逐字**（不静默凑数）；
- `rebalance` 只重跑最后一批，补不齐时 `ok=False`（调用方据此失败，不落盘）。

纯函数：无 IO、无模型调用，全部为确定性断言。
"""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import episode_budget  # noqa: E402
import episode_plan  # noqa: E402
import episode_quota  # noqa: E402
import prompt_rules  # noqa: E402


# ─────────────────────────── per_episode_source_chars ───────────────────────

def test_per_episode_source_chars_uses_budget_single_source():
    """容量只从 `episode_budget.chars_for_seconds` 派生：不新造字/秒系数。"""
    expected_90 = int(round(episode_budget.chars_for_seconds(90)["source_chars"]))
    expected_60 = int(round(episode_budget.chars_for_seconds(60)["source_chars"]))

    assert episode_quota.per_episode_source_chars(90) == expected_90
    assert episode_quota.per_episode_source_chars(60) == expected_60
    # 90 秒是默认单集时长（C-DURATION@1），60 秒是最短合法时长。
    assert expected_90 == 3645
    assert expected_60 == 2430


def test_per_episode_source_chars_never_below_min_source_chars():
    """下限 1400：任何合法秒数得到的容量都不低于 `episode_plan.MIN_SOURCE_CHARS`。"""
    floor = int(episode_plan.MIN_SOURCE_CHARS)
    assert floor == 1400
    for seconds in (60, 61, 75, 90, 120, 180):
        assert episode_quota.per_episode_source_chars(seconds) >= floor
    # 归一后最小合法时长（60 秒）就已经高于下限，说明下限是防御而不是常规路径。
    assert episode_quota.per_episode_source_chars(60) >= floor


@pytest.mark.parametrize("bad", [None, "", "abc", 0, -5, True, False])
def test_per_episode_source_chars_falls_back_to_default_90(bad):
    """非法秒数按默认 90 处理（永不抛异常），与显式 90 秒同值。"""
    assert episode_quota.per_episode_source_chars(bad) == \
        episode_quota.per_episode_source_chars(90)


def test_per_episode_source_chars_clamps_out_of_range_seconds():
    """越界秒数夹到 60~180，不会因为脏值算出离谱容量。"""
    assert episode_quota.per_episode_source_chars(10) == \
        episode_quota.per_episode_source_chars(60)
    assert episode_quota.per_episode_source_chars(9999) == \
        episode_quota.per_episode_source_chars(180)


# ──────────────────────────────── allocate ──────────────────────────────────

def test_allocate_smart_derives_quota_from_capacity():
    """smart（无目标集数）：q[i] = clamp(round(chars_i / per_ep), 1, 10)。"""
    per_ep = episode_quota.per_episode_source_chars(90)
    chars = [per_ep * 1, per_ep * 3, per_ep * 30]
    quotas = episode_quota.allocate(chars, target_seconds=90)

    assert quotas == [1, 3, 10]           # 1 取下限、30 被上限 10 截断
    assert all(episode_quota.QUOTA_MIN <= q <= episode_quota.QUOTA_MAX for q in quotas)


def test_allocate_smart_zero_chars_batch_still_gets_one_episode():
    """chars_i 为 0 时取 1：配额不小于 1，空集交给 count_invariants 报错。"""
    assert episode_quota.allocate([0, 10000], target_seconds=90) == [1, 3]


def test_allocate_empty_input_returns_empty_without_raising():
    """空输入 → []；调用方据 len(batches)==0 自行报错，本函数不抛。"""
    assert episode_quota.allocate([], target_seconds=90) == []
    assert episode_quota.allocate([], target_seconds=90, target_episodes=12) == []


def test_allocate_custom_returns_exact_quotas():
    """custom 的标准形状：3 批等量原文、指定 12 集 → 每批 4 集。"""
    assert episode_quota.allocate([10000, 10000, 10000], target_seconds=90,
                                  target_episodes=12) == [4, 4, 4]
    # 原文严重不均：后两批只能各拿 1 集，其余全部给大章。
    assert episode_quota.allocate([5000, 5000, 20000], target_seconds=90,
                                  target_episodes=7) == [1, 1, 5]


@pytest.mark.parametrize("chars,target", [
    ([10000, 10000, 10000], 3),
    ([10000, 10000, 10000], 12),
    ([10000, 10000, 10000], 30),
    ([5000, 5000, 20000], 7),
    ([1, 100000], 2),
    ([5000, 6000, 7000], 12),
    ([2430, 2430, 2430, 2430], 40),
    ([1000, 2000, 3000, 4000], 9),
    ([0, 0, 0], 3),
    ([5000], 1),
    ([5000], 10),
])
def test_allocate_custom_sum_always_equals_target(chars, target):
    """custom 的核心保证：各批配额之和**恒等于**指定集数，且每项落在 1~10。"""
    quotas = episode_quota.allocate(chars, target_seconds=90, target_episodes=target)
    assert len(quotas) == len(chars)
    assert sum(quotas) == target
    assert all(episode_quota.QUOTA_MIN <= q <= episode_quota.QUOTA_MAX for q in quotas)


def test_allocate_is_idempotent():
    """纯函数：同参必同结果（同一调用连着两次逐项相等）。"""
    first = episode_quota.allocate([5000, 5000, 20000], target_seconds=90,
                                   target_episodes=7)
    second = episode_quota.allocate([5000, 5000, 20000], target_seconds=90,
                                    target_episodes=7)
    assert first == second


def test_allocate_single_batch_boundaries_accept_1_and_10():
    """单批边界：1 集与 10 集合法；11 集超出单批上限 → ValueError。"""
    assert episode_quota.allocate([5000], target_seconds=90, target_episodes=1) == [1]
    assert episode_quota.allocate([5000], target_seconds=90, target_episodes=10) == [10]

    with pytest.raises(ValueError) as error:
        episode_quota.allocate([5000], target_seconds=90, target_episodes=11)
    assert str(error.value) == "指定 11 集超出批次可承载上限（每批不超过 10 集，共 1 批）"


def test_allocate_custom_below_batch_count_raises_with_exact_message():
    """批数 > N：每批至少 1 集，凑不满即失败（文案逐字对应契约）。"""
    with pytest.raises(ValueError) as error:
        episode_quota.allocate([5000, 5000, 5000], target_seconds=90,
                               target_episodes=2)
    assert str(error.value) == "指定 2 集少于批次数（共 3 批，每批至少 1 集）"


def test_allocate_custom_above_capacity_raises_with_exact_message():
    """N > 批数 × 10：超过批次可承载上限即失败（文案逐字对应契约）。"""
    with pytest.raises(ValueError) as error:
        episode_quota.allocate([5000, 5000, 5000], target_seconds=90,
                               target_episodes=31)
    assert str(error.value) == "指定 31 集超出批次可承载上限（每批不超过 10 集，共 3 批）"


@pytest.mark.parametrize("bad_target", ["3", 2.5, 0, -1, True])
def test_allocate_custom_rejects_non_positive_integer_target(bad_target):
    """失败语义：非正整数（字符串 / 小数 / 0 / 负 / 布尔）一律 ValueError。"""
    with pytest.raises(ValueError) as error:
        episode_quota.allocate([5000, 5000], target_seconds=90,
                               target_episodes=bad_target)
    assert str(error.value) == "集数必须是正整数"


# ──────────────────────────────── rebalance ─────────────────────────────────

def test_rebalance_smart_never_reruns():
    """smart 没有硬目标：恒 ok、不重跑、配额原样返回。"""
    result = episode_quota.rebalance([3, 3, 3], [2, 5, 1])
    assert result == {"ok": True, "rerun": [], "quotas": [3, 3, 3], "error": ""}


def test_rebalance_no_diff_keeps_quotas_and_does_not_rerun():
    """diff == 0：不重跑，配额原样返回（幂等）。"""
    result = episode_quota.rebalance([4, 4, 4], [4, 4, 4], target_episodes=12)
    assert result["ok"] is True
    assert result["rerun"] == []
    assert result["quotas"] == [4, 4, 4]
    assert result["error"] == ""
    # 再算一次结果不变。
    assert episode_quota.rebalance([4, 4, 4], [4, 4, 4], target_episodes=12) == result


def test_rebalance_patches_last_batch_when_deficit_fits():
    """可补（§1.3 示例 1 的构造）：最后一批少 1 集 → 只重跑最后一批，自洽到目标。

    自洽判据是「前批实际产出 + 最后一批新配额 == N」，不是「配额之和 == N」：
    最后一批的新配额由 `N - sum(actual[:-1])` 推出，前几批配额原地不动。
    """
    actual = [4, 4, 3]
    result = episode_quota.rebalance([4, 4, 4], actual, target_episodes=12)
    assert result["ok"] is True
    assert result["rerun"] == [3]                       # 最后一批的 1 起索引
    assert result["quotas"][:2] == [4, 4]               # 前几批不动
    assert sum(actual[:-1]) + result["quotas"][-1] == 12
    assert result["error"] == ""


def test_rebalance_patches_last_batch_when_first_batch_is_short():
    """可补：首批少 1 集（最后一批按配额产满）→ 新配额仍由差额推出。

    注意判据是「前批**实际**产出 + 最后一批新配额 == N」，不是「配额之和 == N」：
    第 1 批实际只产 3（配额 4），它的缺口已由前缀实际数吸收，不该让最后一批再补。
    """
    actual = [3, 4, 4]
    result = episode_quota.rebalance([4, 4, 4], actual, target_episodes=12)
    assert result["ok"] is True
    assert result["rerun"] == [3]
    assert result["quotas"][:2] == [4, 4]
    assert result["quotas"][-1] == 5
    assert sum(actual[:-1]) + result["quotas"][-1] == 12


def test_rebalance_surplus_is_absorbed_by_last_batch():
    """可补（产出多于目标）：最后一批新配额下调，自洽回到目标。"""
    actual = [4, 4, 6]
    result = episode_quota.rebalance([4, 4, 4], actual, target_episodes=12)
    assert result["ok"] is True
    assert result["rerun"] == [3]
    assert result["quotas"][:2] == [4, 4]
    assert result["quotas"][-1] == 4
    assert sum(actual[:-1]) + result["quotas"][-1] == 12


def test_rebalance_fails_when_prefix_already_exceeds_batch_capacity():
    """不可补（前批已产出 20 集，还差 12 集 > 单批上限 10）：ok=False 且 quotas=None。

    `quotas` 为 None（而不是半成品列表）是失败语义的一部分：调用方拿不到可落盘的
    配额，只能任务失败——绝不按一个凑不齐的配额再跑一轮。
    """
    result = episode_quota.rebalance([10, 10, 10], [10, 10, 10], target_episodes=32)
    assert result["ok"] is False
    assert result["rerun"] == []
    assert result["quotas"] is None
    assert result["error"] == "指定 32 集，按批次最多只能产出 30 集"


def test_rebalance_fails_when_target_below_produced_prefix():
    """不可补（目标比前批已产出的还少）：最后一批已减到下限仍超出 → ok=False。"""
    result = episode_quota.rebalance([4, 4, 4], [4, 4, 4], target_episodes=3)
    assert result["ok"] is False
    assert result["rerun"] == []
    assert result["quotas"] is None
    assert result["error"] == "指定 3 集，按批次最多只能产出 9 集"


def test_rebalance_without_batches_reports_failure():
    """失败语义：没有批次可重跑时不假装成功（不抛，返回 ok=False）。"""
    result = episode_quota.rebalance([], [], target_episodes=3)
    assert result["ok"] is False
    assert result["rerun"] == []
    assert result["quotas"] is None
    assert result["error"] == "指定 3 集，按批次最多只能产出 0 集"


@pytest.mark.parametrize("bad_target", ["3", 2.5, 0, True])
def test_rebalance_rejects_non_positive_integer_target(bad_target):
    """失败语义：非正整数目标同样 ValueError，不进入差额计算。"""
    with pytest.raises(ValueError) as error:
        episode_quota.rebalance([4, 4, 4], [4, 4, 4], target_episodes=bad_target)
    assert str(error.value) == "集数必须是正整数"

# ─────────────────────── 提示词里的「本批集数配额」说明 ────────────────────
#
# R2-F2a：配额算得对，提示词不等于说对了。最后一批若仍输出「本批之后还有
# 0 批共 0 集」，数字没错但纯冗余，会把真正的收尾要求淹掉——这条保护它不再出现。
# 反向保护同时存在：非最后一批必须保留「之后还有」，否则删冗余时会把有用信息
# 一起删掉。

def test_quota_note_last_batch_has_no_redundant_remaining_sentence():
    """is_last=True：没有「本批之后还有…」半句，但仍说清集数与收尾要求。"""
    note = prompt_rules.episode_plan_quota_note(4, 3, 3, True, 4)

    assert "本批之后还有" not in note
    assert "恰好 4 集" in note
    assert "最后一批" in note

    # 同一组参数只翻转 is_last：冗余半句确实来自这个分支（不是字符串巧合）。
    same_but_open = prompt_rules.episode_plan_quota_note(4, 3, 3, False, 4)
    assert "本批之后还有 0 批共 0 集" in same_but_open
    assert "恰好 4 集" in same_but_open


def test_quota_note_non_last_batch_states_remaining():
    """is_last=False：必须报出「之后还有几批共几集」，且不带收尾半句。"""
    note = prompt_rules.episode_plan_quota_note(4, 1, 3, False, 12)

    assert "本批之后还有 2 批共 8 集" in note
    assert "恰好 4 集" in note
    assert "这是最后一批" not in note