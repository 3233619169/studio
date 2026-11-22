#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Durable provenance helpers for episode media and generated asset versions."""

from __future__ import annotations

import datetime
import json
import os
import argparse
import sys
import threading
import uuid
from typing import Any, Dict, List, Optional

import fsio
import hashutil

_LOCK = threading.RLock()
MEDIA_GROUPS = {"image": "images", "video": "videos", "audio": "voices"}
ACTIVE_STATUSES = {"submitted", "running", "needs_query"}


def now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def new_request_id() -> str:
    return "req_" + uuid.uuid4().hex


def sha256_bytes(data: bytes) -> str:
    """字节摘要（带清单前缀）：实现在 `hashutil.sha256_bytes`。"""
    return hashutil.label(hashutil.sha256_bytes(data))


def sha256_text(text: Any) -> str:
    """文本摘要（带清单前缀）：实现在 `hashutil.sha256_text`。"""
    return hashutil.label(hashutil.sha256_text(text))


def sha256_file(path: str) -> Optional[str]:
    """文件字节摘要（带清单前缀）：实现在 `hashutil.sha256_file`；缺失返回 None。"""
    return hashutil.label(hashutil.sha256_file(path))


def canonical_hash(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), default=str)
    return sha256_text(payload)


def _safe_project_path(project_dir: str, rel: str) -> str:
    normalized = str(rel or "").split("?", 1)[0].replace("\\", "/").lstrip("/")
    if not normalized or any(part == ".." for part in normalized.split("/")):
        return ""
    root = os.path.realpath(project_dir)
    path = os.path.realpath(os.path.join(root, normalized.replace("/", os.sep)))
    try:
        if os.path.commonpath([root, path]) != root:
            return ""
    except ValueError:
        return ""
    return path


def manifest_source_mismatches(project_dir: str, manifest: Dict[str, Any]) -> List[str]:
    provenance = manifest.get("provenance") or {}
    hashes = provenance.get("source_hashes") or {}
    paths = provenance.get("source_paths") or {}
    mismatches = []
    for name, expected in hashes.items():
        rel = paths.get(name)
        if not expected or not rel:
            continue
        actual = sha256_file(_safe_project_path(project_dir, rel))
        if actual != expected:
            mismatches.append(str(name))
    return mismatches


def references_are_current(project_dir: str, references: Any) -> bool:
    for reference in references or []:
        uri = str(reference.get("uri") or "").strip()
        if not uri:
            continue
        expected = reference.get("sha256")
        if not expected or sha256_file(_safe_project_path(project_dir, uri)) != expected:
            return False
    return True


def _atomic_json(path: str, payload: Dict[str, Any]) -> None:
    """原子写 JSON：字段排序（实现在 `fsio.atomic_json`）。"""
    fsio.atomic_json(path, payload, sort_keys=True)


def episode_manifest_path(project_dir: str, episode: int) -> str:
    return os.path.join(project_dir, "media", "ep-%03d" % int(episode),
                        "production_manifest.json")


def _ensure_episode_manifest(project_dir: str, episode: int) -> str:
    path = episode_manifest_path(project_dir, episode)
    if os.path.isfile(path):
        return path
    # Use the production compiler's real H3/script source. Never fabricate prompts.
    import producer
    ok, result = producer.process_production(project_dir, int(episode),
                                             dry_run=False, confirm=True)
    if not ok or not os.path.isfile(path):
        raise ValueError(str(result))
    return path


def load_episode_manifest(project_dir: str, episode: int, create: bool = False):
    path = episode_manifest_path(project_dir, episode)
    if create:
        path = _ensure_episode_manifest(project_dir, episode)
    if not os.path.isfile(path):
        return path, None
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), dict):
        raise ValueError("production manifest 格式错误: " + path)
    return path, data


def _task_list(manifest: Dict[str, Any], kind: str) -> List[Dict[str, Any]]:
    group = MEDIA_GROUPS.get(kind, kind)
    tasks = (manifest.get("tasks") or {}).get(group) or []
    return [t for t in tasks if isinstance(t, dict)]




def reference_snapshot(project_dir: str, references: Any) -> List[Dict[str, Any]]:
    if isinstance(references, dict):
        rows = [{"slot": str(k), "uri": str(v or "")} for k, v in references.items()]
    elif isinstance(references, (list, tuple)):
        rows = [{"slot": str(i + 1), "uri": str(v or "")} for i, v in enumerate(references)]
    else:
        rows = []
    root = os.path.realpath(project_dir)
    for row in rows:
        uri = row["uri"]
        path = uri.split("?", 1)[0]
        if path.startswith("file://"):
            path = path[7:]
        elif path.startswith("/"):
            path = path.lstrip("/").replace("/", os.sep)
        candidate = os.path.realpath(os.path.join(root, path)) if path else ""
        try:
            in_project = bool(candidate and os.path.commonpath([root, candidate]) == root)
        except ValueError:
            in_project = False
        if in_project:
            row["sha256"] = sha256_file(candidate)
        else:
            row["sha256"] = None
    return rows


def request_fingerprint(provider: str, model: str, prompt: str,
                        params: Dict[str, Any], references: List[Dict[str, Any]]) -> str:
    return canonical_hash({"provider": provider, "model": model,
                           "prompt_sha256": sha256_text(prompt),
                           "params": params, "references": references})


def find_inflight(project_dir: str, episode: int, kind: str,
                  fingerprint: str, segment: Optional[int] = None,
                  shot_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    _path, manifest = load_episode_manifest(project_dir, episode)
    if not manifest:
        return None
    for task in _task_list(manifest, kind):
        if segment is not None and int(task.get("segment") or -1) != int(segment):
            continue
        if shot_id is not None and int(task.get("shot_id") or -1) != int(shot_id):
            continue
        prov = task.get("provenance") or {}
        if prov.get("request_fingerprint") == fingerprint and task.get("status") in ACTIVE_STATUSES:
            return task
    return None


def update_episode_task(project_dir: str, episode: int, kind: str,
                        updates: Dict[str, Any], segment: Optional[int] = None,
                        shot_id: Optional[int] = None, task_id: str = "", target_file: str = "",
                        prompt: str = "", create: bool = True) -> Optional[Dict[str, Any]]:
    """Atomically persist state and provenance on the matching manifest task."""
    with _LOCK:
        path, manifest = load_episode_manifest(project_dir, episode, create=create)
        if manifest is None:
            return None
        group = MEDIA_GROUPS.get(kind, kind)
        manifest.setdefault("tasks", {}).setdefault(group, [])
        tasks = _task_list(manifest, kind)
        task = None
        if task_id:
            task = next((t for t in tasks if str(t.get("task_id") or "") == str(task_id)), None)
        if task is None and segment is not None:
            task = next((t for t in tasks if int(t.get("segment") or -1) == int(segment)), None)
        if task is None and shot_id is not None:
            task = next((t for t in tasks if int(t.get("shot_id") or -1) == int(shot_id)), None)
        if task is None:
            task = {"task_id": task_id or ("%s_EP%03d_SEG%02d" % (kind.upper(), episode, segment or 0)),
                    "status": "planned", "segment": segment, "target_file": target_file,
                    "prompt": prompt, "prompt_hash": sha256_text(prompt) if prompt else None}
            if shot_id is not None:
                task["shot_id"] = int(shot_id)
            manifest["tasks"][group].append(task)
        prov = task.setdefault("provenance", {})
        incoming_prov = updates.get("provenance") or {}
        incoming_prompt = prompt or updates.get("prompt")
        voice_replaced = group == "voices" and (
            (incoming_prompt is not None and sha256_text(incoming_prompt) != task.get("prompt_hash"))
            or bool(updates.get("new_attempt"))
            or (incoming_prov.get("request_id") is not None
                and incoming_prov["request_id"] != prov.get("request_id"))
            or (target_file and target_file != task.get("target_file")))
        if voice_replaced:
            # Replacement takes cannot inherit earlier measurements or approval.
            for key in ("duration_sec", "duration_source", "review", "qc"):
                task.pop(key, None)
            task["status"] = "planned"
        if target_file:
            task["target_file"] = target_file
        if prompt:
            new_prompt_hash = sha256_text(prompt)
            if task.get("prompt_hash") and task.get("prompt_hash") != new_prompt_hash:
                prov.setdefault("attempts", []).append({
                    "request_id": new_request_id(), "status": "stale_prompt",
                    "prompt_snapshot": task.get("prompt", ""),
                    "prompt_hash": task.get("prompt_hash"),
                    "previous_status": task.get("status"), "stale_at": now_iso(),
                })
                task.pop("review", None)
                task.pop("qc", None)
                task["status"] = "planned"
            task["prompt"] = prompt
            task["prompt_hash"] = new_prompt_hash
        prov.update(updates.get("provenance") or {})
        if updates.get("new_attempt"):
            prov.setdefault("attempts", []).append(updates["new_attempt"])
        if updates.get("attempt_update"):
            attempt_update = updates["attempt_update"]
            attempts = prov.setdefault("attempts", [])
            existing = next((a for a in attempts
                             if a.get("request_id") == attempt_update.get("request_id")), None)
            if existing is None:
                attempts.append(attempt_update)
            else:
                existing.update(attempt_update)
        if "status" in updates:
            task["status"] = updates["status"]
        for key, value in updates.items():
            if key not in ("provenance", "status", "new_attempt", "attempt_update"):
                task[key] = value
        artifact_path = task.get("target_file") or task.get("source_media_uri") or ""
        if artifact_path:
            absolute = os.path.realpath(os.path.join(project_dir, artifact_path))
            root = os.path.realpath(project_dir)
            try:
                in_project = os.path.commonpath([root, absolute]) == root
            except ValueError:
                in_project = False
            if in_project and os.path.isfile(absolute):
                prov["artifact"] = {"path": artifact_path.replace("\\", "/"),
                                    "sha256": sha256_file(absolute),
                                    "size_bytes": os.path.getsize(absolute),
                                    "verified_at": now_iso()}
        manifest.setdefault("provenance", {})["updated_at"] = now_iso()
        _atomic_json(path, manifest)
        return task


def record_asset_artifact(project_dir: str, code: str, view: str, filename: str,
                          prompt: str, provider: str, model: str,
                          params: Dict[str, Any], request_id: str,
                          provider_request_id: str = "", references: Any = None,
                          status: str = "needs_review", failure: str = "") -> Dict[str, Any]:
    """Append an immutable asset-generation attempt and point to its artifact hash."""
    path = os.path.join(project_dir, "assets", "asset_provenance.json")
    artifact_path = os.path.join(project_dir, "assets", "ref", filename) if filename else ""
    row = {
        "request_id": request_id,
        "provider_request_id": provider_request_id or None,
        "provider": provider,
        "model": model,
        "asset_code": code,
        "view": view,
        "status": status,
        "created_at": now_iso(),
        "prompt": prompt,
        "prompt_sha256": sha256_text(prompt) if prompt else None,
        "parameter_snapshot": params,
        "parameter_hash": canonical_hash(params),
        "references": reference_snapshot(project_dir, references),
        "artifact": ({"path": os.path.relpath(artifact_path, project_dir).replace("\\", "/"),
                      "sha256": sha256_file(artifact_path),
                      "size_bytes": os.path.getsize(artifact_path),
                      "verified_at": now_iso()} if artifact_path and os.path.isfile(artifact_path) else None),
        "failure": failure or None,
    }
    with _LOCK:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            data = {"schema_version": "1.0", "artifacts": []}
        data.setdefault("schema_version", "1.0")
        artifacts = data.setdefault("artifacts", [])
        old_idx = next((i for i, old in enumerate(artifacts)
                        if old.get("request_id") == request_id), None)
        if old_idx is None:
            artifacts.append(row)
        else:
            row["created_at"] = artifacts[old_idx].get("created_at", row["created_at"])
            row["updated_at"] = now_iso()
            artifacts[old_idx] = row
        _atomic_json(path, data)
    return row


def archive_asset_artifact(project_dir: str, code: str, view: str,
                           filename: str, history_filename: str) -> bool:
    """Move the current attempt's provenance pointer with its file into history."""
    path = os.path.join(project_dir, "assets", "asset_provenance.json")
    current_rel = "assets/ref/" + filename
    history_rel = "assets/ref/.history/" + history_filename
    history_abs = os.path.join(project_dir, "assets", "ref", ".history", history_filename)
    digest = sha256_file(history_abs)
    if not digest:
        return False
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return False
    with _LOCK:
        for row in reversed(data.get("artifacts") or []):
            artifact = row.get("artifact") or {}
            if (row.get("asset_code") == code and row.get("view") == view
                    and artifact.get("path") == current_rel and artifact.get("sha256") == digest):
                artifact["path"] = history_rel
                artifact["archived_at"] = now_iso()
                _atomic_json(path, data)
                return True
    return False


def review_asset_artifact(project_dir: str, code: str, view: str, filename: str,
                          accepted: bool, note: str, failure_label: str = "other",
                          expected_sha256: str = "", prompt_sha256: str = "") -> Dict[str, Any]:
    """Bind an asset decision to the current immutable artifact hash."""
    rel = "assets/ref/" + filename
    absolute = os.path.realpath(os.path.join(project_dir, rel.replace("/", os.sep)))
    root = os.path.realpath(project_dir)
    try:
        inside_root = os.path.commonpath([root, absolute]) == root
    except ValueError:
        inside_root = False
    digest = sha256_file(absolute) if inside_root else None
    if not digest:
        raise ValueError("asset artifact is missing or outside the project")
    if expected_sha256 and expected_sha256 != digest:
        raise ValueError("asset changed while review was open; reload and review the current version")
    if not accepted and not str(note or "").strip():
        raise ValueError("rejected asset review requires a non-empty note")
    path = os.path.join(project_dir, "assets", "asset_provenance.json")
    with _LOCK:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            data = {"schema_version": "1.0", "artifacts": []}
        row = next((candidate for candidate in reversed(data.get("artifacts") or [])
                    if candidate.get("asset_code") == code and candidate.get("view") == view
                    and (candidate.get("artifact") or {}).get("path") == rel
                    and (candidate.get("artifact") or {}).get("sha256") == digest), None)
        if not row:
            raise ValueError("asset provenance is missing or stale; refresh the asset gallery")
        row["status"] = "accepted" if accepted else "rejected"
        row["review"] = {
            "decision": row["status"], "note": str(note).strip(),
            "reviewed_at": now_iso(), "artifact_sha256": digest,
            "prompt_sha256": prompt_sha256 or None,
            "failure_label": (failure_label or "other") if not accepted else None,
        }
        row["updated_at"] = now_iso()
        _atomic_json(path, data)
        return row


def _self_test() -> int:
    """Offline checks for stable hashes, idempotency keys, and task recovery."""
    import tempfile

    assert sha256_bytes(b"abc") == "sha256:ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert canonical_hash({"a": 1, "b": 2}) == canonical_hash({"b": 2, "a": 1})
    first = request_fingerprint("local", "model-a", "prompt", {"seed": 1}, [])
    assert first != request_fingerprint("local", "model-a", "prompt", {"seed": 2}, [])
    with tempfile.TemporaryDirectory(prefix="media-provenance-") as root:
        path = episode_manifest_path(root, 1)
        _atomic_json(path, {"schema_version": "2.0", "episode": 1,
                            "tasks": {"images": [], "videos": [], "voices": []}})
        task = update_episode_task(root, 1, "video", {
            "status": "submitted",
            "provenance": {"request_id": "req_fixture", "request_fingerprint": first},
        }, segment=1, task_id="VID_001")
        assert task and task["status"] == "submitted"
        recovered = find_inflight(root, 1, "video", first, segment=1)
        assert recovered and recovered["task_id"] == "VID_001"
        update_episode_task(root, 1, "video", {"status": "succeeded"}, segment=1)
        assert find_inflight(root, 1, "video", first, segment=1) is None
    print("media_provenance.py self-test passed")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Media provenance library checks")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return _self_test()
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())

