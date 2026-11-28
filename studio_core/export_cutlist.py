#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""export_cutlist.py — 行业标准短剧剪辑单与 FFmpeg 自动化后期成片引擎

吸收 zenstory-ai/drama-skills 的 short-drama-edit 规范与剪辑单理念：
1. 填补“提示词交付”到“视频成片”之间的工业化断层；
2. 产出可读性极高、供剪辑师/导演对轨的【剪辑单.md】（含时间码出入点、转场、Ducking、台词音频对齐）；
3. 产出结构化【cutlist.json】与标准 FFmpeg 【concat.txt】；
4. 生成一键成片脚本（render.bat / render.sh）；
5. 支持 --render 一键驱动系统 ffmpeg 进行切片拼接、字幕烧录与音视频合成。

用法（统一走 studio，不再提供模块级 CLI）：
    Web 交付页的「导出分镜表」
    Web 交付页的「导出分镜表」
    Web 交付页的「导出分镜表」
    Web 交付页的「导出分镜表」
"""

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import datetime


from studio_core import export_shotlist as es # noqa: E402
from studio_core import media_provenance as mp # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SFX_KEYWORDS = {
    "剑": "拔剑出鞘破空声 / 金属撞击",
    "刀": "厚重刀刃挥砍破空声",
    "拳": "沉闷肉体撞击音效",
    "掌": "气劲冲击波与掌风呼啸",
    "刺": "锐器急促刺击刺破风声",
    "斩": "凌厉重斩裂帛破空声",
    "震": "低频低音震波与碎石飞溅",
    "摔": "重物砸地扬尘闷响",
    "步": "急促脚步靴底摩擦声",
    "雨": "淅沥雨声与湿地踏水声",
    "风": "呼啸山风卷过草木声",
    "雷": "低沉滚雷闷响",
    "门": "木质大门沉重推开合页吱呀声",
    "杯": "瓷器碎裂脆响",
    "书": "纸页急翻与纸灰燃烧噼啪声",
}


def format_tc(seconds):
    """格式化为 MM:SS.mmm 时间码"""
    mm = int(seconds // 60)
    ss = int(seconds % 60)
    mmm = int(round((seconds - int(seconds)) * 1000))
    return f"{mm:02d}:{ss:02d}.{mmm:03d}"


def detect_sfx(action_text):
    """根据动作文本推荐匹配的环境音效"""
    found = []
    for k, v in SFX_KEYWORDS.items():
        if k in action_text and v not in found:
            found.append(v)
    return " ； ".join(found) if found else "环境空间底噪 (Room Tone)"


def _media_time(seconds):
    return format_tc(float(seconds))


def segment_media_map(project_dir, ep_num):
    """Map script shot numbers to existing Studio segment files and source intervals.

    只读 storyboard/ch-NNN.json；旧 model/ 已删除，不再回退。
    """
    if not project_dir:
        return {}
    storyboard_path = os.path.join(project_dir, "storyboard", f"ch-{ep_num:03d}.json")
    try:
        with open(storyboard_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}

    out = {}
    media_dir = os.path.join(project_dir, "deliver", "videos")
    segments = data.get("segments") or []
    for position, segment in enumerate(segments, 1):
        if not isinstance(segment, dict):
            continue
        try:
            seg_no = int(segment.get("segment_id", segment.get("index", position)))
        except (TypeError, ValueError):
            continue
        candidates = (
            f"seg_{ep_num:03d}_{seg_no:02d}.mp4",
            f"segment_{ep_num:03d}_{seg_no:03d}.mp4",
        )
        media_name = next((name for name in candidates
                           if os.path.isfile(os.path.join(media_dir, name))), candidates[0])
        media_uri = os.path.relpath(
            os.path.join(media_dir, media_name), project_dir).replace("\\", "/")
        cursor = 0.0
        for shot in segment.get("shots") or []:
            try:
                shot_no = int(shot.get("no"))
                duration = float(shot.get("dur_sec") or shot.get("duration_sec") or 0)
            except (AttributeError, TypeError, ValueError):
                continue
            if duration <= 0:
                continue
            out[shot_no] = {
                "media_uri": media_uri,
                "segment": seg_no,
                "in_seconds": round(cursor, 3),
                "out_seconds": round(cursor + duration, 3),
            }
            cursor += duration
    return out


def resolve_video_source(project_dir, ep_num, shot_no, duration, segment_map=None):
    """Resolve a cut row without fabricating shot clips from segment-level media."""
    shot_uri = f"media/ch-{ep_num:03d}/shot_{shot_no:02d}.mp4"
    if project_dir and os.path.isfile(os.path.join(project_dir, shot_uri)):
        return {
            "video_file": shot_uri,
            "source_media_uri": shot_uri,
            "media_source": "shot",
            "source_segment": None,
            "source_in": "00:00.000",
            "source_out": _media_time(duration),
            "source_in_seconds": 0.0,
            "source_out_seconds": round(float(duration), 3),
        }

    segment = (segment_map or {}).get(int(shot_no))
    if segment:
        return {
            "video_file": segment["media_uri"],
            "source_media_uri": segment["media_uri"],
            "media_source": "segment",
            "source_segment": segment["segment"],
            "source_in": _media_time(segment["in_seconds"]),
            "source_out": _media_time(segment["out_seconds"]),
            "source_in_seconds": segment["in_seconds"],
            "source_out_seconds": segment["out_seconds"],
        }

    return {
        "video_file": shot_uri,
        "source_media_uri": shot_uri,
        "media_source": "shot",
        "source_segment": None,
        "source_in": "00:00.000",
        "source_out": _media_time(duration),
        "source_in_seconds": 0.0,
        "source_out_seconds": round(float(duration), 3),
    }


def production_qc_status(project_dir, ep_num):
    """Return unaccepted image/video tasks when a producer manifest exists."""
    if not project_dir:
        return {"has_manifest": False, "pending": []}
    manifest_path = mp.chapter_manifest_path(project_dir, int(ep_num))
    if not os.path.isfile(manifest_path):
        return {"has_manifest": False,
                "pending": [{"task_id": "production_manifest", "status": "missing",
                             "target_file": manifest_path, "reason": "manifest_required"}]}
    try:
        with open(manifest_path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, ValueError):
        return {"has_manifest": True, "pending": ["production_manifest.json:invalid"]}
    pending = []
    root = os.path.realpath(project_dir)
    source_prov = manifest.get("provenance") or {}
    source_hashes = source_prov.get("source_hashes") or {}
    source_paths = source_prov.get("source_paths") or {}
    for source_name, expected_hash in source_hashes.items():
        rel = source_paths.get(source_name)
        if not expected_hash or not rel:
            continue
        source_path = os.path.realpath(os.path.join(root, str(rel).replace("/", os.sep)))
        try:
            inside_root = os.path.commonpath([root, source_path]) == root
        except ValueError:
            inside_root = False
        actual_hash = mp.sha256_file(source_path) if inside_root else None
        if actual_hash != expected_hash:
            pending.append({"task_id": "source:%s" % source_name, "status": "stale",
                            "target_file": rel, "reason": "source_hash_changed"})
    for group in ("images", "videos", "voices"):
        for task in (manifest.get("tasks") or {}).get(group, []):
            target = str(task.get("target_file") or task.get("source_media_uri") or "")
            target = target.lstrip("/\\").replace("\\", "/")
            path = os.path.realpath(os.path.join(root, target.replace("/", os.sep))) if target else ""
            try:
                inside_root = bool(path and os.path.commonpath([root, path]) == root)
            except ValueError:
                inside_root = False
            if not inside_root:
                path = ""
            artifact = (task.get("provenance") or {}).get("artifact") or {}
            actual = mp.sha256_file(path)
            review = task.get("review") or {}
            machine_qc = task.get("qc") or {}
            stale = bool(artifact.get("sha256") and actual != artifact.get("sha256"))
            review_ok = review.get("decision") == "accepted" and review.get("artifact_sha256") == actual
            provenance_ok = (artifact.get("path") == target and bool(artifact.get("sha256"))
                             and bool((task.get("provenance") or {}).get("request_id")))
            machine_qc_ok = (machine_qc.get("artifact_sha256") == actual
                             and machine_qc.get("decode_status") == "passed")
            refs_ok = True
            for ref in (task.get("provenance") or {}).get("references") or []:
                uri = str(ref.get("uri") or "").split("?", 1)[0].replace("\\", "/").lstrip("/")
                expected_ref_hash = ref.get("sha256")
                if not uri:
                    continue
                if not expected_ref_hash or ".." in uri.split("/"):
                    refs_ok = False
                    break
                ref_path = os.path.realpath(os.path.join(root, uri.replace("/", os.sep)))
                try:
                    ref_inside = os.path.commonpath([root, ref_path]) == root
                except ValueError:
                    ref_inside = False
                if not ref_inside or mp.sha256_file(ref_path) != expected_ref_hash:
                    refs_ok = False
                    break
            if (task.get("status") != "accepted" or stale or not actual or not provenance_ok
                    or not review_ok or not machine_qc_ok or not refs_ok):
                if not actual:
                    reason = "missing_media"
                elif stale:
                    reason = "artifact_hash_changed"
                elif not provenance_ok:
                    reason = "artifact_provenance_missing"
                elif not machine_qc_ok:
                    reason = "machine_qc_missing_or_stale"
                elif not refs_ok:
                    reason = "reference_snapshot_stale"
                elif not review_ok:
                    reason = "human_review_missing_or_stale"
                else:
                    reason = "not_accepted"
                pending.append({"task_id": task.get("task_id"), "status": task.get("status", "planned"),
                                "target_file": target,
                                "reason": reason})
    return {"has_manifest": True, "pending": pending}


ASPECT_DIMENSIONS = {
    "16:9": (1920, 1080),
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "4:3": (1440, 1080),
    "3:4": (1080, 1440),
    "21:9": (2560, 1080),
}


def aspect_frame(value):
    """→ (ratio, width, height)。真源是项目 drama_meta.aspect_ratio，缺省 16:9。"""
    raw = str(value or "").strip()
    ratio = raw.split("(")[0].strip()
    if ratio not in ASPECT_DIMENSIONS:
        probe = ratio.replace("：", ":")
        ratio = next((k for k in ASPECT_DIMENSIONS if k in probe), "16:9")
    width, height = ASPECT_DIMENSIONS[ratio]
    return ratio, width, height


def project_aspect_ratio(project_dir):
    if not project_dir:
        return "16:9"
    try:
        with open(os.path.join(project_dir, "drama_meta.json"), encoding="utf-8") as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        return "16:9"
    return str(meta.get("aspect_ratio") or "16:9")


def build_cutlist_data(ep, project_dir=None, audio_mode="native"):
    """Build a native cutlist, or a strictly validated per-shot external voice timeline."""
    if audio_mode not in ("native", "external"):
        raise ValueError("audio_mode must be native or external")
    ep_num = ep.get("num", 1)
    ep_title = ep.get("title", "")
    hook = ep.get("hook", "")

    shots_data = []
    cursor = 0.0
    global_idx = 1
    total_scenes = len(ep.get("scenes", []))
    segment_map = segment_media_map(project_dir, ep_num)

    for sc_idx, sc in enumerate(ep.get("scenes", [])):
        scene_head = sc.get("head", f"场次 {sc_idx + 1}")
        is_last_scene = (sc_idx == total_scenes - 1)
        scene_shots = sc.get("shots", [])
        total_scene_shots = len(scene_shots)

        for sh_idx, sh in enumerate(scene_shots):
            is_last_shot_of_scene = (sh_idx == total_scene_shots - 1)
            is_last_shot_of_ep = is_last_scene and is_last_shot_of_scene

            dur = es.shot_duration(sh)
            if audio_mode == "external" and (not math.isfinite(dur) or dur <= 0):
                from studio_core.tts_duration import ExternalAudioError
                raise ExternalAudioError([{"level": "FAIL", "code": "tts.shot_duration_unknown",
                                           "shot_id": sh["no"], "message": "Shot duration must be finite and positive."}])
            in_tc = format_tc(cursor)
            out_tc = format_tc(cursor + dur)

            # 转场逻辑判断
            if is_last_shot_of_ep:
                if hook:
                    transition = "黑场淡出 (Fade to Black 0.8s) · 悬念留白"
                else:
                    transition = "慢速淡出 (Fade Out 0.5s)"
            elif is_last_shot_of_scene:
                transition = "叠化转场 (Dissolve 0.5s) · 场次切换"
            else:
                transition = "硬切 (Hard Cut)"

            segs = sh.get("segs", [])
            size = segs[0] if segs else "中景"
            cam = segs[1] if len(segs) > 1 else "固定"
            actions = "；".join(sh.get("actions", [])) or "主体动作"
            lines = sh.get("lines", [])

            # 音频轨道提炼
            dialogue_clean = "／".join([es.subtitle_text(l) for l in lines if l])
            sfx_desc = detect_sfx(actions)

            # Ducking 规约：有台词时压低 BGM 6dB
            if lines:
                ducking = "Ducking -6dB (对白避让)"
                bgm_note = "低频氛围衬底 (Dialogue Bed)"
            else:
                ducking = "0dB (正常电平)"
                bgm_note = "旋律/节奏推进 (Action/Tension)"

            shot_id_str = f"ch-{ep_num:03d}_shot-{sh['no']:02d}"
            video_source = resolve_video_source(
                project_dir, ep_num, sh["no"], dur, segment_map)
            audio_file = f"media/ch-{ep_num:03d}/voice_{sh['no']:02d}.mp3" if lines else ""

            shots_data.append({
                "index": global_idx,
                "shot_no": sh["no"],
                "shot_id": shot_id_str,
                "scene": scene_head,
                "in_time": in_tc,
                "out_time": out_tc,
                "duration": dur,
                "size": size,
                "camera_move": cam,
                "transition": transition,
                "action": actions,
                "dialogue": dialogue_clean,
                "dialogue_raw": lines,
                "sfx": sfx_desc,
                "bgm_note": bgm_note,
                "ducking": ducking,
                **video_source,
                "audio_file": audio_file,
            })

            cursor += dur
            global_idx += 1

    ratio, width, height = aspect_frame(project_aspect_ratio(project_dir))
    data = {
        "episode": ep_num,
        "audio_mode": audio_mode,
        "title": ep_title,
        "hook": hook,
        "aspect_ratio": f"{ratio} ({width}x{height})",
        "width": width,
        "height": height,
        "fps": 24,
        "total_shots": len(shots_data),
        "total_duration": round(cursor, 1),
        "total_duration_formatted": format_tc(cursor),
        "shots": shots_data
    }
    if audio_mode == "external":
        # Native mode deliberately never acquires or requires TTS measurements.
        data["total_duration"] = cursor
        _prepare_external_audio(data, project_dir)
    return data


def _prepare_external_audio(data, project_dir, check_selection=False):
    """Re-probe before rendering, and reject stale cutlists instead of shifting/clipping speech."""
    from studio_core import tts_duration

    issues, current = tts_duration._external_audio_plan(project_dir, data["episode"])
    if issues:
        raise tts_duration.ExternalAudioError(issues)

    def stale(message, shot_id=None):
        raise tts_duration.ExternalAudioError([
            {"level": "FAIL", "code": "tts.cutlist_stale", "shot_id": shot_id, "message": message}])

    shots = data["shots"]
    if [s["shot_no"] for s in shots] != [s["shot_id"] for s in current]:
        stale("Cutlist shot order/coverage differs from the current script; rebuild it.")
    cursor = 0.0
    for shot, row in zip(shots, current):
        duration = float(shot["duration"])
        dialogue = "\n".join(filter(None, (es.subtitle_text(line) for line in shot["dialogue_raw"])))
        if (not math.isfinite(duration) or abs(duration - row["shot_dur"]) > 1e-9
                or dialogue != row["dialogue"]):
            stale("Cutlist dialogue/duration differs from the current script; rebuild it.", row["shot_id"])
        source_in, source_out = float(shot["source_in_seconds"]), float(shot["source_out_seconds"])
        if (not math.isfinite(source_in) or not math.isfinite(source_out) or source_in < 0
                or abs(source_out - source_in - duration) > 0.001):
            stale("Source interval must cover the entire allocated shot.", row["shot_id"])
        selection = {"audio_file": row["audio_file"],
                     "audio_sha256": row.get("artifact_sha256"),
                     "audio_prompt_hash": row.get("prompt_hash"),
                     "audio_request_id": row.get("request_id")}
        if check_selection and any(shot.get(k) != v for k, v in selection.items()):
            stale("Selected voice take changed since cutlist creation; rebuild and review it.", row["shot_id"])
        shot.update(selection)
        shot.update(in_seconds=cursor, out_seconds=cursor + duration,
                    audio_start_seconds=cursor if row["audio_file"] else None,
                    audio_duration_sec=row.get("duration_sec"),
                    audio_duration_source=row.get("duration_source"))
        cursor += duration
    total = float(data["total_duration"])
    if not math.isfinite(total) or abs(total - cursor) > 1e-9:
        stale("Cutlist total duration differs from the current timeline.")


def _external_render_command(ffmpeg_exe, data, project_dir, out_mp4):
    """Compile video-only shot intervals and replace native audio with validated voices.

    Paths stay in argv, never in a filter or concat file. Only video is trimmed;
    the finite silence bed and longest mix preserve every speech sample.
    """
    cmd = [ffmpeg_exe, "-y"]
    filters, video_labels, audio_labels = [], [], ["[silence]"]
    for index, shot in enumerate(data["shots"]):
        rel = str(shot["video_file"]).replace("\\", "/")
        path = "" if (rel.startswith("/") or ":" in rel or any(c in rel for c in "\r\n\x00?")) else mp._safe_project_path(project_dir, rel)
        if not path:
            raise ValueError("External rendering requires project-local video files")
        cmd.extend(["-i", path])
        filters.append("[%d:v:0]trim=start=%.9f:end=%.9f,setpts=PTS-STARTPTS[v%d]" % (
            index, shot["source_in_seconds"], shot["source_out_seconds"], index))
        video_labels.append("[v%d]" % index)
    filters.append("%sconcat=n=%d:v=1:a=0[video]" % ("".join(video_labels), len(video_labels)))
    filters.append("anullsrc=r=48000:cl=stereo:d=%.9f[silence]" % data["total_duration"])
    input_index = len(data["shots"])
    for shot in data["shots"]:
        if not shot["audio_file"]:
            continue
        cmd.extend(["-i", mp._safe_project_path(project_dir, shot["audio_file"])])
        label = "voice%d" % input_index
        delay_samples = round(shot["audio_start_seconds"] * 48000)
        filters.append("[%d:a:0]aresample=48000,asetpts=PTS-STARTPTS,adelay=%dS:all=1[%s]" % (
            input_index, delay_samples, label))
        audio_labels.append("[%s]" % label)
        input_index += 1
    filters.append("%samix=inputs=%d:duration=longest:dropout_transition=0:normalize=0[audio]" % (
        "".join(audio_labels), len(audio_labels)))
    cmd.extend(["-filter_complex", ";".join(filters), "-map", "[video]", "-map", "[audio]",
                "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-c:a", "aac", out_mp4])
    return cmd


def render_cutlist_md(data):
    """渲染为供导演/剪辑师使用的标准 Markdown 剪辑单"""
    lines = []
    ep_str = f"第 {data['episode']} 章" + (f" · {data['title']}" if data["title"] else "")
    lines.append(f"# {ep_str} 工业级短剧剪辑单 (Edit Cut-List)")
    lines.append("")
    lines.append("> **规范说明**：本剪辑单遵循影视工业级对轨标准，将镜头视觉、转场动作、对白字幕与音频轨道（SFX/BGM/Ducking）精准对齐。")
    lines.append("")
    lines.append("### 📋 剪辑工程元数据")
    lines.append(f"- **画面画幅**：`{data['aspect_ratio']}` （红果/横屏 16:9 标准）")
    lines.append(f"- **基准帧率**：`{data['fps']} fps`")
    lines.append(f"- **总镜头数**：`{data['total_shots']} 镜`")
    lines.append(f"- **总成片时长**：`{data['total_duration']}s`（约 `{data['total_duration_formatted']}`）")
    if data["hook"]:
        lines.append(f"- **章末高潮悬念（Cliffhanger）**：`{data['hook']}`")
    lines.append("")

    lines.append("### 🎬 视频时间线轨道 (Video Timeline Track)")
    lines.append("")
    lines.append("| 序号 | 镜号 | 入点 (In) | 出点 (Out) | 时长 | 景别 / 运镜 | 转场 (Transition) | 关联画面文件 | 源片区间 | 画面核心动作与剪辑点 |")
    lines.append("|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---|:---:|:---|")
    for s in data["shots"]:
        lines.append(f"| {s['index']} | 镜 {s['shot_no']} | `{s['in_time']}` | `{s['out_time']}` | {s['duration']}s | "
                     f"{s['size']} · {s['camera_move']} | {s['transition']} | `{s['video_file']}` | "
                     f"`{s['source_in']}–{s['source_out']}` | {s['action']} |")
    lines.append("")

    lines.append("### 🎙️ 音频与台词对轨表 (Audio & Subtitle Track)")
    lines.append("")
    lines.append("| 镜号 | 时间区间 | 台词字幕内容 (Subtitle) | 配音文件 (Voice/TTS) | 音效设计 (SFX) | 背景音乐与避让 (BGM & Ducking) |")
    lines.append("|:---:|:---:|:---|:---|:---|:---|")
    for s in data["shots"]:
        dlg = s["dialogue"] if s["dialogue"] else "*(无对白)*"
        vo = f"`{s['audio_file']}`" if s["audio_file"] else "—"
        lines.append(f"| 镜 {s['shot_no']} | `{s['in_time']}` ~ `{s['out_time']}` | {dlg} | {vo} | {s['sfx']} | {s['bgm_note']} · `{s['ducking']}` |")
    lines.append("")

    if data["hook"]:
        lines.append("### ⚡ 章末节奏与钩子调控 (Cliffhanger Pacing)")
        lines.append(f"1. **停顿与留白**：最后一镜（镜 {data['shots'][-1]['shot_no']}）结束处保留 0.8s 黑场或关键动作定格，严禁对白未落音即切断。")
        lines.append(f"2. **音乐骤停 / 重音冲击**：章末台词「{data['hook']}」出现瞬间，BGM 建议做骤停或低频轰鸣重音（Sub Boom），强化悬念粘性。")
        lines.append("")

    lines.append("### 🛠️ FFmpeg 一键合成指南")
    if data.get("audio_mode", "native") == "external":
        lines.append("外部配音模式会替换原视频全部音轨，无对白镜头保留静音；不生成延迟执行脚本。")
        lines.append("执行时重新校验现用配音、实测时长和生产 QC：")
        lines.append("```bash")
        lines.append(f"在 Web 交付页导出分镜表（第 {data['episode']} 章，外部配音模式）")
        lines.append("```")
        return "\n".join(lines)
    lines.append("各镜头的源媒体生成就绪后，按上表中的 **关联画面文件** 与 **源片区间** 补齐素材；段级 Studio 输出无需拆成逐镜文件，执行同级目录下的自动化成片脚本即可完成初剪对轨：")
    lines.append("```bash")
    lines.append("# Windows 一键合成命令")
    lines.append(f"render_ch-{data['episode']:03d}.bat")
    lines.append("# 或 Linux / Mac 命令")
    lines.append(f"bash render_ch-{data['episode']:03d}.sh")
    lines.append("```")
    lines.append("")

    return "\n".join(lines)


def generate_ffmpeg_scripts(cutlist_data, output_dir):
    """在目标目录下生成 concat.txt 与自动化渲染 shell / bat 脚本"""
    if cutlist_data.get("audio_mode", "native") != "native":
        raise ValueError("外部配音模式不支持一键渲染脚本；在 Web 交付页按外部配音模式导出分镜表，执行时重新校验。")
    ep_num = cutlist_data["episode"]
    os.makedirs(output_dir, exist_ok=True)

    concat_path = os.path.join(output_dir, f"concat_ch-{ep_num:03d}.txt")
    bat_path = os.path.join(output_dir, f"render_ch-{ep_num:03d}.bat")
    sh_path = os.path.join(output_dir, f"render_ch-{ep_num:03d}.sh")
    srt_name = f"ch-{ep_num:03d}.srt"
    out_mp4_name = f"ch-{ep_num:03d}_roughcut.mp4"

    # 1. 写入 concat.txt
    with open(concat_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"# Concat file for Chapter {ep_num}\n")
        for s in cutlist_data["shots"]:
            # Keep the original segment as the source; trim by its recorded boundaries.
            media_uri = str(s.get("source_media_uri") or s["video_file"])
            escaped = media_uri.replace("\\", "/").replace("'", "\\'")
            f.write(f"file '{escaped}'\n")
            if s.get("media_source") == "segment":
                f.write("inpoint %.3f\n" % float(s["source_in_seconds"]))
                f.write("outpoint %.3f\n" % float(s["source_out_seconds"]))

    # 2. 写入 Windows BAT
    bat_content = f"""@echo off
chcp 65001 > nul
rem concat 内的切片是「相对项目根」写的；双击运行时 cwd 未必是项目根，
rem 先切到脚本自身所在目录，保证相对路径可解析。
cd /d "%~dp0"
echo ========================================================
echo  短剧第 {ep_num} 章 FFmpeg 自动化后期初剪合成
echo ========================================================

where ffmpeg >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] 未检测到 ffmpeg 命令，请确保已安装 FFmpeg 并加入 PATH 环境变量。
    pause
    exit /b 1
)

echo [1/2] 正在拼接镜头片段并对轨字幕...
if exist "{srt_name}" (
    ffmpeg -y -f concat -safe 0 -i "concat_ch-{ep_num:03d}.txt" -vf "subtitles={srt_name}:force_style='FontSize=16,Alignment=2,MarginV=30'" -c:v libx264 -preset fast -crf 20 -c:a aac "{out_mp4_name}"
) else (
    ffmpeg -y -f concat -safe 0 -i "concat_ch-{ep_num:03d}.txt" -c:v libx264 -preset fast -crf 20 -c:a aac "{out_mp4_name}"
)

rem 成败以成片是否真的产出为准，而不是只看 errorlevel
if exist "{out_mp4_name}" (
    echo ========================================================
    echo [SUCCESS] 第 {ep_num} 章成片合成完成: {out_mp4_name}
    echo ========================================================
) else (
    echo [ERROR] 未产成片，请检查各切片视频格式与分辨率是否一致。
)
pause
"""
    with open(bat_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(bat_content)

    # 3. 写入 Linux / Mac SH
    sh_content = f"""#!/bin/bash
set -e
# 同上：先切到脚本自身目录，保证 concat 内相对路径可解析
cd "$(dirname "$0")"

echo "========================================================"
echo " 短剧第 {ep_num} 章 FFmpeg 自动化后期初剪合成"
echo "========================================================"

if ! command -v ffmpeg &> /dev/null; then
    echo "[ERROR] 未检测到 ffmpeg 命令，请先安装 ffmpeg。"
    exit 1
fi

echo "[1/2] 正在拼接镜头片段..."
if [ -f "{srt_name}" ]; then
    ffmpeg -y -f concat -safe 0 -i "concat_ch-{ep_num:03d}.txt" -vf "subtitles={srt_name}:force_style='FontSize=16,Alignment=2,MarginV=30'" -c:v libx264 -preset fast -crf 20 -c:a aac "{out_mp4_name}"
else
    ffmpeg -y -f concat -safe 0 -i "concat_ch-{ep_num:03d}.txt" -c:v libx264 -preset fast -crf 20 -c:a aac "{out_mp4_name}"
fi

if [ -s "{out_mp4_name}" ]; then
    echo "========================================================"
    echo "[SUCCESS] 第 {ep_num} 章成片合成完成: {out_mp4_name}"
    echo "========================================================"
else
    echo "[ERROR] 未产成片，请检查各切片视频格式与分辨率是否一致。"
    exit 1
fi
"""
    with open(sh_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(sh_content)

    return concat_path, bat_path, sh_path


def execute_render_job(cutlist_data, project_dir, media_dir=None):
    """执行成片合成任务：检查素材、检查 ffmpeg、组装成片"""
    ep_num = cutlist_data["episode"]
    audio_mode = cutlist_data.get("audio_mode", "native")
    if audio_mode not in ("native", "external"):
        return False, "invalid_audio_mode"
    if audio_mode == "external":
        try:
            _prepare_external_audio(cutlist_data, project_dir, check_selection=True)
        except (ValueError, TypeError, KeyError) as exc:
            return False, "external_audio_invalid: " + str(exc)
    target_media = media_dir or os.path.join(project_dir, "media", f"ch-{ep_num:03d}")
    os.makedirs(target_media, exist_ok=True)

    qc = production_qc_status(project_dir, ep_num)
    if qc["pending"]:
        print("✗ 生产工单仍有未验收图片/视频，拒绝进入成片渲染:", file=sys.stderr)
        for task in qc["pending"][:8]:
            if isinstance(task, dict):
                print("  - %(task_id)s [%(status)s] %(target_file)s" % task, file=sys.stderr)
            else:
                print("  - " + str(task), file=sys.stderr)
        return False, "production_qc_pending"

    # 检查 ffmpeg 是否可用
    ffmpeg_exe = shutil.which("ffmpeg")
    if not ffmpeg_exe:
        if audio_mode == "external":
            return False, "ffmpeg_not_found"
        print("⚠ 系统 PATH 中未检测到 ffmpeg，跳过直接渲染。")
        print("  已生成剪辑单、concat.txt 与渲染脚本，安装 ffmpeg 后可双击运行。")
        return False, "ffmpeg_not_found"

    # 检查视频切片是否存在
    missing_files = []
    for s in cutlist_data["shots"]:
        p = os.path.join(project_dir, s["video_file"])
        if not os.path.isfile(p):
            missing_files.append(s["video_file"])

    if missing_files:
        if audio_mode == "external":
            return False, "media_missing"
        readme_path = os.path.join(target_media, "README.md")
        if not os.path.isfile(readme_path):
            with open(readme_path, "w", encoding="utf-8", newline="\n") as f:
                f.write(f"# 第 {ep_num} 章视频切片放置目录\n\n")
                f.write("请按剪辑单中的源片引用补齐媒体：\n\n")
                for s in cutlist_data["shots"]:
                    if s.get("media_source") == "segment":
                        f.write(
                            f"- `{s['source_media_uri']}` · "
                            f"{s['source_in']}–{s['source_out']} "
                            f"(镜 {s['shot_no']} · {s['duration']}s · {s['action']})\n"
                        )
                    else:
                        f.write(f"- `{os.path.basename(s['video_file'])}` (镜 {s['shot_no']} · {s['duration']}s · {s['action']})\n")
        print(f"⚠ 在 {target_media} 中发现 {len(missing_files)} 个切片尚未生成，无法立即拼装。")
        print(f"  已生成说明文件 {readme_path}，待切片生成完毕后即可执行成片渲染。")
        return False, "media_missing"

    concat_file = os.path.join(project_dir, f"concat_ch-{ep_num:03d}.txt")
    out_mp4 = os.path.join(project_dir, "deliver", f"ch-{ep_num:03d}_roughcut.mp4")
    os.makedirs(os.path.dirname(out_mp4), exist_ok=True)

    cmd = [
        ffmpeg_exe, "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", concat_file,
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "20",
        "-c:a", "aac",
        out_mp4
    ]

    print(f"🚀 开始执行 FFmpeg 拼接合成 -> {out_mp4} ...")
    try:
        if audio_mode == "external":
            cmd = _external_render_command(ffmpeg_exe, cutlist_data, project_dir, out_mp4)
        # concat 内的切片路径是「相对项目根」写的，必须把工作目录钉在项目根，
        # 否则 FFmpeg 会按调用进程的 cwd 解析，切片齐备也会报 "No such file"。
        res = subprocess.run(
            cmd, cwd=project_dir, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace"
        )
        # 成败以成片是否真的落盘为准：ffmpeg 在部分失败场景仍可能返回 0，
        # 只看返回码会把「什么都没产出」误报成渲染成功。
        produced = os.path.isfile(out_mp4) and os.path.getsize(out_mp4) > 1024
        if res.returncode == 0 and produced:
            probe_exe = shutil.which("ffprobe")
            if not probe_exe:
                return False, "ffprobe_not_found"
            probe = subprocess.run(
                [probe_exe, "-v", "error", "-show_entries",
                 ("format=duration,size:stream=codec_name,codec_type,width,height,duration"
                  if audio_mode == "external" else "format=duration,size:stream=codec_name,width,height"),
                 "-of", "json", out_mp4], cwd=project_dir, capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=60)
            if probe.returncode != 0:
                print("✗ 成片 ffprobe 验证失败: %s" % probe.stderr[-500:], file=sys.stderr)
                return False, "ffprobe_failed"
            try:
                probe_data = json.loads(probe.stdout or "{}")
                streams = probe_data.get("streams") or []
                video_streams = [s for s in streams if int(s.get("width") or 0) > 0
                                 and int(s.get("height") or 0) > 0]
                duration = float((probe_data.get("format") or {}).get("duration") or 0)
                expected_duration = float(cutlist_data.get("total_duration") or 0)
                if (duration <= 0 or expected_duration <= 0 or not video_streams
                        or any(not str(s.get("codec_name") or "").strip() for s in video_streams)
                        or abs(duration - expected_duration) > 1.0):
                    return False, "ffprobe_invalid_output"
                if audio_mode == "external":
                    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
                    if not math.isfinite(duration) or len(audio_streams) != 1:
                        return False, "ffprobe_invalid_external_audio"
                    audio_seconds = float(audio_streams[0].get("duration") or 0)
                    # AAC/frame rounding is allowed; missing speech or a short silence bed is not.
                    if (not math.isfinite(audio_seconds) or audio_seconds + 0.025 < expected_duration
                            or any(not math.isfinite(float(s.get("duration") or 0))
                                   or abs(float(s.get("duration") or 0) - expected_duration) > 0.1
                                   for s in video_streams)):
                        return False, "ffprobe_invalid_external_timeline"
                    # Do not publish a render whose selected take changed while ffmpeg ran.
                    _prepare_external_audio(cutlist_data, project_dir, check_selection=True)
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                if audio_mode == "external" and hasattr(exc, "issues"):
                    return False, "external_audio_invalid: " + str(exc)
                return False, "ffprobe_invalid_json"
            from studio_core.validate_media import _decode_probe
            decoded, decode_error = _decode_probe(out_mp4, "video")
            if not decoded:
                return False, "render_decode_failed: " + decode_error
            report_path = os.path.join(target_media, "render_qc.json")
            report = {
                "status": "needs_review",
                "request_id": mp.new_request_id(),
                "provider": "ffmpeg",
                "created_at": datetime.datetime.now().astimezone().isoformat(),
                "parameter_snapshot": {"codec": "libx264/aac", "preset": "fast",
                                       "crf": 20, "expected_duration": expected_duration},
                "qc": {"status": "accepted", "checked_at": datetime.datetime.now().astimezone().isoformat(),
                       "decode_status": "passed", "ffprobe": probe_data},
                "artifact": {"path": os.path.relpath(out_mp4, project_dir).replace("\\", "/"),
                             "sha256": mp.sha256_file(out_mp4), "size_bytes": os.path.getsize(out_mp4)},
                "review": None,
            }
            if audio_mode == "external":
                report["parameter_snapshot"].update(
                    audio_mode="external", native_audio=False,
                    speech_timeline=[{k: s[k] for k in (
                        "shot_no", "audio_file", "audio_sha256", "audio_prompt_hash", "audio_request_id",
                        "audio_start_seconds", "audio_duration_sec", "audio_duration_source")}
                        for s in cutlist_data["shots"] if s["audio_file"]])
            with open(report_path, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(report, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            manifest_path = mp.chapter_manifest_path(project_dir, ep_num)
            with open(manifest_path, "r", encoding="utf-8") as handle:
                manifest = json.load(handle)
            manifest["render"] = report
            mp._atomic_json(manifest_path, manifest)
            print(f"✓ 第 {ep_num} 章成片已通过 ffprobe 与完整解码，待人工验收: {out_mp4}")
            return True, out_mp4
        if res.returncode == 0 and not produced:
            print(
                f"✗ FFmpeg 返回码为 0，但未产出有效成片 {out_mp4}。\n"
                f"  请检查 concat 内切片路径、各切片分辨率/编码是否一致。",
                file=sys.stderr,
            )
            return False, "no_output"
        print(f"✗ FFmpeg 渲染报错:\n{res.stderr[-500:]}", file=sys.stderr)
        return False, res.stderr
    except Exception as e:
        print(f"✗ 执行 FFmpeg 异常: {e}", file=sys.stderr)
        return False, str(e)


def cmd_selftest():
    """自动化单元自检测试"""
    sample_script = """
## 第 1 章 · 宗祠绝交

【场景】陆家宗祠 · 日 · 外

【镜 1】大全景 ｜ 缓推 ｜ 4s
【动作】祠堂门口，石阶一路铺到门前。林晚捧着婚书站在台阶下，指节泛白。

【镜 2】中景 ｜ 固定 ｜ 5s
【动作】陆时衍从台阶上走下来，脚步没停，目光越过她肩头。
陆时衍：婚书带来就好，签了它，我们两清。

【镜 3】近景 ｜ 跟移 ｜ 6s
【动作】叶飞拔剑出鞘，剑芒破空直刺陆时衍咽喉。
【章末钩子】叶飞的长剑在距陆时衍咽喉半寸处骤然停住。
"""
    episodes = es.parse(sample_script)
    assert len(episodes) == 1, "自检样本解析失败"
    ep = episodes[0]

    cutlist = build_cutlist_data(ep)
    assert cutlist["episode"] == 1, "章号错误"
    assert cutlist["total_shots"] == 3, f"总镜头数错误: {cutlist['total_shots']}"
    assert cutlist["total_duration"] == 15.0, f"总时长错误: {cutlist['total_duration']}"

    # 验证时间码计算
    assert cutlist["shots"][0]["in_time"] == "00:00.000"
    assert cutlist["shots"][0]["out_time"] == "00:04.000"
    assert cutlist["shots"][1]["in_time"] == "00:04.000"
    assert cutlist["shots"][1]["out_time"] == "00:09.000"
    assert cutlist["shots"][2]["in_time"] == "00:09.000"
    assert cutlist["shots"][2]["out_time"] == "00:15.000"

    # 验证音效匹配
    assert "拔剑出鞘" in cutlist["shots"][2]["sfx"], "未识别拔剑音效"

    # 验证转场与钩子
    assert "黑场淡出" in cutlist["shots"][2]["transition"], "章末钩子未匹配黑场淡出"

    # 验证渲染脚本生成
    import tempfile
    tmp = tempfile.mkdtemp(prefix="cutlist-test-")
    try:
        md_text = render_cutlist_md(cutlist)
        assert "| 镜号 | 入点 (In) | 出点 (Out) |" in md_text, "剪辑单 Markdown 缺少轨道表"
        assert "| 镜 3 | `00:09.000` | `00:15.000` |" in md_text, "时间线内容错误"

        c_path, b_path, s_path = generate_ffmpeg_scripts(cutlist, tmp)
        assert os.path.isfile(c_path), "concat.txt 未生成"
        assert os.path.isfile(b_path), "render.bat 未生成"
        assert os.path.isfile(s_path), "render.sh 未生成"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("✓ export_cutlist.py 自检全部通过（含轨道计算、出入点时间码、音效识别、Markdown渲染与FFmpeg脚本生成）！")
    return 0


def main():
    parser = argparse.ArgumentParser(description="短剧剪辑单与 FFmpeg 渲染成片流水线")
    parser.add_argument("script", nargs="?", help="剧本文件或目录")
    parser.add_argument("--project", help="项目根目录")
    parser.add_argument("--chapter", type=int, default=1, help="章号")
    parser.add_argument("--out", help="剪辑单输出路径 (Markdown)")
    parser.add_argument("--json", help="结构化 JSON 输出路径")
    parser.add_argument("--render", action="store_true", help="调用 ffmpeg 执行实际成片拼接")
    parser.add_argument("--audio-mode", choices=("native", "external"), default="native",
                        help="native 保留源音轨；external 校验每镜配音（需 --project，--render 时替换音轨）")
    parser.add_argument("--self-test", action="store_true", help="执行自检")
    args = parser.parse_args()

    if args.self_test:
        return cmd_selftest()
    if args.audio_mode == "external" and not args.project:
        parser.error("external audio requires --project; deferred scripts are not supported")

    script_path = args.script
    if not script_path and args.project:
        script_dir = os.path.join(args.project, "scripts")
        if os.path.isdir(script_dir):
            for fn in sorted(os.listdir(script_dir)):
                if fn.endswith(".md"):
                    p = os.path.join(script_dir, fn)
                    try:
                        with open(p, "r", encoding="utf-8", errors="replace") as f:
                            c = f.read()
                        # 标题「集/章」字双兼容：存量稿写「第 N 集」、新章口径稿写「第 N 章」
                        if (f"第 {args.chapter} 集" in c or f"第{args.chapter}集" in c
                                or f"第 {args.chapter} 章" in c or f"第{args.chapter}章" in c):
                            script_path = p
                            break
                    except Exception:
                        pass

    if not script_path or not os.path.isfile(script_path):
        print("✗ 找不到指定剧本文件", file=sys.stderr)
        return 2

    with open(script_path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    episodes = es.parse(content)
    target_ep = None
    for ep in episodes:
        if ep["num"] == args.chapter:
            target_ep = ep
            break
    if not target_ep:
        # 如果文件中没有对应章号，但只有一个章，则默认为第一章
        if len(episodes) == 1:
            target_ep = episodes[0]
            target_ep["num"] = args.chapter
        else:
            print(f"✗ 剧本 {script_path} 中未解析出第 {args.chapter} 章", file=sys.stderr)
            return 2

    try:
        cutlist = build_cutlist_data(target_ep, args.project, audio_mode=args.audio_mode)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    # 确定输出路径
    project_dir = args.project or os.path.dirname(os.path.abspath(script_path))
    deliver_dir = os.path.join(project_dir, "deliver")
    os.makedirs(deliver_dir, exist_ok=True)

    out_md = args.out or os.path.join(deliver_dir, f"ch-{args.chapter:03d}_cutlist.md")
    md_content = render_cutlist_md(cutlist)
    with open(out_md, "w", encoding="utf-8", newline="\n") as f:
        f.write(md_content)
    print(f"✓ 剪辑单已生成 -> {out_md}")

    # 同时导出配套 SRT 字幕
    srt_content = es.render_srt(target_ep)
    srt_path = os.path.join(deliver_dir, f"ch-{args.chapter:03d}.srt")
    with open(srt_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(srt_content)
    print(f"✓ 对轨字幕已生成 -> {srt_path}")

    # 导出配套 JSON
    out_json = args.json or os.path.join(deliver_dir, f"ch-{args.chapter:03d}_cutlist.json")
    with open(out_json, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cutlist, f, ensure_ascii=False, indent=2)
    print(f"✓ 剪辑结构化 JSON 已生成 -> {out_json}")

    # External mode is direct-only: never label native scripts as external.
    if args.audio_mode == "native":
        concat_p, bat_p, sh_p = generate_ffmpeg_scripts(cutlist, project_dir)
        print(f"✓ FFmpeg 渲染脚本已就绪: {bat_p} / {sh_p}")

    if args.render:
        ok, result = execute_render_job(cutlist, project_dir)
        if not ok:
            print(result, file=sys.stderr)
            return 1

    return 0
