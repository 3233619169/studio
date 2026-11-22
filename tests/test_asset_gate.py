# -*- coding: utf-8 -*-
"""C-ASSET-GATE@1 的纯函数单测：锁定门 + 未登记引用校验。

全程不写盘、不调模型、不依赖 `asset_list` 的实现——`asset_list_gate` 的清单读取
通过 ``asset_gate._load_list`` 替换成内存数据，这样 T1 的清单模块尚未落地时
本文件也能独立验证门禁逻辑（真源格式按 C-ASSET-LIST@1 (a) 的冻结形状给）。
"""

import copy
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import asset_gate  # noqa: E402
import build_assets  # noqa: E402


EMPTY_LIST = {"version": 1, "revision": 0, "locked_eps": [], "items": []}


def _list(items=None, locked_eps=None):
    data = copy.deepcopy(EMPTY_LIST)
    data["items"] = list(items or [])
    data["locked_eps"] = list(locked_eps or [])
    return data


def _item(code, kind, name, core=None, aliases=None):
    return {
        "code": code,
        "kind": kind,
        "name": name,
        "core": core if core is not None else name,
        "aliases": list(aliases or []),
        "purpose": "主角",
        "description": "",
        "first_ep": 1,
        "episodes": [1],
        "source": "manual",
        "updated_at": "2026-11-04T20:00:00",
    }


def _plan(characters=(), scenes=(), props=()):
    return {
        "characters": [{"name": n} for n in characters],
        "scenes": [{"name": n} for n in scenes],
        "props": [{"name": n} for n in props],
    }


@pytest.fixture(autouse=True)
def _no_legacy_migration(monkeypatch):
    """默认没有存量接线单可迁移；需要存量视图的用例自己再 patch 一次。"""
    monkeypatch.setattr(asset_gate, "_migrate_view",
                        lambda _project: (_list(), False, []))


# ---------------------------------------------------------------------------
# asset_list_gate：四态
# ---------------------------------------------------------------------------

def test_gate_empty_manifest_returns_409(monkeypatch):
    """状态 1：清单为空（无 items）→ 409，文案指向「资产清单」步骤。"""
    monkeypatch.setattr(asset_gate, "_load_list", lambda _project: _list())
    gate = asset_gate.asset_list_gate("/tmp/any", 1)
    assert gate == ("还没有资产清单：先到「资产清单」步骤提取一次，再出分镜", 409)


def test_gate_missing_or_broken_manifest_is_treated_as_empty(monkeypatch):
    """状态 2：文件缺失/损坏时 `load_list` 返回空清单，门不抛异常，同样 409。"""
    # C-ASSET-LIST@1 (b)：load_list 对缺失/损坏返回 empty_list()，这里模拟该返回值
    monkeypatch.setattr(asset_gate, "_load_list", lambda _project: _list())
    gate = asset_gate.asset_list_gate("/tmp/any", 3)
    assert gate is not None
    assert gate[1] == 409
    assert gate[0].startswith("还没有资产清单")


def test_gate_unlocked_episode_returns_409_with_episode_number(monkeypatch):
    """状态 3：清单非空但本集未锁定 → 409，文案点名集号与「确认锁定」。"""
    data = _list(items=[_item("CHR-001", "character", "林晚")], locked_eps=[2])
    monkeypatch.setattr(asset_gate, "_load_list", lambda _project: data)
    gate = asset_gate.asset_list_gate("/tmp/any", 1)
    assert gate == (
        "第 1 集的资产清单还没锁定：先整理清单并点「确认锁定」，再出分镜",
        409,
    )
    assert isinstance(gate, tuple) and len(gate) == 2, "形状必须为 (error, status) 二元组"


def test_gate_locked_episode_passes(monkeypatch):
    """状态 4：ep 在 locked_eps 内 → None（放行）。"""
    data = _list(items=[_item("CHR-001", "character", "林晚")], locked_eps=[1, 2])
    monkeypatch.setattr(asset_gate, "_load_list", lambda _project: data)
    assert asset_gate.asset_list_gate("/tmp/any", 1) is None
    assert asset_gate.asset_list_gate("/tmp/any", 2) is None
    # 未锁定的相邻集仍要拦：锁定是按集的，不是项目级开关
    assert asset_gate.asset_list_gate("/tmp/any", 3) is not None


def test_gate_tolerates_dirty_locked_eps_values(monkeypatch):
    """locked_eps 里混入脏值（非数字）时跳过该值，不抛异常。"""
    data = _list(items=[_item("CHR-001", "character", "林晚")], locked_eps=[1, "x"])
    monkeypatch.setattr(asset_gate, "_load_list", lambda _project: data)
    assert asset_gate.asset_list_gate("/tmp/any", 1) is None
    assert asset_gate.asset_list_gate("/tmp/any", 2) is not None


# ---------------------------------------------------------------------------
# 存量降级（R8-AC4）：清单为空但接线单有条目 → 用内存迁移视图判定，不写盘
# ---------------------------------------------------------------------------

def test_gate_legacy_wiring_view_with_locked_episode_passes(monkeypatch):
    """清单还没生成，但存量接线单里有条目、本集已有分镜（已被迁移视图锁定）→ 放行。"""
    monkeypatch.setattr(asset_gate, "_load_list", lambda _project: _list())
    monkeypatch.setattr(asset_gate, "_migrate_view", lambda _project: (
        _list(items=[_item("CHR-001", "character", "叶飞")], locked_eps=[1]), True,
        ["已从接线单迁移 1 条资产"]))
    assert asset_gate.asset_list_gate("/tmp/legacy", 1) is None


def test_gate_legacy_wiring_view_without_lock_still_409(monkeypatch):
    """存量视图里有条目但本集未锁定 → 仍按「还没锁定」拦，不因存量而放宽。"""
    monkeypatch.setattr(asset_gate, "_load_list", lambda _project: _list())
    monkeypatch.setattr(asset_gate, "_migrate_view", lambda _project: (
        _list(items=[_item("CHR-001", "character", "叶飞")]), True, []))
    gate = asset_gate.asset_list_gate("/tmp/legacy", 2)
    assert gate is not None and gate[1] == 409
    assert "第 2 集" in gate[0] and "确认锁定" in gate[0]


# ---------------------------------------------------------------------------
# registry_of
# ---------------------------------------------------------------------------

def test_registry_of_shape_and_alias_join():
    data = _list(items=[
        _item("CHR-001", "character", "林晚", aliases=["小晚", "晚晚"]),
        _item("SCN-001", "scene", "民政局门口"),
    ])
    registry = asset_gate.registry_of(data)
    assert registry == [
        {"code": "CHR-001", "kind": "character", "name": "林晚",
         "core": "林晚", "aliases": "小晚|晚晚"},
        {"code": "SCN-001", "kind": "scene", "name": "民政局门口",
         "core": "民政局门口", "aliases": ""},
    ]


def test_registry_of_fills_missing_core_and_skips_invalid_rows():
    data = {"items": [
        {"code": "CHR-001", "kind": "character", "name": "叶飞·重伤"},  # core 缺失 → 现算
        {"code": "", "kind": "character", "name": "无号"},             # 缺图号
        {"code": "CHR-002", "kind": "character", "name": ""},          # 缺名称
        {"code": "CHR-003", "kind": "creature", "name": "妖"},         # kind 不认识
        "not-a-dict",
    ]}
    registry = asset_gate.registry_of(data)
    assert len(registry) == 1
    assert registry[0]["core"] == "叶飞"


def test_registry_of_empty_or_none_is_empty():
    assert asset_gate.registry_of(None) == []
    assert asset_gate.registry_of({}) == []
    assert asset_gate.registry_of({"items": []}) == []


# ---------------------------------------------------------------------------
# asset_reference_issues：已登记放行（core / alias 全等）
# ---------------------------------------------------------------------------

def test_known_core_and_alias_pass_without_issues():
    registry = asset_gate.registry_of(_list(items=[
        _item("CHR-001", "character", "林晚", aliases=["小晚"]),
        _item("SCN-001", "scene", "民政局门口"),
        _item("PRP-001", "prop", "户口本"),
    ]))
    plan = _plan(
        characters=["林晚（哭）", "小晚"],   # 归名 / 别名都命中 CHR-001
        scenes=["民政局门口"],
        props=["户口本"],
    )
    assert asset_gate.asset_reference_issues(plan, registry) == []


def test_state_variant_core_hits_registered_base():
    """「叶飞·重伤」归一到「叶飞」：派生状态不是新人，不报未登记（R3-AC5）。"""
    registry = asset_gate.registry_of(_list(items=[
        _item("CHR-001", "character", "叶飞", core="叶飞"),
    ]))
    assert asset_gate.asset_reference_issues(_plan(characters=["叶飞·重伤"]), registry) == []


# ---------------------------------------------------------------------------
# asset_reference_issues：未登记 → 硬错误 + 建议图号
# ---------------------------------------------------------------------------

def test_unknown_character_reports_error_with_suggestion():
    registry = asset_gate.registry_of(_list(items=[
        _item("CHR-001", "character", "林晚"),
        _item("CHR-002", "character", "陆时衍"),
    ]))
    issues = asset_gate.asset_reference_issues(_plan(characters=["神秘人"]), registry)
    assert len(issues) == 1
    text = issues[0]
    assert "未登记的角色「神秘人」" in text
    assert "建议新增 CHR-003" in text
    assert "「资产清单」" in text and "分镜不会自动新增" in text


def test_no_fuzzy_match_for_longer_name():
    """「林晚月」不得被「林晚」放行——只做归一全等，不做包含匹配。"""
    registry = asset_gate.registry_of(_list(items=[
        _item("CHR-001", "character", "林晚"),
    ]))
    issues = asset_gate.asset_reference_issues(_plan(characters=["林晚月"]), registry)
    assert len(issues) == 1
    assert "「林晚月」" in issues[0]
    assert "建议新增 CHR-002" in issues[0]


def test_two_unknown_of_same_kind_get_consecutive_suggestions():
    registry = asset_gate.registry_of(_list(items=[
        _item("CHR-001", "character", "林晚"),
    ]))
    issues = asset_gate.asset_reference_issues(
        _plan(characters=["神秘人", "白衣人"]), registry)
    assert len(issues) == 2
    assert "建议新增 CHR-002" in issues[0]
    assert "建议新增 CHR-003" in issues[1]


def test_state_derived_code_occupies_number_segment():
    """`CHR-002-S1` 占 2 号段：下一条建议必须是 CHR-003，不能撞回 CHR-002。"""
    registry = asset_gate.registry_of(_list(items=[
        _item("CHR-001", "character", "林晚"),
        _item("CHR-002-S1", "character", "陆时衍", core="陆时衍"),
    ]))
    issues = asset_gate.asset_reference_issues(_plan(characters=["神秘人"]), registry)
    assert len(issues) == 1
    assert "建议新增 CHR-003" in issues[0]


def test_same_core_repeated_only_reports_once():
    registry = asset_gate.registry_of(_list(items=[
        _item("CHR-001", "character", "林晚"),
    ]))
    plan = _plan(characters=["神秘人", "神秘人（转身）", "神秘人"])
    issues = asset_gate.asset_reference_issues(plan, registry)
    assert len(issues) == 1, issues
    assert "建议新增 CHR-002" in issues[0]


def test_issue_order_is_characters_then_scenes_then_props():
    registry = asset_gate.registry_of(_list(items=[]))
    plan = _plan(
        characters=["神秘人"],
        scenes=["未登记场景"],
        props=["未登记道具"],
    )
    issues = asset_gate.asset_reference_issues(plan, registry)
    assert len(issues) == 3
    assert "未登记的角色「神秘人」" in issues[0] and "CHR-001" in issues[0]
    assert "未登记的场景「未登记场景」" in issues[1] and "SCN-001" in issues[1]
    assert "未登记的道具「未登记道具」" in issues[2] and "PRP-001" in issues[2]


def test_empty_plan_and_dirty_entries_are_safe():
    registry = asset_gate.registry_of(_list(items=[
        _item("CHR-001", "character", "林晚"),
    ]))
    assert asset_gate.asset_reference_issues({}, registry) == []
    assert asset_gate.asset_reference_issues(
        {"characters": None, "scenes": [], "props": []}, registry) == []
    assert asset_gate.asset_reference_issues(
        {"characters": [{"name": "  "}, {}, "林晚", None]}, registry) == []


def test_issue_is_plain_string_in_hard_error_channel():
    """返回类型是 List[str]：调用方直接并入 issues（硬错误通道），不是 dict/warning。"""
    registry = asset_gate.registry_of(_list(items=[]))
    issues = asset_gate.asset_reference_issues(_plan(characters=["神秘人"]), registry)
    assert issues and all(isinstance(item, str) for item in issues)

# ---------------------------------------------------------------------------
# allow_mint 收敛（C-ASSET-GATE@1 之外，但同属 T2 的「生产链路不发号」）
# ---------------------------------------------------------------------------

WIRING_MIN = """# 04-素材接线单 · 测试剧

素材形态：M1

## ① 图号台账

| 图号 | 名称 | 用途 | 状态 |
|---|---|---|---|
| CHR-001 | 林晚 | 主角 | ✅ |
"""


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        stream.write(text)


def _shots():
    return [{"lines": [("神秘人", "平", "你是谁")], "place": "客厅 · 日 · 内"}]


def test_run_without_mint_reports_unregistered_and_keeps_wiring(tmp_path, monkeypatch):
    """`_run(allow_mint=False)`：不发号、不写台账、不跑 auto_format，只报未登记。"""
    project = str(tmp_path)
    wiring = os.path.join(project, "04-素材接线单.md")
    _write(wiring, WIRING_MIN)
    formatted = []
    monkeypatch.setattr(build_assets, "auto_format_asset_files",
                        lambda root: formatted.append(root) or [])

    notes = build_assets._run(project, 1, _shots(), [("CHR-001", "林晚")], ["林晚"],
                              allow_mint=False)

    text = open(wiring, encoding="utf-8").read()
    assert text == WIRING_MIN, "allow_mint=False 不得改接线单"
    assert "CHR-002" not in text and "SCN-001" not in text, "不得发新号"
    assert any("神秘人" in note and "⚠" in note for note in notes), notes
    assert formatted == [], "allow_mint=False 不得跑 auto_format_asset_files"


def test_run_default_mint_preserves_legacy_behavior(tmp_path, monkeypatch):
    """默认 `allow_mint=True`：既有「发号 + 写台账」行为一字不改（自检/旧调用方依赖）。"""
    project = str(tmp_path)
    wiring = os.path.join(project, "04-素材接线单.md")
    _write(wiring, WIRING_MIN)
    formatted = []
    monkeypatch.setattr(build_assets, "auto_format_asset_files",
                        lambda root: formatted.append(root) or [])

    notes = build_assets._run(project, 1, _shots(), [("CHR-001", "林晚")], ["林晚"])

    text = open(wiring, encoding="utf-8").read()
    assert "| CHR-002 | 神秘人 |" in text
    assert any("＋ CHR-002" in note for note in notes), notes
    assert formatted == [project], "默认 True 必须保留 auto_format 调用"

# ---------------------------------------------------------------------------
# 与 T1 清单模块的真实联调（不 monkeypatch load_list）
# ---------------------------------------------------------------------------

def test_gate_reads_real_manifest_file_and_matches_next_code(tmp_path):
    """直接读 `assets/.asset_list.json`：门能落地，建议图号与 `asset_list.next_code` 同口径。"""
    import asset_list

    data = _list(items=[_item("CHR-001", "character", "林晚")], locked_eps=[1])
    manifest = os.path.join(str(tmp_path), "assets", ".asset_list.json")
    _write(manifest, json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    assert asset_gate.asset_list_gate(str(tmp_path), 1) is None
    blocked = asset_gate.asset_list_gate(str(tmp_path), 2)
    assert blocked is not None and blocked[1] == 409

    registry = asset_gate.registry_of(asset_list.load_list(str(tmp_path)))
    issues = asset_gate.asset_reference_issues(_plan(characters=["神秘人"]), registry)
    assert len(issues) == 1
    assert asset_list.next_code(data, "character") in issues[0], issues[0]
