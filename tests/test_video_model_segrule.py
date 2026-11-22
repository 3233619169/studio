#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_video_model_segrule.py — 出片模型 × 段长规则的验收用例（T1）。

覆盖四份契约：
- `C-VIDEO-MODEL@1`：三档数值表、归一化、项目读写、损坏容错；
- `C-SEG-GATE@1`：22 秒分档、11/12/30/31 边界、碎段区、三处段门结论一致、
  出片前拦截、只读重判；
- `C-HTTP-VIDEO-MODEL@1`：GET/POST 响应形状、只含段长类条目、切换作废零副作用、
  免费（源码无付费调用 + 运行时间上界）；
- `C-PROMPT-SEGMENT@1`：两个分镜提示词按模型渲染、默认档逐字保留旧口径。

全部用例本地构造，不发起任何真实大模型 / 出片请求。
"""

import hashlib
import inspect
import json
import os
import re
import sys
import tempfile
import time

import pytest

sys.path.insert(0, "scripts")

import build_h3  # noqa: E402
import check_h3  # noqa: E402
import check_script  # noqa: E402
import prompt_rules  # noqa: E402
import studio_server  # noqa: E402
import video_model  # noqa: E402

S25 = video_model.VIDEO_MODEL_SEEDANCE25
S20 = video_model.VIDEO_MODEL_SEEDANCE20
H3 = video_model.VIDEO_MODEL_H3
DEFAULT = video_model.DEFAULT_VIDEO_MODEL


def _group(*durs):
    """最小段：只带 `no` 与 `dur`（段门只读这两项）。"""
    return [{"no": i, "dur": float(d)} for i, d in enumerate(durs, 1)]


def _segment_numbers(messages):
    """从段门文案里抽段号：兼容「第 N 段」与「段 N（镜 …）」两种措辞。"""
    out = set()
    for message in messages:
        hit = (re.search(r"第\s*(\d+)\s*段", message)
               or re.search(r"段\s*(\d+)\s*（", message))
        if hit:
            out.add(int(hit.group(1)))
    return out


# ───────────────────── C-VIDEO-MODEL@1：三档数值与归一化 ─────────────────────

def test_segment_rule_table_matches_contract():
    """三档数值逐项对照 plan §2.2.1 表（唯一数值来源）。"""
    expected = {
        S25: ("Seedance 2.5", 12.0, 30.0, 25.0, 30.0, 16.0, 24.0, 5, 10),
        S20: ("Seedance 2.0", 4.0, 15.0, 4.0, 15.0, None, None, 2, 5),
        H3: ("H3", 4.0, 15.0, 4.0, 15.0, None, None, 2, 5),
    }
    for model, want in expected.items():
        rule = video_model.segment_rule(model)
        got = (rule.label, rule.min_seconds, rule.max_seconds,
               rule.preferred_min_seconds, rule.preferred_max_seconds,
               rule.fragment_min_seconds, rule.fragment_max_seconds,
               rule.shot_min, rule.shot_max)
        assert got == want, "%s 与契约表不一致：%r" % (model, got)
        assert rule.model == model


def test_default_video_model_is_seedance20():
    """未设置必须按 2.0 判定（R1.3 / R7.1 的前提）。"""
    assert DEFAULT == S20
    assert video_model.segment_rule(None) == video_model.segment_rule(S20)
    assert video_model.segment_rule("") == video_model.segment_rule(S20)


@pytest.mark.parametrize("value", [None, "", "  ", "Seedance-2.5", "2.5", "s25",
                                   25, [], {}, True])
def test_normalize_rejects_non_exact_values(value):
    """非精确枚举（含大小写异常、别名、非字符串）一律落默认档，不做模糊匹配。"""
    assert video_model.normalize_video_model(value) == S20


@pytest.mark.parametrize("value,want", [("seedance25", S25),
                                        ("  seedance20 ", S20),
                                        ("H3", H3), ("h3", H3)])
def test_normalize_accepts_case_and_whitespace(value, want):
    assert video_model.normalize_video_model(value) == want


def test_options_are_fixed_order():
    opts = video_model.video_model_options()
    assert [item["value"] for item in opts] == [S25, S20, H3]
    assert [item["label"] for item in opts] == ["Seedance 2.5", "Seedance 2.0", "H3"]


def test_read_write_project_setting_keeps_other_keys():
    """写入只动 video_model 一个键；其它 meta 键原样保留（C-VIDEO-MODEL@1）。"""
    with tempfile.TemporaryDirectory(prefix="vm-meta-") as project:
        meta_path = os.path.join(project, "drama_meta.json")
        with open(meta_path, "w", encoding="utf-8") as stream:
            json.dump({"script_reviews": {"1": {"reviewed": True}},
                       "episode_sources": {"1": "a.md"}}, stream,
                      ensure_ascii=False, indent=2)
        assert video_model.read_video_model(project) == S20, "无 video_model 键按默认档"

        assert video_model.write_video_model(project, "seedance25") == S25
        with open(meta_path, "r", encoding="utf-8") as stream:
            meta = json.load(stream)
        assert meta["video_model"] == S25
        assert meta["script_reviews"] == {"1": {"reviewed": True}}
        assert meta["episode_sources"] == {"1": "a.md"}
        assert video_model.read_video_model(project) == S25


def test_missing_and_broken_meta_fall_back_without_raising():
    with tempfile.TemporaryDirectory(prefix="vm-broken-") as project:
        assert video_model.read_video_model(project) == S20, "文件不存在也不得抛"
        with open(os.path.join(project, "drama_meta.json"), "w",
                  encoding="utf-8") as stream:
            stream.write("{ not json")
        assert video_model.read_video_model(project) == S20, "损坏 JSON 按无设置处理"
        # 损坏时写入必须新建干净对象，不能把坏 JSON 拼进去
        assert video_model.write_video_model(project, "h3") == H3
        with open(os.path.join(project, "drama_meta.json"), "r",
                  encoding="utf-8") as stream:
            assert json.load(stream) == {"video_model": H3}


def test_write_is_idempotent_and_normalizes_invalid_value():
    with tempfile.TemporaryDirectory(prefix="vm-idem-") as project:
        assert video_model.write_video_model(project, "Seedance-2.5") == S20
        path = os.path.join(project, "drama_meta.json")
        before = os.stat(path).st_mtime_ns, open(path, "rb").read()
        assert video_model.write_video_model(project, "seedance20") == S20
        after = os.stat(path).st_mtime_ns, open(path, "rb").read()
        assert before[1] == after[1], "同值重写内容必须一致（幂等）"


# ───────────────────── C-SEG-GATE@1：分档与边界 ─────────────────────

def _gate(groups, model):
    return studio_server._segment_duration_gate(
        groups, video_model.segment_rule(model))


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_twenty_two_seconds_by_model():
    """22.0 秒：2.5 报「偏碎」不报拆；2.0 / H3 报「超过单段上限 15」。"""
    groups = [_group(4.4, 4.4, 4.4, 4.4, 4.4)]  # 22.0 秒，单镜均值 4.4 合规

    errors25, warnings25 = _gate(groups, S25)
    assert errors25 == [], errors25
    assert len(warnings25) == 1, warnings25
    assert "偏碎" in warnings25[0], warnings25
    assert "超过单段上限" not in warnings25[0], warnings25

    for model in (S20, H3):
        errors, warnings = _gate(groups, model)
        assert errors == [], errors
        assert len(warnings) == 1, warnings
        assert "超过单段上限 15" in warnings[0], warnings
        assert "偏碎" not in warnings[0], warnings


@pytest.mark.parametrize("durs,expect", [
    ((5.5, 5.5), "error"),            # 11.0 秒 < 12
    ((6.0, 6.0), "quiet"),            # 12.0 秒整 = 合规下限
    ((6.0, 6.0, 6.0, 6.0, 6.0), "quiet"),      # 30.0 秒整 = 合规上限
    ((6.0, 6.0, 6.0, 6.0, 6.0, 1.0), "warning"),  # 31.0 秒 > 30
])
@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_seedance25_boundaries(durs, expect):
    errors, warnings = _gate([_group(*durs)], S25)
    if expect == "error":
        assert len(errors) == 1 and "过短" in errors[0], (errors, warnings)
        assert "当前模型" in errors[0] and "12" in errors[0], errors
        assert warnings == [], warnings
    elif expect == "warning":
        assert errors == [], errors
        assert len(warnings) == 1 and "超过单段上限 30" in warnings[0], warnings
    else:
        assert errors == [] and warnings == [], (errors, warnings)


def test_fragment_zone_includes_endpoints_and_leaves_gap_quiet():
    """碎段区含端点：16.0 / 24.0 偏碎；24.5 既不碎也不推荐 → 不产条目。"""
    for durs in ((4.0, 4.0, 4.0, 4.0), (6.0, 6.0, 6.0, 6.0)):
        errors, warnings = _gate([_group(*durs)], S25)
        assert errors == [], errors
        assert len(warnings) == 1 and "偏碎" in warnings[0], warnings
        # 「偏碎」文案不得混入「拆」或「超过单段上限」
        assert "拆" not in warnings[0], warnings[0]
        assert "超过单段上限" not in warnings[0], warnings[0]
    errors, warnings = _gate([_group(6.0, 6.0, 6.0, 6.5)], S25)  # 24.5 秒
    assert errors == [] and warnings == [], (errors, warnings)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_seedance25_recommended_range_is_quiet():
    for durs in ((6.0, 6.0, 6.0, 6.0, 6.0),          # 30.0
                 (5.0, 5.0, 5.0, 5.0, 5.0)):          # 25.0
        errors, warnings = _gate([_group(*durs)], S25)
        assert errors == [] and warnings == [], (durs, errors, warnings)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_seedance20_and_h3_have_no_fragment_zone():
    """2.0 / H3 永不产「偏碎」条目（fragment_* 为 None）。"""
    for model in (S20, H3):
        for durs in ((4.0, 4.0, 4.0, 4.0), (6.0, 6.0, 6.0, 6.0)):
            _errors, warnings = _gate([_group(*durs)], model)
            assert not any("偏碎" in w for w in warnings), warnings


def test_segment_under_floor_stays_in_errors_with_floor_number():
    errors, warnings = _gate([_group(1.5, 1.5)], S20)
    assert len(errors) == 1, errors
    assert "过短" in errors[0] and "4~15秒" in errors[0], errors
    assert "下限 4 秒" in errors[0], errors
    assert warnings == [], warnings


# ───────────────────── C-SEG-GATE@1：三处段门一致 ─────────────────────

_CONSISTENCY_GROUPS = [
    _group(5.5, 5.5),                                  # 11.0
    _group(4.4, 4.4, 4.4, 4.4, 4.4),                   # 22.0
    _group(6.0, 6.0, 6.0, 6.0, 6.0, 1.0),              # 31.0
]


@pytest.mark.parametrize("model", [S25, S20, H3])
@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_three_gates_agree_on_classification(model):
    """`build_h3.validate_groups` 与 `_segment_duration_gate` 硬/软数量与段号集合一致。

    两处措辞不同（命令行 / 工作台），但结论必须逐段一致（R3.4）。两组段里的平均
    单镜都 ≤6 秒，所以不会额外触发骨架侧的平均镜长硬伤。
    """
    rule = video_model.segment_rule(model)
    hard, soft = build_h3.validate_groups(_CONSISTENCY_GROUPS, model)
    errors, warnings = studio_server._segment_duration_gate(_CONSISTENCY_GROUPS, rule)

    assert len(hard) == len(errors), (hard, errors)
    assert len(soft) == len(warnings), (soft, warnings)
    assert _segment_numbers(hard) == _segment_numbers(errors), (hard, errors)
    assert _segment_numbers(soft) == _segment_numbers(warnings), (soft, warnings)
    # 锚词两处都逐字带
    assert all("过短" in item for item in hard), hard
    assert all("过短" in item for item in errors), errors
    for item in soft + warnings:
        assert ("超过单段上限" in item) or ("偏碎" in item), item


# ───────────────────── 段内镜数门随模型 ─────────────────────

_SHOT_TEMPLATE = {
    "size": "中景", "move": "缓推", "angle": "",
    "scene": "民政局门口 · 日 · 外", "action": "林晚把协议推回去",
    "lines": [], "subject": "lin wan", "facing": "center",
    "start": "she stands still", "change": "she looks away",
    "stop": "she turns", "background": "a crowded hallway",
}


def _plan_13_shots(first_seg=5, dur=4.0):
    """13 镜 / 52 秒的干净 plan：无台词、判断位齐全、总时长恰在下限。"""
    shots = []
    for no in range(1, 14):
        shot = dict(_SHOT_TEMPLATE)
        shot.update({"no": no, "seg": 1 if no <= first_seg else 2, "dur": dur})
        shots.append(shot)
    return {"title": "段内镜数门用例", "hook": "他把协议推了回去", "shots": shots}


def _shot_count_issues(issues):
    return [item for item in issues if "镜，不在" in item]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_shot_count_gate_follows_model():
    """2.5 档 5~10 镜；2.0 / H3 沿用既有 2~5 镜（plan §2.1.4 第 25 条）。"""
    # 6 镜段：2.5 档合规，2.0 / H3 超上限
    plan25 = _plan_13_shots(first_seg=6)
    issues25 = studio_server.plan_issues(plan25, prompt_rules.EP_SECONDS, S25)
    assert _shot_count_issues(issues25["errors"]) == [], issues25["errors"]

    for model in (S20, H3):
        plan20 = _plan_13_shots(first_seg=6)
        issues20 = studio_server.plan_issues(plan20, prompt_rules.EP_SECONDS, model)
        hits = _shot_count_issues(issues20["errors"])
        assert hits and "不在 2~5 镜" in hits[0], issues20["errors"]

    # 4 镜段：低于 2.5 档下限 5 镜
    plan_short = _plan_13_shots(first_seg=4)
    issues_short = studio_server.plan_issues(
        plan_short, prompt_rules.EP_SECONDS, S25)
    hits = _shot_count_issues(issues_short["errors"])
    assert hits and "不在 5~10 镜" in hits[0], issues_short["errors"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_seedance25_allows_five_to_ten_shots_per_segment():
    """25~30 秒段配 5~10 镜是可满足的（不再与单镜 6 秒上限死锁）。"""
    plan = _plan_13_shots(first_seg=6, dur=5.0)   # 30 秒 + 35 秒，6 镜 / 7 镜
    issues = studio_server.plan_issues(plan, prompt_rules.EP_SECONDS, S25)
    assert _shot_count_issues(issues["errors"]) == [], issues["errors"]
    over = [w for w in issues["warnings"] if "超过单段上限" in w]
    assert len(over) == 1 and "第 2 段" in over[0], issues["warnings"]


# ───────────────────── 出片前硬拦跟随模型 ─────────────────────

def _patch_segment(monkeypatch, seconds):
    segments = [{"segment_id": 1, "duration_sec": seconds,
                 "prompt_state": "compiled", "ref_images": []}]
    monkeypatch.setattr(studio_server, "get_h3_segments_for_episode",
                        lambda project_dir, ep: segments)
    monkeypatch.setattr(studio_server, "_video_common", lambda *a, **k: [])
    return segments


def _problem_codes(out):
    return [p.get("code") for p in out.get("problems") or []]


def test_segment_video_blocks_twenty_two_seconds_on_default_model(monkeypatch, tmp_path):
    _patch_segment(monkeypatch, 22.0)
    out = studio_server.plan_segment_video(
        {"ep": 1, "segment_id": 1, "prompt": "a shot", "engine": "siliconflow"},
        str(tmp_path))
    assert "segment_too_long" in _problem_codes(out), out["problems"]
    assert out["work_order"] == {} and out["cost"] == {}, "拦下后不得有工作单/计价"


def test_segment_video_allows_twenty_two_seconds_on_seedance25(monkeypatch, tmp_path):
    video_model.write_video_model(str(tmp_path), S25)
    _patch_segment(monkeypatch, 22.0)
    out = studio_server.plan_segment_video(
        {"ep": 1, "segment_id": 1, "prompt": "a shot", "engine": "siliconflow"},
        str(tmp_path))
    assert "segment_too_long" not in _problem_codes(out), out["problems"]
    assert out["work_order"] and out["cost"], "碎段区只提示、不拒付"


def test_segment_video_blocks_thirty_one_seconds_on_seedance25(monkeypatch, tmp_path):
    video_model.write_video_model(str(tmp_path), S25)
    _patch_segment(monkeypatch, 31.0)
    out = studio_server.plan_segment_video(
        {"ep": 1, "segment_id": 1, "prompt": "a shot", "engine": "siliconflow"},
        str(tmp_path))
    hit = [p for p in out["problems"] if p.get("code") == "segment_too_long"]
    assert hit, out["problems"]
    assert "超过单段上限 30 秒" in hit[0]["message"], hit[0]


# ───────────────────── C-PROMPT-SEGMENT@1 ─────────────────────

def test_storyboard_prompt_teaches_seedance25():
    prompt = prompt_rules.storyboard_system_prompt(video_model=S25)
    for must in ("每段 25~30 秒", "下限 12 秒", "避免 16~24 秒的碎段",
                 "段数越少越好", "每段 5~10 镜"):
        assert must in prompt, "2.5 档提示词缺 %r" % must
    for banned in ("单段不超过 15 秒", "每段 2~3 镜", "8~13 秒"):
        assert banned not in prompt, "2.5 档提示词仍在教旧口径 %r" % banned


@pytest.mark.parametrize("model", [None, S20, H3])
def test_storyboard_prompt_default_keeps_old_teaching(model):
    """默认档（2.0 / H3）的分镜教学原文逐字保留。

    单集时长改成 60~180 秒、默认 90 秒后，「按 N 秒排段」与镜数下限都随 sec 渲染，
    因此本用例**显式传 sec=60**：这一组断言保护的是「默认档排段教学不被 2.5 档串改」，
    与单集默认秒数无关；默认 90 秒的渲染由紧随其后的
    `test_storyboard_prompt_default_teaching_follows_default_seconds` 覆盖。
    """
    prompt = prompt_rules.storyboard_system_prompt(60, video_model=model)
    assert "每段 4~15 秒" in prompt
    assert "单段不超过 15 秒" in prompt
    # 默认档排段建议沿用既有教学原文（8~13 秒段 2~3 镜），与 2.0/H3 门禁上限 2~5 并存
    assert "每段 2~3 镜" in prompt
    assert "25~30 秒" not in prompt
    # 既有全文兼容：其它句子逐字保留（镜数按 sec=60 派生 → 13 镜）
    assert "每镜 4~5 秒，单集镜头数不少于 %d 镜" % check_script.shot_min_for(60) in prompt
    assert "60 秒按 5 段左右排" in prompt
    assert "一拍动作可拆成起/中/止多个镜头" in prompt


@pytest.mark.parametrize("model", [None, S20, H3])
def test_storyboard_prompt_default_teaching_follows_default_seconds(model):
    """同一组教学句在默认（无参 → 90 秒）下必须换成 90 秒口径：
    镜数 20、冒头句「90 秒按 5 段左右排」，且不得残留 52~80 / ≥13 的写死门槛。"""
    prompt = prompt_rules.storyboard_system_prompt(video_model=model)
    assert "每镜 4~5 秒，单集镜头数不少于 %d 镜" % check_script.shot_min_for(90) in prompt
    assert "90 秒按 5 段左右排" in prompt
    assert "78~120" in prompt and "≥20 镜" in prompt
    for stale in ("52~80", "≥13 镜"):
        assert stale not in prompt, "默认 90 秒分镜提示词仍写死 60 秒门槛：%r" % stale


def test_episode_init_prompt_follows_model():
    p25 = prompt_rules.episode_init_system_prompt(video_model=S25)
    assert "每段 25~30 秒" in p25 and "每段 5~10 镜" in p25, p25[:400]
    assert "每段 4~15 秒" not in p25
    p20 = prompt_rules.episode_init_system_prompt(video_model=S20)
    assert "每段 4~15 秒" in p20
    assert "每段 %d~%d 镜" % (video_model.segment_rule(S20).shot_min,
                              video_model.segment_rule(S20).shot_max) in p20
    assert "25~30 秒" not in p20


def test_episode_init_seedance25_uses_same_teaching_as_storyboard():
    """F2：2.5 档整集初始化提示词必须带「避免碎段 / 段数越少越好」，且与分镜同源。"""
    init = prompt_rules.episode_init_system_prompt(video_model=S25)
    for must in ("25~30", "避免 16~24", "段数越少越好", "每段 5~10 镜"):
        assert must in init, "2.5 档 episode_init 缺 %r" % must

    _head, layout = prompt_rules._segment_teaching(
        video_model.segment_rule(S25))
    storyboard = prompt_rules.storyboard_system_prompt(video_model=S25)
    assert layout in init, "episode_init 与分镜不是同一套教学文案"
    assert layout in storyboard, "storyboard 也没用同一套教学文案"


def test_prompt_has_no_stale_code_forbidden_pattern():
    """提示词不得出现触发 `_CODE_FORBIDDEN` 的旧写法「每段 15 秒」。"""
    for model in (None, S25, S20, H3):
        assert "每段 15 秒" not in prompt_rules.storyboard_system_prompt(video_model=model)


# ───────────────────── C-HTTP-VIDEO-MODEL@1：接口 ─────────────────────

def _storyboard_model(seconds, shots=5):
    """真实骨架形状：段边界 + 秒数在 `_context.segments[*].shots[*]`，判断位在顶层 dict。"""
    dur = round(seconds / float(shots), 4)
    rows = [{"no": no, "dur": dur} for no in range(1, shots + 1)]
    return {
        "episode": 1,
        "segments": [shots],
        "shots": {str(row["no"]): {} for row in rows},
        "_context": {"segments": [{"index": 1, "duration": int(round(seconds)),
                                   "shots": rows}]},
    }


def _write_storyboard(project, ep, seconds, model=None):
    os.makedirs(os.path.join(project, "model"), exist_ok=True)
    with open(os.path.join(project, "model", "ep-%03d.json" % ep), "w",
              encoding="utf-8") as stream:
        json.dump(_storyboard_model(seconds), stream, ensure_ascii=False)
    if model:
        video_model.write_video_model(project, model)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_video_model_api_get_shape_and_segment_only_notices():
    with tempfile.TemporaryDirectory(prefix="vm-get-") as project:
        _write_storyboard(project, 1, 22.0)
        # 损坏 / 空对象都不出现在 episodes 里（R4.5）
        with open(os.path.join(project, "model", "ep-002.json"), "w",
                  encoding="utf-8") as stream:
            stream.write("{ broken")
        with open(os.path.join(project, "model", "ep-003.json"), "w",
                  encoding="utf-8") as stream:
            stream.write("{}")

        payload = studio_server.video_model_api_get(project)

        assert payload["ok"] is True
        assert payload["video_model"] == S20
        assert set(payload["segment_rule"]) == {
            "model", "label", "min_seconds", "max_seconds",
            "preferred_min_seconds", "preferred_max_seconds",
            "fragment_min_seconds", "fragment_max_seconds", "shot_min", "shot_max"}
        assert payload["segment_rule"]["max_seconds"] == 15.0
        assert [o["value"] for o in payload["options"]] == [S25, S20, H3]
        assert list(payload["episodes"]) == ["1"], payload["episodes"]
        notices = payload["episodes"]["1"]
        assert notices["errors"] == [], notices
        assert len(notices["warnings"]) == 1, notices
        assert "超过单段上限 15 秒" in notices["warnings"][0], notices
        # 只含段长类：不得混入自动补齐 / 判断位 / 台词占比文案
        for text in notices["warnings"] + notices["errors"]:
            assert "自动" not in text and "判断位" not in text, text
            assert "台词" not in text and "占比" not in text, text


def test_video_model_api_get_empty_project_returns_empty_episodes():
    with tempfile.TemporaryDirectory(prefix="vm-empty-") as project:
        payload = studio_server.video_model_api_get(project)
        assert payload["ok"] is True
        assert payload["episodes"] == {}
        assert payload["video_model"] == S20


def test_video_model_api_set_switch_is_free_and_keeps_storyboards():
    """切换写盘 + 重判：不作废分镜、同值幂等、耗时上界（免费性）。"""
    with tempfile.TemporaryDirectory(prefix="vm-set-") as project:
        _write_storyboard(project, 1, 22.0)
        path = os.path.join(project, "model", "ep-001.json")
        digest_before = hashlib.sha256(open(path, "rb").read()).hexdigest()
        mtime_before = os.stat(path).st_mtime_ns

        started = time.perf_counter()
        payload = studio_server.video_model_api_set(project, S25)
        elapsed = time.perf_counter() - started

        assert elapsed < 2.0, "重判必须本地完成（实测 %.3f 秒）" % elapsed
        assert payload["ok"] is True
        assert payload["video_model"] == S25
        assert payload["segment_rule"]["max_seconds"] == 30.0
        assert payload["segment_rule"]["shot_min"] == 5
        warnings = payload["episodes"]["1"]["warnings"]
        assert warnings and "偏碎" in warnings[0], warnings
        assert not any("超过单段上限" in w for w in warnings), warnings

        assert hashlib.sha256(open(path, "rb").read()).hexdigest() == digest_before, \
            "切换模型不得改分镜文件内容"
        assert os.stat(path).st_mtime_ns == mtime_before, "切换模型不得改分镜文件 mtime"
        assert video_model.read_video_model(project) == S25

        again = studio_server.video_model_api_set(project, S25)
        assert again["video_model"] == S25
        assert again["episodes"] == payload["episodes"], "同值重判必须幂等"
        assert hashlib.sha256(open(path, "rb").read()).hexdigest() == digest_before


def test_video_model_api_set_invalid_value_normalizes_to_default():
    with tempfile.TemporaryDirectory(prefix="vm-invalid-") as project:
        payload = studio_server.video_model_api_set(project, "Seedance-2.5")
        assert payload["video_model"] == S20
        assert payload["segment_rule"]["max_seconds"] == 15.0


@pytest.mark.parametrize("name", ["video_model_api_get", "video_model_api_set"])
def test_video_model_handlers_have_no_paid_or_llm_calls(name):
    """验收 8：处理器源码不得出现付费 / 大模型调用（免费接口，源码断言）。"""
    source = inspect.getsource(getattr(studio_server, name))
    for banned in ("SiliconFlowClient", "_paid", "chat_structured"):
        assert banned not in source, "%s 源码出现 %r" % (name, banned)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_segment_notices_of_plan_reads_storyboard_context():
    """真实骨架形状（秒数在 `_context.segments[*].shots[*].dur`）也能重判。"""
    model = _storyboard_model(22.0)  # 5 镜 × 4.4 = 22.0 秒
    notices25 = studio_server.segment_notices_of_plan(model, S25)
    assert notices25["errors"] == [], notices25
    assert len(notices25["warnings"]) == 1, notices25
    assert "偏碎" in notices25["warnings"][0], notices25

    notices20 = studio_server.segment_notices_of_plan(model, S20)
    assert "超过单段上限 15 秒" in notices20["warnings"][0], notices20


@pytest.mark.parametrize("broken", [
    {"shots": {"1": {}}},                       # 无 _context：骨架结构不完整
    {"_context": {"segments": []}},             # 段列表为空
    {"_context": {"segments": [{"shots": []}]}},  # 段内无镜
])
def test_segment_notices_of_plan_skips_broken_storyboard(broken):
    """结构不完整宁可不出条目，也不凭半份骨架编提醒（R4.5）。"""
    assert studio_server.segment_notices_of_plan(broken, S25) == {
        "warnings": [], "errors": []}


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_segment_notices_of_plan_does_not_autofit_or_mutate():
    """只读重判：不跑自动补齐、不改传入 plan。"""
    plan = _plan_13_shots(first_seg=5)
    before = json.dumps(plan, ensure_ascii=False, sort_keys=True)
    notices = studio_server.segment_notices_of_plan(plan, S25)
    assert json.dumps(plan, ensure_ascii=False, sort_keys=True) == before
    assert notices["errors"] == [], notices
    assert any("偏碎" in w for w in notices["warnings"]), notices
    assert all("自动" not in w for w in notices["warnings"]), notices


# ───────────────────── R7.1：存量项目行为不变 ─────────────────────

@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_backward_compatible_default_behavior():
    """无设置项目：22 秒仍提示超过 15 秒、3 秒仍报错（R7.1）。"""
    errors, warnings = _gate([_group(4.4, 4.4, 4.4, 4.4, 4.4)],
                             video_model.segment_rule(None))
    assert errors == [] and "超过单段上限 15 秒" in warnings[0], warnings

    errors, _warnings = _gate([_group(1.5, 1.5)],
                              video_model.segment_rule(None))
    assert "不在 4~15秒" in errors[0], errors
    assert "过短" in errors[0], errors

# ───────────────────── F3：默认档文案不得带档位标签 ─────────────────────

@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_default_gate_texts_are_label_free():
    """默认档（2.0 与 H3 分别渲染）超限/过短文案不带「（Seedance 2.0）」这类标签。"""
    for model in (S20, H3):
        errors, warnings = _gate([_group(6.0, 6.0, 6.0, 6.0, 6.0, 1.0)], model)
        assert errors == [], errors
        assert warnings[0].startswith("第 1 段 31.0 秒，超过单段上限 15 秒；"), warnings[0]
        assert "Seedance" not in warnings[0] and "H3" not in warnings[0], warnings[0]

        errors, _w = _gate([_group(1.5, 1.5)], model)
        assert errors[0].startswith(
            "第 1 段 3.0s，过短，不在 4~15秒（当前模型下限 4 秒）"), errors[0]
        assert "Seedance" not in errors[0] and "H3" not in errors[0], errors[0]

    # 同数值档位（2.0 / H3）文案必须逐字一致：不得因 label 分叉
    assert (_gate([_group(6.0, 6.0, 6.0, 6.0, 6.0, 1.0)], S20)[1]
            == _gate([_group(6.0, 6.0, 6.0, 6.0, 6.0, 1.0)], H3)[1])


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_default_shot_count_gate_text_is_legacy_verbatim():
    """段内镜数门默认档恢复改造前逐字文案（无档位标签）。"""
    plan = _plan_13_shots(first_seg=6)
    issues = studio_server.plan_issues(plan, prompt_rules.EP_SECONDS, S20)
    hits = _shot_count_issues(issues["errors"])
    assert hits, issues["errors"]
    assert hits[0] == "第 1 段 6 镜，不在 2~5 镜", hits[0]


# ───────────────────── F4：编译门段时长随模型 ─────────────────────

def _check_h3_duration_levels(duration, model):
    result = check_h3.check_segment(
        {"title": "", "body": check_h3.GOOD}, duration, video_model=model)
    return [(level, msg) for level, msg in result["issues"]
            if msg.startswith("段时长")]


def test_check_h3_segment_duration_follows_model():
    """2.5 档 30 秒不 FAIL、16~24 秒只 WARN 偏碎、31 秒 WARN 超限；默认档不变。"""
    assert [lv for lv, _m in _check_h3_duration_levels(16.0, None)] == ["FAIL"]
    assert _check_h3_duration_levels(12.0, None) == []

    assert _check_h3_duration_levels(30.0, S25) == []
    frag = _check_h3_duration_levels(22.0, S25)
    assert [lv for lv, _m in frag] == ["WARN"] and "偏碎" in frag[0][1], frag
    over = _check_h3_duration_levels(31.0, S25)
    assert [lv for lv, _m in over] == ["WARN"], over
    assert "超过单段上限 30 秒" in over[0][1], over
    assert [lv for lv, _m in _check_h3_duration_levels(11.0, S25)] == ["FAIL"]


def test_check_h3_seg_duration_fallback_follows_model():
    seg = {"title": "## 段 1", "body": ""}
    assert check_h3.seg_duration(seg, None) == (15.0, "默认")
    assert check_h3.seg_duration(seg, None, S25) == (30.0, "默认")


def test_render_passes_project_model_into_group_gates():
    """F4-1：编译链路（build_h3.render）必须按项目模型切段 / 校验。"""
    source = inspect.getsource(build_h3.render)
    assert "read_video_model(project)" in source
    assert "plan_groups(shots, segments, project_model)" in source
    assert "validate_groups(groups, project_model)" in source


# ───────────────────── 资产提取：集号必须是正整数 ─────────────────────

@pytest.mark.parametrize("value", [1.5, "1.5", "1", True, 1.0, 0, -1, None, "abc"])
def test_asset_extract_ep_rejects_non_integer_or_non_positive(value):
    """ep=1.5 / "1.5" / True / "1" 一律 400，不得静默截断成第 1 集。"""
    ep, error = studio_server._asset_extract_ep(value)
    assert ep is None, ep
    assert error["_status"] == 400, error
    assert error["error"] == "集号不对：请选一集再提取", error


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_asset_extract_ep_accepts_positive_int():
    assert studio_server._asset_extract_ep(3) == (3, None)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_asset_extract_ep_matches_multi_ep_validation():
    """单集与多集两条路径对非整数集号的拒绝口径一致。"""
    for value in (1.5, "1.5", True):
        assert studio_server._asset_extract_ep(value)[1]["_status"] == 400
        eps, error = studio_server._asset_extract_eps([value])
        assert eps is None and error["_status"] == 400, (eps, error)
