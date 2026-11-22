#!/usr/bin/env python3
# no-self-test：库文件，判据由 tests/test_episode_plan_jobs.py 覆盖
"""Persistent checkpoints and replayable events for semantic episode planning."""

from __future__ import annotations

import errno
import glob
import json
import os
import tempfile
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, TypeVar

import run_archive

# 清单字段与校验共用同一份定义（episode_plan.STATE_CHANGE_FIELDS）：schema 里再手写
# 一份「ordinal/change/evidence/hook」，改一处另一处就会漂。
import episode_plan
import script_pipeline


_LOCK = threading.RLock()
TERMINAL = {"completed", "failed", "cancelled"}
QUIESCENT = TERMINAL | {"interrupted"}
ACTIVE = {"queued", "running", "cancel_requested"}

_T = TypeVar("_T")

# Windows 上 job 状态文件是「写临时文件 → os.replace → 立刻读取」的高频路径。
# 防病毒/索引服务会在 replace 后的极短窗口内独占新文件，紧随其后的 open 可能
# 直接被拒（WinError 5/32/33）。这是瞬时文件系统错误，不是业务状态不一致：
# 只要对这几类错误在同一把锁内有限次重试，读写就重新变成确定性操作。
# 注意：这里只重试「瞬时」错误码，真正的缺文件/损坏仍然原样抛出。
_TRANSIENT_WINERRORS = frozenset((5, 32, 33))       # ACCESS_DENIED / SHARING_VIOLATION / LOCK_VIOLATION
_TRANSIENT_ERRNOS = frozenset((errno.EACCES, errno.EPERM, errno.EBUSY))
_FILE_RETRY_ATTEMPTS = 10
_FILE_RETRY_BASE_DELAY = 0.004
_FILE_RETRY_MAX_DELAY = 0.05


def _is_transient_file_error(error: BaseException) -> bool:
    if not isinstance(error, OSError):
        return False
    if getattr(error, "winerror", None) in _TRANSIENT_WINERRORS:
        return True
    return error.errno in _TRANSIENT_ERRNOS


def _retry_file_op(op: Callable[[], _T]) -> _T:
    """执行一次文件操作；瞬时占用错误有限次退避重试，其余错误原样抛出。"""
    delay = _FILE_RETRY_BASE_DELAY
    for attempt in range(_FILE_RETRY_ATTEMPTS):
        try:
            return op()
        except OSError as error:
            if not _is_transient_file_error(error) or attempt + 1 >= _FILE_RETRY_ATTEMPTS:
                raise
            time.sleep(delay)
            delay = min(_FILE_RETRY_MAX_DELAY, delay * 2)
    raise AssertionError("unreachable")  # pragma: no cover

# 思考事件的节流参数：对齐主流 AI 聊天页面（ChatGPT/Claude 网页版）的流式做法——
# 服务端每收到一小段就切成小条立刻落盘下发，前端「到哪渲染到哪」，永远不攒大块。
#
# 交付节奏＝ 60 字 / 0.15 秒，约合 400 字/秒；即使模型某个瞬间一口气吐出几千字
# （思考后期速度很快时很常见），也会被切成 ≤120 字的小条逐条落盘，
# 界面上不会再「憋一会儿整块蹦出」。这里只调交付粒度，不改语义：
# 交付给 sink 的始终是增量片段（非累计全文），超出单条上限的内容切成下一条，不丢字。
THINKING_MIN_CHARS = 60       # 累积到这么多字就落一条
THINKING_MIN_INTERVAL = 0.15  # 或者距上次落盘超过这么多秒就落一条
THINKING_MAX_CHARS = 120      # 单条事件最多这么多字：超出部分留给下一条，绝不丢弃
# 单次任务最多这么多条 thinking 事件。
#
# 600 条 × 120 字 ≈ 7.2 万字：deepseek-ai/DeepSeek-R1 在 reasoning_profile=deep
# 下实测会撞满这个上限（一次分集规划吐出 600 条思考后仍继续推理），撞满后只剩
# 一条 thinking_truncated，随后整个观测通道彻底静默——前端永远停在「大模型已响应，
# 正在输出…」，看门狗 90 秒只能标黄、20 分钟才真正停止。
# 1500 条 × 120 字 ≈ 18 万字，远高于单集结构化规划所需；事件文件约 300KB，可接受。
THINKING_MAX_EVENTS = 1500

# 到达上限后不再落思考正文，但每这么多秒补一条 thinking_omitted 心跳：
# 让前端确认「模型仍在生成」，同时经 append_event 刷新 job 的 updated_at，
# 避免看门狗把还在推理的任务标成「可能卡住」。
THINKING_HEARTBEAT_INTERVAL = 15.0


# ─────────────────────────── 分集规划的结构化输出契约 ───────────────────────────
# **两段式**（架构硬教训，projects/6 现场）：
#   段 1（模型·语义）：只交 `boundaries` 审查表——候选断点 + 七问 + 三层理由 +
#        accept/reject；accept 条另带本集契约字段。**不再交 episodes / 集数**。
#   段 2（代码·执行）：`episode_plan.build_plan_from_boundaries` 按 accept 断点
#        机械切 source_spans、算集数、保证覆盖——代码不会算错。
# 过去把「判断哪些点能当集尾」和「按这些点切集并写每集内容」交给同一次模型输出，
# 它做不到自洽：判了 3 个可接受断点却切成 2 集，候选还只从第 87 行才扫起。
#
# schema 约定：
# 1. 顶层只有 boundaries（必填、minItems=1）：模型交不出审查表就拿不到合法 JSON；
# 2. 每条的七问 + 三层理由 + decision 全必填；reject_reason 允许 null；
# 3. accept 条的本集契约字段写成 ["string","null"] 并进 required（strict 模式要求
#    required 覆盖全部属性）：accept 条填内容，reject 条给 null——「accept 缺字段」
#    由 validate_plan / boundary_report 点名判错，schema 只保证字段位置存在；
# 4. 只用 type/items/properties/required/additionalProperties/minItems/enum 这些
#    常见关键字；个别网关不认识 minItems 会退化成 json_object，此时「缺审查表」
#    仍会被 validate_plan 判错（不能因为降级就放行）；
# 5. source_spans / episode_id / estimated_seconds 不再是模型输出——它们由段 2 生成。
EPISODE_PLAN_STAGE = "episode_plan"

# 与 episode_plan._CONTRACT_KEYS 保持一致（validate_plan 逐项校验非空）。
EPISODE_PLAN_CONTRACT_FIELDS = episode_plan.BOUNDARY_CONTRACT_FIELDS

# 与 episode_plan.STATE_CHANGE_FIELDS 同一份定义：schema 再手写一份四字段，
# 改一处另一处必漂。旧 state_changes 已不在新输出 schema 里，但读取侧仍兼容，
# 常量保留给兼容路径与既有测试引用。
EPISODE_PLAN_STATE_CHANGE_FIELDS = episode_plan.STATE_CHANGE_FIELDS
# 候选断点字段同样只从 episode_plan 取（七问 + 三层理由 + accept/reject）。
EPISODE_PLAN_BOUNDARY_FIELDS = episode_plan.BOUNDARY_FIELDS


def _boundary_item_schema(mode: str = episode_plan.PLAN_MODE_ADAPTED) -> Dict[str, Any]:
    """一条候选断点的结构：七问 + 三层理由 + 决定 + 本集契约字段。

    ``decision`` 用 ``enum`` 锁死 accept/reject；``reject_reason`` 与 accept 专属的
    契约字段都写成 ``["string", "null"]``：strict 模式要求 required 覆盖全部属性，
    而 reject 条没有这些内容——给 null 让模型不必编内容，也保住结构合法性。
    缺字段的判据在 ``boundary_report``（accept 条给 null 等于没交）。

    faithful（忠实转写）变体：戏剧契约字段 / major_beats / 七问 / v3 状态台阶
    整体不进 properties（OpenAI strict 模式要求 required 覆盖全部属性，与其把
    它们留在 required 里逼模型编内容，不如直接不收——additionalProperties=False
    会拒绝模型多余输出）。只保留 title（认集锚点）与三层理由 + 可切分坐标。
    """
    properties: Dict[str, Any] = {
        "ordinal": {"type": "integer"},
        "chapter": {"type": "integer"},
        "at_line": {"type": "integer"},
        "story_reason": {"type": "string"},
        "audience_reason": {"type": "string"},
        "continuity_reason": {"type": "string"},
        "decision": {"type": "string", "enum": list(episode_plan.BOUNDARY_DECISIONS)},
        "reject_reason": {"type": ["string", "null"]},
    }
    if mode == episode_plan.PLAN_MODE_FAITHFUL:
        properties["title"] = {"type": ["string", "null"]}
        return {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        }
    # accept 条的本集契约（从七问结果直接落成）；reject 条给 null / 空数组。
    properties["major_beats"] = {"type": "array", "items": {"type": "string"}}
    for index in range(1, 8):
        properties["q%d" % index] = {"type": "string"}
    for field in episode_plan.BOUNDARY_CONTRACT_FIELDS:
        properties[field] = {"type": ["string", "null"]}
    # v3 断点判据字段：名单只从 episode_plan.BOUNDARY_V3_FIELDS 取，不手写第二份。
    # state_rank 用 enum 锁死 R1/R2/R0（另给 null，让 reject 条不必编内容）；
    # 其余写成 ["string", "null"]，与上面的契约字段同口径。
    for field in episode_plan.BOUNDARY_V3_FIELDS:
        if field == "state_rank":
            properties[field] = {
                "type": ["string", "null"],
                "enum": list(episode_plan.STATE_RANKS)
                + [episode_plan.STATE_RANK_NONE, None],
            }
        else:
            properties[field] = {"type": ["string", "null"]}
    # 六阶段分集卡契约（S-SCRIPT-PIPELINE@1）：字段清单与默认值只从
    # script_pipeline 取，schema 不手写第二份。reject 条给空数组 / null，
    # strict 模式的 required 仍覆盖全部属性，不会逼模型为 reject 编内容。
    for field in script_pipeline.STAGED_LIST_FIELDS:
        properties[field] = {"type": "array", "items": {"type": "string"}}
    for field in script_pipeline.STAGED_TEXT_FIELDS:
        properties[field] = {"type": ["string", "null"]}
    return {
        "type": "object",
        "properties": properties,
        # strict 模式要求 required 覆盖全部属性，所以直接跟着 properties 走。
        "required": list(properties),
        "additionalProperties": False,
    }


def _boundary_list_schema(min_items: int = 1,
                          mode: str = episode_plan.PLAN_MODE_ADAPTED) -> Dict[str, Any]:
    """候选断点清单的数组外壳：``minItems: 1``——空清单等于没审查过全篇。

    ``maxItems`` 刻意不写死：原文可能有很多个候选断点，卡上限会逼模型把两处
    合并成一条，反而破坏「逐条七问」的判据。
    """
    return {
        "type": "array",
        "items": _boundary_item_schema(mode),
        "minItems": int(min_items),
    }


def episode_plan_schema(mode: str = episode_plan.PLAN_MODE_ADAPTED) -> Dict[str, Any]:
    """按规划模式返回分集结构化输出 schema（adapted=默认强结构；faithful=只转形态）。"""
    return {
        "type": "object",
        "properties": {
            "boundaries": _boundary_list_schema(mode=mode),
        },
        # 只认审查表：episodes / 集数由代码切分产生，模型给了也不采信（schema 直接不收，
        # 避免它把两件事混在一次输出里又自相矛盾）。
        "required": ["boundaries"],
        "additionalProperties": False,
    }


EPISODE_PLAN_SCHEMA: Dict[str, Any] = episode_plan_schema(episode_plan.PLAN_MODE_ADAPTED)
EPISODE_PLAN_SCHEMA_FAITHFUL: Dict[str, Any] = episode_plan_schema(
    episode_plan.PLAN_MODE_FAITHFUL)
# faithful 模式的独立 stage 名：客户端按 meta["stage"] 取登记表，
# 两种模式各登记一份，共用调用点不用改请求代码。
EPISODE_PLAN_STAGE_FAITHFUL = "%s_faithful" % EPISODE_PLAN_STAGE


def register_episode_plan_schema() -> bool:
    """把分集 schema 交给 siliconflow_client 的按阶段登记表。

    studio_server 在共用调用点上请求分集时只带 meta["stage"]="episode_plan"，
    因此这里按阶段登记；客户端在调用方没显式传 json_schema 时取用它。
    返回是否登记成功（客户端不可用时为 False，分集退回 json_object）。
    """
    try:
        import siliconflow_client
    except Exception:  # 单独运行本模块时静默降级
        return False
    register = getattr(siliconflow_client, "register_stage_schema", None)
    if not callable(register):
        return False
    try:
        register(EPISODE_PLAN_STAGE, EPISODE_PLAN_SCHEMA, "episode_plan")
        register(EPISODE_PLAN_STAGE_FAITHFUL, EPISODE_PLAN_SCHEMA_FAITHFUL,
                 "episode_plan_faithful")
    except Exception:
        return False
    return True


register_episode_plan_schema()


class ActivePlanningJobError(ValueError):
    """A project already has a different live planning request."""


def _job_dir(project: str, job_id: str) -> str:
    if not job_id or any(ch not in "0123456789abcdef-" for ch in str(job_id).lower()):
        raise ValueError("规划任务 ID 无效")
    return os.path.join(os.path.abspath(project), ".studio", "episode-plan-jobs", job_id)


def _read_text(path: str) -> str:
    """读取文本文件；对 Windows 瞬时占用错误重试（见 _retry_file_op）。"""
    def op() -> str:
        with open(path, "r", encoding="utf-8") as stream:
            return stream.read()

    return _retry_file_op(op)


def _read_state(project: str, job_id: str) -> Dict[str, Any]:
    path = os.path.join(_job_dir(project, job_id), "state.json")
    try:
        raw = _read_text(path)
    except FileNotFoundError:
        raise FileNotFoundError("找不到规划任务 " + job_id) from None
    state = json.loads(raw)
    if not isinstance(state, dict) or state.get("job_id") != job_id:
        raise ValueError("规划任务状态文件无效")
    return state


def _write_json(path: str, payload: Dict[str, Any]) -> None:
    """原子写入 JSON；替换阶段遇到瞬时占用错误时整体重试。

    临时文件名用 mkstemp 生成唯一名：固定 ``xxx.tmp`` 在重试或并发写入时
    会互相覆盖，反而制造新的塞车。序列化只做一次，重试只重复文件操作。
    """
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    def op() -> None:
        directory = os.path.dirname(path)
        os.makedirs(directory, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".state-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        except BaseException:
            try:
                os.unlink(temp)
            except OSError:
                pass
            raise

    _retry_file_op(op)


def _append_line(path: str, line: str) -> None:
    """追加一行；只对「打开文件」这一步做重试，避免重试造成重复写入。"""
    def op():
        os.makedirs(os.path.dirname(path), exist_ok=True)
        return open(path, "a", encoding="utf-8", newline="\n")

    stream = _retry_file_op(op)
    try:
        stream.write(line)
        stream.flush()
        os.fsync(stream.fileno())
    finally:
        stream.close()


def _write_state(project: str, state: Dict[str, Any]) -> None:
    state["updated_at"] = time.time()
    _write_json(os.path.join(_job_dir(project, state["job_id"]), "state.json"), state)


def append_event(project: str, job_id: str, event: str,
                 payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    with _LOCK:
        state = _read_state(project, job_id)
        sequence = int(state.get("event_sequence") or 0) + 1
        record = {
            "sequence": sequence,
            "job_id": job_id,
            "event": str(event),
            "at": time.time(),
            **dict(payload or {}),
        }
        path = os.path.join(_job_dir(project, job_id), "events.jsonl")
        _append_line(path, json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        state["event_sequence"] = sequence
        state["last_event"] = event
        _write_state(project, state)
        return record


class ReasoningBuffer:
    """把模型思考增量攒成低频文本块，交给 sink 落盘或推流。

    节流规则（防止事件文件被 token 级增量淹没）：
    1. 缓冲累积到 min_chars 字，或距上次落盘超过 min_interval 秒，才交付一条；
    2. 单条最多 max_chars 字，超出直接截断；
    3. 全程最多 max_events 条，超出后丢弃剩余思考，并只补一次 on_truncated 提示；
    4. 截断之后仍持续收到思考增量时，每 heartbeat_interval 秒回调一次 on_heartbeat，
       报告累计被丢弃的字数——这是「模型还在生成」的唯一可见信号，不能让前端静默；
    5. flush() 把余下缓冲立刻交付（请求结束/失败时调用）。
    """

    def __init__(self, sink: Any, *, on_truncated: Any = None,
                 on_heartbeat: Any = None,
                 min_chars: int = THINKING_MIN_CHARS,
                 min_interval: float = THINKING_MIN_INTERVAL,
                 max_chars: int = THINKING_MAX_CHARS,
                 max_events: int = THINKING_MAX_EVENTS,
                 heartbeat_interval: float = THINKING_HEARTBEAT_INTERVAL,
                 clock: Any = None) -> None:
        self._sink = sink
        self._on_truncated = on_truncated
        self._on_heartbeat = on_heartbeat
        self._min_chars = max(1, int(min_chars))
        self._min_interval = max(0.0, float(min_interval))
        self._max_chars = max(1, int(max_chars))
        self._max_events = max(0, int(max_events))
        self._heartbeat_interval = max(0.0, float(heartbeat_interval))
        self._clock = clock or time.monotonic
        self._buffer = ""
        self._emitted = 0
        self._truncated = False
        self._omitted_chars = 0      # 截断后被丢弃的思考字符总数（单调递增）
        self._heartbeats = 0         # 已发出的心跳次数
        self._heartbeat_stopped = False
        self._last_emit_at = self._clock()
        self._last_heartbeat_at = self._last_emit_at

    @property
    def emitted(self) -> int:
        """已经交付的文本块数量。"""
        return self._emitted

    @property
    def truncated(self) -> bool:
        return self._truncated

    @property
    def omitted_chars(self) -> int:
        """到达事件上限后累计丢弃的思考字符数。"""
        return self._omitted_chars

    @property
    def heartbeats(self) -> int:
        """已经发出的截断后心跳次数。"""
        return self._heartbeats

    def feed(self, text: Any) -> bool:
        """收到一段思考增量；真正交付返回 True。空片段直接忽略。"""
        fragment = str(text or "")
        if not fragment:
            return False
        if self._truncated:
            # 正文不再落盘，但仍统计丢弃量并按时间节奏发心跳。这里不能直接 return
            # False 静默：R1 deep 档撞满上限后还会继续推理很久，前端全靠心跳判断
            # 任务没死（见 THINKING_HEARTBEAT_INTERVAL 的注释）。
            self._omitted_chars += len(fragment)
            self._maybe_heartbeat()
            return False
        self._buffer += fragment
        if len(self._buffer) < self._min_chars and \
                (self._clock() - self._last_emit_at) < self._min_interval:
            return False
        return self._emit()

    def flush(self) -> bool:
        """把余下缓冲立刻交付（没有缓冲就什么也不做）。"""
        return self._emit()

    def _emit(self) -> bool:
        """把缓冲切成 ≤max_chars 的小条逐条交付，直到清空或到达事件上限。

        旧实现「取前 max_chars 然后清空缓冲」会把超出上限的尾部整段丢掉——
        模型一口气吐几千字时思考内容会被静默截断。现在改为循环切条：
        每条最多 max_chars 字，剩余留在缓冲里等下一次 feed/flush 接着发，
        任何时刻都不丢字；到达 max_events 上限才统一截断并回调提示。
        """
        delivered = False
        while self._buffer:
            if self._emitted >= self._max_events:
                self._mark_truncated()
                break
            text = self._buffer[:self._max_chars]
            self._buffer = self._buffer[self._max_chars:]
            self._emitted += 1
            self._last_emit_at = self._clock()
            try:
                self._sink(text)
            except Exception:
                # 观测通道失败不能影响生成主流程。
                pass
            delivered = True
        return delivered

    def _mark_truncated(self) -> None:
        # 缓冲里剩下的正文同样是被丢弃的内容，必须计入 omitted_chars，
        # 否则心跳报告的「已省略字数」会少一段。
        self._omitted_chars += len(self._buffer)
        self._buffer = ""
        if self._truncated:
            return
        self._truncated = True
        # 心跳节奏从截断这一刻重新起算，避免下一个 feed 立刻补一条。
        self._last_heartbeat_at = self._clock()
        if self._on_truncated is None:
            return
        try:
            self._on_truncated()
        except Exception:
            pass

    def _maybe_heartbeat(self) -> bool:
        """截断后按 heartbeat_interval 节流地回调一次心跳。

        - 用时间戳判断，而不是每收到一条 thinking 就发，避免事件文件继续膨胀；
        - on_heartbeat 返回 False 表示任务已结束/取消，此后永久停发（幂等）；
        - 回调本身失败只影响观测，下次间隔到了再试。
        """
        if self._on_heartbeat is None or self._heartbeat_stopped:
            return False
        now = self._clock()
        if (now - self._last_heartbeat_at) < self._heartbeat_interval:
            return False
        try:
            sent = self._on_heartbeat(self._omitted_chars, self._heartbeats + 1)
        except Exception:
            return False
        self._last_heartbeat_at = now
        if sent is False:
            # 任务已经结束或被取消：不再发心跳，也不再把这一刻算作一次心跳。
            self._heartbeat_stopped = True
            return False
        self._heartbeats += 1
        return True


class ThinkingStream:
    """分集规划任务里的思考事件流：按 ReasoningBuffer 的节流规则写 thinking 事件。

    事件条数上限属于「单次任务」，所以一个任务只建一个实例，多批次共用。
    """

    def __init__(self, project: str, job_id: str, **options: Any) -> None:
        self._project = project
        self._job_id = job_id
        self._buffer = ReasoningBuffer(self._append, on_truncated=self._append_truncated,
                                       on_heartbeat=self._append_heartbeat, **options)

    def _append(self, text: str) -> None:
        append_event(self._project, self._job_id, "thinking", {"text": text})

    def _append_truncated(self) -> None:
        append_event(self._project, self._job_id, "thinking_truncated", {
            "reason": "单次任务思考事件超过 %d 条，后续思考内容已丢弃" % THINKING_MAX_EVENTS,
            "limit": THINKING_MAX_EVENTS,
        })

    def _append_heartbeat(self, omitted_chars: int, heartbeats: int) -> bool:
        """截断后的心跳事件：只说明「模型仍在生成」，不落思考正文。

        返回 False 表示任务已结束/取消；ReasoningBuffer 据此永久停发（幂等）。
        append_event 会走 _write_state，顺带刷新 job 的 updated_at——看门狗按它
        判断任务是否还活着，所以心跳同时也是「我还活着」的证明。
        """
        try:
            state = get_job(self._project, self._job_id)
        except Exception:
            # 读状态失败多为瞬时文件占用：本次跳过，下一个间隔再试。
            return True
        if state.get("status") in QUIESCENT or state.get("cancel_requested"):
            return False
        append_event(self._project, self._job_id, "thinking_omitted", {
            "omitted_chars": int(omitted_chars),
            "heartbeats": int(heartbeats),
            "reason": "思考内容过长，已省略显示；模型仍在生成",
        })
        return True

    def feed(self, text: Any) -> bool:
        """chat_structured_stream(on_reasoning=...) 的回调。"""
        return self._buffer.feed(text)

    def flush(self) -> bool:
        return self._buffer.flush()


def create_job(project: str, *, source_hash: str, scope: str, model: str,
               reasoning_profile: str, target_seconds: float,
               existing_plan_id: str = "", existing_revision: int = 0,
               target_episodes: Optional[int] = None,
               quota_plan: Optional[Dict[str, Any]] = None,
               mode: str = episode_plan.PLAN_MODE_ADAPTED) -> Dict[str, Any]:
    if scope not in ("all", "unplanned"):
        raise ValueError("规划范围必须是 all 或 unplanned")
    # 规划模式：adapted（默认，强戏剧契约）或 faithful（忠实转写，只转形态）。
    # 脏值回退 adapted，与 episode_plan.plan_mode 同一口径。
    mode = str(mode or "").strip().lower()
    if mode not in episode_plan.PLAN_MODES:
        mode = episode_plan.PLAN_MODE_ADAPTED
    # 集数选择门：None=智能推荐（总集数由剧情单元决定）；正整数=用户指定（prompt 层
    # **硬约束**：必须恰好输出该集数，靠 episode_plan_system_prompt 强指令，不锁 schema 条数）。
    # 校验在调用方（拆集端点）已做，这里再做一道防御，非法值不进任务状态。
    if target_episodes is not None:
        target_episodes = int(target_episodes)
        if target_episodes <= 0:
            raise ValueError("集数必须是正整数")
    # 批次集数配额是**派生量**（由原文批次字数与指定集数算出）：端点预计算一次
    # 写进 state 让 202 响应直接带出，worker 启动后再以真实批次覆盖一次。
    # 因此它不参与下面「活跃任务复用」的键比较——同参数的两次请求必须仍然复用
    # 同一个 job（配额在两次调用之间可能因原文微调而不同，但任务语义没变）。
    if quota_plan is not None and not isinstance(quota_plan, dict):
        raise ValueError("批次配额必须是对象")
    root = os.path.abspath(project)
    with _LOCK:
        base = os.path.join(root, ".studio", "episode-plan-jobs")
        os.makedirs(base, exist_ok=True)
        for state_path in glob.glob(os.path.join(base, "*", "state.json")):
            try:
                prior = json.loads(_read_text(state_path))
                if prior.get("status") in ACTIVE:
                    if (str(prior.get("source_hash") or "") == str(source_hash) and
                            str(prior.get("scope") or "") == scope and
                            str(prior.get("mode") or episode_plan.PLAN_MODE_ADAPTED) == mode and
                            str(prior.get("model") or "") == str(model or "") and
                            str(prior.get("reasoning_profile") or "") == str(reasoning_profile or "") and
                            float(prior.get("target_seconds") or 0) == float(target_seconds or 0) and
                            int(prior.get("target_episodes") or 0) == int(target_episodes or 0) and
                            str(prior.get("existing_plan_id") or "") == str(existing_plan_id or "") and
                            int(prior.get("existing_revision") or 0) == int(existing_revision or 0)):
                        return dict(prior, reused=True)
                    raise ActivePlanningJobError(
                        "已有分集规划任务 %s 正在运行；请等待、取消或续跑该任务" % prior.get("job_id"))
            except ActivePlanningJobError:
                raise
            except (OSError, ValueError):
                continue
        job_id = uuid.uuid4().hex
        now = time.time()
        state = {
            "job_id": job_id,
            "project": os.path.basename(root),
            "source_hash": str(source_hash),
            "scope": scope,
            "mode": mode,
            "model": str(model),
            "reasoning_profile": str(reasoning_profile),
            "target_seconds": float(target_seconds),
            "target_episodes": int(target_episodes) if target_episodes else None,
            # 批次配额（mode / per_episode_source_chars / batches / sum）：只读派生量，
            # 前端据此展示「每批几集」，运行时会被 worker 的真实批次覆盖。
            # `sum` 的语义是「**预计最终总集数**」：初始等于配额之和，集数重排后
            # 改写为 Σ前批实际产出 + 最后一批新配额（指定集数模式下恒等于目标 N）。
            # 配额算术和可能大于 N，不要拿 sum(batches) 做集数校验。
            "quota_plan": dict(quota_plan or {}),
            "existing_plan_id": str(existing_plan_id or ""),
            "existing_revision": int(existing_revision or 0),
            "status": "queued",
            "stage": "queued",
            "batch_total": 0,
            "current_batch": 0,
            "completed_batches": [],
            "completed_episodes": 0,
            "event_sequence": 0,
            "cancel_requested": False,
            "error": "",
            "created_at": now,
            "updated_at": now,
        }
        _write_state(root, state)
        append_event(root, job_id, "job_queued", {
            "stage": "queued", "batch_index": 0, "batch_total": 0,
            "completed_episodes": 0, "elapsed_ms": 0,
        })
        job = get_job(root, job_id)
    # P6：只在新任务开始时检查旧记录；默认 dry-run，归档异常不影响创建。
    run_archive.maybe_archive(root)
    return job


def get_job(project: str, job_id: str) -> Dict[str, Any]:
    with _LOCK:
        return dict(_read_state(project, job_id))


def events_after(project: str, job_id: str, sequence: int = 0) -> List[Dict[str, Any]]:
    path = os.path.join(_job_dir(project, job_id), "events.jsonl")
    if not os.path.isfile(path):
        return []
    result = []
    with _LOCK:
        try:
            raw = _read_text(path)
        except FileNotFoundError:
            return []
        for line in raw.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if int(event.get("sequence") or 0) > int(sequence or 0):
                result.append(event)
    return result


def update_job(project: str, job_id: str, **fields: Any) -> Dict[str, Any]:
    allowed = {
        "status", "stage", "batch_total", "current_batch", "completed_batches",
        "completed_episodes", "cancel_requested", "error", "model",
        "reasoning_profile", "source_hash", "existing_plan_id", "existing_revision",
        # 批次配额是 worker 运行时算出来的派生量：创建时预计算、运行时覆盖、
        # 集数重排后再次覆盖，都在这里落盘（不在 allowed 里就只能丢内存）。
        "quota_plan",
    }
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError("不支持的规划任务字段：%s" % ", ".join(sorted(unknown)))
    with _LOCK:
        state = _read_state(project, job_id)
        state.update(fields)
        _write_state(project, state)
        return state


def save_batch(project: str, job_id: str, batch_index: int, data: Dict[str, Any]) -> None:
    if int(batch_index) <= 0 or not isinstance(data, dict):
        raise ValueError("规划批次数据无效")
    with _LOCK:
        _read_state(project, job_id)
        path = os.path.join(_job_dir(project, job_id), "batches", "batch-%03d.json" % int(batch_index))
        _write_json(path, data)
        state = _read_state(project, job_id)
        completed = sorted({int(x) for x in (state.get("completed_batches") or [])} | {int(batch_index)})
        state["completed_batches"] = completed
        _write_state(project, state)


def load_batch(project: str, job_id: str, batch_index: int) -> Dict[str, Any]:
    path = os.path.join(_job_dir(project, job_id), "batches", "batch-%03d.json" % int(batch_index))
    data = json.loads(_read_text(path))
    if not isinstance(data, dict):
        raise ValueError("规划批次文件无效")
    return data


def request_cancel(project: str, job_id: str) -> Dict[str, Any]:
    with _LOCK:
        state = _read_state(project, job_id)
        if state.get("status") in TERMINAL:
            return state
        state.update(cancel_requested=True, status="cancel_requested", stage="cancelling")
        _write_state(project, state)
        append_event(project, job_id, "cancel_requested", {
            "stage": "cancelling", "batch_index": state.get("current_batch", 0),
            "batch_total": state.get("batch_total", 0),
            "completed_episodes": state.get("completed_episodes", 0),
        })
        return get_job(project, job_id)


def finish_cancel(project: str, job_id: str) -> Dict[str, Any]:
    state = update_job(project, job_id, status="cancelled", stage="cancelled", cancel_requested=True)
    append_event(project, job_id, "job_cancelled", {
        "stage": "cancelled", "batch_index": state.get("current_batch", 0),
        "batch_total": state.get("batch_total", 0),
        "completed_episodes": state.get("completed_episodes", 0),
    })
    return get_job(project, job_id)


def resume_job(project: str, job_id: str, model: str = "",
               reasoning_profile: str = "") -> Dict[str, Any]:
    with _LOCK:
        state = _read_state(project, job_id)
        if state.get("status") not in ("interrupted", "failed", "cancelled"):
            raise ValueError("只有中断、失败或取消的规划任务可以续跑")
        for state_path in glob.glob(os.path.join(
                os.path.abspath(project), ".studio", "episode-plan-jobs", "*", "state.json")):
            if os.path.abspath(state_path) == os.path.abspath(
                    os.path.join(_job_dir(project, job_id), "state.json")):
                continue
            try:
                other = json.loads(_read_text(state_path))
            except (OSError, ValueError):
                continue
            if other.get("status") in ACTIVE:
                raise ActivePlanningJobError(
                    "已有分集规划任务 %s 正在运行；请等待、取消或续跑该任务" % other.get("job_id"))
        state.update({
            "status": "queued", "stage": "queued", "cancel_requested": False, "error": "",
        })
        if model:
            state["model"] = str(model)
        if reasoning_profile:
            state["reasoning_profile"] = str(reasoning_profile)
        _write_state(project, state)
    append_event(project, job_id, "job_resumed", {
        "stage": "queued", "batch_index": len(state.get("completed_batches") or []),
        "batch_total": state.get("batch_total", 0),
        "completed_episodes": state.get("completed_episodes", 0),
        "model": state.get("model"),
        "reasoning_profile": state.get("reasoning_profile"),
    })
    return get_job(project, job_id)


def recover_jobs(workspace: str) -> List[str]:
    """Mark jobs interrupted by process exit; completed batch checkpoints remain resumable."""
    root = os.path.abspath(workspace)
    projects = os.path.join(root, "projects", "*")
    recovered = []
    for project in glob.glob(projects):
        job_root = os.path.join(project, ".studio", "episode-plan-jobs")
        for state_path in glob.glob(os.path.join(job_root, "*", "state.json")):
            try:
                state = json.loads(_read_text(state_path))
                if state.get("status") not in ("queued", "running", "cancel_requested"):
                    continue
                job_id = str(state.get("job_id") or "")
                update_job(project, job_id, status="interrupted", stage="interrupted",
                           cancel_requested=False,
                           error="工作台服务在规划任务完成前退出；已完成批次已保留")
                append_event(project, job_id, "job_interrupted", {
                    "stage": "interrupted", "batch_index": state.get("current_batch", 0),
                    "batch_total": state.get("batch_total", 0),
                    "completed_episodes": state.get("completed_episodes", 0),
                })
                recovered.append(job_id)
            except (OSError, ValueError, KeyError):
                continue
    return recovered
