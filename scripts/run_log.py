#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""run_log.py — 一次生成过程的运行记录（思考与正文）落盘内核。

职责（C-RUN-LOG@1）：
- 规定记录目录/文件布局，按「剧目 + 集 + 链路」归档；
- 事件按到达顺序追加到 JSONL，元信息原子替换；
- 提供最新记录读取（`latest_run`）与启动恢复（`recover_running`）；
- 每（剧目, 集, 链路）只保留最近 1 次成功 + 最近 1 次未成功；
- 超条数/超字节时截断，只保留生命周期事件。

本模块不认识 SSE、不解析业务事件、不参与生成成败判断。任何磁盘异常都在
内部吞掉并只打一条进程级警告：记录失败绝不能让生成失败。

文件布局：
    <project>/.studio/run-logs/ep-007/script_draft/
        20261105T020304Z-ab12cd34.json     元信息（原子写）
        20261105T020304Z-ab12cd34.jsonl    事件，每行一条
"""

from __future__ import annotations

import glob
import json
import math
import os
import queue
import sys
import threading
import time
import uuid
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

KINDS = ("script_draft", "storyboard", "asset_extract")
STATUSES = ("running", "done", "failed", "cancelled", "interrupted")
SUCCESS_STATUSES = frozenset({"done"})
FAILURE_STATUSES = frozenset({"failed", "cancelled", "interrupted"})
MAX_EVENTS = 1500              # 单次运行最多 1500 条事件
MAX_EVENT_BYTES = 64 * 1024    # 单条事件序列化后上限
MAX_LOG_BYTES = 3 * 1024 * 1024  # 单次运行事件文件上限
MAX_QUEUE_EVENTS = 512         # 写线程队列容量（满了丢事件并标记 truncated，绝不阻塞）
LIFECYCLE_EVENTS = frozenset({"request_started", "request_finished", "error", "cancelled", "done"})

KIND_LABELS = {
    "script_draft": "写剧本",
    "storyboard": "出分镜",
    "asset_extract": "资产提取",
}

INTERRUPTED_NOTE = "服务在运行结束前退出；已保留已写入内容"
META_VERSION = 1

# 元信息读写与保留清理共用的模块锁：避免「边删边读」拿到半份记录。
_LOCK = threading.RLock()
_WARNED = [False]


def _now() -> float:
    return time.time()


def _warn_once(message: str) -> None:
    """进程级只警告一次，避免事件写入失败时刷屏。"""
    if _WARNED[0]:
        return
    _WARNED[0] = True
    try:
        sys.stderr.write("[WARN] 运行记录写入失败，生成继续：%s\n" % message)
    except Exception:
        pass


def _validate(ep: Any, kind: Any) -> Tuple[int, str]:
    if isinstance(ep, bool):
        raise ValueError("集号必须是正整数")
    try:
        ep_value = int(ep)
    except (TypeError, ValueError):
        raise ValueError("集号必须是正整数")
    if ep_value < 1:
        raise ValueError("集号必须是正整数")
    kind_value = str(kind or "")
    if kind_value not in KINDS:
        raise ValueError("链路必须是 script_draft、storyboard 或 asset_extract 之一")
    return ep_value, kind_value


def log_root(project: str) -> str:
    """剧目内运行记录的根目录；不创建目录。"""
    return os.path.join(os.path.abspath(str(project or ".")), ".studio", "run-logs")


def _kind_dir(project: str, ep: int, kind: str) -> str:
    return os.path.join(log_root(project), "ep-%03d" % int(ep), str(kind))


def _new_run_id(now: float) -> str:
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now))
    return "%s-%s" % (stamp, uuid.uuid4().hex[:8])


def _write_meta(path: str, payload: Mapping[str, Any]) -> None:
    """元信息原子写：一次成型，避免读到半份状态。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8", newline="\n") as stream:
        json.dump(dict(payload), stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def _coerce_number(value: Any) -> Optional[float]:
    """把时间字段归一成有限浮点；缺失/布尔/非数/NaN/inf 一律 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _valid_run_id(run_id: Any) -> bool:
    """run_id 只允许 UTC 时间 + 短哈希（[0-9A-Za-z-]），防止删到目录外。"""
    text = str(run_id or "")
    return bool(text) and all(ch.isalnum() or ch == "-" for ch in text) and text.isascii()


def _read_meta(path: str) -> Optional[Dict[str, Any]]:
    """读元信息；缺失/损坏/形状不对一律返回 None（跳过，不抛异常）。

    `started_at` 必须存在且可转成有限数值：它决定「最新记录」与保留槽位，
    非法值直接按损坏记录跳过，避免回放与清理在排序时抛错。
    """
    try:
        with open(path, "r", encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    if not isinstance(data.get("run_id"), str) or not data.get("run_id"):
        return None
    if not _valid_run_id(data.get("run_id")):
        return None
    if data.get("kind") not in KINDS:
        return None
    started_at = _coerce_number(data.get("started_at"))
    if started_at is None:
        return None
    data["started_at"] = started_at
    for key in ("finished_at", "updated_at"):
        if key in data:
            data[key] = _coerce_number(data[key])
    return data


def _iter_metas(project: str, ep: int, kind: str) -> List[Dict[str, Any]]:
    """当前（剧目, 集, 链路）下全部可解析的元信息，按 started_at 升序。"""
    directory = _kind_dir(project, ep, kind)
    metas: List[Dict[str, Any]] = []
    try:
        paths = sorted(glob.glob(os.path.join(directory, "*.json")))
    except OSError:
        return metas
    for path in paths:
        meta = _read_meta(path)
        if meta is not None:
            metas.append(meta)
    try:
        metas.sort(key=lambda item: (float(item.get("started_at") or 0.0),
                                     str(item.get("run_id") or "")))
    except (TypeError, ValueError):
        # 理论上 _read_meta 已过滤，这里只做最后一道防线：排序失败不能拖垮回放。
        metas.sort(key=lambda item: str(item.get("run_id") or ""))
    return metas


def _delete_run(project: str, ep: int, kind: str, run_id: str) -> None:
    """删除一份记录的两个文件；文件已不存在视为成功。"""
    directory = _kind_dir(project, ep, kind)
    for suffix in (".json", ".jsonl"):
        try:
            os.remove(os.path.join(directory, run_id + suffix))
        except FileNotFoundError:
            pass
        except OSError as error:
            _warn_once("删除旧记录失败：%s" % error)


def _retention_cleanup(project: str, ep: int, kind: str,
                       protect: Optional[Set[str]] = None) -> List[str]:
    """按「最新成功 + 最新未成功」保留；`running` 与 protect 永不删除。

    幂等：同一状态重复调用结果一致；只扫当前 (剧目, 集, 链路) 目录，
    不会误删其它集、其它链路或其它剧目的记录。
    """
    keep: Set[str] = set(protect or ())
    removed: List[str] = []
    with _LOCK:
        metas = _iter_metas(project, ep, kind)
        done = [m for m in metas if m.get("status") in SUCCESS_STATUSES]
        failed = [m for m in metas if m.get("status") in FAILURE_STATUSES]
        if done:
            keep.add(str(done[-1].get("run_id")))
        if failed:
            keep.add(str(failed[-1].get("run_id")))
        for meta in metas:
            run_id = str(meta.get("run_id") or "")
            if not run_id or run_id in keep:
                continue
            if meta.get("status") == "running":
                continue
            _delete_run(project, ep, kind, run_id)
            removed.append(run_id)
    return removed


def _mark_running_interrupted(project: str, ep: int, kind: str) -> int:
    """把同键遗留的 running 归一为 interrupted（同进程内旧运行不可能还在跑）。"""
    changed = 0
    with _LOCK:
        for meta in _iter_metas(project, ep, kind):
            if meta.get("status") != "running":
                continue
            run_id = str(meta.get("run_id") or "")
            path = os.path.join(_kind_dir(project, ep, kind), run_id + ".json")
            now = _now()
            meta["status"] = "interrupted"
            meta["finished_at"] = now
            meta["note"] = INTERRUPTED_NOTE
            try:
                _write_meta(path, meta)
            except OSError as error:
                _warn_once("改写中断记录失败：%s" % error)
                continue
            changed += 1
        if changed:
            _retention_cleanup(project, ep, kind)
    return changed


class RunLogWriter:
    """一次运行的写入器：事件入有界队列，守护线程顺序落盘。

    - `emit` 永不抛异常（队列满、序列化失败、磁盘错误都内部吞掉，置 truncated）；
    - `finish` 幂等，首次生效；只接受 done/failed/cancelled/interrupted；
    - `close` 等待后台排空（默认 3 秒），超时不抛异常。
    """

    def __init__(self, project: str, ep: int, kind: str, *, run_id: str,
                 label: str = "", model: str = "", request_id: str = "",
                 started_at: float = 0.0, broken: bool = False) -> None:
        self.run_id = run_id
        self._started_at = float(started_at or 0.0)
        self._project = project
        self._ep = ep
        self._kind = kind
        self._meta_path = os.path.join(_kind_dir(project, ep, kind), run_id + ".json")
        self._events_path = os.path.join(_kind_dir(project, ep, kind), run_id + ".jsonl")
        self._label = label
        self._model = model
        self._request_id = request_id
        self._lock = threading.RLock()
        self._queue: "queue.Queue[Optional[str]]" = queue.Queue(maxsize=MAX_QUEUE_EVENTS)
        self._thread: Optional[threading.Thread] = None
        self._broken = bool(broken)
        self._finished = False
        self._finish_status = ""
        self._finish_note = ""
        self._finalized = False
        self._stop_requested = False
        self._truncated = False
        self._sequence = 0
        self._accepted = 0
        self._bytes = 0
        if not self._broken:
            self._thread = threading.Thread(
                target=self._drain, name="run-log-%s" % run_id, daemon=True)
            try:
                self._thread.start()
            except Exception as error:   # 线程起不来也绝不能影响生成
                self._broken = True
                _warn_once("启动记录线程失败：%s" % error)

    # ───────────────────────── 写入 ─────────────────────────

    def emit(self, event: str, data: Optional[Mapping[str, Any]] = None) -> None:
        """记录一条事件（先记录后回传）；任何情况下都不抛异常。"""
        if self._broken:
            return
        try:
            with self._lock:
                if self._finished or self._stop_requested:
                    return
                event_name = str(event or "")
                payload: Dict[str, Any] = dict(data) if isinstance(data, Mapping) else {}
                if self._truncated and event_name not in LIFECYCLE_EVENTS:
                    return
                sequence = self._sequence + 1
                text = payload.get("text")
                record: Dict[str, Any] = {
                    "sequence": sequence,
                    "run_id": self.run_id,
                    "kind": self._kind,
                    "ep": self._ep,
                    "event": event_name,
                    "stage": payload.get("stage") if isinstance(payload.get("stage"), str) else "",
                }
                if isinstance(text, str):
                    record["text"] = text
                record["data"] = payload
                record["ts"] = _now()
                try:
                    line = json.dumps(record, ensure_ascii=False,
                                      separators=(",", ":")) + "\n"
                except (TypeError, ValueError):
                    self._truncated = True
                    return
                size = len(line.encode("utf-8"))
                if size > MAX_EVENT_BYTES:
                    self._truncated = True
                    return
                if self._bytes + size > MAX_LOG_BYTES:
                    self._truncated = True
                    return
                if not self._truncated and sequence > MAX_EVENTS:
                    self._truncated = True
                    return
                try:
                    self._queue.put_nowait(line)
                except queue.Full:
                    self._truncated = True
                    return
                self._sequence = sequence
                self._accepted += 1
                self._bytes += size
        except Exception as error:   # 记录通道失败不能影响生成主流程
            _warn_once(str(error))

    def finish(self, status: str = "done", note: str = "") -> None:
        """收尾（幂等）：首次生效；非法状态按 failed 处理。"""
        if self._broken:
            return
        with self._lock:
            if self._finished:
                return
            self._finished = True
            self._finish_status = status if status in ("done", "failed", "cancelled", "interrupted") else "failed"
            self._finish_note = str(note or "")
        try:
            self._queue.put_nowait(None)   # 让写线程写完剩余事件后收尾
        except queue.Full:
            # 队列满时由写线程的空闲轮询检测 _finished 并收尾。
            pass

    def close(self, timeout: float = 3.0) -> None:
        """等待后台排空；超时不抛异常，剩余事件可能丢失并置 truncated。"""
        if self._broken:
            return
        with self._lock:
            self._stop_requested = True
        thread = self._thread
        if thread is None:
            return
        try:
            thread.join(timeout)
        except Exception:
            return
        if thread.is_alive():
            self._truncated = True
            _warn_once("记录收尾超时，剩余输出可能未落盘")

    # ───────────────────────── 后台线程 ─────────────────────────

    def _drain(self) -> None:
        while True:
            try:
                line = self._queue.get(timeout=0.05)
            except queue.Empty:
                with self._lock:
                    if self._finished or self._stop_requested:
                        break
                continue
            if line is None:
                break
            self._write_line(line)
        self._finalize()

    def _write_line(self, line: str) -> None:
        try:
            os.makedirs(os.path.dirname(self._events_path), exist_ok=True)
            with open(self._events_path, "a", encoding="utf-8", newline="\n") as stream:
                stream.write(line)
                stream.flush()
        except OSError as error:
            self._truncated = True
            _warn_once(str(error))

    def _finalize(self) -> None:
        with self._lock:
            if self._finalized:
                return
            self._finalized = True
            meta = {
                "version": META_VERSION,
                "run_id": self.run_id,
                "kind": self._kind,
                "ep": self._ep,
                "project": os.path.basename(os.path.abspath(self._project)),
                "label": self._label,
                "model": self._model,
                "request_id": self._request_id,
                "status": self._finish_status if self._finished else "running",
                "started_at": self._started_at,
                "finished_at": _now() if self._finished else None,
                "event_count": self._accepted,
                "last_sequence": self._sequence,
                "truncated": bool(self._truncated),
                "note": self._finish_note if self._finished else "",
            }
        try:
            _write_meta(self._meta_path, meta)
        except OSError as error:
            _warn_once(str(error))
            return
        if self._finished:
            _retention_cleanup(self._project, self._ep, self._kind,
                               protect={self.run_id})



def start_run(project: str, ep: int, kind: str, *,
              label: str = "", model: str = "",
              request_id: str = "") -> RunLogWriter:
    """开启一次运行记录：同步写初始元信息，随后事件在后台落盘。

    参数非法抛 `ValueError`（不创建目录）；磁盘失败不抛异常，返回一个
    空写入器（生成照常继续）。
    """
    ep_value, kind_value = _validate(ep, kind)
    project_value = os.path.abspath(str(project or "."))
    now = _now()
    run_id = _new_run_id(now)
    # 同键遗留 running 先归一为 interrupted：同进程内不可能还有旧运行在写。
    _mark_running_interrupted(project_value, ep_value, kind_value)
    writer = RunLogWriter(project_value, ep_value, kind_value, run_id=run_id,
                          label=str(label or KIND_LABELS[kind_value]),
                          model=str(model or ""), request_id=str(request_id or ""),
                          started_at=now)
    meta = {
        "version": META_VERSION,
        "run_id": run_id,
        "kind": kind_value,
        "ep": ep_value,
        "project": os.path.basename(project_value),
        "label": str(label or KIND_LABELS[kind_value]),
        "model": str(model or ""),
        "request_id": str(request_id or ""),
        "status": "running",
        "started_at": now,
        "finished_at": None,
        "event_count": 0,
        "last_sequence": 0,
        "truncated": False,
        "note": "",
    }
    try:
        _write_meta(writer._meta_path, meta)
    except OSError as error:
        _warn_once("创建记录失败：%s" % error)
        writer._broken = True
        # 元信息都没写成：停止后台线程，避免留下空转的守护线程。
        writer._stop_requested = True
    return writer


def latest_run(project: str, ep: int, kind: str,
               after: int = 0) -> Optional[Dict[str, Any]]:
    """读取同集同链路中 started_at 最大的一份记录；没有则返回 None。

    `after` 只保留 `sequence > after` 的事件；损坏元信息/损坏行跳过。
    """
    ep_value, kind_value = _validate(ep, kind)
    try:
        after_value = max(0, int(after or 0))
    except (TypeError, ValueError):
        after_value = 0
    try:
        with _LOCK:
            metas = _iter_metas(project, ep_value, kind_value)
            if not metas:
                return None
            meta = metas[-1]
            events_path = os.path.join(
                _kind_dir(project, ep_value, kind_value),
                str(meta.get("run_id") or "") + ".jsonl")
            events: List[Dict[str, Any]] = []
            try:
                with open(events_path, "r", encoding="utf-8") as stream:
                    for line in stream:
                        if not line.strip():
                            continue
                        try:
                            event = json.loads(line)
                        except ValueError:
                            continue
                        if not isinstance(event, dict):
                            continue
                        try:
                            sequence = int(event.get("sequence") or 0)
                        except (TypeError, ValueError):
                            continue
                        if sequence > after_value:
                            events.append(event)
            except FileNotFoundError:
                events = []
            except OSError as error:
                _warn_once("读取记录失败：%s" % error)
                events = []
            events.sort(key=lambda item: int(item.get("sequence") or 0))
            return {"run": meta, "events": events}
    except Exception as error:
        # 回放接口与清理都依赖这里：任何异常只警告并当作「没有记录」。
        _warn_once("读取最新运行记录失败：%s" % error)
        return None


def recover_running(workspace_root: str) -> int:
    """把上次进程遗留的进行中记录标记为「运行中断」，并按保留策略清理。

    扫描两种布局：
    - `<root>/projects/<剧目>/.studio/run-logs/...`（常规工作区）；
    - `<root>/.studio/run-logs/...`（工作区根本身就是剧目）。

    返回处理条数；损坏文件跳过，任何异常都不上抛（单个坏记录不能拖垮启动）。
    """
    root = os.path.abspath(str(workspace_root or "."))
    patterns = (
        os.path.join(root, "projects", "*", ".studio", "run-logs", "*", "*", "*.json"),
        os.path.join(root, ".studio", "run-logs", "*", "*", "*.json"),
    )
    paths: List[str] = []
    for pattern in patterns:
        try:
            paths.extend(glob.glob(pattern))
        except OSError:
            continue
    recovered = 0
    keys: Set[Tuple[str, int, str]] = set()
    try:
        for path in paths:
            meta = _read_meta(path)
            if meta is None or meta.get("status") != "running":
                continue
            try:
                ep_value = int(meta.get("ep"))
            except (TypeError, ValueError):
                continue
            kind_value = str(meta.get("kind") or "")
            if ep_value < 1 or kind_value not in KINDS:
                continue
            # <project>/.studio/run-logs/ep-XXX/<kind>/<run_id>.json
            project = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.dirname(os.path.abspath(path))))))
            meta["status"] = "interrupted"
            meta["finished_at"] = _now()
            meta["note"] = INTERRUPTED_NOTE
            try:
                with _LOCK:
                    _write_meta(path, meta)
            except OSError as error:
                _warn_once("恢复中断记录失败：%s" % error)
                continue
            recovered += 1
            keys.add((project, ep_value, kind_value))
        for project, ep_value, kind_value in keys:
            _retention_cleanup(project, ep_value, kind_value)
    except Exception as error:      # 启动路径的最后一道防线
        _warn_once("启动恢复运行记录失败：%s" % error)
    return recovered


# ───────────────────────────── 自检（离线，零模型调用） ─────────────────────────────

def self_test() -> int:
    import tempfile

    global MAX_EVENTS
    original_max_events = MAX_EVENTS
    try:
        with tempfile.TemporaryDirectory(prefix="run-log-selftest-") as project:
            writer = start_run(project, 1, "script_draft", label="写剧本",
                               model="fake-model", request_id="rid-1")
            writer.emit("request_started", {"stage": "script_draft", "label": "写剧本"})
            writer.emit("thinking", {"stage": "script_draft", "text": "想一下"})
            writer.emit("log", {"stage": "script_draft", "text": "正文"})
            writer.finish("done")
            writer.close()

            record = latest_run(project, 1, "script_draft")
            assert record is not None, "记录应当能读回"
            assert record["run"]["status"] == "done", record["run"]
            assert record["run"]["event_count"] == 3, record["run"]
            assert [e["sequence"] for e in record["events"]] == [1, 2, 3]
            assert record["events"][1]["text"] == "想一下"
            assert record["events"][1]["data"] == {"stage": "script_draft", "text": "想一下"}
            assert latest_run(project, 1, "script_draft", after=2)["events"][0]["sequence"] == 3

            # finish 幂等 + 三成功三失败只留最新各一份
            for index in range(3):
                item = start_run(project, 2, "storyboard", label="出分镜")
                item.emit("log", {"stage": "storyboard", "text": "第 %d 次" % index})
                item.finish("done")
                item.close()
            for index in range(3):
                item = start_run(project, 2, "storyboard", label="出分镜")
                item.emit("log", {"stage": "storyboard", "text": "失败 %d" % index})
                item.finish("failed", note="没通过校验")
                item.close()
            running = start_run(project, 2, "storyboard", label="出分镜")
            running.emit("thinking", {"stage": "storyboard", "text": "还在跑"})
            metas = _iter_metas(os.path.abspath(project), 2, "storyboard")
            statuses = sorted(m["status"] for m in metas)
            assert statuses == ["done", "failed", "running"], statuses
            # 重复清理结果一致
            before = sorted(m["run_id"] for m in _iter_metas(os.path.abspath(project), 2, "storyboard"))
            _retention_cleanup(os.path.abspath(project), 2, "storyboard")
            after = sorted(m["run_id"] for m in _iter_metas(os.path.abspath(project), 2, "storyboard"))
            assert before == after
            running.close()          # 未 finish：元信息保持 running，仅停止后台线程

            # 截断：条数上限后只写生命周期事件
            MAX_EVENTS = 3
            limited = start_run(project, 3, "asset_extract", label="资产提取")
            for _ in range(6):
                limited.emit("text", {"stage": "asset_extract", "text": "内容"})
            limited.emit("request_finished", {"stage": "asset_extract", "ok": True})
            limited.emit("done", {"stage": "asset_extract"})
            limited.finish("done")
            limited.close()
            limited_record = latest_run(project, 3, "asset_extract")
            assert limited_record["run"]["truncated"] is True, limited_record["run"]
            names = [e["event"] for e in limited_record["events"]]
            assert names[:3] == ["text", "text", "text"], names
            assert "done" in names, names

            # 写入失败不抛异常
            blocked = os.path.join(project, "blocked")
            with open(blocked, "w", encoding="utf-8") as stream:
                stream.write("x")
            broken = start_run(os.path.join(blocked, "child"), 1, "script_draft")
            broken.emit("log", {"stage": "script_draft", "text": "写不进去"})
            broken.finish("failed")
            broken.close()

            # 恢复：两处遗留 running（第 2 集的进行中记录 + 第 4 集写到一半）→ interrupted
            crashed = start_run(project, 4, "script_draft", label="写剧本")
            crashed.emit("thinking", {"stage": "script_draft", "text": "写到一半"})
            workspace = os.path.join(project, "ws")
            os.makedirs(os.path.join(workspace, "projects"), exist_ok=True)
            moved_project = os.path.join(workspace, "projects", "drama")
            import shutil
            shutil.move(os.path.join(project, ".studio"), os.path.join(moved_project, ".studio"))
            assert recover_running(workspace) == 2
            recovered = latest_run(moved_project, 4, "script_draft")
            assert recovered["run"]["status"] == "interrupted", recovered["run"]
            assert INTERRUPTED_NOTE in recovered["run"]["note"]
        print("✓ run_log.py 自检通过")
        return 0
    finally:
        MAX_EVENTS = original_max_events


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        sys.exit(self_test())
    print("run_log 模块就绪")