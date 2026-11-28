# -*- coding: utf-8 -*-
"""章计划构建（契约 `C-CHAPTER-PLAN@1` / `C-STORE@1`）的验收测试。

三块被测行为：
1. `chapter_index` / `source_hash`：按章节目录切分原文，编号恒等式
   （章号 N ↔ 条目 chapter==N ↔ ch-NNN 文件）的地基语义不变；
2. `build_fallback_plan` / `build_chapter_plan` / `plan_state_changes` /
   `normalize_state_changes`：每章一条直出，schema_version=4，顶层结构
   完全对齐 C-STORE@1（无 episodes/episode_count/target_seconds 旧字段）；
3. `migrate_legacy_plan`：旧 ep 结构 → chapters 结构——同章多集取最小集号
   条目的要素、chapter_id 按章号重排为 CH-%03d、无 source_spans 的旧集按
   条目 chapter 字段归组。

末段为 routers 侧验收（C-API@1）：`/api/chapter-plan` 读取端点族、
`compute_or_load_chapter_plan` 读 chapter_plan.json 且缺失走 build_fallback_plan、
旧 `/api/episode-plan*` 路径返回 404。router 测试只读写 `tmp_path`。
"""

import asyncio
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from studio_core import chapter_plan  # noqa: E402

# 三章 8 行：第 1 章 4 行、第 2 章 2 行、第 3 章 2 行。
SOURCE = (
    "第一章 祠堂\n"
    "叶飞走进祠堂。\n"
    "对手挡住他。\n"
    "证据落在石阶上。\n"
    "第二章 石阶\n"
    "他蹲下拾起证据。\n"
    "第三章 密信\n"
    "密信上写着一个名字。\n"
)


def _model_chapter(num, **overrides):
    """一章的要素提取输出（字段与 ChapterPlanItem 对齐，chapter_id 由系统重排）。"""
    item = {
        "chapter": num,
        "title": "第 %d 章标题" % num,
        "summary": "第 %d 章剧情概述" % num,
        "entering_state": "第 %d 章进入状态" % num,
        "hook": "第 %d 章结尾钩子" % num,
        "goal": "第 %d 章主角目标" % num,
        "opposition": "第 %d 章具体阻力" % num,
        "first_strategy": "第 %d 章首次策略" % num,
        "turn": "第 %d 章反制与转折" % num,
        "state_changes": [{
            "ordinal": num,
            "change": "第 %d 章出口状态" % num,
            "evidence": "第 %d 章证据" % num,
            "hook": "第 %d 章钩子" % num,
        }],
    }
    item.update(overrides)
    return item


def _legacy_episode(ep, **overrides):
    """一条旧计划条目：契约字段齐全，只有被测字段需要覆盖。"""
    item = {
        "ep": ep,
        "episode_id": "EP-%03d" % ep,
        "title": "第 %d 集标题" % ep,
        "entering_state": "第 %d 集进入状态" % ep,
        "hook": "第 %d 集集尾钩子" % ep,
        "goal": "第 %d 集主角目标" % ep,
        "opposition": "第 %d 集具体阻力" % ep,
        "first_strategy": "第 %d 集首次策略" % ep,
        "turn": "第 %d 集反制与换策" % ep,
        "source_spans": [],
    }
    item.update(overrides)
    return item


# ───────────────────────── chapter_index / source_hash ─────────────────────

def test_chapter_index_keeps_chapter_numbering():
    """语义沿用：按章节目录切分，章号连续、行数含标题行。"""
    chapters = chapter_plan.chapter_index(SOURCE)

    assert [int(row["num"]) for row in chapters] == [1, 2, 3]
    assert [int(row["line_count"]) for row in chapters] == [4, 2, 2]
    assert chapters[0]["title"] == "祠堂"


def test_chapter_index_empty_text_returns_empty():
    assert chapter_plan.chapter_index("") == []


def test_source_hash_is_deterministic_and_content_sensitive():
    first = chapter_plan.source_hash(SOURCE)
    assert first == chapter_plan.source_hash(SOURCE)
    assert first != chapter_plan.source_hash(SOURCE + "\n补一行。")


def test_source_index_keeps_chapter_rows():
    rows = chapter_plan.source_index(chapter_plan.chapter_index(SOURCE))

    assert [int(row["num"]) for row in rows] == [1, 2, 3]


# ─────────────────────── build_fallback_plan（按章直出） ────────────────────

def test_build_fallback_plan_one_entry_per_chapter():
    """每章一条直出：schema_version=4、status=ready、要素字段留空。"""
    plan = chapter_plan.build_fallback_plan(SOURCE)

    assert plan["schema_version"] == 4
    assert plan["status"] == "ready"
    assert plan["planning_method"] == "chapter_direct"
    assert plan["source_hash"] == chapter_plan.source_hash(SOURCE)
    chapters = plan["chapters"]
    assert [item["chapter"] for item in chapters] == [1, 2, 3]
    # chapter_id 按章号重排：编号恒等式 N ↔ CH-%03d。
    assert [item["chapter_id"] for item in chapters] == ["CH-001", "CH-002", "CH-003"]
    # 无 LLM 要素：提取型字段留空，字数按章统计。
    for item in chapters:
        assert item["summary"] == ""
        assert item["hook"] == ""
        assert int(item["chars"]) > 0
    # 顶层不允许再出现旧集口径字段。
    for legacy_key in ("episodes", "episode_count", "target_seconds"):
        assert legacy_key not in plan


def test_build_fallback_plan_empty_text_yields_no_chapters():
    plan = chapter_plan.build_fallback_plan("")

    assert plan["schema_version"] == 4
    assert plan["chapters"] == []


# ─────────────────────── build_chapter_plan（要素装配） ────────────────────

def test_build_chapter_plan_transposes_model_output():
    """模型按章输出的要素逐条落进 chapters，chapter_id 由系统按章号补齐。"""
    plan = chapter_plan.build_chapter_plan(
        SOURCE, {"chapters": [_model_chapter(1), _model_chapter(2), _model_chapter(3)]})

    assert plan["schema_version"] == 4
    assert plan["planning_method"] == "chapter_direct"
    assert plan["source_hash"] == chapter_plan.source_hash(SOURCE)
    chapters = plan["chapters"]
    assert [item["chapter"] for item in chapters] == [1, 2, 3]
    assert [item["chapter_id"] for item in chapters] == ["CH-001", "CH-002", "CH-003"]
    assert chapters[0]["title"] == "第 1 章标题"
    assert chapters[2]["hook"] == "第 3 章结尾钩子"
    assert chapters[1]["state_changes"][0]["change"] == "第 2 章出口状态"


def test_build_chapter_plan_renumbers_chapter_ids_by_chapter_number():
    """条目 chapter 字段是唯一编号真源：chapter_id 一律按章号重排。"""
    plan = chapter_plan.build_chapter_plan(
        SOURCE, {"chapters": [_model_chapter(1), _model_chapter(3)]})

    assert [item["chapter"] for item in plan["chapters"]] == [1, 3]
    assert [item["chapter_id"] for item in plan["chapters"]] == ["CH-001", "CH-003"]


# ──────────────────── plan_state_changes / normalize_state_changes ─────────

def test_plan_state_changes_flattens_all_chapters():
    plan = chapter_plan.build_chapter_plan(
        SOURCE, {"chapters": [_model_chapter(1), _model_chapter(2)]})

    changes = chapter_plan.plan_state_changes(plan)

    assert [row["ordinal"] for row in changes] == [1, 2]
    assert all({"change", "evidence", "hook"} <= set(row) for row in changes)


def test_normalize_state_changes_cleans_dirty_input():
    assert chapter_plan.normalize_state_changes(None) == []
    assert chapter_plan.normalize_state_changes([]) == []
    assert chapter_plan.normalize_state_changes("not-a-list") == []

    cleaned = chapter_plan.normalize_state_changes([
        {"ordinal": 1, "change": "证据到手", "evidence": "第 1 章", "hook": "名字是谁"},
        {"change": "缺 ordinal 的条目"},
        "not-a-dict",
    ])
    assert all(isinstance(row, dict) for row in cleaned)
    assert any(row.get("change") == "证据到手" for row in cleaned)


# ─────────────────────────── migrate_legacy_plan ───────────────────────────

def test_migrate_legacy_plan_groups_spans_by_chapter_and_takes_first_episode():
    """同章多集：第 1 章两集取最小集号（EP-001）的要素；chapter_id 按章号重排。"""
    legacy = {
        "schema_version": 3,
        "episodes": [
            _legacy_episode(1, title="祠堂印记", hook="名字是谁",
                            source_spans=[{"chapter": 1, "start_line": 1, "end_line": 4}]),
            _legacy_episode(2, title="石阶补记",
                            source_spans=[{"chapter": 1, "start_line": 5, "end_line": 8}]),
            _legacy_episode(3, title="密信现名",
                            source_spans=[{"chapter": 2, "start_line": 1, "end_line": 2}]),
        ],
    }

    migrated = chapter_plan.migrate_legacy_plan(legacy, SOURCE)

    assert migrated["schema_version"] == 4
    assert migrated["planning_method"] == "chapter_direct"
    chapters = migrated["chapters"]
    assert [item["chapter"] for item in chapters] == [1, 2, 3]
    # chapter_id 按**章号**重排：旧 EP-003 只覆盖第 2 章 → CH-002。
    assert [item["chapter_id"] for item in chapters] == ["CH-001", "CH-002", "CH-003"]
    # 同章两集取最小集号条目的要素：第 1 章用 EP-001 的标题，不是 EP-002 的。
    assert chapters[0]["title"] == "祠堂印记"
    assert chapters[0]["hook"] == "名字是谁"
    # 第 3 章没有任何旧集覆盖 → 要素留空。
    assert chapters[2]["summary"] == ""


def test_migrate_legacy_plan_groups_entries_without_source_spans_by_chapter_field():
    """无 source_spans 的旧集按条目 chapter 字段归组（一章一集的旧计划形态）。"""
    legacy = {
        "schema_version": 3,
        "episodes": [
            _legacy_episode(1, title="祠堂印记"),
            _legacy_episode(2, title="密信现名"),
        ],
    }
    legacy["episodes"][0]["chapter"] = 2
    legacy["episodes"][1]["chapter"] = 3

    migrated = chapter_plan.migrate_legacy_plan(legacy, SOURCE)

    chapters = {item["chapter"]: item for item in migrated["chapters"]}
    assert chapters[2]["title"] == "祠堂印记"
    assert chapters[2]["chapter_id"] == "CH-002"
    assert chapters[3]["title"] == "密信现名"


def test_clean_legacy_title_strips_episode_prefix_and_body_tail():
    """旧集标题的集号/章号前缀与正文尾巴必须洗掉，原著标题是唯一上限。"""
    assert chapter_plan.clean_legacy_title(
        "第 1 集 · 第1章 他是个疯子 玄天宗，杂役峰，紫竹林。", "他是个疯子"
    ) == "他是个疯子"
    assert chapter_plan.clean_legacy_title(
        "第 3 集 · 第3章 小试牛刀 “有人来了？", "小试牛刀"
    ) == "小试牛刀"
    # 旧标题被截断时用原著的全标题补齐。
    assert chapter_plan.clean_legacy_title(
        "第 2 集 · 第2章 古神塔！", "古神塔！古神传承！"
    ) == "古神塔！古神传承！"
    # 没有集号前缀的创作标题原样保留；「第 1 集标题」没有分隔符不算前缀。
    assert chapter_plan.clean_legacy_title("祠堂印记", "祠堂") == "祠堂印记"
    assert chapter_plan.clean_legacy_title("第 1 集标题", "") == "第 1 集标题"


def test_migrate_legacy_plan_cleans_episode_prefixed_titles():
    """迁移后的章标题不得带「第 N 集 · 第M章」或正文尾巴。"""
    legacy = {
        "schema_version": 3,
        "episodes": [
            _legacy_episode(1, title="第 1 集 · 第1章 祠堂 叶飞走进祠堂。",
                            source_spans=[{"chapter": 1}]),
            _legacy_episode(2, title="第 2 集 · 第2章 石",
                            source_spans=[{"chapter": 2}]),
            _legacy_episode(3, title="第 3 集 · 别离",
                            source_spans=[{"chapter": 3}]),
        ],
    }

    migrated = chapter_plan.migrate_legacy_plan(legacy, SOURCE)

    assert [item["title"] for item in migrated["chapters"]] == ["祠堂", "石阶", "别离"]


# ───────────────────── routers 侧验收（C-API@1） ────────────────────────────

from studio_core import prompt_rules  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from server.app import create_app  # noqa: E402
from server.routers.novel import compute_or_load_chapter_plan  # noqa: E402


def test_compute_or_load_chapter_plan_writes_fallback_plan(tmp_path):
    """缺失时按章直出兜底计划并原子落盘 chapter_plan.json；重入幂等。"""
    first = compute_or_load_chapter_plan(str(tmp_path))
    assert first["schema_version"] == 4
    assert first["status"] == "ready"
    assert [item["chapter"] for item in first["chapters"]] == []

    path = tmp_path / "chapter_plan.json"
    assert path.exists()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved == first

    again = compute_or_load_chapter_plan(str(tmp_path))
    assert again == first


def test_compute_or_load_chapter_plan_uses_existing_plan(tmp_path):
    """chapter_plan.json 已存在时直接读取，不重算兜底（幂等短路）。"""
    plan = {
        "schema_version": 4,
        "plan_id": "plan-existing",
        "revision": 1,
        "status": "ready",
        "planning_method": "chapter_direct",
        "source_hash": "stub-hash",
        "chapters": [_model_chapter(1)],
    }
    (tmp_path / "chapter_plan.json").write_text(
        json.dumps(plan, ensure_ascii=False), encoding="utf-8")

    loaded = compute_or_load_chapter_plan(str(tmp_path))

    assert loaded["plan_id"] == "plan-existing"
    assert loaded["chapters"][0]["chapter"] == 1


def _client_with_project(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "server.routers.novel.get_active_project_dir", lambda p=None: str(tmp_path))
    return TestClient(create_app())


def test_chapter_plan_endpoint_reports_exists_and_chapters(tmp_path, monkeypatch):
    """GET /api/chapter-plan：缺失时 exists=False；落盘后返回全量计划与章节列表。"""
    client = _client_with_project(tmp_path, monkeypatch)

    missing = client.get("/api/chapter-plan", params={"project": "demo"})
    assert missing.status_code == 200
    body = missing.json()
    assert body["ok"] is True
    assert body["exists"] is False
    assert body["plan"] is None
    assert body["chapters"] == []

    saved = {
        "schema_version": 4,
        "plan_id": "plan-endpoint",
        "revision": 1,
        "status": "ready",
        "planning_method": "chapter_direct",
        "source_hash": chapter_plan.source_hash(SOURCE),
        "chapters": [_model_chapter(1), _model_chapter(2), _model_chapter(3)],
    }
    (tmp_path / "chapter_plan.json").write_text(
        json.dumps(saved, ensure_ascii=False), encoding="utf-8")

    present = client.get("/api/chapter-plan", params={"project": "demo"})
    assert present.status_code == 200
    body = present.json()
    assert body["exists"] is True
    assert body["plan"]["plan_id"] == "plan-endpoint"
    assert [item["chapter"] for item in body["chapters"]] == [1, 2, 3]


def test_chapter_plan_source_endpoint_uses_chapter_param(tmp_path, monkeypatch):
    """GET /api/chapter-plan/source?chapter=N 按章号取原文（旧 ep 参数口径下线）。"""
    client = _client_with_project(tmp_path, monkeypatch)
    (tmp_path / "00-原著全文.txt").write_text(SOURCE, encoding="utf-8")

    res = client.get("/api/chapter-plan/source", params={"chapter": 2})
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert int(body.get("chapter", 0)) == 2
    assert "他蹲下拾起证据" in body.get("text", "") or "第二章" in body.get("text", "")


def test_chapter_plan_export_messages_endpoint_exists(tmp_path, monkeypatch):
    """GET /api/chapter-plan/export-messages：导出链可用且走 prompt_rules 真源。"""
    client = _client_with_project(tmp_path, monkeypatch)
    (tmp_path / "00-原著全文.txt").write_text(SOURCE, encoding="utf-8")

    res = client.get("/api/chapter-plan/export-messages")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["batches"][0]["messages"][0]["content"]


def test_legacy_plan_routes_are_gone(tmp_path, monkeypatch):
    """旧 /api/episode-plan* 与 /api/script/episodes 路径返回 404（不做重定向）。"""
    client = _client_with_project(tmp_path, monkeypatch)

    assert client.get("/api/episode-plan").status_code == 404
    assert client.get("/api/episode-plan/export-messages").status_code == 404
    assert client.get("/api/script/episodes").status_code == 404