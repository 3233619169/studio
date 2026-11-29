import pytest

import studio_core.storyboard_compiler as storyboard_compiler
from studio_core.storyboard_compiler import (
    _normalize_speaker_name,
    resolve_dialogue_speaker,
    storyboard_business_issues,
)


@pytest.mark.parametrize(
    "raw",
    [
        " 林默（画外音） ",
        "林默(OS)",
        "林默（OS）",
        "林默[OS]",
        "林默（内心）",
        "林默（内心独白）",
        "林默（旁白）",
        "林默（电话音）",
        "林默（画外音）(OS)",
    ],
)
def test_normalize_speaker_name_strips_dramatic_modifiers(raw):
    assert _normalize_speaker_name(raw) == "林默"


def test_resolve_dialogue_speaker_uses_global_alias_after_normalization():
    asset_map = {
        "CHR-001": {
            "code": "CHR-001",
            "look_id": "CHR-001",
            "kind": "character",
            "name": "林默",
            "aliases": ["林公子"],
        }
    }
    assert resolve_dialogue_speaker(
        {"speaker": "林公子（画外音）", "speaker_code": ""},
        [],
        asset_map,
    ) == ("CHR-001", None)


def test_resolve_dialogue_speaker_prefers_explicit_code():
    asset_map = {
        "CHR-001": {"code": "CHR-001", "kind": "character", "name": "林默"},
        "CHR-002": {"code": "CHR-002", "kind": "character", "name": "柳依依"},
    }
    subjects = [{"slot": 1, "look_id": "CHR-002", "name": "柳依依"}]
    assert resolve_dialogue_speaker(
        {"speaker": "柳依依", "speaker_code": " chr-001 "},
        subjects,
        asset_map,
    ) == ("CHR-001", None)


def _asset(code, name, entity_id, look_uid):
    return {
        "code": code,
        "look_id": code,
        "look_uid": look_uid,
        "entity_id": entity_id,
        "kind": "character",
        "name": name,
        "aliases": [],
        "description": "完整角色定义",
        "video_ready": True,
    }


def _storyboard(dialogue):
    return {
        "version": 1,
        "style_en": "",
        "segments": [
            {
                "segment_id": 1,
                "duration_sec": 4,
                "summary_cn": "林默与柳依依对话。",
                "summary_en": "Lin Mo and Liu Yiyi talk.",
                "soundscape_cn": "环境声",
                "soundscape_en": "Ambience.",
                "music_cn": "配乐",
                "music_en": "Music.",
                "subjects": [
                    {
                        "slot": 1,
                        "look_id": "CHR-002",
                        "look_uid": "LOOK-002",
                        "entity_id": "ENT-CHR-002",
                        "name": "柳依依",
                    }
                ],
                "shots": [
                    {
                        "no": 1,
                        "dur_sec": 4,
                        "action_cn": "柳依依说话。",
                        "action_en": "Liu Yiyi speaks.",
                        "dialogue": [dialogue],
                    }
                ],
            }
        ],
    }


@pytest.fixture
def speaker_project(tmp_path, monkeypatch):
    (tmp_path / "04-素材接线单.md").write_text("registry", encoding="utf-8")
    monkeypatch.setattr(
        storyboard_compiler,
        "asset_entry_map",
        lambda _project: {
            "CHR-001": _asset("CHR-001", "林默", "ENT-CHR-001", "LOOK-001"),
            "CHR-002": _asset("CHR-002", "柳依依", "ENT-CHR-002", "LOOK-002"),
        },
    )
    monkeypatch.setattr(storyboard_compiler, "read_anchor_sections", lambda _project: {})
    return str(tmp_path)


def test_business_gate_auto_attaches_global_speaker_subject(speaker_project):
    data = _storyboard(
        {"speaker": "林默（画外音）", "speaker_code": "", "mode": "voiceover", "line": "等等。"}
    )

    issues = storyboard_business_issues(data, speaker_project, stage="authoring")

    segment = data["segments"][0]
    assert [subject["look_id"] for subject in segment["subjects"]] == ["CHR-002", "CHR-001"]
    assert segment["shots"][0]["dialogue"][0]["speaker_code"] == "CHR-001"
    assert not any("说话人未解析到资产代码" in issue for issue in issues)


def test_voiceover_narrator_does_not_require_lip_sync_binding(speaker_project):
    data = _storyboard(
        {"speaker": "旁白", "speaker_code": "", "mode": "voiceover", "line": "多年以后。"}
    )

    issues = storyboard_business_issues(data, speaker_project, stage="authoring")

    assert not any("无法绑定口型" in issue for issue in issues)
    assert data["segments"][0]["shots"][0]["dialogue"][0]["speaker_code"] == ""


def test_unknown_on_screen_speaker_still_fails_lip_sync_gate(speaker_project):
    data = _storyboard(
        {"speaker": "未登记角色", "speaker_code": "", "mode": "on_screen", "line": "你是谁？"}
    )

    issues = storyboard_business_issues(data, speaker_project, stage="authoring")

    assert any(
        issue == "ERROR: 段 1 镜 1 台词 1 说话人未解析到资产代码，无法绑定口型"
        for issue in issues
    )
