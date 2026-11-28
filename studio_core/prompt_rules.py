#!/usr/bin/env python3
"""prompt_rules.py — 提示词规则的单一真源：模型吃的 system prompt 由这里拼，不在端点里手打。

为什么进代码：`server` 里五条 system prompt 各写一份词表、时长区间与图槽预算，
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

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from studio_core import check_script # noqa: E402
from studio_core import check_dialogue # noqa: E402  台词拟人化词表的单一真源
from studio_core import chapter_budget # noqa: E402  全剧容量诊断的唯一换算入口
from studio_core import chapter_plan # noqa: E402  章节要素字段的单一真源
from studio_core import chapter_quota # noqa: E402  批次章数配额的唯一计算入口（QUOTA_MIN/MAX）
from studio_core import drama_format # noqa: E402  口型注/音色词表与锁栏标题的真源
from studio_core import prompt_grammar # noqa: E402  派生图纪律的叶子实现（本模块只 re-export）
from studio_core import shot_contract as sc # noqa: E402
from studio_core import video_model as video_model_rules # noqa: E402
from studio_core.limits import IMG_MAX, SEG_SEC_MIN, SEG_SEC_MAX, LINE_CHAR_MAX  # noqa: E402

# ── 数字只从这里读，别在 prompt 文本里重述 ──────────────────────────────
SIZE_WORDS = sorted(check_script.SIZE_TO_CLASS)              # 景别词表（剧本镜头行第一段）
ANGLE_WORDS = list(check_script.ANGLE_WORDS)                 # 机位/角度词
MOVE_WORDS = sorted(sc.MOVE_EN)                              # 运镜词（渲染成官方 motion 句）
FACING_KEYS = sorted(sc.FACING_EN)                           # 朝向枚举
LIP_MARKS = tuple(w for w, _s in drama_format.LIP_MARKER)    # （画外）（心声）（电话）…
VOICE_ONLY = sorted(drama_format.VOICE_ONLY)
NO_FACE_SIZES = list(sc.NO_FACE_SIZES)
SLOT_NAMES = list(sc.REQUIRED_SLOTS)
SHOT_DUR = (SEG_SEC_MIN, SEG_SEC_MAX)
# 兼容别名：默认档（seedance20）的段长 / 段内镜数区间。
# **判定禁止引用**——所有段长判定一律 `video_model.segment_rule(当前模型)`；
# 这两个常量只留给既有调用点与文档展示，语义已收窄为「默认档快照」。
SEG_DUR = video_model_rules.segment_dur_range(video_model_rules.DEFAULT_VIDEO_MODEL)
# ── 时长口径：只转发真源，本模块不写第二组数字 ──────────────────────────────
# 旧 60~180 秒硬区间与 90 秒默认值（EP_SECONDS_DEFAULT/MIN/MAX）随拆分口径
# 一起退役：`chapter_budget.normalize_target_seconds` 只做数值清洗（脏值退 0），
# 镜数、镜头时长合计、写作目标、字数软护栏全部按**传入的该章秒数**派生
# （真源在 `chapter_budget` 与 `check_script`）；没有显式秒数时区间函数退回
# check_script 的内部自洽口径，本模块不再持有任何全局默认时长。


def norm_seconds(seconds=None):
    """任意输入 → 该章目标秒数（纯数值清洗；唯一入口 `chapter_budget.normalize_target_seconds`）。

    提示词渲染的秒数必须与门禁判的是同一个值，所以这里只转发真源，
    不再补 90 秒之类的默认值——缺省口径由 check_script 的区间函数自己兜。
    """
    return float(chapter_budget.normalize_target_seconds(seconds))


def shot_total_range(seconds=None):
    """单章镜头时长合计的合法区间（真源 `check_script.shot_total_range`）。"""
    fn = getattr(check_script, "shot_total_range", None)
    return tuple(fn(seconds)) if fn is not None else tuple(check_script.SHOT_TOTAL_RANGE)


def shot_min_for(seconds=None):
    """单章最少镜数（真源 `check_script.shot_min_for`）。"""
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


# 默认档快照：既有调用点（tests / server / pipeline_spec）仍按模块常量读。
# 语义已收窄为「默认单章口径的快照」，**判定一律走上面的派生函数**，别再用常量判秒。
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
# 校验方（server.script_draft_diagnostics）只读这里，提示词也用这两个值格式化；
# 任一处想改节拍门槛，都必须同时改这里，否则模型照着提示词写、门却照样判死。
SCENE_BEAT_RANGE = (3, 5)

# 动作拍容量与打戏场配额：文戏仍按 SCENE_BEAT_RANGE，含打斗的场放宽到
# FIGHT_SCENE_BEAT_RANGE——打戏靠回合推进，拆成多个 3~5 拍的文戏小场会把回合切碎。
# 2.5 秒/拍只用于校验「一章动作拍数够不够」，不是压内容的配额。
ACTION_BEAT_SECONDS = 2.5
FIGHT_SCENE_BEAT_RANGE = (8, 12)

# 动作白名单：剧本层只让模型写这些可生成的身体动线（与动作重复检测
# `action_repeat.ATTACK_VERBS` 同一套词），精巧动作一律列入禁写。
ACTION_VERBS = ("劈", "砍", "刺", "挡", "格", "撞", "推", "拽", "绊", "扑",
                "翻", "滚", "跃", "退", "挥", "砸", "扫", "挑", "捅", "斩")
PRECIOUS_ACTIONS = ("指尖点穴", "睫毛一颤", "瞳孔骤缩", "眉梢一挑")

# ── JSON 语法硬规则：规划 / 剧本 / 分镜三处共用同一句，避免三份文案各自漂移 ──
# 2026-11-10 真实失败：规划模型把整篇 JSON 的结构引号写成中文全角引号
# （`“state_changes”: [`），解析层当时只补括号/尾逗号，直接抛错 → 整次规划失败、
# 用户看不到任何清单。解析层已加「全角→半角」受控恢复，提示词侧仍要把话说明白：
# 结构引号只用半角，值内部要引号就用中文单引号，别拿全角双引号替代结构引号。
JSON_SYNTAX_RULE = (
    "**JSON 语法**：必须使用**半角双引号 `\"`** 作为键与字符串的引号，"
    "**禁止使用中文全角引号 `“ ”`**；字符串内部的引号用中文引号 `‘’` 可保留，"
    "但不要用它替代结构引号。"
)


def speech_chars(seconds=None):
    """本章台词字数区间：`秒 × 字/秒 × 占比`——门算的就是这个式子，别在 prompt 里另写一组数。

    旧版「剧目架构」prompt 写死「对白配额 100~135 字」「全剧净时长 44~50 秒」，
    而后者的下限比 `check_script.SHOT_TOTAL_RANGE` 的 52 秒低：模型照 prompt 写完，
    剧本门必 FAIL。数字只要有一个来源，另一个来源就是错的。
    """
    sec = norm_seconds(seconds)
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
    """区间写法：唯一实现在 check_script.fmt_range，这里只转引（server 经本模块调用）。"""
    return check_script.fmt_range(lo, hi, unit)


def _segment_teaching(rule, seconds=None):
    """段长 / 段内镜数教法 → (段长句, 排段建议句)。

    `seconds` 是**该章**目标时长（纯数值清洗，无全局默认）。排段建议里的
    「N 秒按几段排」必须按该章时长渲染：`%g` 格式化 60.0 仍是 `60`，
    所以 **60 秒时输出与改造前逐字一致**（保留既有测试的保护意图）。

    数字全部来自 `SegmentRule` 字段（不写第二组字面量）：
    - 2.0/H3：非尾段精确 `target_seconds`，尾段允许平台下限到目标秒数；
    - 2.5 档：`每段 25~30 秒（下限 12 秒、上限 30 秒），每段 5~10 镜`，
      排段建议明确「避免 16~24 秒的碎段、段数越少越好」。
    """
    sec = norm_seconds(seconds)
    dur = _fmt_range(rule.min_seconds, rule.max_seconds, " 秒")
    shots = "%d~%d 镜" % (rule.shot_min, rule.shot_max)
    if rule.target_seconds is not None:
        head = ("非尾段每段精确 %g 秒（产品固定生成目标；平台允许 %s），每段 %s；"
                "整章尾段可 1~%d 镜"
                % (rule.target_seconds, dur, shots, rule.shot_max))
        layout = ("%g 秒约按 %d 段排；非尾段必须精确 %g 秒，尾段允许 %g~%g 秒；"
                  "不为凑时长注水，允许一个生成段跨场景，但镜行必须写明确转场"
                  % (sec, max(1, int(sec / rule.target_seconds + 0.5)),
                     rule.target_seconds, rule.min_seconds, rule.target_seconds))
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

    镜数与镜头时长合计按该章 `seconds` 派生：写在这一章的语法说明必须和该章的
    门禁同一个数，否则长章照着短章的区间写、门照样判 FAIL。
    """
    lo, hi = shot_total_range(seconds)
    return ("【镜 N】<景别> ｜ <运镜>[ ｜ <机位/角度>] ｜ <时长>\n"
            "  · 景别只能填：%s\n"
            "  · 运镜只能填：%s\n"
            "  · 机位/角度可选：%s\n"
            "  · 时长 %s，单章 ≥%d 镜、镜头时长合计 %s"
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
    """重新分镜端点：模型只许填「这一章拍什么」——剧本语法 + 六个判断位。

    旧版在这里要模型直接产 `h3_continuous_prompt`（整段英文提示词），再用正则盖掉
    `[detailed_description]`——那是「模型写不得台词句/镜行」这条纪律的反面。

    `video_model=None` → 默认档（2.0/H3：非尾段精确 15 秒、尾段允许 4~15 秒）；
    传入 2.5 档时教「每段 25~30 秒、下限 12 秒、避免 16~24 秒碎段、每段 5~10 镜」。
    时长口径：`target_duration` 是该章目标秒数（纯数值清洗，无全局默认）；镜头时长合计、
    最少镜数、写作目标、台词配额、段排布**全部按它派生**，与该章的剧本门同源。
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
        "【时长与分段】单章目标 %s、镜头时长合计 %s、≥%d 镜；"
        "%s；"
        "台词总量 %d~%d 字（%s）。"
        "镜头时长合计必须落在硬门 %s内（超出即剧本门 FAIL，不是可选项）：每镜 %g~%g 秒，"
        "单章镜头数不少于 %d 镜（下限 %g 秒；写作目标是 %s，不是门禁，按目标排镜；"
        "硬门仍允许 %s）；%s；"
        "一拍动作可拆成起/中/止多个镜头（多镜不等于多拍）；"
        "反应镜头、空镜头、转场镜头不占台词配额。输出前逐段自查镜头 dur 之和是否符合段头秒数，"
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
        '  "title": "本章标题（≤16 字；打戏章写「（打戏）」）",\n'
        '  "hook": "章末钩子一句，放在本章最后",\n'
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
           _fmt_range(tot_lo, tot_hi, " 秒"), SHOT_DUR[0], SHOT_DUR[1], min_shots,
           tot_lo, _fmt_range(tgt_lo, tgt_hi, " 秒"),
           _fmt_range(tot_lo, tot_hi, " 秒"), seg_layout,
           SPEECH_RATE, SPEECH_RATE, SHOT_DUR[1], SHOT_DUR[0],
           shot_line_grammar(sec), dialogue_line_grammar(),
           "\n".join("  · %s：%s" % (k, SLOT_RULES[k]) for k in SLOT_NAMES)
           + ("\n  · 段末镜另填 end_frame：%s" % END_FRAME_RULE),
           "、".join(NO_FACE_SIZES))
    )




_SCRIPT_CLAIM_LABELS = (
    ("entering_state", "进入状态"),
    ("goal", "本章目标"),
    ("opposition", "阻力"),
    ("first_strategy", "首次策略"),
    ("turn", "转折"),
    ("local_payoff", "局部兑现"),
    ("exit_state", "出口状态"),
    ("next_chapter_first_action", "下一章第一个动作"),
    ("hook", "章末钩子"),
)


def chapter_script_staged_rules(*, plan_item: Optional[Dict[str, Any]] = None,
                                target_duration=None) -> str:
    """六阶段编剧链在**剧本阶段**的兑现规则——追加在 user 提示词。

    与章节卡成对：规划阶段把契约写进章节卡，剧本阶段必须
    把同一份契约逐项演出来。实测事故是「章节卡写满了、正文只有 414 字 / 2 场 /
    62 字台词」，原因正是剧本提示词只把章节卡当 JSON 贴在前面、没有逐项要求兑现，
    也没有给出可核对的正文预算下限。

    为什么不改 system prompt：v3 净稿 system prompt 是极简骨架（C-SCRIPT-PROMPT-V3@1），
    这些兑现规则追加在 user 里，不占 system 篇幅。追加在 user 既覆盖引擎生成，
    也覆盖导出给外部模型的整稿路径。
    """
    sec = norm_seconds(target_duration)
    speech_lo, speech_hi = speech_chars(sec)
    item = plan_item if isinstance(plan_item, dict) else {}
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
    claim_text = "\n".join(claims) if claims else "  - （章节卡未给出契约细节，按原文完整事件链写足）"
    plot_points = item.get("plot_points")
    plot_text = ""
    if isinstance(plot_points, list) and [p for p in plot_points if str(p or "").strip()]:
        plot_text = ("\n【本章情节点（章节卡已登记，逐一落成可见动作 / 对白）】\n"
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
        "\n\n【六阶段契约 · 本章必须逐项演出来（不是审稿说明）】\n"
        "下面每一条都必须在正文里有一个可拍见的动作或一句对白兑现。"
        "⛔ 禁止把本章目标/爽点停留在设定层面：每一项都要在 beats 里实际演出；"
        "⛔ 禁止写成「随后发生了一场冲突」「两人关系恶化」这类摘要句。\n"
        "%(claims)s%(plot)s%(causality)s%(transition)s\n\n"
        "【正文密度下限（对齐章节卡的情节点设计）】\n"
        "① 本章目标 %(sec).0f 秒，台词合计不少于 %(speech_lo)d 字、"
        "按 %(speech_lo)d~%(speech_hi)d 字排布；实测 414 字正文 / 62 字台词的稿子"
        "一律视为没写完，不要交。\n"
        "② 本章不少于 %(points)d 个情节点（一次意图变化 / 关系变化 / 信息翻转），"
        "每 15 秒至少一个；原文里每个有信息的段落都要落成动作或对白，"
        "⛔ 不得用「略过」「一笔带过」「其余同理」压缩原文。\n"
        "③ 每场 %(beat_lo)d~%(beat_hi)d 个节拍，且场面价值必须真变化（在场内 beats 中演出来）；"
        "相邻两场之间用动作桥 / 空镜叙事 / 声音桥承载新信息，"
        "⛔ 禁止只靠「随后 / 接着 / 不久后」硬接。\n"
        "④ 人物为什么这么做（利害、人情世故、上下文凭据）要在对白或动作里给出，"
        "⛔ 禁止「按常理应该如此」式设定交给观众或下游模型自补。\n"
        "⑤ 章末钩子必须是具体行动、证据、到场或关系变化带来的新问题，"
        "并与「下一章第一个动作」接得上；⛔ 禁止突然黑屏、半句话截断、重复上一章。\n"
        "【交付纪律】按结构整批写完，不要写「同上」「其余同理」「省略若干条」；"
        "正文长度不够时补可见动作与对白，不是补形容词，也不是补审稿说明。"
    ) % {"claims": claim_text, "plot": plot_text,
         "causality": causality_text, "transition": transition_text,
         "sec": sec, "speech_lo": speech_lo, "speech_hi": speech_hi,
         "points": 5, "beat_lo": SCENE_BEAT_RANGE[0],
         "beat_hi": SCENE_BEAT_RANGE[1]}



def chapter_plan_system_prompt() -> str:
    """按章直出的「章节要素提取」system prompt（C-SKILL@1 提示词真源）。

    拆分 agent（boundaries 七问 / 三层理由 / accept-reject / 容量提示）随
    旧「一章拆多份」口径一起退役：章号来自章节目录，模型不再决定切分，
    只对**单章原文**提取 ChapterPlanItem 的要素字段。提取失败的章 →
    条目字段留空、plan status="draft"，由 build_fallback_plan 兜底，不许编造。
    """
    return (
        "你是短剧总编剧兼故事编辑。输入是**一章**小说原文（章号由系统给定），"
        "你的唯一任务是为这一章提取章节规划要素。只输出符合 JSON object 的"
        "结构化结果，不输出 markdown 或解释。\n\n"
        "【忠实原文，不虚构】所有要素必须来自本章原文：原文没有的反转、人物、"
        "能力、证据、胜负一律不写；提炼是压缩，不是创作。找不到依据的要素宁可"
        "留空字符串，也不要编造；⛔ 不得新增身份、能力、伏笔或结局。\n\n"
        "【要提取的字段（与章节计划条目 ChapterPlanItem 对齐）】\n"
        "  · `title`：本章标题（≤16 字；原文有章节名就照它提炼，不发明新名字）。\n"
        "  · `summary`：本章剧情梗概（主角做了什么、局势怎么变、章末停在哪）。\n"
        "  · `entering_state`：本章开始时的人物处境/关系/局面（它承接上一章的出口，"
        "只描述原文给定的状态）。\n"
        "  · `goal`：主角在本章想要达成什么（主动目标，不是氛围描述）。\n"
        "  · `opposition`：谁/什么在挡（具体的人、规则、事件，不写「命运」「天意」"
        "这类空词）。\n"
        "  · `first_strategy`：主角面对阻力打出的第一招（可见的行动，不是打算）。\n"
        "  · `turn`：反制/换策——局面如何变化、主角被迫怎么调整。\n"
        "  · `hook`：章末钩子一句（观众看完本章具体等什么；必须是具体行动、证据、"
        "到场或关系变化带来的新问题；⛔ 禁止突然黑屏、半句话截断、重复上一章）。\n"
        "  · `state_changes`：本章发生的**不可逆状态变化**列表，每条 "
        "`{ordinal: 从 1 起的序号, change: 变化前→变化后, evidence: 原文依据短句, "
        "hook: 由此产生的等待问题}`；情绪波动、短暂冲突、可撤回的威胁都不算"
        "状态变化，不要凑数。\n\n"
        "【输出纪律】\n"
        "%s\n"
        "  · 只输出上面列出的键，不要额外加键；提取不出来就写空字符串，"
        "`state_changes` 写空数组——不要用「同上」「其余同理」「格式参照前文」"
        "代替任何一条，也不要虚构内容充数。\n"
        "  · `evidence` 引原文短句，不写「原文有交代」这类空指。\n\n"
        "【返回 JSON】\n"
        "{\n"
        '  "title": "<本章标题>",\n'
        '  "summary": "<本章剧情梗概>",\n'
        '  "entering_state": "<本章开始时的状态>",\n'
        '  "hook": "<章末钩子一句>",\n'
        '  "goal": "<主角本章目标>",\n'
        '  "opposition": "<具体阻力>",\n'
        '  "first_strategy": "<首次策略>",\n'
        '  "turn": "<反制/换策>",\n'
        '  "state_changes": [{"ordinal": 1, "change": "<变化前→变化后>", '
        '"evidence": "<原文依据>", "hook": "<由此等待什么>"}]\n'
        "}"
        % JSON_SYNTAX_RULE
    )


def _script_beat_granularity_rule():
    """节拍粒度规则（v2 整稿使用）：一拍一个可拍见动作/对白反应，超了拆场不砍戏。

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
        "动作拍按时长估算：每拍约 %(beat_sec)g 秒，用它校验一章的动作拍数是否够。"
    )


def _script_writing_core():
    """写戏共享核心（B4 双层交付）：契约/覆盖/时长/口语/括号注五块。

    v2 整稿提示词使用这一份模板，渲染字典由调用方统一 `%` 渲染。
    （v3 净稿不再复用本模板——净稿骨架冻结于 C-SCRIPT-PROMPT-V3@1，
    本函数保留作为 v2 整稿链路与 v3 措辞的素材来源。）
    """
    return (
        "【本章契约优先】用户输入会提供本章的章节计划条目与本章原文切片。"
        "只写本章原文覆盖的事件，不跨越到下一章；先完成进入状态→目标/阻力→首次策略→反制与换策→"
        "局部兑现→出口压力的完整状态变化；场次数与节拍密度从项目节奏参数读取，"
        "不能擅自套用固定拍数。\n"
        "【内容覆盖】逐段对照本章原文切片："
        "原文的每一段都要在剧本里有对应的动作或对白；允许拆分/合并句子、允许 verbatim"
        "（**verbatim 只给对白**；动作段落不得照抄原文的概括句——「反复挥动长剑」「用力斩击」"
        "「两人激战」这类是摘要，必须拆成可见的动作链），"
        "但不得新增信息、也不得整段不写，不许为省字数腰斩剧情；"
        "台词与动作行把内容写满写透，不能编造对白凑台词量。\n"
        "【时长为结果】台词字数**不设上限**：本章分到的原著内容全部转译，**不得删减**、"
        "不许只写摘要、不许为凑时长腰斩。"
        "本章约 %(speech_lo)d 字台词只是**下限提醒**（内容偏少的自查线），**不是上限，也不是配额**。"
        "写完按「台词字数 ÷ %(rate)g 字/秒 + 动作镜头的自然时长」估算本章实际时长，"
        "时长是写完后的**结果**，不设硬区间、不与相邻章合并或拆分。"
        "若估算时长偏短：先回到原文逐段对照，"
        "检查是不是漏写了原文内容；确实写全了才提示「内容偏少」。"
        "最多 3 个场景只是默认建议，每场必须有目标与阻碍，主角每章必须发生位置/关系/信息上的位移。"
        "动作写现在时、可看见或可听见；禁止‘他很生气/她意识到/气氛紧张/开始争吵’等不可拍总结。"
        "单句台词不超过 %(line_max)d 字，括号注写法见下文的 mark/tone 分工，别滥用语气注。\n\n"
        "【台词像人说的（生成供给，不是第二道门禁）】\n"
        "  · 句子要短：单句 ≤%(line_max)d 字；一句话超过 %(long_min)d 字就在中间留一处停顿"
        "（逗号/顿号/破折号），别一口气念到底。\n"
        "  · 一段对话（同一场景）别整段一个语气颗粒都没有：按人物与场合给句尾或垫词"
        "（啊/吧/呢/嘛/哦/嗯），但**绝不为了凑字数堆语气词**——字数靠内容，不靠助词。\n"
        "  · 称呼随关系与场合走：同一关系阶段的称呼要稳定，跨章别漂移；要变必须有事件触发，"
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


def chapter_script_draft_system_prompt(target_duration=None):
    """第一阶段：证据驱动的剧本正稿，不生成镜头。

    这一阶段故意要求模型先交「改编分析」再交场次稿。旧提示词只要 scenes/beats，
    模型很容易把小说压成剧情摘要；v2 的字段会被 server 做结构与出处校验，
    并作为后续 fidelity/分镜阶段的交接资料。

    `target_duration` 是本章目标时长（请求体显式值，纯数值清洗，无全局默认，
    由调用方解析好再传入）：`speech_chars(target_duration)` 只用来渲染**台词字数下限提醒**
    （`speech_lo`），不渲染上界——上界会让模型把「本章最多写多少字」当成配额，
    进而为凑时长腰斩原著内容。时长是写完台词后的**结果**（`check_script.
    estimated_seconds_for_script` 反算），不是压内容的约束。

    括号注是最常写错的一栏：`mark` 只标口型、`tone` 只标语气，两者各占一个括号位、
    可以同时填写（口型注在前、语气注在后）。
    词表、字数、节拍数与占比全部从上面的常量格式化进来（`LIP_MARKS` / `SCENE_BEAT_RANGE` /
    TONE_ANN_MAX / `LINE_CHAR_MAX` / `VOICE_ONLY`），提示词里不再手写第二组数字。
    """
    sec = norm_seconds(target_duration)
    # 只取下限：上界一旦渲染进 prompt，模型就会把它当「最多写多少字」的配额。
    speech_lo = speech_chars(sec)[0]
    # 注意：共享核心用 + 拼接后，整个拼接必须先于 % 求值——外层括号把 concatenation
    # 圈成一整串再统一渲染（% 优先级高于 +，少圈一层就会只渲染最后一段）。
    return (
        "你是中国微短剧总编剧兼改编审校。把输入的小说原文改写成一章可审核的剧本草稿，"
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
        '  "title": "本章标题（1~16 字）",\n'
        '  "summary": "本章剧情梗概（包含主角动作、局势变化、章末问题）",\n'
        '  "chapter_intent": {"promise": "观众本章得到的爽点/情绪/信息", '
        '"protagonist_goal": "主角本章要达成什么", "antagonist_pressure": "谁/什么阻挡", '
        '"turn": "局势怎样改变", "hook_question": "结尾必须回答的问题"},\n'
        '  "source_map": [{"id": "S1", "quote": "原文第一句连续短引文", "location": "章节/段落或行号", '
        '"role": "dialogue/action/fact/character/prop"}, '
        '{"id": "S2", "quote": "原文另一句连续短引文", "location": "章节/段落或行号", '
        '"role": "dialogue/action/fact/character/prop"}],\n'
        '  "characters": [{"name": "角色名", "role": "主角/对手/配角", "goal": "本章目标", '
        '"obstacle": "阻力", "arc_state": "出场前→出场后", "visual_anchor": "原文可见外观/道具", '
        '"voice_profile": "可执行音色", "source_refs": ["S1"]}],\n'
        '  "adaptation_log": [{"source_refs": ["S1"], "operation": "retain/compress/merge/move/omit", '
        '"reason": "为何这样改"}],\n'
        '  "relationship_deltas": [{"from": "角色A", "to": "角色B", "before": "场前关系/权力", '
        '"after": "场后关系/权力", "source_refs": ["S1"]}],\n'
        '  "props_threads": [{"name": "道具或伏笔", "state_before": "场前状态", '
        '"state_after": "场后状态", "payoff_status": "introduced/advanced/paid/unresolved", '
        '"source_refs": ["S1"]}],\n'
        '  "open_questions": [{"question": "尚未回答的问题", "owner": "后续章/角色", '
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
        '"trigger": "最后一个可见动作或信息", "question": "观众必须点下一章的问题", "source_refs": ["S1"]}\n'
        "}\n\n"
        "【输出前自检】source_refs 必须存在于 source_map；quote 必须从原文**逐字复制**、"
        "是原文连续片段——不得把主语换成代词（如把「叶飞」写成「他」）、不得改标点、"
        "不得缩写，宁可整句复制；"
        "节拍数与 action/dialogue 配比见下面硬规则；"
        "相邻节拍不得重复；钩子必须带新信息缺口，不能只写‘他愣住了’；"
        "本章原文之外的事件必须进入 adaptation_log 的 omit 或 open_questions，不得偷偷补写。\n\n"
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
        "  8. `schema_version` 必须为 2，且下列键一个都不能少：`source_map`、`chapter_intent`、"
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
        "  15. 动作拍不写外观、不用概括词顶替动作：服装、发型、容貌只在角色本章首次出场用一个短句交代，"
        "其余动作拍只写身体和物件怎么动；禁止用「反复 / 不断 / 猛烈 / 用力 / 激烈 / 坚不可摧」"
        "这类词代替具体动作。\n"
        "  16. 人物持久体征与动作继承铁律：若用户输入 story_context 的"
        "「人物持久特征与当前状态台账」标明角色具有跨章物理/步态/感官/语言特征"
        "（如左腿微跛、拄木拐、失明、失语、口吃、左撇子、未愈伤痕），"
        "只要本章原著出现该角色对应行为（如走动、起身、举物、对视、说话），"
        "动作拍与台词标注必须忠实落地可见身体力学描写"
        "（例：「拖着微跛的左腿走向桌前」；失语者只写手势与神态，严禁写张口台词）。"
        "这属于延用前章已确立的角色档案真值，并非新增剧情；"
        "保真清单 source_map 的 quote 仍只逐字引用本章原著正文，严禁编造出处句。\n"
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
        "speech_lo": speech_lo,
        "rate": SPEECH_RATE,
        "json_rule": JSON_SYNTAX_RULE,
    }


def chapter_script_clean_system_prompt(target_duration=None) -> str:
    """第一阶段·净稿（v3）：单一「小说改写成剧本」模式的极简 system prompt。

    web script_draft 的唯一 system 来源，与 CLI 净稿链同一真源。**无参调用返回
    插槽模板**（``{{target_seconds}}`` / ``{{speech_lo}}`` / ``{{speech_hi}}``），
    由 ``prompt_registry.render_prompt_ex`` 按本章真实秒数渲染——旧行为是注册时
    无参渲染成「0 秒 / 0~0 字」并固化进字符串，模型收到的长度信号是 0，与 user
    消息里的「476 秒」互相矛盾。v3 取代旧版约 3200 字长文：无重复、无空承诺、
    角色定位准确——只承诺系统真正注入的输入（原文切片 + 前情账）；JSON 语法
    规则全文只出现一次；「秒→字数」一律经 `speech_chars` / `SPEECH_RATE` 派生，
    不手写第二组数字。结构骨架冻结于 C-SCRIPT-PROMPT-V3@1：角色 → 输入说明 →
    写作纪律三小节（改写边界 / 可见动作 / 台词口语）→ 返回结构 → 硬约束清单。
    """
    if target_duration is None:
        sec = "{{target_seconds}}"
        speech_lo, speech_hi = "{{speech_lo}}", "{{speech_hi}}"
    else:
        sec_num = norm_seconds(target_duration)
        sec = "%.0f" % sec_num
        _lo, _hi = speech_chars(sec_num)
        speech_lo, speech_hi = str(_lo), str(_hi)
    return (
        "你是小说改编剧本师，把小说原文改写成短剧剧本。只输出纯 JSON，"
        "不要 markdown 或解释。\n\n"
        "【输入】本章原文切片与前情账，本章参考时长 %(sec)s 秒。"
        "本章开场必须接住前情账里的上章出口，上一章的最后变化直接触发本章第一动作。"
        "只写剧本正文：不写景别、运镜、镜号与出处台账键。\n\n"
        "【改写边界】只写原文有的事实，不发明原文没有的反转、钩子、爽点或人物；"
        "冲突时裁决顺序：原文事实 > 章节规划 > 本稿；禁止自由新增身份、能力、证据、"
        "胜负或结局。对白可微调口语，但不改事实与情节顺序。\n\n"
        "【可见动作】动作写现在时，只写摄影机拍得到的样子；禁用循环词"
        "（不断、一直、反复、连续、又一次、再一次、继续），"
        "同一动作重复时写出可见差异。判据：动作要在生活视频里常见——"
        "上船、坐下、递东西、点头、抱紧放心写；用工具挡住某物、微表情、"
        "以寸计的位移、比喻性画面改写或删，戏剧信息靠常见动作的组合与时机给。\n"
        "正例：叶飞把剑提到肩后，腰一拧，剑刃斜劈进紫竹第三节，竹皮裂开白口，他退出半步。\n"
        "反例：叶飞反复挥动长剑，用力斩击。\n\n"
        "【台词口语】单句台词不超过 %(line_max)d 字；一句话超过 %(long_min)d 字"
        "就在中间留一处停顿；少用书面虚词（是否、因此、然而、由于这类），"
        "换成口语说法。带 `tone` 的台词句数不超过 %(tone_pct).0f%%。\n\n"
        "【返回结构】只输出下列键，每一项都要在 scenes 的 beats 里实际演出：\n"
        "{\n"
        '  "title": "本章标题（1~16 字）",\n'
        '  "scenes": [{"name": "地点 · 日/夜 · 内/外", '
        '"beats": [{"type": "action", "text": "可拍见的动作"}, '
        '{"type": "dialogue", "speaker": "林晚", "mark": "", "tone": "压低声音", '
        '"text": "你走吧"}, '
        '{"type": "action", "text": "对方的可见反应"}]}, …],\n'
        '  "hook": {"trigger": "最后一个可见动作或信息", "question": "观众必须点下一章的问题"}\n'
        "}\n\n"
        "【硬约束】交付前逐条对照，任一条不满足即不合格：\n"
        "  1. `mark` 只能是空字符串或这 %(lip_count)d 个口型注之一：%(lip_words)s；"
        "情绪与语气一律写 `tone`，不许写进 `mark`。\n"
        "  2. `mark` 与 `tone` 各占一个括号位，口型注在前、语气注在后。\n"
        "  3. 说话人必须是原文人物；只有这些不出卡的声音源可直接当说话人："
        "%(voice_only)s。\n"
        "  4. `title`、`scenes`、`hook` 一个都不能少；`hook` 必须同时含 `question`、`trigger` 两个键；"
        "对白拍 speaker/text 必填、动作拍 text 必填。\n"
        "  5. %(json_rule)s\n"
        "  6. 台词合计约 %(speech_lo)s~%(speech_hi)s 字是参考线不是配额，不注水不删戏。\n"
    ) % {
        "sec": sec,
        "speech_lo": speech_lo,
        "speech_hi": speech_hi,
        "line_max": LINE_CHAR_MAX,
        "long_min": check_dialogue.LONG_SENTENCE_MIN,
        "lip_count": len(LIP_MARKS),
        "lip_words": "/".join(LIP_MARKS),
        "tone_pct": TONE_ANN_MAX * 100,
        "voice_only": "、".join(VOICE_ONLY),
        "json_rule": JSON_SYNTAX_RULE,
    }


def script_draft_user_template():
    """script_draft 的 user 模板唯一真源（C-BIBLE-INJECT@1）。

    {{story_context}} 槽位于原文块（【参考原著小说切片】）之前；跨章上下文
    的段落标题与分隔空行由注入值自带，槽位本身不携带任何静态文字——空值
    渲染与「无圣经项目」的旧模板逐字一致（零附加），非空渲染时前情账与
    圣经摘要段出现在原文块之前。
    """
    return (
        "请为第 {{chapter}} 章生成短剧剧本。\n\n"
        "{{story_context}}"
        "【参考原著小说切片】：\n"
        "{{source_text}}\n\n"
        "【制作指标】：\n"
        "- 本章参考时长：{{target_seconds}} 秒\n\n"
        "【常见病自查】交付前对照：广播剧（整场只有台词，两三句台词要插一拍动作）；"
        "文学病（伸篙一挡、睫毛颤这类精巧动作）；开场死画面（第一拍是静物特写，"
        "钩子要在运动中给）；注水（寒暄让茶占戏，删）；演讲癖（一人连说四句，"
        "拆给对手或用动作打断）；全知病（台词把信息说尽，台词只说三分）。"
    )


def chapter_script_editorial_system_prompt():
    """第二阶段·出处台账（B4 双层交付）：对着只读净稿补证据层，不改戏。

    输入是写定的剧本正文 + 本章完整原文；输出只有台账键。逐场逐拍回指用
    scene_refs（1 起序号）表达，由 script_editorial.merge_editorial 写回正文——
    「剧本只读」是结构隔离（模型根本碰不到 scenes），不是口头约定。
    """
    return (
        "你是微短剧改编审校。输入是一章已经写定的剧本正文（只读）和它的原著证据。"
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
        '  "characters": [{"name": "角色名", "role": "主角/对手/配角", "goal": "本章目标", '
        '"obstacle": "阻力", "arc_state": "出场前→出场后", "visual_anchor": "原文可见外观/道具", '
        '"voice_profile": "可执行音色", "source_refs": ["S1"]}],\n'
        '  "adaptation_log": [{"source_refs": ["S1"], "operation": "retain/compress/merge/move/omit", '
        '"reason": "为何这样改"}],\n'
        '  "relationship_deltas": [{"from": "角色A", "to": "角色B", "before": "场前关系/权力", '
        '"after": "场后关系/权力", "source_refs": ["S1"]}],\n'
        '  "props_threads": [{"name": "道具或伏笔", "state_before": "场前状态", '
        '"state_after": "场后状态", "payoff_status": "introduced/advanced/paid/unresolved", '
        '"source_refs": ["S1"]}],\n'
        '  "open_questions": [{"question": "尚未回答的问题", "owner": "后续章/角色", '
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
        "  6. `adaptation_log` 非空：说明本章对原文 retain/compress/merge/move/omit 的依据；"
        "本章原文之外被略去的事件标 omit。\n"
        "  7. `relationship_deltas`、`props_threads`、`open_questions` 没有内容时填 []。\n"
        "  8. `hook_source_refs` 非空，回指章末钩子依据的原文。\n"
        "  9. %(json_rule)s\n"
    ) % {
        "voice_only": "、".join(VOICE_ONLY),
        "json_rule": JSON_SYNTAX_RULE,
    }


def script_refine_system_prompt(target_duration=None):
    """按人工意见精修：净稿 v3 原样复用，只加精修边界。

    输出结构与第一阶段净稿同构（另加 revision_notes），因此结构校验、修复轮、
    续写、出处台账整条链不用改一个字。权威顺序与「一次意见只出一个版本」由
    script_refine.refine_messages 的 user 消息给出，这里只声明角色与边界。
    """
    return chapter_script_clean_system_prompt(target_duration) + (
        "\n【精修边界】本次不是从零写稿：用户看过当前剧本后写下了具体修改意见，"
        "你以输入的当前剧本为基底，只处理这些意见。"
        "未被点名的场次、节拍与台词逐字保留；简单意见局部精修，牵动因果的可以整场重写，"
        "但不得改变原小说事实、锁定章节卡承诺的局部兑现与钩子。"
        "意见与上游事实冲突时以上游事实为准：不得为了满足意见编造原文没有的"
        "反转、身份、证据或救援，也不得让人物违反锁定IP。"
        "每次只产生这一个正式版本，改完即停，等用户重新审核。"
        "在净稿结构之外多带一个键：\"revision_notes\": [\"逐条对应用户意见：已改什么／"
        "为什么没改；没改的必须写明冲突的上游事实与替代处理\"]。"
        "除 revision_notes 外不要带任何台账键（source_map/characters/source_refs 等），"
        "出处台账仍由下一阶段对着你写定的正文补齐。\n"
    )


def h3_rewrite_rules():
    """给「重生成某段/整章 H3」用的规则句（那些端点仍要模型填判断位，不许产整段正文）。"""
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
# 旧版在 `server` 里做两件事：prompt 写死「60~80秒」（与 `SHOT_TOTAL_RANGE` 只是数字巧合），
# 以及模型没返回 `structure` 时直接塞进《古神塔》的五拍「断手苦修/夺丹逼命/坠入星河…」——
# 那是把 A 剧目的骨架交付给 B 剧目，而大纲产物从此与剧本各说各话，没有任何门读得到。
OUTLINE_BEATS = ("起势钩子", "冲突升级", "以命搏命", "跌落绝境", "金手指反转")
OUTLINE_SUMMARY_CHARS = (300, 500)      # 大纲自身的篇幅预算（不是门禁判据）


def outline_system_prompt(target_duration=None):
    """单章大纲端点的 system prompt：节拍链 + 与剧本门同源的配额 + 视觉锚点必填。

    `target_duration` 是该章目标秒数（纯数值清洗，无全局默认）：镜数与镜头时长合计
    按它派生，和剧本门判的是同一个数。
    """
    sec = norm_seconds(target_duration)
    tot_lo, tot_hi = shot_total_range(sec)
    lo, hi = speech_chars(sec)
    return (
        "你是微短剧总编剧。按输入的小说原文产出**单章大纲**，只填下面的键，"
        "输出纯 JSON、无 markdown、无解释。\n\n"
        "【配额（与剧本门 `check_script` 同源：照这里的数写才过得了门）】\n"
        "  · 单章标称 %s 秒；镜头时长合计 %s；单章 ≥%d 镜。\n"
        "  · 台词总量 %d~%d 字（%s）；单句 ≤%d 字。\n\n"
        "【节拍】`structure` 恰好 %d 拍，逐拍写**这一章**的具体事件（不要抄功能名）："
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


def chapter_init_system_prompt(target_duration=None, video_model=None):
    """剧目初始化端点：一次产出大纲 + 资产 + 分镜的键（数字全部引用真源）。

    旧版这里写死「每段 15 秒 / 净 10.5~12.5 秒 / 全剧净 44~50 秒 / 对白 100~135 字」，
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
        "  · 单章标称 %s 秒；镜头时长合计 %s；单章 ≥%d 镜。\n"
        "  · %s；单镜 %s。\n"
        "%s"
        "  · 台词总量 %d~%d 字（%s）；单句 ≤%d 字；语气注台词占比 ≤%.0f%%。\n"
        "  · 景别只能填：%s；运镜只能填：%s。\n\n"
        "【判断位（英文，每镜必填）】%s\n\n"
        "  · 首帧静止与动态运镜物理隔离：`start` 只写开始时的状态，位移与变化只写 `change`，"
        "`stop` 是可拍见的终点。\n\n"
        "【要返回的键】\n"
        "  · title / summary / hook（章末钩子一句，放在本章最后）\n"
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
        "画幅只在工作台允许的档位里选（16:9 / 4:3 / 1:1 / 3:4 / 9:16 / 21:9）；"
        "不要自己编像素或比例关键词，像素由服务端按档位换算。",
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
            "场景母版：横幅（默认 16:9），使用完整环境空间作为背景，环境延伸至画面边缘，呈现地面、墙体、出入口、空间纵深与固定陈设；无人空场或只留本章真的要出镜的人数，光位写清楚（主辅光比例与色温），不写人物五官。",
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
# 原来这三件事各写一遍：`server.generate_asset_prompt` 的 JSON 键、它的落盘模板，
# 以及 `gate_engine.preflight` 里那个 CHR/PRP/SCN 三元判断。改一处忘另一处，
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
# (解析器字段名, 小标题, 模型返回的键) —— `gate_engine.preflight` 查的就是这个，缺了要出声。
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
#   生图侧 `ProviderRouter.generate_image`（server/core/provider_router.py）只发
#     model / prompt / size / n（+ quality / stream / partial_images）——没有 seed，也没有参考图字段；
#   H3 侧 `references/h3-video-prompt.md:441`「官方请求没有 `seed` / `watermark` / `negative_prompt` 参数」。
# 唯一真有 seed 的路是 ComfyUI 自托管工作流的 KSampler（`server:4122`），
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
     "note": "旧口径：时长真源已收口到 chapter_budget / check_script 的派生函数"},
    {"pattern": r"55\s*[~-]\s*65\s*秒",
     "note": "写作目标真源是 prompt_rules.SHOT_TARGET_RANGE，不许在模板里写死"},
    # ── G1/G3/G4 的反例：切分口径已删除，容量只作参考、时长门按传入秒数派生 ──
    {"pattern": r"请以此为切分量级",
     "note": "G3：容量建议只能作参考，不得作为切分量级"},
    {"pattern": r"每章(?:约)?\s*60\s*秒",
     "note": "G1：全局默认秒数已删除，60 只在基准换算语境出现"},
    {"pattern": r"镜头时长合计.{0,12}52\s*[~-]\s*80",
     "note": "G4：总时长门按传入秒数派生"},
)
# 数据结构里这些键存的是规则说明 / 规则定义，不是提示词文本：按 AST 键名跳过。
# `pattern` 是禁止表自身的正则字段（它必然写着被禁字面量），所以与 note 同列。
_LITERAL_SKIP_KEYS = ("note", "legacy", "comment", "desc", "说明", "hint", "why", "pattern")
_CODE_SKIP = ()


def _code_files(root):
    files = []
    for folder in ("scripts", "studio_core"):
        base = os.path.join(root, folder)
        if os.path.isdir(base):
            files.extend(
                f"{folder}/{fn}" for fn in os.listdir(base)
                if fn.endswith(".py") and fn not in _CODE_SKIP
                and os.path.isfile(os.path.join(base, fn))
            )
    # R11：治理对账扩扫 server/core/prompt_registry.py——词典/指令的手抄词表
    # 漂移同样要红。registry 结构性条目若引发误报，先在 ignore/排除表处理，
    # 可对账项下沉为 tests/test_prompt_registry.py 的测试断言双保险。
    registry = os.path.join(root, "server", "core", "prompt_registry.py")
    if os.path.isfile(registry):
        files.append("server/core/prompt_registry.py")
    return sorted(files)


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
    """`references/*.md` + `docs/*.md`（递归）→ 仓库相对 posix 路径。"""
    out = []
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
    # ── 章节要素提取（C-SKILL@1）：输入单章原文，输出字段与 ChapterPlanItem 对齐 ──
    #    七问/boundaries/容量提示段已随切分口径退役；要素提取失败走
    #    build_fallback_plan 兜底，所以提示词必须明说「宁可留空、不许编造」。
    plan_prompt = chapter_plan_system_prompt()
    for must in ("`title`", "`summary`", "`entering_state`", "`hook`", "`goal`",
                 "`opposition`", "`first_strategy`", "`turn`", "`state_changes`",
                 "忠实原文", "留空字符串", "一章", "章末钩子", "不可逆状态变化"):
        assert must in plan_prompt, "章节要素提取 prompt 缺 %r" % must
    for banned in ("boundaries", "七问", "decision=accept", "容量建议",
                   "总集数", "总章数", "拆成两集", "拆成两章"):
        assert banned not in plan_prompt, "拆集措辞回潮进要素提取 prompt：%r" % banned
    assert JSON_SYNTAX_RULE in plan_prompt, \
        "要素提取 prompt 缺「JSON 必须用半角双引号」硬规则——全角结构引号会让解析直接失败"
    for must in ("半角双引号", "禁止使用中文全角引号"):
        assert must in JSON_SYNTAX_RULE, "规则句缺关键词 %r" % (must,)
    assert len(SLOT_NAMES) == 6, "REQUIRED_SLOTS 变了 (%d)——prompt 骨架与门禁都要跟着改" % len(SLOT_NAMES)
    assert "特写" in SIZE_WORDS and "缓推" in MOVE_WORDS
    p = storyboard_system_prompt()
    for must in ("【镜 N】", "（心声）", "end_frame", "不产出 H3 英文正文"):
        assert must in p, "重新分镜 prompt 少了 %r" % must
    assert JSON_SYNTAX_RULE in p, "分镜 prompt 缺 JSON 语法硬规则（全角引号会把产物解析成废稿）"
    # ── 分镜门按传入秒数派生：60 秒基准只在基准语境出现，全局默认秒数已删除 ──
    p90 = storyboard_system_prompt(90)
    for must in ("78~120 秒", "≥20 镜"):
        assert must in p90, "90 秒分镜 prompt 少了派生门 %r" % must
    p60s = storyboard_system_prompt(60)
    for must in ("52~80 秒", "≥13 镜"):
        assert must in p60s, "60 秒分镜 prompt 少了基准门 %r" % must
    assert "52~80 秒" not in p90, "90 秒分镜 prompt 还写着 60 秒基准门"
    assert "h3_continuous_prompt" not in p and "[Shot 1]" not in p, \
        "prompt 又要模型产整段英文正文了——那条路已被 C15/D15 判死"
    # ── C-BIBLE-INJECT@1：script_draft user 模板的 story_context 槽 ──
    # 槽位必须紧邻原文块标题之前（槽位周围不允许任何静态标题文字）：
    # 空值渲染零附加，非空渲染时跨章上下文段先于原文块出现。
    user_tpl = script_draft_user_template()
    for slot in ("{{chapter}}", "{{story_context}}", "{{source_text}}", "{{target_seconds}}"):
        assert slot in user_tpl, "script_draft user 模板缺槽 %r" % slot
    assert "{{story_context}}【参考原著小说切片】" in user_tpl, \
        "story_context 槽必须紧邻原文块标题——空值渲染才不会多出空段或分隔标题"
    assert user_tpl.index("{{story_context}}") < user_tpl.index("{{source_text}}"), \
        "story_context 槽必须位于原文块之前"
    blank_render = user_tpl.replace("{{story_context}}", "")
    assert "story_context" not in blank_render and "前情" not in blank_render, \
        "story_context 空值渲染必须零附加（不得残留跨章段标题）"
    filled_render = user_tpl.replace(
        "{{story_context}}", "【前情账】\n- 上章出口：当众决裂\n\n")
    assert filled_render.index("【前情账】") < filled_render.index("【参考原著小说切片】"), \
        "story_context 非空渲染时跨章段必须出现在原文块之前"
    draft_prompt = chapter_script_draft_system_prompt()
    for must in ("schema_version", "source_map", "chapter_intent", "adaptation_log",
                 "relationship_deltas", "props_threads", "open_questions",
                 "objective", "obstacle", "tactic", "value_start", "value_end", "source_refs",
                 "本章原文", "局部兑现", "出口压力"):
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
    from studio_core import build_assets
    from studio_core import cast_lock
    from studio_core import ledger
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
        with open(os.path.join(td, "scripts", "server.py"), "w", encoding="utf-8") as f:
            f.write('MESSAGE = "全剧净 44~50 秒"  # 旧口径\n' "OK = 52\n")
        with open(os.path.join(td, "scripts", "prompt_rules.py"), "w", encoding="utf-8") as f:
            f.write('HISTORY = "全剧净 44~50 秒"\n')
        code_hits = [h for h in doc_conflicts(td) if h[0].startswith("scripts/")]
        assert [h[0] for h in code_hits] == ["scripts/prompt_rules.py", "scripts/server.py"], \
            "代码扫描判据不对（应抓两个文件里真正写出的旧数字）：%s" % code_hits
    assert doc_conflicts() == [], "仓库文档与 prompt_rules 有冲突：\n%s" % "\n".join(
        "  %s:%d %s" % (r, n, h[:60]) for r, n, h, _w in doc_conflicts())
    print("✓ prompt_rules.py 自检通过（词表引用真源 / 要素提取字段与章节条目同键 / "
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
