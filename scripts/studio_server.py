#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/studio_server.py — 短剧 Studio 现代化轻量入口 (FastAPI + Uvicorn)。

单用户单场景短剧工坊：
- 核心引擎驱动：Minimax H3 与 Seedance 2.0 双轨视听引擎
- 架构全面解耦：彻底废弃 2.2 万行巨石 http.server 与 2800 行手写 urllib 代码
- 服务入口：委托给 server/app.py 强类型模块化 FastAPI 服务
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import time
import uvicorn

_SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SKILL_ROOT not in sys.path:
    sys.path.insert(0, _SKILL_ROOT)

from server.state import get_active_project_dir, set_active_project_dir


def sync_frontend_env(port: int, frontend_dir: str | None = None) -> str:
    """幂等同步 frontend/.env.local 的 STUDIO_API_TARGET 为实际服务端口。"""
    if not (1 <= port <= 65535):
        raise ValueError("端口必须是 1-65535 的整数")

    path = os.path.abspath(os.path.join(
        frontend_dir or os.path.join(_SKILL_ROOT, "frontend"), ".env.local"
    ))
    lines = [
        "# Studio 前端代理配置：由 studio_server.py 自动维护。\n",
        "# vite.config 读取 STUDIO_API_TARGET 作为后端 API 代理目标；端口变化后刷新浏览器即可。\n",
        "# 请勿手工编辑端口行：服务启动/重启时会自动同步为实际端口。\n",
    ]
    target_line = f"STUDIO_API_TARGET=http://127.0.0.1:{port}\n"

    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8-sig") as f:
            existing = f.readlines()
        replaced = False
        for idx, line in enumerate(existing):
            if line.startswith("STUDIO_API_TARGET="):
                existing[idx] = target_line
                replaced = True
                break
        if not replaced:
            existing.append(target_line)
        lines = existing
    else:
        lines.append(target_line)

    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.writelines(lines)
    os.replace(tmp_path, path)
    return path


def _force_utf8_stdio() -> None:
    """stdout/stderr 被重定向到文件时，中文 Windows 默认按 GBK 编码写入，emoji 横幅会直接
    UnicodeEncodeError 崩掉进程（start_studio.ps1 的 -RedirectStandardOutput 正是这种场景）。
    统一改写为 UTF-8，终端直跑（真控制台）不受影响。"""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def wait_for_port_free(port: int, host: str = "127.0.0.1", timeout: float = 20.0) -> None:
    """热重启接力闸（C-RESTART-SERVER@1）：替换进程先拉起、旧进程应答后再退出，
    本进程必须等旧进程把端口让出来才能 bind。用真实 bind 试占而不是 connect 探活
    （connect 只证明有监听，不能证明能绑）；超时后放行，让 uvicorn 自己把 bind
    失败写进 studio.err.log，前端按健康轮询超时给出「未恢复」提示。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind((host, port))
            probe.close()
            return
        except OSError:
            probe.close()
            time.sleep(0.3)


def main() -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="短剧 Studio FastAPI 桌面服务")
    parser.add_argument("--project", default=_SKILL_ROOT, help="工作区或初始剧目路径")
    parser.add_argument("--host", default="127.0.0.1", help="绑定监听地址")
    parser.add_argument("--port", type=int, default=8088, help="监听端口 (默认 8088)")
    parser.add_argument("--sync-env-port", type=int, default=None, metavar="PORT",
                        help="仅把指定端口同步进 frontend/.env.local 后退出 (供 start_studio.ps1 补同步)")
    parser.add_argument("--wait-free-port", action="store_true",
                        help="启动前先等端口被释放（热重启接力：替换进程先起、旧进程随后退出）")
    args = parser.parse_args()

    # 同步前端代理配置（--sync-env-port 指定时仅同步该端口并退出）
    try:
        sync_frontend_env(args.sync_env_port if args.sync_env_port is not None else args.port)
    except Exception as e:
        sys.stderr.write(f"[WARN] 同步 frontend/.env.local 失败: {e}\n")

    if args.sync_env_port is not None:
        return 0

    if args.wait_free_port:
        wait_for_port_free(args.port, args.host)

    # 设定环境变量与生效剧目
    os.environ["STUDIO_WORKSPACE_ROOT"] = os.path.abspath(_SKILL_ROOT)
    if args.project and os.path.isdir(args.project):
        set_active_project_dir(args.project)

    print(f"🎬 [Studio] 短剧工坊启动中: http://{args.host}:{args.port}")
    print(f"📁 [Workspace] 根工作区: {_SKILL_ROOT}")
    print(f"🎭 [Active] 当前剧目: {get_active_project_dir()}")
    print("✨ [Engine] 视频核心驱动: Minimax H3 (API/原生视听) & Seedance 2.0 (提示词+参考图包)")

    uvicorn.run(
        "server.app:app",
        host=args.host,
        port=args.port,
        reload=False,
        log_level="info",
        access_log=False,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
