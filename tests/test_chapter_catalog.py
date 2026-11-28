"""章节目录物化视图的契约测试。

覆盖四件事：
1. 读路径只读目录、不重写章节切片；
2. 剧本落盘后状态按 scripts 指纹增量更新，不重读原著；
3. 章条目不再产出任何「一章多集」映射字段——状态直接落在章上；
4. 计划摘要不携带大文本字段。
"""

import asyncio
import json
import os

from starlette.requests import Request
from starlette.responses import Response

from server.core import chapter_catalog
from server.routers import novel

SOURCE = """第一章 初入江湖
少年踏入青云门，山门前立着一块巨大的问仙石。

第二章 惊动四方
青云峰上风云激荡，各位长老争相收徒。

第三章 神秘古戒
深夜，少年抚摸着手指上的古朴黑戒。
"""


def _plan_chapter(num, chars=26):
    return {
        "chapter": num,
        "chapter_id": "CH-%03d" % num,
        "title": "第 %d 章" % num,
        "summary": "第 %d 章剧情概述" % num,
        "entering_state": "",
        "hook": "",
        "goal": "",
        "opposition": "",
        "first_strategy": "",
        "turn": "",
        "state_changes": [],
        "chars": chars,
    }


def _write_project(tmp_path, *, with_plan=True):
    (tmp_path / "00-原著全文.txt").write_text(SOURCE, encoding="utf-8")
    if with_plan:
        plan = {
            "schema_version": 4,
            "plan_id": "plan-test",
            "revision": 1,
            "status": "ready",
            "planning_method": "chapter_direct",
            "source_hash": "stub-hash",
            "chapters": [
                _plan_chapter(1, chars=26),
                _plan_chapter(2, chars=27),
                _plan_chapter(3, chars=24),
            ],
        }
        (tmp_path / "chapter_plan.json").write_text(
            json.dumps(plan, ensure_ascii=False), encoding="utf-8"
        )
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "ch-002.md").write_text("第 2 章正稿", encoding="utf-8")
    return tmp_path


def test_catalog_aggregates_status_and_read_is_side_effect_free(tmp_path):
    project = _write_project(tmp_path)

    catalog, fingerprint = chapter_catalog.load_catalog(str(project))
    assert catalog["stats"]["chapters_count"] == 3
    assert [c["status"] for c in catalog["chapters"]] == ["pending", "done", "pending"]
    # 编号恒等式：章条目按 num 对齐，第 2 章剧本已写 → done。
    assert catalog["chapters"][1]["num"] == 2
    assert catalog["chapters"][1]["has_script"] is True
    assert fingerprint == catalog["fingerprint"]

    catalog_file = project / ".studio" / "chapter-catalog.json"
    before = catalog_file.read_bytes()
    before_mtime = catalog_file.stat().st_mtime_ns

    # 再次读：同一指纹直接复用，不重写目录，也不动章节切片
    again, again_fp = chapter_catalog.load_catalog(str(project))
    assert again_fp == fingerprint
    assert catalog_file.read_bytes() == before
    assert catalog_file.stat().st_mtime_ns == before_mtime

    chapters_dir = project / "chapters"
    assert not chapters_dir.exists(), "读路径不得生成章节切片"


def test_catalog_chapter_entries_have_no_plan_episode_mapping(tmp_path):
    """集映射字段清零：章条目只保留章口径键，状态由章剧本存在性决定。"""
    project = _write_project(tmp_path)

    catalog, _fingerprint = chapter_catalog.load_catalog(str(project))

    expected_keys = {
        "num", "title", "chars", "line_count", "chapter", "chapters",
        "chapter_count", "chapter_source", "done_chapters", "has_script", "status",
    }
    for item in catalog["chapters"]:
        assert set(item) == expected_keys, item


def test_catalog_incremental_status_after_script_written(tmp_path):
    project = _write_project(tmp_path)
    _, old_fingerprint = chapter_catalog.load_catalog(str(project))

    # 新增第 3 章剧本：只按 scripts 指纹更新状态，原著与计划指纹不变
    (project / "scripts" / "ch-003.md").write_text("第 3 章正稿", encoding="utf-8")
    catalog, fingerprint = chapter_catalog.load_catalog(str(project))

    assert catalog["chapters"][2]["status"] == "done"
    assert catalog["chapters"][2]["has_script"] is True
    assert catalog["stats"]["done_chapters"] == 2
    assert catalog["source"] == chapter_catalog._signatures(str(project))["source"]
    assert fingerprint != old_fingerprint, "scripts 变化必须改变目录指纹"


def test_plan_summary_drops_large_fields_and_keeps_flow_fields(tmp_path):
    plan = {
        "schema_version": 4,
        "plan_id": "plan-test",
        "revision": 1,
        "status": "ready",
        "planning_method": "chapter_direct",
        "source_hash": "stub-hash",
        "chapters": [
            {
                "chapter": 1,
                "chapter_id": "CH-001",
                "title": "第 1 章",
                "summary": "剧情概述",
                "entering_state": "",
                "hook": "",
                "goal": "",
                "opposition": "",
                "first_strategy": "",
                "turn": "",
                "state_changes": [],
                "chars": 26,
                "beats": [{"summary": "x" * 500}],
                "evidence": ["y" * 500],
            }
        ],
    }
    summary = novel._plan_summary(plan)

    assert summary["plan_id"] == "plan-test"
    assert summary["summary"] is True
    assert summary["chapters"][0]["chapter"] == 1
    assert "beats" not in summary["chapters"][0]
    assert "evidence" not in summary["chapters"][0]
    assert len(json.dumps(summary, ensure_ascii=False)) < len(
        json.dumps(plan, ensure_ascii=False)
    )


def test_hub_data_omits_contents_unless_requested(tmp_path):
    (tmp_path / "00-原著全文.txt").write_text(SOURCE, encoding="utf-8")
    from server.routers import dramas

    light = dramas.build_hub_data(str(tmp_path))
    assert light["contents"] is None
    doc = next(item for item in light["docs"] if item["filename"] == "00-原著全文.txt")
    assert doc["exists"] is True

    full = dramas.build_hub_data(str(tmp_path), include_contents=True)
    assert full["contents"]["00-原著全文.txt"] == SOURCE
    assert os.path.getsize(tmp_path / "00-原著全文.txt") > 0


def test_hub_data_has_script_draft_reflects_disk(tmp_path):
    """chapter_matrix[].has_script_draft 必须如实反映盘上草稿存在性。

    前端 scriptDraftExistsOf / episodes_restored 用它判断「这一章是否写成了」：
    - 正稿 scripts/ch-NNN.md → True；
    - 只有草稿 .studio/script-drafts/ch-NNN.md → True（script_runner 落盘前的真源）；
    - 两处都没有 → False。
    """
    import json as _json

    from server.routers import dramas

    # 第 1 章只有 .studio/script-drafts 草稿；第 2 章有正式稿；第 3 章经计划登记但什么都没写
    drafts_dir = tmp_path / ".studio" / "script-drafts"
    drafts_dir.mkdir(parents=True)
    (drafts_dir / "ch-001.md").write_text("## 第 1 章 · 草稿\n", encoding="utf-8")
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "ch-002.md").write_text("## 第 2 章 · 正稿\n", encoding="utf-8")
    plan = {"chapters": [{"chapter": 1}, {"chapter": 2}, {"chapter": 3}]}
    (tmp_path / "chapter_plan.json").write_text(
        _json.dumps(plan, ensure_ascii=False), encoding="utf-8")

    hub = dramas.build_hub_data(str(tmp_path))
    matrix = {row["chapter"]: row for row in hub["chapter_matrix"]}

    assert set(matrix) == {1, 2, 3}
    assert matrix[1]["has_script_draft"] is True
    assert matrix[1]["has_script"] is False, "草稿目录不算正稿，has_script 语义不变"
    assert matrix[2]["has_script_draft"] is True
    assert matrix[2]["has_script"] is True
    assert matrix[3]["has_script_draft"] is False
    # 所有行都带该字段（前端按 row.has_script_draft === true 判定，缺字段会把写成当没写）
    assert all("has_script_draft" in row for row in hub["chapter_matrix"])


def _request(if_none_match=None):
    headers = []
    if if_none_match:
        headers.append((b"if-none-match", if_none_match.encode("utf-8")))
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/novel/chapters",
            "headers": headers,
            "query_string": b"",
        }
    )


def test_chapter_index_endpoint_sets_etag_and_answers_304(monkeypatch, tmp_path):
    project = _write_project(tmp_path)
    monkeypatch.setattr(novel, "get_active_project_dir", lambda name=None: str(project))

    response = Response()
    payload = asyncio.run(novel.get_chapter_index(_request(), response, None, None))
    assert isinstance(payload, dict)
    assert payload["chapters_count"] == 3
    etag = response.headers["etag"]
    assert etag
    assert response.headers["cache-control"] == "private, no-cache"

    not_modified = asyncio.run(
        novel.get_chapter_index(_request(etag), Response(), None, None)
    )
    assert not_modified.status_code == 304
    assert not_modified.headers["etag"] == etag
