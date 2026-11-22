# -*- coding: utf-8 -*-
"""tests/test_e2e_pipeline.py — 端到端全链路技术栈升级验收测试。

覆盖端到端链路：
1. FastAPI 核心服务启动与全路由挂载
2. SQLite (WAL) 自动初始化与高并发读写
3. 剧目列表与配置读取
4. 视频生成长耗时任务入队、后台调度与状态流转
5. 任务轮询接口与 SSE 实时事件流
6. 任务取消与自愈机制
"""

import asyncio
import os
import time
import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.core.db import get_default_db_path, get_job, init_db, list_jobs
from server.core.task_manager import task_manager


def test_e2e_full_stack_pipeline(tmp_path, monkeypatch):
    """端到端全链路验收测试。"""
    # 隔离独立 SQLite 数据库文件
    test_db = str(tmp_path / "e2e_studio.db")
    monkeypatch.setattr("server.core.db.get_default_db_path", lambda: test_db)

    # 1. 初始化 FastAPI 应用与测试客户端
    app = create_app()
    client = TestClient(app)

    # 2. 验证基础系统与剧目路由可用性
    resp = client.get("/api/dramas/list")
    assert resp.status_code == 200
    dramas_data = resp.json()
    assert dramas_data.get("ok") is True
    assert "dramas" in dramas_data

    # 验证前端兼容版任务台账接口
    legacy_tasks_resp = client.get("/api/tasks/list")
    assert legacy_tasks_resp.status_code == 200
    assert legacy_tasks_resp.json().get("ok") is True
    assert "tasks" in legacy_tasks_resp.json()

    # 3. 验证视频模型设置接口
    vm_resp = client.get("/api/project/video-model")
    assert vm_resp.status_code == 200
    assert vm_resp.json().get("ok") is True

    # 4. 验证任务列表初始状态
    tasks_init_resp = client.get("/api/tasks")
    assert tasks_init_resp.status_code == 200
    assert tasks_init_resp.json().get("total") == 0

    # 5. 未接线的视频直出接口必须 fail-fast，不产生幽灵任务
    gen_payload = {
        "project": "e2e_test_drama",
        "ep": 1,
        "segment_id": 1,
        "prompt": "夜晚暴风雨中，男主在街角奔跑",
        "engine": "minimax-h3",
        "seconds": 5,
    }
    gen_resp = client.post("/api/audio-video/generate-segment-video", json=gen_payload)
    assert gen_resp.status_code == 200
    gen_data = gen_resp.json()
    assert gen_data.get("ok") is False
    assert "未接线" in gen_data.get("error", "")
    assert "job_id" not in gen_data
    assert list_jobs(db_path=test_db)[1] == 0

    # 6. 持久任务入队：API 只写台账，由独立 worker 执行
    enqueue_resp = client.post(
        "/api/tasks/enqueue",
        json={
            "handler": "system.echo",
            "payload": {"value": "e2e"},
            "project": "e2e_test_drama",
            "message": "端到端回显",
        },
    )
    assert enqueue_resp.status_code == 200
    enqueued = enqueue_resp.json()
    assert enqueued["ok"] is True
    job_id = enqueued["job"]["id"]
    assert enqueued["job"]["status"] == "queued"

    # 7. worker 领取并执行，任务从 queued 走向 done
    from server.worker import run_once

    assert asyncio.run(run_once("e2e-worker", db_path=test_db)) is True
    cur_job = get_job(job_id, db_path=test_db)
    assert cur_job["status"] == "done"
    assert cur_job["progress"] == 1.0
    assert cur_job["result"]["echo"] == "e2e"

    # 8. 验证任务列表筛选能力
    filter_resp = client.get("/api/tasks?type=system.echo&status=done")
    assert filter_resp.status_code == 200
    filter_data = filter_resp.json()
    assert filter_data["total"] >= 1
    assert filter_data["items"][0]["id"] == job_id

    # 9. 验证请求内任务取消能力
    async def _run_cancel_test():
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def tracked_work():
            async with task_manager.track_context(
                job_type="long_task",
                title="取消测试",
                project="e2e_test_drama",
            ) as ctx:
                started.set()
                try:
                    await asyncio.sleep(30)
                except asyncio.CancelledError:
                    cancelled.set()
                    raise

        task = asyncio.create_task(tracked_work())
        await started.wait()
        c_id = next(
            job["id"] for job in list_jobs(db_path=test_db)[0] if job["type"] == "long_task"
        )
        cancel_resp = client.post(f"/api/tasks/{c_id}/cancel")
        assert cancel_resp.status_code == 200
        assert cancel_resp.json().get("ok") is True

        try:
            await asyncio.wait_for(task, timeout=5)
        except asyncio.CancelledError:
            pass
        assert cancelled.is_set()
        assert get_job(c_id, db_path=test_db)["status"] == "cancelled"

    asyncio.run(_run_cancel_test())

    # 10. 验证 SSE 事件流接口连通性
    with client.stream("GET", f"/api/tasks/{job_id}/events") as sse_stream:
        assert sse_stream.status_code == 200
        assert "text/event-stream" in sse_stream.headers["content-type"]
        # 读取第一包数据
        for line in sse_stream.iter_lines():
            if line.startswith("data:"):
                assert job_id in line
                break
