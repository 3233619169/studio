#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""六阶段编剧链「阶段③ 全剧开发圣经」本地契约层（story_bible）。

为什么单独成层
--------------
``script_pipeline`` 是六阶段链的**状态机与分集卡契约**唯一真源，只管
「阶段锁没锁、分集卡字段齐不齐、纯计算判据过不过」，刻意不持有任何全剧级
创作内容。阶段③ 的产物——受众承诺、世界规则、禁止想当然、人物/关系、
全剧大弧、主事件、钩子账——需要一份独立、可持久化、可机检的载体；若塞回
``script_pipeline``，会把状态机与创作内容耦成一团，也会让 ``load_state``
背上一堆语义字段。因此单独成层，与 ``episode_plan.json`` /
``script_pipeline_state.json`` 并列落在 ``<project>/.studio/story_bible.json``。

对应老李 skill 的哪一段
------------------------
对齐 ``.laoli-ref/sd-script-engine_references_six-stage-pipeline.md`` 的
六阶段链「①来源登记 → ②IP 与角色开发 → ③全剧开发圣经 → ④分集规划 →
⑤正式剧本 → ⑥五席圆桌审核」，本模块**只对应阶段③ 全剧开发圣经**：
§四 阶段③ 摘要（三遍通读 + P1/P2/P3，建立创意 DNA、类型受众合同、四层
梗概、世界观价值合同、人物故事小传、大弧架构、钩子候选池与容量诊断，交付
``02_story/`` 十件套），以及 §1.11《世界锚卡 / 人物锚卡》（见
``story-bible-and-ip.md``）里的「禁用元素清单 / 必现元素清单」。
本文件的 ``premise / logline / audience_contract`` 对应「一句话卖点 / 受众
承诺」，``world_rules / forbidden_assumptions`` 对应「世界锚卡 + 禁止
『按常理应该如此』式想当然」，``characters / relationships`` 对应「人物锚卡
/ 人物关系与利害」，``episode_arcs / primary_events / hook_ids`` 对应「大弧
架构 / 主事件唯一归属 / 钩子兑现账」。阶段③ 的门禁在本层被译成可机检的
``validate()`` + ``lock()``。

边界（重要）
------------
本层**只做本地可机检的抽取与校验**：从既有 ``episode_plan.json``（v2 分集卡
字段）、``02-人物表.md``、``00-原著全文.txt`` 做确定性的汇总、筛选、去重，
并对「必填 / 下限 / 占位符」做校验与原子落盘。**语义创作由人工/模型在别处
完成**：``premise / logline / audience_contract`` 这类语义创作字段一律留空，
``build_from_plan`` 绝不替它们编一句话，也绝不凭空造 ``world_rules`` /
``forbidden_assumptions``。纯标准库 + 同目录 ``script_pipeline``（只取三个
状态常量），不 import studio_server / drama_core / episode_plan，不调模型、
不发网络请求、不写正文、不渲染提示词。
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import sys
import tempfile
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

import fsio
import script_pipeline

# ── 常量 ────────────────────────────────────────────────────────────────
BIBLE_FILE = os.path.join(".studio", "story_bible.json")
BIBLE_SCHEMA_VERSION = 2

# 占位符/套话禁用词：命中即判「没写」，与老李 §九 禁用语同口径。
PLACEHOLDER_BANNED: Tuple[str, ...] = (
    "同上", "其余同理", "省略若干", "格式参照前文", "略", "待补充",
    "以此类推", "不再赘述", "略同", "待定", "TODO", "TBD",
)

# 因果表里「按常理 / 理所当然 / 人情世故 / 关系」类条目 → 世界规则 / 禁止想当然。
_WORLD_KEYWORDS: Tuple[str, ...] = ("按常理", "理所当然", "人情世故", "关系")
# 因果表里「关系 / 利害 / 谁凭什么」类条目 → 人物关系。
_REL_KEYWORDS: Tuple[str, ...] = ("关系", "利害", "谁凭什么")

# 阶段③ 各目标列表 ← 分集卡 v2 / 旧字段 的纯抽取映射。
# 需求列出的 v2 字段与旧字段在此全部登记去向：
#   - causality_table → world_rules / forbidden_assumptions / relationships（关键词筛选）；
#   - 每集 source_trace（来源证据）不入列表：顶层 source_trace 已由「原文字符数 +
#     plan.source_hash」表达，不重复登记、不凭空造第二份；
#   - 其余字段按语义归入下列六个列表，逐集取值、去重、保序。
_LIST_FIELD_SOURCES: Dict[str, Tuple[str, ...]] = {
    "episode_arcs": (
        "episode_thesis", "one_sentence_recall", "comprehension_contract",
        "retention_contract", "planning_rationale", "title", "entering_state",
        "exit_state", "next_episode_first_action",
    ),
    "primary_events": (
        "primary_events", "plot_points", "major_beats", "goal", "opposition",
        "first_strategy", "turn", "local_payoff",
    ),
    "callbacks": ("callbacks",),
    "emotion_arc": ("emotion_curve",),
    "conflict_signatures": ("conflict_signature",),
    "hook_ids": ("hook_id", "payoff_episode"),
}

_CHARACTER_FILE = "02-人物表.md"
_CHARACTER_LIMIT = 20


# ── IO：统一走 fsio（全项目唯一口径） ─────────────────────────────────────
def _read_text(path: str) -> str:
    """读文本，失败返回空串（实现在 `fsio.read_text`）。"""
    return fsio.read_text(path, swallow_decode=True)


def _atomic_write(path: str, text: str) -> None:
    """原子写：实现在 `fsio.write_atomic`。"""
    fsio.write_atomic(path, text)


# ── 小工具 ──────────────────────────────────────────────────────────────
def _dedup(items: List[Any]) -> List[Any]:
    """去重且保序；对 str / dict / list 条目都用稳定序列化做键。"""
    seen = set()
    out: List[Any] = []
    for item in items:
        key = json.dumps(item, ensure_ascii=False, sort_keys=True, default=str)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _as_items(value: Any) -> List[str]:
    """把字段值忠实转写成字符串条目列表（不增不减语义，空值丢弃）。

    str / list / dict / 标量一律转成可读字符串；dict 用 json 转写，避免替
    模型改写 conflict_signature、emotion_curve 这类结构化字段的措辞。
    """
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, (list, tuple)):
        out: List[str] = []
        for element in value:
            out.extend(_as_items(element))
        return out
    if isinstance(value, dict):
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        return [text] if text.strip() else []
    if isinstance(value, bool):
        return [str(value)]
    if isinstance(value, (int, float)):
        return [str(value)]
    text = str(value).strip()
    return [text] if text else []


def _as_list(value: Any) -> List[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _nonblank(value: Any) -> bool:
    return bool(str(value).strip()) if value is not None else False


def _line_to_character(line: str) -> Dict[str, str]:
    """人物表一非空行 → ``{name, note}``。

    ``name`` 是从该行抽出的短标签（首个 ``**名字**`` 或首个分隔符前的一段），
    ``note`` 是这一行原文。两者都是原文或原文子串，属纯抽取、不编造。
    """
    raw = line.strip()
    # 先在原文里找「**名字**」：行首去标记若连 ``**`` 一起吃掉会解析失败。
    match = re.search(r"\*\*(.+?)\*\*", raw)
    if match:
        name = match.group(1).strip()
    else:
        body = re.sub(r"^[\s#\-\*•>\d.、]+", "", raw)
        name = re.split(r"[｜|:：，(（]", body, maxsplit=1)[0].strip()
    if not name:
        name = raw[:24]
    return {"name": name, "note": raw}


def _read_characters(project_dir: str) -> List[Dict[str, str]]:
    """从已存在的 02-人物表.md 按行抽前 20 个非空行；无文件即空列表。"""
    path = os.path.join(project_dir, _CHARACTER_FILE)
    if not os.path.isfile(path):
        return []
    rows: List[Dict[str, str]] = []
    for line in _read_text(path).splitlines():
        if not line.strip():
            continue
        rows.append(_line_to_character(line))
        if len(rows) >= _CHARACTER_LIMIT:
            break
    return _dedup(rows)


def _iter_strings(value: Any, path: str = "") -> Iterator[Tuple[str, str]]:
    """递归产出 (路径, 字符串)，用于占位符全字段扫描。"""
    if isinstance(value, str):
        yield path or "<root>", value
    elif isinstance(value, dict):
        for key, sub in value.items():
            child = ("%s.%s" % (path, key)) if path else str(key)
            yield from _iter_strings(sub, child)
    elif isinstance(value, (list, tuple)):
        for index, sub in enumerate(value):
            yield from _iter_strings(sub, "%s[%d]" % (path, index))


# ── 公开 API ────────────────────────────────────────────────────────────
def blank() -> Dict[str, Any]:
    """全新项目的全剧开发圣经：语义创作字段留空，列表字段全空。"""
    return {
        "schema_version": BIBLE_SCHEMA_VERSION,
        "status": script_pipeline.NOT_STARTED,
        "premise": "",
        "logline": "",
        "audience_contract": "",
        "world_rules": [],
        "forbidden_assumptions": [],
        "characters": [],
        "relationships": [],
        "episode_arcs": [],
        "primary_events": [],
        "callbacks": [],
        "emotion_arc": [],
        "conflict_signatures": [],
        "hook_ids": [],
        "source_trace": "",
        "locked_version": "",
        "updated_at": "",
    }


def load(project_dir: str) -> Dict[str, Any]:
    """读圣经；文件不存在 / 损坏时返回 ``blank()``，绝不抛错、绝不写盘。

    高版本 ``schema_version`` 视为不可读，返回带 ``unreadable=True`` 的 blank，
    不静默按低版本解析（沿用 ``script_pipeline.load_state`` 的处置口径）。
    """
    path = os.path.join(project_dir, BIBLE_FILE)
    if not os.path.isfile(path):
        return blank()
    try:
        data = json.loads(_read_text(path))
        if not isinstance(data, dict):
            return blank()
        version = int(data.get("schema_version") or BIBLE_SCHEMA_VERSION)
        if version > BIBLE_SCHEMA_VERSION:
            result = blank()
            result["unreadable"] = True
            return result
        result = blank()
        for key in list(result):
            if key in data:
                result[key] = data[key]
        result["schema_version"] = version
        return result
    except (OSError, ValueError, TypeError, OverflowError):
        return blank()


def save(project_dir: str, bible: Dict[str, Any]) -> str:
    """原子落盘，返回圣经文件路径。"""
    path = os.path.join(project_dir, BIBLE_FILE)
    payload = dict(bible)
    payload["schema_version"] = BIBLE_SCHEMA_VERSION
    payload.pop("unreadable", None)
    _atomic_write(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return path


def build_from_plan(project_dir: str, source_text: str,
                    plan: Dict[str, Any]) -> Dict[str, Any]:
    """**纯抽取、不编造**：把 v2 分集卡 + 人物表 + 原文合计成圣经列表字段。

    - 六个契约列表逐集取源字段、汇总、去重、保序；
    - ``world_rules`` / ``forbidden_assumptions`` 同源筛 causality_table 里
      「按常理 / 理所当然 / 人情世故 / 关系」条目（没有就空列表）；二者是同一批
      因果条目的两面（"必须写明" vs "禁止留白"），本层纯抽取不区分，区分由人工完成；
    - ``relationships`` 筛「关系 / 利害 / 谁凭什么」条目；
    - ``characters`` 从 02-人物表.md 按行抽前 20 个非空行；
    - ``premise / logline / audience_contract`` 保持留空（语义创作在别处）；
    - ``source_trace`` 写原文字符数与 ``plan.get("source_hash")``。
    """
    bible = blank()
    bible["status"] = script_pipeline.AWAITING_CONFIRMATION
    if not isinstance(plan, dict):
        plan = {}
    episodes = plan.get("episodes")
    if not isinstance(episodes, list):
        episodes = []

    # 因果表条目是三个筛选列表的唯一来源。
    causality_items: List[str] = []
    for episode in episodes:
        if isinstance(episode, dict):
            causality_items.extend(_as_items(episode.get("causality_table")))

    def filtered(keywords: Tuple[str, ...]) -> List[str]:
        return [item for item in causality_items
                if any(keyword in item for keyword in keywords)]

    bible["world_rules"] = _dedup(filtered(_WORLD_KEYWORDS))
    bible["forbidden_assumptions"] = _dedup(filtered(_WORLD_KEYWORDS))
    bible["relationships"] = _dedup(filtered(_REL_KEYWORDS))

    # 六个契约列表：逐集取值、汇总、去重、保序。
    collected: Dict[str, List[str]] = {key: [] for key in _LIST_FIELD_SOURCES}
    for episode in episodes:
        if not isinstance(episode, dict):
            continue
        for target, fields in _LIST_FIELD_SOURCES.items():
            for field in fields:
                collected[target].extend(_as_items(episode.get(field)))
    for target, items in collected.items():
        bible[target] = _dedup(items)

    bible["characters"] = _read_characters(project_dir)
    bible["source_trace"] = "原文字符数=%d；source_hash=%s" % (
        len(source_text or ""), str(plan.get("source_hash") or ""))
    return bible


def validate(bible: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """校验必填 / 下限 / 占位符，返回 ``(ok, errors)``。"""
    if not isinstance(bible, dict):
        return False, ["bible 不是对象（dict）"]
    errors: List[str] = []
    if not _nonblank(bible.get("premise")):
        errors.append("premise 未填写（一句话前提不能为空）")
    if not _nonblank(bible.get("logline")):
        errors.append("logline 未填写（一句话卖点不能为空）")
    if not _nonblank(bible.get("audience_contract")):
        errors.append("audience_contract 未填写（受众承诺不能为空）")
    if len(_as_list(bible.get("episode_arcs"))) < 1:
        errors.append("episode_arcs 至少需要 1 条全剧大弧")
    if len(_as_list(bible.get("primary_events"))) < 1:
        errors.append("primary_events 至少需要 1 条主事件")
    for key in ("world_rules", "forbidden_assumptions"):
        count = len(_as_list(bible.get(key)))
        if count < 3:
            errors.append("%s 只有 %d 条，下限 3" % (key, count))
    for path, text in _iter_strings(bible):
        for word in PLACEHOLDER_BANNED:
            if word in text:
                errors.append("字段 %s 命中占位符「%s」，须写实" % (path, word))
                break
    return (not errors), errors


def lock(project_dir: str, bible: Dict[str, Any],
         version: str = "") -> Tuple[bool, List[str], Dict[str, Any]]:
    """先 validate；失败返回 ``(False, errors, bible)`` 且不写盘。

    成功则置 ``LOCKED``、写 ``locked_version`` / ``updated_at``、save，
    返回 ``(True, [], bible)``。
    """
    ok, errors = validate(bible)
    if not ok:
        return False, errors, bible
    now = datetime.datetime.now()
    bible["status"] = script_pipeline.LOCKED
    bible["locked_version"] = version or now.strftime("v%Y%m%d%H%M%S")
    bible["updated_at"] = now.isoformat(timespec="seconds")
    save(project_dir, bible)
    return True, [], bible


def _fmt_value(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        if not value:
            return "（未填）"
        lines: List[str] = []
        for item in value:
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
                note = str(item.get("note") or "").strip()
                lines.append("- %s%s" % (name, ("：" + note) if note else ""))
            else:
                text = str(item).strip()
                if text:
                    lines.append("- " + text)
        return "\n".join(lines) if lines else "（未填）"
    text = str(value).strip() if value is not None else ""
    return text if text else "（未填）"


def digest_for_prompt(bible: Dict[str, Any], max_chars: int = 4000) -> str:
    """渲染成可塞进 prompt 的中文纯文本；超长截断但保留开头；空字段写「（未填）」。"""
    if not isinstance(bible, dict):
        bible = {}
    sections = (
        ("一句话前提 premise", "premise"),
        ("一句话卖点 logline", "logline"),
        ("受众承诺 audience_contract", "audience_contract"),
        ("世界规则 world_rules", "world_rules"),
        ("禁止想当然 forbidden_assumptions", "forbidden_assumptions"),
        ("人物 characters", "characters"),
        ("全剧大弧 episode_arcs", "episode_arcs"),
        ("主事件 primary_events", "primary_events"),
        ("钩子账 hook_ids", "hook_ids"),
    )
    parts = ["【全剧开发圣经 · prompt 摘要】"]
    for title, key in sections:
        parts.append("\n■ %s\n%s" % (title, _fmt_value(bible.get(key, ""))))
    text = "\n".join(parts)
    try:
        limit = int(max_chars)
    except (TypeError, ValueError):
        limit = 4000
    if limit <= 0:
        limit = 4000
    if len(text) <= limit:
        return text
    suffix = "\n…（已截断，仅保留开头）"
    keep = limit - len(suffix)
    if keep <= 0:
        return text[:limit]
    return text[:keep] + suffix


# ── CLI ─────────────────────────────────────────────────────────────────
def _cmd_build(project_dir: str) -> int:
    source_path = os.path.join(project_dir, "00-原著全文.txt")
    plan_path = os.path.join(project_dir, "episode_plan.json")
    missing = [path for path in (source_path, plan_path)
               if not os.path.isfile(path)]
    if missing:
        for path in missing:
            print("错误：--build 需要但找不到文件：%s" % path, file=sys.stderr)
        print("请确认 --project 指向的项目目录里存在 00-原著全文.txt 与 episode_plan.json。",
              file=sys.stderr)
        return 2
    try:
        plan = json.loads(_read_text(plan_path))
    except (ValueError, TypeError) as exc:
        print("错误：episode_plan.json 不是合法 JSON：%s" % exc, file=sys.stderr)
        return 2
    if not isinstance(plan, dict):
        print("错误：episode_plan.json 顶层必须是对象（dict）。", file=sys.stderr)
        return 2
    bible = build_from_plan(project_dir, _read_text(source_path), plan)
    path = save(project_dir, bible)
    print("已生成全剧开发圣经（阶段③ 抽取稿，status=%s）：%s" %
          (bible["status"], path))
    print("  premise / logline / audience_contract 留空，待人工或模型在别处填写；"
          "world_rules / forbidden_assumptions 需补到 ≥3 条方可 --lock。")
    for key in ("episode_arcs", "primary_events", "callbacks", "emotion_arc",
                "conflict_signatures", "hook_ids", "characters", "relationships",
                "world_rules", "forbidden_assumptions"):
        print("  %-22s %d 条" % (key, len(bible[key])))
    return 0


def _cmd_show(project_dir: str) -> int:
    bible = load(project_dir)
    if bible.get("unreadable"):
        print("提示：story_bible.json 为更高版本，按不可读处理，显示空白模板。")
    print("status=%s  locked_version=%s  updated_at=%s" %
          (bible.get("status", ""), bible.get("locked_version", ""),
           bible.get("updated_at", "")))
    print(digest_for_prompt(bible))
    return 0


def _cmd_lock(project_dir: str) -> int:
    bible = load(project_dir)
    ok, errors, _ = lock(project_dir, bible)
    if not ok:
        print("锁定失败，未写盘。错误 %d 条：" % len(errors))
        for item in errors:
            print("  - " + item)
        return 1
    print("已锁定：%s" % os.path.join(project_dir, BIBLE_FILE))
    print("  locked_version=%s  updated_at=%s" %
          (bible["locked_version"], bible["updated_at"]))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="六阶段编剧链 · 阶段③ 全剧开发圣经（本地契约层）")
    parser.add_argument("--self-test", action="store_true", help="跑内置反证")
    parser.add_argument("--project", default="", help="项目目录")
    parser.add_argument("--build", action="store_true",
                        help="从 00-原著全文.txt + episode_plan.json 抽取生成")
    parser.add_argument("--show", action="store_true", help="显示 prompt 摘要")
    parser.add_argument("--lock", action="store_true", help="校验并锁定")
    args = parser.parse_args(argv)
    if args.self_test:
        return _self_test()
    if not args.project:
        parser.print_help()
        return 0
    if args.build:
        return _cmd_build(args.project)
    if args.lock:
        return _cmd_lock(args.project)
    return _cmd_show(args.project)


# ── 内置反证 ────────────────────────────────────────────────────────────
def _self_test() -> int:
    failures: List[str] = []
    passed = [0]

    def check(label: str, condition: bool) -> None:
        passed[0] += 1
        if not condition:
            failures.append(label)

    work = tempfile.mkdtemp(prefix="story-bible-selftest-")
    try:
        # 1) blank 结构
        b = blank()
        expected = (
            "schema_version", "status", "premise", "logline",
            "audience_contract", "world_rules", "forbidden_assumptions",
            "characters", "relationships", "episode_arcs", "primary_events",
            "callbacks", "emotion_arc", "conflict_signatures", "hook_ids",
            "source_trace", "locked_version", "updated_at",
        )
        list_keys = (
            "world_rules", "forbidden_assumptions", "characters", "relationships",
            "episode_arcs", "primary_events", "callbacks", "emotion_arc",
            "conflict_signatures", "hook_ids",
        )
        check("blank 含全部契约键", all(key in b for key in expected))
        check("blank 各列表字段均为空 list",
              all(isinstance(b[key], list) and not b[key] for key in list_keys))
        check("blank.status = NOT_STARTED",
              b["status"] == script_pipeline.NOT_STARTED)
        check("blank.schema_version = 2",
              b["schema_version"] == BIBLE_SCHEMA_VERSION)

        # 2) load 文件不存在 / 损坏 / 高版本
        empty_dir = os.path.join(work, "empty")
        os.makedirs(empty_dir)
        check("load 文件不存在→blank", load(empty_dir) == blank())

        bad_dir = os.path.join(work, "bad")
        os.makedirs(os.path.join(bad_dir, ".studio"))
        bad_path = os.path.join(bad_dir, BIBLE_FILE)
        with open(bad_path, "w", encoding="utf-8") as handle:
            handle.write("{ this is not json")
        check("load 损坏文件→blank 且不抛错", load(bad_dir) == blank())
        with open(bad_path, encoding="utf-8") as handle:
            still = handle.read()
        check("load 损坏文件不写盘（原文未被覆盖）",
              still == "{ this is not json")

        hi_dir = os.path.join(work, "hi")
        os.makedirs(os.path.join(hi_dir, ".studio"))
        with open(os.path.join(hi_dir, BIBLE_FILE), "w", encoding="utf-8") as handle:
            json.dump({"schema_version": 99, "premise": "不该被读到"},
                      handle, ensure_ascii=False)
        got = load(hi_dir)
        check("load 高版本→unreadable=True 的 blank",
              got.get("unreadable") is True and got["premise"] == "")

        # 3) build：构造含 v2 / 旧字段的 plan 与人物表
        proj = os.path.join(work, "proj")
        os.makedirs(proj)
        with open(os.path.join(proj, "02-人物表.md"), "w", encoding="utf-8") as handle:
            handle.write("\n".join([
                "# 人物表",
                "",
                "- **叶飞**｜主角｜少年音",
                "- **张超**｜配角｜粗横",
                "- **叶飞**｜主角｜少年音",
                "灰衣弟子｜配角",
            ]))
        plan = {
            "schema_version": 2,
            "source_hash": "hash-abc-123",
            "episodes": [
                {
                    "ep": 1, "title": "第一集标题",
                    "episode_thesis": "被轻视者当众翻盘",
                    "one_sentence_recall": "叶飞被当众夺丹",
                    "comprehension_contract": ["谁想做什么", "阻力是什么"],
                    "retention_contract": "局部兑现加追看",
                    "planning_rationale": "容量够一集",
                    "entering_state": "隐忍", "exit_state": "决裂",
                    "next_episode_first_action": "张超上门",
                    "primary_events": ["E1", "E2"],
                    "plot_points": ["P1", "P2", "P3"],
                    "major_beats": ["拔剑", "夺丹"],
                    "goal": "保住凝气丹", "opposition": "张超讥笑",
                    "first_strategy": "忍", "turn": "被揭穿", "local_payoff": "夺回",
                    "callbacks": ["H0"],
                    "emotion_curve": [3, 5, 8, 6],
                    "conflict_signature": "被轻视|公开打脸",
                    "causality_table": [
                        "按常理徒弟不敢顶撞师兄，需交代门规",
                        "理所当然掌门会偏袒亲传，需写明利害",
                        "人情世故：围观弟子起哄是因为怕被孤立",
                        "关系：叶飞与张超是同门师兄弟",
                        "谁凭什么张超能代掌门发话，需凭据",
                        "前因｜触发｜后果：拔剑到夺丹到决裂",
                    ],
                    "hook_id": "H1", "payoff_episode": 3,
                    "source_trace": "第1章第2段",
                },
                {
                    "ep": 2, "title": "第一集标题",
                    "episode_thesis": "被轻视者当众翻盘",
                    "primary_events": ["E2", "E3"],
                    "causality_table": ["关系：师徒名分决定处罚权限"],
                    "conflict_signature": "被轻视|公开打脸",
                },
            ],
        }
        source_text = "原著正文共十二字"
        b1 = build_from_plan(proj, source_text, plan)

        check("build 不编造 premise/logline/audience_contract",
              b1["premise"] == "" and b1["logline"] == ""
              and b1["audience_contract"] == "")
        check("build status = AWAITING_CONFIRMATION",
              b1["status"] == script_pipeline.AWAITING_CONFIRMATION)
        check("build 抽取 episode_arcs（命题/标题/契约）",
              "被轻视者当众翻盘" in b1["episode_arcs"]
              and "第一集标题" in b1["episode_arcs"]
              and "谁想做什么" in b1["episode_arcs"])
        check("build 抽取 primary_events / plot_points / major_beats",
              "E1" in b1["primary_events"] and "P1" in b1["primary_events"]
              and "拔剑" in b1["primary_events"])
        check("build 抽取 hook_ids（hook_id + payoff_episode）",
              "H1" in b1["hook_ids"] and "3" in b1["hook_ids"])
        check("build 抽取 callbacks / emotion_arc / conflict_signatures",
              "H0" in b1["callbacks"] and bool(b1["emotion_arc"])
              and "被轻视|公开打脸" in b1["conflict_signatures"])
        check("build 所有列表去重且保序",
              b1["episode_arcs"].count("被轻视者当众翻盘") == 1
              and b1["episode_arcs"].count("第一集标题") == 1
              and b1["primary_events"].count("E2") == 1
              and b1["conflict_signatures"].count("被轻视|公开打脸") == 1)
        pe = b1["primary_events"]
        check("build 列表保序（E1<E2<E3）",
              pe.index("E1") < pe.index("E2") < pe.index("E3"))

        kw_hit = "按常理徒弟不敢顶撞师兄，需交代门规"
        noise = "前因｜触发｜后果：拔剑到夺丹到决裂"
        check("world_rules 只收关键词条目、不收无关条目",
              kw_hit in b1["world_rules"] and noise not in b1["world_rules"])
        check("forbidden_assumptions 同源筛选",
              kw_hit in b1["forbidden_assumptions"]
              and noise not in b1["forbidden_assumptions"])
        check("relationships 按关系/利害/谁凭什么筛",
              "关系：叶飞与张超是同门师兄弟" in b1["relationships"]
              and "谁凭什么张超能代掌门发话，需凭据" in b1["relationships"]
              and noise not in b1["relationships"])
        check("source_trace 含原文字符数与 source_hash",
              str(len(source_text)) in b1["source_trace"]
              and "hash-abc-123" in b1["source_trace"])
        check("characters 为 {name,note} 列表且 ≤20 行",
              isinstance(b1["characters"], list)
              and 0 < len(b1["characters"]) <= 20
              and all(set(row) >= {"name", "note"} for row in b1["characters"]))
        names = [row["name"] for row in b1["characters"]]
        check("characters 抽到人名且去重", "叶飞" in names
              and names.count("叶飞") == 1)

        b_empty = build_from_plan(
            proj, "x", {"schema_version": 2, "source_hash": "",
                        "episodes": [{"title": "T"}]})
        check("causality_table 缺失→规则列表空、不虚构",
              b_empty["world_rules"] == []
              and b_empty["forbidden_assumptions"] == []
              and b_empty["relationships"] == [])

        # 4) validate 各类错误
        ok, errs = validate(blank())
        joined = " ".join(errs)
        check("validate 空模板判失败", not ok and len(errs) >= 7)
        check("validate premise/logline/audience_contract 报错",
              "premise" in joined and "logline" in joined
              and "audience_contract" in joined)
        check("validate episode_arcs/primary_events 报错",
              "episode_arcs" in joined and "primary_events" in joined)
        check("validate 下限文案「只有 N 条，下限 3」",
              "只有 0 条，下限 3" in joined and joined.count("下限 3") >= 2)

        good = blank()
        good["premise"] = "少年被夺丹后当众翻盘"
        good["logline"] = "被轻视的少年用一手证据反杀同门"
        good["audience_contract"] = "每集一个可见反制，爽点来自证据"
        good["episode_arcs"] = ["被轻视到隐忍到翻盘"]
        good["primary_events"] = ["E1", "E2"]
        good["world_rules"] = ["规则一", "规则二", "规则三"]
        good["forbidden_assumptions"] = ["禁一", "禁二", "禁三"]
        ok, errs = validate(good)
        check("validate 合格圣经通过", ok and errs == [])

        under = dict(good)
        under["world_rules"] = ["只有一条"]
        under["forbidden_assumptions"] = ["甲", "乙"]
        ok, errs = validate(under)
        check("validate 规则不足给出具体条数",
              not ok and "只有 1 条，下限 3" in " ".join(errs)
              and "只有 2 条，下限 3" in " ".join(errs))

        ph = dict(good)
        ph["logline"] = "同上"
        ok, errs = validate(ph)
        check("validate 占位符「同上」命中报错",
              not ok and any("同上" in item for item in errs))
        ph2 = dict(good)
        ph2["world_rules"] = ["规则待补充", "规则二", "规则三"]
        ok, errs = validate(ph2)
        check("validate 列表内占位符「待补充」命中报错",
              not ok and any("待补充" in item for item in errs))
        ph3 = dict(good)
        ph3["characters"] = [{"name": "叶飞", "note": "略"}]
        ok, errs = validate(ph3)
        check("validate dict 内占位符「略」命中报错",
              not ok and any("略" in item for item in errs))

        # 5) lock 失败不写盘 / 成功落盘
        lock_dir = os.path.join(work, "lock-case")
        os.makedirs(lock_dir)
        ok, errs, same = lock(lock_dir, blank())
        check("lock 失败返回 (False, errors, bible)",
              not ok and bool(errs) and same is not None)
        check("lock 失败不写盘",
              not os.path.isfile(os.path.join(lock_dir, BIBLE_FILE)))

        ok, errs, locked = lock(lock_dir, dict(good))
        check("lock 成功返回 (True, [], bible)", ok and errs == [])
        check("lock 成功 status = LOCKED",
              locked["status"] == script_pipeline.LOCKED)
        check("lock 成功写 locked_version / updated_at",
              bool(locked["locked_version"]) and bool(locked["updated_at"]))
        check("lock 成功落盘且读回为 LOCKED",
              os.path.isfile(os.path.join(lock_dir, BIBLE_FILE))
              and load(lock_dir)["status"] == script_pipeline.LOCKED)
        leftovers = [name for name in os.listdir(os.path.join(lock_dir, ".studio"))
                     if name.startswith(".tmp-")]
        check("原子写无 .tmp 残留", not leftovers)

        # 6) digest
        check("digest 非空且含分节",
              bool(digest_for_prompt(good).strip())
              and "世界规则" in digest_for_prompt(good)
              and "钩子账" in digest_for_prompt(good))
        check("digest 空字段写（未填）", "（未填）" in digest_for_prompt(blank()))
        short = digest_for_prompt(good, max_chars=60)
        check("digest 超长截断但保留开头",
              len(short) <= 60 and short.startswith("【全剧开发圣经"))

        # 7) 幂等
        idem_dir = os.path.join(work, "idem")
        os.makedirs(idem_dir)
        save(idem_dir, dict(good))
        r1 = load(idem_dir)
        save(idem_dir, r1)
        r2 = load(idem_dir)
        check("幂等：save/load 往返一致",
              r1 == r2 and r1["premise"] == good["premise"])
        check("幂等：build 两次结果相同",
              build_from_plan(proj, source_text, plan) == b1)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    if failures:
        print("FAIL %d" % len(failures))
        for label in failures:
            print("  - " + label)
        return 1
    print("story_bible self-test: %d checks passed" % passed[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
