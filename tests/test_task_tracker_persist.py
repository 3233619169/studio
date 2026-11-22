# -*- coding: utf-8 -*-
"""任务台账持久化（C-TASK-LEDGER@1）的本地验收测试。

覆盖施工图 T1 acceptance 8：
- 配置后 start/update/finish 追加完整快照；touch 不落盘；
- 模拟新进程加载：任务仍在、running 归一为 cancelled、编号续接不撞号；
- 坏行/坏文件跳过，不影响其余任务；
- clear_finished 持久化；写失败不抛异常；
- 未配置时 `store_path()` 为 None 且行为与内存版一致。
"""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import task_tracker  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_store():
    """每个用例都在干净的台账上跑，结束后关闭持久化并清空内存。"""
    task_tracker.configure_store(None)
    task_tracker.reset()
    yield
    task_tracker.configure_store(None)
    task_tracker.reset()


@pytest.fixture
def store(tmp_path):
    return str(tmp_path / "ledger" / "tasks.jsonl")


def _lines(store):
    if not os.path.isfile(store):
        return []
    with open(store, "r", encoding="utf-8") as stream:
        return [line for line in stream if line.strip()]


def _records(store):
    return [json.loads(line) for line in _lines(store)]


def _simulate_new_process(store):
    """关掉持久化 → 清空内存 → 重新加载，等价于换一个进程。"""
    task_tracker.configure_store(None)
    task_tracker.reset()
    return task_tracker.configure_store(store)


# ---------------------------------------------------------------------------
# 写入
# ---------------------------------------------------------------------------

def test_configure_missing_file_starts_empty(store):
    loaded = task_tracker.configure_store(store)
    assert loaded == 0
    assert task_tracker.store_path() == os.path.abspath(store)


def test_start_update_finish_append_snapshots(store):
    task_tracker.configure_store(store)
    task_id = task_tracker.start("llm", "剧本初稿", detail="d",
                                 model="fake-model",
                                 meta={"project": "古神塔", "ep": 7}, total=4)
    task_tracker.update(task_id, done=2, note="半程")
    task_tracker.finish(task_id, "done", note="完成")

    records = _records(store)
    assert len(records) == 3
    assert all(item["v"] == 1 for item in records)
    assert all(isinstance(item["saved_at"], float) for item in records)
    first = records[0]["task"]
    assert first["id"] == task_id
    assert first["status"] == "running"
    assert first["meta"]["project"] == "古神塔"
    # 派生字段不落盘
    assert "elapsed" not in first and "kind_label" not in first and "status_label" not in first
    assert records[-1]["task"]["status"] == "done"
    assert records[-1]["task"]["progress"] == 1.0


def test_touch_is_not_persisted(store):
    task_tracker.configure_store(store)
    task_id = task_tracker.start("llm", "流式调用",
                                 meta={"request_id": "rid-touch"})
    before = len(_lines(store))
    assert task_tracker.touch(task_id) is True
    assert task_tracker.touch_by_request("rid-touch") == 1
    assert len(_lines(store)) == before, "心跳不落盘"


def test_write_failure_never_raises(tmp_path):
    blocked = tmp_path / "blocked"
    blocked.write_text("不是目录", encoding="utf-8")
    store = str(blocked / "tasks.jsonl")

    task_tracker.configure_store(store)     # 加载/压缩失败只能内部吞掉
    task_id = task_tracker.start("llm", "写不进去")
    task_tracker.update(task_id, note="更新")
    task_tracker.finish(task_id)
    assert task_tracker.get_task(task_id)["status"] == "done"
    assert task_tracker.list_tasks()["counts"]["done"] == 1


# ---------------------------------------------------------------------------
# 加载
# ---------------------------------------------------------------------------

def test_new_process_loads_tasks_and_cancels_running(store):
    task_tracker.configure_store(store)
    done_id = task_tracker.start("llm", "已完成")
    task_tracker.finish(done_id, note="完成")
    running_id = task_tracker.start("image", "写到一半")
    task_tracker.update(running_id, note="进行到 2/5")

    loaded = _simulate_new_process(store)
    assert loaded == 2
    rows = {item["id"]: item for item in task_tracker.list_tasks(limit=500)["tasks"]}
    assert rows[done_id]["status"] == "done"
    assert rows[running_id]["status"] == "cancelled"
    assert rows[running_id]["note"] == task_tracker.RESTART_CANCEL_NOTE
    assert rows[running_id]["error"] == ""
    assert isinstance(rows[running_id]["finished_at"], float)
    assert task_tracker.list_tasks()["running"] == 0


def test_sequence_continues_without_collision(store):
    task_tracker.configure_store(store)
    first = task_tracker.start("llm", "旧任务一")
    second = task_tracker.start("image", "旧任务二")
    task_tracker.finish(first)
    task_tracker.finish(second)

    _simulate_new_process(store)
    fresh = task_tracker.start("llm", "新进程任务")
    assert fresh not in (first, second)
    assert int(fresh[1:]) > max(int(first[1:]), int(second[1:]))


def test_bad_lines_are_skipped(store):
    task_tracker.configure_store(store)
    keep = task_tracker.start("llm", "合法任务")
    task_tracker.finish(keep)
    with open(store, "a", encoding="utf-8") as stream:
        stream.write("这一行不是 JSON\n")
        stream.write(json.dumps({"v": 1, "task": {"title": "缺 id"}}) + "\n")
        stream.write(json.dumps({"v": 1}) + "\n")
        stream.write(json.dumps(["不是对象"]) + "\n")

    loaded = _simulate_new_process(store)
    assert loaded == 1
    rows = task_tracker.list_tasks(limit=500)["tasks"]
    assert [item["id"] for item in rows] == [keep]


def test_same_id_last_line_wins(store):
    task_tracker.configure_store(store)
    task_id = task_tracker.start("llm", "同一任务")
    _simulate_new_process(store)                    # 启动时压缩一次
    with open(store, "a", encoding="utf-8") as stream:
        for status in ("error", "done"):
            stream.write(json.dumps({
                "v": 1, "saved_at": 1.0,
                "task": {"id": task_id, "kind": "llm", "title": "同一任务",
                         "status": status, "started_at": 1.0},
            }, ensure_ascii=False) + "\n")

    _simulate_new_process(store)
    assert task_tracker.get_task(task_id)["status"] == "done"


def test_load_respects_max_tasks_prune(store, monkeypatch):
    monkeypatch.setattr(task_tracker, "MAX_TASKS", 3)
    task_tracker.configure_store(store)
    ids = [task_tracker.start("image", "任务%d" % index) for index in range(6)]
    for task_id in ids:
        task_tracker.finish(task_id)

    # 内存里已经是 3 条，加载时按同一语义收敛
    _simulate_new_process(store)
    rows = task_tracker.list_tasks(limit=500)["tasks"]
    assert {item["id"] for item in rows} == set(ids[-3:]), rows


# ---------------------------------------------------------------------------
# 清空与关闭
# ---------------------------------------------------------------------------

def test_clear_finished_is_persisted(store):
    task_tracker.configure_store(store)
    done_id = task_tracker.start("llm", "已完成")
    task_tracker.finish(done_id)
    running_id = task_tracker.start("image", "仍在跑")

    assert task_tracker.clear_finished() == 1
    _simulate_new_process(store)
    rows = task_tracker.list_tasks(limit=500)["tasks"]
    assert [item["id"] for item in rows] == [running_id]
    assert rows[0]["status"] == "cancelled", "重启后进行中任务按中断处理"


def test_configure_none_disables_writes(store):
    task_tracker.configure_store(store)
    first = task_tracker.start("llm", "写入一条")
    task_tracker.finish(first)
    written = len(_lines(store))

    task_tracker.configure_store(None)
    assert task_tracker.store_path() is None
    task_tracker.start("llm", "关闭后不再落盘")
    task_tracker.finish(task_tracker.start("image", "再次运行"))
    assert len(_lines(store)) == written


def test_unconfigured_behaviour_is_unchanged():
    assert task_tracker.store_path() is None
    task_id = task_tracker.start("llm", "纯内存任务")
    assert task_tracker.get_task(task_id)["status"] == "running"
    task_tracker.finish(task_id, note="完成")
    snap = task_tracker.list_tasks()
    assert snap["counts"]["done"] == 1
    assert snap["running"] == 0

# ---------------------------------------------------------------------------
# D4：坏 finished_at 不得让任务中心读取崩溃
# ---------------------------------------------------------------------------

def test_bad_finished_at_in_ledger_does_not_break_list_tasks(store):
    task_tracker.configure_store(store)
    task_id = task_tracker.start("llm", "坏时间字段")
    task_tracker.finish(task_id, note="完成")
    # 追加一行同 id 的快照：finished_at 是字符串
    with open(store, "a", encoding="utf-8") as stream:
        stream.write(json.dumps({
            "v": 1, "saved_at": 1.0,
            "task": {"id": task_id, "kind": "llm", "title": "坏时间字段",
                     "status": "done", "started_at": 1.0,
                     "finished_at": "不是数字"},
        }, ensure_ascii=False) + "\n")

    loaded = _simulate_new_process(store)
    assert loaded == 1
    snap = task_tracker.list_tasks(limit=50)      # 不得抛
    row = snap["tasks"][0]
    assert row["id"] == task_id
    assert row["finished_at"] is None, row
    assert isinstance(row["elapsed"], float) and row["elapsed"] >= 0


def test_bad_finished_at_in_memory_does_not_break_serialize(store):
    task_tracker.configure_store(store)
    task_id = task_tracker.start("image", "内存坏值")
    task_tracker._TASKS[task_id]["finished_at"] = "坏值"
    task_tracker._TASKS[task_id]["started_at"] = "也坏"
    snap = task_tracker.list_tasks(limit=50)      # 不得抛
    row = snap["tasks"][0]
    assert row["elapsed"] >= 0
    assert task_tracker.get_task(task_id)["elapsed"] >= 0