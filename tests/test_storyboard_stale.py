# -*- coding: utf-8 -*-
"""P2：资产变更影响面 + 分镜失效标记（`asset_list.change_impact` / `stale_view`）。

覆盖三件事：
1. 只有「本集可见内容真变了、且本集已有分镜」才落失效标记；幂等合并（只追加出场集）不落；
2. 失效标记落 `.studio/storyboard-stale.json`，`stale_view` 只回磁盘上仍有分镜的集；
3. `referenced_eps` 新字段与旧字段 `locked_eps` 的读写兼容（P3 改义）。

全程只碰 ``tmp_path``，零模型调用、不 import `studio_server`。
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import asset_list  # noqa: E402


def _item(code="CHR-001", name="叶飞", description="清瘦", episodes=(1,),
          first_ep=1, **extra):
    row = {"code": code, "kind": "character", "name": name,
           "description": description, "episodes": list(episodes),
           "first_ep": first_ep, "purpose": "主角"}
    row.update(extra)
    return row


def _list(*items, referenced_eps=()):
    return {"version": 1, "revision": 0,
            "referenced_eps": list(referenced_eps), "items": list(items)}


def _write_storyboard(project, ep, shot_count):
    """写一份最小骨架：镜头在 `_context.segments[].shots[]`（真实产物同构）。"""
    path = os.path.join(str(project), "model", "ep-%03d.json" % ep)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    model = {"_meta": {"ep": ep},
             "_context": {"segments": [{"shots": [{"id": "s%d" % i}
                                                  for i in range(shot_count)]}]}}
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(model, handle, ensure_ascii=False)


def _write_raw_list(project, payload):
    path = os.path.join(str(project), "assets", ".asset_list.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False)


def _stale_file(project):
    return os.path.join(str(project), ".studio", "storyboard-stale.json")


# ---------------------------------------------------------------------------
# 影响面
# ---------------------------------------------------------------------------

def test_ep_signature_ignores_idempotent_episode_append(tmp_path):
    """同 core 只追加出场集（重复提取的幂等路径）不得算作内容变更。"""
    before = _list(_item(episodes=(1,)))
    after = _list(_item(episodes=(1, 2)))
    assert asset_list.ep_signature(before, 1) == asset_list.ep_signature(after, 1)


def test_change_impact_returns_none_for_idempotent_change(tmp_path):
    sig = asset_list.ep_signature(_list(_item()), 1)
    _write_storyboard(tmp_path, 1, 3)
    assert asset_list.change_impact(str(tmp_path), 1, sig, sig, 1) is None
    assert not os.path.isfile(_stale_file(tmp_path))


def test_change_impact_returns_none_without_storyboard(tmp_path):
    before = _list(_item(description="清瘦"))
    after = _list(_item(description="瘦削"))
    assert asset_list.change_impact(
        str(tmp_path), 1,
        asset_list.ep_signature(before, 1),
        asset_list.ep_signature(after, 1), 2) is None
    assert not os.path.isfile(_stale_file(tmp_path)), "没有分镜就没有影响面，不落标记"


def test_change_impact_marks_stale_then_clear(tmp_path):
    _write_storyboard(tmp_path, 1, 3)
    before = _list(_item(description="清瘦"))
    after = _list(_item(description="瘦削"))

    impact = asset_list.change_impact(
        str(tmp_path), 1,
        asset_list.ep_signature(before, 1),
        asset_list.ep_signature(after, 1), 4)

    assert impact == {"has_storyboard": True, "shots": 3, "stale": True,
                      "asset_revision": 4, "reason": "assets_changed"}
    assert asset_list.stale_view(str(tmp_path)) == {
        "1": {"shots": 3, "reason": "assets_changed",
              "asset_revision": 4,
              "marked_at": asset_list.load_stale(str(tmp_path))[1]["marked_at"]}}

    # 重出分镜后清标记（幂等：第二次返回 False）
    assert asset_list.clear_stale(str(tmp_path), 1) is True
    assert asset_list.clear_stale(str(tmp_path), 1) is False
    assert asset_list.stale_view(str(tmp_path)) == {}


def test_stale_view_drops_episodes_whose_storyboard_is_gone(tmp_path):
    """名单与磁盘脱节时以磁盘为准：骨架被删掉的集不出现在视图里。"""
    _write_storyboard(tmp_path, 1, 2)
    _write_storyboard(tmp_path, 2, 5)
    before = _list(_item(episodes=(1, 2), description="清瘦"))
    after = _list(_item(episodes=(1, 2), description="瘦削"))
    for ep in (1, 2):
        asset_list.change_impact(
            str(tmp_path), ep,
            asset_list.ep_signature(before, ep),
            asset_list.ep_signature(after, ep), 3)
    assert sorted(asset_list.stale_view(str(tmp_path))) == ["1", "2"]

    os.remove(os.path.join(str(tmp_path), "model", "ep-002.json"))
    assert sorted(asset_list.stale_view(str(tmp_path))) == ["1"]


def test_mark_stale_keeps_marked_at_when_impact_is_same(tmp_path):
    _write_storyboard(tmp_path, 1, 2)
    first = asset_list.mark_stale(str(tmp_path), 1, 3)
    second = asset_list.mark_stale(str(tmp_path), 1, 3)
    assert first["marked_at"] == second["marked_at"]


# ---------------------------------------------------------------------------
# 引用锚点（P3：referenced_eps 新字段 + 旧 locked_eps 只读兼容）
# ---------------------------------------------------------------------------

def test_referenced_eps_reads_legacy_field(tmp_path):
    _write_raw_list(tmp_path, {"version": 1, "revision": 6,
                               "locked_eps": [1], "items": [_item()]})
    data = asset_list.load_list(str(tmp_path))
    assert asset_list.referenced_eps(data) == [1]
    assert asset_list.is_referenced(data, 1) is True
    assert asset_list.is_referenced(data, "2") is False


def test_save_list_migrates_legacy_field_and_drops_it(tmp_path):
    _write_raw_list(tmp_path, {"version": 1, "revision": 6,
                               "locked_eps": [1], "items": [_item()]})
    data = asset_list.load_list(str(tmp_path))
    asset_list.save_list(str(tmp_path), data)
    with open(os.path.join(str(tmp_path), "assets", ".asset_list.json"),
              "r", encoding="utf-8") as handle:
        saved = json.load(handle)
    assert saved["referenced_eps"] == [1]
    assert "locked_eps" not in saved


def test_mark_and_unmark_referenced_are_idempotent(tmp_path):
    _write_raw_list(tmp_path, {"version": 1, "revision": 0,
                               "referenced_eps": [], "items": [_item()]})
    assert asset_list.mark_referenced(str(tmp_path), 2) is True
    assert asset_list.mark_referenced(str(tmp_path), 2) is False
    assert asset_list.referenced_eps(
        asset_list.load_list(str(tmp_path))) == [2]

    assert asset_list.unmark_referenced(str(tmp_path), 2) is True
    assert asset_list.unmark_referenced(str(tmp_path), 2) is False
    assert asset_list.referenced_eps(
        asset_list.load_list(str(tmp_path))) == []


def test_referenced_eps_tolerates_dirty_values(tmp_path):
    _write_raw_list(tmp_path, {"version": 1, "revision": 0,
                               "referenced_eps": [1, "x", 0, -3, "2"],
                               "items": [_item()]})
    assert asset_list.referenced_eps(
        asset_list.load_list(str(tmp_path))) == [1, 2]
