# -*- coding: utf-8 -*-
"""run 级预算预占（预占→执行→对账）：run_spend 聚合口径 + gate 402 拒付。

判据：
- settled = 终态任务实际金额（cost_cny / usage×单价）；running_est 只算在途
  能估算的部分；不猜钱（缺单价 = 0）；
- 闸门只对显式 limit_cny 生效；没设预算 ≠ 预算为零；
- 台账 MAX_TASKS 淘汰导致聚合回退时，用 run.budget.spent_cny 单调值兜底；
- 超限 402 一次都不扣（预算检查在确认令牌消费之前）。
"""

import os
import sys
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import pipeline_run  # noqa: E402
import studio_server  # noqa: E402
import task_tracker  # noqa: E402

RUN_ID = "run_20260101_000000_abcdef"
PRICING = {
    "llm_input_per_1k_tokens": 0.002,
    "llm_output_per_1k_tokens": 0.008,
    "image_per_piece": 0.5,
}


@pytest.fixture(autouse=True)
def _clean_ledger():
    task_tracker.reset()
    yield
    task_tracker.reset()


def _seed_settled_run(monkeypatch):
    monkeypatch.setattr(task_tracker, "pricing_table", lambda: dict(PRICING))
    llm_task = task_tracker.start("llm", "剧本", meta={"run_id": RUN_ID})
    task_tracker.finish(llm_task, meta={"prompt_tokens": 1000, "completion_tokens": 1000})
    image_task = task_tracker.start("image", "出图", meta={"run_id": RUN_ID})
    task_tracker.finish(image_task, meta={"count": 1})


def test_run_spend_settled_and_running_est(monkeypatch):
    _seed_settled_run(monkeypatch)
    running = task_tracker.start("image", "在途出图", meta={"run_id": RUN_ID, "count": 2})
    spend = task_tracker.run_spend(RUN_ID)
    # settled = (1000×0.002 + 1000×0.008)/1000 + 1×0.5 = 0.01 + 0.5 = 0.51
    assert spend["settled_cny"] == pytest.approx(0.51, abs=1e-6)
    assert spend["running_est_cny"] == pytest.approx(1.0, abs=1e-6)
    assert spend["tasks"] == 3
    task_tracker.fail(running, "中断")


def test_run_spend_missing_pricing_does_not_guess(monkeypatch):
    # 任务从头到尾没配过单价：cost_cny 不会写入，run_spend 也不许按猜的算钱。
    monkeypatch.setattr(task_tracker, "pricing_table", lambda: {})
    llm_task = task_tracker.start("llm", "剧本", meta={"run_id": RUN_ID})
    task_tracker.finish(llm_task, meta={"prompt_tokens": 1000, "completion_tokens": 1000})
    spend = task_tracker.run_spend(RUN_ID)
    assert spend["settled_cny"] == 0.0, "没配单价就不算钱，不猜"
    assert spend["tasks"] == 1


def test_run_spend_ignores_other_runs_and_empty_id(monkeypatch):
    _seed_settled_run(monkeypatch)
    other = task_tracker.start("llm", "别的 run", meta={"run_id": "run_other"})
    task_tracker.finish(other, meta={"prompt_tokens": 100000, "completion_tokens": 100000})
    spend = task_tracker.run_spend(RUN_ID)
    assert spend["tasks"] == 2, "只归集本 run 的任务"
    assert task_tracker.run_spend("")["tasks"] == 0
    assert task_tracker.run_spend(None)["tasks"] == 0


def test_run_spend_unfinished_tasks_excluded(monkeypatch):
    _seed_settled_run(monkeypatch)
    task_tracker.start("llm", "失败任务", meta={"run_id": RUN_ID})
    failed = task_tracker.start("llm", "失败任务2", meta={"run_id": RUN_ID})
    task_tracker.fail(failed, "boom")
    spend = task_tracker.run_spend(RUN_ID)
    assert spend["settled_cny"] == pytest.approx(0.51, abs=1e-6), \
        "失败/未完成任务不计入已花费"


def test_run_spend_counts_unsettled_from_abandoned_attempts(monkeypatch):
    """失败任务带未结用量（超时重试丢弃的尝试）：单独成桶进预算口径。"""
    monkeypatch.setattr(task_tracker, "pricing_table", lambda: dict(PRICING))
    doomed = task_tracker.start("llm", "超时重试后仍失败", meta={"run_id": RUN_ID})
    task_tracker.finish(doomed, status="error", meta={
        "unsettled_prompt_tokens": 2000, "unsettled_completion_tokens": 500})
    spend = task_tracker.run_spend(RUN_ID)
    # 未结 = (2000×0.002 + 500×0.008)/1000 = 0.004 + 0.004 = 0.008
    assert spend["unsettled_est_cny"] == pytest.approx(0.008, abs=1e-6), \
        "被丢弃尝试的已知用量不许从账上凭空消失"
    assert spend["settled_cny"] == 0.0, "未结不冒充实付"


def test_run_spend_counts_cancelled_partial_usage(monkeypatch):
    """取消任务带部分用量（中断前已收到）：按未结估算，不进 settled。"""
    monkeypatch.setattr(task_tracker, "pricing_table", lambda: dict(PRICING))
    cancelled = task_tracker.start("llm", "看门狗判死", meta={"run_id": RUN_ID})
    task_tracker.finish(cancelled, status="cancelled",
                        meta={"prompt_tokens": 1000, "completion_tokens": 1000})
    spend = task_tracker.run_spend(RUN_ID)
    assert spend["unsettled_est_cny"] == pytest.approx(0.01, abs=1e-6), \
        "中断任务已收到的用量按未结估算"
    assert spend["settled_cny"] == 0.0


def test_estimate_cost_merges_settled_and_unsettled_tokens(monkeypatch):
    monkeypatch.setattr(task_tracker, "pricing_table", lambda: dict(PRICING))
    meta = {"prompt_tokens": 1000, "completion_tokens": 1000,
            "unsettled_prompt_tokens": 1000, "unsettled_completion_tokens": 0}
    cost = task_tracker.estimate_cost("llm", meta, task_tracker.pricing_table())
    # (1000+1000)×0.002/1000 + 1000×0.008/1000 = 0.004 + 0.008 = 0.012
    assert cost == pytest.approx(0.012, abs=1e-6), "重试成功任务 = 首选尝试 + 被丢弃尝试"


def _patch_find_run(monkeypatch, budget):
    run = SimpleNamespace(budget=budget)
    monkeypatch.setattr(pipeline_run, "find_run", lambda rid, root=None: ("proj", run))


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_deny_over_budget_blocks_when_over_limit(monkeypatch):
    _seed_settled_run(monkeypatch)
    _patch_find_run(monkeypatch, {"limit_cny": 1.0, "spent_cny": 0.0})
    denial = studio_server._deny_over_budget(
        RUN_ID, {"estimated_cny": 0.5})
    assert denial is not None, "已花 0.51 + 本单 0.5 > 上限 1.0 → 拒付"
    assert denial["budget"]["spent_cny"] == pytest.approx(0.51, abs=0.01)
    assert denial["budget"]["limit_cny"] == 1.0
    assert "预算闸门" in denial["error"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_deny_over_budget_allows_under_limit(monkeypatch):
    _seed_settled_run(monkeypatch)
    _patch_find_run(monkeypatch, {"limit_cny": 5.0, "spent_cny": 0.0})
    assert studio_server._deny_over_budget(
        RUN_ID, {"estimated_cny": 0.5}) is None


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_deny_over_budget_uses_monotonic_spent_floor(monkeypatch):
    """台账被 MAX_TASKS 淘汰后聚合回退：单调 spent_cny 必须兜底。"""
    _seed_settled_run(monkeypatch)
    monkeypatch.setattr(task_tracker, "run_spend", lambda rid: {
        "run_id": rid, "settled_cny": 0.0, "running_est_cny": 0.0, "tasks": 0})
    _patch_find_run(monkeypatch, {"limit_cny": 1.0, "spent_cny": 0.9})
    denial = studio_server._deny_over_budget(RUN_ID, {"estimated_cny": 0.5})
    assert denial is not None, "聚合 0 + 单调 0.9 + 0.5 > 1.0 → 仍要拒付"


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_deny_over_budget_includes_unsettled_est(monkeypatch):
    """未结账（error/cancelled 按已知用量估算）不进预算口径 = 预算系统性偏松。"""
    _seed_settled_run(monkeypatch)
    doomed = task_tracker.start("llm", "超时重试后仍失败", meta={"run_id": RUN_ID})
    task_tracker.finish(doomed, status="error", meta={
        "unsettled_prompt_tokens": 5000, "unsettled_completion_tokens": 5000})
    # settled 0.51 + unsettled 0.05 = 0.56；本单 0.5 → 1.06 > 1.0 拒付。
    _patch_find_run(monkeypatch, {"limit_cny": 1.0, "spent_cny": 0.0})
    denial = studio_server._deny_over_budget(RUN_ID, {"estimated_cny": 0.5})
    assert denial is not None, "漏算未结账就会放行这单超支"
    assert denial["budget"]["spent_cny"] == pytest.approx(0.56, abs=0.01)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_deny_over_budget_requires_explicit_limit(monkeypatch):
    _seed_settled_run(monkeypatch)
    # 没设 limit：放行（「没设预算」≠「预算为零」）。
    _patch_find_run(monkeypatch, {"spent_cny": 0.9})
    assert studio_server._deny_over_budget(RUN_ID, {"estimated_cny": 0.5}) is None
    # limit ≤ 0 同样放行。
    _patch_find_run(monkeypatch, {"limit_cny": 0, "spent_cny": 0.9})
    assert studio_server._deny_over_budget(RUN_ID, {"estimated_cny": 0.5}) is None


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_deny_over_budget_unknown_run_passes(monkeypatch):
    def _boom(rid, root=None):
        raise pipeline_run.PipelineError("no such run")

    monkeypatch.setattr(pipeline_run, "find_run", _boom)
    assert studio_server._deny_over_budget(RUN_ID, {"estimated_cny": 9.9}) is None, \
        "run_id 查不到对应 run（手动操作/已清理）视为无预算约束"
    assert studio_server._deny_over_budget("", {"estimated_cny": 9.9}) is None


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_deny_over_budget_zero_estimate_still_checks_spent(monkeypatch):
    _seed_settled_run(monkeypatch)
    _patch_find_run(monkeypatch, {"limit_cny": 0.5, "spent_cny": 0.0})
    denial = studio_server._deny_over_budget(RUN_ID, {})
    assert denial is not None, "本单估不出来也拦不住已花费本身超限"
