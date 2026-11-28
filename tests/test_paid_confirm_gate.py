# -*- coding: utf-8 -*-
"""付费资产图必须持有单次确认令牌；缺令牌在调用供应商前拒绝。

Fail-Before-Spend 契约（2026-11-28）：look_uid / role 校验与 Worker 在线检查
都在 confirm_gate.consume 之前——参数不合法 422，令牌缺失才是 402，任何
前置失败都绝不核销一次性付费令牌。
"""
import asyncio

import pytest
from fastapi import HTTPException

from server.routers import assets
from server.routers.assets import GenerateAssetImageRequest


def test_asset_image_rejects_missing_confirm_token(tmp_path, monkeypatch):
    monkeypatch.setattr(assets, "get_active_project_dir", lambda _project: str(tmp_path))
    # Worker 熔断在付费门之前：先模拟在线 Worker，才能测到 402 这一层
    db_path = str(tmp_path / "gate.db")
    monkeypatch.setattr("server.core.db.get_default_db_path", lambda: db_path)
    from server.core import db as db_mod

    db_mod.upsert_worker_heartbeat("worker-test", db_path=db_path)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(assets.generate_asset_image(
            GenerateAssetImageRequest(code="CHR-001", look_uid="LK-000001", role="appearance", project="x")))
    # 参数合法但缺令牌：402 付费门拒绝（此时连 Worker 检查都已经通过）
    assert exc.value.status_code == 402
    assert exc.value.detail["code"] == "confirm_required"
    assert "confirm_token" in exc.value.detail["message"]


def test_asset_image_rejects_missing_look_uid_before_gate(tmp_path, monkeypatch):
    """缺 look_uid / role 是 422 且先于付费门：不给「先扣令牌再打回」留任何路径。"""
    monkeypatch.setattr(assets, "get_active_project_dir", lambda _project: str(tmp_path))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(assets.generate_asset_image(
            GenerateAssetImageRequest(code="CHR-001", project="x")))
    assert exc.value.status_code == 422
    assert exc.value.detail["code"] == "asset.validation.failed"


def test_asset_image_request_carries_token_and_view():
    body = GenerateAssetImageRequest(code="CHR-001", view="master", confirm_token="t")
    assert body.confirm_token == "t"
    assert body.view == "master"
