# -*- coding: utf-8 -*-
"""章计划校验（契约 `C-CHAPTER-PLAN@1` 的 validate_plan）的验收测试。

章口径下 validate_plan 的校验范围收敛为三条：
1. 章覆盖全文：章节目录里每个源章都要有对应计划条目；
2. source_hash 一致：计划与当前原文指纹必须匹配；
3. state_changes 完整：每章至少登记一条不可逆状态变化。

拆集时代的容量/失衡/时长交叉/boundaries 审查全部下线——「章间体量悬殊」不再
是错误（R1/R6），本文件用负向用例锁死这一点，防止旧校验回潮。
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from studio_core import chapter_plan  # noqa: E402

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


def _state_change(num):
    return [{
        "ordinal": num,
        "change": "第 %d 章出口状态" % num,
        "evidence": "第 %d 章证据" % num,
        "hook": "第 %d 章钩子" % num,
    }]


def _chapter_item(num, **overrides):
    item = {
        "chapter": num,
        "chapter_id": "CH-%03d" % num,
        "title": "第 %d 章标题" % num,
        "summary": "第 %d 章剧情概述" % num,
        "entering_state": "第 %d 章进入状态" % num,
        "hook": "第 %d 章结尾钩子" % num,
        "goal": "第 %d 章主角目标" % num,
        "opposition": "第 %d 章具体阻力" % num,
        "first_strategy": "第 %d 章首次策略" % num,
        "turn": "第 %d 章反制与转折" % num,
        "state_changes": _state_change(num),
        "chars": 100,
    }
    item.update(overrides)
    return item


def _plan(text, chapters, **overrides):
    plan = {
        "schema_version": 4,
        "plan_id": "plan-validate",
        "revision": 1,
        "status": "ready",
        "planning_method": "chapter_direct",
        "source_hash": chapter_plan.source_hash(text),
        "chapters": chapters,
    }
    plan.update(overrides)
    return plan


def _errors(result):
    return "\n".join(result["errors"])


# ─────────────────────────────── 正例 ──────────────────────────────────────

def test_validate_plan_accepts_full_chapter_coverage():
    """三章条目齐全、指纹一致、state_changes 齐全 → ok=True、errors 为空。"""
    plan = _plan(SOURCE, [_chapter_item(1), _chapter_item(2), _chapter_item(3)])

    result = chapter_plan.validate_plan(plan, SOURCE)

    assert result["ok"] is True, result["errors"]
    assert result["errors"] == []


def test_validate_plan_structure_reports_errors_and_warnings():
    """返回结构固定：{"ok": bool, "errors": [str], "warnings": [str]}。"""
    result = chapter_plan.validate_plan(_plan(SOURCE, []), SOURCE)

    assert set(result) == {"ok", "errors", "warnings"}
    assert all(isinstance(item, str) for item in result["errors"])
    assert all(isinstance(item, str) for item in result["warnings"])


# ─────────────────────────── 章覆盖全文 ────────────────────────────────────

def test_validate_plan_requires_entry_for_every_source_chapter():
    """缺第 2 章条目 → 硬失败并点名缺失的章。"""
    plan = _plan(SOURCE, [_chapter_item(1), _chapter_item(3)])

    result = chapter_plan.validate_plan(plan, SOURCE)

    assert result["ok"] is False
    assert "第 2 章" in _errors(result), result["errors"]


def test_validate_plan_flags_chapter_without_any_entry():
    """整章无条目（与部分缺章同一通道）：章覆盖按章节目录全量比对。"""
    plan = _plan(SOURCE, [_chapter_item(1)])

    result = chapter_plan.validate_plan(plan, SOURCE)

    assert result["ok"] is False
    assert "第 2 章" in _errors(result)
    assert "第 3 章" in _errors(result)


# ─────────────────────────── source_hash 一致 ──────────────────────────────

def test_validate_plan_rejects_stale_source_hash():
    """原文改过、计划还是旧指纹 → ok=False（重新提取是唯一出路）。"""
    plan = _plan(SOURCE, [_chapter_item(1), _chapter_item(2), _chapter_item(3)])
    plan["source_hash"] = "stale-hash"

    result = chapter_plan.validate_plan(plan, SOURCE)

    assert result["ok"] is False
    assert result["errors"], result


# ───────────────────────── state_changes 完整 ──────────────────────────────

def test_validate_plan_requires_state_changes_for_every_chapter():
    """某章没有任何状态变化登记 → 硬失败（先列后拆的必填事实）。"""
    plan = _plan(SOURCE, [
        _chapter_item(1), _chapter_item(2, state_changes=[]), _chapter_item(3)])

    result = chapter_plan.validate_plan(plan, SOURCE)

    assert result["ok"] is False
    assert result["errors"], result


# ─────────────────── 旧拆集校验不得回潮（R1/R6） ────────────────────────────

def test_validate_plan_tolerates_wildly_unbalanced_chapter_sizes():
    """章间体量悬殊不再是错误：覆盖/指纹/状态变化齐全 → ok=True。"""
    big = "第一章 长章\n" + "\n".join("文" * 100 for _ in range(30)) + "\n"
    small = "第二章 短章\n他合上族谱。\n"
    text = big + small

    plan = _plan(text, [
        _chapter_item(1, chars=3000),
        _chapter_item(2, chars=6),
    ])

    result = chapter_plan.validate_plan(plan, text)

    assert result["ok"] is True, result["errors"]
    # 旧口径的失衡/容量文案不允许出现在任何通道。
    assert not any("失衡" in item for item in result["errors"] + result["warnings"])


def test_validate_plan_ignores_retired_episode_fields():
    """旧集口径字段（target_seconds / estimated_seconds 等）一律忽略，不再参与校验。"""
    plan = _plan(SOURCE, [
        _chapter_item(1, target_seconds=45, estimated_seconds=45),
        _chapter_item(2, target_seconds=999, estimated_seconds=999),
        _chapter_item(3),
    ])

    result = chapter_plan.validate_plan(plan, SOURCE)

    assert result["ok"] is True, result["errors"]