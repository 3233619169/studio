# -*- coding: utf-8 -*-
"""Worker pools, real cancellation and runner registry."""

from __future__ import annotations

import asyncio
import os
import time

import pytest

from server import worker_supervisor
from server.core import db
from server.job_runners import HANDLERS, register_handler
from server.worker import run_once, run_pool
from studio_core import llm_trace


def _make_job(tmp_path, handler: str, *, kind: str = "llm", dedupe: str = "",
              max_attempts: int = 1, db_name: str = "worker.db"):
    job, _reused = db.create_or_attach_job(
        handler,
        project="demo",
        payload={"handler": handler},
        db_path=str(tmp_path / db_name),
        max_attempts=max_attempts,
        kind=kind,
        active_dedupe_key=dedupe or None,
    )
    return job


def test_stage_handlers_are_registered():
    expected = {
        "script_generation",
        "script_refine",
        "asset_extract",
        "storyboard_stream",
        "storyboard_segment",
        "chapter_plan",
        "asset_image",
        "system.echo",
    }
    assert expected <= set(HANDLERS)


@pytest.mark.anyio
async def test_run_once_streams_and_completes_job(tmp_path):
    path = str(tmp_path / "once.db")

    @register_handler("test.stream_echo")
    async def _handler(ctx):
        for piece in ["第一段", "第二段"]:
            ctx.emit_delta("text", piece)
            await asyncio.sleep(0)
        ctx.progress(0.6, "处理中")
        return ctx.finish({"ok": True, "text": "第一段第二段"}, result={"ok": True})

    job = _make_job(tmp_path, "test.stream_echo", db_name="once.db")

    assert await run_once("worker-test", db_path=path) is True

    stored = db.get_job(job["id"], db_path=path)
    assert stored["status"] == "done"
    events = db.list_job_events(job["id"], db_path=path)
    types = [event["event_type"] for event in events]
    assert "done" in types
    text_events = [e for e in events if e["event_type"] == "text"]
    assert len(text_events) == 1  # 150ms/120字窗口把两条合并成一条
    assert text_events[0]["data"]["text"] == "第一段第二段"
    assert types.count("done") == 1


@pytest.mark.anyio
async def test_worker_sets_llm_trace_job_context_inside_handler_task(tmp_path, monkeypatch):
    trace_dir = tmp_path / "traces"
    monkeypatch.setenv(llm_trace.TRACE_DIR_ENV, str(trace_dir))
    monkeypatch.setenv(llm_trace.TRACE_ENV, "1")

    @register_handler("test.trace_context")
    async def _handler(ctx):
        trace_id = llm_trace.begin(
            stage="asset_extract",
            model="mock",
            messages=[{"role": "user", "content": "hi"}],
        )
        llm_trace.finish(trace_id, status="ok", raw_output="ok")
        return {"ok": True}

    job = _make_job(tmp_path, "test.trace_context", db_name="trace.db")
    assert await run_once("worker-trace", db_path=str(tmp_path / "trace.db")) is True

    traces = llm_trace.traces_for_job(job["id"])
    assert len(traces) == 1
    assert traces[0]["stage"] == "asset_extract"
    assert os.path.isfile(os.path.join(str(trace_dir), job["id"], traces[0]["trace_id"] + ".json"))
    assert not os.path.exists(os.path.join(str(trace_dir), "_adhoc", traces[0]["trace_id"] + ".json"))


@pytest.mark.anyio
async def test_cancel_interrupts_running_coroutine(tmp_path):
    path = str(tmp_path / "cancel.db")
    started = asyncio.Event()

    @register_handler("test.slow")
    async def _slow(ctx):
        started.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            raise
        return {"ok": True}

    job = _make_job(tmp_path, "test.slow", max_attempts=1, db_name="cancel.db")
    task = asyncio.create_task(run_once("worker-cancel", db_path=path))
    await asyncio.wait_for(started.wait(), timeout=2)

    began = time.time()
    result = db.request_cancel(job["id"], "用户点停止", db_path=path)
    assert result["status"] == "cancelling"
    await asyncio.wait_for(task, timeout=3)
    assert time.time() - began < 2.5

    stored = db.get_job(job["id"], db_path=path)
    assert stored["status"] == "cancelled"
    events = db.list_job_events(job["id"], db_path=path)
    assert any(event["event_type"] == "cancelled" for event in events)


@pytest.mark.anyio
async def test_pools_run_in_parallel_and_heartbeat_is_written(tmp_path):
    path = str(tmp_path / "pool.db")
    state = {"active": 0, "peak": 0, "done": 0}

    @register_handler("test.pool_job")
    async def _pool_job(ctx):
        state["active"] += 1
        state["peak"] = max(state["peak"], state["active"])
        try:
            await asyncio.sleep(0.25)
        finally:
            state["active"] -= 1
            state["done"] += 1
        return {"ok": True}

    for _ in range(3):
        db.create_or_attach_job(
            "test.pool_job", payload={"handler": "test.pool_job"},
            db_path=path, max_attempts=1, kind="image",
        )

    stop = asyncio.Event()
    runner = asyncio.create_task(
        run_pool("worker-pool", poll_interval=0.05, db_path=path,
                 limits={"llm": 1, "image": 2, "video": 0, "default": 0},
                 stop_event=stop)
    )
    deadline = time.time() + 3
    while state["done"] < 3 and time.time() < deadline:
        await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(runner, timeout=3)

    assert state["done"] == 3
    assert state["peak"] == 2  # image pool cap is 2, not 3

    heartbeats = db.workers_online(window_sec=15, db_path=path)
    assert any(row["worker_id"] == "worker-pool" for row in heartbeats)


@pytest.mark.anyio
async def test_unknown_handler_fails_without_crashing(tmp_path):
    path = str(tmp_path / "unknown.db")
    job, _ = db.create_or_attach_job(
        "no_such_stage", payload={}, db_path=path, max_attempts=1,
    )
    assert await run_once("worker-x", db_path=path) is True
    stored = db.get_job(job["id"], db_path=path)
    assert stored["status"] == "failed"
    assert "未注册" in (stored["error"] or "")


@pytest.mark.anyio
async def test_paid_job_lease_expiry_is_not_rerun(tmp_path):
    path = str(tmp_path / "paid-expire.db")
    job, _ = db.create_or_attach_job(
        "test.paid", payload={"handler": "test.paid"}, db_path=path, max_attempts=1,
    )
    db.claim_job("worker-a", lease_seconds=0.05, db_path=path)
    await asyncio.sleep(0.1)
    assert db.reap_expired_leases(db_path=path) >= 1
    stored = db.get_job(job["id"], db_path=path)
    assert stored["status"] == "failed"
    assert "lease_expired" in (stored["error"] or "")


@pytest.mark.anyio
async def test_worker_pool_exits_when_restart_requested(tmp_path, monkeypatch):
    monkeypatch.setattr(worker_supervisor, "worker_restart_requested", lambda worker_id: worker_id == "worker-restart")
    monkeypatch.setattr("server.worker.upsert_worker_heartbeat", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("server.worker.claim_job", lambda *_args, **_kwargs: pytest.fail("重启请求后不得领取新任务"))

    await asyncio.wait_for(
        run_pool(
            "worker-restart",
            poll_interval=0.01,
            db_path=str(tmp_path / "restart.db"),
            limits={"llm": 0, "image": 0, "video": 0, "default": 0},
        ),
        timeout=1,
    )

