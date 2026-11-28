#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""export_payload.py — 平台无关 H3 交付载荷（剥壳 .txt + 图槽表 + 清单 JSON）。

对标 forest-laoli-h3 的「交付即剥壳」：编译产物 `prompts/ch-NNN.md` 是给人看、
可机检的工作稿；灌官方 API / 自建 H3-Base / ComfyUI / 任意客户端时，客户端要的
是**去 Markdown 的纯文本投喂稿 + 图号对照 + 机器可读清单**。本脚本从编译产物
确定性地派生这三件，不调模型、不改编译产物、不重复第二套字段规范：

    <项目>/deliver/payload/ch-NNN/
    ├── ch-NNN.txt             剥壳正文（#/**/表格符全部剥掉，段序不变）
    ├── ch-NNN.image-slots.md  图槽表（段 × Image N × 图号 × 资产 × 控制什么）
    └── ch-NNN.manifest.json   清单（segments/subjects/images/counts，h3-payload@1）

口径：
  · 唯一输入 = `prompts/ch-NNN.md`（没编译先跑 `drama.py apply`）。
  · 解析只认 `build_h3.render` 写出的结构（`## 参考图投喂清单` 表、`## 段 N · Xs`、
    `Image N = 图号 (字母)`、`<Subject N> is 字母`）；结构对不上就报错，不猜。
  · 本脚本与剪映/FCPXML/SRT 导出并列，不替代（`references/delivery-layers.md`）。

用法（内部模块：由 `studio export script` / Web 导出调用，不再提供模块级 CLI）：
    (内部) export_payload.main(["--project", "<项目目录>", "--chapter", "<章号>"])
    (内部) export_payload.main(["--project", "<项目目录>", "--chapter", "<章号>", "--stdout"])
    (内部) export_payload.main(["--self-test"])

退出码：0 成功 · 2 用法错误或缺编译产物
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

PAYLOAD_SCHEMA = "h3-payload@1"
PROMPT_REL = os.path.join("prompts", "ch-%03d.md")
OUT_DIR_REL = os.path.join("deliver", "payload", "ch-%03d")

_RE_HEADER = re.compile(r"^#{1,6}\s*")
_RE_SEG = re.compile(r"^##\s*段\s*(\d+)\s*·\s*([0-9.]+)s\s*$")
_RE_IMAGE_DEF = re.compile(r"\bImage\s*(\d+)\s*=\s*([A-Z][A-Z0-9-]*)\s*\((\w+)\)")
_RE_SUBJECT_DEF = re.compile(r"<Subject\s*(\d+)>\s*is\s*(\w+)\s*,")
_RE_TABLE_ROW = re.compile(r"^\s*\|(.+)\|\s*$")
_RE_SLOTS_HEADER = re.compile(r"^##\s*参考图投喂清单")
_RE_BOLD = re.compile(r"\*\*([^*]+)\*\*")
_RE_ITALIC = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_RE_CODE = re.compile(r"`([^`]*)`")
_RE_BRACKET_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_RE_TIMECODE = re.compile(r"^At\s+[0-9:.]+")


def strip_markdown(text: str) -> str:
    """剥壳：去 Markdown 符号，保正文。段标题保留文字（客户端靠它分段）。

    规则（按行处理，正文行逐字保留）：
      · `#`/`##` 标题 → 只留文字；`> ` 引用 → 只留文字；
      · `**粗**`/`*斜*`/`` `码` ``/`[文字](链接)` → 只留文字；
      · 表格行 `| a | b |` → `a ｜ b`；`|---|` 分隔行 → 丢弃；
      · `---` 水平线 → 丢弃；连续 ≥2 空行压成 1 行。
    """
    out: List[str] = []
    blank = 0
    for raw in str(text or "").splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if stripped in ("---", "***", "___"):
            continue
        if _RE_TABLE_ROW.match(stripped) and set(stripped) <= set("|-: "):
            continue
        line = _RE_HEADER.sub("", line)
        line = re.sub(r"^>\s?", "", line)
        line = _RE_BRACKET_LINK.sub(r"\1", line)
        line = _RE_BOLD.sub(r"\1", line)
        line = _RE_ITALIC.sub(r"\1", line)
        line = _RE_CODE.sub(r"\1", line)
        m = _RE_TABLE_ROW.match(line.strip())
        if m:
            cells = [c.strip() for c in m.group(1).split("|")]
            line = " ｜ ".join(c for c in cells if c)
        if not line.strip():
            blank += 1
            if blank >= 2:
                continue
            out.append("")
            continue
        blank = 0
        out.append(line)
    return "\n".join(out).strip() + "\n"


def _split_sections(body: List[str]) -> Dict[str, str]:
    """`[section]` 标记行 → {节名: 正文}；标记外的行归 "preamble"。"""
    sections: Dict[str, List[str]] = {}
    current = "preamble"
    for line in body:
        m = re.match(r"^\[([a-z_]+)\]\s*$", line.strip())
        if m:
            current = m.group(1)
            sections.setdefault(current, [])
            continue
        sections.setdefault(current, []).append(line)
    return {k: "\n".join(v).strip() for k, v in sections.items()}


def parse_payload(compiled_text: str) -> Dict[str, Any]:
    """编译产物 → 结构化载荷。结构对不上 → ValueError（报错不猜）。"""
    text = str(compiled_text or "")
    if not text.strip():
        raise ValueError("编译产物为空")
    lines = text.splitlines()

    images: List[Dict[str, str]] = []
    slots_header_seen = False
    for line in lines:
        if _RE_SLOTS_HEADER.match(line):
            slots_header_seen = True
            continue
        if slots_header_seen:
            m = _RE_TABLE_ROW.match(line.strip())
            if m and set(line.strip()) - set("|-: "):
                cells = [c.strip() for c in m.group(1).split("|") if c.strip()]
                if len(cells) == 5 and cells[0] != "段":
                    images.append({"segment": cells[0], "image": cells[1],
                                   "code": cells[2], "name": cells[3],
                                   "controls": cells[4]})
                continue
            if line.strip() and not line.strip().startswith("|"):
                slots_header_seen = False

    seg_starts: List[Tuple[int, int, float]] = []
    for i, line in enumerate(lines):
        m = _RE_SEG.match(line.strip())
        if m:
            seg_starts.append((i, int(m.group(1)), float(m.group(2))))
    if not seg_starts:
        raise ValueError("编译产物里拆不出段（缺「## 段 N · Xs」标题）——请先在分镜工作台编译分镜")

    segments: List[Dict[str, Any]] = []
    for idx, (start, num, seconds) in enumerate(seg_starts):
        end = seg_starts[idx + 1][0] if idx + 1 < len(seg_starts) else len(lines)
        body = lines[start + 1:end]
        sections = _split_sections(body)
        letter_to_code: Dict[str, str] = {}
        for chunk in re.split(r"[;\n]", sections.get("subject_definitions", "")):
            im = _RE_IMAGE_DEF.search(chunk)
            if im:
                letter_to_code[im.group(3)] = im.group(2)
        subjects: List[Dict[str, str]] = []
        for line in sections.get("subject_definitions", "").splitlines():
            sm = _RE_SUBJECT_DEF.search(line)
            if sm:
                letter = sm.group(2)
                subjects.append({"subject": "Subject %s" % sm.group(1),
                                 "code": letter_to_code.get(letter, ""),
                                 "image": "Image %s" % sm.group(1)})
        shot_count = sum(1 for line in body if re.match(r"^\[Shot\s*\d+\]", line.strip()))
        segments.append({
            "index": num,
            "seconds": seconds,
            "subjects": subjects,
            "shot_count": shot_count,
            "sections": {k: v for k, v in sections.items()
                         if k in ("summary", "detailed_description",
                                  "overall_soundscape", "non_diegetic_music")},
        })
    return {"images": images, "segments": segments}


def build_manifest(chapter: int, parsed: Dict[str, Any], prompt_rel: str,
                   out_rel_dir: str) -> Dict[str, Any]:
    seg = parsed["segments"]
    return {
        "schema": PAYLOAD_SCHEMA,
        "chapter": int(chapter),
        "counts": {
            "segments": len(seg),
            "images": len(parsed["images"]),
            "shots": sum(s["shot_count"] for s in seg),
        },
        "images": parsed["images"],
        "segments": seg,
        "files": {
            "prompt_md": prompt_rel.replace("\\", "/"),
            "plain_text": (out_rel_dir + "/ch-%03d.txt" % int(chapter)).replace("\\", "/"),
            "image_slots": (out_rel_dir + "/ch-%03d.image-slots.md" % int(chapter)).replace("\\", "/"),
        },
    }


def render_slots_md(images: List[Dict[str, str]]) -> str:
    out = ["# 图槽表（conditions 按此顺序逐段放图；图不进 prompt 正文）", "",
           "| 段 | Image N | 图号 | 资产 | 控制什么 |",
           "|---|---|---|---|---|"]
    for row in images:
        out.append("| %s | %s | %s | %s | %s |" % (
            row["segment"], row["image"], row["code"], row["name"], row["controls"]))
    return "\n".join(out) + "\n"


def export_payload_files(project: str, chapter: int, out_dir: Optional[str] = None,
                         prompt_text: Optional[str] = None) -> Dict[str, str]:
    """→ 写三件产物，返回 {file: 路径}。prompt_text 仅自测注入用。"""
    try:
        chapter_num = int(chapter)
    except (TypeError, ValueError):
        raise ValueError("章号必须是整数：%r" % (chapter,))
    prompt_fp = os.path.join(project, PROMPT_REL % chapter_num)
    if prompt_text is None:
        if not os.path.isfile(prompt_fp):
            raise FileNotFoundError(
                "缺编译产物 %s——请先在分镜工作台编译 %s 第 %d 章"
                % (prompt_fp, project, chapter_num))
        with open(prompt_fp, encoding="utf-8") as f:
            prompt_text = f.read()
    parsed = parse_payload(prompt_text)
    plain = strip_markdown(prompt_text)
    if not out_dir:
        out_dir = os.path.join(project, OUT_DIR_REL % chapter_num)
    os.makedirs(out_dir, exist_ok=True)
    rel_dir = os.path.relpath(out_dir, project).replace("\\", "/")
    prompt_rel = os.path.relpath(prompt_fp, project).replace("\\", "/")

    manifest = build_manifest(chapter_num, parsed, prompt_rel, rel_dir)
    manifest["generated_at"] = __import__("time").strftime("%Y-%m-%dT%H:%M:%S")

    outs = {
        "plain_text": os.path.join(out_dir, "ch-%03d.txt" % chapter_num),
        "image_slots": os.path.join(out_dir, "ch-%03d.image-slots.md" % chapter_num),
        "manifest": os.path.join(out_dir, "ch-%03d.manifest.json" % chapter_num),
    }
    with open(outs["plain_text"], "w", encoding="utf-8", newline="\n") as f:
        f.write(plain)
    with open(outs["image_slots"], "w", encoding="utf-8", newline="\n") as f:
        f.write(render_slots_md(parsed["images"]))
    with open(outs["manifest"], "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return outs


# ─────────────── 自检（零网络、零项目依赖） ───────────────
_SAMPLE = """# 第 1 章 · H3 镜头提示词（studio_core 编译产物）

> 由分镜编译器从真源编译。**禁止手改**。

## 参考图投喂清单（conditions 按此顺序逐段放图）

| 段 | Image N | 图号 | 资产 | 控制什么 |
|---|---|---|---|---|
| 1 | Image 1 | CHR-001 | 叶飞 | 脸型骨相、发型、服制 |
| 1 | Image 2 | SCN-001 | 紫竹林 | 空间结构 |
| 2 | Image 1 | CHR-001 | 叶飞 | 脸型骨相、发型、服制 |

## 段 1 · 12s

[subject_definitions]
Image 1 = CHR-001 (A); Image 2 = SCN-001 (B).
<Subject 1> is A, Ye Fei: a 25-year-old Chinese man.
<Subject 2> is B, The location: purple bamboo grove.

[summary]
ye fei trains by slashing purple bamboo.

[detailed_description]
Stylized next-gen game CG.
[Shot 1] A medium shot of <Subject 1>, centred in frame.
[Shot 2] At 00:04.000, the camera cuts to a close shot.

[overall_soundscape]
bamboo blade strikes

[non_diegetic_music]
low tension strings

## 段 2 · 11s

[subject_definitions]
Image 1 = CHR-001 (A).
<Subject 1> is A, Ye Fei.

[summary]
second segment.

[detailed_description]
[Shot 1] A medium shot of <Subject 1>.

[overall_soundscape]
wind

[non_diegetic_music]
strings
"""


def cmd_selftest(_args: Any = None) -> int:
    import tempfile
    parsed = parse_payload(_SAMPLE)
    assert len(parsed["segments"]) == 2, parsed["segments"]
    assert parsed["segments"][0]["seconds"] == 12.0
    assert parsed["segments"][0]["shot_count"] == 2
    subs = parsed["segments"][0]["subjects"]
    assert [s["code"] for s in subs] == ["CHR-001", "SCN-001"], subs
    assert [s["subject"] for s in subs] == ["Subject 1", "Subject 2"], subs
    assert [row["code"] for row in parsed["images"]] == ["CHR-001", "SCN-001", "CHR-001"]

    plain = strip_markdown(_SAMPLE)
    assert "#" not in plain.splitlines()[0], plain.splitlines()[0]
    assert "**" not in plain and "|" not in plain, "剥壳不允许残留 Markdown 符号"
    assert "叶飞 ｜ 脸型骨相" in plain, "表格行应转为 ｜ 连接"
    assert "由分镜编译器从真源编译。禁止手改。" in plain, plain
    assert "At 00:04.000" in plain, "正文行逐字保留"
    assert "\n\n\n" not in plain

    with tempfile.TemporaryDirectory() as td:
        project = os.path.join(td, "proj")
        os.makedirs(os.path.join(project, "prompts"), exist_ok=True)
        fp = os.path.join(project, "prompts", "ch-001.md")
        with open(fp, "w", encoding="utf-8", newline="\n") as f:
            f.write(_SAMPLE)
        outs = export_payload_files(project, 1)
        assert all(os.path.isfile(p) for p in outs.values()), outs
        manifest = json.load(open(outs["manifest"], encoding="utf-8"))
        assert manifest["schema"] == PAYLOAD_SCHEMA
        assert manifest["chapter"] == 1
        assert manifest["counts"] == {"segments": 2, "images": 3, "shots": 3}, manifest["counts"]
        assert manifest["files"]["prompt_md"] == "prompts/ch-001.md"
        assert "deliver/payload/ch-001" in manifest["files"]["plain_text"]
        txt = open(outs["plain_text"], encoding="utf-8").read()
        assert txt == strip_markdown(_SAMPLE)
        slots = open(outs["image_slots"], encoding="utf-8").read()
        assert slots.count("| 1 |") == 2 and "CHR-001" in slots
        # 缺编译产物必须报出来（不许静默空转）
        try:
            export_payload_files(project, 2)
            raise AssertionError("缺 prompts/ch-002.md 应当报错")
        except FileNotFoundError:
            pass
        # 结构不符不许猜：没有段标题就报错
        try:
            parse_payload("# 只有标题没有段")
            raise AssertionError("拆不出段应当报错")
        except ValueError:
            pass

    print("✓ export_payload.py 自检通过（段/主体/图槽解析 / 剥壳无 Markdown 残留 / "
          "三件产物落盘 / 缺产物与坏结构报错 / JSON 清单可读）")
    return 0


def main(argv: List[str] = None) -> int:
    parser = argparse.ArgumentParser(
        description="平台无关 H3 交付载荷：剥壳 .txt + 图槽表 + 清单 JSON")
    parser.add_argument("--project", help="项目目录")
    parser.add_argument("--chapter", type=int, help="章号")
    parser.add_argument("--out", help="输出目录（缺省 <项目>/deliver/payload/ch-NNN/）")
    parser.add_argument("--stdout", action="store_true", help="剥壳正文打到 stdout（不落盘也落盘）")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        return cmd_selftest()
    if not args.project or not args.chapter:
        parser.print_help()
        return 2
    try:
        outs = export_payload_files(args.project, args.chapter, out_dir=args.out)
    except (FileNotFoundError, ValueError) as exc:
        print("✗ %s" % exc, file=sys.stderr)
        return 2
    if args.stdout:
        with open(outs["plain_text"], encoding="utf-8") as f:
            sys.stdout.write(f.read())
    for key in ("plain_text", "image_slots", "manifest"):
        print("✓ %s → %s" % (key, outs[key]))
    return 0
