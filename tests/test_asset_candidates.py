# -*- coding: utf-8 -*-
"""C-ASSET-CAND@1：集内候选扫描（纯函数）的确定性判据。

五类覆盖：空文本 / 集号不存在 / 已知命中 / 新增候选 / 状态线索，
外加两条契约边界：道具只认台账已有名，同一 core 同类内只保留最早一条。
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import asset_extract  # noqa: E402

SCRIPT = """## 第 1 集 · 雨夜归人

【场景】民政局门口 · 夜 · 外

【动作】林晚把一个牛皮纸袋塞进包里，指节发白。

林晚（低声）：字我签了。

陆时衍：等等。

【场景】民政局门口 · 日 · 内

【动作】陌生男人推门进来，手里提着一把伞。

【场景】老宅祠堂 · 夜 · 内

## 第 2 集 · 旧账

【场景】林宅西厢 · 夜 · 内
"""

KNOWN = [
    {"kind": "scene", "code": "SCN-001", "name": "民政局门口", "aliases": [], "anchor": "红砖台阶"},
    {"kind": "character", "code": "CHR-001", "name": "林晚", "aliases": ["小晚"], "anchor": "清瘦"},
    {"kind": "prop", "code": "PRP-001", "name": "牛皮纸袋", "aliases": [], "anchor": "牛皮纸"},
]

EMPTY = {"ep": 1, "known_hits": [], "new_candidates": [], "state_hints": []}


def test_empty_text_returns_empty_lists():
    assert asset_extract.build_asset_candidates("", 3) == {**EMPTY, "ep": 3}
    assert asset_extract.build_asset_candidates("   ", 1) == EMPTY


def test_missing_episode_returns_empty_lists():
    assert asset_extract.build_asset_candidates(SCRIPT, 99) == {**EMPTY, "ep": 99}
    # 没有集标题的纯文本也按「集号不存在」处理
    assert asset_extract.build_asset_candidates("只有一行正文，没有集标题", 1) == EMPTY


def test_non_integer_ep_falls_back_to_one():
    out = asset_extract.build_asset_candidates(SCRIPT, "abc")
    assert out["ep"] == 1
    assert out == asset_extract.build_asset_candidates(SCRIPT, 1)


def test_known_hits_for_scene_character_and_prop():
    out = asset_extract.build_asset_candidates(SCRIPT, 1, KNOWN)
    hits = {hit["code"]: hit for hit in out["known_hits"]}

    assert set(hits) == {"SCN-001", "CHR-001", "PRP-001"}
    assert hits["SCN-001"]["kind"] == "scene"
    assert hits["SCN-001"]["name"] == "民政局门口"
    # 同一场景出现两次，只保留最早出现的一条
    assert [h["code"] for h in out["known_hits"]].count("SCN-001") == 1
    assert hits["SCN-001"]["line"] == 2
    assert hits["CHR-001"]["kind"] == "character"
    assert hits["CHR-001"]["line"] == 6
    assert hits["PRP-001"]["kind"] == "prop"
    assert hits["PRP-001"]["line"] == 4
    # anchor 是命中行前后各一行拼接
    assert "牛皮纸袋" in hits["PRP-001"]["anchor"]
    assert hits["PRP-001"]["anchor"].count("\n") == 2


def test_new_candidates_for_scene_character_and_action_name():
    out = asset_extract.build_asset_candidates(SCRIPT, 1, KNOWN)
    new = {(x["kind_hint"], x["name"]): x for x in out["new_candidates"]}

    assert ("character", "陆时衍") in new
    assert new[("character", "陆时衍")]["line"] == 8
    assert ("character", "陌生男人") in new
    assert new[("character", "陌生男人")]["line"] == 12
    assert ("scene", "老宅祠堂") in new
    assert new[("scene", "老宅祠堂")]["line"] == 14
    # 已登记的场景与说话人不再作为新增候选
    assert ("scene", "民政局门口") not in new
    assert ("character", "林晚") not in new
    # 道具不猜：动作行里的「伞」没有台账条目，不出 prop 候选
    assert all(x["kind_hint"] != "prop" for x in out["new_candidates"])
    # 动作行的上下文同样带前后行
    assert new[("character", "陌生男人")]["context"].count("\n") == 2


STATE_SCRIPT = """## 第 1 集 · 试

【动作】林晚浑身湿透，跪在雨里。

【动作】民政局门口的灯熄灭了。
"""


def test_state_hints_need_known_entity_on_same_line():
    known = [
        {"kind": "character", "code": "CHR-001", "name": "林晚", "aliases": []},
        {"kind": "scene", "code": "SCN-001", "name": "民政局门口", "aliases": []},
    ]
    out = asset_extract.build_asset_candidates(STATE_SCRIPT, 1, known)

    hints = {(x["code"], x["word"]): x for x in out["state_hints"]}
    assert set(hints) == {("CHR-001", "湿透"), ("SCN-001", "熄灭")}
    assert hints[("CHR-001", "湿透")]["name"] == "林晚"
    assert hints[("CHR-001", "湿透")]["line"] == 2
    assert hints[("SCN-001", "熄灭")]["line"] == 4


def test_state_hints_ignore_generic_wording():
    """「湿润」这类描写不是状态线索：词表只认具体状态词。"""
    script = """## 第 1 集 · 试

【动作】林晚的衣服还带着湿润的痕迹。
"""
    known = [{"kind": "character", "code": "CHR-001", "name": "林晚", "aliases": []}]
    out = asset_extract.build_asset_candidates(script, 1, known)
    assert out["state_hints"] == []


def test_state_hints_empty_without_known_entities():
    out = asset_extract.build_asset_candidates(STATE_SCRIPT, 1)
    assert out["state_hints"] == []


def test_known_character_at_action_line_start_is_not_new():
    """已知人物在动作行开头（「叶飞低头」）不得被当成人名候选。"""
    script = """## 第 1 集 · 试

【动作】叶飞低头，手指扣紧刀柄。

【动作】叶飞抬手挡住剑锋。
"""
    known = [{"kind": "character", "code": "CHR-001", "name": "叶飞", "aliases": []}]
    out = asset_extract.build_asset_candidates(script, 1, known)
    assert [x for x in out["new_candidates"] if x["kind_hint"] == "character"] == []


def test_known_character_inside_action_line_does_not_leak_prefix():
    """已知名抹掉后，句中被抹处的残余片段不应变成新人名。"""
    script = """## 第 1 集 · 试

【动作】灰衣弟子看着叶飞，退了一步。

【动作】陌生男人推门进来。
"""
    known = [
        {"kind": "character", "code": "CHR-001", "name": "叶飞", "aliases": []},
        {"kind": "character", "code": "CHR-002", "name": "灰衣弟子", "aliases": []},
    ]
    out = asset_extract.build_asset_candidates(script, 1, known)
    names = [x["name"] for x in out["new_candidates"] if x["kind_hint"] == "character"]
    assert names == ["陌生男人"]


def test_duplicate_core_keeps_earliest_only():
    script = """## 第 1 集 · 试

【场景】老宅祠堂 · 夜 · 内

【场景】老宅祠堂 · 日 · 内

林晚（少年）：走吧。

林晚：我不走。
"""
    out = asset_extract.build_asset_candidates(script, 1)
    scenes = [x for x in out["new_candidates"] if x["kind_hint"] == "scene"]
    chars = [x for x in out["new_candidates"] if x["kind_hint"] == "character"]
    assert [x["line"] for x in scenes] == [2]
    assert [x["name"] for x in chars] == ["林晚"]
    assert chars[0]["line"] == 6


def test_bad_known_input_is_ignored():
    out = asset_extract.build_asset_candidates(SCRIPT, 1, [None, "x", {"kind": "other", "name": "民政局门口"}])
    assert out["known_hits"] == []
    assert any(x["kind_hint"] == "scene" and x["name"] == "民政局门口"
               for x in out["new_candidates"])

def _action_names(action_line: str):
    script = "## 第 1 集 · 试\n\n【动作】%s\n" % action_line
    out = asset_extract.build_asset_candidates(script, 1)
    return [x["name"] for x in out["new_candidates"] if x["kind_hint"] == "character"]


def test_leading_action_name_prefers_shortest_three_char_name():
    """「李掌柜冷笑一声」不得取成 4 字「李掌柜冷」：双字动词「冷笑」也算动作。"""
    assert _action_names("李掌柜冷笑一声，把账本合上了。") == ["李掌柜"]


def test_leading_action_name_singleton_verb_char():
    """「怒」补进单字动词表后，「李掌柜怒道」能召回 3 字人名。"""
    assert _action_names("李掌柜怒道：「滚。」") == ["李掌柜"]


def test_leading_action_name_before_compound_verb():
    """「抱拳」是双字动词，人名取前 3 字。"""
    assert _action_names("王屠户抱拳行礼，没吭声。") == ["王屠户"]


def test_leading_action_name_filters_locative_and_environment_words():
    """方位词（雾气中/台阶上）与环境描写不可被误判为角色名。"""
    assert _action_names("雾气中走出三名灰衣弟子，张超人高马大。") == []
    assert _action_names("台阶上走下一个老者，抚须长叹。") == []
    assert _action_names("从阴影里走出一道人影。") == []
