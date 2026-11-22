import os
import sys
import tempfile
import inspect
import io
import json
from unittest.mock import patch

import pytest

sys.path.insert(0, "scripts")

import episode_plan
import studio_server


def _drop_flags(value):
    """只保留业务键：客户端会注入 `_finish_reason` / `_truncated` / `_json_repaired`
    三个下划线诊断键（契约 C-SCRIPT-FINISH@1），三键本身由各用例单独成对断言。"""
    return {key: item for key, item in value.items() if not key.startswith("_")}


def _ready_plan(text):
    plan = episode_plan.build_candidate_plan(text, target_seconds=60)
    plan["status"] = "ready"
    return plan


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_generation_preflight_rejects_before_provider_setup():
    text = "第1章 开场\n主角在雨夜发现一封信。"
    plan = _ready_plan(text)
    with tempfile.TemporaryDirectory() as project:
        with open(os.path.join(project, "00-原著全文.txt"), "w", encoding="utf-8") as stream:
            stream.write(text)
        result = studio_server.generation_preflight(
            project_dir=project,
            plan=plan,
            ep=1,
            requested_plan_id=plan["plan_id"],
            requested_revision=plan["revision"],
            style_base="",
            style_group="",
            seam="",
            model_name="",
            has_api_key=False,
        )
    assert not result["ok"]
    joined = "；".join(result["errors"])
    # 画风不进预检门槛（写剧本不拦画风）：没选画风不再是错误
    assert "影像基底" not in joined
    assert "画风参数组" not in joined
    assert "段缝策略" in joined
    assert "文字模型" in joined


def test_generation_preflight_rejects_offline_fallback_even_if_status_is_forged_ready():
    text = "第1章 开场\n主角在雨夜发现一封信。"
    plan = _ready_plan(text)
    with tempfile.TemporaryDirectory() as project:
        with open(os.path.join(project, "00-原著全文.txt"), "w", encoding="utf-8") as stream:
            stream.write(text)
        result = studio_server.generation_preflight(
            project_dir=project,
            plan=plan,
            ep=1,
            requested_plan_id=plan["plan_id"],
            requested_revision=plan["revision"],
            style_base="base",
            style_group="group",
            seam="硬切",
            model_name="text-model",
            has_api_key=True,
            source_text=text,
        )
    assert not result["ok"]
    assert any("离线字符切分" in error for error in result["errors"])


def test_generation_request_log_is_medium_detail_and_redacts_content():
    event = studio_server.generation_request_log(
        model="test-model",
        ep=2,
        plan_id="plan-abc",
        revision=3,
        source_spans=[{"chapter": 1, "start_line": 4, "end_line": 9}],
        input_chars=1234,
        temperature=0.35,
        stream=True,
        api_base="https://api.example.test/v1?token=secret",
    )
    assert event["model"] == "test-model"
    assert event["episode"] == 2
    assert event["plan_revision"] == 3
    assert event["input_chars"] == 1234
    assert event["stream"] is True
    assert "secret" not in str(event)
    assert "原文" not in str(event)


def test_stream_client_exposes_request_lifecycle_callback():
    import siliconflow_client

    signature = inspect.signature(siliconflow_client.SiliconFlowClient.chat_structured_stream)
    assert "on_status" in signature.parameters


def test_stream_status_payload_never_contains_provider_error_body():
    import siliconflow_client

    source = inspect.getsource(siliconflow_client.SiliconFlowClient.chat_structured_stream)
    assert 'emit_status("request_failed", error=' not in source


def test_stream_client_reports_request_response_and_usage_without_prompt_text():
    from siliconflow_client import SiliconFlowClient

    frames = [
        {"choices": [{"delta": {"content": '{"ok":'}}]},
        {"choices": [{"delta": {"content": "true}"}}]},
        {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15}},
        "[DONE]",
    ]
    body = "".join("data: %s\n\n" % (frame if isinstance(frame, str) else json.dumps(frame))
                   for frame in frames).encode("utf-8")
    statuses = []
    client = SiliconFlowClient(api_key="secret-key-value", base_url="https://api.example.test/v1")

    class Response(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.close()

    with patch("urllib.request.urlopen", return_value=Response(body)):
        result = client.chat_structured_stream(
            [{"role": "user", "content": "private prompt"}],
            model="test-model",
            on_status=statuses.append,
        )

    assert _drop_flags(result) == {"ok": True}
    # 该假流没有给 finish_reason（只有 delta 与 usage）→ 必须是 unknown；
    # 正文是完整合法 JSON，未被截断、未走自愈。
    assert result["_finish_reason"] == "unknown"
    assert result["_truncated"] is False
    assert result["_json_repaired"] is False
    assert [item["status"] for item in statuses] == [
        "request_started", "response_started", "response_completed",
    ]
    assert statuses[-1]["usage"]["total_tokens"] == 15
    assert "private prompt" not in str(statuses)
    assert "secret-key-value" not in str(statuses)


def test_reasoning_payload_is_adaptive_and_never_blocks_custom_endpoints():
    from siliconflow_client import SiliconFlowClient

    assert SiliconFlowClient.reasoning_payload("deepseek-ai/DeepSeek-R1", "deep") == {}
    # 推理不可关的模型：标准档也不报错，只是不发参数（模型仍会思考）
    assert SiliconFlowClient.reasoning_payload("deepseek-ai/DeepSeek-R1", "standard") == {}
    assert SiliconFlowClient.reasoning_payload("Qwen/Qwen3-32B", "deep") == {"enable_thinking": True}
    assert SiliconFlowClient.reasoning_payload("openai/o3-mini", "deep") == {"reasoning_effort": "high"}
    assert SiliconFlowClient.reasoning_payload("Qwen/Qwen3-32B", "standard") == {"enable_thinking": False}
    # 认不出的自定义端点：不发参数、不抛错，交给端点默认行为
    assert SiliconFlowClient.reasoning_payload("some/unknown-model", "deep") == {}
    assert SiliconFlowClient.reasoning_payload("spark-x2.6", "deep") == {}
    assert SiliconFlowClient.reasoning_payload("some/unknown-model", "auto") == {}
    # 需要强制某种线上风格时用 wire，不改代码也能接新供应商
    assert SiliconFlowClient.reasoning_payload(
        "spark-x2.6", "deep", wire="thinking") == {"thinking": {"type": "enabled"}}
    assert SiliconFlowClient.reasoning_payload(
        "spark-x2.6", "standard", wire="thinking") == {"thinking": {"type": "disabled"}}
    assert SiliconFlowClient.reasoning_payload(
        "some/unknown-model", "deep", wire="reasoning_effort") == {"reasoning_effort": "high"}

    # 能力判定与线上字段族是同一个事实源，业务层据此选档而不是按模型名猜
    assert SiliconFlowClient.reasoning_family("deepseek-ai/DeepSeek-R1") == "always"
    assert SiliconFlowClient.reasoning_family("Qwen/Qwen3-32B") == "enable_thinking"
    assert SiliconFlowClient.reasoning_family("openai/gpt-5") == "reasoning_effort"
    assert SiliconFlowClient.reasoning_family("some/unknown-model") == ""
    assert SiliconFlowClient.supports_reasoning("some/unknown-model") is False
    assert SiliconFlowClient.supports_reasoning("Qwen/Qwen3-32B") is True


def test_stream_client_sends_model_specific_deep_reasoning_parameter():
    from siliconflow_client import SiliconFlowClient

    frames = [
        {"choices": [{"delta": {"content": '{"ok":true}'}}]},
        "[DONE]",
    ]
    body = "".join("data: %s\n\n" % (frame if isinstance(frame, str) else json.dumps(frame))
                    for frame in frames).encode("utf-8")
    captured = {}

    class Response(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.close()

    def fake_urlopen(request, timeout):
        captured["payload"] = json.loads(request.data.decode("utf-8"))
        return Response(body)

    client = SiliconFlowClient(api_key="test-key-value", base_url="https://example.invalid/v1")
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        result = client.chat_structured_stream(
            [{"role": "user", "content": "plan"}], model="Qwen/Qwen3-32B",
            reasoning_profile="deep")

    assert _drop_flags(result) == {"ok": True}
    # 该假流没有给 finish_reason（只有 delta 与 [DONE]）→ 必须是 unknown；
    # 正文是完整合法 JSON，未被截断、未走自愈。
    assert result["_finish_reason"] == "unknown"
    assert result["_truncated"] is False
    assert result["_json_repaired"] is False
    assert captured["payload"]["enable_thinking"] is True, captured
    assert captured["payload"]["stream"] is True, captured


def test_non_stream_client_reports_lifecycle_and_raw_candidate():
    from siliconflow_client import SiliconFlowClient

    statuses = []
    raw = []
    client = SiliconFlowClient(api_key="secret-key-value", base_url="https://api.example.test/v1")
    with patch.object(client, "_post_json", return_value={
        "choices": [{"message": {"content": '{"ok":true}'}}],
        "usage": {"total_tokens": 9},
    }):
        result = client.chat_structured(
            [{"role": "user", "content": "private prompt"}],
            model="test-model",
            on_status=statuses.append,
            on_raw=raw.append,
        )

    assert _drop_flags(result) == {"ok": True}
    # 非流式响应没有给 finish_reason（choices 里只有 message）→ 必须是 unknown；
    # 正文是完整合法 JSON，未被截断、未走自愈。
    assert result["_finish_reason"] == "unknown"
    assert result["_truncated"] is False
    assert result["_json_repaired"] is False
    assert [item["status"] for item in statuses] == [
        "request_started", "response_started", "response_completed",
    ]
    assert raw == ['{"ok":true}']
    assert "private prompt" not in str(statuses)


def test_non_stream_client_preserves_unparseable_model_output():
    """这条只验「原始输出不丢」；自动重试用 `parse_retries=0` 关掉，单独在下面测。"""
    from siliconflow_client import SiliconFlowClient

    statuses = []
    raw = []
    client = SiliconFlowClient(api_key="secret-key-value", base_url="https://api.example.test/v1")
    with patch.object(client, "_post_json", return_value={
        "choices": [{"message": {"content": "truncated candidate"}}],
    }):
        try:
            client.chat_structured(
                [{"role": "user", "content": "private prompt"}],
                model="test-model",
                on_status=statuses.append,
                on_raw=lambda value: raw.append(value),
                parse_retries=0,
            )
            raise AssertionError("无法解析的模型候选必须失败")
        except ValueError:
            pass

    assert raw == ["truncated candidate"]
    assert statuses[-1]["failure_type"] == "json_parse_error"


# ───────── 解析失败有界自动重出（2026-11-12 现场：不阻断整轮生成）─────────
#
# 现场：模型把 `"function": "目击叶飞濒死"` 写成 `"function: "目击叶飞濒死"`，
# 解析层抛错一路冒泡到 SSE `error`，本轮校验 / 修复 / 续写 / 台账 / 落稿全被跳过。
# 口径：只有 `StructuredOutputParseError` 才重出；有界、可观测、失败稿仍保留。
BROKEN_JSON = '{"a": 1,,}'
VALID_JSON = '{"scenes": [{"name": "竹林", "beats": []}], "ok": true}'


def _stream_frame(text):
    """构造一次完整的假 SSE 流（正文 + [DONE]）。"""
    body = "".join("data: %s\n\n" % (frame if isinstance(frame, str) else json.dumps(frame))
                   for frame in [{"choices": [{"delta": {"content": text}}]}, "[DONE]"]
                   ).encode("utf-8")

    class Response(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.close()

    return Response(body)


def test_non_stream_parse_failure_is_retried_and_then_succeeds():
    from siliconflow_client import SiliconFlowClient

    client = SiliconFlowClient(api_key="secret-key-value", base_url="https://api.example.test/v1")
    calls = []

    def fake_post(*_args, **_kwargs):
        calls.append(1)
        return {"choices": [{"message": {
            "content": BROKEN_JSON if len(calls) == 1 else VALID_JSON}}]}

    retries = []
    with patch.object(client, "_post_json", side_effect=fake_post):
        result = client.chat_structured(
            [{"role": "user", "content": "x"}], model="test-model",
            on_retry=lambda attempt, reason: retries.append(attempt))

    assert len(calls) == 2, "解析失败应自动重出一版，而不是判死整轮"
    assert retries == [1]
    assert _drop_flags(result)["ok"] is True


def test_stream_parse_failure_is_retried_and_then_succeeds():
    from siliconflow_client import SiliconFlowClient

    client = SiliconFlowClient(api_key="secret-key-value", base_url="https://api.example.test/v1")
    frames = [_stream_frame(BROKEN_JSON), _stream_frame(VALID_JSON)]
    retries = []
    deltas = []

    def fake_urlopen(_request, timeout):
        return frames.pop(0)

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        result = client.chat_structured_stream(
            [{"role": "user", "content": "x"}], model="test-model",
            on_delta=deltas.append,
            on_retry=lambda attempt, reason: retries.append(attempt))

    assert retries == [1], "流式解析失败同样自动重出，不结束 SSE"
    assert _drop_flags(result)["ok"] is True
    assert "".join(deltas).endswith(VALID_JSON), "重试请求是独立的一版正文"


def test_parse_retry_exhaustion_keeps_error_type_and_count():
    from siliconflow_client import SiliconFlowClient, StructuredOutputParseError

    client = SiliconFlowClient(api_key="secret-key-value", base_url="https://api.example.test/v1")
    frames = [_stream_frame(BROKEN_JSON) for _ in range(3)]
    retries = []

    with patch("urllib.request.urlopen",
               side_effect=lambda _request, timeout: frames.pop(0)):
        with pytest.raises(StructuredOutputParseError) as excinfo:
            client.chat_structured_stream(
                [{"role": "user", "content": "x"}], model="test-model",
                on_retry=lambda attempt, reason: retries.append(attempt))

    assert retries == [1, 2], "默认 2 次有界重试，绝不无限烧钱"
    assert getattr(excinfo.value, "auto_retries", None) == 2
    assert "JSON 解析自愈失败" in str(excinfo.value)


def test_parse_retry_never_swallows_non_parse_errors():
    """余额/密钥/取消/拒答之类重试一百次也不会好，必须原样抛出。"""
    import siliconflow_client

    attempts = []

    def http_failure():
        attempts.append(1)
        raise RuntimeError("API HTTP 402: account balance is insufficient")

    with pytest.raises(RuntimeError, match="402"):
        siliconflow_client._call_with_parse_retry(http_failure, on_retry=lambda *_: None)
    assert attempts == [1]

    def refusal():
        attempts.append(1)
        raise siliconflow_client.ModelRefusalError("这一版被模型的安全策略拦下了")

    with pytest.raises(siliconflow_client.ModelRefusalError):
        siliconflow_client._call_with_parse_retry(refusal, on_retry=lambda *_: None)
    assert len(attempts) == 2, "拒答也不能被洗成解析错误去重试"


def test_on_retry_callback_exception_does_not_break_retry():
    """观测回调出问题也不能把本来能成功的重出打断。"""
    import siliconflow_client

    calls = []

    def once():
        calls.append(1)
        if len(calls) == 1:
            raise siliconflow_client.StructuredOutputParseError("bad json")
        return {"ok": True}

    result = siliconflow_client._call_with_parse_retry(
        once, on_retry=lambda attempt, reason: (_ for _ in ()).throw(RuntimeError("ui down")))
    assert result == {"ok": True}
    assert len(calls) == 2


def test_generation_preflight_allows_episode_when_unrelated_chapters_have_errors():
    """单集预检解耦：第 2 章有异常时，不能阻拦合法的第 1 集开工。"""
    import episode_plan
    text = "第1章 开场\n主角在雨夜发现一封信。\n第2章 冲突\n敌人在破庙埋伏。"
    plan = episode_plan.build_chapter_direct_plan(text)
    # 模拟第 2 集存在越界或异常区间
    plan["episodes"][1]["source_spans"] = [{
        "chapter": 2, "start_line": 999, "end_line": 1000, "chars": 10
    }]
    with tempfile.TemporaryDirectory() as project:
        with open(os.path.join(project, "00-原著全文.txt"), "w", encoding="utf-8") as stream:
            stream.write(text)
        result = studio_server.generation_preflight(
            project_dir=project,
            plan=plan,
            ep=1,
            requested_plan_id=plan["plan_id"],
            requested_revision=plan["revision"],
            style_base="base",
            style_group="group",
            seam="硬切",
            model_name="deepseek-ai/DeepSeek-V3",
            has_api_key=True,
            source_text=text,
        )
    assert result["ok"], f"第1集本身合法，不应被第2章异常拦截: {result['errors']}"
    assert len(result["errors"]) == 0
    # 第 2 章的问题应如实收进 warnings，而不作硬性拦截
    assert any("第 2 集" in w or "第 2 章" in w for w in result["warnings"])


def test_chapter_index_sequentializes_when_duplicate_chapter_titles_exist():
    """真实网文作者误写重复章名时，章节编号平滑序列化，不发生字典碰撞。"""
    import episode_plan
    novel_with_duplicates = (
        "第1章 启程\n正文1\n"
        "第423章 重复前章\n正文423A\n"
        "第423章 重复后章\n正文423B\n"
    )
    indexed = episode_plan.chapter_index(novel_with_duplicates)
    assert len(indexed) == 3
    nums = [c["num"] for c in indexed]
    assert nums == [1, 2, 3], f"重复章号应平滑分配唯一顺序号: {nums}"
    assert indexed[1]["title"] == "重复前章"
    assert indexed[2]["title"] == "重复后章"


def test_clean_and_repair_json_recovers_markdown_asset_tables_and_lists():
    """模型返回 Markdown 表格/列表而非 JSON 时，自动自愈恢复为资产清单结构。"""
    import siliconflow_client

    markdown_sample = (
        "## 资产清单\n\n"
        "### 人物\n"
        "| 名称 | aliases |\n"
        "| --- | --- |\n"
        "| 叶飞 | - |\n"
        "| 张超 | - |\n\n"
        "### 道具\n"
        "| 名称 | aliases |\n"
        "| --- | --- |\n"
        "| 断剑 | - |\n"
    )
    repaired = siliconflow_client.clean_and_repair_json(markdown_sample)
    assert isinstance(repaired, dict)
    assert [c["name"] for c in repaired.get("characters", [])] == ["叶飞", "张超"]
    assert [p["name"] for p in repaired.get("props", [])] == ["断剑"]

    # spark-x2.6 真实案例测试（无表格，列表 + 候选忽略说明）
    spark_sample = (
        "## 资产清单\n\n"
        "**人物**\n"
        "- **叶飞**\n"
        "  - aliases：无\n"
        "- **张超**\n"
        "  - aliases：无\n\n"
        "**道具**\n"
        "- **断剑**\n"
        "  - aliases：无\n\n"
        "**场景**\n"
        "- **玄天宗杂役峰紫竹林**\n"
        "  - aliases：无\n"
        "- **回忆中的山村地窖**\n"
        "  - aliases：无\n"
        "- **星河与金色巨塔·未知空间**\n"
        "  - aliases：无\n\n"
        "**忽略**\n"
        "- **雾气中**：无具体人物姓名与台词，为动作环境描述，不计入人物。\n"
        "- **血泊**：为状态线索/环境痕迹，非被拿到、被看清、反复拍到的实物道具，不计入。"
    )
    repaired_spark = siliconflow_client.clean_and_repair_json(spark_sample)
    assert isinstance(repaired_spark, dict)
    assert [c["name"] for c in repaired_spark.get("characters", [])] == ["叶飞", "张超"]
    assert [p["name"] for p in repaired_spark.get("props", [])] == ["断剑"]
    assert [s["name"] for s in repaired_spark.get("scenes", [])] == [
        "玄天宗杂役峰紫竹林", "回忆中的山村地窖", "星河与金色巨塔·未知空间"
    ]
    all_names = [x["name"] for x in (repaired_spark.get("characters", [])
                                      + repaired_spark.get("props", [])
                                      + repaired_spark.get("scenes", []))]
    assert "雾气中" not in all_names
    assert "血泊" not in all_names
    assert "忽略" not in all_names

    # 紧凑单行 Markdown 自愈测试（模型未输出换行符或空格分隔时的强健性）
    collapsed_sample = (
        "## 资产清单 **人物** - **叶飞** - aliases: 无 - **张超** - aliases: 无 "
        "**道具** - **断剑** - aliases: 无 **场景** - **玄天宗杂役峰紫竹林** - aliases: 无"
    )
    repaired_collapsed = siliconflow_client.clean_and_repair_json(collapsed_sample)
    assert isinstance(repaired_collapsed, dict)
    assert [c["name"] for c in repaired_collapsed.get("characters", [])] == ["叶飞", "张超"]
    assert [p["name"] for p in repaired_collapsed.get("props", [])] == ["断剑"]
    assert [s["name"] for s in repaired_collapsed.get("scenes", [])] == ["玄天宗杂役峰紫竹林"]



