# -*- coding: utf-8 -*-
"""test_quality_group.py — 群像（GRP）在内容门里的「人 / 人脸」两种身份。

`GRP-` 是**一群人**：能施动、能当主体、能代表「众人」说话，但没有个体五官
（群像卡只锁统一制式与人数带，`references/props-and-crowd.md` §二）。
`quality_score.py` 旧版三处 `not code.startswith("CHR")` 把它一律当成「非人」，
于是一句「宋府家丁齐声应道」会被判成「场景/道具挂嘴」。

本文件盯住两个方向：
  ① 群像算施动者：C15 台词署名给群像，不该报「不会说话的资产不能挂嘴」；
  ② 群像不算个体人脸：心声（闭口证据）仍拦、C5 性别代词不推——
     因为这两条要的是「那张脸」，不是「这个人」。

判据的门只用 `drama_format.image_kind_from_code`，不在这里另抄前缀表。
全程零模型、零网络、不写盘。
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_SCRIPTS = os.path.join(os.path.dirname(_HERE), "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import quality_score  # noqa: E402

FILLED = {"subject": "GRP-001", "stop": "the line halts before the hall doors",
          "start": "the household guards advance up the stone steps",
          "change": "the front rank compresses shoulder to shoulder",
          "background": "a stone hall with red pillars", "facing": "center"}


def _shot(no, lines):
    """一镜的最小事实位：景别/运镜/秒数够 C1/C4 不误响，台词是变量。"""
    return {"no": no, "place": "堂", "dur": 3.0, "action": "x", "lines": lines,
            "facts": {"size_cn": "中景", "size_en": "medium shot", "size_class": "中",
                      "angle": "", "move": "pushes in at slow speed", "dur": 3.0, "lens": 50}}


WIRING = {"宋府家丁": "GRP-001", "祠堂": "SCN-001"}
ORDER = ["GRP-001", "SCN-001"]


def _c15(issues):
    return [i for i in issues if i["code"] == "C15"]


def test_group_counts_as_person_for_dialogue_attribution():
    """群像代表「众人」说话是合法的：C15 不能按「不会说话的资产」拦。"""
    shots = [_shot(1, [("宋府家丁", "", "齐声应道")])]
    issues = quality_score.check_contract(shots, {"shots": {"1": FILLED}}, [shots],
                                          WIRING, ORDER)
    assert not _c15(issues), _c15(issues)


def test_scene_speaker_still_fails_as_non_person():
    """反面对照：场景不是人，同一分支必须继续拦——避免把 is_person 放宽成「什么都能说」。"""
    shots = [_shot(2, [("祠堂", "", "门开了")])]
    contract = {"shots": {"2": dict(FILLED, subject="SCN-001")}}
    issues = quality_score.check_contract(shots, contract, [shots], WIRING, ORDER)
    assert any("不会说话" in i["message"] for i in _c15(issues)), _c15(issues)


def test_group_does_not_get_individual_face_for_inner_voice():
    """心声要落在个体的闭着的嘴上：群像不刻个体五官，仍然拦（拦的是「人脸」不是「人」）。"""
    shots = [_shot(3, [("宋府家丁", "（心声）", "我不肯")])]
    issues = quality_score.check_contract(shots, {"shots": {"3": FILLED}}, [shots],
                                          WIRING, ORDER)
    assert any("心声" in i["message"] for i in _c15(issues)), _c15(issues)


def test_group_subject_skips_pronoun_gender_inference():
    """C5 靠英文外观锁推性别；群像卡没有个体锁，拿它推性别必然误判，应直接跳过。"""
    shots = [_shot(4, [])]
    contract = {"shots": {"4": dict(FILLED, start="his hand rises")}}
    assets = {"宋府家丁": {"lock": "a row of young women in identical grey robes"}}
    issues = quality_score.check_pronouns(
        shots, contract, WIRING, ORDER, assets, {"GRP-001": "宋府家丁"})
    assert not issues, issues


def test_person_vs_face_gates_share_upstream_kind_table():
    """两个门都读 `image_kind_from_code`：角色＝人且有脸，群像＝人但无个体脸。"""
    assert quality_score.is_person("CHR-001") is True
    assert quality_score.has_individual_face("CHR-001") is True
    assert quality_score.is_person("GRP-001") is True
    assert quality_score.has_individual_face("GRP-001") is False
    for code in ("SCN-001", "PRP-001", "VOICE-001", "", None):
        assert quality_score.is_person(code) is False, code
        assert quality_score.has_individual_face(code) is False, code