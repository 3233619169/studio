#!/usr/bin/env python3
"""prompt_rules.py — 提示词规则的单一真源：模型吃的 system prompt 由这里拼，不在端点里手打。

为什么进代码：`studio_server.py` 里五条 system prompt 各写一份词表、时长区间与图槽预算，
`references/*.md` 又写一份。官方接口一改就有几处会漂，而且**没有一门检查器读过它们**
（原缺陷 D6「知识在文档，不在产物与检查器」）。这里的数字全部**引用**已有真源
（`shot_contract` / `check_script` / `check_h3` / `quality_score` / `drama_format`），
不复制第二份常量；`--self-test` 反过来核对文档，凡与这里冲突的措辞判红。

用法：
    python prompt_rules.py --self-test
    python prompt_rules.py --dump storyboard        # 看某条 prompt 拼出来长什么样
"""

import ast
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import check_h3                                              # noqa: E402
import check_script                                          # noqa: E402
import check_dialogue                                        # noqa: E402  台词拟人化词表的单一真源
import drama_format                                          # noqa: E402
import episode_budget                                        # noqa: E402  全剧容量诊断的唯一换算入口
import episode_plan                                          # noqa: E402  七问/三层理由的单一真源
import episode_quota                                         # noqa: E402  批次集数配额的唯一计算入口（QUOTA_MIN/MAX）
import prompt_grammar                                        # noqa: E402  派生图纪律的叶子实现（本模块只 re-export）
import quality_score                                         # noqa: E402
import shot_contract as sc                                   # noqa: E402
import video_model as video_model_rules                      # noqa: E402

# ── 数字只从这里读，别在 prompt 文本里重述 ──────────────────────────────
SIZE_WORDS = sorted(check_script.SIZE_TO_CLASS)              # 景别词表（剧本镜头行第一段）
ANGLE_WORDS = list(check_script.ANGLE_WORDS)                 # 机位/角度词
MOVE_WORDS = sorted(sc.MOVE_EN)                              # 运镜词（渲染成官方 motion 句）
FACING_KEYS = sorted(sc.FACING_EN)                           # 朝向枚举
LIP_MARKS = tuple(w for w, _s in drama_format.LIP_MARKER)    # （画外）（心声）（电话）…
VOICE_ONLY = sorted(drama_format.VOICE_ONLY)
NO_FACE_SIZES = list(sc.NO_FACE_SIZES)
SLOT_NAMES = list(sc.REQUIRED_SLOTS)
IMG_MAX = check_h3.IMG_MAX
# 兼容别名：默认档（seedance20）的段长 / 段内镜数区间。
# **判定禁止引用**——所有段长判定一律 `video_model.segment_rule(当前模型)`；
# 这两个常量只留给既有调用点与文档展示，语义已收窄为「默认档快照」。
SEG_DUR = video_model_rules.segment_dur_range(video_model_rules.DEFAULT_VIDEO_MODEL)
SHOT_DUR = (check_h3.SEG_SEC_MIN, check_h3.SEG_SEC_MAX)
LINE_CHAR_MAX = quality_score.LINE_CHAR_MAX
# ── 单集时长与镜头门：只转发真源，本模块不写第二组数字 ──────────────────────
# 单集口径已从「固定 60 秒」改为「60~180 秒、默认 90 秒」：真源在 `episode_budget`
# （C-DURATION@1）与 `check_script`（C-SCRIPT-GATE@2）——镜数、镜头时长合计、写作目标、
# 字数软护栏全部按**该集 target** 派生。下面几个取值器只做转发：
#   · 新符号（`EP_SECONDS_DEFAULT` / `normalize_target_seconds` / `shot_total_range` …）
#     已落盘 → 直接用真源的派生结果；
#   · 尚未落盘 → 回退既有常量（同一份真源，不是另写一组数字）。
# 回退分支只保证 import 与旧调用点可用，**不承诺 90 秒结果正确**；自检里
# 「90 秒必须等于 78~120 秒 / ≥20 镜」的断言会把「待 T1」直接暴露成红，而不是静默错。
EP_SECONDS_DEFAULT = float(getattr(episode_budget, "EP_SECONDS_DEFAULT",
                                   episode_budget.EP_SECONDS))
EP_SECONDS_MIN = float(getattr(episode_budget, "EP_SECONDS_MIN", EP_SECONDS_DEFAULT))
EP_SECONDS_MAX = float(getattr(episode_budget, "EP_SECONDS_MAX", EP_SECONDS_DEFAULT))
EP_SECONDS_BASE = float(getattr(episode_budget, "EP_SECONDS_BASE",
                                check_script.EP_SECONDS))
EP_SECONDS = EP_SECONDS_DEFAULT                 # 兼容别名：语义＝默认单集秒数


def norm_seconds(seconds=None):
    """任意输入 → 该集目标秒数（缺省 90、归一进 60~180）。

    唯一入口是真源 `episode_budget.normalize_target_seconds`：脏值/越界值由它吞掉，
    提示词渲染的秒数必须与门禁判的是同一个值，否则模型按 60 秒写完、门按 90 秒判死。
    """
    fn = getattr(episode_budget, "normalize_target_seconds", None)
    if fn is None:
        return EP_SECONDS_DEFAULT if seconds is None else float(seconds)
    return float(fn(seconds, EP_SECONDS_DEFAULT))


def shot_total_range(seconds=None):
    """单集镜头时长合计的合法区间（真源 `check_script.shot_total_range`）。"""
    fn = getattr(check_script, "shot_total_range", None)
    return tuple(fn(seconds)) if fn is not None else tuple(check_script.SHOT_TOTAL_RANGE)


def shot_min_for(seconds=None):
    """单集最少镜数（真源 `check_script.shot_min_for`）。"""
    fn = getattr(check_script, "shot_min_for", None)
    return int(fn(seconds)) if fn is not None else int(check_script.SHOT_MIN)


def shot_target_range(seconds=None):
    """写作目标区间（只进提示词、不参与判定；真源 `check_script.shot_target_range`）。

    硬门是 `shot_total_range`；目标区间只用来告诉模型「往区间中段排镜」，
    改它不影响任何 PASS/FAIL/WARN。
    """
    fn = getattr(check_script, "shot_target_range", None)
    if fn is not None:
        return tuple(fn(seconds))
    lo, hi = tuple(check_script.SHOT_TOTAL_RANGE)      # 未派生时退化为硬门区间
    return (lo, hi)


def shot_mode_chars_range(seconds=None):
    """逐镜模式正文字数软护栏（真源 `check_script.shot_mode_chars_range`）。"""
    fn = getattr(check_script, "shot_mode_chars_range", None)
    if fn is not None:
        return tuple(fn(seconds))
    return (int(check_script.SHOT_MODE_MIN), int(check_script.SHOT_MODE_MAX))


# 默认档快照：既有调用点（tests / studio_server / pipeline_spec）仍按模块常量读。
# 语义已收窄为「默认单集口径的快照」，**判定一律走上面的派生函数**，别再用常量判 90/180。
SHOT_TOTAL = shot_total_range()
SHOT_MIN = shot_min_for()
SHOT_TARGET_RANGE = shot_target_range()
SHOT_MODE_RANGE = shot_mode_chars_range()
SPEECH_RATE = check_script.SPEECH_RATE          # 字/秒
SPEECH_MIN_RATIO = check_script.SPEECH_MIN_RATIO
SPEECH_MAX_RATIO = check_script.SPEECH_MAX_RATIO
SEG_SHOT_RANGE = video_model_rules.segment_shot_range(  # 段内镜数（默认档快照）
    video_model_rules.DEFAULT_VIDEO_MODEL)
TONE_ANN_MAX = check_script.TONE_ANN_MAX        # 语气注台词占比上限

# 每场战术节拍数区间：提示词硬规则与剧本草稿校验共用，不在两处各写一组数。
# 校验方（studio_server.script_draft_diagnostics）只读这里，提示词也用这两个值格式化；
# 任一处想改节拍门槛，都必须同时改这里，否则模型照着提示词写、门却照样判死。
SCENE_BEAT_RANGE = (3, 5)

# 动作拍容量与打戏场配额：文戏仍按 SCENE_BEAT_RANGE，含打斗的场放宽到
# FIGHT_SCENE_BEAT_RANGE——打戏靠回合推进，拆成多个 3~5 拍的文戏小场会把回合切碎。
# 2.5 秒/拍只用于校验「一集动作拍数够不够」，不是压内容的配额。
ACTION_BEAT_SECONDS = 2.5
FIGHT_SCENE_BEAT_RANGE = (8, 12)

# 动作白名单：剧本层只让模型写这些可生成的身体动线（与动作重复检测
# `action_repeat.ATTACK_VERBS` 同一套词），精巧动作一律列入禁写。
ACTION_VERBS = ("劈", "砍", "刺", "挡", "格", "撞", "推", "拽", "绊", "扑",
                "翻", "滚", "跃", "退", "挥", "砸", "扫", "挑", "捅", "斩")
PRECIOUS_ACTIONS = ("指尖点穴", "睫毛一颤", "瞳孔骤缩", "眉梢一挑")

# ── JSON 语法硬规则：分集 / 剧本 / 分镜三处共用同一句，避免三份文案各自漂移 ──
# 2026-11-10 真实失败：分集模型把整篇 JSON 的结构引号写成中文全角引号
# （`“state_changes”: [`），解析层当时只补括号/尾逗号，直接抛错 → 整次分集失败、
# 用户看不到任何清单。解析层已加「全角→半角」受控恢复，提示词侧仍要把话说明白：
# 结构引号只用半角，值内部要引号就用中文单引号，别拿全角双引号替代结构引号。
JSON_SYNTAX_RULE = (
    "**JSON 语法**：必须使用**半角双引号 `\"`** 作为键与字符串的引号，"
    "**禁止使用中文全角引号 `“ ”`**；字符串内部的引号用中文引号 `‘’` 可保留，"
    "但不要用它替代结构引号。"
)


def speech_chars(ep_seconds=None):
    """单集台词字数区间：`秒 × 字/秒 × 占比`——门算的就是这个式子，别在 prompt 里另写一组数。

    旧版「剧目架构」prompt 写死「对白配额 100~135 字」「全集净时长 44~50 秒」，
    而后者的下限比 `check_script.SHOT_TOTAL_RANGE` 的 52 秒低：模型照 prompt 写完，
    剧本门必 FAIL。数字只要有一个来源，另一个来源就是错的。
    """
    sec = norm_seconds(ep_seconds)
    return (int(round(sec * SPEECH_RATE * SPEECH_MIN_RATIO)),
            int(round(sec * SPEECH_RATE * SPEECH_MAX_RATIO)))


def _ratio_words():
    return "填满 %.0f%%~%.0f%% 时长（按 %g 字/秒）" % (
        SPEECH_MIN_RATIO * 100, SPEECH_MAX_RATIO * 100, SPEECH_RATE)

# ── 判断位：每个槽一句硬要求（键必须与 `shot_contract.REQUIRED_SLOTS` 一致）──
SLOT_RULES = {
    "subject": "说这句/做这事的主体是谁：填剧本里出现过的角色名或场景名，别填代词",
    "facing": "朝向与画面位置，只能填枚举：%s" % "、".join(FACING_KEYS),
    "start": "这一镜开始时画面上正在发生什么（全英文，第三人称动词短语开头如 curls his fingers / drives a deep slash，严禁以 he/she/they/it/his/her/a/the 开头；严禁带中文）",
    "change": "镜内可见的变化（全英文，一句：谁的手/身体/光线怎么变，严禁带中文）",
    "stop": "这一镜停在什么状态（全英文，严禁带中文，必须是可拍见的终点，不能写情绪）",
    "background": "背景里实际看得见的东西（全英文，名词级，别写「氛围」，严禁带中文）",
}

# ── 段末终态 end_frame 的唯一正例（分镜 prompt 与选填槽说明共用）────────────
# end_frame 是「仅段末镜必填」的条件约束，JSON schema 表达不了，生成时只锁类型、
# 由段末门禁拦缺失——所以提示词必须给一个完整英文正例（谁/在哪/什么姿态/道具什么状态），
# 照着写就不会再把情绪写进末帧。
END_FRAME_EXAMPLE = "he lies collapsed against the broken railing, sword shattered"
END_FRAME_RULE = ("段末这一镜停帧的画面（英文一句），下一段以它为衔接起点——"
                  "写这一段结束瞬间的画面终态（谁/在哪/什么姿态/道具什么状态），例如：%s"
                  % END_FRAME_EXAMPLE)

# ── 两条与官方接口有关的事实（曾经各自在文档里说过反话）──────────────────
# 派生句与 NO_SEED_FACT 的唯一实现在 `prompt_grammar`（叶子模块）：本模块只 re-export，
# 保住既有调用点（`prompt_rules.derive_clause` / `prompt_rules.NO_SEED_FACT`）与文档引用。
NO_SEED_FACT = prompt_grammar.NO_SEED_FACT
DERIVED_BASE_WORD = prompt_grammar.DERIVED_BASE_WORD
derive_clause = prompt_grammar.derive_clause
SEED_RULE = (
    "生图接口%s，别承诺「同 seed」。派生图的唯一可执行说法是"
    "「以母图作参考图垫图重出」；H3 视频请求同样%s。" % (NO_SEED_FACT, NO_SEED_FACT)
)
CLOSEUP_RULE = (
    "五官特写图默认**不投** H3：本段图槽上限 %d 张要留给「本段真的在画的人/景/物」，"
    "多一张同一张脸的参考就多挤掉一个主体。只有同时满足两条才追加："
    "① 本段主体表算完还有空槽；② 该角色在本段有近景/特写档镜头（脸占画面高度可读）。"
    "官方允许「一个主体由多张参考图定义」（ref-en：One subject may be defined by "
    "multiple reference assets），所以这是**预算取舍**，不是官方禁令。" % IMG_MAX
)


def _fmt_range(lo, hi, unit="秒"):
    """区间写法：唯一实现在 check_script.fmt_range，这里只转引（studio_server 经本模块调用）。"""
    return check_script.fmt_range(lo, hi, unit)


def _segment_teaching(rule, seconds=None):
    """段长 / 段内镜数教法 → (段长句, 排段建议句)。

    `seconds` 是**该集**目标时长（缺省走 `norm_seconds`，即 90 秒）。排段建议里的
    「N 秒按几段排」必须按该集时长渲染：`%g` 格式化 60.0 仍是 `60`，
    所以 **60 秒时输出与改造前逐字一致**（保留既有测试的保护意图）。

    数字全部来自 `SegmentRule` 字段（不写第二组字面量）：
    - 默认档（2.0 / H3，无碎段区）：`每段 4~15 秒、每段 2~3 镜`，
      排段建议沿用既有「N 秒按 5 段左右排，每段 2~3 镜、8~13 秒，单段不超过 15 秒」；
    - 2.5 档：`每段 25~30 秒（下限 12 秒、上限 30 秒），每段 5~10 镜`，
      排段建议明确「避免 16~24 秒的碎段、段数越少越好」，且**不出现**旧口径
      「单段不超过 15 秒」「每段 2~3 镜」「8~13 秒」，否则模型仍会按旧档切碎段。
    """
    sec = norm_seconds(seconds)
    dur = _fmt_range(rule.min_seconds, rule.max_seconds, " 秒")
    shots = "%d~%d 镜" % (rule.shot_min, rule.shot_max)
    if rule.fragment_min_seconds is None:
        head = "每段 %s（官方 H3 段长硬区间），每段 %s" % (dur, shots)
        # 这一段沿用既有教学原文（8~13 秒的细段配 2~3 镜、5 段左右），只把「段数」的
        # 前置秒数与「单段不超过」的上限参数化：60 秒文案逐字不变（R7.1），
        # 2.5 档不复用此句（否则仍按旧档切碎段）。
        layout = ("%g 秒按 5 段左右排，每段 2~3 镜、8~13 秒，单段不超过 %g 秒"
                  % (sec, rule.max_seconds))
        return head, layout
    preferred = _fmt_range(rule.preferred_min_seconds, rule.preferred_max_seconds, " 秒")
    fragment = _fmt_range(rule.fragment_min_seconds, rule.fragment_max_seconds, " 秒")
    head = ("每段 %s（下限 %g 秒、上限 %g 秒），每段 %s"
            % (preferred, rule.min_seconds, rule.max_seconds, shots))
    layout = ("%g 秒按 2 段左右排，每段 %d~%d 镜、%s；避免 %s的碎段；段数越少越好"
              % (sec, rule.shot_min, rule.shot_max, preferred, fragment))
    return head, layout


def shot_line_grammar(seconds=None):
    """剧本镜头行的语法（与 `shot_contract.parse_shot_line` 同一套词表）。

    镜数与镜头时长合计按该集 `seconds` 派生：写在这一集的语法说明必须和该集的
    门禁同一个数，否则 90 秒集照着 52~80 秒写、门照样判 FAIL。
    """
    lo, hi = shot_total_range(seconds)
    return ("【镜 N】<景别> ｜ <运镜>[ ｜ <机位/角度>] ｜ <时长>\n"
            "  · 景别只能填：%s\n"
            "  · 运镜只能填：%s\n"
            "  · 机位/角度可选：%s\n"
            "  · 时长 %s，单集 ≥%d 镜、镜头时长合计 %s"
            % ("、".join(SIZE_WORDS), "、".join(MOVE_WORDS),
               "、".join(ANGLE_WORDS), _fmt_range(SHOT_DUR[0], SHOT_DUR[1]),
               shot_min_for(seconds), _fmt_range(lo, hi, "秒")))


def dialogue_line_grammar():
    """台词行语法：括号注是格式事实，不是修辞（口型四态由它派生）。"""
    return ("台词行写 `说话人：内容` 或 `%s说话人：内容`；单句 ≤%d 字。\n"
            "  · （心声）→ 闭口独白，必须有已接线角色（要写在画面里那张闭着的嘴上）\n"
            "  · （画外）→ 画外音；（电话）（广播）（录音）→ 介质声\n"
            "  · 只画外/介质声的人**不配角色卡**，走稳定声音描述\n"
            "  · 没有脸的声音源用：%s"
            % ("/".join("（%s）" % w for w in LIP_MARKS), LINE_CHAR_MAX,
               "、".join(VOICE_ONLY)))


def storyboard_system_prompt(target_duration=None, video_model=None):
    """重新分镜端点：模型只许填「这一集拍什么」——剧本语法 + 六个判断位。

    旧版在这里要模型直接产 `h3_continuous_prompt`（整段英文提示词），再用正则盖掉
    `[detailed_description]`——那是「模型写不得台词句/镜行」这条纪律的反面。

    `video_model=None` → 默认档（2.0：每段 4~15 秒、每段 2~3 镜），与改动前逐字一致；
    传入 2.5 档时改为教「每段 25~30 秒、下限 12 秒、避免 16~24 秒碎段、每段 5~10 镜」。
    时长口径：`target_duration` 是该集目标秒数（缺省 90、归一进 60~180）；镜头时长合计、
    最少镜数、写作目标、台词配额、段排布**全部按它派生**，与该集的剧本门同源。
    数字全部来自 `SegmentRule` / `check_script` 派生函数，本函数不读盘（模型由调用方传入）。
    """
    sec = norm_seconds(target_duration)
    tot_lo, tot_hi = shot_total_range(sec)
    min_shots = shot_min_for(sec)
    tgt_lo, tgt_hi = shot_target_range(sec)
    speech_lo, speech_hi = speech_chars(sec)
    seg_head, seg_layout = _segment_teaching(
        video_model_rules.segment_rule(video_model), sec)
    return (
        "%s\n\n"
        "你是微短剧分镜导演。产出**逐镜剧本**与**每镜的判断位**，不产出 H3 英文正文：\n"
        "景别/运镜/时长/台词由代码渲染成英文提示词（`shot_contract.render_shot_line`），"
        "你写的英文镜行会被丢弃。\n\n"
        "【时长与分段】单集目标 %s、镜头时长合计 %s、≥%d 镜；"
        "%s；"
        "台词总量 %d~%d 字（%s）。"
        "镜头时长合计必须落在硬门 %s内（超出即剧本门 FAIL，不是可选项）：每镜 4~5 秒，"
        "单集镜头数不少于 %d 镜（下限 %g 秒；写作目标是 %s，不是门禁，按目标排镜；"
        "硬门仍允许 %s）；%s；"
        "一拍动作可拆成起/中/止多个镜头（多镜不等于多拍）；"
        "反应镜头、空镜头、转场镜头不占台词配额。输出前自查各镜 dur 之和是否落在区间，"
        "不足就把动作拆细、加反应与转场镜头。每镜的时长必须装得下该镜台词的朗读时长："
        "镜长 ≥ 台词字数 ÷ %g（向上取整，%g 字/秒）；台词密的镜头给 4~%g 秒，"
        "无台词的纯动作镜头 %g~3 秒；标完 dur 后逐镜自查「台词念得完」。\n\n"
        "【镜头行语法】\n%s\n\n"
        "【台词行语法】\n%s\n\n"
        "【判断位（英文，每镜必填）】\n%s\n\n"
        "【远景档】%s 这几档不写脸部/五官/眼神——脸只占画面高度几个百分点，"
        "写了模型只会把镜头推近或把脸画糊。\n\n"
        "【输出】纯 JSON，无 markdown：\n"
        "{\n"
        '  "title": "本集标题（≤16 字；打戏集写「（打戏）」）",\n'
        '  "hook": "集末钩子一句，放在本集最后",\n'
        '  "segments": [3, 3, 3, 3],\n'
        '  "shots": [{"no": 1, "seg": 1, "dur": 3.0, "size": "中景", "move": "缓推",'
        ' "angle": "", "scene": "民政局门口 · 日 · 外", "action": "中文动作行", '
        '"lines": [{"speaker": "林晚", "mark": "", "text": "台词"}],'
        ' "subject": "林晚", "facing": "center", "start": "...", "change": "...",'
        ' "stop": "...", "background": "...", "end_frame": "仅段末镜填"}],\n'
        '  "segments_extra": [{"seg": 1, "summary": "英文一段", "sound": "英文声效",'
        ' "music": "英文配乐"}],\n'
        '  "voices": [{"speaker": "旁白", "desc": "A low, hoarse male voice"}],\n'
        '  "characters": [{"name": "角色名", "role_tag": "主角/配角", '
        '"appearance": "可拍见的外观锚点", "voice_label": "音色", "prompt": "中文生图正文"}],\n'
        '  "scenes": [{"name": "场景名", "lighting": "光线", "mood": "氛围", '
        '"prompt": "中文生图正文"}],\n'
        '  "props": [{"name": "道具名", "material": "材质", "prompt": "中文生图正文"}]\n'
        "}"
        % (JSON_SYNTAX_RULE,
           _fmt_range(sec, sec, " 秒"),
           _fmt_range(tot_lo, tot_hi, "秒"), min_shots,
           seg_head,
           speech_lo, speech_hi, _ratio_words(),
           _fmt_range(tot_lo, tot_hi, " 秒"), min_shots,
           tot_lo, _fmt_range(tgt_lo, tgt_hi, " 秒"),
           _fmt_range(tot_lo, tot_hi, " 秒"), seg_layout,
           SPEECH_RATE, SPEECH_RATE, SHOT_DUR[1], SHOT_DUR[0],
           shot_line_grammar(sec), dialogue_line_grammar(),
           "\n".join("  · %s：%s" % (k, SLOT_RULES[k]) for k in SLOT_NAMES)
           + ("\n  · 段末镜另填 end_frame：%s" % END_FRAME_RULE),
           "、".join(NO_FACE_SIZES))
    )


def episode_plan_quota_note(quota, batch_index, batch_total, is_last,
                            remaining_after, *, mode=None):
    """逐批注入 user 提示词前的集数强约束（C-PLAN-COUNT@1 第 3 节）。

    来源：laoli §5.4 边界理由卡 + 三·第一遍「锁定精确集数」。**集数不由模型自己
    数**——配额由 ``episode_quota.allocate`` 算好传进来，本函数只做字符串拼装：
    不读文件、不读全局状态、不发请求。

    参数
    ----
    quota           本批配额（集）。 ``None`` 或 ``mode="smart"`` → 量级文案（不给集数推荐值）
    batch_index     本批序号（1 起）
    batch_total     总批数
    is_last         是否最后一批（追加「收尾停在不可逆状态变化之后」）
    remaining_after 本批及其之后各批的配额之和（含本批）
    mode            "smart" | "custom"；缺省按 ``quota is None`` 推断

    custom 文案里的 EP 起点与前批实际产出本函数拿不到，因此只写「紧接上一批的
    最后一集连续编号」——宁可不报具体集号，也不编一个可能错的 EP 号。
    """
    try:
        index = max(1, int(batch_index or 1))
    except (TypeError, ValueError):
        index = 1
    try:
        total = max(index, int(batch_total or index))
    except (TypeError, ValueError):
        total = index
    try:
        remaining = max(0, int(remaining_after or 0))
    except (TypeError, ValueError):
        remaining = 0

    is_smart = str(mode or "").strip().lower() == "smart" or quota is None
    if is_smart:
        # 智能推荐分支**不给集数推荐值**：旧文案「按本批原文容量约 N 集」会被模型当成
        # 本批必须产出的集数额度（实测 2626 字 → N=1 → 只分 1 集 120 秒写完）。
        # 这里只保留批次的硬上下限（QUOTA_MIN/QUOTA_MAX 是 schema 承载量，不是建议值）。
        note = (
            "【本批集数量级】你是第 %d/%d 批。本批集数等于本批 `boundaries` 里"
            "decision=accept 的候选断点数（穷举候选 → 七问 → 三层理由后才定），"
            "**不按字数或容量换算**；本批不得小于 %d 集、不得大于 %d 集。"
            % (index, total, episode_quota.QUOTA_MIN, episode_quota.QUOTA_MAX)
        )
    else:
        try:
            fixed = int(quota)
        except (TypeError, ValueError):
            fixed = episode_quota.QUOTA_MIN
        batches_after = max(0, total - index)
        episodes_after = max(0, remaining - fixed)
        # 最后一批不再输出「本批之后还有 0 批共 0 集」——数字对但纯冗余。
        tail = ("不得少拆也不得多拆。" if is_last else
                "本批之后还有 %d 批共 %d 集；不得少拆也不得多拆。"
                % (batches_after, episodes_after))
        note = (
            "【本批集数配额】你是第 %d/%d 批。本批必须产出恰好 %d 集"
            "——即本批 `boundaries` 里 decision=accept 的候选断点恰好 %d 条"
            "（系统按 accept 断点机械切分，accept 数 = 本批集数；"
            "紧接上一批的最后一集连续编号）。%s"
            % (index, total, fixed, fixed, tail)
        )
    if is_last:
        note += "这是最后一批：本批收尾必须停在不可逆状态变化之后。"
    return note


def episode_plan_staged_rules(*, total_source_chars: int = 0,
                              target_seconds=None, batch_index: int = 1,
                              batch_total: int = 1,
                              mode=episode_plan.PLAN_MODE_ADAPTED) -> str:
    """六阶段分集卡规则（S-SCRIPT-PIPELINE@1）——追加在 **user** 提示词。

    为什么不改 ``episode_plan_system_prompt``：那一份被 test_prompt_rules /
    test_split_rules 逐句锁着「智能推荐分支不出现集数锚点」，直接往 system
    里塞容量区间会让模型照数交卷（实测 2626 字 → 只交 1 集 120 秒）。这里
    给的是**容量事实 + 自我声明理由**，不是配额：模型仍自己定 accept 条数，
    但必须与容量事实对账并写明差异，从根上收敛「同一本书 2/3/2 集」的抖动。

    对齐 manju-laoli-skill / sd-script-engine 阶段④：九遍策划、因果与关系表、
    情节点密度、过渡即戏点、冲突签名去重、双层交付的契约字段。
    """
    sec = norm_seconds(target_seconds)
    chars = max(0, int(total_source_chars or 0))
    est = episode_budget.estimate_episode_range(chars or 100000, sec)
    lo = int(est.get("lo") or 1)
    hi = int(est.get("hi") or 1)
    if mode == episode_plan.PLAN_MODE_FAITHFUL:
        # 忠实转写：九遍策划/因果表/情节点密度/情绪曲线全部不做——它们是
        # 改编契约。只保留来源追溯（可追溯性是这个模式的立身之本）与
        # 「不发明情节单元」的转写纪律。
        return (
            "\n\n【忠实转写模式 · 分集卡只做事实登记（不是改编契约）】\n"
            "① 每条 accept 的 `title` 用原文剧情概括，不做戏剧化重命名。\n"
            "② 只登记事实：每个主事件恰好一次进 `primary_events`，"
            "跨集回扣写 `callbacks`；每个 accept 都要有 `source_trace`"
            "（指回原文行号）。⛔ 不写 `episode_thesis` / `comprehension_contract` / "
            "`retention_contract` / `emotion_curve` / `causality_table` / "
            "`plot_points` / `conflict_signature` 这些改编契约键——忠实转写不重构剧情。\n"
            "③ 断点只回答「这段原文讲了什么、下一段从哪开始」，"
            "不回答「本集目标/阻力/换策是什么」。\n"
            "④ 后续剧本阶段将逐段转写本集原文（台词逐字保留），"
            "你在规划阶段发明的任何情节都会成为无中生有的台词。"
        )
    return (
        "\n\n【分集卡契约 · 九遍策划（逐条 accept 都是一集完整分集卡，不是切点标注）】\n"
        "① 精确集数：本批原文共 %(chars)d 字，按单集 %(cap_lo)d~%(cap_hi)d 字折算，"
        "容量参考 %(lo)d~%(hi)d 集（这是事实，不是配额）。"
        "在每条 accept 的 `planning_rationale` 里写明：本批最终 accept 条数、"
        "与容量参考的差、以及完整故事单元 / 不可逆状态变化 / 钩子位置如何支持这个数。"
        "差 ≥2 集必须说明。⛔ 不得把一段连续行动腰斩成两个半集来凑数，"
        "⛔ 不得把两个不相关的戏剧单元塞进同一集。\n"
        "② 事件归属：每个主事件恰好一次进 `primary_events`，只在本集兑现；"
        "跨集回扣写 `callbacks`；每个 accept 都要有 `source_trace`。\n"
        "③ 开篇与大弧：`episode_thesis` 写清本集命题，"
        "`entering_state` 到 `exit_state` 必须是一次不可逆变化。\n"
        "④ 完整单集故事单元：进入压力 → 主动目标 → 首次策略 → 对手反制 → 换策 → "
        "可见代价 → 局部结果 → 新压力；写不出反制或换策的断点改 reject。\n"
        "⑤ 观众理解：`one_sentence_recall` 必须是普通观众能复述的一句话；"
        "`comprehension_contract` 逐条写「谁想做什么 / 阻力 / 怎么换策 / 结果怎样」。\n"
        "⑥ 局部兑现与追看：先写 `local_payoff` 再写 `retention_contract`；"
        "钩子必须是具体行动、证据、到场或关系变化，⛔ 禁止突然黑屏、半句话截断、"
        "重复上集。`hook_id` 与 `payoff_episode` 要能对上账。\n"
        "⑦ 情绪与 IP：`emotion_curve` 按「进入 / 累积 / 转折 / 兑现 / 余味」"
        "给 0~10 分，相邻集不得全是同一峰值。\n"
        "⑧ 边界与防重复：`conflict_signature` 写「压力模式 × 解决模式」，"
        "连续三集不得同公式；`next_episode_first_action` 必须是下一集第一个具体动作，"
        "不是「故事继续」这类空话。\n"
        "⑨ 三种观众终审：冷启动观众能看懂、连看观众感到真实推进、"
        "挑剔观众找得到上一集承诺的兑现；任一不过，该断点改 reject。\n\n"
        "【因果与关系表 · 每条 accept 必带】\n"
        "`causality_table` 至少三条：人物关系与利害（谁凭什么这么做）、"
        "逐场「前因｜触发｜后果」三段式（缺一段即视为没交代清楚）、"
        "以及人情世故清单（每集 ≥3 条）。凡「按常理应该如此」却没人解释过的设定，"
        "一律回填或改写，⛔ 禁止留给下游模型自补。\n"
        "`plot_points` 单集 ≥5 个情节点（一次意图变化 / 关系变化 / 信息翻转），"
        "每 15 秒至少 1 个，相邻情节点不得跨过一场戏；少于 5 个判 REVISE。\n"
        "`transition_as_beat` 为相邻两场指定过渡：动作桥 / 空镜叙事 / 声音桥三选一，"
        "写明挂在前场末尾还是后场开头；⛔ 禁止只用「随后 / 接着 / 不久后」硬接。"
        "相邻两场在场人物集合变化时，新登场人物必须有进场动作。\n"
        "【交付纪律】以上字段写进每条 accept 的结构化键里，reject 条给空数组或 null；"
        "不要用「同上」「其余同理」「格式参照前文」代替任何一条——数量不够就是没交付。"
        % {"chars": chars, "cap_lo": int(round(est.get("per_ep_chars_lo") or 0)),
           "cap_hi": int(round(est.get("per_ep_chars_hi") or 0)),
           "lo": lo, "hi": hi}
    )


_SCRIPT_CLAIM_LABELS = (
    ("entering_state", "进入状态"),
    ("goal", "本集目标"),
    ("opposition", "阻力"),
    ("first_strategy", "首次策略"),
    ("turn", "转折"),
    ("local_payoff", "局部兑现"),
    ("exit_state", "出口状态"),
    ("next_episode_first_action", "下一集第一个动作"),
    ("hook", "集末钩子"),
)


def episode_script_staged_rules(*, plan_item: Optional[Dict[str, Any]] = None,
                                target_duration=None,
                                mode=episode_plan.PLAN_MODE_ADAPTED) -> str:
    """六阶段编剧链在**剧本阶段**的兑现规则——追加在 user 提示词。

    与 ``episode_plan_staged_rules`` 成对：分集阶段把契约写进分集卡，剧本阶段必须
    把同一份契约逐项演出来。实测事故是「分集卡写满了、正文只有 414 字 / 2 场 /
    62 字台词」，原因正是剧本提示词只把分集卡当 JSON 贴在前面、没有逐项要求兑现，
    也没有给出可核对的正文预算下限。

    为什么不改 system prompt：``episode_script_clean_system_prompt`` 与
    ``episode_script_draft_system_prompt`` 共享 ``_script_writing_core()``，
    test_prompt_rules 锁着「同一 target_duration 下渲染字节一致」。追加在 user
    里既覆盖引擎生成，也覆盖导出给外部模型的整稿路径（两者共用
    ``_build_script_draft_messages``），不会出现两套文案悄悄分叉。
    """
    sec = norm_seconds(target_duration)
    speech_lo, speech_hi = speech_chars(sec)
    item = plan_item if isinstance(plan_item, dict) else {}
    if mode == episode_plan.PLAN_MODE_FAITHFUL:
        # 忠实转写：契约兑现/情节点密度/台词下限/钩子全部不做——它们会逼模型
        # 往原文里塞戏剧结构。唯一纪律是「逐段转写、不改写」。
        return (
            "\n\n【忠实转写模式 · 转写纪律（唯一纪律）】\n"
            "① 本集正文是分集计划圈定的原文区间的**逐段转写**：不增删改情节单元、"
            "不合并或拆散原文事件、不调整事件顺序。\n"
            "② 原文对白**逐字保留**（只加说话人标注）；原文叙述转写为动作行；"
            "原文没有的台词、动作、反应一律不写。⛔ 禁止添加原文没有的反转、钩子、"
            "爽点或情绪注释。\n"
            "③ 场景头按「## S编号 | 内景/外景 · 地点 | 时间段」从原文叙述推导；"
            "原文没写的环境细节留空，不脑补。\n"
            "④ 集末按原文收束，不制造悬念钩子；目标时长 %g 秒只是折算参考，"
            "实际时长由原文量决定，不为凑时长注水或删戏。\n"
            "⑤ 转写遗漏即事故：分集计划圈定区间里的每一段原文都必须落到"
            "场景头/动作行/对白行三种形态之一，⛔ 不得用「略」「同上」跳过。"
        ) % sec
    claims: List[str] = []
    for key, label in _SCRIPT_CLAIM_LABELS:
        value = item.get(key)
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False) if value else ""
        value = str(value or "").strip()
        if value:
            claims.append("  - %s：%s" % (label, value[:140]))
    for index, beat in enumerate(item.get("major_beats") or [], 1):
        if str(beat or "").strip():
            claims.append("  - 主事件 %d：%s" % (index, str(beat).strip()[:140]))
    claim_text = "\n".join(claims) if claims else "  - （分集卡未给出契约细节，按原文完整事件链写足）"
    plot_points = item.get("plot_points")
    plot_text = ""
    if isinstance(plot_points, list) and [p for p in plot_points if str(p or "").strip()]:
        plot_text = ("\n【本集情节点（分集卡已登记，逐一落成可见动作 / 对白）】\n"
                     + "\n".join("  - %s" % str(p).strip()[:140]
                                 for p in plot_points if str(p or "").strip()))
    causality = item.get("causality_table")
    causality_text = ""
    if isinstance(causality, list) and [p for p in causality if str(p or "").strip()]:
        causality_text = ("\n【因果与关系表（不得留给观众自行脑补）】\n"
                          + "\n".join("  - %s" % str(p).strip()[:140]
                                      for p in causality if str(p or "").strip()))
    transitions = item.get("transition_as_beat")
    transition_text = ""
    if isinstance(transitions, list) and [p for p in transitions if str(p or "").strip()]:
        transition_text = ("\n【场间过渡（逐条照做）】\n"
                           + "\n".join("  - %s" % str(p).strip()[:140]
                                       for p in transitions if str(p or "").strip()))
    return (
        "\n\n【六阶段契约 · 本集必须逐项演出来（不是审稿说明）】\n"
        "下面每一条都必须在正文里有一个可拍见的动作或一句对白兑现。"
        "⛔ 禁止只在 `summary` / `episode_intent` 里复述一遍就当演过；"
        "⛔ 禁止写成「随后发生了一场冲突」「两人关系恶化」这类摘要句。\n"
        "%(claims)s%(plot)s%(causality)s%(transition)s\n\n"
        "【正文密度下限（对齐分集卡的情节点设计）】\n"
        "① 单集目标 %(sec).0f 秒，台词合计不少于 %(speech_lo)d 字、"
        "按 %(speech_lo)d~%(speech_hi)d 字排布；实测 414 字正文 / 62 字台词的稿子"
        "一律视为没写完，不要交。\n"
        "② 单集不少于 %(points)d 个情节点（一次意图变化 / 关系变化 / 信息翻转），"
        "每 15 秒至少一个；原文里每个有信息的段落都要落成动作或对白，"
        "⛔ 不得用「略过」「一笔带过」「其余同理」压缩原文。\n"
        "③ 每场 %(beat_lo)d~%(beat_hi)d 个节拍，且 value_start → value_end 必须真变化；"
        "相邻两场之间用动作桥 / 空镜叙事 / 声音桥承载新信息，"
        "⛔ 禁止只靠「随后 / 接着 / 不久后」硬接。\n"
        "④ 人物为什么这么做（利害、人情世故、上下文凭据）要在对白或动作里给出，"
        "⛔ 禁止「按常理应该如此」式设定交给观众或下游模型自补。\n"
        "⑤ 集末钩子必须是具体行动、证据、到场或关系变化带来的新问题，"
        "并与「下一集第一个动作」接得上；⛔ 禁止突然黑屏、半句话截断、重复上集。\n"
        "【交付纪律】按结构整批写完，不要写「同上」「其余同理」「省略若干条」；"
        "正文长度不够时补可见动作与对白，不是补形容词，也不是补审稿说明。"
    ) % {"claims": claim_text, "plot": plot_text,
         "causality": causality_text, "transition": transition_text,
         "sec": sec, "speech_lo": speech_lo, "speech_hi": speech_hi,
         "points": 5, "beat_lo": SCENE_BEAT_RANGE[0],
         "beat_hi": SCENE_BEAT_RANGE[1]}


# ── v3 断点字段：名单只从 episode_plan.BOUNDARY_V3_FIELDS 读，本模块不留第二份副本 ──
# 提示词与 strict schema 各写一份名单，模型就会被一边要求交、另一边拒收；
# 字段的判定口径（R0/R1/R2、反事实、被否掉的另一刀）在 episode_plan.boundary_report。
_BOUNDARY_V3_FIELD_NOTES = {
    "state_from": "本集开始时哪个状态：谁在什么处境/关系/选择上",
    "state_to": "本集结束时变成什么状态",
    "state_rank": "R1 或 R2",
    "counterfactual": "二选一：把这个断点前移或后移一行会损失哪个状态台阶／删掉这一集后面哪一集接不上",
    "rejected_alternative": "同一处被否掉的另一种切法",
    "one_sentence_recall": "一句话复述：谁想做什么、被什么挡住、换什么办法、结果变了什么",
}


def _boundary_v3_fields():
    """v3 accept 字段名单（唯一来源 `episode_plan.BOUNDARY_V3_FIELDS`）。"""
    return tuple(episode_plan.BOUNDARY_V3_FIELDS)


def _boundary_v3_example(accept=True):
    """v3 字段的 JSON 片段：accept 条给占位串，reject 条给 null。"""
    parts = []
    for key in _boundary_v3_fields():
        note = _BOUNDARY_V3_FIELD_NOTES.get(key)
        if note is None:
            raise RuntimeError("episode_plan.BOUNDARY_V3_FIELDS 新增了提示词没应对的字段：%r" % (key,))
        if not accept:
            value = None
        elif key == "state_rank":
            value = "R1"
        else:
            value = "<" + note + ">"
        parts.append("%s:%s" % (json.dumps(key), json.dumps(value, ensure_ascii=False)))
    return ",".join(parts)


def _boundary_v3_contract_text():
    """accept 条必须同时交齐的 v3 字段（逐字段一句说明）。"""
    return "；".join("`%s`（%s）" % (key, _BOUNDARY_V3_FIELD_NOTES[key])
                    for key in _boundary_v3_fields())


def _episode_plan_system_prompt_faithful(target_episodes, sec, cap_lo,
                                         capacity_facts, capacity_note) -> str:
    """忠实转写模式的分集系统提示词：只转形态不改写。

    与 adapted 的差别：不交戏剧契约（进入状态/目标/阻力/换策/兑现/出口状态）、
    不交 v3 状态台阶与七问、不设 major_beats 下限；断点判据换成「剧情单元的
    自然边界」。防偷懒判据（候选覆盖全文、三层理由、reject 数量下限、禁非故事
    理由）全部保留——这些与「不改写」无关，是审查质量底线。
    """
    quota_rule = (
        "用户已指定总集数 %d 集：**本批 accept 条数必须恰好等于本批集数配额**"
        "（见 user 消息开头的【本批集数配额】），不符会打回重出。"
        % int(target_episodes)
        if target_episodes is not None else
        "总集数不由你决定：**代码会按你的 accept 断点机械切分，集数 = accept 条数**。"
    )
    faithful_json_example = (
        '{"boundaries":[{"ordinal":1,"chapter":1,"at_line":12,'
        '"story_reason":"<这一段讲的是什么剧情单元>",'
        '"audience_reason":"<这段看完观众对剧情的理解停在哪>",'
        '"continuity_reason":"<下一个剧情单元为什么从下一行开始>",'
        '"decision":"accept","reject_reason":"","title":"<本集标题>"},'
        '{"ordinal":2,"chapter":1,"at_line":30,"story_reason":"...",'
        '"audience_reason":"...","continuity_reason":"...",'
        '"decision":"reject","reject_reason":"<这条为什么不宜断集：'
        '同一剧情单元进行中，或只是场景内换镜头位置>","title":null}]}'
    )
    return (
        "你是短剧分集编辑。任务是给一部小说划分拍摄集数——**只转形态，不改写剧情**："
        "后续剧本阶段会把每集原文逐段转写为剧本格式（台词逐字保留），"
        "所以你划分的每一集就是一段将被原样搬上屏幕的原文，"
        "划分本身不影响故事内容，只影响拍摄节奏。\n\n"
        "【分集依据：剧情单元的自然边界，不是章节、字数或固定秒数】"
        "章节只是来源边界，不等于一集；长章内的剧情转折可以拆成多集，"
        "相邻短章的连续剧情可以合并。一个合适的断点是**一个剧情单元的收束处**："
        "场景转换、时间跳跃、新事件开始、一段冲突收尾之后。\n\n"
        "【你只交 boundaries 审查表】逐条字段——"
        "`ordinal`（序号，从 1 开始的正整数）、`chapter`（第几章）、"
        "`at_line`（该候选落在本章第几行，整数）、"
        "`story_reason`（这里之前讲了哪个剧情单元）、"
        "`audience_reason`（观众看到这里对剧情的理解停在哪）、"
        "`continuity_reason`（下一个剧情单元为什么从下一行开始）、"
        "`decision`（`accept` 或 `reject`）、"
        "`reject_reason`（decision=reject 时必填）、"
        "`title`（accept 条必填：本集标题，用原文剧情概括）；"
        "**不要输出任何其他字段**（不写目标/阻力/换策/钩子/节拍——忠实转写不重构剧情）。\n\n"
        "【审查要求】候选必须覆盖全文（开头、中段、结尾都有），不得只挑一个点；"
        "被拒绝的候选**至少 %d 条**，拒绝理由必须是故事理由"
        "（不许写『够 90 秒』『换章』『字数』这类非故事理由）。"
        "每条 accept 断点之间的原文量建议 ≥ 约 %d 字（单集 %g 秒的量级自查，不是硬指标）。\n\n"
        "%s\n%s\n\n"
        "【切分与集数由系统完成】你只交 `boundaries` 审查表：不输出 `episodes`、"
        "不输出 `source_spans`、**不要自己写集数**。系统会按你 `decision=accept` 的"
        "`at_line` 机械切出每集原文并保证不重不漏。\n"
        "【返回 JSON】（只输出 boundaries 一个键）\n%s\n"
        "候选按原文顺序排列（`ordinal` 从 1 连续递增）；不要虚构下一集情节。"
        % (int(episode_plan.MIN_REJECTED_BOUNDARIES_V3),
           cap_lo, sec, quota_rule, capacity_note,
           faithful_json_example)
    )


def episode_plan_system_prompt(target_seconds=None, target_episodes=None,
                               total_source_chars=None,
                               mode=episode_plan.PLAN_MODE_ADAPTED):
    """按「断点审查」分集：候选断点 → 七问（仅作提纲）→ 三层理由 → v3 状态字段 → accept/reject。

    单集时长 60~180 秒、默认 90 秒（`target_seconds` 归一后渲染）。分集依据不再是
    「章节名 / 字数 / 固定秒数」，也不是「数不可逆状态变化」（实测模型只会数出 1 条：
    projects/6 → 1 集 90 秒讲完全篇）。v3 起交 `state_from` → `state_to` 与 `state_rank`
    （R1/R2 可作集尾，R0＝状态未变不能作集尾），七问退回判断提纲、不再逐条进 JSON：
    - 智能推荐（`target_episodes is None`）：按 laoli §5.3/§5.4 先穷举候选断点，再逐条
      回答七问、写三层理由，通过的（`decision=accept`）才是断点——**集数 == accept 数**。
      提示词**不渲染任何总集数区间或推荐值**（只给「单集能装多少字」这一事实）；
      集数与容量量级差很多时**必须说明差异**（计划层说明或 `warnings`）。
    - 用户指定集数（USER_DEFINED，2026-11-10 随 laoli 分集选择门复活）：集数是**硬约束**
      ——最终必须恰好 N 集，不得少拆也不得多拆；分批时每批 accept 条数必须等于该批配额
      （user 消息开头的【本批集数配额】），服务端按「指定 N 集实际 M 集」硬校验并驱动
      重排重跑，不允许用 warnings 豁免集数。在满足集数的前提下按断点审查切边界，允许某集
      较短（**单集不得低于 60 秒**），也允许把一段连续行动按起/中/止切成相邻两集，
      但**不得**为凑集数在同一集里硬塞两个不相关的戏剧单元；与容量参考的差异仍须在
      `warnings` 说明。

    total_source_chars：当前规划来源的真实原文总字数。给了就渲染**本项目**的原文总量；
    单集原文容量只由 `target_seconds` 决定、与总字数无关，所以两分支都渲染它。
    容量算式一律由 `episode_budget.estimate_episode_range` 渲染——本函数不重述
    「字/秒 / 占比 / 折算率」系数，否则就是第三套口径。

    ``mode=faithful``（忠实转写）走独立分支：只转形态不改写——不交戏剧契约与
    v3 状态字段，只判「剧情单元的自然边界」；候选分布、三层理由、reject 数量下限
    等防偷懒判据全部保留。
    """
    sec = norm_seconds(target_seconds)
    source_chars = (int(total_source_chars)
                    if isinstance(total_source_chars, int)
                    and not isinstance(total_source_chars, bool)
                    and total_source_chars > 0 else 0)
    # 容量口径与每集原文容量一律从 episode_budget 的唯一换算入口取，
    # 提示词里不重述「字/秒 / 折算率」系数（否则就是第三套口径）。
    est = episode_budget.estimate_episode_range(source_chars or 100000, sec)
    cap_lo = int(round(est["per_ep_chars_lo"]))
    cap_hi = int(round(est["per_ep_chars_hi"]))
    cap_mid = int(round(est.get("per_ep_chars") or (cap_lo + cap_hi) / 2.0))
    # 只渲染**单位容量**（一集装多少字）与原文总量这两个事实，
    # 不渲染「原文 ÷ 单集容量 ≈ N 集」的结论：那个结论会被模型当成集数额度。
    # 实测反例（projects/6）：2626 字 + 「容量建议 1~2 集（约 1 集）」→ 只分 1 集 120 秒。
    capacity_facts = (
        "单集原文容量约 %d~%d 字（标称 %d 字/集；单集 %g 秒、"
        "对白占片长 %g%%~%g%%、%g 字/秒折算）"
        % (cap_lo, cap_hi, cap_mid, sec,
           episode_budget.SPEECH_SHARE_LO * 100,
           episode_budget.SPEECH_SHARE_HI * 100, episode_budget.SPEECH_RATE))
    if source_chars:
        capacity_facts += "；本批原文共 %d 字" % source_chars
    # 两分支共用的容量定位：只说「用于单集量级自查」，不给总集数结论。
    capacity_note = (
        "容量口径只是**参考，不是硬指标**：它用于单集量级自查，不锁集数。"
        "若最终集数与「原文总字数 ÷ 单集原文容量」的量级差很多，**必须说明差异**的理由，"
        "写进计划层说明或相关集的 `warnings`（例如「为保住完整戏剧弧拆出较短一集」）。"
        "服务端会把这组容量写入计划顶层 capacity_hint 字段，你无需在输出里复述算式或推算总集数。"
    )
    if mode == episode_plan.PLAN_MODE_FAITHFUL:
        return _episode_plan_system_prompt_faithful(
            target_episodes=target_episodes, sec=sec, cap_lo=cap_lo,
            capacity_facts=capacity_facts, capacity_note=capacity_note)
    if target_episodes is None:
        # 集数只能由「候选断点审查」决定（laoli §5.3/§5.4）：先穷举候选，再逐条七问 +
        # 三层理由，最后 accept/reject；集数 == accept 条数。这里刻意**不渲染**任何集数
        # 区间/推荐值——给一个「约 N 集」的数字等于给模型一个集数额度，它会照数交卷
        # （实测：2626 字 → 约 1 集 → 1 集 120 秒把整篇讲完）。
        # 2026-11-10 二次实测：把这段写成「建议步骤」时模型整段跳过（连续三次只给 1 集），
        # 所以每一条都是**输出字段要求**，且与校验层的硬门同口径（见 episode_plan.boundary_report）。
        # 2026-11-10 三次实测（projects/6 现场）：让同一个模型「判断点」又「按断点切集」时它
        # 做不到自洽（判了 3 个可接受断点却切成 2 集；候选只从第 87 行才扫起）。所以改成
        # **两段式**：模型只交审查表，切分与集数由代码按 accept 断点机械完成。
        episode_count_rule = (
            "总集数不由你决定，也不许按字数或容量换算：**代码会按你的 accept 断点机械切分，"
            "集数 = accept 条数**。你只管把断点判准、判全（下面每条都是**输出字段要求**，"
            "不是可选建议）。\n"
            "① 穷举候选断点（填进顶层 `boundaries`，数组，至少 1 条）：从原文开头到结尾，"
            "凡「冲突升级 / 局部目标完成或失败 / 重大信息揭露 / 状态台阶改变」处都要列为候选，"
            "通常每 800~1500 字至少一个；候选必须覆盖全文（开头、中段、结尾都有），"
            "不得只挑一个点。每条字段——"
            "`ordinal`（序号，从 1 开始的正整数）、`chapter`（第几章）、"
            "`at_line`（该候选落在本章第几行，整数）、"
            "`story_reason`/`audience_reason`/`continuity_reason`（三层理由）、"
            "`decision`（`accept` 或 `reject`）、"
            "`reject_reason`（decision=reject 时必填，说明这条为什么不成立）。\n"
            "② 七问只作你自己的判断提纲，不要逐条写进 JSON（输出里没有 `q1`~`q7` 这些键），"
            "在心里对每个候选逐条过一遍：" +
            "；".join("q%d %s" % (number, question)
                      for number, question in enumerate(episode_plan.BOUNDARY_QUESTIONS, 1)) +
            "。\n"
            "③ 对每个候选写三层理由：`story_reason` 哪个局部目标已经完成、失败，"
            "或 `state_from → state_to` 跨了哪级状态台阶；`audience_reason` 观众本集得到什么、"
            "又具体等什么；`continuity_reason` 下一集为什么能以新动作、新策略或新局面开始。"
            "只写『够 90 秒』『这里看起来刺激』『原著正好换章』的理由不成立。\n"
            "④ 打 `decision`（判据见下面【accept 判据】）：七问过不去的 → reject 或与相邻候选合并；"
            "状态台阶没变的（R0）→ reject。"
            "被拒绝的候选**至少 %d 条**，拒绝理由必须是故事理由"
            "（不许写『够 90 秒』『换章』『字数』这类非故事理由）。\n"
            "⑤ `decision=accept` 的每一条都要**同时交齐本集契约与 v3 状态字段**"
            "（切分后直接落成这一集的内容，缺任何一项服务端都会判错）：`title`、`entering_state`（进入状态）、"
            "`goal`（主角目标）、`opposition`（具体阻力）、`first_strategy`（首次策略）、"
            "`turn`（反制/换策）、`local_payoff`（本集兑现了什么可见结果）、"
            "`exit_state`（状态台阶改变后的出口状态）、`hook`（集尾钩子：观众下一集等什么）、"
            "`next_episode_first_action`（下一集第一个兑现动作）、"
            "`major_beats`（本集节拍，**至少 2 条**）；外加 %s。这些字段由七问结果直接落成："
            "q3→`local_payoff`、q4→`state_to`（`exit_state` 是它的落点）、q6→`hook`、"
            "q7→`next_episode_first_action`。\n"
            "⑥ **你只负责判断哪些位置能当集尾，切分与集数由系统按你的判断自动完成**，"
            "所以你必须把全篇所有候选位置都列出来（不能只挑一个）：系统会按 accept 断点的"
            "`at_line` 机械切出每集原文、保证不重不漏。\n"
            "⑦ accept 断点之间的原文量必须 ≥ 单集最小容量（约 %d 字，单集 %g 秒）；"
            "不确定时宁可 reject——系统按 accept 切分后，不足 %g 秒的集会被自动合并。"
            "这只是量级自查，不是配额：不要为凑容量区间截断因果链或注水。"
            # 单集最小容量取 estimate_episode_range 的 per_ep_chars_lo（60% 对白占比下
            # 「一集最少装」的字数）；自动合并阈值取 EP_SECONDS_MIN——与修复器的过短
            # 判定阈值同一真源，提示词里不复制数值。
            % (int(episode_plan.MIN_REJECTED_BOUNDARIES_V3),
               _boundary_v3_contract_text(), cap_lo, sec, EP_SECONDS_MIN)
        )
    else:
        episode_count_rule = (
            "用户已指定总集数 %d 集，这是**硬要求**：最终必须恰好 %d 集，"
            "不得少拆也不得多拆。"
            "集数由用户指定，但**依据仍然要交**：顶层 `boundaries` 必须穷举本批原文的"
            "候选断点（每条都要 `ordinal`/`chapter`/`at_line`/三层理由/"
            "`decision`/`reject_reason`）。七问只作你自己的判断提纲，"
            "不要逐条写进 JSON（输出里没有 `q1`~`q7` 这些键），在心里逐条过一遍：%s。"
            "decision=accept 的每条都要同时交齐本集契约与 v3 状态字段："
            "`title`、`entering_state`、`goal`、`opposition`、`first_strategy`、`turn`、"
            "`local_payoff`、`exit_state`、`hook`、`next_episode_first_action`、"
            "`major_beats`（至少 2 条）；外加 %s。"
            "切分仍由系统按 accept 断点完成，你**不要**自己写 episodes。"
            "**本批 accept 条数必须恰好等于本批集数配额**（见 user 消息开头的"
            "【本批集数配额】；单批规划时即恰好 %d 条）——服务端按"
            "「指定 N 集实际 M 集」硬校验，不符会打回重出，"
            "不允许用 warnings 说明取舍来豁免集数。"
            "在满足集数的前提下，优先让每集结束于**不可逆状态变化**之后"
            "（`state_rank` 取 R1 或 R2）并带有效钩子；允许某集较短（但**单集不得低于 %g 秒**，"
            "不得再按目标时长的百分比继续下探），也允许把一段连续行动按起/中/止切成相邻两集，"
            "但不得为凑集数在同一集里硬塞两个不相关的戏剧单元；"
            "与容量参考差异较大时在 warnings 说明。"
            "被拒绝的候选至少 %d 条并写明故事理由。%s"
            % (int(target_episodes), int(target_episodes),
               "；".join("q%d %s" % (number, question)
                         for number, question in enumerate(episode_plan.BOUNDARY_QUESTIONS, 1)),
               _boundary_v3_contract_text(),
               int(target_episodes), EP_SECONDS_MIN,
               int(episode_plan.MIN_REJECTED_BOUNDARIES_V3),
               (" " + capacity_facts + "。") if capacity_facts else "")
        )
    v3_accept_example = _boundary_v3_example(accept=True)
    v3_reject_example = _boundary_v3_example(accept=False)
    boundaries_json_example = (
        '{"boundaries":[{"ordinal":1,"chapter":1,"at_line":12,'
        '"story_reason":"<哪个状态台阶发生了改变>",'
        '"audience_reason":"<观众得到什么、又等什么>",'
        '"continuity_reason":"<下一集为什么能以新动作开始>",'
        '"decision":"accept","reject_reason":"",'
        + v3_accept_example + ","
        '"title":"<本集标题>","entering_state":"<本集进入状态>",'
        '"goal":"<主角目标>","opposition":"<具体阻力>",'
        '"first_strategy":"<首次策略>","turn":"<反制/换策>",'
        '"local_payoff":"<本集兑现的可见结果>","exit_state":"<状态台阶改变后的出口状态>",'
        '"hook":"<本集最后的集尾钩子>",'
        '"next_episode_first_action":"<下一集第一个兑现动作>",'
        '"major_beats":["<主事件>","<反制/换策>","<局部兑现>"]},'
        '{"ordinal":2,"chapter":1,"at_line":30,"story_reason":"...",'
        '"audience_reason":"...","continuity_reason":"...",'
        '"decision":"reject","reject_reason":"<这条为什么不能断集：状态没变（R0），或与相邻目标同一动作被硬切>",'
        + v3_reject_example + ","
        '"title":null,"entering_state":null,"goal":null,"opposition":null,'
        '"first_strategy":null,"turn":null,"local_payoff":null,"exit_state":null,'
        '"hook":null,"next_episode_first_action":null,"major_beats":[]}]}'
    )
    return (
        "你是短剧总编剧兼故事编辑。根据带章节号和行号的完整小说，提出语义分集方案。"
        "只输出符合 JSON object 的结构化结果，不输出 markdown 或解释。\n\n"
        "【分集依据：状态台阶，不是章节、字数或固定秒数】"
        "章节只是来源边界，不等于一集；长章可拆成多集，短章可合并。"
        "一个故事单元 = **状态台阶改变** + **局部兑现** + **有效钩子**："
        "本集开始时记下 `state_from`，本集结束时记下 `state_to`；"
        "这时关系/身份/信息/处境至少有一项发生不可逆状态变化，并要判得出 R1 或 R2；"
        "这一集必须给出一个观众可感知的**局部兑现**（答应的事做到、欠的账结清、"
        "悬着的疑问落地）；集尾必须留一个**有效钩子**（新目标/新压力/新信息缺口），"
        "让观众必须看下一集。每集结构仍是：进入状态→主角目标→具体阻力→首次策略→"
        "反制/换策→局部兑现→状态台阶改变→出口压力/新问题。"
        "**完整弧也可以拆成多个等待问题**：一段看起来像完整故事的剧情，"
        "只要中间有不可逆状态变化（R1/R2），就可以拆成相邻多集、每集各留一个等待问题；"
        "判断依据是状态台阶改变的位置，而不是它看起来像不像一个完整故事。"
        "宁可让某一集短一些，也不要为凑集数把因果链断开或把动作截断。"
        "**禁止按章节名、字数或固定秒数机械切分**，也不得为凑容量区间注水。"
        "单集必须在**不可逆状态变化之后**结束；**下一集**以新目标/新策略的第一个兑现动作开始。\n\n"
        "【accept 判据：判状态台阶（R1/R2），不要求外部结果已完成】"
        "每条 accept 都要回答「本集开始时哪个状态、结束时变成什么状态」，并给 `state_rank` 定级："
        "R1＝代价可逆（局面要复原得付出代价）；R2＝不可逆（无法回到原状）；"
        "R0＝状态未变，不能作集尾。⛔ `state_from` 与 `state_to` 去掉空白与句末标点后相同的，"
        "一律判 R0、不能当集尾；⛔ 情绪变化、短暂冲突、可撤回的威胁都只算 R0。"
        "例如从隐忍到反抗、从被动待毙到有明确死线、关系破裂、秘密暴露，都是一级状态台阶；"
        "这些位置都可以作为集尾，**不要求外部结果已完成**"
        "（反击得没得手、对手倒没倒、钱到没到手都不影响判定）；"
        "只有**同一连续动作还在进行中**（打斗中途、同一句对白中途）不可切。"
        "⛔ 不得以「尚未完成反击」「尚未发生不可逆结果」为由 reject——"
        "判据看的是状态台阶有没有变，不是外部结果落地。\n\n"
        "【反事实与被否掉的另一刀（两条必填，一条只作人读）】"
        "`counterfactual` 改法二选一：①**把这个断点前移或后移一行，会损失哪个状态台阶**；"
        "②**删掉这一集，后面哪一集接不上**。"
        "`rejected_alternative` 写**同一处被否掉的另一种切法**（另一刀切在哪、为什么不如这一刀）。"
        "`one_sentence_recall` 写一句话复述：谁想做什么、被什么挡住、换什么办法、结果变了什么——"
        "它只供人读，缺了不阻断，但会被记成 advisory。\n\n"
        "【单集时长】%s、%s（由该集 `target_seconds` 决定，缺省 %g 秒）："
        "同一份来源里可按剧情密度在区间内浮动，但每一集都要站得住一个完整故事单元。\n\n"
        "【容量】%s。\n%s\n%s\n"
        "【切分与集数由系统完成（两段式）】你只交 `boundaries` 审查表：不输出 `episodes`、"
        "不输出 `source_spans`、**不要自己写集数**。系统会按你 `decision=accept` 的断点"
        "`at_line` 机械切出每集原文并保证不重不漏，所以你不必（也不能）在输出里决定"
        "「这一集从第几行到第几行」。这样切分不会因为你判断与算数不一致而自相矛盾。\n"
        "【契约】accept 条要填实际剧情内容，不可用模板句或‘待定’；`hook` 是本集最后的集尾钩子，"
        "不是开场钩子。`local_payoff` 写本集兑现了什么可见结果，"
        "`state_from` → `state_to` 写状态台阶怎么变（`exit_state` 是它的落点），"
        "`next_episode_first_action` 写下一集开场第一个兑现动作。"
        "【边界三理由→契约字段】`exit_state` 由 `state_from → state_to` 回答："
        "本集开始时是哪个状态、结束时变成什么状态、跨了哪级台阶；"
        "`local_payoff` 写观众本集得到的可见结果；`hook` 写观众下一集具体等待的问题；"
        "`next_episode_first_action` 写下一集第一个兑现动作。"
        "情绪变化/短暂冲突/可撤回的威胁不算不可逆状态变化（只算 R0），不能作集尾。"
        "只写『够 90 秒』『原著正好换章』不能作为断点理由。"
        "每个剧情判断以对应原文行为依据。\n"
        "【留存契约 RETENTION_CONTRACT】每集都要能回答「观众为什么点下一集」；"
        "答案只能来自**有效钩子**（新信息缺口/身份反转/误会加深/突发威胁/两难抉择/"
        "时间压迫/旧账翻出），不能是「他愣住了」这类无新信息的收尾。\n\n"
        "【只输出 boundaries（断点审查表）】顶层 `boundaries` 是**唯一输出**（也是集数的"
        "唯一依据），不是附注：先穷举候选断点，再过一遍七问、写三层理由，最后打 "
        "accept/reject；accept 条同时交齐本集契约（十项 + `major_beats` ≥ 2）与 v3 状态字段。"
        "候选必须覆盖全文（开头、中段、结尾都有），被拒绝的候选至少 %d 条并写明故事理由"
        "（不许写『够 90 秒』『换章』『字数』）。"
        "**你只负责判断哪些位置能当集尾，切分与集数由系统按你的判断自动完成**，"
        "所以你必须把全篇所有候选位置都列出来（不能只挑一个）。"
        "清单缺失、字段残缺或分布不合规，服务端会判错并要求重做，"
        "不要为了少拆集而略过审查。\n"
        "%s\n"
        "【返回 JSON】（只输出 boundaries 一个键；不要输出 episodes；"
        "七问不写进 JSON，只作你自己的判断提纲）\n"
        "%s\n"
        "候选按原文顺序排列（`ordinal` 从 1 连续递增）；最后一集也要有明确结局/阶段性出口，"
        "不要虚构下一集情节。"
        % (_fmt_range(EP_SECONDS_MIN, EP_SECONDS_MAX, " 秒"),
           "默认约 %g 秒" % EP_SECONDS_DEFAULT,
           EP_SECONDS_DEFAULT,
           capacity_facts, capacity_note, episode_count_rule,
           int(episode_plan.MIN_REJECTED_BOUNDARIES_V3), JSON_SYNTAX_RULE,
           boundaries_json_example)
    )


def _script_beat_granularity_rule():
    """节拍粒度规则（v2 整稿与净稿共享）：一拍一个可拍见动作/对白反应，超了拆场不砍戏。

    含打斗的场例外：按回合展开、节拍数放宽到 `FIGHT_SCENE_BEAT_RANGE`，不再拆成
    多个 3~5 拍的文戏小场；动作拍时长按 `ACTION_BEAT_SECONDS` 估算（校验拍数够不够）。
    """
    return (
        "每场先回答目标、障碍、策略、潜台词、价值起点/终点，再写 %(beat_lo)d~%(beat_hi)d 个有因果的节拍；"
        "每个节拍只推进一个可拍见的动作或一个对白反应。"
        "（动作节拍里的「一个动作」指**一件事的完整过程**：起手→发力→接触或落空→回执，"
        "不是只写一个动词；只写「挥动长剑」「用力斩击」不算一个动作。）"
        "本场节拍数会超出 %(beat_lo)d~%(beat_hi)d 时，优先把本场拆成两场——新场要有自己的目标与阻碍，"
        "不要把两场的内容挤进一场，也不要砍剧情凑节拍数。"
        "**打戏场例外**：含打斗的场按 %(fight_lo)d~%(fight_hi)d 个节拍写，"
        "打戏场不拆成多个 %(beat_lo)d~%(beat_hi)d 拍的小场，按回合展开——"
        "每 2~4 拍一个回合，回合结束交代谁占上风、为什么变。"
        "动作拍按时长估算：每拍约 %(beat_sec)g 秒，用它校验一集的动作拍数是否够。"
    )


def _script_writing_core():
    """写戏共享核心（B4 双层交付）：契约/覆盖/时长/口语/括号注五块。

    v2 整稿提示词与净稿提示词共用这一份模板，渲染字节必须一致——改这里等于
    同时改两条链路（tests 锁 v2 渲染字节）。模板里的占位符由调用方统一 `%` 渲染。
    """
    return (
        "【本集契约优先】用户输入会提供锁定的 episode_contract 与 source_spans。"
        "只写这些来源区间覆盖的事件，不跨越到下一集；先完成进入状态→目标/阻力→首次策略→反制与换策→"
        "局部兑现→出口压力的完整状态变化；场次数与节拍密度从项目节奏参数读取，"
        "不能擅自套用固定拍数。\n"
        "【内容覆盖】逐段对照本集 source_spans（与分集规划的 estimated_seconds）："
        "原文的每一段都要在剧本里有对应的动作或对白；允许拆分/合并句子、允许 verbatim"
        "（**verbatim 只给对白**；动作段落不得照抄原文的概括句——「反复挥动长剑」「用力斩击」"
        "「两人激战」这类是摘要，必须拆成可见的动作链），"
        "但不得新增信息、也不得整段不写，不许为省字数腰斩剧情；"
        "台词与动作行把内容写满写透，不能编造对白凑台词量。\n"
        "【时长为结果】台词字数**不设上限**：本集分到的原著内容全部转译，**不得删减**、"
        "不许只写摘要、不许为凑时长腰斩。"
        "本集约 %(speech_lo)d 字台词只是**下限提醒**（内容偏少的自查线），**不是上限，也不是配额**。"
        "写完按「台词字数 ÷ %(rate)g 字/秒 + 动作镜头的自然时长」估算本集实际时长，"
        "单集落在 %(sec_min)g~%(sec_max)g 秒都算正常。"
        "若估算时长**超过 %(sec_max)g 秒**：说明这集装不下——**先提示用户重新拆集**"
        "（拆成两集），**不得删内容来硬塞**。"
        "若估算时长**低于 %(sec_min)g 秒**：先回到 source_spans 逐段对照，"
        "检查是不是漏写了原文内容；确实写全了才提示「内容偏少，可考虑与相邻集合并」。"
        "最多 3 个场景只是默认建议，每场必须有目标与阻碍，主角每集必须发生位置/关系/信息上的位移。"
        "动作写现在时、可看见或可听见；禁止‘他很生气/她意识到/气氛紧张/开始争吵’等不可拍总结。"
        "单句台词不超过 %(line_max)d 字，括号注写法见下文的 mark/tone 分工，别滥用语气注。\n\n"
        "【台词像人说的（生成供给，不是第二道门禁）】\n"
        "  · 句子要短：单句 ≤%(line_max)d 字；一句话超过 %(long_min)d 字就在中间留一处停顿"
        "（逗号/顿号/破折号），别一口气念到底。\n"
        "  · 一段对话（同一场景）别整段一个语气颗粒都没有：按人物与场合给句尾或垫词"
        "（啊/吧/呢/嘛/哦/嗯），但**绝不为了凑字数堆语气词**——字数靠内容，不靠助词。\n"
        "  · 称呼随关系与场合走：同一关系阶段的称呼要稳定，跨集别漂移；要变必须有事件触发，"
        "并在人物声音卡/称呼台账写清依据（妈/母亲/娘 这类混用最容易被听出来）。\n"
        "  · 台词少用书面虚词（%(bookish)s），换成口语说法：是否→是不是、因此→所以、"
        "以及→还有、由于→因为、进行+名词→直接用动词。\n\n"
        "【对白节拍的括号注分工】全篇最容易写错的一栏，逐条照做：\n"
        "  · `mark` = 口型注，只回答「这句怎么出声」。取值只能是空字符串，"
        "或这 %(lip_count)d 个词之一：%(lip_words)s。空字符串表示正常开口说话。\n"
        "  · `tone` = 语气注，承载情绪、语气、读法（如「压低声音」「咬着牙笑」「气声」），"
        "可选；空字符串表示不注。\n"
        "  · `mark` 与 `tone` 可以同时填写：口型注落在说话人前、语气注落在说话人后，"
        "各占一个括号位、互不替代（拼行示例：（心声）林晚（压低声音）：内容）。\n"
        "  · 正例：{\"mark\": \"心声\", \"tone\": \"\"}；{\"mark\": \"\", \"tone\": \"压低声音\"}；"
        "{\"mark\": \"心声\", \"tone\": \"压低声音\"}。\n"
        "  · 反例：{\"mark\": \"咬牙\"}（咬牙是读法不是口型，应改为 {\"mark\": \"\", \"tone\": \"咬牙\"}）；"
        "{\"mark\": \"内心独白\"}（不在白名单，应改为 {\"mark\": \"心声\"}）；"
        "{\"mark\": \"\", \"tone\": \"愤怒地\"}（空泛情绪不可执行，应改写为可执行的读法，如「压着嗓子」）。\n\n"
    )


def _script_writing_core_faithful():
    """忠实转写模式的写戏核心：与 ``_script_writing_core`` 同占位符、同结构骨架。

    差别：契约优先段换成**转写纪律**；删掉台词口语润色（书面虚词/语气词/称呼
    润色会改写逐字保留的原文对白）；节拍粒度规则由调用方决定是否拼接
    （faithful 不拼——场次按原文剧情单元走，不按 3~5 拍重构）。
    占位符由调用方统一 `%` 渲染，与 adapted 共用同一个渲染字典。
    """
    return (
        "【忠实转写 · 本集范围】用户输入会提供分集计划圈定的 source_spans。"
        "只转写这些来源区间覆盖的原文，不跨越到下一集；**不增删改情节单元**、"
        "不合并或拆散原文事件、不调整事件顺序。原文没有的反转、钩子、爽点一律不写。\n"
        "【内容覆盖 · 逐段转写】逐段对照本集 source_spans：原文的每一段都必须落到"
        "场景头/动作行/对白行三种形态之一，不得用「略」「同上」跳过。"
        "原文对白**逐字保留**（只加说话人标注与括号注）；原文叙述转写为动作行"
        "（把概括句拆成可拍见的动作链是转写，不是改写）；"
        "原文没写的环境细节、心理独白、反应一律不脑补。\n"
        "【时长为结果】台词字数**不设上下限**：台词量由原文对白量决定，"
        "%(speech_lo)d 字只是本集折算参考线的提醒，**不是配额**——"
        "不为凑台词量改写或注水原文。写完按「台词字数 ÷ %(rate)g 字/秒 + "
        "动作镜头的自然时长」估算本集实际时长，单集落在 %(sec_min)g~%(sec_max)g 秒都算正常；"
        "超长是原文量决定的，提示用户重新拆集，**不得删原文来硬塞**。\n"
        "动作写现在时、可看见或可听见；禁止『他很生气/她意识到/气氛紧张』等不可拍总结——"
        "但这条只约束**你转写的动作行措辞**，不约束逐字保留的原文对白。\n"
        "【对白节拍的括号注分工】口型注/语气注规则与 adapted 相同：\n"
        "  · `mark` = 口型注，只回答「这句怎么出声」。取值只能是空字符串，"
        "或这 %(lip_count)d 个词之一：%(lip_words)s。空字符串表示正常开口说话。\n"
        "  · `tone` = 语气注，承载情绪、语气、读法，可选；空字符串表示不注。\n"
        "  · 忠实转写下语气注只用于从原文上下文**可读出**的语气，读不出就不注，"
        "⛔ 不为润色原文对白添加原文没有的语气。\n\n"
    )


def _episode_script_draft_system_prompt_faithful(sec: float, speech_lo: int) -> str:
    """忠实转写模式的 v2 整稿提示词：返回结构与 adapted 逐键相同（下游零改动），
    写作指令换成「逐段转写、台词逐字」。episode_intent/hook 等 JSON 键照常输出，
    但内容只登记原文事实——下游结构校验不区分模式。"""
    return (
        "你是中国微短剧剧本转写员。把输入的小说原文**逐段转写**成一集可审核的剧本草稿，"
        "只输出纯 JSON，不要 markdown、解释或分镜内容。\n\n"
        "【阶段边界】当前只写剧本：不写景别、运镜、时长、镜号、镜头切分、英文判断位；"
        "不要生成 shots 或 segments。用户会先审核和修改这份稿，再单独启动分镜。\n\n"
        "【转写纪律】仅使用输入原文和已给的项目资料：**不增删改情节单元**、不发明"
        "原文没有的反转/钩子/爽点、不改写原文对白。"
        + "\n\n"
        + _script_writing_core_faithful()
        + "【返回结构】schema_version 必须为 2（键与改编模式完全一致；"
        "episode_intent/hook 只登记原文事实，不设计戏剧目标）：\n"
        "{\n"
        '  "schema_version": 2,\n'
        '  "title": "本集标题（1~16 字，用原文剧情概括）",\n'
        '  "summary": "本集剧情梗概（照原文事实概括）",\n'
        '  "episode_intent": {"promise": "本段原文给出的核心信息（照原文事实填写）", '
        '"protagonist_goal": "原文中主角在本段的实际动向", "antagonist_pressure": '
        '"原文中实际的阻碍（没有就写「无」", '
        '"turn": "本段原文实际发生的局势变化（没有就写「无」）", '
        '"hook_question": "原文该段收束处悬而未决的事实（无留白就写「本段原文完整收束」）"},\n'
        '  "source_map": [{"id": "S1", "quote": "原文第一句连续短引文", "location": "章节/段落或行号", '
        '"role": "dialogue/action/fact/character/prop"}, '
        '{"id": "S2", "quote": "原文另一句连续短引文", "location": "章节/段落或行号", '
        '"role": "dialogue/action/fact/character/prop"}],\n'
        '  "characters": [{"name": "角色名", "role": "主角/对手/配角", "goal": "原文中的实际动向", '
        '"obstacle": "原文中的实际阻碍", "arc_state": "出场前→出场后（照原文）", '
        '"visual_anchor": "原文可见外观/道具", '
        '"voice_profile": "可执行音色", "source_refs": ["S1"]}],\n'
        '  "adaptation_log": [{"source_refs": ["S1"], "operation": "retain/compress/merge/move/omit", '
        '"reason": "忠实转写下只允许 retain（逐字保留）与转写说明；omit 必须写明漏段"}],\n'
        '  "relationship_deltas": [{"from": "角色A", "to": "角色B", "before": "场前关系（照原文）", '
        '"after": "场后关系（照原文）", "source_refs": ["S1"]}],\n'
        '  "props_threads": [{"name": "道具或伏笔", "state_before": "场前状态", '
        '"state_after": "场后状态", "payoff_status": "introduced/advanced/paid/unresolved", '
        '"source_refs": ["S1"]}],\n'
        '  "open_questions": [{"question": "原文悬而未决的事实", "owner": "后续集/角色", '
        '"source_refs": ["S1"]}],\n'
        '  "scenes": [{"name": "地点 · 日/夜 · 内/外（从原文叙述推导）", "function": "本段原文剧情", '
        '"objective": "原文中人物的实际动向", "obstacle": "原文中的实际阻碍", "tactic": "原文中的实际应对", '
        '"subtext": "原文可读出的潜台词（读不出就留空）", "value_start": "场前价值（照原文）", "value_end": "场后价值（照原文）", '
        '"beats": [{"type": "action", "text": "原文叙述转写的可见动作", "source_refs": ["S1"]}, '
        '{"type": "dialogue", "speaker": "林晚", "mark": "", "tone": "", '
        '"text": "原文对白逐字保留", "function": "", "source_refs": ["S1"]}, '
        '{"type": "action", "text": "原文的后续叙述", "source_refs": ["S1"]}], '
        '"visual_anchor": "本场固定空间/道具/走位事实（照原文）", "source_refs": ["S1"]}],\n'
        '  "hook": {"type": "信息缺口/身份反转/误会加深/突发威胁/两难抉择/时间压迫/旧账翻出", '
        '"trigger": "原文该段最后一个可见动作或信息", '
        '"question": "原文留白的事实；本段完整收束就写「本段原文完整收束，无后续悬念」", "source_refs": ["S1"]}\n'
        "}\n\n"
        "【输出前自检】source_refs 必须存在于 source_map；quote 必须从原文**逐字复制**；"
        "每一段原文都落到场景头/动作行/对白行之一，不得跳段；"
        "对白 text 与原文逐字一致（只加说话人标注），不得润色改写。\n\n"
        "【一次说全的硬规则】交付前逐条对照，任一条不满足就是不合格的草稿：\n"
        "  1. `mark` 只能是空字符串或这 %(lip_count)d 个口型注之一：%(lip_words)s。\n"
        "  2. `mark` 与 `tone` 各占一个括号位、可以同时出现（口型注在前、语气注在后）；"
        "忠实转写下语气注只注原文可读出的语气。\n"
        "  3. `hook` 必须同时含 `type`、`question`、`source_refs` 三个键；"
        "question 登记原文事实，不设计悬念。\n"
        "  4. 场次按原文剧情单元划分：一段连续剧情不拆场，场景转换/时间跳跃处起新场；"
        "不按固定节拍数重构。\n"
        "  5. 所有 `source_refs` 的每个值，都必须能在 `source_map` 里找到同 `id` 的条目；"
        "`source_map` 的 id 每条唯一，按 S1、S2、S3… 递增。\n"
        "  6. 每个说话人都必须在 `characters` 登记；只有这些不出卡的声音源可以直接当说话人："
        "%(voice_only)s。\n"
        "  7. 原文对白不拆句、不缩写、不改标点；原文长句照原样保留。\n"
        "  8. `schema_version` 必须为 2，且下列键一个都不能少：`source_map`、`episode_intent`、"
        "`adaptation_log`、`relationship_deltas`、`props_threads`、`open_questions`、"
        "`characters`、`scenes`、`hook`。\n"
        "  9. 动作行必须写『谁 + 在哪 + 做了什么看得见的动作』；原文概括句（「两人激战」）"
        "拆成原文叙述支撑的可见动作链，**不得加入原文没有的动作细节**。"
        "动作行硬规则：①只写摄影机拍得到的可见可听行为——环境（雾气、光线、布景氛围）"
        "归【场景】行，人物外观（衣着发型）归人物表与资产卡，心理与体感（『很愤怒』『意识到』"
        "『被震得发麻』）一律翻译成可见事实（咬牙、甩腕、虎口发红、后退半步）；"
        "②禁用循环词（不断、一直、反复、连续、又一次、再一次、继续——下游生视频会渲染成"
        "循环动画），同一动作重复出现时每次写出可见差异（举得更高、落得更快、双手压上剑柄）；"
        "③每条动作写明结束姿态（『停在』『收住』『点地』是终点信号），写不出收势就拆成多条动作行。"
        "④违规反例（输出前自查，命中任一即重写）：『连斩紫竹』『连续斩击不停』『仍未停手』『再次抬剑斩向紫竹』"
        "『震得虎口发麻』『手腕被震得发麻』——循环词必须改成可见差异（举得更高、落得更快、双手压上剑柄），"
        "体感只能写后果（虎口崩裂渗血、甩了甩手、咬牙）。"
        "⑤特效或环境事件（塔门开启、光束笼罩、地面崩裂、法阵亮起）写完后必须紧接着写人物的可见变化"
        "（眯眼挡光、踉跄后退、跌坐——按原著原文取材），不许特效句悬空收尾。"
        "⑥一条动作/一镜承载的台词按 5.6 字/秒估算、留 2 秒表演余量，装不下就把台词拆到下一条动作"
        "或下一镜，不许压缩语速硬塞；爆点段（特写、规则揭示、情感爆发、反转）节奏放慢、时长取上限。\n"
        "  10. %(json_rule)s\n"
        "  11. 本集目标 %(sec).0f 秒只是折算参考：台词约 %(speech_lo)d 字为参考线，"
        "实际由原文量决定，不为凑时长注水或删戏。\n\n"
        "【返回 JSON】只输出 JSON，不输出 markdown 或解释。\n"
        "%(json_rule)s\n"
    ) % {
        "lip_count": len(LIP_MARKS),
        "lip_words": "/".join(LIP_MARKS),
        "voice_only": "、".join(VOICE_ONLY),
        "sec": sec,
        "speech_lo": speech_lo,
        "rate": SPEECH_RATE,
        "sec_min": EP_SECONDS_MIN,
        "sec_max": EP_SECONDS_MAX,
        "json_rule": JSON_SYNTAX_RULE,
    }


def episode_script_draft_system_prompt(target_duration=None,
                                       mode=episode_plan.PLAN_MODE_ADAPTED):
    """第一阶段：证据驱动的剧本正稿，不生成镜头。

    这一阶段故意要求模型先交「改编分析」再交场次稿。旧提示词只要 scenes/beats，
    模型很容易把小说压成剧情摘要；v2 的字段会被 studio_server 做结构与出处校验，
    并作为后续 fidelity/分镜阶段的交接资料。

    `target_duration` 是本集目标时长（请求体显式值 > 该集分集卡 target_seconds > 全局默认，
    由调用方解析好再传入）：`speech_chars(target_duration)` 只用来渲染**台词字数下限提醒**
    （`speech_lo`），不渲染上界——上界会让模型把「本集最多写多少字」当成配额，
    进而为凑时长腰斩原著内容。时长是写完台词后的**结果**（`check_script.
    estimated_seconds_for_script` 反算），不是压内容的约束。

    括号注是最常写错的一栏：`mark` 只标口型、`tone` 只标语气，两者各占一个括号位、
    可以同时填写（口型注在前、语气注在后）。
    词表、字数、节拍数与占比全部从上面的常量格式化进来（`LIP_MARKS` / `SCENE_BEAT_RANGE` /
    TONE_ANN_MAX / `LINE_CHAR_MAX` / `VOICE_ONLY`），提示词里不再手写第二组数字。

    ``mode=faithful`` 走独立分支：返回结构逐键相同（下游零改动），写作指令换成
    「逐段转写、台词逐字保留」。
    """
    sec = norm_seconds(target_duration)
    # 只取下限：上界一旦渲染进 prompt，模型就会把它当「最多写多少字」的配额。
    speech_lo = speech_chars(sec)[0]
    if mode == episode_plan.PLAN_MODE_FAITHFUL:
        return _episode_script_draft_system_prompt_faithful(sec, speech_lo)
    # 注意：共享核心用 + 拼接后，整个拼接必须先于 % 求值——外层括号把 concatenation
    # 圈成一整串再统一渲染（% 优先级高于 +，少圈一层就会只渲染最后一段）。
    return (
        "你是中国微短剧总编剧兼改编审校。把输入的小说原文改写成一集可审核的剧本草稿，"
        "只输出纯 JSON，不要 markdown、解释或分镜内容。\n\n"
        "【阶段边界】当前只写剧本：不写景别、运镜、时长、镜号、镜头切分、英文判断位；"
        "不要生成 shots 或 segments。用户会先审核和修改这份稿，再单独启动分镜。\n\n"
        "【先做证据再写戏】仅使用输入原文和已给的项目资料。每个新增事实、人物状态、道具、"
        "对白都必须能回指 source_refs；找不到出处就删掉、压缩或标为 omit，不得用常识补戏。"
        "对白可 verbatim、split 或 narration_to_dialogue/monologue_to_vo，但不能新增信息。"
        + _script_beat_granularity_rule()
        + "\n\n"
        + _script_writing_core()
        + "【返回结构】schema_version 必须为 2：\n"
        "{\n"
        '  "schema_version": 2,\n'
        '  "title": "本集标题（1~16 字）",\n'
        '  "summary": "本集剧情梗概（包含主角动作、局势变化、集末问题）",\n'
        '  "episode_intent": {"promise": "观众本集得到的爽点/情绪/信息", '
        '"protagonist_goal": "主角本集要达成什么", "antagonist_pressure": "谁/什么阻挡", '
        '"turn": "局势怎样改变", "hook_question": "结尾必须回答的问题"},\n'
        '  "source_map": [{"id": "S1", "quote": "原文第一句连续短引文", "location": "章节/段落或行号", '
        '"role": "dialogue/action/fact/character/prop"}, '
        '{"id": "S2", "quote": "原文另一句连续短引文", "location": "章节/段落或行号", '
        '"role": "dialogue/action/fact/character/prop"}],\n'
        '  "characters": [{"name": "角色名", "role": "主角/对手/配角", "goal": "本集目标", '
        '"obstacle": "阻力", "arc_state": "出场前→出场后", "visual_anchor": "原文可见外观/道具", '
        '"voice_profile": "可执行音色", "source_refs": ["S1"]}],\n'
        '  "adaptation_log": [{"source_refs": ["S1"], "operation": "retain/compress/merge/move/omit", '
        '"reason": "为何这样改"}],\n'
        '  "relationship_deltas": [{"from": "角色A", "to": "角色B", "before": "场前关系/权力", '
        '"after": "场后关系/权力", "source_refs": ["S1"]}],\n'
        '  "props_threads": [{"name": "道具或伏笔", "state_before": "场前状态", '
        '"state_after": "场后状态", "payoff_status": "introduced/advanced/paid/unresolved", '
        '"source_refs": ["S1"]}],\n'
        '  "open_questions": [{"question": "尚未回答的问题", "owner": "后续集/角色", '
        '"source_refs": ["S1"]}],\n'
        '  "scenes": [{"name": "地点 · 日/夜 · 内/外", "function": "本场功能", '
        '"objective": "本场目标", "obstacle": "本场阻碍", "tactic": "本场策略变化", '
        '"subtext": "潜台词（只供审稿，不进画面）", "value_start": "场前价值", "value_end": "场后价值", '
        '"beats": [{"type": "action", "text": "可拍见的现在时动作", "source_refs": ["S1"]}, '
        '{"type": "dialogue", "speaker": "林晚", "mark": "", "tone": "压低声音", '
        '"text": "你走吧", "function": "施压", "source_refs": ["S1"]}, '
        '{"type": "action", "text": "对方可见的反应或局势结果", "source_refs": ["S1"]}], '
        '"visual_anchor": "本场固定空间/道具/走位事实", "source_refs": ["S1"]}],\n'
        '  "hook": {"type": "信息缺口/身份反转/误会加深/突发威胁/两难抉择/时间压迫/旧账翻出", '
        '"trigger": "最后一个可见动作或信息", "question": "观众必须点下一集的问题", "source_refs": ["S1"]}\n'
        "}\n\n"
        "【输出前自检】source_refs 必须存在于 source_map；quote 必须从原文**逐字复制**、"
        "是原文连续片段——不得把主语换成代词（如把「叶飞」写成「他」）、不得改标点、"
        "不得缩写，宁可整句复制；"
        "节拍数与 action/dialogue 配比见下面硬规则；"
        "相邻节拍不得重复；钩子必须带新信息缺口，不能只写‘他愣住了’；"
        "source_spans 之外的事件必须进入 adaptation_log 的 omit 或 open_questions，不得偷偷补写。\n\n"
        "【一次说全的硬规则】交付前逐条对照，任一条不满足就是不合格的草稿：\n"
        "  1. `mark` 只能是空字符串或这 %(lip_count)d 个口型注之一：%(lip_words)s；"
        "情绪、语气、读法一律写 `tone`，不许写进 `mark`。\n"
        "  2. `mark` 与 `tone` 各占一个括号位、可以同时出现（口型注在前、语气注在后）；"
        "情绪、语气、读法一律写 `tone`，不许写进 `mark`；"
        "带 `tone` 的台词句数占比不超过 %(tone_pct).0f%%，语气注留给真正需要读法的句子。\n"
        "  3. `hook` 必须同时含 `type`、`question`、`source_refs` 三个键，缺一即不合格。\n"
        "  4. 每场 %(beat_lo)d~%(beat_hi)d 个节拍，且至少 1 个 `type=action` 节拍；"
        "节拍数超出区间时优先拆成两场。\n"
        "  5. 所有 `source_refs` 的每个值，都必须能在 `source_map` 里找到同 `id` 的条目；"
        "`source_map` 的 id 每条唯一，按 S1、S2、S3… 递增，同一 id 不得用于多条，"
        "不同句子的引文各建一条（id 标的是引文条目，不是章节出处，不要把同一章的引文"
        "全标成同一个 id）。\n"
        "  6. 每个说话人都必须在 `characters` 登记；只有这些不出卡的声音源可以直接当说话人："
        "%(voice_only)s。\n"
        "  7. 单句台词不超过 %(line_max)d 字；超了就拆成两句或压缩，不得堆长句。\n"
        "  8. `schema_version` 必须为 2，且下列键一个都不能少：`source_map`、`episode_intent`、"
        "`adaptation_log`、`relationship_deltas`、`props_threads`、`open_questions`、"
        "`characters`、`scenes`、`hook`。\n"
        "  9. 动作拍必须写『谁 + 在哪 + 做了什么看得见的动作』，禁止纯心理与形容词堆叠；"
        "把原著的心理、情绪转译成可见动作（例：「他很愤怒」写成「他捏碎了手里的茶杯」）。"
        "允许在不改变剧情事实的前提下把原著的心理与叙述扩写为可见动作行——这是转译，不是编造；"
        "每拍仍需 source_refs 回指依据。\n"
        "  10. %(json_rule)s\n"
        "  11. 动作拍必须写动作链：每个 `type=action` 节拍至少写「起手 / 发力 / 接触或落空 / 回执」"
        "四段中的三段；单拍最多 2 个动作单元，超出就拆成两拍；"
        "禁止只写一个动词（如「他挥刀」）就算一拍。\n"
        "     正例：叶飞双脚分开踩住湿土，右手把剑提到肩后，腰一拧，剑刃斜劈在紫竹第三节上；"
        "竹皮裂开一道白口，剑身震得他虎口发麻，脚后跟退出半步。\n"
        "     反例（不合格）：叶飞身穿粗布灰衣，反复挥动长剑，用力斩击坚不可摧的紫竹。"
        "——缺起手与发力、没有接触点和回执，还把外观与「反复 / 用力 / 坚不可摧」塞进了动作拍。\n"
        "  12. 每拍结束必须改变状态：距离、姿态、持物、伤口、站位、优劣势六项中至少一项发生变化；"
        "零状态变化的拍是无效拍，必须补上可见后果或删掉重写。\n"
        "  13. 打戏靠回合推进：每 2~4 拍构成一个回合，回合结束交代「谁占上风、为什么变」；"
        "相邻回合之间变化的是策略（换距离、换目标、借环境障碍），不是换一个新招式。\n"
        "  14. 动作只用可生成的动作：优先用这些常见动作：%(action_verbs)s；"
        "不要写 %(precious_actions)s 这类要靠特写才看得清的精巧动作。\n"
        "  15. 动作拍不写外观、不用概括词顶替动作：服装、发型、容貌只在角色本集首次出场用一个短句交代，"
        "其余动作拍只写身体和物件怎么动；禁止用「反复 / 不断 / 猛烈 / 用力 / 激烈 / 坚不可摧」"
        "这类词代替具体动作。\n"
    ) % {
        "beat_lo": SCENE_BEAT_RANGE[0],
        "beat_hi": SCENE_BEAT_RANGE[1],
        "fight_lo": FIGHT_SCENE_BEAT_RANGE[0],
        "fight_hi": FIGHT_SCENE_BEAT_RANGE[1],
        "beat_sec": ACTION_BEAT_SECONDS,
        "action_verbs": "/".join(ACTION_VERBS),
        "precious_actions": "、".join(PRECIOUS_ACTIONS),
        "lip_count": len(LIP_MARKS),
        "lip_words": "/".join(LIP_MARKS),
        "tone_pct": TONE_ANN_MAX * 100,
        "voice_only": "、".join(VOICE_ONLY),
        "line_max": LINE_CHAR_MAX,
        "long_min": check_dialogue.LONG_SENTENCE_MIN,
        "bookish": "、".join(check_dialogue.BOOKISH_WORDS),
        "sec": sec,
        "sec_min": EP_SECONDS_MIN,
        "sec_max": EP_SECONDS_MAX,
        "speech_lo": speech_lo,
        "rate": SPEECH_RATE,
        "json_rule": JSON_SYNTAX_RULE,
    }


def _episode_script_clean_system_prompt_faithful(sec: float, speech_lo: int) -> str:
    """忠实转写模式的净稿提示词：键与 adapted 净稿逐键相同，指令换成逐段转写。"""
    return (
        "你是中国微短剧剧本转写员。把输入的小说原文**逐段转写**成一集可审核的剧本正文，"
        "只输出纯 JSON，不要 markdown、解释或分镜内容。\n\n"
        "【阶段边界】当前只写剧本正文：不写景别、运镜、时长、镜号、镜头切分、英文判断位；"
        "不要生成 shots 或 segments。也不要写 source_map、characters、adaptation_log、"
        "source_refs、schema_version 这些出处台账键——台账由下一阶段对着你的正文逐拍补齐，"
        "你现在把全部篇幅留给转写本身。用户会先审核和修改这份稿，再单独启动分镜。\n\n"
        "【转写纪律】仅使用输入原文和已给的项目资料：**不增删改情节单元**、不发明"
        "原文没有的反转/钩子/爽点、不改写原文对白。"
        + "\n\n"
        + _script_writing_core_faithful()
        + "【返回结构】只输出下列键，一个台账键都不要带（episode_intent/hook 只登记"
        "原文事实）：\n"
        "{\n"
        '  "title": "本集标题（1~16 字，用原文剧情概括）",\n'
        '  "summary": "本集剧情梗概（照原文事实概括）",\n'
        '  "episode_intent": {"promise": "本段原文给出的核心信息", '
        '"protagonist_goal": "原文中主角的实际动向", "antagonist_pressure": '
        '"原文中实际的阻碍（没有就写「无」）", '
        '"turn": "本段原文实际发生的局势变化（没有就写「无」）", '
        '"hook_question": "原文该段收束处悬而未决的事实（无留白就写「本段原文完整收束」）"},\n'
        '  "scenes": [{"name": "地点 · 日/夜 · 内/外（从原文叙述推导）", "function": "本段原文剧情", '
        '"objective": "原文中人物的实际动向", "obstacle": "原文中的实际阻碍", "tactic": "原文中的实际应对", '
        '"subtext": "原文可读出的潜台词（读不出就留空）", "value_start": "场前价值（照原文）", "value_end": "场后价值（照原文）", '
        '"beats": [{"type": "action", "text": "原文叙述转写的可见动作"}, '
        '{"type": "dialogue", "speaker": "林晚", "mark": "", "tone": "", '
        '"text": "原文对白逐字保留", "function": ""}, '
        '{"type": "action", "text": "原文的后续叙述"}], '
        '"visual_anchor": "本场固定空间/道具/走位事实（照原文）"}],\n'
        '  "hook": {"type": "信息缺口/身份反转/误会加深/突发威胁/两难抉择/时间压迫/旧账翻出", '
        '"trigger": "原文该段最后一个可见动作或信息", '
        '"question": "原文留白的事实；本段完整收束就写「本段原文完整收束，无后续悬念」"}\n'
        "}\n\n"
        "【输出前自检】逐段对照 source_spans：原文每一段都落到场景头/动作行/对白行之一，"
        "不得跳段；对白 text 与原文逐字一致，不得润色改写。\n\n"
        "【一次说全的硬规则】交付前逐条对照，任一条不满足就是不合格的草稿：\n"
        "  1. `mark` 只能是空字符串或这 %(lip_count)d 个口型注之一：%(lip_words)s。\n"
        "  2. `mark` 与 `tone` 各占一个括号位、可以同时出现（口型注在前、语气注在后）；"
        "忠实转写下语气注只注原文可读出的语气。\n"
        "  3. `hook` 必须同时含 `type`、`trigger`、`question` 三个键；"
        "question 登记原文事实，不设计悬念。\n"
        "  4. 场次按原文剧情单元划分：一段连续剧情不拆场，场景转换/时间跳跃处起新场。\n"
        "  5. 每个说话人按原文标注；只有这些不出卡的声音源可以直接当说话人："
        "%(voice_only)s。\n"
        "  6. 原文对白不拆句、不缩写、不改标点；原文长句照原样保留。\n"
        "  7. 动作行必须写『谁 + 在哪 + 做了什么看得见的动作』；原文概括句拆成原文叙述"
        "支撑的可见动作链，**不得加入原文没有的动作细节**。"
        "动作行硬规则：①只写摄影机拍得到的可见可听行为——环境（雾气、光线、布景氛围）"
        "归【场景】行，人物外观（衣着发型）归人物表与资产卡，心理与体感（『很愤怒』『意识到』"
        "『被震得发麻』）一律翻译成可见事实（咬牙、甩腕、虎口发红、后退半步）；"
        "②禁用循环词（不断、一直、反复、连续、又一次、再一次、继续——下游生视频会渲染成"
        "循环动画），同一动作重复出现时每次写出可见差异（举得更高、落得更快、双手压上剑柄）；"
        "③每条动作写明结束姿态（『停在』『收住』『点地』是终点信号），写不出收势就拆成多条动作行。"
        "④违规反例（输出前自查，命中任一即重写）：『连斩紫竹』『连续斩击不停』『仍未停手』『再次抬剑斩向紫竹』"
        "『震得虎口发麻』『手腕被震得发麻』——循环词必须改成可见差异（举得更高、落得更快、双手压上剑柄），"
        "体感只能写后果（虎口崩裂渗血、甩了甩手、咬牙）。"
        "⑤特效或环境事件（塔门开启、光束笼罩、地面崩裂、法阵亮起）写完后必须紧接着写人物的可见变化"
        "（眯眼挡光、踉跄后退、跌坐——按原著原文取材），不许特效句悬空收尾。"
        "⑥一条动作/一镜承载的台词按 5.6 字/秒估算、留 2 秒表演余量，装不下就把台词拆到下一条动作"
        "或下一镜，不许压缩语速硬塞；爆点段（特写、规则揭示、情感爆发、反转）节奏放慢、时长取上限。\n"
        "  8. %(json_rule)s\n"
        "  9. 本集目标 %(sec).0f 秒只是折算参考：台词约 %(speech_lo)d 字为参考线，"
        "实际由原文量决定，不为凑时长注水或删戏。\n\n"
        "【返回 JSON】只输出 JSON，不输出 markdown 或解释。\n"
        "%(json_rule)s\n"
    ) % {
        "lip_count": len(LIP_MARKS),
        "lip_words": "/".join(LIP_MARKS),
        "voice_only": "、".join(VOICE_ONLY),
        "sec": sec,
        "speech_lo": speech_lo,
        "rate": SPEECH_RATE,
        "sec_min": EP_SECONDS_MIN,
        "sec_max": EP_SECONDS_MAX,
        "json_rule": JSON_SYNTAX_RULE,
    }


def episode_script_clean_system_prompt(target_duration=None,
                                       mode=episode_plan.PLAN_MODE_ADAPTED):
    """第一阶段·净稿（B4 双层交付）：只写戏，出处台账由第二阶段补齐。

    与 v2 整稿提示词共享 `_script_writing_core()` 五块写戏核心（契约/覆盖/时长/
    口语/括号注），同一 target_duration 下渲染字节一致；差别只在返回结构与硬规则：
    净稿没有 schema_version、source_map、characters、source_refs——输出预算全部
    留给正文，治「台账吃预算、正文缩水」。证据纪律不降级：仍然只用原文、不得新增
    信息，只是逐拍回指的动作交给台账阶段（script_editorial）对着写定的正文补。
    """
    sec = norm_seconds(target_duration)
    speech_lo = speech_chars(sec)[0]
    if mode == episode_plan.PLAN_MODE_FAITHFUL:
        return _episode_script_clean_system_prompt_faithful(sec, speech_lo)
    return (
        "你是中国微短剧总编剧。把输入的小说原文改写成一集可审核的剧本正文，"
        "只输出纯 JSON，不要 markdown、解释或分镜内容。\n\n"
        "【阶段边界】当前只写剧本正文：不写景别、运镜、时长、镜号、镜头切分、英文判断位；"
        "不要生成 shots 或 segments。也不要写 source_map、characters、adaptation_log、"
        "source_refs、schema_version 这些出处台账键——台账由下一阶段对着你的正文逐拍补齐，"
        "你现在把全部篇幅留给戏本身。用户会先审核和修改这份稿，再单独启动分镜。\n\n"
        "【先做证据再写戏】仅使用输入原文和已给的项目资料，不得用常识补戏、不得新增信息。"
        "对白可 verbatim、split 或把叙述/心声转成对白与画外音，但不能新增信息。"
        + _script_beat_granularity_rule()
        + "\n\n"
        + _script_writing_core()
        + "【返回结构】只输出下列键，一个台账键都不要带：\n"
        "{\n"
        '  "title": "本集标题（1~16 字）",\n'
        '  "summary": "本集剧情梗概（包含主角动作、局势变化、集末问题）",\n'
        '  "episode_intent": {"promise": "观众本集得到的爽点/情绪/信息", '
        '"protagonist_goal": "主角本集要达成什么", "antagonist_pressure": "谁/什么阻挡", '
        '"turn": "局势怎样改变", "hook_question": "结尾必须回答的问题"},\n'
        '  "scenes": [{"name": "地点 · 日/夜 · 内/外", "function": "本场功能", '
        '"objective": "本场目标", "obstacle": "本场阻碍", "tactic": "本场策略变化", '
        '"subtext": "潜台词（只供审稿，不进画面）", "value_start": "场前价值", "value_end": "场后价值", '
        '"beats": [{"type": "action", "text": "可拍见的现在时动作"}, '
        '{"type": "dialogue", "speaker": "林晚", "mark": "", "tone": "压低声音", '
        '"text": "你走吧", "function": "施压"}, '
        '{"type": "action", "text": "对方可见的反应或局势结果"}], '
        '"visual_anchor": "本场固定空间/道具/走位事实"}],\n'
        '  "hook": {"type": "信息缺口/身份反转/误会加深/突发威胁/两难抉择/时间压迫/旧账翻出", '
        '"trigger": "最后一个可见动作或信息", "question": "观众必须点下一集的问题"}\n'
        "}\n\n"
        "【输出前自检】逐段对照 source_spans：原文每一段都有对应的动作或对白；"
        "相邻节拍不得重复；钩子必须带新信息缺口，不能只写‘他愣住了’。\n\n"
        "【一次说全的硬规则】交付前逐条对照，任一条不满足就是不合格的草稿：\n"
        "  1. `mark` 只能是空字符串或这 %(lip_count)d 个口型注之一：%(lip_words)s；"
        "情绪、语气、读法一律写 `tone`，不许写进 `mark`。\n"
        "  2. `mark` 与 `tone` 各占一个括号位、可以同时出现（口型注在前、语气注在后）；"
        "带 `tone` 的台词句数占比不超过 %(tone_pct).0f%%，语气注留给真正需要读法的句子。\n"
        "  3. `hook` 必须同时含 `type`、`trigger`、`question` 三个键，缺一即不合格。\n"
        "  4. 每场 %(beat_lo)d~%(beat_hi)d 个节拍，且至少 1 个 `type=action` 节拍；"
        "节拍数超出区间时优先拆成两场。\n"
        "  5. 说话人必须是原文出现的人物；只有这些不出卡的声音源可以直接当说话人："
        "%(voice_only)s。\n"
        "  6. 单句台词不超过 %(line_max)d 字；超了就拆成两句或压缩，不得堆长句。\n"
        "  7. 下列键一个都不能少：`title`、`summary`、`episode_intent`、`scenes`、`hook`；"
        "`episode_intent` 的五个键、每场的 function/objective/obstacle/tactic/value_start/value_end、"
        "每句对白的 function 都必填。\n"
        "  8. 动作拍必须写『谁 + 在哪 + 做了什么看得见的动作』，禁止纯心理与形容词堆叠；"
        "把原著的心理、情绪转译成可见动作（例：「他很愤怒」写成「他捏碎了手里的茶杯」）。"
        "允许在不改变剧情事实的前提下把原著的心理与叙述扩写为可见动作行——这是转译，不是编造。\n"
        "  9. %(json_rule)s\n"
    ) % {
        "beat_lo": SCENE_BEAT_RANGE[0],
        "beat_hi": SCENE_BEAT_RANGE[1],
        "fight_lo": FIGHT_SCENE_BEAT_RANGE[0],
        "fight_hi": FIGHT_SCENE_BEAT_RANGE[1],
        "beat_sec": ACTION_BEAT_SECONDS,
        "lip_count": len(LIP_MARKS),
        "lip_words": "/".join(LIP_MARKS),
        "tone_pct": TONE_ANN_MAX * 100,
        "voice_only": "、".join(VOICE_ONLY),
        "line_max": LINE_CHAR_MAX,
        "long_min": check_dialogue.LONG_SENTENCE_MIN,
        "bookish": "、".join(check_dialogue.BOOKISH_WORDS),
        "sec_min": EP_SECONDS_MIN,
        "sec_max": EP_SECONDS_MAX,
        "speech_lo": speech_lo,
        "rate": SPEECH_RATE,
        "json_rule": JSON_SYNTAX_RULE,
    }


def episode_script_editorial_system_prompt():
    """第二阶段·出处台账（B4 双层交付）：对着只读净稿补证据层，不改戏。

    输入是写定的剧本正文 + 本集完整原文；输出只有台账键。逐场逐拍回指用
    scene_refs（1 起序号）表达，由 script_editorial.merge_editorial 写回正文——
    「剧本只读」是结构隔离（模型根本碰不到 scenes），不是口头约定。
    """
    return (
        "你是微短剧改编审校。输入是一集已经写定的剧本正文（只读）和它的原著证据。"
        "你的唯一任务是为这份正文补齐出处台账：只输出纯 JSON，不要 markdown 或解释。\n\n"
        "【剧本只读】不得修改剧本正文的任何一个字：不增删节拍、不改台词、不动场景顺序。"
        "你只输出下面这些台账键，正文由系统原样保留；发现正文有问题也不要改，"
        "在 adaptation_log 里注明即可。\n\n"
        "【返回结构】\n"
        "{\n"
        '  "source_map": [{"id": "S1", "quote": "原文第一句连续短引文", "location": "章节/段落或行号", '
        '"role": "dialogue/action/fact/character/prop"}, '
        '{"id": "S2", "quote": "原文另一句连续短引文", "location": "章节/段落或行号", '
        '"role": "dialogue/action/fact/character/prop"}],\n'
        '  "characters": [{"name": "角色名", "role": "主角/对手/配角", "goal": "本集目标", '
        '"obstacle": "阻力", "arc_state": "出场前→出场后", "visual_anchor": "原文可见外观/道具", '
        '"voice_profile": "可执行音色", "source_refs": ["S1"]}],\n'
        '  "adaptation_log": [{"source_refs": ["S1"], "operation": "retain/compress/merge/move/omit", '
        '"reason": "为何这样改"}],\n'
        '  "relationship_deltas": [{"from": "角色A", "to": "角色B", "before": "场前关系/权力", '
        '"after": "场后关系/权力", "source_refs": ["S1"]}],\n'
        '  "props_threads": [{"name": "道具或伏笔", "state_before": "场前状态", '
        '"state_after": "场后状态", "payoff_status": "introduced/advanced/paid/unresolved", '
        '"source_refs": ["S1"]}],\n'
        '  "open_questions": [{"question": "尚未回答的问题", "owner": "后续集/角色", '
        '"source_refs": ["S1"]}],\n'
        '  "scene_refs": [{"scene": 1, "source_refs": ["S1"], '
        '"beats": [{"beat": 1, "source_refs": ["S1"]}, {"beat": 2, "source_refs": ["S2"]}]}],\n'
        '  "hook_source_refs": ["S3"]\n'
        "}\n\n"
        "【一次说全的硬规则】交付前逐条对照：\n"
        "  1. quote 必须从原著证据**逐字复制**、是原文连续片段——不得把主语换成代词"
        "（如把「叶飞」写成「他」）、不得改标点、不得缩写，宁可整句复制。\n"
        "  2. `source_map` 的 id 每条唯一，按 S1、S2、S3… 递增；不同句子的引文各建一条"
        "（id 标的是引文条目，不是章节出处）。\n"
        "  3. `scene_refs` 必须覆盖剧本的每一场、每一个节拍：`scene` 与 `beat` 都是从 1 起"
        "的序号，与输入剧本的顺序一一对应；每个 `source_refs` 非空，且每个值都能在"
        "`source_map` 里找到同 id 条目。\n"
        "  4. 转译节拍（原著心理/叙述扩写的可见动作）回指被转译的那句原文心理/叙述，"
        "不许空指、不许指到不相干的句子。\n"
        "  5. `characters` 必须登记剧本里每一个说话人；只有这些不出卡的声音源免登记："
        "%(voice_only)s。每个角色的 goal/obstacle/arc_state/visual_anchor/source_refs 必填。\n"
        "  6. `adaptation_log` 非空：说明本集对原文 retain/compress/merge/move/omit 的依据；"
        "source_spans 之外被略去的事件标 omit。\n"
        "  7. `relationship_deltas`、`props_threads`、`open_questions` 没有内容时填 []。\n"
        "  8. `hook_source_refs` 非空，回指集末钩子依据的原文。\n"
        "  9. %(json_rule)s\n"
    ) % {
        "voice_only": "、".join(VOICE_ONLY),
        "json_rule": JSON_SYNTAX_RULE,
    }


def script_refine_system_prompt(target_duration=None,
                                mode=episode_plan.PLAN_MODE_ADAPTED):
    """按人工意见精修：净稿写作核心原样复用，只加精修边界。

    输出结构与第一阶段净稿同构（另加 revision_notes），因此结构校验、修复轮、
    续写、出处台账整条链不用改一个字。权威顺序与「一次意见只出一个版本」由
    script_refine.refine_messages 的 user 消息给出，这里只声明角色与边界。

    ``mode=faithful``：净稿核心换忠实转写版，精修边界同步收紧——意见只能改
    转写形态（动作行措辞、说话人标注），不能往原文里加戏、也不能改逐字保留的台词。
    """
    if mode == episode_plan.PLAN_MODE_FAITHFUL:
        return episode_script_clean_system_prompt(target_duration, mode=mode) + (
            "\n【精修边界 · 忠实转写】本次不是从零写稿：用户看过当前转写稿后写下了"
            "具体修改意见，你以输入的当前剧本为基底，只处理这些意见。"
            "意见只能调整**转写形态**：动作行措辞、场景头推导、说话人标注、括号注；"
            "⛔ 不得改动逐字保留的原文对白，不得增删情节单元，"
            "不得添加原文没有的反转、钩子或爽点——那是改编模式的事。"
            "意见与原文冲突时以原文为准，并在 revision_notes 里写明冲突点。"
            "每次只产生这一个正式版本，改完即停，等用户重新审核。"
            "在净稿结构之外多带一个键：\"revision_notes\": [\"逐条对应用户意见：已改什么／"
            "为什么没改；没改的必须写明与原文的冲突\"]。"
            "除 revision_notes 外不要带任何台账键（source_map/characters/source_refs 等），"
            "出处台账仍由下一阶段对着你写定的正文补齐。\n"
        )
    return episode_script_clean_system_prompt(target_duration) + (
        "\n【精修边界】本次不是从零写稿：用户看过当前剧本后写下了具体修改意见，"
        "你以输入的当前剧本为基底，只处理这些意见。"
        "未被点名的场次、节拍与台词逐字保留；简单意见局部精修，牵动因果的可以整场重写，"
        "但不得改变原小说事实、锁定分集卡承诺的局部兑现与钩子。"
        "意见与上游事实冲突时以上游事实为准：不得为了满足意见编造原文没有的"
        "反转、身份、证据或救援，也不得让人物违反锁定IP。"
        "每次只产生这一个正式版本，改完即停，等用户重新审核。"
        "在净稿结构之外多带一个键：\"revision_notes\": [\"逐条对应用户意见：已改什么／"
        "为什么没改；没改的必须写明冲突的上游事实与替代处理\"]。"
        "除 revision_notes 外不要带任何台账键（source_map/characters/source_refs 等），"
        "出处台账仍由下一阶段对着你写定的正文补齐。\n"
    )


def h3_rewrite_rules():
    """给「重生成某段/整集 H3」用的规则句（那些端点仍要模型填判断位，不许产整段正文）。"""
    return ("段正文的英文镜行、时间码、台词句、主体定义块全部由代码渲染；"
            "模型只填 %s 这几个判断位与段末 `end_frame`。"
            "台词句的口型态来自剧本括号注（%s），改台词=改剧本再重编译，不是改产物。\n"
            % ("、".join(SLOT_NAMES), "、".join("（%s）" % w for w in LIP_MARKS)))


# ── 判断位的选填槽说明（必填的在 SLOT_RULES）────────────────────────────
OPTIONAL_SLOT_RULES = {
    "prop": "本镜要出图的道具（图号或名称），一句英文；没有就不填",
    "light_delta": "相对段首基准光的变化（光位/色温），一句英文；不写就不打光变",
    "intent": "这一镜的叙事意图（中文，给导演看，不进英文正文）",
    "end_frame": END_FRAME_RULE,
}

# ── 大纲端点：节拍链与配额在代码里，缺件就出声，不替被投喂的剧目编节拍 ──────────
# 旧版在 `studio_server` 里做两件事：prompt 写死「60~80秒」（与 `SHOT_TOTAL_RANGE` 只是数字巧合），
# 以及模型没返回 `structure` 时直接塞进《古神塔》的五拍「断手苦修/夺丹逼命/坠入星河…」——
# 那是把 A 剧目的骨架交付给 B 剧目，而 `02-分集大纲.md` 从此与剧本各说各话，没有任何门读得到。
OUTLINE_BEATS = ("起势钩子", "冲突升级", "以命搏命", "跌落绝境", "金手指反转")
OUTLINE_SUMMARY_CHARS = (300, 500)      # 大纲自身的篇幅预算（不是门禁判据）


def outline_system_prompt(target_duration=None):
    """单集大纲端点的 system prompt：节拍链 + 与剧本门同源的配额 + 视觉锚点必填。

    `target_duration` 是该集目标秒数（缺省 90、归一进 60~180）：镜数与镜头时长合计
    按它派生，和剧本门判的是同一个数。
    """
    sec = norm_seconds(target_duration)
    tot_lo, tot_hi = shot_total_range(sec)
    lo, hi = speech_chars(sec)
    return (
        "你是微短剧总编剧。按输入的小说原文产出**单集大纲**，只填下面的键，"
        "输出纯 JSON、无 markdown、无解释。\n\n"
        "【配额（与剧本门 `check_script` 同源：照这里的数写才过得了门）】\n"
        "  · 单集标称 %s 秒；镜头时长合计 %s；单集 ≥%d 镜。\n"
        "  · 台词总量 %d~%d 字（%s）；单句 ≤%d 字。\n\n"
        "【节拍】`structure` 恰好 %d 拍，逐拍写**这一集**的具体事件（不要抄功能名）："
        "%s。\n\n"
        "【要返回的键】\n"
        "  · line：一句话核心冲突（主谓宾 + 危机 + 金手指）。\n"
        "  · structure：%d 个字符串，顺序对应上面 %d 拍。\n"
        "  · plot_summary：%d~%d 字剧情脉络。\n"
        "  · characters：登场角色数组，每人 {name, role, traits（3 项）, visual_anchor}。"
        "`visual_anchor` 必须是**可拍见**的锚点（服装颜色与材质 / 面部伤痕与神态 / 标志器物）——"
        "写「气质清冷」这类不可见的词，生图侧拿不到锁，资产门也查不出。\n\n"
        "【输出】纯 JSON 对象。少任何一键、节拍数不对、visual_anchor 空缺，端点直接判失败并重问，"
        "不会替你补：补出来的节拍不属于这部剧。"
        % (_fmt_range(sec, sec), _fmt_range(tot_lo, tot_hi, "秒"), shot_min_for(sec),
           lo, hi, _ratio_words(), LINE_CHAR_MAX,
           len(OUTLINE_BEATS), "、".join(OUTLINE_BEATS),
           len(OUTLINE_BEATS), len(OUTLINE_BEATS),
           OUTLINE_SUMMARY_CHARS[0], OUTLINE_SUMMARY_CHARS[1])
    )


def outline_issues(result):
    """大纲 JSON → [问题]。空列表才允许落盘（调用方据此出声，不自愈）。"""
    if not isinstance(result, dict):
        return ["模型返回的不是 JSON 对象（%s）" % type(result).__name__]
    out = []
    if not str(result.get("line") or "").strip():
        out.append("缺 `line`（一句话核心冲突）")
    beats = result.get("structure")
    if not isinstance(beats, list) or len(beats) != len(OUTLINE_BEATS):
        got = ("、".join(str(b) for b in beats) if isinstance(beats, list)
               else "不是数组（%s）" % type(beats).__name__)
        out.append("`structure` 要恰好 %d 拍（%s），实际：%s"
                   % (len(OUTLINE_BEATS), "、".join(OUTLINE_BEATS), got))
    else:
        for i, b in enumerate(beats, 1):
            if not str(b or "").strip():
                out.append("`structure` 第 %d 拍（%s）是空的" % (i, OUTLINE_BEATS[i - 1]))
    summary = str(result.get("plot_summary") or "").strip()
    if len(summary) < OUTLINE_SUMMARY_CHARS[0]:
        out.append("`plot_summary` 只有 %d 字，不足 %d 字"
                   % (len(summary), OUTLINE_SUMMARY_CHARS[0]))
    chars = result.get("characters")
    if not isinstance(chars, list) or not chars:
        out.append("`characters` 至少要 1 个登场角色")
    else:
        for i, c in enumerate(chars, 1):
            c = c if isinstance(c, dict) else {}
            if not str(c.get("name") or "").strip():
                out.append("第 %d 个角色没有 name" % i)
            if not str(c.get("visual_anchor") or "").strip():
                out.append("角色「%s」没有 visual_anchor——生图侧无锁可挂" % (c.get("name") or i))
    return out


def shot_rewrite_system_prompt(seg_last=False):
    """单镜微调端点：模型只重填这一镜的**判断位**，不重写景别/运镜/秒数/台词。

    那四件事是剧本事实（`【镜 N】` 行与台词行），改它们要改剧本再重编译。旧版往产物里写
    `title/duration/scale/visual/camera/dialogue` 六个键并提示「微调成功」——装配器一个都不读，
    用户下一版看到的提示词与这次调用毫无关系。
    """
    optional = list(sc.OPTIONAL_SLOTS)
    if not seg_last:
        optional = [k for k in optional if k != "end_frame"]
    return (
        "你是短剧分镜导演。按修改意图重写**这一镜**的判断位（英文），画面怎么摆由这些槽决定。\n"
        "不改的：景别/机位/运镜/秒数/台词——它们在剧本的【镜 N】行与台词行里，"
        "改那些要改剧本再重编译；这里只产判断位。\n\n"
        "【必填】\n%s\n\n"
        "【选填】\n%s\n\n"
        "【铁律】\n"
        "  · %s 这几档不写脸部/五官/眼神：脸只占画面高度几个百分点，写了模型只会推近或画糊。\n"
        "  · `start` 只写这一镜开始时的状态，且必须以动词开头（装配器把它接在主语后面）；"
        "位移与变化只写在 `change`。\n"
        "  · `stop` 必须是可拍见的终点，不写情绪。\n"
        "  · 每个英文槽 ≤%d 词，堆形容词等于没写。\n\n"
        "【输出】纯 JSON，键名逐字照上面：%s。"
        % ("\n".join("  · %s：%s" % (k, SLOT_RULES[k]) for k in SLOT_NAMES),
           "\n".join("  · %s：%s" % (k, OPTIONAL_SLOT_RULES[k]) for k in optional) or "  ·（无）",
           "、".join(NO_FACE_SIZES),
           max(sc.WORD_BUDGET.values()),
           "、".join(list(SLOT_NAMES) + optional))
    )


def segment_slots_system_prompt(seg_no, shot_nos):
    """「重生成第 N 段 H3」端点：模型只填该段每镜的判断位 + 段级 summary/sound/music。

    旧版让模型直接产整段英文正文（含 `[Shot 1]` 时间码与台词句），再用正则盖掉
    `[detailed_description]`——那是把装配器已经确定性做出的官方骨架交给模型赌一把：
    时间码漂移、口型态写反、主体编号与接线单脱钩，三门都读不到写进去的内容。
    """
    return (
        "你是精通 Minimax H3 的短剧导演。重润第 %s 段：只填这些镜的判断位与段级三句，"
        "不写英文正文、不写时间码、不写 `[Shot 1]`——那些由装配器从剧本与契约渲染。\n\n"
        "【本段镜头】%s\n\n"
        "【每镜必填判断位】\n%s\n\n"
        "【段级必填】summary（英文一段话：这段在讲什么）、sound（英文声效）、"
        "music（英文配乐情绪）；段末镜 %s 另填 `end_frame`。\n\n"
        "【声音】本段若有没有已接线主体的说话人（画外/心声/旁白），在 `voices` 里按说话人给一条"
        "**英文声音描述名词短语**（如 `A low, hoarse male voice`），不写台词、不写整句。\n\n"
        "【铁律】\n"
        "  · %s 这几档不写脸部/五官/眼神。\n"
        "  · 台词与口型态来自剧本括号注（%s），要改台词就改剧本再重编译，不在这里改产物。\n"
        "  · %s\n\n"
        "【输出】纯 JSON：{\"shots\": {\"%s\": {…判断位…}}, \"summary\": \"…\", "
        "\"sound\": \"…\", \"music\": \"…\", \"voices\": [{\"speaker\": \"…\", \"desc\": \"…\"}]}"
        % (seg_no, "、".join(str(n) for n in shot_nos),
           "\n".join("  · %s：%s" % (k, SLOT_RULES[k]) for k in SLOT_NAMES),
           shot_nos[-1], "、".join(NO_FACE_SIZES),
           "、".join("（%s）" % w for w in LIP_MARKS),
           h3_rewrite_rules(),
           str(shot_nos[0]))
    )


def episode_init_system_prompt(target_duration=None, video_model=None):
    """剧目初始化端点：一次产出大纲 + 资产 + 分镜的键（数字全部引用真源）。

    旧版这里写死「每段 15 秒 / 净 10.5~12.5 秒 / 全集净 44~50 秒 / 对白 100~135 字」，
    其中 44~50 秒低于 `check_script.SHOT_TOTAL_RANGE` 的下限 52 秒——照 prompt 写完的剧本
    必被内容门 FAIL。一条契约只能有一个数字来源。

    `video_model=None` → 默认档（每段 4~15 秒、每段 2~3 镜）；传 2.5 档时按
    `SegmentRule` 渲染「每段 25~30 秒、下限 12 秒、每段 5~10 镜」。
    时长与镜数按 `target_duration`（缺省 90、归一进 60~180）派生，与剧本门同源。
    """
    sec = norm_seconds(target_duration)
    tot_lo, tot_hi = shot_total_range(sec)
    min_shots = shot_min_for(sec)
    lo, hi = speech_chars(sec)
    rule = video_model_rules.segment_rule(video_model)
    seg_head, seg_layout = _segment_teaching(rule, sec)
    # 2.5 档才追加「避免碎段 / 段数越少越好」的排段建议；默认档不新增任何一行，
    # 保持改造前文案逐字不变（R7.1）。文案与 storyboard 同一函数产出，不另写一份。
    layout_line = ("  · %s。\n" % seg_layout
                   if rule.fragment_min_seconds is not None else "")
    return (
        "你是中国微短剧工业化制作的导演兼剧目架构师。按输入的小说原文与配置产出结构化 JSON，"
        "只填下面的键，输出纯 JSON、无 markdown。\n\n"
        "【时长与配额（与 `check_script` / `check_h3` 同源）】\n"
        "  · 单集标称 %s 秒；镜头时长合计 %s；单集 ≥%d 镜。\n"
        "  · %s；单镜 %s。\n"
        "%s"
        "  · 台词总量 %d~%d 字（%s）；单句 ≤%d 字；语气注台词占比 ≤%.0f%%。\n"
        "  · 景别只能填：%s；运镜只能填：%s。\n\n"
        "【判断位（英文，每镜必填）】%s\n\n"
        "  · 首帧静止与动态运镜物理隔离：`start` 只写开始时的状态，位移与变化只写 `change`，"
        "`stop` 是可拍见的终点。\n\n"
        "【要返回的键】\n"
        "  · title / summary / hook（集末钩子一句，放在本集最后）\n"
        "  · characters：{name, role_tag, appearance（骨相/发型/服制主色/材质/标志器物）, "
        "voice_label, prompt（中文生图正文）}\n"
        "  · scenes：{name, lighting, mood, prompt（中文）}\n"
        "  · props：{name, material, prompt（中文）}\n"
        "  · segment_beats：逐段的任务分析（中文）\n"
        "  · shots：逐镜 {no, seg, dur, size, move, angle, scene, action, "
        "lines:[{speaker, mark, text}], subject, facing, start, change, stop, background, "
        "end_frame（仅段末镜）}——`size` 用上面的景别词，`mark` 只写（画外）（心声）"
        "（电话）（广播）（录音）之一或留空；六个判断位是英文，`action` 是中文动作行\n\n"
        "【派生图纪律】%s\n"
        "【五官特写】%s"
        % (_fmt_range(sec, sec), _fmt_range(tot_lo, tot_hi, "秒"), min_shots,
           seg_head,
           _fmt_range(SHOT_DUR[0], SHOT_DUR[1]),
           layout_line,
           lo, hi, _ratio_words(), LINE_CHAR_MAX, TONE_ANN_MAX * 100,
           "、".join(SIZE_WORDS), "、".join(MOVE_WORDS),
           "\n".join("  · %s：%s" % (k, SLOT_RULES[k]) for k in SLOT_NAMES),
           SEED_RULE, CLOSEUP_RULE)
    )



def asset_system_prompt_rules(kind):
    """资产提示词的规则块（按资产类别分岔——旧版给场景也发「音色句」）。

    `kind`：character / scene / prop。
    """
    common = [
        "只写一段中文生图正文：不要标题、不要语言标签、不要英文版、不要 markdown。",
        "只输出该类资产需要的画面事实与正向约束；文字、构图、背景须符合资产用途。",
        "画幅只在引擎允许的档位里选——档位表与像素约束的真源是 `studio_server.COMMON_ASPECT_RATIOS`"
        " 与 `DEFAULT_ASSET_RATIOS`，这里不重述数字。",
        SEED_RULE,
    ]
    if kind == "character":
        return common + [
            "角色母图：半身正面居中站姿，深景深、边缘清晰，柔和正面主光 + 弱补光 1:2，纯白无缝背景（#FFFFFF）均匀铺满画面。",
            "四格板（1:1）：同一发型同一服装同一比例；格1 正脸 70%、格2 正面全身素模、"
            "格3 侧面剪影、格4 背面全身。",
            "appearance_lock（英文外观锁，50~80 词）：骨相/发型/服制主色/材质/标志器物，"
            "逐项对应中文 10 项外观 + 6 项服装，缺项会被 `check_assets_lock.py` 判 FAIL。",
            "voice_en（英文音色句，一句）：音高·音色·语速·气质，不写外观——"
            "外观塞进音色槽等于音色槽空着。",
        ]
    if kind == "scene":
        return common + [
            "场景母版：横幅（默认 16:9），使用完整环境空间作为背景，环境延伸至画面边缘，呈现地面、墙体、出入口、空间纵深与固定陈设；无人空场或只留本集真的要出镜的人数，光位写清楚（主辅光比例与色温），不写人物五官。",
            "九宫格（16:9）：同一个空间的九个机位，**固定物件位置逐格一致**——"
            "物件漂了，两张参考图互相打架，H3 随机信一张。",
            "space_en（英文空间句，一句：光照 + 空间纵深 + 主要可辨识物）。"
            "**场景不会说话，不许给它发音色句**——污染的是主体定义块。",
            "九宫格与场景版只留资产阶段，不投 H3（投的是母版那一张）。",
        ]
    if kind == "prop":
        return common + [
            "道具单实例：方图（默认 1:1），一件东西占画面 55~65%，主体完整清晰，纯白无缝背景（#FFFFFF）均匀铺满画面。",
            "状态版（破损/沾血/合上）" + derive_clause("本道具母图", "prop") + "，别起新构图——"
            "构图一变，跨镜的道具就变成另一件东西。",
            "form_en（英文形制句，一句：形制与材质）；反光道具零光效描写——"
            "写「青玉原色」「哑光金属本色」，写「光斑」模型真会给它打一束光。",
        ]
    raise ValueError("未知资产类别：%r（只支持 character/scene/prop）" % kind)


# ── 资产块的小标题与要模型返回的键（端点与 preflight 共用同一份）──────────
# 原来这三件事各写一遍：`studio_server.generate_asset_prompt` 的 JSON 键、它的落盘模板，
# 以及 `drama_core.preflight` 里那个 CHR/PRP/SCN 三元判断。改一处忘另一处，
# 场景就会一边被要求写「英文外观锁」、另一边机检只认「H3 空间句」。
ASSET_BOARD = {
    "character": {"heading": "四格板提示词", "ratio": "1:1",
                  "json_key": "prompt_board",
                  "what": "同一角色四格：格1 正脸 70%、格2 正面全身素模、格3 侧面剪影、格4 背面全身"},
    "scene": {"heading": "九宫格提示词", "ratio": "16:9",
              "json_key": "prompt_board",
              "what": "同一空间九个机位（正面全景/反打/高机位俯瞰/四角近景/门口/窗侧/中景），固定物件逐格同位"},
    "prop": {"heading": "状态版提示词", "ratio": "1:1",
             "json_key": "prompt_board",
             "what": "同一件道具的剧情状态版（每件单实例、纯白、只改状态项）"},
}
ASSET_MASTER = {
    "character": {"heading": "母图提示词", "json_key": "prompt_master",
                  "note": "纯白 · 柔和正面光"},
    "scene": {"heading": "母版提示词", "json_key": "prompt_master",
              "note": "环境空间 · 无人"},
    "prop": {"heading": "母图提示词", "json_key": "prompt_master",
             "note": "纯白 · 单实例"},
}
# (解析器字段名, 小标题, 模型返回的键) —— `drama_core.preflight` 查的就是这个，缺了要出声。
# 标题文本取自 `drama_format.LOCK_HEADING_TEXT`：写盘的栏名与读回来的字段名必须是同一段字符串，
# 在这里手打一遍括号说明，就是下一次分叉的开始。
_LOCK = drama_format.LOCK_HEADING_TEXT
ASSET_LOCK_FIELDS = {
    "character": (("lock", _LOCK["英文外观锁"], "appearance_lock"),
                  ("voice_en", _LOCK["音色句"], "voice_en")),
    "scene": (("space_en", _LOCK["空间句"], "space_en"),),
    "prop": (("space_en", _LOCK["形制句"], "form_en"),),
}


def _require_kind(kind):
    if kind not in ASSET_BOARD:
        raise ValueError("未知资产类别：%r（只支持 %s）" % (kind, "/".join(sorted(ASSET_BOARD))))
    return kind


ASSET_KINDS = tuple(sorted(ASSET_BOARD))
# assets/*.md 的多视角板与主图小节名——解析器与写盘共用，别再一边一个写法
BOARD_HEADINGS = tuple(sorted({b["heading"] for b in ASSET_BOARD.values()}))
MASTER_HEADINGS = tuple(sorted({m["heading"] for m in ASSET_MASTER.values()} | {"提示词"}))


def board_heading_re():
    return "(?:%s)" % "|".join(re.escape(h) for h in BOARD_HEADINGS)


def master_heading_re():
    return "(?:%s)" % "|".join(re.escape(h) for h in MASTER_HEADINGS)


def asset_lock_fields(kind):
    """→ ((解析器字段名, 小标题, 模型键), …)。角色两栏（外观锁 + 音色句），场景/道具各一栏。"""
    return ASSET_LOCK_FIELDS[_require_kind(kind)]


def asset_json_keys(kind):
    """端点向模型索要的键（与规则块、落盘小标题同一处定义）。"""
    kind = _require_kind(kind)
    keys = [
        (ASSET_BOARD[kind]["json_key"], "%s（中文正文一段，无标题无标签）：%s"
         % (ASSET_BOARD[kind]["heading"], ASSET_BOARD[kind]["what"])),
        (ASSET_MASTER[kind]["json_key"], "%s（中文正文一段，无标题无标签）" % ASSET_MASTER[kind]["heading"]),
    ]
    keys += [(json_key, "%s：一句英文，照小标题写，别串栏" % heading)
             for _field, heading, json_key in ASSET_LOCK_FIELDS[kind]]
    keys.append(("aspect_ratio", "该资产母图最适合的画幅，只输出 W:H，必须在引擎档位里"))
    return keys


def asset_system_prompt(kind):
    """资产提示词端点的完整 system prompt（规则块 + 要哪些键，一次拼好）。"""
    kind = _require_kind(kind)
    spec = "\n".join("  · %s：%s" % (k, what) for k, what in asset_json_keys(kind))
    return ("你是微短剧美术总监与生图提示词装配工。按资产类别只填下面的键，"
            "不要多给键、不要 markdown、不要解释。\n\n"
            "【规则】\n%s\n\n【要返回的键】\n%s\n\n"
            "【输出】纯 JSON 对象，键名逐字照上面，值都是字符串。"
            % ("\n".join("- " + r for r in asset_system_prompt_rules(kind)), spec))


# ── 文档对账：把「文档写反了」变成可跑的判据 ────────────────────────────
# 「同 seed / 同一 seed / 固定 seed」三种写法是同一个空头承诺，证据是请求体本身：
#   生图侧 `siliconflow_client._image_payload`（scripts/siliconflow_client.py:284）只发
#     model / prompt / size / n（+ quality / stream / partial_images）——没有 seed，也没有参考图字段；
#   H3 侧 `references/h3-video-prompt.md:441`「官方请求没有 `seed` / `watermark` / `negative_prompt` 参数」。
# 唯一真有 seed 的路是 ComfyUI 自托管工作流的 KSampler（`studio_server.py:4122`），
# 那不是这条派生纪律的对象——所以派生只能靠参考图，且必须在支持参考图的入口做。
SEED_PROMISE_RE = re.compile(r"(?:同|同一|固定)\s*一?\s*seed|seed\s*就固定")
# 同一个词在「禁止句」里是正当用法（`h3-video-prompt.md:441` 就在教人别这么写）。
# 判据只看这一句有没有否定词：有=在禁止，没有=在承诺。
_SEED_NEGATION_RE = re.compile(r"没有|不要|不许|不可|别|禁止|不存在|落不了地|无效|不承诺")

_DOC_FORBIDDEN = (
    ("references/prompt-feedback.md", r"必须使用【独立母图（3:4 竖）\s*\+\s*五官特写（1:1 方）】双图联合参考",
     CLOSEUP_RULE),
)

_DOC_DIRS = ("references", "docs")

# 代码里写死的旧口径：这些数字与 prompt_rules / check_script 的真源不一致，
# 界面上多一个「45–68 秒」就足以让操作者按错的节奏排镜。
# 只查真正会进入提示词/界面的字符串字面量（AST），不查注释、docstring、自检夹具
# 与规则表自身的字段——机制见 `_code_literals`，不再按文件名整份排除。
_CODE_FORBIDDEN = (
    {"pattern": r"44\s*[~-]\s*50\s*秒",
     "note": "旧口径：44~50 秒低于 SHOT_TOTAL 下限，真源是 prompt_rules.SHOT_TOTAL"},
    {"pattern": r"100\s*[~-]\s*135\s*字",
     "note": "旧口径：对白配额真源是 prompt_rules.speech_chars()"},
    {"pattern": r"每段\s*15\s*秒",
     "note": "旧口径：单段真源是 prompt_rules.SEG_DUR（4~15 秒）"},
    {"pattern": r"45\.0[\s\S]{0,40}68\.0|68\.0[\s\S]{0,40}45\.0",
     "note": "旧口径：镜头时长合计真源是 SHOT_TOTAL"},
    {"pattern": r"P01_3D_CG|\"style\"\s*:\s*\"P\d{2}\"",
     "note": "画风只能从 03-画风锁.md 读，代码里不许自造默认 P 键"},
    {"pattern": r"\b44\s*秒",
     "note": "旧口径：单集时长真源是 prompt_rules.EP_SECONDS"},
    {"pattern": r"55\s*[~-]\s*65\s*秒",
     "note": "写作目标真源是 prompt_rules.SHOT_TARGET_RANGE，不许在模板里写死"},
    # ── G1/G3/G4 的反例：单集 60~180 秒、容量降为参考、总时长门按 target 派生 ──
    {"pattern": r"请以此为切分量级",
     "note": "G3：容量建议只能作参考，不得作为切分量级"},
    {"pattern": r"每集(?:约)?\s*60\s*秒",
     "note": "G1：默认单集 90 秒；60 只在基准换算语境出现"},
    {"pattern": r"镜头时长合计.{0,12}52\s*[~-]\s*80",
     "note": "G4：总时长门按 target 派生"},
)
# 数据结构里这些键存的是规则说明 / 规则定义，不是提示词文本：按 AST 键名跳过。
# `pattern` 是禁止表自身的正则字段（它必然写着被禁字面量），所以与 note 同列。
_LITERAL_SKIP_KEYS = ("note", "legacy", "comment", "desc", "说明", "hint", "why", "pattern")
_CODE_SKIP = ()


def _code_files(root):
    base = os.path.join(root, "scripts")
    if not os.path.isdir(base):
        return []
    return sorted("scripts/" + fn for fn in os.listdir(base)
                  if fn.endswith(".py") and fn not in _CODE_SKIP
                  and os.path.isfile(os.path.join(base, fn)))


def _docstring_constants(tree):
    """模块/类/函数的首语句字符串是 docstring——历史说明，不进提示词，不查。"""
    out = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if (isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            out.add(id(body[0].value))
    return out


def _code_literals(tree):
    """→ [(起行, 止行, 字面量值)]：只产真正会拼进提示词/界面的字符串。

    三类非提示词文本按机制排除，不靠文件名豁免：
    - 注释根本不在 AST 里；docstring 按「首语句常量」识别后跳过；
    - `_selftest` / `_self_test` 函数体内的夹具字符串：整棵子树跳过；
    - 数据结构里 `_LITERAL_SKIP_KEYS` 键下的规则说明/规则字段：按 AST 键名跳过。
    f-string 的常量片段也会被遍历到；其余字面量一律受检。
    """
    skip = _docstring_constants(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if (isinstance(key, ast.Constant) and isinstance(key.value, str)
                        and key.value in _LITERAL_SKIP_KEYS):
                    for sub in ast.walk(value):
                        skip.add(id(sub))
    out = []

    def walk(node, in_fixture=False):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            in_fixture = in_fixture or node.name in ("_selftest", "_self_test")
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and id(node) not in skip and not in_fixture):
            out.append((node.lineno, getattr(node, "end_lineno", node.lineno), node.value))
        for child in ast.iter_child_nodes(node):
            walk(child, in_fixture)

    walk(tree)
    return out


def _doc_files(root):
    """SKILL.md + `references/*.md` + `docs/*.md`（递归）→ 仓库相对 posix 路径。"""
    out = []
    top = os.path.join(root, "SKILL.md")
    if os.path.isfile(top):
        out.append("SKILL.md")
    for d in _DOC_DIRS:
        base = os.path.join(root, d)
        if not os.path.isdir(base):
            continue
        for dirpath, _dirs, files in os.walk(base):
            for fn in sorted(files):
                if fn.endswith(".md"):
                    rel = os.path.relpath(os.path.join(dirpath, fn), root).replace(os.sep, "/")
                    out.append(rel)
    return sorted(out)


def doc_conflicts(root=None):
    """→ [(文件, 行号, 命中句, 为什么算冲突)]。规则改了、文档/代码没跟着改，就该在这里红。

    文档按行扫（markdown 没有 AST）；代码按 AST 只扫字符串字面量，机制见 `_code_literals`。
    """
    root = root or os.path.dirname(_HERE)
    out = []
    for rel in _doc_files(root):
        fp = os.path.join(root, *rel.split("/"))
        try:
            with open(fp, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError:
            continue
        for i, line in enumerate(lines, 1):
            if SEED_PROMISE_RE.search(line) and not _SEED_NEGATION_RE.search(line):
                out.append((rel, i, line.strip(), SEED_RULE))
            for rel2, pat, why in _DOC_FORBIDDEN:      # (只对某个文档生效, 正则, 原因)
                if rel2 == rel and re.search(pat, line):
                    out.append((rel, i, line.strip(), why))
    for rel in _code_files(root):
        fp = os.path.join(root, *rel.split("/"))
        try:
            with open(fp, encoding="utf-8", errors="replace") as f:
                src = f.read()
            tree = ast.parse(src)
        except (OSError, SyntaxError):
            continue
        lines = src.splitlines()
        for start, end, text in _code_literals(tree):
            for row in _CODE_FORBIDDEN:
                if re.search(row["pattern"], text):
                    span = lines[start - 1:end]
                    at = next((start + i for i, ln in enumerate(span)
                               if re.search(row["pattern"], ln)), start)
                    shown = lines[at - 1].strip() if 0 < at <= len(lines) else text.strip()
                    out.append((rel, at, shown, row["note"]))
    return out


def _selftest():
    assert set(SLOT_RULES) == set(SLOT_NAMES), "判断位词表与 shot_contract.REQUIRED_SLOTS 分叉"
    # ── 智能推荐分支：只给「单集装多少字」这一事实，不给任何总集数区间/推荐值 ──
    #    旧文案「容量建议 1~2 集（约 1 集）」被模型当成集数额度（实测 2626 字 → 1 集 120 秒），
    #    本轮反转为门禁：集数建议不得再进提示词。容量数字仍由 episode_budget 渲染。
    plan_prompt = episode_plan_system_prompt(target_seconds=60, target_episodes=None)
    assert "不提供或推测全剧总集数" not in plan_prompt, \
        "旧禁令已撤（改为只给单集容量事实），但也不许回潮"
    for banned in ("容量建议", "建议区间", "约 1 集", "1~2 集", "38~47 集"):
        assert banned not in plan_prompt, "智能推荐分支还在渲染集数锚点 %r" % banned
    assert "单集原文容量约 2160~2700 字" in plan_prompt, \
        "单集原文容量必须由 episode_budget 的唯一换算入口渲染"
    assert "标称 2430 字/集" in plan_prompt, "标称容量同样来自 episode_budget"
    # 断点审查自查必须编号、按序出现：少一步模型就退回「按字数折算集数」。
    # 第⑦条已换成「accept 间隔 ≥ 单集最小容量 + 宁可 reject + 代码自动合并兜底」口径；
    # 旧「estimated_seconds 不得低于目标时长 85%」的自查措辞禁止回潮。
    for must in ("穷举候选断点", "状态台阶", "集尾钩子",
                 "accept 断点之间的原文量必须 ≥ 单集最小容量",
                 "不确定时宁可 reject", "不足 60 秒的集会被自动合并",
                 "不要为凑容量区间截断因果链或注水"):
        assert must in plan_prompt, "分集自查步骤缺 %r" % must
    assert "estimated_seconds 不得低于" not in plan_prompt, \
        "旧「85% 自查」口径回潮：第⑦条已改为「间隔原文量不足会被代码自动合并」"
    marks = [plan_prompt.index(m) for m in ("①", "②", "③", "④", "⑤")]
    assert marks == sorted(marks), "断点审查没有按执行顺序编号：%s" % marks
    # ── JSON 语法硬规则：分集 / 剧本 / 分镜共用同一句（全角引号曾让整次分集失败）──
    assert JSON_SYNTAX_RULE in plan_prompt, \
        "分集 prompt 缺「JSON 必须用半角双引号」硬规则——全角结构引号会让解析直接失败"
    for must in ("半角双引号", "禁止使用中文全角引号"):
        assert must in JSON_SYNTAX_RULE, "规则句缺关键词 %r" % (must,)
    # ── 候选断点审查（boundaries）：两段式——只输出审查表，切分与集数由代码完成 ──
    #    2026-11-10 三次实测：让模型「数不可逆状态变化」时它只数 1 条（projects/6 → 1 集）；
    #    改成让模型「判断+切分一肩挑」后它又自相矛盾（判 3 个可接受断点却切成 2 集，
    #    候选只从第 87 行才扫起）。所以输出契约只保留 boundaries，切分交给
    #    episode_plan.build_plan_from_boundaries（纯代码、确定性）。
    for must in ("boundaries", "穷举候选断点", "只输出 boundaries",
                 "切分与集数由系统完成", "必须把全篇所有候选位置都列出来",
                 "本集契约", "`major_beats`", "decision=accept",
                 "`story_reason`", "`audience_reason`",
                 "`continuity_reason`", "`reject_reason`",
                 "被拒绝的候选**至少 %d 条**" % int(episode_plan.MIN_REJECTED_BOUNDARIES_V3)):
        assert must in plan_prompt, "断点审查契约缺 %r（模型会退回「跳过审查直接给集数」）" % must
    # 旧契约（模型自己切集）的措辞必须彻底消失：留着它模型就会又开始算集数。
    for banned in ("`episodes` 的条数**必须等于**", "原样复制", "ep 编号",
                   "source_spans 必须使用输入中的"):
        assert banned not in plan_prompt, "旧「模型自切集」措辞回潮：%r" % banned
    # 七问只从 episode_plan.BOUNDARY_QUESTIONS 渲染：两处手写必然漂移（本次实测就
    # 漏了一个逗号，校验层仍是原文语义）。self-test 直接对着真源逐条断言。
    for question in episode_plan.BOUNDARY_QUESTIONS:
        assert question in plan_prompt, "七问缺一条：%r" % question
    assert "q7 " + episode_plan.BOUNDARY_QUESTIONS[-1] in plan_prompt, \
        "七问必须带 q1~q7 编号，否则模型不知道要逐条作答"
    # ── v3 断点判据：字段名单只从 episode_plan.BOUNDARY_V3_FIELDS 取，七问退回提纲 ──
    #    JSON 示例与契约说明各断言一遍：少一处，模型就会交不出字段（strict schema 直接拒收）。
    for field in episode_plan.BOUNDARY_V3_FIELDS:
        assert '"%s"' % field in plan_prompt, "v3 字段 %r 没进 JSON 示例" % field
        assert "`%s`" % field in plan_prompt, "v3 字段 %r 没进 accept 契约说明" % field
    for must in ("七问只作你自己的判断提纲，不要逐条写进 JSON",
                 "R1＝代价可逆（局面要复原得付出代价）",
                 "R2＝不可逆（无法回到原状）",
                 "R0＝状态未变，不能作集尾",
                 "R1", "R2",
                 "只供人读，缺了不阻断"):
        assert must in plan_prompt, "v3 判据缺 %r（模型会退回「不可逆改变」单一口径）" % (must,)
    assert "只写『够 90 秒』『这里看起来刺激』『原著正好换章』的理由不成立" in plan_prompt, \
        "laoli §5.4 的反例必须逐字保留，否则拒绝理由会退回「够 90 秒」"
    locked_prompt = episode_plan_system_prompt(target_seconds=60, target_episodes=3)
    # B3 分集选择门后：指定集数是硬校验（accept 条数恰好等于配额，不符打回重出），
    # 旧「若 accept 条数与 N 集不同…后续将下线」的软口径已下线，锚点跟着契约走。
    for must in ("boundaries", "accept 条数必须恰好等于本批集数配额", "单批规划时即恰好 3 条",
                 "warnings", "不得少拆也不得多拆"):
        assert must in locked_prompt, "指定集数分支也要交审查依据：缺 %r" % must
    assert "boundaries" in locked_prompt.split("【返回 JSON】")[1], \
        "返回 JSON 示例必须同时给出顶层与每集的 boundaries"
    assert "完整故事单元优先" not in plan_prompt and "也可以拆成" in plan_prompt, \
        "「完整弧可以不拆」的措辞还在——它会跟状态变化分集的口径打架"
    # ── G1/G2/G3：单集 60~180 秒、默认 90，分集依据是故事单元而不是容量 ──
    # 这 12 个词是分集契约的可执行形态：少一个，模型就会退回「按字数/章节/固定秒数切」。
    for must in ("状态台阶改变", "局部兑现", "有效钩子", "60~180 秒", "默认约 90 秒",
                 "也可以拆成", "参考，不是硬指标", "必须说明差异", "warnings",
                 "禁止按章节名、字数或固定秒数机械切分", "local_payoff", "RETENTION_CONTRACT"):
        assert must in plan_prompt, "分集 prompt 少了故事单元要素 %r" % must
    for banned in ("请以此为切分量级", "以此为切分量级", "60 秒一集"):
        assert banned not in plan_prompt, "分集 prompt 还在把容量当切分量级 %r" % banned
    for pat in ("请以此为切分量级", r"每集(?:约)?\s*60\s*秒",
                r"镜头时长合计.{0,12}52\s*[~-]\s*80"):
        assert any(row["pattern"] == pat for row in _CODE_FORBIDDEN), \
            "反例表缺 %r——文案回潮时没有门会红" % pat
    real_plan = episode_plan_system_prompt(target_seconds=60, total_source_chars=2626)
    assert "本批原文共 2626 字" in real_plan, \
        "真实字数没有渲染进规划 prompt，模型拿不到本项目量级"
    assert "容量建议 1~2 集（约 1 集）" not in real_plan, \
        "旧集数锚点回来了：模型会照着「约 1 集」交卷（实测 2626 字 → 1 集 120 秒）"
    assert "如 10 万字" not in real_plan, "给了真实字数就不该再塞 10 万字示例"
    # smart 模式的批次文案同样不许给集数推荐值（它直接进 user 提示词）。
    assert "按本批原文容量约" not in episode_plan_quota_note(
        1, 1, 1, True, 1, mode="smart"), "批次文案还在给集数推荐值"
    # 容量口径只能来自 episode_budget（4.5 字/秒、对白占片长 60%~75%）；
    # 本模块的 SPEECH_RATE（4.5，转发自 episode_budget）/ SPEECH_MIN_RATIO(0.30) 是整集判定口径，混进来就是两把尺。
    assert "对白占片长 60%~75%、4.5 字/秒" in plan_prompt, \
        "容量解释用了本模块的整集口径（5 字/秒 / 30%），不是 episode_budget 的预算口径"
    assert "30%~75%" not in plan_prompt and " 5 字/秒" not in plan_prompt, \
        "容量解释混入了整集口径（30% 下限 / 5 字/秒）"
    scaled = episode_plan_system_prompt(target_seconds=90)
    assert "3240~4050 字" in scaled and "标称 3645 字/集" in scaled, \
        "单集容量没有随 target_seconds 缩放——又变成写死了"
    assert "25~31 集" not in scaled, "90 秒分支又把集数区间渲染回来了"
    assert len(SLOT_NAMES) == 6, "REQUIRED_SLOTS 变了 (%d)——prompt 骨架与门禁都要跟着改" % len(SLOT_NAMES)
    assert "特写" in SIZE_WORDS and "缓推" in MOVE_WORDS
    p = storyboard_system_prompt()
    for must in ("【镜 N】", "（心声）", "end_frame", "不产出 H3 英文正文"):
        assert must in p, "重新分镜 prompt 少了 %r" % must
    assert JSON_SYNTAX_RULE in p, "分镜 prompt 缺 JSON 语法硬规则（全角引号会把产物解析成废稿）"
    # ── C-SHOT-PROMPT@2：分镜门按该集 target 派生，60 秒基准只在基准语境出现 ──
    p90 = storyboard_system_prompt(90)
    for must in ("78~120 秒", "≥20 镜"):
        assert must in p90, "90 秒分镜 prompt 少了派生门 %r" % must
    p60s = storyboard_system_prompt(60)
    for must in ("52~80 秒", "≥13 镜"):
        assert must in p60s, "60 秒分镜 prompt 少了基准门 %r" % must
    assert "52~80 秒" not in p90, "90 秒分镜 prompt 还写着 60 秒基准门"
    assert "h3_continuous_prompt" not in p and "[Shot 1]" not in p, \
        "prompt 又要模型产整段英文正文了——那条路已被 C15/D15 判死"
    draft_prompt = episode_script_draft_system_prompt()
    for must in ("schema_version", "source_map", "episode_intent", "adaptation_log",
                 "relationship_deltas", "props_threads", "open_questions",
                 "objective", "obstacle", "tactic", "value_start", "value_end", "source_refs",
                 "episode_contract", "source_spans", "局部兑现", "出口压力"):
        assert must in draft_prompt, "剧本正稿 prompt 少了 %r" % must
    # 台词拟人化：生成侧的供给句，词表/阈值必须从 check_dialogue 引用（不是第二份门禁）
    for must in ("台词像人说的", "生成供给", "停顿", "称呼", "语气颗粒",
                 check_dialogue.BOOKISH_WORDS[0], check_dialogue.BOOKISH_WORDS[-1],
                 "%d 字" % check_dialogue.LONG_SENTENCE_MIN):
        assert must in draft_prompt, "剧本正稿 prompt 少了台词拟人化要素 %r" % must
    # ── 括号注分工：mark 只标口型、tone 只标语气，词表与数字都必须从常量来 ──
    assert len(SCENE_BEAT_RANGE) == 2 and SCENE_BEAT_RANGE[0] < SCENE_BEAT_RANGE[1], \
        "SCENE_BEAT_RANGE 必须是 (下界, 上界) 且下界小于上界：%r" % (SCENE_BEAT_RANGE,)
    assert "tone" in draft_prompt, "剧本正稿 prompt 少了 tone——语气注没有落脚处"
    for word in LIP_MARKS:
        assert word in draft_prompt, "口型白名单漏了 %r（词表必须由 LIP_MARKS 渲染）" % word
    for example in ('{"mark": "心声", "tone": ""}', '{"mark": "", "tone": "压低声音"}',
                    '{"mark": "咬牙"}', '{"mark": "内心独白"}', '{"mark": "", "tone": "愤怒地"}'):
        assert example in draft_prompt, "剧本正稿 prompt 少了正/反例 %s" % example
    assert "一次说全的硬规则" in draft_prompt, "剧本正稿 prompt 少了「一次说全的硬规则」清单"
    assert JSON_SYNTAX_RULE in draft_prompt, \
        "剧本正稿硬规则缺 JSON 语法（全角结构引号会让解析层直接失败）"
    assert "%d~%d" % SCENE_BEAT_RANGE in draft_prompt, \
        "节拍数没有走 SCENE_BEAT_RANGE：%r" % ("%d~%d" % SCENE_BEAT_RANGE,)
    assert "%d%%" % round(TONE_ANN_MAX * 100) in draft_prompt, \
        "语气注占比没有走 TONE_ANN_MAX：%r" % ("%d%%" % round(TONE_ANN_MAX * 100),)
    assert "%d 字" % LINE_CHAR_MAX in draft_prompt, \
        "单句字数没有走 LINE_CHAR_MAX：%r" % ("%d 字" % LINE_CHAR_MAX,)
    for voice_only in VOICE_ONLY:
        assert voice_only in draft_prompt, "硬规则清单漏了不出卡的声音源 %r" % voice_only
    for kind in ("character", "scene", "prop"):
        rules = asset_system_prompt_rules(kind)
        if kind == "scene":
            assert any("完整环境空间作为背景" in r for r in rules), kind
        else:
            assert any("纯白" in r or "#FFFFFF" in r for r in rules), kind
        if kind == "scene":
            assert not any("appearance_lock" in r for r in rules), "场景不该发英文外观锁"
            assert any("空间句" in r for r in rules), "场景要的是空间句，不是音色句"
        else:
            assert any("音色" in r for r in rules) or kind == "prop"
    # 端点要模型返回的键 = 落盘小标题 = preflight 查的字段，三件事必须一起分岔
    keys = {k: [j for j, _w in asset_json_keys(k)] for k in ASSET_BOARD}
    assert "voice_en" in keys["character"] and "appearance_lock" in keys["character"], keys
    assert "voice_en" not in keys["scene"] and "appearance_lock" not in keys["scene"], \
        "还在给场景发外观锁/音色句——它会污染主体定义块"
    assert "space_en" in keys["scene"] and "form_en" in keys["prop"], keys
    for k, ks in keys.items():
        assert len(ks) == len(set(ks)), "%s 的返回键有重复：%s" % (k, ks)
        sp = asset_system_prompt(k)
        for key in ks:
            assert key in sp, "%s 的 system prompt 没列出键 %r" % (k, key)
        assert ASSET_BOARD[k]["heading"] in sp and ASSET_MASTER[k]["heading"] in sp, k
        assert asset_lock_fields(k), k
    try:
        asset_system_prompt_rules("vehicle")
        raise AssertionError("未知资产类别应该抛错")
    except ValueError:
        pass
    try:
        asset_lock_fields("vehicle")
        raise AssertionError("未知资产类别 asset_lock_fields 应该抛错")
    except ValueError:
        pass
    # 小节名与解析正则同源：每种资产各渲染一块，解析器必须读得回来
    for k in ASSET_KINDS:
        blk = ("## %s：样例\n\n### %s（%s · 2048x1152 · 纯白）\n\n```text\n板上正文\n```\n\n"
               "### %s\n\n```text\n主图正文\n```\n\n"
               % (k, ASSET_BOARD[k]["heading"], ASSET_BOARD[k]["ratio"], ASSET_MASTER[k]["heading"]))
        for _field, heading, _jk in ASSET_LOCK_FIELDS[k]:
            blk += "### %s\n\n英文一句\n" % heading
        assert re.search(r"###\s+" + board_heading_re() + r"[^\n]*\n+```text\n([\s\S]*?)```", blk), k
        assert re.search(r"###\s+" + master_heading_re() + r"[^\n]*\n+```text\n([\s\S]*?)```", blk), k
        for _field, heading, _jk in ASSET_LOCK_FIELDS[k]:
            assert re.search(r"###\s+" + re.escape(heading), blk), (k, heading)
    # ── 写盘的标题 ↔ 读回来的字段名：两张表必须互指，否则补上去的锚点门查不到 ──
    for k, triples in ASSET_LOCK_FIELDS.items():
        for field, heading, _jk in triples:
            got = drama_format.lock_heading_field("### " + heading)
            assert got == field, "%s 的落盘标题 %r 读回来是 %r 栏，不是 %r" % (k, heading, got, field)
    assert ({f for t in ASSET_LOCK_FIELDS.values() for f, _h, _j in t}
            <= set(drama_format.LOCK_FIELDS)), "锁栏字段名不在 drama_format 的解析表里"
    # ── 图号类别：道具前缀实际写 PRP（`ledger.py:463`），只认 PROP- 会让每个道具失去默认画幅 ──
    # GRP 也在这张表里：群像卡要拿到 16:9 默认画幅、资产工坊要认出类别，前缀一掉就全条链失明。
    for code, want in (("PRP-001", "prop"), ("PROP-001", "prop"), ("SCN-002", "scene"),
                       ("CHR-003", "character"), ("GRP-004", "group"),
                       ("VOICE-001", "voice"), ("chr-001", "character")):
        assert drama_format.image_kind_from_code(code) == want, code
        assert drama_format.lock_kind_from_code(code) in ASSET_LOCK_FIELDS, code
    assert drama_format.image_kind_from_code("MAP-001") == ""
    assert drama_format.lock_kind_from_code("VOICE-001") == "character", "音色句挂在人物块，按人物查"
    # ── 派生纪律：谁生成骨架，谁的产物就必须是唯一写法 ──────────────────
    import build_assets
    import cast_lock
    import ledger
    gen = {
        "build_assets 人物状态版": build_assets._stub_char("CHR-001-S1", "叶飞·破损", delta=True),
        "build_assets 场景状态版": build_assets._stub_scene("SCN-002-S1", "宗祠·焚后", delta=True),
        "cast_lock 人物状态版": cast_lock.render_state("CHR-001-S1", "叶飞·破损", "CHR-001", "CHR"),
        "cast_lock 场景状态版": cast_lock.render_state("SCN-002-S1", "宗祠·焚后", "SCN-002", "SCN"),
        "ledger 接线单 ①c": ledger.WIRING_TMPL,
        "cast_lock 一致性句": cast_lock.CONSISTENCY_ZH,
    }
    for where, txt in gen.items():
        hit = SEED_PROMISE_RE.search(txt)
        assert not hit, "%s 还在承诺 seed（命中 %r）" % (where, hit.group(0))
        assert "参考图垫图" in txt or "reference image" in txt, \
            "%s 里没有唯一可执行的派生说法" % where
    for bad in (("", "character"), ("CHR-001", "vehicle")):
        try:
            derive_clause(*bad)
            raise AssertionError("derive_clause%s 该抛错却返回了" % (bad,))
        except ValueError:
            pass
    # ── 文档对账器自己也要有反例：它判绿可能是因为压根没读到文件 ──────────
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        os.makedirs(os.path.join(td, "references"))
        with open(os.path.join(td, "references", "prompt-feedback.md"), "w", encoding="utf-8") as f:
            f.write("派生就同 seed 生成。\n"
                    "接口没有 seed 参数，别再写「同 seed」。\n"
                    "直接投喂 H3：必须使用【独立母图（3:4 竖）+ 五官特写（1:1 方）】双图联合参考。\n")
        hits = doc_conflicts(td)
        assert len(hits) == 2, "文档对账器判据不对（应抓到承诺+双图各 1 条，实得 %d 条）：%s" % (len(hits), hits)
        assert hits[0][1] == 1 and hits[1][1] == 3, hits
        # 代码扫描也要有反例：没有 scripts/ 或正则写错时会静默全绿
        os.makedirs(os.path.join(td, "scripts"))
        with open(os.path.join(td, "scripts", "studio_server.py"), "w", encoding="utf-8") as f:
            f.write('MESSAGE = "全集净 44~50 秒"  # 旧口径\n' "OK = 52\n")
        with open(os.path.join(td, "scripts", "prompt_rules.py"), "w", encoding="utf-8") as f:
            f.write('HISTORY = "全集净 44~50 秒"\n')
        code_hits = [h for h in doc_conflicts(td) if h[0].startswith("scripts/")]
        assert [h[0] for h in code_hits] == ["scripts/prompt_rules.py", "scripts/studio_server.py"], \
            "代码扫描判据不对（应抓两个文件里真正写出的旧数字）：%s" % code_hits
    assert doc_conflicts() == [], "仓库文档与 prompt_rules 有冲突：\n%s" % "\n".join(
        "  %s:%d %s" % (r, n, h[:60]) for r, n, h, _w in doc_conflicts())
    print("✓ prompt_rules.py 自检通过（词表引用真源 / 判断位与契约同键 / "
          "分镜 prompt 不再索要整段英文正文 / 资产规则按类别分岔 / "
          "派生句五处生成器同写法 / 文档对账器有反例且当前全绿）")
    return 0


def main():
    import argparse
    ap = argparse.ArgumentParser(description="提示词规则单一真源")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--dump", choices=["storyboard", "h3", "character", "scene", "prop", "docs"])
    a = ap.parse_args()
    if a.dump == "storyboard":
        print(storyboard_system_prompt())
        return 0
    if a.dump == "h3":
        print(h3_rewrite_rules())
        return 0
    if a.dump in ("character", "scene", "prop"):
        print(asset_system_prompt(a.dump))
        return 0
    if a.dump == "docs":
        c = doc_conflicts()
        for rel, ln, hit, why in c:
            print("%s:%d  %s\n    └ %s" % (rel, ln, hit[:70], why))
        print("∅ 文档与规则冲突 %d 处" % len(c) if c else "✓ 文档与本模块无冲突")
        return 1 if c else 0
    return _selftest() if a.self_test else (print(__doc__) or 0)


if __name__ == "__main__":
    sys.exit(main())
