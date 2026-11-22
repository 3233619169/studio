#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_stage_schema_script_draft.py — 写剧本阶段的严格 json_schema 生成时约束。

覆盖契约 C-SCRIPT-DRAFT-STAGE-SCHEMA@1（B4 双层交付后共三个 stage）：
1. stage 登记表：script_draft（净稿）/ script_continue（续写片段）/
   script_editorial（出处台账）都已注册；mark 枚举与 `drama_format.LIP_MARKER`
   同源、tone 上限与 `check_script.TONE_ANN_MAX_CHARS` 同源（单一真源，不手抄字面量）；
2. strict 形状：required 全覆盖、additionalProperties=false（顶层/场景/节拍/钩子），
   且不出现 minItems/maxItems（schema 只锁封闭集与长度，不约束创作自由度）；
   净稿 schema 不得携带任何台账键（schema_version/source_map/characters/…），
   否则模型会把输出预算花在台账上——这正是 B4 要治的「剧本缩水」根因；
3. 非流式 `chat_structured` 的按 stage 取用与降级（与流式同款）：payload 里
   json_schema 生效、无 stage 时 json_object、端点拒绝（400/422）时降级重试一次并
   记住端点能力、总开关 NOVEL2DRAMA_JSON_SCHEMA 关闭时整体回退。

全部本地构造：monkeypatch 掉 chat_completion，不发起任何真实网络请求、不调用付费模型。
"""

import io
import os
import sys
import urllib.error

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_SCRIPTS = os.path.join(_ROOT, "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import pytest  # noqa: E402

import check_script  # noqa: E402
import drama_format  # noqa: E402
import siliconflow_client  # noqa: E402
import studio_server  # noqa: E402


def _drop_flags(value):
    """只保留业务键：客户端会注入 `_finish_reason` / `_truncated` / `_json_repaired`
    三个下划线诊断键（契约 C-SCRIPT-FINISH@1），三键本身由各用例单独成对断言。"""
    return {key: item for key, item in value.items() if not key.startswith("_")}


# ───────────────────────── schema 内容：单一真源 ─────────────────────────

def _top_schema():
    return studio_server.SCRIPT_DRAFT_SCHEMA


def _scene_schema():
    return _top_schema()["properties"]["scenes"]["items"]


def _beat_schema():
    return _scene_schema()["properties"]["beats"]["items"]


def test_stage_schema_is_registered():
    record = siliconflow_client.stage_schema("script_draft")
    assert record, "script_draft 阶段必须登记严格 schema"
    assert record.get("name") == "script_draft"
    assert record.get("schema") is _top_schema()


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_mark_enum_is_empty_string_plus_lip_marker_words():
    enum = _beat_schema()["properties"]["mark"]["enum"]
    assert enum == [""] + [word for word, _state in drama_format.LIP_MARKER]
    assert len(enum) == 9, "8 个口型注词 + 空串"


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_tone_max_length_is_tone_ann_max_chars():
    assert _beat_schema()["properties"]["tone"]["maxLength"] == check_script.TONE_ANN_MAX_CHARS
    assert _beat_schema()["properties"]["tone"]["maxLength"] == 12


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_beat_type_is_closed_enum_and_beat_is_fully_required():
    beat = _beat_schema()
    assert beat["properties"]["type"]["enum"] == ["action", "dialogue"]
    assert beat["required"] == list(beat["properties"]), "strict 模式要求节拍全字段 required"
    assert beat["additionalProperties"] is False


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_scene_hook_and_top_level_are_strict():
    top = _top_schema()
    assert top["required"] == list(top["properties"])
    assert top["additionalProperties"] is False
    scene = _scene_schema()
    assert scene["required"] == list(scene["properties"])
    assert scene["additionalProperties"] is False
    hook = top["properties"]["hook"]
    assert hook["required"] == ["type", "trigger", "question"]
    assert hook["additionalProperties"] is False


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_top_level_properties_match_draft_contract():
    assert set(_top_schema()["properties"]) == {
        "title", "summary", "episode_intent", "scenes", "hook",
    }
    intent = _top_schema()["properties"]["episode_intent"]
    assert intent["required"] == ["promise", "protagonist_goal",
                                  "antagonist_pressure", "turn", "hook_question"]
    assert intent["additionalProperties"] is False


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_clean_schema_carries_no_editorial_keys():
    """净稿 schema 里出现台账键 = 输出预算又被台账吃掉（B4 根因回潮）。"""
    text = repr(_top_schema())
    for banned in ("schema_version", "source_map", "characters", "adaptation_log",
                   "relationship_deltas", "props_threads", "open_questions",
                   "source_refs", "scene_refs", "hook_source_refs"):
        assert banned not in text, "净稿 schema 混入台账键 %r" % banned


# ───────────────────────── 续写 / 台账 stage 登记 ─────────────────────────

def test_continue_stage_schema_is_registered_and_shaped():
    record = siliconflow_client.stage_schema("script_continue")
    assert record, "script_continue 阶段必须登记严格 schema"
    assert record.get("name") == "script_continue"
    schema = record.get("schema")
    assert schema is studio_server.SCRIPT_CONTINUE_SCHEMA
    assert schema["required"] == ["beats", "hook"]
    assert schema["additionalProperties"] is False
    beat = schema["properties"]["beats"]["items"]
    assert beat["required"] == ["scene_index"] + list(
        studio_server._SCRIPT_DRAFT_BEAT_PROPERTIES) + ["source_refs"]
    assert beat["additionalProperties"] is False
    hook = schema["properties"]["hook"]
    assert hook["required"] == ["type", "question", "source_refs"]
    assert hook["additionalProperties"] is False


def test_editorial_stage_schema_is_registered_and_shaped():
    record = siliconflow_client.stage_schema("script_editorial")
    assert record, "script_editorial 阶段必须登记严格 schema"
    assert record.get("name") == "script_editorial"
    schema = record.get("schema")
    assert schema is studio_server.SCRIPT_EDITORIAL_SCHEMA
    assert set(schema["properties"]) == {
        "source_map", "characters", "adaptation_log", "relationship_deltas",
        "props_threads", "open_questions", "scene_refs", "hook_source_refs",
    }
    assert schema["required"] == list(schema["properties"])
    assert schema["additionalProperties"] is False
    # 台账只准回指，不准改戏：不得出现 title/scenes/hook 等剧本层键。
    for banned in ("title", "summary", "scenes", "hook", "episode_intent"):
        assert banned not in schema["properties"], "台账 schema 混入剧本层键 %r" % banned


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_no_min_max_items_constraints_anywhere():
    text = repr(_top_schema())
    assert "minItems" not in text and "maxItems" not in text, \
        "schema 只锁封闭集与长度，不得约束创作自由度"


# ───────────────────────── 非流式 chat_structured：按 stage 取用 ─────────────────────────

class _Capture:
    """替身 chat_completion：记录调用参数，按预设依次返回或抛出。"""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def __call__(self, messages, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _http_error(code, body):
    return urllib.error.HTTPError(
        "https://api.example.com/v1/chat/completions", code, "Bad Request",
        hdrs=None, fp=io.BytesIO(body.encode("utf-8")))


@pytest.fixture()
def _clean_capability_cache():
    siliconflow_client.reset_strict_schema_cache()
    yield
    siliconflow_client.reset_strict_schema_cache()


def _captured_client(monkeypatch, outcomes, base_url="https://api.example.com/v1"):
    """同一个实例上替换 chat_completion——替换必须落在被调用的实例上，
    否则会绕过替身发起真实网络请求。"""
    client = siliconflow_client.SiliconFlowClient(api_key="sk-test-123456", base_url=base_url)
    capture = _Capture(outcomes)
    monkeypatch.setattr(client, "chat_completion", capture)
    return client, capture


def test_chat_structured_uses_registered_stage_schema(monkeypatch, _clean_capability_cache):
    client, capture = _captured_client(monkeypatch, ['{"title": "撕婚书"}'])
    got = client.chat_structured(
        [{"role": "user", "content": "写剧本"}], model="test-model",
        meta={"stage": "script_draft"})
    assert _drop_flags(got) == {"title": "撕婚书"}
    # 替身 chat_completion 只返回正文、不写 response_meta → finish_reason 缺失即 unknown；
    # 正文是完整合法 JSON，未被截断、未走自愈。
    assert got["_finish_reason"] == "unknown"
    assert got["_truncated"] is False
    assert got["_json_repaired"] is False
    assert len(capture.calls) == 1
    sent = capture.calls[0]["response_format"]
    assert sent["type"] == "json_schema"
    assert sent["json_schema"]["name"] == "script_draft"
    assert sent["json_schema"]["strict"] is True
    assert sent["json_schema"]["schema"] is _top_schema()


def test_chat_structured_without_stage_stays_json_object(monkeypatch, _clean_capability_cache):
    client, capture = _captured_client(monkeypatch, ['{}'])
    client.chat_structured([{"role": "user", "content": "x"}], model="test-model", meta={})
    assert capture.calls[0]["response_format"] == "json_object"


def test_chat_structured_respects_env_switch(monkeypatch, _clean_capability_cache):
    monkeypatch.setenv(siliconflow_client.STRICT_SCHEMA_ENV, "0")
    client, capture = _captured_client(monkeypatch, ['{}'])
    client.chat_structured(
        [{"role": "user", "content": "x"}], model="test-model",
        meta={"stage": "script_draft"})
    assert capture.calls[0]["response_format"] == "json_object"


def test_chat_structured_downgrades_on_schema_rejection(monkeypatch, _clean_capability_cache):
    client, capture = _captured_client(monkeypatch, [
        _http_error(400, '{"message": "response_format json_schema not supported"}'),
        '{"ok": 1}',
    ])
    got = client.chat_structured(
        [{"role": "user", "content": "x"}], model="test-model",
        meta={"stage": "script_draft"})
    assert _drop_flags(got) == {"ok": 1}
    # 替身 chat_completion 只返回正文、不写 response_meta → finish_reason 缺失即 unknown；
    # 正文是完整合法 JSON，未被截断、未走自愈。
    assert got["_finish_reason"] == "unknown"
    assert got["_truncated"] is False
    assert got["_json_repaired"] is False
    assert len(capture.calls) == 2, "严格模式被拒后必须降级重试一次"
    assert capture.calls[0]["response_format"]["type"] == "json_schema"
    assert capture.calls[1]["response_format"] == "json_object"
    assert not siliconflow_client.strict_schema_supported(
        "test-model", "https://api.example.com/v1"), "降级后必须记住端点能力"
    assert siliconflow_client.stage_schema("script_draft"), "能力记忆不得影响登记表"


def test_chat_structured_keeps_http_error_when_not_schema_rejection(
        monkeypatch, _clean_capability_cache):
    client, capture = _captured_client(monkeypatch, [
        _http_error(400, '{"message": "insufficient balance"}')])
    with pytest.raises(urllib.error.HTTPError):
        client.chat_structured(
            [{"role": "user", "content": "x"}], model="test-model",
            meta={"stage": "script_draft"})
    assert len(capture.calls) == 1, "非 schema 拒绝的 4xx 不得重试"
    assert siliconflow_client.strict_schema_supported(
        "test-model", "https://api.example.com/v1"), "非 schema 拒绝不得标记端点能力"


def test_chat_structured_reuses_downgrade_decision_on_next_call(
        monkeypatch, _clean_capability_cache):
    siliconflow_client.mark_strict_schema_unsupported(
        "test-model", "https://api.example.com/v1")
    client, capture = _captured_client(monkeypatch, ['{}'])
    client.chat_structured(
        [{"role": "user", "content": "x"}], model="test-model",
        meta={"stage": "script_draft"})
    assert capture.calls[0]["response_format"] == "json_object", \
        "已判定不支持的端点直接走 json_object，不再试错"
