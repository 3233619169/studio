#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""episode_budget.py — 一集能装多少原文：按**对白时长**算，不按原文字数

为什么不用原文字数
------------------
短剧的时长由「演员要把话说完」决定，不由「作者写了多少字」决定。一章里
叙述占比高（回忆、设定、环境描写）时，按原文字数拆集会把一集塞成两集——
每一集都在演画面没有话的地方，节奏被稀释，台词占比反而做不上去。

行业口径（四家独立开源项目收敛到同一值）
----------------------------------------
  · 短剧剧本类项目给的中文对白语速都是 **4.5 字/秒**（shuohao-skills /
    short-drama-factory / huobao-drama / waoowaoo 各自独立给出同一数）。
  · 单集对白占全片时长的 **60%~75%**（factory 给的是「全片对白占比宜
    60~75%」；huobao 用「台词字数 ÷ 4.5 + 2 秒表演余量」估段落时长）。
  · 所以一集的对白容量 = 单集秒数 × 对白占比 × 4.5 字/秒。以 **60 秒基准**算
    ≈ **162~202 字**；产品默认单集 **90 秒**（区间 60~180 秒）则 ≈ 243~304 字。

本脚本做什么
------------
  1. 数一章里有多少**对白字**（只统计引号内的台词，叙述不算）
  2. 按上面的口径算出这一章**能撑几集**
  3. 报出每个对白字所在的原句位置（供人工核对，不自动切集）
  4. 全剧容量诊断（`estimate_episode_range` / `--estimate`）：全剧原文总字数 →
     **集数建议区间 + 依据**，用来解释「为什么是这个量级」。只给建议，不锁集数。

它不做什么：不替代 `ledger.py plan`。拆集切点仍然由「一个完整冲突单元」
决定——本脚本只回答「这一章大概值几集」，是**上限提示**，不是分配指令。

用法：
    python episode_budget.py <原著.txt>                  # 整本，逐章报
    python episode_budget.py <原著.txt> --chapter 1      # 只看第 1 章
    python episode_budget.py <原著.txt> --json           # 机器可读
    python episode_budget.py --estimate 100000           # 全剧容量诊断：总字数 → 集数区间
    python episode_budget.py --self-test
"""

import argparse
import json
import math
import os
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── 行业口径常量（唯一真源；文档与门禁都从这里派生，别各抄一份）──
SPEECH_RATE = 4.5        # 中文对白语速：字/秒（四家开源项目收敛值）

# ── 单集秒数：三种语义必须分开，不许再让一个数同时当两个用 ──────────────
# MIN/DEFAULT/MAX 是**产品口径**：单集时长区间 60~180 秒、默认 90 秒，每集可以用
# 自己的 target_seconds。BASE 是**历史基准**，唯一用途是把 52~80 秒 / 13 镜 /
# 500~900 字 / 600~720 字反解成比例，再按目标秒数等比放大。
# ⛔ 历史教训：过去 EP_SECONDS=60 同时承担「默认时长」和「比例基准」，下游任何一处
#    想改默认值都会连带改掉门禁比例，反过来又不敢动默认值——这是反复出错的根因。
EP_SECONDS_MIN = 60.0
EP_SECONDS_DEFAULT = 90.0
EP_SECONDS_MAX = 180.0
EP_SECONDS = EP_SECONDS_DEFAULT   # 兼容别名：语义＝默认单集秒数，不再是 60
EP_SECONDS_BASE = 60.0            # 历史基准秒数：只用于把 52~80/13/500~900/600~720 反解成比例

SPEECH_SHARE_LO = 0.60   # 单集对白占全片时长的下限
SPEECH_SHARE_HI = 0.75   # 上限
SPEECH_SHARE = (SPEECH_SHARE_LO + SPEECH_SHARE_HI) / 2   # 0.675：换算入口用的标称占比

# 原文 → 屏幕台词的折算率：一集**最终念出来**的台词字数 ÷ 该集消耗的原文总字数。
# 依据（不是拍的）：
#   · 实证点 A：projects/12 已交付的 EP-001，原著 span 1534 字 → 剧本台词 115 字，
#     折算率 115/1534 = 0.0750。这是仓库里唯一一组「原文区间 + 同集成片剧本」配对样本。
#   · 实证点 B：旧口径 2100 字/60 秒被反解：2100 × X = 60×4.5×0.60~0.75 →
#     X = 0.0771~0.0964。旧系数相当于隐含 0.077~0.096，与实测点 A 同量级。
#   · 取实测点 A（0.075）：它对原文更保守（同样原文只出更少台词 → 不超时），
#     且落在旧口径隐含区间下沿，迁移时集数漂移最小。
SOURCE_SPEECH_YIELD = 0.075


def normalize_target_seconds(value, fallback=EP_SECONDS_DEFAULT):
    """把任意输入归一到 [EP_SECONDS_MIN, EP_SECONDS_MAX]（单集目标秒数的唯一入口）。

    规则（与 C-DURATION@1 逐条对应）：
      · None / 非数字（str 不能转 float）/ bool / NaN / inf / <=0 → ``fallback``（默认 90）
      · 小于 60 → 60；大于 180 → 180
      · 合法值原样返回（保精度，不四舍五入）

    ⛔ 永不抛异常：旧计划里的脏值（``"abc"``、``True``、``NaN``、45、999）只影响本次
       计算，不得让整份分集计划读不出来。
    ⛔ 不写盘：调用方只能拿返回值做计算，不许把归一结果回写既有 ``episode_plan.json``
       ——旧项目的 60 秒是合法值，回写等于偷偷改用户数据。
    """
    try:
        fallback_sec = float(fallback)
    except (TypeError, ValueError):
        fallback_sec = EP_SECONDS_DEFAULT
    if not math.isfinite(fallback_sec) or fallback_sec <= 0:
        fallback_sec = EP_SECONDS_DEFAULT
    # bool 是 int 的子类，float(True)=1.0 会被当成「1 秒」——必须先挡掉，按脏值处理。
    if isinstance(value, bool):
        return fallback_sec
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return fallback_sec
    if not math.isfinite(seconds) or seconds <= 0:
        return fallback_sec
    return min(EP_SECONDS_MAX, max(EP_SECONDS_MIN, seconds))


def target_seconds_for(plan, ep):
    """该集目标秒数：``episodes[i].target_seconds`` > 计划顶层 > 默认 90。

    脏值/缺失都过 `normalize_target_seconds`（60~180 内归一）；该集字段坏了就回退到
    计划顶层，而不是直接跳到默认值——决策链不因一个坏值跳级。
    这是**唯一实现**：`episode_plan` 与 `check_script` 都从这里转出，避免两份拷贝
    在「坏值回退到哪一层」上给出不同答案。
    """
    if not isinstance(plan, dict):
        return EP_SECONDS_DEFAULT
    plan_seconds = normalize_target_seconds(plan.get("target_seconds"))
    for row in plan.get("episodes") or []:
        if not isinstance(row, dict):
            continue
        try:
            if int(row.get("ep")) != int(ep):
                continue
        except (TypeError, ValueError):
            continue
        if row.get("target_seconds") is not None:
            return normalize_target_seconds(row.get("target_seconds"), plan_seconds)
        return plan_seconds
    return plan_seconds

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


def chapter_split(text):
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


def chars_for_seconds(seconds=EP_SECONDS_DEFAULT, rate=SPEECH_RATE, share=SPEECH_SHARE,
                      yield_=SOURCE_SPEECH_YIELD):
    """**唯一换算入口**：秒 → 对白字数 / 叙述预算 / 原文目标字数。

    整条链只有这一段代码：

        原文行字数 --(SOURCE_SPEECH_YIELD)--> 屏幕台词字数 --(SPEECH_RATE×占比)--> 秒

    正着算（拆集：「这一集要消耗多少原文」）：`source_chars = dialogue_chars / yield`
    反着算（复盘：「这段原文值几秒」）：见 `seconds_for_chars`。

    ⛔ 任何模块都**不许**再自己乘一个「字/秒」常数——要口径就调这里。
       文档见 `docs/episode-capacity-contract.md`。

    参数
    ----
    seconds : 单集标称秒数
    rate    : 中文对白语速（字/秒）
    share   : 对白占全片时长的比例（默认取 60%~75% 的中值 0.675）
    yield_  : 原文→屏幕台词折算率（默认 0.075，依据见模块常量注释）

    返回
    ----
    dict，全部为 float（取整交给调用方，避免在这里丢精度）：
      dialogue_chars      本集应写出的对白字数（**唯一真源**）
      narration_chars     为此要读的原文叙述字数（= source_chars - dialogue_chars）
      source_chars        本集应消耗的原文总字数（= dialogue_chars / yield）
      dialogue_chars_lo/hi 同一秒数在 60%/75% 占比下的对白字数区间
    """
    seconds = max(0.0, float(seconds or 0.0))
    rate = float(rate or SPEECH_RATE)
    share = min(1.0, max(0.0, float(SPEECH_SHARE if share is None else share)))
    yield_ = float(yield_ if yield_ is not None else SOURCE_SPEECH_YIELD)
    if yield_ <= 0:
        raise ValueError("原文→台词折算率必须为正数：%r" % (yield_,))

    dialogue = seconds * rate * share
    source = dialogue / yield_
    return {
        "seconds": seconds,
        "speech_rate": rate,
        "speech_share": share,
        "source_speech_yield": yield_,
        "dialogue_chars": dialogue,
        "dialogue_chars_lo": seconds * rate * SPEECH_SHARE_LO,
        "dialogue_chars_hi": seconds * rate * SPEECH_SHARE_HI,
        "narration_chars": source - dialogue,
        "source_chars": source,
    }


def seconds_for_chars(chars, rate=SPEECH_RATE, share=SPEECH_SHARE,
                      source_chars=False):
    """`chars_for_seconds` 的反向：字数 → 秒（同一组常量，不另立系数）。

    `source_chars=True` 表示传入的是**原文**字数（先按 SOURCE_SPEECH_YIELD 折算
    成台词字数）；默认传入的是**对白**字数。
    """
    chars = max(0.0, float(chars or 0.0))
    rate = float(rate or SPEECH_RATE)
    share = min(1.0, max(0.0, float(SPEECH_SHARE if share is None else share)))
    if rate <= 0 or share <= 0:
        raise ValueError("语速与对白占比必须为正数：rate=%r share=%r" % (rate, share))
    dialogue = chars * SOURCE_SPEECH_YIELD if source_chars else chars
    return dialogue / (rate * share)


def estimate_episode_range(total_source_chars, seconds_per_episode=EP_SECONDS_DEFAULT,
                           rate=SPEECH_RATE, yield_=SOURCE_SPEECH_YIELD,
                           share_lo=SPEECH_SHARE_LO, share_hi=SPEECH_SHARE_HI):
    """**全剧容量诊断**：全剧原文总字数 → 集数**建议区间**（不是硬指标，不锁集数）。

    回答的是「为什么是这个量级」——用户问「10 万字为什么分 40 集上下」时，
    这里给出可复算的区间与依据；它**不**回答「必须分成几集」，那是分集阶段
    按完整戏剧弧与有效钩子定的。

    算法（全部复用一个入口，没有第二个乘数）
    ----------------------------------------
        每集原文容量 R = chars_for_seconds(秒, share)["source_chars"]
        集数           = ceil(原文总字数 ÷ R)          # 不足一集按一集算

    浮动依据**只用既有的行业区间**，不新造系数：
      · 上界容量 R_hi：对白占片长取 SPEECH_SHARE_HI(75%) → 一集装得最多 → 集数下界 lo
      · 下界容量 R_lo：对白占片长取 SPEECH_SHARE_LO(60%) → 一集装得最少 → 集数上界 hi
      · 标称容量 R_mid：取 60%~75% 中值(67.5%)，只用来给一个「约 N 集」的参考值

    参数
    ----
    total_source_chars : 全剧原文总字数（原文全部行字数，不是台词字数）
    seconds_per_episode: 单集标称秒数

    返回
    ----
    dict：
      lo / hi            集数建议区间的下界 / 上界（整数）
      recommended        区间内的参考值（≈ 总字数 ÷ 标称容量四舍五入）
      per_ep_chars       每集标称原文容量（= chars_for_seconds 的 source_chars）
      per_ep_chars_lo/hi 同一秒数在 60% / 75% 对白占比下的每集原文容量
      basis              一句可复算的中文依据（含算式与数字）
      is_suggestion      True：任何调用方都不得把它当门禁或 target 使用
    """
    try:
        total = float(total_source_chars or 0.0)
    except (TypeError, ValueError):
        raise ValueError("原文总字数必须是数字：%r" % (total_source_chars,))
    if total < 0:
        raise ValueError("原文总字数不能为负：%r" % (total_source_chars,))
    sec = float(seconds_per_episode if seconds_per_episode is not None
                else EP_SECONDS_DEFAULT)
    if sec <= 0:
        raise ValueError("单集秒数必须为正数：%r" % (seconds_per_episode,))

    # 三个容量都从唯一换算入口派生——这里不出现任何「字/秒」字面量。
    mid = chars_for_seconds(sec, rate, SPEECH_SHARE, yield_)["source_chars"]
    hi_cap = chars_for_seconds(sec, rate, share_hi, yield_)["source_chars"]   # 一集最多装
    lo_cap = chars_for_seconds(sec, rate, share_lo, yield_)["source_chars"]   # 一集最少装

    def _episodes(cap):
        """不足一集按一集算；0 字原文返回 0 集（不假装有一集）。"""
        if cap <= 0:
            return 0
        # -1e-9：正好整除时不要被浮点误差顶成多一集
        return int(math.ceil(total / cap - 1e-9))

    lo = _episodes(hi_cap)
    hi = _episodes(lo_cap)
    recommended = min(max(int(round(total / mid)) if mid > 0 else 0, lo), hi)

    basis = (
        "全剧原文 {total:,} 字；每集原文容量按单集 {sec:g} 秒 × 对白占片长 "
        "{share_lo:.0%}~{share_hi:.0%} × {rate:g} 字/秒 ÷ 原文→台词折算 {yield_:g} 算，"
        "约 {lo_cap:,.0f}~{hi_cap:,.0f} 字/集（标称 {mid:,.0f} 字/集）→ "
        "集数 {lo}~{hi} 集，约 {rec} 集（{raw:.1f} 集取整；不足一集按一集算）。"
        "这是**容量参考，不是硬指标**：集数由完整戏剧弧与有效钩子位置决定，"
        "容量只用于单集量级自查。"
    ).format(total=int(total), sec=sec, share_lo=share_lo, share_hi=share_hi,
             rate=float(rate or SPEECH_RATE), yield_=float(yield_ or SOURCE_SPEECH_YIELD),
             lo_cap=lo_cap, hi_cap=hi_cap, mid=mid,
             lo=lo, hi=hi, rec=recommended, raw=(total / mid if mid > 0 else 0.0))
    return {
        "total_source_chars": int(total),
        "seconds_per_episode": sec,
        "per_ep_chars": mid,
        "per_ep_chars_lo": lo_cap,
        "per_ep_chars_hi": hi_cap,
        "lo": lo,
        "hi": hi,
        "recommended": recommended,
        "raw_episodes": (total / mid if mid > 0 else 0.0),
        "basis": basis,
        "is_suggestion": True,
    }


def capacity_reference_from_accepted(accepted_chars):
    """**本项目容量自校准**：已写集的 used 字数 → median / p25 / p75（纯函数）。

    上面的 243~304 字/集是「别人家的数」；本项目写到第 3 集之后就该用自己的
    实际值当基准。样本不足 3 集时不下结论——**不编造基准**，调用方继续用
    行业口径即可。

    分位取 nearest-rank（不插值），偶数样本的中位数取偏小那一侧：规则固定，
    同一批数据永远得到同一个数，不用再讨论「到底该往哪边取整」。

    返回
    ----
    dict：n / median / p25 / p75 / insufficient / is_suggestion
      insufficient   n < 3 时为 True，三个值一律 0
      is_suggestion  恒为 True：参考值，不是门禁，不得当 target 用
    """
    values = []
    if not isinstance(accepted_chars, (str, bytes)):
        try:
            items = list(accepted_chars or [])
        except TypeError:
            items = []
        for raw in items:
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            # NaN / inf / 非正数不参与基准：它们来自未写完或算错的集
            if value > 0 and math.isfinite(value):
                values.append(value)

    n = len(values)
    if n < 3:
        return {"n": n, "median": 0, "p25": 0, "p75": 0,
                "insufficient": True, "is_suggestion": True}

    ordered = sorted(values)
    p25 = ordered[max(0, int(math.ceil(0.25 * n)) - 1)]
    p75 = ordered[min(n - 1, int(math.ceil(0.75 * n)) - 1)]
    median = ordered[(n - 1) // 2]
    return {
        "n": n,
        "median": int(round(median)),
        "p25": int(round(p25)),
        "p75": int(round(p75)),
        "insufficient": False,
        "is_suggestion": True,
    }


def analyse(body, rate=SPEECH_RATE, seconds=EP_SECONDS_DEFAULT,
            share_lo=SPEECH_SHARE_LO, share_hi=SPEECH_SHARE_HI):
    """一章 → 对白统计与「能撑几集」。"""
    quotes = _find_quoted(body)
    dialogue_chars = sum(_nonws(t) for _, t in quotes)
    total_chars = _nonws(body)
    narration_chars = max(0, total_chars - dialogue_chars)

    # 容量一律从唯一入口派生：改口径只改 chars_for_seconds，不在这里另算。
    cap_lo = chars_for_seconds(seconds, rate, share_lo)["dialogue_chars"]
    cap_hi = chars_for_seconds(seconds, rate, share_hi)["dialogue_chars"]
    ep_lo = dialogue_chars / cap_hi if cap_hi else 0.0   # 乐观：集数下界
    ep_hi = dialogue_chars / cap_lo if cap_lo else 0.0   # 保守：集数上界
    return {
        "total_chars": total_chars,
        "dialogue_chars": dialogue_chars,
        "narration_chars": narration_chars,
        "dialogue_ratio": (dialogue_chars / total_chars) if total_chars else 0.0,
        "quote_count": len(quotes),
        "cap_lo": cap_lo,
        "cap_hi": cap_hi,
        "episodes_lo": ep_lo,
        "episodes_hi": ep_hi,
        "episodes": max(1, round((ep_lo + ep_hi) / 2)),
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


def _strip_adj(name):
    """剥掉人名后面的形容词后缀：「张超冷笑」→「张超」。

    正则切出来的可能是**半个**形容词（「张超冷」+ 后面的「笑」），
    所以除了整词，还要剥掉「是某个形容词前缀」的单字。
    """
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

# 说话动词与形容成分：切出来的名字里含这些字 → 那是短语，不是人名
# 「反讽嘲笑道：」「嚣张道：」切出的正是这类。
# ⛔ 但**不能**按「名字里含某个字」来判断——「张超」含「张」、「叶飞」含「飞」，
#    按字黑名单会误杀人名。只在「整词都是动词」时才当短语。
_VERB_WORDS = ("道", "说", "问", "答", "喊", "吼", "叫", "叹", "哼", "笑", "骂",
               "冷笑", "大笑", "大喊", "低声", "沉声", "怒斥", "斥责", "喊道",
               "说道", "吼道", "嘲讽", "嘲笑", "嚣张", "反讽", "怒喝")


def _all_verbs(name):
    """这个名字是不是**整词**都是动词成分（「反讽嘲笑」「嚣张」）。

    只在整词都是动词时才判为短语——按单字黑名单会误杀「张超」「叶飞」。
    """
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

# 说话动词与名字之间可能夹着状语：「叶飞**反讽嘲笑**道：」——
# 正则只会切到最后那个动词前面的四字（「反讽嘲笑」），把真正的名字落在外面。
_VERB_TAIL = re.compile(
    r"(?:道|说|问|答|喊|吼|叫|叹|哼|笑)(?=：)"
    r"(?:[一-鿿]{0,6})?$")


def _name_ok(name, src, start):
    """这个切出来的名字像不像人名？

    判据一：名字前面不能是结构助词/介词（「叶飞的鼻子」里的「鼻子」）。
    判据二：名字本身不能含助词。
    判据三：名字里不能含**说话动词/形容成分**——「反讽嘲笑」「嚣张道」
            这类是从引导句里切出来的短语，不是人名。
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
    这是解决「名字与说话动词被状语隔开」的关键：只用已确认的名字认人。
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
    """收名册。

    认人只能靠**段首名字**——网文的引导句是「张超指着叶飞的鼻子嚣张道：」，
    名字在段首，离动词好几个字。从动词往前切只会切出「鼻子嚣张」这种短语。
    所以名册来源：
      ① 明写姓名：「名为X」「叫做X」「姓X」
      ② 段首 + 引导动词 + 冒号：「张超指着……道：」「叶飞反讽嘲笑道：」
      ③ 台账已登记的角色名（`--names` / ledger.json）——最可靠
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
            # 名字后面可能紧跟引导动词（「叶飞道：」→ 候选是「叶飞道」），
            # 先剥掉尾部动词再验，否则「叶飞道」会因含「道」被误杀。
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
    「鼻子嚣张」，进名册后反而给误切开了后门。名册来源：
      ① 「名为/叫做/名叫/姓 X」——明写名字（最可靠）
      ② 「X道：」「X说：」——冒号紧跟的引导句
      ③ 台账里已登记的角色名（`--names` 传入或从 ledger.json 读）
      ④ 用 ①③ 已确认的名字，回头认领「叶飞反讽嘲行道：」这种被状语隔开的
    """
    return _collect_roster(body, set(extra))


def _lead_name(para, roster):
    """段落**开头**那个已确认的名字。

    真实网文的引导句长这样：「张超指着叶飞的鼻子嚣张道：」「叶飞反讽嘲笑道：」——
    名字在**段首**，中间夹着叙述，离说话动词（道/说）还有好几个字。
    所以认人只能从**段首**找，不能从动词往前切（那会切出「鼻子嚣张」这种短语）。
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


def digest(body, rate=SPEECH_RATE, seconds=EP_SECONDS_DEFAULT,
           share_lo=SPEECH_SHARE_LO, share_hi=SPEECH_SHARE_HI, names=()):
    """把一章压成「可演料」：逐句对白（带说话线索）+ 叙述段摘要 + 集数预算。

    这是**给 AI 一次读完**用的：拿到 digest 就知道这章有哪些台词、谁说的、
    叙述在讲什么、能撑几集——不用再回原文翻第二遍。

    网文的说话人常靠**邻接叙述**交代（「为首的人高马大的少年，晃了晃拳头」
    说的就是上一句对白的人），正则认不全。所以每句对白都带上下段摘要，
    AI 看一眼摘要就能定人——**一次读完就够，不用回原文**。

    `names`：已知角色名（台账里的），进名册后说话人识别更准。
    """
    st = analyse(body, rate, seconds, share_lo, share_hi)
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
    重新打印，AI「调参数看效果」就等于把同一章读了 N 遍——上一轮就是这么
    把一章读了 8~10 次。落盘后：写一次 → 读一次文件 → 之后随便查文件，
    原文**不再进上下文**。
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
        d = digest(body, args.rate, args.seconds, args.share_lo, args.share_hi, names)
        head = f"第 {num} 章" + (f" · {title}" if title else "")
        out.append(f"═══ {head} ═══")
        out.append(f"原文 {d['total_chars']:,} 字 = 对白 {d['dialogue_chars']:,} 字"
                   f"（{d['dialogue_ratio']:.0%}，{d['quote_count']} 句）+ 叙述 {d['narration_chars']:,} 字"
                   f"｜{d['paragraphs']} 段")
        out.append(f"→ 可撑 {d['episodes_lo']:.1f}~{d['episodes_hi']:.1f} 集，"
                   f"约 {d['episodes']} 集（按对白容量 {args.seconds:g}×{args.share_lo:.0%}~"
                   f"{args.share_hi:.0%}×{args.rate}）")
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


def report(path, chapter=None, rate=SPEECH_RATE, seconds=EP_SECONDS_DEFAULT,
           share_lo=SPEECH_SHARE_LO, share_hi=SPEECH_SHARE_HI):
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    chapters = chapter_split(text)
    rows = []
    for num, title, body in chapters:
        if chapter and num != chapter:
            continue
        rows.append(dict(analyse(body, rate, seconds, share_lo, share_hi),
                         num=num, title=title))
    return rows


def cmd_report(args):
    rows = report(args.novel, args.chapter, args.rate, args.seconds,
                  args.share_lo, args.share_hi)
    if not rows:
        print(f"✗ 没找到第 {args.chapter} 章", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    print(f"口径：中文对白 {args.rate} 字/秒 · 单集 {args.seconds:.0f} 秒 · "
          f"对白占片长 {args.share_lo:.0%}~{args.share_hi:.0%}")
    print(f"→ 一集对白容量 {args.seconds*args.share_lo*args.rate:.0f}~"
          f"{args.seconds*args.share_hi*args.rate:.0f} 字\n")
    for r in rows:
        head = f"第 {r['num']} 章" + (f" · {r['title']}" if r["title"] else "")
        print(f"{head}")
        print(f"  原文 {r['total_chars']:,} 字（对白 {r['dialogue_chars']:,} 字 / "
              f"{r['dialogue_ratio']:.0%}，{r['quote_count']} 句；叙述 {r['narration_chars']:,} 字）")
        print(f"  → 本章可撑 {r['episodes_lo']:.1f}~{r['episodes_hi']:.1f} 集，"
              f"约 {r['episodes']} 集（按对白容量，不是按原文字数）")
        print("  → 拆集切点仍由「一个完整冲突单元」决定；本行只是**上限提示**")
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

    # 3. 单集容量与集数换算：行业口径（显式 60 秒＝历史基准，数值必须逐字不变）
    #    552 字对白 ÷ (60×0.75×4.5=202.5) ≈ 2.7 集（下界）；÷ (60×0.60×4.5=162) ≈ 3.4（上界）
    c = analyse("“" + "字" * 552 + "”", seconds=60)
    assert abs(c["episodes_lo"] - 552 / 202.5) < 0.01
    assert abs(c["episodes_hi"] - 552 / 162.0) < 0.01
    assert c["episodes"] == 3, f"应约 3 集，实际 {c['episodes']}"
    # 同一段原文按默认 90 秒算，集数应当更少（容量 ×1.5 → 552 字只够 2 集）
    c90 = analyse("“" + "字" * 552 + "”")
    assert abs(c90["cap_lo"] - 243.0) < 1e-9 and abs(c90["cap_hi"] - 303.75) < 1e-9, c90
    assert c90["episodes"] == 2, f"默认 90 秒应约 2 集，实际 {c90['episodes']}"

    # 4. 纯叙述章：对白为 0 → 至少 1 集（不能算出 0 集）
    d = analyse("他站起来，走到门口，推开门。" * 10)
    assert d["dialogue_chars"] == 0
    assert d["episodes"] >= 1

    # 5. 单章文件（无章标题）→ 整篇算一章
    chs = chapter_split("第1章 他是个疯子\n正文甲。\n正文乙。")
    assert len(chs) == 1 and chs[0][0] == 1, f"单章识别错：{chs}"
    chs2 = chapter_split("正文甲。\n正文乙。")
    assert len(chs2) == 1, "无标题文件应整篇作一章"

    # 6. 多章切分
    chs3 = chapter_split("第1章 甲\nA。\n第2章 乙\nB。\n第3章 丙\nC。")
    assert [c[0] for c in chs3] == [1, 2, 3], f"多章切分错：{[c[0] for c in chs3]}"

    # 7. 叙述多、对白少的章：按对白算出的集数应明显多于按原文字数
    #    2600 字原文 + 550 字对白 → 原文字数口径 ≈1 集；60 秒对白口径 ≈3 集
    body = "“" + "字" * 550 + "”" + ("叙" * 2050)
    e = analyse(body, seconds=60)
    assert e["total_chars"] > 2600, "样本构造有误"
    assert e["episodes"] >= 3, f"叙述多的章应按对白算出 3 集，实际 {e['episodes']}"
    # 默认 90 秒：同样的对白只够约 2 集，仍明显多于按原文字数算出的 1 集
    e90 = analyse(body)
    assert e90["episodes"] >= 2, f"默认 90 秒也该 >=2 集，实际 {e90['episodes']}"
    assert e90["episodes"] < e["episodes"], "单集变长，集数应当变少"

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
    #     再把它当合法名字——那等于给误切开了后门。
    dirty = digest("张超指着叶飞的鼻子嚣张道：“有种的出手啊！”", names=["张超"])
    assert "鼻子嚣张" not in dirty["roster"], \
        f"名册混进了垃圾名：{dirty['roster']}"
    assert dirty["dialogues"][0]["speaker"] != "鼻子嚣张", \
        f"误切成了 {dirty['dialogues'][0]['speaker']!r}"

    # 11. 名册里有的名字才认（用 --names/台账传入）
    ok = digest("张超道：“过来。”", names=["张超"])
    assert ok["dialogues"][0]["speaker"] == "张超", \
        f"名册内的名字该认出来：{ok['dialogues'][0]['speaker']!r}"

    # 12. 唯一换算入口：60/90/180 三行的数值契约必须可手算复现
    #     analyse 的 cap_lo/hi 必须与入口同源，否则又成了两套口径。
    cap = chars_for_seconds(60)
    assert abs(cap["dialogue_chars"] - 60 * 4.5 * 0.675) < 1e-9, cap
    assert abs(cap["dialogue_chars"] - 182.25) < 1e-9, cap
    assert abs(cap["source_chars"] - 182.25 / 0.075) < 1e-6, cap
    assert abs(cap["narration_chars"] - (2430 - 182.25)) < 1e-6, cap
    assert abs(cap["dialogue_chars_lo"] - 162.0) < 1e-9 and abs(cap["dialogue_chars_hi"] - 202.5) < 1e-9

    cap90 = chars_for_seconds(90)
    assert abs(cap90["dialogue_chars"] - 273.375) < 1e-9, cap90
    assert abs(cap90["source_chars"] - 3645.0) < 1e-6, cap90
    assert abs(cap90["dialogue_chars_lo"] - 243.0) < 1e-9 and abs(cap90["dialogue_chars_hi"] - 303.75) < 1e-9

    cap180 = chars_for_seconds(180)
    assert abs(cap180["dialogue_chars"] - 546.75) < 1e-9, cap180
    assert abs(cap180["source_chars"] - 7290.0) < 1e-6, cap180
    assert abs(cap180["dialogue_chars_lo"] - 486.0) < 1e-9 and abs(cap180["dialogue_chars_hi"] - 607.5) < 1e-9

    assert abs(chars_for_seconds()["source_chars"] - cap90["source_chars"]) < 1e-6, \
        "默认单集秒数必须由 EP_SECONDS_DEFAULT（90）决定"

    empty = analyse("", seconds=60)
    assert abs(empty["cap_lo"] - cap["dialogue_chars_lo"]) < 1e-9, empty
    assert abs(empty["cap_hi"] - cap["dialogue_chars_hi"]) < 1e-9, empty

    # 13. 反向换算必须可逆（原文/对白两条路都回到同一个秒数）
    assert abs(seconds_for_chars(cap["dialogue_chars"]) - 60) < 1e-9
    assert abs(seconds_for_chars(cap["source_chars"], source_chars=True) - 60) < 1e-9

    # 14. 对白字数与秒数的换算**不带任何隐形系数**：182.25 字 ÷ 4.5 ÷ 0.675 = 60 秒
    assert abs(cap["dialogue_chars"] / (SPEECH_RATE * SPEECH_SHARE) - 60) < 1e-9

    # 15. 全剧容量诊断（默认 90 秒）：10 万字 → 25~31 集，约 27 集（可手算复现）
    #     4050 字/集（75% 对白占比）= 一集最多装 → 集数下界 ceil(100000/4050)=25
    #     3240 字/集（60% 对白占比）= 一集最少装 → 集数上界 ceil(100000/3240)=31
    #     标称 3645 字/集 → 100000/3645=27.43 → 约 27 集
    est = estimate_episode_range(100000)
    assert abs(est["per_ep_chars"] - cap90["source_chars"]) < 1e-6, est
    assert abs(est["per_ep_chars"] - 3645.0) < 1e-6, est
    assert abs(est["per_ep_chars_lo"] - 3240.0) < 1e-6, est
    assert abs(est["per_ep_chars_hi"] - 4050.0) < 1e-6, est
    assert (est["lo"], est["hi"], est["recommended"]) == (25, 31, 27), est
    assert est["is_suggestion"] is True and "target_episodes" not in est, \
        "容量诊断只能给区间建议，不能退化成 target"
    assert est["lo"] <= est["recommended"] <= est["hi"], est
    assert "容量参考，不是硬指标" in est["basis"], est["basis"]
    # 对外文案不再出现「容量建议」四字（用户实测被前端渲染成弹窗标题）。
    assert "容量建议" not in est["basis"], est["basis"]
    assert "单集 90 秒" in est["basis"], "依据文案必须写出本集口径的秒数"

    # 60 秒基准仍必须逐字复现旧值（10 万字 → 38~47 集，约 41 集）
    est_base = estimate_episode_range(100000, seconds_per_episode=60)
    assert abs(est_base["per_ep_chars"] - 2430.0) < 1e-6, est_base
    assert abs(est_base["per_ep_chars_lo"] - 2160.0) < 1e-6, est_base
    assert abs(est_base["per_ep_chars_hi"] - 2700.0) < 1e-6, est_base
    assert (est_base["lo"], est_base["hi"], est_base["recommended"]) == (38, 47, 41), est_base

    # 16. 反向用例：2 万字 / 0 字 / 负数
    small = estimate_episode_range(20000)
    assert (small["lo"], small["hi"], small["recommended"]) == (5, 7, 5), small
    small_base = estimate_episode_range(20000, seconds_per_episode=60)
    assert (small_base["lo"], small_base["hi"], small_base["recommended"]) == (8, 10, 8), small_base
    zero = estimate_episode_range(0)
    assert (zero["lo"], zero["hi"], zero["recommended"]) == (0, 0, 0), zero
    assert "0 集" in zero["basis"] or "0~0 集" in zero["basis"], zero["basis"]
    for bad in (-1, "不是数字"):
        try:
            estimate_episode_range(bad)
            raise AssertionError("estimate_episode_range(%r) 该抛错却返回了" % (bad,))
        except ValueError:
            pass

    # 17. 单调性：原文越多，区间不会变少；且区间随秒数可缩放（180 秒 → 容量 ×2）
    assert estimate_episode_range(500000)["lo"] > est["lo"], "原文变多集数下界却没涨"
    assert abs(est["per_ep_chars"] - 2430 * 1.5) < 1e-6, est
    est180 = estimate_episode_range(100000, seconds_per_episode=180)
    assert abs(est180["per_ep_chars"] - 2430 * 3) < 1e-6, est180
    assert est180["lo"] < est["lo"], "单集变长，集数应当变少"

    # 18. normalize_target_seconds 永不抛：脏值回退默认、越界夹到区间、不回写
    for bad, want in ((None, 90.0), (0, 90.0), (-1, 90.0), ("x", 90.0), (True, 90.0),
                      (float("nan"), 90.0), (float("inf"), 90.0), ("", 90.0),
                      (45, 60.0), (30, 60.0), (200, 180.0), (9999, 180.0),
                      (60, 60.0), (90, 90.0), (180, 180.0), ("90", 90.0), (77.5, 77.5)):
        got = normalize_target_seconds(bad)
        assert got == want, "normalize_target_seconds(%r) 应为 %s，实际 %s" % (bad, want, got)
    assert isinstance(normalize_target_seconds(None), float), "返回值必须是 float（tg 服务端不接受 str）"
    assert normalize_target_seconds(None, fallback=60) == 60.0, "fallback 必须生效"
    assert normalize_target_seconds("x", fallback=0) == EP_SECONDS_DEFAULT, \
        "fallback 本身非法时必须回退到默认 90，不能抛"

    # 19. 三种秒数语义不得混用：BASE 只做比例基准，默认值是 DEFAULT
    assert EP_SECONDS == EP_SECONDS_DEFAULT == 90.0, "EP_SECONDS 必须是指向默认值的兼容别名"
    assert (EP_SECONDS_MIN, EP_SECONDS_MAX, EP_SECONDS_BASE) == (60.0, 180.0, 60.0)
    assert EP_SECONDS_MIN <= EP_SECONDS_DEFAULT <= EP_SECONDS_MAX

    print("✓ self-test 通过（对白/叙述分离 / 三种引号 / 行业口径换算 / 纯叙述章 / "
          "单章文件 / 多章切分 / 叙述多对白少的章不被压成一集 / 摘要带说话人 / "
          "认不出说话人不编 / 名册不被误切污染 / 唯一换算入口正反可逆 / "
          "60-90-180 三行数值契约 / normalize 脏值零异常 / "
          "全剧容量诊断给区间不给 target）")
    return 0


def main():
    p = argparse.ArgumentParser(description="按对白时长算一章能撑几集")
    p.add_argument("novel", nargs="?", help="原著 txt 路径")
    p.add_argument("--chapter", type=int, help="只看某一章")
    p.add_argument("--rate", type=float, default=SPEECH_RATE, help="对白语速（字/秒，默认 4.5）")
    p.add_argument("--seconds", type=float, default=EP_SECONDS_DEFAULT,
                   help="单集目标秒数（默认 90，区间 60~180）")
    p.add_argument("--share-lo", type=float, default=SPEECH_SHARE_LO, help="对白占片长下限")
    p.add_argument("--share-hi", type=float, default=SPEECH_SHARE_HI, help="对白占片长上限")
    p.add_argument("--verbose", action="store_true", help="列出每句对白")
    p.add_argument("--digest", action="store_true",
                   help="输出章节摘要（逐句对白带说话人 + 叙述段 + 集数预算）")
    p.add_argument("--out", help="摘要写到哪个文件（配 --digest；不给则写 <章>.digest.md）")
    p.add_argument("--names", nargs="*", default=[],
                   help="已知角色名（说话人识别用，可多个）")
    p.add_argument("--project", help="项目目录（从台账读已登记角色名）")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.add_argument("--estimate", type=float, metavar="CHARS",
                   help="全剧容量诊断：全剧原文总字数 → 集数区间建议（不写 plan）")
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args()
    if args.self_test:
        return cmd_selftest(args)
    if args.estimate is not None:
        # 纯查询：只打印建议区间，不读不写任何项目文件（episode_plan.json 不受影响）。
        est = estimate_episode_range(args.estimate, args.seconds)
        if args.json:
            print(json.dumps(est, ensure_ascii=False, indent=2))
            return 0
        print("全剧容量诊断（建议区间，非硬指标）")
        print(f"  原文 {est['total_source_chars']:,} 字 → 建议 {est['lo']}~{est['hi']} 集，"
              f"约 {est['recommended']} 集")
        print(f"  依据：{est['basis']}")
        print("  → 本行只是容量参考；分集切点仍由「一个完整冲突单元」决定。")
        return 0
    if not args.novel:
        print("✗ 要给原著 txt 路径（或 --self-test）", file=sys.stderr)
        return 2
    if not os.path.isfile(args.novel):
        print(f"✗ 原著不在：{args.novel}——路径要写对；连载输入先切章：\n    "
              f'python "<技能目录>/novel_index.py" "<原著.txt>" --out "<项目目录>"',
              file=sys.stderr)
        return 2
    if args.digest:
        return cmd_digest(args)
    return cmd_report(args)


if __name__ == "__main__":
    sys.exit(main())
