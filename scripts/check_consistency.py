#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文档 ↔ 机检 ↔ 官方：一致性自检（跑在 skill 自己身上，不针对任何项目）。

它不新增第三份规则转录：从 `scripts/check_*.py` import 常量真值，用正则解析
`references/*.md` 的表格与「只用：」行，两边对账。任一侧改了、另一侧没跟上，这里 FAIL。

为什么需要这道门：本套件的规则有三种存在形式——MiniMax 官方 README 的明文、
`references/*.md` 的说法、检查器里的常量。前两者靠人肉同步，漂移的后果是**两门夹杀**：
文档许可的写法被机检 FAIL，于是唯一能让门闭嘴的改法恰恰违反文档
（远端 laoli 套件的 changelog 就记着「25 个词解析成空集」「摘要层反噬」这类事故；
本地也真踩过 M0——文档说 M0 不要图号，机检却因为台账空而 FAIL）。

官方口径那一头现在有本地副本可对：`references/official/` 存着官方两份提示词指南的逐字件与 README 规格节选。
「官方副本 ↔ 逐字校验」这道门重算副本 sha256 与出处表对账，并复查全套「官方零规定」结论依赖的检索词在官方原文里仍是 0 命中——
副本被改、版本表过期、官方哪天真的写了这些词，都会在这里红，不靠人的记性。
`h3-video-prompt.md` §六 仍是官方数值的唯一抄录位（2026-10-25 按 github.com/MiniMax-AI/MiniMax-H3 提交 d21241f 的 README 逐条核对过），
`check_h3.py` 顶部的官方常量以那张表为准。

用法：
    python scripts/check_consistency.py                # 全部门禁
    python scripts/check_consistency.py --self-test    # 反例：证明每道门真的会炸
    python scripts/check_consistency.py --quiet        # 只报问题
"""

import argparse
import ast
import hashlib
import importlib.util
import json
import os
import re
import sys

# Windows GBK 控制台没有 ✓⛔，重定向会 UnicodeEncodeError——与其余检查器统一转 UTF-8（3.7+）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
FAIL = "FAIL"
WARN = "WARN"


# ────────────────────────────── 取材料 ──────────────────────────────

def read_doc(*rel):
    with open(os.path.join(ROOT, *rel), encoding="utf-8") as f:
        return f.read()


def read_doc_or_blank(*rel):
    """缺文件不能炸：缺哪份由门禁自己点名报 FAIL，比 traceback 有用。"""
    try:
        return read_doc(*rel)
    except OSError:
        return ""


def read_bytes_or_empty(*rel):
    """逐字副本按**原始字节**算 sha256：文本模式会把 CRLF 读成 LF，哈希就对不上上游了。"""
    try:
        with open(os.path.join(ROOT, *rel), "rb") as f:
            return f.read()
    except OSError:
        return b""


def all_docs():
    """SKILL.md + 全部 references 的正文，键名用文件名。

    判据重复不挑文档：任何一份文档里出现过的数字/词表都得跟真源对上，
    所以扫描面是整库而不是「被点名的几份」——只扫 5 份就是上一轮漂移的成因。
    """
    docs = {"SKILL.md": read_doc("SKILL.md")}
    ref = os.path.join(ROOT, "references")
    for name in sorted(os.listdir(ref)):
        if name.endswith(".md"):
            docs[name] = read_doc("references", name)
    return docs


def load_checker(name):
    """按路径 import 检查器模块，拿它的常量真值（不复制一份数字）。"""
    path = os.path.join(SCRIPTS_DIR, name + ".py")
    spec = importlib.util.spec_from_file_location("_ck_" + name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def section(md, title_kw):
    """取标题含 title_kw 的那一节正文（到下一个同级或更高级标题为止）。"""
    heads = list(re.finditer(r"(?m)^(#{1,6})\s+(.*)$", md))
    for i, m in enumerate(heads):
        if title_kw in m.group(2):
            level, end = len(m.group(1)), len(md)
            for j in range(i + 1, len(heads)):
                if len(heads[j].group(1)) <= level:
                    end = heads[j].start()
                    break
            return md[m.end():end]
    return ""


def table_after(md, anchor_kw, max_chars=2000):
    """从含 anchor_kw 的那一行往后、到下一个标题为止的表格行（跳过分隔行）。"""
    idx = md.find(anchor_kw)
    if idx < 0:
        return []
    idx = md.rfind("\n", 0, idx) + 1          # 退到行首，否则丢掉锚点那一行
    tail = md[idx:idx + max_chars]
    nxt = re.search(r"(?m)^#{1,6}\s", tail)
    if nxt:
        tail = tail[:nxt.start()]
    rows = []
    for raw in tail.splitlines():
        line = raw.strip()
        if not line.startswith("|") or line.count("|") < 2:
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if all(re.fullmatch(r"[:\-\s]*", c) for c in cells):
            continue
        rows.append(cells)
    return rows


def row_with(md, first_cell_kw):
    """表格里首格含 first_cell_kw 的那一行。"""
    for cells in table_after(md, first_cell_kw):
        if cells and first_cell_kw in cells[0]:
            return cells
    return None


def num(text):
    # 0.18 * 60 = 10.799999999999999：不修会让文档里正确的 10.8 报成漂移
    return round(float(text), 6)


def groups_of(match):
    return tuple(g for g in match.groups() if g is not None)


def fmt(v):
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    return str(v)


def diff_report(label, doc_val, code_val):
    return (f"{label}：文档写 {doc_val}，机检查 {code_val}——两边必须同改同不换。"
            f"以官方口径为准，谁错改谁；改完再跑 `verify_all.py --self-test`")


# ────────────────────────────── 门禁 ──────────────────────────────

def gate_h3_official(hard_md, vals):
    """§六 硬约束表 ↔ check_h3.py 的官方常量。逐行取，避免「快速变体 5-15 秒」那行串味。"""
    issues = []
    specs = [
        ("单段时长", r"(\d+)\s*-\s*(\d+)\s*秒", (vals["SEG_MIN_DUR"], vals["SEG_MAX_DUR"])),
        ("参考图", r"≤\s*(\d+)", (vals["IMG_MAX"],)),
        ("参考视频", r"≤\s*(\d+)", (vals["VIDEO_MAX"],)),
        ("参考音频", r"≤\s*(\d+)", (vals["AUDIO_MAX"],)),
        ("素材总数", r"≤\s*(\d+)", (vals["TOTAL_MAX"],)),
        ("输出", r"(\d+)\s*FPS[^\d]*(\d+)\s*kHz", (vals["OUT_FPS"], vals["OUT_AUDIO_KHZ"])),
        ("单段提示词字符上限", r"≤\s*(\d+)", (vals["PROMPT_CHAR_CAP"],)),
    ]
    for label, pat, expect in specs:
        cells = row_with(hard_md, label)
        if not cells or len(cells) < 2:
            issues.append((FAIL, f"h3-video-prompt.md §六 缺「{label}」这一行——"
                                 f"机检按 {expect} 判，文档没写就是暗规则"))
            continue
        m = re.search(pat, cells[1])
        if not m:
            issues.append((FAIL, f"§六「{label}」行读不出数值（锚点正则 `{pat}` 失效）："
                                 f"{cells[1][:40]}"))
            continue
        got = tuple(num(g) for g in groups_of(m))
        want = tuple(num(e) for e in expect)
        if got != want:
            issues.append((FAIL, diff_report(f"§六「{label}」", "/".join(map(fmt, got)),
                                             "/".join(map(fmt, want)))))
    return issues


def split_vocab(cell):
    """`大远景/全景/…（后注）` → 括号前的斜杠列表。"""
    head = re.split(r"（|\(", cell, maxsplit=1)[0]
    return [t.strip().strip("`") for t in head.split("/") if t.strip()]


def gate_size_vocab(sizes_md, size_to_class, band_classes, size_bands):
    issues = []
    cells = row_with(sizes_md, "景别")
    if not cells or len(cells) < 3:
        return [(FAIL, "script-format.md「镜头行三段」缺「景别」行——那是景别词表的唯一真源")]
    doc = split_vocab(cells[2])
    code = list(size_to_class)
    if set(doc) != set(code):
        miss = set(code) - set(doc)
        extra = set(doc) - set(code)
        issues.append((FAIL, diff_report(
            "景别词表", "缺 " + "、".join(sorted(extra)) if extra else "全",
            "缺 " + "、".join(sorted(miss)) if miss else "全")))
        issues[-1] = (FAIL, f"景别词表对不上：文档有而代码没有 {sorted(extra)}；"
                            f"代码有而文档没写 {sorted(miss)}——文档没写的词，写剧本的人不知道能写；"
                            f"代码不认的词，写了就是「没写景别」")
    # 代码内部：占比预算的档名必须都是 SIZE_TO_CLASS 的值
    for cls in band_classes:
        if cls not in size_bands:
            issues.append((FAIL, f"check_script.py：占比预算档「{cls}」在 SIZE_BANDS 里没有，"
                                 f"这一档永远不会被检查"))
    for cls, (label, _wen, _act) in size_bands.items():
        paren = re.search(r"（([^）]*)）", label)
        if not paren:
            continue
        sub = set(paren.group(1).split("/"))
        mapped = {w for w, c in size_to_class.items() if c == cls}
        if sub != mapped:
            issues.append((FAIL, f"SIZE_BANDS「{cls}」的档位名写 {sorted(sub)}，"
                                 f"但 SIZE_TO_CLASS 把 {cls} 档收在 {sorted(mapped)}——"
                                 f"改了一处没改另一处，占比统计会漏镜"))
    return issues


def gate_angle_vocab(sizes_md, angle_words):
    cells = row_with(sizes_md, "角度/视点")
    if not cells or len(cells) < 3:
        return [(FAIL, "script-format.md「镜头行三段」缺「角度/视点」行")]
    doc = set(split_vocab(cells[2]))
    code = set(angle_words)
    if doc != code:
        return [(FAIL, f"角度词表对不上：文档有而代码不认 {sorted(doc - code)}；"
                       f"代码认而文档没写 {sorted(code - doc)}——"
                       f"写了没角度词表的镜会被判「只写角度没写景别」，提示里却给不出别名")]
    return []


def parse_band_line(text):
    out = {}
    for cls, lo, hi in re.findall(r"(远|全|中|近|特)\s*(\d+)\s*-\s*(\d+)", text):
        out[cls] = (int(lo), int(hi))
    return out


def gate_size_bands(bands_md, size_bands):
    cells = row_with(bands_md, "景别占比预算")
    if not cells or len(cells) < 2:
        return [(FAIL, "script-format.md「进阶约束」缺「景别占比预算」行——WARN 基准没有出处")]
    cell = cells[1]
    idx = cell.find("打戏：")
    if idx < 0:
        return [(FAIL, "景别占比预算行没写「打戏：」那半——打戏集没有基准可比")]
    wen, act = parse_band_line(cell[:idx]), parse_band_line(cell[idx:])
    issues = []
    for cls, (label, w_band, a_band) in size_bands.items():
        if cls not in wen or cls not in act:
            issues.append((FAIL, f"文档占比预算缺「{cls}」档（代码在判 {label}）"))
            continue
        if tuple(wen[cls]) != tuple(num(x) for x in w_band):
            issues.append((FAIL, diff_report(f"文戏景别「{cls}」占比", f"{wen[cls][0]}-{wen[cls][1]}",
                                             f"{w_band[0]}-{w_band[1]}")))
        if tuple(act[cls]) != tuple(num(x) for x in a_band):
            issues.append((FAIL, diff_report(f"打戏景别「{cls}」占比", f"{act[cls][0]}-{act[cls][1]}",
                                             f"{a_band[0]}-{a_band[1]}")))
    return issues


# 数字契约：文档里所有出现这些锚点的地方，数值必须等于代码常量。
# 每条 = (说明, 正则, 取代码真值的函数)。正则允许多分支，取非 None 的组。
# ⚠ 这里的文档数字全部是**60 秒基准**（`*_BASE`）：52~80 秒、≥13 镜、500-900 字、
#   600-720 字、18-45 秒的换算表都只在「60 秒基准」语境成立。实际单集是 60~180 秒，
#   门禁按该集 target 派生（`check_script.shot_total_range` / `shot_min_for`），
#   所以对账必须对 `*_BASE`，不能对默认档派生值——否则文档的基准行会被判成"漂了"。
NUM_CONTRACTS = [
    ("单镜时长区间", r"(?:每镜|单镜)\s*(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)\s*秒",
     lambda S: (S.SHOT_SEC_MIN, S.SHOT_SEC_MAX)),
    ("镜头时长合计容差", r"[（(]\s*(\d+)-(\d+)s\s*容差", lambda S: tuple(S.SHOT_TOTAL_RANGE_BASE)),
    ("每集最少镜数", r"≥\s*(\d+)\s*镜\s*/\s*集|每集\s*≥\s*(\d+)\s*镜", lambda S: (S.SHOT_MIN_BASE,)),
    ("逐镜模式字数区间", r"(\d+)-(\d+)\s*字（含标点|字数软护栏\s*(\d+)-(\d+)",
     lambda S: (S.SHOT_MODE_MIN_BASE, S.SHOT_MODE_MAX_BASE)),
    ("台词占比区间", r"片长的?\s*(\d+)%-(\d+)%[^\d]{0,8}（打戏集?\s*(\d+)%",
     lambda S: (S.SPEECH_MIN_RATIO * 100, S.SPEECH_MAX_RATIO * 100,
                S.SPEECH_MIN_RATIO_ACTION * 100)),
    ("旧口径字数占比", r"「(\d+)%-(\d+)%\s*字数占比」",
     lambda S: (S.DEFAULTS["dialogue_min"] * 100, S.DEFAULTS["dialogue_max"] * 100)),
    # 旧格式（无【镜】行）字数区间只在 red-cart-spec 的历史兼容行里出现一次；别处再抄就漂。
    # DEFAULTS 的 600/720 本身就是 60 秒基准，不随 target 缩放，所以照旧对 DEFAULTS。
    ("旧格式字数区间", r"存量旧格式\s*(\d+)-(\d+)\s*字",
     lambda S: (S.DEFAULTS["min"], S.DEFAULTS["max"])),
    # 语速真源是 4.5 字/秒（小数）：只收整数会让 4.5 一个锚点都命中不了，这道门就瞎了。
    ("台词语速", r"按\s*(\d+(?:\.\d+)?)\s*字/秒", lambda S: (S.SPEECH_RATE,)),
    # 单句上限散在 SKILL 硬指标表 / script-format 细则 / dialogue-doctor 的「N 字规则」里，
    # 机检侧是 check_script.DEFAULTS["max_line"]——只有一处有数字、别处各写各的 = 演员念不完却过关。
    ("台词单句上限",
     r"单句\s*(?:≤|<=)\s*(\d+)\s*字|台词单句\s*\|\s*(?:≤|<=)\s*(\d+)\s*字"
     r"|(\d+)\s*字规则|台词超过\s*(\d+)\s*字",
     lambda S: (S.DEFAULTS["max_line"],)),
    # 下面四条把「占比 × 标称集长 × 语速」的换算结果也钉住：文档里 18-45 秒、81-202 字
    # 这类换算表出现一次就该对账一次。文档表格是**60 秒基准**，所以乘数取
    # `EP_SECONDS_BASE`（60），不是默认单集 90——实际集按 target 派生，由文档基准声明句保证口径一致。
    ("单集标称秒数", r"(\d+)\s*秒口径|(\d+)\s*秒单集", lambda S: (S.EP_SECONDS_BASE,)),
    ("常规集说话秒区间", r"常规集（说话\s*(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)s",
     lambda S: (S.SPEECH_MIN_RATIO * S.EP_SECONDS_BASE,
                S.SPEECH_MAX_RATIO * S.EP_SECONDS_BASE)),
    ("打戏集说话秒区间", r"打戏集（说话\s*(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)s",
     lambda S: (S.SPEECH_MIN_RATIO_ACTION * S.EP_SECONDS_BASE,
                S.SPEECH_MAX_RATIO * S.EP_SECONDS_BASE)),
    ("说话时长换算表",
     r"说话时长\s*\|\s*(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)\s*秒\s*\|\s*(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)\s*秒",
     lambda S: (S.SPEECH_MIN_RATIO * S.EP_SECONDS_BASE,
                S.SPEECH_MAX_RATIO * S.EP_SECONDS_BASE,
                S.SPEECH_MIN_RATIO_ACTION * S.EP_SECONDS_BASE,
                S.SPEECH_MAX_RATIO * S.EP_SECONDS_BASE)),
    # 文档表格只能写整数，而 60×75%×4.5 = 202.5、60×18%×4.5 = 48.6 不是整数：
    # 契约两侧统一按 round() 取整再比，避免「真源对、表格永远写不对」的假红。
    ("台词字数换算表",
     r"台词字数\s*\|\s*约\s*(\d+)-(\d+)\s*字\s*\|\s*约\s*(\d+)-(\d+)\s*字",
     lambda S: (int(round(S.SPEECH_MIN_RATIO * S.EP_SECONDS_BASE * S.SPEECH_RATE)),
                int(round(S.SPEECH_MAX_RATIO * S.EP_SECONDS_BASE * S.SPEECH_RATE)),
                int(round(S.SPEECH_MIN_RATIO_ACTION * S.EP_SECONDS_BASE * S.SPEECH_RATE)),
                int(round(S.SPEECH_MAX_RATIO * S.EP_SECONDS_BASE * S.SPEECH_RATE)))),
]


def gate_content_rules(sources):
    """内容门判据：文档 §5 表格 ↔ quality_score.py 的码表与阈值常量必须同一套。

    码的范围不写死在这里（写死过一次，结果加判据时这行注释就成了过期承诺）：
    以 `quality_score.CODES` 的键为准。
    这份清单是"内容门"的唯一说明书：文档多写一条、代码少判一条，或阈值两边不一致
    （文档写 0.92、代码判 0.99），都会让 SKILL 的承诺变成空话。
    两侧都从**文本**里读：改的是要发布的那份源码，不是内存里的对象。
    """
    issues = []
    text = read_doc_or_blank("docs", "PROMPT-BEST-PRACTICES.md")
    if not text:
        return [(FAIL, "docs/PROMPT-BEST-PRACTICES.md 不见了——内容门判据的唯一说明书没了")]
    src = sources.get("quality_score") or ""
    if not src:
        return [(FAIL, "scripts/quality_score.py 读不到——内容门没有实现，文档里的判据无处落地")]

    # ① 码表：文档 §5 表格的 C 码集合 == 代码 CODES 表的键
    doc_codes = set(re.findall(r"(?m)^\|\s*(C\d+)\s*\|", text))
    code_codes = set(re.findall(r'"(C\d+)":', src))
    if doc_codes != code_codes:
        missing, extra = sorted(code_codes - doc_codes), sorted(doc_codes - code_codes)
        issues.append((FAIL, "C 判据码表不一致：%s%s" % (
            "文档缺 %s；" % "、".join(missing) if missing else "",
            "文档多 %s" % "、".join(extra) if extra else "")))

    # ② 阈值常量：文档「判据参数」表点名的数字 == 代码里的赋值
    names = ("SEG_DEF_SHARE_FIRST", "SEG_DEF_SHARE", "SIM_MAX", "STATIC_RUN_WARN",
             "DIVERSITY_MIN_DUR", "LINES_PER_SHOT_WARN", "LINES_PER_SHOT_FAIL",
             "LINES_PER_SEG_WARN", "LINE_CHAR_MAX", "SPEECH_RATE_HI")
    for name in names:
        m = re.search(r"(?m)^\|\s*`?%s`?\s*\|\s*([0-9.]+)\s*\|" % name, text)
        if not m:
            issues.append((FAIL, "文档 §5 判据参数表里没有 %s——代码在判它，文档没写，等于没契约"
                           % name))
            continue
        # 代码侧两种写法都算「有真值」：
        #   ① 字面量 `NAME = 5.6`；
        #   ② 引用单一真源 `NAME = check_script.CHARS_PER_SECOND_MAX`
        #      （台词语速上限已收成单源，质量门不再抄第二份字面量）。
        # ②必须能在同批源码里找到被引用常量的数字，否则仍是「文档写着、代码没有」。
        cval = None
        lit = re.search(r"(?m)^%s\s*=\s*([0-9.]+)" % name, src)
        if lit:
            cval = lit.group(1)
        else:
            ref = re.search(r"(?m)^%s\s*=\s*([A-Za-z_]\w*)\.([A-Z_][A-Z0-9_]*)" % name, src)
            home = (sources.get(ref.group(1)) or "") if ref else ""
            lit2 = re.search(r"(?m)^%s\s*=\s*([0-9.]+)" % ref.group(2), home) if ref else None
            if lit2:
                cval = lit2.group(1)
        if cval is None:
            issues.append((FAIL, "文档点名常量 %s，quality_score.py 里却没有这个赋值"
                           "（或引用的真源常量读不到）" % name))
            continue
        if abs(float(m.group(1)) - float(cval)) > 1e-9:
            issues.append((FAIL, diff_report("C 判据阈值「%s」" % name,
                                             m.group(1), cval)))

    # ③ 每个码在代码里必须真有一条判据调用（登记了却没人判，就是空壳）
    for code in sorted(code_codes):
        if not re.search(r'_issue\(\s*"%s"' % code, src):
            issues.append((FAIL, "%s 在 quality_score.py 里没有 _issue(\"%s\", …) 调用——"
                                 "登记了却没判，就是空壳" % (code, code)))
    return issues


def gate_numbers(texts, S):
    """整库（SKILL.md + 全部 references）里凡声明过这些数字的地方，都得等于 check_script.py。"""
    issues = []
    for label, pat, getter in NUM_CONTRACTS:
        want = tuple(num(x) for x in getter(S))
        hits = []
        for fname, text in texts.items():
            for m in re.finditer(pat, text):
                hits.append((fname, groups_of(m)))
        if not hits:
            issues.append((FAIL, f"数字契约「{label}」全库一个锚点都没命中（正则 `{pat}`）"
                                 f"——文档把话说没了，或锚点该跟着改"))
            continue
        for fname, g in hits:
            got = tuple(num(x) for x in g)
            if got != want:
                issues.append((FAIL, diff_report(
                    f"{label}（{fname}）", "/".join(map(fmt, got)), "/".join(map(fmt, want)))))
    return issues


# 官方投喂上限的简写形式：散在 asset-prompts / evidence / voice-anchors / SKILL 里，
# 每条都必须等于 check_h3.py 的官方口径常量（§六 表格由 gate_h3_official 单独管）。
LIMIT_CONTRACTS = [
    ("参考图上限", r"(?:参考图|图像)\s*(?:≤|<=)\s*(\d+)\s*张", "IMG_MAX"),
    ("图上限（简写）", r"图\s*(?:≤|<=)\s*(\d+)\s*、", "IMG_MAX"),
    ("参考视频上限", r"视频\s*(?:≤|<=)\s*(\d+)\s*段", "VIDEO_MAX"),
    ("参考音频上限", r"音频\s*(?:≤|<=)\s*(\d+)", "AUDIO_MAX"),
    ("素材总数上限", r"(?:混合输入|素材总数|四类合计)\s*(?:≤|<=)\s*(\d+)", "TOTAL_MAX"),
]
# evidence.md 里「角色参考图 ≤3 张即可锁人」是跨厂商佐证（Google 口径），不是 H3 素材上限，
# 拿它跟 IMG_MAX 对账会误报——这类「说几个人物图够用」的句子按上下文跳过。
CAP_SKIP_CTX = ("角色", "人物", "主角", "跨厂商", "佐证")


def gate_limits(texts, vals):
    """同一句官方限被抄到几份文档，就逐处对账——抄第二遍没问题，抄错才是问题。"""
    issues = []
    for label, pat, key in LIMIT_CONTRACTS:
        want = num(vals[key])
        hits = []
        for fname, text in texts.items():
            for m in re.finditer(pat, text):
                if any(k in text[max(0, m.start() - 8):m.start()] for k in CAP_SKIP_CTX):
                    continue
                hits.append((fname, num(m.group(1))))
        if not hits:
            issues.append((FAIL, f"官方限「{label}」全库锚点零命中（正则 `{pat}`）"
                                 f"——真源那条话被改写了，这道门瞎了"))
            continue
        for fname, got in hits:
            if got != want:
                issues.append((FAIL, diff_report(f"{label}（{fname}）", fmt(got), fmt(want))))
    return issues


# ───────────────────────── 段内镜数预算 / 单镜区间 ─────────────────────────

# 「7-10 秒 → 2-3 镜」这张实测表在 action-craft / h3-video-prompt / xuanhuan-spells 各抄了一遍，
# 真源是 check_h3.SEG_SHOT_BUDGET；SKILL 那句「段内 2-5 个」是它的合并区间。
SEG_TIER_RE = re.compile(r"(\d+)-(\d+)\s*秒\s*(?:→\s*)?(\d+)-(\d+)\s*镜")
SEG_INTRA_RE = re.compile(r"段内\s*(\d+)-(\d+)\s*(?:镜|个)")


def gate_shot_budget(docs, budget):
    issues = []
    tiers = {tuple(map(float, t)) for t in budget}
    hits = 0
    for fname, text in docs.items():
        for m in SEG_TIER_RE.finditer(text):
            hits += 1
            got = tuple(float(m.group(i)) for i in (1, 2, 3, 4))
            if got not in tiers:
                issues.append((FAIL, diff_report(
                    f"段内镜数预算（{fname}）",
                    f"{m.group(1)}-{m.group(2)} 秒 {m.group(3)}-{m.group(4)} 镜",
                    " 或 ".join(f"{a}-{b} 秒 {c}-{d} 镜" for a, b, c, d in budget))))
        for m in SEG_INTRA_RE.finditer(text):
            hits += 1
            want = (min(float(t[2]) for t in budget), max(float(t[3]) for t in budget))
            got = (float(m.group(1)), float(m.group(2)))
            if got != want:
                issues.append((FAIL, diff_report(f"段内总镜数区间（{fname}）",
                                                 f"{m.group(1)}-{m.group(2)}",
                                                 f"{want[0]:g}-{want[1]:g}")))
    if not hits:
        return [(FAIL, f"段预算锚点全库零命中（`{SEG_TIER_RE.pattern}` / `{SEG_INTRA_RE.pattern}`）"
                       f"——文档把这张表说没了，这道门瞎了；镜数预算是废片率的第一因子，不能没有基准")]
    return issues


def gate_shot_seconds(H, S):
    """单镜 1.5-6 秒在剧本侧（check_script）和投喂侧（check_h3）各判一次，两边必须同值。"""
    issues = []
    for h_key, s_key in (("SEG_SEC_MIN", "SHOT_SEC_MIN"), ("SEG_SEC_MAX", "SHOT_SEC_MAX")):
        hv, sv = getattr(H, h_key, None), getattr(S, s_key, None)
        if hv is None:
            issues.append((FAIL, f"check_h3.py 没有 {h_key}——单镜区间又退回字面量了，"
                                 f"两侧各写各的迟早漂"))
        elif num(hv) != num(sv):
            issues.append((FAIL, diff_report(f"单镜区间（{h_key} ↔ {s_key}）", fmt(hv), fmt(sv))))
    return issues


# ───────────────────────── 文档里的文件名死链 ─────────────────────────

LINK_RE = re.compile(r"`([A-Za-z0-9_\u4e00-\u9fa5·\-]+\.(?:md|py|txt|json))`")
# 项目产物（跑流水线时才存在，技能包里本来就没有）：`04-素材接线单.md` / `ep-007.md` / `ledger.json`
ARTIFACT_RES = (re.compile(r"^\d{2}-.*\.md$"), re.compile(r"^ep-.*\.md$"),
                re.compile(r"^(?:人物|场景|道具)提示词\.md$"), re.compile(r"^ledger\.json$"),
                re.compile(r"^concat_ep-.*\.txt$"), re.compile(r"^episode_plan\.json$"))
# 上游来路声明：这句话本来就在说「规则从哪份外部文件搬来 / 那份还在远端没落地」，
# 文件名不在本包里是有意为之（`xuanhuan-spells.md` §定位 就点名了两份远端附录）。
PROVENANCE_WORDS = ("上游", "移植", "来源", "远端", "manju", "老李", "社区", "非官方")

# SKILL.md 是**每集常驻**在上下文里的——它多长，每集就多付多少 token，
# 而且每一行都在影响模型的判断。所以它的体量与内容构成要被门盯着。
SKILL_MAX_CHARS = 17000        # 上限：超过就是「每集白付」的量
SKILL_WARN_CHARS = 16000       # 余量警戒：离上限只剩 1k 时先想往哪挪，别等撞线了硬砍
# 每集流程用不到的维护类内容，不许长回 SKILL.md（详情在 troubleshooting.md §六）
# 匹配词要够特异：「反例」这种泛词会误伤正常内容（「细则与反例见 script-format.md」是执行信息）
MAINTENANCE_ONLY = (
    "SHIP_TOP",
    "package_skill.py --out",
    "package_skill.py --zip",
    "重算 sha256",
    "门数不写在文档里",
    "每道门都带一个反例",
    "新增门没反例",
)


def gate_skill_resident(skill_text):
    """SKILL.md 每集常驻——盯两件事：体量别失控、维护内容别长回来。

    这不是洁癖：常驻文档里多一句「改了 skill 本体就自查…」，每集都要读一遍、
    都要被模型当上下文扫一遍，还可能让模型在写剧本时去纠结"这段是不是维护说明"。
    """
    issues = []
    n = len(skill_text)
    if n > SKILL_MAX_CHARS:
        issues.append((FAIL, f"SKILL.md {n:,} 字符，超过 {SKILL_MAX_CHARS:,} 上限——"
                             f"它是每集常驻的，每多 1 字符每集都多付 1 字符。"
                             f"维护类内容挪到 troubleshooting.md §六，规则本体留 references"))
    elif n > SKILL_WARN_CHARS:
        issues.append((WARN, f"SKILL.md {n:,} 字符，离 {SKILL_MAX_CHARS:,} 上限只剩 "
                             f"{SKILL_MAX_CHARS - n:,}——下一条规则想加进来先决定「换出」哪一条，"
                             f"或改写成 references 里的一行切片锚；别靠压缩措辞腾地方"))
    for i, line in enumerate(skill_text.split("\n"), 1):
        if any(w in line for w in MAINTENANCE_ONLY):
            issues.append((FAIL, f"SKILL.md:{i} 有维护类内容（{'/'.join(MAINTENANCE_ONLY[:3])}…）——"
                                 f"每集流程用不到，挪到 troubleshooting.md §六"))
    return issues


def gate_provenance_placement(docs):
    """上游出处的标注只许出现在 PORTING.md 一处——正文里散落一堆路径与版本号，
    对使用者是纯噪音（每集按需读文档时白读一遍），对维护是分散的真源。

    这里查的是「溯源式表述」本身：点名了上游项目/文件、或声明「移植自 X」。
    规则本体不算——「社区实践（非官方）」这种判断要留，它决定能不能拿来当官方口径引。
    """
    issues = []
    # 判定「溯源」而不是「提上游」：上游来源的文件名、仓库名、版本号、以及移植动词
    UPSTREAM_FILE = re.compile(r"`[A-Za-z0-9_\-]+(?:-[A-Za-z0-9_\-]+)*\.md`")
    # 本技能实存的文档/脚本名——动态取，不硬编码白名单（硬编码过一次，漏一个就误报一片）
    local_names = set()
    for rel in (("references",), ("scripts",), ("references", "official")):
        d = os.path.join(ROOT, *rel)
        if os.path.isdir(d):
            local_names.update(n for n in os.listdir(d)
                               if os.path.isfile(os.path.join(d, n)) and n.endswith((".md", ".py")))
    for fname, text in docs.items():
        if fname == "PORTING.md":
            continue
        for i, line in enumerate(text.split("\n"), 1):
            if not line.strip():
                continue
            # 明确的迁移声明
            if re.search(r"移植自|移植来源|来源标注|远端|上游(?:文件|原名|套件|项目|快照)", line):
                issues.append((FAIL, f"{fname}:{i} 还写着上游出处（{line.strip()[:40]}…）——"
                                     f"出处统一查 PORTING.md §一，正文里别留"))
            # 点了本技能之外的文件名（外部原名），且那名字不在包里
            for m in UPSTREAM_FILE.finditer(line):
                name = m.group(0).strip("`")
                if name in local_names or name in ("SKILL.md", "PORTING.md"):
                    continue
                # 项目产物：跑流水线才存在的模板/成片，不在技能包里也不是外部原名
                if re.match(r"^ep-\d+\.md$|^ep-NNN\.md$|^\d{2}-.*\.md$|^prompts/|^_模板", name):
                    continue
                issues.append((FAIL, f"{fname}:{i} 点了本技能之外的文件 `{name}`——"
                                     f"外部原名不该进正文，出处查 PORTING.md §一"))
    return issues


def gate_doc_links(texts):
    """反引号点名的 `xxx.md`／`xxx.py` 三种下场之一：技能包里有、是项目产物、是上游来路声明。
    都不是就是死链——照着读的人打不开，那条规则等于没写（本轮就是这么发现整份状态台账没人能索引到）。"""
    have = set()
    for rel in ((".",), ("references",), ("scripts",), ("references", "official"), ("prompts",)):
        d = os.path.join(ROOT, *rel)
        if os.path.isdir(d):
            have.update(n for n in os.listdir(d) if os.path.isfile(os.path.join(d, n)))
    issues = []
    for fname, text in texts.items():
        for m in LINK_RE.finditer(text):
            name = m.group(1)
            if name in have or any(r.match(name) for r in ARTIFACT_RES):
                continue
            line = text[:m.start()].split("\n")[-1]
            # 「移植来源」那几行点的是上游原名，本地文件是按本项目口径**改名重写的**
            # （`emotion-beat-curve.md` → `emotion-beat.md`），近似名≠笔误，所以这里不做相似度反查。
            if any(w in line for w in PROVENANCE_WORDS):
                continue
            issues.append((FAIL, f"{fname}：指向 `{name}`，但技能包里没有这个文件——死链。"
                                 f"要么改指向真实文件，要么把这句话标成上游来路（含「移植自/上游」等词）"))
    return issues


# ─────────────────── 文档里的切片锚 ↔ 小节实存 ───────────────────

# 「切片优先」省的就是读进来的量：文档一旦改标题，`--section 文档#小节` 就指到空处，
# 而智能体只会看到「找不到这个小节」，回头整本重读——比没这条门更慢。
ANCHOR_RE = re.compile(r"([A-Za-z0-9_\u4e00-\u9fa5·\-./\\\\]+\.md)#"
                       r"([^\s，。；`）)】｜|,/]+)")


def _stage_plan():
    """切片器在 scripts/ 旁边，用它自己的 headings/匹配口径，不再抄一份正则。"""
    if SCRIPTS_DIR not in sys.path:
        sys.path.insert(0, SCRIPTS_DIR)
    import stage_plan
    return stage_plan


def gate_slice_anchors(texts):
    """文档里的 ``file.md#section`` 必须能切到唯一真实小节。

    项目产物锚点在运行时才创建，按 ARTIFACT_RES 放行；技能包自己的文档则用
    stage_plan 的同一套标题归一/模糊匹配规则核验，避免门禁与实际切片器各认一套。
    """
    issues = []
    planner = _stage_plan()
    hits = 0
    for owner, text in texts.items():
        for m in ANCHOR_RE.finditer(text):
            rel, query = m.group(1).replace("\\", "/"), m.group(2).strip()
            name = os.path.basename(rel)
            if any(rule.match(name) for rule in ARTIFACT_RES):
                continue
            hits += 1
            target = texts.get(name)
            if target is None:
                candidate = os.path.normpath(os.path.join(ROOT, rel))
                if os.path.commonpath((ROOT, candidate)) == ROOT and os.path.isfile(candidate):
                    try:
                        with open(candidate, encoding="utf-8", errors="replace") as f:
                            target = f.read()
                    except OSError:
                        target = None
            if target is None:
                issues.append((FAIL, f"{owner}：切片锚 `{rel}#{query}` 指向不存在的文档；"
                                     "修正文档名或恢复目标文件"))
                continue
            sections = planner.find_sections(target, query)
            if len(sections) != 1:
                reason = "找不到" if not sections else "命中多节"
                issues.append((FAIL, f"{owner}：切片锚 `{rel}#{query}` 在 {name} 中{reason}；"
                                     "按 stage_plan.py --section 的标题口径修正，目标必须唯一"))
    if not hits:
        issues.append((FAIL, "全库没有可验证的切片锚 `文档.md#小节`——检查范围失效"))
    return issues


# ─────────────────── 台账写入命令 ↔ ledger.py record ───────────────────

# 「⑦ 更新台账」过去是一段手改大 JSON 的字段清单：模型每次都要重读一遍、还容易写坏台账。
# 现在是一条 `ledger.py record`。这条门钉住两件事：⑦ 真的指向 record，而 record 真的在 ledger.py 里。
def gate_record_command(skill_md, ledger_src):
    issues = []
    if not re.search(r"ledger\.py\s+record\b[^\n]*--verify", skill_md):
        issues.append((FAIL, "SKILL.md 没有可复制的 `ledger.py record --verify` 收尾命令"))
    if not re.search(r"add_parser\(\s*[\"']record[\"']", ledger_src):
        issues.append((FAIL, "ledger.py 没注册 record 子命令"))
    for flag in ("--project", "--episode", "--verify"):
        if not re.search(r"add_argument\(\s*[\"']" + re.escape(flag) + r"[\"']", ledger_src):
            issues.append((FAIL, f"ledger.py record 缺少必要参数 {flag}"))
    body = _func_body(ledger_src, "cmd_record")
    if body is None:
        issues.append((FAIL, "ledger.py 没有 cmd_record() 实际处理 record"))
    else:
        for token, label in (("episode_script(", "剧本"), ("fidelity", "保真清单"),
                             ("prompts", "编译提示词"), ("_wrap_up(", "--verify 收尾")):
            if token not in body:
                issues.append((FAIL, f"cmd_record() 不再核验{label}或运行收尾门禁"))
    if not re.search(r"""args\.cmd\s*==\s*[\"']record[\"']\s*:\s*\n\s*return\s+cmd_record\(args\)""",
                     ledger_src):
        issues.append((FAIL, "ledger.py main() 没把 record 子命令派发给 cmd_record()"))
    return issues

def gate_speed_tools(skill_md, sources):
    issues = []
    required_docs = (
        ("stage_plan.py --stage write --emit-required", "一次取完本阶段必读切片"),
        ("novel_index.py --slice", "按章切片"),
        (".digest.md", "先读摘要"),
        ("ledger.py preflight", "合并预检与集数计算"),
        ("ledger.py record --verify", "合并登记与交付检查"),
        ("verify_all.py --inproc", "本地快速同进程检查"),
    )
    for token, label in required_docs:
        if token not in skill_md:
            issues.append((FAIL, f"SKILL.md 沒教提速路徑：{label}（缺 `{token}`）"))
    stage = sources.get("stage_plan", "")
    novel = sources.get("novel_index", "")
    ledger = sources.get("ledger", "")
    verify = sources.get("verify_all", "")
    checks = (
        (stage, r"""add_argument\(\s*[\"']--section[\"'][^\n]*action\s*=\s*[\"']append""", "stage_plan 重复 --section"),
        (stage, r"""add_argument\(\s*[\"']--emit-required[\"']""", "stage_plan --emit-required"),
        (novel, r"""add_argument\(\s*[\"']--slice[\"']""", "novel_index --slice"),
        (novel, r"""add_argument\(\s*[\"']--from[\"']""", "novel_index --from"),
        (novel, r"""add_argument\(\s*[\"']--to[\"']""", "novel_index --to"),
        (ledger, r"""add_parser\(\s*[\"']preflight[\"']""", "ledger preflight"),
        (ledger, r"""add_parser\(\s*[\"']record[\"']""", "ledger record"),
        (verify, r"""add_argument\(\s*[\"']--inproc[\"']""", "verify_all --inproc"),
    )
    for source, pattern, label in checks:
        if not re.search(pattern, source):
            issues.append((FAIL, f"提速工具實作缺失：{label}"))
    emit = _func_body(stage, "cmd_emit_required")
    if not emit or any(x not in emit for x in ("ledger.load(", "ledger.save(", "refs_read", '"first"')):
        issues.append((FAIL, "--emit-required 必須只輸出 first 檔並把已讀切片記進 refs_read"))
    digest = _func_body(sources.get("episode_budget", ""), "cmd_digest")
    slice_body = _func_body(novel, "cmd_slice")
    if not digest or "--digest" not in sources.get("episode_budget", ""):
        issues.append((FAIL, "episode_budget.py 不再提供章节摘要/对白容量提取"))
    if not slice_body or "digest.md" not in slice_body:
        issues.append((FAIL, "novel_index.py --slice 不再同时落盘章节摘要"))
    return issues


def gate_no_chapter_dump(skill_md, sources):
    issues = []
    if not all(x in skill_md for x in (".digest.md", "--print-body", "正文")):
        issues.append((FAIL, "SKILL.md 必须说明默认读 .digest.md，只有明确核原文时才用 --print-body"))
    src = sources.get("novel_index", "")
    body = _func_body(src, "cmd_slice")
    if not re.search(r"""add_argument\(\s*[\"']--print-body[\"']""", src):
        issues.append((FAIL, "novel_index.py 没有显式 --print-body 开关，无法区分摘要与全文输出"))
    if not body or "getattr(args, \"print_body\", False)" not in body or "正文未打印" not in body:
        issues.append((FAIL, "novel_index.py --slice 必须默认不打印正文，仅由 --print-body 显式启用"))
    return issues

EMO_CONTRACTS = [
    # 只钉「中爆点」这一条间隔：文档里还有「突发威胁 每 10 集左右」「大高潮 每 30 集左右」，
    # 那是另两档节奏，跟 BEAT_INTERVAL 无关——锚点写成「每 N 集左右」会把它们误当成同一契约。
    ("中爆点间隔", r"每\s*(\d+)\s*集左右一个中爆点|中爆点\s*\|\s*每\s*(\d+)\s*集左右",
     lambda E: (E.BEAT_INTERVAL,)),
    ("平铺判据", r"峰值差\s*(?:≤|<=)\s*(\d+(?:\.\d+)?)", lambda E: (E.PLATEAU_DIFF,)),
]
# emotion-beat.md §二 的节拍参考表：节拍号 | 名称 | 参考张力 lo-hi | 戏剧任务
BEAT_ROW_RE = re.compile(
    r"^\|\s*(\d{1,2})\s*\|\s*\**\s*([^|*]+?)\s*\**\s*\|\s*\**\s*([\d.]+)-([\d.]+)\s*\**\s*"
    r"\|\s*[^|]+\|", re.M)
# 文档写区间中点、代码存一个代表值（四舍五入到一位小数），容差按取整误差给
BEAT_MID_TOL = 0.06


def gate_emotion(docs, E, L):
    """12 个节拍名称/张力、9 集爆点提示和局部平铺阈值与 emotion_curve.py / ledger.py 同源。

    曲线图上的参考线是按 BEATS 画的，文档表格改一个字，图上那条线就还在说老话——
    排爆点的人照文档、看曲线的人照代码，两边都以为自己对。
    """
    issues = []
    if getattr(L, "BEAT_INTERVAL", None) != E.BEAT_INTERVAL:
        issues.append((FAIL, diff_report("中爆点间隔（ledger ↔ emotion_curve）",
                                         getattr(L, "BEAT_INTERVAL", "缺"), E.BEAT_INTERVAL)))
    for label, pat, getter in EMO_CONTRACTS:
        want = tuple(num(x) for x in getter(E))
        hits = [(f, m) for f, t in docs.items() for m in re.finditer(pat, t)]
        if not hits:
            issues.append((FAIL, f"情绪契约「{label}」全库锚点零命中（`{pat}`）——文档把话说没了，这道门瞎了"))
            continue
        for fname, m in hits:
            got = tuple(num(g) for g in groups_of(m))
            if got != want:
                issues.append((FAIL, diff_report(f"{label}（{fname}）", "/".join(map(fmt, got)),
                                                 "/".join(map(fmt, want)))))
    rows = [(f, m) for f, t in docs.items() for m in BEAT_ROW_RE.finditer(t)]
    if not rows:
        issues.append((FAIL, f"12 节拍表锚点零命中（`{BEAT_ROW_RE.pattern}`）——"
                             f"emotion-beat.md §二 那张叙事参考表没了或格式不可识别"))
        return issues
    if len(rows) != len(E.BEATS):
        issues.append((FAIL, f"12 节拍表行数 {len(rows)} ≠ emotion_curve.BEATS 的 {len(E.BEATS)}——"
                             f"节拍加/减一档必须两边同改"))
    for fname, m in rows:
        idx = int(m.group(1)) - 1
        if idx >= len(E.BEATS):
            continue
        num_, name, lo, hi = m.groups()
        c_name, c_tension = E.BEATS[idx][1], E.BEATS[idx][2]
        if name.strip() != c_name:
            issues.append((FAIL, diff_report(f"节拍 {num_} 名称（{fname}）", name.strip(), c_name)))
        mid = (num(lo) + num(hi)) / 2
        if abs(mid - c_tension) > BEAT_MID_TOL:
            issues.append((FAIL, diff_report(f"节拍 {num_} 参考张力中值（{fname}）",
                                             f"{lo}-{hi}（中值 {mid:g}）", c_tension)))
    return issues


CAM_LINE_RE = re.compile(r"机位词表：(.+)$", re.M)
CAM_TERM_RE = re.compile(r"`([A-Za-z][A-Za-z ]{1,30})`")
MOD_TERM_RE = re.compile(r"`((?:with|at)\s+[a-z][a-z ]{1,28})`")


def camera_source(md):
    """解析 h3 §四「机位词表：…」那一行 → (合法短语, 首词集, 末词集, 修饰集)。

    斜杠缩写按官方写法展开：`Zoom In/Out` → Zoom In / Zoom Out；
    `Push In/Pull Out` → 两半各自成词；`with small/large amplitude` → 两条完整修饰。
    首/末词集合从展开结果导出，不在代码里另抄一份词表——真源只有那一行。
    """
    m = CAM_LINE_RE.search(md)
    if not m:
        return None
    allowed, mods = set(), set()
    for raw in re.findall(r"`([^`]+)`", m.group(1)):
        raw = " ".join(raw.split())
        allowed.add(raw)
        halves = [ " ".join(h.split()) for h in raw.split("/") if h.strip() ]
        allowed.update(halves)
        if len(halves) == 2:
            aw, bw = halves[0].split(), halves[1].split()
            if len(bw) == 1 and len(aw) >= 2:
                allowed.add(" ".join(aw[:-1] + bw))              # Zoom In/Out → Zoom Out
            if len(bw) >= 2:
                if aw:
                    allowed.add(" ".join([aw[0]] + bw))          # Push In/Pull Out → Push Pull Out（无害冗项）
                if aw and aw[-1] != bw[-1]:
                    allowed.add(" ".join(aw + [bw[-1]]))         # at slow/fast speed → at slow speed
    for t in list(allowed):
        if t.startswith(("with ", "at ")):
            mods.add(t)
    title = {t for t in allowed if t and all(w[:1].isupper() for w in t.split())}
    return allowed, {t.split()[0] for t in title}, {t.split()[-1] for t in title}, mods


def gate_camera_vocab(h3doc, texts):
    """别处出现的英文机位词/幅度速度修饰，必须是 h3 §四 真源的行员。"""
    src = camera_source(h3doc)
    if not src:
        return [(FAIL, "h3-video-prompt.md 没有「机位词表：…」这一行——它是官方机位词真源，"
                       f"删了这道门就没有基准可对（{CAM_LINE_RE.pattern}）")]
    allowed, lead, tail, mods = src
    issues = []
    for fname, text in texts.items():
        for mm in CAM_TERM_RE.finditer(text):
            phrase = " ".join(mm.group(1).split())
            if phrase in allowed:
                continue
            w = phrase.split()
            if not all(x[:1].isupper() for x in w):
                continue
            if w[0] in lead or w[-1] in tail:
                issues.append((FAIL, f"{fname} 写了 `{phrase}`——不在 h3 §四 官方机位词表里。"
                                     f"要么换成表内词，要么先补真源那一行再复跑，别在别处自造"))
        for mm in MOD_TERM_RE.finditer(text):
            phrase = " ".join(mm.group(1).split())
            if not (phrase.endswith(" amplitude") or phrase.endswith(" speed")):
                continue
            if phrase not in mods:
                issues.append((FAIL, f"{fname} 写了 `{phrase}`——不在 h3 §四 幅度/速度修饰里"
                                     f"（真源给的是 {sorted(mods)}）"))
    return issues


def tokens_in(text):
    return set(re.findall(r"`([a-z_]{3,})`", text))


def gate_fidelity_inline(fidelity_md, enums):
    issues = []
    lines = {}
    for m in re.finditer(r"`([a-z_\[\].]+)`\s*只用：(.+)$", fidelity_md, re.M):
        lines[m.group(1)] = tokens_in(m.group(2))
    for field, attr in (("facts[].type", "FACT_TYPES"), ("facts[].fidelity", "FIDELITY_MODES"),
                        ("additions[].type", "ADDITION_TYPES"),
                        ("dialogue[].source_type", "SOURCE_TYPES"),
                        ("dialogue[].mode", "DIALOGUE_MODES")):
        want = set(enums[attr])
        if field not in lines:
            issues.append((FAIL, f"fidelity.md 没有「`{field}` 只用：…」这一行——"
                                 f"机检按 {sorted(want)} FAIL，写的人只能猜"))
            continue
        if lines[field] != want:
            issues.append((FAIL, f"{field} 枚举对不上：文档 {sorted(lines[field])}，"
                                 f"代码 FAIL 的合法值是 {sorted(want)}"))
    # omissions.reason 是新式表格枚举，单独走表
    rows = table_after(fidelity_md, "omissions[].reason` 只用")
    doc = {c[0].strip("`") for c in rows[1:] if c and re.fullmatch(r"`?[a-z_]+`?", c[0])}
    want = set(enums["OMISSION_REASONS"])
    if not rows:
        issues.append((FAIL, "fidelity.md 缺 `omissions[].reason` 对照表——"
                             f"机检按 {sorted(want)} FAIL"))
    elif doc != want:
        issues.append((FAIL, f"omissions.reason 枚举对不上：文档 {sorted(doc)}，代码 {sorted(want)}"))
    # 文档内部：§四 mode 表与 inline 列表也要一致（两处都写就得同步）
    mode_rows = [c for c in table_after(fidelity_md, "| mode |") if c and c[0].startswith("`")]
    if mode_rows:
        tbl = {c[0].strip("`") for c in mode_rows}
        if "dialogue[].mode" in lines and tbl != lines["dialogue[].mode"]:
            issues.append((FAIL, f"fidelity.md 内部打架：inline 列 {sorted(lines['dialogue[].mode'])}，"
                                 f"§四表列 {sorted(tbl)}"))
    return issues


def gate_mode_codes(mode_re, asset_md, skill_md):
    """资产模式文档、项目接线单、交付解析器三边只能认 M0/M1/M2。"""
    issues = []
    m = re.search(r"(?m)^##\s+一、素材形态.*$", asset_md)
    if not m:
        return [(FAIL, "asset-prompts.md 缺少「一、素材形态」真源")]
    nxt = re.search(r"(?m)^##\s+", asset_md[m.end():])
    section_text = asset_md[m.start():m.end() + nxt.start()] if nxt else asset_md[m.start():]
    expected = {"M0": "纯提示词", "M1": "编号占位", "M2": "已入库"}
    for code, meaning in expected.items():
        rows = [line for line in section_text.splitlines() if re.search(rf"\b{code}\b", line)]
        if not rows or not any(meaning in line for line in rows):
            issues.append((FAIL, f"素材形态表缺少 {code}「{meaning}」定义"))
        sample = f"素材形态：{code}"
        if not mode_re.search(sample):
            issues.append((FAIL, f"check_delivery.MODE_RE 不接受 `{sample}`"))
    if "默认" not in section_text or "M1" not in section_text:
        issues.append((FAIL, "素材形态表必须明确 M1 是默认模式"))
    for code in expected:
        if code not in skill_md:
            issues.append((FAIL, f"SKILL.md 未教项目选择/申报 {code} 素材形态"))
    if "素材形态：" not in skill_md:
        issues.append((FAIL, "SKILL.md 没要求在素材接线单首行声明素材形态"))
    if mode_re.search("素材形态：M3"):
        issues.append((FAIL, "check_delivery.MODE_RE 错误接受未定义的 M3"))
    return issues


ALT_RE = re.compile(r"\(\?:([A-Z]+(?:\|[A-Z]+)+)\)")


# 图号前缀是**两组**契约（asset-prompts.md §六「图号约定」）：
#   · 图号全集     = CHR/SCN/PRP/GRP/VOICE（VOICE 是音频锚，会出现在接线单与分镜里）
#   · 可挂图子集   = CHR/SCN/PRP/GRP（真正会作为 Image N 投喂的资产）
# 旧判据要求所有 `(?:CHR|…)` 交替式**完全相同**，于是「接线单两列只校可挂图子集」
# 这种合法差异被判成分叉，修法只能是给只读图片的行补上 VOICE——语义反而被放宽。
PREFIX_GROUPS = ("图号全集", "可挂图子集")
EXPECTED_FULL_PREFIXES = frozenset({"CHR", "SCN", "PRP", "GRP", "VOICE"})
_PREFIX_TOKEN_RE = re.compile(r"`([A-Z]{2,6})-?`")


def _prefixes_in(segment):
    return set(_PREFIX_TOKEN_RE.findall(segment))


def gate_asset_prefixes(asset_md, checker_sources):
    """图号前缀 ↔ 各检查器正则：按「全集 / 可挂图子集」两组判，不再比全等。

    合法状态只有三种：某条正则用全集、用可挂图子集、或两组并存（不同用途各用一组）；
    任何「可挂图子集的残片」（如只有 CHR/SCN/PRP）仍判 FAIL——那才是真漏升。
    两组并存时出一条 WARN 明细，写明哪个文件用哪组。
    """
    idx = asset_md.find("图号约定")
    if idx < 0:
        return [(FAIL, "asset-prompts.md 没有「图号约定」行——图号前缀的唯一真源丢了")]
    para = asset_md[idx:asset_md.find("\n\n", idx)]
    if any(label not in para for label in PREFIX_GROUPS):
        return [(FAIL, "「图号约定」要分两组写明：图号全集 / 可挂图子集——"
                       "混成一行时没法判「哪组该含 VOICE」")]
    full = _prefixes_in(para.split("图号全集", 1)[1].split("可挂图子集", 1)[0])
    image = _prefixes_in(para.split("可挂图子集", 1)[1])
    issues = []
    if full != EXPECTED_FULL_PREFIXES:
        issues.append((FAIL, f"图号全集对不上：文档写 {sorted(full)}，"
                             f"应齐 CHR/SCN/PRP/GRP/VOICE 共 5 个"))
    expected_image = set(EXPECTED_FULL_PREFIXES) - {"VOICE"}
    if not image:
        issues.append((FAIL, "「可挂图子集」里读不出前缀（格式变了）"))
    elif not image <= full:
        issues.append((FAIL, f"可挂图子集不 ⊆ 图号全集：子集 {sorted(image)}，全集 {sorted(full)}"))
    elif image != expected_image:
        issues.append((FAIL, f"可挂图子集应是全集去掉 VOICE：文档写 {sorted(image)}，"
                             f"应为 {sorted(expected_image)}"))

    seen = {}
    for fname, src in checker_sources.items():
        for m in ALT_RE.finditer(src):
            toks = frozenset(m.group(1).split("|"))
            if {"CHR", "SCN"} <= toks:
                seen.setdefault(toks, []).append(fname)
    if not seen:
        issues.append((FAIL, "在各检查器源码里没找到图号前缀交替式（`(?:CHR|SCN|…)`）——写法变了，"
                             "这道门得跟着改"))
        return issues

    groups = {}
    for toks, files in seen.items():
        who = "、".join(sorted(set(files)))
        extra = set(toks) - set(full)
        if extra:
            issues.append((FAIL, f"{who} 用了图号全集之外的前缀 {sorted(extra)}"))
            continue
        if set(toks) == set(full):
            label = "图号全集"
        elif set(toks) == set(image):
            label = "可挂图子集"
        else:
            missing = sorted(set(image) - set(toks))
            issues.append((FAIL, f"{who} 只用 {sorted(toks)}：这是可挂图子集的残片"
                                 f"（少 {missing}）——要么升到可挂图子集，要么写清它为何更窄"))
            continue
        groups.setdefault(label, set()).update(files)

    if len(groups) > 1:
        detail = "；".join(f"{label}：{'、'.join(sorted(set(files)))}"
                          for label, files in sorted(groups.items()))
        issues.append((WARN, f"图号前缀两组并存（合法，不是分叉）：{detail}——"
                             f"接线单两列只校可挂图子集，VOICE 不进入图片校验"))
    return issues

# ──────── 资产骨架 ↔ build_h3 锚点小标题（init 写的段落必须是装配器找得到的那些） ────────

# 角色块里除锚点之外必有的判断位：骨架得先给样子，check_delivery 才有东西可 WARN
ANCHOR_SLOT_WORDS = ("年龄锚", "性别锚", "体型锚", "发型锚", "身份外观三件套", "反漂移", "原文依据")
# 取材优先级（asset-prompts §一之三）：角色卡与场景卡都必写这一行，两份骨架都要给样子
EVIDENCE_SLOT_WORDS = ("原文依据",)
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
ENTRY_HEAD_RE = re.compile(r"^##\s*角色\s*[：:]", re.M)
FACE_BAN_SECTION_RE = re.compile(r"\*\*无脸写法（[^）]*）\*\*")


def _anchor_body(text, heading):
    """小节标题下面的正文（到下一个 ##/### 为止）——build_h3.parse_assets 抽的就是这个范围。"""
    lines = text.splitlines()
    idx = next((i for i, l in enumerate(lines) if l.strip() == heading), None)
    if idx is None:
        return None
    out = []
    for line in lines[idx + 1:]:
        s = line.strip()
        if s.startswith("##"):
            break
        out.append(s)
    return " ".join(out)


def _anchor_pos(text, heading):
    """该小节标题行的字符偏移；只认整行，正文里引用这个标题（文档常用）不算。"""
    off = 0
    for line in text.splitlines():
        if line.strip() == heading:
            return off
        off += len(line) + 1
    return None


def gate_asset_skeleton_anchors(anchors, people_tmpl, asset_md, delivery_src, scenes_tmpl=""):
    """骨架小标题 = build_h3.ANCHORS 逐字，且标题以下只准英文。

    钉三种会真出事的分叉：
      ① 骨架与装配器分叉：init 写出的标题差一个字，build_h3 就认不出那段，于是每集装配
         都插一个 `{{TODO_*}}` 槽并停下点名——「一个项目只填一次」退化成每集多一轮；
      ② 中文说明写在锚点标题下面：parse_assets 把标题以下逐字并进英文锚点，连「本节只写
         英文」这句话自己都会进视频提示词（本轮真踩过）；
      ③ 锚点段挂在第一个 `## 角色：` 之前：解析器认条目不认文件头，那段等于不存在。
    场景/道具的锚点不靠骨架内置（文档教怎么加、装配器会插），但四条锚点标题必须逐字
    出现在 asset-prompts.md 里——否则没人知道该怎么写。
    """
    issues = []
    if not anchors:
        return [(FAIL, "build_h3.ANCHORS 空了或读不出来——锚点表形状变了，这道门要跟着改")]
    if not people_tmpl:
        return [(FAIL, "ledger.py 里没有 PEOPLE_TMPL——init 出的角色骨架没处钉，锚点漂移没人管")]
    entry_at = ENTRY_HEAD_RE.search(people_tmpl)
    if not entry_at:
        issues.append((FAIL, "PEOPLE_TMPL 里没有 `## 角色：` 条目行——build_h3 按条目归组，"
                             "骨架整段等于不存在"))
    for key, val in sorted(anchors.items()):
        fn, head, slot, field = val
        if fn != "人物提示词.md":
            continue
        pos = _anchor_pos(people_tmpl, head)
        if pos is None:
            issues.append((FAIL, f"PEOPLE_TMPL 没有逐字成行的 `{head}`（锚点 {key}）——"
                                 f"init 出的骨架缺这段，build_h3 每次装配都插 "
                                 f"`{{{{TODO_{slot}_*}}}}` 槽并停下点名"))
            continue
        if entry_at and pos < entry_at.start():
            issues.append((FAIL, f"PEOPLE_TMPL 的 `{head}` 写在第一个 `## 角色：` 之前——"
                                 f"解析器认条目不认文件头，这句永远抽不到"))
        body = _anchor_body(people_tmpl, head)
        if not body:
            issues.append((FAIL, f"PEOPLE_TMPL 的 `{head}` 下面是空的——模型不知道这里要写英文，"
                                 f"只会照别的段落抄一句中文进来"))
        else:
            zh = CJK_RE.search(body)
            if zh:
                issues.append((FAIL, f"PEOPLE_TMPL 的 `{head}` 下面有中文（「{zh.group(0)}」）——"
                                     f"标题以下会被逐字并进 H3 正文的 {field}，连说明文字一起"
                                     f"进视频提示词；说明要写在标题上面的引用块里"))
        plain = re.sub(r"^#+\s*", "", head)
        if plain not in asset_md:
            issues.append((FAIL, f"asset-prompts.md 没逐字教锚点小标题 `{plain}`——"
                                 f"场景/道具的锚点全靠文档教，少一条就没人知道怎么写"))
    for w in ANCHOR_SLOT_WORDS:
        if w not in people_tmpl:
            issues.append((FAIL, f"PEOPLE_TMPL 没有「{w}」——check_delivery 逐块 WARN 要它，"
                                 f"骨架不给样子，模型只能即兴编"))
        if w not in asset_md:
            issues.append((FAIL, f"asset-prompts.md 没有「{w}」——文档与骨架、机检三处口径分叉"))
    # 场景卡也必写「原文依据」（check_delivery 对场景块同样 WARN）：场景骨架不给样子，
    # 每个项目都会带着一条恒定 WARN 交付，WARN 就退化成噪音。
    # asset_md 那一侧已由 ANCHOR_SLOT_WORDS 里的「原文依据」查过，这里不重复。
    for w in EVIDENCE_SLOT_WORDS:
        if scenes_tmpl and w not in scenes_tmpl:
            issues.append((FAIL, f"SCENES_TMPL 没有「{w}」——check_delivery 对场景块也 WARN 要它，"
                                 f"骨架不给样子，模型只能即兴编"))
    for tok in ("Appearance Lock", "年龄锚", "性别锚", "体型锚", "发型锚", "反漂移", "原文依据"):
        if tok not in delivery_src:
            issues.append((FAIL, f"check_delivery.py 不再检查「{tok}」——文档与骨架都在教，"
                                 f"机检悄悄撤了没人发现"))
    return issues


def gate_face_ban_words(asset_md, face_re, delivery_src):
    """无脸写法禁用词：文档那张表与 FACE_BAN_RE 必须是同一批词，且机检真的在用。

    正则少一个词 → 写坏的角色块照样交出去；文档少一个词 → 模型被 WARN 时没人告诉它
    该怎么改，只能退回「把头部裁掉」那种更常见的写坏法。正向写法那句也钉住：只给
    禁用词等于只说「不许」，模型不知道「不许」之后该写什么。
    """
    issues = []
    m = FACE_BAN_SECTION_RE.search(asset_md)
    if not m:
        return [(FAIL, "asset-prompts.md 没有「无脸写法」小节——禁用词的唯一真源丢了")]
    tail = asset_md[m.start():]
    nxt = tail.find("\n## ")
    sect = tail[:nxt] if nxt > 0 else tail
    banned = []
    for line in sect.splitlines():
        s = line.strip()
        if not s.startswith("|") or set(s) <= set("|-: ") or "禁用" in s:
            continue
        banned += re.findall(r"`([^`]+)`", s.strip("|").split("|")[0])
    if not banned:
        return [(FAIL, "「无脸写法」小节里读不出禁用词表（表格格式变了，这道门要跟着改）")]
    for tok in banned:
        if not face_re.search(tok):
            issues.append((FAIL, f"文档禁了「{tok}」但 FACE_BAN_RE 抓不到——"
                                 f"写了它的角色块照样能交付"))
    for alt in face_re.pattern.split("|"):
        norm = alt.replace(r"\b", "").replace(r"\s+", " ").strip()
        if norm and norm.lower() not in sect.lower():
            issues.append((FAIL, f"FACE_BAN_RE 禁了「{norm}」但无脸写法小节没教——"
                                 f"模型被 WARN 时不知道这词为什么红"))
    if not re.search(r"头部完整入画[^\n]*面部为素模", sect):
        issues.append((FAIL, "无脸写法小节没有正向中文写法（头部完整入画…面部为素模质感）——"
                             "只列禁用词，模型会自己造一个否定句，而豆包不吃否定"))
    if "FACE_BAN_RE.search" not in delivery_src:
        issues.append((FAIL, "check_delivery.py 没调用 FACE_BAN_RE——词表退化成文档装饰，没人机检"))
    return issues


FIGHT_TITLES = [
    ("第 2 集 · 换命（打戏）", True),
    ("第 2 集 · 换命(打戏)", True),
    ("第 2 集 · 换命（ 打戏 ）", True),
    ("第 2 集 · 打戏之外的谈判", False),
    ("第 2 集 · 换命", False),
]


def gate_fight_marker(marker_re, ep_re, titles=FIGHT_TITLES):
    """两道门必须认同一个写法：脚本门靠它降台词下限，交付门靠它要求升 R2。"""
    issues = []
    for title, want in titles:
        by_script = bool(marker_re.search(title))
        by_delivery = bool(ep_re.search("## " + title))
        if by_script != by_delivery:
            issues.append((FAIL, f"「{title}」：check_script 判打戏={by_script}，"
                                 f"check_delivery 判打戏={by_delivery}——同一集两套口径，"
                                 f"台词下限降了但 R2 没人要求"))
        if by_script != want:
            issues.append((FAIL, f"「{title}」应判打戏={want}，实际 {by_script}："
                                 f"标记词表与 references/script-format.md 集头表不符"))
    return issues


# ────────────────────────────── 官方逐字副本 ──────────────────────────────

# 「官方对参考图画布/背景/构图/分辨率/negative prompt 零规定」「两份指南对内容安全零字」
# 是全套件用得最多的两条官方结论，evidence.md §一、h3-video-prompt.md、platform-safety.md、
# props-and-crowd.md 都靠它们。成立与否只取决于这些词在官方原文里搜得到搜不到——
# 所以这里拿逐字副本当场搜一遍，而不是相信文档某年某月写的一句「逐词核过」。
OFFICIAL_ZERO_HIT_CHECKS = (
    ("参考图与负面词", ("white background", "plain background", "resolution", "turnaround",
                        "conflicting", "obstruction", "clear defining features", "negative prompt"),
     "「官方对参考图画布/背景/构图/分辨率/negative prompt 零规定」作废"),
    ("内容安全", ("safety", "moderation", "nsfw", "pornograph", "copyright", "celebrity",
                  "public figure", "likeness", "watermark", "gore"),
     "platform-safety.md / props-and-crowd.md 的「两份指南对内容安全零字」要重核。"
     "注意这与 README 的 Safety Guardrails 是两件事：那是产品层自动审核，一直都在，别混为一谈"),
)
OFFICIAL_GUIDE_FILES = ("base-en.txt", "ref-en.txt")
# 固化副本之前这些说法是对的，现在它们只会把人赶去联网重抓
STALE_NO_OFFICIAL_COPY = ("本地无副本", "本机没有官方副本", "本机没有 README 副本", "别在本机找")


def gate_official_fixture(readme_md, guides, docs):
    issues = []
    if not readme_md:
        return [(FAIL, "references/official/README.md 读不到——它是全套「官方」结论的出处登记处，"
                       "缺了它每条官方口径都退化成凭记忆引用")]
    rows = {}
    for cells in table_after(readme_md, "sha256"):
        if cells:
            rows[cells[0].strip().strip("`")] = " ".join(cells)
    for fn in OFFICIAL_GUIDE_FILES:
        blob = guides.get(fn)
        row = rows.get(fn)
        if blob is None:
            issues.append((FAIL, f"references/official/{fn} 缺失——文档说官方副本在本机，实际没有；"
                                 f"要么按 README §四 重抓，要么把「官方」两个字从文档里删掉"))
            continue
        if row is None:
            issues.append((FAIL, f"official/README.md 的版本表里没有 {fn} 那一行——sha256 没处对，"
                                 f"这份副本等于来路不明"))
            continue
        want_sha = re.search(r"\b([0-9a-f]{64})\b", row)
        want_len = re.search(r"\b(\d{3,7})\b", row.replace(want_sha.group(1), "")) if want_sha else None
        got_sha = hashlib.sha256(blob).hexdigest()
        if want_sha is None:
            issues.append((FAIL, f"official/README.md 的 {fn} 行读不出 sha256（要 64 位十六进制原样写，别加省略号）"))
        elif want_sha.group(1) != got_sha:
            issues.append((FAIL, f"official/{fn} 与出处表记的 sha256 对不上（表 {want_sha.group(1)[:12]}… / "
                                 f"实际 {got_sha[:12]}…）——副本被改过或版本表过期。逐字件一个字都不许动："
                                 f"要更新就按 README §四 整批重抓并同步表；改内容前先想清楚哪条官方结论会跟着塌"))
        elif want_len and int(want_len.group(1)) != len(blob):
            issues.append((FAIL, f"official/{fn} 字节数对不上（表 {want_len.group(1)} / 实际 {len(blob)}）"))
    blobs = {fn: guides[fn].decode("utf-8", "replace").lower()
             for fn in OFFICIAL_GUIDE_FILES if guides.get(fn) is not None}
    for label, terms, consequence in OFFICIAL_ZERO_HIT_CHECKS:
        hit = [(fn, term) for fn in blobs for term in terms if term in blobs[fn]]
        if hit:
            issues.append((FAIL, f"官方指南（{label}）里现在搜得到 "
                                 + "、".join(f"「{t}」({f})" for f, t in hit) +
                             f"——{consequence}；相关文档别继续当官方口径引用"))
    for name, text in docs.items():
        stale = next((p for p in STALE_NO_OFFICIAL_COPY if p in text), None)
        if stale:
            issues.append((FAIL, f"{name}：还写着「{stale}」——逐字副本已经在 references/official/，"
                                 f"这句话会把人赶去联网重抓；改成指向 official/README.md"))
    for name in ("evidence.md", "h3-video-prompt.md"):
        if "official/" not in docs.get(name, ""):
            issues.append((FAIL, f"references/{name} 没提 references/official/——它每条「官方」结论都该可点回逐字副本，"
                                 f"不然后人只能信文档的一面词"))
    return issues


# ────────────────────────────── 剧本格式契约 ──────────────────────────────

# 这些名字是剧本格式的机器契约，只允许在 drama_format.py 定义一次。
# 从前它们在五个脚本里各抄一份，抄出过两类事故：TIME_WORDS 少「闪回」（同一场景行
# 在保真门和交付门切出不同地点），以及台词括号组少抄一层（编号组整体错位，
# 「台词」变成「（低声）」而门还是绿的）。所以这里既查重复定义，也查文档许可的时间值。
# `LIP_MARKER / lip_state / dialogue_markers` 同进这张表：口型状态是台词行的格式事实
# （剧本的（画外）/（心声）/（电话）怎么变成四种状态），装配器与内容门必须同一把尺。
CONTRACT_NAMES = ("EP_RE", "DIALOGUE_RE", "TIME_WORDS", "VOICE_ONLY", "norm_name",
                  "LIP_MARKER", "lip_state", "dialogue_markers")


def gate_format_contract(fmt_src, sources, script_fmt, time_words):
    issues = []
    if not fmt_src:
        return [(FAIL, "scripts/drama_format.py 读不到——剧本格式的契约定义整个没了，"
                       "六个解析脚本会直接 ImportError")]
    for name in CONTRACT_NAMES:
        if not re.search(rf"^({name})\s*=|^def {name}\(", fmt_src, re.M):
            issues.append((FAIL, f"drama_format.py 里找不到 {name} 的定义——契约缺项，"
                                 f"用它的脚本会 AttributeError 或各自回退到手抄副本"))
        for fn, text in sources.items():
            if fn == "drama_format":
                continue
            # 不用 rf-string：`[({]` 里的 `{` 会被 f-string 解析器当成替换字段（SyntaxError）。
            dup = re.compile(r"^%s\s*=\s*(re\.compile|[({])|^def %s\(" % (name, name), re.M)
            if dup.search(text):
                issues.append((FAIL, f"scripts/{fn}.py 又本地定义了一份 {name}——"
                                     f"两处定义迟早分叉（TIME_WORDS 少「闪回」就是这么来的），删本地那份、改 import"))
    # 文档许可的场景头时间值必须都能被解析器认出，否则合法场景头会被当成分地点的一部分
    line = next((l for l in script_fmt.splitlines() if "只用这几个值" in l), "")
    allowed = [v.strip() for v in re.findall(r"`([^`]+)`", line)]
    if not allowed:
        issues.append((FAIL, "references/script-format.md 里找不到「时间和内外只用这几个值」那一行——"
                             "时间值白名单没有文档真源，TIME_WORDS 成了无据可依的自定词表"))
    else:
        missing = [v for v in allowed if v not in time_words]
        if missing:
            issues.append((FAIL, f"文档许可的时间值 {missing} 不在 TIME_WORDS 里——场景头会把它当地点的一部分，"
                                 f"于是「场景-xxx·清晨.md」这类文件名找不到；补进 drama_format.TIME_WORDS"))
    return issues


# ─────────────── 生产会话降级协议 ↔ 表里点的命令/开关实存 ───────────────

# 硬规则 11 让产线会话「不许改技能本体，走三条降级路」——那三条路必须是活的。
# 备用命令本身是死的，等于把会话推进它刚被禁止的那条路：只能改码，或者原地停住。
DEGRADE_ANCHOR = "| 降级路 |"
FLAG_REF_RE = re.compile(r"`(--[a-z][a-z0-9-]{2,})`")
FLAG_DEF_RE = re.compile(r'add_argument\(\s*[\'"](--[a-z0-9-]+)[\'"]')


_NO_SELFTEST_DECL = re.compile(r"^#\s*no-self-test[:：]\s*\S", re.M)
_SELFTEST_HANDLER = re.compile(r'add_argument\(\s*["\']--self-test|'
                              r'"--self-test" in sys\.argv|'
                              r'\ndef (cmd_)?selftest\(')


def gate_selftest_coverage(script_sources):
    """每个脚本要么认 `--self-test`，要么在文件头声明「库文件，谁的自检覆盖它」。

    库文件收到 `--self-test` 会照着 import 一遍然后退 0——扫 `*.py --self-test` 的人
    看到满屏绿，其实那几条根本没测。声明行把「没有自检」变成看得见的事实，
    新增脚本时也不会顺手把静默通过带进产线。
    """
    issues = []
    for name, src in sorted(script_sources.items()):
        if _SELFTEST_HANDLER.search(src):
            continue
        if _NO_SELFTEST_DECL.search(src):
            continue
        issues.append((FAIL, f"scripts/{name}.py 既不认 --self-test，也没声明理由："
                            f"`python {name}.py --self-test` 会静默退 0，看着像绿其实没测。\n"
                            f"      库文件就在文件头加一行 "
                            f"`# no-self-test：库文件，判据由 <调用方的脚本名> --self-test 覆盖`"))
    return issues


def all_script_sources():
    """scripts/ 下全部 .py 正文：降级表点的开关可能落在任何一个脚本里，不挑名单。"""
    out = {}
    for name in sorted(os.listdir(SCRIPTS_DIR)):
        if name.endswith(".py"):
            out[name[:-3]] = read_doc("scripts", name)
    return out


def gate_degrade_protocol(skill_md, script_sources, h3_doc=None):
    """降级必须是有边界、可见、可追溯的显式放行，默认门禁仍失败。"""
    issues = []
    if h3_doc is None:
        h3_doc = read_doc_or_blank("references", "h3-video-prompt.md")
    match = re.search(r"\*\*缺图时降级\*\*：?(.*?)(?:\n\n|$)", h3_doc, re.S)
    fallback = match.group(1) if match else ""
    if not fallback:
        issues.append((FAIL, "h3-video-prompt.md 必须保留唯一「缺图时降级」协议"))
    else:
        for token in ("文字描述", "不写假的 Image 行"):
            if token not in fallback:
                issues.append((FAIL, f"缺图降级协议缺少 `{token}`，可能生成虚假参考图绑定"))
    for token in ("--allow-dissolve", "--allow-unverified-source", "降级为 WARN"):
        if token not in skill_md:
            issues.append((FAIL, f"SKILL.md 未说明显式降级条件与后果（缺 `{token}`）"))

    h3 = script_sources.get("check_h3", "")
    fidelity = script_sources.get("check_fidelity", "")
    verify = script_sources.get("verify_all", "")
    if not re.search(r"""add_argument\(\s*[\"']--allow-dissolve[\"']""", h3):
        issues.append((FAIL, "check_h3.py 缺 --allow-dissolve 显式开关"))
    if "allow_dissolve" not in h3 or "已用 `--allow-dissolve`" not in h3:
        issues.append((FAIL, "叠化放行必须仍输出 WARN 并说明人工抽查要求"))
    if not re.search(r"""add_argument\(\s*[\"']--allow-unverified-source[\"']""", fidelity):
        issues.append((FAIL, "check_fidelity.py 缺 --allow-unverified-source 显式开关"))
    if "allow_unverified" not in fidelity or "0/N 已核对" not in fidelity:
        issues.append((FAIL, "无原文放行必须继续报告未核对数量，不能伪装成通过"))
    for flag in ("--allow-dissolve", "--allow-unverified-source"):
        if not re.search(r"add_argument\(\s*[\"']" + re.escape(flag) + r"[\"']", verify):
            issues.append((FAIL, f"verify_all.py 缺少 {flag} 参数"))
        if flag not in verify[verify.find("def plan_steps"):verify.find("def run_all")]:
            issues.append((FAIL, f"verify_all.plan_steps() 没把 {flag} 透传给对应检查器"))
    return issues


# ─────────────────── 失败文案 ↔ 下一条可复制命令 ───────────────────

# 报错只说「失败了」不说下一步，接到的会话只能回头 grep 门禁源码自己推判据——
# 上一轮的耗时有一整块就是这么花掉的。关键路径（每集 ①→⑦ 都会碰的脚本）里的
# 「东西不在」类报错，必须自带一条能直接复制跑的命令。
CRITICAL_PATH = ("novel_index", "ledger", "stage_plan", "episode_budget",
                 "check_fidelity", "check_script", "check_h3", "verify_all")
FAIL_TRIGGERS = ("不在", "没有", "找不到", "读不到", "不存在", "坏了", "损坏",
                 "没写", "先跑", "认不出", "对不上")


_BLIND_INIT_RE = re.compile(r"[^\n]*(?:先建|先跑|请先|下一步)[^\n]{0,24}\binit\b[^\n]*")


def gate_failure_next_cmd(script_sources):
    """缺台账的下场只许有一处文案，且必须先回指老项目——「找不到台账就劝 init」本身是回归。

    本门现在只盯住这一条路径（其余失败文案的「下一条命令」覆盖另说）：
    盲 init 会重建台账、把人物/场景提示词重提一遍，前面几集的图号和进度全丢。
    ledger.no_ledger() 里那三步（上级项目根 → 近邻同书 → 才谈 init）就是为堵这条路写的。
    """
    issues = []
    led = script_sources.get("ledger", "")
    for fn in ("find_project", "nearby_projects", "same_book"):
        if f"def {fn}(" not in led:
            issues.append((FAIL, f"ledger.py 没有 {fn}()：缺台账的文案失去回指老项目的本事"))
    body = _func_body(led, "no_ledger")
    if body is None:
        issues.append((FAIL, "ledger.py 没有 no_ledger()：所有缺台账文案必须汇到一处"))
    else:
        for call in ("find_project(", "same_book("):
            if call not in body:
                issues.append((FAIL, f"no_ledger() 不调用 {call})："
                                     f"找不到台账就直接劝 init，等于把上一会话的项目作废"))
    for name, src in sorted(script_sources.items()):
        if name == "ledger":
            continue
        for m in _BLIND_INIT_RE.finditer(src):
            line = src[:m.start()].count("\n")
            window = src.split("\n")[max(0, line - 3):line + 1]
            if any("no_ledger(" in w for w in window):
                continue
            issues.append((FAIL, f"{name}.py:{line + 1} 直接劝 init 而没先回指已有项目："
                                 f"{m.group(0).strip()[:70]}\n      改成 ledger.no_ledger(project)"
                                 f"——它会先找上级项目根和近邻同书项目"))
    return issues


# ─────────────── 断点续跑 ↔ ledger next 只认磁盘 ↔ SKILL.md 教它 ───────────────

def _func_body(src, name):
    """从源码里切出一个顶层函数的正文（到下一个人物级语句为止）。"""
    m = re.search(rf"^def {name}\(", src, re.M)
    if not m:
        return None
    rest = src[m.end():]
    nxt = re.search(r"^(?:def |class |@|[A-Za-z_][A-Za-z_0-9]*\s*=)", rest, re.M)
    return rest[:nxt.start()] if nxt else rest


def gate_resume_next(skill_md, ledger_src, drama_src=""):
    issues = []
    if not re.search(r"drama\.py\s+next\s+--project", skill_md):
        issues.append((FAIL, "SKILL.md 缺少基于磁盘产物续跑的 `drama.py next --project` 入口"))
    if not re.search(r"add_parser\(\s*[\"']next[\"']", ledger_src):
        issues.append((FAIL, "ledger.py 没注册 next 子命令"))
    body = _func_body(ledger_src, "cmd_next")
    if body is None:
        issues.append((FAIL, "ledger.py 没有 cmd_next() 断点判定"))
    else:
        for token in ("_eps_with_artifacts(", "episode_layers(", "os.path.isfile(", "下一步："):
            if token not in body:
                issues.append((FAIL, f"cmd_next() 未基于磁盘层级判定续跑（缺 `{token}`）"))
    if drama_src:
        wrapper = _func_body(drama_src, "cmd_next")
        if not wrapper or "ledger.py" not in wrapper or '"next"' not in wrapper:
            issues.append((FAIL, "drama.py next 不再透传到 ledger.py next"))
    return issues


# ─────────────── 冷启动整取 ↔ --emit-required ↔ SKILL.md 教它 ───────────────

def gate_cold_start_emit(skill_md, stage_plan_src):
    issues = []
    if not re.search(r"stage_plan\.py\s+--stage\s+\w+\s+--emit-required\s+--project", skill_md):
        issues.append((FAIL, "SKILL.md 缺少冷启动一次性读取本阶段必需切片的命令"))
    if not re.search(r"""add_argument\(\s*[\"']--emit-required[\"']""", stage_plan_src):
        issues.append((FAIL, "stage_plan.py 没注册 --emit-required"))
    body = _func_body(stage_plan_src, "cmd_emit_required")
    if not body:
        issues.append((FAIL, "stage_plan.py 没有 cmd_emit_required() 实现"))
    else:
        for token in ("args.stage", "args.project", "ledger.load(", '"first"', "ledger.save(", "refs_read"):
            if token not in body:
                issues.append((FAIL, f"--emit-required 未实现冷启动契约：缺 `{token}`"))
        if "ledger.no_ledger(" not in body:
            issues.append((FAIL, "--emit-required 缺台账时必须回指既有项目，不得静默初始化"))
    if not re.search(r"args\.emit_required\s*:\s*\n\s*return\s+cmd_emit_required\(args\)",
                     stage_plan_src):
        issues.append((FAIL, "stage_plan.py main() 没把 --emit-required 派发给处理函数"))
    return issues


# ─────────────── 折叠命令 ↔ SKILL.md ↔ 脚本实存（省轮次的那几条不许一侧缺） ───────────────

# 每条折叠命令：(文档里要出现的说法, 实现模块, 注册它的写法, 实现体函数, 体内必须真的含)
# 折叠的意义是**少一轮**：命令名对上但实现里没把被折叠的那几步跑掉，等于又造了一条要单独跑的命令。
FOLDED = (
    ("preflight", "ledger", r'add_parser\(\s*["\']preflight["\']', "cmd_preflight",
     ("cmd_status", "cmd_plan", "下一步")),
    ("ledger.py fill", "ledger", r'add_parser\(\s*["\']fill["\']', "cmd_fill",
     ("locate_quote", "SLOT_RE")),
    ("--verify", "ledger", r'add_argument\(\s*["\']--verify["\']', "_wrap_up",
     ("verify_all.py", "build_cast")),
    ("build_h3.py", "build_h3", None, "render",
     ("subject_definitions", "render_dialogue_line(", "{{TODO_SUMMARY_")),
    ("drama.py scaffold", "drama", r'add_parser\(\s*["\']scaffold["\']', "cmd_scaffold",
     ("scaffold_model",)),
    ("drama.py apply", "drama", r'add_parser\(\s*["\']apply["\']', "cmd_apply",
     ("apply_model",)),
)


def gate_folded_commands(skill_md, sources):
    issues = []
    for label, module, registration, handler, required in FOLDED:
        if label not in skill_md:
            issues.append((FAIL, f"SKILL.md 没有教折叠命令 `{label}`"))
        src = sources.get(module, "")
        if not src:
            issues.append((FAIL, f"折叠命令 `{label}` 的实现模块 scripts/{module}.py 不存在"))
            continue
        if registration and not re.search(registration, src):
            issues.append((FAIL, f"折叠命令 `{label}` 未注册 CLI 入口"))
        body = _func_body(src, handler)
        if body is None:
            issues.append((FAIL, f"折叠命令 `{label}` 缺少处理函数 {handler}()"))
            continue
        for token in required:
            if token not in body:
                issues.append((FAIL, f"`{label}` 没有真正折叠所声明的步骤 `{token}`"))
    return issues


# ─────────────── 骨架槽契约 ↔ 单一定义处 ───────────────

SLOT_USERS = ("build_h3", "check_h3", "ledger", "check_fidelity")


def _imports_name(src, module, name):
    """源码里是否 `from <module> import ...` 了 <name>；括号换行与同行两种写法都认。"""
    pat = r"from\s+%s\s+import\s*(?:\(([^)]*)\)|([^\n]*))" % re.escape(module)
    for m in re.finditer(pat, src or ""):
        names = m.group(1) if m.group(1) is not None else m.group(2)
        if re.search(r"\b%s\b" % re.escape(name), names or ""):
            return True
    return False


def gate_slot_contract(fmt_src, sources, docs):
    """`{{TODO_*}}` 是装配器与门禁之间的合同：定义一处、四家 import、两侧都判、文档教它。

    骨架（build_h3 / ledger fill 出的半成品）能过关的唯一条件是**填完**。这条线一断，
    「由构造即通过」立刻变成「由半成品冒充通过」：装配器写 A 名、门禁找 B 名，
    没填的槽就谁也看不见。
    """
    issues = []
    if not re.search(r"^SLOT_RE\s*=\s*re\.compile", fmt_src or "", re.M):
        return [(FAIL, "drama_format.py 没有 SLOT_RE 定义——槽契约没有单一定义处，"
                       "装配器和门禁会各写一份正则然后分叉")]
    dup = [n for n, s in sources.items()
           if s and n != "drama_format" and re.search(r"^SLOT_RE\s*=\s*re\.compile", s, re.M)]
    if dup:
        issues.append((FAIL, f"{', '.join(sorted(dup))} 自己又编译了一份 SLOT_RE——"
                             f"同一契约两份定义，改一侧另一侧静默失效"))
    for n in SLOT_USERS:
        s = sources.get(n) or ""
        # 多行括号导入也认：`from drama_format import (` 换行列名是正常写法，
        # 只匹配第一行会把合规导入误判成「没 import」。
        if not _imports_name(s, "drama_format", "SLOT_RE"):
            issues.append((FAIL, f"{n}.py 没从 drama_format import SLOT_RE——"
                                 f"骨架的槽名与判据不在同一处定义"))
    for n in ("check_h3", "check_fidelity"):
        if "未填槽" not in (sources.get(n) or ""):
            issues.append((FAIL, f"{n}.py 没有「未填槽」这条 FAIL——"
                                 f"填没填逃得掉，骨架就能冒充成品交出去"))
    joined = "\n".join(docs.values())
    if "{{TODO_" not in joined:
        issues.append((FAIL, "SKILL.md 与 references/ 通篇没出现 `{{TODO_`——"
                             "模型拿到骨架时不知道槽该怎么填（就地 Edit、别整份重写），"
                             "只会照着槽名自己编一份或干脆删掉"))
    return issues


# ─────────────── 生成物 ↔ 生成器可复现（金样例是装配器的对答案） ───────────────

def gate_generated_reproducible(golden=None):
    """金样例的人物表与台词出处必须能由生成器**逐字重出**：02-人物表.md 与 `ledger.py fill`。

    金样例是文档里的「正确答案」，也是装配器的对答案。它一旦和生成器分叉，
    要么装配器在造假出处（定位规则改了），要么这份答案根本不在原文里（当初就是手写的）。
    两种都必须出声，不能让它继续当标准。
    """
    import json as _json
    import tempfile as _tempfile

    import build_cast
    import ledger
    golden = golden or os.path.join(ROOT, "tests", "fixtures", "golden")
    if not os.path.isdir(golden):
        return [(FAIL, f"金样例目录缺失：{golden}——生成器没有对答案，无法核对可复现性")]
    issues = []
    buf = __import__("io").StringIO()
    with __import__("contextlib").redirect_stdout(buf):
        rc = build_cast.cmd_build(golden, check=True)
    if rc != 0:
        issues.append((FAIL, f"`build_cast.py --check` 在金样例上不退 0（拿到 {rc}）："
                             f"{buf.getvalue().strip().splitlines()[-1] if buf.getvalue().strip() else '无输出'}"
                             f"——02-人物表.md 与 ledger.json 已分叉，而人物表是生成物，手改它等于伪造"))
    committed = _json.load(open(os.path.join(golden, "fidelity", "ep-001.json"), encoding="utf-8"))
    with _tempfile.TemporaryDirectory() as td:
        proj = os.path.join(td, "p")
        __import__("shutil").copytree(golden, proj)
        out = __import__("io").StringIO()
        with __import__("contextlib").redirect_stdout(out):
            rc2 = ledger.cmd_fill(__import__("argparse").Namespace(
                project=proj, episode=1, chapter=1, force=True))
        if rc2 != 0:
            return [(FAIL, f"`ledger.py fill` 在金样例上不退 0（拿到 {rc2}）："
                           f"{out.getvalue().strip().splitlines()[-1] if out.getvalue().strip() else '无输出'}")]
        gen = _json.load(open(os.path.join(proj, "fidelity", "ep-001.json"), encoding="utf-8"))
    mine = [(d.get("speaker"), d.get("line"), d.get("mode"), d.get("source_quote"),
             d.get("source_type")) for d in gen.get("dialogue") or []]
    theirs = [(d.get("speaker"), d.get("line"), d.get("mode"), d.get("source_quote"),
               d.get("source_type")) for d in committed.get("dialogue") or []]
    if mine != theirs:
        diff = [(i, a, b) for i, (a, b) in enumerate(zip(mine, theirs), 1) if a != b][:3]
        gap = "" if len(mine) == len(theirs) else f"（条数也不齐：装配 {len(mine)} / 清单 {len(theirs)}）"
        issues.append((FAIL, f"装配出的台词出处与金样例清单逐字不一致{gap}，前几处："
                             + " / ".join(f"第{i}条 装配={a!r} 清单={b!r}" for i, a, b in diff)
                             + "——要么 locate_quote 的定位规则改了（会造假出处），"
                               "要么清单里那句 source_quote 本不在原文里（手写的）。两侧必须一起改"))
    return issues


# ─────────────── 写点换行 ↔ 生产路径的 open() 必须钉 newline ───────────────

def _open_is_write(node):
    """→ 这个 open() 调用是不是写模式。认 mode 关键字，也认第二个位置参数。"""
    import ast
    modes = [kw for kw in node.keywords if kw.arg == "mode"]
    val = None
    if modes:
        val = modes[0].value
    elif len(node.args) >= 2:
        val = node.args[1]
    if isinstance(val, ast.Constant) and isinstance(val.value, str):
        return any(c in val.value for c in "wax") and "b" not in val.value
    return False


def gate_write_newline(scripts_dir=None):
    """生产路径的写模式 open() 必须钉 `newline="\\n"`。

    为什么管这个：Windows 上文本模式默认把 `\\n` 写成 `\\r\\n`。判据侧已经统一成
    文本哈希，不会再误报「产物被改过」；但**产物本身仍应稳定**——实测 10-26 项目里
    7 个文件是 CRLF、3 个是 LF，一个项目两种行尾，没人说得清为什么。
    自测/临时目录不在此列：那里写什么不影响交付。
    scripts_dir 只给 self-test 注入反例用，正常调用扫 scripts 自己那一份。
    """
    import ast
    issues = []
    here = scripts_dir or os.path.dirname(os.path.abspath(__file__))
    for fn in sorted(os.listdir(here)):
        if not fn.endswith(".py"):
            continue
        path = os.path.join(here, fn)
        try:
            with open(path, encoding="utf-8") as f:
                tree = ast.parse(f.read())
        except (OSError, SyntaxError):
            continue
        ranges = [(n.lineno, getattr(n, "end_lineno", n.lineno), n.name)
                  for n in ast.walk(tree)
                  if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "open"):
                continue
            if not _open_is_write(node):
                continue
            if any(kw.arg == "newline" for kw in node.keywords):
                continue
            owner = next((nm for a, b, nm in ranges if a <= node.lineno <= b), "")
            low = owner.lower()
            if "selftest" in low or "self_test" in low or owner.startswith("_t"):
                continue                      # 自测写临时文件，与交付无关
            issues.append((FAIL, f"{fn}:{node.lineno}（{owner or '模块级'}）写模式 open() 没钉 "
                                 f'newline="\\n"——Windows 上会把 \\n 写成 \\r\\n，'
                                 f"同一个项目出现两种行尾；补 newline 或改走 write_atomic()"))
    return issues


# ─────────────── 门审计：分清「真有判据」与「return [] 空壳」 ───────────────
# 3.1.0 就量出 9 道一致性门是 `return []` 空壳——仍占注册位、仍打印 ✓，所以「33/33
# 通过」实际只有 24 道会咬人。4.2.0 逐项补上契约检查与反例，
# 而元断言读的是**手写**的 covered 清单：空壳能满分通过自测，就没人会去修它。
# 这里把「有判据 / 空壳」变成可打印、可断言的事实：
#   ① 从 `gates = [...]` 静态解析出每个注册门对应的实现函数（不维护手写映射）；
#   ② 打印层把 ✓ 只给真门，空壳单列 ∅，合计行同时报「真有判据 N · 空壳 M」；
#   ③ 任意空壳门直接 FAIL（gate_no_hollow_gate 自身也有合成空壳反例）。
_AUDIT = {}
_AST_CACHE = {}


def _self_tree():
    """解析本文件自身（缓存）。门审计要读的是源码事实，不是运行期对象。"""
    if "t" not in _AST_CACHE:
        with open(os.path.abspath(__file__), encoding="utf-8") as f:
            _AST_CACHE["t"] = ast.parse(f.read())
    return _AST_CACHE["t"]


def is_hollow_gate(funcname):
    """该 gate_* 是不是 `return []` 空壳：去掉 docstring 后只剩一句 return 空容器。"""
    if not funcname:
        return False
    key = "h:" + funcname
    if key in _AST_CACHE:
        return _AST_CACHE[key]
    hollow = False
    for n in ast.walk(_self_tree()):
        if isinstance(n, ast.FunctionDef) and n.name == funcname:
            body = [s for s in n.body
                    if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)
                            and isinstance(s.value.value, str))]
            if len(body) == 1 and isinstance(body[0], ast.Return):
                v = body[0].value
                if isinstance(v, (ast.List, ast.Tuple, ast.Set)) and not v.elts:
                    hollow = True
                elif isinstance(v, ast.Dict) and not v.keys:
                    hollow = True
            break
    _AST_CACHE[key] = hollow
    return hollow


def gate_impl_names():
    """→ {注册门名: 实现函数名}，静态解析 run_all() 里的 `gates = [...]`。

    刻意不维护手写映射表：手写清单和注册表是两个来源，一定会漂——存量空壳能一直
    混在 covered 元组里正是这么来的。解析不到就返回空 dict（调用方按「未知」处理，
    不误判成空壳，免得把没解析出来当成没实现）。
    """
    if "map" in _AST_CACHE:
        return _AST_CACHE["map"]
    out = {}
    for node in ast.walk(_self_tree()):
        if (isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "gates" for t in node.targets)
                and isinstance(node.value, ast.List)):
            for elt in node.value.elts:
                if not (isinstance(elt, ast.Tuple) and len(elt.elts) == 2):
                    continue
                lab, fn = elt.elts
                if not (isinstance(lab, ast.Constant) and isinstance(lab.value, str)):
                    continue
                name = next((n.id for n in ast.walk(fn)
                             if isinstance(n, ast.Name) and n.id.startswith("gate_")), "")
                if name:
                    out[lab.value] = name
            break
    _AST_CACHE["map"] = out
    return out


def hollow_gate_labels():
    """→ [占着注册位但还没判据的门名]。"""
    impl = gate_impl_names()
    return [lab for lab in impl if is_hollow_gate(impl[lab])]


# ─────────────── 元门：不许再有新的空壳门 ───────────────
def gate_no_hollow_gate():
    """所有注册的一致性门都必须有真实判据，不存在豁免名单。"""
    impl = gate_impl_names()
    if not impl:
        return [(FAIL, "门审计解析不到 gates 注册表——本门失效，先修 gate_impl_names()")]
    issues = []
    hollow = hollow_gate_labels()
    for lab in hollow:
        issues.append((FAIL, f"新增空壳门「{lab}」（{impl[lab]} 只有 return []）——"
                             f"实现判据，不能从 gates 列表删掉来伪造全绿；"
                             f"占着注册位打印 ✓ 会让「N/N 全绿」变成假数"))
    return issues


__all__ = ["run_all", "gate_no_hollow_gate", "hollow_gate_labels", "is_hollow_gate",
           "gate_impl_names"]


# ────────────────────────────── 组装 ──────────────────────────────

def run_all():
    S = load_checker("check_script")
    H = load_checker("check_h3")
    D = load_checker("check_delivery")
    F = load_checker("check_fidelity")
    E = load_checker("emotion_curve")
    L = load_checker("ledger")
    B = load_checker("build_h3")
    script_fmt = read_doc("references", "script-format.md")
    skill = read_doc("SKILL.md")
    asset = read_doc("references", "asset-prompts.md")
    fidelity = read_doc("references", "fidelity.md")
    h3doc = read_doc("references", "h3-video-prompt.md")
    sources = {n: read_doc("scripts", n + ".py") for n in
               ("check_script", "check_h3", "check_delivery", "check_fidelity", "ledger",
                "drama_format", "episode_budget", "gate_criteria", "novel_index",
                "quality_score")}
    scripts_all = all_script_sources()
    fmt = load_checker("drama_format")
    vals = {k: getattr(H, k) for k in ("IMG_MAX", "VIDEO_MAX", "AUDIO_MAX", "TOTAL_MAX",
                                       "SEG_MIN_DUR", "SEG_MAX_DUR", "OUT_FPS", "OUT_AUDIO_KHZ",
                                       "PROMPT_CHAR_CAP")}
    enums = {k: getattr(F, k) for k in ("FACT_TYPES", "FIDELITY_MODES", "DIALOGUE_MODES",
                                       "SOURCE_TYPES", "ADDITION_TYPES", "OMISSION_REASONS")}
    docs = all_docs()
    official_readme = read_doc_or_blank("references", "official", "README.md")
    guides = {fn: (read_bytes_or_empty("references", "official", fn) or None)
              for fn in OFFICIAL_GUIDE_FILES}
    gates = [
        ("H3 官方限 ↔ §六 表", lambda: gate_h3_official(section(h3doc, "硬约束"), vals)),
        ("官方副本 ↔ 逐字校验", lambda: gate_official_fixture(official_readme, guides, docs)),
        ("官方限 ↔ 全库简写处", lambda: gate_limits(docs, vals)),
        ("景别词表 ↔ SIZE_TO_CLASS", lambda: gate_size_vocab(
            section(script_fmt, "镜头行三段"), S.SIZE_TO_CLASS, S.BAND_CLASSES, S.SIZE_BANDS)),
        ("角度词表 ↔ ANGLE_WORDS", lambda: gate_angle_vocab(
            section(script_fmt, "镜头行三段"), S.ANGLE_WORDS)),
        ("占比预算 ↔ SIZE_BANDS", lambda: gate_size_bands(
            section(script_fmt, "进阶约束"), S.SIZE_BANDS)),
        ("机位词表 ↔ h3 §四 真源", lambda: gate_camera_vocab(h3doc, docs)),
        ("数字契约 ↔ check_script 常量", lambda: gate_numbers(docs, S)),
        ("段预算 ↔ check_h3 常量", lambda: gate_shot_budget(docs, H.SEG_SHOT_BUDGET)),
        ("镜长区间 ↔ 两侧常量", lambda: gate_shot_seconds(H, S)),
        ("文档链接 ↔ 包内实存", lambda: gate_doc_links(docs)),
        ("上游出处 ↔ 只在 PORTING.md", lambda: gate_provenance_placement(docs)),
        ("SKILL.md ↔ 每集常驻不超载", lambda: gate_skill_resident(skill)),
        ("切片锚 ↔ 小节实存", lambda: gate_slice_anchors(docs)),
        ("台账写入命令 ↔ record 实存",
         lambda: gate_record_command(skill, sources["ledger"])),
        ("提速工具 ↔ SKILL.md ↔ 脚本", lambda: gate_speed_tools(skill, scripts_all)),
        ("切章不许灌正文 ↔ 摘要落盘", lambda: gate_no_chapter_dump(skill, scripts_all)),
        ("情绪曲线 ↔ 节拍表与台账", lambda: gate_emotion(docs, E, L)),
        ("保真枚举 ↔ check_fidelity 常量", lambda: gate_fidelity_inline(fidelity, enums)),
        ("素材形态 ↔ MODE_RE", lambda: gate_mode_codes(D.MODE_RE, asset, skill)),
        ("图号前缀 ↔ 各检查器正则", lambda: gate_asset_prefixes(asset, sources)),
        ("资产骨架 ↔ build_h3 锚点小标题", lambda: gate_asset_skeleton_anchors(
            B.ANCHORS, L.PEOPLE_TMPL, asset, sources["check_delivery"], L.SCENES_TMPL)),
        ("无脸禁用词 ↔ 检查器正则", lambda: gate_face_ban_words(
            asset, D.FACE_BAN_RE, sources["check_delivery"])),
        ("打戏标记 ↔ 两道门同写法", lambda: gate_fight_marker(S.FIGHT_MARKER_RE, D.FIGHT_EP_RE)),
        ("格式契约 ↔ 单一定义处", lambda: gate_format_contract(
            sources["drama_format"], sources, script_fmt, fmt.TIME_WORDS)),
        ("降级协议 ↔ 命令开关实存", lambda: gate_degrade_protocol(skill, scripts_all, h3doc)),
        ("失败文案 ↔ 下一条命令", lambda: gate_failure_next_cmd(scripts_all)),
        ("自检覆盖 ↔ 每个脚本要么能自测要么声明",
         lambda: gate_selftest_coverage(scripts_all)),
        ("断点续跑 ↔ next 只认磁盘", lambda: gate_resume_next(
            skill, scripts_all.get("ledger"), scripts_all.get("drama"))),
        ("冷启动整取 ↔ --emit-required", lambda: gate_cold_start_emit(
            skill, scripts_all.get("stage_plan"))),
        ("折叠命令 ↔ SKILL.md ↔ 脚本实存", lambda: gate_folded_commands(skill, scripts_all)),
        ("骨架槽契约 ↔ 单一定义处", lambda: gate_slot_contract(
            sources["drama_format"], scripts_all, docs)),
        ("生成物 ↔ 生成器可复现", gate_generated_reproducible),
        ("写点换行 ↔ 生产 open() 必须钉 newline", gate_write_newline),
        ("门不许是空壳 ↔ 新增空壳即红", gate_no_hollow_gate),
        ("C 判据 ↔ 文档 §5 ↔ 代码常量", lambda: gate_content_rules(sources)),
    ]
    out = []
    _AUDIT.clear()
    for name, fn in gates:
        try:
            got = fn()
        except Exception as e:  # 锚点炸了也是问题，不能装作没这条门
            got = [(FAIL, f"{name}：门禁自己崩了（{type(e).__name__}: {e}）——"
                          f"多半是文档锚点变了，检查这道门的正则要跟着改")]
        _AUDIT[name] = got
        out.append((name, got))
    return out


def cmd_check(args):
    results = run_all()
    fails = warns = 0
    hollow = set(hollow_gate_labels())
    for name, issues in results:
        if name in hollow:
            # 空壳门：不打印 ✓。它没有任何判据，绿不绿都不说明问题。
            if not args.quiet:
                print(f"∅ {name}  —— 只有 return []，占着注册位，还没有判据")
            continue
        if not issues:
            if not args.quiet:
                print(f"✓ {name}")
            continue
        for lv, msg in issues:
            fails += lv == FAIL
            warns += lv == WARN
            print(f"{lv[:4] if lv == WARN else 'FAIL'}  {name}\n      {msg}")
    total = len(results)
    real = total - len(hollow)
    clean = sum(1 for n, i in results if not i and n not in hollow)
    print(f"\n合计 {total} 道 · 真有判据 {real}（通过 {clean}）· 空壳 {len(hollow)}"
          f" · FAIL {fails} · WARN {warns}")
    if len(hollow):
        print(f"⚠ 那 {len(hollow)} 道空壳不计入「通过」——「{total}/{total}」这种写法从今天起是假数。")
    if fails:
        print("⛔ 文档与机检已经分叉：照上面改其中一侧（以官方口径为准），别改判据蒙混。")
        return 1
    return 0


# ────────────────────────────── 反例自检 ──────────────────────────────

def cmd_self_test(_args):
    """每道门都要能被抓到：喂一份改坏的材料，断言它 FAIL。"""
    S = load_checker("check_script")
    D = load_checker("check_delivery")
    F = load_checker("check_fidelity")
    vals = dict(IMG_MAX=9, VIDEO_MAX=3, AUDIO_MAX=3, TOTAL_MAX=12, SEG_MIN_DUR=4.0,
                SEG_MAX_DUR=15.0, OUT_FPS=24, OUT_AUDIO_KHZ=32, PROMPT_CHAR_CAP=7000)
    good_table = """## 六、硬约束
| 项 | 值 |
|---|---|
| 单段时长 | 4-15 秒（整数秒取值） |
| 快速变体 | 5-15 秒，不支持 2K 与 4 秒 |
| 参考图 | ≤ 9 张 |
| 参考视频 | ≤ 3 段（每段 2-15s，总 ≤15s） |
| 参考音频 | ≤ 3 段，且必须同时有图或视频 |
| 素材总数 | ≤ 12 个 |
| 输出 | 24 FPS，32 kHz 立体声 |
| 单段提示词字符上限 | ≤7000 字符 |
"""
    assert not gate_h3_official(good_table, vals), "正例不该报"
    bad = good_table.replace("| 参考图 | ≤ 9 张 |", "| 参考图 | ≤ 8 张 |")
    assert any(lv == FAIL for lv, _ in gate_h3_official(bad, vals)), "图上限改 8 必须被抓"
    bad = good_table.replace("4-15 秒", "4-12 秒")
    assert any("单段时长" in m for lv, m in gate_h3_official(bad, vals) if lv == FAIL), \
        "段时长上限漂移必须被抓（且不能被「快速变体 5-15 秒」那行糊过去）"
    bad = good_table.replace("| 素材总数 | ≤ 12 个 |\n", "")
    assert any(FAIL == lv for lv, _ in gate_h3_official(bad, vals)), "删掉整行必须 FAIL"

    sizes = """### 镜头行三段
| 段 | 写什么 | 词表/规则 |
|---|---|---|
| 景别 | 第一段 | 大远景/大全景/远景/全景/中全景/中景/中近景/近景/特写/大特写/微距/空镜（后注） |
| 角度/视点 | 第一段之后 | 主观/过肩/俯拍/仰拍/俯视/仰视/平视/低机位/高机位/逆光（后注） |
"""
    assert not gate_size_vocab(sizes, S.SIZE_TO_CLASS, S.BAND_CLASSES, S.SIZE_BANDS)
    assert gate_size_vocab(sizes.replace("/微距", ""), S.SIZE_TO_CLASS, S.BAND_CLASSES, S.SIZE_BANDS), \
        "文档漏一个景别词必须被抓"
    assert gate_angle_vocab(sizes, S.ANGLE_WORDS + ["侧拍"]), \
        "代码多了个文档没写的角度词必须被抓"
    # 代码内部：档位名与实际归类打架
    tampered = dict(S.SIZE_BANDS)
    tampered["特"] = ("特写（特写/大特写）", (25, 40), (10, 25))
    assert gate_size_vocab(sizes, S.SIZE_TO_CLASS, S.BAND_CLASSES, tampered), \
        "SIZE_BANDS 档位名漏了「微距」必须被抓"

    bands_md = """### 进阶约束
| 约束 | 内容 | 检法 |
|---|---|---|
| 景别占比预算 | 文戏：远 0-10 / 全 10-20 / 中 30-50 / 近 5-15 / 特 25-40；打戏：远 5-15 / 全 20-35 / 中 25-50 / 近 5-15 / 特 10-25（%）。 | 机检 WARN |
"""
    assert not gate_size_bands(bands_md, S.SIZE_BANDS)
    assert gate_size_bands(bands_md.replace("中 30-50", "中 30-60"), S.SIZE_BANDS), \
        "占比预算漂移必须被抓"
    assert gate_size_bands(bands_md.replace("文戏：远 0-10 / 全 10-20 / ", "文戏："), S.SIZE_BANDS), \
        "少一档基准必须被抓"

    texts = {"SKILL.md": "每镜 1.5-6 秒，合计 ≈60 秒（52-80s 容差）；≥13 镜/集；"
                         "500-900 字（含标点）；按 4.5 字/秒，占片长 30%-75%（打戏 18%-75%）；"
                         "「35%-60% 字数占比」；60 秒口径"
                         "常规集（说话 18-45s）｜打戏集（说话 10.8-45s）｜台词单句 | ≤30 字",
             "script-format.md": "单镜 1.5-6 秒；字数软护栏 500-900；每集 ≥13 镜\n"
                                 "| 说话时长 | 18-45 秒 | 10.8-45 秒 |\n"
                                 "| 台词字数 | 约 81-202 字 | 约 49-202 字 |\n"
                                 "单句 ≤ 30 字｜30 字规则｜台词超过 30 字\n"
                                 "存量旧格式 600-720 字仅历史兼容"}
    assert not gate_numbers(texts, S), f"正例不该报：{gate_numbers(texts, S)}"
    assert gate_numbers({k: v.replace("1.5-6 秒", "2-6 秒") for k, v in texts.items()}, S), \
        "单镜区间漂移必须被抓"
    assert gate_numbers({k: v.replace("打戏 18%", "打戏 20%") for k, v in texts.items()}, S), \
        "打戏台词下限漂移必须被抓"
    assert gate_numbers({"SKILL.md": "跟数字无关的一句话"}, S), "锚点全部失效必须 FAIL（不能静默通过）"
    # 换算表：把 10.8 秒进位成 11 秒是真实踩过的坑（占比是秒数，字数只是换算结果）
    assert gate_numbers({k: v.replace("说话 10.8-45s", "说话 11-45s") for k, v in texts.items()}, S), \
        "打戏下限被提前进位必须被抓"
    assert gate_numbers({k: v.replace("约 49-202 字", "约 60-202 字") for k, v in texts.items()}, S), \
        "台词字数换算表漂了必须被抓"
    assert gate_numbers({k: v.replace("存量旧格式 600-720", "存量旧格式 600-750")
                         for k, v in texts.items()}, S), \
        "旧格式字数区间被抄动必须被抓"
    # 单句上限：改坏任意一种写法（硬指标表 / 细则 / 「N 字规则」）都要被抓——它是 WARN 项，
    # 文档漂了机检还按旧值放行，等于演员念不完的那句一路混到交付。
    for bad_txt, why in (("≤30 字", "硬指标表里的单句上限"), ("单句 ≤ 30 字", "script-format 的单句细则"),
                         ("30 字规则", "「N 字规则」这种口头写法"), ("台词超过 30 字", "反面案例表里的单句上限")):
        assert gate_numbers({k: v.replace(bad_txt, bad_txt.replace("30", "32"))
                             for k, v in texts.items()}, S), f"{why}被抄成 32 必须被抓"

    bud = ((7, 10, 2, 3), (11, 15, 3, 5))
    seg = {"action-craft.md": "| 每段镜头数 | 7-10 秒 → 2-3 镜；11-15 秒 → 3-5 镜（段内 2-5 镜） | 实测 |",
           "h3-video-prompt.md": "| 每段镜数 | 7-10 秒 2-3 镜；11-15 秒 3-5 镜【实测】 |",
           "SKILL.md": "每段完整六段式、段内 2-5 个 `[Shot N]`"}
    assert not gate_shot_budget(seg, bud), f"段预算正例不该报：{gate_shot_budget(seg, bud)}"
    assert gate_shot_budget({k: v.replace("11-15 秒 → 3-5 镜", "11-15 秒 → 3-6 镜")
                             for k, v in seg.items()}, bud), "段内镜数上限被抄高必须被抓"
    assert gate_shot_budget({k: v.replace("段内 2-5 个", "段内 2-6 个")
                             for k, v in seg.items()}, bud), "合并区间与档位表打架必须被抓"
    assert gate_shot_budget({"x.md": "每段镜数看着办"}, bud), "段预算锚点零命中必须 FAIL"

    class _H3:
        def __init__(self, lo, hi):
            self.SEG_SEC_MIN, self.SEG_SEC_MAX = lo, hi

    assert not gate_shot_seconds(load_checker("check_h3"), S), "两侧单镜区间本应同值"
    assert gate_shot_seconds(_H3(2.0, 6.0), S), "投喂侧把下限放松到 2 秒必须被抓"
    assert gate_shot_seconds(_H3(1.5, 8.0), S), "投喂侧把上限放宽到 8 秒必须被抓"

    links = {"SKILL.md": "细则见 `fidelity.md`；产物写进 `04-素材接线单.md` 与 `ep-007.md`，"
                         "台账是 `ledger.json`；脚本 `check_h3.py` 查投喂",
             "xuanhuan-spells.md": "三层材质唯一正本（见 `combat-moves.md` 附录）属同批文件"}
    assert not gate_doc_links(links), f"死链正例不该报：{gate_doc_links(links)}"
    assert gate_doc_links({"SKILL.md": "细则见 `fidelityy.md`"}), "文件名打错必须被抓"
    # 正文里不再点外部来源的原名（出处统一在 PORTING.md §一），
    # 但门仍保留豁免机制：万一将来有人在正文里声明「移植自 X」，那一行的 X 本就不在包里，
    # 按死链报是误报（这条误报过一次）。
    assert not gate_doc_links({"emotion-beat.md": "> **移植来源**：manju-laoli `emotion-beat-curve.md`"}), \
        "上游原名与本地文件几乎同名是刻意的改名重写，别当笔误误报（这条误报过一次）"
    assert gate_doc_links({"SKILL.md": "见 `check_h33.py`"}), "脚本名打错同样算死链"

    # 上游出处只许在 PORTING.md：正文里再写「移植自 X」就得被抓（否则散落的路径与版本号又长回来）
    assert gate_provenance_placement({"combat-moves.md": "> **移植来源**：manju-laoli `moves-library.md`"}), \
        "正文里的上游出处必须被抓"
    assert gate_provenance_placement({"x.md": "规则见 `some-external-file.md`"}), \
        "正文里点外部原名必须被抓"
    assert not gate_provenance_placement({"x.md": "规则见 `fidelity.md` 与 `check_h3.py`"}), \
        "本地文件引用不该误报"
    assert not gate_provenance_placement({"x.md": "本文件属**社区实践**（非官方规范）"}), \
        "「社区实践/非官方」是判断不是出处，不该误报"
    assert not gate_provenance_placement({"x.md": "产物写进 `ep-007.md` 与 `04-素材接线单.md`"}), \
        "项目产物模板不在包里是正常的，不该误报"
    assert not gate_provenance_placement({"PORTING.md": "> **移植来源**：manju-laoli `moves-library.md`"}), \
        "PORTING.md 就是出处登记处，不该被自己抓"

    # SKILL.md 每集常驻：体量超限与维护内容回流都得被抓
    over = "# 标题\n" + ("内容" * (SKILL_MAX_CHARS // 2)) + "\n"
    assert gate_skill_resident(over), "SKILL.md 超体量上限必须被抓"
    near = "# 标题\n" + ("内容" * (SKILL_WARN_CHARS // 2)) + "\n"
    got = gate_skill_resident(near)
    assert got and all(lv == WARN for lv, _ in got), \
        f"逼近上限（{SKILL_WARN_CHARS:,}~{SKILL_MAX_CHARS:,}）该出 WARN 提醒腾地方，不该静默也不该 FAIL：{got}"
    assert gate_skill_resident("# 标题\n白名单真源是 `scripts/package_skill.py` 的 `SHIP_TOP`\n"), \
        "维护类内容回流 SKILL.md 必须被抓"
    assert not gate_skill_resident("# 标题\n写这一集：每场先答七个问题\n"), \
        "正常执行内容不该误报"
    assert not gate_skill_resident(read_doc("SKILL.md")), \
        "真实的 SKILL.md 现在就该是合规的"

    # 切片锚 ↔ 小节实存：按 stage_plan 的真实标题解析器判唯一目标。
    _stage_plan()
    slice_docs = {"SKILL.md": "读取 `references/fidelity.md#证据分级`。",
                  "fidelity.md": "## 证据分级\n原文优先。\n\n## 台词出处\n逐字定位。\n"}
    assert not gate_slice_anchors(slice_docs), f"唯一存在的小节锚应通过：{gate_slice_anchors(slice_docs)}"
    assert gate_slice_anchors({"SKILL.md": "读取 `references/fidelity.md#不存在的小节`。",
                               "fidelity.md": slice_docs["fidelity.md"]}), \
        "失效切片锚必须被抓"
    assert gate_slice_anchors({"SKILL.md": "读取 `references/missing.md#目录`。"}), \
        "不存在的切片目标必须被抓"

    # record 命令要注册、分发、检查三层产物并按 --verify 收尾。
    ledger_src = read_doc("scripts", "ledger.py")
    skill = read_doc("SKILL.md")
    assert not gate_record_command(skill, ledger_src), \
        f"当前 record SOP 与 CLI 应一致：{gate_record_command(skill, ledger_src)}"
    assert gate_record_command(skill.replace("ledger.py record --verify", "ledger.py record"),
                               ledger_src), "文档删掉 --verify 必须被抓"
    assert gate_record_command(skill, ledger_src.replace("return _wrap_up(args.project, ep, d, bool(new_cast))",
                                                         "return 0")), \
        "record --verify 不再跑收尾检查必须被抓"

    # 提速工具需从文档命令一路连到实际 CLI 和落盘行为。
    speed_src = all_script_sources()
    assert not gate_speed_tools(skill, speed_src), f"提速 SOP 应完整：{gate_speed_tools(skill, speed_src)}"
    assert gate_speed_tools(skill, dict(speed_src, stage_plan=speed_src["stage_plan"].replace(
        'p.add_argument("--section", action="append"', 'p.add_argument("--section"'))), \
        "切片器不再支持一次取多节必须被抓"
    assert gate_speed_tools(skill.replace(".digest.md", ".chapter.md"), speed_src), \
        "文档不再引导先读摘要必须被抓"

    # 原文切片默认不能打印全文，摘要同时落盘。
    assert not gate_no_chapter_dump(skill, speed_src), \
        f"当前摘要优先路径应通过：{gate_no_chapter_dump(skill, speed_src)}"
    assert gate_no_chapter_dump(skill, dict(speed_src, novel_index=speed_src["novel_index"].replace(
        'if getattr(args, "print_body", False):', 'if False:'))), \
        "切片默认为全文輸出必须被抓"

    # M0/M1/M2 在资产表、SKILL 与 MODE_RE 三边同源。
    asset_modes = read_doc("references", "asset-prompts.md")
    assert not gate_mode_codes(D.MODE_RE, asset_modes, skill), \
        f"素材形态三边应一致：{gate_mode_codes(D.MODE_RE, asset_modes, skill)}"
    mode_broken = re.compile(r"(?m)^[ \\t]*素材形态\\s*[：:]\\s*(M[01])\\s*$")
    assert gate_mode_codes(mode_broken, asset_modes, skill), "解析器不接受 M2 必须被抓"
    assert gate_mode_codes(D.MODE_RE, asset_modes.replace("**M2 已入库**", "**M3 已入库**"), skill), \
        "资产文档改掉 M2 代码必须被抓"

    Em = load_checker("emotion_curve")
    Ld = load_checker("ledger")
    beats = "| 1 | 悬疑·起势 | 3-4 | 抛钩子 |\n" + "".join(
        f"| {n} | {b[1]} | {b[2]:g}-{b[2]:g} | 剧情功能 |\n"
        for n, b in enumerate(Em.BEATS, 1) if n > 1)
    emo = {"emotion-beat.md": beats + "节拍参考不绑定百分比或总集数；连续 3 集峰值差 ≤1 即判平铺",
           "SKILL.md": "每 9 集左右一个中爆点"}
    assert not gate_emotion(emo, Em, Ld), f"情绪契约正例不该报：{gate_emotion(emo, Em, Ld)}"
    assert gate_emotion({k: v.replace("每 9 集左右", "每 8 集左右") for k, v in emo.items()}, Em, Ld), \
        "爆点间隔被抄成 8 必须被抓"
    assert gate_emotion({k: v.replace("峰值差 ≤1", "峰值差 ≤2") for k, v in emo.items()}, Em, Ld), \
        "平铺阈值放宽必须被抓"
    assert gate_emotion({k: v.replace("悬疑·起势", "悬疑开局") for k, v in emo.items()}, Em, Ld), \
        "节拍名改了文档没改代码必须被抓"
    assert gate_emotion({"x.md": "节奏要起伏"}, Em, Ld), "节拍表与锚点全灭必须 FAIL"

    class _Ledger:
        BEAT_INTERVAL = 10

    assert gate_emotion(emo, Em, _Ledger()), "台账与曲线各存一份爆点间隔必须被抓"

    lim_vals = dict(IMG_MAX=9, VIDEO_MAX=3, AUDIO_MAX=3, TOTAL_MAX=12)
    lim = {"evidence.md": "参考图 ≤9 张、混合输入 ≤12 个文件；视频 ≤ 3 段；音频 ≤3 段",
           "SKILL.md": "图 ≤9、视频 ≤3、音频 ≤3、四类合计 ≤12",
           "asset-prompts.md": "不占图槽，但占参考音频 ≤3 与素材总数 ≤12"}
    assert not gate_limits(lim, lim_vals), f"官方限正例不该报：{gate_limits(lim, lim_vals)}"
    assert gate_limits({k: v.replace("≤9", "≤10") for k, v in lim.items()}, lim_vals), \
        "图上限被抄成 10 必须被抓"
    assert gate_limits({"x.md": "素材槽很紧张，别乱投"}, lim_vals), "锚点零命中必须 FAIL"
    # 「角色参考图 ≤3 张即可锁人」是跨厂商佐证，不是 H3 上限，不该误报
    with_ev = dict(lim)
    with_ev["evidence.md"] += "\n| 角色参考图 ≤3 张即可锁人（跨厂商佐证） | 官方 |"
    assert not gate_limits(with_ev, lim_vals), "把佐证数字当 H3 上限会误报"

    camdoc = read_doc("references", "h3-video-prompt.md")
    ok_cam = {"action-craft.md": "`Static Shot` `Tracking Shot` `Shake Slightly` `Push In` "
                                 "`Pull Out` `at slow speed` `with small amplitude`",
              "style-lock.md": "`playful tone` / `camera tracking shot` / `soft rim light`"}
    assert not gate_camera_vocab(camdoc, ok_cam), f"合法机位词与散文小写英文不该被报：{gate_camera_vocab(camdoc, ok_cam)}"
    assert gate_camera_vocab(camdoc, {"action-craft.md": "手持就写 `Handheld Shot`"}), \
        "自造机位词必须被抓（官方词表里没有 handheld）"
    assert gate_camera_vocab(camdoc, {"action-craft.md": "`at brisk speed`"}), "自造速度修饰必须被抓"
    assert gate_camera_vocab(camdoc.replace("机位词表：", "机位选择："), {}), \
        "真源那一行没了，门必须瞎并报 FAIL"

    enums = {k: getattr(F, k) for k in ("FACT_TYPES", "FIDELITY_MODES", "DIALOGUE_MODES",
                                       "SOURCE_TYPES", "ADDITION_TYPES", "OMISSION_REASONS")}
    good_fid = read_doc("references", "fidelity.md")
    assert not gate_fidelity_inline(good_fid, enums), "fidelity.md 正例不该报"
    assert gate_fidelity_inline(good_fid.replace("`outcome` / `setting`", "`setting`"), enums), \
        "文档删掉一个 facts.type 必须被抓"
    assert gate_fidelity_inline(good_fid.replace("| `duplicate` |", "| `trimmed` |"), enums), \
        "omissions.reason 改名必须被抓"
    assert gate_fidelity_inline(good_fid.replace(
        "`facts[].type` 只用：", "`facts[].type` 常见于："), enums), "整行枚举没了必须 FAIL"

    asset = read_doc("references", "asset-prompts.md")
    skill = read_doc("SKILL.md")

    sources = {n: read_doc("scripts", n + ".py") for n in
               ("check_script", "check_h3", "check_delivery", "check_fidelity", "ledger",
                "drama_format", "episode_budget", "gate_criteria", "novel_index",
                "quality_score")}

    # 切章不许灌正文 ↔ 摘要落盘

    good_prefixes = gate_asset_prefixes(asset, sources)
    assert not [x for x in good_prefixes if x[0] == FAIL], good_prefixes
    assert any(lv == WARN and "两组并存" in m for lv, m in good_prefixes), (
        f"全集/子集并存要在诊断里给出明细：{good_prefixes}")
    assert gate_asset_prefixes(asset.replace("`VOICE-`", ""), sources), (
        "文档漏了 VOICE- 前缀必须被抓")
    assert gate_asset_prefixes(asset, {"check_delivery": sources["check_delivery"].replace(
        "(?:CHR|SCN|PRP|GRP|VOICE)", "(?:CHR|SCN|PRP)")}), (
        "可挂图子集的残片（少 GRP）必须被抓")

    # 资产骨架 ↔ build_h3 锚点小标题
    Bh = load_checker("build_h3")
    dsrc = sources["check_delivery"]

    def _drop_anchor_body(text, heading):
        """造反例用：把某个锚点小节的正文删干净（只留标题）。"""
        lines = text.splitlines()
        i = lines.index(heading)
        j = i + 1
        while j < len(lines) and not lines[j].strip().startswith("##"):
            j += 1
        return "\n".join(lines[:i + 1] + lines[j:])

    anchors_good = gate_asset_skeleton_anchors(Bh.ANCHORS, Ld.PEOPLE_TMPL, asset, dsrc)
    assert not anchors_good, f"骨架锚点齐了不该报：{anchors_good}"
    lock_head = Bh.ANCHORS["lock"][1]
    assert any("没有逐字成行的" in m for _lv, m in gate_asset_skeleton_anchors(
        Bh.ANCHORS, Ld.PEOPLE_TMPL.replace(lock_head, "### 英文外观锁（外观）"), asset, dsrc)), \
        "骨架标题差一个字必须被抓（build_h3 认不出这段 → 每集装配都插一次槽、多停一轮）"
    assert any("下面有中文" in m for _lv, m in gate_asset_skeleton_anchors(
        Bh.ANCHORS, Ld.PEOPLE_TMPL.replace(
            lock_head, lock_head + "\n（这句说明会被逐字搬进视频提示词）"), asset, dsrc)), \
        "锚点标题下面写中文必须被抓（本轮真踩过：说明文字跟着进 prompt）"
    assert any("第一个 `## 角色：` 之前" in m for _lv, m in gate_asset_skeleton_anchors(
        Bh.ANCHORS, lock_head + "\nYe Fei: a 24-year-old Chinese man.\n\n" + Ld.PEOPLE_TMPL,
        asset, dsrc)), \
        "锚点段挂到条目行之前必须被抓（解析器认条目不认文件头，那段等于不存在）"
    assert any("下面是空的" in m for _lv, m in gate_asset_skeleton_anchors(
        Bh.ANCHORS, _drop_anchor_body(Ld.PEOPLE_TMPL, lock_head), asset, dsrc)), \
        "锚点小节留空必须被抓（模型不知道这里要写英文，会照别处抄一句中文进来）"
    assert any("PEOPLE_TMPL 没有「反漂移」" in m for _lv, m in gate_asset_skeleton_anchors(
        Bh.ANCHORS, Ld.PEOPLE_TMPL.replace("反漂移", "不许漂"), asset, dsrc)), \
        "骨架撤掉锚定三件套/反漂移段必须被抓（机检 WARN 要求它，骨架得先给样子）"
    assert any("没逐字教锚点小标题" in m for _lv, m in gate_asset_skeleton_anchors(
        Bh.ANCHORS, Ld.PEOPLE_TMPL, asset.replace("（Appearance Lock）", "（外观锁）"), dsrc)), \
        "文档改写了锚点小标题必须被抓（装配器按标题逐字定位）"
    assert any("不再检查" in m for _lv, m in gate_asset_skeleton_anchors(
        Bh.ANCHORS, Ld.PEOPLE_TMPL, asset, dsrc.replace("反漂移", "不许漂"))), \
        "机检悄悄撤掉某一条锚点检查必须被抓（文档还在教，没人能发现门松了）"
    assert any("ANCHORS 空了" in m for _lv, m in gate_asset_skeleton_anchors(
        {}, Ld.PEOPLE_TMPL, asset, dsrc)), "锚点表读不出来不能当无事发生"
    assert not gate_asset_skeleton_anchors(
        Bh.ANCHORS, Ld.PEOPLE_TMPL, asset, dsrc, Ld.SCENES_TMPL), \
        "两份骨架都写了原文依据行时不该报"
    assert any("SCENES_TMPL 没有「原文依据」" in m for _lv, m in gate_asset_skeleton_anchors(
        Bh.ANCHORS, Ld.PEOPLE_TMPL, asset, dsrc, Ld.SCENES_TMPL.replace("原文依据", "出处"))), \
        "场景骨架撤掉原文依据行必须被抓（check_delivery 对场景块也 WARN，骨架得先给样子）"
    assert any("PEOPLE_TMPL 没有「原文依据」" in m for _lv, m in gate_asset_skeleton_anchors(
        Bh.ANCHORS, Ld.PEOPLE_TMPL.replace("原文依据", "出处"), asset, dsrc, Ld.SCENES_TMPL)), \
        "角色骨架撤掉原文依据行必须被抓（原文优先那条规则没有落点）"

    # 无脸禁用词 ↔ 检查器正则
    fb_good = gate_face_ban_words(asset, D.FACE_BAN_RE, dsrc)
    assert not fb_good, f"禁用词两侧一致时不该报：{fb_good}"
    assert any("抓不到" in m for _lv, m in gate_face_ban_words(
        asset, re.compile(D.FACE_BAN_RE.pattern.replace("|砍头", ""), re.I), dsrc)), \
        "正则少一个文档禁的词必须被抓（写了「砍头」的角色块照样能交付）"
    assert any("没教" in m for _lv, m in gate_face_ban_words(
        asset, re.compile(D.FACE_BAN_RE.pattern + r"|blurry", re.I), dsrc)), \
        "正则禁了个文档没提的词必须被抓（模型被 WARN 时不知道为什么红）"
    assert any("正向中文写法" in m for _lv, m in gate_face_ban_words(
        asset.replace("面部为素模质感", "面部留白"), D.FACE_BAN_RE, dsrc)), \
        "正向写法句被删必须被抓（只说「不许」，模型会自己造一个否定句）"
    assert any("没调用 FACE_BAN_RE" in m for _lv, m in gate_face_ban_words(
        asset, D.FACE_BAN_RE, dsrc.replace("FACE_BAN_RE.search", "face_ban.search"))), \
        "词表退化成文档装饰（机检撤了调用）必须被抓"
    assert any("唯一真源丢了" in m for _lv, m in gate_face_ban_words(
        asset.replace("**无脸写法（", "**写法（"), D.FACE_BAN_RE, dsrc)), \
        "小节整段没了必须 FAIL，不能静默通过"

    assert not gate_fight_marker(S.FIGHT_MARKER_RE, D.FIGHT_EP_RE)
    narrow = re.compile(r"^##\s*第\s*(\d+)\s*集[^\n]*（打戏）", re.M)
    assert gate_fight_marker(S.FIGHT_MARKER_RE, narrow), \
        "交付门只认全角括号 → 与脚本门分叉，必须被抓（这正是旧 bug）"
    loose = re.compile(r"打戏")
    assert gate_fight_marker(loose, D.FIGHT_EP_RE), "标题光有「打戏」二字就判武戏必须被抓"

    official_readme = read_doc("references", "official", "README.md")
    guides = {fn: read_bytes_or_empty("references", "official", fn) for fn in OFFICIAL_GUIDE_FILES}
    official_docs = {"evidence.md": read_doc("references", "evidence.md"),
                     "h3-video-prompt.md": read_doc("references", "h3-video-prompt.md")}
    real = gate_official_fixture(official_readme, guides, official_docs)
    assert not real, f"官方副本门正例不该报：{real}"
    tampered = dict(guides, **{"base-en.txt": guides["base-en.txt"] + b"\n"})
    assert any("sha256 对不上" in m for lv, m in gate_official_fixture(
        official_readme, tampered, official_docs)), "逐字副本多一个换行也必须被抓（否则没人知道谁改的）"
    wrong_table = official_readme.replace("2cfebc09", "00000000", 1)
    assert any("sha256 对不上" in m for lv, m in gate_official_fixture(
        wrong_table, guides, official_docs)), "出处表被改坏（副本没动）同样要红"
    ghost = dict(guides, **{"ref-en.txt": guides["ref-en.txt"] + b"\nUse a white background.\n"})
    hit_msgs = gate_official_fixture(official_readme, ghost, official_docs)
    assert any("参考图与负面词" in m for lv, m in hit_msgs), \
        "官方哪天真的写了 white background，「零规定」结论必须当场作废"
    safe = dict(guides, **{"base-en.txt": guides["base-en.txt"] + b"\nSafety policy.\n"})
    assert any("内容安全" in m for lv, m in gate_official_fixture(
        official_readme, safe, official_docs)), "指南里冒出安全条款 → platform-safety 的分层要重核"
    assert any("缺失" in m for lv, m in gate_official_fixture(
        official_readme, dict(guides, **{"ref-en.txt": None}), official_docs)), "副本没了不能当无事发生"
    assert any("那一行" in m for lv, m in gate_official_fixture(
        official_readme.replace("| `ref-en.txt`", "| `other.txt`"), guides, official_docs)), \
        "出处表少一行 = 来路不明，必须红"
    assert any("还写着" in m for lv, m in gate_official_fixture(
        official_readme, guides, dict(official_docs, **{
            "h3-video-prompt.md": official_docs["h3-video-prompt.md"].replace(
                "references/official/", "别在本机找")}))), "文档退回「本地无副本」必须被抓"
    assert any("没提 references/official/" in m for lv, m in gate_official_fixture(
        official_readme, guides, {"evidence.md": "全是官方官方官方",
                                 "h3-video-prompt.md": "也是官方"})), "讲官方的文档没接上副本出处，必须红"

    fmt = load_checker("drama_format")
    script_fmt = read_doc("references", "script-format.md")
    good_contract = gate_format_contract(sources["drama_format"], sources, script_fmt, fmt.TIME_WORDS)
    assert not good_contract, f"格式契约正例不该报：{good_contract}"
    dup = dict(sources, **{"check_h3": sources["check_h3"] + "\nTIME_WORDS = {'日'}\n"})
    assert any("又本地定义了一份 TIME_WORDS" in m for lv, m in gate_format_contract(
        sources["drama_format"], dup, script_fmt, fmt.TIME_WORDS)), \
        "别的脚本再抄一份 TIME_WORDS 必须被抓（当年就是少抄「闪回」出的事）"
    assert any("找不到 VOICE_ONLY" in m for lv, m in gate_format_contract(
        re.sub(r"(?m)^VOICE_ONLY\s*=.*$", "", sources["drama_format"], count=1),
        {k: v for k, v in sources.items() if k != "drama_format"}, script_fmt, fmt.TIME_WORDS)), \
        "契约模块少了定义必须被抓（否则下游脚本各自回退到手抄副本）"
    assert any("不在 TIME_WORDS 里" in m for lv, m in gate_format_contract(
        sources["drama_format"], sources, script_fmt,
        fmt.TIME_WORDS - {"黄昏"})), "文档许可「黄昏」而词表没有，场景头会被切错地点"
    assert any("只用这几个值" in m for lv, m in gate_format_contract(
        sources["drama_format"], sources, script_fmt.replace("只用这几个值", "常见取值"),
        fmt.TIME_WORDS)), "时间值的文档真源行没了，词表就成了无据自定"

    # ── 本轮新增的四道门：都盯「上一轮真实烧掉的轮次」，反例照着那个失败形态写 ──
    sk = read_doc("SKILL.md")
    scripts_all = all_script_sources()

    # C 判据 ↔ 文档 §5：正例全绿；改一侧必须红（文档 0.99 / 代码 0.92 就是分叉）
    c_sources = dict(sources, quality_score=read_doc("scripts", "quality_score.py"))
    assert not gate_content_rules(c_sources), "C 判据文档与代码此刻应同源"
    assert any("阈值" in m for _lv, m in gate_content_rules(
        dict(c_sources, quality_score=c_sources["quality_score"].replace(
            "SIM_MAX = 0.92", "SIM_MAX = 0.99")))), "代码改了阈值、文档没跟着改，必须报"
    assert any("码表" in m for _lv, m in gate_content_rules(
        dict(c_sources, quality_score=c_sources["quality_score"].replace(
            '"C14": "跨段镜头行不雷同",', '"C15": "跨段镜头行不雷同",')))), \
        "码表与文档表格对不上必须报"
    assert any("空壳" in m for _lv, m in gate_content_rules(
        dict(c_sources, quality_score=c_sources["quality_score"].replace(
            '_issue("C1"', '_fake("C1"')))), "登记了 C1 却没有判它的调用，就是空壳"

    # 缺图、叠化、无原文放行都必须有明确边界并保留 WARN/未核验状态。
    h3_doc = read_doc("references", "h3-video-prompt.md")
    assert not gate_degrade_protocol(sk, scripts_all, h3_doc), \
        f"当前降级协议应完整：{gate_degrade_protocol(sk, scripts_all, h3_doc)}"
    assert gate_degrade_protocol(sk, scripts_all, h3_doc.replace("不写假的 Image 行", "写入 Image 行")), \
        "缺图时允许编造 Image 行必须被抓"
    assert gate_degrade_protocol(sk.replace("--allow-unverified-source", "--skip-source"),
                                 scripts_all, h3_doc), "无原文放行开关从技能文档消失必须被抓"

    # 断点续跑必须经 drama.py next 进入 ledger.py next，且检查磁盘产物层级。
    assert not gate_resume_next(sk, scripts_all["ledger"], scripts_all["drama"]), \
        f"续跑入口应与磁盘判定一致：{gate_resume_next(sk, scripts_all['ledger'], scripts_all['drama'])}"
    assert gate_resume_next(sk, scripts_all["ledger"].replace("os.path.isfile(ch_txt)",
                                                              "os.path.exists(ch_txt)"),
                            scripts_all["drama"]), "续跑跳过磁盘文件存在检查必须被抓"
    assert gate_resume_next(sk.replace("drama.py next", "drama.py status"),
                            scripts_all["ledger"], scripts_all["drama"]), \
        "技能文档没有唯一续跑入口必须被抓"

    # 冷启动必须只吐 first 档，并在同项目登记已读切片；不得猜测或盲目 init。
    assert not gate_cold_start_emit(sk, scripts_all["stage_plan"]), \
        f"冷启动 emit-required 应一致：{gate_cold_start_emit(sk, scripts_all['stage_plan'])}"
    assert gate_cold_start_emit(sk, scripts_all["stage_plan"].replace("ledger.save(args.project, d)",
                                                                      "save(args.project, d)")), \
        "冷启动读过却不登记台账必须被抓"
    assert gate_cold_start_emit(sk.replace("--emit-required", "--emit-all"),
                                scripts_all["stage_plan"]), "技能没有教冷启动命令必须被抓"

    # 折叠命令逐条核验文档入口、CLI 注册和实际被折叠的调用。
    assert not gate_folded_commands(sk, scripts_all), \
        f"折叠命令实现应与文档一致：{gate_folded_commands(sk, scripts_all)}"
    assert gate_folded_commands(sk, dict(scripts_all, drama=scripts_all["drama"].replace(
        "core.apply_model(args.project, args.episode, args.file)", "core.compile(args.project)"))), \
        "drama.py apply 不再调用 apply_model 必须被抓"
    assert gate_folded_commands(sk.replace("ledger.py fill", "ledger.py evidence"), scripts_all), \
        "技能漏掉保真骨架的折叠命令必须被抓"

    docs_all = all_docs()
    slot_docs = dict(docs_all, **{"h3-video-prompt.md": "{{TODO_SHOT_1}}"})
    assert not gate_slot_contract(sources["drama_format"], scripts_all, slot_docs), \
        "槽契约四处同源、两侧都判、文档教了——正例不该报"
    assert any("没有 SLOT_RE 定义" in m for lv, m in gate_slot_contract(
        "", scripts_all, docs_all)), "真源没了必须出声（否则装配器与门禁各写一份正则）"
    assert any("又编译了一份 SLOT_RE" in m for lv, m in gate_slot_contract(
        sources["drama_format"] + "\ncheck_h3.py 用同一份",
        dict(scripts_all, check_h3="SLOT_RE = re.compile(r'x')\n" + scripts_all["check_h3"]),
        slot_docs)), "第二份定义必须被抓"
    assert any("没从 drama_format import SLOT_RE" in m for lv, m in gate_slot_contract(
        sources["drama_format"],
        dict(scripts_all, ledger=scripts_all["ledger"].replace(
            "from drama_format import SLOT_RE", "from drama_format import norm_name")),
        slot_docs)), "写骨架的那侧脱离契约必须被抓"
    assert any("没有「未填槽」" in m for lv, m in gate_slot_contract(
        sources["drama_format"],
        dict(scripts_all, check_h3=scripts_all["check_h3"].replace("未填槽", "没填完")),
        slot_docs)), "门不判残留槽 = 半成品冒充成品，必须被抓"
    # 反例要用「把槽名从文档里抹干净」的副本：现在 SKILL.md 与 references 真教了槽契约，
    # 直接拿 docs_all 当反例只会测到正例——抹掉才看得出「文档不教」会不会被抓。
    blind_docs = {k: re.sub(r"\{\{TODO", "", v) for k, v in docs_all.items()}
    assert any("{{TODO" in v for v in docs_all.values()), \
        "docs_all 里根本没有槽名——这组反例是空的，抹了个寂寞"
    assert not any("没出现" in m for lv, m in gate_slot_contract(
        sources["drama_format"], scripts_all, docs_all)), \
        "文档教了槽契约却仍报「没教」——正例误伤，教了就该放过"
    assert any("没出现 `{{TODO_`" in m for lv, m in gate_slot_contract(
        sources["drama_format"], scripts_all, blind_docs)), \
        "文档通篇不教槽契约必须被抓：模型拿到骨架只会删槽或整份重写"

    assert not gate_generated_reproducible(), \
        f"金样例就该由生成器逐字重出：{gate_generated_reproducible()}"
    import shutil as _sh
    import tempfile as _td
    _gold = os.path.join(ROOT, "tests", "fixtures", "golden")
    with _td.TemporaryDirectory() as _t:
        bad = os.path.join(_t, "g")
        _sh.copytree(_gold, bad)
        p = os.path.join(bad, "02-人物表.md")
        with open(p, "a", encoding="utf-8") as f:
            f.write("\n- **赵四**｜路人｜对手｜快\n")
        assert any("build_cast.py --check" in m for lv, m in gate_generated_reproducible(bad)), \
            "手改生成物（人物表多了一号人）必须被抓：02-人物表.md 由台账生成，改它等于伪造"
        _sh.copytree(_gold, os.path.join(_t, "g2"))
        bad2 = os.path.join(_t, "g2")
        fp = os.path.join(bad2, "fidelity", "ep-001.json")
        with open(fp, encoding="utf-8") as f:
            man = json.loads(f.read())
        man["dialogue"][0]["source_quote"] = "这句原文里根本没有" + man["dialogue"][0]["line"][:4]
        with open(fp, "w", encoding="utf-8") as f:
            f.write(json.dumps(man, ensure_ascii=False, indent=2))
        assert any("逐字不一致" in m for lv, m in gate_generated_reproducible(bad2)), \
            "清单里的出处与装配器逐字定位的结果分叉必须被抓——either 造假出处 either 手写答案"

    # 写点换行：生产 open() 必须钉 newline，否则同一项目会出现两种行尾。
    # 反例用临时目录注入：生产函数裸写要红、自测函数裸写要放过（那里不影响交付）。
    assert not gate_write_newline(), f"现状该是绿的：{gate_write_newline()[:2]}"
    _nw = _td.mkdtemp()
    with open(os.path.join(_nw, "bad.py"), "w", encoding="utf-8", newline="\n") as f:
        f.write('def produce(path):\n    open(path, "w", encoding="utf-8").write("a")\n\n'
                'def fine(path):\n    open(path, "w", encoding="utf-8", newline="\\n").write("a")\n\n'
                'def cmd_selftest():\n    open("x", "w", encoding="utf-8").write("a")\n')
    _got = gate_write_newline(_nw)
    assert any("bad.py" in m and "没钉" in m for lv, m in _got), \
        f"生产路径裸写 open() 必须被抓：{_got}"
    assert not any("fine.py" in m or "cmd_selftest" in m for lv, m in _got), \
        f"已钉 newline 的与自测里的都不该报：{_got}"
    _sh.rmtree(_nw, ignore_errors=True)

    # 元门：空壳一律 FAIL，当前源码必须为零；合成新空壳证明检测器会咬人。
    assert not gate_no_hollow_gate() and not hollow_gate_labels(), \
        f"所有注册门都应有判据：{gate_no_hollow_gate()} / {hollow_gate_labels()}"
    _saved_ast_cache = dict(_AST_CACHE)
    try:
        _AST_CACHE.clear()
        _AST_CACHE["t"] = ast.parse(
            "def gate_fake():\n    return []\n"
            "def run_all():\n    gates = [(\"fake\", lambda: gate_fake())]\n")
        assert any(lv == FAIL for lv, _ in gate_no_hollow_gate()), \
            "注册一条 return [] 空壳门必须 FAIL——否则元门只是一句口号"
    finally:
        _AST_CACHE.clear()
        _AST_CACHE.update(_saved_ast_cache)

    # 道数写死会过期（这条门自己就是数错了两次才被发现是文档没跟着改的）：
    # 从 run_all() 取真实清单，再要求 self-test 覆盖与清单逐条相等——新增门没带反例，这里直接红。
    # 缺台账的两条回归：① 别处绕开 no_ledger 直接劝 init；② no_ledger 自己丢掉回指老项目。
    # 盲 init 会让新会话把同书的老项目作废——台账归零、人物/场景提示词整本重提。
    assert not gate_failure_next_cmd(scripts_all), \
        f"现状该是绿的：{gate_failure_next_cmd(scripts_all)}"
    assert any("劝 init" in m for lv, m in gate_failure_next_cmd(dict(
        scripts_all, stage_plan=scripts_all["stage_plan"].replace(
            "ledger.no_ledger(args.project)",
            'print("✗ 没有台账，先跑 ledger.py init --project <项目>", file=sys.stderr)')))), \
        "盲 init 文案回来了却没被抓：模型照做就重建项目、重提资产"
    assert any("same_book" in m for lv, m in gate_failure_next_cmd(dict(
        scripts_all, ledger=scripts_all["ledger"].replace("same_book(project, base)", "None")))), \
        "no_ledger 不再回指近邻同书项目 = 只剩劝 init，这道门必须抓到"

    # 库文件收到 --self-test 会静默退 0：要么写真自检，要么留一行声明「谁的自检覆盖我」
    assert not gate_selftest_coverage(scripts_all), \
        f"现状该是绿的：{gate_selftest_coverage(scripts_all)}"
    marker_only = sorted(n for n, s in scripts_all.items()
                         if not _SELFTEST_HANDLER.search(s) and _NO_SELFTEST_DECL.search(s))
    assert marker_only, \
        "已经没有「只声明无自检」的库文件——这条反例和脚本里的 # no-self-test 声明一起删掉"
    _mo = marker_only[0]
    assert any("既不认 --self-test" in m for lv, m in gate_selftest_coverage(dict(
        scripts_all, **{_mo: re.sub(r"^# no-self-test", "# 库文件",
                                    scripts_all[_mo], count=1, flags=re.M)}))), \
        f"抹掉 {_mo}.py 的「无自检」声明必须被抓：扫 *.py --self-test 的人会把它当成绿"

    # 道数写死会过期（这条声明自己就数错过两次）：道数和门名都从 run_all() 取，
    # 再要求 self-test 的覆盖清单与门禁清单逐条相等——新增一道门却没写反例，这里直接红。
    labels = [n for n, _ in run_all()]
    _hollow = set(hollow_gate_labels())
    assert not _hollow, f"空壳门不允许豁免：{sorted(_hollow)}"
    real_labels = labels
    covered = ("H3 官方限 ↔ §六 表", "官方副本 ↔ 逐字校验", "官方限 ↔ 全库简写处",
               "景别词表 ↔ SIZE_TO_CLASS", "角度词表 ↔ ANGLE_WORDS", "占比预算 ↔ SIZE_BANDS",
               "机位词表 ↔ h3 §四 真源", "数字契约 ↔ check_script 常量",
               "段预算 ↔ check_h3 常量", "镜长区间 ↔ 两侧常量", "文档链接 ↔ 包内实存",
               "上游出处 ↔ 只在 PORTING.md",
               "SKILL.md ↔ 每集常驻不超载",
               "切片锚 ↔ 小节实存", "台账写入命令 ↔ record 实存",
               "提速工具 ↔ SKILL.md ↔ 脚本", "切章不许灌正文 ↔ 摘要落盘",
               "素材形态 ↔ MODE_RE", "降级协议 ↔ 命令开关实存",
               "断点续跑 ↔ next 只认磁盘", "冷启动整取 ↔ --emit-required",
               "折叠命令 ↔ SKILL.md ↔ 脚本实存",
               
               "情绪曲线 ↔ 节拍表与台账",
               "保真枚举 ↔ check_fidelity 常量", 
               "图号前缀 ↔ 各检查器正则", "打戏标记 ↔ 两道门同写法", "格式契约 ↔ 单一定义处",
               "资产骨架 ↔ build_h3 锚点小标题", "无脸禁用词 ↔ 检查器正则",
               "失败文案 ↔ 下一条命令",
               "自检覆盖 ↔ 每个脚本要么能自测要么声明",
               
               "骨架槽契约 ↔ 单一定义处",
               "生成物 ↔ 生成器可复现", "写点换行 ↔ 生产 open() 必须钉 newline",
               "门不许是空壳 ↔ 新增空壳即红",
               "C 判据 ↔ 文档 §5 ↔ 代码常量")
    assert set(covered) == set(real_labels), \
        (f"self-test 覆盖与门禁清单不一致：没有反例的门 {sorted(set(real_labels) - set(covered))}、"
         f"清单里已不存在的门 {sorted(set(covered) - set(labels))}——每道门都得能被抓到一次")
    print(f"✓ self-test 通过（{len(real_labels)} 道判据门各有正反例："
          + " / ".join(covered)
          + f"；空壳门 {_hollow}）")
    return 0


def main():
    p = argparse.ArgumentParser(description="文档 ↔ 机检 ↔ 官方 一致性自检")
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--quiet", action="store_true", help="只报问题")
    a = p.parse_args()
    return cmd_self_test(a) if a.self_test else cmd_check(a)


if __name__ == "__main__":
    sys.exit(main())
