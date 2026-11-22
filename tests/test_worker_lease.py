# -*- coding: utf-8 -*-
"""Worker lease and execution behaviour."""

from __future__ import annotations

import asyncio
import time

from server.core import db
from server import worker


def test_claim_is_exclusive_and_lease_expires(tmp_path):
    path = str(tmp_path / "lease.db")
    job = db.create_job("system.echo", payload={"handler": "system.echo"}, db_path=path)

    claimed = db.claim_job("worker-a", lease_seconds=0.05, db_path=path)
    assert claimed and claimed["id"] == job["id"]
    assert claimed["status"] == "running"

    # B cannot claim a live lease; A can renew it.
    assert db.claim_job("worker-b", db_path=path) is None
    assert db.heartbeat_lease(job["id"], "worker-a", 0.05, db_path=path) is True

    time.sleep(0.1)
    reclaimed = db.claim_job("worker-b", db_path=path)
    assert reclaimed and reclaimed["id"] == job["id"]
    assert reclaimed["attempts"] == 2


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
