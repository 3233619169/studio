# -*- coding: utf-8 -*-
"""System restart endpoint: request bookkeeping without killing pytest."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from server.core import job_submit
from server.routers import system


@pytest.fixture(autouse=True)
def _reset_restart_state(monkeypatch):
    monkeypatch.setattr(system, "_restart_pending", False)
    monkeypatch.setattr(system, "_schedule_exit", lambda delay=1.0: None)
    job_submit.set_worker_restart_pending(False)
    yield
    monkeypatch.setattr(system, "_restart_pending", False)
    job_submit.set_worker_restart_pending(False)


def test_restart_returns_new_instance_and_marks_pending():
    response = asyncio.run(system.restart_system())
    assert response["ok"] is True
    assert response["restarting"] is True
    assert response["instance_id"] == system.INSTANCE_ID
    assert system.restart_pending() is True


def test_restart_twice_is_conflict():
    asyncio.run(system.restart_system())
    with pytest.raises(HTTPException) as exc:
        asyncio.run(system.restart_system())
    assert exc.value.status_code == 409


def test_dev_mode_restart_uses_reload_trigger(monkeypatch):
    """开发模式不能走 exit 75：uvicorn reloader 父进程会吞掉子进程退出码。"""
    called = []
    monkeypatch.setenv("STUDIO_DEV_RELOAD", "1")
    monkeypatch.setattr(system, "_trigger_dev_reload", lambda: called.append("trigger"))
    asyncio.run(system.restart_system())
    assert called == ["trigger"]


def test_dev_reload_trigger_file_is_written(monkeypatch, tmp_path):
    monkeypatch.setattr(system, "get_workspace_root", lambda: str(tmp_path))
    path = system._trigger_dev_reload()
    assert path == str(tmp_path / ".studio" / "restart.trigger")
    with open(path, "r", encoding="utf-8") as f:
        assert f.read().strip()


def test_dev_reload_marker_detects_mode_without_env(monkeypatch, tmp_path):
    monkeypatch.delenv("STUDIO_DEV_RELOAD", raising=False)
    monkeypatch.setattr(system, "get_workspace_root", lambda: str(tmp_path))
    marker = tmp_path / ".studio" / "dev-reload.mode"
    marker.parent.mkdir(parents=True)
    marker.write_text("1", encoding="ascii")
    assert system._dev_reload_enabled() is True
    marker.unlink()
    assert system._dev_reload_enabled() is False


def test_restart_worker_requests_idle_worker_restart(monkeypatch):
    online = [{"worker_id": "worker-a", "pid": 43210, "hostname": "remote", "active_count": 0}]
    requested = []
    signaled = []
    monkeypatch.setattr(system, "workers_online", lambda: online)
    monkeypatch.setattr(system, "list_jobs", lambda **_kwargs: ([], 0))
    monkeypatch.setattr(system.worker_supervisor, "request_worker_restart", lambda ids: requested.append(ids))
    monkeypatch.setattr(system.worker_supervisor, "note_worker_restart", lambda: None)
    monkeypatch.setattr(system, "_signal_local_worker_processes", lambda workers: signaled.append(workers))

    response = asyncio.run(system.restart_worker())

    assert response == {
        "ok": True,
        "restarting": True,
        "worker_count": 1,
        "message": "Worker 重启已请求；API 与页面保持在线",
    }
    assert requested == [["worker-a"]]
    assert signaled == [online]
    assert job_submit.worker_restart_pending() is False


def test_restart_worker_rejects_nonempty_queue_and_clears_gate(monkeypatch):
    monkeypatch.setattr(system, "workers_online", lambda: [{"worker_id": "worker-a", "pid": 43210}])
    monkeypatch.setattr(system, "list_jobs", lambda status, limit: ([{"id": "job-1"}], 1) if status == "queued" else ([], 0))
    monkeypatch.setattr(system, "_signal_local_worker_processes", lambda _workers: pytest.fail("非空队列不得停止 Worker"))
    monkeypatch.setattr(system.worker_supervisor, "request_worker_restart", lambda _ids: pytest.fail("非空队列不得写重启标记"))

    with pytest.raises(HTTPException) as exc:
        asyncio.run(system.restart_worker())

    assert exc.value.status_code == 409
    assert "队列仍有" in exc.value.detail
    assert job_submit.worker_restart_pending() is False


def test_worker_restart_gate_blocks_new_submissions(monkeypatch):
    job_submit.set_worker_restart_pending(True)
    monkeypatch.setattr(job_submit, "workers_online", lambda **_kwargs: pytest.fail("重启闸门应先于心跳查询"))

    with pytest.raises(HTTPException) as exc:
        job_submit.ensure_worker_online()

    assert exc.value.status_code == 503
    assert exc.value.detail["code"] == "worker.restarting"
