# -*- coding: utf-8 -*-
"""tests/test_worker_offline_gate.py — Worker 离线熔断（Dead-Queue Fail-Fast）契约。

覆盖三条硬边界：
1. 没有活跃 Worker 时，`submit_job` 系路由与 `/api/assets/generate-image` 一律 503
   `worker.offline`，不写注定卡死的 queued 行；
2. 生图路由 Fail-Before-Spend：校验失败 / Worker 离线绝不核销 confirm_token；
3. 健康检查与 `/api/tasks/list` 如实上报 `worker_online` / `worker_count`。
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.core import db
from studio_core import confirm_gate


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    """每个测试独占一份 SQLite 台账（默认路径按需重定向到 tmp）。"""
    path = str(tmp_path / "gate.db")
    monkeypatch.setattr("server.core.db.get_default_db_path", lambda: path)
    return path


@pytest.fixture
def client():
    return TestClient(create_app())


def _go_online(db_path: str) -> None:
    db.upsert_worker_heartbeat("worker-test", pid=1, hostname="test", db_path=db_path)


def _make_project(tmp_path) -> str:
    """get_active_project_dir 只认盘上存在的目录：与生图路由的项目解析同口径。"""
    proj = str(tmp_path / "proj")
    os.makedirs(os.path.join(proj, "assets", "objects"), exist_ok=True)
    return proj


def test_submit_job_offline_rejects_503_and_writes_no_job(client, isolated_db):
    resp = client.post(
        "/api/assets/extract/jobs",
        json={"project": "demo", "chapter": 1},
    )
    assert resp.status_code == 503
    detail = resp.json()["detail"]
    assert detail["code"] == "worker.offline"
    assert "start_worker" in detail["message"]
    # Dead-Queue 熔断：绝不允许向 SQLite 插入注定卡死的 queued 记录
    assert db.list_jobs(db_path=isolated_db)[1] == 0


def test_submit_job_online_after_heartbeat_succeeds(client, isolated_db):
    _go_online(isolated_db)
    resp = client.post(
        "/api/assets/extract/jobs",
        json={"project": "demo", "chapter": 1, "client_request_id": "req-online-1"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True
    items, _total = db.list_jobs(db_path=isolated_db)
    assert len(items) == 1


def test_generate_asset_image_offline_rejects_before_spend(client, isolated_db, tmp_path):
    proj = _make_project(tmp_path)
    token = confirm_gate.issue(proj, "asset-image", {"code": None, "view": "master"})["token"]

    resp = client.post(
        "/api/assets/generate-image",
        json={
            "project": proj,
            "look_uid": "LK-000001",
            "role": "appearance",
            "confirm_token": token,
        },
    )
    assert resp.status_code == 503
    assert resp.json()["detail"]["code"] == "worker.offline"
    # 不写 job、不消耗令牌：Worker 回来后同一令牌必须仍然可用
    assert db.list_jobs(db_path=isolated_db)[1] == 0

    _go_online(isolated_db)
    retry = client.post(
        "/api/assets/generate-image",
        json={
            "project": proj,
            "look_uid": "LK-000001",
            "role": "appearance",
            "confirm_token": token,
            "client_request_id": "req-retry-1",
        },
    )
    assert retry.status_code == 200, retry.text
    assert retry.json()["ok"] is True


def test_generate_asset_image_validates_before_consuming_token(client, isolated_db, tmp_path):
    """look_uid / role 缺失 422 先于 confirm_gate.consume：令牌不被核销。"""
    proj = _make_project(tmp_path)
    _go_online(isolated_db)
    token = confirm_gate.issue(proj, "asset-image", {"code": None, "view": "master"})["token"]

    missing = client.post(
        "/api/assets/generate-image",
        json={"project": proj, "confirm_token": token},
    )
    assert missing.status_code == 422
    assert missing.json()["detail"]["code"] == "asset.validation.failed"

    good = client.post(
        "/api/assets/generate-image",
        json={
            "project": proj,
            "look_uid": "LK-000001",
            "role": "appearance",
            "confirm_token": token,
            "client_request_id": "req-after-422",
        },
    )
    assert good.status_code == 200, good.text
    assert good.json()["ok"] is True


def test_generate_asset_image_client_request_id_idempotent_then_rework(client, isolated_db, tmp_path):
    """同一次提交幂等附着；任务到终态后（active_dedupe_key 释放）立即可重抽。"""
    proj = _make_project(tmp_path)
    _go_online(isolated_db)

    def _submit(request_id: str, token: str):
        return client.post(
            "/api/assets/generate-image",
            json={
                "project": proj,
                "look_uid": "LK-000001",
                "role": "appearance",
                "confirm_token": token,
                "client_request_id": request_id,
            },
        )

    first = _submit("req-same-1", confirm_gate.issue(proj, "asset-image", {"code": None, "view": "master"})["token"])
    assert first.status_code == 200, first.text
    job_id = first.json()["job_id"]

    # 同一 client_request_id 重复提交：附着同一任务（不二次扣费）
    again = _submit("req-same-1", confirm_gate.issue(proj, "asset-image", {"code": None, "view": "master"})["token"])
    assert again.status_code == 200, again.text
    assert again.json()["job_id"] == job_id

    # 终态后同造型重抽（新 client_request_id）：不再被跨终态 idempotency_key 锁死
    db.complete_job(job_id, {"ok": True}, "done", db_path=isolated_db)
    rework = _submit("req-rework-1", confirm_gate.issue(proj, "asset-image", {"code": None, "view": "master"})["token"])
    assert rework.status_code == 200, rework.text
    assert rework.json()["job_id"] != job_id


def test_health_and_tasks_list_report_worker_liveness(client, isolated_db):
    offline_health = client.get("/api/system/health")
    assert offline_health.status_code == 200
    body = offline_health.json()
    assert body["worker_online"] is False
    assert body["worker_count"] == 0

    offline_tasks = client.get("/api/tasks/list")
    assert offline_tasks.status_code == 200
    assert offline_tasks.json()["worker_online"] is False
    assert offline_tasks.json()["worker_count"] == 0

    _go_online(isolated_db)
    online_health = client.get("/api/system/health")
    assert online_health.json()["worker_online"] is True
    assert online_health.json()["worker_count"] == 1

    online_tasks = client.get("/api/tasks/list")
    assert online_tasks.json()["worker_online"] is True
    assert online_tasks.json()["worker_count"] == 1
