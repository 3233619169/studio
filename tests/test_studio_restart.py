# -*- coding: utf-8 -*-
"""HTTP integration coverage for Studio restart and durable settings."""

import json
import os
import socket
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import studio_server
import pytest


def _request(url, method="GET", payload=None, timeout=2):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_restart_rebinds_server_and_preserves_settings():
    env_names = ("STUDIO_CONFIG_ROOT", "STUDIO_SKILL_ROOT")
    saved_env = {name: os.environ.get(name) for name in env_names}
    old_project = studio_server.StudioHandler.active_project_dir
    old_server = studio_server.StudioHandler.server_instance
    old_restart = studio_server.StudioHandler.restart_requested
    thread = None
    try:
        with tempfile.TemporaryDirectory(prefix="studio-restart-test-", dir=ROOT) as root:
            config_root = os.path.join(root, "user-config")
            os.environ["STUDIO_CONFIG_ROOT"] = config_root
            os.environ.pop("STUDIO_SKILL_ROOT", None)
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]

            thread = threading.Thread(
                target=studio_server.start_studio_server,
                args=(root, port),
                kwargs={"restart_python": False},
                daemon=True,
            )
            thread.start()
            deadline = time.time() + 10
            while studio_server.StudioHandler.server_instance is None and time.time() < deadline:
                time.sleep(0.05)
            assert studio_server.StudioHandler.server_instance is not None, "server did not start"
            base = "http://127.0.0.1:%d" % port

            saved = _request(base + "/api/config/save-settings", "POST", {
                "project": root,
                "api_key": "sk-restart-test",
                "api_base": "https://api.example.test/v1",
                "image_resolution": "2k",
            })
            assert saved["ok"], saved

            restart = _request(base + "/api/system/restart", "POST", {})
            assert restart.get("restarting") is True, restart

            deadline = time.time() + 15
            settings = None
            while time.time() < deadline:
                try:
                    health = _request(base + "/api/system/health")
                    if health.get("ok") and not health.get("restarting"):
                        query = urllib.parse.urlencode({"project": root})
                        settings = _request(base + "/api/config/get-settings?" + query)
                        break
                except (urllib.error.URLError, TimeoutError, ConnectionError):
                    pass
                time.sleep(0.1)

            assert settings is not None, "server did not recover after restart"
            config = settings["config"]
            assert config["api_base"] == "https://api.example.test/v1", config
            assert config["image_resolution"] == "2k", config
            assert config["has_api_key"] is True, "saved API key was lost after restart"
            assert "api_key" not in config, "API key must remain masked"
    finally:
        running_server = studio_server.StudioHandler.server_instance
        if running_server is not None:
            running_server.shutdown()
        if thread is not None:
            thread.join(timeout=5)
        studio_server.StudioHandler.server_instance = old_server
        studio_server.StudioHandler.active_project_dir = old_project
        studio_server.StudioHandler.restart_requested = old_restart
        for name, value in saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def test_restart_reloads_python_and_preserves_active_project():
    with tempfile.TemporaryDirectory(prefix="studio-process-restart-", dir=ROOT) as root:
        active = os.path.join(root, "active project")
        os.makedirs(active)
        env = dict(os.environ, STUDIO_CONFIG_ROOT=os.path.join(root, "config"))
        env.pop("STUDIO_SKILL_ROOT", None)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        base = "http://127.0.0.1:%d" % port
        process = None
        latest_pid = None
        with open(os.path.join(root, "server.log"), "w+", encoding="utf-8") as log:
            try:
                process = subprocess.Popen(
                    [sys.executable, "-u", os.path.join(ROOT, "scripts", "studio_server.py"),
                     "--project", root, "--port", str(port)],
                    cwd=ROOT, env=env, stdout=log, stderr=log,
                )

                def wait_for_health(previous_instance=None):
                    deadline = time.monotonic() + 20
                    while time.monotonic() < deadline:
                        try:
                            health = _request(base + "/api/system/health")
                            if health.get("ok") and not health.get("restarting") and health.get("instance_id") != previous_instance:
                                return health
                        except (urllib.error.URLError, TimeoutError, ConnectionError):
                            pass
                        time.sleep(0.1)
                    log.flush()
                    log.seek(0)
                    raise AssertionError("Python server did not recover: " + log.read())

                initial = wait_for_health()
                latest_pid = initial["pid"]
                switched = _request(base + "/api/dramas/switch", "POST", {"path": active})
                assert switched["ok"], switched
                saved = _request(base + "/api/config/save-settings", "POST", {
                    "project": active, "api_key": "sk-process-restart-test",
                    "api_base": "https://api.example.test/v1", "image_resolution": "2k",
                })
                assert saved["ok"], saved
                restart = _request(base + "/api/system/restart", "POST", {})
                assert restart["instance_id"] == initial["instance_id"], restart
                recovered = wait_for_health(initial["instance_id"])
                latest_pid = recovered["pid"]
                assert recovered["instance_id"] != initial["instance_id"], recovered
                projects = _request(base + "/api/dramas/list")
                assert os.path.normcase(projects["active_path"]) == os.path.normcase(active), projects
                query = urllib.parse.urlencode({"project": active})
                settings = _request(base + "/api/config/get-settings?" + query)["config"]
                assert settings["api_base"] == "https://api.example.test/v1", settings
                assert settings["has_api_key"] is True and "api_key" not in settings, settings
            finally:
                if latest_pid and (process is None or latest_pid != process.pid):
                    try:
                        os.kill(latest_pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                if process is not None:
                    if process.poll() is None:
                        process.terminate()
                    process.wait(timeout=5)
                # Windows releases the inherited log handle after child teardown.
                time.sleep(0.2)


if __name__ == "__main__":
    test_restart_rebinds_server_and_preserves_settings()
    test_restart_reloads_python_and_preserves_active_project()
    print("test_studio_restart passed")
