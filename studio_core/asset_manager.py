# -*- coding: utf-8 -*-
"""studio_core/asset_manager.py — 基于 registry v2 的资产查询与参考图包 ZIP 打包。

约束（Task 1.5）：
- `list_assets(project_dir)` 只读取 `asset_store.load_registry`，返回 identity / looks 信息，不返回 images，不读 `04-素材接线单.md`；
- 禁止 import `asset_media`；媒体由 `server` / `compilers` 按 `look_uid` join；
- `package_segment_reference_images` 消费 `ref_plan.slots`（含 `file` 与 `video_ready`）。
"""

from __future__ import annotations

import io
import os
import re
import zipfile
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from studio_core import asset_list, asset_store


def _slot_val(item: Any, key: str, default: Any = None) -> Any:
    if isinstance(item, Mapping):
        return item.get(key, default)
    return getattr(item, key, default)


def list_assets(project_dir: str) -> List[Dict[str, Any]]:
    """只从 registry v2 返回 identities / looks 元数据（不返回 images，不读 04）。"""
    reg = asset_store.load_registry(project_dir, strict=False)
    assets: List[Dict[str, Any]] = []
    for ident in reg.identities.values():
        if ident.status in ("merged", "retired"):
            continue
        ent_looks = [
            lk for lk in reg.looks.values()
            if lk.entity_id == ident.entity_id and lk.status != "retired"
        ]
        ent_looks.sort(key=lambda l: (0 if l.variant_type == "base" else 1, int(l.from_point.chapter), l.uid))
        base = next((l for l in ent_looks if l.variant_type == "base"), None)
        desc = (base.design_text if base else "") or (
            ident.prompt_locks.silhouette if ident.prompt_locks else ""
        )
        assets.append(
            {
                "entity_id": ident.entity_id,
                "code": ident.base_code,
                "name": ident.canonical_name,
                "role": asset_list.DEFAULT_PURPOSE.get(ident.kind, "资产"),
                "kind": ident.kind,
                "controls": asset_list.default_controls(ident.kind),
                "not_controls": asset_list.default_not_controls(ident.kind),
                "locked": True,
                "no_portrait": bool(ident.no_portrait),
                "look_uid": base.uid if base else None,
                "look_id": base.look_id if base else ident.base_code,
                "looks": [lk.model_dump(by_alias=True) for lk in ent_looks],
                "names": [n.model_dump() for n in ident.names],
                "marks": [m.model_dump() for m in ident.marks],
                "h3_sentence": f"Image locks {ident.canonical_name}",
                "description": desc,
            }
        )
    return assets


def package_segment_reference_images(
    project_dir: str,
    ep: int,
    segment_id: int,
    ref_images: Sequence[Any],
    duration_label: str = "",
    prompt_text: str = "",
    video_model: str = "seedance20",
) -> Tuple[bytes, str]:
    """按 `ref_plan.slots`（含 `file` 与 `video_ready`）打包段级参考图 ZIP。"""
    zip_buf = io.BytesIO()
    export_dir = os.path.join(
        project_dir, "deliver", "seedance_assets", f"ep-{ep:03d}_seg-{segment_id:02d}"
    )
    os.makedirs(export_dir, exist_ok=True)
    model = (video_model or "seedance20").lower()
    if model not in ("h3", "seedance25", "seedance25_flash", "seedance20"):
        model = "seedance20"
    label = "Image" if model == "h3" else "@图片" if model == "seedance20" else "@Image"

    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        readme = (
            f"【参考图包 · {model}】\n"
            f"剧目: {os.path.basename(project_dir)}\n"
            f"分章: 第 {ep} 章 · 第 {segment_id} 段\n"
            f"时长: {duration_label}\n\n"
            f"使用说明：\n"
            f"1. 打开【提示词_一键复制.txt】，全选复制直接填入视频模型；\n"
            f"2. 参考图按文件名 {label}1、{label}2 顺序加入参考图槽（全部 role=reference_image）；\n"
            f"3. 首帧/尾帧是另一条互斥路线，不要与本包参考图混投；\n"
            f"4. 没有 video_ready 图的槽位已文字降级，不生成假图。\n\n"
            f"参考图列表：\n"
        )
        for idx, slot_item in enumerate(ref_images):
            raw_slot = _slot_val(slot_item, "slot")
            slot_str = f"Image {raw_slot}" if isinstance(raw_slot, int) else str(raw_slot or f"Image {idx + 1}")
            m = re.search(r"\d+", slot_str)
            img_num = int(m.group(0)) if m else idx + 1
            name = (
                _slot_val(slot_item, "name")
                or _slot_val(slot_item, "look_id")

                or f"素材{img_num}"
            )

            img_rel = str(_slot_val(slot_item, "file") or "").strip()
            ready = bool(_slot_val(slot_item, "video_ready"))
            if not img_rel:
                imgs = _slot_val(slot_item, "images") or []
                picked = next(
                    (
                        im for im in imgs
                        if isinstance(im, Mapping) and im.get("video_ready") is True and not im.get("asset_only")
                    ),
                    None,
                )
                if picked:
                    img_rel = str(picked.get("path") or picked.get("file") or "").strip()
                    ready = True

            if not (ready and img_rel):
                readme += f"  - {label}{img_num} ({slot_str}): {name} -> text_degrade（无 video_ready 图）\n"
                continue

            real_path = os.path.join(project_dir, img_rel.replace("/", os.sep))
            if not os.path.isfile(real_path):
                readme += f"  - {label}{img_num} ({slot_str}): {name} -> text_degrade（对象文件缺失）\n"
                continue

            ext = os.path.splitext(real_path)[1] or ".png"
            target_filename = f"{label}{img_num}{ext}"
            readme += f"  - {label}{img_num} ({slot_str}): {name} -> 文件名: {target_filename}\n"

            with open(real_path, "rb") as imf:
                img_bytes = imf.read()
            zf.writestr(target_filename, img_bytes)
            try:
                with open(os.path.join(export_dir, target_filename), "wb") as ef:
                    ef.write(img_bytes)
            except OSError:
                pass

        zf.writestr("README.txt", readme.encode("utf-8"))
        if prompt_text:
            zf.writestr("提示词_一键复制.txt", prompt_text.encode("utf-8"))
            try:
                with open(
                    os.path.join(export_dir, "提示词_一键复制.txt"), "w", encoding="utf-8"
                ) as pf:
                    pf.write(prompt_text)
            except OSError:
                pass

    zip_bytes = zip_buf.getvalue()
    zip_filename = f"ep-{ep:03d}_seg-{segment_id:02d}_{model}_refs.zip"
    return zip_bytes, zip_filename
