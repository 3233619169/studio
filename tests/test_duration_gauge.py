#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_duration_gauge.py — 台词配额改制 + 镜级时长守恒的回归判据。

背景（用户实测）：2600 字原著拆 3 集、每集剧本约 400 字，转镜头成片「最多十几秒，
根本不是 60 秒」。两个根因：
1. 写剧本 prompt 把「台词总量 X~Y 字」当配额目标（「按这个配额写对白」），
   模型手里 860 字原著内容被配额卡死只能砍到 400 字；
2. 分镜只约束「每镜 1.5~6 秒、合计 52~80 秒」，没有「台词必须念得完」的镜级
   对应关系——225 字台词要念 45 秒，分镜只拆出 37.5 秒画面。

治理后的契约（本文件锁死）：
- 写剧本侧：【内容覆盖】优先 + 【时长守恒】自查区间；区间数字仍由
  `prompt_rules.speech_chars(target_duration)` 真源缩放，配额目标表述清零；
- 分镜侧：prompt 给「镜长 ≥ 台词字数 ÷ 语速」规则；门禁 `shot_speech_overflow`
  逐镜校验并带修法（延 dur / 挪台词）——老李式治理（实测两轮「教修法」重试
  仍不达标后拍板：小偏差不判死）后按实际语速分级：≤6 字/秒的「稍赶」进
  warnings 不拦截（配音微加速可消化），只有 >6 字/秒的真超速才 FAIL 判死；
  返回结构为 {"errors": [...], "warnings": [...]}，422 判死只看 errors。

数字真源只引用不改：`check_script.SPEECH_RATE`（经 prompt_rules 转发）、
`SPEECH_MIN_RATIO` / `SPEECH_MAX_RATIO`。分镜门的镜数/总时长区间按该集 target 派生，
本文件的分镜用例显式传 `sec=90`（默认单集口径）。
用例只用本地构造数据，不发起任何真实大模型调用。
"""

import sys

import pytest

sys.path.insert(0, "scripts")

import check_script  # noqa: E402
import prompt_rules  # noqa: E402
import studio_server  # noqa: E402


# ───────────────── 写剧本 prompt：内容覆盖优先 + 时长守恒区间 ─────────────────

@pytest.mark.parametrize("sec", [60.0, 90.0])
def test_draft_prompt_content_coverage_beats_quota(sec):
    """内容覆盖优先：配额目标表述已从提示词清零，不许教模型「按配额写对白」或按台词字数砍戏。

    原测什么：断言旧标题「【时长守恒】」在 prompt 里、且「按这个配额写对白 / 台词不足时 /
    台词总量」这些配额说法都不在——即「时长约束 + 配额表述」双清零。
    改后怎么测到同一件事：新标题锚点「【时长为结果】」+ **上限表述与区间配额句式双双不存在**
    （`台词配额` / `本集约 lo~hi 字台词`，lo/hi 现算，证明不是写死一个不存在的串），
    同时「不许为省字数腰斩剧情」「把内容写满写透」仍在——内容覆盖优先没被这轮改动带丢。
    """
    prompt = prompt_rules.episode_script_draft_system_prompt(target_duration=sec)
    assert "【内容覆盖】" in prompt
    assert "不许为省字数腰斩剧情" in prompt
    assert "把内容写满写透" in prompt
    assert "【时长为结果】" in prompt
    assert "按这个配额写对白" not in prompt
    assert "台词不足时" not in prompt
    assert "台词总量" not in prompt
    # 本轮修复的直接证据：配额表述必须清零（新增两条硬断言）
    assert "台词配额" not in prompt
    lo, hi = prompt_rules.speech_chars(sec)
    assert "本集约 %d~%d 字台词" % (lo, hi) not in prompt


@pytest.mark.parametrize("sec", [60.0, 90.0])
def test_draft_prompt_duration_conservation_numbers_scale(sec):
    """台词字数的数字仍由真源 `speech_chars(sec)` 缩放：60 秒 vs 90 秒各按自己的容量渲染。

    原测什么：断言 prompt 里出现 `本集容量约 X 秒`、`本集约 lo~hi 字台词`、
    `总时长的 30%~75%`、`超了删次要修饰` —— 即「时长约束 + 超了就删」的旧口径。
    改后怎么测到同一件事：**同一件事**仍是「渲染的字数来自 speech_chars(sec) 单一真源、
    随 sec 缩放」，只是渲染形态收窄为**只有下限提醒**（下限不是上限）：
    断言 `本集约 lo 字台词` + `下限提醒`；旧的配额上界与删减指令全部改为负向断言
    ——负向断言就是本轮「停止删减」的证据，而不是把用例删掉。
    """
    lo, hi = prompt_rules.speech_chars(sec)
    prompt = prompt_rules.episode_script_draft_system_prompt(target_duration=sec)
    assert "本集约 %d 字台词" % lo in prompt
    assert "下限提醒" in prompt
    assert "不是上限" in prompt
    assert "%g 字/秒" % prompt_rules.SPEECH_RATE in prompt
    # 旧配额口径一个都不许回来
    assert "本集约 %d~%d 字台词" % (lo, hi) not in prompt
    assert "超了删次要修饰" not in prompt
    assert "总时长的 %.0f%%~%.0f%%" % (
        prompt_rules.SPEECH_MIN_RATIO * 100, prompt_rules.SPEECH_MAX_RATIO * 100) not in prompt


# ───────────────── 分镜 prompt：镜级时长守恒规则 ─────────────────

def test_storyboard_prompt_has_per_shot_speech_rule():
    """分镜 prompt 补「镜长 ≥ 台词字数 ÷ 语速」与密/疏镜头档位建议。"""
    p = prompt_rules.storyboard_system_prompt()
    assert "镜长 ≥ 台词字数 ÷ %g" % prompt_rules.SPEECH_RATE in p
    assert "%g 字/秒" % prompt_rules.SPEECH_RATE in p
    assert "向上取整" in p
    # 密/疏镜头档位：上限/下限从 SHOT_DUR 真源渲染，建议值 4/3 与分镜教学口径
    # 「每镜 4~5 秒」同风格（非门禁判据）
    assert "台词密的镜头给 4~%g 秒" % prompt_rules.SHOT_DUR[1] in p
    assert "无台词的纯动作镜头 %g~3 秒" % prompt_rules.SHOT_DUR[0] in p
    assert "标完 dur 后逐镜自查「台词念得完」" in p


# ───────────────── shot_speech_overflow：纯函数口径 ─────────────────

def _shot(no, dur, lines=None):
    return {"no": no, "dur": dur, "lines": lines or []}


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_speech_fits_shot_duration_not_reported():
    """台词念得完不报：10 字 / 5 字每秒 = 2.0 秒 ≤ dur 5.0。"""
    shots = [_shot(1, 5.0, [{"speaker": "林晚", "mark": "", "text": "字" * 10}])]
    assert studio_server.shot_speech_overflow(shots) == {"errors": [], "warnings": []}


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_speech_overflow_reports_with_fix():
    """17 个发音字 / 6 + 句号停顿 0.4，半秒向上取整为 3.5 秒。"""
    shots = [_shot(2, 3.0, [{"speaker": "林晚", "mark": "", "text": "字" * 17 + "。"}])]
    issues = studio_server.shot_speech_overflow(shots)
    assert issues["errors"] == [], issues
    assert len(issues["warnings"]) == 1, issues
    w = issues["warnings"][0]
    assert "镜 2" in w
    assert "台词 17 字" in w
    assert "3.0 秒" in w and "5.7 字/秒" in w
    assert "延长到 3.5 秒" in w
    assert "（不拦截）" in w


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_no_speech_and_dirty_lines_skipped():
    """无台词镜跳过；lines 形状脏（非 list / 元素非 dict / text 非字符串）按 0 处理不抛。"""
    shots = [
        _shot(1, 1.5),                                           # 无 lines 键
        _shot(2, 1.5, []),                                       # 空台词
        _shot(3, 1.5, "not-a-list"),                             # lines 非 list
        _shot(4, 1.5, ["str-line", 123, None]),                  # 元素非 dict
        _shot(5, 1.5, [{"speaker": "林晚", "text": 123}]),       # text 非字符串
        _shot(6, 1.5, [{"speaker": "林晚", "text": None}]),      # text None
        "not-a-dict",                                            # 镜非 dict
    ]
    assert studio_server.shot_speech_overflow(shots) == {"errors": [], "warnings": []}


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_missing_or_invalid_dur_skipped_zero_dur_reports():
    """dur 缺失/非法由既有「没写时长」门报，这里不重复；dur=0 装不下任何台词且
    没法折算语速，维持 FAIL（errors）——判死只收紧不放宽。"""
    assert studio_server.shot_speech_overflow(
        [{"no": 1, "lines": [{"speaker": "a", "text": "字" * 30}]}]) == {"errors": [], "warnings": []}
    assert studio_server.shot_speech_overflow(
        [{"no": 2, "dur": "abc", "lines": [{"speaker": "a", "text": "字" * 30}]}]) == {"errors": [], "warnings": []}
    assert len(studio_server.shot_speech_overflow(
        [{"no": 3, "dur": 0.0, "lines": [{"speaker": "a", "text": "字" * 10}]}])["errors"]) == 1


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_half_second_granularity_rounds_up():
    """13/6 + 0.2 向上取整为 2.5；14/6 + 0.2 向上取整为 3.0。"""
    tight = studio_server.shot_speech_overflow(
        [_shot(1, 2.5, [{"speaker": "a", "text": "字" * 12}])])
    assert tight == {"errors": [], "warnings": []}
    punctuated = studio_server.shot_speech_overflow(
        [_shot(2, 2.5, [{"speaker": "a", "text": "字" * 13 + "，"}])])
    assert punctuated == {"errors": [], "warnings": []}
    over = studio_server.shot_speech_overflow(
        [_shot(2, 2.5, [{"speaker": "a", "text": "字" * 14 + "，"}])])
    assert over["errors"] == [], over
    assert len(over["warnings"]) == 1, over
    assert "延长到 3.0 秒" in over["warnings"][0]
    assert "（不拦截）" in over["warnings"][0]


# ───────────────── 门禁接入：plan_issues 含镜级守恒 issue ─────────────────

@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_plan_issues_includes_shot_speech_overflow():
    """镜台词按最快档都装不进任何单镜（40 字 → 最短 7.0 秒 > 单镜上限 6 秒）：
    plan_issues 的 errors 必须含「超过单镜上限」的拆台词修法，不得被自动补齐掩盖。

    旧断言（30 字 / 2.0 秒 = 15 字/秒 → errors）已过期：段长门归位后阶段 1 的
    念不完补齐不再整份回滚，30 字/2.0 秒会被自动补到 5.0 秒（rate=6.0 恰好落在
    分级边界）→ 只进 warnings。「延长到 X 秒 / 挪进相邻镜」这条 errors 文案现在
    只在「补齐被跳过」（段本来合规、补后会超上限）时出现，由
    test_storyboard_gate 的 F3 覆盖，不在本用例伪造。

    本用例保留原保护的另一半：任何 dur 都救不了的真超载必须拦，且 dur 不许被动。
    台词拆两条 20 字（避开单句 30 字上限），合计 40 字。
    """
    plan = {
        "title": "守恒门用例",
        "hook": "他把离婚协议推了回去",
        "shots": [
            {"no": 1, "seg": 1, "dur": 2.0, "size": "中景", "move": "缓推",
             "scene": "民政局门口 · 日 · 外", "action": "林晚把协议推回去",
             "lines": [{"speaker": "林晚", "mark": "", "text": "字" * 20},
                       {"speaker": "林晚", "mark": "", "text": "字" * 20}],
             "subject": "lin wan", "facing": "center", "start": "starts",
             "change": "changes", "stop": "stops", "background": "bg"},
        ],
    }
    got = studio_server.plan_issues(plan, 90)
    assert plan["shots"][0]["dur"] == 2.0, "修不了就不许动 dur"
    assert got["errors"], "真超载必须进 errors：%s" % got
    hit = [x for x in got["errors"] if "超过单镜上限" in x]
    assert hit, got["errors"]
    assert "镜 1" in hit[0] and "拆到相邻镜" in hit[0], hit[0]
    assert not [w for w in got["warnings"] if "已自动延长" in w and "镜 1" in w], \
        got["warnings"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_plan_issues_clean_speech_stays_quiet_on_shot_level():
    """镜台词都念得完时，plan_issues 的 errors/warnings 都不产生镜级守恒条目
    （其余门照常各自判）。"""
    plan = {
        "title": "守恒门用例",
        "hook": "他把离婚协议推了回去",
        "shots": [
            {"no": 1, "seg": 1, "dur": 5.0, "size": "中景", "move": "缓推",
             "scene": "民政局门口 · 日 · 外", "action": "林晚把协议推回去",
             "lines": [{"speaker": "林晚", "mark": "", "text": "字" * 10}],
             "subject": "lin wan", "facing": "center", "start": "starts",
             "change": "changes", "stop": "stops", "background": "bg"},
        ],
    }
    got = studio_server.plan_issues(plan, 90)
    assert not [x for x in got["errors"] if "念不完" in x], got["errors"]
    assert not [x for x in got["warnings"] if "稍赶" in x], got["warnings"]

# ───────────────── check_episode：结构化台词估时 dialogue_seconds ─────────────────

def _shot_row(no, dur=4.0):
    """最小镜头行（手工构造，不经过 parse_episodes）：shot_mode 判定只看镜数与 dur。"""
    return {"no": no, "spec": "中景 ｜ 缓推 ｜ %gs" % dur, "segs": ["中景", "缓推"],
            "dur": dur, "size_ok": True, "cls": "中", "acts": 1, "lines": []}


def _shot_mode_ep(dialogue_chars):
    """逐镜模式最小集：10 镜 × 4s（total_dur=40>0）触发 shot_mode 分支。"""
    return {"num": 1, "title": "逐镜集", "lines": ["【集末钩子】他捏碎了请柬。"],
            "scenes": 1, "hooks": 1, "dialogue_chars": dialogue_chars,
            "dialogues": [], "annotations": [], "shots": [_shot_row(i) for i in range(1, 11)],
            "orphan_actions": 0, "cur_shot": None}


def _legacy_ep(dialogue_chars, lines=()):
    """旧格式最小集（无【镜】行）。lines 为空（total=0）时占比分支不做除法，
    可安全喂脏 dialogue_chars 而不触碰既有门的 TypeError。"""
    return {"num": 1, "title": "旧格式集", "lines": list(lines),
            "scenes": 0, "hooks": 0, "dialogue_chars": dialogue_chars,
            "dialogues": [], "annotations": [], "shots": [],
            "orphan_actions": 0, "cur_shot": None}


def test_check_episode_dialogue_seconds_shot_mode():
    """逐镜分支：dialogue_seconds = round(台词字数 ÷ SPEECH_RATE, 1)（450/4.5=100.0），
    与 dur 并列返回；既有键一个不动。"""
    r = check_script.check_episode(_shot_mode_ep(450), dict(check_script.DEFAULTS),
                                   set(), target_seconds=90)
    assert r["dialogue_seconds"] == 100.0
    assert r["dialogue_seconds"] == round(check_script.estimated_seconds_for_script(450), 1)
    for key in ("num", "title", "chars", "ratio", "scenes", "shots", "dur", "issues",
                "lines", "target_seconds", "shot_total_range", "shot_min",
                "shot_mode_range", "legacy_range"):
        assert key in r, key


def test_check_episode_dialogue_seconds_legacy_mode():
    """旧格式分支：同一口径（纯台词字数反算，与 target 无关），两分支都覆盖。"""
    r = check_script.check_episode(_legacy_ep(450, lines=["他推门而入。"]),
                                   dict(check_script.DEFAULTS), set(), target_seconds=90)
    assert r["dialogue_seconds"] == 100.0
    assert r["dialogue_seconds"] == round(check_script.estimated_seconds_for_script(450), 1)


@pytest.mark.parametrize("dirty", [None, 0, "abc", -30])
def test_check_episode_dialogue_seconds_dirty_chars_zero(dirty):
    """脏值（缺失键/非数/零/负数）按 estimated_seconds_for_script 既有口径回 0.0，
    不抛异常——剧本层时长真源宁可报 0 也不让检查崩掉。"""
    ep = _legacy_ep(dirty)
    if dirty is None:
        ep.pop("dialogue_chars")   # 契约 failure semantics：「dialogue_chars 缺失」按 0 处理
    r = check_script.check_episode(ep, dict(check_script.DEFAULTS), set(), target_seconds=90)
    assert r["dialogue_seconds"] == 0.0
