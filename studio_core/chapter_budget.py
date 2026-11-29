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

本模块做什么
------------
  1. 把原著按章节目录切成 ``[(章号, 标题, 章节正文)]``（``chapter_split``）
  2. 数一章里有多少对白字 / 叙述字（``analyse``），只统计引号内台词
  3. ``digest``：把一章压成「可演料」——逐句对白带说话线索 + 叙述段摘要，
     供「章节要素提取」agent 一次读完，不用回原文翻第二遍（``novel_index`` 落盘摘要）
  4. ``report``：逐章体量报表（``ledger`` 章体量诊断调用）
"""

from __future__ import annotations

import math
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


