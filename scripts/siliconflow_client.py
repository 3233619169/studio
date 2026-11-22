#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""siliconflow_client.py — 硅基流动 (SiliconFlow) 多模态 API 客户端与 JSON 自愈中枢。

标准实现：
1. 兼容 OpenAI 协议的 Chat Completion（json_object 与严格 json_schema，
   端点不支持严格模式时自动降级一次并记住该端点）
2. FLUX.1 / SD3.5 文生图 / 资产出图（兼容硅基流动与 OpenAI 两种请求/响应格式）
3. CosyVoice 语音合成 (TTS)
4. 结构化 JSON 鲁棒清洗与自愈修复器 (Clean & Repair JSON)
"""

from __future__ import annotations

import contextvars
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

try:
    import task_tracker as _tracker
except Exception:  # 独立运行（无同目录模块）时静默降级
    _tracker = None  # type: ignore

try:
    import llm_cancellation as _cancellation
except Exception:  # 独立运行（无同目录模块）时静默降级
    _cancellation = None  # type: ignore

try:
    import json_repair
except Exception:
    json_repair = None  # type: ignore

try:
    import llm_cache
except Exception:  # 独立运行（无同目录模块）时静默降级：缓存整个缺失
    llm_cache = None  # type: ignore


# ───────────────────────── 付费任务归属：run_id 透传 ─────────────────────────
# 付费路由（studio_server.gate_paid_request）放行时把请求里的 run_id 写进
# contextvar，本次请求内创建的付费任务由 _task_start 自动补进 meta。
# 没有传就不写该键（不写空串），避免给聚合侧制造「空字符串也算一个 run」的噪声。
_CURRENT_RUN_ID: "contextvars.ContextVar[str]" = contextvars.ContextVar(
    "studio_paid_run_id", default="")

RUN_ID_MAX_LEN = 64
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def normalize_run_id(value: Any) -> str:
    """把外部传入的 run_id 收敛成安全字符串；缺省/非法一律返回空串。"""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > RUN_ID_MAX_LEN or not _RUN_ID_RE.match(text):
        return ""
    return text


def set_current_run_id(value: Any) -> Any:
    """在当前请求上下文里绑定 run_id；返回 token，调用方负责 reset。"""
    return _CURRENT_RUN_ID.set(normalize_run_id(value))


def reset_current_run_id(token: Any) -> None:
    if token is None:
        return
    try:
        _CURRENT_RUN_ID.reset(token)
    except (ValueError, RuntimeError):
        # token 不属于当前上下文（跨线程误用）时忽略，绝不因为清理影响请求结果。
        pass


def current_run_id() -> str:
    return _CURRENT_RUN_ID.get()


# ───────────────────────── 进程级并发闸门 ─────────────────────────
# 限流的第一根因是进程自己打自己：ThreadingHTTPServer 每请求一线程，
# 而出图 / 配音 / 出片由前端逐条请求付费端点，多开一个页签就是无上限
# 并发，网关随即 429——在瞬态重试层补上之前，一次限流直接判死整批。
# 这里按资源种类各设一把进程级信号量：发供应商请求前先领槽位，等待时
# 通过回调发一次「排队中」信号（状态事件 / 台账 note）。限额 0 = 不限
# （逃生口）。信号量建好后限额不可在线调整：改 env 后调
# reset_concurrency_slots()（仅限无在途请求时）。
CONCURRENCY_ENV_PREFIX = "NOVEL2DRAMA_MAX_CONCURRENT_"
DEFAULT_KIND_CONCURRENCY: Dict[str, int] = {"llm": 2, "image": 3, "audio": 2, "video": 2}
_SLOT_LOCK = threading.Lock()
_SLOTS: Dict[str, threading.Semaphore] = {}


def kind_concurrency(kind: str) -> int:
    """某类资源的进程内并发上限；0 表示不限。env > 内置默认。"""
    raw = str(os.environ.get(CONCURRENCY_ENV_PREFIX + str(kind or "").upper(), "") or "").strip()
    if raw:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = -1
        if value >= 0:
            return value
    return DEFAULT_KIND_CONCURRENCY.get(str(kind or ""), 2)


def reset_concurrency_slots() -> None:
    """清空信号量缓存（env 改动后 / 测试用）。有在途请求时调用会让旧请求
    持着被丢弃的信号量照常释放——无害，但新限额要到下一次进入才生效。"""
    with _SLOT_LOCK:
        _SLOTS.clear()


class _KindSlot:
    """一次供应商调用占用的并发槽位（context manager）。

    首次获取失败时回调一次 on_wait（发「排队中」事件 / 写台账 note），
    然后阻塞等待；拿到槽位才真正发请求。观测回调抛异常不能影响排队本身。
    """

    def __init__(self, kind: str, on_wait: Optional[Callable[[], None]] = None) -> None:
        self._kind = str(kind or "")
        self._on_wait = on_wait
        self._semaphore: Optional[threading.Semaphore] = None

    def __enter__(self) -> "_KindSlot":
        limit = kind_concurrency(self._kind)
        if limit == 0:
            return self
        with _SLOT_LOCK:
            semaphore = _SLOTS.get(self._kind)
            if semaphore is None:
                semaphore = threading.Semaphore(limit)
                _SLOTS[self._kind] = semaphore
        self._semaphore = semaphore
        if semaphore.acquire(blocking=False):
            return self
        if self._on_wait is not None:
            try:
                self._on_wait()
            except Exception:
                pass
        semaphore.acquire()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        semaphore = self._semaphore
        self._semaphore = None
        if semaphore is not None:
            try:
                semaphore.release()
            except Exception:
                pass


# ───────────────────────── HTTP 瞬态重试 ─────────────────────────
# 429 / 5xx / 断连是长流程最常见的非致命失败：分集批次、剧本续写一跑几十
# 分钟，一次瞬时 502 就判死整段——已花的钱保住了（批次断点），时间全搭进去。
# 与解析重试（StructuredOutputParseError）分工明确，这里重试的是**传输层**：
#   - 只对「网关明确拒绝 / 响应没到手」的错误重试：408/429/5xx、URLError、
#     超时；401/402（密钥/余额）、400/422（参数被拒——严格 schema 降级自己
#     处理）、取消一律原样抛出；
#   - Retry-After 优先，其余指数退避；退避睡眠按切片检查取消；
#   - 重试发生在持有任务台账的调用层（纪律：重试权归记账层）。每次重试都
#     写台账 note；网络类失败（URLError/超时）意味着响应没到手——上游可能
#     已生成并计费，状态事件里用 failure_kind 区分给上层展示。
HTTP_RETRY_ENV = "NOVEL2DRAMA_HTTP_RETRIES"
HTTP_RETRY_DEFAULT = 2
HTTP_RETRY_MAX = 4
HTTP_RETRY_BASE_DELAY = 1.0
HTTP_RETRY_MAX_DELAY = 20.0
HTTP_RETRY_AFTER_CAP = 120.0
HTTP_TRANSIENT_STATUS = frozenset((408, 429, 500, 502, 503, 504))
_RETRY_SLEEP_SLICE = 0.25


def http_retry_attempts() -> int:
    """单次请求的瞬态重试上限；0 = 关闭自动重试（回归与线上调档用）。"""
    raw = str(os.environ.get(HTTP_RETRY_ENV, "") or "").strip()
    if not raw:
        return HTTP_RETRY_DEFAULT
    try:
        return max(0, min(int(raw), HTTP_RETRY_MAX))
    except (TypeError, ValueError):
        return HTTP_RETRY_DEFAULT


def _retry_after_seconds(headers: Any) -> Optional[float]:
    """网关给的 Retry-After（秒数形式）；解析不了返回 None，不猜 HTTP-date。"""
    try:
        raw = headers.get("Retry-After") if headers is not None else None
    except Exception:
        return None
    raw = str(raw or "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if value < 0 or value != value:
        return None
    return min(value, HTTP_RETRY_AFTER_CAP)


def _retry_delay(attempt: int, headers: Any) -> float:
    """第 attempt 次重试前应等待的秒数：Retry-After 优先，否则指数退避。"""
    after = _retry_after_seconds(headers)
    if after is not None:
        return after
    return min(HTTP_RETRY_MAX_DELAY, HTTP_RETRY_BASE_DELAY * (2 ** max(0, int(attempt) - 1)))


def _is_transient_send_error(exc: BaseException) -> bool:
    """传输层可重试判定：HTTPError 看状态码，其余只认「响应没到手」的网络类。

    LLMCancelled 是 InterruptedError 子类，天然不在网络类里——取消永远不重试。
    """
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in HTTP_TRANSIENT_STATUS
    if isinstance(exc, (urllib.error.URLError, TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, OSError):
        # ConnectionResetError / BrokenPipeError 等：请求发出但响应没拿到。
        return True
    return False


def _sleep_backoff(seconds: float, cancel_token: Any = None) -> None:
    """退避睡眠；按切片检查取消，取消即刻抛 LLMCancelled（与既有语义一致）。"""
    remaining = max(0.0, float(seconds))
    while remaining > 0:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        if _cancellation is not None:
            _cancellation.check_cancelled()
        step = min(_RETRY_SLEEP_SLICE, remaining)
        time.sleep(step)
        remaining -= step


# ───────────────────────── 模型后备链 ─────────────────────────
# 配置里的 script→reasoning→text 缺省链只是**配置回退**；主模型在运行中
# 连续失败（限流打满 / 5xx / 解析崩溃 / 拒答）时没有任何换模动作，阶段直接
# 判死。后备链在结构化入口统一收口：主模型失败后按序尝试后备模型一次。
# 换模救不了的错误立即原样抛出——取消、未配置、401/402/403（密钥/余额）。
def model_candidates(model: str, fallback_models: Optional[List[str]]) -> List[str]:
    """主模型在前、去重去空的候选链；无后备时长度恒为 1。"""
    seen: Set[str] = set()
    ordered: List[str] = []
    for item in [model] + list(fallback_models or []):
        name = str(item or "").strip()
        if name and name not in seen:
            seen.add(name)
            ordered.append(name)
    if not ordered:
        ordered.append(str(model or "").strip())
    return ordered


def fatal_for_fallback(exc: BaseException) -> bool:
    """换模型也救不了的错误：取消、未配置、密钥/余额/权限类 HTTP。"""
    if isinstance(exc, InterruptedError):
        # LLMCancelled 继承 InterruptedError：用户取消 / 看门狗判死不换模。
        return True
    text = str(exc)
    if text.startswith("未配置"):
        return True
    matched = re.match(r"API HTTP (\d\d\d)", text)
    if matched and matched.group(1) in ("401", "402", "403"):
        return True
    return False


# ───────────────────────── 单候选尝试预算 ─────────────────────────
# 解析重试 × 严格降级 × HTTP 瞬态重试是三条独立上限，乘在一起没有总闸：
# 三个环各自有界（默认 3 解析轮 × 1 降级 × 3 传输 = 9 次/候选），但配置一
# 拉满（parse=4 × http=4）单候选就能打出 25+ 次请求——对已经在限流的网关
# 形成风暴。这里给**每个候选模型**设一张总预算，按「发往供应商的 HTTP
# 请求」计数：预算在 _open_retrying 每次发请求前扣减；解析重出与严格降
# 级这两个「主动升级点」在升级前先看余额，耗尽立即收口抛出最后的错误。
# 后备链总尝试 = 预算 × 候选数——链长本身就是显式配置的恢复手段，不再
# 叠加跨候选总闸。env：NOVEL2DRAMA_MAX_ATTEMPTS（1..48）。
ATTEMPT_BUDGET_ENV = "NOVEL2DRAMA_MAX_ATTEMPTS"
ATTEMPT_BUDGET_DEFAULT = 12
ATTEMPT_BUDGET_MAX = 48


def attempt_budget_limit() -> int:
    """单候选模型的供应商请求总数上限；env 可调档（回归与线上调档用）。"""
    raw = str(os.environ.get(ATTEMPT_BUDGET_ENV, "") or "").strip()
    if not raw:
        return ATTEMPT_BUDGET_DEFAULT
    try:
        return max(1, min(int(raw), ATTEMPT_BUDGET_MAX))
    except (TypeError, ValueError):
        return ATTEMPT_BUDGET_DEFAULT


class _AttemptBudget:
    """一次候选模型尝试的请求预算（每次逻辑调用新建，候选之间不共享）。"""

    def __init__(self, limit: Optional[int] = None) -> None:
        self._limit = attempt_budget_limit() if limit is None else max(1, int(limit))
        self._spent = 0

    def request(self) -> bool:
        """发请求前扣减；False = 预算耗尽，调用方不得再发（不再累计）。"""
        if self._spent >= self._limit:
            return False
        self._spent += 1
        return self._spent <= self._limit

    def exhausted(self) -> bool:
        """预算已用完：解析重出 / 严格降级这类主动升级必须停。"""
        return self._spent >= self._limit

    @property
    def spent(self) -> int:
        return self._spent


def resolve_voice(model: str, voice: str) -> str:
    """CosyVoice 预置音色必须写成 `model:voice`。

    上游只认 `FunAudioLLM/CosyVoice2-0.5B:alex`；只传 `alex` 会返回
    `Invalid voice`（code 20047），默认音色因此从来不可用。已是 `model:voice`
    形式的自定义/克隆音色原样透传。
    """
    value = str(voice or "").strip()
    if not value:
        return "%s:alex" % model
    return value if ":" in value else "%s:%s" % (model, value)


def _task_start(kind: str, title: str, detail: str = "", model: str = "", meta: Optional[Dict[str, Any]] = None) -> str:
    if _tracker is None:
        return ""
    # 显式传入的 run_id 优先；只有在缺失（或空串）时才用当前请求上下文兜底。
    run_id = _CURRENT_RUN_ID.get()
    if run_id and not str((meta or {}).get("run_id") or "").strip():
        meta = dict(meta or {})
        meta["run_id"] = run_id
    try:
        return _tracker.start(kind, title, detail=detail, model=model, meta=meta)
    except Exception:
        return ""


def _task_finish(task_id: str, note: str = "", status: str = "done", meta: Optional[Dict[str, Any]] = None) -> None:
    if _tracker is None or not task_id:
        return
    try:
        _tracker.finish(task_id, status=status, note=note, meta=meta)
    except Exception:
        pass


def _task_fail(task_id: str, error: Any) -> None:
    if _tracker is None or not task_id:
        return
    try:
        _tracker.fail(task_id, error)
    except Exception:
        pass


def _task_update(
    task_id: str,
    note: Optional[str] = None,
    meta: Optional[Dict[str, Any]] = None,
    progress: Optional[float] = None,
) -> None:
    if _tracker is None or not task_id:
        return
    try:
        _tracker.update(task_id, note=note, meta=meta, progress=progress)
    except Exception:
        pass


def _task_touch(task_id: str) -> None:
    """只刷新最后活动时间，不写 note/进度。

    流式正文、reasoning 和模型状态事件都算“还有数据”：任务中心据此判断
    “模型在吐字”还是“真的卡住”。写提示不能刷新时间，否则看门狗会自喂。
    """
    if _tracker is None or not task_id:
        return
    try:
        touch = getattr(_tracker, "touch", None)
        if callable(touch):
            touch(task_id)
    except Exception:
        pass


class ModelRefusalError(ValueError):
    """模型拒绝按要求格式作答（内容安全策略触发）。

    这类拒答不是「解析故障」——模型根本没输出 JSON，而是给了一段说明。
    必须在抛错时就写成人话，否则用户只会看到「JSON 解析自愈失败」并以为系统坏了。
    """


_REFUSAL_HINTS = (
    "抱歉，我无法", "我无法按要求", "无法返回", "不能协助", "无法协助",
    "安全规范", "内容政策", "我无法提供", "不能提供",
)


def _looks_like_refusal(raw_text: str) -> bool:
    """判断这段文本是不是模型的安全拒答（区别于被截断的 JSON）。"""
    body = (raw_text or "").strip()
    if not body or body.lstrip().startswith("{"):
        return False
    return any(hint in body for hint in _REFUSAL_HINTS)


class StructuredOutputParseError(ValueError):
    """模型返回的结构化 JSON 解析/自愈失败——**可重试**的错误类型。

    必须与不可重试错误严格分开：拒答（`ModelRefusalError`）、HTTP 402/401
    （余额/密钥）、用户取消、正文为空（推理吃满预算）重试一百次也不会好，
    白白烧钱还会盖住真实原因。上层只对这一类型做有界自动重试。
    抛错文案沿用 `JSON 解析自愈失败: ...`，既有调用方与测试不受影响。
    """
    def __init__(self, message: str, raw_text: str = ""):
        super().__init__(message)
        self.raw_text = raw_text


# 结构化输出解析失败的有界重试：行业口径是「瞬时格式错误重试 2 次（共 3 次尝试）」，
# 到顶立即收口并保留原始输出，绝不无限重试。留环境变量供回归与线上调档。
STRUCTURED_PARSE_RETRY_ENV = "NOVEL2DRAMA_PARSE_RETRIES"
STRUCTURED_PARSE_RETRY_DEFAULT = 2
STRUCTURED_PARSE_RETRY_MAX = 4


def structured_parse_retries() -> int:
    """本次调用的解析重试上限；0 表示关闭自动重试。"""
    raw = str(os.environ.get(STRUCTURED_PARSE_RETRY_ENV, "") or "").strip()
    if not raw:
        return STRUCTURED_PARSE_RETRY_DEFAULT
    try:
        return max(0, min(int(raw), STRUCTURED_PARSE_RETRY_MAX))
    except (TypeError, ValueError):
        return STRUCTURED_PARSE_RETRY_DEFAULT


def _call_with_parse_retry(call_once: Callable[[], Any],
                           on_retry: Optional[Callable[[int, str], None]] = None,
                           retries: Optional[int] = None,
                           attempt_budget: Optional["_AttemptBudget"] = None) -> Any:
    """解析失败时有限次重出一版；任何其它异常一律原样抛出，绝不吞掉。

    `on_retry(attempt, reason)` 是通知口（上层清流式预览缓冲、播报进度）。
    观测回调抛异常也不能把一次正常的重试打断——这与 `on_delta` / `on_status`
    的既有纪律一致。最终失败时在异常上挂 `auto_retries` 供上层写人话。
    ``attempt_budget`` 是单候选尝试预算：余额耗尽时即使解析重试次数没用完
    也停止重出（防「解析 × 传输」乘积风暴），口径与预算注释一致。
    """
    limit = structured_parse_retries() if retries is None else max(0, int(retries))
    for attempt in range(limit + 1):
        try:
            return call_once()
        except StructuredOutputParseError as error:
            if attempt >= limit or (attempt_budget is not None
                                    and attempt_budget.exhausted()):
                try:
                    error.auto_retries = attempt
                except Exception:
                    pass
                raise
            if on_retry is not None:
                try:
                    on_retry(attempt + 1, str(error))
                except Exception:
                    pass
    raise AssertionError("unreachable")


# ─────────── 截断部分恢复（只在确认为长度截断时启用）───────────
# 真实模型被长度上限截断时，绝大多数情况截断在**字符串中间**（`"text": "他猛地转`）。
# 单纯补括号救不回来，而「解析失败 → 拿不到 `_truncated` → 不进续写 → 入口 500」会让
# 「长度截断必须续写」按字面不可达。这里做一条**受控**的 partial 恢复：
#   - 只在上层确认「finish_reason=length」或「流未收到 [DONE]」时启用；
#   - 从尾部按结构边界（字符串外的 `,` `}` `]`）回退，找最长可解析前缀；
#   - 只丢弃不完整的尾部，绝不补内容（不闭合未结束字符串，避免把半句当完整）；
#   - 回退有上限；恢复结果必须是「含非空 scenes 的对象」，否则算恢复失败。
RECOVERY_MAX_CANDIDATES = 40    # 最多尝试多少个回退点
RECOVERY_MIN_KEEP_RATIO = 0.6   # 至少保留原文 60%：回退不超过 40%，防止无界回退


def _scan_json_boundaries(text: str) -> Tuple[List[Tuple[int, str]], bool]:
    """扫描字符串外的 `,` / `}` / `]` 位置，并返回文本是否结束在未闭合字符串里。

    引号与转义必须逐字符跟踪：剧本正文里的 `,` `}` `]` 绝大多数出现在字符串内
    （台词、引文），按字符计数会把它们当成结构边界，切出语法上不成立的前缀。
    """
    boundaries: List[Tuple[int, str]] = []
    in_string = False
    escaped = False
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in ",}]":
            boundaries.append((index, char))
    return boundaries, in_string


def _close_unclosed_json(text: str) -> Optional[str]:
    """为未闭合的 `{` / `[` 补上闭合符；文本必须以字符串外结尾，否则返回 None。

    刻意**不**闭合未结束的字符串：那等于把模型的半句话当成完整台词写进稿子
    （编造内容）。半句由调用方通过「丢弃到上一个结构边界」的方式整段去掉。
    """
    stack: List[str] = []
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            stack.append(char)
        elif char == "}":
            if not stack or stack[-1] != "{":
                return None
            stack.pop()
        elif char == "]":
            if not stack or stack[-1] != "[":
                return None
            stack.pop()
    # 未闭合字符串（半句）或本来就已闭合（没有必要恢复）都不算可恢复前缀。
    if in_string or not stack:
        return None
    return text + "".join("}" if opener == "{" else "]" for opener in reversed(stack))


def _recover_truncated_json(raw_text: str) -> Optional[Dict[str, Any]]:
    """从「被长度上限截断」的文本里恢复最长可解析前缀。

    返回含有效载荷的对象（剧本 `scenes` / 台账 `source_map` / 分集 `episodes`）；
    恢复不到有效结构（例如只剩 `{"scenes":[]}`）时返回 None，由调用方抛原错——
    不允许用空壳冒充「写完了」。
    """
    body = (raw_text or "").strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", body, re.IGNORECASE)
    if fence:
        body = fence.group(1).strip()
    start = body.find("{")
    if start == -1:
        return None
    body = body[start:]
    boundaries, _in_string = _scan_json_boundaries(body)
    min_keep = int(len(body) * RECOVERY_MIN_KEEP_RATIO)
    attempted = 0
    for index, char in reversed(boundaries):
        if attempted >= RECOVERY_MAX_CANDIDATES:
            break
        prefix = body[:index] if char == "," else body[:index + 1]
        if len(prefix) < min_keep or len(prefix) < 2:
            # 候选按位置倒序，前缀长度单调递减：一旦低于保留比例，更早的候选只会更短。
            break
        attempted += 1
        closed = _close_unclosed_json(prefix)
        if closed is None:
            continue
        try:
            parsed = json.loads(closed)
        except json.JSONDecodeError:
            continue
        if _has_usable_payload(parsed):
            return parsed
    return None


def _has_usable_payload(value: Any) -> bool:
    """截断恢复的通用结构底线：非空对象，且至少含一个非空列表字段。

    剧本是 `scenes`、出处台账是 `source_map`、分集是 `episodes`：只认 `scenes`
    会让台账被长度截断时**必然**恢复失败 → 整轮生成被解析层判死（2026-11-11
    `Expecting ',' delimiter: line 819` 现场）。底线仍不许空壳对象冒充完成。
    """
    if not isinstance(value, dict) or not value:
        return False
    return any(isinstance(item, list) and bool(item)
               for key, item in value.items() if not str(key).startswith("_"))


def _has_usable_scenes(value: Any) -> bool:
    """剧本正文的结构底线：必须是含非空 `scenes` 的对象。

    目的只有一个：不许用空壳（`{"scenes": []}`）冒充「写完了」——那会让上层跳过
    续写并把一集空稿落成正稿，比直接失败更糟。台账 / 分集等其它结构不走这条，
    用上面的 `_has_usable_payload`。
    """
    return (isinstance(value, dict) and isinstance(value.get("scenes"), list)
            and bool(value["scenes"]))


def _raise_or_recover_truncated(raw_text: str, cleaned_text: str, error: Exception,
                                allow_truncated_recovery: bool) -> Tuple[Any, bool]:
    """第 5 步失败（或只补出空壳）后的统一出口：先尝试受控恢复，再按原语义抛错。

    拒答永远优先于恢复：安全拦截不能被洗成「写了一半的剧本」。恢复失败时抛
    `StructuredOutputParseError`（`ValueError` 子类），文案与改动前逐字一致
    （`JSON 解析自愈失败: ...`）；专用类型让上层能只对这类错误做有界重出。
    """
    if allow_truncated_recovery and not _looks_like_refusal(raw_text):
        partial = _recover_truncated_json(raw_text)
        if partial is not None:
            return partial, True
    if _looks_like_refusal(raw_text):
        reply = " ".join(str(raw_text or "").split())[:300]
        raise ModelRefusalError(
            "这一版被模型的安全策略拦下了（不是系统故障，也不是解析错误）。"
            "模型原话：" + reply
            + "。请按它指出的问题修改剧本里对应的台词（例如侮辱性称呼、胁迫性表达），"
            "改完再重试；台词不改就重试，结果会一样。"
        ) from error
    raise StructuredOutputParseError(
        f"JSON 解析自愈失败: {error}\n原始截取文本:\n{cleaned_text[:200]}")


# ─────────── 全角引号归一化（原样解析失败后的受控恢复）───────────
# 真实失败（2026-11-10 分集）：模型把整篇 JSON 的**结构引号**写成了中文全角引号
# （`“state_changes”`），旧自愈链只补括号/尾逗号，直接抛错 → 整次分集失败、用户看不到
# 任何清单。这与既有治理口径一致：能确定性修的就不该让用户重跑。
#
# 处理纪律（不能无脑整篇替换）：
#   1. 只替换**成对且位于结构位置**的全角引号——前一个非空白字符是 `{ [ : ,`，
#      后一个非空白字符是 `: , } ]`。值内部的中文全角引号（例如 `他说“你好”`）
#      前一个非空白字符是汉字，不会被误替换。
#   2. 字符串内部残留的全角引号（未配对/嵌套）转义成 `\"`，只修语法、不改结构。
#   3. 修完必须 `json.loads` 成功且满足结构底线（顶层非空对象；调用方给了期望键时
#      必须齐全）。任何一步不满足 → 放弃恢复，抛**原有** `ValueError`（文案逐字不变）。
_FULLWIDTH_PAIR_RE = re.compile(r"“([^“”]*)”")
# 「结构位置」判据：值/键的开头与结尾两侧必须都是 JSON 结构符号。
_QUOTE_BEFORE_CHARS = frozenset("{[:,")
_QUOTE_AFTER_CHARS = frozenset(":,}]")


def _prev_nonspace_char(text: str, index: int) -> str:
    """取 `index` 之前最近的非空白字符；没有则返回空串。"""
    for pos in range(index - 1, -1, -1):
        if not text[pos].isspace():
            return text[pos]
    return ""


def _next_nonspace_char(text: str, index: int) -> str:
    """取 `index` 起最近的非空白字符；没有则返回空串。"""
    for pos in range(index, len(text)):
        if not text[pos].isspace():
            return text[pos]
    return ""


def _escape_fullwidth_quotes_inside_strings(text: str) -> str:
    """把已经成立的半角字符串**内部**残留的全角引号转义成 `\"`。

    前提是结构引号已被第一轮替换成半角：此时字符串边界可信，逐字符跟踪引号与转义
    即可定位「值内部」。字符串外的全角引号**不做任何处理**——那说明结构本身没修好，
    交给 `json.loads` 判定失败、走抛原错，宁可不修也不猜。
    """
    out: List[str] = []
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
                out.append(char)
                continue
            if char == "\\":
                escaped = True
                out.append(char)
                continue
            if char == '"':
                in_string = False
                out.append(char)
                continue
            if char in "“”":
                out.append('\\"')
                continue
            out.append(char)
            continue
        if char == '"':
            in_string = True
        out.append(char)
    return "".join(out)


def _normalize_fullwidth_quotes(text: str) -> str:
    """把结构位置的中文全角引号归一化成半角，并转义值内部残留的全角引号。

    返回的文本**不保证**是合法 JSON（嵌套/截断/括号缺失仍可能不合法）：调用方必须
    用 `json.loads` + 结构底线判定，失败时按原语义抛错。`“`/`”` 一个都没有时原样返回，
    让「正常 JSON 走原路径」这一点由字符串相等直接保证。
    """
    if "“" not in text and "”" not in text:
        return text

    def _replace_pair(match: "re.Match[str]") -> str:
        before = _prev_nonspace_char(text, match.start())
        after = _next_nonspace_char(text, match.end())
        if before in _QUOTE_BEFORE_CHARS and after in _QUOTE_AFTER_CHARS:
            return '"' + match.group(1) + '"'
        return match.group(0)

    normalized = _FULLWIDTH_PAIR_RE.sub(_replace_pair, text)
    return _escape_fullwidth_quotes_inside_strings(normalized)


def _pad_unclosed_brackets(text: str) -> str:
    """按 `{` / `[` 的数量差补齐未闭合括号（既有第 5 步自愈，抽成函数复用）。"""
    padded = text
    open_square = padded.count("[") - padded.count("]")
    open_curly = padded.count("{") - padded.count("}")
    if open_square > 0:
        padded += "]" * open_square
    if open_curly > 0:
        padded += "}" * open_curly
    return padded


def _passes_structure_floor(parsed: Any, expect_keys: Tuple[str, ...] = ()) -> bool:
    """全角引号修复的结构底线。

    分集 / 剧本 / 分镜的返回契约都是顶层 object：空对象或非 dict 说明没真正还原出
    内容，不能当修复成功（否则上层拿到 `{}` 反而更难定位）。调用方若给了期望形态
    （`expect_keys`），键必须齐全；不给时只做「顶层非空对象」这一条。
    """
    if not isinstance(parsed, dict) or not parsed:
        return False
    return all(str(key) in parsed for key in expect_keys)


def _recover_with_halfwidth_quotes(text: str,
                                   expect_keys: Tuple[str, ...] = ()) -> Optional[Any]:
    """尝试「全角引号 → 半角」归一化后解析；任何一步不达底线就返回 None。

    引号修好后常还伴随尾逗号 / 未闭合括号，所以再走一遍既有自愈（去尾逗号、补括号），
    但**不做**截断 partial 恢复（那是长度截断专用，不能拿来掩盖语法错误）。
    """
    normalized = _normalize_fullwidth_quotes(text)
    if normalized == text:
        return None  # 没有全角引号可归一化 → 交给原有自愈链，不改行为
    trimmed = re.sub(r",\s*([\}\]])", r"\1", normalized)
    for candidate in (normalized, trimmed):
        for attempt in (candidate, _pad_unclosed_brackets(candidate)):
            try:
                parsed = json.loads(attempt)
            except json.JSONDecodeError:
                continue
            if _passes_structure_floor(parsed, expect_keys):
                return parsed
    return None


# ───────── 键名缺闭合引号（2026-11-12 真实失败）─────────
# 现场：星火 spark-x2.6 把 `"function": "目击叶飞濒死"` 写成
# `"function: "目击叶飞濒死"`（键的闭合引号被吞、冒号留在字符串里），同一份稿子
# 里 10 处全是这个字段。严格 json_schema 只是请求参数，网关并不做约束解码，
# 所以不能指望模型自己改；这是**确定性语法缺陷**，能修就不该让整轮生成判死。
#
# 修复纪律与全角引号一致：只改引号形态、不动值里任何一个字；只认结构位置
# （前面最近的非空白字符是 `{` / `,`）；修完必须 json.loads 成功且满足结构底线，
# 否则放弃恢复、继续走原链抛原错。
_MISSING_KEY_QUOTE_RE = re.compile(r'"([A-Za-z][A-Za-z0-9_-]{0,39}):\s*"')


def _repair_missing_key_quotes(text: str) -> str:
    """把结构位置上的 `"key: "value"` 补回 `"key": "value"`；其它文本原样保留。"""
    def _fix(match: "re.Match[str]") -> str:
        # 值内部出现同形态文本时，前一个非空白字符不会是 `{` / `,`，不动它。
        if _prev_nonspace_char(text, match.start()) not in "{,":
            return match.group(0)
        return '"%s": "' % match.group(1)

    return _MISSING_KEY_QUOTE_RE.sub(_fix, text)


def _recover_with_repaired_key_quotes(text: str,
                                      expect_keys: Tuple[str, ...] = ()) -> Optional[Any]:
    """键名缺引号的受控恢复：修完仍必须解析成功 + 过结构底线。"""
    repaired = _repair_missing_key_quotes(text)
    if repaired == text:
        return None  # 没有可修的形态 → 交给原有自愈链，不改行为
    trimmed = re.sub(r",\s*([\}\]])", r"\1", repaired)
    for candidate in (repaired, trimmed):
        for attempt in (candidate, _pad_unclosed_brackets(candidate)):
            try:
                parsed = json.loads(attempt)
            except json.JSONDecodeError:
                continue
            if _passes_structure_floor(parsed, expect_keys):
                return parsed
    return None


def _recover_from_markdown_assets(raw_text: str) -> Optional[Dict[str, Any]]:
    """当模型返回 Markdown 表格/列表而非结构化 JSON 时，从文本中提取资产对象。"""
    if not raw_text or not any(k in raw_text for k in ("人物", "角色", "场景", "道具", "characters", "scenes", "props")):
        return None
    res: Dict[str, List[Dict[str, Any]]] = {"characters": [], "scenes": [], "props": []}
    key_map = {
        "人物": "characters",
        "角色": "characters",
        "character": "characters",
        "场景": "scenes",
        "scene": "scenes",
        "道具": "props",
        "prop": "props",
    }
    ignore_headers = ("忽略", "判定", "说明", "分析", "理由", "候选", "已审核", "要求", "备注")

    # 预处理：把折叠/单行 Markdown 按段落和列表项断开换行
    headers = ["人物", "角色", "场景", "道具", "忽略", "判定说明", "候选判定", "说明", "characters", "scenes", "props"]
    pattern = r"(\s+)(#+\s*|\*\*|【)?(" + "|".join(headers) + r")(】|\*\*|[:：]|\b)"
    text = re.sub(pattern, r"\n\2\3\4", raw_text)
    text = re.sub(r"(\s+)([-*+]|\d+[\.、])\s+(\*\*)?", r"\n\2 \3", text)

    current_key: Optional[str] = None

    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue

        # 检查是否进入忽略/说明段落（如 ## 忽略, **忽略**, ### 候选判定等）
        if any(h in line for h in ignore_headers) and any(line.startswith(p) for p in ("#", "**", "【")) and len(line) < 30:
            current_key = None
            continue

        # 检查是否为 '人物：叶飞、张超' 等紧凑单行格式
        inline_match = re.match(r"^(?:[#*【\s\d\.、]*)(人物|角色|场景|道具|characters|scenes|props)[：:]\s*(.+)$", line, re.I)
        if inline_match:
            sec = key_map.get(inline_match.group(1).lower())
            if sec:
                items_str = inline_match.group(2).strip()
                for item_part in re.split(r"[,，、;；]", items_str):
                    clean_part = re.sub(r"[*_`]", "", item_part).strip()
                    clean_part = re.sub(r"[\(（][A-Z0-9\-]+[\)）]", "", clean_part).strip()
                    clean_part = re.split(r"[：:（\(]", clean_part)[0].strip()
                    clean_part = re.sub(r"\s*[-–—/]\s*alias(?:es)?.*$", "", clean_part, flags=re.I).strip()
                    if clean_part and clean_part not in ("无", "none", "-", "—") and not any(h in clean_part for h in ignore_headers):
                        if not any(clean_part == it.get("name") for it in res[sec]):
                            res[sec].append({"name": clean_part, "aliases": []})
                current_key = sec
                continue

        # 检查是否是主板块标题（如 ## 人物, **人物**, ### 1. 场景 等）
        clean_header = re.sub(r"[*_#【】\d\.\s]", "", line)
        matched_section = None
        for k, v in key_map.items():
            if k == clean_header or (k in clean_header and len(clean_header) <= 6):
                matched_section = v
                break
        if matched_section:
            current_key = matched_section
            continue

        if not current_key:
            continue

        # 过滤明确标注为忽略的行（如 - **雾气中**：忽略...）
        if "忽略" in line and any(sep in line for sep in ("：", ":", " - ")):
            continue

        # 表格格式：| 名称 | aliases |
        if "|" in line:
            parts = [p.strip() for p in line.split("|")]
            if parts and parts[0] == "":
                parts = parts[1:]
            if parts and parts[-1] == "":
                parts = parts[:-1]
            if not parts or all(set(p).issubset({"-", ":", " "}) for p in parts):
                continue
            first = parts[0].lower()
            if first in ("名称", "名字", "name", "人物", "角色", "场景", "道具", "实体", "序号"):
                continue
            name = re.sub(r"[*_`]", "", parts[0]).strip()
            name = re.sub(r"[\(（][A-Z0-9\-]+[\)）]", "", name).strip()
            name = re.sub(r"\s*[-–—/]\s*alias(?:es)?.*$", "", name, flags=re.I).strip()
            if not name or any(h in name for h in ignore_headers):
                continue
            aliases: List[str] = []
            for cell in parts[1:]:
                clean_cell = cell.strip()
                if (clean_cell and clean_cell not in ("—", "-", "无", "None", "新身份", "待确认")
                        and not clean_cell.startswith("既有实体") and "忽略" not in clean_cell):
                    aliases.extend([a.strip() for a in re.split(r"[,，、;；]", clean_cell) if a.strip()])
            if not any(name == item.get("name") for item in res[current_key]):
                res[current_key].append({"name": name, "aliases": aliases})

        # 列表条目格式：- **叶飞** 或 1. 叶飞
        elif line.startswith(("-", "*", "+")) or re.match(r"^\d+[\.、]\s*", line):
            # 缩进的 alias 子行，如 "  - aliases: 无" 或 "- aliases: 叶哥"
            if "alias" in line.lower() and not re.search(r"^\s*[-\*+]\s*\*\*[^\*]+?\*\*", line):
                raw_aliases = re.split(r"[：:]", line, 1)[-1].strip()
                clean_aliases = [a.strip() for a in re.split(r"[,，、;；]", raw_aliases)
                                 if a.strip() and a.strip() not in ("无", "none", "-", "—")]
                if res[current_key] and clean_aliases:
                    res[current_key][-1]["aliases"].extend(clean_aliases)
                continue

            cleaned = re.sub(r"[*_`]", "", re.sub(r"^([-\*+]|\d+[\.、])\s*", "", line)).strip()
            cleaned_no_code = re.sub(r"[\(（][A-Z0-9\-]+[\)）]", "", cleaned).strip()
            name = re.split(r"[：:（\(]", cleaned_no_code)[0].strip()
            name = re.sub(r"\s*[-–—/]\s*alias(?:es)?.*$", "", name, flags=re.I).strip()
            name = re.sub(r"\s*alias(?:es)?.*$", "", name, flags=re.I).strip()

            # 提取同一行内的 aliases（如果有）
            inline_aliases: List[str] = []
            if "alias" in cleaned.lower():
                m = re.search(r"alias(?:es)?\s*[:：]\s*([^\n\r]+)", cleaned, re.I)
                if m:
                    raw_a = m.group(1).strip()
                    inline_aliases = [a.strip() for a in re.split(r"[,，、;；]", raw_a)
                                      if a.strip() and a.strip() not in ("无", "none", "-", "—")]

            if (name.lower() in ("人物", "角色", "场景", "道具", "aliases", "无", "忽略")
                    or any(h in name for h in ignore_headers)):
                continue
            if name and not any(name == item.get("name") for item in res[current_key]):
                res[current_key].append({"name": name, "aliases": inline_aliases})

    if any(len(res[k]) > 0 for k in res):
        return res
    return None


def _parse_json_with_flag(raw_text: str,
                          allow_truncated_recovery: bool = False,
                          expect_keys: Tuple[str, ...] = ()) -> Tuple[Any, bool]:
    """解析并自愈 JSON，返回 `(对象, 是否自愈)`。

    「是否自愈」= 常规解析（第 3 步）失败、走了后续任一步才拿到对象：第 3b 步
    （全角引号归一化）、第 3c 步（键名补引号）、第 4 步（尾逗号）或第 5 步
    （补括号）。这个出口只给调用方判断
    「模型是不是被截断了」（C-SCRIPT-FINISH@1 的 `_json_repaired`），解析失败的抛错
    语义与 `clean_and_repair_json` 逐字一致。

    `allow_truncated_recovery` 只在上层确认「finish_reason=length」或「流未收到
    [DONE]」时传 True：模型在最常见的位置——某句节拍正文中间——被长度上限截断时
    （`"text": "他猛地转`），补括号救不回来；而解析失败会导致拿不到 `_truncated`、
    进不了续写、剧本入口 500。这时走受控的 partial 恢复（只丢弃不完整尾部，绝不
    补内容）。真实语法错误、模型拒答不满足触发条件，仍抛原错，文案一字不改。

    `expect_keys` 是可选的结构底线（例如分集要含 `episodes`）：只影响第 3b 步的全角
    恢复，缺键则视为修复失败、继续走原链。默认空 → 只要求「顶层非空对象」。
    """
    if not raw_text or not raw_text.strip():
        raise ValueError("输入文本为空，无法解析 JSON")
    
    text = raw_text.strip()
    
    # 1. 去除 ```json ... ``` 代码围栏
    fence_pattern = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)
    match = fence_pattern.search(text)
    if match:
        text = match.group(1).strip()
    
    # 2. 尝试寻找最外层大括号
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]
    
    # 3. 第一次常规解析
    try:
        return json.loads(text), False
    except json.JSONDecodeError:
        pass

    # 3b. 结构引号被写成中文全角引号（`“state_changes”`）→ 受控归一化后重试。
    #     只在原样解析失败时进入；修不出合法对象就返回 None，继续走原有自愈链。
    fullwidth = _recover_with_halfwidth_quotes(text, expect_keys)
    if fullwidth is not None:
        return fullwidth, True

    # 3c. 键名缺闭合引号（`"function: "值"`）→ 确定性补引号后重试。
    #     与 3b 同口径：只改引号形态，修不出合法对象就返回 None 继续原链。
    key_quotes = _recover_with_repaired_key_quotes(text, expect_keys)
    if key_quotes is not None:
        return key_quotes, True

    # 4. 自愈常见语法缺陷（末尾逗号、单引号等）：进入这一步即已自愈
    repaired = text
    # 去除尾部逗号例如: , } -> } 或 , ] -> ]
    repaired = re.sub(r",\s*([\}\]])", r"\1", repaired)
    
    try:
        return json.loads(repaired), True
    except json.JSONDecodeError:
        pass

    # 4b. 宽容型自愈（解决中文字符串内未转义双引号、未转义反斜杠/换行符与复杂语法缺陷）
    if json_repair is not None and not ("“" in text or "”" in text) and not allow_truncated_recovery:
        try:
            repaired_obj = json_repair.repair_json(text, return_objects=True)
            if (isinstance(repaired_obj, dict) and repaired_obj
                    and _passes_structure_floor(repaired_obj, expect_keys)
                    and _has_usable_payload(repaired_obj)):
                return repaired_obj, True
        except Exception:
            pass
        
    # 5. 自愈未闭合花括号与方括号（模型截断自愈）
    repaired = _pad_unclosed_brackets(repaired)
        
    try:
        parsed = json.loads(repaired)
    except Exception as e:
        markdown_recovered = _recover_from_markdown_assets(raw_text)
        if markdown_recovered is not None:
            return markdown_recovered, True
        return _raise_or_recover_truncated(
            raw_text, text, e, allow_truncated_recovery)
    # 补括号只补出空壳（例如 `{"scenes": []` → `{"scenes": []}`）：截断场景下不能当成功，
    # 否则上层会误以为「写完了但没内容」而跳过续写。交给恢复路径或抛原错。
    if allow_truncated_recovery and not _has_usable_scenes(parsed):
        return _raise_or_recover_truncated(
            raw_text, text, ValueError("截断后只剩空壳结构（scenes 为空）"),
            allow_truncated_recovery)
    return parsed, True


def clean_and_repair_json(raw_text: str) -> Dict[str, Any]:
    """清洗模型输出，去除 Markdown 围栏、前后陈述句，自愈未闭合括号并解析为 JSON。

    对外签名与抛错文案保持不变；需要「是否自愈」标记的内部调用方用
    `_parse_json_with_flag`。
    """
    parsed, _repaired = _parse_json_with_flag(raw_text)
    return parsed


# ─────────────── 截断信号：`_finish_reason` / `_truncated` / `_json_repaired` ───────────────
# 目的：让调用方分得清「模型正常写完」与「撞上输出上限被截断」。网关给的 finish_reason
# 是唯一权威信号；拿不到时不能报错（缺失即 unknown），否则老网关全部变成失败。
FINISH_REASON_VALUES = ("stop", "length", "content_filter")


def _normalize_finish_reason(value: Any) -> str:
    """把网关的 finish_reason 收敛成契约枚举；未知/缺失一律 `unknown`。"""
    text = str(value or "").strip().lower()
    return text if text in FINISH_REASON_VALUES else "unknown"


def _inject_completion_flags(result: Dict[str, Any], finish_reason: Any,
                             json_repaired: bool, saw_done: bool) -> Dict[str, Any]:
    """把三个截断信号追加到解析出的 JSON 对象上（既有键一律不改）。

    - `_truncated`：finish_reason=length，或「流在 [DONE] 之前结束 且 靠自愈才解析成功」。
      后者是网关不给 finish_reason 时的兜底：半截 JSON 被补括号救活，往往正是截断。
    """
    reason = _normalize_finish_reason(finish_reason)
    result["_finish_reason"] = reason
    result["_truncated"] = bool(reason == "length" or (not saw_done and json_repaired))
    result["_json_repaired"] = bool(json_repaired)
    return result


def _join_stream_fragment(value: Any) -> str:
    """把一个流式增量收敛成字符串。

    兼容两种上游写法：纯字符串，以及 OpenAI 风格的分片数组
    （数组里只有 `type` 为 text/output_text 的字典分片带文本）。
    正文与思考内容共用同一套规则，保证两者解析口径一致。
    """
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        return ""
    return "".join(
        str(part.get("text") or "")
        for part in value
        if isinstance(part, dict) and part.get("type") in ("text", "output_text")
    )


# ─────────────────── 严格结构化输出（json_schema）与自动降级 ───────────────────
# 严格模式能把「字段缺失 / 类型漂移」挡在模型侧，但并非所有网关都支持。
# 这里做三件事：
# 1) 环境变量总开关，出问题时可以立刻回退到 json_object；
# 2) 进程内记忆「某个 (model, base_url) 不支持严格模式」，避免每次请求都试错；
# 3) 业务层（如分集）可以按阶段登记 schema，共用调用点无需改动。
STRICT_SCHEMA_ENV = "NOVEL2DRAMA_JSON_SCHEMA"
STRICT_SCHEMA_DISABLED_VALUES = ("0", "false", "off", "no")
# 上游拒绝严格模式时，错误体里常见的提示词（小写匹配）。
STRICT_SCHEMA_REJECTION_HINTS = (
    "response_format", "json_schema", "unsupported", "not supported", "invalid",
)
# 只有「请求参数被拒绝」这两个状态码才值得降级重试。
STRICT_SCHEMA_REJECTION_STATUS = (400, 422)

_STRICT_SCHEMA_UNSUPPORTED: Set[Tuple[str, str]] = set()
_STRICT_SCHEMA_LOCK = threading.Lock()
# stage -> {"name": 名称, "schema": schema}；由业务层用 register_stage_schema 登记。
_STAGE_SCHEMAS: Dict[str, Dict[str, Any]] = {}

# ── 单批输出预算（S-SCRIPT-PIPELINE@1）──────────────────────────────────────
# 旧实现请求体里完全没有 max_tokens：输出上限取决于网关默认，一旦网关给个小值
# 就会 finish_reason=length，正文被截断（实测剧本只剩 414 字 / 62 字台词）。
# 剧本与分集单批 ≤8000 token 足够完整写完；
# 但分镜阶段包含 25~35 镜的完整视听调度、台词及 6 个双语判断位槽位，实际消耗通常在 9000~12000 token，
# 故 storyboard 阶段预算设为 16000 token，避免末尾镜头被截断为空桩。
DEFAULT_STAGE_MAX_TOKENS: Dict[str, int] = {
    "episode_plan": 8000,
    "script_draft": 8000,
    "script_refine": 8000,
    "storyboard": 16000,
}
MAX_TOKENS_ENV = "NOVEL2DRAMA_MAX_TOKENS"


def resolve_max_tokens(meta: Optional[Dict[str, Any]] = None, stage: str = "",
                       explicit: Any = None) -> int:
    """本轮应显式写入请求体的 ``max_tokens``；0 = 不设置（保持旧行为）。

    优先级：调用方显式值 > meta["max_tokens"] > 阶段环境变量 > 全局环境变量
    > DEFAULT_STAGE_MAX_TOKENS。未登记的阶段默认 0，避免影响出图/配音等其它链路。
    """
    info = meta if isinstance(meta, dict) else {}
    stage_key = str(stage or info.get("stage") or "").strip()
    candidates = (
        explicit,
        info.get("max_tokens"),
        os.environ.get(MAX_TOKENS_ENV + "_" + re.sub(r"\W", "_", stage_key).upper())
        if stage_key else None,
        os.environ.get(MAX_TOKENS_ENV),
        DEFAULT_STAGE_MAX_TOKENS.get(stage_key, 0),
    )
    for value in candidates:
        if value is None or value == "":
            continue
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            continue
        if parsed > 0:
            return min(parsed, 32768)
        if parsed == 0:
            return 0
    return 0


def json_schema_enabled() -> bool:
    """严格结构化输出总开关：默认开启；NOVEL2DRAMA_JSON_SCHEMA=0/false/off 时全部走 json_object。"""
    raw = str(os.environ.get(STRICT_SCHEMA_ENV, "") or "").strip().lower()
    return raw not in STRICT_SCHEMA_DISABLED_VALUES


def _capability_key(model: str, base_url: str) -> Tuple[str, str]:
    return (str(model or "").strip(), str(base_url or "").rstrip("/"))


def strict_schema_supported(model: str, base_url: str = "") -> bool:
    """该端点是否还没有被判定为「不支持严格模式」。"""
    with _STRICT_SCHEMA_LOCK:
        return _capability_key(model, base_url) not in _STRICT_SCHEMA_UNSUPPORTED


def mark_strict_schema_unsupported(model: str, base_url: str = "") -> None:
    """记住这个端点不支持严格模式；同进程后续请求直接走 json_object。"""
    with _STRICT_SCHEMA_LOCK:
        _STRICT_SCHEMA_UNSUPPORTED.add(_capability_key(model, base_url))


def reset_strict_schema_cache() -> None:
    """清空能力探测结果（换端点/换模型后重新探测，测试里也用得上）。"""
    with _STRICT_SCHEMA_LOCK:
        _STRICT_SCHEMA_UNSUPPORTED.clear()


def register_stage_schema(stage: str, schema: Dict[str, Any], name: str = "") -> None:
    """按调用阶段登记严格 JSON schema。

    chat_structured_stream 在调用方没有显式传 json_schema 时按 meta["stage"] 取用，
    这样「分集」这类业务可以自带 schema，而不必改动共用调用点。
    """
    stage_key = str(stage or "").strip()
    if not stage_key or not isinstance(schema, dict) or not schema:
        return
    with _STRICT_SCHEMA_LOCK:
        _STAGE_SCHEMAS[stage_key] = {"name": str(name or stage_key), "schema": schema}


def stage_schema(stage: Any) -> Optional[Dict[str, Any]]:
    """取出某阶段登记的 schema 记录（浅拷贝，调用方改不动登记表结构）。"""
    with _STRICT_SCHEMA_LOCK:
        record = _STAGE_SCHEMAS.get(str(stage or "").strip())
        return dict(record) if record else None


def _looks_like_schema_rejection(status: Any, body: str) -> bool:
    """判断这次 HTTP 失败是不是「不支持严格结构化输出」造成的。"""
    try:
        code = int(status or 0)
    except (TypeError, ValueError):
        return False
    if code not in STRICT_SCHEMA_REJECTION_STATUS:
        return False
    text = str(body or "").lower()
    return any(hint in text for hint in STRICT_SCHEMA_REJECTION_HINTS)


def _strict_response_format(json_schema: Dict[str, Any], schema_name: str) -> Dict[str, Any]:
    """严格模式请求体片段；strict 模式要求所有属性都列进 required，由 schema 自行保证。"""
    return {
        "type": "json_schema",
        "json_schema": {
            "name": str(schema_name or "plan"),
            "strict": True,
            "schema": json_schema,
        },
    }


def normalize_api_base(base_url: str) -> str:
    """把用户填的「接口地址」收敛成「API 根地址」。

    用户常直接把文档里的完整端点粘进来（例如讯飞星火
    `https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions`），
    而客户端自己会拼 `/chat/completions`，于是实际请求变成
    `.../v2/chat/completions/chat/completions` → 网关 404，
    表现成「接口配了但连不上」，很难自查。

    这里只去掉结尾那一段 `/chat/completions`，其余路径
    （`/images/generations`、`/audio/speech`、`/video/...`）仍按根地址拼，
    根地址本身（`/v1`、`/v2`）保持原样。
    """
    text = str(base_url or "").strip().rstrip("/")
    if text.lower().endswith("/chat/completions"):
        text = text[: -len("/chat/completions")].rstrip("/")
    return text


# ── 深度思考开关（讯飞星火 MaaS）────────────────────────────────────────
# 星火的 `thinking` 默认是 **enabled**：推理 token 与正文共用同一份
# max_tokens 预算。分集链路把单批上限压到 8000（老李预算铁律），
# 于是推理把预算吃光、正文一个字都没轮到，客户端拿到空串 →
# 「输入文本为空，无法解析 JSON」。
# 这类网关必须显式发 `thinking: {"type": "disabled"}` 才能真正走「标准档」。
THINKING_SWITCH_HOSTS = ("xf-yun.com", "xfyun.cn", "iflytek.com")
THINKING_SWITCH_ENV = "NOVEL2DRAMA_THINKING"


def supports_thinking_switch(base_url: str) -> bool:
    """该端点是否支持 ``thinking`` 开关（目前是讯飞星火 MaaS）。"""
    host = (urllib.parse.urlparse(str(base_url or "")).hostname or "").lower()
    return any(marker in host for marker in THINKING_SWITCH_HOSTS)


def thinking_switch_enabled() -> bool:
    """是否允许客户端主动关掉网关的深度思考。

    默认允许。设 ``NOVEL2DRAMA_THINKING=0/off/false`` 可保留网关默认行为
    （星火 = 开思考），代价是单批输出预算容易被推理占满。
    """
    raw = str(os.environ.get(THINKING_SWITCH_ENV, "") or "").strip().lower()
    return raw not in ("0", "off", "false", "no")


def thinking_switch_payload(base_url: str = "", enabled: bool = False) -> Dict[str, Any]:
    """显式 thinking 开关（讯飞等网关）。只由 wire 指定，不再按 host 猜。"""
    if not thinking_switch_enabled():
        return {}
    return {"thinking": {"type": "enabled" if enabled else "disabled"}}


def reasoning_family_for(model: str, base_url: str = "", wire: str = "") -> str:
    """推理线上字段族。先认用户显式指定的 wire，再认已知模型族的提示。

    没有供应商分支：任何 OpenAI 兼容端点都能接入。认不出来的模型返回空串，
    调用方就不发推理参数（交给端点自己的默认行为），绝不阻断请求。
    返回：``always`` / ``enable_thinking`` / ``reasoning_effort`` / ``thinking_switch`` / ``""``。
    """
    override = str(wire or "").strip().lower()
    if override in ("none", "off", "disabled"):
        return ""
    if override in ("thinking", "thinking_switch"):
        return "thinking_switch"
    if override == "enable_thinking":
        return "enable_thinking"
    if override == "reasoning_effort":
        return "reasoning_effort"
    if override == "always":
        return "always"
    name = str(model or "").strip().lower()
    if "deepseek-r1" in name:
        return "always"
    if "qwen3" in name:
        return "enable_thinking"
    if re.search(r"(?:^|/)o[1-9](?:[-./]|$)", name) or re.search(r"(?:^|/)gpt-5(?:[-./]|$)", name):
        return "reasoning_effort"
    return ""


class SiliconFlowClient:
    def __init__(self, api_key: str = "", base_url: str = "https://api.siliconflow.cn/v1", timeout: int = 120):
        self.api_key = api_key.strip()
        self.base_url = normalize_api_base(base_url)
        self.timeout = timeout

    def has_key(self) -> bool:
        return bool(self.api_key and len(self.api_key) > 5)

    @staticmethod
    def reasoning_family(model: str, base_url: str = "", wire: str = "") -> str:
        """该模型真正认的推理线上字段族；不认识返回空串。"""
        return reasoning_family_for(model, base_url, wire)

    @classmethod
    def supports_reasoning(cls, model: str, base_url: str = "", wire: str = "") -> bool:
        """模型是否已有明确的推理参数映射（供设置页提示，不用来判断能不能用）。"""
        return bool(reasoning_family_for(model, base_url, wire))

    @staticmethod
    def reasoning_payload(model: str, profile: str = "auto",
                          base_url: str = "", wire: str = "") -> Dict[str, Any]:
        """把档位映射成推理参数；认不出的模型返回空字典，绝不阻断请求。

        行业做法是「能识别就带上，识别不了就交给端点默认」：自定义 OpenAI
        兼容端点不应因为参数风格未知而 422。需要强制某种风格时用 ``wire``。
        """
        mode = str(profile or "auto").strip().lower()
        if mode not in ("deep", "standard", "auto"):
            raise ValueError("推理模式只能是 deep / standard / auto")
        if mode == "auto":
            return {}
        family = reasoning_family_for(model, base_url, wire)
        if family == "always":
            # 推理不可关：标准档也不发参数（模型仍会思考），不报错
            return {}
        if family == "enable_thinking":
            return {"enable_thinking": mode == "deep"}
        if family == "reasoning_effort":
            return {"reasoning_effort": "high" if mode == "deep" else "medium"}
        if family == "thinking_switch":
            return thinking_switch_payload(enabled=(mode == "deep"))
        return {}

    def chat_completion(
        self,
        messages: List[Dict[str, str]],
        model: str = "",
        temperature: float = 0.3,
        response_format: Optional[str] = "json_object",
        label: str = "",
        meta: Optional[Dict[str, Any]] = None,
        on_status: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_raw: Optional[Callable[[str], None]] = None,
        response_meta: Optional[Dict[str, Any]] = None,
        attempt_budget: Optional[_AttemptBudget] = None,
    ) -> str:
        """调用文本模型生成，支持结构化输出约束。label/meta 仅用于任务台账展示。

        返回值仍是正文文本（既有调用方不受影响）。需要截断信号的调用方（
        `chat_structured`）传一个 dict 进来，这里把 `finish_reason` 写进去；
        不传则不写、行为与改动前完全一致。
        ``attempt_budget``：单候选尝试预算（结构化链路传入，普通调用不传不生效）。
        """
        if not self.has_key():
            raise ValueError("未配置硅基流动 API Key，请在工作台设置中填入")
        if not str(model or "").strip():
            raise ValueError("未配置文字模型 ID，请先在工作台设置中配置")

        cancel_token = _cancellation.current_token() if _cancellation else None
        if cancel_token is not None:
            meta = dict(meta or {})
            meta["request_id"] = cancel_token.request_id
        task_id = _task_start("llm", label or "文本模型调用", detail=model, model=model, meta=meta)
        input_chars = sum(len(str(m.get("content", ""))) for m in messages)
        started_at = time.time()

        def emit_status(status: str, **fields: Any) -> None:
            _task_touch(task_id)
            if not on_status:
                return
            payload = {"status": status, "model": model, "input_chars": input_chars,
                       "elapsed_ms": int(max(0.0, time.time() - started_at) * 1000)}
            if isinstance(meta, dict) and meta.get("request_id"):
                payload["request_id"] = meta["request_id"]
            payload.update(fields)
            try:
                on_status(payload)
            except Exception:
                pass

        def _notify_slot_wait() -> None:
            emit_status("waiting_slot", kind="llm")

        def _on_http_retry(attempt: int, delay: float, exc: BaseException) -> None:
            emit_status("request_retrying", attempt=attempt, retry_delay_sec=round(delay, 2),
                        failure_kind="transient_http"
                        if isinstance(exc, urllib.error.HTTPError) else "transient_network")

        url = f"{self.base_url}/chat/completions"
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "stream": False
        }
        budget = resolve_max_tokens(meta=meta)
        if budget > 0:
            payload["max_tokens"] = budget
        if response_format == "json_object":
            payload["response_format"] = {"type": "json_object"}
        elif isinstance(response_format, dict) and response_format:
            # 严格模式片段（`_strict_response_format` 的返回值）：chat_structured
            # 在端点支持时传入，其他调用方仍传字符串，行为不变。
            payload["response_format"] = response_format
        # 星火这类「默认开着深度思考」的网关：显式关掉，否则推理会吃光
        # 与正文共用的 max_tokens 预算，正文一个字都拿不到。
        payload.update(thinking_switch_payload(self.base_url))

        try:
            emit_status("request_started")
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            # 并发槽位只包住供应商请求本身：领不到槽位就排队并广播 waiting_slot。
            with _KindSlot("llm", on_wait=_notify_slot_wait):
                res = self._post_json(url, payload, cancel_token=cancel_token,
                                      on_retry=_on_http_retry, task_id=task_id,
                                      attempt_budget=attempt_budget)
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            emit_status("response_started")
            choices = res.get("choices", [])
            if not choices:
                raise ValueError(f"硅基流动响应无内容: {res}")
            content = choices[0].get("message", {}).get("content", "")
            reasoning = choices[0].get("message", {}).get("reasoning_content") or ""
            if not str(content or "").strip() and str(reasoning or "").strip():
                raise ValueError(
                    "模型只返回了思考内容、正文为空：推理 token 占满了单批输出上限"
                    "（max_tokens=%s）。请把推理档保持为「标准」（关闭深度思考），"
                    "或调大单批 token 上限。"
                    % (budget if budget > 0 else "网关默认"))
            if isinstance(response_meta, dict):
                # 只传「网关给了的值」：缺省保持不写，由调用方统一收敛成 unknown。
                response_meta["finish_reason"] = choices[0].get("finish_reason")
            usage = res.get("usage") if isinstance(res.get("usage"), dict) else {}
            if on_raw:
                try:
                    on_raw(str(content))
                except Exception:
                    pass
            _task_finish(
                task_id,
                note=f"返回 {len(content)} 字",
                meta={
                    "input_chars": input_chars,
                    "output_chars": len(content),
                    "tokens": usage.get("total_tokens"),
                    # 费用估算按输入/输出分开计价；上游没给就是 None（不按猜的算钱）。
                    "prompt_tokens": usage.get("prompt_tokens"),
                    "completion_tokens": usage.get("completion_tokens"),
                },
            )
            emit_status("response_completed", output_chars=len(content), usage=usage)
            return content
        except Exception as e:
            if cancel_token is not None and cancel_token.is_cancelled():
                cancelled = _cancellation.LLMCancelled(cancel_token.reason or "大模型请求已取消")
                emit_status("request_cancelled")
                _task_finish(task_id, status="cancelled", note=str(cancelled))
                raise cancelled from e
            emit_status("request_failed", failure_type="response_error")
            _task_fail(task_id, e)
            raise

    def chat_structured(
        self,
        messages: List[Dict[str, str]],
        model: str = "",
        temperature: float = 0.3,
        label: str = "",
        meta: Optional[Dict[str, Any]] = None,
        on_status: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_raw: Optional[Callable[[str], None]] = None,
        json_schema: Optional[Dict[str, Any]] = None,
        schema_name: str = "plan",
        on_retry: Optional[Callable[[int, str], None]] = None,
        parse_retries: Optional[int] = None,
        fallback_models: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """结构化调用的对外入口：确定性缓存 → 主模型 → 后备模型链。

        - 结果缓存（``llm_cache``，按 meta["stage"] 决定是否启用）：命中直接回放
          已解析对象并打 ``_cache_hit`` 标记，台账记「缓存命中」，不发起供应商
          请求；截断 / 拒答 / 解析失败的结果一律不进缓存；键含 base_url 与
          **实际产出的候选模型**——后备模型的结果不会串到主模型键下，换网关
          的同名模型也不会互相回放；
        - ``fallback_models``：主模型失败后的后备链（主模型在前，去重去空）。
          解析崩溃 / 拒答 / 限流 / 5xx / 连接失败才换模；取消、未配置、
          401/402/403 立即原样抛出——换模型救不了换密钥；
        - 每次模型尝试独立发起请求、独立记台账（重试权与记账同层的纪律）；
          每个候选各持一张尝试预算（NOVEL2DRAMA_MAX_ATTEMPTS，默认 12 次供
          应商请求），解析重出 / 严格降级 / 瞬态重试都在同一张预算内收口。
        其余参数与行为见 `_chat_structured_model`。
        """
        stage = (str((meta or {}).get("stage") or "").strip()
                 if isinstance(meta, dict) else "")
        candidates = model_candidates(model, fallback_models)
        cache_keys: Dict[str, str] = {}
        if llm_cache is not None and stage:
            # 逐候选算键并预检：主模型键未命中时后备模型的历史结果也能直接
            # 复用（零供应商请求）；后备产出只落自己的键，绝不冒充主模型。
            for candidate in candidates:
                key = llm_cache.entry_key(stage, candidate, temperature, schema_name,
                                          messages, base_url=self.base_url)
                if key:
                    cache_keys[candidate] = key
                    cached = llm_cache.lookup(key)
                    if isinstance(cached, dict):
                        hit_task = _task_start("llm", label or "文本模型调用（缓存命中）",
                                               detail=candidate, model=candidate, meta=meta)
                        if on_status:
                            try:
                                on_status({"status": "cache_hit", "model": candidate,
                                           "stage": stage})
                            except Exception:
                                pass
                        _task_finish(hit_task, note="缓存命中，未发起供应商请求",
                                     meta={"cache_hit": True})
                        return dict(cached, _cache_hit=True)

        last_error: Optional[BaseException] = None
        for index, candidate in enumerate(candidates):
            try:
                result = self._chat_structured_model(
                    messages, model=candidate, temperature=temperature, label=label,
                    meta=meta, on_status=on_status, on_raw=on_raw,
                    json_schema=json_schema, schema_name=schema_name,
                    on_retry=on_retry, parse_retries=parse_retries,
                    attempt_budget=_AttemptBudget())
                store_key = cache_keys.get(candidate)
                if store_key and isinstance(result, dict) and not result.get("_truncated"):
                    llm_cache.store(store_key, result)
                return result
            except (urllib.error.HTTPError, RuntimeError, ValueError) as error:
                if fatal_for_fallback(error):
                    raise
                last_error = error
                if index + 1 < len(candidates) and on_status:
                    try:
                        on_status({"status": "model_fallback", "model": candidate,
                                   "next_model": candidates[index + 1],
                                   "reason": str(error)[:300]})
                    except Exception:
                        pass
        assert last_error is not None
        raise last_error

    def _chat_structured_model(
        self,
        messages: List[Dict[str, str]],
        model: str = "",
        temperature: float = 0.3,
        label: str = "",
        meta: Optional[Dict[str, Any]] = None,
        on_status: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_raw: Optional[Callable[[str], None]] = None,
        json_schema: Optional[Dict[str, Any]] = None,
        schema_name: str = "plan",
        on_retry: Optional[Callable[[int, str], None]] = None,
        parse_retries: Optional[int] = None,
        attempt_budget: Optional[_AttemptBudget] = None,
    ) -> Dict[str, Any]:
        """调用文本模型并使用自愈器返回标准 Python 字典对象。

        结构化输出与 `chat_structured_stream` 同款：显式传入的 json_schema 优先；
        缺省按 meta["stage"] 取业务层登记的 schema（如剧本初稿在 studio_server 登记）。
        端点拒绝严格模式（400/422 且提示参数不支持）时自动退回 json_object 重试一次，
        并在进程内记住该 (model, base_url) 不支持严格模式；NOVEL2DRAMA_JSON_SCHEMA
        关闭时全部走 json_object。

        **模型输出解析失败不再判死整轮**：只对 `StructuredOutputParseError` 做
        `parse_retries` 次（默认 2）有界重出；`on_retry` 通知上层清缓冲与播报。
        余额/密钥/取消/拒答/正文为空等不可重试错误一律原样抛出。
        ``attempt_budget``：单候选尝试预算；缺省自建（直接调用本方法也受预算约束）。
        """
        budget = attempt_budget if attempt_budget is not None else _AttemptBudget()
        # 与流式入口同一套取用与降级判定；两处保持逐行一致，改动必须同步。
        effective_schema = json_schema if isinstance(json_schema, dict) and json_schema else None
        effective_name = schema_name
        if effective_schema is None:
            registered = stage_schema((meta or {}).get("stage") if isinstance(meta, dict) else "")
            if registered:
                effective_schema = registered.get("schema")
                effective_name = str(registered.get("name") or schema_name)
        strict_state: Dict[str, bool] = {
            "use": bool(effective_schema) and json_schema_enabled() and
            strict_schema_supported(model, self.base_url)}
        # 非流式路径的截断信号：finish_reason 由 chat_completion 写进这个 dict。
        # 非流式没有 [DONE] 的概念，`saw_done` 恒为 True（只按 finish_reason 判截断）。
        response_meta: Dict[str, Any] = {}
        last_raw = [""]

        def parse_once() -> Any:
            """发一次完整请求并解析；解析类错误交给 `_call_with_parse_retry`。"""
            response_meta.clear()
            try:
                raw = self.chat_completion(
                    messages,
                    model=model,
                    temperature=temperature,
                    response_format=(
                        _strict_response_format(effective_schema or {}, effective_name)
                        if strict_state["use"] else "json_object"),
                    label=label,
                    meta=meta,
                    on_status=on_status,
                    on_raw=on_raw,
                    response_meta=response_meta,
                    attempt_budget=budget,
                )
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", errors="replace")
                if not (strict_state["use"] and _looks_like_schema_rejection(e.code, body)):
                    raise
                # 端点不支持严格模式：记住这个 (model, base_url)，本次退回 json_object
                # 重试一次；后续同端点请求不再试错（与流式降级同款）。
                mark_strict_schema_unsupported(model, self.base_url)
                if budget.exhausted():
                    # 预算耗尽不再主动升级：原样抛出，交给上层收口。
                    raise
                strict_state["use"] = False
                raw = self.chat_completion(
                    messages,
                    model=model,
                    temperature=temperature,
                    response_format="json_object",
                    label=label,
                    meta=meta,
                    on_status=on_status,
                    on_raw=on_raw,
                    response_meta=response_meta,
                    attempt_budget=budget,
                )
            last_raw[0] = raw
            if _cancellation:
                _cancellation.check_cancelled()
            # 只有网关明确给了 finish_reason=length 才允许 partial 恢复；
            # 其它失败（真实语法错误/拒答）保持原样抛错。
            parsed, json_repaired = _parse_json_with_flag(
                raw,
                allow_truncated_recovery=(
                    _normalize_finish_reason(response_meta.get("finish_reason"))
                    == "length"),
            )
            # 解析结果不是 dict（例如网关直接回了数组）时原样返回，不注入、不吞异常。
            if not isinstance(parsed, dict):
                return parsed
            return _inject_completion_flags(
                parsed, response_meta.get("finish_reason"), json_repaired, saw_done=True)

        try:
            return _call_with_parse_retry(
                parse_once, on_retry=on_retry, retries=parse_retries,
                attempt_budget=budget)
        except ValueError:
            # 只在「重出到上限仍失败」时播报：重试途中的失败不播报，否则界面
            # 会先红一下再继续。HTTP / 取消等异常不是 ValueError，不会被误标。
            if on_status:
                try:
                    on_status({"status": "request_failed", "model": model,
                               "failure_type": "json_parse_error",
                               "output_chars": len(last_raw[0]),
                               "request_id": (meta or {}).get("request_id")
                               if isinstance(meta, dict) else ""})
                except Exception:
                    pass
            raise

    def chat_structured_stream(
        self,
        messages: List[Dict[str, str]],
        model: str,
        temperature: float = 0.3,
        label: str = "",
        meta: Optional[Dict[str, Any]] = None,
        on_delta: Optional[Callable[[str], None]] = None,
        on_status: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_raw: Optional[Callable[[str], None]] = None,
        reasoning_profile: str = "standard",
        reasoning_wire: str = "",
        should_cancel: Optional[Callable[[], bool]] = None,
        on_reasoning: Optional[Callable[[str], None]] = None,
        json_schema: Optional[Dict[str, Any]] = None,
        schema_name: str = "plan",
        on_retry: Optional[Callable[[int, str], None]] = None,
        parse_retries: Optional[int] = None,
        fallback_models: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """流式结构化调用的对外入口：主模型 → 后备模型链。

        ``fallback_models`` 与非流式入口同一套判定（见 `chat_structured`）：
        解析崩溃 / 拒答 / 限流 / 5xx / 连接失败才换模，取消、未配置、
        401/402/403 原样抛出。流式路径**不接结果缓存**——预览流需要真实
        增量，回放缓存对象只会让前端看起来卡死；流式调用的确定性复用在
        调用方（handler）层做：校验通过后由调用方落缓存、重入时先行回放。
        每个候选各持一张尝试预算（同非流式入口）。其余参数与行为见
        `_chat_structured_stream_model`。
        """
        candidates = model_candidates(model, fallback_models)
        last_error: Optional[BaseException] = None
        for index, candidate in enumerate(candidates):
            try:
                return self._chat_structured_stream_model(
                    messages, model=candidate, temperature=temperature, label=label,
                    meta=meta, on_delta=on_delta, on_status=on_status, on_raw=on_raw,
                    reasoning_profile=reasoning_profile, reasoning_wire=reasoning_wire,
                    should_cancel=should_cancel, on_reasoning=on_reasoning,
                    json_schema=json_schema, schema_name=schema_name,
                    on_retry=on_retry, parse_retries=parse_retries,
                    attempt_budget=_AttemptBudget())
            except (urllib.error.HTTPError, RuntimeError, ValueError) as error:
                if fatal_for_fallback(error):
                    raise
                last_error = error
                if index + 1 < len(candidates) and on_status:
                    try:
                        on_status({"status": "model_fallback", "model": candidate,
                                   "next_model": candidates[index + 1],
                                   "reason": str(error)[:300]})
                    except Exception:
                        pass
        assert last_error is not None
        raise last_error

    def _chat_structured_stream_model(
        self,
        messages: List[Dict[str, str]],
        model: str,
        temperature: float = 0.3,
        label: str = "",
        meta: Optional[Dict[str, Any]] = None,
        on_delta: Optional[Callable[[str], None]] = None,
        on_status: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_raw: Optional[Callable[[str], None]] = None,
        reasoning_profile: str = "standard",
        reasoning_wire: str = "",
        should_cancel: Optional[Callable[[], bool]] = None,
        on_reasoning: Optional[Callable[[str], None]] = None,
        json_schema: Optional[Dict[str, Any]] = None,
        schema_name: str = "plan",
        on_retry: Optional[Callable[[int, str], None]] = None,
        parse_retries: Optional[int] = None,
        attempt_budget: Optional[_AttemptBudget] = None,
    ) -> Dict[str, Any]:
        """Stream an OpenAI-compatible JSON response, then parse it as one object.

        on_delta 只收正文增量（结果内容）；on_reasoning 收模型思考增量
        （`delta.reasoning_content`，兼容部分网关的 `delta.reasoning`）。
        思考内容不进 chunks、不参与 JSON 解析，回调异常也不影响本次生成。

        结构化输出：传了 json_schema 且端点支持时用严格模式（json_schema），
        否则退回 json_object。端点拒绝严格模式（400/422 且提示参数不支持）时
        自动降一级重试一次，并在进程内记住该 (model, base_url) 不支持严格模式。
        NOVEL2DRAMA_JSON_SCHEMA=0/false/off 可整体回退到 json_object。

        **解析失败不中断流**：只在结构化 JSON 解析/自愈彻底失败时，有界重出一版
        （默认 2 次，见 `_call_with_parse_retry`）。重出前 `on_retry` 通知上层清空
        增量预览缓冲，避免两版正文拼成一份；不可重试错误原样抛出。

        记账纪律：被瞬态重试 / 降级重试丢弃的尝试，其已收到的 usage 计入
        ``unsettled_usage``（上游可能已计费），随成功 / 失败 / 取消一起写台账；
        ``attempt_budget`` 是单候选尝试预算，缺省自建。
        """
        if not self.has_key():
            raise ValueError("未配置硅基流动 API Key，请在工作台设置中填入")
        if not str(model or "").strip():
            raise ValueError("未配置文字模型 ID，请先在工作台设置中配置")
        request_budget = attempt_budget if attempt_budget is not None else _AttemptBudget()

        cancel_token = _cancellation.current_token() if _cancellation else None
        if cancel_token is not None:
            meta = dict(meta or {})
            meta["request_id"] = cancel_token.request_id
        task_id = _task_start("llm", label or "文本模型流式调用", detail=model,
                              model=model, meta=meta)
        input_chars = sum(len(str(m.get("content", ""))) for m in messages)
        started_at = time.time()

        def emit_status(status: str, **fields: Any) -> None:
            _task_touch(task_id)
            if not on_status:
                return
            payload = {
                "status": status,
                "model": model,
                "input_chars": input_chars,
                "elapsed_ms": int(max(0.0, time.time() - started_at) * 1000),
            }
            if isinstance(meta, dict) and meta.get("request_id"):
                payload["request_id"] = meta["request_id"]
            payload.update(fields)
            try:
                on_status(payload)
            except Exception:
                # Observability must never turn a successful provider response
                # into a failed generation.
                pass

        # 显式传入的 schema 优先；缺省时按 meta["stage"] 取业务层登记的 schema
        # （例如分集任务在 episode_plan_jobs 里登记，共用调用点无需改动）。
        effective_schema = json_schema if isinstance(json_schema, dict) and json_schema else None
        effective_name = schema_name
        if effective_schema is None:
            registered = stage_schema((meta or {}).get("stage") if isinstance(meta, dict) else "")
            if registered:
                effective_schema = registered.get("schema")
                effective_name = str(registered.get("name") or schema_name)
        # 端点已被判定不支持严格模式时直接走 json_object，不再重复试错。
        strict_state: Dict[str, bool] = {
            "use": bool(effective_schema) and json_schema_enabled() and
            strict_schema_supported(model, self.base_url)}

        chunks: List[str] = []
        data_lines: List[str] = []
        usage: Dict[str, Any] = {}
        # 被丢弃尝试的 usage 累积（上游可能已计费）：瞬态重试 / 降级重试清空
        # usage 前先把已收到的数值吸进来，最终随任务一起入账（纪律：每次尝试
        # 的账都要能对上，宁可标 unsettled 也不许凭空消失）。
        unsettled_usage: Dict[str, Any] = {}

        def _absorb_usage(src: Dict[str, Any], dst: Dict[str, Any]) -> None:
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                value = src.get(key)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    dst[key] = dst.get(key, 0) + value

        def _unsettled_meta() -> Optional[Dict[str, Any]]:
            """把当前尝试 + 被丢弃尝试的用量合成一份台账 meta；没有就不写。"""
            combined: Dict[str, Any] = {}
            _absorb_usage(usage, combined)
            for key, value in unsettled_usage.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    combined["unsettled_" + key] = (
                        combined.get("unsettled_" + key, 0) + value)
            meta_out: Dict[str, Any] = {}
            for key in ("prompt_tokens", "completion_tokens", "unsettled_prompt_tokens",
                        "unsettled_completion_tokens"):
                if key in combined:
                    meta_out[key] = combined[key]
            return meta_out or None

        # 单批输出预算：请求体里写死的那份，也是「正文被推理挤空」时的诊断依据。
        budget = resolve_max_tokens(meta=meta)
        # 截断信号：最后一个非空 finish_reason，以及是否真的收到了 [DONE]。
        # 放 dict 里承载，consume_event / stream_once 两个闭包都不需要 nonlocal。
        stream_state: Dict[str, Any] = {"finish_reason": "", "saw_done": False,
                                        "reasoning_chars": 0}
        # HTTPError 的响应体只能读一次：降级判定读掉以后要留存，失败时才不丢诊断信息。
        http_error_bodies: List[str] = []

        def _notify_slot_wait() -> None:
            emit_status("waiting_slot", kind="llm")

        def _on_stream_retry(attempt: int, delay: float, exc: BaseException) -> None:
            # 重试是全新一次请求：清掉上一次尝试可能残留的流缓冲与截断信号，
            # 口径与严格 schema 降级重试前的清场完全一致；被丢弃尝试的 usage
            # 先吸进 unsettled（上游可能已计费），不许凭空消失。
            _absorb_usage(usage, unsettled_usage)
            chunks.clear()
            data_lines.clear()
            usage.clear()
            stream_state["finish_reason"] = ""
            stream_state["saw_done"] = False
            emit_status("request_retrying", attempt=attempt, retry_delay_sec=round(delay, 2),
                        failure_kind="transient_http"
                        if isinstance(exc, urllib.error.HTTPError) else "transient_network")

        def cancellation_requested() -> bool:
            if cancel_token is not None and cancel_token.is_cancelled():
                return True
            try:
                return bool(should_cancel and should_cancel())
            except Exception:
                return False

        def consume_event() -> bool:
            if not data_lines:
                return False
            event_data = "\n".join(data_lines)
            data_lines.clear()
            if event_data.strip() == "[DONE]":
                stream_state["saw_done"] = True
                return True
            try:
                event = json.loads(event_data)
            except json.JSONDecodeError as e:
                raise ValueError("文字模型返回了无法解析的流事件") from e
            event_usage = event.get("usage")
            if isinstance(event_usage, dict):
                usage.update(event_usage)
            choices = event.get("choices") or []
            if not choices:
                return False
            # 取最后一个非空的 finish_reason：多数网关只在收尾事件里给。
            finish_reason = choices[0].get("finish_reason")
            if finish_reason:
                stream_state["finish_reason"] = str(finish_reason).strip()
            delta_obj = choices[0].get("delta") or {}
            # 思考内容：硅基流动/OpenAI 兼容网关给 reasoning_content，个别网关给 reasoning。
            reasoning = delta_obj.get("reasoning_content")
            if reasoning is None:
                reasoning = delta_obj.get("reasoning")
            reasoning_text = _join_stream_fragment(reasoning)
            if reasoning_text:
                stream_state["reasoning_chars"] = int(stream_state["reasoning_chars"]) + len(reasoning_text)
                # 思考流也算“模型还在工作”，不能等正文才刷新任务心跳。
                _task_touch(task_id)
                if on_reasoning:
                    try:
                        on_reasoning(reasoning_text)
                    except Exception:
                        # 观测通道不能把一次正常的模型响应变成失败。
                        pass
            delta = _join_stream_fragment(delta_obj.get("content"))
            if delta:
                chunks.append(delta)
                _task_touch(task_id)
                if on_delta:
                    on_delta(delta)
            return False

        def stream_once(use_strict: bool) -> None:
            """发一次流式请求；正文与思考回调语义与单次调用完全一致。

            降级重试前清空缓冲，避免把两次尝试的正文拼在同一份 JSON 里；
            被丢弃尝试的 usage 先吸进 unsettled（上游可能已计费）。
            """
            _absorb_usage(usage, unsettled_usage)
            chunks.clear()
            data_lines.clear()
            usage.clear()
            # 降级重试是两次独立请求：截断信号也必须清空，不能沿用上一次的值。
            stream_state["finish_reason"] = ""
            stream_state["saw_done"] = False
            payload: Dict[str, Any] = {
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "response_format": (
                    _strict_response_format(effective_schema or {}, effective_name)
                    if use_strict else {"type": "json_object"}),
                "stream": True,
            }
            if budget > 0:
                payload["max_tokens"] = budget
            payload.update(self.reasoning_payload(model, reasoning_profile, self.base_url,
                                                  reasoning_wire))
            req = urllib.request.Request(
                f"{self.base_url}/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                },
            )
            monitor_stop = threading.Event()
            # 并发槽位必须覆盖「连接 + 整个流式读取」：流式占用正是最稀缺的
            # 供应商并发额度，只包 urlopen 会变成「排队进去又立即超卖」。
            # 瞬态重试也在这一层生效（_open_retrying）；重试时 _on_stream_retry
            # 先清缓冲，避免两版正文拼进同一份 JSON。
            with _KindSlot("llm", on_wait=_notify_slot_wait):
                resp = self._open_retrying(
                    req, timeout=max(self.timeout, 600), cancel_token=cancel_token,
                    on_retry=_on_stream_retry, task_id=task_id,
                    attempt_budget=request_budget)
                if should_cancel:
                    def monitor_cancel() -> None:
                        while not monitor_stop.wait(0.1):
                            if cancellation_requested():
                                try:
                                    resp.close()
                                except Exception:
                                    pass
                                return

                    threading.Thread(target=monitor_cancel,
                                     name="llm-cancel-watch", daemon=True).start()
                try:
                    emit_status("response_started", http_status=getattr(resp, "status", None))
                    for raw_line in resp:
                        if cancellation_requested():
                            raise InterruptedError("大模型请求已取消")
                        if cancel_token is not None:
                            cancel_token.raise_if_cancelled()
                        line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                        if not line:
                            if consume_event():
                                break
                        elif line.startswith("data:"):
                            data_lines.append(line[5:].lstrip())
                    else:
                        consume_event()
                finally:
                    monitor_stop.set()
                    if cancel_token is not None:
                        cancel_token.detach_response(resp)
                    try:
                        resp.close()
                    except Exception:
                        pass

        def parse_once() -> Any:
            """收完一整个流、解析成对象；只有解析类失败才交给外层有界重出。"""
            emit_status("request_started")
            if cancellation_requested():
                raise InterruptedError("大模型请求已取消")
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            try:
                stream_once(strict_state["use"])
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", errors="replace")
                http_error_bodies.append(body)
                if not (strict_state["use"] and not cancellation_requested() and
                        _looks_like_schema_rejection(e.code, body)):
                    raise
                # 端点不支持严格模式：记住这个 (model, base_url)，
                # 本次退回 json_object 重试一次；后续同端点请求不再试错。
                mark_strict_schema_unsupported(model, self.base_url)
                if request_budget.exhausted():
                    # 尝试预算耗尽不再主动升级：原样抛出，交给上层收口。
                    raise
                strict_state["use"] = False
                stream_once(False)
            raw = "".join(chunks)
            if cancellation_requested():
                raise InterruptedError("大模型请求已取消")
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            if on_raw:
                on_raw(raw)
            # 只有思考、没有正文：推理 token 把单批输出预算吃光了。
            # 这不是「JSON 格式不对」，重试没用——必须换档位或调大预算。
            if not raw.strip() and int(stream_state["reasoning_chars"]) > 0:
                raise ValueError(
                    "模型只返回了思考内容、正文为空：推理 token 占满了单批输出上限"
                    "（max_tokens=%s）。请把推理档保持为「标准」（关闭深度思考），"
                    "或调大单批 token 上限。"
                    % (budget if budget > 0 else "网关默认"))
            # 流式的截断上下文：finish_reason=length，或流在 [DONE] 之前就结束了
            # （网关不给 reason 时，断流本身就是「没写完」的证据）。
            parsed, json_repaired = _parse_json_with_flag(
                raw,
                allow_truncated_recovery=(
                    _normalize_finish_reason(stream_state["finish_reason"]) == "length"
                    or not stream_state["saw_done"]),
            )
            _task_finish(task_id, note=f"流式返回 {len(raw)} 字",
                         meta=dict(
                             {"input_chars": input_chars, "output_chars": len(raw),
                              "tokens": usage.get("total_tokens"),
                              # 流式 usage 可能只在最后一个事件里给；缺一个就不计费。
                              "prompt_tokens": usage.get("prompt_tokens"),
                              "completion_tokens": usage.get("completion_tokens")},
                             **(_unsettled_meta() or {})))
            emit_status("response_completed", output_chars=len(raw), usage=usage)
            # 解析结果不是 dict 时原样返回（既有语义不变），不注入三键。
            if not isinstance(parsed, dict):
                return parsed
            return _inject_completion_flags(
                parsed, stream_state["finish_reason"], json_repaired,
                saw_done=bool(stream_state["saw_done"]))

        try:
            return _call_with_parse_retry(
                parse_once, on_retry=on_retry, retries=parse_retries,
                attempt_budget=request_budget)
        except InterruptedError as e:
            emit_status("request_cancelled")
            _task_finish(task_id, status="cancelled", note=str(e),
                         meta=_unsettled_meta())
            raise
        except urllib.error.HTTPError as e:
            if cancellation_requested():
                cancelled = _cancellation.LLMCancelled(
                    cancel_token.reason if cancel_token is not None else "大模型请求已取消")
                emit_status("request_cancelled")
                _task_finish(task_id, status="cancelled", note=str(cancelled),
                             meta=_unsettled_meta())
                raise cancelled from e
            # 降级判定可能已经读过响应体（再读为空）；空串时回退到留存的文本。
            fresh_body = e.read().decode("utf-8", errors="replace")
            err_body = fresh_body or (http_error_bodies[-1] if http_error_bodies else "")
            error = RuntimeError(f"API HTTP {e.code}: {err_body}")
            emit_status("request_failed", failure_type="http_error", http_status=e.code)
            # 失败任务也要把已知用量（含被丢弃尝试）落账：上游可能已计费。
            _task_update(task_id, meta=_unsettled_meta())
            _task_fail(task_id, error)
            raise error
        except urllib.error.URLError as e:
            if cancellation_requested():
                cancelled = _cancellation.LLMCancelled(
                    cancel_token.reason if cancel_token is not None else "大模型请求已取消")
                emit_status("request_cancelled")
                _task_finish(task_id, status="cancelled", note=str(cancelled),
                             meta=_unsettled_meta())
                raise cancelled from e
            error = RuntimeError(f"API 连接失败: {e.reason}")
            emit_status("request_failed", failure_type="connection_error")
            _task_update(task_id, meta=_unsettled_meta())
            _task_fail(task_id, error)
            raise error
        except Exception as e:
            if cancellation_requested():
                cancelled = _cancellation.LLMCancelled(
                    cancel_token.reason if cancel_token is not None else "大模型请求已取消")
                emit_status("request_cancelled")
                _task_finish(task_id, status="cancelled", note=str(cancelled),
                             meta=_unsettled_meta())
                raise cancelled from e
            if on_raw and chunks:
                try:
                    on_raw("".join(chunks))
                except Exception:
                    pass
            emit_status("request_failed", failure_type="response_error")
            _task_update(task_id, meta=_unsettled_meta())
            _task_fail(task_id, e)
            raise

    def text_to_image(
        self,
        prompt: str,
        model: str = "black-forest-labs/FLUX.1-dev",
        image_size: str = "1024x1024",
        batch_size: int = 1,
        api_format: str = "auto",
        image_quality: str = "",
        stream: bool = False,
        partial_images: int = 2,
        label: str = "",
        meta: Optional[Dict[str, Any]] = None,
        on_partial: Optional[Callable[[str, int, int], Optional[Dict[str, Any]]]] = None,
        response_meta: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        """调用文生图 API，兼容 OpenAI 与硅基流动两种请求/响应格式。

        api_format: auto（按端点判断，失败换另一种）/ openai / siliconflow
        stream: 仅 OpenAI 格式生效；网关不支持时自动回退非流式
        on_partial(data_uri, index, total): 收到流式预览帧时回调，可返回任务 meta
        label/meta 仅用于任务台账展示。
        """
        if not self.has_key():
            raise ValueError("未配置图像 API Key")

        partial_total = max(0, min(3, int(partial_images or 0)))
        detail = f"{model} · {image_size}"
        if stream and partial_total > 0:
            detail += f" · 流式 {partial_total} 帧"
        task_id = _task_start("image", label or "图像生成", detail=detail, model=model, meta=meta)
        try:
            url = f"{self.base_url}/images/generations"
            fmt = (api_format or "auto").strip().lower()
            style = self._resolve_image_style(fmt)
            styles = [style]
            if fmt not in ("openai", "siliconflow"):
                styles.append("siliconflow" if style == "openai" else "openai")

            errors: List[str] = []
            for s in styles:
                if stream and s == "openai":
                    try:
                        payload = self._image_payload(
                            s, prompt, model, image_size, batch_size,
                            image_quality=image_quality, stream=True,
                            partial_images=partial_total,
                        )
                        with _KindSlot("image", on_wait=lambda: _task_update(
                                task_id, note="生图并发已满，排队等待空闲槽位…")):
                            urls = self._post_image_stream(
                                url, payload, on_partial=on_partial,
                                task_id=task_id, partial_total=partial_total,
                                response_meta=response_meta,
                            )
                        if urls:
                            return self._finish_image_task(task_id, urls, s, streamed=True)
                    except Exception as e:
                        errors.append(f"{s} stream: {e}")

                try:
                    payload = self._image_payload(
                        s, prompt, model, image_size, batch_size,
                        image_quality=image_quality,
                    )
                    with _KindSlot("image", on_wait=lambda: _task_update(
                            task_id, note="生图并发已满，排队等待空闲槽位…")):
                        res = self._post_json(url, payload, response_meta=response_meta)
                    urls = self._extract_image_urls(res)
                    if urls:
                        return self._finish_image_task(task_id, urls, s, streamed=False)
                    errors.append(
                        f"{s}: 响应无图片字段 {json.dumps(res, ensure_ascii=False)[:200]}"
                    )
                except Exception as e:
                    errors.append(f"{s}: {e}")
            raise ValueError("生图接口调用失败 → " + " | ".join(errors))
        except Exception as e:
            _task_fail(task_id, e)
            raise

    @staticmethod
    def _finish_image_task(
        task_id: str, urls: List[str], style: str, streamed: bool
    ) -> List[str]:
        preview = "" if urls[0].startswith("data:") else urls[0][:300]
        _task_finish(
            task_id,
            note=f"已生成 {len(urls)} 张",
            meta={"count": len(urls), "preview": preview, "format": style, "stream": streamed},
        )
        return urls

    @staticmethod
    def _image_payload(
        style: str,
        prompt: str,
        model: str,
        image_size: str,
        batch_size: int,
        image_quality: str = "",
        stream: bool = False,
        partial_images: int = 0,
    ) -> Dict[str, Any]:
        if style == "openai":
            payload: Dict[str, Any] = {
                "model": model,
                "prompt": prompt,
                "size": image_size,
                "n": max(1, batch_size),
            }
            quality = str(image_quality or "").strip().lower()
            if quality and quality != "auto":
                payload["quality"] = quality
            if stream:
                payload["stream"] = True
                payload["partial_images"] = max(0, min(3, int(partial_images or 0)))
            return payload
        return {
            "model": model,
            "prompt": prompt,
            "image_size": image_size,
            "batch_size": batch_size
        }

    def _post_image_stream(
        self,
        url: str,
        payload: Dict[str, Any],
        on_partial: Optional[Callable[[str, int, int], Optional[Dict[str, Any]]]],
        task_id: str,
        partial_total: int,
        response_meta: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        """读取 OpenAI Images 的 SSE 流；网关忽略 stream 直接回 JSON 时也能兼容。"""
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
            },
        )
        stream_timeout = max(self.timeout, 600)
        try:
            resp = self._open_retrying(req, timeout=stream_timeout, task_id=task_id)
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"API HTTP {e.code}: {err_body}")
        except urllib.error.URLError as e:
            raise RuntimeError(f"API 连接失败: {e.reason}")

        with resp:
            if response_meta is not None:
                response_meta.update({
                    "provider_request_id": (resp.headers.get("x-request-id")
                                            or resp.headers.get("request-id")
                                            or resp.headers.get("x-trace-id") or ""),
                })
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/event-stream" not in ctype:
                raw = resp.read()
                try:
                    res = json.loads(raw.decode("utf-8"))
                except Exception:
                    raise ValueError(f"流式响应非 JSON/SSE：{raw[:200]}")
                urls = self._extract_image_urls(res)
                if urls:
                    if response_meta is not None:
                        response_meta["provider_request_id"] = str(
                            res.get("request_id") or res.get("requestId") or res.get("id")
                            or response_meta.get("provider_request_id") or "")
                    return urls
                raise ValueError(f"响应无图片字段 {json.dumps(res, ensure_ascii=False)[:200]}")

            partials: List[str] = []
            finals: List[str] = []
            for event in self._iter_sse_events(resp):
                if not isinstance(event, dict):
                    continue
                err = event.get("error")
                if err and not event.get("type"):
                    msg = err if isinstance(err, str) else (
                        err.get("message") if isinstance(err, dict) else json.dumps(err, ensure_ascii=False)
                    )
                    raise ValueError(f"流式生图失败: {msg}")
                data_uri = self._stream_event_image(event)
                if not data_uri:
                    continue
                typ = str(event.get("type") or "").lower()
                is_partial = (
                    "partial_image_index" in event
                    or ("partial" in typ and "succeeded" not in typ and "completed" not in typ)
                )
                if is_partial:
                    idx = int(event.get("partial_image_index") or event.get("image_index") or len(partials))
                    partials.append(data_uri)
                    extra: Optional[Dict[str, Any]] = None
                    if on_partial:
                        try:
                            extra = on_partial(data_uri, idx, partial_total)
                        except Exception:
                            extra = None
                    _task_update(
                        task_id,
                        note=f"流式预览 {len(partials)}/{partial_total or '?'}",
                        meta=extra or {},
                    )
                else:
                    finals.append(data_uri)

            if finals:
                return finals
            if partials:
                # 少数网关只推预览帧不推完成事件，最后一帧即最终图
                return [partials[-1]]
            raise ValueError("流式响应结束但未收到图片")

    @staticmethod
    def _iter_sse_events(lines: Any) -> Any:
        """逐行解析 SSE，data 多行拼接，[DONE] 结束。"""
        data_lines: List[str] = []
        for raw in lines:
            if isinstance(raw, bytes):
                line = raw.decode("utf-8", "replace")
            else:
                line = str(raw)
            line = line.rstrip("\r\n")
            if not line:
                if data_lines:
                    payload = "\n".join(data_lines).strip()
                    data_lines = []
                    if payload == "[DONE]":
                        return
                    try:
                        yield json.loads(payload)
                    except Exception:
                        continue
                continue
            if line.startswith(":"):
                continue
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        if data_lines:
            payload = "\n".join(data_lines).strip()
            if payload and payload != "[DONE]":
                try:
                    yield json.loads(payload)
                except Exception:
                    pass

    @staticmethod
    def _stream_event_image(event: Dict[str, Any]) -> str:
        b64 = (
            event.get("b64_json")
            or event.get("partial_image_b64")
            or event.get("image_b64")
        )
        if b64:
            return "data:image/png;base64," + str(b64)
        url = event.get("url")
        if not url:
            image = event.get("image")
            if isinstance(image, dict):
                url = image.get("url")
        return str(url) if url else ""

    def _resolve_image_style(self, api_format: str) -> str:
        fmt = (api_format or "auto").strip().lower()
        if fmt in ("openai", "siliconflow"):
            return fmt
        host = urllib.parse.urlparse(self.base_url).hostname or ""
        return "siliconflow" if "siliconflow" in host else "openai"

    @staticmethod
    def _extract_image_urls(res: Dict[str, Any]) -> List[str]:
        """统一解析 images[].url（硅基流动）与 data[].url / b64_json（OpenAI）。"""
        urls: List[str] = []
        for item in res.get("data") or []:
            if not isinstance(item, dict):
                continue
            if item.get("url"):
                urls.append(str(item["url"]))
            elif item.get("b64_json"):
                urls.append("data:image/png;base64," + str(item["b64_json"]))
        for item in res.get("images") or []:
            if isinstance(item, dict) and item.get("url"):
                urls.append(str(item["url"]))
        return urls

    def text_to_speech(
        self,
        text: str,
        model: str = "FunAudioLLM/CosyVoice2-0.5B",
        voice: str = "alex",
        label: str = "",
        meta: Optional[Dict[str, Any]] = None,
        response_meta: Optional[Dict[str, Any]] = None,
    ) -> bytes:
        """调用 CosyVoice 生成音频原始二进制字节 (MP3/WAV)。"""
        if not self.has_key():
            raise ValueError("未配置硅基流动 API Key")

        voice = resolve_voice(model, voice)
        task_id = _task_start("audio", label or "语音合成", detail=f"{model} · voice={voice}", model=model, meta=meta)
        url = f"{self.base_url}/audio/speech"
        payload = {
            "model": model,
            "input": text,
            "voice": voice
        }
        try:
            with _KindSlot("audio", on_wait=lambda: _task_update(
                    task_id, note="配音并发已满，排队等待空闲槽位…")):
                audio = self._post_raw(url, payload, response_meta=response_meta)
            _task_finish(task_id, note=f"合成 {len(audio) // 1024} KB · {len(text)} 字", meta={"chars": len(text)})
            return audio
        except Exception as e:
            _task_fail(task_id, e)
            raise

    def image_to_video(
        self,
        prompt: str,
        image_url: str = "",
        model: str = "THUDM/CogVideoX-5b",
        label: str = "",
        meta: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """首帧图生视频：只提交，不回传假成功。

        旧版在传输失败时返回 `{"requestId": "mock_task_preview", "status": "Submitted"}`，
        服务端据此报「任务已提交」——钱可能一分没花，也可能花了却没人知道，
        台账里还躺着一个查不到的假任务。现在提交失败就是异常，成功必须有真任务号。
        """
        if not self.has_key():
            raise ValueError("未配置硅基流动 API Key")

        task_id = _task_start("video", label or "视频生成", detail=f"{model} · 上游异步任务", model=model, meta=meta)
        url = f"{self.base_url}/video/submit"
        payload: Dict[str, Any] = {
            "model": model,
            "prompt": prompt
        }
        if image_url:
            payload["image"] = image_url
        try:
            with _KindSlot("video", on_wait=lambda: _task_update(
                    task_id, note="出片并发已满，排队等待空闲槽位…")):
                res = self._post_json(url, payload)
            request_id = str(res.get("requestId") or res.get("request_id")
                             or res.get("id") or "").strip()
            if not request_id:
                raise ValueError("上游没有返回任务号，无法跟踪这次出片：%s" % str(res)[:200])
            _task_finish(
                task_id,
                status="submitted",
                note=f"上游任务已提交 · {request_id}",
                meta={"request_id": request_id, "upstream": str(res.get("status", ""))},
            )
            return dict(res, request_id=request_id, tracker_task=task_id)
        except Exception as e:
            _task_fail(task_id, e)
            raise

    def query_video_task(self, request_id: str) -> Dict[str, Any]:
        """查上游出片任务。各家状态词大小写不一，统一小写后按子串判。"""
        if not self.has_key():
            raise ValueError("未配置硅基流动 API Key")
        res = self._get_json(f"{self.base_url}/video/{request_id}/status")
        raw_status = str(res.get("status") or "").strip().lower()
        video_url = str(res.get("video_url") or res.get("videoUrl") or "").strip()
        if any(k in raw_status for k in ("fail", "error")):
            state = "failed"
        elif any(k in raw_status for k in ("succeed", "resulted", "completed", "success")):
            state = "succeeded" if video_url else "failed"
        else:
            state = "running"
        return {"request_id": request_id, "state": state, "status": raw_status,
                "video_url": video_url,
                "reason": str(res.get("reason") or res.get("error") or "").strip(),
                "raw": res}

    def _open_retrying(self, req: Any, *, timeout: float, cancel_token: Any = None,
                       on_retry: Optional[Callable[[int, float, BaseException], None]] = None,
                       task_id: str = "",
                       attempt_budget: Optional[_AttemptBudget] = None) -> Any:
        """urlopen + 瞬态错误退避重试；非瞬态错误原样抛出。

        刻意**不读** HTTPError 的响应体：严格 schema 降级判定、外层错误文案
        都要靠原始响应体，重试层读掉就丢了诊断信息。每次重试先通知
        on_retry(attempt, delay, exc)（上层清流式缓冲 / 发状态事件），再写
        台账 note，最后退避睡眠（切片检查取消）。重试成功返回与 urlopen
        相同的响应对象；取消令牌照常 attach，语义与直连完全一致。
        ``attempt_budget`` 传入时每个供应商请求（含首次）先扣预算：余额耗尽
        就不再重试，原样抛出最后一次的瞬态错误。
        """
        attempts = http_retry_attempts()
        attempt = 0
        if attempt_budget is not None:
            # 首次请求也计入总预算（预算下限 ≥1，此处必成功）。
            attempt_budget.request()
        while True:
            try:
                if cancel_token is not None:
                    cancel_token.raise_if_cancelled()
                resp = urllib.request.urlopen(req, timeout=timeout)
                if cancel_token is not None:
                    cancel_token.attach_response(resp)
                return resp
            except Exception as exc:
                if not _is_transient_send_error(exc) or attempt >= attempts:
                    raise
                if attempt_budget is not None and not attempt_budget.request():
                    # 总尝试预算耗尽：收口，不许再对（可能正限流的）网关施压。
                    raise
                headers = getattr(exc, "headers", None)
                delay = _retry_delay(attempt + 1, headers)
                attempt += 1
                if on_retry is not None:
                    try:
                        on_retry(attempt, delay, exc)
                    except Exception:
                        pass
                if task_id:
                    _task_update(
                        task_id,
                        note="网关瞬断/限流（%s），%.0f 秒后第 %d 次重试"
                             % (getattr(exc, "code", None) or "连接中断", delay, attempt))
                _sleep_backoff(delay, cancel_token)

    def _post_json(self, url: str, payload: Dict[str, Any],
                   response_meta: Optional[Dict[str, Any]] = None,
                   cancel_token: Any = None,
                   on_retry: Optional[Callable[[int, float, BaseException], None]] = None,
                   task_id: str = "",
                   attempt_budget: Optional[_AttemptBudget] = None) -> Dict[str, Any]:
        raw_bytes = self._post_raw(url, payload, response_meta=response_meta,
                                   cancel_token=cancel_token, on_retry=on_retry,
                                   task_id=task_id, attempt_budget=attempt_budget)
        try:
            result = json.loads(raw_bytes.decode("utf-8"))
            if response_meta is not None:
                response_meta["provider_request_id"] = str(
                    result.get("request_id") or result.get("requestId") or result.get("id")
                    or response_meta.get("provider_request_id") or "")
            return result
        except Exception as e:
            raise ValueError(f"响应非合法 JSON: {e}\n{raw_bytes[:200]}")

    def _post_raw(self, url: str, payload: Dict[str, Any],
                  response_meta: Optional[Dict[str, Any]] = None,
                  cancel_token: Any = None,
                  on_retry: Optional[Callable[[int, float, BaseException], None]] = None,
                  task_id: str = "",
                  attempt_budget: Optional[_AttemptBudget] = None) -> bytes:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"
            }
        )
        try:
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            resp = self._open_retrying(req, timeout=self.timeout, cancel_token=cancel_token,
                                       on_retry=on_retry, task_id=task_id,
                                       attempt_budget=attempt_budget)
            try:
                if response_meta is not None:
                    response_meta["provider_request_id"] = str(
                        resp.headers.get("x-request-id")
                        or resp.headers.get("request-id")
                        or resp.headers.get("x-trace-id") or "")
                raw = resp.read()
                if cancel_token is not None:
                    cancel_token.raise_if_cancelled()
                return raw
            finally:
                if cancel_token is not None:
                    cancel_token.detach_response(resp)
                try:
                    resp.close()
                except Exception:
                    pass
        except urllib.error.HTTPError as e:
            if cancel_token is not None and cancel_token.is_cancelled():
                raise _cancellation.LLMCancelled(cancel_token.reason or "大模型请求已取消") from e
            err_body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"API HTTP {e.code}: {err_body}")
        except urllib.error.URLError as e:
            if cancel_token is not None and cancel_token.is_cancelled():
                raise _cancellation.LLMCancelled(cancel_token.reason or "大模型请求已取消") from e
            raise RuntimeError(f"API 连接失败: {e.reason}")
        except Exception as e:
            if cancel_token is not None and cancel_token.is_cancelled():
                raise _cancellation.LLMCancelled(cancel_token.reason or "大模型请求已取消") from e
            raise

    def _get_json(self, url: str) -> Dict[str, Any]:
        """异步任务查询走 GET：同一个密钥、同一套错误口径，别让查状态比提交更难失败。"""
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self.api_key}"})
        try:
            with self._open_retrying(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"API HTTP {e.code}: {err_body}")
        except urllib.error.URLError as e:
            raise RuntimeError(f"API 连接失败: {e.reason}")
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception as e:
            raise ValueError(f"响应非合法 JSON: {e}\n{raw[:200]}")


def self_test() -> int:
    # 1. 测试 json 自愈
    test_cases = [
        ('{"a": 1, "b": "ok"}', {"a": 1, "b": "ok"}),
        ('```json\n{"line": "测试", "structure": ["1", "2"]}\n```', {"line": "测试", "structure": ["1", "2"]}),
        ('好的，这是大纲：\n{"line": "测试", "extra": 123, }', {"line": "测试", "extra": 123}),
        ('{"unclosed": [1, 2, 3', {"unclosed": [1, 2, 3]}),
        # 结构引号被写成中文全角引号（2026-11-10 分集真实失败）：必须能归一化救回来
        ('{\n  “state_changes”: [\n    {\n      “ordinal”: 1,\n'
         '      “change”: “叶飞变成‘疯子’，自己也重伤将死。”\n    }\n  ]\n}',
         {"state_changes": [{"ordinal": 1,
                             "change": "叶飞变成‘疯子’，自己也重伤将死。"}]}),
    ]
    for raw, expected in test_cases:
        res = clean_and_repair_json(raw)
        for k, v in expected.items():
            assert res.get(k) == v, f"自愈失败: {raw} -> {res}"

    # 2. 测试 Client 实例化
    client = SiliconFlowClient(api_key="sk-test-key")
    assert client.has_key() is True

    # 2b. 接口地址归一：粘完整端点（星火 v2）不能拼出重复的 /chat/completions
    assert normalize_api_base(
        "https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions"
    ) == "https://maas-api.cn-huabei-1.xf-yun.com/v2", "端点归一失败"
    assert normalize_api_base(
        "https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions/"
    ) == "https://maas-api.cn-huabei-1.xf-yun.com/v2", "端点归一（带斜杠）失败"
    assert normalize_api_base(
        "https://api.siliconflow.cn/v1"
    ) == "https://api.siliconflow.cn/v1", "根地址不该被改动"
    assert normalize_api_base("") == "", "空地址归一失败"
    spark = SiliconFlowClient(api_key="sk-test-key",
                              base_url="https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions")
    assert spark.base_url + "/chat/completions" == \
        "https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions", spark.base_url

    # 2c. 自定义端点自适应：认不出就不发参数（不阻断），需要时用 wire 强制风格。
    spark_url = "https://maas-api.cn-huabei-1.xf-yun.com/v2"
    assert supports_thinking_switch(spark_url) is True, "星火端点应识别为支持 thinking 开关"
    assert supports_thinking_switch("https://api.siliconflow.cn/v1") is False, "硅基流动不该带 thinking"
    assert SiliconFlowClient.reasoning_payload("spark-x2.6", "deep", spark_url) == \
        {}, "未指定 wire 时自适应，不发参数"
    assert SiliconFlowClient.reasoning_payload("spark-x2.6", "standard", spark_url, "thinking") == \
        {"thinking": {"type": "disabled"}}, "强制 thinking 时标准档必须关闭深度思考"
    assert SiliconFlowClient.reasoning_payload("spark-x2.6", "deep", spark_url, "thinking") == \
        {"thinking": {"type": "enabled"}}, "强制 thinking 时深度档开启思考"

    # 2d. 瞬态重试 / 并发闸门 / 后备链（纯函数部分；网络路径由 tests 覆盖）
    assert http_retry_attempts() == HTTP_RETRY_DEFAULT
    assert _retry_delay(1, {"Retry-After": "7"}) == 7.0, "Retry-After 必须优先"
    assert _retry_delay(1, {}) == HTTP_RETRY_BASE_DELAY
    assert _retry_delay(3, {}) == 4.0, "指数退避 1→2→4"
    assert _is_transient_send_error(urllib.error.HTTPError(
        "u", 429, "too many", {"Retry-After": "5"}, None)) is True
    assert _is_transient_send_error(urllib.error.HTTPError(
        "u", 401, "bad key", None, None)) is False
    assert _is_transient_send_error(urllib.error.URLError("conn refused")) is True
    assert _is_transient_send_error(ValueError("x")) is False
    assert fatal_for_fallback(RuntimeError("API HTTP 402: 余额不足")) is True
    assert fatal_for_fallback(RuntimeError("API HTTP 500: boom")) is False
    assert fatal_for_fallback(ValueError("未配置硅基流动 API Key，请在工作台设置中填入")) is True
    assert fatal_for_fallback(InterruptedError("大模型请求已取消")) is True
    assert model_candidates("m1", []) == ["m1"]
    assert model_candidates("m1", ["m2", "m1", "", None, "m2"]) == ["m1", "m2"]
    assert kind_concurrency("llm") == DEFAULT_KIND_CONCURRENCY["llm"]

    # 3. 测试生图格式判定与请求体
    oa = SiliconFlowClient(api_key="sk-test-key", base_url="https://a6api.vip/v1")
    assert oa._resolve_image_style("auto") == "openai"
    sf = SiliconFlowClient(api_key="sk-test-key", base_url="https://api.siliconflow.cn/v1")
    assert sf._resolve_image_style("auto") == "siliconflow"
    assert sf._resolve_image_style("openai") == "openai"
    oa_payload = SiliconFlowClient._image_payload("openai", "p", "m", "1024x1024", 1)
    assert oa_payload == {"model": "m", "prompt": "p", "size": "1024x1024", "n": 1}
    sf_payload = SiliconFlowClient._image_payload("siliconflow", "p", "m", "1024x1024", 1)
    assert sf_payload == {"model": "m", "prompt": "p", "image_size": "1024x1024", "batch_size": 1}

    stream_payload = SiliconFlowClient._image_payload(
        "openai", "p", "m", "4096x4096", 1,
        image_quality="high", stream=True, partial_images=2,
    )
    assert stream_payload.get("quality") == "high", stream_payload
    assert stream_payload.get("stream") is True, stream_payload
    assert stream_payload.get("partial_images") == 2, stream_payload
    auto_payload = SiliconFlowClient._image_payload(
        "openai", "p", "m", "4096x4096", 1, image_quality="auto"
    )
    assert "quality" not in auto_payload and "stream" not in auto_payload, auto_payload

    # 3b. SSE 流式事件解析与预览帧提取
    sse_lines = [
        b"event: image_generation.partial_image\n",
        b'data: {"type":"image_generation.partial_image","partial_image_index":0,"b64_json":"QUJD"}\n',
        b"\n",
        b'data: {"type":"image_generation.completed","b64_json":"REVG"}\n',
        b"\n",
        b"data: [DONE]\n",
        b"\n",
    ]
    events = list(SiliconFlowClient._iter_sse_events(sse_lines))
    assert len(events) == 2, events
    assert SiliconFlowClient._stream_event_image(events[0]) == "data:image/png;base64,QUJD"
    assert SiliconFlowClient._stream_event_image(events[1]) == "data:image/png;base64,REVG"

    # 3c. 流式成功 / 网关拒绝流式时回退非流式
    stream_probe = SiliconFlowClient(api_key="sk-test-key", base_url="https://a6api.vip/v1")
    seen_partials = []

    def _fake_stream(url, payload, on_partial, task_id, partial_total, **kwargs):
        assert payload.get("stream") is True and payload.get("partial_images") == 2
        # 生图路径会把 cost 归集用的 response_meta 透传下来（既有机制）；
        # 自检桩只需兼容，不能因此断言失败。
        assert "response_meta" in kwargs, kwargs
        on_partial("data:image/png;base64,QUJD", 0, partial_total)
        return ["data:image/png;base64,REVG"]

    stream_probe._post_image_stream = _fake_stream
    out = stream_probe.text_to_image(
        "p", model="m", image_size="4096x4096", image_quality="high",
        stream=True, partial_images=2, api_format="openai",
        on_partial=lambda uri, idx, total: seen_partials.append((uri, idx, total)),
    )
    assert out == ["data:image/png;base64,REVG"], out
    assert seen_partials == [("data:image/png;base64,QUJD", 0, 2)], seen_partials

    fallback_probe = SiliconFlowClient(api_key="sk-test-key", base_url="https://a6api.vip/v1")

    def _reject_stream(*args, **kwargs):
        raise RuntimeError("stream unsupported")

    fallback_seen: Dict[str, Any] = {}

    def _fallback_json(url, payload, **kwargs):
        fallback_seen.update(payload)
        return {"data": [{"url": "https://x/z.png"}]}

    fallback_probe._post_image_stream = _reject_stream
    fallback_probe._post_json = _fallback_json
    out = fallback_probe.text_to_image(
        "p", model="m", image_size="4096x4096", image_quality="high",
        stream=True, partial_images=2, api_format="openai",
    )
    assert out == ["https://x/z.png"], out
    assert fallback_seen.get("quality") == "high" and "stream" not in fallback_seen, fallback_seen

    # 4. 测试两种响应格式解析
    assert SiliconFlowClient._extract_image_urls(
        {"data": [{"url": "https://x/1.png"}]}
    ) == ["https://x/1.png"]
    assert SiliconFlowClient._extract_image_urls(
        {"images": [{"url": "https://x/2.png"}]}
    ) == ["https://x/2.png"]
    b64_urls = SiliconFlowClient._extract_image_urls({"data": [{"b64_json": "QUJD"}]})
    assert b64_urls == ["data:image/png;base64,QUJD"]

    # 5. 任务台账埋点（成功 / 失败都应有记录）
    if _tracker is not None:
        _tracker.reset()
        probe = SiliconFlowClient(api_key="sk-test-key", base_url="https://a6api.vip/v1")
        probe._post_json = lambda url, payload, **kwargs: {
            "choices": [{"message": {"content": "OK:READY"}}],
            "usage": {"total_tokens": 7},
        }
        probe.chat_completion(
            [{"role": "user", "content": "hi"}],
            model=os.environ.get("SILICONFLOW_TEST_MODEL", "test-model").strip(),
            label="自测-大模型",
        )
        probe._post_json = lambda url, payload, **kwargs: {"data": [{"url": "https://x/y.png"}]}
        probe.text_to_image("p", label="自测-CHR-001 出图", meta={"code": "CHR-001"})

        def _boom(url, payload, **kwargs):
            raise RuntimeError("API HTTP 400: bad")

        probe._post_json = _boom
        try:
            probe.text_to_image("p", label="自测-失败出图")
            raise AssertionError("失败出图应抛异常")
        except ValueError:
            pass

        snap = _tracker.list_tasks()
        titles = {t["title"]: t for t in snap["tasks"]}
        assert titles["自测-大模型"]["status"] == "done", snap
        assert titles["自测-大模型"]["meta"].get("tokens") == 7
        assert titles["自测-CHR-001 出图"]["status"] == "done"
        assert titles["自测-CHR-001 出图"]["meta"].get("code") == "CHR-001"
        assert titles["自测-失败出图"]["status"] == "error"
        _tracker.reset()

    print("✓ siliconflow_client.py 自检通过")
    return 0


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        sys.exit(self_test())
    print("SiliconFlowClient 模块就绪")
