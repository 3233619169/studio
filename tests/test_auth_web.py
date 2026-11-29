"""Web single-user auth: login rate limit, cookie session, public health."""

from __future__ import annotations

from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError

from server.app import create_app
from server.security import hash_password
from server.settings import Settings


def _app(monkeypatch, tmp_path, enabled=True, max_upload_mb=200, deployment_mode="local"):
    settings = Settings(
        auth_enabled=enabled,
        auth_username="studio",
        auth_password_hash=hash_password("correct-horse"),
        session_secret="test-secret",
        workspace_root=str(tmp_path),
        database_url=f"sqlite:///{tmp_path / 'auth.db'}",
        max_upload_mb=max_upload_mb,
        deployment_mode=deployment_mode,
    )
    monkeypatch.setattr("server.app.get_settings", lambda: settings)
    monkeypatch.setattr("server.routers.auth.get_settings", lambda: settings)
    return create_app()


def test_auth_enabled_rejects_missing_password_hash():
    with pytest.raises(ValidationError, match="STUDIO_AUTH_PASSWORD_HASH"):
        Settings(auth_enabled=True, session_secret="test-secret")


def test_auth_enabled_rejects_placeholder_session_secret():
    with pytest.raises(ValidationError, match="STUDIO_SESSION_SECRET"):
        Settings(
            auth_enabled=True,
            auth_password_hash=hash_password("correct-horse"),
            session_secret="change-me-to-a-long-random-string",
        )


def test_public_mode_refuses_to_start_without_auth(monkeypatch, tmp_path):
    with pytest.raises(RuntimeError, match="refusing to expose"):
        _app(monkeypatch, tmp_path, enabled=False, deployment_mode="public")


def test_health_is_public_when_auth_enabled(monkeypatch, tmp_path):
    client = TestClient(_app(monkeypatch, tmp_path, enabled=True))
    response = client.get("/api/system/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["auth_enabled"] is True
    assert body["instance_id"]
    assert body["restarting"] is False
    alias = client.get("/api/health")
    assert alias.status_code == 200
    assert alias.json() == body


def test_protected_route_requires_login(monkeypatch, tmp_path):
    client = TestClient(_app(monkeypatch, tmp_path, enabled=True))
    response = client.get("/api/dramas/list")
    assert response.status_code == 401
    assert response.json()["detail"] == "未登录"


def test_upload_limit_rejects_oversized_body(monkeypatch, tmp_path):
    client = TestClient(_app(monkeypatch, tmp_path, enabled=False, max_upload_mb=1))
    response = client.post(
        "/api/auth/login",
        content=b"x",
        headers={"content-length": str(2 * 1024 * 1024)},
    )
    assert response.status_code == 413


def test_login_sets_session_and_me_returns_user(monkeypatch, tmp_path):
    client = TestClient(_app(monkeypatch, tmp_path, enabled=True))

    bad = client.post("/api/auth/login", json={"username": "studio", "password": "wrong"})
    assert bad.status_code == 401

    good = client.post(
        "/api/auth/login", json={"username": "studio", "password": "correct-horse"}
    )
    assert good.status_code == 200
    assert good.json()["ok"] is True
    assert good.json()["user"] == "studio"
    assert "studio_session" in good.cookies

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["user"] == "studio"

    logout = client.post("/api/auth/logout")
    assert logout.status_code == 200
    me_after = client.get("/api/auth/me")
    assert me_after.status_code == 200
    assert me_after.json()["user"] is None
