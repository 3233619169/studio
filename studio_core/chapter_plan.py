#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：库文件，判据由 tests/test_chapter_plan.py 与 Web 集成测试覆盖
"""Chapter planning contract — 以「章」为唯一工作单元。

小说按章节目录直出计划：1 章 = 1 个工作单元 = 一份剧本（scripts/ch-NNN.md）。
编号恒等式是本模块的基石：**章号 N = ch-NNN 文件 = chapter_plan.chapters 中
chapter==N 的条目**。任何模块不得引入旧单元号中间层。

计划结构（C-STORE@1）：顶层 schema_version=4 + chapters[]，每章一条
ChapterPlanItem（要素字段 title/summary/entering_state/hook/goal/opposition/
first_strategy/turn/state_changes + chars）。没有 source_spans：不再切割行
区间，原文覆盖由「每章一条」的结构天然保证——旧口径的切分算法
（语义切分、容量切分、boundaries 七问、单元间均衡）不迁移，随 episode_plan.py
一起删除。
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Optional

from studio_core import novel_index


SCHEMA_VERSION = 4

# 章条目的提取要素字段（与 R7「章节要素提取」agent 的输出对齐；
# state_changes 单独走 normalize_state_changes，chars 由原文目录折算）。
CHAPTER_ELEMENT_FIELDS = (
    "title", "summary", "entering_state", "hook", "goal", "opposition",
    "first_strategy", "turn",
)

# state_changes 单条的四字段（沿用旧契约：清单是「数出来的事实」，
# 缺失/残缺一律判错并驱动修复轮，不由模型凭感觉补数）。
STATE_CHANGE_FIELDS = ("ordinal", "change", "evidence", "hook")
MISSING_STATE_CHANGES = "没有列出「不可逆状态变化」清单（state_changes），无法校验章节规划"

# 旧集口径标题的编号前缀：`第 1 集 · 第1章 ` / `第1集：`。必须带分隔符或
# 空格才算前缀——「第 1 集标题」这类合法创作标题不能被剥成「标题」。
_LEGACY_TITLE_PREFIX_RE = re.compile(
    r"^第\s*\d+\s*集\s*(?:[·•:：\-—]\s*|\s+)"
    r"(?:第\s*\d+\s*章\s*(?:[·•:：\-—]\s*|\s+))?"
)

# 标题后面出现这些字符，说明旧管线把正文/台词接在了章节名后面。
_TITLE_TAIL_BODY_MARKS = "“”‘’\"'（(【[：:，,。！？?、；;…"


def _title_tail_is_body(tail: str) -> bool:
    """标题尾巴是否像正文：空、以空白或标点起头都按「正文混入」处理。"""
    if not tail.strip():
        return True
    return tail[0].isspace() or tail[0] in _TITLE_TAIL_BODY_MARKS


def clean_legacy_title(raw: Any, chapter_title: str = "") -> str:
    """旧集条目 ``title`` → 章标题。

    旧管线把标题写成「第 N 集 · 第M章 <章节名><正文首句>」并截断，直接抄进
    章计划会让「第 N 集 / 第M章」和正文一起出现在界面。这里做确定性清洗：

    1. 剥掉「第 N 集 · 」与紧跟的「第M章 」编号前缀；
    2. 清洗结果与原著目录标题互为前缀时，以原著目录标题为准（旧标题常被
       截断，如原著「古神塔！古神传承！」只剩「古神塔！」）；
    3. 没有集号前缀的旧标题视为有效创作标题，原样保留（不影响既有迁移契约）。
    """
    text = str(raw or "").strip()
    if not text:
        return ""
    had_prefix = bool(_LEGACY_TITLE_PREFIX_RE.match(text))
    if had_prefix:
        text = _LEGACY_TITLE_PREFIX_RE.sub("", text, count=1).strip()
    source_title = str(chapter_title or "").strip()
    if source_title and had_prefix:
        if text == source_title or source_title.startswith(text):
            return source_title
        if text.startswith(source_title) and _title_tail_is_body(text[len(source_title):]):
            return source_title
    return text


def source_hash(text: str) -> str:
    normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def chapter_index(text: str) -> list[dict]:
    """章节目录：语义沿用原 episode_plan.chapter_index（detect_chapters 优先，
    无章节标题时按字数兜底切章）。每条带 num/title/chars/start/end/line_count/
    source_hash/body。"""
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


def source_index(chapters: list[dict]) -> list[dict]:
    return [{k: chapter[k] for k in ("num", "title", "chars", "line_count", "source_hash")}
            for chapter in chapters]


def _positive_int(value: Any) -> Optional[int]:
    """「正整数」归一；bool / 小数 / 字符串 / 非正数返回 None。

    ``bool`` 是 ``int`` 的子类，``True`` 会被当成 1——先挡掉。
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and value.is_integer() and value > 0:
        return int(value)
    return None


def _state_change_entry(raw: Any) -> Dict[str, Any]:
    """一条「不可逆状态变化」归一成四字段；缺失保留空值，由校验点名，不猜内容。

    ``ordinal`` 只接受正整数（含整数浮点与纯数字字符串），非法值留 ``None``。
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


def normalize_state_changes(value: Any) -> list[dict]:
    """``state_changes`` 归一：非数组 → ``[]``，逐条过 ``_state_change_entry``。"""
    if not isinstance(value, list):
        return []
    return [_state_change_entry(row) for row in value]


def plan_state_changes(plan: dict) -> list[dict]:
    """计划里的状态变化清单：顶层优先，缺省时由各章条目聚合。

    为什么要聚合：链路交接处只把 chapters 传回来，顶层清单可能被丢弃，
    每章条目里的 state_changes 是同一份事实在落盘后唯一还能到达校验的载体。
    去重键是四字段元组：同一条被误抄两次只算一处。
    """
    if not isinstance(plan, dict):
        return []
    if "state_changes" in plan:
        return normalize_state_changes(plan.get("state_changes"))
    aggregated: List[Dict[str, Any]] = []
    seen = set()
    for item in plan.get("chapters") or []:
        if not isinstance(item, dict):
            continue
        for entry in normalize_state_changes(item.get("state_changes")):
            key = (entry["ordinal"], entry["change"], entry["evidence"], entry["hook"])
            if key in seen:
                continue
            seen.add(key)
            aggregated.append(entry)
    return aggregated


def _blank_chapter_item(ch_num: int, chars: int) -> Dict[str, Any]:
    """一条要素全空的章条目（fallback / 迁移无要素时的基底，不虚构剧情）。"""
    item: Dict[str, Any] = {
        "chapter": int(ch_num),
        "chapter_id": "CH-%03d" % int(ch_num),
    }
    for key in CHAPTER_ELEMENT_FIELDS:
        item[key] = ""
    item["state_changes"] = []
    item["chars"] = int(chars or 0)
    return item


def _copy_elements(source: Dict[str, Any], target: Dict[str, Any],
                   chapter_title: str = "") -> None:
    """把旧条目的要素字段复制进新章条目（state_changes 过归一，残缺条目保留
    空值交由校验点名，不猜内容）。

    ``title`` 单独走 ``clean_legacy_title``：旧集标题的「第 N 集 · 第M章」
    前缀和正文尾巴不能进入章计划；清洗为空时保留 ``target`` 里已写入的原著
    目录标题。
    """
    for key in CHAPTER_ELEMENT_FIELDS:
        value = str(source.get(key) or "").strip()
        if key == "title":
            cleaned = clean_legacy_title(value, chapter_title)
            if cleaned:
                target["title"] = cleaned
            continue
        target[key] = value
    raw_changes = source.get("state_changes")
    target["state_changes"] = (normalize_state_changes(raw_changes)
                               if isinstance(raw_changes, list) else [])


def _canonical_model_chapter(raw: Any, index: int) -> Dict[str, Any]:
    """模型输出的单章要素归一：缺什么留空，不发明剧情事实。

    ``chapter`` 缺失时按位置补 ``index``；要素字段只读约定键并 strip。
    """
    item = dict(raw) if isinstance(raw, dict) else {}
    ch_num = _positive_int(item.get("chapter"))
    if ch_num is None:
        ch_num = _positive_int(item.get("num")) or index
    result: Dict[str, Any] = {
        "chapter": ch_num,
        "chapter_id": "CH-%03d" % ch_num,
    }
    for key in CHAPTER_ELEMENT_FIELDS:
        result[key] = str(item.get(key) or "").strip()
    raw_changes = item.get("state_changes")
    if not isinstance(raw_changes, list):
        raw_changes = item.get("stateChanges")
    result["state_changes"] = (normalize_state_changes(raw_changes)
                               if isinstance(raw_changes, list) else [])
    result["chars"] = 0
    return result


def build_fallback_plan(text: str) -> dict:
    """无 LLM 兜底的唯一路径：每章一条直出，要素字段留空，status="ready"。

    要素由写剧本阶段的模型按原文现取，计划本身不做任何语义虚构。
    """
    chapters = chapter_index(text)
    items = [_blank_chapter_item(int(c["num"]), int(c.get("chars") or 0))
             for c in chapters]
    return {
        "schema_version": SCHEMA_VERSION,
        "plan_id": "plan-%s" % source_hash(text)[:12],
        "revision": 1,
        "status": "ready",
        "planning_method": "chapter_direct",
        "source_hash": source_hash(text),
        "chapters": items,
    }


def build_chapter_plan(text: str, model_output: dict, *,
                       existing_plan: dict | None = None,
                       append_only: bool = False) -> dict:
    """从「章节要素提取」的结构化模型输出组装可保存的计划。

    ``model_output`` 是 ``{"chapters": [...]}``（或直接的章条目数组），每条
    带 chapter + 要素字段；字数由原文目录折算，模型不报数字。

    ``append_only=True``：追加规划只补新章——``existing_plan`` 的旧章条目
    原样保留，模型结果里 chapter 不在其中覆盖的条目才进入计划；此时
    ``existing_plan`` 必填。``revision`` 在传入 ``existing_plan`` 时递增。

    组装后立即过 ``validate_plan``：通过则 ``status="ready"``，否则保持
    ``draft`` 并把校验结果挂到 ``plan["validation"]`` 供修复轮点名。
    """
    chapters = chapter_index(text)
    if not chapters:
        raise ValueError("原著为空，无法生成章节计划")
    chars_by_num = {int(c["num"]): int(c.get("chars") or 0) for c in chapters}

    if isinstance(model_output, list):
        rows: List[Any] = model_output
    elif isinstance(model_output, dict):
        rows = model_output.get("chapters")
        if rows is None and isinstance(model_output.get("episodes"), list):
            # 兼容读取：旧链路交接键名；不再向外写该键。
            rows = model_output.get("episodes")
    else:
        rows = None
    if not isinstance(rows, list) or not rows:
        raise ValueError("模型章节规划结果缺少 chapters 数组")

    new_items = []
    for idx, row in enumerate(rows, start=1):
        item = _canonical_model_chapter(row, idx)
        item["chars"] = chars_by_num.get(int(item["chapter"]), 0)
        new_items.append(item)

    kept: List[Dict[str, Any]] = []
    if append_only:
        if not isinstance(existing_plan, dict) or not existing_plan:
            raise ValueError("追加规划缺少已有章节计划")
        old_rows = existing_plan.get("chapters")
        if not isinstance(old_rows, list):
            raise ValueError("已有章节计划缺少 chapters 数组")
        covered = {int(item["chapter"]) for item in new_items}
        for row in old_rows:
            if not isinstance(row, dict):
                continue
            ch_num = _positive_int(row.get("chapter"))
            if ch_num is None or ch_num in covered:
                continue
            kept.append(dict(row))

    items = sorted(kept + new_items, key=lambda row: int(row["chapter"]))
    revision = 1
    if isinstance(existing_plan, dict) and existing_plan:
        try:
            revision = int(existing_plan.get("revision") or 0) + 1
        except (TypeError, ValueError):
            revision = 1

    plan: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "plan_id": "plan-%s" % source_hash(text)[:12],
        "revision": revision,
        "status": "draft",
        "planning_method": "chapter_direct",
        "source_hash": source_hash(text),
        "chapters": items,
    }
    validation = validate_plan(plan, text)
    if validation["errors"]:
        plan["warnings"] = ["模型章节规划未通过硬校验，需修订后再生成剧本"]
        plan["validation"] = validation
    else:
        plan["status"] = "ready"
        plan["warnings"] = list(validation.get("warnings") or [])
    return plan


def validate_plan(plan: dict, text: str) -> dict:
    """确定性计划硬门：返回 ``{"ok": bool, "errors": [str], "warnings": [str]}``。

    校验范围（契约 C-CHAPTER-PLAN@1，只有三条）：
      1. 章覆盖全文：原文目录里的每章都有对应条目，且计划不引用不存在的章；
         章号按 1..N 连续、chapter_id 与章号一致（编号恒等式）。
      2. source_hash 一致：原文变化 → 计划过期。
      3. state_changes 完整：清单存在且每条四字段齐全（缺失/残缺判错驱动重跑）。
    容量/失衡/时长交叉/boundaries 等旧口径校验不存在。
    """
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(plan, dict):
        return {"ok": False, "errors": ["章节计划必须是 JSON 对象"], "warnings": []}
    if int(plan.get("schema_version") or 0) != SCHEMA_VERSION:
        errors.append("章节计划 schema_version 必须为 %d" % SCHEMA_VERSION)
    chapters = plan.get("chapters")
    if not isinstance(chapters, list) or not chapters:
        errors.append("至少需要一个章节条目")
        return {"ok": False, "errors": errors, "warnings": warnings}

    seen = set()
    for index, item in enumerate(chapters, start=1):
        if not isinstance(item, dict):
            errors.append("第 %d 个章节条目不是对象" % index)
            continue
        ch_num = _positive_int(item.get("chapter"))
        if ch_num is None or ch_num in seen:
            errors.append("章号无效或重复：%s" % item.get("chapter"))
        if ch_num is not None and ch_num != index:
            errors.append("章号必须按顺序连续：第 %d 个条目应为第 %d 章" % (index, index))
        if ch_num is not None:
            seen.add(ch_num)
        chapter_id = str(item.get("chapter_id") or "").strip()
        expected_id = "CH-%03d" % (ch_num or index)
        if chapter_id != expected_id:
            errors.append("第 %d 章 chapter_id 必须为 %s" % (ch_num or index, expected_id))
        if not any(str(item.get(key) or "").strip() for key in CHAPTER_ELEMENT_FIELDS):
            warnings.append("第 %d 章要素字段为空" % (ch_num or index))
        if not normalize_state_changes(item.get("state_changes")):
            errors.append("第 %d 章没有列出「不可逆状态变化」清单（state_changes）"
                          % (ch_num or index))

    if sorted(seen) != list(range(1, len(chapters) + 1)):
        errors.append("章号必须从 1 开始连续")

    if text:
        if str(plan.get("source_hash") or "") != source_hash(text):
            errors.append("原著已变化，当前章节计划已过期，请重新生成")
        actual = {int(c["num"]): c for c in chapter_index(text)}
        missing = sorted(set(actual) - seen)
        if missing:
            errors.append("章节计划缺少原著章节：%s"
                          % ", ".join("第 %d 章" % n for n in missing))
        extra = sorted(n for n in seen if n not in actual)
        if extra:
            errors.append("章节计划引用了不存在的原著章节：%s"
                          % ", ".join("第 %d 章" % n for n in extra))

    changes = plan_state_changes(plan)
    if not changes:
        errors.append(MISSING_STATE_CHANGES)
    else:
        for position, entry in enumerate(changes, start=1):
            for field in STATE_CHANGE_FIELDS:
                if field == "ordinal":
                    ok = _positive_int(entry.get(field)) is not None
                else:
                    ok = bool(str(entry.get(field) or "").strip())
                if not ok:
                    errors.append(
                        "state_changes 第 %d 条缺少 %s（每条都要有 ordinal/change/evidence/hook）"
                        % (position, field))

    return {"ok": not errors, "errors": errors, "warnings": warnings}


def migrate_legacy_plan(plan: dict, source_text: str) -> dict:
    """旧 ep 结构计划 → C-STORE@1 的 chapters 结构。

    归组规则：章号优先取条目的 ``chapter`` 字段（无 source_spans 的旧计划
    就靠它归组），否则取 ``source_spans`` 首个区间的章号；同章多条旧条目取
    **最小条目号（ep）** 条目的要素。``chapter_id`` 一律按章号重排为 CH-%03d。

    ``source_text`` 非空时以原文章节目录为准生成全部章条目（chars 用原文
    字数，有旧要素的填、没有的留空）；为空时（如迁移时读不到原著）只按旧
    条目归组生成条目，chars=0 且要素字段留空。``status`` 统一为 ready
    （旧 locked/approved 的原文留在归档里可追溯）。已是新结构的输入直接
    原样返回（幂等）。
    """
    legacy = plan if isinstance(plan, dict) else {}
    if int(legacy.get("schema_version") or 0) >= SCHEMA_VERSION:
        return legacy

    grouped: Dict[int, tuple] = {}
    for row in legacy.get("episodes") or []:
        if not isinstance(row, dict):
            continue
        ch_num = _positive_int(row.get("chapter"))
        if ch_num is None:
            for span in row.get("source_spans") or []:
                if isinstance(span, dict):
                    ch_num = _positive_int(span.get("chapter"))
                    if ch_num is not None:
                        break
        if ch_num is None:
            continue  # 无法归属章号：不虚构，跳过
        try:
            ep_num = int(row.get("ep") or 0)
        except (TypeError, ValueError):
            ep_num = 0
        current = grouped.get(ch_num)
        if current is None or ep_num < current[0]:
            grouped[ch_num] = (ep_num, row)

    text = str(source_text or "")
    src_rows = chapter_index(text) if text.strip() else []
    items: List[Dict[str, Any]] = []
    if src_rows:
        for src in src_rows:
            ch_num = int(src["num"])
            item = _blank_chapter_item(ch_num, int(src.get("chars") or 0))
            source_title = str(src.get("title") or "").strip()
            item["title"] = source_title
            found = grouped.pop(ch_num, None)
            if found is not None:
                _copy_elements(found[1], item, source_title)
            items.append(item)
        # 剩余归组条目指向原文不存在的章号：以原文目录为准，丢弃。
    else:
        for ch_num in sorted(grouped):
            items.append(_blank_chapter_item(ch_num, 0))

    return {
        "schema_version": SCHEMA_VERSION,
        "plan_id": "plan-%s" % source_hash(text)[:12],
        "revision": 1,
        "status": "ready",
        "planning_method": "chapter_direct",
        "source_hash": source_hash(text),
        "chapters": items,
    }