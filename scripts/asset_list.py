#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""asset_list.py — 资产清单真源（结构化 JSON）与接线单投影。

口径（Asset-First）：
    清单是结构化真源 → 04-素材接线单.md 是它的确定性投影 → 分镜只读接线单。

本模块只做四件事，不调模型、不调出图、不读剧本：
1. 读写 `<项目>/assets/.asset_list.json`（原子写、内容不变不落盘）；
2. 图号发号与实体归一（`CHR-/SCN-/PRP-`，编号项目内全局唯一）；
3. 读取视图与状态派生（待出图 / 已出图 / 沿用第 N 集）；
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

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from drama_format import entity_core, norm_name  # noqa: E402
import fsio  # noqa: E402  文件读写唯一实现（叶子模块，不拉起任何业务依赖）

# ─────────────── 常量 ───────────────
LIST_DIR = "assets"
LIST_FILENAME = ".asset_list.json"
WIRING_FILENAME = "04-素材接线单.md"
MODEL_DIR = "model"

CODE_RE = re.compile(r"^(CHR|SCN|PRP|GRP)-(\d{3})(-S(\d+))?$")
# 「看起来像图号」的宽口径：只用来区分表头/说明行与真正的图号行。
# 表头（`图号` / `顺序` / `集`）与 ② 投喂表的 `Image 1` 不匹配，静默跳过；
# 匹配到的才进一步判 PRP/PROP/三位号段，避免把整张表报成「图号不合规」。
CODE_LIKE_RE = re.compile(r"^[A-Z]{2,5}-\d{1,4}(-S\d+)?$")
# `GRP-` 是群像资产卡（家丁/弟子/侍卫队）：和角色一样「锁长相、跨段复用」，只是不指定个体。
# 它必须进清单，否则接线单的 GRP 行迁移不进来、发号也接不上（asset-prompts.md §六 图号约定）。
KIND_OF_PREFIX = {"CHR": "character", "SCN": "scene", "PRP": "prop", "GRP": "group"}
PREFIX_OF_KIND = {v: k for k, v in KIND_OF_PREFIX.items()}
# 群像排在角色之后、场景之前：它是「人物类」资产（锁长相、按身份复用），
# 与角色卡一起看更顺；scene/prop 之间的相对次序不变（1→2、2→3，不改变既有排序语义）。
KIND_ORDER = {"character": 0, "group": 1, "scene": 2, "prop": 3}
DEFAULT_PURPOSE = {"character": "角色", "scene": "场景", "prop": "道具", "group": "群像"}

# 接线单「只控制什么 / 不控制什么」两列的按类型默认值（数据字段为空时兜底）。
# 这是**投影默认值**，不是硬编码在渲染器里的常量：清单条目上的同名字段一旦有值就覆盖它。
DEFAULT_CONTROLS = {
    "character": "脸型骨相、发型、服制",
    "scene": "空间结构、固定物件位置、光源方向",
    "prop": "外观、材质、颜色、尺寸",
    "group": "统一制式、人数上限、配色与年龄段",
}
DEFAULT_NOT_CONTROLS = {
    "character": "姿态、表情、景别、光照",
    "scene": "人物、剧情动作、雾浓度与天气",
    "prop": "手持方式、光效、人物",
    "group": "个体长相、具体站位、表情动作",
}
ALLOWED_SOURCES = ("rule", "model", "manual")

# 清单只由提取生成（C-ASSET-NOMANUAL@1）：更新接口不再发号新增。
# 这条文案是契约的一部分，前端照原样展示，改动必须同步契约。
EDIT_NO_MANUAL_MSG = ("资产清单只由提取生成，不支持手动新增；"
                      "要补一条请确认剧本里有它再重新提取")

# 接线单状态列的既有写法（画廊与既有解析只认这一列的位置，不认具体措辞）
STATUS_READY = "✅ 已出图"
STATUS_PENDING = "⏳ 待出图"

# 图片存在性扫描：目录与扩展名与 `studio_server.get_asset_images` 同口径。
# 本模块不能反向 import studio_server（会成环），所以只复制「有没有图」这一条判断；
# 图种分类（母图/三视图/变体）仍由 studio_server 负责。
IMAGE_SCAN_DIRS = ("assets/ref", "assets/img", "assets/图")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")

# 接线单表头：前 5 个数据格的位置是**跨模块契约**——`build_h3.parse_alias_rows` 读第 5 格
# （别名），`studio_server` / `check_delivery` 也按 1~4 格取图号/名称/用途/状态。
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


def _read_text(path: str) -> str:
    return fsio.read_text(path, swallow_decode=True)


def _write_atomic(path: str, text: str) -> None:
    """原子写：实现在 `fsio.write_atomic`（全项目唯一口径）。

    保留本名是因为自检会 patch 它来验证「内容未变不落盘」。
    """
    fsio.write_atomic(path, text)


def _write_if_changed(path: str, new_text: str) -> bool:
    """内容没变不落盘；空结果不覆盖非空原文件；变更走原子替换。"""
    old_text = _read_text(path)
    if new_text == old_text:
        return False
    if not new_text.strip() and old_text.strip():
        raise RuntimeError("%s 的结果为空，原文件非空：拒绝覆盖" % path)
    _write_atomic(path, new_text)
    return True


def empty_list() -> Dict[str, Any]:
    """空清单。每次返回新对象，调用方可以放心改。"""
    return {"version": 1, "revision": 0, "referenced_eps": [], "items": []}


def _as_positive_int(value: Any) -> Optional[int]:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n >= 1 else None


def _sorted_eps(values: Iterable[Any]) -> List[int]:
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
    first_ep = _as_positive_int(raw.get("first_ep"))
    if first_ep is None:
        return None
    episodes = _sorted_eps(raw.get("episodes"))
    if first_ep not in episodes:
        episodes = sorted(set(episodes) | {first_ep})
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
        "first_ep": first_ep,
        "episodes": episodes,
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
        "referenced_eps": referenced_eps(raw),
        "items": items,
    }, notes


def _strip_internal(data: Dict[str, Any]) -> Dict[str, Any]:
    """写盘前剥掉以下划线开头的内部键（如 `_notes`），磁盘形状保持契约。"""
    out = copy.deepcopy(data)
    for key in [k for k in out if str(k).startswith("_")]:
        out.pop(key, None)
    return out


# ─────────────── 读写 ───────────────
def load_list(project: str) -> Dict[str, Any]:
    """读清单；文件缺失/损坏/形状不符 → 空清单，绝不抛异常。

    分镜门据此判「无清单」：这里抛异常会把「还没整理资产」变成 500，
    用户看到的就不再是「先去资产清单步骤」这句可照做的提示。
    """
    path = _list_path(project)
    if not os.path.isfile(path):
        return empty_list()
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError, TypeError):
        return empty_list()
    data, notes = _normalize_list(raw)
    if notes:
        data["_notes"] = notes
    return data


def list_diagnostics(project: str) -> Dict[str, Any]:
    """清单读取诊断：把「文件缺失 / 读不出条目 / 内容为空」在计数上分开。

    与 ``load_list`` 同一口径（同样吞异常、同样走 ``_normalize_list`` 归一），
    额外带回原始条目数、可用条目数与跳过的行数。``list_state``：
    ``missing`` = 文件不存在；``unreadable`` = 文件在、但一条都解析不出来；
    ``ok`` = 结构合法（可能本来就是空清单）。
    """
    path = _list_path(project)
    if not os.path.isfile(path):
        return {"list_state": "missing", "registry_items": 0, "parsed_rows": 0,
                "skipped_rows": 0, "notes": []}
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError, TypeError) as exc:
        return {"list_state": "unreadable", "registry_items": 0, "parsed_rows": 0,
                "skipped_rows": 0,
                "notes": ["清单读取失败（%s）" % exc.__class__.__name__]}
    data, notes = _normalize_list(raw)
    raw_items = raw.get("items") if isinstance(raw, dict) else None
    registry_items = len(raw_items) if isinstance(raw_items, list) else 0
    parsed_rows = len(data.get("items") or [])
    return {
        "list_state": "unreadable" if registry_items and not parsed_rows else "ok",
        "registry_items": registry_items,
        "parsed_rows": parsed_rows,
        "skipped_rows": max(0, registry_items - parsed_rows),
        "notes": notes,
    }


def save_list(project: str, data: Dict[str, Any]) -> int:
    """原子写盘并返回新 revision（每次写盘 +1，用于并发冲突检测）。"""
    clean = _strip_internal(data if isinstance(data, dict) else empty_list())
    normalized, _notes = _normalize_list(clean)
    # revision 以磁盘与内存的较大值 +1：跨请求读改写时号只增不减。
    disk = load_list(project)
    current = max(int(normalized.get("revision") or 0), int(disk.get("revision") or 0))
    normalized["revision"] = current + 1
    normalized["version"] = 1
    text = json.dumps(normalized, ensure_ascii=False, indent=2) + "\n"
    path = _list_path(project)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    _write_if_changed(path, text)
    data.clear()
    data.update(normalized)
    data["_notes"] = list(_notes)
    return normalized["revision"]


# ─────────────── 引用锚点（原 locked_eps） ───────────────
REFERENCED_KEY = "referenced_eps"
# 旧字段只读兼容：迁移前写下的文件不改一字也能读成同一个集合。
LEGACY_REFERENCED_KEY = "locked_eps"


def referenced_eps(data: Mapping[str, Any]) -> List[int]:
    """清单里「已冻结为引用锚点」的集号。

    语义（P3 改义）：这一集的资产已经被下游（分镜 / 出图）引用，或由用户在清单页
    显式冻结。它**不是**「这一集禁止再提取」：提取走 `merge_extracted`，同 core 的
    实体只追加出场集、不改 name/code/description，重复提取本身就幂等。
    读盘优先新字段 `referenced_eps`，缺省时回退旧字段 `locked_eps`。
    """
    if not isinstance(data, Mapping):
        return []
    value = data.get(REFERENCED_KEY)
    if value is None:
        value = data.get(LEGACY_REFERENCED_KEY)
    return _sorted_eps(value)


def is_referenced(data: Mapping[str, Any], ep: Any) -> bool:
    """本集是否在引用锚点里（接口响应仍叫 `locked`，字段名不改契约）。"""
    n = _as_positive_int(ep)
    return n is not None and n in referenced_eps(data)


def mark_referenced(project: str, ep: Any) -> bool:
    """把本集并入引用锚点（出分镜成功时自动登记）。已在内返回 False（幂等）。"""
    n = _as_positive_int(ep)
    if n is None:
        return False
    data = load_list(project)
    if n in referenced_eps(data):
        return False
    data[REFERENCED_KEY] = sorted(set(referenced_eps(data)) | {n})
    save_list(project, data)
    render_wiring_sheet(project, data)
    return True


def unmark_referenced(project: str, ep: Any) -> bool:
    """从引用锚点里撤掉本集（幂等）；已出分镜的提示由调用方负责。"""
    n = _as_positive_int(ep)
    if n is None:
        return False
    data = load_list(project)
    current = referenced_eps(data)
    if n not in current:
        return False
    data[REFERENCED_KEY] = [x for x in current if x != n]
    save_list(project, data)
    render_wiring_sheet(project, data)
    return True


# ─────────────── 分镜失效标记（资产变更的影响面） ───────────────
STALE_DIR = ".studio"
STALE_FILENAME = "storyboard-stale.json"
STALE_REASON_ASSETS = "assets_changed"


def _stale_path(project: str) -> str:
    return os.path.join(str(project or ""), STALE_DIR, STALE_FILENAME)


def storyboard_episodes(project: str) -> List[int]:
    """已有分镜骨架的集号（`model/ep-NNN.json` 存在者）。"""
    return _storyboard_episodes(project)


def storyboard_shot_count(project: str, ep: Any) -> int:
    """该集骨架里的镜头总数；读不出就按 0，绝不抛异常。"""
    n = _as_positive_int(ep)
    if n is None:
        return 0
    path = os.path.join(str(project or ""), MODEL_DIR, "ep-%03d.json" % n)
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError, TypeError):
        return 0
    return _count_shots(raw)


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
    """读失效标记：`{集号: {shots, reason, asset_revision, marked_at}}`。"""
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
    """接口用形状：只回仍在磁盘上真存在的分镜集，避免名单与文件脱节。"""
    entries = load_stale(project)
    existing = set(_storyboard_episodes(project))
    return {str(ep): entry for ep, entry in entries.items() if ep in existing}


def mark_stale(project: str, ep: Any, revision: Any = 0) -> Optional[Dict[str, Any]]:
    """本集已有分镜且资产内容变了 → 落失效标记并返回该条；没有分镜返回 None。"""
    n = _as_positive_int(ep)
    if n is None or n not in _storyboard_episodes(project):
        return None
    entry = {"shots": storyboard_shot_count(project, n),
             "reason": STALE_REASON_ASSETS,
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


def clear_stale(project: str, ep: Any) -> bool:
    """重出分镜成功后清掉本集失效标记；本来就没有返回 False。"""
    n = _as_positive_int(ep)
    if n is None:
        return False
    entries = load_stale(project)
    if n not in entries:
        return False
    entries.pop(n)
    _save_stale(project, entries)
    return True


def ep_signature(data: Mapping[str, Any], ep: Any) -> str:
    """本集在清单里的内容指纹，用来判「这次提取有没有真改到东西」。

    只看这一集可见的字段（图号 / 名称 / 描述 / 别名 / 用途），因此同 core 只追加
    出场集的幂等合并不会造出假变更；新增条目或改描述会。
    """
    n = _as_positive_int(ep) or 1
    rows: List[List[Any]] = []
    for item in (data or {}).get("items") or []:
        if not isinstance(item, Mapping):
            continue
        episodes = _sorted_eps(item.get("episodes"))
        first_ep = _as_positive_int(item.get("first_ep"))
        if n not in episodes and first_ep != n:
            continue
        rows.append([str(item.get("code") or ""),
                     str(item.get("name") or ""),
                     str(item.get("description") or ""),
                     sorted(_norm_aliases(item.get("aliases"))),
                     str(item.get("purpose") or "")])
    rows.sort(key=lambda row: row[0])
    raw = json.dumps(rows, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def change_impact(project: str, ep: Any, before_sig: str, after_sig: str,
                  revision: Any = 0) -> Optional[Dict[str, Any]]:
    """内容真的变了、且本集已有分镜 → 返回影响面并落失效标记；否则 None。"""
    if before_sig == after_sig:
        return None
    entry = mark_stale(project, ep, revision)
    if entry is None:
        return None
    return {"has_storyboard": True,
            "shots": entry["shots"],
            "stale": True,
            "asset_revision": entry["asset_revision"],
            "reason": entry["reason"]}


# ─────────────── 发号与匹配 ───────────────
def next_code(data: Dict[str, Any], kind: str) -> str:
    """接续同类最大号 +1（含 `-S` 派生行占用的号段）。"""
    prefix = PREFIX_OF_KIND.get(str(kind or "").strip().lower())
    if not prefix:
        raise ValueError("未知资产类型：%r（只支持 character/group/scene/prop）" % (kind,))
    max_num = 0
    for item in (data or {}).get("items") or []:
        match = CODE_RE.match(str(item.get("code") or "").strip().upper())
        if match and match.group(1) == prefix:
            max_num = max(max_num, int(match.group(2)))
    return "%s-%03d" % (prefix, max_num + 1)


def find_by_core(data: Dict[str, Any], kind: str, name: str) -> Optional[Dict[str, Any]]:
    """按实体核心名找已登记条目（同 core 优先基态，其次派生）。"""
    core = entity_core(name)
    if not core:
        return None
    derived = None
    for item in (data or {}).get("items") or []:
        if item.get("kind") != kind or item.get("core") != core:
            continue
        if _is_derived_code(item.get("code", "")):
            derived = derived or item
        else:
            return item
    return derived


# 增量提取只认这三类已有实体：`GRP-` 群像没有个体长相，不做识别锚点。
INDEX_KINDS = {"CHR": "character", "SCN": "scene", "PRP": "prop"}
INDEX_ANCHOR_LIMIT = 80


def known_entity_index(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """台账 → 「已知实体 + 识别锚点」只读索引（C-ASSET-IDX@1）。

    只读：不修改 `data`。非法输入与非法条目一律跳过而不是报错——
    consumer 拿到空列表就会回退整集提示词。
    """
    if not isinstance(data, dict):
        return []
    items = data.get("items")
    if not isinstance(items, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip().upper()
        kind = INDEX_KINDS.get(code.split("-")[0])
        if not kind:
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        anchor = str(item.get("description") or "").strip()[:INDEX_ANCHOR_LIMIT] or name
        out.append({
            "kind": kind,
            "code": code,
            "name": name,
            "aliases": _norm_aliases(item.get("aliases")),
            "anchor": anchor,
        })
    return out


def _match_item(data: Dict[str, Any], kind: str, name: str,
                aliases: Sequence[str] = ()) -> Optional[Dict[str, Any]]:
    """匹配优先级：core → aliases → norm_name 全等。只做归一全等，不做包含匹配。"""
    target_core = entity_core(name)
    target_norm = norm_name(name)
    alias_keys = {norm_name(a) for a in aliases if norm_name(a)}
    if not target_core and not target_norm:
        return None
    candidates = [it for it in (data or {}).get("items") or [] if it.get("kind") == kind]
    # 1) core 全等
    for item in candidates:
        if target_core and item.get("core") == target_core:
            return item
    # 2) 别名命中（提取到的写入别名，或清单里已登记的别名）
    for item in candidates:
        keys = {norm_name(x) for x in (item.get("aliases") or []) if norm_name(x)}
        if alias_keys & keys or target_norm in keys:
            return item
    # 3) 名称归一全等
    for item in candidates:
        if target_norm and norm_name(item.get("name")) == target_norm:
            return item
    return None


# ─────────────── 状态与视图 ───────────────
def asset_state_of(has_image: bool, first_ep: int, ep: int) -> str:
    """状态是读取时按集派生的，不落盘：`pending` / `ready` / `inherited`。"""
    try:
        first_ep = int(first_ep)
        ep = int(ep)
    except (TypeError, ValueError):
        return "pending"
    if has_image and ep > first_ep:
        return "inherited"
    if has_image:
        return "ready"
    return "pending"


def has_asset_image(project: str, code: str) -> bool:
    """该图号是否已有任何图片（母图/三视图/变体任一）。

    与 `studio_server.get_asset_images` 的「有没有图」判定同口径：同三个目录、
    同扩展名、同 code 前缀规则（`CODE`、`CODE_`、`CODE-`、`CODE.`）。
    """
    code_clean = str(code or "").strip().upper()
    if not code_clean:
        return False
    for rel in IMAGE_SCAN_DIRS:
        directory = os.path.join(str(project or ""), *rel.split("/"))
        if not os.path.isdir(directory):
            continue
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        for filename in names:
            if filename.startswith("."):
                continue
            lower = filename.lower()
            if not any(lower.endswith(ext) for ext in IMAGE_EXTS):
                continue
            stem = os.path.splitext(filename)[0].upper()
            if (stem == code_clean
                    or stem.startswith(code_clean + "_")
                    or stem.startswith(code_clean + "-")
                    or stem.startswith(code_clean + ".")):
                return True
    return False


def list_item_views(project: str, data: Dict[str, Any], ep: int) -> List[Dict[str, Any]]:
    """清单 → 接口返回的条目视图（状态按请求集派生）。"""
    try:
        ep = max(1, int(ep))
    except (TypeError, ValueError):
        ep = 1
    views: List[Dict[str, Any]] = []
    items = sorted((data or {}).get("items") or [], key=_code_sort_key)
    for item in items:
        has_image = has_asset_image(project, item.get("code", ""))
        state = asset_state_of(has_image, int(item.get("first_ep") or 1), ep)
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
            "first_ep": int(item.get("first_ep") or 1),
            "episodes": list(item.get("episodes") or []),
            "source": item.get("source", "manual"),
            "state": state,
            "inherit_from_ep": int(item.get("first_ep") or 1) if state == "inherited" else None,
            "has_image": bool(has_image),
        })
    return views


# ─────────────── 变更守卫 ───────────────
def guard_edit(data: Dict[str, Any], before: Dict[str, Any]) -> Optional[str]:
    """被锁定集引用的图号被删除或改号 → 返回中文原因；否则 None。

    判定不看磁盘分镜文件：只看 `episodes ∩ referenced_eps`（契约 2.2(b) 的简化判定），
    避免解析模型 JSON。
    """
    locked = set(referenced_eps(data))
    before_items = [it for it in (before or {}).get("items") or [] if isinstance(it, dict)]
    after_codes = {it.get("code") for it in (data or {}).get("items") or []
                   if isinstance(it, dict)}
    for item in before_items:
        code = str(item.get("code") or "")
        if not code or code in after_codes:
            continue
        occupied = sorted(set(_sorted_eps(item.get("episodes"))) & locked)
        if occupied:
            return "图号 %s 已被第 %d 集锁定引用，不能删除或改号" % (code, occupied[0])
    return None


# ─────────────── 编辑（update 接口的内部实现） ───────────────
def apply_edit(data: Dict[str, Any], ep: int, items: Any) -> Tuple[Optional[Dict[str, Any]],
                                                                  List[str], Optional[str]]:
    """把前端回传的完整数组归一成新清单。

    回传值只作为「用户意图」，后端保留/重算关键字段：
    - 只接受磁盘上已有图号的条目：`code` 为空或不在旧清单里 → 整体拒绝
      （`C-ASSET-NOMANUAL@1`，清单的新增入口只有 `merge_extracted` 的提取路径）；
    - `code`、`kind`、`first_ep` 对已存在条目保留旧值；
    - `episodes` 只增不减；
    - `core` 由 `entity_core(name)` 重算；
    - 删除或改号被锁定集引用的图号 → 拒绝（`guard_edit`）。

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
        first_ep = int(old.get("first_ep") or 1)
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

        old_eps = _sorted_eps(old.get("episodes")) if old else []
        new_eps = _sorted_eps(raw.get("episodes"))
        episodes = sorted(set(old_eps) | set(new_eps) | {first_ep})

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
            "first_ep": first_ep,
            "episodes": episodes,
            "source": source,
            "updated_at": _now_iso(),
        }
        out.append(item)

        if old.get("name") != name:
            notes.append("改名 %s：%s → %s" % (code, old.get("name", ""), name))

    after = {
        "version": 1,
        "revision": int(before.get("revision") or 0),
        "referenced_eps": referenced_eps(before),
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


# ─────────────── 提取合并 ───────────────
def merge_extracted(data: Dict[str, Any],
                    ep: int,
                    extracted: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """把一次提取结果并入清单。

    - 同 core 的实体只追加出场集，不改 `name/code/description/first_ep/purpose`；
    - 首次出现写入描述与首次集；
    - 状态版（如「叶飞·重伤」）登记成 `CHR-001-S1` 派生行，不新发基态号；
    - 重复提取幂等：只追加集号，第二次不改描述、不新增条目。
    """
    result = copy.deepcopy(data if isinstance(data, dict) else empty_list())
    result.setdefault("items", [])
    result.setdefault("referenced_eps", referenced_eps(data))
    result.setdefault("revision", 0)
    result["version"] = 1
    try:
        current_ep = max(1, int(ep))
    except (TypeError, ValueError):
        current_ep = 1
    notes: List[str] = []

    from drama_format import is_state_variant  # 派生判定与 build_assets 同一把尺

    def _description_of(kind: str, candidate: Dict[str, Any]) -> str:
        if kind == "character":
            return str(candidate.get("appearance") or "").strip()
        if kind == "scene":
            parts = [str(candidate.get("lighting") or "").strip(),
                     str(candidate.get("mood") or "").strip()]
            return "；".join(p for p in parts if p)
        return str(candidate.get("material") or "").strip()

    groups = (("character", "characters"), ("scene", "scenes"), ("prop", "props"))
    for kind, key in groups:
        candidates = extracted.get(key) if isinstance(extracted, dict) else None
        if not isinstance(candidates, list):
            continue
        batch_cores = set()
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            name = str(candidate.get("name") or "").strip()
            core = entity_core(name)
            if not core:
                continue
            aliases = _norm_aliases(candidate.get("aliases"))
            source = str(candidate.get("source") or "rule").strip().lower()
            if source not in ALLOWED_SOURCES:
                source = "rule"

            # 状态变体优先于普通 core 匹配：同 core 已有基态时，
            # 「叶飞·重伤」要派生成 CHR-001-S1，而不是并进基态变成同一条。
            if is_state_variant(name):
                base = find_by_core(result, kind, name)
                if base is not None and not _is_derived_code(base.get("code", "")):
                    target_norm = norm_name(name)
                    sibling = next(
                        (it for it in result["items"]
                         if it.get("kind") == kind and it.get("core") == core
                         and _is_derived_code(it.get("code", ""))
                         and norm_name(it.get("name")) == target_norm), None)
                    if sibling is not None:
                        before_eps = list(sibling.get("episodes") or [])
                        sibling["episodes"] = sorted(set(before_eps) | {current_ep})
                        sibling["updated_at"] = _now_iso()
                        if current_ep not in before_eps:
                            notes.append("%s %s 出场集 += %d"
                                         % (sibling.get("code"), sibling.get("name"),
                                            current_ep))
                        continue
                    siblings = [it for it in result["items"]
                                if it.get("kind") == kind
                                and it.get("core") == core
                                and _is_derived_code(it.get("code", ""))]
                    derived_no = max([int(CODE_RE.match(it["code"]).group(4) or 0)
                                      for it in siblings] or [0]) + 1
                    code = "%s-S%d" % (base.get("code"), derived_no)
                    result["items"].append({
                        "code": code, "kind": kind, "name": name, "core": core,
                        "aliases": aliases,
                        "purpose": str(candidate.get("role_tag") or "").strip()
                                   or base.get("purpose") or _default_purpose(kind),
                        "controls": default_controls(kind),
                        "not_controls": default_not_controls(kind),
                        "description": _description_of(kind, candidate),
                        "first_ep": current_ep, "episodes": [current_ep],
                        "source": source, "updated_at": _now_iso(),
                    })
                    notes.append("%s 派生状态版 %s（不新发基态号）" % (base.get("code"), code))
                    continue

            matched = _match_item(result, kind, name, aliases)
            if matched is not None:
                before_eps = list(matched.get("episodes") or [])
                matched["episodes"] = sorted(set(before_eps) | {current_ep})
                if _norm_aliases(matched.get("aliases")) != aliases and aliases:
                    matched["aliases"] = _norm_aliases(
                        list(matched.get("aliases") or []) + aliases)
                matched["updated_at"] = _now_iso()
                if current_ep not in before_eps:
                    notes.append("%s %s 出场集 += %d"
                                 % (matched.get("code"), matched.get("name"), current_ep))
                continue


            if core in batch_cores:
                continue
            batch_cores.add(core)
            code = next_code(result, kind)
            result["items"].append({
                "code": code, "kind": kind, "name": name, "core": core,
                "aliases": aliases,
                "purpose": str(candidate.get("role_tag") or "").strip()
                           or _default_purpose(kind),
                "controls": default_controls(kind),
                "not_controls": default_not_controls(kind),
                "description": _description_of(kind, candidate),
                "first_ep": current_ep, "episodes": [current_ep],
                "source": source, "updated_at": _now_iso(),
            })
            notes.append("新增 %s %s" % (code, name))

    result["items"].sort(key=_code_sort_key)
    return result, notes


def mark_episode_appearances(project: str, ep: int, names: Sequence[str]) -> List[str]:
    """分镜成功后登记本集出场：只把集号追加进 `episodes`，不改任何其它字段。"""
    data = load_list(project)
    if not data.get("items"):
        return []
    try:
        current_ep = max(1, int(ep))
    except (TypeError, ValueError):
        current_ep = 1
    wanted = {entity_core(str(n or "")) for n in (names or [])}
    wanted.discard("")
    if not wanted:
        return []
    changes: List[str] = []
    touched = False
    for item in data["items"]:
        if item.get("core") not in wanted:
            continue
        episodes = _sorted_eps(item.get("episodes"))
        if current_ep in episodes:
            continue
        item["episodes"] = sorted(set(episodes) | {current_ep})
        item["updated_at"] = _now_iso()
        touched = True
        changes.append("%s %s 出场集 += %d"
                       % (item.get("code"), item.get("name"), current_ep))
    if touched:
        save_list(project, data)
        # 状态/备注列可能随图片与集号变化，投影同步刷新（唯一写入者仍是本函数）
        render_wiring_sheet(project, data)
    return changes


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


def _wiring_render_ep(data: Dict[str, Any]) -> int:
    locked = referenced_eps(data)
    if locked:
        return locked[-1]
    episodes: List[int] = []
    for item in (data or {}).get("items") or []:
        episodes.extend(_sorted_eps(item.get("episodes")))
    return max(episodes) if episodes else 1


def _cell(value: Any) -> str:
    """表格单元格：竖线换成斜杠、换行压成空格，避免把一行撑成两行。"""
    return str(value or "").replace("|", "/").replace("\r", " ").replace("\n", " ").strip()


def _wiring_rows(project: str, data: Dict[str, Any], render_ep: int) -> List[str]:
    rows: List[str] = []
    for item in sorted((data or {}).get("items") or [], key=_code_sort_key):
        code = str(item.get("code") or "").strip()
        if not CODE_RE.match(code):
            continue
        has_image = has_asset_image(project, code)
        status = STATUS_READY if has_image else STATUS_PENDING
        first_ep = int(item.get("first_ep") or 1)
        note = ("沿用第 %d 集" % first_ep) if first_ep < render_ep else "首见本集"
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
    render_ep = _wiring_render_ep(data)
    rows = _wiring_rows(project, data, render_ep)
    old_text = _read_text(path)
    if os.path.isfile(path) and old_text.strip():
        new_text = _render_into(old_text, rows)
    else:
        new_text = _skeleton(project) + "\n".join(rows) + ("\n" if rows else "")
    if new_text.strip() == old_text.strip():
        return []
    _write_atomic(path, new_text)
    return ["接线单已同步：%d 条资产" % len(rows)]


# ─────────────── 存量迁移 ───────────────
def _wiring_asset_rows(project: str) -> Tuple[List[Dict[str, str]], List[str]]:
    """读接线单 ① 表 → 可迁移条目 + 跳过说明。"""
    rows: List[Dict[str, str]] = []
    notes: List[str] = []
    path = _wiring_path(project)
    if not os.path.isfile(path):
        return rows, notes
    text = _read_text(path)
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
            # 表头（「图号」「顺序」「集」）、说明行、② 投喂表的 `Image 1` 行：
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


def _storyboard_episodes(project: str) -> List[int]:
    episodes = []
    pattern = re.compile(r"^ep-(\d{3})\.json$")
    for path in glob.glob(os.path.join(str(project or ""), MODEL_DIR, "ep-*.json")):
        match = pattern.match(os.path.basename(path))
        if match:
            episodes.append(int(match.group(1)))
    return sorted(set(episodes))


def migrate_from_wiring(project: str) -> Tuple[Dict[str, Any], bool, List[str]]:
    """存量接线单 → 清单（仅当清单为空时执行）。

    - `first_ep=1`、`episodes=[1]`、`source="manual"`、`description=""`；
    - 脏行跳过并写进 notes，绝不因此让迁移失败；
    - 迁移后 `referenced_eps` = 已有分镜的集号（`model/ep-NNN.json` 存在者）。
    """
    data = load_list(project)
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
            "first_ep": 1,
            "episodes": [1],
            "source": "manual",
            "updated_at": _now_iso(),
        })

    if not items:
        return data, False, list(data.get("_notes") or []) + notes

    migrated = {
        "version": 1,
        "revision": int(data.get("revision") or 0),
        "referenced_eps": _storyboard_episodes(project),
        "items": sorted(items, key=_code_sort_key),
    }
    notes.insert(0, "已从接线单迁移 %d 条资产" % len(items))
    return migrated, True, notes


# ─────────────── 自检 ───────────────
def cmd_selftest(_args: Any = None) -> int:
    """清单内核的自检：发号、归一、合并、状态、锁定守卫、接线单投影、存量迁移。"""
    import shutil
    import tempfile

    root = tempfile.mkdtemp(prefix="asset-list-selftest-")
    try:
        project = os.path.join(root, "drama")
        os.makedirs(os.path.join(project, "assets", "ref"), exist_ok=True)
        os.makedirs(os.path.join(project, "model"), exist_ok=True)

        # 1) 缺失文件 → 空清单；保存原子写且 revision +1
        empty = load_list(project)
        assert empty == empty_list(), empty
        data = empty_list()
        data["items"] = [{
            "code": "CHR-001", "kind": "character", "name": "林晚",
            "purpose": "主角", "description": "三十岁上下", "first_ep": 1,
            "episodes": [1], "source": "manual",
        }]
        rev1 = save_list(project, data)
        assert rev1 == 1, rev1
        assert os.path.isfile(os.path.join(project, "assets", ".asset_list.json"))
        loaded = load_list(project)
        assert loaded["items"][0]["core"] == "林晚", loaded
        assert loaded["revision"] == 1, loaded
        rev2 = save_list(project, loaded)
        assert rev2 == 2, rev2

        # 2) next_code 接续最大号（派生行占号段但不占基态号）
        probe = {"items": [{"code": "CHR-001"}, {"code": "CHR-002-S1"}]}
        assert next_code(probe, "character") == "CHR-003", next_code(probe, "character")
        assert next_code({"items": []}, "scene") == "SCN-001"
        # 群像 GRP 已纳入同一套归一/发号口径（T3）
        assert CODE_RE.match("GRP-001"), "GRP-001 必须能归一"
        assert next_code({"items": [{"code": "GRP-002"}]}, "group") == "GRP-003"
        assert next_code({"items": []}, "group") == "GRP-001"

        # 3) merge_extracted：三种写法只留一条；重复提取幂等
        merged, _notes = merge_extracted(empty_list(), 1, {
            "characters": [
                {"name": "林晚", "role_tag": "主角", "appearance": "清瘦",
                 "aliases": ["小晚"]},
                {"name": "林晚（哭）", "role_tag": "", "appearance": "", "aliases": []},
                {"name": "小晚", "role_tag": "", "appearance": "", "aliases": []},
            ],
            "scenes": [{"name": "民政局门口", "lighting": "阴天", "mood": "压抑"}],
            "props": [{"name": "户口本", "material": "纸质"}],
        })
        chars = [it for it in merged["items"] if it["kind"] == "character"]
        assert len(chars) == 1, chars
        assert chars[0]["code"] == "CHR-001" and chars[0]["description"] == "清瘦", chars
        again, _ = merge_extracted(copy.deepcopy(merged), 1, {
            "characters": [{"name": "林晚", "role_tag": "", "appearance": "不该覆盖",
                            "aliases": []}],
            "scenes": [], "props": [],
        })
        assert len(again["items"]) == len(merged["items"]), again["items"]
        assert [it for it in again["items"] if it["code"] == "CHR-001"][0]["description"] == "清瘦"

        # 第 3 集出现状态版 → 派生 -S1，不新发基态号
        ep3, _ = merge_extracted(copy.deepcopy(merged), 3, {
            "characters": [{"name": "林晚·重伤", "role_tag": "", "appearance": "面色苍白",
                            "aliases": []}],
            "scenes": [], "props": [],
        })
        assert any(it["code"] == "CHR-001-S1" for it in ep3["items"]), ep3["items"]
        assert not any(it["code"] == "CHR-002" and it["kind"] == "character"
                       for it in ep3["items"]), ep3["items"]
        base = [it for it in ep3["items"] if it["code"] == "CHR-001"][0]
        assert base["description"] == "清瘦", base

        # 4) 状态派生
        assert asset_state_of(True, 1, 3) == "inherited"
        assert asset_state_of(True, 3, 3) == "ready"
        assert asset_state_of(False, 1, 3) == "pending"

        # 5) guard_edit：删除被锁定集引用的图号 → 中文原因
        locked = copy.deepcopy(merged)
        locked["referenced_eps"] = [1]
        after = copy.deepcopy(locked)
        after["items"] = [it for it in after["items"] if it["code"] != "CHR-001"]
        reason = guard_edit(after, locked)
        assert reason and "CHR-001" in reason and "第 1 集" in reason, reason
        ok_after = copy.deepcopy(locked)
        ok_after["items"][0]["description"] = "改了一段描述"
        assert guard_edit(ok_after, locked) is None

        # 5b) update 走同一条守卫：删除已锁定集引用的条目必须拒绝，且不动磁盘
        _edited, _edit_notes, edit_error = apply_edit(copy.deepcopy(locked), 1, [
            {"code": "SCN-001", "kind": "scene", "name": "民政局门口", "episodes": [1]},
        ])
        assert edit_error and "CHR-001" in edit_error and "不能删除或改号" in edit_error, edit_error

        # 5c) 新建接线单骨架自带「资产契约：v2」——新项目开局即进 9 格契约，
        #     不靠模型自觉写声明（否则 check_delivery 的 FAIL 门会退化成 WARN）。
        fresh = os.path.join(root, "fresh")
        os.makedirs(os.path.join(fresh, "assets", "ref"), exist_ok=True)
        assert render_wiring_sheet(fresh, empty_list()), "空清单也应落一份接线单骨架"
        fresh_text = _read_text(os.path.join(fresh, "04-素材接线单.md"))
        assert "资产契约：v2" in fresh_text, fresh_text
        import check_delivery
        assert check_delivery.CONTRACT_V2_WIRING_RE.search(fresh_text), fresh_text
        assert fresh_text.index("资产契约：v2") < fresh_text.index("## ① 图号台账"), \
            "契约声明必须在表体之前：_render_into 只替换表体，声明要留在章节外"

        # 6) render_wiring_sheet：只改 ① 表体，② 等章节逐字保留；内容不变不落盘
        wiring_path = os.path.join(project, "04-素材接线单.md")
        original = ("# 04-素材接线单 · 《测试剧》\n\n素材形态：M1\n\n"
                    "## ① 图号台账\n\n| 图号 | 名称 | 用途 | 状态 |\n|---|---|---|---|\n"
                    "| CHR-001 | 旧名字 | 旧用途 | 待出图 |\n\n"
                    "## ② 每段投喂清单\n\n| 顺序 | 图号 | 名称 |\n|---|---|---|\n"
                    "| Image 1 | CHR-001 | 林晚 |\n")
        _write_atomic(wiring_path, original)
        with open(os.path.join(project, "assets", "ref", "CHR-001_master.png"), "wb") as f:
            f.write(b"fake")
        render_data = copy.deepcopy(locked)
        render_data["referenced_eps"] = [3]   # 第 3 集锁定 → 第 1 集首见的资产显示「沿用」
        changes = render_wiring_sheet(project, render_data)
        assert changes, "首次渲染应有变更说明"
        rendered = _read_text(wiring_path)
        assert "## ② 每段投喂清单" in rendered and "| Image 1 | CHR-001 | 林晚 |" in rendered, rendered
        assert "✅ 已出图" in rendered and "沿用第 1 集" in rendered, rendered
        assert "| SCN-001 | 民政局门口 | 场景 |" in rendered, rendered
        before_digest = rendered
        assert render_wiring_sheet(project, render_data) == [], "内容未变不应再写盘"
        assert _read_text(wiring_path) == before_digest

        # 7) 存量迁移：脏行跳过、已有分镜集号成为锁定集
        legacy = os.path.join(root, "legacy")
        os.makedirs(os.path.join(legacy, "assets", "ref"), exist_ok=True)
        os.makedirs(os.path.join(legacy, "model"), exist_ok=True)
        _write_atomic(os.path.join(legacy, "04-素材接线单.md"),
                      "# 04-素材接线单 · 《存量》\n\n素材形态：M1\n\n## ① 图号台账\n\n"
                      "| 图号 | 名称 | 用途 | 状态 |\n|---|---|---|---|\n"
                      "| CHR-001 | 叶飞 | 主角 | ✅ |\n"
                      "| SCN-001 |  | 场景 | ✅ |\n"
                      "| XXX-001 | 坏号 | 场景 | ✅ |\n")
        _write_atomic(os.path.join(legacy, "model", "ep-001.json"), "{}\n")
        _write_atomic(os.path.join(legacy, "assets", "ref", "CHR-001_master.png"), "fake")
        migrated, did, notes = migrate_from_wiring(legacy)
        assert did and len(migrated["items"]) == 1, (did, migrated)
        assert migrated["referenced_eps"] == [1], migrated
        assert any("名称为空" in n for n in notes) and any("不合规" in n for n in notes), notes
        rev = save_list(legacy, migrated)
        assert rev == 1 and load_list(legacy)["referenced_eps"] == [1]
        render_wiring_sheet(legacy, load_list(legacy))
        views = list_item_views(legacy, load_list(legacy), 1)
        assert views[0]["state"] == "ready" and views[0]["has_image"] is True, views
        assert views[0]["inherit_from_ep"] is None, views

        # 7b) 旧六列台账（含别名与备注）迁移：别名列绝不能被移位，两列补在末尾
        legacy6 = os.path.join(root, "legacy6")
        os.makedirs(os.path.join(legacy6, "assets", "ref"), exist_ok=True)
        _write_atomic(os.path.join(legacy6, "04-素材接线单.md"),
                      "# 04-素材接线单 · 《旧六列》\n\n素材形态：M1\n\n## ① 图号台账\n\n"
                      "| 图号 | 名称 | 用途 | 状态 | 别名 | 备注 |\n|---|---|---|---|---|---|\n"
                      "| CHR-001 | 叶飞 | 主角 | ✅ | 小飞、杂役叶飞 | 沿用第 1 集 |\n"
                      "| GRP-001 | 宋府家丁 | 群像 | ⏳ | 家丁 | 首见本集 |\n")
        data6, migrated6, notes6 = migrate_from_wiring(legacy6)
        assert migrated6 and [it["code"] for it in data6["items"]] == ["CHR-001", "GRP-001"], data6
        chr6 = [it for it in data6["items"] if it["code"] == "CHR-001"][0]
        assert chr6["aliases"] == ["小飞", "杂役叶飞"], chr6
        # 读入时两列补空值（契约：旧稿不因缺列报错），写盘归一后才按类型补默认。
        assert chr6["controls"] == "" and chr6["not_controls"] == "", chr6
        assert [it for it in data6["items"] if it["code"] == "GRP-001"][0]["kind"] == "group"
        save_list(legacy6, data6)
        saved6 = [it for it in load_list(legacy6)["items"] if it["code"] == "CHR-001"][0]
        assert saved6["controls"] == DEFAULT_CONTROLS["character"], saved6
        assert saved6["not_controls"] == DEFAULT_NOT_CONTROLS["character"], saved6
        render_wiring_sheet(legacy6, load_list(legacy6))
        text6 = _read_text(os.path.join(legacy6, "04-素材接线单.md"))
        assert WIRING_HEADER in text6, text6
        assert ("| CHR-001 | 叶飞 | 主角 | ⏳ 待出图 | 小飞、杂役叶飞 | 首见本集 |"
                " 脸型骨相、发型、服制 | 姿态、表情、景别、光照 |") in text6, text6
        assert "| GRP-001 | 宋府家丁 | 群像 |" in text6, text6

        # 8) 分镜成功登记出场：只追加集号
        appears = mark_episode_appearances(legacy, 2, ["叶飞"])
        assert appears and "出场集 += 2" in appears[0], appears
        assert load_list(legacy)["items"][0]["episodes"] == [1, 2]
        assert load_list(legacy)["items"][0]["description"] == ""
        assert mark_episode_appearances(legacy, 2, ["叶飞"]) == []
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print("✓ asset_list self-test 通过（清单读写 / 发号接续 / 归一合并 / 状态派生 / "
          "锁定守卫 / 接线单投影（8 列契约列）/ 存量迁移（旧六列补列·别名不移位·GRP 可迁移）/ "
          "出场登记 / GRP 归一）")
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


if __name__ == "__main__":
    sys.exit(main())