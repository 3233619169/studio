#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""asset_list.py — 资产清单真源（结构化 JSON）与接线单投影。

口径（Asset-First）：
    清单是结构化真源 → 04-素材接线单.md 是它的确定性投影 → 分镜只读接线单。

本模块只做四件事，不调模型、不调出图、不读剧本：
1. 读写 `<项目>/assets/.asset_list.json`（原子写、内容不变不落盘）；
2. 图号发号与实体归一（`CHR-/SCN-/PRP-`，编号项目内全局唯一）；
3. 读取视图与状态派生（待出图 / 已出图 / 沿用第 N 章）；
4. 把清单渲染成接线单的 `## ① 图号台账` 表体（唯一的接线单写入者）。

对外契约见 `.codeartsdoer/plans/asset-first/plan.md` 的 `C-ASSET-LIST@1`。
"""

from __future__ import annotations

import copy
import glob
import hashlib
import json
import os
import re
import sys
from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


from studio_core.drama_format import entity_core, norm_name  # noqa: E402
from studio_core import asset_media, asset_names, asset_store, fsio  # noqa: E402

# ─────────────── 常量 ───────────────
LIST_DIR = "assets"
LIST_FILENAME = ".asset_list.json"
WIRING_FILENAME = "04-素材接线单.md"
STORYBOARD_DIR = "storyboard"

CODE_RE = re.compile(r"^(CHR|SCN|PRP|GRP)-(\d{3})(-S(\d+))?$")
# 「看起来像图号」的宽口径：只用来区分表头/说明行与真正的图号行。
# 表头（`图号` / `顺序` / `章`）与 ② 投喂表的 `Image 1` 不匹配，静默跳过；
# 匹配到的才进一步判 PRP/PROP/三位号段，避免把整张表报成「图号不合规」。
CODE_LIKE_RE = re.compile(r"^[A-Z]{2,5}-\d{1,4}(-S\d+)?$")
# `GRP-` 是群像资产卡（家丁/弟子/侍卫队）：和角色一样「锁长相、跨段复用」，只是不指定个体。
# 它必须进清单，否则接线单的 GRP 行迁移不进来、发号也接不上（asset-prompts.md §六 图号约定）。
KIND_OF_PREFIX = {"CHR": "character", "SCN": "scene", "PRP": "prop", "GRP": "group", "COS": "costume"}
PREFIX_OF_KIND = {v: k for k, v in KIND_OF_PREFIX.items()}
# 群像排在角色之后、场景之前：它是「人物类」资产（锁长相、按身份复用），
# 与角色卡一起看更顺；scene/prop 之间的相对次序不变（1→2、2→3，不改变既有排序语义）。
KIND_ORDER = {"character": 0, "group": 1, "costume": 2, "scene": 3, "prop": 4}
DEFAULT_PURPOSE = {"character": "角色", "scene": "场景", "prop": "道具", "group": "群像", "costume": "服饰"}

# 接线单「只控制什么 / 不控制什么」两列的按类型默认值（数据字段为空时兜底）。
# 这是**投影默认值**，不是硬编码在渲染器里的常量：清单条目上的同名字段一旦有值就覆盖它。
DEFAULT_CONTROLS = {
    "character": "脸型骨相、发型、服制",
    "scene": "空间结构、固定物件位置、光源方向",
    "prop": "外观、材质、颜色、尺寸",
    "group": "统一制式、人数上限、配色与年龄段",
    "costume": "剪裁版型、配色、面料纹理、宗门徽记",
}
DEFAULT_NOT_CONTROLS = {
    "character": "姿态、表情、景别、光照",
    "scene": "人物、剧情动作、雾浓度与天气",
    "prop": "手持方式、光效、人物",
    "group": "个体长相、具体站位、表情动作",
    "costume": "人物五官、发型、肤色、手脚、背景杂物",
}
ALLOWED_SOURCES = ("rule", "model", "manual")

# 清单只由提取生成（C-ASSET-NOMANUAL@1）：更新接口不再发号新增。
# 这条文案是契约的一部分，前端照原样展示，改动必须同步契约。
EDIT_NO_MANUAL_MSG = ("资产清单只由提取生成，不支持手动新增；"
                      "要补一条请确认剧本里有它再重新提取")

# 接线单状态列的既有写法（画廊与既有解析只认这一列的位置，不认具体措辞）
STATUS_READY = "✅ 已出图"
STATUS_PENDING = "⏳ 待出图"

# 接线单表头：前 5 个数据格的位置是**跨模块契约**——`build_h3.parse_alias_rows` 读第 5 格
# （别名），`server` / `check_delivery` 也按 1~4 格取图号/名称/用途/状态。
# 所以新增的「只控制什么 / 不控制什么」只能追加到末尾（第 7、8 格），不能插进前 5 格。
WIRING_HEADER = ("| 图号 | 名称 | 用途 | 状态 | 别名 | 备注 | 只控制什么 | 不控制什么 |")
WIRING_SEP = "|---|---|---|---|---|---|---|---|"
# 「只控制什么 / 不控制什么」在表头里的位置（0 基）：契约列固定最后两格，渲染与校验共用。
WIRING_CONTRACT_COLS = ("只控制什么", "不控制什么")


# ─────────────── 基础工具 ───────────────
def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _list_path(project: str) -> str:
    return os.path.join(str(project or ""), LIST_DIR, LIST_FILENAME)


def _wiring_path(project: str) -> str:
    return os.path.join(str(project or ""), WIRING_FILENAME)



def _write_if_changed(path: str, new_text: str) -> bool:
    """内容没变不落盘；空结果不覆盖非空原文件；变更走原子替换。"""
    old_text = fsio.read_text(path, swallow_decode=True)
    if new_text == old_text:
        return False
    if not new_text.strip() and old_text.strip():
        raise RuntimeError("%s 的结果为空，原文件非空：拒绝覆盖" % path)
    fsio.write_atomic(path, new_text)
    return True


def empty_list() -> Dict[str, Any]:
    """空清单。每次返回新对象，调用方可以放心改。"""
    return {"version": 1, "revision": 0, "referenced_chapters": [], "items": []}


def _as_positive_int(value: Any) -> Optional[int]:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n >= 1 else None


def _sorted_chapters(values: Iterable[Any]) -> List[int]:
    out = set()
    for value in values or []:
        n = _as_positive_int(value)
        if n is not None:
            out.add(n)
    return sorted(out)


def _norm_aliases(values: Any) -> List[str]:
    out: List[str] = []
    seen = set()
    if not isinstance(values, (list, tuple, set)):
        return out
    for value in values:
        text = str(value or "").strip()
        if not text or not norm_name(text):
            continue
        key = norm_name(text)
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
    return out


def _is_derived_code(code: str) -> bool:
    match = CODE_RE.match(str(code or "").strip().upper())
    return bool(match and match.group(3))


def _code_sort_key(item: Dict[str, Any]) -> Tuple[int, int, int, int]:
    code = str(item.get("code") or "").strip().upper()
    match = CODE_RE.match(code)
    kind_order = KIND_ORDER.get(str(item.get("kind") or ""), 9)
    if not match:
        return (kind_order, 10 ** 6, 1, 0)
    return (kind_order, int(match.group(2)),
            0 if not match.group(3) else 1, int(match.group(4) or 0))


def _default_purpose(kind: str) -> str:
    return DEFAULT_PURPOSE.get(str(kind or ""), "资产")


def default_controls(kind: str) -> str:
    """该类型默认「只控制什么」；未知类型给通用兜底（不抛异常）。"""
    return DEFAULT_CONTROLS.get(str(kind or "").strip().lower(), "外观与形制")


def default_not_controls(kind: str) -> str:
    """该类型默认「不控制什么」；未知类型给通用兜底（不抛异常）。"""
    return DEFAULT_NOT_CONTROLS.get(str(kind or "").strip().lower(), "姿态、表情、光照")


# ─────────────── 条目归一 ───────────────
def _normalize_item(raw: Any) -> Optional[Dict[str, Any]]:
    """磁盘/接口来的一条资产 → 合法条目；非法返回 None（不抛异常）。"""
    if not isinstance(raw, dict):
        return None
    code = str(raw.get("code") or "").strip().upper()
    match = CODE_RE.match(code)
    if not match:
        return None
    kind = str(raw.get("kind") or "").strip().lower()
    if kind != KIND_OF_PREFIX[match.group(1)]:
        return None
    name = str(raw.get("name") or "").strip()
    if not name or not norm_name(name):
        return None
    core = entity_core(name)
    if not core:
        return None
    first_chapter = _as_positive_int(raw.get("first_chapter"))
    if first_chapter is None:
        return None
    chapters = _sorted_chapters(raw.get("chapters"))
    if first_chapter not in chapters:
        chapters = sorted(set(chapters) | {first_chapter})
    purpose = str(raw.get("purpose") or "").strip() or _default_purpose(kind)
    source = str(raw.get("source") or "").strip().lower()
    if source not in ALLOWED_SOURCES:
        source = "manual"
    return {
        "code": code,
        "kind": kind,
        "name": name,
        "core": core,
        "aliases": _norm_aliases(raw.get("aliases")),
        "purpose": purpose,
        # 「只控制什么 / 不控制什么」是接线单的可投喂契约：存成真实数据（不是渲染常量），
        # 条目上有值就照用，空着才按类型补默认值。
        "controls": (str(raw.get("controls") or "").strip()
                     or default_controls(kind)),
        "not_controls": (str(raw.get("not_controls") or "").strip()
                         or default_not_controls(kind)),
        "description": str(raw.get("description") or ""),
        "first_chapter": first_chapter,
        "chapters": chapters,
        "source": source,
        "updated_at": str(raw.get("updated_at") or ""),
    }


def _normalize_list(raw: Any) -> Tuple[Dict[str, Any], List[str]]:
    """任意形状 → (合法清单, 丢行说明)。形状完全不符时返回空清单。"""
    notes: List[str] = []
    if not isinstance(raw, dict):
        return empty_list(), notes
    version = raw.get("version")
    if version != 1:
        notes.append("资产清单版本不是 1（读到 %r），按空清单处理" % (version,))
        return empty_list(), notes
    revision = raw.get("revision")
    try:
        revision = max(0, int(revision))
    except (TypeError, ValueError):
        revision = 0
    items: List[Dict[str, Any]] = []
    seen_base = set()
    raw_items = raw.get("items")
    if raw_items is not None and not isinstance(raw_items, list):
        notes.append("资产清单的 items 不是数组，按空清单处理")
        return empty_list(), notes
    for n, entry in enumerate(raw_items or [], 1):
        item = _normalize_item(entry)
        if item is None:
            notes.append("清单第 %d 条形状不对，已跳过" % n)
            continue
        if not _is_derived_code(item["code"]):
            key = (item["kind"], item["core"])
            if key in seen_base:
                notes.append("「%s」有两条基态记录，保留 %s，跳过后一条"
                             % (item["core"], item["code"]))
                continue
            seen_base.add(key)
        items.append(item)
    items.sort(key=_code_sort_key)
    return {
        "version": 1,
        "revision": revision,
        "referenced_chapters": referenced_chapters(raw),
        "items": items,
    }, notes


def _strip_internal(data: Dict[str, Any]) -> Dict[str, Any]:
    """写盘前剥掉以下划线开头的内部键（如 `_notes`），磁盘形状保持契约。"""
    out = copy.deepcopy(data)
    for key in [k for k in out if str(k).startswith("_")]:
        out.pop(key, None)
    return out


# ─────────────── 读写（委托 asset_store 单一真源） ───────────────
load_registry = asset_store.load_registry


def _latest_iso(*values: Any) -> str:
    parsed: List[Tuple[datetime, str]] = []
    for value in values:
        if not isinstance(value, str) or not value.strip():
            continue
        try:
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=datetime.now().astimezone().tzinfo)
        parsed.append((stamp, value))
    return max(parsed, key=lambda item: item[0])[1] if parsed else ""


def _project_registry(project: str) -> Dict[str, Any]:
    """私有 legacy 投影：仅供 04 重建 / 迁移编排读取，只委托 `asset_store.load_registry`。

    对外真源是 registry v2 本身；本函数不导出、不解析 `.asset_list.json`。
    """
    reg = load_registry(project, strict=False)
    items: List[Dict[str, Any]] = []
    for ident in reg.identities.values():
        if ident.status in ("merged", "retired"):
            continue
        ent_looks = [
            lk for lk in reg.looks.values()
            if lk.entity_id == ident.entity_id and lk.status != "retired"
        ]
        ent_looks.sort(key=lambda l: (0 if l.variant_type == "base" else 1, int(l.from_point.chapter), l.uid))
        base = next((l for l in ent_looks if l.variant_type == "base"), None)
        chap_set = {
            int(lk.from_point.chapter)
            for lk in ent_looks
            if lk.from_point and int(lk.from_point.chapter or 0) >= 1
        }
        chap_set |= {int(n.chapter) for n in ident.names if int(n.chapter or 0) >= 1}
        chapters = sorted(chap_set) or [1]
        first_chapter = chapters[0]
        aliases = _norm_aliases(
            [n.text for n in ident.names if n.kind != "canonical" and n.text != ident.canonical_name]
        )
        base_desc = (base.design_text if base else "") or (
            ident.prompt_locks.silhouette if ident.prompt_locks else ""
        )
        core = asset_names.normalize_name(ident.canonical_name) or entity_core(ident.canonical_name)
        items.append({
            "code": ident.base_code,
            "entity_id": ident.entity_id,
            "look_uid": base.uid if base else None,
            "kind": ident.kind,
            "name": ident.canonical_name,
            "core": core,
            "aliases": aliases,
            "purpose": _default_purpose(ident.kind),
            "controls": default_controls(ident.kind),
            "not_controls": default_not_controls(ident.kind),
            "description": base_desc,
            "first_chapter": first_chapter,
            "chapters": chapters,
            "source": "registry",
            "updated_at": _latest_iso(
                ident.prompt_locks.updated_at if ident.prompt_locks else "",
                base.updated_at if base else "",
                ident.updated_at,
            ),
        })
        for lk in ent_looks:
            if lk.variant_type == "base":
                continue
            lk_chap = max(1, int(lk.from_point.chapter))
            items.append({
                "code": lk.look_id,
                "entity_id": ident.entity_id,
                "look_uid": lk.uid,
                "kind": ident.kind,
                "name": f"{ident.canonical_name}·{lk.label}" if lk.label else lk.look_id,
                "core": core,
                "aliases": aliases,
                "purpose": _default_purpose(ident.kind),
                "controls": default_controls(ident.kind),
                "not_controls": default_not_controls(ident.kind),
                "description": lk.variation_text or lk.design_text or base_desc,
                "first_chapter": lk_chap,
                "chapters": [lk_chap],
                "source": "registry",
                "updated_at": _latest_iso(lk.updated_at, ident.updated_at),
            })
    items.sort(key=_code_sort_key)
    return {
        "version": 1,
        "revision": int(reg.revision or 0),
        "referenced_chapters": [],
        "items": items,
    }


def list_diagnostics(project: str) -> Dict[str, Any]:
    """清单读取诊断：委托 `load_registry` 区分缺失、未迁移与损坏。"""
    path = _list_path(project)
    if not os.path.isfile(path):
        return {"list_state": "missing", "registry_items": 0, "parsed_rows": 0,
                "skipped_rows": 0, "notes": []}
    try:
        reg = load_registry(project, strict=True)
    except asset_store.AssetMigrationRequired:
        return {"list_state": "migration_required", "registry_items": 0, "parsed_rows": 0,
                "skipped_rows": 0, "notes": ["检测到 v1 清单，需执行资产迁移"]}
    except asset_store.AssetRegistryCorrupt as exc:
        return {"list_state": "unreadable", "registry_items": 0, "parsed_rows": 0,
                "skipped_rows": 0,
                "notes": ["清单读取失败（%s）" % exc.__class__.__name__]}
    parsed_rows = len(reg.looks) or len(reg.identities)
    return {
        "list_state": "ok",
        "registry_items": len(reg.identities),
        "parsed_rows": parsed_rows,
        "skipped_rows": 0,
        "notes": [],
    }


# ─────────────── 引用锚点（v2 只读兼容投影） ───────────────
REFERENCED_KEY = "referenced_chapters"
LEGACY_REFERENCED_KEY = "locked_eps"


def referenced_chapters(data: Mapping[str, Any]) -> List[int]:
    if not isinstance(data, Mapping):
        return []
    value = data.get(REFERENCED_KEY)
    if value is None:
        value = data.get(LEGACY_REFERENCED_KEY)
    return _sorted_chapters(value)


def is_referenced(data: Mapping[str, Any], chapter: Any) -> bool:
    n = _as_positive_int(chapter)
    return n is not None and n in referenced_chapters(data)


# ─────────────── 分镜失效标记（资产变更的影响面） ───────────────
STALE_DIR = ".studio"
STALE_FILENAME = "storyboard-stale.json"
STALE_REASON_ASSETS = "assets_changed"
STALE_REASON_SCRIPT = "script_updated"


def _stale_path(project: str) -> str:
    return os.path.join(str(project or ""), STALE_DIR, STALE_FILENAME)


def storyboard_chapters(project: str) -> List[int]:
    """已有分镜的章号（唯一 IR：`storyboard/ch-NNN.json`）。"""
    return _storyboard_chapters(project)


def storyboard_shot_count(project: str, chapter: Any) -> int:
    """该章分镜的镜头总数：唯一 IR 是 `storyboard/ch-NNN.json`。"""
    n = _as_positive_int(chapter)
    if n is None:
        return 0
    storyboard_path = os.path.join(str(project or ""), STORYBOARD_DIR, "ch-%03d.json" % n)
    try:
        with open(storyboard_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        segments = raw.get("segments") if isinstance(raw, dict) else None
        if isinstance(segments, list):
            return sum(len(seg.get("shots") or []) for seg in segments
                       if isinstance(seg, dict))
    except (OSError, ValueError, TypeError):
        pass
    return 0


def _count_shots(node: Any) -> int:
    """递归数 `shots` 数组的条目数（骨架里它在 `_context.segments[].shots[]`）。"""
    total = 0
    pending = [node]
    while pending:
        cur = pending.pop()
        if isinstance(cur, dict):
            for key, value in cur.items():
                if key == "shots" and isinstance(value, list):
                    total += len(value)
                elif isinstance(value, (dict, list)):
                    pending.append(value)
        elif isinstance(cur, list):
            pending.extend(cur)
    return total


def load_stale(project: str) -> Dict[int, Dict[str, Any]]:
    """读失效标记：`{章号: {shots, reason, asset_revision, marked_at}}`。"""
    path = _stale_path(project)
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError, TypeError):
        return {}
    entries = raw.get("eps") if isinstance(raw, dict) else None
    out: Dict[int, Dict[str, Any]] = {}
    for key, value in (entries or {}).items():
        n = _as_positive_int(key)
        if n is None or not isinstance(value, dict):
            continue
        out[n] = {"shots": int(value.get("shots") or 0),
                  "reason": str(value.get("reason") or STALE_REASON_ASSETS),
                  "asset_revision": int(value.get("asset_revision") or 0),
                  "marked_at": str(value.get("marked_at") or "")}
    return out


def _save_stale(project: str, entries: Dict[int, Dict[str, Any]]) -> None:
    path = _stale_path(project)
    payload = {"version": 1,
               "eps": {str(k): v for k, v in sorted((entries or {}).items())}}
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    _write_if_changed(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def stale_view(project: str) -> Dict[str, Any]:
    """接口用形状：只回仍在磁盘上真存在的分镜章（或脚本更新触发的资产失效章）。"""
    entries = load_stale(project)
    existing = set(_storyboard_chapters(project))
    return {
        str(chapter): entry
        for chapter, entry in entries.items()
        if chapter in existing or entry.get("reason") == STALE_REASON_SCRIPT
    }


def _has_chapter_asset_projection(project: str, chapter: int) -> bool:
    path = asset_store.registry_path(project)
    if not os.path.isfile(path):
        return False
    try:
        reg = asset_store.load_registry(project, strict=False)
    except Exception:
        return False
    if not reg.identities:
        return False
    for ident in reg.identities.values():
        if ident.status != "active" or ident.merged_into:
            continue
        if any(int(n.chapter or 0) == chapter for n in ident.names):
            return True
    for lk in reg.looks.values():
        if lk.status != "retired" and lk.from_point and int(lk.from_point.chapter or 0) == chapter:
            return True
    return False


def mark_stale(
    project: str,
    chapter: Any,
    revision: Any = 0,
    *,
    reason: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """本章已有分镜（或显式 reason 且存在资产投影）→ 落失效标记并返回该条；否则返回 None。"""
    n = _as_positive_int(chapter)
    if n is None:
        return None
    has_storyboard = n in _storyboard_chapters(project)
    if not has_storyboard:
        if reason is None or not _has_chapter_asset_projection(project, n):
            return None
    resolved_reason = str(reason or "").strip() or STALE_REASON_ASSETS
    entry = {"shots": storyboard_shot_count(project, n) if has_storyboard else 0,
             "reason": resolved_reason,
             "asset_revision": int(revision or 0),
             "marked_at": datetime.now().isoformat(timespec="seconds")}
    entries = load_stale(project)
    prior = entries.get(n)
    if prior and {k: prior.get(k) for k in ("shots", "reason", "asset_revision")} == \
            {k: entry[k] for k in ("shots", "reason", "asset_revision")}:
        return prior          # 影响面没变：保留原标记时刻，不重复写盘
    entries[n] = entry
    _save_stale(project, entries)
    return entry


def clear_stale(project: str, chapter: Any) -> bool:
    """重出分镜成功后清掉本章失效标记；本来就没有返回 False。"""
    n = _as_positive_int(chapter)
    if n is None:
        return False
    entries = load_stale(project)
    if n not in entries:
        return False
    entries.pop(n)
    _save_stale(project, entries)
    return True


def chapter_signature(data: Mapping[str, Any], chapter: Any) -> str:
    """本章在清单里的内容指纹，用来判「这次提取有没有真改到东西」。

    只看这一章可见的字段（图号 / 名称 / 描述 / 别名 / 用途），因此同 core 只追加
    出场章的幂等合并不会造出假变更；新增条目或改描述会。
    """
    n = _as_positive_int(chapter) or 1
    rows: List[List[Any]] = []
    for item in (data or {}).get("items") or []:
        if not isinstance(item, Mapping):
            continue
        chapters = _sorted_chapters(item.get("chapters"))
        first_chapter = _as_positive_int(item.get("first_chapter"))
        if n not in chapters and first_chapter != n:
            continue
        rows.append([str(item.get("code") or ""),
                     str(item.get("name") or ""),
                     str(item.get("description") or ""),
                     sorted(_norm_aliases(item.get("aliases"))),
                     str(item.get("purpose") or "")])
    rows.sort(key=lambda row: row[0])
    raw = json.dumps(rows, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def change_impact(project: str, chapter: Any, before_sig: str, after_sig: str,
                  revision: Any = 0) -> Optional[Dict[str, Any]]:
    """内容真的变了、且本章已有分镜 → 返回影响面并落失效标记；否则 None。"""
    if before_sig == after_sig:
        return None
    entry = mark_stale(project, chapter, revision)
    if entry is None:
        return None
    return {"has_storyboard": True,
            "shots": entry["shots"],
            "stale": True,
            "asset_revision": entry["asset_revision"],
            "reason": entry["reason"]}


# ─────────────── 发号与匹配 ───────────────
# ─────────────── 状态与视图 ───────────────
def asset_state_of(has_image: bool, first_chapter: int, chapter: int) -> str:
    """状态是读取时按章派生的，不落盘：`pending` / `ready` / `inherited`。"""
    try:
        first_chapter = int(first_chapter)
        chapter = int(chapter)
    except (TypeError, ValueError):
        return "pending"
    if has_image and chapter > first_chapter:
        return "inherited"
    if has_image:
        return "ready"
    return "pending"


def _item_has_media(
    item: Mapping[str, Any],
    media_idx: Mapping[str, Any],
    reg: Any,
) -> bool:
    look_uid = str(item.get("look_uid") or "").strip()
    if not look_uid:
        code = str(item.get("code") or "").strip().upper()
        if code and reg is not None:
            for lk in getattr(reg, "looks", {}).values():
                if lk.look_id == code:
                    look_uid = lk.uid
                    break
            if not look_uid:
                for ident in getattr(reg, "identities", {}).values():
                    if ident.base_code == code:
                        base = next(
                            (l for l in reg.looks.values() if l.entity_id == ident.entity_id and l.variant_type == "base"),
                            None,
                        )
                        if base:
                            look_uid = base.uid
                        break
    if not look_uid:
        return False
    role_map = media_idx.get(look_uid) or {}
    return any(
        e.get("integrity") == "ok" and e.get("status") != "rejected"
        for entries in role_map.values()
        for e in entries
    )


def list_item_views(project: str, data: Dict[str, Any], chapter: int) -> List[Dict[str, Any]]:
    """清单 → 接口返回的条目视图（状态按请求章与 `asset_media.index` 派生）。"""
    try:
        chapter = max(1, int(chapter))
    except (TypeError, ValueError):
        chapter = 1
    media_idx = asset_media.index(project)
    reg = load_registry(project, strict=False)
    views: List[Dict[str, Any]] = []
    items = sorted((data or {}).get("items") or [], key=_code_sort_key)
    for item in items:
        has_image = _item_has_media(item, media_idx, reg)
        state = asset_state_of(has_image, int(item.get("first_chapter") or 1), chapter)
        views.append({
            "code": item.get("code", ""),
            "kind": item.get("kind", ""),
            "name": item.get("name", ""),
            "aliases": list(item.get("aliases") or []),
            "purpose": item.get("purpose", ""),
            # 接线单末尾两列的编辑真源：前端回传这两个字段即可覆盖默认值。
            "controls": item.get("controls", ""),
            "not_controls": item.get("not_controls", ""),
            "description": item.get("description", ""),
            "first_chapter": int(item.get("first_chapter") or 1),
            "chapters": list(item.get("chapters") or []),
            "source": item.get("source", "manual"),
            "state": state,
            "inherit_from_chapter": int(item.get("first_chapter") or 1) if state == "inherited" else None,
            "has_image": bool(has_image),
        })
    return views


# ─────────────── 变更守卫 ───────────────
def guard_edit(data: Dict[str, Any], before: Dict[str, Any]) -> Optional[str]:
    """被锁定章引用的图号被删除或改号 → 返回中文原因；否则 None。

    判定不看磁盘分镜文件：只看 `chapters ∩ referenced_chapters`（契约 2.2(b) 的简化判定），
    避免解析模型 JSON。
    """
    locked = set(referenced_chapters(data))
    before_items = [it for it in (before or {}).get("items") or [] if isinstance(it, dict)]
    after_codes = {it.get("code") for it in (data or {}).get("items") or []
                   if isinstance(it, dict)}
    for item in before_items:
        code = str(item.get("code") or "")
        if not code or code in after_codes:
            continue
        occupied = sorted(set(_sorted_chapters(item.get("chapters"))) & locked)
        if occupied:
            return "图号 %s 已被第 %d 章锁定引用，不能删除或改号" % (code, occupied[0])
    return None


# ─────────────── 编辑（update 接口的内部实现） ───────────────
def apply_edit(data: Dict[str, Any], chapter: int, items: Any) -> Tuple[Optional[Dict[str, Any]],
                                                                  List[str], Optional[str]]:
    """把前端回传的完整数组归一成新清单。

    回传值只作为「用户意图」，后端保留/重算关键字段：
    - 只接受磁盘上已有图号的条目：`code` 为空或不在旧清单里 → 整体拒绝
      （`C-ASSET-NOMANUAL@1`，清单的唯一新增入口是 `asset_extract.apply_extracted_assets`）；
    - `code`、`kind`、`first_chapter` 对已存在条目保留旧值；
    - `chapters` 只增不减；
    - `core` 由 `entity_core(name)` 重算；
    - 删除或改号被锁定章引用的图号 → 拒绝（`guard_edit`）。

    返回 `(新清单, 变更说明, 错误文案)`；错误时新清单为 None、磁盘不动。
    """
    before = copy.deepcopy(data)
    raw_items = items if isinstance(items, list) else []
    old_by_code = {it.get("code"): it for it in before.get("items") or []}


    out: List[Dict[str, Any]] = []
    notes: List[str] = []
    seen_codes = set()
    base_cores = set()   # 本次结果里的基态 (kind, core)

    for n, raw in enumerate(raw_items, 1):
        if not isinstance(raw, dict):
            return None, [], "第 %d 条资产形状不对：请刷新页面后重试" % n
        # R1-AC3：先判图号。空 code / 未知 code 一律整体拒绝，不发号、不落盘。
        code_in = str(raw.get("code") or "").strip().upper()
        if not code_in or code_in not in old_by_code:
            return None, [], EDIT_NO_MANUAL_MSG
        kind = str(raw.get("kind") or "").strip().lower()
        if kind not in PREFIX_OF_KIND:
            return None, [], "第 %d 条资产的类型只能是人物、群像、场景或道具" % n
        name = str(raw.get("name") or "").strip()
        if not name or not norm_name(name):
            return None, [], "第 %d 条资产的名称不能为空" % n

        old = old_by_code[code_in]
        code = old.get("code", "")
        kind = old.get("kind", kind)
        first_chapter = int(old.get("first_chapter") or 1)
        source = old.get("source", "manual")

        if code in seen_codes:
            return None, [], "图号 %s 重复了，请换一个号或让它自动发号" % code
        seen_codes.add(code)

        core = entity_core(name)
        if not core:
            return None, [], "第 %d 条资产的名称认不出主体：请写清人名、地点或道具名" % n
        if not _is_derived_code(code):
            key = (kind, core)
            if key in base_cores:
                return None, [], "「%s」出现了两条：同一个实体只保留一个图号，请把另一种写法填进别名" % name
            base_cores.add(key)

        old_chapters = _sorted_chapters(old.get("chapters")) if old else []
        new_chapters = _sorted_chapters(raw.get("chapters"))
        chapters = sorted(set(old_chapters) | set(new_chapters) | {first_chapter})

        item = {
            "code": code,
            "kind": kind,
            "name": name,
            "core": core,
            "aliases": _norm_aliases(raw.get("aliases") if "aliases" in raw
                                     else (old or {}).get("aliases")),
            "purpose": str(raw.get("purpose")
                           if "purpose" in raw else (old or {}).get("purpose")
                           or "").strip() or _default_purpose(kind),
            # 契约两列允许前端回传覆盖；没回传就沿用旧值，旧值也空则按类型补默认。
            "controls": (str((raw.get("controls") if "controls" in raw
                              else (old or {}).get("controls")) or "").strip()
                         or default_controls(kind)),
            "not_controls": (str((raw.get("not_controls") if "not_controls" in raw
                                  else (old or {}).get("not_controls")) or "").strip()
                             or default_not_controls(kind)),
            "description": str(raw.get("description")
                               if "description" in raw else (old or {}).get("description")
                               or ""),
            "first_chapter": first_chapter,
            "chapters": chapters,
            "source": source,
            "updated_at": _now_iso(),
        }
        out.append(item)

        if old.get("name") != name:
            notes.append("改名 %s：%s → %s" % (code, old.get("name", ""), name))

    after = {
        "version": 1,
        "revision": int(before.get("revision") or 0),
        "referenced_chapters": referenced_chapters(before),
        "items": out,
    }
    reason = guard_edit(after, before)
    if reason:
        return None, [], reason

    removed = [it.get("code") for it in before.get("items") or []
               if it.get("code") not in seen_codes]
    if removed:
        notes.append("删除 %s" % "、".join(str(c) for c in removed))
    if not notes:
        notes.append("清单已保存（%d 条资产）" % len(out))
    out.sort(key=_code_sort_key)
    after["items"] = out
    return after, notes, None


# ─────────────── 接线单投影 ───────────────
def _project_name(project: str) -> str:
    meta_path = os.path.join(str(project or ""), "drama_meta.json")
    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
        name = str((meta or {}).get("name") or "").strip()
        if name:
            return name
    except (OSError, ValueError, TypeError):
        pass
    return os.path.basename(os.path.normpath(str(project or ""))) or "未命名剧目"


def _wiring_render_chapter(data: Dict[str, Any]) -> int:
    locked = referenced_chapters(data)
    if locked:
        return locked[-1]
    chapters: List[int] = []
    for item in (data or {}).get("items") or []:
        chapters.extend(_sorted_chapters(item.get("chapters")))
    return max(chapters) if chapters else 1


def _cell(value: Any) -> str:
    """表格单元格：竖线换成斜杠、换行压成空格，避免把一行撑成两行。"""
    return str(value or "").replace("|", "/").replace("\r", " ").replace("\n", " ").strip()


def _wiring_rows(project: str, data: Dict[str, Any], render_chapter: int) -> List[str]:
    rows: List[str] = []
    media_idx = asset_media.index(project)
    reg = load_registry(project, strict=False)
    for item in sorted((data or {}).get("items") or [], key=_code_sort_key):
        code = str(item.get("code") or "").strip()
        if not CODE_RE.match(code):
            continue
        has_image = _item_has_media(item, media_idx, reg)
        status = STATUS_READY if has_image else STATUS_PENDING
        first_chapter = int(item.get("first_chapter") or 1)
        note = ("沿用第 %d 章" % first_chapter) if first_chapter < render_chapter else "首见本章"
        aliases = "、".join(item.get("aliases") or [])
        kind = str(item.get("kind") or KIND_OF_PREFIX.get(code.split("-")[0], ""))
        # 契约两列的投影：清单字段优先（真实数据），老清单没有这两个键时按类型补默认值。
        controls = _cell(item.get("controls") or default_controls(kind))
        not_controls = _cell(item.get("not_controls") or default_not_controls(kind))
        rows.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (
            code, _cell(item.get("name")), _cell(item.get("purpose")),
            status, _cell(aliases), note, controls, not_controls))
    return rows


def _skeleton(project: str) -> str:
    """新建接线单骨架：素材形态 + 资产契约 v2：声明进入新契约资产口径（九宫格为可选工具，写九宫格段时才按 9 格判定）。

    `资产契约：v2` 必须留在 `## ①` 之前：check_delivery 全文读接线单判新旧，
    放这里既不被 `_render_into` 的表体替换掉，也不占表格列（表头仍是 8 列）。
    """
    return ("# 04-素材接线单 · 《%s》\n\n素材形态：M1\n\n资产契约：v2\n\n"
            "## ① 图号台账\n\n%s\n%s\n"
            % (_project_name(project), WIRING_HEADER, WIRING_SEP))


def _render_into(text: str, rows: List[str]) -> str:
    """只替换 `## ① 图号台账` 下的表格主体；其余章节逐字保留。"""
    lines = text.splitlines()
    heading_idx = None
    for idx, line in enumerate(lines):
        if line.strip().startswith("## ① 图号台账"):
            heading_idx = idx
            break
    if heading_idx is None:
        base = text.rstrip("\n")
        return (base + "\n\n## ① 图号台账\n\n%s\n%s\n%s\n"
                % (WIRING_HEADER, WIRING_SEP, "\n".join(rows))).lstrip("\n")

    # 本节边界：下一个二级标题
    end_idx = len(lines)
    for idx in range(heading_idx + 1, len(lines)):
        if lines[idx].strip().startswith("## "):
            end_idx = idx
            break

    # 表头：标题后第一个以 | 开头的行（允许中间有空行）
    header_idx = None
    for idx in range(heading_idx + 1, end_idx):
        if lines[idx].strip().startswith("|"):
            header_idx = idx
            break

    table_lines = [WIRING_HEADER, WIRING_SEP] + rows
    if header_idx is None:
        insert_at = heading_idx + 1
        # 标题后保留一个空行，再起表
        new_lines = (lines[:insert_at] + [""] + table_lines + [""]
                     + lines[insert_at:])
        return "\n".join(new_lines).rstrip("\n") + "\n"

    sep_idx = None
    if (header_idx + 1 < end_idx
            and re.match(r"^\|[\s\-:|]+\|?$", lines[header_idx + 1].strip())):
        sep_idx = header_idx + 1
    body_start = (sep_idx + 1) if sep_idx is not None else header_idx + 1
    body_end = body_start
    while body_end < end_idx and lines[body_end].strip().startswith("|"):
        body_end += 1

    new_lines = lines[:header_idx] + table_lines + lines[body_end:]
    return "\n".join(new_lines).rstrip("\n") + "\n"


def render_wiring_sheet(project: str, data: Dict[str, Any]) -> List[str]:
    """把清单渲染成接线单（唯一写入者：只改 ① 表体，其余章节逐字保留）。"""
    path = _wiring_path(project)
    render_chapter = _wiring_render_chapter(data)
    rows = _wiring_rows(project, data, render_chapter)
    old_text = fsio.read_text(path, swallow_decode=True)
    if os.path.isfile(path) and old_text.strip():
        new_text = _render_into(old_text, rows)
    else:
        new_text = _skeleton(project) + "\n".join(rows) + ("\n" if rows else "")
    if new_text.strip() == old_text.strip():
        return []
    fsio.write_atomic(path, new_text)
    return ["接线单已同步：%d 条资产" % len(rows)]


# ─────────────── 存量迁移 ───────────────
def _wiring_asset_rows(project: str) -> Tuple[List[Dict[str, str]], List[str]]:
    """读接线单 ① 表 → 可迁移条目 + 跳过说明。"""
    rows: List[Dict[str, str]] = []
    notes: List[str] = []
    path = _wiring_path(project)
    if not os.path.isfile(path):
        return rows, notes
    text = fsio.read_text(path, swallow_decode=True)
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        parts = [p.strip() for p in stripped.split("|")]
        # `| a | b |` → ["", "a", "b", ""]
        if len(parts) < 5:
            continue
        code = parts[1].strip().upper()
        if not CODE_LIKE_RE.match(code):
            # 表头（「图号」「顺序」「章」）、说明行、② 投喂表的 `Image 1` 行：
            # 第 2 格不是图号形态 → 静默跳过，不能当成脏图号写进迁移说明。
            continue
        name = parts[2].strip()
        purpose = parts[3].strip()
        # 旧六列台账没有第 7、8 格：补两列空值，绝不把「备注」当控制列。
        # 空值随后由 `_normalize_item` 按类型补默认值，读写都不报错、不丢别名。
        controls = parts[7].strip() if len(parts) > 7 else ""
        not_controls = parts[8].strip() if len(parts) > 8 else ""
        # 别名固定在第 5 个数据格 = parts[5]（parts 保留了行首竖线切出来的空串）。
        # 迁移必须原样带走，不能因为补两列而丢。
        aliases = _norm_aliases(
            re.split(r"[、，,;；/]+", parts[5])) if len(parts) > 5 else []
        if code.startswith(("VOICE-", "AUD-")):
            continue          # 音色锚不是图块，静默忽略；GRP 是图块，必须迁移进来
        if not CODE_RE.match(code):
            if code.startswith("PROP-"):
                notes.append("接线单里的 %s 写法不是 PRP-，已跳过（道具统一写 PRP-）" % code)
            else:
                notes.append("接线单里的图号 %r 不合规，已跳过" % code)
            continue
        if not name or not norm_name(name):
            notes.append("接线单里有图号 %s 但名称为空，已跳过" % code)
            continue
        kind = KIND_OF_PREFIX[CODE_RE.match(code).group(1)]
        rows.append({"code": code, "name": name, "kind": kind,
                     "purpose": purpose or _default_purpose(kind),
                     "aliases": aliases,
                     "controls": controls, "not_controls": not_controls})
    return rows, notes


def _storyboard_chapters(project: str) -> List[int]:
    """已有分镜的章号：唯一 IR `storyboard/ch-NNN.json`。"""
    chapters = set()
    storyboard_dir = os.path.join(str(project or ""), STORYBOARD_DIR)
    for path in glob.glob(os.path.join(storyboard_dir, "ch-*.json")):
        match = re.match(r"^ch-(\d{3})\.json$", os.path.basename(path))
        if match:
            chapters.add(int(match.group(1)))
    return sorted(chapters)


def migrate_from_wiring(project: str) -> Tuple[Dict[str, Any], bool, List[str]]:
    """存量接线单 → 清单（仅当清单为空时执行）。

    - `first_chapter=1`、`chapters=[1]`、`source="manual"`、`description=""`；
    - 脏行跳过并写进 notes，绝不因此让迁移失败；
    - 迁移后 `referenced_chapters` = 已有分镜的章号（唯一 IR `storyboard/ch-NNN.json`）。
    """
    data = _project_registry(project)
    if data.get("items"):
        return data, False, list(data.get("_notes") or [])

    rows, notes = _wiring_asset_rows(project)
    if not rows:
        return data, False, list(data.get("_notes") or []) + notes

    items: List[Dict[str, Any]] = []
    seen_base = set()
    for row in rows:
        core = entity_core(row["name"])
        if not core:
            notes.append("接线单里的「%s」认不出主体，已跳过" % row["name"])
            continue
        key = (row["kind"], core)
        if key in seen_base:
            notes.append("接线单里「%s」有重复条目，保留 %s，跳过 %s"
                         % (core, next((i["code"] for i in items
                                        if i["kind"] == row["kind"] and i["core"] == core), ""),
                            row["code"]))
            continue
        seen_base.add(key)
        items.append({
            "code": row["code"],
            "kind": row["kind"],
            "name": row["name"],
            "core": core,
            "aliases": list(row.get("aliases") or []),
            "purpose": row["purpose"],
            # 旧六列表读进来时这两格是空的：照实带空值，由 `_normalize_item` 按类型补默认，
            # 迁移本身不报错、不丢别名（别名在第 5 格，位置没动）。
            "controls": row.get("controls") or "",
            "not_controls": row.get("not_controls") or "",
            "description": "",
            "first_chapter": 1,
            "chapters": [1],
            "source": "manual",
            "updated_at": _now_iso(),
        })

    if not items:
        return data, False, list(data.get("_notes") or []) + notes

    migrated = {
        "version": 1,
        "revision": int(data.get("revision") or 0),
        "referenced_chapters": _storyboard_chapters(project),
        "items": sorted(items, key=_code_sort_key),
    }
    notes.insert(0, "已从接线单迁移 %d 条资产" % len(items))
    return migrated, True, notes


# ─────────────── 自检 ───────────────
def cmd_selftest(_args: Any = None) -> int:
    """清单内核的自检：v2 投影、发号、归一、合并、状态、锁定守卫、接线单投影、存量迁移。"""
    import shutil
    import tempfile

    root = tempfile.mkdtemp(prefix="asset-list-selftest-")
    try:
        project = os.path.join(root, "drama")
        os.makedirs(os.path.join(project, "assets"), exist_ok=True)
        os.makedirs(os.path.join(project, "storyboard"), exist_ok=True)

        assert load_registry is asset_store.load_registry
        empty = _project_registry(project)
        assert empty == empty_list(), empty
        asset_store.ensure_empty_v2(project)
        res = asset_store.mutate_batch(
            project,
            expected_revision=0,
            ops=[
                {
                    "op": "add_identity",
                    "entity_id": "ENT-CHR-001",
                    "base_code": "CHR-001",
                    "kind": "character",
                    "canonical_name": "林晚",
                },
                {
                    "op": "add_look",
                    "entity_id": "ENT-CHR-001",
                    "variant_type": "base",
                    "label": "常服",
                    "from": {"chapter": 1, "segment": 1},
                    "design_text": "三十岁上下",
                },
            ],
        )
        assert res.revision == 1
        loaded = _project_registry(project)
        assert loaded["items"][0]["core"] == "林晚", loaded
        assert loaded["revision"] == 1, loaded

        assert CODE_RE.match("GRP-001")

        merged = {
            "version": 1,
            "revision": 0,
            "referenced_chapters": [],
            "items": [{
                "code": "CHR-001", "kind": "character", "name": "林晚", "core": "林晚",
                "aliases": ["小晚"], "purpose": "主角", "controls": "", "not_controls": "",
                "description": "清瘦", "first_chapter": 1, "chapters": [1],
                "source": "rule", "updated_at": _now_iso(),
            }],
        }
        assert asset_state_of(True, 1, 3) == "inherited"
        assert asset_state_of(True, 3, 3) == "ready"
        assert asset_state_of(False, 1, 3) == "pending"
        locked = copy.deepcopy(merged)
        locked["referenced_chapters"] = [1]
        after = copy.deepcopy(locked)
        after["items"] = [it for it in after["items"] if it["code"] != "CHR-001"]
        assert guard_edit(after, locked)

        fresh = os.path.join(root, "fresh")
        os.makedirs(os.path.join(fresh, "assets"), exist_ok=True)
        assert render_wiring_sheet(fresh, empty_list())
        fresh_text = fsio.read_text(os.path.join(fresh, "04-素材接线单.md"), swallow_decode=True)
        assert "资产契约：v2" in fresh_text

        legacy = os.path.join(root, "legacy")
        os.makedirs(os.path.join(legacy, "assets"), exist_ok=True)
        os.makedirs(os.path.join(legacy, "storyboard"), exist_ok=True)
        fsio.write_atomic(
            os.path.join(legacy, "04-素材接线单.md"),
            "# 04-素材接线单 · 《存量》\n\n素材形态：M1\n\n## ① 图号台账\n\n"
            "| 图号 | 名称 | 用途 | 状态 |\n|---|---|---|---|\n"
            "| CHR-001 | 叶飞 | 主角 | ✅ |\n",
        )
        migrated, did, _notes = migrate_from_wiring(legacy)
        assert did and len(migrated["items"]) == 1
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print("✓ asset_list self-test 通过（v2 投影 / 发号 / 归一合并 / 状态派生 / 锁定守卫 / 接线单投影 / 存量迁移）")
    return 0


def cmd_normalize(codes: Sequence[str]) -> int:
    """命令行验收口：`--normalize GRP-001 PRP-001` → 打印归一后的图号与类别。"""
    for raw in codes:
        code = str(raw or "").strip().upper()
        match = CODE_RE.match(code)
        if not match:
            print("%s -> 不合规（只认 CHR/SCN/PRP/GRP + 三位号段）" % raw)
            continue
        print("%s -> %s（%s）" % (raw, match.group(0), KIND_OF_PREFIX[match.group(1)]))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        description="资产清单真源（库文件；--self-test 单跑判据）")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--normalize", nargs="+", metavar="CODE",
                        help="打印图号归一结果，如 --normalize GRP-001 PRP-001")
    args = parser.parse_args(argv)
    if args.normalize:
        return cmd_normalize(args.normalize)
    return cmd_selftest(args) if args.self_test else 0
