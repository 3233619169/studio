# -*- coding: utf-8 -*-
"""delivery_report.py — 把八道门的诊断压成一份可判定、可缓存的交付报告。

这是唯一聚合器：CLI、`/api/delivery/preflight`、导出 409 都读同一份结构，
不再各自数一遍 FAIL。报告只读，不写项目文件。

用法（CLI 与 Web 共用同一个 build/write）：
    Web 交付页的交付预检
    Web 交付页的交付预检
    POST /api/delivery/preflight → delivery_report.build()
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple


from studio_core import rule_registry # noqa: E402

NAMESPACE_LABELS = {
    "script": "剧本",
    "asset": "资产",
    "prompt": "提示词",
    "dialogue": "台词",
    "contract": "契约 / 接线",
    "style": "画风",
    "platform": "平台规格",
    "": "未分类",
}

# 顺序固定，前端与文档都依赖它；规则表出现新命名空间时排在末尾而不是消失
NAMESPACE_ORDER = ["script", "asset", "prompt", "dialogue", "contract", "style",
                   "platform", ""]

_CACHE: Dict[Tuple, Dict[str, Any]] = {}
_CACHE_LIMIT = 32


# --------------------------------------------------------------------------- #
# 指纹：报告缓存键。G3 的 source_manifest 是权威；这里先用文件指纹兜底，
# 保证「源文件一改，缓存立刻失效」，不靠时间猜。
# --------------------------------------------------------------------------- #
def _candidate_files(project: str, chapter: int) -> Iterable[str]:
    yield os.path.join(project, "drama_meta.json")
    yield os.path.join(project, "studio_config.json")
    yield os.path.join(project, "ledger.json")
    yield os.path.join(project, "assets", "ref_manifest.json")
    yield os.path.join(project, "03-画风锁.md")
    for pattern in ("人物提示词.md", "场景提示词.md", "道具提示词.md"):
        yield os.path.join(project, "assets", pattern)
    for sub in ("scripts", "prompts", "fidelity", "deliver"):
        base = os.path.join(project, sub)
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            if name.endswith(".md") or name.endswith(".json"):
                yield os.path.join(base, name)


def fingerprint(project: str, chapter: int) -> str:
    digest = hashlib.sha256()
    digest.update(("chapter:%s" % chapter).encode())
    for path in sorted(set(_candidate_files(project, chapter))):
        try:
            stat = os.stat(path)
        except OSError:
            digest.update(("missing:%s" % os.path.basename(path)).encode())
            continue
        digest.update(os.path.basename(path).encode())
        digest.update(str(stat.st_size).encode())
        digest.update(str(stat.st_mtime_ns).encode())
    return "sha256:" + digest.hexdigest()[:16]


def manifest_path(project: str, chapter: int) -> str:
    return os.path.join(project, "deliver", "ch-%03d_jianying" % chapter, "manifest.json")


def _project_id(project: str) -> str:
    return os.path.basename(os.path.normpath(project))


# --------------------------------------------------------------------------- #
# 报告构建
# --------------------------------------------------------------------------- #
def _normalize_item(raw: Dict[str, Any]) -> Dict[str, Any]:
    enriched = rule_registry.enrich(raw)
    return {
        "rule_id": enriched.get("rule_id") or "",
        "gate": enriched.get("gate") or "",
        "level": enriched.get("level") or "WARN",
        "severity": enriched.get("severity") or "advisory",
        "namespace": enriched.get("namespace") or "",
        "message": enriched.get("message") or "",
        "location": enriched.get("location") or {},
        "hint": enriched.get("hint") or "",
        "code": enriched.get("code") or "",
        "fix_action": enriched.get("fix_action") or "",
        "waivable": bool(enriched.get("waivable")),
        "expired": bool(enriched.get("expired", False)),
    }


def _dedupe_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """同一规则声明 `dedupe="chapter"` 时每章只保留一条（取信息最长的那条）。

    只给 `contract.compile_lock` 这类「两个门都会算同一件事」的规则用；
    资产/台词等一规则多实例的诊断不参与，避免把真实的多条问题吞掉。
    """
    out: List[Dict[str, Any]] = []
    seen: Dict[str, int] = {}
    for item in items:
        rid = item.get("rule_id") or ""
        rule = rule_registry.get(rid) or {}
        if rid and rule.get("dedupe") == "chapter":
            if rid in seen:
                slot = seen[rid]
                if len(item.get("message") or "") > len(out[slot].get("message") or ""):
                    out[slot] = item
                continue
            seen[rid] = len(out)
        out.append(item)
    return out


def _counts(items: List[Dict[str, Any]]) -> Dict[str, int]:
    counts = {"blocker": 0, "advisory": 0, "info": 0, "waived": 0,
              "expired": 0, "unmapped": 0}
    for item in items:
        if item["level"] == "WAIVED":
            counts["waived"] += 1
            if item["expired"]:
                counts["expired"] += 1
            continue
        if item["level"] in ("PASS", "SKIPPED"):
            counts["info"] += 1
            continue
        if item["severity"] == "blocker":
            counts["blocker"] += 1
        elif item["severity"] == "info":
            counts["info"] += 1
        else:
            counts["advisory"] += 1
        if not item["rule_id"]:
            counts["unmapped"] += 1
    return counts


def _status(counts: Dict[str, int], coverage: Dict[str, str]) -> str:
    if counts["blocker"] > 0:
        return "blocked"
    if counts["advisory"] > 0:
        return "needs_fix"
    if any(v == "skipped" for v in coverage.values()):
        return "skipped"
    return "ready"


def _groups(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    buckets: Dict[str, List[Dict[str, Any]]] = {ns: [] for ns in NAMESPACE_ORDER}
    for item in items:
        buckets.setdefault(item["namespace"], []).append(item)
    extras = sorted(k for k in buckets if k not in NAMESPACE_ORDER)
    groups = []
    for ns in NAMESPACE_ORDER + extras:
        rows = buckets.get(ns) or []
        if not rows:
            continue
        rows.sort(key=lambda x: (0 if x["level"] == "FAIL" else
                                 1 if x["level"] == "WARN" else
                                 2 if x["level"] == "WAIVED" else 3,
                                 x["rule_id"], x["message"]))
        groups.append({"namespace": ns, "label": NAMESPACE_LABELS.get(ns, ns),
                       "blocker": sum(1 for x in rows if x["level"] == "FAIL"
                                      and x["severity"] == "blocker"),
                       "items": rows})
    return groups


def _report_id(body: Dict[str, Any]) -> str:
    payload = json.dumps({k: body[k] for k in
                          ("project", "chapter", "status", "counts", "source_hash",
                           "catalog_sha")}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def from_issues(project: str, chapter: int, issues: Iterable[Any], gate: str,
                coverage: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """把某个 check_*.py 已经算好的 issues 转成同一份报告形状。

    供 `check_script.py --json` / `check_h3.py --json` 复用，避免 CLI 与 Web
    各写一套字段。问题可以是 `(level, message)` / `(level, message, code)` 元组，
    也可以是已经带 gate 的 dict。
    """
    rows = []
    for issue in issues:
        if isinstance(issue, dict):
            row = dict(issue)
            row.setdefault("gate", gate)
        else:
            seq = list(issue or ())
            level = seq[0] if len(seq) > 0 else "WARN"
            message = seq[1] if len(seq) > 1 else ""
            row = {"gate": gate, "level": level, "message": message}
            if len(seq) > 2 and seq[2]:
                row["code"] = seq[2]
        rows.append(_normalize_item(row))
    rows = _dedupe_items(rows)

    cov = dict(coverage or {gate: "executed"})
    counts = _counts(rows)
    body: Dict[str, Any] = {
        "ok": True,
        "project": os.path.abspath(project),
        "project_id": _project_id(project),
        "chapter": int(chapter),
        "status": _status(counts, cov),
        "blocking": counts["blocker"] > 0,
        "counts": counts,
        "groups": _groups(rows),
        "coverage": cov,
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "source_hash": fingerprint(project, chapter),
        "catalog_sha": rule_registry.catalog_sha(),
        "manifest_path": manifest_path(project, chapter),
        "manifest_exists": os.path.exists(manifest_path(project, chapter)),
    }
    body["report_id"] = _report_id(body)
    return body


def envelope(project: str, reports: List[Dict[str, Any]], gate: str) -> Dict[str, Any]:
    """多章/多段 CLI 的 JSON 外壳：顶层汇总，逐章明细在 chapters。"""
    totals = {"blocker": 0, "advisory": 0, "info": 0, "waived": 0,
              "expired": 0, "unmapped": 0}
    for rep in reports:
        for key in totals:
            totals[key] += rep["counts"].get(key, 0)
    statuses = [r["status"] for r in reports]
    if "blocked" in statuses:
        status = "blocked"
    elif "needs_fix" in statuses:
        status = "needs_fix"
    elif "skipped" in statuses:
        status = "skipped"
    else:
        status = "ready"
    return {
        "ok": status != "blocked",
        "project": os.path.abspath(project),
        "project_id": _project_id(project),
        "gate": gate,
        "status": status,
        "counts": totals,
        "chapters": reports,
    }


def build(
    project: str,
    chapter: int,
    gates: Optional[Iterable[str]] = None,
    include_preflight: bool = True,
    fresh: bool = False,
) -> Dict[str, Any]:
    """构建（或命中缓存）一份 DeliveryReport。"""
    gate_key = tuple(sorted(gates)) if gates else ()
    key = (os.path.abspath(project), int(chapter), gate_key, bool(include_preflight))
    source_hash = fingerprint(project, chapter)

    cached = _CACHE.get(key)
    if cached and not fresh and cached.get("source_hash") == source_hash:
        return cached

    from studio_core import gate_engine  # 延迟导入：只有真正聚合八门时才拉起门禁引擎
    diags, coverage = gate_engine.collect_diagnostics(
        project, chapter, include_preflight=include_preflight, gates=gates
    )
    items = [_normalize_item(d) for d in diags]
    items = _dedupe_items(items)
    counts = _counts(items)
    status = _status(counts, coverage)

    body: Dict[str, Any] = {
        "ok": True,
        "project": os.path.abspath(project),
        "project_id": _project_id(project),
        "chapter": int(chapter),
        "status": status,
        "blocking": counts["blocker"] > 0,
        "counts": counts,
        "groups": _groups(items),
        "coverage": coverage,
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "source_hash": source_hash,
        "catalog_sha": rule_registry.catalog_sha(),
        "manifest_path": manifest_path(project, chapter),
        "manifest_exists": os.path.exists(manifest_path(project, chapter)),
    }
    body["report_id"] = _report_id(body)

    _CACHE[key] = body
    if len(_CACHE) > _CACHE_LIMIT:
        oldest = next(iter(_CACHE))
        _CACHE.pop(oldest, None)
    return body


def blockers(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = []
    for group in report.get("groups", []):
        for item in group.get("items", []):
            if item["level"] == "FAIL" and item["severity"] == "blocker":
                rows.append(item)
    return rows


def exit_code(report: Dict[str, Any]) -> int:
    return 1 if report["counts"]["blocker"] > 0 else 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _print_human(report: Dict[str, Any]) -> None:
    counts = report["counts"]
    print("交付预检：第 %s 章 · %s" % (report["chapter"], report["status"]))
    print("  blocker %d · advisory %d · waived %d · expired %d · info %d · unmapped %d"
          % (counts["blocker"], counts["advisory"], counts["waived"],
             counts["expired"], counts["info"], counts["unmapped"]))
    for group in report["groups"]:
        mark = "!" if group["blocker"] else "-"
        print("%s %s（%d 条，blocker %d）" % (mark, group["label"], len(group["items"]),
                                            group["blocker"]))
        for item in group["items"]:
            if item["level"] in ("FAIL", "WARN", "WAIVED"):
                print("    [%s] %s %s" % (item["level"], item["rule_id"] or "(未分类)",
                                          item["message"][:88]))


def write(project: str, report: Dict[str, Any]) -> str:
    """把同一份 report 落到 `<项目>/.studio/gate_report.json`，返回路径。"""
    path = os.path.join(project, ".studio", "gate_report.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp-{time.time_ns()}"
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="生成一份门禁交付报告")
    parser.add_argument("--project", default="projects/2")
    parser.add_argument("--chapter", type=int, default=1)
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--fresh", action="store_true")
    parser.add_argument("--no-preflight", action="store_true")
    parser.add_argument("--write", action="store_true", help="同时写 <project>/.studio/gate_report.json")
    args = parser.parse_args(argv)

    report = build(args.project, args.chapter, fresh=args.fresh,
                   include_preflight=not args.no_preflight)
    if args.write:
        write(args.project, report)
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_human(report)
    return exit_code(report)
