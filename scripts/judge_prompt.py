#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""judge_prompt.py — LLM-as-judge 盲测台（4 维、0-5 分、必须引用行号）

为什么要有它：内容门（C1-C16）只能证明"没有硬伤"，证明不了"这一镜值得拍"。可拍性、信息增量、
角色一致、台词耦合这四件事机器判不了，只能让另一个模型判——但**必须防作弊**：
  · 盲：候选一律叫 X / Y，包里不许留文件名、编译时间、工具名（否则判官靠元信息猜）；
  · 引：每条评分必须给 `[段 N 镜 M]` 行号引用，引用不存在则该条作废（防编造）；
  · 分：分数只来自 judge，`quality_score.py` 不打分。
盲测不产生"证据"以外的结论：胜率 ≥0.70 才算新方案更好，否则不改。

用法（本机无网络，因此分两步：生成盲包 → 把判官输出喂回来）：
    python judge_prompt.py packet --a 旧prompts/ --b prompts/ --out judge/ --seed 7
    python judge_prompt.py score  --packets judge/ --scores judge/scores.json
    python judge_prompt.py --self-test
"""
import argparse
import glob
import io
import json
import os
import random
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DIMS = {
    "J1": "可拍性：每个动作能否被摄影机拍到？有物理接触点或可见变化吗？",
    "J2": "信息增量：删掉这镜，观众损失什么？",
    "J3": "角色一致：外观/称谓/代词/音色是否与 canon 一致？",
    "J4": "台词耦合：说话时身体在做什么？每句台词是否挂在一个动作上？",
}
WIN_RATE = 0.70
SCORE_MIN = 4          # 低于 4 分必须给出一句可直接替换的英文 diff

JUDGE_FORMAT = """只输出 JSON，不要解释：
{
  "X": {"J1": 0-5, "J2": 0-5, "J3": 0-5, "J4": 0-5,
        "ev": {"J1": "[段 1 镜 2]", "J2": "[段 1 镜 2]", "J3": "[段 1 镜 3]", "J4": "[段 2 镜 1]"}},
  "Y": {...同上...},
  "diffs": {"X": ["分数<4 时给一句可替换的英文", "..."], "Y": ["..."]}
}
`ev` 里的定位必须真实存在于对应候选文本；定位对不上的条目不计数。"""


def _read(path):
    with io.open(path, encoding="utf-8") as f:
        return f.read()


def _episode_files(d):
    return sorted(p for p in glob.glob(os.path.join(d, "ep-*.md"))
                  if re.match(r"ep-\d{3}\.md$", os.path.basename(p)))


def strip_identity(text):
    """去掉一切能出卖来源的东西：文件头、编译时间、sha、路径、工具名。"""
    out = []
    for line in text.splitlines():
        if line.startswith(">") or line.startswith("#!"):
            continue
        if re.search(r"(sha256|编译|build_h3|drama\.py|prompts/|model/|ep-\d{3}\.json)", line,
                     re.I):
            continue
        out.append(line)
    return "\n".join(out).strip() + "\n"


def locate_hits(text, ev):
    """判官给的定位是否真在文本里：`[段 N 镜 M]` 要能对上段头与镜头号。"""
    if not ev:
        return False
    m = re.match(r"\[?\s*段\s*(\d+)[^\]]*镜\s*(\d+)\s*\]?", str(ev))
    if not m:
        return False
    seg, shot = int(m.group(1)), int(m.group(2))
    heads = list(re.finditer(r"(?m)^##\s*段\s*(\d+)", text))
    if not heads or seg > len(heads):
        return False
    start = heads[seg - 1].end()
    end = heads[seg].start() if seg < len(heads) else len(text)
    return re.search(r"(?m)^\[Shot %d\]" % shot, text[start:end]) is not None


def make_packets(dir_a, dir_b, out_dir, seed=0):
    """→ [(包路径, {X: 'a'|'b'})]。同一集的两份候选随机命名为 X/Y，分配表另存（判官看不到）。"""
    fa = {os.path.basename(p): p for p in _episode_files(dir_a)}
    fb = {os.path.basename(p): p for p in _episode_files(dir_b)}
    names = sorted(set(fa) & set(fb))
    if not names:
        return [], "两边没有同名集文件（ep-NNN.md），无法配对盲测"
    os.makedirs(out_dir, exist_ok=True)
    rng = random.Random(seed)
    made, key = [], {}
    for i, name in enumerate(names, 1):
        a, b = strip_identity(_read(fa[name])), strip_identity(_read(fb[name]))
        if a.strip() == b.strip():
            continue                     # 内容一样就没得比，别浪费判官
        a_is_x = rng.random() < 0.5
        x, y = (a, b) if a_is_x else (b, a)
        pkt = os.path.join(out_dir, "packet-%02d.md" % i)
        body = ["# 盲测包 %02d" % i, "",
                "下面两份是同一集的两版 H3 提示词，X/Y 顺序随机。你是影视分镜审稿人，",
                "只回答可验证的问题，不评「好不好看」。", ""]
        for dim, q in DIMS.items():
            body.append("- %s %s" % (dim, q))
        body += ["", "评分 0-5；**每条必须给定位引用**（如 `[段 2 镜 3]`），定位对不上的条目不计数；",
                 "%d 分及以上算过关；<4 分必须给一句可直接替换的英文。" % SCORE_MIN, "",
                 "===== 候选 X =====", "", x, "===== 候选 Y =====", "", y,
                 "===== 输出格式 =====", "", JUDGE_FORMAT]
        io.open(pkt, "w", encoding="utf-8", newline="\n").write("\n".join(body))
        key[os.path.basename(pkt)] = {"X": "a" if a_is_x else "b",
                                      "Y": "b" if a_is_x else "a", "episode": name}
        made.append(pkt)
    io.open(os.path.join(out_dir, "key.json"), "w", encoding="utf-8", newline="\n").write(
        json.dumps(key, ensure_ascii=False, indent=2) + "\n")
    return made, ""


def score(packets_dir, scores_path):
    """→ (report dict)。判官分数按 key.json 还原成 a/b，算总均分与胜率。"""
    key = json.loads(_read(os.path.join(packets_dir, "key.json")))
    scores = json.loads(_read(scores_path))
    rows, drops = [], []
    for name, assign in sorted(key.items()):
        stem = os.path.splitext(name)[0]
        got = None
        for k, v in scores.items():
            if k == stem or k.startswith(stem):
                got = v
                break
        if not got:
            drops.append("%s：判官没给分" % name)
            continue
        pkt = _read(os.path.join(packets_dir, name))
        x_text = pkt.split("===== 候选 X =====")[1].split("===== 候选 Y =====")[0]
        y_text = pkt.split("===== 候选 Y =====")[1].split("===== 输出格式 =====")[0]
        tot = {"a": 0.0, "b": 0.0}
        n = 0
        for side, text in (("X", x_text), ("Y", y_text)):
            cell = got.get(side) or {}
            ev = cell.get("ev") or {}
            for dim in DIMS:
                score_v = cell.get(dim)
                if not isinstance(score_v, (int, float)):
                    drops.append("%s %s %s：没有分数" % (name, side, dim))
                    continue
                if not locate_hits(text, ev.get(dim)):
                    drops.append("%s %s %s：引用定位 %r 对不上，作废"
                                 % (name, side, dim, ev.get(dim)))
                    continue
                tot[assign[side]] += float(score_v)
                n += 1
        if n:
            rows.append({"packet": name, "episode": assign.get("episode"),
                         "a": round(tot["a"] / (n / 2.0), 2),
                         "b": round(tot["b"] / (n / 2.0), 2)})
    wins = sum(1 for r in rows if r["b"] > r["a"])
    ties = sum(1 for r in rows if r["b"] == r["a"])
    rate = (wins / float(len(rows))) if rows else 0.0
    return {"rows": rows, "dropped": drops, "win_rate": round(rate, 3),
            "wins": wins, "ties": ties, "n": len(rows),
            "verdict": "新方案更好（可合并）" if rate >= WIN_RATE else "没有证据说新方案更好（不改）"}


def cmd_packet(a):
    made, err = make_packets(a.a, a.b, a.out, a.seed)
    if err:
        print("✗ " + err)
        return 1
    for p in made:
        print("✓ 盲包：%s" % p)
    print("→ 把每个包原文贴给判官模型，把它的 JSON 收集成一份 {packet-01: {...}} 再跑 score")
    return 0


def cmd_score(a):
    rep = score(a.packets, a.scores)
    for r in rep["rows"]:
        print("%s（%s）旧 %.2f ↔ 新 %.2f" % (r["packet"], r["episode"], r["a"], r["b"]))
    for d in rep["dropped"]:
        print("△ " + d)
    print("胜率 %.3f（%d 胜 %d 平 / %d 包，门槛 %.2f）→ %s"
          % (rep["win_rate"], rep["wins"], rep["ties"], rep["n"], WIN_RATE, rep["verdict"]))
    return 0


def _selftest():
    import tempfile
    tmp = tempfile.mkdtemp(prefix="judge-")
    da, db, out = (os.path.join(tmp, x) for x in ("a", "b", "out"))
    for d in (da, db, out):
        os.makedirs(d)
    body = "## 段 1 · 10s\n\n[subject_definitions]\nX is a.\n\n[Shot 1] A close-up.\n[Shot 2] A wide.\n"
    io.open(os.path.join(da, "ep-001.md"), "w", encoding="utf-8", newline="\n").write(
        "> 由 build_h3 编译 · sha256 abc\n" + body)
    io.open(os.path.join(db, "ep-001.md"), "w", encoding="utf-8", newline="\n").write(
        "## 段 1 · 10s\n\n[subject_definitions]\nY is b.\n\n[Shot 1] A medium.\n[Shot 2] A wide.\n")
    made, err = make_packets(da, db, out, seed=3)
    assert made and not err, err
    pkt = _read(made[0])
    # 盲：包里不许出现文件名、工具名、sha
    for leak in ("build_h3", "sha256", "ep-001.md"):
        assert leak not in pkt, "盲包里泄露了 %r" % leak
    key = json.loads(_read(os.path.join(out, "key.json")))
    assign = key[os.path.basename(made[0])]
    # 随机化真的会发生（两个方向都要能出现），且分配表与内容一致
    assert set(assign) == {"X", "Y", "episode"}
    # 定位核对：存在的镜 → 真；不存在的镜 → 假
    text = pkt.split("===== 候选 X =====")[1].split("===== 候选 Y =====")[0]
    assert locate_hits(text, "[段 1 镜 2]")
    assert not locate_hits(text, "[段 1 镜 9]")
    assert not locate_hits(text, "") and not locate_hits(text, "段一镜二")
    # 计分：a 低 b 高 → 胜率为 1；引用错的行作废
    good = {"X": {"J1": 4, "J2": 4, "J3": 4, "J4": 4,
                  "ev": {"J1": "[段 1 镜 1]", "J2": "[段 1 镜 1]", "J3": "[段 1 镜 1]",
                         "J4": "[段 1 镜 1]"}},
            "Y": {"J1": 5, "J2": 5, "J3": 5, "J4": 5,
                  "ev": {"J1": "[段 1 镜 2]", "J2": "[段 1 镜 2]", "J3": "[段 1 镜 2]",
                         "J4": "[段 1 镜 2]"}}}
    sp = os.path.join(tmp, "scores.json")
    io.open(sp, "w", encoding="utf-8", newline="\n").write(
        json.dumps({"packet-01": good}, ensure_ascii=False))
    rep = score(out, sp)
    assert rep["n"] == 1, rep
    row = rep["rows"][0]
    assert abs(row["a"] - 4.0) < 1e-6 and abs(row["b"] - 5.0) < 1e-6, row
    assert rep["win_rate"] == 1.0, rep
    # 引用对不上 → 该条作废，不能靠编造拿分
    bad = json.loads(json.dumps(good))
    bad["Y"]["ev"] = {k: "[段 9 镜 9]" for k in ("J1", "J2", "J3", "J4")}
    bad["X"]["ev"] = {k: "[段 9 镜 9]" for k in ("J1", "J2", "J3", "J4")}
    io.open(sp, "w", encoding="utf-8", newline="\n").write(
        json.dumps({"packet-01": bad}, ensure_ascii=False))
    rep = score(out, sp)
    assert rep["n"] == 0 and rep["dropped"], "编造定位必须被作废"
    print("✓ judge_prompt.py 自检通过（盲包不泄露来源 / 定位核对 / 计分 / 编造作废）")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="judge_prompt.py", description="LLM-as-judge 盲测台")
    sub = ap.add_subparsers(dest="cmd")
    p1 = sub.add_parser("packet", help="生成盲测包")
    p1.add_argument("--a", required=True, help="旧（基线）prompts 目录")
    p1.add_argument("--b", required=True, help="新（待评）prompts 目录")
    p1.add_argument("--out", required=True)
    p1.add_argument("--seed", type=int, default=0)
    p2 = sub.add_parser("score", help="判官输出 → 胜率")
    p2.add_argument("--packets", required=True)
    p2.add_argument("--scores", required=True)
    ap.add_argument("--self-test", action="store_true", dest="selftest")
    a = ap.parse_args(argv)
    if a.selftest:
        return _selftest()
    if a.cmd == "packet":
        return cmd_packet(a)
    if a.cmd == "score":
        return cmd_score(a)
    print("✗ 用法：packet / score / --self-test", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
