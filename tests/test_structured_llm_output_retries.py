import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from server.config import ModelsConfig, StudioConfig
from server.core import structured_llm


def _config():
    return StudioConfig(
        api_base="https://mock.invalid/v1",
        api_key="test-key",
        models=ModelsConfig(text="test-model", script="test-model"),
        script_protocol="openai_chat",
    )


def test_build_text_agent_keeps_two_output_retries_in_fenced_context(monkeypatch):
    monkeypatch.setattr(
        structured_llm,
        "current_job_context",
        lambda: SimpleNamespace(fenced=True),
    )

    agent = structured_llm.build_text_agent(_config(), validate_fn=lambda _raw: (True, []))

    assert agent._max_output_retries == 2


def test_output_validation_retry_uses_pydantic_ai_loop(monkeypatch):
    calls = []

    def logic(_messages, _info):
        calls.append(len(calls) + 1)
        content = "invalid" if len(calls) == 1 else "valid"
        return ModelResponse(parts=[TextPart(content=content)])

    monkeypatch.setattr(
        structured_llm,
        "OpenAIChatModel",
        lambda _model_name, provider=None: FunctionModel(logic),
    )
    agent = structured_llm.build_text_agent(
        _config(),
        validate_fn=lambda raw: (raw == "valid", ["输出未通过校验"]),
    )

    result = asyncio.run(agent.run("生成测试文本"))

    assert result.output == "valid"
    assert len(calls) == 2


def test_storyboard_batch_prompt_injects_character_asset_table(tmp_path, monkeypatch):
    prompts = []

    class FakeRun:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

    class FakeAgent:
        model = SimpleNamespace(model_name="test-model")
        _trace_stage = "storyboard_batch"
        _trace_gate_name = ""
        _last_errors = []
        _max_output_retries = 2
        retries = 2

        @asynccontextmanager
        async def iter(self, prompt, instructions=None):
            prompts.append(prompt)
            yield FakeRun()

    def validate_fn(_raw):
        return True, []

    validate_fn.batch_data = {"segments": []}

    monkeypatch.setattr(
        structured_llm,
        "_load_gateway_config",
        lambda _project: SimpleNamespace(models=SimpleNamespace(text="test-model"), model="test-model"),
    )
    monkeypatch.setattr(structured_llm, "build_text_agent", lambda _cfg, validate_fn: FakeAgent())
    monkeypatch.setattr(
        structured_llm,
        "list_assets",
        lambda _project: [
            {
                "kind": "character",
                "code": "CHR-001",
                "look_id": "CHR-001",
                "name": "林默",
                "names": [{"text": "林公子", "confirmed": True}],
            },
            {"kind": "scene", "code": "SCN-001", "name": "林府"},
        ],
    )
    monkeypatch.setattr(structured_llm.llm_trace, "begin", lambda *_args, **_kwargs: "trace-id")
    monkeypatch.setattr(structured_llm.llm_trace, "finish", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(structured_llm.llm_trace, "attach_gate", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        structured_llm,
        "merge_batch_cards",
        lambda _batches, _project: ({"segments": []}, []),
    )

    async def run():
        return [
            event
            async for event in structured_llm.run_storyboard_batches(
                ["本批剧本"],
                "系统提示词",
                "基础提示词",
                validate_fn,
                project_dir=str(tmp_path),
            )
        ]

    events = asyncio.run(run())

    assert events[-1][0] == "result"
    assert prompts[0].startswith("【可用角色资产对照表】")
    assert "CHR-001 | 林默 | 别名：林公子" in prompts[0]
    assert "SCN-001" not in prompts[0]
    assert "dialogue[].speaker_code" in prompts[0]
