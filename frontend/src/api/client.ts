import type {
  AssetListItem,
  AssetListResponse,
  AssetPromptGenerateResponse,
  AssetPromptUpdateResponse,
  AssetUpdateItem,
  ChapterParseResponse,
  DramaDeleteResult,
  DramaInfo,
  EpisodePlanJob,
  EpisodePlanResponse,
  HubData,
  NovelUploadResponse,
  PaidPreview,
  PipelineManifest,

  StudioTaskListResponse,
  ScriptEpisodeView,
  ScriptRefineLog,
  ScriptRefineResult,
  DictionaryDetailResponse,
  DictionaryItem,
  PreviewCompiledPromptRequest,
  PreviewCompiledPromptResponse,
  PromptDetailResponse,
  PromptTestRunRequest,
  PromptTestRunResponse,
  PromptsListResponse,
  StyleDetailResponse,
  StyleRegistryResponse,
  StyleTestRunRequest,
  StyleTestRunResponse,
} from '@/types'
import { ApiError, requestJson } from '@/api/http'
import { recordStreamActivity } from '@/lib/streamActivity'
import {
  LLMRequestCancelledError,
  notifyCancellationAfterIdleTimeout,
  resolveIdleAbandonRequestId,
  type IdleAbandonPhase,
} from '@/api/llmCancellation'

export interface LLMRequestOptions {
  requestId: string
  signal: AbortSignal
  isCancellationConfirmed?: () => boolean
  /**
   * 空闲超时（放弃等待）后通知服务端取消的进度，只喂给后续提示文案：
   * notified=已发出 / accepted=服务端受理 / not_accepted=服务端没能中途停止 /
   * failed=没送达 / skipped=没有可用 request_id，未发送。
   *
   * 它**不改变**这次流已经按超时失败的事实，也不影响抛出的错误文案。
   */
  onIdleAbandon?: (phase: IdleAbandonPhase) => void
}

/** 外部模型提示词的一条消息（system / user 原样给出） */
export interface ExternalPromptMessage {
  role: string
  content: string
}

export interface ExternalPromptBatch {
  batch: string
  codes: string[]
  messages: ExternalPromptMessage[]
  chars: { system: number; user: number; total: number }
}

/** 资产导出：清单阶段单条 messages，提示词阶段按批次 */
export interface ExternalAssetExport {
  ok: boolean
  stage: "list" | "prompt"
  ep: number
  messages?: ExternalPromptMessage[]
  batches?: ExternalPromptBatch[]
  batch_total?: number
  chars?: { system: number; user: number; total: number }
  source_chars?: number
  source_included_chars?: number
  source_truncated?: boolean
  notes?: string[]
  missing?: string[]
  error?: string
}

export interface ExternalPlanBatch {
  batch_index: number
  batch_total: number
  first_ep: number
  prior_episodes: number
  prior_exit: string
  chapters: number[]
  messages: ExternalPromptMessage[]
  chars: { system: number; user: number; total: number }
}

export interface ExternalPlanExport {
  ok: boolean
  batch_total: number
  prior_episodes: number
  prior_exit: string
  derived_from_plan?: boolean
  plan?: { episodes: number; attributed: Record<string, number>; last_ep: number } | null
  target_seconds: number
  note: string
  batches: ExternalPlanBatch[]
  error?: string
}

/** 剧本导出：system + user 完整提示词，附原著原文口径 */
export interface ExternalScriptExport {
  ok: boolean
  stage: "script_draft"
  ep: number
  messages: ExternalPromptMessage[]
  chars: { system: number; user: number; total: number }
  source_chars: number
  source_included_chars: number
  source_truncated: boolean
  plan_id?: string
  revision?: number
  selected_chapters: number[]
  style_locked: boolean
  note: string
  error?: string
}

/** 分镜导出：与引擎生成同一份 system + user，额外附带镜头卡三键说明 */
export interface ExternalStoryboardExport {
  ok: boolean
  stage: "storyboard"
  ep: number
  messages: ExternalPromptMessage[]
  chars: { system: number; user: number; total: number }
  source_chars: number
  source_included_chars: number
  source_truncated: boolean
  source_ratio: number
  source_covered_ratio: number
  analysis_chars: number
  contexts: string[]
  note: string
  error?: string
}

/** 导入结果：issues 是逐条错误（带行号/位置），notes 是后端补充说明 */
export interface ExternalImportResult {
  ok: boolean
  stage?: string
  ep?: number
  written?: number
  written_shots?: number
  skipped?: number
  issues?: string[]
  notes?: string[]
  repair_prompt?: string
  total_issues?: number
  script_file?: string
  model_file?: string
  segments?: number[]
  revision?: number
  marker?: { ledger?: string; at?: string; sha256?: string }
  marker_error?: string
  meta?: Record<string, unknown>
  plan?: unknown
  validation?: { errors?: string[]; warnings?: string[] }
  warnings?: string[]
  auto_fixed?: number
  script_content?: string
  script_hash?: string
  chars?: { script?: number; input?: number }
  source_chapters?: number[]
  gate?: unknown
  diagnostics?: unknown
  error?: string
  position?: { line?: number; column?: number; snippet?: string }
}

/** 单集原文切片（C-EP-SOURCE@1）：按分集计划的 source_spans 精确切出，只读 */
export interface EpisodeSourceResponse {
  ok: boolean
  ep: number
  text: string
  /** 命中的章号（升序） */
  chapters: number[]
  /** 缺原文文件的章号 */
  missing: number[]
  chars: number
}

const API_BASE = '/api'

/**
 * 全站唯一出口：非 2xx 一律抛 ApiError（message 取服务端的 error / message），
 * 不再把 `{ok:false}` 当成合法数据灌进组件状态。出片、渲染等分钟级长任务不设超时。
 */
const read = <T = any>(path: string, signal?: AbortSignal): Promise<T> =>
  requestJson<T>(`${API_BASE}${path}`, { signal })

const write = <T = any>(
  path: string,
  payload?: unknown,
  signal?: AbortSignal,
): Promise<T> =>
  requestJson<T>(`${API_BASE}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload ?? {}),
    signal,
  })

const putWrite = <T = any>(
  path: string,
  payload?: unknown,
  signal?: AbortSignal,
): Promise<T> =>
  requestJson<T>(`${API_BASE}${path}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload ?? {}),
    signal,
  })

const llmWrite = <T = any>(
  path: string,
  payload: Record<string, unknown>,
  request?: LLMRequestOptions,
): Promise<T> => write<T>(
  path,
  request ? { ...payload, request_id: request.requestId } : payload,
  request?.signal,
)

/** 服务明确拒绝时把它给过的原因原样交回，供「探测/重启」这类接口自己决定怎么呈现 */
function rejectionBody<T>(error: unknown, fallback: T): T {
  if (error instanceof ApiError && error.body && typeof error.body === 'object') {
    return error.body as T
  }
  return fallback
}

/** 分场清单里的一场（与 scene_gate.parse_scenes 的公开字段一一对应）。 */
export interface StoryboardScene {
  index: number
  place: string
  time: string
  inout: string
  actions: number
  dialogues: number
  shots: number
  /** 出现过的不同情绪标注数（「每场一个转折点」提示的输入之一） */
  tones?: number
}

/**
 * 分场轻门禁报告：拆镜头前那份「这一集有哪几场」的真源。
 * `scene_plan_hash` 是确认点用的指纹：改台词不变，改地点或加减场次必变。
 */
export interface SceneGateReport {
  ep: number | null
  ok: boolean
  scenes: StoryboardScene[]
  diagnostics: Array<{
    level: string
    code: string
    message: string
    hint?: string
    scene?: number | null
  }>
  /** 同码归并后的提示（一条根因只占一行）；缺失时按 diagnostics 逐条画 */
  diagnostics_summary?: Array<{
    level: string
    code: string
    count: number
    message: string
    hint?: string
    scenes?: number[]
  }>
  scene_plan_hash: string
  source?: string
}

export interface StudioStreamEvent {
  status?: string
  request_id?: string
  plan_id?: string
  plan_revision?: number
  episode?: number
  source_span_count?: number
  source_spans?: Array<{ chapter?: number; start_line?: number; end_line?: number }>
  input_chars?: number
  output_chars?: number
  elapsed_ms?: number
  temperature?: number
  stream?: boolean
  endpoint_host?: string
  usage?: { prompt_tokens?: number; completion_tokens?: number; total_tokens?: number }
  stage?: string
  message?: string
  kind?: string
  index?: number
  text?: string
  model?: string
}

/**
 * 资产提取流式事件的回调：事件名与字段由后端冻结，这里只做原样转发，
 * 具体怎么落成界面状态由 novelFlow 的归并层决定。
 */
export interface AssetExtractHandlers {
  onEvent?: (event: string, data: Record<string, unknown>) => void
}

/**
 * 一次资产提取的收尾结果。
 * - done：payload 是最终清单；
 * - cancelled：用户主动停止，payload 是后端已保留的降级视图（可能为空，页面需自行重读）。
 */
export interface AssetExtractResult {
  payload: AssetListResponse | null
  cancelled: boolean
}

/**
 * 多集提取里的一集结果（C-ASSET-MULTI@1）。
 * 字段与单集清单响应同源；失败集额外带 `error`，其余字段用固定的空值形状。
 */
export interface AssetExtractEpisodeResult {
  ep: number
  ok: boolean
  degraded: boolean
  degraded_reason: string
  revision: number
  locked: boolean
  migrated: boolean
  items: AssetListItem[]
  notes: string[]
  extracted: { characters: number; scenes: number; props: number }
  prompts: { ok: number; failed: number; notes: string[] }
  /** 只在失败集出现：提取失败的原因 */
  error?: string
}

/** 多集提取整批汇总：计数口径由后端冻结 */
export interface AssetExtractSummary {
  total: number
  succeeded: number
  degraded: number
  failed: number
  skipped: number
  stopped_at_ep: number | null
  prompts: { succeeded: number; failed: number }
}

/** 一次多集提取的收尾结果：done 与 cancelled 都 resolve */
export interface AssetExtractManyResult {
  episodes: AssetExtractEpisodeResult[]
  summary: AssetExtractSummary
  cancelled: boolean
}

export interface StudioGenerationResponse {
  ok: boolean
  error?: string
  message?: string
  script_content?: string
  execution_log?: string[]
  issues?: string[]
  diagnostics?: { errors?: string[]; warnings?: string[]; [key: string]: unknown }
  recovery_file?: string
  stage?: string
}

/* ------------------------------------------------------------------------ *
 * 视频提示词：状态查询 / 只读预检 / 本地编译（C-FRONTEND-PROMPTS@1）
 *
 * 三个接口都是免费、确定性的本地操作，必须走 read / write，
 * 不得使用 llmWrite（不注入 request_id，不参与大模型互斥与计费）。
 * ------------------------------------------------------------------------ */

export type PromptStatus = 'missing' | 'ok' | 'stale'

export interface PromptDiagnostic {
  level: string
  gate: string
  code: string
  message: string
  hint: string
  location: Record<string, unknown>
}

export interface PromptsStatusItem {
  ep: number
  prompts_status: PromptStatus
  prompts_note: string
  prompt_file: string
}

export interface PromptsStatusResponse {
  ok: boolean
  episodes: PromptsStatusItem[]
}

export interface PromptsPreflightResponse {
  ok: boolean
  ep: number
  can_compile: boolean
  prompts_status: PromptStatus
  prompts_note: string
  model_file: string
  model_missing: boolean
  missing_fields?: string[]
  complete?: boolean
  incomplete_segments?: string[]
  can_complete?: boolean
  can_refresh?: boolean
  can_rebuild_model?: boolean
  can_view_prompts?: boolean
  allowed_actions?: string[]
  next_action?: string
  script_shot_count?: number
  stale_fields?: string[]
  readiness?: 'draft' | 'needs_completion' | 'blocked' | 'ready_to_compile' | 'compiled'
  blockers: PromptDiagnostic[]
  warnings: PromptDiagnostic[]
}

/** 分镜 tab 的统一只读视图：剧本/模型/提示词/锁四份产物与可执行动作一次算清。 */
export interface StoryboardViewShot {
  index: number
  heading: string
  size: string
  movement: string
  duration: string
  scene: string
  action: string
  lines: Array<{
    role: string
    text: string
    isThought?: boolean
    isVoiceover?: boolean
  }>
  raw: string
}

export interface StoryboardView {
  ok: boolean
  ep: number
  project: string
  script: {
    path: string
    exists: boolean
    chars: number
    shots: number
    title: string
    mtime: string
    source_error?: string
  }
  display: {
    source: 'script' | 'model' | 'none'
    shots: StoryboardViewShot[]
    shot_count: number
    total_duration: number
  }
  artifacts: {
    model: {
      exists: boolean
      path: string
      load_error: string
      complete: boolean
      missing_field_count: number
      mtime: string
      /** 产物自描述溯源：save_storyboard 落盘时盖进 JSON 的 ISO 本地时间 */
      generated_at?: string
      model?: string
    }
    prompts: {
      exists: boolean
      path: string
      chars: number
      status: PromptStatus
      note: string
      mtime: string
    }
    lock: {
      exists: boolean
      path: string
      compiled_at: string
      complete: boolean | null
      gate: Record<string, unknown>
    }
  }
  prompts_status: PromptStatus
  prompts_note: string
  /** 剧本比分镜真源新：分镜可能基于旧稿，建议重出 */
  stale?: boolean
  stale_reason?: string
  readiness: 'draft' | 'needs_completion' | 'blocked' | 'ready_to_compile' | 'compiled'
  can_compile: boolean
  can_compile_free: boolean
  can_complete: boolean
  can_rebuild_model: boolean
  can_view_prompts: boolean
  allowed_actions: string[]
  next_action: 'generate_storyboard' | 'rebuild_model' | 'complete_model' | 'compile_prompts' | 'view_prompts' | 'none'
  blockers: PromptDiagnostic[]
  warnings: PromptDiagnostic[]
  missing_fields: string[]
  message: string
}

/** 自动 ensure：只在严格预检通过且产物缺失/过期时编译；免费、幂等。 */
export interface EnsurePromptsResponse {
  ok: boolean
  ep: number
  compiled: boolean
  skipped: boolean
  reason: 'fresh' | 'model_missing' | 'needs_completion' | 'blocked' | 'compiled' | 'compile_failed'
  prompts_status: PromptStatus
  readiness?: StoryboardView['readiness']
  prompt_file?: string
  prompt_chars?: number
  gate?: PromptsCompileResponse['gate']
  warnings?: PromptDiagnostic[]
  preflight?: PromptsPreflightResponse
  view?: StoryboardView
  charged: false
  uses_model: false
  message?: string
  error?: string
  issues?: string[]
  blockers?: PromptDiagnostic[]
}

/** 仅补缺字段的模型操作；422 也可能已经保存部分进展。 */
export interface StoryboardCompletionResponse {
  ok: boolean
  saved: boolean
  complete: boolean
  missing_fields: string[]
  attempts: unknown[]
  written: unknown[]
  skipped: string[]
  message?: string
  error?: string
  uses_model: true
  prompts_status: PromptStatus
  prompts_note: string
}

export interface PromptsCompileResponse {
  ok: boolean
  ep: number
  prompt_file: string
  prompts_status: PromptStatus
  prompts_note: string
  gate: { FAIL: number; WARN: number; items: PromptDiagnostic[]; truncated: number }
  warnings?: PromptDiagnostic[]
  complete?: boolean
  missing_fields?: string[]
  prompt_text?: string
  prompt_chars?: number
  completion?: {
    attempted: boolean
    reason?: string
    segments?: string[]
    ok?: boolean
    complete?: boolean
    attempts?: number
    error?: string
  }
  issues?: string[]
  blockers?: PromptDiagnostic[]
  error?: string
  message?: string
  charged: false
  uses_model: false
}

/** 逐段提示词：每段一条可投喂 H3 的完整 prompt（C-H3-SEGMENTS@1）
 *
 * 真源（storyboard/ep-NNN.json 中文分镜卡）存在时，shots 是结构化中文卡：
 * 景别/运镜/时长在 header，画面动作在 description，台词在 dialogue；
 * 无真源时走 legacy 解析（英文协议正文切块），description 为英文原文。
 */
export interface H3SegmentPayload {
  segment_id: number
  ep: number
  duration_label: string
  duration_sec: number
  shot_count: number
  full_prompt: string
  /** 同一段的 Seedance 2.0 官方中文协议稿；手改稿（override）优先于编译产物。 */
  seedance_prompt?: string
  /** 段级机检消息（level 拼在消息文本前缀）；非 2.0 档为空列表。 */
  seedance_issues?: string[]
  /** 中文一句话概括（真源 summary_cn；legacy 时为英文协议 [summary]。 */
  summary?: string
  detailed_description?: string
  /** ready = 编译稿；modified = 存在手改稿（与分镜卡不同步）；stale = 编译锁过期（旧链路兼容）。 */
  prompt_state?: "ready" | "modified" | "stale"
  /** stale 时的人话原因（质量门 FAIL / 编译锁过期）。 */
  prompt_note?: string
  /** 段级中文环境音（真源 soundscape_cn）。 */
  soundscape_cn?: string
  /** 段级中文配乐（真源 music_cn）。 */
  music_cn?: string
  ref_images?: Array<{
    slot: string
    code: string
    name: string
    role?: string
    kind?: string
    image_url?: string
    images?: Array<{ url: string; path: string; sub_type?: string }>
  }>
  video_url?: string
  shots?: Array<{
    local_id: number
    header: string
    description: string
    dialogue?: string
    /** 真源模式下逐镜秒数；legacy 模式缺失（前端按段均摊兜底）。 */
    dur_sec?: number
    size?: string
    move?: string
  }>
}

export interface H3SegmentsResponse {
  ok: boolean
  ep: number
  segments: H3SegmentPayload[]
  count: number
  total_shots: number
  total_sec: number
  /** storyboard_json（真源）| legacy_parse（无真源旧解析）。 */
  source?: string
}

/* ------------------------------------------------------------------------ *
 * 出片模型：读取 / 切换（C-HTTP-VIDEO-MODEL@1）
 *
 * 两条接口都免费、确定性：只读写剧目设置并对已落盘分镜做只读重判，
 * 不调用大模型、不重新生成分镜，必须走 read / write（不用 llmWrite）。
 * 类型定义放这里而不进 types/index.ts：该文件由契约生成器管理。
 * ------------------------------------------------------------------------ */

/** 当前出片模型的段长规则；数字是唯一派生结果，前端不得再写第二组 */
export interface VideoModelRule {
  model: string
  label: string
  min_seconds: number
  max_seconds: number
  preferred_min_seconds: number
  preferred_max_seconds: number
  fragment_min_seconds: number | null
  fragment_max_seconds: number | null
  shot_min: number
  shot_max: number
}

/** 一集「按当前模型重判」的段长条目：errors 是阻断（过短），warnings 是提醒 */
export interface VideoModelEpisodeNotices {
  warnings: string[]
  errors: string[]
}

export interface VideoModelOption {
  value: string
  label: string
}

export interface VideoModelResponse {
  ok: boolean
  project?: string
  video_model: string
  segment_rule: VideoModelRule
  options?: VideoModelOption[]
  /** 键为集号字符串；仅包含存在且可解析的分镜文件 */
  episodes: Record<string, VideoModelEpisodeNotices>
}

/** 项目画幅响应（studio_config.format）：提示词「格式」行与提交设置共用 */
export interface ProjectFormatResponse {
  ok: boolean
  ratio: string
  resolution: string
  composition?: string
  message?: string
}

/** 原著全文预览的一段（C-NOVEL-SOURCE-CLIENT@1）：no=0 表示开篇 / 整本未识别 */
export interface NovelSourceChapter {
  /** >= 0；0 = 非章节段。允许重复（原文可能写了两个「第1章」），不可拿来当 React key */
  no: number
  /** 去掉章号后的标题，可为 ""；no=0 时是段名 */
  title: string
  /** 该段正文（不含章节标题行）去空白字数 */
  chars: number
  /** 该段正文原文：保留换行，不含标题行；被截断时是原文前缀 */
  text: string
  truncated: boolean
}

/** 原著全文预览响应（C-NOVEL-SOURCE-PAYLOAD@1 / C-NOVEL-SOURCE-CLIENT@1） */
export interface NovelSourceResponse {
  ok: boolean
  project?: string
  /** 命中的来源标签：payload / 文件名 / "" */
  source: string
  /** 全书去空白字数（不受截断影响） */
  chars: number
  /** 截断前分段总数（含 no=0 的开篇段） */
  total_chapters: number
  chapter_count: number
  chapters: NovelSourceChapter[]
  truncated: boolean
  truncated_chapters: number[]
  omitted_chapters: number
  /** 中文说明，前端原样展示 */
  notes: string[]
}

/* ------------------------------------------------------------------------ *
 * 六阶段编剧链（/api/script/pipeline）
 *
 * 字段名由后端冻结，前端只做展示：所有接口都带 `[key: string]: unknown`
 * 兜底，后端补字段时不必改类型。定义放这里而不进 types/index.ts：
 * 该文件由契约生成器管理（C-HTTP-VIDEO-MODEL@1 同一口径）。
 * ------------------------------------------------------------------------ */

export interface ScriptPipelineStage {
  id: string
  label: string
  status: string
  /** 状态文件里的真值；与 status 不同时说明 status 是按磁盘产物推断的展示值 */
  authoritative_status?: string
  /** 该阶段在磁盘上确有产物（原著 / 分集 / 正文 / 剧本等） */
  evidence?: boolean
  /** true = status 由产物推断，尚未走锁稿门；绝不表示已定稿 */
  inferred?: boolean
  /** 阶段版本号：后端可能给数字或字符串，锁定动作原样带回 */
  version: number | string
  failure_flags: string[]
  upstream_ready: boolean
  [key: string]: unknown
}

export interface ScriptPipelineBible {
  status: string
  valid: boolean
  errors: string[]
  digest: string
  [key: string]: unknown
}

export interface ScriptPipelineLedgers {
  events: number
  hooks: number
  open_hooks: number
  recorded_episodes: number[]
  paths: Record<string, unknown>
  [key: string]: unknown
}

export interface ScriptPipelineIssue {
  level: string
  code: string
  message: string
  ep?: number
  [key: string]: unknown
}

export interface ScriptPipelineRepairAction {
  action: string
  detail: string
  [key: string]: unknown
}

export interface ScriptPipelineStagedRepair {
  needs_replan: boolean
  actions: ScriptPipelineRepairAction[]
  suggested_episode_count: number
  message: string
  [key: string]: unknown
}

export interface ScriptPipelinePlan {
  contract_version: string
  episode_count: number
  staged_issues: ScriptPipelineIssue[]
  staged_repair: ScriptPipelineStagedRepair
  [key: string]: unknown
}

export interface ScriptPipelineSummary {
  total: number
  fail: number
  warn: number
  info: number
  can_lock: boolean
  anti_praise_blocked: boolean
  [key: string]: unknown
}

export interface ScriptPipelineFinding {
  id: string
  perspective: string
  level: string
  code: string
  message: string
  evidence: string
  suggestion: string
  [key: string]: unknown
}

export interface ScriptPipelineReview {
  ep: number
  status: string
  summary: ScriptPipelineSummary
  findings: ScriptPipelineFinding[]
  decisions: Array<Record<string, unknown>>
  digest: string
  [key: string]: unknown
}

export interface ScriptPipelineView {
  ok: boolean
  schema_version: number
  mode: string
  episode_count_mode: string
  stages: ScriptPipelineStage[]
  /** 各阶段在磁盘上是否有真实产物（与锁稿状态分开，不混为一谈） */
  evidence?: Record<string, boolean>
  inferred_count?: number
  evidence_note?: string
  bible: ScriptPipelineBible
  ledgers: ScriptPipelineLedgers
  plan: ScriptPipelinePlan
  review: ScriptPipelineReview
  [key: string]: unknown
}

/** POST /api/script/pipeline 的 action 枚举（后端冻结） */
export type ScriptPipelineAction =
  | "stage_status"
  | "gate"
  | "stale"
  | "bible_build"
  | "bible_lock"
  | "ledger_sync"

/** 动作请求体：project + action 是必填，其余字段按 action 需要带 */
export interface ScriptPipelineActionPayload {
  project?: string
  action: ScriptPipelineAction
  stage?: string
  status?: string
  version?: number | string
  failure_flags?: string[]
  ep?: number
  decision?: "approve" | "revise" | "waive"
  note?: string
  [key: string]: unknown
}

/** 成功 200 带 ok:true；失败 422 由 requestJson 抛 ApiError，这里只兜 200 内的 ok:false */
export interface ScriptPipelineActionResult {
  ok: boolean
  error?: string
  errors?: string[]
  [key: string]: unknown
}

/** 后端已收到并明确拒绝（非 2xx 或非 SSE），原因可读，不是服务没起来 */
export class StudioRequestRejectedError extends Error {
  readonly status: number
  readonly stage: string

  constructor(message: string, status: number, stage: string) {
    super(message)
    this.name = 'StudioRequestRejectedError'
    this.status = status
    this.stage = stage
  }
}

export function isRequestRejected(error: unknown): error is StudioRequestRejectedError {
  return error instanceof StudioRequestRejectedError
}

/** SSE 空闲看门狗默认阈值：3 分钟一帧都没收到就停止等待 */
const SSE_IDLE_TIMEOUT_MS = 180_000

/** 规划 job 事件流：任务是分钟级排期，空闲阈值放宽到 10 分钟 */
const PLAN_JOB_IDLE_TIMEOUT_MS = 600_000

/**
 * 按意见精修的空闲阈值：8 分钟。
 * 精修是深读任务（原文切片 + 剧本全文 + 出处台账），模型在吐出第一个字节前
 * 可能长时间静默；沿用写剧本的 3 分钟会在正常等待里误判成「连接已死」。
 */
const REFINE_IDLE_TIMEOUT_MS = 480_000

/**
 * 把空闲阈值写成人话：分钟级写「N 分钟」，秒级写「N 秒」，毫秒级写「N 毫秒」，
 * 免得太短的阈值在提示里显示成「0 分钟」。
 */
function describeIdleWait(ms: number): string {
  if (ms >= 60_000) return `${Math.round(ms / 60_000)} 分钟`
  if (ms >= 1_000) return `${Math.round(ms / 1_000)} 秒`
  return `${Math.max(1, Math.round(ms))} 毫秒`
}

/** 空闲超时确认放弃时交给调用方的事实（只有它真的知道，读帧器不替它补值） */
export interface StreamIdleTimeoutNotice {
  /**
   * 流内事件回传的 request_id（优先 `request_started`）；整条流都没回传时为 null。
   *
   * 这里只做「如实上报」，绝不补值：调用方拿不到就必须跳过服务端取消，
   * 伪造一个 id 只会换来一次 400 和一条看起来成功过的假提示。
   */
  requestId: string | null
}

/**
 * SSE 流的统一读帧器（全站唯一一份，四个流式端点共用）：
 * - 按 `\r?\n\r?\n` 切帧，解析 event / data 行，逐帧交给 process 回调；
 * - EOF 后把残留 buffer 兜底派发——最后一帧没有空行收尾也能收到（不丢尾帧）；
 * - process 返回 true 表示流已结算（done / cancelled），读循环立即停止；
 * - process 抛错原样上抛，finally 里取消 reader 并清掉看门狗定时器。
 *
 * requireSettled=false 用于开放式事件订阅（如规划 job 事件流）：
 * 服务端可能在任意时刻收流，EOF 不算错误。
 *
 * idleTimeoutMs 是**空闲看门狗**，不是业务超时：它限制的是「两次收到数据之间」的等待，
 * 收到任何一帧就重新计时。服务端如果不关连接也不再发帧，reader.read() 会永久挂起，
 * 上层的 while (!settled) 就永远不退出（页面永远停在 running，互斥锁也不释放）。
 * 超时后取消读端并**按失败上抛**——绝不静默 return，否则上层会把一次没结算的流当成成功。
 * `<= 0` 或 `Infinity` 表示不启用该保护。
 *
 * onIdleTimeout 是「本地已放弃」这条路径唯一的对外钩子：读帧器自己不知道剧目与取消地址，
 * 由调用方在这里把取消真正送到服务端；它不是结算，不改变上面那条超时错误的抛出。
 *
 * 导出是为了让独立探针/单测能直接验证读帧与空闲超时行为；业务代码一律走下方封装。
 */
export async function consumeSseStream(
  response: Response,
  process: (event: string, data: Record<string, unknown>) => boolean,
  interruptText: string,
  options: {
    requireSettled?: boolean
    idleTimeoutMs?: number
    /** 空闲超时确认放弃时同步回调一次（在抛错之前）；抛错会被吞掉，不影响超时错误 */
    onIdleTimeout?: (notice: StreamIdleTimeoutNotice) => void
  } = {},
): Promise<void> {
  const requireSettled = options.requireSettled ?? true
  const idleTimeoutMs = options.idleTimeoutMs ?? SSE_IDLE_TIMEOUT_MS
  if (!response.body) throw new Error(interruptText)
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let settled = false
  /** 流内回传过的 request_id：优先 request_started，其次第一个非空值 */
  let streamRequestId: string | null = null

  // 看门狗状态：一次 read 与一个定时器竞速，谁先到谁说了算；收到帧就重新计时。
  const watchdogEnabled = Number.isFinite(idleTimeoutMs) && idleTimeoutMs > 0
  let idleTimer: ReturnType<typeof setTimeout> | undefined
  let idleTimedOut = false

  const clearIdleTimer = () => {
    if (idleTimer !== undefined) {
      clearTimeout(idleTimer)
      idleTimer = undefined
    }
  }

  const armIdleTimer = () => {
    if (!watchdogEnabled) return
    clearIdleTimer()
    idleTimer = setTimeout(() => {
      idleTimer = undefined
      idleTimedOut = true
      // 先通知调用方（真正向服务端发取消的是它），再取消读端：
      // 通知本身必须是短超时 + 失败静默，绝不能把已经等不下去的页面再卡一次，
      // 也绝不能改变下面马上要抛出的那条超时错误。
      try {
        options.onIdleTimeout?.({ requestId: streamRequestId })
      } catch {
        // 旁路通知失败，不影响「已放弃等待」这个结论
      }
      // 取消读端会让挂起的 reader.read() 以 done:true 收尾，读循环随即跳出并上抛超时错误
      void reader.cancel().catch(() => undefined)
    }, idleTimeoutMs)
  }

  const idleTimeoutText = () =>
    `连接超过 ${describeIdleWait(idleTimeoutMs)}没有收到任何数据，已停止等待。`
    + '如果后台其实已经完成，刷新页面就能看到结果。'

  const dispatch = (frame: string) => {
    let event = 'message'
    const data: string[] = []
    for (const line of frame.split(/\r?\n/)) {
      if (line.startsWith('event:')) event = line.slice(6).trim()
      else if (line.startsWith('data:')) data.push(line.slice(5).trimStart())
    }
    if (data.length === 0) return
    const parsed = JSON.parse(data.join('\n')) as Record<string, unknown>
    // 只记录服务端真的回传过的 id：request_started 优先，其它事件只补第一个非空值
    const echoed = typeof parsed.request_id === 'string' ? parsed.request_id.trim() : ''
    if (echoed && (streamRequestId === null || event === 'request_started')) streamRequestId = echoed
    // 每一帧都落一笔流内活性：任务卡片的「无新进展」判定据此区分「模型在吐字」与「真的没数据了」
    recordStreamActivity(echoed || streamRequestId)
    if (process(event, parsed)) settled = true
  }

  try {
    while (!settled) {
      armIdleTimer()
      const { value, done } = await reader.read()
      clearIdleTimer()
      // 超时引发的 cancel 也会让 read 以 done 收尾，必须在这里拦住，不能当成正常 EOF
      if (idleTimedOut) throw new Error(idleTimeoutText())
      buffer += decoder.decode(value, { stream: !done })
      let boundary = buffer.search(/\r?\n\r?\n/)
      while (boundary >= 0) {
        const separator = buffer.slice(boundary).match(/^\r?\n\r?\n/)?.[0] || '\n\n'
        dispatch(buffer.slice(0, boundary))
        buffer = buffer.slice(boundary + separator.length)
        if (settled) break
        boundary = buffer.search(/\r?\n\r?\n/)
      }
      if (done || settled) break
    }
    if (!settled && buffer.trim()) dispatch(buffer)
    if (!settled && requireSettled) throw new Error(interruptText)
  } finally {
    clearIdleTimer()
    await reader.cancel().catch(() => undefined)
  }
}

/** 从请求体里取剧目标识：所有流式端点的 payload 都把剧目放在 `project` 上 */
function projectOfPayload(payload: unknown): string {
  const record =
    typeof payload === 'object' && payload !== null && !Array.isArray(payload)
      ? (payload as Record<string, unknown>)
      : {}
  const value = record.project
  return typeof value === 'string' ? value : ''
}

/**
 * 空闲超时（前端放弃等待）时的收尾：通知服务端取消这次模型调用。
 *
 * 这是「前端已放弃、服务端还在跑」这个孤儿任务的唯一解药：不通知的话，
 * 服务端会一直占着该集的生成锁，用户点「重试这一集」只会撞 409「该集正在生成」。
 *
 * 边界：
 * - 用户主动取消已经发过一次取消信号的，这里不重复发；
 * - request_id 优先取流内回传值，退化为本次请求真正发出去的那个 id，两者都没有就跳过并上报；
 * - 只发不等待（短超时、失败静默），不阻塞读循环，也不改变随后抛出的超时错误。
 */
function abandonServerRequestOnIdle(
  request: LLMRequestOptions | undefined,
  project: string,
): (notice: StreamIdleTimeoutNotice) => void {
  return (notice) => {
    if (!request) return
    // 主动取消 / 已 abort 的路径由 useLLMOperation.cancel 负责，这里再来一次就是重复取消
    if (request.isCancellationConfirmed?.()) return

    const requestId = resolveIdleAbandonRequestId(notice.requestId, request.requestId)
    if (!requestId) {
      request.onIdleAbandon?.('skipped')
      return
    }
    request.onIdleAbandon?.('notified')
    void notifyCancellationAfterIdleTimeout({
      url: `${API_BASE}/llm/cancel`,
      requestId,
      project,
      onOutcome: (outcome) => request.onIdleAbandon?.(outcome),
    })
  }
}

async function postStudioStream<T>(
  path: string,
  payload: unknown,
  onEvent: (event: string, data: StudioStreamEvent & Record<string, unknown>) => void,
  request?: LLMRequestOptions,
  // 长任务（写剧本 / 分镜）默认走 180 秒空闲阈值；需要更久就显式传更大的值
  options: { idleTimeoutMs?: number } = {},
): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(request
      ? { ...(payload as Record<string, unknown>), request_id: request.requestId }
      : payload),
    signal: request?.signal,
  })
  const contentType = response.headers.get('content-type') || ''
  if (!response.ok || !contentType.includes('text/event-stream') || !response.body) {
    const result = await response.json().catch(() => ({}))
    const details = [
      ...(Array.isArray(result?.diagnostics?.errors) ? result.diagnostics.errors : []),
      ...(Array.isArray(result?.issues) ? result.issues : []),
    ].slice(0, 6)
    const reason = String(result.error || `流式请求失败（HTTP ${response.status}）`)
    // 后端 error 里常常已带同一批诊断，再拼一次会让提示重复两遍
    const suffix = details.length && !reason.includes(String(details[0])) ? `：${details.join('；')}` : ''
    throw new StudioRequestRejectedError(
      reason + suffix,
      response.status,
      String(result.stage || ''),
    )
  }

  // 契约说明（C-STREAM-CONTRACT@1）：done / error / cancelled 的 payload 都会作为
  // 返回值交回调用方——error 事件不抛错，成败判定由调用方按事件语义收尾
  // （写剧本看 reducer 的 failed 相位，分镜看 issues 捕获）。cancelled 单独抛取消错误。
  let finalData: T | undefined
  let cancelled = false

  await consumeSseStream(
    response,
    (event, parsed) => {
      if (request?.isCancellationConfirmed?.() && event !== 'cancelled') return false
      onEvent(event, parsed as StudioStreamEvent & Record<string, unknown>)
      if (event === 'cancelled') cancelled = true
      if (event === 'done' || event === 'error' || event === 'cancelled') {
        finalData = parsed as T
        return true
      }
      return false
    },
    '流式响应中断，尚未收到完成事件',
    {
      ...options,
      // 写剧本 / 分镜的唯一流式入口：放弃等待时必须把取消送到服务端，否则该集生成锁不会释放
      onIdleTimeout: abandonServerRequestOnIdle(request, projectOfPayload(payload)),
    },
  )

  if (cancelled || (finalData as Record<string, unknown> | undefined)?.cancelled) {
    throw new LLMRequestCancelledError(true)
  }
  return finalData as T
}

/** 从失败响应体取一句可读原因；后端带逐条原因时一并拼上（与其它流式接口同口径） */
function extractFailureText(body: unknown, status: number): string {
  const record =
    typeof body === "object" && body !== null && !Array.isArray(body)
      ? (body as Record<string, unknown>)
      : {}
  const details = Array.isArray(record.issues)
    ? record.issues.filter((item): item is string => typeof item === "string")
    : []
  const reason =
    typeof record.error === "string" && record.error.trim()
      ? record.error
      : typeof record.message === "string" && record.message.trim()
        ? record.message
        : `提取资产清单失败（HTTP ${status}）`
  return details.length > 0 && !reason.includes(details[0])
    ? `${reason}：${details.slice(0, 6).join("；")}`
    : reason
}

/**
 * 资产清单的流式提取。
 *
 * 事件顺序由后端冻结：request_started → thinking* → text* → request_finished → done；
 * 用户取消时后端以 cancelled 收尾（带已保留的降级清单），不再发 done。
 * 这里只负责读帧与分发：过程内容原样交给调用方，最终清单以 done/cancelled 的 payload 为准；
 * error 事件按 ApiError 交回，`describeRequestError` 能直接给出后端原话。
 *
 * request 与其它流式接口同一套来源（useLLMOperation 生成 request_id 与 AbortSignal），
 * 带上它服务端才能把「停止」落到这次调用上。
 *
 * force 只用于「重新提取」：跳过服务端缓存、照常调用模型。服务端单集分支本来就读
 * `body.force`，这里带上它，单集路径才有与多集一致的「显式重跑」语义。
 */
async function streamAssetExtractFlow(
  dramaPath: string | undefined,
  ep: number,
  handlers: AssetExtractHandlers,
  request?: LLMRequestOptions,
  force: boolean = false,
): Promise<AssetExtractResult> {
  const response = await fetch(`${API_BASE}/assets/list/extract`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({
      project: dramaPath,
      ep,
      ...(request ? { request_id: request.requestId } : {}),
      // 只有显式要求重跑时才带这个键：旧调用的请求体逐字不变
      ...(force ? { force: true } : {}),
    }),
    signal: request?.signal,
  })
  const contentType = response.headers.get("content-type") || ""
  if (!response.ok || !contentType.includes("text/event-stream") || !response.body) {
    const body: unknown = await response.json().catch(() => ({}))
    throw new ApiError(extractFailureText(body, response.status), response.status, body)
  }

  let payload: AssetListResponse | null = null
  let cancelled = false

  await consumeSseStream(
    response,
    (event, parsed) => {
      handlers.onEvent?.(event, parsed)
      if (event === "done") {
        const value = parsed.payload
        if (typeof value !== "object" || value === null || Array.isArray(value)) {
          throw new Error("提取结束，但没有收到资产清单")
        }
        payload = value as AssetListResponse
        return true
      }
      if (event === "cancelled") {
        // 用户主动停止：后端用降级清单收尾，这不算失败，也不当成中断
        const value = parsed.payload
        if (typeof value === "object" && value !== null && !Array.isArray(value)) {
          payload = value as AssetListResponse
        }
        cancelled = true
        return true
      }
      if (event === "error") {
        throw new ApiError(extractFailureText(parsed, response.status), response.status, parsed)
      }
      return false
    },
    "提取过程中断，还没收到资产清单",
    // 清单提取也是一次文字模型调用：空闲放弃时同样要把取消送到服务端
    { onIdleTimeout: abandonServerRequestOnIdle(request, dramaPath || "") },
  )
  return { payload, cancelled }
}

/**
 * done / cancelled 的 payload → 多集结果。
 *
 * 只认契约里必须存在的两个形状（episodes 是数组、summary 是对象）；
 * 形状不对返回 null，由调用点按「没收到清单」处理，不猜、不补字段。
 */
function assetExtractManyPayloadOf(
  value: unknown,
  cancelled: boolean,
): AssetExtractManyResult | null {
  const record =
    typeof value === "object" && value !== null && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : null
  if (!record || !Array.isArray(record.episodes)) return null
  const summary = record.summary
  if (typeof summary !== "object" || summary === null || Array.isArray(summary)) return null
  return {
    episodes: record.episodes as AssetExtractEpisodeResult[],
    summary: summary as AssetExtractSummary,
    cancelled: cancelled || record.cancelled === true,
  }
}

/**
 * 多集资产提取的流式消费（C-ASSET-MULTI@1）。
 *
 * 一个请求覆盖 N 集：每个事件都带 ep / index / total，阶段用 phase 区分清单与提示词。
 * 这里只读帧、把事件原样交给调用方、收集 done / cancelled 的 episodes + summary；
 * 非 2xx / 非事件流 / error 事件一律抛 ApiError，页面按单集同一套错误处理。
 * 单集路径（streamAssetExtractFlow）与解析逐字不动。
 */
async function streamAssetExtractManyFlow(
  dramaPath: string | undefined,
  eps: number[],
  handlers: AssetExtractHandlers,
  request?: LLMRequestOptions,
  force: boolean = false,
): Promise<AssetExtractManyResult> {
  const response = await fetch(`${API_BASE}/assets/list/extract`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({
      project: dramaPath,
      eps,
      ...(force ? { force: true } : {}),
      ...(request ? { request_id: request.requestId } : {}),
    }),
    signal: request?.signal,
  })
  const contentType = response.headers.get("content-type") || ""
  if (!response.ok || !contentType.includes("text/event-stream") || !response.body) {
    const body: unknown = await response.json().catch(() => ({}))
    throw new ApiError(extractFailureText(body, response.status), response.status, body)
  }

  // 用 ref 承载结算结果：读帧回调里的赋值不参与 TS 的控制流收窄
  const resultRef: { current: AssetExtractManyResult | null } = { current: null }

  await consumeSseStream(
    response,
    (event, parsed) => {
      handlers.onEvent?.(event, parsed)
      if (event === "done") {
        const settled = assetExtractManyPayloadOf(parsed.payload, false)
        if (!settled) throw new Error("提取结束，但没有收到资产清单")
        resultRef.current = settled
        return true
      }
      if (event === "cancelled") {
        // 用户主动停止：后端用已完成集 + 汇总收尾，这不算失败，也不当成中断
        const settled = assetExtractManyPayloadOf(parsed.payload, true)
        if (!settled) throw new Error("提取已停止，但没有收到已完成的集")
        resultRef.current = settled
        return true
      }
      if (event === "error") {
        throw new ApiError(extractFailureText(parsed, response.status), response.status, parsed)
      }
      return false
    },
    "提取过程中断，还没收到资产清单",
    // 多集提取与单集同一套边界：空闲放弃时通知服务端，避免提取任务变孤儿
    { onIdleTimeout: abandonServerRequestOnIdle(request, dramaPath || "") },
  )
  // requireSettled 模式下走到这里必然已结算（done / cancelled 二选一）
  return resultRef.current as AssetExtractManyResult
}

export const api = {
  // 1. 剧目管理
  async getDramas(signal?: AbortSignal): Promise<{ ok: boolean; dramas: DramaInfo[]; active: DramaInfo }> {
    return read('/dramas/list', signal)
  },

  async switchDrama(path: string): Promise<{ ok: boolean; active_path: string; message?: string; error?: string }> {
    return write('/dramas/switch', { path, project: path })
  },

  async createDrama(data: { name: string; novel_text: string }) {
    return write('/dramas/create', data)
  },

  /** 批量删除：confirm_count 是防误删闸门，与服务端所选数量不一致时整体 422 */
  async deleteDramas(paths: string[], confirmCount: number): Promise<DramaDeleteResult> {
    return write('/dramas/delete', { paths, confirm_count: confirmCount })
  },

  async restoreDrama(trashId: string): Promise<{ ok: boolean; path?: string; message?: string; error?: string }> {
    return write('/dramas/restore', { trash_id: trashId })
  },



  async uploadNovel(file: File, project: string, mode: "replace" | "append"): Promise<NovelUploadResponse> {
    const body = new FormData()
    body.append("file", file)
    body.append("project", project)
    body.append("mode", mode)
    // FormData 由浏览器自设 multipart 边界，不能带 Content-Type
    return requestJson<NovelUploadResponse>(`${API_BASE}/novel/upload`, { method: "POST", body })
  },

  /** 阶段 / 锁 / 产物 / 门禁的唯一真源；前端阶段条与锁面板只读它 */
  async getManifest(project?: string, ep?: number, chapter?: number): Promise<PipelineManifest> {
    const q = new URLSearchParams()
    if (project) q.set('project', project)
    if (ep) q.set('ep', String(ep))
    if (chapter) q.set('chapter', String(chapter))
    const suffix = q.toString() ? `?${q.toString()}` : ''
    return read<PipelineManifest>(`/pipeline/manifest${suffix}`)
  },





  











  async getEpisodePlan(dramaPath?: string): Promise<EpisodePlanResponse> {
    const q = dramaPath ? `?project=${encodeURIComponent(dramaPath)}` : ''
    return read<EpisodePlanResponse>(`/episode-plan${q}`)
  },

  /** 单集原文切片（只读）：由后端按计划现算，不落盘、不调模型；同一计划下幂等 */
  async getEpisodeSource(dramaPath: string | undefined, ep: number): Promise<EpisodeSourceResponse> {
    const q = new URLSearchParams({ ep: String(ep) })
    if (dramaPath) q.set('project', dramaPath)
    return read<EpisodeSourceResponse>(`/episode-plan/source?${q.toString()}`)
  },

  /** 导出分集规划提示词：与后台任务共用同一套 messages，按批返回 */
  async exportEpisodePlanMessages(payload: {
    dramaPath: string
    batch?: number
    targetSeconds?: number
  }): Promise<ExternalPlanExport> {
    const q = new URLSearchParams({ project: payload.dramaPath })
    if (payload.batch) q.set('batch', String(payload.batch))
    if (payload.targetSeconds) q.set('target_seconds', String(payload.targetSeconds))
    return read<ExternalPlanExport>(`/episode-plan/export-messages?${q.toString()}`)
  },

  /** 导入外部分集计划：raw 原样上交，剥围栏/尾逗号与定位报错都在后端 */
  async importEpisodePlan(dramaPath: string, raw: string): Promise<ExternalImportResult> {
    return write<ExternalImportResult>('/episode-plan/save', { project: dramaPath, raw })
  },

  async createEpisodePlanJob(payload: {
    text?: string
    target_seconds?: number
    scope?: "all" | "unplanned"
    model?: string
    reasoning_profile?: "deep" | "standard" | "auto"
    /** 分集规划改编模式：faithful=忠实转写 / adapted=戏剧改编；缺省或未知值后端回退 adapted */
    mode?: "faithful" | "adapted"
    dramaPath?: string
    /** 用户指定的总集数（正整数）；缺省表示按剧情自然断点智能推荐 */
    episode_count?: number
    /** 容量冲突审计后的二次确认：超出容量区间仍按自定义集数执行 */
    confirm_capacity_override?: boolean
  }): Promise<{ ok: boolean; job?: EpisodePlanJob; error?: string }> {
    return write('/episode-plan/jobs', { ...payload, project: payload.dramaPath })
  },



  async cancelEpisodePlanJob(jobId: string, dramaPath: string) {
    return write(`/episode-plan/jobs/${encodeURIComponent(jobId)}/cancel`, { project: dramaPath })
  },

  async streamEpisodePlanJob(jobId: string, dramaPath: string, after: number,
                             onEvent: (event: string, data: Record<string, unknown>) => void,
                             signal?: AbortSignal): Promise<void> {
    const q = new URLSearchParams({ project: dramaPath, after: String(after) })
    const response = await fetch(`${API_BASE}/episode-plan/jobs/${encodeURIComponent(jobId)}/events?${q}`, {
      headers: { Accept: "text/event-stream", "Last-Event-ID": String(after) },
      cache: "no-store", signal,
    })
    const contentType = response.headers.get("content-type") || ""
    if (!response.ok || !contentType.includes("text/event-stream")) {
      // 错误体里带后端原话（issues / error），比泛化的 HTTP 状态码可读
      const body: unknown = await response.json().catch(() => ({}))
      throw new ApiError(extractFailureText(body, response.status), response.status, body)
    }
    // 开放式事件订阅：服务端在任务收尾时关流，EOF 不算错误（requireSettled=false）；
    // 尾帧兜底派发保证 job_failed / plan_saved 这类终止事件在没有空行收尾时也不丢。
    // 空闲阈值放宽到 10 分钟：排期是分钟级长任务，但同样不能被「不关连接」永远挂住。
    await consumeSseStream(
      response,
      (event, data) => {
        onEvent(event, data)
        return false
      },
      "规划事件连接中断",
      { requireSettled: false, idleTimeoutMs: PLAN_JOB_IDLE_TIMEOUT_MS },
    )
  },



  async initDramaPipelineStream(
    payload: {
      name: string
      novel_text: string
      /** 画风可选：没选画风就整组不传（写剧本不拦画风） */
      style_base?: string
      style_group?: string
      seam_strategy: string
      ep: number
      dramaPath?: string
      novel_mode?: 'single' | 'full' | 'auto'
      selected_chapter?: number
      selected_chapters?: number[]
      plan_id?: string
      plan_revision?: number
      episode_id?: string
      source_spans?: import('@/types').EpisodeSourceSpan[]
      novel_is_explicit?: boolean
      /** 这一集的目标时长（来自分集卡的 target_seconds）；缺省时后端回退全局默认 */
      target_duration?: number
      /** 用户已确认「按实际集数继续」：只在确认后才传 true */
      confirm_episode_count_mismatch?: boolean
    },
    onEvent: (event: string, data: StudioStreamEvent & Record<string, unknown>) => void,
    request?: LLMRequestOptions,
  ) {
    return postStudioStream<StudioGenerationResponse>('/drama/initialize/stream', {
      ...payload,
      project: payload.dramaPath,
    }, onEvent, request)
  },


  async generateStoryboardStream(
    ep: number,
    scriptContent: string,
    dramaPath: string | undefined,
    onEvent: (event: string, data: StudioStreamEvent & Record<string, unknown>) => void,
    request?: LLMRequestOptions,
    options?: { acknowledgeUnregistered?: boolean; scenePlanHash?: string },
  ) {
    return postStudioStream<StudioGenerationResponse>('/drama/storyboard/stream', {
      ep, script_content: scriptContent, project: dramaPath,
      // 用户确认「未登记也要出分镜」时才附加该键；否则不传，旧请求体逐字不变
      ...(options?.acknowledgeUnregistered ? { acknowledge_unregistered: true } : {}),
      // 分场确认：带上「用户确认过的那一版清单」指纹，后端据此判断是否需要重新确认
      ...(options?.scenePlanHash ? { scene_plan_hash: options.scenePlanHash } : {}),
    }, onEvent, request)
  },


  /* ------------------------------------------------------------------ *
   * 资产清单（C-ASSET-LIST@1 (d)）
   *
   * 清单是分镜的前置步骤：先提取 / 编辑 / 锁定，再出分镜。
   * 五个接口都带 project 与 ep；成功响应统一带 revision。
   * 提取会做一次文字模型调用，所以走 llmWrite（参与大模型互斥与取消）。
   * ------------------------------------------------------------------ */

  async getAssetList(dramaPath: string | undefined, ep: number): Promise<AssetListResponse> {
    const q = new URLSearchParams({ ep: String(ep) })
    if (dramaPath) q.set('project', dramaPath)
    return read<AssetListResponse>(`/assets/list?${q.toString()}`)
  },


  /**
   * 流式提取资产清单：同一次模型调用，过程中把「开始 / 思考 / 正文 / 收尾」
   * 交给调用方展示；done 与 cancelled 都 resolve（cancelled 时 payload 是已保留的部分）。
   * request 与其它流式接口同源：带 request_id 才能让「停止」真正落到服务端。
   */
  async streamAssetExtract(
    dramaPath: string | undefined,
    ep: number,
    handlers: AssetExtractHandlers = {},
    request?: LLMRequestOptions,
    force: boolean = false,
  ): Promise<AssetExtractResult> {
    return streamAssetExtractFlow(dramaPath, ep, handlers, request, force)
  },

  /**
   * 多集提取：一次请求覆盖全部待提集，事件带 ep / index / total 与 phase。
   * 与单集方法共用互斥与取消（同一个 request_id），页面只订阅一次。
   */
  async streamAssetExtractMany(
    dramaPath: string | undefined,
    eps: number[],
    handlers: AssetExtractHandlers = {},
    request?: LLMRequestOptions,
    force: boolean = false,
  ): Promise<AssetExtractManyResult> {
    return streamAssetExtractManyFlow(dramaPath, eps, handlers, request, force)
  },

  async updateAssetList(
    dramaPath: string | undefined,
    ep: number,
    items: AssetUpdateItem[],
  ): Promise<AssetListResponse> {
    return write<AssetListResponse>('/assets/list/update', { project: dramaPath, ep, items })
  },

  async lockAssetList(dramaPath: string | undefined, ep: number): Promise<AssetListResponse> {
    return write<AssetListResponse>('/assets/list/lock', { project: dramaPath, ep })
  },

  async unlockAssetList(dramaPath: string | undefined, ep: number): Promise<AssetListResponse> {
    return write<AssetListResponse>('/assets/list/unlock', { project: dramaPath, ep })
  },




  async generateAssetImage(body: {
    code: string
    prompt?: string
    view?: string
    project?: string
    batch_index?: number
    batch_total?: number
    confirm_token?: string
  }) {
    return write('/assets/generate-image', { ...body, drama: body.project })
  },

  async uploadAssetImage(project: string, code: string, dataUrl: string, subType = "master"): Promise<{ ok: boolean; url?: string; error?: string }> {
    return write('/assets/upload-replace', { project, code, data_url: dataUrl, sub_type: subType })
  },

  /** 资产三栏提示词写入真源（assets/*.md）：master_prompt / four_panel_prompt / character_spec_prompt */
  async updateAssetPrompt(body: {
    project?: string
    drama?: string
    code: string
    name?: string
    master_prompt?: string
    four_panel_prompt?: string
    character_spec_prompt?: string
    prompt?: string
  }): Promise<AssetPromptUpdateResponse> {
    return write<AssetPromptUpdateResponse>('/assets/update_prompt', {
      ...body,
      project: body.project || body.drama,
    })
  },

  /** 调用大模型补齐或重算资产三位一体提示词（母图/四格板/外观锁） */
  async generateAssetPrompt(body: {
    project?: string
    drama?: string
    code?: string
    name?: string
    kind?: string
    target_field?: string
    instruction?: string
    batch?: boolean
  }): Promise<AssetPromptGenerateResponse> {
    return write<AssetPromptGenerateResponse>('/assets/generate-prompt', {
      ...body,
      project: body.project || body.drama,
    })
  },





  /** 视频提示词三态：ep 缺省时返回该剧目全部已分集的集，drama 缺省时由后端取当前剧目 */
  async getPromptsStatus(ep?: number, dramaPath?: string): Promise<PromptsStatusResponse> {
    const params: string[] = []
    if (typeof ep === 'number' && Number.isFinite(ep)) params.push(`ep=${Math.trunc(ep)}`)
    if (dramaPath) params.push(`drama=${encodeURIComponent(dramaPath)}`)
    const query = params.length > 0 ? `?${params.join('&')}` : ''
    return read<PromptsStatusResponse>(`/storyboard/prompts-status${query}`)
  },

  /** 编译前只读预检：不写任何产物、不调用模型，阻断项与说明原样返回给页面展示 */
  async preflightPrompts(ep: number, dramaPath?: string): Promise<PromptsPreflightResponse> {
    return write<PromptsPreflightResponse>('/storyboard/preflight-prompts', { ep, drama: dramaPath })
  },

  /** 分镜 tab 统一视图：剧本/模型/提示词/锁一次读取，前端不再自行拼状态 */
  async getStoryboardView(ep: number, dramaPath?: string): Promise<StoryboardView> {
    const params = new URLSearchParams({ ep: String(ep) })
    if (dramaPath) params.set('project', dramaPath)
    return read<StoryboardView>(`/storyboard/view?${params.toString()}`)
  },

  /** 显式付费补全：只补缺项，不编译；失败保留 ApiError.body 中的部分保存结果。 */
  async completeStoryboard(
    ep: number,
    dramaPath: string,
    request?: LLMRequestOptions,
  ): Promise<StoryboardCompletionResponse> {
    return llmWrite<StoryboardCompletionResponse>(
      '/storyboard/regenerate-episode-h3',
      { ep, drama: dramaPath, complete_only: true },
      request,
    )
  },

  /** 逐段提示词：每段一条可直接投喂 H3 的完整 prompt（含时长、镜数、参考图） */
  async h3Segments(ep: number, dramaPath?: string): Promise<H3SegmentsResponse> {
    const params = new URLSearchParams({ ep: String(ep) })
    if (dramaPath) params.set('drama', dramaPath)
    return read(`/storyboard/h3-segments?${params.toString()}`)
  },

  exportSegmentAssetsUrl(ep: number, segmentId: number, project?: string): string {
    const params = new URLSearchParams({ ep: String(ep), segment_id: String(segmentId) })
    if (project) params.set('project', project)
    return `${API_BASE}/storyboard/export-segment-assets?${params.toString()}`
  },

  async getSegmentAssets(ep: number, segmentId: number, project?: string): Promise<{ ok: boolean; ref_images?: any[]; error?: string }> {
    const params = new URLSearchParams({ ep: String(ep), segment_id: String(segmentId) })
    if (project) params.set('project', project)
    return read(`/storyboard/segment-assets?${params.toString()}`)
  },

  async importSegmentVideo(project: string, ep: number, segmentId: number, file: File): Promise<{ ok: boolean; video_url?: string; target_file?: string; message?: string; error?: string }> {
    const body = new FormData()
    body.append("file", file)
    body.append("project", project)
    body.append("ep", String(ep))
    body.append("segment_id", String(segmentId))
    return requestJson(`${API_BASE}/video/import-segment`, { method: "POST", body })
  },

  async updateSegmentPrompt(body: { ep: number; segment_id: number; prompt: string; track?: "h3" | "seedance"; project?: string }): Promise<{ ok: boolean; message?: string; segments?: H3SegmentPayload[]; error?: string }> {
    return write('/storyboard/update-segment-prompt', body)
  },

  /** 分镜卡字段保存（即梦式：改中文卡 → 真源更新 → 该段自动重编译）。 */
  async updateSegmentCard(body: {
    ep: number
    segment_id: number
    summary_cn?: string
    soundscape_cn?: string
    music_cn?: string
    subjects?: Array<{ slot: number; code: string; name?: string }>
    shots?: Array<{ no: number; size?: string; move?: string; dur_sec?: number; action_cn?: string; dialogue?: Array<{ speaker: string; speaker_code?: string | null; mode: string; emotion?: string; line: string }> }>
    force_clear_override?: boolean
    project?: string
  }): Promise<{ ok: boolean; needs_override_clear?: boolean; message?: string; recompiled?: boolean; issues?: string[]; segments?: H3SegmentPayload[]; error?: string }> {
    return write('/storyboard/update-segment-card', body)
  },

  async regenerateSegment(body: { ep: number; segment_id: number; project?: string }): Promise<{ ok: boolean; message?: string; segment?: H3SegmentPayload; segments?: H3SegmentPayload[]; thinking?: string; prompt?: string; error?: string }> {
    return write('/storyboard/regenerate-segment', body)
  },

  async streamRegenerateSegment(
    body: { ep: number; segment_id: number; project?: string },
    onEvent: (event: string, data: Record<string, any>) => void,
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; message?: string; segment?: H3SegmentPayload; segments?: H3SegmentPayload[]; thinking?: string; prompt?: string; error?: string }> {
    const response = await fetch(`${API_BASE}/storyboard/regenerate-segment/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify(body),
      signal,
    })

    if (!response.ok || !response.body) {
      const errJson = await response.json().catch(() => ({}))
      throw new Error(errJson.error || errJson.message || `请求失败 (HTTP ${response.status})`)
    }

    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    let finalResult: any = { ok: false }

    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const blocks = buffer.split('\n\n')
      buffer = blocks.pop() || ''

      for (const block of blocks) {
        if (!block.trim()) continue
        let eventName = 'message'
        let eventDataStr = ''
        for (const line of block.split('\n')) {
          if (line.startsWith('event:')) {
            eventName = line.slice(6).trim()
          } else if (line.startsWith('data:')) {
            eventDataStr = line.slice(5).trim()
          }
        }
        if (eventDataStr) {
          try {
            const dataObj = JSON.parse(eventDataStr)
            onEvent(eventName, dataObj)
            if (eventName === 'done') {
              finalResult = dataObj
            } else if (eventName === 'error') {
              throw new Error(dataObj.error || '大模型生成失败')
            }
          } catch (e) {
            if (e instanceof Error && eventName === 'error') throw e
          }
        }
      }
    }
    return finalResult
  },

  async exportJianying(body: { project?: string; ep: number }): Promise<{ ok: boolean; draft_dir?: string; message?: string; error?: string }> {
    return write('/export/jianying', body)
  },

  async openFolder(folderPath: string): Promise<{ ok: boolean; error?: string }> {
    return write('/delivery/open-folder', { path: folderPath })
  },

  /** 自动 ensure：严格预检通过且产物缺失/过期才免费编译；缺项时只返回下一步，不调用模型。 */
  async ensurePrompts(ep: number, dramaPath?: string, force = false): Promise<EnsurePromptsResponse> {
    return write<EnsurePromptsResponse>('/storyboard/ensure-prompts', { ep, project: dramaPath, force })
  },

  /** 画幅/画风变更后轻量重编译：只重写提示词产物，不重写 storyboard 真源。 */
  async recompilePrompts(ep: number, dramaPath?: string): Promise<{ ok: boolean; ep: number; recompiled: boolean; issues?: string[] }> {
    return write('/storyboard/recompile-prompts', { ep, project: dramaPath })
  },

  /** 导出资产提示词：stage=list 是清单提取，stage=prompt 是逐块提示词（按批） */
  async exportAssetPrompt(
    dramaPath: string,
    ep: number,
    stage: "list" | "prompt",
  ): Promise<ExternalAssetExport> {
    const q = new URLSearchParams({ project: dramaPath, ep: String(ep), stage })
    return read<ExternalAssetExport>(`/assets/prompts/export?${q.toString()}`)
  },

  /** 导入外部资产结果：raw 原样上交，宽松解析与逐条报错都在后端 */
  async importAssetResult(payload: {
    project: string
    ep: number
    stage: "list" | "prompt"
    raw: string
  }): Promise<ExternalImportResult> {
    return write<ExternalImportResult>('/assets/prompts/import', payload)
  },

  /** 导出剧本提示词：system + user 与引擎生成完全同一份 */
  async exportScriptDraftMessages(payload: {
    dramaPath: string
    ep: number
  }): Promise<ExternalScriptExport> {
    const q = new URLSearchParams({
      project: payload.dramaPath,
      ep: String(payload.ep),
    })
    return read<ExternalScriptExport>(`/script/draft/export-messages?${q.toString()}`)
  },

  /** 导入外部剧本结果：raw 原样上交，宽松解析与严格校验都在后端 */
  async importScriptDraft(payload: {
    project: string
    ep: number
    raw: string
  }): Promise<ExternalImportResult> {
    return write<ExternalImportResult>('/script/draft/import', payload)
  },

  /** 导出分镜提示词：与引擎生成同一份 system + user，附带镜头卡三键说明 */
  async exportStoryboardMessages(payload: {
    dramaPath: string
    ep: number
  }): Promise<ExternalStoryboardExport> {
    const q = new URLSearchParams({
      project: payload.dramaPath,
      ep: String(payload.ep),
    })
    return read<ExternalStoryboardExport>(`/storyboard/export-messages?${q.toString()}`)
  },

  /** 导入外部分镜结果：解析、契约校验、落盘与逐条报错都在后端 */
  async importStoryboardResult(payload: {
    project: string
    ep: number
    raw: string
  }): Promise<ExternalImportResult> {
    return write<ExternalImportResult>('/storyboard/import', payload)
  },






  // 7. 视听出片与 TTS 语音合成
  /**
   * 付费动作预览：工单 + 费用 + 一次性确认令牌。
   * 单发传 `params`（顶层字段），批量传 `items`，服务端给每条各签一张令牌。
   */
  async previewPaid(body: Record<string, unknown>): Promise<PaidPreview> {
    return write('/paid/preview', body)
  },



  /**
   * 出片模型：读取当前剧目的设置、唯一一组段长规则，以及已出分镜的段长重判结果。
   * 只读、免费；某集分镜缺失或损坏时后端跳过该集，不会整份失败。
   */
  async getVideoModel(dramaPath?: string): Promise<VideoModelResponse> {
    const q = dramaPath ? `?project=${encodeURIComponent(dramaPath)}` : ''
    return read<VideoModelResponse>(`/project/video-model${q}`)
  },

  /**
   * 出片模型：切换并立即免费重判（不重新生成分镜、不调用大模型、不产生费用）。
   * 服务端先落盘再重判，返回与读取接口完全相同形状的响应；失败时原设置不变。
   */
  async setVideoModel(videoModel: string, dramaPath?: string): Promise<VideoModelResponse> {
    return write<VideoModelResponse>('/project/video-model', {
      video_model: videoModel,
      project: dramaPath,
    })
  },

  /** 项目画幅（比例 / 分辨率）：提示词「格式」行和出片提交设置共用这一份真源。 */
  async getProjectFormat(dramaPath?: string): Promise<ProjectFormatResponse> {
    const q = dramaPath ? `?project=${encodeURIComponent(dramaPath)}` : ''
    return read<ProjectFormatResponse>(`/project/format${q}`)
  },

  /**
   * 切换项目画幅。只改 studio_config，不自动重编译；
   * 调用方随后用 ensurePrompts(ep, project, true) 强制重编译当集提示词。
   */
  async setProjectFormat(
    ratio: string,
    resolution: string,
    dramaPath?: string,
  ): Promise<ProjectFormatResponse> {
    return write<ProjectFormatResponse>('/project/format', {
      ratio,
      resolution,
      project: dramaPath,
    })
  },

  async getDramaHubData(dramaPath?: string): Promise<HubData> {
    const q = dramaPath ? `?drama=${encodeURIComponent(dramaPath)}` : ''
    return read<HubData>(`/project/hub-data${q}`)
  },

  /**
   * 确认画风卡：立即写画风锁（03-画风锁.md，含该卡的 H3 段首句与资产画风句）。
   * 这是画风锁唯一的落笔入口——写剧本不再落锁，锁在画风卡确认时成立。
   */
  async setStyle(payload: {
    project?: string
    /** 卡号 K0x：确认卡时必带，后端按它校验「基底↔卡↔参数组」三方配对 */
    style_card?: string
    style_base: string
    style_group: string
  }): Promise<{
    ok: boolean
    style_lock: { base: string; card: string; group: string; label: string }
  }> {
    return write('/style/set', payload)
  },

  /** 当前剧目所有已生成剧本全文（含字数），供章节工作台的剧本缓存一次性拉取 */
  async getScriptEpisodes(project?: string): Promise<{ ok: boolean; episodes: ScriptEpisodeView[] }> {
    const q = project ? `?project=${encodeURIComponent(project)}` : ''
    return read(`/script/episodes${q}`)
  },

  /** 获取指定集剧本正稿全文与工作台数据（/api/script/get，单集精准直连） */
  async getEpisodeScript(
    project: string | undefined,
    ep: number,
  ): Promise<{ ok: boolean; ep: number; script_content?: string; has_script?: boolean }> {
    const q = new URLSearchParams()
    if (project) q.set('project', project)
    q.set('ep', String(ep))
    return read(`/script/get?${q.toString()}`)
  },


  /** 六阶段编剧链：阶段 / 圣经 / 台账 / 分集体检 / 圆桌审核的唯一只读真源 */
  async getScriptPipeline(project?: string, ep?: number): Promise<ScriptPipelineView> {
    const q = new URLSearchParams()
    if (project) q.set('project', project)
    if (typeof ep === 'number' && Number.isFinite(ep)) q.set('ep', String(ep))
    const suffix = q.toString() ? `?${q.toString()}` : ''
    return read<ScriptPipelineView>(`/script/pipeline${suffix}`)
  },

  /** 六阶段编剧链：阶段门禁 / 圣经 / 台账 / 圆桌决定等动作；422 由 requestJson 抛 ApiError */
  async postScriptPipeline(payload: ScriptPipelineActionPayload): Promise<ScriptPipelineActionResult> {
    return write<ScriptPipelineActionResult>('/script/pipeline', payload)
  },

  /* ------------------------------------------------------------------ *
   * 按人工意见精修（上游阶段④F，没有 AI 评审）
   *
   * 两条通道：
   * - GET 日志只读：refinements 只增不改，stale 表示最新一条产出的稿子已不是当前正稿；
   * - 精修是大模型调用，走 postStudioStream + useLLMOperation，与写剧本共用同一把
   *   互斥锁和同一个「停止」。
   * done / error 的载荷都按返回值交回（postStudioStream 不为 error 事件抛错），
   * 成败由调用方读 ok 与 issues，绝不把 {ok:false} 当成精修结果渲染。
   * ------------------------------------------------------------------ */

  async getScriptRefineLog(project: string | undefined, ep: number): Promise<ScriptRefineLog> {
    const q = new URLSearchParams({ ep: String(ep) })
    if (project) q.set('project', project)
    return read<ScriptRefineLog>(`/script/refine-log?${q.toString()}`)
  },

  /** 按用户手填的意见重写一版（流式）：一次意见只出一个正式版本 */
  async runScriptRefineStream(
    payload: {
      project?: string
      ep: number
      notes: string
      model?: string
      target_duration?: number
    },
    onEvent: (event: string, data: StudioStreamEvent & Record<string, unknown>) => void,
    request?: LLMRequestOptions,
  ) {
    return postStudioStream<ScriptRefineResult>(
      '/script/refine/stream',
      payload,
      onEvent,
      request,
      { idleTimeoutMs: REFINE_IDLE_TIMEOUT_MS },
    )
  },


  async parseChapters(novelText: string, dramaPath?: string): Promise<ChapterParseResponse> {
    return write('/novel/parse-chapters', { text: novelText, project: dramaPath })
  },

  /**
   * 读取项目内原著全文（只读）：不写盘、不调模型、不产生费用。
   * 无原文时后端返回 200 + chapters: []，由调用方按「没读到正文」展示，不当成失败。
   */
  async getNovelSource(dramaPath?: string, chapter?: number): Promise<NovelSourceResponse> {
    const params = new URLSearchParams()
    if (dramaPath) params.set('project', dramaPath)
    if (typeof chapter === 'number' && Number.isFinite(chapter)) {
      params.set('chapter', String(chapter))
    }
    const q = params.toString() ? `?${params.toString()}` : ''
    return read<NovelSourceResponse>(`/novel/source${q}`)
  },




  // 9. 系统配置与模型测试
  async getSettings(projectPath?: string) {
    const q = projectPath ? `?project=${encodeURIComponent(projectPath)}` : ''
    return read(`/config/get-settings${q}`)
  },

  /** 模型调用任务台账（大模型 / 生图 / 视频 / 配音） */
  async getTasks(kind?: string, signal?: AbortSignal): Promise<StudioTaskListResponse> {
    const q = kind ? `?kind=${encodeURIComponent(kind)}` : ''
    return read(`/tasks/list${q}`, signal)
  },

  /**
   * 当前剧目的任务台账（只读）。
   *
   * 后端按 `meta.project` 过滤；台账里没记剧目的任务会被后端保留，
   * 因此调用点仍需用 novelFlow 的 `taskBelongsToProject` 做一次本地兜底。
   */
  async getTasksForProject(project: string, signal?: AbortSignal): Promise<StudioTaskListResponse> {
    const q = project ? `?project=${encodeURIComponent(project)}` : ''
    return read<StudioTaskListResponse>(`/tasks/list${q}`, signal)
  },

  async clearTasks(): Promise<{ ok: boolean; removed?: number; message?: string }> {
    return write<{ ok: boolean; removed?: number; message?: string }>('/tasks/clear')
  },

  async restartStudio(): Promise<{ ok: boolean; restarting?: boolean; instance_id?: string; error?: string }> {
    try {
      return await write('/system/restart')
    } catch (error) {
      // 重启会自己掐断连接；服务给过原因时原样交回，让调用方分清「拒绝」与「已断」
      return rejectionBody(error, { ok: false, error: error instanceof Error ? error.message : '重启请求失败' })
    }
  },

  async getSystemHealth(): Promise<{ ok: boolean; restarting?: boolean; instance_id?: string; pid?: number }> {
    return requestJson(`${API_BASE}/system/health`, { cache: 'no-store' }, { timeoutMs: 1500 })
  },

  async saveSettings(settings: Record<string, any>) {
    return write('/config/save-settings', settings)
  },

  async testLLM(provider?: string, apiKey?: string, baseUrl?: string, model?: string, request?: LLMRequestOptions) {
    return llmWrite('/config/test-llm', { provider, api_key: apiKey, base_url: baseUrl, model }, request)
  },

  async cancelLLMRequest(requestId: string, project: string) {
    return write<{ ok: boolean; accepted: boolean; status: string; known: boolean; message?: string }>(
      '/llm/cancel', { request_id: requestId, project, reason: '用户取消大模型请求' },
    )
  },

  /** 探测 ComfyUI；传 url 时按该地址探测（设置页「探测」按钮的真实行为） */
  async probeComfyUI(url?: string) {
    try {
      if (url && url.trim()) {
        const json = await write<any>('/comfy/test', { comfy_url: url.trim() })
        return { ...json, ok: Boolean(json?.ok ?? json?.online) }
      }
      const json = await read<any>('/comfy/status')
      return { ...json, ok: Boolean(json?.online) }
    } catch (error) {
      // 连不上/被拒本身就是「不在线」这个答案，但原因要留给设置页展示
      return {
        ...rejectionBody(error, {}),
        ok: false,
        online: false,
        error: error instanceof Error ? error.message : '',
      }
    }
  },

  /** 按段出片：提示词 + 参考图一起交给 ComfyUI/上游，完成后回传 deliver/videos。 */
  async generateSegmentVideo(body: {
    project: string
    ep: number
    segment_id: number
    prompt: string
    engine?: 'comfyui' | 'siliconflow'
    active_refs?: Record<string, string>
    seconds?: number
  }) {
    return write<any>('/audio-video/generate-segment-video', body)
  },

  /* ------------------------------------------------------------------------ *
   * 指令与控制词典中台 API (/api/prompts · /api/dictionaries)
   * ------------------------------------------------------------------------ */

  /** 获取所有提示词指令与词典列表 */
  async getPrompts(projectDir?: string): Promise<PromptsListResponse> {
    const q = projectDir ? `?project_dir=${encodeURIComponent(projectDir)}` : ''
    return read<PromptsListResponse>(`/prompts${q}`)
  },

  /** 获取单个提示词详情 */
  async getPrompt(promptId: string, projectDir?: string): Promise<PromptDetailResponse> {
    const q = projectDir ? `?project_dir=${encodeURIComponent(projectDir)}` : ''
    return read<PromptDetailResponse>(`/prompts/${encodeURIComponent(promptId)}${q}`)
  },

  /** 保存剧目级提示词覆盖 */
  async savePrompt(
    promptId: string,
    systemPrompt: string,
    userTemplate: string,
    projectDir?: string,
  ): Promise<PromptDetailResponse> {
    return putWrite<PromptDetailResponse>(`/prompts/${encodeURIComponent(promptId)}`, {
      system_prompt: systemPrompt,
      user_template: userTemplate,
      project_dir: projectDir,
    })
  },

  /** 重置提示词为系统默认 */
  async resetPrompt(promptId: string, projectDir?: string): Promise<PromptDetailResponse> {
    return write<PromptDetailResponse>(`/prompts/${encodeURIComponent(promptId)}/reset`, {
      project_dir: projectDir,
    })
  },

  /** 获取所有控制词典列表 */
  async getDictionaries(projectDir?: string): Promise<{ ok: boolean; dictionaries: DictionaryItem[]; project_dir: string }> {
    const q = projectDir ? `?project_dir=${encodeURIComponent(projectDir)}` : ''
    return read<{ ok: boolean; dictionaries: DictionaryItem[]; project_dir: string }>(`/dictionaries${q}`)
  },

  /** 获取单个词典详情 */
  async getDictionary(dictId: string, projectDir?: string): Promise<DictionaryDetailResponse> {
    const q = projectDir ? `?project_dir=${encodeURIComponent(projectDir)}` : ''
    return read<DictionaryDetailResponse>(`/dictionaries/${encodeURIComponent(dictId)}${q}`)
  },

  /** 保存词典自定义覆盖 */
  async saveDictionary(dictId: string, items: any, projectDir?: string): Promise<DictionaryDetailResponse> {
    return putWrite<DictionaryDetailResponse>(`/dictionaries/${encodeURIComponent(dictId)}`, {
      items,
      project_dir: projectDir,
    })
  },

  /** 重置词典为系统默认 */
  async resetDictionary(dictId: string, projectDir?: string): Promise<DictionaryDetailResponse> {
    return write<DictionaryDetailResponse>(`/dictionaries/${encodeURIComponent(dictId)}/reset`, {
      project_dir: projectDir,
    })
  },

  /** 提示词沙箱试跑调试 */
  async testRunPrompt(req: PromptTestRunRequest): Promise<PromptTestRunResponse> {
    return write<PromptTestRunResponse>('/prompts/test-run', req)
  },

  /** 最终提交提示词透视镜 Dry-Run（零 Token 实时预览多层装配与防打架消解小票） */
  async previewCompiledPrompt(
    req: PreviewCompiledPromptRequest
  ): Promise<PreviewCompiledPromptResponse> {
    return write<PreviewCompiledPromptResponse>('/prompts/preview-compiled', req)
  },

  /** 获取所有画风卡、参数组与当前剧目画风锁定状态 */
  async getStyles(projectDir?: string): Promise<StyleRegistryResponse> {
    const q = projectDir ? `?project_dir=${encodeURIComponent(projectDir)}` : ''
    return read<StyleRegistryResponse>(`/styles${q}`)
  },

  /** 获取指定画风卡与参数组详情 */
  async getStyle(cardCode: string, groupCode?: string, projectDir?: string): Promise<StyleDetailResponse> {
    const params: string[] = []
    if (groupCode) params.push(`group_code=${encodeURIComponent(groupCode)}`)
    if (projectDir) params.push(`project_dir=${encodeURIComponent(projectDir)}`)
    const q = params.length > 0 ? `?${params.join('&')}` : ''
    return read<StyleDetailResponse>(`/styles/${encodeURIComponent(cardCode)}${q}`)
  },

  /** 保存画风卡在当前剧目的微调覆盖 */
  async saveStyle(
    cardCode: string,
    payload: {
      group_code?: string
      slots?: Record<string, string>
      h3_opening?: string
      asset_core_zh?: string
      project_dir?: string
    },
  ): Promise<StyleDetailResponse> {
    return putWrite<StyleDetailResponse>(`/styles/${encodeURIComponent(cardCode)}`, payload)
  },

  /** 重置画风卡为系统默认 */
  async resetStyle(cardCode: string, groupCode?: string, projectDir?: string): Promise<StyleDetailResponse> {
    return write<StyleDetailResponse>(`/styles/${encodeURIComponent(cardCode)}/reset`, {
      group_code: groupCode,
      project_dir: projectDir,
    })
  },

  /** 画风沙箱实时编译与调试 */
  async testRunStyle(req: StyleTestRunRequest): Promise<StyleTestRunResponse> {
    return write<StyleTestRunResponse>('/styles/test-run', req)
  },
}
