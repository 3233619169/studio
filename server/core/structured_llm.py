"""PydanticAI 通用文本生成通道（C-AGENT-GEN@1）。

R1 的「输出 → 校验 → 带错误反馈重试」循环由 pydantic-ai Agent 内建机制驱动：
output_validator 在 final 输出上抛 ModelRetry，graph 自动携带错误文案重新请求
（retries 次重试），预算耗尽抛 UnexpectedModelBehavior，由运行原语转换为
LLMValidationError 交给调用方做显式失败处理；校验回调 validate_fn 由调用方经
工厂参数注入，错误状态同步维护在 agent._last_errors 上。

流式消费走 agent.iter() 的 ModelRequestNode.stream() 而非 run_stream()：
run_stream 在首个文本输出后即停止 graph 推进，final 校验的 ModelRetry 不再获得
内建重试（pydantic-ai v2 明确限制「retries are not supported in run_stream()」），
只有 iter() 的完整 graph 路径能同时提供逐 chunk 流式与内建校验重试。

深度推理溢出护栏（C-OVERFLOW-GUARD@1，自旧手写流式通道迁入的内建能力）：单轮
运行结束后 final 正文 strip 为空且该轮观察到思维链（非流式查 result.all_messages()
中 ThinkingPart 任一 content 非空；流式观察 ("thinking", ...) 非空 chunk）时，判定为
「深度推理溢出（只有思维链没有正文）」，按 min(2×当前预算, 100000) 提档重建 agent
自动重发，最多提档 2 次（总尝试 ≤3 轮）；流式路径每次提档重发前下发 notice 事件
且提档轮 thinking 静默（只有首轮思考转发），非流式路径以 logger.warning 记录同一
文案；预算已达上限无法提升时不再重试，正文按空串正常返回（不抛异常），调用方
既有兜底逻辑不变；主 trace finish 带 attempts=实际尝试轮数，提档轮不单独
begin/finish trace。

token 超限异常自适应提档（C-OVERFLOW-LENGTH@1，护栏补洞）：finish_reason=length
触发的异常（"Model token limit (N) exceeded before any response was generated"，
端到端实证 trace status=error attempts=1 直接失败）按文案特征识别并解析当前预算
N，视为溢出轮走同一提档链重建重试（2×N 起、cap 封顶、与正文空提档共享「最多 2 轮」
计数）；提档轮 notice（流式）/logger.warning（非流式）留痕与既有护栏同口径；
重试仍异常或达 cap 时沿既有失败路径显式失败。

预算分模式（C-BUDGET@3）：max_tokens 为 None（不设限）时 model_settings 不含
max_tokens 键——PydanticAI 层不传该参数，模型自然写完（探针实证 2026-11-24：
Responses 通道不传该参数，真实原文创作任务 3772 token 自然完成 status=completed、
incomplete_details=None，网关无小默认值拦截；行业主流 OpenAI Playground /
LangChain / Vercel AI SDK 对长文本创作默认不传——计费按实际生成量，上限不省成本，
截断事故源恰恰是设小）。不设限模式护栏无参数可提档：正文空形态不提档（空串正常
返回，调用方兜底显式失败）；length 异常直接走既有失败路径且错误文案追加设置建议
（_UNLIMITED_MODE_HINT）。>0 显式设值时上述护栏全部保留（正文空提档 + length
异常提档，cap 封顶）。内建各阶段（分镜批量、章节要素提取）与资产提取/提示词
补全/沙箱/单段重出调用点同口径不设限（C-BUDGET@4 扫清残留小上限）：计费按实际
生成量，小上限不省成本、只制造截断失败；硬上限仅留给 script_max_tokens>0 的
显式配置场合。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager, contextmanager
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional, Tuple

from studio_core import chapter_budget, llm_trace  # 留痕内核与章切分真源
from studio_core.asset_manager import list_assets
from pydantic import BaseModel
from pydantic_ai import Agent, ModelRetry, UnexpectedModelBehavior
from pydantic_ai.messages import (
    PartDeltaEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ThinkingPart,
    ThinkingPartDelta,
    ToolCallPart,
    ToolCallPartDelta,
)
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import RunContext

from server.config import StudioConfig, load_config
from server.job_runners.base import (
    current_job_context,
    external_call_guard,
    external_call_guard_sync,
)
from server.state import get_workspace_root
from studio_core.storyboard_compiler import ChineseStreamFilter, merge_batch_cards

logger = logging.getLogger(__name__)

# 流式死流检测空闲上限（C-IDLE-TIMEOUT@1）：run_agent_stream 的 chunk 迭代以
# asyncio.wait_for 按该秒数包裹——超过该秒数没有任何新 chunk 判定网关断流，
# RuntimeError 显式失败中止本轮而非无限挂起；环境变量 STUDIO_STREAM_IDLE_TIMEOUT 可覆盖
STREAM_IDLE_TIMEOUT: float = float(os.environ.get("STUDIO_STREAM_IDLE_TIMEOUT", "180"))


class LLMValidationError(RuntimeError):
    """校验重试预算耗尽（仅表示此语义；传输/配置异常以原异常类型抛出）。

    errors 为最后一次校验失败的错误文案列表，str(exc) 为逐条换行拼接，
    调用方可读 exc.errors 取末条做摘要展示。"""

    def __init__(self, errors: List[str]) -> None:
        self.errors: List[str] = list(errors)
        super().__init__("\n".join(self.errors))


# 深度推理溢出护栏（C-OVERFLOW-GUARD@1 / C-BUDGET@3）：预算上限 100000、最多提档
# 2 次（总尝试 ≤3 轮），语义：2×当前、最多 2 次、cap 封顶。护栏仅在显式设值模式
# （max_tokens>0）生效；不设限模式（None）model_settings 不传 max_tokens——探针
# 实证 Responses 通道不传该参数真实创作任务自然完成（网关无小默认值拦截），无参数
# 可提档，length 异常直接失败并追加设置建议（_UNLIMITED_MODE_HINT）
_OVERFLOW_BUDGET_CAP = 100000
_OVERFLOW_MAX_UPGRADES = 2

# 文本通道协议值域（C-CHANNEL@1）：openai_responses 走 Responses 端点（讯飞
# reasoning.effort 真实生效），openai_chat 为既有 Chat Completions；其余值按
# openai_chat 处理并 log.warning。protocol 记录在 agent._protocol 上，
# 溢出提档重建按同 protocol 构造。
_PROTOCOL_RESPONSES = "openai_responses"
_PROTOCOL_CHAT = "openai_chat"


def _responses_api_base(cfg: StudioConfig) -> str:
    """Responses 端点 base 派生（C-CHANNEL@1）。

    显式 script_responses_api_base 非空时直接去尾斜杠使用；否则取 api_base
    去尾斜杠，以 /v2 结尾 → 换成 /v1（讯飞 v2=Chat Completions、v1=Responses
    并存），其余原样。OpenAI SDK 在该 base 后拼 /responses。"""
    custom = (cfg.script_responses_api_base or "").strip().rstrip("/")
    if custom:
        return custom
    base = (cfg.api_base or "").rstrip("/")
    if base.endswith("/v2"):
        return base[:-3] + "/v1"
    return base


def _next_overflow_budget(current_budget: Any) -> Optional[int]:
    """溢出提档的下一个输出预算：min(2×当前, 100000)；预算缺失/非正/无法提升返回 None。

    预算缺失/非正即不设限模式（C-BUDGET@3，max_tokens=None/0/负 = 不传参数）：
    无参数可提档，调用方按既有失败路径处理（正文空形态直接停轮）。"""
    if not isinstance(current_budget, int) or current_budget <= 0:
        return None
    new_budget = min(2 * current_budget, _OVERFLOW_BUDGET_CAP)
    return new_budget if new_budget > current_budget else None


# token 超限异常形态识别（C-OVERFLOW-LENGTH@1）：finish_reason=length 触发的异常
# 文案（端到端实证："Model token limit (32768) exceeded before any response was
# generated"，此前 trace status=error attempts=1 直接失败）。双特征同时命中才判定，
# 避免把其它含 "token limit" 字样的网关异常误接进提档护栏。
_TOKEN_LIMIT_OPEN_MARKER = "Model token limit ("
_TOKEN_LIMIT_EXHAUSTED_MARKER = "exceeded before any response"
_TOKEN_LIMIT_BUDGET_RE = re.compile(r"Model token limit \((\d+)\)")


def _parse_token_limit_budget(exc: BaseException) -> Optional[int]:
    """识别 token 超限异常形态并解析当前预算 N（C-OVERFLOW-LENGTH@1）。

    非该形态（特征不全或预算数字缺失）返回 None——调用方按既有异常路径原样抛出，
    不得把普通网关异常误判为溢出提档。既有解析保留：显式设值模式（>0）的提档护栏
    仍依赖它（C-BUDGET@3）。"""
    message = str(exc) or ""
    if _TOKEN_LIMIT_OPEN_MARKER not in message or _TOKEN_LIMIT_EXHAUSTED_MARKER not in message:
        return None
    match = _TOKEN_LIMIT_BUDGET_RE.search(message)
    return int(match.group(1)) if match else None


# 不设限模式（C-BUDGET@3）length 异常失败文案追加的设置建议：提示用户可显式配置
# script_max_tokens 换回带提档护栏的显式上限模式
_UNLIMITED_MODE_HINT = (
    "当前为不设限模式，模型已达硬输出上限；若频繁触发可在设置中显式配置 script_max_tokens"
)


def _llm_failure_status(exc: BaseException) -> str:
    """Only failures with a definite provider response are safe to classify failed.

    Transport errors, idle timeouts, cancellation and process loss are unknown:
    the provider may already have charged the request.  Validation exhaustion and
    the explicit token-limit response are definite failures; overflow upgrades use
    a new durable call key and never replay an unknown one.
    """
    if isinstance(exc, (LLMValidationError, UnexpectedModelBehavior)):
        return "failed"
    if _parse_token_limit_budget(exc) is not None:
        return "failed"
    return "unknown"


@asynccontextmanager
async def _llm_call_guard(
    kind: str,
    stage: str,
    sys_prompt: str,
    user_prompt: str,
    attempt: int,
):
    ctx = current_job_context()
    if ctx is None:
        yield None
        return
    identity = f"{kind}\0{sys_prompt}\0{user_prompt}"
    call_key = f"{ctx.next_call_key('llm', stage, identity)}:attempt:{attempt}"
    async with external_call_guard(ctx, call_key, failure_status=_llm_failure_status):
        yield None


@contextmanager
def _llm_call_guard_sync(
    kind: str,
    stage: str,
    sys_prompt: str,
    user_prompt: str,
):
    ctx = current_job_context()
    if ctx is None:
        yield None
        return
    identity = f"{kind}\0{sys_prompt}\0{user_prompt}"
    call_key = ctx.next_call_key("llm", stage, identity)
    with external_call_guard_sync(ctx, call_key, failure_status=_llm_failure_status):
        yield None


def _with_unlimited_mode_hint(exc: BaseException) -> BaseException:
    """不设限模式（script_max_tokens=None）下 length 异常的失败文案追加（C-BUDGET@3）。

    保持原异常类型与 traceback：str(exc) 由 args 决定的标准异常（网关/SDK 异常的
    纯文本消息形态，实测文案即纯文本可正则解析）原地改 args[0] 追加建议文案；
    args 形态不标准时按同类型重建回退（构造不兼容则原样返回，既有失败路径语义
    不变——仅文案提示有差异，不影响调用方的 except 分支匹配）。"""
    message = str(exc) or exc.__class__.__name__
    if _UNLIMITED_MODE_HINT in message:
        return exc
    hinted_message = f"{message}；{_UNLIMITED_MODE_HINT}"
    args = getattr(exc, "args", None)
    if isinstance(args, tuple) and args and isinstance(args[0], str):
        exc.args = (hinted_message,) + args[1:]
        return exc
    try:
        return type(exc)(hinted_message)
    except Exception:
        return exc


def _rebuild_agent_for_upgrade(source: "Agent", new_budget: int) -> "Agent":
    """溢出提档：按原 agent 的配置参数以新预算重建 agent（原语内建，调用点零改动）。

    protocol 保留原 agent 的 _protocol（C-CHANNEL@1）：Responses 通道提档后仍走
    Responses，不得静默回落 Chat。output_schema 同样保留（C-OUTMODE@1）：tool-call
    结构化输出提档重建后仍按 schema 约束产出。"""
    return build_text_agent(
        source._cfg,
        max_tokens=new_budget,
        validate_fn=source._text_validate_fn,
        retries=getattr(source, "retries", 2),
        temperature=source._temperature,
        reasoning_effort=getattr(source, "_reasoning_effort", None),
        trace_stage=source._trace_stage,
        trace_gate_name=source._trace_gate_name,
        model_name=getattr(source, "_model_name", None),
        protocol=getattr(source, "_protocol", _PROTOCOL_CHAT),
        output_schema=getattr(source, "_output_schema_cls", None),
    )


def _messages_have_thinking(messages: List[Any]) -> bool:
    """判断消息历史中是否观察到思维链：ThinkingPart 任一 content 非空即真。"""
    for message in messages:
        for part in getattr(message, "parts", None) or ():
            if isinstance(part, ThinkingPart) and part.content:
                return True
    return False


def _load_gateway_config(project_dir: Optional[str]) -> StudioConfig:
    """网关配置：项目级 studio_config.json 优先，project_dir 缺省时回工作区根配置。"""
    return load_config(project_dir) if project_dir else load_config(get_workspace_root())


def _validate_gateway_config(cfg: StudioConfig, model_name: Optional[str] = None) -> Tuple[str, str]:
    """网关配置完整性校验（与 ProviderRouter 的既有口径一致）。

    model_name 为调用方显式指定的模型名（如 cfg.models.script）；为空时按
    cfg.models.text or cfg.model 解析目标模型。返回 (目标模型名, 错误文案)；
    错误文案非空表示配置不可用。"""
    target_model = model_name or cfg.models.text or cfg.model
    api_base = (cfg.api_base or "").rstrip("/")
    if not api_base or "example.test" in api_base:
        return target_model, f"未配置有效的大模型 API Base URL (当前: {api_base})，请在工作室设置中配置有效服务地址"
    if not cfg.api_key:
        return target_model, "未配置大模型 API Key，请在工作室设置中填入有效密钥"
    if not target_model:
        return target_model, "未配置文本大模型名称，请在工作室设置中指定模型 (如 spark-x2.6, deepseek-v3 等)"
    return target_model, ""


def build_text_agent(
    cfg: StudioConfig,
    max_tokens: Optional[int] = None,
    validate_fn: Optional[Callable[[str], Tuple[bool, List[str]]]] = None,
    retries: int = 2,
    temperature: Optional[float] = None,
    reasoning_effort: Optional[str] = None,
    trace_stage: str = "",
    trace_gate_name: str = "",
    model_name: Optional[str] = None,
    protocol: Optional[str] = None,
    output_schema: Optional[type[BaseModel]] = None,
) -> "Agent":
    """构建通用文本生成 Agent：OpenAI 兼容网关直连 + 可选 output_validator 校验重试。

    validate_fn 非 None 时挂 output_validator：流式部分输出（partial_output）直接放行，
    final 输出跑 validate_fn，失败以 errors 逐条换行回喂 ModelRetry，validate_fn 自身
    异常按校验失败（异常文案回喂）；校验错误状态同步维护在 agent._last_errors
    （失败写 errors、通过清空）。validate_fn 为 None 时不挂 validator。
    temperature=None 时不向 ModelSettings 传温度（使用模型/网关默认值）。
    reasoning_effort 为思考深度控制（pydantic-ai 内建 openai_reasoning_effort，
    low/medium/high）：None/空串不传该参数（沿用网关默认）；非空时写入
    ModelSettings（Chat 通道讯飞网关兼容接受；Responses 通道映射为
    reasoning.effort 真实生效），同样挂载为 agent._reasoning_effort 供提档重建沿用。

    protocol 指定通道协议（C-CHANNEL@1）：None/空串取 cfg.script_protocol；
    "openai_responses" 用 OpenAIResponsesModel（provider base 由 _responses_api_base
    派生，Responses 请求把 max_tokens 映射为 max_output_tokens），"openai_chat" 与
    其余值用既有 OpenAIChatModel（其余值 log.warning）。最终生效值挂载为
    agent._protocol，溢出提档重建按同 protocol 构造。

    output_schema 为结构化输出类型（C-OUTMODE@1）：非 None 且协议为 openai_responses
    时构造 Agent(output_type=output_schema)——PydanticAI 对 OpenAIResponsesModel
    默认走 tool-call 模式（讯飞 tools+tool_choice 强制调用实测严格遵循 schema），
    模型返回 function_call arguments 经 schema 验证为 pydantic 实例，output_validator
    内 dump 回 JSON 文本再交 validate_fn（validate_fn 契约恒为收 str）；
    非 responses 协议下忽略 schema（log.warning，保持 output_type=str 现状）。
    同样挂载为 agent._output_schema，供溢出护栏（C-OVERFLOW-GUARD@1）提档重建时沿用。

    model_name 为调用方显式指定的目标模型名（如剧本环节传 cfg.models.script）：
    None 时保持既有行为，用 cfg.models.text or cfg.model 构建模型；
    非空时用它构建（trace 的 model_name 经 agent.model.model_name 自动正确）。
    同样挂载为 agent._model_name，供溢出护栏（C-OVERFLOW-GUARD@1）提档重建时沿用。

    trace_stage / trace_gate_name 为留痕标注（C-TRACE-PYAI@1）：挂到 agent 属性上，
    运行原语据此写 trace 的 stage 与 gate.name；缺省为空串，不改变既有行为。
    cfg / max_tokens / temperature 同样挂载为 agent._cfg / agent._max_tokens /
    agent._temperature，供溢出护栏（C-OVERFLOW-GUARD@1）提档时读取并重建 agent。

    max_tokens 为输出预算（C-BUDGET@3 不设限语义，替换 C-BUDGET@2 设大值路线）：
    None/0/负值 = 不传 max_tokens 参数（model_settings 不含该键，模型自然写完不
    设限——探针实证 Responses 通道不传该参数真实创作任务 3772 token 自然完成，
    行业主流对长文本创作默认不传：计费按实际生成量，上限不省成本，截断事故源恰恰
    是设小）；>0 = 显式传值（既有行为，保留给需要硬上限的场合）。不设限模式下
    溢出护栏无参数可提档（分模式语义见模块 docstring）。
    """
    output_retries = max(2, retries)
    _, err = _validate_gateway_config(cfg, model_name)
    if err:
        raise RuntimeError(err)

    raw_protocol = protocol or cfg.script_protocol
    if raw_protocol not in (_PROTOCOL_RESPONSES, _PROTOCOL_CHAT):
        if raw_protocol:
            logger.warning("未知 script_protocol=%r，按 openai_chat 处理", raw_protocol)
        raw_protocol = _PROTOCOL_CHAT
    if raw_protocol == _PROTOCOL_RESPONSES:
        model = OpenAIResponsesModel(
            model_name or cfg.models.text or cfg.model,
            provider=OpenAIProvider(base_url=_responses_api_base(cfg), api_key=cfg.api_key),
        )
    else:
        model = OpenAIChatModel(
            model_name or cfg.models.text or cfg.model,
            provider=OpenAIProvider(base_url=(cfg.api_base or "").rstrip("/"), api_key=cfg.api_key),
        )
    # 输出预算（C-BUDGET@3）：None/0/负值 = 不传 max_tokens 参数（model_settings
    # 不含该键，PydanticAI 层不发出，模型自然写完）；>0 = 显式传值（既有行为）
    model_settings: ModelSettings = ModelSettings()
    if max_tokens is not None and max_tokens > 0:
        model_settings["max_tokens"] = max_tokens
    if temperature is not None:
        model_settings["temperature"] = temperature
    if reasoning_effort:
        model_settings["openai_reasoning_effort"] = reasoning_effort
    # 输出模式（C-OUTMODE@1）：output_schema 非 None 且协议为 openai_responses 时走
    # tool-call 结构化输出；否则保持 output_type=str 既有现状（Chat 通道未实证
    # tool-call 生效，schema 静默约束不冒险）
    effective_output_type: Any = str
    if output_schema is not None:
        if raw_protocol == _PROTOCOL_RESPONSES:
            effective_output_type = output_schema
        else:
            logger.warning(
                "output_schema 仅 openai_responses 通道支持，当前 protocol=%r 忽略 schema 按纯文本输出",
                raw_protocol,
            )
    agent = Agent(
        model,
        output_type=effective_output_type,
        retries={"tools": retries, "output": output_retries},
        model_settings=model_settings,
    )

    agent._text_validate_fn = validate_fn
    agent._last_errors: List[str] = []
    agent._trace_stage = trace_stage
    agent._trace_gate_name = trace_gate_name
    agent._model_name = model_name
    agent._reasoning_effort = reasoning_effort
    agent._protocol = raw_protocol
    # 挂载名用 _output_schema_cls：PydanticAI Agent 内部已有 _output_schema 属性
    # （init 时包装后的输出模式对象，_prepare_run 依赖其 .toolset），覆盖会炸运行期
    agent._output_schema_cls = output_schema
    agent._cfg = cfg
    agent._max_tokens = max_tokens
    agent._temperature = temperature

    if validate_fn is None:
        return agent

    @agent.output_validator
    async def _text_output_validator(ctx: RunContext[Any], raw: Any) -> Any:
        if ctx.partial_output:
            # 流式部分输出不做校验，只对 final 输出把关
            return raw
        payload: Any = raw
        if not isinstance(raw, str):
            # tool-call 结构化输出（C-VALIDATE@1）：final 产物是 pydantic 实例，
            # dump 回 JSON 文本再交 validate_fn（validate_fn 契约恒为收 str；
            # str 输入走 draft_to_text 既有 _load_json_object 路径不变）
            dump = getattr(raw, "model_dump", None)
            payload = json.dumps(dump(), ensure_ascii=False) if callable(dump) else str(raw)
        try:
            ok, errors = validate_fn(payload)
        except Exception as exc:
            # 校验器自身异常按校验失败处理，异常文案回喂模型
            agent._last_errors = [str(exc)]
            raise ModelRetry(str(exc)) from exc
        if not ok:
            agent._last_errors = list(errors)
            raise ModelRetry("\n".join(errors))
        agent._last_errors = []
        return raw

    return agent


async def _stream_model_node(
    node: Any, ctx: Any, suppress_text: bool = False
) -> AsyncGenerator[Tuple[str, str], None]:
    """消费一次模型请求节点流：thinking 透传，text 逐 chunk 过 [EN] 槽位后下发。

    每次请求（含内建重试轮）独立实例化过滤器，轮与轮之间互不串字。

    suppress_text（C-STREAM@1）：tool-call 结构化输出（agent 实际生效 output_type
    非 str）时为 True——模型未走 function_call 而把整稿 JSON 当 TextPart /
    TextPartDelta 普通文本输出时（spark-x2.6 端到端实证：trace raw_output 为纯
    文本 JSON、无 tool_calls，JSON 增量经文本路径漏出为 2352 个 SSE text 事件），
    同样不得作为 text 事件下发；thinking 照常转发。text 模式（缺省 False）行为
    一字不变。"""
    flt = ChineseStreamFilter()
    async with node.stream(ctx) as stream:
        async for ev in stream:
            if isinstance(ev, PartDeltaEvent):
                delta = ev.delta
                if isinstance(delta, ThinkingPartDelta):
                    if delta.content_delta:
                        yield ("thinking", delta.content_delta)
                elif isinstance(delta, TextPartDelta) and delta.content_delta:
                    if suppress_text:
                        # tool-call 模式整稿 JSON 文本增量不下发（C-STREAM@1）
                        continue
                    visible = flt.feed(delta.content_delta)
                    if visible:
                        yield ("text", visible)
                elif isinstance(delta, ToolCallPartDelta):
                    # output_schema tool-call 模式（C-STREAM@1）：模型 JSON 参数增量
                    # 不作为 text 事件下发，前端不渲染 JSON 原文
                    continue
            elif isinstance(ev, PartStartEvent):
                part = ev.part
                if isinstance(part, ThinkingPart):
                    if part.content:
                        yield ("thinking", part.content)
                elif isinstance(part, TextPart) and part.content:
                    if suppress_text:
                        continue
                    visible = flt.feed(part.content)
                    if visible:
                        yield ("text", visible)
                elif isinstance(part, ToolCallPart):
                    # 同上：整体 tool 参数不计入可见正文
                    continue
    tail = flt.flush()
    if tail:
        yield ("text", tail)


async def run_agent_text(agent: "Agent", sys_prompt: str, user_prompt: str) -> str:
    """非流式运行原语：agent.run 逐轮尝试（含溢出护栏提档重发），返回最终文本。

    校验-重试由 agent graph 内建驱动；重试预算耗尽（UnexpectedModelBehavior:
    "Exceeded maximum..."）转 LLMValidationError(agent._last_errors)，其余运行
    （畸形响应等）/网关传输异常原样抛出（含提档轮），调用方按网关通道异常区分处理。

    溢出护栏（C-OVERFLOW-GUARD@1）：单轮结束后 final 正文 strip 为空且该轮观察到
    思维链（result.all_messages() 中 ThinkingPart 任一 content 非空）时，按
    min(2×当前预算, 100000) 提档重建 agent 自动重发，最多提档 2 次（总尝试 ≤3 轮）；
    每次提档以 logger.warning 记录与流式 notice 相同的文案；预算已达上限无法提升
    即停，正文按空串正常返回（不抛异常），调用方兜底逻辑不变。tool-call 结构化
    输出（C-OUTMODE@1）下 final 产物为 pydantic 实例，统一 dump 回 JSON 文本后
    按同一规则判定与返回/留痕。

    token 超限异常提档（C-OVERFLOW-LENGTH@1）：finish_reason=length 形态异常
    （"Model token limit (N) exceeded before any response was generated"）视为
    溢出轮，按 _next_overflow_budget(N) 提档重建重试，与正文空提档共享「最多 2 轮」
    计数；提档以 logger.warning 记录提档原因与新旧预算；重试仍异常或达 cap 时沿
    既有失败路径显式失败（原异常抛出）。

    预算分模式（C-BUDGET@3）：不设限（max_tokens=None/0/负）无参数可提档——正文空
    形态不提档（空串正常返回，调用方兜底显式失败）；length 异常直接走既有失败路径，
    错误文案追加设置建议（_UNLIMITED_MODE_HINT）；显式设值（>0）护栏全部保留。

    留痕（C-TRACE-PYAI@1）：每次调用一条 trace，raw_output=最终正文、
    attempts=实际尝试轮数（提档轮并入主 trace，不单独 begin/finish）；
    status 正常返回=ok、LLMValidationError/其它异常=error、
    asyncio.CancelledError=cancelled；validate_fn 非 None 时收口补笔 gate
    （终态取实际运行 agent 的 _last_errors）。finish 后不 reset 上下文，调用方
    在返回后可经 llm_trace.current_trace_id() 读取本次 trace_id 做门禁补笔。"""
    stage = getattr(agent, "_trace_stage", "") or "pydantic_ai_text"
    model_name = getattr(agent.model, "model_name", "") or ""
    trace_id = llm_trace.begin(
        stage, model_name,
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )
    status = "ok"
    raw_output = ""
    error = ""
    attempts = 0
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    t0 = time.monotonic()
    current_agent = agent
    current_budget = getattr(agent, "_max_tokens", None)
    try:
        for attempt_idx in range(_OVERFLOW_MAX_UPGRADES + 1):
            attempts += 1
            try:
                async with _llm_call_guard(
                    "text", stage, sys_prompt, user_prompt, attempt_idx
                ):
                    result = await current_agent.run(user_prompt, instructions=sys_prompt)
            except Exception as exc:
                # C-OVERFLOW-LENGTH@1：token 超限异常形态视为溢出轮，按解析出的当前
                # 预算 N 提档重建重试（2×N 起、cap 封顶），与正文空提档共享「最多 2 轮」
                # 计数；非该形态、提档轮次耗尽或达 cap 时原样抛出（既有失败路径显式失败）
                limit_budget = _parse_token_limit_budget(exc)
                if limit_budget is None:
                    raise
                # C-BUDGET@3 分模式：不设限（None/0/负）无参数可提档——length 异常直接
                # 走既有失败路径，错误文案追加设置建议；显式设值（>0）保留提档护栏
                if not isinstance(current_budget, int) or current_budget <= 0:
                    raise _with_unlimited_mode_hint(exc) from exc
                if attempt_idx == _OVERFLOW_MAX_UPGRADES:
                    raise
                new_budget = _next_overflow_budget(limit_budget)
                if new_budget is None:
                    raise
                logger.warning(
                    "模型输出 token 预算超限（%d 内未产出任何响应），已把输出预算提高到 %d 重新生成",
                    limit_budget, new_budget,
                )
                current_budget = new_budget
                current_agent = _rebuild_agent_for_upgrade(current_agent, new_budget)
                continue
            raw_output = result.output
            u = getattr(result, "usage", None)
            if callable(u):
                try:
                    u = u()
                except Exception:
                    pass
            if u is not None:
                prompt_tokens = int(getattr(u, "request_tokens", None) or getattr(u, "prompt_tokens", 0) or 0)
                completion_tokens = int(getattr(u, "response_tokens", None) or getattr(u, "completion_tokens", 0) or 0)
                total_tokens = int(getattr(u, "total_tokens", 0) or (prompt_tokens + completion_tokens))
            if not isinstance(raw_output, str) and raw_output is not None:
                # tool-call 结构化输出：final 产物是 pydantic 实例，统一转回 JSON 文本，
                # 保持「返回值/留痕皆为模型输出文本形态」的既有契约（与 text 模式的
                # 整稿 JSON 同形，调用方解析路径不变）
                dump = getattr(raw_output, "model_dump", None)
                raw_output = json.dumps(dump(), ensure_ascii=False) if callable(dump) else str(raw_output)
            if raw_output.strip():
                break
            if not _messages_have_thinking(result.all_messages()):
                break
            new_budget = _next_overflow_budget(current_budget)
            if new_budget is None or attempt_idx == _OVERFLOW_MAX_UPGRADES:
                break
            logger.warning(
                "深度推理溢出（只有思维链没有正文），已把输出预算提高到 %d 重新生成", new_budget
            )
            current_budget = new_budget
            current_agent = _rebuild_agent_for_upgrade(current_agent, new_budget)
    except UnexpectedModelBehavior as exc:
        status, error = "error", str(exc)[:500]
        if "Exceeded maximum" not in str(exc):
            raise
        errors = getattr(current_agent, "_last_errors", None) or ["输出校验未通过"]
        raise LLMValidationError(errors) from exc
    except asyncio.CancelledError:
        status = "cancelled"
        raise
    except Exception as exc:
        status, error = "error", str(exc)[:500]
        raise
    finally:
        if completion_tokens == 0 and raw_output:
            completion_tokens = max(1, len(raw_output) // 2)
            prompt_tokens = max(1, (len(sys_prompt) + len(user_prompt)) // 2)
            total_tokens = prompt_tokens + completion_tokens
        llm_trace.finish(
            trace_id, status=status, raw_output=raw_output,
            duration_ms=int((time.monotonic() - t0) * 1000),
            error=error, attempts=attempts, model=model_name,
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens, total_tokens=total_tokens,
        )
        if getattr(current_agent, "_text_validate_fn", None) is not None:
            llm_trace.attach_gate(
                trace_id,
                getattr(current_agent, "_trace_gate_name", "") or "output_validate",
                not getattr(current_agent, "_last_errors", None),
                list(getattr(current_agent, "_last_errors", []) or []),
            )
    return raw_output


def run_agent_sync(agent: "Agent", sys_prompt: str, user_prompt: str) -> str:
    """同步运行原语：供 to_thread 或同步后台函数使用，具备与 run_agent_text 完全一致的留痕与校验闭环。"""
    stage = getattr(agent, "_trace_stage", "") or "pydantic_ai_sync"
    model_name = getattr(agent.model, "model_name", "") or ""
    trace_id = llm_trace.begin(
        stage, model_name,
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )
    status = "ok"
    raw_output = ""
    error = ""
    attempts = 1
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    t0 = time.monotonic()
    try:
        prompt = (sys_prompt + "\n\n" + user_prompt) if sys_prompt else user_prompt
        with _llm_call_guard_sync("sync", stage, sys_prompt, user_prompt):
            result = agent.run_sync(prompt)
        raw_output = result.output
        if not isinstance(raw_output, str) and raw_output is not None:
            dump = getattr(raw_output, "model_dump", None)
            raw_output = json.dumps(dump(), ensure_ascii=False) if callable(dump) else str(raw_output)
        raw_output = str(raw_output or "")
        u = getattr(result, "usage", None)
        if callable(u):
            try:
                u = u()
            except Exception:
                pass
        if u is not None:
            prompt_tokens = int(getattr(u, "request_tokens", None) or getattr(u, "prompt_tokens", 0) or 0)
            completion_tokens = int(getattr(u, "response_tokens", None) or getattr(u, "completion_tokens", 0) or 0)
            total_tokens = int(getattr(u, "total_tokens", 0) or (prompt_tokens + completion_tokens))
        if completion_tokens == 0 and raw_output:
            completion_tokens = max(1, len(raw_output) // 2)
            prompt_tokens = max(1, (len(sys_prompt) + len(user_prompt)) // 2)
            total_tokens = prompt_tokens + completion_tokens
        return raw_output
    except Exception as exc:
        status, error = "error", str(exc)[:500]
        raise
    finally:
        llm_trace.finish(
            trace_id, status=status, raw_output=raw_output,
            duration_ms=int((time.monotonic() - t0) * 1000),
            error=error, attempts=attempts, model=model_name,
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens, total_tokens=total_tokens,
        )
        if getattr(agent, "_text_validate_fn", None) is not None:
            llm_trace.attach_gate(
                trace_id,
                getattr(agent, "_trace_gate_name", "") or "output_validate",
                not getattr(agent, "_last_errors", None),
                list(getattr(agent, "_last_errors", []) or []),
            )


async def run_agent_stream(
    agent: "Agent", sys_prompt: str, user_prompt: str
) -> AsyncGenerator[Tuple[str, str], None]:
    """流式运行原语：agent.iter() 完整 graph 推进 + ModelRequestNode.stream() 逐 chunk 下发。

    validator 重试轮事件照常透传（每轮独立过滤器，见 _stream_model_node）；
    重试预算耗尽先下发 ("notice", "校验重试耗尽") 再抛 LLMValidationError(agent._last_errors)；
    其余运行/网关传输异常原样抛出（含提档轮），调用方按网关通道异常区分处理。

    死流检测（C-IDLE-TIMEOUT@1）：chunk 迭代以 asyncio.wait_for 空闲上限（模块常量
    STREAM_IDLE_TIMEOUT，环境变量 STUDIO_STREAM_IDLE_TIMEOUT 覆盖，缺省 180 秒）包裹；
    网关断流（HTTP 连接未关闭但超过上限零新 chunk）时抛 RuntimeError("模型流中断：
    超过 N 秒没有任何新内容（网关可能已断流），请重试") 中止本轮——文案不匹配
    _parse_token_limit_budget，沿既有 except Exception → 调用方 error_message 显式
    失败路径，不进 token 提档轮、不重试（死流重试会叠加挂起）；底层 async generator
    在超时与正常结束两条路径 finally aclose；正常流零事件语义变化（yield 序列
    逐字节一致）。

    溢出护栏（C-OVERFLOW-GUARD@1）：单轮结束后 final 正文 strip 为空且该轮观察到
    非空 thinking chunk（内部记 bool，不改事件流）时，按 min(2×当前预算, 100000)
    提档重建 agent 自动重发，最多提档 2 次（总尝试 ≤3 轮）；每次提档重发前下发
    ("notice", "深度推理溢出（只有思维链没有正文），已把输出预算提高到 {new_budget} 重新生成")，
    提档轮 thinking 事件静默不转发（只有首轮思考转发）；预算已达上限无法提升即停，
    流式正常结束（不抛异常），调用方兜底逻辑不变。正文判定优先取 graph final 产物

    token 超限异常提档（C-OVERFLOW-LENGTH@1）：finish_reason=length 形态异常
    （"Model token limit (N) exceeded before any response was generated"）视为
    溢出轮，按 _next_overflow_budget(N) 提档重建重试，与正文空提档共享「最多 2 轮」
    计数；提档重发前下发 ("notice", "模型输出 token 预算超限（{N} 内未产出任何响应），
    已把输出预算提高到 {new_budget} 重新生成")；重试仍异常或达 cap 时沿既有失败
    路径显式失败（原异常抛出）。

    预算分模式（C-BUDGET@3）：不设限（max_tokens=None/0/负）无参数可提档——正文空
    形态不提档（无 notice，流式正常结束，调用方兜底显式失败）；length 异常直接走
    既有失败路径，异常文案追加设置建议（_UNLIMITED_MODE_HINT）；显式设值（>0）
    护栏全部保留。
    （agent_run.result.output）：tool-call 结构化输出（C-OUTMODE@1）无 text 事件
    （JSON 参数增量与模型当普通文本输出的整稿 JSON 增量均不下发，C-STREAM@1），
    body_parts 恒空，护栏依据 final 产物避免把校验通过的结构化整稿误判为溢出而
    空转提档；text 模式下 result.output 与 body_parts 同源等价。

    留痕（C-TRACE-PYAI@1）：每次调用一条 trace，raw_output=所有 ("text", ...) chunk
    拼接（下发到前端的可见正文口径，thinking 不入 raw）、attempts=实际尝试轮数
    （提档轮并入主 trace，不单独 begin/finish）；status 映射与 gate 补笔
    同 run_agent_text；finish 后不 reset 上下文，调用方可经
    llm_trace.current_trace_id() 读取本次 trace_id 做门禁补笔。"""
    stage = getattr(agent, "_trace_stage", "") or "pydantic_ai_text"
    model_name = getattr(agent.model, "model_name", "") or ""
    trace_id = llm_trace.begin(
        stage, model_name,
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )
    status = "ok"
    raw_parts: List[str] = []
    error = ""
    attempts = 0
    t0 = time.monotonic()
    current_agent = agent
    current_budget = getattr(agent, "_max_tokens", None)
    try:
        for attempt_idx in range(_OVERFLOW_MAX_UPGRADES + 1):
            attempts += 1
            saw_thinking = False
            body_parts: List[str] = []
            # C-STREAM@1：实际生效 output_type 非 str（tool-call 结构化输出）时抑制
            # text 事件。判据用 PydanticAI 公开的 agent.output_type 而非自挂的
            # _output_schema_cls——chat 协议忽略 schema（output_type=str）时文本是
            # 唯一输出通道不得抑制；getattr 缺省 str 兼容无该属性的 fake agent。
            suppress_text = getattr(current_agent, "output_type", str) is not str
            try:
                async with _llm_call_guard(
                    "stream", stage, sys_prompt, user_prompt, attempt_idx
                ):
                    async with current_agent.iter(user_prompt, instructions=sys_prompt) as agent_run:
                        async for node in agent_run:
                            if Agent.is_model_request_node(node):
                                # 死流检测（C-IDLE-TIMEOUT@1）：chunk 迭代以 asyncio.wait_for
                                # 空闲上限包裹——网关断流（HTTP 连接未关但零新 chunk）时显式
                                # RuntimeError 失败而非无限挂起；StopAsyncIteration 正常收尾；
                                # 超时与正常结束两条路径 finally aclose 关闭底层 async generator；
                                # 正常流零事件语义变化（yield 序列逐字节一致）。
                                chunk_agen = _stream_model_node(
                                    node, agent_run.ctx, suppress_text=suppress_text
                                )
                                try:
                                    while True:
                                        try:
                                            kind, text = await asyncio.wait_for(
                                                chunk_agen.__anext__(), timeout=STREAM_IDLE_TIMEOUT
                                            )
                                        except StopAsyncIteration:
                                            break
                                        except asyncio.TimeoutError:
                                            raise RuntimeError(
                                                f"模型流中断：超过 {int(STREAM_IDLE_TIMEOUT)} 秒没有任何新内容（网关可能已断流），请重试"
                                            )
                                        if kind == "thinking":
                                            saw_thinking = saw_thinking or bool(text)
                                            if attempt_idx > 0:
                                                # 提档轮思考静默（旧护栏口径：只有首轮思考转发）
                                                continue
                                        else:
                                            body_parts.append(text)
                                            raw_parts.append(text)
                                        yield (kind, text)
                                finally:
                                    await chunk_agen.aclose()
            except Exception as exc:
                # C-OVERFLOW-LENGTH@1：token 超限异常形态视为溢出轮，按解析出的当前
                # 预算 N 提档重建重试（2×N 起、cap 封顶），与正文空提档共享「最多 2 轮」
                # 计数；非该形态、提档轮次耗尽或达 cap 时原样抛出（既有失败路径显式失败）
                limit_budget = _parse_token_limit_budget(exc)
                if limit_budget is None:
                    raise
                # C-BUDGET@3 分模式：不设限（None/0/负）无参数可提档——length 异常直接
                # 走既有失败路径，异常文案追加设置建议；显式设值（>0）保留提档护栏
                if not isinstance(current_budget, int) or current_budget <= 0:
                    raise _with_unlimited_mode_hint(exc) from exc
                if attempt_idx == _OVERFLOW_MAX_UPGRADES:
                    raise
                new_budget = _next_overflow_budget(limit_budget)
                if new_budget is None:
                    raise
                yield (
                    "notice",
                    f"模型输出 token 预算超限（{limit_budget} 内未产出任何响应），"
                    f"已把输出预算提高到 {new_budget} 重新生成",
                )
                current_budget = new_budget
                current_agent = _rebuild_agent_for_upgrade(current_agent, new_budget)
                continue
            # 正文判定（C-OUTMODE@1）：优先看 graph final 产物（agent_run.result.output）——
            # tool-call 结构化输出无 text 事件（JSON 参数增量与模型当普通文本输出的
            # 整稿 JSON 增量均不下发，C-STREAM@1），body_parts 恒空，
            # 护栏必须依据 final 产物判断本轮是否已产出正文，否则会把「校验已通过的结构化
            # 整稿」误判为深度推理溢出而空转提档。text 模式下 result.output 与 body_parts
            # 同源等价；fake/无 result 属性时回退 body_parts 既有判定。
            final_output = getattr(agent_run, "result", None)
            final_output = getattr(final_output, "output", None) if final_output is not None else None
            if isinstance(final_output, str):
                has_body = bool(final_output.strip())
            elif final_output is not None:
                has_body = True
            else:
                has_body = bool("".join(body_parts).strip())
            if has_body:
                break
            if not saw_thinking:
                break
            new_budget = _next_overflow_budget(current_budget)
            if new_budget is None or attempt_idx == _OVERFLOW_MAX_UPGRADES:
                break
            yield ("notice", f"深度推理溢出（只有思维链没有正文），已把输出预算提高到 {new_budget} 重新生成")
            current_budget = new_budget
            current_agent = _rebuild_agent_for_upgrade(current_agent, new_budget)
    except UnexpectedModelBehavior as exc:
        status, error = "error", str(exc)[:500]
        if "Exceeded maximum" not in str(exc):
            raise
        yield ("notice", "校验重试耗尽")
        errors = getattr(current_agent, "_last_errors", None) or ["输出校验未通过"]
        raise LLMValidationError(errors) from exc
    except asyncio.CancelledError:
        status = "cancelled"
        raise
    except Exception as exc:
        status, error = "error", str(exc)[:500]
        raise
    finally:
        comp_tokens = max(1, len("".join(raw_parts)) // 2) if raw_parts else 0
        p_tokens = max(1, (len(sys_prompt) + len(user_prompt)) // 2)
        llm_trace.finish(
            trace_id, status=status, raw_output="".join(raw_parts),
            duration_ms=int((time.monotonic() - t0) * 1000),
            error=error, attempts=attempts, model=model_name,
            prompt_tokens=p_tokens, completion_tokens=comp_tokens, total_tokens=p_tokens + comp_tokens,
        )
        if getattr(current_agent, "_text_validate_fn", None) is not None:
            llm_trace.attach_gate(
                trace_id,
                getattr(current_agent, "_trace_gate_name", "") or "output_validate",
                not getattr(current_agent, "_last_errors", None),
                list(getattr(current_agent, "_last_errors", []) or []),
            )


def _storyboard_character_asset_context(project_dir: Optional[str]) -> str:
    if not project_dir or not os.path.isdir(project_dir):
        return ""
    rows: List[str] = []
    for asset in list_assets(project_dir):
        if asset.get("kind") != "character":
            continue
        code = str(asset.get("code") or asset.get("look_id") or "").strip()
        name = str(asset.get("name") or "").strip()
        if not code or not name:
            continue
        aliases: List[str] = []
        for item in asset.get("names") or []:
            if isinstance(item, dict):
                alias = str(item.get("text") or item.get("name") or "").strip()
            else:
                alias = str(item or "").strip()
            if alias and alias != name and alias not in aliases:
                aliases.append(alias)
        suffix = f" | 别名：{'、'.join(aliases)}" if aliases else ""
        rows.append(f"- {code} | {name}{suffix}")
    if not rows:
        return ""
    return (
        "【可用角色资产对照表】\n"
        + "\n".join(rows)
        + "\n生成 dialogue[].speaker_code 时必须直接填写对应资产代码，"
        "dialogue[].speaker 填写规范角色名；未知角色不得编造资产代码。"
    )


def _prev_batch_tail_anchor(prev_data: Optional[Dict[str, Any]]) -> str:
    """提取上一批最后一个镜头的紧凑承接摘要（≤ 120 字），防止跨批动作与空间轴线断裂。"""
    if not isinstance(prev_data, dict):
        return ""
    segments = [s for s in (prev_data.get("segments") or []) if isinstance(s, dict)]
    if not segments:
        return ""
    last_seg = segments[-1]
    shots = [sh for sh in (last_seg.get("shots") or []) if isinstance(sh, dict)]
    if not shots:
        return ""
    last_shot = shots[-1]
    size = str(last_shot.get("size") or "").strip() or "中景"
    move = str(last_shot.get("move") or "").strip() or "固定"
    subjects = "、".join(
        str(s.get("name") or "").strip()
        for s in (last_seg.get("subjects") or [])
        if isinstance(s, dict) and str(s.get("name") or "").strip()
    )
    action = str(last_shot.get("action_cn") or last_shot.get("script_action") or last_shot.get("action") or "").strip()
    emotion = str(last_shot.get("emotion") or last_seg.get("summary_cn") or "").strip()
    body = f"{size}/{move}｜角色:{subjects or '见上段'}｜落点:{action}｜情绪:{emotion}"
    prefix = "【上批尾镜承接】"
    max_body = 120 - len(prefix)
    return prefix + body[:max_body]


async def run_storyboard_batches(
    batches: List[str],
    sys_prompt: str,
    base_prompt: str,
    validate_fn: Callable[[str], Tuple[bool, List[str]]],
    project_dir: Optional[str] = None,
    fallback_fn: Optional[Callable[[str], Dict[str, Any]]] = None,
) -> AsyncGenerator[Tuple[str, Any], None]:
    """逐批生成分镜卡，产出画布事件流。

    事件协议：("text"|"thinking"|"notice", str)、("batch", {"index","total","message"})、
    终态 ("result", {"data", "issues"})——所有路径必达；data=None 表示网关通道级失败。

    批间不传 message_history（批 prompt 自包含，避免跨批漂移与 token 膨胀）；
    校验-重试由 agent graph 内建驱动（通用工厂注入批次校验回调）；
    重试耗尽走 fallback_fn 确定性兜底。
    """
    issues: List[str] = []
    batch_data_list: List[Dict[str, Any]] = []
    total = len(batches)

    if total == 0:
        merged, merge_issues = merge_batch_cards([], project_dir)
        yield ("result", {"data": merged, "issues": issues + merge_issues})
        return

    cfg = _load_gateway_config(project_dir)
    target_model_name = getattr(getattr(cfg, "models", None), "text", None) or getattr(cfg, "model", "spark-x2.6")
    try:
        # 输出不设限（C-BUDGET@4）：不传 max_tokens，模型自然写完，避免小上限截断整批分镜卡
        agent = build_text_agent(cfg, validate_fn=validate_fn)
    except Exception as exc:
        err_msg = str(exc) or "网关配置异常"
        llm_trace.record_preflight_error("storyboard_batch", target_model_name, err_msg)
        raise
    stage = getattr(agent, "_trace_stage", "") or "storyboard_batch"
    model_name = getattr(agent.model, "model_name", "") or ""
    asset_context = _storyboard_character_asset_context(project_dir)

    for i, batch_text in enumerate(batches, 1):
        validate_fn.batch_is_final = (i == total)
        yield ("batch", {"index": i, "total": total, "message": f"第 {i}/{total} 批分镜生成中"})
        tail_anchor = _prev_batch_tail_anchor(batch_data_list[-1]) if i >= 2 and batch_data_list else ""
        prompt = "\n\n".join(
            part for part in (
                asset_context,
                base_prompt,
                tail_anchor,
                f"【本批剧本（共 {total} 批之第 {i} 批）】\n{batch_text}",
            ) if part
        )
        batch_data: Optional[Dict[str, Any]] = None
        attempt = 0
        raw_parts: List[str] = []
        status = "ok"
        error = ""
        t0 = time.monotonic()
        # 每批一条 trace（C-TRACE-PYAI@1）：attempts=该批 graph 内 model request 节点次数
        trace_id = llm_trace.begin(
            stage, model_name,
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": prompt},
            ],
        )
        try:
            async with _llm_call_guard(
                "storyboard_batch", stage, sys_prompt, prompt, 1
            ):
                async with agent.iter(prompt, instructions=sys_prompt) as agent_run:
                    async for node in agent_run:
                        if Agent.is_model_request_node(node):
                            attempt += 1
                            if attempt > 1:
                                # graph 已自动带错误文案重发请求；画布同步可见重试原因
                                detail = getattr(agent, "_last_errors", None) or ["输出校验未通过"]
                                yield ("notice", f"第 {i}/{total} 批第 {attempt} 次输出未达标，已自动重试：{'；'.join(detail[-2:])}")
                            async for kind, text in _stream_model_node(node, agent_run.ctx):
                                if kind == "text":
                                    raw_parts.append(text)
                                yield (kind, text)
            # graph 正常结束即 final 校验已通过，解析产物由 validate_fn 侧暂存
            batch_data = getattr(validate_fn, "batch_data", None)
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except UnexpectedModelBehavior as exc:
            status, error = "error", str(exc)[:500]
            if "Exceeded maximum" not in str(exc):
                # 畸形响应等非重试耗尽的运行异常，按网关通道异常显式失败
                summary = (str(exc) or exc.__class__.__name__).strip()[:300]
                logger.warning("分镜批次网关通道异常: %s", summary)
                yield ("notice", f"网关通道异常，已停止批次生成：{summary[:200]}")
                yield ("result", {"data": None, "issues": issues + [f"ERROR: 网关通道异常: {summary[:300]}"]})
                return
            # 校验失败已由 durable dispatch 明确记账；这里只做本地兜底，不再发起请求。
            retries_total = int(getattr(agent, "_max_output_retries", getattr(agent, "retries", 2)) or 0) + 1
            if fallback_fn is not None:
                yield ("notice", f"第 {i}/{total} 批 {retries_total} 次输出均未达标，已使用兜底拆解")
                batch_data_list.append(fallback_fn(batch_text))
                issues.append(f"ERROR: 第 {i} 批 {retries_total} 次输出均未达标，已兜底拆解，可逐段重出精修")
            else:
                issues.append(f"ERROR: 第 {i} 批 {retries_total} 次输出均未达标，未配置兜底拆解，该批被跳过")
            continue
        except Exception as exc:
            # 网关 HTTP/传输异常：停止批次循环，显式失败，不静默重试网络错误
            status, error = "error", str(exc)[:500]
            summary = (str(exc) or exc.__class__.__name__).strip()[:300]
            logger.warning("分镜批次网关通道异常: %s", summary)
            yield ("notice", f"网关通道异常，已停止批次生成：{summary[:200]}")
            yield ("result", {"data": None, "issues": issues + [f"ERROR: 网关通道异常: {summary[:300]}"]})
            return
        finally:
            comp_tokens = max(1, len("".join(raw_parts)) // 2) if raw_parts else 0
            p_tokens = max(1, (len(sys_prompt) + len(prompt)) // 2)
            llm_trace.finish(
                trace_id, status=status, raw_output="".join(raw_parts),
                duration_ms=int((time.monotonic() - t0) * 1000),
                error=error, attempts=attempt, model=model_name,
                prompt_tokens=p_tokens, completion_tokens=comp_tokens, total_tokens=p_tokens + comp_tokens,
            )
            llm_trace.attach_gate(
                trace_id,
                getattr(agent, "_trace_gate_name", "") or "output_validate",
                not getattr(agent, "_last_errors", None),
                list(getattr(agent, "_last_errors", []) or []),
            )

        if batch_data is not None:
            batch_data_list.append(batch_data)
        else:
            issues.append(f"WARN: 第 {i} 批输出已通过校验但未取得解析产物，该批未并入")

    merged, merge_issues = merge_batch_cards(batch_data_list, project_dir)
    yield ("result", {"data": merged, "issues": issues + merge_issues})

# ---------------------------------------------------------------- 章节要素提取 agent（planner_plan skill，C-SKILL@1 / R7）

# 旧拆分 agent 原位改造为「章节要素提取」agent：输入=单章原文（chapter_budget.chapter_split
# 切出的 body），输出结构化字段与 ChapterPlanItem 对齐（title/summary/entering_state/hook/
# goal/opposition/first_strategy/turn/state_changes）。此常量是 prompt_registry planner_plan
# 真源不可用时的装配层兜底文案（同款口径，不另立第二份契约面）。
CHAPTER_EXTRACTION_SYSTEM_PROMPT = (
    "你是一位短剧改编策划。请对给出的单章小说原文做章节要素提取，供后续按章直出剧本使用。\n"
    "【铁律】忠实原文、不虚构、不扩写：所有要素只从原文归纳，原文没有依据的字段留空字符串。\n"
    "【输出】只输出一个合法 JSON 对象，不要任何解释文字或代码块围栏，字段如下（与章节计划条目对齐）：\n"
    "{\n"
    '  "title": "本章标题（原文有章名用章名，没有就一句话概括本章核心事件）",\n'
    '  "summary": "本章剧情梗概（2~3 句，忠实原文顺序）",\n'
    '  "entering_state": "本章开始时主角所处状态（原文依据）",\n'
    '  "hook": "本章开篇钩子（吸引读者继续读的第一事件）",\n'
    '  "goal": "主角在本章的目标",\n'
    '  "opposition": "本章的对抗力量/阻力",\n'
    '  "first_strategy": "主角本章的第一个应对策略",\n'
    '  "turn": "本章的转折（局面如何改变）",\n'
    '  "state_changes": [\n'
    '    {"ordinal": 1, "change": "本条状态变化一句话", "evidence": "原文依据（短句引用或事实描述）", "hook": "该变化带出的悬念（可为空）"}\n'
    "  ]\n"
    "}\n"
    "state_changes 按本章剧情推进顺序列出主要状态变化（通常 1~4 条）；没有依据的字段留空，state_changes 可为空数组。"
)

def _strip_json_payload(raw: str) -> str:
    """剥掉模型输出外层的代码围栏与说明文字，取首个 { 到末个 } 之间的 JSON 文本。"""
    text = (raw or "").strip()
    if not text:
        return ""
    cleaned = re.sub(r"^```(?:json)?\s*", "", text, flags=re.MULTILINE)
    cleaned = re.sub(r"\s*```$", "", cleaned, flags=re.MULTILINE).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        return cleaned[start:end + 1]
    return cleaned


def _make_extraction_validator() -> Callable[[str], Tuple[bool, List[str]]]:
    """章节要素提取的批次校验回调：JSON 可解析 + 必要字段类型合法。

    校验失败带错误文案回喂（graph 内建重试沿用现状）；解析产物挂
    validate_fn.parsed 供编排侧免二次解析取用。
    """

    def validate_fn(raw: str) -> Tuple[bool, List[str]]:
        validate_fn.parsed = None
        payload = _strip_json_payload(raw)
        if not payload:
            return False, ["ERROR: 输出里没有 JSON 对象，请只输出要素 JSON 本体"]
        try:
            data = json.loads(payload)
        except ValueError as exc:
            return False, [f"ERROR: 要素 JSON 解析失败: {exc}"]
        if not isinstance(data, dict):
            return False, ["ERROR: 要素输出必须是 JSON 对象"]
        errors: List[str] = []
        for key in ("title", "summary", "entering_state", "hook", "goal",
                    "opposition", "first_strategy", "turn"):
            value = data.get(key)
            if value is not None and not isinstance(value, str):
                errors.append(f"ERROR: 字段 {key} 必须是字符串")
        state_changes = data.get("state_changes")
        if state_changes is not None and not isinstance(state_changes, list):
            errors.append("ERROR: state_changes 必须是数组")
        if errors:
            return False, errors
        validate_fn.parsed = data
        return True, []

    validate_fn.parsed = None
    return validate_fn


def _chapter_extraction_system_prompt(project_dir: Optional[str] = None) -> str:
    """章节要素提取指令：prompt_registry planner_plan 真源优先（C-SKILL@1），

    registry 缺失/渲染失败时回退模块内置同款文案（装配层兜底，不阻断主链）。
    """
    try:
        from server.core.prompt_registry import prompt_registry
        sys_p, _user = prompt_registry.render_prompt(
            "planner_plan",
            {"chapter_num": 1, "chapter_text": ""},
            project_dir=project_dir,
        )
        if sys_p and sys_p.strip():
            return sys_p
    except Exception:
        pass
    return CHAPTER_EXTRACTION_SYSTEM_PROMPT


def _empty_chapter_item(chapter: int, title: str = "") -> Dict[str, Any]:
    """要素提取失败时的留空条目（C-SKILL@1 Failure semantics：字段留空、plan 走 draft）。"""
    return {
        "chapter": chapter,
        "title": title,
        "summary": "",
        "entering_state": "",
        "hook": "",
        "goal": "",
        "opposition": "",
        "first_strategy": "",
        "turn": "",
        "state_changes": [],
    }


async def run_chapter_extraction(
    text: str,
    project_dir: Optional[str] = None,
) -> AsyncGenerator[Tuple[str, Any], None]:
    """逐章提取剧情要素（planner_plan skill 的 agent 装配，PydanticAI 通道）。

    输入=原著全文，按 chapter_budget.chapter_split 切章；每章一次模型调用，
    输出结构化要素字段（与 ChapterPlanItem 对齐）。事件协议与 run_storyboard_batches
    同构：("text"|"thinking"|"notice", str)、("chapter", {"index","total","message"})、
    终态 ("result", {"items", "issues"})——所有路径必达。

    单章失败（校验重试耗尽/网关异常）不中止整链：该章条目要素字段留空
    （C-SKILL@1 Failure semantics），plan 由调用方按 draft 兜底；网关配置
    不可用（build_text_agent 抛 RuntimeError）时全部章留空并在 issues 显式记录。
    """
    chapters = chapter_budget.chapter_split(text or "")
    issues: List[str] = []
    items: List[Dict[str, Any]] = []
    total = len(chapters)
    if total == 0:
        yield ("result", {"items": [], "issues": ["ERROR: 原著文本为空，没有可提取的章节"]})
        return

    try:
        cfg = _load_gateway_config(project_dir)
        sys_prompt = _chapter_extraction_system_prompt(project_dir)
        agent = build_text_agent(
            cfg,
            validate_fn=_make_extraction_validator(),
            trace_stage="planner_plan",
            trace_gate_name="chapter_extraction",
        )
    except Exception as exc:
        # 网关配置不可用：全部章要素留空（调用方走 build_fallback_plan 兜底）
        message = (str(exc) or exc.__class__.__name__).strip()[:300]
        issues.append(f"ERROR: 章节要素提取通道不可用: {message}")
        for num, title, _body in chapters:
            items.append(_empty_chapter_item(int(num), title))
        yield ("result", {"items": items, "issues": issues})
        return

    stage = getattr(agent, "_trace_stage", "") or "planner_plan"
    model_name = getattr(agent.model, "model_name", "") or ""

    for index, (num, title, body) in enumerate(chapters, 1):
        chapter_num = int(num)
        yield ("chapter", {
            "index": index,
            "total": total,
            "message": f"正在提取第 {chapter_num} 章要素",
        })
        user_prompt = (
            f"第 {chapter_num} 章原文：\n{body}\n\n"
            "请按系统指令忠实提取该章要素，只输出要素 JSON 本体。"
        )
        validator = _make_extraction_validator()
        # 每章独立 agent：validator 产物（parsed）按章隔离，避免跨章串写
        chapter_agent = build_text_agent(
            cfg,
            validate_fn=validator,
            trace_stage=stage,
            trace_gate_name="chapter_extraction",
            reasoning_effort=getattr(agent, "_reasoning_effort", None),
            model_name=getattr(agent, "_model_name", None),
            protocol=getattr(agent, "_protocol", None),
        )
        status = "ok"
        error = ""
        raw_parts: List[str] = []
        attempts = 0
        t0 = time.monotonic()
        trace_id = llm_trace.begin(
            stage, model_name,
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        try:
            async with _llm_call_guard(
                "chapter_extraction", stage, sys_prompt, user_prompt, 1
            ):
                async with chapter_agent.iter(user_prompt, instructions=sys_prompt) as agent_run:
                    async for node in agent_run:
                        if Agent.is_model_request_node(node):
                            attempts += 1
                            if attempts > 1:
                                detail = getattr(chapter_agent, "_last_errors", None) or ["输出校验未通过"]
                                yield ("notice",
                                       f"第 {chapter_num} 章第 {attempts} 次输出未达标，已自动重试：{'；'.join(detail[-2:])}")
                            async for kind, chunk in _stream_model_node(node, agent_run.ctx):
                                if kind == "text":
                                    raw_parts.append(chunk)
                                yield (kind, chunk)
            parsed = validator.parsed
            if parsed is None:
                raise RuntimeError("第 %d 章要素输出未取得解析产物" % chapter_num)
            item = _empty_chapter_item(chapter_num, title)
            for key in ("title", "summary", "entering_state", "hook", "goal",
                        "opposition", "first_strategy", "turn"):
                value = parsed.get(key)
                if isinstance(value, str) and value.strip():
                    item[key] = value.strip()
            if isinstance(parsed.get("state_changes"), list):
                item["state_changes"] = parsed["state_changes"]
            items.append(item)
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except Exception as exc:
            # 单章失败不中止整链：该章要素留空，issues 显式记录（不静默）
            status = "error"
            error = (str(exc) or exc.__class__.__name__).strip()[:300]
            issues.append(f"ERROR: 第 {chapter_num} 章要素提取失败（{error}），该章字段留空")
            items.append(_empty_chapter_item(chapter_num, title))
        finally:
            llm_trace.finish(
                trace_id, status=status, raw_output="".join(raw_parts),
                duration_ms=int((time.monotonic() - t0) * 1000),
                error=error, attempts=attempts, model=model_name,
            )
            if getattr(chapter_agent, "_text_validate_fn", None) is not None:
                llm_trace.attach_gate(
                    trace_id,
                    getattr(chapter_agent, "_trace_gate_name", "") or "chapter_extraction",
                    not getattr(chapter_agent, "_last_errors", None),
                    list(getattr(chapter_agent, "_last_errors", []) or []),
                )

    yield ("result", {"items": items, "issues": issues})
