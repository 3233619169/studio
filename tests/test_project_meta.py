# -*- coding: utf-8 -*-
"""tests/test_project_meta.py — Task 0.3 project_meta 三键读写与旧项目一次性迁移测试。"""

from __future__ import annotations

import json

import pytest

from studio_core import project_meta


def test_project_meta_defaults(tmp_path):
    proj = str(tmp_path / "empty_proj")
    assert project_meta.read(proj) == {
        "asset_material_mode": "M1",
        "video_model": "seedance25",
        "aspect_ratio": "16:9",
    }


def test_project_meta_preserves_unknown_keys_and_digest_stable(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "drama_meta.json").write_text(
        json.dumps(
            {
                "name": "测试剧目",
                "style_card": "K01",
                "episode_sources": {"1": "raw"},
                "video_model": "seedance20",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    updated = project_meta.update(str(proj), {"asset_material_mode": "M2", "aspect_ratio": "9:16"})
    assert updated == {
        "asset_material_mode": "M2",
        "video_model": "seedance20",
        "aspect_ratio": "9:16",
    }

    disk = json.loads((proj / "drama_meta.json").read_text(encoding="utf-8"))
    assert disk["name"] == "测试剧目"
    assert disk["style_card"] == "K01"
    assert disk["episode_sources"] == {"1": "raw"}

    d1 = project_meta.digest(str(proj))
    # 改未知键不应改变 project_meta digest
    disk["episode_sources"] = {"1": "changed"}
    (proj / "drama_meta.json").write_text(json.dumps(disk, ensure_ascii=False), encoding="utf-8")
    d2 = project_meta.digest(str(proj))
    assert d1["sha256"] == d2["sha256"]
    assert d1["sha256"].startswith("sha256:")

    # 改三键之一必须改变 digest
    project_meta.update(str(proj), {"video_model": "seedance25_flash"})
    d3 = project_meta.digest(str(proj))
    assert d3["sha256"] != d1["sha256"]


def test_project_meta_rejects_invalid_values_and_unknown_patch_keys(tmp_path):
    proj = str(tmp_path / "proj")
    with pytest.raises(ValueError):
        project_meta.update(proj, {"asset_material_mode": "M9"})
    with pytest.raises(ValueError):
        project_meta.update(proj, {"video_model": "unknown_model"})
    with pytest.raises(ValueError):
        project_meta.update(proj, {"aspect_ratio": "99:1"})
    with pytest.raises(ValueError):
        project_meta.update(proj, {"episode_sources": {}})


def test_project_meta_legacy_read_once_and_no_mirror_back(tmp_path):
    proj = tmp_path / "legacy"
    proj.mkdir()
    (proj / "04-素材接线单.md").write_text("# 04\n素材形态：M0\n", encoding="utf-8")
    (proj / "studio_config.json").write_text(
        json.dumps({"models": {"video": "MiniMax-H3"}, "format": {"ratio": "3:4"}}, ensure_ascii=False),
        encoding="utf-8",
    )

    first = project_meta.read(str(proj))
    assert first == {
        "asset_material_mode": "M0",
        "video_model": "h3",
        "aspect_ratio": "3:4",
    }
    # 只读不落盘
    assert not (proj / "drama_meta.json").exists()

    # 写回后不再镜像到 04 或 studio_config，也不再被旧文件覆盖
    project_meta.update(str(proj), {"aspect_ratio": "9:16"})
    assert (proj / "drama_meta.json").exists()

    cfg = json.loads((proj / "studio_config.json").read_text(encoding="utf-8"))
    assert cfg["format"]["ratio"] == "3:4"  # 不镜像写回 studio_config
    assert "素材形态：M0" in (proj / "04-素材接线单.md").read_text(encoding="utf-8")

    # 之后修改 studio_config 不影响 project_meta.read
    cfg["models"]["video"] = "seedance20"
    cfg["format"]["ratio"] = "1:1"
    (proj / "studio_config.json").write_text(json.dumps(cfg), encoding="utf-8")
    assert project_meta.read(str(proj)) == {
        "asset_material_mode": "M0",
        "video_model": "h3",
        "aspect_ratio": "9:16",
    }
