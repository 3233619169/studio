# -*- coding: utf-8 -*-
"""单链路守卫：storyboard 是唯一创作 IR，交付锁与资产清单都必须能只靠它工作。"""

import json
import os

from studio_core import asset_list, check_delivery, delivery_report, source_manifest


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        if isinstance(data, str):
            handle.write(data)
        else:
            json.dump(data, handle, ensure_ascii=False, indent=1)


def _storyboard(shots=3):
    return {
        "version": 1,
        "chapter": 1,
        "style_en": "test style",
        "segments": [{
            "segment_id": 1,
            "duration_sec": 15,
            "summary_cn": "测试段",
            "summary_en": "test segment",
            "subjects": [{"slot": 1, "code": "CHR-001", "name": "叶飞"}],
            "shots": [{"no": i, "size": "中景", "move": "固定", "dur_sec": 5,
                       "action_cn": "测试动作", "action_en": "test action",
                       "dialogue": []} for i in range(1, shots + 1)],
            "soundscape_cn": "环境音",
            "soundscape_en": "ambience",
            "music_cn": "无",
            "music_en": "none",
            "compile_issues": [],
            "prompt_override": None,
            "seedance_override": None,
        }],
    }


def test_asset_list_reads_storyboard_ir_without_model(tmp_path):
    project = str(tmp_path / "p")
    _write(os.path.join(project, "storyboard", "ch-001.json"), _storyboard(shots=3))
    assert asset_list.storyboard_chapters(project) == [1]
    assert asset_list.storyboard_shot_count(project, 1) == 3


def test_compile_lock_accepts_storyboard_source_manifest(tmp_path):
    project = str(tmp_path / "p")
    _write(os.path.join(project, "storyboard", "ch-001.json"), _storyboard())
    _write(os.path.join(project, "prompts", "ch-001.md"), "compiled prompt\n")
    source_manifest.write(project, 1, "storyboard")

    issues = []
    check_delivery.check_compile_lock(project, [1], issues)
    assert not [i for i in issues if i[0] == "FAIL"], issues
    assert not [i for i in issues if i[0] == "WARN"], issues


def test_compile_lock_rejects_edited_prompt_on_storyboard_chain(tmp_path):
    project = str(tmp_path / "p")
    _write(os.path.join(project, "storyboard", "ch-001.json"), _storyboard())
    _write(os.path.join(project, "prompts", "ch-001.md"), "compiled prompt\n")
    source_manifest.write(project, 1, "storyboard")
    _write(os.path.join(project, "prompts", "ch-001.md"), "hand edited\n")

    issues = []
    check_delivery.check_compile_lock(project, [1], issues)
    fails = [i for i in issues if i[0] == "FAIL"]
    assert fails and "编译锁" in fails[0][1], issues


def test_source_manifest_tracks_storyboard_changes(tmp_path):
    project = str(tmp_path / "p")
    _write(os.path.join(project, "storyboard", "ch-001.json"), _storyboard())
    _write(os.path.join(project, "prompts", "ch-001.md"), "compiled prompt\n")
    source_manifest.write(project, 1, "storyboard")

    board = _storyboard()
    board["segments"][0]["summary_cn"] = "改过的段"
    _write(os.path.join(project, "storyboard", "ch-001.json"), board)

    status, changed = source_manifest.status(project, 1)
    assert status == "stale"
    assert "storyboard/ch-001.json" in changed, changed


def test_storyboard_manifest_wins_even_when_legacy_model_exists(tmp_path):
    """同章有 storyboard 时，旧 model 不能再替交付门背书。"""
    project = str(tmp_path / "p")
    _write(os.path.join(project, "storyboard", "ch-001.json"), _storyboard())
    _write(os.path.join(project, "prompts", "ch-001.md"), "compiled prompt\n")
    _write(os.path.join(project, "model", "ch-001.json"), {"legacy": True})
    source_manifest.write(project, 1, "storyboard")

    issues = []
    check_delivery.check_compile_lock(project, [1], issues)
    assert issues == []


def test_delivery_report_write_is_one_file(tmp_path):
    project = str(tmp_path / "p")
    report = {"version": 1, "status": "pass", "items": []}
    path = delivery_report.write(project, report)
    assert os.path.isfile(path)
    with open(path, encoding="utf-8") as handle:
        assert json.load(handle) == report


def test_preflight_route_returns_the_same_report(monkeypatch):
    """Web 端点必须直接返回 delivery_report.build() 的同一份结构，不另造报告。"""
    import asyncio
    from server.routers import export

    monkeypatch.setattr(export, "get_active_project_dir", lambda _p: "/tmp/project")
    monkeypatch.setattr(delivery_report, "build", lambda *a, **k: {"status": "pass", "same": True})

    req = export.DeliveryPreflightRequest(chapter=1)
    result = asyncio.run(export.delivery_preflight(req))
    assert result == {"status": "pass", "same": True}
