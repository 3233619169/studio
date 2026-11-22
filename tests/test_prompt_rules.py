#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_prompt_rules.py — 写剧本提示词「停止删减」与「时长按台词反算」的回归判据。

背景（用户实测，projects/6）：原著 2626 字 → `ep-001.md` 只有 861 字，删掉约 2/3。
根因是写剧本 system prompt 里两条互相打架的指令：
  1. 【内容覆盖】「本集分到的原著内容要全部转译……不许为省字数腰斩剧情」；
  2. 【时长守恒】「台词朗读时长须落在总时长 30%~75%（本集约 180~220 字台词）；
     写完自查——**超了删次要修饰**」。
模型必然服从后者那条可量化的硬帽子：一边要求全部转译，一边给了「最多 220 字、
超了就删」的配额，删减因此发生。本文件锁死治理后的契约：

- 写剧本 prompt **没有**任何「超了删 / 删次要修饰 / 台词配额」指令；
- 台词字数**不设上限**，原著内容全部转译；本约 N 字台词只是**下限提醒**；
- 时长是**结果**：写完按 `台词字数 ÷ SPEECH_RATE` 反算，单集 60~180 秒正常；
  超过 180 秒先提示**重新拆集**（不得删内容硬塞），低于 60 秒先回 source_spans
  逐段对照查漏写；
- `check_script` 的台词**占比上限**降为 WARN（不拦截），**下限**仍 FAIL
  （真的写成哑剧要提醒）；旧格式的字数/占比上限同样只提示不阻断；
- `check_script.estimated_seconds_for_script()` 是**结果估算，不是配额**，
  语速唯一真源 `episode_budget.SPEECH_RATE`（4.5 字/秒），本文件不写第二个常数。

用例只用本地构造的纯文本剧本，不发起任何真实大模型调用。
"""


import sys

import pytest

sys.path.insert(0, "scripts")

import check_script  # noqa: E402
import episode_budget  # noqa: E402
import episode_plan  # noqa: E402
import prompt_rules  # noqa: E402


# ───────────────── 写剧本 prompt：不许再出现任何删减指令 ─────────────────

@pytest.mark.parametrize("sec", [60.0, 90.0, 180.0])
def test_draft_prompt_never_allows_cutting_content(sec):
    """提示词不得含删减指令，且必须写明「不设上限 / 不得删减 / 全部转译」。

    本轮修复的直接证据：旧 prompt 里那句「超了删次要修饰」必须消失；
    「台词配额 / 台词总量」这类把字数写成配额的说法也不许回流。
    """
    prompt = prompt_rules.episode_script_draft_system_prompt(target_duration=sec)
    for banned in ("超了删", "删次要修饰", "台词配额", "台词总量", "删台词"):
        assert banned not in prompt, "写剧本 prompt 仍含删减/配额指令：%r" % banned
    assert "不设上限" in prompt, "必须明写台词字数不设上限"
    assert "不得删减" in prompt, "必须明写不得删减原著内容"
    assert "全部转译" in prompt, "必须要求本集内容全部转译"


def test_draft_prompt_duration_is_result_not_constraint():
    """时长是结果：超 180 秒→重新拆集；低于 60 秒→先逐段对照查漏写。

    数字全部来自 `episode_budget` 的 60/180 真源（经 prompt_rules 转发），
    提示词里不另写一组秒数。
    """
    prompt = prompt_rules.episode_script_draft_system_prompt(target_duration=90)
    assert "超过 %g 秒" % prompt_rules.EP_SECONDS_MAX in prompt
    assert "重新拆集" in prompt
    assert "不得删内容" in prompt
    assert "低于 %g 秒" % prompt_rules.EP_SECONDS_MIN in prompt
    assert "逐段对照" in prompt
    assert "落在 %g~%g 秒都算正常" % (
        prompt_rules.EP_SECONDS_MIN, prompt_rules.EP_SECONDS_MAX) in prompt


def test_draft_prompt_keeps_content_coverage_and_line_rules():
    """既有硬规则不回归：内容覆盖 / 单句 ≤LINE_CHAR_MAX / mark 白名单 / source_map。"""
    prompt = prompt_rules.episode_script_draft_system_prompt()
    assert "【内容覆盖】" in prompt
    assert "逐段对照本集 source_spans" in prompt
    assert "不得新增信息" in prompt and "不得整段不写" in prompt
    assert "单句台词不超过 %d 字" % prompt_rules.LINE_CHAR_MAX in prompt
    assert "source_map" in prompt
    for lip in prompt_rules.LIP_MARKS:
        assert lip in prompt, "口型白名单词条缺了 %r" % lip


# ───────────────── 时长反算：结果估算，真源唯一 ─────────────────

def test_estimated_seconds_uses_single_speech_rate_source():
    """450 字 ÷ 4.5 字/秒 = 100 秒；语速只认 `episode_budget.SPEECH_RATE`。

    口径注明：`estimated_seconds_for_script` 是**结果估算，不是配额**——
    先有台词字数，再算这集实际多长，绝不反过来当「最多写多少字」。
    """
    assert check_script.SPEECH_RATE == episode_budget.SPEECH_RATE
    assert check_script.estimated_seconds_for_script(450) == pytest.approx(100.0)
    # 默认参数就是真源常量，且函数**代码常量**里没有第二组语速数字
    # （文档里注明「4.5 字/秒」是为了让人知道真源值，不算第二份实现）
    assert check_script.estimated_seconds_for_script.__defaults__[0] == episode_budget.SPEECH_RATE
    consts = check_script.estimated_seconds_for_script.__code__.co_consts
    assert 4.5 not in consts, "函数体内不得硬编码语速，只能引用 SPEECH_RATE"
    doc = check_script.estimated_seconds_for_script.__doc__
    assert "结果估算" in doc and "不是配额" in doc


def test_estimated_seconds_zero_and_invalid_input():
    """0 字 / None / 负数 / 非数字 → 0.0，不抛异常（脏输入不能把整集门带崩）。"""
    for bad in (0, None, "", -5, "abc", [], {}):
        assert check_script.estimated_seconds_for_script(bad) == 0.0


# ───────────────── 占比门：上限降为提示，下限仍是错误 ─────────────────

def _script_text(shots=14, dur=3.0, lines_per_shot=("走",), title="密台词用例"):
    """构造逐镜剧本：14 镜（≥SHOT_STRUCT_MIN＝10）→ 走 shot_mode 分支。"""
    out = ["## 第 1 集 · %s" % title, "", "【场景】民政局门口 · 日 · 外", ""]
    for i in range(1, shots + 1):
        out.append("【镜 %d】中景 ｜ 固定 ｜ %gs" % (i, dur))
        out.append("【动作】林晚把协议推回去。")
        for text in lines_per_shot:
            out.append("林晚：" + text)
        out.append("")
    out.append("【集末钩子】他把离婚协议推了回去。")
    return "\n".join(out) + "\n"


def _check(text, target=60.0):
    eps = check_script.parse_episodes(text)
    assert len(eps) == 1, "构造的剧本必须解析成 1 集"
    return check_script.check_episode(eps[0], dict(check_script.DEFAULTS), set(), target)


def test_speech_ratio_upper_bound_is_warning_not_error():
    """台词远多于旧片长：占比必然 >SPEECH_MAX_RATIO，但只提示不判死。

    14 镜 × 3s ＝ 42s 画面、630 字台词（140 秒朗读）→ 占比 333%。旧口径会 FAIL
    并让模型「删台词或加镜头」；新口径只 WARN「台词偏密、时长会相应变长」，
    出路是补镜头时长/重新拆集，**不删台词**。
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
    # 反算秒数由实际台词字数得来（630 / 4.5 = 140）
    assert "约 140 秒" in hit[0], hit[0]


def test_speech_ratio_lower_bound_still_errors():
    """下限不放宽：14 镜只有 14 字台词（7% 占比）→ 仍判 FAIL「变成哑剧」。"""
    mute = _script_text(lines_per_shot=("走",))
    r = _check(mute)
    errors = [m for lv, m in r["issues"] if lv == "FAIL"]
    assert [e for e in errors if "台词只填得满" in e], errors


def test_legacy_chars_over_limit_is_warning_not_error():
    """旧格式（无【镜】行）字数超参考上限：只提示「不删内容」，不再要求删减。"""
    out = ["## 第 1 集 · 旧格式超字数", "", "【场景】屋内 · 夜 · 内", ""]
    for _ in range(20):
        out.append("【动作】" + "他推门进来。" * 3)
        out.append("林晚：" + "你走吧。" * 5)
    out.append("【集末钩子】他把离婚协议推了回去。")
    r = _check("\n".join(out) + "\n")
    errors = [m for lv, m in r["issues"] if lv == "FAIL"]
    warns = [m for lv, m in r["issues"] if lv == "WARN"]
    assert r["chars"] > r["legacy_range"][1], "样本必须真的超旧格式上限：%d" % r["chars"]
    assert not [e for e in errors if "需删减" in e or "超过上限" in e], errors
    hit = [w for w in warns if "不删内容" in w]
    assert hit and "不拦截" in hit[0], warns


def test_single_long_line_still_warns():
    """不回归：单句台词超过 LINE_CHAR_MAX 仍报（WARN，不拦截整集）。"""
    text = _script_text(lines_per_shot=("字" * (check_script.DEFAULTS["max_line"] + 1),))
    r = _check(text)
    warns = [m for lv, m in r["issues"] if lv == "WARN"]
    assert [w for w in warns if "句台词超过" in w], warns

# ───────────────── 分集提示词：智能推荐分支不给集数锚点（2026-11-10） ─────────────────
#
# 背景（用户实测，projects/6）：2626 字走「智能推荐」（target_episodes=None），旧提示词渲染
# 「容量建议 1~2 集（约 1 集）」，模型照着这条建议只分 1 集、120 秒讲完整篇故事。
# 本轮契约：
#   1. 智能推荐分支只给「单集能装多少字」这一事实 + 原文总量，**不渲染任何集数区间/推荐值**；
#   2. 集数改为按 5 步自查数「不可逆状态变化」得出（编号即执行顺序）；
#   3. 「完整弧也可以拆成多个等待问题」取代「完整故事单元优先」；
#   4. 用户指定集数分支的硬约束（恰好 N 集 / 不得少拆多拆 / 单集不低于 60 秒）不受影响。

def test_smart_plan_prompt_has_no_episode_count_anchor():
    """智能推荐：只给单位容量与原文总量，集数区间/推荐值一律不出现。"""
    prompt = prompt_rules.episode_plan_system_prompt(total_source_chars=2626)
    for banned in ("容量建议", "建议区间", "约 1 集", "1~1 集", "1~2 集"):
        assert banned not in prompt, "智能推荐分支还在给集数锚点：%r" % (banned,)
    # 容量事实必须还在（否则模型无从做单集量级自查），且数字来自 episode_budget 真源
    assert "单集原文容量" in prompt
    assert "3240~4050" in prompt
    assert "标称 3645 字/集" in prompt
    assert "2626 字" in prompt


def test_smart_plan_prompt_requires_boundary_audit_self_check():
    """集数必须由「穷举候选 → 逐条七问 → 三层理由」得出，不是数状态变化。

    原测什么：5 步自查里必须有「逐条列出」不可逆状态变化，按 ①②③④⑤ 顺序执行。
    改后怎么测到同一件事：判据换成 laoli §5.3/§5.4——①穷举候选断点、②逐条七问、
    ③三层理由、④accept/reject、⑤accept 数 == 集数；编号仍必须按序出现，
    七问一条不少（旧「数状态变化」的措辞已撤，因为模型只会数出 1 条）。
    """
    prompt = prompt_rules.episode_plan_system_prompt(total_source_chars=2626)
    for must in ("穷举候选断点", "state_from", "集尾钩子", "capacity_hint"):
        assert must in prompt, "断点审查步骤缺 %r" % must
    marks = [prompt.index(m) for m in ("①", "②", "③", "④", "⑤")]
    assert marks == sorted(marks), "断点审查没有按执行顺序编号：%s" % marks
    # 七问必须一条不少：少一问，模型就会退回「只挑一个点」
    for question in episode_plan.BOUNDARY_QUESTIONS:
        assert question in prompt, "七问缺一条：%r" % question


def test_plan_prompt_allows_splitting_a_complete_arc():
    """完整弧也允许拆：判断依据是状态变化位置，不是「看起来像完整故事」。"""
    prompt = prompt_rules.episode_plan_system_prompt(total_source_chars=2626)
    assert "完整故事单元优先" not in prompt
    assert "也可以拆成" in prompt


def test_custom_episode_count_branch_is_not_affected():
    """自定集数分支：硬约束原样保留，且同样不渲染容量集数建议。"""
    prompt = prompt_rules.episode_plan_system_prompt(
        target_episodes=3, total_source_chars=2626)
    assert "恰好 3 集" in prompt
    assert "不得少拆也不得多拆" in prompt
    assert "单集不得低于 %g 秒" % prompt_rules.EP_SECONDS_MIN in prompt
    assert "不得为凑集数" in prompt
    for banned in ("容量建议", "建议区间", "约 1 集", "1~1 集"):
        assert banned not in prompt, "自定集数分支被容量集数建议污染：%r" % (banned,)


def test_smart_batch_quota_note_has_no_capacity_episode_count():
    """批次数级文案（直接进 user 提示词）同样不许给「按容量约 N 集」。"""
    note = prompt_rules.episode_plan_quota_note(1, 1, 1, True, 1, mode="smart")
    assert "按本批原文容量约" not in note
    assert "约 1 集" not in note
    # 批次承载量仍是硬上下限（schema 约束，不是建议值）
    assert "不得大于 %d 集" % prompt_rules.episode_quota.QUOTA_MAX in note
    assert "不得小于 %d 集" % prompt_rules.episode_quota.QUOTA_MIN in note
    # 收尾要求照旧
    assert "收尾必须停在不可逆状态变化之后" in note

# ───────────── 分集提示词：boundaries 是输出字段要求（不是建议步骤） ─────────────
# 背景（用户实测，连续三次）：「5 步自查」写成建议流程后模型整段跳过，2626 字只拆
# 1 集；改成让模型「数不可逆状态变化」后它又只数 1 条（projects/6 → 1 集 90 秒）。
# 最终口径按 laoli §5.3/§5.4：穷举候选断点 → 逐条七问 → 三层理由 → accept/reject，
# 集数 == accept 条数。提示词必须把清单说成**必填字段 + 条数等于集数**，
# 判据与 `episode_plan.boundary_report` 同口径。

def test_plan_prompt_requires_boundaries_field_structure():
    prompt = prompt_rules.episode_plan_system_prompt(total_source_chars=2626)
    assert "boundaries" in prompt
    for field in ("ordinal", "chapter", "at_line", "decision", "reject_reason",
                  "story_reason", "audience_reason", "continuity_reason"):
        assert "`%s`" % field in prompt, "候选断点字段 %r 没写进提示词" % field
    # v3：七问降为判断提纲（不再作 JSON 字段），accept 条改交状态字段
    for field in episode_plan.BOUNDARY_V3_FIELDS:
        assert field in prompt, "v3 字段 %r 没写进提示词" % field
    assert "不要逐条写进 JSON" in prompt, "七问没有明写「只作判断提纲、不进 JSON」"
    assert "reject" in prompt, "示例必须给出 reject 的形状（否则模型只交 accept）"


def test_plan_prompt_demands_boundary_audit_and_no_model_episode_count():
    """两段式：模型只交审查表，切分与集数由系统完成。

    原测什么：提示词必须写「`episodes` 的条数**必须等于** decision=accept 的条数」。
    改后怎么测到同一件事：集数改由 `build_plan_from_boundaries` 机械保证，所以模型
    侧的保护意图变成两条更强的话——①「只输出 boundaries」②「切分与集数由系统完成」；
    旧说法（模型自己数集数）必须彻底消失，否则模型会回到「判断与切分一肩挑」。
    """
    prompt = prompt_rules.episode_plan_system_prompt(total_source_chars=2626)
    assert "只输出 boundaries" in prompt
    assert "切分与集数由系统完成" in prompt
    assert "必须把全篇所有候选位置都列出来" in prompt
    # accept 条必须交齐本集契约（代码切完直接用这些字段落成每集内容）
    for field in episode_plan.BOUNDARY_CONTRACT_FIELDS:
        assert field in prompt, "accept 契约字段 %r 没写进提示词" % field
    assert "major_beats" in prompt and "至少 2 条" in prompt
    # 旧契约（模型自算集数）措辞不许回潮
    assert "`episodes` 的条数**必须等于**" not in prompt
    assert "原样复制" not in prompt
    # 七问 + 三层理由 + 拒绝理由禁「够 90 秒」必须逐字保留（laoli §5.3/§5.4）
    for question in episode_plan.BOUNDARY_QUESTIONS:
        assert question in prompt, "七问缺一条：%r" % question
    assert "只写『够 90 秒』『这里看起来刺激』『原著正好换章』的理由不成立" in prompt
    assert "被拒绝的候选" in prompt
    # v3：判据换成 state_from/state_to 与 state_rank，R0（状态未变）禁止作集尾
    assert "R0" in prompt
    # 集数依据是断点审查，不是容量换算（旧口径不许回潮）
    assert "总集数不由你决定" in prompt
    assert "容量建议" not in prompt


def test_custom_count_prompt_still_demands_the_boundary_audit():
    prompt = prompt_rules.episode_plan_system_prompt(target_episodes=3, total_source_chars=2626)
    assert "恰好 3 集" in prompt
    assert "boundaries" in prompt
    # 2026-11-10 晚：自定义分支随 laoli 分集选择门复活——集数是硬门，
    # 不再允许「accept 条数不同写 warnings 取舍」的软豁免。
    assert "本批 accept 条数必须恰好等于本批集数配额" in prompt
    assert "不允许用 warnings 说明取舍来豁免集数" in prompt
    assert "后续将下线" not in prompt
    assert "若 accept 条数与 3 集不同" not in prompt
    assert "warnings" in prompt
    # 七问与 accept 契约字段在自定义分支同样逐条渲染（不依赖 smart 分支的⑤）
    for question in episode_plan.BOUNDARY_QUESTIONS:
        assert question in prompt, "自定义分支七问缺一条：%r" % question
    for field in episode_plan.BOUNDARY_CONTRACT_FIELDS:
        assert field in prompt, "自定义分支缺契约字段 %r" % field
    for field in episode_plan.BOUNDARY_V3_FIELDS:
        assert field in prompt, "自定义分支缺 v3 字段 %r" % field
    # 指定集数分支不渲染 85% 自查（那是智能推荐的分支口径）
    assert "85%" not in prompt

# ───────── JSON 语法硬规则：全角结构引号曾让整次分集失败（2026-11-10）─────────
#
# 用户现场：分集模型把整篇 JSON 的结构引号写成中文全角引号（`“state_changes”`），
# 解析层当时只补括号/尾逗号，直接抛 `JSON 解析自愈失败`，整次分集失败、用户看不到
# 任何清单。解析层已加「全角→半角」受控恢复；提示词侧仍要把话讲明白，且分集 / 剧本 /
# 分镜三处必须渲染**同一句**（同一常量），避免三份文案各自漂移。

def test_plan_prompt_requires_halfwidth_json_quotes():
    """分集提示词必须明确要求半角双引号、禁止中文全角引号。"""
    prompt = prompt_rules.episode_plan_system_prompt(total_source_chars=2626)

    assert "半角双引号" in prompt
    assert "禁止使用中文全角引号" in prompt
    assert prompt_rules.JSON_SYNTAX_RULE in prompt


def test_script_and_storyboard_prompts_share_the_same_json_syntax_rule():
    """剧本 / 分镜提示词渲染的是同一条规则（单一真源，不许各写一份）。"""
    draft = prompt_rules.episode_script_draft_system_prompt()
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
    """节拍规则段要明写打戏场按回合展开，且数字全部来自上面两个常量。"""
    prompt = prompt_rules.episode_script_draft_system_prompt()
    assert "%d~%d" % prompt_rules.FIGHT_SCENE_BEAT_RANGE in prompt, \
        "打戏场节拍区间没有走 FIGHT_SCENE_BEAT_RANGE"
    assert "打戏场不拆成多个 %d~%d 拍的小场，按回合展开" % prompt_rules.SCENE_BEAT_RANGE in prompt
    assert "每 2~4 拍一个回合" in prompt
    assert "每拍约 %g 秒" % prompt_rules.ACTION_BEAT_SECONDS in prompt
    # 净稿与整稿共享同一段规则：渲染字节一致，净稿也必须拿到打戏配额
    clean = prompt_rules.episode_script_clean_system_prompt()
    assert "%d~%d" % prompt_rules.FIGHT_SCENE_BEAT_RANGE in clean


def test_draft_hard_rules_11_to_14_cover_action_craft():
    """硬规则 11~14：动作链 / 状态变化 / 回合 / 动作白名单，缺一条就退回「一个动词一拍」。"""
    prompt = prompt_rules.episode_script_draft_system_prompt()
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
# ───────── 分集提示词：v3 状态判据（C-PROMPT-V3@1） ─────────
#
# 旧口径只有一条「不可逆状态变化」，模型对「局面可复原但要付代价」的断点一律判不成立。
# v3 拆成三级：state_from/state_to（事实）、state_rank + counterfactual +
# rejected_alternative（反事实）、one_sentence_recall（人读提示，只 advisory）。
# 字段名单唯一真源是 `episode_plan.BOUNDARY_V3_FIELDS`，提示词不得手写第二份。

def test_plan_prompt_names_the_v3_accept_fields():
    """accept 条必须交齐六个 v3 字段，并写死 R1/R2 定义与 R0 不作集尾。"""
    prompt = prompt_rules.episode_plan_system_prompt(total_source_chars=2626)
    for field in episode_plan.BOUNDARY_V3_FIELDS:
        assert field in prompt, "v3 accept 字段 %r 没写进提示词" % field
    assert "R1＝代价可逆（局面要复原得付出代价）" in prompt
    assert "R2＝不可逆（无法回到原状）" in prompt
    assert "R0" in prompt, "必须写明 R0（状态未变）不能作集尾"
    # 七问原文一条不少，但明写只作判断提纲、不逐条进 JSON
    for question in episode_plan.BOUNDARY_QUESTIONS:
        assert question in prompt, "七问缺一条：%r" % question
    assert "不要逐条写进 JSON" in prompt
    # 非故事拒绝理由的禁令必须保留
    assert "够 90 秒" in prompt and "换章" in prompt


def test_custom_count_prompt_also_carries_the_v3_fields():
    """指定集数分支同样交 v3 字段（字段契约不按分支分叉）。"""
    prompt = prompt_rules.episode_plan_system_prompt(
        target_episodes=3, total_source_chars=2626)
    for field in episode_plan.BOUNDARY_V3_FIELDS:
        assert field in prompt, "自定义分支缺 v3 字段 %r" % field
    assert "R1＝代价可逆（局面要复原得付出代价）" in prompt
    assert "R2＝不可逆（无法回到原状）" in prompt
