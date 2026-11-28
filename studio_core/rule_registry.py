#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rule_registry.py — 规则元数据的唯一解析层（只读）

输入是 `references/_studio_rules.generated.json`（由 compile_studio_rules.py 生成，
不许手改）。本模块只做四件事：

  1. `classify(gate, level, code, message)` → 规则 id（命中不了返回 ""）；
  2. `enrich(issue)` → 补 rule_id / severity / namespace / fix_action / waivable；
  3. `namespace_for_gate(gate)` → 兜底归属（规则表没覆盖时也不至于无处归类）；
  4. `severity_of / depends_on / fix_action / blockers` → 给报告与修复层读。

**未命中一律 advisory**，并计入报告的 unmapped；宁可漏拦，也不许在消息里临时判
blocker。要阻断只有一条路：改主表 + 加 fixture 测试。
"""
from __future__ import annotations

import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PATH = os.path.join(ROOT, "references", "_studio_rules.generated.json")
PATH_ENV = "STUDIO_RULES_PATH"

# gate → 交付物命名空间兜底。规则表命中时以规则表为准。
GATE_NAMESPACE = {
    "preflight": "script",
    "script": "script",
    "fidelity": "script",
    "consistency": "asset",
    "assets": "asset",
    "h3": "prompt",
    "content": "dialogue",
    "delivery": "contract",
}

_cache = {"key": None, "data": None, "error": ""}


def path():
    return os.environ.get(PATH_ENV) or DEFAULT_PATH


def _read():
    p = path()
    try:
        st = os.stat(p)
        key = (os.path.abspath(p), st.st_mtime_ns, st.st_size)
    except OSError as e:
        key = ("missing", str(e))
    if _cache["key"] == key:
        return _cache["data"]
    data = {"gate_rules": {}, "fragments": {}, "catalog_sha": "", "meta": {}}
    error = ""
    try:
        with open(p, encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            data["gate_rules"] = loaded.get("gate_rules") or {}
            data["fragments"] = loaded.get("fragments") or {}
            data["catalog_sha"] = str(loaded.get("catalog_sha") or "")
            data["meta"] = loaded.get("meta") if isinstance(loaded.get("meta"), dict) else {}
        else:
            error = "生成物顶层不是对象"
    except FileNotFoundError:
        error = "规则生成物不存在：%s（先跑 compile_studio_rules.py）" % p
    except (OSError, ValueError) as e:
        error = "规则生成物读不出来：%s" % e
    _cache.update(key=key, data=data, error=error)
    return data


def available():
    _read()
    return bool(_cache["data"]["gate_rules"])


def load_error():
    _read()
    return _cache["error"]


def catalog_sha():
    return _read()["catalog_sha"]


def catalog_version() -> int:
    """生成物 meta.version；读不到时回退 1，清单里始终有版本号。"""
    data = _read()
    try:
        return int((data.get("meta") or {}).get("version") or 1)
    except (TypeError, ValueError):
        return 1


def _rules_sorted():
    rules = _read()["gate_rules"]
    return sorted(
        rules.values(),
        key=lambda r: (-len(r.get("match_any") or ()), -len(r.get("code_any") or ()), r.get("id", "")),
    )


def _gate_hit(rule, gate):
    gates = rule.get("gates") or ()
    return not gates or gate in gates


def classify(gate, level, code="", message=""):
    """→ 命中的规则 id；没有命中返回 ""。

    判据：gate 命中 + only_level 满足 + selector 命中：
    - 默认 `selector_mode="all"`：code_any（若填）AND match_any（若填），用来把粗码收敛到具体语义；
    - `selector_mode="any"`：code_any 任一命中 OR match_any 任一命中（如 AR 诊断码与历史文本口径并行归口）。
    """
    msg = str(message or "")
    for rule in _rules_sorted():
        if not _gate_hit(rule, gate):
            continue
        only = rule.get("only_level") or ""
        if only and level != only:
            continue
        codes = rule.get("code_any") or ()
        matches = rule.get("match_any") or ()
        if not codes and not matches:
            continue
        if rule.get("selector_mode") == "any":
            code_hit = bool(codes and code in codes)
            msg_hit = bool(matches and any(m in msg for m in matches))
            if not (code_hit or msg_hit):
                continue
        else:
            if codes and code not in codes:
                continue
            if matches and not any(m in msg for m in matches):
                continue
        return rule.get("id", "")
    return ""


def get(rule_id):
    return _read()["gate_rules"].get(rule_id)


def get_fragment(fragment_id):
    return _read()["fragments"].get(fragment_id)


def severity_of(rule_id, default="advisory"):
    rule = get(rule_id)
    if not rule:
        return default
    sev = rule.get("severity") or default
    return sev if sev in ("blocker", "advisory", "info") else default


def namespace_for_gate(gate):
    return GATE_NAMESPACE.get(gate, "contract")


def namespace_of(rule_id, gate=""):
    rule = get(rule_id)
    if rule and rule.get("namespace"):
        return rule["namespace"]
    return namespace_for_gate(gate)


def fix_action_of(rule_id):
    rule = get(rule_id) or {}
    return rule.get("fix_action") or ""


def depends_on(rule_id):
    rule = get(rule_id) or {}
    return list(rule.get("depends_on") or ())


def waivable(rule_id):
    rule = get(rule_id)
    return True if not rule else bool(rule.get("waivable", True))


def rule_id_for_code(code: str, gate: str = "") -> str:
    """老豁免只写了 code 时，反查规则 id（用于取 depends_on）。"""
    for rule in _rules_sorted():
        if gate and not _gate_hit(rule, gate):
            continue
        legacy = rule.get("legacy_code") or ()
        if code in legacy or code in (rule.get("code_any") or ()):
            return rule.get("id", "")
    return ""


def blockers():
    return {k: v for k, v in _read()["gate_rules"].items() if v.get("severity") == "blocker"}


def enrich(issue):
    """→ 诊断副本，补 rule_id / severity / namespace / fix_action / waivable。

    不改原 dict：collect_diagnostics 的输出是 golden 基线的一部分，报告层只加副本。
    """
    out = dict(issue or {})
    rid = out.get("rule_id") or classify(out.get("gate", ""), out.get("level", ""),
                                         out.get("code", ""), out.get("message", ""))
    out["rule_id"] = rid
    out["severity"] = severity_of(rid)
    out["namespace"] = namespace_of(rid, out.get("gate", ""))
    out["fix_action"] = fix_action_of(rid)
    out["waivable"] = waivable(rid)
    return out


def fragments(target=None, trigger=None):
    items = sorted(_read()["fragments"].values(), key=lambda f: (f.get("priority", "P1"), f.get("id", "")))
    out = []
    for f in items:
        if target and f.get("target") != target:
            continue
        if trigger is not None and f.get("trigger") != trigger:
            continue
        out.append(f)
    return out
