#!/usr/bin/env python3
"""export_shotlist.py — 工作稿 → 行业标准分镜表（纯标准库）

分镜表是短剧/漫剧工业里给剪辑、统筹、配音、后期对轨的标配交付物
（镜号/景别/运镜/时长/画面/台词逐列对齐）。剧本是给人读的，分镜表是对轨用的，两者都要。

用法：
    python export_shotlist.py scripts/ep-001-003.md              # 打印 markdown 分镜表
    python export_shotlist.py scripts/ --out 分镜表.md           # 写文件
    python export_shotlist.py scripts/ --csv 分镜表.csv          # 另存 CSV（剪辑软件友好）
    python export_shotlist.py scripts/ --srt 字幕/               # 另存 SRT（多集按集输出）
    python export_shotlist.py --self-test
"""

import argparse
import csv
import glob
import os
import re
import sys
import tempfile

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
TRANS_RE = re.compile(r"^【\s*转场\s*】")
SHOT_RE = re.compile(r"^【\s*镜\s*(\d{1,3})\s*】\s*(.+)$")


def parse(text):
    """→ [{num,title,hook,scenes:[{head,shots:[{no,segs,actions,lines}]}]}]"""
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
            scene = {"head": m.group(1).strip(), "shots": []}
            ep["scenes"].append(scene)
            continue
        if scene is None:
            continue
        m = SHOT_RE.match(line)
        if m:
            segs = [s.strip() for s in re.split(r"[｜|]", m.group(2)) if s.strip()]
            scene["shots"].append({"no": int(m.group(1)), "segs": segs,
                                   "actions": [], "lines": []})
            continue
        if TRANS_RE.match(line):
            continue                      # 转场标记不进分镜表（表格列里没有它的位置）
        m = ACTION_RE.match(line)
        if m:
            if scene["shots"]:
                scene["shots"][-1]["actions"].append(m.group(1))
            continue
        m = DIALOGUE_RE.match(line)
        if m:
            if scene["shots"]:
                # pre（`（画外）`/`（心声）`/`（电话）`）必须原样带进表格：口型态只写在名字前面，
                # 丢掉它，配音单就会把心声当开口台词录（和装配器漏 pre 是同一个坑）。
                scene["shots"][-1]["lines"].append(
                    f"{m.group('pre') or ''}{m.group('speaker')}{m.group('tone')}：{m.group('line')}")
            continue
        if scene["shots"]:                     # 散句归入最近一镜的动作
            scene["shots"][-1]["actions"].append(line)
    return episodes


def empty_shot_episodes(episodes):
    """没有【镜】行的集号：分镜表无法成表，必须显式报错而不是导出空表。"""
    return [ep["num"] for ep in episodes if not any(sc["shots"] for sc in ep["scenes"])]


def dur_text(segs):
    for s in reversed(segs):
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|S|秒)", s)
        if m:
            return f"{m.group(1)}s"
    return "—"


def render_md(episodes):
    out = ["# 分镜表", ""]
    for ep in episodes:
        title = f"第 {ep['num']} 集 · {ep['title']}" if ep["title"] else f"第 {ep['num']} 集"
        out += [f"## {title}", ""]
        out.append("| 镜号 | 场景 | 景别/角度 | 运镜 | 时长 | 画面/动作 | 台词 |")
        out.append("|---|---|---|---|---|---|---|")
        total = 0.0
        for sc in ep["scenes"]:
            for sh in sc["shots"]:
                segs = sh["segs"]
                size = segs[0] if segs else "—"
                cam = segs[1] if len(segs) > 1 else "—"
                dm = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|S|秒)", " ｜ ".join(segs))
                if dm:
                    total += float(dm.group(1))
                action = "；".join(sh["actions"]) or "—"
                dialogue = "／".join(sh["lines"]) or "—"
                out.append(f"| {sh['no']} | {sc['head']} | {size} | {cam} | "
                           f"{dur_text(segs)} | {action} | {dialogue} |")
        out += ["", f"**镜头 {sum(len(sc['shots']) for sc in ep['scenes'])} 个 · "
                f"合计 {total:.0f}s**", ""]
        if ep["hook"]:
            out += [f"**集末钩子**：{ep['hook']}", ""]
    return "\n".join(out).strip() + "\n"


def render_csv(episodes):
    rows = [["集", "镜号", "场景", "景别/角度", "运镜", "时长", "画面/动作", "台词"]]
    for ep in episodes:
        for sc in ep["scenes"]:
            for sh in sc["shots"]:
                segs = sh["segs"]
                rows.append([ep["num"], sh["no"], sc["head"],
                             segs[0] if segs else "", segs[1] if len(segs) > 1 else "",
                             dur_text(segs), "；".join(sh["actions"]),
                             "／".join(sh["lines"])])
    return rows


def write_csv(path, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:  # BOM：Excel 直开不乱码
        csv.writer(f).writerows(rows)


DEFAULT_SHOT_DUR = 2.5   # 没写时长的镜按 2.5 秒估，SRT 时间轴会标注为近似


def shot_duration(sh):
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|S|秒)", " ｜ ".join(sh["segs"]))
    return float(m.group(1)) if m else DEFAULT_SHOT_DUR


def srt_ts(sec):
    total = int(round(sec * 1000))
    h, total = divmod(total, 3600000)
    m, total = divmod(total, 60000)
    s, ms = divmod(total, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def subtitle_text(line):
    """SRT 只放台词本身：去掉「角色（画外）：」前缀，保留句内标点。"""
    for sep in ("：", ":"):
        if sep in line:
            return line.split(sep, 1)[1].strip()
    return line.strip()


def wrap_subtitle(text, width=18):
    """一句字幕最多两行；优先在靠近中点的标点处断，找不到再硬断。"""
    if len(text) <= width:
        return text
    mid = len(text) // 2
    cuts = [m.end() for m in re.finditer(r"[，。！？；、,.!?;]", text)]
    if cuts:
        pos = min(cuts, key=lambda p: abs(p - mid))
        if 0 < pos < len(text):
            return text[:pos].strip() + "\n" + text[pos:].strip()
    return text[:width] + "\n" + text[width:]


def render_srt(ep):
    """按镜时长把台词均分到镜内，生成 SRT。

    时间轴是近似值：剧本的镜时长是目标值，H3 成片可能±0.2s；
    字幕只用于对轨/校对，最终以剪辑时间线为准。
    """
    blocks, idx, cursor = [], 1, 0.0
    for sc in ep["scenes"]:
        for sh in sc["shots"]:
            dur = shot_duration(sh)
            lines = [subtitle_text(l) for l in sh["lines"]]
            lines = [l for l in lines if l]
            if lines:
                step = dur / len(lines)
                for i, text in enumerate(lines):
                    start = cursor + i * step
                    end = cursor + (i + 1) * step
                    blocks.append(f"{idx}\n{srt_ts(start)} --> {srt_ts(end)}\n{wrap_subtitle(text)}\n")
                    idx += 1
            cursor += dur
    return "\n".join(blocks)


def write_srt(path, episodes):
    """单集 + .srt 文件 → 写一个文件；否则按目录写 ep-NNN.srt。

    返回 (写出的路径列表, 字幕条数)；多集却给了 .srt 文件路径时返回 (None, 0)。
    """
    if len(episodes) > 1 and path.lower().endswith(".srt"):
        return None, 0
    if len(episodes) == 1 and path.lower().endswith(".srt"):
        srt = render_srt(episodes[0])
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(srt)
        return [path], srt.count(" --> ")
    os.makedirs(path, exist_ok=True)
    paths, cues = [], 0
    for ep in episodes:
        srt = render_srt(ep)
        fp = os.path.join(path, f"ep-{ep['num']:03d}.srt")
        with open(fp, "w", encoding="utf-8", newline="\n") as f:
            f.write(srt)
        paths.append(fp)
        cues += srt.count(" --> ")
    return paths, cues


def main():
    p = argparse.ArgumentParser(description="工作稿 → 分镜表")
    p.add_argument("path", nargs="?", help="工作稿文件或目录（不传则取 --project 下的 scripts/）")
    p.add_argument("--project", help="项目目录：给了它就能省掉 path")
    p.add_argument("--out", help="markdown 输出文件（默认打印）")
    p.add_argument("--csv", help="另存 CSV（utf-8-sig，Excel 直开）")
    p.add_argument("--srt", help="另存 SRT 字幕（多集给目录，按集输出 ep-NNN.srt）")
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args()

    if args.self_test:
        src = """## 第 1 集 · 试镜

【场景】竹坡 · 清晨 · 外

【镜 1】大全景 ｜ 缓推 ｜ 4s
【动作】雾压着地面。

【镜 2】特写 ｜ 固定 ｜ 3s
【动作】剑停在竹前。

叶飞：一个月。

【集末钩子】剑尖抬起。
"""
        eps = parse(src)
        got = render_md(eps)
        assert "| 1 |" in got and "| 2 |" in got, "镜号列缺失"
        assert "大全景" in got and "缓推" in got and "4s" in got, "景别/运镜/时长列缺失"
        assert "叶飞：一个月。" in got, "台词未归入所在镜"
        assert "合计 7s" in got, f"时长合计错误：\n{got}"
        assert "集末钩子" in got
        rows = render_csv(eps)
        assert rows[0] == ["集", "镜号", "场景", "景别/角度", "运镜", "时长", "画面/动作", "台词"]
        assert rows[2][5] == "3s" and rows[2][7] == "叶飞：一个月。", f"CSV 行错误：{rows[2]}"
        legacy = parse("## 第 2 集 · 旧稿\n\n【场景】竹坡 · 夜 · 外\n【动作】他抬头。\n")
        assert empty_shot_episodes(legacy) == [2], "旧格式（无镜行）应被判为不可导出"

        # SRT：第 1 镜 4s 无台词，第 2 镜 3s 一句 → 字幕从 4s 起，去角色名
        srt = render_srt(eps[0])
        assert "00:00:04,000 --> 00:00:07,000" in srt, f"SRT 时间轴应从 4s 起：\n{srt}"
        assert "一个月。" in srt and "叶飞" not in srt, f"SRT 应只留台词：\n{srt}"
        multi = parse("## 第 3 集 · 多台词\n\n【场景】屋内 · 夜 · 内\n\n"
                      "【镜 1】中景 ｜ 固定 ｜ 4s\n张三：第一句。\n李四：第二句。\n")
        msrt = render_srt(multi[0])
        assert "00:00:00,000 --> 00:00:02,000" in msrt and \
               "00:00:02,000 --> 00:00:04,000" in msrt, f"同镜两句应均分 4s：\n{msrt}"
        nodur = parse("## 第 4 集 · 无时长\n\n【场景】屋 · 夜 · 内\n\n"
                      "【镜 1】中景 ｜ 固定\n甲：嗨。\n")
        assert "00:00:00,000 --> 00:00:02,500" in render_srt(nodur[0]), "缺时长应回退 2.5s"
        assert "\n" in wrap_subtitle("字" * 40), "长句应折成两行"
        with tempfile.TemporaryDirectory() as td:
            paths, cues = write_srt(td, eps)
            assert len(paths) == 1 and os.path.exists(paths[0]) and cues == 1, "多集目录导出失败"
            one = os.path.join(td, "one.srt")
            paths, cues = write_srt(one, eps)
            assert paths == [one] and cues == 1, "单集 .srt 文件导出失败"
            assert write_srt(one, eps + eps)[0] is None, "多集给单个 .srt 应拒写"
        print("✓ self-test 通过（表格列/台词归镜/时长合计/CSV/旧稿拒导/SRT 时间轴/均分/缺时长回退/折行/导出路径）")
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
    episodes = []
    for fp in files:
        if not os.path.isfile(fp):
            print(f"✗ 文件不存在：{fp}", file=sys.stderr)
            return 2
        with open(fp, encoding="utf-8", errors="replace") as f:
            episodes.extend(parse(f.read()))
    if not episodes:
        print("✗ 没有解析到任何集", file=sys.stderr)
        return 2
    bad = empty_shot_episodes(episodes)
    if bad:
        print(f"✗ 第 {bad[:6]} 集没有【镜】行，无法导出分镜表——"
              f"旧格式是梗概不是分镜，先按 script-format.md 补足逐镜再导", file=sys.stderr)
        return 2

    md = render_md(episodes)
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(md)
        print(f"✓ 已导出分镜表：{args.out}")
    else:
        print(md)
    if args.csv:
        write_csv(args.csv, render_csv(episodes))
        print(f"✓ 已导出 CSV：{args.csv}")
    if args.srt:
        paths, cues = write_srt(args.srt, episodes)
        if paths is None:
            print("✗ 多集导出 SRT 请给目录，不要给单个 .srt 文件", file=sys.stderr)
            return 2
        print(f"✓ 已导出 SRT：{len(paths)} 个文件 · {cues} 条字幕（时间轴为近似值，以剪辑时间线为准）")
        for fp in paths[:6]:
            print(f"  {fp}")
        if len(paths) > 6:
            print(f"  … 另有 {len(paths) - 6} 个")
    return 0


if __name__ == "__main__":
    sys.exit(main())


