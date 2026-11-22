# -*- coding: utf-8 -*-
"""剧本完整性判定、续写消息与片段合并（契约 `C-SCRIPT-COMPLETENESS@2` /
`C-SCRIPT-CONTINUE@1`）的验收测试。

被测模块：`scripts/script_completeness.py`（纯函数，无 IO、无模型调用）。

覆盖要点：
- 判定分层：`blocking`（0 场 / 结构必填缺失 / 结尾半句 / 截断）决定 policy；
  `advisories`（major_beats 落点、契约字段落点、hook 兑现、场数超建议）只提示；
- `policy` 三档 ok / continue / fail 的边界（只有结构类硬门才 fail）；
- 真实失败稿回归：同一剧情换个措辞判不到落点，也必须照样落稿；
- `merge_parts` 的幂等、去重、`scene_index` 越界回退到最后一场、无效续写的失败语义；
- `continue_messages` 不修改入参、只追加一条 user 消息、遵守字符预算。
"""

import copy
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import script_completeness  # noqa: E402
import episode_plan  # noqa: E402
import prompt_rules  # noqa: E402
import roundtable  # noqa: E402

HOOK_QUESTION = "族谱上的陌生印记是谁留下的"

# 分集的 10 个契约字段全部非空 + 三条 major_beats（每条都能在本稿里找到落点）。
PLAN_ITEM = {
    "episode_id": "EP-001",
    "title": "祠堂印记",
    "entering_state": "林晚进入祠堂查看族谱",
    "hook": "族谱夹层露出陌生印记",
    "goal": "查清印记来源",
    "opposition": "有人提前翻过族谱",
    "first_strategy": "掀开族谱夹层",
    "turn": "族谱夹层里出现陌生印记",
    "local_payoff": "确认有人来过祠堂",
    "exit_state": "线索指向二叔",
    "next_episode_first_action": "追查那把铜钥匙",
    "major_beats": [
        "林晚进入祠堂查看族谱",
        "掀开族谱夹层发现陌生印记",
        "线索指向二叔",
    ],
}

GOOD_BEATS = [
    {"type": "action", "text": "林晚进入祠堂查看族谱，指尖停在夹层边缘。"},
    {"type": "action", "text": "她掀开族谱夹层发现陌生印记，墨色还没干透。"},
    {"type": "dialogue", "speaker": "林晚", "text": "确认有人来过祠堂，线索指向二叔。"},
    {"type": "action", "text": "她决定明天去追查那把铜钥匙。"},
    {"type": "dialogue", "speaker": "林晚", "text": "族谱上的陌生印记是谁留下的？"},
]


def _draft(beats=None, scenes=None, hook_question=HOOK_QUESTION, intent=None):
    """构造一份 schema_version=2 的剧本草稿（默认是「已写完」的那一版）。"""
    if scenes is None:
        scenes = [{"name": "祠堂 · 夜 · 内",
                   "beats": copy.deepcopy(GOOD_BEATS if beats is None else beats)}]
    return {
        "schema_version": 2,
        "title": "祠堂印记",
        "episode_intent": intent if intent is not None else {
            "promise": "族谱里藏着陌生印记",
            "protagonist_goal": "查清印记来源",
            "antagonist_pressure": "有人提前翻过族谱",
            "turn": "夹层里出现陌生印记",
            "hook_question": hook_question,
        },
        "adaptation_log": [{"operation": "retain", "reason": "保留祠堂翻找族谱的核心动作"}],
        "scenes": scenes,
        "hook": {"type": "信息缺口", "question": hook_question, "source_refs": ["S1"]},
    }


def _plan_item(**overrides):
    item = copy.deepcopy(PLAN_ITEM)
    item.update(overrides)
    return item


def _missing_text(result):
    return "\n".join(result["missing"])


def _blocking_text(result):
    return "\n".join(result["blocking"])


def _advisories_text(result):
    return "\n".join(result["advisories"])


# ───────────────────────────── report：正例 ─────────────────────────────────

def test_report_complete_draft_passes_all_three_hard_checks():
    """三项硬门全过 → complete=True、policy="ok"、blocking/missing 为空。"""
    result = script_completeness.report(_draft(), _plan_item(), 90.0, "原文片段")

    assert result["complete"] is True
    assert result["policy"] == "ok"
    assert result["blocking"] == []
    assert result["advisories"] == []
    assert result["missing"] == []
    assert result["checks"] == {"structure": True, "closing": True,
                                "truncation": True}
    assert result["stats"]["scenes"] == 1
    assert result["stats"]["beats"] == 5
    assert result["stats"]["covered_beats"] == 3
    assert result["stats"]["hook_location"] == "last_scene"
    assert result["stats"]["truncated"] is False


def test_report_empty_major_beats_does_not_fail():
    """major_beats 为空数组不报错（旧计划可能没有），covered_beats 如实为 0。"""
    result = script_completeness.report(_draft(), _plan_item(major_beats=[]))

    assert result["stats"]["covered_beats"] == 0
    assert "缺 major_beats" not in _missing_text(result)
    assert result["blocking"] == []
    assert result["policy"] == "ok"


# ─────────────────────── report：structure 硬门（policy=fail） ──────────────

def test_report_missing_contract_field_fails_structure():
    """plan_item 缺契约字段 → 结构硬门失败，文案点名中文字段名。"""
    result = script_completeness.report(_draft(), _plan_item(turn=""))

    assert result["checks"]["structure"] is False
    assert "缺本集契约字段：中场转折" in _blocking_text(result)
    assert result["complete"] is False
    assert result["policy"] == "fail"


def test_report_zero_scenes_fails_structure():
    """0 场是真空硬门（续写修不了）→ blocking 点名、policy=fail。"""
    result = script_completeness.report(_draft(scenes=[]), _plan_item())

    assert result["checks"]["structure"] is False
    assert "本集没有任何场景" in _blocking_text(result)
    assert result["blocking"]
    assert result["policy"] == "fail"


def test_report_scene_count_over_recommended_is_advisory_only():
    """场景数 4 > 建议上限 3 → 只提示、不阻断（拆集/合场由人工决定）。"""
    scenes = [{"name": "场%d" % index,
               "beats": copy.deepcopy(GOOD_BEATS)} for index in range(1, 5)]
    result = script_completeness.report(_draft(scenes=scenes), _plan_item())

    assert result["checks"]["structure"] is True
    assert result["blocking"] == []
    assert "本集 4 场，超过建议的 1~3 场；可拆成更短的一集或合并相邻场（不拦截）" \
        in _advisories_text(result)
    assert result["policy"] == "ok"


def test_report_too_few_beats_is_advisory_only():
    """某场节拍低于建议下限 → 只提示（场号仍点名），不判死整集。"""
    scenes = [
        {"name": "祠堂 · 夜 · 内", "beats": copy.deepcopy(GOOD_BEATS)},
        {"name": "石阶 · 夜 · 外", "beats": [
            {"type": "action", "text": "他把族谱锁进木匣。"},
            {"type": "action", "text": "铜钥匙掉在地上。"},
        ]},
    ]
    result = script_completeness.report(_draft(scenes=scenes), _plan_item())

    assert result["checks"]["structure"] is True
    assert result["blocking"] == []
    assert "第 2 场节拍不足" in _advisories_text(result)
    assert result["policy"] == "ok"


# ─────────────────── report：语义落点 → advisories（policy=ok） ────────────

def test_report_major_beat_without_landing_is_named_as_advisory():
    """某条 major_beats 在本稿里无落点 → advisories 点名序号与前 12 字，但不阻断。"""
    plan_item = _plan_item(major_beats=PLAN_ITEM["major_beats"] + [
        "她把铜钥匙藏进袖口"])
    result = script_completeness.report(_draft(), plan_item)

    assert result["blocking"] == []
    assert result["checks"]["structure"] is True
    assert ("缺 major_beats 第 4 条落点：她把铜钥匙藏进袖口"
            in _advisories_text(result))
    assert result["stats"]["covered_beats"] == 3
    assert result["policy"] == "ok"


def test_report_missing_local_payoff_landing_is_advisory():
    """local_payoff 在本稿没有落点 → 单独提示，不阻断。"""
    result = script_completeness.report(
        _draft(), _plan_item(local_payoff="翻到族谱最后一页的签名"))

    assert result["blocking"] == []
    assert "缺 local_payoff 落点" in _advisories_text(result)
    assert result["policy"] == "ok"


def test_report_missing_exit_state_and_next_action_landings_are_advisories():
    """exit_state 与 next_episode_first_action 各自缺少落点时都要提示，不阻断。"""
    result = script_completeness.report(
        _draft(), _plan_item(exit_state="二叔承认翻过族谱",
                             next_episode_first_action="撬开二叔的木匣"))

    advisories = _advisories_text(result)
    assert "缺 exit_state 落点" in advisories
    assert "缺 next_episode_first_action 落点" in advisories
    assert result["blocking"] == []
    assert result["policy"] == "ok"


# ─────────────────────── report：closing 硬门（policy=continue） ────────────

def test_report_half_sentence_ending_fails_closing():
    """最后一条节拍是半句（<6 字）→ closing 硬门失败并回显前 12 字。"""
    beats = copy.deepcopy(GOOD_BEATS[:2]) + [
        {"type": "action", "text": "他猛地转"}]
    # hook 落在 episode_intent 里，保证本用例只命中「半句」这一条。
    result = script_completeness.report(_draft(beats=beats), _plan_item())

    assert result["checks"]["closing"] is False
    assert result["checks"]["structure"] is True
    assert "结尾未闭合：最后一个节拍是半句“他猛地转”" in _blocking_text(result)
    assert result["stats"]["hook_location"] == "last_scene"
    assert result["policy"] == "continue"


def test_report_hook_not_paid_off_in_last_scene_is_advisory():
    """钩子问题只出现在前面的场 → elsewhere 只提示，不再判死整集。"""
    first_scene_beats = copy.deepcopy(GOOD_BEATS[:2]) + [
        {"type": "dialogue", "speaker": "林晚", "text": "族谱上的陌生印记是谁留下的？"}]
    second_scene_beats = [
        {"type": "action", "text": "她把族谱合上，锁进木匣。"},
        {"type": "dialogue", "speaker": "林晚", "text": "确认有人来过祠堂，线索指向二叔。"},
        {"type": "action", "text": "她决定明天去追查那把铜钥匙。"},
    ]
    scenes = [{"name": "祠堂 · 夜 · 内", "beats": first_scene_beats},
              {"name": "石阶 · 夜 · 外", "beats": second_scene_beats}]
    # 分析侧车这里刻意不带 hook_question，否则它会替最后一场「证明」钩子已兑现。
    intent = {"promise": "族谱里藏着陌生印记", "protagonist_goal": "查清印记来源",
              "antagonist_pressure": "有人提前翻过族谱", "turn": "夹层里出现陌生印记"}
    result = script_completeness.report(_draft(scenes=scenes, intent=intent), _plan_item())

    assert result["stats"]["hook_location"] == "elsewhere"
    assert result["checks"]["closing"] is True
    assert "集末钩子没有在最后一场兑现" in _advisories_text(result)
    assert result["blocking"] == []
    assert result["policy"] == "ok"


def test_report_missing_hook_question_is_advisory():
    """草稿没有钩子问题句 → hook_location="missing" 只提示，不判死。"""
    result = script_completeness.report(_draft(hook_question=""), _plan_item())

    assert result["stats"]["hook_location"] == "missing"
    assert result["checks"]["closing"] is True
    assert "集末钩子没有在最后一场兑现" in _advisories_text(result)
    assert result["blocking"] == []
    assert result["policy"] == "ok"


# ───────────────────── report：truncation 硬门（policy=continue） ──────────

def test_report_truncated_draft_fails_truncation():
    """`_truncated=True` → truncation 硬门失败，blocking 点名 finish_reason=length。"""
    draft = _draft()
    draft["_truncated"] = True
    result = script_completeness.report(draft, _plan_item())

    assert result["checks"]["truncation"] is False
    assert result["stats"]["truncated"] is True
    assert "模型输出被长度上限截断（finish_reason=length）" in _blocking_text(result)
    # 结构没问题 → 走续写而不是整集判死。
    assert result["checks"]["structure"] is True
    assert result["policy"] == "continue"


def test_report_json_repaired_alone_is_not_truncation():
    """只有 `_json_repaired` 为真（尾逗号自愈后正常结束）不算截断。"""
    draft = _draft()
    draft["_json_repaired"] = True
    result = script_completeness.report(draft, _plan_item())

    assert result["checks"]["truncation"] is True
    assert result["stats"]["truncated"] is False
    assert result["complete"] is True


# ───────────────────────────── report：policy 三档 ─────────────────────────

def test_report_policy_three_levels():
    """ok / continue / fail 各由不同**硬门**触发，语义缺口不再参与。"""
    ok = script_completeness.report(_draft(), _plan_item())
    # 语义缺口（exit_state 没落点）已降为 advisory → 仍落稿，这是本用例的核心。
    advisory_only = script_completeness.report(
        _draft(), _plan_item(exit_state="二叔承认翻过族谱"))
    half_sentence = script_completeness.report(
        _draft(beats=copy.deepcopy(GOOD_BEATS[:2]) + [{"type": "action", "text": "他猛地转"}]),
        _plan_item())
    fail_case = script_completeness.report(_draft(), _plan_item(title=""))

    assert (ok["complete"], ok["policy"]) == (True, "ok")
    assert (advisory_only["complete"], advisory_only["policy"]) == (True, "ok")
    assert advisory_only["advisories"], "语义缺口必须仍被点名"
    assert (half_sentence["complete"], half_sentence["policy"]) == (False, "continue")
    assert (fail_case["complete"], fail_case["policy"]) == (False, "fail")


def test_report_empty_plan_item_refuses_to_guess():
    """plan_item 为空 → structure=False、policy=fail，文案说明无法判定（不猜）。"""
    result = script_completeness.report(_draft(), {})

    assert result["complete"] is False
    assert result["policy"] == "fail"
    assert result["blocking"] == ["分集计划里没有这一集的契约，无法判定完整性"]
    assert result["missing"] == ["分集计划里没有这一集的契约，无法判定完整性"]
    assert result["checks"]["structure"] is False


def test_report_non_dict_draft_does_not_raise():
    """草稿不是 dict → 按结构失败处理，不抛异常。"""
    result = script_completeness.report(None, _plan_item())

    assert result["checks"]["structure"] is False
    assert result["policy"] == "fail"
    assert result["stats"]["scenes"] == 0


# ─────────────────────────────── merge_parts ──────────────────────────────

ADDITION = {
    "beats": [
        {"scene_index": 1, "type": "action", "text": "他把族谱锁进木匣。"},
        {"scene_index": 1, "type": "dialogue", "speaker": "林晚",
         "function": "揭示", "source_refs": ["S1"], "text": "铜钥匙明天再找。"},
    ],
    "hook": {"type": "信息缺口", "question": "木匣里的钥匙是谁放的",
             "source_refs": ["S1"]},
}


def test_merge_parts_appends_beats_and_replaces_hook():
    """正例：按 scene_index 追加到对应场末尾，合法 hook 覆盖原值。"""
    draft = _draft()
    merged = script_completeness.merge_parts(draft, ADDITION)

    assert len(merged["scenes"][0]["beats"]) == 5 + 2
    assert merged["scenes"][0]["beats"][-2]["text"] == "他把族谱锁进木匣。"
    assert merged["hook"]["question"] == "木匣里的钥匙是谁放的"
    # 成功合并即视为本轮闭合。
    assert merged["_truncated"] is False
    assert merged["_finish_reason"] == "stop"


def test_merge_parts_is_idempotent():
    """同一 addition 合并两次：第二次因归一文本去重而不改变内容。"""
    draft = _draft()
    first = script_completeness.merge_parts(draft, ADDITION)
    second = script_completeness.merge_parts(first, ADDITION)

    assert len(second["scenes"][0]["beats"]) == len(first["scenes"][0]["beats"])
    assert second["scenes"] == first["scenes"]
    assert second["hook"] == first["hook"]


def test_merge_parts_does_not_mutate_inputs():
    """返回深拷贝：原稿与 addition 都不被修改。"""
    draft = _draft()
    before_draft = copy.deepcopy(draft)
    before_addition = copy.deepcopy(ADDITION)

    script_completeness.merge_parts(draft, ADDITION)

    assert draft == before_draft
    assert ADDITION == before_addition


def test_merge_parts_out_of_range_scene_index_falls_back_to_last_scene():
    """scene_index 越界（9）→ 追加到最后一场，并在 warnings 点名。"""
    draft = _draft(scenes=[
        {"name": "第一场", "beats": copy.deepcopy(GOOD_BEATS[:3])},
        {"name": "第二场", "beats": copy.deepcopy(GOOD_BEATS[3:])},
    ])
    addition = {"beats": [{"scene_index": 9, "type": "action",
                           "text": "木匣盖子自己弹开了一条缝。"}]}
    merged = script_completeness.merge_parts(draft, addition)

    assert len(merged["scenes"][0]["beats"]) == 3
    assert merged["scenes"][1]["beats"][-1]["text"] == "木匣盖子自己弹开了一条缝。"
    assert any("越界" in item for item in merged["warnings"])


def test_merge_parts_non_integer_scene_index_falls_back_to_last_scene():
    """scene_index 非整数（"1"）→ 同样按越界处理，不猜。"""
    addition = {"beats": [{"scene_index": "1", "type": "action",
                           "text": "她把木匣推到桌角。"}]}
    merged = script_completeness.merge_parts(_draft(), addition)

    assert merged["scenes"][0]["beats"][-1]["text"] == "她把木匣推到桌角。"
    assert any("越界" in item for item in merged["warnings"])


def test_merge_parts_invalid_addition_keeps_original_and_warns():
    """失败语义：addition 不是 dict → 返回原稿深拷贝 + 一条 warning，不抛。"""
    draft = _draft()
    draft["_truncated"] = True
    merged = script_completeness.merge_parts(draft, "not-a-dict")

    assert merged["warnings"] == ["续写结果格式无效，未合并"]
    assert len(merged["scenes"][0]["beats"]) == 5
    # 没补上内容就不许标「已闭合」，否则截断信号会被吞掉。
    assert merged["_truncated"] is True


def test_merge_parts_rejects_unusable_hook():
    """续写没给可用的 hook（缺 source_refs）→ 保留原 hook 并记 warning。"""
    addition = {"beats": [], "hook": {"type": "信息缺口", "question": "没有出处"}}
    merged = script_completeness.merge_parts(_draft(), addition)

    assert merged["hook"]["question"] == HOOK_QUESTION
    assert "续写没有给出可用的集末钩子" in merged["warnings"]


def test_merge_parts_never_adds_scenes():
    """续写不新增场景：场景数与原稿一致。"""
    draft = _draft(scenes=[
        {"name": "第一场", "beats": copy.deepcopy(GOOD_BEATS[:3])},
        {"name": "第二场", "beats": copy.deepcopy(GOOD_BEATS[3:])},
    ])
    merged = script_completeness.merge_parts(draft, ADDITION)

    assert len(merged["scenes"]) == 2


def test_merge_parts_rejects_draft_over_explicit_scene_limit():
    """调用方显式给 scene_count_max=3 时，4 场原稿 → ValueError（续写不许扩场景）。"""
    scenes = [{"name": "场%d" % index, "beats": copy.deepcopy(GOOD_BEATS)}
              for index in range(1, 5)]
    with pytest.raises(ValueError) as error:
        script_completeness.merge_parts(_draft(scenes=scenes), ADDITION,
                                        scene_count_max=3)
    assert str(error.value) == "续写试图新增场景，已拒绝"


def test_merge_parts_accepts_draft_over_three_scenes_by_default():
    """6 场原稿（场数超建议只是 advisory）→ 续写不得因场数被拒，否则死循环。"""
    scenes = [{"name": "场%d" % index, "beats": copy.deepcopy(GOOD_BEATS)}
              for index in range(1, 7)]
    merged = script_completeness.merge_parts(
        _draft(scenes=scenes),
        {"beats": [{"scene_index": 6, "type": "action",
                    "text": "她把铜钥匙攥进掌心。"}]})

    assert len(merged["scenes"]) == 6
    assert merged["scenes"][5]["beats"][-1]["text"] == "她把铜钥匙攥进掌心。"
    assert merged["_truncated"] is False


# ───────────────────────────── continue_gaps ───────────────────────────────

def test_continue_gaps_only_returns_blocking_and_only_when_continue():
    """续写缺口只取 blocking：语义 advisories 绝不进续写提示。"""
    semantic_only = script_completeness.report(
        _draft(), _plan_item(exit_state="二叔承认翻过族谱"))
    stale = script_completeness.report(
        _draft(beats=copy.deepcopy(GOOD_BEATS[:2]) + [{"type": "action", "text": "他猛地转"}]),
        _plan_item())

    assert script_completeness.continue_gaps(semantic_only) == []
    assert semantic_only["advisories"]
    gaps = script_completeness.continue_gaps(stale)
    assert gaps, "半句是 blocking，必须进入续写提示"
    assert all("major_beats" not in gap for gap in gaps)
    # 非 dict 输入容错
    assert script_completeness.continue_gaps(None) == []


# ───────────────────────────── continue_messages ──────────────────────────

MESSAGES = [
    {"role": "system", "content": "你是短剧编剧。"},
    {"role": "user", "content": "写第 1 集。"},
]


def test_continue_max_rounds_is_two():
    """续写轮数由提供方定义（消费方只读），契约值 2。"""
    assert script_completeness.CONTINUE_MAX_ROUNDS == 2


def test_continue_messages_appends_one_user_message_without_mutating_inputs():
    """返回新列表：长度 +1、末条为 user；入参 messages 与 draft 都不被修改。"""
    draft = _draft()
    missing = ["缺 major_beats 第 3 条落点：线索指向二叔", "集末钩子没有在最后一场兑现"]
    before_messages = copy.deepcopy(MESSAGES)
    before_draft = copy.deepcopy(draft)

    result = script_completeness.continue_messages(MESSAGES, draft, missing)

    assert len(result) == len(MESSAGES) + 1
    assert result[:len(MESSAGES)] == MESSAGES
    assert result[-1]["role"] == "user"
    assert MESSAGES == before_messages
    assert draft == before_draft


def test_continue_messages_content_states_gaps_scenes_and_output_contract():
    """追加消息含固定结构：不回写已有节拍、逐场摘要、缺口、输出契约与场号范围。"""
    draft = _draft(scenes=[
        {"name": "祠堂 · 夜 · 内", "beats": copy.deepcopy(GOOD_BEATS[:3])},
        {"name": "石阶 · 夜 · 外", "beats": copy.deepcopy(GOOD_BEATS[3:])},
    ])
    missing = ["缺口%d" % index for index in range(1, 8)]

    result = script_completeness.continue_messages(MESSAGES, draft, missing)
    body = result[-1]["content"]

    assert "你上一版剧本没有写完。下面列出缺口；只补缺口，不要重写已有节拍。" in body
    assert "【已有场景】" in body
    assert "1. 祠堂 · 夜 · 内（已有 3 个节拍）" in body
    assert "2. 石阶 · 夜 · 外（已有 2 个节拍）" in body
    assert "【缺口】" in body
    assert "【输出契约】" in body
    assert "scene_index 必须在 1..2 内" in body
    # 只列前 5 条缺口，控制消息长度。
    assert "- 缺口5" in body
    assert "缺口6" not in body


def test_continue_messages_without_scenes_says_so():
    """没有场景时明确写「没有可用的场景」，场号范围退化为 1..1。"""
    result = script_completeness.continue_messages(MESSAGES, {"scenes": []}, ["缺结尾"])
    body = result[-1]["content"]

    assert "（没有可用的场景）" in body
    assert "scene_index 必须在 1..1 内" in body


def test_continue_messages_respects_max_chars_budget():
    """max_chars 是这条追加消息的长度预算：超长场景与缺口会被压缩，但契约段保留。"""
    draft = _draft(scenes=[
        {"name": "很长的场景名" + "字" * 50, "beats": copy.deepcopy(GOOD_BEATS)}
        for _ in range(3)])
    missing = ["缺口" + "文" * 200 for _ in range(5)]

    result = script_completeness.continue_messages(MESSAGES, draft, missing, max_chars=600)
    body = result[-1]["content"]

    assert len(body) <= 600
    assert "【输出契约】" in body

# ─────────────── C-SCRIPT-FINISH@1：提供方注入的三个截断信号 ──────────────
#
# `report` 的 `truncation` 检查只读 `draft["_truncated"]`，信号本身由
# `siliconflow_client` 注入。公开入口（`chat_structured*`）依赖网关流，无法在本文件
# 里无网络复现；而三键的唯一计算出口就是下面这两个内部函数，因此直接对它们做
# 白盒断言——判定规则（length / 未收到 [DONE] 且自愈 / 缺失即 unknown）逐条对应契约。

import siliconflow_client  # noqa: E402


def test_finish_flags_injected_without_touching_existing_keys():
    """正常结束：三键为 stop / False / False，解析出的原有键一个不少。"""
    parsed = {"title": "证据现身", "scenes": []}
    result = siliconflow_client._inject_completion_flags(
        parsed, "stop", json_repaired=False, saw_done=True)

    assert result["title"] == "证据现身"
    assert result["_finish_reason"] == "stop"
    assert result["_truncated"] is False
    assert result["_json_repaired"] is False


def test_finish_flags_length_marks_truncated():
    """finish_reason=length → `_truncated=True`（长度上限是唯一权威截断信号）。"""
    result = siliconflow_client._inject_completion_flags(
        {}, "length", json_repaired=False, saw_done=False)

    assert result["_finish_reason"] == "length"
    assert result["_truncated"] is True


def test_finish_flags_missing_reason_falls_back_to_unknown():
    """网关没给 finish_reason → "unknown"，且**不报错**（老网关不能整批变失败）。"""
    for raw in (None, "", "weird_value"):
        result = siliconflow_client._inject_completion_flags(
            {}, raw, json_repaired=False, saw_done=True)
        assert result["_finish_reason"] == "unknown"
        assert result["_truncated"] is False


def test_finish_flags_content_filter_is_kept_as_enum_value():
    """content_filter 原样收敛到枚举里（不折叠成 unknown）。"""
    result = siliconflow_client._inject_completion_flags(
        {}, "content_filter", json_repaired=False, saw_done=True)
    assert result["_finish_reason"] == "content_filter"
    assert result["_truncated"] is False


def test_finish_flags_stream_ended_before_done_and_repaired_is_truncated():
    """流在 [DONE] 之前结束且靠自愈才解析成功 → 兜底判为截断。"""
    truncated = siliconflow_client._inject_completion_flags(
        {}, None, json_repaired=True, saw_done=False)
    assert truncated["_truncated"] is True
    assert truncated["_json_repaired"] is True

    # 收到了 [DONE] 的自愈（例如尾逗号）不是截断，只是 JSON 有瑕疵。
    normal = siliconflow_client._inject_completion_flags(
        {}, None, json_repaired=True, saw_done=True)
    assert normal["_truncated"] is False


def test_parse_json_with_flag_reports_whether_it_self_healed():
    """自愈标记的出口：正常 JSON → False；尾逗号 / 补括号自愈 → True。"""
    parsed, repaired = siliconflow_client._parse_json_with_flag('{"a": 1}')
    assert parsed == {"a": 1}
    assert repaired is False

    parsed, repaired = siliconflow_client._parse_json_with_flag('{"a": 1,}')
    assert parsed == {"a": 1}
    assert repaired is True

    parsed, repaired = siliconflow_client._parse_json_with_flag('{"a": {"b": 2}')
    assert parsed == {"a": {"b": 2}}
    assert repaired is True

    # 对外函数签名不变，仍直接返回解析出的对象。
    assert siliconflow_client.clean_and_repair_json('{"a": 1}') == {"a": 1}

# ─────────── contract 落点口径：容忍短语内标点，但必须连续（不误判） ───────────
#
# 真实草稿几乎必然在契约短语中间插逗号/顿号/省略号（「露出新名字，指向陌生人」）。
# 落点比较两侧都走 `_probe_norm`（去标点）才不会把「本已演到」判成「没演到」；
# 但它仍是**连续子串**匹配，所以短语被拆到两拍、或纯编造时必须继续判缺失。


@pytest.mark.parametrize("written", [
    "证据上露出新名字，指向陌生人。",
    "证据上露出新名字、指向陌生人。",
    "证据上露出新名字…指向陌生人。",
])
def test_report_contract_landing_tolerates_punctuation_inside_phrase(written):
    """短语中间被插逗号/顿号/省略号 → 仍判有落点（线上实例：exit_state 名字指向陌生人）。"""
    beats = copy.deepcopy(GOOD_BEATS) + [{"type": "action", "text": written}]
    result = script_completeness.report(
        _draft(beats=beats), _plan_item(exit_state="名字指向陌生人"))

    assert "缺 exit_state 落点" not in _advisories_text(result)
    assert result["stats"]["covered_beats"] == 3
    # 三项硬门也都通过：这条不是靠别的检查放水才过。
    assert result["blocking"] == []
    assert result["complete"] is True


def test_report_contract_landing_rejects_phrase_split_across_beats():
    """短语被拆到两个节拍、中间隔了别的叙述 → 仍提示缺失（防止过度放宽）。"""
    split_beats = [
        {"type": "action", "text": "证据上露出新名字。"},
        {"type": "action", "text": "林晚抬头看向窗外的雨。"},
        {"type": "action", "text": "指向陌生人。"},
    ]
    result = script_completeness.report(
        _draft(beats=copy.deepcopy(GOOD_BEATS) + split_beats),
        _plan_item(exit_state="名字指向陌生人"))

    assert "缺 exit_state 落点" in _advisories_text(result)
    assert result["checks"]["structure"] is True
    # 语义缺口只提示：结构完整即落稿，不再续写。
    assert result["blocking"] == []
    assert result["policy"] == "ok"


@pytest.mark.parametrize("written", [
    "陌生人闯进祠堂，把族谱抢走。",   # 只共享「陌生」两个字
    "新名字被墨涂掉了。",             # 只共享「名字」两个字
])
def test_report_contract_landing_rejects_invented_content(written):
    """纯编造（只共享 1~2 个字）→ 仍提示缺失，不得因放宽关键词口径而放过真缺失。

    `intent={}` 是刻意的：默认分析侧车里本来就含「陌生印记 / 指向二叔」这类与
    exit_state 同族的词，会把「只共享一两个字」变成「多个独立关键词命中」，让这条
    保护用例失去意义。这里把语料清空到只剩节拍，保护的是「编造内容不得靠零星
    共词过关」这个性质本身。
    """
    beats = copy.deepcopy(GOOD_BEATS[:2]) + [{"type": "action", "text": written}]
    result = script_completeness.report(
        _draft(beats=beats, intent={}),
        _plan_item(exit_state="名字指向陌生人"))

    assert "缺 exit_state 落点" in _advisories_text(result)
    assert result["blocking"] == []
    assert result["policy"] == "ok"

# ─────────── 截断 partial 恢复：半句必须丢弃，真实错误必须仍抛错 ───────────
#
# 真实模型被长度上限截断时，最常见的位置就是**某句节拍正文中间**（`"text": "他猛地转`）。
# 若此时解析失败，就拿不到 `_truncated`、进不了续写、剧本入口 500——「长度截断必须
# 续写」按字面不可达。以下用例同时锁住两个方向：真截断要能恢复出 partial，真错误
# 绝不能被洗成 partial。
import json  # noqa: E402


class _SSEFakeResponse:
    status = 200

    def __init__(self, lines):
        self._lines = lines

    def __iter__(self):
        return iter(self._lines)

    def close(self):
        pass


def _sse_lines(events, done=True):
    lines = []
    for event in events:
        lines.append(("data: " + json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
        lines.append(b"\n")
    if done:
        lines.extend((b"data: [DONE]\n", b"\n"))
    return lines


def _run_stream(monkeypatch, events, done=True):
    monkeypatch.setattr(
        siliconflow_client.urllib.request, "urlopen",
        lambda *args, **kwargs: _SSEFakeResponse(_sse_lines(events, done)))
    client = siliconflow_client.SiliconFlowClient(
        "sk-offline-test", "https://example.invalid/v1")
    return client.chat_structured_stream(
        [{"role": "user", "content": "写第 1 集"}], model="test-model")


# 截断在节拍正文中间：最后一句只有半句「他猛地转」。
TRUNCATED_HALF = (
    '{\n  "scenes": [\n    {"name": "祠堂 · 日 · 内", "beats": [\n'
    '      {"type": "action", "text": "他猛地转')


def test_truncated_stream_recovers_partial_and_drops_half_sentence(monkeypatch):
    """节拍正文中间截断 + length → partial 恢复 + 三键，且半句被丢弃而不是补全。"""
    result = _run_stream(monkeypatch, [
        {"choices": [{"delta": {"content": TRUNCATED_HALF}, "finish_reason": None}]},
        {"choices": [{"delta": {}, "finish_reason": "length"}]},
    ], done=False)

    assert result["_truncated"] is True
    assert result["_finish_reason"] == "length"
    assert result["_json_repaired"] is True
    assert result["scenes"], "恢复结果必须是含非空 scenes 的对象"
    assert "他猛地转" not in json.dumps(result, ensure_ascii=False)


def test_non_stream_length_truncation_recovers_partial(monkeypatch):
    """非流式路径同样按 finish_reason=length 触发恢复。"""
    client = siliconflow_client.SiliconFlowClient(
        "sk-offline-test", "https://example.invalid/v1")
    monkeypatch.setattr(client, "_post_json", lambda url, payload, **kwargs: {
        "choices": [{"message": {"content": TRUNCATED_HALF},
                     "finish_reason": "length"}]})

    result = client.chat_structured([{"role": "user", "content": "写第 1 集"}], model="test-model")

    assert result["_truncated"] is True
    assert result["_finish_reason"] == "length"
    assert result["_json_repaired"] is True
    assert "他猛地转" not in json.dumps(result, ensure_ascii=False)


def test_complete_string_missing_brace_is_regular_repair_not_truncation(monkeypatch):
    """字符串完整、仅缺 `}` → 仍走原自愈，不算截断（与既有三键用例一致）。"""
    body = ('{"scenes": [{"name": "祠堂", "beats": [{"type": "action", '
            '"text": "他猛地把证据翻过来。"}]}')
    result = _run_stream(monkeypatch, [
        {"choices": [{"delta": {"content": body}, "finish_reason": None}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}]},
    ])

    assert result["_json_repaired"] is True
    assert result["_truncated"] is False
    assert result["_finish_reason"] == "stop"
    assert result["scenes"][0]["beats"][0]["text"] == "他猛地把证据翻过来。"


def test_syntax_error_with_stop_still_raises_original_error(monkeypatch):
    """真实语法错误 + finish_reason=stop → 仍抛原 ValueError（不得被恢复吞掉）。"""
    with pytest.raises(ValueError) as error:
        _run_stream(monkeypatch, [
            {"choices": [{"delta": {"content": '{"a": }'}, "finish_reason": None}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        ])

    assert "JSON 解析自愈失败" in str(error.value)
    assert not isinstance(error.value, siliconflow_client.ModelRefusalError)


def test_syntax_error_with_length_is_not_washed_into_partial(monkeypatch):
    """真实语法错误即使标了 length，也不得洗成 partial（红线）。"""
    with pytest.raises(ValueError) as error:
        _run_stream(monkeypatch, [
            {"choices": [{"delta": {"content": '{"a": }'}, "finish_reason": None}]},
            {"choices": [{"delta": {}, "finish_reason": "length"}]},
        ])

    assert "JSON 解析自愈失败" in str(error.value)


def test_empty_skeleton_after_truncation_is_not_success(monkeypatch):
    """只剩空壳 `{"scenes": []}` → 不得当成功（否则会跳过续写并落空稿）。"""
    with pytest.raises(ValueError) as error:
        _run_stream(monkeypatch, [
            {"choices": [{"delta": {"content": '{"scenes": []'}, "finish_reason": None}]},
            {"choices": [{"delta": {}, "finish_reason": "length"}]},
        ])

    assert "空壳" in str(error.value)


def test_refusal_with_length_still_raises_model_refusal(monkeypatch):
    """模型拒答 + length → 仍是 ModelRefusalError，不得被当成「写了一半」。"""
    with pytest.raises(siliconflow_client.ModelRefusalError):
        _run_stream(monkeypatch, [
            {"choices": [{"delta": {"content": "抱歉，我无法按要求输出这种内容。"},
                          "finish_reason": None}]},
            {"choices": [{"delta": {}, "finish_reason": "length"}]},
        ], done=False)

# ══════════════ 落点判定：关键词命中率（2026-11-10 系统性假失败修复） ══════════════
#
# 线上真实失败：第 1 集剧本内容全部演到，但 `contract` 判 False、covered_beats=0、
# missing 8 条。根因是旧的「前 6 字连续子串」口径把契约标签前缀一起拿去匹配
# （probe 变成「施压张超带人」），而草稿正文永远是「张超！」「少废话！」这类
# 具体台词 → 每集都判「契约没落地」→ 续写 2 轮后失败。
#
# 新口径：剥标签前缀 → 抽 2~4 字关键词 → 命中率（>=0.35 或 >=3 个）判定。
# 优先序：宁可漏判（放过覆盖不足）不可误判（让用户白跑 2 轮续写后失败）。

# 以下三条来自 projects/6 的真实分集计划 / 失败稿（第 1 集），只读不写：
# 保留「带标签前缀」与「摘要式长句 + 具体台词」这两项关键特征。
REAL_EP1 = {
    "episode_id": "EP-001",
    "title": "疯子以命换命，古神塔开启",
    "entering_state": "叶飞在紫竹林疯狂练剑，距离杂役晋升测试只剩一个月，若不突破炼气四重就会被逐出宗门，"
                      "再也无法为村长和村民报仇；他手中仅剩三枚凝气丹，是最后的突破希望。",
    "hook": "叶飞被金色光束带入古神塔大殿，塔中三个大字浮现——古神塔；这座他从小反复梦到的巨塔为何在此刻开启？"
            "它会让一个刚被刺穿胸膛的杂役弟子付出什么代价、获得什么力量？",
    "goal": "保住最后三枚凝气丹，在仅剩一个月内冲击炼气四重，避免被逐出宗门，保留替村长和村民报仇的可能。",
    "opposition": "张超仗着炼气四重修为和外门弟子兄长张翰撑腰，长期在杂役峰收取凝气丹、欺凌弱小；"
                  "他带两名同伙以三息为限逼叶飞交丹，并以玄技开山剑术碾压叶飞。",
    "first_strategy": "叶飞紧握长剑，明确拒绝交出凝气丹，先以言语揭穿张超靠凝气丹堆修为却不过如此，"
                      "再愤而出剑直斩张超咽喉。",
    "turn": "张超被激怒后施展只有外门弟子才能修习的玄技开山剑术，轰断叶飞长剑并直刺其要害；"
            "叶飞却不闪不避，以胸膛迎剑，拼死抓住张超右手，用断剑反刺张超胸口，战局从单方面碾压变成两败俱伤的以命换命。",
    "local_payoff": "叶飞不再屈从张超的勒索，当众出剑反抗；在张超施展玄技、长剑被轰断后，他以胸膛迎剑、"
                    "死抓张超右手，用断剑刺入张超胸口，让张超付出代价，兑现了“宁死也不屈从”的意志。",
    "exit_state": "叶飞以命换命刺穿张超胸口后重伤倒地，意识濒散时灵魂深处爆发古老光辉，被金色巨塔接引进入古神塔大殿；"
                  "他的肉身命运与修炼之路发生不可逆转折，从必死杂役变成古神塔选中之人。",
    "next_episode_first_action": "叶飞在古神塔大殿中抬头看清“古神塔”三个大字，并面对金色光柱中即将出现的塔灵或传承考验。",
    "major_beats": [
        "进入/钩子：一个月内不突破炼气四重就会被逐出宗门，叶飞满手鲜血仍疯狂斩竹",
        "施压：张超带人索要拖欠三天的凝气丹，威胁把他打成废狗",
        "主动行动：叶飞拒绝交丹，嘲讽张超修为不过如此，拔剑斩向张超咽喉",
        "反制：张超以宝剑挡剑并施展外门玄技开山剑术，轰断叶飞长剑，剑锋刺入叶飞胸膛",
        "局部兑现/集尾钩子：叶飞以命换命用断剑刺穿张超胸口，重伤濒死时灵魂深处古老光辉爆发，他被接引进古神塔大殿",
    ],
}

REAL_DRAFT_INTENT = {
    "promise": "一个被视作废物的杂役弟子当众出剑反抗，以命换命，重伤之际被梦中巨塔接引，开启不可逆的修炼转折。",
    "protagonist_goal": "保住最后三枚凝气丹，在仅剩一个月内冲击炼气四重，避免被逐出宗门，保留替村长和村民报仇的可能。",
    "antagonist_pressure": "张超仗着炼气四重修为和兄长张翰撑腰，带同伙以三息为限逼叶飞交丹，"
                           "并施展只有外门弟子才能修习的玄技开山剑术。",
    "turn": "叶飞长剑被轰断、胸膛被刺穿，却以命换命抓住张超右手，用断剑反刺张超胸口，从单方面碾压变成两败俱伤。",
    "hook_question": "叶飞被金色光束带入古神塔大殿，这座他从小反复梦到的巨塔为何在此刻开启？它会让他付出什么代价、获得什么力量？",
}

# 从真实失败稿摘出的关键节拍（原样照录，只删掉与本用例无关的次要节拍）。
REAL_DRAFT_BEAT_GROUPS = [
    [
        "只剩一个月！不突破炼气四重，就会被逐出宗门！",
        "叶飞双手崩裂出无数伤口鲜血，仍不停下斩竹，鲜血顺着剑柄滴进泥里。",
        "叶飞！这个月的凝气丹已经拖欠三天了，是不是又要老子帮你长长记性？",
        "少废话！三息之内不交出凝气丹，老子把你打成废狗！",
    ],
    [
        "叶飞手中长剑‘刹’的一声猛斩向张超咽喉，张超翻手祭出一柄宝剑挡住剑锋。",
        "张超！你每个月吸收那么多凝气丹，修为却也不过如此！",
        "张超长剑上猛然绽放褐色剑芒，瞬间轰断叶飞的长剑，剑锋直指叶飞要害。",
        "叶飞面对剑锋不闪不避，主动用胸膛迎上去，锋利剑锋刺入胸膛，血如泉涌。",
        "叶飞拼尽剩下的气力死死抓住张超握剑的右手，手持断剑直攻张超的胸膛。",
        "张超被断剑直接插入胸口，鲜血四溅。",
        "叶飞以命换命，用断剑刺穿张超的胸口。",
    ],
    [
        "叶飞灵魂深处爆发一道璀璨古老光辉，仿佛跨越无数岁月时光而来。",
        "叶飞再回神时，身影已身处一座金碧辉煌的古老大殿之内。",
        "叶飞抬头望去，大殿中心金色光柱之内浮现出龙飞凤舞的三个大字，古神塔。",
    ],
]


def _real_draft():
    """用真实失败稿的最小片段重建一份草稿（三段场景，保留标签式契约）。"""
    return {
        "schema_version": 2,
        "title": REAL_EP1["title"],
        "episode_intent": copy.deepcopy(REAL_DRAFT_INTENT),
        "scenes": [
            {"name": "紫竹林 · 日 · 外",
             "beats": [{"type": "action", "text": text} for text in group]}
            for group in REAL_DRAFT_BEAT_GROUPS
        ],
        "hook": {"type": "身份反转", "question": REAL_DRAFT_INTENT["hook_question"],
                 "source_refs": ["S1"]},
    }


# ── 1. 真实失败稿回归：5 条 major_beats 全算演到，结构全过 ─────────────────

def test_report_real_failed_draft_lands_all_five_major_beats():
    """线上那份「内容全演到却被判契约没落地」的稿子，修复后必须全绿。"""
    result = script_completeness.report(_real_draft(), dict(REAL_EP1))

    assert result["stats"]["covered_beats"] == 5
    assert result["blocking"] == []

    missing = _missing_text(result)
    for fragment in ("缺 major_beats", "缺 local_payoff 落点", "缺 exit_state 落点",
                     "缺 next_episode_first_action 落点"):
        assert fragment not in missing
    # 这份稿子本身是真写完的，三项硬门都应该过。
    assert result["complete"] is True
    assert result["policy"] == "ok"


# ── 1b. 真实计划 7 条 major_beats + 6 场：第 2 条判不到落点也必须落稿 ───────

# 原样抄自 projects/6/episode_plan.json 第 1 集（只摘 major_beats）。
REAL_EP1_SEVEN_BEATS = [
    "破晓紫竹林，叶飞带血斩竹苦修，独白只剩一个月期限与灭村血仇",
    "张超三人现身，以拖欠凝气丹为由勒索威胁",
    "叶飞拒绝交出最后三枚凝气丹，攥剑对峙",
    "张超施展外门玄技开山剑术，轰断叶飞长剑",
    "叶飞不闪不避以胸膛迎剑，抓住张超右手，断剑反刺其胸口",
    "叶飞狂笑倒在血泊，意识坠入黑暗仍喊不甘心",
    "灵魂深处古老光辉爆发，金色巨塔开启，叶飞被接引入古神塔大殿",
]


def _real_draft_six_scenes():
    """把真实失败稿的三段节拍各拆成两场（共 6 场），其余同构。"""
    groups = []
    for group in REAL_DRAFT_BEAT_GROUPS:
        half = (len(group) + 1) // 2
        groups.append(group[:half])
        groups.append(group[half:])
    draft = _real_draft()
    draft["scenes"] = [
        {"name": "紫竹林 · 破晓 · 外",
         "beats": [{"type": "action", "text": text} for text in group]}
        for group in groups
    ]
    return draft


def test_report_real_failed_draft_six_scenes_seven_beats_still_lands():
    """7 条 major_beats + 6 场 + 结尾闭合 + 未截断 → 必须落稿。

    这是今天连锁死循环的原始形态：第 2 条 major_beats 换了措辞（「张超三人」vs
    草稿「张超带两名同伙」）、hook 问句不可能在最后一场台词里兑现。两者都只允许
    进 advisories，`blocking` 必须为空、policy 必须 ok。
    """
    plan_item = dict(REAL_EP1, major_beats=REAL_EP1_SEVEN_BEATS)
    result = script_completeness.report(_real_draft_six_scenes(), plan_item)

    assert result["stats"]["scenes"] == 6
    assert result["stats"]["truncated"] is False
    assert result["blocking"] == [], result["blocking"]
    assert result["checks"] == {"structure": True, "closing": True,
                                "truncation": True}
    assert result["policy"] == "ok"
    assert result["complete"] is True
    # 场数超建议只提示。
    assert "本集 6 场" in _advisories_text(result)
    # 「缺第 2 条落点」允许出现（同一个剧情不同措辞判不到），但绝不影响落稿。
    assert "缺 major_beats 第 2 条落点" in _advisories_text(result)
    assert "缺 major_beats 第 2 条落点" not in _blocking_text(result)


# ── 1c. 硬门保护：未登记 speaker / 出处无法回指仍必须 fail ──────────────────

def test_report_dialogue_missing_speaker_no_longer_fails():
    """2026-11-11 修订：缺 speaker 不再判死整集（原为结构硬门）。

    实测事故：模型把环境音 / 拟声描写「一声声惨叫，穿过地窖木板，钻进他耳朵里。」
    写成 `type=dialogue` 却没给 speaker，流式预览抛 ValueError、完整性门又判
    policy=fail，整个生成请求被打断、逼用户「重试」，而模型当时还在写。
    新口径：上游 `script_draft_diagnostics` 先修再审、原地改判 action（原文不丢、
    不编造角色）；完整性门即使被直接调用也不越权判死。真正可机检的
    「说话人未在 characters 登记」仍是硬门，见下一条测试。
    """
    beats = copy.deepcopy(GOOD_BEATS)
    beats[2] = {"type": "dialogue", "text": "确认有人来过祠堂，线索指向二叔。"}
    result = script_completeness.report(_draft(beats=beats), _plan_item())

    assert result["checks"]["structure"] is True, result["blocking"]
    assert "缺少说话人" not in _blocking_text(result)
    assert result["policy"] != "fail", result


def test_report_unregistered_speaker_fails():
    """speaker 未在 characters 登记 → 结构硬门失败；VOICE_ONLY（旁白）不算未登记。"""
    draft = _draft()
    draft["characters"] = [{"name": "林晚"}]
    beats = copy.deepcopy(GOOD_BEATS) + [
        {"type": "dialogue", "speaker": "路人甲", "text": "门后有动静。"},
        {"type": "dialogue", "speaker": "旁白", "text": "夜色压了下来。"},
    ]
    draft["scenes"] = [{"name": "祠堂 · 夜 · 内", "beats": beats}]

    result = script_completeness.report(draft, _plan_item())

    assert "说话人「路人甲」未在 characters 登记" in _blocking_text(result)
    assert "旁白" not in _blocking_text(result)
    assert result["policy"] == "fail"


def test_report_beat_source_refs_must_resolve_to_source_map():
    """给了 source_map，节拍没有 source_refs 或引用来路不明的 id → 结构硬门失败。"""
    draft = _draft()
    draft["source_map"] = [{"id": "S1", "quote": "林晚进入祠堂"}]
    no_refs = copy.deepcopy(GOOD_BEATS)
    draft["scenes"] = [{"name": "祠堂 · 夜 · 内", "beats": no_refs}]

    result = script_completeness.report(draft, _plan_item())

    assert "没有 source_refs" in _blocking_text(result)
    assert result["policy"] == "fail"

    bad_refs = copy.deepcopy(GOOD_BEATS)
    bad_refs[0]["source_refs"] = ["S9"]
    draft["scenes"] = [{"name": "祠堂 · 夜 · 内", "beats": bad_refs}]
    result = script_completeness.report(draft, _plan_item())
    assert "S9" in _blocking_text(result)
    assert result["policy"] == "fail"


# ── 2. 真没写仍提示缺失：契约说施压，草稿去河边钓鱼 ────────────────────────

def test_report_major_beat_with_unrelated_draft_is_still_advisory():
    """草稿内容与 major_beats 完全无关 → 仍提示缺失，但不判死（交给人工审核）。"""
    unrelated_beats = [
        {"type": "action", "text": "两个人在河边钓鱼。"},
        {"type": "action", "text": "鱼漂沉下去又浮起来。"},
        {"type": "dialogue", "speaker": "林晚", "text": "今天风很大，鱼也不上钩。"},
    ]
    draft = _draft(beats=unrelated_beats, intent={})
    result = script_completeness.report(
        draft, _plan_item(major_beats=["施压：张超带人索要凝气丹"]))

    assert result["stats"]["covered_beats"] == 0
    assert "缺 major_beats 第 1 条落点" in _advisories_text(result)
    assert result["blocking"] == []
    assert result["policy"] == "ok"


# ── 3. 标签前缀必须剥掉：抽词不能把「施压」算进关键词 ─────────────────────

def test_contract_terms_strips_label_prefix():
    """「施压：张超带人索要凝气丹」→ 关键词里不得出现「施压」。"""
    terms = script_completeness._contract_terms("施压：张超带人索要凝气丹")

    assert terms, "剥掉标签后必须还能抽出关键词"
    assert not any("施压" in term for term in terms)
    # 标签之后的内容仍要抽到（否则等于整条丢弃）。
    assert any("张超" in term for term in terms)


# ── 4. 空文本：空 needle 一律算未覆盖，不得因「空串命中」放行 ──────────────

def test_covered_terms_empty_needle_is_not_covered():
    """needle 为空 / 只有标签冒号 → 必须返回 False。"""
    corpus = ["证据上露出新名字，指向陌生人。"]

    assert script_completeness._covered_terms(corpus, "") is False
    assert script_completeness._covered_terms(corpus, "   ") is False
    assert script_completeness._covered_terms(corpus, "：") is False


# ── 5. 阈值边界：3/10 靠 hits==3 放行，2/10 拒绝，4/10 靠比例放行 ──────────

THRESHOLD_NEEDLE = "张超、带人、索要、凝气、宝剑、剑锋、咽喉、断剑、胸口、古塔"


def test_covered_terms_threshold_boundaries():
    """10 个独立关键词：命中 3 个 → True（hits==3）；2 个 → False；4 个 → True。"""
    terms = script_completeness._contract_terms(THRESHOLD_NEEDLE)
    assert len(terms) == 10

    assert script_completeness._covered_terms(["张超带人索要"], THRESHOLD_NEEDLE) is True
    assert script_completeness._covered_terms(["张超带人"], THRESHOLD_NEEDLE) is False
    assert script_completeness._covered_terms(["张超带人索要宝剑"], THRESHOLD_NEEDLE) is True


# ── 6. 破坏性保护：只命中一个很常见的词不得整条放行 ──────────────────────

def test_covered_terms_rejects_single_common_word():
    """10 个关键词里草稿只命中「叶飞」这一个常见词 → hits=1 → 仍判未覆盖。"""
    needle = "叶飞、带人、索要、凝气、宝剑、剑锋、咽喉、断剑、胸口、古塔"

    terms = script_completeness._contract_terms(needle)
    assert len(terms) == 10
    assert script_completeness._covered_terms(["叶飞站在河边。"], needle) is False

# ───────── 全角结构引号：解析层受控恢复（2026-11-10 真实失败回归）─────────
#
# 用户现场：点「重新做」后报「拆分集没成功，原文没有被改动」，台账里的真实错误是
# `JSON 解析自愈失败: Expecting property name enclosed in double quotes: line 2 column 3`。
# 原始输出把整篇 JSON 的**结构引号**写成了中文全角引号（`“state_changes”`、`“ordinal”`），
# 值内部又带中文单引号（`‘疯子’`）。旧自愈链只补括号/尾逗号，不认全角引号，直接抛错，
# 整次分集失败、用户看不到任何清单。
#
# 修复口径（与既有治理一致：能确定性修的就不该让用户重跑）：
#   1. 只归一化**结构位置**的成对全角引号，值内部内容逐字保留；
#   2. 修完必须 `json.loads` 成功 + 顶层非空对象（可选 `expect_keys`），否则抛原错；
#   3. 正常 JSON 不进入恢复；成功时按既有约定标记 `_json_repaired=True`。

FULLWIDTH_PLAN_SAMPLE = """{
  “state_changes”: [
    {
      “ordinal”: 1,
      “change”: “叶飞从一味隐忍的杂役弟子，变成当众拔剑并以断剑重创张超的‘疯子’，自己也重伤将死。”,
      “evidence”: “第1章第79-139行：叶飞喊‘我不但敢动手，我还敢杀了你’，张超的跟班当场愣住。”,
      “hook”: “叶飞重伤将死，那把断剑落进了谁的手里？”
    }
  ],
  “episodes”: [
    {
      “ep”: 1,
      “episode_id”: “EP-001”,
      “title”: “断剑立威”,
      “target_seconds”: 90,
      “source_spans”: [{"chapter": 1, "start_line": 79, "end_line": 139, "source_refs": ["CH-001"]}],
      “warnings”: []
    }
  ]
}"""

FULLWIDTH_CHANGE_TEXT = (
    "叶飞从一味隐忍的杂役弟子，变成当众拔剑并以断剑重创张超的‘疯子’，自己也重伤将死。")


def test_fullwidth_quote_sample_is_recovered_and_preserves_inner_quotes():
    """真实样本：全角结构引号归一化后解析成功，值内的中文单引号原样保留。"""
    parsed, repaired = siliconflow_client._parse_json_with_flag(FULLWIDTH_PLAN_SAMPLE)

    assert repaired is True, "全角结构引号样本必须走恢复路径"
    assert set(parsed) == {"state_changes", "episodes"}
    assert parsed["state_changes"][0]["ordinal"] == 1
    # `‘疯子’` / `‘我不但敢动手…’` 是中文单引号，JSON 不要求转义，一个都不能改。
    assert parsed["state_changes"][0]["change"] == FULLWIDTH_CHANGE_TEXT
    assert "‘疯子’" in parsed["state_changes"][0]["change"]
    assert parsed["episodes"][0]["episode_id"] == "EP-001"
    assert parsed["episodes"][0]["target_seconds"] == 90


def test_fullwidth_recovery_is_marked_as_json_repaired_not_truncated():
    """修复成功按既有约定标记 `_json_repaired=True`；正常结束不得被判成截断。"""
    parsed, repaired = siliconflow_client._parse_json_with_flag(FULLWIDTH_PLAN_SAMPLE)
    flagged = siliconflow_client._inject_completion_flags(
        parsed, "stop", json_repaired=repaired, saw_done=True)

    assert flagged["_json_repaired"] is True
    assert flagged["_truncated"] is False, "正常结束的引号修复不是截断，不能触发续写"


def test_normal_json_with_chinese_quotes_inside_values_is_untouched():
    """值内带中文全角引号的**合法** JSON 原样解析：不进恢复路径、结果与改动前一致。"""
    raw = '{"change": "他说“你好”就走了，没有回头", "quote": "\\"转义\\" 也正常"}'
    parsed, repaired = siliconflow_client._parse_json_with_flag(raw)

    assert repaired is False, "原样就能解析的 JSON 不许进入恢复路径"
    assert parsed == {"change": "他说“你好”就走了，没有回头", "quote": '"转义" 也正常'}


BROKEN_FULLWIDTH_SAMPLE = """{
  “state_changes”: [
    {“ordinal”: 1, “change”: }
}"""


def test_unrecoverable_fullwidth_structure_raises_original_error():
    """全角引号 + 结构残缺到无法安全还原 → 仍抛原 `ValueError`，文案逐字不变。"""
    with pytest.raises(ValueError) as excinfo:
        siliconflow_client._parse_json_with_flag(BROKEN_FULLWIDTH_SAMPLE)

    message = str(excinfo.value)
    assert "JSON 解析自愈失败" in message
    assert "原始截取文本" in message


def test_fullwidth_recovery_does_not_rewrite_long_value_text():
    """修复只改引号形态：长文本值必须逐字等于输入里的对应内容。"""
    long_text = ("叶飞从杂役弟子变成‘疯子’，断剑重创张超，自己也重伤将死；"
                 "围观者一句话都不敢说，雨还在下。")
    raw = ('{\n  “change”: “' + long_text + '”,\n'
           '  “ordinal”: 1\n}')
    parsed, repaired = siliconflow_client._parse_json_with_flag(raw)

    assert repaired is True
    assert parsed["change"] == long_text, "修复不得改动值里的任何一个字"


def test_fullwidth_recovery_respects_expected_structure_keys():
    """调用方给了期望形态（分集要含 episodes）时，缺键视为修复失败、仍抛原错。"""
    raw = '{\n  “state_changes”: [\n    {“ordinal”: 1}\n  ]\n}'

    with pytest.raises(ValueError):
        siliconflow_client._parse_json_with_flag(raw, expect_keys=("episodes",))

    # 同一段文本不要求 episodes 时能修好：证明放弃原因就是缺期望键（结构底线生效）。
    parsed, repaired = siliconflow_client._parse_json_with_flag(raw)
    assert repaired is True
    assert parsed["state_changes"][0]["ordinal"] == 1


# ───────── 键名缺闭合引号 / 台账截断（2026-11-12 真实失败回归）─────────
#
# 现场：星火 x2.6 在 ep-002 剧本里把 10 处 `"function": "…"` 写成
# `"function: "…"`（键的闭合引号被吞）。旧自愈链不认这个形态 → 抛错 →
# `/api/drama/initialize/stream` 直接发 SSE error，本轮后面五步全被跳过。
# 另一类：出处台账被长度截断，而截断恢复底线只认 `scenes`，`source_map`
# 必然恢复失败 → 同样判死整轮。

MISSING_KEY_QUOTE_SAMPLE = """{
  "title": "古神塔现世",
  "scenes": [
    {"name": "意识深渊", "beats": [
      {"type": "action", "text": "另一名弟子回头看叶飞。", "function: "目击叶飞濒死"},
      {"type": "dialogue", "speaker": "张超同伴", "text": "快救人！", "function: "点出追责风险"}
    ]}
  ]
}"""


def test_missing_key_quote_sample_is_recovered_without_rewriting_values():
    parsed, repaired = siliconflow_client._parse_json_with_flag(MISSING_KEY_QUOTE_SAMPLE)

    assert repaired is True, "键名缺引号应走确定性恢复，而不是判死整轮"
    beats = parsed["scenes"][0]["beats"]
    assert [beat["function"] for beat in beats] == ["目击叶飞濒死", "点出追责风险"]
    assert parsed["title"] == "古神塔现世"


def test_missing_key_quote_repair_leaves_valid_json_untouched():
    """值里出现 `key: ` 形态但整体合法 → 不进恢复路径，一个字都不改。"""
    raw = '{"text": "叶飞说 function: 走开", "scenes": []}'
    parsed, repaired = siliconflow_client._parse_json_with_flag(raw)

    assert repaired is False
    assert parsed["text"] == "叶飞说 function: 走开"


def test_unrecoverable_json_raises_retryable_parse_error():
    """确实修不好的 JSON 仍抛专用可重试错误，文案与旧版逐字一致。"""
    from siliconflow_client import StructuredOutputParseError

    with pytest.raises(StructuredOutputParseError) as excinfo:
        siliconflow_client._parse_json_with_flag('{ "a": 1,, }')

    assert isinstance(excinfo.value, ValueError)
    assert "JSON 解析自愈失败" in str(excinfo.value)
    assert "原始截取文本" in str(excinfo.value)


TRUNCATED_SOURCE_MAP = ('{"source_map": [\n'
                        '  {"id": "S1", "quote": "天刚破晓，清晨朦胧的雾气笼罩着连绵山川，紫竹林里传来金斧交击之声。"},\n'
                        '  {"id": "S2", "quote": "叶飞握紧断剑，指节发白，盯着张超一步步逼近。"},\n'
                        '  {"id": "S3", "quote": "张超冷笑')


def test_truncated_recovery_accepts_source_map_not_only_scenes():
    """台账被长度截断时也能恢复出有效前缀，不再被解析层直接判死。"""
    partial = siliconflow_client._recover_truncated_json(TRUNCATED_SOURCE_MAP)

    assert partial is not None
    assert len(partial["source_map"]) >= 2
    # 剧本正文的空壳门仍独立保留，不因为放宽通用底线而失效。
    assert siliconflow_client._has_usable_scenes(partial) is False


def test_usable_payload_rejects_empty_shell():
    assert siliconflow_client._has_usable_payload({"scenes": []}) is False
    assert siliconflow_client._has_usable_payload({}) is False
    assert siliconflow_client._has_usable_payload({"source_map": [{"id": "S1"}]}) is True

# ── 忠实转写模式（faithful）：剧本侧门禁降级与提示词分支（R3） ───────────────


def test_report_faithful_skips_contract_fields_but_keeps_scene_gates():
    """faithful：契约字段缺失不判死（它们本来就不在忠实计划里）；0 场/空节拍仍是硬门。"""
    empty_plan = {key: "" for key in PLAN_ITEM}

    faithful = script_completeness.report(_draft(), empty_plan, 90.0, "原文", faithful=True)
    assert not any("缺本集契约字段" in item for item in faithful["blocking"]), \
        faithful["blocking"]
    assert faithful["checks"]["structure"] is True
    assert faithful["complete"] is True
    assert faithful["policy"] == "ok"

    adapted = script_completeness.report(_draft(), empty_plan, 90.0, "原文")
    assert any("缺本集契约字段" in item for item in adapted["blocking"]), adapted["blocking"]
    assert adapted["policy"] == "fail"


def test_report_faithful_still_blocks_empty_scenes_and_empty_beats():
    """忠实转写只豁免戏剧契约：真空硬门（0 场 / 某场没有节拍）照旧 blocking。"""
    empty_plan = {key: "" for key in PLAN_ITEM}

    no_scenes = script_completeness.report(
        _draft(scenes=[]), empty_plan, 90.0, "原文", faithful=True)
    assert "本集没有任何场景" in _blocking_text(no_scenes)
    assert no_scenes["policy"] == "fail"

    no_beats = script_completeness.report(
        _draft(scenes=[{"name": "祠堂 · 夜 · 内", "beats": []}]),
        empty_plan, 90.0, "原文", faithful=True)
    assert "第 1 场没有节拍" in _blocking_text(no_beats)


def _roundtable_analysis():
    """一份不触发其他噪音的圆桌侧车：2 场、有 source_spans、无机检错误。"""
    return {
        "contract_gaps": [{"field": "goal", "value": "拿回证据",
                           "instruction": "把这一句落成可见动作或对白"}],
        "diagnostics": {"errors": [], "warnings": []},
        "scenes": [{"name": "祠堂 · 夜 · 内", "beats": [{"type": "action", "text": "进门"}]},
                   {"name": "族谱前 · 夜 · 内", "beats": [{"type": "action", "text": "翻开"}]}],
        "episode_contract": {"source_spans": [{"chapter": 1, "start_line": 1,
                                               "end_line": 2}]},
    }


def _finding(review, code):
    return next((row for row in review["findings"] if row["code"] == code), None)


def test_roundtable_faithful_downgrades_contract_gaps_and_skips_link_fields():
    """faithful：契约缺口降 WARN、集末状态/下集首动作不检查——否则忠实稿永远锁不上。"""
    plan_item = {"goal": "拿回证据"}          # 缺 exit_state / next_episode_first_action
    draft_text = "林晚掀开族谱夹层。这个印记到底是谁留下的？"  # 带钩子词，避免弱钩子噪音

    faithful = roundtable.review_episode(
        "project", 1, draft_text=draft_text, analysis=_roundtable_analysis(),
        plan_item=plan_item, faithful=True)
    gap = _finding(faithful, "contract.gap.goal")
    assert gap is not None
    assert gap["level"] == "WARN", faithful["findings"]
    assert _finding(faithful, "writer.missing_exit_state") is None
    assert _finding(faithful, "writer.missing_next_action") is None

    adapted = roundtable.review_episode(
        "project", 1, draft_text=draft_text, analysis=_roundtable_analysis(),
        plan_item=plan_item)
    gap = _finding(adapted, "contract.gap.goal")
    assert gap is not None and gap["level"] == "FAIL", adapted["findings"]
    assert _finding(adapted, "writer.missing_exit_state") is not None
    assert _finding(adapted, "writer.missing_next_action") is not None


def test_roundtable_faithful_keeps_hard_gates_and_machine_check_escalation():
    """忠实转写只降戏剧契约类检查：场次下限/空正文/机检错误等硬门照旧 FAIL。"""
    thin = dict(_roundtable_analysis(),
                scenes=[_roundtable_analysis()["scenes"][0]],
                diagnostics={"errors": ["第 1 场没有节拍"], "warnings": []})
    faithful = roundtable.review_episode(
        "project", 1, draft_text="林晚掀开族谱夹层。印记是谁留下的？",
        analysis=thin, plan_item={}, faithful=True)
    too_few = _finding(faithful, "production.too_few_scenes")
    assert too_few is not None and too_few["level"] == "FAIL", faithful["findings"]
    diag = _finding(faithful, "writer.diagnostic_error")
    assert diag is not None and diag["level"] == "FAIL", faithful["findings"]
    assert faithful["summary"]["fail"] > 0

    empty = roundtable.review_episode(
        "project", 1, draft_text="", analysis=_roundtable_analysis(),
        plan_item={}, faithful=True)
    blank = _finding(empty, "production.empty_draft")
    assert blank is not None and blank["level"] == "FAIL", empty["findings"]


def test_prompt_rules_script_staged_rules_faithful_branch():
    """剧本 user 规则：faithful 唯一纪律是逐段转写；契约兑现/情节点密度/台词下限不注入。"""
    faithful = prompt_rules.episode_script_staged_rules(
        plan_item={}, target_duration=90, mode=episode_plan.PLAN_MODE_FAITHFUL)
    assert "忠实转写模式 · 转写纪律" in faithful
    assert "逐字保留" in faithful
    for banned in ("六阶段契约", "情节点", "台词合计不少于", "集末钩子必须是具体行动"):
        assert banned not in faithful, banned

    adapted = prompt_rules.episode_script_staged_rules(plan_item={}, target_duration=90)
    assert "六阶段契约" in adapted
    assert "情节点" in adapted


def test_prompt_rules_script_clean_system_prompt_faithful_branch():
    """净稿 system：faithful 换成转写员角色、指令换成逐段转写。"""
    faithful = prompt_rules.episode_script_clean_system_prompt(
        90, mode=episode_plan.PLAN_MODE_FAITHFUL)
    adapted = prompt_rules.episode_script_clean_system_prompt(90)
    assert "剧本转写员" in faithful
    assert "逐段转写" in faithful
    assert '"title"' in faithful
    assert "总编剧" in adapted


def test_prompt_rules_script_draft_system_prompt_faithful_branch():
    """v2 整稿 system：faithful 返回结构逐键相同（下游零改动），写作指令换成转写纪律。"""
    faithful = prompt_rules.episode_script_draft_system_prompt(
        90, mode=episode_plan.PLAN_MODE_FAITHFUL)
    assert "转写纪律" in faithful
    assert "不改写原文对白" in faithful
    assert '"schema_version": 2' in faithful
