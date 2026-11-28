"""Offline external-audio boundary tests; run only with --noconftest."""

import copy
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from types import SimpleNamespace
import wave

import pytest


from studio_core import export_cutlist as cut
from studio_core import media_provenance as mp
from studio_core import tts_duration as tts


def write_wav(path, seconds=0.5):
    rate = 8000
    samples = (int(6000 * math.sin(2 * math.pi * 440 * n / rate))
               for n in range(round(seconds * rate)))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"".join(struct.pack("<h", n) for n in samples))


def accepted_task(root, rel, no, prompt=""):
    digest = mp.sha256_file(str(root / rel))
    return {
        "task_id": "task_" + Path(rel).stem,
        "shot_id": no, "target_file": rel, "status": "accepted",
        "prompt": prompt, "prompt_hash": mp.sha256_text(prompt),
        "provenance": {
            "request_id": "request_" + Path(rel).stem,
            "artifact": {"path": rel, "sha256": digest},
            "parameter_snapshot": {"text_sha256": mp.sha256_text(prompt)},
            "attempts": [],
        },
        "review": {"decision": "accepted", "artifact_sha256": digest},
        "qc": {"artifact_sha256": digest, "decode_status": "passed"},
    }


def save(root, manifest):
    mp._atomic_json(mp.chapter_manifest_path(str(root), 1), manifest)


def refresh_hash(root, task):
    digest = mp.sha256_file(str(root / task["target_file"]))
    task["provenance"]["artifact"] = {"path": task["target_file"], "sha256": digest}
    task["review"]["artifact_sha256"] = digest
    task["qc"]["artifact_sha256"] = digest


@pytest.fixture
def project(tmp_path):
    (tmp_path / "scripts").mkdir()
    media = tmp_path / "media" / "ch-001"
    media.mkdir(parents=True)
    script = "## 第 1 章 · 测试\n\n【场景】竹林 · 日 · 外\n\n"
    for no, seconds, text in [(1, 1, ""), (2, 2, "你好。"), (3, 1, ""),
                               (4, 2, "再见。"), (5, 1, "")]:
        script += "【镜 %d】中景 ｜ 固定 ｜ %ss\n【动作】站立\n" % (no, seconds)
        if text:
            script += "甲：%s\n" % text
    (tmp_path / "scripts" / "ch-001.md").write_text(script, encoding="utf-8")
    ep = cut.es.parse(script)[0]
    manifest = {"chapter": 1, "tasks": {"images": [], "videos": [], "voices": []}}
    for scene in ep["scenes"]:
        for shot in scene["shots"]:
            no = shot["no"]
            rel = "media/ch-001/shot_%02d.mp4" % no
            (tmp_path / rel).write_bytes(b"synthetic video placeholder")
            manifest["tasks"]["videos"].append(accepted_task(tmp_path, rel, no))
            if shot["lines"]:
                rel = "media/ch-001/voice_%02d.wav" % no
                write_wav(tmp_path / rel)
                task = accepted_task(tmp_path, rel, no, cut.es.subtitle_text(shot["lines"][0]))
                task.update(duration_sec=999, duration_source="estimate")
                manifest["tasks"]["voices"].append(task)
    save(tmp_path, manifest)
    return ep, manifest


def codes(root, shot_ids=None):
    issues = tts.external_audio_issues(str(root), 1, shot_ids)
    assert all(i["level"] == "FAIL" and "shot_id" in i and i["message"] for i in issues)
    return {i["code"] for i in issues}


def test_measured_current_file_beats_cached_estimate(tmp_path, project):
    ep, manifest = project
    assert codes(tmp_path) == set()
    data = cut.build_cutlist_data(ep, str(tmp_path), audio_mode="external")
    assert data["audio_mode"] == "external"
    assert data["total_duration"] == 7
    speech = [s for s in data["shots"] if s["audio_file"]]
    assert [s["audio_start_seconds"] for s in speech] == [1, 4]
    assert [s["audio_duration_sec"] for s in speech] == [0.5, 0.5]
    assert {s["audio_duration_source"] for s in speech} == {"wav-header"}
    # Validation is read-only and does not rewrite an old estimate to look measured.
    assert mp.load_chapter_manifest(str(tmp_path), 1)[1] == manifest


def test_overflow_is_repair_not_clipping(tmp_path, project):
    ep, manifest = project
    task = manifest["tasks"]["voices"][0]
    write_wav(tmp_path / task["target_file"], 2.25)
    refresh_hash(tmp_path, task)
    task["duration_sec"] = 0.01
    save(tmp_path, manifest)
    issues = tts.external_audio_issues(str(tmp_path), 1)
    assert len(issues) == 1
    assert issues[0]["code"] == "tts.overflow"
    assert issues[0]["duration_sec"] == 2.25
    assert issues[0]["shot_dur"] == 2
    assert issues[0]["over_sec"] == 0.25
    with pytest.raises(tts.ExternalAudioError, match="re-record"):
        cut.build_cutlist_data(ep, str(tmp_path), audio_mode="external")
    assert codes(tmp_path, [4]) == set()


@pytest.mark.parametrize("measurement", [(0, ""), (0.1, "estimate"),
                                         (float("nan"), "wav-header"),
                                         (float("inf"), "ffprobe"), (-1, "wav-header"),
                                         (None, "wav-header")])
def test_unknown_estimated_nonfinite_cannot_approve(tmp_path, project, monkeypatch, measurement):
    monkeypatch.setattr(tts, "_measured_audio_duration", lambda path: measurement)
    assert codes(tmp_path) == {"tts.duration_unknown"}


def test_unknown_file_cannot_use_task_duration(tmp_path, project, monkeypatch):
    _, manifest = project
    task = manifest["tasks"]["voices"][0]
    task["target_file"] = "media/ch-001/voice_02.unknown"
    (tmp_path / task["target_file"]).write_bytes(b"not an audio file")
    task.update(duration_sec=0.25, duration_source="wav-header")
    refresh_hash(tmp_path, task)
    save(tmp_path, manifest)
    monkeypatch.setattr(tts.shutil, "which", lambda name: None)
    assert "tts.duration_unknown" in codes(tmp_path)


def test_optional_ffprobe_is_audio_only_and_argument_list(tmp_path, monkeypatch):
    path = tmp_path / "voice ' [x];.flac"
    path.write_bytes(b"synthetic")
    calls = []
    monkeypatch.setattr(tts.shutil, "which", lambda name: "ffprobe")

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return SimpleNamespace(returncode=0, stdout=json.dumps({"streams": [{}], "format": {"duration": "0.75"}}))

    monkeypatch.setattr(tts.subprocess, "run", run)
    assert tts._measured_audio_duration(str(path)) == (0.75, "ffprobe")
    cmd, kwargs = calls[0]
    assert isinstance(cmd, list) and cmd[-1] == str(path)
    assert cmd[cmd.index("-select_streams") + 1] == "a:0"
    assert not kwargs.get("shell", False)
    monkeypatch.setattr(tts.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout='{"streams": [], "format": {"duration": "0.1"}}'))
    assert tts._measured_audio_duration(str(path)) == (0.0, "")


@pytest.mark.parametrize("fault, expected", [
    ("missing_task", "tts.task_missing"), ("missing_file", "tts.audio_missing"),
    ("artifact", "tts.artifact_mismatch"), ("prompt", "tts.prompt_mismatch"),
    ("prompt_hash", "tts.prompt_mismatch"), ("request", "tts.provenance_missing"),
    ("text_hash", "tts.provenance_missing"), ("review", "tts.review_stale"),
    ("qc", "tts.review_stale"), ("status", "tts.task_unaccepted"),
])
def test_missing_or_stale_voice_blocks(tmp_path, project, fault, expected):
    _, manifest = project
    task = manifest["tasks"]["voices"][0]
    if fault == "missing_task":
        manifest["tasks"]["voices"].pop(0)
    elif fault == "missing_file":
        (tmp_path / task["target_file"]).unlink()
    elif fault == "artifact":
        write_wav(tmp_path / task["target_file"], 0.6)
    elif fault in ("prompt", "prompt_hash"):
        task[fault] = "stale"
    elif fault == "request":
        task["provenance"].pop("request_id")
    elif fault == "text_hash":
        task["provenance"]["parameter_snapshot"]["text_sha256"] = "stale"
    elif fault in ("review", "qc"):
        task[fault]["artifact_sha256"] = "stale"
    else:
        task["status"] = "needs_review"
    save(tmp_path, manifest)
    assert expected in codes(tmp_path)


def test_missing_and_malformed_manifest_and_script(tmp_path, project):
    manifest_path = Path(mp.chapter_manifest_path(str(tmp_path), 1))
    manifest_path.unlink()
    assert codes(tmp_path) == {"tts.manifest_missing"}
    manifest_path.write_text("invalid", encoding="utf-8")
    assert codes(tmp_path) == {"tts.manifest_missing"}
    (tmp_path / "scripts" / "ch-001.md").unlink()
    assert codes(tmp_path) == {"tts.script_missing"}


def test_replacements_are_only_current_artifact_not_history(tmp_path, project):
    _, manifest = project
    task = manifest["tasks"]["voices"][0]
    task["provenance"]["attempts"] = [
        {"request_id": "old", "status": "accepted", "duration_sec": 90},
        {"request_id": task["provenance"]["request_id"], "status": "accepted", "duration_sec": 80},
    ]
    save(tmp_path, manifest)
    assert codes(tmp_path) == set()
    old = copy.deepcopy(task)
    old["status"] = "rejected"
    old["task_id"] = "old_duplicate"
    manifest["tasks"]["voices"].append(old)
    save(tmp_path, manifest)
    assert codes(tmp_path) == {"tts.task_ambiguous"}


@pytest.mark.parametrize("change", ["prompt", "attempt", "request", "target"])
def test_new_take_clears_old_duration_and_review(tmp_path, project, change):
    _, manifest = project
    task = manifest["tasks"]["voices"][0]
    kwargs = {"shot_id": 2, "create": False}
    updates = {}
    if change == "prompt":
        kwargs["prompt"] = "新的台词。"
    elif change == "attempt":
        updates["new_attempt"] = {"request_id": "new", "status": "failed"}
    elif change == "request":
        updates["provenance"] = {"request_id": "new"}
    else:
        kwargs["target_file"] = "media/ch-001/replacement.wav"
    updated = mp.update_chapter_task(str(tmp_path), 1, "audio", updates, **kwargs)
    assert not {"duration_sec", "duration_source", "review", "qc"}.intersection(updated)
    assert updated["status"] == "planned"
    assert len(mp.load_chapter_manifest(str(tmp_path), 1)[1]["tasks"]["voices"]) == 2
    assert task["duration_sec"] == 999


def test_new_take_can_record_its_fresh_measurement(tmp_path, project):
    updated = mp.update_chapter_task(str(tmp_path), 1, "audio", {
        "status": "needs_review", "new_attempt": {"request_id": "new"},
        "duration_sec": 0.5, "duration_source": "wav-header",
    }, shot_id=2, create=False)
    assert updated["duration_sec"] == 0.5
    assert updated["duration_source"] == "wav-header"


def test_full_multiline_prompt_required_and_producer_shot_ids_supported(tmp_path, project):
    _, manifest = project
    path = tmp_path / "scripts" / "ch-001.md"
    path.write_text(path.read_text(encoding="utf-8").replace("甲：你好。", "甲：你好。\n乙：欢迎。"), encoding="utf-8")
    assert "tts.prompt_mismatch" in codes(tmp_path)
    task = manifest["tasks"]["voices"][0]
    task.update(shot_id="ch-001_shot-02", shot_no=2, prompt="你好。\n欢迎。")
    task["prompt_hash"] = mp.sha256_text(task["prompt"])
    task["provenance"]["parameter_snapshot"]["text_sha256"] = task["prompt_hash"]
    save(tmp_path, manifest)
    assert codes(tmp_path) == set()


def test_script_changes_and_cutlist_changes_block_at_execution(tmp_path, project, monkeypatch):
    ep, manifest = project
    data = cut.build_cutlist_data(ep, str(tmp_path), audio_mode="external")
    monkeypatch.setattr(cut.subprocess, "run", lambda *a, **k: pytest.fail("must fail before ffmpeg"))
    changed = copy.deepcopy(data)
    changed["shots"][0]["duration"] = 0.5
    assert "tts.cutlist_stale" in cut.execute_render_job(changed, str(tmp_path))[1]
    path = tmp_path / "scripts" / "ch-001.md"
    manifest["provenance"] = {"source_paths": {"script": "scripts/ch-001.md"},
                              "source_hashes": {"script": mp.sha256_file(str(path))}}
    save(tmp_path, manifest)
    path.write_text(path.read_text(encoding="utf-8").replace("你好。", "换词。"), encoding="utf-8")
    assert "tts.source_stale" in codes(tmp_path)
    assert cut.execute_render_job(data, str(tmp_path))[0] is False


def test_execution_reprobes_current_file_and_rejects_reselected_take(tmp_path, project, monkeypatch):
    ep, manifest = project
    data = cut.build_cutlist_data(ep, str(tmp_path), audio_mode="external")
    monkeypatch.setattr(cut.subprocess, "run", lambda *a, **k: pytest.fail("must fail before ffmpeg"))
    task = manifest["tasks"]["voices"][0]
    write_wav(tmp_path / task["target_file"], 2.5)
    refresh_hash(tmp_path, task)
    save(tmp_path, manifest)
    assert "tts.overflow" in cut.execute_render_job(data, str(tmp_path))[1]
    write_wav(tmp_path / task["target_file"], 0.75)
    refresh_hash(tmp_path, task)
    save(tmp_path, manifest)
    assert "tts.cutlist_stale" in cut.execute_render_job(data, str(tmp_path))[1]


def test_native_never_requires_tts_measurement_and_scripts_unchanged(tmp_path, project, monkeypatch):
    ep, manifest = project
    manifest["tasks"]["voices"] = []
    save(tmp_path, manifest)
    monkeypatch.setattr(tts, "_external_audio_plan", lambda *a, **k: pytest.fail("native must not gate on TTS"))
    data = cut.build_cutlist_data(ep, str(tmp_path))
    assert data == cut.build_cutlist_data(ep, str(tmp_path), audio_mode="native")
    legacy = copy.deepcopy(data)
    legacy.pop("audio_mode")
    explicit = cut.generate_ffmpeg_scripts(data, str(tmp_path / "explicit"))
    old = cut.generate_ffmpeg_scripts(legacy, str(tmp_path / "legacy"))
    assert [Path(p).read_bytes() for p in explicit] == [Path(p).read_bytes() for p in old]
    calls = []
    monkeypatch.setattr(cut.shutil, "which", lambda name: name)

    def run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=1, stderr="synthetic stop")

    monkeypatch.setattr(cut.subprocess, "run", run)
    cut.execute_render_job(data, str(tmp_path))
    assert calls[0] == ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i",
                        str(tmp_path / "concat_ch-001.txt"), "-c:v", "libx264", "-preset", "fast",
                        "-crf", "20", "-c:a", "aac", str(tmp_path / "deliver" / "ch-001_roughcut.mp4")]


def test_external_scripts_explicitly_rejected_before_writes(tmp_path, project):
    ep, _ = project
    data = cut.build_cutlist_data(ep, str(tmp_path), audio_mode="external")
    out = tmp_path / "unsupported"
    with pytest.raises(ValueError, match="外部配音模式不支持一键渲染脚本"):
        cut.generate_ffmpeg_scripts(data, str(out))
    assert not out.exists()
    assert "在 Web 交付页导出分镜表" in cut.render_cutlist_md(data)
    assert "render_ch-001.bat" not in cut.render_cutlist_md(data)


def test_external_cli_requires_project(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["export_cutlist.py", "--audio-mode", "external"])
    with pytest.raises(SystemExit) as exc:
        cut.main()
    assert exc.value.code == 2


def test_external_cutlist_does_not_render_or_create_native_scripts(tmp_path, project, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["export_cutlist.py", "--project", str(tmp_path), "--audio-mode", "external"])
    monkeypatch.setattr(cut, "generate_ffmpeg_scripts", lambda *a: pytest.fail("external cannot generate native scripts"))
    monkeypatch.setattr(cut, "execute_render_job", lambda *a: pytest.fail("cutlist cannot render"))
    assert cut.main() == 0
    data = json.loads((tmp_path / "deliver/ch-001_cutlist.json").read_text(encoding="utf-8"))
    assert data["audio_mode"] == "external"
    assert not (tmp_path / "render_ch-001.bat").exists()


def mock_successful_render(monkeypatch, tmp_path, duration=7):
    calls = []
    monkeypatch.setattr(cut.shutil, "which", lambda name: name)
    monkeypatch.setitem(sys.modules, "validate_media", SimpleNamespace(_decode_probe=lambda *a: (True, "")))

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        assert isinstance(cmd, list) and not kwargs.get("shell", False)
        if cmd[0] == "ffmpeg":
            out = Path(cmd[-1])
            # 相对输出（包括占位 "-"）只允许落在 tmp_path，绝不写到仓库根目录。
            if not out.is_absolute():
                out = tmp_path / out.name
            out.write_bytes(b"synthetic output" * 200)
            return SimpleNamespace(returncode=0, stderr="")
        return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({
            "format": {"duration": duration}, "streams": [
                {"codec_name": "h264", "codec_type": "video", "width": 64, "height": 64, "duration": duration},
                {"codec_name": "aac", "codec_type": "audio", "duration": duration},
            ]}))

    monkeypatch.setattr(cut.subprocess, "run", run)
    return calls


def test_external_mux_actual_inputs_offsets_silence_and_shared_qc(tmp_path, project, monkeypatch):
    ep, manifest = project
    # Quotes/filter punctuation stay in argv, never in ffmpeg filter syntax.
    task = manifest["tasks"]["voices"][0]
    new_rel = "media/ch-001/voice ' [x];,.wav"
    (tmp_path / task["target_file"]).rename(tmp_path / new_rel)
    task["target_file"] = new_rel
    refresh_hash(tmp_path, task)
    save(tmp_path, manifest)
    data = cut.build_cutlist_data(ep, str(tmp_path), audio_mode="external")
    calls = mock_successful_render(monkeypatch, tmp_path)
    ok, output = cut.execute_render_job(data, str(tmp_path))
    assert ok, output
    cmd = calls[0][0]
    inputs = [cmd[i + 1] for i, value in enumerate(cmd) if value == "-i"]
    assert inputs[-2:] == [str(tmp_path / t["target_file"]) for t in manifest["tasks"]["voices"]]
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "concat=n=5:v=1:a=0" in graph
    assert "adelay=48000S:all=1" in graph and "adelay=192000S:all=1" in graph
    assert "anullsrc=r=48000:cl=stereo:d=7.000000000" in graph
    assert "duration=longest" in graph and "normalize=0" in graph
    assert "voice ' [x]" not in graph
    assert all("[%d:a" % n not in graph for n in range(5))
    assert "-shortest" not in cmd and "-t" not in cmd
    assert "atrim" not in graph and "atempo" not in graph
    report = json.loads((tmp_path / "media" / "ch-001" / "render_qc.json").read_text(encoding="utf-8"))
    assert report["status"] == "needs_review" and report["review"] is None
    assert report["parameter_snapshot"]["audio_mode"] == "external"
    assert report["parameter_snapshot"]["native_audio"] is False
    assert len(report["parameter_snapshot"]["speech_timeline"]) == 2
    assert not (tmp_path / "concat_ch-001.txt").exists()


def test_production_qc_gate_still_blocks_external(tmp_path, project, monkeypatch):
    ep, manifest = project
    data = cut.build_cutlist_data(ep, str(tmp_path), audio_mode="external")
    manifest["tasks"]["videos"][0]["review"]["decision"] = "rejected"
    save(tmp_path, manifest)
    monkeypatch.setattr(cut.subprocess, "run", lambda *a, **k: pytest.fail("QC must block"))
    assert cut.execute_render_job(data, str(tmp_path)) == (False, "production_qc_pending")


def test_no_dialogue_renders_silence_without_voice_tasks(tmp_path, project, monkeypatch):
    _, manifest = project
    path = tmp_path / "scripts" / "ch-001.md"
    script = path.read_text(encoding="utf-8").replace("甲：你好。\n", "").replace("甲：再见。\n", "")
    path.write_text(script, encoding="utf-8")
    manifest["tasks"]["voices"] = []
    save(tmp_path, manifest)
    assert codes(tmp_path) == set()
    data = cut.build_cutlist_data(cut.es.parse(script)[0], str(tmp_path), audio_mode="external")
    calls = mock_successful_render(monkeypatch, tmp_path)
    assert cut.execute_render_job(data, str(tmp_path))[0]
    graph = calls[0][0][calls[0][0].index("-filter_complex") + 1]
    assert "amix=inputs=1" in graph and "adelay" not in graph


def test_truncated_mp3_cannot_certify_header_duration(tmp_path):
    assert tts.mp3_duration(b"ID3") == (0.0, 0)
    assert tts.mp3_duration(b"\xff\xfb\x90\xc0") == (0.0, 0)


def test_truncated_wav_cannot_fall_back_to_declared_probe_duration(tmp_path, monkeypatch):
    path = tmp_path / "truncated.wav"
    write_wav(path)
    path.write_bytes(path.read_bytes()[:-100])
    monkeypatch.setattr(tts.shutil, "which", lambda name: pytest.fail("invalid WAV must not use header-only fallback"))
    assert tts._measured_audio_duration(str(path)) == (0.0, "")


def test_latest_attempt_pointer_and_shared_artifact_are_ambiguous(tmp_path, project):
    _, manifest = project
    task = manifest["tasks"]["voices"][0]
    task["provenance"]["attempts"] = [{"request_id": "newer_request", "status": "failed"}]
    save(tmp_path, manifest)
    assert codes(tmp_path) == {"tts.task_ambiguous"}
    task["provenance"]["attempts"] = []
    other = copy.deepcopy(task)
    other.update(shot_id=90, task_id="other")
    manifest["tasks"]["voices"].append(other)
    save(tmp_path, manifest)
    assert codes(tmp_path) == {"tts.task_ambiguous"}


@pytest.mark.parametrize("duration", ["missing", "0s", "9" * 400 + "s"])
def test_external_requires_real_finite_shot_allocation(tmp_path, project, duration):
    _, manifest = project
    path = tmp_path / "scripts" / "ch-001.md"
    script = path.read_text(encoding="utf-8").replace("｜ 2s", "｜ " + duration)
    path.write_text(script, encoding="utf-8")
    assert "tts.shot_duration_unknown" in codes(tmp_path)
    with pytest.raises(tts.ExternalAudioError):
        cut.build_cutlist_data(cut.es.parse(script)[0], str(tmp_path), audio_mode="external")


def test_current_take_metadata_survives_nonreplacement_update(tmp_path, project):
    updated = mp.update_chapter_task(str(tmp_path), 1, "audio", {"status": "accepted"}, shot_id=2, create=False)
    assert updated["duration_sec"] == 999 and updated["review"]["decision"] == "accepted"


def test_external_cli_passes_mode_skips_scripts_and_returns_failure(tmp_path, project, monkeypatch):
    calls = []
    monkeypatch.setattr(sys, "argv", ["export_cutlist.py", "--project", str(tmp_path),
                                      "--render", "--audio-mode", "external"])
    monkeypatch.setattr(cut, "generate_ffmpeg_scripts", lambda *a: pytest.fail("external must not emit scripts"))

    def execute(data, root):
        calls.append((data, root))
        return False, "synthetic_failure"

    monkeypatch.setattr(cut, "execute_render_job", execute)
    assert cut.main() == 1
    assert calls[0][0]["audio_mode"] == "external"
    assert calls[0][1] == str(tmp_path)


def test_installed_ffmpeg_synthetic_smoke(tmp_path, project):
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("ffmpeg/ffprobe not installed; no installation attempted")
    ep, manifest = project
    source = tmp_path / "source.mp4"
    subprocess.run([ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
                    "color=c=black:s=64x64:r=24:d=2", "-f", "lavfi", "-i",
                    "sine=frequency=1000:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(source)], check=True, capture_output=True, timeout=60)
    for task in manifest["tasks"]["videos"]:
        shutil.copyfile(source, tmp_path / task["target_file"])
        refresh_hash(tmp_path, task)
    save(tmp_path, manifest)
    data = cut.build_cutlist_data(ep, str(tmp_path), audio_mode="external")
    ok, output = cut.execute_render_job(data, str(tmp_path))
    assert ok, output
    decoded = subprocess.run([ffmpeg, "-v", "error", "-i", output, "-map", "0:a:0",
                              "-f", "s16le", "-ac", "1", "-ar", "8000", "pipe:1"],
                             check=True, capture_output=True, timeout=60).stdout
    samples = struct.unpack("<%dh" % (len(decoded) // 2), decoded)

    def rms(at):
        values = samples[round(at * 8000):round((at + 0.1) * 8000)]
        return math.sqrt(sum(n * n for n in values) / len(values))

    assert len(samples) / 8000 >= 6.975
    assert all(rms(at) < 20 for at in (0.2, 2.0, 3.2, 5.0, 6.2))
    assert all(rms(at) > 500 for at in (1.2, 4.2))
