#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：库文件，线程取消协议无独立 CLI；判据由 tests/test_llm_cancellation.py 覆盖
"""In-process cancellation registry for text-model requests.

The Studio API is intentionally synchronous, so cancellation is a small
protocol layered on top of the existing routes.  Each request gets a token;
the model client observes the token and the registry can close a provider
response while another HTTP handler is processing the cancel call.
"""

from __future__ import annotations

import re
import threading
import time
from contextlib import contextmanager
from typing import Any, Dict, Optional


class LLMCancelled(InterruptedError):
    """Raised when a text-model request was cancelled by the Studio UI."""


def _close_provider_response(response: Any, timeout_s: float = 0.3) -> None:
    """关闭供应商响应，但不让一次阻塞的 close 拖死取消方。

    `urllib` 的 `HTTPResponse.close()` 在对端不读/连接半死时可能阻塞。
    取消既会由 HTTP 停止接口同步调用，也会由看门狗线程调用；只要这里卡住，
    看门狗就会停在取消动作里，任务永远保持 running，停止按钮也会超时。
    因此真正的 close 放到 daemon 线程；短暂等待只是为了兼容内存假响应的
    同步语义，真实 socket 若关不掉，调用方仍能立即返回。
    """
    done = threading.Event()

    def _close() -> None:
        try:
            response.close()
        except Exception:
            pass
        finally:
            done.set()

    threading.Thread(target=_close, name="llm-response-close", daemon=True).start()
    done.wait(timeout_s)



_REQUEST_ID_RE = re.compile(r"^[0-9a-fA-F-]{16,80}$")
_DEFAULT_PRE_CANCEL_TTL = 120.0
_DEFAULT_RECORD_TTL = 15 * 60.0
_MAX_RECORDS = 512
_MAX_PRE_CANCEL = 512


class CancellationToken:
    def __init__(self, request_id: str, project: str = "") -> None:
        self.request_id = request_id
        self.project = project
        self._event = threading.Event()
        self._lock = threading.RLock()
        self._response: Any = None
        self.status = "running"
        self.reason = ""
        self.created_at = time.time()
        self.updated_at = self.created_at

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self.is_cancelled():
            raise LLMCancelled(self.reason or "大模型请求已取消")

    def attach_response(self, response: Any) -> None:
        with self._lock:
            self._response = response
            self.updated_at = time.time()
            should_close = self._event.is_set()
        if should_close:
            _close_provider_response(response)

    def detach_response(self, response: Any = None) -> None:
        with self._lock:
            if response is None or self._response is response:
                self._response = None
            self.updated_at = time.time()

    def cancel(self, reason: str = "用户取消") -> str:
        with self._lock:
            if self.status in ("completed", "failed", "cancelled", "committing"):
                return self.status
            self.status = "cancel_requested"
            self.reason = str(reason or "用户取消")[:300]
            self.updated_at = time.time()
            response = self._response
            self._event.set()
        if response is not None:
            _close_provider_response(response)
        return "cancel_requested"

    def finish(self, status: str) -> str:
        with self._lock:
            # A cancellation wins a response/commit race.  The caller still
            # has to check the token before writing files.
            if self.status in ("completed", "failed", "cancelled"):
                return self.status
            if self._event.is_set() or status == "cancelled":
                self.status = "cancelled"
            else:
                self.status = status if status in ("completed", "failed") else "completed"
            self.updated_at = time.time()
            return self.status

    @contextmanager
    def commit_guard(self, complete: bool = False):
        """Linearize cancellation against a short final write/transaction."""
        self._lock.acquire()
        try:
            if self._event.is_set() or self.status != "running":
                raise LLMCancelled(self.reason or "大模型请求已取消")
            self.status = "committing"
            self.updated_at = time.time()
            try:
                yield
            except BaseException:
                self.status = "failed"
                self.updated_at = time.time()
                raise
            else:
                self.status = "completed" if complete else "running"
                self.updated_at = time.time()
        finally:
            self._lock.release()


class CancellationRegistry:
    def __init__(self, pre_cancel_ttl: float = _DEFAULT_PRE_CANCEL_TTL,
                 record_ttl: float = _DEFAULT_RECORD_TTL) -> None:
        self._lock = threading.RLock()
        self._records: Dict[str, CancellationToken] = {}
        self._pre_cancel: Dict[str, Dict[str, Any]] = {}
        self.pre_cancel_ttl = float(pre_cancel_ttl)
        self.record_ttl = float(record_ttl)

    @staticmethod
    def valid_request_id(request_id: str) -> bool:
        return bool(_REQUEST_ID_RE.fullmatch(str(request_id or "").strip()))

    def _prune_locked(self, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        for request_id, item in list(self._pre_cancel.items()):
            if now - float(item.get("at") or now) > self.pre_cancel_ttl:
                self._pre_cancel.pop(request_id, None)
        for request_id, token in list(self._records.items()):
            if (token.status in ("completed", "failed", "cancelled")
                    and now - token.updated_at > self.record_ttl):
                self._records.pop(request_id, None)
        while len(self._records) > _MAX_RECORDS:
            victim = next((key for key, token in self._records.items()
                           if token.status in ("completed", "failed", "cancelled")), None)
            if victim is None:
                break
            self._records.pop(victim, None)
        while len(self._pre_cancel) > _MAX_PRE_CANCEL:
            oldest = min(self._pre_cancel, key=lambda key: self._pre_cancel[key].get("at", now))
            self._pre_cancel.pop(oldest, None)

    def register(self, request_id: str, project: str = "") -> CancellationToken:
        request_id = str(request_id or "").strip()
        if not self.valid_request_id(request_id):
            raise ValueError("request_id 无效")
        with self._lock:
            self._prune_locked()
            token = self._records.get(request_id)
            if token is None:
                if len(self._records) >= _MAX_RECORDS:
                    victim = next((key for key, item in self._records.items()
                                   if item.status in ("completed", "failed", "cancelled")), None)
                    if victim is not None:
                        self._records.pop(victim, None)
                    else:
                        raise RuntimeError("大模型请求取消注册表已满")
                token = CancellationToken(request_id, project)
                self._records[request_id] = token
            else:
                raise ValueError("request_id 已被使用")
            pending = self._pre_cancel.pop(request_id, None)
            if pending and (not pending.get("project") or not project
                            or pending.get("project") == project):
                token.cancel(str(pending.get("reason") or "用户取消"))
            return token

    def get(self, request_id: str, project: str = "") -> Optional[CancellationToken]:
        request_id = str(request_id or "").strip()
        with self._lock:
            self._prune_locked()
            token = self._records.get(request_id)
            if token and project and token.project and token.project != project:
                return None
            return token

    def request_cancel(self, request_id: str, project: str = "", reason: str = "用户取消") -> Dict[str, Any]:
        request_id = str(request_id or "").strip()
        if not self.valid_request_id(request_id):
            raise ValueError("request_id 无效")
        with self._lock:
            self._prune_locked()
            token = self._records.get(request_id)
            if token is not None:
                if project and token.project and token.project != project:
                    raise PermissionError("request_id 不属于当前项目")
                state = token.cancel(reason)
                return {"request_id": request_id, "status": state, "known": True,
                        "reason": token.reason}
            # Allow cancel-before-register to win the race with a request that
            # has already been created by the browser but has not reached the
            # model route yet.
            self._pre_cancel[request_id] = {
                "project": project, "reason": str(reason or "用户取消")[:300], "at": time.time(),
            }
            self._prune_locked()
            return {"request_id": request_id, "status": "cancel_requested", "known": False,
                    "reason": str(reason or "用户取消")[:300]}

    def finish(self, request_id: str, status: str) -> str:
        with self._lock:
            token = self._records.get(str(request_id or "").strip())
            if token is None:
                return status
            return token.finish(status)

    def snapshot(self, request_id: str, project: str = "") -> Dict[str, Any]:
        token = self.get(request_id, project)
        if token is None:
            return {"request_id": request_id, "status": "unknown", "known": False}
        return {"request_id": token.request_id, "status": token.status, "known": True,
                "reason": token.reason, "project": token.project}

    def reset(self) -> None:
        with self._lock:
            self._records.clear()
            self._pre_cancel.clear()


REGISTRY = CancellationRegistry()
_CURRENT = threading.local()




def bind_request(request_id: str, project: str = "") -> Optional[CancellationToken]:
    request_id = str(request_id or "").strip()
    if not request_id:
        return None
    token = REGISTRY.register(request_id, project)
    _CURRENT.token = token
    return token


def current_token() -> Optional[CancellationToken]:
    return getattr(_CURRENT, "token", None)


def clear_current() -> None:
    try:
        del _CURRENT.token
    except AttributeError:
        pass


def check_cancelled() -> None:
    token = current_token()
    if token is not None:
        token.raise_if_cancelled()


def commit_guard(complete: bool = False):
    token = current_token()
    if token is None:
        @contextmanager
        def no_op():
            yield
        return no_op()
    return token.commit_guard(complete=complete)

