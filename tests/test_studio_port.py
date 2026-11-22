#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_studio_port.py — C-PORT-PICK@1 回归：排除段解析 + bind 试测 + 选口语义。

全部用例文本注入 / 进程内 socket / monkeypatch，不真跑 netsh。
覆盖任务 T1 验收：
1. netsh 文本解析（中/英文表头、分隔线、管理标记行、空文本、杂行）；
2. 区间判定边界（端点含、区间外、空区间）；
3. bind 试测（空闲端口 True、占用端口 False、非法端口 False 且不抛）；
4. pick_port 顺序、排除段双闸、补扫 8200-8399（上下界含）、非法候选跳过；
5. netsh 失败/超时降级为空区间（仅 bind 试测）；
6. CLI（stdout 单行纯数字、退出码 0/1、--self-test 通过、--host 透传）。
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import studio_port as sut

ZH_NETSH_SAMPLE = (
    "\n协议 tcp 端口排除范围\n\n"
    "开始端口    结束端口\n"
    "----------    ----------\n\n"
    "      7898        7933\n"
    "      7934        7989\n"
    "      7990        8197\n\n"
    "* - 管理的端口排除。\n"
)

EN_NETSH_SAMPLE = (
    "\nProtocol tcp Port Exclusion Ranges\n\n"
    "Start Port    End Port\n"
    "----------    --------\n\n"
    "      7898        7933\n"
    "      7990        8197\n\n"
    "* - Administered port exclusions.\n"
)

EXPECTED_RANGES = [(7898, 7933), (7934, 7989), (7990, 8197)]


def _patch_probe(monkeypatch, bindable):
    monkeypatch.setattr(sut, "probe_bindable", bindable)


def _patch_netsh(monkeypatch, ranges=None, error=None):
    if error is not None:
        def _boom(timeout=3.0):
            raise error

        monkeypatch.setattr(sut, "_netsh_excluded_ranges", _boom)
    else:
        monkeypatch.setattr(
            sut,
            "_netsh_excluded_ranges",
            lambda timeout=3.0: list(ranges or []),
        )


class TestParseExcludedRanges:
    def test_chinese_netsh_sample(self):
        assert sut.parse_excluded_ranges(ZH_NETSH_SAMPLE) == EXPECTED_RANGES

    def test_english_netsh_sample(self):
        assert sut.parse_excluded_ranges(EN_NETSH_SAMPLE) == [(7898, 7933), (7990, 8197)]

    def test_header_separator_and_admin_marker_ignored(self):
        text = (
            "协议 tcp 端口排除范围\n"
            "开始端口    结束端口\n"
            "----------    ----------\n"
            "* - 管理的端口排除。\n"
            "7898-8197\n"
            "端口 7898 至 8197\n"
        )
        assert sut.parse_excluded_ranges(text) == []

    def test_empty_text_returns_empty_list(self):
        assert sut.parse_excluded_ranges("") == []

    def test_extra_whitespace_tolerated(self):
        assert sut.parse_excluded_ranges("  7898     8197  \n") == [(7898, 8197)]

    def test_returns_plain_int_pairs(self):
        ranges = sut.parse_excluded_ranges("7898 8197\n")
        assert ranges == [(7898, 8197)]
        assert all(isinstance(value, int) for pair in ranges for value in pair)


class TestIsExcluded:
    RANGES = [(7898, 7933), (7934, 7989), (7990, 8197)]

    @pytest.mark.parametrize(
        "port,expected",
        [
            (7897, False),
            (7898, True),
            (7933, True),
            (7934, True),
            (8088, True),
            (8197, True),
            (8198, False),
        ],
    )
    def test_boundaries(self, port, expected):
        assert sut.is_excluded(port, self.RANGES) is expected

    def test_empty_ranges_never_excludes(self):
        assert sut.is_excluded(8088, []) is False


class TestProbeBindable:
    def test_free_port_binds_true(self):
        holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            holder.bind(("127.0.0.1", 0))
            free_port = holder.getsockname()[1]
        finally:
            holder.close()
        assert sut.probe_bindable(free_port, "127.0.0.1") is True

    def test_occupied_port_binds_false(self):
        holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            holder.bind(("127.0.0.1", 0))
            holder.listen(1)
            occupied = holder.getsockname()[1]
            assert sut.probe_bindable(occupied, "127.0.0.1") is False
        finally:
            holder.close()

    def test_invalid_port_false_without_raising(self):
        assert sut.probe_bindable(70000, "127.0.0.1") is False
        assert sut.probe_bindable(0, "127.0.0.1") is False


class TestPickPort:
    def test_prefers_first_usable_candidate_in_order(self, monkeypatch):
        _patch_probe(monkeypatch, lambda port, host="127.0.0.1": port in (8199, 36215))
        assert sut.pick_port([8088, 8199, 36215], ranges=[]) == 8199

    def test_excluded_port_skipped_even_when_bindable(self, monkeypatch):
        _patch_probe(monkeypatch, lambda port, host="127.0.0.1": True)
        assert sut.pick_port([8088, 36215], ranges=EXPECTED_RANGES) == 36215

    def test_fallback_scan_starts_at_8200(self, monkeypatch):
        _patch_probe(monkeypatch, lambda port, host="127.0.0.1": port == 8200)
        assert sut.pick_port([8088], ranges=[]) == 8200

    def test_fallback_scan_respects_excluded_ranges(self, monkeypatch):
        _patch_probe(monkeypatch, lambda port, host="127.0.0.1": port == 8200)
        assert sut.pick_port([8088], ranges=[(8195, 8210)]) is None

    def test_fallback_scan_upper_bound_8399_inclusive(self, monkeypatch):
        _patch_probe(monkeypatch, lambda port, host="127.0.0.1": port == 8399)
        assert sut.pick_port([8088], ranges=[]) == 8399

    def test_fallback_scan_stops_after_8399(self, monkeypatch):
        _patch_probe(monkeypatch, lambda port, host="127.0.0.1": port == 8400)
        assert sut.pick_port([8088], ranges=[]) is None

    def test_returns_none_when_all_exhausted(self, monkeypatch):
        _patch_probe(monkeypatch, lambda port, host="127.0.0.1": False)
        assert sut.pick_port([8088, 8199, 36215], ranges=[]) is None

    def test_invalid_candidates_skipped_without_probe(self, monkeypatch):
        seen = []

        def fake_probe(port, host="127.0.0.1"):
            seen.append(port)
            return True

        _patch_probe(monkeypatch, fake_probe)
        assert sut.pick_port([0, -1, 70000, 45454], ranges=[]) == 45454
        assert seen == [45454]

    def test_ranges_none_triggers_netsh(self, monkeypatch):
        calls = []

        def fake_netsh(timeout=3.0):
            calls.append(1)
            return [(7990, 8197)]

        monkeypatch.setattr(sut, "_netsh_excluded_ranges", fake_netsh)
        _patch_probe(monkeypatch, lambda port, host="127.0.0.1": port == 8199)
        assert sut.pick_port([8088, 8199]) == 8199
        assert calls == [1]

    def test_netsh_timeout_degrades_to_bind_only(self, monkeypatch):
        _patch_netsh(
            monkeypatch,
            error=subprocess.TimeoutExpired(cmd="netsh", timeout=3.0),
        )
        _patch_probe(monkeypatch, lambda port, host="127.0.0.1": port == 8199)
        assert sut.pick_port([8088, 8199]) == 8199


class TestCli:
    def test_outputs_single_numeric_line_and_exit_zero(self, monkeypatch, capsys):
        _patch_netsh(monkeypatch, ranges=EXPECTED_RANGES)
        _patch_probe(monkeypatch, lambda port, host="127.0.0.1": port == 8199)
        rc = sut.main(["--preferred", "8088,8199,36215"])
        captured = capsys.readouterr()
        assert rc == 0
        assert captured.out == "8199\n"
        assert captured.out.strip().isdigit()

    def test_default_preferred_when_flag_missing(self, monkeypatch, capsys):
        _patch_netsh(monkeypatch, ranges=[])
        _patch_probe(monkeypatch, lambda port, host="127.0.0.1": port == 36215)
        rc = sut.main([])
        captured = capsys.readouterr()
        assert rc == 0
        assert captured.out == "36215\n"

    def test_passes_host_to_probe(self, monkeypatch, capsys):
        hosts = []
        _patch_netsh(monkeypatch, ranges=[])
        _patch_probe(
            monkeypatch,
            lambda port, host="127.0.0.1": hosts.append(host) or port == 45454,
        )
        rc = sut.main(["--preferred", "45454", "--host", "0.0.0.0"])
        captured = capsys.readouterr()
        assert rc == 0
        assert captured.out == "45454\n"
        assert hosts == ["0.0.0.0"]

    def test_non_numeric_preferred_tokens_ignored_with_diag(self, monkeypatch, capsys):
        _patch_netsh(monkeypatch, ranges=[])
        _patch_probe(monkeypatch, lambda port, host="127.0.0.1": port == 8199)
        rc = sut.main(["--preferred", "8088, abc, 8199"])
        captured = capsys.readouterr()
        assert rc == 0
        assert captured.out == "8199\n"
        assert "abc" in captured.err

    def test_exit_one_with_empty_stdout_when_no_port(self, monkeypatch, capsys):
        _patch_netsh(monkeypatch, ranges=[])
        _patch_probe(monkeypatch, lambda port, host="127.0.0.1": False)
        rc = sut.main(["--preferred", "8088"])
        captured = capsys.readouterr()
        assert rc == 1
        assert captured.out == ""
        assert "netsh" in captured.err

    def test_self_test_passes(self, capsys):
        assert sut.main(["--self-test"]) == 0