# -*- coding: utf-8 -*-
"""费用聚合：按 run_id 全量统计（不能被列表接口的 200 条窗口截断）。

不改返回语义：无记录 → None；有记录 → 四舍五入两位小数。
"""

import os
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import pipeline_run  # noqa: E402
import task_tracker  # noqa: E402


@pytest.fixture()
def project():
    with tempfile.TemporaryDirectory(prefix="cost-agg-test-") as root:
        work = os.path.join(root, "projects", "demo")
        os.makedirs(work, exist_ok=True)
        yield work


@pytest.fixture(autouse=True)
def clean_tasks():
    task_tracker.reset()
    try:
        yield
    finally:
        task_tracker.reset()


def _start(project, ep=1):
    result = pipeline_run.start(project, ep, "K03")
    assert result["ok"]
    return result["run"]


def _record_paid(run_id, amount, title="付费出图"):
    tid = task_tracker.start("image", title, meta={"run_id": run_id, "cost_cny": amount})
    task_tracker.finish(tid, status="done")
    return tid


def test_ledger_cost_counts_beyond_default_list_window(project):
    """260 笔同 run 的账：老实现只读 200 条，会漏掉最早的 60 笔。"""
    run = _start(project)
    for _ in range(260):
        _record_paid(run.id, 0.015)

    assert task_tracker.list_tasks(limit=200, run_id=run.id)["tasks"] and len(
        task_tracker.list_tasks(limit=200, run_id=run.id)["tasks"]) == 200
    full = task_tracker.list_tasks(limit=None, run_id=run.id)["tasks"]
    assert len(full) == 260, "limit=None 必须是全量"

    assert pipeline_run.public_run(run)["cost"]["used"] == pytest.approx(3.90)


def test_ledger_cost_still_isolated_by_run(project):
    """全量口径不能把别的 run 或无归属任务算进来。"""
    run = _start(project, ep=1)
    other = _start(project, ep=2)
    _record_paid(run.id, 0.25)
    _record_paid(other.id, 9.9)
    _record_paid("", 5.0)

    assert pipeline_run.public_run(run)["cost"]["used"] == pytest.approx(0.25)
    assert pipeline_run.public_run(other)["cost"]["used"] == pytest.approx(9.9)


def test_ledger_cost_rounds_to_two_decimals(project):
    run = _start(project)
    _record_paid(run.id, 0.004)
    _record_paid(run.id, 0.004)
    _record_paid(run.id, 0.004)

    assert pipeline_run.public_run(run)["cost"]["used"] == pytest.approx(0.01)


def test_ledger_cost_none_without_records(project):
    run = _start(project)
    assert pipeline_run.public_run(run)["cost"]["used"] is None


def test_list_tasks_limit_semantics_unchanged():
    """默认 200 条窗口仍生效；run_id 过滤只影响筛选，不改变排序与 counts。"""
    for i in range(230):
        tid = task_tracker.start("image", "t%d" % i)
        task_tracker.finish(tid)

    assert len(task_tracker.list_tasks()["tasks"]) == 200
    assert len(task_tracker.list_tasks(limit=10)["tasks"]) == 10
    assert len(task_tracker.list_tasks(limit=None)["tasks"]) == 230