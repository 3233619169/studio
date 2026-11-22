#!/usr/bin/env python3
"""check_script.py — 短剧分集剧本机检（纯标准库）

检查项：
  硬性（FAIL）：单集字数、台词占比、场景数、集末钩子、集号连续
  软性（WARN）：台词单句过长、人物表外的说话人、集标题缺失

用法（`<技能目录>` = 本脚本所在目录；路径都按 --project 拼，在哪个目录敲都一样）：
    python <技能目录>/check_script.py --project <项目目录>              # 查 <项目目录>/scripts/ 全部 ep-*.md
    python <技能目录>/check_script.py <项目目录>/scripts/ep-001-008.md   # 只查一个文件
    python <技能目录>/check_script.py <文件> --project <项目目录>        # 顺带核对 02-人物表.md
    python <技能目录>/check_script.py <文件> --min 600 --max 720        # 临时改阈值
    python <技能目录>/check_script.py --self-test

退出码：0 全过 · 1 有 FAIL（「一份剧本都解析不出集号」也算 FAIL，不是跳过）· 2 用法错误或路径不存在
"""

import argparse
import glob
import json
import math
import os
import re
import sys

# 剧本格式的契约定义在同目录 drama_format.py；内置 python 的脚本模式 sys.path 不含
# 脚本目录，自己补上，否则这道门在嵌套环境里直接 ImportError。
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from drama_format import (EP_RE, DIALOGUE_RE, VOICE_ONLY, LIP_MARKER,  # noqa: E402
                          dialogue_markers, lip_state, needs_card)
from gate_scope import add_scope_args, parse_episodes_arg, in_scope   # noqa: E402
import gate_waivers as gw                       # noqa: E402  带理由豁免（台账 overrides）
# 整集对白折算语速与单集标称秒数的**唯一真源**在 episode_budget（行业口径 4.5 字/秒、
# 单集默认 90 秒、区间 60~180 秒）。这里只转引、不另立常量：容量口径（243~304 字）与
# 占比校验（台词字 ÷ 语速 = 秒）必须用同一个数，否则同一句台词在两处得到两个结论。
# `EP_SECONDS` 保留为兼容别名（语义＝默认单集秒数 90）；`EP_SECONDS_BASE`（60）只做比例基准。
from episode_budget import (SPEECH_RATE, EP_SECONDS, EP_SECONDS_MIN,   # noqa: E402,F401
                            EP_SECONDS_DEFAULT, EP_SECONDS_MAX, EP_SECONDS_BASE,
                            normalize_target_seconds)
import episode_budget                                        # noqa: E402  target_seconds_for 的唯一实现

# Windows GBK 控制台/管道没有 ✓✗⚠⛔，重定向输出会 UnicodeEncodeError——统一转 UTF-8（3.7+）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# 中文标记的**写法**（写侧）与**认法**（读侧）：读侧允许可选空白，写侧一律用最紧凑的形式。
SCENE_MARK, ACTION_MARK, HOOK_MARK = "【场景】", "【动作】", "【集末钩子】"
SCENE_RE = re.compile(r"^【\s*场景\s*】")
ACTION_RE = re.compile(r"^【\s*动作\s*】")
HOOK_RE = re.compile(r"^【\s*集末钩子\s*】")
# 分镜行：`【镜 3】中景 ｜ 手持跟随 ｜ 3s`。景别｜运镜｜时长三段，用｜分隔（不要用冒号，会被当成台词）。
SHOT_RE = re.compile(r"^【\s*镜\s*(\d{1,3})\s*】\s*(.+)$")
# 语气括号注：默认不加（滥用是外行标志），注了必须是可执行读法，不收空泛情绪词
VAGUE_TONE_WORDS = ["愤怒", "伤心", "生气", "激动", "震惊", "开心", "高兴", "悲伤", "害怕", "恐惧"]
TONE_ANN_MAX = 0.3        # 语气注台词占比超过 30% = 滥用
# 语气注（台词行括号里的读法）字数上限：与 `drama_format.DIALOGUE_RE` 的 `{0,12}` 同一个数。
# 超了就不是「读法」而是小作文了，且拼出来的行根本解析不回来——所以只能报错，不能静默截断。
TONE_ANN_MAX_CHARS = 12
# 口型注的近义写法 → 白名单词。白名单唯一真源是 `drama_format.LIP_MARKER`（8 个词条），
# 这张表只做「写错了也能读懂」的兼容映射，不是第二份白名单（映射目标必须在 LIP_MARKER 里）。
# 键按「casefold + 去内部空白」查，因此 OS / O.S. / o. s. 都能命中。
DIALOGUE_MARK_ALIASES = {
    "内心独白": "心声",
    "心里话": "心声",
    "心语": "心声",
    "旁白": "画外",
    "画外旁白": "画外",
    "os": "画外", "o.s": "画外", "o.s.": "画外",
    "vo": "画外", "v.o": "画外", "v.o.": "画外",
    "电话里": "电话", "电话音": "电话",
    "广播里": "广播",
    "录音里": "录音",
}

DEFAULTS = {"min": 600, "max": 720, "dialogue_min": 0.35, "dialogue_max": 0.60,
            "max_scenes": 3, "max_line": 30}
# 分镜：门禁区间与镜数下限按**该集 target_seconds** 派生（见 shot_total_range /
# shot_min_for）。下面的 52~80 秒、13 镜只是**60 秒基准值**：它们不参与判定，只用于
# 比例反解、文档对账与自检。分镜行本身是元数据，不计入正文字数（否则镜头一多就把内容挤没了）。
# 景别词表：唯一真源 = references/script-format.md §镜头行三段（第一段 12 档）。
# classify_size 从这张表派生，不再另存一份；check_consistency.py 逐条比对文档与代码。
SIZE_TO_CLASS = {
    "大远景": "远", "远景": "远", "大全景": "远",
    "全景": "全", "中全景": "全",
    "中景": "中", "中近景": "中",
    "近景": "近",
    "特写": "特", "大特写": "特", "微距": "特",
    "空镜": "空",
}
SHOT_SIZES = list(SIZE_TO_CLASS)
# 占比预算只对五档发声；「空镜」算「写了景别」但不进分母——它没有固定景别（建立镜常给远/全）。
BAND_CLASSES = ("远", "全", "中", "近", "特")
# 角度/视点词不是景别（doc §镜头行三段 + 仰视/俯视两个别名）。
# 单写角度仍判「没写景别」，但提示要点名它、给出「近景 · 仰拍」的改法。
# 后 7 个是机位表现力枚举（与 shot_contract.ANGLE_ADJ 同步；文档↔代码对账
# check_consistency.gate_angle_vocab 要求两处集合完全相等，改一处必须改另一处）。
ANGLE_WORDS = ["主观", "过肩", "俯拍", "仰拍", "仰视", "俯视", "平视", "低机位", "高机位", "逆光",
               "侧45度", "侧面", "背面", "荷兰角", "手持轻", "手持中", "手持重"]
# ── 门禁阈值的「60 秒基准」与「按集派生」 ───────────────────────────────
# 所有 *_BASE 都是**历史基准值**（60 秒单集的旧口径）。它们只用于三件事：
#   ① 比例反解（52/60、80/60、500/60 …，派生函数从这里取比例）；
#   ② 文档对账（check_consistency 的数字契约）；
#   ③ 兼容别名与自检。
# ⛔ 任何门禁判定都**不得**直接引用 *_BASE：一律走下面的派生函数，入参是该集 target_seconds。
#    历史教训：52~80 秒 / 13 镜被当成「所有集都适用」，90 秒的集一开写就被判死。
SHOT_DEFAULT_SEC = 4.0
SHOT_TOTAL_LO_RATIO = 52.0 / 60.0     # 0.866666…
SHOT_TOTAL_HI_RATIO = 80.0 / 60.0     # 1.333333…
SHOT_TOTAL_RANGE_BASE = (52.0, 80.0)  # 仅基准：文档对账 / 自检 / 比例来源
SHOT_MIN_BASE = 13                     # = ceil(52.0 / 4.0)；仅基准
SHOT_TARGET_RANGE_BASE = (55.0, 65.0)  # 仅基准：写作目标比例来源
SHOT_MODE_MIN_BASE = 500               # 60 秒基准：逐镜模式正文字数软下限
SHOT_MODE_MAX_BASE = 900               # 60 秒基准：逐镜模式正文字数软上限

# ⚠ 兼容别名（**只读展示 / 文档对账**，禁止用于判定）：语义已收窄为「60 秒基准快照」。
# 下游（prompt_rules / studio_server / drama_core / gate_criteria）迁移到派生函数后删除。
SHOT_TOTAL_RANGE = SHOT_TOTAL_RANGE_BASE
SHOT_MIN = SHOT_MIN_BASE
SHOT_MODE_MIN = SHOT_MODE_MIN_BASE
SHOT_MODE_MAX = SHOT_MODE_MAX_BASE
# 结构识别（不是交付门）：≥SHOT_STRUCT_MIN 镜即视为「已按逐镜格式写」，
# 决定字数/台词/说话人校验走逐镜标尺还是旧格式标尺。历史稿存在 11~12 镜，
# 若用 SHOT_MIN 判结构会被误判成旧格式、改走另一套校验并产生误导性报错；
# 交付下限见 SHOT_MIN。
SHOT_STRUCT_MIN = 10
SHOT_AVG_MAX = 6.0
# 单镜时长区间（doc §镜头行三段「时长」+ SKILL.md ④）：短于 1.5s 做不出有效动作，长于 6s 拖节奏。
# 纯表情镜 1-1.5s 有豁免（emotion-shots.md §五），所以这里是 WARN 不是 FAIL。
SHOT_SEC_MIN = 1.5
SHOT_SEC_MAX = 6.0
# 景别占比预算（体检基准，WARN 不 FAIL）：景别预算表
# （中景+中近景两档合并为「中」），是推演基准不是平台实测——要按成片反馈校准。
# 判据：段内 ≥6 镜才判；某档为 0 且下限 >0 也算缺档。数值真源同步在 script-format.md「进阶约束」表。
SIZE_BANDS = {
    "远": ("远景（大远景/远景/大全景）", (0, 10), (5, 15)),
    "全": ("全景（全景/中全景）", (10, 20), (20, 35)),
    "中": ("中景（中景/中近景）", (30, 50), (25, 50)),
    "近": ("近景", (5, 15), (5, 15)),
    "特": ("特写（特写/大特写/微距）", (25, 40), (10, 25)),
}
NEAR_RUN_MAX = 3          # 近景禁连用 ≥3 镜（情绪钝化）
FIRST_SHOT_MAX = 4.0      # 前 3 秒钩子：首镜超过 4 秒＝留不住滑动流
MONOTONY_RATIO = 0.6      # ≥60% 镜头同一时长＝节奏匀速催眠
# 镜头模式（≥SHOT_STRUCT_MIN 镜且有时长）：动作写在镜下，字数天然比无镜稿多，字数只做软约束；
# 节奏由镜头总时长管，台词改按「每秒说的字数」算（60 秒基准 ≈ 300 字说话上限）。
# 字数上下限按该集 target 派生，见 shot_mode_chars_range()。
# 整集对白折算语速：**不在本文件定义**，转引自 episode_budget.SPEECH_RATE（4.5 字/秒）。
# 它与「容量口径」（对白字 = 单集秒数 × 60%~75% × 语速）是同一个量：
# 60 秒基准 162 字 = 36 秒说话 = 60% 占比，本文件的占比校验必须用同一语速才能自洽。
# 历史教训：本文件曾自己写 5.0，容量按 4.5 推荐 162 字、占比却按 5.0 算成 54%，
# 用户写满推荐量反被判「台词不足」——同一量两个值必然产生假失败。
# 台词时长预算的**另一个量**：单镜「这句话念不念得完」的语速上限与容差。
# 剧本机检（本文件）、装配前 preflight（drama_core.py）、内容门 C7（quality_score.py）
# 都从这里取值。以前 preflight 按 5.0 判、C7 按 5.6 判，同一句台词在两处给出不同
# 答案，用户改完这处那处又红。`CHARS_PER_SECOND_MAX` 是单镜上限，不是整集折算口径。
CHARS_PER_SECOND_MAX = 5.6   # 字/秒：单镜台词念得完的上限
DIALOGUE_TOLERANCE_SEC = 0.5  # 秒：允许贴边 0.5 秒（呼吸/切点误差），超出即判念不完
SPEECH_MIN_RATIO = 0.30    # 文戏：说话至少填满 30% 时长
SPEECH_MIN_RATIO_ACTION = 0.18  # 打戏集（台词占比下限，逐镜模式和旧口径共用同一个数）
SPEECH_MAX_RATIO = 0.75    # 台词密提示线：**只提示不判死**——台词变多后时长自动变长，
# 用旧片长算占比必然超 75%，那是口径造成的假失败，不是剧本错误（判死线在下限）。
# 单集秒数：**默认值**真源是 episode_budget.EP_SECONDS_DEFAULT（90 秒，顶部 import 即再导出，
# 别在这里另立数字）；**比例基准**是 EP_SECONDS_BASE（60 秒）。文档里所有 18-45 秒、
# 90-225 字的换算表都按 60 秒基准写，由 EP_SECONDS_BASE 导出（check_consistency 拿它当
# 唯一真值）；实际判定时按该集 target_seconds 等比放大，两件事不能混。
# 打戏集标记：集标题里的「（打戏）」——与 check_delivery.py 的 FIGHT_EP_RE 认同一个写法，
# 全角半角括号都收。只判「标题里有『打戏』两字」会误伤（如「打戏之外的谈判」），
# 也挡不住有人写半角括号，两份门就会对同一集给出不同的文/武口径。
FIGHT_MARKER_RE = re.compile(r"[（(]\s*打戏\s*[）)]")
# ⛔ 绝不允许为了达到台词占比而编写原著没有的台词——那是魔改。
# 生视频时会被做成循环动画的词。看到就告警：改成单次动作 + 末帧锚定。
LOOP_WORDS = ["不断", "一直", "反复", "连续", "又一次", "再一次", "不停地", "继续劈", "不断挥",
              "仍未停手", "未停手"]
# 摄影机拍不到的解说词/旁白/体感，会让模型自由发挥。
COMMENTARY = ["胜负已分", "动弹不得", "这是只有", "显而易见", "无疑", "不言而喻",
              "发麻", "震得他", "震得虎口"]
# 情绪词写在动作行里＝拍不到，且容易被"翻译"成原著没有的肢体动作。
# 原著只写表情就只给脸部特写，别加握拳砸桌。细则见 references/emotion-shots.md。
EMOTION_WORDS = ["恼怒", "愤怒", "不悦", "大怒", "震怒", "怒火", "火气", "心中一震",
                 "心里一沉", "心头一紧", "五味杂陈", "脸色一沉", "脸色铁青",
                 "咬牙切齿", "怒不可遏", "悲愤", "委屈", "心虚", "震惊", "愣住", "愕然"]
# 硬规则 2：不许留「同上」「其余同理」——少一集就是没交付。命中即 FAIL，纯字符串可机检。
PLACEHOLDER_WORDS = ["同上", "其余同理", "以此类推", "以下省略", "内容同前", "如前所述"]
# 平台安全：直白伤害过程词易被下游视频平台拦截。命中 WARN 并给转译方向（词典见 references/platform-safety.md）。
# 台词里角色"说"出的暴力词一般不拦，此表只扫动作行。
GORE_WORDS = ["砸扁", "打断骨头", "击碎内脏", "满脸鲜血", "打爆眼球", "牙齿崩碎",
              "割喉", "刺穿喉咙", "扭断脖子", "炸飞碎尸", "血流成河", "肠子"]


# ── 按集派生：门禁数字的唯一入口（判定与提示词都从这里取，不许再引用 *_BASE）──
def shot_total_range(seconds=None):
    """该集镜头时长合计的合法区间：(sec×52/60, sec×80/60)。

    60 秒 → (52.0, 80.0)、90 秒 → (78.0, 120.0)、180 秒 → (156.0, 240.0)。
    ⛔ 判定只能用这个函数：52~80 秒是 60 秒单集的基准，不是所有集的合法区间。
    """
    sec = max(1.0, normalize_target_seconds(seconds))
    return (sec * SHOT_TOTAL_LO_RATIO, sec * SHOT_TOTAL_HI_RATIO)


def shot_min_for(seconds=None):
    """该集最少镜数：ceil(区间下限 ÷ 默认镜长)，60 秒=13、90 秒=20、180 秒=39。

    -1e-9 是浮点保护：下限本身就是默认镜长的整数倍时，别被 19.999… 顶成 21。
    """
    lower = shot_total_range(seconds)[0]
    return int(math.ceil(lower / SHOT_DEFAULT_SEC - 1e-9))


def shot_target_range(seconds=None):
    """写作目标区间（只进提示词，不参与判定）：sec×55/60 ~ sec×65/60。

    比硬门上下沿各留一点余量：硬门管「能不能交付」，这里只是让分镜写得不贴边。
    """
    sec = max(1.0, normalize_target_seconds(seconds))
    return (sec * SHOT_TARGET_RANGE_BASE[0] / EP_SECONDS_BASE,
            sec * SHOT_TARGET_RANGE_BASE[1] / EP_SECONDS_BASE)


def shot_mode_chars_range(seconds=None):
    """逐镜模式正文字数软护栏：round(sec×500/60) ~ round(sec×900/60)。

    60 秒 → (500, 900)、90 秒 → (750, 1350)、180 秒 → (1500, 2700)。
    ⛔ 那个「同样的动作拆成更多镜就天然更多字」的事实决定了它只能是软护栏，
       上限超了是 WARN，不是 FAIL。
    """
    sec = max(1.0, normalize_target_seconds(seconds))
    return (int(round(sec * SHOT_MODE_MIN_BASE / EP_SECONDS_BASE)),
            int(round(sec * SHOT_MODE_MAX_BASE / EP_SECONDS_BASE)))


def legacy_chars_range(seconds=None):
    """旧格式（无【镜】行）正文字数区间：round(sec×600/60) ~ round(sec×720/60)。

    600/720 是 60 秒基准（DEFAULTS 的 min/max），这里只做等比缩放：
    90 秒 → (900, 1080)、180 秒 → (1800, 2160)。
    """
    sec = max(1.0, normalize_target_seconds(seconds))
    return (int(round(sec * DEFAULTS["min"] / EP_SECONDS_BASE)),
            int(round(sec * DEFAULTS["max"] / EP_SECONDS_BASE)))


def fmt_range(lo, hi, unit="秒"):
    """区间写法（全库唯一格式化出口）：两端同值只留一个数，否则写成 lo~hi+单位。

    门禁文案与提示词都从这里取，别在各自文件里另写一套拼接。
    """
    return ("%g%s" % (lo, unit)) if lo == hi else ("%g~%g%s" % (lo, hi, unit))


def estimated_seconds_for_script(dialogue_chars, rate=SPEECH_RATE):
    """按**实际台词字数**反算本集时长：`台词字数 ÷ 语速`（秒）。

    ⛔ 这是**结果估算，不是配额**：写完剧本后再算「这集实际多长」，
       用来判断要不要上调时长或重新拆集；它**绝不反过来**变成「台词最多写多少字」。
       把反算结果当上限用，正是「为凑时长删原著内容」的来源。

    `rate` 缺省取 `episode_budget.SPEECH_RATE`（4.5 字/秒）——经文件顶部 import 转发，
    本文件不另立语速常数（否则同一句台词会有两个朗读时长）。
    0 / 空 / 非法输入一律返回 0.0，负数同样按 0 处理（不抛异常）。
    """
    try:
        chars = float(dialogue_chars or 0)
    except (TypeError, ValueError):
        return 0.0
    if chars <= 0:
        return 0.0
    return chars / float(rate or SPEECH_RATE)


def char_count(s):
    """字数 = 非空白字符数（含标点），符合编剧惯例。"""
    return len(re.sub(r"\s", "", s))


def classify_size(seg):
    """景别段归并：远/全/中/近/特/空。角度词（主观/过肩/仰拍…）不算景别。

    按词长倒序匹配：「中近景」含「近景」、「大远景」含「远景」，
    先试短词会把中近景错判成近景、把大远景错判成远景。
    """
    for w in sorted(SIZE_TO_CLASS, key=len, reverse=True):
        if w in seg:
            return SIZE_TO_CLASS[w]
    return ""


def parse_episodes(text):
    """把剧本 md 拆成集列表。"""
    episodes, cur = [], None
    for line in text.splitlines():
        m = EP_RE.match(line)
        if m:
            if cur:
                episodes.append(cur)
            cur = {"num": int(m.group("num")), "title": (m.group("title") or "").strip(),
                   "lines": [], "scenes": 0, "hooks": 0, "dialogue_chars": 0,
                   "dialogues": [], "annotations": [], "shots": [],
                   "orphan_actions": 0, "cur_shot": None}
            continue
        if cur is None:
            continue
        cur["lines"].append(line)
        sm = SHOT_RE.match(line)
        if SCENE_RE.match(line):
            cur["scenes"] += 1
            cur["cur_shot"] = None
        elif sm:
            spec = sm.group(2).strip()
            segs = [s.strip() for s in re.split(r"[｜|]", spec) if s.strip()]
            dm = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|S|秒)", spec)
            cur["shots"].append({
                "no": int(sm.group(1)), "spec": spec, "segs": segs,
                "dur": float(dm.group(1)) if dm else None,
                "size_ok": bool(segs) and classify_size(segs[0]) != "",
                "cls": classify_size(segs[0]) if segs else "",
                "acts": 0, "lines": [],
            })
            cur["cur_shot"] = len(cur["shots"]) - 1
        elif HOOK_RE.match(line):
            cur["hooks"] += 1
        elif ACTION_RE.match(line):
            if cur["cur_shot"] is not None:
                cur["shots"][cur["cur_shot"]]["acts"] += 1
            else:
                cur["orphan_actions"] += 1
        elif DIALOGUE_RE.match(line):
            mm = DIALOGUE_RE.match(line)
            speaker, say = mm.group("speaker"), mm.group("line")
            # 第三个位置是口型状态（`lip_state`）：要不要角色卡、算不算卡片台词容量，
            # 都由它决定——判据只在 `drama_format.needs_card` 写一次，不在这里重述。
            state = lip_state(speaker, dialogue_markers(mm))
            cur["dialogue_chars"] += char_count(say)
            cur["dialogues"].append((speaker, say, state))
            if cur["cur_shot"] is not None:
                cur["shots"][cur["cur_shot"]]["lines"].append((speaker, say))
            if mm.group("tone"):
                cur["annotations"].append(mm.group("tone"))
    if cur:
        episodes.append(cur)
    return episodes


# ─────────────── 反向：结构化镜头 → 剧本行（与上面的标记同一份定义） ───────────────
# 为什么写在门禁这一侧：这个文件就是剧本语法（EP_RE/SCENE_RE/SHOT_RE/ACTION_RE/HOOK_RE
# 都在这里）。`studio_server` 的「重新分镜」端点从前自己拼一套 `## SHOT-001 · 标题 (中景 · 3s)`
# 写法——`parse_episodes` 一行都认不出，于是剧本门直接判「全篇没有【镜】行」，
# 而端点照样返回 `ok: true`。写的人用的正则和检查的人用的正则必须是同一批常量。
def script_shot_line(no, size, move, angle="", dur=None, light=""):
    """→ `【镜 3】中景 · 仰拍 ｜ 缓推 ｜ 4s`（机位/用光并进第一段，与 `parse_shot_line` 的 token 口径一致）。"""
    s = str(size or "").strip()
    if s not in SIZE_TO_CLASS:
        raise ValueError("景别 %r 不在词表里（只认 %s）" % (size, "/".join(SIZE_TO_CLASS)))
    head = s
    for extra in (angle, light):
        e = str(extra or "").strip()
        if e:
            head += " · " + e
    if not str(move or "").strip():
        raise ValueError("镜头 %s 没有运镜——`【镜】` 行第二段必填（固定 / 缓推 / 手持 …）" % no)
    parts = [head, str(move).strip()]
    if dur is not None:
        parts.append("%gs" % float(dur))
    return "【镜 %d】%s" % (int(no), " ｜ ".join(parts))


def script_scene_line(place, time_of_day="", inout=""):
    """→ `【场景】祠堂 · 日 · 内`。`place` 里已经带了时间/内外标记时不重复拼。"""
    bits = [str(place or "").strip()]
    for x in (time_of_day, inout):
        b = str(x or "").strip()
        if b and b not in bits[0]:
            bits.append(b)
    return SCENE_MARK + " " + " · ".join([b for b in bits if b])


def _strip_annotation_brackets(value):
    """去掉首尾空白与成对的全角/半角括号，可重复（`（（心声））` → `心声`）。"""
    s = str(value or "").strip()
    while len(s) >= 2:
        if (s[0] == "（" and s[-1] == "）") or (s[0] == "(" and s[-1] == ")"):
            s = s[1:-1].strip()
            continue
        break
    return s


def normalize_dialogue_annotation(mark, tone):
    """把任意 mark/tone 归一为可安全拼行的组合（口型/语气注归位的唯一真源）。

    返回 dict：``mark`` / ``tone`` 为归一后的注（可能为空串），``warnings`` 是自动修正说明
    （不含位置，由调用方加「第 N 场第 M 句」前缀），``error`` 非空表示无法在不丢信息的前提下
    修复——此时 mark/tone 保持输入原值且 warnings 清空，保证对返回结果再调一次得到完全相同
    的结果（幂等）。

    `mark` 只认口型白名单；近义写法按 `DIALOGUE_MARK_ALIASES` 归一；其余（咬牙、压低声音……）
    是读法，搬进 `tone`。口型注与语气注**可以并存**：`（心声）林晚（压低声音）：内容` 是
    规范格式（口型注管嘴动不动、语气注管怎么念，`script_dialogue_line` 拼行与
    `DIALOGUE_RE` 的 pre/tone 两组都支持）；只有口型位塞了白名单外的词、语气位又已被占
    才是真冲突——丢任何一边都会改语义。函数本身不抛异常。
    """
    raw_mark = _strip_annotation_brackets(mark)
    mk = raw_mark
    tn = _strip_annotation_brackets(tone)
    warnings = []
    error = ""
    allowed = {w for w, _s in LIP_MARKER}

    if mk and mk not in allowed:
        mapped = DIALOGUE_MARK_ALIASES.get(re.sub(r"\s+", "", mk).casefold())
        if mapped:
            warnings.append("口型注「%s」已改为「%s」" % (mk, mapped))
            mk = mapped
        elif not tn:
            warnings.append("「%s」不是口型注，已改为语气注" % mk)
            mk, tn = "", mk

    # 语气注超长：不截断、不改写，直接报错（截断会丢信息，拼出来的行也解析不回来）。
    if tn and len(tn) > TONE_ANN_MAX_CHARS:
        error = "语气注最多 %d 字，当前 %d 字：请压成可执行的短读法" % (TONE_ANN_MAX_CHARS, len(tn))
    # 口型注合法（白名单原词，或别名归一后落进白名单）时与语气注并存是规范格式，直接放行。
    # 只有口型位塞了白名单外的词、语气位又已被占才是真冲突：语气注里已经有读法，口型位
    # 这个词既搬不过去（会顶掉已有读法）也留不下（不是口型注），丢任何一边都改语义。
    elif tn and mk and mk not in allowed:
        error = ("口型注「%s」不在白名单（口型注只认：%s）；"
                 "语气注里已有读法「%s」，请把两处读法合并写进语气注，或把口型注换成白名单词"
                 % (raw_mark, "、".join(sorted(allowed)), tn))
        mk, tn = raw_mark, tn

    if error:
        warnings = []
    return {"mark": mk, "tone": tn, "warnings": warnings, "error": error}


def script_dialogue_line(speaker, text, mark="", tone=""):
    """→ `（心声）林晚：内容` / `（心声）林晚（压低声音）：内容` / `林晚（压低声音）：内容`。

    `mark` 只认口型标记词，近义写法先归位（`内心独白` → `心声`）；写不成口型注的读法搬进
    语气注。口型注与语气注可以并存（`（心声）林晚（压低声音）：内容`）。口型位塞了白名单
    外的词且语气位已被占时抛错——静默丢弃任何一边等于把心声写成张嘴台词或把读法抹掉。
    """
    sp = str(speaker or "").strip()
    if not sp:
        raise ValueError("台词行必须有说话人（%r）" % (text,))
    norm = normalize_dialogue_annotation(mark, tone)
    if norm["error"]:
        raise ValueError(norm["error"])
    mk, tn = norm["mark"], norm["tone"]
    return "%s%s%s：%s" % ("（%s）" % mk if mk else "", sp,
                           "（%s）" % tn if tn else "", str(text or "").strip())


def load_plan_mode(project_dir):
    """只读 ``<project>/episode_plan.json`` → ``"faithful"`` / ``"adapted"``。

    供剧本门与分镜装配区分「忠实转写」与「改编」：忠实转写不强制集末钩子。
    文件缺失 / JSON 坏 / mode 脏值 → 一律 ``adapted``（与 episode_plan.plan_mode 同口径，
    但不 import episode_plan，避免本模块的独立运行依赖链变化）。
    """
    if not project_dir:
        return "adapted"
    path = os.path.join(str(project_dir), "episode_plan.json")
    if not os.path.isfile(path):
        return "adapted"
    try:
        with open(path, encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError):
        return "adapted"
    if not isinstance(plan, dict):
        return "adapted"
    return "faithful" if str(plan.get("mode") or "").strip().lower() == "faithful" else "adapted"


def script_episode_text(ep, title, blocks, hook="", hook_fallback=None):
    """一集剧本正文。`blocks` = [{scene, shots:[{no,size,move,angle,dur,action,lines}]}]。

    `lines` 里每条是 {speaker, text, mark?, tone?}。`hook` 必填——`check_episode` 把
    「集末钩子」列在硬性判据里，没有它就是一集必 FAIL 的稿子。

    `hook_fallback`：忠实转写模式下计划没有 hook 字段时给的一句收束占位（不编悬念）；
    缺省 None 保持旧行为（空 hook 直接 raise）。
    """
    lines = ["## 第 %d 集 · %s" % (int(ep), str(title or "").strip() or "（待补标题）"), ""]
    for blk in blocks or []:
        scene = str(blk.get("scene") or "").strip()
        if not scene:
            raise ValueError("每个场景块都要有 scene（【场景】行）——缺了它场次门数不到场景")
        lines += [script_scene_line(scene), ""]
        for sh in blk.get("shots") or []:
            lines.append(script_shot_line(sh.get("no"), sh.get("size"), sh.get("move"),
                                          sh.get("angle", ""), sh.get("dur"), sh.get("light", "")))
            act = str(sh.get("action") or "").strip()
            if act:
                lines.append("%s%s" % (ACTION_MARK, act))
            for ln in sh.get("lines") or []:
                ln = ln if isinstance(ln, dict) else {"speaker": ln[0], "text": ln[1]}
                lines.append(script_dialogue_line(ln.get("speaker"), ln.get("text"),
                                                  ln.get("mark", ""), ln.get("tone", "")))
            lines.append("")
    hk = str(hook or "").strip()
    if not hk:
        if hook_fallback is None:
            raise ValueError("集末钩子不能空（`check_episode` 把它列为硬性判据）")
        hk = str(hook_fallback).strip()
    lines.append("%s%s" % (HOOK_MARK, hk))
    return "\n".join(lines).rstrip() + "\n"


def check_episode(ep, cfg, known_names, target_seconds=None):
    """一集剧本机检。`target_seconds` 是该集目标时长（秒），缺省按默认 90 秒。

    ⛔ 所有绝对值型门（镜头总时长、镜数下限、正文字数）都由 `target_seconds` 派生，
       不再用写死的 52~80 秒 / 13 镜；台词占比是比例，与秒数无关，数值不缩放。
    ⛔ 既有三参数调用照旧可用（行为按默认 90 秒口径），第 4 参数是向后兼容的新增尾参。
    """
    issues = []          # (level, message)
    target = normalize_target_seconds(target_seconds)
    shot_range = shot_total_range(target)
    shot_min = shot_min_for(target)
    shot_mode_range = shot_mode_chars_range(target)
    legacy_range = legacy_chars_range(target)
    # 旧格式字数门：cfg 的 min/max 等于 DEFAULTS 原值（600/720）时按该集 target 等比缩放；
    # 被 CLI 显式改写（--min/--max）时以用户阈值为准，不再缩放（用户显式数字优先）。
    legacy_lo = legacy_range[0] if cfg.get("min") == DEFAULTS["min"] else cfg["min"]
    legacy_hi = legacy_range[1] if cfg.get("max") == DEFAULTS["max"] else cfg["max"]

    body = "\n".join(l for l in ep["lines"] if not SHOT_RE.match(l))
    total = char_count(body)

    is_action = bool(FIGHT_MARKER_RE.search(ep["title"]))

    # ── 分镜：先算时长，镜头模式决定字数/台词用哪套标尺 ──
    shots = ep["shots"]
    total_dur = 0.0
    if not shots:
        issues.append(("FAIL", "全篇没有【镜】行：必须逐镜写 `【镜 1】景别 ｜ 运镜 ｜ 3s`，"
                               "否则等于没分镜，一到现场全是「他挥剑」这种没法执行的句子"))
    else:
        if len(shots) < shot_min:
            issues.append(("FAIL", f"只有 {len(shots)} 镜，少于 {shot_min} 镜；"
                                   f"{shot_range[0]:g} 秒下限按每镜 {SHOT_DEFAULT_SEC:g} 秒需 {shot_min} 镜"
                                   f"（还差 {shot_min - len(shots)} 镜）：把动作拍拆细（一拍动作可拆起/中/止多镜），"
                                   f"或补反应镜/空镜/转场镜（不占台词配额）"))
        missing = [s["no"] for s in shots if s["dur"] is None]
        if missing:
            issues.append(("FAIL", f"有 {len(missing)} 镜没写时长，例如第 {missing[:6]} 镜（格式：`｜ 3s`）——没有时长就无法核对 {target:g} 秒节奏"))
        # 单镜区间（doc §镜头行三段 + SKILL.md ④「每镜 1.5-6 秒」）：过去只查平均和合计，
        # 一集里塞一个 12 秒镜再加几个 1 秒镜，两项都能过，节奏却是碎的。
        offband = [s["no"] for s in shots
                   if s["dur"] is not None and not (SHOT_SEC_MIN <= s["dur"] <= SHOT_SEC_MAX)]
        if offband:
            issues.append(("WARN", f"有 {len(offband)} 镜不在 {SHOT_SEC_MIN}-{SHOT_SEC_MAX:g} 秒区间，例如第 {offband[:6]} 镜："
                                   f"短于 {SHOT_SEC_MIN}s 做不出有效动作，长于 {SHOT_SEC_MAX:g}s 拖节奏"
                                   f"（纯表情镜 1-1.5s 豁免见 emotion-shots.md §五）"))
        nosize = [s["no"] for s in shots if not s["size_ok"]]
        if nosize:
            angled = [s["no"] for s in shots if not s["size_ok"] and s["segs"]
                      and any(w in s["segs"][0] for w in ANGLE_WORDS)]
            hint = (f"；其中第 {angled[:6]} 镜只写了角度——角度要跟在景别后面，写成「近景 · 仰拍」"
                    if angled else "")
            issues.append(("WARN", f"有 {len(nosize)} 镜没写景别，例如第 {nosize[:6]} 镜"
                                   f"（{('、'.join(SHOT_SIZES))}，写在第一段）{hint}"))
        empty = [s["no"] for s in shots if s["acts"] == 0]
        if empty:
            issues.append(("WARN", f"有 {len(empty)} 镜下面没有【动作】，例如第 {empty[:6]} 镜：一镜至少要有一句可拍的动作"))
        # 单镜台词预算：整集占比门管不到「这一镜 3 秒塞 20 字」。台词念不完，
        # 装配时要么段 <4 秒、要么切点截断——两种都逼着回头重排全部镜长。
        tight, impossible = [], []
        for s in shots:
            if s["dur"] is None:
                continue
            chars = sum(char_count(t) for _sp, t in s.get("lines") or [])
            need = chars / CHARS_PER_SECOND_MAX if chars else 0
            if need > s["dur"] + DIALOGUE_TOLERANCE_SEC:
                impossible.append((s["no"], chars, s["dur"], need))
            elif need > s["dur"]:
                tight.append((s["no"], chars, s["dur"], need))
        # 单镜预算仅提醒；实际交付时长由音轨测量校验。
        if impossible:
            sample = "；".join(f"镜 {n} {c} 字/{d:g}s 需 {nd:.1f}s" for n, c, d, nd in impossible[:4])
            issues.append(("WARN", f"{len(impossible)} 镜台词念不完（{sample}）："
                                   f"按 {CHARS_PER_SECOND_MAX:g} 字/秒算，超 "
                                   f"{DIALOGUE_TOLERANCE_SEC:g} 秒以上会被切点截断——"
                                   f"保持剧本原文，加长镜头或跨镜分配对白；本项仅提醒"))
        elif tight:
            sample = "；".join(f"镜 {n} {c} 字/{d:g}s 需 {nd:.1f}s" for n, c, d, nd in tight[:4])
            issues.append(("WARN", f"{len(tight)} 镜台词贴边（{sample}）："
                                   f"没有换气余量，切点稍偏就吃字"))

        total_dur = sum(s["dur"] if s["dur"] is not None else SHOT_DEFAULT_SEC for s in shots)
        lo, hi = shot_range
        # 闭区间 + 1e-9 容差：65 秒这类整数时长不能被浮点误差顶出区间。
        # 偏长属于内容偏丰富，只报 WARN 不拦截；偏短（内容不足）才判死 FAIL。
        if total_dur < lo - 1e-9:
            issues.append(("FAIL", f"镜头时长合计 {total_dur:.0f}s，不在 {lo:.0f}~{hi:.0f}s（对不上 {target:g} 秒单集）"))
        elif total_dur > hi + 1e-9:
            issues.append(("WARN", f"镜头时长合计 {total_dur:.0f}s，不在 {lo:.0f}~{hi:.0f}s（对不上 {target:g} 秒单集，成片偏长，不拦截）"))
        avg = total_dur / len(shots)
        if avg > SHOT_AVG_MAX:
            issues.append(("WARN", f"平均镜长 {avg:.1f}s，超过 {SHOT_AVG_MAX:.0f}s：一镜只装一件事，切碎"))
        if ep["orphan_actions"]:
            issues.append(("WARN", f"{ep['orphan_actions']} 条【动作】前面没有【镜】行（镜头外的散句）"))
        same = [b["no"] for a, b in zip(shots, shots[1:])
                if len(a["segs"]) > 1 and a["segs"][:2] == b["segs"][:2]]
        if same:
            issues.append(("WARN", f"第 {same[:6]} 镜与上一镜景别＋机位完全一样，切了等于没切"))

        # 镜号从 1 连续递增
        nums = [s["no"] for s in shots]
        if nums != list(range(1, len(shots) + 1)):
            issues.append(("WARN", f"镜号不连续或不从 1 起（实际 {nums[:8]}…），剪辑对轨会乱"))

        # 前 3 秒钩子：滑动流前几秒定留存
        if shots[0]["dur"] and shots[0]["dur"] > FIRST_SHOT_MAX:
            issues.append(("WARN", f"首镜 {shots[0]['dur']:.0f}s：前 3 秒定生死，开场镜要短、要有信息量"))

        # 节奏单调：同一时长占比过高＝匀速催眠
        durs = [s["dur"] for s in shots if s["dur"] is not None]
        if len(durs) >= 8:
            top = max(set(durs), key=durs.count)
            if durs.count(top) / len(durs) >= MONOTONY_RATIO:
                issues.append(("WARN", f"{durs.count(top)}/{len(durs)} 镜都是 {top:.0f}s：节奏匀速，"
                                       f"高潮段切短、留白镜放长，做出呼吸"))

        # 近景连用：情绪钝化
        run = 0
        for s in shots:
            run = run + 1 if s["cls"] == "近" else 0
            if run >= NEAR_RUN_MAX:
                issues.append(("WARN", f"第 {s['no']} 镜已是连续第 {run} 个近景：插一个中景、特写或空镜"))
                run = 0

        # 景别占比预算（体检基准；≥6 镜才判）
        # 分母只算进了五档预算的镜；空镜没有固定景别，算「写了景别」但不占预算位。
        if len(shots) >= 6:
            banded = [s for s in shots if s["cls"] in BAND_CLASSES]
            n_cls = len(banded)
            if n_cls:
                counts = {}
                for s in banded:
                    counts[s["cls"]] = counts.get(s["cls"], 0) + 1
                mode = "打戏" if is_action else "文戏"
                for cls, (label, wen, act) in SIZE_BANDS.items():
                    c = counts.get(cls, 0)
                    lo, hi = (act if is_action else wen)
                    pct = c / n_cls * 100
                    short = label.split("（")[0]
                    if c == 0 and lo > 0:
                        issues.append(("WARN", f"景别「{short}」缺席：{mode}基准 {lo}-{hi}%，"
                                               f"一场戏全是同一档景别会闷"))
                    elif c and not (lo <= pct <= hi):
                        issues.append(("WARN", f"景别「{short}」占 {pct:.0f}%，超出{mode}基准 "
                                               f"{lo}-{hi}%（体检基准，调整档位或写明理由）"))

        # 3D/真人基底：禁「特写 × 平视正面」（塑料感/恐怖谷）
        if cfg.get("style_base") in ("3D", "真人"):
            bad = [s["no"] for s in shots
                   if s["cls"] == "特" and "平视" in s["spec"] and "正面" in s["spec"]]
            if bad:
                issues.append(("WARN", f"第 {bad[:6]} 镜是「特写×平视正面」：{cfg['style_base']} 基底下"
                                       f"出片无纵深、塑料感，改带角度（侧 45°/微俯微仰）"))

    # 镜头模式：逐镜写实的动作天然比旧格式长，字数只做软护栏；节奏交给镜头总时长，
    # 台词改按「说话秒数 / 片长」算（比例口径，与秒数无关；字数是按 target 派生的软区间）。
    shot_mode = len(shots) >= SHOT_STRUCT_MIN and total_dur > 0
    if shot_mode:
        mode_lo, mode_hi = shot_mode_range
        if total < mode_lo:
            issues.append(("FAIL", f"字数 {total}，低于下限 {mode_lo}（内容不够，撑不满 {target:g} 秒）"))
        elif total > mode_hi:
            issues.append(("WARN", f"字数 {total}，超过软上限 {mode_hi}（节奏看镜头时长，"
                                   f"但一行塞太多字＝一镜装不下，考虑拆镜）"))
        
        # 说话人有没有卡：只有「可能露脸」的台词才要卡（`needs_card`）。
        # 只写（画外）/（电话）的人从不出镜，官方让他走「稳定声音描述」——
        # 以前这里一律要求代称，等于逼作者给一个没有脸的人编一张脸。
        if known_names:
            bad_speakers = sorted({speaker for speaker, _say, st in ep["dialogues"]
                                   if needs_card(speaker, st) and speaker not in known_names})
            if bad_speakers:
                issues.append(("FAIL", f"发现未建角色卡的说话人：{'、'.join(bad_speakers)}。"
                                       f"请在台账补上角色卡；他若始终不露脸，"
                                       f"把这句交给不出卡的声音源（{'、'.join(sorted(VOICE_ONLY))}）"
                                       f"或改成已建卡角色的（画外）"))
                                       
        speech_sec = ep["dialogue_chars"] / SPEECH_RATE
        sratio = speech_sec / total_dur if total_dur else 0
        smin = SPEECH_MIN_RATIO_ACTION if is_action else SPEECH_MIN_RATIO
        if sratio < smin:
            issues.append(("FAIL", f"台词只填得满 {sratio:.0%} 时长（{speech_sec:.0f}s/{total_dur:.0f}s），"
                                   f"低于 {smin:.0%}（变成哑剧；按硬规则 0 的三条合法路径补台词，或砍时长）"))
        elif sratio > SPEECH_MAX_RATIO:
            # 上限只提示不判死：台词写多后时长会相应变长，用旧片长算占比必然超线。
            # 出路是「把镜头时长补到反算秒数」或「重新拆集」，**不是删台词**——
            # 删台词正是上一轮把 2600 字原著压成 861 字的直接原因。
            est = estimated_seconds_for_script(ep["dialogue_chars"])
            issues.append(("WARN", f"台词要占 {sratio:.0%} 时长（{speech_sec:.0f}s/{total_dur:.0f}s），"
                                   f"超过 {SPEECH_MAX_RATIO:.0%}：本集台词偏密、时长会相应变长"
                                   f"（按 {SPEECH_RATE:g} 字/秒反算约 {est:.0f} 秒）。"
                                   f"先把镜头时长合计补到反算秒数；仍装不下就重新拆集，不删台词（不拦截）"))
        ratio = sratio
    else:
        if total < legacy_lo:
            issues.append(("FAIL", f"字数 {total}，低于下限 {legacy_lo}（内容不够，撑不满 {target:g} 秒）"))
        elif total > legacy_hi:
            # 旧格式（无【镜】行）的字数上限是**容量参考**，不是要求删减的判死线：
            # 内容多 → 时长自然变长。台词反算秒数给出实际片长，补镜头/改逐镜格式即可。
            est = estimated_seconds_for_script(ep["dialogue_chars"])
            issues.append(("WARN", f"字数 {total}，超过旧格式参考上限 {legacy_hi}"
                                   f"（台词按 {SPEECH_RATE:g} 字/秒反算约 {est:.0f} 秒）："
                                   f"内容变多时长就变长，补齐镜头时长或改逐镜格式，不删内容（不拦截）"))

        ratio = ep["dialogue_chars"] / total if total else 0
        floor = SPEECH_MIN_RATIO_ACTION if is_action else cfg["dialogue_min"]
        if ratio < floor:
            issues.append(("FAIL", f"台词占比 {ratio:.1%}，低于 {floor:.0%}（变成小说不是剧本）"))
        elif ratio > cfg["dialogue_max"]:
            # 同一条口径：台词占比高只提示「缺画面」，出路是补动作镜，不是删台词。
            issues.append(("WARN", f"台词占比 {ratio:.1%}，超过旧格式参考上限 {cfg['dialogue_max']:.0%}"
                                   f"（台词密、画面少）：补动作镜/反应镜，不删台词（不拦截）"))

    if ep["scenes"] == 0:
        issues.append(("FAIL", "没有【场景】标记"))
    elif ep["scenes"] > cfg["max_scenes"]:
        issues.append(("WARN", f"场景 {ep['scenes']} 个，超过建议上限 {cfg['max_scenes']}（拆集/合场是创作决策，不拦截）"))

    if ep["hooks"] == 0:
        if cfg.get("faithful"):
            # 忠实转写：原文该段可能本来就完整收束——不强制钩子，只提示。
            issues.append(("WARN", "没有【集末钩子】（忠实转写模式不强制；"
                                   "若原文该段确有悬念，建议在集末标注）"))
        else:
            issues.append(("FAIL", "没有【集末钩子】"))
    elif ep["hooks"] > 1:
        issues.append(("WARN", f"有 {ep['hooks']} 个集末钩子，每集应恰好 1 个"))
    else:
        last_hook_idx = max(i for i, l in enumerate(ep["lines"]) if HOOK_RE.match(l))
        trailing = [l for l in ep["lines"][last_hook_idx + 1:] if l.strip()]
        if trailing:
            issues.append(("WARN", "【集末钩子】之后还有内容，钩子必须放在最后"))

    if not ep["title"]:
        issues.append(("WARN", "集标题为空"))

    long_lines = [(s, char_count(t)) for s, t, _st in ep["dialogues"] if char_count(t) > cfg["max_line"]]
    if long_lines:
        sample = "；".join(f"{s}({n}字)" for s, n in long_lines[:3])
        issues.append(("WARN", f"{len(long_lines)} 句台词超过 {cfg['max_line']} 字：{sample}"))

    # 语气括号注：默认不加，注了要可执行
    anns = [a for a in ep["annotations"]
            if not any(k in a for k in ("心声", "画外", "电话", "独白", "自语"))]
    if ep["dialogues"] and len(anns) / len(ep["dialogues"]) > TONE_ANN_MAX:
        issues.append(("WARN", f"{len(anns)}/{len(ep['dialogues'])} 句台词带语气括号注：滥用语气注是外行标志，"
                               f"语气优先由台词文本、标点和动作行承担，只给读法不明显的句子注"))
    vague = [a for a in anns if any(w in a for w in VAGUE_TONE_WORDS)]
    if vague:
        issues.append(("WARN", f"语气注里有空泛情绪词（{'、'.join(vague[:4])}）：写成可执行的读法"
                               f"（压低声音／一字一顿／喘着说），不写「愤怒地」"))

    action_text = "\n".join(l for l in ep["lines"] if ACTION_RE.match(l))
    hits = [w for w in LOOP_WORDS if w in action_text]
    if hits:
        issues.append(("WARN", f"动作里有循环词（{'、'.join(hits)}），生成时会做成循环动画，改成单次动作+末帧锚定"))
    notes = [w for w in COMMENTARY if w in action_text]
    if notes:
        issues.append(("WARN", f"动作里有不可拍的解说词（{'、'.join(notes)}），改成摄影机拍得到的画面"))
    emo = [w for w in EMOTION_WORDS if w in action_text]
    if emo:
        issues.append(("WARN", f"动作行里有情绪词（{'、'.join(emo)}）：改成脸上看得见的变化；"
                               f"原著只写表情就只给脸部特写，不要加握拳砸桌这类原文没有的动作"))
    gore = [w for w in GORE_WORDS if w in action_text]
    if gore:
        issues.append(("WARN", f"动作行里有高危拦截词（{'、'.join(gore)}）：下游平台易拦截，"
                               f"按 references/platform-safety.md 转译成物理证据"
                               f"（如「骨骼受力脆响」「石柱爆开蛛网裂纹」），打斗节奏与胜负不动"))

    ph = [w for w in PLACEHOLDER_WORDS if w in body]
    if ph:
        issues.append(("FAIL", f"留了占位词（{'、'.join(ph)}）——每集都要写实，不许「同上/其余同理」，少一集就是没交付"))

    if known_names:
        unknown = sorted({s for s, _t, st in ep["dialogues"]
                          if needs_card(s, st) and s not in known_names})
        if unknown:
            issues.append(("WARN", f"人物表外的说话人：{'、'.join(unknown[:6])}"))

    # 只读派生快照：下游（报告/前端/分镜补差）按同一个 target 解释这集的数字，
    # 不用各自再算一遍区间（各自算就是第二份真源）。既有字段一个不动。
    # dialogue_seconds：台词估时（台词字数 ÷ SPEECH_RATE），与 dur（镜头合计）并列为
    # 剧本层时长真源；经 estimated_seconds_for_script 取脏值口径（缺失/非数/零/负 → 0.0），
    # 不抛异常、不新增 FAIL 门。逐镜与旧格式两分支共用这一个返回点，天然都覆盖。
    return {"num": ep["num"], "title": ep["title"], "chars": total,
            "ratio": ratio, "scenes": ep["scenes"], "shots": len(shots),
            "dur": total_dur,
            "dialogue_seconds": round(estimated_seconds_for_script(ep.get("dialogue_chars")), 1),
            "issues": issues, "lines": ep["lines"],
            "target_seconds": target,
            "shot_total_range": [shot_range[0], shot_range[1]],
            "shot_min": shot_min,
            "shot_mode_range": [shot_mode_range[0], shot_mode_range[1]],
            "legacy_range": [legacy_range[0], legacy_range[1]]}


def load_names(project):
    path = os.path.join(project, "02-人物表.md")
    if not os.path.isfile(path):
        return set()
    names = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = re.match(r"^\s*[-*|]?\s*\**([\u4e00-\u9fa5]{2,4})\**\s*[|｜:：\-—]", line)
            if m:
                names.add(m.group(1))
                continue
            m = re.match(r"^#{1,3}\s*([\u4e00-\u9fa5]{2,4})\s*$", line)
            if m:
                names.add(m.group(1))
    return names


def report(results, cfg, summary_only=False, fail_only=False, explain=False):
    fails = warns = waived_n = 0
    quiet = summary_only or fail_only
    for r in results:
        ep_fails = [m for lv, m in r["issues"] if lv == "FAIL"]
        ep_waived = [m for lv, m in r["issues"] if lv == "WAIVED"]
        ep_warns = [m for lv, m in r["issues"] if lv not in ("FAIL", "WAIVED")]
        fails += len(ep_fails)
        warns += len(ep_warns)
        waived_n += len(ep_waived)
        mode = "逐镜" if r["shots"] >= SHOT_STRUCT_MIN else "旧格式"
        # --summary-only：全绿的集一行都不打；--fail-only：只有 WARN 的集也不打
        # 已豁免的集不折叠：越门要看得见，不然和「无视 WARN」没区别
        if quiet and not ep_fails and not ep_waived and (fail_only or not ep_warns):
            continue
        if quiet and not ep_fails:
            print(f"△ 第 {r['num']} 集 · {r['title'] or '（无标题）'}  [{mode}]  WARN {len(ep_warns)} 条"
                  f"（{hint_categories(ep_warns)}）"
                  + (f" 已豁免 {len(ep_waived)} 条" if ep_waived else ""))
            continue
        flag = "✗" if ep_fails else "✓"
        print(f"{flag} 第 {r['num']} 集 · {r['title'] or '（无标题）'}  [{mode}]")
        print(f"    字数 {r['chars']}  台词 {r['ratio']:.1%}  场景 {r['scenes']}"
              f"  镜头 {r['shots']}（{r['dur']:.0f}s）")
        if quiet:
            for m in ep_fails:
                print(f"    FAIL  {m}  〔码 {gw.code_for('script', m)}〕")
            for m in ep_waived:
                print(f"    已豁免 {m}")
        else:
            for level, msg in r["issues"]:
                if level == "FAIL":
                    print(f"    FAIL  {msg}  〔码 {gw.code_for('script', msg)}〕")
                elif level == "WAIVED":
                    print(f"    已豁免 {msg}")
                else:
                    print(f"    warn  {msg}")
        if explain and (ep_fails or ep_warns):
            for blk in explain_issues(r, ep_fails + ep_warns):
                print(blk)
    tail = f" 已豁免 {waived_n}" if waived_n else ""
    if quiet:
        print(f"\n合计 {len(results)} 集 · FAIL {fails} · WARN {warns}{tail}"
              + ("（--summary-only：无问题的集已折叠，全量看 verify_all.py --all）" if not fails else ""))
        if fails:
            print("⛔ FAIL 必须清零才能交付下一批。")
        return 1 if fails else 0
    print()
    print(f"合计 {len(results)} 集 · FAIL {fails} · WARN {warns}{tail}")
    if fails:
        print("⛔ FAIL 必须清零才能交付下一批。")
    return 1 if fails else 0


# ───────────────────────── --explain：把 FAIL 钉到原文行 ─────────────────────────

_CAT_KEYS = (("景别", "景别"), ("台词", "台词"), ("字数", "字数"), ("镜", "镜头"),
             ("节奏", "节奏"), ("语气", "语气注"), ("情绪词", "情绪词"),
             ("动作", "动作"), ("场景", "场景"), ("钩子", "钩子"), ("人物表", "人物表"))


def hint_categories(msgs):
    """WARN 只报类别与条数，不再逐条进交付说明（历史集逐条枚举是 O(N²) 的来源）。"""
    cats = {}
    for m in msgs:
        for key, label in _CAT_KEYS:
            if key in m:
                cats[label] = cats.get(label, 0) + 1
                break
        else:
            cats["其他"] = cats.get("其他", 0) + 1
    return "、".join(f"{k} {v}" for k, v in sorted(cats.items(), key=lambda kv: -kv[1])[:4])


# 病灶：过去 FAIL 只给规则文案，模型只能重读整篇剧本再重写整集——一次白烧上万 token。
# 这里按报错里已有的线索（「」【】括住的词、镜号、占位词）反查原文行，
# 让执行者用定点编辑改那一行，而不是重吐整集。

_HINT_MIN = 3          # 短于 3 字的线索不值得反查，容易满篇命中
_SKIP_HINTS = ("打戏", "文戏", "逐镜", "旧格式", "集末钩子", "内容不够", "节奏看镜头时长")


def _hints_of(msg):
    out = []
    for h in re.findall(r"[「【]([^」】]{%d,24})[」】]" % _HINT_MIN, msg):
        if not any(s in h for s in _SKIP_HINTS):
            out.append(h)
    for h in re.findall(r"[（(]([^（）()]{3,20})[）)]", msg):
        if any(w in h for w in ("同上", "闪回", "叠化", "平视", "正面", "固定", "手持")):
            out.append(h)
    return out


def _shot_lines(lines, nos):
    hits = []
    for i, ln in enumerate(lines):
        m = SHOT_RE.match(ln)
        if m and int(m.group(1)) in nos:
            hits.append((i, ln))
    return hits


# 数值型 FAIL（字数不够、台词占比不够）没有「」线索可反查——但它们有**结构性落点**：
# 字数不足 → 最短的那几镜（补字最省事的地方）；台词不足 → 一句台词都没有的镜头。
# 没有这一步，--explain 对这类 FAIL 就是空输出，模型只能重读整集再重写（白烧一轮）。
def _numeric_anchors(msg, lines):
    """返回若干条定位提示；无线索就返回空 list（不编造行号）。"""
    out = []
    shot_idx = [i for i, ln in enumerate(lines) if SHOT_RE.match(ln)]
    if not shot_idx:
        return out
    if "字数" in msg and ("低于下限" in msg or "不足" in msg):
        # 每个镜头的正文长度（镜行到下一镜行之间）——最短的先补
        spans = []
        for k, i in enumerate(shot_idx):
            end = shot_idx[k + 1] if k + 1 < len(shot_idx) else len(lines)
            body = "".join(lines[i + 1:end])
            spans.append((len(body), i, lines[i].strip()))
        spans.sort(key=lambda x: x[0])
        for size, i, head in spans[:2]:
            out.append(f"第 {i + 1} 行 `{head}`（本镜正文仅 {size} 字，最短的一处，补字从这里下手）")
    if "台词" in msg and ("低于" in msg or "只填得满" in msg):
        # 找出完全没有台词行的镜头
        empty = []
        for k, i in enumerate(shot_idx):
            end = shot_idx[k + 1] if k + 1 < len(shot_idx) else len(lines)
            body = lines[i + 1:end]
            if not any(DIALOGUE_RE.match(ln.strip()) for ln in body if ln.strip()):
                empty.append((i, lines[i].strip()))
        for i, head in empty[:2]:
            out.append(f"第 {i + 1} 行 `{head}`（本镜一句台词都没有，补台词从这里下手）")
    return out


def explain_issues(r, msgs):
    """返回若干段 `      ↳ …` 文本：命中原文行 + 改法提示。"""
    blocks = []
    lines = r.get("lines") or []
    for msg in msgs:
        nos = {int(n) for n in re.findall(r"(?<!\d)(\d{1,3})\s*镜", msg)}
        loc = []
        if nos:
            for idx, ln in _shot_lines(lines, nos)[:3]:
                nxt = lines[idx + 1].strip() if idx + 1 < len(lines) else ""
                loc.append(f"第 {idx + 1} 行 `{ln.strip()}`" + (f" → `{nxt[:40]}`" if nxt else ""))
        for hint in _hints_of(msg):
            for idx, ln in enumerate(lines):
                if hint in ln:
                    loc.append(f"第 {idx + 1} 行 `{ln.strip()[:70]}`")
                    break
        if not loc:
            loc = _numeric_anchors(msg, lines)
        fix = _FIX_HINTS.match(msg)
        tail = f"｜改法：{msg[fix.end():].strip()}" if fix else ""
        if loc:
            blocks.append("      ↳ " + "；".join(loc[:3]) + tail)
    return blocks


_FIX_HINTS = re.compile(r"^[^（）]*（[^（）]*合法路径[^（）]*）")



def collect(path):
    if os.path.isdir(path):
        files = sorted(glob.glob(os.path.join(path, "ep-*.md")))
        if not files:
            print(f"✗ {path} 下没有 ep-*.md——本集剧本还没落盘。缺哪一层问一条命令：\n    "
          f'python "<技能目录>/ledger.py" next --project "<项目目录>"', file=sys.stderr)
        return files
    return [path]


def cmd_selftest(_args):
    good = """## 第 1 集 · 撕婚书

【场景】民政局门口 · 日 · 外

【镜 1】中景 ｜ 固定 ｜ 3s
【动作】林晚站在台阶下，手里攥着户口本。

【镜 2】近景 ｜ 缓推 ｜ 3s
【动作】陆时衍从台阶上走下来，脚步没停。

陆时衍：签了它，我们两清。
林晚：你就这么急？
陆时衍：急的是你，不是我。

【镜 3】特写 ｜ 手持 ｜ 3s
【动作】他把婚书抽出去，当着她的面撕成两半，纸屑落在她鞋面上。她没动，只是盯着那两半纸。

【集末钩子】她蹲下去捡，指尖碰到一张照片——背面写着一行字。
"""
    cfg = dict(DEFAULTS)
    eps = parse_episodes(good)
    assert len(eps) == 1, f"应解析 1 集，实际 {len(eps)}"
    r = check_episode(eps[0], cfg, set())
    fails = [m for lv, m in r["issues"] if lv == "FAIL"]
    # 这段样例句字数不足下限，应触发字数 FAIL，但不能触发场景/钩子/台词问题
    assert any("字数" in m for m in fails), "应报字数不足"
    assert not any("场景" in m or "钩子" in m for m in fails), "不应误报场景或钩子"
    assert eps[0]["scenes"] == 1 and eps[0]["hooks"] == 1, "场景/钩子计数错误"
    assert eps[0]["dialogue_chars"] > 0, "台词字数统计为 0"

    bad = """## 第 2 集

林晚走进房间，天很黑，她想起很多年前的事，那时候她还小，什么都不懂，只是觉得日子过得很慢很长。
"""
    eps2 = parse_episodes(bad)
    r2 = check_episode(eps2[0], cfg, set())
    msgs = " ".join(m for _, m in r2["issues"])
    assert "台词占比" in msgs and "场景" in msgs and "钩子" in msgs, "应同时报台词/场景/钩子缺失"

    emo = parse_episodes("## 第 3 集\n\n【场景】屋内 · 夜 · 内\n\n【动作】他脸色一沉，怒火中烧。\n\n【集末钩子】门外有脚步声。\n")
    r3 = check_episode(emo[0], cfg, set())
    m3 = " ".join(m for _, m in r3["issues"])
    assert "情绪词" in m3, "应提示情绪词改成脸上可见的变化"

    ph = parse_episodes("## 第 4 集\n\n【场景】屋内 · 夜 · 内\n\n【动作】打斗同上。\n\n路人甲：让开。\n\n【集末钩子】他倒下。\n")
    r4 = check_episode(ph[0], cfg, set())
    m4 = " ".join(m for lv, m in r4["issues"] if lv == "FAIL")
    assert "占位词" in m4, f"应检出「同上」占位词：{m4}"

    gore = parse_episodes("## 第 5 集 · 破门（打戏）\n\n【场景】柴房 · 夜 · 内\n\n【动作】他一拳砸扁门闩，鲜血喷涌。\n\n家丁甲：拦住他！\n\n【集末钩子】门倒了。\n")
    r5 = check_episode(gore[0], cfg, set())
    m5 = " ".join(m for _, m in r5["issues"])
    assert "高危拦截词" in m5 and "platform-safety" in m5, f"应提示高危词转译：{m5}"

    # 打戏标记口径：全角/半角括号都认，光出现「打戏」二字不算——与 check_delivery.py 认同一个写法，
    # 否则同一集在两道门里分别是文戏和打戏，占比下限对不上。
    assert FIGHT_MARKER_RE.search("破门（打戏）") and FIGHT_MARKER_RE.search("破门(打戏)"), \
        "打戏标记应同时认全角和半角括号"
    assert not FIGHT_MARKER_RE.search("打戏之外的谈判"), "标题只出现「打戏」二字不该判成武戏"

    # 分镜：无镜行 = FAIL；镜行不计字数；镜号/景别/时长要解析出来
    nk = parse_episodes("## 第 6 集 · 无镜\n\n【场景】屋内 · 夜 · 内\n\n【动作】他推门进来。\n\n"
                        "【集末钩子】门开了。\n")
    m6 = " ".join(m for lv, m in check_episode(nk[0], cfg, set())["issues"] if lv == "FAIL")
    assert "【镜】" in m6, f"应检出无分镜：{m6}"

    shot_src = ("## 第 7 集 · 分镜\n\n【场景】竹坡 · 清晨 · 外\n\n"
                "【镜 1】大全景 ｜ 缓推 ｜ 3s\n【动作】雾压着地面。\n\n"
                "【集末钩子】剑停在竹前。\n")
    ep7 = parse_episodes(shot_src)[0]
    assert ep7["shots"] and ep7["shots"][0]["dur"] == 3.0 and ep7["shots"][0]["size_ok"], "分镜解析失败"
    r7 = check_episode(ep7, cfg, set())
    assert r7["shots"] == 1 and r7["dur"] == 3.0, f"分镜计数错误：{r7['shots']}/{r7['dur']}"
    assert r7["chars"] < 40, f"分镜行不该计入正文字数：{r7['chars']}"
    f7 = " ".join(m for lv, m in r7["issues"] if lv == "FAIL")
    assert f"少于 {shot_min_for()} 镜" in f7, f"少于交付下限必须 FAIL（逐镜模式是唯一交付格式）：{f7}"
    # 返回值里的只读派生快照：下游按同一个 target 解释这集的数字，不用各自再算
    assert r7["target_seconds"] == EP_SECONDS_DEFAULT and r7["shot_min"] == shot_min_for(), r7
    assert r7["shot_total_range"] == [78.0, 120.0], r7
    assert r7["shot_mode_range"] == [750, 1350] and r7["legacy_range"] == [900, 1080], r7

    nodur = parse_episodes("## 第 9 集 · 缺时长\n\n【场景】屋内 · 夜 · 内\n\n"
                           "【镜 1】中景 ｜ 固定\n【动作】他推门。\n\n【集末钩子】门开了。\n")
    r9 = check_episode(nodur[0], cfg, set())
    f9 = " ".join(m for lv, m in r9["issues"] if lv == "FAIL")
    assert "没写时长" in f9, f"缺镜头时长必须 FAIL：{f9}"
    assert "90 秒节奏" in f9, f"缺时长文案必须写该集目标秒数（默认 90）：{f9}"

    # ── 派生函数：60/90/180 三行必须逐项等于契约（改公式就红）──
    assert shot_total_range(60) == (52.0, 80.0), shot_total_range(60)
    assert shot_total_range(90) == (78.0, 120.0), shot_total_range(90)
    assert shot_total_range(180) == (156.0, 240.0), shot_total_range(180)
    assert (shot_min_for(60), shot_min_for(90), shot_min_for(180)) == (13, 20, 39), \
        (shot_min_for(60), shot_min_for(90), shot_min_for(180))
    assert shot_target_range(60) == (55.0, 65.0) and shot_target_range(90) == (82.5, 97.5) \
        and shot_target_range(180) == (165.0, 195.0), "写作目标区间派生错误"
    assert shot_mode_chars_range(60) == (500, 900) and shot_mode_chars_range(90) == (750, 1350) \
        and shot_mode_chars_range(180) == (1500, 2700), "逐镜字数区间派生错误"
    assert legacy_chars_range(60) == (600, 720) and legacy_chars_range(90) == (900, 1080) \
        and legacy_chars_range(180) == (1800, 2160), "旧格式字数区间派生错误"
    # 缺省参数＝默认单集 90 秒；脏值/超界归一后计算，不抛
    assert shot_total_range() == shot_total_range(90) and shot_min_for() == shot_min_for(90)
    assert shot_total_range(None) == shot_total_range(90), "None 必须按默认 90 秒算"
    assert shot_total_range(999) == shot_total_range(180) and shot_total_range(0) == shot_total_range(90)
    # 基准常量仍是旧值：文档对账与兼容别名都靠它
    assert SHOT_TOTAL_RANGE_BASE == (52.0, 80.0) and SHOT_MIN_BASE == 13
    assert EP_SECONDS_BASE == 60.0 and EP_SECONDS == EP_SECONDS_DEFAULT == 90.0

    # ── 分镜门按该集 target_seconds 派生：52~80 秒 / 13 镜只是 60 秒基准 ──
    def _shot_ep(no, count, dur):
        body = "".join("【镜 %d】中景 ｜ 固定 ｜ %gs\n【动作】她抬眼。\n\n" % (i, dur)
                       for i in range(1, count + 1))
        return parse_episodes("## 第 %d 集 · 分镜门\n\n【场景】屋内 · 夜 · 内\n\n%s"
                              "林晚：走。\n\n【集末钩子】她走了。\n" % (no, body))[0]

    # 90 秒：13 镜 × 4 秒 = 52 秒 → 镜数不足 20、总时长也不在 78~120 秒，两条都要报
    f90 = " ".join(m for lv, m in check_episode(_shot_ep(20, 13, 4), cfg, set(), 90)["issues"]
                   if lv == "FAIL")
    assert "少于 20 镜" in f90, f"90 秒口径镜数下限必须是 20：{f90}"
    assert "镜头时长合计 52" in f90 and "不在 78~120s" in f90, f"90 秒口径总时长门文案不对：{f90}"

    # 90 秒：20 镜 × 4 秒 = 80 秒 → 总时长门不报（80 落在 78~120 内）
    r90ok = check_episode(_shot_ep(21, 20, 4), cfg, set(), 90)
    assert not [m for lv, m in r90ok["issues"] if lv == "FAIL" and "镜头时长合计" in m], \
        f"80 秒在 90 秒口径的区间内，不该报总时长：{r90ok['issues']}"
    assert not [m for lv, m in r90ok["issues"] if lv == "FAIL" and "少于" in m], r90ok["issues"]

    # 60 秒：13 镜 65 秒 → 与改前一致（13 镜够、65 秒落在基准区间内，两项都不报）
    r60 = check_episode(_shot_ep(22, 13, 5), cfg, set(), 60)
    f60 = [m for lv, m in r60["issues"] if lv == "FAIL"]
    assert not [m for m in f60 if "镜头时长合计" in m or "少于" in m], f"60 秒口径不该报分镜门：{f60}"
    assert r60["target_seconds"] == 60.0 and r60["shot_min"] == 13, r60

    # 画风锁基底感知：3D/真人基底禁「特写×平视正面」；未定或 2D/水墨不启用
    frontal = ("## 第 10 集 · 平视特写\n\n【场景】屋内 · 夜 · 内\n\n"
               + "".join(f"【镜 {i}】特写 ｜ 平视正面 ｜ 固定 ｜ 3s\n【动作】她抬眼。\n\n"
                         for i in range(1, 11))
               + "林晚：走。\n\n【集末钩子】她走了。\n")
    ep10 = parse_episodes(frontal)[0]
    for base in ("3D", "真人"):
        c = dict(DEFAULTS)
        c["style_base"] = base
        w = " ".join(m for lv, m in check_episode(ep10, c, set())["issues"] if lv == "WARN")
        assert "特写×平视正面" in w, f"{base} 基底应拦「特写×平视正面」：{w}"
    for base in (None, "2D", "水墨"):
        c = dict(DEFAULTS)
        if base:
            c["style_base"] = base
        w = " ".join(m for lv, m in check_episode(ep10, c, set())["issues"] if lv == "WARN")
        assert "特写×平视正面" not in w, f"{base or '未定基底'} 不该启用 3D/真人规则：{w}"

    # 语气注：空泛情绪词要被点名；括号注滥用要告警
    tone = parse_episodes("## 第 8 集 · 语气\n\n【场景】屋内 · 夜 · 内\n\n"
                          "叶飞（愤怒地）：你走。\n\n张超（愤怒地）：不走。\n\n"
                          "林晚（愤怒地）：都闭嘴。\n\n【集末钩子】灯灭了。\n")
    m8 = " ".join(m for _, m in check_episode(tone[0], cfg, set())["issues"])
    assert "可执行的读法" in m8 and "滥用语气注" in m8, f"应检出空泛语气词与滥用：{m8}"

    # 说话人要不要卡（D17）：判据是口型态，不是名字。同一个人、同一句，只改括号注——
    # （画外）时他不露脸，官方让他走稳定声音描述，要求他建卡等于逼作者给没有脸的人编一张脸。
    def _uncard(ep, names):
        return [m for lv, m in check_episode(ep, cfg, names)["issues"]
                if lv == "FAIL" and "未建角色卡" in m]

    def _vo_ep(no, marker):
        # SHOT_STRUCT_MIN 镜才进「镜头模式」，未建卡那条判据才会跑——一镜的样例是空反例。
        body = "".join("【镜 %d】%s ｜ 固定 ｜ 5s\n【动作】她吹灭油灯，侧耳听门板那条缝。\n"
                       % (i, ("中景", "近景", "特写", "全景", "中近景")[i % 5])
                       for i in range(1, 11))
        return parse_episodes("## 第 %d 集 · 门外\n\n【场景】屋内 · 夜 · 内\n\n" % no + body +
                              "林晚：谁？\n\n%s更夫：钟敲了。\n\n【集末钩子】灯芯又亮了一寸。\n"
                              % marker)[0]

    assert _uncard(_vo_ep(12, "（画外）"), {"林晚"}) == [], \
        "只写（画外）的人被要求建卡：判据不在口型态上"
    # 对照组：去掉括号注，同一句就是开口台词——没有卡必须 FAIL，证明拦住的是状态不是名字
    hit = _uncard(_vo_ep(13, ""), {"林晚"})
    assert hit and "更夫" in hit[0], "开口台词的说话人没卡却没报错：%s" % hit

    # 坏文件不能被静默跳过（回归：以前 `## 第 N 集` 标题写错 → 一行 stderr + 退出码 0 = 假通过）
    import tempfile
    td = tempfile.mkdtemp()
    with open(os.path.join(td, "ep-010.md"), "w", encoding="utf-8") as f:
        f.write("# 第十集\n\n全场正文没有二级集标题。\n")
    with open(os.path.join(td, "ep-011.md"), "w", encoding="utf-8") as f:
        f.write("## 第 11 集 · 好\n\n【场景】屋内 · 夜 · 内\n\n【集末钩子】门开了。\n")
    res, bad, miss = scan_files(td, cfg, set())
    assert bad == ["ep-010.md"], f"坏文件必须被点名：{bad}"
    assert len(res) == 1 and miss == [], f"好文件照常检查：{len(res)}/{miss}"
    res2, bad2, miss2 = scan_files(os.path.join(td, "nope.md"), cfg, set())
    assert miss2 and not res2, f"路径不存在要报出来：{miss2}"

    # 每集 target 的只读解析：缺失/坏 JSON → {}（回退默认 90），正常 → 归一后的 {集号: 秒数}。
    # 读不到计划不是 FAIL；读到了也不许改写文件（脏值只影响本次计算）。
    assert load_target_seconds(os.path.join(td, "no-such-project")) == {}, "缺计划必须回退默认"
    plan_path = os.path.join(td, "episode_plan.json")
    with open(plan_path, "w", encoding="utf-8") as f:
        f.write("{not json")
    assert load_target_seconds(td) == {}, "坏 JSON 必须吞掉，不能抛"
    with open(plan_path, "w", encoding="utf-8") as f:
        json.dump({"target_seconds": 60,
                   "episodes": [{"ep": 1, "target_seconds": 60}, {"ep": 2},
                                {"ep": 3, "target_seconds": 999},
                                {"ep": 4, "target_seconds": "x"},
                                {"ep": 5, "target_seconds": 45}]}, f)
    before = os.path.getmtime(plan_path)
    got = load_target_seconds(td)
    assert got == {1: 60.0, 2: 60.0, 3: 180.0, 4: 60.0, 5: 60.0}, f"target 解析/归一错误：{got}"
    assert os.path.getmtime(plan_path) == before, "load_target_seconds 只许读，不许写盘"
    assert target_seconds_for({"episodes": [{"ep": 2, "target_seconds": 75}]}, 2) == 75.0
    assert target_seconds_for({"episodes": [{"ep": 2}], "target_seconds": 60}, 2) == 60.0
    assert target_seconds_for({"target_seconds": 120}, 5) == 120.0
    assert target_seconds_for({}, 5) == EP_SECONDS_DEFAULT, "全缺省必须回退默认 90"
    # scan_files 带 targets：同一份剧本按每集自己的 target 判定（缺省照旧回退 90）
    res3, _bad3, _miss3 = scan_files(td, cfg, set(), targets={11: 60})
    assert [r["target_seconds"] for r in res3] == [60.0], f"逐集 target 没传到机检：{res3}"

    # 口型/语气注归位：白名单原样、近义归一、非口型搬 tone、修不了才报错，且必须幂等。
    lip_words = [w for w, _s in LIP_MARKER]
    for word in lip_words:
        n = normalize_dialogue_annotation(word, "")
        assert n == {"mark": word, "tone": "", "warnings": [], "error": ""}, \
            "白名单词「%s」必须原样保留：%r" % (word, n)
    for raw, want in (("内心独白", "心声"), ("(O.S.)", "画外"), (" 旁 白 ", "画外"),
                      ("电话里", "电话"), ("广播里", "广播"), ("录音里", "录音")):
        n = normalize_dialogue_annotation(raw, "")
        assert n["mark"] == want and n["warnings"] and not n["error"], \
            "近义写法「%s」应归为「%s」：%r" % (raw, want, n)
    n = normalize_dialogue_annotation("咬牙", "")
    assert n["mark"] == "" and n["tone"] == "咬牙" and n["warnings"] and not n["error"], \
        "非口型注应搬进语气注：%r" % (n,)
    again = normalize_dialogue_annotation(n["mark"], n["tone"])
    assert again["mark"] == n["mark"] and again["tone"] == n["tone"] and not again["warnings"], \
        "归位必须幂等（第二次不得再产生修正）：%r" % (again,)
    bad = normalize_dialogue_annotation("咬牙", "低声")
    assert bad["error"] and "不在白名单" in bad["error"] and "低声" in bad["error"], \
        "口型位塞了白名单外的词且语气位已被占时必须报错：%r" % (bad,)
    assert bad["mark"] == "咬牙" and bad["tone"] == "低声", \
        "报错时保持输入原值（幂等契约）：%r" % (bad,)
    both = normalize_dialogue_annotation("心声", "压低声音")
    assert both == {"mark": "心声", "tone": "压低声音", "warnings": [], "error": ""}, \
        "口型注与语气注并存是规范格式，必须合法通过：%r" % (both,)
    aliased = normalize_dialogue_annotation("内心独白", "低声")
    assert aliased["mark"] == "心声" and aliased["tone"] == "低声" \
        and aliased["warnings"] and not aliased["error"], \
        "近义写法与语气注并存应归一后合法通过且带提醒：%r" % (aliased,)
    long_tone = normalize_dialogue_annotation("", "把声音压得很低很低几乎听不清")
    assert long_tone["error"] and len(long_tone["tone"]) > TONE_ANN_MAX_CHARS, \
        "语气注超长必须报错且不截断：%r" % (long_tone,)

    assert script_dialogue_line("林晚", "你走吧", "心声") == "（心声）林晚：你走吧", "口型注拼行错误"
    assert script_dialogue_line("林晚", "你走吧", "", "压低声音") == "林晚（压低声音）：你走吧", "语气注拼行错误"
    assert script_dialogue_line("林晚", "你走吧") == "林晚：你走吧", "无注拼行错误"
    assert script_dialogue_line("林晚", "你走吧", "内心独白") == "（心声）林晚：你走吧", "归位后拼行错误"
    assert script_dialogue_line("林晚", "你走吧", "心声", "压低声音") == "（心声）林晚（压低声音）：你走吧", \
        "口型注与语气注并存拼行错误"
    try:
        script_dialogue_line("林晚", "你走吧", "咬牙", "低声")
    except ValueError as exc:
        assert "不在白名单" in str(exc), "冲突报错文案不对：%s" % exc
    else:
        raise AssertionError("mark+tone 冲突必须抛 ValueError")

    print("✓ self-test 通过（解析 / 字数 / 台词占比 / 场景 / 钩子 / 情绪词 / 占位词 / 高危词 / "
          "打戏标记口径 / 分镜 / 60-90-180 派生表 / 按集 target 的分镜门 / 每集 target 只读解析 / "
          "基底感知特写禁组合 / 说话人要不要卡 / 口型语气注归位 / 异常检出 / 坏文件不静默跳过）")
    return 0


def cmd_scope_selftest():
    """新增门（作用域 / 折叠 / explain）必须带反例：判据一条没放宽，只是少印、少查本次范围。"""
    src = parse_episodes(SHOT_SAMPLE_FAIL)
    a = check_episode(src[0], dict(DEFAULTS), set())
    b = parse_episodes(SHOT_SAMPLE_FAIL.replace("第 1 集", "第 2 集"))
    bb = check_episode(b[0], dict(DEFAULTS), set())
    want = parse_episodes_arg("1")
    assert want == {1}, f"--episode 解析错误：{want}"
    assert [r["num"] for r in (a, bb) if in_scope(want, r["num"])] == [1], "作用域漏筛/多筛"
    assert in_scope(parse_episodes_arg("1"), None) is True, "解析不出集号必须留在作用域内（宁可多查）"
    assert in_scope(None, 9) is True, "不限作用域时任何集都要查"

    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        report([a, bb], dict(DEFAULTS), summary_only=True)
    def n_warn(s):
        return len(re.findall(r"(?m)^    warn ", s))

    def n_fail(s):
        return len(re.findall(r"(?m)^    FAIL ", s))

    txt = buf.getvalue()
    assert n_fail(txt) > 0, "--summary-only 不能折叠掉 FAIL"
    assert "合计 2 集" in txt, "--summary-only 末行合计不能少"
    assert n_warn(txt) == 0, "summary-only 下 FAIL 集只展开 FAIL 行，warn 不逐条印"
    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2):
        report([a, bb], dict(DEFAULTS))
    t2 = buf2.getvalue()
    assert t2.count("✗ 第") == 2, "默认模式必须逐集展开"
    assert n_warn(t2) > n_warn(txt), "展开模式的 warn 明细必须多于折叠模式"
    assert n_fail(t2) == n_fail(txt), "两种模式查出的 FAIL 必须一模一样（判据没放宽）"

    ex = explain_issues(a, [m for _, m in a["issues"] if "镜" in m][:1])
    if any("镜" in m for _, m in a["issues"]):
        assert ex and "第" in ex[0], "--explain 应把报错钉到原文行"
    assert explain_issues(a, ["这条报错没有任何可反查的线索"]) == [], "无线索时不该编造行号"

    # 数值型 FAIL（字数不足 / 台词占比不够）没有「」线索可反查，但有结构性落点：
    # 没有这一步，--explain 对这类 FAIL 就是空输出，模型只能重读整集再重写。
    eps_num = parse_episodes(SHOT_SAMPLE_FAIL)
    r_num = check_episode(eps_num[0], dict(DEFAULTS), set())
    num_fail = [m for lv, m in r_num["issues"] if lv == "FAIL"]
    assert any("字数" in m for m in num_fail), f"样本该触发字数 FAIL：{num_fail}"
    ex_num = explain_issues(r_num, [m for m in num_fail if "字数" in m])
    assert ex_num and "第" in ex_num[0] and "行" in ex_num[0], \
        f"数值型 FAIL 也该给落点行号：{ex_num}"
    ex_talk = explain_issues(r_num, [m for m in num_fail if "台词" in m])
    assert ex_talk and "第" in ex_talk[0], f"台词占比 FAIL 也该给落点：{ex_talk}"
    # 反例：无线索又非数值型的报错不许编造行号
    assert explain_issues(r_num, ["这句报错既无线索也非数值型"]) == [], "不该编造行号"

    print("✓ scope self-test 通过（作用域筛 / 折叠不吞 FAIL / 默认全展开 / explain 反查原文行 / "
          "数值型 FAIL 给结构性落点）")
    return 0


SHOT_SAMPLE_FAIL = """## 第 1 集 · 撕婚书

【场景】民政局门口 · 日 · 外

【镜 1】中景 ｜ 固定 ｜ 3s
【动作】林晚站在台阶下，手里攥着户口本。

【镜 2】中景 ｜ 固定 ｜ 3s
【动作】陆时衍从台阶上走下来，脚步没停。

陆时衍：签了它。

【集末钩子】她蹲下去捡。
"""


def auto_fix_script(text):
    """宽容格式归一化：静默修复纯机械排版错误，不改变语义。"""
    fixes = 0
    lines = text.splitlines()
    new_lines = []
    
    for line in lines:
        old_line = line
        
        # 1. 修复半角方括号/错位括号 -> 全角【】
        line = re.sub(r"^\[\s*场景\s*\]", "【场景】", line)
        line = re.sub(r"^\[\s*动作\s*\]", "【动作】", line)
        line = re.sub(r"^\[\s*集末钩子\s*\]", "【集末钩子】", line)
        line = re.sub(r"^\[\s*镜\s*(\d{1,3})\s*\]", r"【镜 \1】", line)
        
        # 2. 修复 【镜1】缺少空格 -> 【镜 1】
        line = re.sub(r"^【\s*镜\s*(\d{1,3})\s*】", r"【镜 \1】", line)
        
        # 3. 修复场景自带冒号 【场景：民政局】 -> 【场景】民政局
        line = re.sub(r"^【\s*场景\s*】\s*[:：]\s*", "【场景】", line)
        
        # 4. 修复集标题可能缺失空格 ##第1集 -> ## 第 1 集
        line = re.sub(r"^##\s*第\s*(\d{1,4})\s*集", r"## 第 \1 集", line)
        
        if line != old_line:
            fixes += 1
            
        new_lines.append(line)
        
    # 如果结尾没有换行符，加上（防止写回时吞掉最后一行的换行）
    out = "\n".join(new_lines)
    if text.endswith("\n") and not out.endswith("\n"):
        out += "\n"
    return out, fixes


def target_seconds_for(plan, ep):
    """该集目标秒数（转发）：唯一实现在 ``episode_budget.target_seconds_for``。

    脏值回退到**下一优先级**（计划顶层）而不是直接 90——决策链不能因为一个坏值跳级。
    """
    return episode_budget.target_seconds_for(plan, ep)


def load_target_seconds(project_dir):
    """只读 ``<project>/episode_plan.json`` → ``{集号: 归一后的秒数}``。

    文件缺失 / JSON 坏 / ``episodes`` 不是数组 → ``{}``（不报错、不写盘）。
    读不到只意味着「回退默认 90 秒」，不是 FAIL——旧项目没有计划文件也照样能机检。
    """
    if not project_dir:
        return {}
    path = os.path.join(str(project_dir), "episode_plan.json")
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(plan, dict):
        return {}
    episodes = plan.get("episodes")
    if not isinstance(episodes, list):
        return {}
    # 计划顶层是「该集字段缺失/脏值」时的下一优先级；缺失才回退默认 90。
    plan_seconds = normalize_target_seconds(plan.get("target_seconds"))
    out = {}
    for row in episodes:
        if not isinstance(row, dict):
            continue
        try:
            ep = int(row.get("ep"))
        except (TypeError, ValueError):
            continue
        seconds = row.get("target_seconds")
        out[ep] = normalize_target_seconds(
            seconds if seconds is not None else plan_seconds, plan_seconds)
    return out


def scan_files(target, cfg, names, auto_fix=False, targets=None):
    """跑遍目录/文件，返回 (逐集结果, 解析不出集的坏文件, 不存在的路径)。

    坏文件必须带出去：以前在这里 print 一行 stderr 就 continue，
    整份剧本标题写错时退出码仍是 0——机检「通过」但其实一句没查。

    ``targets``：``{集号: 秒数}``（来自 ``load_target_seconds``）。缺省 ``{}``，
    逐集回退默认 90 秒——读不到计划不是 FAIL，只是按默认口径查。
    """
    results, unparsable, missing = [], [], []
    targets = targets or {}
    for fp in collect(target):
        if not os.path.isfile(fp):
            missing.append(fp)
            continue
        with open(fp, encoding="utf-8", errors="replace") as f:
            text = f.read()
            
        if auto_fix:
            new_text, fixes = auto_fix_script(text)
            if fixes > 0:
                with open(fp, "w", encoding="utf-8", newline="\n") as fw:
                    fw.write(new_text)
                print(f"🔧 [Auto-Fix] {os.path.basename(fp)} 已自动修复 {fixes} 处纯格式错误并覆写。")
                text = new_text

        eps = parse_episodes(text)
        if not eps:
            unparsable.append(os.path.basename(fp))
            continue
        for ep in eps:
            results.append(check_episode(ep, cfg, names, targets.get(int(ep["num"]))))
    return results, unparsable, missing


def main():
    p = argparse.ArgumentParser(description="短剧分集剧本机检")
    p.add_argument("path", nargs="?", help="剧本文件或目录（不传则取 --project 下的 scripts/）")
    p.add_argument("--min", type=int, default=DEFAULTS["min"],
                   help="旧格式正文字数下限（默认 600 是 60 秒基准，按该集 target 等比放大；显式改写则以本值为准）")
    p.add_argument("--max", type=int, default=DEFAULTS["max"],
                   help="旧格式正文字数上限（默认 720 是 60 秒基准，按该集 target 等比放大；显式改写则以本值为准）")
    p.add_argument("--dialogue-min", type=float, default=DEFAULTS["dialogue_min"])
    p.add_argument("--dialogue-max", type=float, default=DEFAULTS["dialogue_max"])
    p.add_argument("--max-scenes", type=int, default=DEFAULTS["max_scenes"])
    p.add_argument("--max-line", type=int, default=DEFAULTS["max_line"])
    p.add_argument("--project", help="项目目录：用于核对 02-人物表.md，也是 path 省略时 scripts/ 的来处")
    add_scope_args(p)
    p.add_argument("--explain", action="store_true",
                   help="有问题时反查原文行（`↳ 第 N 行 …`），用定点编辑改那一行，别重吐整集")
    p.add_argument("--auto-fix", action="store_true",
                   help="开启静默归一化，自动修复纯排版/标点错误并覆写源文件")
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--scope-self-test", action="store_true", help="只跑作用域/折叠/explain 三条新门的反例")
    args = p.parse_args()

    if args.self_test:
        return cmd_selftest(args)
    if args.scope_self_test:
        return cmd_scope_selftest()
    if not args.path:
        # 路径全从 --project 推：在哪个目录敲这条命令都一样，不会误扫到技能自己的 scripts/
        if args.project:
            args.path = os.path.join(args.project, "scripts")
        else:
            p.print_help()
            return 2
    if not os.path.exists(args.path):
        print(f"✗ 路径不存在：{args.path}"
              + (f"（由 --project {args.project} 推出，这一层没有 scripts/。"
                 f"先跑 ledger.py next --project \"{args.project}\" 确认台账在这层；"
                 f"台账确实不在，就照它的提示找回上一个会话的项目，别在错目录新建一个）"
                 if args.project else ""), file=sys.stderr)
        return 2

    cfg = {"min": args.min, "max": args.max, "dialogue_min": args.dialogue_min,
           "dialogue_max": args.dialogue_max, "max_scenes": args.max_scenes,
           "max_line": args.max_line}
    names = load_names(args.project) if args.project else set()

    # 画风锁基底感知：3D/真人基底启用「特写×平视正面」禁组合检查
    if args.project:
        lock = os.path.join(args.project, "03-画风锁.md")
        if os.path.isfile(lock):
            with open(lock, encoding="utf-8", errors="replace") as f:
                lock_txt = f.read()
            m_base = re.search(r"影像基底[：:]\s*(3D|三维|真人|实拍|2D|水墨)", lock_txt)
            if m_base:
                base = m_base.group(1)
                cfg["style_base"] = "3D" if base in ("3D", "三维") else ("真人" if base in ("真人", "实拍") else base)

    # 每集目标时长：只读分集计划（该集 target_seconds > 顶层 target_seconds > 默认 90）。
    # 读不到计划不是 FAIL，只是逐集回退默认；CLI 不新增必填参数。
    targets = load_target_seconds(args.project) if args.project else {}
    # 规划模式：忠实转写不强制集末钩子（原文完整收束是合法结果）。
    if args.project:
        cfg["faithful"] = load_plan_mode(args.project) == "faithful"
    results, unparsable, missing = scan_files(args.path, cfg, names,
                                              auto_fix=args.auto_fix, targets=targets)

    if missing:
        print(f"✗ 文件不存在：{'、'.join(missing)}——改查整个目录：\n    "
              f'python "<技能目录>/check_script.py" --project "<项目目录>"',
              file=sys.stderr)
        return 2
    if unparsable:
        print(f"✗ 这些文件解析不出任何 `## 第 N 集` 标题，集号/场次/台词/分镜全都没查："
              f"{'、'.join(unparsable)}（标题写法见 script-format.md：`## 第 1 集 · 标题`）",
              file=sys.stderr)

    if not results:
        if unparsable:
            print("⛔ 剧本机检 FAIL：没有一份剧本能被解析，别当成「通过」。", file=sys.stderr)
            return 1
        return 2

    nums = [r["num"] for r in results]
    want = parse_episodes_arg(args.episode)
    scoped = [r for r in results if in_scope(want, r["num"])]
    if want and not scoped:
        print(f"✗ --episode {args.episode} 在本项目里没有任何剧本（现有集号 {sorted(set(nums))[:12]}）",
              file=sys.stderr)
        return 2
    if args.project:
        # 台账里登记过理由的越门降为 WAIVED（仍打印，不再算 FAIL）
        scoped = [dict(r, issues=gw.apply(args.project, "script", r["issues"])) for r in scoped]
    code = report(scoped, cfg, summary_only=args.summary_only,
                  fail_only=args.fail_only, explain=args.explain)
    if want is None:
        gaps = [b for a, b in zip(nums, nums[1:]) if b != a + 1]
        if gaps:
            print(f"⚠ 集号不连续，断点之后接：{gaps[:8]}")
            code = 1
    if unparsable:
        code = 1                        # 坏文件不能被 report() 的全绿盖掉
    return code


if __name__ == "__main__":
    sys.exit(main())
