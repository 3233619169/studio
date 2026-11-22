# -*- coding: utf-8 -*-
"""第 5-7 轮的英文单变量格（X / W / Z）：从**已登记哈希的基线块**出发，每格只动一处。

    python tests/fixtures/casting-probe/make_round5_x.py

为什么必须有这个脚本：外部那条提示词好使的三件候选（`semi-realistic` 簇名 / `boy` 名词 /
原样复投）每一件都撞我方一条已有判据或一条纪律，**一次改多处就谁也裁决不了谁**。
所以这里不许手抄：基线就是 `make_round5.py` 落盘、sha256 已进哈希清单的那几块，
每格只做一次字符串替换，**替换后再反向换回去必须与基线逐字相等**，不等就拒绝出文件。

X1  `not a photograph` → `semi-realistic`      —— 测「命名簇 vs 否定句」（中文侧本来就写「半写实」）
X2a `18 years old, man` → `18 years old, boy`  —— 只换性别名词，别的逐字不动
X2b 整个名词短语按外部那条的写法重排            —— 测「年龄/审美挤进一个名词」这一层，比 X2a 多改动，
                                                  所以是**另一格**，不许和 X2a 混着读
X3  外部原文逐字复投                            —— 它只出过 1 张，先确认它自己稳不稳

第 7 轮的 Z 链（`casting-evidence.md` §三·A 第 7 轮那张表）走的是**同一条链**：
Z1（23 岁 + `man`）→ Z2（同块只把 `man` 换成 `young man`）→ Z4（同块只把疤那句换成大块高对比写法）。
相邻两格各差一处，所以 **Z2 同时是 Z1 和 Z4 的对照组**——第 5 轮 X1 那种「变体投了、基线没投」的
判不了格，这一轮从结构上堵掉：一条链上的每一格都有同轮可投的邻居。
Z3 不生成文本，它就是 W1 那份逐字 + 拿 W0 那张图垫图（复用已登记哈希 `7589964f03c0`）。
同轮还开一条 **Y 臂**（Y1/Y2）：往回补骨相词，测「脸不够瘦、线条感不明显」这一栏——
它撞我方 `DRIFT_EN_WORDS` 的器官词拦，所以**只做一次性贴文本，不进渲染器**。

跑法与判读见 `references/casting-evidence.md` §三·A「第 5 轮」。这些文本是一次性对照组，
**不进渲染器、不改主档、不改台账**（同 §三·A 对 C/D 两格的口径：别为了造对照组去改代码）。
"""
import hashlib
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "round5")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# (格名, 输出文件名, 基线文件名, 原文, 换后) —— 基线缺失就直接拒绝，别拿手抄文本当对照。
CELLS = (
    ("X1", "叶飞-X1-semirealistic-en.txt", "叶飞-master-en.txt",
     "not a photograph", "semi-realistic"),
    ("X2a", "叶飞-X2a-boy-en.txt", "叶飞-photo-en.txt",
     "18 years old, man,", "18 years old, boy,"),
    ("X2b", "叶飞-X2b-nounphrase-en.txt", "叶飞-photo-en.txt",
     "East Asian Chinese face, 18 years old, man,",
     "Handsome 18-year-old East Asian Chinese boy,"),
)

# 第 6 轮（W 格）：基线是上面 X2a 的产物，所以必须在 CELLS 之后跑（`casting-evidence.md` §三·A 第 6 轮那张表）。
# W0 不用生成——它就是 `叶飞-master-en.txt` 那份主档英文基线逐字，X1 欠的同轮对照组。
DERIVED = (
    ("W1", "叶飞-W1-youngman-en.txt", "叶飞-X2a-boy-en.txt",
     "18 years old, boy,", "18 years old, young man,"),
    ("W2", "叶飞-W2-noflattering-en.txt", "叶飞-X2a-boy-en.txt",
     "individual hair strands, flattering facial proportions, soft frontal key light",
     "individual hair strands, soft frontal key light"),
)

# 第 7 轮（Z 链）：每一格的基线是**上一条刚写出来的那一条**，所以顺序不能打乱。
# 测的是「`young man` 那一档到底是年龄还是词」——W1 只证了 18 岁，23 岁没测（§二·I 第 2 条）。
Z_CHAIN = (
    ("Z1", "叶飞-Z1-23yo-man-en.txt", "叶飞-photo-en.txt",
     "18 years old, man,", "23 years old, man,"),
    ("Z2", "叶飞-Z2-23yo-youngman-en.txt", "叶飞-Z1-23yo-man-en.txt",
     "23 years old, man,", "23 years old, young man,"),
    # 疤 0/8：赌的是「线性 2 厘米细节画不出，打断毛发的块才画得出」（§二·I 第 4 条）。
    ("Z4", "叶飞-Z4-scarblock-en.txt", "叶飞-Z2-23yo-youngman-en.txt",
     "a thin old scar at the tail of his left eyebrow",
     "a pale raised scar cutting through the outer end of his left eyebrow, "
     "the brow hairs broken and missing along the cut"),
)

# 第 7 轮的 Y 臂（审美/骨相）：用户 2026-10-29 看完 W 三张的原话是「三个都难看了，脸不够瘦，
# 线条感不明显」。我方英文块对「脸长什么样」的全部描述只有**簇名 + 年龄 + 神情**——骨相那一层是
# 3.7.0 主动删空的（`DRIFT_EN_WORDS`：`chiseled` 的修法写着「骨相交给族裔簇」、`jawline` 写着「删掉」）。
# 所以这一臂测的是「删空之后要不要还一点回来」，用的词**逐字取外部那条的原词**，不自造。
# 基线选 W1/W0 而不是 Z 链：那两张**本轮已经投过**，同轮成对，不再欠对照组。
Y_CELLS = (
    ("Y1", "叶飞-Y1-bone-photo-en.txt", "叶飞-W1-youngman-en.txt",
     "a calm, neutral expression, 178cm lean and wiry",
     "a calm, neutral expression, delicate bone structure, sharp narrow jawline, 178cm lean and wiry"),
    ("Y2", "叶飞-Y2-bone-master-en.txt", "叶飞-master-en.txt",
     "East Asian Chinese face, 18 years old, man, 178cm lean and wiry",
     "East Asian Chinese face, 18 years old, man, delicate bone structure, "
     "sharp narrow jawline, 178cm lean and wiry"),
)

X3 = ("X3", "外部-YeFei-original-en.txt", "（外部原文，无基线）", """\
A highly detailed semi-realistic 3D Chinese animation CG male character, cinematic UE5 render, front view, half-body portrait, against a pure solid white background (#FFFFFF), centered composition.

Handsome 18-year-old East Asian boy, cold and indifferent expression, delicate bone structure, sharp narrow jawline, clear skin texture with subsurface scattering. Messy jet-black high ponytail tied with a faded grey cloth band, abundant loose fragmented hair and wisps framing his forehead and ears with distinct strands.

Wearing weathered layered coarse grey linen martial arts robes, loose V-neck collar, ragged torn raw fabric edges, sleeves roughly rolled up at the forearms. Tied at waist with a coarse hemp rope. Dried dark blood stains and grime splattered across the chest, collar, and cuffs.

Photorealistic fiber weaving texture, PBR materials, soft studio neutral lighting, delicate rim light on hair strands, high aesthetic, 8k resolution, extreme details, masterpiece, no watermark.
""")

MARK = "<!-- round5-x -->"


def read(fn):
    p = os.path.join(OUT, fn)
    if not os.path.exists(p):
        return None
    return open(p, encoding="utf-8").read()


def write(fn, body):
    with open(os.path.join(OUT, fn), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(body)
    blob = body.encode("utf-8")
    return len(blob), hashlib.sha256(blob).hexdigest()


def update_manifest(rows):
    """把单变量格追加进同目录那张哈希清单（按标记段重写，重复跑不会堆副本）。"""
    head = (read("manifest.md") or "").split(MARK)[0].rstrip() + "\n"
    seg = [MARK, "", "## 英文单变量格（第 5-7 轮 X / W / Z / Y，跑前登记）", "",
           "每格与**它自己那一行的基线**只差点名的那一处（反向替换后与基线逐字相等才落盘）。"
           "X 格的基线是上面那四块；W 格以 X2a 为基线；Z 链上每一格的基线是上一条 Z，"
           "所以 Z2 同时是 Z1 与 Z4 的对照组（第 5 轮 X1 缺同轮基线那笔账，结构上堵掉）；"
           "Y 臂的基线是**本轮已投过的 W1 / W0**，同轮成对，不欠对照组。", "",
           "| 格 | 文件 | 基线 | 改动 | 字节 | sha256 |", "|---|---|---|---|---|---|"]
    seg += [f"| {tag} | `{fn}` | `{b}` | {what} | {size} | `{sha}` |"
            for tag, fn, b, what, size, sha in rows]
    with open(os.path.join(OUT, "manifest.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(head + "\n".join(seg) + "\n")


def main():
    if not os.path.isdir(OUT):
        print(f"✗ 还没有 {OUT}——先跑 make_round5.py 出基线块（单变量格必须有基线，不许手抄）")
        return 1

    rows, fails = [], []
    for tag, fn, base_fn, old, new in CELLS + DERIVED + Z_CHAIN + Y_CELLS:
        base = read(base_fn)
        if base is None:
            fails.append(f"缺基线 {base_fn}")
            continue
        n = base.count(old)
        if n != 1:
            fails.append(f"{base_fn} 里「{old}」命中 {n} 次，不是单变量（要的是恰好 1 次）")
            continue
        body = base.replace(old, new)
        if body.replace(new, old) != base:
            fails.append(f"{fn} 反向换回去与基线不相等——「{new}」在块里别处也有，会误伤")
            continue
        size, sha = write(fn, body)
        rows.append((tag, fn, base_fn, f"「{old}」→「{new}」", size, sha))

    if fails:
        for f in fails:
            print(f"✗ {f}")
        print("✗ 有格不合格就整批不出，避免半套对照组")
        return 1

    tag, fn, base_note, body = X3
    size, sha = write(fn, body)
    rows.append((tag, fn, base_note, "逐字复投", size, sha))

    for tag, f, b, what, sz, sh in rows:
        print(f"  {tag:<4} {f:<34} {sz:>5} B  sha256 {sh[:12]}…  ← {b} {what}")
    update_manifest(rows)
    print(f"✓ {len(rows)} 格落盘 → {OUT}（清单已同步）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
