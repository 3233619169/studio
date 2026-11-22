# -*- coding: utf-8 -*-
"""同场相邻镜的 180° 轴线连续性（P3）判据测试。

纯函数、零模型、零子进程。夹具只造 `model/ep-NNN.json` 的最小形状：
  · 真越轴要报（两人左右位置互换 / 两人同向看）
  · 正常产出不报（projects/12 与 golden ep-001 基线）
  · 不该报的不报（切场景 / 插入特写 / facing 空 / 非方向词 / 同一主体运动 / 插入全景）
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import check_continuity as cc  # noqa: E402


def _model(rows):
    """rows = [(no, subject, facing, place, size)] → 最小 model/ep-*.json 形状。"""
    seg = {"index": 1, "scene": "SCN-001", "shots": []}
    shots = {}
    for no, subject, facing, place, size in rows:
        shots[str(no)] = {"subject": subject, "facing": facing}
        seg["shots"].append({"no": no, "place": place, "size": size})
    return {"episode": 1, "shots": shots, "_context": {"segments": [seg]}}


def test_position_swap_in_same_scene_is_warn():
    """两人左右位置互换：都落到画面同一侧 → 1 处越轴。"""
    got = cc.continuity_breaks(_model([
        (1, "CHR-001", "left_third", "紫竹林", "中景"),
        (2, "CHR-002", "left_third", "紫竹林", "中景"),
    ]))
    assert len(got) == 1
    assert got[0]["code"] == "shot.continuity_break"
    assert (got[0]["prev_shot"], got[0]["shot"]) == (1, 2)
    assert "站位都在画面左" in got[0]["message"]


def test_same_direction_eyeline_is_warn():
    """两人都朝画面同一方向 → 视线不交汇，1 处越轴。"""
    got = cc.continuity_breaks(_model([
        (1, "CHR-001", "profile_right", "紫竹林", "中景"),
        (2, "CHR-002", "profile_right", "紫竹林", "中景"),
    ]))
    assert len(got) == 1
    assert "两人都朝画面右" in got[0]["message"]


def test_scene_change_not_reported():
    got = cc.continuity_breaks(_model([
        (1, "CHR-001", "left_third", "客厅", "中景"),
        (2, "CHR-002", "left_third", "卧室", "中景"),
    ]))
    assert got == []


def test_insert_closeup_not_reported():
    """中间插一个无朝向信息的特写：插入镜重开轴，不报。"""
    got = cc.continuity_breaks(_model([
        (1, "CHR-001", "left_third", "紫竹林", "中景"),
        (2, "PRP-001", "center", "紫竹林", "特写"),
        (3, "CHR-002", "left_third", "紫竹林", "中景"),
    ]))
    assert got == []


def test_empty_or_nondirectional_facing_not_reported():
    for facing in ("", "center", "back", "over_shoulder", "toward_camera"):
        got = cc.continuity_breaks(_model([
            (1, "CHR-001", facing, "紫竹林", "中景"),
            (2, "CHR-002", facing, "紫竹林", "中景"),
        ]))
        assert got == [], facing


def test_same_subject_motion_not_reported():
    """同一主体跨侧：运动/跟随镜，不按越轴算。"""
    got = cc.continuity_breaks(_model([
        (1, "CHR-001", "left_third", "紫竹林", "中景"),
        (2, "CHR-001", "right_third", "紫竹林", "中景"),
    ]))
    assert got == []


def test_wide_insert_not_reported():
    """插入全景：宽景不承担轴线判断。"""
    got = cc.continuity_breaks(_model([
        (1, "CHR-001", "left_third", "紫竹林", "中景"),
        (2, "SCN-001", "profile_left", "紫竹林", "全景"),
        (3, "CHR-002", "left_third", "紫竹林", "中景"),
    ]))
    assert got == []


def test_projects_12_baseline_has_no_warn():
    """正常产出基线：projects/12 现有 16 镜零 WARN（缺失则跳过，不伪造成通过）。"""
    path = os.path.join(ROOT, "projects", "12", "model", "ep-001.json")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as f:
        model = json.load(f)
    assert cc.continuity_breaks(model) == []


def test_golden_baseline_has_no_warn():
    path = os.path.join(ROOT, "tests", "fixtures", "golden", "model", "ep-001.json")
    with open(path, encoding="utf-8") as f:
        model = json.load(f)
    assert cc.continuity_breaks(model) == []


def _seq(rows):
    """rows = [(no, subject, stop, start)]，同场同景别的最小 model。"""
    shots = {}
    seg = {"index": 1, "scene": "SCN-001", "shots": []}
    for no, subject, stop, start in rows:
        shots[str(no)] = {"subject": subject, "stop": stop, "start": start}
        seg["shots"].append({"no": no, "place": "客厅", "size": "中景"})
    return {"episode": 1, "shots": shots, "_context": {"segments": [seg]}}


def test_transition_hands_conflict_reports():
    """空手 → 仍握紧：手部占用槽位明确互斥。"""
    got = cc.transition_breaks(_seq([
        (1, "CHR-001", "his hands hang empty", ""),
        (2, "CHR-001", "", "his grip still locked on the hilt"),
    ]))
    assert len(got) == 1
    assert got[0]["code"] == "shot.transition_break"
    assert "手部占用" in got[0]["message"]


def test_transition_weapon_conflict_reports():
    got = cc.transition_breaks(_seq([
        (1, "CHR-001", "his sword is sheathed", ""),
        (2, "CHR-001", "", "the sword still in his hand"),
    ]))
    assert len(got) == 1
    assert "武器状态" in got[0]["message"]


def test_transition_posture_conflict_reports():
    got = cc.transition_breaks(_seq([
        (1, "CHR-001", "he collapses onto his knees", ""),
        (2, "CHR-001", "", "he stands upright"),
    ]))
    assert len(got) == 1
    assert "身姿" in got[0]["message"]


def test_transition_action_change_not_reported():
    """start 是「起身」动作，不是与 stop 矛盾的状态。"""
    got = cc.transition_breaks(_seq([
        (1, "CHR-001", "he collapses onto his knees", ""),
        (2, "CHR-001", "", "he rises to his feet"),
    ]))
    assert got == []


def test_transition_time_jump_not_reported():
    got = cc.transition_breaks(_seq([
        (1, "CHR-001", "his hands hang empty", ""),
        (2, "CHR-001", "", "hours later, his grip still locked"),
    ]))
    assert got == []


def test_transition_jump_cut_not_reported():
    got = cc.transition_breaks(_seq([
        (1, "CHR-001", "his hands hang empty", ""),
        (2, "CHR-001", "", "jump cut to his grip still locked"),
    ]))
    assert got == []


def test_transition_different_subject_not_reported():
    """换主体：his/her 无法确定性归属，不判。"""
    got = cc.transition_breaks(_seq([
        (1, "CHR-001", "his hands hang empty", ""),
        (2, "CHR-002", "", "his grip still locked on the hilt"),
    ]))
    assert got == []


def test_transition_scene_change_not_reported():
    model = _seq([
        (1, "CHR-001", "his hands hang empty", ""),
        (2, "CHR-001", "", "his grip still locked on the hilt"),
    ])
    model["_context"]["segments"][0]["shots"][1]["place"] = "卧室"
    assert cc.transition_breaks(model) == []


def test_projects_12_transition_baseline_has_no_warn():
    path = os.path.join(ROOT, "projects", "12", "model", "ep-001.json")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as f:
        model = json.load(f)
    assert cc.transition_breaks(model) == []


def test_golden_transition_baseline_has_no_warn():
    for ep in (1, 2):
        path = os.path.join(ROOT, "tests", "fixtures", "golden", "model", "ep-%03d.json" % ep)
        with open(path, encoding="utf-8") as f:
            model = json.load(f)
        assert cc.transition_breaks(model) == [], ep


def test_weapon_chain_unsheathe_without_sheath_reports():
    """剑仍在手 → 下一镜凭空「出鞘」：同一把剑没有入鞘前置。"""
    got = cc.weapon_state_chain(_seq([
        (1, "CHR-001", "the sword still in his hand", ""),
        (2, "CHR-001", "", "unsheathes his sword"),
    ]))
    assert len(got) == 1
    assert got[0]["code"] == "shot.weapon_chain_break"
    assert got[0]["prev_shot"] == 1 and got[0]["shot"] == 2
    assert "拔/出鞘" in got[0]["message"]


def test_weapon_chain_sheath_draw_sheath_sequence_not_reported():
    """合法链路：拔 → 收 → 再拔，每一跳都有前置。"""
    got = cc.weapon_state_chain(_seq([
        (1, "CHR-001", "", "unsheathes his sword"),
        (2, "CHR-001", "", "sheathes his sword"),
        (3, "CHR-001", "", "unsheathes his sword"),
    ]))
    assert got == []


def test_weapon_chain_jump_cut_and_flashback_not_reported():
    """时间跳转/闪回把状态链重置，不用前序状态判矛盾。"""
    jump = cc.weapon_state_chain(_seq([
        (1, "CHR-001", "the sword still in his hand", ""),
        (2, "CHR-001", "", "jump cut to him as he unsheathes his sword"),
    ]))
    flash = cc.weapon_state_chain(_seq([
        (1, "CHR-001", "the sword still in his hand", ""),
        (2, "CHR-001", "", "flashback: he unsheathes his sword"),
    ]))
    assert jump == [] and flash == []


def test_projects_12_weapon_chain_baseline_has_no_warn():
    path = os.path.join(ROOT, "projects", "12", "model", "ep-001.json")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as f:
        model = json.load(f)
    assert cc.weapon_state_chain(model) == []


def test_golden_weapon_chain_baseline_has_no_warn():
    for ep in (1, 2, 3):
        path = os.path.join(ROOT, "tests", "fixtures", "golden", "model", "ep-%03d.json" % ep)
        with open(path, encoding="utf-8") as f:
            model = json.load(f)
        assert cc.weapon_state_chain(model) == [], ep
