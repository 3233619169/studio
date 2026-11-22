"""Exercise verbatim route definitions offline, avoiding live-config bootstrap side effects."""

import __future__
import argparse
import ast
import builtins
import http.server
import os
import re
import sys
import threading
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
EPISODE = 3
ROUTES = ("cutlist", "render")
MODES = ("native", "external")
OLD_MTIME = 1600000000
NEW_MTIME = OLD_MTIME + 60


def _offline_imports(modules):
    def import_stub(name, globals=None, locals=None, fromlist=(), level=0):
        if level or name not in modules:
            pytest.fail("Unexpected import in offline audio test: %s" % name)
        return modules[name]

    return dict(vars(builtins), __import__=import_stub)


def _compile_definitions(path, nodes, namespace):
    """Keep original function bodies/line numbers, not a copied route fragment."""
    tree = ast.Module(body=nodes, type_ignores=[])
    exec(compile(tree, str(path), "exec",
                 flags=__future__.annotations.compiler_flag, dont_inherit=True),
         namespace)
    return namespace


@pytest.fixture(scope="module")
def handler_definition():
    path = SCRIPTS / "studio_server.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return next(node for node in tree.body
                if isinstance(node, ast.ClassDef) and node.name == "StudioHandler")


@pytest.fixture
def route_harness(tmp_path, handler_definition):
    project = tmp_path / "offline-project"
    (project / "scripts").mkdir(parents=True)
    (project / "deliver").mkdir()
    (project / "scripts" / "ep-003.md").write_text(
        "# Episode 3\nOffline script fixture.\n", encoding="utf-8")

    flow = {"task": None, "production_ready": True, "reason": ""}
    workflow = SimpleNamespace(
        snapshot=Mock(return_value=flow),
        transaction=Mock(side_effect=nullcontext),
    )
    probe = Mock(return_value=[])
    qc = Mock(return_value={"pending": []})
    media = {
        "has_cutlist": True, "ffmpeg": "offline-ffmpeg",
        "missing": [], "total": 1,
    }
    command = Mock(return_value={
        "ok": True, "returncode": 0, "stdout": "", "stderr": "",
    })
    parse_body = Mock()
    send = Mock(side_effect=lambda handler, status, payload: (status, payload))
    resolve_project = Mock(return_value=str(project))
    local_request = Mock(return_value=True)
    media_status = Mock(return_value=media)
    run_state = Mock()
    namespace = {
        "__name__": "_offline_audio_studio",
        "__builtins__": _offline_imports({
            "episode_budget": SimpleNamespace(),
            "export_cutlist": SimpleNamespace(production_qc_status=qc),
        }),
        "http": http, "threading": threading, "os": os, "re": re,
        "parse_body_json": parse_body,
        "send_json": send,
        "is_local_request": local_request,
        "studio_workflow": workflow,
        # dict.get evaluates its default even when the request supplies ep.
        "detect_active_episode": Mock(return_value=EPISODE),
        "tts_duration": SimpleNamespace(external_audio_issues=probe),
        "cutlist_media_status": media_status,
        "run_skill_cmd": command,
        "update_run_state": run_state,
    }
    _compile_definitions(SCRIPTS / "studio_server.py", [handler_definition], namespace)
    handler_type = namespace["StudioHandler"]
    handler_type.active_project_dir = str(project)
    # Avoid BaseHTTPRequestHandler.__init__: no socket or HTTP server is needed.
    handler = object.__new__(handler_type)
    handler.project_dir = str(project)
    handler.get_effective_project_dir = resolve_project

    def post(route, body):
        handler.path = "/api/pipeline/stage5-" + route
        parse_body.return_value = dict(body)
        response = handler._do_post_request()
        local_request.assert_called_once_with(handler)
        resolve_project.assert_called_once_with(None)
        workflow.transaction.assert_called_once_with()
        workflow.snapshot.assert_called_once_with(str(project), EPISODE)
        assert handler._workflow_body == body
        # The common admission guard and route both consume the cached body.
        assert parse_body.call_args_list == [call(handler), call(handler)]
        assert send.call_count == 1
        return response

    return SimpleNamespace(
        project=project, post=post, command=command, probe=probe, qc=qc,
        media_status=media_status, run_state=run_state,
        output=project / "deliver" / "ep-003_roughcut.mp4",
    )


def _write_cutlist(project, names=("ep-003_cutlist.md", "ep-003_cutlist.json", "ep-003.srt")):
    for name in names:
        (project / "deliver" / name).write_text("offline artifact\n", encoding="utf-8")


def _write_mp4(path, mtime=NEW_MTIME, size=2048):
    # Opaque bytes exercise only the route's file checks, never media decoding.
    path.write_bytes(b"x" * size)
    os.utime(str(path), (mtime, mtime))


def _assert_command(harness, route, mode):
    harness.command.assert_called_once_with(
        "drama.py", [route, "--project", str(harness.project),
                     "--episode", str(EPISODE), "--audio-mode", mode])


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("mode", ["invalid", "", "EXTERNAL", None, False, [], {}])
def test_routes_reject_invalid_audio_mode_before_work(route_harness, route, mode):
    h = route_harness
    status, payload = h.post(route, {"ep": EPISODE, "audio_mode": mode})

    assert status == 400
    assert payload["ok"] is False
    assert "audio_mode" in payload["error"]
    h.probe.assert_not_called()
    h.command.assert_not_called()
    h.media_status.assert_not_called()
    h.qc.assert_not_called()
    h.run_state.assert_not_called()


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("mode", [None, "native", "external"], ids=["default", "native", "external"])
def test_routes_forward_audio_mode_and_success_is_not_acceptance(route_harness, route, mode):
    h = route_harness
    body = {"ep": EPISODE}
    if mode is not None:
        body["audio_mode"] = mode
    expected_mode = mode or "native"

    def complete_command(*args):
        if route == "render":
            if expected_mode == "external":
                h.probe.assert_called_once_with(str(h.project), EPISODE)
            _write_mp4(h.output)
        else:
            _write_cutlist(h.project)
        return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}

    h.command.side_effect = complete_command
    status, payload = h.post(route, body)

    assert status == 200
    assert payload["ok"] is True
    assert payload["audio_mode"] == expected_mode
    assert payload["ep"] == EPISODE
    assert payload["project"] == str(h.project)
    _assert_command(h, route, expected_mode)
    if route == "render" and expected_mode == "external":
        h.probe.assert_called_once_with(str(h.project), EPISODE)
    else:
        # Both explicit and implicit native mode must skip external validation.
        h.probe.assert_not_called()
    if route == "render":
        assert payload["readiness"] == "needs_review"
        assert payload["readiness"] != "accepted"
        assert payload["output_exists"] is True
        assert payload["output"] == "deliver/ep-003_roughcut.mp4"
        h.qc.assert_called_once_with(str(h.project), EPISODE)
        assert [entry.kwargs["is_running"] for entry in h.run_state.call_args_list] == [True, False]
    else:
        assert set(payload["artifacts"]) == {
            "deliver/ep-003_cutlist.md", "deliver/ep-003_cutlist.json", "deliver/ep-003.srt",
        }
        h.qc.assert_not_called()
        h.run_state.assert_not_called()


@pytest.mark.parametrize("force", [False, True])
def test_external_render_returns_422_before_command_even_when_forced(route_harness, force):
    h = route_harness
    blockers = [{"code": "audio_unverified", "reason": "missing measured duration/provenance"}]
    h.probe.return_value = blockers
    # Even an existing render must not bypass validation or look like success.
    _write_mp4(h.output, mtime=OLD_MTIME)

    status, payload = h.post("render", {
        "ep": EPISODE, "audio_mode": "external", "force": force,
    })

    assert status == 422
    assert payload["ok"] is False
    assert payload["audio_mode"] == "external"
    assert payload["blockers"] == blockers
    h.probe.assert_called_once_with(str(h.project), EPISODE)
    h.command.assert_not_called()
    h.qc.assert_not_called()
    h.run_state.assert_not_called()
    assert h.output.stat().st_mtime == OLD_MTIME


@pytest.mark.parametrize("mode", MODES)
def test_old_cutlist_artifacts_cannot_mask_command_failure(route_harness, mode):
    h = route_harness
    _write_cutlist(h.project)
    h.command.return_value = {
        "ok": False, "returncode": 7, "stdout": "", "stderr": "cutlist failed",
    }

    status, payload = h.post("cutlist", {"ep": EPISODE, "audio_mode": mode})

    assert status == 500
    assert payload["ok"] is False
    assert len(payload["artifacts"]) == 3
    assert payload["returncode"] == 7
    assert "cutlist failed" in payload["message"]
    _assert_command(h, "cutlist", mode)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("fresh", [False, True], ids=["stale-mp4", "fresh-mp4"])
def test_mp4_cannot_mask_failed_render_command(route_harness, mode, fresh):
    h = route_harness
    _write_mp4(h.output, mtime=OLD_MTIME)

    def fail_command(*args):
        if fresh:
            _write_mp4(h.output)
        return {"ok": False, "returncode": 9, "stdout": "", "stderr": "render failed"}

    h.command.side_effect = fail_command
    status, payload = h.post("render", {"ep": EPISODE, "audio_mode": mode})

    assert status == 500
    assert payload["ok"] is False
    assert payload["readiness"] == "blocked"
    assert payload["output_exists"] is True
    assert payload["returncode"] == 9
    assert "render failed" in payload["message"]
    assert h.output.stat().st_mtime == (NEW_MTIME if fresh else OLD_MTIME)
    _assert_command(h, "render", mode)
    assert h.run_state.call_args.kwargs["is_running"] is False


@pytest.mark.parametrize("artifact", ["missing", "stale", "empty", "too-small"])
def test_external_render_zero_exit_requires_fresh_nontrivial_mp4(route_harness, artifact):
    h = route_harness
    if artifact == "stale":
        _write_mp4(h.output, mtime=OLD_MTIME)

    def command_without_valid_output(*args):
        if artifact in ("empty", "too-small"):
            _write_mp4(h.output, size=0 if artifact == "empty" else 1024)
        return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}

    h.command.side_effect = command_without_valid_output
    status, payload = h.post("render", {"ep": EPISODE, "audio_mode": "external"})

    assert status == 500
    assert payload["ok"] is False
    assert payload["readiness"] == "blocked"
    assert payload["returncode"] == 0
    h.probe.assert_called_once_with(str(h.project), EPISODE)
    _assert_command(h, "render", "external")


@pytest.fixture
def cli_harness():
    path = SCRIPTS / "drama.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    command = Mock(return_value=17)
    namespace = {
        "__name__": "_offline_audio_cli", "__doc__": ast.get_docstring(tree),
        "__builtins__": _offline_imports({}),
        "argparse": argparse, "os": os, "sys": sys, "HERE": str(SCRIPTS),
        "core": SimpleNamespace(GATE_ORDER=("preflight",)),
        "subprocess": SimpleNamespace(call=command),
    }
    _compile_definitions(path, [node for node in tree.body if isinstance(node, ast.FunctionDef)], namespace)
    return SimpleNamespace(
        parser=namespace["build_parser"](), command=command,
        cutlist=namespace["cmd_cutlist"], render=namespace["cmd_render"],
    )


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("mode", [None, "native", "external"], ids=["default", "native", "external"])
def test_cli_parser_and_command_forward_audio_mode(cli_harness, tmp_path, route, mode):
    h = cli_harness
    argv = [route, "--project", str(tmp_path), "--episode", str(EPISODE)]
    if mode is not None:
        argv.extend(["--audio-mode", mode])
    args = h.parser.parse_args(argv)

    assert args.audio_mode == (mode or "native")
    assert args.func is getattr(h, route)
    assert args.func(args) == 17  # Preserve failures from the delegated command.
    expected = [sys.executable, str(SCRIPTS / "export_cutlist.py"),
                "--project", str(tmp_path), "--episode", str(EPISODE)]
    if route == "render":
        expected.append("--render")
    expected.extend(["--audio-mode", mode or "native"])
    h.command.assert_called_once_with(expected)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("route", ROUTES)
def test_cli_rejects_invalid_audio_mode_without_dispatch(cli_harness, tmp_path, route):
    with pytest.raises(SystemExit) as error:
        cli_harness.parser.parse_args([
            route, "--project", str(tmp_path), "--episode", str(EPISODE),
            "--audio-mode", "invalid",
        ])

    assert error.value.code == 2
    cli_harness.command.assert_not_called()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("route", ROUTES)
def test_cli_legacy_namespace_defaults_to_native(cli_harness, tmp_path, route):
    args = argparse.Namespace(project=str(tmp_path), episode=EPISODE)

    assert getattr(cli_harness, route)(args) == 17
    command = cli_harness.command.call_args.args[0]
    assert command[-2:] == ["--audio-mode", "native"]
    assert command.count("--audio-mode") == 1
    assert ("--render" in command) is (route == "render")
    assert list(tmp_path.iterdir()) == []
