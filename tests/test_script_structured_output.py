# -*- coding: utf-8 -*-
"""剧本结构化输出（tool-call 模式）单测（C-SCHEMA@1 / C-OUTMODE@1 / C-VALIDATE@1 / C-STREAM@1）。

覆盖四块（付费红线：全部用 fake/FunctionModel 替身模拟 PydanticAI 通道，不触达真实网关）：
1. ScriptDraftSchema 校验（C-SCHEMA@1）：合法稿放行；内容级违规以 draft_to_text
   两段式口径报错；枚举与 mark 白名单由 Pydantic 第 0 层拦截——未知 type 与
   白名单外 mark 在 tool 模式下结构性不可表达；mark/tone 进字段面（T1-R1），
   模型输出的口型注/语气注不再被静默丢弃（心声台词不退化为张嘴台词）。
2. output_mode 接线（C-OUTMODE@1）：config 默认 tool；build_text_agent 在
   responses 协议下构造 output_type=schema，text/缺省保持 output_type=str，
   chat 协议忽略 schema 并告警；溢出提档重建保留 output_schema；
   script_output_mode 未知值回退 text 并告警。输出预算默认不设限
   （C-BUDGET@3：script_max_tokens=None 不传参数；显式设值 >0 保留护栏）。
3. validator pydantic 适配（C-VALIDATE@1，FunctionModel 走真实 agent graph）：
   tool-call 输出经 schema 验证为实例 → output_validator dump 回 JSON 文本 →
   DraftRenderValidator 拼装（rendered 为剧本正文）；运行原语对结构化输出的
   溢出护栏不误提档（final 产物判定）；run_agent_text 返回 JSON 文本形态；
   spark-x2.6 未走 function_call、把整稿 JSON 当普通文本输出的实测形态
   （T3 端到端实证）下，流式层抑制 TextPartDelta 的 text 下发（tool 模式），
   text 模式对照照常逐块下发。
4. 端点接线（C-STREAM@1）：SSE 首事件 mode 字段（tool/text/未知值回退）；
   tool 模式 fake 流无 text 事件（JSON 参数增量不下发）；精修通道恒 text。
5. 提示词 ↔ schema 一致性（C-PROMPT-ALIGN@1）：净稿（v3 单一模式）
   的返回结构与硬规则不再要求 summary/episode_intent/场景七字段/hook.type，
   hook 示例与口径为 question/trigger 双键；episode_intent 创作语义转为对
   beats 的语义指令；整稿 draft 模板遗留不动。
"""
import copy
import json
import logging
import os
import sys

import pytest
from pydantic import ValidationError
from pydantic_ai.messages import ModelResponse, TextPart, ThinkingPart, ToolCallPart
from pydantic_ai.models.function import DeltaThinkingPart, DeltaToolCall, FunctionModel
from pydantic_ai.models.openai import OpenAIResponsesModel

# scripts/ 构件（draft_to_text / script_draft_schema）导入保险：与 server 侧入口的
# sys.path 注入做法一致，必须先注入再 import

from studio_core import draft_to_text  # noqa: E402
from studio_core import prompt_rules  # noqa: E402
from studio_core import script_draft_schema  # noqa: E402
from server.config import ModelsConfig, StudioConfig
from server.core import structured_llm
from server.routers import script as script_router
from tests._stage_runner import run_stage_events

_SCRIPT_MODEL = "DeepSeek-V4.1-Flash"
_TEXT_MODEL = "mock-text-model"

# 模型 raw 输出的动作正文（约 45 字/句 × 48 ≈ 2160 字，与 test_script_stream_channel
# 同口径：足量越过生成通道字数下限——无计划文件时按缺省口径派生）
_ACTION_TEXT = "张超横剑挡在古神塔前，玄光与塔身黑雾轰然相撞，气浪掀翻半面石阶，他借冲击后撤三步稳住身形。" * 48

_VALID_DRAFT = {
    "title": "古神塔之影",
    "scenes": [
        {
            "name": "古神塔前",
            "beats": [
                {"type": "action", "text": _ACTION_TEXT},
                # 心声台词带口型注/语气注（T1-R1 端到端回归覆盖：tool 模式下
                # mark/tone 不再被 schema 静默丢弃，拼装正文须含心声前缀）
                {"type": "dialogue", "speaker": "张超", "text": "今夜塔门不开，谁也别想过桥。",
                 "mark": "心声", "tone": "压低声音"},
            ],
        }
    ],
    "hook": {"question": "塔顶的黑影究竟是什么？", "trigger": "古神塔在午夜再度亮起"},
}
_VALID_RAW_JSON = json.dumps(_VALID_DRAFT, ensure_ascii=False)
_RENDERED_BODY = draft_to_text.draft_json_to_script_text(_VALID_RAW_JSON, 1)[0]


def _draft() -> dict:
    return copy.deepcopy(_VALID_DRAFT)


def _expect_schema_error(payload: dict, fragment: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        script_draft_schema.ScriptDraftSchema.model_validate(payload)
    assert fragment in str(exc_info.value), \
        f"违规文案须与 draft_to_text 两段式口径一字不差：{fragment}"


def _responses_cfg() -> StudioConfig:
    return StudioConfig(
        api_base="https://maas-api.cn-huabei-1.xf-yun.com/v2",
        api_key="mock-gateway-key",
        models=ModelsConfig(text=_TEXT_MODEL, script=_SCRIPT_MODEL),
        script_protocol="openai_responses",
    )


@pytest.fixture
def trace_spy(monkeypatch):
    """llm_trace 三件套替换为内存记录：真实运行原语（FunctionModel graph）零落盘。"""
    finished = []
    monkeypatch.setattr(structured_llm.llm_trace, "begin", lambda stage, model, **kw: "0" * 32)
    monkeypatch.setattr(structured_llm.llm_trace, "finish", lambda tid, **kw: finished.append(dict(kw)))
    monkeypatch.setattr(structured_llm.llm_trace, "attach_gate", lambda *args, **kwargs: None)
    return finished


def _patch_function_responses_model(monkeypatch):
    """OpenAIResponsesModel → FunctionModel 工厂：build_text_agent 真实构造
    （含 output_validator 注册与 schema 约束），模型层用 tool-call 输出替身。
    非流式（ThinkingPart + ToolCallPart）与流式（DeltaThinkingPart/DeltaToolCall
    分块增量）双形态模拟真实通道；tool_name 动态取自 info.output_tools。"""

    def _tool_name(info):
        return info.output_tools[0].name if info.output_tools else "final_result"

    def logic(messages, info):
        return ModelResponse(parts=[
            ThinkingPart(content="先想清楚结构再动笔"),
            ToolCallPart(tool_name=_tool_name(info), args=_VALID_RAW_JSON),
        ])

    async def stream_logic(messages, info):
        # 增量形态贴近真实通道：思考（part 0）与 tool 参数（part 1）各自独立
        # vendor index（共用 index 会被 parts manager 判为对 ThinkingPart 应用
        # tool delta 而拒绝）；tool 参数 JSON 分两块增量——正是「不得作为 text
        # 事件下发」断言的对象
        yield {0: DeltaThinkingPart(content="先想清楚")}
        yield {0: DeltaThinkingPart(content="结构再动笔")}
        half = len(_VALID_RAW_JSON) // 2
        yield {1: DeltaToolCall(name=_tool_name(info), json_args=_VALID_RAW_JSON[:half])}
        yield {1: DeltaToolCall(json_args=_VALID_RAW_JSON[half:])}

    monkeypatch.setenv("PYDANTIC_AI_NO_BANNER", "1")
    monkeypatch.setattr(
        structured_llm, "OpenAIResponsesModel",
        lambda model_name, provider=None: FunctionModel(logic, stream_function=stream_logic),
    )


def _patch_text_output_responses_model(monkeypatch):
    """spark-x2.6 端到端实证形态（T3）：网关下发 tools+tool_choice 后模型未走
    function_call，而是把整稿 JSON 当普通文本输出（T3 trace：raw_output 为纯文本
    JSON、无 tool_calls，JSON 增量经文本路径漏出为 2352 个 SSE text 事件）。
    模型层替身：思考增量 + 纯字符串 JSON 增量（FunctionModel 对 str item 经
    handle_text_delta 产生 TextPartDelta 事件）；PydanticAI auto 输出模式的文本
    解析兜底按 schema 校验为实例——流式层须抑制 TextPartDelta 的 text 下发
    （C-STREAM@1），final 产物校验链路照常。"""

    def logic(messages, info):
        return ModelResponse(parts=[
            ThinkingPart(content="先想清楚结构再动笔"),
            TextPart(content=_VALID_RAW_JSON),
        ])

    async def stream_logic(messages, info):
        yield {0: DeltaThinkingPart(content="先想清楚")}
        yield {0: DeltaThinkingPart(content="结构再动笔")}
        half = len(_VALID_RAW_JSON) // 2
        yield _VALID_RAW_JSON[:half]
        yield _VALID_RAW_JSON[half:]

    monkeypatch.setenv("PYDANTIC_AI_NO_BANNER", "1")
    monkeypatch.setattr(
        structured_llm, "OpenAIResponsesModel",
        lambda model_name, provider=None: FunctionModel(logic, stream_function=stream_logic),
    )


# ---------------------------------------------------------------------------
# 1) ScriptDraftSchema 校验（C-SCHEMA@1）
# ---------------------------------------------------------------------------

def test_schema_accepts_valid_draft():
    model = script_draft_schema.ScriptDraftSchema.model_validate(_VALID_DRAFT)
    dumped = model.model_dump()
    assert sorted(dumped) == ["hook", "scenes", "title"], \
        "传输形态保持最小：不含 schema_version 与台账键"
    assert sorted(dumped["scenes"][0]) == ["beats", "name"]
    assert sorted(dumped["scenes"][0]["beats"][0]) == ["mark", "speaker", "text", "tone", "type"]
    assert sorted(dumped["hook"]) == ["question", "trigger"]
    # schema 实例 dump 与 draft_to_text 拼装链路无缝衔接（两源一致性）
    text, warnings = draft_to_text.draft_json_to_script_text(
        json.dumps(dumped, ensure_ascii=False), 1)
    assert text == _RENDERED_BODY and warnings == []


def test_schema_rejects_empty_title():
    _expect_schema_error(
        _draft() | {"title": "  "},
        "整稿 JSON 缺少 title（本章标题）：请在顶层补上非空字符串 title",
    )


def test_schema_rejects_missing_scenes():
    _expect_schema_error(
        _draft() | {"scenes": []},
        "整稿 JSON 缺少 scenes（场次列表）或 scenes 为空",
    )


def test_schema_rejects_scene_missing_name():
    payload = _draft()
    payload["scenes"][0]["name"] = ""
    _expect_schema_error(
        payload, "第 1 个场景缺少 name（场景名）：请给该场景补上非空字符串 name")


def test_schema_rejects_scene_missing_beats():
    payload = _draft()
    payload["scenes"][0]["beats"] = []
    _expect_schema_error(payload, "缺少 beats（逐拍列表）或 beats 为空")


def test_schema_rejects_dialogue_without_speaker():
    payload = _draft()
    payload["scenes"][0]["beats"][1]["speaker"] = ""
    _expect_schema_error(
        payload,
        "第 1 个场景（古神塔前）第 2 拍是对白（dialogue）但缺少 speaker（说话人）：请补上角色名",
    )


def test_schema_rejects_dialogue_without_text():
    payload = _draft()
    payload["scenes"][0]["beats"][1]["text"] = ""
    _expect_schema_error(
        payload,
        "第 1 个场景（古神塔前）第 2 拍是对白（dialogue）但缺少 text（台词内容）：请补上台词",
    )


def test_schema_rejects_action_without_text():
    payload = _draft()
    payload["scenes"][0]["beats"][0]["text"] = ""
    _expect_schema_error(
        payload,
        "第 1 个场景（古神塔前）第 1 拍是动作（action）但缺少 text（动作描述）：请补上动作内容",
    )


def test_schema_rejects_hook_both_empty():
    _expect_schema_error(
        _draft() | {"hook": {"question": "", "trigger": ""}},
        "hook 的 question（留给观众的悬念）与 trigger（下一章触发点）都为空",
    )


def test_schema_rejects_unknown_beat_type():
    # 枚举约束（R2 验收）：未知 type 在 Pydantic 字段层直接拦截——tool-call 模式下
    # JSON Schema 的 enum 使其在生成期不可表达
    payload = _draft()
    payload["scenes"][0]["beats"][0]["type"] = "voiceover"
    with pytest.raises(ValidationError) as exc_info:
        script_draft_schema.ScriptDraftSchema.model_validate(payload)
    assert "Input should be 'action' or 'dialogue'" in str(exc_info.value)


def test_schema_keeps_mark_and_tone():
    # T1-R1 回归修复：mark/tone 进 schema 字段面——模型按 prompt_rules 的 mark/tone
    # 分工输出的口型注/语气注如实进入 dump 与拼装（心声台词不退化为张嘴台词）
    payload = _draft()
    payload["scenes"][0]["beats"][1]["mark"] = "心声"
    payload["scenes"][0]["beats"][1]["tone"] = "压低声音"
    model = script_draft_schema.ScriptDraftSchema.model_validate(payload)
    beat = model.model_dump()["scenes"][0]["beats"][1]
    assert beat["mark"] == "心声" and beat["tone"] == "压低声音", "dump 须保留 mark/tone 两字段"
    # 拼装链路端到端：口型注前缀与语气注后缀如实出现在剧本正文
    text, warnings = draft_to_text.draft_json_to_script_text(
        json.dumps(model.model_dump(), ensure_ascii=False), 1)
    assert warnings == []
    assert "（心声）张超（压低声音）：" in text, "心声台词拼行必须带口型注与语气注"


def test_schema_rejects_mark_outside_whitelist():
    # mark 白名单 Literal（T1-R1）：白名单外值生成期结构性不可表达——
    # 「咬牙」是读法不是口型（应写进 tone）；「内心独白」是近义写法（模型必须
    # 输出白名单原词「心声」，与 prompt_rules 教的口径一致）
    for bad_mark in ("咬牙", "内心独白"):
        payload = _draft()
        payload["scenes"][0]["beats"][1]["mark"] = bad_mark
        with pytest.raises(ValidationError) as exc_info:
            script_draft_schema.ScriptDraftSchema.model_validate(payload)
        assert "Input should be" in str(exc_info.value), \
            f"白名单外 mark「{bad_mark}」必须被 Pydantic 枚举层拒绝"


def test_schema_beat_mark_tone_defaults_compatible():
    # 缺省空串兼容：不带 mark/tone 的既有整稿用例零改动可用（构造时移除两字段，
    # 与 _VALID_DRAFT 增补注解前的既有形态一致），
    # 空 mark 在拼装层 normalize_dialogue_annotation 直接放行
    payload = _draft()
    for beat in payload["scenes"][0]["beats"]:
        beat.pop("mark", None)
        beat.pop("tone", None)
    model = script_draft_schema.ScriptDraftSchema.model_validate(payload)
    for beat in model.model_dump()["scenes"][0]["beats"]:
        assert beat["mark"] == "" and beat["tone"] == ""


# ---------------------------------------------------------------------------
# 2) output_mode 接线（C-OUTMODE@1）
# ---------------------------------------------------------------------------

def test_studio_config_default_output_mode():
    assert StudioConfig().script_output_mode == "tool", "C-OUTMODE@1 默认 tool"
    assert StudioConfig(script_output_mode="text").script_output_mode == "text", \
        "text 应急回退可经配置表达"


def test_studio_config_default_script_max_tokens():
    # C-BUDGET@3 不设限语义（替换 C-BUDGET@2 设大值路线）：None = 不传 max_tokens
    # 参数（探针实证 Responses 通道不传该参数 3772 token 自然完成，行业主流对长文
    # 创作默认不传）；>0 = 显式上限（保留给需要硬上限的场合）
    assert StudioConfig().script_max_tokens is None


def test_build_text_agent_tool_mode_wires_schema():
    agent = structured_llm.build_text_agent(
        _responses_cfg(), model_name=_SCRIPT_MODEL,
        output_schema=script_draft_schema.ScriptDraftSchema,
    )
    assert isinstance(agent.model, OpenAIResponsesModel), "schema 接线须在 responses 协议下"
    assert agent.output_type is script_draft_schema.ScriptDraftSchema, \
        "output_schema 构造为 tool-call 结构化输出（PydanticAI 默认 tool-call 模式）"
    assert agent._output_schema_cls is script_draft_schema.ScriptDraftSchema, \
        "output_schema 挂载（_output_schema_cls，避开 PydanticAI 内部 _output_schema）供提档重建沿用"
    assert agent._protocol == "openai_responses"


def test_build_text_agent_text_mode_keeps_str():
    agent = structured_llm.build_text_agent(_responses_cfg(), model_name=_SCRIPT_MODEL)
    assert agent.output_type is str, "不传 output_schema 保持 output_type=str 现状"
    assert agent._output_schema_cls is None, "未传 schema 时挂载为 None"


def test_build_text_agent_ignores_schema_on_chat_protocol(caplog):
    # Chat 通道未实证 tool-call 生效（探针只覆盖 Responses）：忽略 schema 保持纯文本，
    # 并告警提示约束未生效（不静默丢弃）
    cfg = StudioConfig(
        api_base="https://mock.invalid/v1", api_key="mock-gateway-key",
        models=ModelsConfig(text=_TEXT_MODEL), script_protocol="openai_chat",
    )
    with caplog.at_level(logging.WARNING, logger="server.core.structured_llm"):
        agent = structured_llm.build_text_agent(
            cfg, output_schema=script_draft_schema.ScriptDraftSchema)
    assert agent.output_type is str, "chat 协议下忽略 schema 保持 output_type=str"
    assert agent._output_schema_cls is script_draft_schema.ScriptDraftSchema, \
        "入参原样挂载（生效与否由 output_type 反映）"
    assert any("output_schema" in r.message for r in caplog.records), "schema 被忽略须告警"


def test_rebuild_agent_for_upgrade_keeps_output_schema():
    agent = structured_llm.build_text_agent(
        _responses_cfg(), model_name=_SCRIPT_MODEL,
        output_schema=script_draft_schema.ScriptDraftSchema,
    )
    rebuilt = structured_llm._rebuild_agent_for_upgrade(agent, 100000)
    assert rebuilt.output_type is script_draft_schema.ScriptDraftSchema, \
        "溢出提档重建须保留 output_schema（C-OUTMODE@1）"
    assert isinstance(rebuilt.model, OpenAIResponsesModel), "提档重建同时保留 responses 协议"
    assert rebuilt._max_tokens == 100000


def test_script_output_mode_normalization(caplog):
    assert script_router._script_output_mode(StudioConfig(script_output_mode="tool")) == "tool"
    assert script_router._script_output_mode(StudioConfig(script_output_mode="text")) == "text"
    assert script_router._script_output_mode(StudioConfig(script_output_mode=" tool ")) == "tool"
    assert script_router._script_output_mode(StudioConfig(script_output_mode="")) == "text", \
        "空串静默按 text（与 script_protocol 未知值既有处理口径一致）"
    with caplog.at_level(logging.WARNING, logger="studio.script"):
        assert script_router._script_output_mode(StudioConfig(script_output_mode="weird")) == "text"
    assert any("weird" in r.message for r in caplog.records), "非空未知值须 log.warning"


# ---------------------------------------------------------------------------
# 3) validator pydantic 适配（C-VALIDATE@1，FunctionModel 真实 agent graph）
# ---------------------------------------------------------------------------

async def test_tool_call_stream_events_and_validation(trace_spy, monkeypatch):
    """tool-call 流式：JSON 参数增量不下发为 text 事件、思考流照旧转发、
    final 产物经 schema 验证 + DraftRenderValidator 拼装为剧本正文，
    溢出护栏依 final 产物判定不误提档（无 notice、单轮结束）。"""
    _patch_function_responses_model(monkeypatch)
    validator = draft_to_text.DraftRenderValidator(ep=1)
    agent = structured_llm.build_text_agent(
        _responses_cfg(), validate_fn=validator, model_name=_SCRIPT_MODEL,
        output_schema=script_draft_schema.ScriptDraftSchema,
    )
    assert agent.output_type is script_draft_schema.ScriptDraftSchema

    chunks = [c async for c in structured_llm.run_agent_stream(agent, "sys", "user")]
    kinds = [k for k, _ in chunks]
    assert "text" not in kinds, "tool-call 模式 JSON 参数增量不得作为 text 事件下发（C-STREAM@1）"
    assert "".join(t for k, t in chunks if k == "thinking") == "先想清楚结构再动笔", \
        "思考流照旧转发（分块增量拼接）"
    assert "notice" not in kinds, "结构化整稿已过校验，溢出护栏不得误判为溢出而空转提档"
    assert validator.rendered == _RENDERED_BODY, \
        "final 产物 dump 回 JSON 文本后经 DraftRenderValidator 拼装（下限门/错误文案语义不变）"
    assert trace_spy and trace_spy[0]["status"] == "ok"


async def test_tool_mode_text_output_suppresses_text_events(trace_spy, monkeypatch):
    """spark-x2.6 实际行为（T3 端到端实证）：tool 模式下模型未走 function_call，
    整稿 JSON 经 TextPart/TextPartDelta 文本路径漏出——流式层须抑制为 text 事件
    下发（C-STREAM@1 字面契约），thinking 照常转发；文本解析兜底产物照常过
    validate_fn，溢出护栏依 final 产物判定不误提档。"""
    _patch_text_output_responses_model(monkeypatch)
    validator = draft_to_text.DraftRenderValidator(ep=1)
    agent = structured_llm.build_text_agent(
        _responses_cfg(), validate_fn=validator, model_name=_SCRIPT_MODEL,
        output_schema=script_draft_schema.ScriptDraftSchema,
    )
    chunks = [c async for c in structured_llm.run_agent_stream(agent, "sys", "user")]
    kinds = [k for k, _ in chunks]
    assert "text" not in kinds, "tool 模式 JSON 文本增量不得作为 text 事件下发（C-STREAM@1）"
    assert "".join(t for k, t in chunks if k == "thinking") == "先想清楚结构再动笔", \
        "思考流照常转发（分块增量拼接）"
    assert "notice" not in kinds, "文本解析兜底产物已过校验，溢出护栏不得误判为溢出而空转提档"
    assert validator.rendered == _RENDERED_BODY, \
        "validate_fn 收到 JSON 文本（文本解析兜底 → schema 实例 → dump 回文本口径不变）"
    assert trace_spy and trace_spy[0]["status"] == "ok"
    assert trace_spy[0]["raw_output"] == "", \
        "raw_output 口径为下发可见正文（被抑制的 JSON 文本增量与 thinking 均不入 raw）"


async def test_text_mode_text_output_still_streamed(trace_spy, monkeypatch):
    """对照（text 模式）：同样的 TextPart JSON 文本输出，无 output_schema 时
    text 事件照常逐块下发（行为一字不变），validate_fn 照常收到 JSON 文本。"""
    _patch_text_output_responses_model(monkeypatch)
    validator = draft_to_text.DraftRenderValidator(ep=1)
    agent = structured_llm.build_text_agent(
        _responses_cfg(), validate_fn=validator, model_name=_SCRIPT_MODEL,
    )
    assert agent.output_type is str, "不传 output_schema 时实际生效 output_type=str"

    chunks = [c async for c in structured_llm.run_agent_stream(agent, "sys", "user")]
    text_joined = "".join(t for k, t in chunks if k == "text")
    assert text_joined == _VALID_RAW_JSON, "text 模式 TextPart 输出照常逐块下发（现状不变）"
    assert "".join(t for k, t in chunks if k == "thinking") == "先想清楚结构再动笔"
    assert "notice" not in [k for k, _ in chunks]
    assert validator.rendered == _RENDERED_BODY


async def test_tool_call_run_agent_text_returns_json_text(trace_spy, monkeypatch):
    """tool-call 非流式：run_agent_text 返回值与 text 模式的整稿 JSON 同形
    （实例 dump 回 JSON 文本），调用方解析路径不变。"""
    _patch_function_responses_model(monkeypatch)
    validator = draft_to_text.DraftRenderValidator(ep=1)
    agent = structured_llm.build_text_agent(
        _responses_cfg(), validate_fn=validator,
        output_schema=script_draft_schema.ScriptDraftSchema,
    )
    out = await structured_llm.run_agent_text(agent, "sys", "user")
    assert isinstance(out, str), "返回值保持文本形态"
    expected = script_draft_schema.ScriptDraftSchema.model_validate(_VALID_DRAFT).model_dump()
    assert json.loads(out) == expected, \
        "返回值为 schema 归一形态的整稿 JSON 文本（与 text 模式的整稿 JSON 同形，调用方解析路径不变）"
    assert validator.rendered == _RENDERED_BODY
    assert trace_spy[0]["status"] == "ok"


async def test_tool_mode_token_limit_exception_upgrades_budget(trace_spy, monkeypatch):
    """C-OVERFLOW-LENGTH@1（tool 模式接线）：首轮抛 "Model token limit (16384)..."
    异常（finish_reason=length 实测形态，此前 trace attempts=1 直接失败）→ 运行原语
    按 _next_overflow_budget(16384)=32768 提档重建重试成功；重建 agent 保留
    output_schema（tool-call 结构化输出不因提档降级为纯文本）。"""
    build_calls = []
    real_build = structured_llm.build_text_agent
    call_state = {"n": 0}

    def spy(cfg, **kwargs):
        build_calls.append({
            "max_tokens": kwargs.get("max_tokens"),
            "output_schema": kwargs.get("output_schema"),
        })
        return real_build(cfg, **kwargs)

    monkeypatch.setattr(structured_llm, "build_text_agent", spy)

    def _tool_name(info):
        return info.output_tools[0].name if info.output_tools else "final_result"

    def _limit_error():
        return RuntimeError("Model token limit (16384) exceeded before any response was generated")

    def logic(messages, info):
        call_state["n"] += 1
        if call_state["n"] == 1:
            raise _limit_error()
        return ModelResponse(parts=[
            ToolCallPart(tool_name=_tool_name(info), args=_VALID_RAW_JSON),
        ])

    async def stream_logic(messages, info):
        call_state["n"] += 1
        if call_state["n"] == 1:
            raise _limit_error()
        yield {0: DeltaThinkingPart(content="提档轮思考")}
        yield {1: DeltaToolCall(name=_tool_name(info), json_args=_VALID_RAW_JSON)}

    monkeypatch.setenv("PYDANTIC_AI_NO_BANNER", "1")
    monkeypatch.setattr(
        structured_llm, "OpenAIResponsesModel",
        lambda model_name, provider=None: FunctionModel(logic, stream_function=stream_logic),
    )
    validator = draft_to_text.DraftRenderValidator(ep=1)
    agent = structured_llm.build_text_agent(
        _responses_cfg(), validate_fn=validator, model_name=_SCRIPT_MODEL,
        output_schema=script_draft_schema.ScriptDraftSchema, max_tokens=16384,
    )
    assert agent._max_tokens == 16384

    chunks = [c async for c in structured_llm.run_agent_stream(agent, "sys", "user")]
    kinds = [k for k, _ in chunks]
    assert "text" not in kinds, "tool 模式提档轮 JSON 参数增量同样不得下发为 text 事件"
    notices = [t for k, t in chunks if k == "notice"]
    assert any("模型输出 token 预算超限（16384" in t and "32768" in t for t in notices), \
        "异常提档轮下发 notice（提档原因 + 新旧预算）"
    assert validator.rendered == _RENDERED_BODY, "提档轮 tool-call 产物照常过 validator 拼装"
    assert [c["max_tokens"] for c in build_calls] == [16384, 32768], \
        "首轮 16384 起跑、异常提档重建 32768"
    assert all(c["output_schema"] is script_draft_schema.ScriptDraftSchema for c in build_calls), \
        "提档重建保留 output_schema（C-OUTMODE@1）"
    assert trace_spy[0]["status"] == "ok"
    assert trace_spy[0]["attempts"] == 2


# ---------------------------------------------------------------------------
# 4) 端点接线（C-STREAM@1）：mode 字段 / tool 无 text 事件 / text 与精修现状
# ---------------------------------------------------------------------------


def _write_project_config(project_dir: str, output_mode=None) -> None:
    """项目级 studio_config.json：配置剧本专用模型；网关地址不可达且全程不发请求。"""
    cfg = StudioConfig(
        api_base="https://mock.invalid/v1",
        api_key="mock-gateway-key",
        models=ModelsConfig(text=_TEXT_MODEL, script=_SCRIPT_MODEL),
    )
    if output_mode is not None:
        cfg.script_output_mode = output_mode
    with open(os.path.join(project_dir, "studio_config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg.model_dump(), f, ensure_ascii=False)


@pytest.fixture
def project_dir(tmp_path):
    """独立临时剧目（conftest autouse 已把 STUDIO_WORKSPACE_ROOT 指向 tmp_path/ws_root）。"""
    proj = tmp_path / "ws_root" / "projects" / "demo"
    (proj / "scripts").mkdir(parents=True)
    _write_project_config(str(proj))
    return str(proj)


def _first(events, name):
    return next(data for n, data in events if n == name)


def _sse_events(raw: str):
    events = []
    for block in raw.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        name, data_line = None, None
        for line in block.split("\n"):
            if line.startswith("event: "):
                name = line[len("event: "):].strip()
            elif line.startswith("data: "):
                data_line = line[len("data: "):]
        events.append((name, json.loads(data_line) if data_line else {}))
    return events


async def _collect_stream(resp):
    chunks = []
    async for chunk in resp.body_iterator:
        chunks.append(chunk.decode("utf-8") if isinstance(chunk, (bytes, bytearray)) else chunk)
    return _sse_events("".join(chunks))


def _patch_build_spy(monkeypatch):
    """记录 build_text_agent 收到的 model_name / output_schema（真实工厂照常执行）。"""
    calls = []
    real_build = structured_llm.build_text_agent

    def spy(cfg, **kwargs):
        calls.append({
            "model_name": kwargs.get("model_name"),
            "output_schema": kwargs.get("output_schema"),
        })
        return real_build(cfg, **kwargs)

    monkeypatch.setattr(structured_llm, "build_text_agent", spy)
    return calls


def _patch_tool_stream(monkeypatch):
    """fake run_agent_stream（tool 形态）：thinking 透传、JSON 参数增量不产出 text
    事件；graph 收尾以最终 raw 调 validate_fn（真实链路中 validator 收 dump 文本）。"""
    async def ok(agent, sys_prompt, user_prompt):
        yield ("thinking", "思考片段")
        validate_fn = getattr(agent, "_text_validate_fn", None)
        if validate_fn is not None:
            validate_fn(_VALID_RAW_JSON)
    monkeypatch.setattr(structured_llm, "run_agent_stream", ok)


def _patch_text_stream(monkeypatch):
    """fake run_agent_stream（text 现状形态）：thinking + text 逐字事件 + final 校验。"""
    async def ok(agent, sys_prompt, user_prompt):
        yield ("thinking", "思考片段")
        yield ("text", _VALID_RAW_JSON)
        validate_fn = getattr(agent, "_text_validate_fn", None)
        if validate_fn is not None:
            validate_fn(_VALID_RAW_JSON)
    monkeypatch.setattr(structured_llm, "run_agent_stream", ok)


async def test_initialize_stream_tool_mode_end_to_end(project_dir, monkeypatch):
    build_calls = _patch_build_spy(monkeypatch)
    _patch_tool_stream(monkeypatch)
    events, _result, _job = await run_stage_events(
        "script_generation", {"project": "demo", "ep": 1}
    )
    names = [n for n, _ in events]

    assert build_calls[0]["output_schema"] is script_draft_schema.ScriptDraftSchema, \
        "tool 模式（默认）须把 ScriptDraftSchema 接到 build_text_agent（C-OUTMODE@1）"
    started = _first(events, "request_started")
    assert started["mode"] == "tool", "SSE 首事件须携带 mode 字段（C-STREAM@1）"
    assert [data for n, data in events if n == "text"] == [], \
        "tool 模式下不得有 text 事件（JSON 参数增量不下发，前端整块渲染）"
    assert "error" not in names
    done = _first(events, "done")
    assert done["ok"] is True
    assert done["script_content"] == _RENDERED_BODY, "done.script_content 仍是拼装正文"
    with open(os.path.join(project_dir, "scripts", "ch-001.md"), "r", encoding="utf-8") as f:
        assert f.read() == _RENDERED_BODY, "tool 模式成功路径落盘拼装正文（落盘链路不变）"


async def test_initialize_stream_text_mode_fallback(project_dir, monkeypatch):
    _write_project_config(project_dir, "text")
    build_calls = _patch_build_spy(monkeypatch)
    _patch_text_stream(monkeypatch)
    events, _result, _job = await run_stage_events(
        "script_generation", {"project": "demo", "ep": 1}
    )

    assert build_calls[0]["output_schema"] is None, "text 模式不传 output_schema（完全现状）"
    assert _first(events, "request_started")["mode"] == "text"
    assert any(n == "text" for n, _ in events), "text 模式保持逐字流"
    assert _first(events, "done")["ok"] is True


async def test_initialize_stream_unknown_mode_falls_back_to_text(project_dir, monkeypatch, caplog):
    _write_project_config(project_dir, "weird")
    build_calls = _patch_build_spy(monkeypatch)
    _patch_text_stream(monkeypatch)
    with caplog.at_level(logging.WARNING, logger="studio.script"):
        events, _result, _job = await run_stage_events(
            "script_generation", {"project": "demo", "ep": 1}
        )

    assert build_calls[0]["output_schema"] is None, "未知 script_output_mode 按 text 处理（C-OUTMODE@1）"
    assert _first(events, "request_started")["mode"] == "text"
    assert _first(events, "done")["ok"] is True
    assert any("weird" in r.message for r in caplog.records), "未知值须 log.warning"


async def test_refine_stream_stays_text_mode(project_dir, monkeypatch):
    with open(os.path.join(project_dir, "scripts", "ch-001.md"), "w", encoding="utf-8") as f:
        f.write("旧剧本正文")
    build_calls = _patch_build_spy(monkeypatch)
    _patch_text_stream(monkeypatch)
    events, _result, _job = await run_stage_events(
        "script_refine", {"project": "demo", "ep": 1, "notes": "润色"}
    )

    assert build_calls[0]["output_schema"] is None, "精修通道不接 output_schema（C-OUTMODE@1）"
    assert _first(events, "request_started")["mode"] == "text", "精修 SSE mode 恒为 text"
    assert any(n == "text" for n, _ in events), "精修保持现状逐字流"
    assert _first(events, "done")["ok"] is True

# ---------------------------------------------------------------------------
# 5) 提示词 ↔ schema 一致性（C-PROMPT-ALIGN@1，防漂移）
# ---------------------------------------------------------------------------

def test_clean_prompt_aligned_with_script_draft_schema():
    """净稿（v3 单一模式）的返回结构必须与 ScriptDraftSchema 字段面对齐。

    净稿是新链路唯一在用的剧本模板（registry script_draft 段引用）：JSON 示例若仍
    要求 summary/episode_intent/场景七字段/hook.type，会与 tool-call 模式的
    tools.parameters（ScriptDraftSchema：顶层 title/scenes/hook、Scene{name,beats}、
    Hook{question,trigger}）正面冲突——富字段被 schema 静默丢弃，矛盾指令是模型
    退回文本输出的可能诱因（C-PROMPT-ALIGN@1 实证）。schema 字段集变更时本用例
    即红，强制提示词同步。
    """
    # schema 字段面快照：字段集增删时这里先红（提示词必须跟着同步）
    schema = script_draft_schema.ScriptDraftSchema.model_json_schema()
    defs = schema.get("$defs") or schema["definitions"]
    assert sorted(schema["properties"]) == ["hook", "scenes", "title"], \
        "顶层字段集变更须同步净稿提示词（C-PROMPT-ALIGN@1）"
    assert sorted(defs["Scene"]["properties"]) == ["beats", "name"]
    assert sorted(defs["Hook"]["properties"]) == ["question", "trigger"]
    assert sorted(defs["Beat"]["properties"]) == ["mark", "speaker", "text", "tone", "type"]

    rendered = prompt_rules.chapter_script_clean_system_prompt()
    # 已删结构要求不得回流：summary 行 / episode_intent 行 / 场景七字段 /
    # hook 的 type 枚举串 / 拍级 function 与场景级 visual_anchor——渲染结果中
    # 不得再出现（与 ScriptDraftSchema 静默丢弃相对）
    for banned in ("episode_intent", '{"summary"', "value_start", "value_end",
                   "subtext", "objective", "obstacle", "tactic",
                   '"function"', '"visual_anchor"',
                   "信息缺口/身份反转"):
        assert banned not in rendered, \
            f"净稿渲染不得再出现已删结构要求 {banned!r}（与 ScriptDraftSchema 冲突）"
    # 对齐后键清单与 hook 双键示例必须在（形状归 schema，语义留提示词）
    for key in ('"title"', '"scenes"', '"hook"'):
        assert key in rendered, f"净稿渲染缺对齐后键 {key}"
    assert '"hook": {"trigger"' in rendered and '"question"' in rendered, \
        "净稿 hook 示例必须是 question/trigger 双键"
    assert "`hook` 必须同时含 `question`、`trigger` 两个键" in rendered, \
        "净稿 hook 双键口径缺失"

    # episode_intent 的创作语义不丢：转为对 beats 的语义指令
    assert "每一项都要在 scenes 的 beats 里实际演出" in rendered, \
        "episode_intent 创作语义须转为对 beats 的语义指令"
    # 共享段（user 追加的六阶段兑现规则）字段名引用语义化：draft/clean 双兼容
    staged = prompt_rules.chapter_script_staged_rules()
    assert "禁止把本章目标/爽点停留在设定层面：每一项都要在 beats 里实际演出" in staged, \
        "六阶段兑现规则不得再引用 summary/episode_intent 字段名"
    assert "场面价值必须真变化（在场内 beats 中演出来）" in staged, \
        "value_start→value_end 字段名须语义化为场面价值表述"
    assert "`summary`" not in staged and "value_start" not in staged

    # 明确不动红线：整稿 draft 模板（零引用遗留）仍保留富字段与 hook type 枚举串
    draft = prompt_rules.chapter_script_draft_system_prompt()
    assert "信息缺口/身份反转" in draft and "value_start" in draft \
        and ("episode_intent" in draft or "chapter_intent" in draft), "整稿 draft 模板遗留不动（C-PROMPT-ALIGN@1 不动清单）"