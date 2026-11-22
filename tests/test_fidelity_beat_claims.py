#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_fidelity_beat_claims.py — 镜级节拍认领（P2）的判据。

只测纯函数 `check_beat_claims`，不读 projects/12 落盘，也不触发任何模型调用。
正向用例复刻第 1 集的节拍密度；负向用例只改一处，确认「打戏换成两人对峙」和
「笑改成面无表情」都会被探针报出来。
"""

import copy
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_SCRIPTS = os.path.join(_ROOT, "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import check_fidelity  # noqa: E402

MANIFEST = {
    "scenes": [{
        "script_scene": "紫竹林",
        "beats": [
            "苦修与倒计时：叶飞雾中斩竹，双手崩裂仍不停，独白点出「只剩一个月」",
            "冷嘲与围堵：三名灰衣弟子出雾，张超用「凡人就是凡人」否定他八年的努力",
            "索丹与拒绝：张超晃拳催丹，叶飞第一次当面拒绝交出凝气丹",
            "羞辱升级：张超笑他「没用的废物」，限三息，指尖戳到鼻尖",
            "拔剑反击：叶飞宣告「我还敢杀了你」，长剑斩向张超咽喉",
        ],
    }],
}

BLOCK = {
    "name": "紫竹林",
    "speakers": {"叶飞", "张超"},
    "shots": [
        {"no": 1, "actions": ["叶飞长剑劈在紫竹上，竹身被斩出一道白痕"], "lines": []},
        {"no": 2, "actions": ["叶飞双手血淋淋，虎口崩裂"], "lines": ["只剩一个月。"]},
        {"no": 3, "actions": ["雾气里踏出三名灰衣弟子"], "lines": []},
        {"no": 4, "actions": ["张超下巴抬起"], "lines": ["凡人就是凡人，八年苦修也没用。"]},
        {"no": 5, "actions": ["张超晃了晃结实的拳头"], "lines": ["把凝气丹交出来。"]},
        {"no": 6, "actions": ["叶飞抬眼直视"], "lines": ["凝气丹不交！"]},
        {"no": 7, "actions": ["张超仰头大笑", "张超食指戳到叶飞鼻尖前一寸"],
         "lines": ["没用的废物。", "三息之内不交出凝气丹！"]},
        {"no": 8, "actions": ["长剑横扫，剑锋直取张超咽喉"], "lines": ["我还敢杀了你！"]},
    ],
}


def _rows(manifest, block):
    return check_fidelity.check_beat_claims(manifest, [block])


def test_all_beats_claimed_on_dense_storyboard():
    rows = _rows(MANIFEST, copy.deepcopy(BLOCK))
    assert [r["claimed"] for r in rows] == [True] * 5
    assert [r["verifiable"] for r in rows] == [3, 2, 2, 3, 2]


def test_combat_rewritten_to_confrontation_is_unclaimed():
    block = copy.deepcopy(BLOCK)
    block["shots"][7]["actions"] = ["叶飞与张超两人对峙"]
    rows = _rows(MANIFEST, block)
    assert rows[4]["claimed"] is False
    assert rows[4]["fails"] == ["长剑斩向张超咽喉"]


def test_laugh_removed_is_unclaimed():
    block = copy.deepcopy(BLOCK)
    block["shots"][6]["actions"] = ["张超面无表情", "张超食指戳到叶飞鼻尖前一寸"]
    rows = _rows(MANIFEST, block)
    assert rows[3]["claimed"] is False
    assert rows[3]["fails"] == ["张超笑他「没用的废物」"]


def test_abstract_beat_is_skipped_not_warned():
    man = {"scenes": [{"script_scene": "紫竹林", "beats": ["情绪爆发"]}]}
    rows = _rows(man, copy.deepcopy(BLOCK))
    assert rows[0]["verifiable"] == 0
    assert rows[0]["claimed"] is False


def test_noun_only_without_nearby_action_is_unclaimed():
    """名词在动作行里，但附近没有动作/表情词 → 不再算认领。"""
    man = {"scenes": [{"script_scene": "祠堂", "beats": ["落点：供桌上只剩族谱"]}]}
    block = {"name": "祠堂", "speakers": {"陆时衍"},
             "shots": [{"no": 17,
                        "actions": ["供桌上的族谱摊开着，缺角的位置正好空出一页"],
                        "lines": []}]}
    rows = _rows(man, block)
    assert rows[0]["verifiable"] == 1
    assert rows[0]["claimed"] is False
    assert "只有名词" in rows[0]["details"][0]["detail"]


def test_noun_with_nearby_action_counts_as_secondary_evidence():
    """名词旁边有动作/表情词 → 仍允许作为次要证据。"""
    man = {"scenes": [{"script_scene": "祠堂", "beats": ["落点：供桌上只剩族谱"]}]}
    block = {"name": "祠堂", "speakers": {"陆时衍"},
             "shots": [{"no": 17,
                        "actions": ["陆时衍一掌拍在族谱上，纸页被掌风掀起"],
                        "lines": []}]}
    rows = _rows(man, block)
    assert rows[0]["verifiable"] == 1
    assert rows[0]["claimed"] is True
    assert rows[0]["details"][0]["how"] == "noun"
    assert "相邻" in rows[0]["details"][0]["detail"]


def test_noun_only_in_dialogue_does_not_claim():
    """只有台词里出现同名名词（「毒囊」），错误动作不再被认领。"""
    man = {"scenes": [{"script_scene": "院墙", "beats": ["转折：黑影咬毒囊"]}]}
    block = {"name": "院墙", "speakers": {"陆时衍", "林晚"},
             "shots": [{"no": 9,
                        "actions": ["那人反手一刀削断扁担头"],
                        "lines": ["咬的是毒囊！"]}]}
    rows = _rows(man, block)
    assert rows[0]["verifiable"] == 1
    assert rows[0]["claimed"] is False
    assert "只有名词 毒囊" in rows[0]["details"][0]["detail"]


def test_throat_hit_rewritten_to_stopped_before_throat_is_unclaimed():
    """真实改写：斩向咽喉被改成「停在喉前一寸」，应报未认领。"""
    block = copy.deepcopy(BLOCK)
    block["shots"][7]["actions"] = ["刃口停在张超喉前一寸，张超瞳孔骤缩，喉结僵住不动"]
    rows = _rows(MANIFEST, block)
    assert rows[4]["claimed"] is False
    assert rows[4]["fails"] == ["长剑斩向张超咽喉"]


# 反证用的临时 golden 副本注入点：默认仍是真夹具，常规回归不设置该变量。
_GOLDEN = os.environ.get("FIDELITY_GOLDEN_DIR") or os.path.join(
    _ROOT, "tests", "fixtures", "golden")
# 6 条弱认领的显式豁免基线（只列具体节拍，不放宽判据）。
_WEAK_CLAIMS = os.path.join(_ROOT, "tests", "fixtures", "fidelity_weak_claims.json")



def test_golden_ep3_confrontation_negative_control():
    """负对照：golden ep3 全部动作改「两人对峙」，原可核 4 拍应抓到 3 拍。"""
    with open(os.path.join(_GOLDEN, "fidelity", "ep-003.json"), encoding="utf-8") as f:
        manifest = json.load(f)
    blocks = check_fidelity.load_scripts(_GOLDEN)[3]["scene_blocks"]
    before = check_fidelity.check_beat_claims(manifest, blocks)
    orig_verifiable = [r["beat"] for r in before if r["verifiable"]]
    assert len(orig_verifiable) == 4

    rewritten = copy.deepcopy(blocks)
    for b in rewritten:
        for s in b.get("shots") or []:
            s["actions"] = ["两人对峙，互相盯着"]
    after = {r["beat"]: r for r in check_fidelity.check_beat_claims(manifest, rewritten)}

    caught = {b for b in orig_verifiable
              if after[b]["verifiable"] and not after[b]["claimed"]}
    assert caught == {"加压：拔刀劈灯架", "转折：黑影咬毒囊", "落点：祠堂发现令牌与失窃族谱"}
    # 起势「黑影翻墙」在改写后连名词证据都不剩 → 降级为不可判定（跳过），如实记录。
    assert after["起势：黑影翻墙"]["verifiable"] == 0
    assert len(caught) / len(orig_verifiable) >= 0.75


def _golden_weak_claims(project, ep):
    """某集 golden 里「可核但未认领」的节拍集合（(场景, 节拍) 排序）。"""
    with open(os.path.join(project, "fidelity", "ep-%03d.json" % ep),
              encoding="utf-8") as handle:
        manifest = json.load(handle)
    blocks = check_fidelity.load_scripts(project)[ep]["scene_blocks"]
    rows = check_fidelity.check_beat_claims(manifest, blocks)
    return sorted((r["scene"], r["beat"]) for r in rows
                  if r["verifiable"] and not r["claimed"])


def test_golden_weak_claims_match_declared_exemptions():
    """把 golden ep2/ep3 的 6 条弱认领钉成显式基线（豁免）。

    为什么用「集合相等」而不是「跳过 6 条」：跳过会让新增弱认领也静默通过；
    相等断言下，这 6 条少一条、换词、或多出一条，测试都会失败。
    """
    with open(_WEAK_CLAIMS, encoding="utf-8") as handle:
        expected = json.load(handle)
    for ep in (1, 2, 3):
        want = sorted((e["scene"], e["beat"]) for e in expected[str(ep)])
        got = _golden_weak_claims(_GOLDEN, ep)
        assert got == want, "第 %d 集弱认领与显式豁免基线不符：多出 %s；缺失 %s" % (
            ep, sorted(set(got) - set(want)), sorted(set(want) - set(got)))

