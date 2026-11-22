#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：判据由 drama_core.py / studio_server.py 集成链覆盖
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
from typing import Dict, List, Optional, Tuple

MODEL_LABELS = {
    "seedance25": "Seedance 2.5",
    "seedance20": "Seedance 2.0",
}

_RATIO_COMPOSITION = {
    "16:9": "横构图", "21:9": "超宽横构图", "4:3": "横构图",
    "9:16": "竖构图", "3:4": "竖构图", "1:1": "方构图",
}


def seedance_path(prompt_path: str) -> str:
    """`prompts/ep-001.md` → `prompts/ep-001.seedance.md`。"""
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
    """从 `<Subject 1> is A, Ye Fei: ...` 取 1→Ye Fei；取不到就留空。"""
    names: Dict[str, str] = {}
    for line in defs:
        m = re.search(r"<Subject\s+(\d+)>\s+is\s+[^,]+,\s*([^:：]+)[:：]", line)
        if m:
            name = m.group(2).strip()
            if name and name.lower() not in ("the location", "a location"):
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


def _clean_defs(defs: List[str], names: Dict[str, str]) -> List[str]:
    out = []
    for line in defs:
        stripped = line.strip()
        if not stripped or stripped.lower().startswith("role:"):
            continue
        m = re.match(r"<Subject\s+(\d+)>\s+is\s+[^,]+,\s*(.+?)[:：]\s*(.*)$", stripped)
        if m:
            no, name, body = m.group(1), m.group(2).strip(), m.group(3).strip()
            out.append("%s (@Image%s): %s" % (name, no, body))
            continue
        out.append(re.sub(r"\bImage\s+(\d+)\b", r"@Image\1", stripped))
    return out


def _replace_subjects(text: str, names: Dict[str, str]) -> str:
    def repl(match: re.Match) -> str:
        no = match.group(1)
        name = names.get(no)
        return ("%s (@Image%s)" % (name, no)) if name else ("@Image%s" % no)
    out = re.sub(r"<Subject\s+(\d+)>", repl, text)
    # H3 的台词标记 `<d>[Chinese]…</d>` 只属于 H3 协议；Seedance 用自然引号，
    # 否则复制过去会把 XML 标签当成正文念/忽略。
    out = re.sub(r"<d>\s*\[Chinese\]\s*", '"', out)
    out = out.replace("</d>", '"')
    # `(S1)` 是 H3 的说话人槽位标记，Seedance 不认识；保留人名即可。
    out = re.sub(r"\s*\(S\d+\)", "", out)
    return out


def adapt(h3_text: str, ep: int, video_model: str = "seedance25",
          ratio: str = "16:9", names: Optional[Dict[int, str]] = None,
          resolution: str = "720p") -> Tuple[str, str]:
    """H3 六段式 → Seedance 稿；返回 (文本, 错误)。错误非空时不落盘。

    `names`：H3 `Image N` 的 N → 中文显示名（仅 seedance20 档消费）；None 时走
    H3 defs 内嵌名退化路径。seedance25 档忽略该参数（输出逐字回归冻结）。
    """
    model_key = str(video_model or "").strip().lower()
    if model_key not in MODEL_LABELS:
        return "", "只支持 Seedance 2.5 / 2.0（收到 %r）" % (video_model,)
    if model_key == "seedance20":
        return _adapt_seedance20(h3_text, ep, names, ratio, resolution)
    return _adapt_seedance25(h3_text, ep, ratio)


def _adapt_seedance25(h3_text: str, ep: int, ratio: str) -> Tuple[str, str]:
    """seedance25 档：英文时间段形态。输出逐字回归冻结——本函数渲染逻辑勿动。"""
    segments = _split_segments(h3_text)
    if not segments:
        return "", "H3 文本里没有 `## 段 N · Xs` 段头，无法适配"

    out: List[str] = [
        "# 第 %d 集 · %s 提示词（由 H3 编译稿确定性适配）" % (ep, MODEL_LABELS["seedance25"]),
        "",
        "> 用法：按段复制 `### 提示词` 下的正文到 Seedance；参考图按 `@ImageN` 顺序上传，"
        "全部用 `reference_image`，不要把同一张图再标 first_frame/last_frame。",
        "> 时长与比例按段头填写；Seedance 2.5 支持 4~30 秒，2.0 支持 4~15 秒。",
        "",
    ]

    for gi, duration, segment in segments:
        sections = _sections(segment)
        names = _subject_names(sections["defs"])
        defs = _clean_defs(sections["defs"], names)
        shots = _parse_shots(sections["body"], duration)
        if not shots:
            return "", "段 %d 没有 `[Shot N]` 镜头行" % gi
        out.append("## 段 %d · %ds" % (gi, duration))
        out.append("")
        out.append("### 参考图")
        if defs:
            out.extend(defs)
        else:
            out.append("（本段无参考图）")
        out.append("")
        out.append("### 提示词")
        out.append("")

        summary = " ".join(line.strip() for line in sections["summary"] if line.strip())
        summary = re.sub(r"^\[[^\]]+\]\s*", "", summary).strip()
        if summary:
            # 官方四段式：素材映射 → 一句话 brief → 时间线 → 全局约束。
            # brief 放在镜头时间线之前，模型先拿到整体方向再读逐镜。
            summary = summary[0].upper() + summary[1:]
            out.append("Scene: " + _replace_subjects(summary, names))

        # 只保留第一镜之前的风格句/场景句；镜内动作与台词必须留在各自 Shot 行里。
        first_shot = next(
            (i for i, line in enumerate(sections["body"])
             if line.strip().startswith("[Shot ")),
            len(sections["body"]),
        )
        prelude = [line.strip() for line in sections["body"][:first_shot] if line.strip()]
        # 风格句 + 场景锚点先保留；镜头行重新按时间段编号。
        prefix = [line for line in prelude if not line.lower().startswith("staged in ")]
        staged = [line for line in prelude if line.lower().startswith("staged in ")]
        if prefix:
            out.append(_replace_subjects(prefix[0], names))
        if staged:
            out.append(_replace_subjects(staged[0], names))
        if len(prefix) > 1:
            out.extend(_replace_subjects(line, names) for line in prefix[1:])

        for shot in shots:
            no = int(shot["no"])
            start = _fmt_time(float(shot["start"]))
            end = _fmt_time(float(shot["end"]))
            # shot["lines"] 已包含该镜后续的动作、台词与末帧描述，不能再拆到段首。
            text = " ".join(str(x).strip() for x in shot["lines"] if str(x).strip())
            text = _replace_subjects(text, names)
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
            desc = _SPEAKER_ID_RE.sub("", m.group(3)).strip().rstrip("。.")
            if name and desc:
                out.append("@图片%d = %s（%s）" % (no, name, desc))
            else:
                out.append("@图片%d = %s" % (no, name or desc))
            continue
        m = re.match(r"<Subject\s+(\d+)>\s+is\s+[^,]+,\s*(.+)$", s)
        if m:  # defs 行无名字段：描述原文直接当显示内容
            no = int(m.group(1))
            desc = _SPEAKER_ID_RE.sub("", m.group(2)).strip().rstrip("。.")
            out.append("@图片%d = %s" % (no, desc))
            continue
        m = re.match(r"Image\s+(\d+)\s*=", s)
        if m and int(m.group(1)) in subj_nos:
            continue  # 同号 Subject 行已声明，资产映射行不再重复渲染
        out.append(re.sub(r"\bImage\s+(\d+)\b", r"@图片\1", s))
    return out


def _adapt_seedance20(h3_text: str, ep: int,
                      names: Optional[Dict[int, str]],
                      ratio: str = "16:9",
                      resolution: str = "720p") -> Tuple[str, str]:
    """seedance20 档：官方中文协议。纯函数，不读盘不写盘，重复调用幂等。"""
    segments = _split_segments(h3_text)
    if not segments:
        return "", "H3 文本里没有 `## 段 N · Xs` 段头，无法适配"

    out: List[str] = [
        "# 第 %d 集 · Seedance 2.0 提示词（由 H3 编译稿确定性适配）" % ep,
        "",
        _SEEDANCE20_USAGE,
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
        refs = _refs_20(sections["defs"], names, inner)
        if refs:
            out.extend(refs)
        else:
            out.append("（本段无参考图）")
        out.append("")
        out.append("### 提示词")
        composition = _RATIO_COMPOSITION.get(ratio, "横构图")
        out.append("格式：%d 秒｜%s %s｜%s" % (duration, ratio, composition, resolution))

        first_shot = next(
            (i for i, line in enumerate(body_lines)
             if line.strip().startswith("[Shot ")),
            len(body_lines),
        )
        prelude = [line.strip() for line in body_lines[:first_shot] if line.strip()]
        prefix = [line for line in prelude if not line.lower().startswith("staged in ")]
        staged = [line for line in prelude if line.lower().startswith("staged in ")]
        if prefix:
            style = _clean_body_20(prefix[0], names, inner).strip()
            if style:
                out.append("画风：%s" % (
                    style if style.endswith(("。", ".", "！", "？")) else style + "。"))
        if staged:
            out.append(_clean_body_20(staged[0], names, inner))
        if len(prefix) > 1:
            out.extend(_clean_body_20(line, names, inner) for line in prefix[1:])

        for shot in shots:
            text = " ".join(str(x).strip() for x in shot["lines"] if str(x).strip())
            text = _AT_PREFIX_RE.sub("", text)
            out.append("镜头%d：%s" % (int(shot["no"]), _clean_body_20(text, names, inner)))

        sound = " ".join(line.strip() for line in sections["sound"] if line.strip())
        music = " ".join(line.strip() for line in sections["music"] if line.strip())
        if sound and not _NA_RE.fullmatch(sound):
            out.append("<%s>" % _clean_body_20(sound, names, inner))
        if music and not _NA_RE.fullmatch(music):
            out.append("（%s）" % _clean_body_20(music, names, inner))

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
    print("✓ build_seedance 自检通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(_selftest())
