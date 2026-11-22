# -*- coding: utf-8 -*-
"""W29 外部结果导入导出的契约测试。

覆盖：
1. 宽松解析：代码围栏、尾逗号、空行、逐行错误定位；
2. 资产清单导入：正确行进清单、坏行报「第几行缺什么」、其余条不受影响；
3. 资产提示词导入：按图号/名称逐条写回，坏一条只报一条；
4. 分集计划导入：只给 {schema_version, episodes} 能补齐并通过校验；
   缺 source_spans 必须报错，不能被静默补；
5. 来源标记：资产写台账、分集写 `_meta.imported_external`。

全程临时目录，零网络。
"""

import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import asset_extract  # noqa: E402
import asset_list  # noqa: E402
import asset_prompt  # noqa: E402
import episode_plan  # noqa: E402
import external_result  # noqa: E402
import studio_server  # noqa: E402
import pytest


SOURCE = ("第一章 祠堂\n林晚在祠堂发现族谱夹层里的印记。\n\n"
          "第二章 门后\n林晚在门后发现一枚铜钥匙。\n")


def _episode(no, chapter, start, end, title):
    return {
        "ep": no, "episode_id": "EP-%03d" % no,
        "source_spans": [{"chapter": chapter, "start_line": start, "end_line": end,
                          "source_refs": ["CH-%03d" % chapter]}],
        "title": title, "entering_state": "林晚进入祠堂",
        "hook": "族谱夹层露出印记", "goal": "查清印记来源",
        "opposition": "有人动过族谱", "first_strategy": "掀开族谱夹层",
        "turn": "发现陌生印记", "local_payoff": "确认有人来过",
        "exit_state": "线索指向二叔", "next_episode_first_action": "追查铜钥匙",
        # 先列后拆：一集对应一处不可逆状态变化（导入的计划也必须自带依据）。
        "state_changes": [{
            "ordinal": no, "change": "线索指向二叔",
            "evidence": "第 %d 章第 %d-%d 行" % (chapter, start, end),
            "hook": "族谱夹层露出印记",
        }],
    }


def _make_project(tmp_path):
    project = tmp_path / "drama"
    (project / "assets").mkdir(parents=True)
    return str(project)


# ─────────────── 宽松解析 ───────────────
def test_jsonl_tolerates_fence_trailing_comma_and_blank_line():
    raw = "\n".join([
        "```json",
        '{"kind":"character","name":"沈青","role_tag":"女主",}',
        "",
        '{"kind":"scene","name":"民政局门口","lighting":"夜"}',
        "```",
    ])
    parsed = external_result.parse_jsonl_loose(raw)
    assert len(parsed["rows"]) == 2
    assert parsed["errors"] == []
    assert parsed["meta"]["fences_removed"] == 2
    assert parsed["meta"]["trailing_commas_removed"] == 1
    assert parsed["meta"]["blank_lines"] == 1
    assert [row["_line"] for row in parsed["rows"]] == [2, 4]


def test_jsonl_syntax_error_reports_line_column_and_snippet():
    raw = "\n".join([
        '{"kind":"character","name":"沈青"}',
        '{"kind":"scene","name":"祠堂"}',
        '{"kind":"character","name":}',
    ])
    parsed = external_result.parse_jsonl_loose(raw)
    assert len(parsed["rows"]) == 2
    assert len(parsed["errors"]) == 1
    error = parsed["errors"][0]
    assert error["line"] == 3
    assert error["error"].startswith("第 3 行第 ")
    assert "name" in error["snippet"]


def test_group_asset_rows_reports_missing_name_and_bad_kind():
    raw = "\n".join([
        '{"kind":"character","name":"沈青"}',
        '{"kind":"character","role_tag":"女主"}',
        '{"kind":"person","name":"路人"}',
    ])
    parsed = external_result.parse_jsonl_loose(raw)
    grouped, errors = external_result.group_asset_rows(parsed["rows"])
    assert [item["name"] for item in grouped["characters"]] == ["沈青"]
    assert len(errors) == 2
    assert errors[0]["error"] == "第 2 行：缺少 name"
    assert "kind 必须是 character/scene/prop 之一" in errors[1]["error"]


def test_structured_asset_object_is_flattened():
    raw = """```json
{"characters":[{"name":"沈青","role_tag":"女主"}],
 "scenes":[{"name":"祠堂","lighting":"烛火"}],
 "props":[],}
```"""
    parsed = external_result.parse_asset_rows(raw)
    assert parsed["meta"]["format"] == "object"
    assert [row["_where"] for row in parsed["rows"]] == [
        "characters 第 1 条", "scenes 第 1 条"]
    grouped, errors = external_result.group_asset_rows(parsed["rows"])
    assert errors == []
    assert len(grouped["characters"]) == 1
    assert len(grouped["scenes"]) == 1


def test_json_object_error_position():
    raw = '{"schema_version": 2,\n "episodes": [\n  {"ep": 1,,}\n ]}'
    parsed = external_result.parse_json_object_loose(raw)
    assert parsed["value"] is None
    assert parsed["error"]["line"] == 3
    assert parsed["error"]["error"].startswith("第 3 行第 ")
    assert "ep" in parsed["error"]["snippet"]


# ─────────────── 资产清单导入 ───────────────
def test_import_asset_list_keeps_good_rows_and_reports_bad_line(tmp_path):
    project = _make_project(tmp_path)
    raw = "\n".join([
        "```json",
        '{"kind":"character","name":"沈青","role_tag":"女主","appearance":"月白长裙",}',
        "",
        '{"kind":"character","role_tag":"缺少名字"},',
        '{"kind":"scene","name":"民政局门口","lighting":"夜","mood":"冷"}',
        "```",
    ])
    payload = studio_server.asset_import_payload(project, 1, "list", raw)

    assert payload["ok"] is True, payload
    assert any("第 4 行：缺少 name" == item for item in payload["issues"]), payload["issues"]
    assert payload["meta"]["trailing_commas_removed"] == 2, payload["meta"]
    assert payload["meta"]["blank_lines"] == 1, payload["meta"]

    saved = asset_list.load_list(project)
    names = {item["name"] for item in saved["items"]}
    assert names == {"沈青", "民政局门口"}

    wiring = open(os.path.join(project, asset_list.WIRING_FILENAME),
                  encoding="utf-8").read()
    assert "沈青" in wiring and "民政局门口" in wiring

    ledger = external_result.read_imports(project)
    assert ledger and ledger[-1]["stage"] == "asset_list"
    assert ledger[-1]["sha256"] == hashlib.sha256(raw.encode("utf-8")).hexdigest()


def test_import_asset_list_writes_source_marker(tmp_path):
    project = _make_project(tmp_path)
    raw = '{"kind":"character","name":"沈青"}'
    parsed = external_result.parse_asset_rows(raw)
    grouped, _ = external_result.group_asset_rows(parsed["rows"])
    merged = asset_extract.merge_candidates({}, grouped)
    data, _ = asset_list.merge_extracted(asset_list.load_list(project), 1, merged)
    asset_list.save_list(project, data)
    record = external_result.record_import(project, "asset_list", raw, {"ep": 1})

    assert os.path.isfile(external_result.ledger_path(project))
    assert record["sha256"] == hashlib.sha256(raw.encode("utf-8")).hexdigest()
    assert external_result.read_imports(project)[-1]["summary"]["ep"] == 1


# ─────────────── 资产提示词导入 ───────────────
def test_import_prompt_rows_matches_code_and_name_and_isolates_failures(tmp_path, monkeypatch):
    project = _make_project(tmp_path)
    data = {"items": [
        {"code": "CHR-001", "kind": "character", "name": "沈青"},
        {"code": "SCN-001", "kind": "scene", "name": "祠堂"},
    ]}
    calls = []

    def fake_write_one(_project, target, row):
        calls.append(target["code"])
        if target["code"] == "SCN-001":
            return False, "缺少 lighting"
        return True, ""

    monkeypatch.setattr(asset_prompt, "_write_one", fake_write_one)
    rows = [
        {"code": "CHR-001", "_line": 2, "role_tag": "女主"},
        {"code": "SCN-999", "_line": 3, "lighting": "夜"},
        {"name": "祠堂", "_line": 4, "lighting": "夜"},
    ]
    counts, issues = asset_prompt.import_rows(project, 1, data, rows)

    assert counts == {"ok": 1, "failed": 2}
    assert calls == ["CHR-001", "SCN-001"]
    assert issues[0] == "第 3 行：清单里没有这个资产（code=SCN-999）"
    assert issues[1] == "第 4 行（SCN-001）：缺少 lighting"


# ─────────────── 分集计划导入 ───────────────
def test_external_plan_only_schema_and_episodes_passes_validation(tmp_path):
    project = _make_project(tmp_path)
    payload = {"schema_version": 2, "episodes": [
        _episode(1, 1, 1, 2, "祠堂印记"),
        _episode(2, 2, 1, 2, "门后铜钥匙"),
    ]}
    normalized = studio_server._normalize_imported_plan(project, payload, SOURCE)
    validation = episode_plan.validate_plan(normalized, SOURCE)

    assert normalized["plan_id"]
    assert normalized["source_hash"] == episode_plan.source_hash(SOURCE)
    assert normalized["source_index"]
    assert normalized["status"] == "ready"
    assert validation["errors"] == []

    expected = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    marker = normalized["_meta"]["imported_external"]
    assert marker["stage"] == "episode_plan"
    assert marker["sha256_of_input"] == expected
    assert marker["episode_count"] == 2


def test_external_plan_missing_source_spans_is_not_silently_filled(tmp_path):
    project = _make_project(tmp_path)
    broken = _episode(2, 2, 1, 2, "门后铜钥匙")
    broken.pop("source_spans")
    payload = {"schema_version": 2, "episodes": [
        _episode(1, 1, 1, 2, "祠堂印记"),
        broken,
    ]}
    normalized = studio_server._normalize_imported_plan(project, payload, SOURCE)
    validation = episode_plan.validate_plan(normalized, SOURCE)

    assert validation["errors"], "缺 source_spans 必须报错"
    assert any("缺少 source_spans" in item for item in validation["errors"])


# ─────────────── 分集导出文案 ───────────────
@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_plan_batch_messages_have_system_and_user():
    batches = episode_plan.planning_batches(SOURCE)
    messages = studio_server._build_plan_batch_messages(
        batches[0], {1, 2}, 1, len(batches), 1, "")
    assert [message["role"] for message in messages] == ["system", "user"]
    assert "EP-001" in messages[1]["content"]
    assert "CH-001" in messages[1]["content"]
