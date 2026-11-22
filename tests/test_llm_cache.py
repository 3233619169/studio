# -*- coding: utf-8 -*-
"""确定性结果缓存（stage|inputsHash）：键稳定性、TTL、完整性底线与客户端集成。

判据：
- 键对 model / temperature / messages 敏感，对无关 meta 不敏感；
- 只缓存完整结果（_truncated 拒收）；损坏文件按未命中；
- TTL 过期即未命中；ttl=0 关闭缓存；
- 客户端 chat_structured 命中缓存不再请求供应商；换 stage / 换温度绕开缓存。
"""

import json
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import llm_cache  # noqa: E402
import siliconflow_client as sfc  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVEL2DRAMA_LLM_CACHE_DIR", str(tmp_path / "cache"))
    llm_cache.clear_cache()
    yield
    llm_cache.clear_cache()


def _config(monkeypatch, stages=("seg",), ttl_hours=12.0):
    monkeypatch.setattr(llm_cache, "_global_config",
                        lambda: {"llm_cache_stages": list(stages),
                                 "llm_cache_ttl_hours": ttl_hours})


def _patch_model(monkeypatch, client, results):
    calls = []

    def fake_model(messages, model="", **kwargs):
        calls.append({"model": model, "kwargs": kwargs})
        outcome = results.pop(0) if isinstance(results, list) else results
        return outcome

    monkeypatch.setattr(client, "_chat_structured_model", fake_model)
    return calls


def test_entry_key_stable_and_sensitive(monkeypatch):
    _config(monkeypatch, stages=("seg",))
    messages = [{"role": "user", "content": "hello"}]
    key_a = llm_cache.entry_key("seg", "m1", 0.25, "plan", messages)
    key_b = llm_cache.entry_key("seg", "m1", 0.25, "plan", messages)
    assert key_a == key_b and len(key_a) == 64, "同参数必须同键（幂等）"
    assert llm_cache.entry_key("seg", "m2", 0.25, "plan", messages) != key_a, "换模型必须换键"
    assert llm_cache.entry_key("seg", "m1", 0.9, "plan", messages) != key_a, "换温度必须换键"
    assert llm_cache.entry_key("seg", "m1", 0.25, "plan",
                               messages + [{"role": "user", "content": "x"}]) != key_a, \
        "换输入必须换键"
    assert llm_cache.entry_key("other", "m1", 0.25, "plan", messages) == "", \
        "未启用的 stage 不产生缓存键"
    assert llm_cache.entry_key("", "m1", 0.25, "plan", messages) == "", \
        "未登记 stage 的调用不缓存"


def test_store_lookup_roundtrip_and_completeness_floor(monkeypatch):
    _config(monkeypatch, stages=("seg",))
    key = llm_cache.entry_key("seg", "m1", 0.25, "plan", [{"role": "user", "content": "x"}])
    assert llm_cache.store(key, {"scenes": [{"text": "v1"}]}) is True
    payload = llm_cache.lookup(key)
    assert payload == {"scenes": [{"text": "v1"}]}
    # 截断结果拒收：不许用半截稿冒充「已经生成过」。
    truncated = {"scenes": [], "_truncated": True}
    assert llm_cache.store(key, truncated) is False
    # 已写入的截断文件（防御旧数据）按未命中处理。
    root = llm_cache.cache_root()
    with open(os.path.join(root, key + ".json"), "w", encoding="utf-8") as stream:
        json.dump({"stored_at": time.time(), "payload": truncated}, stream)
    assert llm_cache.lookup(key) is None


def test_lookup_ttl_expiry_and_zero_ttl(monkeypatch, tmp_path):
    _config(monkeypatch, stages=("seg",), ttl_hours=12.0)
    key = llm_cache.entry_key("seg", "m1", 0.25, "plan", [{"role": "user", "content": "x"}])
    llm_cache.store(key, {"ok": 1})
    assert llm_cache.lookup(key) == {"ok": 1}
    # 手写一条过期记录：stored_at 超出 TTL。
    root = llm_cache.cache_root()
    with open(os.path.join(root, key + ".json"), "w", encoding="utf-8") as stream:
        json.dump({"stored_at": time.time() - 1_000_000, "payload": {"ok": 1}}, stream)
    assert llm_cache.lookup(key) is None, "过期即未命中"
    # ttl=0 = 关闭缓存。
    _config(monkeypatch, stages=("seg",), ttl_hours=0.0)
    llm_cache.store(key, {"ok": 1})
    assert llm_cache.lookup(key) is None, "TTL 为 0 时缓存整体关闭"


def test_lookup_corrupt_file_is_miss(monkeypatch):
    _config(monkeypatch, stages=("seg",))
    key = llm_cache.entry_key("seg", "m1", 0.25, "plan", [{"role": "user", "content": "x"}])
    root = llm_cache.cache_root()
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, key + ".json"), "w", encoding="utf-8") as stream:
        stream.write("{not json")
    assert llm_cache.lookup(key) is None, "损坏文件按未命中，绝不抛错"


def test_enabled_stages_default_and_explicit(monkeypatch):
    monkeypatch.setattr(llm_cache, "_global_config", lambda: {})
    assert llm_cache.enabled_stages() == list(llm_cache.DEFAULT_CACHE_STAGES), \
        "配置未写该键时用内置默认（只开修复型调用）"
    monkeypatch.setattr(llm_cache, "_global_config", lambda: {"llm_cache_stages": []})
    assert llm_cache.enabled_stages() == [], "显式空表 = 全关"
    monkeypatch.setattr(llm_cache, "_global_config",
                        lambda: {"llm_cache_stages": "a, b ,c"})
    assert llm_cache.enabled_stages() == ["a", "b", "c"], "逗号分隔字符串也认"


def test_chat_structured_cache_hit_skips_provider(monkeypatch):
    _config(monkeypatch, stages=("seg",))
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    calls = _patch_model(monkeypatch, client,
                         [{"scenes": [{"text": "v1"}]}, {"scenes": [{"text": "v1"}]}])
    statuses = []
    meta = {"stage": "seg", "ep": 1}
    msgs = [{"role": "user", "content": "hello"}]
    first = client.chat_structured(msgs, model="m1", meta=meta, on_status=statuses.append)
    assert first["scenes"] == [{"text": "v1"}]
    assert not first.get("_cache_hit")
    assert len(calls) == 1

    second = client.chat_structured(msgs, model="m1", meta=meta, on_status=statuses.append)
    assert second.get("_cache_hit") is True, "同参数重入必须命中缓存"
    assert second["scenes"] == first["scenes"]
    assert len(calls) == 1, "命中缓存不再请求供应商"
    assert any(row.get("status") == "cache_hit" for row in statuses)

    third = client.chat_structured(msgs, model="m1", temperature=0.9, meta=meta)
    assert not third.get("_cache_hit")
    assert len(calls) == 2, "换温度 = 换键 = 真请求"


def test_chat_structured_truncated_result_not_cached(monkeypatch):
    _config(monkeypatch, stages=("seg",))
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    calls = _patch_model(
        monkeypatch, client,
        [{"scenes": [], "_truncated": True}, {"scenes": [{"text": "v2"}]}])
    meta = {"stage": "seg"}
    msgs = [{"role": "user", "content": "hello"}]
    first = client.chat_structured(msgs, model="m1", meta=meta)
    assert first.get("_truncated") is True
    second = client.chat_structured(msgs, model="m1", meta=meta)
    assert second.get("_cache_hit") is None, "截断结果不进缓存，重入必须真请求"
    assert len(calls) == 2


def test_chat_structured_disabled_stage_bypasses_cache(monkeypatch):
    _config(monkeypatch, stages=("seg",))
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    calls = _patch_model(monkeypatch, client, [{"scenes": ["a"]}, {"scenes": ["b"]}])
    client.chat_structured([{"role": "user", "content": "x"}], model="m1",
                           meta={"stage": "creative"})
    client.chat_structured([{"role": "user", "content": "x"}], model="m1",
                           meta={"stage": "creative"})
    assert len(calls) == 2, "创意 stage（未启用）每次都真请求——重 roll 必须给新的"


def test_entry_key_base_url_and_explicit_flag(monkeypatch):
    _config(monkeypatch, stages=("seg",))
    messages = [{"role": "user", "content": "hello"}]
    base = llm_cache.entry_key("seg", "m1", 0.25, "plan", messages, base_url="https://a/v1")
    # base_url 进键：换供应商网关（同名模型）不许互相回放；尾斜杠归一化。
    assert llm_cache.entry_key("seg", "m1", 0.25, "plan", messages,
                               base_url="https://a/v1/") == base, "尾斜杠归一化"
    assert llm_cache.entry_key("seg", "m1", 0.25, "plan", messages,
                               base_url="https://b/v1") != base, "换网关必须换键"
    # explicit=False：显式绕开（重 roll），永不产生缓存键。
    assert llm_cache.entry_key("seg", "m1", 0.25, "plan", messages,
                               base_url="https://a/v1", explicit=False) == ""
    # explicit=True：显式要求缓存——白名单外的 stage 也允许（调用点自己把关）。
    bypass = llm_cache.entry_key("creative", "m1", 0.25, "plan", messages,
                                 base_url="https://a/v1", explicit=True)
    assert len(bypass) == 64, "explicit=True 绕过白名单（校验型调用点专用）"
    _config(monkeypatch, stages=())
    assert llm_cache.enabled_stages() == []
    assert llm_cache.entry_key("creative", "m1", 0.25, "plan", messages) == "", \
        "空表=隐式调用全关"
    assert len(llm_cache.entry_key("creative", "m1", 0.25, "plan", messages,
                                   explicit=True)) == 64, "空表不拦显式调用"
    # ttl=0 连显式调用的 lookup 也关（store 能写、lookup 永远未命中）。
    _config(monkeypatch, stages=("seg",), ttl_hours=0.0)
    key = llm_cache.entry_key("seg", "m1", 0.25, "plan", messages, explicit=True)
    llm_cache.store(key, {"ok": 1})
    assert llm_cache.lookup(key) is None, "TTL=0 是全局关闸，显式调用也不回放"


def test_chat_structured_fallback_result_stored_under_actual_model(monkeypatch):
    """后备模型产出的结果必须落在后备模型自己的键下：主模型键不串味。"""
    _config(monkeypatch, stages=("seg",))
    client = sfc.SiliconFlowClient(api_key="sk-test-key")
    calls = []
    outcomes = [RuntimeError("API HTTP 500: boom"),   # 主模型第一次：失败 → 换后备
                {"scenes": ["from-fallback"]}]        # 后备第一次：成功

    def fake_model(messages, model="", **kwargs):
        calls.append(model)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(client, "_chat_structured_model", fake_model)
    meta = {"stage": "seg"}
    msgs = [{"role": "user", "content": "hello"}]
    first = client.chat_structured(msgs, model="main", meta=meta,
                                   fallback_models=["backup"])
    assert first["scenes"] == ["from-fallback"]
    # 重入：主模型键下没有任何缓存（主模型从没成功过），按候选序预检到
    # 后备键命中即回放——零供应商请求，不为同一份输入付两次钱。
    second = client.chat_structured(msgs, model="main", meta=meta,
                                    fallback_models=["backup"])
    assert second.get("_cache_hit") is True, "后备键命中：不再为后备模型付费"
    assert second["scenes"] == ["from-fallback"]
    assert calls == ["main", "backup"], \
        "后备模型只被真实调用一次，重入直接回放其后备键"


def test_chat_structured_cache_key_separates_gateways(monkeypatch):
    """键含 base_url：换网关后同参数重入必须真请求，不许回放别家的结果。"""
    _config(monkeypatch, stages=("seg",))
    client_a = sfc.SiliconFlowClient(api_key="sk-test-key", base_url="https://a/v1")
    client_b = sfc.SiliconFlowClient(api_key="sk-test-key", base_url="https://b/v1")
    calls_a = _patch_model(monkeypatch, client_a, [{"scenes": ["a"]}])
    calls_b = _patch_model(monkeypatch, client_b, [{"scenes": ["b"]}])
    meta = {"stage": "seg"}
    msgs = [{"role": "user", "content": "x"}]
    first = client_a.chat_structured(msgs, model="m1", meta=meta)
    assert first["scenes"] == ["a"]
    second = client_b.chat_structured(msgs, model="m1", meta=meta)
    assert second["scenes"] == ["b"], "B 网关不许回放 A 网关的缓存"
    assert second.get("_cache_hit") is None
    assert len(calls_b) == 1
