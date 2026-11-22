#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_tts_duration.py — 配音真时长解析与「这句念得完吗」WARN 的回归判据。

锁死三件事（K1 语速校准的落地）：
1. 没有 ffprobe 时也能从 WAV/MP3 帧头拿到真实时长；
2. 拿不到时长时只允许用唯一常量 `episode_budget.SPEECH_RATE`（4.50，实测 alex）；
3. 台词超出所在镜头 dur 只产出 WARN，不产生 FAIL、不改任何门禁。

用例只用本地构造数据，不发起任何真实 TTS 调用。
"""

import sys
import wave

import pytest

sys.path.insert(0, "scripts")

import media_provenance
import siliconflow_client
import tts_duration


def _write_mp3(path, frames=10, bitrate=128, rate=44100):
    """构造 MPEG1 Layer III 帧：128kbps/44.1kHz，帧长 144*bitrate/rate。"""
    header = b"\xff\xfb" + bytes([0x90, 0xc0])
    frame_len = 144 * bitrate * 1000 // rate
    with open(path, "wb") as handle:
        handle.write((header + b"\x00" * (frame_len - len(header))) * frames)


def test_mp3_frame_header_duration(tmp_path):
    path = tmp_path / "a.mp3"
    _write_mp3(str(path), frames=10)
    secs, frames = tts_duration.mp3_duration(path.read_bytes())
    assert frames == 10
    assert secs == pytest.approx(10 * 1152 / 44100.0, abs=0.001)


def test_wav_header_duration(tmp_path):
    path = tmp_path / "a.wav"
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b"\x00\x00" * 4000)
    secs, source = tts_duration.audio_duration(str(path))
    assert source == "wav-header"
    assert secs == pytest.approx(0.5, abs=0.001)


def test_audio_duration_missing_file_is_empty(tmp_path):
    secs, source = tts_duration.audio_duration(str(tmp_path / "nope.mp3"))
    assert (secs, source) == (0.0, "")


def test_estimate_uses_single_constant():
    # 18 个可念字符 / 4.50 = 4.0 秒；标点不计入语速
    assert tts_duration.estimate_duration("一二三四五六七八九十一二三四五六七八") == 4.0
    assert tts_duration.estimate_duration("1，2。3！") == round(3 / 4.5, 2)


def test_voice_must_carry_model_prefix():
    model = "FunAudioLLM/CosyVoice2-0.5B"
    assert siliconflow_client.resolve_voice(model, "alex") == model + ":alex"
    assert siliconflow_client.resolve_voice(model, "") == model + ":alex"
    # 已带 `model:voice` 的自定义/克隆音色原样透传，不再重复加前缀
    cloned = "FunAudioLLM/CosyVoice2-0.5B:my_clone"
    assert siliconflow_client.resolve_voice(model, cloned) == cloned


def test_duration_over_shot_only_warns(tmp_path):
    root = str(tmp_path)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "media" / "ep-001").mkdir(parents=True)
    with open(tmp_path / "scripts" / "ep-001.md", "w", encoding="utf-8") as handle:
        handle.write(
            "## 第 1 集 · 测试\n\n"
            "【场景】 竹林 · 夜 · 外\n\n"
            "【镜 1】中景 · 平视 ｜ 缓推 ｜ 3s\n【动作】测试动作\n\n"
            "【镜 2】近景 · 平视 ｜ 固定 ｜ 4s\n【动作】测试动作\n"
        )
    media_provenance._atomic_json(
        media_provenance.episode_manifest_path(root, 1),
        {
            "schema_version": "2.0",
            "episode": 1,
            "tasks": {"images": [], "videos": [], "voices": [
                {"task_id": "AUD_1", "shot_id": 1, "duration_sec": 4.0, "prompt": "长句"},
                {"task_id": "AUD_2", "shot_id": 2, "duration_sec": 2.0, "prompt": "短句"},
            ]},
        },
    )
    warnings = tts_duration.duration_warnings(root, 1)
    assert len(warnings) == 1
    assert warnings[0]["level"] == "WARN"
    assert warnings[0]["code"] == "tts.overflow"
    assert warnings[0]["shot_id"] == 1
    assert warnings[0]["over_sec"] == 1.0
    # 只告警：不存在 FAIL 级别，也不改剧本里的 3s/4s
    assert {w["level"] for w in warnings} == {"WARN"}
    assert tts_duration.shot_durations(root, 1) == {1: 3.0, 2: 4.0}
