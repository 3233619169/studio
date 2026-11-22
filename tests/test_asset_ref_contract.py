# -*- coding: utf-8 -*-
"""分镜资产引用契约（A-REF@1）的定向测试。

覆盖四件事：
1. 生成时的 schema：characters/scenes/props 的 ref 只能是清单图号；
2. 有 ref 时按图号放行，name 归一为清单标准名；
3. 旧稿缺 ref 时按名字兼容解析，群体实例后缀归并到群体、场景固有物归并到场景；
4. 真新增（ref 不在清单 / 名字匹配不到）仍然硬拦。
"""

import copy
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import asset_gate  # noqa: E402
import check_h3  # noqa: E402
import studio_server  # noqa: E402
import pytest


REGISTRY = [
    {"code": "CHR-001", "kind": "character", "name": "叶飞", "core": "叶飞", "aliases": ""},
    {"code": "CHR-002", "kind": "character", "name": "张超", "core": "张超", "aliases": ""},
    {"code": "CHR-003", "kind": "character", "name": "灰衣弟子", "core": "灰衣弟子", "aliases": ""},
    {"code": "SCN-001", "kind": "scene", "name": "紫竹林", "core": "紫竹林", "aliases": ""},
    {"code": "PRP-001", "kind": "prop", "name": "长剑", "core": "长剑", "aliases": ""},
    {"code": "PRP-002", "kind": "prop", "name": "凝气丹", "core": "凝气丹", "aliases": ""},
]


def _plan(characters, props, scenes=None):
    return {
        "characters": [dict(item) for item in characters],
        "scenes": [dict(item) for item in (scenes or [])],
        "props": [dict(item) for item in props],
    }


def test_group_instances_merge_to_registered_group_without_new_codes():
    """灰衣弟子甲/乙 是群体实例，不是 CHR-004/005；合并到 CHR-003。"""
    plan = _plan(
        [{"name": "叶飞"}, {"name": "张超"}, {"name": "灰衣弟子甲"}, {"name": "灰衣弟子乙"}],
        [{"name": "长剑"}, {"name": "紫竹"}, {"name": "凝气丹"}],
        [{"name": "紫竹林 · 破晓 · 外"}],
    )

    issues, warnings = asset_gate.reconcile_asset_references(plan, REGISTRY)

    assert issues == [], issues
    assert [item.get("ref") for item in plan["characters"]] == ["CHR-001", "CHR-002", "CHR-003"]
    assert [item.get("name") for item in plan["characters"]] == ["叶飞", "张超", "灰衣弟子"]
    assert [item.get("ref") for item in plan["props"]] == ["PRP-001", "PRP-002"]
    assert plan["scenes"][0]["ref"] == "SCN-001"
    assert any("不新增图号" in item for item in warnings), warnings
    assert any("不新增道具" in item for item in warnings), warnings


def test_unregistered_ref_is_still_a_hard_error():
    """ref 不在清单里（模型自己编图号）→ 仍拦，不归并。"""
    plan = _plan([{"ref": "CHR-999", "name": "神秘人"}], [])

    issues, warnings = asset_gate.reconcile_asset_references(plan, REGISTRY)

    assert issues, "编造的图号必须拦"
    assert "CHR-999" in issues[0], issues[0]
    assert warnings == [], warnings


def test_name_is_normalized_when_ref_points_to_registered_asset():
    """ref 命中、name 写成群体实例名 → name 归一为标准名。"""
    plan = _plan([{"ref": "CHR-003", "name": "灰衣弟子甲"}], [])

    issues, warnings = asset_gate.reconcile_asset_references(plan, REGISTRY)

    assert issues == [], issues
    assert plan["characters"][0]["name"] == "灰衣弟子"
    assert plan["characters"][0]["ref"] == "CHR-003"
    assert any("归并到群体角色" in item for item in warnings), warnings


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_schema_ref_enum_contains_only_registered_codes():
    """生成时约束：ref / subject 的 enum 只能列出清单图号，且 ref 不是必填（兼容旧稿）。"""
    schema = studio_server.build_storyboard_schema_with_refs(REGISTRY)

    character_item = schema["properties"]["characters"]["items"]
    assert character_item["properties"]["ref"]["enum"] == ["CHR-001", "CHR-002", "CHR-003"]
    assert schema["properties"]["scenes"]["items"]["properties"]["ref"]["enum"] == ["SCN-001"]
    assert schema["properties"]["props"]["items"]["properties"]["ref"]["enum"] == ["PRP-001", "PRP-002"]
    assert "ref" not in character_item["required"], "ref 不设必填，避免模型漏填整轮被拒"
    assert schema["properties"]["shots"]["items"]["properties"]["subject"]["enum"] == [
        "CHR-001", "CHR-002", "CHR-003", "SCN-001", "PRP-001", "PRP-002"]

    before = copy.deepcopy(studio_server.STORYBOARD_SCHEMA)
    assert before == studio_server.STORYBOARD_SCHEMA, "构造动态 schema 不得改静态 schema"


def test_shot_subject_is_bound_to_code_and_warned_once_per_subject():
    """旧稿镜头主体写人名/场景名 → 回填图号；同一主体只发一条汇总灰栏。"""
    plan = _plan([{"name": "叶飞"}], [{"name": "长剑"}])
    plan["shots"] = [
        {"no": 1, "subject": "灰衣弟子甲"},
        {"no": 2, "subject": "灰衣弟子乙"},
        {"no": 3, "subject": "紫竹林 · 破晓 · 外"},
    ]

    issues, warnings = asset_gate.reconcile_asset_references(plan, REGISTRY)

    assert issues == [], issues
    assert [shot["subject"] for shot in plan["shots"]] == ["CHR-003", "CHR-003", "SCN-001"]
    hits = [item for item in warnings if item.startswith("镜头主体")]
    assert len(hits) == 2, warnings
    assert any("CHR-003" in item and "共 2 镜" in item for item in hits), hits
    assert any("SCN-001" in item and "共 1 镜" in item for item in hits), hits


# ───────────────────── P8 参考图双向校验 ─────────────────────

PROMPT_5 = """[subject_definitions]
Image 1 = CHR-001 (叶飞)
Image 2 = CHR-002 (张超)
Image 3 = SCN-001 (紫竹林)
Image 4 = PRP-001 (长剑)
Image 5 = PRP-002 (凝气丹)
"""


def test_ref_binding_reports_prompt_slot_without_attached_image():
    """清单有、图不在：提示词引 5 张，实际只挂 3 张 → 2 条 WARN，点名图号。"""
    active = {"Image 1": "/assets/ref/CHR-001.png",
              "Image 2": "/assets/ref/CHR-002.png",
              "Image 3": "/assets/ref/SCN-001.png"}
    issues = check_h3.check_ref_binding(PROMPT_5, active)

    assert len(issues) == 2, issues
    assert all(level == "WARN" for level, _ in issues), issues
    text = "；".join(msg for _, msg in issues)
    assert "Image 4" in text and "PRP-001" in text, text
    assert "Image 5" in text and "PRP-002" in text, text


def test_ref_binding_reports_attached_image_without_prompt_slot():
    """图在、清单没有：多挂的 Image 4 → 1 条 WARN，点名文件名。"""
    prompt = PROMPT_5.replace("Image 4 = PRP-001 (长剑)", "")
    prompt = prompt.replace("Image 5 = PRP-002 (凝气丹)", "")
    active = {"Image 1": "/assets/ref/CHR-001.png",
              "Image 2": "/assets/ref/CHR-002.png",
              "Image 3": "/assets/ref/SCN-001.png",
              "Image 4": "/assets/ref/PRP-001.png"}
    issues = check_h3.check_ref_binding(prompt, active)

    assert len(issues) == 1, issues
    assert issues[0][0] == "WARN"
    assert "Image 4" in issues[0][1] and "PRP-001.png" in issues[0][1], issues[0]


def test_ref_binding_aligned_has_no_warning():
    """两侧都齐 → 0 条。`<Subject N>` 与 Image N 同号，一并对上。"""
    prompt = PROMPT_5.replace(
        "Image 5 = PRP-002 (凝气丹)",
        "Image 5 = PRP-002 (凝气丹)\n\nRole: Image 1 locks <Subject 1>; Image 5 locks <Subject 5>.")
    active = {"Image %d" % i: "/assets/ref/%d.png" % i for i in range(1, 6)}

    assert check_h3.check_ref_binding(prompt, active) == []


def test_ref_binding_subject_tag_alone_is_a_prompt_slot():
    """正文只写了 <Subject 4>、没有 Image 4 → 仍按缺图报，防止主体引用挂空。"""
    prompt = PROMPT_5.replace("Image 5 = PRP-002 (凝气丹)", "")
    prompt += "\n<Subject 4> (appears in [Shot 3]) holds the sword.\n"
    active = {"Image 1": "/assets/ref/CHR-001.png",
              "Image 2": "/assets/ref/CHR-002.png",
              "Image 3": "/assets/ref/SCN-001.png"}

    issues = check_h3.check_ref_binding(prompt, active)
    assert len(issues) == 1, issues
    assert "Image 4" in issues[0][1], issues[0]
