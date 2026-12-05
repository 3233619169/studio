import type {
  AssetListItem,
  AssetListResponse,
  AssetPromptGenerateResponse,
  AssetPromptUpdateResponse,
  ChapterParseResponse,
  DramaDeleteResult,
  DramaInfo,
  ChapterPlanJob,
  ChapterPlanResponse,
  HubData,
  NovelUploadResponse,
  PaidPreview,
  PipelineManifest,
  ShotCastOverride,
  SubjectSlotModel,

  StudioTaskListResponse,
  ScriptChapterView,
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
import { ApiError, httpRejectReason, isAbortError, requestJson } from '@/api/http'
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
  /**
   * durable 提交拿到真实 job_id 时立即回报（去重复用附着到旧任务时它就是旧任务的 id）。
   * 调用方据此让「停止」直调 /api/tasks/{job_id}/cancel，不再依赖 /llm/cancel 反查。
   */
  onJobId?: (jobId: string) => void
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
  /** 提示词阶段是 system/user/total 对象；提取阶段后端直接给整批字符总数 */
  chars: number | { system?: number; user?: number; total: number }
  chunk_index?: number
  chunk_total?: number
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
  first_chapter: number
  prior_chapters: number
  prior_exit: string
  chapters: number[]
  messages: ExternalPromptMessage[]
  chars: { system: number; user: number; total: number }
}

export interface ExternalPlanExport {
  ok: boolean
  batch_total: number
  prior_chapters: number
  prior_exit: string
  derived_from_plan?: boolean
  plan?: { chapters: number; attributed: Record<string, number>; last_chapter: number } | null
  note: string
  batches: ExternalPlanBatch[]
  error?: string
}

/** 剧本导出：system + user 完整提示词，附原著原文口径 */
export interface ExternalScriptExport {
  ok: boolean
  stage: "script_draft"
  chapter: number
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
  chapter: number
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
  chapter?: number
  written?: number
  written_shots?: number
  skipped?: number
  issues?: string[]
  notes?: string[]
  repair_prompt?: string
  total_issues?: number
  script_file?: string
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

/** 单章原文切片（C-EP-SOURCE@1）：按章切出，只读 */
export interface ChapterSourceResponse {
  ok: boolean
  chapter: number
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
const read = <T = unknown>(path: string, signal?: AbortSignal): Promise<T> =>
  requestJson<T>(`${API_BASE}${path}`, { signal })

const write = <T = unknown>(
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

const putWrite = <T = unknown>(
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

const llmWrite = <T = unknown>(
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

export interface StudioStreamEvent {
  status?: string
  request_id?: string
  plan_id?: string
  plan_revision?: number
  chapter?: number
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
 * 多章提取里的一章结果（C-ASSET-MULTI@1）。
 * 字段与单章清单响应同源；失败章额外带 `error`，其余字段用固定的空值形状。
 */
export interface AssetExtractChapterResult {
  chapter: number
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
  /** 只在失败章出现：提取失败的原因 */
  error?: string
}

/** 多章提取整批汇总：计数口径由后端冻结 */
export interface AssetExtractSummary {
  total: number
  succeeded: number
  degraded: number
  failed: number
  skipped: number
  stopped_at_ep: number | null
  prompts: { succeeded: number; failed: number }
}

/** 一次多章提取的收尾结果：done 与 cancelled 都 resolve */
export interface AssetExtractManyResult {
  chapters: AssetExtractChapterResult[]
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
  chapter: number
  prompts_status: PromptStatus
  prompts_note: string
  prompt_file: string
}

export interface PromptsStatusResponse {
  ok: boolean
  chapters: PromptsStatusItem[]
}

export interface PromptsPreflightResponse {
  ok: boolean
  chapter: number
  can_compile: boolean
  prompts_status: PromptStatus
  prompts_note: string
  storyboard_file: string
  storyboard_missing: boolean
  missing_fields?: string[]
  complete?: boolean
  incomplete_segments?: string[]
  can_view_prompts?: boolean
  allowed_actions?: string[]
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
  chapter: number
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
    source: 'script' | 'storyboard' | 'none'
    shots: StoryboardViewShot[]
    shot_count: number
    total_duration: number
  }
  artifacts: {
    storyboard: {
      exists: boolean
      path: string
      load_error: string
      complete: boolean
      missing_field_count: number
      mtime: string
      /** 产物自描述溯源：save_storyboard 落盘时盖进 JSON 的 ISO 本地时间 */
      generated_at?: string
      /** 产出该真源的 LLM 模型名（与旧 model/ 目录无关） */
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
  }
  prompts_status: PromptStatus
  prompts_note: string
  /** 剧本比分镜真源新：分镜可能基于旧稿，建议重出 */
  stale?: boolean
  stale_reason?: string
  readiness: 'draft' | 'needs_completion' | 'blocked' | 'ready_to_compile' | 'compiled'
  can_compile: boolean
  can_compile_free: boolean
  can_view_prompts: boolean
  allowed_actions: string[]
  blockers: PromptDiagnostic[]
  warnings: PromptDiagnostic[]
  missing_fields: string[]
  message: string
}

/** 自动 ensure：只在严格预检通过且产物缺失/过期时编译；免费、幂等。 */
export interface EnsurePromptsResponse {
  ok: boolean
  chapter: number
  compiled: boolean
  skipped: boolean
  reason: 'fresh' | 'storyboard_missing' | 'needs_completion' | 'blocked' | 'compiled' | 'compile_failed'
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

export interface PromptsCompileResponse {
  ok: boolean
  chapter: number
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
 * 真源（storyboard/ch-NNN.json 中文分镜卡）存在时，shots 是结构化中文卡：
 * 景别/运镜/时长在 header，画面动作在 description，台词在 dialogue；
 * 无真源时走 legacy 解析（英文协议正文切块），description 为英文原文。
 */
export interface H3SegmentPayload {
  segment_id: number
  chapter: number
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
  frame_mode?: "reference" | "first_last"
  subjects?: SubjectSlotModel[]
  ref_images?: Array<{
    slot: string
    code: string
    look_uid?: string | null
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
    cast_overrides?: ShotCastOverride[]
  }>
}

export interface H3SegmentsResponse {
  ok: boolean
  chapter: number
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
  /** 固定生成目标；null 表示只按平台/推荐区间执行 */
  target_seconds: number | null
}

/** 一章「按当前模型重判」的段长条目：errors 是阻断（过短），warnings 是提醒 */
export interface VideoModelChapterNotices {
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
  /** 键为章号字符串（字段名沿用后端响应）；仅包含存在且可解析的分镜文件 */
  episodes: Record<string, VideoModelChapterNotices>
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
export const PLAN_JOB_IDLE_TIMEOUT_MS = 600_000

/**
 * 按意见精修的空闲阈值：8 分钟。
 * 精修是深读任务（原文切片 + 剧本全文 + 出处台账），模型在吐出第一个字节前
 * 可能长时间静默；沿用写剧本的 3 分钟会在正常等待里误判成「连接已死」。
 */
export const REFINE_IDLE_TIMEOUT_MS = 480_000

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
 * SSE 空闲超时错误：读帧器空闲看门狗触发时唯一抛出的类型。
 * message 格式与旧实现一字不差；引入类型是为了让上层（connectJobSse）
 * 精准区分「空闲超时已放弃等待」与普通网络瞬断，彻底告别字符串匹配。
 */
export class StreamIdleTimeoutError extends Error {
  constructor(message: string) {
    super(message)
    this.name = "StreamIdleTimeoutError"
  }
}

/** 一帧 SSE 的解析结果（WHATWG 字段语义） */
export interface SseParsedFrame {
  event: string
  /** `id:` 字段的非负整数游标；缺失 / 含 \0 / 非数字时为 null */
  id: number | null
  /** `retry:` 字段的重连基线毫秒；缺失 / 非全数字时为 null */
  retryMs: number | null
  /** 全部 `data:` 行的值（冒号后至多 1 个空格已剥离，未做 JSON 解析） */
  data: string[]
}

/**
 * WHATWG 行解析（纯函数，导出仅供单测锁定解析规则）：
 * - 字段按**首个冒号**切分，无冒号时整行是字段名、值为空串；
 * - 仅当冒号后紧跟一个空格时剥离**至多 1 个**空格——严禁 trimStart
 *   （正文前导空格是业务内容，`data:   hello` 必须保留 `"  hello"`）；
 * - `:` 开头的整行是注释（`: ping` 保活帧），忽略；
 * - `id` 只认不含 \0 的非负整数；`retry` 只认全数字毫秒；
 * - 未识别的字段按规范忽略。
 */
export function parseSseFieldLines(lines: readonly string[]): SseParsedFrame {
  let event = "message"
  let id: number | null = null
  let retryMs: number | null = null
  const data: string[] = []
  for (const rawLine of lines) {
    if (rawLine === "" || rawLine.startsWith(":")) continue
    const colonIndex = rawLine.indexOf(":")
    const field = colonIndex === -1 ? rawLine : rawLine.slice(0, colonIndex)
    const rawValue = colonIndex === -1 ? "" : rawLine.slice(colonIndex + 1)
    const value = rawValue.startsWith(" ") ? rawValue.slice(1) : rawValue
    if (field === "event") event = value
    else if (field === "id") {
      if (!value.includes("\0") && /^\d+$/.test(value)) id = Number.parseInt(value, 10)
    } else if (field === "data") data.push(value)
    else if (field === "retry") {
      if (/^\d+$/.test(value)) retryMs = Number.parseInt(value, 10)
    }
  }
  return { event, id, retryMs, data }
}

/** 行终止符：WHATWG 认 \r\n、\n、\r 三种（按此顺序匹配，\r\n 不被拆成两个空行） */
const SSE_LINE_TERMINATOR = /\r\n|\n|\r/

/**
 * SSE 流的统一读帧器（全站唯一一份，四个流式端点共用）：
 * - WHATWG 逐行进给：\r\n / \n / \r 都是合法行尾，空行即帧边界（兼容 \r\r）；
 * - 首个解码块的可选 UTF-8 BOM 立即剥离；
 * - EOF 后把残留半帧兜底解析——最后一帧没有空行收尾也能收到（不丢尾帧）；
 * - data 载荷不是合法 JSON 时按「可重连流中断」上抛 interruptText，
 *   绝不把裸 SyntaxError 抛给上层 UI；
 * - process 返回 true 表示流已结算（done / cancelled），读循环立即停止；
 * - process 抛错原样上抛，finally 里取消 reader 并清掉看门狗定时器。
 *
 * requireSettled=false 用于开放式事件订阅（如规划 job 事件流）：
 * 服务端可能在任意时刻收流，EOF 不算错误。
 *
 * idleTimeoutMs 是**业务空闲看门狗**，不是 TCP 保活探测：它限制的是「两次收到
 * 真实 data 帧（含 event:heartbeat）之间」的等待。HTTP/代理层的 `: ping` 注释帧
 * 没有数据行，只证明「连接没断」，绝不重置计时器——否则 15s 一次的 ping 会把
 * 看门狗永久击穿，业务流死掉后页面永远停在 running。服务端如果不关连接也不再
 * 发帧，reader.read() 会永久挂起，上层的 while (!settled) 就永远不退出。
 * 超时后取消读端并**按失败上抛**——绝不静默 return，否则上层会把一次没结算的
 * 流当成成功。`<= 0` 或 `Infinity` 表示不启用该保护。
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
    /** 每读到一帧 `id:` 就回报一次（断线续传游标；没有 id 行的旧端点不触发） */
    onEventId?: (id: number) => void
    /** 服务端 `retry:` 字段回报（重连退避基线；未携带不触发） */
    onRetryMs?: (ms: number) => void
    /** 所属任务 id：心跳 / 事件帧用它补活性台账（重连后无需 request_started） */
    jobId?: string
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

  // 看门狗状态：定时器只能在派发出真实 data 帧时刷新；一次 read 的返回不清零计时。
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

  // 当前累积中的帧字段行；空行触发派发并复位
  let pendingLines: string[] = []

  const trimId = (value: unknown): string => {
    return typeof value === "string" ? value.trim() : ""
  }

  const dispatchFrame = () => {
    const frame = parseSseFieldLines(pendingLines)
    pendingLines = []
    // `: ping` 注释帧没有 data 行：只证明 TCP 层活着，绝不清零业务空闲计时器
    if (frame.data.length === 0) return
    // 服务端应用层心跳帧：只刷新看门狗与活性时间戳，不进业务回调——
    // 它证明「任务还在执行」，不携带任何业务文本，绝不触发上层错误或假文本。
    if (frame.event === 'heartbeat') {
      // 心跳载荷是可选 JSON：解析失败按空对象处理，绝不因载荷损坏中断流
      let payload: Record<string, unknown> = {}
      try {
        const parsedHeartbeat: unknown = JSON.parse(frame.data.join('\n'))
        if (typeof parsedHeartbeat === 'object' && parsedHeartbeat !== null && !Array.isArray(parsedHeartbeat)) {
          payload = parsedHeartbeat as Record<string, unknown>
        }
      } catch {
        // 载荷损坏不致命：心跳的意义在于「有帧到达」这件事本身
      }
      const echoedHeartbeat = trimId(payload.request_id)
      if (echoedHeartbeat && streamRequestId === null) streamRequestId = echoedHeartbeat
      armIdleTimer()
      recordStreamActivity(echoedHeartbeat || streamRequestId)
      // 双键记账：job_id / options.jobId 让重连后的流在心跳期也能刷新任务活性
      recordStreamActivity(trimId(payload.job_id) || options.jobId)
      return
    }
    let parsed: Record<string, unknown>
    try {
      parsed = JSON.parse(frame.data.join('\n')) as Record<string, unknown>
    } catch {
      // 半截 JSON（EOF / 网关截断）：按可重连流中断上抛，绝不把裸 SyntaxError 抛给 UI
      throw new Error(interruptText)
    }
    // 只有真实 data 帧才重置看门狗
    armIdleTimer()
    if (frame.retryMs !== null) options.onRetryMs?.(frame.retryMs)
    if (frame.id !== null) options.onEventId?.(frame.id)
    // 只记录服务端真的回传过的 id：request_started 优先，其它事件只补第一个非空值
    const echoed = trimId(parsed.request_id)
    if (echoed && (streamRequestId === null || frame.event === 'request_started')) streamRequestId = echoed
    // 每一帧都落一笔流内活性：任务卡片的「无新进展」判定据此区分「模型在吐字」与「真的没数据了」
    recordStreamActivity(echoed || streamRequestId)
    recordStreamActivity(trimId(parsed.job_id) || options.jobId)
    if (process(frame.event, parsed)) settled = true
  }

  const handleLine = (rawLine: string) => {
    if (rawLine === "") {
      // 空行 = 帧边界：派发累积中的帧并复位
      dispatchFrame()
      return
    }
    // 注释行（`: ping`）没有 data 行，不会触发看门狗重置——进入派发后自然被忽略
    pendingLines.push(rawLine)
  }

  try {
    armIdleTimer()
    let bomStripped = false
    while (!settled) {
      const { value, done } = await reader.read()
      // 读到字节本身不清零看门狗（计时器只被真实 data 帧刷新）；
      // 超时引发的 cancel 也会让 read 以 done 收尾，必须在这里拦住，不能当成正常 EOF
      if (idleTimedOut) throw new StreamIdleTimeoutError(idleTimeoutText())
      buffer += decoder.decode(value, { stream: !done })
      // 首个非空解码块开头剥离可选 UTF-8 BOM
      if (!bomStripped && buffer.length > 0) {
        bomStripped = true
        if (buffer.startsWith('\uFEFF')) buffer = buffer.slice(1)
      }
      // WHATWG 逐行进给：\r\n / \n / \r 都是合法行尾，空行即帧边界
      for (;;) {
        const lineMatch = SSE_LINE_TERMINATOR.exec(buffer)
        if (!lineMatch) break
        handleLine(buffer.slice(0, lineMatch.index))
        buffer = buffer.slice(lineMatch.index + lineMatch[0].length)
        if (settled) break
      }
      if (done || settled) break
    }
    if (!settled) {
      // EOF 尾帧：没有空行收尾的最后一行也进解析（不丢尾帧）
      if (buffer) handleLine(buffer)
      dispatchFrame()
    }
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
 * 服务端会一直占着该章的生成锁，用户点「重试这一章」只会撞 409「该章正在生成」。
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

export async function postStudioStream<T>(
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
    // 与 studioClient.ts 同口径：开启登录态时不丢 session cookie
    credentials: 'include',
    signal: request?.signal,
  })
  const contentType = response.headers.get('content-type') || ''
  if (!response.ok || !contentType.includes('text/event-stream') || !response.body) {
    const result = await response.json().catch(() => ({}))
    // issues 可能是字符串或 blocker 对象：统一取原文 / message，不把对象 join 成乱码
    const issuesTextOf = (issue: unknown): string => {
      if (typeof issue === 'string') return issue.trim()
      if (isObject(issue) && typeof issue.message === 'string') return issue.message.trim()
      return ''
    }
    // 逐条原因可能在顶层（diagnostics.errors / issues）或结构化 detail 里（detail.issues）
    const diagnostics = isObject(result) && isObject(result.diagnostics) ? result.diagnostics : null
    const detailBody = isObject(result) && isObject(result.detail) ? result.detail : null
    const details = [
      ...(diagnostics && Array.isArray(diagnostics.errors) ? (diagnostics.errors as unknown[]) : []),
      ...(isObject(result) && Array.isArray(result.issues) ? (result.issues as unknown[]) : []),
      ...(detailBody && Array.isArray(detailBody.issues) ? (detailBody.issues as unknown[]) : []),
    ]
      .map(issuesTextOf)
      .filter((text) => text !== '')
      .slice(0, 6)
    // 结构化 detail 同样解包：与 rejectionFrom 同一实现，绝不出现 "[object Object]"
    const reason = httpRejectReason(result, response.status, `流式请求失败（HTTP ${response.status}）`)
    // 后端 error 里常常已带同一批诊断，再拼一次会让提示重复两遍
    const suffix = details.length && !reason.includes(details[0]) ? `：${details.join('；')}` : ''
    throw new StudioRequestRejectedError(
      reason + suffix,
      response.status,
      String(isObject(result) ? result.stage || '' : ''),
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
      if (isStreamEventData(parsed)) onEvent(event, parsed)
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
      // 写剧本 / 分镜的唯一流式入口：放弃等待时必须把取消送到服务端，否则该章生成锁不会释放
      onIdleTimeout: abandonServerRequestOnIdle(request, projectOfPayload(payload)),
    },
  )

  if (cancelled || (finalData as Record<string, unknown> | undefined)?.cancelled) {
    throw new LLMRequestCancelledError(true)
  }
  return finalData as T
}

/** POST /jobs 的返回信封（durable submit 契约） */
export interface JobSubmitEnvelope {
  ok: boolean
  job_id: string
  reused?: boolean
  events_url: string
  job?: Record<string, unknown>
  error?: string
}

export interface StreamFrame {
  event: string
  data: Record<string, unknown>
}

const TERMINAL_STREAM_EVENTS = new Set(["done", "error", "cancelled"])
/** 断线自动续传上限：Worker 重启 / 代理抖动时最多连续重连 6 次（500ms 起指数退避） */
const MAX_SSE_RECONNECTS = 6

/**
 * 排队看门狗默认阈值：durable SSE 连上后这么久还没看到任何「执行证据」帧，
 * 判定任务一直 queued 没被 Worker 领取，精确中止并给出专用提示——
 * 与「执行流长期无新进展」（业务空闲看门狗）是两种不同的失败。
 */
export const QUEUE_SSE_TIMEOUT_MS = 25_000

/** 是否为「任务已离开队列」的执行证据：running 状态、心跳或任何过程 / 终态帧 */
function isExecutionEvidence(event: string, data: Record<string, unknown>): boolean {
  if (event === "status") return data.status === "running"
  return true
}

function apiAbsolute(pathOrUrl: string): string {
  return pathOrUrl.startsWith("/api") ? pathOrUrl : `${API_BASE}${pathOrUrl}`
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

type StreamEventData = StudioStreamEvent & Record<string, unknown>

/**
 * SSE 载荷形状守卫。`StudioStreamEvent` 字段全部可选，`Record<string, unknown>`
 * 即兼容形状；真正的判别字段是帧的 `event` 字符串（在载荷之外），不再用断言硬转。
 */
function isStreamEventData(data: Record<string, unknown>): data is StreamEventData {
  return true
}

/** 资产清单载荷守卫：按 `AssetListResponse` 必填字段（items 数组、revision 数值）做结构判别，替代载荷双重断言。 */
function isAssetListResponse(value: unknown): value is AssetListResponse {
  if (!isObject(value)) return false
  return Array.isArray(value.items) && typeof value.revision === "number"
}

/**
 * 重连退避：优先服务端 `retry:` 毫秒；否则 500ms 起指数退避（上限 4s）。
 * 抖动取 [0.8, 1.0] 防雷鸣群效应，且受两层硬约束——首轮 ≤500ms、峰值 ≤capMs，
 * 与既有假定时器单测的推进步长（500ms / 4s / 10s）兼容。
 */
function reconnectDelayMs(failures: number, serverRetryMs: number | null, capMs: number = 4000): number {
  const base = serverRetryMs ?? Math.min(capMs, 500 * 2 ** (Math.max(1, failures) - 1))
  return Math.min(capMs, Math.round(base * (0.8 + 0.2 * Math.random())))
}

/* ------------------------------------------------------------------------ *
 * 本地活跃任务注册表（F5 重附着的去重依据）
 *
 * submitJobAndStream 拿到 job_id 即登记、流结束注销（引用计数）。任务快照里的
 * 任务若还在册，说明本会话已有自己的事件消费方在渲染它，重附着钩子再接一遍
 * 会把同一段文本渲染两次。进程内内存即可：刷新后自然清零，与重附着语义一致。
 * ------------------------------------------------------------------------ */
const localActiveJobRefs = new Map<string, number>()

export function registerLocalActiveJob(jobId: string): void {
  const id = jobId.trim()
  if (!id) return
  localActiveJobRefs.set(id, (localActiveJobRefs.get(id) ?? 0) + 1)
}

export function unregisterLocalActiveJob(jobId: string): void {
  const id = jobId.trim()
  if (!id) return
  const next = (localActiveJobRefs.get(id) ?? 0) - 1
  if (next > 0) localActiveJobRefs.set(id, next)
  else localActiveJobRefs.delete(id)
}

export function isLocalActiveJob(jobId: string): boolean {
  return localActiveJobRefs.has(jobId.trim())
}

async function rejectionFrom(response: Response): Promise<never> {
  const result = await response.json().catch(() => ({}))
  // issues 可能是字符串，也可能是 gate blocker 对象（{message, ...}）：
  // 统一取字符串原文 / 对象的 message，绝不把对象直接 join 成 "[object Object]"。
  const issuesTextOf = (issue: unknown): string => {
    if (typeof issue === "string") return issue.trim()
    if (isObject(issue) && typeof issue.message === "string") return issue.message.trim()
    return ""
  }
  // 逐条原因可能在顶层（diagnostics.errors / issues）或结构化 detail 里（detail.issues）
  const diagnostics = isObject(result) && isObject(result.diagnostics) ? result.diagnostics : null
  const detail = isObject(result) && isObject(result.detail) ? result.detail : null
  const details = [
    ...(diagnostics && Array.isArray(diagnostics.errors) ? (diagnostics.errors as unknown[]) : []),
    ...(isObject(result) && Array.isArray(result.issues) ? (result.issues as unknown[]) : []),
    ...(detail && Array.isArray(detail.issues) ? (detail.issues as unknown[]) : []),
  ]
    .map(issuesTextOf)
    .filter((text) => text !== "")
    .slice(0, 6)
  // 结构化 detail（503 worker.offline / 409 script.not_ready 等）解包出 message，
  // 否则 String(detail) 会把可执行指引渲染成 "[object Object]"。
  const reason = httpRejectReason(result, response.status, `流式请求失败（HTTP ${response.status}）`)
  const suffix =
    details.length && !reason.includes(details[0]) ? `：${details.join("；")}` : ""
  throw new StudioRequestRejectedError(reason + suffix, response.status, String(isObject(result) ? result.stage || "" : ""))
}

/**
 * 订阅一条任务事件流（WHATWG SSE：`id:` + `Last-Event-ID`）。
 *
 * 与旧的 POST-SSE 不同，这里的连接只是「观察者」：断开不会停止后台任务。
 * 网络抖动 / Worker 重启 / 代理空闲超时都按游标续传，不从头重放。
 *
 * 两层看门狗分工：
 * - queueTimeoutMs（默认 25s）：拿到第一条执行证据帧之前，任务可能一直 queued
 *   （Worker 离线 / 被占满）；超时即精确中止，提示「排队超时未被 Worker 领取」；
 * - idleTimeoutMs：离开队列后的业务空闲看门狗（服务端 12s 心跳续命），
 *   超时的语义是「执行流长期无新进展」。
 */
export async function connectJobSse(
  eventsUrl: string,
  onEvent: (event: string, data: Record<string, unknown>) => void,
  options: {
    signal?: AbortSignal
    after?: number
    idleTimeoutMs?: number
    /** 排队看门狗：连接后这么久没有任何执行证据帧即中止；`<= 0` 表示不启用 */
    queueTimeoutMs?: number
    /** 业务空闲超时（放弃等待）时回调；submitJobAndStream 用它把取消送到服务端 */
    onIdleTimeout?: (notice: StreamIdleTimeoutNotice) => void
    /**
     * 空闲超时后的策略：false = StreamIdleTimeoutError 原样上抛（发起方语义：
     * 超时前已向服务端发出取消并放弃等待，继续重连只会骚扰刚被取消的任务）；
     * true / 缺省（未传 onIdleTimeout 的观察型订阅）= 按瞬断重连续传。
     */
    reconnectOnIdleTimeout?: boolean
    /** 每次游标推进都回报给外部订阅者（断点续接的持久化钩子） */
    onEventId?: (id: number) => void
    /** 任务 id：心跳 / 事件帧据此补活性台账（重连后无需 request_started） */
    jobId?: string
    interruptText?: string
    requireSettled?: boolean
  } = {},
): Promise<StreamFrame | undefined> {
  const interruptText = options.interruptText ?? "任务事件连接中断，还没收到完成事件"
  const requireSettled = options.requireSettled ?? true
  const queueTimeoutMs = options.queueTimeoutMs ?? QUEUE_SSE_TIMEOUT_MS
  const reconnectOnIdle = options.reconnectOnIdleTimeout ?? (options.onIdleTimeout === undefined)
  const queueTimeoutError = () =>
    new Error(
      `等待 ${Math.round(queueTimeoutMs / 1000)} 秒仍未见 Worker 领取任务（排队超时）。`
      + "请确认后台执行进程已启动（scripts/start_worker.ps1）后重试。",
    )
  let cursor = Math.max(0, options.after ?? 0)
  // 客户端去重护栏：极端重连重叠窗口下（旧连接迟到帧 + 新连接重放）同一 id
  // 最多交给业务回调一次（exactly-once）；游标之前的帧一律丢弃。
  let highWaterId = cursor
  let settled: StreamFrame | undefined
  let failures = 0
  let serverRetryMs: number | null = null
  // 排队看门狗只挂在「还没见过任何执行证据」的等待上：任一连接收到过执行帧后，
  // 后续重连不再重新挂 25s 计时器（重连静默 ≠ 任务回到队列里）。
  let sawExecution = cursor > 0

  while (!settled) {
    if (options.signal?.aborted) throw new DOMException("Aborted", "AbortError")
    // 内部 controller：排队超时要掐断的是这一条连接，绝不动调用方的 signal
    const controller = new AbortController()
    const abortForCaller = () => controller.abort()
    options.signal?.addEventListener("abort", abortForCaller, { once: true })
    let queueTimedOut = false
    let queueTimer: ReturnType<typeof setTimeout> | undefined
    const clearQueueTimer = () => {
      if (queueTimer !== undefined) {
        clearTimeout(queueTimer)
        queueTimer = undefined
      }
    }
    if (!sawExecution && Number.isFinite(queueTimeoutMs) && queueTimeoutMs > 0) {
      queueTimer = setTimeout(() => {
        queueTimer = undefined
        queueTimedOut = true
        controller.abort()
      }, queueTimeoutMs)
    }
    let lastId: number | null = null
    let frameId: number | null = null
    let fatalError: unknown = null
    try {
      const query = cursor > 0 ? `?after=${cursor}` : ""
      const response = await fetch(`${apiAbsolute(eventsUrl)}${query}`, {
        method: "GET",
        headers: {
          Accept: "text/event-stream",
          "Last-Event-ID": String(cursor),
        },
        cache: "no-store",
        // 与 studioClient.ts 同口径：开启登录态时不丢 session cookie
        credentials: "include",
        signal: controller.signal,
      })
      const contentType = response.headers.get("content-type") || ""
      if (!response.ok || !contentType.includes("text/event-stream") || !response.body) {
        // 4xx / 协议不对是确定性错误，重试也不会变好；5xx 才按瞬断续传。
        if (!response.ok && response.status < 500) fatalError = true
        if (response.ok) {
          fatalError = true
          throw new StudioRequestRejectedError(
            "任务事件流格式不正确（需要 text/event-stream）",
            response.status,
            "",
          )
        }
        await rejectionFrom(response)
      }
      await consumeSseStream(
        response,
        (event, data) => {
          if (!sawExecution && isExecutionEvidence(event, data)) {
            sawExecution = true
            clearQueueTimer()
          }
          // 去重护栏按「当前帧自己的 id」判定：无 id 帧不参与（frameId 在上一帧
          // 派发后已复位），snapshot 携带的是全量重置信号，同样放行。
          const currentId = frameId
          frameId = null
          if (currentId !== null && event !== "snapshot") {
            if (currentId <= highWaterId) return false
            highWaterId = Math.max(highWaterId, currentId)
          }
          onEvent(event, data)
          if (TERMINAL_STREAM_EVENTS.has(event)) {
            settled = { event, data }
            return true
          }
          return false
        },
        interruptText,
        {
          requireSettled: false,
          idleTimeoutMs: options.idleTimeoutMs,
          onIdleTimeout: options.onIdleTimeout,
          onEventId: (id) => {
            lastId = id
            frameId = id
          },
          onRetryMs: (ms) => {
            serverRetryMs = ms
          },
          jobId: options.jobId,
        },
      )
      // 排队超时也可能以「干净 EOF」收场（abort 让挂起的 read 以 done 结束）：
      // 没有任何执行证据就退出订阅，同样是「排队超时未被 Worker 领取」。
      if (queueTimedOut && !sawExecution) throw queueTimeoutError()
      failures = 0
    } catch (error) {
      if (options.signal?.aborted) throw error
      if (queueTimedOut && !sawExecution) throw queueTimeoutError()
      // 空闲超时语义由调用方锁定：发起方（submitJobAndStream）超时前已把取消
      // 送到服务端并放弃等待，此时继续重连是向一个刚被取消的任务反复骚扰——
      // 原样上抛；观察型订阅（未传 onIdleTimeout）保持续传语义。
      if (error instanceof StreamIdleTimeoutError && !reconnectOnIdle) throw error
      if (isAbortError(error)) throw error
      if (fatalError) throw error
      failures += 1
      if (failures > MAX_SSE_RECONNECTS) throw error
      await delay(reconnectDelayMs(failures, serverRetryMs))
      continue
    } finally {
      // 游标推进必须在 finally：catch 的 continue 会跳过 try 之后的普通语句，
      // 把它放在这里，网络异常路径也不会带着旧游标（甚至 after=0）重连重放。
      if (lastId !== null) {
        cursor = Math.max(cursor, lastId)
        options.onEventId?.(cursor)
      }
      clearQueueTimer()
      options.signal?.removeEventListener("abort", abortForCaller)
    }
    if (!settled) {
      // 连接被服务端/代理正常关闭但还没终态：从游标续传，不能当成失败。
      failures += 1
      if (failures > MAX_SSE_RECONNECTS) {
        if (requireSettled) throw new Error(interruptText)
        return undefined
      }
      await delay(reconnectDelayMs(failures, serverRetryMs))
    }
  }
  return settled
}

/**
 * 提交一个 durable job 并订阅它的事件流。
 *
 * 返回最后一个终态帧（done / error / cancelled）。error 事件不抛错——与旧契约一致，
 * 成败由调用方按事件语义收尾；用户取消请调用方显式判断 cancelled。
 */
export async function submitJobAndStream(
  submitPath: string,
  payload: unknown,
  onEvent: (event: string, data: Record<string, unknown>) => void,
  request?: LLMRequestOptions,
  options: { idleTimeoutMs?: number; requireSettled?: boolean; queueTimeoutMs?: number } = {},
): Promise<StreamFrame | undefined> {
  const body = request
    ? {
        ...(payload as Record<string, unknown>),
        request_id: request.requestId,
        client_request_id: request.requestId,
      }
    : payload
  const response = await fetch(`${API_BASE}${submitPath}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(body),
    // 与 studioClient.ts 同口径：开启登录态时不丢 session cookie
    credentials: "include",
    signal: request?.signal,
  })
  const contentType = response.headers.get("content-type") || ""

  // 兼容旧 POST-SSE 路由（body 直接就是事件流）：新路径必须返回 JSON 信封，
  // 但旧 /stream 端点仍可能在灰度期被调用，这一支按原语义就地读帧，不当作失败。
  if (response.ok && contentType.includes("text/event-stream") && response.body) {
    let finalFrame: StreamFrame | undefined
    await consumeSseStream(
      response,
      (event, data) => {
        onEvent(event, data)
        if (TERMINAL_STREAM_EVENTS.has(event)) {
          finalFrame = { event, data }
          return true
        }
        return false
      },
      "流式响应中断，尚未收到完成事件",
      {
        requireSettled: false,
        idleTimeoutMs: options.idleTimeoutMs,
        onIdleTimeout: abandonServerRequestOnIdle(request, projectOfPayload(payload)),
      },
    )
    return finalFrame
  }

  if (!response.ok || !contentType.includes("application/json")) {
    await rejectionFrom(response)
  }
  const envelope = (await response.json()) as JobSubmitEnvelope
  if (!envelope?.job_id) {
    throw new StudioRequestRejectedError(
      String(envelope?.error || "任务没能入队，请重试"),
      response.status,
      "",
    )
  }
  // 拿到真实 job_id 立即回报（reused=true 时它就是被附着的那条旧任务）：
  // 调用方据此让「停止」直调 /api/tasks/{job_id}/cancel，不再依赖反查。
  request?.onJobId?.(envelope.job_id)
  // 登记本地活跃任务：F5 重附着钩子据此跳过本会话已有消费方的任务，
  // 防止同一段文本被双重订阅渲染两遍；流结束（含抛错）后注销。
  registerLocalActiveJob(envelope.job_id)
  try {
    return await connectJobSse(envelope.events_url || `${API_BASE}/tasks/${envelope.job_id}/events`, onEvent, {
      signal: request?.signal,
      after: 0,
      idleTimeoutMs: options.idleTimeoutMs,
      requireSettled: options.requireSettled,
      queueTimeoutMs: options.queueTimeoutMs,
      jobId: envelope.job_id,
      // durable SSE 超时放弃后必须把取消送到服务端，否则付费任务会继续后台空跑
      onIdleTimeout: abandonServerRequestOnIdle(request, projectOfPayload(payload)),
      // 空闲超时 = 已向服务端发出取消并放弃等待：StreamIdleTimeoutError 必须原样
      // 上抛，绝不能当成瞬断继续向一个刚被自己取消的任务反复重连。
      reconnectOnIdleTimeout: false,
    })
  } finally {
    unregisterLocalActiveJob(envelope.job_id)
  }
}

/** 提交并等待最终结果（done 的 payload 原样返回，与旧 postStudioStream 同语义）。 */
export async function submitAndStreamJob<T>(
  submitPath: string,
  payload: unknown,
  onEvent: (event: string, data: StudioStreamEvent & Record<string, unknown>) => void,
  request?: LLMRequestOptions,
  options: { idleTimeoutMs?: number } = {},
): Promise<T> {
  let cancelled = false
  const frame = await submitJobAndStream(
    submitPath,
    payload,
    (event, data) => {
      if (isStreamEventData(data)) onEvent(event, data)
      if (event === "cancelled") cancelled = true
    },
    request,
    { ...options, requireSettled: true },
  )
  if (!frame) throw new Error("流式响应中断，尚未收到完成事件")
  if (cancelled || (frame.data as Record<string, unknown>).cancelled === true) {
    throw new LLMRequestCancelledError(true)
  }
  return frame.data as T
}

/**
 * 全局任务生命周期流：snapshot + task_update + 保活 heartbeat。
 *
 * 观察者契约（与 connectJobSse 的「断言流」刻意不同）：
 * - 瞬断（网络抖动 / 5xx / 空闲看门狗 / EOF）按 `id:` 游标重连，
 *   **退避重试永不放弃**——观察流没有「结算」可言，放弃只会静默失效
 *   （旧实现累计 24 次失败后彻底死亡，只剩 30s 轮询兜底）；
 * - 确定性错误（4xx / 协议不对）直接停：重试不会变好，轮询对账仍在；
 * - 服务端空闲 ≥15s 补一帧 `event:heartbeat`（见 tasks.py
 *   GLOBAL_STREAM_HEARTBEAT_SECONDS），喂 75s 看门狗防误伤；
 *   `: ping` 注释帧只证明连接活着，不重置业务计时（见 consumeSseStream）。
 * 调用方（useTaskEventsStream）永不依赖本函数抛错。
 */
export async function connectGlobalTaskSse(
  project: string | undefined,
  onEvent: (event: string, data: Record<string, unknown>) => void,
  options: { signal?: AbortSignal; after?: number } = {},
): Promise<void> {
  let cursor = Math.max(0, options.after ?? 0)
  // 去重护栏：极端重连重叠窗口下同一 id 的 task_update 最多交给业务回调一次；
  // snapshot 是全量重置信号——按其 cursor 重新对齐游标与水位线。
  let highWaterId = cursor
  let failures = 0
  let serverRetryMs: number | null = null
  while (!options.signal?.aborted) {
    let lastId: number | null = null
    let frameId: number | null = null
    try {
      const query = new URLSearchParams()
      if (project) query.set("project", project)
      if (cursor > 0) query.set("after", String(cursor))
      const response = await fetch(`${API_BASE}/tasks/events?${query.toString()}`, {
        method: "GET",
        headers: { Accept: "text/event-stream", "Last-Event-ID": String(cursor) },
        cache: "no-store",
        // 与 studioClient.ts 同口径：开启登录态时不丢 session cookie
        credentials: "include",
        signal: options.signal,
      })
      const contentType = response.headers.get("content-type") || ""
      // 确定性失败：4xx（404/401 等）或 200 但协议不对。直接停，不再重试。
      if (!response.ok && response.status < 500) return
      if (response.ok && (!contentType.includes("text/event-stream") || !response.body)) return
      // 5xx：按瞬断处理，走重连。
      if (!response.ok) await rejectionFrom(response)
      await consumeSseStream(
        response,
        (event, data) => {
          const currentId = frameId
          frameId = null
          if (event === "snapshot") {
            // 服务端游标重置信号（台账清理 / 换库后）：按 snapshot.cursor 对齐
            const snapCursor = typeof data.cursor === "number" && Number.isFinite(data.cursor)
              ? data.cursor
              : null
            if (snapCursor !== null && snapCursor >= 0) {
              cursor = snapCursor
              highWaterId = cursor
            }
            onEvent(event, data)
            return false
          }
          if (currentId !== null) {
            if (currentId <= highWaterId) return false
            highWaterId = Math.max(highWaterId, currentId)
          }
          onEvent(event, data)
          return false
        },
        "任务事件连接中断",
        {
          requireSettled: false,
          idleTimeoutMs: 75_000,
          onEventId: (id) => {
            lastId = id
            frameId = id
          },
          onRetryMs: (ms) => {
            serverRetryMs = ms
          },
        },
      )
      failures = 0
    } catch (error) {
      if (options.signal?.aborted || isAbortError(error)) return
      failures += 1
    }
    if (lastId !== null) cursor = Math.max(cursor, lastId)
    // 抖动退避封顶 10s：观察流永不放弃，但也不能在多实例同时断线时形成同步重连风暴
    await delay(reconnectDelayMs(Math.max(1, failures), serverRetryMs, 10_000))
  }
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
 * force 只用于「重新提取」：跳过服务端缓存、照常调用模型。服务端单章分支本来就读
 * `body.force`，这里带上它，单章路径才有与多章一致的「显式重跑」语义。
 */
export async function streamAssetExtractFlow(
  dramaPath: string | undefined,
  ep: number,
  handlers: AssetExtractHandlers,
  request?: LLMRequestOptions,
  force: boolean = false,
): Promise<AssetExtractResult> {
  // 新架构：POST /assets/extract/jobs 入队，再订阅 durable SSE。断线/刷新不掉任务，
  // 活动性由服务端 job_events 决定，不再靠「前端连接还挂着」。
  const frame = await submitJobAndStream(
    "/assets/extract/jobs",
    {
      project: dramaPath,
      chapter: ep,
      ...(force ? { force: true } : {}),
    },
    (event, parsed) => handlers.onEvent?.(event, parsed),
    request,
  )
  if (!frame) throw new Error("提取过程中断，还没收到资产清单")

  let payload: AssetListResponse | null = null
  let cancelled = false
  if (frame.event === "done" && isObject(frame.data)) {
    const value = frame.data.payload
    if (isAssetListResponse(value)) payload = value
    else throw new Error("提取结束，但没有收到资产清单")
  } else if (frame.event === "cancelled") {
    const value = frame.data.payload
    if (isAssetListResponse(value)) payload = value
    cancelled = true
  } else if (frame.event === "error") {
    throw new ApiError(extractFailureText(frame.data, 200), 200, frame.data)
  } else {
    throw new Error("提取结束，但没有收到资产清单")
  }
  return { payload, cancelled }
}

/**
 * done / cancelled 的 payload → 多章结果。
 *
 * 只认契约里必须存在的两个形状（chapters 是数组、summary 是对象）；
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
  if (!record || !Array.isArray(record.chapters)) return null
  const summary = record.summary
  if (typeof summary !== "object" || summary === null || Array.isArray(summary)) return null
  return {
    chapters: record.chapters as AssetExtractChapterResult[],
    summary: summary as AssetExtractSummary,
    cancelled: cancelled || record.cancelled === true,
  }
}

/**
 * 多章资产提取的流式消费（C-ASSET-MULTI@1）。
 *
 * 一个请求覆盖 N 章：每个事件都带 ep / index / total，阶段用 phase 区分清单与提示词。
 * 这里只读帧、把事件原样交给调用方、收集 done / cancelled 的 chapters + summary；
 * 非 2xx / 非事件流 / error 事件一律抛 ApiError，页面按单章同一套错误处理。
 * 单章路径（streamAssetExtractFlow）与解析逐字不动。
 */
export async function streamAssetExtractManyFlow(
  dramaPath: string | undefined,
  eps: number[],
  handlers: AssetExtractHandlers,
  request?: LLMRequestOptions,
  force: boolean = false,
): Promise<AssetExtractManyResult> {
  const frame = await submitJobAndStream(
    "/assets/extract/jobs",
    {
      project: dramaPath,
      chapters: eps,
      ...(force ? { force: true } : {}),
    },
    (event, parsed) => handlers.onEvent?.(event, parsed),
    request,
  )
  if (!frame) throw new Error("提取过程中断，还没收到资产清单")

  if (frame.event === "done") {
    const settled = assetExtractManyPayloadOf(frame.data.payload, false)
    if (!settled) throw new Error("提取结束，但没有收到资产清单")
    return settled
  }
  if (frame.event === "cancelled") {
    const settled = assetExtractManyPayloadOf(frame.data.payload, true)
    if (!settled) throw new Error("提取已停止，但没有收到已完成的章")
    return settled
  }
  if (frame.event === "error") {
    throw new ApiError(extractFailureText(frame.data, 200), 200, frame.data)
  }
  throw new Error("提取结束，但没有收到资产清单")
}
