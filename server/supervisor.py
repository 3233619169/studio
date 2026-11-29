# -*- coding: utf-8 -*-
"""server/supervisor.py — 独立 Worker 监督器进程入口。

用法（由 API 自动拉起，也可人工前台运行看日志）：

    .\\scripts\\python.ps1 -m server.supervisor

为什么是独立进程而不是 API 内的协程：

- API 在 dev 模式会被 uvicorn ``--reload`` 重启，寄生协程会把「谁在看着
  worker」这件事一起重启，重启窗口内无人补位（本次故障的 3 分钟里有 20s
  首次检查延迟 + 一次热重载）。
- 对标 systemd / supervisord / Solid Queue supervisor：监督者必须比被监督者
  活得久，并且是唯一的父进程——子进程退出事件（``poll()``）才能零延迟变成
  「立即补位」。

进程间协议全部走 ``.studio/`` 下的文件，不引入额外端口服务：

- ``worker-restart.command``：API 写入的重启命令，本进程消费即删；
- ``worker-restart.request``：worker 读取的停机标记（同时兼容 Docker 标记重启）；
- ``supervisor.status.json``：状态机快照，API 只读；
- 127.0.0.1:``STUDIO_SUPERVISOR_PORT``（默认 1662）：单实例锁兼探活端口。
"""

from __future__ import annotations

import argparse
import logging
from typing import Optional

from server import worker_supervisor

logger = logging.getLogger("studio.supervisor")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Novel Studio worker supervisor")
    parser.add_argument("--poll", type=float, default=worker_supervisor.SUPERVISOR_POLL_SECONDS,
                        help="tick 间隔（秒），默认 0.25")
    parser.add_argument("--drain-seconds", type=float, default=worker_supervisor.DRAIN_SECONDS,
                        help="优雅停机排空窗口（秒）")
    parser.add_argument("--force-kill-wait", type=float, default=worker_supervisor.FORCE_KILL_WAIT_SECONDS,
                        help="terminate 到 kill 的强制窗口（秒）")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    supervisor = worker_supervisor.WorkerSupervisor(
        poll_interval=max(0.05, args.poll),
        drain_seconds=max(0.0, args.drain_seconds),
        force_kill_wait=max(0.0, args.force_kill_wait),
    )
    return supervisor.run()


if __name__ == "__main__":
    raise SystemExit(main())
