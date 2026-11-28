#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""compile_studio_rules.py — 规则主表 → 机器可读生成物（唯一编译入口）

为什么要有编译这一步
--------------------
`references/studio_rules.toml` 是人读的源；门禁、报告、前端读的是同一份 JSON。
中间不生成 Python 常量，是因为 `scripts/` 一旦 import `server/`，就违反
`scripts/check_import_layers.py` 的分层约束（引擎不许反向依赖 HTTP 层）。
JSON 两侧都能读，前端还能直接拿，且天然可做 `--check` 漂移检测。

用法（统一走 studio，不再提供模块级 CLI）：
    脚本 scripts/studio_rules_lint.py 校验规则
    脚本 scripts/studio_rules_lint.py 校验规则
    脚本 scripts/studio_rules_lint.py 校验规则
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile

try:
    import tomllib
except ImportError:  # pragma: no cover - Python < 3.11
    tomllib = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "references", "studio_rules.toml")
TARGET = os.path.join(ROOT, "references", "_studio_rules.generated.json")

SEVERITIES = ("blocker", "advisory", "info")
FRAGMENT_TARGETS = ("script_draft", "storyboard_card_director", "asset_prompt", "repair")
FRAGMENT_TRIGGERS = ("always", "combat", "group", "prop_chain", "vo",
                     "dialogue_heavy", "emotion", "dialogue_flags")
REQUIRED_RULE = ("id", "gates", "namespace", "severity")
REQUIRED_FRAGMENT = ("id", "doc", "target", "trigger", "text")


class CompileError(RuntimeError):
    pass


def _require(cond, msg):
    if not cond:
        raise CompileError(msg)


def _file_sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def load_source(path=SOURCE):
    if tomllib is None:
        raise CompileError("需要 Python 3.11+ 的 tomllib")
    with open(path, "rb") as f:
        return tomllib.load(f)


def _norm_gates(raw, rid):
    if isinstance(raw, str):
        raw = [raw]
    _require(isinstance(raw, list) and raw, "%s: gates 必须是非空数组" % rid)
    return [str(x) for x in raw]


def build(data, root=ROOT):
    """→ (payload, diagnostics)。payload 是确定性 JSON（无时间戳）。"""
    meta = data.get("meta") or {}
    rules_in = data.get("gate_rule") or []
    frags_in = data.get("fragment") or []
    _require(isinstance(rules_in, list), "gate_rule 必须是数组")
    _require(isinstance(frags_in, list), "fragment 必须是数组")

    rules, frags = {}, {}
    problems = []

    for row in rules_in:
        for key in REQUIRED_RULE:
            _require(key in row, "gate_rule 缺字段 %s：%r" % (key, row.get("id", "?")))
        rid = str(row["id"]).strip()
        _require(rid and rid not in rules and rid not in frags, "规则 id 重复或为空：%s" % rid)
        sev = str(row["severity"])
        _require(sev in SEVERITIES, "%s: severity=%s 不在 %s" % (rid, sev, SEVERITIES))
        gates = _norm_gates(row["gates"], rid)
        codes = row.get("legacy_code") or []
        _require(isinstance(codes, list), "%s: legacy_code 必须是数组" % rid)
        match_any = row.get("match_any") or []
        _require(isinstance(match_any, list), "%s: match_any 必须是数组" % rid)
        code_any = row.get("code_any") or []
        _require(isinstance(code_any, list), "%s: code_any 必须是数组" % rid)
        only_level = row.get("only_level") or ""
        _require(only_level in ("", "FAIL", "WARN", "INFO"),
                 "%s: only_level 非法 %r" % (rid, only_level))
        selector_mode = str(row.get("selector_mode") or "all").strip()
        _require(selector_mode in ("all", "any"),
                 "%s: selector_mode 非法 %r" % (rid, selector_mode))
        if sev == "blocker":
            _require(bool(match_any or code_any),
                     "%s: blocker 必须给 match_any 或 code_any，否则会误拦全部诊断" % rid)
        depends = row.get("depends_on") or []
        _require(isinstance(depends, list), "%s: depends_on 必须是数组" % rid)
        dedupe = str(row.get("dedupe") or "")
        _require(dedupe in ("", "chapter"), "%s: dedupe 只允许空或 chapter" % rid)
        entry = {
            "id": rid,
            "gates": gates,
            "namespace": str(row["namespace"]),
            "severity": sev,
            "legacy_code": [str(x) for x in codes],
            "match_any": [str(x) for x in match_any],
            "code_any": [str(x) for x in code_any],
            "only_level": only_level,
            "depends_on": [str(x) for x in depends],
            "fix_action": str(row.get("fix_action") or ""),
            "waivable": bool(row.get("waivable", True)),
            "dedupe": dedupe,
            "why": str(row.get("why") or ""),
        }
        if selector_mode != "all":
            entry["selector_mode"] = selector_mode
        rules[rid] = entry

    for row in frags_in:
        for key in REQUIRED_FRAGMENT:
            _require(key in row, "fragment 缺字段 %s：%r" % (key, row.get("id", "?")))
        fid = str(row["id"]).strip()
        _require(fid and fid not in rules and fid not in frags, "片段 id 重复或与规则同名：%s" % fid)
        target = str(row["target"])
        _require(target in FRAGMENT_TARGETS, "%s: target=%s 不在 %s" % (fid, target, FRAGMENT_TARGETS))
        trigger = str(row["trigger"])
        _require(trigger in FRAGMENT_TRIGGERS, "%s: trigger=%s 不在 %s" % (fid, trigger, FRAGMENT_TRIGGERS))
        text = str(row["text"]).strip()
        _require(bool(text), "%s: 片段正文为空" % fid)
        doc = str(row["doc"])
        doc_path = os.path.join(root, doc.replace("/", os.sep))
        _require(os.path.isfile(doc_path), "%s: 源文档不存在 %s" % (fid, doc))
        frags[fid] = {
            "id": fid,
            "doc": doc,
            "section": str(row.get("section") or ""),
            "target": target,
            "trigger": trigger,
            "priority": str(row.get("priority") or "P1"),
            "text": text,
            "source_sha": _file_sha(doc_path),
        }

    body = {"schema_version": 1,
            "meta": {"version": int(meta.get("version") or 1),
                     "updated": str(meta.get("updated") or ""),
                     "owner": str(meta.get("owner") or "")},
            "gate_rules": rules,
            "fragments": frags,
            "lint": {"literal_allow": list((data.get("lint") or {}).get("literal_allow") or []),
                     "overlap_reject": float((data.get("lint") or {}).get("overlap_reject") or 0.8)}}
    canon = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    body["catalog_sha"] = "sha256:" + hashlib.sha256(canon.encode("utf-8")).hexdigest()
    payload = json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    return payload, problems


def compile_file(check=False):
    data = load_source()
    payload, _ = build(data)
    if check:
        if not os.path.isfile(TARGET):
            return False, "生成物不存在：%s" % TARGET
        with open(TARGET, encoding="utf-8") as f:
            current = f.read()
        if current != payload:
            return False, "生成物与主表不一致——跑 compile_studio_rules.py 重新生成"
        return True, "生成物已一致"
    os.makedirs(os.path.dirname(TARGET), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(TARGET), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(payload)
        os.replace(tmp, TARGET)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    rules = json.loads(payload)["gate_rules"]
    blockers = [k for k, v in rules.items() if v["severity"] == "blocker"]
    return True, "已生成 %s（规则 %d 条，其中 blocker %d 条）" % (
        os.path.relpath(TARGET, ROOT), len(rules), len(blockers))


def main():
    ap = argparse.ArgumentParser(description="规则主表 → 生成物")
    ap.add_argument("--check", action="store_true", help="只比对，不一致退出 1")
    ap.add_argument("--print", dest="do_print", action="store_true", help="打到 stdout")
    a = ap.parse_args()
    try:
        if a.do_print:
            payload, _ = build(load_source())
            print(payload)
            return 0
        ok, msg = compile_file(check=a.check)
    except CompileError as e:
        print("✗ %s" % e, file=sys.stderr)
        return 1
    print(("✓ " if ok else "✗ ") + msg, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1
