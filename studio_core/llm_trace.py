#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：库文件，判据由 tests/test_llm_trace.py 覆盖
"""llm_trace.py — LLM 调用留痕内核（文件式，对标 Langfuse 的 generation 概念）。

每次 LLM 逻辑调用落一条 trace 记录（一个 json 文件），供任务详情「模型调用」
视图排障：提示词原文、模型原始返回、门禁结果、耗时与状态。设计纪律：

  - 默认开启（``NOVEL2DRAMA_LLM_TRACE`` 未设即开；"0"/"false"/"off" 关闭）：
    留痕是本功能的交付目的，开关只作紧急回退；
  - 存储 ``<trace_root()>/<dir_key>/<trace_id>.json``，``dir_key =
    job_id || run_id || "_adhoc"``，tempfile + ``os.replace`` 原子写——与
    ``llm_cache.py`` 同一套纪律；留痕是排障数据不是用户资产，
    clean_workspace 清掉 ``.tmp/llm_trace`` 整目录是预期行为；
  - 本模块任何公共函数绝不抛异常：I/O / 参数异常一律吞掉并返回默认值
    （""/None/False/0），留痕绝不打断业务调用；
  - 运行期膨胀保险：finish 落盘前全目录文件数超 ``prune`` 默认上限时，
    按 mtime 自动淘汰最旧约 20%。
"""

from __future__ import annotations

import contextvars
import json
import os
import re
import tempfile
import time
import uuid
from typing import Any, Dict, List, Optional

TRACE_ENV = "NOVEL2DRAMA_LLM_TRACE"
TRACE_DIR_ENV = "NOVEL2DRAMA_LLM_TRACE_DIR"
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_MAX_FILES = 5000
# trace_id 是 begin 生成的 uuid4().hex；严格校验同时挡住路径注入。
_TRACE_ID_RE = re.compile(r"[0-9a-f]{32}")

# job/run 维度由 worker 等入口 set/reset；trace 维度由 begin 写、门禁补笔侧读。
_JOB_ID_VAR: contextvars.ContextVar[str] = contextvars.ContextVar("llm_trace_job_id", default="")
_RUN_ID_VAR: contextvars.ContextVar[str] = contextvars.ContextVar("llm_trace_run_id", default="")
_CURRENT_TRACE_ID: contextvars.ContextVar[str] = contextvars.ContextVar("llm_trace_trace_id", default="")


def trace_enabled() -> bool:
    try:
        raw = str(os.environ.get(TRACE_ENV, "") or "").strip().lower()
        return raw not in ("0", "false", "off")
    except Exception:
        return False


def trace_root() -> str:
    try:
        env_dir = str(os.environ.get(TRACE_DIR_ENV, "") or "").strip()
        if env_dir:
            return env_dir
        # 持久化在 .studio/llm_trace（与 studio.db 同属 runtime 真相区，受 AGENTS.md §4 保护，不被 clean_workspace 误删）
        return os.path.join(_ROOT, ".studio", "llm_trace")
    except Exception:
        return os.path.join(tempfile.gettempdir(), "llm_trace")


def _all_roots() -> List[str]:
    """返回所有可能存放 trace 的根目录（主目录优先，兼顾旧版 .tmp/llm_trace 历史记录）。"""
    roots = [trace_root()]
    legacy_tmp = os.path.join(_ROOT, ".tmp", "llm_trace")
    if os.path.isdir(legacy_tmp) and not _same_path(legacy_tmp, roots[0]):
        roots.append(legacy_tmp)
    return roots


def set_context(job_id: str = "", run_id: str = "") -> Any:
    try:
        return (
            _JOB_ID_VAR.set(str(job_id or "")),
            _RUN_ID_VAR.set(str(run_id or "")),
        )
    except Exception:
        return None


def reset_context(token: Any) -> None:
    try:
        job_token, run_token = token
        _JOB_ID_VAR.reset(job_token)
        _RUN_ID_VAR.reset(run_token)
    except Exception:
        pass


def current_trace_id() -> str:
    try:
        return _CURRENT_TRACE_ID.get()
    except Exception:
        return ""


def begin(stage: str, model: str, *, base_url: str = "", temperature: Any = None,
          schema_name: str = "", messages: Any = None, job_id: str = "",
          run_id: str = "") -> str:
    """开启一条 trace：生成 trace_id、立即原子落盘占位记录并写入上下文。

    job/run 缺省取 contextvar；开关关闭时返回 ""（后续 finish/attach_gate
    对空 id 一律 no-op）。占位 status 用 "error"——进程在 finish 前崩溃时
    残留记录按未收口（异常）解读。
    """
    try:
        if not trace_enabled():
            return ""
        trace_id = uuid.uuid4().hex
        record = {
            "trace_id": trace_id,
            "job_id": str(job_id or "").strip() or _JOB_ID_VAR.get(),
            "run_id": str(run_id or "").strip() or _RUN_ID_VAR.get(),
            "stage": str(stage or ""),
            "model": str(model or ""),
            "base_url": str(base_url or ""),
            "temperature": temperature,
            "schema_name": str(schema_name or ""),
            "messages": messages,
            "raw_output": "",
            "status": "error",
            "error": "",
            "finish_reason": "",
            "cache_hit": False,
            "attempts": 1,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "duration_ms": 0,
            "started_at": time.time(),
            "completed_at": 0.0,
            "gate": None,
        }
        _CURRENT_TRACE_ID.set(trace_id)
        _write(record)
        return trace_id
    except Exception:
        return ""


def finish(trace_id: str, *, status: str, raw_output: str = "", duration_ms: int = 0,
           error: str = "", finish_reason: str = "", cache_hit: bool = False,
           attempts: int = 1, model: str = "", prompt_tokens: int = 0,
           completion_tokens: int = 0, total_tokens: int = 0) -> None:
    """收口一条 trace：read-modify-write 覆盖既有记录，重复调用以最后一次为准。

    ``model`` 非空时覆盖 begin 登记的 model（候选链最终产出者）；status 非
    枚举值收敛为 "error"。
    """
    try:
        trace_id = str(trace_id or "").strip()
        if not trace_id or not _TRACE_ID_RE.fullmatch(trace_id):
            return
        record = _load(trace_id)
        if record is None:
            # begin 占位记录缺失（写盘失败/文件被清）：用当前上下文重建最小
            # 记录，保证 finish 传来的收口状态至少留痕。
            record = {
                "trace_id": trace_id,
                "job_id": _JOB_ID_VAR.get(),
                "run_id": _RUN_ID_VAR.get(),
                "stage": "",
                "model": "",
                "base_url": "",
                "temperature": None,
                "schema_name": "",
                "messages": None,
                "raw_output": "",
                "status": "error",
                "error": "",
                "finish_reason": "",
                "cache_hit": False,
                "attempts": 1,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "duration_ms": 0,
                "started_at": time.time(),
                "completed_at": 0.0,
                "gate": None,
            }
        normalized = str(status or "").strip()
        record["status"] = normalized if normalized in ("ok", "cache_hit", "error", "refusal", "cancelled") else "error"
        record["raw_output"] = str(raw_output or "")
        record["error"] = str(error or "")
        record["finish_reason"] = str(finish_reason or "")
        record["cache_hit"] = bool(cache_hit)
        try:
            record["attempts"] = int(attempts)
        except (TypeError, ValueError):
            record["attempts"] = 1
        try:
            record["duration_ms"] = int(duration_ms)
        except (TypeError, ValueError):
            record["duration_ms"] = 0
        try:
            record["prompt_tokens"] = max(0, int(prompt_tokens or 0))
        except (TypeError, ValueError):
            record["prompt_tokens"] = 0
        try:
            record["completion_tokens"] = max(0, int(completion_tokens or 0))
        except (TypeError, ValueError):
            record["completion_tokens"] = 0
        try:
            tot = int(total_tokens or 0)
            record["total_tokens"] = tot if tot > 0 else (record["prompt_tokens"] + record["completion_tokens"])
        except (TypeError, ValueError):
            record["total_tokens"] = record["prompt_tokens"] + record["completion_tokens"]
        final_model = str(model or "").strip()
        if final_model:
            record["model"] = final_model
        record["completed_at"] = time.time()
        _maybe_prune()
        _write(record)
    except Exception:
        pass


def record_preflight_error(stage: str, model: str, error: str, *, job_id: str = "",
                           run_id: str = "", messages: Any = None) -> str:
    """记录一次未发起网络请求的前置/配置/降级错误（对标 Langfuse error span）。
    
    用于在网关未配置 API Key、参数校验失败或降级为规则兜底时留痕，
    避免任务中心模型调用出现毫无原因的空白。
    """
    try:
        tid = begin(stage, model, messages=messages, job_id=job_id, run_id=run_id)
        if tid:
            finish(tid, status="error", error=str(error or "")[:500], duration_ms=0, attempts=1, model=model)
        return tid
    except Exception:
        return ""


def attach_gate(trace_id: str, gate_name: str, ok: bool, errors: List[str]) -> bool:
    """门禁补笔：整体覆盖同一条 trace 的 gate 字段（多次补笔最后写入为准）。

    对不存在/已损坏的 trace 文件返回 False，绝不抛错；空 trace_id no-op。
    """
    try:
        trace_id = str(trace_id or "").strip()
        if not trace_id or not _TRACE_ID_RE.fullmatch(trace_id):
            return False
        record = _load(trace_id)
        if record is None:
            return False
        record["gate"] = {
            "name": str(gate_name or ""),
            "ok": bool(ok),
            "errors": [str(item) for item in (errors or [])],
        }
        return _write(record)
    except Exception:
        return False


def traces_for_job(job_id: str, alt_ids: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """任务维度摘要：started_at 降序；剔除 messages/raw_output 大字段。

    直查同名目录（目录名即 job_id 或 alt_ids 中的别名）＋扫描其余目录内记录的
    job_id/run_id 字段兜底匹配。同时跨越主根目录 (.studio) 与旧根目录 (.tmp) 查询。
    附带 raw_chars/has_messages/tokens 等派生字段，支撑任务详情摘要。
    """
    try:
        job_id = str(job_id or "").strip()
        if not job_id:
            return []
        target_ids = {job_id}
        if alt_ids:
            for alt in alt_ids:
                s = str(alt or "").strip()
                if s:
                    target_ids.add(s)

        matched: List[Dict[str, Any]] = []
        seen = set()

        for root in _all_roots():
            if not os.path.isdir(root):
                continue
            try:
                names = sorted(os.listdir(root))
            except OSError:
                continue

            scan_dirs: List[str] = []
            primary_dirs: List[str] = []
            for tid in target_ids:
                primary_dirs.append(os.path.join(root, _safe_dir_key(tid)))

            for name in names:
                full = os.path.join(root, name)
                if not os.path.isdir(full):
                    continue
                if any(_same_path(full, p) for p in primary_dirs):
                    scan_dirs.insert(0, full)
                else:
                    scan_dirs.append(full)

            for scan_dir in scan_dirs:
                try:
                    fnames = sorted(os.listdir(scan_dir))
                except OSError:
                    continue
                is_primary = any(_same_path(scan_dir, p) for p in primary_dirs)
                for fname in fnames:
                    if not fname.endswith(".json"):
                        continue
                    record = _load_path(os.path.join(scan_dir, fname))
                    if record is None:
                        continue
                    if not is_primary:
                        rec_job = str(record.get("job_id") or "").strip()
                        rec_run = str(record.get("run_id") or "").strip()
                        if rec_job not in target_ids and rec_run not in target_ids:
                            continue
                    key = str(record.get("trace_id") or fname)
                    if key in seen:
                        continue
                    seen.add(key)
                    matched.append(record)

        def _started(item: Dict[str, Any]) -> float:
            try:
                return float(item.get("started_at") or 0.0)
            except (TypeError, ValueError):
                return 0.0

        matched.sort(key=_started, reverse=True)
        summaries: List[Dict[str, Any]] = []
        for record in matched:
            summary = {key: value for key, value in record.items()
                       if key not in ("messages", "raw_output")}
            summary["raw_chars"] = len(str(record.get("raw_output") or ""))
            summary["has_messages"] = bool(record.get("messages"))
            summary["prompt_tokens"] = int(record.get("prompt_tokens") or 0)
            summary["completion_tokens"] = int(record.get("completion_tokens") or 0)
            summary["total_tokens"] = int(record.get("total_tokens") or 0)
            summaries.append(summary)
        return summaries
    except Exception:
        return []


def trace_detail(trace_id: str) -> Optional[Dict[str, Any]]:
    """单条 trace 全字段；无记录返回 None。"""
    try:
        trace_id = str(trace_id or "").strip()
        if not trace_id or not _TRACE_ID_RE.fullmatch(trace_id):
            return None
        record = _load_path(_find_path(trace_id))
        if record is None:
            return None
        return dict(record)
    except Exception:
        return None


def prune(max_files: int = 5000) -> int:
    """按 mtime 淘汰最旧记录直到不超上限（至少淘汰约 20%）；返回淘汰数。"""
    try:
        max_files = int(max_files)
    except (TypeError, ValueError):
        return 0
    if max_files <= 0:
        return 0
    try:
        entries: List[Any] = []
        root = trace_root()
        for dirpath, _dirnames, filenames in os.walk(root):
            for fname in filenames:
                if not fname.endswith(".json"):
                    continue
                path = os.path.join(dirpath, fname)
                try:
                    entries.append((os.path.getmtime(path), path))
                except OSError:
                    continue
        overflow = len(entries) - max_files
        if overflow <= 0:
            return 0
        evict = max(overflow, int(max_files * 0.2))
        evict = min(evict, len(entries))
        entries.sort()
        removed = 0
        for _mtime, path in entries[:evict]:
            try:
                os.unlink(path)
                removed += 1
            except OSError:
                continue
        return removed
    except Exception:
        return 0


# ───────────────────────── 内部实现（非公共面） ─────────────────────────


def _safe_dir_key(*values: Any) -> str:
    """dir_key = job_id || run_id || "_adhoc"；清洗路径分隔符防目录逃逸。"""
    for value in values:
        key = str(value or "").strip().replace("\\", "_").replace("/", "_")
        if key:
            return key
    return "_adhoc"


def _same_path(left: str, right: str) -> bool:
    try:
        return os.path.normcase(os.path.abspath(left)) == os.path.normcase(os.path.abspath(right))
    except Exception:
        return left == right


def _write(record: Dict[str, Any]) -> bool:
    """原子写入（tempfile + os.replace）；任何 I/O 失败返回 False 不抛错。"""
    try:
        trace_id = str(record.get("trace_id") or "").strip()
        if not trace_id or not _TRACE_ID_RE.fullmatch(trace_id):
            return False
        target_dir = os.path.join(
            trace_root(), _safe_dir_key(record.get("job_id"), record.get("run_id"))
        )
        os.makedirs(target_dir, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".trace-", suffix=".tmp", dir=target_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(record, stream, ensure_ascii=False, default=str)
            os.replace(temp, os.path.join(target_dir, trace_id + ".json"))
        except BaseException:
            try:
                os.unlink(temp)
            except OSError:
                pass
            raise
        return True
    except Exception:
        return False


def _load_path(path: Optional[str]) -> Optional[Dict[str, Any]]:
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as stream:
            record = json.load(stream)
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    return record


def _find_path(trace_id: str) -> Optional[str]:
    """定位 trace 文件：优先当前上下文目录，miss 时遍历其余子目录兜底（跨所有 roots）。"""
    try:
        fname = trace_id + ".json"
        preferred = _safe_dir_key(_JOB_ID_VAR.get(), _RUN_ID_VAR.get())
        for root in _all_roots():
            if not os.path.isdir(root):
                continue
            try:
                names = sorted(os.listdir(root))
            except OSError:
                continue
            candidates: List[str] = []
            if preferred:
                candidates.append(preferred)
            for name in names:
                if name != preferred:
                    candidates.append(name)
            for name in candidates:
                path = os.path.join(root, name, fname)
                if os.path.isfile(path):
                    return path
        return None
    except Exception:
        return None


def _load(trace_id: str) -> Optional[Dict[str, Any]]:
    return _load_path(_find_path(trace_id))


def _count_files() -> int:
    total = 0
    root = trace_root()
    for _dirpath, _dirnames, filenames in os.walk(root):
        total += sum(1 for fname in filenames if fname.endswith(".json"))
    return total


def _maybe_prune() -> None:
    """finish 落盘前的膨胀保险：全目录文件数超默认上限时自动淘汰。"""
    try:
        if _count_files() > DEFAULT_MAX_FILES:
            prune(DEFAULT_MAX_FILES)
    except Exception:
        pass