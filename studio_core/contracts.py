# -*- coding: utf-8 -*-
"""studio_core/contracts.py — 域内共享 Pydantic v2 数据契约。

覆盖 Asset Identity Registry v5.8.4 §3.1–§3.9 全部模型，供核心引擎与 FastAPI 路由复用。
"""

from __future__ import annotations

from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from studio_core import asset_codes


# ─────────────── 枚举与基础类型 (§3.1, §3.5) ───────────────

AssetKind = Literal["character", "scene", "prop", "group", "voice"]
VariantType = Literal["base", "outfit", "state", "disguise", "form"]
NameKind = Literal["canonical", "alias", "disguise", "title"]
EraType = Literal["child", "teen", "adult", "elder", "past_life", "other"]
FactStatus = Literal["script", "proposal", "confirmed"]
CompileStatus = Literal["success", "failed", "unknown"]
EntityStatus = Literal["active", "retired"]
MarkTarget = Literal["body", "outfit"]
MarkSeverity = Literal["light", "medium", "heavy"]

TraitCategory = Literal[
    "gait_disability",
    "posture_body",
    "micro_habit",
    "vocal_speech",
    "prop_dependency",
    "sensory_limit",
]
TraitTrigger = Literal[
    "locomotion",
    "standing",
    "hand_action",
    "speaking",
    "listening",
    "closeup_face",
    "always",
]

MediaRole = Literal[
    "appearance",
    "state_view",
    "location",
    "location_reverse",
    "full_body_proportion",
    "three_quarter",
    "back",
    "side",
    "prop_form",
    "crowd_uniform",
    "first_frame",
    "last_frame",
    "master_sheet",
]
MediaStatus = Literal["needs_review", "approved", "rejected", "superseded", "stale"]
ProvenanceStatus = Literal["prompt_regeneration", "image_regeneration", "manual_reupload", "stale"]
MediaIntegrity = Literal["ok", "missing", "orphaned"]
ProviderPolicy = Literal[
    "unknown",
    "anime",
    "real_face_authorized",
    "real_face_unauthorized",
    "trusted_model_output",
]
ProposalKind = Literal["new_identity", "new_look", "merge", "name", "kind_change"]
ProposalStatus = Literal["proposed", "accepted", "rejected"]
VideoModelKey = Literal["h3", "seedance20", "seedance25", "seedance25_flash"]
MaterialMode = Literal["M0", "M1", "M2"]
AspectRatioKey = Literal["16:9", "9:16", "1:1", "4:3", "3:4"]


# ─────────────── Identity / Look / Name / Mark (§3.2) ───────────────


class FromPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chapter: int = Field(ge=1)
    segment: int | None = Field(default=None, ge=1)


class NameEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1)
    kind: NameKind
    source: str = "script"
    chapter: int = Field(ge=1)
    evidence: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    confirmed: bool = False


class MarkPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: str
    chapter: int = Field(ge=1)
    segment: int | None = Field(default=None, ge=1)
    evidence: str = ""


class Mark(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mark_id: str = Field(pattern=r"^M-\d{2,}$")
    target: MarkTarget
    zone: str
    kind: str
    label: str
    severity: MarkSeverity
    since: FromPoint
    clear: MarkPoint | None = None


class CharacterTrait(BaseModel):
    """跨章持久物理/行为/感官/语言特征（运动学锁），与一次性 `Mark` 相区分。"""

    model_config = ConfigDict(extra="forbid")

    trait_id: str = Field(pattern=r"^T-\d{2,}$")
    category: TraitCategory
    label_cn: str = Field(min_length=1)
    visual_cue_cn: str = ""
    kinematic_en: str = ""
    triggers: list[TraitTrigger] = Field(default_factory=lambda: ["always"])
    requires_full_body: bool = False
    since: FromPoint
    clear: MarkPoint | None = None
    evidence: str = ""
    fact_status: FactStatus = "script"


class GroupCount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    script: int = Field(ge=2, le=200)
    sample: str = ""


OrgCategory = Literal["sect", "clan", "institution", "faction"]
MembershipStatus = Literal["member", "outsider", "disguised", "former", "unknown"]


class OrganizationRankUniform(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rank: str = Field(min_length=1)
    palette: str = ""
    fabric: str = ""
    silhouette: str = ""
    accessories: str = ""
    evidence: str = ""


class OrganizationSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    aliases: list[str] = Field(default_factory=list)
    category: OrgCategory = "sect"
    chapter: int = Field(default=1, ge=1)
    visual_palette: str = ""
    insignia: str = ""
    outsider_contrast_rule: str = ""
    rank_uniforms: list[OrganizationRankUniform] = Field(default_factory=list)
    updated_at: str = ""


class CharacterAffiliation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_id: str | None = None
    org_name: str = ""
    rank: str = ""
    membership_status: MembershipStatus = "unknown"
    evidence: str = ""


class PromptLocks(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hair: str = ""
    face: str = ""
    body: str = ""
    outfit_form: str = ""
    outfit_detail: str = ""
    silhouette: str = ""
    voice: str = ""
    behavior_cn: str = ""
    behavior_en: str = ""
    master_prompt: str = ""
    four_panel_prompt: str = ""
    view_prompts: dict[MediaRole, str] = Field(default_factory=dict)
    prop_kind: Literal["physical_object", "vfx_energy_sigil", "worn_accessory", ""] = ""
    state_cues: str = ""
    updated_at: str = ""
    source_lock_hash: str | None = None
    fact_status: FactStatus = "script"
    # Prompt Kernel v2：提示词由事实确定性编译，以下字段用于溯源与漂移检测
    prompt_version: str = ""
    prompt_profile: str = ""
    prompt_hash: str = ""
    facts_digest: str = ""
    needs_facts: list[str] = Field(default_factory=list)
    # 同一编译结论持久化：success 仅表示编译完成，issues/needs_facts 仍可阻断 G1。
    # failed 保留异常证据；unknown 表示尚未编译或旧快照，不能冒充成功。
    compile_status: CompileStatus = "unknown"
    issues: list[str] = Field(default_factory=list)
    compile_error: str = ""

    @model_validator(mode="after")
    def _demote_failed_or_blocked_compile(self) -> "PromptLocks":
        if self.compile_status == "failed" or (
            self.compile_status == "success" and (self.issues or self.needs_facts)
        ):
            self.fact_status = "script"
        return self


class Identity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_id: str
    base_code: str
    kind: AssetKind
    canonical_name: str = Field(min_length=1)
    names: list[NameEntry] = Field(default_factory=list)
    cast_ref: str | None = None
    no_portrait: bool = False
    group_count: GroupCount | None = None
    prompt_locks: PromptLocks | None = None
    status: EntityStatus = "active"
    retired_at_chapter: int | None = Field(default=None, ge=1)
    merged_into: str | None = None
    marks: list[Mark] = Field(default_factory=list)
    traits: list[CharacterTrait] = Field(default_factory=list)
    distinct_from: list[str] = Field(default_factory=list)
    affiliation: CharacterAffiliation | None = None
    updated_at: str | None = None

    @field_validator("base_code")
    @classmethod
    def _check_base_code(cls, v: str) -> str:
        if not asset_codes.BASE_RE.fullmatch(v):
            raise ValueError(f"非法 base_code: {v!r}")
        return v

    @field_validator("entity_id")
    @classmethod
    def _check_entity_id(cls, v: str) -> str:
        if not asset_codes.ENTITY_ID_RE.fullmatch(v):
            raise ValueError(f"非法 entity_id: {v!r}")
        return v


class Look(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    uid: str
    entity_id: str
    look_id: str
    variant_type: VariantType
    label: str
    design_text: str = ""
    variation_text: str = ""
    from_point: FromPoint = Field(alias="from")
    parent_uid: str | None = None
    face_ref_uid: str | None = None
    marks_added: list[str] = Field(default_factory=list)
    concealed_marks: list[str] = Field(default_factory=list)
    conceal: bool = False
    era: EraType | None = None
    fact_status: FactStatus = "script"
    status: EntityStatus = "active"
    retired_at_chapter: int | None = Field(default=None, ge=1)
    master_prompt: str = ""
    view_prompts: dict[MediaRole, str] = Field(default_factory=dict)
    updated_at: str | None = None

    @field_validator("uid")
    @classmethod
    def _check_uid(cls, v: str) -> str:
        if not asset_codes.UID_RE.fullmatch(v):
            raise ValueError(f"非法 look uid: {v!r}")
        return v

    @field_validator("entity_id")
    @classmethod
    def _check_entity_id(cls, v: str) -> str:
        if not asset_codes.ENTITY_ID_RE.fullmatch(v):
            raise ValueError(f"非法 entity_id: {v!r}")
        return v

    @model_validator(mode="after")
    def _check_look_id_consistency(self) -> "Look":
        asset_codes.parse_look_id(self.look_id, expected_variant=self.variant_type)
        if self.variant_type == "base" and self.parent_uid is not None:
            raise ValueError("base 造型的 parent_uid 必须为 null")
        if self.variant_type != "base" and not self.parent_uid:
            raise ValueError("非 base 造型必须指定 parent_uid")
        return self


# ─────────────── Storyboard Casting (§3.3) ───────────────


class SubjectSlotModel(BaseModel):
    """分镜段内绑定的参考主体槽位。"""

    model_config = ConfigDict(extra="forbid")

    slot: int = Field(ge=1, le=9)
    entity_id: str
    look_uid: str | None = None
    look_id: str | None = None
    name: str = ""

    text_only: bool = False
    casting_evidence: dict[str, Any] | None = None


class ShotCastOverride(BaseModel):
    """分镜内单镜的 look 覆盖。"""

    model_config = ConfigDict(extra="forbid")

    entity_id: str
    look_uid: str
    look_id: str | None = None
    evidence: str = ""


class StoryboardShot(BaseModel):
    model_config = ConfigDict(extra="allow")

    no: int = Field(ge=1)
    size: str = ""
    move: str = ""
    dur_sec: float | None = None
    action_cn: str = ""
    action_en: str = ""
    dialogue: list[dict[str, Any]] = Field(default_factory=list)
    cast_overrides: list[ShotCastOverride] = Field(default_factory=list)


class StoryboardSegment(BaseModel):
    model_config = ConfigDict(extra="allow")

    segment_id: int = Field(ge=1)
    shots: list[StoryboardShot] = Field(default_factory=list)
    subjects: list[SubjectSlotModel] = Field(default_factory=list)
    frame_mode: Literal["reference", "first_last"] = "reference"


# ─────────────── Proposal & Registry (§3.4, §3.8) ───────────────


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposal_id: str
    proposal_key: str
    kind: ProposalKind
    status: ProposalStatus
    payload: dict[str, Any]
    evidence: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    group_id: str | None = None
    resolved_identity_ref: str | None = None
    created_at: str
    resolved_into: str | None = None


class MergeMediaPending(BaseModel):
    model_config = ConfigDict(extra="forbid")

    merge_id: str
    source_entity_id: str
    target_entity_id: str
    target_look_uids: list[str]
    created_at: str


class AssetRegistry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[2] = 2
    schema_version: Literal[2] = 2
    revision: int = Field(default=0, ge=0)
    next_look_seq: int = Field(default=1, ge=1)
    identities: dict[str, Identity] = Field(default_factory=dict)
    looks: dict[str, Look] = Field(default_factory=dict)
    proposals: list[Proposal] = Field(default_factory=list)
    merge_media_pending: list[MergeMediaPending] = Field(default_factory=list)
    organizations: dict[str, OrganizationSpec] = Field(default_factory=dict)


AssetRegistryView = AssetRegistry


class RegistryEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    at: str
    type: Literal[
        "identity.add",
        "identity.update",
        "identity.merge",
        "identity.split",
        "identity.retire",
        "identity.kind_change",
        "identity.rekind",
        "name.add",
        "name.confirm",
        "look.add",
        "look.update",
        "look.rekey",
        "look.retire",
        "mark.add",
        "mark.clear",
        "trait.add",
        "trait.update",
        "trait.clear",
        "trait.remove",
        "proposal.add",
        "proposal.resolve",
        "batch",
        "migration",
        "source.sync",
        "organization.upsert",
    ]
    before_revision: int = Field(ge=0)
    after_revision: int = Field(ge=0)
    payload: dict[str, Any] = Field(default_factory=dict)
    actor: str = "api"


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    level: Literal["FAIL", "WARN", "INFO"]
    message: str
    entity_id: str | None = None
    look_uid: str | None = None
    role: MediaRole | None = None


# ─────────────── Media & RefPlan (§3.5, §3.6) ───────────────


class FrameKey(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chapter: int = Field(ge=1)
    segment: int = Field(ge=1)
    kind: Literal["first_frame", "last_frame"]


class MediaEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    media_id: str
    object_id: str
    version: int = Field(ge=1)
    sha256: str
    file: str
    role: MediaRole
    ref_id: str = ""
    slot_eligible: bool
    aspect_ratio: str
    status: MediaStatus
    integrity: MediaIntegrity = "ok"
    supersedes: str | None = None
    frame_key: FrameKey | None = None
    created_at: str
    reviewed_at: str | None = None
    provenance_request_id: str = ""
    provider_policy: ProviderPolicy = "unknown"

    @model_validator(mode="after")
    def _check_frame_key(self) -> "MediaEntry":
        if self.role in ("first_frame", "last_frame"):
            if self.frame_key is None:
                raise ValueError(f"role={self.role} 必须提供 frame_key")
        elif self.frame_key is not None:
            raise ValueError(f"role={self.role} 不允许携带 frame_key")
        return self


class LookMedia(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hero_media_id: str | None = None
    roles: dict[MediaRole, list[MediaEntry]] = Field(default_factory=dict)


class OrphanMedia(BaseModel):
    model_config = ConfigDict(extra="forbid")

    media_id: str
    object_id: str
    sha256: str
    file: str
    look_uid: str | None = None
    role: MediaRole | None = None
    status: MediaStatus = "needs_review"
    integrity: MediaIntegrity = "orphaned"
    reason: str = ""


class RefManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[2] = 2
    media_revision: int = Field(default=0, ge=0)
    looks: dict[str, LookMedia] = Field(default_factory=dict)
    orphans: list[OrphanMedia] = Field(default_factory=list)


class RefSlotModel(BaseModel):
    """单段单个参考图槽位映射（v2：以 look_uid + media_id 绑定真源，不含 asset 字段）。"""

    model_config = ConfigDict(extra="forbid")

    slot: int = Field(ge=1)
    subject: int = Field(ge=1, le=9)
    name: str
    look_uid: str
    look_id: str | None = None
    ref: str
    role: MediaRole
    lineage: Literal["parent", "face_ref"] | None = None
    media_id: str
    version: int = Field(ge=1)
    sha256: str
    file: str
    frame_key: FrameKey | None = None
    video_ready: bool
    source: Literal["hero", "approved", "frame", "parent_hero", "face_ref_hero"]



class RefPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_name: Literal["ref-plan@2"] = Field(default="ref-plan@2", alias="schema")
    project: str
    chapter: int = Field(ge=1)
    segment: int = Field(ge=1)
    model: str
    route: Literal["reference", "frame"]
    slots: list[RefSlotModel] = Field(default_factory=list)
    dropped: list[dict[str, Any]] = Field(default_factory=list)
    route_exclusive: str = ""


class RefNeeds(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full: bool = False
    side: bool = False
    back: bool = False
    reverse: bool = False
    state_view: bool = False


# ─────────────── Transitional v1 models (Task 3.3 切换 compilers 后移除) ───────────────


class _LegacyRefSlotModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    slot: int = Field(..., ge=1)
    asset: str = Field(..., min_length=1)
    ref: str = "master"
    subject: int = Field(..., ge=1)
    role: str = "appearance"
    file: str = ""
    video_ready: bool = True


class RefDroppedModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    asset: str = "*"
    reason: str = ""


class RefPlanModel(BaseModel):
    """兼容 Phase 0–1B 过渡期的 `ref-plan@1` 验证模型；Task 3.3 后由 `RefPlan` 取代。"""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    schema_name: str = Field(default="ref-plan@1", alias="schema")
    project: str = ""
    chapter: int = Field(..., ge=1)
    segment: int = Field(..., ge=1)
    model: str = "seedance20"
    route: Literal["reference", "frame", "text"] = "reference"
    slots: List[_LegacyRefSlotModel] = Field(default_factory=list)
    dropped: List[RefDroppedModel] = Field(default_factory=list)
    route_exclusive: str = "no first_frame/last_frame"


class CompiledSegmentBundle(BaseModel):
    """从分镜卡 IR 单次确定性编译出的段级全目标产物集合。"""

    model_config = ConfigDict(extra="allow")

    chapter: int = Field(..., ge=1)
    segment_id: int = Field(..., ge=1)
    duration_sec: int = 0
    h3_body: str = ""
    seedance20_body: str = ""
    dreamina_body: str = ""
    ref_plans: Dict[str, RefPlanModel] = Field(default_factory=dict)
    issues: List[str] = Field(default_factory=list)


# ─────────────── AssetDeps / SourceManifest (§3.7) ───────────────


class AssetDeps(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[2] = 2
    identities: dict[str, dict[str, Any]] = Field(default_factory=dict)
    looks: dict[str, dict[str, Any]] = Field(default_factory=dict)
    media: dict[str, dict[str, Any]] = Field(default_factory=dict)
    asset_digest: str


class ChapterRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    files: dict[str, str] = Field(default_factory=dict)
    asset_deps: AssetDeps
    prompt_sha256: str = ""
    prompt_chars: int = 0
    qa_digest: list[dict[str, Any]] = Field(default_factory=list)
    compiled_at: str = ""
    compiler_version: str = "web-only"


class SourceManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[2] = 2
    compiler_version: str = "web-only"
    chapters: dict[str, ChapterRecord] = Field(default_factory=dict)


# ─────────────── API 契约模型 (§3.9) ───────────────


class AssetMediaItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    look_uid: str
    role: MediaRole
    media_id: str
    object_id: str
    version: int = Field(ge=1)
    sha256: str
    file: str
    status: MediaStatus
    integrity: MediaIntegrity
    aspect_ratio: str = ""
    provider_policy: ProviderPolicy = "unknown"
    frame_key: FrameKey | None = None
    video_ready: bool = False
    created_at: str = ""
    reviewed_at: str | None = None
    is_hero: bool = False


class AssetListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int
    identities: list[Identity]
    looks: list[Look]
    media_index: dict[str, dict[MediaRole, list[AssetMediaItemResponse]]]
    proposals: list[Proposal]

    organizations: dict[str, OrganizationSpec] = Field(default_factory=dict)
    diagnostics: dict[str, Any] = Field(default_factory=dict)


class AddIdentityOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["add_identity"]
    entity_id: str
    base_code: str
    kind: AssetKind
    canonical_name: str = Field(min_length=1)
    names: list[NameEntry] = Field(default_factory=list)
    cast_ref: str | None = None
    no_portrait: bool = False
    group_count: GroupCount | None = None
    prompt_locks: PromptLocks | None = None
    distinct_from: list[str] = Field(default_factory=list)
    affiliation: CharacterAffiliation | None = None
    client_ref: str | None = None


class UpdateIdentityOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["update_identity"]
    entity_id: str
    patch: dict[str, Any]


class AddLookOp(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    op: Literal["add_look"]
    entity_id: str
    variant_type: VariantType
    label: str
    from_point: FromPoint = Field(alias="from")
    look_id: str | None = None
    parent_uid: str | None = None
    face_ref_uid: str | None = None
    design_text: str = ""
    variation_text: str = ""
    marks_added: list[str] = Field(default_factory=list)
    concealed_marks: list[str] = Field(default_factory=list)
    conceal: bool = False
    era: EraType | None = None
    fact_status: FactStatus = "script"
    uid: None = None
    client_ref: str | None = None

    @field_validator("look_id")
    @classmethod
    def _check_look_id(cls, v: str | None, info) -> str | None:
        if v is not None:
            vtype = info.data.get("variant_type")
            asset_codes.parse_look_id(v, expected_variant=vtype)
        return v


class UpdateLookOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["update_look"]
    look_uid: str
    patch: dict[str, Any]


class RekeyLookOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["rekey_look"]
    look_uid: str
    new_look_id: str

    @field_validator("new_look_id")
    @classmethod
    def _check_new_look_id(cls, v: str) -> str:
        asset_codes.parse_look_id(v)
        return v


class RetireLookOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["retire_look"]
    look_uid: str
    retired_at_chapter: int | None = Field(default=None, ge=1)


class RekindIdentityOp(BaseModel):
    """显式纠正历史登记类型；不改 base_code，避免牵动已存在的引用。"""

    model_config = ConfigDict(extra="forbid")

    op: Literal["rekind_identity"]
    entity_id: str
    kind: AssetKind


class AddNameOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["add_name"]
    entity_id: str
    name: NameEntry


class ConfirmNameOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["confirm_name"]
    entity_id: str
    text: str = Field(min_length=1)


class AddMarkOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["add_mark"]
    entity_id: str
    mark: Mark


class ClearMarkOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["clear_mark"]
    entity_id: str
    mark_id: str
    clear: MarkPoint


class AddTraitOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["add_trait"]
    entity_id: str
    trait: CharacterTrait


class UpdateTraitOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["update_trait"]
    entity_id: str
    trait_id: str
    category: TraitCategory | None = None
    label_cn: str | None = None
    visual_cue_cn: str | None = None
    kinematic_en: str | None = None
    triggers: list[TraitTrigger] | None = None
    requires_full_body: bool | None = None
    since: FromPoint | None = None
    clear: MarkPoint | None = None
    clear_end: bool = False
    evidence: str | None = None
    fact_status: FactStatus | None = None


class ClearTraitOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["clear_trait"]
    entity_id: str
    trait_id: str
    clear: MarkPoint


class RemoveTraitOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["remove_trait"]
    entity_id: str
    trait_id: str


class MergeIdentityOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["merge_identity"]
    source_entity_id: str
    target_entity_id: str
    cast_choice: Literal["target", "source"] = "target"


class SplitIdentityOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["split_identity"]
    source_entity_id: str
    new_canonical: str = Field(min_length=1)
    look_uids: list[str] = Field(min_length=1)


class UpsertOrganizationOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["upsert_organization"]
    organization: OrganizationSpec


class SetProposalOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["set_proposal"]
    proposal_key: str
    status: ProposalStatus
    resolved_identity_ref: str | None = None


RegistryOp = Annotated[
    Union[
        AddIdentityOp,
        UpdateIdentityOp,
        RekindIdentityOp,
        AddLookOp,
        UpdateLookOp,
        RekeyLookOp,
        RetireLookOp,
        AddNameOp,
        ConfirmNameOp,
        AddMarkOp,
        ClearMarkOp,
        AddTraitOp,
        UpdateTraitOp,
        ClearTraitOp,
        RemoveTraitOp,
        MergeIdentityOp,
        SplitIdentityOp,
        UpsertOrganizationOp,
        SetProposalOp,
    ],
    Field(discriminator="op"),
]


class AssetBatchMutationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    plan_hash: str | None = None
    ops: list[RegistryOp]


class AssetBatchMutationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int
    created: list[dict[str, Any]] = Field(default_factory=list)
    findings: list[dict[str, Any]] = Field(default_factory=list)


class ProposedIdentityItem(BaseModel):
    """提取模型产出的新身份提案；读旧 `appearance` 字段时自动映射为 `cast`。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    client_ref: str = ""
    canonical_name: str = Field(min_length=1)
    kind: AssetKind = "character"
    role_tag: str = ""
    cast: str = ""
    aliases: list[str] = Field(default_factory=list)
    label: str = ""
    chapter: int = Field(default=1, ge=1)
    segment: int | None = Field(default=None, ge=1)
    group_id: str | None = None
    evidence: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)

    @model_validator(mode="before")
    @classmethod
    def _compat_appearance(cls, data: Any) -> Any:
        if isinstance(data, dict) and "appearance" in data:
            copied = dict(data)
            legacy_val = copied.pop("appearance")
            if not copied.get("cast") and legacy_val is not None:
                copied["cast"] = legacy_val
            return copied
        return data


class ProposedLookItem(BaseModel):
    """提取模型产出的新造型提案（可关联既有 `entity_id` 或同批 `proposed_identity_ref`）。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    entity_id: str | None = None
    proposed_identity_ref: str | None = None
    variant_type: VariantType = "state"
    label: str = Field(min_length=1)
    from_point: FromPoint | None = Field(default=None, alias="from")
    design_text: str = ""
    variation_text: str = ""
    era: EraType | None = None
    chapter: int = Field(default=1, ge=1)
    segment: int | None = Field(default=None, ge=1)
    group_id: str | None = None
    evidence: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class ProposedNameItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    name_kind: NameKind = "alias"
    chapter: int = Field(default=1, ge=1)
    evidence: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    group_id: str | None = None


class ProposedMergeItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_entity_id: str = Field(min_length=1)
    target_entity_id: str = Field(min_length=1)
    cast_choice: Literal["target", "source"] = "target"
    chapter: int = Field(default=1, ge=1)
    evidence: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    group_id: str | None = None


class ProposedKindChangeItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_id: str = Field(min_length=1)
    from_kind: str
    to_kind: AssetKind
    chapter: int = Field(default=1, ge=1)
    evidence: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    group_id: str | None = None


class AssetExtractProposalSchema(BaseModel):
    """Task 2.2 提取提案输出契约。"""

    model_config = ConfigDict(extra="forbid")

    proposed_identities: list[ProposedIdentityItem] = Field(default_factory=list)
    proposed_looks: list[ProposedLookItem] = Field(default_factory=list)
    proposed_names: list[ProposedNameItem] = Field(default_factory=list)
    proposed_merges: list[ProposedMergeItem] = Field(default_factory=list)
    proposed_kind_changes: list[ProposedKindChangeItem] = Field(default_factory=list)


class AssetMigrationStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    status: Literal["pending", "in_progress", "done", "failed", "skipped"]


class AssetMigrationStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: Literal["required", "in_progress", "done", "failed"]
    steps: list[AssetMigrationStep] = Field(default_factory=list)
    plan_hash: str = ""
    uid_map: dict[str, str] = Field(default_factory=dict)
    conflicts: list[dict[str, Any]] = Field(default_factory=list)
    affected_chapters: list[int] = Field(default_factory=list)
    legacy_frame_orphans: list[dict[str, Any]] = Field(default_factory=list)
    started_at: str | None = None
    expires_at: str | None = None
    error: str | None = None
