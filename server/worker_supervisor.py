# -*- coding: utf-8 -*-
"""server/worker_supervisor.py — Worker 生命周期监督器的运行时内核。

设计对标（2026 行业做法）：

- **监督者与被监督者分离**：supervisor 是独立 OS 进程（``python -m
  server.supervisor``），不寄生在 API 里。API 热重载/重启不会重置监督状态，
  也不会出现「重启窗口内没人看护 worker」。同一哲学见 systemd / supervisord /
  Rails Solid Queue 的 supervisor 进程。
- **三级停机**（Sidekiq TSTP+TERM、supervisord stopsignal+stopwaitsecs、
  K8s preStop+terminationGracePeriodSeconds 的同一阶梯）：
  1. 写 ``worker-restart.request``，worker 在 1 个轮询周期内停止领取新任务；
  2. 等 ``DRAIN_SECONDS`` 让 in-flight 任务跑完；
  3. 仍未退出才 terminate → ``FORCE_KILL_WAIT_SECONDS`` 后 kill。
  Windows 上 ``os.kill`` 除 CTRL_C/CTRL_BREAK 外一律是 TerminateProcess
  （CPython 文档明示），所以「直接 kill」只能出现在第三级。
- **事件驱动补位**：supervisor 自己持有子进程句柄，``Popen.poll()`` 一返回
  退出码就重建，不靠心跳超时去"发现"死亡；心跳只用作就绪（READY 语义）与
  冻结（hung）兜底。
- **状态面代替窗口**：``.studio/supervisor.status.json`` 是唯一真源，
  API 只读它，前端据此显示 starting / running / stopping。

运行时文件（都在 ``<workspace>/.studio/``）：

===============  ==========================================================
worker.log       子进程 stdout/stderr（滚动）
worker.pid       最近一次拉起记录（人工排查用）
worker-restart.request   worker 侧优雅停机标记（也兼容 Docker 标记重启）
worker-restart.command   API → supervisor 的重启命令（消费即删）
supervisor.status.json   状态机快照（原子替换写）
===============  ==========================================================
"""

from __future__ import annotations

import json
import logging
import os
import signal
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from server.core.db import workers_online
from server.settings import get_settings

logger = logging.getLogger(__name__)

# 停机阶梯：标记 → 排空窗口 → 强杀窗口。与 Sidekiq 默认 25s、
# supervisord 默认 10s 同量级；这里取 10s + 3s，可在 .env 覆盖。
DRAIN_SECONDS = float(os.environ.get("STUDIO_WORKER_DRAIN_SECONDS", "10"))
FORCE_KILL_WAIT_SECONDS = float(os.environ.get("STUDIO_WORKER_FORCE_KILL_SECONDS", "3"))

# 就绪判定：拉起后必须在这个窗口内写出第一跳心跳，否则视为启动失败。
START_TIMEOUT_SECONDS = float(os.environ.get("STUDIO_WORKER_START_TIMEOUT_SECONDS", "25"))
# 冻结判定：心跳窗口（workers_online 默认 15s）之上再留一倍余量。
STALE_HEARTBEAT_SECONDS = float(os.environ.get("STUDIO_WORKER_STALE_SECONDS", "30"))
# 崩溃退避（对标 systemd RestartSec + RestartSteps 的指数退避，1→2→5→10 封顶）。
CRASH_BACKOFF_SECONDS = (1.0, 2.0, 5.0, 10.0)

SUPERVISOR_POLL_SECONDS = 0.25
HEARTBEAT_PROBE_INTERVAL_SECONDS = 1.0
STATUS_TOUCH_INTERVAL_SECONDS = 5.0
API_SPAWN_COOLDOWN_SECONDS = 5.0
LOG_ROTATE_BYTES = 10 * 1024 * 1024

STATUS_STATES = (
    "starting",   # 子进程已拉起，等第一跳心跳（READY 前）
    "running",    # 已就绪，可接任务
    "stopping",   # 已请求停机，正在排空
    "stopped",    # 子进程已按预期退出，尚未重建
    "failed",     # 子进程异常退出（非 0）
    "external",   # 心跳显示有非本监督器托管的 worker（手动脚本 / 容器）
    "unknown",    # 状态文件缺失且无心跳
)

_last_api_spawn_monotonic = 0.0


# ---------------------------------------------------------------------------
# 路径与状态文件
# ---------------------------------------------------------------------------


def _runtime_dir() -> Path:
    return get_settings().root / ".studio"


def _status_path() -> Path:
    return _runtime_dir() / "supervisor.status.json"


def _command_path() -> Path:
    return _runtime_dir() / "worker-restart.command"


def _restart_request_path() -> Path:
    return _runtime_dir() / "worker-restart.request"


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    """整文件原子替换：读方永远看到完整 JSON，不会读到半截状态。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def read_status() -> Optional[Dict[str, Any]]:
    """读监督器状态快照；文件缺失/损坏返回 None（由调用方回退到心跳）。"""
    try:
        payload = json.loads(_status_path().read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(payload, dict) or payload.get("state") not in STATUS_STATES:
        return None
    return payload


def effective_worker_state(online: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """健康接口的唯一状态口径：监督器状态优先，其次在线心跳，最后 stopped。

    supervisor 进程若已消失且状态文件超过一个心跳窗口没更新，说明快照是
    陈旧真相，必须回退到心跳，避免"文件说 running、实际没人"。
    """
    online = workers_online() if online is None else online
    status = read_status()
    if status and (supervisor_online() or time.time() - float(status.get("updated_at") or 0) < 15.0):
        return {
            "state": status["state"],
            "since": status.get("since"),
            "restart_count": int(status.get("restarts") or 0),
            "managed": bool(status.get("managed")),
        }
    if online:
        return {"state": "external", "since": None, "restart_count": 0, "managed": False}
    return {"state": "stopped", "since": None, "restart_count": 0, "managed": False}


# ---------------------------------------------------------------------------
# 停机标记（worker 侧读取，Docker 部署也靠它做重启）
# ---------------------------------------------------------------------------


def request_worker_restart(worker_ids: List[str]) -> Path:
    path = _restart_request_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"worker_ids": worker_ids}, ensure_ascii=False), encoding="utf-8")
    return path


def worker_restart_requested(worker_id: str) -> bool:
    path = _restart_request_path()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False
    return worker_id in (payload.get("worker_ids") or [])


def clear_worker_restart_request() -> None:
    """停机流程收尾必须清标记：残留标记会让下一个复用同名 id 的 worker 秒退。"""
    try:
        _restart_request_path().unlink()
    except OSError:
        pass


def request_restart_command(reason: str = "api") -> Path:
    """API → supervisor 的重启命令（消费即删，天然幂等）。"""
    payload = {
        "action": "restart",
        "reason": reason,
        "requested_at": time.time(),
        "nonce": uuid.uuid4().hex,
    }
    path = _command_path()
    _atomic_write_json(path, payload)
    return path


def _consume_restart_command() -> Optional[Dict[str, Any]]:
    path = _command_path()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    finally:
        try:
            path.unlink()
        except OSError:
            pass
    return payload if isinstance(payload, dict) else None


# ---------------------------------------------------------------------------
# 进程拉起
# ---------------------------------------------------------------------------


def auto_spawn_enabled() -> bool:
    return get_settings().auto_spawn_worker


def supervisor_port() -> int:
    try:
        return int(os.environ.get("STUDIO_SUPERVISOR_PORT", "1662"))
    except ValueError:
        return 1662


def supervisor_online(timeout: float = 0.2) -> bool:
    """单实例锁同时是探活端口：能 connect 就说明监督器进程活着。"""
    try:
        with socket.create_connection(("127.0.0.1", supervisor_port()), timeout=timeout):
            return True
    except OSError:
        return False


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _rotate_log_if_large(log_path: Path) -> None:
    if log_path.is_file() and log_path.stat().st_size > LOG_ROTATE_BYTES:
        log_path.replace(log_path.with_suffix(log_path.suffix + ".1"))


def spawn_worker(worker_id: Optional[str] = None) -> subprocess.Popen:
    """拉起一个脱离监督器进程树的 server.worker。

    ``CREATE_NEW_PROCESS_GROUP`` 让 worker 拥有独立进程组（CTRL_BREAK 的
    前置条件，也是将来接控制台事件的钩子点）；``CREATE_NO_WINDOW`` 保证不起
    可见控制台——可见性交给状态面，而不是一个会被杀掉的窗口。
    """
    log_path = _runtime_dir() / "worker.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    _rotate_log_if_large(log_path)
    log_handle = open(log_path, "ab")
    worker_id = worker_id or f"{socket.gethostname()}-sup-{uuid.uuid4().hex[:6]}"
    try:
        kwargs: Dict[str, Any] = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = (
                subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
            )
        else:
            kwargs["start_new_session"] = True
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        proc = subprocess.Popen(
            [sys.executable, "-m", "server.worker", "--poll", "1.0", "--worker-id", worker_id],
            cwd=str(_repo_root()),
            env=env,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            **kwargs,
        )
    finally:
        log_handle.close()

    (_runtime_dir() / "worker.pid").write_text(
        f"pid={proc.pid}\nworker_id={worker_id}\nspawned_at={time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"parent=supervisor\nsupervisor_pid={os.getpid()}\n",
        encoding="utf-8",
    )
    return proc


def ensure_supervisor_process() -> Optional[int]:
    """API 侧保证「监督器存在」而不是「自己当监督器」。

    幂等：已经在监听端口就什么都不做；单实例锁保证并发的多个 API 子进程
    不会拉起第二个 supervisor。测试与外部监督平台（compose / systemd）用
    ``STUDIO_DISABLE_WORKER_SUPERVISION=1`` 关掉进程拉起。
    """
    global _last_api_spawn_monotonic
    if not auto_spawn_enabled():
        return None
    if os.environ.get("STUDIO_DISABLE_WORKER_SUPERVISION") == "1":
        return None
    if os.environ.get("PYTEST_CURRENT_TEST"):
        # 测试进程不允许逃逸真实子进程：TestClient 也会跑 lifespan。
        return None
    if supervisor_online():
        return None
    now = time.monotonic()
    if _last_api_spawn_monotonic and now - _last_api_spawn_monotonic < API_SPAWN_COOLDOWN_SECONDS:
        return None

    log_path = _runtime_dir() / "supervisor.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    _rotate_log_if_large(log_path)
    log_handle = open(log_path, "ab")
    try:
        kwargs: Dict[str, Any] = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        else:
            kwargs["start_new_session"] = True
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        proc = subprocess.Popen(
            [sys.executable, "-m", "server.supervisor"],
            cwd=str(_repo_root()),
            env=env,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            **kwargs,
        )
    finally:
        log_handle.close()
    _last_api_spawn_monotonic = now
    logger.info("supervisor not listening; spawned server.supervisor pid=%s", proc.pid)
    return proc.pid


def _pid_alive(pid: int) -> bool:
    """本机进程存活探针（只查存在性，绝不发信号）。

    不能用 ``os.kill(pid, 0)``：Windows 上除 CTRL_C/CTRL_BREAK 之外的任何
    sig（包括 0）都会被翻译成 TerminateProcess —— 探活会变成杀人。
    """
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


async def run_lifespan_guard(stop: "asyncio.Event", interval: float = 5.0) -> None:
    """API lifespan 内的「监督器保活」任务（不是监督器本体）。

    只做一件事：发现监督器进程不在了就补一个。worker 的启停判断全部在
    ``server.supervisor`` 进程里，因此 API 热重载不会打断看护，也不会因为
    一个 20s 首次检查延迟把重启拖成分钟级。
    """
    import asyncio

    while not stop.is_set():
        try:
            ensure_supervisor_process()
        except Exception as exc:  # noqa: BLE001
            logger.warning("supervisor ensure failed: %s", exc)
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
            break
        except asyncio.TimeoutError:
            pass


# ---------------------------------------------------------------------------
# 监督器进程本体
# ---------------------------------------------------------------------------


class WorkerSupervisor:
    """单 worker 的事件驱动监督器。

    ``tick()`` 是纯步进（测试可直接调用，不启线程）；``run()`` 加锁、装信号、
    循环调用 ``tick()``。
    """

    def __init__(
        self,
        *,
        poll_interval: float = SUPERVISOR_POLL_SECONDS,
        drain_seconds: float = DRAIN_SECONDS,
        force_kill_wait: float = FORCE_KILL_WAIT_SECONDS,
        spawn_func=None,
    ) -> None:
        self.poll_interval = poll_interval
        self.drain_seconds = drain_seconds
        self.force_kill_wait = force_kill_wait
        # 延迟解析：测试与替换实现都改得到，默认仍指向模块内的 spawn_worker。
        self.spawn_func = spawn_func or spawn_worker

        self.child: Optional[subprocess.Popen] = None
        self.worker_id = ""
        self.state = "stopped"
        self.since = time.time()
        self.started_at: Optional[float] = None
        self.restarts = 0
        self.last_exit_code: Optional[int] = None
        self.last_reason = ""
        self.managed = True

        self._ready = False
        self._stop_deadline: Optional[float] = None
        self._force_deadline: Optional[float] = None
        self._terminated = False
        self._backoff_index = 0
        self._next_spawn_monotonic = 0.0
        self._last_exit_monotonic: Optional[float] = None

        self._heartbeat_probed_at = 0.0
        self._online: List[Dict[str, Any]] = []
        self._status_written_at = 0.0

        self._lock_socket: Optional[socket.socket] = None
        self.shutdown = False

    # ---- 锁与状态 ------------------------------------------------------

    def acquire_instance_lock(self) -> bool:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setblocking(False)
        try:
            sock.bind(("127.0.0.1", supervisor_port()))
            sock.listen(64)
        except OSError:
            sock.close()
            return False
        self._lock_socket = sock
        return True

    def _accept_probe(self) -> None:
        """把探活连接消费掉，避免 backlog 被填满。"""
        if not self._lock_socket:
            return
        try:
            conn, _ = self._lock_socket.accept()
        except (BlockingIOError, OSError):
            return
        try:
            conn.close()
        except OSError:
            pass

    def _online_snapshot(self) -> List[Dict[str, Any]]:
        now = time.monotonic()
        if now - self._heartbeat_probed_at < HEARTBEAT_PROBE_INTERVAL_SECONDS:
            return self._online
        self._heartbeat_probed_at = now
        try:
            rows = workers_online()
        except Exception as exc:  # noqa: BLE001
            logger.warning("worker heartbeat probe failed: %s", exc)
            rows = []
        # 心跳有 15s 窗口：刚退出（或被强杀）的 worker 会在这里"诈尸"。本机
        # pid 已不存在的行直接剔除，补位不再被死心跳拖 15s。
        local = socket.gethostname()
        self._online = [
            row for row in rows
            if not (row.get("hostname") == local and int(row.get("pid") or 0) > 0
                    and not _pid_alive(int(row.get("pid") or 0)))
        ]
        return self._online

    def _heartbeat_for(self, worker_id: str) -> Optional[Dict[str, Any]]:
        for row in self._online_snapshot():
            if row.get("worker_id") == worker_id:
                return row
        return None

    def snapshot(self) -> Dict[str, Any]:
        return {
            "state": self.state,
            "worker_id": self.worker_id,
            "pid": self.child.pid if self.child is not None else None,
            "managed": self.managed,
            "since": self.since,
            "started_at": self.started_at,
            "restarts": self.restarts,
            "last_exit_code": self.last_exit_code,
            "last_reason": self.last_reason,
            "supervisor_pid": os.getpid(),
            "supervisor_port": supervisor_port(),
            "updated_at": time.time(),
        }

    def _set_state(self, state: str, reason: str = "") -> None:
        if state not in STATUS_STATES:
            raise ValueError("unknown supervisor state: %s" % state)
        if state != self.state:
            self.state = state
            self.since = time.time()
        if reason:
            self.last_reason = reason
        self._write_status(force=True)

    def _write_status(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._status_written_at < STATUS_TOUCH_INTERVAL_SECONDS:
            return
        self._status_written_at = now
        try:
            _atomic_write_json(_status_path(), self.snapshot())
        except OSError as exc:  # 状态写不进去不能拖垮监督器
            logger.warning("supervisor status write failed: %s", exc)

    # ---- 生命周期 ------------------------------------------------------

    def _begin_stop(self, reason: str, drain_seconds: Optional[float] = None) -> None:
        """第一级：写标记让 worker 自己停领新任务并排空；不杀进程。"""
        drain = self.drain_seconds if drain_seconds is None else drain_seconds
        targets = [self.worker_id] if self.worker_id else [
            row["worker_id"] for row in self._online_snapshot()
        ]
        if not targets:
            return
        request_worker_restart(targets)
        self._stop_deadline = time.monotonic() + drain
        self._force_deadline = None
        self._terminated = False
        self._set_state("stopping", reason)

    def _escalate_stop(self) -> None:
        """第二/三级：排空窗口结束后 terminate，force 窗口结束后 kill。"""
        now = time.monotonic()
        if self.child is None or self.child.poll() is not None:
            return
        if self._stop_deadline is not None and not self._terminated and now >= self._stop_deadline:
            logger.warning(
                "worker %s did not exit within %.1fs of drain window; terminating",
                self.worker_id, self.drain_seconds,
            )
            self._terminated = True
            self._force_deadline = now + self.force_kill_wait
            try:
                self.child.terminate()
            except OSError:
                pass
            return
        if self._terminated and self._force_deadline is not None and now >= self._force_deadline:
            logger.warning("worker %s still alive; force kill", self.worker_id)
            self._force_deadline = None
            try:
                self.child.kill()
            except OSError:
                pass

    def _handle_exit(self, code: Optional[int]) -> None:
        clean = code in (0, None)
        self.last_exit_code = code
        self.child = None
        clear_worker_restart_request()
        self._stop_deadline = None
        self._force_deadline = None
        self._terminated = False
        self._ready = False
        self._last_exit_monotonic = time.monotonic()

        if self.shutdown:
            self._set_state("stopped", "supervisor-shutdown")
            return

        self.restarts += 1
        reason = self.last_reason or ("exit" if clean else "crash")
        # 正常停机（命令/标记/监督器退出）立刻补位；「拉起后 25s 没心跳」
        # 属于启动失败，必须走退避，否则会以 START_TIMEOUT 为周期空转。
        if clean and reason != "start-timeout":
            self._backoff_index = 0
            self._next_spawn_monotonic = time.monotonic()  # 事件驱动：立即补位
            logger.info("worker %s exited cleanly (%s); respawning immediately", self.worker_id, reason)
        else:
            delay = CRASH_BACKOFF_SECONDS[min(self._backoff_index, len(CRASH_BACKOFF_SECONDS) - 1)]
            self._backoff_index += 1
            self._next_spawn_monotonic = time.monotonic() + delay
            logger.error("worker %s exited (code=%s, %s); respawn in %.0fs", self.worker_id, code, reason, delay)
        self._set_state("stopped" if clean else "failed", reason)

    def _hard_kill(self, pid: int) -> None:
        """第三级兜底：排空窗口结束后仍然活着的**非托管**进程。

        Windows 上 ``os.kill`` 除 CTRL_C/CTRL_BREAK 外一律 TerminateProcess；
        外部 worker（start_worker.ps1 / 容器）不共享本监督器的控制台，发不了
        CTRL_BREAK，所以这里就是硬杀。它只在排空窗口之后执行，且绝不碰自己。
        """
        if pid <= 0 or pid == os.getpid():
            return
        try:
            os.kill(pid, signal.SIGTERM)
            logger.warning("external worker pid=%s ignored drain window; hard kill", pid)
        except ProcessLookupError:
            pass
        except OSError as exc:
            logger.warning("external worker pid=%s hard kill failed: %s", pid, exc)

    def _terminate_external_workers(self) -> None:
        local = socket.gethostname()
        for row in self._online_snapshot():
            if row.get("hostname") != local:
                continue  # 远端 worker 只能靠它自己的编排器，跨机不代杀
            self._hard_kill(int(row.get("pid") or 0))

    def start(self) -> bool:
        """没有托管子进程且允许自愈时拉起；返回是否新起了进程。"""
        if self.child is not None and self.child.poll() is None:
            return False
        if self.shutdown or not auto_spawn_enabled():
            return False
        if time.monotonic() < self._next_spawn_monotonic:
            return False
        if self._online_snapshot():
            # 有手动脚本/容器里的 worker 在跑：只观察，不双开（同旧版语义）。
            self.managed = False
            # 正在排空外部 worker 时保持 stopping，别把状态面盖回 external。
            if self._stop_deadline is None and self.state != "external":
                self._set_state("external", "heartbeat-present")
            self._write_status()
            return False

        # 走到这里说明已经没有在线 worker：清掉残留标记，再补位。
        clear_worker_restart_request()
        self._stop_deadline = None

        worker_id = f"{socket.gethostname()}-sup-{uuid.uuid4().hex[:6]}"
        self.worker_id = worker_id
        self.managed = True
        try:
            proc = self.spawn_func(worker_id)
        except Exception as exc:  # noqa: BLE001
            self.last_reason = "spawn-error"
            delay = CRASH_BACKOFF_SECONDS[min(self._backoff_index, len(CRASH_BACKOFF_SECONDS) - 1)]
            self._backoff_index += 1
            self._next_spawn_monotonic = time.monotonic() + delay
            self._set_state("failed", "spawn-error")
            logger.error("spawn worker failed: %s", exc)
            return False
        self.child = proc
        self.started_at = time.time()
        self._ready = False
        self._stop_deadline = None
        self._force_deadline = None
        self._terminated = False
        self._set_state("starting", "spawn")
        logger.info("spawned worker %s pid=%s (log: .studio/worker.log)", worker_id, proc.pid)
        return True

    def tick(self) -> None:
        """一个步进：探活连接 → 命令 → 子进程状态 → 就绪/冻结判定。"""
        if self.shutdown:
            return
        self._accept_probe()
        self._online_snapshot()

        command = _consume_restart_command()
        if command is not None:
            logger.info("restart command received (reason=%s)", command.get("reason"))
            if self.child is not None and self.child.poll() is None:
                self._begin_stop(str(command.get("reason") or "command"))
            elif self._online_snapshot():
                # 外部 worker：只能靠标记 + 排空窗口后的本机兜底
                self.managed = False
                self._begin_stop("command-external")
            else:
                self._next_spawn_monotonic = time.monotonic()

        if self.child is None:
            if self._stop_deadline is not None:
                if not self._online_snapshot():
                    # 外部 worker 已经退出了，没必要把排空窗口空耗完。
                    clear_worker_restart_request()
                    self._stop_deadline = None
                elif time.monotonic() < self._stop_deadline:
                    self._write_status()
                    return
                else:
                    # 外部 worker 不读命令、也可能卡住：排空窗口到期仍未消失，
                    # 本机进程走第三级硬杀，然后补位。
                    self._terminate_external_workers()
                    # 只剩本机 worker 时才清标记；远端 worker 要靠标记自己重启，
                    # 提前清掉等于取消它的重启。
                    remaining_remote = any(
                        row.get("hostname") != socket.gethostname() for row in self._online_snapshot()
                    )
                    if not remaining_remote:
                        clear_worker_restart_request()
                    self._stop_deadline = None
            self.start()
            return

        code = self.child.poll()
        if code is not None:
            self._handle_exit(code)
            return

        # 已拉起：READY 语义交给第一跳心跳，避免"fork 成功就算启动成功"。
        if not self._ready:
            if self._heartbeat_for(self.worker_id):
                self._ready = True
                self._backoff_index = 0
                self._set_state("running", "ready")
            elif self._stop_deadline is None and self.started_at and (
                time.time() - self.started_at > START_TIMEOUT_SECONDS
            ):
                self._begin_stop("start-timeout")

        if self._stop_deadline is not None:
            self._escalate_stop()
            return

        if not self._ready:
            self._write_status()
            return

        # 冻结兜底：进程还在但心跳过期（DB 锁死/事件循环卡住）。
        beat = self._heartbeat_for(self.worker_id)
        last_seen = float((beat or {}).get("last_seen_at") or 0.0)
        if last_seen and time.time() - last_seen > STALE_HEARTBEAT_SECONDS:
            self._begin_stop("stale-heartbeat")
            return

        self._write_status()

    def request_stop(self) -> None:
        if self.child is not None and self.child.poll() is None:
            self._begin_stop("supervisor-stop")

    def run(self) -> int:
        if not self.acquire_instance_lock():
            logger.info("another supervisor already listens on 127.0.0.1:%s; exit", supervisor_port())
            return 0

        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
        )
        for sig_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            sig = getattr(signal, sig_name, None)
            if sig is None:
                continue
            try:
                signal.signal(sig, lambda *_: setattr(self, "shutdown", True))
            except (OSError, ValueError, RuntimeError):
                pass

        self._set_state("stopped", "boot")
        self.start()
        while not self.shutdown:
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001
                logger.warning("supervisor tick failed: %s", exc)
            time.sleep(self.poll_interval)

        # 收尾也走同一阶梯，绝不直接弃养子进程。
        if self.child is not None and self.child.poll() is None:
            self._begin_stop("supervisor-shutdown")
            deadline = time.monotonic() + self.drain_seconds
            while self.child is not None and self.child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.1)
            self._escalate_stop()
            deadline = time.monotonic() + self.force_kill_wait
            while self.child is not None and self.child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.1)
            if self.child is not None and self.child.poll() is None:
                try:
                    self.child.kill()
                except OSError:
                    pass
            clear_worker_restart_request()
        self._set_state("stopped", "supervisor-exit")
        if self._lock_socket is not None:
            try:
                self._lock_socket.close()
            except OSError:
                pass
        return 0
