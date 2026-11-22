#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单集一键编排：run 状态机 + 落盘 + 四类打断 + 付费确认。

设计约束（见 docs/studio-flow-redesign/10-oneclick-ux.md §2/§3/§4）：

1. **阶段判断只有一个真源**。本模块不复制 `drama.py next` 的判定顺序：
   ``LedgerDecision`` 直接调用 ``ledger.cmd_next``（`drama.py next` 透传的同一个
   函数），只把它打印出来的中文结论翻译成 ``layer`` / ``action``。判定顺序、
   "先 chapters 再 manifest 再 script 再 model 再 prompts" 这条链，全部由
   ledger 负责。
2. **五段是用户语义**，与 ledger 的层不是一一对应（映射见 ``LAYER_STAGE``）。
   `next` 只覆盖到三层产物齐（record）；render/delivery 是它没有决策的两段，
   由本模块在 compile 链结束后顺序推进。
3. **所有写盘走 `drama_core.write_atomic`**；run 快照落在
   ``<project>/.studio/runs/<run_id>.json``。
4. **任何付费动作前必须先发 BUDGET 打断**，用户带 confirm_token 调 ``resume``
   后才执行；同一 run 内只问一次。
"""

from __future__ import annotations

import argparse
import glob
import io
import json
import os
import re
import secrets
import subprocess
import sys
import threading
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import check_script
import drama_core as core
import run_archive

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT_DIR = HERE

# 五段：顺序恒定，前端不做补位（§2.2 不变量 1）。
STAGE_KEYS = ("episodes", "script", "storyboard", "render", "delivery")
STAGE_WEIGHTS = {
    "episodes": 0.05,
    "script": 0.30,
    "storyboard": 0.25,
    "render": 0.35,
    "delivery": 0.05,
}
STAGE_LABELS = {
    "episodes": "分集中",
    "script": "写剧本",
    "storyboard": "拆镜",
    "render": "出片",
    "delivery": "交付",
}

# 四类打断：code 是唯一对外判定值，action 是唯一动作（§3.2）。
INTERRUPT_SOURCE = "SOURCE_COVERAGE"
INTERRUPT_BUDGET = "BUDGET"
INTERRUPT_ASSET = "ASSET_MISSING"
INTERRUPT_GATE = "GATE_FAILED"

INTERRUPT_ACTIONS = {
    INTERRUPT_SOURCE: {"action": "replan", "action_label": "重新分集并继续",
                       "severity": "destructive"},
    INTERRUPT_BUDGET: {"action": "approve_budget", "action_label": "确认报价并继续",
                       "severity": "warning"},
    INTERRUPT_ASSET: {"action": "open_assets", "action_label": "去补齐",
                      "severity": "warning"},
    INTERRUPT_GATE: {"action": "open_repair", "action_label": "打开排障台",
                     "severity": "warning"},
}

# cancelled 是用户主动终止的终态：与 failed 并列但语义不同——failed 要修，
# cancelled 是「我让你停的」，前端不能涂成红色错误（§P4）。
RUN_STATUSES = ("queued", "running", "needs_input", "done", "failed", "interrupted",
                "cancelled")

# 「还有救」的状态：列表接口 status=running 时只回这几类（§4.3「继续上次」）。
# cancelled 是终态，不在其中：取消过的 run 不进「继续上次」。
RUNNING_STATUSES = ("queued", "running", "needs_input", "interrupted")

# run 快照的写盘版本（P5）：没有 `schema_version` 的旧文件一律视为 1。
# 读取侧只认 1..RUN_SCHEMA_VERSION；更高版本直接报 UnsupportedRunSnapshot，
# 绝不按低版本猜测解析。升级只发生在「新写盘」或显式 `upgrade_run_file()`。
RUN_SCHEMA_VERSION = 2
LEGACY_RUN_SCHEMA_VERSION = 1

RUNS_LIST_DEFAULT_LIMIT = 5
RUNS_LIST_MAX_LIMIT = 20

# ledger 层 → 用户阶段。只做语义归类，不参与判定顺序。
LAYER_STAGE = {
    "ledger": "episodes",
    "chapters": "episodes",
    "plan": "episodes",
    "manifest": "script",
    "script": "script",
    "model": "storyboard",
    "prompts": "storyboard",
    "done": "storyboard",
}

# 当前层之前已经完成的比例（仅用于进度展示，不参与决策）。
LAYER_FRACTION = {
    "ledger": 0.15,
    "chapters": 0.35,
    "plan": 0.60,
    "manifest": 0.45,
    "script": 0.90,
    "model": 0.45,
    "prompts": 0.90,
}

MAX_LOOP_STEPS = 64
MAX_RETRY = 1          # 格式/结构类失败：auto_fix 后复查 1 次
MAX_EVENTS = 200


class PipelineError(Exception):
    """带 HTTP 语义的编排错误（server 直接映射 status_code）。"""

    def __init__(self, status_code: int, message: str, payload: Optional[dict] = None):
        super().__init__(message)
        self.status_code = status_code
        self.payload = dict(payload or {})


class UnsupportedRunSnapshot(PipelineError):
    """快照版本不在支持范围（高于当前代码 / 非法）。

    这是读取侧最危险的失败点：按低版本继续解析会把新字段静默读成默认值。
    所以一律抛错并带上版本号，由调用方决定展示或跳过，绝不猜。
    """

    def __init__(self, version: Optional[int], message: str):
        super().__init__(409, message, {
            "schema_version": version,
            "supported_schema_version": RUN_SCHEMA_VERSION,
        })


@dataclass
class RunState:
    """单集 run 的持久化快照（字段与 10-oneclick-ux.md §2.2 对齐）。"""

    id: str
    project: str
    ep: int
    style: str
    status: str
    stages: List[Dict[str, object]]
    current_ep: int
    needs_input: Optional[Dict[str, object]]
    created_at: str
    updated_at: str
    progress: float = 0.0
    episode_index: int = 1
    episode_total: int = 1
    attempts: Dict[str, int] = field(default_factory=dict)
    budget: Dict[str, object] = field(default_factory=dict)
    events: List[Dict[str, object]] = field(default_factory=list)
    last_error: str = ""
    pid: int = 0
    schema_version: int = RUN_SCHEMA_VERSION

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Dict[str, object],
                  path: Optional[str] = None) -> "RunState":
        """读取快照：先校验版本，再经迁移补齐字段。

        ``path`` 只用于错误文案里定位文件；读取本身不写盘。
        """
        return cls(**migrate_snapshot(raw, path=path))


# ───────────────────────── 时间 / 路径 / 锁 ─────────────────────────


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def workspace_root() -> str:
    """与 studio_server.workspace_root 同口径，但避免反向依赖 server。"""
    return os.path.realpath(os.path.abspath(
        os.environ.get("DRAMA_WORKSPACE_ROOT") or os.path.dirname(SCRIPT_DIR)))


def runs_dir(project: str) -> str:
    override = os.environ.get("DRAMA_STUDIO_RUNS_DIR")
    if override:
        return os.path.abspath(override)
    return os.path.join(os.path.abspath(project), ".studio", "runs")


def run_path(project: str, run_id: str) -> str:
    return os.path.join(runs_dir(project), "%s.json" % run_id)


_LOCK = threading.RLock()
_RUN_LOCKS: Dict[str, threading.RLock] = {}
# 取消标记只在本进程有效：推进线程和取消请求都在同一个服务进程里。
# 跨进程（重启后残留的 running）由 recover_all 统一收敛成 interrupted。
_CANCEL_FLAGS: Dict[str, threading.Event] = {}


def _run_lock(run_id: str) -> threading.RLock:
    with _LOCK:
        return _RUN_LOCKS.setdefault(run_id, threading.RLock())


def _cancel_flag(run_id: str) -> threading.Event:
    with _LOCK:
        return _CANCEL_FLAGS.setdefault(run_id, threading.Event())


def _norm(project: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(project)))


# ───────────────────────── 快照读写 ─────────────────────────


def _new_stages(ep: int) -> List[Dict[str, object]]:
    stages: List[Dict[str, object]] = []
    for key in STAGE_KEYS:
        stage: Dict[str, object] = {
            "key": key,
            "state": "pending",
            "progress": 0.0,
            "label": STAGE_LABELS[key],
        }
        if key in ("script", "storyboard", "render", "delivery"):
            stage["ep"] = ep
        stages.append(stage)
    return stages


def _normalize_stages(raw: object, ep: int) -> List[Dict[str, object]]:
    """磁盘快照可能来自旧版本：恒定补齐 5 段并保持 key 顺序（不变量 1）。"""
    base = _new_stages(ep)
    if not isinstance(raw, list):
        return base
    known = {str(s.get("key")): s for s in raw if isinstance(s, dict)}
    out: List[Dict[str, object]] = []
    for stage in base:
        item = known.get(str(stage["key"]))
        if item:
            for field_name in ("state", "progress", "label", "ep", "current", "total"):
                if field_name in item:
                    stage[field_name] = item[field_name]
        out.append(stage)
    return out


def _snapshot_version(raw: Dict[str, object], path: Optional[str] = None) -> int:
    """快照版本：缺字段=旧版 1；显式版本只接受整数，且不得超过当前代码版本。"""
    where = "（%s）" % os.path.basename(path) if path else ""
    if "schema_version" not in raw:
        return LEGACY_RUN_SCHEMA_VERSION
    value = raw.get("schema_version")
    if isinstance(value, bool) or not isinstance(value, int):
        raise UnsupportedRunSnapshot(
            None,
            "运行快照版本字段非法%s：%r 不是整数。请检查文件是否被手工改坏；"
            "需要时把该文件移出 .studio/runs 后重建（原文件未被修改）" % (where, value))
    if value > RUN_SCHEMA_VERSION:
        raise UnsupportedRunSnapshot(
            value,
            "运行快照版本 %d 高于当前程序支持的 %d%s。请升级程序后重试；"
            "或把该文件移出 .studio/runs 后重建。程序不会按低版本解析，原文件未被修改"
            % (value, RUN_SCHEMA_VERSION, where))
    if value < LEGACY_RUN_SCHEMA_VERSION:
        raise UnsupportedRunSnapshot(
            value,
            "运行快照版本 %d 不在支持范围（%d–%d）%s。请确认文件来源；"
            "无法确认时把该文件移出 .studio/runs 后重建（原文件未被修改）"
            % (value, LEGACY_RUN_SCHEMA_VERSION, RUN_SCHEMA_VERSION, where))
    return value


def migrate_snapshot(raw: Dict[str, object],
                     path: Optional[str] = None) -> Dict[str, object]:
    """把受支持的快照升级成当前版本的内存字典（纯读，不写盘）。

    幂等：缺省值只有本函数这一处来源，且缺失时间戳补空串而不是 ``_now()``，
    所以同一份旧快照连续迁移两次，``json.dumps`` 结果逐字节一致。
    """
    if not isinstance(raw, dict):
        raise PipelineError(500, "run 快照不是 JSON 对象")
    _snapshot_version(raw, path)  # 版本校验先于任何字段解析
    ep = int(raw.get("ep") or 1)
    stages = _normalize_stages(raw.get("stages"), ep)
    needs = raw.get("needs_input")
    return {
        # 键序与 RunState 字段一致：迁移结果落盘时与 to_dict() 同形。
        "id": str(raw.get("id") or raw.get("run_id") or ""),
        "project": str(raw.get("project") or ""),
        "ep": ep,
        "style": str(raw.get("style") or ""),
        "status": str(raw.get("status") or "queued"),
        "stages": stages,
        "current_ep": int(raw.get("current_ep") or raw.get("ep") or 1),
        "needs_input": dict(needs) if isinstance(needs, dict) else None,
        "created_at": str(raw.get("created_at") or ""),
        "updated_at": str(raw.get("updated_at") or ""),
        "progress": float(raw.get("progress") or 0.0),
        "episode_index": int(raw.get("episode_index") or 1),
        "episode_total": int(raw.get("episode_total") or 1),
        "attempts": {str(k): int(v) for k, v in (raw.get("attempts") or {}).items()},
        "budget": dict(raw.get("budget") or {}),
        "events": [dict(e) for e in (raw.get("events") or []) if isinstance(e, dict)],
        "last_error": str(raw.get("last_error") or ""),
        "pid": int(raw.get("pid") or 0),
        "schema_version": RUN_SCHEMA_VERSION,
    }


def save_run(run: RunState) -> None:
    run.updated_at = _now()
    # 落盘前把台账里的已花费同步进快照：只在「状态变化」路径调用（start / advance /
    # interrupt / resume），GET 轮询只读不写盘，所以不会因为每次查询都重算而抖动。
    _refresh_spent_cny(run)
    _recompute_progress(run)
    core.write_atomic(run_path(run.project, run.id),
                      json.dumps(run.to_dict(), ensure_ascii=False, indent=2) + "\n")


def upgrade_run_file(path: str) -> bool:
    """显式升级单个快照文件；返回是否写了盘。

    已是当前版本 → 原样返回 False（不碰字节）；高版本/非法版本由
    ``migrate_snapshot`` 抛 UnsupportedRunSnapshot，原文件同样不动。
    """
    try:
        raw = json.loads(core.read(path))
    except (OSError, ValueError, TypeError) as error:
        raise PipelineError(500, "run 记录损坏：%s" % error)
    if not isinstance(raw, dict):
        raise PipelineError(500, "run 记录损坏：不是 JSON 对象")
    if _snapshot_version(raw, path) >= RUN_SCHEMA_VERSION:
        return False
    migrated = migrate_snapshot(raw, path=path)
    core.write_atomic(path, json.dumps(migrated, ensure_ascii=False, indent=2) + "\n")
    return True


def _as_float(value: object) -> Optional[float]:
    """把快照里的数字收敛成 float；非数字/布尔/NaN 一律 None（不猜）。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _cost_estimated(run: RunState) -> Optional[float]:
    """报价估算：只读 run 里已存的值（预算闸门写回的 estimated/approved amount）。"""
    for key in ("estimated_cny", "approved_amount_cny"):
        amount = _as_float(run.budget.get(key))
        if amount is not None:
            return amount
    return None


def _ledger_cost_used(run: RunState) -> Optional[float]:
    """从任务台账累加本 run 的实际费用；读不到就是 None，不把 0 当已花费。

    台账目前只在任务 meta 里记录费用（``cost_cny`` / ``spent_cny`` / ``cost``）。
    只认带本 run_id 的条目，避免把同剧目其他 run 的账算进来。
    按 run_id 全量统计（``limit=None``）：不能被列表接口的 200 条默认窗口截断，
    否则长跑 run 只算到最近 200 条任务，金额会偏小。
    ``MAX_TASKS`` 淘汰旧任务是已接受的限制（金额已在 ``budget.spent_cny`` 单调兜底）。
    """
    if not str(run.id or "").strip():
        return None
    try:
        import task_tracker
        listing = task_tracker.list_tasks(limit=None, run_id=run.id)
    except (ImportError, OSError, ValueError, TypeError, AttributeError):
        return None
    total = 0.0
    found = False
    for task in listing.get("tasks") or []:
        if not isinstance(task, dict):
            continue
        meta = task.get("meta") if isinstance(task.get("meta"), dict) else {}
        if str(meta.get("run_id") or task.get("run_id") or "") != run.id:
            continue
        amount = None
        for key in ("cost_cny", "spent_cny", "actual_cny"):
            amount = _as_float(meta.get(key))
            if amount is not None:
                break
        if amount is None:
            cost = meta.get("cost")
            if isinstance(cost, dict):
                for key in ("cny", "total_cny", "actual_cny", "spent_cny"):
                    amount = _as_float(cost.get(key))
                    if amount is not None:
                        break
            else:
                amount = _as_float(cost)
        if amount is None:
            amount = _as_float(task.get("cost_cny"))
        if amount is not None:
            total += amount
            found = True
    return round(total, 2) if found else None


def _refresh_spent_cny(run: RunState) -> None:
    """把台账聚合出的已花费同步进 ``budget.spent_cny``（与 ``cost.used`` 同源同口径）。

    单调不减：任务台账按 ``MAX_TASKS`` 淘汰最旧的终态任务，淘汰后
    ``_ledger_cost_used`` 会回到 ``None``；已经记账的金额不能因此归零，
    所以只在新值更大时覆盖。读不到账就保持原值（``start()`` 初始化的 0.0
    或上一次同步的值），不用 0 冒充「已花费」。
    """
    used = _ledger_cost_used(run)
    if used is None:
        return
    current = _as_float(run.budget.get("spent_cny"))
    if current is None or used > current:
        run.budget["spent_cny"] = used


def _cost_payload(run: RunState) -> Dict[str, object]:
    """费用行契约：四个键恒在；取不到就是 None（前端明确区分「没有」与 0）。

    ``limit`` 是用户在预算闸门填的上限（``budget.limit_cny``）；没填过就是 None，
    不能用 estimated 顶替——「没设预算」和「预算恰好等于报价」是两回事。
    """
    used = _ledger_cost_used(run)
    if used is None:
        # 兜底：run 自己记录过的已花费（>0 才算有账）。
        spent = _as_float(run.budget.get("spent_cny"))
        if spent is not None and spent > 0:
            used = round(spent, 2)
    return {
        "estimated": _cost_estimated(run),
        "used": used,
        "limit": _as_float(run.budget.get("limit_cny")),
        "currency": "CNY",
    }


def _result_payload(run: RunState) -> Dict[str, object]:
    """结果页产物：只检查真实存在的文件/目录，缺一项就是 None。"""
    project = os.path.abspath(run.project)
    deliver = os.path.join(project, "deliver")
    roughcut = os.path.join(deliver, "ep-%03d_roughcut.mp4" % run.ep)
    jianying = os.path.join(deliver, "ep-%03d_jianying" % run.ep)
    return {
        # 前端把 final_video 直接塞进 <video>：用服务端的 /deliver/ 静态路由。
        "final_video": ("/deliver/%s" % os.path.basename(roughcut)
                        if os.path.isfile(roughcut) else None),
        "jianying_dir": jianying if os.path.isdir(jianying) else None,
        "delivery_dir": deliver if os.path.isdir(deliver) else None,
    }


def _eta_minutes(run: RunState) -> Optional[int]:
    """按已完成段数/总段数外推剩余分钟；没有完成段或时间戳不可读就 None。"""
    stages = [s for s in run.stages if isinstance(s, dict)]
    total = len(stages)
    done = sum(1 for s in stages if str(s.get("state") or "") == "done")
    if total == 0 or done == 0:
        return None
    if done >= total:
        return 0
    try:
        started = datetime.fromisoformat(str(run.created_at))
        now = datetime.now().astimezone()
        elapsed = (now - started).total_seconds()
    except (TypeError, ValueError):
        return None
    if elapsed <= 0:
        return None
    per_stage = elapsed / float(done)
    remaining = per_stage * float(total - done)
    return max(0, int(round(remaining / 60.0)))


def public_run(run: RunState) -> Dict[str, object]:
    """HTTP 响应体：保留 RunState 全量，同时给出前端契约里的别名。

    ``cost`` / ``result`` / ``eta_minutes`` 是结果页读的扩展字段：即使没有数据
    也必须带键（值为 None），否则前端会把「没有产物」显示成「接口没返回」。
    """
    payload = run.to_dict()
    payload["run_id"] = run.id
    payload["drama"] = run.project
    payload["interrupt"] = run.needs_input
    payload["cost"] = _cost_payload(run)
    payload["result"] = _result_payload(run)
    payload["eta_minutes"] = _eta_minutes(run)
    return payload


def load_run(project: str, run_id: str) -> RunState:
    path = run_path(project, run_id)
    if not os.path.isfile(path):
        raise PipelineError(404, "run 不存在或已被清理")
    try:
        raw = json.loads(core.read(path))
    except (OSError, ValueError, TypeError) as error:
        raise PipelineError(500, "run 记录损坏：%s" % error)
    if not isinstance(raw, dict):
        raise PipelineError(500, "run 记录损坏：不是 JSON 对象")
    return RunState.from_dict(raw, path=path)


def _iter_run_files(root: str):
    """枚举工作区里可能存在的 run 快照（工作区级 + projects/<剧>/级）。

    root 也可以直接传某个剧目目录：此时它的 `.studio/runs` 就是第一个扫描位。
    """
    seen = set()
    candidates: List[str] = [os.path.join(root, ".studio", "runs")]
    projects = os.path.join(root, "projects")
    if os.path.isdir(projects):
        for name in sorted(os.listdir(projects)):
            candidates.append(os.path.join(projects, name, ".studio", "runs"))
    for directory in candidates:
        if not os.path.isdir(directory):
            continue
        for path in sorted(glob.glob(os.path.join(directory, "*.json"))):
            real = os.path.realpath(path)
            if real not in seen:
                seen.add(real)
                yield path


def _run_label(run: RunState) -> str:
    """列表页一行文案：只根据快照已有字段拼，不猜下一步。"""
    ep = run.ep
    if run.status == "done":
        return "第 %d 集已完成" % ep
    if run.status == "failed":
        reason = str(run.last_error or "").strip()
        return "第 %d 集失败%s" % (ep, "：" + reason[:60] if reason else "")
    if run.status == "cancelled":
        return "第 %d 集已取消" % ep
    if run.status == "needs_input":
        title = str((run.needs_input or {}).get("title") or "").strip()
        return "第 %d 集等待确认%s" % (ep, "：" + title[:60] if title else "")
    if run.status == "interrupted":
        return "第 %d 集已暂停，可继续" % ep
    if run.status == "queued":
        return "第 %d 集已排队" % ep
    stage = _active_stage(run)
    current = str((stage or {}).get("label") or "").strip()
    return current or "第 %d 集处理中" % ep


def _drama_name(run: RunState) -> Optional[str]:
    """列表/标题用剧名：drama_meta.json 的 name → 项目目录名，都不行就 None。

    只回「名字」，任何情况下都不回绝对路径——前端拿它直接当标题显示，
    回路径会把用户的磁盘结构泄进界面。
    """
    project = os.path.abspath(run.project) if str(run.project or "").strip() else ""
    if project:
        meta_path = os.path.join(project, "drama_meta.json")
        if os.path.isfile(meta_path):
            try:
                data = json.loads(core.read(meta_path))
            except (OSError, ValueError, TypeError, UnicodeDecodeError):
                data = None
            if isinstance(data, dict):
                name = str(data.get("name") or "").strip()
                if name:
                    return name
    # 兜底：目录名（去掉尾部分隔符，避免根目录 basename 为空串时回 "."）。
    base = os.path.basename(project.rstrip("\\/")) if project else ""
    return base or None


def _run_summary(run: RunState) -> Dict[str, object]:
    """列表摘要：id/status/current_ep/progress/updated_at 与 10-oneclick-ux.md §4.3 对齐。"""
    return {
        # run_id 是前端「继续上次」的第一个取值键；id 是契约主键，两者同值。
        "run_id": run.id,
        "id": run.id,
        "drama": run.project,
        # 展示用剧名（前端标题）；drama 仍是完整目录，供接口回传定位用。
        "drama_name": _drama_name(run),
        "episode": run.ep,
        "status": run.status,
        "current_ep": run.current_ep,
        "progress": run.progress,
        "updated_at": run.updated_at,
        "schema_version": run.schema_version,
        "label": _run_label(run),
    }


def _unreadable_summary(path: str, raw: Optional[Dict[str, object]],
                        reason: str) -> Dict[str, object]:
    """读不出来的快照：列表里明确标 ``unreadable``，不再静默消失。

    高版本快照 / 坏 JSON 都走这里；``error`` 是给人看的原始原因，
    前端据此提示「升级程序」或「文件损坏」，而不是当成「没有记录」。
    """
    run_id = os.path.splitext(os.path.basename(path))[0]
    project = ""
    version: object = None
    updated = ""
    if isinstance(raw, dict):
        run_id = str(raw.get("id") or raw.get("run_id") or run_id)
        project = str(raw.get("project") or "")
        version = raw.get("schema_version")
        updated = str(raw.get("updated_at") or "")
    if not updated:
        try:
            updated = datetime.fromtimestamp(
                os.path.getmtime(path)).astimezone().isoformat(timespec="seconds")
        except OSError:
            updated = ""
    return {
        "run_id": run_id,
        "id": run_id,
        "drama": project,
        "drama_name": os.path.basename(project.rstrip("\\/")) if project else None,
        "episode": None,
        "status": "unreadable",
        "current_ep": None,
        "progress": 0.0,
        "updated_at": updated,
        "schema_version": version,
        "supported_schema_version": RUN_SCHEMA_VERSION,
        "error": reason,
        "label": "快照无法读取：%s" % reason,
    }


def list_runs(drama: Optional[str] = None, status: str = "running",
              limit: int = RUNS_LIST_DEFAULT_LIMIT,
              root: Optional[str] = None) -> Dict[str, object]:
    """最近的 run 摘要（按 updated_at 倒序）。

    - ``drama`` 为空：扫描整个工作区；给目录：只扫这个剧目的 ``.studio/runs``。
    - ``status=running``：只回 queued/running/needs_input/interrupted；
      ``status=all``：不过滤。读不出来的快照一律保留为 ``unreadable`` 行
      （不受 status 过滤），否则「继续上次」会静默漏掉一份坏记录。
    - ``limit`` 默认 5、上限 20，非法值退回默认值（不抛 500）。
    """
    try:
        limit_value = int(limit)
    except (TypeError, ValueError):
        limit_value = RUNS_LIST_DEFAULT_LIMIT
    limit_value = max(1, min(RUNS_LIST_MAX_LIMIT, limit_value))

    scan_root = root or workspace_root()
    if drama and str(drama).strip():
        drama_dir = os.path.abspath(str(drama))
        if not os.path.isdir(drama_dir):
            raise PipelineError(404, "剧目不存在：%s" % drama_dir)
        scan_root = drama_dir
    want_running = str(status or "running").strip().lower() != "all"

    # (updated_at, created_at, 摘要)：可读 run 与 unreadable 行同表排序。
    rows: List[Tuple[str, str, Dict[str, object]]] = []
    seen: set = set()
    for path in _iter_run_files(scan_root):
        real = os.path.realpath(path)
        if real in seen:
            continue
        seen.add(real)
        try:
            raw = json.loads(core.read(path))
        except (OSError, ValueError, TypeError) as error:
            row = _unreadable_summary(path, None, "run 记录损坏：%s" % error)
            rows.append((str(row["updated_at"] or ""), "", row))
            continue
        if not isinstance(raw, dict):
            row = _unreadable_summary(path, None, "run 记录损坏：不是 JSON 对象")
            rows.append((str(row["updated_at"] or ""), "", row))
            continue
        try:
            run = RunState.from_dict(raw, path=path)
        except UnsupportedRunSnapshot as error:
            row = _unreadable_summary(path, raw, str(error))
            rows.append((str(row["updated_at"] or ""), "", row))
            continue
        if not run.id:
            continue
        if want_running and run.status not in RUNNING_STATUSES:
            continue
        rows.append((run.updated_at, run.created_at, _run_summary(run)))

    rows.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return {"ok": True, "runs": [row[2] for row in rows[:limit_value]]}


def find_run(run_id: str, root: Optional[str] = None) -> Tuple[str, RunState]:
    """按 run_id 找到 (project, run)。先查工作区，再查 projects/*。"""
    candidates: List[str] = []
    base = root or workspace_root()
    override = os.environ.get("DRAMA_STUDIO_RUNS_DIR")
    if override:
        candidates.append(os.path.join(os.path.abspath(override), "%s.json" % run_id))
    candidates.extend([
        os.path.join(base, ".studio", "runs", "%s.json" % run_id),
    ])
    projects = os.path.join(base, "projects")
    if os.path.isdir(projects):
        for name in sorted(os.listdir(projects)):
            candidates.append(os.path.join(projects, name, ".studio", "runs", "%s.json" % run_id))
    for path in candidates:
        if os.path.isfile(path):
            try:
                raw = json.loads(core.read(path))
            except (OSError, ValueError, TypeError):
                continue
            if isinstance(raw, dict):
                stored = str(raw.get("project") or "")
                project = (stored if stored and os.path.isdir(stored) else
                           os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(path)))))
                return project, RunState.from_dict(raw, path=path)
    raise PipelineError(404, "run 不存在或已被清理")


# ───────────────────────── 进度计算 ─────────────────────────


def _stage_fraction(stage: Dict[str, object]) -> float:
    state = str(stage.get("state") or "pending")
    if state == "done":
        return 1.0
    if state in ("running", "needs_input", "failed", "cancelled"):
        return max(0.0, min(1.0, float(stage.get("progress") or 0.0)))
    return 0.0


def _recompute_progress(run: RunState) -> None:
    total = 0.0
    for stage in run.stages:
        total += STAGE_WEIGHTS.get(str(stage.get("key")), 0.0) * _stage_fraction(stage)
    run.progress = round(min(1.0, max(0.0, total)), 4)
    # 本编排只做单集（scope=episode），所以集进度恒为 1/1。
    run.episode_index = 1
    run.episode_total = 1


def _stage(run: RunState, key: str) -> Dict[str, object]:
    for stage in run.stages:
        if stage.get("key") == key:
            return stage
    raise PipelineError(500, "run 缺少阶段 %s" % key)


def _active_stage(run: RunState) -> Optional[Dict[str, object]]:
    for stage in run.stages:
        if stage.get("state") != "done":
            return stage
    return None


def _mark_done_through(run: RunState, key: str) -> None:
    for stage in run.stages:
        if stage.get("state") != "done":
            stage["state"] = "done"
            stage["progress"] = 1.0
            stage["label"] = _done_label(str(stage.get("key")), run.ep)
        if stage.get("key") == key:
            return


def _done_label(key: str, ep: int) -> str:
    return {
        "episodes": "已切成 1 集",
        "script": "第 %d 集剧本已就绪" % ep,
        "storyboard": "第 %d 集分镜已拆完" % ep,
        "render": "第 %d 集已出片" % ep,
        "delivery": "已拼接并打包",
    }.get(key, "已完成")


def _first_pending_key(run: RunState, key: str) -> str:
    for stage in run.stages:
        if stage.get("state") != "done":
            return str(stage.get("key"))
    return key


# ───────────────────────── 事件 ─────────────────────────


def _event(run: RunState, kind: str, stage: str = "", message: str = "",
           **extra: object) -> None:
    run.events.append({
        "seq": len(run.events) + 1,
        "ts": _now(),
        "type": kind,
        "stage": stage,
        "message": message,
        **extra,
    })
    if len(run.events) > MAX_EVENTS:
        del run.events[: len(run.events) - MAX_EVENTS]


# ───────────────────────── 决策源：ledger.next ─────────────────────────


_LAYER_RULES = (
    (r"缺：台账", "ledger", "init"),
    (r"缺：原文切片", "chapters", "slice"),
    (r"缺：保真清单", "manifest", "fill"),
    (r"缺：剧本", "script", "write"),
    (r"缺：H3 创作模型", "model", "scaffold"),
    (r"缺：编译后的镜头提示词", "prompts", "apply"),
    (r"三层产物齐", "done", "record"),
)


def parse_next_output(text: str, ep: Optional[int] = None) -> Dict[str, object]:
    """把 `ledger.py next` 的中文结论翻译成 layer/action。

    这里只做文本 → 枚举的翻译，**不重排**任何判定顺序：顺序完全由 ledger 的
    输出决定。无法识别时返回 unknown，由调用方升级为 GATE_FAILED，绝不猜。
    """
    clean = text or ""
    for pattern, layer, action in _LAYER_RULES:
        if re.search(pattern, clean):
            decision: Dict[str, object] = {
                "layer": layer,
                "action": action,
                "stage": LAYER_STAGE.get(layer, "episodes"),
                "human": clean.strip().splitlines()[0] if clean.strip() else "",
                "blocking": "",
                "reason": "",
                "ep": ep,
            }
            if layer == "chapters":
                # 缺原文切片 = 来源覆盖问题（§2.5 第 1 行的第二种判据）。
                decision["blocking"] = INTERRUPT_SOURCE
                decision["reason"] = ("第 %s 集缺少原文切片，继续会丢失这部分剧情。"
                                      % (ep if ep is not None else "当前"))
            return decision
    return {"layer": "unknown", "action": "unknown", "stage": "episodes",
            "human": clean.strip()[:400], "blocking": "", "reason": ""}


def ledger_next_decision(project: str, ep: int) -> Dict[str, object]:
    """直接调用 `drama.py next` 背后的同一个判断函数（ledger.cmd_next）。

    通过重定向 stdout/stderr 拿到结论；不复制阶段顺序，也不解析命令细节。
    """
    import ledger

    buf_out, buf_err = io.StringIO(), io.StringIO()
    args = argparse.Namespace(project=project, episode=ep, chapter=None)
    with redirect_stdout(buf_out), redirect_stderr(buf_err):
        code = ledger.cmd_next(args)
    text = buf_out.getvalue() + buf_err.getvalue()
    if code not in (0,):
        return {"layer": "unknown", "action": "unknown", "stage": "episodes",
                "human": text.strip()[:400], "blocking": INTERRUPT_GATE,
                "reason": "ledger next 无法判定下一步（exit=%s）" % code}
    decision = parse_next_output(text, ep)
    decision["ep"] = ep
    return decision


# ───────────────────────── 默认后端：复用现有脚本 ─────────────────────────


def _run_cli(script: str, args: List[str], timeout: int = 600) -> Dict[str, object]:
    cmd = [sys.executable, os.path.join(SCRIPT_DIR, script)] + args
    try:
        proc = subprocess.run(cmd, cwd=SCRIPT_DIR, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        return {"ok": False, "code": 1, "out": "", "err": str(error)}
    return {"ok": proc.returncode == 0, "code": proc.returncode,
            "out": proc.stdout or "", "err": proc.stderr or ""}


def _diag_kind(diags: List[dict]) -> Dict[str, object]:
    """把门禁诊断归类成 4 类打断里的 ASSET / GATE，并标记可否自动修复。"""
    fails = [d for d in diags if d.get("level") == "FAIL"]
    if not fails:
        return {"ok": True, "kind": "none", "retryable": False, "reason": "", "diagnostics": []}
    gates = {str(d.get("gate") or "") for d in fails}
    messages = " ".join(str(d.get("message") or "") for d in fails)
    if "assets" in gates or "参考图" in messages or "资产" in messages:
        return {"ok": False, "kind": "asset", "retryable": False,
                "reason": "素材/配置缺失：" + _first_line(fails), "diagnostics": fails}
    if "fidelity" in gates:
        # 语义问题，重跑不会变好；不自动重试（§4.4）。
        return {"ok": False, "kind": "gate", "retryable": False,
                "reason": "保真门未通过：" + _first_line(fails), "diagnostics": fails}
    retryable = bool(gates & {"script", "h3", "preflight", "delivery"})
    return {"ok": False, "kind": "gate", "retryable": retryable,
            "reason": _first_line(fails), "diagnostics": fails}


def _first_line(diags: List[dict]) -> str:
    first = diags[0] if diags else {}
    return str(first.get("message") or first.get("code") or "未通过")[:300]


class DramaBackend:
    """默认后端：只调用现有能力，不实现任何新的生成/判定逻辑。"""

    def next_step(self, project: str, ep: int) -> Dict[str, object]:
        return ledger_next_decision(project, ep)

    def execute(self, project: str, ep: int, action: str, stage: str) -> Dict[str, object]:
        try:
            if action == "init":
                out = _run_cli("ledger.py", ["init", "--project", project,
                                             "--name", os.path.basename(os.path.abspath(project))])
                return {"ok": out["ok"], "kind": "none" if out["ok"] else "gate",
                        "retryable": False, "reason": "" if out["ok"] else out["err"][:300],
                        "progress": 0.2}
            if action == "slice":
                out = _run_cli("novel_index.py", ["--slice", project,
                                                  "--from", str(ep), "--to", str(ep)])
                return {"ok": out["ok"], "kind": "source" if not out["ok"] else "none",
                        "retryable": False, "reason": "" if out["ok"] else out["err"][:300],
                        "progress": 0.4}
            if action == "fill":
                # `ledger fill` 只铺判断位，不等于写完了证据表；交给排障台/模型。
                return {"ok": False, "kind": "asset", "retryable": False,
                        "reason": "缺少 fidelity/ep-%03d.json：需要补齐保真清单" % ep}
            if action == "write":
                return {"ok": False, "kind": "asset", "retryable": False,
                        "reason": "缺少 scripts/ep-%03d.md：未配置剧本生成器，请补齐剧本" % ep}
            if action == "scaffold":
                _path, err, _note = core.scaffold_model(project, ep, None, False)
                return {"ok": not err, "kind": "none" if not err else "gate",
                        "retryable": bool(err), "reason": err or "", "progress": 0.55}
            if action == "apply":
                ok, diags, _target = core.apply_model(project, ep, None)
                result = _diag_kind(diags)
                result["ok"] = bool(ok)
                result["progress"] = 0.95
                return result
            if action == "record":
                out = _run_cli("ledger.py", ["record", "--project", project,
                                             "--episode", str(ep), "--chapter", str(ep),
                                             "--verify"])
                return {"ok": out["ok"], "kind": "none" if out["ok"] else "gate",
                        "retryable": out["ok"] is False, "reason": "" if out["ok"] else out["err"][:300],
                        "progress": 1.0}
            if action == "render":
                out = _run_cli("export_cutlist.py", ["--project", project,
                                                     "--episode", str(ep), "--render"])
                return {"ok": out["ok"], "kind": "gate" if not out["ok"] else "none",
                        "retryable": False, "reason": "" if out["ok"] else out["err"][:300],
                        "progress": 1.0}
            if action == "delivery":
                out = _run_cli("rebuild_delivery.py", ["--project", project,
                                                       "--episode", str(ep)])
                if out["ok"]:
                    out = _run_cli("export_jianying.py", ["--project", project,
                                                          "--episode", str(ep)])
                return {"ok": out["ok"], "kind": "gate" if not out["ok"] else "none",
                        "retryable": False, "reason": "" if out["ok"] else out["err"][:300],
                        "progress": 1.0}
        except (OSError, ValueError, TypeError, RuntimeError) as error:
            return {"ok": False, "kind": "gate", "retryable": False,
                    "reason": str(error)[:300]}
        return {"ok": False, "kind": "gate", "retryable": False,
                "reason": "未知动作：%s" % action}

    def preview_paid(self, project: str, ep: int) -> Dict[str, object]:
        """出片前报价：复用 producer 的安全预览工单汇总，不新增报价算法。"""
        try:
            import producer
            manifest = producer.build_production_manifest(ep, project)
            cost = (manifest.get("summary") or {}).get("cost_estimation") or {}
            amount = cost.get("total_estimated_rmb")
            return {"ok": True, "estimated_cny": None if amount is None else float(amount),
                    "unknown_pricing": amount is None,
                    "details": {"summary": manifest.get("summary") or {}}}
        except (OSError, ValueError, KeyError, TypeError) as error:
            # 报价不可知不等于免费：仍要用户确认（不静默扣费）。
            return {"ok": True, "estimated_cny": None, "unknown_pricing": True,
                    "details": {"error": str(error)[:300]}}

    def auto_fix(self, project: str, ep: int, stage: str) -> bool:
        """格式/结构类失败：只做机械修复，不改变语义（§3.4）。"""
        try:
            if stage == "script":
                path = core.script_path(project, ep)
                if not os.path.isfile(path):
                    return False
                text = core.read(path)
                fixed, fixes = check_script.auto_fix_script(text)
                if fixes > 0:
                    core.write_atomic(path, fixed)
                return fixes > 0
            if stage == "storyboard":
                _path, err, _note = core.scaffold_model(project, ep, None, False)
                return not err
        except (OSError, ValueError, TypeError) as error:
            _ = error
            return False
        return False

    def replan(self, project: str, ep: int) -> bool:
        out = _run_cli("novel_index.py", ["--slice", project,
                                          "--from", str(ep), "--to", str(ep)])
        return bool(out["ok"] and os.path.isfile(
            os.path.join(project, "chapters", "ch-%03d.txt" % ep)))


_DEFAULT_BACKEND = DramaBackend()


def default_backend() -> DramaBackend:
    return _DEFAULT_BACKEND


# ───────────────────────── 打断 ─────────────────────────


def _raise_interrupt(run: RunState, code: str, stage_key: str,
                     reason: str, details: Optional[dict] = None) -> RunState:
    meta = INTERRUPT_ACTIONS[code]
    stage = _stage(run, stage_key)
    stage["state"] = "needs_input"
    interrupt: Dict[str, object] = {
        "id": "int_%s" % secrets.token_hex(4),
        "code": code,
        "kind": code.lower(),
        "stage": stage_key,
        "severity": meta["severity"],
        "title": reason if len(reason) <= 80 else reason[:77] + "…",
        "reason": reason,
        "action": meta["action"],
        "action_label": meta["action_label"],
        "details": details or {},
        "raised_at": _now(),
    }
    run.needs_input = interrupt
    run.status = "needs_input"
    run.last_error = reason
    # 事件里存快照而不是同一个 dict：_ensure_budget 之后会往 needs_input 注入
    # confirm_token，共享引用会把 token 带进事件、进而写进落盘快照和 SSE。
    _event(run, "interrupt.raised", stage_key, reason, code=code,
           interrupt=dict(interrupt))
    save_run(run)
    return run


def _clear_interrupt(run: RunState) -> None:
    if run.needs_input:
        _event(run, "interrupt.resolved", str(run.needs_input.get("stage") or ""),
               str(run.needs_input.get("reason") or ""))
    run.needs_input = None


# ───────────────────────── 启动 / 复用 ─────────────────────────


def _find_reusable(project: str, ep: int) -> Optional[RunState]:
    directory = runs_dir(project)
    if not os.path.isdir(directory):
        return None
    want = _norm(project)
    for name in sorted(os.listdir(directory), reverse=True):
        if not name.endswith(".json"):
            continue
        try:
            raw = json.loads(core.read(os.path.join(directory, name)))
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(raw, dict):
            continue
        if str(raw.get("status")) not in ("queued", "running"):
            continue
        if int(raw.get("ep") or 0) != int(ep):
            continue
        if _norm(str(raw.get("project") or "")) != want:
            continue
        try:
            return RunState.from_dict(raw, path=os.path.join(directory, name))
        except UnsupportedRunSnapshot:
            # 高版本快照不能当可复用 run，也不能把 start() 拖崩：跳过它。
            continue
    return None


def start(project: str, ep: int, style: str,
          budget_limit_cny: Optional[float] = None) -> Dict[str, object]:
    """创建（或复用）一个单集 run。同 project+ep 已有 queued/running → 同一个 id。"""
    if not project or not str(project).strip():
        raise PipelineError(422, "缺少必需参数 project")
    project_path = os.path.abspath(str(project))
    if not os.path.isdir(project_path):
        raise PipelineError(404, "剧目不存在：%s" % project_path)
    try:
        ep_num = int(ep)
    except (TypeError, ValueError):
        raise PipelineError(422, "episode 必须是正整数")
    if ep_num <= 0:
        raise PipelineError(422, "episode 必须是正整数")
    style_value = str(style or "").strip()
    if not style_value:
        raise PipelineError(422, "缺少必需参数 style", {"problems": [{"field": "style"}]})

    with _LOCK:
        existing = _find_reusable(project_path, ep_num)
        if existing is not None:
            return {"ok": True, "run_id": existing.id, "reused": True,
                    "status": existing.status, "run": existing}

        run = RunState(
            id="run_%s_%s" % (datetime.now().strftime("%Y%m%d_%H%M%S"), secrets.token_hex(3)),
            project=project_path,
            ep=ep_num,
            style=style_value,
            status="queued",
            stages=_new_stages(ep_num),
            current_ep=ep_num,
            needs_input=None,
            created_at=_now(),
            updated_at=_now(),
            budget={"limit_cny": None if budget_limit_cny is None else float(budget_limit_cny),
                    "estimated_cny": None, "spent_cny": 0.0, "approved": False},
            pid=os.getpid(),
        )
        _event(run, "run.started", "", "已排队：第 %d 集" % ep_num)
        save_run(run)
        result = {"ok": True, "run_id": run.id, "reused": False,
                  "status": run.status, "run": run}
    # P6：只在新任务开始时检查旧记录；默认 dry-run，归档异常不影响本次启动。
    run_archive.maybe_archive(project_path)
    return result


# ───────────────────────── 预算 / 付费确认 ─────────────────────────


def _ensure_budget(run: RunState, backend: DramaBackend) -> Optional[RunState]:
    """出片前的唯一付费闸门：没有用户确认就绝不执行付费动作。"""
    if bool(run.budget.get("approved")):
        return None
    preview = backend.preview_paid(run.project, run.ep)
    amount = preview.get("estimated_cny")
    limit = run.budget.get("limit_cny")
    token = secrets.token_hex(8)
    run.budget.update({
        "estimated_cny": amount,
        "limit_cny": limit,
        "unknown_pricing": bool(preview.get("unknown_pricing")),
        "approved": False,
        "confirm_token": token,
        "quoted_at": _now(),
    })
    over = (amount is not None and limit is not None and float(amount) > float(limit))
    if amount is None:
        reason = "出片报价暂时不可知（按实际用量结算），确认后才开始出片。"
        title = "本次出片费用按实际用量结算"
    elif over:
        reason = "本次出片预计 ¥%.2f，超过你设定的 ¥%.2f，确认后继续。" % (float(amount), float(limit))
        title = "本次出片预计 ¥%.2f，超过预算 ¥%.2f" % (float(amount), float(limit))
    else:
        reason = "本次出片预计 ¥%.2f，确认后开始出片（不会静默扣费）。" % float(amount)
        title = reason
    details = {"estimated_cny": amount, "limit_cny": limit,
               "unknown_pricing": bool(preview.get("unknown_pricing")),
               "per_episode": [{"ep": run.ep, "cny": amount}]}
    run.budget["over_limit"] = over
    render = _stage(run, "render")
    render["label"] = "等待确认出片报价"
    _raise_interrupt(run, INTERRUPT_BUDGET, "render", reason, details)
    # 把更友好的标题补进打断体（_raise_interrupt 已落盘，这里只改内存并重存）。
    if run.needs_input:
        run.needs_input["title"] = title
        run.needs_input["confirm_token"] = token
    save_run(run)
    return run


# ───────────────────────── 取消 ─────────────────────────


def cancel_requested(run_id: str) -> bool:
    """推进循环在每个阶段边界问这一句：取消只在这里收割，不在半路杀进程。"""
    with _LOCK:
        flag = _CANCEL_FLAGS.get(str(run_id or ""))
    return bool(flag and flag.is_set())


def _finish_cancelled(run: RunState) -> RunState:
    """取消落成终态：保留已完成阶段与已落盘产物，不写 failed、不留错误文案。

    与 failed 的差别就在这三行：status 不同、last_error 清空、事件类型不同。
    用户主动终止后再看列表，不应看到「失败」。
    """
    run.status = "cancelled"
    run.last_error = ""
    run.pid = 0
    _clear_interrupt(run)
    stage = _active_stage(run)
    if stage is not None:
        stage["state"] = "cancelled"
    _event(run, "run.cancelled", str((stage or {}).get("key") or ""),
           "第 %d 集已取消（已完成阶段保留）" % run.ep)
    save_run(run)
    return run


def request_cancel(run_id: str, project: Optional[str] = None) -> Dict[str, object]:
    """取消一次运行，返回对外快照。

    两条路径，保证「取消不会悬空」：
    - 有推进线程持有 run 锁：只置标记，由 advance 在下一个阶段边界落 cancelled；
    - 没有推进线程（queued / 遗留 running）：请求线程自己写盘，避免永久卡在 running。
    已 cancelled 幂等返回；done/failed 是别的终态，取消要显式 409，不能假装成功。
    """
    run_id = str(run_id or "").strip()
    if not run_id:
        raise PipelineError(422, "缺少 run_id")
    if project:
        run = load_run(project, run_id)
    else:
        project, run = find_run(run_id)
    with _LOCK:
        run = load_run(project, run_id)
        if run.status == "cancelled":
            return {"run_id": run.id, "status": "cancelled", "cancel_requested": True}
        if run.status in ("done", "failed"):
            raise PipelineError(409, "该运行已结束（%s），无法取消" % run.status,
                                {"run_id": run.id, "status": run.status})
        _cancel_flag(run.id).set()
        lock = _run_lock(run.id)
        if lock.acquire(blocking=False):
            try:
                _finish_cancelled(run)
                return {"run_id": run.id, "status": "cancelled",
                        "cancel_requested": True}
            finally:
                lock.release()
        # 推进线程还在：标记已置，它会在阶段边界把终态写下去。
        return {"run_id": run.id, "status": run.status, "cancel_requested": True}


# ───────────────────────── 推进 ─────────────────────────


def _execute_with_retry(run: RunState, backend: DramaBackend, stage_key: str,
                        action: str) -> Dict[str, object]:
    """执行一个动作；格式/结构类失败先 auto_fix，再复查 1 次（§3.4/§4.4）。"""
    result = backend.execute(run.project, run.ep, action, stage_key)
    if result.get("ok"):
        return result
    if not result.get("retryable"):
        return result
    attempt_key = "%s:%s" % (stage_key, action)
    attempts = int(run.attempts.get(attempt_key, 0))
    if attempts >= MAX_RETRY:
        return result
    run.attempts[attempt_key] = attempts + 1
    _event(run, "retry.scheduled", stage_key,
           "自动修复后复查（%d/%d）" % (attempts + 1, MAX_RETRY), action=action)
    fixed = backend.auto_fix(run.project, run.ep, stage_key)
    if not fixed:
        return result
    _event(run, "gate.degraded", stage_key, "已自动修正格式/结构问题", action=action)
    return backend.execute(run.project, run.ep, action, stage_key)


def advance(run: RunState, backend: Optional[DramaBackend] = None) -> RunState:
    """循环问 next → 执行下一个可自动动作，直到 done / needs_input / failed。"""
    backend = backend or default_backend()
    if run.status in ("done", "cancelled"):
        return run
    lock = _run_lock(run.id)
    if not lock.acquire(blocking=False):
        # 同一 run 已有推进线程：直接返回当前快照，避免双跑。
        return run
    try:
        run.status = "running"
        run.pid = os.getpid()
        _clear_interrupt(run)
        save_run(run)
        no_progress = 0
        last_decision: Optional[str] = None

        for _step in range(MAX_LOOP_STEPS):
            # 阶段边界收割取消：不打断正在执行的步骤，但绝不再开新步骤。
            # 若取消到达时五段已全部完成，就让它按 done 收尾：那是事实，不是取消。
            if cancel_requested(run.id) and _active_stage(run) is not None:
                return _finish_cancelled(run)
            stage = _active_stage(run)
            if stage is None:
                run.status = "done"
                run.last_error = ""
                _event(run, "run.done", "", "第 %d 集全部完成" % run.ep)
                save_run(run)
                return run

            key = str(stage.get("key"))
            stage["state"] = "running"
            stage["ep"] = run.ep
            run.current_ep = run.ep

            if key in ("episodes", "script", "storyboard"):
                decision = backend.next_step(run.project, run.ep)
                blocking = str(decision.get("blocking") or "")
                if blocking:
                    _raise_interrupt(run, blocking, key,
                                     str(decision.get("reason") or decision.get("human") or "来源覆盖失败"),
                                     {"human": decision.get("human")})
                    return run
                decision_stage = str(decision.get("stage") or key)
                if decision_stage != key:
                    # ledger 已经越过这一段：把中间阶段补成 done（只进不退）。
                    _mark_done_through(run, str(_previous_key(decision_stage)))
                    save_run(run)
                    continue
                layer = str(decision.get("layer") or "")
                if layer == "unknown":
                    _raise_interrupt(run, INTERRUPT_GATE, key,
                                     "无法判定下一步：%s" % (decision.get("human") or "ledger next 无输出"),
                                     {"human": decision.get("human")})
                    return run
                if layer == "done":
                    _mark_done_through(run, key)
                    save_run(run)
                    continue

                stage["progress"] = max(float(stage.get("progress") or 0.0),
                                        LAYER_FRACTION.get(layer, 0.5))
                stage["label"] = _label(key, run.ep, stage["progress"], human=str(decision.get("human") or ""))
                signature = "%s/%s/%s" % (key, layer, decision.get("action"))
                if signature == last_decision:
                    no_progress += 1
                else:
                    no_progress = 0
                    last_decision = signature
                if no_progress >= 3:
                    _raise_interrupt(run, INTERRUPT_GATE, key,
                                     "第 %d 集在「%s」连续 %d 次没有推进，已停止自动重试。"
                                     % (run.ep, STAGE_LABELS.get(key, key), no_progress + 1),
                                     {"layer": layer})
                    return run

                result = _execute_with_retry(run, backend, key, str(decision.get("action") or ""))
                if not result.get("ok"):
                    _fail_from_result(run, key, result)
                    return run
                stage["progress"] = max(float(stage.get("progress") or 0.0),
                                        float(result.get("progress") or 0.85))
                stage["label"] = _label(key, run.ep, stage["progress"], human=str(result.get("reason") or ""))
                _event(run, "stage.progress", key, stage["label"],
                       layer=layer, action=decision.get("action"))
                save_run(run)
                continue

            # render / delivery：`next` 没有这两段的决策，由本模块顺序推进。
            if key == "render":
                pending = _ensure_budget(run, backend)
                if pending is not None:
                    return run
                result = _execute_with_retry(run, backend, "render", "render")
                if not result.get("ok"):
                    _fail_from_result(run, "render", result)
                    return run
                stage["state"] = "done"
                stage["progress"] = 1.0
                stage["label"] = "第 %d 集已出片" % run.ep
                _event(run, "stage.done", "render", stage["label"])
                save_run(run)
                continue

            if key == "delivery":
                result = _execute_with_retry(run, backend, "delivery", "delivery")
                if not result.get("ok"):
                    _fail_from_result(run, "delivery", result)
                    return run
                stage["state"] = "done"
                stage["progress"] = 1.0
                stage["label"] = "已拼接并打包"
                _event(run, "stage.done", "delivery", stage["label"])
                save_run(run)
                continue

            # 五段之外的 key 不应出现；出现即视为状态损坏。
            _raise_interrupt(run, INTERRUPT_GATE, key, "未知阶段：%s" % key)
            return run

        _raise_interrupt(run, INTERRUPT_GATE, str(_active_stage(run).get("key") if _active_stage(run) else "episodes"),
                         "单集编排超过 %d 步仍未收敛，已停止。" % MAX_LOOP_STEPS)
        return run
    except PipelineError:
        raise
    except Exception as error:  # 不写裸 except：这是最后一道进程级保护
        # 取消导致的异常（含 llm_cancellation 抛出的 InterruptedError 子类）
        # 是「用户终止」，不是「系统失败」，不能落成 failed。
        if cancel_requested(run.id) or isinstance(error, InterruptedError):
            return _finish_cancelled(run)
        run.status = "failed"
        run.last_error = str(error)[:500]
        _event(run, "run.failed", "", run.last_error)
        save_run(run)
        return run
    finally:
        lock.release()


def _previous_key(key: str) -> str:
    try:
        index = STAGE_KEYS.index(key)
    except ValueError:
        return key
    return STAGE_KEYS[max(0, index - 1)]


def _label(key: str, ep: int, progress: float, human: str = "") -> str:
    if human:
        return human[:120]
    base = {
        "episodes": "正在把原著切成 1 集",
        "script": "正在写第 %d 集剧本" % ep,
        "storyboard": "正在拆第 %d 集分镜" % ep,
        "render": "正在出第 %d 集" % ep,
        "delivery": "正在拼接与打包",
    }.get(key, key)
    return "%s（%d%%）" % (base, int(max(0.0, min(1.0, progress)) * 100))


def _fail_from_result(run: RunState, stage_key: str, result: Dict[str, object]) -> RunState:
    kind = str(result.get("kind") or "gate")
    reason = str(result.get("reason") or "自动执行失败")
    if kind == "asset":
        return _raise_interrupt(run, INTERRUPT_ASSET, stage_key, reason,
                                {"diagnostics": result.get("diagnostics") or []})
    if kind == "source":
        return _raise_interrupt(run, INTERRUPT_SOURCE, stage_key, reason,
                                {"diagnostics": result.get("diagnostics") or []})
    stage = _stage(run, stage_key)
    stage["state"] = "failed"
    return _raise_interrupt(run, INTERRUPT_GATE, stage_key,
                            "自动重试后仍未通过：%s" % reason,
                            {"diagnostics": result.get("diagnostics") or [],
                             "attempts": run.attempts})


# ───────────────────────── 续跑 ─────────────────────────


def _resume_prepare_locked(run: RunState, confirm_token: Optional[str],
                           backend: DramaBackend) -> Tuple[RunState, bool]:
    """持 ``_LOCK`` 完成续跑的校验与状态推进，返回 (run, 是否需要 advance)。

    第二项为 ``True`` 表示状态已落到 ``running`` 并 save_run，后续可以交给
    ``advance``；``done`` 的 run 直接返回 ``False``，避免重复推进。

    调用方必须已持有 ``_LOCK``：预算 token 复核等必须在请求线程内完成，
    否则 409 会退化成后台失败。
    """
    if run.status == "done":
        return run, False
    if run.status == "cancelled":
        raise PipelineError(409, "该运行已取消，如需继续请重新开始",
                            {"run_id": run.id, "status": "cancelled"})
    interrupt = run.needs_input or {}
    code = str(interrupt.get("code") or "")

    if run.status == "interrupted" and not code:
        run.status = "running"
        _event(run, "run.resumed", "", "服务重启后续跑")
        save_run(run)
        return run, True

    if code == INTERRUPT_BUDGET:
        token = str(confirm_token or "").strip()
        expected = str(run.budget.get("confirm_token") or "")
        if not token or not expected or not secrets.compare_digest(token, expected):
            # 只报「不匹配」，不把任何一方 token 写进文案/事件。
            raise PipelineError(409, "预算未确认：confirm_token 不匹配", {
                "run_id": run.id, "status": "needs_input",
                "needs_input": run.needs_input})
        amount = run.budget.get("estimated_cny")
        run.budget["approved"] = True
        run.budget["approved_at"] = _now()
        run.budget["approved_amount_cny"] = amount
        run.budget.pop("confirm_token", None)
        _clear_interrupt(run)
        run.status = "running"
        _event(run, "interrupt.resolved", "render",
               "用户已确认出片报价 ¥%s" % ("未知" if amount is None else "%.2f" % float(amount)))
        save_run(run)
        return run, True

    if code == INTERRUPT_SOURCE:
        backend.replan(run.project, run.ep)
        _clear_interrupt(run)
        run.status = "running"
        stage = _stage(run, str(interrupt.get("stage") or "episodes"))
        stage["state"] = "running"
        stage["progress"] = min(float(stage.get("progress") or 0.0), 0.2)
        save_run(run)
        return run, True

    if code == INTERRUPT_ASSET:
        _clear_interrupt(run)
        run.status = "running"
        save_run(run)
        return run, True

    if code == INTERRUPT_GATE:
        _clear_interrupt(run)
        run.status = "running"
        for key in list(run.attempts):
            if key.startswith(str(interrupt.get("stage") or "")):
                run.attempts.pop(key, None)
        stage_key = str(interrupt.get("stage") or _active_stage(run).get("key"))
        _stage(run, stage_key)["state"] = "running"
        save_run(run)
        return run, True

    # 没有打断但也不是 running：按当前阶段继续（例如 failed 的恢复）。
    run.status = "running"
    save_run(run)
    return run, True


def resume(run_id: str, confirm_token: Optional[str] = None,
           backend: Optional[DramaBackend] = None,
           project: Optional[str] = None) -> RunState:
    """从打断点/中断点续跑（同步跑完整条流水线）。

    - BUDGET：必须带与 run 内一致的 confirm_token，服务端复核后才放行；
    - SOURCE_COVERAGE：重跑来源切片（replan），随后继续；
    - ASSET_MISSING：清掉打断后由 next 重新判定（仍未补齐会再次打断）；
    - GATE_FAILED：清空该阶段重试计数，按"人工已修复"继续；
    - interrupted：直接回到当前阶段。

    HTTP 入口已改用 :func:`resume_async`；本函数保留同步语义给
    ``resume_interrupted`` 等后台调用方。
    """
    if project:
        run = load_run(project, run_id)
    else:
        _project, run = find_run(run_id)
    backend = backend or default_backend()

    with _LOCK:
        run, need_advance = _resume_prepare_locked(run, confirm_token, backend)
        if not need_advance:
            return run
        return advance(run, backend)


def resume_async(run_id: str, confirm_token: Optional[str] = None,
                 project: Optional[str] = None,
                 backend: Optional[DramaBackend] = None) -> RunState:
    """续跑的服务端入口：请求线程只做校验与状态推进，advance 交给守护线程。

    与 :func:`resume` 的唯一差别是 advance 在后台执行：

    - 同步段（请求线程内、``_LOCK`` 内）：加载快照、预算 confirm_token 复核、
      replan、清打断、``status="running"``、save_run；
    - 异步段（守护线程）：重新加载快照后 ``advance``，异常落 failed + run.failed。

    因此 token 不匹配仍然同步抛 ``PipelineError(409)``；返回值是推进后的快照
    （``running``），不是流水线终态。
    """
    resolved_project = project
    if project:
        run = load_run(project, run_id)
    else:
        # find_run 的 _project 是唯一可用的定位线索：老快照缺 project 字段时，
        # 丢弃它会让后台线程用空路径 load_run 而静默失败（run 永久卡 running）。
        resolved_project, run = find_run(run_id)

    with _LOCK:
        run, need_advance = _resume_prepare_locked(
            run, confirm_token, backend or default_backend())
        if not need_advance:
            return run
        prepared = run

    # 后台线程重新 load_run 再推进：请求线程还要把 prepared 序列化给 HTTP，
    # 两个线程共享同一个 RunState 会读到写了一半的 stages。
    _advance_in_background(
        prepared.id, prepared.project or resolved_project or "", backend)
    return prepared


# ───────────────────────── 重启恢复 ─────────────────────────


def recover_all(root: Optional[str] = None) -> List[str]:
    """启动扫描：把仍标记为 running 的 run 置 interrupted（不自动扣费）。"""
    base = root or workspace_root()
    recovered: List[str] = []
    if not os.path.isdir(base):
        return recovered
    for path in _iter_run_files(base):
        try:
            raw = json.loads(core.read(path))
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(raw, dict) or str(raw.get("status")) != "running":
            continue
        # 启动扫描时进程内没有编排线程存活，running 一定是上次进程留下的。
        try:
            run = RunState.from_dict(raw, path=path)
        except UnsupportedRunSnapshot:
            # 高版本快照：既不能按低版本置 interrupted，也不能改文件；
            # 留给列表接口标记 unreadable，启动流程继续。
            continue
        run.status = "interrupted"
        run.needs_input = None
        run.pid = 0
        _event(run, "run.interrupted", "", "服务重启，已暂停在当前阶段")
        save_run(run)
        recovered.append(run.id)
    return recovered


def resume_interrupted(ids: List[str], backend: Optional[DramaBackend] = None) -> None:
    """后台续跑恢复出来的 run（每个 run 一个守护线程）。"""
    for run_id in ids:
        def _worker(rid: str = run_id) -> None:
            try:
                _project, run = find_run(rid)
                resume(rid, project=run.project, backend=backend)
            except PipelineError:
                return
            except Exception as error:  # 进程级兜底，不让线程静默崩掉
                try:
                    _project, run = find_run(rid)
                    run.status = "failed"
                    run.last_error = str(error)[:500]
                    _event(run, "run.failed", "", run.last_error)
                    save_run(run)
                except (PipelineError, OSError, ValueError):
                    return
        threading.Thread(target=_worker, daemon=True).start()


# ───────────────────────── 后台执行（server 用） ─────────────────────────


def _advance_in_background(run_id: str, project: str,
                           backend: Optional[DramaBackend] = None) -> None:
    """起守护线程推进一步到底（到下一个打断点 / done / failed）。

    线程内重新 ``load_run`` 而不是复用调用方对象：HTTP 请求线程可能还在序列化
    手里的快照，共享可变 RunState 会读到中间态。
    """
    def _worker() -> None:
        try:
            run = load_run(project, run_id)
            advance(run, backend)
        except PipelineError:
            return
        except Exception as error:
            try:
                run = load_run(project, run_id)
                if cancel_requested(run_id):
                    _finish_cancelled(run)
                    return
                run.status = "failed"
                run.last_error = str(error)[:500]
                _event(run, "run.failed", "", run.last_error)
                save_run(run)
            except (PipelineError, OSError, ValueError):
                return
    threading.Thread(target=_worker, daemon=True).start()


def run_async(run_id: str, project: str,
              backend: Optional[DramaBackend] = None) -> None:
    _advance_in_background(run_id, project, backend)


# ───────────────────────── 骨架自检（无副作用） ─────────────────────────


def _self_test() -> int:
    """只验状态机骨架：解析 + 五段 + 打断文案，不触项目/网络。"""
    assert parse_next_output("本集缺：台账")["action"] == "init"
    assert parse_next_output("缺：原文切片 chapters/ch-003.txt")["blocking"] == INTERRUPT_SOURCE
    assert parse_next_output("缺：剧本 scripts/ep-001.md")["stage"] == "script"
    assert parse_next_output("三层产物齐")["layer"] == "done"
    stages = _new_stages(3)
    assert [s["key"] for s in stages] == list(STAGE_KEYS)
    assert {s["state"] for s in stages} == {"pending"}
    print("✓ pipeline_run 骨架自检通过")
    return 0


def _upgrade_runs(root: str, dry_run: bool = False) -> int:
    """显式升级入口：只写版本低于当前的文件，逐文件打印结果。"""
    upgraded = skipped = 0
    for path in _iter_run_files(os.path.abspath(root)):
        name = os.path.basename(path)
        try:
            if dry_run:
                raw = json.loads(core.read(path))
                if not isinstance(raw, dict):
                    raise PipelineError(500, "run 记录损坏：不是 JSON 对象")
                needs = _snapshot_version(raw, path) < RUN_SCHEMA_VERSION
            else:
                needs = upgrade_run_file(path)
        except PipelineError as error:
            print("[SKIP] %s：%s" % (name, error))
            skipped += 1
            continue
        if needs:
            print("[UPGRADE] %s → v%d" % (name, RUN_SCHEMA_VERSION))
            upgraded += 1
        else:
            skipped += 1
    print("完成：升级 %d 个，跳过 %d 个%s"
          % (upgraded, skipped, "（dry-run 未写盘）" if dry_run else ""))
    return 0


def main(argv=None) -> int:
    """库文件入口：`--self-test` 跑骨架判据；`--upgrade-runs` 显式升级旧快照。"""
    parser = argparse.ArgumentParser(
        description="单集一键编排（库文件；--self-test 单跑状态机判据）")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--upgrade-runs", metavar="ROOT", default=None,
                        help="把 ROOT 下版本低于 v%d 的 run 快照显式升级" % RUN_SCHEMA_VERSION)
    parser.add_argument("--dry-run", action="store_true",
                        help="与 --upgrade-runs 连用：只打印，不写盘")
    args = parser.parse_args(argv)
    if args.upgrade_runs:
        return _upgrade_runs(args.upgrade_runs, dry_run=args.dry_run)
    return _self_test()


if __name__ == "__main__":
    sys.exit(main())