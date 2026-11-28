# -*- coding: utf-8 -*-
"""SSE 加固施工单（Step 11）回归锁。

覆盖七项机器验证：
1. SSE 路由在 ``Accept-Encoding: gzip`` 下不被压缩（锁定 Starlette
   ``DEFAULT_EXCLUDED_CONTENT_TYPES`` 对 ``text/event-stream`` 的排除）；
2. CORS 预检放行 ``Last-Event-ID`` 请求头（跨域断线重连不被预检拦截）；
3. 终态任务的 ``task_manager.subscribe`` 完整排空 250+ 积压事件——
   绝不只读一页 ``limit=100`` 就退出（会静默丢终态帧）；
4. 失效游标（``after > latest_global_event_id``）立即下发新 snapshot 重置，
   不永久空等；
5. ``JobEventBuffer`` 的异步尾帧定时器自动落盘不足 120 字的尾帧；
6. ``script_runner`` 文本 chunk 只走 ``emit_delta`` 合并，不再逐 chunk 双写
   ``log``（击穿合并窗口、放大 WAL 写）；
7. ``/api/chapter-plan/jobs/{id}/events?after=-1`` 返回 422。
"""

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.core import db
from server.core.job_events import JobEventBuffer
from server.core.task_manager import task_manager
from server.routers import tasks as tasks_router  # noqa: F401  (心跳常量被间接锁定)


@pytest.fixture()
def ledger_db(tmp_path, monkeypatch):
    """独占 SQLite 台账，并把默认路径重定向过去（app 与 db 助手同源）。"""
    path = str(tmp_path / "sse-hardening.db")
    monkeypatch.setattr("server.core.db.get_default_db_path", lambda: path)
    return path


def test_sse_routes_not_compressed_under_gzip_accept_encoding(ledger_db):
    """两条 SSE 路由带 gzip 请求头：响应无 Content-Encoding: gzip，且流逐帧可读。"""
    job = db.create_job("script_generation", project="demo", db_path=ledger_db)
    headers = {"Accept-Encoding": "gzip", "Accept": "text/event-stream"}
    with TestClient(create_app()) as client:
        with client.stream("GET", "/api/tasks/events", headers=headers) as response:
            assert response.status_code == 200
            assert (response.headers.get("content-encoding") or "") != "gzip"
            # 压缩中间层会把小帧攒成块；这里只要求逐行可读（流式未被攒包）
            assert next(response.iter_lines())
        with client.stream("GET", f"/api/tasks/{job['id']}/events", headers=headers) as response:
            assert response.status_code == 200
            assert (response.headers.get("content-encoding") or "") != "gzip"
            assert next(response.iter_lines())


def test_cors_preflight_allows_last_event_id():
    """带 Last-Event-ID 的跨域预检必须放行：SSE 断线重连才不会被预检拦下。"""
    client = TestClient(create_app())
    response = client.options(
        "/api/tasks/events",
        headers={
            "Origin": "http://127.0.0.1:5173",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Last-Event-ID",
        },
    )
    assert response.status_code == 200
    allow_headers = response.headers.get("access-control-allow-headers", "")
    assert "last-event-id" in allow_headers.lower()


async def test_subscribe_drains_over_250_events_on_terminal_job(ledger_db):
    """断线期间积压 260 帧的终态任务：subscribe 必须一帧不丢、以 done 收尾。"""
    job = db.create_job("script_generation", db_path=ledger_db)
    for index in range(260):
        db.add_job_event(job["id"], "progress", data={"n": index}, db_path=ledger_db)
    db.complete_job(job["id"], result={"ok": True}, db_path=ledger_db)

    all_events = db.list_job_events(job["id"], db_path=ledger_db, limit=500)
    assert len(all_events) > 250

    frames = []
    async for frame in task_manager.subscribe(job["id"], since_id=0):
        frames.append(frame)

    assert len(frames) == len(all_events)
    assert [f["id"] for f in frames] == [e["id"] for e in all_events]
    assert frames[-1]["event_type"] == "done"


def test_global_stream_resets_stale_cursor_with_snapshot(ledger_db):
    """cursor 高于全局最新事件 id（台账被清理 / 换库）：立即下发 snapshot 重置。"""
    job = db.create_job("script_generation", project="demo", db_path=ledger_db)
    db.add_job_event(job["id"], "status", data={"status": "running"}, db_path=ledger_db)
    latest = db.latest_global_event_id()
    assert 0 < latest < 999999

    lines: list[str] = []
    with TestClient(create_app()) as client:
        with client.stream("GET", "/api/tasks/events?after=999999") as response:
            assert response.status_code == 200
            for line in response.iter_lines():
                lines.append(line)
                if line.startswith("data:") and '"snapshot"' in line:
                    break
    snapshot_line = [line for line in lines if line.startswith("data:")][-1]
    snapshot = json.loads(snapshot_line[len("data: "):])
    # 游标被重置为真实最新值（而不是停在失效的 999999 上永久空等）
    assert snapshot["cursor"] == latest


async def test_job_event_buffer_timer_flushes_short_tail(tmp_path):
    """真实 running loop 中不足 120 字的尾帧：无需下一次事件触发即自动落盘。"""
    path = str(tmp_path / "timer-flush.db")
    job, _reused = db.create_or_attach_job("script_generation", db_path=path)
    buffer = JobEventBuffer(job["id"], db_path=path, flush_interval_ms=50)
    buffer.emit_delta("text", "不足 120 字的尾帧")
    # 窗口未关（无字符上限触发、无下一次事件）：此刻必须还挂在内存里
    assert all(
        event["event_type"] != "text"
        for event in db.list_job_events(job["id"], db_path=path)
    )
    await asyncio.sleep(0.25)
    text_events = [
        event
        for event in db.list_job_events(job["id"], db_path=path)
        if event["event_type"] == "text"
    ]
    assert len(text_events) == 1
    assert text_events[0]["data"]["text"] == "不足 120 字的尾帧"
    buffer.close()


async def test_script_runner_buffers_text_deltas_without_per_chunk_log(tmp_path, monkeypatch):
    """20 个文本 chunk：text 事件被合并窗口吸收，且不再逐 chunk 双写 log 事件。"""
    path = str(tmp_path / "runner.db")
    project_dir = tmp_path / "drama"
    (project_dir / "chapters").mkdir(parents=True)
    (project_dir / "chapters" / "ch-001.txt").write_text("叶飞走进祠堂。" * 40, encoding="utf-8")
    (project_dir / "00-原著全文.txt").write_text("叶飞走进祠堂。" * 40, encoding="utf-8")

    monkeypatch.setattr(
        "server.state.get_active_project_dir", lambda name=None: str(project_dir)
    )

    cfg = SimpleNamespace(
        script_max_tokens=2048,
        script_reasoning_effort="",
        script_output_mode="text",
        model="fake-model",
        models=SimpleNamespace(script="fake-model", text="fake-model"),
    )
    monkeypatch.setattr(
        "server.core.provider_router.ProviderRouter",
        lambda project_dir=None: SimpleNamespace(cfg=cfg),
    )
    monkeypatch.setattr(
        "server.core.structured_llm.build_text_agent", lambda *args, **kwargs: object()
    )

    chunks = [f"第{index}场，叶飞压低声音说：行动。" for index in range(20)]

    async def fake_run_agent_stream(agent, system_prompt, user_prompt):
        for chunk in chunks:
            yield "text", chunk

    monkeypatch.setattr(
        "server.core.structured_llm.run_agent_stream", fake_run_agent_stream
    )

    from server.job_runners.base import JobContext
    from server.job_runners.script_runner import _generate

    job, _reused = db.create_or_attach_job("script_generation", db_path=path)
    ctx = JobContext(
        job["id"],
        payload={"project": str(project_dir), "ep": 1},
        db_path=path,
        job_type="script_generation",
        project=str(project_dir),
        ep=1,
    )
    await _generate(ctx, refine=False)
    ctx.close()

    events = db.list_job_events(job["id"], db_path=path)
    text_events = [event for event in events if event["event_type"] == "text"]
    log_events = [event for event in events if event["event_type"] == "log"]

    # 20 个 chunk 被合并窗口吸收（远小于 chunk 数），且没有 chunk 级 log 帧
    assert 0 < len(text_events) < len(chunks)
    assert log_events == []
    # 合并不丢字：全部 chunk 的拼接原样落库
    merged = "".join(event["data"]["text"] for event in text_events)
    assert merged == "".join(chunks)


def test_chapter_plan_events_rejects_negative_after(ledger_db):
    """负游标直接 422，与 /api/tasks/{job_id}/events 完全对齐（不静默归零）。"""
    with TestClient(create_app()) as client:
        response = client.get("/api/chapter-plan/jobs/j1/events?after=-1")
    assert response.status_code == 422
