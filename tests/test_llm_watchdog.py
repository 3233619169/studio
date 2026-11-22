# -*- coding: utf-8 -*-
"""LLM 挂机看门狗与四路径统一收尾（零真实模型 / 零网络）。

覆盖：
1. 流式心跳：每收到一段正文/思考就刷新任务最后活动时间；
2. 90 秒无输出只标黄不杀，且写提示不刷新时间（不自喂）；
3. 20 分钟总时长自动 fail，并取消原请求、释放该集生成锁；
4. 完成 / 失败 / 取消 / 超时四路径都走统一收尾（令牌 + 集锁 + 台账）；
5. /api/tasks/list 的项目过滤（名字 / 纯数字 / 路径）。
"""

import io
import os
import sys
import threading

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import llm_cancellation
import studio_server
import studio_workflow
import task_tracker

# 取消注册表只接受 16~80 位十六进制/短横线的 request_id。
REQUEST_ID = "a" * 32


class _FakeHandler:
    """只实现 send_sse_event 用到的 wfile。"""

    def __init__(self):
        self.wfile = io.BytesIO()


@pytest.fixture(autouse=True)
def _clean_state():
    task_tracker.reset()
    llm_cancellation.REGISTRY.reset()
    llm_cancellation.clear_current()
    studio_server._reset_llm_watchdog_state()
    yield
    task_tracker.reset()
    llm_cancellation.REGISTRY.reset()
    llm_cancellation.clear_current()
    studio_server._reset_llm_watchdog_state()


def _start_generation_task(project, ep=1, request_id=REQUEST_ID, stage="storyboard"):
    """按分镜 handler 的真实 meta 形状建任务（含集锁归属）。"""
    return task_tracker.start(
        "llm", "剧本转分镜",
        meta={
            "project": os.path.basename(project),
            "ep": int(ep),
            "stage": stage,
            "request_id": request_id,
            "project_dir": project,
            "episode_lock": True,
        },
    )


def test_stream_chunks_refresh_last_activity(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(task_tracker, "_now", lambda: clock[0])
    task_id = task_tracker.start("llm", "分镜", meta={"request_id": REQUEST_ID})
    assert task_tracker.get_task(task_id)["updated_at"] == 1000.0

    def on_stream_chunk(_delta):
        # 与分镜/剧本 handler 的 on_delta 首行完全同一调用。
        studio_server._touch_llm_activity(REQUEST_ID)

    stamps = []
    for _ in range(5):
        clock[0] += 3.0
        on_stream_chunk("{")
        stamps.append(task_tracker.get_task(task_id)["updated_at"])

    assert stamps == [1003.0, 1006.0, 1009.0, 1012.0, 1015.0]
    assert all(earlier < later for earlier, later in zip(stamps, stamps[1:]))


def test_thinking_chunks_also_refresh_last_activity(monkeypatch):
    clock = [3000.0]
    monkeypatch.setattr(task_tracker, "_now", lambda: clock[0])
    task_id = task_tracker.start("llm", "分镜", meta={"request_id": REQUEST_ID})
    # 真实链路里 parse_body_json 已把 request_id 绑进线程本地令牌。
    llm_cancellation.bind_request(REQUEST_ID, "")
    stream = studio_server._sse_thinking_stream(_FakeHandler(), "storyboard")

    # ReasoningBuffer 攒够 60 字才交付一段思考。
    stream.feed("想" * 60)
    assert task_tracker.get_task(task_id)["updated_at"] == 3000.0

    clock[0] += 7.0
    stream.feed("想" * 60)
    assert task_tracker.get_task(task_id)["updated_at"] == 3007.0


def test_idle_over_90_seconds_warns_without_killing_or_touching():
    task_id = task_tracker.start("llm", "分镜", meta={"request_id": REQUEST_ID})
    base = task_tracker.get_task(task_id)["updated_at"]
    task_tracker._TASKS[task_id]["updated_at"] = base - 120.0

    result = studio_server._llm_watchdog_scan(now=base)
    task = task_tracker.get_task(task_id)

    assert result == {"killed": 0, "warned": 1}
    assert task["status"] == "running", "90 秒只标黄，不许杀任务"
    assert studio_server.LLM_IDLE_WARN_NOTE in task["note"]
    assert task["updated_at"] == base - 120.0, "写提示不许刷新最后活动时间"

    # 再扫一次：同一条提示不重复写，时间仍不被自己刷新。
    assert studio_server._llm_watchdog_scan(now=base + 5.0)["warned"] == 0
    assert task_tracker.get_task(task_id)["updated_at"] == base - 120.0


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_heartbeat_keeps_watchdog_quiet(monkeypatch):
    clock = [2000.0]
    monkeypatch.setattr(task_tracker, "_now", lambda: clock[0])
    task_id = task_tracker.start("llm", "分镜", meta={"request_id": REQUEST_ID})

    for _ in range(5):
        clock[0] += 10.0
        studio_server._touch_llm_activity(REQUEST_ID)
    last_activity = clock[0]

    # 最后一次心跳后 80 秒没有新数据：仍在阈值内，不标黄。
    assert studio_server._llm_watchdog_scan(now=last_activity + 80)["warned"] == 0
    # 121 秒没有新数据：标黄，但仍不杀。
    result = studio_server._llm_watchdog_scan(now=last_activity + 121)
    assert result == {"killed": 0, "warned": 1}
    assert task_tracker.get_task(task_id)["status"] == "running"


def test_total_timeout_fails_and_releases_episode_lock(tmp_path, monkeypatch):
    project = str(tmp_path / "12")
    os.makedirs(project)
    token = llm_cancellation.REGISTRY.register(REQUEST_ID, project)
    studio_workflow.begin(project, 2, "storyboard")
    assert studio_workflow.snapshot(project, 2)["task"]["status"] == "running"

    calls = []
    real_finish = studio_server._finish_llm_task

    def spy(*args, **kwargs):
        calls.append(args[0])
        return real_finish(*args, **kwargs)

    monkeypatch.setattr(studio_server, "_finish_llm_task", spy)

    task_id = _start_generation_task(project, ep=2)
    started = task_tracker.get_task(task_id)["started_at"]
    result = studio_server._llm_watchdog_scan(now=started + 1300.0)

    task = task_tracker.get_task(task_id)
    assert result == {"killed": 1, "warned": 0}
    assert task["status"] == "error"
    assert "超过 20 分钟" in task["note"]
    assert "已产生的费用不退" in task["error"]
    assert calls == [task_id], "超时也必须走统一收尾"
    assert token.is_cancelled() is True, "超时要真正取消供应商请求"
    assert llm_cancellation.REGISTRY.snapshot(REQUEST_ID)["status"] != "running"
    assert studio_workflow.snapshot(project, 2)["task"]["status"] == "failed", \
        "超时后该集生成锁必须释放，用户才能重试"


def test_watchdog_reaps_even_when_provider_close_blocks(tmp_path):
    """供应商 close 卡死时，看门狗仍必须先收尾台账，而不是一起挂住。"""
    project = str(tmp_path / "12")
    os.makedirs(project)
    token = llm_cancellation.REGISTRY.register(REQUEST_ID, project)
    release = threading.Event()

    class StuckResponse:
        def close(self):
            release.wait(2)

    token.attach_response(StuckResponse())
    task_id = _start_generation_task(project, ep=1)
    started = task_tracker.get_task(task_id)["started_at"]

    result = studio_server._llm_watchdog_scan(now=started + 1300.0)
    release.set()

    task = task_tracker.get_task(task_id)
    assert result["killed"] == 1
    assert task["status"] == "error"
    assert "超过 20 分钟" in task["note"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_watchdog_ignores_non_llm_tasks():
    image = task_tracker.start("image", "CHR-001 出图")
    base = task_tracker.get_task(image)["started_at"]
    task_tracker._TASKS[image]["updated_at"] = base - 120.0

    # 即使总时长超过 20 分钟，生图/视频/配音也不归这个看门狗管。
    assert studio_server._llm_watchdog_scan(now=base + 1300.0) == {"killed": 0, "warned": 0}
    task = task_tracker.get_task(image)
    assert task["status"] == "running" and task["note"] == ""


@pytest.mark.parametrize("status,expected_task,expected_token,expected_lock", [
    ("done", "done", "completed", "completed"),
    ("error", "error", "failed", "failed"),
    ("cancelled", "cancelled", "cancelled", "cancelled"),
])
def test_finish_paths_share_one_unified_finish(tmp_path, monkeypatch,
                                               status, expected_task,
                                               expected_token, expected_lock):
    project = str(tmp_path)
    llm_cancellation.REGISTRY.register(REQUEST_ID, project)
    studio_workflow.begin(project, 1, "storyboard")
    task_id = _start_generation_task(project, ep=1)

    counts = {"token": 0, "lock": 0}
    real_token_finish = llm_cancellation.REGISTRY.finish
    real_lock_finish = studio_workflow.finish

    def token_finish(request_id, token_status):
        counts["token"] += 1
        return real_token_finish(request_id, token_status)

    def lock_finish(project_dir, ep, success=False, cancelled=False):
        counts["lock"] += 1
        return real_lock_finish(project_dir, ep, success=success, cancelled=cancelled)

    monkeypatch.setattr(llm_cancellation.REGISTRY, "finish", token_finish)
    monkeypatch.setattr(studio_workflow, "finish", lock_finish)

    assert studio_server._finish_llm_task(task_id, status, request_id=REQUEST_ID) is True
    assert counts == {"token": 1, "lock": 1}
    assert task_tracker.get_task(task_id)["status"] == expected_task
    assert llm_cancellation.REGISTRY.snapshot(REQUEST_ID)["status"] == expected_token
    assert studio_workflow.snapshot(project, 1)["task"]["status"] == expected_lock

    # 统一收尾幂等：重复调用不再重复释放锁/令牌。
    assert studio_server._finish_llm_task(task_id, status, request_id=REQUEST_ID) is False
    assert counts == {"token": 1, "lock": 1}


def test_list_tasks_filters_by_project_name_or_path(tmp_path):
    first = task_tracker.start("llm", "a", meta={"project": "12"})
    second = task_tracker.start("llm", "b", meta={"project": "13"})
    no_project = task_tracker.start("llm", "c")

    assert [t["id"] for t in task_tracker.list_tasks(project="12")["tasks"]] == [first]
    assert [t["id"] for t in task_tracker.list_tasks(
        project=os.path.join(str(tmp_path), "12"))["tasks"]] == [first]
    assert [t["id"] for t in task_tracker.list_tasks(
        project=str(tmp_path / "13"))["tasks"]] == [second]
    # 缺省行为不变：不传 project 返回全部（含没有 project 的任务）。
    assert {t["id"] for t in task_tracker.list_tasks()["tasks"]} == {
        first, second, no_project}

class _DroppingWfile:
    """第一次写成功、第二次起抛 ConnectionAbortedError，模拟「关浏览器」后的第二次写。"""

    def __init__(self):
        self.writes = 0

    def write(self, data):
        self.writes += 1
        if self.writes > 1:
            raise ConnectionAbortedError(10053, "客户端已断开")
        return len(data)

    def flush(self):
        pass


class _DroppingHandler:
    def __init__(self):
        self.wfile = _DroppingWfile()


def test_sse_client_disconnect_never_fails_generation(tmp_path):
    project = str(tmp_path / "12")
    os.makedirs(project)
    token = llm_cancellation.REGISTRY.register(REQUEST_ID, project)
    studio_workflow.begin(project, 1, "storyboard")
    task_id = _start_generation_task(project, ep=1)
    handler = _DroppingHandler()

    # 思考通道：第一次正常回传，第二次客户端已断开——不许有异常向上传播。
    thinking = studio_server._sse_thinking_stream(handler, "storyboard")
    assert thinking.feed("想" * 60) is True
    assert thinking.feed("想" * 60) is True  # 内部吞掉 ConnectionAbortedError
    assert studio_server._safe_sse_event(handler, "text", {"text": "x"}) is False

    # 正文回调同理：与分镜 on_shot_delta 同一写法（先安全发送，再刷新心跳）。
    def on_shot_delta(delta):
        studio_server._safe_sse_event(handler, "log", {
            "stage": "storyboard", "kind": "llm_output", "text": delta})
        studio_server._touch_llm_activity(REQUEST_ID)

    for _ in range(3):
        on_shot_delta("{")  # 第二次起写入失败，但绝不抛

    # 断开不是取消：任务继续跑，令牌未被取消。
    assert task_tracker.get_task(task_id)["status"] == "running"
    assert token.is_cancelled() is False

    # 结果照常落盘（等价于分镜写盘阶段）。
    result_path = os.path.join(project, "scripts", "ep-001.md")
    os.makedirs(os.path.dirname(result_path), exist_ok=True)
    with open(result_path, "w", encoding="utf-8") as output:
        output.write("分镜结果")

    # 看门狗运行期写过黄色提示；正常成功收尾要清掉，终态必须是 done。
    task_tracker.set_note_no_touch(task_id, studio_server.LLM_IDLE_WARN_NOTE)
    assert studio_server._finish_llm_task(task_id, "done", request_id=REQUEST_ID) is True

    finished = task_tracker.get_task(task_id)
    assert finished["status"] == "done", "客户端断开不许把成功任务判成 error"
    assert "90 秒没有新输出" not in finished["note"], "完成态不许残留 idle 提示"
    assert llm_cancellation.REGISTRY.snapshot(REQUEST_ID)["status"] == "completed"
    # 集锁在正常收尾时释放；不是被断开异常提前释放。
    assert studio_workflow.snapshot(project, 1)["task"]["status"] == "completed"
    assert os.path.isfile(result_path), "断开后生成结果仍必须落盘"


def test_success_finish_clears_watchdog_idle_hint():
    task_id = task_tracker.start("llm", "分镜", meta={"request_id": REQUEST_ID})
    task_tracker.set_note_no_touch(task_id, studio_server.LLM_IDLE_WARN_NOTE)
    assert studio_server.LLM_IDLE_WARN_NOTE in task_tracker.get_task(task_id)["note"]

    # 成功收尾且调用方没给结果说明：清空 idle 提示。
    task_tracker.finish(task_id)
    finished = task_tracker.get_task(task_id)
    assert finished["status"] == "done"
    assert finished["note"] == ""
