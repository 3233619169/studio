#!/usr/bin/env python3
"""付费动作的 preview → confirm → execute 闸门。

一次预览只签发一张令牌：绑定「动作 + 载荷指纹 + 项目」，单次有效，超时作废。
执行侧重新规划同一份载荷再比指纹——预览和执行的参数必须逐字一致，
否则「先看的是 A、花钱跑出的是 B」在这条链上根本拦不住（旧版就是这样：
预算弹窗只显示整集上限，确认按钮不携带任何信息，服务端拿到请求就直接扣费）。

令牌只存内存、进程重启即失效，这是有意的 fail-closed：
重启后没有任何一次付费调用可以凭旧令牌通过。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# 预览到执行的允许间隔：足够读完弹窗并点确认，不足以让一张令牌攒成通用钥匙
TTL_SECONDS = 600

_LOCK = threading.Lock()
_TOKENS: Dict[str, Dict[str, Any]] = {}


def canonical_text(action: str, params: Dict[str, Any]) -> str:
    return json.dumps({"action": action, "params": params},
                      ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint(action: str, params: Dict[str, Any]) -> str:
    return hashlib.sha256(canonical_text(action, params).encode("utf-8")).hexdigest()


def _project_key(project_dir: str) -> str:
    return os.path.normcase(os.path.abspath(str(project_dir)))


def _prune_locked(now: float) -> None:
    for token in [t for t, r in _TOKENS.items() if r["expires_at"] <= now]:
        _TOKENS.pop(token, None)


def issue(project_dir: str, action: str, params: Dict[str, Any],
          work_order: Optional[Dict[str, Any]] = None,
          cost: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """签发一次性确认令牌。调用方必须先确认载荷没有 problems。"""
    now = time.time()
    token = secrets.token_urlsafe(24)
    record = {
        "token": token,
        "action": action,
        "project": _project_key(project_dir),
        "fingerprint": fingerprint(action, params),
        "issued_at": now,
        "expires_at": now + TTL_SECONDS,
        "work_order": work_order or {},
        "cost": cost or {},
    }
    with _LOCK:
        _prune_locked(now)
        _TOKENS[token] = record
    return record


def consume(token: Any, action: str, params: Dict[str, Any],
            project_dir: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """校验并销毁令牌；返回 (记录, 拒付原因)。原因为空串才允许扣费。"""
    if not str(token or "").strip():
        return None, "缺少 confirm_token：先调 /api/paid/preview 预览工单与费用，确认后才允许执行"
    now = time.time()
    with _LOCK:
        _prune_locked(now)
        # 先摘出来再校验：任何一次校验（哪怕失败）都消耗令牌，不给反复试的余地
        record = _TOKENS.pop(str(token), None)
    if record is None:
        return None, "确认令牌不存在、已被用过或已过期（单次有效，%d 分钟内未使用即作废），请重新预览" % (
            TTL_SECONDS // 60)
    if record["action"] != action:
        return None, "确认令牌是给「%s」签的，不能用于「%s」" % (record["action"], action)
    if record["project"] != _project_key(project_dir):
        return None, "确认令牌是给另一个项目签的，本次执行未放行"
    if record["fingerprint"] != fingerprint(action, params):
        return None, "预览之后载荷变了（参数或资产表被改过），未扣费，请重新预览确认"
    return record, ""


def pending() -> List[Dict[str, Any]]:
    """当前未过期令牌摘要（不含令牌原文），给测试与诊断用。"""
    now = time.time()
    with _LOCK:
        _prune_locked(now)
        return [{"action": r["action"], "project": r["project"],
                 "expires_in": round(r["expires_at"] - now, 1)}
                for r in _TOKENS.values()]


def reset() -> None:
    with _LOCK:
        _TOKENS.clear()


def _self_test() -> int:
    import tempfile
    problems = []
    with tempfile.TemporaryDirectory() as td:
        params = {"code": "CHR-001", "view": "master", "prompt": "a hero"}
        rec = issue(td, "asset-image", params, work_order={"count": 1},
                    cost={"estimated_cny": 0.15})
        ok, why = consume(rec["token"], "asset-image", dict(params), td)
        if ok is None:
            problems.append("正常链路被拒: %s" % why)
        again, why2 = consume(rec["token"], "asset-image", dict(params), td)
        if again is not None:
            problems.append("同一张令牌花了一次还能再花")
        if "用过" not in why2 and "过期" not in why2:
            problems.append("重复使用的原因不可读: %s" % why2)
        rec2 = issue(td, "asset-image", params)
        bad, why3 = consume(rec2["token"], "asset-image",
                            dict(params, prompt="other"), td)
        if bad is not None or "载荷变了" not in why3:
            problems.append("改过载荷仍放行: %s" % why3)
        rec3 = issue(td, "asset-image", params)
        bad2, why4 = consume(rec3["token"], "tts", params, td)
        if bad2 is not None or "不能用于" not in why4:
            problems.append("串动作放行: %s" % why4)
        rec4 = issue(td, "asset-image", params)
        bad3, why5 = consume(rec4["token"], "asset-image", params,
                             os.path.join(td, ".."))
        if bad3 is not None or "另一个项目" not in why5:
            problems.append("串项目放行: %s" % why5)
        missing, why6 = consume("", "asset-image", params, td)
        if missing is not None or "preview" not in why6:
            problems.append("无令牌放行: %s" % why6)
    if problems:
        for p in problems:
            print("  ✗ %s" % p)
        return 1
    print("  ✓ confirm_gate：签发 / 单次消费 / 指纹与动作与项目绑定 / 无令牌一律拒付")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="付费动作确认闸门自检")
    parser.add_argument("--self-test", action="store_true", help="运行确认闸门自检")
    parser.parse_args()
    sys.exit(_self_test())
