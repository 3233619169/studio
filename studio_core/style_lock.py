# -*- coding: utf-8 -*-
"""studio_core/style_lock.py — 画风锁（03-画风锁.md）的唯一读写口。"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, Optional, Tuple

from studio_core import style_cards

LOCK_FILE = "03-画风锁.md"
TODO_FILL = "待填"

STYLE_HEADING_RE = re.compile(r"(?m)^[ \t]*(?:[-*+>][ \t]*)?#{1,6}[ \t]*[^\n]*STYLE[^\n]*$", re.I)
ASSET_HEAD_RE = re.compile(
    r"(?m)^[ \t]*(?:[-*+>][ \t]*)?(?:#{1,6}[ \t]*[^\n]*资产图画风句"
    r"|\*\*[^\n]*资产图画风句[^\n]*\*\*)[^\n]*$"
)
FENCE_RE = re.compile(r"```[^\n]*\n(.*?)```", re.S)

BASE_LINE_RE = re.compile(r"(?m)^\s*(?:-\s*)?影像基底\s*[:：]\s*(.+?)\s*$")
CARD_LINE_RE = re.compile(r"(?m)^\s*(?:-\s*)?画风卡\s*[:：]\s*(.+?)\s*$")


def _fenced_after(text: str, heading: re.Pattern) -> str:
    m = heading.search(text)
    scoped = text[m.end():] if m else text
    fm = FENCE_RE.search(scoped)
    return fm.group(1).strip() if fm else ""


def _strip_field(value: str) -> str:
    return value.strip().strip("*").strip()


def resolve_style_checked(
    base: str, card_code: str, group_code: str
) -> Tuple[Optional[Dict[str, Any]], str]:
    try:
        return style_cards.resolve_style(base, card_code, group_code), ""
    except ValueError as e:
        return None, "画风锁配置无效：%s" % e


def resolve_style_for_set(
    style_base: str, style_card: Optional[str], style_group: str
) -> Tuple[Optional[Dict[str, Any]], str]:
    base = (style_base or "").strip()
    group = (style_group or "").strip()
    card = (style_card or "").strip().upper()
    if not base or not group:
        return None, "画风配置无效：影像基底与参数组都要有"
    if card:
        if not re.fullmatch(r"K\d{2}", card):
            return None, "画风配置无效：卡号必须是 K0x（读到「%s」）" % style_card
        return resolve_style_checked(base, card, group)
    base_to_card = style_cards.style_model()["base_to_card"]
    card_code = base_to_card.get(base)
    if not card_code:
        return None, "画风配置无效：基底「%s」没有对应的画风卡" % base
    return resolve_style_checked(base, card_code, group)


def parse_lock(project_dir: str) -> Tuple[Optional[Dict[str, Any]], str]:
    path = os.path.join(project_dir, LOCK_FILE)
    if not os.path.isfile(path):
        return None, ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except Exception as e:
        return None, "画风锁读取失败：%s" % e

    base_m = BASE_LINE_RE.search(text)
    card_m = CARD_LINE_RE.search(text)
    if not base_m or not card_m:
        return None, ""
    base = _strip_field(base_m.group(1))
    card_value = _strip_field(card_m.group(1))
    if not base or TODO_FILL in base or not card_value or TODO_FILL in card_value:
        return None, ""

    card_m_code = re.search(r"K\d{2}", card_value)
    if not card_m_code:
        return None, "画风锁配置无效：画风卡行缺少 K0x 卡号（读到「%s」）" % card_value[:40]
    card_code = card_m_code.group(0)

    group_code = ""
    group_m = re.search(r"P\d{2}", card_value)
    if group_m:
        group_code = group_m.group(0)
    else:
        baseline = next(
            (
                g
                for g in style_cards.style_model()["groups"]
                if g["card"] == card_code and g["baseline"]
            ),
            None,
        )
        if not baseline:
            return None, "画风锁配置无效：%s 没有基线参数组" % card_code
        group_code = baseline["code"]

    style, err = resolve_style_checked(base, card_code, group_code)
    if err:
        return None, err

    asset_block = _fenced_after(text, ASSET_HEAD_RE)
    style_block = _fenced_after(text, STYLE_HEADING_RE)
    if not asset_block or TODO_FILL in asset_block:
        return None, ""
    if not style_block or TODO_FILL in style_block:
        return None, ""

    return style, ""


EMPTY_LOCK_TEXT = (
    "# 画风锁\n"
    "\n"
    "影像基底：%s\n"
    "\n"
    "画风卡：%s\n"
    "\n"
    "## 资产图画风句\n"
    "\n"
    "```text\n"
    "%s\n"
    "```\n"
    "\n"
    "## STYLE 块\n"
    "\n"
    "```text\n"
    "%s\n"
    "```\n"
) % (TODO_FILL, TODO_FILL, TODO_FILL, TODO_FILL)


def lock_text(style: Dict[str, Any]) -> str:
    asset_sentence = (
        (style.get("asset_prompts") or {}).get("character")
        or style.get("asset_sentence")
        or TODO_FILL
    )
    style_en = style.get("h3_opening") or TODO_FILL
    return (
        "# 画风锁\n"
        "\n"
        "影像基底：%s\n"
        "\n"
        "画风卡：%s\n"
        "\n"
        "## 资产图画风句（中文角色风格基线；场景和道具按资产类型生成）\n"
        "\n"
        "```text\n"
        "%s\n"
        "```\n"
        "\n"
        "## STYLE 块\n"
        "\n"
        "```text\n"
        "%s\n"
        "```\n"
    ) % (style["base"], style["label"], asset_sentence, style_en)


def write_lock(project_dir: str, style: Dict[str, Any]) -> str:
    path = os.path.join(project_dir, LOCK_FILE)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(lock_text(style))
    os.replace(tmp_path, path)
    return path


def read_style_block(project_dir: str) -> str:
    path = os.path.join(project_dir, LOCK_FILE)
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except Exception:
        return ""
    block = _fenced_after(text, STYLE_HEADING_RE)
    if not block or TODO_FILL in block:
        return ""
    return block
