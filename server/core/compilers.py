# -*- coding: utf-8 -*-
"""server/core/compilers.py — H3 与 Seedance 2.0 镜头与提示词解析/编译核心。"""

from __future__ import annotations

import glob
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(_ROOT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "scripts"))

try:
    import build_seedance
except ImportError:
    build_seedance = None

from server.core.asset_manager import get_asset_images, list_assets
from server.core.storyboard_compiler import (
    dialogue_plain_text,
    load_storyboard,
    resolve_project_format,
)


def find_prompt_file(project_dir: str, ep: int) -> Optional[str]:
    """寻找指定集的提示词文件，优先级：
    1. prompts/ep-{ep:03d}.md
    2. deliver/payload/ep-{ep:03d}/ep-{ep:03d}.txt
    3. model/ep-{ep:03d}.candidate.md
    """
    candidates = [
        os.path.join(project_dir, "prompts", f"ep-{ep:03d}.md"),
        os.path.join(project_dir, "prompts", f"ep-{ep:02d}.md"),
        os.path.join(project_dir, "deliver", "payload", f"ep-{ep:03d}", f"ep-{ep:03d}.txt"),
        os.path.join(project_dir, "deliver", "payload", f"ep-{ep:02d}", f"ep-{ep:02d}.txt"),
        os.path.join(project_dir, "model", f"ep-{ep:03d}.candidate.md"),
    ]
    for c in candidates:
        if os.path.isfile(c) and os.path.getsize(c) > 0:
            return c
    return None


def parse_prompt_text_to_segments(
    text: str,
    ep: int,
    project_dir: str,
) -> List[Dict[str, Any]]:
    """解析提示词文本，产出强结构化分段列表，包含 H3 与 Seedance 2.0 双轨提示词与资产关联。"""
    pattern = re.compile(r"(?m)^#{0,2}\s*段\s+(\d+)\s*[·:：]\s*(\d+)\s*s\s*$")
    hits = list(pattern.finditer(text))
    if not hits:
        return []

    # 先构建全剧目资产代码速查表
    all_assets = list_assets(project_dir)
    asset_by_code: Dict[str, Dict[str, Any]] = {a["code"]: a for a in all_assets}

    # 规范化文本供 Seedance 适配器使用 (确保带 ## 前缀)
    norm_text = re.sub(r"(?m)^(?<!#)\s*段\s+(\d+)\s*[·:：]\s*(\d+)\s*s\s*$", r"## 段 \1 · \2s", text)
    seedance_segments: Dict[int, str] = {}
    if build_seedance:
        try:
            fmt = resolve_project_format(project_dir)
            adapted, err = build_seedance._adapt_seedance20(
                norm_text, ep, None, fmt["ratio"], fmt["resolution"])
            if adapted and not err:
                # 拆解出每个段的 Seedance 提示词正文
                s_hits = list(re.finditer(r"(?m)^##\s*段\s+(\d+)\s*[·:：]\s*(\d+)\s*s\s*$", adapted))
                for idx, sh in enumerate(s_hits):
                    s_no = int(sh.group(1))
                    s_end = s_hits[idx + 1].start() if idx + 1 < len(s_hits) else len(adapted)
                    s_block = adapted[sh.end():s_end].strip()
                    # 提取 ### 提示词 之后的内容
                    if "### 提示词" in s_block:
                        prompt_part = s_block.split("### 提示词", 1)[1].strip()
                        seedance_segments[s_no] = prompt_part
                    else:
                        seedance_segments[s_no] = s_block
        except Exception:
            pass

    segments_out: List[Dict[str, Any]] = []

    for i, hit in enumerate(hits):
        seg_id = int(hit.group(1))
        duration_sec = int(hit.group(2))
        end_pos = hits[i + 1].start() if i + 1 < len(hits) else len(text)
        seg_body = text[hit.end():end_pos].strip()

        # 解析镜头
        shots: List[Dict[str, Any]] = []
        shot_hits = list(re.finditer(r"(?m)^\[Shot\s+(\d+)\]\s*(.*)$", seg_body))
        for s_idx, sh in enumerate(shot_hits):
            sh_num = int(sh.group(1))
            sh_start = sh.start()
            sh_end = shot_hits[s_idx + 1].start() if s_idx + 1 < len(shot_hits) else len(seg_body)
            sh_text = seg_body[sh_start:sh_end].strip()
            shots.append({
                "shot_id": sh_num,
                "text": sh_text,
            })

        # 解析资产引用 (Image 1 = CHR-001 ...)
        ref_images: List[Dict[str, Any]] = []
        subj_defs_m = re.search(r"\[subject_definitions\](.*?)(?:\[summary\]|\[retention_analysis\]|\[detailed_description\])", seg_body, re.DOTALL)
        if subj_defs_m:
            defs_text = subj_defs_m.group(1)
            # 匹配 Image 1 = CHR-001
            for slot_m in re.finditer(r"\bImage\s+(\d+)\s*=\s*([A-Za-z0-9_\-]+)", defs_text):
                slot_num = int(slot_m.group(1))
                code = slot_m.group(2).strip().upper()
                asset_info = asset_by_code.get(code)
                imgs = get_asset_images(project_dir, code)
                primary_url = imgs[0]["url"] if imgs else ""

                ref_images.append({
                    "slot": f"Image {slot_num}",
                    "code": code,
                    "name": asset_info.get("name", code) if asset_info else code,
                    "role": asset_info.get("role", "") if asset_info else "",
                    "kind": asset_info.get("kind", "character") if asset_info else "character",
                    "image_url": primary_url,
                    "images": imgs,
                })

        # 检查是否已有生成的视频文件
        video_url = ""
        video_dir = os.path.join(project_dir, "deliver", "videos")
        possible_patterns = [
            os.path.join(video_dir, f"seg_{ep:03d}_{seg_id:02d}.mp4"),
            os.path.join(video_dir, f"seg_{ep}_{seg_id}.mp4"),
            os.path.join(video_dir, f"ep-{ep:03d}_seg-{seg_id:02d}.mp4"),
            os.path.join(video_dir, f"ep{ep}_seg{seg_id}.mp4"),
        ]
        for v_path in possible_patterns:
            if os.path.isfile(v_path):
                # 获取相对路径并在前端以 /deliver 挂载
                rel_v = os.path.relpath(v_path, project_dir).replace("\\", "/")
                video_url = f"/{rel_v}?v={int(os.path.getmtime(v_path))}"
                break

        # 提取 summary 与 detailed_description
        summary = ""
        sum_m = re.search(r"\[summary\]\s*(.*?)(?:\[retention_analysis\]|\[detailed_description\])", seg_body, re.DOTALL)
        if sum_m:
            summary = sum_m.group(1).strip()

        desc = ""
        desc_m = re.search(r"\[detailed_description\]\s*(.*?)(?:\[overall_soundscape\]|$)", seg_body, re.DOTALL)
        if desc_m:
            desc = desc_m.group(1).strip()

        seed_prompt = seedance_segments.get(seg_id, "")

        segments_out.append({
            "segment_id": seg_id,
            "ep": ep,
            "duration_label": f"{duration_sec}s",
            "duration_sec": duration_sec,
            "shot_count": len(shots) or 1,
            "full_prompt": seg_body,
            "seedance_prompt": seed_prompt,
            "seedance_issues": [],
            "summary": summary,
            "detailed_description": desc,
            "prompt_state": "ready",
            "ref_images": ref_images,
            "video_url": video_url,
            "shots": shots,
        })

    return segments_out


def segments_from_storyboard_json(project_dir: str, ep: int) -> List[Dict[str, Any]]:
    """从真源 storyboard/ep-NNN.json 构建分段响应（中文卡审阅层 + 编译产物提示词层）。

    shots 兑现前端 H3SegmentPayload 契约：{local_id, header, description, dialogue, dur_sec}。
    full_prompt / seedance_prompt = override（若有）|| 编译产物（storyboard 编译器写盘的段块）。
    """
    from server.core.storyboard_compiler import asset_entry_map

    data = load_storyboard(project_dir, ep)
    if not data:
        return []

    asset_map = asset_entry_map(project_dir)
    # 编译产物里的段块（prompt 文件是编译器写盘的，按段头切块取正文）。
    # 只认 canonical 路径：deliver/、model/*.candidate.md 等旧引擎兜底文件不得
    # 遮蔽真源对应的编译产物（否则 full_prompt 会回退到与真源无关的旧文本）。
    compiled_h3: Dict[int, str] = {}
    compiled_sd: Dict[int, str] = {}
    canonical = os.path.join(project_dir, "prompts", f"ep-{ep:03d}.md")
    p_file = canonical if os.path.isfile(canonical) and os.path.getsize(canonical) > 0 else None
    if p_file:
        try:
            with open(p_file, "r", encoding="utf-8") as f:
                full_text = f.read()
            h3_hits = list(re.finditer(r"(?m)^#{0,2}\s*段\s+(\d+)\s*[·:：]\s*(\d+)\s*s\s*$", full_text))
            for i, hit in enumerate(h3_hits):
                seg_id = int(hit.group(1))
                end = h3_hits[i + 1].start() if i + 1 < len(h3_hits) else len(full_text)
                compiled_h3[seg_id] = full_text[hit.end():end].strip()
        except Exception:
            pass
        sd_file = os.path.join(project_dir, "prompts", f"ep-{ep:03d}.seedance.md")
        if os.path.isfile(sd_file):
            try:
                with open(sd_file, "r", encoding="utf-8") as f:
                    sd_text = f.read()
                sd_hits = list(re.finditer(r"(?m)^##\s*段\s+(\d+)\s*[·:：]\s*(\d+)\s*s\s*$", sd_text))
                for i, hit in enumerate(sd_hits):
                    seg_id = int(hit.group(1))
                    end = sd_hits[i + 1].start() if i + 1 < len(sd_hits) else len(sd_text)
                    block = sd_text[hit.end():end].strip()
                    if "### 提示词" in block:
                        compiled_sd[seg_id] = block.split("### 提示词", 1)[1].strip()
                    else:
                        compiled_sd[seg_id] = block
            except Exception:
                pass

    segments_out: List[Dict[str, Any]] = []
    for seg in data.get("segments", []):
        seg_id = seg.get("segment_id", 0)
        subjects = seg.get("subjects", [])
        ref_images: List[Dict[str, Any]] = []
        for s in subjects:
            code = s.get("code", "")
            info = asset_map.get(code) or {}
            imgs = get_asset_images(project_dir, code)
            ref_images.append({
                "slot": f"Image {s.get('slot')}",
                "code": code,
                "name": s.get("name") or info.get("name", code),
                "role": info.get("role", ""),
                "kind": info.get("kind", "character"),
                "image_url": imgs[0]["url"] if imgs else "",
                "images": imgs,
            })

        shots_out: List[Dict[str, Any]] = []
        for sh in seg.get("shots", []):
            shots_out.append({
                "local_id": sh.get("no"),
                "header": f"{sh.get('size', '')}｜{sh.get('move', '')}｜{sh.get('dur_sec', 0):g}s".replace("｜0s", "s"),
                "description": sh.get("action_cn", ""),
                "dialogue": dialogue_plain_text([sh]),
                "dur_sec": sh.get("dur_sec"),
                "size": sh.get("size", ""),
                "move": sh.get("move", ""),
            })

        video_url = ""
        video_dir = os.path.join(project_dir, "deliver", "videos")
        for v_path in (
            os.path.join(video_dir, f"seg_{ep:03d}_{seg_id:02d}.mp4"),
            os.path.join(video_dir, f"seg_{ep}_{seg_id}.mp4"),
            os.path.join(video_dir, f"ep-{ep:03d}_seg-{seg_id:02d}.mp4"),
            os.path.join(video_dir, f"ep{ep}_seg{seg_id}.mp4"),
        ):
            if os.path.isfile(v_path):
                rel_v = os.path.relpath(v_path, project_dir).replace("\\", "/")
                video_url = f"/{rel_v}?v={int(os.path.getmtime(v_path))}"
                break

        override = seg.get("prompt_override")
        sd_override = seg.get("seedance_override")
        segments_out.append({
            "segment_id": seg_id,
            "ep": ep,
            "duration_label": f"{seg.get('duration_sec')}s",
            "duration_sec": seg.get("duration_sec"),
            "shot_count": len(shots_out) or 1,
            "full_prompt": override if override else compiled_h3.get(seg_id, ""),
            "seedance_prompt": sd_override if sd_override else compiled_sd.get(seg_id, ""),
            "seedance_issues": [],
            "summary": seg.get("summary_cn", ""),
            "detailed_description": seg.get("summary_cn", ""),
            "soundscape_cn": seg.get("soundscape_cn", ""),
            "music_cn": seg.get("music_cn", ""),
            "prompt_state": "modified" if (override or sd_override) else "ready",
            "prompt_note": "；".join(seg.get("compile_issues", [])[:4]),
            "ref_images": ref_images,
            "video_url": video_url,
            "shots": shots_out,
        })

    return segments_out


def get_h3_segments_response(project_dir: str, ep: int) -> Dict[str, Any]:
    """获取分段工作坊所需的标准响应格式。真源（storyboard JSON）优先，无真源走 legacy 解析。"""
    if load_storyboard(project_dir, ep):
        segments = segments_from_storyboard_json(project_dir, ep)
        return {
            "ok": True,
            "ep": ep,
            "segments": segments,
            "count": len(segments),
            "total_shots": sum(s["shot_count"] for s in segments),
            "total_sec": sum(s.get("duration_sec") or 0 for s in segments),
            "source": "storyboard_json",
        }

    prompt_file = find_prompt_file(project_dir, ep)
    if not prompt_file:
        return {
            "ok": True,
            "ep": ep,
            "segments": [],
            "count": 0,
            "total_shots": 0,
            "total_sec": 0,
            "message": "未找到提示词文件，请先点击【编译镜头提示词】",
        }

    with open(prompt_file, "r", encoding="utf-8") as f:
        text = f.read()

    segments = parse_prompt_text_to_segments(text, ep, project_dir)
    total_shots = sum(s["shot_count"] for s in segments)
    total_sec = sum(s["duration_sec"] for s in segments)

    return {
        "ok": True,
        "ep": ep,
        "segments": segments,
        "count": len(segments),
        "total_shots": total_shots,
        "total_sec": total_sec,
        "source": "legacy_parse",
    }
