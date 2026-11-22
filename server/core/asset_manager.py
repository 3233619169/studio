# -*- coding: utf-8 -*-
"""server/core/asset_manager.py — 资产管理、图号映射与素材 ZIP 打包。"""

from __future__ import annotations

import io
import json
import os
import re
import time
import zipfile
from typing import Any, Dict, List, Optional, Tuple


def get_asset_scan_dirs(project_dir: str) -> List[str]:
    return [
        os.path.join(project_dir, "assets", "ref"),
        os.path.join(project_dir, "assets", "img"),
        os.path.join(project_dir, "assets", "图"),
    ]


def get_asset_images(project_dir: str, code: str) -> List[Dict[str, Any]]:
    """扫描指定资产 code 关联的所有图片 (母图/三视图/特写/变体)。"""
    images: List[Dict[str, Any]] = []
    if not code:
        return images

    code_clean = code.strip().upper()
    scan_dirs = get_asset_scan_dirs(project_dir)
    seen_filenames = set()
    img_exts = (".png", ".jpg", ".jpeg", ".webp", ".bmp")

    for s_dir in scan_dirs:
        if not os.path.isdir(s_dir):
            continue
        for fn in sorted(os.listdir(s_dir)):
            if fn.startswith(".") or fn in seen_filenames:
                continue
            lower_fn = fn.lower()
            if not any(lower_fn.endswith(ext) for ext in img_exts):
                continue

            stem_up = os.path.splitext(fn)[0].upper()
            if not (stem_up == code_clean or stem_up.startswith(code_clean + "_") or
                    stem_up.startswith(code_clean + "-") or stem_up.startswith(code_clean + ".")):
                continue

            seen_filenames.add(fn)
            sub_part = stem_up[len(code_clean):].lstrip("_-.").lower()

            if not sub_part or any(k in sub_part for k in ("master", "mother", "hero", "母图", "主图", "定妆")):
                sub_type = "master"
                label = "母图 (Master)"
                order = 1
            elif any(k in sub_part for k in ("threeview", "3view", "turnaround", "三视图", "多视角")):
                sub_type = "threeview"
                label = "三视图 (Turnaround)"
                order = 2
            elif any(k in sub_part for k in ("closeup", "face", "detail", "特写", "面部")):
                sub_type = "closeup"
                label = "局部特写 (Close-Up)"
                order = 3
            else:
                sub_type = "variant"
                label = f"变体 ({sub_part})"
                order = 4

            full_path = os.path.join(s_dir, fn)
            f_mtime = os.path.getmtime(full_path) if os.path.isfile(full_path) else 0
            rel_url = f"/assets/ref/{fn}?v={int(f_mtime * 1000)}"

            images.append({
                "id": f"{code_clean}_{sub_type}_{len(images)+1}",
                "sub_type": sub_type,
                "label": label,
                "filename": fn,
                "url": rel_url,
                "path": os.path.relpath(full_path, project_dir).replace("\\", "/"),
                "order": order,
                "bytes": os.path.getsize(full_path) if os.path.isfile(full_path) else 0,
            })

    images.sort(key=lambda x: x["order"])
    return images


def save_asset_image(project_dir: str, code: str, image_bytes: bytes, sub_type: str = "master") -> Dict[str, Any]:
    """保存或替换资产图片到 assets/ref 目录。"""
    ref_dir = os.path.join(project_dir, "assets", "ref")
    os.makedirs(ref_dir, exist_ok=True)
    clean_code = code.strip().upper()
    sub = sub_type.strip().lower() if sub_type else "master"
    filename = f"{clean_code}.png" if sub == "master" else f"{clean_code}_{sub}.png"
    target_path = os.path.join(ref_dir, filename)

    with open(target_path, "wb") as f:
        f.write(image_bytes)

    rel_url = f"/assets/ref/{filename}?v={int(time.time() * 1000)}"
    return {
        "ok": True,
        "filename": filename,
        "url": rel_url,
        "path": os.path.relpath(target_path, project_dir).replace("\\", "/"),
        "bytes": len(image_bytes),
    }


def list_assets(project_dir: str) -> List[Dict[str, Any]]:
    """读取接线单与资产目录，返回全部结构化资产卡片列表。"""
    wiring_file = os.path.join(project_dir, "04-素材接线单.md")
    assets: List[Dict[str, Any]] = []
    code_meta: Dict[str, Dict[str, Any]] = {}

    if os.path.isfile(wiring_file):
        with open(wiring_file, "r", encoding="utf-8") as f:
            for line in f:
                parts = [p.strip() for p in line.split("|")]
                if len(parts) >= 5 and any(k in parts[1] for k in ("CHR-", "SCN-", "PROP-")):
                    code = parts[1]
                    kind = "character" if "CHR-" in code else ("scene" if "SCN-" in code else "prop")
                    code_meta[code] = {
                        "code": code,
                        "name": parts[2],
                        "role": parts[3],
                        "kind": kind,
                        "status": parts[4],
                    }

    # 合并资产库（assets/.asset_list.json）的结构化字段：controls 是 Seedance 声明段
    # 「这张图控制什么」的数据源（官方要求素材指代段绑定用途，缺了声明就退化为纯名字）
    library_file = os.path.join(project_dir, "assets", ".asset_list.json")
    if os.path.isfile(library_file):
        try:
            with open(library_file, "r", encoding="utf-8") as f:
                lib = json.load(f)
            for item in lib.get("items", []):
                code = item.get("code")
                if code in code_meta:
                    if item.get("controls"):
                        code_meta[code]["controls"] = item["controls"]
                    if item.get("description") and not code_meta[code].get("description"):
                        code_meta[code]["description"] = item["description"]
        except Exception:
            pass  # 资产库读不到就只用接线单字段，不阻塞

    # 扫描已有图片补充
    for code, meta in code_meta.items():
        imgs = get_asset_images(project_dir, code)
        primary = imgs[0] if imgs else None
        assets.append({
            "code": code,
            "name": meta["name"],
            "role": meta["role"],
            "kind": meta["kind"],
            "controls": meta.get("controls", ""),
            "locked": meta["status"] in ("LOCKED", "LOCK", "已锁定"),
            "has_image": bool(imgs),
            "image_url": primary["url"] if primary else "",
            "images": imgs,
            "h3_sentence": f"Image locks {meta['name']}",
            "description": meta.get("description") or meta["role"],
        })

    return assets


def package_segment_reference_images(
    project_dir: str,
    ep: int,
    segment_id: int,
    ref_images: List[Dict[str, Any]],
    duration_label: str = "",
    prompt_text: str = "",
) -> Tuple[bytes, str]:
    """将分段引用的参考图按 Seedance 2.0 @图片N 规则重命名打包为 ZIP，并内置一键复制提示词文本。"""
    zip_buf = io.BytesIO()
    export_dir = os.path.join(project_dir, "deliver", "seedance_assets", f"ep-{ep:03d}_seg-{segment_id:02d}")
    os.makedirs(export_dir, exist_ok=True)

    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        readme = (
            f"【Seedance 2.0 / 豆包视频 参考图包】\n"
            f"剧目: {os.path.basename(project_dir)}\n"
            f"分集: 第 {ep} 集 · 第 {segment_id} 段\n"
            f"时长: {duration_label}\n\n"
            f"使用说明：\n"
            f"1. 打开【提示词_一键复制.txt】，全选复制直接填入第三方生图/生视频界面；\n"
            f"2. 参考图按文件名 @图片1、@图片2 顺序加入参考图槽（开启全模态参考图模式）；\n"
            f"3. 保持音视频原生出片，生成完毕后直接将 MP4 文件拖回短剧工坊卡片即可！\n\n"
            f"参考图列表：\n"
        )
        for idx, ref in enumerate(ref_images):
            slot_str = str(ref.get("slot") or f"Image {idx+1}")
            m = re.search(r"\d+", slot_str)
            img_num = int(m.group(0)) if m else idx + 1
            name = ref.get("name") or ref.get("code") or f"素材{img_num}"
            
            imgs = ref.get("images") or []
            img_rel = imgs[0].get("path") if imgs else ""
            real_path = os.path.join(project_dir, img_rel) if img_rel else ""
            ext = os.path.splitext(real_path)[1] if real_path else ".png"
            if not ext:
                ext = ".png"

            target_filename = f"@图片{img_num}{ext}"
            readme += f"  - @图片{img_num} ({slot_str}): {name} -> 文件名: {target_filename}\n"

            if real_path and os.path.isfile(real_path):
                with open(real_path, "rb") as imf:
                    img_bytes = imf.read()
                zf.writestr(target_filename, img_bytes)
                # 同时存到本地交付目录
                try:
                    with open(os.path.join(export_dir, target_filename), "wb") as ef:
                        ef.write(img_bytes)
                except OSError:
                    pass

        zf.writestr("README.txt", readme.encode("utf-8"))
        if prompt_text:
            zf.writestr("提示词_一键复制.txt", prompt_text.encode("utf-8"))
            try:
                with open(os.path.join(export_dir, "提示词_一键复制.txt"), "w", encoding="utf-8") as pf:
                    pf.write(prompt_text)
            except OSError:
                pass

    zip_bytes = zip_buf.getvalue()
    zip_filename = f"ep-{ep:03d}_seg-{segment_id:02d}_seedance_assets.zip"
    return zip_bytes, zip_filename
