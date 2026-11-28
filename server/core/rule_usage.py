# -*- coding: utf-8 -*-
"""rule_usage.py — 规则追溯事件（只存 id + hash，不存正文）。

`job_events` 表 `event_type="rule_usage"`，`data` 列是 JSON：
stage / gate / attempt / rule_ids / fragments[{id,doc,section,hash}] / signals /
before{FAIL,blocker} / after{FAIL,blocker} / chars。

没有 job_id 的 CLI/脚本写入 `.studio/rule-usage.jsonl`，不伪造任务。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional


def _registry():
    from studio_core import rule_registry
    return rule_registry


def fragment_refs(fragment_ids: Iterable[str]) -> List[Dict[str, str]]:
    out = []
    reg = _registry()
    for fid in fragment_ids or []:
        f = reg.get_fragment(fid) or {}
        if not f:
            f = next((x for x in reg.fragments() if x.get("id") == fid), {})
        out.append({"id": fid, "doc": f.get("doc", ""), "section": f.get("section", ""),
                    "hash": f.get("source_sha", "")})
    return out


def make_payload(stage: str, gate: str, attempt: int = 1,
                 rule_ids: Optional[Iterable[str]] = None,
                 fragments: Optional[Iterable[str]] = None,
                 signals: Optional[Iterable[str]] = None,
                 before: Optional[Dict[str, int]] = None,
                 after: Optional[Dict[str, int]] = None,
                 chars: int = 0) -> Dict[str, Any]:
    return {
        "stage": stage, "gate": gate, "attempt": int(attempt),
        "rule_ids": sorted({str(x) for x in (rule_ids or []) if x}),
        "fragments": fragment_refs(fragments or []),
        "signals": sorted({str(x) for x in (signals or []) if x}),
        "before": dict(before or {"FAIL": 0, "blocker": 0}),
        "after": dict(after or {"FAIL": 0, "blocker": 0}),
        "chars": int(chars or 0),
        "at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
    }


def record(project: str, ep: int, stage: str, gate: str, job_id: Optional[str] = None,
           **kwargs: Any) -> Dict[str, Any]:
    """写一条 rule_usage；有 job_id 走 DB，没有则追加 JSONL。返回落库 payload。"""
    payload = make_payload(stage, gate, **kwargs)
    payload.update({"project": os.path.basename(os.path.normpath(project)), "ep": int(ep)})
    if job_id:
        try:
            from server.core import db
            db.add_job_event(job_id, "rule_usage", message="%s/%s" % (stage, gate), data=payload)
            return payload
        except Exception as exc:
            payload["db_error"] = str(exc)
    path = os.path.join(project, ".studio", "rule-usage.jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return payload


def trace(project: str, rule_id: str) -> List[Dict[str, Any]]:
    """从 FAIL 追到 rule_usage（doc#section + hash）；读 JSONL 与 DB 事件。"""
    out = []
    path = os.path.join(project, ".studio", "rule-usage.jsonl")
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    row = json.loads(line)
                    if rule_id in (row.get("rule_ids") or []) or \
                            any(x.get("id") == rule_id for x in (row.get("fragments") or [])):
                        out.append(row)
        except (OSError, ValueError):
            pass
    return out
