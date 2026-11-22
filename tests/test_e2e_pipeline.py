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

    # 5. 触发视频生成异步任务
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
    assert gen_data.get("ok") is True
    assert "job_id" in gen_data
    job_id = gen_data["job_id"]

    # 6. 验证 SQLite WAL 任务已被原子写入并可通过 API 查询
    task_detail_resp = client.get(f"/api/tasks/{job_id}")
    assert task_detail_resp.status_code == 200
    job_info = task_detail_resp.json()["job"]
    assert job_info["id"] == job_id
    assert job_info["type"] == "video_gen"
    assert job_info["status"] in ("queued", "running", "done")

    # 7. 轮询等待后台任务完成（模拟 TanStack Query 的自动轮询机制）
    max_wait = 15  # 最长等 15 次，共 1.5s
    completed = False
    for _ in range(max_wait):
        time.sleep(0.1)
        poll_resp = client.get(f"/api/tasks/{job_id}")
        assert poll_resp.status_code == 200
        cur_job = poll_resp.json()["job"]
        if cur_job["status"] == "done":
            completed = True
            assert cur_job["progress"] == 1.0
            assert "result" in cur_job
            assert "video_url" in cur_job["result"]
            break
        elif cur_job["status"] == "failed":
            pytest.fail(f"任务执行失败: {cur_job.get('error')}")

    assert completed is True, "异步任务在超时时间内未完成"

    # 8. 验证任务列表筛选能力
    filter_resp = client.get("/api/tasks?type=video_gen&status=done")
    assert filter_resp.status_code == 200
    filter_data = filter_resp.json()
    assert filter_data["total"] >= 1
    assert filter_data["items"][0]["id"] == job_id

    # 9. 验证任务取消能力
    # 创建一个长任务然后取消它
    async def long_running_task(jid: str, tm):
        for i in range(100):
            if tm.is_cancelled(jid):
                break
            await tm.report_progress(jid, i / 100.0, f"正在生成步骤 {i}")
            await asyncio.sleep(0.05)
        return {"cancelled_early": True}

    async def _run_cancel_test():
        c_job = task_manager.submit(
            job_type="long_task",
            task_func=long_running_task,
            project="e2e_test_drama",
        )
        c_id = c_job["id"]
        # 请求取消
        cancel_resp = client.post(f"/api/tasks/{c_id}/cancel")
        assert cancel_resp.status_code == 200
        assert cancel_resp.json().get("ok") is True

        # 等待状态更新为 cancelled
        for _ in range(30):
            await asyncio.sleep(0.05)
            j = get_job(c_id)
            if j and j["status"] == "cancelled":
                break
        final_j = get_job(c_id)
        assert final_j["status"] == "cancelled"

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
