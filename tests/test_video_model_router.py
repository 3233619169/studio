# -*- coding: utf-8 -*-
"""P0：项目视频模型三档不折叠，drama_meta 为真源，studio_config 仅镜像。"""

import asyncio
import json
from pathlib import Path

import pytest
from fastapi import HTTPException

from server.routers import video


def _run(coro):
    return asyncio.run(coro)


def _bind(monkeypatch, project_dir: Path):
    monkeypatch.setattr(video, "get_active_project_dir", lambda *_args, **_kwargs: str(project_dir))


def test_three_models_round_trip(tmp_path, monkeypatch):
    _bind(monkeypatch, tmp_path)

    for model in ("seedance25", "seedance20", "h3"):
        saved = _run(video.set_video_model(video.VideoModelRequest(video_model=model)))
        assert saved["video_model"] == model
        assert [item["value"] for item in saved["options"]] == ["seedance25", "seedance20", "h3"]

        meta = json.loads((tmp_path / "drama_meta.json").read_text(encoding="utf-8"))
        assert meta["video_model"] == model

        current = _run(video.get_video_model(project="p"))
        assert current["video_model"] == model
        assert current["raw_model"] == model
        rule = current["segment_rule"]
        if model == "seedance25":
            assert (rule["min_seconds"], rule["max_seconds"]) == (12.0, 30.0)
            assert rule["target_seconds"] is None
        else:
            assert (rule["min_seconds"], rule["max_seconds"]) == (4.0, 15.0)
            assert rule["target_seconds"] == 15.0


def test_legacy_studio_config_migrates_once(tmp_path, monkeypatch):
    _bind(monkeypatch, tmp_path)
    (tmp_path / "studio_config.json").write_text(
        json.dumps({"models": {"video": "MiniMax-H3"}}, ensure_ascii=False),
        encoding="utf-8",
    )

    current = _run(video.get_video_model(project="p"))
    assert current["video_model"] == "h3"
    meta = json.loads((tmp_path / "drama_meta.json").read_text(encoding="utf-8"))
    assert meta["video_model"] == "h3"


def test_invalid_model_rejected(tmp_path, monkeypatch):
    _bind(monkeypatch, tmp_path)
    with pytest.raises(HTTPException) as exc:
        _run(video.set_video_model(video.VideoModelRequest(video_model="s25")))
    assert exc.value.status_code == 400
    assert not (tmp_path / "drama_meta.json").exists()


def test_model_switch_rechecks_each_chapter_duration(tmp_path, monkeypatch):
    _bind(monkeypatch, tmp_path)
    storyboard_dir = tmp_path / "storyboard"
    storyboard_dir.mkdir()
    (storyboard_dir / "ch-001.json").write_text(json.dumps({
        "chapter": 1,
        "segments": [{
            "segment_id": 1,
            "duration_sec": 16,
            "shots": [{"no": no, "dur_sec": duration}
                      for no, duration in enumerate((5.0, 5.0, 6.0), 1)],
        }],
    }), encoding="utf-8")

    fixed = _run(video.set_video_model(video.VideoModelRequest(video_model="seedance20")))
    assert fixed["episodes"]["1"]["errors"]
    assert any("尾段 4~15 秒" in issue for issue in fixed["episodes"]["1"]["errors"])

    ranged = _run(video.set_video_model(video.VideoModelRequest(video_model="seedance25")))
    assert ranged["episodes"]["1"] == {"warnings": [], "errors": []}
    current = _run(video.get_video_model(project="p"))
    assert current["episodes"]["1"] == {"warnings": [], "errors": []}
