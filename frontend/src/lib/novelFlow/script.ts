/**
 * novelFlow · script（由 .tmp/exec/a2/split-novel-flow.mjs 从 novelFlow.ts 机械拆分）。
 * 依赖方向：script → shared / types；本文件不被入口 barrel 二次加工。
 */

import type { DensityHint, FlowAction, FlowState, ScriptInitPayload, ScriptInitPayloadInput, ScriptOutputMode } from "./types"
import { FLOW_SKILLS, NO_FAILURE, appendFrom, appendScriptText, commit, failureRawOf, humanProgress, issueTextOf, issuesOf, planFailureAdvice, reduceLifecycleEvent, requestWithModelOutput, settleRequest, toIntegerPositive, toPositiveNumber } from "./shared"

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

export function reduceScriptEvent(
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

    case "text": {
      // durable 流的真实事件名（script_runner emit_delta("text", ...)）：
      // 与 log 事件共用同一正文归并落点，保留 log 兼容旧灰度端点。
      // stage 缺省（部分旧端点不带）同样接受，只挡住确属于其它阶段的帧。
      if (stage && stage !== "script_draft") return state
      const text = typeof data.text === "string" ? data.text : ""
      if (!text) return state
      return appendScriptText(state, FLOW_SKILLS.writer_script, text, {
        phase: "running",
        step: "write_script",
        scriptChars: state.scriptChars + text.length,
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
      // 连写第 2 章起按「正在写的章」说话；没有每章状态记录时保持旧文案
      let runningEp: number | null = null
      for (const [key, value] of Object.entries(state.scriptStatus)) {
        if (value === "running") {
          runningEp = toIntegerPositive(Number(key))
          break
        }
      }
      const text = runningEp !== null && runningEp !== 1 ? `第 ${runningEp} 章剧本写好了` : "第一章剧本写好了"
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

/** 归一化 SSE 首事件的 mode 字段：只有显式 "tool" 才按 tool 渲染，其余按 text（向后兼容） */

export function scriptOutputModeOf(value: unknown): ScriptOutputMode {
  return value === "tool" ? "tool" : "text"
}

/**
 * 每章「估时 vs 目标」的偏差提示（章数只走智能推荐，装不装得下靠这里提醒）：
 * - 估算超过目标的 1.3 倍 → 内容偏密（这一章装不下，建议多拆几章）；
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

/**
 * 组装「写一章剧本」的请求参数。
 * - 原文由后端从项目里读：novel_text 恒为空串、novel_is_explicit 恒为 false；
 * - 画风整组可选：没选画风就一条都不传（写剧本不拦画风）。
 */

export function scriptInitPayloadOf(input: ScriptInitPayloadInput): ScriptInitPayload {
  const payload: ScriptInitPayload = {
    name: input.dramaName,
    novel_text: "",
    novel_is_explicit: false,
    ep: input.episode.chapter,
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

  return payload
}

export function reduceScriptDeltaCase(state: FlowState, action: Extract<FlowAction, { type: "script_delta" }>): FlowState {
    const delta = Math.trunc(action.chars)
    if (!Number.isFinite(delta) || delta <= 0) return state
    return commit(state, { scriptChars: state.scriptChars + delta })
}

export function reduceEpisodeStartedCase(state: FlowState, action: Extract<FlowAction, { type: "episode_started" }>): FlowState {
    const ep = toIntegerPositive(action.chapter)
    if (ep === null) return state
    if (state.scriptStatus[ep] === "running") return state
    // 重写这一章：旧的一轮失败原因不再保留
    const scriptIssues = { ...state.scriptIssues }
    delete scriptIssues[ep]
    return commit(state, { scriptStatus: { ...state.scriptStatus, [ep]: "running" }, scriptIssues })
}

export function reduceEpisodeDoneCase(state: FlowState, action: Extract<FlowAction, { type: "episode_done" }>): FlowState {
    const ep = toIntegerPositive(action.chapter)
    if (ep === null) return state
    if (state.scriptStatus[ep] === "done") return state
    return commit(state, { scriptStatus: { ...state.scriptStatus, [ep]: "done" } })
}

export function reduceDraftPersistedCase(state: FlowState, action: Extract<FlowAction, { type: "draft_persisted" }>): FlowState {
    // 只读复核证明正稿已在盘：请求本身没收到完成信号，但这一章是可用的。
    // - 状态条从 failed 收回 done，顶部不再说「这一轮没跑完」；
    // - 整链从 failed 拉回运行态（调用方随后照常 finished / 继续下一章）；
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

export function reduceEpisodeFailedCase(state: FlowState, action: Extract<FlowAction, { type: "episode_failed" }>): FlowState {
    const ep = toIntegerPositive(action.chapter)
    if (ep === null) return state
    const issues = action.issues && action.issues.length > 0 ? action.issues : null
    const scriptIssues = { ...state.scriptIssues }
    if (issues) scriptIssues[ep] = issues
    else delete scriptIssues[ep]
    return commit(state, { scriptStatus: { ...state.scriptStatus, [ep]: "failed" }, scriptIssues })
}

export function reduceEpisodeResetCase(state: FlowState, action: Extract<FlowAction, { type: "episode_reset" }>): FlowState {
    const ep = toIntegerPositive(action.chapter)
    if (ep === null) return state
    if (state.scriptStatus[ep] === undefined && state.scriptIssues[ep] === undefined) return state
    const scriptStatus = { ...state.scriptStatus }
    const scriptIssues = { ...state.scriptIssues }
    delete scriptStatus[ep]
    delete scriptIssues[ep]
    return commit(state, { scriptStatus, scriptIssues })
}

export function reduceEpisodesRestoredCase(state: FlowState, action: Extract<FlowAction, { type: "episodes_restored" }>): FlowState {
    // 每章状态恢复：只补空白记录，绝不覆盖进行中 / 已完成 / 已失败
    let changed = false
    let issuesChanged = false
    const scriptStatus = { ...state.scriptStatus }
    const scriptIssues = { ...state.scriptIssues }
    for (const item of action.items) {
      const chapter = toIntegerPositive(item?.chapter)
      if (chapter === null) continue
      if (scriptStatus[chapter] !== undefined) continue
      if (item.status === "failed") {
        scriptStatus[chapter] = "failed"
        // 失败恢复带逐条原因时原样落账；没带就不造空数组，口径与 episode_failed 一致
        if (Array.isArray(item.issues) && item.issues.length > 0) {
          scriptIssues[chapter] = [...item.issues]
          issuesChanged = true
        }
      } else {
        scriptStatus[chapter] = "done"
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
