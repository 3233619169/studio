#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""project_meta.py — 项目元信息（drama_meta.json 三键）唯一读写者（仅依赖 fsio 与标准库）。"""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any, Dict

from studio_core import fsio

VALID_MATERIAL_MODES = ("M0", "M1", "M2")
VALID_VIDEO_MODELS = ("h3", "seedance20", "seedance25", "seedance25_flash")
VALID_ASPECT_RATIOS = ("16:9", "9:16", "1:1", "4:3", "3:4")

DEFAULT_MATERIAL_MODE = "M1"
DEFAULT_VIDEO_MODEL = "seedance25"
DEFAULT_ASPECT_RATIO = "16:9"

META_KEYS = ("asset_material_mode", "video_model", "aspect_ratio")
_WIRING_MODE_RE = re.compile(r"素材形态\s*[：:]\s*(M[012])\b", re.I)


def _meta_path(project: str) -> str:
    return os.path.join(str(project or ""), "drama_meta.json")


def _norm_material_mode(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    s = val.strip().upper()
    return s if s in VALID_MATERIAL_MODES else None


def _norm_video_model(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    s = val.strip().lower()
    if s in VALID_VIDEO_MODELS:
        return s
    # 兼容旧 studio_config 写法（仅迁移期一次读取）
    if "flash" in s:
        return "seedance25_flash"
    if "h3" in s or "minimax" in s:
        return "h3"
    if "seedance" in s:
        if "2.5" in s or "25" in s:
            return "seedance25"
        if "2.0" in s or "20" in s:
            return "seedance20"
    return None


def _norm_aspect_ratio(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    s = val.strip()
    return s if s in VALID_ASPECT_RATIOS else None


def _legacy_material_mode(project: str) -> str | None:
    wiring_path = os.path.join(str(project or ""), "04-素材接线单.md")
    text = fsio.read_text(wiring_path, default="", swallow_decode=True)
    if not text:
        return None
    m = _WIRING_MODE_RE.search(text)
    return _norm_material_mode(m.group(1)) if m else None


def _legacy_studio_config_values(project: str) -> tuple[str | None, str | None]:
    cfg_path = os.path.join(str(project or ""), "studio_config.json")
    cfg = fsio.read_json(cfg_path, default={})
    if not isinstance(cfg, dict):
        return None, None
    models = cfg.get("models") if isinstance(cfg.get("models"), dict) else {}
    raw_vm = models.get("video") if models.get("video") is not None else cfg.get("video_model")
    fmt = cfg.get("format") if isinstance(cfg.get("format"), dict) else {}
    raw_ar = fmt.get("ratio")
    return _norm_video_model(raw_vm), _norm_aspect_ratio(raw_ar)


def _read_raw_meta(project: str) -> Dict[str, Any]:
    raw = fsio.read_json(_meta_path(project), default={})
    return dict(raw) if isinstance(raw, dict) else {}


def _resolve_three_keys(project: str, raw_meta: Dict[str, Any]) -> Dict[str, str]:
    legacy_vm, legacy_ar = _legacy_studio_config_values(project)

    mode = _norm_material_mode(raw_meta.get("asset_material_mode"))
    if mode is None and "asset_material_mode" not in raw_meta:
        mode = _legacy_material_mode(project)
    if mode is None:
        mode = DEFAULT_MATERIAL_MODE

    vm = None
    if "video_model" in raw_meta:
        raw_v = str(raw_meta.get("video_model") or "").strip().lower()
        vm = raw_v if raw_v in VALID_VIDEO_MODELS else None
    elif legacy_vm is not None:
        vm = legacy_vm
    if vm is None:
        vm = DEFAULT_VIDEO_MODEL

    ar = None
    if "aspect_ratio" in raw_meta:
        ar = _norm_aspect_ratio(raw_meta.get("aspect_ratio"))
    elif legacy_ar is not None:
        ar = legacy_ar
    if ar is None:
        ar = DEFAULT_ASPECT_RATIO

    return {
        "asset_material_mode": mode,
        "video_model": vm,
        "aspect_ratio": ar,
    }


def read(project: str) -> Dict[str, str]:
    """返回标准三键 `{asset_material_mode, video_model, aspect_ratio}`（只读，无副作用）。

    旧项目缺失对应键时，按顺序从 `04-素材接线单.md` 与 `studio_config.json` 回退一次；
    `drama_meta.json` 已有该键时不再读取旧文件。
    """
    raw = _read_raw_meta(project)
    return _resolve_three_keys(project, raw)


def update(project: str, patch: Dict[str, Any]) -> Dict[str, str]:
    """在 `drama_meta` 锁内校验并合并写入三键到 `drama_meta.json`，保留所有未知键。"""
    if not isinstance(patch, dict):
        raise ValueError("patch 必须是字典")
    unknown = set(patch.keys()) - set(META_KEYS)
    if unknown:
        raise ValueError(f"不允许通过 project_meta.update 写入未知键: {sorted(unknown)}")

    validated: Dict[str, str] = {}
    if "asset_material_mode" in patch:
        val = _norm_material_mode(patch["asset_material_mode"])
        if val is None:
            raise ValueError(f"非法 asset_material_mode: {patch['asset_material_mode']!r}")
        validated["asset_material_mode"] = val
    if "video_model" in patch:
        raw_vm = patch["video_model"]
        vm = raw_vm.strip().lower() if isinstance(raw_vm, str) else ""
        if vm not in VALID_VIDEO_MODELS:
            raise ValueError(f"非法 video_model: {raw_vm!r}")
        validated["video_model"] = vm
    if "aspect_ratio" in patch:
        ar = _norm_aspect_ratio(patch["aspect_ratio"])
        if ar is None:
            raise ValueError(f"非法 aspect_ratio: {patch['aspect_ratio']!r}")
        validated["aspect_ratio"] = ar

    with fsio.lock_file(project, "drama_meta"):
        raw = _read_raw_meta(project)
        resolved = _resolve_three_keys(project, raw)
        resolved.update(validated)
        for k in META_KEYS:
            raw[k] = resolved[k]
        fsio.atomic_json(_meta_path(project), raw)
    return resolved


def migrate_legacy(project: str) -> Dict[str, str]:
    """显式将旧 `04`/`studio_config` 的值一次性固化进 `drama_meta.json`。"""
    return update(project, {})


def digest(project: str) -> Dict[str, Any]:
    """返回 `{"values": 三键, "sha256": "sha256:<hex>"}`（canonical JSON 摘要）。"""
    values = read(project)
    canonical = json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    h = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return {
        "values": values,
        "sha256": f"sha256:{h}",
    }
