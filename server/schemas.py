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
    episodes_count: Optional[int] = None
    assets_count: Optional[int] = None
    status: Optional[str] = None
    is_running: Optional[bool] = None
    workspace_status: Optional[Dict[str, Any]] = None


class DramaListResponse(ApiModel):
    ok: bool
    active: ActiveDrama
    active_path: str
    active_name: str
    dramas: List[DramaInfo]
    episodes_status: Dict[str, Any] = Field(default_factory=dict)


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


class DramaDeleteResponse(ApiModel):
    ok: bool
    deleted: List[Any] = Field(default_factory=list)


class HubDocMeta(ApiModel):
    filename: str
    label: str
    exists: bool
    size: int


class EpisodeMatrixItem(ApiModel):
    ep: int
    has_script: bool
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
    episodes: List[int]
    episode_matrix: List[EpisodeMatrixItem]
    active_episode: int
    docs: List[HubDocMeta]
    contents: Dict[str, str]
    style_lock: Optional[StyleLockInfo] = None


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


class HealthResponse(ApiModel):
    ok: bool
    auth_enabled: bool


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


class PaidPreview(ApiModel):
    ok: bool
    action: str
    params: Dict[str, Any] = Field(default_factory=dict)
    problems: List[Any] = Field(default_factory=list)
    work_order: Dict[str, Any] = Field(default_factory=dict)
    cost: Dict[str, Any] = Field(default_factory=dict)
    confirm_token: str = ""
    token_expires_at: float = 0.0
    token_ttl_sec: int = 0
    batch: bool = False
    count: int = 1
    blocked_count: int = 0
    drama: Optional[str] = None


class PipelineRunsResponse(ApiModel):
    ok: bool
    runs: List[Any]
    count: int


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
