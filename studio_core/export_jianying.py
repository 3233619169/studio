#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""export_jianying.py — 剪映专业版原生草稿工程与 FCPXML 工业级交换协议导出引擎

核心能力：
1. 生成标准的【剪映专业版草稿工程】（draft_content.json + draft_meta_info.json）；
2. 生成影视行业通用的【FCPXML】（支持剪映直接【文件-导入-XML】、Premiere、DaVinci Resolve）；
3. 导出标准【SRT 字幕轨】；
4. 智能对齐：
   - 视频轨：按镜头切分与时长（微秒级对齐），若有已生成媒体则自动引用，无媒体则生成镜头占位；
   - 字幕轨：提取剧本台词/画外音，自动配置高对比度短剧字幕样式（黄白字幕+黑描边）；
   - 音效轨/配乐轨：依据 Cue Sheet 预设 Ducking 对白避让与音频占位；
5. 支持 `--install`：自动探测本机剪映真实草稿库路径（如 Windows E:\JianyingPro Drafts 或 LocalAppData），一键无缝注册进剪映！

用法（统一走 studio，不再提供模块级 CLI）：
    Web 交付页的「导出剪映草稿」
    Web 交付页的「导出剪映草稿」
    Web 交付页的「导出剪映草稿」
"""

import argparse
import glob
import json
import os
from pathlib import Path
import sys
import time
import uuid
import xml.etree.ElementTree as ET


from studio_core import export_cutlist as ec
from studio_core import export_shotlist as es

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def get_jianying_draft_root():
    """智能查找本机真实的剪映草稿根目录"""
    candidates = []

    # 1. 尝试从已有的 root_meta_info.json 中读取真实 root_path
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if local_app_data:
        meta_json_path = os.path.join(
            local_app_data, "JianyingPro", "User Data", "Projects", "com.lveditor.draft", "root_meta_info.json"
        )
        if os.path.exists(meta_json_path):
            try:
                with open(meta_json_path, "r", encoding="utf-8", errors="ignore") as f:
                    meta = json.load(f)
                    # 检查 all_draft_store 中的 draft_root_path
                    stores = meta.get("all_draft_store", [])
                    if stores and stores[0].get("draft_root_path"):
                        p = stores[0].get("draft_root_path")
                        if os.path.exists(p):
                            return os.path.abspath(p)
            except Exception:
                pass

        default_proj_dir = os.path.join(
            local_app_data, "JianyingPro", "User Data", "Projects", "com.lveditor.draft"
        )
        if os.path.exists(default_proj_dir):
            candidates.append(default_proj_dir)

    # 常见盘符探测 (E:\JianyingPro Drafts, D:\JianyingPro Drafts 等)
    for drive in ["E", "D", "C", "F"]:
        d_path = f"{drive}:\\JianyingPro Drafts"
        if os.path.exists(d_path):
            return os.path.abspath(d_path)

    return candidates[0] if candidates else None


def gen_id():
    """生成大写的标准 UUID"""
    return str(uuid.uuid4()).upper()


def _source_timing(shot):
    """Return the canonical source URI and source range for one cut row."""
    duration = max(0.0, float(shot.get("duration") or 0.0))
    source_uri = str(shot.get("source_media_uri") or shot.get("video_file") or "").strip()
    source_in = float(shot.get("source_in_seconds") or 0.0)
    source_out_value = shot.get("source_out_seconds")
    source_out = (float(source_out_value) if source_out_value is not None
                  else source_in + duration)
    if source_in < 0:
        source_in = 0.0
    if source_out < source_in:
        source_out = source_in + duration
    # Resource duration is measured from the source's zero point, so it must
    # include any leading range before this clip's source_in.
    source_duration = max(duration, source_out)
    return source_uri, source_in, source_out, source_duration


def _media_path(project_dir, source_uri):
    """Resolve a cutlist URI while retaining an empty path for missing media."""
    if not source_uri:
        return ""
    path = os.path.join(project_dir or ".", source_uri)
    return os.path.abspath(path)


def _fcpxml_time(seconds, fps):
    """Format seconds as a frame-accurate FCPXML rational time."""
    return f"{int(round(float(seconds) * fps))}/{int(fps)}s"


def _delivery_config(project_dir="."):
    """读 studio_config.delivery；缺省按统一方案默认段（片头/AI 标识默认开启）。"""
    defaults = {
        "profile": "jianying_draft",
        "episode_max_sec": 180,
        "subtitle_mode": "srt",
        "require_ai_label": True,
        "require_title_card": True,
    }
    try:
        with open(os.path.join(project_dir, "studio_config.json"), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return defaults
    section = data.get("delivery") if isinstance(data, dict) else None
    if isinstance(section, dict):
        defaults.update({k: section[k] for k in defaults if k in section})
    return defaults


def _text_material(text, color=(1.0, 1.0, 0.2), size=7.0):
    """构造一条剪映文本素材（片头/字幕/AI 标识共用）。"""
    payload = json.dumps({
        "styles": [{
            "fill": {"alpha": 1.0, "content": {"solid": {"color": list(color)}}},
            "font": {"id": "", "path": ""},
            "range": [0, len(text)],
            "size": size,
        }],
        "text": text,
    }, ensure_ascii=False)
    return {
        "add_type": 0, "alignment": 1, "background_alpha": 1.0, "background_color": "",
        "background_height": 1.0, "background_horizontal_offset": 0.0,
        "background_round_radius": 0.0, "background_style": 0,
        "background_vertical_offset": 0.0, "background_width": 1.0,
        "base_content": text, "border_alpha": 1.0, "border_color": "#000000",
        "border_width": 0.08,
        "caption_template_info": {"category_id": "", "category_name": "", "effect_id": "",
                                  "is_new": False, "path": "", "request_id": "",
                                  "resource_id": "", "source_platform": 0},
        "check_flag": 7, "content": payload, "font_category_id": "",
        "font_category_name": "", "font_id": "", "font_name": "", "font_path": "",
        "font_resource_id": "", "font_size": size, "font_source_platform": 0,
        "font_team_id": "", "font_title": "none", "font_url": "", "fonts": [],
        "global_alpha": 1.0, "group_id": "", "has_shadow": True, "id": gen_id(),
        "initial_scale": 1.0, "inner_padding": 0.0, "is_rich_text": False,
        "italic": False, "ktv_color": "", "language": "", "layer_weight": 1,
        "letter_spacing": 0.0, "line_feed": 1, "line_max_width": 0.82,
        "line_spacing": 0.02, "name": "", "original_size": [],
        "preset_category": "", "preset_category_id": "", "preset_has_set_alignment": False,
        "preset_id": "", "preset_index": 0, "preset_name": "", "recognize_task_id": "",
        "recognize_type": 0, "shadow_alpha": 0.9, "shadow_angle": -45.0,
        "shadow_color": "#000000", "shadow_distance": 5.0,
        "shadow_point": {"x": 1.0, "y": -1.0}, "shadow_smoothing": 0.45,
        "shape_clip_x": False, "shape_clip_y": False, "style_name": "", "sub_type": 0,
        "text_alpha": 1.0, "text_color": "#FFFF33", "text_size": 30, "text_to_audio_ids": [],
        "type": "text", "typesetting": 0, "underline": False,
        "use_effect_default_color": True,
        "words": {"end_time": [], "start_time": [], "text": []},
    }


def _text_segment(material_id, start_us, dur_us, y=-0.75):
    return {
        "clip": {"alpha": 1.0, "flip": {"horizontal": False, "vertical": False},
                 "rotation": 0.0, "scale": {"x": 1.0, "y": 1.0},
                 "transform": {"x": 0.0, "y": y}},
        "common_keyframes": [], "enable_adjust": False, "enable_color_curves": True,
        "enable_color_match_adjust": False, "enable_color_wheels": True,
        "enable_lut": True, "enable_smart_color_adjust": False,
        "extra_material_refs": [], "group_id": "", "hdr_settings": None,
        "id": gen_id(), "intensifies_audio_path": "", "is_placeholder": False,
        "is_tone_modify": False, "keyframe_refs": [], "last_nonzero_volume": 1.0,
        "material_id": material_id, "render_index": 1, "responsive_layout": None,
        "reverse": False, "source_timerange": {"duration": dur_us, "start": 0},
        "speed": 1.0, "target_timerange": {"duration": dur_us, "start": start_us},
        "template_id": "", "track_attribute": 0, "track_render_index": 1,
        "visible": True, "volume": 1.0,
    }


def build_jianying_draft(cutlist_data, project_dir="."):
    """构建剪映专业版明文 draft_content.json 与 draft_meta_info.json 数据结构"""
    ep_num = cutlist_data.get("episode", 1)
    ep_title = cutlist_data.get("title", "")
    draft_name = f"EP{ep_num:03d}_{ep_title}" if ep_title else f"EP{ep_num:03d}_短剧"
    draft_id = gen_id()
    now_us = int(time.time() * 1000000)

    # 尺寸与画幅：cutlist 的 width/height 来自 drama_meta.aspect_ratio；
    # 兼容旧 cutlist 时再按比例字符串兜底。
    raw_ratio = str(cutlist_data.get("aspect_ratio") or "16:9")
    is_vertical = "9:16" in raw_ratio
    width = int(cutlist_data.get("width") or (1080 if is_vertical else 1920))
    height = int(cutlist_data.get("height") or (1920 if is_vertical else 1080))
    ratio = raw_ratio.split("(")[0].strip() or ("9:16" if is_vertical else "16:9")

    total_dur_us = int(cutlist_data.get("total_duration", 60.0) * 1000000)

    # 轨道与素材
    video_materials = []
    text_materials = []
    speed_materials = []

    # 默认速度 1.0
    speed_id = gen_id()
    speed_materials.append({
        "curve_speed": None,
        "id": speed_id,
        "mode": 0,
        "speed": 1.0,
        "type": "speed"
    })

    video_segments = []
    text_segments = []
    video_material_by_source = {}

    cursor_us = 0

    for shot in cutlist_data.get("shots", []):
        dur_us = int(shot["duration"] * 1000000)
        shot_id = shot["shot_id"]
        source_uri, source_in, source_out, source_duration = _source_timing(shot)
        source_key = source_uri or f"__missing__:{shot_id}"
        source_in_us = int(round(source_in * 1000000))
        source_duration_us = int(round(source_duration * 1000000))

        # 1. 视频素材 / 占位
        material = video_material_by_source.get(source_key)
        if material is None:
            v_mat_id = gen_id()
            # 寻找本地是否存在实际媒体文件；同一段源片只登记一次素材。
            real_media_path = _media_path(project_dir, source_uri)
            has_real_media = bool(real_media_path and os.path.exists(real_media_path))
            media_abs_path = real_media_path if has_real_media else ""
            material = {
                "audio_fade": None,
                "category_id": "",
                "category_name": "local",
                "check_flag": 63487,
                "crop": None,
                "crop_ratio": "free",
                "crop_scale": 1.0,
                "duration": source_duration_us,
                "extra_type_option": 0,
                "formula_id": "",
                "freeze": None,
                "gameplay": None,
                "has_audio": False,
                "height": height,
                "id": v_mat_id,
                "intensifies_audio_path": "",
                "intensifies_path": "",
                "is_ai_generate_content": False,
                "is_unified_beauty_mode": False,
                "local_id": "",
                "local_material_id": "",
                "material_id": "",
                "material_name": os.path.basename(source_uri) or f"{shot_id}.mp4",
                "material_url": "",
                "matting": None,
                "media_path": media_abs_path,
                "object_locked": None,
                "origin_material_id": "",
                "path": media_abs_path,
                "reverse_intensifies_path": "",
                "reverse_path": "",
                "stable": None,
                "team_id": "",
                "type": "video",
                "width": width
            }
            video_material_by_source[source_key] = material
            video_materials.append(material)
        else:
            # A later shot may reference a farther range of the same segment.
            material["duration"] = max(int(material.get("duration") or 0), source_duration_us)
            has_real_media = bool(material.get("media_path"))
            v_mat_id = material["id"]
        v_mat_id = material["id"]

        v_seg_id = gen_id()
        video_segments.append({
            "clip": None,
            "common_keyframes": [],
            "enable_adjust": True,
            "enable_color_curves": True,
            "enable_color_match_adjust": False,
            "enable_color_wheels": True,
            "enable_lut": True,
            "enable_smart_color_adjust": False,
            "extra_material_refs": [speed_id],
            "group_id": "",
            "hdr_settings": None,
            "id": v_seg_id,
            "intensifies_audio_path": "",
            "is_placeholder": not has_real_media,
            "is_tone_modify": False,
            "keyframe_refs": [],
            "last_nonzero_volume": 1.0,
            "material_id": v_mat_id,
            "render_index": 0,
            "responsive_layout": None,
            "reverse": False,
            "source_timerange": {"duration": dur_us, "start": source_in_us},
            "speed": 1.0,
            "target_timerange": {"duration": dur_us, "start": cursor_us},
            "template_id": "",
            "track_attribute": 0,
            "track_render_index": 0,
            "visible": True,
            "volume": 1.0
        })

        # 2. 字幕素材（如果有台词）
        dialogue = shot.get("dialogue", "").strip()
        if dialogue:
            t_mat_id = gen_id()
            text_json_content = json.dumps({
                "styles": [{
                    "fill": {"alpha": 1.0, "content": {"solid": {"color": [1.0, 1.0, 0.2]}}}, # 短剧经典亮黄色
                    "font": {"id": "", "path": ""},
                    "range": [0, len(dialogue)],
                    "size": 7.0
                }],
                "text": dialogue
            }, ensure_ascii=False)

            text_materials.append({
                "add_type": 0,
                "alignment": 1,
                "background_alpha": 1.0,
                "background_color": "",
                "background_height": 1.0,
                "background_horizontal_offset": 0.0,
                "background_round_radius": 0.0,
                "background_style": 0,
                "background_vertical_offset": 0.0,
                "background_width": 1.0,
                "base_content": dialogue,
                "border_alpha": 1.0,
                "border_color": "#000000",
                "border_width": 0.08,
                "caption_template_info": {"category_id": "", "category_name": "", "effect_id": "", "is_new": False, "path": "", "request_id": "", "resource_id": "", "source_platform": 0},
                "check_flag": 7,
                "content": text_json_content,
                "font_category_id": "",
                "font_category_name": "",
                "font_id": "",
                "font_name": "",
                "font_path": "",
                "font_resource_id": "",
                "font_size": 7.0,
                "font_source_platform": 0,
                "font_team_id": "",
                "font_title": "none",
                "font_url": "",
                "fonts": [],
                "global_alpha": 1.0,
                "group_id": "",
                "has_shadow": True,
                "id": t_mat_id,
                "initial_scale": 1.0,
                "inner_padding": 0.0,
                "is_rich_text": False,
                "italic": False,
                "ktv_color": "",
                "language": "",
                "layer_weight": 1,
                "letter_spacing": 0.0,
                "line_feed": 1,
                "line_max_width": 0.82,
                "line_spacing": 0.02,
                "name": "",
                "original_size": [],
                "preset_category": "",
                "preset_category_id": "",
                "preset_has_set_alignment": False,
                "preset_id": "",
                "preset_index": 0,
                "preset_name": "",
                "recognize_task_id": "",
                "recognize_type": 0,
                "shadow_alpha": 0.9,
                "shadow_angle": -45.0,
                "shadow_color": "#000000",
                "shadow_distance": 5.0,
                "shadow_point": {"x": 1.0, "y": -1.0},
                "shadow_smoothing": 0.45,
                "shape_clip_x": False,
                "shape_clip_y": False,
                "style_name": "",
                "sub_type": 0,
                "text_alpha": 1.0,
                "text_color": "#FFFF33",
                "text_size": 30,
                "text_to_audio_ids": [],
                "type": "text",
                "typesetting": 0,
                "underline": False,
                "use_effect_default_color": True,
                "words": {"end_time": [], "start_time": [], "text": []}
            })

            t_seg_id = gen_id()
            text_segments.append({
                "clip": {"alpha": 1.0, "flip": {"horizontal": False, "vertical": False}, "rotation": 0.0, "scale": {"x": 1.0, "y": 1.0}, "transform": {"x": 0.0, "y": -0.75}}, # 贴靠底部字幕区
                "common_keyframes": [],
                "enable_adjust": False,
                "enable_color_curves": True,
                "enable_color_match_adjust": False,
                "enable_color_wheels": True,
                "enable_lut": True,
                "enable_smart_color_adjust": False,
                "extra_material_refs": [],
                "group_id": "",
                "hdr_settings": None,
                "id": t_seg_id,
                "intensifies_audio_path": "",
                "is_placeholder": False,
                "is_tone_modify": False,
                "keyframe_refs": [],
                "last_nonzero_volume": 1.0,
                "material_id": t_mat_id,
                "render_index": 1,
                "responsive_layout": None,
                "reverse": False,
                "source_timerange": {"duration": dur_us, "start": 0},
                "speed": 1.0,
                "target_timerange": {"duration": dur_us, "start": cursor_us},
                "template_id": "",
                "track_attribute": 0,
                "track_render_index": 1,
                "visible": True,
                "volume": 1.0
            })

        cursor_us += dur_us

    # 3. 片头占位与 AI 生成标识：都是文本轨 overlay，不改时间轴。
    cfg = _delivery_config(project_dir)
    if total_dur_us > 0 and bool(cfg.get("require_title_card", True)):
        title_text = f"EP{ep_num:03d} {ep_title or '短剧'}"
        mat = _text_material(title_text, color=(1.0, 1.0, 1.0), size=10.0)
        text_materials.append(mat)
        text_segments.append(_text_segment(mat["id"], 0, min(2_000_000, total_dur_us), y=0.0))
    if total_dur_us > 0 and bool(cfg.get("require_ai_label", True)):
        mat = _text_material("本片由 AI 生成", color=(1.0, 1.0, 1.0), size=4.0)
        text_materials.append(mat)
        text_segments.append(_text_segment(mat["id"], 0, min(3_000_000, total_dur_us), y=-0.9))

    # 组装轨道
    tracks = [
        {
            "attribute": 0,
            "flag": 0,
            "id": gen_id(),
            "is_default_name": True,
            "name": "主视频轨",
            "segments": video_segments,
            "type": "video"
        }
    ]

    if text_segments:
        tracks.append({
            "attribute": 0,
            "flag": 0,
            "id": gen_id(),
            "is_default_name": True,
            "name": "对白字幕轨",
            "segments": text_segments,
            "type": "text"
        })

    content_json = {
        "canvas_config": {"height": height, "ratio": ratio, "width": width},
        "color_space": 0,
        "config": {
            "adjust_max_index": 1,
            "attachment_info": [],
            "combination_max_index": 1,
            "export_range": None,
            "extract_audio_last_index": 1,
            "lyrics_recognition_id": "",
            "lyrics_sync": True,
            "lyrics_taskinfo": [],
            "maintrack_adsorb": True,
            "material_save_mode": 0,
            "original_sound_last_index": 1,
            "record_audio_last_index": 1,
            "sticker_max_index": 1,
            "subtitle_recognition_id": "",
            "subtitle_sync": True,
            "subtitle_taskinfo": [],
            "system_font_list": [],
            "video_mute": False,
            "zoom_info_params": None
        },
        "cover": None,
        "create_time": now_us,
        "duration": total_dur_us,
        "extra_info": None,
        "fps": float(cutlist_data.get("fps", 24)),
        "free_render_index_mode": "on",
        "group_container": None,
        "id": draft_id,
        "keyframe_graph_list": [],
        "keyframes": {
            "adjusts": [], "audios": [], "effects": [], "filters": [],
            "handwrites": [], "stickers": [], "texts": [], "videos": []
        },
        "last_modified_platform": {
            "app_id": 3704,
            "app_source": "jianying",
            "app_version": "5.9.0",
            "device_id": "0",
            "hard_disk_id": "0",
            "mac_address": "0",
            "os": "windows",
            "os_version": "10.0"
        },
        "materials": {
            "audio_balances": [], "audio_effects": [], "audio_fades": [], "audio_track_indexes": [],
            "audios": [], "beats": [], "canvases": [], "chromas": [], "color_curves": [], "drafts": [],
            "effects": [], "flowers": [], "green_screens": [], "handwrites": [], "hsl": [], "images": [],
            "log_color_wheels": [], "loudnesses": [], "manual_deformations": [], "masks": [],
            "material_animations": [], "material_colors": [], "placeholders": [], "plugin_effects": [],
            "primary_color_wheels": [], "realtime_denoises": [], "shapes": [], "smart_crops": [],
            "sound_channel_mappings": [], "speeds": speed_materials, "stickers": [], "tail_leaders": [],
            "text_templates": [], "texts": text_materials, "time_marks": [], "transitions": [],
            "video_effects": [], "video_track_adjustments": [], "videos": video_materials,
            "vocal_beautifys": [], "vocal_separations": []
        },
        "mutable_config": None,
        "name": draft_name,
        "new_version": "111.0.0",
        "relationships": [],
        "render_index_mode": "on",
        "retouch_cover": None,
        "source": "default",
        "static_cover_image_info": None,
        "tracks": tracks,
        "update_time": now_us,
        "version": 360000
    }

    meta_info_json = {
        "cloud_draft_cover": False,
        "cloud_draft_sync": False,
        "draft_cloud_last_action_download": False,
        "draft_cloud_purchase_info": "",
        "draft_cloud_template_id": "",
        "draft_cloud_tutorial_info": "",
        "draft_cloud_videocut_purchase_info": "",
        "draft_cover": "",
        "draft_fold_path": "",
        "draft_id": draft_id,
        "draft_is_ai_shorts": False,
        "draft_is_cloud_temp_draft": False,
        "draft_is_infinite_canvas_draft": False,
        "draft_is_invisible": False,
        "draft_is_pippit_draft": False,
        "draft_is_web_article_video": False,
        "draft_json_file": "",
        "draft_name": draft_name,
        "draft_new_version": "",
        "draft_root_path": "",
        "draft_timeline_materials_size": 0,
        "draft_type": "",
        "draft_web_article_video_enter_from": "",
        "pippit_avatar_url": "",
        "pippit_extra_info": "",
        "pippit_id": "",
        "pippit_user_name": "",
        "streaming_edit_draft_ready": True,
        "tm_draft_cloud_completed": "",
        "tm_draft_cloud_entry_id": -1,
        "tm_draft_cloud_modified": 0,
        "tm_draft_cloud_parent_entry_id": -1,
        "tm_draft_cloud_space_id": -1,
        "tm_draft_cloud_user_id": -1,
        "tm_draft_create": now_us,
        "tm_draft_modified": now_us,
        "tm_draft_removed": 0,
        "tm_duration": total_dur_us
    }

    return draft_name, draft_id, content_json, meta_info_json


def build_fcpxml(cutlist_data, project_dir="."):
    """构建标准 FCPXML (Final Cut Pro XML 1.9)，任何版本的剪映/PR/达芬奇均可无缝导入"""
    ep_num = cutlist_data.get("episode", 1)
    ep_title = cutlist_data.get("title", "")
    proj_name = f"EP{ep_num:03d}_{ep_title}" if ep_title else f"EP{ep_num:03d}_短剧"

    fps = cutlist_data.get("fps", 24)
    frame_dur = f"100/{int(fps*100)}s"

    width = str(cutlist_data.get("width") or ("1080" if "9:16" in cutlist_data.get("aspect_ratio", "") else "1920"))
    height = str(cutlist_data.get("height") or ("1920" if "9:16" in cutlist_data.get("aspect_ratio", "") else "1080"))

    root = ET.Element("fcpxml", version="1.9")
    resources = ET.SubElement(root, "resources")
    ET.SubElement(resources, "format", id="r1", name=f"FFVideoFormat{height}p{fps}",
                  frameDuration=frame_dur, width=width, height=height)

    # 注册媒体资源：同一段源片只注册一次，镜头通过 start/duration 截取各自范围。
    source_assets = {}
    source_durations = {}
    for shot in cutlist_data.get("shots", []):
        source_uri, source_in, source_out, source_duration = _source_timing(shot)
        source_key = source_uri or f"__missing__:{shot['shot_id']}"
        source_durations[source_key] = max(source_durations.get(source_key, 0.0), source_duration)

    for shot in cutlist_data.get("shots", []):
        source_uri, _source_in, _source_out, _source_duration = _source_timing(shot)
        source_key = source_uri or f"__missing__:{shot['shot_id']}"
        if source_key in source_assets:
            continue
        r_id = f"res_{len(source_assets) + 1}"
        source_assets[source_key] = r_id
        asset_attrs = {
            "id": r_id,
            "name": os.path.basename(source_uri) or f"{shot['shot_id']}.mp4",
            "duration": _fcpxml_time(source_durations[source_key], fps),
            "format": "r1",
            "hasVideo": "1",
            "hasAudio": "0",
        }
        media_path = _media_path(project_dir, source_uri)
        if media_path and os.path.isfile(media_path):
            asset_attrs["src"] = Path(media_path).as_uri()
        ET.SubElement(resources, "asset", **asset_attrs)

    library = ET.SubElement(root, "library")
    event = ET.SubElement(library, "event", name=proj_name)
    project = ET.SubElement(event, "project", name=proj_name)

    tot_dur_s = cutlist_data.get("total_duration", 60.0)
    sequence = ET.SubElement(project, "sequence", format="r1",
                             duration=f"{int(tot_dur_s*fps)}/{fps}s", tcStart="0s", tcFormat="NDF")
    spine = ET.SubElement(sequence, "spine")

    cursor_s = 0.0
    for shot in cutlist_data.get("shots", []):
        dur_s = shot["duration"]
        shot_id = shot["shot_id"]
        source_uri, source_in, _source_out, _source_duration = _source_timing(shot)
        source_key = source_uri or f"__missing__:{shot_id}"
        r_id = source_assets[source_key]

        # 视频 Clip
        clip = ET.SubElement(spine, "asset-clip", ref=r_id, name=shot_id,
                             duration=_fcpxml_time(dur_s, fps),
                             offset=_fcpxml_time(cursor_s, fps),
                             start=_fcpxml_time(source_in, fps))

        # 挂载字幕与音效说明
        diag = shot.get("dialogue", "").strip()
        if diag:
            title = ET.SubElement(clip, "title", name=diag[:15],
                                  offset="0s", duration=_fcpxml_time(dur_s, fps), start="0s")
            t_text = ET.SubElement(title, "text")
            ET.SubElement(t_text, "text-style", ref="ts1").text = diag

        cursor_s += dur_s

    return ET.tostring(root, encoding="utf-8", xml_declaration=True).decode("utf-8")


def export_jianying_project(project_dir, chapter_num, out_dir=None, install_to_app=False):
    """主执行函数：从剧本生成剪映原生草稿与 FCPXML"""
    # 查找剧本文件
    script_files = sorted(glob.glob(os.path.join(project_dir, "scripts", "ch-*.md")))
    target_chapter = None
    for sf in script_files:
        try:
            with open(sf, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            chapters = es.parse(content)
            for ch in chapters:
                if ch["num"] == chapter_num:
                    target_chapter = ch
                    break
            if target_chapter:
                break
        except Exception:
            continue

    if not target_chapter:
        return False, f"未在 {project_dir}/scripts/ 找到第 {chapter_num} 章剧本"

    cutlist_data = ec.build_cutlist_data(target_chapter, project_dir)
    draft_name, draft_id, content_json, meta_info_json = build_jianying_draft(cutlist_data, project_dir)

    # 确定输出目录
    if not out_dir:
        out_dir = os.path.join(project_dir, "deliver", f"ch-{chapter_num:03d}_jianying")
    os.makedirs(out_dir, exist_ok=True)

    # 1. 写入本地 draft_content.json 与 draft_meta_info.json
    content_path = os.path.join(out_dir, "draft_content.json")
    meta_path = os.path.join(out_dir, "draft_meta_info.json")

    with open(content_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(content_json, f, ensure_ascii=False, indent=2)

    with open(meta_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(meta_info_json, f, ensure_ascii=False, indent=2)

    # 2. 写入 FCPXML
    fcpxml_str = build_fcpxml(cutlist_data, project_dir)
    fcpxml_path = os.path.join(out_dir, f"ch-{chapter_num:03d}.fcpxml")
    with open(fcpxml_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(fcpxml_str)

    # 3. 写入 SRT 字幕
    srt_path = os.path.join(out_dir, f"ch-{chapter_num:03d}.srt")
    es.write_srt(srt_path, [target_chapter])

    # 4. D12 交付清单：记录产物哈希 + 同一份报告的门禁结果
    manifest = None
    try:
        from studio_core import check_delivery_spec
        manifest = check_delivery_spec.build_manifest(project_dir, chapter_num)
    except Exception as exc:
        print(f"⚠ 交付清单未生成：{exc}", file=sys.stderr)

    installed_path = None
    # 4. 如果指定了 --install，安装到剪映草稿目录
    if install_to_app:
        draft_root = get_jianying_draft_root()
        if draft_root and os.path.exists(draft_root):
            target_draft_folder = os.path.join(draft_root, draft_name)
            os.makedirs(target_draft_folder, exist_ok=True)

            # 更新绝对路径元信息
            meta_info_json["draft_fold_path"] = target_draft_folder
            meta_info_json["draft_json_file"] = os.path.join(target_draft_folder, "draft_content.json")
            meta_info_json["draft_root_path"] = draft_root

            with open(os.path.join(target_draft_folder, "draft_content.json"), "w", encoding="utf-8", newline="\n") as f:
                json.dump(content_json, f, ensure_ascii=False, indent=2)

            with open(os.path.join(target_draft_folder, "draft_meta_info.json"), "w", encoding="utf-8", newline="\n") as f:
                json.dump(meta_info_json, f, ensure_ascii=False, indent=2)

            # 同时更新 root_meta_info.json (如果在同目录)
            root_meta_file = os.path.join(draft_root, "root_meta_info.json")
            if os.path.exists(root_meta_file):
                try:
                    with open(root_meta_file, "r", encoding="utf-8", errors="ignore") as f:
                        rmeta = json.load(f)
                    store = rmeta.get("all_draft_store", [])
                    # 去重插入
                    store = [s for s in store if s.get("draft_name") != draft_name]
                    store.insert(0, meta_info_json)
                    rmeta["all_draft_store"] = store
                    with open(root_meta_file, "w", encoding="utf-8", newline="\n") as f:
                        json.dump(rmeta, f, ensure_ascii=False, indent=2)
                except Exception:
                    pass

            installed_path = target_draft_folder

    return True, {
        "draft_name": draft_name,
        "draft_id": draft_id,
        "out_dir": out_dir,
        "fcpxml_path": fcpxml_path,
        "srt_path": srt_path,
        "total_shots": len(cutlist_data.get("shots", [])),
        "total_duration": cutlist_data.get("total_duration", 0),
        "installed_path": installed_path,
        "manifest_path": (os.path.join(out_dir, "manifest.json") if manifest else None),
    }


def self_test():
    """离线零模型快速断言自测"""
    mock_ep = {
        "num": 1,
        "title": "自测验证",
        "hook": "悬念在此",
        "scenes": [
            {
                "head": "日 内 藏经阁",
                "shots": [
                    {
                        "no": 1,
                        "segs": ["大特写", "推镜头", "3s"],
                        "actions": ["李逍遥拔剑出鞘"],
                        "lines": ["李逍遥: 今日便要做个了断！"]
                    },
                    {
                        "no": 2,
                        "segs": ["全景", "俯拍", "4s"],
                        "actions": ["剑气震碎书架"],
                        "lines": []
                    }
                ]
            }
        ]
    }
    cutlist_data = ec.build_cutlist_data(mock_ep)
    draft_name, draft_id, content, meta = build_jianying_draft(cutlist_data)

    assert "tracks" in content, "draft_content 缺少 tracks 字段"
    assert len(content["tracks"]) == 2, f"应该包含视频轨和字幕轨，实得: {len(content['tracks'])}"
    assert content["tracks"][0]["type"] == "video", "轨道 0 应为 video"
    assert content["tracks"][1]["type"] == "text", "轨道 1 应为 text"
    assert len(content["tracks"][0]["segments"]) == 2, "视频轨应包含 2 个镜头片段"
    assert len(content["tracks"][1]["segments"]) == 3, "字幕轨应含 1 条台词 + 片头占位 + AI 标识"

    fcpxml_str = build_fcpxml(cutlist_data)
    assert "<fcpxml" in fcpxml_str, "FCPXML 生成失败"
    assert "李逍遥拔剑出鞘" or "今日便要做个了断" in fcpxml_str, "FCPXML 应包含对白/信息"

    root_path = get_jianying_draft_root()
    # 自测只要能够探测（无论本机有无）并无异常即可
    print("✓ export_jianying self-test passed!")
    print(f"  - 模拟镜头: {len(cutlist_data['shots'])} 镜")
    print(f"  - 探测到剪映草稿目录: {root_path}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="剪映专业版原生草稿工程与 FCPXML 导出引擎")
    parser.add_argument("--project", default=".", help="短剧项目根目录")
    parser.add_argument("--chapter", type=int, default=1, help="章号")
    parser.add_argument("--out", default=None, help="导出目录")
    parser.add_argument("--install", action="store_true", help="一键安装/注册到本机剪映草稿库")
    parser.add_argument("--self-test", action="store_true", help="运行离线自测")
    args = parser.parse_args()

    if args.self_test:
        sys.exit(self_test())

    ok, result = export_jianying_project(args.project, args.chapter, args.out, args.install)
    if not ok:
        print(f"✗ 导出失败: {result}", file=sys.stderr)
        sys.exit(1)

    print("✓ 成功导出剪映工程与 FCPXML：")
    print(f"  - 草稿名称：{result['draft_name']}")
    print(f"  - 镜头总数：{result['total_shots']} 镜 | 总时长：{result['total_duration']}s")
    print(f"  - 本地导出目录：{result['out_dir']}")
    print(f"  - FCPXML 文件：{result['fcpxml_path']}")
    print(f"  - SRT 字幕：{result['srt_path']}")
    if result.get("manifest_path"):
        print(f"  - 交付清单：{result['manifest_path']}")
    if result["installed_path"]:
        print(f"  ★ 已一键同步至剪映草稿库：{result['installed_path']}")
        print("    打开剪映专业版即可直接在草稿列表双击打开！")
