#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Validate generated media referenced by a production manifest.

The producer only creates a plan. This gate checks the files that actually
landed on disk and keeps generation state separate from human acceptance.
"""

import argparse
import datetime
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import media_provenance as media_provenance

STATUSES = ("planned", "needs_input", "ready", "submitted", "running", "succeeded",
            "needs_review", "accepted", "rejected")


def _image_size(path):
    with open(path, "rb") as handle:
        head = handle.read(32)
        if head.startswith(b"\x89PNG\r\n\x1a\n") and len(head) >= 24:
            return struct.unpack(">II", head[16:24])
        if head.startswith(b"\xff\xd8"):
            handle.seek(2)
            while True:
                marker = handle.read(1)
                if not marker:
                    break
                if marker != b"\xff":
                    continue
                while marker == b"\xff":
                    marker = handle.read(1)
                if marker in (b"\xd8", b"\xd9"):
                    continue
                length_raw = handle.read(2)
                if len(length_raw) != 2:
                    break
                length = struct.unpack(">H", length_raw)[0]
                if marker[0] in set(range(0xC0, 0xC4)) | set(range(0xC5, 0xC8)) | set(range(0xC9, 0xCC)) | set(range(0xCD, 0xD0)):
                    payload = handle.read(length - 2)
                    if len(payload) >= 5:
                        return struct.unpack(">HH", payload[1:5])
                    break
                handle.seek(length - 2, 1)
    return None


def _video_probe(path):
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None, "ffprobe unavailable"
    try:
        proc = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=codec_name,width,height,duration:format=duration",
             "-of", "json", path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        if proc.returncode != 0:
            return None, proc.stderr.strip() or "ffprobe failed"
        data = json.loads(proc.stdout or "{}")
        stream = (data.get("streams") or [{}])[0]
        duration = stream.get("duration") or (data.get("format") or {}).get("duration")
        return {
            "width": int(stream.get("width") or 0),
            "height": int(stream.get("height") or 0),
            "duration": float(duration or 0),
        }, ""
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)


def _audio_probe(path):
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None, "ffprobe unavailable"
    try:
        proc = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=codec_name,duration:format=duration",
             "-of", "json", path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        if proc.returncode != 0:
            return None, proc.stderr.strip() or "ffprobe failed"
        data = json.loads(proc.stdout or "{}")
        streams = data.get("streams") or []
        if not streams:
            return None, "audio_stream_missing"
        stream = streams[0]
        duration = stream.get("duration") or (data.get("format") or {}).get("duration")
        return {"codec": stream.get("codec_name", ""), "duration": float(duration or 0)}, ""
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)


def _decode_probe(path, kind):
    """Decode the full stream; metadata alone cannot detect corrupt frames."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        if kind == "image":
            try:
                from PIL import Image
                with Image.open(path) as image:
                    image.verify()
                return True, "pillow image verification"
            except ImportError:
                pass
            except Exception as exc:
                return False, "image decode failed: %s" % str(exc)[:300]
        return False, "ffmpeg unavailable"
    cmd = [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-i", path]
    if kind == "image":
        cmd += ["-map", "0:v:0"]
    elif kind == "audio":
        cmd += ["-map", "0:a:0"]
    cmd += ["-f", "null", "-"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=180)
        if proc.returncode:
            return False, (proc.stderr.strip() or "ffmpeg decode failed")[-1000:]
        return True, ""
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)


def _path_for(project_dir, task):
    rel = str(task.get("target_file") or task.get("source_media_uri") or "").strip()
    normalized = rel.replace("\\", "/").lstrip("/")
    if not normalized or any(part == ".." for part in normalized.split("/")):
        return normalized, ""
    root = os.path.realpath(project_dir)
    path = os.path.realpath(os.path.join(root, normalized.replace("/", os.sep)))
    try:
        if os.path.commonpath([root, path]) != root:
            return normalized, ""
    except ValueError:
        return normalized, ""
    return normalized, path


def validate_task(project_dir, task, kind):
    rel, path = _path_for(project_dir, task)
    current = str(task.get("status") or "planned")
    if current not in STATUSES:
        return {"status": "rejected", "reason": "invalid_status", "path": rel}
    if current == "needs_input":
        return {"status": "needs_input", "reason": "prompt_input_required", "path": rel}
    if not path or not os.path.isfile(path) or os.path.getsize(path) == 0:
        return {"status": current if current in ("planned", "needs_input", "submitted", "running") else "needs_review",
                "reason": "missing_media", "path": rel}
    artifact_hash = media_provenance.sha256_file(path)
    review = task.get("review") or {}
    stale_acceptance = current == "accepted" and review.get("artifact_sha256") != artifact_hash
    stale_rejection = current == "rejected" and review.get("artifact_sha256") != artifact_hash
    if stale_acceptance:
        current = "needs_review"
    if stale_rejection:
        current = "needs_review"
    prior_qc = task.get("qc") or {}
    if (current == "accepted" and review.get("artifact_sha256") == artifact_hash
            and prior_qc.get("artifact_sha256") == artifact_hash
            and prior_qc.get("decode_status") == "passed"):
        return {"status": "accepted", "reason": "previously_accepted_and_verified",
                "path": rel, "artifact_sha256": artifact_hash, **prior_qc}

    if kind == "image":
        size = _image_size(path)
        if not size:
            return {"status": "rejected", "reason": "unreadable_image", "path": rel}
        width, height = size
        if width < 512 or height < 512:
            return {"status": "rejected", "reason": "resolution_below_512", "path": rel,
                    "width": width, "height": height}
        expected_ratio = task.get("aspect_ratio") or "16:9"
        ratio = width / height
        ratio_target = 9 / 16 if expected_ratio == "9:16" else 16 / 9
        if abs(ratio / ratio_target - 1.0) > 0.03:
            return {"status": "rejected", "reason": "aspect_ratio_mismatch", "path": rel,
                    "expected_aspect_ratio": expected_ratio, "width": width, "height": height}
        decoded, decode_error = _decode_probe(path, "image")
        if not decoded:
            return {"status": "needs_review",
                    "reason": "image_decode_unverified" if decode_error == "ffmpeg unavailable" else "image_decode_failed",
                    "decode_detail": decode_error, "path": rel, "width": width,
                    "height": height, "artifact_sha256": artifact_hash,
                    "stale_acceptance": stale_acceptance}
        if current == "rejected" and review.get("artifact_sha256") == artifact_hash:
            return {"status": "rejected", "reason": "human_rejected", "path": rel,
                    "width": width, "height": height, "artifact_sha256": artifact_hash,
                    "failure_label": review.get("failure_label")}
        if current == "accepted":
            return {"status": "accepted", "reason": "previously_accepted", "path": rel,
                    "width": width, "height": height, "artifact_sha256": artifact_hash}
        return {"status": "needs_review", "reason": "visual_review_required", "path": rel,
                "width": width, "height": height, "artifact_sha256": artifact_hash,
                "decode_status": "passed", "stale_acceptance": stale_acceptance}

    if kind == "audio":
        probe, error = _audio_probe(path)
        if not probe:
            state = "rejected" if error == "audio_stream_missing" else "needs_review"
            return {"status": state, "reason": error, "path": rel}
        if probe["duration"] <= 0:
            return {"status": "rejected", "reason": "invalid_audio_duration", "path": rel, **probe}
        decoded, decode_error = _decode_probe(path, "audio")
        if not decoded:
            return {"status": "needs_review",
                    "reason": "audio_decode_unverified" if decode_error == "ffmpeg unavailable" else "audio_decode_failed",
                    "decode_detail": decode_error, "path": rel, **probe,
                    "artifact_sha256": artifact_hash, "stale_acceptance": stale_acceptance}
        if current == "rejected" and review.get("artifact_sha256") == artifact_hash:
            return {"status": "rejected", "reason": "human_rejected", "path": rel,
                    **probe, "artifact_sha256": artifact_hash,
                    "failure_label": review.get("failure_label")}
        if current == "accepted":
            return {"status": "accepted", "reason": "previously_accepted", "path": rel, **probe,
                    "artifact_sha256": artifact_hash}
        return {"status": "needs_review", "reason": "voice_identity_and_sync_review_required", "path": rel,
                **probe, "artifact_sha256": artifact_hash, "decode_status": "passed",
                "stale_acceptance": stale_acceptance}

    probe, error = _video_probe(path)
    if not probe:
        return {"status": "needs_review", "reason": error, "path": rel}
    expected = float(task.get("duration") or 0)
    if probe["width"] < 512 or probe["height"] < 512 or probe["duration"] <= 0:
        return {"status": "rejected", "reason": "invalid_video_metadata", "path": rel, **probe}
    expected_ratio = task.get("aspect_ratio") or "16:9"
    ratio = probe["width"] / probe["height"]
    ratio_target = 9 / 16 if expected_ratio == "9:16" else 16 / 9
    if abs(ratio / ratio_target - 1.0) > 0.03:
        return {"status": "rejected", "reason": "aspect_ratio_mismatch", "path": rel,
                "expected_aspect_ratio": expected_ratio, **probe}
    if expected and abs(probe["duration"] - expected) > 0.75:
        return {"status": "rejected", "reason": "duration_mismatch", "path": rel,
                "expected_duration": expected, **probe}
    decoded, decode_error = _decode_probe(path, "video")
    if not decoded:
        return {"status": "needs_review",
                "reason": "video_decode_unverified" if decode_error == "ffmpeg unavailable" else "video_decode_failed",
                "decode_detail": decode_error, "path": rel, **probe,
                "artifact_sha256": artifact_hash, "stale_acceptance": stale_acceptance}
    if current == "rejected" and review.get("artifact_sha256") == artifact_hash:
        return {"status": "rejected", "reason": "human_rejected", "path": rel,
                **probe, "artifact_sha256": artifact_hash,
                "failure_label": review.get("failure_label")}
    if current == "accepted":
        return {"status": "accepted", "reason": "previously_accepted", "path": rel, **probe,
                "artifact_sha256": artifact_hash}
    return {"status": "needs_review", "reason": "motion_and_audio_review_required", "path": rel,
            **probe, "artifact_sha256": artifact_hash, "decode_status": "passed",
            "stale_acceptance": stale_acceptance}


def validate_manifest(manifest, project_dir):
    checks = []
    for task in manifest.get("tasks", {}).get("images", []):
        checks.append({"task_id": task.get("task_id"), "kind": "image",
                       **validate_task(project_dir, task, "image")})
    for task in manifest.get("tasks", {}).get("videos", []):
        checks.append({"task_id": task.get("task_id"), "kind": "video",
                       **validate_task(project_dir, task, "video")})
    for task in manifest.get("tasks", {}).get("voices", []):
        checks.append({"task_id": task.get("task_id"), "kind": "audio",
                       **validate_task(project_dir, task, "audio")})
    statuses = {item["status"] for item in checks}
    if "rejected" in statuses:
        overall = "rejected"
    elif "needs_input" in statuses:
        overall = "needs_input"
    elif "needs_review" in statuses:
        overall = "needs_review"
    elif checks and all(item["status"] == "accepted" for item in checks):
        overall = "accepted"
    else:
        overall = "planned"
    return {"schema_version": "1.0", "status": overall, "checks": checks}


def write_validation(manifest, report, manifest_path, project_dir="."):
    by_id = {item.get("task_id"): item for item in report["checks"]}
    for kind in ("images", "videos", "voices"):
        for task in manifest.get("tasks", {}).get(kind, []):
            result = by_id.get(task.get("task_id"))
            if result:
                task["status"] = result["status"]
                task["qc"] = {k: v for k, v in result.items() if k not in ("task_id", "kind", "status")}
                artifact_hash = result.get("artifact_sha256")
                if artifact_hash:
                    rel = task.get("target_file") or task.get("source_media_uri") or ""
                    abs_path = os.path.join(project_dir, rel)
                    provenance = task.setdefault("provenance", {})
                    provenance["artifact"] = {"path": rel, "sha256": artifact_hash,
                                              "size_bytes": os.path.getsize(abs_path) if os.path.isfile(abs_path) else 0,
                                              "verified_at": datetime.datetime.now().astimezone().isoformat()}
                    provenance.setdefault("request_id", "manual_" + artifact_hash.split(":", 1)[-1][:16])
                    provenance.setdefault("provider", "manual")
                    provenance.setdefault("provider_request_id", None)
    manifest["media_qc"] = {"status": report["status"], "checked_at": datetime.datetime.now().astimezone().isoformat()}
    sidecar = os.path.join(os.path.dirname(manifest_path), "media_qc.json")
    report["manifest"] = os.path.relpath(manifest_path, project_dir).replace("\\", "/")
    report["sidecar"] = os.path.relpath(sidecar, project_dir).replace("\\", "/")
    with open(manifest_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    with open(sidecar, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return sidecar


def review_task(manifest, task_id, accepted, note, project_dir=".", failure_label=""):
    tasks = manifest.get("tasks", {})
    task = next((t for group in ("images", "videos", "voices") for t in tasks.get(group, [])
                 if t.get("task_id") == task_id), None)
    if not task:
        raise ValueError("unknown task_id: " + task_id)
    mismatches = media_provenance.manifest_source_mismatches(project_dir, manifest)
    if mismatches:
        raise ValueError("manifest sources changed; rebuild the production work order: " + ", ".join(mismatches))
    if task.get("status") != "needs_review":
        raise ValueError("task must pass structural QC and be needs_review before human review")
    rel, path = _path_for(project_dir, task)
    artifact_hash = media_provenance.sha256_file(path)
    if not artifact_hash:
        raise ValueError("artifact must exist before human review")
    provenance_artifact = (task.get("provenance") or {}).get("artifact") or {}
    if provenance_artifact.get("path") not in (rel, rel.lstrip("/")) or provenance_artifact.get("sha256") != artifact_hash:
        raise ValueError("artifact provenance hash is missing or stale; rerun structural QC")
    if (task.get("qc") or {}).get("artifact_sha256") != artifact_hash:
        raise ValueError("structural QC does not match the current artifact; rerun QC")
    if (task.get("qc") or {}).get("decode_status") != "passed":
        raise ValueError("full media decode QC must pass before human review")
    if not media_provenance.references_are_current(
            project_dir, (task.get("provenance") or {}).get("references")):
        raise ValueError("reference image snapshot changed; regenerate this media before review")
    if not accepted and not str(note or "").strip():
        raise ValueError("rejected task review requires a non-empty note")
    task["status"] = "accepted" if accepted else "rejected"
    task["review"] = {
        "decision": task["status"],
        "note": note,
        "reviewed_at": datetime.datetime.now().astimezone().isoformat(),
        "artifact_sha256": artifact_hash,
        "failure_label": (failure_label or "other") if not accepted else None,
        "checklist": ["identity_and_appearance", "action_and_continuity",
                      "framing_and_camera", "text_watermark_artifacts", "lip_sync_and_audio"],
    }
    attempts = (task.get("provenance") or {}).get("attempts") or []
    request_id = (task.get("provenance") or {}).get("request_id")
    attempt = next((row for row in reversed(attempts) if row.get("request_id") == request_id), None)
    if attempt:
        attempt.update({"status": task["status"], "reviewed_at": task["review"]["reviewed_at"],
                        "failure_label": task["review"]["failure_label"]})
    return task


def review_render(manifest, accepted, note, project_dir=".", failure_label="other"):
    if not accepted and not str(note or "").strip():
        raise ValueError("rejected render review requires a non-empty note")
    mismatches = media_provenance.manifest_source_mismatches(project_dir, manifest)
    if mismatches:
        raise ValueError("manifest sources changed; rerender before final review: " + ", ".join(mismatches))
    render = manifest.get("render") or {}
    if render.get("status") != "needs_review":
        raise ValueError("render must pass machine QC and be needs_review before human review")
    qc = render.get("qc") or {}
    artifact = render.get("artifact") or {}
    rel = str(artifact.get("path") or "")
    if qc.get("status") != "accepted" or not rel:
        raise ValueError("render machine QC or artifact provenance is missing")
    probe = qc.get("ffprobe") or {}
    streams = probe.get("streams") or []
    expected_duration = float((render.get("parameter_snapshot") or {}).get("expected_duration") or 0)
    actual_duration = float((probe.get("format") or {}).get("duration") or 0)
    video_streams = [stream for stream in streams if int(stream.get("width") or 0) > 0
                     and int(stream.get("height") or 0) > 0 and stream.get("codec_name")]
    if (not video_streams or actual_duration <= 0 or expected_duration <= 0
            or abs(actual_duration - expected_duration) > 1.0
            or qc.get("decode_status") != "passed"):
        raise ValueError("render ffprobe/full-decode QC is incomplete")
    _normalized, path = _path_for(project_dir, {"target_file": rel})
    digest = media_provenance.sha256_file(path)
    if not digest or digest != artifact.get("sha256"):
        raise ValueError("render artifact hash is missing or stale")
    if not render.get("request_id"):
        raise ValueError("render request_id is missing")
    render["review"] = {
        "decision": "accepted" if accepted else "rejected",
        "note": str(note).strip(),
        "reviewed_at": datetime.datetime.now().astimezone().isoformat(),
        "artifact_sha256": digest,
        "failure_label": (failure_label or "other") if not accepted else None,
    }
    render["status"] = render["review"]["decision"]
    manifest["render"] = render
    return render


def _self_test():
    with tempfile.TemporaryDirectory() as root:
        media = os.path.join(root, "media")
        os.makedirs(media)
        # 1x1 PNG is intentionally rejected by the resolution gate.
        tiny_png = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000a49444154789c6360000000020001e221bc330000000049454e44ae426082")
        path = os.path.join(media, "frame.png")
        with open(path, "wb") as handle:
            handle.write(tiny_png)
        manifest = {"tasks": {"images": [{"task_id": "IMG_1", "target_file": "media/frame.png", "status": "succeeded"}], "videos": []}}
        report = validate_manifest(manifest, root)
        assert report["status"] == "rejected"
        assert report["checks"][0]["reason"] == "resolution_below_512"
        needs_input = {"task_id": "IMG_2", "target_file": "media/frame.png", "status": "needs_input"}
        assert validate_task(root, needs_input, "image")["status"] == "needs_input"
        # Use a valid 16:9 PNG so image decode QC is exercised as well as metadata.
        approved_media = os.path.join(media, "frame-wide.png")
        import zlib
        def _png_chunk(kind, payload):
            return (struct.pack(">I", len(payload)) + kind + payload
                    + struct.pack(">I", zlib.crc32(kind + payload) & 0xffffffff))
        width, height = 1600, 900
        pixels = b"\x80\x80\x80\xff" * width
        raw = b"".join(b"\x00" + pixels for _ in range(height))
        valid_png = (b"\x89PNG\r\n\x1a\n"
                     + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
                     + _png_chunk(b"IDAT", zlib.compress(raw))
                     + _png_chunk(b"IEND", b""))
        with open(approved_media, "wb") as handle:
            handle.write(valid_png)
        pending = {"tasks": {"images": [{"task_id": "IMG_3", "target_file": "media/frame-wide.png", "status": "succeeded"}], "videos": [], "voices": []}}
        pending_report = validate_manifest(pending, root)
        assert pending_report["status"] == "needs_review"
        assert write_validation(pending, pending_report, os.path.join(media, "manifest.json"), root)
        if pending["tasks"]["images"][0].get("qc", {}).get("decode_status") == "passed":
            reviewed = review_task(pending, "IMG_3", True, "identity and framing checked", root)
            assert reviewed["status"] == "accepted"
            assert reviewed["review"]["decision"] == "accepted"
        else:
            try:
                review_task(pending, "IMG_3", True, "identity and framing checked", root)
            except ValueError as exc:
                assert "decode QC must pass" in str(exc)
            else:
                raise AssertionError("human acceptance must not bypass missing machine decode QC")
    print("validate_media.py self-test passed")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Validate media referenced by production_manifest.json")
    parser.add_argument("--project", default=".")
    parser.add_argument("--episode", type=int, default=1)
    parser.add_argument("--manifest")
    parser.add_argument("--write", action="store_true", help="write status/qc fields and media_qc.json")
    parser.add_argument("--accept-task", help="manually accept a needs_review task after visual/audio review")
    parser.add_argument("--reject-task", help="manually reject a needs_review task after review")
    parser.add_argument("--accept-render", action="store_true", help="accept the rendered episode after final review")
    parser.add_argument("--reject-render", action="store_true", help="reject the rendered episode after final review")
    parser.add_argument("--review-note", default="", help="reason or reviewer note for a manual decision")
    parser.add_argument("--failure-label", default="other",
                        choices=("identity", "continuity", "composition", "render_artifact",
                                 "text_watermark", "motion", "lip_sync", "audio_quality",
                                 "source_mismatch", "other"))
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return _self_test()
    path = args.manifest or os.path.join(args.project, "media", f"ep-{args.episode:03d}", "production_manifest.json")
    if not os.path.isfile(path):
        print(f"manifest not found: {path}", file=sys.stderr)
        return 2
    with open(path, encoding="utf-8") as handle:
        manifest = json.load(handle)
    if args.accept_render or args.reject_render:
        if (args.accept_task or args.reject_task or args.accept_render and args.reject_render
                or not args.review_note.strip()):
            parser.error("render review requires exactly one decision and a non-empty --review-note")
        try:
            reviewed_render = review_render(manifest, args.accept_render, args.review_note.strip(),
                                           args.project, args.failure_label)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        media_provenance._atomic_json(path, manifest)
        report_path = os.path.join(os.path.dirname(path), "render_qc.json")
        if os.path.isfile(report_path):
            media_provenance._atomic_json(report_path, reviewed_render)
        print(json.dumps({"task_id": "render", "status": reviewed_render["status"],
                          "review": reviewed_render["review"]}, ensure_ascii=False, indent=2))
        return 0
    if args.accept_task or args.reject_task:
        if not args.write or not args.review_note.strip() or (args.accept_task and args.reject_task):
            parser.error("manual review requires exactly one decision, --write, and a non-empty --review-note")
        try:
            task = review_task(manifest, args.accept_task or args.reject_task,
                               bool(args.accept_task), args.review_note.strip(),
                               args.project, args.failure_label)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        report_path = os.path.join(os.path.dirname(path), "media_qc.json")
        try:
            with open(report_path, encoding="utf-8") as report_handle:
                report = json.load(report_handle)
        except (OSError, ValueError):
            report = {"schema_version": "1.0", "checks": []}
        check = next((x for x in report.get("checks", []) if x.get("task_id") == task["task_id"]), None)
        if check is None:
            check = {"task_id": task["task_id"]}
            report.setdefault("checks", []).append(check)
        check.update({"status": task["status"], "review": task["review"]})
        states = [t.get("status") for group in ("images", "videos", "voices")
                  for t in manifest.get("tasks", {}).get(group, [])]
        if "rejected" in states:
            overall = "rejected"
        elif "needs_input" in states:
            overall = "needs_input"
        elif "needs_review" in states:
            overall = "needs_review"
        elif states and all(state == "accepted" for state in states):
            overall = "accepted"
        else:
            overall = "planned"
        reviewed_at = task["review"]["reviewed_at"]
        report.update({"status": overall, "reviewed_at": reviewed_at})
        manifest["media_qc"] = {"status": overall, "checked_at": (manifest.get("media_qc") or {}).get("checked_at"),
                                 "reviewed_at": reviewed_at}
        for output_path, data in ((path, manifest), (report_path, report)):
            with open(output_path, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
        print(json.dumps({"task_id": task["task_id"], "status": task["status"], "review": task["review"]}, ensure_ascii=False, indent=2))
        return 0
    report = validate_manifest(manifest, args.project)
    if args.write:
        write_validation(manifest, report, path, args.project)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] in ("accepted", "needs_review", "planned") else 1


if __name__ == "__main__":
    sys.exit(main())
