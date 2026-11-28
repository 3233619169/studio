# -*- coding: utf-8 -*-
"""Worker 自愈监督器（server/worker_supervisor.py）的行为锁。

覆盖：开关闸门、心跳在线跳过、离线拉起 + 冷却防双开、日志滚动、
自愈循环的周期检查与立即收敛、API lifespan 装配。
"""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from server import worker_supervisor
from server.app import create_app


@pytest.fixture(autouse=True)
def _reset_spawn_state(monkeypatch):
    monkeypatch.setattr(worker_supervisor, "_last_spawn_monotonic", 0.0)


def _fail_spawn():
    raise AssertionError("spawn_worker 不应被调用")


def test_disabled_skips_even_the_heartbeat_probe(monkeypatch):
    monkeypatch.setattr(worker_supervisor, "auto_spawn_enabled", lambda: False)
    probes = []
    monkeypatch.setattr(worker_supervisor, "workers_online", lambda: probes.append(1) or [])
    monkeypatch.setattr(worker_supervisor, "spawn_worker", _fail_spawn)
    assert worker_supervisor.maybe_spawn_worker() is None
    assert probes == []  # 关闭时不做任何动作，连心跳查询都不该发生


def test_worker_online_never_spawns(monkeypatch):
    monkeypatch.setattr(worker_supervisor, "auto_spawn_enabled", lambda: True)
    monkeypatch.setattr(worker_supervisor, "workers_online", lambda: [{"worker_id": "w1"}])
    monkeypatch.setattr(worker_supervisor, "spawn_worker", _fail_spawn)
    assert worker_supervisor.maybe_spawn_worker() is None


def test_offline_spawns_then_cooldown_blocks_second(monkeypatch):
    monkeypatch.setattr(worker_supervisor, "auto_spawn_enabled", lambda: True)
    monkeypatch.setattr(worker_supervisor, "workers_online", lambda: [])
    spawned = []

    def fake_spawn() -> int:
        spawned.append(1000 + len(spawned))
        return spawned[-1]

    monkeypatch.setattr(worker_supervisor, "spawn_worker", fake_spawn)

    assert worker_supervisor.maybe_spawn_worker() == 1000
    assert spawned == [1000]

    # 冷却期内即使心跳仍缺失也不重复拉起（防 dev reload 重叠双开）。
    assert worker_supervisor.maybe_spawn_worker() is None
    assert spawned == [1000]

    # 冷却期过后恢复自愈。
    monkeypatch.setattr(
        worker_supervisor,
        "_last_spawn_monotonic",
        time.monotonic() - worker_supervisor.SPAWN_COOLDOWN_SEC - 1,
    )
    assert worker_supervisor.maybe_spawn_worker() == 1001
    assert spawned == [1000, 1001]


def test_log_rotation_moves_oversized_log_only(tmp_path):
    log = tmp_path / "worker.log"
    log.write_bytes(b"x" * (worker_supervisor.LOG_ROTATE_BYTES + 1))
    worker_supervisor._rotate_log_if_large(log)
    assert not log.exists()
    rotated = tmp_path / "worker.log.1"
    assert rotated.stat().st_size == worker_supervisor.LOG_ROTATE_BYTES + 1

    log.write_bytes(b"ok")
    worker_supervisor._rotate_log_if_large(log)
    assert log.read_bytes() == b"ok"  # 小文件不滚动
    assert rotated.stat().st_size == worker_supervisor.LOG_ROTATE_BYTES + 1


async def test_supervisor_loop_checks_periodically_and_stops_promptly(monkeypatch):
    monkeypatch.setattr(worker_supervisor, "FIRST_CHECK_DELAY_SEC", 0.05)
    monkeypatch.setattr(worker_supervisor, "CHECK_INTERVAL_SEC", 0.05)
    calls = []
    monkeypatch.setattr(worker_supervisor, "maybe_spawn_worker", lambda: calls.append(1))

    stop = asyncio.Event()
    task = asyncio.create_task(worker_supervisor.run_supervisor_loop(stop))
    await asyncio.sleep(0.3)
    assert len(calls) >= 2  # 周期性检查确实在跑

    started = time.monotonic()
    stop.set()
    await asyncio.wait_for(task, timeout=2.0)
    assert time.monotonic() - started < 0.5  # stop 置位后立即收敛，不拖慢 API 关闭

    calls.clear()
    await asyncio.sleep(0.1)
    assert calls == []  # 退出后不再检查


def test_app_lifespan_runs_supervisor_loop(monkeypatch):
    monkeypatch.setattr(worker_supervisor, "FIRST_CHECK_DELAY_SEC", 0.02)
    monkeypatch.setattr(worker_supervisor, "CHECK_INTERVAL_SEC", 0.05)
    calls = []
    monkeypatch.setattr(worker_supervisor, "maybe_spawn_worker", lambda: calls.append(1))

    with TestClient(create_app()):
        time.sleep(0.15)
        assert calls  # lifespan 装配后循环在跑
    after_exit = len(calls)
    time.sleep(0.1)
    assert len(calls) == after_exit  # 关闭 API 后循环停止


def test_worker_restart_marker_targets_only_requested_workers(tmp_path, monkeypatch):
    monkeypatch.setattr(worker_supervisor, "_runtime_dir", lambda: tmp_path)

    path = worker_supervisor.request_worker_restart(["worker-a"])

    assert path == tmp_path / "worker-restart.request"
    assert worker_supervisor.worker_restart_requested("worker-a") is True
    assert worker_supervisor.worker_restart_requested("worker-b") is False
