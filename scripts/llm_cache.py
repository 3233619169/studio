#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：库文件，判据由 tests/test_llm_cache.py 覆盖
"""llm_cache.py — 非流式结构化 LLM 调用的确定性结果缓存（stage|inputsHash 幂等）。

解决：同参数重入（页面重载重触发、流水线断点重跑、双击补发）对同一份
messages 全价重跑一次。设计纪律（对齐调用层三原则）：

  - 键 = sha256(stage|base_url|model|temperature|schema_name|messages 规范化
    JSON)：换供应商（同名模型）、模型换档、提示词改动、温度不同 → 不同键，
    绝不串味；
  - 只缓存**完整**结果（``_truncated`` 为假）；截断、拒答、解析失败、取消
    一律不缓存——不许用半截稿冒充「已经生成过」；
  - TTL 默认 12 小时（``llm_cache_ttl_hours``），0 = 关闭缓存（对 explicit
    调用同样生效）；过期即未命中，文件损坏按未命中处理并留给下次覆盖；
  - 启用范围分两层：白名单（``llm_cache_stages``，默认只开
    ``segment_completion`` 这类**代理驱动的修复型调用**——输入是项目当前
    状态的确定性函数，重入同输入就该同结果）之外，调用方可用
    ``explicit=True`` 对单个调用点显式开启（如剧本精修 / 分镜的 handler
    侧缓存：**校验通过才落缓存**，重入断点续跑复用，用户主动重 roll 因
    输入已变 / 显式 explicit=False 而自然绕开）。创意阶段不走客户端白名
    单缓存——未过校验的结果不配「已经生成过」；
  - 目录默认技能根 ``.tmp/llm_cache``（``NOVEL2DRAMA_LLM_CACHE_DIR`` 可
    覆盖）：缓存是省钱不是数据，clean_workspace 清掉是预期行为。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from typing import Any, Dict, List, Optional

CACHE_DIR_ENV = "NOVEL2DRAMA_LLM_CACHE_DIR"
# 全局配置没写过 llm_cache_stages 时的默认启用名单；写了（含空表）就按配置来。
DEFAULT_CACHE_STAGES = ("segment_completion",)
DEFAULT_TTL_HOURS = 12.0
_SAFE_KEY_RE = re.compile(r"[0-9a-f]{64}")


def cache_root() -> str:
    """缓存目录：env > 技能根 .tmp/llm_cache > 系统临时目录兜底。"""
    env_dir = str(os.environ.get(CACHE_DIR_ENV, "") or "").strip()
    if env_dir:
        return env_dir
    try:
        import studio_config
        return os.path.join(studio_config.get_skill_root(), ".tmp", "llm_cache")
    except Exception:
        return os.path.join(tempfile.gettempdir(), "novel2drama_llm_cache")


def _global_config() -> Dict[str, Any]:
    try:
        import studio_config
        return studio_config.load_global_config() or {}
    except Exception:
        return {}


def enabled_stages() -> List[str]:
    """当前启用的 stage 名单；配置未写该键时用内置默认。"""
    cfg = _global_config()
    if "llm_cache_stages" not in cfg:
        return list(DEFAULT_CACHE_STAGES)
    raw = cfg.get("llm_cache_stages")
    if isinstance(raw, str):
        raw = [part.strip() for part in raw.split(",") if part.strip()]
    if not isinstance(raw, list):
        return list(DEFAULT_CACHE_STAGES)
    return [str(item).strip() for item in raw if str(item).strip()]


def ttl_seconds() -> float:
    """缓存有效期（秒）；0 或负数 = 关闭缓存（lookup 永远未命中）。"""
    raw = _global_config().get("llm_cache_ttl_hours")
    if raw is None:
        raw = DEFAULT_TTL_HOURS
    try:
        hours = float(raw)
    except (TypeError, ValueError):
        hours = DEFAULT_TTL_HOURS
    if hours != hours or hours in (float("inf"), float("-inf")):
        return DEFAULT_TTL_HOURS * 3600.0
    return max(0.0, hours) * 3600.0


def enabled_for_stage(stage: str) -> bool:
    """该 stage 是否启用缓存；空 stage（未登记的调用）一律不缓存。"""
    return str(stage or "").strip() in enabled_stages()


def entry_key(stage: str, model: str, temperature: Any,
              schema_name: str, messages: Any, *,
              base_url: str = "", explicit: Optional[bool] = None) -> str:
    """计算缓存键；该调用不可缓存 / 关键参数缺失时返回空串（调用方跳过缓存）。

    ``explicit`` 是调用方对这次调用的缓存意图：
      - ``None``（缺省）：按白名单 ``llm_cache_stages`` 判定；
      - ``True``：显式要求缓存（校验型调用点自己把关），无视白名单；
      - ``False``：显式要求绕开（用户主动重 roll / 再来一版），永不缓存。
    ``base_url`` 进键：换供应商网关后同名模型不许互相回放。
    """
    stage = str(stage or "").strip()
    if not stage or not isinstance(messages, list) or not messages:
        return ""
    if explicit is False:
        return ""
    if explicit is None and not enabled_for_stage(stage):
        return ""
    temp = temperature if isinstance(temperature, (int, float)) else 0.3
    basis = {
        "stage": stage,
        "base_url": str(base_url or "").strip().rstrip("/"),
        "model": str(model or "").strip(),
        "temperature": round(float(temp), 6),
        "schema_name": str(schema_name or ""),
        "messages": messages,
    }
    blob = json.dumps(basis, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def lookup(key: str) -> Optional[Dict[str, Any]]:
    """取缓存；未过期且是完整 dict 才返回 payload，否则 None。"""
    key = str(key or "").strip()
    if not key or not _SAFE_KEY_RE.fullmatch(key):
        return None
    ttl = ttl_seconds()
    if ttl <= 0:
        return None
    path = os.path.join(cache_root(), key + ".json")
    try:
        with open(path, "r", encoding="utf-8") as stream:
            record = json.load(stream)
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict) or not payload:
        return None
    try:
        stored_at = float(record.get("stored_at") or 0.0)
    except (TypeError, ValueError):
        return None
    if stored_at <= 0 or (time.time() - stored_at) > ttl:
        return None
    if payload.get("_truncated"):
        # 过去被错误写入的截断结果不可信：按未命中处理，绝不回放半截稿。
        return None
    return payload


def store(key: str, payload: Dict[str, Any]) -> bool:
    """原子写入缓存；只收完整结果，任何 I/O 失败都返回 False 不抛错。"""
    key = str(key or "").strip()
    if not key or not _SAFE_KEY_RE.fullmatch(key):
        return False
    if not isinstance(payload, dict) or not payload:
        return False
    if payload.get("_truncated") or payload.get("_cache_hit"):
        return False
    root = cache_root()
    try:
        os.makedirs(root, exist_ok=True)
        record = {"stored_at": time.time(), "payload": payload}
        fd, temp = tempfile.mkstemp(prefix=".cache-", suffix=".tmp", dir=root)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(record, stream, ensure_ascii=False)
            os.replace(temp, os.path.join(root, key + ".json"))
        except BaseException:
            try:
                os.unlink(temp)
            except OSError:
                pass
            raise
        return True
    except OSError:
        return False


def clear_cache() -> int:
    """清空缓存目录（测试与手动排障用）；返回删除的条数。"""
    root = cache_root()
    removed = 0
    try:
        names = os.listdir(root)
    except OSError:
        return 0
    for name in names:
        if not name.endswith(".json"):
            continue
        try:
            os.unlink(os.path.join(root, name))
            removed += 1
        except OSError:
            pass
    return removed
