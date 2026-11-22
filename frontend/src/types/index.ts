export * from './api.generated'
import type { StyleGroup } from './api.generated'

export interface DramaInfo {
  id: string
  name: string
  path: string
  label?: string
  style?: string
  description?: string
  episodes_count?: number
  assets_count?: number
  status?: string
  /** 该剧目是否有外部 Agent / CLI 正在执行（后端读 .run_state.json） */
  is_running?: boolean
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
  status: "uninitialized" | "initializing" | "episode_plan_draft" | "episode_plan_locked" | "script_draft" | "initialized" | "stale" | "failed" | string
  has_source: boolean
  initialized_episodes: number[]
  review_episodes?: number[]
  error?: string
}



/* ===================== 流水线单源契约（/api/pipeline/manifest · /api/contract） ===================== */









/* ===================== 资产清单（C-ASSET-LIST@1 / C-ASSET-UI@1） ===================== */

/** 一条资产在当前集里的可见状态（后端按集计算，前端只展示） */
export type AssetState = 'pending' | 'ready' | 'inherited'

export interface AssetListItem {
  code: string
  /**
   * `character` 人物（CHR-）/ `group` 群像（GRP-）/ `scene` 场景（SCN-）/ `prop` 道具（PRP-）。
   * 群像卡是「一群长得一样的人」的 16:9 横拼板，归人物类（后端与 character 同批处理）。
   */
  kind: 'character' | 'group' | 'scene' | 'prop'
  name: string
  aliases: string[]
  purpose: string
  description: string
  first_ep: number
  episodes: number[]
  source: 'rule' | 'model' | 'manual'
  state: AssetState
  inherit_from_ep: number | null
  has_image: boolean
  /** 已出图时的静态地址（/assets/ref/CODE.ext）；未出图为空串 */
  image_url?: string
  /** 提示词就绪状态与多维提示词 */
  has_prompt?: boolean
  /** 无模型兜底时只标记的基线占位：提示词不可用，禁止出图/出分镜 */
  prompt_baseline?: boolean
  master_prompt?: string
  four_panel_prompt?: string
  appearance_lock?: string
  h3_sentence?: string
  anchor_desc?: string
  prompt_updated_at?: string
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
  ok: boolean
  ep: number
  locked: boolean
  revision: number
  migrated: boolean
  items: AssetListItem[]
  notes: string[]
  degraded?: boolean
  degraded_reason?: string
  extracted?: { characters: number; scenes: number; props: number }
  /** 解锁时若该集已有分镜，后端会带一句「改完清单需要重新出分镜」的提醒 */
  warning?: string
  /** 这次改动的影响面：只在这集已有分镜、且内容真的变了时才出现 */
  impact?: AssetChangeImpact
}

/**
 * 资产变更的影响面（P2）：清单里的内容改了，本集已有分镜就得重出。
 * 后端同时会把这一集写进 `.studio/storyboard-stale.json`，重出分镜成功后自动清掉。
 */
export interface AssetChangeImpact {
  has_storyboard: boolean
  /** 本集骨架现有镜头数：提示「N 个镜头需重出」 */
  shots: number
  stale: boolean
  asset_revision: number
  reason: string
}

/**
 * 清单更新请求的一条：只回传后端允许编辑的子集。
 * `code` 允许空串 —— 新增条目由后端分配图号（前端不自行编号）。
 * `state` / `inherit_from_ep` / `has_image` 是派生展示字段，绝不回传。
 */
export type AssetUpdateItem = Pick<
  AssetListItem,
  'code' | 'kind' | 'name' | 'aliases' | 'purpose' | 'description' | 'first_ep' | 'episodes' | 'source'
>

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
  /** 本章命中的首个集号；未进入任何分集计划时为 null（绝不回退成章节号） */
  episode?: number | null
  /** 本章命中的全部集号（一章可拆多集；多章可并一集） */
  episodes?: number[]
  episode_count?: number
  episode_source?: 'plan' | 'unmapped'
  planning_method?: string
  /** 本章已写成剧本的集号 */
  done_episodes?: number[]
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

export interface EpisodeSourceSpan {
  chapter: number
  start_line: number
  end_line: number
  source_refs?: string[]
  chars?: number
}

export interface EpisodePlanItem {
  ep: number
  episode_id: string
  title: string
  target_seconds: number
  source_spans: EpisodeSourceSpan[]
  entering_state: string
  hook: string
  goal: string
  opposition: string
  first_strategy?: string
  turn: string
  local_payoff: string
  exit_state: string
  next_episode_first_action: string
  major_beats?: string[]
  characters?: string[]
  props?: string[]
  /** 代码按字数折算的单集时长事实值（C-UI-DURATION@1）：保留给内部消费，不再作为分集行展示主值 */
  estimated_seconds?: number
  /** 本集原料字数（C-CHARS-BASIS@1）：分集行展示主值，直取后端；缺失/非法不渲染原料行 */
  chars?: number
  /** 本集原料下限/上限（C-CHARS-BASIS@1）：后端按该集目标派生；0 表示算不出对照区间，前端不渲染 */
  chars_floor?: number
  chars_ceiling?: number
  confidence?: string
  warnings?: string[]
}

export interface EpisodePlanValidation {
  ok: boolean
  errors: string[]
  warnings: string[]
}

export interface EpisodePlan {
  schema_version: number
  plan_id: string
  revision: number
  status: "draft" | "ready" | "approved" | "locked" | "stale" | string
  source_hash: string
  target_seconds: number
  episode_count: number
  append_pending_chapters?: number
  planning_method?: "model_semantic" | "offline_character_fallback" | "user_validated_fallback" | string
  migration_state?: "source_unverified" | string
  source_index: Array<{ num: number; title: string; chars: number; line_count: number; source_hash?: string }>
  episodes: EpisodePlanItem[]
  coverage?: { chapters: number; episodes: number }
  warnings?: string[]
  stale_reason?: string
  updated_at?: number
}

/** 分集结果里单集的容量核对行：只描述后端给的数字，不在前端补算 */
export interface EpisodeCountEpisodeRow {
  ep: number
  chars: number
  chars_lower: number
  chars_upper: number
  status: "under" | "over" | "ok" | string
  /** 代码按字数折算的单集时长事实值（C-UI-DURATION@1）：保留给内部消费，不再作为分集行展示主值 */
  estimated_seconds?: number
  /** 本集原料下限/上限（C-CHARS-BASIS@1）：0 或缺失时不渲染对照区间 */
  chars_floor?: number
  chars_ceiling?: number
  /** 单集目标时长：与折算值分列对照展示，不合并成单值 */
  target_seconds?: number
  spans?: Array<Record<string, unknown>>
}

/** 集间均衡的结构化细节：最大集 / 最小集与倍数 */
export interface EpisodeCountBalanceDetail {
  large_ep: number
  large_chars: number
  small_ep: number
  small_chars: number
  ratio: number
}

/** 自报时长与字数折算的交叉核对结果（后端与 validate_plan 同一判定） */
export interface EpisodeCountDurationMismatch {
  ep: number
  chars: number
  declared_seconds: number
  derived_seconds: number
  ratio: number
  target_seconds: number
  warning?: string
}

/**
 * 分集计划顶层的容量结论（后端 `capacity_hint`）。
 * 字段全部可选：旧计划只有前几个字段，缺失时前端走回退分支，不补默认值。
 */
export interface EpisodeCapacityHint {
  total_source_chars?: number
  per_ep_chars?: number
  per_ep_chars_lo?: number
  per_ep_chars_hi?: number
  lo?: number
  hi?: number
  recommended?: number
  raw_episodes?: number
  basis?: string
  is_suggestion?: boolean
  /** 单集标称秒数（60~180 秒，默认 90）；旧计划缺失 → 前端回退计划顶层 target_seconds */
  seconds_per_episode?: number
  /** 单集时长下限/上限；旧计划缺失 */
  seconds_min?: number
  seconds_max?: number
}

/** 分集结果的只读核对（后端 episode_count_check）：requested 只在旧计划里存在，作历史信息 */
export interface EpisodeCountCheck {
  requested: number | null
  actual: number
  match: boolean | null
  requires_confirmation: boolean
  capacity_hint?: EpisodeCapacityHint
  count_status?: "ok" | "under" | "over" | string
  count_warning?: string | null
  balance_ratio?: number | null
  balance_warning?: string | null
  balance_detail?: EpisodeCountBalanceDetail | null
  duration_mismatch?: EpisodeCountDurationMismatch[]
  episodes: EpisodeCountEpisodeRow[]
  out_of_range: number[]
}

export interface EpisodePlanResponse {
  ok: boolean
  exists?: boolean
  plan?: EpisodePlan | null
  validation?: EpisodePlanValidation
  /** 分集结果只读核对；旧计划可能带回 requested，只作历史信息，缺省为 null */
  episode_count_check?: EpisodeCountCheck | null
  message?: string
  error?: string
  execution_log?: string[]
}

/** 自定义集数超出容量区间时的冲突审计（laoli 分集选择门 CAPACITY_CONFLICT_AUDIT） */
export interface CapacityConflictAudit {
  conflict_status: "BELOW_RANGE" | "ABOVE_RANGE"
  requested_episode_count: number
  capacity_range: { lo: number; hi: number; recommended: number }
  planning_source_chars: number
  basis: string
  cost: string
}

export interface EpisodePlanJob {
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
  completed_episodes: number
  event_sequence: number
  created_at?: number
  updated_at?: number
  error?: string
  plan?: EpisodePlan
  validation?: EpisodePlanValidation
  /** 用户指定的总集数；smart 模式为 null */
  target_episodes?: number | null
  quota_plan?: {
    mode: "smart" | "user_defined"
    batches: number[]
    sum: number
    capacity_conflict_audit?: CapacityConflictAudit
    user_confirmation_status?: "CONFIRMED_OVERRIDE"
  }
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

export type EpisodeStage =
  | 'empty'
  | 'episode_plan_draft'
  | 'episode_plan_locked'
  | 'stale'
  | 'draft'
  | 'script_draft'
  | 'written'
  | 'scaffolded'
  | 'compiled'
  | 'rendered'
  | 'delivered'

export interface EpisodeMatrixItem {
  ep: number
  has_script: boolean
  has_script_draft?: boolean
  /** 这集留有失败稿（重试成功后会清掉）；与 has_script_draft 独立存在 */
  has_failed_draft?: boolean
  /** 失败稿的逐条原因（后端最多 3 条）；没有失败稿时为空数组 */
  failed_issues?: string[]
  /** 这集已经出过分镜（分镜结果在盘）；后端后补的字段，未给时视为还没有分镜 */
  has_storyboard?: boolean
  /** 这集已出分镜的逐镜文本列表（刷新恢复分镜展示用） */
  storyboard_shots?: string[]

  script_stage?: 'new' | 'review' | 'storyboard' | string
  has_fidelity?: boolean
  has_model: boolean
  has_prompts: boolean
  video_count: number
  is_delivered: boolean
  is_active: boolean
  stage: EpisodeStage
}

/** GET /api/script/episodes 的单项：已生成剧本的集（全文与字数） */
export interface ScriptEpisodeView {
  ep: number
  /** 从分集计划取的标题；后端取不到时为空串，前端不造标题 */
  title: string
  /** 剧本正稿全文 */
  text: string
  /** 全文字数（len(text)） */
  chars: number
}

/* ===================== 按人工意见精修（上游阶段④F，没有 AI 评审） ===================== */
/* 形状与 scripts/studio_server.py 的精修日志逐字段对齐：审核是人看的，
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

/** GET /api/script/refine-log：某一集的精修日志（只增不改） */
export interface ScriptRefineLog {
  ok: boolean
  ep: number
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
  episodes: number[]
  episode_matrix: EpisodeMatrixItem[]
  active_episode: number
  docs: HubDocMeta[]
  contents: Record<string, string>
  /** 03-画风锁.md 的结构化只读摘要；null 表示还没有生效的画风锁 */
  style_lock?: StyleLockInfo | null
  /** 已出分镜各集的镜头预览列表（集号 → 逐镜文本） */
  storyboard_shots?: Record<string, string[]>
  error?: string
}

/* ===================== 付费动作预览与一次性确认令牌（/api/paid/preview） ===================== */
/* PaidAction / PaidPreview / PaidProblem / PaidWorkOrder / PaidCost 由
   contracts/studio-api.schema.json 生成，别再在这里手写第二份——扣费字段的口径只有一处。 */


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
  meta: Record<string, any>
}

export interface StudioTaskListResponse {
  ok: boolean
  running: number
  counts: Record<StudioTaskStatus, number>
  tasks: StudioTask[]
  server_time: number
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
  variables?: Record<string, any>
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
  ep?: number
  target_model?: "seedance" | "h3"
  scene_type?: "combat" | "dialogue"
  style_card?: string
  style_group?: string
  sample_segment?: Record<string, any>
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
  ep?: number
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


