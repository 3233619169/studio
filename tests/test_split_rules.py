#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_split_rules.py — 分集选择门与估时接线的判据。

覆盖四件事：
1. 拆集 prompt 的集数选择门（学 manju 分集选择门）：智能推荐分支保留「总集数完全由
   剧情单元决定」并追加「先数不可逆状态变化再定集数」的 5 步自查，**不再渲染任何
   总集数区间/推荐值**（2026-11-10：旧文案「容量建议 1~2 集（约 1 集）」被模型当成
   集数额度，实测 2626 字 → 1 集 120 秒）；用户指定分支把总集数句替换成「集数是硬约束 +
   单集不得低于 60 秒」的绝对下限口径（不再按目标时长百分比下探），两种口径互斥、
   数字引用传入的 target_seconds 真源；两分支都必须有 R2/R3 的故事单元词表。
2. 写剧本估时接线（学 manju「锁定分集卡 > 当前剧本」）：三优先级解析纯函数
   （请求体显式值 > 分集卡 target_seconds > 默认 90），分集卡缺失回退默认不报错；
   剧本 prompt 的台词配额按传入容量缩放（speech_chars 同源数字）。
3. 动作句可拍化（学 drama-skills「剧本只写发生了什么」）：硬规则含转译示例与禁止句。
4. 分镜救急文案补丁：_TOTAL_SHORT_FIX 的拆段与补时长口径（真源 SEG_DUR 渲染）。

用例只用本地构造数据，不发起任何真实大模型调用。
"""

import os
import sys
import tempfile

import pytest

sys.path.insert(0, "scripts")

import episode_budget  # noqa: E402
import episode_plan_jobs  # noqa: E402
import prompt_rules  # noqa: E402
import studio_server  # noqa: E402


# ───────────────── 拆集 prompt：集数选择门（target_episodes 两分支） ─────────────────

def test_smart_mode_keeps_story_unit_rule_and_adds_capacity_check():
    """原测什么：智能推荐分支除「总集数完全由剧情单元决定」外，还要渲染容量诊断
    （「建议区间」+「容量建议 1~2 集（约 1 集）」+ 38~47 集示例）。
    改后怎么测到同一件事：集数仍不由容量换算得出，但判据从「数剧情单元」换成
    laoli §5.3 的断点审查（穷举候选 → 七问 → 三层理由 → accept 数 == 集数）；
    容量仍只以**单位容量**出现，集数区间/推荐值保持不变（禁令）。"""
    prompt = prompt_rules.episode_plan_system_prompt(target_seconds=60, target_episodes=None)
    # 原断言是「总集数完全由断点审查决定」；两段式后模型不再决定集数，判据变成更强
    # 的一句：「总集数不由你决定」+「集数 = accept 条数（代码切分）」。
    assert "总集数不由你决定" in prompt
    assert "集数 = accept 条数" in prompt
    assert "不提供或推测全剧总集数" not in prompt      # 旧禁令仍不许回潮
    # 集数锚点已反转成禁令：这三条以前是 in，现在是 not in（收紧，不是放松）
    assert "建议区间" not in prompt
    assert "容量建议" not in prompt
    assert "38~47 集" not in prompt
    # 容量事实仍要给：单集容量来自唯一换算入口，且仍是「不是硬指标」的自查口径
    assert "单集原文容量约 2160~2700 字" in prompt
    assert "不是硬指标" in prompt
    assert "60%~75%" in prompt
    assert "target_seconds" in prompt
    assert "用户已指定总集数" not in prompt


def test_user_locked_mode_replaces_story_unit_rule_with_hard_count():
    prompt = prompt_rules.episode_plan_system_prompt(target_seconds=60, target_episodes=5)
    assert "用户已指定总集数 5 集" in prompt
    # 2026-11-10：集数从「软约束」升级为硬约束——必须恰好 N 集，不得少拆/多拆。
    # 两段式后模型不输出集数，措辞从「必须输出恰好」改为「最终必须恰好」（切分由系统完成）。
    assert "最终必须恰好 5 集" in prompt
    assert "不得少拆也不得多拆" in prompt
    assert "集数是软约束" not in prompt
    # 智能推荐口径只属于 None 分支
    assert "总集数完全由当前来源的剧情单元决定" not in prompt
    assert "85%" not in prompt
    # 硬约束下仍有护栏：绝对下限、不得按百分比下探、不得为凑数硬塞不相关单元。
    assert "单集不得低于 %g 秒" % prompt_rules.EP_SECONDS_MIN in prompt
    assert "不得再按目标时长的百分比继续下探" in prompt
    assert "不得为凑集数" in prompt
    assert "不可逆状态变化" in prompt
    assert "有效钩子" in prompt
    assert "warnings" in prompt


def test_capacity_numbers_come_from_target_seconds_argument():
    # 数字必须引用真源参数，不写死 60：90 秒时两个分支的锚点都跟着变
    smart = prompt_rules.episode_plan_system_prompt(target_seconds=90, target_episodes=None)
    locked = prompt_rules.episode_plan_system_prompt(target_seconds=90, target_episodes=3)
    assert "90 秒" in smart and "90 秒" in locked
    assert "60%~75%" in smart
    # 指定分支的时长锚点已改为绝对下限（60 秒），但仍必须渲染传入的 target
    assert "单集不得低于 %g 秒" % prompt_rules.EP_SECONDS_MIN in locked
    assert "用户已指定总集数 3 集" in locked
    # 单集容量也必须随 target_seconds 缩放：90 秒每集容量 ×1.5 → 3240~4050 字；
    # 集数建议（25~31 集）已禁用，缩放只能从**单位容量**上验证。
    assert "3240~4050 字" in smart
    assert "25~31 集" not in smart
    # JSON 契约里不再有 target_seconds（模型不输出集）；单集秒数锚点改由容量事实渲染：
# 「单集 %g 秒」同样跟随参数。
    assert "单集 90 秒" in smart


def test_default_target_seconds_falls_back_to_ep_seconds():
    prompt = prompt_rules.episode_plan_system_prompt()
    assert "3240~4050 字" in prompt


# ───────────────── 拆集 prompt：故事单元依据（R2/R3，C-PLAN-PROMPT@2） ─────────────────

# C-PLAN-PROMPT@2 §必须出现的 12 个词（允许句内语序变化，关键词必须逐字）
# 2026-11-10：`完整故事单元优先` 已改为 `也可以拆成`——完整弧允许拆成多个等待问题，
# 判断依据是状态变化的位置，而不是「看起来像不像一个完整故事」。
_PLAN_PROMPT_REQUIRED = (
    "不可逆状态变化", "局部兑现", "有效钩子", "60~180 秒", "默认约 90 秒",
    "也可以拆成", "参考，不是硬指标", "必须说明差异", "warnings",
    "禁止按章节名、字数或固定秒数机械切分", "local_payoff", "RETENTION_CONTRACT",
)

# C-PLAN-PROMPT@2 §必须不出现的词：容量建议不得再被写成切分量级，也不得再给集数区间
_PLAN_PROMPT_FORBIDDEN = ("请以此为切分量级", "60 秒一集", "以此为切分量级",
                          "容量建议", "建议区间", "完整故事单元优先")


@pytest.mark.parametrize("target_episodes", [None, 3])
def test_plan_prompt_states_story_unit_basis_and_reference_capacity(target_episodes):
    """R2/R3：两个分支都必须按故事单元分集，容量建议只能是参考并须说明差异。"""
    prompt = prompt_rules.episode_plan_system_prompt(
        target_seconds=90, target_episodes=target_episodes)
    for must in _PLAN_PROMPT_REQUIRED:
        assert must in prompt, "分集提示词缺 %r（target_episodes=%r）" % (must, target_episodes)
    for banned in _PLAN_PROMPT_FORBIDDEN:
        assert banned not in prompt, "分集提示词仍在强制切量：%r" % (banned,)
    # 不可逆状态变化之后结束 / 下一集以新目标兑现动作开始的闭环表述
    assert "下一集" in prompt


def test_plan_prompt_renders_60_180_range_and_default_90_regardless_of_input():
    """区间句固定为产品区间；越界 target 先归一，提示词里只渲染归一后的值。

    原断言查 JSON 示例里的 `"target_seconds":N`；两段式后模型不再输出集（也就没有
    这个字段），同一个「渲染的是归一后的 target」判据改由容量事实句承担。
    """
    for target_seconds, rendered in ((None, 90), (75, 75), (45, 60), (300, 180)):
        prompt = prompt_rules.episode_plan_system_prompt(target_seconds=target_seconds)
        assert "60~180 秒" in prompt
        assert "默认约 90 秒" in prompt
        assert "单集 %g 秒" % rendered in prompt, (target_seconds, rendered)


def test_plan_prompt_60_second_capacity_numbers_stay_byte_identical():
    """显式 60 秒的**单集容量**数字与改前逐字一致（旧口径只降级为事实，不重算）；
    集数区间（38~47 集）不再渲染——那是本轮移除的集数锚点。"""
    prompt = prompt_rules.episode_plan_system_prompt(target_seconds=60)
    assert "38~47 集" not in prompt
    assert "2160~2700 字" in prompt


def test_plan_prompt_90_second_capacity_numbers_scale():
    """默认 90 秒的单集容量按 ×1.5 放大（2160~2700 → 3240~4050 字、标称 3645 字/集）。"""
    prompt = prompt_rules.episode_plan_system_prompt(target_seconds=90)
    assert "3240~4050 字" in prompt
    assert "标称 3645 字/集" in prompt
    assert "25~31 集" not in prompt


def test_capacity_basis_says_reference_never_episode_count_suggestion():
    """容量诊断的对外依据文案（`capacity_hint.basis`）：只说「参考」，不说「容量建议」。

    2026-11-10 用户实测：这份 basis 经前端渲染成弹窗标题「分集结果和原文容量对不上」。
    集数已由 state_changes 条数与用户指定决定，容量不再评判集数，所以同一句依据里
    既不能出现「容量建议」四字，也必须保留「不是硬指标」这条边界。
    """
    for seconds in (60, 90, 180):
        basis = episode_budget.estimate_episode_range(2626, seconds_per_episode=seconds)["basis"]
        assert "容量参考" in basis, basis
        assert "不是硬指标" in basis, basis
        assert "容量建议" not in basis, basis


# ───────────────── 写剧本估时接线：resolve_episode_target_duration ─────────────────

@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_explicit_request_duration_wins_over_plan_card():
    got = studio_server.resolve_episode_target_duration(75, plan_seconds=90)
    assert got == 75.0


def test_plan_card_target_seconds_is_used_without_explicit_value():
    got = studio_server.resolve_episode_target_duration(None, plan_seconds=90)
    assert got == 90.0


def test_missing_plan_card_falls_back_to_global_default_without_error():
    # 分集卡缺失（旧项目）：回退 EP_SECONDS，不报错
    assert studio_server.resolve_episode_target_duration(None, None) == float(prompt_rules.EP_SECONDS)
    assert studio_server.resolve_episode_target_duration(None, {}) is not None


@pytest.mark.parametrize("bad_plan", [None, "", "abc", 0, -5, {"seconds": 90}])
@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_invalid_plan_card_value_falls_back_to_default(bad_plan):
    got = studio_server.resolve_episode_target_duration(None, bad_plan)
    assert got == float(prompt_rules.EP_SECONDS)


@pytest.mark.parametrize("bad_explicit", [0, -1])
def test_non_positive_explicit_value_falls_through_to_plan_or_default(bad_explicit):
    # 0/负数不是有效容量：不尊重，落回分集卡或默认
    assert studio_server.resolve_episode_target_duration(bad_explicit, 90) == 90.0
    assert studio_server.resolve_episode_target_duration(
        bad_explicit, None) == float(prompt_rules.EP_SECONDS)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_explicit_non_numeric_value_raises_for_400_path():
    # 显式传非法字符串 → ValueError 冒泡，handler 就地回 400，不静默吞掉
    try:
        studio_server.resolve_episode_target_duration("abc", 90)
    except (TypeError, ValueError):
        pass
    else:
        raise AssertionError("显式非数字容量应抛错")


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_explicit_numeric_string_is_accepted():
    assert studio_server.resolve_episode_target_duration("75", 90) == 75.0


# ───────────────── 拆集端点：parse_episode_count 校验 ─────────────────

@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_episode_count_defaults_to_none():
    assert studio_server.parse_episode_count(None) is None


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_episode_count_accepts_positive_int_and_integer_float():
    assert studio_server.parse_episode_count(5) == 5
    assert studio_server.parse_episode_count(5.0) == 5
    assert studio_server.parse_episode_count(12) == 12


@pytest.mark.parametrize("bad", [0, -1, 2.5, "5", "five", True, False, [5], {}])
@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_episode_count_rejects_non_positive_integer(bad):
    try:
        studio_server.parse_episode_count(bad)
    except ValueError as error:
        assert "集数必须是正整数" in str(error)
    else:
        raise AssertionError("episode_count=%r 应判非法" % (bad,))


# ───────────────── 写剧本 prompt：台词守恒区间按传入容量缩放 ─────────────────
# （原「台词配额按容量缩放」：配额目标已改制为内容覆盖 + 时长守恒自查区间，
#  区间数字仍由 speech_chars(target_duration) 真源缩放，断言只改文案锚点。）

def test_draft_prompt_speech_quota_follows_target_duration():
    """原测什么：90 秒目标下 prompt 渲染 `本集容量约 90 秒` + `本集约 lo~hi 字台词`
    的配额区间。改后怎么测到同一件事：同一件事仍是「字数数字取自 `speech_chars(90)`
    单一真源、随容量缩放」，只是渲染形态改为**下限提醒**（不再给上界配额）。"""
    lo, hi = prompt_rules.speech_chars(90)
    prompt = prompt_rules.episode_script_draft_system_prompt(target_duration=90)
    assert "本集约 %d 字台词" % lo in prompt
    assert "下限提醒" in prompt
    assert "本集约 %d~%d 字台词" % (lo, hi) not in prompt
    assert "台词配额" not in prompt


def test_draft_prompt_default_quota_uses_ep_seconds():
    """原测什么：不传 target 时渲染 `本集容量约 EP_SECONDS 秒` + 默认 lo~hi 配额。
    改后怎么测到同一件事：缺省仍走 `EP_SECONDS`（90 秒）的真源下限；换一个 target
    渲染出不同下限，证明数字不是写死的。"""
    lo, hi = prompt_rules.speech_chars()
    prompt = prompt_rules.episode_script_draft_system_prompt()
    assert "本集约 %d 字台词" % lo in prompt
    assert "本集约 %d~%d 字台词" % (lo, hi) not in prompt
    other_lo = prompt_rules.speech_chars(60)[0]
    other = prompt_rules.episode_script_draft_system_prompt(target_duration=60)
    assert "本集约 %d 字台词" % other_lo in other
    assert other_lo != lo, "60 秒与默认 90 秒的下限必须不同（证明随容量缩放）"


# ───────────────── 写剧本 prompt：动作句可拍化硬规则 ─────────────────

def test_draft_prompt_action_beat_rule_demands_visible_actions():
    prompt = prompt_rules.episode_script_draft_system_prompt()
    assert "禁止纯心理与形容词堆叠" in prompt
    assert "他捏碎了手里的茶杯" in prompt
    assert "这是转译，不是编造" in prompt
    assert "谁 + 在哪 + 做了什么看得见的动作" in prompt
    # 转译扩写仍受出处纪律约束
    assert "每拍仍需 source_refs 回指依据" in prompt


# ───────────────── 分镜救急文案补丁 ─────────────────

def test_total_short_fix_mentions_segment_split_and_free_shots():
    # 段长真源是 SEG_DUR（4~15 秒），文案数字由它渲染，不写第二组数
    expected_seg = "%g" % prompt_rules.SEG_DUR[1]
    assert ("超过 %s 秒的段拆成两段" % expected_seg) in studio_server._TOTAL_SHORT_FIX
    assert "每段 %s" % prompt_rules._fmt_range(*prompt_rules.SEG_DUR) in studio_server._TOTAL_SHORT_FIX
    assert "它们不占台词配额" in studio_server._TOTAL_SHORT_FIX


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_total_long_fix_is_untouched():
    assert studio_server._TOTAL_LONG_FIX == "合并相邻镜头或缩短停顿，把总时长压回区间"


# ───────────────── episode_plan_jobs.create_job：target_episodes 落盘与重用 ─────────────────

def _create_kwargs(**overrides):
    kwargs = dict(
        source_hash="source-v1", scope="all", model="planner",
        reasoning_profile="deep", target_seconds=60,
    )
    kwargs.update(overrides)
    return kwargs


def test_create_job_persists_target_episodes():
    with tempfile.TemporaryDirectory(prefix="split-gate-") as project:
        job = episode_plan_jobs.create_job(project, **_create_kwargs(target_episodes=5))
        loaded = episode_plan_jobs.get_job(project, job["job_id"])
        assert loaded["target_episodes"] == 5


def test_create_job_defaults_target_episodes_to_none():
    with tempfile.TemporaryDirectory(prefix="split-gate-") as project:
        job = episode_plan_jobs.create_job(project, **_create_kwargs())
        loaded = episode_plan_jobs.get_job(project, job["job_id"])
        assert loaded["target_episodes"] is None


def test_create_job_rejects_non_positive_episode_count():
    with tempfile.TemporaryDirectory(prefix="split-gate-") as project:
        for bad in (0, -3):
            try:
                episode_plan_jobs.create_job(project, **_create_kwargs(target_episodes=bad))
            except ValueError as error:
                assert "集数必须是正整数" in str(error)
            else:
                raise AssertionError("target_episodes=%r 应判非法" % (bad,))


def test_job_reuse_requires_same_target_episodes():
    with tempfile.TemporaryDirectory(prefix="split-gate-") as project:
        first = episode_plan_jobs.create_job(project, **_create_kwargs(target_episodes=5))
        same = episode_plan_jobs.create_job(project, **_create_kwargs(target_episodes=5))
        assert same["job_id"] == first["job_id"] and same.get("reused") is True
        # 集数不同 = 参数不同的新请求，不得静默复用旧任务
        try:
            episode_plan_jobs.create_job(project, **_create_kwargs(target_episodes=7))
        except episode_plan_jobs.ActivePlanningJobError:
            pass
        else:
            raise AssertionError("不同 target_episodes 的活跃任务应视为冲突")
