# -*- coding: utf-8 -*-
"""从重出后的项目资产里切出「第 5 轮对拍」的四块投喂文本，逐块记 sha256。

    python tests/fixtures/casting-probe/make_round5.py --project <项目目录> [--角色 叶飞]

为什么要有这个脚本（判据见 `references/casting-evidence.md` §三·A 第 5 轮那一格）：
第 1-4 轮每次都是「跑完才想起来没留输入文本的哈希」，于是那一格永远无法被复核。
这个脚本把投喂文本落盘 + 记哈希放在**跑图之前**，跑完只填打分，不用再猜投的是什么。

剥掉围栏里的 `【中文 · 豆包】` / `【英文 · Gemini】` 路由标签行是刻意的：那一行是
交付稿用来分块的，不是给模型的画面语言（`cast_lock.fenced_blocks` 的中英正则天然不带它）。
哈希记的是**文件里这几百字节的逐字**，也就是你复制去投的那一份。
"""
import argparse
import hashlib
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import cast_lock  # noqa: E402

OUT = os.path.join(HERE, "round5")
# 小节标题 → 变体名。两条都要：这一轮测的就是「同一条记录，两种块序」。
SECTIONS = (("### 母图提示词（", "master"),
            ("### 母图提示词 · 写实定妆档", "photo"))


def blocks_for_char(section_text):
    """→ {('master'|'photo', 'zh'|'en'): 投喂正文}（围栏内的逐字，不含路由标签行）。"""
    got = {}
    for heading, kind in SECTIONS:
        i = section_text.find(heading)
        if i < 0:
            continue
        nxt = section_text.find("### ", i + len(heading))
        body = section_text[i:nxt if nxt > 0 else len(section_text)]
        for lang, blk in cast_lock.fenced_blocks(body):
            got[(kind, lang)] = blk.strip()
    return got


def slug(name):
    return re.sub(r"[^0-9A-Za-z]+", "", name) or name


def main():
    ap = argparse.ArgumentParser(description="切出第 5 轮对拍的投喂文本并记 sha256")
    ap.add_argument("--project", required=True, help="项目目录（含 assets/人物提示词.md）")
    ap.add_argument("--角色", "--char", dest="char", default="", help="只要这个角色，默认全出")
    a = ap.parse_args()

    asset = os.path.join(a.project, "assets", "人物提示词.md")
    if not os.path.exists(asset):
        print(f"✗ 找不到 {asset}（先跑 build_assets / cast_lock 重出资产）")
        return 1
    text = open(asset, encoding="utf-8").read()
    os.makedirs(OUT, exist_ok=True)

    rows = []
    for sec in re.split(r"(?m)^## 角色：", text)[1:]:
        name = sec.splitlines()[0].strip()
        if a.char and a.char not in name:
            continue
        got = blocks_for_char(sec)
        missing = {("master", "zh"), ("master", "en"), ("photo", "zh"), ("photo", "en")} - set(got)
        if missing:
            print(f"✗ 「{name}」缺 {'、'.join(f'{k}-{l}' for k, l in sorted(missing))}"
                  "——四块不齐就没法做同语言对照，别投")
            return 1
        for (kind, lang), body in sorted(got.items()):
            fn = f"{slug(name)}-{kind}-{lang}.txt"
            with open(os.path.join(OUT, fn), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(body + "\n")
            blob = (body + "\n").encode("utf-8")
            rows.append((name, kind, lang, fn, len(blob), hashlib.sha256(blob).hexdigest()))

    if not rows:
        print(f"✗ 没有角色「{a.char}」，台账里的名字见资产文件的 `## 角色：` 行")
        return 1

    man = ["# 第 5 轮投喂文本（跑图前登记）", "",
           f"来源资产：`{os.path.abspath(asset)}`",
           "切法：`### 母图提示词（主档）` 与 `### 母图提示词 · 写实定妆档` 各自的中英围栏块，"
           "剥掉 `【…】` 路由标签行。**哈希 = 下面这个文件的逐字**，投的就是它。", "",
           "| 角色 | 档 | 语言 | 文件 | 字节 | sha256 |", "|---|---|---|---|---|---|"]
    man += [f"| {n} | {k} | {l} | `{fn}` | {size} | `{sha}` |"
            for n, k, l, fn, size, sha in rows]
    man += ["", "判读与跑法见 `references/casting-evidence.md` §三·A「第 5 轮要加的一格」。", ""]
    with open(os.path.join(OUT, "manifest.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(man))

    for n, k, l, fn, size, sha in rows:
        print(f"  {fn:<28} {size:>5} B  sha256 {sha[:12]}…")
    print(f"✓ {len(rows)} 块落盘 → {OUT}（含 manifest.md）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
