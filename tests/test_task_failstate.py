# -*- coding: utf-8 -*-
"""C-FAILSTATE@1：任务总线终态如实——执行方报告失败的任务不得标「完成」。

三种形态全部用 fake job 存储（monkeypatch 模块内平铺导入的 db 函数），
断言 fail_job / complete_job 的调用参数，不碰真实 SQLite。
"""

import pytest

from server.core import task_manager as tm_mod
from server.core.task_manager import task_manager


@pytest.fixture
def fake_jobs(monkeypatch):
    """记录终态写入调用的 fake job 存储；track_context 内其余 db 交互一律 no-op。"""
    calls = {"create": [], "complete": [], "fail": [], "cancel": []}
    counter = {"n": 0}

    def fake_create_job(**kwargs):
        counter["n"] += 1
        job_id = f"job_{counter['n']}"
        calls["create"].append({"job_id": job_id, **kwargs})
        return {"id": job_id}

    monkeypatch.setattr(tm_mod, "create_job", fake_create_job)
    monkeypatch.setattr(tm_mod, "set_job_running", lambda job_id, message="": None)
    monkeypatch.setattr(tm_mod, "add_job_event", lambda *args, **kwargs: None)
    monkeypatch.setattr(tm_mod, "is_cancel_requested", lambda job_id: False)
    monkeypatch.setattr(
        tm_mod, "complete_job",
        lambda job_id, result=None, message="": calls["complete"].append(
            {"job_id": job_id, "result": result, "message": message}),
    )
    monkeypatch.setattr(
        tm_mod, "fail_job",
        lambda job_id, error="", message="": calls["fail"].append(
            {"job_id": job_id, "error": error, "message": message}),
    )
    monkeypatch.setattr(
        tm_mod, "cancel_job_record",
        lambda job_id, message="": calls["cancel"].append(
            {"job_id": job_id, "message": message}),
    )
    return calls


@pytest.mark.anyio
async def test_track_context_ok_false_marks_failed(fake_jobs):
    """执行方 set_result({"ok": False, "error": ...}) → 终态 failed，message 带错误摘要。"""
    async with task_manager.track_context(
        job_type="script_draft",
        title="第 1 章剧本生成",
        project="test_failstate_proj",
        kind="llm",
    ) as ctx:
        ctx.set_result({"ok": False, "error": "模型 token 超限：32768 上限内未生成任何正文"})

    assert len(fake_jobs["fail"]) == 1
    assert fake_jobs["complete"] == []
    rec = fake_jobs["fail"][0]
    assert rec["job_id"] == ctx.job_id
    assert rec["error"] == "模型 token 超限：32768 上限内未生成任何正文"
    assert rec["message"] == "第 1 章剧本生成 失败: 模型 token 超限：32768 上限内未生成任何正文"


@pytest.mark.anyio
async def test_track_context_ok_missing_marks_done(fake_jobs):
    """result 为 dict 但无 ok 键 → 维持既有「完成」行为不变。"""
    async with task_manager.track_context(
        job_type="storyboard_segment",
        title="第 1 章第 2 段分镜重出",
        project="test_failstate_proj",
        kind="llm",
    ) as ctx:
        ctx.set_result({"ep": 1, "segment_id": 2})

    assert len(fake_jobs["complete"]) == 1
    assert fake_jobs["fail"] == []
    rec = fake_jobs["complete"][0]
    assert rec["job_id"] == ctx.job_id
    assert rec["result"] == {"ep": 1, "segment_id": 2}
    assert rec["message"] == "第 1 章第 2 段分镜重出 完成"


@pytest.mark.anyio
async def test_track_context_ok_true_marks_done(fake_jobs):
    """ok 为 True → 维持既有「完成」行为不变。"""
    async with task_manager.track_context(
        job_type="script_refine",
        title="第 2 章剧本精修",
        project="test_failstate_proj",
        kind="llm",
    ) as ctx:
        ctx.set_result({"ok": True})

    assert len(fake_jobs["complete"]) == 1
    assert fake_jobs["fail"] == []
    rec = fake_jobs["complete"][0]
    assert rec["job_id"] == ctx.job_id
    assert rec["result"] == {"ok": True}
    assert rec["message"] == "第 2 章剧本精修 完成"