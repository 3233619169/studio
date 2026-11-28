# -*- coding: utf-8 -*-
import json

import pytest
from server.routers.novel import get_novel_source, get_chapter_plan_source


@pytest.mark.anyio
async def test_get_novel_source_with_chapter(tmp_path, monkeypatch):
    chapters_dir = tmp_path / "chapters"
    chapters_dir.mkdir()
    ch1 = chapters_dir / "ch-001.txt"
    ch1.write_text("第一章测试正文内容", encoding="utf-8")

    monkeypatch.setattr("server.routers.novel.get_active_project_dir", lambda p=None: str(tmp_path))

    res = await get_novel_source(project=str(tmp_path), chapter=1)
    assert res["ok"] is True
    assert res["chapter"] == 1
    assert res["text"] == "第一章测试正文内容"
    assert res["chars"] == len("第一章测试正文内容")
    assert len(res["chapters"]) == 1
    assert res["chapters"][0]["no"] == 1
    assert res["chapters"][0]["text"] == "第一章测试正文内容"


@pytest.mark.anyio
async def test_get_novel_source_fallback_full_text(tmp_path, monkeypatch):
    full_file = tmp_path / "00-原著全文.txt"
    full_file.write_text("第1章 风起\n这是第一章的正文。\n第2章 云涌\n这是第二章的正文。", encoding="utf-8")

    monkeypatch.setattr("server.routers.novel.get_active_project_dir", lambda p=None: str(tmp_path))

    # 查询单章
    res = await get_novel_source(project=str(tmp_path), chapter=1)
    assert res["ok"] is True
    assert res["chapter"] == 1
    assert len(res["chapters"]) == 1
    assert res["chapters"][0]["no"] == 1
    assert "第一章的正文" in res["chapters"][0]["text"]

    # 查询全书
    res_all = await get_novel_source(project=str(tmp_path))
    assert res_all["ok"] is True
    assert res_all["total_chapters"] == 2
    assert len(res_all["chapters"]) == 2


@pytest.mark.anyio
async def test_get_novel_source_missing_chapter_never_falls_back_to_full_text(tmp_path, monkeypatch):
    """章号不存在时绝不能回退整本正文（实测会返回 19MB，页面直接卡死）。"""

    full_file = tmp_path / "00-原著全文.txt"
    full_file.write_text("第1章 风起\n第一章正文\n第2章 云涌\n第二章正文", encoding="utf-8")

    monkeypatch.setattr("server.routers.novel.get_active_project_dir", lambda p=None: str(tmp_path))

    res = await get_novel_source(project=str(tmp_path), chapter=99)
    assert res["ok"] is True
    assert res["text"] == ""
    assert res["chars"] == 0
    assert res["chapters"] == []
    assert res["notes"]


@pytest.mark.anyio
async def test_get_chapter_plan_source_with_plan(tmp_path, monkeypatch):
    full_file = tmp_path / "00-原著全文.txt"
    full_file.write_text("第1章 风起\n第一行\n第二行\n第2章 云涌\n第三行\n第四行", encoding="utf-8")
    plan_file = tmp_path / "chapter_plan.json"
    plan_file.write_text(
        json.dumps({
            "schema_version": 4,
            "plan_id": "plan-source",
            "revision": 1,
            "status": "ready",
            "planning_method": "chapter_direct",
            "source_hash": "stub-hash",
            "chapters": [{"chapter": 1, "chapter_id": "CH-001", "title": "风起"}],
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    monkeypatch.setattr("server.routers.novel.get_active_project_dir", lambda p=None: str(tmp_path))

    res = await get_chapter_plan_source(project=str(tmp_path), chapter=1)
    assert res["ok"] is True
    assert res["chapter"] == 1
    assert "第一行" in res["text"] or "第二行" in res["text"]
