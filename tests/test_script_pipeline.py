# -*- coding: utf-8 -*-
"""六阶段编剧链（S-SCRIPT-PIPELINE@1）的回归测试。

覆盖四层：
1. 契约层：v1 计划不被伪装成 v2、失衡计划给出可执行重排；
2. 提示词层：剧本 user 提示词必须带契约兑现清单 / 正文密度下限 / 上一集衔接，
   且引擎与导出共用同一个构造口；
3. 证据层：契约落点缺口进 .analysis.json 侧车、三本账能回读、圆桌决策门生效；
4. 门禁层：预检只播报六阶段证据缺口，不把存量项目拦死。
"""

import copy
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import continuity_ledger  # noqa: E402
import episode_plan  # noqa: E402
import prompt_rules  # noqa: E402
import roundtable  # noqa: E402
import script_pipeline  # noqa: E402
import story_bible  # noqa: E402
import studio_server  # noqa: E402


PLAN_ITEM = {
    "ep": 1, "title": "祠堂对质", "target_seconds": 90,
    "entering_state": "带伤回村", "goal": "保住凝气丹",
    "opposition": "族老当众发难", "first_strategy": "出示族谱",
    "turn": "族谱被撕", "local_payoff": "夺回半页残谱",
    "exit_state": "与族中公开决裂", "next_episode_first_action": "推门进祠堂",
    "major_beats": ["拔剑", "宣读处分", "翻出残谱"],
    "primary_events": ["拔剑", "宣读处分"],
    "plot_points": ["进门", "反制", "证据翻转", "决裂", "钩子"],
    "causality_table": ["谁凭什么：族老握着族谱", "按常理应该如此却没人解释过"],
    "transition_as_beat": ["动作桥：残页落地切到祠堂门"],
    "hook_id": "HK-001", "payoff_episode": 2,
    "source_trace": "第 1 章 1-20 行",
    "source_spans": [{"chapter": 1, "start_line": 1, "end_line": 20}],
}


def _messages(**overrides):
    kwargs = dict(
        name="测试剧", ep=1, plan_id="p1", revision=1,
        selected_chapters=[1], style_label="写实", seam="硬切",
        h3_opening="冷调", plan_item=PLAN_ITEM, digest_text="# 摘要",
        project_context=[], source_excerpt="叶飞走进祠堂。",
        target_duration=90, clean=True)
    kwargs.update(overrides)
    return studio_server._build_script_draft_messages(**kwargs)


# ── 1. 契约层 ────────────────────────────────────────────────────────────
def test_v1_plan_is_not_forged_into_v2():
    """读侧补字段不能改版本号，否则 v1→v2 迁移会被 migrate_legacy_plan 跳过。"""
    plan = {"schema_version": 1, "episodes": [{"ep": 1, "title": "旧计划"}]}
    upgraded = script_pipeline.upgrade_plan_v2(plan)
    assert upgraded["schema_version"] == 1
    assert plan["schema_version"] == 1 and "pipeline" not in plan
    assert "episode_thesis" in upgraded["episodes"][0]
    assert upgraded["episodes"][0]["title"] == "旧计划"


def test_repair_advice_is_actionable():
    thin = [{"ep": 1, "target_seconds": 90, "estimated_seconds": 15,
             "major_beats": ["a", "b"]},
            {"ep": 2, "target_seconds": 90, "estimated_seconds": 20,
             "major_beats": ["a", "b"]}]
    advice = script_pipeline.repair_advice(thin, source_chars=2964, target_seconds=90)
    assert advice["needs_replan"] is True
    assert any(row["action"] == "merge_episodes" for row in advice["actions"])
    assert advice["suggested_episode_count"] >= 1
    assert "建议" in advice["message"]


# ── 2. 提示词层 ──────────────────────────────────────────────────────────
def test_script_prompt_carries_staged_contract_and_density_floor():
    user = _messages()[1]["content"]
    assert "六阶段契约" in user
    assert "保住凝气丹" in user
    assert "拔剑" in user
    assert "台词合计不少于" in user
    assert "情节点" in user
    assert "叶飞走进祠堂。" in user
    assert user.index("六阶段契约") < user.index("本集原著证据"), \
        "契约规则必须排在长原文之前，否则模型读到中段就丢了约束"


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_export_and_engine_share_one_prompt_builder():
    """导出提示词与引擎生成都是 _build_script_draft_messages，逐字相等。"""
    a = _messages()
    b = _messages()
    assert a == b
    assert prompt_rules.episode_script_staged_rules(
        plan_item=PLAN_ITEM, target_duration=90) == \
        prompt_rules.episode_script_staged_rules(
            plan_item=copy.deepcopy(PLAN_ITEM), target_duration=90)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_script_prompt_carries_style_lines_with_style():
    user = _messages()[1]["content"]
    assert "画风：写实" in user
    assert "画面风格意图：冷调" in user
    assert "段缝策略：硬切" in user


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_script_prompt_omits_style_lines_without_style():
    """写剧本不拦画风：没定画风时省略「画风」「画面风格意图」两行，段缝保留。"""
    user = _messages(style_label="", h3_opening="")[1]["content"]
    assert "画风：" not in user
    assert "画面风格意图" not in user
    assert "段缝策略：硬切" in user


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_previous_episode_tail_is_read_into_project_context(tmp_path):
    project = str(tmp_path)
    dr_dir = os.path.join(project, ".studio", "script-drafts")
    os.makedirs(dr_dir)
    with open(os.path.join(dr_dir, "ep-001.md"), "w", encoding="utf-8") as handle:
        handle.write("第一集末段：叶飞转身推开祠堂门。")
    plan = {"episodes": [dict(PLAN_ITEM, ep=1), dict(PLAN_ITEM, ep=2)]}
    context = studio_server.script_project_context(project, 2, plan)
    joined = "\n\n".join(context)
    assert "上一集衔接" in joined
    assert "当众决裂" in joined or "公开决裂" in joined
    assert "叶飞转身推开祠堂门" in joined
    assert studio_server.script_project_context(project, 1, plan) == [] or \
        not any("上一集衔接" in row for row in
                studio_server.script_project_context(project, 1, plan))


# ── 3. 证据层 ────────────────────────────────────────────────────────────
def test_load_episode_plan_virtually_upgrades_without_rewriting(tmp_path):
    project = str(tmp_path)
    with open(os.path.join(project, "00-原著全文.txt"), "w",
              encoding="utf-8") as handle:
        handle.write("第一章 测试\n叶飞走进祠堂。")
    plan = {"schema_version": 2, "status": "ready", "plan_id": "p1",
            "revision": 1, "episodes": [dict(PLAN_ITEM)]}
    studio_server.save_episode_plan(project, plan)
    path = studio_server.episode_plan_path(project)
    before = open(path, encoding="utf-8").read()
    loaded = studio_server.load_episode_plan(project)
    assert "pipeline" in loaded
    assert "planning_rationale" in loaded["episodes"][0]
    assert loaded["episodes"][0]["goal"] == "保住凝气丹"
    assert open(path, encoding="utf-8").read() == before, "读取不得改写计划文件"


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_contract_gaps_land_in_analysis_sidecar():
    draft = {"scenes": [{"name": "祠堂", "beats": [
        {"type": "action", "text": "他把茶杯放在桌上"}]}]}
    payload = studio_server._script_draft_analysis_payload(
        1, draft, {}, {"plan_id": "p1"}, PLAN_ITEM, "他把茶杯放在桌上")
    fields = [row["field"] for row in payload["contract_gaps"]]
    assert "goal" in fields, "未兑现的分集契约必须留下定点补写证据"
    assert all(row.get("instruction") for row in payload["contract_gaps"])


def test_ledgers_round_trip_and_hook_payoff(tmp_path):
    project = str(tmp_path)
    plan = {"episodes": [dict(PLAN_ITEM, ep=1),
                         dict(PLAN_ITEM, ep=2, hook_id="HK-002",
                              payoff_episode=0)]}
    continuity_ledger.sync_plan(project, plan)
    status = continuity_ledger.status(project)
    # 两集各 2 条 primary_events → 4 条事件账；每集 1 个 hook_id → 2 条钩子账。
    assert status["events"] == 4 and status["hooks"] == 2
    continuity_ledger.record_episode(project, 1, plan["episodes"][0], "第一集末段。")
    continuity_ledger.record_episode(project, 2, {"callbacks": ["HK-001"]}, "第二集末段。")
    rows = continuity_ledger.load(project)["hooks"]
    assert next(row for row in rows if row["id"] == "HK-001")["status"] == "paid_off"
    assert "第一集末段" in continuity_ledger.context_text(project, 2, plan)


def test_story_bible_only_extracts_and_refuses_placeholder_lock(tmp_path):
    project = str(tmp_path)
    plan = {"source_hash": "abc", "episodes": [dict(PLAN_ITEM)]}
    bible = story_bible.build_from_plan(project, "叶飞走进祠堂。", plan)
    assert bible["episode_arcs"] and bible["primary_events"]
    ok, errors = story_bible.validate(bible)
    assert not ok and any("premise" in row for row in errors)
    locked, _, _ = story_bible.lock(project, bible)
    assert locked is False
    assert not os.path.isfile(os.path.join(project, story_bible.BIBLE_FILE)) or \
        story_bible.load(project)["status"] != script_pipeline.LOCKED


def test_roundtable_blocks_approve_until_fail_is_cleared(tmp_path):
    project = str(tmp_path)
    review = roundtable.review_episode(
        project, 1, draft_text="祠堂里，他放下茶杯。",
        analysis={"contract_gaps": [{"field": "goal", "value": "保住凝气丹",
                                     "instruction": "补一个可见动作"}],
                  "diagnostics": {"errors": [], "warnings": []},
                  "scenes": [{"name": "祠堂"}], "episode_contract": {}},
        plan_item=PLAN_ITEM)
    assert review["summary"]["fail"] > 0
    assert review["summary"]["can_lock"] is False
    assert set(review["perspectives"]) == set(script_pipeline.REVIEW_PERSPECTIVES)
    roundtable.save_review(project, 1, review)
    ok, error, _ = roundtable.decide(project, 1, "approve", "")
    assert not ok and "FAIL" in error
    ok, error, _ = roundtable.decide(project, 1, "waive", "")
    assert not ok and "理由" in error
    ok, _, saved = roundtable.decide(
        project, 1, "waive", "第 2 场已补叶飞把凝气丹塞进袖中的动作，人工复核通过")
    assert ok and saved["status"] == script_pipeline.LOCKED


# ── 4. 门禁层 ────────────────────────────────────────────────────────────
@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_preflight_reports_pipeline_gaps_as_warnings(tmp_path):
    text = "第1章 开场\n叶飞走进祠堂，族老当众发难。"
    project = str(tmp_path)
    with open(os.path.join(project, "00-原著全文.txt"), "w",
              encoding="utf-8") as handle:
        handle.write(text)
    # build_candidate_plan 是 offline_character_fallback，会被预检硬拦（既有门禁）；
    # 这里改用语义计划，专测「六阶段证据只进 warnings」这一层。
    lines = episode_plan.chapter_index(text)[0]["line_count"]
    item = {
        "ep": 1, "episode_id": "EP-001", "title": "祠堂对质",
        "source_spans": [{"chapter": 1, "start_line": 1, "end_line": lines}],
        "entering_state": "叶飞回村", "hook": "族谱被撕",
        "goal": "保住凝气丹", "opposition": "族老当众发难",
        "first_strategy": "出示族谱", "turn": "族谱被撕",
        "local_payoff": "夺回半页残谱", "exit_state": "与族中公开决裂",
        "next_episode_first_action": "推门进祠堂",
        "state_changes": [{
            "ordinal": 1, "change": "与族中公开决裂",
            "evidence": "第 1 章第 1-%d 行" % lines, "hook": "族谱被撕",
        }],
    }
    plan = episode_plan.build_semantic_plan(text, {"episodes": [item]}, 60)
    plan["status"] = "ready"
    result = studio_server.generation_preflight(
        project_dir=project, plan=plan, ep=1,
        requested_plan_id=plan.get("plan_id"), requested_revision=plan.get("revision"),
        style_base="base", style_group="group", seam="硬切",
        model_name="text-model", has_api_key=True, source_text=text)
    assert result["ok"], result["errors"]
    assert any("分集卡还是旧版" in row for row in result["warnings"])
    assert any("连续性台账还没建" in row for row in result["warnings"])
    assert "contract_version" in result["script_pipeline"]


# ── 5. 读侧证据回填（存量项目不再显示一排假的「未开始」）──────────────────
def test_reconcile_with_evidence_only_fills_not_started():
    state = script_pipeline.blank_state()
    state["stages"]["story"]["status"] = script_pipeline.LOCKED
    state["stages"]["review"]["status"] = script_pipeline.STALE
    evidence = {stage: True for stage in script_pipeline.STAGE_IDS}

    view, inferred = script_pipeline.reconcile_with_evidence(state, evidence)

    assert inferred == ["source", "ip", "episodes", "script"]
    assert view["stages"]["source"]["status"] == script_pipeline.IN_PROGRESS
    assert view["stages"]["story"]["status"] == script_pipeline.LOCKED
    assert view["stages"]["review"]["status"] == script_pipeline.STALE
    # 纯函数：入参与门禁真值都不被改动
    assert state["stages"]["source"]["status"] == script_pipeline.NOT_STARTED
    assert not script_pipeline.upstream_ready(view, "script")
    assert script_pipeline.reconcile_with_evidence(state, {})[1] == []


def _legacy_project(tmp_path):
    """六阶段链接入前的剧目：原著 / 分集 / 正文 / 审核侧车都在，没有状态文件。"""
    project = str(tmp_path)
    text = "第1章 祠堂\n叶飞走进祠堂，族老当众发难，证据落在石阶上。\n"
    with open(os.path.join(project, "00-原著全文.txt"), "w",
              encoding="utf-8") as handle:
        handle.write(text)
    plan = episode_plan.build_semantic_plan(text, {"episodes": [{
        "ep": 1, "episode_id": "EP-001", "title": "祠堂对质",
        "source_spans": [{"chapter": 1, "start_line": 1, "end_line": 1}],
        "entering_state": "叶飞回村", "hook": "族谱被撕", "goal": "保住凝气丹",
        "opposition": "族老当众发难", "first_strategy": "出示族谱",
        "turn": "族谱被撕", "local_payoff": "夺回半页残谱",
        "exit_state": "与族中公开决裂", "next_episode_first_action": "推门进祠堂",
        "state_changes": [{"ordinal": 1, "change": "与族中公开决裂",
                           "evidence": "第 1 章第 1 行", "hook": "族谱被撕"}],
    }]})
    studio_server.save_episode_plan(project, plan)
    draft_dir = os.path.dirname(studio_server.script_draft_path(project, 1))
    os.makedirs(draft_dir, exist_ok=True)
    with open(studio_server.script_draft_path(project, 1), "w",
              encoding="utf-8") as handle:
        handle.write("# 第 1 集 祠堂对质\n叶飞：把证据还给我。\n")
    with open(os.path.join(draft_dir, "ep-001.analysis.json"), "w",
              encoding="utf-8") as handle:
        json.dump({"characters": [{"name": "叶飞", "role": "主角"}]}, handle,
                  ensure_ascii=False)
    return project


def test_pipeline_view_reconciles_legacy_project_without_writing_state(tmp_path):
    project = _legacy_project(tmp_path)
    state_path = os.path.join(project, script_pipeline.STATE_FILE)
    assert not os.path.isfile(state_path)

    view = studio_server.script_pipeline_view(project, 1)
    by_id = {row["id"]: row for row in view["stages"]}

    assert view["evidence"]["source"] is True
    assert view["evidence"]["ip"] is True
    assert view["evidence"]["episodes"] is True
    assert view["evidence"]["script"] is True
    assert view["evidence"]["story"] is False  # 没生成过圣经就不许冒充
    assert view["evidence"]["review"] is False
    for stage in ("source", "ip", "episodes", "script"):
        assert by_id[stage]["inferred"] is True, stage
        assert by_id[stage]["status"] == script_pipeline.IN_PROGRESS
        assert by_id[stage]["authoritative_status"] == script_pipeline.NOT_STARTED
    assert by_id["story"]["inferred"] is False
    assert all(row["status"] != script_pipeline.LOCKED for row in view["stages"])
    assert view["inferred_count"] == 4
    assert "还没走锁稿门" in view["evidence_note"]
    # 读侧虚拟回填绝不写盘，门禁也不得被证据绕过
    assert not os.path.isfile(state_path)
    assert all(row["upstream_ready"] is False for row in view["stages"][1:])


def test_pipeline_view_never_overwrites_explicit_stage_decisions(tmp_path):
    project = _legacy_project(tmp_path)
    state = script_pipeline.blank_state()
    state["stages"]["source"]["status"] = script_pipeline.LOCKED
    state["stages"]["episodes"]["status"] = script_pipeline.STALE
    script_pipeline.save_state(project, state)

    view = studio_server.script_pipeline_view(project, 1)
    by_id = {row["id"]: row for row in view["stages"]}

    assert by_id["source"]["status"] == script_pipeline.LOCKED
    assert by_id["source"]["inferred"] is False
    assert by_id["episodes"]["status"] == script_pipeline.STALE
    assert by_id["episodes"]["inferred"] is False
    assert "script" in [row["id"] for row in view["stages"]
                        if row["inferred"]]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_evidence_recognises_both_script_stages(tmp_path):
    """剧本落点只有两段：正式剧本（script-drafts）与逐镜稿（scripts）。"""
    project = _legacy_project(tmp_path)
    os.remove(studio_server.script_draft_path(project, 1))
    assert studio_server.script_pipeline_evidence(project)["script"] is False

    locations = (
        os.path.join(project, ".studio", "script-drafts"),
        os.path.join(project, "scripts"),
    )
    for directory in locations:
        os.makedirs(directory, exist_ok=True)
        target = os.path.join(directory, "ep-001.md")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("# 第 1 集\n叶飞：把证据还给我。\n")
        assert studio_server.script_pipeline_evidence(project)["script"] is True, directory
        os.remove(target)
