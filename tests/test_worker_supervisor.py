# -*- coding: utf-8 -*-
"""Worker 监督器的行为锁（纯内存步进，不启真实子进程）。

覆盖：
- 状态文件口径（原子写、状态机合法性、时间回退）
- 三级停机阶梯（标记 → 排空 → terminate → kill）
- 事件驱动补位（clean 立即 / crash 指数退避 / start-timeout 退避）
- 外部 worker 语义（不双开、消失即跳过排空、卡死走第三级）
- 僵尸心跳剔除、单实例锁、探活端口、lifespan 装配
"""

from __future__ import annotations

import asyncio
import json
import socket
import time

import pytest

from server import worker_supervisor as ws


class Clock:
    """可拨动的单调时钟（只替换 manager 命名空间里的时间源，不动全局 time 模块）。"""

    def __init__(self) -> None:
        self.now = 1000.0

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeTime:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock

    def monotonic(self) -> float:
        return self.clock.now

    def time(self) -> float:
        return self.clock.now

    def strftime(self, fmt: str) -> str:
        return time.strftime(fmt)

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


class FakeProc:
    def __init__(self, pid: int = 4242) -> None:
        self.pid = pid
        self.exit_code = None
        self.terminated = 0
        self.killed = 0

    def poll(self):
        return self.exit_code

    def terminate(self) -> None:
        self.terminated += 1

    def kill(self) -> None:
        self.killed += 1


@pytest.fixture
def env(tmp_path, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(ws, "_runtime_dir", lambda: tmp_path)
    monkeypatch.setattr(ws, "time", FakeTime(clock))
    monkeypatch.setenv("STUDIO_SUPERVISOR_PORT", "16621")
    monkeypatch.setattr(ws, "HEARTBEAT_PROBE_INTERVAL_SECONDS", 0.0)
    online: list[dict] = []
    monkeypatch.setattr(ws, "workers_online", lambda: list(online))
    monkeypatch.setattr(ws, "auto_spawn_enabled", lambda: True)
    return {"online": online, "clock": clock, "tmp": tmp_path, "spawned": []}


def make_supervisor(env, **kwargs):
    spawned: list[str] = []

    def spawn(worker_id):
        spawned.append(worker_id)
        return FakeProc(pid=5000 + len(spawned))

    sup = ws.WorkerSupervisor(
        poll_interval=0.01,
        drain_seconds=kwargs.pop("drain_seconds", 10.0),
        force_kill_wait=kwargs.pop("force_kill_wait", 3.0),
        spawn_func=spawn,
        **kwargs,
    )
    env["spawned"] = spawned
    return sup


def heartbeat(worker_id: str, *, hostname: str = None, pid: int = 0, age: float = 0.0):
    return {
        "worker_id": worker_id,
        "hostname": socket.gethostname() if hostname is None else hostname,
        "pid": pid,
        "last_seen_at": 1000.0 - age,
        "active_count": 0,
    }


# --------------------------------------------------------------------------
# 状态文件
# --------------------------------------------------------------------------


def test_status_file_is_atomic_and_readable(env):
    sup = make_supervisor(env)
    sup._set_state("starting", "spawn")
    payload = ws.read_status()
    assert payload is not None
    assert payload["state"] == "starting"
    assert payload["last_reason"] == "spawn"
    assert payload["supervisor_port"] == ws.supervisor_port()
    assert not (env["tmp"] / "supervisor.status.json.tmp").exists()


def test_set_state_rejects_unknown_state(env):
    sup = make_supervisor(env)
    with pytest.raises(ValueError):
        sup._set_state("bogus")


def test_status_since_moves_only_on_transition(env):
    sup = make_supervisor(env)
    sup._set_state("starting")
    first = sup.since
    sup._set_state("starting")
    assert sup.since == first
    sup._set_state("running")
    assert sup.since >= first


def test_effective_state_prefers_fresh_status_file(env):
    sup = make_supervisor(env)
    sup._set_state("stopping")
    rows = [heartbeat("manual-worker")]
    assert ws.effective_worker_state(rows)["state"] == "stopping"


def test_effective_state_falls_back_to_heartbeat_when_snapshot_stale(env, monkeypatch):
    sup = make_supervisor(env)
    sup._set_state("running")
    env["clock"].advance(60)
    monkeypatch.setattr(ws, "supervisor_online", lambda timeout=0.2: False)
    rows = [heartbeat("manual-worker")]
    assert ws.effective_worker_state(rows)["state"] == "external"


def test_effective_state_stopped_without_status_or_heartbeat(env, monkeypatch):
    monkeypatch.setattr(ws, "supervisor_online", lambda timeout=0.2: False)
    assert ws.effective_worker_state([])["state"] == "stopped"


# --------------------------------------------------------------------------
# 探针
# --------------------------------------------------------------------------


def test_pid_alive_self():
    import os

    assert ws._pid_alive(os.getpid()) is True


def test_pid_alive_rejects_nonpositive():
    assert ws._pid_alive(0) is False
    assert ws._pid_alive(-1) is False


# --------------------------------------------------------------------------
# READY 语义与启动
# --------------------------------------------------------------------------


def test_spawn_sets_starting_not_running(env):
    sup = make_supervisor(env)
    assert sup.start() is True
    assert sup.state == "starting"
    assert sup.child is not None
    assert sup.managed is True


def test_first_heartbeat_marks_running(env):
    sup = make_supervisor(env)
    sup.start()
    env["online"].append(heartbeat(sup.worker_id))
    sup.tick()
    assert sup.state == "running"


def test_start_timeout_triggers_graceful_stop(env):
    sup = make_supervisor(env)
    sup.start()
    env["clock"].advance(ws.START_TIMEOUT_SECONDS + 1)
    sup.tick()
    assert sup.state == "stopping"
    assert ws.worker_restart_requested(sup.worker_id)


def test_start_cooldown_blocks_immediate_second_spawn(env):
    sup = make_supervisor(env)
    sup.start()
    sup.child = None
    sup._next_spawn_monotonic = env["clock"].now + 5
    assert sup.start() is False


def test_spawn_error_sets_failed_and_backs_off(env):
    sup = make_supervisor(env)

    def boom(_worker_id):
        raise OSError("no python")

    sup.spawn_func = boom
    assert sup.start() is False
    assert sup.state == "failed"
    assert sup.last_reason == "spawn-error"
    assert sup._next_spawn_monotonic > env["clock"].now


# --------------------------------------------------------------------------
# 三级停机阶梯
# --------------------------------------------------------------------------


def test_drain_timeout_terminates_then_kills(env):
    sup = make_supervisor(env, drain_seconds=10.0, force_kill_wait=3.0)
    sup.start()
    env["online"].append(heartbeat(sup.worker_id))
    sup.tick()
    assert sup.state == "running"

    sup._begin_stop("test")
    env["clock"].advance(10.5)
    sup.tick()
    assert sup.child.terminated == 1
    assert sup.child.killed == 0

    env["clock"].advance(3.5)
    sup.tick()
    assert sup.child.killed == 1


def test_clean_exit_respawns_immediately(env):
    sup = make_supervisor(env, drain_seconds=10.0)
    sup.start()
    sup.child.exit_code = 0
    env["clock"].advance(0.3)
    sup.tick()   # 发现退出 → 记状态
    sup.tick()   # 事件驱动补位
    assert sup.restarts == 1
    assert sup.state == "starting"
    assert len(env["spawned"]) == 2


def test_crash_exit_applies_exponential_backoff(env):
    sup = make_supervisor(env)
    sup.start()
    sup.child.exit_code = 1
    sup.tick()
    assert sup.state == "failed"
    assert sup.restarts == 1
    # 第一次崩溃退避 1s：时钟不动时不能立刻补位
    assert sup.start() is False
    env["clock"].advance(1.1)
    assert sup.start() is True

    sup.child.exit_code = 1
    sup.tick()
    assert sup._next_spawn_monotonic - env["clock"].now >= 2.0


def test_shutdown_does_not_respawn(env):
    sup = make_supervisor(env)
    sup.start()
    sup.shutdown = True
    sup.child.exit_code = 0
    sup._handle_exit(0)
    assert sup.state == "stopped"
    assert len(env["spawned"]) == 1


# --------------------------------------------------------------------------
# 命令与标记
# --------------------------------------------------------------------------


def test_restart_command_is_consumed_once(env):
    sup = make_supervisor(env)
    sup.start()
    env["online"].append(heartbeat(sup.worker_id))
    sup.tick()

    ws.request_restart_command("api")
    assert (env["tmp"] / "worker-restart.command").exists()
    sup.tick()
    assert not (env["tmp"] / "worker-restart.command").exists()
    assert sup.state == "stopping"
    assert ws.worker_restart_requested(sup.worker_id)


def test_restart_marker_roundtrip(env):
    ws.request_worker_restart(["w-1", "w-2"])
    assert ws.worker_restart_requested("w-1") is True
    assert ws.worker_restart_requested("w-9") is False
    ws.clear_worker_restart_request()
    assert ws.worker_restart_requested("w-1") is False


def test_marker_json_shape(env):
    path = ws.request_worker_restart(["w-1"])
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload == {"worker_ids": ["w-1"]}


# --------------------------------------------------------------------------
# 外部 worker 语义
# --------------------------------------------------------------------------


def test_external_worker_blocks_spawn(env):
    sup = make_supervisor(env)
    env["online"].append(heartbeat("manual-worker"))
    assert sup.start() is False
    assert sup.state == "external"
    assert sup.managed is False


def test_external_gone_skips_drain_window(env):
    """外部 worker 已经不在了，就别把 10s 排空窗口空耗完。"""
    sup = make_supervisor(env, drain_seconds=10.0)
    env["online"].append(heartbeat("manual-worker"))
    ws.request_restart_command("api")
    sup.tick()
    assert sup.state == "stopping"

    env["online"].clear()
    env["clock"].advance(0.25)
    sup.tick()  # 不应等满 10s
    assert len(env["spawned"]) == 1
    assert not (env["tmp"] / "worker-restart.request").exists()


def test_external_stuck_is_hard_killed_after_drain(env, monkeypatch):
    sup = make_supervisor(env, drain_seconds=10.0)
    killed = []
    monkeypatch.setattr(ws, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(ws.WorkerSupervisor, "_hard_kill", lambda self, pid: killed.append(pid))
    env["online"].append(heartbeat("manual-worker", pid=9911))

    ws.request_restart_command("api")
    sup.tick()
    assert sup.state == "stopping"
    env["clock"].advance(10.5)
    sup.tick()
    assert killed == [9911]
    assert not (env["tmp"] / "worker-restart.request").exists()


def test_remote_worker_is_never_killed(env, monkeypatch):
    sup = make_supervisor(env, drain_seconds=10.0)
    killed = []
    monkeypatch.setattr(ws, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(ws.WorkerSupervisor, "_hard_kill", lambda self, pid: killed.append(pid))
    env["online"].append(heartbeat("remote-worker", hostname="another-box", pid=9911))

    ws.request_restart_command("api")
    sup.tick()
    env["clock"].advance(10.5)
    sup.tick()
    assert killed == []


def test_zombie_heartbeat_is_filtered(env, monkeypatch):
    """心跳 15s 窗口里的死 pid 不能算「在线」，否则补位被拖 15s。"""
    sup = make_supervisor(env)
    monkeypatch.setattr(ws, "_pid_alive", lambda pid: False)
    sup._online = [heartbeat("dead-worker", pid=31337)]
    assert sup._online_snapshot() == []


# --------------------------------------------------------------------------
# 单实例锁、探活、lifespan
# --------------------------------------------------------------------------


def test_instance_lock_is_single(env):
    first = make_supervisor(env)
    second = make_supervisor(env)
    assert first.acquire_instance_lock() is True
    assert second.acquire_instance_lock() is False
    assert ws.supervisor_online() is True
    first._lock_socket.close()
    first._lock_socket = None


def test_accept_probe_closes_connection(env):
    sup = make_supervisor(env)
    assert sup.acquire_instance_lock() is True
    with socket.create_connection(("127.0.0.1", ws.supervisor_port()), timeout=0.2):
        sup._accept_probe()  # 不阻塞、不抛
    sup._lock_socket.close()


def test_ensure_supervisor_process_respects_disable_flag(env, monkeypatch):
    monkeypatch.setenv("STUDIO_DISABLE_WORKER_SUPERVISION", "1")
    assert ws.ensure_supervisor_process() is None


def test_lifespan_guard_calls_ensure(env, monkeypatch):
    calls = []
    monkeypatch.setattr(ws, "ensure_supervisor_process", lambda: calls.append(1))

    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(ws.run_lifespan_guard(stop, interval=0.01))
        await asyncio.sleep(0.03)
        stop.set()
        await asyncio.wait_for(task, timeout=1.0)

    asyncio.run(run())
    assert len(calls) >= 2
