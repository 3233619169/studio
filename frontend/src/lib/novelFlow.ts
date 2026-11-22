/**
 * C-FLOW@1 · 流式事件内核（novelFlow）
 *
 * 职责：把「拆分集」与「写剧本」两类流式事件归并成
 * 「消息流 + 集列表 + 阶段状态 + 一句人话」，供 NovelFlowPage（T3）直接渲染。
 *
 * 边界（契约 §2.1.3）：
 * - 纯函数，无 IO：不发请求、不碰 DOM / URL / window、不读时间、不写 console。
 * - 不 import React，也不认识任何 React 类型。
 * - 事件名与字段只读自 C-HTTP-PLAN@1 / C-HTTP-SCRIPT@1，后端未给的字段绝不补造。
 *
 * 文案口径（R5.1）：面向用户的一律是中文人话，禁止出现
 * 温度 / 输入 / 输出 / 流式 / SSE / 门禁 等内部词。
 */

/**
 * 三态类型唯一定义在 `api/client.ts`（C-FRONTEND-PROMPTS@1）。
 * 这里只做类型转发：保留既有调用方从本模块导入 PromptStatus 的路径，
 * 但不再复制第二份定义，避免两处漂移。
 */
import type {
  AssetExtractEpisodeResult,
  AssetExtractSummary,
  PromptStatus,
  PromptsPreflightResponse,
  StoryboardCompletionResponse,
  VideoModelEpisodeNotices,
} from "@/api/client"
import type { AssetListItem, AssetUpdateItem, StudioTask, StyleModel } from "@/types"

export type { PromptStatus }

export type FlowSkillId = "planner" | "writer" | "assets" | "storyboard"

export interface FlowSkill {
  id: FlowSkillId
  /** 界面展示名，逐字固定 */
  name: "drama-planner" | "drama-writer" | "drama-assets" | "drama-storyboard"
  /** 界面展示动作，逐字固定 */
  action: "读原著" | "拆分集" | "写剧本" | "资产清单" | "出分镜"
}

export const FLOW_SKILLS: {
  planner_read: FlowSkill // { id: "planner",    name: "drama-planner",    action: "读原著" }
  planner_split: FlowSkill // { id: "planner",   name: "drama-planner",    action: "拆分集" }
  writer_script: FlowSkill // { id: "writer",    name: "drama-writer",     action: "写剧本" }
  assets: FlowSkill // { id: "assets",     name: "drama-assets",     action: "资产清单" }
  storyboard: FlowSkill // { id: "storyboard",  name: "drama-storyboard", action: "出分镜" }
} = {
  planner_read: { id: "planner", name: "drama-planner", action: "读原著" },
  planner_split: { id: "planner", name: "drama-planner", action: "拆分集" },
  writer_script: { id: "writer", name: "drama-writer", action: "写剧本" },
  // 资产清单是写剧本与出分镜之间的独立一步：只登记与定号，不自动出图
  assets: { id: "assets", name: "drama-assets", action: "资产清单" },
  storyboard: { id: "storyboard", name: "drama-storyboard", action: "出分镜" },
}

export type FlowPhase =
  | "idle" // 未开始
  | "running" // 有环节在跑
  | "awaiting_confirm" // 整条链跑完，等用户确认（唯一确认态）
  | "failed" // 某一环节失败，等用户点重试
  | "cancelled" // 用户主动停止

/** 五步：读原著 → 拆分集 → 写剧本 → 资产清单 → 出分镜 */
export type FlowStep =
  | "read_source"
  | "plan_episodes"
  | "write_script"
  | "asset_list"
  | "storyboard"

export interface FlowEpisodePreview {
  ep: number // 集号，>=1
  title: string // 可为空串，禁止前端造标题
  /** 折算时长（后端 estimated_seconds：代码按字数折算的单集事实值）；缺失/非正数/NaN → null。
   *  与 targetSeconds 分列传递（C-UI-DURATION@1），不再用目标时长兜底合并成单值。
   *  C-CHARS-BASIS@1 起不再是分集行展示主值：段数估算等内部消费沿用 */
  seconds: number | null
  /** 这一集的目标时长（后端 target_seconds）；null 表示后端未给。供密度偏差提示与按集写剧本使用 */
  targetSeconds: number | null
  /** 本集原料字数（C-CHARS-BASIS@1）：分集行展示主值，直取后端 chars；缺失/非数/负数 → null。
   *  旧后端未透出时为 undefined，组件按没给处理：不推算、不编造，原料行不渲染 */
  chars?: number | null
  /** 本集原料下限（后端 chars_floor，按该集目标派生）：0 表示后端算不出对照区间，与缺失同义 */
  charsFloor?: number | null
  /** 本集原料上限（后端 chars_ceiling）：口径同 charsFloor */
  charsCeiling?: number | null
  segments: number | null // 约多少段；null 表示无法按 C-STYLE@1 规则推出
  chapters: number[] // 来源章节号，升序去重；空数组表示未给
}

export interface FlowMessage {
  seq: number // 从 1 递增，同一次页面会话内唯一且单调
  skill: FlowSkill
  /** 面向用户的一句中文，禁止技术词（见 humanProgress） */
  text: string
  /** 只有 kind==="episode" 时非空 */
  episode?: FlowEpisodePreview
  /**
   * 场景卡标记（kind==="text" 且由 preview 事件落成）：场景卡是独立的展示块，
   * 同技能的正文流不得拼进场景卡——appendScriptText 靠它把正文流在场景卡处切开。
   */
  scene?: boolean
  /**
   * 多集资产提取时，这条消息属于哪一集；单集消息与其它技能的消息不带。
   * 过程区据此显示「第 X 集」徽标，并保证不同集的思考 / 正文各自合并、互不拼接。
   */
  ep?: number
  /**
   * 资产提取细分阶段：如 "prompt" 代表资产高保真提示词与四格三视图生成阶段
   */
  phase?: string
  /**
   * 规划轨迹（Trace）结构化步骤（后端 trace_step 事件）：只含**动作与证据**——
   * 步骤名、状态（complete/running/error）、规则码、来源引用；不含模型私有思维链。
   * 规划任务卡用它渲染可展开的 ChainOfThought（P0-1，规则码可回溯文档）。
   */
  trace?: PlanTraceStep
  /**
   * "thinking" 是大模型的思考过程：相邻的思考文本会合并进同一条，
   * 界面单独渲染成可折叠的淡灰块，不与正文混排。
   */
  kind: "skill" | "text" | "progress" | "episode" | "error" | "thinking"
}

/** 规划轨迹单步（与后端 trace_step 事件字段一一对应；状态档三选一）。 */
export interface PlanTraceStep {
  step: string
  status: "complete" | "running" | "error"
  /** 人话标题（后端 label）：步骤卡的主文案；缺失时回退 step 名 */
  label?: string
  rule?: string
  refs?: string[]
}

/**
 * 一次「请大模型干活」的状态：
 * idle（还没发请求）→ waiting（已发出、等模型接）→ streaming（模型已响应、正在输出）
 * → done / failed（这一轮结束）。
 */
export type FlowRequestStatus = "idle" | "waiting" | "streaming" | "done" | "failed"

export interface FlowRequestState {
  status: FlowRequestStatus
  /** 这一轮用时（毫秒）；后端没给就是 null，前端不编造 */
  elapsedMs: number | null
  /**
   * 失败时的真实原因（后端 error 原话 / HTTP 状态 / 异常类型），没有就是 undefined。
   * 状态条据此给出「没成功：…」，不再只剩一句干巴巴的兜底。
   */
  detail?: string
  /**
   * 这一轮模型没成功，但后端已用规则结果兜底并落盘（产物在）。
   * 只在 done 上出现；状态条显示「已降级完成」，不能当成失败。
   */
  degraded?: boolean
  /** 降级类别：决定状态条用哪一句；缺失时用通用句，不上屏原始值。 */
  degradedKind?: DegradedKind
}

/** 状态条色调：失败红、降级蓝（提示而非故障）、完成绿、其余灰 */
export type RequestStatusTone = "muted" | "success" | "info" | "error"

/**
 * 降级类别（后端 `degraded_kind` 的内部枚举）。只用来挑措辞，禁止直接上屏。
 * - asset_list_model_failed：清单阶段模型失败，已用规则结果生成清单；
 * - asset_no_key：没配 Key / 模型名，已用规则结果生成清单；
 * - asset_prompt_batch：提示词批没写回，仅保留原有块（清单是好的）。
 */
export type DegradedKind = "asset_list_model_failed" | "asset_no_key" | "asset_prompt_batch"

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

/**
 * 一轮请求的三种收尾：正常完成 / 降级完成 / 真失败。
 * 判定只看后端给的两个字段：`ok === false` 且 `degraded === true` 才算降级。
 */
type RequestOutcome = "done" | "degraded" | "failed"

function requestOutcomeOf(ok: unknown, degraded: unknown): RequestOutcome {
  // 缺字段不臆断失败（既有口径）；只有明确 ok:false 才往下分降级/失败
  if (ok !== false) return "done"
  return degraded === true ? "degraded" : "failed"
}

/** 收尾结果 → 请求状态。生命周期事件与资产 done 共用这一处映射，避免两套判据。 */
function requestStateOf(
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
 * 类型的唯一定义在 `api/client.ts`，本模块只转发（见文件顶部的 re-export）。
 */

export const STORYBOARD_COMPLETION_CONFIRMATION =
  "仅补全缺失字段，保留已有有效字段和段落；每个受影响段最多调用模型 2 次，会产生模型费用。不全文重写，不自动编译提示词，也不代表自动成片或已通过媒体验证。补全后仍需校验资产和时长，再手动编译提示词。"

/** 未绑定或过期资料必须先显式刷新，不能沿用旧响应的「仅补缺」建议。 */
export function canCompleteStoryboard(preflight?: PromptsPreflightResponse): boolean {
  if (!preflight || preflight.can_refresh === true || (preflight.stale_fields?.length ?? 0) > 0) return false
  if (typeof preflight.can_complete === "boolean") return preflight.can_complete
  return preflight.model_missing === true || preflight.blockers.some((item) =>
    /h3\.model/.test(`${item.code} ${item.message}`) && /missing|缺失|不存在/i.test(`${item.code} ${item.message}`),
  )
}

export function promptPreflightNotices(preflight: PromptsPreflightResponse): string[] {
  const missing = [...new Set(preflight.missing_fields ?? [])]
  const needsRefresh = preflight.can_refresh === true || (preflight.stale_fields?.length ?? 0) > 0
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

/** 不把部分落盘当成成功，也不丢弃 422 的服务端结果。 */
export function storyboardCompletionOf(body: unknown): StoryboardCompletionResponse | null {
  if (!body || typeof body !== "object" || Array.isArray(body)) return null
  const value = body as Record<string, unknown>
  if (typeof value.saved !== "boolean" || typeof value.complete !== "boolean"
    || !Array.isArray(value.missing_fields) || !isPromptStatus(value.prompts_status)) return null
  return body as StoryboardCompletionResponse
}

export function storyboardCompletionNotices(result: StoryboardCompletionResponse): string[] {
  return [
    result.saved
      ? result.complete ? "缺失内容已保存；尚未编译提示词。" : "部分补全已保存；内容待补全，尚未编译提示词。"
      : "本次没有保存新的补全内容。",
    // 这里只保留本次操作结果；当前缺项由操作后重新读取的预检唯一负责。
    ...[...new Set([result.message, result.error].filter((text): text is string => Boolean(text)))],
  ]
}

/** 内容就绪与提示词编译分开表述；编译锁有效不代表已经可出片。 */
export function promptStateLabel(status: PromptStatus, preflight?: PromptsPreflightResponse): {
  label: string
  tone: "muted" | "success" | "destructive"
} {
  if (preflight?.can_refresh === true || (preflight?.stale_fields?.length ?? 0) > 0) {
    return { label: "分段资料待刷新", tone: "destructive" }
  }
  if (preflight?.readiness === "draft") {
    return {
      label: preflight.can_rebuild_model ? "分镜模型未生成（可免费重建）" : "分镜模型未生成",
      tone: "muted",
    }
  }
  if (canCompleteStoryboard(preflight) || preflight?.readiness === "needs_completion") {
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

export interface FlowPlanSummary {
  planId: string
  revision: number
  episodeCount: number
  episodes: FlowEpisodePreview[]
  /** 后端 planning_method；chapter_direct 是「一章一集」快速草稿，不是语义分集。 */
  planningMethod?: string
}

/**
 * 每一集「写剧本」这件事的状态：
 * running（正在写）→ done（写成）/ failed（没写成，可重试）。
 * 只记录本轮会话里真正发起过的集；没记录 = 还没写。
 */
export type FlowEpisodeScriptStatus = "running" | "done" | "failed"

/**
 * 一次出分镜失败时后端带回的资产清单计数（资产门禁的只读观测字段）。
 *
 * 只用于失败卡上的一行说明：不参与成败判定，也不参与任何匹配；
 * 成功 / 网络失败 / 后端没带时一律不存在，不补造。
 */
export interface StoryboardAssetStats {
  /** 清单读取状态：unreadable / missing 与 ok 在页面上必须肉眼可分 */
  listState: "ok" | "unreadable" | "missing"
  /** 清单原始条目数 */
  registryItems: number
  /** 解析出的可用条目数 */
  parsedRows: number
  /** 归一化时被丢掉的行数 */
  skippedRows: number
  /** 分镜引用里解析到的条数 */
  matched: number
  /** 分镜引用里解析不到的条数 */
  skipped: number
  /** 解析不到的引用名称（后端原样给，页面最多展示 3 个） */
  skippedNames: string[]
}

export interface FlowState {
  phase: FlowPhase
  step: FlowStep | null
  messages: FlowMessage[]
  episodes: FlowEpisodePreview[]
  plan: FlowPlanSummary | null
  /** 剧本已接收的正文字数（用于"已经写了多少字"），不保存全文 */
  scriptChars: number
  /** 失败时的一句人话；其余情况为空串 */
  error: string
  /**
   * 失败原因的一句大白话（能诊断时才给）。与 `error` 分开：后者是逐字固定的
   * 兜底文案，已有契约与测试都锁着，不能被后端原始报错污染。
   */
  errorHint: string
  /** 后端原始报错，只放可折叠详情；不参与成败判定，也不进面向用户的 error */
  errorDetail: string
  /** 当前这一轮「请大模型」的状态；与 phase 各管一段，互不覆盖 */
  request: FlowRequestState
  /** 每集写剧本状态，key 为集号；reducer 只做纯记录，时序由页面层编排 */
  scriptStatus: Record<number, FlowEpisodeScriptStatus>
  /** 每集没写成时的逐条原因（后端最多给 20 条，这里原样保存） */
  scriptIssues: Record<number, string[]>
  /**

   * 每集资产清单是否已锁定，key 为集号（分镜准入的内存口径）。
   * 来源：挂载恢复（hub 的 asset_locked）与清单接口的 locked 字段。
   * 没有记录视为「还没确认」，页面会按集拉一次清单把 false 显式落账；
   * 分镜卡只在明确为 false 时显示「待整理资产」（旧调用点行为不变）。
   */
  assetLocked: Record<number, boolean>
  /** 每集出分镜状态，key 为集号；口径与 scriptStatus 相同（running / done / failed） */
  storyboardStatus: Record<number, FlowEpisodeScriptStatus>
  /** 每集没出成时的逐条原因（后端最多给 20 条，这里原样保存） */
  storyboardIssues: Record<number, string[]>
  /**
   * 每集「不拦截的系统说明」，key 为集号；与 storyboardIssues（真错误）严格分离。
   * 来源只有后端的 warnings 字段：成功与失败都可能带，从不参与成败判定。
   */
  storyboardWarnings: Record<number, string[]>
  /**
   * 每集最近一次出分镜失败时后端带回的资产清单计数，key 为集号。
   * 只用于失败卡的一行只读说明；不参与成败判定，成功或后端没带时不落账。
   */
  storyboardAssetStats: Record<number, StoryboardAssetStats>
  /**
   * 每集「按当前出片模型重判」的段长条目（warnings + errors），key 为集号。
   * 与 storyboardWarnings 是两个独立状态：后者是出分镜那一次的结果，
   * 这里是切换模型后免费重判的结果；切换成功时整份替换，绝不与旧模型并存。
   */
  segmentNotices: Record<number, VideoModelEpisodeNotices>
  /** 每集已经收到的镜头摘要（分镜过程的预览文本，按到达顺序累计） */
  storyboardShots: Record<number, string[]>
  /**
   * 每集视频提示词三态，key 为集号；缺省按 missing 展示（读取侧 status ?? "missing"）。
   * 来源：挂载恢复 / 预检 / 编译 / 出分镜结果；分镜失败或被重置时不清除。
   */
  promptStatus: Record<number, PromptStatus>
}

/**
 * 重开一轮 / 回到成功态时，三个失败字段必须一起清，避免上一轮的
 * 「余额不足」留到下一次成功或另一次失败上。
 */
const NO_FAILURE = { error: "", errorHint: "", errorDetail: "" } as const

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

/**
 * 挂载恢复的一集：后端已落盘的每集状态。
 * - done：这一集的剧本已经写成（正稿在盘）；
 * - failed：这一集留有失败稿，可带最多 3 条逐条原因。
 */
export interface FlowEpisodeRestoreItem {
  ep: number
  status: "done" | "failed"
  /** status==="failed" 时可带的逐条原因；后端最多给 3 条，这里原样保存 */
  issues?: string[]
}

export type FlowAction =
  | { type: "start"; step: FlowStep }
  | { type: "say"; skill: FlowSkill; text: string; kind?: "text" | "skill" | "progress" | "error" }
  | { type: "plan_event"; event: string; data: Record<string, unknown> }
  | { type: "script_event"; event: string; data: Record<string, unknown> }
  | { type: "script_delta"; chars: number }
  | { type: "finished" }
  | { type: "failed"; message: string }
  /**
   * 只把状态条落成失败并带上真实原因，不改整条链的 phase。
   * 资产提取这类「链外一步」的异常走这里，避免把整链说成失败。
   */
  | { type: "request_failed"; detail: string }
  | { type: "cancelled" }
  | { type: "replan" }
  /* 每集状态：页面层在发起 / 收尾一集时分发，reducer 只改 scriptStatus / scriptIssues */
  | { type: "episode_started"; ep: number }
  | { type: "episode_done"; ep: number }
  | { type: "episode_failed"; ep: number; issues?: string[] }
  | { type: "episode_reset"; ep: number }
  /**
   * 落盘复核兜底：请求没收到完成信号（断线 / 超时 / 被掐），但这一集的正稿
   * 已经在后端盘上。集状态由页面先按 episode_done / episode_regenerated 落账；
   * 这个动作只负责把「请求失败」的状态条与错误文案收回、追加一句提示，
   * 并把整链从 failed 拉回可继续的运行态（调用方随后照常收尾）。
   */
  | { type: "draft_persisted"; text: string }
  /**
   * 重新生成成功：这一集的剧本被新稿覆盖（后端已同步作废该集旧分镜产物），
   * 内存里把旧分镜状态一并清掉——不手写特判，全部由既有状态机推导。
   */
  | { type: "episode_regenerated"; ep: number }
  /**
   * 资产清单锁定状态变化：页面已先调清单接口成功，这里只落账。
   * 同值重复下发必须保持原引用（幂等），非法集号一律忽略。
   */
  | { type: "asset_lock_changed"; ep: number; locked: boolean }
  /** 每集状态恢复：后端已落盘的每集状态（只补空白，不覆盖进行中 / 已失败 / 已完成） */
  | { type: "episodes_restored"; items: readonly FlowEpisodeRestoreItem[] }
  /**
   * 资产清单提取的流式事件：一次请求只提一集，事件与写剧本 / 分镜同构。
   * thinking 走合并的思考块、text 走合并的正文块（JSON 原样保留），
   * 生命周期事件（request_started / request_finished）只落请求状态与一句过程提示。
   */
  | { type: "asset_event"; event: string; data: Record<string, unknown> }
  /* 出分镜：与写剧本同构的每集状态与流式事件；事件随 ep 带入（一次请求只出一集） */
  | { type: "storyboard_event"; ep: number; event: string; data: Record<string, unknown> }
  | { type: "storyboard_started"; ep: number }
  /** 出分镜完成：可选带后端的提示词三态；不带时保留内存里的旧值 */
  | { type: "storyboard_done"; ep: number; warnings?: string[]; promptsStatus?: PromptStatus }
  | {
      type: "storyboard_failed"
      ep: number
      issues?: string[]
      warnings?: string[]
      /** 后端响应真带了 asset_stats 才传；不带时清掉该集上一轮残留 */
      assetStats?: StoryboardAssetStats
    }
  | { type: "storyboard_reset"; ep: number }
  /**
   * 切换出片模型成功后，把该集灰栏里旧模型留下的段长条目换掉。
   * 只动 storyboardWarnings，不改出分镜状态、不改 prompt 三态；空数组删键。
   */
  | { type: "storyboard_warnings"; ep: number; warnings: readonly string[] }
  /**
   * 出片模型重判：只更新段长条目状态（warnings + errors），不碰分镜内容。
   * 一组一集（segment_notices），或整份结果（segment_notices_all，用于挂载与切换）。
   */
  | { type: "segment_notices"; ep: number; notices: VideoModelEpisodeNotices }
  | { type: "segment_notices_all"; byEp: Record<number, VideoModelEpisodeNotices> }
  /** 分镜状态恢复：后端已出过分镜的集号与镜头预览（只补空白，不覆盖进行中 / 已失败 / 已完成） */
  | {
      type: "storyboard_restored"
      eps: readonly number[]
      shots?: Record<number, readonly string[]>
    }
  /* 视频提示词状态：只记录后端判定的三态，不在这里推导哈希 */
  | { type: "prompt_status"; ep: number; status: PromptStatus }
  | { type: "prompts_restored"; items: readonly { ep: number; status: PromptStatus }[] }

/** 消息流上限（行为 1）：只保留最近 N 条，丢弃最旧的 */
export const FLOW_MESSAGE_LIMIT = 400

/* ------------------------------------------------------------------------ *
 * 内部工具：unknown 的安全收窄（禁止 any）
 * ------------------------------------------------------------------------ */

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

/** 读一个可选的嵌套对象；不是对象时给空对象，避免调用点反复判空。 */
function recordOf(value: unknown): Record<string, unknown> {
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
 * （episodeOf 与其它既有 per-episode 动作沿用此语义，保持 R7.2 既有单测不变）。
 */
function toIntegerPositive(value: unknown): number | null {
  const parsed = toInteger(value)
  return parsed !== null && parsed > 0 ? parsed : null
}

function toNonNegativeInt(value: unknown): number | null {
  const parsed = toInteger(value)
  return parsed !== null && parsed >= 0 ? parsed : null
}

function toPositiveNumber(value: unknown): number | null {
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0) return null
  return value
}

/**
 * 两组文案逐条相等（含都为空）。用于「同一轮重复收尾不造新对象」的判断：
 * 重复 done 带相同提醒时必须返回原引用，界面上的展开状态才不会重置。
 */
function sameTextList(a: readonly string[] | undefined, b: readonly string[] | undefined): boolean {
  const left = a ?? []
  const right = b ?? []
  if (left.length !== right.length) return false
  for (let index = 0; index < left.length; index += 1) {
    if (left[index] !== right[index]) return false
  }
  return true
}

/** 两份段长条目是否逐条相同（warnings / errors 各自保序比较；缺项视为不同） */
function sameNotices(
  a: VideoModelEpisodeNotices | undefined,
  b: VideoModelEpisodeNotices,
): boolean {
  if (!a) return false
  return sameTextList(a.warnings, b.warnings) && sameTextList(a.errors, b.errors)
}

/* ------------------------------------------------------------------------ *
 * seq 的隐藏承载字段（行为 2）
 *
 * 契约要求 seq 单调且在 replan 后不回退，但 FlowState 的导出类型不得新增字段。
 * 因此把计数放在一个不导出、不出现在类型里的内部属性上：
 * - reduceFlow 返回的对象总是带着它（对象展开时会自然保留）；
 * - 调用方即使传入手工构造的 FlowState（无该字段），也能从最后一条消息的 seq 推出。
 * ------------------------------------------------------------------------ */

const SEQ_FIELD = "__flowSeq"

interface SeqCarrier {
  [SEQ_FIELD]?: unknown
}

function readSeq(state: FlowState): number {
  const carrier = state as unknown as SeqCarrier
  const stored = carrier[SEQ_FIELD]
  if (typeof stored === "number" && Number.isFinite(stored) && stored >= 0) return Math.trunc(stored)
  const last = state.messages[state.messages.length - 1]
  return last ? last.seq : 0
}

function withSeq(state: FlowState, seq: number): FlowState {
  return Object.assign({}, state, { [SEQ_FIELD]: seq })
}

/* ------------------------------------------------------------------------ *
 * 集列表与消息流的归并
 * ------------------------------------------------------------------------ */

/** 按 ep 升序去重：同 ep 后到覆盖先到（行为 1）。不设条数上限。 */
function mergeEpisodes(
  current: readonly FlowEpisodePreview[],
  incoming: readonly FlowEpisodePreview[],
): FlowEpisodePreview[] {
  const byEp = new Map<number, FlowEpisodePreview>()
  for (const episode of current) byEp.set(episode.ep, episode)
  for (const episode of incoming) byEp.set(episode.ep, episode)
  return Array.from(byEp.values()).sort((a, b) => a.ep - b.ep)
}

interface MessageDraft {
  skill: FlowSkill
  text: string
  kind: FlowMessage["kind"]
  episode?: FlowEpisodePreview
  scene?: boolean
  /** 多集资产提取的集号；undefined 表示单集或非资产消息 */
  ep?: number
  /** 资产提取细分阶段，如 "prompt" */
  phase?: string
  /** 规划轨迹结构化步骤（trace_step 事件专用） */
  trace?: PlanTraceStep
}

/**
 * 相邻重复判定：同一个技能、同一种 kind、同一段文本连续到达两次，只保留第一条。
 *
 * 场景：SSE 重连 / 后端重复派发 say、progress 时会原样重发同一句话，
 * 界面上就会并排出现两行逐字相同的「正在让模型读这一批原著」。
 * 只对过程提示类（progress / skill）生效：换技能、换 kind、换集一律不算重复
 * （不得跨技能去重）；正文 / 思考 / 错误各有自己的合并与追加语义，不在这里拦截。
 */
function isAdjacentDuplicate(last: FlowMessage | undefined, draft: MessageDraft): boolean {
  if (!last) return false
  if (draft.kind !== "progress" && draft.kind !== "skill") return false
  if (last.kind !== draft.kind) return false
  if (last.skill.id !== draft.skill.id || last.skill.action !== draft.skill.action) return false
  if ((last.ep ?? null) !== (draft.ep ?? null)) return false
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
    // 只有多集资产提取的消息才带集号，单集消息不出现无意义的 undefined 键
    if (draft.ep !== undefined) message.ep = draft.ep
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

type FlowPatch = Partial<FlowState>

/**
 * 在既有状态上打补丁。
 *
 * 用 `=== undefined` 而不是 `??` 判断 plan / step，因为它们的合法值包含 null。
 * seq 未显式给出时沿用状态里的当前值，保证「没有新消息就不推进序号」。
 */
function commit(state: FlowState, patch: FlowPatch, seq?: number): FlowState {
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
function appendFrom(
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
function requestWithModelOutput(current: FlowRequestState): FlowRequestState {
  return current.status === "waiting" ? { status: "streaming", elapsedMs: null } : current
}

/**
 * 一轮结束时的收尾：只有「等待中 / 输出中」才需要收敛。
 *
 * 后端若没发 request_finished（旧版本或中途断线），状态条不能永远停在
 * 「大模型已响应，正在输出…」；已经结束（done / failed）的请求也不被后来的
 * 流程失败覆盖，避免把「这一轮请求成功了」说成「没成功」。
 */
function settleRequest(
  current: FlowRequestState,
  status: "done" | "failed" | "idle",
): FlowRequestState {
  if (current.status !== "waiting" && current.status !== "streaming") return current
  if (status === "idle") return { status: "idle", elapsedMs: null }
  return { status, elapsedMs: current.elapsedMs }
}

/**
 * 链级终态（finished / failed / cancelled）时收回「这一集还在写 / 还在出分镜」的标记。
 *
 * scriptStatus / storyboardStatus 的 running 是页面判定「正在生成」的唯一口径：
 * 分集任务卡、章节钻取画布、停止按钮、连出队列的下一集选择都读它。
 * 只要有一条退出路径没落到 done / failed / reset（换代提前 return、连接被掐、
 * 后端还在收尾时用户点了停止、SSE 结算帧丢失），那一集就会永远显示生成中，
 * 且「停止生成」点了也不动——这正是这类 bug 的根因，不该靠每个调用点自觉补一刀。
 *
 * 规则：
 * - 只动 running；已落账的 done / failed 原样保留（成果与失败原因与收尾无关）；
 * - 没有 running 时返回同一引用，保住既有幂等断言与展开状态，不制造额外重渲染。
 */
function releaseRunningEpisodes(state: FlowState): FlowPatch {
  const withoutRunning = (
    map: Record<number, FlowEpisodeScriptStatus>,
  ): Record<number, FlowEpisodeScriptStatus> => {
    if (!Object.values(map).includes("running")) return map
    const next: Record<number, FlowEpisodeScriptStatus> = {}
    for (const [key, value] of Object.entries(map)) {
      if (value !== "running") next[Number(key)] = value
    }
    return next
  }
  // 逐集说明（失败原因）跟着它标记的集一起收回：挂在「没在写」的集上没有意义，
  // 口径与 episode_reset 一致。分镜的镜头数据 / 提醒属于结果数据，不在收尾时连带删除。
  const withoutEps = <T,>(
    map: Record<number, T>,
    status: Record<number, FlowEpisodeScriptStatus>,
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
 * 分集跑完后状态条停在「本轮完成，用时 X」，紧接着就是写剧本。
 * 如果只等后端的 request_started，事件稍晚或丢失时状态条会一直黏着上一轮的用时。
 * - 读原著是本地解析、不发模型请求，保持原状；
 * - waiting / streaming 说明那一轮还没结束，不被新的 start 打断。
 */
function beginRequestStage(current: FlowRequestState, step: FlowStep): FlowRequestState {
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
  // 合并必须同技能、同集：多集提取时第 1 集的思考与第 2 集的思考各自成条，绝不拼接
  if (
    last &&
    last.kind === "thinking" &&
    last.skill.id === skill.id &&
    (last.ep ?? null) === (ep ?? null)
  ) {
    // 已经到达上限时，这里的合并结果与原文一致，直接返回（不再造新对象）
    const merged = capThinkingText(stripThinkingNote(last.text) + text)
    if (merged === last.text) return state
    const messages = state.messages.slice()
    messages[messages.length - 1] = { ...last, text: merged }
    return commit(state, { messages })
  }
  return appendFrom(state, [{ skill, kind: "thinking", text: capThinkingText(text), ep }])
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
function appendScriptText(
  state: FlowState,
  skill: FlowSkill,
  text: string,
  patch: FlowPatch = {},
  ep?: number,
): FlowState {
  const last = state.messages[state.messages.length - 1]
  // 正文合并同样按集隔离：多集提取时不同集的 JSON 正文不得拼进同一条
  if (
    last &&
    last.kind === "text" &&
    !last.scene &&
    last.skill.id === skill.id &&
    (last.ep ?? null) === (ep ?? null)
  ) {
    const messages = state.messages.slice()
    messages[messages.length - 1] = { ...last, text: last.text + text }
    return commit(state, { ...patch, messages })
  }
  return appendFrom(state, [{ skill, kind: "text", text, ep }], patch)
}

/** 后端提示「思考被截断」：在最后一条思考末尾补一句人话；没有思考块就不造。 */
function markThinkingTruncated(state: FlowState, ep?: number): FlowState {
  const last = state.messages[state.messages.length - 1]
  if (!last || last.kind !== "thinking") return state
  // 多集时只给同一集的最后一条思考补说明，不跨集改上一条
  if ((last.ep ?? null) !== (ep ?? null)) return state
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
 * - 已有同集思考块 → 把提示挂在它末尾；同一字数不重复追加（事件重发幂等），
 *   字数变大时只刷新最后一句，不堆出一串同义句；
 * - 还没有思考块 → 单独造一条 kind="thinking" 的消息，让「省略了内容」有地方落；
 * - 跨集（ep 不同）→ 不挂到上一条，另造一条，绝不把第 2 集的提示写进第 1 集。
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

  // 从后往前找最后一条同集思考消息；找不到就另起一条
  let index = -1
  for (let cursor = state.messages.length - 1; cursor >= 0; cursor -= 1) {
    const message = state.messages[cursor]
    if (message.kind !== "thinking") continue
    if ((message.ep ?? null) !== (ep ?? null)) continue
    index = cursor
    break
  }
  if (index === -1) {
    return appendFrom(state, [{ skill, kind: "thinking", text: note, ep }])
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
function reduceLifecycleEvent(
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

/* ------------------------------------------------------------------------ *
 * 计划事件（plan_event，行为 3）
 * ------------------------------------------------------------------------ */

const PLAN_PROGRESS_STAGES: ReadonlySet<string> = new Set(["source_indexing", "request", "validating"])

/** 后端 trace_step 的合法状态档；缺失/未知值一律回退 running（不臆断完成）。 */
function traceStepOf(data: Record<string, unknown>): PlanTraceStep | null {
  const step = typeof data.step === "string" ? data.step.trim() : ""
  if (!step) return null
  const rawStatus = typeof data.status === "string" ? data.status : ""
  const status: PlanTraceStep["status"] =
    rawStatus === "complete" || rawStatus === "error" ? rawStatus : "running"
  const trace: PlanTraceStep = { step, status }
  if (typeof data.label === "string" && data.label.trim()) trace.label = data.label.trim()
  if (typeof data.rule === "string" && data.rule.trim()) trace.rule = data.rule.trim()
  if (Array.isArray(data.refs)) {
    const refs = data.refs.filter((item): item is string => typeof item === "string" && item.trim() !== "")
    if (refs.length) trace.refs = refs
  }
  return trace
}

function batchText(data: Record<string, unknown>): string {
  const index = toIntegerPositive(data.batch_index)
  const total = toIntegerPositive(data.batch_total)
  const done = toNonNegativeInt(data.completed_episodes)
  if (index !== null && total !== null && done !== null)
    return `第 ${index}/${total} 批完成，目前已拆出 ${done} 集`
  if (done !== null) return `已拆出 ${done} 集`
  if (index !== null && total !== null) return `第 ${index}/${total} 批完成`
  return ""
}

function episodeText(episode: FlowEpisodePreview): string {
  return episode.title ? `已拆出第 ${episode.ep} 集：${episode.title}` : `已拆出第 ${episode.ep} 集`
}

/**
 * 规划轨迹去重：同一步骤名（如 batch-2 先 running 后 complete）只保留最新状态，
 * 顺序按首次出现排——与后端 /api/novel/plan-trace 的 `latest` 口径一致，
 * 不在前端再发明第二套排序。
 */
export function latestTraceSteps(messages: FlowMessage[]): PlanTraceStep[] {
  const latest: PlanTraceStep[] = []
  const seen = new Map<string, number>()
  for (const message of messages) {
    const trace = message.trace
    if (!trace) continue
    const index = seen.get(trace.step)
    if (index !== undefined) latest[index] = trace
    else {
      seen.set(trace.step, latest.length)
      latest.push(trace)
    }
  }
  return latest
}

function reducePlanEvent(
  state: FlowState,
  event: string,
  data: Record<string, unknown>,
): FlowState {
  const stage = typeof data.stage === "string" ? data.stage : ""

  // 请求状态 / 思考过程与业务事件同通道，先统一拦一层
  const lifecycle = reduceLifecycleEvent(state, event, data, FLOW_SKILLS.planner_split)
  if (lifecycle !== undefined) return lifecycle

  switch (event) {
    case "job_queued":
    case "job_resumed":
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.planner_split, kind: "skill", text: "开始拆分集" }],
        { phase: "running", step: "plan_episodes" },
      )

    case "progress": {
      if (!PLAN_PROGRESS_STAGES.has(stage)) return state
      const text = humanProgress(event, data)
      // 空串表示「这一条不面向用户」，调用方约定不追加（行为 7）
      if (!text) return state
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.planner_split, kind: "progress", text }],
        { phase: "running", step: "plan_episodes" },
      )
    }

    case "trace_step": {
      // 规划轨迹：结构化动作与证据（label 是人话标题，trace 是可回溯的结构）。
      const trace = traceStepOf(data)
      const label = typeof data.label === "string" ? data.label.trim() : ""
      if (!trace || !label) return state
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.planner_split, kind: "progress", text: label, trace }],
        { phase: "running", step: "plan_episodes" },
      )
    }

    case "episode_preview": {
      // segments 需要 C-STYLE@1 的 numbers，本函数拿不到，故留 null 交给页面用
      // segmentsFor(preview.seconds, numbers) 现算（契约 episodeOf 的 numbers 入参）。
      const episode = episodeOf(data.episode, null)
      if (!episode) return state
      return appendFrom(
        state,
        [
          {
            skill: FLOW_SKILLS.planner_split,
            kind: "episode",
            text: episodeText(episode),
            episode,
          },
        ],
        {
          phase: "running",
          step: "plan_episodes",
          episodes: mergeEpisodes(state.episodes, [episode]),
          // 模型已经开始产出分集：等待中的请求算「已响应」
          request: requestWithModelOutput(state.request),
        },
      )
    }

    case "batch_completed": {
      const text = batchText(data)
      if (!text) return state
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.planner_split, kind: "progress", text }],
        {
          phase: "running",
          step: "plan_episodes",
          request: requestWithModelOutput(state.request),
        },
      )
    }

    case "plan_saved": {
      // 唯一可信的分集结果：plan.episodes 全量覆盖，绝不与已收到的预览合并
      const summary = planSummaryOf(data.plan)
      if (!summary) return state
      return appendFrom(
        state,
        [
          {
            skill: FLOW_SKILLS.planner_split,
            kind: "text",
            text: `分集已经拆好，共 ${summary.episodeCount} 集${sourceCharsNoteOf(data.plan)}`,
          },
        ],
        {
          phase: "running",
          step: "plan_episodes",
          plan: summary,
          episodes: summary.episodes,
          // 分集结果已经落定，说明这一轮模型确实响应过
          request: requestWithModelOutput(state.request),
        },
      )
    }

    case "job_failed": {
      // 兜底文案逐字不变（既有契约），真实原因另放 hint + 折叠详情：
      // 余额不足这类错误，只给「重试」会让人一直白点。
      const raw = failureRawOf(data)
      const advice = planFailureAdvice(raw)
      return commit(state, {
        phase: "failed",
        step: "plan_episodes",
        error: humanProgress("job_failed", data) || "拆分集没成功",
        errorHint: advice.hint,
        errorDetail: raw,
        request: settleRequest(state.request, "failed"),
      })
    }

    case "job_cancelled":
    // job_interrupted 是 C-HTTP-PLAN@1 定义的中断终态（§2.2.2），
    // 对用户而言与「停止」同义，故一并归到 cancelled；契约表未列，属向后兼容澄清。
    // 既然是同一种收尾，就必须做同一件收尾动作：后端重启把任务打断时，前端可能正挂着
    // 某一集的 running，不收回来就一直显示「生成中」，且再点停止也无效（请求早没了）。
    case "job_interrupted":
      return commit(state, {
        phase: "cancelled",
        request: settleRequest(state.request, "idle"),
        ...releaseRunningEpisodes(state),
      })

    default:
      // 未知事件：原样返回（同一引用），不得抛错、不得改状态
      return state
  }
}

/* ------------------------------------------------------------------------ *
 * 剧本事件（script_event，行为 4）
 * ------------------------------------------------------------------------ */

const SCRIPT_PROGRESS_STAGES: ReadonlySet<string> = new Set([
  "request",
  "model_request",
  "model_response",
  "validating",
  // 画风锁提示：后端在写剧本开始时说明本次沿用了哪张画风卡
  "script_draft",
  // 生成期自愈 / 校验回喂 / 出处台账的过程播报：humanProgress 已有人话映射，
  // 以前没进白名单 → 后端发了也看不到，用户只会在模型静默几分钟后突然收到结果。
  "model_retry",
  "repairing",
  "annotating",
])

/**
 * 剧本写完的终态说明（C-STEP-NOTES@2）。
 *
 * 现场：剧本已落正稿、行头也打了 ✓，但日志窗口最后一行还停在「模型正在思考」。
 * 原因是后端 `done` 事件只被写成 `kind: "text"` 的正文收尾句，藏进了折叠的展开体；
 * 常显的运行说明区没有终态句，最后一条仍是台账阶段那次 `model_request`。
 * 由 `done` 事件派生一句终态说明写进运行说明区（不是编造进度，是真实的终态信号），
 * `streamSteps` 保证它成为该行最后一条可见说明。
 */
export const SCRIPT_DONE_NOTE = "已写完"

/** 这两个 stage 说明模型已经接手，等待中的请求可以转成「已响应」 */
const SCRIPT_RESPONSE_STAGES: ReadonlySet<string> = new Set(["model_request", "model_response"])

function isSameAsLastMessage(state: FlowState, text: string): boolean {
  const last = state.messages[state.messages.length - 1]
  return last !== undefined && last.text === text
}

function reduceScriptEvent(
  state: FlowState,
  event: string,
  data: Record<string, unknown>,
): FlowState {
  const stage = typeof data.stage === "string" ? data.stage : ""

  // 请求状态 / 思考过程与业务事件同通道，先统一拦一层
  const lifecycle = reduceLifecycleEvent(state, event, data, FLOW_SKILLS.writer_script)
  if (lifecycle !== undefined) return lifecycle

  switch (event) {
    case "progress": {
      if (!SCRIPT_PROGRESS_STAGES.has(stage)) return state
      const text = humanProgress(event, data)
      if (!text) return state
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.writer_script, kind: "progress", text }],
        {
          phase: "running",
          step: "write_script",
          request: SCRIPT_RESPONSE_STAGES.has(stage)
            ? requestWithModelOutput(state.request)
            : state.request,
        },
      )
    }

    case "log": {
      // 后端只在 stage="script_draft" 推 {kind:"llm_output", text} 增量（§2.2.3）。
      // 同技能正文增量合并进最后一条正文消息：技能标签只在正文开头出现一次
      // （appendScriptText），场景卡与思考块之后照常另起一条。
      if (stage !== "script_draft") return state
      const text = typeof data.text === "string" ? data.text : ""
      if (!text) return state
      return appendScriptText(state, FLOW_SKILLS.writer_script, text, {
        phase: "running",
        step: "write_script",
        scriptChars: state.scriptChars + text.length,
        // 第一段正文到了：模型已经响应，正在往下写
        request: requestWithModelOutput(state.request),
      })
    }

    case "preview": {
      // 后端会把同一场景重复推送：连续相同文本只保留一条
      if (data.kind !== "script_scene") return state
      const text = typeof data.text === "string" ? data.text : ""
      if (!text) return state
      if (isSameAsLastMessage(state, text)) return state
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.writer_script, kind: "text", text, scene: true }],
        {
          phase: "running",
          step: "write_script",
          request: requestWithModelOutput(state.request),
        },
      )
    }

    case "error": {
      // 主文案兜底保持「写剧本没成功」；后端给了逐条原因（issues）就一条一行拼上
      const main = typeof data.error === "string" && data.error.trim() ? data.error : "写剧本没成功"
      const issues = issuesOf(data)
      const text = issueTextOf(main, issues)
      const raw = failureRawOf(data)
      const advice = planFailureAdvice(raw)
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.writer_script, kind: "error", text }],
        {
          phase: "failed",
          step: "write_script",
          // 提示条只放主文案，逐条原因在消息流里换行显示，避免把提示条撑成一坨
          error: main,
          errorHint: advice.hint,
          errorDetail: raw,
          request: settleRequest(state.request, "failed"),
        },
      )
    }

    case "done": {
      // 连写第 2 集起按「正在写的集」说话；没有每集状态记录时保持旧文案
      let runningEp: number | null = null
      for (const [key, value] of Object.entries(state.scriptStatus)) {
        if (value === "running") {
          runningEp = toIntegerPositive(Number(key))
          break
        }
      }
      const text = runningEp !== null && runningEp !== 1 ? `第 ${runningEp} 集剧本写好了` : "第一集剧本写好了"
      // 不改 phase：整链结束的确认态由调用方发 finished 决定。
      // 终态说明先写、正文收尾句放最后：前者进常显的 notesText（日志最后一行
      // 变成「已写完」），后者保持既有「最后一条消息」契约与 `last()` 断言不变。
      return appendFrom(
        state,
        [
          { skill: FLOW_SKILLS.writer_script, kind: "progress", text: SCRIPT_DONE_NOTE },
          { skill: FLOW_SKILLS.writer_script, kind: "text", text },
        ],
        { request: requestWithModelOutput(state.request) },
      )
    }

    default:
      return state
  }
}

/* ------------------------------------------------------------------------ *
 * 分镜事件（storyboard_event）
 *
 * 与写剧本共用同一套生命周期事件（request_started / thinking /
 * request_finished），但技能标签、进度文案、镜头摘要都按分镜自己的口径：
 * - preview（kind="storyboard_shot"）不进消息流，累计成这一集的镜头摘要，
 *   供分镜卡的「查看分镜」展示；
 * - error 不改 phase：分镜的成败显示在分镜卡上，不把整条链拖成失败。
 * ep 由页面层随 action 带入（一次请求只出一集），reducer 不猜归属。
 * ------------------------------------------------------------------------ */

/** 分镜进度的文案表。同一 stage 的受众动作与写剧本不同（交出去的是剧本），单独一张表；空串表示不面向用户 */
function storyboardProgressText(data: Record<string, unknown>): string {
  const stage = typeof data.stage === "string" ? data.stage : ""
  switch (stage) {
    case "request":
      return "正在把这一集的剧本交给分镜模型"
    case "model_request":
      return "模型正在思考"
    case "model_response":
      return "模型正在往下写"
    case "validating":
      return "正在检查每一镜都对得上剧本"
    default:
      return ""
  }
}

function reduceStoryboardEvent(
  state: FlowState,
  ep: number,
  event: string,
  data: Record<string, unknown>,
): FlowState {
  const target = toIntegerPositive(ep)
  if (target === null) return state

  // 请求状态 / 思考过程与业务事件同通道，先统一拦一层
  const lifecycle = reduceLifecycleEvent(state, event, data, FLOW_SKILLS.storyboard)
  if (lifecycle !== undefined) return lifecycle

  switch (event) {
    case "progress": {
      const text = storyboardProgressText(data)
      if (!text) return state
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.storyboard, kind: "progress", text }],
        { phase: "running", step: "storyboard" },
      )
    }

    case "log": {
      // 分镜的正文增量只认 stage="storyboard"：不把别的阶段的文本当成镜头输出
      const stage = typeof data.stage === "string" ? data.stage : ""
      if (stage !== "storyboard") return state
      const text = typeof data.text === "string" ? data.text : ""
      if (!text) return state
      return appendScriptText(state, FLOW_SKILLS.storyboard, text, {
        phase: "running",
        step: "storyboard",
      })
    }

    case "preview": {
      // 后端只对新增镜头推送（while count < len(shots)），不会重复；直接按顺序累计
      if (data.kind !== "storyboard_shot") return state
      const text = typeof data.text === "string" ? data.text : ""
      if (!text) return state
      const current = state.storyboardShots[target] ?? []
      return commit(state, {
        storyboardShots: { ...state.storyboardShots, [target]: [...current, text] },
      })
    }

    case "error": {
      // 主文案兜底保持「出分镜没成功」；后端给了逐条原因（issues）就一条一行拼上。
      // 提醒（warnings）是另一个通道：绝不拼进红色消息，只落到独立状态做幂等兜底——
      // 即使页面层漏传 storyboard_failed 的 warnings，提醒也不会丢。
      const main = typeof data.error === "string" && data.error.trim() ? data.error : "出分镜没成功"
      const issues = issuesOf(data)
      const warnings = warningsOf(data)
      const patch: FlowPatch = {}
      if (warnings.length > 0) {
        patch.storyboardWarnings = { ...state.storyboardWarnings, [target]: warnings }
      }
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.storyboard, kind: "error", text: issueTextOf(main, issues) }],
        patch,
      )
    }

    default:
      // 未知事件：原样返回（同一引用），不得抛错、不得改状态
      return state
  }
}

/* ------------------------------------------------------------------------ *
 * 资产清单提取事件（asset_event）
 *
 * 与写剧本 / 分镜共用生命周期事件，但内容口径是「这一次提取」：
 * - thinking：相邻思考合并进一条淡灰块（appendThinking）；
 * - text：模型吐出的清单正文（JSON）原样累积进同一条正文消息（appendScriptText），
 *   绝不塞进思考块，也不做任何补造；
 * - 生命周期事件只落请求状态，并补一句过程提示，让过程区看得见
 *   「开始提资产清单 → 模型在写 → 已经返回」；
 * - 成败显示在消息流与清单面板上，不把整条链的 phase 拖成失败。
 * ------------------------------------------------------------------------ */

/**
 * done 的 payload 里是否含「降级完成」的集：
 * 单集响应直接带 degraded；多集响应看 summary.degraded 与逐集 episodes。
 */
function assetDoneDegraded(data: Record<string, unknown>): boolean {
  const payload = recordOf(data.payload)
  const summary = recordOf(payload.summary)
  // 有集真没提成：整轮仍是失败，不能被同批其它集的「降级完成」盖过去
  if (typeof summary.failed === "number" && summary.failed > 0) return false
  if (payload.degraded === true) return true
  if (typeof summary.degraded === "number" && summary.degraded > 0) return true
  return Array.isArray(payload.episodes)
    ? payload.episodes.some((item) => recordOf(item).degraded === true)
    : false
}

function reduceAssetEvent(
  state: FlowState,
  event: string,
  data: Record<string, unknown>,
): FlowState {
  // 多集事件带公共字段 ep / index / total；单集事件不新增这些字段，全部按 undefined 处理。
  // phase 只在提示词阶段出现，缺省按清单阶段（C-ASSET-MULTI@1）。
  const ep = typeof data.ep === "number" ? data.ep : undefined
  const phase = data.phase === "prompt" ? "prompt" : "list"

  // 请求状态 / 思考过程与正文同通道，先统一拦一层；思考按集归属，绝不跨集合并
  const lifecycle = reduceLifecycleEvent(state, event, data, FLOW_SKILLS.assets, ep)

  switch (event) {
    case "request_started": {
      if (lifecycle === undefined) return state
      const index = typeof data.index === "number" ? data.index : null
      const total = typeof data.total === "number" ? data.total : null
      const text =
        ep !== undefined
          ? `第 ${ep} 集${index !== null && total !== null ? `（${index}/${total}）` : ""}· ${
              phase === "prompt" ? "生成提示词" : "提取清单"
            }`
          : phase === "prompt"
            ? "开始生成资产提示词"
            : "开始提资产清单"
      return appendFrom(lifecycle, [
        { skill: FLOW_SKILLS.assets, kind: "progress", text, ep, phase },
      ])
    }

    case "request_finished": {
      // 只剩状态条收尾：结束说明由页面按结果（成功 / 降级 / 失败 / 停止）给一次，
      // 不再往消息流追加第二条「已返回」，避免同一件事说两遍
      return lifecycle ?? state
    }

    case "thinking":
    case "thinking_truncated":
    case "thinking_omitted":
      return lifecycle ?? state

    case "text": {
      // 模型正文就是清单 JSON：原样累积、不格式化、不改写；多集按集各自成条
      const text = typeof data.text === "string" ? data.text : ""
      if (!text) return state
      return appendScriptText(
        state,
        FLOW_SKILLS.assets,
        text,
        { request: requestWithModelOutput(state.request) },
        ep,
      )
    }

    case "cancelled": {
      // 用户主动停止：不是失败，也不当成中断；只落一条中性说明，
      // 已识别到的资产由页面用后端交回的降级清单刷新。
      // 取消时后端可能先发过 ok:false 的 request_finished，状态条要一并退回空闲，
      // 否则会显示「这次请求没成功」与「已停止」自相矛盾。
      // 多集：收起「已在第 X 集停止」，并说明已完成 / 未开始的集数（C-ASSET-MULTI@1）。
      const payload = recordOf(data.payload)
      const summary = recordOf(payload.summary)
      const stoppedAtEp = typeof summary.stopped_at_ep === "number" ? summary.stopped_at_ep : null
      const finished = Array.isArray(payload.episodes) ? payload.episodes.length : 0
      const skipped = typeof summary.skipped === "number" ? summary.skipped : 0
      const text =
        stoppedAtEp !== null
          ? `已在第 ${stoppedAtEp} 集停止：已完成 ${finished} 集，未开始 ${skipped} 集`
          : "已停止，已保留能识别到的资产"
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.assets, kind: "progress", text }],
        { request: { status: "idle", elapsedMs: null } },
      )
    }

    case "error": {
      // 主文案兜底保持「提资产清单没成功」；逐条原因一条一行拼上，与其它技能同口径
      const main =
        typeof data.error === "string" && data.error.trim() ? data.error : "提资产清单没成功"
      const detail = typeof data.error === "string" ? data.error.trim() : ""
      const issues = issuesOf(data)
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.assets, kind: "error", text: issueTextOf(main, issues), ep }],
        {
          request: {
            status: "failed",
            elapsedMs: state.request.elapsedMs,
            ...(detail ? { detail } : {}),
          },
        },
      )
    }

    case "done": {
      // 降级完成：模型这一步没成功，但规则结果已落盘。状态条必须说「完成了」，
      // 否则前端会保留 request_finished(ok:false) 留下的失败文案。
      // 与生命周期事件共用 requestStateOf，两边判据一致。
      if (assetDoneDegraded(data)) {
        return commit(state, {
          // 保留 request_finished 带来的降级类别，否则会退回通用句
          request: requestStateOf(
            "degraded",
            state.request.elapsedMs,
            undefined,
            state.request.degradedKind,
          ),
        })
      }
      // 多集：整批汇总由页面 notice 统一给出，消息流不再追加第二条
      if (ep !== undefined && data.payload !== undefined) {
        return lifecycle ?? state
      }
      // request_finished 已收尾时不造新对象；缺失时按成功收尾，状态条不悬着
      const request = settleRequest(state.request, "done")
      if (request === state.request) return state
      return commit(state, { request })
    }

    default:
      return lifecycle ?? state
  }
}

/* ------------------------------------------------------------------------ *
 * 入口
 * ------------------------------------------------------------------------ */

function resetForReplan(state: FlowState): FlowState {
  // 清空内容但保留 seq：否则新消息会与已渲染的 DOM key 撞车
  const seq = readSeq(state)
  const fresh: FlowState = {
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
  return withSeq(fresh, seq)
}

export function reduceFlow(state: FlowState, action: FlowAction): FlowState {
  switch (action.type) {
    case "start":
      // 资产清单是本地整理步骤，不发任何请求：只切步骤，不把整链说成「正在跑」。
      // 否则底部会出现「正在请求大模型 / 停止」这类与事实不符的状态。
      if (action.step === "asset_list") {
        return commit(state, { step: action.step, ...NO_FAILURE })
      }
      return commit(state, {
        phase: "running",
        step: action.step,
        ...NO_FAILURE,
        request: beginRequestStage(state.request, action.step),
      })

    case "say":
      return appendFrom(state, [
        { skill: action.skill, kind: action.kind ?? "text", text: action.text },
      ])

    case "plan_event":
      return reducePlanEvent(state, action.event, action.data)

    case "script_event":
      return reduceScriptEvent(state, action.event, action.data)

    case "script_delta": {
      const delta = Math.trunc(action.chars)
      if (!Number.isFinite(delta) || delta <= 0) return state
      return commit(state, { scriptChars: state.scriptChars + delta })
    }

    case "finished":
      return commit(state, {
        phase: "awaiting_confirm",
        ...NO_FAILURE,
        // 整链跑完却一直没收到 request_finished 时，状态条也要收尾
        request: settleRequest(state.request, "done"),
        // 链级收尾：不该再有集挂在「进行中」
        ...releaseRunningEpisodes(state),
      })

    case "failed":
      return commit(state, {
        phase: "failed",
        error: action.message,
        errorHint: planFailureAdvice(action.message).hint,
        errorDetail: "",
        request: settleRequest(state.request, "failed"),
        // 链级失败同样收回进行中标记：失败集由 episode_failed 单独标红，
        // 不能被一条悬挂的 running 说成「还在生成」
        ...releaseRunningEpisodes(state),
      })

    case "request_failed":
      return commit(state, {
        request: { status: "failed", elapsedMs: state.request.elapsedMs, detail: action.detail },
      })

    case "cancelled":
      // 用户主动停止：不是失败，也不当成中断。
      // 取消时后端可能先发过 ok:false 的 request_finished，状态条要一并退回空闲，
      // 否则会显示「这次请求没成功」与「已停止」自相矛盾；旧错误文案同理一并收回。
      return commit(state, {
        phase: "cancelled",
        ...NO_FAILURE,
        request: settleRequest(state.request, "idle"),
        // 停止必须收回进行中标记：改编剧本 / 资产 / 分镜的画布与「停止生成」按钮
        // 都由它派生，漏收就是「点了停止还停在生成中 UI」。口径与 episode_reset 一致
        // ——running 直接删除（回到「没记录＝还没写」），已写成 / 已失败的集不受影响。
        ...releaseRunningEpisodes(state),
      })

    case "replan":
      return resetForReplan(state)

    case "episode_started": {
      const ep = toIntegerPositive(action.ep)
      if (ep === null) return state
      if (state.scriptStatus[ep] === "running") return state
      // 重写这一集：旧的一轮失败原因不再保留
      const scriptIssues = { ...state.scriptIssues }
      delete scriptIssues[ep]
      return commit(state, { scriptStatus: { ...state.scriptStatus, [ep]: "running" }, scriptIssues })
    }

    case "episode_done": {
      const ep = toIntegerPositive(action.ep)
      if (ep === null) return state
      if (state.scriptStatus[ep] === "done") return state
      return commit(state, { scriptStatus: { ...state.scriptStatus, [ep]: "done" } })
    }

    case "episode_regenerated": {
      // 重新生成成功：新稿覆盖旧稿（scriptStatus 回到 done），但旧分镜不再
      // 有效（后端 invalidate_episode_downstream 已同步清掉），内存里一并删掉。
      // 旧的一轮失败原因也一并清掉（口径与 episode_started 一致）。全部键都
      // 本就不存在时（理论上不发生，重新生成的对象必是已写好的集）原引用返回。
      const ep = toIntegerPositive(action.ep)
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
      const scriptStatus: Record<number, FlowEpisodeScriptStatus> = {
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

    case "draft_persisted": {
      // 只读复核证明正稿已在盘：请求本身没收到完成信号，但这一集是可用的。
      // - 状态条从 failed 收回 done，顶部不再说「这一轮没跑完」；
      // - 整链从 failed 拉回运行态（调用方随后照常 finished / 继续下一集）；
      // - 追加一条过程提示（kind="progress"，不是红色 error），把失败降级为提示。
      const text = action.text.trim()
      if (!text) return state
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.writer_script, kind: "progress", text }],
        {
          phase: "running",
          ...NO_FAILURE,
          request: { status: "done", elapsedMs: state.request.elapsedMs },
        },
      )
    }

    case "episode_failed": {
      const ep = toIntegerPositive(action.ep)
      if (ep === null) return state
      const issues = action.issues && action.issues.length > 0 ? action.issues : null
      const scriptIssues = { ...state.scriptIssues }
      if (issues) scriptIssues[ep] = issues
      else delete scriptIssues[ep]
      return commit(state, { scriptStatus: { ...state.scriptStatus, [ep]: "failed" }, scriptIssues })
    }

    case "episode_reset": {
      const ep = toIntegerPositive(action.ep)
      if (ep === null) return state
      if (state.scriptStatus[ep] === undefined && state.scriptIssues[ep] === undefined) return state
      const scriptStatus = { ...state.scriptStatus }
      const scriptIssues = { ...state.scriptIssues }
      delete scriptStatus[ep]
      delete scriptIssues[ep]
      return commit(state, { scriptStatus, scriptIssues })
    }


    case "asset_lock_changed": {
      // 清单锁定只影响本集的分镜准入：同值重复下发保持原引用（幂等）
      const ep = toIntegerPositive(action.ep)
      if (ep === null) return state
      if (state.assetLocked[ep] === action.locked) return state
      return commit(state, { assetLocked: { ...state.assetLocked, [ep]: action.locked } })
    }

    case "episodes_restored": {
      // 每集状态恢复：只补空白记录，绝不覆盖进行中 / 已完成 / 已失败
      let changed = false
      let issuesChanged = false
      const scriptStatus = { ...state.scriptStatus }
      const scriptIssues = { ...state.scriptIssues }
      for (const item of action.items) {
        const ep = toIntegerPositive(item?.ep)
        if (ep === null) continue
        if (scriptStatus[ep] !== undefined) continue
        if (item.status === "failed") {
          scriptStatus[ep] = "failed"
          // 失败恢复带逐条原因时原样落账；没带就不造空数组，口径与 episode_failed 一致
          if (Array.isArray(item.issues) && item.issues.length > 0) {
            scriptIssues[ep] = [...item.issues]
            issuesChanged = true
          }
        } else {
          scriptStatus[ep] = "done"
        }
        changed = true
      }
      if (!changed) return state
      return commit(state, {
        scriptStatus,
        // 没有失败原因落账时保持 scriptIssues 原引用：只动真正变化的那部分
        scriptIssues: issuesChanged ? scriptIssues : state.scriptIssues,
      })
    }

    case "asset_event":
      return reduceAssetEvent(state, action.event, action.data)

    case "storyboard_event": {
      const ep = toIntegerPositive(action.ep)
      if (ep === null) return state
      return reduceStoryboardEvent(state, ep, action.event, action.data)
    }

    case "storyboard_started": {
      const ep = toIntegerPositive(action.ep)
      if (ep === null) return state
      if (state.storyboardStatus[ep] === "running") return state
      // 重出这一集：上一轮的失败原因、提醒与镜头摘要都不再保留
      const storyboardIssues = { ...state.storyboardIssues }
      delete storyboardIssues[ep]
      const storyboardWarnings = { ...state.storyboardWarnings }
      delete storyboardWarnings[ep]
      const storyboardShots = { ...state.storyboardShots }
      delete storyboardShots[ep]
      // 重出这一集：上一轮失败时带回的清单计数一并清掉，新一轮会重新带
      const storyboardAssetStats = { ...state.storyboardAssetStats }
      delete storyboardAssetStats[ep]
      // 重出这一集：上一轮按旧模型重判的段长条目一并清掉，新一轮结果会重新写入
      const segmentNotices = { ...state.segmentNotices }
      delete segmentNotices[ep]
      return commit(state, {
        storyboardStatus: { ...state.storyboardStatus, [ep]: "running" },
        storyboardIssues,
        storyboardWarnings,
        storyboardAssetStats,
        segmentNotices,
        storyboardShots,
      })
    }

    case "storyboard_done": {
      const ep = toIntegerPositive(action.ep)
      if (ep === null) return state
      const current = state.storyboardWarnings[ep]
      // 出分镜完成可带后端的提示词三态：带了就写，没带保留旧值
      // （分镜刚出完时提示词没被改动，不能凭空重置成「未生成」）。
      let promptStatus = state.promptStatus
      let promptChanged = false
      if (action.promptsStatus !== undefined && isPromptStatus(action.promptsStatus)) {
        if (state.promptStatus[ep] !== action.promptsStatus) {
          promptStatus = { ...state.promptStatus, [ep]: action.promptsStatus }
          promptChanged = true
        }
      }
      // 同一轮重复收尾（状态已 done、提醒逐条相同、提示词状态也没变）不造新对象：
      // 既保住既有 toBe 断言，也保住界面上的展开状态。
      if (
        state.storyboardStatus[ep] === "done" &&
        sameTextList(current, action.warnings) &&
        !promptChanged
      ) {
        return state
      }
      const storyboardWarnings = { ...state.storyboardWarnings }
      // 新一轮提醒非空才写入（拷一份，不长期持有调用方的数组）
      if (action.warnings && action.warnings.length > 0) {
        storyboardWarnings[ep] = [...action.warnings]
      } else {
        // 这一轮没有提醒：上一轮的残留必须清掉，绝不把旧提醒挂在新分镜上
        delete storyboardWarnings[ep]
      }
      return commit(state, {
        storyboardStatus: { ...state.storyboardStatus, [ep]: "done" },
        storyboardWarnings,
        promptStatus,
      })
    }

    case "storyboard_failed": {
      const ep = toIntegerPositive(action.ep)
      if (ep === null) return state
      const issues = action.issues && action.issues.length > 0 ? action.issues : null
      const storyboardIssues = { ...state.storyboardIssues }
      if (issues) storyboardIssues[ep] = issues
      else delete storyboardIssues[ep]
      // 失败卡的灰栏：提醒与真错误一起落账，空则清掉上一轮残留
      const storyboardWarnings = { ...state.storyboardWarnings }
      if (action.warnings && action.warnings.length > 0) {
        storyboardWarnings[ep] = [...action.warnings]
      } else {
        delete storyboardWarnings[ep]
      }
      // 清单三计数只跟「响应真带了 asset_stats」落账；网络失败 / 编译失败 /
      // 旧版本后端不带时清掉该集上一轮残留，绝不补造
      const storyboardAssetStats = { ...state.storyboardAssetStats }
      if (action.assetStats) {
        storyboardAssetStats[ep] = {
          ...action.assetStats,
          skippedNames: [...action.assetStats.skippedNames],
        }
      } else {
        delete storyboardAssetStats[ep]
      }
      return commit(state, {
        storyboardStatus: { ...state.storyboardStatus, [ep]: "failed" },
        storyboardIssues,
        storyboardWarnings,
        storyboardAssetStats,
      })
    }

    case "storyboard_reset": {
      const ep = toIntegerPositive(action.ep)
      if (ep === null) return state
      if (
        state.storyboardStatus[ep] === undefined &&
        state.storyboardIssues[ep] === undefined &&
        state.storyboardWarnings[ep] === undefined &&
        state.storyboardAssetStats[ep] === undefined &&
        state.storyboardShots[ep] === undefined
      ) {
        return state
      }
      const storyboardStatus = { ...state.storyboardStatus }
      const storyboardIssues = { ...state.storyboardIssues }
      const storyboardWarnings = { ...state.storyboardWarnings }
      const storyboardAssetStats = { ...state.storyboardAssetStats }
      const storyboardShots = { ...state.storyboardShots }
      delete storyboardStatus[ep]
      delete storyboardIssues[ep]
      delete storyboardWarnings[ep]
      delete storyboardAssetStats[ep]
      delete storyboardShots[ep]
      return commit(state, {
        storyboardStatus,
        storyboardIssues,
        storyboardWarnings,
        storyboardAssetStats,
        storyboardShots,
      })
    }

    case "storyboard_warnings": {
      // 切换出片模型成功后，只替换灰栏里的旧段长条目；不动出分镜状态与提示词三态
      const ep = toIntegerPositive(action.ep)
      if (ep === null) return state
      const current = state.storyboardWarnings[ep]
      const incoming = action.warnings ?? []
      if (incoming.length === 0) {
        if (current === undefined) return state
        const storyboardWarnings = { ...state.storyboardWarnings }
        delete storyboardWarnings[ep]
        return commit(state, { storyboardWarnings })
      }
      if (sameTextList(current, incoming)) return state
      return commit(state, {
        storyboardWarnings: { ...state.storyboardWarnings, [ep]: [...incoming] },
      })
    }

    case "segment_notices": {
      // 段长消息的 ep 必须是正整数本身：小数不截断、不落账，避免覆盖别的集
      const ep = toPositiveInt(action.ep)
      if (ep === null) return state
      const warnings = action.notices?.warnings ?? []
      const errors = action.notices?.errors ?? []
      // 两个数组都空：删掉该集键，不留空对象
      if (warnings.length === 0 && errors.length === 0) {
        if ((state.segmentNotices ?? {})[ep] === undefined) return state
        const segmentNotices = { ...state.segmentNotices }
        delete segmentNotices[ep]
        return commit(state, { segmentNotices })
      }
      const next: VideoModelEpisodeNotices = { warnings: [...warnings], errors: [...errors] }
      if (sameNotices((state.segmentNotices ?? {})[ep], next)) return state
      return commit(state, {
        segmentNotices: { ...state.segmentNotices, [ep]: next },
      })
    }

    case "segment_notices_all": {
      // 挂载恢复与切换成功都是整份替换：只保留非空项，键统一转成正整数
      const next: Record<number, VideoModelEpisodeNotices> = {}
      for (const [key, notices] of Object.entries(action.byEp ?? {})) {
        // HTTP 响应的键是字符串，这里显式 Number(key) 后再做严格的整数校验
        const ep = toPositiveInt(Number(key))
        if (ep === null) continue
        const warnings = Array.isArray(notices?.warnings) ? notices.warnings : []
        const errors = Array.isArray(notices?.errors) ? notices.errors : []
        if (warnings.length === 0 && errors.length === 0) continue
        next[ep] = { warnings: [...warnings], errors: [...errors] }
      }
      // 内容没变就返回原引用：重复下发同一份重判结果不造新对象
      const nextEps = Object.keys(next)
      const current = state.segmentNotices ?? {}
      if (nextEps.length === Object.keys(current).length) {
        let same = true
        for (const key of nextEps) {
          const ep = Number(key)
          if (!sameNotices(current[ep], next[ep])) {
            same = false
            break
          }
        }
        if (same) return state
      }
      return commit(state, { segmentNotices: next })
    }

    case "storyboard_restored": {
      // 分镜状态恢复：只补空白记录，绝不覆盖进行中 / 已完成 / 已失败
      let changed = false
      const storyboardStatus = { ...state.storyboardStatus }
      for (const raw of action.eps) {
        const ep = toIntegerPositive(raw)
        if (ep === null || storyboardStatus[ep] !== undefined) continue
        storyboardStatus[ep] = "done"
        changed = true
      }
      const storyboardShots = { ...state.storyboardShots }
      if (action.shots) {
        for (const [epStr, shotList] of Object.entries(action.shots)) {
          const ep = toIntegerPositive(Number(epStr))
          if (ep !== null && Array.isArray(shotList) && shotList.length > 0) {
            if (!storyboardShots[ep] || storyboardShots[ep].length === 0) {
              storyboardShots[ep] = [...shotList]
              changed = true
            }
          }
        }
      }
      if (!changed) return state
      return commit(state, { storyboardStatus, storyboardShots })
    }

    case "prompt_status": {
      // 单集更新：后端预检 / 编译 / 出分镜结果给出的三态，原样落账
      const ep = toIntegerPositive(action.ep)
      if (ep === null) return state
      if (!isPromptStatus(action.status)) return state
      if (state.promptStatus[ep] === action.status) return state
      return commit(state, { promptStatus: { ...state.promptStatus, [ep]: action.status } })
    }

    case "prompts_restored": {
      // 批量恢复：挂载时按磁盘哈希恢复三态，坏值 / 非法集号跳过，绝不补造
      let changed = false
      const promptStatus = { ...state.promptStatus }
      for (const item of action.items) {
        const ep = toIntegerPositive(item?.ep)
        if (ep === null || !isPromptStatus(item?.status)) continue
        if (promptStatus[ep] === item.status) continue
        promptStatus[ep] = item.status
        changed = true
      }
      if (!changed) return state
      return commit(state, { promptStatus })
    }


    default:
      return state
  }
}

/* ------------------------------------------------------------------------ *
 * 事件名归一化
 *
 * 后端有两种写法：
 * - SSE 带 `event:` 行：client 直接把事件名交回来（分集 job 通道、剧本流都是这种）；
 * - 只有 `data:` 行、名字放在 payload 的 event 字段里：client 只能回默认的 "message"。
 *
 * 两种都要认，否则同一个 request_started 换一种写法就被当成未知事件丢掉，
 * 状态条会一直停在上一轮的「本轮完成」。
 * ------------------------------------------------------------------------ */

export function flowEventName(event: string, data: Record<string, unknown>): string {
  if (event !== "message") return event
  const named = data.event
  return typeof named === "string" && named.trim() ? named.trim() : event
}

/* ------------------------------------------------------------------------ *
 * 报文解析：不合法就返回 null，绝不补字段
 * ------------------------------------------------------------------------ */

export interface StyleNumbers {
  segment_seconds: [number, number]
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

function chaptersOfSpans(spans: unknown): number[] {
  if (!Array.isArray(spans)) return []
  const chapters = new Set<number>()
  for (const span of spans) {
    if (!isRecord(span)) continue
    const chapter = toIntegerPositive(span.chapter)
    if (chapter !== null) chapters.add(chapter)
  }
  return Array.from(chapters).sort((a, b) => a - b)
}

/** 折算时长：只认后端 estimated_seconds（代码折算的事实值）；缺失/非正数 → null。
 *  折算与目标是两个口径（C-UI-DURATION@1），不再用 target_seconds 兜底合并；
 *  C-CHARS-BASIS@1 起不再作为分集行展示主值，仅供段数估算等内部消费 */
function estimatedSecondsOf(item: Record<string, unknown>): number | null {
  return toPositiveNumber(item.estimated_seconds)
}

/** 本集原料字数（C-CHARS-BASIS@1）：直取后端 chars；缺失/非数/负数 → null，不推算、不编造 */
function charsOf(item: Record<string, unknown>): number | null {
  return toNonNegativeInt(item.chars)
}

/** 原料上下限（chars_floor / chars_ceiling）：0 表示后端算不出对照区间（per_ep 或该集目标非法），
 *  与缺失同义——前端遇 0 不渲染对照区间（C-CHARS-BASIS@1 failure semantics） */
function charsBoundOf(value: unknown): number | null {
  const bound = toNonNegativeInt(value)
  return bound !== null && bound > 0 ? bound : null
}

/** episode_preview.data.episode（C-HTTP-PLAN@1）→ 单集预览；不合法返回 null */
export function episodeOf(
  raw: unknown,
  numbers: StyleNumbers | null,
): FlowEpisodePreview | null {
  if (!isRecord(raw)) return null

  const ep = toIntegerPositive(raw.ep)
  if (ep === null) return null

  const seconds = estimatedSecondsOf(raw)
  const targetSeconds = toPositiveNumber(raw.target_seconds)
  const hasChars = "chars" in raw
  const hasFloor = "chars_floor" in raw
  const hasCeiling = "chars_ceiling" in raw
  return {
    ep,
    // 后端没给标题就保持空串：禁止前端造标题
    title: typeof raw.title === "string" ? raw.title : "",
    seconds,
    targetSeconds,
    ...(hasChars ? { chars: charsOf(raw) } : {}),
    ...(hasFloor ? { charsFloor: charsBoundOf(raw.chars_floor) } : {}),
    ...(hasCeiling ? { charsCeiling: charsBoundOf(raw.chars_ceiling) } : {}),
    // 段数沿用「估算优先，缺失才用目标时长」的既有展示口径（C-STYLE@1）：
    // 段数是产出预估，不参与折算/目标对照，故保留既有输入口径
    segments: segmentsFor(seconds ?? targetSeconds, numbers),
    chapters: chaptersOfSpans(raw.source_spans),
  }
}

/**
 * 章 → 集：唯一解析入口。
 *
 * 四 Tab 的每一行是「来源章节」，不是「集」。一个章可能被拆成多集，也可能和
 * 别的章合并成一集，所以任何入口都不得再用 `chapter.num` 当集号。这里只做
 * 纯查表：计划不存在 / 章节号非法 → 空数组；命中多集按集号升序返回。
 */
export function episodesForChapter(
  plan: FlowPlanSummary | null | undefined,
  chapter: unknown,
): FlowEpisodePreview[] {
  const num = toIntegerPositive(chapter)
  if (!plan || num === null) return []
  return plan.episodes
    .filter((episode) => episode.chapters.includes(num))
    .slice()
    .sort((a, b) => a.ep - b.ep)
}

/** 章 → 首个命中集；没有命中返回 null（绝不回退成章节号）。 */
export function episodeForChapter(
  plan: FlowPlanSummary | null | undefined,
  chapter: unknown,
): FlowEpisodePreview | null {
  return episodesForChapter(plan, chapter)[0] ?? null
}

/** plan_saved.data.plan（C-HTTP-PLAN@1）→ 摘要；不合法返回 null，绝不补字段 */
export function planSummaryOf(raw: unknown): FlowPlanSummary | null {
  if (!isRecord(raw)) return null

  const planId = typeof raw.plan_id === "string" ? raw.plan_id.trim() : ""
  if (!planId) return null

  const revision = toNonNegativeInt(raw.revision)
  if (revision === null) return null

  if (!Array.isArray(raw.episodes)) return null

  const episodes: FlowEpisodePreview[] = []
  for (const item of raw.episodes) {
    const episode = episodeOf(item, null)
    // 有一项解析不出来就整体判为不合法：宁可退回旧快照，也不写半份计划
    if (!episode) return null
    episodes.push(episode)
  }

  episodes.sort((a, b) => a.ep - b.ep)
  const summary: FlowPlanSummary = {
    planId,
    revision,
    // episodeCount 与 episodes.length 必须一致（验收 ④），不信任后端的 episode_count
    episodeCount: episodes.length,
    episodes,
    planningMethod: typeof raw.planning_method === "string" ? raw.planning_method : undefined,
  }
  return summary
}

/**
 * plan_saved 文案里的原文事实：只用 plan.capacity_hint 的客观字段拼装。
 *
 * 集数的合法依据只有两个——用户指定的 N，或模型交出的 state_changes 条数；
 * 容量不再参与判断，所以这里**只报「原文 X 字」这个客观事实**，绝不写
 * 「容量建议几集」「每集约多少字」「按多少秒估算几集」这类把容量当预期的说法。
 *
 * - `basis` 非空才认为后端确实带了原文口径，才补这句事实；
 * - `total_source_chars` 缺失 / 非法 / 非正数时整句不出，只保留基础句；
 * - `recommended` / `seconds_per_episode` **不参与**：它们只服务旧的容量估算口径；
 * - 数字全部直取后端，前端不自算、不编造。
 *
 * 返回带前导句号的整句（基础句本身没有句号），不需要时返回空串。
 */
function sourceCharsNoteOf(rawPlan: unknown): string {
  if (!isRecord(rawPlan)) return ""
  const hint = rawPlan.capacity_hint
  if (!isRecord(hint)) return ""
  const basis = typeof hint.basis === "string" ? hint.basis.trim() : ""
  if (!basis) return ""
  const totalChars = toNonNegativeInt(hint.total_source_chars)
  // 「原文 0 字」不是可用的事实：宁可只说「共 N 集」
  if (totalChars === null || totalChars <= 0) return ""
  return `。原文 ${totalChars} 字。`
}

/* ------------------------------------------------------------------------ *
 * 分集结果的只读核对（后端 episode_count_check）
 *
 * 集数完全由模型按剧情自然断点决定；旧计划里的 requested 只作历史信息，
 * 前端只读实际集数与逐集客观数据，不再据此弹任何确认框或要求用户决策。
 * 没有可用数据时映射成 null——不冒「0 集」之类的噪音。
 * ------------------------------------------------------------------------ */

/**
 * 确认框里的单集一行：集号、字数、来源区间。
 *
 * `lower` / `upper` / `status` 是后端按容量区间算的镜像字段——契约照收，
 * 但**不再驱动任何文案或角标**（容量不是集数判据，不说「偏短/偏长」）。
 */
export interface FlowEpisodeCountRow {
  ep: number
  chars: number
  lower: number
  upper: number
  /** 后端容量口径下的 under / over / ok：仅做契约镜像，界面不再展示 */
  status: "under" | "over" | "ok"
  /** 人话区间（如「第 1 章 1–2 行」）；后端没给区间就是空数组 */
  spanLabels: string[]
}

/**
 * 后端 capacity_hint 的前端镜像。
 *
 * 集数判据里已经没有「容量」这一项：`lo` / `hi` / `recommended` / `perEpisodeChars`
 * 仍然照后端字段解析保存（契约镜像，不再驱动任何文案或弹框），
 * 前端只会拿 `totalChars` 说一句客观事实「原文 X 字」。
 */
export interface FlowCapacityHint {
  totalChars: number
  perEpisodeChars: number
  lo: number
  hi: number
  recommended: number
  /** 后端 capacity_hint.seconds_per_episode；旧计划缺失/非法为 null（不编默认 90） */
  secondsPerEpisode: number | null
}

/** 集间均衡：最大集 / 最小集与倍数 */
export interface FlowEpisodeBalance {
  largeEp: number
  largeChars: number
  smallEp: number
  smallChars: number
  ratio: number
}

/** 自报时长与字数折算不符：两个秒数都来自后端，前端只展示 */
export interface FlowEpisodeDurationMismatch {
  ep: number
  chars: number
  declaredSeconds: number
  derivedSeconds: number
  ratio: number
  targetSeconds: number
}

export interface FlowEpisodeCountCheck {
  requested: number | null
  actual: number
  match: boolean | null
  /** 后端历史字段：旧计划可能带回「核对不一致」标记；只作历史信息，不参与判定 */
  requiresConfirmation: boolean

  rows: FlowEpisodeCountRow[]
  outOfRange: number[]
  countStatus: "ok" | "under" | "over"
  capacity: FlowCapacityHint | null
  balance: FlowEpisodeBalance | null
  durations: FlowEpisodeDurationMismatch[]
}

function capacityHintOf(raw: unknown): FlowCapacityHint | null {
  if (!isRecord(raw)) return null
  const totalChars = toNonNegativeInt(raw.total_source_chars)
  const perEpisodeChars = toPositiveNumber(raw.per_ep_chars)
  const lo = toNonNegativeInt(raw.lo)
  const hi = toNonNegativeInt(raw.hi)
  const recommended = toNonNegativeInt(raw.recommended)
  if (
    totalChars === null ||
    perEpisodeChars === null ||
    lo === null ||
    hi === null ||
    recommended === null ||
    lo <= 0 ||
    hi <= 0 ||
    recommended <= 0
  ) {
    return null
  }
  return {
    totalChars,
    perEpisodeChars: Math.round(perEpisodeChars),
    lo,
    hi,
    recommended,
    // 单集标称秒数只认后端字段：字符串 / 0 / 负数 / NaN 一律视为没给，绝不编默认值
    secondsPerEpisode: toPositiveNumber(raw.seconds_per_episode),
  }
}

function balanceOf(detail: unknown): FlowEpisodeBalance | null {
  if (!isRecord(detail)) return null
  const largeEp = toIntegerPositive(detail.large_ep)
  const smallEp = toIntegerPositive(detail.small_ep)
  const largeChars = toNonNegativeInt(detail.large_chars)
  const smallChars = toNonNegativeInt(detail.small_chars)
  const ratio = toPositiveNumber(detail.ratio)
  if (
    largeEp === null ||
    smallEp === null ||
    largeChars === null ||
    smallChars === null ||
    ratio === null
  ) {
    return null
  }
  return { largeEp, largeChars, smallEp, smallChars, ratio }
}

function durationMismatchesOf(raw: unknown): FlowEpisodeDurationMismatch[] {
  if (!Array.isArray(raw)) return []
  const items: FlowEpisodeDurationMismatch[] = []
  for (const item of raw) {
    if (!isRecord(item)) continue
    const ep = toIntegerPositive(item.ep)
    const chars = toNonNegativeInt(item.chars)
    const declaredSeconds = toPositiveNumber(item.declared_seconds)
    const derivedSeconds = toPositiveNumber(item.derived_seconds)
    const ratio = toPositiveNumber(item.ratio)
    const targetSeconds = toPositiveNumber(item.target_seconds)
    if (
      ep === null ||
      chars === null ||
      declaredSeconds === null ||
      derivedSeconds === null ||
      ratio === null ||
      targetSeconds === null
    ) {
      continue
    }
    items.push({ ep, chars, declaredSeconds, derivedSeconds, ratio, targetSeconds })
  }
  items.sort((a, b) => a.ep - b.ep)
  return items
}

function spanLabelsOf(spans: unknown): string[] {
  if (!Array.isArray(spans)) return []
  const labels: string[] = []
  for (const span of spans) {
    if (!isRecord(span)) continue
    const chapter = toIntegerPositive(span.chapter)
    const start = toIntegerPositive(span.start_line)
    const end = toIntegerPositive(span.end_line)
    if (chapter === null) continue
    if (start !== null && end !== null && end >= start) {
      labels.push(start === end ? `第 ${chapter} 章 ${start} 行` : `第 ${chapter} 章 ${start}–${end} 行`)
    } else {
      labels.push(`第 ${chapter} 章`)
    }
  }
  return labels
}

/**
 * EpisodePlanResponse.episode_count_check → 前端结构（只读镜像）。
 *
 * - 结构照后端镜像（实际集数、逐集字数、均衡、时长都是客观数据）；
 * - requested / requiresConfirmation 只在旧计划里存在，读取时保持宽松：
 *   它们是历史信息，**不驱动任何确认框或开工闸门**；
 * - 输入不合法 → 返回 null，界面不出现任何相关展示。
 * 只认后端给的数字与状态，不推算、不补造。
 */
export function episodeCountCheckOf(raw: unknown): FlowEpisodeCountCheck | null {
  if (!isRecord(raw)) return null

  const requested = toIntegerPositive(raw.requested)
  const actual = toNonNegativeInt(raw.actual)
  if (actual === null) return null

  const countStatus =
    raw.count_status === "under" || raw.count_status === "over" ? raw.count_status : "ok"
  const capacity = capacityHintOf(raw.capacity_hint)
  const balance = balanceOf(raw.balance_detail)
  const durations = durationMismatchesOf(raw.duration_mismatch)
  // 智能推荐路径没有任何「建议类确认」：容量不是判据，均衡/时长问题由后端判错误或走提醒栏，
  // 都不进集数弹窗。所以这里不能再借任何建议去返回一份「需要确认」的结构。
  if (requested === null && capacity === null && balance === null && durations.length === 0) {
    return null
  }

  const rows: FlowEpisodeCountRow[] = []
  if (Array.isArray(raw.episodes)) {
    for (const item of raw.episodes) {
      if (!isRecord(item)) continue
      const ep = toIntegerPositive(item.ep)
      const chars = toNonNegativeInt(item.chars)
      if (ep === null || chars === null) continue
      const status =
        item.status === "under" || item.status === "over" || item.status === "ok"
          ? item.status
          : "ok"
      rows.push({
        ep,
        chars,
        lower: toNonNegativeInt(item.chars_lower) ?? 0,
        upper: toNonNegativeInt(item.chars_upper) ?? 0,
        status,
        spanLabels: spanLabelsOf(item.spans),
      })
    }
  }
  rows.sort((a, b) => a.ep - b.ep)

  const outOfRange = Array.isArray(raw.out_of_range)
    ? raw.out_of_range
        .map((value) => toIntegerPositive(value))
        .filter((value): value is number => value !== null)
    : rows.filter((row) => row.status !== "ok").map((row) => row.ep)

  const requiresConfirmation = raw.requires_confirmation === true
  return {
    requested,
    actual,
    match:
      typeof raw.match === "boolean"
        ? raw.match
        : requested === null
          ? null
          : requested === actual,
    requiresConfirmation,

    rows,
    outOfRange,
    countStatus,
    capacity,
    balance,
    durations,
  }
}

/*
 * 集数确认相关的纯函数已整体下线：集数只走智能推荐，不存在「用户指定 N 集」，
 * 因此没有「指定 vs 实际」的确认框、开工闸门或 409 兜底。旧计划里的
 * requested / 核对字段仍按 episodeCountCheckOf 宽松读取，只作历史信息。
 */


/* ------------------------------------------------------------------------ *
 * 思考块自动收起（行为 10）
 *
 * 同一个技能先把思考过程吐完、接着开始写正文时，思考块就该让位给正文；
 * 但用户自己点过展开/收起的块，一律以用户的选择为准，不再自动改。
 * 不同技能之间互不影响：drama-planner 的正文不该收起 drama-writer 的思考块。
 * ------------------------------------------------------------------------ */

/**
 * 算出「因为后面出现了正文而应当自动收起」的思考块 seq 集合。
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
const PLAN_STREAM_HINTS = ["batch_index", "batch_total", "completed_episodes"] as const

function belongsToPlanStream(data: Record<string, unknown>): boolean {
  return PLAN_STREAM_HINTS.some((key) => key in data)
}

/* ------------------------------------------------------------------------ *
 * 失败原因翻译（把「重试一百次也不会好」的错误说清楚）
 *
 * 现场：后端把真实原因写进了 job 台账和 job_failed 事件的 message 字段
 * （例如 `API HTTP 402: ... account balance is insufficient`），但失败提示条
 * 以前一律显示「拆分集没成功，原文没有被改动」+「重试」。用户只能反复点重试，
 * 完全不知道是账户余额不足。
 *
 * 口径：只翻译能给出**明确下一步动作**的常见错误；认不出来的保持原样，
 * 技术原文放进可折叠详情，绝不塞进面向用户的 `error` 字段。
 * ------------------------------------------------------------------------ */

export interface FailureAdvice {
  /** 一句大白话 + 该怎么做；认不出来时为空串 */
  hint: string
  /** 立刻再点重试是否有意义（只用于文案判断，不禁用按钮） */
  retryUseful: boolean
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
    // 分集卡校验失败：后端已把错误持续回喂模型自动修正，走到这里说明修到上限仍没过。
    // 给下一步动作，不把「至少要有 2 个被拒绝的候选断点」这类技术原文当面甩给用户。
    test: /分集规划硬校验失败|候选断点分布|边界审查|分集卡没通过/i,
    hint: "分集卡没通过自动校验，系统已经把问题交回模型自动修正过几轮；可以再点一次重试，或换一个模型；原文没有被改动。",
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
 * 现场：用户看到「这一轮没跑完」以为整集白写了；实际上剧本层已全部通过，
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
 * batch_index / batch_total / completed_episodes（§2.2.2），据此区分；
 * 没有这些字段就按 script 流取文案。
 */
export function humanProgress(event: string, data: Record<string, unknown>): string {
  // 终态事件优先：它们的 data 可能仍带着上一阶段的 stage，不能被 stage 覆盖
  if (event === "job_failed") return "拆分集没成功，原文没有被改动"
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
      return planStream ? "正在让模型读这一批原著" : "正在把这一集的原文交给写作模型"
    case "validating":
      return planStream ? "正在核对每一集都对应到原文" : "正在检查剧本有没有漏掉的原文"
    case "model_request":
      return "模型正在思考"
    case "model_response":
      return "模型正在往下写"
    case "model_retry":
      // 解析失败自动重出：透传后端人话，让用户知道这一轮没断、只是在重出。
      return typeof data.message === "string" && data.message.trim() ? data.message.trim() : ""
    case "repairing":
      // 分集卡校验没过：错误已回喂模型，界面只播报「还在自动改」，不弹失败。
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
 * 逐集写剧本的纯工具：逐条原因、连写队列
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
function isAssetListState(value: unknown): value is StoryboardAssetStats["listState"] {
  return value === "ok" || value === "unreadable" || value === "missing"
}

/** 非负整数；缺失 / 负数 / 非数字都返回 null（由调用方决定「当没给」）。 */
function nonNegativeInt(value: unknown): number | null {
  const n = toInteger(value)
  return n === null || n < 0 ? null : n
}

/**
 * 后端 asset_stats 的安全收窄：关键字段缺一个就整体当没给（不显示、不补造）。
 * 与 issuesOf / warningsOf 同口径：只读报文，不推导、不改判定。
 */
export function assetStatsOf(data: Record<string, unknown>): StoryboardAssetStats | null {
  const raw = data.asset_stats
  if (!isRecord(raw)) return null
  const listState = raw.list_state
  if (!isAssetListState(listState)) return null
  const registryItems = nonNegativeInt(raw.registry_items)
  const parsedRows = nonNegativeInt(raw.parsed_rows)
  const skippedRows = nonNegativeInt(raw.skipped_rows)
  const matched = nonNegativeInt(raw.matched)
  const skipped = nonNegativeInt(raw.skipped)
  if (
    registryItems === null ||
    parsedRows === null ||
    skippedRows === null ||
    matched === null ||
    skipped === null
  ) {
    return null
  }
  const skippedNames: string[] = []
  if (Array.isArray(raw.skipped_names)) {
    for (const item of raw.skipped_names) {
      if (typeof item === "string" && item.trim()) skippedNames.push(item)
    }
  }
  return { listState, registryItems, parsedRows, skippedRows, matched, skipped, skippedNames }
}

/**
 * 失败卡上那一行只读说明：三种清单状态同一句式，括号里点明形态。
 * skipped > 0 时行尾补最多 3 个被跳过的名称（多了用省略号收尾）。
 */
export function storyboardAssetStatsText(stats: StoryboardAssetStats): string {
  const first = `清单解析 ${stats.parsedRows} 条`
  const stateText =
    stats.listState === "unreadable"
      ? `${first}（整份无法解析）`
      : stats.listState === "missing"
        ? `${first}（清单文件缺失）`
        : first
  const names = stats.skippedNames.slice(0, 3)
  const nameText =
    names.length > 0
      ? `（${names.join("、")}${stats.skipped > names.length ? "…" : ""}）`
      : ""
  return `${stateText} / 跳过 ${stats.skippedRows} 条 / 引用匹配 ${stats.matched} 条${nameText}`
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
 * 现场：失败集下面直接铺开「第 1 场第 18 个节拍的 source_refs 无法回指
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
  { test: /hook|集末钩子/, label: "集末钩子还差一点信息" },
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
 * 连写视角：按集号升序找下一个「还没写成」的集。
 *
 * - 已完成（done）与正在写（running）的集跳过：不重写、也不并发第二集；
 * - 未写的集按升序返回第一个；
 * - 全部写成 → null（没有待写集）。
 *
 * 「失败即停」不在这个函数里保证：调用方每写完一集检查该集是否失败，
 * 一旦失败立即停止整队——绝不绕过失败集去写后面的集。
 */
export function nextPendingEp(
  episodes: readonly FlowEpisodePreview[],
  status: Record<number, FlowEpisodeScriptStatus>,
): number | null {
  for (const episode of episodes) {
    const current = status[episode.ep]
    if (current === "done" || current === "running") continue
    return episode.ep
  }
  return null
}

/**
 * 重新生成视角：按集号升序找下一个「已写好剧本、还没重生成过」的集。
 *
 * - 只有剧本已写成（done）的集可以重新生成：还没写的集走首次生成，
 *   正在写的集不并发第二集；
 * - 写失败的集不进队列：失败集的去处是「重试这一集」（首次语义），
 *   重试成功后同样会作废旧下游——绝不把失败集混进重新生成队列；
 * - regenerated 是本轮队列已经重生成的集号（重生成成功的集 scriptStatus
 *   回到 done，不带这个集合就无法推进，会永远返回同一集）；
 * - 没有可重生成的集 → null。
 *
 * 「失败即停」不在这个函数里保证：调用方每重生成完一集检查是否失败，
 * 一旦失败立即停止整队——绝不绕过失败集去重生成后面的集。
 */
export function nextPendingRegenerate(
  episodes: readonly FlowEpisodePreview[],
  scriptStatus: Record<number, FlowEpisodeScriptStatus>,
  regenerated: ReadonlySet<number>,
): number | null {
  for (const episode of episodes) {
    if (regenerated.has(episode.ep)) continue
    if (scriptStatus[episode.ep] !== "done") continue
    return episode.ep
  }
  return null
}

/**
 * 分镜卡的状态：六档。判定顺序是「剧本 → 分镜自己的状态 → 资产清单」：
 * - blocked：剧本还没写成（未写 / 正在写 / 写失败）——等剧本；
 * - ready：剧本写好了（剧本即正稿），可以出分镜；
 * - running / done / failed：分镜自己的状态——一集已经出过分镜
 *   （哪怕清单锁定丢了）也不会回到 ready。
 *
 * 第 4 个参数 `assetLocked` **不传**表示这个调用点不启用资产门（扩展前行为）；
 * 传了对象（页面永远会传，初始为 `{}`）后，只有 `true` 才算锁定。
 *
 * 第 5 个参数 `backgroundRunning` 是「任务台账说这一集正在后台出分镜」的集号集合
 * （C-TASK-CENTER@1）：页面离开后再回来时旧流已断，唯一可信的进行中证据就是台账，
 * 因此这一档必须先于「剧本 / 清单」判定——任务在跑时这几项可能还没恢复。
 * 缺省 `{}` 时行为与扩展前完全一致；本地发起的 running 不会被写进这里，
 * 所以「正在出分镜」与「后台运行中」两个档不会互相顶替。
 */
export type StoryboardCardState =
  | "blocked"
  | "pending_assets"
  | "ready"
  | "running"
  | "background_running"
  | "done"
  | "failed"

export function storyboardCardState(
  ep: number,
  scriptStatus: Record<number, FlowEpisodeScriptStatus>,
  storyboardStatus: Record<number, FlowEpisodeScriptStatus>,
  /**
   * 每集资产清单锁定态。审核与资产锁定门禁已停用，保持参数签名兼容。
   */
  _assetLocked?: Record<number, boolean>,
  backgroundRunning: Record<number, true> = {},
): StoryboardCardState {
  if (backgroundRunning[ep] === true) return "background_running"
  if (scriptStatus[ep] !== "done") return "blocked"
  const status = storyboardStatus[ep]
  if (status === "running" || status === "done" || status === "failed") return status
  // 审核与资产锁定门禁已停用：写完剧本即可出分镜，无需强制锁定资产清单
  return "ready"
}

/* ------------------------------------------------------------------------ *
 * 任务台账 → 分镜卡与任务中心的展示口径（C-TASK-CENTER@1）
 *
 * 全部是不碰 IO 的纯函数：页面只管把返回值贴到界面上 / 交给 api。
 * 台账里 `meta.project` 记的是剧目目录名（basename），页面拿到的是绝对路径，
 * 所以统一按「目录名、忽略大小写、正反斜杠等价」比较，绝不比全路径。
 * ------------------------------------------------------------------------ */

/**
 * 「多久没有新输出」的判定阈值（秒）。
 *
 * 与后端看门狗同一口径：超时只标黄提示、不自动停（停止由用户或 20 分钟硬停决定）。
 * 这里只做展示判定，不参与任何请求构造。
 */
const TASK_STALL_SECONDS = 90

/** 剧目路径归一：只保留目录名并统一小写，用于台账与页面两侧的比较。 */
export function projectKeyOf(project: string): string {
  const raw = String(project ?? "").trim().replace(/\\/g, "/")
  if (!raw) return ""
  const parts = raw.split("/").filter(Boolean)
  const name = parts.length > 0 ? parts[parts.length - 1] : raw
  return name.trim().toLowerCase()
}

/** 台账任务的 meta 安全读取：形状不对一律当空对象，不猜字段。 */
function taskMetaOf(task: StudioTask): Record<string, unknown> {
  const meta: unknown = task.meta
  return isRecord(meta) ? meta : {}
}

/**
 * 这条任务是否属于某个剧目。
 *
 * 未指定剧目时恒为 true（「全部剧目」视图）；任务没有 meta.project 时一律算
 * 「不属于当前剧目」——宁可让用户切到「全部剧目」查看，也不把别人的任务混进来。
 */
export function taskBelongsToProject(task: StudioTask, project: string): boolean {
  const wanted = projectKeyOf(project)
  if (!wanted) return true
  const raw = taskMetaOf(task).project
  const actual = typeof raw === "string" ? projectKeyOf(raw) : ""
  return actual !== "" && actual === wanted
}

/** 任务台账里「正在后台出这一集分镜」的集号；不是这类任务时返回 null。 */
export function storyboardTaskEpOf(task: StudioTask): number | null {
  if (task.kind !== "llm") return null
  if (task.status !== "running") return null
  const meta = taskMetaOf(task)
  if (meta.stage !== "storyboard") return null
  return toIntegerPositive(meta.ep)
}

/**
 * 台账里该集最近一条出分镜任务（状态不限，含失败 / 已取消）。
 *
 * 后台恢复分镜卡必须先看任务终态：`has_storyboard === true` 可能只是上一轮
 * 旧分镜还在盘上，不能据此把失败任务洗白成 done（见 C-BACKGROUND-FAIL@1）。
 * 多条记录按 `finished_at ?? updated_at` 取最新；查不到返回 null
 * （任务已淘汰 / 台账清空——此时才按旧口径信任盘上状态）。
 */
export function latestStoryboardTaskOf(
  tasks: readonly StudioTask[],
  ep: number,
): StudioTask | null {
  let latest: StudioTask | null = null
  let latestAt = -1
  for (const task of tasks) {
    if (task.kind !== "llm") continue
    const meta = taskMetaOf(task)
    if (meta.stage !== "storyboard") continue
    if (toIntegerPositive(meta.ep) !== ep) continue
    const finishedAt = task.finished_at ?? task.updated_at
    const at = Number.isFinite(finishedAt) ? finishedAt : 0
    if (at > latestAt) {
      latest = task
      latestAt = at
    }
  }
  return latest
}

/** 任务台账里「正在后台出这一集分镜」的集号（升序去重）。 */
export function storyboardBackgroundEps(
  tasks: readonly StudioTask[],
  project?: string,
): number[] {
  const eps = new Set<number>()
  for (const task of tasks) {
    if (project && !taskBelongsToProject(task, project)) continue
    const ep = storyboardTaskEpOf(task)
    if (ep === null) continue
    eps.add(ep)
  }
  return [...eps].sort((a, b) => a - b)
}

/**
 * 任务最后一次有新输出的时间（秒）。
 *
 * 优先读后端看门狗刷新的 `last_activity`（顶层或 meta，向后兼容两种放置），
 * 没有时才退回任务自带的 `updated_at`。
 */
function taskLastActivityOf(task: StudioTask): number {
  // 顶层 last_activity 是后端后补字段（旧台账没有），按 unknown 安全读取
  const record = task as unknown as Record<string, unknown>
  const direct = record.last_activity
  if (typeof direct === "number" && Number.isFinite(direct) && direct > 0) return direct
  const meta = taskMetaOf(task)
  const nested = meta.last_activity
  if (typeof nested === "number" && Number.isFinite(nested) && nested > 0) return nested
  return typeof task.updated_at === "number" && Number.isFinite(task.updated_at)
    ? task.updated_at
    : 0
}

export interface TaskStallInfo {
  /** 是否已超过 TASK_STALL_SECONDS 没有新输出 */
  stalled: boolean
  /** 已经多少分钟没有新输出（未超阈值时为 0） */
  minutes: number
  /** 展示文案；未超阈值时为空串 */
  note: string
}

export interface TaskStallOptions {
  /**
   * 该任务最近一次流式事件到达时间（秒，来自 streamActivity 台账）。
   * 模型在吐字时台账 updated_at 可能纹丝不动（心跳盲区），流内事件才是实时的活性；
   * 0 / undefined 表示没有流内活性可参考，判定退回台账时间戳。
   */
  lastStreamEventAt?: number
}

/**
 * 运行中任务「多久没新输出」的展示判定。
 *
 * 只有 running 才可能标黄：已结束的任务不再有新输出是正常状态，不能提示成异常。
 * 时间戳缺失（0）时按「刚有输出」处理，绝不凭空报警。
 * 活性 = max(台账时间戳, 流内最近事件时间)：事件在滚就绝不标黄。
 */
export function taskStallInfoOf(task: StudioTask, nowSeconds: number, options?: TaskStallOptions): TaskStallInfo {
  if (task.status !== "running") return { stalled: false, minutes: 0, note: "" }
  let last = taskLastActivityOf(task)
  const streamed = options?.lastStreamEventAt
  if (typeof streamed === "number" && Number.isFinite(streamed) && streamed > last) last = streamed
  if (last <= 0) return { stalled: false, minutes: 0, note: "" }
  const idle = Math.max(0, nowSeconds - last)
  if (idle <= TASK_STALL_SECONDS) return { stalled: false, minutes: 0, note: "" }
  const minutes = Math.max(1, Math.floor(idle / 60))
  return { stalled: true, minutes, note: `已 ${minutes} 分钟无新进展` }
}

export interface TaskStopRequest {
  requestId: string
  project: string
}

/**
 * 「停止」按钮的请求构造：只有大模型任务能从这里停。
 *
 * 生图 / 视频 / 配音任务不在 `/llm/cancel` 的管辖范围内，调用点据此不渲染停止按钮，
 * 改为提示「到对应页面停止」。缺 request_id 或 project 时不构造，避免发空请求。
 */
export function taskStopRequestOf(task: StudioTask): TaskStopRequest | null {
  if (task.kind !== "llm") return null
  if (task.status !== "running") return null
  const meta = taskMetaOf(task)
  const requestId = typeof meta.request_id === "string" ? meta.request_id.trim() : ""
  const project = typeof meta.project === "string" ? meta.project.trim() : ""
  if (!requestId || !project) return null
  return { requestId, project }
}

export interface TaskViewTarget {
  /** 台账里的剧目名；页面用它判断是否与当前剧目一致 */
  project: string
  ep: number
  /** 任务阶段（meta.stage）；缺失时为空串，页面只按集定位 */
  stage: string
}

/**
 * 「查看」跳转目标：已结束（成功 / 失败）且带集号的任务才能定位到对应集。
 *
 * 还在跑的任务不给查看——它要的是「停止」；没有集号的任务无法定位，返回 null。
 */
export function taskViewTargetOf(task: StudioTask): TaskViewTarget | null {
  if (task.status !== "done" && task.status !== "error") return null
  const meta = taskMetaOf(task)
  const project = typeof meta.project === "string" ? meta.project.trim() : ""
  const ep = toIntegerPositive(meta.ep)
  if (!project || ep === null) return null
  return {
    project,
    ep,
    stage: typeof meta.stage === "string" ? meta.stage.trim() : "",
  }
}

/**
 * 「待整理资产」的集数：只数分镜卡停在 pending_assets 档的集。
 * 供页面（`canStoryboard` 的前置条件）与步骤条计数使用；已出分镜的集不算。
 */
export function assetsPendingCount(
  episodes: readonly FlowEpisodePreview[],
  scriptStatus: Record<number, FlowEpisodeScriptStatus>,
  storyboardStatus: Record<number, FlowEpisodeScriptStatus>,
  /**
   * 不传时沿用扩展前行为（不做资产门）；传对象后只有 true 算锁定。
   * 页面传 `{}`（清单还没拉回来）时会计入「待整理资产」，与单集执行口径一致。
   */
  assetLocked?: Record<number, boolean>,
): number {
  let count = 0
  for (const episode of episodes) {
    const card = storyboardCardState(
      episode.ep,
      scriptStatus,
      storyboardStatus,
      assetLocked,
    )
    if (card === "pending_assets") count += 1
  }
  return count
}

/* ------------------------------------------------------------------------ *
 * 资产清单的展示与请求构造（C-ASSET-UI@1）
 *
 * 全部是不碰 IO 的纯函数：组件只负责把返回值贴到界面上 / 交给 api。
 * 口径边界：`state` / `inherit_from_ep` / `has_image` 是后端派生字段，
 * 前端只读展示；更新请求绝不回传，避免两处各算一份。
 * ------------------------------------------------------------------------ */

/**
 * 资产面板忙态行里的停止入口。
 *
 * 资产提取不占整链的 running（页面底部的主停止按钮不渲染），所以停止必须
 * 落在面板自己这一行：提取中显示「停止」且可点，正在发送取消信号时显示
 * 「正在停…」并禁用，避免连点。不在提取中时不显示任何停止入口。
 */
export function assetPanelStopAction(
  extracting: boolean,
  stopping: boolean,
): { label: "正在停…" | "停止"; disabled: boolean } | null {
  if (!extracting) return null
  return stopping ? { label: "正在停…", disabled: true } : { label: "停止", disabled: false }
}

/**
 * 待提取的集：剧本已写成 + 清单未锁定，集号升序。
 * 剧本即正稿：写完剧本即可提取资产。
 */
export function pendingExtractEps(
  episodes: readonly FlowEpisodePreview[],
  scriptStatus: Record<number, FlowEpisodeScriptStatus>,

  assetLocked: Record<number, boolean>,
): number[] {
  const result: number[] = []
  for (const episode of episodes) {
    if (scriptStatus[episode.ep] !== "done") continue
    if (assetLocked[episode.ep] === true) continue
    result.push(episode.ep)
  }
  return result.sort((a, b) => a - b)
}

/** 多集提取按钮旁的成本说明：N=0 时说明没有可提取的集 */
export function assetExtractManyCostNote(count: number): string {
  if (count <= 0) return "所有已有正式剧本的集都已锁定清单，没有可提取的集"
  return `将提取 ${count} 集（每集 1~3 次模型调用，视资产条数）`
}

/**
 * 多集提取结束后的汇总文案（页面 notice 的唯一来源）。
 *
 * - 无失败、无停止：成功 / 降级 / 失败计数 + 提示词条数；
 * - 有失败：末尾追加「（第 X 集：<后端 error 原文>）」，多条用「；」连接；
 * - 有停止：前缀「已在第 X 集停止：」，并补「未开始 N 集」。
 *
 * `episodes` 是可选明细：只传 summary 时仍然给出「失败 K 集」，不点名、不猜原因；
 * 传了明细才逐条点名，且原因原样使用后端 error，不做改写。
 */
export function assetExtractSummaryText(
  summary: AssetExtractSummary,
  episodes: readonly AssetExtractEpisodeResult[] = [],
): string {
  const failed = episodes.filter((episode) => episode.ok !== true)
  const stoppedAtEp = typeof summary.stopped_at_ep === "number" ? summary.stopped_at_ep : null
  const stopped = stoppedAtEp !== null ? `已在第 ${stoppedAtEp} 集停止：` : ""
  const skipped = stoppedAtEp !== null ? `；未开始 ${summary.skipped} 集` : ""
  const details =
    failed.length > 0
      ? `（${failed
          .map((episode) => {
            const reason =
              typeof episode.error === "string" && episode.error.trim()
                ? episode.error
                : "提取资产清单失败"
            return `第 ${episode.ep} 集：${reason}`
          })
          .join("；")}）`
      : ""
  return (
    `${stopped}清单：成功 ${summary.succeeded} 集 / 降级 ${summary.degraded} 集 / ` +
    `失败 ${summary.failed} 集；提示词：成功 ${summary.prompts.succeeded} 条 / ` +
    `未生成 ${summary.prompts.failed} 条${skipped}${details}`
  )
}

/**
 * 资产类型 → 用户可见中文。图号前缀与类型由后端保证一致，前端只做展示。
 *
 * 四类：character 人物 / group 群像 / scene 场景 / prop 道具。
 * `group`（GRP- 群像卡）必须显式列出——它是人物类资产，但标签要能区分出「群像」，
 * 不能落进兜底分支被显示成道具。兜底分支只用于兼容历史清单里的空 kind。
 */
export function assetKindLabel(
  kind: AssetListItem["kind"],
): "人物" | "群像" | "场景" | "道具" {
  switch (kind) {
    case "character":
      return "人物"
    case "group":
      return "群像"
    case "scene":
      return "场景"
    default:
      return "道具"
  }
}

/** 状态徽标文案与色调的唯一映射点（组件不得自行拼状态文案） */
export function assetStateBadge(
  item: Pick<AssetListItem, "state" | "inherit_from_ep">,
): { label: string; tone: "muted" | "success" | "info" } {
  switch (item.state) {
    case "ready":
      return { label: "已出图", tone: "success" }
    case "inherited":
      return {
        label:
          item.inherit_from_ep === null ? "沿用之前的图" : `沿用第 ${item.inherit_from_ep} 集`,
        tone: "info",
      }
    default:
      return { label: "待出图", tone: "muted" }
  }
}

/** 资产提示词就绪状态徽标（提示词已就绪 / 待填提示词） */
export function assetPromptBadge(
  item: { has_prompt?: boolean; master_prompt?: string },
): { label: string; tone: "success" | "muted" } {
  const ready = Boolean(
    item.has_prompt ||
      (typeof item.master_prompt === "string" && item.master_prompt.trim().length > 0),
  )
  return ready ? { label: "提示词已就绪", tone: "success" } : { label: "待填提示词", tone: "muted" }
}

/**
 * 一条清单 → 更新请求里的一条。
 * 只保留后端允许编辑的字段，派生的 `state` / `inherit_from_ep` / `has_image` 一律丢弃；
 * 数组拷一份，避免组件后续就地修改把内存态一起改掉。
 */
export function assetUpdateItemOf(item: AssetListItem): AssetUpdateItem {
  return {
    code: item.code,
    kind: item.kind,
    name: item.name,
    aliases: [...item.aliases],
    purpose: item.purpose,
    description: item.description,
    first_ep: item.first_ep,
    episodes: [...item.episodes],
    source: item.source,
  }
}

/** 整张清单 → 更新请求体（后端只信任这一份完整数组） */
export function assetUpdatePayloadOf(items: readonly AssetListItem[]): AssetUpdateItem[] {
  return items.map(assetUpdateItemOf)
}


/** 出图预览请求体：动作、项目、图号、母图视角逐字固定 */
export function assetImagePreviewBodyOf(
  project: string,
  code: string,
): Record<string, string> {
  return { action: "asset-image", project, code, view: "master", drama: project }
}

/**
 * 出图执行请求体：必须带确认令牌。
 * 没拿到令牌（用户还没确认 / 报价被阻断）时返回 null —— 调用方据此**不发请求**，
 * 这是「未确认绝不生成」在类型层的兜底。
 */
export function assetImageGenerateBodyOf(
  project: string,
  code: string,
  confirmToken: string | undefined,
): { project: string; code: string; view: "master"; confirm_token: string } | null {
  const token = typeof confirmToken === "string" ? confirmToken.trim() : ""
  if (!token) return null
  return { project, code, view: "master", confirm_token: token }
}

/**
 * 批量出图预览请求体：多条 items 一次报价，服务端给每条各签一张确认令牌。
 * 逐条的生成请求体仍走 assetImageGenerateBodyOf（各带各的令牌）。
 */
export function assetImageBatchPreviewBodyOf(
  project: string,
  codes: readonly string[],
): Record<string, unknown> | null {
  const items = codes
    .map((code) => code.trim())
    .filter((code) => code !== "")
    .map((code) => ({ code, view: "master" }))
  if (items.length === 0) return null
  return { action: "asset-image", project, drama: project, items }
}

/**
 * 镜头摘要 → 分镜完成卡的摘要：镜数 + 总时长（秒）。
 *
 * 时长从镜头预览第一行末尾的「· 4s」里取（后端镜头预览的口径），
 * 一镜取不到就跳过这一镜；全部取不到时总时长为 null（不编造）。
 */
export function storyboardSummaryOf(
  shots: readonly string[],
): { count: number; seconds: number | null } {
  let seconds = 0
  let seen = false
  for (const shot of shots) {
    const firstLine = (shot.split("\n", 1)[0] ?? "").trim()
    const matched = /(?:^|·)\s*([0-9]+(?:\.[0-9]+)?)\s*s\s*$/.exec(firstLine)
    if (!matched) continue
    const value = Number.parseFloat(matched[1])
    if (!Number.isFinite(value) || value <= 0) continue
    seconds += value
    seen = true
  }
  return { count: shots.length, seconds: seen ? seconds : null }
}

/* ------------------------------------------------------------------------ *
 * 拆集请求的纯工具
 *
 * 集数只走智能推荐（模型按剧情自然断点决定）：请求不再携带任何集数字段。
 * 「每集装不装得下」靠估算时长与目标时长的偏差提醒，与集数无关。
 * ------------------------------------------------------------------------ */

/** 拆集请求的追加参数：恒为空对象（不再有用户设定集数这条路） */
export type SplitPlanRequest = Record<string, never>

/**
 * 拆集请求追加参数：永远返回空对象。
 * 后端按剧情自然断点自动拆分，不接收、也不使用任何集数字段。
 */
export function splitPlanPayload(): SplitPlanRequest {
  return {}
}

/**
 * 「重新做」确认后发起整链的参数：确认即发起，链模式恒为 replan，
 * 载荷恒为空（拆集方式只剩智能推荐）。两个旧入口合并之后，
 * 「拆完要不要连写」也不再是可选项（拆完必然逐集写完全部）。
 */
export interface ReplanRequest {
  /** 「重新做」固定重拆，拆完无条件连写全部；不再有「是否连写」的开关 */
  chainMode: "replan"
  splitPayload: SplitPlanRequest
}

export function replanRequest(): ReplanRequest {
  return { chainMode: "replan", splitPayload: {} }
}

/* ------------------------------------------------------------------------ *
 * 分集规划模式（C-FE-MODE@1）
 *
 * 产品统一为忠实转写：前端不再提供改编模式切换，分集规划请求固定带
 * mode: "faithful" 随 POST /episode-plan/jobs 发送；后端对缺省与未知值
 * 回退 adapted（studio_server:15392）的语义保持不变，但前端始终显式
 * 发送 mode，不依赖后端默认。
 * ------------------------------------------------------------------------ */

/** 分集规划改编模式：faithful=忠实转写（只转形态不改写）/ adapted=戏剧改编 */
export type PlanMode = "faithful" | "adapted"

/** 产品统一忠实转写：默认与唯一发送口径 */
export const DEFAULT_PLAN_MODE: PlanMode = "faithful"

/** 未知/缺省一律回退 DEFAULT_PLAN_MODE（faithful）；归一化逻辑与函数签名不变 */
export function planModeOf(value: unknown): PlanMode {
  return value === "faithful" || value === "adapted" ? value : DEFAULT_PLAN_MODE
}

/** 规划请求体的 mode 片段：调用方展开进 createEpisodePlanJob 载荷 */
export function planModePayload(mode: PlanMode): { mode: PlanMode } {
  return { mode: planModeOf(mode) }
}

/**
 * 「停止」按钮的收尾动作（R5：按当前阶段停止）。
 *
 * 「停止」是用户最顺手的动作。写剧本是按集提交的：中断当前集不会让流程更快停下，
 * 只会丢掉这一集的进度，所以写剧本阶段只做温和停止（置停止标志，当前集写完即停，
 * 已写成的集保留）；分集是单个长任务，取消服务端 job 才有意义。
 * 因此按阶段分流，而不是给两个入口两套语义。
 */
export type StopAction = "cancel_job" | "gentle_batch_stop" | "cancel_llm" | "drop_local"

export function stopActionOf(step: FlowStep | null): StopAction {
  if (step === "plan_episodes") return "cancel_job"
  if (step === "write_script") return "gentle_batch_stop"
  if (step === "storyboard" || step === "asset_list") return "cancel_llm"
  return "drop_local"
}

/* ------------------------------------------------------------------------ *
 * 温和停止的兜底：连续无输出 → 升级为立即中断
 *
 * 温和停止的原意是「本集写完就停，不丢掉已收到的内容」。但模型侧可能一个字节
 * 都不吐（长连接 ESTABLISHED、CPU 空转、updated_at 不刷新），此时当前集永远
 * 写不完，温和停止就永远不生效，用户只能等后端总超时——表现为「点了停止没反应」。
 *
 * 兜底口径：只在前端已请求温和停止、且当前集仍在进行时才计时；计时的起点是
 * 「最后一段模型输出到达的时间」，不是「点击停止的时间」。连续超过 90 秒没有
 * 新的输出即判定卡死，允许页面升级为 abort。
 * ------------------------------------------------------------------------ */

/** 无新流式输出多久判定为卡死：与后端 LLM_IDLE_WARN_SECONDS 同一口径（90 秒） */
export const GENTLE_STOP_IDLE_MS = 90_000

/** 兜底检查间隔：5 秒看一次足够，不必每帧轮询 */
export const GENTLE_STOP_CHECK_INTERVAL_MS = 5_000

export interface GentleStopEscalationInput {
  /** 用户已点「停止」，当前只置了温和停止标志、还没中断请求 */
  gentleStopRequested: boolean
  /** 当前这一集的写剧本请求仍在进行（真的在等模型） */
  streaming: boolean
  /** 最后一段模型流式输出到达的时间戳（毫秒）；请求发出那一刻也作为起点 */
  lastStreamAt: number
  /** 判定时刻（毫秒）；由调用方注入，便于测试固定边界 */
  now: number
  /** 无新输出多久算卡死；缺省为 GENTLE_STOP_IDLE_MS */
  idleMs?: number
}

/**
 * 温和停止是否该升级为立即中断。
 *
 * 三个条件缺一不可：
 * - 已请求温和停止：没点停止就绝不主动中断任何请求；
 * - 当前集仍在进行：已经写完 / 提前失败时没有可中断的对象；
 * - 距最后一段输出已超过阈值（含等于）：边界 90.0s 判 true，89.9s 判 false。
 *
 * lastStreamAt 非正数视为「还没有起点」：不升级——宁可继续等，也不能在没收到
 * 任何数据前把请求误杀（起点由页面的请求发出时刻负责写入）。
 */
export function shouldEscalateGentleStop(input: GentleStopEscalationInput): boolean {
  if (!input.gentleStopRequested) return false
  if (!input.streaming) return false
  if (!Number.isFinite(input.lastStreamAt) || input.lastStreamAt <= 0) return false
  const idleMs = input.idleMs ?? GENTLE_STOP_IDLE_MS
  return input.now - input.lastStreamAt >= idleMs
}

/**
 * 「重新做」拆集完成后自动连写的启动前置：
 * 返回 null 表示可以直接开写；否则返回一句人话，如实说明为什么开不了
 * （互斥冲突 / 计划里没有集）——调用方必须把这句话发给用户，绝不静默放弃。
 * 连写队列只此一条（复用连写全部），不满足前置就不开队，不另起队列。
 */
export function autoWriteBlockReasonOf(input: {
  llmActive: boolean
  episodeCount: number
}): string | null {
  if (input.episodeCount <= 0) return "分集里没有第 1 集，请重新拆"
  if (input.llmActive) {
    return "还有别的任务在跑，等它停下来再连写"
  }
  return null
}

/**
 * 分集收尾的一句话（C-FLOW-STAGE@1）。
 *
 * 分集与写剧本是两次独立动作：分集跑完流程就停在这里，文案必须把
 * 「下一步是写剧本」说出来，否则用户会以为流程卡住。一集都没拆出来
 * 属于无法继续的状态，单独给一句可执行的提示（负数按 0 处理）。
 */
export function splitFinishedMessageOf(episodeCount: number): string {
  if (episodeCount > 0) return `分集已完成，共 ${episodeCount} 集。下一步：写剧本。`
  return "分集没有产出任何一集，请检查原著后重新拆集。"
}

/**
 * 写剧本入口的禁用原因（C-FLOW-STAGE@1）：null 表示可以发起。
 * 有分集但已失效时同样不许写：后端会 409，前端先把原因说清楚。
 */
export function writeEntryBlockedReasonOf(input: {
  hasPlan: boolean
  stale: boolean
}): string | null {
  if (!input.hasPlan) return "还没有可用分集，先拆分集。"
  if (input.stale) return "分集已失效，先重新分集。"
  return null
}

/** 密度偏差结论：dense = 内容偏密（估算明显超过目标）；sparse = 内容偏疏 */
export type DensityHint = "dense" | "sparse"

/**
 * 每集「估时 vs 目标」的偏差提示：
 * - 估算超过目标的 1.3 倍 → 内容偏密（这一集装不下，建议多拆几集）；
 * - 估算不足目标的 0.7 倍 → 内容偏疏；
 * - 两个时长任一缺失、非正数，或偏差在阈值内 → null（不提示）。
 */
export function densityHintOf(
  estimated: unknown,
  target: unknown,
): DensityHint | null {
  const est = toPositiveNumber(estimated)
  const tgt = toPositiveNumber(target)
  if (est === null || tgt === null) return null
  if (est > tgt * 1.3) return "dense"
  if (est < tgt * 0.7) return "sparse"
  return null
}

/** 写剧本请求的完整参数（/api/drama/initialize/stream 的 body） */
export interface ScriptInitPayload {
  name: string
  novel_text: string
  novel_is_explicit: boolean
  /** 画风可选：没选画风就整组不传，后端按「无画风」处理（提示词省略画风两行） */
  style_base?: string
  style_group?: string
  seam_strategy: string
  ep: number
  dramaPath: string
  novel_mode: "auto"
  plan_id: string
  plan_revision: number
  /** 这一集的目标时长；只在后端给过 target_seconds 时带上，缺省由后端回退全局默认 */
  target_duration?: number

}

/** scriptInitPayloadOf 的输入：页面层把现成的值收拢进来，组装规则集中在纯函数里 */
export interface ScriptInitPayloadInput {
  dramaName: string
  dramaPath: string
  /** 空串表示没选画风：请求里不带画风字段 */
  styleBase: string
  styleGroup: string
  seam: string
  episode: FlowEpisodePreview
  plan: FlowPlanSummary

}

/**
 * 组装「写一集剧本」的请求参数。
 * - 原文由后端从项目里读：novel_text 恒为空串、novel_is_explicit 恒为 false；
 * - 画风整组可选：没选画风就一条都不传（写剧本不拦画风）；
 * - target_duration 取这一集的目标时长（targetSeconds）；后端没给就不带字段
 *   （绝不补造 0 或默认值，由后端回退全局默认）。
 */
export function scriptInitPayloadOf(input: ScriptInitPayloadInput): ScriptInitPayload {
  const payload: ScriptInitPayload = {
    name: input.dramaName,
    novel_text: "",
    novel_is_explicit: false,
    seam_strategy: input.seam,
    ep: input.episode.ep,
    dramaPath: input.dramaPath,
    novel_mode: "auto",
    plan_id: input.plan.planId,
    plan_revision: input.plan.revision,
  }
  const styleBase = input.styleBase.trim()
  const styleGroup = input.styleGroup.trim()
  if (styleBase !== "" && styleGroup !== "") {
    payload.style_base = styleBase
    payload.style_group = styleGroup
  }
  const targetSeconds = toPositiveNumber(input.episode.targetSeconds)
  if (targetSeconds !== null) payload.target_duration = targetSeconds

  return payload
}

/* ------------------------------------------------------------------------ *
 * 挂载恢复的纯工具（分镜部分）
 * ------------------------------------------------------------------------ */

/**
 * hub-data 的 episode_matrix → 已出过分镜的集号列表。
 *
 * has_storyboard 是后端后补的字段：没给（undefined）或不是 true 时按
 * 「还没有分镜」处理，不报错也不补造；集号不合法的项跳过。
 */
export function storyboardRestoredEpsOf(matrix: readonly unknown[]): number[] {
  const eps: number[] = []
  for (const raw of matrix) {
    if (!isRecord(raw)) continue
    if (raw.has_storyboard !== true) continue
    const ep = toIntegerPositive(raw.ep)
    if (ep === null) continue
    eps.push(ep)
  }
  return eps
}

/* ------------------------------------------------------------------------ *
 * 挂载恢复的纯工具：页面打开即找回已拆好的分集与每集状态
 *
 * 恢复只补空白、不覆盖内存态（reducer 保证）；这里只做不碰 IO 的解析与判定。
 * ------------------------------------------------------------------------ */

/**
 * hub-data 的 episode_matrix → 挂载恢复列表。
 * - 已写成（has_script_draft）优先：即使同一集还留着旧失败稿，也按写成恢复；
 * - 失败稿（has_failed_draft）在没有写成稿时按失败恢复，带上逐条原因
 *   （后端最多给 3 条，这里再收窄一次，防后端口径变化）；
 * - 两者都没有的集跳过（等于还没写）；集号不合法的项跳过；绝不补造字段。
 */
export function episodeRestoreItemsOf(matrix: readonly unknown[]): FlowEpisodeRestoreItem[] {
  const items: FlowEpisodeRestoreItem[] = []
  for (const raw of matrix) {
    if (!isRecord(raw)) continue
    const ep = toIntegerPositive(raw.ep)
    if (ep === null) continue
    if (
      raw.has_script_draft === true ||
      raw.has_script === true ||
      raw.stage === "written" ||
      raw.stage === "scaffolded" ||
      raw.stage === "compiled" ||
      raw.stage === "rendered" ||
      raw.stage === "delivered"
    ) {
      const item: FlowEpisodeRestoreItem = { ep, status: "done" }

      items.push(item)
      continue
    }
    if (raw.has_failed_draft !== true) continue
    const item: FlowEpisodeRestoreItem = { ep, status: "failed" }
    if (Array.isArray(raw.failed_issues)) {
      const issues: string[] = []
      for (const issue of raw.failed_issues) {
        if (typeof issue === "string" && issue.trim()) issues.push(issue)
      }
      if (issues.length > 0) item.issues = issues.slice(0, 3)
    }
    items.push(item)
  }
  return items
}

/**
 * 挂载恢复的时机判定：只在「还没开始跑」时应用。
 * - phase 不是 idle（已经在读原著 / 拆分集 / 写剧本，或失败 / 停止过）→ 不应用；
 * - 发起恢复之后用户点了开始（运行代数变了）→ 不应用，晚到的响应直接丢弃，
 *   绝不打断进行中的流程。
 */
export function shouldApplyRestore(
  phase: FlowPhase,
  startedEpoch: number,
  currentEpoch: number,
): boolean {
  return phase === "idle" && currentEpoch === startedEpoch
}
/* ------------------------------------------------------------------------ *
 * 画风锁定的纯工具：锁定信息收窄、点卡决策
 *
 * 画风一旦生成过就锁定（后端 03-画风锁.md）：之后的每一集都按锁走，
 * 换画风只能在画风卡上点别的卡并确认。这里只做不碰 IO 的判断；
 * 弹窗与请求参数（style_override）由页面层落地。
 * ------------------------------------------------------------------------ */

/** hub-data 的 style_lock 只读字段形状（types 里同名接口的只读视角） */
export interface StyleLockLike {
  base: string
  card: string
  group: string
  label: string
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

/** 点了一张画风卡之后该做什么：锁定态的唯一决策口 */
export type StyleSwitchDecision =
  | { kind: "ignored" } // 无动作：点的就是当前锁定卡，且现在也选着它
  | { kind: "revert" } // 撤销更换：点锁定卡回到锁定卡（更换还没生成过时）
  | { kind: "direct" } // 没有锁：像以前一样直接换选
  | { kind: "confirm"; code: string } // 有锁换别的卡：先弹窗确认，确认后才算换

/**
 * 锁定态点卡决策：
 * - 有锁时点锁定卡：当前选的就是它 → 无动作；当前选的是别的（更换过但还没
 *   写过新的一集）→ 回到锁定卡，等于撤销更换；
 * - 有锁时点其它卡 → 需要确认（确认后页面带「更换画风」的标志去写下一集）；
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

/** 镜头衔接策略：出片设置里的三项 */
export type SeamStrategy = "末帧回流" | "硬切" | "叠化"

export const SEAM_OPTIONS: { value: SeamStrategy; label: string; hint: string }[] = [
  {
    value: "末帧回流",
    label: "上一镜接着往下画（默认）",
    hint: "上一镜的最后一帧接着往下画，看起来最顺。",
  },
  {
    value: "硬切",
    label: "直接跳过去，节奏更干脆",
    hint: "镜头直接跳过去，节奏更干脆。",
  },
  {
    value: "叠化",
    label: "两个镜头慢慢融在一起",
    hint: "两个镜头慢慢融在一起，过渡更柔和。",
  },
]
