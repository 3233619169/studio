#!/usr/bin/env python3
"""export_script.py — 工作稿 → 行业标准剧本格式（纯标准库）

工作稿带【动作】这类标记是为了机检。交给导演/演员时要转成行业惯例：
  【场景】玄天宗 · 杂役峰 · 紫竹林 · 破晓 · 外  →  1、外景  玄天宗·杂役峰·紫竹林  破晓
  【动作】……                                     →  　　……（去标记，缩进）
  【集末钩子】……                                 →  收进「编剧备注」，不进正文
  【转场】……                                     →  转场：……

用法：
    python export_script.py scripts/ep-001-010.md
    python export_script.py scripts/ --out 交付稿.md
    python export_script.py --self-test
"""

import argparse
import glob
import os
import re
import sys

# 剧本格式契约唯一真源在同目录 drama_format.py；内置 python 的脚本模式 sys.path 不含脚本目录。
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from drama_format import DIALOGUE_RE, EP_RE      # noqa: E402

# Windows GBK 控制台/管道没有 ✓✗⚠⛔，重定向输出会 UnicodeEncodeError——统一转 UTF-8（3.7+）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCENE_RE = re.compile(r"^【\s*场景\s*】\s*(.+)$")
ACTION_RE = re.compile(r"^【\s*动作\s*】\s*(.+)$")
HOOK_RE = re.compile(r"^【\s*集末钩子\s*】\s*(.+)$")
TRANS_RE = re.compile(r"^【\s*转场\s*】\s*(.+)$")
SUB_RE = re.compile(r"^【\s*字幕\s*】\s*(.+)$")
SHOT_RE = re.compile(r"^【\s*镜\s*(\d{1,3})\s*】\s*(.+)$")
INDENT = "　　"


def parse_scene(text):
    """地点路径 · 时间 · 内/外（可选括号注解）

    地点可以多级（玄天宗 · 杂役峰 · 紫竹林），末位是内外，倒数第二位是时间。
    """
    note = ""
    m = re.search(r"[（(]([^）)]*)[）)]\s*$", text)
    if m:
        note = m.group(1).strip()
        text = text[:m.start()].strip()
    parts = [p.strip() for p in re.split(r"[·・]", text) if p.strip()]
    if not parts:
        return "", "", "", note
    if len(parts) >= 3 and parts[-1] in ("内", "外"):
        return "·".join(parts[:-2]), parts[-2], parts[-1], note
    if len(parts) >= 2:
        return "·".join(parts[:-1]), parts[-1], "", note
    return parts[0], "", "", note


def parse(text):
    """→ [{num, title, hook, scenes:[{place,time,inout,note,elements:[(kind,...)]}]}]"""
    episodes = []
    ep = scene = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue

        m = EP_RE.match(line)
        if m:
            ep = {"num": int(m.group("num")), "title": (m.group("title") or "").strip(),
                  "hook": None, "scenes": []}
            episodes.append(ep)
            scene = None
            continue
        if ep is None:
            continue

        m = HOOK_RE.match(line)
        if m:
            ep["hook"] = m.group(1)
            continue

        m = SCENE_RE.match(line)
        if m:
            place, time_, inout, note = parse_scene(m.group(1))
            scene = {"place": place, "time": time_, "inout": inout,
                     "note": note, "elements": []}
            ep["scenes"].append(scene)
            continue

        if scene is None:          # 场景头之前的内容，忽略
            continue

        m = SHOT_RE.match(line)
        if m:
            spec = re.sub(r"\s*[｜|]\s*", " · ", m.group(2))
            spec = re.sub(r"(\d+(?:\.\d+)?)s", r"\1秒", spec)
            scene["elements"].append(("shot", int(m.group(1)), spec))
            continue

        m = ACTION_RE.match(line)
        if m:
            scene["elements"].append(("action", m.group(1)))
            continue
        m = TRANS_RE.match(line)
        if m:
            scene["elements"].append(("trans", m.group(1)))
            continue
        m = SUB_RE.match(line)
        if m:
            scene["elements"].append(("sub", m.group(1)))
            continue
        m = DIALOGUE_RE.match(line)
        if m:
            # pre = `（画外）/（心声）/（电话）`，写在名字前面。导出脚本是「读进来再写回去」的，
            # 丢掉它等于把口型态改了——回收的剧本会变成开口台词。
            scene["elements"].append(("dialogue", m.group("speaker"), m.group("tone") or "",
                                      m.group("line"), m.group("pre") or ""))
            continue
        scene["elements"].append(("action", line))
    return episodes


def render(episodes):
    out = []
    for ep in episodes:
        out.append("")
        out.append(f"{'=' * 10}  第 {ep['num']} 集  {ep['title']}  {'=' * 10}")
        out.append("")
        for i, sc in enumerate(ep["scenes"], 1):
            if i > 1:
                out.append("")
            prefix = {"内": "内景", "外": "外景"}.get(sc["inout"], "内景")
            tail = f"（{sc['note']}）" if sc["note"] else ""
            out.append(f"{i}、{prefix}  {sc['place']}  {sc['time']}{tail}".rstrip())
            speakers = [e[1] for e in sc["elements"] if e[0] == "dialogue"]
            if speakers:
                out.append(f"人物：{'、'.join(dict.fromkeys(speakers))}")
            out.append("")
            prev = None
            for e in sc["elements"]:
                if e[0] == "shot":
                    if prev == "dialogue":
                        out.append("")
                    out.append(f"{INDENT}〔镜 {e[1]}〕{e[2]}")
                    out.append("")
                elif e[0] == "action":
                    if prev == "dialogue":      # 台词后接动作，空一行
                        out.append("")
                    out.append(f"{INDENT}{e[1]}")
                    out.append("")
                elif e[0] == "dialogue":
                    out.append(f"{e[4]}{e[1]}{e[2]}：{e[3]}")
                elif e[0] == "trans":
                    out.append(f"【转场】{e[1]}")
                    out.append("")
                elif e[0] == "sub":
                    if prev == "dialogue":
                        out.append("")
                    out.append(f"{INDENT}字幕：{e[1]}")
                    out.append("")
                prev = e[0]
        if ep["hook"]:
            out.append("")
            out.append(f"〔编剧备注 · 不入正文〕本集钩子：{ep['hook']}")
            out.append("")

    lines = []
    for l in out:
        if l == "" and lines and lines[-1] == "":
            continue
        lines.append(l)
    return "\n".join(lines).strip() + "\n"


def convert(text):
    return render(parse(text))


def main():
    p = argparse.ArgumentParser(description="工作稿 → 行业标准剧本格式")
    p.add_argument("path", nargs="?", help="工作稿文件或目录（不传则取 --project 下的 scripts/）")
    p.add_argument("--project", help="项目目录：给了它就能省掉 path")
    p.add_argument("--out", help="输出文件（默认打印到终端）")
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args()

    if args.self_test:
        src = """## 第 3 集 · 台阶

【场景】玄天宗 · 杂役峰 · 紫竹林 · 破晓 · 外

【镜 1】大全景 ｜ 缓推 ｜ 4s
【动作】雾贴地走。一道剑光挑起。

叶飞（咬牙）：一个月！

张超：找死！

【转场】叠化

【场景】山村 · 夜 · 外（闪回 · 八年前）

【动作】火。屋梁塌下来。

村长：不管发生任何情况，都不能出来！

【字幕】玄天宗

【集末钩子】他抬起头。
"""
        got = convert(src)
        assert "第 3 集" in got, "集头丢失"
        assert "1、外景  玄天宗·杂役峰·紫竹林  破晓" in got, f"多级地点解析错误：\n{got}"
        assert "2、外景  山村  夜（闪回 · 八年前）" in got, f"闪回解析错误：\n{got}"
        assert "人物：叶飞、张超" in got, f"人物行缺失或顺序错：\n{got}"
        # 人物行必须紧跟场景头
        lines = [l for l in got.splitlines() if l.strip()]
        idx = next(i for i, l in enumerate(lines) if l.startswith("1、"))
        assert lines[idx + 1].startswith("人物："), "人物行未紧跟场景头"
        assert "【动作】" not in got, "动作标记未去除"
        assert "　　雾贴地走" in got, "动作未缩进"
        assert "〔镜 1〕大全景 · 缓推 · 4秒" in got, f"分镜行未转换：\n{got}"
        assert "【镜" not in got, "分镜标记未去除"
        assert "【转场】叠化" in got, "转场未保留"
        assert "字幕：玄天宗" in got, "画内字幕未转换"
        assert "叶飞（咬牙）：一个月！" in got, "台词丢失"
        assert "本集钩子：他抬起头。" in got, "钩子未收进备注"
        assert "【集末钩子】" not in got, "钩子仍在正文"
        assert "【场景】" not in got, "场景标记未去除"
        print("✓ self-test 通过（集头/多级地点/闪回/人物行/去标记/缩进/转场/字幕/钩子归档）")
        return 0

    if not args.path:
        if args.project:
            args.path = os.path.join(args.project, "scripts")
        else:
            p.print_help()
            return 2
    if not os.path.exists(args.path):
        print(f"✗ 路径不存在：{args.path}", file=sys.stderr)
        return 2

    files = sorted(glob.glob(os.path.join(args.path, "ep-*.md"))) if os.path.isdir(args.path) else [args.path]
    chunks = []
    for fp in files:
        if not os.path.isfile(fp):
            print(f"✗ 文件不存在：{fp}", file=sys.stderr)
            return 2
        with open(fp, encoding="utf-8", errors="replace") as f:
            chunks.append(convert(f.read()))

    text = "\n".join(chunks)
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print(f"✓ 已导出：{args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
