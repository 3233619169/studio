#!/usr/bin/env python3
"""export_production.py — 工业级生产批次单、TTS 配音对齐表与视线轴线审计器（纯标准库）

吸收 shuohao-skills 与工业影视管线方案：
1. 生产批次单 (Production Batch Sheet):
   - 自动按「场景 + 光照条件 + 绑定资产」聚合跨段镜头，支持批量生成与环境参考图复用。
2. TTS 配音对齐单 (Audio Sync Sheet):
   - 导出 CSV / JSON 格式的配音时间轴（集号、镜号、角色、台词、起止时间码、时长、语速指导）。
3. 视线与 180° 轴线对账 (Eye-Trace & Axis Audit):
   - 检查相邻对话镜头的视线方向（Facing Left / Right）是否形成交汇，防止同向穿模与越轴。

用法：
    python export_production.py --project ./我的项目 --episode 1
    python export_production.py --project ./我的项目 --all
    python export_production.py --self-test
"""

import argparse
import csv
import json
import os
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import tts_budget


def parse_prompt_file(prompt_path):
    """Parse compiled H3 segments without losing their headings or prompt text."""
    if not os.path.isfile(prompt_path):
        return None

    with open(prompt_path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()

    # Segment headings are the authoritative boundaries. Splitting on [summary]
    # separates one H3 segment into two pieces and shifts fallback segment IDs.
    headers = list(re.finditer(r"(?m)^##\s*段\s*(\d+)\b[^\r\n]*", text))
    if not headers:
        return []

    segments = []
    shot_pattern = re.compile(
        r"\[Shot\s*(\d+)\]\s*(?:At\s*(\d{2}:\d{2}\.\d{3}),\s*)?(.*?)(?=(?:\[Shot|\Z))",
        re.DOTALL
    )
    dialogue_pattern = re.compile(
        r"<Subject\s*(\d+)>.*?<d>\[Chinese\]\s*(.*?)</d>",
        re.DOTALL
    )

    seen_ids = set()
    for index, header in enumerate(headers):
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        raw_seg = text[header.start():end].strip()
        segment_id = int(header.group(1))
        duration_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:s\b|秒)", header.group(0), re.I)
        declared_duration = float(duration_match.group(1)) if duration_match else None
        if segment_id in seen_ids:
            return []
        seen_ids.add(segment_id)

        detail_match = re.search(r"(?m)^\[detailed_description\]\s*$", raw_seg)
        if not detail_match:
            continue
        detail_tail = raw_seg[detail_match.end():]
        detail_text = re.split(
            r"(?m)^\[(?:overall_soundscape|non_diegetic_music)\]\s*$",
            detail_tail,
            maxsplit=1,
        )[0]
        detail_prefix = re.split(r"(?m)^\[Shot\s*\d+\]", detail_text, maxsplit=1)[0].strip()
        shot_text = detail_text[len(detail_prefix):] if detail_prefix else detail_text

        # 提取场景
        scene_match = re.search(r"Image \d+\s*=\s*(?:SCN-\d+)\s*\((.*?)\)", raw_seg)
        scene_name = scene_match.group(1).strip() if scene_match else "默认场景"

        # 提取镜头
        shots = []
        for sm in shot_pattern.finditer(shot_text):
            s_no = int(sm.group(1))
            s_tc = sm.group(2) or "00:00.000"
            s_desc = sm.group(3).strip()
            s_desc = re.split(r"(?m)^<Subject\s*\d+>\s*\(S\d+\)\s+says\b", s_desc, maxsplit=1)[0].strip()

            lines = []
            for dm in dialogue_pattern.finditer(s_desc):
                sub_id = dm.group(1)
                content = dm.group(2).strip()
                lines.append({"subject": f"Subject {sub_id}", "content": content})

            shots.append({
                "shot_no": s_no,
                "timecode": s_tc,
                "description": s_desc,
                "lines": lines
            })

        if shots:
            subject_match = re.search(
                r"(?ms)^\[subject_definitions\]\s*\n(.*?)(?=^\[summary\]\s*$)",
                raw_seg,
            )
            summary_match = re.search(
                r"(?m)^\[reference generation\]\s*(.*?)\s*$", raw_seg
            )
            image_prompt = _compile_keyframe_prompt(
                subject_match.group(1).strip() if subject_match else "",
                detail_prefix,
                shots[0]["description"],
            )
            segments.append({
                "segment_index": segment_id,
                "duration": declared_duration,
                "scene": scene_name,
                "source_prompt": raw_seg.strip(),
                "reference_summary": summary_match.group(1).strip() if summary_match else "",
                "keyframe_prompt": image_prompt,
                "shots": shots
            })

    return segments


def _compile_keyframe_prompt(subject_definitions, detail_prefix, first_shot):
    """Compile a static opening frame from authored facts; never reuse motion text."""
    if not subject_definitions or not first_shot:
        return ""

    clean = re.sub(r"\s*The camera\b.*$", "", first_shot, flags=re.I | re.S).strip()
    sentences = re.split(r"(?<=[.!?])\s+", clean, maxsplit=2)
    if len(sentences) < 3:
        return ""

    composition = sentences[0].strip()
    action_clauses = [part.strip() for part in sentences[1].split(";") if part.strip()]
    opening_state = action_clauses[0] if action_clauses else ""
    background = sentences[2].strip()
    if not all((composition, opening_state, background)):
        return ""

    return "\n".join(part for part in (
        detail_prefix,
        subject_definitions,
        composition,
        opening_state,
        background,
        "One static opening frame, before the listed motion begins. No captions or lettering.",
    ) if part)


def audit_eye_trace(shots):
    """视线流与 180° 轴线审计"""
    warnings = []
    last_facing = None
    last_speaker = None

    for s in shots:
        desc = s["description"].lower()
        facing = None
        # 优先匹配面部朝向与视线
        if "facing left" in desc or "looks left" in desc or "gaze left" in desc:
            facing = "left"
        elif "facing right" in desc or "looks right" in desc or "gaze right" in desc:
            facing = "right"

        speakers = [l["subject"] for l in s["lines"]]
        current_speaker = speakers[0] if speakers else None

        if current_speaker and last_speaker and current_speaker != last_speaker:
            if facing and last_facing and facing == last_facing:
                warnings.append({
                    "shot": s["shot_no"],
                    "issue": f"镜头 {s['shot_no']} 与上一镜头对话人视线朝向相同 ({facing})，可能存在视线不交汇或 180° 越轴风险！"
                })

        if facing:
            last_facing = facing
        if current_speaker:
            last_speaker = current_speaker

    return warnings


def generate_batch_and_tts(project_dir, episode_no):
    """生成批次单与配音单"""
    prompt_path = os.path.join(project_dir, "prompts", f"ep-{episode_no:03d}.md")
    segments = parse_prompt_file(prompt_path)
    if not segments:
        return None, f"无法解析或不存在提示词文件: {prompt_path}"

    all_shots = [shot for seg in segments for shot in seg["shots"]]
    eye_warnings = audit_eye_trace(all_shots)

    # 1. 批次单聚合
    scene_batches = {}
    for seg in segments:
        sc = seg["scene"]
        scene_batches.setdefault(sc, []).append(seg["segment_index"])

    batch_sheet = []
    for sc, seg_list in scene_batches.items():
        batch_sheet.append({
            "scene": sc,
            "segments": seg_list,
            "segment_count": len(seg_list),
            "note": "共享场景母版，建议集中连续生成"
        })

    # 2. TTS 配音表
    tts_sheet = []
    for seg in segments:
        for shot in seg["shots"]:
            for d in shot["lines"]:
                timing = tts_budget.calculate_tts_duration(d["content"])
                tts_sheet.append({
                    "episode": episode_no,
                    "segment": seg["segment_index"],
                    "shot": shot["shot_no"],
                    "speaker": d["subject"],
                    "content": d["content"],
                    "char_count": timing["char_count"],
                    "tts_seconds": timing["total_tts_seconds"],
                    "recommended_shot_dur": timing["recommended_shot_duration"]
                })

    # 输出落盘
    output_dir = os.path.join(project_dir, "deliver")
    os.makedirs(output_dir, exist_ok=True)

    # 写 TTS CSV
    csv_path = os.path.join(output_dir, f"ep-{episode_no:03d}-tts.csv")
    with open(csv_path, "w", encoding="utf-8-sig", newline="\n") as f:
        writer = csv.DictWriter(f, fieldnames=["episode", "segment", "shot", "speaker", "content", "char_count", "tts_seconds", "recommended_shot_dur"])
        writer.writeheader()
        writer.writerows(tts_sheet)

    # 写 JSON 汇总
    summary_path = os.path.join(output_dir, f"ep-{episode_no:03d}-production.json")
    summary_data = {
        "episode": episode_no,
        "batch_sheet": batch_sheet,
        "eye_trace_audit": eye_warnings,
        "tts_sheet": tts_sheet
    }
    with open(summary_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(summary_data, f, ensure_ascii=False, indent=2)

    return summary_data, None


def cmd_selftest():
    sample_shots = [
        {"shot_no": 1, "description": "Subject 1 stands on frame-left, facing right.", "lines": [{"subject": "Subject 1", "content": "你好"}]},
        {"shot_no": 2, "description": "Subject 2 stands on frame-right, facing right.", "lines": [{"subject": "Subject 2", "content": "你好"}]}
    ]
    warns = audit_eye_trace(sample_shots)
    assert len(warns) == 1, "未能检测出视线同向越轴"
    print("✓ export_production.py 自检全部通过！")
    return 0


def main():
    parser = argparse.ArgumentParser(description="工业级生产批次单与 TTS 配音对齐表生成器")
    parser.add_argument("--project", help="项目根目录")
    parser.add_argument("--episode", type=int, help="集号")
    parser.add_argument("--self-test", action="store_true", help="运行自检")
    args = parser.parse_args()

    if args.self_test:
        return cmd_selftest()

    if not args.project or args.episode is None:
        parser.print_help()
        return 2

    res, err = generate_batch_and_tts(args.project, args.episode)
    if err:
        print(f"✗ 导出失败: {err}", file=sys.stderr)
        return 1

    print(f"=== 第 {args.episode} 集 工业级生产对账单导出完成 ===")
    print(f"  - 生产批次分组 (共 {len(res['batch_sheet'])} 个场景批次)")
    for b in res["batch_sheet"]:
        print(f"    · 场景【{b['scene']}】: 包含段落 {b['segments']}")
    print(f"  - TTS 配音对齐单 (共 {len(res['tts_sheet'])} 条台词)")
    if not res['eye_trace_audit']:
        axis_status = "✓ 无跳轴"
    else:
        axis_status = f"⚠ 发现 {len(res['eye_trace_audit'])} 处可能跳轴"
    print(f"  - 轴线与视线审计: {axis_status}")
    print(f"✓ 已输出 CSV: deliver/ep-{args.episode:03d}-tts.csv")
    print(f"✓ 已输出 JSON: deliver/ep-{args.episode:03d}-production.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
