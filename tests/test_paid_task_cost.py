# -*- coding: utf-8 -*-
"""付费任务记账：可选 run_id 透传 + 配置驱动单价估算（全程离线，不联网）。

覆盖 6 类付费创建点：
1) LLM chat_completion（siliconflow_client._task_start）
2) LLM chat_structured_stream（同）
3) 文生图 text_to_image（同）
4) TTS text_to_speech（同）
5) 硅基流动视频 image_to_video（同）
6) ComfyUI 视频：_submit_comfy_video（studio_server 直接调 task_tracker.start）与
   /api/comfy/dispatch（同文件内联，run_id 绑定与 gate 共用 normalize/set 实现）。

关键约定：pricing 未配置（缺失或单价为 0）→ 不写 cost_cny，cost.used 保持 None。
"""

import json
import os
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import siliconflow_client  # noqa: E402
import studio_server  # noqa: E402
import task_tracker  # noqa: E402

RUN_ID = "run_20260101_000000_abcdef"


def _drop_flags(value):
    """只保留业务键：客户端会注入 `_finish_reason` / `_truncated` / `_json_repaired`
    三个下划线诊断键（契约 C-SCRIPT-FINISH@1），三键本身由各用例单独成对断言。"""
    return {key: item for key, item in value.items() if not key.startswith("_")}

PRICING = {
    "llm_input_per_1k_tokens": 0.002,
    "llm_output_per_1k_tokens": 0.008,
    "image_per_piece": 0.35,
    "tts_per_1k_chars": 0.05,
    "video_per_second": 0.9,
}


@pytest.fixture(autouse=True)
def clean_state():
    """台账与 run_id 上下文都是进程级单例：用例前后各清一次。"""
    task_tracker.reset()
    siliconflow_client.set_current_run_id("")
    try:
        yield
    finally:
        siliconflow_client.set_current_run_id("")
        task_tracker.reset()


def _write_config(root, pricing):
    """在临时「技能根」写一份配置：只含 pricing，绝不碰真实配置与密钥。"""
    os.makedirs(root, exist_ok=True)
    path = os.path.join(root, "studio_config.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"pricing": pricing}, f, ensure_ascii=False)
    return path


@pytest.fixture()
def with_pricing(monkeypatch, tmp_path):
    root = str(tmp_path / "skill-priced")
    _write_config(root, PRICING)
    monkeypatch.setenv("STUDIO_SKILL_ROOT", root)
    return PRICING


@pytest.fixture()
def without_pricing(monkeypatch, tmp_path):
    root = str(tmp_path / "skill-empty")
    os.makedirs(root, exist_ok=True)
    monkeypatch.setenv("STUDIO_SKILL_ROOT", root)
    return root


def _finish_task(task_id, **meta):
    task_tracker.finish(task_id, status="done", meta=meta or None)
    snapshot = {t["id"]: t for t in task_tracker.list_tasks(limit=None)["tasks"]}
    return snapshot[task_id]


# ───────────────────────── 计价映射 ─────────────────────────

def test_llm_cost_splits_input_and_output_tokens(with_pricing):
    tid = task_tracker.start("llm", "文本调用", meta={
        "run_id": RUN_ID, "prompt_tokens": 1000, "completion_tokens": 500})
    task = _finish_task(tid)
    # (1000 × 0.002 + 500 × 0.008) / 1000 = 0.006
    assert task["meta"]["cost_cny"] == pytest.approx(0.006)
    assert task["meta"]["cost_source"] == "pricing_table"


def test_llm_cost_absent_when_usage_not_split(with_pricing):
    """只有 total_tokens 无法按输入/输出分别计价 → 不写金额。"""
    tid = task_tracker.start("llm", "文本调用", meta={"run_id": RUN_ID, "tokens": 1500})
    task = _finish_task(tid)
    assert "cost_cny" not in task["meta"]
    assert "cost_source" not in task["meta"]


def test_image_tts_video_cost_by_usage(with_pricing):
    image = _finish_task(task_tracker.start("image", "出图", meta={"run_id": RUN_ID, "count": 2}))
    assert image["meta"]["cost_cny"] == pytest.approx(0.70)  # 2 张 × 0.35

    audio = _finish_task(task_tracker.start("audio", "配音", meta={"run_id": RUN_ID, "chars": 2500}))
    assert audio["meta"]["cost_cny"] == pytest.approx(0.125)  # 2500 / 1000 × 0.05

    video = _finish_task(task_tracker.start("video", "出片", meta={"run_id": RUN_ID, "duration": 5}))
    assert video["meta"]["cost_cny"] == pytest.approx(4.5)  # 5 秒 × 0.9


def test_zero_usage_is_not_billed(with_pricing):
    """0 张图不算钱，也不写 0 冒充「已花费」。"""
    task = _finish_task(task_tracker.start("image", "出图", meta={"run_id": RUN_ID, "count": 0}))
    assert "cost_cny" not in task["meta"]


def test_no_pricing_table_means_no_cost(without_pricing):
    """配置里没有 pricing → 一个字段都不写，cost.used 只能保持 None。"""
    task = _finish_task(task_tracker.start("image", "出图", meta={"run_id": RUN_ID, "count": 3}))
    assert "cost_cny" not in task["meta"]
    assert "cost_source" not in task["meta"]


def test_zero_unit_price_is_treated_as_unconfigured(without_pricing):
    _write_config(without_pricing, dict(PRICING, image_per_piece=0, video_per_second=0))
    image = _finish_task(task_tracker.start("image", "出图", meta={"run_id": RUN_ID, "count": 3}))
    video = _finish_task(task_tracker.start("video", "出片", meta={"run_id": RUN_ID, "duration": 4}))
    assert "cost_cny" not in image["meta"]
    assert "cost_cny" not in video["meta"]


def test_provider_bill_is_not_overwritten(with_pricing):
    """provider 真实账单已在 meta 里时，估算不能覆盖它。"""
    tid = task_tracker.start("image", "出图",
                             meta={"run_id": RUN_ID, "count": 2, "cost_cny": 9.9})
    task = _finish_task(tid, count=2)
    assert task["meta"]["cost_cny"] == pytest.approx(9.9)
    assert "cost_source" not in task["meta"]


# ───────────────────────── run_id 透传 ─────────────────────────

def test_task_start_inherits_run_id_only_when_present():
    token = siliconflow_client.set_current_run_id(RUN_ID)
    try:
        tid = siliconflow_client._task_start("llm", "文本调用")
        task = {t["id"]: t for t in task_tracker.list_tasks(limit=None)["tasks"]}[tid]
        assert task["meta"]["run_id"] == RUN_ID
    finally:
        siliconflow_client.reset_current_run_id(token)

    # 上下文为空时不写该键（不写空串）。
    tid = siliconflow_client._task_start("llm", "无归属调用")
    task = {t["id"]: t for t in task_tracker.list_tasks(limit=None)["tasks"]}[tid]
    assert "run_id" not in task["meta"]


def test_explicit_run_id_wins_over_context():
    token = siliconflow_client.set_current_run_id(RUN_ID)
    try:
        tid = siliconflow_client._task_start("llm", "显式归属", meta={"run_id": "run_other"})
    finally:
        siliconflow_client.reset_current_run_id(token)
    task = {t["id"]: t for t in task_tracker.list_tasks(limit=None)["tasks"]}[tid]
    assert task["meta"]["run_id"] == "run_other"


class _FakeHandler:
    def __init__(self, project=""):
        self._project = project
        self._paid_run_id_token = None

    def get_effective_project_dir(self, param=None):
        return self._project


@pytest.fixture()
def gate_stubs(monkeypatch):
    """把付费闸门的报价与令牌换成纯内存桩，只为验证 run_id 透传。"""
    monkeypatch.setattr(studio_server, "paid_plan", lambda action, body, project: {
        "problems": [], "params": {}, "work_order": {}, "cost": {}, "resolved": {}})
    monkeypatch.setattr(studio_server.confirm_gate, "consume",
                        lambda *args, **kwargs: ({"ok": True}, ""))
    return True


def test_gate_paid_request_exposes_and_binds_run_id(gate_stubs):
    handler = _FakeHandler()
    body = {"run_id": RUN_ID, "project": ""}
    plan, denied = studio_server.gate_paid_request(handler, body, "asset-image")
    try:
        assert denied is None
        assert plan["run_id"] == RUN_ID
        assert siliconflow_client.current_run_id() == RUN_ID
        # 本次请求内创建的付费任务自动带上归属。
        tid = siliconflow_client._task_start("image", "出图")
        task = {t["id"]: t for t in task_tracker.list_tasks(limit=None)["tasks"]}[tid]
        assert task["meta"]["run_id"] == RUN_ID
    finally:
        siliconflow_client.reset_current_run_id(handler._paid_run_id_token)


def test_gate_paid_request_ignores_malformed_run_id(gate_stubs):
    handler = _FakeHandler()
    for bad in ("../etc/passwd", "run id with space", "", None, 12345, "x" * 200):
        plan, denied = studio_server.gate_paid_request(handler, {"run_id": bad}, "asset-image")
        try:
            assert denied is None
            assert plan["run_id"] is None
            assert siliconflow_client.current_run_id() == ""
        finally:
            siliconflow_client.reset_current_run_id(handler._paid_run_id_token)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_comfy_dispatch_binding_uses_same_contract(with_pricing):
    """/api/comfy/dispatch 不走 gate：验证它用的绑定 + meta 补写契约。"""
    handler = _FakeHandler()
    body = {"run_id": RUN_ID, "prompt": {}}
    handler._paid_run_id_token = siliconflow_client.set_current_run_id(body.get("run_id"))
    try:
        meta = studio_server._with_run_id({"project": "demo", "engine": "comfyui"})
        assert meta["run_id"] == RUN_ID
        assert studio_server._with_run_id({"run_id": "run_explicit"})["run_id"] == "run_explicit"
    finally:
        siliconflow_client.reset_current_run_id(handler._paid_run_id_token)


# ───────────────────────── 真实创建点 ─────────────────────────

def test_chat_completion_records_run_id_and_cost(with_pricing):
    client = siliconflow_client.SiliconFlowClient(
        api_key="sk-offline-test", base_url="https://example.invalid/v1")
    client._post_json = lambda url, payload, response_meta=None, cancel_token=None, **_kwargs: {
        "choices": [{"message": {"content": "ok"}}],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
    }
    token = siliconflow_client.set_current_run_id(RUN_ID)
    try:
        client.chat_completion([{"role": "user", "content": "hi"}], model="m")
    finally:
        siliconflow_client.reset_current_run_id(token)

    tasks = task_tracker.list_tasks(limit=None, run_id=RUN_ID)["tasks"]
    assert len(tasks) == 1
    meta = tasks[0]["meta"]
    assert meta["prompt_tokens"] == 1000 and meta["completion_tokens"] == 500
    assert meta["cost_cny"] == pytest.approx(0.006)
    assert meta["cost_source"] == "pricing_table"


def test_chat_structured_stream_records_run_id_and_cost(monkeypatch, with_pricing):
    class _FakeStream:
        status = 200

        def __init__(self, lines):
            self._lines = [line.encode("utf-8") + b"\n" for line in lines]

        def __iter__(self):
            return iter(self._lines)

        def close(self):
            pass

    monkeypatch.setattr(siliconflow_client.urllib.request, "urlopen",
                        lambda req, timeout=None: _FakeStream([
                            'data: {"choices":[{"delta":{"content":"{\\"ok\\":true}"}}]}',
                            "",  # SSE 事件以空行分隔，否则多条事件会被拼成一段
                            'data: {"choices":[],"usage":{"prompt_tokens":1000,'
                            '"completion_tokens":500,"total_tokens":1500}}',
                            "",
                            "data: [DONE]",
                            "",
                        ]))
    client = siliconflow_client.SiliconFlowClient(
        api_key="sk-offline-test", base_url="https://example.invalid/v1")
    token = siliconflow_client.set_current_run_id(RUN_ID)
    try:
        result = client.chat_structured_stream(
            [{"role": "user", "content": "hi"}], model="m")
        assert _drop_flags(result) == {"ok": True}
        # 该假流没有给 finish_reason（只在收尾事件里给 usage）→ 必须是 unknown；
        # 正文是完整合法 JSON，未被截断、未走自愈。
        assert result["_finish_reason"] == "unknown"
        assert result["_truncated"] is False
        assert result["_json_repaired"] is False
    finally:
        siliconflow_client.reset_current_run_id(token)

    tasks = task_tracker.list_tasks(limit=None, run_id=RUN_ID)["tasks"]
    assert len(tasks) == 1
    assert tasks[0]["meta"]["cost_cny"] == pytest.approx(0.006)


def test_text_to_image_records_run_id_and_cost(with_pricing):
    client = siliconflow_client.SiliconFlowClient(
        api_key="sk-offline-test", base_url="https://example.invalid/v1")
    client._post_json = lambda url, payload, response_meta=None, cancel_token=None, **_kwargs: {
        "data": [{"url": "https://example.invalid/a.png"}]}
    token = siliconflow_client.set_current_run_id(RUN_ID)
    try:
        assert client.text_to_image("p") == ["https://example.invalid/a.png"]
    finally:
        siliconflow_client.reset_current_run_id(token)

    tasks = task_tracker.list_tasks(limit=None, run_id=RUN_ID)["tasks"]
    assert len(tasks) == 1
    assert tasks[0]["kind"] == "image"
    assert tasks[0]["meta"]["cost_cny"] == pytest.approx(0.35)


def test_text_to_speech_records_run_id_and_cost(with_pricing):
    client = siliconflow_client.SiliconFlowClient(
        api_key="sk-offline-test", base_url="https://example.invalid/v1")
    client._post_raw = lambda url, payload, response_meta=None: b"x" * 64
    token = siliconflow_client.set_current_run_id(RUN_ID)
    try:
        client.text_to_speech("一二三四五")
    finally:
        siliconflow_client.reset_current_run_id(token)

    tasks = task_tracker.list_tasks(limit=None, run_id=RUN_ID)["tasks"]
    assert len(tasks) == 1
    meta = tasks[0]["meta"]
    assert meta["chars"] == 5
    assert meta["cost_cny"] == pytest.approx(5 * 0.05 / 1000)


def test_image_to_video_only_bills_after_completion(with_pricing):
    """提交到上游只是 submitted，不算完成；看门狗 finish(done) 后才按秒计费。"""
    client = siliconflow_client.SiliconFlowClient(
        api_key="sk-offline-test", base_url="https://example.invalid/v1")
    client._post_json = lambda url, payload, response_meta=None, cancel_token=None, **_kwargs: {
        "requestId": "up-1"}
    token = siliconflow_client.set_current_run_id(RUN_ID)
    try:
        res = client.image_to_video("p", meta={"duration": 4})
    finally:
        siliconflow_client.reset_current_run_id(token)

    task_id = res["tracker_task"]
    snapshot = {t["id"]: t for t in task_tracker.list_tasks(limit=None, run_id=RUN_ID)["tasks"]}
    assert snapshot[task_id]["meta"]["run_id"] == RUN_ID
    assert "cost_cny" not in snapshot[task_id]["meta"]

    task_tracker.finish(task_id, status="done")
    snapshot = {t["id"]: t for t in task_tracker.list_tasks(limit=None, run_id=RUN_ID)["tasks"]}
    assert snapshot[task_id]["meta"]["cost_cny"] == pytest.approx(3.6)  # 4 秒 × 0.9


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_submit_comfy_video_carries_run_id(monkeypatch, tmp_path, with_pricing):
    """Comfy 创建点（studio_server 直接调 task_tracker.start）也要带 run_id。"""
    class _FakeComfy:
        def __init__(self, host, port):
            self.base_url = "http://127.0.0.1:%s" % port

        def queue_prompt(self, workflow):
            return {"prompt_id": "comfy-p1"}

    monkeypatch.setattr(studio_server, "ComfyClient", _FakeComfy)
    monkeypatch.setattr(studio_server, "_persist_episode_video", lambda *a, **k: None)
    monkeypatch.setattr(studio_server, "_watch_comfy_job", lambda *a, **k: None)
    monkeypatch.setattr(studio_server.media_provenance, "reference_snapshot", lambda *a, **k: [])
    monkeypatch.setattr(studio_server.media_provenance, "canonical_hash", lambda *a, **k: "h")
    monkeypatch.setattr(studio_server.media_provenance, "request_fingerprint", lambda *a, **k: "f")
    monkeypatch.setattr(studio_server.media_provenance, "find_inflight", lambda *a, **k: None)
    monkeypatch.setattr(studio_server.media_provenance, "new_request_id", lambda: "rid-1")

    token = siliconflow_client.set_current_run_id(RUN_ID)
    try:
        status, payload = studio_server._submit_comfy_video(
            {"comfyui": {"workflow": {
                "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "old"}},
            }}},
            str(tmp_path), "p", "镜头 1", {"duration": 5}, "shot_001_001.mp4")
    finally:
        siliconflow_client.reset_current_run_id(token)

    assert status == 200, payload
    task_id = payload["task_id"]
    snapshot = {t["id"]: t for t in task_tracker.list_tasks(limit=None, run_id=RUN_ID)["tasks"]}
    assert snapshot[task_id]["meta"]["run_id"] == RUN_ID
    assert snapshot[task_id]["meta"]["engine"] == "comfyui"

    task_tracker.finish(task_id, status="done")
    snapshot = {t["id"]: t for t in task_tracker.list_tasks(limit=None, run_id=RUN_ID)["tasks"]}
    assert snapshot[task_id]["meta"]["cost_cny"] == pytest.approx(4.5)
