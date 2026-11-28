# -*- coding: utf-8 -*-
"""深度推理溢出护栏单测（C-OVERFLOW-GUARD@1 / C-OVERFLOW-LENGTH@1 / C-TEST-MOCK-LAYER@1）。

被测边界 = server/core/structured_llm.py 的运行原语（run_agent_text / run_agent_stream）。
覆盖两类溢出形态：正文空提档（C-OVERFLOW-GUARD@1，正常结束但零正文）与 token 超限
异常提档（C-OVERFLOW-LENGTH@1，finish_reason=length 异常形态），两者共享「最多 2 轮」
提档计数；护栏预算上限 100000。护栏分模式（C-BUDGET@3）：显式设值（>0）保留全部
护栏；不设限（None = 不传 max_tokens 参数）无参数可提档——正文空形态不提档、
length 异常直接失败且错误文案追加设置建议。
mock 约定：monkeypatch server.core.structured_llm.build_text_agent 控制轮次行为
（首轮 agent 输出空正文 + 思维链、提档轮返回正文），fake agent 满足原语读取的属性面
（model.model_name、_text_validate_fn、_last_errors、_trace_stage、_trace_gate_name、
_cfg、_max_tokens、_temperature、retries）；llm_trace 三件套替换为内存记录，
隔离落盘并支撑 attempts 留痕断言。
"""
import logging
from types import SimpleNamespace

import pytest

from server.core import structured_llm
from pydantic_ai._agent_graph import ModelRequestNode
from pydantic_ai.messages import (
    PartDeltaEvent,
    TextPartDelta,
    ThinkingPart,
    ThinkingPartDelta,
)

_NOTICE_BODY = "深度推理溢出（只有思维链没有正文），已把输出预算提高到 {budget} 重新生成"
_THINKING_TEXT = "思考把输出预算吃满，一个字正文都没吐..."
_BODY_TEXT = "真正的分镜正文"

# 溢出护栏只读取 cfg 作为重建参数透传，SimpleNamespace 即满足属性面
_CFG_STUB = SimpleNamespace(
    api_base="https://mock.invalid/v1",
    api_key="mock-gateway-key",
    models=SimpleNamespace(text="mock-text-model"),
    model="",
)


@pytest.fixture
def trace_recorder(monkeypatch):
    """llm_trace begin/finish 替换为内存记录：隔离 IO，finish kwargs 留待断言。"""
    finished = []
    monkeypatch.setattr(structured_llm.llm_trace, "begin", lambda stage, model, **kw: "0" * 32)
    monkeypatch.setattr(structured_llm.llm_trace, "finish", lambda tid, **kw: finished.append(dict(kw)))
    return finished


def _install_agent_attributes(agent, budget):
    """原语（含 _rebuild_agent_for_upgrade）读取的 fake agent 属性面。"""
    agent.model = SimpleNamespace(model_name="fake-model")
    agent._text_validate_fn = None
    agent._last_errors = []
    agent._trace_stage = "segment_refine"
    agent._trace_gate_name = "output_validate"
    agent._cfg = _CFG_STUB
    agent._max_tokens = budget
    agent._temperature = None
    agent._model_name = None
    agent.retries = 2


class _FakeResult:
    def __init__(self, body, thinking):
        self.output = body
        parts = [ThinkingPart(content=_THINKING_TEXT)] if thinking else []
        self._messages = [SimpleNamespace(parts=parts)]

    def all_messages(self):
        return self._messages


def _make_text_agent(body, thinking, budget):
    """非流式 fake agent：单轮 run 返回 (body, thinking) 固定组合。"""
    agent = SimpleNamespace()
    _install_agent_attributes(agent, budget)
    result = _FakeResult(body, thinking)

    async def run(prompt, instructions=None):
        return result

    agent.run = run
    return agent


class _AsyncStreamCM:
    """async with + async iter 双协议的最小 CM（agent_run 与 node.stream 共用）。"""

    def __init__(self, items):
        self._it = iter(items)
        self.ctx = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration


class _FakeModelRequestNode(ModelRequestNode):
    """is_model_request_node 判真的 fake 节点：stream 下发预置事件序列。"""

    def __init__(self, events):
        self._events = events

    def stream(self, ctx):
        # pydantic-ai 的 ModelRequestNode.stream 是同步方法，返回 async CM；
        # fake 同步返回 _AsyncStreamCM（async with 直接可用），不能写成 async def。
        return _AsyncStreamCM(self._events)


def _thinking_delta(text):
    return PartDeltaEvent(index=0, delta=ThinkingPartDelta(content_delta=text))


def _text_delta(text):
    return PartDeltaEvent(index=0, delta=TextPartDelta(content_delta=text))


def _make_stream_agent(round_events, budget):
    """流式 fake agent：iter() 每次返回一轮节点（每轮事件序列独立）。"""
    agent = SimpleNamespace()
    _install_agent_attributes(agent, budget)

    def iter(prompt, instructions=None):
        nodes = [_FakeModelRequestNode(events) for events in round_events]
        return _AsyncStreamCM(nodes)

    agent.iter = iter
    return agent


@pytest.mark.anyio
async def test_run_agent_text_overflow_upgrades_budget_and_recovers(trace_recorder, monkeypatch, caplog):
    """非流式：首轮只有思维链无正文 → 预算 min(2×4096, 100000)=8192 提档重建重发 → 拿到正文。"""
    build_calls = []

    def fake_build(cfg, max_tokens=8000, validate_fn=None, retries=2, temperature=None,
                   trace_stage="", trace_gate_name="", model_name=None, reasoning_effort=None,
                   protocol=None, output_schema=None):
        build_calls.append({
            "cfg": cfg, "max_tokens": max_tokens, "validate_fn": validate_fn,
            "retries": retries, "temperature": temperature,
            "trace_stage": trace_stage, "trace_gate_name": trace_gate_name,
        })
        return _make_text_agent(_BODY_TEXT, False, max_tokens)

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    agent = _make_text_agent("", True, 4096)

    with caplog.at_level(logging.WARNING, logger="server.core.structured_llm"):
        out = await structured_llm.run_agent_text(agent, "sys", "user")

    assert out == _BODY_TEXT, "提档轮重发后应返回真实正文"
    assert build_calls[0]["max_tokens"] == 8192, "new_budget = min(2×budget, 100000)"
    assert build_calls[0]["cfg"] is _CFG_STUB
    assert build_calls[0]["retries"] == 2, "重建须沿用原 agent 的 retries"
    assert build_calls[0]["temperature"] is None
    assert build_calls[0]["trace_stage"] == "segment_refine"
    assert build_calls[0]["trace_gate_name"] == "output_validate"
    # 非流式路径以 logger.warning 记录与流式 notice 相同的文案
    warnings = [r.getMessage() for r in caplog.records]
    assert any("深度推理溢出（只有思维链没有正文）" in m and "8192" in m for m in warnings)
    assert trace_recorder[0]["attempts"] == 2, "主 trace 留痕 attempts=实际尝试轮数"
    assert trace_recorder[0]["raw_output"] == _BODY_TEXT
    assert trace_recorder[0]["status"] == "ok"


@pytest.mark.anyio
async def test_run_agent_text_overflow_upgrade_from_16384_reaches_cap(trace_recorder, monkeypatch):
    """16384 起跑首轮溢出 → 提档至 min(2×16384, 100000)=32768。"""
    build_calls = []

    def fake_build(cfg, max_tokens=8000, validate_fn=None, retries=2, temperature=None,
                   trace_stage="", trace_gate_name="", model_name=None, reasoning_effort=None,
                   protocol=None, output_schema=None):
        build_calls.append({"max_tokens": max_tokens})
        return _make_text_agent(_BODY_TEXT, False, max_tokens)

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    agent = _make_text_agent("", True, 16384)

    out = await structured_llm.run_agent_text(agent, "sys", "user")

    assert out == _BODY_TEXT, "提档轮重发后应返回真实正文"
    assert build_calls[0]["max_tokens"] == 32768, "16384 起跑提档至 min(2×16384, 100000)=32768"
    assert trace_recorder[0]["attempts"] == 2


@pytest.mark.anyio
async def test_run_agent_text_overflow_exhausted_returns_empty(trace_recorder, monkeypatch):
    """两轮提档后正文仍空 → 空串正常返回（不抛异常），attempts=3，提档链 4096→8192→16384。"""
    build_calls = []

    def fake_build(cfg, max_tokens=8000, validate_fn=None, retries=2, temperature=None,
                   trace_stage="", trace_gate_name="", model_name=None, reasoning_effort=None,
                   protocol=None, output_schema=None):
        build_calls.append({"max_tokens": max_tokens})
        return _make_text_agent("", True, max_tokens)

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    agent = _make_text_agent("", True, 4096)

    out = await structured_llm.run_agent_text(agent, "sys", "user")

    assert out == "", "耗尽后按空串正常返回，调用方兜底逻辑不变"
    assert [c["max_tokens"] for c in build_calls] == [8192, 16384], "最多提档 2 次"
    assert trace_recorder[0]["attempts"] == 3, "总尝试 ≤3 轮"
    assert trace_recorder[0]["raw_output"] == ""
    assert trace_recorder[0]["status"] == "ok"


@pytest.mark.anyio
async def test_run_agent_text_budget_cap_no_retry(trace_recorder, monkeypatch):
    """预算已达上限（100000）或超出上限（200000）无提升空间 → 不重建 agent，不重试。"""
    build_calls = []

    def fake_build(cfg, **kwargs):
        build_calls.append(kwargs)
        return _make_text_agent(_BODY_TEXT, False, kwargs.get("max_tokens", 8000))

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    for capped_budget in (100000, 200000):
        agent = _make_text_agent("", True, capped_budget)
        out = await structured_llm.run_agent_text(agent, "sys", "user")
        assert out == ""
        assert build_calls == [], f"budget={capped_budget} 无法提升，不应重建 agent"
        assert trace_recorder[-1]["attempts"] == 1


@pytest.mark.anyio
async def test_run_agent_text_no_thinking_no_retry(trace_recorder, monkeypatch):
    """正文为空但没有观察到思维链 → 不判定溢出，不提档重发。"""
    build_calls = []

    def fake_build(cfg, **kwargs):
        build_calls.append(kwargs)
        return _make_text_agent(_BODY_TEXT, False, kwargs.get("max_tokens", 8000))

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    agent = _make_text_agent("", False, 4096)

    out = await structured_llm.run_agent_text(agent, "sys", "user")

    assert out == ""
    assert build_calls == []
    assert trace_recorder[0]["attempts"] == 1


@pytest.mark.anyio
async def test_run_agent_stream_overflow_notice_and_upgrade(trace_recorder, monkeypatch):
    """流式：首轮 thinking 转发 → notice 透出新预算 → 提档轮 thinking 静默、正文下发。"""
    build_calls = []

    def fake_build(cfg, max_tokens=8000, validate_fn=None, retries=2, temperature=None,
                   trace_stage="", trace_gate_name="", model_name=None, reasoning_effort=None,
                   protocol=None, output_schema=None):
        build_calls.append({"max_tokens": max_tokens})
        return _make_stream_agent(
            [[_thinking_delta("提档轮的思考不应转发"), _text_delta(_BODY_TEXT)]],
            max_tokens,
        )

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    agent = _make_stream_agent([[_thinking_delta(_THINKING_TEXT)]], 4096)

    chunks = [c async for c in structured_llm.run_agent_stream(agent, "sys", "user")]

    assert chunks == [
        ("thinking", _THINKING_TEXT),
        ("notice", _NOTICE_BODY.format(budget=8192)),
        ("text", _BODY_TEXT),
    ], "提档重发前下发 notice，正文只出一遍，提档轮 thinking 静默"
    assert build_calls[0]["max_tokens"] == 8192
    assert trace_recorder[0]["attempts"] == 2
    assert trace_recorder[0]["raw_output"] == _BODY_TEXT, "raw_output 只含 text chunk 口径"
    assert trace_recorder[0]["status"] == "ok"


@pytest.mark.anyio
async def test_run_agent_stream_budget_cap_no_retry(trace_recorder, monkeypatch):
    """流式预算已达上限 → 无 notice、不重建 agent、正常结束（空正文）。"""
    build_calls = []

    def fake_build(cfg, **kwargs):
        build_calls.append(kwargs)
        return _make_stream_agent([[_text_delta(_BODY_TEXT)]], kwargs.get("max_tokens", 8000))

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    agent = _make_stream_agent([[_thinking_delta(_THINKING_TEXT)]], 100000)

    chunks = [c async for c in structured_llm.run_agent_stream(agent, "sys", "user")]

    assert chunks == [("thinking", _THINKING_TEXT)], "不再重试，流式正常结束"
    assert build_calls == []
    assert trace_recorder[0]["attempts"] == 1
    assert trace_recorder[0]["raw_output"] == ""
    assert trace_recorder[0]["status"] == "ok"

# ---------------------------------------------------------------------------
# token 超限异常自适应提档（C-OVERFLOW-LENGTH@1，护栏补洞）
# ---------------------------------------------------------------------------

# finish_reason=length 实测异常形态（端到端实证："Model token limit (32768)
# exceeded before any response was generated"，此前 trace status=error attempts=1 直接失败）
_TOKEN_LIMIT_NOTICE_BODY = (
    "模型输出 token 预算超限（{budget} 内未产出任何响应），已把输出预算提高到 {new_budget} 重新生成"
)


def _token_limit_error(budget: int) -> RuntimeError:
    return RuntimeError(f"Model token limit ({budget}) exceeded before any response was generated")


def _make_text_agent_token_limit(body, budget):
    """非流式 fake agent：首轮 run 抛 token 超限异常，之后轮返回 (body, 无思考)。"""
    agent = SimpleNamespace()
    _install_agent_attributes(agent, budget)
    state = {"first": True}

    async def run(prompt, instructions=None):
        if state["first"]:
            state["first"] = False
            raise _token_limit_error(budget)
        return _FakeResult(body, False)

    agent.run = run
    return agent


def _make_text_agent_mixed_overflow(budget):
    """非流式 fake agent：首轮抛 token 超限异常、之后轮均为「空正文 + 思维链」，
    供验证异常提档与正文空提档共享「最多 2 轮」计数。"""
    agent = SimpleNamespace()
    _install_agent_attributes(agent, budget)
    state = {"first": True}

    async def run(prompt, instructions=None):
        if state["first"]:
            state["first"] = False
            raise _token_limit_error(budget)
        return _FakeResult("", True)

    agent.run = run
    return agent


class _ExplodingStreamNode(ModelRequestNode):
    """stream 迭代中先下发预置事件再抛预置异常（模拟思考中途 token 超限炸流）。"""

    def __init__(self, events, exc):
        self._events = events
        self._exc = exc

    def stream(self, ctx):
        return _ExplodingStreamCM(self._events, self._exc)


class _ExplodingStreamCM:
    """async CM：逐个下发预置事件，耗尽后抛出预置异常（异常从流式迭代中冒出）。"""

    def __init__(self, events, exc):
        self._it = iter(events)
        self._exc = exc
        self.ctx = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise self._exc from None


def _make_stream_agent_token_limit(body, budget):
    """流式 fake agent：首轮「下发一段思考后抛 token 超限异常」（提档轮由
    fake_build 重建的新 fake 提供正常事件）。"""
    agent = SimpleNamespace()
    _install_agent_attributes(agent, budget)
    state = {"first": True}

    def iter(prompt, instructions=None):
        if state["first"]:
            state["first"] = False
            nodes = [_ExplodingStreamNode([_thinking_delta(_THINKING_TEXT)], _token_limit_error(budget))]
        else:
            # 防御分支：该 fake 仅用于首轮抛异常（提档轮走 fake_build 重建）
            nodes = [_FakeModelRequestNode([_text_delta(body)])]
        return _AsyncStreamCM(nodes)

    agent.iter = iter
    return agent


@pytest.mark.anyio
async def test_run_agent_text_token_limit_exception_upgrades_and_recovers(trace_recorder, monkeypatch, caplog):
    """非流式：16384 起跑首轮抛 token 超限异常（finish_reason=length 实测形态）→
    提档 min(2×16384, 100000)=32768 重建重试 → 成功拿到正文，留痕与既有护栏同口径。"""
    build_calls = []

    def fake_build(cfg, max_tokens=8000, validate_fn=None, retries=2, temperature=None,
                   trace_stage="", trace_gate_name="", model_name=None, reasoning_effort=None,
                   protocol=None, output_schema=None):
        build_calls.append({"max_tokens": max_tokens})
        return _make_text_agent(_BODY_TEXT, False, max_tokens)

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    agent = _make_text_agent_token_limit(_BODY_TEXT, 16384)

    with caplog.at_level(logging.WARNING, logger="server.core.structured_llm"):
        out = await structured_llm.run_agent_text(agent, "sys", "user")

    assert out == _BODY_TEXT, "异常提档轮重发后应返回真实正文"
    assert build_calls[0]["max_tokens"] == 32768, "异常形态同样按 _next_overflow_budget(N) 提档"
    assert trace_recorder[0]["attempts"] == 2
    assert trace_recorder[0]["status"] == "ok"
    warnings = [r.getMessage() for r in caplog.records]
    assert any("模型输出 token 预算超限（16384" in m and "32768" in m for m in warnings), \
        "非流式提档留痕与既有护栏同口径（提档原因 + 新旧预算）"


@pytest.mark.anyio
async def test_run_agent_text_token_limit_exception_at_cap_fails_explicitly(trace_recorder, monkeypatch):
    """cap（100000）起跑同异常 → 无提升空间不空转，异常显式失败（既有失败路径）。"""
    build_calls = []

    def fake_build(cfg, **kwargs):
        build_calls.append(kwargs)
        return _make_text_agent(_BODY_TEXT, False, kwargs.get("max_tokens", 8000))

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    agent = _make_text_agent_token_limit(_BODY_TEXT, 100000)

    with pytest.raises(RuntimeError, match="Model token limit"):
        await structured_llm.run_agent_text(agent, "sys", "user")

    assert build_calls == [], "达 cap 无法提升，不应重建 agent 空转"
    assert trace_recorder[0]["attempts"] == 1
    assert trace_recorder[0]["status"] == "error"
    assert "Model token limit (100000)" in trace_recorder[0]["error"]


@pytest.mark.anyio
async def test_run_agent_text_token_limit_shares_upgrade_rounds_with_guard(trace_recorder, monkeypatch):
    """轮次计数合并语义：首轮异常提档（16384→32768）与后续正文空提档（32768→65536）
    共享「最多 2 轮」——第三轮仍空正文即停（attempts=3），不再继续提档空转。"""
    build_calls = []

    def fake_build(cfg, max_tokens=8000, validate_fn=None, retries=2, temperature=None,
                   trace_stage="", trace_gate_name="", model_name=None, reasoning_effort=None,
                   protocol=None, output_schema=None):
        build_calls.append({"max_tokens": max_tokens})
        # 重建 fake 不再抛异常：空正文 + 思维链，走既有正文空提档链
        return _make_text_agent("", True, max_tokens)

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    agent = _make_text_agent_mixed_overflow(16384)

    out = await structured_llm.run_agent_text(agent, "sys", "user")

    assert out == "", "提档轮次耗尽后按空串正常返回（与既有护栏语义一致）"
    assert [c["max_tokens"] for c in build_calls] == [32768, 65536], \
        "异常提档与正文空提档共享最多 2 次提档"
    assert trace_recorder[0]["attempts"] == 3
    assert trace_recorder[0]["status"] == "ok"


@pytest.mark.anyio
async def test_run_agent_stream_token_limit_exception_upgrades_and_recovers(trace_recorder, monkeypatch):
    """流式：首轮下发一段思考后抛 token 超限异常 → notice 透出新预算 →
    提档轮 thinking 静默、正文下发。"""
    build_calls = []

    def fake_build(cfg, max_tokens=8000, validate_fn=None, retries=2, temperature=None,
                   trace_stage="", trace_gate_name="", model_name=None, reasoning_effort=None,
                   protocol=None, output_schema=None):
        build_calls.append({"max_tokens": max_tokens})
        return _make_stream_agent(
            [[_thinking_delta("提档轮的思考不应转发"), _text_delta(_BODY_TEXT)]],
            max_tokens,
        )

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    agent = _make_stream_agent_token_limit(_BODY_TEXT, 16384)

    chunks = [c async for c in structured_llm.run_agent_stream(agent, "sys", "user")]

    assert chunks == [
        ("thinking", _THINKING_TEXT),
        ("notice", _TOKEN_LIMIT_NOTICE_BODY.format(budget=16384, new_budget=32768)),
        ("text", _BODY_TEXT),
    ], "异常提档重发前下发 notice，提档轮 thinking 静默、正文只下一遍"
    assert build_calls[0]["max_tokens"] == 32768
    assert trace_recorder[0]["attempts"] == 2
    assert trace_recorder[0]["status"] == "ok"


@pytest.mark.anyio
async def test_run_agent_stream_token_limit_exception_at_cap_fails_explicitly(trace_recorder, monkeypatch):
    """流式 cap（100000）起跑同异常 → 无 notice、不重建 agent、异常显式失败。"""
    build_calls = []

    def fake_build(cfg, **kwargs):
        build_calls.append(kwargs)
        return _make_stream_agent([[_text_delta(_BODY_TEXT)]], kwargs.get("max_tokens", 8000))

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    agent = _make_stream_agent_token_limit(_BODY_TEXT, 100000)

    with pytest.raises(RuntimeError, match="Model token limit"):
        [c async for c in structured_llm.run_agent_stream(agent, "sys", "user")]

    assert build_calls == [], "达 cap 无法提升，不应重建 agent 空转"
    assert trace_recorder[0]["attempts"] == 1
    assert trace_recorder[0]["status"] == "error"
# ---------------------------------------------------------------------------
# 不设限模式（C-BUDGET@3）：max_tokens=None = 不传参数，护栏无参数可提档
# ---------------------------------------------------------------------------

_UNLIMITED_HINT_FRAGMENT = "当前为不设限模式，模型已达硬输出上限"


@pytest.mark.anyio
async def test_run_agent_text_unlimited_mode_empty_body_no_upgrade(trace_recorder, monkeypatch):
    """None 模式：首轮空正文 + 思维链 → 无参数可提档，不重建 agent，
    空串正常返回（调用方兜底显式失败），attempts=1。"""
    build_calls = []

    def fake_build(cfg, **kwargs):
        build_calls.append(kwargs)
        return _make_text_agent(_BODY_TEXT, False, kwargs.get("max_tokens"))

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    agent = _make_text_agent("", True, None)

    out = await structured_llm.run_agent_text(agent, "sys", "user")

    assert out == "", "不设限模式正文空不提档，空串返回走调用方既有兜底"
    assert build_calls == [], "None 预算无参数可提档，不应重建 agent"
    assert trace_recorder[0]["attempts"] == 1
    assert trace_recorder[0]["status"] == "ok"


@pytest.mark.anyio
async def test_run_agent_text_unlimited_mode_token_limit_fails_with_hint(trace_recorder, monkeypatch):
    """None 模式：length 异常（finish_reason=length 实测形态，N 来自模型/网关硬上限）
    → 直接既有失败路径，异常文案追加设置建议（C-BUDGET@3），不重建 agent。"""
    build_calls = []

    def fake_build(cfg, **kwargs):
        build_calls.append(kwargs)
        return _make_text_agent(_BODY_TEXT, False, kwargs.get("max_tokens"))

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    agent = _make_text_agent("", True, None)
    state = {"first": True}

    async def run(prompt, instructions=None):
        if state["first"]:
            state["first"] = False
            raise _token_limit_error(65536)
        return _FakeResult(_BODY_TEXT, False)

    agent.run = run

    with pytest.raises(RuntimeError) as exc_info:
        await structured_llm.run_agent_text(agent, "sys", "user")

    message = str(exc_info.value)
    assert "Model token limit (65536)" in message, "原异常文案保留（既有失败路径）"
    assert _UNLIMITED_HINT_FRAGMENT in message, "失败文案追加设置建议（C-BUDGET@3）"
    assert "script_max_tokens" in message
    assert build_calls == [], "None 预算无参数可提档，不应重建 agent"
    assert trace_recorder[0]["attempts"] == 1
    assert trace_recorder[0]["status"] == "error"


@pytest.mark.anyio
async def test_run_agent_stream_unlimited_mode_empty_body_no_upgrade(trace_recorder, monkeypatch):
    """None 模式流式：首轮思考无正文 → 不提档、无 notice、流式正常结束
    （调用方兜底显式失败），attempts=1。"""
    build_calls = []

    def fake_build(cfg, **kwargs):
        build_calls.append(kwargs)
        return _make_stream_agent([[_text_delta(_BODY_TEXT)]], kwargs.get("max_tokens"))

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    agent = _make_stream_agent([[_thinking_delta(_THINKING_TEXT)]], None)

    chunks = [c async for c in structured_llm.run_agent_stream(agent, "sys", "user")]

    assert chunks == [("thinking", _THINKING_TEXT)], "无 notice、不重建，流式正常结束"
    assert build_calls == []
    assert trace_recorder[0]["attempts"] == 1
    assert trace_recorder[0]["status"] == "ok"


@pytest.mark.anyio
async def test_run_agent_stream_unlimited_mode_token_limit_fails_with_hint(trace_recorder, monkeypatch):
    """None 模式流式：首轮下发思考后抛 length 异常 → 无 notice 提档，异常冒出且
    文案追加设置建议（C-BUDGET@3）。"""
    build_calls = []

    def fake_build(cfg, **kwargs):
        build_calls.append(kwargs)
        return _make_stream_agent([[_text_delta(_BODY_TEXT)]], kwargs.get("max_tokens"))

    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    agent = _make_stream_agent([[_thinking_delta(_THINKING_TEXT)]], None)

    def iter_first_round_explodes(prompt, instructions=None):
        # N=65536 来自模型/网关硬上限（与 agent._max_tokens=None 无关）
        nodes = [_ExplodingStreamNode(
            [_thinking_delta(_THINKING_TEXT)],
            _token_limit_error(65536),
        )]
        return _AsyncStreamCM(nodes)

    agent.iter = iter_first_round_explodes

    with pytest.raises(RuntimeError) as exc_info:
        [c async for c in structured_llm.run_agent_stream(agent, "sys", "user")]

    message = str(exc_info.value)
    assert "Model token limit (65536)" in message, "原异常文案保留（既有失败路径）"
    assert _UNLIMITED_HINT_FRAGMENT in message, "失败文案追加设置建议（C-BUDGET@3）"
    assert "script_max_tokens" in message
    assert build_calls == []
    assert trace_recorder[0]["attempts"] == 1
    assert trace_recorder[0]["status"] == "error"