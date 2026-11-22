#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_episode_plan_v3.py — 断点审查表 v3 判据（C-BOUNDARY-V3@1）回归用例。

v3 把「不可逆状态变化」这一条口径拆成三级：
  L1 事实：`state_from` / `state_to` 必须非空，且归一后不相等；
  L2 反事实：`state_rank` ∈ {R1, R2}、`counterfactual`（二选一改法）、
            `rejected_alternative`（被否掉的另一种切法）；
  L3 人读：`one_sentence_recall` 缺失只发 `advisory:` 前缀的 warning，不阻断。
归一比较、点名文案、以及「v1/v2 计划零迁移」都逐字冻结在契约里，所以本文件按
报错文案断言，而不是只看 `errors` 非空。
"""

import sys

import pytest

sys.path.insert(0, "scripts")

import episode_plan  # noqa: E402

ACCEPT = "accept"
REJECT = "reject"


def _source(count):
    """count 行正文的一章原文（第 1 行之后每行一句，行号即正文行号）。"""
    return "第一章 测试\n" + "\n".join(
        "第%d行：主角推进目标，局势随之改变。" % i for i in range(1, count + 1))


def _boundary(ordinal, at_line, decision=ACCEPT, v3=True, **overrides):
    """一条候选断点：v2 字段 + 本集契约字段（+ v3 状态字段）全部填成合法内容。"""
    row = {
        "ordinal": ordinal,
        "chapter": 1,
        "at_line": at_line,
        "story_reason": "第 %d 个候选：局部目标完成，局势真实改变" % ordinal,
        "audience_reason": "观众看到这一段的局部兑现，并期待下一个问题",
        "continuity_reason": "下一集可以从这个新局面的第一个动作开始",
        "q1": "观众能一句话说出本集主要发生了什么",
        "q2": "主角的目标、阻力、换策和结果都完整",
        "q3": "本集兑现了一次可见的局部结果",
        "q4": "与开场相比，主角的处境真实改变了",
        "q5": "断点之后出现的是新问题，不是同一动作被硬切",
        "q6": "观众想知道这个新问题怎么解决，所以现在就想看下一集",
        "q7": "下一集第一行动能直接承接并开始兑现",
        "decision": decision,
        "reject_reason": "" if decision == ACCEPT
        else "这一处与相邻目标属于同一动作，切开只会重复交代",
        "major_beats": [],
    }
    if decision == ACCEPT:
        row.update({
            "title": "第 %d 个断点切出的这一集" % ordinal,
            "entering_state": "第 %d 集进入状态" % ordinal,
            "hook": "第 %d 集集尾钩子" % ordinal,
            "goal": "第 %d 集主角目标" % ordinal,
            "opposition": "第 %d 集具体阻力" % ordinal,
            "first_strategy": "第 %d 集首次策略" % ordinal,
            "turn": "第 %d 集反制与换策" % ordinal,
            "local_payoff": "第 %d 集局部兑现" % ordinal,
            "exit_state": "第 %d 集出口：主角从被动转为主动" % ordinal,
            "next_episode_first_action": "第 %d 集之后的第一个兑现动作" % ordinal,
            "major_beats": ["第 %d 集主事件" % ordinal, "第 %d 集反制" % ordinal],
        })
        if v3:
            row.update({
                "state_from": "主角只有被动挨打的份",
                "state_to": "主角拿到了能反击的证据",
                "state_rank": "R1",
                "counterfactual": "把这个断点前移一行，就丢掉「拿到证据」这个台阶",
                "rejected_alternative": "同一处也可切在摊牌前，但那一刀没有状态改变",
                "one_sentence_recall": "主角想拿证据，被同伙挡住，改用调包，结果证据到手",
            })
    row.update(overrides)
    return row


def _covered(v3=True, spread=(ACCEPT, REJECT, ACCEPT, REJECT, ACCEPT)):
    """5 条覆盖全文的候选（正文 2/3/4/5/6 行），accept 3 条、reject 2 条。"""
    positions = (2, 3, 4, 5, 6)
    return [_boundary(index + 1, line, decision, v3=v3)
            for index, (line, decision) in enumerate(zip(positions, spread))]


def _report(boundaries, episode_count=3, contract_version="boundaries_v3"):
    return episode_plan.boundary_report(
        boundaries, episode_count, contract_version=contract_version)


# ───────────────── 常量：契约逐字 ─────────────────

def test_v3_contract_constants_are_frozen():
    assert episode_plan.BOUNDARY_CONTRACT_VERSION == "boundaries_v3"
    assert episode_plan.LEGACY_BOUNDARY_CONTRACT_VERSIONS == (
        "boundaries_v1", "boundaries_v2")
    assert episode_plan.STATE_RANKS == ("R1", "R2")
    assert episode_plan.STATE_RANK_NONE == "R0"
    assert episode_plan.BOUNDARY_V3_FIELDS == (
        "state_from", "state_to", "state_rank",
        "counterfactual", "rejected_alternative", "one_sentence_recall",
    )
    assert episode_plan.BOUNDARY_V3_REQUIRED == (
        "state_from", "state_to", "state_rank",
        "counterfactual", "rejected_alternative",
    )
    assert episode_plan.BOUNDARY_V3_ADVISORY == ("one_sentence_recall",)
    assert episode_plan.ADVISORY_PREFIX == "advisory:"
    assert episode_plan.MIN_REJECTED_BOUNDARIES_V3 == 1


# ───────────────── L1/L2：accept 条缺 v3 字段逐条点名 ─────────────────

@pytest.mark.parametrize("field,expected", [
    ("state_from", "缺少 state_from（本集开始时哪个状态）"),
    ("state_to", "缺少 state_to（本集结束时变成什么）"),
    ("rejected_alternative", "缺少 rejected_alternative（同一处被否掉的另一种切法）"),
    ("counterfactual",
     "缺少 counterfactual；改法二选一：①写「把这个断点前移或后移一行，损失哪个状态台阶」"
     "②写「删掉这一集，后面哪一集接不上」"),
])
def test_accepted_boundary_missing_v3_field_is_named(field, expected):
    """accept 条缺哪个 v3 字段，就要点名第几条缺哪个字段。"""
    boundaries = [_boundary(1, 2), _boundary(2, 3, **{field: ""})]

    report = _report(boundaries, episode_count=1)

    assert report["errors"], "缺 v3 字段必须判错"
    hit = [error for error in report["errors"]
           if "boundaries 第 2 条（decision=accept）" in error and expected in error]
    assert hit, report["errors"]


def test_state_from_equal_to_state_to_is_rejected_after_normalization():
    """归一后相同（空白 / 尾部标点 / 大小写差异）＝状态没变，不能作集尾。"""
    boundaries = [
        _boundary(1, 2),
        _boundary(2, 3, state_from="Rival knows the receipt。",
                  state_to=" rival  knows the receipt "),
    ]

    report = _report(boundaries, episode_count=1)

    hit = [error for error in report["errors"]
           if "state_from 与 state_to 相同" in error
           and "状态没有改变，不能作集尾" in error]
    assert hit, report["errors"]


@pytest.mark.parametrize("rank", ["R0", "r0", "", "R3", "不可逆"])
def test_state_rank_outside_r1_r2_is_rejected(rank):
    """state_rank 只认 R1/R2；R0（状态未变）与任何脏值都不能作集尾。"""
    boundaries = [_boundary(1, 2, state_rank=rank), _boundary(2, 3)]

    report = _report(boundaries, episode_count=1)

    hit = [error for error in report["errors"]
           if "state_rank 必须是 R1 或 R2" in error
           and "R0＝状态未变，不能作集尾" in error]
    assert hit, report["errors"]


@pytest.mark.parametrize("rank", ["R1", "R2"])
def test_state_rank_r1_and_r2_are_accepted(rank):
    boundaries = [_boundary(1, 2, state_rank=rank), _boundary(2, 3, REJECT)]

    report = _report(boundaries, episode_count=1)

    assert report["errors"] == [], report["errors"]


# ───────────────── L3：one_sentence_recall 只 advisory ─────────────────

def test_missing_one_sentence_recall_is_advisory_only():
    """缺一句话复述只发 advisory warning，不阻断（errors 必须为空）。"""
    boundaries = [_boundary(1, 2, one_sentence_recall=""), _boundary(2, 3, REJECT)]

    report = _report(boundaries, episode_count=1)

    assert report["errors"] == [], report["errors"]
    hit = [warning for warning in report["warnings"]
           if warning.startswith(episode_plan.ADVISORY_PREFIX)]
    assert hit, report["warnings"]
    assert "缺 one_sentence_recall" in hit[0]
    assert "不能作集尾" not in hit[0]
    assert "不阻断" in hit[0]


def test_q1_to_q7_are_no_longer_required_under_v3():
    """v3 下七问降为判断提纲：q1~q7 留空不再判错（v2 仍必填，见零迁移用例）。"""
    boundaries = [_boundary(1, 2, **{"q%d" % i: "" for i in range(1, 8)}),
                  _boundary(2, 3, REJECT)]

    report = _report(boundaries, episode_count=1)

    assert report["errors"] == [], report["errors"]


# ───────────────── 既有判据不变：契约字段 / 拒绝理由 / reject 数 ─────────────────

def test_v3_still_requires_episode_contract_fields_and_beats():
    """十个本集契约字段与 major_beats ≥ 2 在 v3 下仍然必填，文案不变。"""
    boundaries = [_boundary(1, 2, hook=""), _boundary(2, 3)]

    report = _report(boundaries, episode_count=1)

    assert [error for error in report["errors"]
            if "boundaries 第 1 条（decision=accept）缺少本集契约字段 hook" in error], \
        report["errors"]


def test_v3_reject_reason_still_must_be_a_story_reason():
    """v3 下 reject 条仍要写 reject_reason，且仍不许用「够 90 秒 / 换章」这类理由。"""
    boundaries = [_boundary(1, 2), _boundary(2, 3, REJECT, reject_reason="这一段够 90 秒")]
    report = _report(boundaries, episode_count=1)
    assert [error for error in report["errors"]
            if "拒绝理由不能用" in error], report["errors"]

    boundaries = [_boundary(1, 2), _boundary(2, 3, REJECT, reject_reason="")]
    report = _report(boundaries, episode_count=1)
    assert [error for error in report["errors"]
            if "没有写 reject_reason" in error], report["errors"]


def test_v3_needs_only_one_rejected_candidate():
    """v3 把「至少 2 条被拒绝的候选」降为 1 条；0 条仍判错。"""
    assert episode_plan.MIN_REJECTED_BOUNDARIES_V3 == 1
    one_reject = [_boundary(1, 2), _boundary(2, 3, REJECT)]
    assert _report(one_reject, episode_count=1)["errors"] == []

    no_reject = [_boundary(1, 2), _boundary(2, 4)]
    errors = _report(no_reject, episode_count=2)["errors"]
    assert [error for error in errors if "至少要有 1 个被拒绝的候选断点" in error], errors


# ───────────────── 归一：_boundary_entry / _state_equal ─────────────────

def test_boundary_entry_keeps_and_normalizes_v3_fields():
    """归一不得丢 v3 键：缺失留空串，state_rank 去空白转大写。"""
    entry = episode_plan._boundary_entry({
        "ordinal": 1, "chapter": 1, "at_line": 2, "decision": "ACCEPT",
        "state_from": "  被动  ", "state_to": "主动反击",
        "state_rank": " r1 ", "counterfactual": "前移一行就丢台阶",
        "rejected_alternative": "切在摊牌前",
    })
    for field in episode_plan.BOUNDARY_V3_FIELDS:
        assert field in entry, "归一丢了 v3 字段 %r" % field
    assert entry["decision"] == "accept"
    assert entry["state_rank"] == "R1"
    assert entry["state_from"] == "被动"
    assert entry["one_sentence_recall"] == ""

    empty = episode_plan._boundary_entry({"ordinal": 1, "decision": "accept"})
    for field in episode_plan.BOUNDARY_V3_FIELDS:
        assert empty[field] == "", field


@pytest.mark.parametrize("left,right,equal", [
    ("他把协议推回去。", "他把协议推回去", True),
    (" Rival knows the receipt。 ", "rival knows the receipt", True),
    ("他把协议推回去！", "他把协议推回去;", True),
    ("他把协议推回去", "他把协议拿回来", False),
    ("", "他把协议推回去", False),

])
def test_state_equal_normalization(left, right, equal):
    """去全部空白 + 去尾部标点 + 大小写不敏感后比较（契约冻结的归一函数）。"""
    assert episode_plan._state_equal(left, right) is equal


# ───────────────── 段 2：切分透传 v3 字段 ─────────────────

def test_build_plan_from_boundaries_transposes_v3_fields():
    """切分结果每集都带 v3 字段，且计划契约写成 boundaries_v3。"""
    text = _source(3)
    plan = episode_plan.build_plan_from_boundaries(text, [_boundary(1, 2)])

    assert plan["planning_contract"] == "boundaries_v3"
    assert plan["errors"] == [], plan["errors"]
    episode = plan["episodes"][0]
    for field in episode_plan.BOUNDARY_V3_FIELDS:
        assert field in episode, "切分丢了 v3 字段 %r" % field
    assert episode["state_rank"] == "R1"
    assert episode["state_from"] == "主角只有被动挨打的份"
    assert episode["state_to"] == "主角拿到了能反击的证据"
    assert episode["counterfactual"]
    assert episode["rejected_alternative"]
    assert episode["one_sentence_recall"]


# ───────────────── 零迁移：v1/v2 计划仍按旧判据可读 ─────────────────

def test_v2_plan_keeps_old_rules_and_v3_rules_do_not_fire():
    """没有 v3 字段的 v2 计划（或缺 planning_contract）必须照旧通过。"""
    text = _source(6)
    plan = episode_plan.build_semantic_plan(text, {"boundaries": _covered(v3=False)})

    plan["planning_contract"] = "boundaries_v2"
    legacy = episode_plan.validate_plan(plan, text)
    assert legacy["ok"], legacy["errors"]

    plan["planning_contract"] = "boundaries_v1"
    assert episode_plan.validate_plan(plan, text)["ok"]

    plan.pop("planning_contract")
    assert episode_plan.validate_plan(plan, text)["ok"]

    # 同一份计划被标成 v3 时，缺 state_from 等字段必须被拦下
    plan["planning_contract"] = "boundaries_v3"
    upgraded = episode_plan.validate_plan(plan, text)
    assert not upgraded["ok"]
    assert [error for error in upgraded["errors"]
            if "缺少 state_from" in error], upgraded["errors"]


def test_v3_plan_without_one_sentence_recall_still_passes():
    """v3 计划缺 one_sentence_recall：ok 仍为真，只留 advisory warning。"""
    text = _source(6)
    boundaries = _covered()
    for row in boundaries:
        if row["decision"] == ACCEPT:
            row["one_sentence_recall"] = ""
    plan = episode_plan.build_semantic_plan(text, {"boundaries": boundaries})

    assert plan["planning_contract"] == "boundaries_v3"
    result = episode_plan.validate_plan(plan, text)

    assert result["ok"], result["errors"]
    assert any(str(warning).startswith(episode_plan.ADVISORY_PREFIX)
               for warning in result["warnings"]), result["warnings"]