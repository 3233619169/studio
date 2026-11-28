# -*- coding: utf-8 -*-
"""studio_core/asset_wiring.py — 素材接线单与资产提示词块纯解析器。

从原 CLI 装配器 `scripts/build_h3.py` 剥离出的纯只读资产索引逻辑，供 Web 资产路由、
资产补块、分镜编译器与交付检查共同调用，避免业务核心依赖 CLI 骨架生成器。
"""

from __future__ import annotations

import os
import re

from studio_core.drama_format import (
    ASSET_BLOCK_RE,
    ASSET_FILE_KIND,
    LOCK_FIELDS,
    LOCK_HEADING_RE,
    image_kind_from_code,
    lock_field_of_word,
    norm_name,
    read,
)

CODE_RE = re.compile(r"^[A-Z]{2,4}-\d+(?:[-·]S\d+)?$")
IMG_ORDER_RE = re.compile(r"^\|\s*Image\s*\d+\s*\|\s*([A-Z]{2,4}-\d+(?:[-·]S\d+)?)\s*\|\s*([^|]+?)\s*\|")
LEDGER_RE = re.compile(r"^\|\s*([A-Z]{2,4}-\d+(?:[-·]S\d+)?)\s*\|\s*([^|]+?)\s*\|")
LOCK_HEADING = ASSET_BLOCK_RE
LOCK_BODY = LOCK_HEADING_RE

GROUP_KEY_PREFIX = "群像:"
GROUP_BODY_EN = "a uniform group whose members share one costume and no individual facial features"
GROUP_HEADCOUNT_RE = re.compile(r"(\d+)\s*(?:[~～]|[-–—]|至)\s*\d+\s*人")
GROUP_HEADCOUNT_FALLBACK = 3


def group_key(name):
    """群像条目的 dict 键（独立命名空间，绝不与同名角色/场景/道具互相覆盖）。"""
    return GROUP_KEY_PREFIX + norm_name(name)


def _registry(project):
    """registry v2 存在且有 identity 时返回它；否则 None（旧项目走 MD 回退）。

    该回退只服务 init / migrate 等一次性读取，门禁运行路径不经过这里。
    """
    from studio_core import asset_store

    try:
        reg = asset_store.load_registry(project, strict=False)
    except Exception:
        return None
    return reg if getattr(reg, "identities", None) else None


def _registry_assets(project):
    reg = _registry(project)
    if reg is None:
        return None
    out = {}
    for ident in reg.identities.values():
        if ident.status in ("merged", "retired") or ident.kind == "voice":
            continue
        key = group_key(ident.canonical_name) if ident.kind == "group" else norm_name(ident.canonical_name)
        entry = {"kind": "person" if ident.kind == "character" else ident.kind,
                 **dict.fromkeys(LOCK_FIELDS, "")}
        locks = ident.prompt_locks
        if locks is not None:
            entry["lock"] = (locks.face or locks.outfit_form or "").strip()
            entry["short"] = (locks.silhouette or "").strip()
            entry["voice_en"] = (locks.voice or "").strip()
            entry["space_en"] = (
                (locks.outfit_form or "").strip()
                if ident.kind in ("scene", "prop", "group")
                else ""
            )
        out[key] = entry
    return out


def asset_entry(assets, name, code=""):
    """按图号类别取资产条目：群像走独立命名空间，其余保持原键。"""
    if image_kind_from_code(code) == "group":
        return assets.get(group_key(name)) or {}
    return assets.get(name) or {}


def group_headcount(assets, name, code=""):
    """群像主体 → 在场人数下限；取不到人数带按 3 兜底。"""
    raw = (asset_entry(assets, name, code) or {}).get("headcount", "")
    m = GROUP_HEADCOUNT_RE.search(raw or "")
    return int(m.group(1)) if m else GROUP_HEADCOUNT_FALLBACK


def parse_assets(project):
    """assets/*.md → {规范名: {kind, lock, short, voice_en, space_en}}。

    registry v2 存在时直接从 identities / prompt_locks 取；仅旧项目（无 registry）
    回退读 MD，供 init / migrate 使用。
    """
    reg_assets = _registry_assets(project)
    if reg_assets is not None:
        return reg_assets
    out = {}
    for fn, kind in ASSET_FILE_KIND.items():
        key = "person" if kind == "character" else kind
        path = os.path.join(project, "assets", fn)
        if not os.path.isfile(path):
            continue
        cur = None
        bucket = None
        entry = None
        in_group_body = False
        for line in read(path).splitlines():
            m = LOCK_HEADING.match(line.strip())
            if m:
                cur = norm_name(m.group(1))
                entry = out.setdefault(
                    group_key(cur) if kind == "group" else cur,
                    {"kind": key, **dict.fromkeys(LOCK_FIELDS, "")},
                )
                bucket = None
                in_group_body = kind == "group"
                continue
            if cur is None:
                continue
            m = LOCK_BODY.match(line.strip())
            if m:
                bucket = lock_field_of_word(m.group(1))
                continue
            if line.strip().startswith("###"):
                bucket = None
                in_group_body = False
                continue
            if bucket and line.strip():
                entry[bucket] = (entry[bucket] + " " + line.strip()).strip()
            elif kind == "group" and in_group_body and "headcount" not in entry:
                if GROUP_HEADCOUNT_RE.search(line):
                    entry["headcount"] = line.strip()
    return out


def parse_wiring_entries(project):
    """→ [(图号, 名称)]：registry v2 优先（identity base_code），旧项目回退 04。"""
    reg = _registry(project)
    if reg is not None:
        return [
            (ident.base_code, ident.canonical_name)
            for ident in reg.identities.values()
            if ident.status not in ("merged", "retired") and ident.kind != "voice"
        ]
    text = read(os.path.join(project, "04-素材接线单.md"))
    out, seen = [], set()
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("##"):
            continue
        m = IMG_ORDER_RE.match(s) or LEDGER_RE.match(s)
        if not m or not CODE_RE.match(m.group(1)):
            continue
        key = (m.group(1), norm_name(m.group(2)))
        if key in seen:
            continue
        seen.add(key)
        out.append((m.group(1), m.group(2).strip()))
    return out


def parse_alias_rows(project):
    """→ {图号: [别名…]}：registry v2 优先（names），旧项目回退接线单第 5 列。"""
    reg = _registry(project)
    if reg is not None:
        out = {}
        for ident in reg.identities.values():
            if ident.status in ("merged", "retired"):
                continue
            aliases = [
                norm_name(n.text)
                for n in ident.names
                if n.kind != "canonical" and norm_name(n.text)
            ]
            if aliases:
                out[ident.base_code] = list(dict.fromkeys(aliases))
        return out
    text = read(os.path.join(project, "04-素材接线单.md"))
    out = {}
    for line in text.splitlines():
        s = line.strip()
        if not s.startswith("|") or s.startswith("##") or s.startswith("|---"):
            continue
        m = LEDGER_RE.match(s)
        if not m or not CODE_RE.match(m.group(1)) or m.group(1).startswith(("VOICE-", "AUD-")):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 5:
            continue
        for raw in re.split(r"[、，,;；/]+", cells[4]):
            a = norm_name(raw)
            if not a:
                continue
            bucket = out.setdefault(m.group(1), [])
            if a not in bucket:
                bucket.append(a)
    return out


def match_key(name, table):
    """剧本里的地点/人名 → 接线单/资产里的规范名：先精确，再互相包含（跳过群像前缀键）。"""
    n = norm_name(name)
    if not n:
        return ""
    if n in table:
        return n
    for k in table:
        if not k or k.startswith(GROUP_KEY_PREFIX):
            continue
        if k in n or n in k:
            return k
    return ""


def wiring_aliases(label, assets=None):
    """接线单标签 → 剧本里可能出现的写法。"""
    raw = norm_name(label)
    if not raw:
        return []
    out = [raw]

    def add(s):
        s = norm_name(s)
        if s and s not in out:
            out.append(s)

    if assets:
        hit = match_key(raw, assets)
        if hit:
            add(hit)
    for part in re.split(r"[+＋、/·|｜\s]+", raw):
        add(part)
        if assets:
            hit = match_key(part, assets)
            if hit:
                add(hit)
    core = re.sub(r"(四格板|母图|定妆照?|三视图|设定图|立绘|参考图|概念图|图)$", "", raw)
    if core != raw:
        add(core)
        if assets:
            hit = match_key(core, assets)
            if hit:
                add(hit)
    return out


def parse_wiring(project):
    """04-素材接线单.md → ({可匹配名称: 图号}, [图号顺序])。"""
    assets = parse_assets(project)
    by_name, order = {}, []
    for code, label in parse_wiring_entries(project):
        if code not in order:
            order.append(code)
        for alias in wiring_aliases(label, assets):
            by_name.setdefault(alias, code)
    return by_name, order
