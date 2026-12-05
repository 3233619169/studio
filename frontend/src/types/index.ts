export * from './protocol'
import type { components } from '@/api/schema'
import type { StyleGroup } from './protocol'

export type RegistryIdentity = components['schemas']['Identity']
export type RegistryLook = components['schemas']['Look']
export type RegistryOrganization = components['schemas']['OrganizationSpec']
export type RegistryOrganizationRankUniform = components['schemas']['OrganizationRankUniform']
export type RegistryAffiliation = components['schemas']['CharacterAffiliation']
export type RegistryNameEntry = components['schemas']['NameEntry']
export type RegistryMark = components['schemas']['Mark']
export type RegistryCharacterTrait = components['schemas']['CharacterTrait']
export type RegistryProposal = components['schemas']['Proposal']
export type AssetMediaItemResponse = components['schemas']['AssetMediaItemResponse']
export type AssetListV2Response = components['schemas']['AssetListResponse']
export type AssetBatchMutationRequest = components['schemas']['AssetBatchMutationRequest']
export type AssetBatchMutationResponse = components['schemas']['AssetBatchMutationResponse']
export type ResolveProposalsRequest = components['schemas']['ResolveProposalsRequest']
export type SubjectSlotModel = components['schemas']['SubjectSlotModel']
export type ShotCastOverride = components['schemas']['ShotCastOverride']
export type UpdateSegmentCardRequest = components['schemas']['UpdateSegmentCardRequest']
export type UpdateSegmentCardShot = components['schemas']['UpdateSegmentCardShot']
export type AssetMediaIndex = Record<string, Record<string, AssetMediaItemResponse[]>>

export interface DramaInfo {
  id: string
  name: string
  path: string
  label?: string
  style?: string
  description?: string
  chapter_count?: number
  assets_count?: number
  status?: string
  workspace_status?: ProjectWorkspaceStatus
}

/** 批量删除剧目的结果：deleted 里的 trash_id 是撤销删除的唯一凭据 */
export interface DramaDeleteResult {
  ok: boolean
  deleted: { path: string; name: string; trash_id: string }[]
  skipped: { path: string; error: string }[]
  active_path: string
  message?: string
  error?: string
}

/**
 * 画风锁的结构化摘要（hub-data 的 style_lock 只读字段，读自 03-画风锁.md）。
 * card 是卡号（如 K01），group 是参数组号（如 P01），label 是锁里那行完整文案。
 */
export interface StyleLockInfo {
  base: string
  card: string
  group: string
  label: string
}

export interface ProjectWorkspaceStatus {
  status: "uninitialized" | "initializing" | "script_draft" | "initialized" | "stale" | "failed" | string
  has_source: boolean
  error?: string
}



/* ===================== 流水线单源契约（/api/pipeline/manifest · /api/contract） ===================== */









/* ===================== 资产清单（C-ASSET-LIST@1 / C-ASSET-UI@1） ===================== */

/** 一条资产在当前章里的可见状态（后端按章计算，前端只展示） */
export type AssetState = 'pending' | 'ready' | 'inherited'

export interface AssetListItem {
  code: string
  /**
   * `character` 人物（CHR-）/ `group` 群像（GRP-）/ `costume` 服饰（COS-）/ `scene` 场景（SCN-）/ `prop` 道具（PRP-）。
   * 群像卡是「一群长得一样的人」的 16:9 横拼板，归人物类（后端与 character 同批处理）。
   */
  kind: 'character' | 'group' | 'scene' | 'prop' | 'costume'
  name: string
  aliases: string[]
  purpose: string
  description: string
  first_chapter: number
  chapters: number[]
  source: 'rule' | 'model' | 'manual'
  state: AssetState
  inherit_from_chapter: number | null
  has_image: boolean
  /** 已出图时的静态地址（/assets/ref/CODE.ext）；未出图为空串 */
  image_url?: string
  /** 提示词就绪状态与多维提示词 */
  has_prompt?: boolean
  /** v4 图片门禁：母图是否已批准进视频参考槽（ref_manifest 的 video_ready） */
  video_ready?: boolean
  has_video_ready?: boolean
  /** 后端按资产块内容判定：ready / pending（仍有 TODO 槽）/ missing（还没有块） */
  prompt_status?: 'ready' | 'pending' | 'missing'
  /** 无模型兜底时只标记的基线占位：提示词不可用，禁止出图/出分镜 */
  prompt_baseline?: boolean
  master_prompt?: string
  four_panel_prompt?: string
  /** 各单视图独立提示词；主视角与拼版始终保留兼容兜底 */
  view_prompts?: Record<string, string>
  /** 角色所属组织、阶层与成员身份 */
  affiliation?: RegistryAffiliation | null
  /** 当前角色所属组织的制式档案，随清单项透传以兼容旧快照投影 */
  organization?: RegistryOrganization
  /** 检查器当前操作的目标视角 / 造型 / 真实提示词 */
  target_role?: components['schemas']['AssetMediaItemResponse']['role']
  target_look_uid?: string
  target_prompt?: string
  costume_text?: string
  appearance_text?: string
  appearance_lock?: string
  short_lock?: string
  voice?: string
  behavior_cn?: string
  behavior_en?: string
  traits?: RegistryCharacterTrait[]
  marks?: RegistryMark[]
  h3_sentence?: string
  anchor_desc?: string
  prompt_updated_at?: string
  media_updated_at?: string
  updated_at?: string
}

export interface AssetPromptUpdateResponse {
  ok: boolean
  code?: string
  file?: string
  applied?: string[]
  updated_at?: string
  asset?: Record<string, unknown>
  message?: string
  error?: string
}

export interface AssetPromptGenerateResponse {
  ok: boolean
  code?: string
  name?: string
  prompt?: string
  master_prompt?: string
  four_panel_prompt?: string
  prompt_master?: string
  prompt_4panel?: string
  character_spec_prompt?: string
  error?: string
  message?: string
  [key: string]: unknown
}

export interface AssetListResponse {
  ok?: boolean
  ep?: number
  locked?: boolean
  revision: number
  migrated?: boolean
  items: AssetListItem[]
  notes?: string[]
  degraded?: boolean
  degraded_reason?: string
  extracted?: { characters: number; scenes: number; props: number }
  /** v2 Asset Identity Registry 字段（/api/assets/list 返回） */
  identities?: RegistryIdentity[]
  looks?: RegistryLook[]
  media_index?: AssetMediaIndex
  organizations?: Record<string, RegistryOrganization>
  proposals?: RegistryProposal[]
  diagnostics?: Record<string, unknown>
  /** 解锁时若该章已有分镜，后端会带一句「改完清单需要重新出分镜」的提醒 */
  warning?: string
  /** 这次改动的影响面：只在这章已有分镜、且内容真的变了时才出现 */
  impact?: AssetChangeImpact
}

/**
 * 资产变更的影响面（P2）：清单里的内容改了，本章已有分镜就得重出。
 * 后端同时会把这一章写进 `.studio/storyboard-stale.json`，重出分镜成功后自动清掉。
 */
export interface AssetChangeImpact {
  has_storyboard: boolean
  /** 本章骨架现有镜头数：提示「N 个镜头需重出」 */
  shots: number
  stale: boolean
  asset_revision: number
  reason: string
}

export interface RefImageSubImage {
  id: string
  sub_type: 'master' | 'threeview' | '4panel' | string
  label: string
  filename: string
  url: string
  path: string
  order?: number
  bytes?: number
  is_primary?: boolean
}












export interface ChapterItem {
  num: number
  title: string
  chars: number
  line_count?: number
  excerpt?: string
  status?: 'pending' | 'running' | 'done' | 'failed'
  /** 本章对应的章号；未进入任何章节计划时为 null（绝不回退成章节号） */
  chapter?: number | null
  planning_method?: string
  /** 本章已写成剧本的章号 */
  done_chapters?: number[]
  /** 本章已有剧本成稿（服务端目录聚合口径） */
  has_script?: boolean
  script_summary?: string
  has_storyboard?: boolean
}

export interface ChapterParseResponse {
  ok: boolean
  source?: string
  is_full_novel?: boolean
  total_chars?: number
  chapters_count?: number
  chapters?: ChapterItem[]
  recommended_chapter?: number
  recommended_slice?: string
  error?: string
}

/**
 * GET /api/novel/chapters：服务端物化的章节目录。
 * 状态由后端聚合，前端不再用剧本全文快照拼状态。
 */
export interface ChapterIndexResponse extends ChapterParseResponse {
  schema_version: number
  planning_method?: string | null
  stale?: boolean
  stats?: {
    chapters_count?: number
    total_chars?: number
    recommended_chapter?: number
    done_chapters?: number
  }
}

/** 计划条目里的一个状态变化（C-STORE@1 ChapterPlanItem.state_changes 元素） */
export interface ChapterStateChange {
  ordinal: number
  change: string
  evidence: string
  hook: string
}

export interface ChapterPlanItem {
  chapter: number
  chapter_id: string
  title: string
  summary: string
  entering_state: string
  hook: string
  goal: string
  opposition: string
  first_strategy: string
  turn: string
  state_changes: ChapterStateChange[]
  chars: number
}

export interface ChapterPlanValidation {
  ok: boolean
  errors: string[]
  warnings: string[]
}

export interface ChapterPlan {
  schema_version: number
  plan_id: string
  revision: number
  status: "draft" | "ready"
  planning_method: "chapter_direct" | string
  source_hash: string
  chapters: ChapterPlanItem[]
}

export interface ChapterPlanResponse {
  ok: boolean
  exists?: boolean
  plan?: ChapterPlan | null
  chapters?: ChapterPlanItem[]
  message?: string
  error?: string
}

export interface ChapterPlanJob {
  job_id: string
  status: "queued" | "running" | "cancel_requested" | "interrupted" | "failed" | "cancelled" | "completed" | string
  stage: string
  scope: "all" | "unplanned"
  source_hash: string
  model: string
  reasoning_profile: "deep" | "standard" | "auto"
  batch_total: number
  current_batch: number
  completed_batches: number[]
  completed_chapters: number
  event_sequence: number
  created_at?: number
  updated_at?: number
  error?: string
  plan?: ChapterPlan
  validation?: ChapterPlanValidation
}

export interface NovelUploadResponse {
  ok: boolean
  text?: string
  words?: number
  source_file?: string
  duplicate?: boolean
  message?: string
  error?: string
}

export interface HubDocMeta {
  key: string
  file: string
  label: string
  exists: boolean
  bytes: number
  mtime: number
}

export type ChapterStage =
  | 'empty'

  | 'stale'
  | 'draft'
  | 'script_draft'
  | 'written'
  | 'scaffolded'
  | 'compiled'
  | 'rendered'
  | 'delivered'

export interface ChapterMatrixItem {
  chapter: number
  has_script: boolean
  has_script_draft?: boolean
  /** 这一章留有失败稿（重试成功后会清掉）；与 has_script_draft 独立存在 */
  has_failed_draft?: boolean
  /** 失败稿的逐条原因（后端最多 3 条）；没有失败稿时为空数组 */
  failed_issues?: string[]
  /** 这一章已经出过分镜（分镜结果在盘）；后端后补的字段，未给时视为还没有分镜 */
  has_storyboard?: boolean
  /** 这一章已出分镜的逐镜文本列表（刷新恢复分镜展示用） */
  storyboard_shots?: string[]

  script_stage?: 'new' | 'review' | 'storyboard' | string
  has_fidelity?: boolean
  has_model: boolean
  has_prompts: boolean
  video_count: number
  is_delivered: boolean
  is_active: boolean
  stage: ChapterStage
}

/** GET /api/script/chapters 的单项：已生成剧本的章（全文与字数） */
export interface ScriptChapterView {
  chapter: number
  /** 从章节计划取的标题；后端取不到时为空串，前端不造标题 */
  title: string
  /** 剧本正稿全文 */
  text: string
  /** 全文字数（len(text)） */
  chars: number
}

/* ===================== 按人工意见精修（上游阶段④F，没有 AI 评审） ===================== */
/* 形状与 scripts/server 的精修日志逐字段对齐：审核是人看的，
   这里只记录「用户提了什么意见、模型怎么回话、正稿哈希怎么变的」。 */

/** 一次精修的落账条目：一次意见只出一个正式版本 */
export interface ScriptRefinement {
  refine_round: number
  old_draft_hash: string
  new_draft_hash: string
  /** 用户手填的意见，按行拆开后的原文 */
  notes: string[]
  refined_at: number
  model: string
  /** 模型对意见的逐条回话：改了什么 / 为什么没改 */
  revision_notes: string[]
  formal_revision_count: number
}

/** GET /api/script/refine-log：某一章的精修日志（只增不改） */
export interface ScriptRefineLog {
  ok: boolean
  chapter: number
  draft_hash: string
  refinements: ScriptRefinement[]
  latest: ScriptRefinement | null
  /** 最新一条产出的稿子已不是当前正稿（又重写过或手工改过） */
  stale: boolean
  error?: string
}

/** POST /api/script/refine/stream 的 done 载荷 */
export interface ScriptRefineResult {
  ok: boolean
  stage: string
  message: string
  script_content: string
  revision_notes: string[]
  refine_round: number
  draft_hash: string
  diagnostics?: Record<string, unknown>
  /** 失败时的结构校验问题（fail_refine 的 422 载荷） */
  issues?: string[]
  error?: string
}

export interface HubData {
  ok: boolean
  project_dir: string
  project_name: string
  meta: {
    name?: string
    style?: string
    description?: string
  }
  chapters: number[]
  chapter_matrix: ChapterMatrixItem[]
  active_chapter: number
  docs: HubDocMeta[]
  /** 正文是可选的：默认轻量响应不带，只有 include_contents=1 才返回 */
  contents?: Record<string, string>
  /** 03-画风锁.md 的结构化只读摘要；null 表示还没有生效的画风锁 */
  style_lock?: StyleLockInfo | null
  /** 已出分镜各章的镜头预览列表（章号 → 逐镜文本） */
  storyboard_shots?: Record<string, string[]>
  error?: string
}

/* ===================== 付费动作预览与一次性确认令牌（/api/paid/preview） ===================== */
/* PaidAction / PaidPreview / PaidProblem / PaidWorkOrder / PaidCost 由
   types/protocol.ts 维一份领域投影；HTTP 传输形状看 api/schema.d.ts。 */


/** 外部 Agent / CLI 心跳（前端归一化后的稳定视图） */export interface RunState {
  running: boolean
  agent?: string
  step?: string
  action?: string
  stage?: string
  progress?: number
  updatedAt?: number
}



/** 模型调用任务台账（后端 task_tracker.py 实时输出） */
export type StudioTaskKind = 'llm' | 'image' | 'video' | 'audio' | 'system'
export type StudioTaskStatus =
  | 'running'
  | 'done'
  | 'error'
  | 'submitted'
  | 'needs_query'
  | 'cancel_requested'
  | 'cancelled'

export interface StudioTask {
  id: string
  kind: StudioTaskKind
  kind_label: string
  title: string
  detail: string
  model: string
  status: StudioTaskStatus
  status_label: string
  progress: number | null
  done: number
  total: number | null
  note: string
  error: string
  elapsed: number
  started_at: number
  updated_at: number
  finished_at: number | null
  meta: Record<string, unknown>
}

export interface StudioTaskListResponse {
  ok: boolean
  running: number
  counts: Record<StudioTaskStatus, number>
  tasks: StudioTask[]
  server_time: number
  /** Worker 存活状态（/api/tasks/list 顶层返回）；缺省视为在线，不误报 */
  worker_online?: boolean
  worker_count?: number
}

/* ===================== 提示词与控制词典中台契约 (/api/prompts · /api/dictionaries) ===================== */

export interface PromptVariable {
  name: string
  label: string
  required?: boolean
  example?: string
}

export interface PromptItem {
  id: string
  name: string
  category: string
  category_name: string
  description: string
  recommended_model?: string
  system_prompt: string
  user_template: string
  default_system_prompt?: string
  default_user_template?: string
  variables?: PromptVariable[]
  detected_variables?: string[]
  is_override: boolean
  is_deprecated?: boolean
  updated_at?: string
}

export interface DictionaryEntry {
  source: string
  target?: string
  note?: string
}

export interface DictionaryItem {
  id: string
  name: string
  category: string
  category_name: string
  type: "mapping" | "word_list" | string
  description: string
  items: Array<DictionaryEntry | string>
  default_items?: Array<DictionaryEntry | string>
  count?: number
  is_override: boolean
  updated_at?: string
}

export interface PromptsListResponse {
  ok: boolean
  project_dir: string
  prompts: PromptItem[]
  dictionaries: DictionaryItem[]
  styles?: StyleRegistryData
}

export interface StyleSlotMeta {
  slot_no: number
  slot_name: string
  value: string
}

export interface StyleCardItem {
  code: string
  name: string
  base: string
  prototype: string
  combat: string
  vfx: string
  slots: Record<string, string>
  slots_meta?: StyleSlotMeta[]
  h3_opening: string
  asset_core_zh: string
  asset_sentence: string
  asset_template: string
  is_locked?: boolean
  is_override?: boolean
  updated_at?: string
}

export interface StyleRegistryData {
  cards: StyleCardItem[]
  groups: StyleGroup[]
  base_to_card: Record<string, string>
  lock_info?: StyleLockInfo | null
  locked_card_code?: string | null
  locked_group_code?: string | null
  slot_names?: Record<string, string>
}

export interface StyleRegistryResponse {
  ok: boolean
  project_dir: string
  styles: StyleRegistryData
}

export interface StyleDetailResponse {
  ok: boolean
  project_dir: string
  style: {
    card: StyleCardItem
    group?: StyleGroup
    base: string
    card_code: string
    group_code: string
    label: string
    merged_slots: Record<string, string>
    slots_meta: StyleSlotMeta[]
    h3_opening: string
    asset_core_zh: string
    asset_prompts: {
      character: string
      scene: string
      prop: string
    }
    negative_rules: string[]
    seedance_constraints: string[]
    is_locked: boolean
    is_override: boolean
  }
}

export interface StyleTestRunRequest {
  card_code: string
  group_code?: string
  character_desc?: string
  scene_desc?: string
  shot_action?: string
  project_dir?: string
}

export interface StyleTestRunResponse {
  ok: boolean
  style_label?: string
  card_code?: string
  group_code?: string
  character_master_prompt?: string
  character_four_view_prompt?: string
  scene_master_prompt?: string
  prop_master_prompt?: string
  h3_opening?: string
  h3_compiled_shot?: string
  seedance_protocol?: string
  negative_rules?: string[]
  seedance_constraints?: string[]
  tokens_est?: number
  error?: string
}

export interface PromptDetailResponse {
  ok: boolean
  prompt: PromptItem
  project_dir: string
}

export interface DictionaryDetailResponse {
  ok: boolean
  dictionary: DictionaryItem
  project_dir: string
}

export interface PromptTestRunRequest {
  prompt_id: string
  system_prompt?: string
  user_template?: string
  variables?: Record<string, unknown>
  project_dir?: string
  model?: string
  temperature?: number
}

export interface PromptTestRunResponse {
  ok: boolean
  rendered_system_prompt: string
  rendered_user_prompt: string
  output: string
  model: string
  tokens_est: number
  duration_ms: number
  error?: string
}

/* ===================== 最终提交提示词透视镜 (Prompt Inspector) ===================== */

export interface CompiledLayerItem {
  layer_id: string
  layer_no: number
  label: string
  source: string
  badge_color: string
  summary: string
  snippet?: string
}

export interface PromptAuditLog {
  level: "info" | "warn" | "error"
  title: string
  detail: string
}

export interface PromptPreviewStats {
  char_count: number
  shot_count: number
  duration_sec: number
  target_model: string
  scene_type: string
  style_code: string
}

export interface PreviewCompiledPromptRequest {
  stage?: "script" | "assets" | "storyboard"
  chapter?: number
  target_model?: "seedance25" | "seedance20" | "h3"
  scene_type?: "combat" | "dialogue"
  style_card?: string
  style_group?: string
  sample_segment?: Record<string, unknown>
  project_dir?: string
}

export interface PromptSectionItem {
  id: string
  title: string
  badge?: string
  badge_variant?: "default" | "secondary" | "outline" | "destructive" | string
  description?: string
  content: string
}

export interface PreviewCompiledPromptResponse {
  ok: boolean
  stage: string
  project_name?: string
  chapter?: number
  target_model: string
  scene_type: string
  style_code: string
  final_prompt: string
  sections?: PromptSectionItem[]
  layers: CompiledLayerItem[]
  audit_logs: PromptAuditLog[]
  stats: PromptPreviewStats
  error?: string
}


