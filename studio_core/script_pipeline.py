#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""章节卡契约层（S-SCRIPT-PIPELINE@1）。

保留章节卡契约字段、三本账、以及**纯计算**判据；六阶段锁稿门与 LOCKED
推进已删除——Web 生产链只读剧本门，不再执行「整章锁定才能出分镜」的旧大闸。
本模块不调模型、不写正文、不渲染提示词。

为什么单独成层（2026-11-11 重构）：
    旧链路把「模型只交 boundaries → 代码按 accept 数机械切割」当成唯一规划
    形态，工作单元数由断点数决定、每份契约字段随断点表一起退化；实测同一本
    2964 字原文被拆成 2/2/3 份，某份 estimated_seconds=15 却挂 target=90，
    剧本只吃这一薄片原文 → 正文缩水。章口径（2026-11 重构）之后规划不再
    拆分：一章就是一个工作单元，六阶段链要求「完整章节卡 + 因果与关系表 +
    逐字段兑现」，这些判据必须有一处唯一真源。

设计约束：
- **纯标准库、零项目内 import**：``gate_engine`` 顶层拉起 build_h3 / check_script
  等整条渲染链，契约层若依赖它会形成 import 环；这里自带两行原子写。
- 状态文件 `script_pipeline_state.json` 与六阶段推进已退役：Web 生产链只读剧本门，
  不再维护「整章锁定才能出分镜」的旧状态机。
- 只加字段、不删字段：存量项目与 golden 不需重算。
- 语义落点**永不判死整章**：见 ``contract_gap_tasks`` 的说明。
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
from studio_core import fsio
import tempfile
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


def _read_text(path: str) -> str:
    """读文本，失败返回空串（实现在 `fsio.read_text`）。"""
    return fsio.read_text(path, swallow_decode=True)


def _write_atomic(path: str, text: str) -> None:
    """原子写：实现在 `fsio.write_atomic`（全项目唯一口径）。"""
    fsio.write_atomic(path, text)

STATE_SCHEMA_VERSION = 2
PLAN_SCHEMA_VERSION = 2

# 章节卡契约仍沿用六阶段链的阶段名（只作为 chapter_plan 的元数据，不再驱动门禁）。
STAGES: Tuple[Tuple[str, str], ...] = (
    ("source", "来源登记"),
    ("ip", "IP 与角色开发"),
    ("story", "全剧开发定位"),
    ("chapters", "章节规划"),
    ("script", "正式剧本"),
    ("review", "圆桌审核"),
)
STAGE_IDS: Tuple[str, ...] = tuple(stage for stage, _ in STAGES)


# ── 章节卡契约（schema v2） ───────────────────────────────────────────────
# 老李阶段④「逐章卡」字段；本地原有的 chapter / major_beats / state_changes
# 等一律保留，这里只列新增的**可选**字段。
CHAPTER_CONTRACT_V2_FIELDS: Tuple[str, ...] = (
    "chapter_thesis",            # 本章命题（观众能复述的一句话）
    "one_sentence_recall",       # 冷启动观众复述
    "comprehension_contract",    # 谁想做什么 / 阻力 / 换策 / 结果
    "retention_contract",        # 局部兑现 + 下一章点击理由
    "primary_events",            # 事件 ID 列表（唯一主归属）
    "callbacks",                 # 本章回扣的伏笔 / 钩子 ID
    "emotion_curve",             # 进入 / 累积 / 转折 / 兑现 / 余味（0~10）
    "conflict_signature",        # pressure_pattern × resolution_pattern
    "causality_table",           # 人物关系矩阵 + 逐场前因/触发/后果
    "plot_points",               # 情节点（≥5/章，15 秒段 ≥1）
    "transition_as_beat",        # 相邻场过渡设计（动作桥 / 空镜 / 声音桥）
    "hook_id",                   # 主钩子 ID（与 HOOK_LEDGER 对账）
    "payoff_chapter",            # 兑现章号
    "source_trace",              # 来源证据
    "planning_rationale",        # 章节要素选择理由
)
# strict JSON schema 下所有字段都要 required，统一用「字符串数组」或「可空字符串」
# 两种形状，避免嵌套 object 又要写第二份 required 表。
STAGED_LIST_FIELDS: Tuple[str, ...] = (
    "comprehension_contract", "retention_contract", "primary_events",
    "callbacks", "emotion_curve", "causality_table", "plot_points",
    "transition_as_beat",
)
STAGED_TEXT_FIELDS: Tuple[str, ...] = tuple(
    field for field in CHAPTER_CONTRACT_V2_FIELDS if field not in STAGED_LIST_FIELDS)

# 剧本必须逐项兑现的字段（顺序即审稿顺序）。
CONTRACT_CLAIM_FIELDS: Tuple[str, ...] = (
    "goal", "opposition", "first_strategy", "turn", "local_payoff",
    "exit_state", "next_chapter_first_action",
)

def upgrade_plan_v2(plan: Dict[str, Any]) -> Dict[str, Any]:
    """把存量 chapter_plan.json 升到 v2：只补可选字段，不动任何已有键。

    返回**新对象**（深拷贝），不修改入参。已是 v2 时逐字节等价。这样存量项目
    与 golden 都无需重算。

    **绝不把 v1 改成 v2**：``chapter_plan.migrate_legacy_plan`` 以
    ``schema_version >= SCHEMA_VERSION`` 为「已迁移」判据，读侧若把旧计划伪装成
    v2，真正的 v1→v2 迁移会被跳过、``validate_plan`` 的 v2 严格项也会被绕过。
    因此只在字段缺失时补一个版本号，已有版本一律原样保留。
    """
    upgraded = copy.deepcopy(plan) if isinstance(plan, dict) else {}
    if "schema_version" not in upgraded:
        upgraded["schema_version"] = PLAN_SCHEMA_VERSION
    if "pipeline" not in upgraded:
        upgraded["pipeline"] = {"stages": list(STAGE_IDS),
                                "contract_fields": list(CHAPTER_CONTRACT_V2_FIELDS)}
    chapters = upgraded.get("chapters")
    if isinstance(chapters, list):
        for item in chapters:
            if not isinstance(item, dict):
                continue
            for key in CHAPTER_CONTRACT_V2_FIELDS:
                if key in item:
                    continue
                item[key] = [] if key in STAGED_LIST_FIELDS else ""
    return upgraded


# ── 三本账（事件 / 钩子 / 连续性） ────────────────────────────────────────
def blank_ledgers() -> Dict[str, Any]:
    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "events": [],       # {id, source_trace, summary, must_keep, primary_chapter}
        "hooks": [],        # {id, planted_chapter, payoff_chapter, status, question}
        "continuity": {     # 每批入口/出口与人物状态
            "characters": {}, "relationships": {}, "props": {},
            "timeline": [], "foreshadowing": [], "batches": [],
        },
    }


def ledger_paths(project_dir: str) -> Dict[str, str]:
    base = os.path.join(project_dir, ".studio")
    return {
        "events": os.path.join(base, "event_ledger.json"),
        "hooks": os.path.join(base, "hook_ledger.json"),
        "continuity": os.path.join(base, "continuity_ledger.json"),
    }


def save_ledgers(project_dir: str, ledgers: Dict[str, Any]) -> Dict[str, str]:
    """三本账各自原子落盘，返回路径表。缺哪本补哪本，不覆盖未提供的账本。"""
    paths = ledger_paths(project_dir)
    written: Dict[str, str] = {}
    for name, path in paths.items():
        if name not in ledgers:
            continue
        _write_atomic(path, json.dumps(ledgers[name], ensure_ascii=False,
                                           indent=2) + "\n")
        written[name] = path
    return written


def load_ledgers(project_dir: str) -> Dict[str, Any]:
    ledgers = blank_ledgers()
    for name, path in ledger_paths(project_dir).items():
        if not os.path.isfile(path):
            continue
        try:
            loaded = json.loads(_read_text(path))
        except (OSError, ValueError, TypeError):
            continue
        # events / hooks 是数组，continuity 是对象：三种账本形状都合法。
        # 早版只收 dict，结果「写进去读不回来」，钩子核销状态每次重新打开项目
        # 都会退回空白账——这类静默丢数据必须在真源处修，不在消费方兜。
        if isinstance(loaded, (dict, list)):
            ledgers[name] = loaded
    return ledgers


# ── 纯判据 ────────────────────────────────────────────────────────────────
PLOT_POINTS_MIN = 5    # 单章 ≥5 个情节点（老李 阶段④ 六铁律之六）
SIGNATURE_TOTAL_MAX = 3
SIGNATURE_WINDOW = 3


def plot_point_count(item: Dict[str, Any]) -> int:
    """情节点数：显式的 plot_points 优先，否则按 major_beats + state_changes 计。

    一拍一次「意图变化 / 关系变化 / 信息翻转」，与老李阶段④密度下限同义。
    """
    if not isinstance(item, dict):
        return 0
    explicit = item.get("plot_points")
    if isinstance(explicit, list) and explicit:
        return len([point for point in explicit if str(point or "").strip()])
    beats = item.get("major_beats")
    count = len([beat for beat in beats if str(beat or "").strip()]) \
        if isinstance(beats, list) else 0
    changes = item.get("state_changes")
    if isinstance(changes, list):
        count += len([change for change in changes
                      if isinstance(change, dict)
                      and str(change.get("change") or "").strip()])
    return count


def plot_point_issues(chapters: Sequence[Dict[str, Any]]) -> List[Dict[str, str]]:
    issues: List[Dict[str, str]] = []
    for index, item in enumerate(chapters or [], 1):
        if not isinstance(item, dict):
            continue
        chapter = item.get("chapter") or index
        count = plot_point_count(item)
        if count and count < PLOT_POINTS_MIN:
            issues.append({
                "level": "FAIL", "code": "chapter.plot_point_density",
                "chapter": str(chapter),
                "message": "第 %s 章只有 %d 个情节点（下限 %d）："
                           "剧情会跳太快，须补前因/过渡或按原文补足"
                           % (chapter, count, PLOT_POINTS_MIN),
            })
    return issues


def _signature(item: Dict[str, Any]) -> str:
    raw = item.get("conflict_signature")
    if isinstance(raw, dict):
        return "%s|%s" % (str(raw.get("pressure_pattern") or "").strip(),
                          str(raw.get("resolution_pattern") or "").strip())
    if isinstance(raw, str) and raw.strip():
        # 模型可能写「被轻视|公开打脸」或「被轻视 × 公开打脸」，统一按原文
        # 归一化分隔符，不改变语义；空串才退回旧计划的保守代理。
        return re.sub(r"\s*[×xX｜]\s*", "|", raw.strip())
    # 旧计划没有签名字段：用「进入状态 → 首次策略」做保守代理，只用于滑窗去重。
    return "%s|%s" % (str(item.get("entering_state") or "")[:24],
                      str(item.get("first_strategy") or "")[:24])


def signature_issues(chapters: Sequence[Dict[str, Any]]) -> List[Dict[str, str]]:
    """冲突签名去重：连续三章同公式 + 全剧同公式配额（老李 §5.8 四条铁律）。"""
    issues: List[Dict[str, str]] = []
    rows = [item for item in (chapters or []) if isinstance(item, dict)]
    signatures = [_signature(item) for item in rows]
    explicit = [bool(item.get("conflict_signature")) for item in rows]
    clean = [(sig, flag) for sig, flag in zip(signatures, explicit)
             if sig and sig != "|"]
    for start in range(0, max(0, len(clean) - SIGNATURE_WINDOW + 1)):
        window = clean[start:start + SIGNATURE_WINDOW]
        if len({sig for sig, _ in window}) == 1:
            # 旧计划没有显式签名时走的是代理值，只提示不判死，避免误杀。
            level = "FAIL" if all(flag for _, flag in window) else "WARN"
            issues.append({
                "level": level, "code": "chapter.signature_window",
                "message": "第 %d~%d 章连续使用同一冲突公式「%s」，必须重排"
                           % (start + 1, start + SIGNATURE_WINDOW, window[0][0]),
            })
    sig_values = [sig for sig, _ in clean]
    for sig, count in sorted({s: sig_values.count(s) for s in set(sig_values)}.items()):
        if count > SIGNATURE_TOTAL_MAX:
            issues.append({
                "level": "WARN", "code": "chapter.signature_quota",
                "message": "冲突公式「%s」全剧出现 %d 次（上限 %d）"
                           % (sig, count, SIGNATURE_TOTAL_MAX),
            })
    return issues


def repair_advice(chapters: Sequence[Dict[str, Any]], *,
                  source_chars: int = 0) -> Dict[str, Any]:
    """把 staged 硬判据翻译成**可执行**的改写建议，而不是一句「建议重排」。

    实测事故：同一本 2964 字原文被拆成 2/3 份，某份 estimated=15s / target=90s，
    旧链路只给 WARN，用户既不知道该改成几章、也不知道该改计划还是改剧本。
    时长失衡判据（duration_balance）随拆分口径一起下线后，这里的建议只覆盖
    逐章质量判据：情节点密度、冲突签名去重；动作列表 + 一句大白话原因。
    """
    rows = [item for item in (chapters or []) if isinstance(item, dict)]
    issues = plot_point_issues(rows) + signature_issues(rows)
    fail = [row for row in issues if row.get("level") == "FAIL"]
    actions: List[Dict[str, str]] = []
    codes = {str(row.get("code") or "") for row in fail}
    if "chapter.plot_point_density" in codes:
        actions.append({"action": "add_plot_points",
                        "detail": "补前因 / 反制 / 换策 / 过渡戏，每章至少 5 个情节点"})
    if "chapter.signature_window" in codes:
        actions.append({"action": "reorder_conflicts",
                        "detail": "连续三章换了压力模式与解决模式，别重复同一套打脸公式"})
    if not actions:
        return {"needs_replan": False, "actions": [],
                "message": "章节卡判据通过，无需重排", "source_chars": int(source_chars or 0)}
    return {
        "needs_replan": True,
        "actions": actions,
        "message": "当前 %d 章有 %d 条硬判据不通过：%s"
                   % (len(rows), len(fail),
                      "；".join(item["detail"] for item in actions[:2])),
        "source_chars": int(source_chars or 0),
    }


# 反捧杀：老李 §十 明确禁用的泛话，任何审稿意见命中即判无效。
PRAISE_BANNED = ("整体不错", "节奏可以", "人物还可以", "可以再加强一下",
                 "建议再丰富一点", "很有潜力", "立意很好", "暂无",
                 "整体满意", "没什么问题")
REVIEW_PERSPECTIVES = ("编剧视角", "制片视角", "观众视角", "平台视角", "节奏视角")


def anti_praise(text: str) -> List[str]:
    """返回命中的禁用泛话；审稿意见里出现即要求重写该条意见。"""
    body = str(text or "")
    return [word for word in PRAISE_BANNED if word in body]


def contract_gap_tasks(plan_item: Dict[str, Any], corpus_text: str,
                       covered) -> List[Dict[str, str]]:
    """生成「定点补写任务」，而不是判死整章。

    ``covered`` 是调用方注入的证据判定函数 ``(corpus, value) -> bool``，
    复用 ``script_completeness._covered_terms``，本模块不复制第二套词表。

    为什么不把落点缺失升为 FAIL：script_completeness 的 docstring 已记录
    真实事故——同一剧情不同措辞就匹配不上，判死整章曾导致「同一章连续失败
    三轮」。老李的做法是「七轮审稿 → 精修/重写」，不是机检枪毙。所以这里
    只产出**补哪一个字段、补什么内容、依据哪段原文**，交给定点续写阶段。
    """
    tasks: List[Dict[str, str]] = []
    if not isinstance(plan_item, dict):
        return tasks
    corpus = str(corpus_text or "")
    for key in CONTRACT_CLAIM_FIELDS:
        value = plan_item.get(key)
        if not value or not str(value).strip():
            continue
        if covered(corpus, value):
            continue
        tasks.append({
            "field": key,
            "value": str(value).strip(),
            "instruction": "在正文里补一个可见动作或一句对白，把「%s」兑现；"
                           "不得新增原文没有的信息，不得写成审稿说明" % key,
        })
    for index, beat in enumerate(plan_item.get("major_beats") or [], 1):
        if not isinstance(beat, str) or not beat.strip():
            continue
        if covered(corpus, beat):
            continue
        tasks.append({
            "field": "major_beats[%d]" % index,
            "value": beat.strip(),
            "instruction": "补一个可拍见的节拍兑现这条主事件；不得只写摘要",
        })
    return tasks


def _self_test() -> int:
    failures: List[str] = []
    passed = [0]

    def check(label: str, condition: bool) -> None:
        passed[0] += 1
        if not condition:
            failures.append(label)

    plan = {"schema_version": 1, "chapters": [{"chapter": 1, "title": "旧契约",
            "source_spans": [{"chapter": 1, "start_line": 1, "end_line": 10}]}]}
    v2 = upgrade_plan_v2(plan)
    check("迁移不改入参", plan["schema_version"] == 1 and "pipeline" not in plan)
    check("迁移保留旧字段", v2["chapters"][0]["title"] == "旧契约")
    check("v1 计划不被伪装成 v2", v2["schema_version"] == 1)
    check("补齐可选字段",
          all(key in v2["chapters"][0] for key in CHAPTER_CONTRACT_V2_FIELDS))
    check("迁移幂等", upgrade_plan_v2(v2) == v2)

    chs = [{"chapter": 1, "plot_points": ["a", "b", "c"]},
           {"chapter": 2, "plot_points": ["a", "b", "c", "d", "e"]}]
    check("情节点密度判 FAIL", any(row["code"] == "chapter.plot_point_density"
                                    for row in plot_point_issues(chs)))
    check("达标章不误报", plot_point_issues(
        [{"chapter": 1, "plot_points": ["a", "b", "c", "d", "e"]}]) == [])

    repeated = [{"chapter": i, "conflict_signature": {"pressure_pattern": "被轻视",
                                                      "resolution_pattern": "打脸"}}
                for i in range(1, 5)]
    check("连续三章同公式被拦", any(row["code"] == "chapter.signature_window"
                                    for row in signature_issues(repeated)))
    check("全剧配额被提示", any(row["code"] == "chapter.signature_quota"
                                for row in signature_issues(repeated)))
    check("反捧杀命中", "整体不错" in anti_praise("整体不错，建议再丰富一点"))
    check("具体意见不误杀", anti_praise("第 2 场缺反制，应补张超当众宣读处分") == [])

    tasks = contract_gap_tasks({"goal": "保住凝气丹", "exit_state": "公开决裂",
                                "major_beats": ["拔剑"]}, "拔剑", lambda c, v: v in c)
    fields = [task["field"] for task in tasks]
    check("契约缺口产出补写任务", "goal" in fields and "exit_state" in fields)
    check("已兑现字段不再补写", "major_beats[1]" not in fields)
    advice = repair_advice(chs[:1])
    check("低密度计划给出可执行改写", advice["needs_replan"]
          and any(row["action"] == "add_plot_points" for row in advice["actions"]))
    check("达标计划不误报重排", not repair_advice(
        [{"chapter": 1, "plot_points": ["a", "b", "c", "d", "e"]}])["needs_replan"])

    import shutil
    ledger_root = tempfile.mkdtemp(prefix="script-pipeline-ledgers-")
    try:
        save_ledgers(ledger_root, {"events": [{"id": "EV-001"}],
                                   "hooks": [{"id": "HK-001", "status": "paid_off"}],
                                   "continuity": {"characters": {"甲": "重伤"}}})
        reloaded = load_ledgers(ledger_root)
        check("数组账本可回读", reloaded["events"] == [{"id": "EV-001"}])
        check("钩子核销状态不丢", reloaded["hooks"][0]["status"] == "paid_off")
        check("对象账本不受影响", reloaded["continuity"]["characters"]["甲"] == "重伤")
    finally:
        shutil.rmtree(ledger_root, ignore_errors=True)

    if failures:
        print("FAIL %d" % len(failures))
        for label in failures:
            print("  - " + label)
        return 1
    print("script_pipeline self-test: %d checks passed" % passed[0])
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="章节卡契约层")
    parser.add_argument("--self-test", action="store_true", help="跑内置反证")
    args = parser.parse_args()
    if args.self_test:
        return _self_test()
    parser.print_help()
    return 0
