#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""asset_codes.py — 资产图号与身份/造型 ID 的唯一文法实现（叶子模块，仅依赖标准库）。"""

from __future__ import annotations

import re
from typing import Iterable, NamedTuple, Optional

BASE_RE = re.compile(r"^(CHR|SCN|PRP|GRP|VOICE|COS)-\d{3}$")
LOOK_RE = re.compile(r"^(?P<base>(CHR|SCN|PRP|GRP|VOICE|COS)-\d{3})(?:-(?P<v>[OSDF])(?P<n>\d{1,2}))?$")
UID_RE = re.compile(r"^LK-\d{6}$")
ENTITY_ID_RE = re.compile(r"^ENT-(CHR|SCN|PRP|GRP|VOICE|COS)-\d{3}$")
LEGACY_PROP_RE = re.compile(r"^PROP-(\d{3})(?:-(?P<v>[OSDF])(?P<n>\d{1,2}))?$")

# 用于从提示词/分镜文本提取图号，统一替换仓库内各处正则
CODE_SEARCH_RE = re.compile(r"\b(?:CHR|SCN|PRP|PROP|GRP|VOICE|COS)-\d{3}(?:-[OSDF]\d{1,2})?\b")

SUFFIX_TO_VARIANT = {
    "O": "outfit",
    "S": "state",
    "D": "disguise",
    "F": "form",
}
VARIANT_TO_SUFFIX = {v: k for k, v in SUFFIX_TO_VARIANT.items()}
VALID_VARIANTS = frozenset(("base", "outfit", "state", "disguise", "form"))

PREFIX_TO_KIND = {
    "CHR": "character",
    "SCN": "scene",
    "PRP": "prop",
    "GRP": "group",
    "VOICE": "voice",
    "COS": "costume",
}
KIND_TO_PREFIX = {v: k for k, v in PREFIX_TO_KIND.items()}


class InvalidAssetCode(ValueError):
    """资产代码、look_id 或 uid 不符合文法约束（HTTP 422）。"""


class LookIdExhausted(ValueError):
    """同轴造型序号 1..99 已耗尽。"""


class ParsedLookId(NamedTuple):
    """解析后的 look_id 结构。"""

    base_code: str
    variant_type: str
    n: Optional[int]


def _validate_kind_variant(base_code: str, variant_type: str) -> None:
    prefix = base_code.split("-", 1)[0]
    if prefix == "VOICE" and variant_type != "base":
        raise InvalidAssetCode(f"VOICE 资产不允许派生 look: {base_code} ({variant_type})")
    if prefix == "GRP" and variant_type in ("disguise", "form"):
        raise InvalidAssetCode(f"GRP 资产不允许 {variant_type} 类型 look: {base_code}")
    if prefix == "COS" and variant_type in ("outfit", "disguise", "form"):
        raise InvalidAssetCode(f"COS 资产不允许 {variant_type} 类型 look: {base_code}")


def entity_id_for(base_code: str) -> str:
    """base_code → `ENT-<base_code>`；兼容将 `PROP-` 归一为 `PRP-`。"""
    cleaned = str(base_code or "").strip().upper()
    if cleaned.startswith("PROP-"):
        cleaned = "PRP-" + cleaned[5:]
    if not BASE_RE.fullmatch(cleaned):
        raise InvalidAssetCode(f"非法 base_code: {base_code!r}")
    return f"ENT-{cleaned}"


def kind_for_code(code: str) -> str:
    """从 base_code / entity_id / look_id 推导 kind。"""
    cleaned = str(code or "").strip().upper()
    if cleaned.startswith("ENT-"):
        cleaned = cleaned[4:]
    if cleaned.startswith("PROP-"):
        cleaned = "PRP-" + cleaned[5:]
    prefix = cleaned.split("-", 1)[0]
    if prefix not in PREFIX_TO_KIND:
        raise InvalidAssetCode(f"无法识别资产类别: {code!r}")
    return PREFIX_TO_KIND[prefix]


def prefix_for_kind(kind: str) -> str:
    """kind → 三到五字母前缀。"""
    k = str(kind or "").strip().lower()
    if k not in KIND_TO_PREFIX:
        raise InvalidAssetCode(f"未知资产 kind: {kind!r}")
    return KIND_TO_PREFIX[k]


def alloc_uid(seq: int) -> str:
    """next_look_seq → `LK-000001`（全局单调、永不复用）。"""
    if int(seq) < 1 or int(seq) > 999999:
        raise InvalidAssetCode(f"look seq 超界: {seq!r}")
    return f"LK-{int(seq):06d}"


def normalize(raw: str) -> tuple[Optional[str], str, str, Optional[int]]:
    """规范化任意代码输入，返回 `(entity_id_or_none, base_code, variant_type, n)`。

    - 若输入以 `ENT-` 开头（如 `ENT-CHR-001`），`entity_id_or_none` 为 `"ENT-<base_code>"`，不允许带 look 后缀；
    - `PROP-` 前缀自动归一为 `PRP-`；
    - `VOICE` 不允许任何 look 后缀；`GRP` 不允许 `-D`/`-F`；
    - 非法后缀（如 `O1B`、`O100`、`O0`）抛 `InvalidAssetCode`（对应 422）。
    """
    text = str(raw or "").strip().upper()
    if not text:
        raise InvalidAssetCode("资产代码不能为空")

    has_entity_prefix = text.startswith("ENT-")
    code_part = text[4:] if has_entity_prefix else text

    if code_part.startswith("PROP-"):
        code_part = "PRP-" + code_part[5:]

    match = LOOK_RE.fullmatch(code_part)
    if not match:
        raise InvalidAssetCode(f"非法资产代码: {raw!r}")

    base_code = match.group("base")
    v_suffix = match.group("v")
    n_raw = match.group("n")

    if has_entity_prefix and v_suffix is not None:
        raise InvalidAssetCode(f"entity_id 不允许携带 look 后缀: {raw!r}")

    if v_suffix is None:
        variant_type = "base"
        n: Optional[int] = None
    else:
        n = int(n_raw)
        if n < 1 or n > 99:
            raise InvalidAssetCode(f"look 序号必须在 1..99 之间: {raw!r}")
        variant_type = SUFFIX_TO_VARIANT[v_suffix]

    _validate_kind_variant(base_code, variant_type)
    entity_id = f"ENT-{base_code}" if has_entity_prefix else None
    return entity_id, base_code, variant_type, n


def parse_look_id(
    raw: str,
    *,
    expected_variant: Optional[str] = None,
    expected_base: Optional[str] = None,
) -> ParsedLookId:
    """严格解析并校验 `look_id`（不接受 `ENT-` 或未归一 `PROP-`）。"""
    text = str(raw or "").strip().upper()
    match = LOOK_RE.fullmatch(text)
    if not match:
        raise InvalidAssetCode(f"非法 look_id: {raw!r}")

    base_code = match.group("base")
    v_suffix = match.group("v")
    n_raw = match.group("n")

    if v_suffix is None:
        variant_type = "base"
        n: Optional[int] = None
    else:
        if len(n_raw) > 1 and n_raw.startswith("0"):
            raise InvalidAssetCode(f"look_id 序号不允许前导零: {raw!r}")
        n = int(n_raw)
        if n < 1 or n > 99:
            raise InvalidAssetCode(f"look_id 序号必须在 1..99 之间: {raw!r}")
        variant_type = SUFFIX_TO_VARIANT[v_suffix]

    _validate_kind_variant(base_code, variant_type)

    if expected_variant is not None:
        exp_var = str(expected_variant).strip().lower()
        if exp_var not in VALID_VARIANTS:
            raise InvalidAssetCode(f"未知 variant_type: {expected_variant!r}")
        if exp_var == "base" and variant_type != "base":
            raise InvalidAssetCode(f"base 造型只允许 look_id={base_code}，实际 {raw!r}")
        if exp_var != variant_type:
            raise InvalidAssetCode(
                f"look_id 后缀 ({variant_type}) 与 variant_type ({exp_var}) 不一致: {raw!r}"
            )

    if expected_base is not None:
        exp_base = str(expected_base or "").strip().upper()
        if base_code != exp_base:
            raise InvalidAssetCode(f"look_id base段 ({base_code}) 与实体 ({exp_base}) 不一致: {raw!r}")

    return ParsedLookId(base_code=base_code, variant_type=variant_type, n=n)


def alloc_look_id(
    entity: object,
    variant: str,
    existing_ids: Iterable[str],
) -> str:
    """按实体和造型类型在同轴 1..99 寻找下一个未占用的 `look_id`。"""
    if isinstance(entity, str):
        _, base_code, vtype, _ = normalize(entity)
        if vtype != "base":
            raise InvalidAssetCode(f"entity 参数须为 base_code 或 entity_id，实际 {entity!r}")
    elif isinstance(entity, dict):
        base_code = str(entity.get("base_code") or "").strip().upper()
        if not BASE_RE.fullmatch(base_code):
            raise InvalidAssetCode(f"非法 entity base_code: {base_code!r}")
    else:
        base_code = str(getattr(entity, "base_code", "") or "").strip().upper()
        if not BASE_RE.fullmatch(base_code):
            raise InvalidAssetCode(f"非法 entity base_code: {base_code!r}")

    var = str(variant or "").strip().lower()
    if var not in VALID_VARIANTS:
        raise InvalidAssetCode(f"未知 variant_type: {variant!r}")
    _validate_kind_variant(base_code, var)

    existing = {str(x or "").strip().upper() for x in (existing_ids or ())}
    if var == "base":
        if base_code in existing:
            raise LookIdExhausted(f"{base_code} base look_id 已被占用")
        return base_code

    suffix = VARIANT_TO_SUFFIX[var]
    for idx in range(1, 100):
        candidate = f"{base_code}-{suffix}{idx}"
        if candidate not in existing:
            return candidate
    raise LookIdExhausted(f"{base_code} 在 {var} ({suffix}) 轴上的 1..99 序号已耗尽")
