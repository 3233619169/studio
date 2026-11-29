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

import contextvars
import json
import os
import tempfile
from dataclasses import dataclass
from typing import Any, Optional

from filelock import FileLock

# 临时文件落在目标同目录（跨盘 rename 不是原子操作），前缀带点避免被资产扫描当成产物。
TMP_PREFIX = ".tmp-"
TMP_SUFFIX = ".swap"


@dataclass
class _StagedWrite:
    path: str
    temp_path: str
    previous: Optional[bytes]
    previous_stat: Optional[os.stat_result] = None
    replaced: bool = False


_CURRENT_TRANSACTION: contextvars.ContextVar[Optional["ArtifactTransaction"]] = contextvars.ContextVar(
    "studio_artifact_transaction", default=None
)


class ArtifactTransaction:
    """将同一项目的多次 ``fsio`` 写入作为一次可回滚发布。

    写入先落在目标同目录的临时文件；``flush`` 后才逐个 ``os.replace``。
    已替换文件保留原字节，后续 manifest/派生文件生成或替换失败时逆序恢复。
    ``watch`` 用于仍由旧模块直接写盘的运行时状态文件，纳入同一回滚边界。
    项目锁串行化服务发布；线程通过 ContextVar 隔离，异步任务不会串用事务。
    """

    def __init__(self, project: Optional[str] = None, *, lock_name: str = "artifact-publish"):
        self.project = os.path.realpath(os.path.abspath(project)) if project else ""
        self._lock = FileLock(
            os.path.join(self.project, ".studio", "locks", f"{lock_name}.lock"), timeout=30.0
        ) if self.project else None
        self._writes: dict[str, _StagedWrite] = {}
        self._watched: dict[str, tuple[Optional[bytes], Optional[os.stat_result]]] = {}
        self._created_dirs: list[str] = []
        self._finished = False

    def __enter__(self) -> "ArtifactTransaction":
        if _CURRENT_TRANSACTION.get() is not None:
            raise RuntimeError("nested artifact transactions are not supported")
        if self._lock is not None:
            os.makedirs(os.path.dirname(self._lock.lock_file), exist_ok=True)
            self._lock.acquire()
        self._token = _CURRENT_TRANSACTION.set(self)
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        try:
            if exc_type is None:
                try:
                    self.flush()
                except BaseException:
                    self.rollback()
                    raise
            else:
                self.rollback()
        finally:
            _CURRENT_TRANSACTION.reset(self._token)
            self._finished = True
            self._cleanup_temps()
            if self._lock is not None:
                self._lock.release()
        return False

    def _ensure_directory(self, directory: str) -> None:
        missing = []
        current = directory
        while current and not os.path.isdir(current):
            missing.append(current)
            parent = os.path.dirname(current)
            if parent == current:
                break
            current = parent
        os.makedirs(directory, exist_ok=True)
        self._created_dirs.extend(reversed(missing))

    @staticmethod
    def _read_previous(path: str) -> tuple[Optional[bytes], Optional[os.stat_result]]:
        try:
            previous_stat = os.stat(path)
            with open(path, "rb") as handle:
                return handle.read(), previous_stat
        except FileNotFoundError:
            return None, None

    def _stage(self, path: str, data: bytes, *, fsync: bool) -> None:
        if self._finished:
            raise RuntimeError("artifact transaction is already closed")
        path = os.path.abspath(path)
        existing = self._writes.get(path)
        if existing is not None:
            if existing.replaced:
                raise RuntimeError(f"cannot restage replaced artifact: {path}")
            try:
                os.unlink(existing.temp_path)
            except OSError:
                pass
        directory = os.path.dirname(path)
        self._ensure_directory(directory)
        fd, tmp = tempfile.mkstemp(prefix=TMP_PREFIX, suffix=TMP_SUFFIX, dir=directory)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            if fsync:
                handle.flush()
                os.fsync(handle.fileno())
        previous, previous_stat = (
            (existing.previous, existing.previous_stat)
            if existing is not None else self._read_previous(path)
        )
        self._writes[path] = _StagedWrite(
            path=path,
            temp_path=tmp,
            previous=previous,
            previous_stat=previous_stat,
        )

    def stage_text(self, path: str, text: str, *, fsync: bool = False) -> None:
        self._stage(path, text.encode("utf-8"), fsync=fsync)

    def stage_bytes(self, path: str, data: bytes, *, fsync: bool = False) -> None:
        self._stage(path, data, fsync=fsync)

    def watch(self, path: str) -> None:
        """记录旧模块直接写入的文件，失败时恢复其原字节。"""
        path = os.path.abspath(path)
        self._watched.setdefault(path, self._read_previous(path))

    def flush(self) -> None:
        for item in self._writes.values():
            if item.replaced:
                continue
            os.replace(item.temp_path, item.path)
            item.replaced = True
            item.temp_path = ""

    def rollback(self) -> None:
        failures: list[str] = []
        for item in reversed(list(self._writes.values())):
            if not item.replaced:
                continue
            try:
                if item.previous is None:
                    try:
                        os.unlink(item.path)
                    except FileNotFoundError:
                        pass
                else:
                    self._restore(item.path, item.previous, item.previous_stat)
                item.replaced = False
            except OSError as exc:
                failures.append(f"{item.path}: {exc}")
        for path, (previous, previous_stat) in reversed(list(self._watched.items())):
            try:
                if previous is None:
                    try:
                        os.unlink(path)
                    except FileNotFoundError:
                        pass
                else:
                    self._restore(path, previous, previous_stat)
            except OSError as exc:
                failures.append(f"{path}: {exc}")
        for directory in reversed(self._created_dirs):
            try:
                os.rmdir(directory)
            except OSError:
                pass
        if failures:
            raise OSError("artifact rollback failed: " + "；".join(failures))

    @staticmethod
    def _restore(path: str, previous: bytes, previous_stat: Optional[os.stat_result]) -> None:
        directory = os.path.dirname(path)
        fd, tmp = tempfile.mkstemp(prefix=TMP_PREFIX, suffix=TMP_SUFFIX + ".restore", dir=directory)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(previous)
            try:
                os.replace(tmp, path)
            except OSError:
                # 恢复路径也不能被故障注入卡死：优先 replace，失败时退到 rename。
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    pass
                os.rename(tmp, path)
            if previous_stat is not None:
                os.chmod(path, previous_stat.st_mode)
                os.utime(path, ns=(previous_stat.st_atime_ns, previous_stat.st_mtime_ns))
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def _cleanup_temps(self) -> None:
        for item in self._writes.values():
            if item.temp_path:
                try:
                    os.unlink(item.temp_path)
                except OSError:
                    pass


def transaction(project: Optional[str] = None, *, lock_name: str = "artifact-publish") -> ArtifactTransaction:
    """项目产物发布事务；退出时自动提交，异常时整体回滚。"""
    return ArtifactTransaction(project, lock_name=lock_name)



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
    transaction = _CURRENT_TRANSACTION.get()
    if transaction is not None:
        transaction.stage_text(path, text, fsync=fsync)
        return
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
    transaction = _CURRENT_TRANSACTION.get()
    if transaction is not None:
        transaction.stage_bytes(path, data, fsync=fsync)
        return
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
