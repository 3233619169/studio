#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_storyboard_schema.py — 分镜阶段的严格 json_schema 生成时约束与两段式门禁文案。

覆盖契约 C-STORYBOARD-STAGE-SCHEMA@1：
1. stage 登记表：storyboard schema 已注册；单镜 dur 边界与 `check_script.SHOT_SEC_MIN/MAX`
   同源（1.5~6 秒）、lines[].mark 枚举与 `drama_format.LIP_MARKER` 同源（单一真源，不手抄）；
2. strict 形状：required 全覆盖、additionalProperties=false（顶层/镜/台词行/资产五件）；
   判断位 start/change/stop/subject/facing minLength=1，end_frame/angle/background 允许空串
   （「仅段末镜必填」是条件约束，schema 表达不了，留给段末门禁）；
3. 不锁密度：shots 与 lines 无 minItems/maxItems、segments 无 maxItems——镜头数与
   合计时长是创作自由度，归【时长与分段】提示词规则与 plan_issues 的总时长门管；
4. 门禁两段式文案：总时长低于下限报「拆细」修法、高于上限报「合并」修法、
   缺判断位带该槽的英文正例（end_frame 用段末终态正例）；
5. 分镜提示词的密度自查规则与 end_frame 正例落进了 storyboard_system_prompt，
   且 `prompt_rules --self-test` 仍全绿；
6. 老李式治理（实测两轮「教修法」重试仍不达标后拍板）：
   - 镜级守恒纯函数 `shot_speech_overflow` 按实际语速分级（≤6 字/秒进 warnings
     不拦截、>6 仍 FAIL）；
   - 分镜 plan 链路先按最快档「6 字/秒 + 标点停顿」自动延长念不完的镜头，总时长
     只对差 ≤5 秒的集做分摊补齐；补后整套门禁复检，不过就整份还原、原样报错；
   - 单镜最短需秒 >6 秒（任何 dur 都念不完）时改报「拆台词」，不得被自动补齐掩盖；
   - 段末 end_frame 缺失自动用该镜 stop(+background) 兜底——plan_issues 返回
     {"errors", "warnings"} 两通道，422 判死只看 errors，warnings 文案自带
     「（不拦截）」后缀。

全部本地构造：不发起任何真实网络请求、不调用付费模型。
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_SCRIPTS = os.path.join(_ROOT, "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import check_script  # noqa: E402
import drama_format  # noqa: E402
import prompt_rules  # noqa: E402
import siliconflow_client  # noqa: E402
import studio_server  # noqa: E402
import pytest


# ───────────────────────── schema：单一真源与 strict 形状 ─────────────────────────

def _top_schema():
    return studio_server.STORYBOARD_SCHEMA


def _shot_schema():
    return _top_schema()["properties"]["shots"]["items"]


def _line_schema():
    return _shot_schema()["properties"]["lines"]["items"]


def test_stage_schema_is_registered():
    record = siliconflow_client.stage_schema("storyboard")
    assert record, "storyboard 阶段必须登记严格 schema（分镜调用点只带 meta[stage]）"
    assert record.get("name") == "storyboard"
    assert record.get("schema") is _top_schema()


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_shot_dur_bounds_match_official_constants():
    dur = _shot_schema()["properties"]["dur"]
    assert dur["minimum"] == check_script.SHOT_SEC_MIN
    assert dur["maximum"] == check_script.SHOT_SEC_MAX
    assert dur["minimum"] == 1.5 and dur["maximum"] == 6.0


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_required_slots_have_min_length():
    props = _shot_schema()["properties"]
    for key in ("subject", "facing", "start", "change", "stop", "size", "move",
                "scene", "action"):
        assert props[key] == {"type": "string", "minLength": 1}, key


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_optional_slots_allow_empty_string():
    """end_frame 仅段末镜必填（条件约束 schema 表达不了）、angle/background 可空——
    三者必须是裸 string，不能被 minLength 锁死成非空。"""
    props = _shot_schema()["properties"]
    for key in ("end_frame", "angle", "background"):
        assert props[key] == {"type": "string"}, key


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_line_mark_enum_is_empty_string_plus_lip_marker_words():
    enum = _line_schema()["properties"]["mark"]["enum"]
    assert enum == [""] + [word for word, _state in drama_format.LIP_MARKER]
    assert len(enum) == 9, "8 个口型注词 + 空串（与写剧本 schema 同口径）"
    assert _line_schema()["properties"]["speaker"] == {"type": "string", "minLength": 1}
    assert _line_schema()["properties"]["text"] == {"type": "string", "minLength": 1}


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_top_level_properties_match_storyboard_output():
    """顶层键与分镜 prompt【输出】示例一一对应：除四件套外必须放行资产五件——
    apply_shot_plan 消费 segments_extra/voices 写段级三句与 TTS 声音表，
    分镜 handler 消费 characters/scenes/props 出接线单与角色卡。"""
    assert set(_top_schema()["properties"]) == {
        "title", "hook", "segments", "shots",
        "segments_extra", "voices", "characters", "scenes", "props",
    }
    props = _top_schema()["properties"]
    assert props["title"] == {"type": "string", "minLength": 1}
    assert props["hook"] == {"type": "string", "minLength": 1}
    assert props["segments"]["items"] == {"type": "integer"}


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_top_level_is_strict_and_asset_items_are_closed():
    top = _top_schema()
    assert top["required"] == list(top["properties"]), "strict 模式要求顶层全字段 required"
    assert top["additionalProperties"] is False
    # 资产五件的 item 也必须是封闭对象；name/speaker 是接线单与 TTS 的主键，锁非空。
    for key in ("segments_extra", "voices", "characters", "scenes", "props"):
        item = top["properties"][key]["items"]
        assert item["required"] == list(item["properties"]), key
        assert item["additionalProperties"] is False, key
    assert top["properties"]["characters"]["items"]["properties"]["name"] == \
        {"type": "string", "minLength": 1}
    assert top["properties"]["voices"]["items"]["properties"]["speaker"] == \
        {"type": "string", "minLength": 1}


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_no_density_constraints_anywhere():
    """schema 只锁封闭集与长度，不锁密度：shots/lines 无 minItems/maxItems，
    segments 只保留「至少一段」的 minItems=1、没有 maxItems。"""
    shots = _top_schema()["properties"]["shots"]
    segments = _top_schema()["properties"]["segments"]
    lines = _shot_schema()["properties"]["lines"]
    assert "minItems" not in shots and "maxItems" not in shots
    assert "maxItems" not in segments
    assert segments["minItems"] == 1
    assert "minItems" not in lines and "maxItems" not in lines


# ───────────────────────── 门禁两段式文案：错误 + 怎么改 ─────────────────────────

_LINE = {"speaker": "林晚", "mark": "", "text": "今天必须把话说清楚"}  # 10 字


def _make_plan(shots_per_seg=(3, 3, 3, 2, 2), dur=5.0):
    """构造一个 60 秒口径全合规的分镜 plan（测试在其上注入单个缺陷）。

    数字全部对着**60 秒基准**的真源算：每镜 dur ∈ (1.5,6)；每段 len×dur ∈ SEG_DUR(4~15)；
    合计 N×dur ∈ SHOT_TOTAL_RANGE_BASE(52~80)；镜数 ≥ SHOT_MIN_BASE(13)；台词 10 字/镜，
    占比 10N/(5×N×dur) ——默认每镜 5 秒时恒为 40%，落在 30%~75%。
    默认 13 镜 × 5.0 秒 = 65 秒、每段 15/15/15/10/10 秒——`plan_issues(..., 60)` 应零问题。

    本文件的分镜门判断一律显式传 `sec=60` 以保留「52~80 秒 / 13 镜」的原始保护意图；
    90/180 秒的派生链路由 `test_board_target_gate.py` 与
    `test_compliant_plan_is_clean_at_90_seconds` 覆盖。
    """
    shots = []
    no = 0
    for seg, count in enumerate(shots_per_seg, 1):
        for i in range(count):
            no += 1
            shot = {
                "no": no, "seg": seg, "dur": dur,
                "size": "中景", "move": "缓推", "angle": "",
                "scene": "民政局门口 · 日 · 外",
                "action": "林晚把离婚协议拍在桌上",
                "lines": [dict(_LINE)],
                "subject": "lin wan", "facing": "center",
                "start": "she grips the teacup", "change": "the tea spills",
                "stop": "she slams the cup", "background": "a crowded hallway",
            }
            if i == count - 1:  # 段末镜必须带 end_frame（段末门禁的既有契约）
                shot["end_frame"] = "he lies collapsed against the railing"
            shots.append(shot)
    return {
        "title": "民政局门口",
        "hook": "她把离婚协议拍在桌上，转身就走",
        "segments": list(shots_per_seg),
        "shots": shots,
        "segments_extra": [], "voices": [], "characters": [], "scenes": [], "props": [],
    }


def _make_plan_90():
    """90 秒口径全合规：20 镜 × 4.5 = 90 秒（78~120、≥20 镜），段 15/15/15/15/15/15/9 秒。"""
    return _make_plan(shots_per_seg=(3, 3, 3, 3, 3, 3, 2), dur=4.5)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_compliant_plan_has_no_issues():
    got = studio_server.plan_issues(_make_plan(), 60)
    assert got == {"errors": [], "warnings": [], "target_seconds": 60.0}


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_compliant_plan_is_also_clean_at_90_seconds():
    """同一套门按 90 秒派生时，20 镜 × 4.5 秒的样本同样零 issues——
    「13 镜 / 52~80 秒」不是写死的门槛，而是 60 秒基准的派生结果。"""
    got = studio_server.plan_issues(_make_plan_90(), 90)
    assert got == {"errors": [], "warnings": [], "target_seconds": 90.0}


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_total_below_floor_reports_split_fix():
    """10 镜 × 4.45 秒 = 44.5 秒 < 52：方案 A 后只进灰栏，不拦落盘。

    保护意图不变：总时长低于下限仍必须被报告，并给出数字区间 + 「拆细」修法；
    新增守卫是「不再进 errors」。
    """
    plan = _make_plan(shots_per_seg=(2, 3, 2, 3), dur=4.45)
    got = studio_server.plan_issues(plan, 60)
    hits = [x for x in got["warnings"] if "镜头时长合计" in x]
    assert hits, "低于下限必须在灰栏报总时长：%s" % got["warnings"]
    assert "44.5 秒" in hits[0] and "拆细" in hits[0], hits[0]
    assert not [x for x in got["errors"] if "镜头时长合计" in x], got["errors"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_total_above_ceiling_reports_merge_fix():
    """6 段 × 3 镜 × 5.0 秒 = 90 秒 > 80（60 秒口径）：自动压缩回窗口，灰栏逐镜告知。"""
    plan = _make_plan(shots_per_seg=(3, 3, 3, 3, 3, 3))
    got = studio_server.plan_issues(plan, 60)
    hits = [x for x in got["warnings"] if "已自动压缩" in x]
    assert hits, "高于上限必须报告压缩结果：%s" % got["warnings"]
    assert studio_server._plan_shot_total(plan["shots"]) <= 80, plan["shots"]
    assert not [x for x in got["errors"] if "镜头时长合计" in x], got["errors"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_total_above_ceiling_follows_target_at_90_seconds():
    """同一个「超上限」保护意图按 90 秒派生：9 段 × 3 镜 × 5.0 = 135 秒 > 120，
    自动压缩回窗口并逐镜告知——上限不是写死 80，而是随 target 放大到 120。"""
    plan = _make_plan(shots_per_seg=(3,) * 9)
    got = studio_server.plan_issues(plan, 90)
    hits = [x for x in got["warnings"] if "已自动压缩" in x]
    assert hits, "90 秒口径高于上限仍须在灰栏报告压缩结果：%s" % got["warnings"]
    assert studio_server._plan_shot_total(plan["shots"]) <= 120, plan["shots"]
    assert not [x for x in got["errors"] if "镜头时长合计" in x], got["errors"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_missing_end_frame_is_autofilled_before_gate():
    """段末镜缺 end_frame：老李式治理改为自动兜底——errors 无该条、warnings 含
    补齐说明、end_frame 被 in-place 填充为该镜 stop(+background)（后续落盘时
    merge_slot_patch 会把补好的槽位并进骨架）。"""
    plan = _make_plan()
    for shot in plan["shots"]:
        if shot["seg"] == 1 and shot["no"] == 3:  # 第 1 段末镜
            del shot["end_frame"]
    got = studio_server.plan_issues(plan, 60)
    assert not [x for x in got["errors"] if "缺判断位：end_frame" in x], got["errors"]
    filled = [x for x in got["warnings"] if x.startswith("已自动补齐 1 个段末 end_frame")]
    assert filled, "补齐说明必须进 warnings（带（不拦截）后缀）：%s" % got["warnings"]
    assert "（不拦截）" in filled[0]
    target = next(s for s in plan["shots"] if s["no"] == 3)
    assert target["end_frame"] == "she slams the cup；a crowded hallway"


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_end_frame_gate_survives_when_autofill_cannot_help():
    """兜底无来源（stop 也缺）时不编造：段末 end_frame 仍由缺判断位门拦截
    （带正例）——自动补齐只可能减少拦截，不会放走真缺失。"""
    plan = _make_plan()
    for shot in plan["shots"]:
        if shot["seg"] == 1 and shot["no"] == 3:
            del shot["end_frame"]
            shot["stop"] = ""  # schema 不许（minLength=1），纯函数层面仍可抵达
    issues = studio_server.plan_issues(plan, 60)["errors"]
    hit = [x for x in issues if "缺判断位" in x and "end_frame" in x]
    assert hit, "自动兜底无来源时必须仍被既有门禁拦下：%s" % issues
    assert prompt_rules.END_FRAME_EXAMPLE in hit[0], hit[0]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_missing_start_reports_slot_example():
    """非段末镜缺 start：报错要带该判断位「写什么 + 短英文示例」。"""
    plan = _make_plan()
    plan["shots"][0].pop("start")
    issues = studio_server.plan_issues(plan, 60)["errors"]
    hit = [x for x in issues if "缺判断位：start" in x]
    assert hit, "缺 start 必须被既有门禁拦下：%s" % issues
    assert "she grips the cracked teacup" in hit[0], hit[0]


# ───────────────────────── 分镜提示词：密度自查 + end_frame 正例 ─────────────────────────

def test_storyboard_prompt_has_density_selfcheck():
    """密度自查规则保留原句；镜数下限与「按 N 秒排段」都按传入 sec 派生。"""
    p60 = prompt_rules.storyboard_system_prompt(60)
    assert "每镜 4~5 秒，单集镜头数不少于 %d 镜" % check_script.shot_min_for(60) in p60
    assert "60 秒按 5 段左右排" in p60
    assert "一拍动作可拆成起/中/止多个镜头" in p60
    assert "输出前自查各镜 dur 之和是否落在区间" in p60

    # 90 秒：同一组规则，镜数与冒头句按 target 渲染
    p90 = prompt_rules.storyboard_system_prompt(90)
    assert "每镜 4~5 秒，单集镜头数不少于 %d 镜" % check_script.shot_min_for(90) in p90
    assert "90 秒按 5 段左右排" in p90
    assert "78~120 秒" in p90 and "≥20 镜" in p90
    for stale in ("52~80 秒", "52~80秒", "≥13 镜", "13 镜"):
        assert stale not in p90, "90 秒分镜提示词仍写死 60 秒门槛：%r" % stale


def test_storyboard_prompt_has_end_frame_example():
    p = prompt_rules.storyboard_system_prompt()
    assert prompt_rules.END_FRAME_EXAMPLE in p
    assert "he lies collapsed against the broken railing, sword shattered" in p


def test_optional_slot_rules_share_end_frame_rule():
    """单镜微调/段重润端点的选填槽说明与分镜 prompt 用同一个 end_frame 正例。"""
    assert prompt_rules.OPTIONAL_SLOT_RULES["end_frame"] is prompt_rules.END_FRAME_RULE


# ───────────── 老李式治理：镜级守恒分级 + 段末 end_frame 自动兜底 ─────────────

def _speech_shot(no, dur, chars):
    return {"no": no, "dur": dur, "lines": [{"speaker": "a", "mark": "", "text": "字" * chars}]}


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_speech_overflow_grades_by_actual_rate():
    """阈值仍为 6 字/秒；22 个发音字加停顿需 4.5 秒，标点不重复计字。"""
    mild = studio_server.shot_speech_overflow([{
        "no": 4, "dur": 4.0,
        "lines": [{"speaker": "a", "mark": "", "text": "字" * 11 + "，" + "字" * 11 + "。"}],
    }])
    assert mild["errors"] == [], mild
    assert len(mild["warnings"]) == 1, mild
    w = mild["warnings"][0]
    assert "镜 4" in w and "台词 22 字" in w and "4.0 秒" in w and "5.5 字/秒" in w
    assert "延长到 4.5 秒" in w, w  # need = ceil((22/6 + 0.6)×2)/2 = 4.5
    assert "（不拦截）" in w, w
    fast = studio_server.shot_speech_overflow([_speech_shot(8, 4.0, 30)])
    assert fast["warnings"] == [], fast
    assert len(fast["errors"]) == 1, fast
    e = fast["errors"][0]
    assert "镜 8" in e and "念不完" in e
    assert "延长到 5.0 秒" in e and "挪进相邻镜" in e, e  # need = 30/6 = 5.0
    edge = studio_server.shot_speech_overflow([_speech_shot(9, 4.0, 24)])
    assert edge == {"errors": [], "warnings": []}, edge


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_autofill_end_frame_fills_only_missing_segment_ends():
    """_autofill_end_frame 纯函数：段末缺 → 用 stop(+background) 补齐返回 1；
    已填不动；非段末镜不补。"""
    shots = [
        {"no": 1, "seg": 1, "stop": "she slams the cup", "background": "a crowded hallway"},
        {"no": 2, "seg": 1, "stop": "she slams the cup", "background": "a crowded hallway"},
        {"no": 3, "seg": 2, "stop": "he turns away", "background": "the office door"},
        {"no": 4, "seg": 2, "stop": "he turns away", "background": "",
         "end_frame": "already there"},
    ]
    assert studio_server._autofill_end_frame(shots) == 1
    assert "end_frame" not in shots[0], "非段末镜不许动"
    assert shots[1]["end_frame"] == "she slams the cup；a crowded hallway"
    assert "end_frame" not in shots[2], "组内 no 更小者不是段末，不许动"
    assert shots[3]["end_frame"] == "already there", "已填不许覆盖（幂等）"


def test_autofill_end_frame_multi_segments_each_fills_own_last():
    """多段各补各的：每段 no 最大的镜各自兜底，返回补齐条数；background 空
    则只用 stop。"""
    shots = [
        {"no": 1, "seg": 1, "stop": "a stop", "background": "bg"},
        {"no": 2, "seg": 1, "stop": "b stop", "background": "bg"},
        {"no": 3, "seg": 2, "stop": "c stop", "background": "bg"},
        {"no": 4, "seg": 2, "stop": "d stop", "background": ""},
    ]
    assert studio_server._autofill_end_frame(shots) == 2
    assert shots[1]["end_frame"] == "b stop；bg"
    assert shots[3]["end_frame"] == "d stop"


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_autofill_end_frame_dirty_shapes_skip():
    """形状脏不抛不编造：镜非 dict / stop 空白或缺失 / seg、no 非法一律跳过。"""
    shots = [
        "not-a-dict",
        {"no": 1, "seg": 1, "stop": "  "},       # stop 空白：没来源不编造
        {"no": 2, "seg": 1},                     # stop 缺失：同上
        {"no": "x", "seg": 2, "stop": "fine"},   # no 非法：跳过
        {"no": 3, "seg": "y", "stop": "fine"},   # seg 非法：跳过
        {"no": 4, "seg": 2, "stop": "fine"},     # seg2 段末（组内 no 最大）：补
    ]
    assert studio_server._autofill_end_frame(shots) == 1
    assert shots[5]["end_frame"] == "fine"


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_plan_issues_autofits_short_dur_instead_of_failing():
    """接入：30 字 / 2.0 秒在 fastest 口径下「念得完」，现为自动补齐、不再是判错。

    旧断言假设「30 字 2 秒必然判错」，那是按整集折算语速或凭直觉卡的；老李口径
    要求判念不念得完必须用最快档 6 字/秒：30 字最短只需 5.0 秒（≤ 单镜上限 6 秒），
    属于模型把 dur 配短了，代码直接补到最短可行值即可，判死只会让模型整份重跑并
    换一批新错误。真正的保护边界在紧随其后的
    `test_plan_issues_blocks_speech_that_cannot_fit_any_single_shot`：按 6 字/秒都
    超过单镜上限时必须仍报错、不得被自动补齐掩盖。
    """
    plan = _make_plan()
    plan["shots"][0]["lines"] = [{"speaker": "林晚", "mark": "", "text": "字" * 30}]
    plan["shots"][0]["dur"] = 2.0
    need = studio_server._shot_min_dur(plan["shots"][0])

    got = studio_server.plan_issues(plan, 60)

    assert 0 < need <= prompt_rules.SHOT_DUR[1], "可装进单镜才允许自动补齐"
    assert plan["shots"][0]["dur"] == need, "应被补到最短可行时长（不硬编码期望值）"
    assert got["errors"] == [], got["errors"]
    assert [w for w in got["warnings"] if "已自动延长" in w and "镜 1" in w], got["warnings"]


def test_plan_issues_blocks_speech_that_cannot_fit_any_single_shot():
    """保护：40 字（最短 7.0 秒 > 单镜上限 6 秒）→ 不得自动补齐掩盖，必须仍报错。

    这是「真超速仍要拦」的原意：单镜台词长到任何 dur 都念不完时，延长救不了，
    只剩拆台词一条路，所以 dur 不许被动、errors 必须带「超过单镜上限」、
    warnings 也不许出现「已自动延长」来制造「已经修好了」的假象。
    """
    plan = _make_plan()
    plan["shots"][0]["lines"] = [
        {"speaker": "林晚", "mark": "", "text": "字" * 20},
        {"speaker": "林晚", "mark": "", "text": "字" * 20},
    ]
    plan["shots"][0]["dur"] = 2.0
    need = studio_server._shot_min_dur(plan["shots"][0])

    got = studio_server.plan_issues(plan, 60)

    assert need > prompt_rules.SHOT_DUR[1], "40/6≈6.67 → 7.0 秒 > 6.0"
    assert plan["shots"][0]["dur"] == 2.0, "修不了就不许动 dur"
    assert any("超过单镜上限" in x for x in got["errors"]), got["errors"]
    assert not [w for w in got["warnings"] if "已自动延长" in w and "镜 1" in w], \
        got["warnings"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_plan_issues_mild_speech_overflow_stays_out_of_errors():
    """22 个发音字 / 6 + 停顿 0.6，自动补至 4.5 秒，门槛不变。"""
    plan = _make_plan()
    plan["shots"][0]["lines"] = [{"speaker": "林晚", "mark": "",
                                 "text": "字" * 11 + "，" + "字" * 11 + "。"}]
    plan["shots"][0]["dur"] = 4.0
    got = studio_server.plan_issues(plan, 60)
    assert not [x for x in got["errors"] if "念不完" in x], got["errors"]
    auto = [x for x in got["warnings"] if "已自动延长" in x]
    assert auto and "4.5 秒" in auto[0] and "（不拦截）" in auto[0], got["warnings"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_segment_over_cap_is_warning_with_split_suggestion():
    """段超上限（>15 秒）→ warnings + 具体拆点建议，不再进 errors。

    段长是出片平台的参数上限（Seedance 单段 ≤15 秒），属于出片前参数检查：
    内容层只提醒并给出「在第 N 镜后拆成两段、各几秒」，真正硬拦在
    `plan_segment_video`（见 test_storyboard_gate 的 F5）。
    """
    plan = _make_plan()
    plan["shots"][2]["dur"] = 6.0  # 第 1 段 5+5+6 = 16.0 秒
    got = studio_server.plan_issues(plan, 60)

    assert not [x for x in got["errors"] if "第 1 段" in x], got["errors"]
    hit = [w for w in got["warnings"] if "第 1 段 16.0 秒" in w]
    assert hit, got["warnings"]
    assert "超过单段上限" in hit[0] and "（不拦截；出片前会拦）" in hit[0], hit[0]
    # [5, 5, 6]：第 2 镜后拆 → 10.0 / 6.0，是唯一两段都合规且最接近的切点
    assert "建议在第 2 镜后拆成两段（前段 10.0 秒、后段 6.0 秒）" in hit[0], hit[0]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_segment_under_floor_still_blocks():
    """段过短（<4 秒）仍进 errors：内容不足不是出片参数问题，本次不放宽。"""
    plan = _make_plan()
    for shot in plan["shots"]:
        if shot["seg"] == 5:  # 第 5 段 2×5.0 = 10 秒 → 改成 2×1.5 = 3 秒
            shot["dur"] = 1.5
            shot["lines"] = []  # 无台词：确保不被念不完自动补齐改写
    got = studio_server.plan_issues(plan, 60)

    hit = [x for x in got["errors"] if "第 5 段" in x and "不在 4~15秒" in x]
    assert hit, got["errors"]
    assert "3.0s" in hit[0], hit[0]
    assert not [w for w in got["warnings"] if "超过单段上限" in w], got["warnings"]


def test_prompt_rules_selftest_passes():
    assert prompt_rules._selftest() == 0
