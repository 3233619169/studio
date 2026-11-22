# -*- coding: utf-8 -*-
"""P1 资产门禁三计数：matched / parsed_rows / skipped_rows 的观测口径。

只验观测字段，不验判定：每条用例都同时比对 issues / warnings，
确保加计数前后门禁结论逐字相同。
"""

import copy
import json
import os
import sys
import tempfile
import shutil

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import asset_gate  # noqa: E402
import asset_list  # noqa: E402


def _item(code, kind, name):
    return {"code": code, "kind": kind, "name": name,
            "first_ep": 1, "episodes": [1], "source": "manual"}


@pytest.fixture
def project():
    root = tempfile.mkdtemp(prefix="p1-asset-stats-", dir=ROOT)
    path = os.path.join(root, "drama")
    os.makedirs(os.path.join(path, "assets"))
    try:
        yield path
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _write_list(project, items):
    with open(os.path.join(project, "assets", ".asset_list.json"), "w",
              encoding="utf-8", newline="\n") as stream:
        json.dump({"version": 1, "revision": 0, "locked_eps": [], "items": items},
                  stream, ensure_ascii=False)


def _stats(project, plan):
    """与 handler 同一路径：诊断 → 计数 → 引用校验（原地填 matched/skipped）。"""
    diagnostics = asset_list.list_diagnostics(project)
    stats = asset_gate.asset_stats(diagnostics)
    registry = asset_gate.registry_of(asset_list.load_list(project))
    issues, warnings = asset_gate.reconcile_asset_references(plan, registry, stats=stats)
    return stats, issues, warnings, registry


# ---------------------------------------------------------------------------
# 反证 1：全部正常 → 全部匹配、无跳过
# ---------------------------------------------------------------------------

def test_all_matched_has_no_skip(project):
    _write_list(project, [
        _item("CHR-001", "character", "林晚"),
        _item("SCN-001", "scene", "祠堂"),
        _item("PRP-001", "prop", "铜钥匙"),
    ])
    plan = {"characters": [{"name": "林晚"}], "scenes": [{"name": "祠堂"}],
            "props": [{"name": "铜钥匙"}]}

    stats, issues, warnings, _registry = _stats(project, plan)

    assert stats["matched"] == 3 and stats["skipped"] == 0, stats
    assert stats["parsed_rows"] == 3 and stats["skipped_rows"] == 0, stats
    assert stats["registry_items"] == 3 and stats["list_state"] == "ok", stats
    assert stats["issue_codes"] == [], stats
    assert issues == [] and warnings == []


# ---------------------------------------------------------------------------
# 反证 2：文件在但解析不出条目 → parsed_rows=0、skipped_rows>0
# ---------------------------------------------------------------------------

def test_unreadable_list_reports_parsed_zero(project):
    _write_list(project, [
        {"name": "没有图号"},                                  # 缺 code
        {"code": "BAD-X", "kind": "character", "name": "坏行"},  # 图号不合法
    ])
    plan = {"characters": [{"name": "林晚"}], "scenes": [], "props": []}

    stats, issues, warnings, registry = _stats(project, plan)

    assert stats["list_state"] == "unreadable", stats
    assert stats["parsed_rows"] == 0 and stats["skipped_rows"] == 2, stats
    assert stats["issue_codes"] == ["asset.list_unreadable"], stats
    assert stats["matched"] == 0 and stats["skipped"] == 1, stats
    assert stats["skipped_names"] == ["角色「林晚」"], stats
    assert registry == []
    assert len(issues) == 1 and "资产清单里没有" in issues[0]


def test_legit_empty_list_is_distinguishable(project):
    """正常但空：结构合法、零条目 → skipped_rows=0、无 issue_codes、list_state=ok。"""
    _write_list(project, [])
    plan = {"characters": [{"name": "林晚"}], "scenes": [], "props": []}

    stats, issues, _warnings, _registry = _stats(project, plan)

    assert stats["list_state"] == "ok", stats
    assert stats["parsed_rows"] == 0 and stats["skipped_rows"] == 0, stats
    assert stats["issue_codes"] == [], stats
    assert stats["skipped"] == 1, "正常但空时引用仍然解析不到"
    assert len(issues) == 1


def test_missing_list_reports_asset_missing(project):
    plan = {"characters": [{"name": "林晚"}], "scenes": [], "props": []}

    stats, issues, _warnings, _registry = _stats(project, plan)

    assert stats["list_state"] == "missing", stats
    assert stats["issue_codes"] == ["asset.missing"], stats
    assert stats["parsed_rows"] == 0 and stats["skipped_rows"] == 0, stats
    assert len(issues) == 1


# ---------------------------------------------------------------------------
# 反证 3：清单能解析，但若干引用找不到 → parsed>0 且 skipped>0，并列出是谁
# ---------------------------------------------------------------------------

def test_partial_missing_lists_skipped_names(project):
    _write_list(project, [
        _item("CHR-001", "character", "林晚"),
        _item("SCN-001", "scene", "祠堂"),
        _item("PRP-001", "prop", "铜钥匙"),
    ])
    plan = {"characters": [{"name": "林晚"}, {"name": "神秘人"}],
            "scenes": [{"name": "祠堂"}], "props": []}

    stats, issues, _warnings, _registry = _stats(project, plan)

    assert stats["parsed_rows"] == 3 and stats["skipped_rows"] == 0, stats
    assert stats["matched"] == 2 and stats["skipped"] == 1, stats
    assert stats["skipped_names"] == ["角色「神秘人」"], stats
    assert stats["issue_codes"] == [], stats
    assert len(issues) == 1 and "神秘人" in issues[0]


# ---------------------------------------------------------------------------
# 反证 4：传 stats 不改变判定（同输入逐条比对）
# ---------------------------------------------------------------------------

def test_stats_do_not_change_issues_or_warnings(project):
    _write_list(project, [
        _item("CHR-001", "character", "林晚"),
        _item("SCN-001", "scene", "紫竹林"),
    ])
    plan = {
        "characters": [{"name": "林晚"}, {"name": "林晚月"}, {"name": "神秘人"}],
        "scenes": [{"name": "紫竹林"}],
        "props": [{"name": "紫竹"}],
        "shots": [{"no": 1, "subject": "林晚"}, {"no": 2, "subject": "路人"}],
    }

    with_stats = copy.deepcopy(plan)
    diagnostics = asset_list.list_diagnostics(project)
    stats = asset_gate.asset_stats(diagnostics)
    registry = asset_gate.registry_of(asset_list.load_list(project))
    issues_new, warnings_new = asset_gate.reconcile_asset_references(
        with_stats, registry, stats=stats)

    without_stats = copy.deepcopy(plan)
    issues_old, warnings_old = asset_gate.reconcile_asset_references(
        without_stats, registry)

    assert issues_new == issues_old, (issues_new, issues_old)
    assert warnings_new == warnings_old, (warnings_new, warnings_old)
    assert with_stats == without_stats, "原地修正也必须逐字相同"
    # 计数只是观测：匹配 4（林晚 / 紫竹林 / 紫竹归并场景 / 镜头 1 主体），跳过 3
    assert stats["matched"] == 4 and stats["skipped"] == 3, stats
    assert stats["skipped_names"] == [
        "角色「林晚月」", "角色「神秘人」", "镜头主体「路人」"], stats


# ---------------------------------------------------------------------------
# 计数必须进到既有响应载荷，而不是只活着内存里
# ---------------------------------------------------------------------------

def test_asset_stats_is_wired_into_existing_payloads():
    import io
    source = io.open(os.path.join(ROOT, "scripts", "studio_server.py"),
                     encoding="utf-8").read()
    assert "asset_gate.asset_stats(asset_list.list_diagnostics(project))" in source
    assert "asset_gate.reconcile_asset_references(plan, registry, stats=asset_stats)" in source
    # 三条既有出口：SSE error、422 JSON、成功响应
    assert source.count('"asset_stats": asset_stats') == 3
