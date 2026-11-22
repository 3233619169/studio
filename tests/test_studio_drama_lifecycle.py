"""HTTP regression tests for empty drafts and recoverable drama deletion."""

import functools
import json
import os
import socketserver
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import studio_server
import studio_dramas
import studio_workflow
import episode_plan_jobs
import task_tracker
import pytest


@contextmanager
def service():
    previous_root = os.environ.get("DRAMA_WORKSPACE_ROOT")
    previous_active = studio_server.StudioHandler.active_project_dir
    with tempfile.TemporaryDirectory(prefix="studio-lifecycle-") as root:
        os.environ["DRAMA_WORKSPACE_ROOT"] = root
        studio_server.StudioHandler.active_project_dir = root
        task_tracker.reset()
        handler = functools.partial(studio_server.StudioHandler, directory=root)
        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def request(path, payload=None):
            data = json.dumps(payload).encode("utf-8") if payload is not None else None
            req = urllib.request.Request("http://127.0.0.1:%d%s" % (server.server_address[1], path),
                                         data, {"Content-Type": "application/json"} if data else {})
            try:
                response = urllib.request.urlopen(req, timeout=10)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                return response.code, json.loads(response.read().decode("utf-8"))

        try:
            yield root, request
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
            task_tracker.reset()
            studio_server.StudioHandler.active_project_dir = previous_active
            if previous_root is None:
                os.environ.pop("DRAMA_WORKSPACE_ROOT", None)
            else:
                os.environ["DRAMA_WORKSPACE_ROOT"] = previous_root


def project(root, name):
    path = studio_dramas.new_project_path(root, name)
    os.makedirs(path)
    with open(os.path.join(path, "00-原著全文.txt"), "w", encoding="utf-8") as stream:
        stream.write("原著内容必须保留")
    return path


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_empty_draft_and_duplicate_creation():
    with service() as (root, request):
        status, created = request("/api/dramas/create", {"name": "全新剧目 with spaces", "novel_text": ""})
        assert status == 200, created
        path = created["active_path"]
        draft = studio_workflow.draft_path(path, 1)
        os.makedirs(os.path.dirname(draft), exist_ok=True)
        with open(draft, "w", encoding="utf-8") as stream:
            stream.write(" \n\t")
        status, data = request("/api/script/get?ep=1&project=" + urllib.parse.quote(path))
        assert status == 200 and not data["has_draft"], data
        assert data["workflow"]["stage"] == 0 and data["workflow"]["state"] == "source_missing", data
        status, duplicate = request("/api/dramas/create", {"name": "全新剧目 with spaces", "novel_text": "不得覆盖"})
        assert status == 409, duplicate
        assert not os.path.exists(os.path.join(path, "00-原著全文.txt"))
        for invalid in ("../escape", "CON", "C:\\outside", "foo/bar", ".hidden"):
            assert request("/api/dramas/create", {"name": invalid})[0] == 422


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_delete_restore_and_active_project_cleanup():
    with service() as (root, request):
        first = project(root, "保留剧目")
        second = project(root, "待删除剧目")
        studio_server.StudioHandler.active_project_dir = first
        os.makedirs(os.path.join(second, "deliver", "videos"))
        sentinel = os.path.join("deliver", "videos", "render.bin")
        with open(os.path.join(second, sentinel), "wb") as stream:
            stream.write(b"render-sentinel")
        assert request("/api/dramas/delete", {"path": second, "confirm_name": "错误名称"})[0] == 422
        status, deleted = request("/api/dramas/delete", {"path": second, "confirm_name": "待删除剧目"})
        assert status == 200 and deleted["active_path"] == first, deleted
        assert os.path.isdir(first) and not os.path.exists(second)
        assert all(item["path"] != second for item in request("/api/dramas/list")[1]["dramas"])
        assert request("/api/dramas/delete", {"path": second, "confirm_name": "待删除剧目"})[0] == 404
        assert request("/api/dramas/switch", {"path": second})[0] == 404
        assert request("/api/workflow?ep=1&project=" + urllib.parse.quote(second))[0] == 404
        assert request("/api/dramas/switch", {"path": os.path.join(root, ".studio-trash", deleted["trash_id"], "project")})[0] == 409
        status, restored = request("/api/dramas/restore", {"trash_id": deleted["trash_id"]})
        assert status == 200 and restored["path"] == second, restored
        with open(os.path.join(second, sentinel), "rb") as stream:
            assert stream.read() == b"render-sentinel"
        assert request("/api/dramas/restore", {"trash_id": deleted["trash_id"]})[0] == 404
        studio_server.StudioHandler.active_project_dir = second
        status, deleted = request("/api/dramas/delete", {"path": second, "confirm_name": "待删除剧目"})
        assert status == 200 and deleted["active_path"] == "", deleted
        assert studio_server.StudioHandler.active_project_dir == root
        assert request("/api/dramas/delete", {"path": root, "confirm_name": os.path.basename(root)})[0] == 422
        assert request("/api/dramas/delete", {"path": os.path.dirname(root), "confirm_name": "x"})[0] == 422
        assert request("/api/dramas/delete", {"path": "unknown", "confirm_name": "保留剧目"})[0] == 422
        assert request("/api/dramas/delete", ["invalid"])[0] == 422
        assert os.path.isdir(first)
        assert request("/api/novel/upload", {"project": second, "text": "不能重建已删除的剧目"})[0] == 404
        assert not os.path.exists(second)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_busy_projects_cannot_be_deleted():
    with service() as (root, request):
        path = project(root, "运行中的剧目")
        payload = {"path": path, "confirm_name": os.path.basename(path)}

        studio_server.update_run_state(path, is_running=True)
        assert request("/api/dramas/delete", payload)[0] == 409
        studio_server.update_run_state(path, is_running=False)

        task = task_tracker.start("video", "生成视频", meta={"project": os.path.basename(path)})
        assert request("/api/dramas/delete", payload)[0] == 409
        task_tracker.finish(task, status="needs_query")
        assert request("/api/dramas/delete", payload)[0] == 409
        task_tracker.finish(task, status="done")

        studio_workflow.begin(path, 1, "script")
        assert request("/api/dramas/delete", payload)[0] == 409
        studio_workflow.finish(path, 1, cancelled=True)

        job = episode_plan_jobs.create_job(path, source_hash="x", scope="all", model="test",
                                           reasoning_profile="fast", target_seconds=60)
        assert request("/api/dramas/delete", payload)[0] == 409
        episode_plan_jobs.finish_cancel(path, job["job_id"])

        # Exercise the HTTP request lease, including release after the request finishes.
        entered, release = threading.Event(), threading.Event()
        original = studio_server.StudioHandler._do_post_request
        def blocked(handler):
            if handler.path == "/api/test-lifecycle-request":
                entered.set()
                release.wait(timeout=5)
                return studio_server.send_json(handler, 200, {"ok": True})
            return original(handler)
        studio_server.StudioHandler._do_post_request = blocked
        worker = threading.Thread(target=lambda: request("/api/test-lifecycle-request", {"project": path}))
        try:
            worker.start()
            assert entered.wait(timeout=3)
            assert request("/api/dramas/delete", payload)[0] == 409
        finally:
            release.set()
            worker.join(timeout=5)
            studio_server.StudioHandler._do_post_request = original
        assert not studio_server._DRAMA_REQUESTS, studio_server._DRAMA_REQUESTS
        assert request("/api/dramas/delete", payload)[0] == 200


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_restore_preserves_new_same_named_project():
    with service() as (root, request):
        path = project(root, "重名恢复")
        deleted = request("/api/dramas/delete", {"path": path, "confirm_name": "重名恢复"})[1]
        project(root, "重名恢复")
        assert request("/api/dramas/restore", {"trash_id": deleted["trash_id"]})[0] == 409
        assert os.path.isdir(path)
        assert os.path.isdir(os.path.join(root, ".studio-trash", deleted["trash_id"], "project"))
        assert request("/api/dramas/restore", {"trash_id": "../outside"})[0] == 422


def expect_value_error(action, message):
    try:
        action()
    except ValueError as error:
        assert str(error) == message, (str(error), message)
        return
    raise AssertionError("expected ValueError: " + message)


def test_recycle_many_batch_and_idempotent():
    with tempfile.TemporaryDirectory(prefix="studio-batch-") as root:
        paths = [project(root, name) for name in ("批量一", "批量二", "批量三")]
        result = studio_dramas.recycle_many(root, paths, 3)
        assert result["requested"] == 3 and result["skipped"] == [], result
        assert [item["path"] for item in result["deleted"]] == paths, result
        assert all(item["trash_id"] for item in result["deleted"])
        for path in paths:
            assert not os.path.exists(path)
        for item in result["deleted"]:
            kept = os.path.join(root, ".studio-trash", item["trash_id"], "project")
            assert os.path.isdir(kept), kept
            with open(os.path.join(kept, "00-原著全文.txt"), "r", encoding="utf-8") as stream:
                assert stream.read() == "原著内容必须保留"

        trash = os.path.join(root, ".studio-trash")
        assert sorted(os.listdir(trash)) == sorted(item["trash_id"] for item in result["deleted"])

        again = studio_dramas.recycle_many(root, paths, 3)
        assert again["requested"] == 3 and again["deleted"] == [], again
        assert [item["path"] for item in again["skipped"]] == paths, again
        assert sorted(os.listdir(trash)) == sorted(item["trash_id"] for item in result["deleted"])


def test_recycle_many_validation():
    with tempfile.TemporaryDirectory(prefix="studio-batch-") as root:
        first, second = project(root, "校验一"), project(root, "校验二")
        for invalid in (None, 0, 1, 3, True):
            expect_value_error(lambda value=invalid: studio_dramas.recycle_many(root, [first, second], value),
                              "确认数量与所选剧目数量不一致")
        assert os.path.isdir(first) and os.path.isdir(second)

        for invalid in ([], None, "not-a-list", (first, second)):
            expect_value_error(lambda value=invalid: studio_dramas.recycle_many(root, value, 1),
                              "请选择要删除的剧目")
        for invalid in (["", first], [first, 123], [None], [first, {"path": second}]):
            expect_value_error(lambda value=invalid: studio_dramas.recycle_many(root, value, 2),
                              "剧目路径无效")
        assert os.path.isdir(first) and os.path.isdir(second)


def test_recycle_many_skips_missing_and_dedupes():
    with tempfile.TemporaryDirectory(prefix="studio-batch-") as root:
        first, second = project(root, "跳过一"), project(root, "跳过二")
        missing = os.path.join(root, "projects", "已不存在")
        result = studio_dramas.recycle_many(root, [first, missing, second], 3)
        assert result["requested"] == 3, result
        assert [item["path"] for item in result["deleted"]] == [first, second], result
        assert [item["path"] for item in result["skipped"]] == [missing], result
        assert result["skipped"][0]["error"] == "剧目已不存在，请刷新列表", result

        duplicate, keep = project(root, "重复路径"), project(root, "重复保留")
        deduped = studio_dramas.recycle_many(root, [duplicate, duplicate, os.path.join(duplicate, ".")], 1)
        assert deduped["requested"] == 1 and len(deduped["deleted"]) == 1, deduped
        assert os.path.isdir(keep)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_delete_batch_success_and_active_cleanup():
    with service() as (root, request):
        kept = project(root, "批量保留")
        active = project(root, "批量当前")
        other = project(root, "批量其他")
        studio_server.StudioHandler.active_project_dir = active

        status, result = request("/api/dramas/delete", {"paths": [active, other], "confirm_count": 2})
        assert status == 200 and result["ok"] is True, result
        assert [item["path"] for item in result["deleted"]] == [active, other], result
        assert result["skipped"] == [] and result["active_path"] == "", result
        assert result["message"] == "已删除 2 个剧目，可撤销删除", result
        assert studio_server.StudioHandler.active_project_dir == root
        assert not os.path.exists(active) and not os.path.exists(other)
        listed = [item["path"] for item in request("/api/dramas/list")[1]["dramas"]]
        assert kept in listed and active not in listed and other not in listed, listed

        status, restored = request("/api/dramas/restore", {"trash_id": result["deleted"][0]["trash_id"]})
        assert status == 200 and restored["path"] == active, restored
        assert os.path.isdir(active)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_delete_batch_guards_partial_and_single_compat():
    with service() as (root, request):
        first, second = project(root, "兼容一"), project(root, "兼容二")
        status, rejected = request("/api/dramas/delete", {"paths": [first, second], "confirm_count": 1})
        assert status == 422 and rejected == {"ok": False, "error": "确认数量与所选剧目数量不一致"}, rejected
        assert os.path.isdir(first) and os.path.isdir(second)

        missing = os.path.join(root, "projects", "已不存在")
        outside = os.path.join(os.path.dirname(root), "越界剧目")
        status, partial = request("/api/dramas/delete", {"paths": [first, missing, outside], "confirm_count": 3})
        assert status == 200 and partial["ok"] is True, partial
        assert [item["path"] for item in partial["deleted"]] == [first], partial
        assert [item["path"] for item in partial["skipped"]] == [missing, outside], partial
        assert partial["message"] == "已删除 1 个剧目，跳过 2 个（%s）" % partial["skipped"][0]["error"], partial
        assert not os.path.exists(first) and os.path.isdir(second)

        status, nothing = request("/api/dramas/delete", {"paths": [missing], "confirm_count": 1})
        assert status == 200 and nothing["ok"] is False and nothing["deleted"] == [], nothing
        assert nothing["message"] == nothing["skipped"][0]["error"], nothing

        status, single = request("/api/dramas/delete", {"path": second, "confirm_name": "兼容二"})
        assert status == 200 and single["trash_id"] and not os.path.exists(second), single
        assert request("/api/dramas/delete", {"path": second, "confirm_name": "兼容二"})[0] == 404
        assert request("/api/dramas/delete", {"paths": [second], "confirm_count": 2})[0] == 422


if __name__ == "__main__":
    for test in (test_empty_draft_and_duplicate_creation, test_delete_restore_and_active_project_cleanup,
                 test_busy_projects_cannot_be_deleted, test_restore_preserves_new_same_named_project,
                 test_recycle_many_batch_and_idempotent, test_recycle_many_validation,
                 test_recycle_many_skips_missing_and_dedupes, test_delete_batch_success_and_active_cleanup,
                 test_delete_batch_guards_partial_and_single_compat):
        test()
        print("PASS", test.__name__)
