# -*- coding: utf-8 -*-
"""写剧本链路「模型自修复」闭环的验收测试。

对应改造：`/api/drama/initialize` 校验失败时不再直接把 422 弹给用户，
而是把结构校验错误与原文证据喂回模型自己改（默认 2 轮、可关）。

全程 fake 客户端 + 本地临时目录：零网络、零真实付费模型调用。
"""

import copy
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import episode_plan  # noqa: E402
import llm_cancellation  # noqa: E402
import script_editorial  # noqa: E402
import studio_server  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402

SOURCE = "第一章 祠堂\n叶飞走进祠堂。对手挡住他。证据落在石阶上。\n"
REQUEST_ID = "11111111-1111-4111-8111-111111111111"

# 通过 v2 结构校验的完整草稿（台账合并后的形态）。B4 双层交付后，模型回复拆成
# 「净稿（script_draft）+ 出处台账（script_editorial）」两段：净稿由 strip_editorial
# 从这份完整稿剥出；坏版本删掉 episode_intent.turn 制造剧本层校验错误（净稿阶段
# 根本不存在 source_map，引文类错误只能出现在台账阶段，见 test_script_editorial）。
GOOD_DRAFT = {
    "schema_version": 2,
    "title": "证据现身",
    "summary": "叶飞进入祠堂索回证据，对手阻拦，证据在争执中露出新的名字。",
    "episode_intent": {"promise": "证据现身", "protagonist_goal": "拿回证据",
                       "antagonist_pressure": "对手挡路", "turn": "证据露出名字",
                       "hook_question": "名字是谁的"},
    "source_map": [
        {"id": "S1", "quote": "叶飞走进祠堂", "location": "第1章/1", "role": "action"},
        {"id": "S2", "quote": "对手挡住他", "location": "第1章/2", "role": "action"},
        {"id": "S3", "quote": "证据落在石阶上", "location": "第1章/3", "role": "prop"},
    ],
    "characters": [
        {"name": "叶飞", "role": "主角", "goal": "拿回证据", "obstacle": "对手",
         "arc_state": "寻找→发现线索", "visual_anchor": "青衫", "voice_profile": "低沉",
         "source_refs": ["S1"]},
        {"name": "对手", "role": "对手", "goal": "扣住证据", "obstacle": "叶飞",
         "arc_state": "拦截→暴露", "visual_anchor": "黑袍", "voice_profile": "冷硬",
         "source_refs": ["S2"]},
    ],
    "adaptation_log": [{"source_refs": ["S1", "S2", "S3"], "operation": "retain",
                        "reason": "保留核心冲突"}],
    "relationship_deltas": [],
    "props_threads": [],
    "open_questions": [],
    "scenes": [{
        "name": "祠堂 · 日 · 内", "function": "引爆争夺", "objective": "拿回证据",
        "obstacle": "对手挡路", "tactic": "逼近后抢夺", "subtext": "双方都想确认对方底牌",
        "value_start": "证据无主", "value_end": "证据带出新名字", "visual_anchor": "石阶与证据",
        "source_refs": ["S1", "S2", "S3"],
        "beats": [
            {"type": "action", "text": "叶飞走进祠堂，停在石阶下。", "source_refs": ["S1"]},
            {"type": "dialogue", "speaker": "叶飞", "mark": "", "text": "把证据还给我。",
             "function": "施压", "source_refs": ["S1"]},
            {"type": "action", "text": "对手横跨一步挡住石阶，证据滑到地面。",
             "source_refs": ["S2", "S3"]},
            # 剧本完整性复检（C-SCRIPT-COMPLETENESS@1）的夹具前提：本集契约的
            # local_payoff / exit_state / next_episode_first_action 与集末钩子必须在
            # 最后一场正文里落地，否则「结构修复通过」之后还会被判「没写完」。
            # 只补草稿内容：本组用例验证的仍是「首轮结构错误 → 自动修复 1 轮后通过」，
            # BAD_DRAFT 依旧只改一条引文制造结构错误，修复分支照旧被覆盖。
            {"type": "action", "text": "叶飞翻看族谱夹层，确认有人来过。", "source_refs": ["S1"]},
            {"type": "action", "text": "夹层里的线索指向二叔。", "source_refs": ["S3"]},
            {"type": "dialogue", "speaker": "叶飞", "mark": "",
             "text": "这个名字是谁的？我得追查铜钥匙。", "function": "追问",
             "source_refs": ["S3"]},
        ],
    }],
    "hook": {"type": "信息缺口", "trigger": "证据上的名字露出一角",
             "question": "这个名字是谁的？", "source_refs": ["S3"]},
}

GOOD_CLEAN = script_editorial.strip_editorial(GOOD_DRAFT)

BAD_CLEAN = copy.deepcopy(GOOD_CLEAN)
del BAD_CLEAN["episode_intent"]["turn"]

# 出处台账：只读净稿的逐场逐拍回指（本剧只有 1 场 6 拍，说话人只有叶飞）。
EDITORIAL = {key: copy.deepcopy(GOOD_DRAFT[key])
             for key in script_editorial.EDITORIAL_KEYS}
EDITORIAL["scene_refs"] = [{
    "scene": 1, "source_refs": ["S1", "S2", "S3"],
    "beats": [
        {"beat": 1, "source_refs": ["S1"]},
        {"beat": 2, "source_refs": ["S1"]},
        {"beat": 3, "source_refs": ["S2", "S3"]},
        {"beat": 4, "source_refs": ["S1"]},
        {"beat": 5, "source_refs": ["S3"]},
        {"beat": 6, "source_refs": ["S3"]},
    ],
}]
EDITORIAL["hook_source_refs"] = ["S3"]


class ScriptModel:
    """fake SiliconFlowClient：按调用顺序吐出预置草稿，记录 messages。"""

    def __init__(self, replies, cancel_on_first=False):
        self.replies = [copy.deepcopy(item) for item in replies]
        self.calls = []
        self.cancel_on_first = cancel_on_first
        self.cancel_project = ""

    def next_reply(self, messages):
        self.calls.append(copy.deepcopy(messages))
        if self.cancel_on_first and len(self.calls) == 1:
            llm_cancellation.REGISTRY.request_cancel(REQUEST_ID, self.cancel_project)
        return copy.deepcopy(self.replies[min(len(self.calls) - 1, len(self.replies) - 1)])

    def chat_structured(self, messages, model="", temperature=0.3, label="",
                        meta=None, on_status=None, on_raw=None, **kwargs):
        result = self.next_reply(messages)
        if on_raw is not None:
            on_raw(json.dumps(result, ensure_ascii=False))
        return result

    def chat_structured_stream(self, messages, model="", temperature=0.3, label="",
                               meta=None, on_delta=None, on_status=None, on_raw=None,
                               on_reasoning=None, **kwargs):
        result = self.next_reply(messages)
        raw = json.dumps(result, ensure_ascii=False)
        if on_raw is not None:
            on_raw(raw)
        if on_delta is not None:
            for offset in range(0, len(raw), 64):
                on_delta(raw[offset:offset + 64])
        return result


@pytest.fixture
def project_and_model(monkeypatch):
    """临时剧目 + 已锁定分集计划 + fake 模型；返回 (project, model_holder)。"""
    project = tempfile.mkdtemp(prefix="script-repair-", dir=ROOT)
    os.makedirs(project, exist_ok=True)
    with open(os.path.join(project, "00-原著全文.txt"), "w", encoding="utf-8") as stream:
        stream.write(SOURCE)
    plan = episode_plan.build_semantic_plan(SOURCE, {"episodes": [{
        "ep": 1, "episode_id": "EP-001",
        "source_spans": [{"chapter": 1, "start_line": 1, "end_line": 2,
                          "source_refs": ["CH-001"]}],
        "title": "祠堂印记", "entering_state": "林晚进入祠堂",
        "hook": "族谱夹层露出印记", "goal": "查清印记来源",
        "opposition": "有人动过族谱", "first_strategy": "掀开族谱夹层",
        "turn": "发现陌生印记", "local_payoff": "确认有人来过",
        "exit_state": "线索指向二叔", "next_episode_first_action": "追查铜钥匙",
        # 先列后拆：一集一处不可逆状态变化（计划必须带清单依据）。
        "state_changes": [{
            "ordinal": 1, "change": "线索指向二叔",
            "evidence": "第 1 章第 1-2 行", "hook": "族谱夹层露出印记",
        }],
    }]})
    studio_server.save_episode_plan(project, plan)

    holder = {"model": None}

    def client_factory(*args, **kwargs):
        return holder["model"]

    monkeypatch.setattr(studio_server, "SiliconFlowClient", client_factory)
    monkeypatch.setattr(
        studio_server.studio_config, "load_config",
        lambda _project: {"api_key": "test-key", "api_base": "https://example.invalid/v1",
                          "models": {"text": "fake-text-model"}})
    llm_cancellation.REGISTRY.reset()
    yield project, holder
    shutil.rmtree(project, ignore_errors=True)


@pytest.fixture
def studio_server_url(project_and_model):
    """起一个本地回环 server，返回 (base_url, holder)。"""
    project, holder = project_and_model
    previous = studio_server.StudioHandler.active_project_dir
    studio_server.StudioHandler.active_project_dir = project

    class QuietHandler(studio_server.StudioHandler):
        def log_message(self, _format, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield "http://127.0.0.1:%d" % server.server_port, project, holder
    finally:
        server.shutdown()
        server.server_close()
        worker.join(2)
        studio_server.StudioHandler.active_project_dir = previous


def _payload(project, auto_repair=None, with_request_id=False):
    styles = studio_server.pipeline_spec.style_model()
    base = "3D CG"
    group = next(item["code"] for item in styles["groups"]
                 if item["card"] == styles["base_to_card"][base])
    body = {
        "project": project, "name": "验证剧目", "style_base": base,
        "style_group": group, "seam_strategy": "硬切", "ep": 1,
    }
    if auto_repair is not None:
        body["auto_repair"] = auto_repair
    if with_request_id:
        body["request_id"] = REQUEST_ID
    return body


def _post(url, payload, stream=False):
    path = "/api/drama/initialize/stream" if stream else "/api/drama/initialize"
    headers = {"Content-Type": "application/json"}
    if stream:
        headers["Accept"] = "text/event-stream"
    request = urllib.request.Request(
        url + path, json.dumps(payload).encode("utf-8"), headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8")


def _sse_events(raw):
    events = []
    for block in raw.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        event, data = None, None
        for line in block.splitlines():
            if line.startswith("event: "):
                event = line[7:].strip()
            elif line.startswith("data: "):
                data = line[6:].strip()
        if event is not None:
            events.append({"event": event, "data": json.loads(data or "{}")})
    return events


def test_repair_round_passes_and_saves_without_failed_draft(project_and_model,
                                                           studio_server_url):
    url, project, holder = studio_server_url
    holder["model"] = ScriptModel([BAD_CLEAN, GOOD_CLEAN, EDITORIAL])

    status, body = _post(url, _payload(project))
    result = json.loads(body)

    assert status == 200, body
    assert result["ok"] is True
    assert result["diagnostics"]["errors"] == []
    assert "把证据还给我。" in result["script_content"]
    # 初次 + 第 1 轮修复 + 出处台账 = 3 次模型调用；没有第 4 次。
    assert len(holder["model"].calls) == 3
    # 修复指令：带上一版完整 JSON + 校验问题 + 原文片段，且不堆叠历史。
    repair_messages = holder["model"].calls[1]
    assert len(repair_messages) == 3
    repair_instruction = repair_messages[-1]["content"]
    assert "【上一版剧本 JSON】" in repair_instruction
    assert "【校验器发现的问题】" in repair_instruction
    assert "episode_intent 缺少 turn" in repair_instruction
    assert "叶飞走进祠堂。对手挡住他。" in repair_instruction
    # 第 3 次调用是出处台账：净稿以只读身份进场。
    assert "只读" in holder["model"].calls[2][-1]["content"]
    assert not os.path.isfile(os.path.join(
        project, ".studio", "script-drafts", "ep-001.failed.json"))
    # 非流式没有 SSE 通道：修复轮信息进入 execution_log，与流式 progress 等价。
    assert any("第 1 轮自动修正" in line for line in result["execution_log"])


def test_two_repair_rounds_still_fail_writes_repair_history(studio_server_url):
    url, project, holder = studio_server_url
    holder["model"] = ScriptModel([BAD_CLEAN, BAD_CLEAN, BAD_CLEAN])

    status, body = _post(url, _payload(project))
    result = json.loads(body)

    assert status == 422, body
    assert result["ok"] is False
    assert "自动修正 2 轮" in result["error"]
    assert len(result["repair_history"]) == 2
    assert [item["round"] for item in result["repair_history"]] == [1, 2]
    assert len(holder["model"].calls) == 3  # 初次 + 2 轮，绝不无限重试

    saved = json.load(open(os.path.join(
        project, ".studio", "script-drafts", "ep-001.failed.json"), encoding="utf-8"))
    assert len(saved["repair_history"]) == 2
    assert saved["repair_history"][0]["round"] == 1
    assert any("episode_intent 缺少 turn" in item
               for item in saved["repair_history"][0]["issues"])


def test_auto_repair_false_keeps_single_call_and_old_message(studio_server_url):
    url, project, holder = studio_server_url
    holder["model"] = ScriptModel([BAD_CLEAN, GOOD_CLEAN])

    status, body = _post(url, _payload(project, auto_repair=False))
    result = json.loads(body)

    assert status == 422, body
    assert len(holder["model"].calls) == 1
    assert result["repair_history"] == []
    assert "不会自动重试" in result["error"]
    saved = json.load(open(os.path.join(
        project, ".studio", "script-drafts", "ep-001.failed.json"), encoding="utf-8"))
    assert saved["repair_history"] == []


def test_cancel_before_repair_returns_cancelled_without_retry(studio_server_url):
    url, project, holder = studio_server_url
    model = ScriptModel([BAD_CLEAN, GOOD_CLEAN], cancel_on_first=True)
    model.cancel_project = os.path.normcase(os.path.realpath(os.path.abspath(project)))
    holder["model"] = model

    status, body = _post(url, _payload(project, with_request_id=True))
    result = json.loads(body)

    assert status == 409, body
    assert result["cancelled"] is True
    assert len(model.calls) == 1  # 取消后不再发起修复请求
    assert not os.path.isfile(os.path.join(
        project, ".studio", "script-drafts", "ep-001.failed.json"))


def test_stream_emits_repairing_progress_and_retries(studio_server_url):
    url, project, holder = studio_server_url
    holder["model"] = ScriptModel([BAD_CLEAN, GOOD_CLEAN, EDITORIAL])

    status, raw = _post(url, _payload(project), stream=True)
    events = _sse_events(raw)

    assert status == 200, raw[:500]
    repairing = [item for item in events
                 if item["event"] == "progress"
                 and item["data"].get("stage") == "repairing"]
    assert len(repairing) == 1, [item["event"] for item in events]
    assert "第 1 轮自动修正" in repairing[0]["data"]["message"]
    assert "episode_intent 缺少 turn" in repairing[0]["data"]["message"]
    assert events[-1]["event"] == "done", events[-1]
    assert len(holder["model"].calls) == 3


def test_stream_speakerless_ambient_line_does_not_abort_generation(studio_server_url):
    """回归用户截图（2026-11-11）：一句没有说话人的环境音描写不得打断流式生成。

    事故链路：模型把「一声声惨叫，穿过地窖木板，钻进他耳朵里。」写成
    `type=dialogue` 却漏了 `speaker`；流式增量预览 `script_scene_preview`
    调严格渲染器抛 ValueError，异常从 `on_script_delta` 冒泡，整个请求被判
    「这次请求没成功 / 重试」，而模型当时还在写、前几段正文都已产出。
    这里用 fake 客户端走**完整** `/api/drama/initialize/stream` 复刻该输入，
    断言：请求成功、正文不丢、不编造说话人。
    """
    url, project, holder = studio_server_url
    ambient = "一声声惨叫，穿过地窖木板，钻进他耳朵里。"
    clean = copy.deepcopy(GOOD_CLEAN)
    # 替换一个动作拍：预览阶段看到的是原始 dialogue（无 speaker），
    # 落稿诊断再把它先修再审、原地改判回 action。
    clean["scenes"][0]["beats"][3] = {"type": "dialogue", "text": ambient}
    holder["model"] = ScriptModel([clean, EDITORIAL])

    status, raw = _post(url, _payload(project), stream=True)
    events = _sse_events(raw)

    assert status == 200, raw[:600]
    assert events, "SSE 至少要发出事件"
    assert events[-1]["event"] == "done", [item["event"] for item in events][-6:]
    done = events[-1]["data"]
    assert done.get("ok") is True, done
    body = str(done.get("script_content") or "")
    assert ambient in body, "原文一字不丢"
    assert "：" + ambient not in body, "绝不替模型编一个说话人"
    assert "【动作】" + ambient in body, "归一为可见动作 / 音效行"


def test_stream_survives_any_preview_renderer_exception(monkeypatch,
                                                        studio_server_url):
    """反证：预览渲染器抛任何异常都不得打断模型生成（外层兜底必须生效）。

    上一条测的是「这次具体输入不再触发异常」；这条把 `script_scene_preview`
    整个换成必炸的实现，验证 `on_script_delta` 的 try/except 兜底确实存在——
    未来新增任何预览字段 / 格式判断，都不会重演「一句描写判死整集」。
    """
    def exploding_preview(_scene):
        raise ValueError("模拟未来新增的预览渲染异常")

    monkeypatch.setattr(studio_server, "script_scene_preview", exploding_preview)
    url, project, holder = studio_server_url
    holder["model"] = ScriptModel([GOOD_CLEAN, EDITORIAL])

    status, raw = _post(url, _payload(project), stream=True)
    events = _sse_events(raw)

    assert status == 200, raw[:600]
    assert events[-1]["event"] == "done", [item["event"] for item in events][-6:]
    assert events[-1]["data"].get("ok") is True, events[-1]["data"]


def test_stream_delivery_lands_ledgers_review_and_pipeline_evidence(studio_server_url):
    """闭环：流式正稿落盘后，六阶段的三份衍生物与面板证据都要实际看得见。

    回归一个真实缺口：生产链路只写正文，六阶段状态文件从没人写，面板把所有
    已完成剧目显示成「未开始」。现在交付后必须留下圆桌审核 + 三本账，并且
    读侧能从磁盘证据认出「正式剧本」阶段已有产物。
    """
    url, project, holder = studio_server_url
    holder["model"] = ScriptModel([GOOD_CLEAN, EDITORIAL])

    status, raw = _post(url, _payload(project), stream=True)
    events = _sse_events(raw)

    assert status == 200, raw[:600]
    assert events[-1]["data"].get("ok") is True, events[-1]["data"]
    review_path = os.path.join(project, ".studio", "roundtable", "ep-001.json")
    assert os.path.isfile(review_path), "正稿交付后应生成五席圆桌审核记录"
    review = json.load(open(review_path, encoding="utf-8"))
    assert review.get("findings"), "圆桌记录必须带具体意见，不能是空壳"
    assert os.path.isfile(os.path.join(project, ".studio",
                                       "continuity_ledger.json"))

    view = studio_server.script_pipeline_view(project, 1)
    assert view["evidence"]["script"] is True
    assert view["evidence"]["review"] is True
    script_stage = next(row for row in view["stages"] if row["id"] == "script")
    assert script_stage["inferred"] is True
    assert script_stage["authoritative_status"] == "NOT_STARTED"
    assert script_stage["status"] == "IN_PROGRESS"
    # 衍生物写失败不得回滚正文；正文仍须一字不差地留在盘上
    body = studio_server.script_draft_path(project, 1)
    assert os.path.isfile(body)
    assert "把证据还给我。" in open(body, encoding="utf-8").read()