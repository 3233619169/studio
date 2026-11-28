# -*- coding: utf-8 -*-
"""剧本流式通道回归测试（写剧本链路修复 T1 + Responses 协议切换）。

覆盖五块（付费红线：全部用 fake 替身模拟 PydanticAI 通道，不触达真实模型）：
1. build_text_agent 的 protocol 分支（C-CHANNEL@1）：openai_responses 用
   OpenAIResponsesModel（base 派生 /v2→/v1、自定义值优先），openai_chat 与未知值
   用既有 OpenAIChatModel（未知值告警）；溢出提档重建保留原 protocol；
   model_name / reasoning_effort 接线。
2. DraftRenderValidator 字数下限门（C-FLOOR@1）：低于下限拦截并回喂固定文案，
   足量放行，min_chars=0 缺省不加门。
3. 两个剧本流式端点在网关通道异常或空正文时显式失败：SSE 先发 error（stage+摘要），
   request_finished/done 均 ok=false，不再静默走兜底模板；失败不落盘。
4. 生成通道成功路径：落盘前旧稿备份（C-BACKUP@1）；时长真源走 target_seconds_for
   按章字数折算（R6：90 秒兜底下线，不再有计划条目级 target_seconds）。
5. 配置默认值（C-BUDGET@3）：script_max_tokens=None（不传参数不设限）、
   script_protocol=responses；null 配置加载为 None。

fake ok stream 模拟真实运行原语的两个关键行为：text 事件透传模型 raw 输出；
graph 收尾时以最终 raw 调 validate_fn（真实链路中 output_validator 在 agent
graph 内触发，落盘的是校验器拼好的正文而非模型 raw）。
"""
import json
import logging
import os
import sys

import pytest
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel

# scripts/ 构件（draft_to_text）导入保险：与 server 侧入口的 sys.path 注入做法一致，
# 必须先注入再 import draft_to_text

from studio_core import draft_to_text  # noqa: E402
from studio_core import chapter_budget  # noqa: E402
from server.config import ModelsConfig, StudioConfig, load_config
from server.core import structured_llm
from server.routers import script as script_router
from tests._stage_runner import run_stage_events

_SCRIPT_MODEL = "DeepSeek-V4.1-Flash"
_TEXT_MODEL = "mock-text-model"
_GATEWAY_ERROR = "模拟网关通道异常"
_TEMPLATE_MARK = "议事大厅"  # 旧兜底模板专属标记，出现即视为静默兜底回归

# 模型 raw 输出的动作正文（约 45 字/句 × 48 ≈ 2160 字）：足量越过生成通道的
# 字数下限门（无计划文件时按缺省口径派生，样本对任何合理下限都留有裕量）
_ACTION_TEXT = "张超横剑挡在古神塔前，玄光与塔身黑雾轰然相撞，气浪掀翻半面石阶，他借冲击后撤三步稳住身形。" * 48

_OLD_SCRIPT = "22:31 的 7224 字完整旧稿，重转不丢"


def _chapter_raw_json(action_text: str = _ACTION_TEXT) -> str:
    """合法整稿 JSON（模型 raw 输出形态）：单场景 action + dialogue + hook。"""
    return json.dumps(
        {
            "title": "古神塔之影",
            "scenes": [
                {
                    "name": "古神塔前",
                    "beats": [
                        {"type": "action", "text": action_text},
                        {"type": "dialogue", "speaker": "张超", "text": "今夜塔门不开，谁也别想过桥。"},
                    ],
                }
            ],
            "hook": {"question": "塔顶的黑影究竟是什么？", "trigger": "古神塔在午夜再度亮起"},
        },
        ensure_ascii=False,
    )


_MODEL_RAW = _chapter_raw_json()
_SCRIPT_BODY = draft_to_text.draft_json_to_script_text(_MODEL_RAW, 1)[0]


def _write_project_config(project_dir: str) -> None:
    """项目级 studio_config.json：配置剧本专用模型；网关地址不可达且全程不发请求。"""
    cfg = StudioConfig(
        api_base="https://mock.invalid/v1",
        api_key="mock-gateway-key",
        models=ModelsConfig(text=_TEXT_MODEL, script=_SCRIPT_MODEL),
    )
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


async def _run_script(payload, handler="script_generation"):
    events, _result, _job = await run_stage_events(handler, payload)
    return events


def _sse_events(raw: str):
    """SSE 文本 → [(event, data_dict)]，缺省 data 为 {}。"""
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


def _patch_failing_stream(monkeypatch):
    """fake run_agent_stream：迭代时抛网关通道异常（口径与真实运行原语一致）。"""
    async def failing(agent, sys_prompt, user_prompt):
        raise RuntimeError(_GATEWAY_ERROR)
        yield  # noqa: B901  pragma: no cover —— 使其成为 async generator
    monkeypatch.setattr(structured_llm, "run_agent_stream", failing)


def _patch_ok_stream(monkeypatch):
    async def ok(agent, sys_prompt, user_prompt):
        yield ("thinking", "思考片段")
        yield ("text", _MODEL_RAW)
        # 模拟真实运行原语的 final 校验：graph 收尾时以最终 raw 调 validate_fn
        validate_fn = getattr(agent, "_text_validate_fn", None)
        if validate_fn is not None:
            validate_fn(_MODEL_RAW)
    monkeypatch.setattr(structured_llm, "run_agent_stream", ok)


def _patch_empty_stream(monkeypatch):
    """fake run_agent_stream：不抛异常但零正文（深度推理溢出 3 轮空返回的口径）。"""
    async def empty(agent, sys_prompt, user_prompt):
        return
        yield  # noqa: B901  pragma: no cover
    monkeypatch.setattr(structured_llm, "run_agent_stream", empty)


def _patch_build_spy(monkeypatch):
    """记录 build_text_agent 收到的 model_name（真实工厂照常执行，仍不发网络请求）。"""
    calls = []
    real_build = structured_llm.build_text_agent

    def spy(cfg, **kwargs):
        calls.append({"model_name": kwargs.get("model_name")})
        return real_build(cfg, **kwargs)

    monkeypatch.setattr(structured_llm, "build_text_agent", spy)
    return calls


# ---------------------------------------------------------------------------
# 1) build_text_agent：protocol 分支 / responses_base 派生 / model_name 接线
# ---------------------------------------------------------------------------

def test_responses_base_derivation_rules():
    # 讯飞 v2（Chat Completions）base → /v1（Responses 端点与其并存）
    cfg = StudioConfig(api_base="https://maas-api.cn-huabei-1.xf-yun.com/v2", api_key="k")
    assert structured_llm._responses_api_base(cfg) == "https://maas-api.cn-huabei-1.xf-yun.com/v1"
    # 非 /v2 结尾原样使用
    cfg_plain = StudioConfig(api_base="https://api.openai.com/v1", api_key="k")
    assert structured_llm._responses_api_base(cfg_plain) == "https://api.openai.com/v1"
    # 自定义 script_responses_api_base 非空时优先（去尾斜杠）
    cfg_custom = StudioConfig(
        api_base="https://maas-api.cn-huabei-1.xf-yun.com/v2",
        api_key="k",
        script_responses_api_base="https://custom.example.com/v3/",
    )
    assert structured_llm._responses_api_base(cfg_custom) == "https://custom.example.com/v3"


def test_build_text_agent_protocol_branches():
    responses_cfg = StudioConfig(
        api_base="https://maas-api.cn-huabei-1.xf-yun.com/v2",
        api_key="mock-key",
        models=ModelsConfig(text=_TEXT_MODEL),
        script_protocol="openai_responses",
    )
    agent = structured_llm.build_text_agent(responses_cfg, model_name=_SCRIPT_MODEL)
    assert isinstance(agent.model, OpenAIResponsesModel), "responses 协议须构造 OpenAIResponsesModel"
    assert agent._protocol == "openai_responses"
    assert agent.model.model_name == _SCRIPT_MODEL
    assert agent.model.provider.base_url.rstrip("/").endswith("/v1"), \
        "Responses provider base 须由 /v2 派生为 /v1（SDK 在其后拼 /responses）"

    rebuilt = structured_llm._rebuild_agent_for_upgrade(agent, 32768)
    assert isinstance(rebuilt.model, OpenAIResponsesModel), "溢出提档重建须保留 responses 协议"
    assert rebuilt._protocol == "openai_responses"

    chat_cfg = StudioConfig(
        api_base="https://mock.invalid/v1",
        api_key="mock-key",
        models=ModelsConfig(text=_TEXT_MODEL),
        script_protocol="openai_chat",
    )
    chat_agent = structured_llm.build_text_agent(chat_cfg, model_name=_SCRIPT_MODEL)
    assert isinstance(chat_agent.model, OpenAIChatModel)
    assert chat_agent._protocol == "openai_chat"
    assert chat_agent.model.provider.base_url.rstrip("/").endswith("/v1")

    rebuilt_chat = structured_llm._rebuild_agent_for_upgrade(chat_agent, 32768)
    assert isinstance(rebuilt_chat.model, OpenAIChatModel), "chat 通道提档重建不得改走 responses"


def test_build_text_agent_unknown_protocol_falls_back_to_chat(caplog):
    cfg = StudioConfig(
        api_base="https://mock.invalid/v1",
        api_key="mock-key",
        models=ModelsConfig(text=_TEXT_MODEL),
        script_protocol="websocket",
    )
    with caplog.at_level(logging.WARNING, logger="server.core.structured_llm"):
        agent = structured_llm.build_text_agent(cfg)
    assert isinstance(agent.model, OpenAIChatModel), "未知协议按 openai_chat 处理"
    assert agent._protocol == "openai_chat"
    assert any("websocket" in record.message for record in caplog.records), "未知协议须告警"


def test_responses_protocol_carries_reasoning_effort():
    cfg = StudioConfig(
        api_base="https://maas-api.cn-huabei-1.xf-yun.com/v2",
        api_key="mock-key",
        models=ModelsConfig(text=_TEXT_MODEL),
        script_reasoning_effort="low",
    )
    agent = structured_llm.build_text_agent(
        cfg, reasoning_effort=cfg.script_reasoning_effort or None
    )
    assert agent.model_settings.get("openai_reasoning_effort") == "low", \
        "Responses 通道 effort 走同一 ModelSettings 键（pydantic-ai 映射为 reasoning.effort 发出）"
    assert agent._reasoning_effort == "low"

    empty_cfg = StudioConfig(
        api_base="https://maas-api.cn-huabei-1.xf-yun.com/v2",
        api_key="mock-key",
        models=ModelsConfig(text=_TEXT_MODEL),
    )
    empty_agent = structured_llm.build_text_agent(empty_cfg)
    assert not (empty_agent.model_settings or {}).get("openai_reasoning_effort"), \
        "effort 为空不得随请求发出（沿用网关默认）"


def test_build_text_agent_model_name_wiring():
    cfg = StudioConfig(
        api_base="https://mock.invalid/v1",
        api_key="mock-gateway-key",
        models=ModelsConfig(text=_TEXT_MODEL, script=_SCRIPT_MODEL),
    )
    agent = structured_llm.build_text_agent(cfg, model_name=_SCRIPT_MODEL)
    assert agent.model.model_name == _SCRIPT_MODEL, "显式 model_name 须用于构建模型"
    assert agent._model_name == _SCRIPT_MODEL

    default_agent = structured_llm.build_text_agent(cfg)
    assert default_agent.model.model_name == _TEXT_MODEL, "不传 model_name 保持既有行为（cfg.models.text）"

    rebuilt = structured_llm._rebuild_agent_for_upgrade(agent, 32768)
    assert rebuilt.model.model_name == _SCRIPT_MODEL, "溢出提档重建须沿用同一剧本模型"

    script_only_cfg = StudioConfig(
        api_base="https://mock.invalid/v1",
        api_key="mock-gateway-key",
        models=ModelsConfig(text="", script=_SCRIPT_MODEL),
    )
    script_only_agent = structured_llm.build_text_agent(script_only_cfg, model_name=_SCRIPT_MODEL)
    assert script_only_agent.model.model_name == _SCRIPT_MODEL, "只配剧本模型时不得误报文本模型未配置"


def test_studio_config_script_channel_defaults():
    cfg = StudioConfig()
    assert cfg.script_protocol == "openai_responses", "通道协议默认 Responses（C-CHANNEL@1）"
    assert cfg.script_responses_api_base == ""
    assert cfg.script_max_tokens is None, \
        "输出预算默认不设限（C-BUDGET@3：None = 不传 max_tokens 参数，模型自然写完；" \
        "探针实证网关无小默认值拦截，行业主流对长文创作默认不传）"


def test_build_text_agent_unlimited_mode_omits_max_tokens():
    """C-BUDGET@3：max_tokens=None 时 model_settings 不含 max_tokens 键（PydanticAI
    层不传该参数）；>0 显式设值保留既有传参行为。_max_tokens 原样挂载供护栏分模式。"""
    cfg = StudioConfig(
        api_base="https://mock.invalid/v1",
        api_key="mock-gateway-key",
        models=ModelsConfig(text=_TEXT_MODEL),
    )
    unlimited_agent = structured_llm.build_text_agent(cfg, model_name=_SCRIPT_MODEL)
    assert unlimited_agent._max_tokens is None
    assert "max_tokens" not in (unlimited_agent.model_settings or {}), \
        "不设限模式不得向 ModelSettings 传 max_tokens（模型自然写完）"

    explicit_agent = structured_llm.build_text_agent(
        cfg, model_name=_SCRIPT_MODEL, max_tokens=50000)
    assert explicit_agent.model_settings.get("max_tokens") == 50000, \
        "显式设值（>0）保留既有传参行为（硬上限护栏模式）"


def test_studio_config_null_max_tokens_loads_as_none(tmp_path):
    """C-BUDGET@3：studio_config.json 的 "script_max_tokens": null 加载为 None
    （不设限语义），script.py 无数字兜底直接透传。"""
    (tmp_path / "studio_config.json").write_text(
        json.dumps({"script_max_tokens": None}, ensure_ascii=False), encoding="utf-8")
    cfg = load_config(str(tmp_path))
    assert cfg.script_max_tokens is None


# ---------------------------------------------------------------------------
# 2) DraftRenderValidator 字数下限门（C-FLOOR@1）
# ---------------------------------------------------------------------------

def test_draft_render_validator_floor_blocks_short_script():
    validator = draft_to_text.DraftRenderValidator(ep=1, min_chars=1800)
    ok, errors = validator(_chapter_raw_json("短" * 100))
    assert ok is False
    assert validator.rendered == "", "被拦截的稿不得暂存正文"
    assert errors and "剧本正文" in errors[-1] and "低于下限 1800 字" in errors[-1]
    assert "请按原文逐段覆盖重写" in errors[-1]


def test_draft_render_validator_floor_passes_long_script():
    validator = draft_to_text.DraftRenderValidator(ep=1, min_chars=1800)
    ok, errors = validator(_MODEL_RAW)
    assert ok is True and errors == []
    assert validator.rendered == _SCRIPT_BODY


def test_draft_render_validator_floor_disabled_by_default():
    validator = draft_to_text.DraftRenderValidator(ep=1)  # min_chars 缺省 0
    ok, errors = validator(_chapter_raw_json("短" * 50))
    assert ok is True and errors == [] and validator.rendered, \
        "min_chars=0 不加门，行为与现状一致（精修通道不受影响）"


# ---------------------------------------------------------------------------
# 3) /api/drama/initialize/stream：网关异常 → 显式失败（error + ok=false，不落盘）
# ---------------------------------------------------------------------------

async def test_initialize_stream_gateway_error_reports_failure(project_dir, monkeypatch):
    _patch_failing_stream(monkeypatch)
    events = await _run_script({"project": "demo", "chapter": 1})
    names = [name for name, _ in events]

    assert "error" in names, "网关通道异常必须发 error 事件"
    assert "done" not in names, "终态只能有一个：失败走 error，不得再补 done"
    assert names.index("request_finished") < names.index("error"), "error 必须是最后一个终态帧"

    err = _first(events, "error")
    assert err["stage"] == "script_draft"
    assert _GATEWAY_ERROR in err["error"], "error.error 须含异常摘要"
    assert len(err["error"]) <= 300

    assert _first(events, "request_finished")["ok"] is False
    assert err["ok"] is False

    assert _TEMPLATE_MARK not in json.dumps(events, ensure_ascii=False), "不得静默下发兜底模板"
    assert not os.path.isfile(os.path.join(project_dir, "scripts", "ch-001.md")), \
        "失败不得落盘剧本文件"


async def test_initialize_stream_empty_output_reports_failure(project_dir, monkeypatch):
    _patch_empty_stream(monkeypatch)
    events = await _run_script({"project": "demo", "chapter": 1})
    names = [name for name, _ in events]

    assert "error" in names, "零正文（溢出空返回）同样必须显式失败"
    err = _first(events, "error")
    assert err["stage"] == "script_draft"
    assert err["error"]
    assert _first(events, "request_finished")["ok"] is False
    assert "done" not in names
    assert _TEMPLATE_MARK not in json.dumps(events, ensure_ascii=False)
    assert not os.path.isfile(os.path.join(project_dir, "scripts", "ch-001.md"))


async def test_initialize_stream_success_uses_script_model(project_dir, monkeypatch):
    build_calls = _patch_build_spy(monkeypatch)
    _patch_ok_stream(monkeypatch)
    events = await _run_script({"project": "demo", "chapter": 1})
    names = [name for name, _ in events]

    assert build_calls[0]["model_name"] == _SCRIPT_MODEL, \
        "端点须把项目配置的剧本模型（models.script）接到 PydanticAI 通道"
    assert "error" not in names
    assert _first(events, "request_finished")["ok"] is True
    done = _first(events, "done")
    assert done["ok"] is True
    assert done["script_content"] == _SCRIPT_BODY, \
        "done.script_content 是校验器拼好的剧本正文（JSON 只是传输形态）"

    out_file = os.path.join(project_dir, "scripts", "ch-001.md")
    assert os.path.isfile(out_file)
    with open(out_file, "r", encoding="utf-8") as f:
        assert f.read() == _SCRIPT_BODY, "成功路径落盘的应是拼装后的剧本正文"


# ---------------------------------------------------------------------------
# 4) 备份（C-BACKUP@1）与 target_seconds 真源（C-SECONDS@1）
# ---------------------------------------------------------------------------

def test_chapter_target_seconds_follows_budget_truth_source(project_dir):
    # 时长真源唯一：router 侧取值必须与 chapter_budget.target_seconds_for 逐字一致
    # （R6：计划缺失/无字数时的兜底也由真源函数决定，router 不自带第二份默认值）
    assert script_router._chapter_target_seconds(project_dir, 1) == \
        chapter_budget.target_seconds_for({}, 1)

    plan = {
        "schema_version": 4,
        "plan_id": "plan-seconds",
        "revision": 1,
        "status": "ready",
        "planning_method": "chapter_direct",
        "source_hash": "stub-hash",
        "chapters": [{
            "chapter": 1,
            "chapter_id": "CH-001",
            "title": "古神塔之影",
            "summary": "",
            "entering_state": "",
            "hook": "",
            "goal": "",
            "opposition": "",
            "first_strategy": "",
            "turn": "",
            "state_changes": [],
            "chars": 560,
        }],
    }
    with open(os.path.join(project_dir, "chapter_plan.json"), "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False)
    assert script_router._chapter_target_seconds(project_dir, 1) == \
        chapter_budget.target_seconds_for(plan, 1)


async def test_initialize_stream_success_backs_up_old_script(project_dir, monkeypatch):
    old_path = os.path.join(project_dir, "scripts", "ch-001.md")
    with open(old_path, "w", encoding="utf-8") as f:
        f.write(_OLD_SCRIPT)

    _patch_ok_stream(monkeypatch)
    events = await _run_script({"project": "demo", "chapter": 1})
    names = [name for name, _ in events]

    assert "error" not in names
    done = _first(events, "done")
    assert done["ok"] is True
    assert done["script_content"] == _SCRIPT_BODY

    # 旧稿备份写入 deliver/.versions/ch-001/（ch-001.md.scriptgen.<时间戳>）
    versions_dir = os.path.join(project_dir, "deliver", ".versions", "ch-001")
    backups = [name for name in os.listdir(versions_dir) if name.startswith("ch-001.md.scriptgen.")]
    assert len(backups) == 1, "落盘前须产生恰好一份 scriptgen 备份"
    with open(os.path.join(versions_dir, backups[0]), "r", encoding="utf-8") as f:
        assert f.read() == _OLD_SCRIPT, "备份内容须为旧稿原文"
    with open(old_path, "r", encoding="utf-8") as f:
        assert f.read() == _SCRIPT_BODY, "新稿照常落盘为拼装正文"


async def test_initialize_stream_success_no_backup_without_old_script(project_dir, monkeypatch):
    _patch_ok_stream(monkeypatch)
    events = await _run_script({"project": "demo", "chapter": 1})

    assert _first(events, "done")["ok"] is True
    versions_dir = os.path.join(project_dir, "deliver", ".versions", "ch-001")
    assert not os.path.isdir(versions_dir), "无旧稿不得产生备份目录"


# ---------------------------------------------------------------------------
# 5) /api/script/refine/stream：网关异常 → 显式失败（不覆盖旧稿、不记精修日志）
# ---------------------------------------------------------------------------

async def test_refine_stream_gateway_error_reports_failure(project_dir, monkeypatch):
    old_path = os.path.join(project_dir, "scripts", "ch-001.md")
    with open(old_path, "w", encoding="utf-8") as f:
        f.write("旧剧本正文，不应被失败路径覆盖")

    _patch_failing_stream(monkeypatch)
    events = await _run_script({"project": "demo", "chapter": 1, "notes": "润色"}, "script_refine")
    names = [name for name, _ in events]

    assert "error" in names
    assert "done" not in names
    assert names.index("request_finished") < names.index("error")
    err = _first(events, "error")
    assert err["stage"] == "script_draft"
    assert _GATEWAY_ERROR in err["error"]
    assert _first(events, "request_finished")["ok"] is False
    assert err["ok"] is False

    with open(old_path, "r", encoding="utf-8") as f:
        assert f.read() == "旧剧本正文，不应被失败路径覆盖", "失败不得覆盖既有剧本文件"
    assert not os.path.isfile(os.path.join(project_dir, ".studio", "refine-log.json")), \
        "失败不记精修日志"


async def test_refine_stream_success_flow(project_dir, monkeypatch):
    old_path = os.path.join(project_dir, "scripts", "ch-001.md")
    with open(old_path, "w", encoding="utf-8") as f:
        f.write("旧剧本正文")

    build_calls = _patch_build_spy(monkeypatch)
    _patch_ok_stream(monkeypatch)
    events = await _run_script({"project": "demo", "chapter": 1, "notes": "润色"}, "script_refine")
    names = [name for name, _ in events]

    assert "error" not in names
    assert build_calls[0]["model_name"] == _SCRIPT_MODEL, "精修端点同样接线剧本模型"
    assert _first(events, "request_finished")["ok"] is True
    done = _first(events, "done")
    assert done["ok"] is True
    assert done["script_content"] == _SCRIPT_BODY
    with open(old_path, "r", encoding="utf-8") as f:
        assert f.read() == _SCRIPT_BODY
    assert os.path.isfile(os.path.join(project_dir, ".studio", "refine-log.json")), \
        "成功路径照常记精修日志"