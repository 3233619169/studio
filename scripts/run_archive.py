#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P6 运行记录归档与保留。

三处会无界增长的记录：

    <project>/.studio/runs/*.json                 单集编排快照
    <project>/.studio/episode-plan-jobs/<job_id>/  分集规划任务
    <project>/assets/ref/.history/*                资产历史版本

本模块只做「移出热目录 + 留索引」，从不删除：

    <project>/.studio/run-archive/index.json
    <project>/.studio/run-archive/<bundle_id>/manifest.json

归档目录刻意放在 `.studio/runs`、`.studio/episode-plan-jobs`、`assets/ref`
之外：读取侧（`pipeline_run._iter_run_files`、`episode_plan_jobs.create_job`
的扫描、资产列表的 `.history` 枚举）都不会把归档文件当成热数据重新扫到。

保留判据：
- runs：running/queued/needs_input/interrupted 永不归档；最新 done/failed/
  cancelled 各留一份；读不出来的快照（P5 unreadable）永不归档；`before_days`
  以内保留。
- episode-plan-jobs：ACTIVE（queued/running/cancel_requested）与 interrupted
  永不归档（可续跑）；最新 failed/cancelled 各留一份；`before_days` 以内保留。
- assets/ref/.history：被 `assets/asset_provenance.json` 引用的永不归档；
  每个 (code, view) 保留最新 `KEEP_ASSET_VERSIONS` 份；不符合命名模式的
  一律不碰；`before_days` 以内保留。

默认 dry-run；只有显式 `--apply`（或 `archive_project(dry_run=False)`）才移动
文件。同一份数据连续执行两次，第二次不产生任何变更。

`run-logs` 已有自己的「最新 1 成功 + 最新 1 未成功」保留策略，本模块不接管。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import fsio
import tempfile
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

DEFAULT_BEFORE_DAYS = 30
KEEP_ASSET_VERSIONS = 3
ARCHIVE_DIRNAME = "run-archive"
INDEX_FILENAME = "index.json"
INDEX_SCHEMA_VERSION = 1

SCOPES = ("runs", "episode-plan-jobs", "asset-history")

_RUN_RUNNING = ("queued", "running", "needs_input", "interrupted")
_RUN_TERMINAL = ("done", "failed", "cancelled")
_JOB_ACTIVE = frozenset({"queued", "running", "cancel_requested"})
_JOB_TERMINAL_KEEP = ("failed", "cancelled")
_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_HISTORY_NAME = re.compile(r"^(?P<code>[A-Za-z0-9\-]+)(?:_(?P<view>[A-Za-z]+))?_(?P<date>\d{8})_(?P<time>\d{6})$")


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def archive_dir(project: str) -> str:
    return os.path.join(os.path.abspath(project), ".studio", ARCHIVE_DIRNAME)


def _cutoff(before_days: float) -> float:
    return time.time() - max(0.0, float(before_days)) * 86400.0


def _read_json(path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write(path: str, text: str) -> bool:
    """内容未变则不落盘；返回是否真的写了（实现在 `fsio.write_if_changed`）。"""
    return fsio.write_if_changed(path, text, fsync=True)


def _atomic_json(path: str, payload: Dict[str, Any]) -> bool:
    """原子写 JSON：字段排序 + 内容未变不落盘（实现在 `fsio.atomic_json`）。"""
    return fsio.atomic_json(path, payload, sort_keys=True, skip_if_same=True, fsync=True)


def _rel(project: str, path: str) -> str:
    return os.path.relpath(path, project).replace("\\", "/")


def _mtime(path: str) -> float:
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def _run_time(raw: Dict[str, Any], path: str) -> float:
    value = str(raw.get("updated_at") or "")
    if value:
        try:
            return datetime.fromisoformat(value).timestamp()
        except ValueError:
            pass
    return _mtime(path)


def _job_time(raw: Dict[str, Any], path: str) -> float:
    try:
        return float(raw.get("updated_at") or 0.0)
    except (TypeError, ValueError):
        return _mtime(path)


def _history_key(filename: str) -> Optional[Tuple[str, str, str]]:
    """`{CODE}[_view]_YYYYMMDD_HHMMSS.ext` → (code, view, timestamp)。"""
    stem, ext = os.path.splitext(filename)
    if ext.lower() not in _IMAGE_EXTS:
        return None
    match = _HISTORY_NAME.match(stem)
    if not match:
        return None
    return (match.group("code").upper(), (match.group("view") or "").lower(),
            match.group("date") + match.group("time"))


def _referenced_history(project: str) -> set:
    """asset_provenance.json 里 `artifact.path` 指向的历史文件（只认文件名）。"""
    data = _read_json(os.path.join(project, "assets", "asset_provenance.json")) or {}
    referenced = set()
    for row in data.get("artifacts") or []:
        if not isinstance(row, dict):
            continue
        path = str((row.get("artifact") or {}).get("path") or "").replace("\\", "/")
        if path.startswith("assets/ref/.history/"):
            referenced.add(os.path.basename(path))
    return referenced


def _candidate(kind: str, scope: str, project: str, path: str, archived: str,
               size: int, with_hash: bool) -> Dict[str, Any]:
    return {
        "kind": kind,
        "scope": scope,
        "source": _rel(project, path),
        "archived": archived,
        "size": int(size),
        "sha256": _sha256(path) if with_hash else None,
    }


# ───────────────────────── 候选扫描 ─────────────────────────


def _scan_runs(project: str, cutoff: float, with_hash: bool) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    directory = os.path.join(project, ".studio", "runs")
    if not os.path.isdir(directory):
        return [], []
    entries: List[Dict[str, Any]] = []
    kept: List[Dict[str, Any]] = []
    for name in sorted(os.listdir(directory)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            continue
        raw = _read_json(path)
        reason = ""
        status = ""
        when = _mtime(path)
        if raw is None:
            reason = "unreadable"
        else:
            status = str(raw.get("status") or "")
            when = _run_time(raw, path)
            if status in _RUN_RUNNING:
                reason = "status:" + status
        entry = {"name": name, "path": path, "status": status, "time": when, "reason": reason}
        entries.append(entry)
        if reason:
            kept.append({"scope": "runs", "source": _rel(project, path), "reason": reason})

    latest: Dict[str, Dict[str, Any]] = {}
    for entry in entries:
        if entry["status"] in _RUN_TERMINAL and (
                entry["status"] not in latest or latest[entry["status"]]["time"] < entry["time"]):
            latest[entry["status"]] = entry
    protected = set()
    for status in _RUN_TERMINAL:
        entry = latest.get(status)
        if entry:
            protected.add(entry["path"])
            kept.append({"scope": "runs", "source": _rel(project, entry["path"]),
                         "reason": "latest:" + status})

    candidates = []
    for entry in entries:
        if entry["reason"] or entry["path"] in protected:
            continue
        if entry["time"] >= cutoff:
            kept.append({"scope": "runs", "source": _rel(project, entry["path"]),
                         "reason": "recent"})
            continue
        candidates.append(_candidate("file", "runs", project, entry["path"],
                                     "runs/" + entry["name"],
                                     os.path.getsize(entry["path"]), with_hash))
    return candidates, kept


def _scan_jobs(project: str, cutoff: float, with_hash: bool) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    base = os.path.join(project, ".studio", "episode-plan-jobs")
    if not os.path.isdir(base):
        return [], []
    entries: List[Dict[str, Any]] = []
    kept: List[Dict[str, Any]] = []
    for name in sorted(os.listdir(base)):
        directory = os.path.join(base, name)
        if not os.path.isdir(directory):
            continue
        state_path = os.path.join(directory, "state.json")
        raw = _read_json(state_path)
        reason = ""
        status = ""
        when = _mtime(directory)
        if raw is None:
            reason = "unreadable"
        else:
            status = str(raw.get("status") or "")
            when = _job_time(raw, state_path)
            if status in _JOB_ACTIVE:
                reason = "status:" + status
            elif status == "interrupted":
                reason = "status:interrupted"
        entry = {"name": name, "path": directory, "status": status, "time": when, "reason": reason}
        entries.append(entry)
        if reason:
            kept.append({"scope": "episode-plan-jobs", "source": _rel(project, directory),
                         "reason": reason})

    latest: Dict[str, Dict[str, Any]] = {}
    for entry in entries:
        status = entry["status"]
        if status in _JOB_TERMINAL_KEEP and (
                status not in latest or latest[status]["time"] < entry["time"]):
            latest[status] = entry
    protected = set()
    for status in _JOB_TERMINAL_KEEP:
        entry = latest.get(status)
        if entry:
            protected.add(entry["path"])
            kept.append({"scope": "episode-plan-jobs", "source": _rel(project, entry["path"]),
                         "reason": "latest:" + status})

    candidates = []
    for entry in entries:
        if entry["reason"] or entry["path"] in protected:
            continue
        if entry["time"] >= cutoff:
            kept.append({"scope": "episode-plan-jobs", "source": _rel(project, entry["path"]),
                         "reason": "recent"})
            continue
        files = []
        total = 0
        for root, _dirs, names in os.walk(entry["path"]):
            for filename in sorted(names):
                full = os.path.join(root, filename)
                files.append(_candidate("file", "episode-plan-jobs", project, full,
                                        "episode-plan-jobs/%s/%s" % (
                                            entry["name"], _rel(entry["path"], full)),
                                        os.path.getsize(full), with_hash))
                total += os.path.getsize(full)
        candidates.append({
            "kind": "dir",
            "scope": "episode-plan-jobs",
            "source": _rel(project, entry["path"]),
            "archived": "episode-plan-jobs/" + entry["name"],
            "size": total,
            "sha256": None,
            "files": files,
        })
    return candidates, kept


def _scan_asset_history(project: str, cutoff: float,
                        with_hash: bool) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    directory = os.path.join(project, "assets", "ref", ".history")
    if not os.path.isdir(directory):
        return [], []
    referenced = _referenced_history(project)
    entries: List[Dict[str, Any]] = []
    kept: List[Dict[str, Any]] = []
    for name in sorted(os.listdir(directory)):
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            continue
        key = _history_key(name)
        if key is None:
            kept.append({"scope": "asset-history", "source": _rel(project, path),
                         "reason": "unparsed-name"})
            continue
        entries.append({"name": name, "path": path, "key": key,
                        "time": _mtime(path), "referenced": name in referenced})

    keep = set()
    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for entry in entries:
        if entry["referenced"]:
            keep.add(entry["name"])
            kept.append({"scope": "asset-history", "source": _rel(project, entry["path"]),
                         "reason": "provenance-referenced"})
            continue
        groups.setdefault((entry["key"][0], entry["key"][1]), []).append(entry)
    for (_code, _view), group in groups.items():
        group.sort(key=lambda item: (item["key"][2], item["time"]), reverse=True)
        for entry in group[:KEEP_ASSET_VERSIONS]:
            keep.add(entry["name"])
            kept.append({"scope": "asset-history", "source": _rel(project, entry["path"]),
                         "reason": "latest-version"})
        for entry in group[KEEP_ASSET_VERSIONS:]:
            if entry["time"] >= cutoff:
                keep.add(entry["name"])
                kept.append({"scope": "asset-history", "source": _rel(project, entry["path"]),
                             "reason": "recent"})

    candidates = [
        _candidate("file", "asset-history", project, entry["path"],
                   "asset-history/" + entry["name"], os.path.getsize(entry["path"]), with_hash)
        for entry in entries if entry["name"] not in keep
    ]
    return candidates, kept


def _bundle_id(candidates: Sequence[Dict[str, Any]]) -> str:
    scopes = sorted({str(item["scope"]) for item in candidates})
    prefix = scopes[0] if len(scopes) == 1 else "mixed"
    digest = hashlib.sha256(
        "\n".join(sorted(str(item["source"]) for item in candidates)).encode("utf-8")
    ).hexdigest()[:12]
    return "%s-%s" % (prefix, digest)


def plan_archive(project: str, before_days: float = DEFAULT_BEFORE_DAYS,
                 scopes: Sequence[str] = SCOPES,
                 with_hash: bool = False) -> Dict[str, Any]:
    """只读计划：候选文件、保留原因、字节数；调用它不会改任何文件。"""
    project = os.path.abspath(project)
    cutoff = _cutoff(before_days)
    candidates: List[Dict[str, Any]] = []
    kept: List[Dict[str, Any]] = []
    scanners = {"runs": _scan_runs, "episode-plan-jobs": _scan_jobs,
                "asset-history": _scan_asset_history}
    for scope in scopes:
        scanner = scanners.get(scope)
        if scanner is None:
            continue
        found, protected = scanner(project, cutoff, with_hash)
        candidates.extend(found)
        kept.extend(protected)
    files = sum(len(item.get("files") or []) if item["kind"] == "dir" else 1
                for item in candidates)
    return {
        "ok": True,
        "project": project,
        "dry_run": True,
        "before_days": float(before_days),
        "scopes": list(scopes),
        "bundle_id": _bundle_id(candidates) if candidates else "",
        "candidates": candidates,
        "kept": kept,
        "counts": {
            "runs": sum(1 for item in candidates if item["scope"] == "runs"),
            "jobs": sum(1 for item in candidates if item["scope"] == "episode-plan-jobs"),
            "history": sum(1 for item in candidates if item["scope"] == "asset-history"),
            "files": files,
            "bytes": sum(int(item["size"]) for item in candidates),
        },
    }


# ───────────────────────── 执行 / 索引 / 恢复 ─────────────────────────


def _prune_empty_dirs(path: str, stop: str) -> None:
    current = os.path.abspath(path)
    stop = os.path.abspath(stop)
    while current and current != stop and current.startswith(stop):
        try:
            os.rmdir(current)
        except OSError:
            return
        current = os.path.dirname(current)


def _move_file(source: str, target: str) -> None:
    os.makedirs(os.path.dirname(target), exist_ok=True)
    os.replace(source, target)


def _manifest_files(candidate: Dict[str, Any]) -> List[Dict[str, Any]]:
    if candidate["kind"] == "dir":
        return list(candidate.get("files") or [])
    return [{key: candidate[key] for key in
             ("source", "archived", "size", "sha256")}]


def _bundle_manifest(project: str, bundle_id: str, candidates: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    files = []
    for candidate in candidates:
        files.extend(_manifest_files(candidate))
    return {
        "bundle_id": bundle_id,
        "project": project,
        "created_at": _now_iso(),
        "deletion_status": "moved",
        "run_count": sum(1 for item in candidates if item["scope"] == "runs"),
        "job_count": sum(1 for item in candidates if item["scope"] == "episode-plan-jobs"),
        "file_count": len(files),
        "archive_bytes": sum(int(item["size"]) for item in candidates),
        "files": files,
    }


def _bundle_dir_name(project: str, bundle_id: str) -> str:
    # 同 id 复用：恢复后再次归档同一批文件时仍落到同一个 bundle，不产生重复痕迹。
    return bundle_id


def _merge_index(project: str, bundle_manifest: Dict[str, Any], changed: bool,
                 deferred: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    directory = archive_dir(project)
    path = os.path.join(directory, INDEX_FILENAME)
    index = _read_json(path) or {}
    bundles = [item for item in index.get("bundles") or [] if isinstance(item, dict)]
    entry = dict(bundle_manifest)
    entry["deferred"] = list(deferred)
    by_id = {str(item.get("bundle_id")): item for item in bundles}
    by_id[str(entry["bundle_id"])] = entry
    bundles = [by_id[key] for key in sorted(by_id)]
    totals = {
        "run_count": sum(int(item.get("run_count") or 0) for item in bundles
                         if item.get("deletion_status") != "restored"),
        "job_count": sum(int(item.get("job_count") or 0) for item in bundles
                         if item.get("deletion_status") != "restored"),
        "file_count": sum(int(item.get("file_count") or 0) for item in bundles
                          if item.get("deletion_status") != "restored"),
        "archive_bytes": sum(int(item.get("archive_bytes") or 0) for item in bundles
                             if item.get("deletion_status") != "restored"),
    }
    payload = {
        "schema_version": INDEX_SCHEMA_VERSION,
        "project": os.path.abspath(project),
        "updated_at": _now_iso(),
        "bundles": bundles,
        "totals": totals,
    }
    if changed:
        payload["updated_at"] = _now_iso()
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    _atomic_write(path, text)
    return payload


def load_index(project: str) -> Dict[str, Any]:
    """读索引；index.json 缺失/损坏时用各 bundle 的 manifest 兜底。永不抛。"""
    project = os.path.abspath(project)
    directory = archive_dir(project)
    bundles: Dict[str, Dict[str, Any]] = {}
    index = _read_json(os.path.join(directory, INDEX_FILENAME)) or {}
    for item in index.get("bundles") or []:
        if isinstance(item, dict) and item.get("bundle_id"):
            bundles[str(item["bundle_id"])] = dict(item)
    if os.path.isdir(directory):
        for name in sorted(os.listdir(directory)):
            manifest = _read_json(os.path.join(directory, name, "manifest.json"))
            if manifest and manifest.get("bundle_id"):
                bundles.setdefault(str(manifest["bundle_id"]), manifest)
    result = [bundles[key] for key in sorted(bundles)]
    return {
        "ok": True,
        "project": project,
        "bundles": result,
        "totals": {
            "run_count": sum(int(item.get("run_count") or 0) for item in result
                             if item.get("deletion_status") != "restored"),
            "job_count": sum(int(item.get("job_count") or 0) for item in result
                             if item.get("deletion_status") != "restored"),
            "file_count": sum(int(item.get("file_count") or 0) for item in result
                              if item.get("deletion_status") != "restored"),
            "archive_bytes": sum(int(item.get("archive_bytes") or 0) for item in result
                                 if item.get("deletion_status") != "restored"),
        },
    }


def archive_project(project: str, before_days: float = DEFAULT_BEFORE_DAYS,
                    dry_run: bool = True,
                    scopes: Sequence[str] = SCOPES) -> Dict[str, Any]:
    """归档一个项目；默认 dry-run，`dry_run=False` 才移动文件。"""
    project = os.path.abspath(project)
    plan = plan_archive(project, before_days=before_days, scopes=scopes,
                        with_hash=not dry_run)
    if dry_run or not plan["candidates"]:
        plan["dry_run"] = bool(dry_run)
        plan["applied"] = False
        plan["changed"] = 0
        return plan

    bundle_id = plan["bundle_id"]
    bundle_name = _bundle_dir_name(project, bundle_id)
    bundle_root = os.path.join(archive_dir(project), bundle_name)
    manifest = _bundle_manifest(project, bundle_name, plan["candidates"])
    _atomic_json(os.path.join(bundle_root, "manifest.json"), manifest)

    deferred: List[Dict[str, Any]] = []
    moved = 0
    for candidate in plan["candidates"]:
        if candidate["kind"] == "dir":
            failed = False
            for item in candidate.get("files") or []:
                try:
                    _move_file(os.path.join(project, item["source"].replace("/", os.sep)),
                               os.path.join(bundle_root, item["archived"].replace("/", os.sep)))
                    moved += 1
                except OSError as error:
                    failed = True
                    deferred.append({"source": item["source"], "error": str(error)})
            if not failed:
                _prune_empty_dirs(os.path.join(project, candidate["source"].replace("/", os.sep)),
                                  os.path.join(project, ".studio"))
        else:
            try:
                _move_file(os.path.join(project, candidate["source"].replace("/", os.sep)),
                           os.path.join(bundle_root, candidate["archived"].replace("/", os.sep)))
                moved += 1
            except OSError as error:
                deferred.append({"source": candidate["source"], "error": str(error)})

    manifest["deletion_status"] = "partial" if deferred else "moved"
    manifest["deferred"] = deferred
    if deferred:
        blocked = [str(item["source"]) for item in deferred]
        manifest["files"] = [
            item for item in manifest["files"]
            if not any(str(item["source"]) == prefix or
                       str(item["source"]).startswith(prefix + "/") for prefix in blocked)
        ]
        manifest["file_count"] = len(manifest["files"])
        manifest["archive_bytes"] = sum(int(item.get("size") or 0)
                                        for item in manifest["files"])
        manifest["run_count"] = sum(1 for item in manifest["files"]
                                    if str(item["source"]).startswith(".studio/runs/"))
        manifest["job_count"] = sum(1 for item in manifest["files"]
                                    if "/state.json" in str(item["source"]))
    _atomic_json(os.path.join(bundle_root, "manifest.json"), manifest)
    index = _merge_index(project, manifest, changed=True, deferred=deferred)

    plan["dry_run"] = False
    plan["applied"] = True
    plan["changed"] = moved
    plan["bundle"] = bundle_name
    plan["bundle_path"] = bundle_root
    plan["index_totals"] = index["totals"]
    plan["deferred"] = deferred
    return plan


def archive_workspace(root: Optional[str] = None, before_days: float = DEFAULT_BEFORE_DAYS,
                      dry_run: bool = True, scopes: Sequence[str] = SCOPES) -> Dict[str, Any]:
    """工作区级：`<root>/.studio` 与 `projects/*` 各归档自己的三处记录。"""
    root = os.path.abspath(root or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    targets = [root]
    projects = os.path.join(root, "projects")
    if os.path.isdir(projects):
        for name in sorted(os.listdir(projects)):
            path = os.path.join(projects, name)
            if os.path.isdir(path):
                targets.append(path)
    seen = set()
    results = []
    for target in targets:
        real = os.path.realpath(target)
        if real in seen:
            continue
        seen.add(real)
        results.append(archive_project(target, before_days=before_days, dry_run=dry_run,
                                       scopes=scopes))
    return {
        "ok": all(item.get("ok") for item in results),
        "root": root,
        "dry_run": bool(dry_run),
        "targets": results,
        "changed": sum(int(item.get("changed") or 0) for item in results),
    }


def restore(project: str, bundle_id: str, dry_run: bool = False) -> Dict[str, Any]:
    """把一个 bundle 里的文件按 manifest 移回原位。

    幂等：目标已存在且 sha 相同 → 跳过；目标存在但内容不同 → 拒绝覆盖。
    """
    project = os.path.abspath(project)
    bundle_root = os.path.join(archive_dir(project), bundle_id)
    manifest_path = os.path.join(bundle_root, "manifest.json")
    manifest = _read_json(manifest_path)
    if not manifest:
        raise ValueError("找不到归档 bundle：%s" % bundle_id)
    actions = []
    restored = 0
    skipped = 0
    for item in manifest.get("files") or []:
        source = os.path.join(project, str(item.get("source") or "").replace("/", os.sep))
        archived = os.path.join(bundle_root, str(item.get("archived") or "").replace("/", os.sep))
        expected = str(item.get("sha256") or "")
        if not os.path.isfile(archived):
            if os.path.isfile(source):
                skipped += 1
                actions.append({"source": item.get("source"), "action": "already-restored"})
            else:
                actions.append({"source": item.get("source"), "action": "missing"})
            continue
        if os.path.isfile(source):
            if expected and _sha256(source) == expected:
                skipped += 1
                actions.append({"source": item.get("source"), "action": "skip-same"})
                continue
            raise ValueError("目标已存在且内容不同，拒绝覆盖：%s" % item.get("source"))
        actions.append({"source": item.get("source"), "action": "restore"})
        if dry_run:
            continue
        os.makedirs(os.path.dirname(source), exist_ok=True)
        shutil.move(archived, source)
        if expected and _sha256(source) != expected:
            raise ValueError("恢复后 sha 不一致：%s" % item.get("source"))
        restored += 1
    if dry_run:
        return {"ok": True, "bundle_id": bundle_id, "dry_run": True,
                "restored": 0, "skipped": skipped, "actions": actions}
    manifest["deletion_status"] = "restored"
    manifest["restored_at"] = _now_iso()
    _atomic_json(manifest_path, manifest)
    _merge_index(project, manifest, changed=True, deferred=[])
    return {"ok": True, "bundle_id": bundle_id, "dry_run": False,
            "restored": restored, "skipped": skipped, "actions": actions}


def maybe_archive(project: str) -> Dict[str, Any]:
    """新任务开始时的检查：默认只做 dry-run；`DRAMA_RUN_ARCHIVE_AUTO=1` 才移动。

    任何异常都吞掉：归档失败绝不能拖垮 start()/create_job()。
    """
    auto = os.environ.get("DRAMA_RUN_ARCHIVE_AUTO") == "1"
    try:
        result = archive_project(project, dry_run=not auto)
        result["auto"] = auto
        return result
    except Exception as error:  # 归档是旁路，不进入业务失败路径
        return {"ok": False, "project": os.path.abspath(project), "error": str(error)}


# ───────────────────────── CLI / 自检 ─────────────────────────


def _tree_state(root: str) -> Tuple[int, str]:
    """目录树状态：文件数 + 所有 (相对路径, sha256) 的合并摘要。"""
    entries = []
    for base, _dirs, names in os.walk(root):
        for name in sorted(names):
            path = os.path.join(base, name)
            entries.append("%s:%s" % (_rel(root, path), _sha256(path)))
    return len(entries), hashlib.sha256("\n".join(sorted(entries)).encode("utf-8")).hexdigest()


def _write_run(path: str, run_id: str, status: str, updated: str, ep: int = 1) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    payload = {"id": run_id, "project": os.path.dirname(os.path.dirname(
        os.path.dirname(path))), "ep": ep, "status": status, "updated_at": updated,
        "created_at": updated, "schema_version": 2, "stages": []}
    with open(path, "w", encoding="utf-8", newline="\n") as stream:
        json.dump(payload, stream, ensure_ascii=False)


def _self_test() -> int:
    """反证：干跑零变更、连跑两次零变更、运行中不归档、读取侧正常、恢复逐字节一致。"""
    root = tempfile.mkdtemp(prefix="run-archive-selftest-")
    project = os.path.join(root, "projects", "demo")
    old = time.time() - 90 * 86400
    stamp = datetime.fromtimestamp(old).astimezone().isoformat(timespec="seconds")
    runs = os.path.join(project, ".studio", "runs")
    for index in range(5):
        _write_run(os.path.join(runs, "run_old_%d.json" % index), "run_old_%d" % index,
                   "done", stamp)
    _write_run(os.path.join(runs, "run_new.json"), "run_new", "done",
               datetime.now().astimezone().isoformat(timespec="seconds"))
    _write_run(os.path.join(runs, "run_running.json"), "run_running", "running",
               datetime.now().astimezone().isoformat(timespec="seconds"))
    _write_run(os.path.join(runs, "run_failed_old.json"), "run_failed_old", "failed", stamp)

    jobs = os.path.join(project, ".studio", "episode-plan-jobs")
    for name, status, when in (("job_done_old", "completed", old),
                               ("job_done_old2", "completed", old),
                               ("job_running", "queued", time.time()),
                               ("job_interrupted", "interrupted", old)):
        directory = os.path.join(jobs, name)
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, "state.json"), "w", encoding="utf-8",
                  newline="\n") as stream:
            json.dump({"job_id": name, "status": status, "updated_at": when}, stream)
        with open(os.path.join(directory, "events.jsonl"), "w", encoding="utf-8",
                  newline="\n") as stream:
            stream.write('{"sequence":1}\n')
        os.utime(directory, (when, when))

    history = os.path.join(project, "assets", "ref", ".history")
    os.makedirs(history, exist_ok=True)
    for index in range(5):
        path = os.path.join(history, "CHR-001_2024010%d_010101.png" % index)
        with open(path, "wb") as stream:
            stream.write(("asset-%d" % index).encode("utf-8"))
        os.utime(path, (old, old))
    os.makedirs(os.path.join(project, "assets"), exist_ok=True)
    with open(os.path.join(project, "assets", "asset_provenance.json"), "w",
              encoding="utf-8", newline="\n") as stream:
        json.dump({"artifacts": [{"artifact": {
            "path": "assets/ref/.history/CHR-001_20240100_010101.png"}}]}, stream)

    before = _tree_state(project)
    dry = archive_project(project, before_days=30, dry_run=True)
    after_dry = _tree_state(project)
    assert before == after_dry, "dry-run 改动了文件"
    print("[1] dry-run 零变更：files=%d sha=%s → files=%d sha=%s；候选=%d"
          % (before[0], before[1][:12], after_dry[0], after_dry[1][:12],
             len(dry["candidates"])))

    applied = archive_project(project, before_days=30, dry_run=False)
    first = _tree_state(project)
    index_path = os.path.join(archive_dir(project), INDEX_FILENAME)
    with open(index_path, encoding="utf-8") as stream:
        index_text = stream.read()
    second = archive_project(project, before_days=30, dry_run=False)
    second_state = _tree_state(project)
    with open(index_path, encoding="utf-8") as stream:
        index_text_2 = stream.read()
    assert second["changed"] == 0 and first == second_state and index_text == index_text_2, \
        "第二次执行仍有变更"
    print("[2] 连跑两次零变更：first=%s second=%s changed=%d bundles=%d"
          % (first[1][:12], second_state[1][:12], second["changed"],
             len(load_index(project)["bundles"])))

    hot_runs = sorted(os.listdir(runs))
    assert "run_running.json" in hot_runs and "run_new.json" in hot_runs
    hot_jobs = sorted(os.listdir(jobs))
    assert "job_running" in hot_jobs and "job_interrupted" in hot_jobs
    hot_history = sorted(os.listdir(history))
    assert "CHR-001_20240100_010101.png" in hot_history
    print("[3] 运行中/续跑/最近未被归档：runs=%s jobs=%s history=%d 份"
          % (hot_runs, hot_jobs, len(hot_history)))

    import pipeline_run
    listed = pipeline_run.list_runs(root=root, status="all", limit=20)
    recovered = pipeline_run.recover_all(root=root)
    print("[4] 读取侧正常：list_runs=%d 行，recover_all=%s，历史剩余可解析=%d"
          % (len(listed["runs"]), recovered,
             sum(1 for name in hot_history if _history_key(name))))

    archived = applied["candidates"][0]
    archived_path = os.path.join(applied["bundle_path"],
                                 archived["archived"].replace("/", os.sep))
    digest = _sha256(archived_path)
    result = restore(project, applied["bundle"], dry_run=False)
    restored_path = os.path.join(project, archived["source"].replace("/", os.sep))
    restored_digest = _sha256(restored_path)
    again = restore(project, applied["bundle"], dry_run=False)
    assert digest == restored_digest and again["restored"] == 0, "恢复不幂等或内容不一致"
    print("[5] 恢复逐字节一致：bundle sha=%s restored=%d ；再次 restore restored=%d"
          % (digest[:12], result["restored"], again["restored"]))
    shutil.rmtree(root, ignore_errors=True)
    print("OK")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="P6 运行记录归档（默认 dry-run）")
    parser.add_argument("--root", default=None, help="工作区根目录（默认仓库根）")
    parser.add_argument("--project", default=None, help="只处理单个项目目录")
    parser.add_argument("--before-days", type=float, default=DEFAULT_BEFORE_DAYS,
                        help="热数据天数，默认 30")
    parser.add_argument("--scopes", default=",".join(SCOPES),
                        help="逗号分隔：runs,episode-plan-jobs,asset-history")
    parser.add_argument("--apply", action="store_true", help="真正移动文件（默认只打印计划）")
    parser.add_argument("--restore", default=None, metavar="BUNDLE",
                        help="把指定 bundle 恢复回原位")
    parser.add_argument("--self-test", action="store_true", help="跑反证并退出")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()

    scopes = tuple(item.strip() for item in str(args.scopes).split(",") if item.strip())
    if args.restore:
        if not args.project:
            parser.error("--restore 需要同时给 --project")
        result = restore(args.project, args.restore, dry_run=not args.apply)
    elif args.project:
        result = archive_project(args.project, before_days=args.before_days,
                                 dry_run=not args.apply, scopes=scopes)
    else:
        result = archive_workspace(args.root, before_days=args.before_days,
                                   dry_run=not args.apply, scopes=scopes)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
