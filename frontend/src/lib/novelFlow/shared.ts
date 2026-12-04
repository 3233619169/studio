/**
 * novelFlow · shared（由 .tmp/exec/a2/split-novel-flow.mjs 从 novelFlow.ts 机械拆分）。
 * 依赖方向：shared → types；本文件不被入口 barrel 二次加工。
 */

import type { PromptStatus, PromptsPreflightResponse, VideoModelChapterNotices } from "@/api/streaming"
import type { StyleModel } from "@/types"
import type { DegradedKind, FailureAdvice, FlowAction, FlowChapterPreview, FlowChapterScriptStatus, FlowMessage, FlowPatch, FlowRequestState, FlowSkill, FlowSkillId, FlowState, FlowStep, MessageDraft, RequestOutcome, RequestStatusTone, SeqCarrier, StoryboardAssetStats, StyleLockLike, StyleNumbers, StyleSwitchDecision } from "./types"
import { SEQ_FIELD } from "./types"

export const FLOW_SKILLS: {
  planner_read: FlowSkill // { id: "planner",    name: "drama-planner",    action: "读原著" }
  planner_plan: FlowSkill // { id: "planner",   name: "drama-planner",    action: "章节规划" }
  writer_script: FlowSkill // { id: "writer",    name: "drama-writer",     action: "写剧本" }
  assets: FlowSkill // { id: "assets",     name: "drama-assets",     action: "资产清单" }
  storyboard: FlowSkill // { id: "storyboard",  name: "drama-storyboard", action: "出分镜" }
} = {
  planner_read: { id: "planner", name: "drama-planner", action: "读原著" },
  planner_plan: { id: "planner", name: "drama-planner", action: "章节规划" },
  writer_script: { id: "writer", name: "drama-writer", action: "写剧本" },
  // 资产清单是写剧本与出分镜之间的独立一步：只登记与定号，不自动出图
  assets: { id: "assets", name: "drama-assets", action: "资产清单" },
  storyboard: { id: "storyboard", name: "drama-storyboard", action: "出分镜" },
}

/** 每种降级的用户可见文案。缺失/未知 kind 回落到 DEGRADED_FALLBACK_TEXT。 */

const DEGRADED_KIND_TEXT: Record<DegradedKind, string> = {
  asset_list_model_failed: "已降级完成：模型这一步没成功，已用规则结果生成清单",
  asset_no_key: "已降级完成：没有配置模型，已用规则结果生成清单；去设置里填好模型配置后可以重新生成",
  asset_prompt_batch: "已降级完成（提示词没做完）：这一批提示词没有写回，保留了原有内容；清单已保存",
}

const DEGRADED_FALLBACK_TEXT = "已降级完成：模型这一步没成功，已用规则结果兜底，清单已保存"

/** 运行时收窄：只认这三种，其余（含缺失）一律当没给。 */

function degradedKindOf(value: unknown): DegradedKind | undefined {
  return value === "asset_list_model_failed"
    || value === "asset_no_key"
    || value === "asset_prompt_batch"
    ? value
    : undefined
}

function requestOutcomeOf(ok: unknown, degraded: unknown): RequestOutcome {
  // 缺字段不臆断失败（既有口径）；只有明确 ok:false 才往下分降级/失败
  if (ok !== false) return "done"
  return degraded === true ? "degraded" : "failed"
}

/** 收尾结果 → 请求状态。生命周期事件与资产 done 共用这一处映射，避免两套判据。 */

export function requestStateOf(
  outcome: RequestOutcome,
  elapsedMs: number | null,
  detail?: string,
  degradedKind?: DegradedKind,
): FlowRequestState {
  if (outcome === "degraded") {
    return degradedKind
      ? { status: "done", elapsedMs, degraded: true, degradedKind }
      : { status: "done", elapsedMs, degraded: true }
  }
  if (outcome === "failed") {
    return detail
      ? { status: "failed", elapsedMs, detail }
      : { status: "failed", elapsedMs }
  }
  return { status: "done", elapsedMs }
}

function elapsedSecondsText(elapsedMs: number): string {
  const seconds = elapsedMs / 1000
  return seconds >= 10 ? `${Math.round(seconds)} 秒` : `${seconds.toFixed(1)} 秒`
}

/**
 * 状态条的一句话（唯一映射点）。
 * 失败要带上真实原因；降级完成要让人知道「产物在」，不能显示成没成功。
 */

export function requestStatusText(request: FlowRequestState): string {
  if (request.status === "waiting") return "正在把请求发给大模型…"
  if (request.status === "streaming") return "大模型已响应，正在输出…"
  if (request.status === "done") {
    if (request.degraded) {
      // 按后端给的降级类别挑措辞；未知/缺失回落通用句，绝不显示原始枚举值。
      return request.degradedKind
        ? DEGRADED_KIND_TEXT[request.degradedKind]
        : DEGRADED_FALLBACK_TEXT
    }
    return request.elapsedMs === null
      ? "本轮完成"
      : `本轮完成，用时 ${elapsedSecondsText(request.elapsedMs)}`
  }
  return request.detail ? request.detail : "这次请求没成功"
}

export function requestStatusTone(request: FlowRequestState): RequestStatusTone {
  if (request.status === "failed") return "error"
  if (request.status === "done") return request.degraded ? "info" : "success"
  return "muted"
}

/**
 * 视频提示词的三态（C-FRONTEND-PROMPTS@1）：
 * - missing：还没生成过；
 * - ok：产物与当前源一致；
 * - stale：产物存在但源或产物已变，需要重新生成。
 *
 * 真源始终是后端按编译锁哈希判定的磁盘状态；这里只是最近一次结果的缓存。
 * 类型的唯一定义在 `api/streaming.ts`，本模块只转发（见文件顶部的 re-export）。
 */


export function promptPreflightNotices(preflight: PromptsPreflightResponse): string[] {
  const missing = [...new Set(preflight.missing_fields ?? [])]
  const needsRefresh = (preflight.stale_fields?.length ?? 0) > 0
  // 缺内容不再等于「不能生成」：只要 can_compile 为真，它就是提醒而不是阻断
  const blocking = preflight.can_compile === false
  const missingPreview = missing.slice(0, 6).join("、")
  const missingMore = missing.length > 6 ? `…（仅列前 6 项，共 ${missing.length} 项）` : ""
  const notices = missing.length > 0
    ? [`${blocking ? "阻断（FAIL）" : "提醒（WARN）"}：${needsRefresh ? "当前空缺字段" : "内容待补全"}（${missing.length} 项）：${missingPreview}${missingMore}${
        blocking ? "" : "；可直接生成占位稿，未填处原样保留占位符"
      }`]
    : []
  for (const [items, prefix] of [
    [preflight.blockers, "阻断（FAIL）"],
    [preflight.warnings, "提醒（WARN）"],
  ] as const) {
    for (const item of items) {
      // 仅合并已由完整字段表表达的重复完整性诊断，不吞 JSON 错误或任何质量规则。
      const completeness = /^(h3|preflight)\.model$/.test(item.code)
        && /还有\s*\d+\s*处没填/.test(item.message)
      if (missing.length > 0 && completeness) continue
      const text = [...new Set([item.message.trim(), item.hint.trim()].filter(Boolean))].join("；")
      notices.push(`${prefix}：${text}`)
    }
  }
  return [...new Set(notices)]
}

/** 内容就绪与提示词编译分开表述；编译锁有效不代表已经可出片。 */

export function promptStateLabel(status: PromptStatus, preflight?: PromptsPreflightResponse): {
  label: string
  tone: "muted" | "success" | "destructive"
} {
  if ((preflight?.stale_fields?.length ?? 0) > 0) {
    return { label: "分段资料待刷新", tone: "destructive" }
  }
  if (preflight?.readiness === "draft") {
    return {
      label: "分镜真源未生成",
      tone: "muted",
    }
  }
  if (preflight?.readiness === "needs_completion") {
    return { label: "内容待补全", tone: "muted" }
  }
  if (preflight?.readiness === "blocked") {
    const count = preflight.blockers?.length ?? 0
    return { label: count > 0 ? `校验未通过（${count} 项）` : "校验未通过", tone: "destructive" }
  }
  switch (status) {
    case "ok":
      return { label: "分镜提示词已就绪", tone: "success" }
    case "stale":
      return { label: "分镜已变更，需刷新提示词", tone: "destructive" }
    default:
      return { label: "分镜草稿已保存", tone: "muted" }
  }
}

/** 运行时收窄：只认契约里的三态，其余值一律当没给。 */

export function isPromptStatus(value: unknown): value is PromptStatus {
  return value === "missing" || value === "ok" || value === "stale"
}

/** 思考内容单条上限：合并后仍只留这么多字，避免把消息区撑爆 */

export const FLOW_THINKING_TEXT_LIMIT = 20000

/** 思考内容被截断 / 后端提示过长时统一追加的一句人话 */

export const FLOW_THINKING_TRUNCATED_NOTE = "（思考内容较长，后面省略）"

/**
 * 「思考内容过长、模型仍在生成」的心跳提示。
 *
 * 与 FLOW_THINKING_TRUNCATED_NOTE 的区别：后者是「后面不再给了」的一次性收尾，
 * 前者是后端每隔一会儿报一次已省略的字数（N 会持续变大）——
 * 界面上只保留最后一次计数，不堆叠出十几句相同的话。
 */

export function flowThinkingOmittedNote(omittedChars: number): string {
  return `…（思考内容过长，已省略约 ${omittedChars} 字，模型仍在生成）`
}

/** 尾巴上那条省略提示：心跳刷新计数时先把它摘掉，避免同义句堆叠 */

const FLOW_THINKING_OMITTED_TAIL = /…（思考内容过长，已省略约 \d+ 字，模型仍在生成）$/

/**
 * 重开一轮 / 回到成功态时，三个失败字段必须一起清，避免上一轮的
 * 「余额不足」留到下一次成功或另一次失败上。
 */

export const NO_FAILURE = { error: "", errorHint: "", errorDetail: "" } as const

export const initialFlowState: FlowState = {
  phase: "idle",
  step: null,
  messages: [],
  episodes: [],
  plan: null,
  scriptChars: 0,
  ...NO_FAILURE,
  request: { status: "idle", elapsedMs: null },
  scriptStatus: {},
  scriptIssues: {},
  assetLocked: {},
  storyboardStatus: {},
  storyboardIssues: {},
  storyboardWarnings: {},
  storyboardAssetStats: {},
  segmentNotices: {},
  storyboardShots: {},
  promptStatus: {},
}

/** 消息流上限（行为 1）：只保留最近 N 条，丢弃最旧的 */

export const FLOW_MESSAGE_LIMIT = 400

/* ------------------------------------------------------------------------ *
 * 内部工具：unknown 的安全收窄（禁止 any）
 * ------------------------------------------------------------------------ */


export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

/** 读一个可选的嵌套对象；不是对象时给空对象，避免调用点反复判空。 */

export function recordOf(value: unknown): Record<string, unknown> {
  return isRecord(value) ? value : {}
}

function toInteger(value: unknown): number | null {
  if (typeof value !== "number" || !Number.isFinite(value)) return null
  return Math.trunc(value)
}

/**
 * 只接受正整数本身：字符串、小数、NaN 与负数一律不接受（返回 null，不截断、不转换）。
 * 契约 C-FRONTEND-VIDEO-MODEL@2：ep 非正整数时对应的段长消息必须原样返回。
 */

export function toPositiveInt(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value > 0 ? value : null
}

/**
 * 既有口径：后端只发整数，收到小数时按整数化处理而不是判脏
 * （chapterOfWork 与其它既有 per-chapter 动作沿用此语义，保持既有单测不变）。
 */

export function toIntegerPositive(value: unknown): number | null {
  const parsed = toInteger(value)
  return parsed !== null && parsed > 0 ? parsed : null
}

export function toNonNegativeInt(value: unknown): number | null {
  const parsed = toInteger(value)
  return parsed !== null && parsed >= 0 ? parsed : null
}

export function toPositiveNumber(value: unknown): number | null {
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0) return null
  return value
}

/**
 * 两组文案逐条相等（含都为空）。用于「同一轮重复收尾不造新对象」的判断：
 * 重复 done 带相同提醒时必须返回原引用，界面上的展开状态才不会重置。
 */

export function sameTextList(a: readonly string[] | undefined, b: readonly string[] | undefined): boolean {
  const left = a ?? []
  const right = b ?? []
  if (left.length !== right.length) return false
  for (let index = 0; index < left.length; index += 1) {
    if (left[index] !== right[index]) return false
  }
  return true
}

/** 两份段长条目是否逐条相同（warnings / errors 各自保序比较；缺项视为不同） */

export function sameNotices(
  a: VideoModelChapterNotices | undefined,
  b: VideoModelChapterNotices,
): boolean {
  if (!a) return false
  return sameTextList(a.warnings, b.warnings) && sameTextList(a.errors, b.errors)
}

export function readSeq(state: FlowState): number {
  const carrier = state as unknown as SeqCarrier
  const stored = carrier[SEQ_FIELD]
  if (typeof stored === "number" && Number.isFinite(stored) && stored >= 0) return Math.trunc(stored)
  const last = state.messages[state.messages.length - 1]
  return last ? last.seq : 0
}

export function withSeq(state: FlowState, seq: number): FlowState {
  return Object.assign({}, state, { [SEQ_FIELD]: seq })
}

/* ------------------------------------------------------------------------ *
 * 章列表与消息流的归并
 * ------------------------------------------------------------------------ */

/** 按 chapter 升序去重：同 chapter 后到覆盖先到（行为 1）。不设条数上限。 */

export function mergeChapters(
  current: readonly FlowChapterPreview[],
  incoming: readonly FlowChapterPreview[],
): FlowChapterPreview[] {
  const byChapter = new Map<number, FlowChapterPreview>()
  for (const chapter of current) byChapter.set(chapter.chapter, chapter)
  for (const chapter of incoming) byChapter.set(chapter.chapter, chapter)
  return Array.from(byChapter.values()).sort((a, b) => a.chapter - b.chapter)
}

/**
 * 相邻重复判定：同一个技能、同一种 kind、同一段文本连续到达两次，只保留第一条。
 *
 * 场景：SSE 重连 / 后端重复派发 say、progress 时会原样重发同一句话，
 * 界面上就会并排出现两行逐字相同的「正在让模型读这一批原著」。
 * 只对过程提示类（progress / skill）生效：换技能、换 kind、换章一律不算重复
 * （不得跨技能去重）；正文 / 思考 / 错误各有自己的合并与追加语义，不在这里拦截。
 */

function isAdjacentDuplicate(last: FlowMessage | undefined, draft: MessageDraft): boolean {
  if (!last) return false
  if (draft.kind !== "progress" && draft.kind !== "skill") return false
  if (last.kind !== draft.kind) return false
  if (last.skill.id !== draft.skill.id || last.skill.action !== draft.skill.action) return false
  if ((last.chapter ?? null) !== (draft.chapter ?? null)) return false
  return last.text === draft.text
}

/**
 * 追加若干条消息（每条 seq 递增），并把消息流裁到 FLOW_MESSAGE_LIMIT 条。
 *
 * 相邻重复的过程提示在这里直接丢弃（幂等）：全部被丢弃时不造新数组，
 * 保持同一引用，界面不会因为一条重复事件白重渲染一次。
 */

function appendMessages(
  state: FlowState,
  drafts: readonly MessageDraft[],
): { messages: FlowMessage[]; seq: number } {
  let seq = readSeq(state)
  let last = state.messages[state.messages.length - 1]
  const added: FlowMessage[] = []
  for (const draft of drafts) {
    if (isAdjacentDuplicate(last, draft)) continue
    seq += 1
    const message: FlowMessage = {
      seq,
      skill: draft.skill,
      text: draft.text,
      kind: draft.kind,
    }
    // 只有 episode 消息才带 episode 字段，避免其它消息出现无意义的 undefined 键
    if (draft.episode) message.episode = draft.episode
    // 场景卡同理：只有 preview 落成的消息才带 scene，正文消息保持干净
    if (draft.scene) message.scene = true
    // 只有多章资产提取的消息才带章号，单章消息不出现无意义的 undefined 键
    if (draft.chapter !== undefined) message.chapter = draft.chapter
    if (draft.phase !== undefined) message.phase = draft.phase
    // 规划轨迹（trace_step）专用：只有带结构化步骤的消息才挂 trace
    if (draft.trace) message.trace = draft.trace
    added.push(message)
    last = message
  }

  // 全被去重：同一引用（幂等），seq 也不推进
  if (added.length === 0) return { messages: state.messages, seq: readSeq(state) }

  const merged = state.messages.concat(added)
  const messages =
    merged.length > FLOW_MESSAGE_LIMIT ? merged.slice(merged.length - FLOW_MESSAGE_LIMIT) : merged
  return { messages, seq }
}

/**
 * 在既有状态上打补丁。
 *
 * 用 `=== undefined` 而不是 `??` 判断 plan / step，因为它们的合法值包含 null。
 * seq 未显式给出时沿用状态里的当前值，保证「没有新消息就不推进序号」。
 */

export function commit(state: FlowState, patch: FlowPatch, seq?: number): FlowState {
  const next: FlowState = {
    phase: patch.phase ?? state.phase,
    step: patch.step === undefined ? state.step : patch.step,
    messages: patch.messages ?? state.messages,
    episodes: patch.episodes ?? state.episodes,
    plan: patch.plan === undefined ? state.plan : patch.plan,
    scriptChars: patch.scriptChars ?? state.scriptChars,
    error: patch.error ?? state.error,
    errorHint: patch.errorHint ?? state.errorHint,
    errorDetail: patch.errorDetail ?? state.errorDetail,
    request: patch.request ?? state.request,
    scriptStatus: patch.scriptStatus ?? state.scriptStatus,
    scriptIssues: patch.scriptIssues ?? state.scriptIssues,

    assetLocked: patch.assetLocked ?? state.assetLocked,
    storyboardStatus: patch.storyboardStatus ?? state.storyboardStatus,
    storyboardIssues: patch.storyboardIssues ?? state.storyboardIssues,
    storyboardWarnings: patch.storyboardWarnings ?? state.storyboardWarnings,
    storyboardAssetStats: patch.storyboardAssetStats ?? state.storyboardAssetStats,
    segmentNotices: patch.segmentNotices ?? state.segmentNotices ?? {},
    storyboardShots: patch.storyboardShots ?? state.storyboardShots,
    promptStatus: patch.promptStatus ?? state.promptStatus,
  }
  return withSeq(next, seq === undefined ? readSeq(state) : seq)
}

/** 追加消息 + 打补丁：消息流是主产物，其余字段按需覆盖。 */

export function appendFrom(
  state: FlowState,
  drafts: readonly MessageDraft[],
  patch: FlowPatch = {},
): FlowState {
  const { messages, seq } = appendMessages(state, drafts)
  return commit(state, { ...patch, messages }, seq)
}

/* ------------------------------------------------------------------------ *
 * 请求状态与思考过程（行为 9）
 *
 * 三类事件与既有事件同一条通道，plan / script 两条流都可能出现：
 * - request_started  → waiting（请求已发出，等模型接手）
 * - thinking         → 相邻思考合并进一条淡灰消息
 * - request_finished → done / failed，并记下这一轮用时
 * 另外 thinking_truncated 只给最后一条思考补一句「后面省略」。
 * 其它未知事件一律原样返回。
 * ------------------------------------------------------------------------ */

/** 收到模型的第一段输出：等待中的请求转为「已响应」。 */

export function requestWithModelOutput(current: FlowRequestState): FlowRequestState {
  return current.status === "waiting" ? { status: "streaming", elapsedMs: null } : current
}

/**
 * 一轮结束时的收尾：只有「等待中 / 输出中」才需要收敛。
 *
 * 后端若没发 request_finished（旧版本或中途断线），状态条不能永远停在
 * 「大模型已响应，正在输出…」；已经结束（done / failed）的请求也不被后来的
 * 流程失败覆盖，避免把「这一轮请求成功了」说成「没成功」。
 */

export function settleRequest(
  current: FlowRequestState,
  status: "done" | "failed" | "idle",
): FlowRequestState {
  if (current.status !== "waiting" && current.status !== "streaming") return current
  if (status === "idle") return { status: "idle", elapsedMs: null }
  return { status, elapsedMs: current.elapsedMs }
}

/**
 * 链级终态（finished / failed / cancelled）时收回「这一章还在写 / 还在出分镜」的标记。
 *
 * scriptStatus / storyboardStatus 的 running 是页面判定「正在生成」的唯一口径：
 * 章节规划任务卡、章节钻取画布、停止按钮、连出队列的下一章选择都读它。
 * 只要有一条退出路径没落到 done / failed / reset（换代提前 return、连接被掐、
 * 后端还在收尾时用户点了停止、SSE 结算帧丢失），那一章就会永远显示生成中，
 * 且「停止生成」点了也不动——这正是这类 bug 的根因，不该靠每个调用点自觉补一刀。
 *
 * 规则：
 * - 只动 running；已落账的 done / failed 原样保留（成果与失败原因与收尾无关）；
 * - 没有 running 时返回同一引用，保住既有幂等断言与展开状态，不制造额外重渲染。
 */

export function releaseRunningChapters(state: FlowState): FlowPatch {
  const withoutRunning = (
    map: Record<number, FlowChapterScriptStatus>,
  ): Record<number, FlowChapterScriptStatus> => {
    if (!Object.values(map).includes("running")) return map
    const next: Record<number, FlowChapterScriptStatus> = {}
    for (const [key, value] of Object.entries(map)) {
      if (value !== "running") next[Number(key)] = value
    }
    return next
  }
  // 逐章说明（失败原因）跟着它标记的章一起收回：挂在「没在写」的章上没有意义，
  // 口径与 episode_reset 一致。分镜的镜头数据 / 提醒属于结果数据，不在收尾时连带删除。
  const withoutEps = <T,>(
    map: Record<number, T>,
    status: Record<number, FlowChapterScriptStatus>,
  ): Record<number, T> => {
    const dropped = Object.keys(status).filter((key) => status[Number(key)] === "running")
    if (dropped.length === 0) return map
    const next = { ...map }
    for (const key of dropped) delete next[Number(key)]
    return next
  }
  const scriptStatus = withoutRunning(state.scriptStatus)
  const storyboardStatus = withoutRunning(state.storyboardStatus)
  return {
    scriptStatus,
    storyboardStatus,
    scriptIssues: withoutEps(state.scriptIssues, state.scriptStatus),
    storyboardIssues: withoutEps(state.storyboardIssues, state.storyboardStatus),
  }
}

/**
 * 新的模型阶段开始时，把上一轮已经结束的请求状态清掉。
 *
 * 章节规划跑完后状态条停在「本轮完成，用时 X」，紧接着就是写剧本。
 * 如果只等后端的 request_started，事件稍晚或丢失时状态条会一直黏着上一轮的用时。
 * - 读原著是本地解析、不发模型请求，保持原状；
 * - waiting / streaming 说明那一轮还没结束，不被新的 start 打断。
 */

export function beginRequestStage(current: FlowRequestState, step: FlowStep): FlowRequestState {
  if (step === "read_source") return current
  if (current.status === "done" || current.status === "failed") {
    return { status: "waiting", elapsedMs: null }
  }
  return current
}

/**
 * 去掉末尾的「提示句」，便于合并时重新计算长度（避免提示被重复叠加）。
 *
 * 末尾可能挂着两种提示：省略心跳（…已省略约 N 字…）与截断收尾（后面省略）。
 * 新思考到达时两种都先摘掉：它们是给「当前这一段」的注解，不该夹在新内容中间。
 */

function stripThinkingNote(text: string): string {
  const withoutOmitted = text.replace(FLOW_THINKING_OMITTED_TAIL, "")
  return withoutOmitted.endsWith(FLOW_THINKING_TRUNCATED_NOTE)
    ? withoutOmitted.slice(0, withoutOmitted.length - FLOW_THINKING_TRUNCATED_NOTE.length)
    : withoutOmitted
}

/** 超过单条上限就截断并标注；不超就原样返回。 */

function capThinkingText(text: string): string {
  if (text.length <= FLOW_THINKING_TEXT_LIMIT) return text
  return text.slice(0, FLOW_THINKING_TEXT_LIMIT) + FLOW_THINKING_TRUNCATED_NOTE
}

/**
 * 写入一段思考文本。
 *
 * 相邻（且同一技能）的思考必须合并进同一条消息：模型会一小段一小段地吐思考，
 * 一片一条会把消息区刷爆，也会让 400 条上限提前挤掉正文。
 * 合并时 seq 不变，因此界面上的折叠状态不会因为追加内容而重置。
 */

function appendThinking(
  state: FlowState,
  skill: FlowSkill,
  text: string,
  ep?: number,
): FlowState {
  const last = state.messages[state.messages.length - 1]
  // 合并必须同技能、同章：多章提取时第 1 章的思考与第 2 章的思考各自成条，绝不拼接
  if (
    last &&
    last.kind === "thinking" &&
    last.skill.id === skill.id &&
    (last.chapter ?? null) === (ep ?? null)
  ) {
    // 已经到达上限时，这里的合并结果与原文一致，直接返回（不再造新对象）
    const merged = capThinkingText(stripThinkingNote(last.text) + text)
    if (merged === last.text) return state
    const messages = state.messages.slice()
    messages[messages.length - 1] = { ...last, text: merged }
    return commit(state, { messages })
  }
  return appendFrom(state, [{ skill, kind: "thinking", text: capThinkingText(text), chapter: ep }])
}

/**
 * 写入一段剧本正文。
 *
 * 同一技能的正文增量（log 事件每 48 字一条）必须合并进最后一条正文消息：
 * 一段一条会把消息区刷出几十个重复的技能标签，也会让 400 条上限提前挤掉内容。
 * 合并时 seq 不变，界面上的打字效果从已有文本的游标续写，观感是连续的水流。
 * 场景卡（带 scene 标记的正文块）是独立展示块，正文流不得拼进去——遇到场景卡
 * 之后到达的增量另起一条。patch（阶段 / 字数 / 请求状态）两条路径都要照常生效。
 */

export function appendScriptText(
  state: FlowState,
  skill: FlowSkill,
  text: string,
  patch: FlowPatch = {},
  ep?: number,
): FlowState {
  const last = state.messages[state.messages.length - 1]
  // 正文合并同样按章隔离：多章提取时不同章的 JSON 正文不得拼进同一条
  if (
    last &&
    last.kind === "text" &&
    !last.scene &&
    last.skill.id === skill.id &&
    (last.chapter ?? null) === (ep ?? null)
  ) {
    const messages = state.messages.slice()
    messages[messages.length - 1] = { ...last, text: last.text + text }
    return commit(state, { ...patch, messages })
  }
  return appendFrom(state, [{ skill, kind: "text", text, chapter: ep }], patch)
}

/** 后端提示「思考被截断」：在最后一条思考末尾补一句人话；没有思考块就不造。 */

function markThinkingTruncated(state: FlowState, ep?: number): FlowState {
  const last = state.messages[state.messages.length - 1]
  if (!last || last.kind !== "thinking") return state
  // 多章时只给同一章的最后一条思考补说明，不跨章改上一条
  if ((last.chapter ?? null) !== (ep ?? null)) return state
  if (last.text.endsWith(FLOW_THINKING_TRUNCATED_NOTE)) return state
  const messages = state.messages.slice()
  messages[messages.length - 1] = {
    ...last,
    text: last.text + FLOW_THINKING_TRUNCATED_NOTE,
  }
  return commit(state, { messages })
}

/**
 * 后端心跳「这段思考太长、已经省略了 N 字，但模型还在写」。
 *
 * 三种落法：
 * - 已有同章思考块 → 把提示挂在它末尾；同一字数不重复追加（事件重发幂等），
 *   字数变大时只刷新最后一句，不堆出一串同义句；
 * - 还没有思考块 → 单独造一条 kind="thinking" 的消息，让「省略了内容」有地方落；
 * - 跨章（ep 不同）→ 不挂到上一条，另造一条，绝不把第 2 章的提示写进第 1 章。
 *
 * 只动 thinking 消息本身，不碰正文 text 的合并逻辑。
 */

function markThinkingOmitted(
  state: FlowState,
  omittedChars: number,
  skill: FlowSkill,
  ep?: number,
): FlowState {
  const note = flowThinkingOmittedNote(omittedChars)

  // 从后往前找最后一条同章思考消息；找不到就另起一条
  let index = -1
  for (let cursor = state.messages.length - 1; cursor >= 0; cursor -= 1) {
    const message = state.messages[cursor]
    if (message.kind !== "thinking") continue
    if ((message.chapter ?? null) !== (ep ?? null)) continue
    index = cursor
    break
  }
  if (index === -1) {
    return appendFrom(state, [{ skill, kind: "thinking", text: note, chapter: ep }])
  }

  const last = state.messages[index]
  // 同一个 omitted_chars 重复到达：句子已经在末尾，保持同一引用，不重复追加
  if (last.text.endsWith(note)) return state
  // 心跳刷新计数：先摘掉旧的省略提示，只留最新一条
  const messages = state.messages.slice()
  messages[index] = { ...last, text: last.text.replace(FLOW_THINKING_OMITTED_TAIL, "") + note }
  return commit(state, { messages })
}

/**
 * 处理请求状态与思考相关事件。
 *
 * 返回 undefined 表示「不是这类事件」，交给各自的 reducer 继续判断；
 * 返回 FlowState 表示已处理完。未识别的事件不会走到这里，也就不会改状态。
 */

export function reduceLifecycleEvent(
  state: FlowState,
  event: string,
  data: Record<string, unknown>,
  skill: FlowSkill,
  ep?: number,
): FlowState | undefined {
  switch (event) {
    case "request_started":
      return commit(state, { request: { status: "waiting", elapsedMs: null } })

    case "thinking": {
      const text = typeof data.text === "string" ? data.text : ""
      // 空思考不造块：模型没给出内容时，界面不能假装有
      if (!text.trim()) return state
      const withThinking = appendThinking(state, skill, text, ep)
      const request = requestWithModelOutput(withThinking.request)
      // 思考内容没变、请求状态也没变时保持同一引用，调用方不必重渲染
      if (withThinking === state && request === state.request) return state
      return commit(withThinking, { request })
    }

    case "thinking_truncated":
      return markThinkingTruncated(state, ep)

    case "thinking_omitted": {
      const omittedChars = toNonNegativeInt(data.omitted_chars)
      // 后端没给可信字数就不改界面：不编造省略量
      if (omittedChars === null) return state
      const withNote = markThinkingOmitted(state, omittedChars, skill, ep)
      // 省略事件同样说明模型还在生成：等待中的请求转为「已响应」
      const request = requestWithModelOutput(withNote.request)
      if (withNote === state && request === state.request) return state
      return commit(withNote, { request })
    }

    case "request_finished": {
      const elapsedMs = toNonNegativeInt(data.elapsed_ms)
      // ok=false 且 degraded=true：模型没成功，但规则兜底产物已落盘 —— 显示降级完成。
      // ok=false 且没 degraded：真失败，保留上一段 error 事件给的 detail。
      const outcome = requestOutcomeOf(data.ok, data.degraded)
      return commit(state, {
        request: requestStateOf(
          outcome,
          elapsedMs,
          state.request.detail,
          degradedKindOf(data.degraded_kind),
        ),
      })
    }

    default:
      return undefined
  }
}

/**
 * 约多少段：round(seconds / ((min+max)/2))，夹在 1..99；输入不可用时返回 null。
 *
 * 边界（验收 ⑦）：numbers 为 null / 区间非正数 → null；seconds 为 null → null；
 * 极小值（round 结果 < 1）→ 1；极大值（> 99）→ 99。
 */

export function segmentsFor(
  seconds: number | null,
  numbers: StyleNumbers | null,
): number | null {
  if (seconds === null || numbers === null) return null

  const range = (numbers as unknown as { segment_seconds?: unknown }).segment_seconds
  if (!Array.isArray(range) || range.length < 2) return null

  const min = toPositiveNumber(range[0])
  const max = toPositiveNumber(range[1])
  if (min === null || max === null || max < min) return null

  const mid = (min + max) / 2
  if (!(mid > 0) || !Number.isFinite(mid)) return null

  const total = toPositiveNumber(seconds)
  if (total === null) return null

  return Math.min(99, Math.max(1, Math.round(total / mid)))
}

/* ------------------------------------------------------------------------ *
 * 思考块自动收起（行为 10）
 *
 * 同一个技能先把思考过程吐完、接着开始写正文时，思考块就该让位给正文；
 * 但用户自己点过展开/收起的块，一律以用户的选择为准，不再自动改。
 * 不同技能之间互不影响：drama-planner 的正文不该收起 drama-writer 的思考块。
 * ------------------------------------------------------------------------ */

/**
 * 算出「因为后面出现了正文而应当自动收起」的思考块 seq 组合。
 *
 * 规则：对每条 kind==="thinking" 的消息，若它之后存在 kind==="text" 且 skill.id
 * 相同的消息，就收进结果；用户手动点过的 seq 一律排除。
 *
 * 从后往前扫：只维护「后面已经出现过正文的技能」，每条消息看一次就够，
 * 不必对每个思考块各自再扫一遍后缀。
 *
 * @param messages 当前渲染的消息流（按到达顺序）
 * @param userToggled 用户手动点过展开/收起的思考块 seq
 */

export function autoCollapsedThinkingSeqs(
  messages: readonly FlowMessage[],
  userToggled: ReadonlySet<number>,
): ReadonlySet<number> {
  const autoCollapsed = new Set<number>()
  /** 当前位置之后已经出现过正文的技能 */
  const skillsWithTextAfter = new Set<FlowSkillId>()

  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index]
    if (message.kind === "text") {
      skillsWithTextAfter.add(message.skill.id)
      continue
    }
    if (message.kind !== "thinking") continue
    if (!skillsWithTextAfter.has(message.skill.id)) continue
    // 用户动过的块保持用户的选择
    if (userToggled.has(message.seq)) continue
    autoCollapsed.add(message.seq)
  }

  return autoCollapsed
}

/* ------------------------------------------------------------------------ *
 * 事件 → 一句人话（行为 7）
 * ------------------------------------------------------------------------ */

/** plan 流每条事件的 data 至少含这三个字段（§2.2.2），用它们区分同名 stage 的归属 */

const PLAN_STREAM_HINTS = ["batch_index", "batch_total", "completed_chapters"] as const

function belongsToPlanStream(data: Record<string, unknown>): boolean {
  return PLAN_STREAM_HINTS.some((key) => key in data)
}

const FAILURE_RULES: ReadonlyArray<{
  test: RegExp
  hint: string
  retryUseful: boolean
}> = [
  {
    test: /402|balance is insufficient|insufficient balance|余额不足|30001/i,
    hint: "模型账户余额不足了。请先充值，或换一个可用的模型密钥，然后再点重试；原文没有被改动。",
    retryUseful: false,
  },
  {
    test: /401|unauthorized|invalid api key|api.?key|密钥|authentication/i,
    hint: "模型密钥没通过验证。请到设置里检查密钥和接口地址，改好之后再重试。",
    retryUseful: false,
  },
  {
    test: /429|rate.?limit|too many requests|频率|限流|quota/i,
    hint: "模型请求太频繁，或者这一时段的额度用完了。等一会儿再试；原文没有被改动。",
    retryUseful: true,
  },
  {
    test: /timeout|timed out|connection|network|网络|超时|连接/i,
    hint: "这一轮没连上模型服务。检查网络后可以重试；原文没有被改动。",
    retryUseful: true,
  },
  {
    // 章节规划卡校验失败：后端已把错误持续回喂模型自动修正，走到这里说明修到上限仍没过。
    // 给下一步动作，不把「至少要有 2 个被拒绝的候选断点」这类技术原文当面甩给用户。
    test: /章节规划硬校验失败|候选断点分布|边界审查|章卡没通过/i,
    hint: "章节规划没通过自动校验，系统已经把问题交回模型自动修正过几轮；可以再点一次重试，或换一个模型；原文没有被改动。",
    retryUseful: true,
  },
  {
    // 出处台账校验没过：剧本正文其实已经写完并通过全部剧本层校验，只有证据层
    // 还有几处对不上。后端已先做确定性回填、再把剩下的清单交回模型核对过几轮；
    // 主提示不能把「第 N 场第 M 拍的 source_refs 无法回指 source_map」甩给用户。
    test: /出处台账|出处校验|source_refs|source_map|无法回指|引文与原文/i,
    hint: "剧本正文已经写完，只有出处台账还有几处对不上；能自动补的系统已经补了，剩下的也交回模型核对过几轮。可以再点一次重试，或换一个模型；已经写好的内容没有被删除。",
    retryUseful: true,
  },
  {
    test: /json|解析|expecting property|expecting value|unterminated string/i,
    // 后端已对解析类失败做有界自动重出；走到这里说明重出到上限仍没过，
    // 不能再让用户以为「点一次重试」就是系统第一次尝试。
    hint: "模型返回的内容格式不对，系统已经自动重出过几版；如果还不行，再点一次重试，或换个模型；原文没有被改动。",
    retryUseful: true,
  },
]

/**
 * 失败卡标题：只有「正文已经写完、卡在出处台账」这一类需要说清楚。
 *
 * 现场：用户看到「这一轮没跑完」以为整章白写了；实际上剧本层已全部通过，
 * 只是证据层有几处对不上，且旧内容一个字都没删。其余失败仍用通用标题，
 * 不为了好看把真的半截稿说成完成。
 */

export function failureTitleOf(error: string): string {
  const text = String(error ?? "").trim()
  return /出处台账|出处校验/.test(text)
    ? "剧本写完了，出处台账还没核对完"
    : "这一轮没跑完"
}

/** 后端原始报错 → 一句可行动的大白话。纯函数，不碰 DOM、不发请求。 */

export function planFailureAdvice(raw: string): FailureAdvice {
  const text = String(raw ?? "").trim()
  if (!text) return { hint: "", retryUseful: true }
  for (const rule of FAILURE_RULES) {
    if (rule.test.test(text)) {
      return { hint: rule.hint, retryUseful: rule.retryUseful }
    }
  }
  return { hint: "", retryUseful: true }
}

/** 折叠详情最长留 500 字：够排查，又不把提示条撑成一整屏技术日志 */

const FAILURE_DETAIL_LIMIT = 500

/** 失败事件的真实原因可能落在 message / error / detail，取第一个非空的。 */

export function failureRawOf(data: Record<string, unknown>): string {
  for (const key of ["message", "error", "detail"] as const) {
    const value = data[key]
    if (typeof value !== "string" || !value.trim()) continue
    const text = value.trim()
    return text.length > FAILURE_DETAIL_LIMIT
      ? `${text.slice(0, FAILURE_DETAIL_LIMIT)}…`
      : text
  }
  return ""
}

/**
 * 事件 → 一句人话。返回空串表示「这条不面向用户」，调用方不应追加消息。
 *
 * 归属判定：`request` / `validating` 在两条流里同名。plan 流的 data 必带
 * batch_index / batch_total / completed_chapters（§2.2.2），据此区分；
 * 没有这些字段就按 script 流取文案。
 */

export function humanProgress(event: string, data: Record<string, unknown>): string {
  // 终态事件优先：它们的 data 可能仍带着上一阶段的 stage，不能被 stage 覆盖
  if (event === "job_failed") return "按章生成没成功，原文没有被改动"
  if (event === "error") return "写剧本没成功，已经写好的内容没有被删除"

  const stage = typeof data.stage === "string" ? data.stage : ""
  const key = stage || event
  const planStream = belongsToPlanStream(data)

  switch (key) {
    case "source_indexing":
      return "正在把原著按章节排队"
    case "script_draft":
      // 画风锁提示这类消息后端已给好人话，直接透传；没有就不显示
      return typeof data.message === "string" && data.message.trim() ? data.message.trim() : ""
    case "request":
      return planStream ? "正在让模型读这一批原著" : "正在把这一章的原文交给写作模型"
    case "validating":
      return planStream ? "正在核对每一章都对应到原文" : "正在检查剧本有没有漏掉的原文"
    case "model_request":
      return "模型正在思考"
    case "model_response":
      return "模型正在往下写"
    case "model_retry":
      // 解析失败自动重出：透传后端人话，让用户知道这一轮没断、只是在重出。
      return typeof data.message === "string" && data.message.trim() ? data.message.trim() : ""
    case "repairing":
      // 章节规划卡校验没过：错误已回喂模型，界面只播报「还在自动改」，不弹失败。
      return typeof data.message === "string" && data.message.trim() ? data.message.trim() : ""
    case "annotating":
      // 出处台账阶段：后端进度已改成人话（补台账 / 自动修正轮），直接透传，
      // 让用户看到这一轮还在继续，而不是静默几分钟后突然弹失败。
      return typeof data.message === "string" && data.message.trim() ? data.message.trim() : ""
    default:
      return ""
  }
}

/* ------------------------------------------------------------------------ *
 * 逐章写剧本的纯工具：逐条原因、连写队列
 *
 * 时序（谁先谁后、失败即停）由页面层编排；这里只做不碰 IO 的判断与拼接。
 * ------------------------------------------------------------------------ */

/**
 * 后端 error 报文里的逐条原因：只认「非空字符串数组」，
 * 其余形状（缺字段 / null / 混入非字符串）一律当没给，绝不补造。
 */

export function issuesOf(data: Record<string, unknown>): string[] {
  if (!Array.isArray(data.issues)) return []
  const issues: string[] = []
  for (const item of data.issues) {
    if (typeof item === "string" && item.trim()) issues.push(item)
  }
  return issues
}

/**
 * 后端 warnings 报文里的「不拦截的系统说明」：与 issuesOf 同构，
 * 只认「非空字符串数组」，缺失 / 非数组 / 混入非字符串一律当没给，绝不补造。
 */

export function warningsOf(data: Record<string, unknown>): string[] {
  if (!Array.isArray(data.warnings)) return []
  const warnings: string[] = []
  for (const item of data.warnings) {
    if (typeof item === "string" && item.trim()) warnings.push(item)
  }
  return warnings
}

/** 清单状态只认后端约定的三个值；其它值当没给，避免把未知形态显示成人话。 */

export function isAssetListState(value: unknown): value is StoryboardAssetStats["listState"] {
  return value === "ok" || value === "unreadable" || value === "missing"
}

/** 非负整数；缺失 / 负数 / 非数字都返回 null（由调用方决定「当没给」）。 */

export function nonNegativeInt(value: unknown): number | null {
  const n = toInteger(value)
  return n === null || n < 0 ? null : n
}

/**
 * 报错文本 = 主文案 + 每条一行「· 」前缀（换行）。
 * 消息流已有 whitespace-pre-wrap，换行会原样显示；没有逐条原因时保持主文案不变。
 */

export function issueTextOf(main: string, issues: readonly string[]): string {
  if (issues.length === 0) return main
  return `${main}\n${issues.map((issue) => `· ${issue}`).join("\n")}`
}

/**
 * 逐条技术校验错误 → 面向用户的人话（同类合并计数，最多 3 行）。
 *
 * 现场：失败章下面直接铺开「第 1 场第 18 个节拍的 source_refs 无法回指
 * source_map」这类原文，非技术用户只能看到一堆看不懂的红字。技术明细不丢，
 * 由调用方放进可折叠的「查看原始校验信息」。
 *
 * 按类别合并而不是逐条改写一个别名：一次冒十几条同类错误时，用户只需要知道
 * 「哪一类、几处」，不需要读十几行重复句子。
 */

const ISSUE_CATEGORIES: ReadonlyArray<{ test: RegExp; label: string }> = [
  // quote 类要先判：错误里同时带 source_map 与 quote 时，归「引文对不上」更准确。
  { test: /quote|引文/i, label: "有几句引文和原文对不上" },
  { test: /source_refs|source_map|无法回指|出处/i, label: "有几处镜头没标到原文出处" },
  { test: /characters|角色/, label: "角色清单还有没填全的地方" },
  { test: /hook|章末钩子/, label: "章末钩子还差一点信息" },
  { test: /episode_intent|adaptation_log|schema_version|结构校验/i, label: "有几处结构信息没填全" },
  { test: /节拍|对白|场景|剧本草稿|没写完/, label: "剧本结构还有几处要补" },
]

export function friendlyIssues(issues: readonly string[]): string[] {
  const counts = new Map<string, number>()
  let others = 0
  for (const raw of issues) {
    const text = String(raw ?? "").trim()
    if (!text) continue
    const hit = ISSUE_CATEGORIES.find((category) => category.test.test(text))
    if (hit) counts.set(hit.label, (counts.get(hit.label) ?? 0) + 1)
    else others += 1
  }
  const lines: string[] = []
  for (const [label, count] of counts) {
    lines.push(count > 1 ? `${label}（${count} 处）` : label)
  }
  if (others > 0) lines.push(`还有 ${others} 处自动校对没通过`)
  return lines.slice(0, 3)
}

/**
 * hub-data 的 style_lock → 可信的锁定信息；形状不对就当没有锁。
 * 口径与后端一致：卡号必须是 K0x、参数组必须是 Pxx，其余一律不认。
 */

export function lockedStyleOf(lock: StyleLockLike | null | undefined): StyleLockLike | null {
  if (!lock || typeof lock !== "object") return null
  if (typeof lock.base !== "string" || !lock.base.trim()) return null
  if (typeof lock.label !== "string" || !lock.label.trim()) return null
  if (typeof lock.card !== "string" || !/^K\d{2}$/.test(lock.card)) return null
  if (typeof lock.group !== "string" || !/^P\d{2}$/.test(lock.group)) return null
  return lock
}

/**
 * C-STYLE@1 第 3 条：参数组取该卡「基线组」，没有基线组就取该卡第一组。
 * 空串表示这张卡没有可用参数组。
 */

export function groupForCard(styleModel: StyleModel | null, cardCode: string): string {
  if (!styleModel || !cardCode) return ""
  const groups = styleModel.groups.filter((group) => group.card === cardCode)
  if (groups.length === 0) return ""
  const baseline = groups.find((group) => group.baseline)
  return (baseline ?? groups[0]).code
}

/**
 * 锁定态点卡决策：
 * - 有锁时点锁定卡：当前选的就是它 → 无动作；当前选的是别的（更换过但还没
 *   写过新的一章）→ 回到锁定卡，等于撤销更换；
 * - 有锁时点其它卡 → 需要确认（确认后页面带「更换画风」的标志去写下一章）；
 * - 没有锁 → 保持原有交互，直接换选。
 */

export function styleSwitchDecision(
  clickedCode: string,
  selectedCode: string,
  lockedCode: string,
): StyleSwitchDecision {
  if (lockedCode && clickedCode === lockedCode) {
    return selectedCode === lockedCode ? { kind: "ignored" } : { kind: "revert" }
  }
  if (lockedCode) return { kind: "confirm", code: clickedCode }
  return clickedCode === selectedCode ? { kind: "ignored" } : { kind: "direct" }
}

export function reduceSayCase(state: FlowState, action: Extract<FlowAction, { type: "say" }>): FlowState {
    return appendFrom(state, [
      { skill: action.skill, kind: action.kind ?? "text", text: action.text },
    ])
}

export function reduceEpisodeRegeneratedCase(state: FlowState, action: Extract<FlowAction, { type: "episode_regenerated" }>): FlowState {
    // 重新生成成功：新稿覆盖旧稿（scriptStatus 回到 done），但旧分镜不再
    // 有效（后端 invalidate_episode_downstream 已同步清掉），内存里一并删掉。
    // 旧的一轮失败原因也一并清掉（口径与 episode_started 一致）。全部键都
    // 本就不存在时（理论上不发生，重新生成的对象必是已写好的章）原引用返回。
    const ep = toIntegerPositive(action.chapter)
    if (ep === null) return state
    const hadStoryboard = state.storyboardStatus[ep] !== undefined
    const hadShots = state.storyboardShots[ep] !== undefined
    const hadIssues = state.scriptIssues[ep] !== undefined
    const hadStats = state.storyboardAssetStats[ep] !== undefined
    if (
      state.scriptStatus[ep] === "done" &&
      !hadStoryboard &&
      !hadShots &&
      !hadIssues &&
      !hadStats
    ) {
      return state
    }
    const scriptStatus: Record<number, FlowChapterScriptStatus> = {
      ...state.scriptStatus,
      [ep]: "done",
    }
    const scriptIssues = { ...state.scriptIssues }
    delete scriptIssues[ep]
    const storyboardStatus = { ...state.storyboardStatus }
    delete storyboardStatus[ep]
    const storyboardIssues = { ...state.storyboardIssues }
    delete storyboardIssues[ep]
    const storyboardShots = { ...state.storyboardShots }
    delete storyboardShots[ep]
    const storyboardAssetStats = { ...state.storyboardAssetStats }
    delete storyboardAssetStats[ep]
    return commit(state, {
      scriptStatus,
      scriptIssues,
      storyboardStatus,
      storyboardIssues,
      storyboardShots,
      storyboardAssetStats,
    })
}

export function reduceClearSkillMessagesCase(state: FlowState, action: Extract<FlowAction, { type: "clear_skill_messages" }>): FlowState {
    const messages = state.messages.filter(
      (message) =>
        message.skill.id !== action.skillId ||
        (action.chapter !== undefined && message.chapter !== action.chapter),
    )
    return messages.length === state.messages.length ? state : commit(state, { messages })
}
