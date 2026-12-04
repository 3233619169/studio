/**
 * novelFlow · reduce（由 .tmp/exec/a2/split-novel-flow.mjs 从 novelFlow.ts 机械拆分）。
 * 依赖方向：reduce → shared / types；本文件不被入口 barrel 二次加工。
 */

import type { FlowAction, FlowState, FlowStep, GentleStopEscalationInput, StopAction } from "./types"
import { NO_FAILURE, beginRequestStage, commit, issuesOf, planFailureAdvice, readSeq, reduceClearSkillMessagesCase, reduceEpisodeRegeneratedCase, reduceSayCase, releaseRunningChapters, settleRequest, toIntegerPositive, withSeq } from "./shared"
import { reducePlanEvent } from "./plan"
import { reduceDraftPersistedCase, reduceEpisodeDoneCase, reduceEpisodeFailedCase, reduceEpisodeResetCase, reduceEpisodeStartedCase, reduceEpisodesRestoredCase, reduceScriptDeltaCase, reduceScriptEvent } from "./script"
import { reduceAssetEvent, reduceAssetLockChangedCase, reducePromptStatusCase, reducePromptsRestoredCase, reduceSegmentNoticesAllCase, reduceSegmentNoticesCase, reduceStoryboardDoneCase, reduceStoryboardEvent, reduceStoryboardFailedCase, reduceStoryboardResetCase, reduceStoryboardRestoredCase, reduceStoryboardStartedCase, reduceStoryboardWarningsCase } from "./storyboard"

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
      return reduceSayCase(state, action as Extract<FlowAction, { type: "say" }>)
    case "plan_event":
      return reducePlanEvent(state, action.event, action.data)
    case "script_event":
      return reduceScriptEvent(state, action.event, action.data)
    case "script_delta":
      return reduceScriptDeltaCase(state, action as Extract<FlowAction, { type: "script_delta" }>)
    case "finished":
      return commit(state, {
        phase: "awaiting_confirm",
        ...NO_FAILURE,
        // 整链跑完却一直没收到 request_finished 时，状态条也要收尾
        request: settleRequest(state.request, "done"),
        // 链级收尾：不该再有章挂在「进行中」
        ...releaseRunningChapters(state),
      })
    case "failed":
      return commit(state, {
        phase: "failed",
        error: action.message,
        errorHint: planFailureAdvice(action.message).hint,
        errorDetail: "",
        request: settleRequest(state.request, "failed"),
        // 链级失败同样收回进行中标记：失败章由 episode_failed 单独标红，
        // 不能被一条悬挂的 running 说成「还在生成」
        ...releaseRunningChapters(state),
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
        // ——running 直接删除（回到「没记录＝还没写」），已写成 / 已失败的章不受影响。
        ...releaseRunningChapters(state),
      })
    case "replan":
      return resetForReplan(state)
    case "episode_started":
      return reduceEpisodeStartedCase(state, action as Extract<FlowAction, { type: "episode_started" }>)
    case "episode_done":
      return reduceEpisodeDoneCase(state, action as Extract<FlowAction, { type: "episode_done" }>)
    case "episode_regenerated":
      return reduceEpisodeRegeneratedCase(state, action as Extract<FlowAction, { type: "episode_regenerated" }>)
    case "draft_persisted":
      return reduceDraftPersistedCase(state, action as Extract<FlowAction, { type: "draft_persisted" }>)
    case "episode_failed":
      return reduceEpisodeFailedCase(state, action as Extract<FlowAction, { type: "episode_failed" }>)
    case "episode_reset":
      return reduceEpisodeResetCase(state, action as Extract<FlowAction, { type: "episode_reset" }>)
    case "asset_lock_changed":
      return reduceAssetLockChangedCase(state, action as Extract<FlowAction, { type: "asset_lock_changed" }>)
    case "episodes_restored":
      return reduceEpisodesRestoredCase(state, action as Extract<FlowAction, { type: "episodes_restored" }>)
    case "asset_event":
      return reduceAssetEvent(state, action.event, action.data)
    case "clear_skill_messages":
      return reduceClearSkillMessagesCase(state, action as Extract<FlowAction, { type: "clear_skill_messages" }>)
    case "asset_done":
      return state
    case "storyboard_event": {
      const ep = toIntegerPositive(action.chapter)
      if (ep === null) return state
      return reduceStoryboardEvent(state, ep, action.event, action.data)
    }
    case "storyboard_started":
      return reduceStoryboardStartedCase(state, action as Extract<FlowAction, { type: "storyboard_started" }>)
    case "storyboard_done":
      return reduceStoryboardDoneCase(state, action as Extract<FlowAction, { type: "storyboard_done" }>)
    case "storyboard_failed":
      return reduceStoryboardFailedCase(state, action as Extract<FlowAction, { type: "storyboard_failed" }>)
    case "storyboard_reset":
      return reduceStoryboardResetCase(state, action as Extract<FlowAction, { type: "storyboard_reset" }>)
    case "storyboard_warnings":
      return reduceStoryboardWarningsCase(state, action as Extract<FlowAction, { type: "storyboard_warnings" }>)
    case "segment_notices":
      return reduceSegmentNoticesCase(state, action as Extract<FlowAction, { type: "segment_notices" }>)
    case "segment_notices_all":
      return reduceSegmentNoticesAllCase(state, action as Extract<FlowAction, { type: "segment_notices_all" }>)
    case "storyboard_restored":
      return reduceStoryboardRestoredCase(state, action as Extract<FlowAction, { type: "storyboard_restored" }>)
    case "prompt_status":
      return reducePromptStatusCase(state, action as Extract<FlowAction, { type: "prompt_status" }>)
    case "prompts_restored":
      return reducePromptsRestoredCase(state, action as Extract<FlowAction, { type: "prompts_restored" }>)
    default:
      return state
  }
}

/* ------------------------------------------------------------------------ *
 * 事件名归一化
 *
 * 后端有两种写法：
 * - SSE 带 `event:` 行：client 直接把事件名交回来（章节规划 job 通道、剧本流都是这种）；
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

/**
 * F5 重附着帧 → FlowAction 序列（attach 分支的唯一真源）。
 *
 * NovelFlowPage 的 useActiveJobAttach.onFrame 按返回顺序原样 dispatch；
 * 每个分支的通道必须与「直接发起的流」一字不差，否则刷新后事件会被静默丢弃：
 * - chapter_direct：章节规划不分章（job 无 ep，帧不能被 ep>0 守卫拦掉），
 *   整条走 plan_event 通道，与按章生成的直接流共用 reducePlanEvent；
 * - script_draft / storyboard：业务事件 + 每章状态双通道，终态各自落账；
 * - assets：只有 asset_event 通道；
 * - 其余 stage、或非规划流却拿不到章号的帧：返回空数组（明确丢弃，
 *   不留「连接开着但什么都不做」的空转分支）。
 */

export function attachFrameActions(
  meta: { stage?: unknown; ep?: unknown },
  event: string,
  data: Record<string, unknown>,
): FlowAction[] {
  // 统一先解析事件名（SSE event: 行或 payload.event 字段）：
  // durable 流四个分支与终态判断都必须用同一个名字，否则同一种事件
  // 「带 event: 行」与「只带 payload.event」两种写法会走进不同分支。
  const name = flowEventName(event, data)
  const stage = String(meta.stage || "")
  if (stage === "chapter_direct") {
    return [{ type: "plan_event", event: name, data }]
  }
  const ep = Number(meta.ep || data.ep || data.chapter || 0)
  if (!(ep > 0)) return []
  if (stage === "script_draft") {
    const actions: FlowAction[] = []
    if (name === "request_started") actions.push({ type: "episode_started", chapter: ep })
    actions.push({ type: "script_event", event: name, data })
    if (name === "done") actions.push({ type: "episode_done", chapter: ep })
    else if (name === "error") actions.push({ type: "episode_failed", chapter: ep, issues: issuesOf(data) })
    else if (name === "cancelled") actions.push({ type: "episode_reset", chapter: ep })
    return actions
  }
  if (stage === "storyboard") {
    const actions: FlowAction[] = [{ type: "storyboard_event", chapter: ep, event: name, data }]
    if (name === "done") actions.push({ type: "storyboard_done", chapter: ep })
    else if (name === "error") actions.push({ type: "storyboard_failed", chapter: ep, issues: issuesOf(data) })
    else if (name === "cancelled") actions.push({ type: "storyboard_reset", chapter: ep })
    return actions
  }
  if (stage === "assets") {
    const actions: FlowAction[] = [{ type: "asset_event", event: name, data }]
    if (name === "done") actions.push({ type: "asset_done", chapter: ep })
    return actions
  }
  return []
}

export function stopActionOf(step: FlowStep | null): StopAction {
  if (step === "plan_chapters") return "cancel_job"
  if (step === "write_script") return "gentle_batch_stop"
  if (step === "storyboard" || step === "asset_list") return "cancel_llm"
  return "drop_local"
}

/* ------------------------------------------------------------------------ *
 * 温和停止的兜底：连续无输出 → 升级为立即中断
 *
 * 温和停止的原意是「本章写完就停，不丢掉已收到的内容」。但模型侧可能一个字节
 * 都不吐（长连接 ESTABLISHED、CPU 空转、updated_at 不刷新），此时当前章永远
 * 写不完，温和停止就永远不生效，用户只能等后端总超时——表现为「点了停止没反应」。
 *
 * 兜底口径：只在前端已请求温和停止、且当前章仍在进行时才计时；计时的起点是
 * 「最后一段模型输出到达的时间」，不是「点击停止的时间」。连续超过 90 秒没有
 * 新的输出即判定卡死，允许页面升级为 abort。
 * ------------------------------------------------------------------------ */

/** 无新流式输出多久判定为卡死：与后端 LLM_IDLE_WARN_SECONDS 同一口径（90 秒） */

export const GENTLE_STOP_IDLE_MS = 90_000

/** 兜底检查间隔：5 秒看一次足够，不必每帧轮询 */

export const GENTLE_STOP_CHECK_INTERVAL_MS = 5_000

/**
 * 温和停止是否该升级为立即中断。
 *
 * 三个条件缺一不可：
 * - 已请求温和停止：没点停止就绝不主动中断任何请求；
 * - 当前章仍在进行：已经写完 / 提前失败时没有可中断的对象；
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
