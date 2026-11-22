# -*- coding: utf-8 -*-
"""SQLAlchemy job repository contract."""

from __future__ import annotations

import sqlite3

from server.core import db


def test_create_get_complete_and_events(tmp_path):
    path = tmp_path / "jobs.db"
    job = db.create_job("demo", project="projects/2", payload={"x": 1}, db_path=str(path))
    assert job["status"] == "queued"
    assert job["payload"] == {"x": 1}

    assert db.set_job_running(job["id"], db_path=str(path)) is True
    assert db.update_job_progress(job["id"], 0.4, "half", db_path=str(path)) is True
    assert db.complete_job(job["id"], {"answer": 42}, db_path=str(path)) is True

    stored = db.get_job(job["id"], db_path=str(path))
    assert stored["status"] == "done"
    assert stored["progress"] == 1.0
    assert stored["result"] == {"answer": 42}

    events = db.list_job_events(job["id"], db_path=str(path))
    assert [event["event_type"] for event in events] == ["status", "status", "progress", "done"]


def test_idempotency_key_returns_same_job(tmp_path):
    path = str(tmp_path / "idem.db")
    first = db.create_job("demo", idempotency_key="once", db_path=path)
    second = db.create_job("demo", idempotency_key="once", db_path=path)
    assert first["id"] == second["id"]
    assert len(db.list_jobs(db_path=path)[0]) == 1


def test_list_filters_and_clear(tmp_path):
    path = str(tmp_path / "list.db")
    first = db.create_job("image", project="projects/1", ep=1, db_path=path)
    second = db.create_job("video", project="projects/2", ep=2, db_path=path)
    db.cancel_job_record(first["id"], db_path=path)

    items, total = db.list_jobs(project="projects/1", db_path=path)
    assert total == 1 and items[0]["id"] == first["id"]
    items, total = db.list_jobs(status="queued", db_path=path)
    assert total == 1 and items[0]["id"] == second["id"]

    assert db.clear_finished_jobs(db_path=path) == 1
    assert db.get_job(first["id"], db_path=path) is None


def test_schema_has_worker_columns(tmp_path):
    path = str(tmp_path / "schema.db")
    db.init_db(path)
    with sqlite3.connect(path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
    assert {"lease_owner", "lease_expires_at", "attempts", "cancel_requested"} <= columns
