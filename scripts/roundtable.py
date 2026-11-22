#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""六阶段编剧链「阶段⑥ 五席圆桌审核 + 用户决策门」本地契约层（roundtable）。

对应老李 skill 的哪一段
------------------------
对齐 ``.laoli-ref/sd-script-engine_references_six-stage-pipeline.md`` 的
六阶段链「①来源登记 → ②IP 与角色开发 → ③全剧开发圣经 → ④分集规划 →
⑤正式剧本 → ⑥五席圆桌审核」，本模块**只对应阶段⑥**：五席（编剧 / 制片 /
观众 / 平台 / 节奏）各出诊断意见，再由用户做 approve / revise / waive 决策。

老李 skill 反复强调「机检 PASS ≠ 任务完成」：机器能过，不等于这一集真能播。
锁稿门里 12 项可机检判据全绿，只说明「没有明显硬伤」，至于钩子够不够勾人、
人物是否立住、这一集值不值得留，属于语义与审美判断，**机器不代判、不代签**。
所以本模块刻意只做「本地可机检」的那一部分：把侧车数据里的缺口、占位符、
重复开场、密度不足等**可复算的事实**摊成五视角 findings，把「过不过」的
最终决定留给用户决策门（``decide``）——approve / waive 才置 LOCKED，
revise 一律置 STALE。任何语义落点缺失都按老李口径产出补写任务，不判死整集。

本模块做什么 / 不做什么
------------------------
- 做：纯规则计算 ``review_episode``（不写盘、不调模型、不发网络请求），
  五视角分桶、FAIL/WARN/INFO summary、决策门持久化、中文 digest。
- 不做：语义代判、替用户签字、按字数/观感做主观枪毙。机检结论只是
  「供人核销的证据」，不是「任务完成」的凭据。
- **所有建议文本必须过反捧杀**：``message`` / ``suggestion`` 一律过
  ``script_pipeline.anti_praise``，命中禁用泛话即替换为一句具体指令并计入
  ``summary.anti_praise_blocked``，绝不让「整体不错 / 建议再丰富一点」这类
  空话混进审稿意见（老李 §十）。

依赖约束
--------
纯 Python 3 标准库 + ``script_pipeline`` 唯一真源（状态常量、五视角元组、
``anti_praise`` / ``PRAISE_BANNED`` / ``plot_point_count`` / ``PLOT_POINTS_MIN``）。
刻意**不** import ``studio_server`` / ``drama_core`` / ``script_completeness``：
前者顶层拉起整条渲染链，会形成 import 环；原子写这里自带一份
``tempfile.mkstemp`` + ``os.replace``，不复用别人的私有函数。
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import fsio
import script_pipeline

# ── 文件 / schema / 决策 ───────────────────────────────────────────────────
REVIEW_FILE_TEMPLATE = os.path.join(".studio", "roundtable", "ep-%03d.json")
REVIEW_SCHEMA_VERSION = 2
DECISIONS: Tuple[str, ...] = ("approve", "revise", "waive")

# 五席视角：唯一真源在 script_pipeline，本模块按元组顺序解包，绝不另写一份词表。
(_WRITER, _PRODUCER, _AUDIENCE, _PLATFORM, _RHYTHM) = \
    script_pipeline.REVIEW_PERSPECTIVES

# 集末钩子关键词（观众视角「有没有给下一集点击理由」的机检代理）。
HOOK_KEYWORDS: Tuple[str, ...] = ("钩子", "会不会", "能否", "怎么", "为什么", "谁", "吗")
# 平台视角敏感占位词：命中即视为未完稿。
PLACEHOLDER_WORDS: Tuple[str, ...] = ("TODO", "待补充", "同上", "其余同理", "省略若干")
# 重复开场滑窗：20 字窗口公共子串数 ≥ 3 判复读。
REPEAT_WINDOW = 20
REPEAT_COMMON_MIN = 3
REPEAT_HEAD_CHARS = 120

# 反捧杀兜底：命中禁用泛话时，把意见改写成「可执行」的具体指令。
# 该文本本身必须过 anti_praise（self-test 里会断言）。
_ANTI_PRAISE_FIX = ("定位到具体场次/台词，写出缺什么、补什么动作；"
                    "按 evidence 里的字段逐项补齐，不得用泛话代替可执行修改")

_KNOWN_STATUS: Tuple[str, ...] = (
    script_pipeline.AWAITING_USER_DECISION,
    script_pipeline.LOCKED,
    script_pipeline.STALE,
)


# ── 基础工具（自带，不依赖其它模块） ───────────────────────────────────────
def _now() -> str:
    """秒级 ISO 时间；只用于落盘时间戳，不参与判据。"""
    return datetime.now().replace(microsecond=0).isoformat()


def _read_text(path: str) -> str:
    """读文本，缺失/失败返回空串（实现在 `fsio.read_text`）。"""
    return fsio.read_text(path)


def _write_atomic(path: str, text: str) -> None:
    """原子写：实现在 `fsio.write_atomic`（全项目唯一口径）。"""
    fsio.write_atomic(path, text)


def _as_version(data: Dict[str, Any]) -> int:
    """宽容读 schema_version；坏值按 1 处理。"""
    try:
        return int(data.get("schema_version") or 1)
    except (TypeError, ValueError):
        return 1


def _clean_text(text: Any, fallback: str, blocked: List[int]) -> str:
    """过反捧杀：命中禁用泛话 → 换成具体指令，并给 blocked[0] 计数。

    ``message`` 与 ``suggestion`` 都走这里；命中数按「被改写的意见文本条数」计。
    """
    body = "" if text is None else str(text)
    if script_pipeline.anti_praise(body):
        blocked[0] += 1
        return fallback
    return body


def _windows(text: Any, size: int = REPEAT_WINDOW) -> set:
    """简单定长滑窗集合；不足一个窗口返回空集。"""
    body = str(text or "")
    if len(body) < size:
        return set()
    return {body[i:i + size] for i in range(0, len(body) - size + 1)}


def _common_window_count(head: Any, tail: Any) -> int:
    """两段文本的 20 字滑窗公共子串（去重）数量。"""
    return len(_windows(head) & _windows(tail))


# ── 路径 / 空白 / 读写 ────────────────────────────────────────────────────
def review_path(project_dir: str, ep: int) -> str:
    """本集圆桌审核文件路径（``REVIEW_FILE_TEMPLATE`` 用 %d 格式化）。"""
    return os.path.join(project_dir, REVIEW_FILE_TEMPLATE % int(ep))


def blank_review(ep: int) -> Dict[str, Any]:
    """全新审核对象：初值 AWAITING_USER_DECISION，等待用户决策。"""
    stamp = _now()
    return {
        "schema_version": REVIEW_SCHEMA_VERSION,
        "ep": int(ep),
        "status": script_pipeline.AWAITING_USER_DECISION,
        "perspectives": {name: [] for name in script_pipeline.REVIEW_PERSPECTIVES},
        "findings": [],
        "summary": {},
        "decisions": [],
        "created_at": stamp,
        "updated_at": stamp,
    }


def load_review(project_dir: str, ep: int) -> Dict[str, Any]:
    """读审核对象；缺失 / 损坏 / 未知高版本一律回退 blank，不抛错、不写盘。"""
    base = blank_review(ep)
    try:
        with open(review_path(project_dir, ep), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError, TypeError):
        return base
    if not isinstance(data, dict):
        return base
    if _as_version(data) > REVIEW_SCHEMA_VERSION:
        return base  # 未知高版本不静默按低版本解析
    merged = dict(base)
    merged["schema_version"] = _as_version(data)
    merged["ep"] = int(ep)
    status = data.get("status")
    if status in _KNOWN_STATUS:
        merged["status"] = status
    pv = data.get("perspectives")
    if isinstance(pv, dict):
        buckets = {name: [] for name in script_pipeline.REVIEW_PERSPECTIVES}
        for name in script_pipeline.REVIEW_PERSPECTIVES:
            rows = pv.get(name)
            if isinstance(rows, list):
                buckets[name] = [str(row) for row in rows]
        merged["perspectives"] = buckets
    for key in ("findings", "decisions"):
        rows = data.get(key)
        if isinstance(rows, list):
            merged[key] = rows
    summary = data.get("summary")
    if isinstance(summary, dict):
        merged["summary"] = summary
    for key in ("created_at", "updated_at"):
        value = data.get(key)
        if isinstance(value, str):
            merged[key] = value
    return merged


def save_review(project_dir: str, ep: int, review: Dict[str, Any]) -> str:
    """原子落盘，补齐 schema_version / ep / 时间戳，返回文件路径。"""
    path = review_path(project_dir, ep)
    payload = dict(review)
    stamp = _now()
    payload["schema_version"] = REVIEW_SCHEMA_VERSION
    payload["ep"] = int(ep)
    if not payload.get("created_at"):
        payload["created_at"] = stamp
    payload["updated_at"] = stamp
    _write_atomic(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return path


# ── 纯规则诊断：五席圆桌 ──────────────────────────────────────────────────
def _compute_findings(analysis: Dict[str, Any], plan: Dict[str, Any],
                      draft: str, previous_tail: str,
                      blocked: List[int],
                      faithful: bool = False) -> Tuple[List[Dict[str, Any]],
                                                       Dict[str, List[str]]]:
    """按固定顺序生成 findings 并按五视角分桶；不修改任何入参。"""
    findings: List[Dict[str, Any]] = []
    seq = [0]
    diag = analysis.get("diagnostics")
    diag = diag if isinstance(diag, dict) else {}

    def add(level: str, perspective: str, code: str,
            message: Any, evidence: Any, suggestion: Any) -> None:
        seq[0] += 1
        findings.append({
            "id": "F%03d" % seq[0],
            "perspective": perspective,
            "level": level,
            "code": code,
            "message": _clean_text(message, _ANTI_PRAISE_FIX, blocked),
            "evidence": "" if evidence is None else str(evidence),
            "suggestion": _clean_text(suggestion, _ANTI_PRAISE_FIX, blocked),
        })

    # ① 编剧视角：契约缺口 / 机检错误 → FAIL；分集卡衔接字段为空 → WARN。
    # 忠实转写模式没有戏剧契约（计划里这些字段本来就是空的）：契约缺口降 WARN、
    # 衔接字段不检查——否则忠实转写的稿子永远锁不上（can_lock 要求 fail==0）。
    gaps = analysis.get("contract_gaps")
    if isinstance(gaps, list):
        for index, gap in enumerate(gaps):
            if not isinstance(gap, dict):
                continue
            field = str(gap.get("field") or "unknown").strip() or "unknown"
            value = str(gap.get("value") or "")
            instruction = gap.get("instruction") or _ANTI_PRAISE_FIX
            add("WARN" if faithful else "FAIL", _WRITER, "contract.gap.%s" % field,
                "分集契约字段「%s」未在正文兑现（值：%s）" % (field, value),
                "contract_gaps[%d]: field=%s value=%s" % (index, field, value),
                instruction)
    errors = diag.get("errors")
    if isinstance(errors, list):
        for index, err in enumerate(errors):
            add("FAIL", _WRITER, "writer.diagnostic_error",
                "机检诊断错误：%s" % str(err),
                "diagnostics.errors[%d]: %s" % (index, err),
                "定位 diagnostics.errors 指向的场次/台词，把该错误项改到机检通过；逐条核销")
    if not faithful:
        for key, code, label in (
            ("exit_state", "writer.missing_exit_state", "集末状态"),
            ("next_episode_first_action", "writer.missing_next_action", "下集首个动作"),
        ):
            val = plan.get(key)
            empty = not val if isinstance(val, (list, dict)) \
                else not str(val or "").strip()
            if empty:
                add("WARN", _WRITER, code,
                    "分集卡缺 %s（%s），续集衔接与集末锚点没有落点" % (key, label),
                    "plan_item.%s = 空" % key,
                    "在分集卡补一句可拍见的%s：谁、在哪、手里有什么、下一拍要做什么" % label)

    # ② 制片视角：场次 < 2 / 正文为空 → FAIL；缺 source_spans → WARN。
    #    刻意不对字数做主观判死（老李：语义落点不判死整集）。
    scenes = analysis.get("scenes")
    scene_count = len(scenes) if isinstance(scenes, list) else 0
    if scene_count < 2:
        add("FAIL", _PRODUCER, "production.too_few_scenes",
            "场次只有 %d 场（下限 2）：缺少场次切分，机位与转场无从落地" % scene_count,
            "scenes 数量 = %d" % scene_count,
            "按动作桥/空镜/声音桥把本集拆成至少 2 场，标明每场 value_start→value_end")
    if not str(draft or "").strip():
        add("FAIL", _PRODUCER, "production.empty_draft",
            "剧本正文为空，无法进入圆桌审核",
            "draft_text 为空",
            "把 ep-NNN.md 的正文写入后再跑圆桌；正文须含【场景】【动作】【对白】与集末钩子")
    contract = analysis.get("episode_contract")
    if not isinstance(contract, dict) or not contract.get("source_spans"):
        add("WARN", _PRODUCER, "production.missing_source_spans",
            "episode_contract 缺 source_spans，原文覆盖无法对账",
            "episode_contract.source_spans = 缺失/空",
            "在 episode_contract 补 source_spans（chapter/start_line/end_line），逐段对账原文覆盖")

    # ③ 观众视角：无集末钩子关键词 → WARN；与上集尾部重复开场 → FAIL。
    if not any(word in draft for word in HOOK_KEYWORDS):
        add("WARN", _AUDIENCE, "audience.weak_hook",
            "正文未见集末钩子关键词，观众缺少下一集点击理由",
            "draft_text 未命中任一钩子词：%s" % "/".join(HOOK_KEYWORDS),
            "在集末补一句带悬念的钩子（用「会不会/能否/怎么/为什么/谁/吗」收尾），把主钩子问题摆到台面")
    head = draft[:REPEAT_HEAD_CHARS]
    common = _common_window_count(head, previous_tail)
    if common >= REPEAT_COMMON_MIN:
        add("FAIL", _AUDIENCE, "audience.repeat_opening",
            "本集开头 %d 字与上一集结尾重复度过高（公共 %d 字滑窗 %d 处）：冷开场被复读"
            % (REPEAT_HEAD_CHARS, REPEAT_WINDOW, common),
            "draft[:%d] 与 previous_tail 公共 %d 字窗口 = %d 处"
            % (REPEAT_HEAD_CHARS, REPEAT_WINDOW, common),
            "改写本集前 %d 字：换机位/换人物动作/换一句新对白，别把上一集结尾原样搬来"
            % REPEAT_HEAD_CHARS)

    # ④ 平台视角：占位词 → FAIL；机检 warnings → INFO（只提示，不判死）。
    lowered = draft.lower()
    hits = [word for word in PLACEHOLDER_WORDS if word.lower() in lowered]
    if hits:
        add("FAIL", _PLATFORM, "platform.placeholder",
            "正文命中敏感占位词：%s，平台视为未完稿" % "/".join(hits),
            "draft_text 命中：%s" % "/".join(hits),
            "逐处替换占位词为具体台词/动作：定位到该场次，写出谁说什么、做什么，不得留待补充")
    warnings = diag.get("warnings")
    if isinstance(warnings, list):
        for index, warn in enumerate(warnings):
            add("INFO", _PLATFORM, "platform.diagnostic_warning",
                "机检诊断提示：%s" % str(warn),
                "diagnostics.warnings[%d]: %s" % (index, warn),
                "核对 diagnostics.warnings 指向的场次，确认是否需要在圆桌标注例外或拆集")

    # ⑤ 节奏视角：情节点 >0 且 < 下限 → FAIL；过渡设计为空/缺字段 → WARN。
    point_count = script_pipeline.plot_point_count(plan or {})
    if 0 < point_count < script_pipeline.PLOT_POINTS_MIN:
        add("FAIL", _RHYTHM, "rhythm.plot_point_density",
            "本集只有 %d 个情节点（下限 %d）：剧情跳太快"
            % (point_count, script_pipeline.PLOT_POINTS_MIN),
            "plot_point_count = %d, PLOT_POINTS_MIN = %d"
            % (point_count, script_pipeline.PLOT_POINTS_MIN),
            "补前因/反制/换策/过渡戏，把情节点补到至少 %d 个，逐条标到场次"
            % script_pipeline.PLOT_POINTS_MIN)
    if "transition_as_beat" not in plan:
        empty_transition = True
    else:
        tv = plan.get("transition_as_beat")
        empty_transition = not tv if isinstance(tv, (list, dict)) \
            else not str(tv or "").strip()
    if empty_transition:
        add("WARN", _RHYTHM, "rhythm.missing_transition",
            "分集卡缺 transition_as_beat（相邻场过渡设计），场与场之间没有桥",
            "plan_item.transition_as_beat = 空/缺字段",
            "在分集卡补每处相邻场的过渡（动作桥/空镜/声音桥），写明从哪个画面接到哪个画面")

    perspectives: Dict[str, List[str]] = {
        name: [] for name in script_pipeline.REVIEW_PERSPECTIVES}
    for row in findings:
        perspectives[row["perspective"]].append(row["id"])
    return findings, perspectives


def review_episode(project_dir: str, ep: int, *, draft_text: str = "",
                   analysis: Optional[Dict] = None,
                   plan_item: Optional[Dict] = None,
                   previous_tail: str = "",
                   faithful: bool = False) -> Dict[str, Any]:
    """纯规则计算本集五席圆桌诊断，**不写盘、不调模型、不发网络请求**。

    ``project_dir`` 仅为与 load/save/decide 保持调用签名一致而保留，本函数
    不读取任何文件——诊断只消费显式传入的侧车数据。返回完整审核对象
    （含 findings / perspectives / summary），可重复调用且不修改任何入参；
    时间戳留空由 ``save_review`` 补齐，保证结果可复算。
    """
    data = analysis if isinstance(analysis, dict) else {}
    plan = plan_item if isinstance(plan_item, dict) else {}
    draft = str(draft_text or "")
    tail = str(previous_tail or "")
    blocked = [0]
    # faithful 必须透传：契约缺口降 WARN、衔接字段豁免都发生在 _compute_findings 内；
    # 不传就会按 adapted 口径判 FAIL，忠实转写的稿子永远锁不上（can_lock 要求 fail==0）。
    findings, perspectives = _compute_findings(data, plan, draft, tail, blocked,
                                               faithful=faithful)
    summary = {
        "total": len(findings),
        "fail": sum(1 for row in findings if row["level"] == "FAIL"),
        "warn": sum(1 for row in findings if row["level"] == "WARN"),
        "info": sum(1 for row in findings if row["level"] == "INFO"),
        "can_lock": False,
        "anti_praise_blocked": blocked[0],
    }
    summary["can_lock"] = summary["fail"] == 0
    review = blank_review(ep)
    review["created_at"] = ""
    review["updated_at"] = ""
    review["status"] = script_pipeline.AWAITING_USER_DECISION
    review["findings"] = findings
    review["perspectives"] = perspectives
    review["summary"] = summary
    return review


# ── 用户决策门 ────────────────────────────────────────────────────────────
def decide(project_dir: str, ep: int, decision: str,
           note: str = "") -> Tuple[bool, str, Dict[str, Any]]:
    """用户决策门：approve / revise / waive。机检 PASS 不等于任务完成，
    只有人做了决策才写状态；拒绝时一律不写盘。
    """
    review = load_review(project_dir, ep)
    if decision not in DECISIONS:
        return False, "未知决策「%s」，只接受 %s" % (
            decision, "/".join(DECISIONS)), review

    note_text = str(note or "").strip()
    if decision == "waive":
        if not note_text or script_pipeline.anti_praise(note_text):
            return False, ("豁免必须写明具体理由：waive 需一段非空、不含禁用泛话的"
                           "具体说明（写清豁免哪一项、依据哪段原文/场次）"), review

    summary = review.get("summary")
    summary = summary if isinstance(summary, dict) else {}
    fail_count = int(summary.get("fail") or 0)
    if decision == "approve" and fail_count > 0:
        return False, "仍有 %d 条 FAIL 未处理，不得 approve（先 revise 或逐条 waive）" \
            % fail_count, review

    review.setdefault("decisions", []).append({
        "decision": decision,
        "note": note_text,
        "at": _now(),
        "fail_count": fail_count,
    })
    review["status"] = script_pipeline.LOCKED \
        if decision in ("approve", "waive") else script_pipeline.STALE
    save_review(project_dir, ep, review)
    return True, "", review


# ── 中文摘要 ──────────────────────────────────────────────────────────────
def digest(review: Dict[str, Any]) -> str:
    """中文摘要：逐视角列 FAIL/WARN 条数与前 3 条 message。"""
    data = review if isinstance(review, dict) else {}
    findings = data.get("findings")
    findings = findings if isinstance(findings, list) else []
    summary = data.get("summary")
    summary = summary if isinstance(summary, dict) else {}
    ep = data.get("ep", "?")
    lines = ["第 %s 集五席圆桌：共 %s 条（FAIL %s / WARN %s / INFO %s），can_lock=%s"
             % (ep, len(findings), summary.get("fail", 0), summary.get("warn", 0),
                summary.get("info", 0), summary.get("can_lock", False))]
    for name in script_pipeline.REVIEW_PERSPECTIVES:
        bucket = [row for row in findings
                  if isinstance(row, dict) and row.get("perspective") == name]
        fail = sum(1 for row in bucket if row.get("level") == "FAIL")
        warn = sum(1 for row in bucket if row.get("level") == "WARN")
        lines.append("【%s】FAIL %d / WARN %d" % (name, fail, warn))
        for row in bucket[:3]:
            lines.append("  - %s" % str(row.get("message") or ""))
    return "\n".join(lines)


# ── CLI 自检 ──────────────────────────────────────────────────────────────
def _self_test() -> int:
    failures: List[str] = []
    passed = [0]

    def check(label: str, condition: bool) -> None:
        passed[0] += 1
        if not condition:
            failures.append(label)

    needed = ("schema_version", "ep", "status", "perspectives", "findings",
              "summary", "decisions", "created_at", "updated_at")
    with tempfile.TemporaryDirectory(prefix="roundtable-selftest-") as tmp:
        ep = 1

        # blank / 缺失 / 损坏
        blank = blank_review(ep)
        check("blank_review 含全部必需键", all(key in blank for key in needed))
        check("blank_review 初值 AWAITING_USER_DECISION",
              blank["status"] == script_pipeline.AWAITING_USER_DECISION)
        check("blank_review 五视角桶齐全",
              set(blank["perspectives"]) == set(script_pipeline.REVIEW_PERSPECTIVES))
        check("blank_review 每次返回独立对象",
              blank_review(ep)["findings"] is not blank["findings"])
        bad_dir = os.path.join(tmp, "bad")
        os.makedirs(os.path.dirname(review_path(bad_dir, ep)), exist_ok=True)
        with open(review_path(bad_dir, ep), "w", encoding="utf-8") as handle:
            handle.write("{ 这不是 json")
        check("损坏 review 文件回退 blank",
              load_review(bad_dir, ep)["findings"] == []
              and load_review(bad_dir, ep)["status"]
              == script_pipeline.AWAITING_USER_DECISION)
        check("缺失 review 文件回退 blank",
              load_review(os.path.join(tmp, "none"), ep)["findings"] == [])

        # 触发五视角的富输入
        shared = ("叶飞攥紧带血的长剑直斩张超咽喉，这一剑能不能伤到炼气四重的"
                  "张超，紫竹林里没人敢出声，剑锋停在半寸之外")
        analysis = {
            "contract_gaps": [
                {"field": "goal", "value": "保住凝气丹",
                 "instruction": "整体不错，建议再丰富一点"},
                {"field": "exit_state", "value": "公开决裂",
                 "instruction": "在正文里补一个可见动作或一句对白，把「exit_state」兑现"},
            ],
            "diagnostics": {
                "errors": ["第 3 场缺反制动作"],
                "warnings": ["对白偏少，需在圆桌标注例外"],
            },
            "scenes": [{"name": "S1"}],
            "episode_contract": {"title": "x"},
        }
        plan_item = {
            "plot_points": ["a", "b", "c"],
            "transition_as_beat": [],
            "exit_state": "",
            "next_episode_first_action": "",
        }
        draft_text = shared + "\n【集末钩子】他还能活下来吗？TODO 待补充"
        previous_tail = "上一集结尾：" + shared
        snapshot = json.dumps(analysis, ensure_ascii=False, sort_keys=True)

        review = review_episode(tmp, ep, draft_text=draft_text,
                                analysis=analysis, plan_item=plan_item,
                                previous_tail=previous_tail)
        check("五视角都有 findings",
              all(len(review["perspectives"][name]) > 0
                  for name in script_pipeline.REVIEW_PERSPECTIVES))

        # 编剧视角 / contract_gaps / 反捧杀
        gap_rows = [row for row in review["findings"]
                    if row["code"].startswith("contract.gap.")]
        check("contract_gaps 逐条转 FAIL",
              len(gap_rows) == 2
              and all(row["level"] == "FAIL" for row in gap_rows))
        check("code 为 contract.gap.<field>",
              any(row["code"] == "contract.gap.goal" for row in gap_rows))
        banned_hit = any(
            any(word in (str(row.get("suggestion") or "") + str(row.get("message") or ""))
                for word in script_pipeline.PRAISE_BANNED)
            for row in review["findings"])
        check("所有 suggestion/message 不含禁用泛话", not banned_hit)
        goal_row = next(row for row in gap_rows if row["code"] == "contract.gap.goal")
        check("命中的 instruction 被替换为具体指令",
              goal_row["suggestion"] == _ANTI_PRAISE_FIX)
        check("anti_praise_blocked 计入被拦建议数",
              review["summary"]["anti_praise_blocked"] >= 1)
        check("兜底具体指令本身过反捧杀",
              script_pipeline.anti_praise(_ANTI_PRAISE_FIX) == [])

        # 其余判据覆盖
        check("重复开场判 audience.repeat_opening FAIL",
              any(row["code"] == "audience.repeat_opening" and row["level"] == "FAIL"
                  for row in review["findings"]))
        check("scenes<2 判 production.too_few_scenes FAIL",
              any(row["code"] == "production.too_few_scenes" for row in review["findings"]))
        check("敏感占位词判 platform.placeholder FAIL",
              any(row["code"] == "platform.placeholder" for row in review["findings"]))
        check("diagnostics.errors 转 FAIL",
              any(row["code"] == "writer.diagnostic_error" for row in review["findings"]))
        check("diagnostics.warnings 转 INFO",
              any(row["code"] == "platform.diagnostic_warning"
                  and row["level"] == "INFO" for row in review["findings"]))
        check("情节点不足判 rhythm.plot_point_density FAIL",
              any(row["code"] == "rhythm.plot_point_density" for row in review["findings"]))
        check("summary 计数自洽",
              review["summary"]["total"] == len(review["findings"])
              and review["summary"]["fail"]
              == sum(1 for row in review["findings"] if row["level"] == "FAIL"))
        check("每条 finding 字段齐全",
              all(set(("id", "perspective", "level", "code", "message",
                       "evidence", "suggestion")) <= set(row)
                  and row["level"] in ("FAIL", "WARN", "INFO")
                  for row in review["findings"]))

        # 幂等 / 不修改入参
        again = review_episode(tmp, ep, draft_text=draft_text,
                               analysis=analysis, plan_item=plan_item,
                               previous_tail=previous_tail)
        check("重复调用结果一致", review == again)
        check("不修改入参 analysis",
              json.dumps(analysis, ensure_ascii=False, sort_keys=True) == snapshot)
        check("review_episode 不写盘",
              not os.path.isfile(review_path(tmp, ep)))

        # 无 FAIL → can_lock
        clean = review_episode(
            tmp, ep,
            draft_text="【场景】紫竹林\n【动作】叶飞挥剑。\n【集末钩子】他还能活下来吗？",
            analysis={"contract_gaps": [],
                      "diagnostics": {"errors": [], "warnings": []},
                      "scenes": [{"name": "S1"}, {"name": "S2"}],
                      "episode_contract": {"source_spans": [{"chapter": 1}]}},
            plan_item={"plot_points": ["a", "b", "c", "d", "e"],
                       "transition_as_beat": ["桥"],
                       "exit_state": "决裂", "next_episode_first_action": "追查"},
            previous_tail="")
        check("无 FAIL 时 can_lock=True",
              clean["summary"]["fail"] == 0
              and clean["summary"]["can_lock"] is True)
        check("干净输入不触发反捧杀拦截",
              clean["summary"]["anti_praise_blocked"] == 0)

        # save / load 往返
        saved = save_review(tmp, ep, clean)
        loaded = load_review(tmp, ep)
        check("save/load 落盘往返",
              os.path.isfile(saved) and loaded["ep"] == ep
              and loaded["summary"]["can_lock"] is True)
        check("落盘后 created_at 有值", bool(loaded.get("created_at")))

        # 决策门：approve 被 FAIL 拦、waive 无理由/泛话被拒、非法决策不写盘
        save_review(tmp, 2, review_episode(
            tmp, 2, draft_text=draft_text, analysis=analysis,
            plan_item=plan_item, previous_tail=previous_tail))
        ok, err, rev = decide(tmp, 2, "approve")
        check("approve 被未处理 FAIL 拦",
              not ok and "FAIL" in err
              and rev["status"] != script_pipeline.LOCKED)
        ok2, err2, _ = decide(tmp, 2, "waive", note="")
        check("waive 无理由被拒（豁免必须写明具体理由）",
              not ok2 and "豁免必须写明具体理由" in err2)
        ok3, err3, _ = decide(tmp, 2, "waive", note="整体不错，没什么问题")
        check("waive 泛话理由被拒",
              not ok3 and "豁免必须写明具体理由" in err3)
        ok4, err4, _ = decide(tmp, 99, "foo")
        check("非法决策被拒且不写盘",
              not ok4 and "决策" in err4
              and not os.path.isfile(review_path(tmp, 99)))

        # 决策落盘 / 状态
        ok5, _, rev5 = decide(tmp, 2, "revise", note="第 3 场补反制动作")
        check("revise 置 STALE", ok5 and rev5["status"] == script_pipeline.STALE)
        persisted = load_review(tmp, 2)
        check("决策落盘 decisions",
              len(persisted["decisions"]) == 1
              and persisted["decisions"][0]["decision"] == "revise"
              and persisted["decisions"][0]["fail_count"] > 0)
        ok6, _, rev6 = decide(tmp, 1, "approve", note="")
        check("无 FAIL 时 approve 通过并置 LOCKED",
              ok6 and rev6["status"] == script_pipeline.LOCKED)
        ok7, _, rev7 = decide(
            tmp, 1, "waive",
            note="本集为打戏集，对白预算 7 字属例外，已在第 2 场标注")
        check("具体理由 waive 通过并置 LOCKED",
              ok7 and rev7["status"] == script_pipeline.LOCKED)
        check("load 幂等",
              load_review(tmp, 1)["status"] == script_pipeline.LOCKED)

        # digest
        text = digest(review)
        check("digest 不空", bool(text.strip()))
        check("digest 列出五视角",
              all(name in text for name in script_pipeline.REVIEW_PERSPECTIVES))

    if failures:
        print("FAIL %d" % len(failures))
        for label in failures:
            print("  - " + label)
        return 1
    print("roundtable self-test: %d checks passed" % passed[0])
    return 0


# ── CLI ───────────────────────────────────────────────────────────────────
def _drafts_dir(project_dir: str) -> str:
    return os.path.join(project_dir, ".studio", "script-drafts")


def _run_review(project_dir: str, ep: int) -> int:
    """--review：读侧车 + 正文，纯计算后落盘，打印 digest。"""
    analysis_path = os.path.join(_drafts_dir(project_dir),
                                 "ep-%03d.analysis.json" % ep)
    draft_path = os.path.join(_drafts_dir(project_dir), "ep-%03d.md" % ep)
    for path in (analysis_path, draft_path):
        if not os.path.isfile(path):
            print("缺文件：%s（请先生成 ep-%03d.analysis.json 与 ep-%03d.md）"
                  % (path, ep, ep))
            return 1
    try:
        with open(analysis_path, encoding="utf-8") as handle:
            analysis = json.load(handle)
    except (OSError, ValueError) as exc:
        print("读取分析侧车失败：%s（%s）" % (analysis_path, exc))
        return 1
    if not isinstance(analysis, dict):
        analysis = {}
    draft_text = _read_text(draft_path)
    previous_tail = ""
    if ep > 1:
        prev_md = os.path.join(_drafts_dir(project_dir), "ep-%03d.md" % (ep - 1))
        if os.path.isfile(prev_md):
            previous_tail = _read_text(prev_md)[-REPEAT_HEAD_CHARS:]
    # episode_contract 带 exit_state / next_episode_first_action，作为分集卡
    # 的最佳可得近似喂给 plan_item，避免无谓的「缺字段」误报。
    plan_item = analysis.get("episode_contract")
    result = review_episode(project_dir, ep, draft_text=draft_text,
                            analysis=analysis, plan_item=plan_item,
                            previous_tail=previous_tail)
    path = save_review(project_dir, ep, result)
    print(digest(result))
    print("已写入 %s（status=%s）" % (path, result["status"]))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="六阶段编剧链 阶段⑥：五席圆桌审核 + 用户决策门")
    parser.add_argument("--self-test", action="store_true", help="跑内置反证自检")
    parser.add_argument("--project", default="", help="项目目录")
    parser.add_argument("--ep", type=int, default=0, help="集号（--review/--show/--decide 必填）")
    parser.add_argument("--review", action="store_true",
                        help="读 ep-NNN.analysis.json 与 ep-NNN.md，计算并落盘审核")
    parser.add_argument("--show", action="store_true", help="打印已保存的审核摘要")
    parser.add_argument("--decide", default="",
                        help="用户决策：approve|revise|waive")
    parser.add_argument("--note", default="", help="决策说明（waive 必填具体理由）")
    args = parser.parse_args()

    if args.self_test:
        return _self_test()
    if not args.project:
        parser.print_help()
        return 0

    action = args.review or args.show or bool(args.decide)
    if not action:
        review = load_review(args.project, args.ep)
        print("status=%s  decisions=%d"
              % (review.get("status", ""), len(review.get("decisions") or [])))
        print(digest(review))
        return 0
    if not args.ep:
        print("请用 --ep N 指定集号")
        return 1

    if args.review:
        return _run_review(args.project, args.ep)
    if args.show:
        review = load_review(args.project, args.ep)
        print("status=%s  decisions=%d"
              % (review.get("status", ""), len(review.get("decisions") or [])))
        print(digest(review))
        return 0
    if args.decide:
        ok, err, review = decide(args.project, args.ep, args.decide, args.note)
        if not ok:
            print("决策被拒：%s" % err)
            return 1
        print("决策已记录：%s，status=%s" % (args.decide, review["status"]))
        print(digest(review))
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
