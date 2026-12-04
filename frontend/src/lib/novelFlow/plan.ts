/**
 * novelFlow · plan（由 .tmp/exec/a2/split-novel-flow.mjs 从 novelFlow.ts 机械拆分）。
 * 依赖方向：plan → shared / types；本文件不被入口 barrel 二次加工。
 */

import type { FlowChapterPreview, FlowChapterRestoreItem, FlowChapterScriptStatus, FlowMessage, FlowPhase, FlowPlanSummary, FlowState, PlanTraceStep, ReplanRequest } from "./types"
import { FLOW_SKILLS, appendFrom, commit, failureRawOf, humanProgress, isRecord, mergeChapters, planFailureAdvice, reduceLifecycleEvent, releaseRunningChapters, requestWithModelOutput, settleRequest, toIntegerPositive, toNonNegativeInt, toPositiveInt } from "./shared"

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
  const done = toNonNegativeInt(data.completed_chapters)
  if (index !== null && total !== null && done !== null)
    return `第 ${index}/${total} 批完成，已生成 ${done} 章`
  if (done !== null) return `已生成 ${done} 章`
  if (index !== null && total !== null) return `第 ${index}/${total} 批完成`
  return ""
}

function chapterText(chapter: FlowChapterPreview): string {
  return chapter.title
    ? `已生成第 ${chapter.chapter} 章：${chapter.title}`
    : `已生成第 ${chapter.chapter} 章`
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

export function reducePlanEvent(
  state: FlowState,
  event: string,
  data: Record<string, unknown>,
): FlowState {
  const stage = typeof data.stage === "string" ? data.stage : ""

  // 请求状态 / 思考过程与业务事件同通道，先统一拦一层
  const lifecycle = reduceLifecycleEvent(state, event, data, FLOW_SKILLS.planner_plan)
  if (lifecycle !== undefined) return lifecycle

  switch (event) {
    case "job_queued":
    case "job_resumed":
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.planner_plan, kind: "skill", text: "开始按章生成" }],
        { phase: "running", step: "plan_chapters" },
      )

    case "progress": {
      if (!PLAN_PROGRESS_STAGES.has(stage)) return state
      const text = humanProgress(event, data)
      // 空串表示「这一条不面向用户」，调用方约定不追加（行为 7）
      if (!text) return state
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.planner_plan, kind: "progress", text }],
        { phase: "running", step: "plan_chapters" },
      )
    }

    case "trace_step": {
      // 规划轨迹：结构化动作与证据（label 是人话标题，trace 是可回溯的结构）。
      const trace = traceStepOf(data)
      const label = typeof data.label === "string" ? data.label.trim() : ""
      if (!trace || !label) return state
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.planner_plan, kind: "progress", text: label, trace }],
        { phase: "running", step: "plan_chapters" },
      )
    }

    case "chapter_preview":
    case "episode_preview": {
      // 逐章预览：优先读新事件名 chapter_preview，兼容旧事件名的载荷键
      const chapter = planItemOf(data.chapter_preview ?? data.episode)
      if (!chapter) return state
      return appendFrom(
        state,
        [
          {
            skill: FLOW_SKILLS.planner_plan,
            kind: "episode",
            text: chapterText(chapter),
            episode: chapter,
          },
        ],
        {
          phase: "running",
          step: "plan_chapters",
          episodes: mergeChapters(state.episodes, [chapter]),
          // 模型已经开始产出章节：等待中的请求算「已响应」
          request: requestWithModelOutput(state.request),
        },
      )
    }

    case "batch_completed": {
      const text = batchText(data)
      if (!text) return state
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.planner_plan, kind: "progress", text }],
        {
          phase: "running",
          step: "plan_chapters",
          request: requestWithModelOutput(state.request),
        },
      )
    }

    case "plan_saved": {
      // 唯一可信的章节计划结果：plan.chapters 全量覆盖，绝不与已收到的预览合并
      const summary = planSummaryOf(data.plan)
      if (!summary) return state
      return appendFrom(
        state,
        [
          {
            skill: FLOW_SKILLS.planner_plan,
            kind: "text",
            text: `章节计划已经生成，共 ${summary.chapterCount} 章`,
          },
        ],
        {
          phase: "running",
          step: "plan_chapters",
          plan: summary,
          episodes: summary.chapters,
          // 章节计划已经落定，说明这一轮模型确实响应过
          request: requestWithModelOutput(state.request),
        },
      )
    }

    case "job_failed":
    case "error": {
      // 兜底文案逐字不变（既有契约），真实原因另放 hint + 折叠详情：
      // 余额不足这类错误，只给「重试」会让人一直白点。
      // "error" 是 durable 台账的终态事件名（worker fail_job 落库），与旧名 job_failed 同口径。
      const raw = failureRawOf(data)
      const advice = planFailureAdvice(raw)
      return commit(state, {
        phase: "failed",
        step: "plan_chapters",
        error: humanProgress("job_failed", data) || "按章生成没成功",
        errorHint: advice.hint,
        errorDetail: raw,
        request: settleRequest(state.request, "failed"),
      })
    }

    case "job_cancelled":
    case "cancelled":
    // job_interrupted 是 C-HTTP-PLAN@1 定义的中断终态（§2.2.2），
    // 对用户而言与「停止」同义，故一并归到 cancelled；契约表未列，属向后兼容澄清。
    // "cancelled" 是 durable 台账的终态事件名（cancel_job_record 落库），同口径收尾。
    // 既然是同一种收尾，就必须做同一件收尾动作：后端重启把任务打断时，前端可能正挂着
    // 某一章的 running，不收回来就一直显示「生成中」，且再点停止也无效（请求早没了）。
    case "job_interrupted":
      return commit(state, {
        phase: "cancelled",
        request: settleRequest(state.request, "idle"),
        ...releaseRunningChapters(state),
      })

    default:
      // 未知事件：原样返回（同一引用），不得抛错、不得改状态
      return state
  }
}

/* ------------------------------------------------------------------------ *
 * 报文解析：不合法就返回 null，绝不补字段
 * ------------------------------------------------------------------------ */

/** 本章原料字数（C-CHARS-BASIS@1）：直取后端 chars；缺失/非数/负数 → null，不推算、不编造 */

function charsOf(item: Record<string, unknown>): number | null {
  return toNonNegativeInt(item.chars)
}

/** 章节计划条目（C-STORE@1 ChapterPlanItem）→ 章预览；不合法返回 null，绝不补字段 */

function planItemOf(raw: unknown): FlowChapterPreview | null {
  if (!isRecord(raw)) return null

  const chapter = toPositiveInt(raw.chapter)
  if (chapter === null) return null

  const hasChars = "chars" in raw
  return {
    chapter,
    // 后端没给标题/摘要/钩子就保持空串：禁止前端造内容
    title: typeof raw.title === "string" ? raw.title : "",
    summary: typeof raw.summary === "string" ? raw.summary : "",
    hook: typeof raw.hook === "string" ? raw.hook : "",
    ...(hasChars ? { chars: charsOf(raw) } : {}),
  }
}

/**
 * 章号 → 计划条目：唯一解析入口。
 *
 * 编号恒等式（章号 N = chapter_plan.chapters[N] 条目）下一章就是一条计划，
 * 所以只做纯查表：计划不存在 / 章节号非法 → null（绝不回退成章节号）。
 */

export function chapterOfWork(
  plan: FlowPlanSummary | null | undefined,
  num: number,
): FlowChapterPreview | null {
  if (!plan) return null
  const chapter = toIntegerPositive(num)
  if (chapter === null) return null
  return plan.chapters.find((item) => item.chapter === chapter) ?? null
}

/** plan_saved.data.plan（C-API@1，载荷走 C-STORE@1）→ 摘要；不合法返回 null，绝不补字段 */

export function planSummaryOf(raw: unknown): FlowPlanSummary | null {
  if (!isRecord(raw)) return null

  const planId = typeof raw.plan_id === "string" ? raw.plan_id.trim() : ""
  if (!planId) return null

  const revision = toNonNegativeInt(raw.revision)
  if (revision === null) return null

  if (!Array.isArray(raw.chapters)) return null

  const chapters: FlowChapterPreview[] = []
  for (const item of raw.chapters) {
    const chapter = planItemOf(item)
    // 有一项解析不出来就整体判为不合法（旧格式 plan 按 unknown 处理返回 null）：不写半份计划
    if (!chapter) return null
    chapters.push(chapter)
  }

  chapters.sort((a, b) => a.chapter - b.chapter)
  const summary: FlowPlanSummary = {
    planId,
    revision,
    // chapterCount 与 chapters.length 必须一致，不信任后端计数
    chapterCount: chapters.length,
    chapters,
  }
  return summary
}

/**
 * 连写视角：按章号升序找下一个「还没写成」的章。
 *
 * - 已完成（done）与正在写（running）的章跳过：不重写、也不并发第二章；
 * - 未写的章按升序返回第一个；
 * - 全部写成 → null（没有待写章）。
 *
 * 「失败即停」不在这个函数里保证：调用方每写完一章检查该章是否失败，
 * 一旦失败立即停止整队——绝不绕过失败章去写后面的章。
 */

export function nextPendingEp(
  chapters: readonly FlowChapterPreview[],
  status: Record<number, FlowChapterScriptStatus>,
): number | null {
  for (const chapter of chapters) {
    const current = status[chapter.chapter]
    if (current === "done" || current === "running") continue
    return chapter.chapter
  }
  return null
}

/**
 * 重新生成视角：按章号升序找下一个「已写好剧本、还没重生成过」的章。
 *
 * - 只有剧本已写成（done）的章可以重新生成：还没写的章走首次生成，
 *   正在写的章不并发第二章；
 * - 写失败的章不进队列：失败章的去处是「重试这一章」（首次语义），
 *   重试成功后同样会作废旧下游——绝不把失败章混进重新生成队列；
 * - regenerated 是本轮队列已经重生成的章号（重生成成功的章 scriptStatus
 *   回到 done，不带这个组合就无法推进，会永远返回同一章）；
 * - 没有可重生成的章 → null。
 *
 * 「失败即停」不在这个函数里保证：调用方每重生成完一章检查是否失败，
 * 一旦失败立即停止整队——绝不绕过失败章去重生成后面的章。
 */

export function nextPendingRegenerate(
  chapters: readonly FlowChapterPreview[],
  scriptStatus: Record<number, FlowChapterScriptStatus>,
  regenerated: ReadonlySet<number>,
): number | null {
  for (const chapter of chapters) {
    if (regenerated.has(chapter.chapter)) continue
    if (scriptStatus[chapter.chapter] !== "done") continue
    return chapter.chapter
  }
  return null
}

export function replanRequest(): ReplanRequest {
  return { chainMode: "replan" }
}

/**
 * 「写这一章」入口的启动前置：
 * 返回 null 表示可以直接开写；否则返回一句人话，如实说明为什么开不了
 * （互斥冲突 / 计划里没有章）——调用方必须把这句话发给用户，绝不静默放弃。
 */

export function chapterWriteBlockedReasonOf(input: {
  llmActive: boolean
  chapterCount: number
}): string | null {
  if (input.chapterCount <= 0) return "章节计划里没有第 1 章，请重新生成"
  if (input.llmActive) {
    return "还有别的任务在跑，等它停下来再写"
  }
  return null
}

/**
 * 按章生成收尾的一句话（C-FLOW-STAGE@1）。
 *
 * 按章生成与写剧本是两次独立动作：按章生成跑完流程就停在这里，文案必须把
 * 「下一步是写剧本」说出来，否则用户会以为流程卡住。一章都没生成出来
 * 属于无法继续的状态，单独给一句可执行的提示（负数按 0 处理）。
 */

export function planFinishedMessageOf(chapterCount: number): string {
  if (chapterCount > 0) return `按章生成完成，共 ${chapterCount} 章。下一步：写剧本。`
  return "按章生成没有产出任何一章，请检查原著后重新生成。"
}

/**
 * 写剧本入口的禁用原因（C-FLOW-STAGE@1）：null 表示可以发起。
 * 有章节计划但已失效时同样不许写：后端会 409，前端先把原因说清楚。
 */

export function writeEntryBlockedReasonOf(input: {
  hasPlan: boolean
  stale: boolean
}): string | null {
  if (!input.hasPlan) return "还没有可用章节计划，先按章生成。"
  if (input.stale) return "章节计划已失效，先重新生成。"
  return null
}

/* ------------------------------------------------------------------------ *
 * 挂载恢复的纯工具：页面打开即找回已生成的章节计划与每章状态
 *
 * 恢复只补空白、不覆盖内存态（reducer 保证）；这里只做不碰 IO 的解析与判定。
 * ------------------------------------------------------------------------ */

/**
 * hub-data 的 chapter_matrix → 挂载恢复列表。
 * - 已写成（has_script_draft）优先：即使同一章还留着旧失败稿，也按写成恢复；
 * - 失败稿（has_failed_draft）在没有写成稿时按失败恢复，带上逐条原因
 *   （后端最多给 3 条，这里再收窄一次，防后端口径变化）；
 * - 两者都没有的章跳过（等于还没写）；章号不合法的项跳过；绝不补造字段。
 */

export function episodeRestoreItemsOf(matrix: readonly unknown[]): FlowChapterRestoreItem[] {
  const items: FlowChapterRestoreItem[] = []
  for (const raw of matrix) {
    if (!isRecord(raw)) continue
    const chapter = toIntegerPositive(raw.chapter)
    if (chapter === null) continue
    if (
      raw.has_script_draft === true ||
      raw.has_script === true ||
      raw.stage === "written" ||
      raw.stage === "scaffolded" ||
      raw.stage === "compiled" ||
      raw.stage === "rendered" ||
      raw.stage === "delivered"
    ) {
      const item: FlowChapterRestoreItem = { chapter, status: "done" }

      items.push(item)
      continue
    }
    if (raw.has_failed_draft !== true) continue
    const item: FlowChapterRestoreItem = { chapter, status: "failed" }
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
 * - phase 不是 idle（已经在读原著 / 按章生成 / 写剧本，或失败 / 停止过）→ 不应用；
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
