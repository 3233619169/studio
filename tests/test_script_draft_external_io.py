# -*- coding: utf-8 -*-
"""W30：剧本阶段「导出提示词 / 导入外部结果」的验收测试。

只调用 payload 级函数，不起端口、零网络：
- 导出：system + user 完整、字符数与原著原文口径一致；
- 导入：宽松解析 → 结构校验 → 落盘，来源标记可追溯；
- 反证：错一个字 / 缺一个 characters 键都必须逐条报错且不写文件；
- 引擎默认行为：source_map 近似还原仍开启（allow_quote_restore 默认 True）。
"""

import copy
import json
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import episode_plan  # noqa: E402
import external_result  # noqa: E402
import studio_server  # noqa: E402

SOURCE = "第一章 祠堂\n叶飞走进祠堂。对手挡住他。证据落在石阶上。\n"

GOOD_DRAFT = {
    "schema_version": 2,
    "title": "证据现身",
    "summary": "叶飞进入祠堂索回证据，对手阻拦，证据在争执中露出新的名字。",
    "episode_intent": {"promise": "证据现身", "protagonist_goal": "拿回证据",
                       "antagonist_pressure": "对手挡路", "turn": "证据露出名字",
                       "hook_question": "名字是谁的"},
    "source_map": [
        {"id": "S1", "quote": "叶飞走进祠堂", "location": "第1章/1", "role": "action"},
        {"id": "S2", "quote": "对手挡住他", "location": "第1章/2", "role": "action"},
        {"id": "S3", "quote": "证据落在石阶上", "location": "第1章/3", "role": "prop"},
    ],
    "characters": [
        {"name": "叶飞", "role": "主角", "goal": "拿回证据", "obstacle": "对手",
         "arc_state": "寻找→发现线索", "visual_anchor": "青衫", "voice_profile": "低沉",
         "source_refs": ["S1"]},
        {"name": "对手", "role": "对手", "goal": "扣住证据", "obstacle": "叶飞",
         "arc_state": "拦截→暴露", "visual_anchor": "黑袍", "voice_profile": "冷硬",
         "source_refs": ["S2"]},
    ],
    "adaptation_log": [{"source_refs": ["S1", "S2", "S3"], "operation": "retain",
                        "reason": "保留核心冲突"}],
    "relationship_deltas": [],
    "props_threads": [],
    "open_questions": [],
    "scenes": [{
        "name": "祠堂 · 日 · 内", "function": "引爆争夺", "objective": "拿回证据",
        "obstacle": "对手挡路", "tactic": "逼近后抢夺", "subtext": "双方都想确认对方底牌",
        "value_start": "证据无主", "value_end": "证据带出新名字", "visual_anchor": "石阶与证据",
        "source_refs": ["S1", "S2", "S3"],
        "beats": [
            {"type": "action", "text": "叶飞走进祠堂，停在石阶下。", "source_refs": ["S1"]},
            {"type": "dialogue", "speaker": "叶飞", "mark": "", "text": "把证据还给我。",
             "function": "施压", "source_refs": ["S1"]},
            {"type": "action", "text": "对手横跨一步挡住石阶，证据滑到地面。",
             "source_refs": ["S2", "S3"]},
        ],
    }],
    "hook": {"type": "信息缺口", "trigger": "证据上的名字露出一角",
             "question": "这个名字是谁的？", "source_refs": ["S3"]},
}


def _make_project(with_meta=True):
    project = tempfile.mkdtemp(prefix="script-external-", dir=ROOT)
    with open(os.path.join(project, "00-原著全文.txt"), "w", encoding="utf-8") as stream:
        stream.write(SOURCE)
    plan = episode_plan.build_semantic_plan(SOURCE, {"episodes": [{
        "ep": 1, "episode_id": "EP-001",
        "source_spans": [{"chapter": 1, "start_line": 1, "end_line": 2,
                          "source_refs": ["CH-001"]}],
        "title": "祠堂印记", "entering_state": "林晚进入祠堂",
        "hook": "族谱夹层露出印记", "goal": "查清印记来源",
        "opposition": "有人动过族谱", "first_strategy": "掀开族谱夹层",
        "turn": "发现陌生印记", "local_payoff": "确认有人来过",
        "exit_state": "线索指向二叔", "next_episode_first_action": "追查铜钥匙",
    }]})
    studio_server.save_episode_plan(project, plan)
    if with_meta:
        styles = studio_server.pipeline_spec.style_model()
        base = "3D CG"
        group = next(item["code"] for item in styles["groups"]
                     if item["card"] == styles["base_to_card"][base])
        with open(os.path.join(project, "drama_meta.json"), "w", encoding="utf-8") as stream:
            json.dump({"name": "验证剧目", "style_base": base,
                       "style_group": group, "seam_strategy": "硬切"},
                      stream, ensure_ascii=False)
    return project


@pytest.fixture
def project():
    path = _make_project()
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _externally_returned(draft):
    """模拟外部模型的常见回传：BOM + 围栏 + CRLF + 尾逗号 + 空行。"""
    body = json.dumps(draft, ensure_ascii=False, indent=2)
    body = body.rstrip()
    assert body.endswith("}")
    body = body[:-1] + ",\n}\n"
    return "\ufeff```json\r\n" + body.replace("\n", "\r\n") + "\r\n\r\n```\r\n"


def test_export_messages_contains_system_and_user(project):
    payload = studio_server.script_draft_export_payload(project, 1)
    assert payload["ok"] is True
    assert payload["stage"] == "script_draft"
    messages = payload["messages"]
    assert [message["role"] for message in messages] == ["system", "user"]
    assert messages[0]["content"].strip()
    assert "本集原著证据" in messages[1]["content"]
    assert "叶飞走进祠堂" in messages[1]["content"]
    assert payload["chars"]["total"] == sum(len(m["content"]) for m in messages)
    assert payload["chars"]["system"] == len(messages[0]["content"])
    assert payload["chars"]["user"] == len(messages[1]["content"])
    assert payload["source_chars"] > 0
    assert 0 < payload["source_included_chars"] <= payload["source_chars"]
    assert payload["source_truncated"] is False
    assert payload["selected_chapters"] == [1]
    assert "不含已有剧本" in payload["note"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_export_matches_builder_output(project):
    payload = studio_server.script_draft_export_payload(project, 1)
    context = studio_server._script_draft_context(project, 1)
    rebuilt = studio_server._build_script_draft_messages(
        name=context["name"], ep=context["ep"], plan_id=context["plan_id"],
        revision=context["revision"], selected_chapters=context["selected_chapters"],
        style_label=context["style_label"], seam=context["seam"],
        h3_opening=context["h3_opening"], plan_item=context["plan_item"],
        digest_text=context["digest_text"], project_context=context["project_context"],
        source_excerpt=context["source_excerpt"],
        target_duration=context["target_duration"])
    assert payload["messages"] == rebuilt


def test_import_normal_writes_review_draft_and_marker(project):
    raw = _externally_returned(GOOD_DRAFT)
    payload = studio_server.script_draft_import_payload(project, 1, raw)
    assert payload["ok"] is True, payload.get("issues")
    assert payload["stage"] == "script_draft"
    assert payload["marker"]["ledger"] == external_result.LEDGER_FILENAME
    assert payload["marker"]["sha256"] == external_result.input_sha256(raw)
    assert payload["meta"]["fences_removed"] == 2
    assert payload["meta"]["trailing_commas_removed"] >= 1

    draft_path = studio_server.script_draft_path(project, 1)
    assert os.path.isfile(draft_path)
    content = open(draft_path, encoding="utf-8").read()
    assert "把证据还给我" in content
    # 分镜阶段读的就是这个路径：文件存在且非空即可直读。
    assert content.strip()

    analysis_path = os.path.join(project, ".studio", "script-drafts", "ep-001.analysis.json")
    analysis = json.load(open(analysis_path, encoding="utf-8"))
    marker = analysis["_meta"]["imported_external"]
    assert marker["stage"] == "script_draft"
    assert marker["sha256_of_input"] == external_result.input_sha256(raw)
    assert analysis["draft_hash"] == payload["script_hash"]

    imports = external_result.read_imports(project)
    assert any(item.get("stage") == "script_draft" for item in imports)


def test_import_rejects_single_wrong_character(project):
    bad = copy.deepcopy(GOOD_DRAFT)
    bad["source_map"][1]["quote"] = "对手拦住他"
    payload = studio_server.script_draft_import_payload(
        project, 1, json.dumps(bad, ensure_ascii=False))
    assert payload["ok"] is False
    assert payload["_status"] == 422
    joined = "\n".join(payload["issues"])
    assert "S2" in joined
    assert "不在当前原文中" in joined
    assert not os.path.exists(studio_server.script_draft_path(project, 1))


def test_import_rejects_missing_character_key(project):
    bad = copy.deepcopy(GOOD_DRAFT)
    bad["characters"][0].pop("visual_anchor")
    payload = studio_server.script_draft_import_payload(
        project, 1, json.dumps(bad, ensure_ascii=False))
    assert payload["ok"] is False
    assert payload["_status"] == 422
    assert any("角色「叶飞」缺少 visual_anchor" in item for item in payload["issues"])
    assert not os.path.exists(studio_server.script_draft_path(project, 1))


def test_parse_error_reports_line_and_column(project):
    raw = '{\n  "title": "x",\n  "scenes": [}\n}'
    payload = studio_server.script_draft_import_payload(project, 1, raw)
    assert payload["ok"] is False
    assert payload["_status"] == 400
    position = payload["position"]
    assert position["line"] >= 3
    assert "第 %d 行" % position["line"] in position["error"]
    assert position["column"] >= 1


def test_engine_path_still_auto_restores_near_quote(project):
    near = copy.deepcopy(GOOD_DRAFT)
    near["source_map"][1]["quote"] = "对手挡住了他"
    strict_copy = copy.deepcopy(near)
    lenient = studio_server.script_draft_diagnostics(near, SOURCE)
    assert lenient["errors"] == []
    assert lenient["auto_fixed"] >= 1
    assert near["source_map"][1]["quote"] == "对手挡住他"
    strict = studio_server.script_draft_diagnostics(
        strict_copy, SOURCE, allow_quote_restore=False)
    assert any("S2" in item for item in strict["errors"])
