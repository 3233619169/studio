#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""剧本结构读取：Web 门禁唯一需要的剧本解析口。

只做两件事：
  · 找到本章剧本（单章文件或合并稿）；
  · 把剧本的【镜】行解析成扁平镜头列表。

不读旧 `model/`，不做 H3 契约装配，也不写盘。
"""
import os
import re

from studio_core.drama_format import DIALOGUE_RE, dialogue_markers, norm_name, read
from studio_core import check_script
from studio_core import export_shotlist
from studio_core import shot_contract
from studio_core.gate_scope import chapter_of_file
from studio_core.shot_planner import DUR_RE


def find_script(project, ep):
    """本章剧本：ch-NNN.md 或合并稿 ch-001-003.md 里对应的那一节。"""
    d = os.path.join(project, "scripts")
    if not os.path.isdir(d):
        return "", ""
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".md") or chapter_of_file(os.path.join(d, fn)) is None:
            continue
        text = read(os.path.join(d, fn))
        nums = [int(m.group(1))
                for m in re.finditer(r"(?m)^##\s*第\s*(\d{1,4})\s*[集章]", text)]
        if nums and ep not in nums:
            continue
        if len(nums) > 1:
            keep = []
            cur = None
            for line in text.splitlines():
                m = re.match(r"^##\s*第\s*(\d{1,4})\s*[集章]", line)
                if m:
                    cur = int(m.group(1))
                if cur == ep:
                    keep.append(line)
            text = "\n".join(keep)
        if text.strip():
            return os.path.join(d, fn), text
    return "", ""


def style_line(project):
    """取 03-画风锁.md 的 STYLE 围栏文本，压成一行。"""
    path = os.path.join(project, "03-画风锁.md")
    if not os.path.isfile(path):
        return ""
    text = read(path)
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^##\s*STYLE", line, re.I):
            start = i
            break
    if start is None:
        return ""
    for line in lines[start + 1:]:
        if line.strip().startswith("```"):
            continue
        if line.strip():
            return line.strip()
    return ""


def collect_shots(project, ep):
    """本章剧本 → 扁平镜头列表（含事实位、所属场景、秒数、动作文本、台词与语气注）。"""
    path, text = find_script(project, ep)
    if not text.strip():
        return [], "", "没有第 %d 章剧本：先写 scripts/ch-%03d.md 再装配" % (ep, ep)
    eps = export_shotlist.parse(text)
    mine = [e for e in eps if e["num"] == ep] or eps
    if not mine:
        return [], "", "剧本 %s 里解析不出第 %d 章" % (path, ep)
    shots = []
    places = []
    for scene in mine[0]["scenes"]:
        head = scene["head"]
        raw_head = head.strip()
        parts = [norm_name(p) for p in re.split(r"[·、，,\s/—\-()（）]+", raw_head) if p.strip()]
        place = parts[0] if parts else norm_name(raw_head)
        places.append(place)
        for sh in scene["shots"]:
            facts, fact_errors = shot_contract.parse_shot_line(sh["segs"])
            dur = facts["dur"]
            if dur <= 0:
                for seg in reversed(sh["segs"]):
                    m = DUR_RE.search(seg)
                    if m:
                        dur = float(m.group(1))
                        break
            lines = []
            for raw in sh["lines"]:
                m = DIALOGUE_RE.match(raw)
                if m:
                    lines.append((m.group("speaker").strip(),
                                  dialogue_markers(m),
                                  m.group("line").strip()))
                elif raw:
                    lines.append(("", "", raw))
            shots.append({"no": sh["no"], "place": place, "dur": dur,
                          "scene_head": raw_head, "place_parts": parts,
                          "action": " ".join(sh["actions"]), "lines": lines,
                          "facts": facts, "fact_errors": fact_errors})
    if not shots:
        return [], "", (
            "第 %d 章没有【镜】行——逐镜模式下镜数要够：按本章目标时长派生"
            "（60 秒 ≥%d 镜、90 秒 ≥%d 镜、180 秒 ≥%d 镜）；先补分镜"
        ) % (
            ep,
            check_script.shot_min_for(60),
            check_script.shot_min_for(90),
            check_script.shot_min_for(180),
        )
    for sh in shots:
        if sh["dur"] <= 0:
            return [], "", "镜 %d 的【镜】行没有秒数（写法：`【镜 1】大全景 ｜ 缓推 ｜ 4s`）" % sh["no"]
    return shots, places[0], ""
