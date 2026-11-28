#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""连续性台账（事件账 / 钩子账 / 连续性账）——六阶段链的跨章记忆层。

对齐 manju-laoli-skill / sd-script-engine 阶段④~⑤ 的「因果与关系表 + 过渡即戏点
+ 钩子账本」。本地链路原先只有计划文件里的一句摘要，
连写第 2/3 章时模型看不到上一章真正写了什么，于是出现重复开场、钩子断线、
伏笔凭空结清。三本账把「埋了什么、兑现在哪一章、人物带到什么状态」变成落盘
事实，下一章的提示词**实际读到**这些事实，而不是靠猜。

边界（重要）：
- 只做本地可机检的登记与读取，不调模型、不评判剧情好坏、不改写正文。
- 不新增原文没有的信息：事件 / 钩子 / 人物状态全部来自章节卡与已落盘正文。
- 账本文件由 ``script_pipeline.blank_ledgers / load_ledgers / save_ledgers``
  唯一定义，本模块只负责**怎么往里填**，避免出现第二套文件布局。
- 与其他纯本地层一样，纯标准库 + ``script_pipeline``，
  不 import ``server`` / ``gate_engine``，避免 import 环。
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence

from studio_core import fsio
from studio_core import script_pipeline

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


def draft_path(project_dir: str, chapter: int) -> str:
    """与 server.script_draft_path 同口径，但不反向依赖它。"""
    return os.path.join(project_dir, ".studio", "script-drafts",
                        "ch-%03d.md" % int(chapter))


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
            # 状态只由 record_chapter 推进；sync_plan 不得把已兑现的钩子改回 open。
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
    """从章节卡 v2 抽取事件账 / 钩子账；幂等，且不重置已兑现状态。

    只认结构化字段，不做语义归纳：``primary_events`` 逐条登记主归属，
    ``callbacks`` 进伏笔清单，``hook_id`` / ``payoff_chapter`` 进钩子账。
    字段缺失就是没登记，绝不替模型编一个事件出来。
    """
    ledgers = load(project_dir)
    chapters = [row for row in ((plan or {}).get("chapters") or [])
                if isinstance(row, dict)]
    events: List[Dict[str, Any]] = []
    hooks: List[Dict[str, Any]] = []
    foreshadowing: List[str] = []
    for item in chapters:
        try:
            chapter = int(item.get("chapter") or 0)
        except (TypeError, ValueError):
            continue
        trace = _text(item.get("source_trace"))[:200]
        for index, value in enumerate(_rows(item.get("primary_events")), 1):
            events.append({
                "id": "EV-%03d-%02d" % (chapter, index),
                "summary": value[:200],
                "source_trace": trace,
                "must_keep": True,
                "primary_chapter": chapter,
            })
        for value in _rows(item.get("callbacks")):
            foreshadowing.append("CH-%03d：%s" % (chapter, value[:160]))
        hook_id = _text(item.get("hook_id")) or ("HK-%03d" % chapter)
        question = _text(item.get("next_chapter_first_action")
                         or item.get("hook")
                         or item.get("retention_contract"))[:200]
        payoff = item.get("payoff_chapter")
        try:
            payoff_chapter = int(payoff) if payoff not in (None, "", 0) else 0
        except (TypeError, ValueError):
            payoff_chapter = 0
        hooks.append({
            "id": hook_id,
            "planted_chapter": chapter,
            "payoff_chapter": payoff_chapter,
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
    continuity["chapter_count"] = len(chapters)
    ledgers["continuity"] = continuity
    save(project_dir, ledgers)
    return ledgers


def record_chapter(project_dir: str, chapter: int, plan_item: Dict[str, Any],
                   draft_text: str = "") -> Dict[str, Any]:
    """一章正稿落盘后登记出口状态，并核销本章兑现的钩子。

    调用时机必须是「正稿事务 commit 之后」：账本不是交付物的一部分，
    写早了会出现「正稿没落盘、钩子却已核销」的不一致。
    """
    chapter = int(chapter)
    ledgers = load(project_dir)
    hooks = _hook_rows(ledgers)
    callbacks = set(_rows((plan_item or {}).get("callbacks")))
    for row in hooks:
        if str(row.get("status") or "open").lower() in PAID_STATUSES:
            continue
        payoff = row.get("payoff_chapter")
        try:
            payoff = int(payoff or 0)
        except (TypeError, ValueError):
            payoff = 0
        hook_id = str(row.get("id") or "")
        if (payoff and payoff == chapter) or hook_id in callbacks:
            row["status"] = "paid_off"
            row["paid_chapter"] = chapter
    ledgers["hooks"] = hooks
    continuity = ledgers.get("continuity")
    if not isinstance(continuity, dict):
        continuity = dict(script_pipeline.blank_ledgers()["continuity"])
    batches = [row for row in (continuity.get("batches") or [])
               if isinstance(row, dict) and int(row.get("chapter") or 0) != chapter]
    tail = str(draft_text or "").strip()[-PREVIOUS_TAIL_CHARS:]
    batches.append({
        "chapter": chapter,
        "entering_state": _text((plan_item or {}).get("entering_state"))[:200],
        "exit_state": _text((plan_item or {}).get("exit_state"))[:200],
        "next_chapter_first_action": _text(
            (plan_item or {}).get("next_chapter_first_action"))[:200],
        "tail": tail,
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    })
    batches.sort(key=lambda row: int(row.get("chapter") or 0))
    continuity["batches"] = batches
    continuity["schema_version"] = LEDGER_SCHEMA_VERSION
    # 人物持久状态投影（NstAgent State Sheet）：把 Registry v2 的 traits/marks
    # 快照进台账，下一章写剧本提示词直接读到
    try:
        continuity["characters"] = project_character_states(project_dir, chapter)
    except Exception:
        continuity.setdefault("characters", {})
    ledgers["continuity"] = continuity
    save(project_dir, ledgers)
    return ledgers


def project_character_states(project_dir: str, chapter: int) -> Dict[str, Dict[str, Any]]:
    """Registry v2 → 角色跨章状态投影（NstAgent State Sheet 模式，纯只读）。

    筛出在 `<= chapter` 已登场（look.from.chapter 或任一 trait/mark 的
    since.chapter 不晚于本章）且 `status == "active"` 的人物，逐人给出当前
    look、活跃 traits、活跃 marks、别名与音色。`.asset_list.json` 缺失或
    损坏时安全返回 `{}`（旧项目零依赖可用）。
    """
    from studio_core import asset_store, asset_timeline

    try:
        reg = asset_store.load_registry(project_dir, strict=False)
    except Exception:
        return {}
    if not reg.identities:
        return {}
    chapter_no = max(1, int(chapter or 1))
    out: Dict[str, Dict[str, Any]] = {}
    for ident in sorted(reg.identities.values(), key=lambda x: x.base_code):
        if ident.kind != "character" or ident.status != "active" or ident.merged_into:
            continue
        ent_looks = [lk for lk in reg.looks.values() if lk.entity_id == ident.entity_id]
        candidates = [
            min((int(lk.from_point.chapter) for lk in ent_looks), default=None),
            min((int(t.since.chapter) for t in ident.traits), default=None),
            min((int(m.since.chapter) for m in ident.marks), default=None),
        ]
        if not any(c is not None and c <= chapter_no for c in candidates):
            continue
        try:
            res = asset_timeline.resolve_look(reg, ident.entity_id, chapter_no, 1)
        except Exception:
            res = None
        look = res.look if res is not None else None
        traits = asset_timeline.active_traits(reg, ident.entity_id, chapter_no)
        marks = asset_timeline.active_marks(reg, ident.entity_id, look, chapter_no)
        aliases = [
            n.text for n in ident.names
            if n.kind != "canonical" and n.text != ident.canonical_name
        ]
        out[ident.entity_id] = {
            "code": ident.base_code,
            "name": ident.canonical_name,
            "aliases": aliases[:6],
            "look_label": str(look.label or "") if look is not None else "",
            "look_variation": str(look.variation_text or "") if look is not None else "",
            "traits": [
                {
                    "trait_id": t.trait_id,
                    "category": t.category,
                    "label_cn": t.label_cn,
                    "visual_cue_cn": t.visual_cue_cn,
                    "triggers": list(t.triggers),
                    "requires_full_body": bool(t.requires_full_body),
                }
                for t in traits
            ],
            "marks": [
                {"zone": m.zone, "kind": m.kind, "label": m.label, "severity": m.severity}
                for m in marks
            ],
            "voice": str(ident.prompt_locks.voice or "") if ident.prompt_locks else "",
        }
    return out


def _character_state_lines(characters: Any) -> List[str]:
    """人物持久特征台账行（固定格式，写剧本 LLM 据此忠实延续体征）。"""
    rows = {k: v for k, v in (characters or {}).items() if isinstance(v, dict)}
    if not rows:
        return []
    lines = ["【人物持久特征与当前状态台账（至本集仍然生效）】"]
    for row in list(rows.values())[:12]:
        aliases = "、".join(str(a) for a in (row.get("aliases") or []) if str(a).strip())
        alias_part = ("别名：%s｜" % aliases) if aliases else ""
        constraints = [
            "%s(%s): %s" % (
                str(t.get("label_cn") or "")[:40],
                "+".join(str(x) for x in (t.get("triggers") or ["always"])),
                str(t.get("visual_cue_cn") or t.get("label_cn") or "")[:80],
            )
            for t in (row.get("traits") or []) if isinstance(t, dict)
        ]
        marks = [
            "%s·%s" % (str(m.get("zone") or ""), str(m.get("label") or ""))
            for m in (row.get("marks") or []) if isinstance(m, dict)
        ]
        parts = [
            "当前造型=%s" % (str(row.get("look_label") or "") or "未定妆"),
            "持久物理/行为约束=[%s]" % ("；".join(constraints) if constraints else "无"),
            "当前伤痕/标记=[%s]" % ("；".join(marks) if marks else "无"),
            "音色=%s" % (str(row.get("voice") or "") or "未定"),
        ]
        lines.append("- %s（%s编码：%s）：%s" % (
            str(row.get("name") or "")[:40], alias_part,
            str(row.get("code") or "")[:20], "；".join(parts)))
    return lines


def context_lines(project_dir: str, chapter: int,
                  plan: Optional[Dict[str, Any]] = None) -> List[str]:
    """本章入口上下文（纯只读）：上章契约 + 上章正文末段 + 未兑现钩子 + 人物持久特征台账。

    与章节计划的分工：章节计划讲「全剧怎么排」，这里讲「上一章刚发生了什么」。
    返回的是逐行文本，由 ``server.script_project_context`` 拼进
    ``project_context``，引擎生成与导出提示词因此拿到同一份内容。
    """
    chapter = int(chapter or 0)
    if chapter <= 1:
        return []
    lines: List[str] = []
    plan = plan if isinstance(plan, dict) else {}
    previous: Dict[str, Any] = {}
    for row in (plan.get("chapters") or []):
        if isinstance(row, dict):
            try:
                if int(row.get("chapter") or 0) == chapter - 1:
                    previous = row
                    break
            except (TypeError, ValueError):
                continue
    for key, label in (("exit_state", "上章出口"),
                       ("local_payoff", "上章局部兑现"),
                       ("next_chapter_first_action", "上章承诺的本章第一个动作"),
                       ("hook", "上章留下的钩子")):
        value = _text(previous.get(key))
        if value:
            lines.append("- %s：%s" % (label, value[:180]))

    ledgers = load(project_dir)
    continuity = ledgers.get("continuity")
    batches = (continuity.get("batches") or []) if isinstance(continuity, dict) else []
    last_batch = next((row for row in reversed(batches)
                       if isinstance(row, dict) and int(row.get("chapter") or 0) == chapter - 1),
                      None)
    tail = str((last_batch or {}).get("tail") or "")
    if not tail:
        path = draft_path(project_dir, chapter - 1)
        if os.path.isfile(path):
            tail = _read_text(path)[-PREVIOUS_TAIL_CHARS:]
    if tail.strip():
        lines.append("- 上章正文末段（逐字，仅用于承接，不得复述成新正文）：\n" + tail)

    open_hooks = [row for row in _hook_rows(ledgers)
                  if str(row.get("status") or "open").lower() not in PAID_STATUSES]
    if open_hooks:
        lines.append("- 未兑现钩子（本章可回扣，不得凭空结清）：")
        for row in open_hooks[:6]:
            lines.append("  · %s：%s" % (str(row.get("id") or "")[:40],
                                        str(row.get("question") or "")[:140]))
    # 人物持久特征台账：优先台账快照，缺省时兜底实时投影（旧项目从未重跑
    # record_chapter 也能立即可用）；台账里存的是旧版字符串行时同样兜底
    characters = continuity.get("characters") if isinstance(continuity, dict) else None
    if isinstance(characters, dict) and any(isinstance(v, dict) for v in characters.values()):
        lines.extend(_character_state_lines(characters))
    else:
        try:
            lines.extend(_character_state_lines(project_character_states(project_dir, chapter)))
        except Exception:
            pass
    return lines


def context_text(project_dir: str, chapter: int,
                 plan: Optional[Dict[str, Any]] = None) -> str:
    return "\n".join(context_lines(project_dir, chapter, plan))[:CONTEXT_MAX_CHARS]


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
        "recorded_chapters": [int(row.get("chapter") or 0) for row in batches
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
        check("首章无上章上下文", context_lines(root, 1, {}) == [])
        plan = {"chapters": [
            {"chapter": 1, "exit_state": "当众决裂",
             "next_chapter_first_action": "叶飞推门进祠堂",
             "primary_events": ["拔剑", "宣读处分"], "callbacks": ["旧账"],
             "hook_id": "HK-001", "payoff_chapter": 2,
             "source_trace": "第 1 章 1-20 行"},
            {"chapter": 2, "primary_events": ["翻案"], "hook_id": "HK-002"},
        ]}
        ledgers = sync_plan(root, plan)
        check("事件账登记主归属", len(ledgers["events"]) == 3)
        check("钩子账登记", len(ledgers["hooks"]) == 2)
        check("伏笔不虚构只登记", ledgers["continuity"]["foreshadowing"] == ["CH-001：旧账"])
        check("同步写盘", os.path.isfile(script_pipeline.ledger_paths(root)["hooks"]))
        check("二次同步幂等", len(sync_plan(root, plan)["events"]) == 3)
        check("上章出口进上下文",
              any("当众决裂" in row for row in context_lines(root, 2, plan)))
        _atomic_json(draft_path(root, 1), {})  # 占位，随后用真实文本覆盖
        os.makedirs(os.path.dirname(draft_path(root, 1)), exist_ok=True)
        with open(draft_path(root, 1), "w", encoding="utf-8") as handle:
            handle.write("第一章正文末段：叶飞转身推开祠堂门。")
        check("读到上章正文末段",
              any("叶飞转身推开祠堂门" in row for row in context_lines(root, 2, plan)))

        record_chapter(root, 1, plan["chapters"][0], "叶飞推门。")
        check("登记出口状态", status(root)["recorded_chapters"] == [1])
        check("上章正文从台账读取", any("叶飞推门" in row
                                        for row in context_lines(root, 2, plan)))
        before = status(root)["open_hooks"]
        record_chapter(root, 2, {"callbacks": ["HK-001"]}, "第二章正文。")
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
    parser.add_argument("--chapter", type=int, default=0, help="章号")
    parser.add_argument("--sync", action="store_true", help="从 chapter_plan.json 重建账本")
    parser.add_argument("--record", action="store_true", help="登记本章出口")
    parser.add_argument("--show", action="store_true", help="打印账本计数与上下文")
    args = parser.parse_args()
    if args.self_test:
        return _self_test()
    if not args.project:
        parser.print_help()
        return 0
    if args.sync:
        path = os.path.join(args.project, "chapter_plan.json")
        try:
            plan = json.loads(_read_text(path))
        except (ValueError, TypeError):
            print("读不到 chapter_plan.json：%s" % path)
            return 2
        sync_plan(args.project, plan)
        print(json.dumps(status(args.project), ensure_ascii=False, indent=2))
        return 0
    if args.record and args.chapter:
        plan = {}
        try:
            plan = json.loads(_read_text(os.path.join(args.project,
                                                     "chapter_plan.json")))
        except (ValueError, TypeError):
            pass
        item = next((row for row in (plan.get("chapters") or [])
                     if isinstance(row, dict) and int(row.get("chapter") or 0) == args.chapter), {})
        draft = _read_text(draft_path(args.project, args.chapter))
        record_chapter(args.project, args.chapter, item, draft)
        print(json.dumps(status(args.project), ensure_ascii=False, indent=2))
        return 0
    if args.show:
        print(json.dumps(status(args.project), ensure_ascii=False, indent=2))
        if args.chapter:
            print(context_text(args.project, args.chapter))
        return 0
    parser.print_help()
    return 0
