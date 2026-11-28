# -*- coding: utf-8 -*-
"""tests/test_script_source_map.py — 剧本↔原文段落映射：锚点口径、跨段定位、端点契约。"""
import os
import sys

from fastapi.testclient import TestClient

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from server.app import create_app  # noqa: E402
from studio_core import script_source_map  # noqa: E402


# ─────────────────────────── 段落口径（与前端镜像副本同一组用例）───────────────────────────

SOURCE_TEXT = (
    "第1章 他是个疯子\n"
    "\n"
    "　　玄天宗，杂役峰，紫竹林。\n"
    "\n"
    "　　天刚破晓，清晨朦胧的雾气笼罩着连绵山川。\n"
    "\n"
    "　　“一个月！”\n"
    "\n"
    "　　“只剩一个月！”\n"
    "\n"
    "　　若一月内不能突破炼气四重，就会被逐出宗门。\n"
    "\n"
    "　　到那时，我今生今世都难替村长和大家报仇！\n"
)

SCRIPT_TEXT = (
    "## 第 1 章 · 测试\n"
    "\n"
    "【场景】紫竹林 · 晨 · 外\n"
    "【动作】少年挥剑。\n"
    "叶飞：一个月！只剩一个月！\n"
    "叶飞：若一月内不能突破炼气四重，就会被逐出宗门！\n"
    "\n"
    "【场景】地窖 · 夜 · 内\n"
    "【动作】他跪在功德碑前。\n"
    "叶飞：到那时，我今生今世都难替村长和大家报仇！\n"
)


def test_split_paragraphs_strips_heading_and_keeps_indent():
    paras = script_source_map.split_paragraphs(SOURCE_TEXT)
    assert len(paras) == 6
    assert paras[0] == "　　玄天宗，杂役峰，紫竹林。"      # 全角缩进原样保留
    assert paras[3] == "　　“只剩一个月！”"
    assert all(p.strip() for p in paras)                 # 空白行不是段落


def test_split_paragraphs_empty_and_headingless():
    assert script_source_map.split_paragraphs("") == []
    assert script_source_map.split_paragraphs("　　\n\n\n") == []
    assert len(script_source_map.split_paragraphs("　　直接正文，没有章头。")) == 1


def test_parse_script_scenes_numbers_like_frontend():
    scenes = script_source_map.parse_script_scenes(SCRIPT_TEXT)
    assert [s["scene_no"] for s in scenes] == [1, 2]
    assert scenes[0]["scene_name"] == "紫竹林 · 晨 · 外"
    assert scenes[0]["dialogues"] == [
        "一个月！只剩一个月！",
        "若一月内不能突破炼气四重，就会被逐出宗门！",
    ]
    assert scenes[1]["dialogues"] == ["到那时，我今生今世都难替村长和大家报仇！"]


# ─────────────────────────── 锚点口径 ───────────────────────────

MANIFEST = {
    "episode": 1,
    "chapter": 1,
    "source_file": "chapters/ch-001.txt",
    "scenes": [{"script_scene": "紫竹林 · 晨 · 外"}],
    "dialogue": [
        {
            "speaker": "叶飞",
            "line": "一个月！只剩一个月！",
            "mode": "split",
            "source_type": "dialogue",
            "source_quote": "一个月！”\n\n　　“只剩一个月！",   # 跨段 quote（真实清单形态）
        },
        {
            "speaker": "叶飞",
            "line": "若一月内不能突破炼气四重，就会被逐出宗门！",
            "mode": "narration_to_dialogue",
            "source_type": "narration",
            "source_quote": "若一月内不能突破炼气四重，就会被逐出宗门。",
        },
        {
            # 转述：原文里逐字找不到 → 如实丢弃，不猜
            "speaker": "叶飞",
            "line": "师父说得对啊。",
            "mode": "paraphrase",
            "source_type": "dialogue",
            "source_quote": "师父意味深长地点了点头。",
        },
    ],
    "facts": [
        {
            "id": "F1",
            "type": "event",
            "text": "紫竹林挥剑",
            "source_quote": "玄天宗，杂役峰，紫竹林。",
            "shots": [1],
        },
        {
            # 区间与任何已映射场景无重叠 → 丢弃
            "id": "F2",
            "type": "setting",
            "text": "杂役峰清晨",
            "source_quote": "天刚破晓，清晨朦胧的雾气笼罩着连绵山川。",
            "shots": [1],
        },
    ],
    "additions": [],
    "omissions": [],
}


def test_manifest_anchors_build_scene_spans():
    result = script_source_map.build_source_map(SOURCE_TEXT, SCRIPT_TEXT, MANIFEST)
    assert result["schema_version"] == 1
    assert result["paragraphs_count"] == 6
    assert result["manifest_found"] is True
    assert result["manifest_filled"] is True
    assert result["total_scenes"] == 2

    s1, s2 = result["scenes"]
    # 场 1 两条台词：跨段 quote 落段落 2-3，narration 转台词 quote 落段落 4
    assert s1["mapped"] is True and s1["para_start"] == 2 and s1["para_end"] == 4
    assert s1["anchors"][0]["kind"] == "fidelity_dialogue"
    assert s1["anchors"][0]["para"] == 2 and s1["anchors"][0]["para_end"] == 3
    # 两条事实 quote（段落 0/1）与场 1 区间(2-4)无重叠 → 都不归场 1；场 1 区间不被拉偏
    assert all(a["kind"] != "fidelity_fact" for a in s1["anchors"])
    # 场 2 的台词没有清单条目：verbatim 兜底落段落 5
    assert s2["mapped"] is True and s2["para_start"] == 5 and s2["para_end"] == 5

    assert result["mapped_scenes"] == 2
    assert result["stats"]["skipped_quotes"] == 1        # 转述出处
    assert result["stats"]["unbound_facts"] == 2         # 区间外事实（两条）


def test_verbatim_fallback_without_manifest():
    result = script_source_map.build_source_map(SOURCE_TEXT, SCRIPT_TEXT, None)
    assert result["manifest_found"] is False
    # 场 1 台词「一个月！只剩一个月！」跨段命中段落 2-3（verbatim_line 兜底）
    s1, s2 = result["scenes"]
    assert s1["mapped"] is True and (s1["para_start"], s1["para_end"]) == (2, 3)
    assert s1["anchors"][0]["kind"] == "verbatim_line"
    assert s2["mapped"] is True and s2["para_start"] == 5


def test_todo_skeleton_manifest_degrades_honestly():
    skeleton = {
        "dialogue": [{
            "speaker": "叶飞", "line": "一个月！只剩一个月！",
            "source_quote": "{{TODO_QUOTE_1}}",
        }],
        "facts": [{"id": "F1", "source_quote": "{{TODO_FACT_QUOTE_1}}"}],
    }
    result = script_source_map.build_source_map(SOURCE_TEXT, SCRIPT_TEXT, skeleton)
    assert result["manifest_filled"] is False
    # 待填槽不算证据：场 1 走 verbatim 兜底，转述场景不变绿
    assert result["scenes"][0]["anchors"][0]["kind"] == "verbatim_line"
    assert result["stats"]["skipped_quotes"] == 0


def test_paraphrased_scene_stays_unmapped():
    script = (
        "【场景】大厅 · 日 · 内\n"
        "叶飞：师父所言极是，弟子铭记于心。\n"
    )
    result = script_source_map.build_source_map(SOURCE_TEXT, script, None)
    assert result["total_scenes"] == 1
    assert result["scenes"][0]["mapped"] is False        # 转述没有逐字锚点，不猜
    assert result["mapped_scenes"] == 0


def test_short_quote_is_not_located():
    script = "【场景】大厅 · 日 · 内\n叶飞：滚！\n"
    manifest = {"dialogue": [{"line": "滚！", "source_quote": "滚！"}]}
    result = script_source_map.build_source_map(SOURCE_TEXT, script, manifest)
    # 归一化后不足 MIN_QUOTE=6：既不定位也不计为 skipped
    assert result["scenes"][0]["mapped"] is False
    assert result["stats"]["short_quotes"] == 1


# ─────────────────────────── 端点契约 ───────────────────────────

def _project(tmp_path):
    root = tmp_path / "drama"
    (root / "chapters").mkdir(parents=True)
    (root / "scripts").mkdir()
    (root / "fidelity").mkdir()
    (root / "chapters" / "ch-001.txt").write_text(SOURCE_TEXT, encoding="utf-8")
    (root / "scripts" / "ch-001.md").write_text(SCRIPT_TEXT, encoding="utf-8")
    import json
    (root / "fidelity" / "ch-001.json").write_text(
        json.dumps(MANIFEST, ensure_ascii=False), encoding="utf-8")
    return str(root)


def test_source_map_endpoint_contract(tmp_path):
    client = TestClient(create_app())
    res = client.get("/api/script/source-map", params={"project": _project(tmp_path), "ep": 1})
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True and body["chapter"] == 1
    assert body["has_source"] is True and body["has_script"] is True
    assert body["paragraphs_count"] == 6
    assert body["mapped_scenes"] == 2 and body["total_scenes"] == 2
    assert body["scenes"][0]["para_start"] == 2


def test_source_map_endpoint_missing_files_is_honest(tmp_path):
    root = tmp_path / "empty"
    root.mkdir()
    client = TestClient(create_app())
    res = client.get("/api/script/source-map", params={"project": str(root), "ep": 7})
    assert res.status_code == 200
    body = res.json()
    assert body["has_source"] is False and body["has_script"] is False
    assert body["paragraphs_count"] == 0 and body["total_scenes"] == 0
    assert "无法建立段落映射" in body["message"]
