# -*- coding: utf-8 -*-
"""tests/test_script_state.py — 剧本状态机：保存返回 gate、未 ready 不进分镜。"""
import json
import os
import sys

from fastapi.testclient import TestClient

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from server.app import create_app  # noqa: E402
from server.core import script_state  # noqa: E402
from studio_core import gate_engine  # noqa: E402


def _project(tmp_path, gate="block", script=True):
    root = tmp_path / "drama"
    (root / "scripts").mkdir(parents=True)
    (root / "prompts").mkdir()
    (root / "assets").mkdir()
    (root / "ledger.json").write_text("{}", encoding="utf-8")
    (root / "studio_config.json").write_text(
        json.dumps({"gates": {"script": gate}}), encoding="utf-8"
    )
    if script:
        (root / "scripts" / "ch-001.md").write_text(
            "## 第 1 章 · 测试\n\n【场景】 大厅 · 日 · 内\n【镜 1】中景 ｜ 固定 ｜ 4s\n"
            "【动作】他抬头看向门口。\n叶飞：谁来了？\n",
            encoding="utf-8",
        )
    return str(root)


def test_missing_script_is_blocked_with_rule_id(tmp_path):
    p = _project(tmp_path, script=False)
    record = script_state.run_gate(p, 1, use_cache=False)
    assert record["status"] == "blocked"
    assert record["counts"]["blocker"] >= 1
    assert any(i["rule_id"] == "script.missing_chapter" for i in record["issues"])


def test_status_is_draft_before_gate_and_stale_after_edit(tmp_path, monkeypatch):
    p = _project(tmp_path)
    assert script_state.status(p, 1)["status"] == "draft"

    monkeypatch.setattr(gate_engine, "collect_diagnostics",
                        lambda project, ep, include_preflight=False, gates=None: ([], {"script": "executed"}))
    record = script_state.run_gate(p, 1, use_cache=False)
    assert record["status"] == "ready"
    assert script_state.status(p, 1)["status"] == "ready"

    with open(os.path.join(p, "scripts", "ch-001.md"), "a", encoding="utf-8") as fh:
        fh.write("\n补一句。\n")
    state = script_state.status(p, 1)
    assert state["stale"] is True
    assert state["status"] == "draft"


def test_save_endpoint_returns_gate_status(tmp_path):
    p = _project(tmp_path, script=False)
    client = TestClient(create_app())
    res = client.post("/api/script/draft/save",
                      json={"project": p, "chapter": 1, "content": "## 第 1 章 · 保存\n"})
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["gate_status"] in ("ready", "blocked", "waived")
    assert "source_hash" in body and body["source_hash"].startswith("sha256:")
    assert isinstance(body["issues"], list)


def test_save_with_gate_false_only_writes_and_stays_draft(tmp_path):
    p = _project(tmp_path, script=False)
    client = TestClient(create_app())
    res = client.post("/api/script/draft/save",
                      json={"project": p, "ep": 1, "gate": False,
                            "content": "## 第 1 章 · 不跑门\n"})
    assert res.status_code == 200
    body = res.json()
    assert body["gate_status"] == "not_run"
    assert body["issues"] == []
    assert script_state.status(p, 1)["status"] == "draft"


def test_gate_and_status_endpoints(tmp_path):
    p = _project(tmp_path)
    client = TestClient(create_app())
    gate = client.post("/api/script/draft/gate", json={"project": p, "ep": 1, "use_cache": False})
    assert gate.status_code == 200
    assert gate.json()["status"] in ("ready", "blocked", "waived")
    status = client.get("/api/script/draft/status", params={"project": p, "ep": 1})
    assert status.status_code == 200
    assert "stale" in status.json()


def test_storyboard_entry_409_when_script_not_ready(tmp_path):
    p = _project(tmp_path, script=False)
    client = TestClient(create_app())
    res = client.post("/api/drama/storyboard/jobs", json={"project": p, "ep": 1})
    assert res.status_code == 409
    detail = res.json()["detail"]
    assert detail["code"] == "script.not_ready"
    assert any(i["rule_id"] == "script.missing_chapter" for i in detail["issues"])


def test_storyboard_entry_allows_warn_project(tmp_path):
    p = _project(tmp_path, gate="warn", script=False)
    client = TestClient(create_app())
    res = client.post("/api/storyboard/ensure-prompts", json={"project": p, "ep": 1})
    assert res.status_code == 200
    assert res.json().get("ok") is True


def test_create_drama_writes_block_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_WORKSPACE_ROOT", str(tmp_path))
    client = TestClient(create_app())
    res = client.post("/api/dramas/create", json={"name": "新剧", "novel_text": ""})
    assert res.status_code == 200, res.text
    path = res.json()["path"]
    cfg = json.loads(open(os.path.join(path, "studio_config.json"), encoding="utf-8").read())
    assert cfg["gates"]["script"] == "block"
    assert "export" not in cfg["gates"]
    assert os.path.isdir(os.path.join(path, "storyboard"))
    assert not os.path.exists(os.path.join(path, "model"))
