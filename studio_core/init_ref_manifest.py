#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""init_ref_manifest.py — 从接线单 + assets/ref 实际文件初始化 ref_manifest。

不猜「这张图能不能投视频」：只认文件存在与命名形态；所有扫描结果一律
`status=needs_review`、`video_ready=false`，需在工作台逐张审图通过后方可用于出片。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional


from studio_core import ref_manifest as rm # noqa: E402

_WIRING_RE = re.compile(r"^\|\s*((?:CHR|SCN|PRP|GRP)-\d+(?:-S\d+)?)\s*\|\s*([^|]+?)\s*\|")
_IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")
_ASSET_ONLY = ("四格", "三视图", "九宫", "面部", "特写", "closeup", "face", "turnaround", "grid")
_REF_ID = {
    "FULL": "R2-FULL", "R2-FULL": "R2-FULL", "全身": "R2-FULL",
    "SIDE": "R2-SIDE", "R2-SIDE": "R2-SIDE", "侧面": "R2-SIDE",
    "BACK": "R2-BACK", "R2-BACK": "R2-BACK", "背面": "R2-BACK",
    "3Q": "R2-3Q", "R2-3Q": "R2-3Q", "半侧": "R2-3Q",
    "REVERSE": "S2-REVERSE", "反打": "S2-REVERSE",
    "TOP": "S2-TOP", "俯瞰": "S2-TOP",
    "STATE": "STATE",
}


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def _size(path: str) -> List[int]:
    try:
        from PIL import Image
        with Image.open(path) as im:
            return [int(im.size[0]), int(im.size[1])]
    except Exception:
        return []


def _wiring(project_dir: str) -> Dict[str, Dict[str, str]]:
    path = os.path.join(project_dir, "04-素材接线单.md")
    out: Dict[str, Dict[str, str]] = {}
    if not os.path.isfile(path):
        return out
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            m = _WIRING_RE.match(line.strip())
            if not m:
                continue
            code, name = m.group(1), m.group(2).strip()
            if not name:
                continue
            out[code] = {"name": name, "kind": rm.kinds_for_code(code)}
    return out


def _ref_id(code: str, filename: str) -> str:
    stem = os.path.splitext(os.path.basename(filename))[0].upper()
    tail = stem[len(code):].lstrip("_-.") if stem.startswith(code) else stem
    for k, v in _REF_ID.items():
        if k in tail:
            return v
    return ""


def _registry_assets(project_dir: str) -> Optional[Dict[str, Dict[str, Any]]]:
    """registry v2 → 旧 manifest 资产骨架；无 registry 返回 None（init/migrate 回退旧 MD）。"""
    from studio_core import asset_store

    try:
        reg = asset_store.load_registry(project_dir, strict=False)
    except Exception:
        return None
    if not getattr(reg, "identities", None):
        return None
    out: Dict[str, Dict[str, Any]] = {}
    for ident in reg.identities.values():
        if ident.status in ("merged", "retired") or ident.kind == "voice":
            continue
        out[ident.base_code] = {
            "name": ident.canonical_name,
            "kind": rm.kinds_for_code(ident.base_code),
            "master": None, "refs": [], "asset_only": [],
        }
        for lk in reg.looks.values():
            if lk.entity_id != ident.entity_id or lk.variant_type == "base" or lk.status == "retired":
                continue
            out[lk.look_id] = {
                "name": f"{ident.canonical_name}·{lk.label}" if lk.label else lk.look_id,
                "kind": rm.kinds_for_code(lk.look_id),
                "master": None, "refs": [], "asset_only": [],
            }
    return out


def scan(project_dir: str) -> Dict[str, Any]:
    reg_assets = _registry_assets(project_dir)
    legacy_scan = reg_assets is None
    assets = _wiring(project_dir) if legacy_scan else reg_assets
    for code in assets:
        assets[code].update({"master": None, "refs": [], "asset_only": []})
    ref_dir = os.path.join(project_dir, "assets", "ref")
    if legacy_scan and os.path.isdir(ref_dir):
        for fn in sorted(os.listdir(ref_dir)):
            if fn.startswith(".") or not fn.lower().endswith(_IMG_EXT):
                continue
            stem = os.path.splitext(fn)[0].upper()
            code = ""
            for cand in assets:
                if stem == cand or stem.startswith(cand + "_") or stem.startswith(cand + "-") or stem.startswith(cand + "."):
                    if len(cand) > len(code):
                        code = cand
            if not code:
                continue
            path = os.path.join(ref_dir, fn)
            rel = os.path.relpath(path, project_dir).replace("\\", "/")
            item = {"file": rel, "ratio": "", "size": _size(path),
                    "video_ready": False, "status": "needs_review",
                    "sha256": _sha256(path)}
            if any(w in stem.lower() for w in _ASSET_ONLY) or any(w in fn for w in _ASSET_ONLY):
                item["id"] = stem.replace(code + "_", "").replace(code + "-", "") or "TOOL"
                item["role"] = "four_panel" if ("四格" in fn or "four" in stem.lower()) else "turnaround"
                item["asset_only"] = True
                assets[code]["asset_only"].append(item)
                continue
            ref_id = _ref_id(code, fn)
            if ref_id:
                item["id"] = ref_id
                item["role"] = ("full_body_proportion" if "FULL" in ref_id or "BACK" in ref_id else "side")
                assets[code]["refs"].append(item)
            else:
                assets[code]["master"] = item
    for meta in assets.values():
        if meta.get("master"):
            meta["kind"] = meta.get("kind") or rm.kinds_for_code("")
    return {"schema": rm.SCHEMA_MANIFEST, "project": os.path.basename(os.path.abspath(project_dir)),
            "updated_at": __import__("datetime").date.today().isoformat(),
            "assets": assets}


def main() -> int:
    p = argparse.ArgumentParser(description="初始化 assets/ref_manifest.json")
    p.add_argument("--project", required=True)
    p.add_argument("--force", action="store_true", help="覆盖已有清单")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    project = os.path.abspath(args.project)
    out = rm.manifest_path(project)
    if os.path.isfile(out) and not args.force:
        print("清单已存在：%s（加 --force 覆盖）" % out)
        return 2
    data = scan(project)
    if args.dry_run:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    ready = [c for c, a in data["assets"].items() if rm.ready_master(project, c, data)]
    print("已写 %s" % out)
    print("video_ready 母图：%s" % ("、".join(ready) if ready else "无（全部文字降级）"))
    return 0
