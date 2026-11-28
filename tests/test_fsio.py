# -*- coding: utf-8 -*-
"""tests/test_fsio.py — Task 0.1 fsio 原子读写与跨进程文件锁测试。"""

from __future__ import annotations

import json
import multiprocessing
import os
import threading
import time

import pytest
from filelock import Timeout

from studio_core import fsio


def _process_counter_worker(proj_dir: str, target_path: str, lock_name: str, loops: int) -> None:
    for _ in range(loops):
        with fsio.lock_file(proj_dir, lock_name, timeout=10.0):
            cur = fsio.read_json(target_path, default={"count": 0})
            nxt = int(cur.get("count", 0)) + 1
            fsio.atomic_json(target_path, {"count": nxt, "pad": "x" * 200})


def _hold_lock_worker(proj_dir: str, lock_name: str, acquired_evt, release_evt) -> None:
    with fsio.lock_file(proj_dir, lock_name, timeout=5.0):
        acquired_evt.set()
        release_evt.wait(timeout=5.0)


def test_lock_file_concurrent_two_processes_no_tear(tmp_path):
    proj = str(tmp_path / "proj")
    target = str(tmp_path / "proj" / "counter.json")
    os.makedirs(proj, exist_ok=True)
    fsio.atomic_json(target, {"count": 0, "pad": "x" * 200})

    ctx = multiprocessing.get_context("spawn")
    p1 = ctx.Process(target=_process_counter_worker, args=(proj, target, "registry", 15))
    p2 = ctx.Process(target=_process_counter_worker, args=(proj, target, "registry", 15))
    p1.start()
    p2.start()
    p1.join(timeout=20)
    p2.join(timeout=20)
    assert p1.exitcode == 0
    assert p2.exitcode == 0

    data = fsio.read_json(target)
    assert data["count"] == 30
    assert (tmp_path / "proj" / ".studio" / "locks").is_dir()
    leftover = [f for f in os.listdir(proj) if f.startswith(fsio.TMP_PREFIX)]
    assert leftover == []


def test_lock_file_timeout_raises(tmp_path):
    proj = str(tmp_path / "proj")
    os.makedirs(proj, exist_ok=True)
    ctx = multiprocessing.get_context("spawn")
    acquired = ctx.Event()
    release = ctx.Event()
    holder = ctx.Process(target=_hold_lock_worker, args=(proj, "media", acquired, release))
    holder.start()
    try:
        assert acquired.wait(timeout=10.0)
        assert (tmp_path / "proj" / ".studio" / "locks" / "media.lock").exists()
        with pytest.raises(Timeout):
            with fsio.lock_file(proj, "media", timeout=0.15):
                pass
    finally:
        release.set()
        holder.join(timeout=10)


def test_lock_file_rejects_invalid_name(tmp_path):
    with pytest.raises(ValueError):
        fsio.lock_file(str(tmp_path), "../escape")
    with pytest.raises(ValueError):
        fsio.lock_file(str(tmp_path), "")


def test_write_bytes_atomic_and_temp_cleanup(tmp_path, monkeypatch):
    target = tmp_path / "assets" / "objects" / "sample.bin"
    payload = b"\x89PNG\r\n\x1a\n\x00\x01\x02"
    fsio.write_bytes_atomic(str(target), payload, fsync=True)
    assert target.read_bytes() == payload
    assert [p.name for p in target.parent.iterdir() if p.name.startswith(fsio.TMP_PREFIX)] == []

    # 模拟 os.replace 异常：确保临时文件被清理且目标保持原样
    def _boom(_src, _dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", _boom)
    with pytest.raises(OSError):
        fsio.write_bytes_atomic(str(target), b"CORRUPT")
    assert target.read_bytes() == payload
    assert [p.name for p in target.parent.iterdir() if p.name.startswith(fsio.TMP_PREFIX)] == []


def test_write_atomic_lf_and_read_json_tolerant(tmp_path):
    txt = tmp_path / "note.txt"
    fsio.write_atomic(str(txt), "line1\nline2\n")
    assert txt.read_bytes() == b"line1\nline2\n"

    assert fsio.read_json(str(tmp_path / "missing.json"), default={"empty": True}) == {"empty": True}
    bad = tmp_path / "bad.json"
    bad.write_bytes(b"\xff\xfe{not json")
    assert fsio.read_json(str(bad), default=None) is None
