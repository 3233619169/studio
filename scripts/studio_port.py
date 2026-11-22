#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""studio_port.py — Studio 服务端口选择（C-PORT-PICK@1）。

背景：8088/8199 常落 Windows 保留段（netsh excludedportrange，Hyper-V/WSL 动态
圈占且会漂移），bind 直接 WinError 10013。本模块让端口选择对保留段漂移免疫：
候选先过排除段判定，再做真实 bind 试测，双闸都过才算可用。

消费方（契约 design.md §2.2 C-PORT-PICK@1）：
- studio_server.py：bind 失败降级重试、restart 前端口复探（import 本模块）；
- start_studio.ps1：子进程调用 CLI，捕获 stdout 单行端口。

CLI stdout 契约：仅输出一行纯数字端口（无输出 = 失败）；诊断只进 stderr；
选中退出码 0，全不可用退出码 1，--self-test 通过退出码 0。
"""
from __future__ import annotations

import argparse
import os
import re
import socket
import subprocess
import sys

# 候选耗尽后的补扫段：从 8200 起逐个 +1，含 8399。
FALLBACK_SCAN_START = 8200
FALLBACK_SCAN_END = 8399

NETSH_CMD = ["netsh", "interface", "ipv4", "show", "excludedportrange", "protocol=tcp"]
NETSH_TIMEOUT_SECONDS = 3.0

# 排除区间行：整行恰好为两列整数。表头（开始端口/结束端口、Start/End Port）、
# 分隔线、`* - 管理的端口排除` 等非区间行均不匹配。
_RANGE_LINE_RE = re.compile(r"^\s*(\d+)\s+(\d+)\s*$")


def parse_excluded_ranges(netsh_text: str) -> list[tuple[int, int]]:
    """从 netsh excludedportrange 文本提取 (开始端口, 结束端口) 区间对。

    无匹配返回 []，非区间行（表头/分隔线/管理标记行）忽略。
    """
    ranges: list[tuple[int, int]] = []
    for line in netsh_text.splitlines():
        match = _RANGE_LINE_RE.match(line)
        if not match:
            continue
        ranges.append((int(match.group(1)), int(match.group(2))))
    return ranges


def is_excluded(port: int, ranges: list[tuple[int, int]]) -> bool:
    """端口落在任一排除区间内（含两端端点）则 True。"""
    return any(lo <= port <= hi for lo, hi in ranges)


def probe_bindable(port: int, host: str = "127.0.0.1") -> bool:
    """瞬时 bind 试测：bind 成功立即 close，不 listen、不改系统状态。

    OSError（占用/保留/权限）与其余任何异常都按 False 处理，不抛出。
    """
    try:
        port_num = int(port)
        if not (1 <= port_num <= 65535):
            return False
    except (TypeError, ValueError):
        return False
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind((host, port_num))
        return True
    except Exception:
        return False
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass


def _netsh_excluded_ranges(
    timeout: float = NETSH_TIMEOUT_SECONDS,
) -> list[tuple[int, int]]:
    """现场跑 netsh 取排除段；失败/超时/非 Windows 一律降级为空区间。"""
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        # bytes 模式手动解码：netsh 中文输出在 GBK 控制台下用默认 text 模式
        # 会触发 reader 线程 UnicodeDecodeError（0xae 等字节），排除段解析
        # 静默降级为空。utf-8 → gbk 双编码 + replace 兜底一劳永逸。
        proc = subprocess.run(
            NETSH_CMD,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            creationflags=creationflags,
        )
    except Exception:
        return []
    if proc.returncode != 0:
        return []
    raw = proc.stdout or b""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = raw.decode("gbk")
        except UnicodeDecodeError:
            text = raw.decode("utf-8", errors="replace")
    return parse_excluded_ranges(text)


def pick_port(
    preferred: list[int],
    host: str = "127.0.0.1",
    ranges: list[tuple[int, int]] | None = None,
) -> int | None:
    """按偏好序列双闸选口：排除段判定 + 真实 bind 试测，两者都过才算可用。

    ranges 为 None 时现场跑 netsh（失败视为空，降级为仅 bind 试测）；
    候选耗尽后从 8200 起逐个 +1 补扫（上限 8399）；全不可用返回 None；
    非法端口（<1 或 >65535）跳过不抛。
    """
    if ranges is None:
        try:
            ranges = _netsh_excluded_ranges()
        except Exception:
            ranges = []

    def usable(port: int) -> bool:
        if not 1 <= port <= 65535:
            return False
        if is_excluded(port, ranges):
            return False
        return probe_bindable(port, host)

    for port in preferred:
        if usable(port):
            return port
    for port in range(FALLBACK_SCAN_START, FALLBACK_SCAN_END + 1):
        if usable(port):
            return port
    return None


def _parse_preferred(text: str) -> list[int]:
    """解析逗号分隔的偏好端口串；非数字项打 stderr 诊断后忽略。"""
    preferred: list[int] = []
    for token in (text or "").split(","):
        token = token.strip()
        if not token:
            continue
        try:
            preferred.append(int(token))
        except ValueError:
            print(f"studio_port: 忽略非数字偏好端口 {token!r}", file=sys.stderr)
    return preferred


def _run_self_test() -> bool:
    """内置自检：纯文本注入 + 本进程内 bind，不依赖 netsh、不跑外部命令。"""
    # patch 语义需要重绑定模块级 probe_bindable：global 必须在函数内任何使用之前声明。
    global probe_bindable
    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)

    zh_sample = (
        "\n协议 tcp 端口排除范围\n\n"
        "开始端口    结束端口\n"
        "----------    ----------\n\n"
        "      7898        7933\n"
        "      7934        7989\n"
        "      7990        8197\n\n"
        "* - 管理的端口排除。\n"
    )
    check(
        "parse_zh_ranges",
        parse_excluded_ranges(zh_sample)
        == [(7898, 7933), (7934, 7989), (7990, 8197)],
    )
    check("parse_empty_text", parse_excluded_ranges("") == [])
    check(
        "parse_headers_only",
        parse_excluded_ranges(
            "协议 tcp 端口排除范围\n"
            "开始端口    结束端口\n"
            "----------    ----------\n"
            "* - 管理的端口排除。\n"
        )
        == [],
    )

    covered = [(7898, 7933), (7934, 7989), (7990, 8197)]
    check("excluded_lo_edge", is_excluded(7898, covered))
    check("excluded_hi_edge", is_excluded(8197, covered))
    check("excluded_below", not is_excluded(7897, covered))
    check("excluded_above", not is_excluded(8198, covered))
    check("excluded_empty_ranges", not is_excluded(8088, []))

    # probe_bindable 真测：只碰本进程 socket，不跑 netsh。
    probe_host = "127.0.0.1"
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        holder.bind((probe_host, 0))
        holder.listen(1)
        check(
            "probe_occupied_false",
            probe_bindable(holder.getsockname()[1], probe_host) is False,
        )
    except OSError:
        failures.append("probe_occupied_setup")
    finally:
        try:
            holder.close()
        except Exception:
            pass

    free_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    free_port = None
    try:
        free_sock.bind((probe_host, 0))
        free_port = free_sock.getsockname()[1]
    except OSError:
        failures.append("probe_free_setup")
    finally:
        try:
            free_sock.close()
        except Exception:
            pass

    if free_port is not None:
        check("probe_free_true", probe_bindable(free_port, probe_host) is True)

    # pick_port 选口语义：patch 掉 probe_bindable，全部文本注入。
    original_probe = probe_bindable
    try:
        probe_bindable = lambda port, host=probe_host: port == 8199
        check(
            "pick_skips_excluded",
            pick_port([8088, 8199, 36215], ranges=covered) == 8199,
        )
        probe_bindable = lambda port, host=probe_host: True
        check("pick_double_gate", pick_port([8088, 8199], ranges=[(8080, 8090)]) == 8199)
        probe_bindable = lambda port, host=probe_host: port == 8205
        check("pick_fallback_scan", pick_port([8088], ranges=covered) == 8205)
        probe_bindable = lambda port, host=probe_host: port == 8199
        check("pick_skips_invalid", pick_port([0, -1, 70000, 8199], ranges=[]) == 8199)
        probe_bindable = lambda port, host=probe_host: False
        check("pick_none_when_exhausted", pick_port([8088], ranges=covered) is None)
    finally:
        probe_bindable = original_probe

    if failures:
        print(f"studio_port --self-test: 失败 {failures}", file=sys.stderr)
        return False
    print("studio_port --self-test: 全部通过", file=sys.stderr)
    return True


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="studio_port.py",
        description="Studio 服务端口选择：netsh 排除段判定 + 真实 bind 试测。",
    )
    parser.add_argument(
        "--preferred",
        default="8088,8199,36215",
        help="逗号分隔的偏好端口序列（默认 8088,8199,36215）",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="bind 试测主机地址（默认 127.0.0.1）",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="运行内置自检（不依赖 netsh），通过退出码 0",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    if args.self_test:
        return 0 if _run_self_test() else 1
    port = pick_port(_parse_preferred(args.preferred), host=args.host)
    if port is None:
        print(
            "studio_port: 偏好序列与补扫段 8200-8399 均无可用端口。"
            "可运行 `netsh interface ipv4 show excludedportrange protocol=tcp` "
            "查看保留段。",
            file=sys.stderr,
        )
        return 1
    print(port)
    return 0


if __name__ == "__main__":
    sys.exit(main())