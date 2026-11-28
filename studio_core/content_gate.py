#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""内容门：只读 storyboard IR 与提示词产物，判「这一镜能不能拍」。

不读旧 `model/`，也不再依赖旧镜头契约。保留原内容门的核心判据：
  C1  镜头动作为空
  C7  台词语速超出容差
  C8  连续同景别（视觉节奏停滞）
  C9  相邻镜头动作重复
  C11 提示词产物缺失 / 台词段丢失
  C12 分镜段时长异常
"""
import os
from typing import Any, Dict, List, Optional

from studio_core import check_h3
from studio_core import check_script
from studio_core import dedup_shots
from studio_core.drama_format import prompt_path, read
from studio_core import storyboard_compiler

GATE_TITLE = "内容门 · 分镜可拍性"
CODES = {
    "C1": "镜头动作为空",
    "C7": "台词语速",
    "C8": "景别节奏",
    "C9": "动作重复",
    "C11": "提示词产物",
    "C12": "段时长",
}


def _issue(code, level, message, fix, shot=None, segment=None):
    return {"code": code, "level": level, "message": message, "fix": fix,
            "shot": shot, "segment": segment}


def _load(project, chapter):
    data = storyboard_compiler.load_storyboard(project, chapter)
    if not data:
        return None, "没有 storyboard/ch-%03d.json" % int(chapter)
    segs = data.get("segments")
    if not isinstance(segs, list) or not segs:
        return None, "storyboard 没有 segments"
    return data, ""


def _shots(data):
    out = []
    for seg in data.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        seg_id = seg.get("segment_id")
        for sh in seg.get("shots") or []:
            if isinstance(sh, dict):
                row = dict(sh)
                row["_segment"] = seg_id
                out.append(row)
    return out


def _chars(shot):
    total = 0
    for d in shot.get("dialogue") or []:
        if isinstance(d, dict):
            total += len(str(d.get("line") or "").replace(" ", ""))
    return total


def check_chapter(project, chapter, text=None):
    """→ issues（code/level/message/fix/shot/segment）。"""
    data, err = _load(project, chapter)
    if err:
        return [_issue("C11", "FAIL", "第 %d 章%s" % (chapter, err),
                       "在分镜工作台生成并保存第 %d 章分镜" % chapter)]
    shots = _shots(data)
    out = []
    for sh in shots:
        try:
            no = int(sh.get("no"))
            dur = float(sh.get("dur_sec") or sh.get("duration_sec") or 0)
        except (TypeError, ValueError):
            out.append(_issue("C1", "FAIL", "镜头号或时长不是数字", "重存分镜卡", shot=sh.get("no"),
                              segment=sh.get("_segment")))
            continue
        action = str(sh.get("action_cn") or "").strip()
        if not action:
            out.append(_issue("C1", "FAIL", "镜 %d 没有动作描述" % no,
                              "补 action_cn，写清主体位移/攻防/受力", shot=no,
                              segment=sh.get("_segment")))
        chars = _chars(sh)
        if chars and dur:
            need = chars / check_script.CHARS_PER_SECOND_MAX
            if need > dur + check_script.DIALOGUE_TOLERANCE_SEC:
                out.append(_issue("C7", "FAIL",
                                  "镜 %d 台词 %d 字，按 %.4g 字/秒要 %.1f 秒，镜头只有 %.4g 秒"
                                  % (no, chars, check_script.CHARS_PER_SECOND_MAX, need, dur),
                                  "缩短台词或加长镜头；台词必须念得完", shot=no,
                                  segment=sh.get("_segment")))
            elif need > dur:
                out.append(_issue("C7", "WARN",
                                  "镜 %d 台词 %d 字要 %.1f 秒，镜头 %.4g 秒，贴边"
                                  % (no, chars, need, dur),
                                  "留 0.2-0.5 秒呼吸；贴边容易被切点截断", shot=no,
                                  segment=sh.get("_segment")))

    # 景别/动作重复：复用 dedup_shots 的同一套判据，输入换成 storyboard 镜头
    for f in dedup_shots.audit_shots(shots):
        code = "C8" if f["code"] == "dedup.size_stagnant" else "C9"
        shot_no = None
        raw = str(f.get("shot") or "")
        if raw.startswith("镜 "):
            try:
                shot_no = int(raw[2:])
            except ValueError:
                shot_no = None
        out.append(_issue(code, f["level"], f["message"], "调整景别/动作，避免连续重复", shot=shot_no))

    # 段时长：storyboard 自带的 duration_sec 必须与实际镜头合计一致
    for seg in data.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        seg_id = seg.get("segment_id")
        declared = seg.get("duration_sec")
        try:
            declared = float(declared)
        except (TypeError, ValueError):
            declared = 0.0
        actual = sum(float(sh.get("dur_sec") or sh.get("duration_sec") or 0)
                     for sh in seg.get("shots") or [] if isinstance(sh, dict))
        if declared and abs(declared - actual) > 0.1:
            out.append(_issue("C12", "WARN",
                              "段 %s 声明 %.4g 秒，镜头合计 %.4g 秒" % (seg_id, declared, actual),
                              "重算段时长或调整镜长", segment=seg_id))

    # 提示词产物：没有产物或台词段丢失
    text = text if text is not None else (read(prompt_path(project, chapter))
                                          if os.path.isfile(prompt_path(project, chapter)) else "")
    dialogue_count = sum(len(sh.get("dialogue") or []) for sh in shots)
    if not text.strip():
        out.append(_issue("C11", "FAIL", "第 %d 章还没有提示词产物" % chapter,
                          "在分镜工作台重新编译第 %d 章" % chapter))
    else:
        segs = check_h3.split_segments(text)
        if not segs:
            out.append(_issue("C11", "FAIL", "提示词没有 `## 段 N` 段头",
                              "重新编译；不要手改产物"))
        if dialogue_count and not text.count("<d>"):
            out.append(_issue("C11", "FAIL",
                              "剧本有 %d 句台词，提示词一条 <d> 都没有" % dialogue_count,
                              "重新编译；检查台词是否被剥掉"))
    return out


def summarize(issues):
    fails = [i for i in issues if i["level"] == "FAIL"]
    warns = [i for i in issues if i["level"] == "WARN"]
    return fails, warns


def render_report(issues):
    fails, warns = summarize(issues)
    lines = []
    for item in issues:
        loc = []
        if item.get("segment"):
            loc.append("段 %s" % item["segment"])
        if item.get("shot"):
            loc.append("镜 %s" % item["shot"])
        lines.append("%s %s %s%s：%s" % (
            "✗" if item["level"] == "FAIL" else "△", item["code"],
            ("[%s] " % "·".join(loc)) if loc else "", CODES.get(item["code"], ""),
            item["message"]))
        lines.append("    改法：%s" % item["fix"])
    lines.append("合计 FAIL %d · WARN %d" % (len(fails), len(warns)))
    return lines


def _selftest():
    issues = check_chapter.__doc__ is not None
    assert issues
    assert {"C1", "C7", "C8", "C9", "C11", "C12"} <= set(CODES)
    print("✓ content_gate 自检通过（C1/C7/C8/C9/C11/C12 码表与入口存在）")
    return 0


def run_gate(project, chapter=None, all_eps=False, summary_only=False):
    """门禁纯函数：返回 (退出码, 输出文本)，不解析 argv。"""
    chapters = []
    storyboard_dir = os.path.join(project, "storyboard")
    if not os.path.isdir(storyboard_dir):
        return 2, "✗ 没有 storyboard/ 目录——先在工作台生成分镜"
    if all_eps or not chapter:
        for seg in os.listdir(storyboard_dir):
            if seg.startswith("ch-") and seg.endswith(".json"):
                try:
                    chapters.append(int(seg[3:-5]))
                except ValueError:
                    pass
    elif chapter:
        for piece in str(chapter).split(","):
            try:
                chapters.append(int(piece.strip()))
            except ValueError:
                pass
    if not chapters:
        return 2, "✗ 没有可判的章"
    lines = []
    failed = 0
    for ep in sorted(chapters):
        issues = check_chapter(project, ep)
        fails, _warns = summarize(issues)
        if fails:
            lines.append("第 %d 章：" % ep)
            lines.extend(render_report(issues))
            failed += 1
        elif not summary_only:
            lines.append("第 %d 章：" % ep)
            lines.extend(render_report(issues))
    return (1 if failed else 0), "\n".join(lines)
