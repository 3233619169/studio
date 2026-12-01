#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ref_manifest.py — 资产参考图清单 (ref-manifest@1) 与分段参考计划 (ref-plan@1).

为什么单独一个模块：图片是否「能投视频」不能靠目录里有没有文件来猜，
必须有一份可机检的资产层真源（母图 / R2 / S2 / 状态 / asset_only），
再由它派生每段、每模型的槽位计划。装配器、打包器、中心预览和机检都读同一份。

字段纪律（v4 §6）：
- master 是默认母图；refs 是 R2/S2/状态升级图；asset_only 是四格/三视图/九宫格/特写。
- video_ready 只有 true/false；false 不得进 ref_plan。
- status 只有 approved 才能 video_ready=true；文件不存在不得写假条目。
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

SCHEMA_MANIFEST = "ref-manifest@1"

MODELS = ("h3", "seedance25", "seedance20", "seedance25_flash")
MODEL_LIMITS = {"h3": 9, "seedance25": 30, "seedance20": 9, "seedance25_flash": 10}
VIDEO_MODEL_LABELS = {
    "h3": "MiniMax H3",
    "seedance25": "Seedance 2.5",
    "seedance20": "Seedance 2.0",
    "seedance25_flash": "Seedance 2.5 Flash",
}
ROLES = {
    "appearance", "state_view", "location", "location_reverse", "location_high",
    "full_body_proportion", "three_quarter", "back", "side",
    "prop_form", "crowd_uniform", "first_frame", "last_frame", "master_sheet",
}


def manifest_path(project_dir: str) -> str:
    return os.path.join(project_dir, "assets", "ref_manifest.json")


def save_manifest(project_dir: str, manifest: Dict[str, Any]) -> str:
    """已退役：请使用 `studio_core.asset_media` 作为 `ref_manifest` v2 唯一写者。"""
    raise RuntimeError("ref_manifest.save_manifest 已退役，请改用 studio_core.asset_media")


def drop_assets(project_dir: str, codes: Iterable[str]) -> List[str]:
    """从现有 v1 ref_manifest 删除指定图号；返回真正删掉的图号。"""
    wanted = {str(c or "").strip().upper() for c in (codes or [])}
    wanted.discard("")
    manifest = load_manifest(project_dir)
    if not manifest or not wanted:
        return []
    assets = manifest.get("assets") or {}
    dropped = [code for code in wanted if code in assets]
    for code in dropped:
        assets.pop(code, None)
    if dropped:
        from studio_core import fsio

        manifest["assets"] = assets
        manifest["updated_at"] = __import__("datetime").date.today().isoformat()
        fsio.atomic_json(manifest_path(project_dir), manifest)
    return dropped


def plan_dir(project_dir: str) -> str:
    return os.path.join(project_dir, ".studio", "ref-plans")


def plan_path(project_dir: str, chapter: int, segment: int, model: str) -> str:
    return os.path.join(plan_dir(project_dir), "ch-%03d-seg-%02d-%s.json" % (int(chapter), int(segment), model))


def load_manifest(project_dir: str) -> Optional[Dict[str, Any]]:
    path = manifest_path(project_dir)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    data.setdefault("schema", SCHEMA_MANIFEST)
    data.setdefault("project", os.path.basename(os.path.abspath(project_dir)))
    data.setdefault("assets", {})
    return data


def asset_entry(manifest: Optional[Dict[str, Any]], code: str) -> Dict[str, Any]:
    if not manifest:
        return {}
    return (manifest.get("assets") or {}).get(code, {}) or {}


def _file_exists(project_dir: str, rel: str) -> bool:
    return bool(rel) and os.path.isfile(os.path.join(project_dir, rel.replace("/", os.sep)))


def _ready(project_dir: str, item: Optional[Dict[str, Any]]) -> bool:
    if not item or item.get("video_ready") is not True:
        return False
    if item.get("status") not in (None, "approved"):
        return False
    return _file_exists(project_dir, str(item.get("file") or ""))


def ready_master(project_dir: str, code: str, manifest: Optional[Dict[str, Any]] = None) -> bool:
    m = manifest if manifest is not None else load_manifest(project_dir)
    entry = asset_entry(m, code)
    return _ready(project_dir, entry.get("master"))


def ready_refs(project_dir: str, code: str, manifest: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    m = manifest if manifest is not None else load_manifest(project_dir)
    entry = asset_entry(m, code)
    out = []
    for ref in entry.get("refs") or []:
        if _ready(project_dir, ref):
            out.append(ref)
    return out


def ready_asset_codes(project_dir: str, manifest: Optional[Dict[str, Any]] = None) -> List[str]:
    m = manifest if manifest is not None else load_manifest(project_dir)
    if not m:
        return []
    return [code for code in (m.get("assets") or {}) if ready_master(project_dir, code, m)]


def kinds_for_code(code: str) -> str:
    prefix = code.split("-", 1)[0].upper()
    return {
        "CHR": "character", "SCN": "scene", "PRP": "prop",
        "GRP": "group", "PROP": "prop",
    }.get(prefix, "character")



def write_ref_plan(project_dir: str, plan: Dict[str, Any]) -> str:
    path = plan_path(project_dir, plan["chapter"], plan["segment"], plan["model"])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return path


def load_ref_plan(project_dir: str, chapter: int, segment: int, model: str) -> Optional[Dict[str, Any]]:
    path = plan_path(project_dir, chapter, segment, model)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def code_by_subject(plan: Optional[Dict[str, Any]]) -> Dict[int, str]:
    out: Dict[int, str] = {}
    for slot in (plan or {}).get("slots") or []:
        try:
            out.setdefault(int(slot.get("subject")), str(slot.get("asset") or ""))
        except (TypeError, ValueError):
            continue
    return out


def slot_files(plan: Optional[Dict[str, Any]]) -> List[Tuple[int, str, str]]:
    out = []
    for slot in (plan or {}).get("slots") or []:
        try:
            out.append((int(slot.get("slot")), str(slot.get("asset") or ""), str(slot.get("file") or "")))
        except (TypeError, ValueError):
            continue
    return out
