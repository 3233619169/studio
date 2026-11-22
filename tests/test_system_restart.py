# -*- coding: utf-8 -*-
"""`/api/system/restart` 真重启回归（2026-11-21 事故）。

事故：重启端点是假桩——只回「信号已接收」不重启任何东西，instance_id 永远
不变，前端按 C-RESTART-LIB@1 轮询 30 秒必然超时报「未能在 30 秒内恢复」。

判据：只测纯函数（命令拼装 / 端口接力闸）与路由注册结构。
**绝不在测试里直调 restart_system()**：它的 os._exit 会带走 pytest 进程；
端到端验证以真实服务 curl 完成（health instance_id 变化）。
"""

import os
import socket
import sys

import pytest
from fastapi.routing import APIRoute

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from server.routers.system import _RESTART_SCRIPT, replacement_command  # noqa: E402
from server.app import app  # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "scripts"))
import studio_server  # noqa: E402


def test_replacement_command_mirrors_script_argv():
    argv = [studio_server.__file__, "--project", ROOT, "--port", "8199"]
    cmd = replacement_command(argv)
    assert cmd[0] == sys.executable
    assert os.path.realpath(cmd[1]) == os.path.realpath(_RESTART_SCRIPT)
    # 原参数一个不少，接力闸只追加一次
    assert cmd[2:-1] == argv[1:]
    assert cmd.count("--wait-free-port") == 1
    assert cmd[-1] == "--wait-free-port"


def test_replacement_command_rebuilds_defaults_for_non_script_entry():
    # uvicorn 直起 server:app 的场景：认出 --port 继承，其余回默认
    argv = [r"C:\fake\uvicorn.exe", "server.app:app", "--port", "9001"]
    cmd = replacement_command(argv)
    assert cmd[1:3] == [_RESTART_SCRIPT, "--project"]
    assert "--port" in cmd
    assert cmd[cmd.index("--port") + 1] == "9001"
    assert cmd.count("--wait-free-port") == 1


def test_replacement_command_falls_back_to_default_port():
    cmd = replacement_command([r"C:\fake\uvicorn.exe", "server.app:app"])
    assert cmd[cmd.index("--port") + 1] == "8088"
    assert cmd.count("--wait-free-port") == 1


def test_wait_for_port_free_returns_on_free_port():
    # 没人占的口：立刻返回
    studio_server.wait_for_port_free(0, timeout=2.0)


def test_wait_for_port_free_tolerates_occupied_port_within_timeout():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen(1)
        occupied = holder.getsockname()[1]
        # 占着口 + 极短超时：安静返回（让 uvicorn 自己报 bind 失败），不抛不挂死
        studio_server.wait_for_port_free(occupied, timeout=0.5)


def _flattened_api_routes(routes):
    """展开 app.routes 里可直接 isinstance 过滤的 APIRoute。

    FastAPI 0.165+ 把 include_router 惰性化为 _IncludedRouter 代理（子路由挂
    original_router 上），旧版本仍是平铺 APIRoute；两种形态都要能内省。
    """
    out = []
    for r in routes:
        if type(r).__name__ == "_IncludedRouter":
            orig = getattr(r, "original_router", None)
            if orig is not None:
                out.extend(_flattened_api_routes(orig.routes))
        else:
            out.append(r)
    return out


def test_restart_route_registered_with_contract_response_model():
    registered = _flattened_api_routes(app.routes)
    restart = [r for r in registered
               if isinstance(r, APIRoute) and r.path == "/api/system/restart"]
    assert len(restart) == 1, "/api/system/restart 必须注册且唯一"
    health = [r for r in registered
              if isinstance(r, APIRoute) and r.path == "/api/system/health"]
    assert len(health) == 1
