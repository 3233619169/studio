#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""六阶段编剧链契约层（S-SCRIPT-PIPELINE@1）。

对齐 manju-laoli-skill / sd-script-engine 的六阶段编剧链，但只保留能映射到
本地数据契约的部分：阶段状态机、分集卡契约字段、锁稿门、三本账、以及四类
**纯计算**判据。本模块不调模型、不写正文、不渲染提示词。

为什么单独成层（2026-11-11 重构）：
    旧链路把「模型只交 boundaries → 代码按 accept 数机械切集」当成唯一规划
    形态，集数由断点数决定、每集契约字段随断点表一起退化；实测同一本
    2964 字原文被拆成 2/2/3 集，某集 estimated_seconds=15 却挂 target=90，
    剧本只吃这一薄片原文 → 正文缩水。六阶段链要求「精确集数 + 完整分集卡 +
    因果与关系表 + 逐字段兑现」，这些判据必须有一处唯一真源。

设计约束：
- **纯标准库、零项目内 import**：``drama_core`` 顶层拉起 build_h3 / check_script
  等整条渲染链，契约层若依赖它会形成 import 环；这里自带两行原子写。
- 状态写 ``<project>/.studio/script_pipeline_state.json``，不覆盖
  ``episode_plan.json``；后者只按 ``upgrade_plan_v2`` 增补可选字段。
- 只加字段、不删字段：存量 projects/2、6、12 与 golden 不需重算。
- 语义落点**永不判死整集**：见 ``contract_gap_tasks`` 的说明。
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import fsio
import tempfile
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


def _read_text(path: str) -> str:
    """读文本，失败返回空串（实现在 `fsio.read_text`）。"""
    return fsio.read_text(path, swallow_decode=True)


def _write_atomic(path: str, text: str) -> None:
    """原子写：实现在 `fsio.write_atomic`（全项目唯一口径）。"""
    fsio.write_atomic(path, text)

STATE_FILE = os.path.join(".studio", "script_pipeline_state.json")
STATE_SCHEMA_VERSION = 2
PLAN_SCHEMA_VERSION = 2

# ── 六阶段与状态机 ────────────────────────────────────────────────────────
STAGES: Tuple[Tuple[str, str], ...] = (
    ("source", "来源登记"),
    ("ip", "IP 与角色开发"),
    ("story", "全剧开发圣经"),
    ("episodes", "分集规划"),
    ("script", "正式剧本"),
    ("review", "圆桌审核"),
)
STAGE_IDS: Tuple[str, ...] = tuple(stage for stage, _ in STAGES)
STAGE_LABELS: Dict[str, str] = dict(STAGES)

NOT_STARTED = "NOT_STARTED"
IN_PROGRESS = "IN_PROGRESS"
AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
AWAITING_USER_DECISION = "AWAITING_USER_DECISION"
LOCKED = "LOCKED"
STALE = "STALE"
BLOCKED = "BLOCKED"
STATUSES = (NOT_STARTED, IN_PROGRESS, AWAITING_CONFIRMATION,
            AWAITING_USER_DECISION, LOCKED, STALE, BLOCKED)

# 允许直接推进到的状态；LOCKED 只能由 gate() 写入。
_ADVANCE_ALLOWED = (IN_PROGRESS, AWAITING_CONFIRMATION, AWAITING_USER_DECISION,
                    BLOCKED)


def blank_state() -> Dict[str, Any]:
    """全新项目的阶段状态。所有阶段 NOT_STARTED，无任何锁定版本。"""
    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "stages": {stage: {"status": NOT_STARTED, "version": "",
                           "failure_flags": [], "updated_at": ""}
                   for stage in STAGE_IDS},
        "mode": "STEPWISE",
        "episode_count_mode": "",
        "source_scope": "",
        "locked_versions": {},
        "review_decisions": [],
    }


def load_state(project_dir: str) -> Dict[str, Any]:
    """读阶段状态；文件不存在 / 损坏时返回 blank_state，不抛错、不写盘。"""
    path = os.path.join(project_dir, STATE_FILE)
    if not os.path.isfile(path):
        return blank_state()
    try:
        data = json.loads(_read_text(path))
    except (OSError, ValueError, TypeError):
        return blank_state()
    if not isinstance(data, dict) or not isinstance(data.get("stages"), dict):
        return blank_state()
    if int(data.get("schema_version") or 1) > STATE_SCHEMA_VERSION:
        # 未知的高版本不静默按低版本解析（沿用 P5 快照版本的处置口径）。
        state = blank_state()
        state["unreadable"] = True
        return state
    state = blank_state()
    state.update({key: value for key, value in data.items()
                  if key in ("mode", "episode_count_mode", "source_scope",
                             "locked_versions", "review_decisions")})
    for stage, row in data["stages"].items():
        if stage in STAGE_IDS and isinstance(row, dict):
            merged = dict(state["stages"][stage])
            merged.update({key: value for key, value in row.items()
                           if key in ("status", "version", "failure_flags",
                                      "updated_at")})
            if merged["status"] not in STATUSES:
                merged["status"] = NOT_STARTED
            state["stages"][stage] = merged
    state["schema_version"] = int(data.get("schema_version") or 1)
    return state


def save_state(project_dir: str, state: Dict[str, Any]) -> str:
    """原子落盘，返回状态文件路径。"""
    path = os.path.join(project_dir, STATE_FILE)
    payload = dict(state)
    payload["schema_version"] = STATE_SCHEMA_VERSION
    _write_atomic(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return path


def set_stage_status(project_dir: str, stage: str, status: str, *,
                     version: str = "", failure_flags: Optional[Sequence[str]] = None,
                     state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """写一个阶段状态；status 非法或阶段不存在抛 ValueError。"""
    if stage not in STAGE_IDS:
        raise ValueError("未知阶段：%s" % stage)
    if status not in _ADVANCE_ALLOWED:
        raise ValueError("状态 %s 不能由 set_stage_status 直接写入（请用 gate）" % status)
    current = state if state is not None else load_state(project_dir)
    row = dict(current["stages"][stage])
    row["status"] = status
    if version:
        row["version"] = version
    if failure_flags is not None:
        row["failure_flags"] = [str(flag) for flag in failure_flags]
    if status == LOCKED:
        row["failure_flags"] = []
    current["stages"][stage] = row
    return current


def gate(project_dir: str, stage: str, *, version: str = "",
         state: Optional[Dict[str, Any]] = None) -> Tuple[bool, List[str], Dict[str, Any]]:
    """锁定阶段：检查上游全部 LOCKED 且本阶段 failure_flags 为空。

    返回 ``(ok, errors, state)``。ok=True 时 state 里该阶段已被置为 LOCKED
    **但尚未写盘**——调用方决定何时 save_state，避免「校验过了却没落盘」。
    """
    current = state if state is not None else load_state(project_dir)
    if stage not in STAGE_IDS:
        return False, ["未知阶段：%s" % stage], current
    errors: List[str] = []
    index = STAGE_IDS.index(stage)
    for upstream in STAGE_IDS[:index]:
        row = current["stages"].get(upstream) or {}
        if row.get("status") != LOCKED:
            errors.append("上游阶段「%s」未锁定（当前 %s）"
                          % (STAGE_LABELS[upstream], row.get("status", NOT_STARTED)))
    flags = list(current["stages"][stage].get("failure_flags") or [])
    if flags:
        errors.append("本阶段仍有 %d 条失败标记：%s" % (len(flags), "；".join(flags[:3])))
    if errors:
        return False, errors, current
    row = dict(current["stages"][stage])
    row["status"] = LOCKED
    row["failure_flags"] = []
    if version:
        row["version"] = version
        current.setdefault("locked_versions", {})[stage] = version
    current["stages"][stage] = row
    return True, [], current


def mark_stale(project_dir: str, changed_stage: str, *,
               state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """锁定输入变更后，把该阶段及其所有下游传播为 STALE（不静默沿用旧版本）。"""
    if changed_stage not in STAGE_IDS:
        raise ValueError("未知阶段：%s" % changed_stage)
    current = state if state is not None else load_state(project_dir)
    index = STAGE_IDS.index(changed_stage)
    for stage in STAGE_IDS[index:]:
        row = dict(current["stages"][stage])
        if row["status"] != NOT_STARTED:
            row["status"] = STALE
        current["stages"][stage] = row
    return current


def upstream_ready(state: Dict[str, Any], stage: str) -> bool:
    """该阶段的所有上游是否都已 LOCKED。"""
    if stage not in STAGE_IDS:
        return False
    return all((state["stages"].get(key) or {}).get("status") == LOCKED
               for key in STAGE_IDS[:STAGE_IDS.index(stage)])


def reconcile_with_evidence(state: Dict[str, Any],
                            evidence: Dict[str, bool]) -> Tuple[Dict[str, Any], List[str]]:
    """读侧虚拟回填：把「磁盘已有产物但状态文件没记」的阶段显示为进行中。

    存量项目（以及六阶段链接入前生成的剧目）从没写过
    ``script_pipeline_state.json``，但原著、分集计划、正文、剧本都在盘上。
    面板若照状态文件直读，会把一个已经写完 3 集的项目显示成六格「未开始」——
    那才是假进度。

    铁律（与「先修再审、不编造」同一口径）：
    - **只**处理 ``NOT_STARTED``；已有 LOCKED / STALE / BLOCKED / AWAITING_*
      等任何显式决策一律原样保留，绝不覆盖、绝不伪造定稿。
    - 回填结果只给**展示层**：不写盘、不进 ``gate`` / ``upstream_ready``
      的判据，锁稿门仍按状态文件的真实值把关。
    - 返回 ``(view_state, inferred_ids)``；入参 ``state`` 不被修改。

    ``evidence`` 由调用方按磁盘产物构造（契约层不认识项目目录结构）。
    """
    view = copy.deepcopy(state) if isinstance(state, dict) else blank_state()
    stages = view.get("stages")
    if not isinstance(stages, dict):
        return view, []
    inferred: List[str] = []
    for stage in STAGE_IDS:
        if not evidence.get(stage):
            continue
        row = stages.get(stage)
        if not isinstance(row, dict) or row.get("status") != NOT_STARTED:
            continue
        updated = dict(row)
        updated["status"] = IN_PROGRESS
        stages[stage] = updated
        inferred.append(stage)
    return view, inferred


# ── 分集卡契约（schema v2） ───────────────────────────────────────────────
# 老李阶段④「逐集卡」字段；本地原有的 ep / source_spans / target_seconds /
# major_beats 等一律保留，这里只列新增的**可选**字段。
# 注意：local_payoff / exit_state / next_episode_first_action 已在
# episode_plan.BOUNDARY_CONTRACT_FIELDS 里，这里不重复登记。
EPISODE_CONTRACT_V2_FIELDS: Tuple[str, ...] = (
    "episode_thesis",            # 本集命题（观众能复述的一句话）
    "one_sentence_recall",       # 冷启动观众复述
    "comprehension_contract",    # 谁想做什么 / 阻力 / 换策 / 结果
    "retention_contract",        # 局部兑现 + 下一集点击理由
    "primary_events",            # 事件 ID 列表（唯一主归属）
    "callbacks",                 # 本集回扣的伏笔 / 钩子 ID
    "emotion_curve",             # 进入 / 累积 / 转折 / 兑现 / 余味（0~10）
    "conflict_signature",        # pressure_pattern × resolution_pattern
    "causality_table",           # 人物关系矩阵 + 逐场前因/触发/后果
    "plot_points",               # 情节点（≥5/集，15 秒段 ≥1）
    "transition_as_beat",        # 相邻场过渡设计（动作桥 / 空镜 / 声音桥）
    "hook_id",                   # 主钩子 ID（与 HOOK_LEDGER 对账）
    "payoff_episode",            # 兑现集号
    "source_trace",              # 来源证据
    "planning_rationale",        # 精确集数选择理由（容量差异说明）
)
# strict JSON schema 下所有字段都要 required，统一用「字符串数组」或「可空字符串」
# 两种形状，避免嵌套 object 又要写第二份 required 表。
STAGED_LIST_FIELDS: Tuple[str, ...] = (
    "comprehension_contract", "retention_contract", "primary_events",
    "callbacks", "emotion_curve", "causality_table", "plot_points",
    "transition_as_beat",
)
STAGED_TEXT_FIELDS: Tuple[str, ...] = tuple(
    field for field in EPISODE_CONTRACT_V2_FIELDS if field not in STAGED_LIST_FIELDS)

# 剧本必须逐项兑现的字段（顺序即审稿顺序）。
CONTRACT_CLAIM_FIELDS: Tuple[str, ...] = (
    "goal", "opposition", "first_strategy", "turn", "local_payoff",
    "exit_state", "next_episode_first_action",
)

# 锁稿门：本地可机检的 12 项（老李 25 项里其余属语义/人工审稿，不冒充机检）。
LOCK_GATES: Tuple[str, ...] = (
    "source_coverage", "episode_plan_fidelity", "scene_causality",
    "active_opposition", "visible_cost_or_consequence", "local_payoff",
    "exit_state", "next_episode_first_action", "audience_comprehension",
    "standalone_episode", "adjacent_episode_bridge", "metadata_stripped_read",
)
GATE_PASS = "PASS"
GATE_FAIL = "FAIL"
GATE_WAIVED = "WAIVED"


def upgrade_plan_v2(plan: Dict[str, Any]) -> Dict[str, Any]:
    """把存量 episode_plan.json 升到 v2：只补可选字段，不动任何已有键。

    返回**新对象**（深拷贝），不修改入参。已是 v2 时逐字节等价。这样存量项目
    与 golden 都无需重算。

    **绝不把 v1 改成 v2**：``episode_plan.migrate_legacy_plan`` 以
    ``schema_version >= SCHEMA_VERSION`` 为「已迁移」判据，读侧若把旧计划伪装成
    v2，真正的 v1→v2 迁移会被跳过、``validate_plan`` 的 v2 严格项也会被绕过。
    因此只在字段缺失时补一个版本号，已有版本一律原样保留。
    """
    upgraded = copy.deepcopy(plan) if isinstance(plan, dict) else {}
    if "schema_version" not in upgraded:
        upgraded["schema_version"] = PLAN_SCHEMA_VERSION
    if "pipeline" not in upgraded:
        upgraded["pipeline"] = {"stages": list(STAGE_IDS),
                                "contract_fields": list(EPISODE_CONTRACT_V2_FIELDS)}
    episodes = upgraded.get("episodes")
    if isinstance(episodes, list):
        for item in episodes:
            if not isinstance(item, dict):
                continue
            for key in EPISODE_CONTRACT_V2_FIELDS:
                if key in item:
                    continue
                item[key] = [] if key in STAGED_LIST_FIELDS else ""
    return upgraded


# ── 三本账（事件 / 钩子 / 连续性） ────────────────────────────────────────
def blank_ledgers() -> Dict[str, Any]:
    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "events": [],       # {id, source_trace, summary, must_keep, primary_episode}
        "hooks": [],        # {id, planted_episode, payoff_episode, status, question}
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
UNDER_RATIO = 0.50     # estimated < target × 0.50 → 本集内容不足
OVER_RATIO = 1.80      # estimated > target × 1.80 → 本集超载
PLOT_POINTS_MIN = 5    # 单集 ≥5 个情节点（老李 阶段④ 六铁律之六）
SIGNATURE_TOTAL_MAX = 3
SIGNATURE_WINDOW = 3


def duration_balance(episodes: Sequence[Dict[str, Any]]) -> List[Dict[str, str]]:
    """集数/时长失衡硬判据：每集 estimated_seconds 与 target_seconds 对账。

    实测反例：projects/6 第 2 集 estimated=15.0 / target=90.0 仍被判 ready。
    issues 中 level=FAIL 的条目应由 ``episode_plan.validate_plan`` 升为硬错误。
    """
    issues: List[Dict[str, str]] = []
    rows: List[Tuple[Any, float, float, float]] = []
    for index, item in enumerate(episodes or [], 1):
        if not isinstance(item, dict):
            continue
        ep = item.get("ep") or index
        try:
            target = float(item.get("target_seconds") or 0)
            estimated = float(item.get("estimated_seconds") or 0)
        except (TypeError, ValueError):
            continue
        if target <= 0 or estimated <= 0:
            continue
        rows.append((ep, target, estimated, estimated / target))

    # 短篇被硬拆成多集是实测主因（2964 字原文 → 2 集，估计 49.9s + 15.0s，
    # 目标却都是 90s）。逐集报「欠载」会逼模型把同一段戏反复注水，正确的判据
    # 是「全剧总容量撑不起这么多集」——只报一条，建议合并，其余降级为 WARN。
    if len(rows) > 1 and rows:
        total_estimated = sum(row[2] for row in rows)
        total_target = sum(row[1] for row in rows)
        if total_target > 0 and total_estimated / total_target < UNDER_RATIO + 0.15:
            issues.append({
                "level": "FAIL", "code": "episode.total_underfilled",
                "message": "全剧估计总时长 %.1f 秒，%.0f 集目标合计 %.1f 秒："
                           "原文容量撑不起这个集数，应合并集数或调低单集目标时长，"
                           "不得把一段连续行动腰斩成多个半集来凑数"
                           % (total_estimated, len(rows), total_target),
            })
            for ep, target, estimated, ratio in rows:
                if ratio < UNDER_RATIO:
                    issues.append({
                        "level": "WARN", "code": "episode.underfilled", "ep": str(ep),
                        "message": "第 %s 集估计 %.1f 秒 / 目标 %.1f 秒（总容量不足的下游表现）"
                                   % (ep, estimated, target),
                    })
            return issues

    for ep, target, estimated, ratio in rows:
        if ratio < UNDER_RATIO:
            issues.append({
                "level": "FAIL", "code": "episode.underfilled", "ep": str(ep),
                "message": "第 %s 集估计 %.1f 秒 / 目标 %.1f 秒（%.0f%%）："
                           "原文区间过薄，应与相邻集合并或重新分集，不得硬写"
                           % (ep, estimated, target, ratio * 100),
            })
        elif ratio > OVER_RATIO:
            issues.append({
                "level": "FAIL", "code": "episode.overloaded", "ep": str(ep),
                "message": "第 %s 集估计 %.1f 秒 / 目标 %.1f 秒（%.0f%%）："
                           "本集装不下，应拆成两集，不得删内容硬塞"
                           % (ep, estimated, target, ratio * 100),
            })
        elif ratio < 0.75 or ratio > 1.35:
            issues.append({
                "level": "WARN", "code": "episode.imbalance", "ep": str(ep),
                "message": "第 %s 集估计 %.1f 秒 / 目标 %.1f 秒，偏离目标较多"
                           % (ep, estimated, target),
            })
    return issues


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


def plot_point_issues(episodes: Sequence[Dict[str, Any]]) -> List[Dict[str, str]]:
    issues: List[Dict[str, str]] = []
    for index, item in enumerate(episodes or [], 1):
        if not isinstance(item, dict):
            continue
        ep = item.get("ep") or index
        count = plot_point_count(item)
        if count and count < PLOT_POINTS_MIN:
            issues.append({
                "level": "FAIL", "code": "episode.plot_point_density",
                "ep": str(ep),
                "message": "第 %s 集只有 %d 个情节点（下限 %d）："
                           "剧情会跳太快，须补前因/过渡或重排分集"
                           % (ep, count, PLOT_POINTS_MIN),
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


def signature_issues(episodes: Sequence[Dict[str, Any]]) -> List[Dict[str, str]]:
    """冲突签名去重：连续三集同公式 + 全剧同公式配额（老李 §5.8 四条铁律）。"""
    issues: List[Dict[str, str]] = []
    rows = [item for item in (episodes or []) if isinstance(item, dict)]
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
                "level": level, "code": "episode.signature_window",
                "message": "第 %d~%d 集连续使用同一冲突公式「%s」，必须重排"
                           % (start + 1, start + SIGNATURE_WINDOW, window[0][0]),
            })
    sig_values = [sig for sig, _ in clean]
    for sig, count in sorted({s: sig_values.count(s) for s in set(sig_values)}.items()):
        if count > SIGNATURE_TOTAL_MAX:
            issues.append({
                "level": "WARN", "code": "episode.signature_quota",
                "message": "冲突公式「%s」全剧出现 %d 次（上限 %d）"
                           % (sig, count, SIGNATURE_TOTAL_MAX),
            })
    return issues


def repair_advice(episodes: Sequence[Dict[str, Any]], *, source_chars: int = 0,
                  target_seconds: float = 90.0) -> Dict[str, Any]:
    """把 staged 硬判据翻译成**可执行**的重排建议，而不是一句「建议重排」。

    实测事故：同一本 2964 字原文被拆成 2/3 集，某集 estimated=15s / target=90s，
    旧链路只给 WARN，用户既不知道该改成几集、也不知道该改分集还是改剧本。
    这里给出：动作列表、按真实估计时长折算的建议集数、以及一句大白话原因。
    """
    rows = [item for item in (episodes or []) if isinstance(item, dict)]
    issues = (duration_balance(rows) + plot_point_issues(rows)
              + signature_issues(rows))
    fail = [row for row in issues if row.get("level") == "FAIL"]
    actions: List[Dict[str, str]] = []
    codes = {str(row.get("code") or "") for row in fail}
    estimated = 0.0
    targets = 0.0
    for item in rows:
        try:
            estimated += float(item.get("estimated_seconds") or 0)
            targets += float(item.get("target_seconds") or 0)
        except (TypeError, ValueError):
            continue
    per_episode = float(target_seconds or 90.0)
    suggested = max(1, int(round(estimated / per_episode))) if estimated > 0 else 0
    if "episode.total_underfilled" in codes or "episode.underfilled" in codes:
        actions.append({"action": "merge_episodes",
                        "detail": "把相邻半集合并，或把单集目标时长调低到原文撑得住的值；"
                                  "不要靠注水凑时长"})
    if "episode.overloaded" in codes:
        actions.append({"action": "split_episode",
                        "detail": "把超载的一集按完整故事单元拆成两集，不要删内容硬塞"})
    if "episode.plot_point_density" in codes:
        actions.append({"action": "add_plot_points",
                        "detail": "补前因 / 反制 / 换策 / 过渡戏，每集至少 5 个情节点"})
    if "episode.signature_window" in codes:
        actions.append({"action": "reorder_conflicts",
                        "detail": "连续三集换了压力模式与解决模式，别重复同一套打脸公式"})
    if not actions:
        return {"needs_replan": False, "actions": [], "suggested_episode_count": 0,
                "message": "分集卡判据通过，无需重排", "source_chars": int(source_chars or 0)}
    return {
        "needs_replan": True,
        "actions": actions,
        "suggested_episode_count": suggested,
        "message": "当前 %d 集共估 %.0f 秒（目标合计 %.0f 秒），"
                   "按单集 %.0f 秒折算建议 %d 集；%s"
                   % (len(rows), estimated, targets, per_episode, suggested,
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
    """生成「定点补写任务」，而不是判死整集。

    ``covered`` 是调用方注入的证据判定函数 ``(corpus, value) -> bool``，
    复用 ``script_completeness._covered_terms``，本模块不复制第二套词表。

    为什么不把落点缺失升为 FAIL：script_completeness 的 docstring 已记录
    真实事故——同一剧情不同措辞就匹配不上，判死整集曾导致「同一集连续失败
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


def lock_gate_report(checks: Dict[str, bool],
                     waived: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """锁稿质量门汇总：缺的判据不算通过（与 drama_core 的 coverage 口径一致）。"""
    waived_set = set(waived or [])
    rows: Dict[str, str] = {}
    for gate_name in LOCK_GATES:
        if gate_name in waived_set:
            rows[gate_name] = GATE_WAIVED
        elif gate_name not in checks:
            rows[gate_name] = "SKIPPED"
        else:
            rows[gate_name] = GATE_PASS if checks[gate_name] else GATE_FAIL
    failed = [name for name, value in rows.items() if value == GATE_FAIL]
    skipped = [name for name, value in rows.items() if value == "SKIPPED"]
    return {"gates": rows, "failed": failed, "skipped": skipped,
            "can_lock": not failed and not skipped}


# ── CLI 自检 ──────────────────────────────────────────────────────────────
def _self_test() -> int:
    failures: List[str] = []
    passed = [0]

    def check(label: str, condition: bool) -> None:
        passed[0] += 1
        if not condition:
            failures.append(label)

    state = blank_state()
    check("全新状态六阶段全为 NOT_STARTED",
          all(row["status"] == NOT_STARTED for row in state["stages"].values()))
    ok, errors, _ = gate("", "episodes", state=state)
    check("上游未锁定不得进入分集", not ok and len(errors) == 3)
    for stage in STAGE_IDS[:3]:
        state = set_stage_status("", stage, IN_PROGRESS, state=state)
        ok, _, state = gate("", stage, version="v1", state=state)
        check("阶段 %s 可锁定" % stage, ok)
    check("上游三阶段锁定后可进分集", upstream_ready(state, "episodes"))
    state = mark_stale("", "ip", state=state)
    check("STALE 向下游已锁定阶段传播",
          state["stages"]["story"]["status"] == STALE)
    check("未开始阶段不被强标 STALE",
          state["stages"]["script"]["status"] == NOT_STARTED)
    check("STALE 不回传上游", state["stages"]["source"]["status"] == LOCKED)

    legacy = blank_state()
    legacy["stages"]["story"]["status"] = LOCKED
    legacy["stages"]["review"]["status"] = STALE
    view, inferred = reconcile_with_evidence(
        legacy, {"source": True, "ip": True, "story": True,
                 "episodes": True, "script": True, "review": True})
    check("证据只回填 NOT_STARTED 阶段",
          inferred == ["source", "ip", "episodes", "script"])
    check("已有锁稿不被证据覆盖", view["stages"]["story"]["status"] == LOCKED)
    check("已有 STALE 不被证据覆盖", view["stages"]["review"]["status"] == STALE)
    check("虚拟回填不写状态文件、不改入参",
          legacy["stages"]["source"]["status"] == NOT_STARTED)
    check("门禁仍按真实状态把关（证据不等于锁稿）",
          not upstream_ready(legacy, "script") and not upstream_ready(view, "script"))
    check("无证据时不产生任何回填",
          reconcile_with_evidence(blank_state(), {})[1] == [])

    plan = {"schema_version": 1, "episodes": [{"ep": 1, "title": "旧契约",
            "source_spans": [{"chapter": 1, "start_line": 1, "end_line": 10}]}]}
    v2 = upgrade_plan_v2(plan)
    check("迁移不改入参", plan["schema_version"] == 1 and "pipeline" not in plan)
    check("迁移保留旧字段", v2["episodes"][0]["title"] == "旧契约")
    check("v1 计划不被伪装成 v2", v2["schema_version"] == 1)
    check("补齐可选字段",
          all(key in v2["episodes"][0] for key in EPISODE_CONTRACT_V2_FIELDS))
    check("迁移幂等", upgrade_plan_v2(v2) == v2)

    eps = [{"ep": 1, "target_seconds": 90, "estimated_seconds": 15,
            "major_beats": ["a", "b"]},
           {"ep": 2, "target_seconds": 90, "estimated_seconds": 200,
            "major_beats": ["a", "b", "c", "d", "e"]}]
    codes = [row["code"] for row in duration_balance(eps)]
    check("欠载判 FAIL", "episode.underfilled" in codes)
    check("超载判 FAIL", "episode.overloaded" in codes)
    check("情节点密度判 FAIL", any(row["code"] == "episode.plot_point_density"
                                   for row in plot_point_issues(eps)))
    check("平衡集不误报", duration_balance(
        [{"ep": 1, "target_seconds": 90, "estimated_seconds": 88}]) == [])

    repeated = [{"ep": i, "conflict_signature": {"pressure_pattern": "被轻视",
                                                  "resolution_pattern": "打脸"}}
                for i in range(1, 5)]
    check("连续三集同公式被拦", any(row["code"] == "episode.signature_window"
                                    for row in signature_issues(repeated)))
    check("全剧配额被提示", any(row["code"] == "episode.signature_quota"
                                for row in signature_issues(repeated)))
    check("反捧杀命中", "整体不错" in anti_praise("整体不错，建议再丰富一点"))
    check("具体意见不误杀", anti_praise("第 2 场缺反制，应补张超当众宣读处分") == [])

    tasks = contract_gap_tasks({"goal": "保住凝气丹", "exit_state": "公开决裂",
                                "major_beats": ["拔剑"]}, "拔剑", lambda c, v: v in c)
    fields = [task["field"] for task in tasks]
    check("契约缺口产出补写任务", "goal" in fields and "exit_state" in fields)
    check("已兑现字段不再补写", "major_beats[1]" not in fields)
    report = lock_gate_report({"source_coverage": True})
    check("缺判据不算通过", not report["can_lock"] and report["skipped"])
    advice = repair_advice(eps[:1], target_seconds=90)
    check("失衡计划给出可执行重排", advice["needs_replan"]
          and any(row["action"] == "merge_episodes" for row in advice["actions"]))
    check("平衡计划不误报重排", not repair_advice(
        [{"ep": 1, "target_seconds": 90, "estimated_seconds": 90,
          "major_beats": ["a", "b", "c", "d", "e"]}])["needs_replan"])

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
    parser = argparse.ArgumentParser(description="六阶段编剧链契约层")
    parser.add_argument("--self-test", action="store_true", help="跑内置反证")
    parser.add_argument("--project", default="", help="项目目录（打印阶段状态）")
    args = parser.parse_args()
    if args.self_test:
        return _self_test()
    if args.project:
        state = load_state(args.project)
        for stage in STAGE_IDS:
            row = state["stages"][stage]
            print("%-10s %-24s %s" % (stage, STAGE_LABELS[stage], row["status"]))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
