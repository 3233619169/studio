/**
 * novelFlow · types（由 .tmp/exec/a2/split-novel-flow.mjs 从 novelFlow.ts 机械拆分）。
 * 依赖方向：仅外部类型；本文件不被入口 barrel 二次加工。
 */

import type { PromptStatus, VideoModelChapterNotices } from "@/api/streaming"
import type { MediaRole } from "@/api/actions"

export type FlowSkillId = "planner" | "writer" | "assets" | "storyboard"

export interface FlowSkill {
  id: FlowSkillId
  /** 界面展示名，逐字固定 */
  name: "drama-planner" | "drama-writer" | "drama-assets" | "drama-storyboard"
  /** 界面展示动作，逐字固定 */
  action: "读原著" | "章节规划" | "写剧本" | "资产清单" | "出分镜"
}

export type FlowPhase =
  | "idle" // 未开始
  | "running" // 有环节在跑
  | "awaiting_confirm" // 整条链跑完，等用户确认（唯一确认态）
  | "failed" // 某一环节失败，等用户点重试
  | "cancelled" // 用户主动停止

/** 五步：读原著 → 按章生成 → 写剧本 → 资产清单 → 出分镜 */

export type FlowStep =
  | "read_source"
  | "plan_chapters"
  | "write_script"
  | "asset_list"
  | "storyboard"

export interface FlowChapterPreview {
  chapter: number // 章号，>=1（编号恒等式：章号 = chapter_plan.chapters 条目）
  title: string // 可为空串，禁止前端造标题
  /** 本章剧情摘要（后端 ChapterPlanItem.summary）；后端没给就保持空串，不编造 */
  summary: string
  /** 本章末尾钩子（后端 ChapterPlanItem.hook）；后端没给就保持空串，不编造 */
  hook: string
  /** 本章原料字数（后端 chars）：直取后端；缺失/非数/负数 → null，不推算、不编造 */
  chars?: number | null
}

export interface FlowMessage {
  seq: number // 从 1 递增，同一次页面会话内唯一且单调
  skill: FlowSkill
  /** 面向用户的一句中文，禁止技术词（见 humanProgress） */
  text: string
  /** 只有 kind==="episode" 时非空 */
  episode?: FlowChapterPreview
  /**
   * 场景卡标记（kind==="text" 且由 preview 事件落成）：场景卡是独立的展示块，
   * 同技能的正文流不得拼进场景卡——appendScriptText 靠它把正文流在场景卡处切开。
   */
  scene?: boolean
  /**
   * 多章资产提取时，这条消息属于哪一章；单章消息与其它技能的消息不带。
   * 过程区据此显示「第 X 章」徽标，并保证不同章的思考 / 正文各自合并、互不拼接。
   */
  chapter?: number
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

/**
 * 一轮请求的三种收尾：正常完成 / 降级完成 / 真失败。
 * 判定只看后端给的两个字段：`ok === false` 且 `degraded === true` 才算降级。
 */

export type RequestOutcome = "done" | "degraded" | "failed"

export interface FlowPlanSummary {
  planId: string
  revision: number
  chapterCount: number
  chapters: FlowChapterPreview[]
}

/**
 * 每一章「写剧本」这件事的状态：
 * running（正在写）→ done（写成）/ failed（没写成，可重试）。
 * 只记录本轮会话里真正发起过的章；没记录 = 还没写。
 */

export type FlowChapterScriptStatus = "running" | "done" | "failed"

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
  episodes: FlowChapterPreview[]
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
  /** 每章写剧本状态，key 为章号；reducer 只做纯记录，时序由页面层编排 */
  scriptStatus: Record<number, FlowChapterScriptStatus>
  /** 每章没写成时的逐条原因（后端最多给 20 条，这里原样保存） */
  scriptIssues: Record<number, string[]>
  /**

   * 每章资产清单是否已锁定，key 为章号（分镜准入的内存口径）。
   * 来源：挂载恢复（hub 的 asset_locked）与清单接口的 locked 字段。
   * 没有记录视为「还没确认」，页面会按章拉一次清单把 false 显式落账；
   * 分镜卡只在明确为 false 时显示「待整理资产」（旧调用点行为不变）。
   */
  assetLocked: Record<number, boolean>
  /** 每章出分镜状态，key 为章号；口径与 scriptStatus 相同（running / done / failed） */
  storyboardStatus: Record<number, FlowChapterScriptStatus>
  /** 每章没出成时的逐条原因（后端最多给 20 条，这里原样保存） */
  storyboardIssues: Record<number, string[]>
  /**
   * 每章「不拦截的系统说明」，key 为章号；与 storyboardIssues（真错误）严格分离。
   * 来源只有后端的 warnings 字段：成功与失败都可能带，从不参与成败判定。
   */
  storyboardWarnings: Record<number, string[]>
  /**
   * 每章最近一次出分镜失败时后端带回的资产清单计数，key 为章号。
   * 只用于失败卡的一行只读说明；不参与成败判定，成功或后端没带时不落账。
   */
  storyboardAssetStats: Record<number, StoryboardAssetStats>
  /**
   * 每章「按当前出片模型重判」的段长条目（warnings + errors），key 为章号。
   * 与 storyboardWarnings 是两个独立状态：后者是出分镜那一次的结果，
   * 这里是切换模型后免费重判的结果；切换成功时整份替换，绝不与旧模型并存。
   */
  segmentNotices: Record<number, VideoModelChapterNotices>
  /** 每章已经收到的镜头摘要（分镜过程的预览文本，按到达顺序累计） */
  storyboardShots: Record<number, string[]>
  /**
   * 每章视频提示词三态，key 为章号；缺省按 missing 展示（读取侧 status ?? "missing"）。
   * 来源：挂载恢复 / 预检 / 编译 / 出分镜结果；分镜失败或被重置时不清除。
   */
  promptStatus: Record<number, PromptStatus>
}

/**
 * 挂载恢复的一章：后端已落盘的每章状态。
 * - done：这一章的剧本已经写成（正稿在盘）；
 * - failed：这一章留有失败稿，可带最多 3 条逐条原因。
 */

export interface FlowChapterRestoreItem {
  chapter: number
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
  /* 每章状态：页面层在发起 / 收尾一章时分发，reducer 只改 scriptStatus / scriptIssues */
  | { type: "episode_started"; chapter: number }
  | { type: "episode_done"; chapter: number }
  | { type: "episode_failed"; chapter: number; issues?: string[] }
  | { type: "episode_reset"; chapter: number }
  /**
   * 落盘复核兜底：请求没收到完成信号（断线 / 超时 / 被掐），但这一章的正稿
   * 已经在后端盘上。章状态由页面先按 episode_done / episode_regenerated 落账；
   * 这个动作只负责把「请求失败」的状态条与错误文案收回、追加一句提示，
   * 并把整链从 failed 拉回可继续的运行态（调用方随后照常收尾）。
   */
  | { type: "draft_persisted"; text: string }
  /**
   * 重新生成成功：这一章的剧本被新稿覆盖（后端已同步作废该章旧分镜产物），
   * 内存里把旧分镜状态一并清掉——不手写特判，全部由既有状态机推导。
   */
  | { type: "episode_regenerated"; chapter: number }
  /**
   * 资产清单锁定状态变化：页面已先调清单接口成功，这里只落账。
   * 同值重复下发必须保持原引用（幂等），非法章号一律忽略。
   */
  | { type: "asset_lock_changed"; chapter: number; locked: boolean }
  /** 每章状态恢复：后端已落盘的每章状态（只补空白，不覆盖进行中 / 已失败 / 已完成） */
  | { type: "episodes_restored"; items: readonly FlowChapterRestoreItem[] }
  /**
   * 资产清单提取的流式事件：一次请求只提一章，事件与写剧本 / 分镜同构。
   * thinking 走合并的思考块、text 走合并的正文块（JSON 原样保留），
   * 生命周期事件（request_started / request_finished）只落请求状态与一句过程提示。
   */
  | { type: "asset_event"; event: string; data: Record<string, unknown> }
  | { type: "clear_skill_messages"; skillId: FlowSkill["id"]; chapter?: number }
  | { type: "asset_done"; chapter?: number }
  /* 出分镜：与写剧本同构的每章状态与流式事件；事件随 chapter 带入（一次请求只出一章） */
  | { type: "storyboard_event"; chapter: number; event: string; data: Record<string, unknown> }
  | { type: "storyboard_started"; chapter: number }
  /** 出分镜完成：可选带后端的提示词三态；不带时保留内存里的旧值 */
  | { type: "storyboard_done"; chapter: number; warnings?: string[]; promptsStatus?: PromptStatus }
  | {
      type: "storyboard_failed"
      chapter: number
      issues?: string[]
      warnings?: string[]
      /** 后端响应真带了 asset_stats 才传；不带时清掉该章上一轮残留 */
      assetStats?: StoryboardAssetStats
    }
  | { type: "storyboard_reset"; chapter: number }
  /**
   * 切换出片模型成功后，把该章灰栏里旧模型留下的段长条目换掉。
   * 只动 storyboardWarnings，不改出分镜状态、不改 prompt 三态；空数组删键。
   */
  | { type: "storyboard_warnings"; chapter: number; warnings: readonly string[] }
  /**
   * 出片模型重判：只更新段长条目状态（warnings + errors），不碰分镜内容。
   * 一组一章（segment_notices），或整份结果（segment_notices_all，用于挂载与切换）。
   */
  | { type: "segment_notices"; chapter: number; notices: VideoModelChapterNotices }
  | { type: "segment_notices_all"; byEp: Record<number, VideoModelChapterNotices> }
  /** 分镜状态恢复：后端已出过分镜的章号与镜头预览（只补空白，不覆盖进行中 / 已失败 / 已完成） */
  | {
      type: "storyboard_restored"
      eps: readonly number[]
      shots?: Record<number, readonly string[]>
    }
  /* 视频提示词状态：只记录后端判定的三态，不在这里推导哈希 */
  | { type: "prompt_status"; chapter: number; status: PromptStatus }
  | { type: "prompts_restored"; items: readonly { chapter: number; status: PromptStatus }[] }

/* ------------------------------------------------------------------------ *
 * seq 的隐藏承载字段（行为 2）
 *
 * 契约要求 seq 单调且在 replan 后不回退，但 FlowState 的导出类型不得新增字段。
 * 因此把计数放在一个不导出、不出现在类型里的内部属性上：
 * - reduceFlow 返回的对象总是带着它（对象展开时会自然保留）；
 * - 调用方即使传入手工构造的 FlowState（无该字段），也能从最后一条消息的 seq 推出。
 * ------------------------------------------------------------------------ */


export const SEQ_FIELD = "__flowSeq"

export interface SeqCarrier {
  [SEQ_FIELD]?: unknown
}

export interface MessageDraft {
  skill: FlowSkill
  text: string
  kind: FlowMessage["kind"]
  episode?: FlowChapterPreview
  scene?: boolean
  /** 多章资产提取的章号；undefined 表示单章或非资产消息 */
  chapter?: number
  /** 资产提取细分阶段，如 "prompt" */
  phase?: string
  /** 规划轨迹结构化步骤（trace_step 事件专用） */
  trace?: PlanTraceStep
}

export type FlowPatch = Partial<FlowState>

/* ------------------------------------------------------------------------ *
 * 剧本输出模式（C-STREAM@1）
 *
 * 后端 script_output_mode 决定剧本生成流的事件形态：
 * - "tool"：模型 JSON 参数增量不作为 text 事件下发，正文无逐字流；
 *   思考流照旧，结果经 job 完成链路整块返回。
 * - "text"：现状逐字流。
 * mode 字段随 job 初始事件（request_started）下发；缺省 / 未知值一律按
 * "text" 处理（向后兼容：旧后端不发该字段，前端行为必须与现状一致）。
 * ------------------------------------------------------------------------ */


export type ScriptOutputMode = "tool" | "text"

/** 画风分段参数（后端画风配置的 segment_seconds 区间），供段数估算使用 */

export interface StyleNumbers {
  segment_seconds: [number, number]
}

/* ------------------------------------------------------------------------ *
 * 失败原因翻译（把「重试一百次也不会好」的错误说清楚）
 *
 * 现场：后端把真实原因写进了 job 台账和 job_failed 事件的 message 字段
 * （例如 `API HTTP 402: ... account balance is insufficient`），但失败提示条
 * 以前一律显示「按章生成没成功，原文没有被改动」+「重试」。用户只能反复点重试，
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

/**
 * 分镜卡的状态：六档。判定顺序是「剧本 → 分镜自己的状态 → 资产清单」：
 * - blocked：剧本还没写成（未写 / 正在写 / 写失败）——等剧本；
 * - ready：剧本写好了（剧本即正稿），可以出分镜；
 * - running / done / failed：分镜自己的状态——一章已经出过分镜
 *   （哪怕清单锁定丢了）也不会回到 ready。
 *
 * 第 4 个参数 `assetLocked` **不传**表示这个调用点不启用资产门（扩展前行为）；
 * 传了对象（页面永远会传，初始为 `{}`）后，只有 `true` 才算锁定。
 *
 * 第 5 个参数 `backgroundRunning` 是「任务台账说这一章正在后台出分镜」的章号组合
 * （C-TASK-CENTER@1）：页面离开后再回来时旧流已断，唯一可信的进行中证据就是台账，
 * 因此这一档必须先于「剧本 / 清单」判定——任务在跑时这几项可能还没恢复。
 * 缺省 `{}` 时行为与扩展前完全一致；本地发起的 running 不会被写进这里，
 * 所以「正在出分镜」与「后台运行中」两个档不会互相顶替。
 */

export type StoryboardCardState =
  | "blocked"
  | "ready"
  | "running"
  | "background_running"
  | "done"
  | "failed"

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

export interface TaskStopRequest {
  requestId: string
  project: string
}

export interface TaskViewTarget {
  /** 台账里的剧目名；页面用它判断是否与当前剧目一致 */
  project: string
  ep: number
  /** 任务阶段（meta.stage）；缺失时为空串，页面只按章定位 */
  stage: string
}

/** 出图执行请求体的造型与幂等参数（lookUid / role 为必填；clientRequestId 保证同次提交幂等） */

export interface AssetImageGenerateTarget {
  lookUid: string
  role: MediaRole
  view?: string
  prompt?: string
  promptSha?: string
  model?: string
  attempt?: number
  clientRequestId?: string
}

/* ------------------------------------------------------------------------ *
 * 按章生成请求的纯工具
 *
 * 计划只走按章直出（每章一条）：请求不携带任何章数或拆分字段。
 * ------------------------------------------------------------------------ */

/**
 * 「重新做」确认后发起整链的参数：确认即发起，链模式恒为 replan，
 * 载荷恒为空（章数只走智能推荐：模型按剧情自然断点决定，请求不携带任何章数字段）。
 * 「生成完要不要连写」不再是可选项（生成完必然逐章写完全部）。
 */

export interface ReplanRequest {
  /** 「重新做」固定按章重新生成，完成后无条件连写全部；不再有「是否连写」的开关 */
  chainMode: "replan"
}

/**
 * 「停止」按钮的收尾动作（R5：按当前阶段停止）。
 *
 * 「停止」是用户最顺手的动作。写剧本是按章提交的：中断当前章不会让流程更快停下，
 * 只会丢掉这一章的进度，所以写剧本阶段只做温和停止（置停止标志，当前章写完即停，
 * 已写成的章保留）；章节规划是单个长任务，取消服务端 job 才有意义。
 * 因此按阶段分流，而不是给两个入口两套语义。
 */

export type StopAction = "cancel_job" | "gentle_batch_stop" | "cancel_llm" | "drop_local"

export interface GentleStopEscalationInput {
  /** 用户已点「停止」，当前只置了温和停止标志、还没中断请求 */
  gentleStopRequested: boolean
  /** 当前这一章的写剧本请求仍在进行（真的在等模型） */
  streaming: boolean
  /** 最后一段模型流式输出到达的时间戳（毫秒）；请求发出那一刻也作为起点 */
  lastStreamAt: number
  /** 判定时刻（毫秒）；由调用方注入，便于测试固定边界 */
  now: number
  /** 无新输出多久算卡死；缺省为 GENTLE_STOP_IDLE_MS */
  idleMs?: number
}

/** 写剧本请求的完整参数（/api/drama/initialize/stream 的 body） */

export interface ScriptInitPayload {
  name: string
  novel_text: string
  novel_is_explicit: boolean
  /** 画风可选：没选画风就整组不传，后端按「无画风」处理（提示词省略画风两行） */
  style_base?: string
  style_group?: string
  ep: number
  dramaPath: string
  novel_mode: "auto"
  plan_id: string
  plan_revision: number
}

/** 密度偏差结论：dense = 内容偏密（估算明显超过目标）；sparse = 内容偏疏 */

export type DensityHint = "dense" | "sparse"

/** scriptInitPayloadOf 的输入：页面层把现成的值收拢进来，组装规则集中在纯函数里 */

export interface ScriptInitPayloadInput {
  dramaName: string
  dramaPath: string
  /** 空串表示没选画风：请求里不带画风字段 */
  styleBase: string
  styleGroup: string
  episode: FlowChapterPreview
  plan: FlowPlanSummary

}

/* ------------------------------------------------------------------------ *
 * 画风锁定的纯工具：锁定信息收窄、点卡决策
 *
 * 画风一旦生成过就锁定（后端 03-画风锁.md）：之后的每一章都按锁走，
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

/** 点了一张画风卡之后该做什么：锁定态的唯一决策口 */

export type StyleSwitchDecision =
  | { kind: "ignored" } // 无动作：点的就是当前锁定卡，且现在也选着它
  | { kind: "revert" } // 撤销更换：点锁定卡回到锁定卡（更换还没生成过时）
  | { kind: "direct" } // 没有锁：像以前一样直接换选
  | { kind: "confirm"; code: string } // 有锁换别的卡：先弹窗确认，确认后才算换
