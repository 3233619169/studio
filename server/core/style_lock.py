# -*- coding: utf-8 -*-
"""server/core/style_lock.py — 画风锁（03-画风锁.md）的唯一读写口。

锁是画风真源（前端口径：卡确认是唯一落笔入口），但历史上有过三个各写各的写方
（/api/style/set、script.py 初始化、skill 流程）和一个读不回自己格式的读方
（storyboard_compiler.read_style_line）。本模块把「写出什么、读回什么」收成单一
契约，所有写方与读方都走这里：

1. parse_lock：解析既有锁 → 结构化画风（codes 为准，句子从 style-cards 表重导出；
   与旧巨石 locked_style_of 同契约）。「待填」半成品 = 锁未成立（None, ""），
   字段写坏（卡号/配对非法）= 如实报错，不静默。
2. lock_text / EMPTY_LOCK_TEXT：唯一的两份文件正文模板——完整锁与「待填」骨架。
   骨架让 check_delivery 既有门（STYLE 块待填 → FAIL）自然拦住未锁状态，不加新门。
3. write_lock：原子落盘（tmp + os.replace，统一 \\n 行尾——行尾漂移会被
   drama_core 的 stale 判定误伤）。
4. read_style_block：STYLE 块正文提取（缺失/待填返回空串），供编译器按
   「锁 STYLE 块 > 真源 style_en > 通用兜底」取句。

句子纪律（style-lock §六）：资产图画风句只服务白底图，STYLE 块只服务 H3 镜头，
两段不互相复制；正文格式与 check_delivery / build_assets / asset_prompt 的既有
解析口径兼容（影像基底/画风卡行 + 两个 fenced 块）。
"""

from __future__ import annotations

import os
import re
import sys
from typing import Any, Dict, Optional, Tuple

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(_ROOT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "scripts"))

import style_cards  # noqa: E402  scripts/ 唯一卡表解析器

LOCK_FILE = "03-画风锁.md"
TODO_FILL = "待填"

# 与 check_delivery 同口径的宽容标题/围栏：标题写法与加粗独立行都认
STYLE_HEADING_RE = re.compile(r"(?m)^[ \t]*(?:[-*+>][ \t]*)?#{1,6}[ \t]*[^\n]*STYLE[^\n]*$", re.I)
ASSET_HEAD_RE = re.compile(
    r"(?m)^[ \t]*(?:[-*+>][ \t]*)?(?:#{1,6}[ \t]*[^\n]*资产图画风句"
    r"|\*\*[^\n]*资产图画风句[^\n]*\*\*)[^\n]*$")
FENCE_RE = re.compile(r"```[^\n]*\n(.*?)```", re.S)

BASE_LINE_RE = re.compile(r"(?m)^\s*(?:-\s*)?影像基底\s*[:：]\s*(.+?)\s*$")
CARD_LINE_RE = re.compile(r"(?m)^\s*(?:-\s*)?画风卡\s*[:：]\s*(.+?)\s*$")


# ---------------------------------------------------------------- 解析（纯只读，永不写盘）

def _fenced_after(text: str, heading: re.Pattern) -> str:
    """标题之后的第一个 fenced 块正文；没有标题就取第一个 fenced 块。

    取最后一个会把「反面示例/待填示例」误当正式块（check_delivery 同款纪律）。
    """
    m = heading.search(text)
    scoped = text[m.end():] if m else text
    fm = FENCE_RE.search(scoped)
    return fm.group(1).strip() if fm else ""


def _strip_field(value: str) -> str:
    return value.strip().strip("*").strip()


def resolve_style_checked(
    base: str, card_code: str, group_code: str
) -> Tuple[Optional[Dict[str, Any]], str]:
    """style_cards.resolve_style 的报错包装：非法配对给中文原因，不抛异常。"""
    try:
        return style_cards.resolve_style(base, card_code, group_code), ""
    except ValueError as e:
        return None, "画风锁配置无效：%s" % e


def resolve_style_for_set(
    style_base: str, style_card: Optional[str], style_group: str
) -> Tuple[Optional[Dict[str, Any]], str]:
    """确认卡请求 → 校验后的结构化画风。

    卡号（K0x）优先；兼容只带基底的旧请求——卡表保证基底↔卡唯一映射，
    推不出卡（基底不在四选一）如实报错，绝不猜。
    """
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
    """解析画风锁 → (结构化画风, 错误说明)。

    - 文件不存在 / 「待填」骨架 / 缺影像基底或画风卡行 / 两大画风段还没填
      → (None, "")：锁从未成立，不算损坏；
    - 卡号/参数组/基底配对非法 → (None, "画风锁配置无效：…")：如实报错。
    """
    path = os.path.join(project_dir, LOCK_FILE)
    if not os.path.isfile(path):
        return None, ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except Exception as e:  # noqa: BLE001 — 读取失败按损坏如实上报
        return None, "画风锁读取失败：%s" % e

    base_m = BASE_LINE_RE.search(text)
    card_m = CARD_LINE_RE.search(text)
    if not base_m or not card_m:
        return None, ""
    base = _strip_field(base_m.group(1))
    card_value = _strip_field(card_m.group(1))
    # 「待填」骨架 / 缺行：锁从未成立，不算损坏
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
        # 只写卡号没写参数组：落回该卡基线组（与 build_assets._locked_asset_prompts 同口径）
        baseline = next(
            (g for g in style_cards.style_model()["groups"]
             if g["card"] == card_code and g["baseline"]), None)
        if not baseline:
            return None, "画风锁配置无效：%s 没有基线参数组" % card_code
        group_code = baseline["code"]

    style, err = resolve_style_checked(base, card_code, group_code)
    if err:
        return None, err

    # 两大画风段必须已填：有 codes 但句子还没落（或还是「待填」），锁只成立了一半
    asset_block = _fenced_after(text, ASSET_HEAD_RE)
    style_block = _fenced_after(text, STYLE_HEADING_RE)
    if not asset_block or TODO_FILL in asset_block:
        return None, ""
    if not style_block or TODO_FILL in style_block:
        return None, ""

    return style, ""


# ---------------------------------------------------------------- 文件正文模板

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
    """结构化画风 → 完整锁文件正文。

    画风卡行逐字用 resolve_style 的 label（K0x + 原型名 + 参数组），这是
    check_delivery「基底/卡配对 + 原型名」判定的合法写法；两大画风段取
    卡+参数组合并后的句子（资产句 = character 白底句，STYLE 块 = H3 段首句）。
    """
    asset_sentence = (style.get("asset_prompts") or {}).get("character") or style.get("asset_sentence") or TODO_FILL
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
    """原子落盘完整画风锁，返回文件路径。唯一写入口（写方不得自带格式）。"""
    path = os.path.join(project_dir, LOCK_FILE)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(lock_text(style))
    os.replace(tmp_path, path)
    return path


# ---------------------------------------------------------------- 编译器取句

def read_style_block(project_dir: str) -> str:
    """锁里已填的 STYLE 块正文；缺失/待填返回空串（兜底句由调用方按优先级取）。"""
    path = os.path.join(project_dir, LOCK_FILE)
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except Exception:  # noqa: BLE001 — 编译链对读不动的锁按没有 STYLE 块走
        return ""
    block = _fenced_after(text, STYLE_HEADING_RE)
    if not block or TODO_FILL in block:
        return ""
    return block
