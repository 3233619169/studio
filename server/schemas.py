# -*- coding: utf-8 -*-
"""Pydantic response contracts for the Web API.

These models are the single source for OpenAPI and the generated TypeScript
client. ``extra="allow"`` keeps forward-compatible fields that older clients
already understand, while the declared fields give editors and generated types
a stable shape.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class OkResponse(ApiModel):
    ok: bool = True
    message: Optional[str] = None


class ActiveDrama(ApiModel):
    name: str
    path: str


class DramaInfo(ApiModel):
    id: Optional[str] = None
    name: str
    path: str
    label: Optional[str] = None
    style: Optional[str] = None
    description: Optional[str] = None
    chapter_count: Optional[int] = None
    assets_count: Optional[int] = None
    status: Optional[str] = None
    workspace_status: Optional[Dict[str, Any]] = None


class DramaListResponse(ApiModel):
    ok: bool
    active: ActiveDrama
    active_path: str
    active_name: str
    dramas: List[DramaInfo]
    chapters_status: Dict[str, Any] = Field(default_factory=dict)


class DramaSwitchResponse(ApiModel):
    ok: bool
    active: ActiveDrama
    active_path: str
    active_name: str
    message: Optional[str] = None


class DramaCreateResponse(ApiModel):
    ok: bool
    name: str
    path: str
    active_path: Optional[str] = None
    active_name: Optional[str] = None


class DramaDeleteResponse(ApiModel):
    ok: bool
    deleted: List[Any] = Field(default_factory=list)


class HubDocMeta(ApiModel):
    filename: str
    label: str
    exists: bool
    size: int


class ChapterMatrixItem(ApiModel):
    chapter: int
    has_script: bool
    # 正稿（scripts/ch-NNN.md）或草稿（.studio/script-drafts/ch-NNN.md）任一在盘即为真；
    # 前端 scriptDraftExistsOf / episodes_restored 恢复链路的唯一判据。
    has_script_draft: bool = False
    has_prompts: bool
    videos_count: int
    status: str


class StyleLockInfo(ApiModel):
    base: str
    card: str
    group: str
    label: str
    text: Optional[str] = None


class HubData(ApiModel):
    ok: bool
    project_dir: str
    project_name: str
    meta: Dict[str, Any]
    chapters: List[int]
    chapter_matrix: List[ChapterMatrixItem]
    active_chapter: int
    docs: List[HubDocMeta]
    # 正文是可选字段：默认轻量响应不返回，只有显式 include_contents=1 才带。
    contents: Optional[Dict[str, str]] = None
    style_lock: Optional[StyleLockInfo] = None


class ChapterIndexItem(ApiModel):
    num: int
    title: str
    chars: int = 0
    line_count: Optional[int] = None
    chapter: Optional[int] = None
    chapters: List[int] = Field(default_factory=list)
    chapter_count: int = 0
    chapter_source: str = "unmapped"
    done_chapters: List[int] = Field(default_factory=list)
    has_script: bool = False
    status: str = "pending"


class ChapterIndexResponse(ApiModel):
    ok: bool = True
    schema_version: int
    chapters_count: int
    total_chars: int
    recommended_chapter: int
    planning_method: Optional[str] = None
    stale: bool = False
    chapters: List[ChapterIndexItem]
    stats: Dict[str, Any] = Field(default_factory=dict)


class StyleSetResponse(ApiModel):
    ok: bool
    style_lock: StyleLockInfo


class StudioTask(ApiModel):
    id: str
    kind: str
    kind_label: str
    title: str
    detail: str
    model: str
    status: str
    status_label: str
    progress: Optional[float] = None
    done: int = 0
    total: Optional[int] = None
    note: str = ""
    error: str = ""
    elapsed: int = 0
    started_at: int = 0
    updated_at: int = 0
    finished_at: Optional[int] = None
    meta: Dict[str, Any] = Field(default_factory=dict)


class StudioTaskListResponse(ApiModel):
    ok: bool
    running: int
    counts: Dict[str, int]
    tasks: List[StudioTask]
    server_time: float
    # 与 /api/system/health 同口径的 Worker 存活状态（任务中心顶部告警的数据源）。
    worker_online: bool = False
    worker_count: int = 0


class JobRecord(ApiModel):
    id: str
    type: str
    project: Optional[str] = None
    ep: Optional[int] = None
    segment_id: Optional[int] = None
    status: str
    progress: float = 0.0
    message: Optional[str] = None
    created_at: float
    updated_at: float
    error: Optional[str] = None
    result: Optional[Dict[str, Any]] = None
    payload: Dict[str, Any] = Field(default_factory=dict)
    attempts: int = 0
    lease_owner: Optional[str] = None
    lease_expires_at: Optional[float] = None
    cancel_requested: bool = False


class TaskQueryResponse(ApiModel):
    ok: bool
    total: int
    items: List[JobRecord]
    limit: int
    offset: int


class TaskDetailResponse(ApiModel):
    ok: bool
    job: JobRecord


class TaskCancelResponse(ApiModel):
    ok: bool
    cancelled: bool
    message: str


class TaskClearResponse(ApiModel):
    ok: bool
    removed: int
    message: str


class EnqueueResponse(ApiModel):
    ok: bool
    job: JobRecord


class JobSubmitResponse(ApiModel):
    """Durable submit contract: the browser only needs the id + stream URL."""

    ok: bool = True
    job_id: str
    reused: bool = False
    events_url: str
    job: JobRecord


class HealthResponse(ApiModel):
    ok: bool
    auth_enabled: bool
    instance_id: str = ""
    restarting: bool = False
    # Worker 存活感知：前端据此展示「Worker 离线」告警并阻断入队重试。
    worker_online: bool = False
    worker_count: int = 0
    worker_ids: List[str] = Field(default_factory=list)
    # 监督器状态机（starting/running/stopping/stopped/failed/external/unknown）。
    # 心跳有 15s 窗口滞后，重启进度必须以这里为准；READY 语义同样由它承载。
    worker_state: str = "unknown"
    worker_since: Optional[float] = None
    worker_restarts: int = 0
    worker_managed: bool = False


class RestartResponse(ApiModel):
    ok: bool
    restarting: bool
    instance_id: str
    message: str


class WorkerRestartResponse(ApiModel):
    ok: bool
    restarting: bool
    worker_count: int
    message: str
    # 请求被接受时的状态机相位：客户端应轮询 health 直到 running。
    worker_state: str = "stopping"


class AuthMeResponse(ApiModel):
    ok: bool
    auth_enabled: bool
    user: Optional[str] = None


class SettingsResponse(ApiModel):
    ok: bool
    config: Dict[str, Any]
    provider: Optional[str] = None
    base_url: Optional[str] = None
    models: Optional[Dict[str, Any]] = None
    has_api_key: bool = False
    has_image_api_key: bool = False


class PaidCost(ApiModel):
    currency: str = "CNY"
    amount_cny: Optional[float] = None
    detail: Optional[str] = None


class PaidProblem(ApiModel):
    code: str
    message: str
    fix: str = ""


class PaidPreview(ApiModel):
    ok: bool
    action: str
    params: Dict[str, Any] = Field(default_factory=dict)
    problems: List[PaidProblem] = Field(default_factory=list)
    work_order: Dict[str, Any] = Field(default_factory=dict)
    cost: Dict[str, Any] = Field(default_factory=dict)
    confirm_token: str = ""
    token_expires_at: float = 0.0
    token_ttl_sec: int = 0
    batch: bool = False
    count: int = 1
    blocked_count: int = 0
    drama: Optional[str] = None
    previews: List[PaidPreview] = Field(default_factory=list)
    error: Optional[str] = None


class PromptDetailResponse(ApiModel):
    ok: bool
    prompt: Dict[str, Any]
    project_dir: str


class PromptListResponse(ApiModel):
    ok: bool
    prompts: List[Any]
    categories: List[Any] = Field(default_factory=list)
    project_dir: Optional[str] = None


class DictionaryItem(ApiModel):
    id: str
    name: str
    category: str
    category_name: str
    items: List[Any] = Field(default_factory=list)


class DictionaryDetailResponse(ApiModel):
    ok: bool
    dictionary: DictionaryItem
    project_dir: str


class DictionaryListResponse(ApiModel):
    ok: bool
    dictionaries: List[DictionaryItem]
    project_dir: str


class StylesResponse(ApiModel):
    ok: bool
    styles: Dict[str, Any]
    project_dir: Optional[str] = None
    config_path: Optional[str] = None


class StyleDetailResponse(ApiModel):
    ok: bool
    style: Dict[str, Any]
    project_dir: str

class GateIssue(ApiModel):
    gate: str
    level: str
    message: str
    location: Dict[str, Any] = Field(default_factory=dict)
    hint: Optional[str] = None
    code: Optional[str] = None
    # 规则表补的元数据；旧客户端忽略即可
    rule_id: str = ""
    severity: str = "advisory"
    namespace: str = ""
    fix_action: str = ""
    waivable: bool = True
    expired: bool = False



class ScriptGateRequest(ApiModel):
    project: Optional[str] = None
    drama: Optional[str] = None
    ep: int = 1
    use_cache: bool = True


class ScriptGateResult(ApiModel):
    ok: bool = True
    status: str
    counts: Dict[str, int] = Field(default_factory=dict)
    issues: List[GateIssue] = Field(default_factory=list)
    source_hash: str = ""
    gate_at: str = ""
    stale: bool = False
    enforcement: Dict[str, str] = Field(default_factory=dict)


class ScriptStatusResponse(ScriptGateResult):
    previous_status: str = ""


class ScriptSaveResponse(ApiModel):
    ok: bool = True
    ep: int
    chars: int
    file: str
    gate_status: str
    issues: List[GateIssue] = Field(default_factory=list)
    source_hash: str = ""
    gate_at: str = ""
    message: str = ""


class ScriptSourceMapAnchor(ApiModel):
    """一条逐字锚点：para/para_end 为对照栏段落区间（split_paragraphs 口径，0 起始）。"""
    para: int
    para_end: int
    kind: str
    quote: str = ""
    speaker: str = ""


class ScriptSourceMapScene(ApiModel):
    scene_no: int
    scene_name: str = ""
    mapped: bool = False
    para_start: Optional[int] = None
    para_end: Optional[int] = None
    anchors: List[ScriptSourceMapAnchor] = Field(default_factory=list)


class ScriptSourceMapResponse(ApiModel):
    """剧本场景 ↔ 原文段落映射（studio_core.script_source_map.build_source_map 产物）。

    锚点只收逐字核验过的证据（保真清单 quote / 台词行逐字命中），转述不猜。
    """
    ok: bool = True
    ep: int
    chapter: int
    schema_version: int = 1
    has_source: bool = False
    has_script: bool = False
    paragraphs_count: int = 0
    manifest_found: bool = False
    manifest_filled: bool = False
    scenes: List[ScriptSourceMapScene] = Field(default_factory=list)
    mapped_scenes: int = 0
    total_scenes: int = 0
    stats: Dict[str, int] = Field(default_factory=dict)
    message: str = ""


class LlmTraceSummary(ApiModel):
    """任务详情「模型调用」列表行（轻字段，无 messages / raw_output 大字段）。"""

    trace_id: str
    stage: str
    model: str
    status: str
    duration_ms: int
    started_at: float
    completed_at: float
    gate_ok: Optional[bool]
    error: str
    raw_chars: int
    has_messages: bool
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class LlmTraceDetail(ApiModel):
    """单条调用留痕全文，字段与 llm_trace 记录 JSON 一一对应。"""

    trace_id: str
    job_id: str
    run_id: str
    stage: str
    model: str
    base_url: str
    temperature: Any
    schema_name: str
    messages: Any
    raw_output: str
    status: str
    error: str
    finish_reason: str
    cache_hit: bool
    attempts: int
    duration_ms: int
    started_at: float
    completed_at: float
    gate: Any
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class LlmTraceListResponse(ApiModel):
    ok: bool
    job_id: str
    total: int
    items: List[LlmTraceSummary]


class LlmTraceDetailResponse(ApiModel):
    ok: bool
    trace: LlmTraceDetail
