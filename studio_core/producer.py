#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""producer.py — 影视级 AIGC 资产生产调度器与安全预览门禁 (Preview-Gate Engine)

吸收 zenstory-ai/drama-skills 核心设计哲学：
1. 【先预览、后生产】：绝不盲目调用外部 API 消耗额度，先统计并打印完整的生产预算与工单；
2. 【全要素清单化】：将单章拆解为【首帧生图】、【图生视频 (I2V)】、【TTS 角色配音】与【音效配乐】四张精准工单；
3. 【连续性锁与参数绑定】：每条生产任务严格挂载角色锁短语、画风约束与时长参数；
4. 【工单标准化导出】：生成标准 `media/ch-NNN/production_manifest.json`，可直接喂给 ComfyUI / API 调度器 / 批量下载器。

用法（内部模块：由 Web 出片/媒体溯源调用，不再提供模块级 CLI）：
    (内部) producer.process_production(project_dir, chapter_num, dry_run=True)
    (内部) producer.process_production(project_dir, chapter_num, confirm=True)
    (内部) producer --self-test
"""

import argparse
import glob
import json
import os
import re
import sys
import datetime


from studio_core import export_cutlist as ec
from studio_core import export_shotlist as es
from studio_core import export_production as ep_parser
from studio_core import hashutil
from studio_core import media_provenance as mp

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# 行业参考单价（单位：元 RMB / 次或千字）
PRICE_IMAGE = 0.15     # Midjourney / Flux / SDXL 商业生图单价
PRICE_VIDEO_PER_SEC = 0.25 # MiniMax H3 / Kling / Runway 图生视频每秒单价
PRICE_TTS_PER_KCHAR = 0.05 # CosyVoice / 阿里 / ElevenLabs 角色音色单价


def format_timecode(start_timecode, duration):
    """将 ``MM:SS.mmm`` 起点加秒数，供段级媒体映射使用。"""
    m = re.match(r"^(\d+):(\d{2})\.(\d{3})$", str(start_timecode or ""))
    if not m:
        return start_timecode
    total = int(m.group(1)) * 60 + int(m.group(2)) + int(m.group(3)) / 1000.0
    total += float(duration or 0)
    mm = int(total // 60)
    ss = int(total % 60)
    ms = int(round((total - int(total)) * 1000))
    if ms >= 1000:
        ss += 1
        ms = 0
    if ss >= 60:
        mm += 1
        ss = 0
    return f"{mm:02d}:{ss:02d}.{ms:03d}"


def _sha256_text(value):
    """文本摘要（带清单前缀）：实现在 `hashutil.sha256_text`。"""
    return hashutil.label(hashutil.sha256_text(value))


def parse_prompt_file(prompt_path):
    """解析当前 H3 编译产物。

    生产真源是 ``## 段 N`` / ``[Shot N]``，而不是旧版的「首帧/运镜」标题。
    返回段级任务，保留每镜的时间码和正文，供工单和剪辑 manifest 复用。
    """
    if not os.path.isfile(prompt_path):
        return []
    segments = ep_parser.parse_prompt_file(prompt_path)
    if not segments:
        return []
    for seg in segments:
        # Keep the complete compiled H3 segment as the motion prompt source.
        # The parser also provides an independent keyframe_prompt for the static
        # opening frame; never collapse the segment into shot descriptions here.
        seg["prompt_path"] = os.path.relpath(prompt_path).replace("\\", "/")
    return segments


def build_production_manifest(target_chapter, project_dir=".", prompts_map=None):
    """构建单章的四维全量生产工单"""
    if prompts_map is None:
        prompt_file = os.path.join(project_dir, "prompts", "ch-%03d.md" % (
            target_chapter if isinstance(target_chapter, int) else int((target_chapter or {}).get("num", 1))))
        prompts_map = parse_prompt_file(prompt_file) if os.path.isfile(prompt_file) else []

    if isinstance(target_chapter, int):
        target_chapter = {"num": target_chapter, "title": f"第{target_chapter}章"}
    elif not isinstance(target_chapter, dict):
        target_chapter = {"num": 1, "title": "第1章"}

    chapter_num = target_chapter.get("num", 1)
    chapter_title = target_chapter.get("title", "")
    cutlist_data = ec.build_cutlist_data(target_chapter, project_dir)

    image_tasks = []
    video_tasks = []
    voice_tasks = []
    sfx_tasks = []

    total_chars = 0
    total_video_dur = 0.0

    # 当前生产路径以 H3 段为单位。镜头时间线仍从剧本生成，用于记录段内映射。
    prompt_segments = prompts_map if isinstance(prompts_map, list) else []
    if prompt_segments:
        segment_tasks = []
        cursor = 0
        all_cutlist_shots = cutlist_data.get("shots", [])
        expected_shots = sum(len(seg.get("shots") or []) for seg in prompt_segments)
        if expected_shots != len(all_cutlist_shots):
            raise ValueError(
                "H3 段镜头数与剪辑单不一致：提示词 %s 镜，剪辑单 %s 镜；拒绝错位生产"
                % (expected_shots, len(all_cutlist_shots))
            )
        for seg in prompt_segments:
            seg_no = int(seg.get("segment_index") or len(segment_tasks) + 1)
            segment_shots = seg.get("shots") or []
            linked = all_cutlist_shots[cursor:cursor + len(segment_shots)]
            cursor += len(segment_shots)
            if not linked:
                continue
            linked_duration = round(sum(float(s["duration"]) for s in linked), 3)
            declared_duration = seg.get("duration")
            if declared_duration is not None and abs(float(declared_duration) - linked_duration) > 0.75:
                raise ValueError(
                    "H3 段 %s 标注 %.3fs，但对应剧本镜头合计 %.3fs；请先重编译或修正段边界"
                    % (seg_no, float(declared_duration), linked_duration)
                )
            seg_duration = float(declared_duration) if declared_duration is not None else linked_duration
            # source_in/source_out are relative to the segment media URI. The
            # cutlist keeps the same convention for every segment-level source.
            segment_tasks.append((seg_no, seg, linked, "00:00.000", seg_duration))
    else:
        segment_tasks = []

    iterable = segment_tasks or [(None, None, [shot], shot["in_time"], shot["duration"])
                                 for shot in cutlist_data.get("shots", [])]
    for seg_no, seg, linked_shots, seg_start, seg_duration in iterable:
        shot = linked_shots[0]
        s_no = shot["shot_no"]
        s_id = shot["shot_id"]
        dur = seg_duration
        total_video_dur += dur

        if seg is not None:
            motion_prompt = str(seg.get("source_prompt") or "").strip()
            if not motion_prompt:
                raise ValueError("H3 段 %s 没有可交付提示词，拒绝生成泛化替代词" % seg_no)
            keyframe_prompt = str(seg.get("keyframe_prompt") or "").strip()
            image_status = "planned" if keyframe_prompt else "needs_input"
        else:
            # 仅供离线自测的结构化 mock 输入；真实 process_production 不允许走这里。
            keyframe_prompt = str(shot.get("action") or "").strip()
            motion_prompt = keyframe_prompt
            if not keyframe_prompt:
                raise ValueError("镜头 %s 缺少结构化提示词" % s_no)
            image_status = "planned"

        shot_refs = [s["shot_no"] for s in linked_shots]
        source_uri = (f"deliver/videos/seg_{int(target_chapter.get('num', 1)):03d}_{int(seg_no):02d}.mp4"
                      if seg_no is not None else f"media/ch-{int(target_chapter.get('num', 1)):03d}/shot_{s_no:02d}.mp4")

        # 1. 首帧图任务
        image_tasks.append({
            "task_id": f"IMG_{s_id}",
            "shot_no": s_no,
            "shot_id": s_id,
            "segment": seg_no,
            "source_shots": shot_refs,
            "prompt": keyframe_prompt,
            "prompt_hash": _sha256_text(keyframe_prompt) if keyframe_prompt else None,
            "aspect_ratio": "16:9",
            "resolution": "1920x1080",
            "engine": "Flux.1 / Midjourney v6 / SDXL",
            "target_file": (f"media/ch-{chapter_num:03d}/keyframe_seg_{int(seg_no):02d}.png"
                            if seg_no is not None else f"media/ch-{chapter_num:03d}/keyframe_{s_no:02d}.png"),
            "status": image_status,
        })

        # 2. 视频生成任务
        video_tasks.append({
            "task_id": f"VID_{s_id}",
            "shot_no": s_no,
            "shot_id": s_id,
            "segment": seg_no,
            "source_shots": shot_refs,
            "ref_image": (f"media/ch-{chapter_num:03d}/keyframe_seg_{int(seg_no):02d}.png"
                          if seg_no is not None else f"media/ch-{chapter_num:03d}/keyframe_{s_no:02d}.png"),
            "prompt": motion_prompt,
            "prompt_hash": _sha256_text(motion_prompt),
            "duration": dur,
            "aspect_ratio": cutlist_data.get("aspect_ratio", "16:9"),
            "source_media_uri": source_uri,
            "source_in": "00:00.000" if seg_no is not None else seg_start,
            "source_out": format_timecode("00:00.000", dur) if seg_no is not None else format_timecode(seg_start, dur),
            "camera_move": shot["camera_move"],
            "engine": "MiniMax Hailuo H3 / Kling 1.5 / Runway Gen-3",
            "target_file": source_uri,
            "status": "planned" if keyframe_prompt else "needs_input",
        })

        # 3. TTS 语音任务
        raw_lines = []
        for linked_shot in linked_shots:
            raw_lines.extend(linked_shot.get("dialogue_raw", []))
        dialogue = " / ".join(
            str(s.get("dialogue") or "").strip() for s in linked_shots
            if str(s.get("dialogue") or "").strip()
        )

        if raw_lines:
            for l in raw_lines:
                l_str = l.strip()
                if not l_str:
                    continue
                speaker = "旁白"
                text_body = l_str
                for sep in ("：", ":"):
                    if sep in l_str:
                        spk, body = l_str.split(sep, 1)
                        speaker = spk.strip()
                        text_body = body.strip()
                        break

                char_count = len(text_body)
                total_chars += char_count
                voice_tasks.append({
                    "task_id": f"TTS_{s_id}_{len(voice_tasks)+1}",
                    "shot_no": s_no,
                    "shot_id": s_id,
                    "speaker": speaker,
                    "text": text_body,
                    "char_count": char_count,
                    "status": "planned",
                    "emotion": "严肃沉稳" if any(k in text_body for k in ["了断", "死", "绝不", "恨"]) else "常规语气",
                    "engine": "CosyVoice / 剪映TTS / ElevenLabs",
                    "target_file": f"media/ch-{chapter_num:03d}/voice_{s_no:02d}.mp3"
                })
        elif dialogue:
            speaker = "旁白"
            text_body = dialogue
            char_count = len(text_body)
            total_chars += char_count
            voice_tasks.append({
                "task_id": f"TTS_{s_id}_1",
                "shot_no": s_no,
                "shot_id": s_id,
                "speaker": speaker,
                "text": text_body,
                "char_count": char_count,
                "status": "planned",
                "emotion": "常规语气",
                "engine": "CosyVoice / 剪映TTS / ElevenLabs",
                "target_file": f"media/ch-{chapter_num:03d}/voice_{s_no:02d}.mp3"
            })

        # 4. 音效与配乐任务
        sfx_tasks.append({
            "shot_no": s_no,
            "sfx_desc": shot.get("sfx", "空间底噪"),
            "bgm_note": shot.get("bgm_note", ""),
            "ducking": shot.get("ducking", "")
        })

    # 预算预估
    billable_image_tasks = sum(1 for task in image_tasks if task["status"] == "planned")
    est_img_cost = round(billable_image_tasks * PRICE_IMAGE, 2)
    est_vid_cost = round(total_video_dur * PRICE_VIDEO_PER_SEC, 2)
    est_tts_cost = round((total_chars / 1000.0) * PRICE_TTS_PER_KCHAR, 3)
    est_total_cost = round(est_img_cost + est_vid_cost + est_tts_cost, 2)

    prompt_path = os.path.join(project_dir, "prompts", "ch-%03d.md" % chapter_num)
    storyboard_path = os.path.join(project_dir, "storyboard", "ch-%03d.json" % chapter_num)
    script_candidates = sorted(glob.glob(os.path.join(project_dir, "scripts", "ch-*.md")))
    script_path = next((p for p in script_candidates
                       if ("第 %d 章" % chapter_num) in open(p, encoding="utf-8", errors="ignore").read()
                       or ("第%d章" % chapter_num) in open(p, encoding="utf-8", errors="ignore").read()), "")
    source_hashes = {
        "script": mp.sha256_file(script_path) if script_path else None,
        "h3_prompt": mp.sha256_file(prompt_path),
        "storyboard": mp.sha256_file(storyboard_path),
    }
    source_paths = {
        "script": os.path.relpath(script_path, project_dir).replace("\\", "/") if script_path else None,
        "h3_prompt": os.path.relpath(prompt_path, project_dir).replace("\\", "/"),
        "storyboard": os.path.relpath(storyboard_path, project_dir).replace("\\", "/"),
    }
    for task in image_tasks:
        task["provenance"] = {
            "provider": None, "provider_request_id": None,
            "request_id": None, "request_fingerprint": None,
            "parameter_snapshot": {"aspect_ratio": task.get("aspect_ratio"),
                                   "resolution": task.get("resolution")},
            "attempts": [],
        }
    for task in video_tasks:
        task["provenance"] = {
            "provider": None, "provider_request_id": None,
            "request_id": None, "request_fingerprint": None,
            "parameter_snapshot": {"duration": task.get("duration"),
                                   "aspect_ratio": task.get("aspect_ratio"),
                                   "source_in": task.get("source_in"),
                                   "source_out": task.get("source_out")},
            "references": [], "attempts": [],
        }
    for task in voice_tasks:
        task["provenance"] = {
            "provider": None, "provider_request_id": None,
            "request_id": None, "request_fingerprint": None,
            "parameter_snapshot": {"speaker": task.get("speaker"),
                                   "emotion": task.get("emotion")},
            "attempts": [],
        }

    return {
        "schema_version": "2.0",
        "media_granularity": "segment" if prompt_segments else "shot",
        "source_prompt_file": ("prompts/ch-%03d.md" % chapter_num) if prompt_segments else "",
        "provenance": {
            "schema_version": "1.0",
            "created_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "source_hashes": source_hashes,
            "source_paths": source_paths,
            "stale": False,
        },
        # Freeze the exact shot-to-segment mapping so delivery can be rebuilt
        # without reparsing a later-edited script or prompt file.
        "edit_manifest": cutlist_data,
        "chapter": chapter_num,
        "title": chapter_title,
        "summary": {
            "total_shots": len(cutlist_data.get("shots", [])),
            "total_segments": len(prompt_segments) if prompt_segments else len(video_tasks),
            "total_image_tasks": len(image_tasks),
            "total_video_tasks": len(video_tasks),
            "total_video_duration": round(total_video_dur, 1),
            "total_dialogue_chars": total_chars,
            "total_voice_lines": len(voice_tasks),
            "cost_estimation": {
                "image_cost_rmb": est_img_cost,
                "video_cost_rmb": est_vid_cost,
                "tts_cost_rmb": est_tts_cost,
                "total_estimated_rmb": est_total_cost
            }
        },
        "tasks": {
            "images": image_tasks,
            "videos": video_tasks,
            "voices": voice_tasks,
            "audio_cues": sfx_tasks
        }
    }


def render_preview_markdown(manifest):
    """渲染供创作者确认的安全预览工单"""
    summ = manifest["summary"]
    cost = summ["cost_estimation"]
    lines = []
    lines.append(f"# 🎬 第 {manifest['chapter']} 章 工业级 AIGC 生产工单 (Production Manifest)")
    lines.append("")
    lines.append("> 🛡️ **安全预览门禁 (Preview-Gate)**：以下是即将调用的外部生成任务总览，已为您完成参数锁定与费用核算。")
    lines.append("")
    lines.append("### 📊 生产任务与预算核算")
    if manifest.get("media_granularity") == "segment":
        lines.append(
            f"- **生成单元**：`{summ['total_segments']} 段 / {summ['total_shots']} 镜`"
            f"（首帧图 {summ['total_image_tasks']} 张 + 段视频 {summ['total_video_tasks']} 条）"
        )
    else:
        lines.append(
            f"- **总镜头数**：`{summ['total_shots']} 镜`"
            f"（首帧生图 {summ['total_image_tasks']} 张 + 图生视频 {summ['total_video_tasks']} 条）"
        )
    lines.append(f"- **视频总时长**：`{summ['total_video_duration']} 秒`")
    lines.append(f"- **对白字数**：`{summ['total_dialogue_chars']} 字`（共 {summ['total_voice_lines']} 句）")
    lines.append(f"- **预估总算力费用**：**¥{cost['total_estimated_rmb']} 元**（生图 ¥{cost['image_cost_rmb']} + 视频 ¥{cost['video_cost_rmb']} + 配音 ¥{cost['tts_cost_rmb']}）")
    lines.append("")
    lines.append("### 📋 任务采样（前 3 镜）")
    lines.append("| 镜号 | 视觉 Prompt (首帧) | 运镜与动作流 (I2V) | 对白台词与角色 |")
    lines.append("|---|---|---|---|")

    for i in range(min(3, len(manifest["tasks"]["images"]))):
        img_t = manifest["tasks"]["images"][i]
        vid_t = manifest["tasks"]["videos"][i]
        voice_t = next((v for v in manifest["tasks"]["voices"] if v["shot_no"] == img_t["shot_no"]), None)
        voice_str = f"【{voice_t['speaker']}】{voice_t['text']}" if voice_t else "（无对白）"

        p_short = img_t['prompt'][:35] + ("..." if len(img_t['prompt']) > 35 else "")
        m_short = vid_t['prompt'][:35] + ("..." if len(vid_t['prompt']) > 35 else "")

        unit = f"第 {img_t['segment']} 段" if img_t.get("segment") is not None else f"第 {img_t['shot_no']} 镜"
        lines.append(f"| {unit} | {p_short} | {m_short} | {voice_str} |")

    lines.append("")
    lines.append("> 💡 若需执行正式调度，请附带 `--confirm` 参数落盘任务清单。")
    return "\n".join(lines)


def process_production(project_dir, chapter_num, dry_run=True, confirm=False):
    """主调度函数"""
    # 查找剧本与 prompts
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

    prompt_file = os.path.join(project_dir, "prompts", f"ch-{chapter_num:03d}.md")
    prompts_map = parse_prompt_file(prompt_file)
    if not prompts_map:
        return False, ("当前 H3 编译产物不存在或无法解析: %s；"
                       "请先完成 scaffold/apply，禁止用泛化提示词继续生产" % prompt_file)

    manifest = build_production_manifest(target_chapter, project_dir, prompts_map)
    manifest_path = os.path.join(project_dir, "media", f"ch-{chapter_num:03d}", "production_manifest.json")
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as old_file:
                old_manifest = json.load(old_file)
            old_tasks = old_manifest.get("tasks", {})
            for group in ("images", "videos", "voices"):
                previous = {str(t.get("task_id")): t for t in old_tasks.get(group, [])}
                for task in manifest.get("tasks", {}).get(group, []):
                    old = previous.get(str(task.get("task_id")))
                    if not old:
                        continue
                    if old.get("prompt_hash") == task.get("prompt_hash"):
                        for key in ("status", "review", "qc", "provenance"):
                            if key in old:
                                task[key] = old[key]
                        artifact = (task.get("provenance") or {}).get("artifact") or {}
                        current_hash = mp.sha256_file(os.path.join(project_dir, task.get("target_file", "")))
                        if artifact.get("sha256") and current_hash != artifact.get("sha256"):
                            task["status"] = "needs_review"
                            task.setdefault("provenance", {})["stale_reason"] = "artifact_hash_changed"
                    else:
                        attempts = (old.get("provenance") or {}).get("attempts") or []
                        if old.get("provenance"):
                            attempts = attempts + [{"stale": True,
                                                   "prompt_hash": old.get("prompt_hash"),
                                                   "status": old.get("status"),
                                                   "provenance": old.get("provenance")}]
                        task["provenance"]["attempts"] = attempts
                        task["status"] = "planned" if task.get("prompt") else "needs_input"
        except (OSError, ValueError, TypeError):
            pass
    preview_md = render_preview_markdown(manifest)

    # 安全门禁判定
    if dry_run and not confirm:
        return True, {
            "mode": "preview",
            "preview": preview_md,
            "manifest": manifest
        }

    # 正式确认落盘
    media_dir = os.path.join(project_dir, "media", f"ch-{chapter_num:03d}")
    os.makedirs(media_dir, exist_ok=True)

    with open(manifest_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    order_md_path = os.path.join(media_dir, "生产工单.md")
    with open(order_md_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(preview_md)

    return True, {
        "mode": "confirmed",
        "manifest_path": manifest_path,
        "order_md_path": order_md_path,
        "summary": manifest["summary"]
    }


def self_test():
    """离线零模型快速自测"""
    mock_chapter = {
        "num": 1,
        "title": "生产自测",
        "hook": "无",
        "scenes": [
            {
                "head": "日 外 练武场",
                "shots": [
                    {
                        "no": 1,
                        "segs": ["特写", "固定", "3s"],
                        "actions": ["林青儿回眸一笑"],
                        "lines": ["林青儿: 此去经年，莫要相忘。"]
                    }
                ]
            }
        ]
    }
    manifest = build_production_manifest(mock_chapter)
    assert len(manifest["tasks"]["images"]) == 1, "应有 1 个生图任务"
    assert len(manifest["tasks"]["videos"]) == 1, "应有 1 个视频任务"
    assert len(manifest["tasks"]["voices"]) == 1, "应有 1 个 TTS 任务"
    assert manifest["tasks"]["voices"][0]["speaker"] == "林青儿", "说话人识别错误"
    assert manifest["summary"]["cost_estimation"]["total_estimated_rmb"] > 0, "预估费用应大于0"

    preview = render_preview_markdown(manifest)
    assert "安全预览门禁" in preview, "预览工单缺失门禁声明"

    print("✓ producer.py self-test passed!")
    print(f"  - 校验工单: {manifest['summary']['total_shots']} 镜")
    print(f"  - 校验预算: ¥{manifest['summary']['cost_estimation']['total_estimated_rmb']} 元")
    return 0


def main():
    parser = argparse.ArgumentParser(description="影视级 AIGC 资产生产调度器与安全预览门禁")
    parser.add_argument("--project", default=".", help="短剧项目根目录")
    parser.add_argument("--chapter", type=int, default=1, help="章号")
    parser.add_argument("--dry-run", action="store_true", default=True, help="安全预览模式（默认）")
    parser.add_argument("--confirm", action="store_true", help="确认生成并落盘工单")
    parser.add_argument("--self-test", action="store_true", help="运行离线自测")
    args = parser.parse_args()

    if args.self_test:
        sys.exit(self_test())

    ok, result = process_production(args.project, args.chapter, args.dry_run, args.confirm)
    if not ok:
        print(f"✗ 生产调度失败: {result}", file=sys.stderr)
        sys.exit(1)

    if result["mode"] == "preview":
        print(result["preview"])
    else:
        summ = result["summary"]
        print("✓ 生产工单已正式落盘锁定！")
        print(f"  - 工单文件：{result['manifest_path']}")
        print(f"  - 可视工单：{result['order_md_path']}")
        print(f"  - 总镜头数：{summ['total_shots']} 镜 | 预估算力：¥{summ['cost_estimation']['total_estimated_rmb']} 元")
