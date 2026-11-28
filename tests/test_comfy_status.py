# -*- coding: utf-8 -*-
"""ComfyUI status must probe the configured endpoint, not return a constant."""

from __future__ import annotations

import httpx
from fastapi.testclient import TestClient

from server.app import create_app


def test_comfy_status_reports_online(monkeypatch):
    seen: list[str] = []

    async def fake_get(self, url, *args, **kwargs):
        seen.append(str(url))
        return httpx.Response(
            200,
            json={"system": {"comfyui_version": "test"}},
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    client = TestClient(create_app())
    response = client.get("/api/comfy/status")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["online"] is True
    assert body["system_stats"]["system"]["comfyui_version"] == "test"
    assert seen and seen[0].endswith("/system_stats")


def test_comfy_test_accepts_explicit_url(monkeypatch):
    seen: list[str] = []

    async def fake_get(self, url, *args, **kwargs):
        seen.append(str(url))
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    client = TestClient(create_app())
    response = client.post("/api/comfy/test", json={"comfy_url": "127.0.0.1:9191"})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["url"] == "http://127.0.0.1:9191"
    assert seen == ["http://127.0.0.1:9191/system_stats"]
