# -*- coding: utf-8 -*-
"""Phase 3/5 传输层契约：可续传 SSE 游标、取消竞态、Worker 池与去重。"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from server.core import db  # noqa: E402
from server.routers.tasks import _parse_since_id  # noqa: E402


class _DummyRequest:
    def __init__(self, last_event_id: str | None = None) -> None:
        self.headers = {"last-event-id": last_event_id} if last_event_id else {}


def _job(db_path: str, **kwargs):
    params = dict(
        job_type="script_generation",
        project="demo",
        payload={"handler": "script_generation", "stage": "script_draft"},
        kind="llm",
        max_attempts=1,
        db_path=db_path,
    )
    params.update(kwargs)
    return db.create_or_attach_job(**params)


def test_sse_last_event_id_wins_and_bad_values_degrade(tmp_path):
    request = _DummyRequest("42")
    assert _parse_since_id(request, 7) == 42
    assert _parse_since_id(_DummyRequest("not-a-number"), 7) == 7
    assert _parse_since_id(_DummyRequest("-3"), 7) == 7
    assert _parse_since_id(_DummyRequest(), 0) == 0


def test_sse_resume_replays_only_missed_frames(tmp_path):
    db_path = str(tmp_path / "resume.db")
    job, reused = _job(db_path)
    assert reused is False
    db.append_job_events(
        job["id"],
        [("progress", None, {"text": f"chunk-{i}", "seq": i}) for i in range(1, 6)],
        db_path=db_path,
    )
    all_events = db.list_job_events(job["id"], db_path=db_path)
    assert len(all_events) >= 6  # 创建事件 + 5 条增量
    cursor = all_events[-3]["id"]

    resumed = db.list_job_events(job["id"], since_id=cursor, db_path=db_path)
    assert len(resumed) == 2
    assert resumed[0]["data"]["text"] == "chunk-4"
    assert resumed[1]["data"]["text"] == "chunk-5"

    # 游标超过最新 id：不重放旧帧
    assert db.list_job_events(job["id"], since_id=all_events[-1]["id"], db_path=db_path) == []


def test_cancel_before_register_wins_race(tmp_path):
    db_path = str(tmp_path / "cancel_race.db")
    request_id = "req-stop-then-submit"
    db.record_pending_cancel(request_id, reason="用户先点了停止", db_path=db_path)

    job, reused = _job(db_path, client_request_id=request_id, active_dedupe_key="script_gen:demo:1")
    assert reused is False
    assert job["status"] == "cancelled"
    assert job["message"] == "任务已被用户提前取消"
    assert job["cancel_requested"] is True

    # 同一 request id 再来一次：直接附着到已终态任务，不会复活
    again, reused_again = _job(db_path, client_request_id=request_id)
    assert reused_again is True
    assert again["id"] == job["id"]
    assert again["status"] == "cancelled"


def test_cancel_running_job_sets_flag_without_claiming_terminal(tmp_path):
    db_path = str(tmp_path / "cancel_live.db")
    job, _ = _job(db_path, active_dedupe_key="script_gen:demo:2")
    claimed = db.claim_job("worker-test", kinds=["llm"], db_path=db_path)
    assert claimed is not None and claimed["id"] == job["id"]

    result = db.cancel_by_id_or_request_id(job["id"], "用户取消", db_path=db_path)
    assert result["cancelled"] is True
    assert result["status"] == "cancelling"
    assert db.is_cancel_requested(job["id"], db_path=db_path) is True
    # 终态由 Worker 决定：取消请求只翻标志，不得提前把它写成 cancelled
    assert db.get_job(job["id"], db_path=db_path)["status"] == "running"


def test_dedupe_reuses_live_job_and_frees_key_on_terminal(tmp_path):
    db_path = str(tmp_path / "dedupe.db")
    key = "asset_extract:demo:1"
    first, reused = _job(db_path, job_type="asset_extract", active_dedupe_key=key)
    assert reused is False

    second, reused = _job(db_path, job_type="asset_extract", active_dedupe_key=key)
    assert reused is True
    assert second["id"] == first["id"]

    db.complete_job(first["id"], {"ok": True}, "done", db_path=db_path)
    row = db.get_job(first["id"], db_path=db_path)
    assert row["status"] == "done"
    third, reused = _job(db_path, job_type="asset_extract", active_dedupe_key=key)
    assert reused is False
    assert third["id"] != first["id"]


def test_claim_routes_by_kind_and_worker_heartbeat_visible(tmp_path):
    db_path = str(tmp_path / "pool.db")
    llm, _ = _job(db_path, job_type="script_generation", payload={"handler": "script_generation"})
    image, _ = _job(
        db_path,
        job_type="asset_image",
        payload={"handler": "asset_image"},
        kind="image",
    )

    # 只认 image 时不能拿到 llm 任务
    got = db.claim_job("w-img", kinds=["image"], db_path=db_path)
    assert got is not None and got["id"] == image["id"]
    assert db.claim_job("w-img", kinds=["image"], db_path=db_path) is None

    got_llm = db.claim_job("w-llm", kinds=["llm"], db_path=db_path)
    assert got_llm is not None and got_llm["id"] == llm["id"]

    db.upsert_worker_heartbeat("w-llm", concurrency=2, active_count=1, db_path=db_path)
    online = db.workers_online(db_path=db_path)
    assert any(item["worker_id"] == "w-llm" for item in online)


def test_paid_job_expired_lease_never_requeues(tmp_path):
    db_path = str(tmp_path / "lease.db")
    job, _ = _job(db_path, job_type="asset_image", payload={"handler": "asset_image"}, kind="image")
    claimed = db.claim_job("w-dead", lease_seconds=-1, kinds=["image"], db_path=db_path)
    assert claimed is not None and claimed["id"] == job["id"]
    assert claimed["attempts"] == 1

    touched = db.reap_expired_leases(db_path=db_path)
    assert touched >= 1
    row = db.get_job(job["id"], db_path=db_path)
    assert row["status"] == "failed", "付费任务租约过期只能失败，不得重新排队扣两次钱"
