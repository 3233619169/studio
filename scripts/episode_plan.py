#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：库文件，判据由 studio_server.py --self-test 与 tests/test_episode_plan.py 覆盖
"""Chapter-to-episode planning contract.

The planner is deliberately separate from script generation.  It creates an
editable candidate plan, records exact source spans, and provides the hard gate
used by the script writer.  Character counts are only a capacity hint; a model
proposes narrative boundaries and code promotes a plan to ``ready`` only after
deterministic source and contract validation.

Source spans carry an optional ``kind``: ``used`` (default; performed in this
episode) or ``deferred`` (postponed/compressed, but still registered with a
``reason`` so every source line stays traceable).  Deferred lines never count
towards an episode's capacity and never enter the episode's script context.
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import episode_budget
import novel_index
import script_pipeline


SCHEMA_VERSION = 2
# source_spans[].kind：used = 本集要用（缺省）；deferred = 本集延后/压缩，
# 但**仍必须登记区间与理由**，保证原著 100% 可追溯（A2）。
SPAN_KINDS = ("used", "deferred")
DEFAULT_SPAN_KIND = "used"
# ── 不可逆状态变化清单（state_changes）────────────────────────────────────────
# 集数必须由「数出来的不可逆状态变化」推出，而不是模型凭感觉给一个数。过去把这段
# 流程写在提示词的 5 步自查里，模型会在整段略过（用户实测连续三次「智能推荐」都只
# 得到 1 集 100 秒），所以改成**输出结构里的必填事实**：清单缺失、条目残缺、集数与
# 清单条数不自洽，一律在 validate_plan 判错并驱动重跑。
STATE_CHANGE_FIELDS = ("ordinal", "change", "evidence", "hook")
# 缺清单的报错文案（逐字冻结：studio_server 会把它喂回模型做修复轮）。
MISSING_STATE_CHANGES = (
    "没有列出「不可逆状态变化」清单（state_changes），无法判断集数依据")
# 合并豁免的判定口径：warnings 里任一字符串同时出现「合并」与
# （「状态变化」或「两处」）才算说明了合并理由——只写「合并」不够，必须点在
# 状态变化上，避免模型用一句泛泛的「合并」绕过硬门。
STATE_CHANGE_MERGE_WORD = "合并"
STATE_CHANGE_MERGE_SUBJECTS = ("状态变化", "两处")

# ── 两段式分集：段 1 模型只审查断点，段 2 代码机械切分 ──────────────────────
# 依据 laoli `sd-script-engine_references_episode-planning.md` §5.3 七问分集决策、
# §5.4 边界理由卡、§5.5「时长是结果不是切割尺」。**架构上的硬教训**（projects/6
# 现场）：让模型「一次同时做两件事」——①判断哪些点能当集尾 ②按这些点切集并写每集
# 内容——它做不到自洽：判了 3 个可接受断点，切的时候又凭感觉切成 2 集，候选还只从
# 第 87 行才扫起（没扫开头）。所以拆成两段：
#   段 1（模型·语义）：只交 `boundaries` 审查表（七问 + 三层理由 + accept/reject，
#        accept 条带本集契约字段）；**不再交 episodes / 集数**。
#   段 2（代码·执行）：`build_plan_from_boundaries` 按 accept 断点机械切 source_spans、
#        算集数、保证覆盖与连续性——代码不会算错。
# 集数因此恒等于 accept 条数；「候选分布」判据保留，它约束的是「模型有没有扫全文」，
# 而不是切分结果（切分已由代码保证）。
#
# 兼容：state_changes 的读取与旧校验**全部保留**（存量计划不得突然不可读）。
# 判定顺序见 `uses_boundary_contract`：新输出（带 boundaries 或其冗余副本）走新规则，
# 否则回退 state_changes 旧规则。`boundaries_v1`（模型自切集）计划仍可读。
# ── 规划模式：改编（默认） vs 忠实转写 ──────────────────────────────────────
# adapted（默认）：八段故事单元 + 十个契约字段 + v3 状态台阶，全部硬校验——
#   适合"改编短剧"的强结构产线。
# faithful（忠实转写）：只转形态不改写——模型仍按剧情单元提候选断点并扫全篇
#   （分布判据、三层理由、reject 数量下限全部保留），但十个契约字段、major_beats、
#   v3 状态台阶全部降为不校验；剧本侧台词逐字保留、不添加原文没有的反转/钩子。
# 旧计划没有 mode 字段 → 一律按 adapted 读，行为与改动前完全一致（零迁移）。
PLAN_MODE_ADAPTED = "adapted"
PLAN_MODE_FAITHFUL = "faithful"
PLAN_MODES = (PLAN_MODE_ADAPTED, PLAN_MODE_FAITHFUL)


def plan_mode(plan: Any) -> str:
    """读计划的规划模式；缺字段/脏值一律回退 adapted（旧计划零迁移）。"""
    if not isinstance(plan, dict):
        return PLAN_MODE_ADAPTED
    value = str(plan.get("mode") or "").strip().lower()
    return value if value in PLAN_MODES else PLAN_MODE_ADAPTED


def is_faithful(plan: Any) -> bool:
    return plan_mode(plan) == PLAN_MODE_FAITHFUL


BOUNDARY_CONTRACT_VERSION = "boundaries_v3"
LEGACY_BOUNDARY_CONTRACT_VERSIONS = ("boundaries_v1", "boundaries_v2")
# ── v3 断点判据：状态台阶分级 ────────────────────────────────────────────────
# 「不可逆状态变化」是单一口径，模型常把「同一动作被切两半」也当状态改变。v3 改为
# 交可核对的状态对与反事实：R1（代价可逆）/ R2（不可逆）才算集尾，R0（状态未变）
# 一律判错。Q1—Q7 降为模型自己的判断提纲，不再逐条落进 JSON。
STATE_RANKS = ("R1", "R2")
STATE_RANK_NONE = "R0"
BOUNDARY_V3_FIELDS = (
    "state_from", "state_to", "state_rank",
    "counterfactual", "rejected_alternative", "one_sentence_recall",
)
BOUNDARY_V3_REQUIRED = (
    "state_from", "state_to", "state_rank",
    "counterfactual", "rejected_alternative",
)
BOUNDARY_V3_ADVISORY = ("one_sentence_recall",)
# L3（人读）统一前缀：只进 warnings，不阻断落盘。
ADVISORY_PREFIX = "advisory:"
# 每条候选断点的必填字段（顺序即报错顺序；reject_reason 仅在 decision=reject 时必填）。
BOUNDARY_FIELDS = (
    "ordinal", "chapter", "at_line",
    "story_reason", "audience_reason", "continuity_reason",
    "q1", "q2", "q3", "q4", "q5", "q6", "q7",
)
# accept 条必须带齐的本集契约字段（与 _CONTRACT_KEYS / validate_plan 逐字段检查同源）。
# 它们由七问结果直接落成：q3→local_payoff、q4→exit_state、q6→hook、q7→下一集第一动作。
BOUNDARY_CONTRACT_FIELDS = (
    "title", "entering_state", "hook", "goal", "opposition", "first_strategy",
    "turn", "local_payoff", "exit_state", "next_episode_first_action",
)
# 本集至少几个节拍：一集只有一个节拍等于没有因果链，模型交空数组说明它没真正拆。
MIN_MAJOR_BEATS = 2
# 七问原文语义（与提示词同口径；报错/自测都从这里取，避免文案两处漂移）。
BOUNDARY_QUESTIONS = (
    "本集观众能用一句话说出主要发生了什么吗",
    "主角本集的目标、阻力、换策和结果完整吗",
    "观众已经获得哪一次局部兑现",
    "与开场相比，什么状态真实改变了",
    "断点之后出现的是新问题，还是同一动作被硬切",
    "观众为什么在意这个新问题，为什么现在就想知道",
    "下一集第一行动能否直接承接并开始兑现",
)
# 第 1—4 问答不出 → 断点不成立（laoli §5.3：优先合并或重排）。
BOUNDARY_BLOCKING_QUESTIONS = ("q1", "q2", "q3", "q4")
BOUNDARY_DECISIONS = ("accept", "reject")
# 缺清单的报错文案（逐字冻结：studio_server 会把它喂回模型做修复轮）。
MISSING_BOUNDARIES = "没有交出候选断点清单（boundaries），无法判断集数依据"
# laoli §5.4 逐字：「如果理由只是『这一段够 90 秒』『这里看起来刺激』『原著正好换章』，
# 边界不成立」。这些是**非故事理由**，命中即判错（不是警告）。
BOUNDARY_BANNED_REJECTION = re.compile(r"够\s*90\s*秒|90\s*秒|换章|字数|容量")
# 候选必须覆盖全文（不能只挑一个点）：首个候选落在前 30%、末个落在后 30%、
# 相邻候选相距不超过全文 40%。判据用**全文正文行数**（= 各章 line_count 之和，
# 与 source_spans 的行号口径一致）。
BOUNDARY_HEAD_RATIO = 0.30
BOUNDARY_TAIL_RATIO = 0.70
BOUNDARY_MAX_GAP_RATIO = 0.40
# 至少要有这么多条被拒绝的候选：逼模型真的比较过多个断点，而不是只交一个。
MIN_REJECTED_BOUNDARIES = 2
# v3 把「比较过」落在 state_from/state_to/rejected_alternative 上，拒绝条数降到 1。
MIN_REJECTED_BOUNDARIES_V3 = 1
# 集数上下限：与 ``episode_quota.QUOTA_MIN/QUOTA_MAX`` 同口径（1~10 集）。
# ⛔ 不能 import episode_quota —— 它 import episode_plan，会变成循环导入。
EPISODE_COUNT_MIN = 1
EPISODE_COUNT_MAX = 10
# 单集默认时长：**单一真源在 episode_budget**（90 秒）。这里只转发，不写 60/90 字面量——
# 过去这里另写了一份 60.0，与 episode_budget.EP_SECONDS 构成第二份真源，改一处另一处不跟。
DEFAULT_TARGET_SECONDS = episode_budget.EP_SECONDS_DEFAULT
MIN_SOURCE_CHARS = 1400
# 本集去空白字数低于「每集建议容量 × 该比例」时，validate_plan 只发 warning，不进 errors。
CAPACITY_UNDER_RATIO = 0.20
# 原文覆盖容差（F6/R9 分级）：模型输出的行边界误差——差一两行、章末空行、跨段重叠
# ——是常态。**逐章按行数**判定：某章的问题行数（漏行 + 重复覆盖）
# ``> floor(该章总行数 × COVERAGE_TOLERANCE_RATIO)`` 才判 error，否则只发 warning。
# 依据：偏差重排只能重跑最后一批，前几批的行边界误差改不到；把它当硬失败会让
# 「指定集数」几乎必然失败，方向错了。
# **口径是「按章」而不是「全文总量」**：一行的价值与小章的大小无关，**不允许用
# 大章的富余去抵消小章的缺口**（6 行短章漏 5 行只占全文 1%，但那是一整段剧情被
# 静默丢弃）。容差只容忍「章内边界行误差」；整章未分配恒 error，不参与该比例。
# 容忍行数 = max(1, floor(章行数 × 5%))：**至少容忍 1 行**边界误差。极短章
# （3 行漏 1 行）若按 floor 得 0，单行误差就会判死整个分集任务——短章里那一行
# 可能只是边界，也可能是唯一一句关键台词；没有证据区分时，让任务失败（用户要
# 重跑整链）比给一条 warning（审核时能看到）代价大得多。整章未分配与大比例
# 缺失仍恒 error，真正的丢剧情跑不掉。
COVERAGE_TOLERANCE_RATIO = 0.05
# 集间均衡（软提示）：最大集/最小集字数 > 该倍数时只发 warning（不拦，审核可见）。
CAPACITY_BALANCE_RATIO = 2.0
# 集间严重失衡（仍只是提示）：> 该倍数时 warning 文案加重，但不进 errors。
# 2026-11-10 晚重构（学 laoli「时长是结果不是尺」）：断点依据是**不可逆状态变化**，
# 不是字数均衡。当天上午把 >3 倍升成硬门后，projects/6 的 2164/462=4.7 倍自然断点
# 被强合并成 1 集——整篇挤进一集，剧本反而更单薄。字数失衡是「切点可能错了」的
# 信号，交给断点七问与人工审核判断，机械比例不判死。
EPISODE_IMBALANCE_MAX = 3.0
# 自报时长与「原文折算时长」相差达到该倍数时告警；动作戏可天然偏长，阈值故意放宽。
DURATION_CROSS_RATIO = 2.0
# 容量只从 episode_budget 的唯一换算入口派生（原文→对白→秒），
# 这里不写「字/秒」系数。口径见 docs/episode-capacity-contract.md。
DEFAULT_SOURCE_CHARS = int(round(
    episode_budget.chars_for_seconds(DEFAULT_TARGET_SECONDS)["source_chars"]))


def source_hash(text: str) -> str:
    normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def span_kind(span: Dict[str, Any]) -> str:
    """来源区间的归属类型。

    缺省 ``used``：旧 plan 的 span 没有 kind 字段，必须原样按「本集要用」
    处理，零迁移。取值统一小写，便于模型输出 ``USED`` / ``Deferred`` 时归一。
    """
    return str((span or {}).get("kind") or DEFAULT_SPAN_KIND).strip().lower()


def is_deferred(span: Dict[str, Any]) -> bool:
    """这段原文是否「本集延后/压缩」（不进入本集剧本，也不占集容量）。"""
    return span_kind(span) == "deferred"


def chapter_index(text: str) -> List[Dict[str, Any]]:
    normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []
    _name, hits, lines = novel_index.detect_chapters(normalized)
    if not hits:
        hits, lines = novel_index.split_by_chars(normalized, chunk_chars=3000)
    chapters = novel_index.build_chapters(hits, lines)
    raw_nums = [int(c.get("num") or 0) for c in chapters]
    has_duplicates = len(raw_nums) != len(set(raw_nums))
    result = []
    for idx, chapter in enumerate(chapters, 1):
        body_lines = str(chapter.get("body") or "").splitlines()
        ch_num = idx if has_duplicates else int(chapter.get("num") or idx)
        result.append({
            "num": ch_num,
            "title": str(chapter.get("title") or "").strip() or "未命名章节",
            "chars": int(chapter.get("chars") or 0),
            "start": int(chapter.get("start") or 0),
            "end": int(chapter.get("end") or 0),
            "line_count": len(body_lines),
            "source_hash": source_hash(str(chapter.get("body") or "")),
            "body": str(chapter.get("body") or ""),
        })
    return result


def source_index(chapters: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{k: chapter[k] for k in ("num", "title", "chars", "line_count", "source_hash")}
            for chapter in chapters]


def migrate_legacy_plan(plan: Dict[str, Any], source_text: str) -> Dict[str, Any]:
    """Upgrade a v1 plan only when its exact source snapshot is available."""
    migrated = dict(plan or {})
    if int(migrated.get("schema_version") or 0) >= SCHEMA_VERSION:
        migrated["episode_count"] = len(migrated.get("episodes") or [])
        migrated.pop("target_episodes", None)
        migrated.pop("capacity", None)
        if source_text and str(migrated.get("source_hash") or "") == source_hash(source_text):
            actual = {int(row["num"]): row for row in chapter_index(source_text)}
            for row in migrated.get("source_index") or []:
                if not isinstance(row, dict):
                    continue
                source_row = actual.get(int(row.get("num") or 0))
                if source_row and not row.get("source_hash"):
                    row["source_hash"] = source_row["source_hash"]
        return migrated
    if not source_text or str(migrated.get("source_hash") or "") != source_hash(source_text):
        migrated["schema_version"] = SCHEMA_VERSION
        migrated["episode_count"] = len(migrated.get("episodes") or [])
        migrated.pop("target_episodes", None)
        migrated.pop("capacity", None)
        migrated["status"] = "stale"
        migrated["stale_reason"] = "旧版计划缺少章节指纹，且无法验证其原始来源版本；请全量重新规划"
        migrated["migration_state"] = "source_unverified"
        return migrated
    migrated["schema_version"] = SCHEMA_VERSION
    migrated["source_index"] = source_index(chapter_index(source_text))
    migrated["episode_count"] = len(migrated.get("episodes") or [])
    migrated.pop("target_episodes", None)
    migrated.pop("capacity", None)
    migrated.pop("migration_state", None)
    return migrated


def append_source_scope(plan: Dict[str, Any], text: str) -> Dict[str, Any]:
    """Validate append-only source growth and identify newly added chapters."""
    errors: List[str] = []
    current_chapters = chapter_index(text)
    current_index = source_index(current_chapters)
    previous_index = [row for row in (plan.get("source_index") or []) if isinstance(row, dict)]
    if not previous_index:
        errors.append("旧计划没有章节索引，不能安全续接；请全量重新规划")
    if len(current_index) < len(previous_index):
        errors.append("原文删除了已有章节，不能按追加模式续接")
    for position, old in enumerate(previous_index):
        if position >= len(current_index):
            break
        new = current_index[position]
        old_hash = str(old.get("source_hash") or "")
        if not old_hash:
            errors.append("旧计划缺少第 %s 章来源指纹，不能安全续接" % old.get("num", position + 1))
        elif (int(old.get("num") or 0) != int(new.get("num") or 0) or
              old_hash != str(new.get("source_hash") or "")):
            errors.append("既有章节内容或顺序已变化（第 %s 章），需要全量重新规划" % old.get("num", position + 1))
    return {
        "ok": not errors,
        "errors": errors,
        "source_index": current_index,
        "new_chapters": current_chapters[len(previous_index):] if not errors else [],
        "existing_chapters": len(previous_index),
    }


def _positive_int(value: Any) -> Optional[int]:
    """把「正整数」输入归一成 int；其余（bool / 小数 / 字符串 / 非正数）返回 None。

    ``bool`` 是 ``int`` 的子类，``True`` 会被当成 1 集——先挡掉，避免把开关值
    误读成集数。这里刻意不接受 ``"12"``：集数由请求解析层（``parse_episode_count``）
    负责转换，这一层只做纯判定。
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and value.is_integer() and value > 0:
        return int(value)
    return None


def _state_change_entry(raw: Any) -> Dict[str, Any]:
    """把一条「不可逆状态变化」归一成四字段。

    字段缺失保留空串 / ``None``：由 ``state_change_errors`` 逐条点名，**不在这里
    猜内容**。``ordinal`` 只接受正整数（含整数浮点与纯数字字符串），非法值留
    ``None``——把 ``"三"`` 之类的垃圾静默转成 1 会让「第几条缺什么」失去意义。
    """
    if not isinstance(raw, dict):
        return {}
    ordinal = _positive_int(raw.get("ordinal"))
    if ordinal is None:
        text = str(raw.get("ordinal") or "").strip()
        if text.isdigit() and int(text) > 0:
            ordinal = int(text)
    return {
        "ordinal": ordinal,
        "change": str(raw.get("change") or "").strip(),
        "evidence": str(raw.get("evidence") or "").strip(),
        "hook": str(raw.get("hook") or "").strip(),
    }


def normalize_state_changes(value: Any) -> List[Dict[str, Any]]:
    """``state_changes`` 归一：非数组 → ``[]``，逐条过 ``_state_change_entry``。"""
    if not isinstance(value, list):
        return []
    return [_state_change_entry(row) for row in value]


def plan_state_changes(plan: Dict[str, Any]) -> List[Dict[str, Any]]:
    """计划里的状态变化清单：**顶层优先，缺省时由各集条目聚合**。

    为什么要聚合：``studio_server`` 的分集链路把模型结构化结果拆开，只把
    ``episodes`` 交回 ``build_semantic_plan``（顶层字段在 ``batch_rows`` 里被丢弃），
    所以每集的 ``state_changes`` 是同一份事实在落盘后唯一还能到达校验的载体。
    读取侧聚合保证「清单」不会因为链路丢字段而凭空消失，否则降级路径会 fail-open。

    去重键是四字段元组：模型按提示词把本集覆盖的条目原样复制进各集时，跨集不会
    重复；同一条被误抄两次也只算一处。
    """
    if not isinstance(plan, dict):
        return []
    if "state_changes" in plan:
        return normalize_state_changes(plan.get("state_changes"))
    aggregated: List[Dict[str, Any]] = []
    seen = set()
    for item in plan.get("episodes") or []:
        if not isinstance(item, dict):
            continue
        for entry in normalize_state_changes(item.get("state_changes")):
            key = (entry["ordinal"], entry["change"], entry["evidence"], entry["hook"])
            if key in seen:
                continue
            seen.add(key)
            aggregated.append(entry)
    return aggregated


def _text_list(value: Any) -> List[str]:
    """把模型给的数组归一成字符串数组（条目可以是字符串或 {text/summary/name}）。

    与 ``_canonical_model_episode`` 的 ``text_list`` 同口径：这里不复用后者，
    因为那是「单集」归一，语义所属不同；两条路径都只做同样的三种别名读取。
    """
    if not isinstance(value, list):
        return []
    result: List[str] = []
    for entry in value:
        if isinstance(entry, dict):
            text = entry.get("text") or entry.get("summary") or entry.get("name")
        else:
            text = entry
        if str(text or "").strip():
            result.append(str(text).strip())
    return result


def _boundary_entry(raw: Any) -> Dict[str, Any]:
    """把一条候选断点归一成固定字段（缺什么留空，由校验点名，不猜内容）。

    ``ordinal`` / ``chapter`` / ``at_line`` 只接受正整数（含整数浮点与纯数字字符串）；
    ``decision`` 归一成小写（``ACCEPT`` → ``accept``）；其余字段一律 strip 成字符串。
    ``accept`` 条另带本集契约字段（title / 十项契约 / major_beats）：段 2 的代码切分
    要直接从这份审查结果落成每集内容，所以字段必须在这里活下来（不能被归一丢掉）。
    """
    if not isinstance(raw, dict):
        return {}

    def positive(name: str) -> Optional[int]:
        value = _positive_int(raw.get(name))
        if value is None:
            text = str(raw.get(name) or "").strip()
            if text.isdigit() and int(text) > 0:
                value = int(text)
        return value

    entry: Dict[str, Any] = {
        "ordinal": positive("ordinal"),
        "chapter": positive("chapter"),
        "at_line": positive("at_line"),
        "story_reason": str(raw.get("story_reason") or "").strip(),
        "audience_reason": str(raw.get("audience_reason") or "").strip(),
        "continuity_reason": str(raw.get("continuity_reason") or "").strip(),
        "q1": str(raw.get("q1") or "").strip(),
        "q2": str(raw.get("q2") or "").strip(),
        "q3": str(raw.get("q3") or "").strip(),
        "q4": str(raw.get("q4") or "").strip(),
        "q5": str(raw.get("q5") or "").strip(),
        "q6": str(raw.get("q6") or "").strip(),
        "q7": str(raw.get("q7") or "").strip(),
        "decision": str(raw.get("decision") or "").strip().lower(),
        "reject_reason": str(raw.get("reject_reason") or "").strip(),
        "major_beats": _text_list(raw.get("major_beats") or raw.get("beats")),
    }
    for key in BOUNDARY_CONTRACT_FIELDS:
        entry[key] = str(raw.get(key) or "").strip()
    # v3 字段一律保留键（缺失留空串），否则校验只能看到「没写」与「丢键」两种失败。
    for key in BOUNDARY_V3_FIELDS:
        value = str(raw.get(key) or "").strip()
        entry[key] = value.upper() if key == "state_rank" else value
    return entry


def _state_equal(left: Any, right: Any) -> bool:
    """两段状态是否「同一个状态」：去全部空白、去尾部标点后比较（大小写不敏感）。

    模型常把同一状态写成「他已经死了。」与「他已经死了」，字面不同但显然是同一状态，
    这种断点就是 R0（状态未变），必须判错而不是靠字面比对放行。
    """
    def normalized(value: Any) -> str:
        text = re.sub(r"\s+", "", str(value or "")).lower()
        return text.rstrip("。！？；，.!?;,")

    return normalized(left) == normalized(right)


def _detect_contract_version(boundaries: Any) -> str:
    """按输入推断断点契约版本：只有 accept 条写了 v3 状态字段才算 v3。

    版本标签描述的是「这份审查表实际长什么样」，不是「代码现在的版本号」。
    旧调用方（v1/v2 形态的 boundaries、外部导入、旧稿回放）没有 state_rank/state_to，
    若一律标成 v3，validate_plan 会把「缺 v3 字段」当成新错误判死旧数据。
    """
    for entry in boundaries if isinstance(boundaries, list) else []:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("decision") or "").strip().lower() != "accept":
            continue
        if str(entry.get("state_rank") or "").strip() or \
                str(entry.get("state_to") or "").strip():
            return BOUNDARY_CONTRACT_VERSION
    return LEGACY_BOUNDARY_CONTRACT_VERSIONS[-1]


def _boundary_v3_accept_errors(position: int, row: Dict[str, Any]) -> List[str]:
    """v3 的 L1（事实）/ L2（反事实）判据：状态对、台阶、被否掉的另一种切法。

    L1 可逐字核对：``state_from`` / ``state_to`` 是否写了、「变了没有」。
    L2 要求模型给出反事实（前移/后移一行损失什么、删掉这集哪集接不上）与被否掉的
    另一种切法——没有这两项，这块「状态改变了」只是断言，没人能验证。
    """
    errors: List[str] = []
    state_from = str(row.get("state_from") or "").strip()
    state_to = str(row.get("state_to") or "").strip()
    if not state_from:
        errors.append(
            "boundaries 第 %d 条（decision=accept）缺少 state_from（本集开始时哪个状态）"
            % position)
    if not state_to:
        errors.append(
            "boundaries 第 %d 条（decision=accept）缺少 state_to（本集结束时变成什么）"
            % position)
    if state_from and state_to and _state_equal(state_from, state_to):
        errors.append(
            "boundaries 第 %d 条（decision=accept）state_from 与 state_to 相同（%s）；"
            "状态没有改变，不能作集尾" % (position, state_from))
    rank = str(row.get("state_rank") or "").strip()
    if rank not in STATE_RANKS:
        errors.append(
            "boundaries 第 %d 条（decision=accept）state_rank 必须是 R1 或 R2（收到 %r）；"
            "R0＝状态未变，不能作集尾" % (position, rank))
    if not str(row.get("rejected_alternative") or "").strip():
        errors.append(
            "boundaries 第 %d 条（decision=accept）缺少 rejected_alternative"
            "（同一处被否掉的另一种切法）" % position)
    if not str(row.get("counterfactual") or "").strip():
        errors.append(
            "boundaries 第 %d 条（decision=accept）缺少 counterfactual；"
            "改法二选一：①写「把这个断点前移或后移一行，损失哪个状态台阶」"
            "②写「删掉这一集，后面哪一集接不上」" % position)
    return errors


def _boundary_v3_accept_warnings(position: int, row: Dict[str, Any]) -> List[str]:
    """v3 的 L3（人读）：``one_sentence_recall`` 只提醒，不阻断落盘。"""
    if str(row.get("one_sentence_recall") or "").strip():
        return []
    return [
        "%s boundaries 第 %d 条（decision=accept）缺 one_sentence_recall"
        "（一句话复述：谁想做什么、被什么挡住、换什么办法、结果变了什么）；"
        "仅供人读，不阻断" % (ADVISORY_PREFIX, position)]


def normalize_boundaries(value: Any) -> List[Dict[str, Any]]:
    """``boundaries`` 归一：非数组 → ``[]``，逐条过 ``_boundary_entry``。"""
    if not isinstance(value, list):
        return []
    return [_boundary_entry(row) for row in value if isinstance(row, dict)]


def plan_boundaries(plan: Dict[str, Any]) -> List[Dict[str, Any]]:
    """计划里的候选断点：**顶层 ∪ 各集冗余副本**，按条目去重。

    为什么不是「顶层优先」：``studio_server`` 的分集链路只把 canonical ``episodes``
    交回重建点（``save_batch`` 只落 episodes），顶层字段在交接处会消失；每集冗余的
    那一份是清单落盘后唯一还能到达校验的载体（与 state_changes 同一处教训）。
    合并语义让「顶层有」「每集有」任意一份在场都能校验通过，但当**两份都没有**时
    依然返回空列表 → 由 ``boundary_report`` 判「没有交出候选断点清单」。

    去重键是「序号 + 章 + 行 + 决定 + 故事理由」：模型按提示词把本集候选原样复制
    到该集时，跨集不会重复；同一条被误抄两次也只算一条。
    """
    if not isinstance(plan, dict):
        return []
    collected: List[Dict[str, Any]] = []
    seen = set()

    def absorb(raw_list: Any) -> None:
        for entry in normalize_boundaries(raw_list):
            key = (entry["ordinal"], entry["chapter"], entry["at_line"],
                   entry["decision"], entry["story_reason"])
            if key in seen:
                continue
            seen.add(key)
            collected.append(entry)

    absorb(plan.get("boundaries"))
    for item in plan.get("episodes") or []:
        if isinstance(item, dict):
            absorb(item.get("boundaries"))
    return collected


def uses_boundary_contract(plan: Dict[str, Any]) -> bool:
    """这份计划是否按「候选断点」契约校验。

    判定顺序（任务契约）：有 ``boundaries`` 键（含空数组）或显式声明
    ``planning_contract`` 属于断点契约（``boundaries_v3`` 现行 / ``boundaries_v2``
    ``boundaries_v1`` 存量）→ 新规则；否则回退 ``state_changes`` 旧规则。
    空数组也要走新规则：字段在、清单空 = 没交依据，必须判错而不是静默放行。
    """
    if not isinstance(plan, dict):
        return False
    contract = str(plan.get("planning_contract") or "").strip()
    if contract == BOUNDARY_CONTRACT_VERSION or contract in LEGACY_BOUNDARY_CONTRACT_VERSIONS:
        return True
    return isinstance(plan.get("boundaries"), list)


def _boundary_geometry(text: str, plan: Dict[str, Any],
                       chapters: Optional[set] = None
                       ) -> Tuple[int, Dict[int, int], Dict[int, int]]:
    """原文几何：``(全文正文行数, {章号: 该章正文首行的全文绝对行号}, {章号: 章内行数})``。

    ``text`` 可用时以它为准（canonical）；拿不到时退回 ``plan["source_index"]`` 的
    自报行数（不凭猜测报覆盖问题——两者都没有时返回 0，覆盖校验自动跳过）。
    ``text`` 的章行数与 ``source_spans`` 的 start_line 同口径（都是章内正文行号），
    所以章偏移按 ``Σ 前序章 line_count`` 累加，不把章标题行算进来。

    ``chapters``：只统计这些章（追加规划只用新章负责时传入）。偏移按该章集合
    重新从 1 开始累计，判据因此变成「相对已规划范围」，与 ``count_invariants``
    的 ``unplanned_chapters`` 豁免同一语义。
    """
    plan = plan if isinstance(plan, dict) else {}
    offsets: Dict[int, int] = {}
    chapter_lines: Dict[int, int] = {}
    total = 0
    scope = set(chapters) if chapters else None

    def include(num: int) -> bool:
        return scope is None or num in scope

    rows = chapter_index(text) if text else []
    if rows:
        for chapter in rows:
            num = int(chapter.get("num") or 0)
            if not include(num):
                continue
            lines = int(chapter.get("line_count") or 0)
            offsets[num] = total + 1
            chapter_lines[num] = lines
            total += lines
        return total, offsets, chapter_lines
    for row in plan.get("source_index") or []:
        if not isinstance(row, dict):
            continue
        try:
            num = int(row.get("num"))
            lines = int(row.get("line_count") or 0)
        except (TypeError, ValueError):
            continue
        if not include(num):
            continue
        offsets[num] = total + 1
        chapter_lines[num] = lines
        total += lines
    return total, offsets, chapter_lines


def _absolute_boundary_line(entry: Dict[str, Any], offsets: Dict[int, int],
                            chapter_lines: Dict[int, int]) -> Optional[int]:
    """候选断点的**全文绝对行号**。

    ``at_line`` 的语义是「该候选在本章正文里的第几行」（与 ``source_spans`` 的
    ``start_line`` 一致，模型照着输入就能填）。多章时折算成全文行号才能判「覆盖
    全文」。容错：若模型直接给了全文行号（> 本章行数），原样采信，不再叠加偏移。
    """
    at_line = _positive_int(entry.get("at_line"))
    if at_line is None:
        return None
    chapter = _positive_int(entry.get("chapter"))
    if chapter is None:
        return at_line
    offset = offsets.get(chapter)
    if offset is None:
        return at_line
    limit = int(chapter_lines.get(chapter) or 0)
    if chapter > 1 and limit and at_line > limit:
        return at_line
    return offset + at_line - 1


def _boundary_coverage_issues(positions: List[int], total_lines: int) -> List[str]:
    """「候选是否审查过全篇」的具体理由（空列表 = 覆盖合格）。

    **极短原文豁免**：``total_lines < 4`` 时「前 30%」「相邻 ≤ 40%」在整数行号上
    无法满足（3 行时 0.3L=0.9 < 1，任意两个相邻行号差 1 也超过 1.2 的容差）。
    这不是放行——短文本仍受「accept 数 == 集数」「reject ≥ 2」约束，凑不出依据
    一样判错；只是不再用空间分布去要求一个只有两三行的来源。
    """
    if not positions or total_lines < 4:
        return []
    ordered = sorted(positions)
    head_limit = total_lines * BOUNDARY_HEAD_RATIO
    tail_limit = total_lines * BOUNDARY_TAIL_RATIO
    gap_limit = total_lines * BOUNDARY_MAX_GAP_RATIO
    issues: List[str] = []
    if ordered[0] > head_limit:
        issues.append("最早的候选断点在全文第 %d 行，晚于前 %d%% 的第 %d 行"
                      % (ordered[0], int(round(BOUNDARY_HEAD_RATIO * 100)),
                         int(head_limit)))
    if ordered[-1] < tail_limit:
        issues.append("最晚的候选断点在全文第 %d 行，早于后 %d%% 的第 %d 行"
                      % (ordered[-1], int(round((1 - BOUNDARY_TAIL_RATIO) * 100)),
                         int(round(tail_limit))))
    for previous, current in zip(ordered, ordered[1:]):
        if current - previous > gap_limit:
            issues.append("第 %d 行到第 %d 行之间相距 %d 行，超过全文 %d%% 的 %d 行"
                          % (previous, current, current - previous,
                             int(round(BOUNDARY_MAX_GAP_RATIO * 100)), int(gap_limit)))
    return issues


def _source_rows(source_index_or_text: Any
                 ) -> Tuple[List[Dict[str, Any]], Dict[int, int], Dict[int, int], int]:
    """切分用的原文几何：``(章行列表, {章号: 章首全文绝对行号}, {章号: 章内行数}, 全文行数)``。

    接受三种输入（段 2 既要在全量链路上跑，也要在按批规划时只对一批章节跑）：
    - 原文文本：走 ``chapter_index``（带 ``body``，可直接算每集字数）；
    - 章节索引列表（``source_index`` 形状，可带 ``body``）；
    - 计划 dict：取其 ``source_index`` / ``chapters``。

    行号口径与 ``source_spans`` 完全一致：``at_line`` / ``start_line`` 都是**章内**正文
    行号，章偏移按 ``Σ 前序章 line_count`` 累加，不把章标题行算进来。
    """
    rows: List[Dict[str, Any]] = []
    if isinstance(source_index_or_text, str):
        rows = chapter_index(source_index_or_text)
    else:
        raw = source_index_or_text
        if isinstance(raw, dict):
            raw = raw.get("source_index") or raw.get("chapters") or []
        for index, row in enumerate(raw if isinstance(raw, list) else [], start=1):
            if not isinstance(row, dict):
                continue
            body = str(row.get("body") or "")
            try:
                num = int(row.get("num") or index)
            except (TypeError, ValueError):
                num = index
            try:
                line_count = int(row.get("line_count") or 0)
            except (TypeError, ValueError):
                line_count = 0
            line_count = line_count or len(body.splitlines())
            try:
                chars = int(row.get("chars") or 0)
            except (TypeError, ValueError):
                chars = 0
            if chars <= 0:
                chars = len(re.sub(r"\s", "", body))
            rows.append({
                "num": num,
                "title": str(row.get("title") or "").strip(),
                "chars": chars,
                "line_count": line_count,
                "body": body,
            })
    rows.sort(key=lambda item: int(item.get("num") or 0))
    offsets: Dict[int, int] = {}
    line_counts: Dict[int, int] = {}
    total = 0
    for row in rows:
        num = int(row["num"])
        offsets[num] = total + 1
        line_counts[num] = int(row["line_count"])
        total += int(row["line_count"])
    return rows, offsets, line_counts, total


def _spans_for_absolute_range(offsets: Dict[int, int], line_counts: Dict[int, int],
                              start: int, end: int) -> List[Dict[str, Any]]:
    """把 ``[start, end]``（全文绝对行号）机械落成逐章的 ``source_spans``。

    跨章时自动拆成多个区间；一行都不含（空集）时返回空列表——由调用方判错。
    """
    spans: List[Dict[str, Any]] = []
    for chapter in sorted(offsets):
        offset = offsets[chapter]
        limit = line_counts[chapter]
        first = max(int(start), offset)
        last = min(int(end), offset + limit - 1)
        if first > last:
            continue
        spans.append({
            "chapter": chapter,
            "start_line": first - offset + 1,
            "end_line": last - offset + 1,
            "source_refs": ["CH-%03d" % chapter],
        })
    return spans


def _episode_signature(episodes: Any) -> List[Tuple[Any, ...]]:
    """集的结构指纹：只比「切到哪」，不比措辞（模型与代码各写一版是常态）。

    用于「模型仍给了 episodes」时判断是否与代码切分一致；不一致就覆盖并说明。
    """
    signature: List[Tuple[Any, ...]] = []
    for index, item in enumerate(episodes if isinstance(episodes, list) else [], start=1):
        row = item if isinstance(item, dict) else {}
        spans = []
        for span in row.get("source_spans") or []:
            if not isinstance(span, dict):
                continue
            try:
                spans.append((int(span.get("chapter")), int(span.get("start_line")),
                              int(span.get("end_line"))))
            except (TypeError, ValueError):
                continue
        signature.append(tuple(spans) if spans else (index,))
    return signature


# ── R1 切分修复器：折算时长自检 ──────────────────────────────────────────────
# 过短自动合并、过载复活断点拆分，修复全程确定性、不调模型、不写盘。折算口径
# 沿用 build_plan_from_boundaries 的既有算法（used 字数 ÷ 单集标称字数 × 本集
# target_seconds）；本函数只消费每集已折算的 estimated_seconds——合并可加、拆分
# 按 used 行数比例分配（总量守恒），不引入第二套换算系数。阈值直接引
# episode_budget 常量（EP_SECONDS_MIN / EP_SECONDS_MAX × 1.1），不复制数值。
# 对外文案（duration_normalized）改原料字数口径（契约 C-CHARS-BASIS@1）：字数
# 由折算口径反推（estimated × per_ep ÷ seconds），不另建字数通道。
_DURATION_MERGE_TEXT = "duration_normalized: 第%d集原料约%d字，低于单集下限，已并入第%d集"
_DURATION_SPLIT_TEXT = "duration_normalized: 第%d集原料过载，已在第%d行复活断点拆分"
_DURATION_STUCK_TEXT = ("duration_normalized: 第%d集过载，"
                        "区间内没有可复活的 reject 断点，保留过载集")


def _valid_duration(value: Any) -> Optional[float]:
    """``estimated_seconds`` 脏值（None/bool/NaN/inf/非数/非正）→ ``None``：
    该集按「无有效时长」跳过修复，不中断整体（契约 Failure semantics）。"""
    if isinstance(value, bool):
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(seconds) or seconds <= 0:
        return None
    return seconds


def _used_line_count(spans: Any) -> float:
    """本集 used 区间行数：deferred 不占集容量，与 ``_episode_capacity_chars`` 同口径。"""
    total = 0.0
    for span in spans or []:
        if not isinstance(span, dict) or is_deferred(span):
            continue
        try:
            start = int(span.get("start_line"))
            end = int(span.get("end_line"))
        except (TypeError, ValueError):
            continue
        if start >= 1 and end >= start:
            total += end - start + 1
    return total


def _state_rank_level(value: Any) -> int:
    """状态台阶分级：R2 > R1 > R0（空值/未知按 R0）。"""
    rank = str(value or "").strip().upper()
    if rank == "R2":
        return 2
    if rank == "R1":
        return 1
    return 0


def _warn_once(item: Dict[str, Any], text: str) -> None:
    """登记修复动作；同一文案不重复（修复器幂等的一部分）。"""
    row_warnings = item.get("warnings")
    if not isinstance(row_warnings, list):
        row_warnings = []
        item["warnings"] = row_warnings
    if text not in row_warnings:
        row_warnings.append(text)


def _revive_candidates_in_episode(item: Dict[str, Any],
                                  boundaries: Any) -> List[Tuple[float, int, int, Any]]:
    """该集 used 区间内、理由成立的 reject 候选：
    ``(相对行位置, 章, at_line, ordinal)``。

    「理由成立」= ``reject_reason`` 非空且不命中 ``BOUNDARY_BANNED_REJECTION``；
    候选须落在某 used span 内且 ``at_line < end_line``（保证拆出两段都非空）。
    排序按「离区间 used 行数中点最近」，平手取靠前的候选。
    """
    spans = [span for span in (item.get("source_spans") or []) if isinstance(span, dict)]
    total_used = _used_line_count(spans)
    if total_used <= 0:
        return []
    found: List[Tuple[float, int, int, Any]] = []
    seen = set()
    used_before = 0.0
    for span in spans:
        if not isinstance(span, dict) or is_deferred(span):
            continue
        try:
            chapter = int(span.get("chapter"))
            start = int(span.get("start_line"))
            end = int(span.get("end_line"))
        except (TypeError, ValueError):
            continue
        for entry in boundaries if isinstance(boundaries, list) else []:
            if not isinstance(entry, dict) or str(entry.get("decision") or "") != "reject":
                continue
            reason = str(entry.get("reject_reason") or "").strip()
            if not reason or BOUNDARY_BANNED_REJECTION.search(reason):
                continue
            try:
                at_line = int(entry.get("at_line"))
                entry_chapter = int(entry.get("chapter"))
            except (TypeError, ValueError):
                continue
            if entry_chapter != chapter or not (start <= at_line < end):
                continue
            key = (chapter, at_line)
            if key in seen:
                continue
            seen.add(key)
            found.append((used_before + (at_line - start + 1), chapter, at_line,
                          entry.get("ordinal")))
        used_before += max(0, end - start + 1)
    if not found:
        return []
    midpoint = total_used / 2.0
    found.sort(key=lambda row: (abs(row[0] - midpoint), row[0]))
    return found


def _split_overloaded_episode(episodes: List[Dict[str, Any]], index: int,
                              boundaries: Any) -> bool:
    """规则 5：过载集在第 Y 行复活断点拆分；拆出的两集各自回到规则 3 复查。

    无法复活（区间内没有理由成立的 reject 候选）时保留过载集并在其 warnings 登记。
    """
    item = episodes[index]
    position = index + 1
    candidates = _revive_candidates_in_episode(item, boundaries)
    if not candidates:
        _warn_once(item, _DURATION_STUCK_TEXT % position)
        return False
    est = _valid_duration(item.get("estimated_seconds"))
    if est is None:
        return False
    _relative, chapter, at_line, ordinal = candidates[0]
    front_spans: List[Dict[str, Any]] = []
    back_spans: List[Dict[str, Any]] = []
    for span in item.get("source_spans") or []:
        if not isinstance(span, dict):
            continue
        try:
            span_chapter = int(span.get("chapter"))
            start = int(span.get("start_line"))
            end = int(span.get("end_line"))
        except (TypeError, ValueError):
            continue
        if span_chapter == chapter and start <= at_line < end:
            front_spans.append(dict(span, end_line=at_line))
            back_spans.append(dict(span, start_line=at_line + 1))
        elif span_chapter < chapter or (span_chapter == chapter and end < at_line):
            front_spans.append(span)
        else:
            back_spans.append(span)
    front_used = _used_line_count(front_spans)
    back_used = _used_line_count(back_spans)
    if front_used <= 0 or back_used <= 0:
        _warn_once(item, _DURATION_STUCK_TEXT % position)
        return False
    beats = [str(beat) for beat in (item.get("major_beats") or [])]
    split_at = max(1, len(beats) // 2)
    split_text = _DURATION_SPLIT_TEXT % (position, at_line)
    # 前集：就地改写区间/节拍/折算时长；集尾契约字段保留——拆分不改变它指向的
    # 原下一集，且 validate_plan 要求十个契约字段非空。
    item["source_spans"] = front_spans
    item["major_beats"] = beats[:split_at]
    item["estimated_seconds"] = round(est * front_used / (front_used + back_used), 1)
    _warn_once(item, split_text)
    # 后集：契约承接前集集尾状态；键集与前集一致，缺省补空值（与机械切分同规则）。
    back: Dict[str, Any] = {
        "ep": position + 1,
        "episode_id": "EP-%03d" % (position + 1),
        "target_seconds": item.get("target_seconds"),
        "source_spans": back_spans,
        "major_beats": beats[split_at:],
        "characters": [],
        "props": [],
        "estimated_seconds": round(est * back_used / (front_used + back_used), 1),
        "confidence": "boundary_split",
        "warnings": [split_text],
        "boundary_ordinal": ordinal,
    }
    for key in BOUNDARY_CONTRACT_FIELDS:
        back[key] = str(item.get(key) or "").strip()
    back["entering_state"] = str(item.get("exit_state") or "").strip()
    for key in BOUNDARY_V3_FIELDS:
        back[key] = str(item.get(key) or "").strip()
    back["state_from"] = str(item.get("state_to") or item.get("exit_state") or "").strip()
    for key in script_pipeline.EPISODE_CONTRACT_V2_FIELDS:
        value = item.get(key)
        if key in script_pipeline.STAGED_LIST_FIELDS:
            back[key] = [str(row) for row in value] if isinstance(value, list) else []
        else:
            back[key] = str(value or "").strip()
    episodes.insert(index + 1, back)
    return True


def _merge_short_episode(episodes: List[Dict[str, Any]], index: int,
                         per_ep: float, seconds: float) -> bool:
    """规则 3：过短集并入下一集；下一集并入后折算时长 > 上限则改并前一集；
    首集无前一集时仍并入下一集（即使超载——弧完整优先于区间上限，超载交由
    复活拆分处理）。相邻集时长脏值时不可作为并入口，无处可并则放弃该集。
    ``per_ep`` / ``seconds`` 是调用方已归一的标称字数与目标秒数，仅用于把
    折算时长反推成原料字数（合并警告文案的字数口径）。
    """
    item = episodes[index]
    est = _valid_duration(item.get("estimated_seconds"))
    if est is None:
        return False
    count = len(episodes)
    est_prev = (_valid_duration(episodes[index - 1].get("estimated_seconds"))
                if index > 0 else None)
    est_next = (_valid_duration(episodes[index + 1].get("estimated_seconds"))
                if index + 1 < count else None)
    overload_limit = episode_budget.EP_SECONDS_MAX * 1.1
    if est_next is not None:
        if est + est_next > overload_limit and est_prev is not None:
            target = index - 1
        else:
            target = index + 1
    elif est_prev is not None:
        target = index - 1
    else:
        return False
    keep = episodes[target]
    keep_est = _valid_duration(keep.get("estimated_seconds"))
    if keep_est is None:
        return False
    # 「首个 / 最后一个被并入条目」按位置前后分：契约字段分别取首 / 末条目。
    front, back = (item, keep) if target > index else (keep, item)
    merged = keep
    merged["source_spans"] = (list(front.get("source_spans") or [])
                              + list(back.get("source_spans") or []))
    for key in ("entering_state", "goal", "opposition", "first_strategy", "title"):
        merged[key] = str(front.get(key) or "").strip()
    for key in ("exit_state", "hook", "next_episode_first_action", "state_from", "state_to"):
        merged[key] = str(back.get(key) or "").strip()
    rank_values = [str(front.get("state_rank") or "").strip().upper(),
                   str(back.get("state_rank") or "").strip().upper()]
    merged["state_rank"] = max(rank_values, key=_state_rank_level)
    # 被吞并条目的 turn/local_payoff 追加进合并集 major_beats（叙事不丢）。
    beats = [str(beat) for beat in (keep.get("major_beats") or [])]
    beats += [str(beat) for beat in (item.get("major_beats") or [])]
    for key in ("turn", "local_payoff"):
        value = str(item.get(key) or "").strip()
        if value:
            beats.append(value)
    merged["major_beats"] = beats
    merged["boundary_ordinal"] = back.get("boundary_ordinal")
    merged["estimated_seconds"] = round(est + keep_est, 1)
    for text in [text for text in (item.get("warnings") or []) if isinstance(text, str)]:
        _warn_once(merged, text)
    # 合并警告改原料字数口径（C-CHARS-BASIS@1）：字数按折算口径反推，不另建通道。
    _warn_once(merged, _DURATION_MERGE_TEXT
               % (index + 1, int(round(est * per_ep / seconds)), target + 1))
    del episodes[index]
    return True


def normalize_episode_durations(episodes: Any, boundaries: Any, per_ep: Any,
                                seconds: Any,
                                target_episodes: Optional[int] = None) -> Any:
    """R1 切分修复器：折算时长自检，过短自动合并、过载复活断点拆分。

    ``episodes`` 原地修复并返回；``boundaries`` 审查表只读、不被改写。纯内存、
    确定性、不调模型；对同一输入跑两遍结果一致（逐集从前往后扫描到不动点，
    最多集数×2 轮；warnings 同文案去重）。脏输入（结构 / 数值）一律不抛异常，
    只跳过对应集。修复完成后 ep / episode_id 重排为连续编号。
    当提供 ``target_episodes`` 时，严格遵守用户或配额指定的集数下限，不可将分集
    合并至低于目标集数，也不可拆分超过目标集数。
    """
    if not isinstance(episodes, list):
        return episodes
    try:
        per_ep_value = float(per_ep)
        seconds_value = float(seconds)
    except (TypeError, ValueError):
        return episodes
    if (not math.isfinite(per_ep_value) or per_ep_value <= 0
            or not math.isfinite(seconds_value) or seconds_value <= 0):
        return episodes
    overload_limit = episode_budget.EP_SECONDS_MAX * 1.1
    for _round in range(max(2, len(episodes) * 2)):
        # 规则 7：全篇折算总时长 < 60 秒（如全篇原文撑不起一集）时无对象可并，
        # 合并分支不动作，由 validate_plan 的 error 文案兜底。
        # 当指定了 target_episodes 时，不可并入低于目标集数，保护用户指定或配额切分完整性。
        total_est = sum(_valid_duration(row.get("estimated_seconds")) or 0.0
                        for row in episodes if isinstance(row, dict))
        if target_episodes is not None and int(target_episodes) > 0:
            can_merge = len(episodes) > int(target_episodes)
        else:
            can_merge = total_est >= episode_budget.EP_SECONDS_MIN and len(episodes) >= 2
        acted = False
        index = 0
        while index < len(episodes):
            item = episodes[index]
            if not isinstance(item, dict):
                index += 1
                continue
            est = _valid_duration(item.get("estimated_seconds"))
            if est is None:
                index += 1
                continue
            if est < episode_budget.EP_SECONDS_MIN and can_merge:
                if _merge_short_episode(episodes, index, per_ep_value, seconds_value):
                    acted = True
                    continue  # 同位置复查合并结果（可能是合并集或前移的下一集）
                index += 1
            elif est > overload_limit:
                if (target_episodes is None or len(episodes) < int(target_episodes)) and _split_overloaded_episode(episodes, index, boundaries):
                    acted = True
                    continue  # 拆出的前集回到规则 3 复查
                index += 1
            else:
                index += 1
        if not acted:
            break
    for number, row in enumerate(episodes, start=1):
        if isinstance(row, dict):
            row["ep"] = number
            row["episode_id"] = "EP-%03d" % number
    return episodes


def build_plan_from_boundaries(source_index_or_text: Any, boundaries: Any,
                               target_seconds: float = DEFAULT_TARGET_SECONDS,
                               target_episodes: Optional[int] = None,
                               mode: str = PLAN_MODE_ADAPTED
                               ) -> Dict[str, Any]:
    """**段 2：纯函数、确定性、零模型**——按接受的候选断点机械切出分集。

    规则（合同即判据）：

    1. 只认 ``decision == "accept"`` 的候选，按 ``at_line`` 升序（跨章叠加章偏移）；
    2. 第 i 集 = 上一断点位置 +1 → 本断点位置；**最后一集吸收全文尾部**（到原文
       最后一行）——这样 accept 数 == 集数，且原文 100% 有归属，覆盖与连续性由
       代码保证，不靠模型自觉。反例说明：若把「最后一条 accept」也当集尾、尾部再
       开一集，accept 2 条会切出 3 集（合同要求 2 集），所以尾部只能并入最后一集；
    3. 每个区间必须非空：相邻两个 accept 落在同一行（或倒置）→ 该集 span 为空，
       进 ``errors`` 并点名第几集；
    4. ``episode_count`` = 集数 = accept 条数；``title`` / 十个契约字段 /
       ``major_beats`` 全部取自对应 accept 条；
    5. ``estimated_seconds`` = 该集 used 字数 ÷ 单集标称字数 × ``target_seconds``
       （字数口径复用 ``_episode_capacity_chars``，标称字数复用 ``capacity_hint``，
       不另造换算系数）。

    返回 ``{"episodes", "episode_count", "boundaries", "planning_contract",
    "capacity_reference", "errors", "warnings"}``。``errors`` 非空时调用方必须判错；
    ``episodes`` 仍照常给出（便于上层点名与预览），但不可当作通过。
    """
    rows, offsets, line_counts, total_lines = _source_rows(source_index_or_text)
    normalized = normalize_boundaries(boundaries)
    errors: List[str] = []
    warnings: List[str] = []
    if not normalized:
        errors.append(MISSING_BOUNDARIES)
    seconds = episode_budget.normalize_target_seconds(
        float(target_seconds if target_seconds is not None else DEFAULT_TARGET_SECONDS))
    total_chars = sum(int(row.get("chars") or 0) for row in rows)
    capacity_reference = capacity_hint(total_chars, seconds)
    per_ep = float(capacity_reference.get("per_ep_chars") or 0)
    index = {int(row["num"]): row for row in rows}

    # ── 收齐 accept 条，逐条校验契约字段与可切分位置 ──────────────────────
    faithful = mode == PLAN_MODE_FAITHFUL
    located: List[Tuple[int, int, Dict[str, Any]]] = []
    for position, entry in enumerate(normalized, start=1):
        if str(entry.get("decision") or "") != "accept":
            continue
        # faithful 模式：只转形态不改写——戏剧契约字段不校验（title 仍必填，
        # 它是剧本侧/资产侧认集的锚）；major_beats 来自原著情节本身，不设下限。
        required_keys = (("title",) if faithful else BOUNDARY_CONTRACT_FIELDS)
        for key in required_keys:
            if not str(entry.get(key) or "").strip():
                errors.append(
                    "boundaries 第 %d 条（decision=accept）缺少本集契约字段 %s"
                    "（accept 条必须带齐 %s）"
                    % (position, key, "/".join(required_keys)))
        if not faithful:
            beats = entry.get("major_beats") or []
            if not isinstance(beats, list) or len(beats) < MIN_MAJOR_BEATS:
                errors.append(
                    "boundaries 第 %d 条（decision=accept）的 major_beats 少于 %d 条"
                    "（一集至少要主事件 + 反制两个可拍节拍）"
                    % (position, MIN_MAJOR_BEATS))
        at_line = _positive_int(entry.get("at_line"))
        if at_line is None:
            errors.append("boundaries 第 %d 条（decision=accept）缺少可切分的 at_line，"
                          "无法确定这一集结束在哪一行" % position)
            continue
        chapter = _positive_int(entry.get("chapter"))
        if chapter is None:
            chapter = int(rows[0]["num"]) if rows else 1
            warnings.append("boundaries 第 %d 条（decision=accept）缺少 chapter，按第 %d 章处理"
                            % (position, chapter))
        if chapter not in offsets:
            errors.append("boundaries 第 %d 条（decision=accept）指向不存在的第 %d 章"
                          "（不在本次切分范围）" % (position, chapter))
            continue
        limit = int(line_counts[chapter])
        if limit and at_line > limit:
            errors.append(
                "boundaries 第 %d 条（decision=accept）的 at_line=%d 超出第 %d 章行数 %d，"
                "已按章末切分（请把 at_line 改到该章正文范围内）"
                % (position, at_line, chapter, limit))
        at_line = min(at_line, limit) if limit else at_line
        located.append((offsets[chapter] + at_line - 1, position, entry))

    if normalized and not located:
        errors.append("boundaries 里没有可切分的 decision=accept 候选，无法产出分集")
    located.sort(key=lambda item: (item[0], item[1]))

    # ── 机械切分：accept 条 = 集尾；最后一集吸收尾部 ────────────────────────
    episodes: List[Dict[str, Any]] = []
    previous = 0
    for number, (end, position, entry) in enumerate(located, start=1):
        spans: List[Dict[str, Any]] = []
        if end <= previous:
            errors.append(
                "第 %d 集 span 为空：boundaries 第 %d 条（decision=accept）落在全文第 %d 行，"
                "与前一条 accept 重叠或倒置，两集之间没有原文"
                % (number, position, end))
        else:
            start = previous + 1
            if number == len(located):
                # 最后一集吸收尾部：覆盖原文到最后一行（否则尾段没有归属）。
                end = max(end, total_lines)
            spans = _spans_for_absolute_range(offsets, line_counts, start, end)
            if not spans:
                errors.append(
                    "第 %d 集 span 为空：全文第 %d-%d 行不属于任何章节正文"
                    % (number, start, end))
        previous = max(previous, end)
        chars = _episode_capacity_chars(index, spans)
        if per_ep > 0:
            estimated = round(chars / per_ep * seconds, 1)
        else:
            estimated = float(seconds)
        episode: Dict[str, Any] = {
            "ep": number,
            "episode_id": "EP-%03d" % number,
            "target_seconds": seconds,
            "source_spans": spans,
            "major_beats": [str(beat) for beat in (entry.get("major_beats") or [])],
            "characters": [],
            "props": [],
            "estimated_seconds": estimated,
            "confidence": "boundary_split",
            "warnings": [],
            # 追溯：这一集是由哪一条候选断点切出来的（审核时可直接对照审查表）。
            "boundary_ordinal": entry.get("ordinal"),
        }
        for key in BOUNDARY_CONTRACT_FIELDS:
            episode[key] = str(entry.get(key) or "").strip()
        # v3 状态判据原样下传：审核要看「这集从哪个状态走到哪个状态」，缺键补空值，
        # 让下游能区分「没写」与「没兑现」。
        for key in BOUNDARY_V3_FIELDS:
            episode[key] = str(entry.get(key) or "").strip()
        # 六阶段分集卡的可选契约：模型在 accept 条里写多少就透传多少，
        # 缺省补空值而不是丢键——下游「契约兑现」判据需要键存在才能区分
        # 「没写」与「没兑现」。清单唯一真源是 script_pipeline。
        for key in script_pipeline.EPISODE_CONTRACT_V2_FIELDS:
            value = entry.get(key)
            if key in script_pipeline.STAGED_LIST_FIELDS:
                episode[key] = [str(row).strip() for row in value
                                if str(row or "").strip()] if isinstance(value, list) else []
            else:
                episode[key] = str(value or "").strip()
        chapter_nums = sorted({int(span["chapter"]) for span in spans})
        if len(chapter_nums) > 1:
            episode["warnings"].append("本集跨越多个章节，请确认过渡")
        episodes.append(episode)

    # R1 时长归一器：机械切分完成后自检折算时长，过短自动合并、过载复活断点
    # 拆分；审查表（normalized）只读。当提供 target_episodes 时保护指定集数不被合并折叠。
    normalize_episode_durations(episodes, normalized, per_ep, seconds,
                                target_episodes=target_episodes)

    return {
        "episodes": episodes,
        "episode_count": len(episodes),
        "boundaries": normalized,
        "planning_contract": _detect_contract_version(normalized),
        "capacity_reference": capacity_reference,
        "errors": errors,
        "warnings": warnings,
    }


def boundary_report(boundaries: Any, episode_count: int, text: str = "",
                    plan: Dict[str, Any] = None, requested: Optional[int] = None,
                    append_only: bool = False,
                    contract_version: str = "boundaries_v2",
                    mode: str = PLAN_MODE_ADAPTED) -> Dict[str, Any]:
    """候选断点审查表的硬校验（两段式的段 1 判据）。

    规则逐条对应 laoli §5.3 / §5.4 与两段式契约：

    1. 清单缺失 / 非数组 / 空 → ``MISSING_BOUNDARIES``；
    2. ``decision`` 只能是 accept/reject；七问 + 三层理由任一为空 → 点名第几条缺哪个字段；
       ``reject`` 还必须写 ``reject_reason``；
    3. ``accept`` 条必须带齐本集契约字段（十个契约字段 + ``major_beats`` ≥ 2）；
       缺字段点名第几条缺哪个（切分由代码完成，契约只能来自这份审查表）；
    4. 候选**分布**要覆盖全文：首个 ≤ 前 30%、末个 ≥ 后 70%、相邻相距 ≤ 全文 40%
       ——切分与覆盖已由 ``build_plan_from_boundaries`` 保证，这条判据只回答
       「模型有没有真的扫过全篇」（只挑一个点不算审查）；
    5. ``reject`` 条数 ≥ 2（逼它真的比较过多个断点）；
    6. ``reject_reason`` 不许是「够 90 秒 / 换章 / 字数 / 容量」这类非故事理由；
    7. ``accept`` 的第 1—4 问任一答不出 → 该断点不成立（合并或重排）——仅 v1/v2；
    8. 集数落在 ``[EPISODE_COUNT_MIN, EPISODE_COUNT_MAX]``。

    ``contract_version`` 决定 accept 条交什么：v1/v2 走上面的七问口径；``boundaries_v3``
    改判状态台阶——``state_from`` / ``state_to`` / ``state_rank``（只认 R1/R2，R0＝
    状态未变）/ ``counterfactual`` / ``rejected_alternative`` 缺一即 error（L1/L2），
    ``one_sentence_recall`` 只发 ``advisory:`` warning（L3，不阻断）。v3 不再要求七问
    逐条非空，它们只是模型自己的判断提纲。

    **已删除**的判据：「accept 条数 == 集数」（代码切分后恒等）与「候选覆盖全文」
    （代码切分后天然覆盖）；分布判据保留并升格为「审查范围」判据。

    返回 ``{"errors": [...], "warnings": [...], "counts": {...}}``；``ok`` 由
    调用方按 ``errors`` 汇总（与其他校验层同一种汇总方式）。
    """
    plan = plan if isinstance(plan, dict) else {}
    if not isinstance(boundaries, list) or not boundaries:
        return {"errors": [MISSING_BOUNDARIES], "warnings": [],
                "counts": {"total": 0, "accepted": 0, "rejected": 0}}
    errors: List[str] = []
    warnings: List[str] = []
    use_v3 = str(contract_version or "").strip() == BOUNDARY_CONTRACT_VERSION
    faithful = mode == PLAN_MODE_FAITHFUL
    # v3 的七问只是提纲，不再逐条落进 JSON，所以基础字段去掉 q1~q7。
    base_fields = (tuple(field for field in BOUNDARY_FIELDS if not field.startswith("q"))
                   if use_v3 else BOUNDARY_FIELDS)
    accepted: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    for position, entry in enumerate(boundaries, start=1):
        row = entry if isinstance(entry, dict) else {}
        decision = str(row.get("decision") or "").strip().lower()
        if decision not in BOUNDARY_DECISIONS:
            errors.append(
                "boundaries 第 %d 条 decision 必须是 accept 或 reject（当前 %r）"
                % (position, row.get("decision")))
        missing = set()
        for field in base_fields:
            if field in ("ordinal", "chapter", "at_line"):
                present = _positive_int(row.get(field)) is not None
            else:
                present = bool(str(row.get(field) or "").strip())
            if not present:
                missing.add(field)
                if use_v3:
                    errors.append(
                        "boundaries 第 %d 条缺少 %s"
                        "（每条都要有 ordinal/chapter/at_line/三层理由/decision）"
                        % (position, field))
                else:
                    errors.append(
                        "boundaries 第 %d 条缺少 %s"
                        "（每条都要有 ordinal/chapter/at_line/三层理由/q1~q7/decision）"
                        % (position, field))
        if decision == "reject":
            rejected.append(row)
            if not str(row.get("reject_reason") or "").strip():
                errors.append(
                    "boundaries 第 %d 条 decision=reject，但没有写 reject_reason"
                    "（必须说明这条断点为什么不成立）" % position)
            else:
                hit = BOUNDARY_BANNED_REJECTION.search(str(row.get("reject_reason")))
                if hit:
                    errors.append(
                        "拒绝理由不能用『够 90 秒 / 换章 / 字数』这类非故事理由：第 %d 条"
                        % position)
        elif decision == "accept":
            accepted.append(row)
            if not use_v3:
                # 第 1—4 问答不出 → 断点不成立（laoli §5.3：优先合并或重排）。
                # 即使上一步已按「缺字段」点过名，这里仍要给出「该断点不成立」的独立结论：
                # 前者是可修的字段缺失，后者是分集判据失败，修法不同（补字段 / 合并重排）。
                for slot, question in zip(BOUNDARY_BLOCKING_QUESTIONS, BOUNDARY_QUESTIONS):
                    if not str(row.get(slot) or "").strip():
                        number = int(slot[1:])
                        errors.append(
                            "boundaries 第 %d 条 decision=accept，但第 %d 问（%s）答不出；"
                            "第 1—4 问任一答不出的断点不成立，应合并或重排"
                            % (position, number, question))
            # faithful 模式：只转形态不改写——accept 条只查 title（认集锚点），
            # 戏剧契约字段 / major_beats / v3 状态台阶全部不校验；三层理由与
            # 候选分布判据保留（模型仍必须真的扫过全篇）。
            required_keys = (("title",) if faithful
                             else BOUNDARY_CONTRACT_FIELDS)
            for key in required_keys:
                if not str(row.get(key) or "").strip():
                    errors.append(
                        "boundaries 第 %d 条（decision=accept）缺少本集契约字段 %s"
                        "（accept 条必须带齐 %s）"
                        % (position, key, "/".join(required_keys)))
            if not faithful:
                beats = row.get("major_beats") or []
                if not isinstance(beats, list) or len(beats) < MIN_MAJOR_BEATS:
                    errors.append(
                        "boundaries 第 %d 条（decision=accept）的 major_beats 少于 %d 条"
                        "（一集至少要主事件 + 反制两个可拍节拍）"
                        % (position, MIN_MAJOR_BEATS))
                if use_v3:
                    errors.extend(_boundary_v3_accept_errors(position, row))
                    warnings.extend(_boundary_v3_accept_warnings(position, row))

    count = max(0, int(episode_count or 0))
    # 集数 == accept 条数 由代码切分保证（build_plan_from_boundaries），这里不再判。
    # 「用户指定集数」分支只保留一条提示：accept 数与最终集数不同时要说清取舍。
    if requested is not None and len(accepted) != count:
        warnings.append(
            "accept 断点共 %d 个，当前拆成 %d 集；用户指定集数优先，"
            "请在 warnings 说明两者的取舍理由" % (len(accepted), count))

    if count < EPISODE_COUNT_MIN or count > EPISODE_COUNT_MAX:
        errors.append("分集集数必须在 %d~%d 集之间，当前 %d 集"
                      % (EPISODE_COUNT_MIN, EPISODE_COUNT_MAX, count))

    min_rejected = MIN_REJECTED_BOUNDARIES_V3 if use_v3 else MIN_REJECTED_BOUNDARIES
    if len(rejected) < min_rejected:
        errors.append("至少要有 %d 个被拒绝的候选断点，并写明拒绝理由（当前 %d 个）"
                      % (min_rejected, len(rejected)))

    # 追加规划只对新章负责：与 count_invariants 的 unplanned_chapters 豁免同一语义。
    # 否则既有章节的正文永远不会被新批次的候选覆盖，追加任务会被「分布不合规」判死。
    scope = None
    if append_only:
        scope = {_positive_int(entry.get("chapter"))
                 for entry in boundaries if isinstance(entry, dict)}
        scope.discard(None)
        if not scope:
            scope = None
    total_lines, offsets, chapter_lines = _boundary_geometry(text, plan, scope)
    positions = []
    for entry in boundaries:
        if not isinstance(entry, dict):
            continue
        position = _absolute_boundary_line(entry, offsets, chapter_lines)
        if position is not None:
            positions.append(position)
    issues = _boundary_coverage_issues(positions, total_lines)
    if issues:
        # 切分由代码保证覆盖，所以这里判的是**审查范围**：模型是否扫过全篇。
        # 当候选只有一个点或拒绝候选严重不足时，确属审查未扫全篇（判错并驱动重出）；
        # 当模型已充分审查并给出足够候选断点（含 accept/reject）时，位置偏离多属故事自然情节起伏，
        # 记为 warning 供人检视与调优，不作为阻断性 error 拖入多轮重跑死循环。
        msg = ("候选断点分布不合规：%s；必须把全篇所有候选位置都列出来，"
               "只挑一个点不算审查过全篇" % "；".join(issues))
        if len(boundaries) <= 1 or len(rejected) < min_rejected:
            errors.append(msg)
        else:
            warnings.append(msg)

    return {"errors": errors, "warnings": warnings,
            "counts": {"total": len(boundaries), "accepted": len(accepted),
                       "rejected": len(rejected)}}


def sparse_accept_issues(boundaries: Any, total_lines: int) -> List[str]:
    """「列了多个候选却只接受一条」的自洽门（C-BOUNDARY-DENSITY@1）。

    原文不短、模型自己又列了 ≥3 条候选，却只 accept ≤1 条：说明判据被窄化成
    「外部结果已落地」，切分结果必然是一集吞全文。判 error 而非 warning，是因为
    只有 error 会进入既有修复轮驱动重判。accept 为 0 的极端情况交给既有「没有
    可切分的 accept」错误，这里不重复报。
    """
    candidates = ([entry for entry in boundaries if isinstance(entry, dict)]
                  if isinstance(boundaries, list) else [])
    accepted = [entry for entry in candidates
                if str(entry.get("decision") or "").strip().lower() == "accept"]
    if int(total_lines or 0) < 60 or len(candidates) < 3 or not accepted:
        return []
    if len(accepted) > 1:
        return []
    return ["全文共 %d 行、你列了 %d 个候选断点，却只接受 %d 个——等于把整篇塞进一集。"
            "请重新逐条审视候选：主角处境/关系/选择发生不可撤销改变（从隐忍到反抗、"
            "从被动待毙到有明确死线、关系破裂、秘密暴露）处都可以作为集尾，"
            "不要求外部结果已完成；只有同一连续动作还在进行中"
            "（打斗中途、同一句对白中途）不可切。"
            % (int(total_lines), len(candidates), len(accepted))]


def _merge_reasoned(warnings: List[Any]) -> bool:
    """warnings 是否明确说明了「合并两处状态变化」的理由。"""
    for message in warnings or []:
        text = str(message or "")
        if STATE_CHANGE_MERGE_WORD in text and \
                any(subject in text for subject in STATE_CHANGE_MERGE_SUBJECTS):
            return True
    return False


def state_change_errors(state_changes: Any, episode_count: int,
                        warnings: List[Any], requested: Optional[int] = None,
                        append_only: bool = False) -> List[str]:
    """清单与集数必须自洽：缺清单 / 条目残缺 / 集数与条数不一致 → errors。

    ``requested`` 是用户指定的集数（``None`` = 智能推荐）：
    - 智能推荐：集数是**从清单推出来的**，所以 ``episode_count`` 必须等于清单条数。
      唯一豁免是 ``warnings`` 明确写了「合并两处状态变化」的理由——合并是模型主动
      做的取舍，必须留痕；多拆（集数 > 条数）没有豁免，那说明清单漏数。
    - 用户指定集数：用户指定优先，「恰好 N 集」是硬约束，所以这里**不强求相等**
      （否则两个硬要求互斥）；清单仍必填，条数与集数的关系由调用方以警告提示。
    - ``append_only``：追加规划只对新章负责，旧计划的集可能早于本契约，无法补齐
      清单；因此只保留「有清单 + 条目完整」，不比条数。
    """
    if not isinstance(state_changes, list) or not state_changes:
        return [MISSING_STATE_CHANGES]
    errors: List[str] = []
    for position, entry in enumerate(state_changes, start=1):
        row = entry if isinstance(entry, dict) else {}
        for field in STATE_CHANGE_FIELDS:
            if field == "ordinal":
                present = _positive_int(row.get(field)) is not None
            else:
                present = bool(str(row.get(field) or "").strip())
            if not present:
                errors.append(
                    "state_changes 第 %d 条缺少 %s（每条都要有 ordinal/change/evidence/hook）"
                    % (position, field))
    if requested is not None or append_only:
        return errors
    total = len(state_changes)
    count = max(0, int(episode_count or 0))
    if count != total and not (count < total and _merge_reasoned(warnings)):
        errors.append(
            "列出了 %d 处不可逆状态变化，却只拆了 %d 集；"
            "一集对应一处状态变化 + 一个集尾钩子，请按清单拆集"
            "（若确实要合并两处，须在 warnings 说明合并理由）"
            % (total, count))
    return errors


def _coverage_tolerance(chapter_lines: int) -> int:
    """该章允许的问题行数：``max(1, floor(章行数 × COVERAGE_TOLERANCE_RATIO))``。

    下限 1 是刻意为之：极短章（3 行）的 floor 会是 0，漏 1 行就判死整个分集任务，
    而那一行很可能只是行区间边界误差。整章未分配仍由「没有分配到任何分集」恒
    error 兜住，短章漏满不会被放过。
    """
    return max(1, int(int(chapter_lines or 0) * COVERAGE_TOLERANCE_RATIO))


def count_invariants(plan: Dict[str, Any], source: str = "",
                     requested: Optional[int] = None) -> Dict[str, Any]:
    """集数不变量（硬校验）：编号连续、无空集、覆盖不重不漏、指定集数相等。

    「数量对」与「切得好」是两件事：本函数只回答数量与原文覆盖，边界是否成立由
    提示词的七问/三理由（laoli §5.3 / §5.4）与审核兜底，不用字数阈值判定。

    返回::

        {
          "ok": bool,
          "errors": List[str],          # 简体中文，点名集号或章行
          "warnings": List[str],        # 覆盖率在容差内的漏行/重复（不改 ok）
          "counts": {
            "episodes": int, "requested": int|None,
            "empty_episodes": List[int],       # 无 used 字数的集
            "duplicate_lines": int,            # 被两个 used 区间覆盖的行数
            "missing_lines": int,              # 未被任何区间（used/deferred）覆盖的行数
            "hook_missing_episodes": List[int] # hook 或 exit_state 为空的集
          }
        }

    **覆盖分级（F6/R9）**：**逐章按行数**判定——某章的问题行数（漏行 +
    重复覆盖）``> max(1, floor(该章总行数 × COVERAGE_TOLERANCE_RATIO))`` 时该章的
    覆盖文案进 ``errors``，否则进 ``warnings``（不改 ok）。下限 1 让极短章的
    单行边界误差不至于判死任务。**口径是「按章」不是「全文总量」**：
    不允许用大章的富余抵消小章的缺口（6 行短章漏 5 行只占全文 1%，但那是一整段
    剧情被静默丢弃）。依据：行边界误差是模型输出的常态，而偏差重排只能重跑最后
    一批、改不到前批，若一律硬失败会让「指定集数」几乎必然失败。
    **整章未分配例外**：某章完全没有分配到任何分集 → 恒 ``errors``（「第 %d 章没有
    分配到任何分集」），不受容差影响。「指定 N 集实际 M 集」「集号断档」「空集」
    「hook/exit_state 缺失」同样不参与分级（空集在 validate_plan 只发
    ``capacity_empty`` warning 的既有语义不变）。

    覆盖统计以 ``source`` 为准（给了就用它的真实行数）；没给 ``source`` 时退回
    ``plan["source_index"]``。两者都没有时无法判定覆盖，``duplicate_lines`` /
    ``missing_lines`` 记 0，且不产出覆盖类错误——不凭猜测报漏行。
    """
    plan = plan if isinstance(plan, dict) else {}
    episodes = plan.get("episodes")
    episodes = episodes if isinstance(episodes, list) else []
    target = _positive_int(requested)
    if target is None:
        target = _positive_int(plan.get("requested_episode_count"))

    errors: List[str] = []
    warnings: List[str] = []
    if target is not None and target != len(episodes):
        errors.append("指定 %d 集，实际 %d 集" % (target, len(episodes)))

    # 章节行数：source 是 canonical，plan.source_index 只作退路。
    line_counts: Dict[int, int] = {}
    chapter_rows = chapter_index(source) if source else []
    if chapter_rows:
        for chapter in chapter_rows:
            line_counts[int(chapter["num"])] = int(chapter.get("line_count") or 0)
    else:
        for row in plan.get("source_index") or []:
            if not isinstance(row, dict):
                continue
            try:
                num = int(row.get("num"))
            except (TypeError, ValueError):
                continue
            line_counts[num] = int(row.get("line_count") or 0)

    empty_episodes: List[int] = []
    hook_missing: List[int] = []
    used_by_chapter: Dict[int, List[Tuple[int, int]]] = {}
    all_by_chapter: Dict[int, List[Tuple[int, int]]] = {}
    for index, item in enumerate(episodes, start=1):
        if not isinstance(item, dict):
            errors.append("分集编号必须从 EP-001 连续：第 %d 个分集写的是 EP-%03d"
                          % (index, 0))
            continue
        raw_ep = item.get("ep")
        ep = _positive_int(raw_ep)
        if ep is None or ep != index:
            try:
                written = int(raw_ep)
            except (TypeError, ValueError):
                written = 0
            errors.append("分集编号必须从 EP-001 连续：第 %d 个分集写的是 EP-%03d"
                          % (index, written if written > 0 else 0))
            ep = ep or index
        if not str(item.get("hook") or "").strip() or \
                not str(item.get("exit_state") or "").strip():
            hook_missing.append(int(ep))
        used_spans: List[Tuple[int, int]] = []
        for span in item.get("source_spans") or []:
            if not isinstance(span, dict):
                continue
            try:
                chapter = int(span.get("chapter"))
                start = int(span.get("start_line"))
                end = int(span.get("end_line"))
            except (TypeError, ValueError):
                continue
            if start < 1 or end < start:
                continue
            all_by_chapter.setdefault(chapter, []).append((start, end))
            if not is_deferred(span):
                used_spans.append((chapter, start, end))
        if not used_spans:
            empty_episodes.append(int(ep))
            errors.append("第 %d 集没有可演的原文（source_spans 为空或全是 deferred）"
                          % int(ep))
        for chapter, start, end in used_spans:
            used_by_chapter.setdefault(chapter, []).append((start, end))

    # 原文覆盖分级（F6/R9）：先按章收集问题区间与问题行数，循环结束后**逐章**
    # 判定——某章问题行数 > floor(该章行数 × 容差) 才进 errors，否则 warnings。
    # 口径是「按章」不是「全文总量」：不允许用大章的富余抵消小章的缺口。
    coverage_issues: List[Tuple[str, int, int, int]] = []
    problem_lines_by_chapter: Dict[int, int] = {}
    duplicate_lines = 0
    for chapter, spans in sorted(used_by_chapter.items()):
        limit = int(line_counts.get(chapter) or 0)
        cursor = 1
        for start, end in sorted(spans):
            if limit:
                end = min(end, limit)
                if start > limit:
                    continue
            if start < cursor:
                # 重叠区间从本段起点算到「上一段已覆盖到的最后一行」。
                overlap_start, overlap_end = start, min(end, cursor - 1)
                if overlap_start <= overlap_end:
                    overlap_rows = overlap_end - overlap_start + 1
                    duplicate_lines += overlap_rows
                    problem_lines_by_chapter[chapter] = \
                        problem_lines_by_chapter.get(chapter, 0) + overlap_rows
                    coverage_issues.append(
                        ("duplicate", chapter, overlap_start, overlap_end))
            cursor = max(cursor, end + 1)

    missing_lines = 0
    for chapter, limit in sorted(line_counts.items()):
        if limit <= 0:
            continue
        registered = sorted((max(1, start), min(limit, end))
                            for start, end in all_by_chapter.get(chapter, [])
                            if start <= limit and end >= 1)
        if not registered:
            # 整章缺失恒为 error，不参与覆盖率容差：短章整段消失可能只占 1%，
            # 但那是一整段剧情被静默丢弃（容差只该容忍章内边界行误差）。
            missing_lines += limit
            errors.append("第 %d 章没有分配到任何分集" % chapter)
            continue
        cursor = 1
        for start, end in registered:
            if start > cursor:
                missing_lines += start - cursor
                problem_lines_by_chapter[chapter] = \
                    problem_lines_by_chapter.get(chapter, 0) + (start - cursor)
                coverage_issues.append(("missing", chapter, cursor, start - 1))
            cursor = max(cursor, end + 1)
        if cursor <= limit:
            missing_lines += limit - cursor + 1
            problem_lines_by_chapter[chapter] = \
                problem_lines_by_chapter.get(chapter, 0) + (limit - cursor + 1)
            coverage_issues.append(("missing", chapter, cursor, limit))

    # 逐章容差：容忍行数 = max(1, floor(该章总行数 × 5%))；问题行数「大于」才
    # error（恰好等于容忍量算 warning，边界落在 > 而不是 >=）。下限 1 让极短章
    # 的单行边界误差不至于判死任务，同时不影响「6 行漏 5 行」这类真丢剧情。
    over_chapters = {
        chapter for chapter, rows in problem_lines_by_chapter.items()
        if rows > _coverage_tolerance(line_counts.get(chapter))
    }
    for kind, chapter, start, end in coverage_issues:
        bucket = errors if chapter in over_chapters else warnings
        if kind == "duplicate":
            bucket.append("第 %d 章第 %d-%d 行同时属于两个分集（重复覆盖）"
                          % (chapter, start, end))
        else:
            bucket.append("第 %d 章第 %d-%d 行没有归属任何分集（漏行）"
                          % (chapter, start, end))

    counts = {
        "episodes": len(episodes),
        "requested": target,
        "empty_episodes": empty_episodes,
        "duplicate_lines": duplicate_lines,
        "missing_lines": missing_lines,
        "hook_missing_episodes": hook_missing,
    }
    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "counts": counts}


def planning_batches(text: str, max_chars: int = 18000,
                     split_chapters: bool = False) -> List[List[Dict[str, Any]]]:
    """Group chapter spans into bounded semantic-planning calls.

    ``split_chapters=False``（默认）：按章聚合，**绝不把一章按行切成两块分进两个
    批次**。单章独用时允许超过 ``max_chars``（软上限）——批次边界不再是剧情边界，
    同一章不会被硬拆进两集（原来「一章两半分进两集」的成因）。

    ``split_chapters=True``：沿用旧行为（逐行切块），仅供旧调用与回归测试使用；
    超长行无法整行容纳时仍抛 ``ValueError``。

    两种模式返回结构一致：每项都是 chapter dict（含 ``body`` / ``_line_start`` /
    ``_line_end`` / ``line_count`` / ``chars``），调用方无需分支。
    """
    chapters = chapter_index(text)
    if not chapters:
        return []
    limit = max(1000, int(max_chars))
    if split_chapters:
        return _planning_batches_by_lines(chapters, limit)
    batches: List[List[Dict[str, Any]]] = []
    current: List[Dict[str, Any]] = []
    current_chars = 0
    for chapter in chapters:
        line_count = int(chapter.get("line_count") or 0)
        chapter_chars = int(chapter.get("chars") or 0)
        if not chapter_chars:
            chapter_chars = len(str(chapter.get("body") or ""))
        chunk = dict(chapter, _line_start=1, _line_end=line_count)
        # 软上限：只有「当前批已有内容」时才为容量开新批；空批永远接纳这一章，
        # 即使它单独就超过上限——切章比超容量更伤剧情。
        if current and current_chars + chapter_chars > limit:
            batches.append(current)
            current = []
            current_chars = 0
        current.append(chunk)
        current_chars += chapter_chars
    if current:
        batches.append(current)
    return batches


def _planning_batches_by_lines(chapters: List[Dict[str, Any]],
                               limit: int) -> List[List[Dict[str, Any]]]:
    """旧行为：按行把超长章切成 ``limit`` 字以内的块（``split_chapters=True``）。"""
    batches: List[List[Dict[str, Any]]] = []
    current: List[Dict[str, Any]] = []
    current_chars = 0
    for chapter in chapters:
        body_lines = str(chapter.get("body") or "").splitlines()
        chunks: List[Dict[str, Any]] = []
        start = 0
        while start < len(body_lines):
            end = start
            size = 0
            while end < len(body_lines) and size + len(body_lines[end]) <= limit:
                size += len(body_lines[end])
                end += 1
            if end == start:
                raise ValueError("第 %d 章第 %d 行超过单批语义规划上限，无法按完整行拆分" %
                                 (int(chapter["num"]), start + 1))
            chunks.append(dict(chapter, body="\n".join(body_lines[start:end]),
                               line_count=end - start, _line_start=start + 1,
                               _line_end=end, chars=size))
            start = end
        for chunk in chunks:
            chapter_chars = len(str(chunk.get("body") or ""))
            if current and current_chars + chapter_chars > limit:
                batches.append(current)
                current = []
                current_chars = 0
            current.append(chunk)
            current_chars += chapter_chars
    if current:
        batches.append(current)
    return batches


def _split_chapter(chapter: Dict[str, Any], target_chars: int,
                   deferred: Dict[int, str] = None) -> List[Dict[str, Any]]:
    """按**used 行字数**把一章切成连续、互不重叠的区间。

    A2 关键点：``deferred``（{行号: 理由}）里的行**不计入容量**——它们仍会被
    登记成一个 ``kind="deferred"`` 的区间（每一行都要有归属），但不会把当前
    集撑满。这样回忆、设定铺垫、重复解释就能延后，而不是被全塞进来挤掉对白。

    ``deferred`` 缺省（None/空）时与旧实现逐字节一致，且**不写 kind 字段**，
    旧 plan 与旧输出零迁移。

    切点只落在行边界；kind 切换处强制断开，保证每个返回区间只有单一 kind。
    """
    body_lines = str(chapter.get("body") or "").splitlines()
    if not body_lines:
        return []
    target_chars = max(MIN_SOURCE_CHARS, int(target_chars or DEFAULT_SOURCE_CHARS))
    deferred = {int(n): str(r or "").strip() for n, r in (deferred or {}).items()}
    chunks: List[Dict[str, Any]] = []
    start = 0
    current = 0
    for idx, line in enumerate(body_lines):
        line_no = idx + 1
        if line_no in deferred:
            # 先把前面累计的 used 行收成一个区间，deferred 行单独登记
            if start < idx:
                chunks.append({"start_line": start + 1, "end_line": idx})
            reason = deferred[line_no]
            previous = chunks[-1] if chunks else None
            if (previous is not None
                    and previous.get("kind") == "deferred"
                    and previous["end_line"] == line_no - 1
                    and previous.get("reason") == reason):
                previous["end_line"] = line_no
            else:
                chunks.append({"start_line": line_no, "end_line": line_no,
                               "kind": "deferred", "reason": reason})
            start = idx + 1
            current = 0
            continue
        current += len(line)
        if current >= target_chars and idx + 1 < len(body_lines):
            chunks.append({"start_line": start + 1, "end_line": idx + 1})
            start = idx + 1
            current = 0
    if start < len(body_lines):
        chunks.append({"start_line": start + 1, "end_line": len(body_lines)})
    return chunks or [{"start_line": 1, "end_line": len(body_lines)}]


def _span_chars(chapter: Dict[str, Any], span: Dict[str, Any]) -> int:
    """区间**计入集容量**的原文字数。

    ``kind="deferred"`` 的区间计 0：它延后到后续集或压缩成画面，不占本集容量。
    这是 A2 与 T0 换算链的接缝——换算链不变，只改变「哪些行参与累计」。
    """
    lines = str(chapter.get("body") or "").splitlines()
    start = max(1, int(span.get("start_line") or 1))
    end = min(len(lines), int(span.get("end_line") or len(lines)))
    if is_deferred(span):
        return 0
    return len("".join(lines[start - 1:end]))


def _episode_capacity_chars(index: Dict[int, Dict[str, Any]],
                            spans: List[Dict[str, Any]]) -> int:
    """本集 used 区间去重取并集后的**去空白**字数（与 chapter_index.chars 同口径）。"""
    by_chapter: Dict[int, List[Dict[str, Any]]] = {}
    for span in spans or []:
        if not isinstance(span, dict) or is_deferred(span):
            continue
        try:
            chapter = int(span.get("chapter"))
        except (TypeError, ValueError):
            continue
        by_chapter.setdefault(chapter, []).append(span)
    total = 0
    for chapter, rows in by_chapter.items():
        body = str((index.get(chapter) or {}).get("body") or "")
        if not body:
            continue
        lines = body.splitlines()
        line_nums = set()
        for span in rows:
            try:
                start = max(1, int(span.get("start_line") or 1))
                end = min(len(lines), int(span.get("end_line") or len(lines)))
            except (TypeError, ValueError):
                continue
            if start <= end:
                line_nums.update(range(start, end + 1))
        total += len(re.sub(r"\s", "", "".join(lines[n - 1] for n in sorted(line_nums))))
    return total


def _first_sentence(text: str, fallback: str) -> str:
    compact = " ".join(str(text or "").split())
    if not compact:
        return fallback
    for mark in ("。", "！", "？", ".", "!", "?"):
        pos = compact.find(mark)
        if 0 < pos < 72:
            return compact[: pos + 1]
    return compact[:72] + ("…" if len(compact) > 72 else "")


def _span_text(chapter: Dict[str, Any], span: Dict[str, Any]) -> str:
    lines = str(chapter.get("body") or "").splitlines()
    start = max(1, int(span.get("start_line") or 1))
    end = min(len(lines), int(span.get("end_line") or len(lines)))
    return "\n".join(lines[start - 1:end]).strip()


def _sentences(text: str, limit: int = 12) -> List[str]:
    """Extract short source-grounded units for a usable candidate contract.

    This is intentionally deterministic: it gives the writer a traceable
    scaffold without pretending that character intent can be inferred with
    certainty before the writing model sees the source dossier.
    """
    compact = " ".join(str(text or "").split())
    if not compact:
        return []
    pieces = [part.strip() for part in re.split(r"(?<=[。！？!?；;])\s*|\s{2,}", compact) if part.strip()]
    if len(pieces) == 1 and len(pieces[0]) > 90:
        pieces = [pieces[0][i:i + 72].strip() for i in range(0, len(pieces[0]), 72)]
    return pieces[:max(1, int(limit))]


def _contract_from_source(source_text: str, ep_num: int, first_chapter: int,
                          previous_exit: str = "") -> Dict[str, Any]:
    """Build a source-grounded episode contract from sentence-level evidence."""
    units = _sentences(source_text, limit=16)
    if not units:
        units = ["本集来源区间为空，无法形成剧情契约"]
    first = units[0]
    last = units[-1]
    middle = units[max(0, len(units) // 2 - 1):max(1, len(units) // 2 + 1)]
    pressure_markers = ("但", "却", "然而", "阻拦", "追", "杀", "拒绝", "威胁", "发现", "突然", "没想到")
    pressure = next((u for u in units[1:] if any(mark in u for mark in pressure_markers)), units[min(1, len(units) - 1)])
    turn = next((u for u in units[2:] if any(mark in u for mark in ("却", "然而", "突然", "原来", "反而", "转身", "只见"))), middle[-1])
    payoff = units[-2] if len(units) > 2 else last
    entering = previous_exit or "从第 %d 章来源区间的既有局势进入：%s" % (first_chapter, first)
    return {
        "title": "第 %d 集 · %s" % (ep_num, _first_sentence(first, "本集开场")),
        "entering_state": entering[:180],
        "hook": first[:180],
        "goal": "主角必须围绕“%s”采取行动并改变局势" % first[:72],
        "opposition": "阻力由原文事件“%s”具体呈现" % pressure[:100],
        "first_strategy": "主角先以“%s”推进目标" % first[:100],
        "turn": "局势在“%s”处发生反制或信息变化" % turn[:110],
        "local_payoff": "本集先兑现“%s”带来的局部结果" % payoff[:110],
        "exit_state": "集末停在“%s”，人物关系、信息或资源位置发生变化" % last[:120],
        "next_episode_first_action": "下一集从“%s”造成的直接后果开始" % last[:120],
        "major_beats": [unit[:160] for unit in units[:6]],
        "planning_evidence": [
            {"kind": "opening", "text": first},
            {"kind": "pressure", "text": pressure},
            {"kind": "turn", "text": turn},
            {"kind": "exit", "text": last},
        ],
    }


def _scaffold_state_change(item: Dict[str, Any]) -> Dict[str, Any]:
    """离线草稿的一条状态变化：只从本集已生成的契约字段与来源区间派生。

    离线切分没有语义模型，本函数**不新增剧情**：``change`` 取已经由原文末句生成的
    ``exit_state``，``hook`` 取 ``hook``，``evidence`` 是本集的来源行区间。这样
    ``build_candidate_plan`` 产出的草稿与模型计划遵循同一条「先列后拆」契约，
    但仍只是草稿（``status="draft"``，``strict`` 校验不放行）。
    """
    spans = [row for row in (item.get("source_spans") or []) if isinstance(row, dict)]
    if spans:
        first = spans[0]
        last = spans[-1]
        evidence = "第 %s 章第 %s-%s 行" % (
            first.get("chapter"), first.get("start_line"), last.get("end_line"))
    else:
        evidence = "（本集来源区间为空）"
    return {
        "ordinal": int(item.get("ep") or 0),
        "change": str(item.get("exit_state") or "").strip(),
        "evidence": evidence,
        "hook": str(item.get("hook") or "").strip(),
    }


def build_candidate_plan(text: str, target_seconds: float = DEFAULT_TARGET_SECONDS,
                         deferred_spans: List[Dict[str, Any]] = None) -> Dict[str, Any]:
    """离线切分草稿。

    ``deferred_spans``：要延后/压缩的原文区间，形状与 ``source_spans`` 一致，
    例如 ``[{"chapter": 1, "start_line": 3, "end_line": 5, "reason": "设定铺垫"}]``。
    这些行仍会被登记（``kind="deferred"``），但不参与集容量累计。
    """
    chapters = chapter_index(text)
    if not chapters:
        raise ValueError("原著为空，无法生成分集候选")
    # 非法（转不了数字）仍抛——build 是写入口，吞掉调用方 bug 更危险；合法值再夹到 60~180。
    target_seconds = episode_budget.normalize_target_seconds(
        float(target_seconds if target_seconds is not None else DEFAULT_TARGET_SECONDS))
    # 唯一换算链：秒 → 对白字数 →（÷原文→台词折算率）原文目标字数。
    # ⛔ 不许再写 target_seconds * 35：那会与 episode_budget 的对白口径脱钩。
    capacity = episode_budget.chars_for_seconds(target_seconds)
    target_chars = max(MIN_SOURCE_CHARS, int(round(capacity["source_chars"])))

    # {章号: {行号: 理由}}——deferred 必须是「行级登记」，才能让未分配校验逐行放行。
    deferred_by_chapter: Dict[int, Dict[int, str]] = {}
    for row in deferred_spans or []:
        if not isinstance(row, dict):
            continue
        try:
            chapter_num = int(row.get("chapter"))
            start_line = int(row.get("start_line"))
            end_line = int(row.get("end_line"))
        except (TypeError, ValueError):
            raise ValueError("deferred_spans 的区间缺少 chapter/start_line/end_line：%r" % (row,))
        if end_line < start_line:
            raise ValueError("deferred_spans 区间越界（end < start）：%r" % (row,))
        reason = str(row.get("reason") or "").strip()
        if not reason:
            raise ValueError(
                "deferred_spans 第 %d 章第 %d-%d 行缺少 reason（延后理由）。\n"
                "    改法：写明为什么延后，例如 \"reason\": \"设定铺垫\"；"
                "若这段其实本集要用，就不要放进 deferred_spans。"
                % (chapter_num, start_line, end_line))
        bucket = deferred_by_chapter.setdefault(chapter_num, {})
        for line_no in range(start_line, end_line + 1):
            bucket[line_no] = reason

    units: List[Dict[str, Any]] = []
    for chapter in chapters:
        for span in _split_chapter(chapter, target_chars,
                                   deferred_by_chapter.get(int(chapter["num"]))):
            unit = {
                "chapter": int(chapter["num"]),
                "start_line": span["start_line"],
                "end_line": span["end_line"],
                "chars": _span_chars(chapter, span),
            }
            if span.get("kind"):
                unit["kind"] = span["kind"]
                unit["reason"] = span.get("reason") or ""
            units.append(unit)

    episodes: List[Dict[str, Any]] = []
    current: List[Dict[str, Any]] = []
    current_chars = 0
    for unit in units:
        # deferred 区间不占容量，也不应触发「集满了」的切分
        if (current and current_chars >= target_chars
                and not is_deferred(unit)
                and current_chars + unit["chars"] > target_chars * 1.35):
            episodes.append(current)
            current = []
            current_chars = 0
        current.append(unit)
        current_chars += unit["chars"]
    if current:
        episodes.append(current)

    chapter_lookup = {int(c["num"]): c for c in chapters}
    plan_episodes = []
    for ep_num, spans in enumerate(episodes, start=1):
        # deferred 区间不进入本集剧情契约：它们本集不演。
        source_text = "\n\n".join(
            _span_text(chapter_lookup[s["chapter"]], s)
            for s in spans if not is_deferred(s)).strip()
        chapter_nums = sorted({int(s["chapter"]) for s in spans})
        first_chapter = chapter_nums[0]
        contract = _contract_from_source(
            source_text, ep_num, first_chapter,
            previous_exit=plan_episodes[-1].get("exit_state", "") if plan_episodes else "",
        )
        plan_episodes.append({
            "ep": ep_num,
            "episode_id": "EP-%03d" % ep_num,
            "target_seconds": target_seconds,
            "source_spans": [dict(s, source_refs=["CH-%03d" % int(s["chapter"])]) for s in spans],
            **contract,
            "characters": [],
            "props": [],
            "estimated_seconds": round(target_seconds * max(0.55, min(1.45, sum(s["chars"] for s in spans) / max(target_chars, 1))), 1),
            "confidence": "source_scaffold",
            "warnings": (["本集跨越多个章节，请确认过渡"] if len(chapter_nums) > 1 else []) +
                        (["原文段落较长，建议人工检查切点"] if sum(s["chars"] for s in spans) > target_chars * 1.25 else []),
        })

    return {
        "schema_version": SCHEMA_VERSION,
        "plan_id": "plan-%s" % source_hash(text)[:12],
        "revision": 1,
        # Character based splitting is an offline scaffold only.  It has no
        # semantic model pass, so it must never satisfy the paid generation
        # gate by itself.  A model-assisted plan is promoted to ``ready``
        # only by ``build_semantic_plan`` after source validation.
        "status": "draft",
        "planning_method": "offline_character_fallback",
        "source_hash": source_hash(text),
        "target_seconds": target_seconds,
        "episode_count": len(plan_episodes),
        "source_index": source_index(chapters),
        "episodes": plan_episodes,
        # 离线草稿也遵守「先列后拆」：清单是派生量（见 _scaffold_state_change），
        # 不新增剧情；它让草稿与模型计划共用同一套校验口径，避免草稿永远缺清单。
        "state_changes": [_scaffold_state_change(item) for item in plan_episodes],
        "coverage": {"chapters": len(chapters), "episodes": len(plan_episodes)},
        "created_at": time.time(),
        "updated_at": time.time(),
        "warnings": ["这是离线切分草稿；需要模型完成语义分集并通过来源校验后才能生成剧本。"],
    }


# 单集契约字段：单一真源在 BOUNDARY_CONTRACT_FIELDS（accept 条必须带齐的那十项），
# 这里只保留旧名字供既有调用方/测试引用，不再手写第二份列表。
_CONTRACT_KEYS = BOUNDARY_CONTRACT_FIELDS


def _canonical_model_episode(raw: Dict[str, Any], index: int,
                             target_seconds: float) -> Dict[str, Any]:
    """Normalize provider output without inventing missing story facts."""
    item = dict(raw) if isinstance(raw, dict) else {}
    ep = int(item.get("ep") or item.get("episode") or index)
    spans = item.get("source_spans") or item.get("sourceSpans") or item.get("source_ranges") or []
    normalized_spans = []
    for span in spans if isinstance(spans, list) else []:
        if not isinstance(span, dict):
            continue
        chapter = span.get("chapter") or span.get("chapter_num") or span.get("chapterNo")
        start = span.get("start_line") or span.get("startLine") or span.get("start")
        end = span.get("end_line") or span.get("endLine") or span.get("end")
        try:
            entry = {
                "chapter": int(chapter), "start_line": int(start), "end_line": int(end),
                "source_refs": span.get("source_refs") or ["CH-%03d" % int(chapter)],
            }
            # A2：模型可以给每个区间标 used / deferred；两个字段都是可选的，
            # 缺省 kind 即 used（旧 plan / 旧输出不受影响）。
            if str(span.get("kind") or "").strip():
                # 归一成小写枚举，避免 plan 里同时出现 DEFERRED / deferred 两种写法
                entry["kind"] = str(span.get("kind")).strip().lower()
            if str(span.get("reason") or "").strip():
                entry["reason"] = str(span.get("reason")).strip()
            normalized_spans.append(entry)
        except (TypeError, ValueError):
            normalized_spans.append({"chapter": chapter, "start_line": start, "end_line": end})
    aliases = {"hook": ("hook", "hookBeat"), "turn": ("turn", "turning_point"),
               "local_payoff": ("local_payoff", "localPayoff"),
               "exit_state": ("exit_state", "exitState"),
               "entering_state": ("entering_state", "enteringState"),
               "first_strategy": ("first_strategy", "firstStrategy"),
               "next_episode_first_action": ("next_episode_first_action", "nextEpisodeFirstAction")}
    def text_list(value: Any) -> List[str]:
        if not isinstance(value, list):
            return []
        result = []
        for entry in value:
            if isinstance(entry, dict):
                text = entry.get("text") or entry.get("summary") or entry.get("name")
            else:
                text = entry
            if str(text or "").strip():
                result.append(str(text).strip())
        return result

    result: Dict[str, Any] = {
        "ep": ep,
        "episode_id": str(item.get("episode_id") or "EP-%03d" % ep),
        "target_seconds": float(item.get("target_seconds") or target_seconds),
        "source_spans": normalized_spans,
        "major_beats": text_list(item.get("major_beats") or item.get("beats")),
        "characters": text_list(item.get("characters")),
        "props": text_list(item.get("props")),
        "estimated_seconds": float(item.get("estimated_seconds") or item.get("estimatedSeconds") or target_seconds),
        "confidence": str(item.get("confidence") or "model"),
        "warnings": list(item.get("warnings") or []),
    }
    # 跨集叙事账的可选输入：plan 可以显式给事件因果与钩子承诺；缺省时账本留
    # 「待填」，不从这里猜。两个字段都不参与 validate_plan 的必填校验，
    # 因此旧 plan 不带它们仍然照常读取。
    for key in ("narrative_events", "narrative_hooks"):
        value = item.get(key)
        if isinstance(value, list):
            result[key] = [dict(row) for row in value if isinstance(row, dict)]
    # 不可逆状态变化清单：模型可以写在顶层（本函数看不到），也可以按集写。
    # 分集链路只回传 episodes，所以**按集的那一份必须原样保留**——它是清单在
    # 落盘后唯一还能到达 validate_plan 的载体（由 plan_state_changes 聚合）。
    raw_changes = item.get("state_changes")
    if not isinstance(raw_changes, list):
        raw_changes = item.get("stateChanges")
    if isinstance(raw_changes, list):
        result["state_changes"] = normalize_state_changes(raw_changes)
    # 候选断点清单：与 state_changes 同一处教训——链路只回传 episodes，顶层字段
    # 在交接处会丢，所以模型按提示词冗余到该集的那一份必须原样保留（含 reject：
    # 被拒绝的候选不属于任何一集，提示词要求把它归到最接近的那一集）。
    raw_boundaries = item.get("boundaries") or item.get("candidate_boundaries")
    if isinstance(raw_boundaries, list):
        result["boundaries"] = normalize_boundaries(raw_boundaries)
    for key in _CONTRACT_KEYS:
        names = aliases.get(key, (key,))
        value = next((item.get(name) for name in names if str(item.get(name) or "").strip()), "")
        result[key] = str(value).strip()
    # 六阶段分集卡的可选契约同样要过规范化：本函数是「模型输出 → 落盘计划」
    # 的唯一入口，白名单漏一个字段，提示词里要求的所有契约就全在交接处蒸发。
    for key in script_pipeline.EPISODE_CONTRACT_V2_FIELDS:
        value = item.get(key)
        if key in script_pipeline.STAGED_LIST_FIELDS:
            result[key] = text_list(value) if isinstance(value, list) else []
        else:
            result[key] = str(value or "").strip()
    return result


_CAPACITY_HINT_KEYS = (
    "total_source_chars", "per_ep_chars", "per_ep_chars_lo", "per_ep_chars_hi",
    "lo", "hi", "recommended", "raw_episodes", "basis", "is_suggestion",
    "seconds_per_episode", "seconds_min", "seconds_max",
)


def target_seconds_for(plan: Dict[str, Any], ep: int) -> float:
    """该集目标秒数（转发）：唯一实现在 ``episode_budget.target_seconds_for``。"""
    return episode_budget.target_seconds_for(plan, ep)


def target_seconds_map(plan: Dict[str, Any]) -> Dict[int, float]:
    """``{集号: 秒数}``：机检/批量校验一次性取用，避免逐集重复解析计划。"""
    out: Dict[int, float] = {}
    if not isinstance(plan, dict):
        return out
    plan_seconds = episode_budget.normalize_target_seconds(plan.get("target_seconds"))
    for row in plan.get("episodes") or []:
        if not isinstance(row, dict):
            continue
        try:
            ep = int(row.get("ep"))
        except (TypeError, ValueError):
            continue
        seconds = row.get("target_seconds")
        out[ep] = episode_budget.normalize_target_seconds(
            seconds if seconds is not None else plan_seconds, plan_seconds)
    return out


def _chars_floor_ceiling(per_ep: Any, row_target: Any) -> Tuple[int, int]:
    """容量行的原料字数对照区间（契约 C-CHARS-BASIS@1）：按该集目标时长派生。

    floor = 每集标称字数 × 单集下限秒 ÷ 该集目标秒；ceiling 用过载上限
    （EP_SECONDS_MAX × 1.1）。per_ep / row_target 非法（≤0 / 非数）时返回
    (0, 0)——前端遇 0 不渲染对照区间；两值恒为非负 int。
    """
    try:
        per_ep_value = float(per_ep)
        target_value = float(row_target)
    except (TypeError, ValueError):
        return 0, 0
    if (not math.isfinite(per_ep_value) or per_ep_value <= 0
            or not math.isfinite(target_value) or target_value <= 0):
        return 0, 0
    return (int(round(per_ep_value * episode_budget.EP_SECONDS_MIN / target_value)),
            int(round(per_ep_value * episode_budget.EP_SECONDS_MAX * 1.1
                      / target_value)))


def capacity_hint(total_source_chars: int,
                  target_seconds: float = DEFAULT_TARGET_SECONDS) -> Dict[str, Any]:
    """plan 顶层的容量结论：值全部直取 `episode_budget.estimate_episode_range`，不另算。

    ``seconds_per_episode`` 是本结论实际采用的单集秒数（归一后）；``seconds_min`` /
    ``seconds_max`` 是产品区间 60~180。三者都是**可观测字段**：前端与文档只读它们，
    不许按字数或写死的 60 秒自行反推。
    """
    sec = episode_budget.normalize_target_seconds(target_seconds)
    estimate = episode_budget.estimate_episode_range(total_source_chars, sec)
    hint = {key: estimate[key] for key in _CAPACITY_HINT_KEYS if key in estimate}
    hint["seconds_per_episode"] = estimate["seconds_per_episode"]
    hint["seconds_min"] = episode_budget.EP_SECONDS_MIN
    hint["seconds_max"] = episode_budget.EP_SECONDS_MAX
    return hint


def ensure_capacity_hint(plan: Dict[str, Any], source: str = "") -> Dict[str, Any]:
    """读取侧补齐顶层 ``capacity_hint``：已有值原样尊重，缺失才派生。

    `capacity_hint` 是「原文总字数 + target_seconds」的纯函数，读取时派生
    不需要改写 plan 文件，也不会因旧 plan 缺字段而丢信息。``source`` 只在其
    指纹与 plan 快照一致时用于统计总字数；不一致（原著已改）时退回
    ``plan.source_index``，避免拿新原文给旧计划重新定量。返回浅拷贝，
    不修改入参。
    """
    if not isinstance(plan, dict) or not plan:
        return plan
    hint = plan.get("capacity_hint")
    if isinstance(hint, dict) and hint:
        return plan
    total = sum(int(row.get("chars") or 0)
                for row in (plan.get("source_index") or []) if isinstance(row, dict))
    if source and str(plan.get("source_hash") or "") == source_hash(source):
        total = sum(int(chapter.get("chars") or 0) for chapter in chapter_index(source))
    result = dict(plan)
    # 交给 capacity_hint 归一：脏 target（"abc"/999/0）不能把读取侧变成 float() 异常。
    result["capacity_hint"] = capacity_hint(total, plan.get("target_seconds"))
    return result


def capacity_under_text(ep: int, chars: int, target_seconds: float,
                        per_ep: float) -> str:
    """本集原文覆盖量偏少的事实陈述（不写「建议 N 字」这类容量对比）。

    只回答「这集分到的原文够不够写、后果是什么」，不给「该有多少字」的第二把
    尺子——用户实测被「每集建议 3645 字」这类对比激怒。字数是主口径（契约
    C-CHARS-BASIS@1），秒数只作次要括注：按
    ``chars ÷（每集标称字数 ÷ 该集目标时长）`` 折算，与 ``_duration_advisory``
    同一口径，不另造换算系数。
    """
    seconds = (chars / (per_ep / target_seconds)
               if per_ep > 0 and target_seconds > 0 else 0.0)
    return ("capacity_under: 第%d集只覆盖 %d 字原文，内容偏少"
            "（折算约 %.0f 秒，仅供参考）；可考虑与相邻集合并或补充来源"
            % (int(ep), int(chars), seconds))


def _duration_advisory(ep: Any, chars: int, estimate: float, target: float,
                       per_ep: float) -> Optional[Dict[str, Any]]:
    """自报时长 vs 原文折算时长：结构化结果与文案共用同一判定。

    阈值只有 ``DURATION_CROSS_RATIO`` 一处；`validate_plan` 与
    `episode_capacity_report` 都从这里取，保证两条路径数字与文案一致。
    """
    if estimate <= 0 or chars <= 0 or target <= 0 or per_ep <= 0:
        return None
    derived = chars / (per_ep / target)
    ratio = max(estimate, derived) / min(estimate, derived)
    if ratio < DURATION_CROSS_RATIO:
        return None
    return {
        "ep": ep,
        "chars": int(chars),
        "declared_seconds": round(estimate, 1),
        "derived_seconds": round(derived, 1),
        "ratio": round(ratio, 1),
        "target_seconds": round(target, 1),
        "warning": ("duration_chars_mismatch: 第%s集自报 %.1fs，按 %d 字折算约 %.1fs"
                    "（%.1f 倍，目标 %.0fs）"
                    % (ep, estimate, int(chars), derived, ratio, target)),
    }


def episode_imbalance(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """逐集 used 字数的极值比：``最大集字数 / 最小集字数``。

    只认调用方给的逐集字数（``episode_capacity_report`` 与 ``validate_plan`` 都用
    ``_episode_capacity_chars`` 的同一口径），本函数不重算原文、不另造算法。
    最小集为 0 时按 1 处理：避免除零，同时让「有集完全没原文」变成极端失衡而不是漏判。
    少于 2 集返回 ``None``——单集谈不上集间失衡。
    """
    sizes: List[Tuple[int, int]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        try:
            ep = int(row.get("ep") or 0)
            chars = max(0, int(row.get("chars") or 0))
        except (TypeError, ValueError):
            continue
        sizes.append((ep, chars))
    if len(sizes) < 2:
        return None
    large_ep, large_chars = max(sizes, key=lambda item: item[1])
    small_ep, small_chars = min(sizes, key=lambda item: item[1])
    denominator = small_chars if small_chars > 0 else 1
    return {
        "large_ep": large_ep,
        "large_chars": large_chars,
        "small_ep": small_ep,
        "small_chars": small_chars,
        "ratio": large_chars / denominator,
    }


def imbalance_warning_text(detail: Dict[str, Any]) -> str:
    """失衡提示（只 warning 不拦）：> ``EPISODE_IMBALANCE_MAX`` 时文案加重。

    断点合不合法由七问与人工审核判，字数比例只负责把「切点可能错了」喊出来。
    """
    severe = detail["ratio"] > EPISODE_IMBALANCE_MAX
    return ("episode_imbalance: 第%s集 %d 字 / 第%s集 %d 字 = %.1f 倍，%s"
            % (detail["large_ep"], detail["large_chars"],
               detail["small_ep"], detail["small_chars"], detail["ratio"],
               "失衡明显，建议合并或重切（不拦截）" if severe else "建议合并或重切"))


def capacity_advisories(rows: List[Dict[str, Any]], hint: Dict[str, Any],
                        total_chars: int = 0) -> Dict[str, Any]:
    """集间均衡建议；只产文案，不参与 errors / ok 判定。

    **集数不在这里评判**（``count_status`` 恒 ``"ok"``、``count_warning`` 恒 ``None``）：
    集数已由 ``state_changes`` 条数与用户指定共同决定，容量再判一次集数就是第二把
    尺子。实测反例（projects/6）：2626 字被算成「容量建议 1~1 集」，前端把它渲染成
    弹窗标题「分集结果和原文容量对不上」，用户明确反感。``capacity_hint`` 仍保留在
    计划里供内部诊断与前端自查，但不再生成任何集数结论。

    `rows` 是 ``episode_capacity_report`` / ``validate_plan`` 的逐集行（需要 ep/chars）。
    均衡级：最大集/最小集字数 > ``CAPACITY_BALANCE_RATIO`` → episode_imbalance。
    ``hint`` / ``total_chars`` 只为兼容既有调用签名，不再参与判定。
    """
    episodes = [row for row in rows or [] if isinstance(row, dict)]
    detail = episode_imbalance(episodes)
    balance_ratio, balance_warning, balance_detail = None, None, None
    if detail and detail["ratio"] > CAPACITY_BALANCE_RATIO:
        balance_ratio = round(detail["ratio"], 2)
        balance_warning = imbalance_warning_text(detail)
        # 前端展示契约保持两位小数；判定仍用未取整的精确倍数。
        balance_detail = dict(detail, ratio=balance_ratio)
    return {
        "count_status": "ok",
        "count_warning": None,
        "balance_ratio": balance_ratio,
        "balance_warning": balance_warning,
        "balance_detail": balance_detail,
    }


def episode_capacity_report(plan: Dict[str, Any], source: str = "",
                            accepted_chars: Any = None) -> Dict[str, Any]:
    """指定集数 vs 实际集数，加逐集容量展示；只读，不参与 validate_plan。

    `requested_episode_count` 只有拆集任务按用户指定集数生成时才会写；旧 plan /
    智能推荐没有这个键 → `requested=None`、`requires_confirmation=False`，
    调用方的闸门自然跳过。`source` 只用于复用 `_episode_capacity_chars` 的
    同一套字数口径；不给就从 plan.source_index 里读每章总字数（不另造算法）。

    `accepted_chars` = 本项目已写剧本各集的 used 去空白字数。传入时多给一段
    `calibration`（本项目自己的 median/p25/p75，不足 3 集标 insufficient）；不传
    则不新增该键，旧输出逐字节可比。
    """
    plan = plan if isinstance(plan, dict) else {}
    raw_requested = plan.get("requested_episode_count")
    requested = None
    if isinstance(raw_requested, int) and not isinstance(raw_requested, bool):
        requested = raw_requested
    episodes = [row for row in (plan.get("episodes") or []) if isinstance(row, dict)]
    actual = len(episodes)
    hint = ensure_capacity_hint(plan, source).get("capacity_hint")
    if not isinstance(hint, dict) or not hint:
        hint = capacity_hint(0, plan.get("target_seconds"))
    per_ep = float(hint.get("per_ep_chars") or 0)
    lower = int(round(per_ep * CAPACITY_UNDER_RATIO))
    upper = int(round(float(hint.get("per_ep_chars_hi") or 0)))
    index = {int(row["num"]): row for row in chapter_index(source) if "num" in row} if source else {}
    source_rows = {int(row["num"]): row for row in (plan.get("source_index") or [])
                   if isinstance(row, dict) and "num" in row}
    rows, out_of_range = [], []
    for number, item in enumerate(episodes, start=1):
        ep = item.get("ep")
        ep = ep if isinstance(ep, int) and not isinstance(ep, bool) else number
        spans = [span for span in (item.get("source_spans") or []) if isinstance(span, dict)]
        if index:
            chars = _episode_capacity_chars(index, spans)
        else:
            # 没有原文可数时按 plan.source_index 的每章字数/行数折算；仅供展示，
            # 生产路径（worker/view/save/approve/initialize）都传 source，走精确口径。
            chars = 0
            for span in spans:
                try:
                    chapter = int(span.get("chapter"))
                    start = max(1, int(span.get("start_line") or 1))
                    end = int(span.get("end_line") or start)
                except (TypeError, ValueError):
                    continue
                row = source_rows.get(chapter)
                if not row:
                    continue
                line_count = max(1, int(row.get("line_count") or 1))
                covered = min(max(1, end - start + 1), line_count)
                chars += int(round(float(row.get("chars") or 0) * covered / line_count))
        status = "under" if lower and chars < lower else ("over" if upper and chars > upper else "ok")
        if status != "ok":
            out_of_range.append(ep)
        row_target = target_seconds_for(plan, ep)
        chars_floor, chars_ceiling = _chars_floor_ceiling(per_ep, row_target)
        rows.append({
            "ep": ep,
            "chars": chars,
            "chars_lower": lower,
            "chars_upper": upper,
            "status": status,
            "estimated_seconds": item.get("estimated_seconds"),
            # 每集自己的 target（旧计划/单集缺字段时逐级回退），只读展示用。
            "target_seconds": row_target,
            # 原料字数对照区间（契约 C-CHARS-BASIS@1）：前端零换算直接对照，
            # 不再消费 estimated_seconds 做展示判定；非法输入两值为 0 不渲染。
            "chars_floor": chars_floor,
            "chars_ceiling": chars_ceiling,
            "spans": [dict(span) for span in spans],
        })
    # `capacity_advisories` 只用容量解释「每集偏薄/失衡」，**不再判集数**：
    # 返回的 `count_status` 恒 "ok"、`count_warning` 恒 None（契约保留仅为不打断
    # 既有调用方），前端也不会再据此渲染「分集结果和原文容量对不上」。
    # 章节直选模式 / 章节库大书（>50章）不参与跨全书首尾集容量失衡与折算时长校验。
    is_chapter_direct = (
        str(plan.get("planning_method") or "").strip() == "chapter_direct"
        or str(plan.get("mode") or "").strip() == "chapter"
        or actual > 50
    )
    if is_chapter_direct:
        advisories = {
            "count_status": "ok",
            "count_warning": None,
            "balance_ratio": None,
            "balance_warning": None,
            "balance_detail": None,
        }
    else:
        advisories = capacity_advisories(rows, hint)
    # 自报时长 vs 字数折算：结构化结果供前端逐集展示，判定阈值与 validate_plan 同源。
    # ⛔ estimated_seconds 是「这集实际多长」，**不能**过 normalize（那会夹到 60~180，
    #    一集 20 秒的短集会被当成 1 分钟，误报/漏报）；脏值按 0 处理，只影响本条建议。
    duration_mismatch = []
    if not is_chapter_direct:
        for row in rows:
            raw_estimate = row.get("estimated_seconds")
            try:
                estimate_sec = float(raw_estimate) if raw_estimate not in (None, "") else 0.0
            except (TypeError, ValueError):
                estimate_sec = 0.0
            advisory = _duration_advisory(
                row.get("ep"), int(row.get("chars") or 0), estimate_sec,
                episode_budget.normalize_target_seconds(row.get("target_seconds")), per_ep)
            if advisory:
                duration_mismatch.append(advisory)
    report = {
        "requested": requested,
        "actual": actual,
        "match": None if requested is None else requested == actual,
        "requires_confirmation": bool(requested is not None and requested != actual),
        "capacity_hint": hint,
        "episodes": rows,
        "out_of_range": out_of_range,
        "count_status": advisories["count_status"],
        "count_warning": advisories["count_warning"],
        "balance_ratio": advisories["balance_ratio"],
        "balance_warning": advisories["balance_warning"],
        "balance_detail": advisories["balance_detail"],
        "duration_mismatch": duration_mismatch,
        # 既有 advisory 文案的汇总通道：自由生成只提示、不进 errors / ok。
        "warnings": [text for text in (
            advisories["count_warning"], advisories["balance_warning"],
            *[row.get("warning") for row in duration_mismatch],
        ) if str(text or "").strip()],
    }
    if accepted_chars is not None:
        report["calibration"] = episode_budget.capacity_reference_from_accepted(
            accepted_chars)
    return report


def build_semantic_plan(text: str, model_output: Dict[str, Any],
                        target_seconds: float = DEFAULT_TARGET_SECONDS,
                        existing_plan: Dict[str, Any] = None,
                        append_only: bool = False,
                        target_episodes: Optional[int] = None,
                        mode: str = PLAN_MODE_ADAPTED) -> Dict[str, Any]:
    """从结构化模型输出组装可保存的计划（**两段式**：模型审断点，代码切集）。

    段 1（模型）只负责语义判断：交出 ``boundaries`` 审查表（七问 + 三层理由 +
    accept/reject；accept 条带本集契约字段）。段 2（代码）由
    ``build_plan_from_boundaries`` 机械切出 ``source_spans`` 与集数——**模型返回的
    ``episodes`` 一律丢弃**（两件事由同一个模型做必不自洽：判了 3 个可接受断点却切成
    2 集，候选还只从第 87 行才扫起）。模型仍给了 episodes 且与代码切分不一致时，
    只记一条 warning，不报错。

    兼容分支：没有 ``boundaries`` 的旧输出（外部导入 / 旧计划 / 追加规划的既有集）
    继续按旧规则读取，行为与改动前逐字一致。
    """
    chapters = chapter_index(text)
    if not chapters:
        raise ValueError("原著为空，无法生成语义分集")
    raw_output = model_output if isinstance(model_output, dict) else {}
    raw_episodes = raw_output.get("episodes")
    raw_boundaries = raw_output.get("boundaries")
    has_boundaries = isinstance(raw_boundaries, list) and bool(raw_boundaries)
    if append_only:
        # 追加规划只补新章，切分坐标不能覆盖既有集：仍以调用方给的集为准。
        if not isinstance(raw_episodes, list) or not raw_episodes:
            raise ValueError("追加规划缺少 episodes 数组")
    elif not isinstance(raw_episodes, list) or not raw_episodes:
        # 新契约下模型不再输出 episodes，episodes 由段 2 生成。
        if not has_boundaries:
            raise ValueError("模型分集结果缺少 episodes 数组（也没有 boundaries 审查表）")
    target_seconds = episode_budget.normalize_target_seconds(
        float(target_seconds if target_seconds is not None else DEFAULT_TARGET_SECONDS))
    total_chars = sum(int(c.get("chars") or 0) for c in chapters)
    old_episodes: List[Dict[str, Any]] = []
    offset = 0
    if append_only:
        if not isinstance(existing_plan, dict) or not existing_plan:
            raise ValueError("追加规划缺少已有分集计划")
        existing_plan = migrate_legacy_plan(existing_plan, "")
        if existing_plan.get("migration_state") == "source_unverified":
            raise ValueError("旧版分集计划来源未验证，不能追加；请全量重新规划")
        scope = append_source_scope(existing_plan, text)
        if not scope["ok"]:
            raise ValueError("；".join(scope["errors"]))
        if not scope["new_chapters"]:
            raise ValueError("没有新增章节可规划")
        new_chapter_nums = {int(chapter["num"]) for chapter in scope["new_chapters"]}
        old_episodes = list(existing_plan.get("episodes") or [])
        offset = len(old_episodes)
        for row in raw_episodes:
            if not isinstance(row, dict):
                continue
            spans = row.get("source_spans") or row.get("sourceSpans") or row.get("source_ranges") or []
            row_chapters = set()
            for span in spans if isinstance(spans, list) else []:
                if isinstance(span, dict):
                    try:
                        row_chapters.add(int(span.get("chapter") or span.get("chapter_num") or span.get("chapterNo")))
                    except (TypeError, ValueError):
                        pass
            if not row_chapters or not row_chapters.issubset(new_chapter_nums):
                raise ValueError("追加规划只能引用新增章节，模型结果引用了既有章节或无效区间")
        raw_episodes = [dict(row, ep=offset + idx, episode_id="EP-%03d" % (offset + idx))
                        if isinstance(row, dict) else row
                        for idx, row in enumerate(raw_episodes, 1)]
    # ── 段 2：代码切分（只认审查表；模型给的 episodes 一律丢弃）────────────
    boundary_plan: Optional[Dict[str, Any]] = None
    split_warnings: List[str] = []
    if has_boundaries and not append_only:
        boundary_plan = build_plan_from_boundaries(
            text, raw_boundaries, target_seconds,
            target_episodes=target_episodes, mode=mode)
        if boundary_plan["episodes"]:
            if isinstance(raw_episodes, list) and raw_episodes and \
                    _episode_signature(raw_episodes) != _episode_signature(boundary_plan["episodes"]):
                split_warnings.append(
                    "已按断点审查结果重新切分，模型给出的集数不作为依据")
        else:
            split_warnings.append("断点审查结果切不出任何分集，请检查 accept 条的位置")
    if boundary_plan is not None and boundary_plan["episodes"]:
        new_episodes = boundary_plan["episodes"]
    else:
        new_episodes = [_canonical_model_episode(row, offset + idx, target_seconds)
                        for idx, row in enumerate(raw_episodes or [], 1)]
    episodes = old_episodes + new_episodes
    plan = {
        "schema_version": SCHEMA_VERSION,
        "plan_id": "plan-%s" % source_hash(text)[:12],
        "revision": int(existing_plan.get("revision") or 0) + 1 if append_only else 1,
        "status": "draft",
        "planning_method": "model_semantic",
        "mode": mode if mode in PLAN_MODES else PLAN_MODE_ADAPTED,
        "source_hash": source_hash(text),
        "target_seconds": target_seconds,
        "episode_count": len(episodes),
        "source_index": source_index(chapters),
        "episodes": episodes,
        "coverage": {"chapters": len(chapters), "episodes": len(episodes)},
        "created_at": time.time(), "updated_at": time.time(),
        "warnings": list(split_warnings),
    }
    # 顶层清单：模型给了就用；没给就从各集条目聚合。分集链路只回传 episodes，
    # 顶层字段在结构化结果里已被丢弃，靠聚合才能把清单带进硬校验。
    raw_changes = raw_output.get("state_changes")
    plan["state_changes"] = (normalize_state_changes(raw_changes)
                             if isinstance(raw_changes, list)
                             else plan_state_changes({"episodes": episodes}))
    # 候选断点清单：模型**显式交了** boundaries（顶层或任一集冗余副本）才切到新契约。
    # 「每集冗余副本」是旧链路（v1）的落盘载体，仍要能聚合回来；v2 主链路直接给顶层。
    declared_boundaries = (isinstance(raw_boundaries, list) or
                           any(isinstance(row, dict) and isinstance(row.get("boundaries"), list)
                               for row in episodes))
    if declared_boundaries:
        plan["boundaries"] = plan_boundaries({"boundaries": raw_boundaries,
                                              "episodes": episodes})
        plan["planning_contract"] = _detect_contract_version(plan["boundaries"])
        if boundary_plan is not None:
            # 段 2 的判定（缺契约字段 / 空集 / 越界）随计划落盘：validate_plan 逐条并入
            # errors，修复轮喂回模型时能点名到「第几条 accept 缺哪个字段」。
            plan["boundary_split_errors"] = list(boundary_plan["errors"])
            plan["capacity_reference"] = dict(boundary_plan["capacity_reference"])
    # 追加计划自带来源范围标记：分集 worker 的校验调用点只传 strict/strict_count，
    # 不传 append_only；而边界覆盖判据必须知道「只对新章负责」，否则既有章节的正文
    # 永远没有候选覆盖，追加任务会被误判成「没有审查过全篇」。让 plan 自己携带范围
    # 比依赖每个调用点都记得传参可靠。
    if append_only:
        plan["append_only"] = True
    plan["capacity_hint"] = capacity_hint(total_chars, target_seconds)
    validation = validate_plan(plan, text, strict=False)
    if validation["errors"]:
        # 段 2 的说明（如「已按断点审查结果重新切分」）不能被失败文案顶掉：
        # 审核时要同时看到「为什么切」和「为什么没过」。
        plan["warnings"] = list(split_warnings) + ["模型分集未通过硬校验，需修订后再生成剧本"]
        plan["validation"] = validation
    else:
        plan["status"] = "ready"
        plan["warnings"] = list(split_warnings) + list(validation.get("warnings") or [])
    return plan




def _unassigned_message(chapter: int, start: int, end: int) -> str:
    """「未分配区间」的两段式报错：先点名行号，再给可照抄的两种修法。

    用户不该猜「这行到底该并进哪集、还是可以延后」。所以文案里直接给出
    可复制的 deferred 区间写法。
    """
    return (
        "第 %d 章存在未分配区间：第 %d-%d 行\n"
        "    改法（二选一）：① 把这些行并入某一集的 source_spans（不写 kind 即 used，本集要演）；"
        "② 若这些行本集不用（设定铺垫 / 回忆 / 重复解释），单独登记为 deferred 并写理由，例如 "
        "{\"chapter\": %d, \"start_line\": %d, \"end_line\": %d, \"kind\": \"deferred\", "
        "\"reason\": \"设定铺垫\"}"
        % (chapter, start, end, chapter, start, end))


# 语义质量检查只产 WARN：不影响 ok，也不改任何门禁阈值。
DEFAULT_MAJOR_BEATS = ("进入/钩子", "施压", "主动行动", "反制", "局部兑现/集尾钩子")
_NO_ACTION_MARKERS = ("无具体行动", "无具体动作")
# 叠字白名单：这些是正常叠词，不当作错字。
_REDUP_OK = {
    "慢", "常", "刚", "渐", "纷", "匆", "轻", "默", "悄", "深", "远",
    "高", "低", "小", "大", "多", "人", "个", "一", "声", "步", "阵",
    "白", "明", "偏", "往", "处", "时", "天", "年", "月", "日", "好",
}


def _semantic_warnings(episodes: List[Any]) -> List[str]:
    """盘点语义坏字段：模板节拍 / 自述无动作 / 叠字。

    只读文本、只产 warning；不做分词和词典纠错，避免误判。
    每条以 ``[semantic_*] EP-xxx`` 开头，便于回喂时按集过滤。
    """
    found: List[str] = []
    for index, item in enumerate(episodes, start=1):
        if not isinstance(item, dict):
            continue
        try:
            ep_id = "EP-%03d" % int(item.get("ep"))
        except (TypeError, ValueError):
            ep_id = "第%d个分集" % index
        beats = item.get("major_beats")
        if isinstance(beats, list) and [str(x).strip() for x in beats] == list(DEFAULT_MAJOR_BEATS):
            found.append("[semantic_placeholder] %s major_beats 仍是默认五拍模板" % ep_id)
        for key in ("first_strategy", "hook", "turn"):
            value = str(item.get(key) or "").strip()
            if not value:
                continue
            if value.startswith("无（") or value.startswith("无具体") or any(
                    marker in value for marker in _NO_ACTION_MARKERS):
                found.append("[semantic_no_action] %s %s 自述没有具体动作：%s" % (ep_id, key, value))
        for key in ("title", "hook"):
            value = str(item.get(key) or "")
            for match in re.finditer("([\\u4e00-\\u9fff])\\1", value):
                if match.group(1) not in _REDUP_OK:
                    found.append("[semantic_duplicate_char] %s %s 出现叠字「%s」"
                                 % (ep_id, key, match.group(0)))
                    break
    return found


def build_chapter_direct_plan(text: str, target_seconds: float = DEFAULT_TARGET_SECONDS) -> Dict[str, Any]:
    """直出章节分集规划（1 章 = 1 集）。

    用于直接上传整本小说后立即将所有章节转为可直接开工的分集结构。
    每个章节对应一个合法分集，直接满足 generation_preflight 的校验门槛，
    允许用户直接选中任意单章开始生成剧本。
    """
    chapters = chapter_index(text)
    if not chapters:
        raise ValueError("原著为空，无法生成章节分集")
    target_seconds = episode_budget.normalize_target_seconds(
        float(target_seconds if target_seconds is not None else DEFAULT_TARGET_SECONDS))
    source_idx = source_index(chapters)
    plan_episodes = []
    state_changes = []
    for ep, c in enumerate(chapters, start=1):
        contract = _contract_from_source(c.get("body", ""), ep, int(c.get("num", ep)))
        state_changes.append({
            "ordinal": ep,
            "change": "第%d章核心事件展开与局势演进" % int(c.get("num", ep)),
            "evidence": str(c.get("title") or ("第%d章" % ep)),
            "hook": contract.get("hook", ""),
        })
        plan_episodes.append({
            "ep": ep,
            "episode_id": "EP-%03d" % ep,
            "title": str(c.get("title") or ("第%d章" % ep)),
            "target_seconds": target_seconds,
            "source_spans": [{
                "chapter": int(c.get("num", ep)),
                "start_line": 1,
                "end_line": max(1, int(c.get("line_count", 1))),
                "chars": int(c.get("chars", 0)),
                "source_refs": ["CH-%03d" % int(c.get("num", ep))],
            }],
            **contract,
            "characters": [],
            "props": [],
            "estimated_seconds": target_seconds,
            "confidence": "chapter_direct",
            "warnings": [],
        })
    return {
        "schema_version": SCHEMA_VERSION,
        "plan_id": "plan-%s" % source_hash(text)[:12],
        "revision": 1,
        "status": "ready",
        "contract_version": "staged_v2",
        "planning_method": "chapter_direct",
        "source_hash": source_hash(text),
        "target_seconds": target_seconds,
        "episode_count": len(plan_episodes),
        "source_index": source_idx,
        "state_changes": state_changes,
        "episodes": plan_episodes,
    }


def validate_plan(plan: Dict[str, Any], text: str = "", strict: bool = False,
                  append_only: bool = False,
                  strict_count: bool = True) -> Dict[str, Any]:
    """Deterministic plan gate.

    ``strict_count=True``（默认）：当 ``plan["requested_episode_count"]`` 是正整数时，
    把 ``count_invariants`` 的 errors 并入本结果——「指定 N 集却只产出 M 集」从软提示
    升级为**硬失败**。旧计划没有该字段，行为与改动前完全一致；``strict_count=False``
    仅供既有外部导入/旧闸门显式走宽松路径。

    空集问题不论 ``strict_count`` 都只按 ``capacity_empty:`` warning 追加：旧计划的
    可读性不被改变，新任务由 ``count_invariants`` 作硬门。
    """
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(plan, dict):
        return {"ok": False, "errors": ["分集计划必须是 JSON 对象"], "warnings": []}
    # 追加计划自带来源范围标记（见 build_semantic_plan）：校验调用点不必逐个传参。
    append_only = append_only or bool(plan.get("append_only"))
    if int(plan.get("schema_version") or 0) != SCHEMA_VERSION:
        errors.append("分集计划 schema_version 必须为 %d" % SCHEMA_VERSION)
    episodes = plan.get("episodes")
    if not isinstance(episodes, list) or not episodes:
        errors.append("至少需要一个分集")
        return {"ok": False, "errors": errors, "warnings": warnings}
    if int(plan.get("episode_count") or 0) != len(episodes):
        errors.append("episode_count 必须等于 episodes 实际集数")
    source_index = {int(c.get("num")): c for c in (plan.get("source_index") or []) if isinstance(c, dict) and str(c.get("num", "")).isdigit()}
    validation_index = source_index
    if text:
        actual_hash = source_hash(text)
        if str(plan.get("source_hash") or "") != actual_hash and not append_only:
            errors.append("原著已变化，当前分集计划已过期，请重新分析")
        actual_index = {int(c["num"]): c for c in chapter_index(text)}
        missing_chapters = sorted(set(actual_index) - set(source_index))
        extra_chapters = sorted(set(source_index) - set(actual_index))
        if missing_chapters and not append_only:
            errors.append("分集计划缺少原著章节：%s" % ", ".join("第 %d 章" % n for n in missing_chapters))
        if extra_chapters:
            errors.append("分集计划引用了不存在的原著章节：%s" % ", ".join("第 %d 章" % n for n in extra_chapters))
        for chapter_num in sorted(set(actual_index) & set(source_index)):
            planned = source_index[chapter_num]
            actual = actual_index[chapter_num]
            if int(planned.get("line_count") or 0) != int(actual.get("line_count") or 0):
                errors.append("第 %d 章原文行数与分集计划不一致，请重新分析" % chapter_num)
            planned_hash = str(planned.get("source_hash") or "")
            if int(plan.get("schema_version") or 0) >= SCHEMA_VERSION and not planned_hash:
                errors.append("第 %d 章缺少来源指纹，不能验证分集来源" % chapter_num)
            elif planned_hash and planned_hash != str(actual.get("source_hash") or ""):
                errors.append("第 %d 章原文内容与分集计划不一致，请重新规划" % chapter_num)
            if append_only and not planned_hash:
                errors.append("既有第 %d 章缺少来源指纹，不能安全续接" % chapter_num)
        # Bounds and coverage always come from the canonical source, never from
        # a caller-supplied index that could omit chapters or shorten a chapter.
        validation_index = actual_index
    seen_eps = set()
    # 覆盖类问题（区间乱序 / 重叠 / 未分配）先按章收集、后逐章分级（F6/R9）：
    # 某章问题行数 > floor(该章行数 × 容差) 才进 errors，否则 warning。口径是
    # 「按章」不是「全文总量」——不允许用大章的富余抵消小章的缺口。区间乱序是
    # 重复覆盖的必然副产物，与重复覆盖同通道（不额外计问题行数）。
    coverage_issues_by_chapter: Dict[int, List[str]] = {}
    coverage_problem_lines: Dict[int, int] = {}
    # 整章缺失单独一档：恒 error，不参与容差（短章整段消失可能只占 1%）。
    hard_coverage_errors: List[str] = []
    used_coverage: Dict[int, List[Tuple[int, int, int]]] = {}
    deferred_coverage: Dict[int, List[Tuple[int, int, int]]] = {}
    previous_episode_position = None
    for index, item in enumerate(episodes, start=1):
        if not isinstance(item, dict):
            errors.append("第 %d 个分集不是对象" % index)
            continue
        try:
            ep = int(item.get("ep"))
        except (TypeError, ValueError):
            ep = 0
        if ep <= 0 or ep in seen_eps:
            errors.append("分集编号无效或重复：%s" % item.get("ep"))
        if ep != index:
            errors.append("分集编号必须按顺序连续：第 %d 个分集应为 EP-%03d" % (index, index))
        if str(item.get("episode_id") or "EP-%03d" % ep) != "EP-%03d" % index:
            errors.append("第 %d 个分集 episode_id 必须与集号一致" % index)
        seen_eps.add(ep)
        # 忠实转写模式：只转形态不改写——每集只必查 title（认集锚点），
        # 戏剧契约字段（目标/阻力/换策/兑现/出口状态…）不校验；来源覆盖、
        # 区间合法性、连续性判据**全部保留**（可追溯性是这个模式的立身之本）。
        required_episode_keys = (
            ("title",) if is_faithful(plan) else
            ("title", "entering_state", "hook", "goal", "opposition", "first_strategy",
             "turn", "local_payoff", "exit_state", "next_episode_first_action"))
        for key in required_episode_keys:
            if not str(item.get(key) or "").strip():
                errors.append("第 %d 集缺少 %s" % (ep or index, key))
        spans = item.get("source_spans")
        if not isinstance(spans, list) or not spans:
            errors.append("第 %d 集缺少 source_spans" % (ep or index))
            continue
        for span in spans:
            if not isinstance(span, dict):
                errors.append("第 %d 集存在无效来源区间" % (ep or index))
                continue
            try:
                chapter = int(span.get("chapter"))
                start = int(span.get("start_line"))
                end = int(span.get("end_line"))
            except (TypeError, ValueError):
                errors.append("第 %d 集来源区间缺少 chapter/start_line/end_line" % (ep or index))
                continue
            meta = validation_index.get(chapter)
            if meta is None:
                errors.append("第 %d 集引用不存在的第 %d 章" % (ep or index, chapter))
            elif start < 1 or end < start or end > int(meta.get("line_count") or end):
                errors.append("第 %d 集第 %d 章来源区间越界" % (ep or index, chapter))
            refs = span.get("source_refs")
            if refs is not None:
                expected_ref = "CH-%03d" % chapter
                if not isinstance(refs, list) or expected_ref not in [str(ref) for ref in refs]:
                    errors.append("第 %d 集 source_refs 未指向 CH-%03d" % (ep or index, chapter))
            position = (chapter, start)
            if previous_episode_position is not None and position < previous_episode_position:
                # 乱序是重复覆盖的必然副产物：随该章的问题行数一起分级，
                # 不单独计问题行数（否则「重复 2%」会被它单独判成硬失败）。
                coverage_issues_by_chapter.setdefault(chapter, []).append(
                    "分集来源区间顺序必须随集号递增")
            previous_episode_position = (chapter, end)
            # A2：kind 缺省 used；deferred 必须带 reason（可修的确定性问题）。
            kind = span_kind(span)
            reason = str(span.get("reason") or "").strip()
            if kind not in SPAN_KINDS:
                errors.append(
                    "第 %d 集第 %d 章第 %d-%d 行的 kind=%r 不在枚举内\n"
                    "    改法：kind 只能是 \"used\"（本集要用）或 \"deferred\"（延后/压缩）；"
                    "不确定就不写 kind 字段，缺省即 used。"
                    % (ep or index, chapter, start, end, span.get("kind")))
                kind = DEFAULT_SPAN_KIND
            elif kind == "deferred" and not reason:
                errors.append(
                    "第 %d 集第 %d 章第 %d-%d 行标了 kind=\"deferred\"，但没有写 reason\n"
                    "    改法：补一句延后理由（设定铺垫 / 回忆 / 重复解释 / 留到后续集），"
                    "例如 \"reason\": \"设定铺垫\"；若这段本集其实要用，把 kind 改成 \"used\" 并删掉 reason。"
                    % (ep or index, chapter, start, end))
            if kind == DEFAULT_SPAN_KIND:
                used_coverage.setdefault(chapter, []).append((start, end, ep or index))
            else:
                deferred_coverage.setdefault(chapter, []).append((start, end, ep or index))
    expected_eps = list(range(1, len(episodes) + 1))
    actual_eps = sorted(seen_eps)
    if actual_eps != expected_eps:
        errors.append("分集编号必须连续，从 EP-001 开始")

    if validation_index:
        coverage_chapters = set(validation_index) & set(source_index) if append_only else set(validation_index)
        for chapter in sorted(coverage_chapters):
            meta = validation_index[chapter]
            used = sorted(used_coverage.get(chapter, []))
            deferred = sorted(deferred_coverage.get(chapter, []))
            # A2：deferred 也是「已登记」——它不参与本集容量，但必须交代归属。
            registered = ([(start, end, DEFAULT_SPAN_KIND) for start, end, _ in used] +
                          [(start, end, "deferred") for start, end, _ in deferred])
            registered.sort()
            line_count = int(meta.get("line_count") or 0)
            if not registered:
                hard_coverage_errors.append("第 %d 章没有分配到任何分集" % chapter)
                continue
            # 重叠：used↔used、deferred↔deferred、used↔deferred 都必须互斥。
            cursor = 1
            for start, end, kind in registered:
                if start < cursor:
                    coverage_issues_by_chapter.setdefault(chapter, []).append(
                        "第 %d 章来源区间重叠：第 %d 行（%s 区间与上一段重叠）\n"
                        "    改法：在行边界上把重叠区间切开，让每一行只归属一段；"
                        "若这段本集不用，改成 kind=\"deferred\" 并写 reason。"
                        % (chapter, start, kind))
                    coverage_problem_lines[chapter] = \
                        coverage_problem_lines.get(chapter, 0) + (cursor - start)
                cursor = max(cursor, end + 1)
            # 未分配：used ∪ deferred 都算已登记；deferred 的存在不豁免「必须登记」。
            cursor = 1
            for start, end, _kind in registered:
                if start > cursor:
                    coverage_issues_by_chapter.setdefault(chapter, []).append(
                        _unassigned_message(chapter, cursor, start - 1))
                    coverage_problem_lines[chapter] = \
                        coverage_problem_lines.get(chapter, 0) + (start - cursor)
                cursor = max(cursor, end + 1)
            if cursor <= line_count:
                coverage_issues_by_chapter.setdefault(chapter, []).append(
                    _unassigned_message(chapter, cursor, line_count))
                coverage_problem_lines[chapter] = \
                    coverage_problem_lines.get(chapter, 0) + (line_count - cursor + 1)
    if text and episodes:
        total_source_len = sum(int(row.get("chars") or 0) for row in validation_index.values()
                               if isinstance(row, dict))
        hint = plan.get("capacity_hint")
        if not isinstance(hint, dict) or not hint:
            hint = capacity_hint(total_source_len, float(plan.get("target_seconds") or DEFAULT_TARGET_SECONDS))

        per_ep = float(hint.get("per_ep_chars") or 0)
        lower = int(round(per_ep * CAPACITY_UNDER_RATIO))
        upper = int(round(float(hint.get("per_ep_chars_hi") or 0)))
        threshold = per_ep * CAPACITY_UNDER_RATIO
        requested_count = _positive_int(plan.get("requested_episode_count"))
        is_offline = str(plan.get("planning_method") or "").startswith("offline_")
        ep_count = len(episodes)
        capacity_rows = []
        # 逐集 used 字数：集间失衡只看相对量，所以**不论 per_ep 是否可用都要算**
        # （容量只用来解释「这集偏薄」，不用来反过来判集数多少）。
        for index, item in enumerate(episodes, start=1):
            if not isinstance(item, dict):
                continue
            chars = _episode_capacity_chars(validation_index, item.get("source_spans"))
            ep_no = item.get("ep")
            ep_no = ep_no if isinstance(ep_no, int) and not isinstance(ep_no, bool) else index
            row_target = target_seconds_for(plan, ep_no)
            status = ("under" if lower and chars < lower
                      else ("over" if upper and chars > upper else "ok"))
            # 折算时长与 capacity_under_text / _duration_advisory 同一口径：
            # chars ÷（每集标称字数 ÷ 本集目标时长），不另造换算系数。
            derived_seconds = (chars / (per_ep / row_target)
                               if per_ep > 0 and row_target > 0 else 0.0)
            chars_floor, chars_ceiling = _chars_floor_ceiling(per_ep, row_target)
            capacity_rows.append({
                "ep": ep_no, "chars": chars, "chars_lower": lower,
                "chars_upper": upper, "status": status,
                "estimated_seconds": item.get("estimated_seconds"),
                "target_seconds": item.get("target_seconds") or plan.get("target_seconds"),
                "derived_seconds": derived_seconds,
                "chars_floor": chars_floor, "chars_ceiling": chars_ceiling,
            })
            # R2 硬门：折算时长低于单集下限从 warning 升级为 error。内部判定仍是
            # 秒口径、阈值不变，对外文案改「原料约 N 字」（契约 C-CHARS-BASIS@1），
            # 下限字数按该集 target 派生。既有的 capacity_under「覆盖量偏少」提示
            # （阈值 = 每集标称字数 × 0.20）保留，两个阈值不同、互不替代。
            if (per_ep > 0 and row_target > 0
                    and derived_seconds < episode_budget.EP_SECONDS_MIN):
                # 用户自定义集数、离线候选草稿、或原文总篇幅不足以支撑每集达到标称单集下限时，转为 warning 指引而非判死
                if requested_count is not None or is_offline or total_source_len < ep_count * chars_floor:
                    warnings.append(
                        "第 %d 集原料约 %d 字，低于单集标称下限 %d 字："
                        "内容偏轻，将在剧本阶段通过展开视听与动作细节补足表演"
                        % (ep_no, chars, chars_floor))
                else:
                    errors.append(
                        "第 %d 集原料约 %d 字，低于单集下限 %d 字：与相邻集合并，"
                        "或在其区间内补一个 accept 断点"
                        % (ep_no, chars, chars_floor))
            if per_ep > 0 and chars < threshold:
                warnings.append(capacity_under_text(ep_no, chars, row_target, per_ep))
        # 集间失衡只发 warning（>3 倍文案加重）：断点依据是不可逆状态变化，字数比例
        # 不判死（2026-11-10 晚重构，见 EPISODE_IMBALANCE_MAX 注释）。唯一例外是
        # 「某集 0 字原文」——那是存在性错误（没米下锅），不是比例判断，仍进 errors。
        # 单集谈不上「集间」；追加模式旧集已定，不重判。
        is_chapter_direct = (
            str(plan.get("planning_method") or "").strip() == "chapter_direct"
            or str(plan.get("mode") or "").strip() == "chapter"
            or ep_count > 50
        )
        imbalance = episode_imbalance(capacity_rows)
        if imbalance and not append_only:
            if imbalance["small_chars"] <= 0:
                errors.append("第 %d 集没有 used 原文，无法成立为一集；"
                              "请把该集并入相邻集或重切" % imbalance["small_ep"])
            elif not is_chapter_direct and imbalance["ratio"] > CAPACITY_BALANCE_RATIO:
                # R2：失衡且最小集折算时长 < 60 秒 → error（最小集本身撑不起一集，
                # 失衡只是佐证）；最小集 ≥ 60 秒的纯比例失衡保持 warning，
                # 不回归 2026-11-10「字数比例不判死」决策。
                small_row = next((row for row in capacity_rows
                                  if row["ep"] == imbalance["small_ep"]), None)
                small_derived = float((small_row or {}).get("derived_seconds") or 0.0)
                if per_ep > 0 and small_derived < episode_budget.EP_SECONDS_MIN:
                    small_floor = int((small_row or {}).get("chars_floor") or 0)
                    if requested_count is not None or is_offline or total_source_len < ep_count * small_floor:
                        warnings.append(imbalance_warning_text(imbalance))
                    else:
                        errors.append(
                            "第 %d 集原料约 %d 字，低于单集下限 %d 字，且集间失衡 %.1f 倍："
                            "与相邻集合并，或在其区间内补一个 accept 断点"
                            % (imbalance["small_ep"], int((small_row or {}).get("chars") or 0),
                               small_floor,
                               imbalance["ratio"]))
                else:
                    warnings.append(imbalance_warning_text(imbalance))
        # 自报时长 vs 原文折算时长（chars ÷（每集标称字数 ÷ 目标时长））交叉核对；
        # 既有「偏离目标」判定保持原样，这里只补一条独立 WARN。
        ep_chars = {row["ep"]: row["chars"] for row in capacity_rows}
        if per_ep > 0 and not is_chapter_direct:
            for index, item in enumerate(episodes, start=1):
                if not isinstance(item, dict):
                    continue
                ep_no = item.get("ep")
                ep_no = ep_no if isinstance(ep_no, int) and not isinstance(ep_no, bool) else index
                advisory = _duration_advisory(
                    ep_no, int(ep_chars.get(ep_no) or 0),
                    float(item.get("estimated_seconds") or 0),
                    target_seconds_for(plan, ep_no),
                    per_ep)
                if advisory:
                    warnings.append(advisory["warning"])
    # 集数不变量：集数不符/断档/空集恒为硬信号；覆盖类（漏行/重叠）按字数占比
    # 分级（F6）：≤ COVERAGE_TOLERANCE_RATIO 只发 warning。覆盖统计必须用 text
    # 作为 canonical 来源，否则等于相信 plan 自报的行数。
    requested_count = _positive_int(plan.get("requested_episode_count"))
    # ── 集数依据（与集数硬门同级，恒为 errors）─────────────────────────────
    # 判定顺序：有 boundaries（含空数组）→ 断点审查契约；否则回退 state_changes
    # 旧规则——存量计划不得突然不可读。
    # 两段式：集数与 source_spans 由 `build_plan_from_boundaries` 机械决定，所以这里
    # 只判「审查表是否认真 + 契约是否齐全」，不再要求 accept 数 == 集数。
    if uses_boundary_contract(plan):
        boundaries = plan_boundaries(plan)
        report = boundary_report(boundaries, len(episodes), text=text,
                                 plan=plan, requested=requested_count,
                                 append_only=append_only,
                                 contract_version=str(
                                     plan.get("planning_contract") or "boundaries_v2"),
                                 mode=plan_mode(plan))
        for message in report["errors"]:
            if message not in errors:
                errors.append(message)
        for message in report["warnings"]:
            if message not in warnings:
                warnings.append(message)
        # 稀疏度门照职责应在 errors：只有 error 会进入既有修复轮重判。
        total_lines, _offsets, _chapter_lines = _boundary_geometry(text, plan)
        for message in sparse_accept_issues(boundaries, total_lines):
            if message not in errors:
                errors.append(message)
        # 段 2 的切分结论（缺契约字段 / 空集 / 越界）随计划落盘，这里并入 errors：
        # 文案已点名到「第几条 accept 缺哪个字段 / 第几集 span 为空」。
        split_errors = [str(message) for message in (plan.get("boundary_split_errors") or [])]
        for message in split_errors:
            if message not in errors:
                errors.append(message)
        # 空集兜底：只有**没走过** build_plan_from_boundaries 的外来计划才需要这一条
        # （它没有 boundary_split_errors），避免同一个空集报两次不同措辞。
        if not split_errors:
            for index, item in enumerate(episodes, start=1):
                if not isinstance(item, dict):
                    continue
                spans = [span for span in (item.get("source_spans") or [])
                         if isinstance(span, dict)]
                if spans:
                    continue
                message = ("第 %d 集 span 为空：相邻 accept 断点落在同一位置或倒置，"
                           "切分后该集没有原文" % index)
                if message not in errors:
                    errors.append(message)
    else:
        state_changes = plan_state_changes(plan)
        # 合并理由可能写在三个地方：计划层 warnings、各集 warnings（模型在分集输出里
        # 逐集留痕）、或本轮校验产生的 warnings。三处都要看，否则模型照提示词把理由
        # 写进该集 warnings 时，豁免永远不生效（会误判成「少拆」）。
        declared_warnings = list(warnings)
        for message in plan.get("warnings") or []:
            declared_warnings.append(message)
        for item in episodes:
            if isinstance(item, dict):
                declared_warnings.extend(item.get("warnings") or [])
        for message in state_change_errors(state_changes, len(episodes), declared_warnings,
                                           requested=requested_count,
                                           append_only=append_only):
            if message not in errors:
                errors.append(message)
        if (requested_count is not None and state_changes
                and len(state_changes) != len(episodes)
                and not _merge_reasoned(declared_warnings)):
            # 用户指定集数优先，不强求相等；但条数与集数的取舍必须留痕（只提示不拦截）。
            warnings.append(
                "state_changes 共 %d 处，当前拆成 %d 集；用户指定集数优先，"
                "请在 warnings 说明两者的取舍理由" % (len(state_changes), len(episodes)))
    if append_only:
        # 追加模式允许「新章尚未规划」：只统计已出现在 plan 里的章节，否则新章
        # 会被误报成大段漏行——那是有意豁免（unplanned_chapters），不是覆盖率问题。
        planned_chapters = set()
        for item in episodes:
            if not isinstance(item, dict):
                continue
            for span in item.get("source_spans") or []:
                if not isinstance(span, dict):
                    continue
                try:
                    planned_chapters.add(int(span.get("chapter")))
                except (TypeError, ValueError):
                    pass
        scoped_rows = [row for row in (plan.get("source_index") or [])
                       if isinstance(row, dict)
                       and str(row.get("num", "")).isdigit()
                       and int(row["num"]) in planned_chapters]
        count_report = count_invariants(dict(plan, source_index=scoped_rows), "",
                                        requested=requested_count)
    else:
        count_report = count_invariants(plan, text, requested=requested_count)
    # count_invariants 的 warnings 只装「容差内的覆盖问题」；这里同样逐章判定，
    # 保证两处口径一致（都是「该章问题行数 > floor(章行数 × 容差)」）。
    for message in count_report["warnings"]:
        if message not in warnings:
            warnings.append(message)
    # 整章缺失不受容差影响：短章整段消失也可能只占 1%，但剧情已经丢了。
    if hard_coverage_errors:
        errors.extend(hard_coverage_errors)
    for chapter, messages in coverage_issues_by_chapter.items():
        limit = int((validation_index.get(chapter) or {}).get("line_count") or 0)
        tolerated = _coverage_tolerance(limit)
        bucket = (errors if coverage_problem_lines.get(chapter, 0) > tolerated
                  else warnings)
        bucket.extend(messages)
    for ep_no in count_report["counts"]["empty_episodes"]:
        warnings.append("capacity_empty: 第 %d 集没有 used 原文" % int(ep_no))
    if strict_count and requested_count is not None:
        for message in count_report["errors"]:
            if message not in errors:
                errors.append(message)
    if strict and str(plan.get("status") or "") not in ("ready", "approved", "locked"):
        errors.append("分集计划尚未完成自动校验")
    for item in episodes:
        if not isinstance(item, dict):
            continue
        target = target_seconds_for(plan, item.get("ep"))
        try:
            estimate = float(item.get("estimated_seconds") or 0)
        except (TypeError, ValueError):
            estimate = 0.0
        if estimate and abs(estimate - target) > target * 0.45:
            warnings.append("第 %s 集预计时长 %.1fs 偏离目标 %.1fs" % (item.get("ep"), estimate, target))
    warnings.extend(_semantic_warnings(episodes))
    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "unplanned_chapters": sorted(set(validation_index) - set(source_index)) if append_only else []}


def extract_episode_text(text: str, item: Dict[str, Any]) -> Tuple[str, List[int]]:
    """抽出本集要演的原文片段。

    ``kind="deferred"`` 的区间**不进入本集剧本**——它们只是登记在 plan 里
    用于追溯与后续集复用，不能混进本集上下文。
    """
    chapters = {int(c["num"]): c for c in chapter_index(text)}
    pieces: List[str] = []
    chapter_nums: List[int] = []
    for span in item.get("source_spans") or []:
        if is_deferred(span):
            continue
        try:
            chapter_num = int(span.get("chapter"))
        except (TypeError, ValueError):
            continue
        chapter = chapters.get(chapter_num)
        if not chapter:
            continue
        piece = _span_text(chapter, span)
        if piece:
            pieces.append(piece)
            if chapter_num not in chapter_nums:
                chapter_nums.append(chapter_num)
    return "\n\n".join(pieces).strip(), chapter_nums


def episode_for(plan: Dict[str, Any], ep: int) -> Dict[str, Any]:
    for item in plan.get("episodes") or []:
        try:
            if int(item.get("ep")) == int(ep):
                return item
        except (TypeError, ValueError):
            continue
    return {}

def narrative_seed(plan: Dict[str, Any]) -> Dict[str, Any]:
    """Extract the ledger's optional inputs without inventing story facts.

    ``narrative_events`` / ``narrative_hooks`` are optional additions to a
    plan episode.  Older plans do not have them; in that case we only expose
    structural anchors the writer already produced (``major_beats``,
    ``hook``, ``exit_state``) and leave every causal field empty so the
    ledger can mark it ``待填`` instead of guessing.
    """
    episodes: List[Dict[str, Any]] = []
    for item in plan.get("episodes") or []:
        if not isinstance(item, dict):
            continue
        try:
            ep = int(item.get("ep"))
        except (TypeError, ValueError):
            continue
        events: List[Dict[str, Any]] = []
        for row in item.get("narrative_events") or []:
            if not isinstance(row, dict):
                continue
            title = str(row.get("title") or row.get("event") or "").strip()
            if not title:
                continue
            events.append({
                "title": title,
                "trigger": str(row.get("trigger") or "").strip(),
                "result": str(row.get("result") or "").strip(),
                "owner_episode": row.get("owner_episode"),
            })
        hooks: List[Dict[str, Any]] = []
        for row in item.get("narrative_hooks") or []:
            if not isinstance(row, dict):
                continue
            promise = str(row.get("promise") or row.get("text") or "").strip()
            if not promise:
                continue
            hooks.append({
                "promise": promise,
                "payoff_episode": row.get("payoff_episode"),
                "hook_type": str(row.get("hook_type") or "").strip(),
            })
        beats = []
        for beat in item.get("major_beats") or []:
            if isinstance(beat, dict):
                beat = beat.get("text") or beat.get("summary") or beat.get("name")
            beat = str(beat or "").strip()
            if beat:
                beats.append(beat)
        episodes.append({
            "ep": ep,
            "title": str(item.get("title") or "").strip(),
            "events": events,
            "hooks": hooks,
            "hook_text": str(item.get("hook") or "").strip(),
            "exit_state": str(item.get("exit_state") or "").strip(),
            "entering_state": str(item.get("entering_state") or "").strip(),
            "local_payoff": str(item.get("local_payoff") or "").strip(),
            "major_beats": beats,
        })
    return {"episodes": episodes}

