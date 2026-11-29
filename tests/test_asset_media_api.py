# -*- coding: utf-8 -*-
"""tests/test_asset_media_api.py — C-MEDIA-API@1 / C-ASSET-WORKER@1 / C-OBJECTS-ROUTE@1。"""

from __future__ import annotations

import asyncio
import hashlib
import io
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from server import worker
from server.app import create_app
from server.core import db
from server.core.provider_router import ProviderRouter
from server.routers import assets as assets_router
from server.settings import get_settings
from studio_core import asset_media, asset_store, confirm_gate
from studio_core.contracts import AssetMediaItemResponse


def _png_bytes(width: int = 32, height: int = 18, color=(20, 40, 80)) -> bytes:
    img = Image.new("RGB", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _setup_project(tmp_path: Path) -> tuple[str, str, str]:
    proj = str(tmp_path / "media_api_proj")
    os.makedirs(os.path.join(proj, "assets", "objects"), exist_ok=True)
    asset_store.mutate_batch(
        proj,
        expected_revision=0,
        ops=[
            {
                "op": "add_identity",
                "entity_id": "ENT-CHR-001",
                "base_code": "CHR-001",
                "kind": "character",
                "canonical_name": "林渊",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "base",
                "label": "常服",
                "from": {"chapter": 1},
                "design_text": "青衣",
            },
            {
                "op": "add_identity",
                "entity_id": "ENT-SCN-001",
                "base_code": "SCN-001",
                "kind": "scene",
                "canonical_name": "客栈",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-SCN-001",
                "variant_type": "base",
                "label": "日景",
                "from": {"chapter": 1},
                "design_text": "木质二楼",
            },
        ],
    )
    reg = asset_store.load_registry(proj, strict=True)
    chr_base = next(
        u for u, lk in reg.looks.items() if lk.entity_id == "ENT-CHR-001" and lk.variant_type == "base"
    )
    scn_base = next(
        u for u, lk in reg.looks.items() if lk.entity_id == "ENT-SCN-001" and lk.variant_type == "base"
    )
    return proj, chr_base, scn_base


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _upload(
    client: TestClient,
    proj: str,
    look_uid: str,
    *,
    role: str = "appearance",
    data: bytes | None = None,
    provider_policy: str = "anime",
    path: str = "/api/assets/upload-replace",
):
    payload = _png_bytes() if data is None else data
    return client.post(
        path,
        files={"file": ("photo.png", payload, "image/png")},
        data={
            "look_uid": look_uid,
            "role": role,
            "provider_policy": provider_policy,
            "project": proj,
        },
    )


def test_upload_replace_reuses_object_and_bumps_version(client, tmp_path):
    proj, chr_base, _scn_base = _setup_project(tmp_path)
    png = _png_bytes(20, 12, (30, 60, 90))

    r1 = _upload(client, proj, chr_base, data=png)
    assert r1.status_code == 200, r1.text
    item = AssetMediaItemResponse.model_validate(r1.json())
    assert item.look_uid == chr_base
    assert item.role == "appearance"
    # C-INGEST-AUTO-APPROVE@1：上传即自动生效（approved + accepted），hero 角色直接成为主图
    assert item.status == "approved"
    assert item.reviewed_at
    assert item.is_hero is True
    assert item.version == 1
    assert item.sha256 == hashlib.sha256(png).hexdigest()
    assert item.file.startswith("assets/objects/")
    assert os.path.isfile(os.path.join(proj, item.file.replace("/", os.sep)))
    assert item.video_ready is True

    # 同字节：复用对象文件、media_id 新、version+1；新版本抢占 hero，旧条目保留 approved
    r2 = _upload(client, proj, chr_base, data=png, path="/api/assets/upload")
    assert r2.status_code == 200, r2.text
    item2 = AssetMediaItemResponse.model_validate(r2.json())
    assert item2.media_id != item.media_id
    assert item2.version == 2
    assert item2.file == item.file
    assert item2.sha256 == item.sha256
    assert item2.status == "approved"
    assert item2.is_hero is True
    assert item2.video_ready is True
    entries = asset_media.index(proj)[chr_base]["appearance"]
    assert [e["status"] for e in entries] == ["approved", "approved"]
    assert [e["is_hero"] for e in entries] == [False, True]

    r_empty = _upload(client, proj, chr_base, data=b"")
    assert r_empty.status_code == 400
    assert r_empty.json()["detail"]["code"] == "asset.media.empty"


def test_review_approve_idempotent_hero_and_guards(client, tmp_path):
    proj, chr_base, _scn_base = _setup_project(tmp_path)
    item = AssetMediaItemResponse.model_validate(_upload(client, proj, chr_base).json())
    assert item.status == "approved"
    assert item.is_hero is True

    # 同 media_id + 同决策重复审图：hero 不重复交换，仍只有一条 approved
    body = {
        "project": proj,
        "look_uid": chr_base,
        "media_id": item.media_id,
        "decision": "approve",
    }
    r = client.post("/api/assets/review", json=body)
    assert r.status_code == 200, r.text
    reviewed = AssetMediaItemResponse.model_validate(r.json())
    assert reviewed.status == "approved"
    assert reviewed.video_ready is True

    r_again = client.post("/api/assets/review", json={**body, "decision": "approved"})
    assert r_again.status_code == 200, r_again.text
    entries = asset_media.index(proj)[chr_base]["appearance"]
    assert sum(1 for e in entries if e["status"] == "approved") == 1
    assert next(e for e in entries if e["media_id"] == item.media_id)["is_hero"] is True

    r_hero = client.post(
        "/api/assets/set-hero",
        json={"project": proj, "look_uid": chr_base, "media_id": item.media_id},
    )
    assert r_hero.status_code == 200, r_hero.text
    assert AssetMediaItemResponse.model_validate(r_hero.json()).video_ready is True

    # 未 approved 条目不能设为 hero -> 422 原样透传 code：
    # 上传即自动生效后，先 reject 制造非 approved 条目再验证 guard
    fresh = AssetMediaItemResponse.model_validate(
        _upload(client, proj, chr_base, data=_png_bytes(32, 18, (200, 120, 40))).json()
    )
    r_fresh_reject = client.post(
        "/api/assets/review",
        json={"project": proj, "look_uid": chr_base, "media_id": fresh.media_id, "decision": "reject"},
    )
    assert r_fresh_reject.status_code == 200, r_fresh_reject.text
    assert r_fresh_reject.json()["status"] == "rejected"

    r_guard = client.post(
        "/api/assets/set-hero",
        json={"project": proj, "look_uid": chr_base, "media_id": fresh.media_id},
    )
    assert r_guard.status_code == 422
    assert r_guard.json()["detail"]["code"] == "asset.media.hero_requires_approved"

    r_reject = client.post("/api/assets/review", json={**body, "decision": "reject"})
    assert r_reject.status_code == 200
    assert r_reject.json()["status"] == "rejected"
    assert r_reject.json()["video_ready"] is False


def test_check_gc_report_and_repair_routes(client, tmp_path):
    proj, chr_base, _scn_base = _setup_project(tmp_path)
    item = AssetMediaItemResponse.model_validate(_upload(client, proj, chr_base).json())
    obj_path = os.path.join(proj, item.file.replace("/", os.sep))

    r_check = client.get("/api/assets/check", params={"project": proj})
    assert r_check.status_code == 200, r_check.text
    assert "media_revision" in r_check.json()

    r_report = client.get("/api/assets/gc-report", params={"project": proj})
    assert r_report.status_code == 200, r_report.text
    report = r_report.json()
    assert report["unreferenced_objects"] == []
    assert any(o["file"] == item.file for o in report.get("orphan_objects", [])) is False

    r_gc = client.post("/api/assets/gc", json={"project": proj, "confirm": False})
    assert r_gc.status_code == 200, r_gc.text
    assert r_gc.json()["confirmed"] is False
    assert r_gc.json()["deleted"] == []
    assert os.path.isfile(obj_path)

    r_repair = client.post("/api/assets/repair", json={"project": proj, "dry_run": True})
    assert r_repair.status_code == 200, r_repair.text


def test_generate_image_confirm_gate_then_enqueue(client, tmp_path, monkeypatch):
    proj, chr_base, _scn_base = _setup_project(tmp_path)
    # Worker 熔断先于付费门：路由测试必须先模拟一个在线 Worker（Fail-Before-Spend 夹具）。
    monkeypatch.setattr(
        "server.core.db.get_default_db_path", lambda: str(tmp_path / "gate.db")
    )
    db.upsert_worker_heartbeat("worker-test", db_path=str(tmp_path / "gate.db"))
    captured: list[dict] = []

    def fake_create_job(**kwargs):
        captured.append(kwargs)
        return {
            "id": "JOB-ASSET-1",
            "type": kwargs["job_type"],
            "project": kwargs.get("project"),
            "status": "queued",
            "progress": 0.0,
            "message": kwargs.get("message"),
            "created_at": 1.0,
            "updated_at": 1.0,
            "payload": kwargs.get("payload") or {},
        }

    monkeypatch.setattr(assets_router, "create_job", fake_create_job)

    missing = client.post(
        "/api/assets/generate-image",
        json={"project": proj, "look_uid": chr_base, "role": "appearance"},
    )
    assert missing.status_code == 402
    assert missing.json()["detail"]["code"] == "confirm_required"
    assert captured == []

    def issue_token() -> str:
        return confirm_gate.issue(proj, "asset-image", {"code": None, "view": "master"})["token"]

    body = {
        "project": proj,
        "look_uid": chr_base,
        "role": "appearance",
        "prompt": "青衫书生",
        "prompt_sha": "abc123",
        "model": "flux-dev",
        "attempt": 1,
    }
    r1 = client.post("/api/assets/generate-image", json={**body, "confirm_token": issue_token()})
    assert r1.status_code == 200, r1.text
    assert r1.json()["ok"] is True
    assert r1.json()["job"]["type"] == "asset_image"

    kwargs = captured[0]
    payload = kwargs["payload"]
    assert payload["handler"] == "asset_image"
    assert os.path.normcase(payload["project_dir"]) == os.path.normcase(os.path.realpath(proj))
    assert payload["look_uid"] == chr_base
    assert payload["role"] == "appearance"
    assert payload["prompt"] == "青衫书生"
    assert payload["prompt_sha"] == "abc123"
    assert payload["model"] == "flux-dev"
    assert payload["attempt"] == 1
    assert payload["provider_policy"] == "trusted_model_output"
    # 新契约：不再生成跨终态的静态 idempotency_key（否则同一造型永远无法重抽）；
    # 未传 client_request_id 时不设幂等键，同造型并行的去重交给 active_dedupe_key。
    assert kwargs.get("idempotency_key") is None
    assert kwargs.get("client_request_id") is None
    assert kwargs["project"] == os.path.basename(os.path.realpath(proj))
    assert kwargs["message"] == f"资产生图: {chr_base}"

    # 没有跨终态锁：同样的参数再来一次是全新的任务（各自带各的确认令牌）。
    r2 = client.post("/api/assets/generate-image", json={**body, "confirm_token": issue_token()})
    assert r2.status_code == 200, r2.text
    assert captured[1].get("idempotency_key") is None
    assert captured[1] is not captured[0]


def test_create_job_idempotency_key_returns_existing_row(tmp_path):
    path = str(tmp_path / "asset_jobs.db")
    j1 = db.create_job("asset_image", payload={"handler": "asset_image"}, idempotency_key="sha256:dup", db_path=path)
    j2 = db.create_job("asset_image", payload={"handler": "asset_image"}, idempotency_key="sha256:dup", db_path=path)
    assert j1["id"] == j2["id"]


def test_asset_image_worker_mocks_provider(tmp_path, monkeypatch):
    proj, chr_base, _scn_base = _setup_project(tmp_path)
    png = _png_bytes(24, 24, (10, 90, 200))

    async def fake_generate_image(self, prompt, size="1024x1024", model=None):
        return png

    monkeypatch.setattr(ProviderRouter, "generate_image", fake_generate_image)

    path = str(tmp_path / "asset_worker.db")
    job = db.create_job(
        "asset_image",
        payload={
            "handler": "asset_image",
            "project_dir": proj,
            "look_uid": chr_base,
            "role": "appearance",
            "prompt": "青衫书生",
            "prompt_sha": "abc123",
            "model": "",
            "attempt": 1,
            "provider_policy": "trusted_model_output",
        },
        db_path=path,
    )
    assert asyncio.run(worker.run_once("worker-test", db_path=path)) is True

    stored = db.get_job(job["id"], db_path=path)
    assert stored["status"] == "done"
    result = stored["result"]
    assert result["ok"] is True
    assert result["job_id"] == job["id"]
    media = result["media"]
    assert media["look_uid"] == chr_base
    assert media["role"] == "appearance"
    # C-INGEST-AUTO-APPROVE@1：worker 生图入库即自动生效并抢占主图
    assert media["status"] == "approved"
    assert media["is_hero"] is True
    assert media["video_ready"] is True
    assert media["sha256"] == hashlib.sha256(png).hexdigest()
    assert os.path.isfile(os.path.join(proj, media["file"].replace("/", os.sep)))


def test_merge_cast_and_split_routes(client, tmp_path):
    proj, chr_base, _scn_base = _setup_project(tmp_path)

    merge = client.post("/api/assets/merge-cast", json={"project": proj, "merge_id": "merge-missing"})
    assert merge.status_code == 200, merge.text
    assert merge.json()["idempotent"] is True

    split = client.post(
        "/api/assets/split",
        json={
            "project": proj,
            "source_entity_id": "ENT-CHR-001",
            "new_canonical": "林渊（分身）",
            "clone_look_uids": [chr_base],
        },
    )
    assert split.status_code == 200, split.text
    assert split.json()["idempotent"] is False
    assert split.json()["revision"] >= 2


def test_assets_objects_route_auth_and_404(tmp_path, monkeypatch):
    proj, _chr_base, _scn_base = _setup_project(tmp_path)
    png = _png_bytes()
    sha = hashlib.sha256(png).hexdigest()
    with open(os.path.join(proj, "assets", "objects", f"{sha}.png"), "wb") as f:
        f.write(png)

    monkeypatch.setattr("server.app.get_active_project_dir", lambda *_a, **_k: proj)
    public_client = TestClient(create_app())
    assert public_client.get(f"/assets/objects/{sha}.png").status_code == 200
    assert public_client.get("/assets/objects/not-a-sha.png").status_code == 404
    assert public_client.get("/assets/objects/..%2Fref%2Ffoo.png").status_code in (404, 422)

    settings = get_settings()
    old_auth = settings.auth_enabled
    settings.auth_enabled = True
    try:
        auth_client = TestClient(create_app())
        assert auth_client.get(f"/assets/objects/{sha}.png").status_code == 401
    finally:
        settings.auth_enabled = old_auth

def test_assets_objects_route_scopes_by_project(tmp_path, monkeypatch):
    """C-OBJECTS-ROUTE@1：`project`/`drama` 查询参数切换剧目目录，缺省回退激活项目。"""
    proj, _chr_base, _scn_base = _setup_project(tmp_path)
    other = str(tmp_path / "media_api_other_proj")
    os.makedirs(os.path.join(other, "assets", "objects"), exist_ok=True)
    png = _png_bytes()
    sha = hashlib.sha256(png).hexdigest()
    with open(os.path.join(other, "assets", "objects", f"{sha}.png"), "wb") as f:
        f.write(png)

    # 模拟激活项目为 proj；显式传剧目名时应切换到对应剧目目录
    monkeypatch.setattr(
        "server.app.get_active_project_dir",
        lambda name=None: other if name == other else proj,
    )
    client = TestClient(create_app())
    # 不带参数：回退激活项目 proj，对象文件不在 proj 下 -> 404
    assert client.get(f"/assets/objects/{sha}.png").status_code == 404
    # 显式 project=other：命中 other 剧目目录下的对象文件
    assert client.get(f"/assets/objects/{sha}.png", params={"project": other}).status_code == 200
    # drama 别名等价
    assert client.get(f"/assets/objects/{sha}.png", params={"drama": other}).status_code == 200
    # 未知剧目名按激活项目解析 -> 404
    assert client.get(f"/assets/objects/{sha}.png", params={"project": "unknown-drama"}).status_code == 404