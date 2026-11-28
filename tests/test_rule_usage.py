# -*- coding: utf-8 -*-
"""tests/test_rule_usage.py — D13 追溯事件：JSONL / DB 事件 / trace。"""
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from server.core import db  # noqa: E402
from server.core import rule_usage  # noqa: E402


def _project(tmp_path):
    root = tmp_path / "drama"
    (root / ".studio").mkdir(parents=True)
    return str(root)


def test_record_without_job_writes_jsonl_and_trace(tmp_path):
    p = _project(tmp_path)
    payload = rule_usage.record(
        p, 1, "storyboard", "h3",
        fragments=["style.lock.sentence"], signals=["combat"], chars=512,
    )
    path = os.path.join(p, ".studio", "rule-usage.jsonl")
    rows = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    assert rows[-1]["fragments"][0]["id"] == "style.lock.sentence"
    assert rows[-1]["signals"] == ["combat"]
    assert payload["chars"] == 512
    traced = rule_usage.trace(p, "style.lock.sentence")
    assert traced and traced[-1]["fragments"][0]["hash"].startswith("sha256:")


def test_record_with_job_uses_event_writer(tmp_path, monkeypatch):
    p = _project(tmp_path)
    seen = {}

    def fake_add(job_id, event_type, message=None, data=None, db_path=None):
        seen.update({"job_id": job_id, "event_type": event_type,
                     "message": message, "data": data})

    monkeypatch.setattr(db, "add_job_event", fake_add)
    payload = rule_usage.record(p, 1, "script", "script", job_id="job_abc",
                                fragments=["script.format"], signals=[], chars=100)
    assert seen["job_id"] == "job_abc"
    assert seen["event_type"] == "rule_usage"
    assert seen["data"]["project"] == "drama"
    assert seen["data"]["chars"] == 100
    assert payload["fragments"][0]["id"] == "script.format"
    assert not os.path.exists(os.path.join(p, ".studio", "rule-usage.jsonl"))


def test_record_prompt_carries_rule_ids_and_doc_hashes(tmp_path):
    from server.core import studio_rules
    p = _project(tmp_path)
    payload = studio_rules.record_prompt(
        p, 1, "script", "script", "script_draft", "系统提示词", signals=[])
    assert payload["rule_ids"]
    assert set(payload["rule_ids"]) == {f["id"] for f in payload["fragments"]}
    assert all(f["hash"].startswith("sha256:") for f in payload["fragments"])


def test_add_job_event_persists_rule_usage_row(tmp_path):
    db_path = str(tmp_path / "studio.db")
    job = db.create_job("test", project="drama", ep=1, db_path=db_path)
    db.add_job_event(job["id"], "rule_usage", message="storyboard/h3",
                     data={"stage": "storyboard", "chars": 10}, db_path=db_path)
    events = db.list_job_events(job["id"], db_path=db_path)
    assert any(e["event_type"] == "rule_usage" and (e.get("data") or {}).get("chars") == 10
               for e in events)
