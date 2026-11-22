# -*- coding: utf-8 -*-
"""`/api/novel/parse-chapters` 响应契约回归（2026-11-21 事故）。

事故：路由把 `detect_chapters` 的三元组整体传给 `build_chapters`，
TypeError 被 `except: pass` 吞掉后落到单章兜底；响应又缺前端
ChapterParseResponse 契约字段（chapters_count / total_chars /
recommended_chapter / chapters[].num），刷新后页面把已导入原著判成
「未导入」——上传的小说一刷新就「消失」。

判据：与 scripts/novel_index.py 同一真源对账（同一文本上现算），
不手写章节边界期望。
"""

import asyncio
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from server.routers.novel import parse_chapters  # noqa: E402

ROUTE_PAYLOAD_FIELDS = ("ok", "chapters_count", "total_chars", "recommended_chapter", "chapters")
CHAPTER_ITEM_FIELDS = ("num", "title", "chars")


def _write_source(project, text):
    with open(os.path.join(str(project), "00-原著全文.txt"), "w", encoding="utf-8", newline="") as f:
        f.write(text)


def _parse(project):
    return asyncio.run(parse_chapters({"project": str(project)}))


def _multi_chapter_text(count=5):
    lines = []
    for i in range(1, count + 1):
        lines.append("第%d章 试炼之门%d" % (i, i))
        lines.append("这是第%d章的正文内容，用来验证章节切分与响应契约。" % i)
        lines.append("")
    return "\n".join(lines)


def test_parse_chapters_detects_chapters_and_matches_frontend_contract(tmp_path):
    _write_source(tmp_path, _multi_chapter_text(5))

    payload = _parse(tmp_path)

    for key in ROUTE_PAYLOAD_FIELDS:
        assert key in payload, "响应体缺契约字段：%s" % key
    assert payload["ok"] is True
    assert payload["chapters_count"] == 5
    assert payload["count"] == payload["chapters_count"]  # 兼容旧字段不缺席
    assert payload["total_chars"] > 0
    assert payload["recommended_chapter"] == 1

    nums = [c["num"] for c in payload["chapters"]]
    assert nums == [1, 2, 3, 4, 5]
    for item in payload["chapters"]:
        for key in CHAPTER_ITEM_FIELDS:
            assert key in item, "章节项缺字段：%s" % key
        assert item["chars"] > 0
    # build_chapters 的 title 是去掉章号后的标题（与 novel_index CLI 同口径）
    assert payload["chapters"][0]["title"] == "试炼之门1"

    # 章节文件与响应的 num 同源：chapters/ch-001.txt 起连续落盘
    chapters_dir = os.path.join(str(tmp_path), "chapters")
    for n in nums:
        assert os.path.isfile(os.path.join(chapters_dir, "ch-%03d.txt" % n)), "缺 ch-%03d.txt" % n
    index_md = os.path.join(str(tmp_path), "00-原著章节.md")
    assert os.path.isfile(index_md)


def test_parse_chapters_fallback_single_chapter_still_matches_contract(tmp_path):
    _write_source(tmp_path, "没有任何章节标题的一段正文，应当落到单章兜底而不是报错。")

    payload = _parse(tmp_path)

    assert payload["ok"] is True
    assert payload["chapters_count"] == 1
    assert payload["recommended_chapter"] == 1
    assert payload["chapters"][0]["num"] == 1
    assert payload["total_chars"] > 0
    assert os.path.isfile(os.path.join(str(tmp_path), "chapters", "ch-001.txt"))


def test_parse_chapters_missing_source_raises_404(tmp_path):
    import fastapi

    with pytest.raises(fastapi.HTTPException) as exc_info:
        asyncio.run(parse_chapters({"project": str(tmp_path)}))
    assert exc_info.value.status_code == 404
