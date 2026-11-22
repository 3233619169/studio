# -*- coding: utf-8 -*-
"""按人工意见精修（上游阶段④F，去掉圆桌前置）的验收测试。

覆盖三块：
1. `script_refine` 纯函数：意见按行拆分（顺序即优先级、空行丢掉）、消息拼装的
   阅读顺序与权威顺序（用户意见排最后）、意见原文逐字进提示词；
2. 准入门：没有意见 / 意见过长 → 400 且不发起任何模型调用；
3. 端点闭环：一次意见只出一个正式版本、revision_notes 落精修日志而不泄漏进正稿、
   成功后作废旧审核标记与下游、失败保留旧剧本且不写失败稿槽。

端点夹具复用 test_script_continue_flow（同一份 SOURCE/计划/净稿/台账），
全程 fake 客户端 + tmp_path 隔离：不触网、不产生费用、不读写 projects/**。
"""

import copy
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

import prompt_rules  # noqa: E402
import script_refine  # noqa: E402
import studio_server  # noqa: E402

from test_script_continue_flow import (  # noqa: E402,F401
    CLEAN_DRAFT, EDITORIAL, SOURCE,
    ScriptModel, _payload, _post, _read,
    project_and_model, server as _base_server,
)

NOTES = "第 2 场对手扣证据的动机没立住，补一句他自己的利益\n集尾钩子换成下一集第一个动作"


@pytest.fixture
def server(_base_server, monkeypatch):
    """记下每次构造客户端的参数：读超时这类「只在真实调用时才炸」的口径要靠它断言。"""
    url, project, holder = _base_server
    holder["client_kwargs"] = []

    class _ProbeClient:
        def __new__(cls, *args, **kwargs):
            holder["client_kwargs"].append(kwargs)
            return holder["model"]

    monkeypatch.setattr(studio_server, "SiliconFlowClient", _ProbeClient)
    return url, project, holder


def _post_json(url, path, payload):
    request = urllib.request.Request(
        url + path, json.dumps(payload).encode("utf-8"),
        {"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8")


def _get_json(url, path, **params):
    query = urllib.parse.urlencode(params)
    with urllib.request.urlopen(url + path + "?" + query, timeout=20) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def _seed_draft(url, project, holder):
    holder["model"] = ScriptModel([CLEAN_DRAFT, EDITORIAL])
    status, body = _post(url, _payload(project))
    assert status == 200, body
    return studio_server.current_script_draft_hash(project, 1)


def _refined_draft():
    refined = copy.deepcopy(CLEAN_DRAFT)
    refined["revision_notes"] = ["已改：对手补了一句扣证据的利益",
                                 "没改：原文没有新身份，改成用族谱印记逼问"]
    refined["scenes"][0]["beats"][1]["text"] = "把证据还给我，现在就要。"
    return refined


# ─────────────────────────── 纯函数 ───────────────────────────

def test_split_notes_keeps_order_and_drops_blank_lines():
    assert script_refine.split_notes("第一条\n\n  第二条  \n") == ["第一条", "第二条"]
    assert script_refine.split_notes("   \n") == []
    assert script_refine.split_notes(None) == []


def test_refine_messages_carry_authority_order_and_user_notes():
    messages = script_refine.refine_messages(
        name="验证剧目", ep=1, script_text="当前剧本正文标记",
        analysis={"source_map": []}, notes=NOTES,
        plan_item={"ep": 1, "title": "证据现身"}, source_text=SOURCE,
        target_duration=90)
    assert messages[0]["content"] == prompt_rules.script_refine_system_prompt(90)
    user = messages[1]["content"]
    assert "原小说事实 > 锁定IP与人物表 > 锁定故事圣经 > 锁定分集规划 > 当前剧本 > 用户意见" in user
    assert "revision_notes" in user
    assert "【用户修改意见" in user
    # 意见逐字进提示词，并按行编号：revision_notes 要能逐条回话。
    assert "1. 第 2 场对手扣证据的动机没立住，补一句他自己的利益" in user
    assert "2. 集尾钩子换成下一集第一个动作" in user
    assert "当前剧本正文标记" in user and SOURCE in user
    assert "未被意见点名的场次与台词逐字保留" in user


# ─────────────────────────── 准入门 ───────────────────────────

@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_refine_without_notes_returns_400(server):
    url, project, holder = server
    _seed_draft(url, project, holder)
    holder["model"] = ScriptModel([CLEAN_DRAFT, EDITORIAL])
    for payload in ({"project": project, "ep": 1},
                    {"project": project, "ep": 1, "notes": "   \n "}):
        status, body = _post_json(url, "/api/script/refine", payload)
        assert status == 400, body
        assert "修改意见" in json.loads(body)["error"]
    assert holder["model"].calls == [], "没有意见不该发起模型调用"


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_refine_rejects_overlong_notes(server):
    url, project, holder = server
    _seed_draft(url, project, holder)
    holder["model"] = ScriptModel([CLEAN_DRAFT, EDITORIAL])
    status, body = _post_json(url, "/api/script/refine", {
        "project": project, "ep": 1,
        "notes": "改" * (script_refine.NOTES_MAX_CHARS + 1)})
    assert status == 400, body
    assert str(script_refine.NOTES_MAX_CHARS) in json.loads(body)["error"]
    assert holder["model"].calls == []


# ─────────────────────────── 端点闭环 ───────────────────────────

def test_refine_rewrites_one_version_and_logs_user_notes(server):
    url, project, holder = server
    old_hash = _seed_draft(url, project, holder)


    refined = _refined_draft()
    holder["model"] = ScriptModel([refined, EDITORIAL])
    status, body = _post_json(url, "/api/script/refine", {
        "project": project, "ep": 1, "notes": NOTES})
    result = json.loads(body)

    assert status == 200, body
    assert result["ok"] is True and result["stage"] == "script_draft"
    assert result["revision_notes"] == refined["revision_notes"]
    assert result["refine_round"] == 1
    assert result["draft_hash"] != old_hash
    assert "把证据还给我，现在就要。" in result["script_content"]
    # revision_notes 只进精修日志，不泄漏进正稿与分析侧车。
    assert "revision_notes" not in result["script_content"]
    analysis = json.loads(_read(os.path.join(
        project, ".studio", "script-drafts", "ep-001.analysis.json")))
    assert "revision_notes" not in analysis
    # 精修链路与写剧本同构：精修净稿 + 出处台账各一次（无修复无续写）。
    assert len(holder["model"].calls) == 2
    refine_user = holder["model"].calls[0][1]["content"]
    assert "【用户修改意见" in refine_user and "集尾钩子换成下一集第一个动作" in refine_user
    # 精修是非流式深读任务：客户端读超时必须放宽到看门狗口径（默认 120 秒会必然超时）。
    assert holder["client_kwargs"][-1].get("timeout") == studio_server.REFINE_TIMEOUT_SECONDS
    assert holder["client_kwargs"][0].get("timeout") != studio_server.REFINE_TIMEOUT_SECONDS
    # 日志：refinements 追加一条，带上用户意见原文与两个哈希。
    log = studio_server.load_script_refine_log(project, 1)
    assert len(log["refinements"]) == 1
    entry = log["refinements"][0]
    assert entry["refine_round"] == 1
    assert entry["notes"] == script_refine.split_notes(NOTES)
    assert entry["old_draft_hash"] == old_hash
    assert entry["new_draft_hash"] == result["draft_hash"]
    assert entry["revision_notes"] == refined["revision_notes"]
    assert entry["formal_revision_count"] == 1
    # 刚出的新稿就是当前正稿：记录不算失效；剧本再被改动后这条记录才失效。
    status, view = _get_json(url, "/api/script/refine-log", project=project, ep=1)
    assert status == 200 and view["stale"] is False
    assert view["latest"]["notes"] == script_refine.split_notes(NOTES)
    with open(studio_server.script_draft_path(project, 1), "a", encoding="utf-8") as stream:
        stream.write("\n")
    status, view = _get_json(url, "/api/script/refine-log", project=project, ep=1)
    assert status == 200 and view["stale"] is True
    state = json.loads(_read(os.path.join(project, ".studio_workspace_state.json")))
    assert state["status"] == "script_draft"
    assert not os.path.isfile(studio_server.script_failed_draft_path(project, 1))


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_refine_failure_keeps_old_script(server):
    url, project, holder = server
    old_hash = _seed_draft(url, project, holder)
    old_text = _read(studio_server.script_draft_path(project, 1))

    holder["model"] = ScriptModel([{"scenes": []}])
    status, body = _post_json(url, "/api/script/refine", {
        "project": project, "ep": 1, "notes": NOTES,
        "auto_repair": False, "auto_continue": False})
    result = json.loads(body)

    assert status == 422, body
    assert result["ok"] is False and "原剧本保持不变" in result["error"]
    assert _read(studio_server.script_draft_path(project, 1)) == old_text
    assert studio_server.current_script_draft_hash(project, 1) == old_hash
    assert not os.path.isfile(studio_server.script_failed_draft_path(project, 1))
    log = studio_server.load_script_refine_log(project, 1)
    assert log["refinements"] == []
    state = json.loads(_read(os.path.join(project, ".studio_workspace_state.json")))
    assert state["status"] == "script_draft"
    # 失败不动下游：用户可以改意见再来一次。
    status, view = _get_json(url, "/api/script/refine-log", project=project, ep=1)
    assert status == 200 and view["latest"] is None and view["stale"] is False


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_refine_without_draft_returns_404(server):
    url, project, holder = server
    holder["model"] = ScriptModel([CLEAN_DRAFT, EDITORIAL])
    status, body = _post_json(url, "/api/script/refine", {
        "project": project, "ep": 1, "notes": NOTES})
    assert status == 404, body
    assert holder["model"].calls == []


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_roundtable_endpoints_are_gone(server):
    """圆桌审核已删除：端点不再是评审入口，也不该留下半截实现。"""
    url, project, holder = server
    _seed_draft(url, project, holder)
    status, body = _post_json(url, "/api/script/roundtable", {"project": project, "ep": 1})
    assert status == 404, body
    status, body = _post_json(url, "/api/script/decision", {
        "project": project, "ep": 1, "action": "REFINE_OR_REWRITE"})
    assert status == 404, body
    assert not hasattr(studio_server, "load_script_roundtable")
