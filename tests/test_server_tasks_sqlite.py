# -*- coding: utf-8 -*-
"""tests/test_server_tasks_sqlite.py — SQLite 统一任务状态机与持久化单元测试。"""

import asyncio
import os
import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.core.db import (
    cancel_job_record,
    complete_job,
    create_job,
    fail_job,
    get_job,
    heartbeat_job,
    init_db,
    list_job_events,
    list_jobs,
    set_job_running,
    update_job_progress,
)
from server.core.task_manager import TaskManager


def test_heartbeat_job_bumps_updated_at_without_events(tmp_path):
    """心跳只动 jobs 行：刷新 updated_at / message，不往事件流写行；终态与缺失任务拒收。"""
    db_file = str(tmp_path / "test_studio.db")
    init_db(db_file)
    job = create_job(job_type="storyboard_stream", message="等待生成", db_path=db_file)
    set_job_running(job["id"], "执行中...", db_path=db_file)
    before_events = len(list_job_events(job["id"], db_path=db_file))
    before_ts = get_job(job["id"], db_path=db_file)["updated_at"]

    ok = heartbeat_job(job["id"], "模型输出中 · 已输出 120 字", db_path=db_file)
    assert ok is True
    updated = get_job(job["id"], db_path=db_file)
    assert "已输出 120 字" in updated["message"]
    assert updated["updated_at"] >= before_ts
    # 心跳不写事件流：条数与心跳前持平（update_job_progress 每次都会写一行）
    assert len(list_job_events(job["id"], db_path=db_file)) == before_events

    # 终态任务不接受心跳；缺失任务返回 False
    assert complete_job(job["id"], result={}, db_path=db_file) is True
    assert heartbeat_job(job["id"], db_path=db_file) is False
    assert heartbeat_job("storyboard_stream_missing", db_path=db_file) is False


def test_sqlite_db_init_and_crud(tmp_path):
    db_file = str(tmp_path / "test_studio.db")
    init_db(db_file)
    assert os.path.isfile(db_file)

    # 1. 创建任务
    job = create_job(
        job_type="video_gen",
        project="测试书名",
        ep=1,
        segment_id=2,
        payload={"prompt": "test prompt"},
        idempotency_key="idemp_123",
        message="等待生成",
        db_path=db_file,
    )
    assert job["id"].startswith("video_gen_")
    assert job["status"] == "queued"
    assert job["project"] == "测试书名"
    assert job["progress"] == 0.0

    # 幂等键测试：再次创建返回同一任务
    dup_job = create_job(
        job_type="video_gen",
        idempotency_key="idemp_123",
        db_path=db_file,
    )
    assert dup_job["id"] == job["id"]

    # 2. 状态推进到 running
    ok = set_job_running(job["id"], "生成渲染中...", db_path=db_file)
    assert ok is True
    updated = get_job(job["id"], db_path=db_file)
    assert updated["status"] == "running"
    assert updated["message"] == "生成渲染中..."

    # 3. 进度汇报
    ok = update_job_progress(job["id"], 0.45, "渲染已完成 45%", db_path=db_file)
    assert ok is True
    updated = get_job(job["id"], db_path=db_file)
    assert updated["progress"] == 0.45

    # 4. 完成任务
    ok = complete_job(job["id"], result={"video_url": "http://example.com/a.mp4"}, db_path=db_file)
    assert ok is True
    final_job = get_job(job["id"], db_path=db_file)
    assert final_job["status"] == "done"
    assert final_job["progress"] == 1.0
    assert final_job["result"] == {"video_url": "http://example.com/a.mp4"}

    # 5. 查询事件流
    events = list_job_events(job["id"], db_path=db_file)
    assert len(events) >= 4
    event_types = [e["event_type"] for e in events]
    assert "status" in event_types
    assert "progress" in event_types
    assert "done" in event_types

    # 6. 查询列表与筛选
    items, total = list_jobs(project="测试书名", db_path=db_file)
    assert total == 1
    assert items[0]["id"] == job["id"]


def test_sqlite_fail_and_cancel(tmp_path):
    db_file = str(tmp_path / "test_fail.db")
    init_db(db_file)

    # 失败分支
    job1 = create_job("test_fail", db_path=db_file)
    set_job_running(job1["id"], db_path=db_file)
    fail_job(job1["id"], error="API Timeout 504", message="网络超时", db_path=db_file)
    j1 = get_job(job1["id"], db_path=db_file)
    assert j1["status"] == "failed"
    assert j1["error"] == "API Timeout 504"

    # 取消分支
    job2 = create_job("test_cancel", db_path=db_file)
    cancel_job_record(job2["id"], message="用户取消", db_path=db_file)
    j2 = get_job(job2["id"], db_path=db_file)
    assert j2["status"] == "cancelled"


def test_task_manager_async_lifecycle(tmp_path, monkeypatch):
    db_file = str(tmp_path / "test_tm.db")
    monkeypatch.setattr("server.core.db.get_default_db_path", lambda: db_file)

    async def _async_runner():
        tm = TaskManager()

        async def sample_work(job_id: str, manager: TaskManager):
            await manager.report_progress(job_id, 0.5, "进行中")
            return {"output": "ok"}

        job = tm.submit("sample_job", sample_work, project="demo")
        job_id = job["id"]

        # 等待异步任务跑完
        for _ in range(50):
            await asyncio.sleep(0.05)
            current = get_job(job_id)
            if current and current["status"] in ("done", "failed"):
                break

        final_job = get_job(job_id)
        assert final_job["status"] == "done"
        assert final_job["result"] == {"output": "ok"}

    asyncio.run(_async_runner())


def test_tasks_api_endpoints(tmp_path, monkeypatch):
    db_file = str(tmp_path / "test_api.db")
    monkeypatch.setattr("server.core.db.get_default_db_path", lambda: db_file)

    app = create_app()
    client = TestClient(app)

    # 1. 初始空列表
    resp = client.get("/api/tasks")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert resp.json()["total"] == 0

    # 2. 插入一条任务后查询
    create_job("video_gen", project="剧目A", ep=1)
    resp = client.get("/api/tasks?project=剧目A")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 1
    job_id = data["items"][0]["id"]

    # 3. 详情接口
    detail_resp = client.get(f"/api/tasks/{job_id}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["job"]["id"] == job_id

    # 4. 404 测试
    not_found = client.get("/api/tasks/non_existent_id")
    assert not_found.status_code == 404

    # 5. 取消接口
    cancel_resp = client.post(f"/api/tasks/{job_id}/cancel")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["ok"] is True
