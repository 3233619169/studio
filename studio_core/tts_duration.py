#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配音时长只读诊断；外部音轨提交必须通过实测、来源和时窗校验，估算不能放行。"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import wave


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# TTS 实测朗读语速（实测 alex = 4.50）。刻意不引 chapter_budget.SPEECH_RATE
# （5.6 是剧本字数折算率），两个口径语义不同，混用会失真 TTS 时长估算。
TTS_SPEECH_RATE = 4.50

# 只统计“念得出来的字符”：汉字、字母、数字。标点/空白不计入语速。
_SPOKEN = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9]")


def speech_chars(text: str) -> int:
    return len(_SPOKEN.sub("", str(text or "")))


def estimate_duration(text: str) -> float:
    """无音频时的唯一回落口径：字数 ÷ TTS_SPEECH_RATE（4.5 字/秒）。"""
    return round(speech_chars(text) / TTS_SPEECH_RATE, 2)


# ── MP3 帧头解析（MPEG1/2/2.5 Layer III） ─────────────────────────────
_BITRATE_V1_L3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
_BITRATE_V2_L3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
_SAMPLE_RATE = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


def mp3_duration(data: bytes):
    """→ (秒, 帧数)。逐帧累加 samples/sample_rate；跳 ID3v2、遇 TAG 停。"""
    pos = 0
    if data[:3] == b"ID3":
        if len(data) < 10:
            return 0.0, 0
        flags = data[5]
        size = 0
        for b in data[6:10]:
            size = (size << 7) | (b & 0x7F)
        pos = 10 + size + (10 if flags & 0x10 else 0)
    frames, secs = 0, 0.0
    total = len(data)
    while pos + 4 <= total:
        b1, b2, b3 = data[pos], data[pos + 1], data[pos + 2]
        if b1 != 0xFF or (b2 & 0xE0) != 0xE0:
            pos += 1                      # 同步丢失：逐字节找下一个帧头
            continue
        ver, layer = (b2 >> 3) & 0x03, (b2 >> 1) & 0x03
        bri, sri, pad = (b3 >> 4) & 0x0F, (b3 >> 2) & 0x03, (b3 >> 1) & 0x01
        if ver == 1 or layer != 1 or bri in (0, 15) or sri == 3:
            pos += 1
            continue
        bitrate = (_BITRATE_V1_L3 if ver == 3 else _BITRATE_V2_L3)[bri] * 1000
        rate = _SAMPLE_RATE[ver][sri]
        spf = 1152 if ver == 3 else 576
        flen = (144 if ver == 3 else 72) * bitrate // rate + pad
        if flen < 4:
            pos += 1
            continue
        if pos + flen > total:
            return 0.0, 0              # Truncated frames cannot certify a duration.
        frames += 1
        secs += spf / float(rate)
        pos += flen
        if data[pos:pos + 3] == b"TAG":        # ID3v1
            break
    return secs, frames


def audio_duration(path: str):
    """→ (秒, 来源)。来源 = 'mp3-header' / 'wav-header' / ''（读不出）。"""
    if not path or not os.path.isfile(path):
        return 0.0, ""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".wav":
        try:
            with wave.open(path, "rb") as handle:
                rate, frames = handle.getframerate(), handle.getnframes()
                frame_bytes = handle.getnchannels() * handle.getsampwidth()
                remaining = frames
                while remaining:
                    count = min(remaining, 65536)
                    if len(handle.readframes(count)) != count * frame_bytes:
                        return 0.0, ""       # A truncated WAV header is not a measurement.
                    remaining -= count
                return (frames / float(rate), "wav-header") if rate else (0.0, "")
        except (wave.Error, EOFError, OSError):
            return 0.0, ""
    if ext == ".mp3":
        try:
            with open(path, "rb") as handle:
                secs, frames = mp3_duration(handle.read())
            return (secs, "mp3-header") if frames else (0.0, "")
        except OSError:
            return 0.0, ""
    return 0.0, ""


def _measured_audio_duration(path):
    """Read the current file; never fall back to text or cached task duration."""
    seconds, source = audio_duration(path)
    if source or os.path.splitext(path)[1].lower() in (".wav", ".mp3"):
        return seconds, source
    probe = shutil.which("ffprobe")
    if not probe:
        return 0.0, ""
    try:
        result = subprocess.run(
            [probe, "-v", "error", "-select_streams", "a:0", "-show_entries",
             "stream=duration:format=duration", "-of", "json", os.path.abspath(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        data = json.loads(result.stdout or "{}")
        streams = data.get("streams") or []
        if result.returncode == 0 and streams:
            value = streams[0].get("duration")
            if value in (None, "N/A"):
                value = (data.get("format") or {}).get("duration")
            return float(value), "ffprobe"
    except (OSError, ValueError, TypeError, AttributeError, subprocess.TimeoutExpired):
        pass
    return 0.0, ""


class ExternalAudioError(ValueError):
    """External-only gate failure, with machine-readable issues for callers."""

    def __init__(self, issues):
        self.issues = issues
        super().__init__("; ".join("%s: %s" % (i["code"], i["message"]) for i in issues))


def _external_audio_plan(project, chapter, shot_ids=None):
    """Return (issues, current script shots). Attempts are history, not tracks."""
    from studio_core import export_shotlist as es
    from studio_core import media_provenance as mp

    issues, rows = [], []

    def fail(code, shot_id, message, **numbers):
        issues.append(dict(level="FAIL", code=code, shot_id=shot_id,
                           message=message, **numbers))

    try:
        chapter = int(chapter)
        selected = None if shot_ids is None else {int(n) for n in shot_ids}
        if not project:
            raise ValueError("project is required")
        with open(os.path.join(project, "scripts", "ch-%03d.md" % chapter), encoding="utf-8") as handle:
            chapters = es.parse(handle.read())
        target = next((e for e in chapters if e["num"] == chapter), None)
        if not target:
            raise ValueError("chapter not found in canonical script")
        seen = set()
        for scene in target["scenes"]:
            for shot in scene["shots"]:
                no = int(shot["no"])
                if no in seen:
                    fail("tts.shot_ambiguous", no, "Duplicate shot number in current script.")
                seen.add(no)
                if selected is not None and no not in selected:
                    continue
                duration = es.shot_duration(shot)
                if es.dur_text(shot["segs"]) == "—" or not math.isfinite(duration) or duration <= 0:
                    fail("tts.shot_duration_unknown", no, "External audio requires an explicit finite shot duration.")
                text = "\n".join(filter(None, (es.subtitle_text(line) for line in shot["lines"])))
                rows.append({"shot_id": no, "shot_dur": duration, "dialogue": text, "audio_file": ""})
        if selected is not None:
            for no in sorted(selected - seen):
                fail("tts.shot_missing", no, "Selected shot is missing from the current script.")
        if not seen:
            fail("tts.script_missing", None, "Current script has no shots.")
    except (OSError, ValueError, TypeError) as exc:
        fail("tts.script_missing", None, "Cannot read current shot timeline: %s" % exc)
        return issues, rows

    # Silence needs no TTS acquisition. Production QC remains a separate render gate.
    if not any(row["dialogue"] for row in rows):
        return issues, rows
    try:
        _path, manifest = mp.load_chapter_manifest(project, chapter)
        if not manifest:
            raise ValueError("production manifest is missing")
        voices = manifest["tasks"].get("voices") or []
        if not isinstance(voices, list) or any(not isinstance(t, dict) for t in voices):
            raise ValueError("invalid voice task list")
        if manifest.get("chapter") not in (None, chapter):
            raise ValueError("manifest chapter mismatch")
        if mp.manifest_source_mismatches(project, manifest):
            fail("tts.source_stale", None, "Manifest source hashes no longer match current sources.")
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        fail("tts.manifest_missing", None, "Cannot validate external voice manifest: %s" % exc)
        return issues, rows

    def task_shot(task):
        value = task.get("shot_id")
        match = re.fullmatch(r"ch-(\d+)_shot-(\d+)", str(value or ""))
        try:
            no = int(match[2]) if match and int(match[1]) == chapter else int(value)
            if task.get("shot_no") is not None and int(task["shot_no"]) != no:
                return None
            return no
        except (TypeError, ValueError):
            try:
                return int(task["shot_no"]) if value is None else None
            except (KeyError, TypeError, ValueError):
                return None

    for row in rows:
        if not row["dialogue"]:
            continue
        no = row["shot_id"]
        candidates = [t for t in voices if task_shot(t) == no]
        if len(candidates) != 1:
            fail("tts.task_ambiguous" if candidates else "tts.task_missing", no,
                 "Require exactly one current per-shot voice task; replacement attempts are not additive tracks.")
            continue
        task = candidates[0]
        prov = task.get("provenance") or {}
        artifact = (prov.get("artifact") or {}) if isinstance(prov, dict) else {}
        if not isinstance(prov, dict) or not isinstance(artifact, dict):
            fail("tts.provenance_missing", no, "Voice provenance is missing or invalid.")
            continue
        if task.get("status") != "accepted":
            fail("tts.task_unaccepted", no, "Current voice task must pass QC and human review.")
        attempts = prov.get("attempts") or []
        if not isinstance(attempts, list) or any(not isinstance(a, dict) for a in attempts):
            fail("tts.task_ambiguous", no, "Invalid replacement attempt history.")
        else:
            takes = [a for a in attempts if a.get("request_id")
                     and a.get("status") != "stale_prompt" and not a.get("stale")]
            if takes and takes[-1]["request_id"] != prov.get("request_id"):
                fail("tts.task_ambiguous", no, "Current voice request does not identify the latest replacement take.")
        try:
            refs_ok = mp.references_are_current(project, prov.get("references"))
        except (TypeError, AttributeError, OSError):
            refs_ok = False
        if not refs_ok:
            fail("tts.provenance_missing", no, "Voice reference provenance is missing or stale.")
        expected_prompt = mp.sha256_text(row["dialogue"])
        if task.get("prompt") != row["dialogue"] or task.get("prompt_hash") != expected_prompt:
            fail("tts.prompt_mismatch", no, "Voice prompt/hash must cover the entire current shot dialogue (newline joined, without speaker prefixes).")
        params = prov.get("parameter_snapshot") or {}
        if (not prov.get("request_id") or not isinstance(params, dict)
                or (params.get("text_sha256") and params["text_sha256"] != expected_prompt)):
            fail("tts.provenance_missing", no, "Voice request provenance is missing or stale.")
        rel = str(task.get("target_file") or "").replace("\\", "/")
        # Only literal, project-local filenames enter ffmpeg argv. No URI/query aliases.
        path = "" if (not rel or rel.startswith("/") or ":" in rel
                      or any(c in rel for c in "\r\n\x00?")) else mp._safe_project_path(project, rel)
        digest = mp.sha256_file(path) if path else None
        if not digest:
            fail("tts.audio_missing", no, "Current voice artifact is missing or outside the project.")
            continue
        aliases = [t for t in voices if t is not task and t.get("target_file")
                   and mp._safe_project_path(project, t["target_file"]) == path]
        if aliases:
            fail("tts.task_ambiguous", no, "Multiple voice tasks point to the same replacement artifact.")
        if artifact.get("path") != rel or artifact.get("sha256") != digest:
            fail("tts.artifact_mismatch", no, "Voice artifact path/hash does not match the current file.")
        review, qc = task.get("review") or {}, task.get("qc") or {}
        if (not isinstance(review, dict) or review.get("decision") != "accepted"
                or review.get("artifact_sha256") != digest or not isinstance(qc, dict)
                or qc.get("artifact_sha256") != digest or qc.get("decode_status") != "passed"):
            fail("tts.review_stale", no, "Voice QC/review must be bound to the current artifact.")
        # Check hash on both sides of the probe so a replaced file cannot inherit a measurement.
        seconds, source = _measured_audio_duration(path)
        try:
            seconds = float(seconds)
        except (TypeError, ValueError, OverflowError):
            seconds = float("nan")
        if mp.sha256_file(path) != digest:
            fail("tts.artifact_mismatch", no, "Voice file changed during duration measurement.")
        if source not in ("wav-header", "mp3-header", "ffprobe") or not math.isfinite(seconds) or seconds <= 0:
            fail("tts.duration_unknown", no, "Current file has no finite measured audio duration; estimates cannot approve external rendering.")
            continue
        if seconds > row["shot_dur"] + 1e-9:
            fail("tts.overflow", no,
                 "Speech exceeds its shot: redistribute dialogue spans, extend the shot, or re-record; never clip or time-stretch.",
                 duration_sec=seconds, shot_dur=row["shot_dur"], over_sec=seconds - row["shot_dur"])
        row.update(audio_file=rel, duration_sec=seconds, duration_source=source,
                   artifact_sha256=digest, prompt_hash=expected_prompt, request_id=prov.get("request_id"))
    return issues, rows


def external_audio_issues(project, chapter, shot_ids=None) -> list:
    """Read-only FAIL issues for explicit external rendering, never an acquisition gate."""
    return _external_audio_plan(project, chapter, shot_ids)[0]


def shot_durations(project_dir: str, chapter: int):
    """从剧本真源（`scripts/ch-NNN.md` 的镜头条 `｜ 5s`）取每镜分配时长。"""
    from studio_core import export_shotlist
    path = os.path.join(project_dir, "scripts", "ch-%03d.md" % int(chapter))
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as handle:
        chapters = export_shotlist.parse(handle.read())
    target = next((e for e in chapters if int(e.get("num") or -1) == int(chapter)), None)
    if target is None and chapters:
        target = chapters[0]
    result = {}
    for scene in (target or {}).get("scenes") or []:
        for shot in scene.get("shots") or []:
            result[int(shot["no"])] = export_shotlist.shot_duration(shot)
    return result


def duration_warnings(project_dir: str, chapter: int):
    """台词实测时长 > 所在镜头 dur 的行；只有 WARN，不参与 FAIL。"""
    from studio_core import media_provenance
    _path, manifest = media_provenance.load_chapter_manifest(project_dir, int(chapter))
    if not manifest:
        return []
    durs = shot_durations(project_dir, chapter)
    warnings = []
    for task in (manifest.get("tasks") or {}).get("voices") or []:
        if not isinstance(task, dict) or task.get("duration_sec") is None:
            continue
        try:
            shot = int(task.get("shot_id"))
        except (TypeError, ValueError):
            continue
        dur = durs.get(shot)
        if dur is None:
            continue
        secs = float(task["duration_sec"])
        if secs > dur:
            warnings.append({
                "level": "WARN",
                "code": "tts.overflow",
                "shot_id": shot,
                "duration_sec": round(secs, 2),
                "shot_dur": round(float(dur), 2),
                "over_sec": round(secs - float(dur), 2),
                "text": task.get("prompt") or "",
            })
    return warnings


def _self_test() -> int:
    import tempfile
    from studio_core import media_provenance

    # 1) WAV：1 秒 0.5 秒两段，直接验证帧数/采样率口径
    with tempfile.TemporaryDirectory(prefix="tts-duration-") as root:
        wav_path = os.path.join(root, "a.wav")
        with wave.open(wav_path, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(8000)
            handle.writeframes(b"\x00\x00" * 4000)
        assert abs(audio_duration(wav_path)[0] - 0.5) < 0.001
        assert audio_duration(wav_path)[1] == "wav-header"

        # 2) MP3：10 个 CBR 帧（MPEG1 L3 128kbps 44.1kHz）= 10*1152/44100
        header = b"\xff\xfb\x90\xc0"
        frame = header + b"\x00" * (144 * 128000 // 44100 - len(header))
        mp3_path = os.path.join(root, "a.mp3")
        with open(mp3_path, "wb") as handle:
            handle.write(frame * 10)
        secs, frames = mp3_duration(open(mp3_path, "rb").read())
        assert frames == 10, frames
        assert abs(secs - 10 * 1152 / 44100.0) < 0.001

        # 3) 回落口径唯一：18 个可念字符 = 4.0 秒
        assert estimate_duration("一二三四五六七八九十一二三四五六七八") == 4.0
        assert estimate_duration("1，2。3！") == round(3 / 4.5, 2)

        # 4) WARN 对账：4.0s 台词压 3s 镜 → WARN；2.0s → 无
        os.makedirs(os.path.join(root, "scripts"), exist_ok=True)
        os.makedirs(os.path.join(root, "media", "ch-001"), exist_ok=True)
        with open(os.path.join(root, "scripts", "ch-001.md"), "w", encoding="utf-8") as handle:
            handle.write("## 第 1 章 · 测试\n\n【场景】 竹林 · 夜 · 外\n\n"
                         "【镜 1】中景 · 平视 ｜ 缓推 ｜ 3s\n【动作】测试动作\n\n"
                         "【镜 2】近景 · 平视 ｜ 固定 ｜ 4s\n【动作】测试动作\n")
        media_provenance._atomic_json(
            media_provenance.chapter_manifest_path(root, 1),
            {"schema_version": "2.0", "chapter": 1,
             "tasks": {"images": [], "videos": [], "voices": [
                 {"task_id": "AUD_1", "shot_id": 1, "duration_sec": 4.0, "prompt": "长句"},
                 {"task_id": "AUD_2", "shot_id": 2, "duration_sec": 2.0, "prompt": "短句"},
             ]}})
        warns = duration_warnings(root, 1)
        assert len(warns) == 1 and warns[0]["shot_id"] == 1 and warns[0]["level"] == "WARN", warns
        assert warns[0]["over_sec"] == 1.0, warns
    print("tts_duration.py self-test passed")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="配音真时长与镜长对账（只报 WARN）")
    parser.add_argument("--project", default="", help="项目目录，如 projects/12")
    parser.add_argument("--chapter", type=int, default=1, help="章号")
    parser.add_argument("--json", action="store_true", help="机器可读输出")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return _self_test()
    if not args.project:
        parser.print_help()
        return 0
    durs = shot_durations(args.project, args.chapter)
    warns = duration_warnings(args.project, args.chapter)
    if args.json:
        print(json.dumps({"shot_durations": durs, "warnings": warns}, ensure_ascii=False, indent=2))
        return 0
    for shot, dur in sorted(durs.items()):
        hit = next((w for w in warns if w["shot_id"] == shot), None)
        line = "镜 %-3d 分配 %.1fs" % (shot, dur)
        if hit:
            line += "  实测 %.2fs  ⚠ WARN 超 %.2fs  %s" % (
                hit["duration_sec"], hit["over_sec"], hit["text"])
        print(line)
    print("WARN %d 条（只告警，不改镜长门与任何阈值）" % len(warns))
    return 0
