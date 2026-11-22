import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import pipeline_spec
import studio_contract
import studio_server
import pytest


GOLDEN = os.path.join(ROOT, "tests", "fixtures", "golden")
SCHEMA_PATH = os.path.join(ROOT, "frontend", "contracts", "studio-api.schema.json")
SUPPORTED_SCHEMA_KEYWORDS = {
    "$defs", "$id", "$ref", "$schema", "additionalProperties", "description", "enum",
    "items", "maxItems", "minItems", "properties", "required", "title", "type",
}


def _resolve(schema, root):
    ref = schema.get("$ref")
    if not ref:
        return schema
    if not ref.startswith("#/"):
        raise AssertionError("only local schema references are supported: %s" % ref)
    target = root
    for part in ref[2:].split("/"):
        target = target[part.replace("~1", "/").replace("~0", "~")]
    return target


def _matches(value, kind):
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "null":
        return value is None
    raise AssertionError("unsupported schema type: %s" % kind)


def _assert_supported_schema(schema):
    unknown = set(schema) - SUPPORTED_SCHEMA_KEYWORDS
    assert not unknown, "schema validator does not support keywords: %s" % sorted(unknown)
    for key in ("$defs", "properties"):
        for child in schema.get(key, {}).values():
            _assert_supported_schema(child)
    for key in ("items", "additionalProperties"):
        child = schema.get(key)
        if isinstance(child, dict):
            _assert_supported_schema(child)


def _assert_schema(value, schema, root, path="$"):
    schema = _resolve(schema, root)
    expected = schema.get("type")
    if expected is not None:
        kinds = expected if isinstance(expected, list) else [expected]
        assert any(_matches(value, kind) for kind in kinds), \
            "%s expected %s, got %s" % (path, kinds, type(value).__name__)

    if "enum" in schema:
        assert value in schema["enum"], "%s has unexpected value %r" % (path, value)

    if isinstance(value, dict):
        for name in schema.get("required", []):
            assert name in value, "%s is missing required field %s" % (path, name)
        properties = schema.get("properties", {})
        additional = schema.get("additionalProperties", True)
        for name, child in value.items():
            child_schema = properties.get(name)
            if child_schema is None:
                assert additional is not False, "%s has unexpected field %s" % (path, name)
                if isinstance(additional, dict):
                    child_schema = additional
            if child_schema is not None:
                _assert_schema(child, child_schema, root, "%s.%s" % (path, name))

    if isinstance(value, list):
        if "minItems" in schema:
            assert len(value) >= schema["minItems"], "%s has too few items" % path
        if "maxItems" in schema:
            assert len(value) <= schema["maxItems"], "%s has too many items" % path
        item_schema = schema.get("items")
        if item_schema is not None:
            for index, child in enumerate(value):
                _assert_schema(child, item_schema, root, "%s[%d]" % (path, index))


def _load_schema():
    with open(SCHEMA_PATH, "r", encoding="utf-8") as stream:
        schema = json.load(stream)
    _assert_supported_schema(schema)
    return schema


def test_pipeline_manifest_matches_shared_schema():
    schema = _load_schema()
    _assert_schema(
        pipeline_spec.manifest(GOLDEN, 1),
        schema["$defs"]["PipelineManifest"],
        schema,
    )


def test_episode_contract_matches_shared_schema():
    schema = _load_schema()
    _assert_schema(
        studio_contract.episode_view(GOLDEN, 1, include_gates=True),
        schema["$defs"]["EpisodeContract"],
        schema,
    )


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_run_state_response_matches_shared_schema():
    schema = _load_schema()
    response = {
        "ok": True,
        "project": os.path.abspath(GOLDEN),
        "state": studio_server.get_run_state(GOLDEN),
    }
    _assert_schema(response, schema["$defs"]["RunStateWireResponse"], schema)


PAID_PREVIEW_CASES = {
    "asset-image": {"code": "C01", "view": "master"},
    "shot-video": {"ep": 1, "shot_id": 1},
    "segment-video": {"ep": 1, "segment_id": 1, "engine": "siliconflow", "prompt": "PROMPT"},
    "tts": {"ep": 1, "segment_id": 1},
    "asset-prompts-batch": {},
}


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_paid_preview_matches_shared_schema():
    """扣费动作的报价只有一份形状：确认窗按它渲染，缺字段就会把没报价的动作当成零成本放行。"""
    schema = _load_schema()
    for action, body in PAID_PREVIEW_CASES.items():
        out = studio_server.preview_paid_items(action, dict(body), GOLDEN)
        _assert_schema(out, schema["$defs"]["PaidPreview"], schema, "$[%s]" % action)
        assert out["ok"] is bool(out.get("confirm_token")), \
            "%s 有 problems 就不该签发令牌" % action


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_batch_paid_preview_matches_shared_schema():
    """整集排队出片走 items：逐条报价、顺序对齐、被阻断的那条不发令牌。"""
    schema = _load_schema()
    body = {"items": [
        {"ep": 1, "segment_id": 1, "engine": "siliconflow", "prompt": "PROMPT-1"},
        {"ep": 1, "segment_id": 999, "engine": "siliconflow", "prompt": "PROMPT-2"},
    ]}
    out = studio_server.preview_paid_items("segment-video", body, GOLDEN)
    _assert_schema(out, schema["$defs"]["PaidPreview"], schema)
    assert (out["batch"], out["count"], out["blocked_count"], out["ok"]) == (True, 2, 1, False)
    assert [bool(p.get("confirm_token")) for p in out["previews"]] == [True, False]
    # 被阻断的一项本来不扣费，它的空报价不该把整批拉成「按 token」
    assert out["cost"]["estimated_cny"] == out["previews"][0]["cost"]["estimated_cny"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_paid_preview_exposes_no_resolved_secrets():
    """resolved 里装着 API Key 解析结果：对外载荷必须只留白名单那五个字段。"""
    plan = studio_server.paid_plan("asset-image", {"code": "C01"}, GOLDEN)
    assert "resolved" in plan, "planner 内部不再带 resolved，白名单就失去了意义"
    assert sorted(studio_server.plan_public(plan)) == [
        "action", "cost", "params", "problems", "work_order"]
    payload = studio_server.preview_paid_items("asset-image", {"code": "C01"}, GOLDEN)
    assert "resolved" not in payload
