#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""连续性台账（事件账 / 钩子账 / 连续性账）——六阶段链的跨集记忆层。

对齐 manju-laoli-skill / sd-script-engine 阶段④~⑤ 的「因果与关系表 + 过渡即戏点
+ 钩子账本」。本地链路原先只有 ``episode_plan.json`` 里的 ``exit_state`` 一句摘要，
连写第 2/3 集时模型看不到上一集真正写了什么，于是出现重复开场、钩子断线、
伏笔凭空结清。三本账把「埋了什么、兑现在哪一集、人物带到什么状态」变成落盘
事实，下一集的提示词**实际读到**这些事实，而不是靠猜。

边界（重要）：
- 只做本地可机检的登记与读取，不调模型、不评判剧情好坏、不改写正文。
- 不新增原文没有的信息：事件 / 钩子 / 人物状态全部来自分集卡与已落盘正文。
- 账本文件由 ``script_pipeline.blank_ledgers / load_ledgers / save_ledgers``
  唯一定义，本模块只负责**怎么往里填**，避免出现第二套文件布局。
- 与 ``story_bible`` / ``roundtable`` 一样，纯标准库 + ``script_pipeline``，
  不 import ``studio_server`` / ``drama_core``，避免 import 环。
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence

import fsio
import script_pipeline

LEDGER_SCHEMA_VERSION = 2
PREVIOUS_TAIL_CHARS = 1200
CONTEXT_MAX_CHARS = 2600
PAID_STATUSES = ("paid_off", "paid", "closed", "resolved")


def _read_text(path: str) -> str:
    """读文本，失败返回空串（实现在 `fsio.read_text`）。"""
    return fsio.read_text(path)


def _atomic_json(path: str, payload: Any) -> None:
    """原子写 JSON（实现在 `fsio.atomic_json`）。"""
    fsio.atomic_json(path, payload)


def draft_path(project_dir: str, ep: int) -> str:
    """与 studio_server.script_draft_path 同口径，但不反向依赖它。"""
    return os.path.join(project_dir, ".studio", "script-drafts",
                        "ep-%03d.md" % int(ep))


def load(project_dir: str) -> Dict[str, Any]:
    """读三本账；缺文件 / 损坏文件由 script_pipeline 兜成空白账，不抛错。"""
    return script_pipeline.load_ledgers(project_dir)


def save(project_dir: str, ledgers: Dict[str, Any]) -> Dict[str, str]:
    return script_pipeline.save_ledgers(project_dir, ledgers)


def _text(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False) if value else ""
    return str(value or "").strip()


def _rows(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(row).strip() for row in value if str(row or "").strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _hook_rows(ledgers: Dict[str, Any]) -> List[Dict[str, Any]]:
    hooks = ledgers.get("hooks")
    rows = hooks.get("hooks", []) if isinstance(hooks, dict) else hooks
    return [row for row in (rows or []) if isinstance(row, dict)]


def _merge_by_id(existing: Sequence[Dict[str, Any]],
                 incoming: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按 id 合并，保留已有状态（尤其 paid_off），新条目只补不覆盖。"""
    merged: Dict[str, Dict[str, Any]] = {}
    for row in list(existing) + list(incoming):
        if not isinstance(row, dict):
            continue
        key = str(row.get("id") or "").strip()
        if not key:
            continue
        if key in merged:
            kept = dict(merged[key])
            # 状态只由 record_episode 推进；sync_plan 不得把已兑现的钩子改回 open。
            for field, value in row.items():
                if field == "status":
                    continue
                if value not in (None, "", [], {}):
                    kept[field] = value
            merged[key] = kept
        else:
            merged[key] = dict(row)
    return list(merged.values())


def sync_plan(project_dir: str, plan: Dict[str, Any]) -> Dict[str, Any]:
    """从分集卡 v2 抽取事件账 / 钩子账；幂等，且不重置已兑现状态。

    只认结构化字段，不做语义归纳：``primary_events`` 逐条登记主归属，
    ``callbacks`` 进伏笔清单，``hook_id`` / ``payoff_episode`` 进钩子账。
    字段缺失就是没登记，绝不替模型编一个事件出来。
    """
    ledgers = load(project_dir)
    episodes = [row for row in ((plan or {}).get("episodes") or [])
                if isinstance(row, dict)]
    events: List[Dict[str, Any]] = []
    hooks: List[Dict[str, Any]] = []
    foreshadowing: List[str] = []
    for item in episodes:
        try:
            ep = int(item.get("ep") or 0)
        except (TypeError, ValueError):
            continue
        trace = _text(item.get("source_trace"))[:200]
        for index, value in enumerate(_rows(item.get("primary_events")), 1):
            events.append({
                "id": "EV-%03d-%02d" % (ep, index),
                "summary": value[:200],
                "source_trace": trace,
                "must_keep": True,
                "primary_episode": ep,
            })
        for value in _rows(item.get("callbacks")):
            foreshadowing.append("EP-%03d：%s" % (ep, value[:160]))
        hook_id = _text(item.get("hook_id")) or ("HK-%03d" % ep)
        question = _text(item.get("next_episode_first_action")
                         or item.get("hook")
                         or item.get("retention_contract"))[:200]
        payoff = item.get("payoff_episode")
        try:
            payoff_episode = int(payoff) if payoff not in (None, "", 0) else 0
        except (TypeError, ValueError):
            payoff_episode = 0
        hooks.append({
            "id": hook_id,
            "planted_episode": ep,
            "payoff_episode": payoff_episode,
            "status": "open",
            "question": question,
        })
    existing_events = ledgers.get("events")
    if isinstance(existing_events, dict):
        existing_events = existing_events.get("events", [])
    ledgers["events"] = _merge_by_id(
        [row for row in (existing_events or []) if isinstance(row, dict)], events)
    ledgers["hooks"] = _merge_by_id(_hook_rows(ledgers), hooks)
    continuity = ledgers.get("continuity")
    if not isinstance(continuity, dict):
        continuity = dict(script_pipeline.blank_ledgers()["continuity"])
    continuity["schema_version"] = LEDGER_SCHEMA_VERSION
    continuity["foreshadowing"] = list(dict.fromkeys(
        list(continuity.get("foreshadowing") or []) + foreshadowing))
    continuity["episode_count"] = len(episodes)
    ledgers["continuity"] = continuity
    save(project_dir, ledgers)
    return ledgers


def record_episode(project_dir: str, ep: int, plan_item: Dict[str, Any],
                   draft_text: str = "") -> Dict[str, Any]:
    """一集正稿落盘后登记出口状态，并核销本集兑现的钩子。

    调用时机必须是「正稿事务 commit 之后」：账本不是交付物的一部分，
    写早了会出现「正稿没落盘、钩子却已核销」的不一致。
    """
    ep = int(ep)
    ledgers = load(project_dir)
    hooks = _hook_rows(ledgers)
    callbacks = set(_rows((plan_item or {}).get("callbacks")))
    for row in hooks:
        if str(row.get("status") or "open").lower() in PAID_STATUSES:
            continue
        payoff = row.get("payoff_episode")
        try:
            payoff = int(payoff or 0)
        except (TypeError, ValueError):
            payoff = 0
        hook_id = str(row.get("id") or "")
        if (payoff and payoff == ep) or hook_id in callbacks:
            row["status"] = "paid_off"
            row["paid_episode"] = ep
    ledgers["hooks"] = hooks
    continuity = ledgers.get("continuity")
    if not isinstance(continuity, dict):
        continuity = dict(script_pipeline.blank_ledgers()["continuity"])
    batches = [row for row in (continuity.get("batches") or [])
               if isinstance(row, dict) and int(row.get("ep") or 0) != ep]
    tail = str(draft_text or "").strip()[-PREVIOUS_TAIL_CHARS:]
    batches.append({
        "ep": ep,
        "entering_state": _text((plan_item or {}).get("entering_state"))[:200],
        "exit_state": _text((plan_item or {}).get("exit_state"))[:200],
        "next_episode_first_action": _text(
            (plan_item or {}).get("next_episode_first_action"))[:200],
        "tail": tail,
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    })
    batches.sort(key=lambda row: int(row.get("ep") or 0))
    continuity["batches"] = batches
    continuity["schema_version"] = LEDGER_SCHEMA_VERSION
    ledgers["continuity"] = continuity
    save(project_dir, ledgers)
    return ledgers


def context_lines(project_dir: str, ep: int,
                  plan: Optional[Dict[str, Any]] = None) -> List[str]:
    """本集入口上下文（纯只读）：上集契约 + 上集正文末段 + 未兑现钩子 + 人物状态。

    与 story_bible 的分工：圣经讲「全剧是什么」，这里讲「上一集刚发生了什么」。
    返回的是逐行文本，由 ``studio_server.script_project_context`` 拼进
    ``project_context``，引擎生成与导出提示词因此拿到同一份内容。
    """
    ep = int(ep or 0)
    if ep <= 1:
        return []
    lines: List[str] = []
    plan = plan if isinstance(plan, dict) else {}
    previous: Dict[str, Any] = {}
    for row in (plan.get("episodes") or []):
        if isinstance(row, dict):
            try:
                if int(row.get("ep") or 0) == ep - 1:
                    previous = row
                    break
            except (TypeError, ValueError):
                continue
    for key, label in (("exit_state", "上集出口"),
                       ("local_payoff", "上集局部兑现"),
                       ("next_episode_first_action", "上集承诺的本集第一个动作"),
                       ("hook", "上集留下的钩子")):
        value = _text(previous.get(key))
        if value:
            lines.append("- %s：%s" % (label, value[:180]))

    ledgers = load(project_dir)
    continuity = ledgers.get("continuity")
    batches = (continuity.get("batches") or []) if isinstance(continuity, dict) else []
    last_batch = next((row for row in reversed(batches)
                       if isinstance(row, dict) and int(row.get("ep") or 0) == ep - 1),
                      None)
    tail = str((last_batch or {}).get("tail") or "")
    if not tail:
        path = draft_path(project_dir, ep - 1)
        if os.path.isfile(path):
            tail = _read_text(path)[-PREVIOUS_TAIL_CHARS:]
    if tail.strip():
        lines.append("- 上集正文末段（逐字，仅用于承接，不得复述成新正文）：\n" + tail)

    open_hooks = [row for row in _hook_rows(ledgers)
                  if str(row.get("status") or "open").lower() not in PAID_STATUSES]
    if open_hooks:
        lines.append("- 未兑现钩子（本集可回扣，不得凭空结清）：")
        for row in open_hooks[:6]:
            lines.append("  · %s：%s" % (str(row.get("id") or "")[:40],
                                        str(row.get("question") or "")[:140]))
    if isinstance(continuity, dict):
        characters = continuity.get("characters")
        if isinstance(characters, dict) and characters:
            lines.append("- 人物状态台账：")
            for key, value in list(characters.items())[:8]:
                lines.append("  · %s：%s" % (str(key)[:40], str(value)[:120]))
    return lines


def context_text(project_dir: str, ep: int,
                 plan: Optional[Dict[str, Any]] = None) -> str:
    return "\n".join(context_lines(project_dir, ep, plan))[:CONTEXT_MAX_CHARS]


def status(project_dir: str) -> Dict[str, Any]:
    """给前端阶段条 / 门禁看的账本计数（不暴露正文）。"""
    ledgers = load(project_dir)
    events = ledgers.get("events")
    if isinstance(events, dict):
        events = events.get("events", [])
    hooks = _hook_rows(ledgers)
    continuity = ledgers.get("continuity") or {}
    batches = continuity.get("batches") or [] if isinstance(continuity, dict) else []
    return {
        "events": len([row for row in (events or []) if isinstance(row, dict)]),
        "hooks": len(hooks),
        "open_hooks": len([row for row in hooks
                           if str(row.get("status") or "open").lower()
                           not in PAID_STATUSES]),
        "recorded_episodes": [int(row.get("ep") or 0) for row in batches
                              if isinstance(row, dict)],
        "paths": script_pipeline.ledger_paths(project_dir),
    }


# ── CLI 自检 ──────────────────────────────────────────────────────────────
def _self_test() -> int:
    import shutil

    failures: List[str] = []
    passed = [0]

    def check(label: str, condition: bool) -> None:
        passed[0] += 1
        if not condition:
            failures.append(label)

    root = tempfile.mkdtemp(prefix="continuity-ledger-")
    try:
        empty = load(root)
        check("空白账三本齐全", all(key in empty for key in
                                    ("events", "hooks", "continuity")))
        check("首集无上集上下文", context_lines(root, 1, {}) == [])
        plan = {"episodes": [
            {"ep": 1, "exit_state": "当众决裂",
             "next_episode_first_action": "叶飞推门进祠堂",
             "primary_events": ["拔剑", "宣读处分"], "callbacks": ["旧账"],
             "hook_id": "HK-001", "payoff_episode": 2,
             "source_trace": "第 1 章 1-20 行"},
            {"ep": 2, "primary_events": ["翻案"], "hook_id": "HK-002"},
        ]}
        ledgers = sync_plan(root, plan)
        check("事件账登记主归属", len(ledgers["events"]) == 3)
        check("钩子账登记", len(ledgers["hooks"]) == 2)
        check("伏笔不虚构只登记", ledgers["continuity"]["foreshadowing"] == ["EP-001：旧账"])
        check("同步写盘", os.path.isfile(script_pipeline.ledger_paths(root)["hooks"]))
        check("二次同步幂等", len(sync_plan(root, plan)["events"]) == 3)
        check("上集出口进上下文",
              any("当众决裂" in row for row in context_lines(root, 2, plan)))
        _atomic_json(draft_path(root, 1), {})  # 占位，随后用真实文本覆盖
        os.makedirs(os.path.dirname(draft_path(root, 1)), exist_ok=True)
        with open(draft_path(root, 1), "w", encoding="utf-8") as handle:
            handle.write("第一集正文末段：叶飞转身推开祠堂门。")
        check("读到上集正文末段",
              any("叶飞转身推开祠堂门" in row for row in context_lines(root, 2, plan)))

        record_episode(root, 1, plan["episodes"][0], "叶飞推门。")
        check("登记出口状态", status(root)["recorded_episodes"] == [1])
        check("上集正文从台账读取", any("叶飞推门" in row
                                        for row in context_lines(root, 2, plan)))
        before = status(root)["open_hooks"]
        record_episode(root, 2, {"callbacks": ["HK-001"]}, "第二集正文。")
        after = status(root)["open_hooks"]
        check("回扣钩子被核销", after == before - 1)
        check("核销不被 sync 重置",
              next(row for row in sync_plan(root, plan)["hooks"]
                   if row["id"] == "HK-001")["status"] == "paid_off")
        check("上下文长度受限", len(context_text(root, 2, plan)) <= CONTEXT_MAX_CHARS)
        _atomic_json(script_pipeline.ledger_paths(root)["hooks"], "{broken")
        check("损坏账本不抛错", isinstance(load(root), dict))
    finally:
        shutil.rmtree(root, ignore_errors=True)

    if failures:
        print("FAIL %d" % len(failures))
        for label in failures:
            print("  - " + label)
        return 1
    print("continuity_ledger self-test: %d checks passed" % passed[0])
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="连续性台账（事件 / 钩子 / 连续性）")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--project", default="", help="项目目录")
    parser.add_argument("--ep", type=int, default=0, help="集号")
    parser.add_argument("--sync", action="store_true", help="从 episode_plan.json 重建账本")
    parser.add_argument("--record", action="store_true", help="登记本集出口")
    parser.add_argument("--show", action="store_true", help="打印账本计数与上下文")
    args = parser.parse_args()
    if args.self_test:
        return _self_test()
    if not args.project:
        parser.print_help()
        return 0
    if args.sync:
        path = os.path.join(args.project, "episode_plan.json")
        try:
            plan = json.loads(_read_text(path))
        except (ValueError, TypeError):
            print("读不到 episode_plan.json：%s" % path)
            return 2
        sync_plan(args.project, plan)
        print(json.dumps(status(args.project), ensure_ascii=False, indent=2))
        return 0
    if args.record and args.ep:
        plan = {}
        try:
            plan = json.loads(_read_text(os.path.join(args.project,
                                                     "episode_plan.json")))
        except (ValueError, TypeError):
            pass
        item = next((row for row in (plan.get("episodes") or [])
                     if isinstance(row, dict) and int(row.get("ep") or 0) == args.ep), {})
        draft = _read_text(draft_path(args.project, args.ep))
        record_episode(args.project, args.ep, item, draft)
        print(json.dumps(status(args.project), ensure_ascii=False, indent=2))
        return 0
    if args.show:
        print(json.dumps(status(args.project), ensure_ascii=False, indent=2))
        if args.ep:
            print(context_text(args.project, args.ep))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
