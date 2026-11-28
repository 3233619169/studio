# -*- coding: utf-8 -*-
import asyncio
import pytest
from server.core.task_manager import task_manager
from server.routers.tasks import get_tasks_list_legacy
from server.core.db import create_job, get_job, list_job_events, set_job_running

@pytest.mark.anyio
async def test_track_context_normal_flow():
    proj = "test_track_proj"
    async with task_manager.track_context(
        job_type="storyboard_segment",
        title="第 1 章第 2 段分镜重出",
        detail="测试剧目 | 模型: test-model",
        project=proj,
        ep=1,
        segment_id=2,
        kind="llm",
        model="test-model",
        payload={"stage": "storyboard", "project": proj, "ep": 1, "segment_id": 2},
    ) as ctx:
        await ctx.report_progress(0.5, "构思中...")
        ctx.set_result({"test": 123})

    res = await get_tasks_list_legacy(project=proj)
    assert res["ok"] is True
    assert len(res["tasks"]) >= 1
    t = next(x for x in res["tasks"] if x["id"] == ctx.job_id)
    assert t["status"] == "done"
    assert t["kind"] == "llm"
    assert t["kind_label"] == "大模型"
    assert t["meta"]["segment_id"] == 2
    assert t["meta"]["stage"] == "storyboard"
    events = list_job_events(ctx.job_id)
    assert any(e["event_type"] == "stage" for e in events)

@pytest.mark.anyio
async def test_task_context_heartbeat_throttles(monkeypatch):
    """流式心跳：节流窗口内是零成本空操作，跨过窗口才落盘刷新台账。"""
    from server.core import task_manager as tm_mod
    clock = {"now": 1000.0}
    monkeypatch.setattr(tm_mod.time, "time", lambda: clock["now"])
    async with task_manager.track_context(
        job_type="storyboard_stream",
        title="心跳测试任务",
        project="test_heartbeat_proj",
        kind="llm",
    ) as ctx:
        # 第一拍：窗口外，落盘并带上输出字数文案
        assert await ctx.heartbeat("模型输出中 · 已输出 120 字") is True
        job = get_job(ctx.job_id)
        assert "已输出 120 字" in (job["message"] or "")
        # 窗口内的第二拍：空操作，文案不被冲掉
        assert await ctx.heartbeat("太快，被节流") is False
        job = get_job(ctx.job_id)
        assert "已输出 120 字" in (job["message"] or "")
        # 跨过节流窗口：再次落盘
        clock["now"] += tm_mod.HEARTBEAT_MIN_INTERVAL_SECONDS + 0.1
        assert await ctx.heartbeat("第二拍") is True
        job = get_job(ctx.job_id)
        assert "第二拍" in (job["message"] or "")
        # 窗口内 force：状态转换类消息（如溢出 notice）必须穿透节流
        clock["now"] += 1.0
        assert await ctx.heartbeat("深度推理溢出…重新生成", force=True) is True
        job = get_job(ctx.job_id)
        assert "深度推理溢出" in (job["message"] or "")
        # 同步版（on_activity 回调用）与异步版共享同一节流状态
        clock["now"] += 0.5
        assert ctx.heartbeat_sync("同步版太快") is False
        clock["now"] += tm_mod.HEARTBEAT_MIN_INTERVAL_SECONDS + 0.1
        assert ctx.heartbeat_sync("同步版落盘") is True
        job = get_job(ctx.job_id)
        assert "同步版落盘" in (job["message"] or "")

@pytest.mark.anyio
async def test_tasks_list_maps_stream_request_id():
    """台账 meta 必须带出流内 request_id（payload.request_id）：前端活性判定靠它对齐 SSE 事件。"""
    job = create_job(
        job_type="storyboard_stream",
        project="test_stream_id_proj",
        payload={"stage": "storyboard", "kind": "llm", "title": "带流内 id 的任务", "request_id": "req-abc-123"},
    )
    set_job_running(job["id"], "执行中...")
    res = await get_tasks_list_legacy(project="test_stream_id_proj")
    assert res["ok"] is True
    t = next(x for x in res["tasks"] if x["id"] == job["id"])
    assert t["meta"]["stream_request_id"] == "req-abc-123"
    # 老任务没有流内 id：字段诚实给空串，不冒充
    legacy = create_job(
        job_type="storyboard_stream",
        project="test_stream_id_proj",
        payload={"stage": "storyboard", "kind": "llm", "title": "无流内 id"},
    )
    set_job_running(legacy["id"], "执行中...")
    res2 = await get_tasks_list_legacy(project="test_stream_id_proj")
    t2 = next(x for x in res2["tasks"] if x["id"] == legacy["id"])
    assert t2["meta"]["stream_request_id"] == ""

@pytest.mark.anyio
async def test_track_context_exception_flow():
    proj = "test_err_proj"
    with pytest.raises(ValueError, match="大模型生成异常"):
        async with task_manager.track_context(
            job_type="storyboard_segment",
            title="测试异常任务",
            project=proj,
            kind="llm",
        ) as ctx:
            await ctx.report_progress(0.3, "出错了")
            raise ValueError("大模型生成异常")

    job = get_job(ctx.job_id)
    assert job is not None
    assert job["status"] == "failed"
    assert "大模型生成异常" in (job["error"] or "")

@pytest.mark.anyio
async def test_track_context_client_disconnect_leaves_terminal_state():
    """SSE 被客户端断开时，台账必须落 cancelled，不能永远显示进行中。"""
    proj = "test_disconnect_proj"

    async def stream():
        async with task_manager.track_context(
            job_type="asset_extract",
            title="断开测试任务",
            project=proj,
            kind="llm",
        ) as ctx:
            yield ctx.job_id
            await asyncio.sleep(5.0)

    agen = stream()
    job_id = await anext(agen)
    await agen.aclose()

    job = get_job(job_id)
    assert job is not None
    assert job["status"] == "cancelled"


@pytest.mark.anyio
async def test_track_context_cancellation_flow():
    proj = "test_cancel_proj"
    job_id_holder = []

    async def long_task():
        async with task_manager.track_context(
            job_type="storyboard_segment",
            title="测试取消任务",
            project=proj,
            kind="llm",
        ) as ctx:
            job_id_holder.append(ctx.job_id)
            await asyncio.sleep(5.0)

    task = asyncio.create_task(long_task())
    await asyncio.sleep(0.05)
    assert len(job_id_holder) == 1
    job_id = job_id_holder[0]

    # 取消任务
    success = task_manager.cancel(job_id)
    assert success is True

    with pytest.raises(asyncio.CancelledError):
        await task

    job = get_job(job_id)
    assert job is not None
    assert job["status"] == "cancelled"
