# -*- coding: utf-8 -*-
"""Durable job ledger: dedupe, cancel-before-register, paid-attempt guard, buffer."""

from __future__ import annotations

import time

from server.core import db
from server.core.job_events import JobEventBuffer


def test_active_dedupe_reuses_live_job(tmp_path):
    path = str(tmp_path / "dedupe.db")
    first, reused = db.create_or_attach_job(
        "script_generation",
        project="demo",
        ep=1,
        active_dedupe_key="script_gen:demo:1",
        max_attempts=1,
        kind="llm",
        db_path=path,
    )
    assert reused is False
    assert first["status"] == "queued"

    second, reused_again = db.create_or_attach_job(
        "script_generation",
        project="demo",
        ep=1,
        active_dedupe_key="script_gen:demo:1",
        max_attempts=1,
        kind="llm",
        db_path=path,
    )
    assert reused_again is True
    assert second["id"] == first["id"]

    # A terminal job releases the key, so the same stage can run again.
    db.complete_job(first["id"], result={"ok": True}, db_path=path)
    third, reused_after_done = db.create_or_attach_job(
        "script_generation",
        project="demo",
        ep=1,
        active_dedupe_key="script_gen:demo:1",
        max_attempts=1,
        kind="llm",
        db_path=path,
    )
    assert reused_after_done is False
    assert third["id"] != first["id"]


def test_client_request_id_is_stable(tmp_path):
    path = str(tmp_path / "request-id.db")
    job, _ = db.create_or_attach_job(
        "script_refine", client_request_id="req-abc", db_path=path
    )
    again, reused = db.create_or_attach_job(
        "script_refine", client_request_id="req-abc", db_path=path
    )
    assert reused is True
    assert again["id"] == job["id"]
    assert db.get_job(job["id"], db_path=path)["client_request_id"] == "req-abc"


def test_cancel_before_register_marks_job_cancelled(tmp_path):
    path = str(tmp_path / "cancel-race.db")
    result = db.cancel_by_id_or_request_id("late-req", "用户提前停止", db_path=path)
    assert result["found"] is False
    assert result["pending_recorded"] is True

    job, reused = db.create_or_attach_job(
        "script_generation",
        client_request_id="late-req",
        max_attempts=1,
        active_dedupe_key="script_gen:demo:9",
        db_path=path,
    )
    assert reused is False
    assert job["status"] == "cancelled"
    assert job["cancel_requested"] is True
    assert job["active_dedupe_key"] is None
    # The pending row is consumed: a later submit is not cancelled forever.
    later, _ = db.create_or_attach_job(
        "script_generation", client_request_id="late-req", db_path=path
    )
    assert later["id"] == job["id"]

    events = db.list_job_events(job["id"], db_path=path)
    assert events[0]["event_type"] == "cancelled"


def test_cancel_known_job_semantics(tmp_path):
    path = str(tmp_path / "cancel-known.db")
    queued, _ = db.create_or_attach_job(
        "asset_extract", client_request_id="req-q", db_path=path
    )
    result = db.cancel_by_id_or_request_id("req-q", "停止", db_path=path)
    assert result == {
        "found": True,
        "cancelled": True,
        "status": "cancelled",
        "job_id": queued["id"],
    }
    assert db.get_job(queued["id"], db_path=path)["status"] == "cancelled"

    running, _ = db.create_or_attach_job("asset_image", db_path=path)
    db.claim_job("worker-a", db_path=path)
    result = db.cancel_by_id_or_request_id(running["id"], "停止", db_path=path)
    # Running jobs stay running until the worker actually exits its coroutine.
    assert result["status"] == "cancelling"
    assert db.is_cancel_requested(running["id"], db_path=path) is True


def test_paid_job_never_requeued_after_lease_expiry(tmp_path):
    path = str(tmp_path / "paid.db")
    paid, _ = db.create_or_attach_job(
        "script_generation", max_attempts=1, db_path=path
    )
    claimed = db.claim_job("worker-a", lease_seconds=0.05, db_path=path)
    assert claimed["id"] == paid["id"]
    time.sleep(0.1)

    reaped = db.reap_expired_leases(db_path=path)
    assert reaped == 1

    stored = db.get_job(paid["id"], db_path=path)
    assert stored["status"] == "failed"
    assert "lease_expired" in stored["error"]
    assert db.claim_job("worker-b", db_path=path) is None

    events = db.list_job_events(paid["id"], db_path=path)
    assert events[-1]["event_type"] == "error"


def test_buffer_merges_deltas_and_orders_control_frames(tmp_path):
    path = str(tmp_path / "buffer.db")
    job, _ = db.create_or_attach_job("script_generation", db_path=path)
    buffer = JobEventBuffer(
        job["id"], job_type="script_generation", project="demo", ep=1, db_path=path
    )
    buffer.emit_delta("thinking", "深")
    buffer.emit_delta("thinking", "度思考")
    buffer.emit_delta("text", "第一句")
    buffer.emit("stage", {"stage": "script_draft"})
    buffer.emit_delta("text", "第二句")
    buffer.progress(0.5, "撰写中")
    buffer.emit("done", {"ok": True, "summary": "完成"})
    buffer.close()

    events = db.list_job_events(job["id"], db_path=path)
    types = [event["event_type"] for event in events]
    # queued status frame from create_or_attach_job, then buffered frames in order
    assert types == ["status", "thinking", "text", "stage", "text", "progress", "done"]
    merged = events[1]["data"]
    assert merged["text"] == "深度思考"
    assert merged["job_id"] == job["id"]
    assert merged["seq"] == 0
    assert events[-1]["data"]["ok"] is True


def test_global_task_events_skip_streaming_text(tmp_path):
    path = str(tmp_path / "global.db")
    job, _ = db.create_or_attach_job(
        "script_generation", project="demo", ep=1, db_path=path
    )
    buffer = JobEventBuffer(job["id"], job_type="script_generation", project="demo", ep=1, db_path=path)
    buffer.emit_delta("text", "正文" * 50)
    buffer.emit("progress", {"progress": 0.3}, message="写作中")
    buffer.close()

    items = db.list_global_task_events(0, project="demo", db_path=path)
    types = {item["event_type"] for item in items}
    assert "text" not in types
    assert {"status", "progress"} <= types
    assert all(item["job_type"] == "script_generation" for item in items)

    cursor = max(item["id"] for item in items)
    assert db.list_global_task_events(cursor, project="demo", db_path=path) == []


def test_worker_heartbeat_is_visible_and_expires(tmp_path):
    path = str(tmp_path / "heartbeat.db")
    db.upsert_worker_heartbeat("worker-1", pid=1234, hostname="host", concurrency=4, db_path=path)
    online = db.workers_online(window_sec=15, db_path=path)
    assert online and online[0]["worker_id"] == "worker-1"
    assert online[0]["active_count"] == 0

    # A worker that stopped beating is reported offline (15 s window in prod).
    import sqlalchemy as sa
    from server.db.models import WorkerHeartbeat
    from server.db.session import get_session_factory

    with get_session_factory(path)() as session, session.begin():
        session.execute(
            sa.update(WorkerHeartbeat)
            .where(WorkerHeartbeat.worker_id == "worker-1")
            .values(last_seen_at=time.time() - 120)
        )
    assert db.workers_online(window_sec=15, db_path=path) == []


def test_task_manager_cancel_marks_queued_job(tmp_path, monkeypatch):
    path = str(tmp_path / "tm-cancel.db")
    monkeypatch.setattr("server.core.db.get_default_db_path", lambda: path)
    from server.core.task_manager import TaskManager

    job = db.create_job("sample_job", db_path=path)
    tm = TaskManager()
    assert tm.cancel(job["id"]) is True
    stored = db.get_job(job["id"], db_path=path)
    assert stored["status"] == "cancelled"


def test_event_stream_replay_uses_monotonic_ids(tmp_path):
    path = str(tmp_path / "replay.db")
    job, _ = db.create_or_attach_job("system.echo", db_path=path)
    buffer = JobEventBuffer(job["id"], job_type="system.echo", db_path=path)
    for index in range(3):
        buffer.emit("progress", {"progress": index / 10})
    buffer.close()
    events = db.list_job_events(job["id"], db_path=path)
    ids = [event["id"] for event in events]
    assert ids == sorted(ids)
    assert all(isinstance(item, int) for item in ids)
