# -*- coding: utf-8 -*-
"""Worker lease and execution behaviour."""

from __future__ import annotations

import asyncio
import time

import pytest
from sqlalchemy import update

from server.core import db
from server import worker
from server.db.models import Job
from server.db.session import get_session_factory
from server.job_runners.base import JobContext


def test_claim_is_exclusive_and_lease_expires(tmp_path):
    path = str(tmp_path / "lease.db")
    job = db.create_job("system.echo", payload={"handler": "system.echo"}, db_path=path)

    claimed = db.claim_job("worker-a", lease_seconds=0.05, db_path=path)
    assert claimed and claimed["id"] == job["id"]
    assert claimed["status"] == "running"
    assert claimed["lease_epoch"] == 1

    # B cannot claim a live lease; A can renew only its exact epoch.
    assert db.claim_job("worker-b", db_path=path) is None
    assert db.heartbeat_lease(
        job["id"], "worker-a", 0.05, db_path=path, lease_epoch=claimed["lease_epoch"]
    ) is True

    time.sleep(0.1)
    reclaimed = db.claim_job("worker-b", db_path=path)
    assert reclaimed and reclaimed["id"] == job["id"]
    assert reclaimed["attempts"] == 2
    assert reclaimed["lease_epoch"] == 2


def test_cancel_request_blocks_claim(tmp_path):
    path = str(tmp_path / "cancel.db")
    job = db.create_job("system.echo", payload={"handler": "system.echo"}, db_path=path)
    assert db.cancel_job_record(job["id"], db_path=path) is True
    assert db.claim_job("worker-a", db_path=path) is None


def test_worker_executes_echo(tmp_path):
    path = str(tmp_path / "worker.db")
    job = db.create_job(
        "system.echo",
        payload={"handler": "system.echo", "value": 7},
        db_path=path,
    )
    assert asyncio.run(worker.run_once("worker-test", db_path=path)) is True
    stored = db.get_job(job["id"], db_path=path)
    assert stored["status"] == "done"
    assert stored["result"]["echo"] == 7


def test_worker_unknown_handler_fails_job(tmp_path):
    path = str(tmp_path / "unknown.db")
    job = db.create_job("unknown", payload={"handler": "nope"}, db_path=path)
    assert asyncio.run(worker.run_once("worker-test", db_path=path)) is True
    stored = db.get_job(job["id"], db_path=path)
    assert stored["status"] == "failed"
    assert "未注册" in stored["error"]


def test_same_worker_new_epoch_rejects_late_terminal_and_release(tmp_path):
    path = str(tmp_path / "epoch.db")
    job = db.create_job("system.echo", max_attempts=3, db_path=path)
    first = db.claim_job("worker-a", lease_seconds=0.02, db_path=path)
    assert first and first["lease_epoch"] == 1
    time.sleep(0.04)

    second = db.claim_job("worker-a", db_path=path)
    assert second and second["lease_epoch"] == 2
    old = {"lease_owner": "worker-a", "lease_epoch": 1, "db_path": path}
    assert db.heartbeat_lease(job["id"], "worker-a", db_path=path, lease_epoch=1) is False
    assert db.release_lease(job["id"], "worker-a", lease_epoch=1, db_path=path) is False
    assert db.complete_job(job["id"], {"stale": True}, **old) is False
    assert db.fail_job(job["id"], "stale", **old) is False
    assert db.cancel_job_record(job["id"], **old) is False
    # Even the legacy no-fence call cannot overwrite a currently leased row.
    assert db.complete_job(job["id"], {"stale": True}, db_path=path) is False

    current = db.get_job(job["id"], db_path=path)
    assert current["status"] == "running"
    assert current["lease_owner"] == "worker-a"
    assert current["lease_epoch"] == 2
    assert db.complete_job(
        job["id"], {"current": True}, lease_owner="worker-a", lease_epoch=2, db_path=path
    ) is True


def test_explicit_internal_path_can_repair_leased_row(tmp_path):
    path = str(tmp_path / "internal.db")
    job = db.create_job("system.echo", db_path=path)
    db.claim_job("worker-a", db_path=path)
    assert db.complete_job(job["id"], db_path=path) is False
    assert db.complete_job(job["id"], {"repaired": True}, internal=True, db_path=path) is True


@pytest.mark.anyio
async def test_lease_loss_actively_cancels_handler(tmp_path, monkeypatch):
    path = str(tmp_path / "lost.db")
    monkeypatch.setattr(worker, "HEARTBEAT_SECONDS", 0.02)
    started = asyncio.Event()
    cancelled = asyncio.Event()

    @worker.register_handler("test.lease_lost")
    async def _handler(ctx):
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return {"ok": True}

    job = db.create_job("test.lease_lost", max_attempts=3, db_path=path)
    old_task = asyncio.create_task(worker.run_once("worker-old", db_path=path))
    await asyncio.wait_for(started.wait(), timeout=2)

    # Force expiry, then let a new worker take a higher epoch.
    with get_session_factory(path)() as session, session.begin():
        session.execute(
            update(Job).where(Job.id == job["id"]).values(lease_expires_at=time.time() - 1)
        )
    takeover = db.claim_job("worker-new", db_path=path)
    assert takeover and takeover["lease_epoch"] == 2

    await asyncio.wait_for(old_task, timeout=2)
    assert cancelled.is_set(), "lease loss must cancel the handler coroutine"
    current = db.get_job(job["id"], db_path=path)
    assert current["status"] == "running"
    assert current["lease_owner"] == "worker-new"
    assert current["lease_epoch"] == 2, "old worker must not write a terminal state"


def test_lost_lease_suppresses_stale_terminal_events(tmp_path):
    path = str(tmp_path / "stale-events.db")
    job = db.create_job("system.echo", db_path=path)
    ctx = JobContext(
        job_id=job["id"], worker_id="worker-old", lease_epoch=1, db_path=path
    )
    ctx.mark_lease_lost()
    ctx.finish({"ok": True})
    ctx.fail("stale failure")
    ctx.cancel_with({"cancelled": True})
    ctx.close()

    names = {event["event_type"] for event in db.list_job_events(job["id"], db_path=path)}
    assert names.isdisjoint({"done", "error", "cancelled"})
