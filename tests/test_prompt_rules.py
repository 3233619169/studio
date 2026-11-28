#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_prompt_rules.py — 写剧本提示词「停止删减」与「时长按台词反算」的回归判据。

背景（用户实测，projects/6）：原著 2626 字 → `ch-001.md` 只有 861 字，删掉约 2/3。
根因是写剧本 system prompt 里两条互相打架的指令：
  1. 【内容覆盖】「本章分到的原著内容要全部转译……不许为省字数腰斩剧情」；
  2. 【时长守恒】「台词朗读时长须落在总时长 30%~75%」；
模型必然服从后者那条可量化的硬帽子：一边要求全部转译，一边给了「超了就删」的
配额，删减因此发生。本文件锁死治理后的契约：

- 写剧本 prompt **没有**任何「超了删 / 删次要修饰 / 台词配额」指令；
- 台词字数**不设上限**，原著内容全部转译；本章约 N 字台词只是**下限提醒**；
- 时长是**结果**：写完按 `台词字数 ÷ SPEECH_RATE` 反算；
- `check_script` 的台词**占比上限**降为 WARN（不拦截），**下限**仍 FAIL
  （真的写成哑剧要提醒）；旧格式的字数/占比上限同样只提示不阻断；
- `check_script.estimated_seconds_for_script()` 是**结果估算，不是配额**，
  语速唯一真源 `chapter_budget.SPEECH_RATE`，本文件不写第二个常数。

拆集时代的 planner 提示词（boundaries 审查表 / 七问 / 批次配额注记）已随
R1/R7 下线，相关回归用例一并移除；本文件只保护写剧本与净稿链路。

用例只用本地构造的纯文本剧本，不发起任何真实大模型调用。
"""


import os
import sys

import pytest


from studio_core import chapter_budget  # noqa: E402
from studio_core import check_script  # noqa: E402
from studio_core import prompt_rules  # noqa: E402

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ───────────────── 写剧本 prompt：不许再出现任何删减指令 ─────────────────

@pytest.mark.parametrize("sec", [60.0, 90.0, 180.0])
def test_draft_prompt_never_allows_cutting_content(sec):
    """提示词不得含删减指令，且必须写明「不设上限 / 不得删减 / 全部转译」。

    本轮修复的直接证据：旧 prompt 里那句「超了删次要修饰」必须消失；
    「台词配额 / 台词总量」这类把字数写成配额的说法也不许回流。
    """
    prompt = prompt_rules.chapter_script_draft_system_prompt(target_duration=sec)
    for banned in ("超了删", "删次要修饰", "台词配额", "台词总量", "删台词"):
        assert banned not in prompt, "写剧本 prompt 仍含删减/配额指令：%r" % banned
    assert "不设上限" in prompt, "必须明写台词字数不设上限"
    assert "不得删减" in prompt, "必须明写不得删减原著内容"
    assert "全部转译" in prompt, "必须要求本章内容全部转译"


def test_draft_prompt_keeps_content_coverage_and_line_rules():
    """既有硬规则不回归：内容覆盖 / 单句 ≤LINE_CHAR_MAX / mark 白名单 / source_map。"""
    prompt = prompt_rules.chapter_script_draft_system_prompt()
    assert "【内容覆盖】" in prompt
    assert "不得新增信息" in prompt and "不得整段不写" in prompt
    assert "单句台词不超过 %d 字" % prompt_rules.LINE_CHAR_MAX in prompt
    assert "source_map" in prompt
    for lip in prompt_rules.LIP_MARKS:
        assert lip in prompt, "口型白名单词条缺了 %r" % lip


# ───────────────── 时长反算：结果估算，真源唯一 ─────────────────

def test_estimated_seconds_uses_single_speech_rate_source():
    """560 字 ÷ 5.6 字/秒 = 100 秒；语速只认 `chapter_budget.SPEECH_RATE`。

    口径注明：`estimated_seconds_for_script` 是**结果估算，不是配额**——
    先有台词字数，再算这一章实际多长，绝不反过来当「最多写多少字」。
    """
    assert check_script.SPEECH_RATE == chapter_budget.SPEECH_RATE
    assert check_script.estimated_seconds_for_script(560) == pytest.approx(100.0)
    # 默认参数就是真源常量，且函数**代码常量**里没有第二组语速数字
    # （文档里注明「5.6 字/秒」是为了让人知道真源值，不算第二份实现）
    assert check_script.estimated_seconds_for_script.__defaults__[0] == chapter_budget.SPEECH_RATE
    consts = check_script.estimated_seconds_for_script.__code__.co_consts
    assert 5.6 not in consts, "函数体内不得硬编码语速，只能引用 SPEECH_RATE"
    doc = check_script.estimated_seconds_for_script.__doc__
    assert "结果估算" in doc and "不是配额" in doc


def test_estimated_seconds_zero_and_invalid_input():
    """0 字 / None / 负数 / 非数字 → 0.0，不抛异常（脏输入不能把整章门带崩）。"""
    for bad in (0, None, "", -5, "abc", [], {}):
        assert check_script.estimated_seconds_for_script(bad) == 0.0


# ───────────────── 占比门：上限降为提示，下限仍是错误 ─────────────────

def _script_text(shots=14, dur=3.0, lines_per_shot=("走",), title="密台词用例"):
    """构造逐镜剧本：14 镜（≥SHOT_STRUCT_MIN＝10）→ 走 shot_mode 分支。"""
    out = ["## 第 1 章 · %s" % title, "", "【场景】民政局门口 · 日 · 外", ""]
    for i in range(1, shots + 1):
        out.append("【镜 %d】中景 ｜ 固定 ｜ %gs" % (i, dur))
        out.append("【动作】林晚把协议推回去。")
        for text in lines_per_shot:
            out.append("林晚：" + text)
        out.append("")
    out.append("【章末钩子】他把离婚协议推了回去。")
    return "\n".join(out) + "\n"


def _check(text, target=60.0):
    chapters = check_script.parse_chapters(text)
    assert len(chapters) == 1, "构造的剧本必须解析成 1 章"
    return check_script.check_chapter(chapters[0], dict(check_script.DEFAULTS), set(), target)


def test_speech_ratio_upper_bound_is_warning_not_error():
    """台词远多于旧片长：占比必然 >SPEECH_MAX_RATIO，但只提示不判死。

    14 镜 × 3s ＝ 42s 画面、630 字台词（朗读约 112 秒）→ 占比 333%。旧口径会 FAIL
    并让模型「删台词或加镜头」；新口径只 WARN「台词偏密、时长会相应变长」，
    出路是补镜头时长，**不删台词**。
    """
    heavy = _script_text(lines_per_shot=tuple("字" * 15 for _ in range(3)))
    r = _check(heavy)
    errors = [m for lv, m in r["issues"] if lv == "FAIL"]
    warns = [m for lv, m in r["issues"] if lv == "WARN"]
    assert r["ratio"] > check_script.SPEECH_MAX_RATIO, "样本必须真的超上限：%.2f" % r["ratio"]
    assert not [e for e in errors if "台词要占" in e], "上限不许再进 errors：%s" % errors
    hit = [w for w in warns if "台词偏密" in w]
    assert hit, "超上限必须给提示：%s" % warns
    assert "不删台词" in hit[0] and "不拦截" in hit[0], hit[0]
    # 反算秒数由实际台词字数得来（630 / 5.6 ≈ 112.5，显示取整）。
    expected_seconds = int(r["dialogue_seconds"] + 0.5)
    assert "约 %d 秒" % expected_seconds in hit[0], hit[0]


def test_speech_ratio_lower_bound_still_errors():
    """下限不放宽：14 镜只有 14 字台词（低占比）→ 仍判 FAIL「变成哑剧」。"""
    mute = _script_text(lines_per_shot=("走",))
    r = _check(mute)
    errors = [m for lv, m in r["issues"] if lv == "FAIL"]
    assert [e for e in errors if "台词只填得满" in e], errors


def test_legacy_chars_over_limit_is_warning_not_error():
    """旧格式（无【镜】行）字数超参考上限：只提示「不删内容」，不再要求删减。"""
    out = ["## 第 1 章 · 旧格式超字数", "", "【场景】屋内 · 夜 · 内", ""]
    for _ in range(20):
        out.append("【动作】" + "他推门进来。" * 3)
        out.append("林晚：" + "你走吧。" * 5)
    out.append("【章末钩子】他把离婚协议推了回去。")
    r = _check("\n".join(out) + "\n")
    errors = [m for lv, m in r["issues"] if lv == "FAIL"]
    warns = [m for lv, m in r["issues"] if lv == "WARN"]
    assert r["chars"] > r["legacy_range"][1], "样本必须真的超旧格式上限：%d" % r["chars"]
    assert not [e for e in errors if "需删减" in e or "超过上限" in e], errors
    hit = [w for w in warns if "不删内容" in w]
    assert hit and "不拦截" in hit[0], warns


def test_single_long_line_still_warns():
    """不回归：单句台词超过 LINE_CHAR_MAX 仍报（WARN，不拦截整章）。"""
    text = _script_text(lines_per_shot=("字" * (check_script.DEFAULTS["max_line"] + 1),))
    r = _check(text)
    warns = [m for lv, m in r["issues"] if lv == "WARN"]
    assert [w for w in warns if "句台词超过" in w], warns

# ───────────────── JSON 语法硬规则：全角引号曾让整次生成失败 ────────────────
#
# 用户现场：模型把整篇 JSON 的结构引号写成中文全角引号（`“state_changes”`），
# 解析层当时只补括号/尾逗号，直接抛 `JSON 解析自愈失败`。解析层已加
# 「全角→半角」受控恢复；提示词侧仍要把话讲明白，且剧本 / 分镜两处必须渲染
# **同一句**（同一常量），避免两份文案各自漂移。

def test_script_and_storyboard_prompts_share_the_same_json_syntax_rule():
    """剧本 / 分镜提示词渲染的是同一条规则（单一真源，不许各写一份）。"""
    draft = prompt_rules.chapter_script_draft_system_prompt()
    storyboard = prompt_rules.storyboard_system_prompt()

    for name, prompt in (("剧本", draft), ("分镜", storyboard)):
        assert prompt_rules.JSON_SYNTAX_RULE in prompt, "%s提示词缺同一条 JSON 语法规则" % name
        assert "半角双引号" in prompt and "禁止使用中文全角引号" in prompt

# ───────────── 动作拍与打戏场（C-BEAT-CRAFT@1，R1~R5） ─────────────
#
# 现状痛点：文戏 3~5 拍 + 「每拍一个动词」叠加，打戏一场最多 5 拍、每拍一个动作，
# 写出来只有招式没有回合。本轮口径：2.5 秒/拍只用来校验拍数够不够；含打斗的场
# 放宽到 8~12 拍并按回合展开；动作拍要写动作链、每拍必须改变状态、只写可生成动作。

def test_action_beat_constants_follow_contract():
    """容量口径与打戏配额逐字按契约：2.5 秒/拍；文戏 3~5 不动，打戏 8~12。"""
    assert prompt_rules.ACTION_BEAT_SECONDS == 2.5
    assert prompt_rules.SCENE_BEAT_RANGE == (3, 5)
    assert prompt_rules.FIGHT_SCENE_BEAT_RANGE == (8, 12)
    assert prompt_rules.FIGHT_SCENE_BEAT_RANGE[0] > prompt_rules.SCENE_BEAT_RANGE[1], \
        "打戏场下限必须高于文戏上限，否则「放宽」不成立"


def test_beat_rule_opens_fight_scenes_by_round():
    """节拍规则段要明写打戏场按回合展开，且数字全部来自上面两个常量。

    v2 整稿（draft）保留节拍配额；v3 净稿极简骨架（C-SCRIPT-PROMPT-V3@1）刻意
    不含节拍段——净稿不再渲染打戏配额，节拍纪律由 v2 整稿链承担。
    """
    prompt = prompt_rules.chapter_script_draft_system_prompt()
    assert "%d~%d" % prompt_rules.FIGHT_SCENE_BEAT_RANGE in prompt, \
        "打戏场节拍区间没有走 FIGHT_SCENE_BEAT_RANGE"
    assert "打戏场不拆成多个 %d~%d 拍的小场，按回合展开" % prompt_rules.SCENE_BEAT_RANGE in prompt
    assert "每 2~4 拍一个回合" in prompt
    assert "每拍约 %g 秒" % prompt_rules.ACTION_BEAT_SECONDS in prompt


def test_draft_hard_rules_11_to_14_cover_action_craft():
    """硬规则 11~14：动作链 / 状态变化 / 回合 / 动作白名单，缺一条就退回「一个动词一拍」。"""
    prompt = prompt_rules.chapter_script_draft_system_prompt()
    for number in ("  11. ", "  12. ", "  13. ", "  14. "):
        assert number in prompt, "硬规则缺编号 %r" % number
    for must in ("起手 / 发力 / 接触或落空 / 回执", "至少写", "单拍最多 2 个动作单元",
                 "禁止只写一个动词",
                 "距离、姿态、持物、伤口、站位、优劣势", "零状态变化的拍是无效拍",
                 "每 2~4 拍构成一个回合", "谁占上风、为什么变",
                 "相邻回合之间变化的是策略", "不是换一个新招式",
                 "优先用这些常见动作", "要靠特写才看得清的精巧动作"):
        assert must in prompt, "动作拍硬规则缺 %r" % must
    # 白名单/黑名单必须由常量渲染（提示词里不手写第二份词表）
    assert "/".join(prompt_rules.ACTION_VERBS) in prompt
    for word in prompt_rules.PRECIOUS_ACTIONS:
        assert word in prompt, "精巧动作禁写清单漏了 %r" % word
    # 既有文戏口径不回归：硬规则 4 仍是 SCENE_BEAT_RANGE，动作粒度定义原样保留
    beat_lo, beat_hi = prompt_rules.SCENE_BEAT_RANGE
    assert ("  4. 每场 %d~%d 个节拍，且至少 1 个 `type=action` 节拍；"
            "节拍数超出区间时优先拆成两场。") % (beat_lo, beat_hi) in prompt
    assert "每个节拍只推进一个可拍见的动作或一个对白反应" in prompt

# ───────── 净稿提示词 v3（C-SCRIPT-PROMPT-V3@1） ─────────
#
# 旧净稿约 3200 字：mode 断链、输入空承诺（未注入却写进指令）、核心段×硬规则
# 重复、json_rule 三重复、语速硬编码。v3 极简重写为单一「小说改写成剧本」模式：
# 忠实性内化为改写边界，结构骨架五段冻结。

def test_clean_prompt_v3_signature_and_size():
    """v3 净稿：签名只收 target_duration；渲染全文 ≤1500 字符；JSON 语法规则只出现 1 次。"""
    import inspect
    sig = inspect.signature(prompt_rules.chapter_script_clean_system_prompt)
    assert list(sig.parameters) == ["target_duration"], sig.parameters
    rendered = prompt_rules.chapter_script_clean_system_prompt()
    assert len(rendered) <= 1500, "v3 净稿渲染 %d 字符，超 1500 上限" % len(rendered)
    assert rendered.count(prompt_rules.JSON_SYNTAX_RULE) == 1, "JSON 语法规则全文只能出现 1 次"


def test_clean_prompt_v3_banned_phrases():
    """v3 净稿不得出现：mode/faithful 痕迹、头衔、空承诺、语速硬编码。"""
    rendered = prompt_rules.chapter_script_clean_system_prompt()
    for banned in ("chapter_contract", "source_spans", "节奏参数",
                   "faithful", "adapted", "mode",
                   "微短剧总编剧", "改编审校", "转写员",
                   "5.6"):
        assert banned not in rendered, "v3 净稿出现禁止项 %r" % banned


def test_clean_prompt_v3_keeps_gate_alignment_rules():
    """v3 保留门禁对齐约束：mark/tone 分工、说话人登记、单句字数、秒数参考口径、hook 双键。"""
    rendered = prompt_rules.chapter_script_clean_system_prompt()
    assert rendered.startswith("你是小说改编剧本师"), "v3 必须以「小说改编剧本师」开场"
    for lip in prompt_rules.LIP_MARKS:
        assert lip in rendered, "口型白名单词条缺了 %r" % lip
    assert "、".join(prompt_rules.VOICE_ONLY) in rendered
    assert "单句台词不超过 %d 字" % prompt_rules.LINE_CHAR_MAX in rendered
    assert "`hook` 必须同时含 `question`、`trigger` 两个键" in rendered
    # 对标三家 skill 后新增的写戏纪律（2026-11-24 方案 A）：
    assert "生活视频里常见" in rendered, "常见动作判据缺失（shuohao script-pass 判据句）"
    assert "原文事实 > 章节规划 > 本稿" in rendered, "事实权威链裁决顺序缺失（老李 sd-script-engine）"
    assert "上一章的最后变化直接触发本章第一动作" in rendered, "开场承接缺失（老李批次合同）"
    # 秒→字数一律经 speech_chars/SPEECH_RATE 占位符渲染（禁硬编码已由上一例锁死）
    speech_lo, speech_hi = prompt_rules.speech_chars(90.0)
    r90 = prompt_rules.chapter_script_clean_system_prompt(target_duration=90)
    assert str(speech_lo) in r90 and str(speech_hi) in r90, \
        "台词参考字数必须按 speech_chars(90) 渲染"


def test_user_template_drops_tone_base_sentence():
    """user 模板：删「突出短剧强冲突、快反转节奏」基调句；时长措辞改「本章参考时长」。"""
    tpl = prompt_rules.script_draft_user_template()
    assert "短剧强冲突" not in tpl and "快反转" not in tpl
    assert "本章参考时长" in tpl
    # 常见病表做后置自查（user 模板尾部注入，不占 system prompt 上限）
    assert "常见病自查" in tpl
    for symptom in ("广播剧", "文学病", "开场死画面", "注水", "演讲癖", "全知病"):
        assert symptom in tpl, "常见病自查缺 %r" % symptom
    assert "{{source_text}}" in tpl and "{{target_seconds}}" in tpl

# ───────────── 治理对账扩扫（C-DOC-CONFLICTS@R11） ─────────────
# doc_conflicts 的 _code_files 原本只扫 scripts/*.py；server/core/prompt_registry.py
# 里的手抄词表/指令文本不进对账就会静默漂移。扩扫后：①扫描清单必须包含 registry；
# ②registry 文件不得有命中（结构性误报以 ignore 排除 + 测试断言下沉）。

def test_code_files_scan_includes_prompt_registry():
    """R11：_code_files 扩扫清单必须包含 studio_core 与 server/core/prompt_registry.py。"""
    files = prompt_rules._code_files(_REPO_ROOT)
    assert "server/core/prompt_registry.py" in files
    core_files = [f for f in files if f.startswith("studio_core/")]
    assert core_files, "studio_core/*.py 必须全量在扫描清单内"
    assert "studio_core/prompt_rules.py" in core_files
    # 输出保持排序确定性
    assert files == sorted(files)


def test_doc_conflicts_no_hits_in_prompt_registry():
    """R11 双保险：扩扫后 registry 文件零命中（旧口径字面量不许进指令中心）。"""
    hits = [h for h in prompt_rules.doc_conflicts(_REPO_ROOT)
            if h[0] == "server/core/prompt_registry.py"]
    assert hits == [], "prompt_registry.py 存在治理对账命中：%s" % (hits,)
