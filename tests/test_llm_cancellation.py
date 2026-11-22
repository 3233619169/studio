"""Focused coverage for Studio text-model request cancellation."""

import os
import sys
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import llm_cancellation
import task_tracker
import siliconflow_client
import pytest


def test_pre_cancel_is_bound_to_request_and_project():
    registry = llm_cancellation.CancellationRegistry()
    first = registry.request_cancel("11111111-1111-4111-8111-111111111111", "project-a")
    assert first["known"] is False
    token = registry.register("11111111-1111-4111-8111-111111111111", "project-b")
    assert token.is_cancelled() is False
    assert registry.request_cancel("22222222-2222-4222-8222-222222222222", "project-a")["known"] is False
    matching = registry.register("22222222-2222-4222-8222-222222222222", "project-a")
    assert matching.is_cancelled() is True


def test_cancel_is_idempotent_isolated_and_cannot_replace_terminal_state():
    registry = llm_cancellation.CancellationRegistry()
    first_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    second_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    first = registry.register(first_id, "project")
    second = registry.register(second_id, "project")

    assert registry.request_cancel(first_id, "project")["status"] == "cancel_requested"
    assert registry.request_cancel(first_id, "project")["status"] == "cancel_requested"
    assert first.is_cancelled()
    assert not second.is_cancelled()
    assert registry.finish(first_id, "completed") == "cancelled"
    assert registry.finish(second_id, "completed") == "completed"
    assert registry.request_cancel(second_id, "project")["status"] == "completed"


def test_active_response_is_closed_on_cancel():
    registry = llm_cancellation.CancellationRegistry()
    token = registry.register("cccccccc-cccc-4ccc-8ccc-cccccccccccc", "project")

    class Response:
        closed = False

        def close(self):
            self.closed = True

    response = Response()
    token.attach_response(response)
    registry.request_cancel(token.request_id, "project")
    assert response.closed is True


def test_cancel_does_not_block_on_a_stuck_response_close():
    """供应商 socket 半死时 close 也可能不返回；取消调用必须先把控制权还给调用方。"""
    registry = llm_cancellation.CancellationRegistry()
    token = registry.register("abababab-abab-4bab-8bab-abababababab", "project")
    release = threading.Event()

    class StuckResponse:
        def close(self):
            release.wait(2)

    token.attach_response(StuckResponse())
    started = time.monotonic()
    result = registry.request_cancel(token.request_id, "project")
    elapsed = time.monotonic() - started
    release.set()

    assert result["status"] == "cancel_requested"
    assert elapsed < 1.0, "取消接口不能被供应商的 close 阻塞"


def test_commit_guard_serializes_cancel_against_commit():
    registry = llm_cancellation.CancellationRegistry()
    request_id = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
    token = registry.register(request_id, "project")
    started = threading.Event()
    finished = threading.Event()
    result = {}

    def commit():
        with token.commit_guard(complete=True):
            started.set()
            time.sleep(0.03)
        finished.set()

    worker = threading.Thread(target=commit)
    worker.start()
    assert started.wait(1)
    result.update(registry.request_cancel(request_id, "project"))
    worker.join(1)
    assert finished.is_set()
    assert result["status"] == "completed"
    assert token.is_cancelled() is False


def test_task_tracker_late_callbacks_cannot_overwrite_cancelled():
    task_tracker.reset()
    try:
        task_id = task_tracker.start("llm", "慢请求", meta={"request_id": "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"})
        assert task_tracker.cancel_by_request("eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee") == 1
        task_tracker.finish(task_id, status="done", note="迟到成功")
        task_tracker.fail(task_id, "迟到失败")
        task_tracker.update(task_id, note="迟到更新")
        task = task_tracker.list_tasks()["tasks"][0]
        assert task["status"] == "cancelled"
        assert task["note"] == "已取消文本模型调用"
    finally:
        task_tracker.reset()


def _run_with_blocking_response(streaming):
    request_id = "ffffffff-ffff-4fff-8fff-ffffffffffff" if streaming else "99999999-9999-4999-8999-999999999999"
    llm_cancellation.REGISTRY.reset()
    entered_read = threading.Event()
    closed = threading.Event()

    class BlockingResponse:
        status = 200
        headers = {}

        def read(self):
            entered_read.set()
            if not closed.wait(2):
                raise TimeoutError("test response was not closed")
            raise OSError("response closed")

        def __iter__(self):
            return self

        def __next__(self):
            entered_read.set()
            if not closed.wait(2):
                raise TimeoutError("test stream was not closed")
            raise OSError("stream closed")

        def close(self):
            closed.set()

    response = BlockingResponse()
    original_urlopen = urllib.request.urlopen
    urllib.request.urlopen = lambda *args, **kwargs: response
    errors = []
    task_tracker.reset()

    def invoke():
        llm_cancellation.bind_request(request_id, "project")
        client = siliconflow_client.SiliconFlowClient("secret-key", "https://provider.invalid/v1")
        try:
            if streaming:
                client.chat_structured_stream(
                    [{"role": "user", "content": "test"}],
                    model="test-model", reasoning_profile="standard",
                )
            else:
                client.chat_completion(
                    [{"role": "user", "content": "test"}],
                    model="test-model", response_format=None,
                )
        except Exception as error:
            errors.append(error)
        finally:
            llm_cancellation.clear_current()

    worker = threading.Thread(target=invoke)
    worker.start()
    try:
        assert entered_read.wait(1)
        llm_cancellation.REGISTRY.request_cancel(request_id, "project")
        worker.join(2)
        assert not worker.is_alive()
        assert closed.is_set()
        assert len(errors) == 1
        assert isinstance(errors[0], llm_cancellation.LLMCancelled)
        task = task_tracker.list_tasks()["tasks"][0]
        assert task["status"] == "cancelled"
    finally:
        urllib.request.urlopen = original_urlopen
        llm_cancellation.REGISTRY.reset()
        task_tracker.reset()


def test_cancel_closes_blocked_non_stream_provider_response():
    _run_with_blocking_response(streaming=False)


def test_cancel_closes_blocked_streaming_provider_response():
    _run_with_blocking_response(streaming=True)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_http_cancel_endpoint_confirms_registered_request():
    import json
    from http.server import ThreadingHTTPServer

    import studio_server

    request_id = "12121212-1212-4121-8121-121212121212"
    project = os.path.normcase(os.path.realpath(ROOT))
    previous_project = studio_server.StudioHandler.active_project_dir

    class QuietStudioHandler(studio_server.StudioHandler):
        def log_message(self, _format, *_args):
            pass

    studio_server.StudioHandler.active_project_dir = project
    llm_cancellation.REGISTRY.reset()
    token = llm_cancellation.REGISTRY.register(request_id, project)
    server = ThreadingHTTPServer(("127.0.0.1", 0), QuietStudioHandler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        payload = json.dumps({
            "request_id": request_id,
            "project": project,
            "reason": "HTTP integration test",
        }).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}/api/llm/cancel",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            result = json.loads(response.read().decode("utf-8"))
        assert result["ok"] is True
        assert result["accepted"] is True
        assert result["known"] is True
        assert result["status"] == "cancel_requested"
        assert token.is_cancelled() is True
    finally:
        server.shutdown()
        server.server_close()
        worker.join(2)
        llm_cancellation.REGISTRY.reset()
        studio_server.StudioHandler.active_project_dir = previous_project


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_cancelled_json_response_preserves_partial_progress():
    import io
    import json

    import studio_server

    request_id = "34343434-3434-4343-8343-343434343434"
    token = llm_cancellation.bind_request(request_id, ROOT)
    assert token is not None
    llm_cancellation.REGISTRY.request_cancel(request_id, ROOT)

    class ResponseHandler:
        headers = {}

        def __init__(self):
            self.wfile = io.BytesIO()
            self.status = None

        def send_response(self, status):
            self.status = status

        def send_header(self, _name, _value):
            pass

        def end_headers(self):
            pass

    handler = ResponseHandler()
    try:
        studio_server.send_json(handler, 200, {
            "ok": True,
            "filled": ["CHR-001"],
            "completed_count": 1,
        })
        result = json.loads(handler.wfile.getvalue().decode("utf-8"))
        assert handler.status == 409
        assert result["cancelled"] is True
        assert result["filled"] == ["CHR-001"]
        assert result["completed_count"] == 1
    finally:
        llm_cancellation.clear_current()
        llm_cancellation.REGISTRY.reset()


def test_non_llm_route_does_not_bind_reused_provider_request_id():
    import io
    import json

    import studio_server

    llm_cancellation.REGISTRY.reset()
    llm_cancellation.clear_current()
    body = json.dumps({"request_id": "provider-task-2026-001"}).encode("utf-8")

    class RequestHandler:
        path = "/api/audio-video/task-status"
        headers = {"Content-Length": str(len(body))}
        rfile = io.BytesIO(body)
        project_dir = ROOT

        def get_effective_project_dir(self, project_value):
            return project_value or ROOT

    assert studio_server.parse_body_json(RequestHandler()) == {
        "request_id": "provider-task-2026-001",
    }
    assert llm_cancellation.current_token() is None

