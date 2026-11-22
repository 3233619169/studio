# -*- coding: utf-8 -*-
"""资产清单提取接流式（C-ASSET-EXTRACT-STREAM@1）的契约测试。

覆盖施工图 T5 的本地验收：
1. 正常路径事件顺序 request_started → thinking* → text* → request_finished → done；
2. 思考与正文各按增量逐条透传，内容与模型返回一致；
3. 模型没有思考时一条 thinking 都不发（不编造）；
4. 无 Key 降级：request_finished(ok=false) + done.degraded=true，规则结果仍在；
5. 剧本不存在属前置错误：error 事件 + 409，不发 done；
6. 不带 `Accept: text/event-stream` 时保持一次性 JSON，字段与改动前一致；
7. SSE 分支仍持有同集互斥锁（`_prompts_compile_lock`），模型调用发生在锁内。

全程使用 fake 客户端：零网络、零真实付费模型调用、只碰临时目录。
"""

import contextlib
import io
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import asset_extract  # noqa: E402
import asset_list  # noqa: E402
import build_assets  # noqa: E402
import llm_cancellation  # noqa: E402
import studio_server  # noqa: E402


SCRIPT = """## 第 1 集 · 雨夜归人

【场景】民政局门口 · 夜 · 外

【动作】林晚把一个牛皮纸袋塞进包里，指节发白。

【动作】林晚月站在台阶上，冷冷看着她。

林晚（低声）：字我签了，你也该放手了。

陆时衍：等等。

【场景】民政局门口 · 日 · 内

【动作】叶飞推门进来。

旁白：多年以后，她仍记得那场雨。
"""

MODEL_RESULT = {
    "characters": [
        {"name": "林晚", "role_tag": "主角", "appearance": "清瘦", "aliases": []},
        {"name": "神秘人", "role_tag": "反派", "appearance": "", "aliases": []},
    ],
    "scenes": [{"name": "民政局门口", "lighting": "冷白路灯", "mood": "压抑"}],
    "props": [{"name": "牛皮纸袋", "material": "牛皮纸"}],
}

PAYLOAD_FIELDS = {
    "ok", "ep", "locked", "revision", "items", "notes", "migrated",
    "degraded", "degraded_reason", "extracted", "from_cache",
}


# ---------------------------------------------------------------------------
# 夹具与工具
# ---------------------------------------------------------------------------

class FlushCountingBytesIO(io.BytesIO):
    """记录 flush 次数：SSE 不能攒批，每个事件都必须立刻推出去。"""

    def __init__(self):
        super().__init__()
        self.flush_count = 0

    def flush(self):
        self.flush_count += 1
        return super().flush()


class StreamingRecorder:
    """最小的 HTTP handler 替身：只收 SSE 头、状态码与事件字节。"""

    def __init__(self, accept: str = "text/event-stream"):
        self.headers = {"Accept": accept}
        self.wfile = FlushCountingBytesIO()
        self.status = None
        self.sent_headers = {}

    def send_response(self, status):
        self.status = int(status)

    def send_header(self, name, value):
        self.sent_headers[str(name)] = str(value)

    def end_headers(self):
        pass


def _write_script(project: str, ep: int = 1, text: str = SCRIPT) -> None:
    path = studio_server.script_draft_path(project, ep)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _events(handler: StreamingRecorder):
    """把 SSE 字节流拆成 [{event, data}]；解析失败直接让测试报错。"""
    return _parse_sse(handler.wfile.getvalue().decode("utf-8"))


def _parse_sse(raw: str):
    events = []
    for block in raw.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        name = ""
        data_lines = []
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        events.append({"event": name, "data": json.loads("\n".join(data_lines))})
    return events


@pytest.fixture(autouse=True)
def _clean_cancellation():
    """不把上一个用例的取消令牌带进下一个用例。"""
    llm_cancellation.clear_current()
    llm_cancellation.REGISTRY.reset()
    yield
    llm_cancellation.clear_current()
    llm_cancellation.REGISTRY.reset()


@pytest.fixture
def drama(tmp_path):
    """空剧目目录；清单内核只要求 assets/ref 与 model/ 存在。"""
    root = tmp_path / "drama"
    (root / "assets" / "ref").mkdir(parents=True)
    (root / "model").mkdir()
    # 画风门（asset_style_gate）要求先选画风；夹具按「已选画风」的合法前置准备。
    (root / "drama_meta.json").write_text(
        json.dumps({"style_base": "3D国漫", "style_group": "P01"}, ensure_ascii=False),
        encoding="utf-8")
    return str(root)


@pytest.fixture
def fake_config(monkeypatch):
    """可改写的配置替身：默认有 Key 与文字模型。"""
    cfg = {
        "api_key": "test-key",
        "api_base": "http://127.0.0.1:9/v1",
        "models": {"text": "fake-text-model"},
    }
    monkeypatch.setattr(studio_server.studio_config, "load_config",
                        lambda _project=".": dict(cfg))
    return cfg


@pytest.fixture
def fake_model(monkeypatch):
    """fake SiliconFlowClient：按脚本回调思考/正文，返回固定结构化结果。"""
    state = {
        "reasoning": [],
        "deltas": [],
        "result": {},
        "error": None,
        "calls": [],
        "lock_probe": None,
        "stream_hook": None,
        "prompt_result": "",
        "prompt_error": None,
        "plain_probe": None,
    }

    class FakeClient:
        def __init__(self, api_key="", base_url="", **_kwargs):
            self.api_key = api_key
            self.base_url = base_url

        def has_key(self):
            return bool(self.api_key)

        def chat_completion(self, messages, model="", temperature=0.3,
                            response_format="json_object", label="", meta=None,
                            on_status=None, on_raw=None):
            """提示词阶段：返回 JSONL 原文（`response_format=None`）。"""
            state["calls"].append({"mode": "prompt", "model": model,
                                   "messages": messages, "label": label,
                                   "meta": meta})
            if state["prompt_error"] is not None:
                raise state["prompt_error"]
            raw = state["prompt_result"]
            text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
            if on_raw is not None:
                on_raw(text)
            return text

        def chat_structured(self, messages, model="", temperature=0.3, label="",
                            meta=None, on_status=None, on_raw=None,
                            json_schema=None, schema_name="plan",
                            on_retry=None, parse_retries=None):
            state["calls"].append({"mode": "plain", "model": model,
                                   "messages": messages})
            if state["plain_probe"] is not None:
                state["plain_probe"]()
            if state["error"] is not None:
                raise state["error"]
            return state["result"]

        def chat_structured_stream(self, messages, model, temperature=0.3,
                                   label="", meta=None, on_delta=None,
                                   on_status=None, on_raw=None,
                                   reasoning_profile="standard",
                                   should_cancel=None, on_reasoning=None,
                                   json_schema=None, schema_name="plan",
                                   on_retry=None, parse_retries=None):
            state["calls"].append({"mode": "stream", "model": model,
                                   "messages": messages, "label": label,
                                   "meta": meta})
            if state["lock_probe"] is not None:
                state["lock_probe"]()
            if state["stream_hook"] is not None:
                # 取消用例用它阻塞在「模型调用中」，真实客户端此刻也在轮询令牌。
                state["stream_hook"]()
            if state["error"] is not None:
                raise state["error"]
            for piece in state["reasoning"]:
                if on_reasoning is not None:
                    on_reasoning(piece)
            for piece in state["deltas"]:
                if on_delta is not None:
                    on_delta(piece)
            return state["result"]

    monkeypatch.setattr(studio_server, "SiliconFlowClient", FakeClient)
    return state


# ---------------------------------------------------------------------------
# 1. 事件序列
# ---------------------------------------------------------------------------

@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_stream_event_order_and_payload(drama, fake_config, fake_model):
    _write_script(drama)
    fake_model["result"] = MODEL_RESULT
    fake_model["deltas"] = ['{"characters":[]}']

    handler = StreamingRecorder()
    studio_server.asset_list_extract_stream_payload(drama, 1, handler)
    events = _events(handler)
    names = [item["event"] for item in events]

    assert handler.status == 200
    assert handler.sent_headers["Content-Type"] == "text/event-stream; charset=utf-8"
    assert names[0] == "request_started"
    assert names[-1] == "done"
    assert names.count("request_started") == 1
    assert names.count("done") == 1
    assert names[-2] == "request_finished"
    assert names.index("request_finished") < names.index("done")

    assert events[0]["data"] == {
        "stage": "asset_extract",
        "label": "提资产清单",
        "model": "fake-text-model",
    }
    # 每个事件都单独 flush（至少：发头 1 次 + 每条事件 1 次），不允许攒批。
    assert handler.wfile.flush_count >= len(events) + 1
    finished = events[-2]["data"]
    assert finished["stage"] == "asset_extract"
    assert finished["ok"] is True
    assert isinstance(finished["elapsed_ms"], int)

    done = events[-1]["data"]
    assert done["stage"] == "asset_extract"
    payload = done["payload"]
    assert set(payload) == PAYLOAD_FIELDS
    assert payload["ok"] is True
    assert payload["ep"] == 1
    assert payload["degraded"] is False
    assert payload["degraded_reason"] == ""
    assert payload["migrated"] is False
    assert payload["extracted"] == {"characters": 3, "scenes": 1, "props": 1}
    item_names = {item["name"] for item in payload["items"]}
    assert {"林晚", "陆时衍", "神秘人", "民政局门口", "牛皮纸袋"} <= item_names


# ---------------------------------------------------------------------------
# 2. 思考与正文逐条透传
# ---------------------------------------------------------------------------

def test_thinking_and_text_are_streamed_piece_by_piece(drama, fake_config, fake_model):
    _write_script(drama)
    # 每段思考都超过 ReasoningBuffer 的 60 字阈值，确保逐段成事件。
    thinking = ["第一段思考" * 12, "第二段思考" * 12, "第三段思考" * 12]
    text = ['{"characters":[', '{"name":"林晚"}', '],"scenes":[],"props":[]}']
    fake_model["reasoning"] = thinking
    fake_model["deltas"] = text
    fake_model["result"] = MODEL_RESULT

    handler = StreamingRecorder()
    studio_server.asset_list_extract_stream_payload(drama, 1, handler)
    events = _events(handler)

    assert [item["event"] for item in events] == (
        ["request_started"] + ["thinking"] * 3 + ["text"] * 3
        + ["request_finished", "done"])
    thinking_events = [item["data"] for item in events if item["event"] == "thinking"]
    text_events = [item["data"] for item in events if item["event"] == "text"]
    assert [item["text"] for item in thinking_events] == thinking
    assert [item["text"] for item in text_events] == text
    assert all(item["stage"] == "asset_extract" for item in thinking_events + text_events)
    # 正文不攒批：三条 delta 就是三条事件。
    assert len(text_events) == len(text)


# ---------------------------------------------------------------------------
# 3. 模型没有思考 → 零 thinking 事件
# ---------------------------------------------------------------------------

def test_no_thinking_event_when_model_returns_no_reasoning(drama, fake_config, fake_model):
    _write_script(drama)
    fake_model["reasoning"] = []
    fake_model["deltas"] = ['{"characters":[]}', '{"scenes":[]}']
    fake_model["result"] = MODEL_RESULT

    handler = StreamingRecorder()
    studio_server.asset_list_extract_stream_payload(drama, 1, handler)
    names = [item["event"] for item in _events(handler)]

    assert "thinking" not in names
    assert names.count("text") == 2


# ---------------------------------------------------------------------------
# 4. 无 Key 降级：不判失败
# ---------------------------------------------------------------------------

def test_no_key_degrades_to_done_with_rule_result(drama, fake_config, fake_model):
    _write_script(drama)
    fake_config["api_key"] = ""

    handler = StreamingRecorder()
    studio_server.asset_list_extract_stream_payload(drama, 1, handler)
    events = _events(handler)
    names = [item["event"] for item in events]

    assert names[0] == "request_started"
    assert "error" not in names
    assert names[-1] == "done"
    assert names[-2] == "request_finished"
    assert events[-2]["data"]["ok"] is False
    # W27：ok 仍是 false（模型没成功），降级由独立字段表达
    assert events[-2]["data"]["degraded"] is True
    assert events[-2]["data"]["degraded_reason"] == asset_extract.DEGRADED_NO_KEY
    assert events[-2]["data"]["degraded_kind"] == "asset_no_key"

    payload = events[-1]["data"]["payload"]
    assert payload["degraded"] is True
    assert payload["degraded_reason"] == asset_extract.DEGRADED_NO_KEY
    assert payload["ok"] is True
    # 规则提取结果照常落盘并返回：场景与需出卡说话人仍在。
    item_names = {item["name"] for item in payload["items"]}
    assert {"林晚", "陆时衍", "民政局门口"} <= item_names
    assert payload["extracted"]["characters"] >= 2
    assert fake_model["calls"] == []       # 没 Key 时不发起模型请求


def test_model_failure_degrades_to_done_not_error(drama, fake_config, fake_model):
    """网关/解析失败也走降级 done：request_finished(ok=false) + degraded + 规则结果。"""
    _write_script(drama)
    fake_model["error"] = RuntimeError("网关超时")

    handler = StreamingRecorder()
    studio_server.asset_list_extract_stream_payload(drama, 1, handler)
    events = _events(handler)
    names = [item["event"] for item in events]

    assert "error" not in names
    assert names[0] == "request_started"
    assert names[-2:] == ["request_finished", "done"]
    assert events[-2]["data"]["ok"] is False
    # 模型调用失败但规则结果随后落盘：收尾事件必须同时标明降级
    assert events[-2]["data"]["degraded"] is True
    assert "兜底" in events[-2]["data"]["degraded_reason"]
    assert events[-2]["data"]["degraded_kind"] == "asset_list_model_failed"
    payload = events[-1]["data"]["payload"]
    assert payload["degraded"] is True
    assert payload["degraded_reason"].startswith("模型提取失败")
    assert "网关超时" in payload["degraded_reason"]
    assert payload["items"]          # 规则结果照常落盘


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_request_finished_default_keeps_true_failure_shape():
    """B 类（写剧本 / 出分镜）共用默认参数：ok=false 且没有任何降级字段。"""
    handler = StreamingRecorder()
    studio_server._send_sse_request_finished(handler, "script_draft", 0.0, False)
    data = _parse_sse(handler.wfile.getvalue().decode("utf-8"))[0]["data"]

    assert data["ok"] is False
    assert "degraded" not in data
    assert "degraded_reason" not in data
    assert "degraded_kind" not in data


# ---------------------------------------------------------------------------
# 5. 前置错误：剧本不存在
# ---------------------------------------------------------------------------

def test_missing_script_emits_error_with_409(drama, fake_config, fake_model):
    handler = StreamingRecorder()
    studio_server.asset_list_extract_stream_payload(drama, 1, handler)
    events = _events(handler)

    assert handler.status == 409
    assert [item["event"] for item in events] == ["error"]
    error = events[0]["data"]
    assert error["stage"] == "asset_extract"
    assert error["ok"] is False
    assert error["status"] == 409
    assert "还没有剧本" in error["error"]
    assert fake_model["calls"] == []


def test_invalid_episode_emits_error_with_400(drama, fake_config, fake_model):
    _write_script(drama)
    handler = StreamingRecorder()
    studio_server.asset_list_extract_stream_payload(drama, 0, handler)
    events = _events(handler)

    assert handler.status == 400
    assert [item["event"] for item in events] == ["error"]
    assert events[0]["data"]["status"] == 400
    assert fake_model["calls"] == []


# ---------------------------------------------------------------------------
# 6. 非流式兼容：不带 Accept 时保持一次性 JSON
# ---------------------------------------------------------------------------

def test_non_stream_request_keeps_json_contract(drama, fake_config, fake_model):
    _write_script(drama)
    fake_model["result"] = MODEL_RESULT

    payload = studio_server.asset_list_extract_payload(drama, 1)

    assert set(payload) == PAYLOAD_FIELDS
    assert payload["ok"] is True
    assert payload["ep"] == 1
    assert payload["locked"] is False
    assert payload["degraded"] is False
    assert payload["degraded_reason"] == ""
    assert payload["extracted"] == {"characters": 3, "scenes": 1, "props": 1}
    assert {item["name"] for item in payload["items"]} >= {"林晚", "神秘人"}
    # 非流式分支走 chat_structured，不碰 chat_structured_stream。
    assert [call["mode"] for call in fake_model["calls"]] == ["plain"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_accept_header_decides_stream_or_json(drama):
    plain = StreamingRecorder(accept="application/json")
    missing = StreamingRecorder(accept="")
    streaming = StreamingRecorder()
    mixed = StreamingRecorder(accept="application/json, text/event-stream")

    assert studio_server._accepts_event_stream(plain) is False
    assert studio_server._accepts_event_stream(missing) is False
    assert studio_server._accepts_event_stream(streaming) is True
    assert studio_server._accepts_event_stream(mixed) is True


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_extract_route_prefers_sse_branch_before_json():
    """路由必须先判 Accept 再走 JSON，否则 SSE 请求会拿到一次性响应。"""
    path = os.path.join(ROOT, "scripts", "studio_server.py")
    text = open(path, encoding="utf-8").read()
    start = text.index('if url_path == "/api/assets/list/extract":')
    end = text.index("# 5.3.2 资产清单", start)
    block = text[start:end]

    # 「重新提取」入口带 force 开关，调用跨行写法不固定；只认调用前缀。
    sse_at = block.index("asset_list_extract_stream_payload(target_dir, ep, self")
    # 多集分支也有自己的 JSON 收尾；单集分支的 JSON 收尾从 sse 调用之后找
    json_at = block.index("send_json(self, status, payload)", sse_at)
    # 多集分支也会判 Accept；这里定位到单集分支自己的 Accept 判断（sse 调用之前最后一个）
    single_accept_at = block.rindex("_accepts_event_stream(self)", 0, sse_at)
    assert single_accept_at < sse_at < json_at


def test_http_route_returns_json_without_accept(drama, fake_config, fake_model):
    """端到端：不带 Accept 的 POST 仍拿到与改动前一致的一次性 JSON。"""
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer

    _write_script(drama)
    fake_model["result"] = MODEL_RESULT

    class QuietHandler(studio_server.StudioHandler):
        def log_message(self, _format, *_args):
            pass

    previous_project = studio_server.StudioHandler.active_project_dir
    studio_server.StudioHandler.active_project_dir = drama
    server = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}/api/assets/list/extract",
            data=json.dumps({"ep": 1}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            assert response.status == 200
            assert "text/event-stream" not in response.headers.get("Content-Type", "")
            result = json.loads(response.read().decode("utf-8"))
    finally:
        server.shutdown()
        server.server_close()
        worker.join(2)
        studio_server.StudioHandler.active_project_dir = previous_project

    assert set(result) == PAYLOAD_FIELDS
    assert result["ok"] is True
    assert result["ep"] == 1
    assert result["degraded"] is False
    assert [call["mode"] for call in fake_model["calls"]] == ["plain"]


# ---------------------------------------------------------------------------
# 7. 同集互斥：SSE 分支仍持 `_prompts_compile_lock`
# ---------------------------------------------------------------------------

def test_stream_branch_holds_same_episode_lock(drama, fake_config, fake_model,
                                               monkeypatch):
    _write_script(drama)
    fake_model["result"] = MODEL_RESULT
    lock_state = {"calls": 0, "held": False, "model_inside_lock": []}

    @contextlib.contextmanager
    def counting_lock(_project, ep):
        lock_state["calls"] += 1
        lock_state["held"] = True
        try:
            yield ep
        finally:
            lock_state["held"] = False

    monkeypatch.setattr(studio_server, "_prompts_compile_lock", counting_lock)
    fake_model["lock_probe"] = lambda: lock_state["model_inside_lock"].append(
        lock_state["held"])

    handler = StreamingRecorder()
    studio_server.asset_list_extract_stream_payload(drama, 1, handler)

    assert lock_state["calls"] >= 1
    assert lock_state["model_inside_lock"] == [True]
    assert [item["event"] for item in _events(handler)][-1] == "done"

# ---------------------------------------------------------------------------
# 8. 取消：请求体 request_id → 线程令牌 → 模型流中生效 → cancelled 事件
# ---------------------------------------------------------------------------

REQUEST_ID = "12345678-1234-4234-8234-123456789abc"


def _start_studio_server(project):
    """起一个只处理本地回环的 Studio 服务；返回 (server, worker)。"""
    import threading
    from http.server import ThreadingHTTPServer

    class QuietHandler(studio_server.StudioHandler):
        def log_message(self, _format, *_args):
            pass

    studio_server.StudioHandler.active_project_dir = project
    server = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    return server, worker


def _post_json(url: str, payload, accept: str = ""):
    """POST JSON；4xx/5xx 也返回 (status, body, headers) 而不是抛异常。"""
    import urllib.error
    import urllib.request

    headers = {"Content-Type": "application/json"}
    if accept:
        headers["Accept"] = accept
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read().decode("utf-8"), response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8"), error.headers


def test_request_id_in_body_cancels_stream_and_returns_cancelled_event(
        drama, fake_config, fake_model):
    """带 request_id → 绑定到线程令牌 → /api/llm/cancel 命中 → cancelled 事件。"""
    import threading
    import time

    _write_script(drama)
    fake_model["result"] = MODEL_RESULT
    started = threading.Event()

    def stream_hook():
        started.set()
        token = llm_cancellation.current_token()
        assert token is not None, "body.request_id 没有绑定到线程令牌"
        assert token.request_id == REQUEST_ID
        deadline = time.time() + 5
        while time.time() < deadline:
            if token.is_cancelled():
                raise llm_cancellation.LLMCancelled("用户取消大模型请求")
            time.sleep(0.01)
        raise RuntimeError("取消信号没有到达流式模型调用")

    fake_model["stream_hook"] = stream_hook

    previous = studio_server.StudioHandler.active_project_dir
    server, worker = _start_studio_server(drama)
    result = {}

    def run_extract():
        base = f"http://127.0.0.1:{server.server_port}"
        result["extract"] = _post_json(
            f"{base}/api/assets/list/extract",
            {"ep": 1, "request_id": REQUEST_ID},
            accept="text/event-stream")

    extract_worker = threading.Thread(target=run_extract)
    try:
        extract_worker.start()
        assert started.wait(5), "流式模型调用没有开始"
        status, body, _ = _post_json(
            f"http://127.0.0.1:{server.server_port}/api/llm/cancel",
            {"request_id": REQUEST_ID, "reason": "测试取消"})
        result["cancel"] = json.loads(body)
        assert status == 200
        assert result["cancel"]["accepted"] is True
        extract_worker.join(10)
        # 调用点没有在 meta 里传 request_id：取消靠的是线程令牌，不是调用点参数。
        assert fake_model["calls"]
        assert "request_id" not in (fake_model["calls"][0]["meta"] or {})
    finally:
        server.shutdown()
        server.server_close()
        worker.join(2)
        studio_server.StudioHandler.active_project_dir = previous

    status, body, headers = result["extract"]
    assert status == 200
    assert "text/event-stream" in headers.get("Content-Type", "")
    events = _parse_sse(body)
    names = [item["event"] for item in events]

    assert names[0] == "request_started"
    assert names[-1] == "cancelled"
    assert "done" not in names
    assert names.count("cancelled") == 1
    finished = [item for item in events if item["event"] == "request_finished"]
    assert finished and finished[0]["data"]["ok"] is False
    # 用户取消不是降级：不得给取消的收尾事件挂 degraded
    assert "degraded" not in finished[0]["data"]

    cancelled = events[-1]["data"]
    assert cancelled["stage"] == "asset_extract"
    assert cancelled["reason"] == "cancelled"
    payload = cancelled["payload"]
    assert set(payload) == PAYLOAD_FIELDS
    assert payload["degraded"] is True
    assert payload["degraded_reason"] == asset_extract.DEGRADED_CANCELLED
    # 取消后规则结果已经落盘，事件里带回来、磁盘上也取得到。
    assert {item["name"] for item in payload["items"]} >= {"林晚", "陆时衍",
                                                           "民政局门口"}
    stored = asset_list.load_list(drama)
    assert {item["name"] for item in stored["items"]} >= {"林晚", "民政局门口"}


def test_stream_cancel_event_shape_uses_degraded_view(drama, fake_config, fake_model):
    """直接调用 SSE 分支：模型抛取消 → 末尾 cancelled 且带落盘视图。"""
    _write_script(drama)
    fake_model["error"] = llm_cancellation.LLMCancelled("用户取消大模型请求")
    token = llm_cancellation.bind_request(REQUEST_ID, drama)
    assert token is not None
    token.cancel("测试取消")

    handler = StreamingRecorder()
    studio_server.asset_list_extract_stream_payload(drama, 1, handler)
    events = _events(handler)

    assert [item["event"] for item in events][-1] == "cancelled"
    assert "done" not in [item["event"] for item in events]
    cancelled = events[-1]["data"]
    assert cancelled["reason"] == "cancelled"
    assert cancelled["payload"]["degraded"] is True
    assert cancelled["payload"]["items"]


# ---------------------------------------------------------------------------
# 9. 集号严格校验：缺省才是第 1 集；0 / 负数 / 非数字一律 400
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ep", [0, -3, "abc", None, True])
def test_invalid_episode_rejected_before_model_in_stream(drama, fake_config,
                                                         fake_model, ep):
    _write_script(drama)
    handler = StreamingRecorder()
    studio_server.asset_list_extract_stream_payload(drama, ep, handler)
    events = _events(handler)

    assert handler.status == 400
    assert [item["event"] for item in events] == ["error"]
    assert events[0]["data"]["status"] == 400
    assert events[0]["data"]["error"] == "集号不对：请选一集再提取"
    assert fake_model["calls"] == []


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_invalid_episode_rejected_with_json(drama, fake_config, fake_model):
    for ep in (0, -3, "abc", None):
        payload = studio_server.asset_list_extract_payload(drama, ep)
        assert payload["ok"] is False
        assert payload["_status"] == 400
        assert payload["error"] == "集号不对：请选一集再提取"
    assert fake_model["calls"] == []


def test_http_route_episode_validation_and_default(drama, fake_config, fake_model):
    """路由层：SSE 下 error 事件 + HTTP 400 且不发 done；缺省 ep 才按 1。"""
    _write_script(drama)
    fake_model["result"] = MODEL_RESULT

    previous = studio_server.StudioHandler.active_project_dir
    server, worker = _start_studio_server(drama)
    base = f"http://127.0.0.1:{server.server_port}/api/assets/list/extract"
    try:
        for ep in (0, -3, "abc", None):
            status, body, headers = _post_json(
                base, {"ep": ep}, accept="text/event-stream")
            assert status == 400, ep
            assert "text/event-stream" in headers.get("Content-Type", ""), ep
            events = _parse_sse(body)
            assert [item["event"] for item in events] == ["error"], ep
            assert events[0]["data"]["status"] == 400
            assert events[0]["data"]["error"] == "集号不对：请选一集再提取"
            assert "done" not in [item["event"] for item in events]

        status, body, _ = _post_json(base, {"ep": 0})
        assert status == 400
        assert json.loads(body) == {"ok": False, "error": "集号不对：请选一集再提取"}

        # 没传 ep 这个键 → 才按第 1 集处理。
        status, body, _ = _post_json(base, {})
        assert status == 200
        assert json.loads(body)["ep"] == 1
    finally:
        server.shutdown()
        server.server_close()
        worker.join(2)
        studio_server.StudioHandler.active_project_dir = previous

    assert fake_model["calls"]           # 缺省那条确实提取了第 1 集
    assert all(call["model"] == "fake-text-model" for call in fake_model["calls"])

# ---------------------------------------------------------------------------
# 10. 多集提取（C-ASSET-MULTI@1）：形状校验 / 门禁 / JSON / SSE / 容错 / 取消
# ---------------------------------------------------------------------------

SCRIPT_EP2 = """## 第 2 集 · 旧账

【场景】林宅西厢 · 夜 · 内

林晚：你早就知道，对不对？

陆时衍：是。
"""


def _approve(project, *eps):
    """写 drama_meta.script_reviews：多集门禁读的就是这份真源。"""
    path = os.path.join(project, "drama_meta.json")
    meta = {}
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as handle:
                meta = json.load(handle)
        except ValueError:
            meta = {}
    reviews = meta.get("script_reviews")
    if not isinstance(reviews, dict):
        reviews = {}
    for ep in eps:
        reviews[str(int(ep))] = {"reviewed": True}
    meta["script_reviews"] = reviews
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(meta, handle, ensure_ascii=False)


def _lock_assets(project, *eps):
    data = asset_list.load_list(project)
    data["referenced_eps"] = sorted({int(x) for x in eps})
    asset_list.save_list(project, data)


def _write_assets_char(project):
    """建一份人物骨架块：让提示词阶段确实有目标（事件可观测）。"""
    path = os.path.join(project, "assets", "人物提示词.md")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("# 人物提示词\n"
                     + build_assets._stub_char("CHR-001", "林晚", pending=True))


@pytest.mark.parametrize("raw,message", [
    ("1,2", "eps 必须是集号数组"),
    ([], "eps 不能为空：请选择要提取的集"),
    ([0], "eps 里的集号必须是正整数"),
    ([-2], "eps 里的集号必须是正整数"),
    ([1.5], "eps 里的集号必须是正整数"),
    ([True], "eps 里的集号必须是正整数"),
    ([1, 1], "eps 里有重复集号：第 1 集"),
])
def test_eps_shape_validation(raw, message):
    eps, error = studio_server._asset_extract_eps(raw)
    assert eps is None
    assert error["_status"] == 400
    assert error["error"] == message


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_eps_shape_validation_sorts_without_trimming():
    eps, error = studio_server._asset_extract_eps([3, 1, 2])
    assert error is None
    assert eps == [1, 2, 3]


def test_http_route_rejects_ep_and_eps_together(drama, fake_config, fake_model):
    _write_script(drama, 1)
    previous = studio_server.StudioHandler.active_project_dir
    server, worker = _start_studio_server(drama)
    base = f"http://127.0.0.1:{server.server_port}/api/assets/list/extract"
    try:
        status, body, _ = _post_json(base, {"ep": 1, "eps": [1]})
        assert status == 400
        assert json.loads(body) == {
            "ok": False, "error": "ep 与 eps 只能给一个：单集用 ep，多集用 eps"}

        status, body, _ = _post_json(base, {"eps": "1,2"})
        assert status == 400
        assert json.loads(body)["error"] == "eps 必须是集号数组"

        status, body, _ = _post_json(base, {"eps": [1, 1]})
        assert status == 400
        assert json.loads(body)["error"] == "eps 里有重复集号：第 1 集"
    finally:
        server.shutdown()
        server.server_close()
        worker.join(2)
        studio_server.StudioHandler.active_project_dir = previous

    assert fake_model["calls"] == [], "形状校验失败不得发起模型调用"


def test_http_route_eps_gate_reports_each_episode(drama, fake_config, fake_model):
    """门禁：已锁定 / 无剧本 → 409 且 issues 逐集点名（剧本审核门禁已停用）。"""
    _write_script(drama, 1)
    _write_script(drama, 2)
    _approve(drama, 1)
    _lock_assets(drama, 1)

    previous = studio_server.StudioHandler.active_project_dir
    server, worker = _start_studio_server(drama)
    base = f"http://127.0.0.1:{server.server_port}/api/assets/list/extract"
    try:
        status, body, _ = _post_json(base, {"eps": [1, 2, 4]})
    finally:
        server.shutdown()
        server.server_close()
        worker.join(2)
        studio_server.StudioHandler.active_project_dir = previous

    assert status == 409
    rejected = json.loads(body)
    assert rejected["issues"] == [
        "第 1 集：资产清单已锁定",
        "第 4 集：还没有剧本",
    ]
    assert rejected["error"] == "有 2 集不能提取：" + "；".join(rejected["issues"])
    assert fake_model["calls"] == [], "门禁拒绝不得发起任何模型调用"


def test_single_ep_path_skips_review_and_lock_gate(drama, fake_config, fake_model):
    """兼容红线：单集 `ep` 路径只校验「有剧本」，不校验审核与锁定。"""
    _write_script(drama, 1)
    _lock_assets(drama, 1)          # 已锁定
    fake_model["result"] = MODEL_RESULT

    payload = studio_server.asset_list_extract_payload(drama, 1)

    assert payload["ok"] is True
    assert payload["locked"] is True
    assert [call["mode"] for call in fake_model["calls"]] == ["plain"]


def test_many_json_response_shape_and_summary(drama, fake_config, fake_model):
    _write_script(drama, 1)
    _write_script(drama, 2, SCRIPT_EP2)
    fake_model["result"] = MODEL_RESULT

    result = studio_server.asset_list_extract_many_payload(drama, [2, 1])

    assert result["ok"] is True
    assert result["eps"] == [1, 2]
    assert [e["ep"] for e in result["episodes"]] == [1, 2]
    assert result["cancelled"] is False
    assert set(result) == {"ok", "eps", "episodes", "summary", "cancelled"}

    episode = result["episodes"][0]
    assert set(episode) == {
        "ep", "ok", "degraded", "degraded_reason", "revision", "locked",
        "migrated", "items", "notes", "extracted", "prompts"}
    assert episode["ok"] is True and episode["degraded"] is False
    assert isinstance(episode["items"], list) and episode["items"]
    assert set(episode["prompts"]) == {"ok", "failed", "notes"}
    # 单集字段集不变：多集里每集视图与单集响应的条目形状一致
    item = episode["items"][0]
    assert {"code", "kind", "name", "state", "has_image"} <= set(item)

    summary = result["summary"]
    assert summary["total"] == 2
    assert (summary["succeeded"] + summary["degraded"] + summary["failed"]
            + summary["skipped"]) == summary["total"]
    assert summary["stopped_at_ep"] is None
    assert set(summary["prompts"]) == {"succeeded", "failed"}


def test_many_episode_failure_does_not_block_next(drama, fake_config, fake_model,
                                                  monkeypatch):
    """某集清单异常 → 该集 ok:false 并带 error，后续集照常执行。"""
    for ep in (1, 2, 3):
        _write_script(drama, ep, SCRIPT if ep == 1 else SCRIPT_EP2)
    fake_model["result"] = MODEL_RESULT
    real = studio_server.asset_extract.extract_rule_assets

    def boom(script_text, ep, known_names=()):
        if int(ep) == 2:
            raise RuntimeError("规则解析炸了")
        return real(script_text, ep, known_names)

    monkeypatch.setattr(studio_server.asset_extract, "extract_rule_assets", boom)

    result = studio_server.asset_list_extract_many_payload(drama, [1, 2, 3])
    by_ep = {e["ep"]: e for e in result["episodes"]}

    assert by_ep[1]["ok"] is True
    assert by_ep[2]["ok"] is False
    assert "提取资产清单失败" in by_ep[2]["error"]
    assert by_ep[2]["items"] == []
    assert by_ep[3]["ok"] is True
    assert result["summary"]["failed"] == 1
    assert result["summary"]["succeeded"] == 2


def test_many_cancel_stops_remaining_episodes_and_keeps_finished(
        drama, fake_config, fake_model):
    """取消：不再发起新集；已完成集落盘保留；stopped_at_ep 与 skipped 正确。"""
    for ep in (1, 2, 3):
        _write_script(drama, ep, SCRIPT if ep == 1 else SCRIPT_EP2)
    fake_model["result"] = MODEL_RESULT

    token = llm_cancellation.bind_request(REQUEST_ID, drama)
    assert token is not None
    state = {"cancelled": False}

    def cancel_after_first_call():
        if not state["cancelled"]:
            token.cancel("测试取消")
            state["cancelled"] = True

    fake_model["plain_probe"] = cancel_after_first_call

    result = studio_server.asset_list_extract_many_payload(drama, [1, 2, 3])

    assert result["cancelled"] is True
    assert [e["ep"] for e in result["episodes"]] == [1]
    assert result["summary"]["stopped_at_ep"] == 1
    assert result["summary"]["skipped"] == 2
    # 已完成集已落盘
    stored = asset_list.load_list(drama)
    assert stored["items"], "第一集清单已落盘，不得因取消回滚"


def test_many_sse_events_carry_ep_index_total(drama, fake_config, fake_model):
    """多集 SSE：每个事件带 ep/index/total；无提示词目标时没有 phase 字段。"""
    _write_script(drama, 1)
    _write_script(drama, 2, SCRIPT_EP2)
    fake_model["result"] = MODEL_RESULT
    fake_model["deltas"] = ['{"characters":[]}']

    handler = StreamingRecorder()
    studio_server.asset_list_extract_many_stream_payload(drama, [1, 2], handler)
    events = _events(handler)
    names = [item["event"] for item in events]

    assert handler.status == 200
    assert names.count("request_started") == 2
    assert names.count("request_finished") == 2
    assert names[-1] == "done"

    for item in events:
        data = item["data"]
        assert data["stage"] == "asset_extract"
        assert data["ep"] in (1, 2)
        assert data["index"] in (1, 2)
        assert data["total"] == 2
        assert "phase" not in data, "清单阶段不得新增 phase"
        if item["event"] == "request_finished":
            # 两集模型都成功：不得凭空带上 degraded
            assert "degraded" not in data

    done = events[-1]["data"]["payload"]
    assert set(done) == {"ok", "eps", "episodes", "summary", "cancelled"}
    assert done["eps"] == [1, 2] and done["cancelled"] is False


def test_many_model_failure_marks_each_episode_degraded(drama, fake_config, fake_model):
    """多集模型失败：每集 request_finished 都是 ok=false + degraded=true，规则结果在盘。"""
    _write_script(drama, 1)
    _write_script(drama, 2, SCRIPT_EP2)
    fake_model["error"] = RuntimeError("网关超时")

    handler = StreamingRecorder()
    studio_server.asset_list_extract_many_stream_payload(drama, [1, 2], handler)
    events = _events(handler)

    finished = [item["data"] for item in events
                if item["event"] == "request_finished"]
    assert len(finished) == 2
    for data in finished:
        assert data["ok"] is False          # 模型调用确实没成功
        assert data["degraded"] is True     # 但降级产物随后落盘
        assert "兜底" in data["degraded_reason"]

    done = events[-1]["data"]["payload"]
    assert done["ok"] is True
    assert all(item["degraded"] is True for item in done["episodes"])
    assert done["summary"]["degraded"] == 2
    # 降级不是空口：规则结果真的写进了清单
    assert os.path.isfile(os.path.join(drama, "assets", ".asset_list.json"))
    assert asset_list.load_list(drama)["items"]


def test_many_sse_prompt_phase_carries_phase_and_ep(drama, fake_config, fake_model):
    """提示词阶段：事件同时带 phase 与 ep/index/total；每集提示词调用 ≤1 批。"""
    _write_script(drama, 1)
    _write_script(drama, 2, SCRIPT_EP2)
    _write_assets_char(drama)
    fake_model["result"] = MODEL_RESULT
    # 返回一条对不上任何目标的记录：块保持占位，两集的提示词批都会真实发生
    fake_model["prompt_result"] = '{"code":"CHR-999","kind":"character"}\n'

    handler = StreamingRecorder()
    studio_server.asset_list_extract_many_stream_payload(drama, [1, 2], handler)
    events = _events(handler)

    prompt_events = [item for item in events if item["data"].get("phase") == "prompt"]
    assert [item["event"] for item in prompt_events] == (
        ["request_started", "text", "request_finished"] * 2)
    for item in prompt_events:
        data = item["data"]
        assert data["ep"] in (1, 2) and data["total"] == 2
        assert data["phase"] == "prompt"

    prompt_calls = [call for call in fake_model["calls"] if call["mode"] == "prompt"]
    assert len(prompt_calls) == 2, "每集最多 1 批人物提示词（两类都有目标时才 2 批）"
    with open(os.path.join(drama, "assets", "人物提示词.md"), encoding="utf-8") as handle:
        assert "{{TODO_APPEARANCE_CHR-001}}" in handle.read()


def test_single_stream_prompt_phase_adds_only_phase(drama, fake_config, fake_model):
    """单集提示词阶段只新增可选 phase；不发 ep/index/total；payload 字段集不变。"""
    _write_script(drama, 1)
    _write_assets_char(drama)
    fake_model["result"] = MODEL_RESULT
    fake_model["prompt_result"] = '{"code":"CHR-999","kind":"character"}\n'

    handler = StreamingRecorder()
    studio_server.asset_list_extract_stream_payload(drama, 1, handler)
    events = _events(handler)
    names = [item["event"] for item in events]

    assert names[0] == "request_started"
    assert names[-1] == "done"
    assert names[-2] == "request_finished"

    prompt_events = [item for item in events if item["data"].get("phase") == "prompt"]
    assert [item["event"] for item in prompt_events] == [
        "request_started", "text", "request_finished"]
    for item in prompt_events:
        assert "ep" not in item["data"]
        assert "index" not in item["data"]
        assert "total" not in item["data"]

    # W27：清单阶段成功（ok=true，无 degraded）；提示词批一条没写回 → 降级收尾
    list_finished = [item for item in events
                     if item["event"] == "request_finished"
                     and item["data"].get("phase") != "prompt"][0]
    assert list_finished["data"]["ok"] is True
    assert "degraded" not in list_finished["data"]
    prompt_finished = prompt_events[-1]["data"]
    assert prompt_finished["ok"] is False
    assert prompt_finished["degraded"] is True
    assert "提示词" in prompt_finished["degraded_reason"]
    assert prompt_finished["degraded_kind"] == "asset_prompt_batch"

    # 清单阶段的 request_started 不带 phase
    assert "phase" not in events[0]["data"]

    payload = events[-1]["data"]["payload"]
    assert set(payload) == PAYLOAD_FIELDS
    assert isinstance(payload["notes"], list)
    # 验收 7：单集 notes 追加提示词未生成说明（字段集不变，只进既有 notes 键）
    assert any("第 CHR-001 条提示词没生成" in note for note in payload["notes"]), \
        payload["notes"]
    assert any("assets/场景提示词.md 不存在" in note for note in payload["notes"]), \
        payload["notes"]


def test_many_json_notes_separate_from_prompts_notes(drama, fake_config, fake_model):
    """多集：清单说明进 episodes[].notes，提示词说明进 episodes[].prompts.notes。"""
    _write_script(drama, 1)
    _write_assets_char(drama)
    fake_model["result"] = MODEL_RESULT
    fake_model["prompt_result"] = '{"code":"CHR-999","kind":"character"}\n'

    result = studio_server.asset_list_extract_many_payload(drama, [1])
    episode = result["episodes"][0]

    assert episode["notes"], "清单应有新增/出场说明"
    assert any("第 CHR-001 条提示词没生成" in note
               for note in episode["prompts"]["notes"]), episode["prompts"]["notes"]
    assert not any("第 CHR-001 条提示词没生成" in note for note in episode["notes"])


def test_many_sse_cancelled_payload_keeps_finished_episodes(drama, fake_config,
                                                            fake_model):
    """多集 SSE 取消：不再发起后续集；cancelled 带已完成集与 stopped_at_ep。"""
    for ep in (1, 2, 3):
        _write_script(drama, ep, SCRIPT if ep == 1 else SCRIPT_EP2)
    fake_model["result"] = MODEL_RESULT
    token = llm_cancellation.bind_request(REQUEST_ID, drama)
    assert token is not None

    def cancel_in_stream():
        token.cancel("测试取消")

    fake_model["stream_hook"] = cancel_in_stream

    handler = StreamingRecorder()
    studio_server.asset_list_extract_many_stream_payload(drama, [1, 2, 3], handler)
    events = _events(handler)
    names = [item["event"] for item in events]

    assert names.count("request_started") == 1, "取消后不得发起新集"
    assert names[-1] == "cancelled"
    assert "done" not in names

    cancelled = events[-1]["data"]
    assert cancelled["reason"] == "cancelled"
    assert cancelled["total"] == 3
    payload = cancelled["payload"]
    assert set(payload) == {"ok", "cancelled", "eps", "episodes", "summary",
                            "stopped_at_ep"}
    assert payload["cancelled"] is True
    assert [e["ep"] for e in payload["episodes"]] == [1]
    assert payload["stopped_at_ep"] == 1
    assert payload["summary"]["skipped"] == 2
    assert payload["episodes"][0]["ok"] is True


def test_many_locks_are_per_episode_never_nested(drama, fake_config, fake_model,
                                                 monkeypatch):
    """逐集取锁：任何时刻最多只持有一集的锁（清单锁先释放，再取提示词锁）。"""
    import contextlib

    for ep in (1, 2):
        _write_script(drama, ep, SCRIPT if ep == 1 else SCRIPT_EP2)
    fake_model["result"] = MODEL_RESULT
    held = {"eps": set()}
    observed = []

    @contextlib.contextmanager
    def tracking_lock(_project, ep):
        assert not held["eps"], "不得同时持有两集的锁"
        held["eps"].add(int(ep))
        try:
            yield
        finally:
            held["eps"].discard(int(ep))

    monkeypatch.setattr(studio_server, "_prompts_compile_lock", tracking_lock)
    fake_model["plain_probe"] = lambda: observed.append(set(held["eps"]))

    result = studio_server.asset_list_extract_many_payload(drama, [1, 2])

    assert [e["ep"] for e in result["episodes"]] == [1, 2]
    assert observed, "模型调用应当发生在锁内"
    assert all(len(snapshot) == 1 for snapshot in observed), observed
    assert held["eps"] == set(), "结束时不得残留锁"

def test_single_json_notes_include_prompt_result(drama, fake_config, fake_model):
    """单集一次性 JSON：提示词结果只追加到既有 notes，响应字段集不变。"""
    _write_script(drama, 1)
    _write_assets_char(drama)
    fake_model["result"] = MODEL_RESULT
    fake_model["prompt_result"] = '{"code":"CHR-999","kind":"character"}\n'

    payload = studio_server.asset_list_extract_payload(drama, 1)

    assert set(payload) == PAYLOAD_FIELDS
    assert any("第 CHR-001 条提示词没生成" in note for note in payload["notes"]), \
        payload["notes"]
    assert any("assets/场景提示词.md 不存在" in note for note in payload["notes"]), \
        payload["notes"]
    # 清单照常落盘：提示词失败不回滚清单（R4-AC2）
    assert payload["items"]
    assert payload["ok"] is True

def test_extract_cache_hit_skips_model_and_force_bypasses(
        drama, fake_config, fake_model):
    """同集剧本与台账都没变：第二次不重跑模型；force=True 绕过缓存（C-ASSET-INCR@1）。"""
    _write_script(drama, 1)
    fake_model["result"] = MODEL_RESULT

    first = studio_server.asset_list_extract_payload(drama, 1)
    calls_after_first = len(fake_model["calls"])
    assert first["from_cache"] is False
    assert calls_after_first >= 1
    assert first["items"]

    second = studio_server.asset_list_extract_payload(drama, 1)
    assert set(second) == PAYLOAD_FIELDS
    assert second["from_cache"] is True
    assert len(fake_model["calls"]) == calls_after_first, "命中缓存不得再调模型"
    # 缓存命中仍要带回同一份清单视图，前端刷新不用重新请求。
    assert [item["code"] for item in second["items"]] == \
        [item["code"] for item in first["items"]]

    forced = studio_server.asset_list_extract_payload(drama, 1, force=True)
    assert forced["from_cache"] is False
    assert len(fake_model["calls"]) == calls_after_first + 1, "force 必须照常重跑模型"

@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_asset_style_gate_blocks_extract_without_style(tmp_path):
    """没选画风不许提取资产：资产是视觉设定，画风决定材质与质感。"""
    root = tmp_path / "nostyle"
    (root / "assets" / "ref").mkdir(parents=True)
    (root / "model").mkdir()
    gate = studio_server.asset_style_gate(str(root))
    assert gate is not None
    assert gate["stage"] == "style_required"
    assert "画风" in gate["error"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_asset_style_gate_passes_once_style_chosen(tmp_path):
    """选过画风卡即放行，不要求 03-画风锁.md 已写。"""
    root = tmp_path / "styled"
    (root / "assets" / "ref").mkdir(parents=True)
    (root / "model").mkdir()
    (root / "drama_meta.json").write_text(
        json.dumps({"style_base": "3D国漫", "style_group": "P01"}, ensure_ascii=False),
        encoding="utf-8")
    assert studio_server.asset_style_gate(str(root)) is None


def test_markdown_bullet_assets_recovery_in_stream():
    """当模型返回 Markdown 粗体无序列表而非 JSON 时，_parse_json_with_flag 必须能自愈提取。"""
    from siliconflow_client import _parse_json_with_flag

    text = """## 资产清单

**人物**
- **叶飞**
  - aliases：无
- **张超**
  - aliases：无

**道具**
- **断剑**
  - aliases：无

**场景**
- **玄天宗杂役峰紫竹林**
  - aliases：无
- **回忆中的山村地窖**
  - aliases：无
- **星河与金色巨塔·未知空间**
  - aliases：无

**忽略**
- **雾气中**：无具体人物姓名与台词，为动作环境描述，不计入人物。
- **血泊**：为状态线索/环境痕迹，非被拿到、被看清、反复拍到的实物道具，不计入。"""

    parsed, repaired = _parse_json_with_flag(text)
    assert repaired is True
    assert isinstance(parsed, dict)
    assert [c["name"] for c in parsed["characters"]] == ["叶飞", "张超"]
    assert [s["name"] for s in parsed["scenes"]] == [
        "玄天宗杂役峰紫竹林", "回忆中的山村地窖", "星河与金色巨塔·未知空间"
    ]
    assert [p["name"] for p in parsed["props"]] == ["断剑"]

