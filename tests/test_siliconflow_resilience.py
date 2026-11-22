# -*- coding: utf-8 -*-
"""调用层韧性：HTTP 瞬态重试 / 并发闸门 / 模型后备链（全程离线，不联网）。

判据对应调用层三纪律：
- 重试只吃 408/429/5xx 与「响应没到手」的网络类错误；401/402/400 原样抛出；
- Retry-After 优先于指数退避；
- 重试权归记账层：重试发生在 siliconflow_client 内部；
- 取消永不重试（LLMCancelled 继承 InterruptedError，不在瞬态名单里）；
- fallback 遇取消 / 未配置 / 401/402/403 立即原样抛出——换模型救不了换密钥。
"""

import os
import sys
import threading
import time
import urllib.error

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import llm_cancellation  # noqa: E402
import siliconflow_client as sfc  # noqa: E402


class _FakeResponse:
    def __init__(self):
        self.closed = False

    def read(self):
        return b"{}"

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
        return False


def _http_error(code, headers=None):
    return urllib.error.HTTPError("https://x/y", code, "err", headers or {}, None)


def test_open_retrying_retries_transient_http_with_retry_after(monkeypatch):
    attempts = []
    delays = []

    def fake_urlopen(req, timeout=None):
        attempts.append(1)
        if len(attempts) < 3:
            raise _http_error(429, {"Retry-After": "5"})
        return _FakeResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr(sfc, "_sleep_backoff",
                        lambda seconds, cancel_token=None: delays.append(seconds))
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    resp = client._open_retrying(object(), timeout=1.0)
    assert isinstance(resp, _FakeResponse)
    assert len(attempts) == 3, "默认重试 2 次：共 3 次尝试"
    assert delays == [5.0, 5.0], "Retry-After 必须优先于指数退避"


def test_open_retrying_backoff_is_exponential_for_network_errors(monkeypatch):
    attempts = []
    delays = []

    def fake_urlopen(req, timeout=None):
        attempts.append(1)
        if len(attempts) < 3:
            raise urllib.error.URLError("conn refused")
        return _FakeResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr(sfc, "_sleep_backoff",
                        lambda seconds, cancel_token=None: delays.append(seconds))
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    assert isinstance(client._open_retrying(object(), timeout=1.0), _FakeResponse)
    assert delays == [1.0, 2.0], "无 Retry-After 时按 1s→2s 指数退避"


def test_open_retrying_non_transient_raises_immediately(monkeypatch):
    attempts = []
    delays = []

    def fake_urlopen(req, timeout=None):
        attempts.append(1)
        raise _http_error(401, {"x": "1"})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr(sfc, "_sleep_backoff",
                        lambda seconds, cancel_token=None: delays.append(seconds))
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    with pytest.raises(urllib.error.HTTPError):
        client._open_retrying(object(), timeout=1.0)
    assert attempts == [1], "401 密钥类错误一次都不重试"
    assert delays == []


def test_open_retrying_exhaustion_and_on_retry_notification(monkeypatch):
    attempts = []
    notified = []

    def fake_urlopen(req, timeout=None):
        attempts.append(1)
        raise _http_error(503)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr(sfc, "_sleep_backoff", lambda seconds, cancel_token=None: None)
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    with pytest.raises(urllib.error.HTTPError):
        client._open_retrying(object(), timeout=1.0,
                              on_retry=lambda attempt, delay, exc: notified.append(attempt))
    assert len(attempts) == 3, "重试到上限后原样抛出"
    assert notified == [1, 2], "每次重试先通知（上层清缓冲/发状态）"


def test_open_retrying_env_override(monkeypatch):
    monkeypatch.setenv(sfc.HTTP_RETRY_ENV, "0")
    attempts = []

    def fake_urlopen(req, timeout=None):
        attempts.append(1)
        raise _http_error(429)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    with pytest.raises(urllib.error.HTTPError):
        client._open_retrying(object(), timeout=1.0)
    assert attempts == [1], "NOVEL2DRAMA_HTTP_RETRIES=0 关闭自动重试"


def test_open_retrying_cancelled_before_request(monkeypatch):
    attempts = []
    token = llm_cancellation.CancellationToken("a" * 32)
    token.cancel("用户取消")

    def fake_urlopen(req, timeout=None):
        attempts.append(1)
        return _FakeResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr(sfc, "_sleep_backoff", lambda seconds, cancel_token=None: None)
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    with pytest.raises(llm_cancellation.LLMCancelled):
        client._open_retrying(object(), timeout=1.0, cancel_token=token)
    assert attempts == [], "已取消的请求连第一次都不发"


def test_kind_concurrency_env_parsing(monkeypatch):
    monkeypatch.setenv("NOVEL2DRAMA_MAX_CONCURRENT_LLM", "5")
    assert sfc.kind_concurrency("llm") == 5
    monkeypatch.setenv("NOVEL2DRAMA_MAX_CONCURRENT_LLM", "0")
    assert sfc.kind_concurrency("llm") == 0, "0 = 不限（逃生口）"
    monkeypatch.setenv("NOVEL2DRAMA_MAX_CONCURRENT_LLM", "abc")
    assert sfc.kind_concurrency("llm") == sfc.DEFAULT_KIND_CONCURRENCY["llm"]


def test_kind_slot_limits_parallel_requests(monkeypatch):
    monkeypatch.setenv("NOVEL2DRAMA_MAX_CONCURRENT_IMAGE", "2")
    sfc.reset_concurrency_slots()
    active = {"n": 0, "max": 0}
    waited = []
    lock = threading.Lock()

    def worker():
        with sfc._KindSlot("image", on_wait=lambda: waited.append(1)):
            with lock:
                active["n"] += 1
                active["max"] = max(active["max"], active["n"])
            time.sleep(0.03)
            with lock:
                active["n"] -= 1

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert active["max"] <= 2, "进程内并发不得超过限额"
    assert len(waited) >= 1, "超出的请求必须收到排队信号（waiting_slot）"
    sfc.reset_concurrency_slots()


def test_kind_slot_zero_means_unlimited(monkeypatch):
    monkeypatch.setenv("NOVEL2DRAMA_MAX_CONCURRENT_IMAGE", "0")
    sfc.reset_concurrency_slots()
    with sfc._KindSlot("image"):
        assert "image" not in sfc._SLOTS, "限额 0 不建信号量、不排队"
    sfc.reset_concurrency_slots()


def test_kind_slot_releases_on_exception(monkeypatch):
    monkeypatch.setenv("NOVEL2DRAMA_MAX_CONCURRENT_IMAGE", "1")
    sfc.reset_concurrency_slots()
    client_probe = sfc._KindSlot("image")
    with pytest.raises(RuntimeError):
        with sfc._KindSlot("image"):
            raise RuntimeError("boom")
    # 异常路径释放后，下一个请求必须能立即拿到唯一的槽位（非阻塞获取成功）。
    with sfc._KindSlot("image"):
        pass
    assert client_probe is not None
    sfc.reset_concurrency_slots()


def _patch_structured_model(monkeypatch, client, behavior):
    """把单模型实现替换成按模型名分发的假实现；behavior: model -> callable/result。"""
    calls = []

    def fake_model(messages, model="", **kwargs):
        calls.append(model)
        outcome = behavior.get(model)
        if callable(outcome):
            return outcome()
        return outcome

    monkeypatch.setattr(client, "_chat_structured_model", fake_model)
    return calls


def test_chat_structured_fallback_switches_model(monkeypatch):
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    statuses = []
    calls = _patch_structured_model(monkeypatch, client, {
        "bad-model": lambda: (_ for _ in ()).throw(RuntimeError("API HTTP 500: boom")),
        "good-model": {"ok": True},
    })
    out = client.chat_structured(
        [{"role": "user", "content": "hi"}], model="bad-model",
        fallback_models=["good-model"], on_status=statuses.append)
    assert out == {"ok": True}
    assert calls == ["bad-model", "good-model"]
    assert any(row.get("status") == "model_fallback"
               and row.get("model") == "bad-model"
               and row.get("next_model") == "good-model" for row in statuses)


def test_chat_structured_fallback_fatal_errors_raise(monkeypatch):
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    for bad_error in (RuntimeError("API HTTP 402: 余额不足"),
                      RuntimeError("API HTTP 401: bad key"),
                      ValueError("未配置硅基流动 API Key，请在工作台设置中填入"),
                      llm_cancellation.LLMCancelled("用户取消")):
        calls = _patch_structured_model(monkeypatch, client, {
            "bad-model": lambda bad_error=bad_error: (_ for _ in ()).throw(bad_error),
            "good-model": {"ok": True},
        })
        with pytest.raises(type(bad_error)):
            client.chat_structured(
                [{"role": "user", "content": "hi"}], model="bad-model",
                fallback_models=["good-model"])
        assert calls == ["bad-model"], "换模型救不了的错误一次都不许再试（%s）" % bad_error


def test_chat_structured_without_fallbacks_keeps_single_model(monkeypatch):
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    calls = _patch_structured_model(monkeypatch, client, {"m1": {"ok": 1}})
    out = client.chat_structured([{"role": "user", "content": "hi"}], model="m1")
    assert out == {"ok": 1}
    assert calls == ["m1"]


def test_chat_structured_stream_fallback_switches_model(monkeypatch):
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    statuses = []
    calls = []

    def fake_stream(messages, model="", **kwargs):
        calls.append(model)
        if model == "bad-model":
            raise RuntimeError("API HTTP 500: boom")
        return {"scenes": ["a"]}

    monkeypatch.setattr(client, "_chat_structured_stream_model", fake_stream)
    out = client.chat_structured_stream(
        [{"role": "user", "content": "hi"}], model="bad-model",
        fallback_models=["good-model"], on_status=statuses.append)
    assert out == {"scenes": ["a"]}
    assert calls == ["bad-model", "good-model"]
    assert any(row.get("status") == "model_fallback" for row in statuses)


# ───────────── 单候选尝试预算（防「解析×降级×传输」乘积风暴）─────────────

def test_attempt_budget_limit_env_parsing(monkeypatch):
    monkeypatch.delenv(sfc.ATTEMPT_BUDGET_ENV, raising=False)
    assert sfc.attempt_budget_limit() == sfc.ATTEMPT_BUDGET_DEFAULT, "缺省用内置默认"
    monkeypatch.setenv(sfc.ATTEMPT_BUDGET_ENV, "1")
    assert sfc.attempt_budget_limit() == 1
    monkeypatch.setenv(sfc.ATTEMPT_BUDGET_ENV, "999")
    assert sfc.attempt_budget_limit() == sfc.ATTEMPT_BUDGET_MAX, "钳到上限"
    monkeypatch.setenv(sfc.ATTEMPT_BUDGET_ENV, "abc")
    assert sfc.attempt_budget_limit() == sfc.ATTEMPT_BUDGET_DEFAULT, "非法值回默认"


def test_attempt_budget_request_and_exhaustion():
    budget = sfc._AttemptBudget(2)
    assert budget.request() is True and not budget.exhausted(), "第一发还有余额"
    assert budget.request() is True and budget.exhausted(), "花到上限即算耗尽"
    assert budget.request() is False, "耗尽后 request 拒绝再发"
    assert budget.spent == 2


def test_open_retrying_stops_when_budget_exhausted(monkeypatch):
    """预算 ≤ 传输重试上限时：预算先到，网关不再被继续施压。"""
    attempts = []

    def fake_urlopen(req, timeout=None):
        attempts.append(1)
        raise _http_error(429)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr(sfc, "_sleep_backoff", lambda seconds, cancel_token=None: None)
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    budget = sfc._AttemptBudget(2)
    with pytest.raises(urllib.error.HTTPError):
        client._open_retrying(object(), timeout=1.0, attempt_budget=budget)
    assert len(attempts) == 2, "首次 + 1 次重试后预算耗尽，不再重试"
    assert budget.exhausted()


def test_chat_structured_gives_each_candidate_fresh_budget(monkeypatch):
    """每个候选各持一张新预算：后备链的恢复能力不因主模型烧完预算而失效。"""
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    budgets = []
    calls = []

    def fake_model(messages, model="", **kwargs):
        calls.append(model)
        budgets.append(kwargs.get("attempt_budget"))
        if model == "bad-model":
            raise RuntimeError("API HTTP 500: boom")
        return {"ok": True}

    monkeypatch.setattr(client, "_chat_structured_model", fake_model)
    out = client.chat_structured(
        [{"role": "user", "content": "hi"}], model="bad-model",
        fallback_models=["good-model"])
    assert out == {"ok": True}
    assert calls == ["bad-model", "good-model"]
    assert len(budgets) == 2 and budgets[0] is not budgets[1], \
        "候选之间不共享预算对象"
    assert all(isinstance(b, sfc._AttemptBudget) for b in budgets)


def test_parse_retry_honours_exhausted_budget(monkeypatch):
    """解析重试是主动升级点：预算耗尽时即使次数没用完也停止重出。"""
    rounds = []

    def call_once():
        rounds.append(1)
        raise sfc.StructuredOutputParseError("bad json")

    budget = sfc._AttemptBudget(1)
    budget.request()  # 模拟首次请求已把预算烧完
    with pytest.raises(sfc.StructuredOutputParseError):
        sfc._call_with_parse_retry(call_once, retries=3, attempt_budget=budget)
    assert len(rounds) == 1, "预算耗尽：不重出第二版"
    # 对照：预算充足时按 retries 上限正常重出。
    rounds.clear()
    with pytest.raises(sfc.StructuredOutputParseError):
        sfc._call_with_parse_retry(call_once, retries=3, attempt_budget=sfc._AttemptBudget(9))
    assert len(rounds) == 4, "默认预算下 1+3 次解析尝试都放行"
