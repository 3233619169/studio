# -*- coding: utf-8 -*-
"""tests/test_llm_trace.py — LLM 调用留痕与任务中心全链路测试。"""

import os
import sys
import tempfile
import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from studio_core import llm_trace
from server.schemas import LlmTraceSummary, LlmTraceDetail


@pytest.fixture
def clean_trace_env(tmp_path, monkeypatch):
    """隔离每个测试的留痕存储目录。"""
    trace_dir = str(tmp_path / "studio_traces")
    monkeypatch.setenv(llm_trace.TRACE_DIR_ENV, trace_dir)
    monkeypatch.setenv(llm_trace.TRACE_ENV, "1")
    return trace_dir


def test_trace_root_persistence(clean_trace_env):
    """留痕目录默认为持久化路径，支持环境重定向。"""
    root = llm_trace.trace_root()
    assert root == clean_trace_env
    assert os.path.abspath(root) == os.path.abspath(clean_trace_env)


def test_trace_lifecycle_with_tokens(clean_trace_env):
    """完整的 begin -> finish 链路，正确留痕耗时与 Token 统计。"""
    tid = llm_trace.begin(
        stage="script_test",
        model="spark-x2.6",
        messages=[{"role": "user", "content": "你好"}],
        job_id="job_001",
    )
    assert len(tid) == 32

    # 刚 begin 未 finish 时读取：状态为 error 且 completed_at 为 0
    traces_in_flight = llm_trace.traces_for_job("job_001")
    assert len(traces_in_flight) == 1
    assert traces_in_flight[0]["trace_id"] == tid
    assert traces_in_flight[0]["stage"] == "script_test"
    assert traces_in_flight[0]["model"] == "spark-x2.6"
    assert traces_in_flight[0]["completed_at"] == 0.0

    # 收口
    llm_trace.finish(
        tid,
        status="ok",
        raw_output="世界你好",
        duration_ms=125,
        prompt_tokens=15,
        completion_tokens=25,
        total_tokens=40,
        model="spark-x2.6",
    )

    # 校验摘要
    traces = llm_trace.traces_for_job("job_001")
    assert len(traces) == 1
    summary = traces[0]
    assert summary["trace_id"] == tid
    assert summary["status"] == "ok"
    assert summary["duration_ms"] == 125
    assert summary["prompt_tokens"] == 15
    assert summary["completion_tokens"] == 25
    assert summary["total_tokens"] == 40
    assert summary["raw_chars"] == len("世界你好")
    assert summary["has_messages"] is True

    # 校验全文详情
    detail = llm_trace.trace_detail(tid)
    assert detail is not None
    assert detail["raw_output"] == "世界你好"
    assert detail["prompt_tokens"] == 15
    assert detail["completion_tokens"] == 25
    assert detail["total_tokens"] == 40


def test_preflight_error_recording(clean_trace_env):
    """网关配置错误或降级前置报错时记录 preflight error trace。"""
    tid = llm_trace.record_preflight_error(
        stage="asset_extract",
        model="default",
        error="未配置大模型 API Key，已自动由确定性规则提取",
        job_id="job_degrade_002",
    )
    assert len(tid) == 32

    traces = llm_trace.traces_for_job("job_degrade_002")
    assert len(traces) == 1
    assert traces[0]["trace_id"] == tid
    assert traces[0]["status"] == "error"
    assert "未配置大模型 API Key" in traces[0]["error"]
    assert traces[0]["duration_ms"] == 0


def test_traces_for_job_alt_ids(clean_trace_env):
    """支持通过 job_id 或 alt_ids (如 request_id) 检索留痕。"""
    tid = llm_trace.begin(
        stage="storyboard_batch",
        model="spark-x2.6",
        job_id="req-uuid-999",
    )
    llm_trace.finish(tid, status="ok", raw_output="Batch result")

    # 直接用 job_id="job_real_123" 查不到
    assert len(llm_trace.traces_for_job("job_real_123")) == 0

    # 传入 alt_ids=["req-uuid-999"] 可以查到
    traces = llm_trace.traces_for_job("job_real_123", alt_ids=["req-uuid-999"])
    assert len(traces) == 1
    assert traces[0]["trace_id"] == tid


def test_schema_token_fields():
    """验证 LlmTraceSummary 与 LlmTraceDetail 契约字段完整包含 Token 指标。"""
    summary = LlmTraceSummary(
        trace_id="a" * 32,
        stage="test",
        model="test",
        status="ok",
        duration_ms=100,
        started_at=1000.0,
        completed_at=1000.1,
        gate_ok=True,
        error="",
        raw_chars=50,
        has_messages=True,
        prompt_tokens=10,
        completion_tokens=20,
        total_tokens=30,
    )
    assert summary.prompt_tokens == 10
    assert summary.completion_tokens == 20
    assert summary.total_tokens == 30
