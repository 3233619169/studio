# -*- coding: utf-8 -*-
"""tests/test_asset_api.py — /list /mutate /proposals/resolve /list/extract 与 /assets/objects 鉴权测试。"""

import asyncio
import hashlib
import json
from pathlib import Path

from fastapi.testclient import TestClient

from server.app import create_app
from server.settings import get_settings
from studio_core import asset_migrate, asset_store
from studio_core.contracts import AssetListResponse, NameEntry, Proposal
from tests._stage_runner import run_stage_events


def _seed_project(tmp_path: Path) -> Path:
    proj = tmp_path / "drama_api"
    (proj / "assets" / "objects").mkdir(parents=True)
    asset_store.ensure_empty_v2(str(proj))
    asset_store.mutate_batch(
        str(proj),
        expected_revision=0,
        ops=[
            {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001", "kind": "character", "canonical_name": "叶飞"},
            {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base", "label": "常服", "from": {"chapter": 1}, "design_text": "青衫"},
        ],
    )
    return proj


def test_list_mutate_revision_409_and_validation_422(tmp_path):
    proj = _seed_project(tmp_path)
    client = TestClient(create_app())

    r = client.get("/api/assets/list", params={"project": str(proj), "chapter": 1})
    assert r.status_code == 200, r.text
    parsed = AssetListResponse.model_validate(r.json())
    assert parsed.revision == 1
    assert [i.base_code for i in parsed.identities] == ["CHR-001"]
    assert "items" not in r.json()
    assert isinstance(parsed.media_index, dict)

    # Stale revision -> 409
    r_conflict = client.post(
        "/api/assets/mutate",
        params={"project": str(proj)},
        json={
            "expected_revision": 0,
            "ops": [
                {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "outfit", "label": "夜行衣", "from": {"chapter": 2}}
            ],
        },
    )
    assert r_conflict.status_code == 409

    # Bad look_id O1B -> 422
    r_bad = client.post(
        "/api/assets/mutate",
        params={"project": str(proj)},
        json={
            "expected_revision": 1,
            "ops": [
                {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "outfit", "label": "坏后缀", "look_id": "CHR-001-O1B", "from": {"chapter": 2}}
            ],
        },
    )
    assert r_bad.status_code == 422

    # Good mutation -> 200 and revision bumps to 2
    r_ok = client.post(
        "/api/assets/mutate",
        params={"project": str(proj)},
        json={
            "expected_revision": 1,
            "ops": [
                {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "outfit", "label": "夜行衣", "from": {"chapter": 2}}
            ],
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.json()["revision"] == 2
    assert r_ok.json()["created"][0]["look_id"] == "CHR-001-O1"


def test_proposals_resolve_group_accept_and_kind_change_422(tmp_path):
    proj = _seed_project(tmp_path)
    p_dir = str(proj)

    gid = "G-abc123"
    p_id = Proposal(
        proposal_id="P-1",
        proposal_key="PK-1111222233334444",
        kind="new_identity",
        status="proposed",
        payload={"canonical_name": "苏清雪", "kind": "character", "chapter": 1, "client_ref": "NEW-1"},
        group_id=gid,
        created_at="2026-11-26T00:00:00Z",
    )
    p_look = Proposal(
        proposal_id="P-2",
        proposal_key="PK-5555666677778888",
        kind="new_look",
        status="proposed",
        payload={"variant_type": "outfit", "label": "礼服", "chapter": 2, "segment": 1, "proposed_identity_ref": "NEW-1"},
        group_id=gid,
        created_at="2026-11-26T00:00:00Z",
    )
    p_kc = Proposal(
        proposal_id="P-3",
        proposal_key="PK-9999aaaabbbbcccc",
        kind="kind_change",
        status="proposed",
        payload={"entity_id": "ENT-CHR-001", "to_kind": "group"},
        created_at="2026-11-26T00:00:00Z",
    )
    asset_store.upsert_proposals(p_dir, 1, [p_id, p_look, p_kc])
    rev = asset_store.load_registry(p_dir).revision

    client = TestClient(create_app())

    # kind_change must 422 manual_only
    r_kc = client.post(
        "/api/assets/proposals/resolve",
        json={"project": p_dir, "proposal_keys": [p_kc.proposal_key], "expected_revision": rev},
    )
    assert r_kc.status_code == 422
    assert r_kc.json()["detail"]["code"] == "asset.kind_change.manual_only"

    # Accepting only p_id expands entire group_id atomically and resolves look ref
    r_grp = client.post(
        "/api/assets/proposals/resolve",
        json={"project": p_dir, "proposal_keys": [p_id.proposal_key], "expected_revision": rev},
    )
    assert r_grp.status_code == 200, r_grp.text
    reg = asset_store.load_registry(p_dir)
    assert "ENT-CHR-002" in reg.identities
    resolved_looks = [l for l in reg.looks.values() if l.entity_id == "ENT-CHR-002"]
    assert {l.variant_type for l in resolved_looks} == {"base", "outfit"}
    assert all(p.status == "accepted" and p.resolved_identity_ref == "ENT-CHR-002" for p in reg.proposals if p.group_id == gid)


def test_extract_auto_rebuilds_v1_and_objects_route_auth_and_traversal(tmp_path, monkeypatch):
    proj = tmp_path / "mig_proj"
    (proj / "assets" / "ref").mkdir(parents=True)
    (proj / "assets" / "objects").mkdir(parents=True)
    (proj / "storyboard").mkdir()
    (proj / "assets" / ".asset_list.json").write_text(
        json.dumps({"version": 1, "revision": 1, "items": [{"code": "CHR-001", "kind": "character", "name": "叶飞", "first_chapter": 1, "chapters": [1]}]}),
        encoding="utf-8",
    )
    client = TestClient(create_app())

    # 迁移与独立 fill 端点已删除，/list 诊断不再暴露 migration
    r_list = client.get("/api/assets/list", params={"project": str(proj), "chapter": 1})
    assert r_list.status_code == 200
    assert "migration" not in r_list.json()["diagnostics"]

    # v1 项目首次提取时内部自动重建 v2；本章无剧本只产生 error 事件，不阻断重建
    assert asset_store.is_legacy_v1(str(proj)) is True
    events, _result, _job = asyncio.run(
        run_stage_events("asset_extract", {"project": str(proj), "chapter": 1})
    )
    assert "error" in [name for name, _ in events]
    assert asset_store.is_legacy_v1(str(proj)) is False
    assert asset_migrate.status(str(proj))["state"] == "done"

    # Legacy /lock & /unlock -> 410
    assert client.post("/api/assets/list/lock", json={"project": str(proj), "chapter": 1}).status_code == 410
    assert client.post("/api/assets/list/unlock", json={"project": str(proj), "chapter": 1}).status_code == 410

    # Objects route: traversal -> 404; valid sha -> 200; auth_enabled=True -> 401 when unauthenticated
    png = b"\x89PNG\r\n\x1a\nOBJECTS"
    sha = hashlib.sha256(png).hexdigest()
    (proj / "assets" / "objects" / f"{sha}.png").write_bytes(png)

    monkeypatch.setattr("server.app.get_active_project_dir", lambda *_a, **_k: str(proj))
    assert client.get(f"/assets/objects/{sha}.png").status_code == 200
    assert client.get("/assets/objects/not-a-sha.png").status_code == 404
    assert client.get("/assets/objects/..%2Fref%2Ffoo.png").status_code in (404, 422)

    # Protected prefix check when auth_enabled=True
    settings = get_settings()
    old_auth = settings.auth_enabled
    settings.auth_enabled = True
    try:
        auth_client = TestClient(create_app())
        assert auth_client.get(f"/assets/objects/{sha}.png").status_code == 401
    finally:
        settings.auth_enabled = old_auth
