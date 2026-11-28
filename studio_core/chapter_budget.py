#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""chapter_budget.py — 章节体量工具：字数统计 + 剧本字数↔秒折算

口径（R6）
----------
全链不再有固定时长区间 / 默认 90 秒的产品口径。折算唯一真源是
``SPEECH_RATE``：剧本字数按 **5.6 字/秒** 折算（与 check_script 的
CHARS_PER_SECOND_MAX 同一数值口径），正算 ``chars_for_seconds``、反算
``seconds_for_chars``，任何模块不许再自己乘一个「字/秒」常数。

旧「单个单元能装多少原文」的对白容量口径（SPEECH_SHARE / SOURCE_SPEECH_YIELD /
EP_SECONDS_* / estimate_episode_range / capacity_reference_from_accepted）
是旧拆分时代的产物，不迁移，随 episode_budget.py 一起删除。

本脚本做什么
------------
  1. 把原著按章节目录切成 ``[(章号, 标题, 章节正文)]``（``chapter_split``）
  2. 数一章里有多少对白字 / 叙述字（``analyse``），只统计引号内台词
  3. ``digest``：把一章压成「可演料」——逐句对白带说话线索 + 叙述段摘要，
     供「章节要素提取」agent 一次读完，不用回原文翻第二遍
  4. ``report``：逐章体量报表（CLI ``--chapter`` 只看某一章）

用法：
    python chapter_budget.py <原著.txt>                  # 整本，逐章报
    python chapter_budget.py <原著.txt> --chapter 1      # 只看第 1 章
    python chapter_budget.py <原著.txt> --json           # 机器可读
    python chapter_budget.py <原著.txt> --digest         # 章节摘要落盘
    python chapter_budget.py --self-test
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from typing import Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── 折算口径唯一真源：剧本字数 5.6 字/秒（文档与门禁都从这里派生，别各抄一份）──
SPEECH_RATE = 5.6


def normalize_target_seconds(value, fallback: float = 0.0) -> float:
    """目标秒数的数值清洗（唯一入口）：只清脏值，不做任何区间夹取。

    规则：None / 非数字 / bool / NaN / inf / <=0 → ``fallback``（fallback 自身
    非法时退 0.0）；合法值原样返回（保精度，不四舍五入）。

    ⛔ 永不抛异常：旧数据里的脏值只影响本次计算，不得让整份计划读不出来。
    ⛔ 不写盘：调用方只能拿返回值做计算。
    """
    try:
        fallback_sec = float(fallback)
    except (TypeError, ValueError):
        fallback_sec = 0.0
    if not math.isfinite(fallback_sec) or fallback_sec < 0:
        fallback_sec = 0.0
    # bool 是 int 的子类，float(True)=1.0 会被当成「1 秒」——先挡掉，按脏值处理。
    if isinstance(value, bool):
        return fallback_sec
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return fallback_sec
    if not math.isfinite(seconds) or seconds <= 0:
        return fallback_sec
    return seconds


def target_seconds_for(plan: dict, chapter: int) -> float:
    """该章的目标秒数（**唯一实现**）：按该章字数折算，无字数退 fallback(0.0)。

    新口径计划（C-STORE@1）不存 target_seconds，时长一律由字数现算：
    ``seconds_for_chars(chapter 条目的 chars)``。章条目缺失 / 无字数 / 脏值
    都返回 0.0，由调用方决定 0 的语义——决策链不因一个坏值编造数字。
    """
    if not isinstance(plan, dict):
        return 0.0
    rows = plan.get("chapters")
    if not isinstance(rows, list):
        return 0.0
    try:
        wanted = int(chapter)
    except (TypeError, ValueError):
        return 0.0
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            if int(row.get("chapter")) != wanted:
                continue
        except (TypeError, ValueError):
            continue
        try:
            chars_value = int(row.get("chars") or 0)
        except (TypeError, ValueError):
            chars_value = 0
        if chars_value > 0:
            return seconds_for_chars(chars_value)
        return 0.0
    return 0.0


# 引号对：中英文都收。中文网文用全角 “”，转载/校对稿常用直角引号。
_QUOTE_PAIRS = [("“", "”"), ("「", "」"), ("『", "』"), ("\"", "\"")]
_CHAPTER_PATTERNS = [
    re.compile(r"^\s*第\s*([零一二三四五六七八九十百千万0-9]{1,10})\s*章[\s　:：、\.]*(.*)$"),
    re.compile(r"^\s*Chapter\s+(\d{1,4})\b[\s　:：、\.\-]*(.*)$", re.I),
]


def _find_quoted(text):
    """抽出所有引号内的内容。返回 [(起始位置, 台词文本)]。"""
    out = []
    for lq, rq in _QUOTE_PAIRS:
        if lq == rq:
            for m in re.finditer(r'"([^"]*)"', text):
                out.append((m.start(), m.group(1)))
            continue
        for m in re.finditer(re.escape(lq) + r"([^" + re.escape(rq) + r"]*)" + re.escape(rq), text):
            out.append((m.start(), m.group(1)))
    out.sort()
    return out


def _nonws(s):
    return len(re.sub(r"\s", "", s or ""))


def chapter_split(text) -> list[tuple[int, str, str]]:
    """切成 [(章号, 标题, 章节正文)]。单章文件（无标题）→ 整篇作一章。"""
    lines = text.splitlines()
    hits = []
    for i, line in enumerate(lines):
        if len(line) > 80:
            continue
        for pat in _CHAPTER_PATTERNS:
            m = pat.match(line)
            if m:
                num = m.group(1)
                try:
                    num = int(num)
                except ValueError:
                    cn = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
                          "七": 7, "八": 8, "九": 9, "十": 10}
                    num = cn.get(num, 0)
                if num > 0:
                    hits.append((i, num, (m.group(2) or "").strip()))
                break
    if not hits:
        return [(1, "", text)]
    out = []
    for k, (idx, num, title) in enumerate(hits):
        end = hits[k + 1][0] if k + 1 < len(hits) else len(lines)
        out.append((num, title, "\n".join(lines[idx:end])))
    return out


def chars_for_seconds(seconds: float, rate=SPEECH_RATE, share=None) -> int:
    """**唯一换算入口（正算）**：秒 → 剧本字数（``round(秒 × 折算语速)``）。

    ``share`` 仅为旧签名兼容保留，不参与折算——新口径没有「对白占比」这个
    中间系数，整条链只有 5.6 字/秒一个数。
    """
    seconds = max(0.0, float(seconds or 0.0))
    rate = float(rate or SPEECH_RATE)
    if rate <= 0:
        raise ValueError("折算语速必须为正数：%r" % (rate,))
    return int(round(seconds * rate))


def seconds_for_chars(chars: int, rate=SPEECH_RATE, share=None) -> float:
    """**唯一换算入口（反算）**：字数 → 秒（同一组常量，不另立系数）。

    ``share`` 仅为旧签名兼容保留，不参与折算。
    """
    chars = max(0.0, float(chars or 0.0))
    rate = float(rate or SPEECH_RATE)
    if rate <= 0:
        raise ValueError("折算语速必须为正数：%r" % (rate,))
    return chars / rate


def script_body_floor(target_seconds, source_chars: int = 0) -> int:
    """生成通道的剧本正文下限（**唯一实现**，C-FLOOR@1）。

    口径：``max(秒 × SPEECH_RATE ÷ 2, 原文可见字数 ÷ 2)``——两项都是「半程
    兜底」，不是密度要求：只拦「把一章写成半章」的腰斩稿；节奏合不合拍由
    时长折算判（台词字/语速 + 动作拍×拍时），不由字数判。

    ⛔ 不许在这里另乘一个「字/秒」密度常数。旧口径 ``秒 × 20`` 把正文当配额，
       是 5.6 字/秒的 3.57 倍，任何忠实改编都不可能达标（476 秒的章要 9521
       字，而原文只有 2666 字），模型三写三败——下限本身不可达时，门禁再
       「正确」也只是稳定地拒绝一切稿。
    """
    sec = normalize_target_seconds(target_seconds)
    by_seconds = chars_for_seconds(sec) // 2 if sec > 0 else 0
    try:
        src = max(int(source_chars or 0), 0)
    except (TypeError, ValueError):
        src = 0
    return max(by_seconds, src // 2)


def analyse(body, rate=SPEECH_RATE):
    """一章的体量统计：对白字数 / 叙述字数 / 占比 / 逐句引文位置。"""
    quotes = _find_quoted(body)
    dialogue_chars = sum(_nonws(t) for _, t in quotes)
    total_chars = _nonws(body)
    narration_chars = max(0, total_chars - dialogue_chars)
    return {
        "total_chars": total_chars,
        "dialogue_chars": dialogue_chars,
        "narration_chars": narration_chars,
        "dialogue_ratio": (dialogue_chars / total_chars) if total_chars else 0.0,
        "quote_count": len(quotes),
        "quotes": [{"pos": p, "text": t, "chars": _nonws(t)} for p, t in quotes],
    }


# ── 章节摘要：一次读完这一章的「可演料」，不必反复翻原文 ──────────────
# 说话人归属：网文常见「叶飞道：」「“……”叶飞冷笑」两种写法，都收。
#
# 难点：人名后面常常直接跟形容词（「张超冷笑」），正则会切出「张超冷」。
# 解法两条：
#   ① 剥掉已知形容词后缀（冷笑/大笑/低声…），只留人名；
#   ② 用**本章人名名册**做校验——名册从「X道：」「名为X」这类明确处收，
#      认不出来的说话人**留空**，宁可空着也不编一个错名字进剧本。
_VERB_ADJ = ("冷笑", "大笑", "大喊", "低声", "沉声", "轻声", "缓声", "怒斥", "斥责",
             "开口", "冷笑一声", "怒喝")
_SPEAKER_BEFORE = re.compile(r"([一-鿿]{2,4}?)(?:道|说|问|答|喊|吼|叫|叹|哼|笑)")
_SPEAKER_AFTER = re.compile(
    r"[”\"」』]\s*[，,]?\s*([一-鿿]{2,4}?)(?=(?:道|说|问|答|喊|吼|叫|笑|叹|哼|冷笑|大笑|大喊|低声|沉声|开口|怒|斥|骂))")
# 明确的人名出处：这些位置的捕获几乎不会切错，用来建名册
_NAME_DECL = re.compile(r"(?:名为|叫做|名叫|姓)\s*([一-鿿]{2,4})")

# 说话动词与形容成分：切出来的名字里含这些字 → 那是短语，不是人名。
# ⛔ 不能按「名字里含某个字」判断——按字黑名单会误杀人名，
#    只在「整词都是动词」时才当短语。
_VERB_WORDS = ("道", "说", "问", "答", "喊", "吼", "叫", "叹", "哼", "笑", "骂",
               "冷笑", "大笑", "大喊", "低声", "沉声", "怒斥", "斥责", "喊道",
               "说道", "吼道", "嘲讽", "嘲笑", "嚣张", "反讽", "怒喝")


def _strip_adj(name):
    """剥掉人名后面的形容词后缀：「张超冷笑」→「张超」。"""
    for adj in sorted(_VERB_ADJ, key=len, reverse=True):
        if name.endswith(adj) and len(name) > len(adj):
            return name[:-len(adj)]
    # 半个形容词：尾字是某个形容词的第一个字
    for adj in _VERB_ADJ:
        if len(name) > 1 and name[-1] == adj[0]:
            return name[:-1]
    return name


# 引导动词（说话动词）：段首名字后面可能紧跟一个
_VERB_TAIL_CHARS = "道说问答喊吼叫叹哼笑骂"


def _strip_verb_tail(name):
    """剥掉段首名字尾部的引导动词与状语：「叶飞道」→「叶飞」、「叶飞反讽」→「叶飞」。

    剥完至少要留两字（人名最短两字），单字不认。
    """
    changed = True
    while changed and len(name) > 2:
        changed = False
        # 先剥整词（冷笑 / 反讽 / 说道 …）
        for adj in sorted(_VERB_ADJ + _VERB_WORDS, key=len, reverse=True):
            if name.endswith(adj) and len(name) - len(adj) >= 2:
                name = name[:-len(adj)]
                changed = True
                break
        if changed:
            continue
        # 再剥单字动词尾（「叶飞道」）
        if len(name) > 2 and name[-1] in _VERB_TAIL_CHARS:
            name = name[:-1]
            changed = True
    return name


# 人名前面出现这些字，说明切到的是**短语的一部分**而不是人名：
# 「叶飞**的**鼻子嚣张道」切出「鼻子嚣张」——「的」前一个字就是它。
_BAD_PREFIX = "的了着过和与向对把被就都也还又再很更太最在从给让往朝向共计"


def _all_verbs(name):
    """这个名字是不是**整词**都是动词成分（「反讽嘲笑」「嚣张」）。"""
    if len(name) < 2:
        return False
    i = 0
    while i < len(name):
        for v in sorted(_VERB_WORDS, key=len, reverse=True):
            if name.startswith(v, i):
                i += len(v)
                break
        else:
            return False
    return True


def _name_ok(name, src, start):
    """这个切出来的名字像不像人名？

    判据一：名字前面不能是结构助词/介词（「叶飞的鼻子」里的「鼻子」）。
    判据二：名字本身不能含助词。
    判据三：名字里不能含**说话动词/形容成分**——那是从引导句里切出来的短语。
    """
    if not name or len(name) < 2:
        return False
    if any(c in name for c in "的地得了着"):
        return False
    if _all_verbs(name):
        return False
    if start > 0 and src[start - 1] in _BAD_PREFIX:
        return False
    return True


def _known_before(window, known):
    """窗口里**出现位置最靠后**的那个已确认名字（允许中间夹状语）。

    「叶飞反讽嘲笑」→ 已知名有「叶飞」→ 返回它（不是「反讽嘲笑」）。
    """
    best = ""
    best_pos = -1
    for n in known:
        if len(n) < 2:
            continue
        pos = window.rfind(n)
        if pos > best_pos:
            best, best_pos = n, pos
    return best


def _collect_roster(body, known):
    """收名册。认人只能靠**段首名字**——网文的引导句是
    「张超指着叶飞的鼻子嚣张道：」，名字在段首，离动词好几个字。
    名册来源：
      ① 明写姓名：「名为X」「叫做X」「姓X」
      ② 段首 + 引导动词 + 冒号：「张超指着……道：」
      ③ 台账已登记的角色名（``--names`` / ledger.json）——最可靠
    """
    roster = set(known)
    for m in _NAME_DECL.finditer(body):
        roster.add(m.group(1))
    paras = _split_paragraphs(body)
    for _ in range(3):
        before = len(roster)
        for para in paras:
            # 段首的名字 + 段内有引导动词冒号 → 收进名册
            m = re.match(r"^[\s　　]*([一-鿿]{2,4})", para)
            if not m:
                continue
            cand = m.group(1)
            # 名字后面可能紧跟引导动词，先剥掉尾部动词再验，
            # 否则「叶飞道」会因含「道」被误杀。
            cand = _strip_verb_tail(cand)
            if not _name_ok(cand, para, 0):
                continue
            if re.search(r"[一-鿿]{0,8}(?:道|说|问|答|喊|吼|叫|叹|哼|笑|冷笑|大笑|大喊|低声|沉声|怒斥|斥责|喊道|说道|吼道)：", para):
                roster.add(cand)
        if len(roster) == before:
            break
    return roster


def _roster(body, extra=()):
    """本章的人名名册：只收**站得住**的名字，只用来校验，不用来凭空造名字。

    ⛔ 绝不能无条件从「X冷笑」这种位置收——「张超指着叶飞的鼻子嚣张道」会切出
    「鼻子嚣张」，进名册后反而给误切开了后门。
    """
    return _collect_roster(body, set(extra))


def _lead_name(para, roster):
    """段落**开头**那个已确认的名字。

    真实网文的引导句长这样：「张超指着叶飞的鼻子嚣张道：」——名字在**段首**，
    中间夹着叙述，离说话动词还有好几个字。所以认人只能从**段首**找，
    不能从动词往前切（那会切出「鼻子嚣张」这种短语）。
    """
    for n in sorted(roster, key=len, reverse=True):
        if len(n) < 2:
            continue
        m = re.match(r"^[\s　　]*(" + re.escape(n) + r")", para)
        if m:
            return n
    return ""


def _speaker_for_para(para, quote_pos, roster, next_lead=""):
    """这段里这句对白是谁说的。

    两条依据：
      ① 本段开头有名字 → 段首那个（网文最常见：「张超……道：“…”」）
      ② 本段以对白开头 → 看**下一段**开头的名字（网文常把说话人写在下一段）
    认不出就返回空串——宁可空着，也不编一个错名字进剧本。
    """
    lead = _lead_name(para, roster)
    if lead:
        # 段首名字后面必须真的跟着对白，才算这段的对白说话人
        if para.find("“") != -1 or para.find("\"") != -1:
            return lead
    if next_lead:
        return next_lead
    return ""


def _speaker_for(body, pos, roster=None):
    """单句级别的兜底：引号前后最近的引导句。认不出就返回空串。"""
    before = body[max(0, pos - 40):pos]
    after = body[pos:pos + 60]
    for pat, src in ((_SPEAKER_BEFORE, before), (_SPEAKER_AFTER, after)):
        for m in pat.finditer(src):
            head = m.group(1)
            got = _known_before(head, roster or ())
            if got:
                return got
            name = _strip_adj(head)
            if not _name_ok(name, src, m.start(1)):
                continue
            if roster is None or name in roster:
                return name
    return ""


def _split_paragraphs(body):
    """按空行切段，保留段内换行。"""
    return [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]


def _ctx(paras, idx, width=34):
    """某段的邻接叙述摘要（上段 + 下段），用来当说话线索。"""
    out = []
    for j in (idx - 1, idx + 1):
        if 0 <= j < len(paras):
            flat = re.sub(r"\s+", "", paras[j])
            out.append(flat[:width] + ("…" if len(flat) > width else ""))
    return out


def digest(body, rate=SPEECH_RATE, names=()):
    """把一章压成「可演料」：逐句对白（带说话线索）+ 叙述段摘要 + 体量统计。

    这是**给「章节要素提取」agent 一次读完**用的：拿到 digest 就知道这章
    有哪些台词、谁说的、叙述在讲什么——不用再回原文翻第二遍。

    网文的说话人常靠**邻接叙述**交代，正则认不全。所以每句对白都带上下段
    摘要，模型看一眼摘要就能定人——**一次读完就够，不用回原文**。

    ``names``：已知角色名（台账里的），进名册后说话人识别更准。
    """
    st = analyse(body, rate)
    paras = _split_paragraphs(body)
    roster = _roster(body, names)

    # 每段开头的名字（段首认人），供「本段以对白开头、看下一段」用
    leads = [_lead_name(p, roster) for p in paras]

    lines = []
    dialogues = []
    for pi, para in enumerate(paras, 1):
        qs = _find_quoted(para)
        if qs:
            next_lead = leads[pi] if pi < len(leads) else ""
            ctx = _ctx(paras, pi - 1)
            for pos, text in qs:
                sp = _speaker_for_para(para, pos, roster, next_lead)
                if not sp:
                    sp = _speaker_for(para, pos, roster)
                item = {"para": pi, "speaker": sp, "text": text.strip(),
                        "chars": _nonws(text), "ctx": ctx}
                dialogues.append(item)
                tag = sp + "：" if sp else ""
                if not sp and ctx:
                    # 线索最多两条（上段 + 下段），首尾段落只有一条
                    hint = (f"    ← 线索：{ctx[0]}…{ctx[1]}" if len(ctx) >= 2
                            else f"    ← 线索：{ctx[0]}")
                else:
                    hint = ""
                lines.append(f"  [{pi}] {tag}「{text.strip()}」"
                             f"（{item['chars']}字）{hint}")
        else:
            flat = re.sub(r"\s+", "", para)
            head = flat[:46] + ("…" if len(flat) > 46 else "")
            lines.append(f"  [{pi}] （叙述 {len(flat)}字）{head}")

    st["paragraphs"] = len(paras)
    st["dialogues"] = dialogues
    st["digest_lines"] = lines
    st["roster"] = sorted(roster)
    return st


def _ledger_names(project):
    """从台账 ledger.json 读已登记的角色名（最可靠的名册来源）。"""
    if not project:
        return []
    path = os.path.join(project, "ledger.json")
    if not os.path.isfile(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    out = []
    for c in data.get("characters") or []:
        n = c.get("name") if isinstance(c, dict) else c
        if n:
            out.append(str(n))
    return out


def cmd_digest(args):
    """出章节摘要。**默认写文件**，不往 stdout 灌全文。

    ⛔ 为什么默认落盘：摘要要读进模型上下文，如果每次运行都重新读章、
    重新打印，AI「调参数看效果」就等于把同一章读了 N 遍。落盘后：
    写一次 → 读一次文件 → 之后随便查文件，原文**不再进上下文**。
    """
    with open(args.novel, encoding="utf-8", errors="replace") as f:
        text = f.read()
    chapters = chapter_split(text)
    picked = [(n, t, b) for n, t, b in chapters if not args.chapter or n == args.chapter]
    if not picked:
        print(f"✗ 没找到第 {args.chapter} 章", file=sys.stderr)
        return 2
    names = set(args.names or []) | set(_ledger_names(args.project))
    out = []
    for num, title, body in picked:
        d = digest(body, args.rate, names)
        head = f"第 {num} 章" + (f" · {title}" if title else "")
        out.append(f"═══ {head} ═══")
        out.append(f"原文 {d['total_chars']:,} 字 = 对白 {d['dialogue_chars']:,} 字"
                   f"（{d['dialogue_ratio']:.0%}，{d['quote_count']} 句）+ 叙述 {d['narration_chars']:,} 字"
                   f"｜{d['paragraphs']} 段")
        if d["roster"]:
            out.append(f"→ 名册：{'、'.join(d['roster'])}")
        out.append("─ 可演料 ─")
        out.extend(d["digest_lines"])
        out.append("")
    blob = "\n".join(out)

    # 落盘：默认写到章节文件旁边，命名 <章>.digest.md
    dest = args.out
    if not dest and args.chapter:
        base = os.path.splitext(args.novel)[0]
        dest = f"{base}.digest.md"
    if dest:
        try:
            with open(dest, "w", encoding="utf-8", newline="\n") as f:
                f.write(blob)
        except OSError as e:
            print(f"✗ 写不了 {dest}：{e.strerror or e}", file=sys.stderr)
            return 2
        print(f"✓ 摘要已写：{dest}（{len(blob):,} 字符）")
        print("  → 用 Read 读这个文件；**不要再回原文**。")
        return 0

    # 只有显式要求 stdout 才打印
    print(blob)
    return 0


def report(path, chapter: Optional[int] = None, rate=SPEECH_RATE):
    """逐章体量报表：读原著文件，``--chapter`` 只看某一章。"""
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    chapters = chapter_split(text)
    rows = []
    for num, title, body in chapters:
        if chapter and num != chapter:
            continue
        rows.append(dict(analyse(body, rate), num=num, title=title))
    return rows


def cmd_report(args):
    rows = report(args.novel, args.chapter, args.rate)
    if not rows:
        print(f"✗ 没找到第 {args.chapter} 章", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    print(f"折算口径：剧本字数 {args.rate} 字/秒（唯一真源 chapter_budget.SPEECH_RATE）\n")
    for r in rows:
        head = f"第 {r['num']} 章" + (f" · {r['title']}" if r["title"] else "")
        print(f"{head}")
        print(f"  原文 {r['total_chars']:,} 字（对白 {r['dialogue_chars']:,} 字 / "
              f"{r['dialogue_ratio']:.0%}，{r['quote_count']} 句；叙述 {r['narration_chars']:,} 字）")
        if args.verbose:
            for q in r["quotes"]:
                t = q["text"]
                print(f"     · [{q['chars']:>2}字] {t[:44]}")
        print()
    return 0


def cmd_selftest(_args):
    # 1. 对白只算引号内的，叙述不算（「你好，世界。」= 6 字：含逗号）
    a = analyse("他说了一句话。“你好，世界。”然后走了。")
    assert a["dialogue_chars"] == 6, f"对白字数算错：{a['dialogue_chars']}"
    assert a["quote_count"] == 1
    assert a["narration_chars"] == a["total_chars"] - 6

    # 2. 全角引号 / 直角引号 / 直引号都要认
    for s in ["“甲”", "「甲」", "\"甲\""]:
        b = analyse(s)
        assert b["dialogue_chars"] == 1, f"{s} 没被认成对白"

    # 3. 单章文件（无章标题）→ 整篇算一章
    chs = chapter_split("第1章 他是个疯子\n正文甲。\n正文乙。")
    assert len(chs) == 1 and chs[0][0] == 1, f"单章识别错：{chs}"
    chs2 = chapter_split("正文甲。\n正文乙。")
    assert len(chs2) == 1, "无标题文件应整篇作一章"

    # 4. 多章切分
    chs3 = chapter_split("第1章 甲\nA。\n第2章 乙\nB。\n第3章 丙\nC。")
    assert [c[0] for c in chs3] == [1, 2, 3], f"多章切分错：{[c[0] for c in chs3]}"

    # 5. 唯一换算入口：5.6 字/秒正反可逆，数值契约可手算复现
    assert SPEECH_RATE == 5.6, "折算语速唯一真源必须是 5.6"
    assert chars_for_seconds(60) == 336, chars_for_seconds(60)
    assert chars_for_seconds(90) == 504, chars_for_seconds(90)
    assert abs(seconds_for_chars(336) - 60.0) < 1e-9
    assert abs(seconds_for_chars(336, rate=5.6) - seconds_for_chars(336)) < 1e-9
    assert chars_for_seconds(0) == 0

    # 6a. normalize_target_seconds：脏值回退 fallback，永不抛
    for bad, fallback, want in (
            (None, 0.0, 0.0), (0, 0.0, 0.0), (-1, 0.0, 0.0),
            ("x", 0.0, 0.0), ("", 0.0, 0.0), (True, 5.0, 5.0),
            (float("nan"), 7.0, 7.0), (float("inf"), 7.0, 7.0)):
        got = normalize_target_seconds(bad, fallback=fallback)
        assert got == want, "normalize_target_seconds(%r) 应为 %s，实际 %s" % (bad, want, got)
    # 6b. 合法值原样返回（保精度），不做任何区间夹取
    for value, want in ((45, 45.0), (200, 200.0), (60, 60.0), (77.5, 77.5)):
        got = normalize_target_seconds(value)
        assert got == want, "normalize_target_seconds(%r) 应原样返回 %s，实际 %s" % (value, want, got)
    assert isinstance(normalize_target_seconds(None), float)
    assert normalize_target_seconds(90) == 90.0, "合法值原样返回，不夹取"

    # 7. target_seconds_for：按该章字数折算，章缺失/无字数退 0.0
    plan = {"chapters": [
        {"chapter": 1, "chapter_id": "CH-001", "chars": 336},
        {"chapter": 2, "chapter_id": "CH-002", "chars": 0},
    ]}
    assert abs(target_seconds_for(plan, 1) - 60.0) < 1e-9, target_seconds_for(plan, 1)
    assert target_seconds_for(plan, 2) == 0.0
    assert target_seconds_for(plan, 3) == 0.0
    assert target_seconds_for(None, 1) == 0.0
    assert target_seconds_for({}, 1) == 0.0

    # 7b. 正文下限与 5.6 同源：476 秒的章是 1333 字级别，不是旧口径的 9521
    sec476 = 2666 / SPEECH_RATE
    assert script_body_floor(sec476, 3007) == 1503, script_body_floor(sec476, 3007)
    assert script_body_floor(sec476, 0) == 1333, script_body_floor(sec476, 0)
    assert script_body_floor(sec476, 3007) < int(sec476 * 20), "下限不得再回到 20 字/秒口径"
    assert script_body_floor(0, 0) == 0 and script_body_floor(None, 0) == 0

    # 8. digest：逐句对白带说话人，叙述段单独标出
    dg = digest("他站了起来。\n\n叶飞道：“你要走就走。”\n\n张超冷笑：“我偏不走。”")
    assert dg["paragraphs"] == 3, f"段数不对：{dg['paragraphs']}"
    assert len(dg["dialogues"]) == 2, f"对白句数不对：{len(dg['dialogues'])}"
    assert dg["dialogues"][0]["speaker"] == "叶飞", \
        f"说话人没认出来：{dg['dialogues'][0]['speaker']!r}"
    assert dg["dialogues"][1]["speaker"] == "张超", \
        f"引号后说话人没认出来：{dg['dialogues'][1]['speaker']!r}"
    assert dg["dialogues"][0]["text"] == "你要走就走。"
    assert any("叙述" in ln for ln in dg["digest_lines"]), "叙述段没标出来"

    # 9. 认不出说话人时留空，不许编一个
    dg2 = digest("“谁在说话？”")
    assert dg2["dialogues"][0]["speaker"] == "", \
        f"认不出就不该编：{dg2['dialogues'][0]['speaker']!r}"

    # 10. 名册不能被误切污染：「张超指着叶飞的鼻子嚣张道：」不能切出「鼻子嚣张」
    dirty = digest("张超指着叶飞的鼻子嚣张道：“有种的出手啊！”", names=["张超"])
    assert "鼻子嚣张" not in dirty["roster"], \
        f"名册混进了垃圾名：{dirty['roster']}"
    assert dirty["dialogues"][0]["speaker"] != "鼻子嚣张", \
        f"误切成了 {dirty['dialogues'][0]['speaker']!r}"

    # 11. 名册里有的名字才认（用 --names/台账传入）
    ok = digest("张超道：“过来。”", names=["张超"])
    assert ok["dialogues"][0]["speaker"] == "张超", \
        f"名册内的名字该认出来：{ok['dialogues'][0]['speaker']!r}"

    print("✓ self-test 通过（对白/叙述分离 / 三种引号 / 单章文件 / 多章切分 / "
          "5.6 字/秒换算正反可逆 / normalize 只清洗不夹取 / "
          "target_seconds_for 按章字数折算 / 摘要带说话人 / "
          "认不出说话人不编 / 名册不被误切污染）")
    return 0


def main():
    p = argparse.ArgumentParser(description="章节体量工具：字数统计与剧本字数↔秒折算")
    p.add_argument("novel", nargs="?", help="原著 txt 路径")
    p.add_argument("--chapter", type=int, help="只看某一章")
    p.add_argument("--rate", type=float, default=SPEECH_RATE,
                   help="折算语速（剧本字数/秒，默认 5.6）")
    p.add_argument("--verbose", action="store_true", help="列出每句对白")
    p.add_argument("--digest", action="store_true",
                   help="输出章节摘要（逐句对白带说话人 + 叙述段）")
    p.add_argument("--out", help="摘要写到哪个文件（配 --digest；不给则写 <章>.digest.md）")
    p.add_argument("--names", nargs="*", default=[],
                   help="已知角色名（说话人识别用，可多个）")
    p.add_argument("--project", help="项目目录（从台账读已登记角色名）")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args()
    if args.self_test:
        return cmd_selftest(args)
    if args.digest:
        return cmd_digest(args)
    if not args.novel:
        p.print_help()
        return 2
    return cmd_report(args)
