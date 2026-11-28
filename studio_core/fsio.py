#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：基础 IO 库，判据由 asset_list.py / build_assets.py --self-test 覆盖
"""文件读写的唯一实现：原子落盘、条件落盘、JSON 落盘、读文本。

为什么单独一层：
  · 原子写此前在 10 个模块里各写一遍——有的清理临时文件、有的不清理，有的 fsync、
    有的不 fsync，临时文件前缀也不一致。改一处口径，其余九处就成了静默的另一种语义。
  · 读文本各家的异常面不同：只捕 OSError 的遇到坏编码会直接崩，捕 UnicodeDecodeError
    的又只在部分模块里有。门禁读一份坏文件时的行为不该取决于它恰好走了哪条路径。
  · 本模块只依赖标准库，是**没有回边的叶子**：谁都可以 import，不会成环。

落盘口径（全项目唯一）：
  同目录 `mkstemp` 临时文件 → 写 UTF-8 / `newline="\\n"` → `os.replace` 原子替换；
  任何异常都先删临时文件再抛出，绝不把半个文件留在目标路径上。
"""

from __future__ import annotations

import json
import os
import tempfile
from typing import Any, Optional

from filelock import FileLock

# 临时文件落在目标同目录（跨盘 rename 不是原子操作），前缀带点避免被资产扫描当成产物。
TMP_PREFIX = ".tmp-"
TMP_SUFFIX = ".swap"


def lock_file(project: str, name: str, timeout: float = 30.0) -> FileLock:
    """返回项目级文件锁 `.studio/locks/<name>.lock`（基于 filelock.FileLock）。"""
    proj = str(project or "").strip()
    if not proj:
        raise ValueError("project path must be non-empty")
    lock_name = str(name or "").strip()
    if not lock_name or "/" in lock_name or "\\" in lock_name or ".." in lock_name:
        raise ValueError(f"invalid lock name: {name!r}")
    lock_dir = os.path.join(proj, ".studio", "locks")
    os.makedirs(lock_dir, exist_ok=True)
    lock_path = os.path.join(lock_dir, f"{lock_name}.lock")
    return FileLock(lock_path, timeout=timeout)


def read_text(path: str, default: str = "", *, swallow_decode: bool = False) -> str:
    """读 UTF-8 文本；不存在 / 不可读返回 default。

    编码坏默认**不吞**：HTTP 层要据此把破损原文报成 500，吞掉就成了「假装没原文」。
    确实需要「坏编码也当空」的老调用点显式传 ``swallow_decode=True``。
    默认走 universal newlines：`\\r\\n` 归一成 `\\n`，内容哈希因此对换行符免疫。
    """
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return default
    except UnicodeDecodeError:
        if swallow_decode:
            return default
        raise


def write_atomic(path: str, text: str, *, fsync: bool = False) -> None:
    """原子写文本。`fsync=True` 用于必须扛住掉电的归档类产物。"""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=TMP_PREFIX, suffix=TMP_SUFFIX, dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            if fsync:
                handle.flush()
                os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_if_changed(path: str, text: str, *, protect_empty: bool = False,
                     fsync: bool = False) -> bool:
    """内容相同则不落盘，返回是否真的写了。

    `protect_empty=True` 时，拒绝用空白结果覆盖非空原文件——这是资产清单的硬规矩：
    解析失败返回空串时，宁可不写，也不能把一份可用清单清空。
    """
    old_text = read_text(path)
    if text == old_text:
        return False
    if protect_empty and not text.strip() and old_text.strip():
        raise RuntimeError("%s 的结果为空，原文件非空：拒绝覆盖" % path)
    write_atomic(path, text, fsync=fsync)
    return True


def atomic_json(path: str, payload: Any, *, sort_keys: bool = False,
                skip_if_same: bool = False, fsync: bool = False) -> bool:
    """原子写 JSON（UTF-8、两空格缩进、结尾换行），返回是否真的写了。

    `sort_keys=True` 给归档类产物：字段顺序稳定，diff 才有意义。
    `skip_if_same=True` 给轮询型写入：内容没变不刷 mtime。
    """
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=sort_keys) + "\n"
    if skip_if_same:
        return write_if_changed(path, text, fsync=fsync)
    write_atomic(path, text, fsync=fsync)
    return True


def write_bytes_atomic(path: str, data: bytes, *, fsync: bool = False) -> None:
    """原子写二进制文件（同目录 temp + os.replace；异常时清理 temp）。"""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=TMP_PREFIX, suffix=TMP_SUFFIX, dir=directory)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            if fsync:
                handle.flush()
                os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: str, default: Optional[Any] = None) -> Any:
    """读 JSON；文件缺失、空路径或内容损坏时返回 default（不抛异常）。"""
    if not path:
        return default
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default
