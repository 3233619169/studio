# -*- coding: utf-8 -*-
"""server/worker_supervisor.py — API 侧的 Worker 自愈监督器。

独立 Worker 进程是付费任务「至多一次」的执行主体；本地 dev 模式下它常被
忘记启动（API 只负责入队，Worker 不在就没有人领取任务，入队直接 503）。
本模块让 API 兼职 supervisor：周期性检查 worker_heartbeats，发现离线且
冷却期已过，就用 ``sys.executable -m server.worker`` 拉起一个**真正的独立
进程**——不是嵌入式执行，lease / 心跳 / 熔断语义全部不变（对标 Rails
Solid Queue supervisor 与 Compose restart policy 的自愈哲学）。

约束与边界：

- 本模块只负责拉起与重启标记，不直接杀进程。API 的重启端点会先写标记，
   Worker 主动优雅退出；本机旧进程由端点发信号兜底，Docker 跨容器只走标记。
- Docker Compose 部署里 worker 是受 ``restart: unless-stopped`` 保护
  的独立服务，api 服务显式设置 ``STUDIO_AUTO_SPAWN_WORKER=0`` 关闭本
  机制，避免与 compose 的监督职责重叠。
- 手动路径 ``scripts/start_worker.ps1`` 保持原样可用；supervisor 看到其
  心跳就不再动作，两种启动方式天然互斥共存。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

from server.core.db import workers_online
from server.settings import get_settings

logger = logging.getLogger(__name__)

# 首次检查推迟超过一个心跳窗口（workers_online 默认 15s）：start_dev.ps1 会
# 几乎同时拉起 API 与 Worker，立即检查会把尚未写出第一跳的手动 Worker 判成
# 离线而双开；推迟到 20s 后手动 Worker 必然已有心跳。
FIRST_CHECK_DELAY_SEC = 20.0
CHECK_INTERVAL_SEC = 10.0
# 两次拉起之间的最小间隔：覆盖 Worker 首跳前的空窗与 dev reload 的短暂进程
# 重叠，保证最坏情况下也不会在冷却期内 spawn 出第二个 Worker。
SPAWN_COOLDOWN_SEC = 45.0
LOG_ROTATE_BYTES = 10 * 1024 * 1024

_last_spawn_monotonic = 0.0


def note_worker_restart() -> None:
    """显式重启跳过自愈冷却，避免用户点击后仍被 45 秒防双开窗口挡住。"""
    global _last_spawn_monotonic
    _last_spawn_monotonic = 0.0


def request_worker_restart(worker_ids: list[str]) -> Path:
    path = _runtime_dir() / "worker-restart.request"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"worker_ids": worker_ids}, ensure_ascii=False), encoding="utf-8")
    return path


def worker_restart_requested(worker_id: str) -> bool:
    path = _runtime_dir() / "worker-restart.request"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False
    return worker_id in (payload.get("worker_ids") or [])


def auto_spawn_enabled() -> bool:
    return get_settings().auto_spawn_worker


def _repo_root() -> Path:
    """代码根目录：``-m server.worker`` 必须从这里解析，与启动脚本一致。"""
    return Path(__file__).resolve().parent.parent


def _runtime_dir() -> Path:
    return get_settings().root / ".studio"


def _rotate_log_if_large(log_path: Path) -> None:
    if log_path.is_file() and log_path.stat().st_size > LOG_ROTATE_BYTES:
        log_path.replace(log_path.with_suffix(log_path.suffix + ".1"))


def spawn_worker() -> int:
    """拉起一个脱离 API 进程树的 server.worker，返回其 pid。

    stdout/stderr 重定向到 ``.studio/worker.log``（无控制台窗口时的唯一
    日志出口），并落 ``.studio/worker.pid`` 供人工排查时定位进程。
    """
    log_path = _runtime_dir() / "worker.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    _rotate_log_if_large(log_path)
    log_handle = open(log_path, "ab")
    try:
        kwargs: dict = {}
        if sys.platform == "win32":
            # 后台静默拉起：不开控制台窗口（等效 start_worker.ps1 独立窗口的日志能力已由重定向覆盖）。
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        else:
            # 脱离 API 的进程组：API 被 uvicorn reload / 信号终止时不连带 Worker。
            kwargs["start_new_session"] = True
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        proc = subprocess.Popen(
            [sys.executable, "-m", "server.worker", "--poll", "1.0"],
            cwd=str(_repo_root()),
            env=env,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            **kwargs,
        )
    finally:
        log_handle.close()

    pid_path = _runtime_dir() / "worker.pid"
    pid_path.write_text(
        f"pid={proc.pid}\nspawned_at={time.strftime('%Y-%m-%d %H:%M:%S')}\n",
        encoding="ascii",
    )
    return proc.pid


def maybe_spawn_worker() -> Optional[int]:
    """心跳缺失且冷却期已过时拉起 Worker；返回 pid，未动作返回 None。

    顺序即闸门顺序：开关 → 冷却 → 心跳。冷却先于心跳查询，避免冷却期内
    每 10s 都去读一次 SQLite。
    """
    global _last_spawn_monotonic
    if not auto_spawn_enabled():
        return None
    now = time.monotonic()
    if _last_spawn_monotonic and now - _last_spawn_monotonic < SPAWN_COOLDOWN_SEC:
        return None
    if workers_online():
        return None
    pid = spawn_worker()
    _last_spawn_monotonic = now
    logger.info("worker offline; spawned server.worker pid=%s (log: .studio/worker.log)", pid)
    return pid


async def run_supervisor_loop(stop: asyncio.Event) -> None:
    """API lifespan 内跑的自愈循环；stop 置位后立即退出，永不抛异常。

    首次检查前先等 FIRST_CHECK_DELAY_SEC（见其注释的并发启动竞态）。
    """
    first = True
    while not stop.is_set():
        delay = FIRST_CHECK_DELAY_SEC if first else CHECK_INTERVAL_SEC
        first = False
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
            break  # stop 置位：立即退出，不拖慢 API 关闭
        except asyncio.TimeoutError:
            pass
        try:
            maybe_spawn_worker()
        except Exception as exc:  # noqa: BLE001
            logger.warning("worker supervisor check failed: %s", exc)
