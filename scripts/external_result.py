#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：库文件，判据由 tests/test_external_result_io.py 与 studio_server.py --self-test 覆盖
"""external_result.py — 外部模型结果的宽松解析与导入台账。

只做三件事，不调模型、不写业务文件：
1. 宽松解析：剥 Markdown 代码围栏、容忍尾逗号与首尾空白，失败时给出行号/列号/片段；
2. 资产行归一：把外部的 JSONL（或整段三清单对象）拆成可并入清单的行；
3. 来源台账：把「这份产物是导进来的」记到 `<项目>/.external_imports.jsonl`。

全部使用标准库。解析失败只影响坏的那一行/那一条，不推翻已经解析成功的部分。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

LEDGER_FILENAME = ".external_imports.jsonl"

# 整行围栏：``` / ```json / ```JSON / ``` json（允许前后空白）
_FENCE_RE = re.compile(r"^\s*```[A-Za-z0-9_+-]*\s*$")
_KIND_BY_PREFIX = {"CHR": "character", "SCN": "scene", "PRP": "prop", "GRP": "group"}
_GROUP_KEY = {"character": "characters", "scene": "scenes", "prop": "props"}
_KIND_OF_GROUP = {v: k for k, v in _GROUP_KEY.items()}
_ASSET_GROUPS = ("characters", "scenes", "props")


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def input_sha256(raw: str) -> str:
    """原始输入（粘贴文本）的指纹：用来事后核对「导入的到底是哪一份」。"""
    return hashlib.sha256(str(raw or "").encode("utf-8")).hexdigest()


# ─────────────── 宽松解析 ───────────────
def _strip_fences(raw: str) -> Tuple[str, int, List[int]]:
    """剥围栏 → (正文, 剥掉的行数, 被剥掉的原始行号)。"""
    text = str(raw or "").lstrip("\ufeff")
    lines = text.splitlines()
    fence_lines: List[int] = []
    for index, line in enumerate(lines):
        if _FENCE_RE.match(line):
            lines[index] = ""
            fence_lines.append(index + 1)
    return "\n".join(lines), len(fence_lines), fence_lines


def strip_fences(raw: str) -> Tuple[str, int]:
    """剥掉 Markdown 代码围栏，返回 (正文, 剥掉的行数)。

    围栏行**置空**而不是删除：原始行号必须保持可复现，否则错误定位会漂。
    """
    body, removed, _lines = _strip_fences(raw)
    return body, removed


def strip_trailing_commas(text: str) -> Tuple[str, int]:
    """删除 `}` / `]` 前以及行尾的逗号（只在字符串外动手）；返回 (新文本, 删除个数)。

    行尾逗号是从 JSON 数组里复制单条时常带的（`{...},`），JSONL 没有分隔符语义，
    删掉不影响任何一条合法数据。
    """
    source = str(text or "")
    out: List[str] = []
    in_string = False
    escaped = False
    removed = 0
    index = 0
    while index < len(source):
        char = source[index]
        if in_string:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            out.append(char)
            index += 1
            continue
        if char == ",":
            look = index + 1
            while look < len(source) and source[look] in " \t\r\n":
                look += 1
            if look >= len(source) or source[look] in "}]":
                removed += 1
                index += 1
                continue
        out.append(char)
        index += 1
    return "".join(out), removed


def _snippet(text: str, line_no: int, column: int, span: int = 40) -> str:
    lines = str(text or "").splitlines()
    if line_no < 1 or line_no > len(lines):
        return ""
    line = lines[line_no - 1].strip()
    if not line:
        return ""
    if len(line) <= span * 2:
        return line
    position = max(0, min(len(line), int(column or 1) - 1))
    start = max(0, position - span)
    end = min(len(line), position + span)
    return ("…" if start else "") + line[start:end] + ("…" if end < len(line) else "")


def _json_error(text: str, line_no: int, error: BaseException,
                comma_attempted: bool, snippet_line: int = 0) -> Dict[str, Any]:
    """`text` 是多行原文时按 `line_no` 取片段；JSONL 单行时传 `snippet_line=1`。"""
    column = int(getattr(error, "colno", 1) or 1)
    message = str(getattr(error, "msg", "") or error)[:120]
    where = "第 %d 行第 %d 列" % (line_no, column)
    detail = "%s：%s" % (where, message)
    if comma_attempted:
        detail += "（已尝试忽略尾逗号）"
    return {"line": line_no, "column": column, "error": detail,
            "snippet": _snippet(text, snippet_line or line_no, column)}


def parse_jsonl_loose(raw: str) -> Dict[str, Any]:
    """逐行解析 JSONL；坏行只报自己，前面的好行照常返回。

    返回 `{"rows", "errors", "meta"}`：
    - `rows` 每行多一个 `_line`（原始行号，从 1 起）；
    - `errors` 形如 `{"line": 4, "column": 12, "error": "...", "snippet": "..."}`；
    - `meta` 记录剥了几行围栏、修了几个尾逗号、跳了几行空行。
    """
    body, fences, fence_lines = _strip_fences(raw)
    fence_set = set(fence_lines)
    rows: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    blank = 0
    comma_fixed = 0
    total = 0
    for line_no, line in enumerate(body.splitlines(), 1):
        total += 1
        text = line.strip()
        if not text:
            # 围栏行被置空是为了保住原始行号；它不是用户写的空行，不计数。
            if line_no not in fence_set:
                blank += 1
            continue
        value: Any
        try:
            value = json.loads(text)
        except json.JSONDecodeError as exc:
            repaired, removed = strip_trailing_commas(text)
            if removed:
                try:
                    value = json.loads(repaired)
                    comma_fixed += removed
                except json.JSONDecodeError as exc2:
                    errors.append(_json_error(text, line_no, exc2, True, snippet_line=1))
                    continue
            else:
                errors.append(_json_error(text, line_no, exc, False, snippet_line=1))
                continue
        except (TypeError, ValueError) as exc:
            errors.append({"line": line_no, "column": 1,
                           "error": "第 %d 行不是合法 JSON：%s" % (line_no, str(exc)[:100]),
                           "snippet": text[:80]})
            continue
        if not isinstance(value, dict):
            errors.append({"line": line_no, "column": 1,
                           "error": "第 %d 行不是 JSON 对象（读到 %s）"
                                    % (line_no, type(value).__name__),
                           "snippet": text[:80]})
            continue
        row = dict(value)
        row["_line"] = line_no
        rows.append(row)
    return {"rows": rows, "errors": errors,
            "meta": {"format": "jsonl", "total_lines": total, "blank_lines": blank,
                     "fences_removed": fences,
                     "trailing_commas_removed": comma_fixed, "parsed": len(rows)}}


def parse_json_object_loose(raw: str) -> Dict[str, Any]:
    """整段解析一个 JSON 对象（分集计划用）；失败时给出行号/列号/片段。"""
    body, fences = strip_fences(raw)
    text = body.strip()
    meta = {"format": "json", "fences_removed": fences,
            "trailing_commas_removed": 0, "chars": len(text)}
    if not text:
        return {"value": None, "error": {"line": 1, "column": 1,
                                         "error": "输入为空：没有可解析的 JSON",
                                         "snippet": ""}, "meta": meta}
    value: Any
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        repaired, removed = strip_trailing_commas(text)
        if removed:
            try:
                value = json.loads(repaired)
                meta["trailing_commas_removed"] = removed
            except json.JSONDecodeError as exc2:
                return {"value": None,
                        "error": _json_error(text, int(getattr(exc2, "lineno", 1) or 1),
                                             exc2, True), "meta": meta}
        else:
            return {"value": None,
                    "error": _json_error(text, int(getattr(exc, "lineno", 1) or 1),
                                         exc, False), "meta": meta}
    except (TypeError, ValueError) as exc:
        return {"value": None, "error": {"line": 1, "column": 1,
                                         "error": "不是合法 JSON：%s" % str(exc)[:100],
                                         "snippet": text[:80]}, "meta": meta}
    if not isinstance(value, dict):
        return {"value": None, "error": {"line": 1, "column": 1,
                                         "error": "顶层不是 JSON 对象（读到 %s）"
                                                  % type(value).__name__,
                                         "snippet": text[:80]}, "meta": meta}
    return {"value": value, "error": None, "meta": meta}


# ─────────────── 资产行归一 ───────────────
def _as_aliases(value: Any) -> List[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _flatten_asset_object(obj: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """`{characters:[...], scenes:[...], props:[...]}` → 带定位的扁平行。"""
    rows: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    for key in _ASSET_GROUPS:
        entries = obj.get(key)
        if entries is None:
            continue
        if not isinstance(entries, list):
            errors.append({"line": 0, "error": "%s 不是数组" % key, "snippet": ""})
            continue
        for index, entry in enumerate(entries, 1):
            where = "%s 第 %d 条" % (key, index)
            if not isinstance(entry, dict):
                errors.append({"line": 0, "error": "%s 不是 JSON 对象" % where,
                               "snippet": ""})
                continue
            row = dict(entry)
            row["_line"] = 0
            row["_where"] = where
            # 组名本身就是类型：`characters` 里的一条必然是人，不必再让外部重复写 kind。
            row.setdefault("kind", _KIND_OF_GROUP[key])
            rows.append(row)
    return rows, errors


def parse_asset_rows(raw: str) -> Dict[str, Any]:
    """资产清单导入的入口：整段三清单对象或 JSONL 都收。

    - 整段能解析成含 characters/scenes/props 的对象 → 按对象展开；
    - 其余一律按 JSONL 逐行解析（用户约定的主格式）。

    多行 JSONL 的第一行通常也是 `{`，所以这里**只有整段解析成功且确实是三清单对象**
    才走对象分支；整段解析失败一律退回逐行解析，避免把一份好的 JSONL 误判成坏 JSON。
    """
    body, _fences = strip_fences(raw)
    if body.strip().startswith("{"):
        parsed = parse_json_object_loose(raw)
        value = parsed.get("value")
        if isinstance(value, dict) and any(key in value for key in _ASSET_GROUPS):
            rows, errors = _flatten_asset_object(value)
            meta = dict(parsed.get("meta") or {})
            meta.update({"format": "object", "parsed": len(rows)})
            meta.setdefault("blank_lines", 0)
            return {"rows": rows, "errors": errors, "meta": meta}
    return parse_jsonl_loose(raw)


def group_asset_rows(rows: List[Dict[str, Any]]) -> Tuple[Dict[str, List[Dict[str, Any]]],
                                                          List[Dict[str, Any]]]:
    """资产行 → `{characters, scenes, props}`；结构不合法的行逐条报出。

    必填只有 `name` 与 `kind`（kind 可由 CHR/SCN/PRP 图号前缀推断）。
    描述类字段允许为空——那是内容缺失，不是格式错误。
    """
    grouped: Dict[str, List[Dict[str, Any]]] = {key: [] for key in _ASSET_GROUPS}
    errors: List[Dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            errors.append({"line": 0, "error": "资产行不是 JSON 对象", "snippet": ""})
            continue
        line = int(row.get("_line") or 0)
        where = str(row.get("_where") or ("第 %d 行" % line if line else "资产行"))
        code = str(row.get("code") or "").strip().upper()
        name = str(row.get("name") or "").strip()
        kind = str(row.get("kind") or "").strip().lower()
        if not kind and code:
            kind = _KIND_BY_PREFIX.get(code.split("-", 1)[0], "")
        if not name:
            errors.append({"line": line, "error": "%s：缺少 name" % where,
                           "snippet": ""})
            continue
        if not kind:
            errors.append({"line": line,
                           "error": "%s：缺少 kind（取值为 character/scene/prop，"
                                    "或提供 CHR/SCN/PRP 图号）" % where,
                           "snippet": name[:80]})
            continue
        if kind == "group":
            errors.append({"line": line,
                           "error": "%s：群像（kind=group）暂不支持从外部导入资产清单" % where,
                           "snippet": name[:80]})
            continue
        if kind not in _GROUP_KEY:
            errors.append({"line": line,
                           "error": "%s：kind 必须是 character/scene/prop 之一（读到 %r）"
                                    % (where, kind),
                           "snippet": name[:80]})
            continue
        entry: Dict[str, Any] = {"name": name}
        if kind == "character":
            entry.update({
                "role_tag": str(row.get("role_tag") or ""),
                "appearance": str(row.get("appearance") or row.get("description") or ""),
                "aliases": _as_aliases(row.get("aliases")),
            })
        elif kind == "scene":
            entry.update({
                "lighting": str(row.get("lighting") or ""),
                "mood": str(row.get("mood") or ""),
            })
        else:
            entry.update({"material": str(row.get("material") or "")})
        grouped[_GROUP_KEY[kind]].append(entry)
    return grouped, errors


# ─────────────── 来源台账 ───────────────
def ledger_path(project: str) -> str:
    return os.path.join(str(project or ""), LEDGER_FILENAME)


def record_import(project: str, stage: str, raw: str, summary: Optional[Dict[str, Any]] = None
                  ) -> Dict[str, Any]:
    """把一次外部导入追加到项目台账；返回写入的记录。"""
    record = {
        "at": _now_iso(),
        "stage": str(stage or ""),
        "sha256": input_sha256(raw),
        "chars": len(str(raw or "")),
        "summary": summary or {},
    }
    path = ledger_path(project)
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def read_imports(project: str, limit: int = 50) -> List[Dict[str, Any]]:
    """读最近的导入台账（坏行跳过）；文件不存在返回空列表。"""
    path = ledger_path(project)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
    except (OSError, UnicodeDecodeError):
        return []
    out: List[Dict[str, Any]] = []
    for line in lines[-max(1, int(limit)):]:
        text = line.strip()
        if not text:
            continue
        try:
            value = json.loads(text)
        except (ValueError, TypeError):
            continue
        if isinstance(value, dict):
            out.append(value)
    return out
