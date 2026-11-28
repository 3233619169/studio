# -*- coding: utf-8 -*-
"""script_state.py — 剧本草稿状态机（G2 D5，章口径）。

draft（保存永远允许）→ gate（同步跑 script 门）→ ready（blocker=0）| blocked。
只有 ready/waived 才能进分镜；旧项目默认 warn，不阻断。

状态落 `.studio/script-state.json`，缓存键是文件内容 hash；手改一句后旧结论立即失效。
章号为唯一工作单元（编号恒等式：章号 N = scripts/ch-NNN.md）。
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from studio_core import rule_registry

STATE_REL = os.path.join(".studio", "script-state.json")
_CACHE: Dict[tuple, Dict[str, Any]] = {}


def script_path(project: str, chapter: int) -> Optional[str]:
    for name in (f"ch-{chapter:03d}.md", f"ch-{chapter}.md"):
        path = os.path.join(project, "scripts", name)
        if os.path.isfile(path):
            return path
    return None


def source_hash(project: str, chapter: int) -> str:
    path = script_path(project, chapter)
    if not path:
        return ""
    with open(path, "rb") as fh:
        return "sha256:" + hashlib.sha256(fh.read()).hexdigest()


def _state_file(project: str) -> str:
    return os.path.join(project, STATE_REL)


def load_state(project: str) -> Dict[str, Any]:
    path = _state_file(project)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_record(project: str, chapter: int, record: Dict[str, Any]) -> None:
    data = load_state(project)
    data["schema_version"] = 1
    data.setdefault("chapters", {})[str(chapter)] = record
    path = _state_file(project)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".script-state-", dir=os.path.dirname(path))
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def enforcement(project: str) -> Dict[str, str]:
    """旧项目缺 `gates.script` 时默认 warn；显式写 block 才拦。"""
    path = os.path.join(project, "studio_config.json")
    cfg = {}
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        cfg = {}
    gates = cfg.get("gates") if isinstance(cfg.get("gates"), dict) else {}
    delivery = cfg.get("delivery") if isinstance(cfg.get("delivery"), dict) else {}
    mode = str(gates.get("script") or delivery.get("script_enforcement") or "warn").lower()
    reason = str(gates.get("script_reason") or delivery.get("script_enforcement_reason") or "")
    if mode not in ("block", "warn"):
        mode = "warn"
    if mode == "warn" and not reason:
        reason = "旧项目默认 warn；新项目建项时写 gates.script=block"
    return {"mode": mode, "reason": reason}


def _counts(items: List[Dict[str, Any]]) -> Dict[str, int]:
    counts = {"blocker": 0, "advisory": 0, "waived": 0, "fail": 0}
    for item in items:
        level = item.get("level")
        if level == "FAIL":
            counts["fail"] += 1
            if item.get("severity") == "blocker":
                counts["blocker"] += 1
            else:
                counts["advisory"] += 1
        elif level == "WAIVED":
            counts["waived"] += 1
        elif level != "PASS":
            counts["advisory"] += 1
    return counts


def run_gate(project: str, chapter: int, use_cache: bool = True) -> Dict[str, Any]:
    """跑 script 门并落状态。返回的 issues 只带前端需要的字段。"""
    path = script_path(project, chapter)
    current_hash = source_hash(project, chapter)
    if not path:
        record = {
            "status": "blocked",
            "counts": {"blocker": 1, "advisory": 0, "waived": 0, "fail": 1},
            "issues": [{
                "rule_id": "script.missing_chapter", "gate": "script", "level": "FAIL",
                "severity": "blocker", "namespace": "script",
                "message": f"scripts/ 里找不到第 {chapter} 章的剧本",
                "hint": "先写剧本并保存草稿", "fix_action": "",
            }],
            "source_hash": "",
            "gate_at": _now(),
        }
        _save_record(project, chapter, record)
        return record

    key = (os.path.abspath(project), int(chapter), current_hash)
    if use_cache and key in _CACHE:
        return _CACHE[key]

    # 延迟导入：gate_engine 顶层会拉入门禁/编译套件，只在真正跑 script 门时加载。
    from studio_core import gate_engine

    diags, coverage = gate_engine.collect_diagnostics(
        project, chapter, include_preflight=False, gates=["script"]
    )
    items = []
    for raw in diags:
        enriched = rule_registry.enrich(raw)
        items.append({
            "rule_id": enriched.get("rule_id") or "",
            "gate": enriched.get("gate") or "script",
            "level": enriched.get("level") or "WARN",
            "severity": enriched.get("severity") or "advisory",
            "namespace": enriched.get("namespace") or "script",
            "message": enriched.get("message") or "",
            "hint": enriched.get("hint") or "",
            "fix_action": enriched.get("fix_action") or "",
            "location": enriched.get("location") or {},
            "code": enriched.get("code") or "",
        })

    counts = _counts(items)
    if counts["blocker"] > 0:
        status = "blocked"
    elif counts["waived"] > 0:
        status = "waived"
    else:
        status = "ready"

    record = {
        "status": status,
        "counts": counts,
        "issues": items,
        "source_hash": current_hash,
        "gate_at": _now(),
        "coverage": coverage,
        "enforcement": enforcement(project),
    }
    _save_record(project, chapter, record)
    _CACHE[key] = record
    if len(_CACHE) > 64:
        _CACHE.pop(next(iter(_CACHE)))
    return record


def status(project: str, chapter: int) -> Dict[str, Any]:
    record = load_state(project).get("chapters", {}).get(str(chapter)) or {}
    current = source_hash(project, chapter)
    stale = bool(record) and record.get("source_hash") != current
    if not record:
        state = "draft"
    elif stale:
        state = "draft"
    else:
        state = record.get("status") or "draft"
    return {
        "status": state,
        "source_hash": current,
        "gate_at": "" if stale else (record.get("gate_at") or ""),
        "stale": stale,
        "previous_status": record.get("status") or "",
        "counts": record.get("counts") or {},
        "enforcement": enforcement(project),
    }


def blockers(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [i for i in record.get("issues", [])
            if i.get("level") == "FAIL" and i.get("severity") == "blocker"]


def require_ready(project: str, chapter: int) -> Dict[str, Any]:
    """进分镜前的守卫；不 ready 且 block 模式抛 409（由 router 包 HTTPException）。"""
    record = run_gate(project, chapter)
    mode = enforcement(project)["mode"]
    if record["status"] not in ("ready", "waived") and mode == "block":
        return {"ok": False, "record": record, "enforcement": mode}
    return {"ok": True, "record": record, "enforcement": mode}


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
