# -*- coding: utf-8 -*-
"""运行记录内核（C-RUN-LOG@1）的本地验收测试。

覆盖施工图 T1 acceptance 1~6：
1. 落盘布局、事件字段、sequence、`finish` 幂等；
2. `latest_run` 选最新、`after` 过滤、无记录为 None、损坏行/元信息跳过；
3. 保留策略：最新 done + 最新未成功；其它集/链路不受影响；幂等；running 不删；
4. 截断：超条数 / 超单条字节 / 超总字节；生命周期事件仍可写；元信息正常收尾；
5. 写入失败不抛异常，不改变 `finish` 结果；
6. `recover_running` 把遗留 running 改为 interrupted 并按未成功保留。

全程使用临时目录，零网络、零真实模型调用。
"""


import json
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import run_log  # noqa: E402


@pytest.fixture
def project(tmp_path):
    path = tmp_path / "drama"
    path.mkdir()
    return str(path)


def _write(project, ep, kind, *, status="done", events=(),
           label="", note="", model="fake-model", request_id=""):
    """跑完一次完整记录（emit → finish → close），返回 run_id。"""
    writer = run_log.start_run(project, ep, kind, label=label,
                               model=model, request_id=request_id)
    for event, data in events:
        writer.emit(event, data)
    writer.finish(status, note)
    writer.close()
    return writer.run_id


def _read_events(project, ep, kind, run_id):
    path = os.path.join(run_log.log_root(project), "ep-%03d" % ep, kind,
                        run_id + ".jsonl")
    with open(path, "r", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


# ---------------------------------------------------------------------------
# 1. 落盘布局、字段、顺序、幂等
# ---------------------------------------------------------------------------

def test_run_files_layout_and_event_fields(project):
    writer = run_log.start_run(project, 7, "script_draft", label="写剧本",
                               model="deepseek-test", request_id="rid-7")
    assert re.match(r"^\d{8}T\d{6}Z-[0-9a-f]{8}$", writer.run_id), writer.run_id
    writer.emit("request_started", {"stage": "script_draft", "label": "写剧本"})
    writer.emit("thinking", {"stage": "script_draft", "text": "先想一下"})
    writer.emit("log", {"stage": "script_draft", "kind": "llm_output", "text": "正文"})
    writer.finish("done")
    writer.finish("failed", "重复调用应当被忽略")
    writer.close()

    run_id = writer.run_id
    meta_path = os.path.join(run_log.log_root(project), "ep-007", "script_draft",
                             run_id + ".json")
    events_path = meta_path[:-5] + ".jsonl"
    assert os.path.isfile(meta_path) and os.path.isfile(events_path)

    with open(meta_path, "r", encoding="utf-8") as stream:
        meta = json.load(stream)
    assert meta["version"] == 1
    assert meta["run_id"] == run_id
    assert meta["kind"] == "script_draft"
    assert meta["ep"] == 7
    assert meta["project"] == os.path.basename(project)
    assert meta["label"] == "写剧本"
    assert meta["model"] == "deepseek-test"
    assert meta["request_id"] == "rid-7"
    assert meta["status"] == "done", "重复 finish 不得改写首次结果"
    assert isinstance(meta["started_at"], float)
    assert isinstance(meta["finished_at"], float)
    assert meta["event_count"] == 3
    assert meta["last_sequence"] == 3
    assert meta["truncated"] is False
    assert meta["note"] == ""

    events = _read_events(project, 7, "script_draft", run_id)
    assert [item["sequence"] for item in events] == [1, 2, 3]
    first = events[0]
    assert set(first) == {"sequence", "run_id", "kind", "ep", "event", "stage", "data", "ts"}
    assert first["run_id"] == run_id and first["kind"] == "script_draft" and first["ep"] == 7
    assert first["event"] == "request_started"
    assert first["stage"] == "script_draft"
    assert first["data"] == {"stage": "script_draft", "label": "写剧本"}
    # text 只在 data["text"] 是字符串时出现，且逐字一致
    assert events[1]["text"] == "先想一下"
    assert events[1]["data"]["text"] == "先想一下"
    assert "text" not in first

    # 元信息与事件同目录、扁平命名，没有子目录
    assert os.path.dirname(meta_path) == os.path.join(
        run_log.log_root(project), "ep-007", "script_draft")


def test_finish_ignores_unknown_status_as_failed(project):
    writer = run_log.start_run(project, 1, "storyboard")
    writer.emit("log", {"stage": "storyboard", "text": "x"})
    writer.finish("whatever")
    writer.close()
    record = run_log.latest_run(project, 1, "storyboard")
    assert record["run"]["status"] == "failed", record["run"]


# ---------------------------------------------------------------------------
# 2. latest_run：最新、after 过滤、空、损坏数据跳过
# ---------------------------------------------------------------------------

def test_latest_run_picks_newest_and_filters_after(project):
    first = _write(project, 2, "script_draft",
                   events=[("request_started", {"stage": "script_draft"}),
                           ("log", {"stage": "script_draft", "text": "一"})])
    second = _write(project, 2, "script_draft",
                    events=[("request_started", {"stage": "script_draft"}),
                            ("log", {"stage": "script_draft", "text": "二"})])
    record = run_log.latest_run(project, 2, "script_draft")
    assert record["run"]["run_id"] == second
    assert [item["text"] for item in record["events"] if "text" in item] == ["二"]

    filtered = run_log.latest_run(project, 2, "script_draft", after=1)
    assert [item["sequence"] for item in filtered["events"]] == [2]
    assert first != second


def test_latest_run_returns_none_without_records(project):
    assert run_log.latest_run(project, 9, "asset_extract") is None
    assert run_log.latest_run(project, 9, "asset_extract", after=3) is None


def test_latest_run_skips_corrupt_meta_and_lines(project):
    run_id = _write(project, 3, "storyboard",
                    events=[("log", {"stage": "storyboard", "text": "正常"})])
    directory = os.path.join(run_log.log_root(project), "ep-003", "storyboard")
    with open(os.path.join(directory, "broken.json"), "w", encoding="utf-8") as stream:
        stream.write("{not json")
    with open(os.path.join(directory, "wrong.json"), "w", encoding="utf-8") as stream:
        json.dump({"run_id": "x", "kind": "nope", "ep": 3, "started_at": 1.0}, stream)
    with open(os.path.join(directory, run_id + ".jsonl"), "a", encoding="utf-8") as stream:
        stream.write("这不是 JSON\n")
        stream.write(json.dumps({"sequence": 2, "event": "log", "text": "追加",
                                 "data": {"stage": "storyboard", "text": "追加"}}) + "\n")

    record = run_log.latest_run(project, 3, "storyboard")
    assert record["run"]["run_id"] == run_id
    assert [item.get("text") for item in record["events"]] == ["正常", "追加"]


def test_invalid_arguments_raise_value_error(project):
    for ep in (0, -1, "abc", None, True):
        with pytest.raises(ValueError):
            run_log.start_run(project, ep, "script_draft")
    with pytest.raises(ValueError):
        run_log.start_run(project, 1, "unknown")
    # 非法参数不创建目录
    assert not os.path.isdir(os.path.join(run_log.log_root(project), "ep-000"))


# ---------------------------------------------------------------------------
# 3. 保留策略
# ---------------------------------------------------------------------------

def test_retention_keeps_only_latest_success_and_failure(project):
    for index in range(3):
        _write(project, 4, "script_draft", status="done",
               events=[("log", {"stage": "script_draft", "text": "成功%d" % index})])
        _write(project, 4, "script_draft", status="failed", note="失败",
               events=[("log", {"stage": "script_draft", "text": "失败%d" % index})])

    metas = run_log._iter_metas(project, 4, "script_draft")
    statuses = sorted(item["status"] for item in metas)
    assert statuses == ["done", "failed"], statuses
    # 磁盘只留最新成功 + 最新失败；latest_run 返回的是两者中 started_at 更晚的那份，
    # 也就是最后跑的那次失败（§1.0「上次运行记录」定义）。
    kept_failed = [item for item in metas if item["status"] == "failed"][0]
    record = run_log.latest_run(project, 4, "script_draft")
    assert record["run"]["run_id"] == kept_failed["run_id"]
    assert record["run"]["status"] == "failed"
    assert record["events"][0]["text"] == "失败2"
    # 最新成功仍然在盘上，可单独读取
    done_metas = [item for item in metas if item["status"] == "done"]
    assert done_metas and done_metas[0]["run_id"] != kept_failed["run_id"]

    # 幂等：重复清理结果一致
    before = sorted(item["run_id"] for item in run_log._iter_metas(project, 4, "script_draft"))
    run_log._retention_cleanup(project, 4, "script_draft")
    run_log._retention_cleanup(project, 4, "script_draft")
    after = sorted(item["run_id"] for item in run_log._iter_metas(project, 4, "script_draft"))
    assert before == after


def test_cancelled_and_interrupted_share_failure_slot(project):
    _write(project, 5, "asset_extract", status="failed", note="失败")
    cancelled_id = _write(project, 5, "asset_extract", status="cancelled", note="已停止")
    metas = run_log._iter_metas(project, 5, "asset_extract")
    assert [item["run_id"] for item in metas if item["status"] == "cancelled"] == [cancelled_id]
    assert all(item["status"] != "failed" for item in metas), metas

    interrupted = run_log.start_run(project, 5, "asset_extract")
    interrupted.emit("log", {"stage": "asset_extract", "text": "中断"})
    interrupted.close()          # 未 finish，模拟进程退出前的状态
    assert run_log.latest_run(project, 5, "asset_extract")["run"]["status"] == "running"
    assert run_log.recover_running(os.path.dirname(project)) == 0  # 不在 projects/ 下，不处理
    metas = run_log._iter_metas(project, 5, "asset_extract")
    assert any(item["status"] == "running" for item in metas), "running 绝不能被清理"


def test_retention_does_not_touch_other_episode_or_kind(project):
    _write(project, 6, "script_draft", status="done")
    _write(project, 6, "script_draft", status="failed")
    other_ep = _write(project, 7, "script_draft", status="done")
    other_kind = _write(project, 6, "storyboard", status="failed")

    run_log._retention_cleanup(project, 6, "script_draft")

    assert run_log.latest_run(project, 7, "script_draft")["run"]["run_id"] == other_ep
    assert run_log.latest_run(project, 6, "storyboard")["run"]["run_id"] == other_kind


def test_start_run_marks_leftover_running_interrupted(project):
    leftover = run_log.start_run(project, 8, "script_draft")
    leftover.emit("thinking", {"stage": "script_draft", "text": "写到一半"})
    leftover.close()

    fresh = run_log.start_run(project, 8, "script_draft")
    fresh.finish("done")
    fresh.close()

    statuses = sorted(item["status"] for item in run_log._iter_metas(project, 8, "script_draft"))
    assert statuses == ["done", "interrupted"], statuses
    record = run_log.latest_run(project, 8, "script_draft")
    assert record["run"]["run_id"] == fresh.run_id


# ---------------------------------------------------------------------------
# 4. 截断
# ---------------------------------------------------------------------------

def test_truncates_by_event_count_and_keeps_lifecycle(project, monkeypatch):
    monkeypatch.setattr(run_log, "MAX_EVENTS", 3)
    writer = run_log.start_run(project, 9, "asset_extract")
    for index in range(6):
        writer.emit("text", {"stage": "asset_extract", "text": "第%d段" % index})
    writer.emit("request_finished", {"stage": "asset_extract", "ok": True})
    writer.emit("done", {"stage": "asset_extract", "payload": {}})
    writer.finish("done")
    writer.close()

    record = run_log.latest_run(project, 9, "asset_extract")
    assert record["run"]["truncated"] is True
    assert record["run"]["status"] == "done"
    names = [item["event"] for item in record["events"]]
    assert names == ["text", "text", "text", "request_finished", "done"], names


def test_truncates_by_single_event_bytes(project, monkeypatch):
    # 单条上限设为 400 字节：长正文那条放不下，done 这类小事件仍能写入。
    monkeypatch.setattr(run_log, "MAX_EVENT_BYTES", 400)
    writer = run_log.start_run(project, 10, "storyboard")
    writer.emit("log", {"stage": "storyboard", "text": "很长的正文" * 50})
    writer.emit("done", {"stage": "storyboard", "ok": True})
    writer.finish("done")
    writer.close()

    record = run_log.latest_run(project, 10, "storyboard")
    assert record["run"]["truncated"] is True
    assert [item["event"] for item in record["events"]] == ["done"]


def test_truncates_by_total_bytes(project, monkeypatch):
    monkeypatch.setattr(run_log, "MAX_LOG_BYTES", 400)
    writer = run_log.start_run(project, 11, "script_draft")
    for index in range(10):
        writer.emit("log", {"stage": "script_draft", "text": "内容" * 20})
    writer.emit("done", {"stage": "script_draft", "ok": True})
    writer.finish("done")
    writer.close()

    record = run_log.latest_run(project, 11, "script_draft")
    assert record["run"]["truncated"] is True
    assert record["run"]["status"] == "done"
    assert record["run"]["event_count"] < 11


# ---------------------------------------------------------------------------
# 5. 写入失败隔离
# ---------------------------------------------------------------------------

def test_meta_write_failure_never_raises(project, monkeypatch):
    def boom(*_args, **_kwargs):
        raise OSError("磁盘不可写")

    monkeypatch.setattr(run_log, "_write_meta", boom)
    writer = run_log.start_run(project, 12, "script_draft")
    writer.emit("log", {"stage": "script_draft", "text": "x"})
    writer.finish("done")
    writer.close()          # 全程不得抛出
    assert run_log.latest_run(project, 12, "script_draft") is None


def test_event_write_failure_never_raises(project):
    writer = run_log.start_run(project, 13, "script_draft")
    # 指向一个目录名：追加写入必然失败，但只能被内部吞掉。
    writer._events_path = os.path.join(project, ".studio")
    writer.emit("log", {"stage": "script_draft", "text": "写不进去"})
    writer.finish("done")
    writer.close()
    record = run_log.latest_run(project, 13, "script_draft")
    assert record["run"]["status"] == "done"
    assert record["run"]["truncated"] is True
    assert record["events"] == []


def test_emit_after_finish_is_ignored(project):
    writer = run_log.start_run(project, 14, "storyboard")
    writer.emit("log", {"stage": "storyboard", "text": "前"})
    writer.finish("done")
    writer.emit("log", {"stage": "storyboard", "text": "后"})
    writer.close()
    record = run_log.latest_run(project, 14, "storyboard")
    assert record["run"]["event_count"] == 1
    assert record["events"][0]["text"] == "前"


# ---------------------------------------------------------------------------
# 6. 启动恢复
# ---------------------------------------------------------------------------

def test_recover_running_marks_interrupted_and_keeps_partial_events(tmp_path):
    workspace = tmp_path / "ws"
    project = workspace / "projects" / "drama"
    project.mkdir(parents=True)
    writer = run_log.start_run(str(project), 1, "script_draft")
    writer.emit("thinking", {"stage": "script_draft", "text": "写到一半"})
    writer.close()                     # 未 finish，元信息保持 running

    assert run_log.recover_running(str(workspace)) == 1
    record = run_log.latest_run(str(project), 1, "script_draft")
    assert record["run"]["status"] == "interrupted"
    assert record["run"]["note"] == run_log.INTERRUPTED_NOTE
    assert isinstance(record["run"]["finished_at"], float)
    assert [item["text"] for item in record["events"]] == ["写到一半"]

    # 已恢复的记录不再重复计数
    assert run_log.recover_running(str(workspace)) == 0

def test_recover_running_scans_workspace_root_as_project(tmp_path):
    """工作区根本身就是剧目：`<root>/.studio/run-logs/...` 也必须被扫描。"""
    workspace = tmp_path / "ws-root"
    workspace.mkdir()
    writer = run_log.start_run(str(workspace), 1, "storyboard")
    writer.emit("log", {"stage": "storyboard", "text": "写到一半"})
    writer.close()                     # 元信息保持 running

    assert run_log.recover_running(str(workspace)) == 1
    record = run_log.latest_run(str(workspace), 1, "storyboard")
    assert record["run"]["status"] == "interrupted"
    assert record["run"]["note"] == run_log.INTERRUPTED_NOTE
    assert [item["text"] for item in record["events"]] == ["写到一半"]


# ---------------------------------------------------------------------------
# 7. 损坏元信息不得导致回放/清理/启动失败
# ---------------------------------------------------------------------------

def _write_raw_meta(project, ep, kind, run_id, payload):
    directory = os.path.join(run_log.log_root(project), "ep-%03d" % ep, kind)
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, run_id + ".json"), "w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False)


def test_bad_started_at_meta_is_skipped_by_latest_run(project):
    good_id = _write(project, 7, "script_draft",
                     events=[("log", {"stage": "script_draft", "text": "正常"})])
    _write_raw_meta(project, 7, "script_draft", "20261105T000000Z-bad0bad0", {
        "version": 1, "run_id": "20261105T000000Z-bad0bad0", "kind": "script_draft",
        "ep": 7, "project": os.path.basename(project), "label": "写剧本",
        "model": "", "request_id": "", "status": "done",
        "started_at": "不是数字", "finished_at": 1.0,
        "event_count": 0, "last_sequence": 0, "truncated": False, "note": "",
    })

    record = run_log.latest_run(project, 7, "script_draft")
    assert record is not None
    assert record["run"]["run_id"] == good_id, "损坏 started_at 的记录必须被跳过"
    # 保留清理同样不得抛
    run_log._retention_cleanup(project, 7, "script_draft")


def test_bad_started_at_meta_does_not_break_recover_running(tmp_path):
    workspace = tmp_path / "ws"
    project = workspace / "projects" / "drama"
    project.mkdir(parents=True)
    _write_raw_meta(str(project), 1, "asset_extract", "20261105T000000Z-deadbeef", {
        "version": 1, "run_id": "20261105T000000Z-deadbeef", "kind": "asset_extract",
        "ep": 1, "status": "running", "started_at": "坏值",
    })
    # 坏记录跳过，不抛、不计数
    assert run_log.recover_running(str(workspace)) == 0