#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""task_tracker.py — 进程内模型调用任务台账（大模型 / 生图 / 视频 / 配音）。

studio_server 是多线程 HTTP 服务，所有读写都用锁保护。
任务只驻留内存，不落盘、不记录密钥与完整提示词。
"""

from __future__ import annotations

import itertools
import json
import os
import sys
import threading
import time
from typing import Any, Dict, List, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

_LOCK = threading.RLock()
_TASKS: Dict[str, Dict[str, Any]] = {}
_ORDER: List[str] = []
_SEQ = itertools.count(1)
MAX_TASKS = 300

# ───────────────────────── 台账持久化（C-TASK-LEDGER@1） ─────────────────────────
# 只在 configure_store(path) 之后启用；未配置时所有写盘都是空操作，
# 既有单测与内存语义完全不变。
_STORE_PATH: Optional[str] = None
_STORE_LINES = 0
_STORE_WARNED = False
STORE_VERSION = 1
# 只落内存任务的核心字段；elapsed/kind_label/status_label 一律读取时派生。
STORE_TASK_FIELDS = (
    "id", "kind", "title", "detail", "model", "status", "progress", "done",
    "total", "note", "error", "meta", "started_at", "updated_at", "finished_at",
)
RESTART_CANCEL_NOTE = "服务重启，任务中断"

KIND_LABELS = {
    "llm": "大模型",
    "image": "生图",
    "video": "视频",
    "audio": "配音",
    "system": "系统",
}
STATUS_LABELS = {
    "running": "进行中",
    "done": "完成",
    "error": "失败",
    "submitted": "已提交",
    "cancelled": "已取消",
    # 等待超时但上游可能仍在跑（钱已花）：既不判完成也不自动重投，只等人拿任务号去查
    "needs_query": "待查询",
}
TERMINAL_STATUSES = frozenset(("done", "error", "cancelled"))
KINDS = tuple(KIND_LABELS.keys())
# 看门狗在「长时间没有新输出」时写的运行期提示。成功收尾要把它清掉，
# 否则任务中心会出现「已完成但很久没输出」的自相矛盾展示。
IDLE_WARN_NOTE = "已超过 90 秒没有新输出"


def _now() -> float:
    return time.time()


def _as_float(value: Any, default: float) -> float:
    """把时间字段归一成有限浮点；缺失/布尔/非数/NaN/inf → default。"""
    if value is None or isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number in (float("inf"), float("-inf")):
        return default
    return number


# ───────────────────────── 费用估算（配置驱动，不内置任何单价） ─────────────────────────
# 单价只从「技能根目录」studio_config.json 的顶层 pricing 读：
#   llm_input_per_1k_tokens / llm_output_per_1k_tokens / image_per_piece /
#   tts_per_1k_chars / video_per_second
# 缺失或为 0 一律视为「未配置」→ 不写 cost_cny，cost.used 保持 None（不用 0 冒充）。
COST_PRECISION = 6
COST_SOURCE_PRICING = "pricing_table"


def _positive_price(value: Any) -> Optional[float]:
    """单价必须是有限真数且 > 0；缺失/0/负数/布尔/非数 → None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")) or number <= 0:
        return None
    return number


def _usage_amount(meta: Dict[str, Any], *keys: str) -> Optional[float]:
    """按顺序取第一个非负数值用量；0 是合法用量，缺失/非法才是 None。"""
    for key in keys:
        value = meta.get(key)
        if value is None or isinstance(value, bool):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number != number or number in (float("inf"), float("-inf")) or number < 0:
            continue
        return number
    return None


def pricing_table() -> Dict[str, Any]:
    """读技能根配置里的 pricing 表；读不到/不是 dict → 空表（即不计费）。

    只读配置文件，不写、不打印，也不会把 api_key 等其它键带出来。
    """
    try:
        import studio_config
        path = os.path.join(studio_config.get_skill_root(), studio_config.CONFIG_FILENAME)
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (ImportError, OSError, ValueError, TypeError):
        return {}
    pricing = data.get("pricing") if isinstance(data, dict) else None
    return dict(pricing) if isinstance(pricing, dict) else {}


def estimate_cost(kind: str, meta: Dict[str, Any], pricing: Dict[str, Any]) -> Optional[float]:
    """按 kind + 用量 + 单价换算金额（元）；任一必需项缺失就返回 None。"""
    if kind == "llm":
        price_in = _positive_price(pricing.get("llm_input_per_1k_tokens"))
        price_out = _positive_price(pricing.get("llm_output_per_1k_tokens"))
        if price_in is None or price_out is None:
            return None
        # 正常用量 + 被丢弃尝试的未结用量（瞬态重试/中断：上游可能已计费）。
        prompt = _usage_amount(meta, "prompt_tokens", "input_tokens")
        completion = _usage_amount(meta, "completion_tokens", "output_tokens")
        unsettled_in = _usage_amount(meta, "unsettled_prompt_tokens")
        unsettled_out = _usage_amount(meta, "unsettled_completion_tokens")
        if prompt is None and unsettled_in is None:
            return None
        if completion is None and unsettled_out is None:
            return None
        total_in = (prompt or 0.0) + (unsettled_in or 0.0)
        total_out = (completion or 0.0) + (unsettled_out or 0.0)
        if total_in <= 0 and total_out <= 0:
            return None
        return (total_in * price_in + total_out * price_out) / 1000.0
    if kind == "image":
        count = _usage_amount(meta, "count", "images")
        price = _positive_price(pricing.get("image_per_piece"))
        if not count or price is None:  # 0 张 = 没有成功产出，不算钱
            return None
        return count * price
    if kind == "audio":
        chars = _usage_amount(meta, "chars")
        price = _positive_price(pricing.get("tts_per_1k_chars"))
        if not chars or price is None:
            return None
        return chars * price / 1000.0
    if kind == "video":
        seconds = _usage_amount(meta, "duration", "seconds")
        price = _positive_price(pricing.get("video_per_second"))
        if not seconds or price is None:
            return None
        return seconds * price
    return None


def _apply_cost_locked(task: Dict[str, Any]) -> None:
    """成功任务按配置单价写 meta.cost_cny；未配置单价什么都不写。

    调用方已持锁。provider 侧真实账单（已存在的 cost_cny）优先，估算不覆盖。
    """
    if task.get("status") != "done":
        return
    meta = task.get("meta")
    if not isinstance(meta, dict):
        return
    existing = meta.get("cost_cny")
    if existing is not None and not isinstance(existing, bool):
        return
    cost = estimate_cost(str(task.get("kind") or ""), meta, pricing_table())
    if cost is None:
        return
    meta["cost_cny"] = round(float(cost), COST_PRECISION)
    meta["cost_source"] = COST_SOURCE_PRICING


def _warn_store_failure(error: Any) -> None:
    """台账写盘失败只记一条进程级警告，任务状态与返回值都不受影响。"""
    global _STORE_WARNED
    if _STORE_WARNED:
        return
    _STORE_WARNED = True
    try:
        sys.stderr.write("[WARN] 任务台账写入失败，任务照常执行：%s\n" % error)
    except Exception:
        pass


def _snapshot_of(task: Dict[str, Any]) -> Dict[str, Any]:
    """一行台账快照：只含核心字段，不落派生字段（elapsed/label）。"""
    snapshot = {key: task.get(key) for key in STORE_TASK_FIELDS}
    meta = task.get("meta")
    snapshot["meta"] = dict(meta) if isinstance(meta, dict) else {}
    return snapshot


def _tail_lines(path: str, limit: int) -> List[str]:
    """从文件尾部向前读最近 `limit` 行；读不到返回空列表（不抛异常）。"""
    try:
        with open(path, "rb") as stream:
            stream.seek(0, os.SEEK_END)
            end = stream.tell()
            data = b""
            block = 8192
            while end > 0 and data.count(b"\n") <= int(limit):
                step = min(block, end)
                end -= step
                stream.seek(end)
                data = stream.read(step) + data
    except OSError:
        return []
    try:
        lines = data.decode("utf-8", "replace").splitlines()
    except Exception:
        return []
    return lines[-int(limit):] if limit > 0 else []


def _store_lines() -> int:
    try:
        with open(_STORE_PATH, "rb") as stream:
            return sum(1 for _ in stream)
    except OSError:
        return 0


def _rewrite_locked() -> None:
    """把当前内存快照整份重写（原子替换）；失败不影响内存。"""
    if not _STORE_PATH:
        return
    global _STORE_LINES
    lines = []
    for tid in _ORDER:
        task = _TASKS.get(tid)
        if not task:
            continue
        try:
            lines.append(json.dumps(
                {"v": STORE_VERSION, "saved_at": _now(), "task": _snapshot_of(task)},
                ensure_ascii=False, separators=(",", ":"), default=str))
        except (TypeError, ValueError) as error:
            _warn_store_failure(error)
            continue
    temp = _STORE_PATH + ".tmp"
    try:
        directory = os.path.dirname(_STORE_PATH)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(temp, "w", encoding="utf-8", newline="\n") as stream:
            for line in lines:
                stream.write(line + "\n")
            stream.flush()
        os.replace(temp, _STORE_PATH)
        _STORE_LINES = len(lines)
    except OSError as error:
        _warn_store_failure(error)


def _append_locked(task: Dict[str, Any]) -> None:
    """追加一行完整快照（不 fsync，只 flush）；超过上限后压缩重写。"""
    if not _STORE_PATH:
        return
    global _STORE_LINES
    try:
        line = json.dumps(
            {"v": STORE_VERSION, "saved_at": _now(), "task": _snapshot_of(task)},
            ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError) as error:
        _warn_store_failure(error)
        return
    try:
        directory = os.path.dirname(_STORE_PATH)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(_STORE_PATH, "a", encoding="utf-8", newline="\n") as stream:
            stream.write(line + "\n")
            stream.flush()
        _STORE_LINES += 1
    except OSError as error:
        _warn_store_failure(error)
        return
    if _STORE_LINES > MAX_TASKS * 4:
        _rewrite_locked()


def _load_locked() -> int:
    """加载台账：同 id 取最后一行、running 归一为 cancelled、编号续接。

    返回合法任务条数。任何损坏行/损坏文件都跳过，不抛异常。
    """
    global _SEQ, _STORE_LINES
    _TASKS.clear()
    _ORDER.clear()
    _STORE_LINES = 0
    if not _STORE_PATH:
        return 0
    _STORE_LINES = _store_lines()
    lines = _tail_lines(_STORE_PATH, MAX_TASKS * 4)
    latest: Dict[str, Dict[str, Any]] = {}
    max_number = 0
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except (TypeError, ValueError):
            continue
        if not isinstance(record, dict):
            continue
        task = record.get("task")
        if not isinstance(task, dict):
            continue
        task_id = str(task.get("id") or "")
        if not task_id:
            continue
        latest[task_id] = dict(task)
        if task_id.startswith("T") and task_id[1:].isdigit():
            max_number = max(max_number, int(task_id[1:]))

    now = _now()
    for task in latest.values():
        meta = task.get("meta")
        task["meta"] = dict(meta) if isinstance(meta, dict) else {}
        task.setdefault("kind", "system")
        task.setdefault("title", KIND_LABELS.get(task.get("kind"), "任务"))
        task.setdefault("detail", "")
        task.setdefault("model", "")
        task.setdefault("progress", None)
        task.setdefault("done", 0)
        task.setdefault("total", None)
        task.setdefault("note", "")
        task.setdefault("error", "")
        task["started_at"] = _as_float(task.get("started_at"), 0.0)
        task["updated_at"] = _as_float(task.get("updated_at"), task["started_at"])
        # finished_at 允许为 null；非法值（字符串/NaN/inf）按 None 处理，
        # 避免任务中心读取时做时间相减直接抛错。
        finished_at = task.get("finished_at")
        task["finished_at"] = (None if finished_at is None
                               else _as_float(finished_at, 0.0) or None)
        if task.get("status") == "running":
            # 上次进程已经不在：不再当作进行中，也不允许继续显示「停止」。
            task["status"] = "cancelled"
            task["note"] = RESTART_CANCEL_NOTE
            task["error"] = ""
            task["finished_at"] = now
            task["updated_at"] = now
        if task.get("status") not in STATUS_LABELS:
            task["status"] = "cancelled"
    _TASKS.update(latest)
    _ORDER.extend(sorted(latest,
                         key=lambda tid: float(latest[tid].get("started_at") or 0.0)))
    _prune_locked()
    _SEQ = itertools.count(max_number + 1)
    return len(latest)


def configure_store(path: Optional[str]) -> int:
    """设置台账路径并立即加载；返回加载条数。传 None 关闭持久化（测试用）。"""
    global _STORE_PATH
    with _LOCK:
        if not path:
            _STORE_PATH = None
            return 0
        _STORE_PATH = os.path.abspath(str(path))
        loaded = _load_locked()
        # 加载后压缩一次：保证后续追加不会重复膨胀。
        _rewrite_locked()
        return loaded


def flush() -> None:
    """等待/完成当前挂起的写入（测试与关停用）；无配置时为空操作。"""
    if not _STORE_PATH:
        return


def store_path() -> Optional[str]:
    return _STORE_PATH


def _prune_locked() -> None:
    """超出上限时优先淘汰最旧的已结束任务，运行中的永不淘汰。"""
    while len(_ORDER) > MAX_TASKS:
        victim = None
        for tid in _ORDER:
            if _TASKS.get(tid, {}).get("status") in TERMINAL_STATUSES:
                victim = tid
                break
        if victim is None:
            return
        _ORDER.remove(victim)
        _TASKS.pop(victim, None)


def start(
    kind: str,
    title: str,
    detail: str = "",
    model: str = "",
    meta: Optional[Dict[str, Any]] = None,
    total: Optional[int] = None,
) -> str:
    kind = kind if kind in KINDS else "system"
    now = _now()
    with _LOCK:
        tid = f"T{next(_SEQ):04d}"
        _TASKS[tid] = {
            "id": tid,
            "kind": kind,
            "title": str(title or KIND_LABELS[kind]),
            "detail": str(detail or ""),
            "model": str(model or ""),
            "status": "running",
            "progress": 0.0 if total else None,
            "done": 0,
            "total": int(total) if total else None,
            "note": "",
            "error": "",
            "meta": dict(meta or {}),
            "started_at": now,
            "updated_at": now,
            "finished_at": None,
        }
        _ORDER.append(tid)
        _prune_locked()
        _append_locked(_TASKS[tid])
        return tid


def update(
    task_id: str,
    note: Optional[str] = None,
    done: Optional[int] = None,
    total: Optional[int] = None,
    model: Optional[str] = None,
    detail: Optional[str] = None,
    meta: Optional[Dict[str, Any]] = None,
    progress: Optional[float] = None,
) -> None:
    with _LOCK:
        task = _TASKS.get(task_id)
        if not task:
            return
        if task.get("status") in TERMINAL_STATUSES:
            return
        if note is not None:
            task["note"] = str(note)
        if model is not None:
            task["model"] = str(model)
        if detail is not None:
            task["detail"] = str(detail)
        if total is not None:
            task["total"] = int(total)
        if done is not None:
            task["done"] = int(done)
            if task.get("total"):
                task["progress"] = max(0.0, min(1.0, task["done"] / task["total"]))
        if progress is not None:
            task["progress"] = max(0.0, min(1.0, float(progress)))
        if meta:
            task["meta"].update(meta)
        task["updated_at"] = _now()
        _append_locked(task)


def touch(task_id: str) -> bool:
    """刷新「最后活动时间」（心跳），不改 note / progress。

    流式每收到一段模型输出就调一次：看门狗据此区分「模型还在吐字」与
    「真的没有数据了」。已结束任务返回 False，不会把终态任务重新喂活。
    """
    with _LOCK:
        task = _TASKS.get(task_id)
        if not task or task.get("status") in TERMINAL_STATUSES:
            return False
        task["updated_at"] = _now()
        return True


def touch_by_request(request_id: str) -> int:
    """按 request_id 刷新 running 的 llm 任务；返回刷新条数。

    LLM 任务由 ``siliconflow_client._task_start`` 创建，回调层拿不到 task_id，
    但请求的 request_id 同时写进了任务 meta 和取消令牌，用它定位最简单。
    """
    request_id = str(request_id or "").strip()
    if not request_id:
        return 0
    now = _now()
    changed = 0
    with _LOCK:
        for task in _TASKS.values():
            meta = task.get("meta") or {}
            if (task.get("kind") == "llm" and task.get("status") == "running"
                    and str(meta.get("request_id") or "") == request_id):
                task["updated_at"] = now
                changed += 1
    return changed


def set_note_no_touch(task_id: str, note: Optional[str]) -> bool:
    """只写提示，不刷新 ``updated_at``。

    看门狗用它写「疑似卡住」：若复用 ``update()``，提示本身会刷新最后活动时间，
    看门狗就会一直自己喂活自己。同一条提示重复写返回 False（不制造无意义改动）。
    """
    with _LOCK:
        task = _TASKS.get(task_id)
        if not task or task.get("status") in TERMINAL_STATUSES:
            return False
        text = str(note or "")
        if task.get("note") == text:
            return False
        task["note"] = text
        _append_locked(task)
        return True


def finish(
    task_id: str,
    status: str = "done",
    note: Optional[str] = None,
    error: str = "",
    meta: Optional[Dict[str, Any]] = None,
) -> None:
    if status not in STATUS_LABELS:
        status = "done"
    with _LOCK:
        task = _TASKS.get(task_id)
        if not task:
            return
        if task.get("status") in TERMINAL_STATUSES:
            return
        task["status"] = status
        if note is not None:
            task["note"] = str(note)
        elif status == "done" and str(task.get("note") or "").startswith(IDLE_WARN_NOTE):
            # 成功收尾：清掉看门狗运行期写的「疑似卡住」提示。调用方给了
            # 结果说明（note）时优先用结果说明；没给就置空，别把黄色提示
            # 留在已完成任务上。
            task["note"] = ""
        task["error"] = str(error or "")
        if status == "done":
            task["progress"] = 1.0
            if task.get("total"):
                task["done"] = task["total"]
        if meta:
            task["meta"].update(meta)
        task["finished_at"] = _now()
        task["updated_at"] = task["finished_at"]
        # 结算钩子放在 meta 落定之后：用量（tokens/张数/字符数/秒数）此时才齐。
        _apply_cost_locked(task)
        _append_locked(task)


def fail(task_id: str, error: Any) -> None:
    text = str(error) if error is not None else "未知错误"
    finish(task_id, status="error", error=text, note=text[:200])


def cancel_by_request(request_id: str, note: str = "已取消文本模型调用") -> int:
    """Mark active text-model ledger rows for one UI request as cancelled."""
    request_id = str(request_id or "")
    if not request_id:
        return 0
    now = _now()
    changed = 0
    with _LOCK:
        for task in _TASKS.values():
            meta = task.get("meta") or {}
            if (task.get("kind") == "llm" and task.get("status") == "running"
                    and str(meta.get("request_id") or "") == request_id):
                task["status"] = "cancelled"
                task["note"] = str(note)
                task["error"] = ""
                task["finished_at"] = now
                task["updated_at"] = now
                _append_locked(task)
                changed += 1
    return changed


def _serialize(task: Dict[str, Any], now: float) -> Dict[str, Any]:
    """读取快照：时间与 meta 都做归一，任何坏数据都不得让任务中心崩溃。"""
    out = dict(task)
    meta = task.get("meta")
    out["meta"] = dict(meta) if isinstance(meta, dict) else {}
    started = _as_float(task.get("started_at"), now)
    finished_raw = task.get("finished_at")
    finished = _as_float(finished_raw, now)
    if finished_raw is None or finished <= 0:
        finished = now
    out["elapsed"] = round(max(0.0, finished - started), 1)
    out["kind_label"] = KIND_LABELS.get(task.get("kind"), "任务")
    out["status_label"] = STATUS_LABELS.get(task.get("status"), task.get("status"))
    return out


def get_task(task_id: str) -> Optional[Dict[str, Any]]:
    """返回单个任务快照（含 elapsed / label）；不存在返回 None。"""
    now = _now()
    with _LOCK:
        task = _TASKS.get(task_id)
        return _serialize(task, now) if task else None


def running_tasks(kind: Optional[str] = None) -> List[Dict[str, Any]]:
    """running 任务快照，按 started_at 升序（看门狗扫描用）。"""
    now = _now()
    with _LOCK:
        rows = [
            _serialize(task, now)
            for task in _TASKS.values()
            if task.get("status") == "running" and (not kind or task.get("kind") == kind)
        ]
    rows.sort(key=lambda item: item.get("started_at", 0))
    return rows


def tasks_by_request(request_id: str, kind: Optional[str] = None) -> List[Dict[str, Any]]:
    """按 request_id 找任务（含已结束），按 started_at 升序。

    统一收尾需要拿到已进入终态的任务 meta 才能释放该集生成锁，
    所以这里不能只查 running。
    """
    request_id = str(request_id or "").strip()
    if not request_id:
        return []
    now = _now()
    with _LOCK:
        rows = []
        for task in _TASKS.values():
            meta = task.get("meta") or {}
            if str(meta.get("request_id") or "") != request_id:
                continue
            if kind and task.get("kind") != kind:
                continue
            rows.append(_serialize(task, now))
    rows.sort(key=lambda item: item.get("started_at", 0))
    return rows


def run_spend(run_id: str) -> Dict[str, Any]:
    """按 run_id 聚合花费：预算预占检查的对账口径（预占→执行→对账）。

    - ``settled_cny``：终态任务的实际金额——provider 侧写回的 cost_cny 优先，
      缺了按 usage+单价估算；两者都没有（如未配 pricing 表）不计，不猜钱。
    - ``running_est_cny``：在途任务按已有 usage 能算出的估算。请求没回到
      usage 阶段就是 0——在途账单还没回来，预占按「已确认的账」算。
    - ``unsettled_est_cny``：error/cancelled 任务按已知用量（含被丢弃尝试的
      ``unsettled_*_tokens``）估出的未结账。超时重试与中断意味着上游可能
      已计费——单独成桶进预算检查，既不漏算也不冒充实付。
    - 台账按 MAX_TASKS 淘汰最旧终态任务，长 run 的聚合值可能回退：预算
      闸门侧要拿 run.budget.spent_cny 的单调值兜底（见 studio_server）。
    """
    run_id = str(run_id or "").strip()
    if not run_id:
        return {"run_id": "", "settled_cny": 0.0, "running_est_cny": 0.0,
                "unsettled_est_cny": 0.0, "tasks": 0}
    now = _now()
    with _LOCK:
        rows = []
        for tid in _ORDER:
            task = _TASKS.get(tid)
            if not task:
                continue
            meta = task.get("meta") or {}
            owned = str(meta.get("run_id") or task.get("run_id") or "")
            if owned != run_id:
                continue
            rows.append(_serialize(task, now))
    pricing = pricing_table()
    settled = 0.0
    running_est = 0.0
    unsettled_est = 0.0
    count = 0
    for task in rows:
        meta = task.get("meta") or {}
        status = task.get("status")
        if status not in ("done", "running", "error", "cancelled"):
            continue
        count += 1
        if status == "done":
            cost = meta.get("cost_cny")
            if isinstance(cost, bool) or not isinstance(cost, (int, float)):
                cost = estimate_cost(str(task.get("kind") or ""), meta, pricing)
            if isinstance(cost, (int, float)) and not isinstance(cost, bool):
                settled += float(cost)
        elif status == "running":
            estimate = estimate_cost(str(task.get("kind") or ""), meta, pricing)
            if isinstance(estimate, (int, float)):
                running_est += float(estimate)
        else:
            # error / cancelled：按已知用量估未结账（不猜单价之外的数）。
            estimate = estimate_cost(str(task.get("kind") or ""), meta, pricing)
            if isinstance(estimate, (int, float)) and not isinstance(estimate, bool):
                unsettled_est += float(estimate)
    return {"run_id": run_id,
            "settled_cny": round(settled, COST_PRECISION),
            "running_est_cny": round(running_est, COST_PRECISION),
            "unsettled_est_cny": round(unsettled_est, COST_PRECISION),
            "tasks": count}


def _project_key(value: Any) -> str:
    """项目标识归一：剧目名、纯数字（如 "12"）、绝对/相对路径都收敛成同一键。

    任务的 ``meta.project`` 存的是剧目目录名（basename），前端可能传名字也可能
    传整个路径，所以先取 basename 再按大小写不敏感比较。
    """
    text = str(value or "").strip()
    if not text:
        return ""
    return os.path.basename(os.path.normpath(text)).lower()


def list_tasks(
    limit: Optional[int] = 200,
    kind: Optional[str] = None,
    project: Optional[str] = None,
    run_id: Optional[str] = None,
) -> Dict[str, Any]:
    """按需过滤任务；``limit=None`` 表示不裁剪（费用归集要全量，不能被 200 条截断）。

    ``limit`` 传正数时保持原有语义（0/None 之外的假值仍按 200 处理）。
    ``project`` 传值时只返回 ``meta.project`` 匹配的任务（项目名/路径均可）；
    不带 meta.project 的任务不匹配，缺省（不传）时行为不变。
    """
    want_project = _project_key(project)
    now = _now()
    want_run = str(run_id or "").strip()
    with _LOCK:
        tasks = []
        for tid in _ORDER:
            task = _TASKS.get(tid)
            if not task:
                continue
            if kind and task.get("kind") != kind:
                continue
            if want_project:
                if _project_key(task.get("meta", {}).get("project")) != want_project:
                    continue
            if want_run:
                owned = str(task.get("meta", {}).get("run_id") or task.get("run_id") or "")
                if owned != want_run:
                    continue
            tasks.append(_serialize(task, now))
        counts = {status: 0 for status in STATUS_LABELS}
        for t in tasks:
            status = t.get("status")
            if status in counts:
                counts[status] += 1
        tasks.sort(key=lambda t: (t.get("status") == "running",
                                  _as_float(t.get("started_at"), 0.0)), reverse=True)
        if limit is None:
            trimmed = tasks
        else:
            trimmed = tasks[: max(1, int(limit or 200))]
    return {
        "ok": True,
        "server_time": now,
        "running": counts["running"],
        "counts": counts,
        "tasks": trimmed,
    }


def clear_finished() -> int:
    with _LOCK:
        removed = 0
        for tid in list(_ORDER):
            if _TASKS.get(tid, {}).get("status") in TERMINAL_STATUSES:
                _ORDER.remove(tid)
                _TASKS.pop(tid, None)
                removed += 1
        if removed:
            _rewrite_locked()
        return removed


def reset() -> None:
    """仅测试使用；已配置台账时同时清空台账文件，避免下一次加载复活旧任务。"""
    global _SEQ
    with _LOCK:
        _TASKS.clear()
        _ORDER.clear()
        _SEQ = itertools.count(1)
        if _STORE_PATH:
            _rewrite_locked()


def self_test() -> int:
    import threading as _threading

    global MAX_TASKS

    configure_store(None)      # 自检只验证内存语义 + 临时台账，不碰真实工作区
    reset()
    t1 = start("llm", "大纲生成", detail="deepseek", model="deepseek-ai/DeepSeek-V3")
    t2 = start("image", "CHR-001 出图", meta={"code": "CHR-001", "batch_index": 1, "batch_total": 2})
    assert t1 != t2
    assert _TASKS[t1]["status"] == "running"
    finish(t1, note="完成")
    fail(t2, "HTTP 500")
    snap = list_tasks()
    assert snap["running"] == 0, snap
    assert snap["counts"]["error"] == 1 and snap["counts"]["done"] == 1
    assert snap["tasks"][0]["status"] == "done", snap["tasks"]

    # 并发写入不丢任务
    reset()

    def worker(n: int) -> None:
        for i in range(20):
            tid = start("image", f"并发-{n}-{i}")
            update(tid, done=1, total=2, note="半程")
            finish(tid)

    threads = [_threading.Thread(target=worker, args=(n,)) for n in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert list_tasks(limit=500)["counts"]["done"] == 80

    # 项目过滤
    reset()
    start("image", "a", meta={"project": "古神塔"})
    start("image", "b", meta={"project": "凡人修仙传"})
    assert len(list_tasks(project="古神塔")["tasks"]) == 1
    assert len(list_tasks(kind="image")["tasks"]) == 2
    # 路径与纯数字项目名都归一成 basename 比较；无 meta.project 的任务不匹配。
    start("image", "c", meta={"project": "12"})
    start("image", "d")
    assert len(list_tasks(project="12")["tasks"]) == 1
    assert len(list_tasks(project=os.path.join("projects", "12"))["tasks"]) == 1
    assert len(list_tasks(project="古神塔")["tasks"]) == 1
    assert len(list_tasks()["tasks"]) == 4

    # 心跳：按 request_id 刷新最后活动时间，不改状态；终态任务不再被喂活。
    reset()
    heartbeat = start("llm", "流式调用", meta={"request_id": "rid-heartbeat", "project": "12"})
    assert touch(heartbeat) is True
    assert touch_by_request("rid-heartbeat") == 1
    assert len(tasks_by_request("rid-heartbeat", kind="llm")) == 1
    before = _TASKS[heartbeat]["updated_at"]
    assert set_note_no_touch(heartbeat, "已超过 90 秒没有新输出，可能卡住") is True
    assert _TASKS[heartbeat]["updated_at"] == before, "写提示不许刷新最后活动时间"
    assert set_note_no_touch(heartbeat, "已超过 90 秒没有新输出，可能卡住") is False
    assert len(running_tasks(kind="llm")) == 1
    assert running_tasks(kind="image") == []
    finish(heartbeat)
    assert touch(heartbeat) is False
    assert touch_by_request("rid-heartbeat") == 0

    # 上限淘汰最旧的已结束任务
    reset()
    first = start("llm", "old")
    finish(first)
    for i in range(MAX_TASKS + 5):
        finish(start("image", f"t{i}"))
    assert len(list_tasks(limit=9999)["tasks"]) <= MAX_TASKS
    assert first not in [t["id"] for t in list_tasks(limit=9999)["tasks"]]

    reset()
    hold = start("video", "超时未出结果")
    finish(hold, status="needs_query", note="等待超时，未自动重试")
    snap = list_tasks()
    assert snap["counts"]["needs_query"] == 1, snap
    assert snap["tasks"][0]["status_label"] == "待查询", snap
    assert snap["tasks"][0]["status"] != "done", "超时任务不许被当成完成"

    submitted = start("video", "上游处理中")
    finish(submitted, status="submitted", note="上游已受理")
    running = start("image", "仍在执行")
    finish(start("llm", "已完成"), status="done")
    finish(start("llm", "已失败"), status="error")
    finish(start("llm", "已取消"), status="cancelled")
    assert clear_finished() == 3
    remaining = {task["id"]: task["status"] for task in list_tasks(limit=500)["tasks"]}
    assert remaining == {
        hold: "needs_query",
        submitted: "submitted",
        running: "running",
    }, remaining

    reset()
    original_max_tasks = MAX_TASKS
    MAX_TASKS = 3
    unresolved = start("video", "待查询结果")
    finish(unresolved, status="needs_query")
    finish(start("video", "上游处理中"), status="submitted")
    start("image", "运行任务 1")
    start("image", "运行任务 2")
    retained = {task["id"] for task in list_tasks(limit=500)["tasks"]}
    assert unresolved in retained, retained
    assert len(retained) == 4, retained
    MAX_TASKS = original_max_tasks

    reset()

    # 台账持久化：写入 → 模拟新进程加载 → running 归一 → 编号续接 → 清空
    import tempfile
    configure_store(None)
    with tempfile.TemporaryDirectory(prefix="task-ledger-selftest-") as td:
        store = os.path.join(td, "tasks.jsonl")
        configure_store(store)
        kept = start("llm", "已落盘")
        finish(kept)
        interrupted = start("image", "写到一半")
        assert os.path.isfile(store), "配置后应当立即开始写台账"
        configure_store(None)
        reset()
        loaded = configure_store(store)
        assert loaded == 2, loaded
        rows = {task["id"]: task for task in list_tasks(limit=500)["tasks"]}
        assert rows[kept]["status"] == "done", rows[kept]
        assert rows[interrupted]["status"] == "cancelled", rows[interrupted]
        assert rows[interrupted]["note"] == RESTART_CANCEL_NOTE
        fresh = start("llm", "重启后新任务")
        assert fresh not in (kept, interrupted), fresh
        finish(fresh)
        assert clear_finished() == 3, "已结束任务应当被清空"
        configure_store(None)
        reset()
        assert configure_store(store) == 0, "清空后重载应当没有任务"
        configure_store(None)
    reset()

    print("✓ task_tracker.py 自检通过")
    return 0


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        sys.exit(self_test())
    print("task_tracker 模块就绪")
