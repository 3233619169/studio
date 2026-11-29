# -*- coding: utf-8 -*-
"""流式死流检测 + 剧本生成总时长兜底单测（C-IDLE-TIMEOUT@1 / C-TOTAL-BUDGET@1）。

C-IDLE-TIMEOUT@1（server/core/structured_llm.py::run_agent_stream）：
- fake agent 慢流（网关断流形态：chunk 停止但 HTTP 连接不关）→ 空闲超时 RuntimeError，
  文案与契约逐字一致；死流前的正常 chunk 照常透传；
- 正常快流（单 chunk 间隔贴近但不超空闲上限）事件序列与内容逐字节一致（零事件语义变化），
  正常收尾 status=ok；
- 超时路径底层 stream 的 async with 清理必达（__aexit__）、trace status=error。

C-TOTAL-BUDGET@1（server/routers/script.py draft/refine sse_generator）：
- SSE 总时长超限 → 循环体首行检查触发 break，停止模型迭代（后续 chunk 不再消费），
  走既有显式失败路径：SSE error 事件文案逐字、done payload ok=False、不落盘/不覆盖旧稿。

mock 约定与既有 test_structured_llm_overflow.py 同源：fake agent 属性面、llm_trace
begin/finish 替换为内存记录、ModelRequestNode 子类下发预置事件；路由级测试直接调用
路由函数消费 StreamingResponse.body_iterator，db 路径重定向到 tmp（不碰真实 .studio）。
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from pydantic_ai._agent_graph import ModelRequestNode
from pydantic_ai.messages import (
    PartDeltaEvent,
    TextPartDelta,
    ThinkingPartDelta,
)

from server.core import structured_llm
from server.routers import script as script_router
from server.services import script_service
from tests._stage_runner import run_stage_events

_IDLE_TIMEOUT_ERR = "模型流中断：超过 {n} 秒没有任何新内容（网关可能已断流），请重试"

# 溢出护栏只读取 cfg 作为重建参数透传，SimpleNamespace 即满足属性面（与既有样板同源）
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
    """原语读取的 fake agent 属性面（与既有样板同源）。"""
    agent.model = SimpleNamespace(model_name="fake-model")
    agent._text_validate_fn = None
    agent._last_errors = []
    agent._trace_stage = "script_draft_stream"
    agent._trace_gate_name = "output_validate"
    agent._cfg = _CFG_STUB
    agent._max_tokens = budget
    agent._temperature = None
    agent._model_name = None
    agent.retries = 2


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


class _FastNode(ModelRequestNode):
    """正常快流节点：stream 下发预置事件序列后正常收尾（StopAsyncIteration）。"""

    def __init__(self, events):
        self._events = events

    def stream(self, ctx):
        return _AsyncStreamCM(self._events)


class _StallingStreamCM:
    """预置事件下发完后挂起远超空闲上限的 stream CM（网关断流死流形态：连接未关）。"""

    def __init__(self, events, stall_delay=1.0):
        self._events = list(events)
        self._stall_delay = stall_delay
        self.exited = False
        self.ctx = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.exited = True
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._events:
            # 断流形态：后续 chunk 永远不来，仅挂起等待；wait_for 先超时取消本协程
            await asyncio.sleep(self._stall_delay)
        return self._events.pop(0)


class _DeadStreamNode(ModelRequestNode):
    """死流节点：事件耗尽后无限挂起（断流但连接未关闭）。"""

    def __init__(self, events, stall_delay=1.0):
        self._cm = _StallingStreamCM(events, stall_delay)

    def stream(self, ctx):
        return self._cm


def _thinking_delta(text):
    return PartDeltaEvent(index=0, delta=ThinkingPartDelta(content_delta=text))


def _text_delta(text):
    return PartDeltaEvent(index=0, delta=TextPartDelta(content_delta=text))


def _make_stream_agent(nodes, budget):
    """流式 fake agent：iter() 返回一轮节点序列。"""
    agent = SimpleNamespace()
    _install_agent_attributes(agent, budget)

    def iter(prompt, instructions=None):
        return _AsyncStreamCM(nodes)

    agent.iter = iter
    return agent


# ---------------------------------------------------------------------------
# C-IDLE-TIMEOUT@1：流式死流检测
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_run_agent_stream_dead_stream_raises_idle_timeout(trace_recorder, monkeypatch):
    """网关断流死流：chunk 正常下发后长时间零新事件 → 空闲超时 RuntimeError，文案逐字。"""
    monkeypatch.setattr(structured_llm, "STREAM_IDLE_TIMEOUT", 0.05)
    dead_node = _DeadStreamNode([_thinking_delta("思考铺垫...")], stall_delay=1.0)
    agent = _make_stream_agent([dead_node], budget=8000)

    got = []
    with pytest.raises(RuntimeError) as exc_info:
        async for kind, chunk in structured_llm.run_agent_stream(agent, "sys", "user"):
            got.append((kind, chunk))

    assert str(exc_info.value) == _IDLE_TIMEOUT_ERR.format(n=int(structured_llm.STREAM_IDLE_TIMEOUT)), \
        "超时 RuntimeError 文案与 C-IDLE-TIMEOUT@1 契约逐字一致"
    assert got == [("thinking", "思考铺垫...")], "死流前的正常 chunk 照常透传"
    assert dead_node._cm.exited, "超时路径底层 stream 的 async with 清理必达"
    assert trace_recorder[0]["status"] == "error", "异常沿既有失败路径，trace status=error"
    assert "模型流中断" in trace_recorder[0]["error"]


@pytest.mark.anyio
async def test_run_agent_stream_fast_flow_events_byte_identical(trace_recorder, monkeypatch):
    """正常快流（单 chunk 间隔贴近但不超空闲上限）事件序列与内容逐字节一致，正常收尾。"""
    monkeypatch.setattr(structured_llm, "STREAM_IDLE_TIMEOUT", 0.05)
    fast_node = _FastNode([
        _thinking_delta("先想一步"),
        _text_delta("第一"),
        _text_delta("段正文"),
    ])
    agent = _make_stream_agent([fast_node], budget=8000)

    got = []
    async for kind, chunk in structured_llm.run_agent_stream(agent, "sys", "user"):
        got.append((kind, chunk))
        await asyncio.sleep(0.03)  # 贴近上限的正常网络节奏，单次等待绝不超限

    assert got == [("thinking", "先想一步"), ("text", "第一"), ("text", "段正文")], \
        "正常流零事件语义变化（yield 序列逐字节一致）"
    assert trace_recorder[0]["status"] == "ok"
    assert trace_recorder[0]["attempts"] == 1
    assert trace_recorder[0]["raw_output"] == "第一段正文", "raw_output 只含 text chunk 口径"


# ---------------------------------------------------------------------------
# C-TOTAL-BUDGET@1：剧本生成/精修总时长兜底
# ---------------------------------------------------------------------------


def _parse_sse(raw_text):
    events = []
    for block in raw_text.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        name, data = "", None
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line[len("event:"):].strip()
            elif line.startswith("data:"):
                data = json.loads(line[len("data:"):].strip())
        events.append({"event": name, "data": data})
    return events


def _consume_stream(resp):
    async def _run():
        chunks = []
        async for raw in resp.body_iterator:
            chunks.append(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw))
        return _parse_sse("".join(chunks))

    return asyncio.run(_run())


def _first(events, name):
    return next(data for event, data in events if event == name)


def _patch_total_timeout(tmp_path, monkeypatch, project_dir):
    """路由级公共隔离：项目目录解析、总上限、db 路径全部指向 tmp。"""
    monkeypatch.setattr(script_router, "get_active_project_dir", lambda name=None: str(project_dir))
    monkeypatch.setattr(script_service, "SCRIPT_STREAM_TOTAL_TIMEOUT", 0.05)
    monkeypatch.setattr("server.core.db.get_default_db_path", lambda: str(tmp_path / "studio.db"))


def _make_fake_run_stream(consumed, chunks):
    """fake run_agent_stream：产出 chunks 前两个（第二个前越过总上限），第三个不可达。"""

    async def fake_run_stream(agent, sys_prompt, user_prompt):
        yield ("text", chunks[0])
        await asyncio.sleep(0.4)  # 累计耗时远超 patched 总上限
        yield ("text", chunks[1])  # 循环体首行检查在拿到它之后触发超限 break
        consumed["third"] = True
        yield ("text", chunks[2])  # 不可达：break 后停止模型迭代

    return fake_run_stream


def test_script_draft_total_timeout_breaks_to_explicit_failure(tmp_path, monkeypatch):
    """draft SSE 总时长超限 → 停止模型迭代，走既有显式失败路径（error 事件、done ok=False、不落盘）。"""
    project_dir = tmp_path / "drama_draft_timeout"
    (project_dir / "chapters").mkdir(parents=True)
    (project_dir / "chapters" / "ch-001.txt").write_text("第一集的原文内容。", encoding="utf-8")
    _patch_total_timeout(tmp_path, monkeypatch, project_dir)

    def fake_build(cfg, **kwargs):
        return SimpleNamespace()

    consumed = {"third": False}
    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    monkeypatch.setattr(
        structured_llm, "run_agent_stream",
        _make_fake_run_stream(consumed, ["第一段正文", "第二段正文", "第三段正文"]),
    )

    events, _result, _job = asyncio.run(
        run_stage_events("script_generation", {"project": str(project_dir), "ep": 1})
    )
    names = [n for n, _ in events]

    assert "request_started" in names and "request_finished" in names and "error" in names
    assert "done" not in names, "失败终态只能有一个 error，不得再补 done"
    expected_msg = (
        f"第 1 章剧本生成总时长超过 {int(script_service.SCRIPT_STREAM_TOTAL_TIMEOUT)} 秒仍未完成"
        "（模型思考输出过长），建议：把设置里的思考档位调低，或改用思考更省的模型后重试"
    )
    err = _first(events, "error")
    assert err["stage"] == "script_draft"
    assert err["error"] == expected_msg, "draft 超限 error 文案与 C-TOTAL-BUDGET@1 契约逐字一致"
    assert err["ok"] is False
    assert consumed["third"] is False, "总时长超限 break 后停止模型迭代，后续 chunk 不再消费"
    assert not (project_dir / "scripts" / "ch-001.md").exists(), "总时长兜底失败不落盘"


def test_script_refine_total_timeout_breaks_to_explicit_failure(tmp_path, monkeypatch):
    """refine SSE 总时长超限 → 同式 break + 既有显式失败路径，旧稿不被覆盖。"""
    project_dir = tmp_path / "drama_refine_timeout"
    scripts_dir = project_dir / "scripts"
    scripts_dir.mkdir(parents=True)
    old_content = "## 第 1 章\n\n【场景】大殿 · 日 · 内\n\n陆沉：旧稿正文。"
    (scripts_dir / "ch-001.md").write_text(old_content, encoding="utf-8")
    _patch_total_timeout(tmp_path, monkeypatch, project_dir)

    def fake_build(cfg, **kwargs):
        return SimpleNamespace()

    consumed = {"third": False}
    monkeypatch.setattr(structured_llm, "build_text_agent", fake_build)
    monkeypatch.setattr(
        structured_llm, "run_agent_stream",
        _make_fake_run_stream(consumed, ["精修第一段", "精修第二段", "精修第三段"]),
    )

    events, _result, _job = asyncio.run(
        run_stage_events("script_refine", {"project": str(project_dir), "ep": 1, "notes": "润色对白"})
    )
    names = [n for n, _ in events]

    assert "request_started" in names and "request_finished" in names and "error" in names
    assert "done" not in names
    expected_msg = (
        f"第 1 章剧本精修总时长超过 {int(script_service.SCRIPT_STREAM_TOTAL_TIMEOUT)} 秒仍未完成"
        "（模型思考输出过长），建议：把设置里的思考档位调低，或改用思考更省的模型后重试"
    )
    err = _first(events, "error")
    assert err["stage"] == "script_draft"
    assert err["error"] == expected_msg, "refine 超限 error 文案与 C-TOTAL-BUDGET@1 契约逐字一致"
    assert err["ok"] is False
    assert consumed["third"] is False, "总时长超限 break 后停止模型迭代，后续 chunk 不再消费"
    assert (scripts_dir / "ch-001.md").read_text(encoding="utf-8") == old_content, "精修超限失败不覆盖旧稿"