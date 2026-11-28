#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：判据由 gate_engine.py / server 集成链覆盖
"""build_seedance.py — 把已编译的 H3 六段式适配成 Seedance 2.5 / 2.0 可直接粘贴的提示词。

为什么不是第二个“编译器”：H3 六段式已经是本项目的内容真源（镜头契约、资产锁、
质量门都围绕它）。Seedance 需要的是另一套**交付形态**：`@ImageN` 多参考图、
`Shot N [0:00-0:04]` 时间段、单段 4~30 秒。这里只做确定性适配，不改写内容、
不重新编故事；H3 的门仍然先跑，过了才允许产出 Seedance 稿。

对准的官方口径（火山方舟 Seedance 2.5 文档）：
- `duration` 支持 `[4, 30]` 或 `-1`；参考图最多 30 张（2.5）/10 张（flash）。
- 提示词用 `@图像1` / `【图片 1】` 指代参考素材；时间段写法 `0-5秒` 或 `镜头 1 [0:00-0:03]`。
- 多参考图角色统一 `role=reference_image`；首帧/尾帧是互斥的另一条路线。
两个模型档两条渲染路径（`adapt()` 按 `video_model` 分派）：
- `seedance25`（默认）：英文正文（与 H3 正文同源），参考图标签 `@ImageN`、`Shot N [mm:ss-mm:ss]`
  时间段；输出逐字回归冻结，`names` 参数被忽略。
- `seedance20`：官方中文协议（火山引擎《Doubao Seedance 2.0 系列提示词指南》）——
  `@图片N` 参考图声明段、`镜头N：` 顺序分段（正文不写秒数/时间码）、台词 `{}`、音效 `<>`、
  配乐 `（）`、段尾 `【约束】`；协议标记中文化，镜头内容正文保持 H3 原文语言
  （确定性适配，不翻译不改写）；时长只在头部用法块与段头出现。
两个档位的使用说明都放头部，复制时只复制 `### 提示词` 下的正文即可。
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

MODEL_LABELS = {
    "seedance25": "Seedance 2.5",
    "seedance25_flash": "Seedance 2.5 Flash",
    "seedance20": "Seedance 2.0",
}

_INTERNAL_ASSET_CODE_RE = re.compile(
    r"(?:\(\s*)?\b(?:CHR|SCN|PRP|GRP|PROP|VOICE)-\d{3}(?:-[OSDF]\d{1,2})?\b(?:\s*\([^)]*\))?(?:\s*\))?"
)

_RATIO_COMPOSITION = {
    "16:9": "横构图", "21:9": "超宽横构图", "4:3": "横构图",
    "9:16": "竖构图", "3:4": "竖构图", "1:1": "方构图",
}


def seedance_path(prompt_path: str) -> str:
    """`prompts/ch-001.md` → `prompts/ch-001.seedance.md`。"""
    base, _ext = os.path.splitext(prompt_path)
    return base + ".seedance.md"


def _split_segments(text: str) -> List[Tuple[int, int, str]]:
    """→ [(段号, 段长秒, 段正文)]；段头必须带整数秒（H3 编译产物已保证）。"""
    pattern = re.compile(r"(?m)^##\s*段\s+(\d+)\s*[·:：]\s*(\d+)\s*s\s*$")
    hits = list(pattern.finditer(text))
    out = []
    for i, hit in enumerate(hits):
        end = hits[i + 1].start() if i + 1 < len(hits) else len(text)
        out.append((int(hit.group(1)), int(hit.group(2)), text[hit.end():end]))
    return out


def _sections(segment: str) -> Dict[str, List[str]]:
    heads = {
        "[subject_definitions]": "defs",
        "[summary]": "summary",
        "[retention_analysis]": "retention",
        "[detailed_description]": "body",
        "[overall_soundscape]": "sound",
        "[non_diegetic_music]": "music",
    }
    sections: Dict[str, List[str]] = {v: [] for v in heads.values()}
    current: Optional[str] = None
    for line in segment.splitlines():
        stripped = line.strip()
        if stripped in heads:
            current = heads[stripped]
            continue
        if current:
            sections[current].append(line)
    return sections


def _subject_names(defs: List[str]) -> Dict[str, str]:
    """从 `<Subject 1> is A, Ye Fei: ...` 取 1→Ye Fei；取不到就留空。

    文字降级主体在 build_h3 里写成 `<Subject 2> is 叶飞, waist-length ...`（逗号分隔、
    没有冒号），这里补一条逗号形态的兜底，否则正文会退化成「主体2」。
    """
    names: Dict[str, str] = {}
    for line in defs:
        m = re.search(r"<Subject\s+(\d+)>\s+is\s+[^,]+,\s*([^:：]+)[:：]", line)
        if not m:
            m = re.search(r"<Subject\s+(\d+)>\s+is\s+([^,，:：]+)\s*[,，]", line)
        if m:
            name = m.group(2).strip()
            if name and name.lower() not in ("the location", "a location", "a", "b"):
                names[m.group(1)] = name
    return names


def _fmt_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    minutes = int(seconds // 60)
    rest = int(round(seconds - minutes * 60))
    if rest == 60:
        minutes += 1
        rest = 0
    return "%d:%02d" % (minutes, rest)


def _parse_shots(body_lines: List[str], duration: int) -> List[Dict[str, object]]:
    """把 `[Shot N]` / `At MM:SS.mmm` 行拆成有起止时间的镜头。"""
    shots: List[Dict[str, object]] = []
    current: Optional[Dict[str, object]] = None
    for raw in body_lines:
        line = raw.rstrip()
        m = re.match(r"\[Shot\s+(\d+)\]\s*(.*)$", line)
        if m:
            text = m.group(2).strip()
            start = 0.0
            at = re.match(r"At\s+(\d+):(\d+(?:\.\d+)?)\s*,\s*the\s+camera\s+cuts\s+to\s+", text, re.I)
            if at:
                start = int(at.group(1)) * 60 + float(at.group(2))
                text = text[at.end():].strip()
            current = {"no": int(m.group(1)), "start": start, "lines": [text] if text else []}
            shots.append(current)
            continue
        if current is None:
            continue
        current["lines"].append(line)
    # 用下一镜起点当上一镜终点；最后一镜到段尾。
    for i, shot in enumerate(shots):
        end = shots[i + 1]["start"] if i + 1 < len(shots) else float(duration)
        if end <= shot["start"]:
            end = shot["start"] + 0.1
        shot["end"] = end
    return shots


def _clean_defs(defs: List[str], names: Dict[str, str],
                valid_subjects: Optional[set] = None) -> List[str]:
    out = []
    for line in defs:
        stripped = line.strip()
        if not stripped or stripped.lower().startswith("role:"):
            continue
        m = re.match(r"<Subject\s+(\d+)>\s+is\s+[^,]+,\s*(.+?)[:：]\s*(.*)$", stripped)
        if m:
            no, name, body = m.group(1), m.group(2).strip(), m.group(3).strip()
            if valid_subjects is not None and int(no) not in valid_subjects:
                # 文字降级：保留名字和描述，但不产生 @Image 引用
                out.append("%s: %s" % (name, body))
            else:
                out.append("%s (@Image%s): %s" % (name, no, body))
            continue
        out.append(re.sub(r"\bImage\s+(\d+)\b", r"@Image\1", stripped))
    return out


def _replace_subjects(text: str, names: Dict[str, str],
                      valid_subjects: Optional[set] = None) -> str:
    def repl(match: re.Match) -> str:
        no = match.group(1)
        name = names.get(no)
        if valid_subjects is not None and int(no) not in valid_subjects:
            # 文字降级主体：不许写成 @ImageN（那会让模型去找一张不存在的图）
            return name or ("Subject %s" % no)
        return ("%s (@Image%s)" % (name, no)) if name else ("@Image%s" % no)
    out = re.sub(r"<Subject\s+(\d+)>", repl, text)
    # H3 的台词标记 `<d>[Chinese]…</d>` 只属于 H3 协议；Seedance 用自然引号，
    # 否则复制过去会把 XML 标签当成正文念/忽略。
    out = re.sub(r"<d>\s*\[Chinese\]\s*", '"', out)
    out = out.replace("</d>", '"')
    # `(S1)` 是 H3 的说话人槽位标记，Seedance 不认识；保留人名即可。
    out = re.sub(r"\s*\(S\d+\)", "", out)
    return out


def adapt(h3_text: str, chapter: int, video_model: str = "seedance25",
          ratio: str = "16:9", names: Optional[Dict[int, str]] = None,
          resolution: str = "720p",
          ref_plan: Optional[Dict] = None,
          storyboard_seg: Optional[Dict[str, Any]] = None) -> Tuple[str, str]:
    """H3 六段式 → Seedance 稿；返回 (文本, 错误)。错误非空时不落盘。

    `names`：H3 `Image N` 的 N → 中文显示名（仅 seedance20 档消费）；None 时走
    H3 defs 内嵌名退化路径。seedance25 档忽略该参数（输出逐字回归冻结）。
    `ref_plan`：`ref-plan@2`（或兼容 ref-plan）计划；按 `@ImageN = name · (lineage or role) · basename`
    生成素材映射，`route="frame"` 只输出 `first_frame` / `last_frame` 且零 `reference_image`。
    `storyboard_seg`：可选单段（或 `{seg_no: seg}`）IR，用于逐镜 `cast_overrides → look_uid → ref_plan slot` 重映射。
    """
    model_key = str(video_model or "").strip().lower()
    if model_key not in MODEL_LABELS:
        return "", "只支持 Seedance 2.5 / 2.0（收到 %r）" % (video_model,)
    if model_key == "seedance20":
        return _adapt_seedance20(h3_text, chapter, names, ratio, resolution, ref_plan, storyboard_seg=storyboard_seg)
    return _adapt_seedance25(h3_text, chapter, ratio, ref_plan, video_model=model_key, storyboard_seg=storyboard_seg)


def _plan_valid_subjects(ref_plan: Optional[Dict]) -> Optional[set]:
    """计划里真正占图槽的 subject 集合；None=没有计划（退回旧行为）。"""
    if not ref_plan or not ref_plan.get("slots"):
        return None
    valid = set()
    for slot in ref_plan.get("slots") or []:
        if slot.get("video_ready") is False:
            continue
        try:
            valid.add(int(slot.get("subject")))
        except (TypeError, ValueError):
            continue
    return valid or None


def _plan_for_segment(ref_plan: Optional[Dict], segment_no: int) -> Optional[Dict]:
    """ref_plan 可以是单段计划，也可以是 `{段号: 计划}`；按段取对应槽位。"""
    if not ref_plan:
        return None
    if "slots" in ref_plan or "schema" in ref_plan:
        return ref_plan
    return ref_plan.get(str(segment_no)) or ref_plan.get(segment_no) or {}


def _seg_sb_for_segment(storyboard_seg: Optional[Dict[str, Any]], segment_no: int) -> Optional[Dict[str, Any]]:
    if not isinstance(storyboard_seg, dict):
        return None
    if "segments" in storyboard_seg and isinstance(storyboard_seg["segments"], list):
        return next(
            (s for s in storyboard_seg["segments"] if isinstance(s, dict) and int(s.get("segment_id") or 0) == int(segment_no)),
            None,
        )
    if "subjects" in storyboard_seg or "shots" in storyboard_seg:
        return storyboard_seg
    return storyboard_seg.get(str(segment_no)) or storyboard_seg.get(segment_no)


def _is_v2_plan(seg_plan: Optional[Dict]) -> bool:
    if not isinstance(seg_plan, dict):
        return False
    if seg_plan.get("schema") == "ref-plan@2":
        return True
    return any("look_uid" in s or "name" in s for s in (seg_plan.get("slots") or []))


def _plan_slot_lookup(seg_plan: Optional[Dict], seg_sb: Optional[Dict[str, Any]]):
    """建立 `look_uid -> (slot_no, display_name)` 与按镜号覆盖表 `{shot_no: {subj_no: (slot_no, display_name)}}`。"""
    slots = (seg_plan or {}).get("slots") or []
    uid_primary: Dict[str, Tuple[int, str]] = {}
    uid_any: Dict[str, Tuple[int, str]] = {}
    subj_primary: Dict[int, Tuple[int, str]] = {}
    subj_any: Dict[int, Tuple[int, str]] = {}
    for s in slots:
        try:
            slot_no = int(s.get("slot"))
            subj_no = int(s.get("subject"))
        except (TypeError, ValueError):
            continue
        uid = str(s.get("look_uid") or "")
        nm = str(s.get("name") or "").strip()
        is_main = not s.get("lineage") and s.get("source") in ("hero", "frame", None)
        if uid:
            uid_any.setdefault(uid, (slot_no, nm))
            if is_main and uid not in uid_primary:
                uid_primary[uid] = (slot_no, nm)
        subj_any.setdefault(subj_no, (slot_no, nm))
        if is_main and subj_no not in subj_primary:
            subj_primary[subj_no] = (slot_no, nm)

    uid_map = {k: uid_primary.get(k) or uid_any[k] for k in uid_any}
    subj_map = {k: subj_primary.get(k) or subj_any[k] for k in subj_any}

    shot_overrides: Dict[int, Dict[str, Tuple[int, str]]] = {}
    eid_to_subj_str: Dict[str, str] = {}
    default_uid_by_subj_str: Dict[str, str] = {}
    if isinstance(seg_sb, dict):
        for subj in seg_sb.get("subjects") or []:
            if not isinstance(subj, dict):
                continue
            sno = str(subj.get("slot") or "")
            eid = str(subj.get("entity_id") or "")
            duid = str(subj.get("look_uid") or "")
            if sno and eid:
                eid_to_subj_str[eid] = sno
            if sno and duid:
                default_uid_by_subj_str[sno] = duid
        for sh in seg_sb.get("shots") or []:
            if not isinstance(sh, dict):
                continue
            sh_no = int(sh.get("no") or 0)
            ov_map: Dict[str, Tuple[int, str]] = {}
            for ov in sh.get("cast_overrides") or []:
                if not isinstance(ov, dict):
                    continue
                eid = str(ov.get("entity_id") or "")
                uid = str(ov.get("look_uid") or "")
                sno = eid_to_subj_str.get(eid)
                if sno and uid in uid_map:
                    ov_map[sno] = uid_map[uid]
            if ov_map:
                shot_overrides[sh_no] = ov_map
    return uid_map, subj_map, default_uid_by_subj_str, shot_overrides


def _shot_subject_names_and_slots(
    base_names: Dict[str, str],
    shot_no: int,
    uid_map: Dict[str, Tuple[int, str]],
    subj_map: Dict[int, Tuple[int, str]],
    default_uid_by_subj_str: Dict[str, str],
    shot_overrides: Dict[int, Dict[str, Tuple[int, str]]],
) -> Tuple[Dict[str, str], Dict[str, int]]:
    out_names = dict(base_names)
    slot_for_subj: Dict[str, int] = {}
    for sno, uid in default_uid_by_subj_str.items():
        if uid in uid_map:
            slot_no, nm = uid_map[uid]
            slot_for_subj[sno] = slot_no
            if nm:
                out_names[sno] = nm
    for sno_int, (slot_no, nm) in subj_map.items():
        sno = str(sno_int)
        if sno not in slot_for_subj:
            slot_for_subj[sno] = slot_no
            if nm and sno not in out_names:
                out_names[sno] = nm
    for sno, (slot_no, nm) in (shot_overrides.get(int(shot_no)) or {}).items():
        slot_for_subj[sno] = slot_no
        if nm:
            out_names[sno] = nm
    return out_names, slot_for_subj


def _remap_subject_tags_for_slot(text: str, slot_for_subj: Dict[str, int]) -> str:
    if not slot_for_subj:
        return text
    return re.sub(
        r"<Subject\s+(\d+)>",
        lambda m: f"<Subject {slot_for_subj.get(m.group(1), m.group(1))}>",
        text,
    )


def _strip_internal_codes(text: str) -> str:
    cleaned = _INTERNAL_ASSET_CODE_RE.sub("", text)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()


def _plan_ref_lines(ref_plan: Optional[Dict], model: str) -> List[str]:
    """ref_plan → 每段 `@ImageN = name · (lineage or role) · basename` 映射行（按 slot 顺序）。"""
    if not ref_plan:
        return []
    route = str(ref_plan.get("route") or "reference")
    v2 = _is_v2_plan(ref_plan)
    lines: List[str] = []
    for slot in ref_plan.get("slots") or []:
        try:
            no = int(slot.get("slot"))
        except (TypeError, ValueError):
            continue
        role = str(slot.get("role") or "").strip()
        if route == "frame" and role not in ("first_frame", "last_frame"):
            continue
        lineage = str(slot.get("lineage") or "").strip()
        kind_tag = lineage or role or "reference_image"
        basename = os.path.basename(str(slot.get("file") or ""))
        tag = "@图片%d" % no if model == "seedance20" else "@Image%d" % no
        if v2:
            name = str(slot.get("name") or "").strip() or "未命名主体"
            detail = " · ".join(x for x in (name, kind_tag, basename) if x)
        else:
            code = str(slot.get("asset") or "").strip()
            ref = str(slot.get("ref") or "").strip()
            detail = " · ".join(x for x in (code, ref, kind_tag, basename) if x)
        lines.append("%s = %s" % (tag, detail))
    if ref_plan.get("dropped"):
        dropped_labels = []
        for d in ref_plan["dropped"]:
            lbl = str(d.get("name") or d.get("role") or d.get("reason") or d)
            dropped_labels.append(lbl)
        lines.append("（降级/省略：%s）" % "、".join(dropped_labels))
    return lines


def _all_frame_route(ref_plan: Optional[Dict], seg_nos: List[int]) -> bool:
    plans = [_plan_for_segment(ref_plan, gn) for gn in seg_nos]
    valid_plans = [p for p in plans if isinstance(p, dict) and p.get("route")]
    return bool(valid_plans) and all(p.get("route") == "frame" for p in valid_plans)


def _adapt_seedance25(h3_text: str, chapter: int, ratio: str,
                      ref_plan: Optional[Dict] = None,
                      video_model: str = "seedance25",
                      storyboard_seg: Optional[Dict[str, Any]] = None) -> Tuple[str, str]:
    """seedance25 / seedance25_flash 档：英文时间段形态。无 ref_plan 时逐字回归冻结。"""
    segments = _split_segments(h3_text)
    if not segments:
        return "", "H3 文本里没有 `## 段 N · Xs` 段头，无法适配"

    label = MODEL_LABELS.get(video_model, MODEL_LABELS["seedance25"])
    frame_only_doc = _all_frame_route(ref_plan, [g for g, _d, _s in segments])
    usage_line = (
        "> 用法：按段复制 `### 提示词` 下的正文；本稿为帧锚模式，只传首帧（first_frame）/上段尾帧（last_frame）。"
        if frame_only_doc
        else "> 用法：按段复制 `### 提示词` 下的正文到 Seedance；参考图按 `@ImageN` 顺序上传，"
             "全部用 `reference_image`，不要把同一张图再标 first_frame/last_frame。"
    )

    out: List[str] = [
        "# 第 %d 章 · %s 提示词（由 H3 编译稿确定性适配）" % (chapter, label),
        "",
        usage_line,
        "> 时长与比例按段头填写；Seedance 2.5 支持 4~30 秒，2.0 支持 4~15 秒。",
        "",
    ]

    for gi, duration, segment in segments:
        sections = _sections(segment)
        names = _subject_names(sections["defs"])
        seg_plan = _plan_for_segment(ref_plan, gi)
        seg_sb = _seg_sb_for_segment(storyboard_seg, gi)
        v2_mode = _is_v2_plan(seg_plan)
        is_frame_route = bool(seg_plan and seg_plan.get("route") == "frame")
        valid = _plan_valid_subjects(seg_plan)
        uid_map, subj_map, def_uid_by_s, shot_ov = _plan_slot_lookup(seg_plan, seg_sb)

        defs = [] if is_frame_route else _clean_defs(sections["defs"], names, valid)
        if v2_mode:
            defs = [_strip_internal_codes(d) for d in defs if _strip_internal_codes(d)]

        shots = _parse_shots(sections["body"], duration)
        if not shots:
            return "", "段 %d 没有 `[Shot N]` 镜头行" % gi
        out.append("## 段 %d · %ds" % (gi, duration))
        out.append("")
        out.append("### 参考图")
        plan_lines = _plan_ref_lines(seg_plan, video_model)
        if plan_lines:
            out.extend(plan_lines)
        if defs:
            out.extend(defs)
        elif not plan_lines:
            out.append("（本段无参考图）")
        out.append("")
        out.append("### 提示词")
        out.append("")

        seg_names = dict(names)
        if v2_mode and subj_map:
            for sno_i, (_slot_no, nm) in subj_map.items():
                if nm:
                    seg_names[str(sno_i)] = nm

        summary = " ".join(line.strip() for line in sections["summary"] if line.strip())
        summary = re.sub(r"^\[[^\]]+\]\s*", "", summary).strip()
        if summary:
            summary = summary[0].upper() + summary[1:]
            s_line = "Scene: " + _replace_subjects(summary, seg_names, valid)
            out.append(_strip_internal_codes(s_line) if v2_mode else s_line)

        first_shot = next(
            (i for i, line in enumerate(sections["body"])
             if line.strip().startswith("[Shot ")),
            len(sections["body"]),
        )
        prelude = [line.strip() for line in sections["body"][:first_shot] if line.strip()]
        prefix = [line for line in prelude if not line.lower().startswith("staged in ")]
        staged = [line for line in prelude if line.lower().startswith("staged in ")]
        if prefix:
            p0 = _replace_subjects(prefix[0], seg_names, valid)
            out.append(_strip_internal_codes(p0) if v2_mode else p0)
        if staged:
            st0 = _replace_subjects(staged[0], seg_names, valid)
            out.append(_strip_internal_codes(st0) if v2_mode else st0)
        if len(prefix) > 1:
            for line in prefix[1:]:
                p_more = _replace_subjects(line, seg_names, valid)
                out.append(_strip_internal_codes(p_more) if v2_mode else p_more)

        for shot in shots:
            no = int(shot["no"])
            start = _fmt_time(float(shot["start"]))
            end = _fmt_time(float(shot["end"]))
            text = " ".join(str(x).strip() for x in shot["lines"] if str(x).strip())
            if v2_mode:
                sh_names, slot_for_subj = _shot_subject_names_and_slots(
                    seg_names, no, uid_map, subj_map, def_uid_by_s, shot_ov
                )
                remapped = _remap_subject_tags_for_slot(text, slot_for_subj)
                sh_names_by_slot = {
                    str(slot_for_subj.get(k, k)): v for k, v in sh_names.items()
                }
                sh_names_merged = {**sh_names, **sh_names_by_slot}
                valid_for_shot = set(slot_for_subj.values()) or valid
                text = _replace_subjects(remapped, sh_names_merged, valid_for_shot)
                text = _strip_internal_codes(text)
            else:
                text = _replace_subjects(text, seg_names, valid)
            out.append("Shot %d [%s-%s] — %s" % (no, start, end, text))
        out.append("")
        sound = " ".join(line.strip() for line in sections["sound"] if line.strip())
        music = " ".join(line.strip() for line in sections["music"] if line.strip())
        if sound:
            out.append("Sound: " + sound)
        if music:
            out.append("Music: " + music)
        out.append("")
        out.append("Total duration: %d seconds. Aspect ratio: %s." % (duration, ratio))
        out.append("No subtitles, no text overlays, no watermark, no duplicate characters, "
                   "no character morphing, no extra limbs.")
        out.append("")
        out.append("---")
        out.append("")

    return "\n".join(out).rstrip() + "\n", ""


# ---- seedance20 档：官方中文协议渲染路径 ----

_SEEDANCE20_USAGE = (
    "> 用法：按段复制 `### 提示词` 下的正文到 Seedance 2.0；参考图按 `@图片N` 顺序上传，\n"
    "> 全部走参考图（全模态参考）模式，不要标首帧/尾帧；每段时长按段头 Xs 填写接口 duration 参数。"
)
_SEEDANCE20_CONSTRAINTS = [
    "1. 全程无字幕、无文字叠加、无水印",
    "2. 禁止出现外形、着装、配饰完全一致的人物",
    "3. 人物与 @图片N 形象保持一致，不得变形",
]
_PICTURE_ANCHOR_RE = re.compile(r"<Picture\s+\d+>")
# 镜首兜底剥 `At MM:SS.mmm` 切点：_parse_shots 只剥 `the camera cuts to` 一种短语，
# 其余变体（the shot/scene cuts to 等）在这里剥掉，保证 2.0 正文零时间码。
_AT_PREFIX_RE = re.compile(
    r"^At\s+\d+:\d+(?:\.\d+)?\s*,\s*(?:the\s+[\w-]+\s+cuts?\s+to\s+)?", re.I)
# 说话人编号（含官方复合 ID `(S1,S2)`）：H3 协议专属，2.0 稿一律删除。
_SPEAKER_ID_RE = re.compile(r"\s*\((?:S\d+(?:\s*,\s*S\d+)*)\)")
_NA_RE = re.compile(r"n/?a\.?", re.I)
_LANG_TAG_RE = re.compile(r"<d>\s*(?:\[[^\]]*\]\s*)?")
_QUOTED_RE = re.compile(r'"([^"]*)"')


def _display_name(no: int, names: Optional[Dict[int, str]],
                  inner: Dict[str, str]) -> str:
    return (names or {}).get(no) or inner.get(str(no)) or ""


def _replace_subjects_20(text: str, names: Optional[Dict[int, str]],
                         inner: Dict[str, str]) -> str:
    def repl(match: re.Match) -> str:
        no = int(match.group(1))
        name = _display_name(no, names, inner)
        return ("%s（@图片%d）" % (name, no)) if name else "@图片%d" % no
    return re.sub(r"<Subject\s+(\d+)>", repl, text)


def _clean_body_20(text: str, names: Optional[Dict[int, str]],
                   inner: Dict[str, str]) -> str:
    """H3 标记 → 2.0 官方中文协议标记：台词 `{}`、删说话人编号、`@图片N` 引用。"""
    out = _replace_subjects_20(text, names, inner)
    out = _LANG_TAG_RE.sub("{", out)      # `<d>[语言标签]` → 台词开括号（不经过引号形态）
    out = out.replace("</d>", "}")
    out = _QUOTED_RE.sub(r"{\1}", out)    # 既有自然引号台词同样进 `{}`
    out = _SPEAKER_ID_RE.sub("", out)
    out = re.sub(r"\bImage\s+(\d+)\b", r"@图片\1", out)
    return out.strip()


def _refs_20(defs: List[str], names: Optional[Dict[int, str]],
             inner: Dict[str, str]) -> List[str]:
    """`### 参考图` 段：`@图片N = 显示名（defs 描述原文）`。"""
    subj_nos = set()
    for line in defs:
        m = re.match(r"<Subject\s+(\d+)>\s+is\s+", line.strip())
        if m:
            subj_nos.add(int(m.group(1)))
    out: List[str] = []
    for line in defs:
        s = line.strip()
        if not s or s.lower().startswith("role:"):
            continue
        m = re.match(r"<Subject\s+(\d+)>\s+is\s+[^,]+,\s*(.+?)[:：]\s*(.*)$", s)
        if m:
            no = int(m.group(1))
            name = _SPEAKER_ID_RE.sub(
                "", (names or {}).get(no) or inner.get(str(no)) or m.group(2)).strip()
            desc = _SPEAKER_ID_RE.sub("", m.group(3)).strip()
            if name and desc:
                out.append("@图片%d = %s（%s）" % (no, name, desc))
            else:
                out.append("@图片%d = %s" % (no, name or desc))
            continue
        m = re.match(r"<Subject\s+(\d+)>\s+is\s+[^,]+,\s*(.+)$", s)
        if m:  # defs 行无名字段：描述原文直接当显示内容
            no = int(m.group(1))
            desc = _SPEAKER_ID_RE.sub("", m.group(2)).strip()
            out.append("@图片%d = %s" % (no, desc))
            continue
        m = re.match(r"Image\s+(\d+)\s*=", s)
        if m and int(m.group(1)) in subj_nos:
            continue  # 同号 Subject 行已声明，资产映射行不再重复渲染
        out.append(re.sub(r"\bImage\s+(\d+)\b", r"@图片\1", s))
    return out


def _adapt_seedance20(h3_text: str, chapter: int,
                      names: Optional[Dict[int, str]],
                      ratio: str = "16:9",
                      resolution: str = "720p",
                      ref_plan: Optional[Dict] = None,
                      storyboard_seg: Optional[Dict[str, Any]] = None) -> Tuple[str, str]:
    """seedance20 档：官方中文协议。纯函数，不读盘不写盘，重复调用幂等。"""
    segments = _split_segments(h3_text)
    if not segments:
        return "", "H3 文本里没有 `## 段 N · Xs` 段头，无法适配"

    frame_only_doc = _all_frame_route(ref_plan, [g for g, _d, _s in segments])
    usage = (
        "> 用法：按段复制 `### 提示词` 下的正文到 Seedance 2.0；本稿为帧锚模式，只传首帧（first_frame）/上段尾帧（last_frame）。\n"
        "> 每段时长按段头 Xs 填写接口 duration 参数。"
        if frame_only_doc
        else _SEEDANCE20_USAGE
    )
    out: List[str] = [
        "# 第 %d 章 · Seedance 2.0 提示词（由 H3 编译稿确定性适配）" % chapter,
        "",
        usage,
        "",
    ]
    for gi, duration, segment in segments:
        sections = _sections(segment)
        inner = _subject_names(sections["defs"])
        # 帧锚 `<Picture N>` 是 H3 首帧回流协议专属说明；2.0 全模态参考模式下
        # 无意义且属禁渲染元素，整行不渲染。
        body_lines = [l for l in sections["body"] if not _PICTURE_ANCHOR_RE.search(l)]
        shots = _parse_shots(body_lines, duration)
        if not shots:
            return "", "段 %d 没有 `[Shot N]` 镜头行" % gi
        out.append("## 段 %d · %ds" % (gi, duration))
        out.append("")
        out.append("### 参考图")
        seg_plan = _plan_for_segment(ref_plan, gi)
        seg_sb = _seg_sb_for_segment(storyboard_seg, gi)
        v2_mode = _is_v2_plan(seg_plan)
        is_frame_route = bool(seg_plan and seg_plan.get("route") == "frame")
        uid_map, subj_map, def_uid_by_s, shot_ov = _plan_slot_lookup(seg_plan, seg_sb)

        plan_lines = _plan_ref_lines(seg_plan, "seedance20")
        if plan_lines:
            out.extend(plan_lines)
        refs = [] if is_frame_route else _refs_20(sections["defs"], names, inner)
        if v2_mode:
            refs = [_strip_internal_codes(r) for r in refs if _strip_internal_codes(r)]
        if refs:
            out.extend(refs)
        elif not plan_lines:
            out.append("（本段无参考图）")
        out.append("")
        out.append("### 提示词")
        composition = _RATIO_COMPOSITION.get(ratio, "横构图")
        out.append("格式：%d 秒｜%s %s｜%s" % (duration, ratio, composition, resolution))

        seg_names_int: Optional[Dict[int, str]] = dict(names or {}) if (names or (v2_mode and subj_map)) else None
        if v2_mode and subj_map and seg_names_int is not None:
            for sno_i, (_sl, nm) in subj_map.items():
                if nm:
                    seg_names_int.setdefault(sno_i, nm)

        first_shot = next(
            (i for i, line in enumerate(body_lines)
             if line.strip().startswith("[Shot ")),
            len(body_lines),
        )
        prelude = [line.strip() for line in body_lines[:first_shot] if line.strip()]
        prefix = [line for line in prelude if not line.lower().startswith("staged in ")]
        staged = [line for line in prelude if line.lower().startswith("staged in ")]
        if prefix:
            style = _clean_body_20(prefix[0], seg_names_int, inner).strip()
            if v2_mode:
                style = _strip_internal_codes(style)
            if style:
                out.append("画风：%s" % (
                    style if style.endswith(("。", ".", "！", "？")) else style + "。"))
        if staged:
            st_ln = _clean_body_20(staged[0], seg_names_int, inner)
            out.append(_strip_internal_codes(st_ln) if v2_mode else st_ln)
        if len(prefix) > 1:
            for line in prefix[1:]:
                pl_ln = _clean_body_20(line, seg_names_int, inner)
                out.append(_strip_internal_codes(pl_ln) if v2_mode else pl_ln)

        for shot in shots:
            sh_no = int(shot["no"])
            text = " ".join(str(x).strip() for x in shot["lines"] if str(x).strip())
            text = _AT_PREFIX_RE.sub("", text)
            if v2_mode:
                base_str_names = {str(k): v for k, v in (seg_names_int or {}).items()}
                sh_names_str, slot_for_subj = _shot_subject_names_and_slots(
                    base_str_names, sh_no, uid_map, subj_map, def_uid_by_s, shot_ov
                )
                remapped = _remap_subject_tags_for_slot(text, slot_for_subj)
                sh_names_int: Dict[int, str] = {}
                for k, v in sh_names_str.items():
                    mapped_k = slot_for_subj.get(k, int(k) if k.isdigit() else k)
                    if isinstance(mapped_k, int) or str(mapped_k).isdigit():
                        sh_names_int[int(mapped_k)] = v
                cleaned = _clean_body_20(remapped, sh_names_int or seg_names_int, inner)
                out.append("镜头%d：%s" % (sh_no, _strip_internal_codes(cleaned)))
            else:
                out.append("镜头%d：%s" % (sh_no, _clean_body_20(text, seg_names_int, inner)))

        sound = " ".join(line.strip() for line in sections["sound"] if line.strip())
        music = " ".join(line.strip() for line in sections["music"] if line.strip())
        if sound and not _NA_RE.fullmatch(sound):
            out.append("<%s>" % _clean_body_20(sound, seg_names_int, inner))
        if music and not _NA_RE.fullmatch(music):
            out.append("（%s）" % _clean_body_20(music, seg_names_int, inner))

        out.append("")
        out.append("【约束】")
        out.extend(_SEEDANCE20_CONSTRAINTS)
        out.append("")
        out.append("---")
        out.append("")

    return "\n".join(out).rstrip() + "\n", ""


def _selftest() -> int:
    sample = """# H3
## 段 1 · 8s

[subject_definitions]
Image 1 = CHR-001 (A); Image 2 = SCN-001 (B).
<Subject 1> is A, Ye Fei: a young man.
<Subject 2> is B, The location: a bamboo grove.
Role: Image 1 locks the appearance of <Subject 1>.

[summary]
[reference generation] ye fei trains.

[retention_analysis]
<Subject 1>: fully_preserved

[detailed_description]
Stylized game CG.
Staged in <Subject 2>.
[Shot 1] A medium shot of <Subject 1>, standing in mist.
[Shot 2] At 00:04.000, the camera cuts to a close shot of <Subject 1>, gripping a sword.

[overall_soundscape]
wind

[non_diegetic_music]
strings
"""
    text, err = adapt(sample, 1)
    assert not err, err
    assert "Shot 1 [0:00-0:04]" in text, text
    assert "Shot 2 [0:04-0:08]" in text, text
    assert "@Image1" in text and "@Image2" in text, text
    assert "Ye Fei (@Image1)" in text, text
    assert "Role:" not in text, text
    text20, err = adapt(sample, 1, "seedance20", ratio="9:16")
    assert not err, err
    assert "格式：8 秒｜9:16 竖构图｜720p" in text20, text20
    assert "画风：" in text20 and "镜头1：" in text20, text20
    plan = {
        "schema": "ref-plan@2",
        "route": "reference",
        "slots": [
            {"slot": 1, "subject": 1, "name": "叶飞", "look_uid": "LK-000001", "role": "appearance", "file": "assets/objects/aaa.png", "video_ready": True},
            {"slot": 2, "subject": 2, "name": "紫竹林", "look_uid": "LK-000002", "role": "location", "file": "assets/objects/bbb.png", "video_ready": True},
        ],
        "dropped": [],
    }
    text_plan, err = adapt(sample, 1, ref_plan=plan)
    assert not err, err
    assert "@Image1 = 叶飞 · appearance · aaa.png" in text_plan, text_plan
    assert "@Image2 = 紫竹林 · location · bbb.png" in text_plan, text_plan
    assert "CHR-001" not in text_plan and "SCN-001" not in text_plan, text_plan
    print("✓ build_seedance 自检通过")
    return 0


def main():
    return _selftest()
