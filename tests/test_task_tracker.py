"""Focused regression coverage for the in-memory task ledger."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import task_tracker


def test_prune_retains_unresolved_tasks_over_capacity():
    original_max_tasks = task_tracker.MAX_TASKS
    try:
        task_tracker.reset()
        task_tracker.MAX_TASKS = 3

        needs_query = task_tracker.start("video", "上游待查询")
        task_tracker.finish(needs_query, status="needs_query")
        submitted = task_tracker.start("video", "上游已提交")
        task_tracker.finish(submitted, status="submitted")
        running = task_tracker.start("image", "仍在运行")
        overflow = task_tracker.start("image", "再次运行")

        tasks = {task["id"]: task["status"] for task in task_tracker.list_tasks(limit=999)["tasks"]}
        assert tasks == {
            needs_query: "needs_query",
            submitted: "submitted",
            running: "running",
            overflow: "running",
        }
    finally:
        task_tracker.MAX_TASKS = original_max_tasks
        task_tracker.reset()

def test_unconfigured_store_keeps_existing_in_memory_behaviour():
    """未配置台账时行为与改动前完全一致：纯内存、无落盘、编号从 1 开始。"""
    task_tracker.configure_store(None)
    task_tracker.reset()
    try:
        assert task_tracker.store_path() is None

        first = task_tracker.start("llm", "内存任务一")
        assert first == "T0001"
        assert task_tracker.start("image", "内存任务二") == "T0002"
        task_tracker.finish(first, note="完成")

        snap = task_tracker.list_tasks(limit=50)
        assert snap["running"] == 1
        assert snap["counts"]["done"] == 1
    finally:
        task_tracker.reset()
