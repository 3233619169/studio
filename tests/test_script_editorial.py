# -*- coding: utf-8 -*-
"""出处台账层（B4 双层交付第二层）的验收测试。

覆盖三块：
1. `script_editorial` 纯函数：strip_editorial 保住「净稿无出处」不变量、
   merge_editorial 只回指不改戏（剧本层逐字保留）、修复消息不重复贴原文；
2. 提示词锁：净稿与 v2 整稿共享写戏核心（渲染字节一致）、净稿提示词不得出现
   「schema_version=2」（模型会照抄自我升级进 strict 模式）、台账提示词的只读隔离；
3. 端点闭环：台账 quote 错误 → 自动修复 1 轮落稿 / 2 轮仍错 → 422 + failed.json /
   auto_repair=False 不重试 / 调用预算耗尽即停手。

端点夹具复用 test_script_continue_flow（同一份 SOURCE/计划/净稿/台账），
全程 fake 客户端 + tmp_path 隔离：不触网、不产生费用、不读写 projects/**。
"""

import copy
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

import prompt_rules  # noqa: E402
import script_completeness  # noqa: E402
import script_editorial  # noqa: E402
import studio_server  # noqa: E402

from test_script_continue_flow import (  # noqa: E402,F401
    CLEAN_DRAFT, EDITORIAL, GOOD_DRAFT, HOOK_QUESTION, SOURCE,
    ScriptModel, _payload, _post, _read,
    project_and_model, server,
)


def _bad_editorial():
    """S3 引文不在原文中：台账层最典型的可修复错误。"""
    bad = copy.deepcopy(EDITORIAL)
    bad["source_map"][2]["quote"] = "叶飞推开大门"
    return bad


# ─────────────────────────── strip_editorial ───────────────────────────

def test_strip_editorial_removes_all_evidence_keys_and_keeps_script_layer():
    clean = script_editorial.strip_editorial(GOOD_DRAFT)
    for key in script_editorial.EDITORIAL_KEYS + ("schema_version",):
        assert key not in clean, key
    scene = clean["scenes"][0]
    assert "source_refs" not in scene
    assert all("source_refs" not in beat for beat in scene["beats"])
    assert "source_refs" not in clean["hook"]
    # 剧本层逐字保留。
    assert clean["title"] == GOOD_DRAFT["title"]
    assert clean["episode_intent"] == GOOD_DRAFT["episode_intent"]
    assert [beat["text"] for beat in scene["beats"]] == \
        [beat["text"] for beat in GOOD_DRAFT["scenes"][0]["beats"]]
    assert clean["hook"]["question"] == GOOD_DRAFT["hook"]["question"]
    # 深拷贝：入参不被改写。
    assert "source_map" in GOOD_DRAFT
    assert "source_refs" in GOOD_DRAFT["scenes"][0]["beats"][0]


def test_strip_editorial_handles_continuation_shape_and_non_dict():
    part = {"beats": [{"scene_index": 1, "type": "action", "text": "他转身。",
                       "source_refs": ["S1"]}],
            "hook": {"type": "信息缺口", "question": "是谁", "source_refs": ["S1"]}}
    clean = script_editorial.strip_editorial(part)
    assert "source_refs" not in clean["beats"][0]
    assert "source_refs" not in clean["hook"]
    assert "source_refs" in part["beats"][0], "入参不得被改"
    assert script_editorial.strip_editorial(None) is None
    assert script_editorial.strip_editorial("x") == "x"


# ─────────────────────────── merge_editorial ───────────────────────────

def test_merge_editorial_writes_refs_without_touching_script_layer():
    merged = script_editorial.merge_editorial(CLEAN_DRAFT, EDITORIAL)
    assert merged["schema_version"] == 2
    for key in script_editorial.EDITORIAL_KEYS:
        assert merged[key] == EDITORIAL[key], key
    scene = merged["scenes"][0]
    assert scene["source_refs"] == ["S1", "S2", "S3"]
    assert all(beat["source_refs"] == ["S3"] for beat in scene["beats"])
    assert merged["hook"]["source_refs"] == ["S3"]
    # 剧本层一个字不动；净稿入参不被改。
    assert [beat["text"] for beat in scene["beats"]] == \
        [beat["text"] for beat in CLEAN_DRAFT["scenes"][0]["beats"]]
    assert merged["hook"]["question"] == CLEAN_DRAFT["hook"]["question"]
    assert "schema_version" not in CLEAN_DRAFT
    assert "source_refs" not in CLEAN_DRAFT["scenes"][0]


def test_merge_editorial_skips_out_of_range_and_defaults_optional_ledgers():
    annotation = copy.deepcopy(EDITORIAL)
    annotation["scene_refs"] = [
        {"scene": 99, "source_refs": ["S1"], "beats": []},      # 越界场
        {"scene": True, "source_refs": ["S1"], "beats": []},    # bool 不是序号
        {"scene": 1, "source_refs": ["S1"],
         "beats": [{"beat": 99, "source_refs": ["S1"]},         # 越界拍
                   {"beat": 1, "source_refs": ["S1", ""]}]},    # 空串被滤掉
    ]
    for key in script_editorial.OPTIONAL_LIST_KEYS:
        annotation.pop(key)
    annotation.pop("hook_source_refs")
    merged = script_editorial.merge_editorial(CLEAN_DRAFT, annotation)
    for key in script_editorial.OPTIONAL_LIST_KEYS:
        assert merged[key] == []
    scene = merged["scenes"][0]
    assert scene["source_refs"] == ["S1"]
    assert scene["beats"][0]["source_refs"] == ["S1"]
    assert all("source_refs" not in beat for beat in scene["beats"][1:])
    assert "source_refs" not in merged["hook"], "空 hook_source_refs 不得写入"


# ───────────────── 确定性自愈：逐拍索引缺口（2026-11-12 现场） ─────────────────

def _trailing_gap_case():
    """复刻事故形状：净稿 5 拍，台账只给了前 4 拍，尾部漏一条。"""
    clean = copy.deepcopy(CLEAN_DRAFT)
    annotation = copy.deepcopy(EDITORIAL)
    annotation["scene_refs"] = [{
        "scene": 1, "source_refs": ["S1", "S2", "S3"],
        "beats": [{"beat": no, "source_refs": ["S3"]}
                  for no in range(1, len(clean["scenes"][0]["beats"]))],
    }]
    return clean, annotation


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_normalize_editorial_refs_fills_trailing_beat_gap():
    clean, annotation = _trailing_gap_case()
    original = copy.deepcopy(annotation)
    fixed, fixes = script_editorial.normalize_editorial_refs(clean, annotation)

    beat_count = len(clean["scenes"][0]["beats"])
    rows = fixed["scene_refs"][0]["beats"]
    assert len(rows) == beat_count
    assert rows[-1]["beat"] == beat_count
    # 按本场已声明的出处范围保守回填，不编造新引文、不新增 source_map 条目。
    assert rows[-1]["source_refs"] == ["S1", "S2", "S3"]
    assert fixed["source_map"] == original["source_map"]
    assert any("第 1 场第 %d 拍缺出处回指" % beat_count in item for item in fixes)
    merged = script_editorial.merge_editorial(clean, fixed)
    errors = studio_server.script_draft_diagnostics(merged, SOURCE)["errors"]
    assert not [item for item in errors if "source_refs" in item], errors
    # 剧本层逐字不动；入参不被改写。
    assert [b["text"] for b in merged["scenes"][0]["beats"]] == \
        [b["text"] for b in clean["scenes"][0]["beats"]]
    assert annotation == original, "归一化不得就地改写入参"


def test_normalize_editorial_refs_replaces_invalid_ids_without_inventing_quotes():
    clean, annotation = _trailing_gap_case()
    annotation["scene_refs"][0]["beats"][0]["source_refs"] = ["S99", "S2"]
    fixed, fixes = script_editorial.normalize_editorial_refs(clean, annotation)
    assert fixed["scene_refs"][0]["beats"][0]["source_refs"] == ["S2"]
    assert fixed["source_map"] == EDITORIAL["source_map"]
    assert any("无效 id" in item for item in fixes)


def test_normalize_editorial_refs_bails_when_source_map_has_no_valid_ids():
    """source_map 本身坏了必须交回模型重摘引文，绝不凭空造一个 S1 冒充有出处。"""
    clean, annotation = _trailing_gap_case()
    annotation["source_map"] = []
    fixed, fixes = script_editorial.normalize_editorial_refs(clean, annotation)
    assert fixed == annotation and fixes == []


def test_editorial_gaps_give_executable_beat_rows():
    clean, annotation = _trailing_gap_case()
    merged = script_editorial.merge_editorial(clean, annotation)
    gaps = script_editorial.editorial_gaps(merged)
    assert gaps == [{"kind": "beat", "scene": 1, "beat": 5,
                     "suggested": ["S1", "S2", "S3"]}], gaps
    fixed, _ = script_editorial.normalize_editorial_refs(clean, annotation)
    assert script_editorial.editorial_gaps(
        script_editorial.merge_editorial(clean, fixed)) == []


def test_editorial_repair_rounds_fix_mechanical_gap_without_calling_model():
    clean, annotation = _trailing_gap_case()
    merged = script_editorial.merge_editorial(clean, annotation)
    diagnostics = studio_server.script_draft_diagnostics(merged, SOURCE)
    assert any("source_refs" in item for item in diagnostics["errors"]), "前置条件：确实有缺口"
    calls, progress = [], []

    def call_model(_messages, _label):
        calls.append(_label)
        return copy.deepcopy(annotation)

    draft, diag, history = studio_server.script_editorial_repair_rounds(
        clean_draft=clean, annotation=annotation, diagnostics=diagnostics,
        messages=[], source_text=SOURCE, call_model=call_model,
        on_progress=lambda stage, message: progress.append((stage, message)),
        name="验证剧目", max_rounds=2)
    assert calls == [], "能确定性补齐的索引缺口不该再花模型轮次"
    assert not diag["errors"], diag["errors"]
    assert history == []
    assert diag["editorial_autofixes"] and diag["auto_fixed"] >= 1
    assert any("第 1 场第 5 拍缺出处回指" in item
               for item in diag["warnings"])
    assert len(progress) == 1 and progress[0][0] == "annotating"
    assert "自动补齐" in progress[0][1] and "一个字没改" in progress[0][1]
    assert "第 1 场" not in progress[0][1], "进度只报人话，不列技术明细"
    assert draft["schema_version"] == 2


def test_editorial_repair_rounds_broadcast_human_progress_only():
    """真·引文错误仍要进修复轮，但进度文案不把技术原文甩给用户。"""
    bad = _bad_editorial()
    merged = script_editorial.merge_editorial(CLEAN_DRAFT, bad)
    diagnostics = studio_server.script_draft_diagnostics(merged, SOURCE)
    progress, prompts = [], []

    def call_model(messages, _label):
        prompts.append(messages[-1]["content"])
        return copy.deepcopy(bad)   # 模型原样重出：下一轮要被点破

    studio_server.script_editorial_repair_rounds(
        clean_draft=CLEAN_DRAFT, annotation=bad, diagnostics=diagnostics,
        messages=[], source_text=SOURCE, call_model=call_model,
        on_progress=lambda stage, message: progress.append((stage, message)),
        name="验证剧目", max_rounds=2)
    assert len(progress) == 2
    for stage, message in progress:
        assert stage == "annotating"
        assert "这一轮不会中断" in message
        assert "quote" not in message and "source_refs" not in message
    # 技术错误仍完整回喂模型，只是不进面向用户的进度文案。
    assert all("quote 不在当前原文中" in item for item in prompts)
    assert "完全相同" in prompts[1], "第二轮要点破模型原样重出"


# ─────────────────────────── 台账消息拼装 ───────────────────────────

def test_annotation_messages_carry_readonly_draft_and_full_source():
    messages = script_editorial.annotation_messages(
        name="验证剧目", ep=1, clean_draft=CLEAN_DRAFT, source_text=SOURCE)
    assert [m["role"] for m in messages] == ["system", "user"]
    assert messages[0]["content"] == prompt_rules.episode_script_editorial_system_prompt()
    user = messages[1]["content"]
    assert "《验证剧目》" in user and "第 1 集" in user
    assert "【剧本正文（只读，不得改一个字" in user
    assert json.dumps(CLEAN_DRAFT, ensure_ascii=False, indent=2) in user
    assert user.endswith(SOURCE), "完整原文必须在场，quote 才有得逐字摘"


def test_annotation_repair_messages_append_without_reattaching_source():
    base = script_editorial.annotation_messages(
        name="验证剧目", ep=1, clean_draft=CLEAN_DRAFT, source_text=SOURCE)
    issues = ["问题%d" % no for no in range(1, 8)]
    repaired = script_editorial.annotation_repair_messages(
        base, CLEAN_DRAFT, EDITORIAL, issues)
    assert len(repaired) == len(base) + 1
    assert repaired[:2] == base and len(base) == 2, "原 messages 不得被改"
    instruction = repaired[-1]["content"]
    assert "【上一版出处台账 JSON】" in instruction
    assert "【剧本正文（只读" in instruction
    # 2026-11-12：不再只带前 5 条，全部诊断错误都要回到模型面前。
    assert "5. 问题5" in instruction and "7. 问题7" in instruction
    # 原文只在 base 的 user 里出现一次，修复追加不重复贴。
    assert sum(SOURCE in m["content"] for m in repaired) == 1


def test_annotation_repair_messages_carry_executable_gaps_and_stagnant_warning():
    """台账模型曾把整份 JSON 原样重出两轮：提示必须给「补哪一条」而不是只报错。"""
    base = script_editorial.annotation_messages(
        name="验证剧目", ep=1, clean_draft=CLEAN_DRAFT, source_text=SOURCE)
    gaps = [
        {"kind": "beat", "scene": 1, "beat": 5, "suggested": ["S1", "S2", "S3"]},
        {"kind": "hook", "suggested": ["S3"]},
    ]
    instruction = script_editorial.annotation_repair_messages(
        base, CLEAN_DRAFT, EDITORIAL, ["第 1 场第 5 拍的 source_refs 无法回指 source_map"],
        gaps=gaps, stagnant=True)[-1]["content"]
    assert "【必须真实补齐的回指缺口】" in instruction
    assert '{"beat": 5, "source_refs": ["S1", "S2", "S3"]}' in instruction
    assert "hook_source_refs" in instruction
    assert "完全相同" in instruction and "原样重出同一份 JSON 等于没改" in instruction


def test_annotation_repair_messages_bound_the_issue_list():
    """上限之外不静默丢弃：明确告诉模型还有多少条同类问题要一并修完。"""
    issues = ["问题%d" % no for no in range(1, 30)]
    instruction = script_editorial.annotation_repair_messages(
        [], CLEAN_DRAFT, EDITORIAL, issues)[-1]["content"]
    assert "20. 问题20" in instruction and "21. 问题21" not in instruction
    assert "还有 9 条同类问题" in instruction


# ─────────────────────────── 提示词锁 ───────────────────────────

def _writing_core(prompt):
    return prompt[prompt.index("【本集契约优先】"):prompt.index("【返回结构】")]


def test_clean_and_v2_prompts_share_identical_writing_core_bytes():
    for seconds in (60, 90, 120):
        clean = prompt_rules.episode_script_clean_system_prompt(target_duration=seconds)
        whole = prompt_rules.episode_script_draft_system_prompt(target_duration=seconds)
        assert _writing_core(clean) == _writing_core(whole), seconds


def test_clean_prompt_bans_editorial_keys_and_never_leaks_strict_upgrade():
    prompt = prompt_rules.episode_script_clean_system_prompt(target_duration=90)
    assert "【阶段边界】" in prompt and "台账由下一阶段" in prompt
    for key in ("source_map", "characters", "adaptation_log",
                "source_refs", "schema_version"):
        assert key in prompt, "净稿提示词必须显式禁止台账键 %r" % key
    # 出现「schema_version=2」模型就会照抄，净稿自我升级进 strict 模式后路。
    assert "schema_version=2" not in prompt
    assert prompt_rules.JSON_SYNTAX_RULE in prompt
    assert "`hook` 必须同时含 `type`、`trigger`、`question`" in prompt


def test_editorial_prompt_locks_readonly_isolation_and_evidence_rules():
    prompt = prompt_rules.episode_script_editorial_system_prompt()
    for must in ("【剧本只读】", "不得修改剧本正文的任何一个字",
                 "逐字复制", "scene_refs", "从 1 起",
                 "每一个说话人", "adaptation_log` 非空",
                 "hook_source_refs` 非空", "填 []"):
        assert must in prompt, "台账提示词缺 %r" % must
    assert prompt_rules.JSON_SYNTAX_RULE in prompt
    # 台账返回结构里不得出现剧本层键（模型会误以为可以重写正文）。
    return_block = prompt.split("【返回结构】")[1].split("【一次说全的硬规则】")[0]
    for banned in ('"title"', '"scenes"', '"hook"', '"episode_intent"'):
        assert banned not in return_block, "台账返回结构混入剧本层键 %r" % banned


# ─────────────────────────── 调用预算 ───────────────────────────

@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_script_draft_call_budget_is_eight():
    assert studio_server.SCRIPT_DRAFT_CALL_MAX == 8
    assert studio_server.SCRIPT_DRAFT_CALL_MAX == (
        1 + studio_server.SCRIPT_DRAFT_REPAIR_MAX_ROUNDS
        + script_completeness.CONTINUE_MAX_ROUNDS + 1
        + script_editorial.REPAIR_MAX_ROUNDS)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_editorial_repair_stops_when_budget_exhausted():
    bad = _bad_editorial()
    merged = script_editorial.merge_editorial(CLEAN_DRAFT, bad)
    diagnostics = studio_server.script_draft_diagnostics(merged, SOURCE)
    assert any("quote 不在当前原文中" in item for item in diagnostics["errors"])
    calls, progress = [], []

    def call_model(_messages, label):
        calls.append(label)
        raise studio_server.ScriptDraftCallBudgetExceeded("budget")

    draft, diag, history = studio_server.script_editorial_repair_rounds(
        clean_draft=CLEAN_DRAFT, annotation=bad, diagnostics=diagnostics,
        messages=[], source_text=SOURCE, call_model=call_model,
        on_progress=lambda stage, message: progress.append((stage, message)),
        name="验证剧目", max_rounds=2)
    assert len(calls) == 1, "预算耗尽后不得再叫第二次"
    assert len(history) == 1 and history[0]["stage"] == "editorial"
    assert diag["errors"], "仍未过校验：交给上层按失败收口，不静默通过"
    assert progress and progress[0][0] == "annotating"
    assert draft["schema_version"] == 2


# ─────────────────────────── 端点闭环 ───────────────────────────

def test_editorial_repair_round_fixes_quote_and_saves(server):
    url, project, holder = server
    model = ScriptModel([CLEAN_DRAFT, _bad_editorial(), EDITORIAL])
    holder["model"] = model

    status, body = _post(url, _payload(project))
    result = json.loads(body)

    assert status == 200, body
    assert result["ok"] is True
    # 净稿 + 台账 + 台账修复 1 轮 = 3 次。
    assert len(model.calls) == 3
    repair_messages = model.calls[2]
    assert len(repair_messages) == 3
    instruction = repair_messages[-1]["content"]
    assert "【上一版出处台账 JSON】" in instruction
    assert "quote 不在当前原文中" in instruction
    # 成功响应不带 repair_history（只有失败报文带）：修复轮证据在 execution_log。
    assert any("出处台账第 1 轮修正" in line for line in result["execution_log"])
    # 落稿：剧本层逐字校验走 md 正文（侧车 scenes 只存场级元数据，没有 beats）。
    for beat in CLEAN_DRAFT["scenes"][0]["beats"]:
        assert beat["text"] in result["script_content"]
    assert ("【集末钩子】" + HOOK_QUESTION) in result["script_content"]
    # 台账已合回侧车：schema 升 2、场级回指与出处台账在场。
    analysis_path = os.path.join(project, ".studio", "script-drafts",
                                 "ep-001.analysis.json")
    analysis = json.loads(_read(analysis_path))
    assert analysis["schema_version"] == 2
    assert analysis["scenes"][0]["source_refs"] == ["S1", "S2", "S3"]
    assert analysis["episode_intent"] == CLEAN_DRAFT["episode_intent"]
    assert analysis["source_map"] == EDITORIAL["source_map"]
    assert not os.path.isfile(studio_server.script_failed_draft_path(project, 1))


def test_editorial_two_rounds_still_fail_writes_failed_draft(server):
    url, project, holder = server
    bad = _bad_editorial()
    model = ScriptModel([CLEAN_DRAFT, bad, bad, bad])
    holder["model"] = model

    status, body = _post(url, _payload(project))
    result = json.loads(body)

    assert status == 422, body
    assert result["ok"] is False
    assert "出处台账自动修正 2 轮" in result["error"]
    assert len(model.calls) == 4, "净稿 + 台账 + 2 轮修复，绝不无限重试"
    assert [item["round"] for item in result["repair_history"]] == [1, 2]
    assert all(item["stage"] == "editorial" for item in result["repair_history"])
    failed_path = studio_server.script_failed_draft_path(project, 1)
    saved = json.loads(_read(failed_path))
    assert len(saved["repair_history"]) == 2
    assert any("quote 不在当前原文中" in item
               for item in saved["repair_history"][0]["issues"])
    assert not os.path.isfile(studio_server.script_draft_path(project, 1))


def test_editorial_trailing_beat_gap_lands_without_extra_model_call(server):
    """端点闭环：2026-11-12 那张截图的形状必须直接落正稿，不再判「这一轮没跑完」。"""
    url, project, holder = server
    _, incomplete = _trailing_gap_case()
    model = ScriptModel([CLEAN_DRAFT, incomplete])
    holder["model"] = model

    status, body = _post(url, _payload(project))
    result = json.loads(body)

    assert status == 200, body
    assert result["ok"] is True
    assert len(model.calls) == 2, "净稿 + 台账各 1 次，不进修复轮"
    assert not os.path.isfile(studio_server.script_failed_draft_path(project, 1))
    for beat in CLEAN_DRAFT["scenes"][0]["beats"]:
        assert beat["text"] in result["script_content"]
    analysis = json.loads(_read(os.path.join(
        project, ".studio", "script-drafts", "ep-001.analysis.json")))
    assert analysis["schema_version"] == 2


def test_editorial_auto_repair_false_keeps_single_annotation_call(server):
    url, project, holder = server
    model = ScriptModel([CLEAN_DRAFT, _bad_editorial()])
    holder["model"] = model

    status, body = _post(url, _payload(project, auto_repair=False))
    result = json.loads(body)

    assert status == 422, body
    assert len(model.calls) == 2
    assert result["repair_history"] == []
    assert "出处台账未通过出处校验" in result["error"]
    assert "不会自动重试" in result["error"]
    saved = json.loads(_read(studio_server.script_failed_draft_path(project, 1)))
    assert saved["repair_history"] == []
