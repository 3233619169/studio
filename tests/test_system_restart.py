# -*- coding: utf-8 -*-
"""System restart endpoint: request bookkeeping without killing pytest."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from server.routers import system


@pytest.fixture(autouse=True)
def _reset_restart_state(monkeypatch):
    monkeypatch.setattr(system, "_restart_pending", False)
    monkeypatch.setattr(system, "_schedule_exit", lambda delay=1.0: None)
    yield
    monkeypatch.setattr(system, "_restart_pending", False)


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
