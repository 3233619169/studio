#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rebuild a production delivery ZIP from an accepted episode manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import media_provenance as mp


def _safe_rel(project_dir: str, rel: str) -> str:
    rel = str(rel or "").replace("\\", "/").strip("/")
    if not rel or rel.startswith("../") or "/../" in "/" + rel + "/":
        raise ValueError("manifest contains an unsafe artifact path: %s" % rel)
    root = os.path.realpath(project_dir)
    path = os.path.realpath(os.path.join(root, rel.replace("/", os.sep)))
    try:
        if os.path.commonpath([root, path]) != root:
            raise ValueError("manifest artifact escapes project root: %s" % rel)
    except ValueError as exc:
        if "escapes" in str(exc):
            raise
        raise ValueError("manifest artifact escapes project root: %s" % rel)
    return path


def _read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _manifest_artifacts(manifest, project_dir):
    files = {}
    tasks = manifest.get("tasks") or {}
    for group in ("images", "videos", "voices"):
        for task in tasks.get(group, []) or []:
            task_id = task.get("task_id") or "unknown"
            rel = task.get("target_file") or task.get("source_media_uri") or ""
            prov = task.get("provenance") or {}
            artifact = prov.get("artifact") or {}
            if task.get("status") != "accepted":
                raise ValueError("%s is %s, not accepted" % (task_id, task.get("status", "planned")))
            if not rel or artifact.get("path") != rel:
                raise ValueError("%s has no matching provenance artifact path" % task_id)
            path = _safe_rel(project_dir, rel)
            digest = mp.sha256_file(path)
            if not digest or digest != artifact.get("sha256"):
                raise ValueError("%s artifact hash does not match: %s" % (task_id, rel))
            if not prov.get("request_id"):
                raise ValueError("%s is missing request_id" % task_id)
            if (task.get("qc") or {}).get("artifact_sha256") != digest or (task.get("qc") or {}).get("decode_status") != "passed":
                raise ValueError("%s has no current passing machine QC" % task_id)
            review = task.get("review") or {}
            if review.get("decision") != "accepted" or review.get("artifact_sha256") != digest:
                raise ValueError("%s has no matching human acceptance" % task_id)
            if not mp.references_are_current(project_dir, prov.get("references")):
                raise ValueError("%s has a stale or unhashed reference snapshot" % task_id)
            files[rel] = {"path": path, "sha256": digest, "task_id": task_id}

    render = manifest.get("render") or {}
    if render.get("status") != "accepted":
        raise ValueError("render is not accepted")
    if (render.get("qc") or {}).get("status") != "accepted" or (render.get("qc") or {}).get("decode_status") != "passed":
        raise ValueError("render has no passing ffprobe and full-decode QC")
    artifact = render.get("artifact") or {}
    rel = artifact.get("path") or ""
    path = _safe_rel(project_dir, rel)
    digest = mp.sha256_file(path)
    if not digest or digest != artifact.get("sha256"):
        raise ValueError("render artifact hash does not match: %s" % rel)
    if not render.get("request_id"):
        raise ValueError("render is missing request_id")
    review = render.get("review") or {}
    if review.get("decision") != "accepted" or review.get("artifact_sha256") != digest:
        raise ValueError("render has no matching human acceptance")
    files[rel] = {"path": path, "sha256": digest, "task_id": "render"}
    return files


def build_delivery_zip(manifest_path: str, project_dir: str, out_path: str = ""):
    manifest_path = os.path.abspath(manifest_path)
    project_dir = os.path.abspath(project_dir)
    manifest = _read_json(manifest_path)
    if str(manifest.get("schema_version", "")).split(".")[0] != "2":
        raise ValueError("production_manifest schema v2 is required")
    if (manifest.get("media_qc") or {}).get("status") != "accepted":
        raise ValueError("media_qc must be accepted before packaging")
    mismatches = mp.manifest_source_mismatches(project_dir, manifest)
    if mismatches:
        raise ValueError("manifest sources are stale: " + ", ".join(mismatches))
    if not isinstance(manifest.get("edit_manifest"), dict):
        raise ValueError("manifest is missing the frozen edit_manifest")
    files = _manifest_artifacts(manifest, project_dir)
    manifest_rel = os.path.relpath(manifest_path, project_dir).replace("\\", "/")
    files[manifest_rel] = {"path": manifest_path, "sha256": mp.sha256_file(manifest_path),
                           "task_id": "production_manifest"}

    ep = int(manifest.get("episode") or 1)
    out_path = os.path.abspath(out_path or os.path.join(
        project_dir, "deliver", "ep-%03d_delivery.zip" % ep))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    index = {"schema_version": "1.0", "episode": ep,
             "manifest": manifest_rel, "manifest_sha256": files[manifest_rel]["sha256"],
             "files": {rel: {"sha256": row["sha256"], "task_id": row["task_id"]}
                       for rel, row in sorted(files.items())}}
    tmp = out_path + ".tmp"
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for rel, row in sorted(files.items()):
            info = zipfile.ZipInfo("media/" + rel, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            with open(row["path"], "rb") as handle:
                archive.writestr(info, handle.read())
        for name, payload in (
            ("edit_manifest.json", manifest["edit_manifest"]),
            ("delivery_index.json", index),
        ):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, json.dumps(payload, ensure_ascii=False,
                                              sort_keys=True, indent=2) + "\n")
    with zipfile.ZipFile(tmp, "r") as archive:
        names = set(archive.namelist())
        required = {"edit_manifest.json", "delivery_index.json"} | {
            "media/" + rel for rel in files}
        if not required <= names:
            os.remove(tmp)
            raise ValueError("delivery archive is missing manifest references")
        for rel, row in files.items():
            digest = "sha256:" + hashlib.sha256(archive.read("media/" + rel)).hexdigest()
            if digest != row["sha256"]:
                os.remove(tmp)
                raise ValueError("delivery archive verification failed: " + rel)
    os.replace(tmp, out_path)
    return out_path, index


def _self_test():
    import tempfile
    with tempfile.TemporaryDirectory(prefix="delivery-rebuild-") as root:
        os.makedirs(os.path.join(root, "media", "ep-001"))
        os.makedirs(os.path.join(root, "deliver"))
        os.makedirs(os.path.join(root, "deliver", "videos"))
        media_paths = ["media/ep-001/frame.png", "deliver/videos/seg_001_01.mp4",
                       "media/ep-001/voice_01.mp3", "deliver/ep-001_roughcut.mp4"]
        for i, rel in enumerate(media_paths):
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as handle:
                handle.write(("fixture-%d" % i).encode())
        tasks = {"images": [], "videos": [], "voices": []}
        for group, rel, task_id in (("images", media_paths[0], "IMG_1"),
                                    ("videos", media_paths[1], "VID_1"),
                                    ("voices", media_paths[2], "TTS_1")):
            tasks[group].append({"task_id": task_id, "status": "accepted", "target_file": rel,
                                 "qc": {"artifact_sha256": mp.sha256_file(os.path.join(root, rel)),
                                        "decode_status": "passed"},
                                 "review": {"decision": "accepted",
                                            "artifact_sha256": mp.sha256_file(os.path.join(root, rel))},
                                 "provenance": {"request_id": "req_test",
                                                "artifact": {"path": rel,
                                                             "sha256": mp.sha256_file(os.path.join(root, rel))}}})
        render_rel = media_paths[3]
        manifest = {"schema_version": "2.0", "episode": 1,
                    "media_qc": {"status": "accepted"}, "tasks": tasks,
                    "edit_manifest": {"episode": 1, "shots": []},
                    "render": {"status": "accepted", "request_id": "req_render_test",
                        "qc": {"status": "accepted", "decode_status": "passed"},
                        "review": {"decision": "accepted",
                                   "artifact_sha256": mp.sha256_file(os.path.join(root, render_rel))},
                        "artifact": {"path": render_rel,
                                     "sha256": mp.sha256_file(os.path.join(root, render_rel))}}}
        manifest_path = os.path.join(root, "media", "ep-001", "production_manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        archive, index = build_delivery_zip(manifest_path, root)
        assert os.path.isfile(archive) and len(index["files"]) == 5
        with zipfile.ZipFile(archive) as zipped:
            assert "edit_manifest.json" in zipped.namelist()
            assert "delivery_index.json" in zipped.namelist()
        tasks["videos"][0]["status"] = "needs_review"
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        try:
            build_delivery_zip(manifest_path, root, os.path.join(root, "deliver", "blocked.zip"))
        except ValueError as exc:
            assert "not accepted" in str(exc)
        else:
            raise AssertionError("unaccepted media must block delivery packaging")
    print("rebuild_delivery.py self-test passed")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Rebuild a delivery ZIP from production_manifest.json")
    parser.add_argument("--project", default=".")
    parser.add_argument("--episode", type=int, default=1)
    parser.add_argument("--manifest")
    parser.add_argument("--out")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return _self_test()
    manifest = args.manifest or mp.episode_manifest_path(args.project, args.episode)
    try:
        out, index = build_delivery_zip(manifest, args.project, args.out)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print("delivery rebuild failed: %s" % exc, file=sys.stderr)
        return 1
    print("delivery ZIP rebuilt: %s (%d files)" % (out, len(index["files"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
