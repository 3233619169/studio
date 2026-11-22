import { afterEach, describe, expect, it, vi } from "vitest"

import { api } from "@/api/client"
import type { AssetExtractEpisodeResult, AssetExtractSummary, PromptsPreflightResponse, StoryboardCompletionResponse } from "@/api/client"
import { ApiError, describeRequestError } from "@/api/http"
import * as novelFlow from "@/lib/novelFlow"
import {
  autoCollapsedThinkingSeqs,
  autoWriteBlockReasonOf,
  assetExtractManyCostNote,
  assetExtractSummaryText,
  assetPanelStopAction,
  assetsPendingCount,
  DEFAULT_PLAN_MODE,
  densityHintOf,
  episodeCountCheckOf,
  episodeForChapter,
  episodeOf,
  episodeRestoreItemsOf,
  episodesForChapter,
  FLOW_MESSAGE_LIMIT,
  FLOW_SKILLS,
  FLOW_THINKING_TEXT_LIMIT,
  FLOW_THINKING_TRUNCATED_NOTE,
  failureTitleOf,
  flowEventName,
  flowThinkingOmittedNote,
  friendlyIssues,
  GENTLE_STOP_CHECK_INTERVAL_MS,
  GENTLE_STOP_IDLE_MS,
  humanProgress,
  initialFlowState,
  issuesOf,
  issueTextOf,
  lockedStyleOf,
  latestStoryboardTaskOf,
  nextPendingEp,
  nextPendingRegenerate,
  pendingExtractEps,

  planModeOf,
  planModePayload,
  planSummaryOf,
  promptStateLabel,
  reduceFlow,
  replanRequest,
  requestStatusText,
  SCRIPT_DONE_NOTE,
  scriptInitPayloadOf,
  segmentsFor,
  shouldApplyRestore,
  shouldEscalateGentleStop,
  splitPlanPayload,
  stopActionOf,
  storyboardCardState,
  storyboardBackgroundEps,
  storyboardRestoredEpsOf,
  storyboardTaskEpOf,
  storyboardSummaryOf,
  styleSwitchDecision,
  taskBelongsToProject,
  taskStallInfoOf,
  taskStopRequestOf,
  taskViewTargetOf,
  projectKeyOf,
  warningsOf,
} from "@/lib/novelFlow"
import type {
  FlowAction,
  FlowEpisodePreview,
  FlowMessage,
  FlowPlanSummary,
  FlowSkill,
  FlowState,
  FlowStep,
  PromptStatus,
  StopAction,
  StyleNumbers,
} from "@/lib/novelFlow"
import type { StudioTask } from "@/types"

/**
 * C-FLOW@1 流式事件内核单测。
 *
 * 对应 plan.md §2.2.6 的 8 条行为与 §3.1 T1 验收项 ①-⑦：
 * ① 三个技能标签逐字固定
 * ② 第 3/4 条每个事件名都有断言（含未知事件不改变状态）
 * ③ 同技能正文增量合并成一条消息、scriptChars 累加、相同 preview 不重复追加
 * ④ plan_saved 用 plan.episodes 全量覆盖且 episodeCount === episodes.length
 * ⑤ replan 清空内容但 seq 不回退
 * ⑥ humanProgress 不含内部词
 * ⑦ segmentsFor 边界
 *
 * 全部用例零网络、零 DOM、零时间依赖：只喂字面量对象给纯函数。
 */

const planSkill = FLOW_SKILLS.planner_split
const scriptSkill = FLOW_SKILLS.writer_script

function run(...actions: FlowAction[]): FlowState {
  return actions.reduce((state, action) => reduceFlow(state, action), initialFlowState)
}

function last(state: FlowState): FlowMessage {
  const message = state.messages[state.messages.length - 1]
  if (!message) throw new Error("消息流为空，无法取最后一条")
  return message
}

function preview(overrides: Partial<FlowEpisodePreview> = {}): FlowEpisodePreview {
  return {
    ep: 1,
    title: "",
    seconds: null,
    targetSeconds: null,
    segments: null,
    chapters: [],
    ...overrides,
  }
}

/** 一条最小但合法的后端分集（EpisodePlanItem 形状的子集）。 */
function planItem(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    ep: 1,
    episode_id: "EP-001",
    title: "雨夜来客",
    target_seconds: 85,
    source_spans: [
      { chapter: 3, start_line: 1, end_line: 40 },
      { chapter: 1, start_line: 1, end_line: 20 },
      { chapter: 3, start_line: 41, end_line: 80 },
    ],
    ...overrides,
  }
}

/** 一条最小但合法的 plan_saved.data.plan（EpisodePlan 形状的子集）。 */
function plan(episodes: Record<string, unknown>[] = [planItem(), planItem({ ep: 2 })]): Record<string, unknown> {
  return {
    schema_version: 1,
    plan_id: "plan-abc",
    revision: 3,
    status: "ready",
    episode_count: 999, // 故意与 episodes.length 不一致：前端必须以数组长度为准
    episodes,
  }
}

/** plan 流事件的 data 必带这三个字段（§2.2.2），据此与 script 流区分。 */
function planData(extra: Record<string, unknown> = {}): Record<string, unknown> {
  return { stage: "request", batch_index: 1, batch_total: 3, completed_episodes: 4, elapsed_ms: 1200, ...extra }
}

describe("① 技能标签逐字固定", () => {
  it("三个动作与两个技能名逐字一致", () => {
    expect(FLOW_SKILLS.planner_read).toEqual({
      id: "planner",
      name: "drama-planner",
      action: "读原著",
    })
    expect(FLOW_SKILLS.planner_split).toEqual({
      id: "planner",
      name: "drama-planner",
      action: "拆分集",
    })
    expect(FLOW_SKILLS.writer_script).toEqual({
      id: "writer",
      name: "drama-writer",
      action: "写剧本",
    })
  })

  it("初始状态是 idle、无消息、无计划", () => {
    expect(initialFlowState).toMatchObject({
      phase: "idle",
      step: null,
      messages: [],
      episodes: [],
      plan: null,
      scriptChars: 0,
      error: "",
    })
  })
})

describe("行为 1 / 2：消息上限与 seq 单调", () => {
  it("超过 400 条时丢掉最旧的，只留最近 400 条", () => {
    expect(FLOW_MESSAGE_LIMIT).toBe(400)
    let state: FlowState = initialFlowState
    for (let index = 0; index < 402; index += 1) {
      state = reduceFlow(state, { type: "say", skill: planSkill, text: `第 ${index} 句` })
    }
    expect(state.messages).toHaveLength(400)
    expect(state.messages[0].seq).toBe(3)
    expect(state.messages[0].text).toBe("第 2 句")
    expect(last(state).seq).toBe(402)
  })

  it("seq 从 1 起逐条递增，且每条消息都有", () => {
    const state = run(
      { type: "say", skill: planSkill, text: "第一句" },
      { type: "say", skill: planSkill, text: "第二句" },
    )
    expect(state.messages.map((message) => message.seq)).toEqual([1, 2])
  })

  it("replan 清空消息但 seq 继续往上走（不与已渲染 key 相撞）", () => {
    const before = run(
      { type: "say", skill: planSkill, text: "第一句" },
      { type: "say", skill: planSkill, text: "第二句" },
    )
    const after = reduceFlow(before, { type: "replan" })
    expect(after.messages).toEqual([])
    const next = reduceFlow(after, { type: "say", skill: planSkill, text: "重新开始" })
    expect(last(next).seq).toBe(3)
  })
})

describe("行为 3：plan_event 映射", () => {
  it("job_queued / job_resumed 追加「开始拆分集」并切到拆分集步骤", () => {
    for (const event of ["job_queued", "job_resumed"]) {
      const state = reduceFlow(initialFlowState, { type: "plan_event", event, data: planData() })
      expect(state.phase).toBe("running")
      expect(state.step).toBe("plan_episodes")
      expect(state.messages).toHaveLength(1)
      expect(last(state)).toMatchObject({
        skill: planSkill,
        kind: "skill",
        text: "开始拆分集",
      })
    }
  })

  it("progress 三个 stage 各追加一条人话（kind=progress）", () => {
    const cases: Array<[string, string]> = [
      ["source_indexing", "正在把原著按章节排队"],
      ["request", "正在让模型读这一批原著"],
      ["validating", "正在核对每一集都对应到原文"],
    ]
    for (const [stage, text] of cases) {
      const state = reduceFlow(initialFlowState, {
        type: "plan_event",
        event: "progress",
        data: planData({ stage }),
      })
      expect(state.messages).toHaveLength(1)
      expect(last(state)).toMatchObject({ skill: planSkill, kind: "progress", text })
      expect(state.phase).toBe("running")
      expect(state.step).toBe("plan_episodes")
    }
  })

  it("progress 遇到表外 stage 不追加消息、不改变状态", () => {
    const state = run({ type: "say", skill: planSkill, text: "占位" })
    const next = reduceFlow(state, {
      type: "plan_event",
      event: "progress",
      data: planData({ stage: "model_error" }),
    })
    expect(next).toBe(state)
  })

  it("episode_preview 追加 episode 消息并同步进 episodes（按 ep 升序）", () => {
    const state = run(
      {
        type: "plan_event",
        event: "episode_preview",
        data: planData({ episode: planItem({ ep: 2, title: "第二集" }) }),
      },
      {
        type: "plan_event",
        event: "episode_preview",
        data: planData({ episode: planItem({ ep: 1, title: "第一集" }) }),
      },
    )
    expect(state.episodes.map((episode) => episode.ep)).toEqual([1, 2])
    expect(state.episodes[0].title).toBe("第一集")
    expect(state.episodes[1].title).toBe("第二集")
    expect(last(state)).toMatchObject({ skill: planSkill, kind: "episode" })
    expect(last(state).episode?.ep).toBe(1)
  })

  it("episode_preview 同 ep 后到覆盖先到", () => {
    const state = run(
      {
        type: "plan_event",
        event: "episode_preview",
        data: planData({ episode: planItem({ ep: 2, title: "旧标题" }) }),
      },
      {
        type: "plan_event",
        event: "episode_preview",
        data: planData({ episode: planItem({ ep: 2, title: "新标题" }) }),
      },
    )
    expect(state.episodes).toHaveLength(1)
    expect(state.episodes[0].title).toBe("新标题")
  })

  it("episode_preview 报文不合法（ep=0）时不追加", () => {
    const state = run({ type: "say", skill: planSkill, text: "占位" })
    const next = reduceFlow(state, {
      type: "plan_event",
      event: "episode_preview",
      data: planData({ episode: planItem({ ep: 0 }) }),
    })
    expect(next).toBe(state)
  })

  it("batch_completed 完整字段给出第 X/Y 批与已拆出集数", () => {
    const state = reduceFlow(initialFlowState, {
      type: "plan_event",
      event: "batch_completed",
      data: planData({ batch_index: 2, batch_total: 5, completed_episodes: 12 }),
    })
    expect(last(state)).toMatchObject({
      skill: planSkill,
      kind: "progress",
      text: "第 2/5 批完成，目前已拆出 12 集",
    })
  })

  it("batch_completed 缺批次字段时退化为「已拆出 N 集」", () => {
    const state = reduceFlow(initialFlowState, {
      type: "plan_event",
      event: "batch_completed",
      data: { stage: "request", completed_episodes: 7 },
    })
    expect(last(state).text).toBe("已拆出 7 集")
  })

  it("batch_completed 无任何可用字段时不追加", () => {
    const state = run({ type: "say", skill: planSkill, text: "占位" })
    const next = reduceFlow(state, {
      type: "plan_event",
      event: "batch_completed",
      data: { stage: "request" },
    })
    expect(next).toBe(state)
  })

  it("job_failed 切到 failed 并写入一句人话", () => {
    const state = reduceFlow(initialFlowState, {
      type: "plan_event",
      event: "job_failed",
      data: planData({ stage: "validating", error: "backend exploded" }),
    })
    expect(state.phase).toBe("failed")
    expect(state.error).toBe("拆分集没成功，原文没有被改动")
    // 后端原始报错不得泄进面向用户的字段
    expect(state.error).not.toContain("backend exploded")
  })

  it("job_cancelled / job_interrupted 都归到 cancelled", () => {
    for (const event of ["job_cancelled", "job_interrupted"]) {
      const state = reduceFlow(initialFlowState, { type: "plan_event", event, data: planData() })
      expect(state.phase).toBe("cancelled")
    }
  })

  it("后端中断 / 取消任务同样收回进行中标记：不能留一集永远「生成中」", () => {
    const running = run(
      { type: "start", step: "write_script" },
      { type: "episode_started", ep: 1 },
      { type: "storyboard_started", ep: 2 },
    )
    // 服务重启把任务打断后，前端不会再收到该轮的结算帧：
    // 标记不随这次收尾收回，画布与「停止生成」就再也没有释放机会
    for (const event of ["job_cancelled", "job_interrupted"]) {
      const state = reduceFlow(running, { type: "plan_event", event, data: planData() })
      expect(state.phase).toBe("cancelled")
      expect(state.scriptStatus).toEqual({})
      expect(state.storyboardStatus).toEqual({})
    }
  })

  it("未知 plan 事件不改变状态（同一引用、不抛错）", () => {
    const state = run({ type: "say", skill: planSkill, text: "占位" })
    expect(reduceFlow(state, { type: "plan_event", event: "mystery_event", data: {} })).toBe(state)
  })
})

describe("④ plan_saved 全量覆盖", () => {
  /**
   * 一集的最小合法计划（A 组用）：capacity_hint 由入参决定。
   * 不传 key 就是「后端没给容量说明」，传什么就必须按什么判断——
   * 前端不能自己按字数反推集数。
   */
  function singleEpisodePlan(overrides: Record<string, unknown> = {}): Record<string, unknown> {
    return {
      schema_version: 1,
      plan_id: "plan-capacity",
      revision: 1,
      status: "ready",
      episode_count: 1,
      episodes: [planItem({ ep: 1, target_seconds: 60 })],
      ...overrides,
    }
  }

  /** 喂一份 plan_saved，取回追加的那条分集文案 */
  function planSavedTextOf(rawPlan: Record<string, unknown>): string {
    const state = reduceFlow(initialFlowState, {
      type: "plan_event",
      event: "plan_saved",
      data: { plan: rawPlan },
    })
    return last(state).text
  }

  // 后端 capacity_hint.basis 的原文口径（容量退场后，后端也不再写「容量建议」）
  const CAPACITY_BASIS = "原文 2626 字"

  it("capacity_hint 完整时补上原文事实（字数直取后端，不再给集数结论）", () => {
    const text = planSavedTextOf(
      singleEpisodePlan({
        capacity_hint: {
          basis: CAPACITY_BASIS,
          total_source_chars: 2626,
          recommended: 1,
          // 单集标称秒数即便给了，也不许拿来估算「约几集」
          seconds_per_episode: 90,
        },
      }),
    )

    // 逐字相等：基础句 + 后端给出的原文字数；容量不是集数判据，故没有建议集数
    expect(text).toBe("分集已经拆好，共 1 集。原文 2626 字。")
    expect(text).not.toContain("容量")
    expect(text).not.toContain("建议")
    expect(text).not.toContain("秒")
    expect(text).not.toContain("约")
  })

  it("没有 capacity_hint 时只保留基础句，不提原文与时长口径", () => {
    const text = planSavedTextOf(singleEpisodePlan())

    expect(text).toBe("分集已经拆好，共 1 集")
    // 无容量依据时不得出现任何「原文 N 字 / 60 秒」的字样，也不得凭集数编一句
    expect(text).not.toContain("原文")
    expect(text).not.toContain("60 秒")
    expect(text).not.toContain("约")
  })

  it("recommended / seconds_per_episode 全缺也照报原文字数（集数不由容量决定）", () => {
    // 原保护意图（「按 60 秒一集估算」「容量建议约 N 集」）已随容量退场：
    // 现在只保留客观字数，前端既不按秒数反推，也不给任何建议集数
    const text = planSavedTextOf(
      singleEpisodePlan({
        capacity_hint: {
          basis: CAPACITY_BASIS,
          total_source_chars: 2626,
        },
      }),
    )

    expect(text).toBe("分集已经拆好，共 1 集。原文 2626 字。")
    expect(text).not.toContain("秒")
    expect(text).not.toContain("容量")
  })

  it("计划顶层 target_seconds 不再被用来反推集数（旧 60 秒项目同样只报字数）", () => {
    const text = planSavedTextOf(
      singleEpisodePlan({
        target_seconds: 60,
        capacity_hint: {
          basis: CAPACITY_BASIS,
          total_source_chars: 2626,
          recommended: 1,
        },
      }),
    )

    expect(text).toBe("分集已经拆好，共 1 集。原文 2626 字。")
    expect(text).not.toContain("60 秒")
    expect(text).not.toContain("按 60 秒一集")
  })

  it("basis 为空串或纯空白视为无效：即便字数与集数合法也只留基础句", () => {
    for (const basis of ["", "   ", "\n\t "]) {
      const text = planSavedTextOf(
        singleEpisodePlan({
          capacity_hint: { basis, total_source_chars: 2626, recommended: 1 },
        }),
      )

      // basis 是「后端确实带了原文口径」的唯一凭据：它空着就说明这句事实没出处
      expect(text).toBe("分集已经拆好，共 1 集")
      expect(text).not.toContain("原文")
    }
  })

  it("total_source_chars 缺失 / 为 0 / 为负数时只留基础句（不编「原文 0 字」）", () => {
    const invalidHints: Record<string, unknown>[] = [
      // 字数字段缺失：有 basis 也拼不出这句事实
      { basis: CAPACITY_BASIS, recommended: 1 },
      // 0 字不是可用的事实
      { basis: CAPACITY_BASIS, total_source_chars: 0, recommended: 1 },
      // 负数既不是字数
      { basis: CAPACITY_BASIS, total_source_chars: -5, recommended: 1 },
    ]

    for (const capacity_hint of invalidHints) {
      const text = planSavedTextOf(singleEpisodePlan({ capacity_hint }))
      expect(text).toBe("分集已经拆好，共 1 集")
      expect(text).not.toContain("原文")
      expect(text).not.toContain("0 字")
    }
  })

  it("recommended 缺失 / 为 0 / 非法不影响客观字数（它只服务旧的容量口径）", () => {
    const hints: Record<string, unknown>[] = [
      { basis: CAPACITY_BASIS, total_source_chars: 2626 },
      { basis: CAPACITY_BASIS, total_source_chars: 2626, recommended: 0 },
      { basis: CAPACITY_BASIS, total_source_chars: 2626, recommended: "1" },
      { basis: CAPACITY_BASIS, total_source_chars: 2626, recommended: -1 },
    ]

    for (const capacity_hint of hints) {
      const text = planSavedTextOf(singleEpisodePlan({ capacity_hint }))
      // 字数合法就照报；建议集数不再参与文案，所以也不会冒出「约 0 集」
      expect(text).toBe("分集已经拆好，共 1 集。原文 2626 字。")
      expect(text).not.toContain("约 0 集")
      expect(text).not.toContain("容量")
    }
  })

  it("capacity_hint 里塞字符串 / 非对象视为无效：前端不自算、不编造", () => {
    const bogusHints: unknown[] = [
      // 字数字段是字符串：不转换、不 parseInt
      { basis: CAPACITY_BASIS, total_source_chars: "2626", recommended: 1 },
      // 整个 capacity_hint 不是对象
      "2626/1",
      [2626, 1],
      null,
    ]

    for (const capacity_hint of bogusHints) {
      const text = planSavedTextOf(singleEpisodePlan({ capacity_hint }))
      expect(text).toBe("分集已经拆好，共 1 集")
      expect(text).not.toContain("原文")
      expect(text).not.toContain("约")
    }
  })

  it("用 plan.episodes 全量覆盖已收到的预览，episodeCount 等于数组长度", () => {
    const before = run(
      {
        type: "plan_event",
        event: "episode_preview",
        data: planData({ episode: planItem({ ep: 9, title: "旧预览" }) }),
      },
      { type: "say", skill: planSkill, text: "占位" },
    )
    expect(before.episodes.map((episode) => episode.ep)).toEqual([9])

    const state = reduceFlow(before, { type: "plan_event", event: "plan_saved", data: { plan: plan() } })
    expect(state.plan?.planId).toBe("plan-abc")
    expect(state.plan?.revision).toBe(3)
    expect(state.episodes.map((episode) => episode.ep)).toEqual([1, 2])
    expect(state.plan?.episodeCount).toBe(state.episodes.length)
    // 后端 episode_count=999 不得被采信
    expect(state.plan?.episodeCount).toBe(2)
    expect(last(state).text).toBe("分集已经拆好，共 2 集")
  })

  it("plan 不合法时整体不采纳（不写半份计划）", () => {
    const before = run({ type: "say", skill: planSkill, text: "占位" })
    for (const bad of [
      { plan: null },
      { plan: { revision: 1, episodes: [] } },
      { plan: { plan_id: "p", episodes: [] } },
      { plan: { plan_id: "p", revision: 1, episodes: "nope" } },
      { plan: plan([planItem({ ep: 0 })]) },
    ]) {
      expect(reduceFlow(before, { type: "plan_event", event: "plan_saved", data: bad })).toBe(before)
    }
  })
})

describe("行为 4：script_event 映射", () => {
  it("progress 四个 stage 各追加一条人话，并切到写剧本步骤", () => {
    const cases: Array<[string, string]> = [
      ["request", "正在把这一集的原文交给写作模型"],
      ["model_request", "模型正在思考"],
      ["model_response", "模型正在往下写"],
      ["validating", "正在检查剧本有没有漏掉的原文"],
    ]
    for (const [stage, text] of cases) {
      const state = reduceFlow(initialFlowState, {
        type: "script_event",
        event: "progress",
        data: { stage, message: "backend wording" },
      })
      expect(state.messages).toHaveLength(1)
      expect(last(state)).toMatchObject({ skill: scriptSkill, kind: "progress", text })
      expect(last(state).text).not.toBe("backend wording")
      expect(state.phase).toBe("running")
      expect(state.step).toBe("write_script")
    }
  })

  it("progress 遇到表外 stage 不改变状态；script_draft（画风锁提示）追加一条人话", () => {
    const state = run({ type: "say", skill: scriptSkill, text: "占位" })
    const untouched = reduceFlow(state, {
      type: "script_event",
      event: "progress",
      data: { stage: "not_in_table", message: "..." },
    })
    expect(untouched).toBe(state)
    // 画风锁提示：后端给好人话（stage=script_draft），直接展示
    const noted = reduceFlow(state, {
      type: "script_event",
      event: "progress",
      data: { stage: "script_draft", message: "画风已锁定为「K01」，本次沿用" },
    })
    expect(last(noted)).toMatchObject({ skill: scriptSkill, kind: "progress", text: "画风已锁定为「K01」，本次沿用" })
    expect(noted.phase).toBe("running")
    expect(noted.step).toBe("write_script")
    // 不代表模型已响应：请求状态不因此推进
    expect(noted.request).toBe(state.request)
  })

  it("自愈 / 校验回喂 / 出处台账的过程播报放行，不再被白名单吞掉", () => {
    const cases: Array<[string, string]> = [
      ["model_retry", "模型这一版格式有点问题，正在自动重出（第 1 次），这一轮不会中断"],
      ["repairing", "模型这一版没通过检查，正在自动修正第 1 轮，这一轮不会中断"],
      ["annotating", "出处台账有 4 处没对上，系统已自动补齐，剧本正文一个字没改"],
    ]
    for (const [stage, message] of cases) {
      const state = reduceFlow(initialFlowState, {
        type: "script_event",
        event: "progress",
        data: { stage, message },
      })
      expect(state.messages).toHaveLength(1)
      expect(last(state)).toMatchObject({ skill: scriptSkill, kind: "progress", text: message })
      expect(state.phase).toBe("running")
    }
  })

  it("done 只追加「第一集剧本写好了」，不改 phase", () => {
    const running = run({ type: "start", step: "write_script" })
    const state = reduceFlow(running, { type: "script_event", event: "done", data: { stage: "done" } })
    expect(state.phase).toBe("running")
    expect(last(state)).toMatchObject({
      skill: scriptSkill,
      kind: "text",
      text: "第一集剧本写好了",
    })
  })

  it("done 额外写入终态说明「已写完」，日志不再停在「模型正在思考」", () => {
    const running = run({ type: "start", step: "write_script" })
    const state = reduceFlow(running, {
      type: "script_event",
      event: "done",
      data: { stage: "done" },
    })
    // 终态说明必须进运行说明区（kind=progress），不能像正文收尾句那样藏进折叠体；
    // 正文收尾句仍放最后，保持既有 last() 契约不变。
    const tail = state.messages.slice(-2)
    expect(tail[0]).toMatchObject({
      skill: scriptSkill,
      kind: "progress",
      text: SCRIPT_DONE_NOTE,
    })
    expect(tail[1]).toMatchObject({ skill: scriptSkill, kind: "text", text: "第一集剧本写好了" })
    expect(SCRIPT_DONE_NOTE).toBe("已写完")
  })

  it("error 切到 failed，error 取 data.error", () => {
    const state = reduceFlow(initialFlowState, {
      type: "script_event",
      event: "error",
      data: { stage: "validating", error: "第 3 段漏了原文" },
    })
    expect(state.phase).toBe("failed")
    expect(state.error).toBe("第 3 段漏了原文")
    expect(last(state)).toMatchObject({ kind: "error", text: "第 3 段漏了原文" })
  })

  it("error 缺 data.error 时回退「写剧本没成功」", () => {
    const state = reduceFlow(initialFlowState, {
      type: "script_event",
      event: "error",
      data: { stage: "script_draft" },
    })
    expect(state.error).toBe("写剧本没成功")
    expect(last(state).kind).toBe("error")
  })

  it("未知 script 事件不改变状态（同一引用、不抛错）", () => {
    const state = run({ type: "say", skill: scriptSkill, text: "占位" })
    expect(reduceFlow(state, { type: "script_event", event: "mystery_event", data: {} })).toBe(state)
  })
})

describe("③ log 增量累加与 preview 去重", () => {
  it("连续 log 增量合并进同一条正文消息，scriptChars 累加、seq 不变", () => {
    const state = run(
      { type: "script_event", event: "log", data: { stage: "script_draft", kind: "llm_output", text: "雨夜，" } },
      { type: "script_event", event: "log", data: { stage: "script_draft", kind: "llm_output", text: "门被推开。" } },
    )
    expect(state.messages).toHaveLength(1)
    expect(state.messages[0].kind).toBe("text")
    expect(state.messages[0].text).toBe("雨夜，门被推开。")
    // 合并不推进序号：打字效果从游标续写，折叠状态不因追加而重置
    expect(state.messages[0].seq).toBe(1)
    expect(state.scriptChars).toBe(3 + 5)
    expect(state.phase).toBe("running")
    expect(state.step).toBe("write_script")
  })

  it("场景卡夹在正文中间时正文另起一条，场景卡不被拼接", () => {
    const scene = { stage: "script_draft", kind: "script_scene", index: 1, text: "【场景】民政局门口 · 日 · 内" }
    const state = run(
      { type: "script_event", event: "log", data: { stage: "script_draft", kind: "llm_output", text: "雨夜，" } },
      { type: "script_event", event: "preview", data: scene },
      { type: "script_event", event: "log", data: { stage: "script_draft", kind: "llm_output", text: "门被推开。" } },
    )
    expect(state.messages.map((message) => message.text)).toEqual([
      "雨夜，",
      "【场景】民政局门口 · 日 · 内",
      "门被推开。",
    ])
    // 场景卡带独立标记，前后两段正文都是干净的普通消息
    expect(state.messages.map((message) => message.scene)).toEqual([undefined, true, undefined])
  })

  it("thinking 打断正文后，log 不并入思考块（只认最后一条正文）", () => {
    const state = run(
      { type: "script_event", event: "log", data: { stage: "script_draft", kind: "llm_output", text: "雨夜，" } },
      { type: "script_event", event: "thinking", data: { stage: "script_draft", text: "再想想下一句。" } },
      { type: "script_event", event: "log", data: { stage: "script_draft", kind: "llm_output", text: "门被推开。" } },
    )
    expect(state.messages.map((message) => message.kind)).toEqual(["text", "thinking", "text"])
    expect(state.messages.map((message) => message.text)).toEqual(["雨夜，", "再想想下一句。", "门被推开。"])
  })

  it("首段增量把 waiting 转成 streaming；后续合并不反复改写请求状态", () => {
    const started = { stage: "script_draft", skill: "drama-writer", label: "写剧本" }
    const waiting = run(
      { type: "script_event", event: "request_started", data: started },
      { type: "script_event", event: "log", data: { stage: "script_draft", kind: "llm_output", text: "雨夜，" } },
    )
    expect(waiting.request).toEqual({ status: "streaming", elapsedMs: null })
    // 已经是 streaming：合并第二段增量时保持同一引用，不触发多余的重渲染
    const again = reduceFlow(
      waiting,
      { type: "script_event", event: "log", data: { stage: "script_draft", kind: "llm_output", text: "门被推开。" } },
    )
    expect(again.request).toBe(waiting.request)
    expect(again.messages).toHaveLength(1)
    expect(again.messages[0].text).toBe("雨夜，门被推开。")
  })

  it("log 的 stage 不是 script_draft 时不追加（不伪造增量的来源）", () => {
    const state = run({ type: "say", skill: scriptSkill, text: "占位" })
    const next = reduceFlow(state, {
      type: "script_event",
      event: "log",
      data: { stage: "validating", text: "不应被当成正文" },
    })
    expect(next).toBe(state)
  })

  it("相同 preview 文本连续重复只保留一条", () => {
    const scene = { stage: "script_draft", kind: "script_scene", index: 1, text: "门被推开，雨声骤停。" }
    const state = run(
      { type: "script_event", event: "preview", data: scene },
      { type: "script_event", event: "preview", data: scene },
      { type: "script_event", event: "preview", data: { ...scene, text: "他抬头看向门口。" } },
      { type: "script_event", event: "preview", data: scene },
    )
    expect(state.messages.map((message) => message.text)).toEqual([
      "门被推开，雨声骤停。",
      "他抬头看向门口。",
      "门被推开，雨声骤停。",
    ])
  })

  it("preview 的 kind 不是 script_scene 时忽略", () => {
    const state = run({ type: "say", skill: scriptSkill, text: "占位" })
    const next = reduceFlow(state, {
      type: "script_event",
      event: "preview",
      data: { stage: "script_draft", kind: "other", text: "不该出现" },
    })
    expect(next).toBe(state)
  })

  it("script_delta 额外补记字数，非法值不改变状态", () => {
    const state = run({ type: "script_delta", chars: 120 })
    expect(state.scriptChars).toBe(120)
    const unchanged = run({ type: "script_delta", chars: 0 }, { type: "script_delta", chars: -5 })
    expect(unchanged.scriptChars).toBe(0)
  })
})

describe("行为 5：finished / failed / cancelled / replan", () => {
  it("finished 进入唯一确认态并清掉旧错误", () => {
    const failed = run(
      { type: "failed", message: "上一次没成功" },
      { type: "finished" },
    )
    expect(failed.phase).toBe("awaiting_confirm")
    expect(failed.error).toBe("")
  })

  it("failed 写入调用方给的一句人话", () => {
    const state = reduceFlow(initialFlowState, { type: "failed", message: "网络断了，请重试" })
    expect(state.phase).toBe("failed")
    expect(state.error).toBe("网络断了，请重试")
  })

  it("cancelled 只改阶段", () => {
    const state = run({ type: "start", step: "plan_episodes" }, { type: "cancelled" })
    expect(state.phase).toBe("cancelled")
    expect(state.step).toBe("plan_episodes")
  })

  it("cancelled 收回仍在写的集：改编剧本不会停在流式画布上", () => {
    const running = run(
      { type: "start", step: "write_script" },
      { type: "episode_done", ep: 1 },
      { type: "episode_started", ep: 2 },
      { type: "episode_failed", ep: 3, issues: ["第 3 集还没审核"] },
    )
    expect(running.scriptStatus[2]).toBe("running")

    const cancelled = reduceFlow(running, { type: "cancelled" })
    // 进行中那集回到「没记录＝还没写」；已写成与已失败的集不受影响
    expect(cancelled.scriptStatus[2]).toBeUndefined()
    expect(cancelled.scriptStatus).toEqual({ 1: "done", 3: "failed" })
  })

  it("cancelled 在没有进行中的集时不重排 scriptStatus（同一引用）", () => {
    const done = run({ type: "episode_done", ep: 1 })
    expect(reduceFlow(done, { type: "cancelled" }).scriptStatus).toBe(done.scriptStatus)
  })

  it("cancelled 收回分镜进行中标记，且多集同时挂着时一并收回", () => {
    const running = run(
      { type: "start", step: "storyboard" },
      { type: "storyboard_started", ep: 1 },
      { type: "storyboard_started", ep: 2 },
      { type: "storyboard_done", ep: 3 },
    )
    expect(running.storyboardStatus[1]).toBe("running")
    expect(running.storyboardStatus[2]).toBe("running")

    const cancelled = reduceFlow(running, { type: "cancelled" })
    // 旧口径按 find-first 只 reset 第一集，第 2 集会永远显示「正在出分镜」
    expect(cancelled.storyboardStatus).toEqual({ 3: "done" })
  })

  it("链级 finished / failed 同样不留悬挂的进行中标记", () => {
    const running = run(
      { type: "start", step: "write_script" },
      { type: "episode_started", ep: 1 },
      { type: "storyboard_started", ep: 2 },
    )

    expect(reduceFlow(running, { type: "finished" }).scriptStatus).toEqual({})
    expect(reduceFlow(running, { type: "finished" }).storyboardStatus).toEqual({})

    const failed = reduceFlow(running, { type: "failed", message: "上游炸了" })
    expect(failed.scriptStatus).toEqual({})
    expect(failed.storyboardStatus).toEqual({})
    // 失败原因不能被收尾动作吃掉
    expect(failed.error).toBe("上游炸了")
  })

  it("cancelled 收回旧的失败文案：已停止不该继续显示上一条报错", () => {
    const failed = run({ type: "failed", message: "上一轮的报错" })
    const cancelled = reduceFlow(failed, { type: "cancelled" })
    expect(cancelled.phase).toBe("cancelled")
    expect(cancelled.error).toBe("")
  })

  it("episode_reset 是幂等的：重复收回同一集不改变状态", () => {
    const once = reduceFlow(run({ type: "episode_started", ep: 1 }), { type: "episode_reset", ep: 1 })
    expect(reduceFlow(once, { type: "episode_reset", ep: 1 })).toBe(once)
  })

  it("replan 清空集列表 / 计划 / 字数，回到 idle", () => {
    const before = run(
      { type: "start", step: "write_script" },
      { type: "plan_event", event: "plan_saved", data: { plan: plan() } },
      { type: "script_event", event: "log", data: { stage: "script_draft", text: "正文" } },
    )
    expect(before.plan).not.toBeNull()
    expect(before.scriptChars).toBe(2)

    const after = reduceFlow(before, { type: "replan" })
    expect(after.phase).toBe("idle")
    expect(after.step).toBeNull()
    expect(after.messages).toEqual([])
    expect(after.episodes).toEqual([])
    expect(after.plan).toBeNull()
    expect(after.scriptChars).toBe(0)
    expect(after.error).toBe("")
  })
})

describe("行为 6 / start：say 追加本地说明句", () => {
  it("say 默认 kind=text，可显式指定 progress", () => {
    const state = run(
      { type: "say", skill: FLOW_SKILLS.planner_read, text: "正在读原著章节…" },
      { type: "say", skill: FLOW_SKILLS.planner_read, text: "已经把原著读完了", kind: "progress" },
    )
    expect(state.messages[0]).toMatchObject({
      kind: "text",
      text: "正在读原著章节…",
      skill: FLOW_SKILLS.planner_read,
    })
    expect(state.messages[1].kind).toBe("progress")
    // say 不擅自改阶段
    expect(state.phase).toBe("idle")
  })

  it("start 把阶段切到 running 并记录当前步骤", () => {
    for (const step of ["read_source", "plan_episodes", "write_script"] as const) {
      const state = reduceFlow(initialFlowState, { type: "start", step })
      expect(state.phase).toBe("running")
      expect(state.step).toBe(step)
    }
  })
})

describe("⑥ humanProgress 文案表与内部词隔离", () => {
  const INTERNAL_WORDS = ["温度", "输入", "输出", "流式", "SSE", "门禁"]

  const cases: Array<[string, Record<string, unknown>, string]> = [
    ["progress", { stage: "source_indexing" }, "正在把原著按章节排队"],
    ["progress", planData({ stage: "request" }), "正在让模型读这一批原著"],
    ["progress", planData({ stage: "validating" }), "正在核对每一集都对应到原文"],
    ["progress", { stage: "request" }, "正在把这一集的原文交给写作模型"],
    ["progress", { stage: "model_request" }, "模型正在思考"],
    ["progress", { stage: "model_response" }, "模型正在往下写"],
    ["progress", { stage: "validating" }, "正在检查剧本有没有漏掉的原文"],
    ["job_failed", planData({ stage: "validating" }), "拆分集没成功，原文没有被改动"],
    ["error", { stage: "script_draft" }, "写剧本没成功，已经写好的内容没有被删除"],
  ]

  it("9 条固定文案逐字一致", () => {
    for (const [event, data, expected] of cases) {
      expect(humanProgress(event, data)).toBe(expected)
    }
  })

  it("所有输出都不含内部词", () => {
    const outputs = cases.map(([event, data]) => humanProgress(event, data))
    // 表外事件返回空串，也要一并检查
    outputs.push(humanProgress("progress", { stage: "model_error" }))
    outputs.push(humanProgress("unknown_event", {}))
    for (const text of outputs) {
      for (const word of INTERNAL_WORDS) {
        expect(text).not.toContain(word)
      }
    }
  })

  it("表外事件 / 缺 stage 返回空串（调用方据此不追加消息）", () => {
    expect(humanProgress("progress", {})).toBe("")
    expect(humanProgress("progress", { stage: "model_error" })).toBe("")
    expect(humanProgress("something_else", {})).toBe("")
  })

  it("模型自动重出时播报人话，不让用户以为这一轮断了", () => {
    const message = "模型这一版格式有点问题，正在自动重出（第 1 次），这一轮不会中断"
    expect(humanProgress("progress", { stage: "model_retry", message })).toBe(message)
    expect(humanProgress("progress", { stage: "model_retry" })).toBe("")
  })

  it("分集卡自动修正轮播报人话，不弹错误", () => {
    const message = "模型这一版分集卡没通过检查，正在自动修正第 2 轮（把问题交回模型改），这一轮不会中断"
    expect(humanProgress("progress", { stage: "repairing", message })).toBe(message)
    expect(humanProgress("progress", { stage: "repairing" })).toBe("")
  })

  it("出处台账阶段播报人话，不再静默到最后一刻弹失败", () => {
    const message = "出处台账第 1 轮修正：有几处出处对不上，正在把清单交回模型改，这一轮不会中断"
    expect(humanProgress("progress", { stage: "annotating", message })).toBe(message)
    expect(humanProgress("progress", { stage: "annotating" })).toBe("")
  })
})

describe("逐条校验错误翻译成人话（2026-11-12 用户现场）", () => {
  const RAW = [
    "第 1 场第 18 个节拍的 source_refs 无法回指 source_map",
    "第 2 场第 11 个节拍的 source_refs 无法回指 source_map",
    "第 2 场第 12 个节拍的 source_refs 无法回指 source_map",
    "第 2 场第 13 个节拍的 source_refs 无法回指 source_map",
  ]

  it("同类技术错误合并成一行并带数量，不出现内部字段名", () => {
    const lines = friendlyIssues(RAW)
    expect(lines).toHaveLength(1)
    expect(lines[0]).toContain("4 处")
    expect(lines[0]).toContain("原文出处")
    for (const word of ["source_refs", "source_map", "无法回指"]) {
      expect(lines[0]).not.toContain(word)
    }
  })

  it("不同类别分行，未识别的错误不编造、只报数量", () => {
    const lines = friendlyIssues([
      ...RAW.slice(0, 1),
      "source_map S3 的 quote 不在当前原文中",
      "缺少 characters",
      "   ",
    ])
    expect(lines).toHaveLength(3)
    expect(lines[0]).toContain("原文出处")
    expect(lines.some((line) => line.includes("引文"))).toBe(true)
    expect(lines.some((line) => line.includes("角色清单"))).toBe(true)
    expect(friendlyIssues(["backend exploded"])).toEqual(["还有 1 处自动校对没通过"])
  })

  it("最多 3 行；空输入返回空数组", () => {
    expect(friendlyIssues([])).toEqual([])
    expect(friendlyIssues(["", "  "])).toEqual([])
    expect(friendlyIssues(RAW.concat([
      "quote 不在当前原文中", "缺少 characters", "hook 缺少 question", "第 1 场没有动作或对白",
    ])).length).toBeLessThanOrEqual(3)
  })

  it("原始技术错误仍可由 issueTextOf 完整带出，供折叠区排查", () => {
    expect(issueTextOf("写剧本没成功", RAW)).toContain("source_refs 无法回指 source_map")
  })
})

describe("⑦ segmentsFor 边界", () => {
  const numbers: StyleNumbers = { segment_seconds: [4, 8] }

  it("null 输入返回 null", () => {
    expect(segmentsFor(null, numbers)).toBeNull()
    expect(segmentsFor(85, null)).toBeNull()
    expect(segmentsFor(null, null)).toBeNull()
  })

  it("区间非正数或倒置返回 null", () => {
    expect(segmentsFor(85, { segment_seconds: [0, 0] })).toBeNull()
    expect(segmentsFor(85, { segment_seconds: [4, 0] })).toBeNull()
    expect(segmentsFor(85, { segment_seconds: [-4, -2] })).toBeNull()
  })

  it("秒数非正数或脏数据返回 null", () => {
    expect(segmentsFor(0, numbers)).toBeNull()
    expect(segmentsFor(-10, numbers)).toBeNull()
    expect(segmentsFor(85, { segment_seconds: "4-8" } as unknown as StyleNumbers)).toBeNull()
  })

  it("极小值夹到 1，极大值夹到 99", () => {
    expect(segmentsFor(1, numbers)).toBe(1)
    expect(segmentsFor(0.5, numbers)).toBe(1)
    expect(segmentsFor(100000, numbers)).toBe(99)
  })

  it("常规值按中位数四舍五入", () => {
    // mid = 6：12 秒 → 2 段；8 秒 → 1 段；9 秒 → 2 段（1.5 向上）
    expect(segmentsFor(12, numbers)).toBe(2)
    expect(segmentsFor(8, numbers)).toBe(1)
    expect(segmentsFor(9, numbers)).toBe(2)
  })
})

describe("episodeOf / planSummaryOf 解析契约", () => {
  it("episodeOf 的 seconds 只认折算 estimated_seconds，缺失为 null（不兜底目标时长）", () => {
    expect(episodeOf(planItem({ estimated_seconds: 95 }), null)?.seconds).toBe(95)
    expect(episodeOf(planItem(), null)?.seconds).toBeNull()
  })

  it("episodeOf 的 chapters 取 source_spans 并升序去重", () => {
    expect(episodeOf(planItem(), null)?.chapters).toEqual([1, 3])
  })

  it("章→集只认 source_spans：一章多集按集号升序、多章一集可同时命中", () => {
    const summary = planSummaryOf(plan([
      planItem({ ep: 2, source_spans: [{ chapter: 1, start_line: 1, end_line: 10 }] }),
      planItem({ ep: 1, source_spans: [{ chapter: 1, start_line: 11, end_line: 20 }] }),
      planItem({ ep: 3, source_spans: [{ chapter: 2, start_line: 1, end_line: 10 }] }),
      planItem({ ep: 4, source_spans: [{ chapter: 2, start_line: 11, end_line: 20 }] }),
    ]))
    expect(episodesForChapter(summary, 1).map((episode) => episode.ep)).toEqual([1, 2])
    expect(episodeForChapter(summary, 1)?.ep).toBe(1)
    expect(episodesForChapter(summary, 2).map((episode) => episode.ep)).toEqual([3, 4])
  })

  it("章→集绝不回退成章节号：计划缺失/未命中/脏章节都返回空", () => {
    expect(episodesForChapter(null, 3)).toEqual([])
    expect(episodesForChapter(planSummaryOf(plan()), 99)).toEqual([])
    expect(episodeForChapter(planSummaryOf(plan()), 99)).toBeNull()
    expect(episodesForChapter(planSummaryOf(plan()), "3")).toEqual([])
  })

  it("episodeOf 缺标题给空串，缺 source_spans 给空数组（不造数据）", () => {
    const parsed = episodeOf({ ep: 4, target_seconds: null }, null)
    expect(parsed).toEqual({
      ep: 4,
      title: "",
      seconds: null,
      targetSeconds: null,
      segments: null,
      chapters: [],
    })
  })

  it("episodeOf 把 target_seconds 单独存进 targetSeconds，seconds 只认折算值、缺失不兜底", () => {
    const both = episodeOf(planItem({ estimated_seconds: 95 }), null)
    expect(both?.seconds).toBe(95)
    expect(both?.targetSeconds).toBe(85)
    const onlyTarget = episodeOf(planItem(), null)
    expect(onlyTarget?.seconds).toBeNull()
    expect(onlyTarget?.targetSeconds).toBe(85)
    const none = episodeOf({ ep: 4 }, null)
    expect(none?.targetSeconds).toBeNull()
    const bad = episodeOf({ ep: 4, target_seconds: -5 }, null)
    expect(bad?.targetSeconds).toBeNull()
  })

  it("episodeOf 未被给段数来源时 segments 为 null，给了才按 segmentsFor 计算", () => {
    expect(episodeOf({ ep: 1, target_seconds: 12 }, null)?.segments).toBeNull()
    expect(episodeOf({ ep: 1, target_seconds: 12 }, { segment_seconds: [4, 8] })?.segments).toBe(2)
  })

  it("episodeOf 非法输入返回 null", () => {
    expect(episodeOf(null, null)).toBeNull()
    expect(episodeOf("episode", null)).toBeNull()
    expect(episodeOf([], null)).toBeNull()
    expect(episodeOf({ ep: 0 }, null)).toBeNull()
    expect(episodeOf({ ep: 1.6 }, null)?.ep).toBe(1) // 整数化而不是判脏：后端只发整数
    expect(episodeOf({ ep: "2" }, null)).toBeNull()
  })

  it("planSummaryOf 返回 planId / revision / 有序 episodes", () => {
    const summary = planSummaryOf(plan([planItem({ ep: 2 }), planItem({ ep: 1 })]))
    expect(summary).not.toBeNull()
    expect(summary?.planId).toBe("plan-abc")
    expect(summary?.revision).toBe(3)
    expect(summary?.episodes.map((episode) => episode.ep)).toEqual([1, 2])
    expect(summary?.episodeCount).toBe(summary?.episodes.length)
  })

  it("planSummaryOf 非法输入返回 null（绝不补字段）", () => {
    expect(planSummaryOf(undefined)).toBeNull()
    expect(planSummaryOf(null)).toBeNull()
    expect(planSummaryOf([])).toBeNull()
    expect(planSummaryOf({ plan_id: "  ", revision: 1, episodes: [] })).toBeNull()
    expect(planSummaryOf({ plan_id: "p", revision: "1", episodes: [] })).toBeNull()
    expect(planSummaryOf({ plan_id: "p", revision: 1 })).toBeNull()
    expect(planSummaryOf({ plan_id: "p", revision: 1, episodes: [null] })).toBeNull()
  })

  it("空 episodes 是合法计划（0 集），episodeCount 为 0", () => {
    const summary = planSummaryOf({ plan_id: "p", revision: 1, episodes: [] })
    expect(summary?.episodeCount).toBe(0)
    expect(summary?.episodes).toEqual([])
  })
})

describe("行为 9：请求状态与思考过程", () => {
  /** 后端分集任务流里新增的三类事件，字段名按契约逐字使用 */
  const STARTED = { skill: "drama-planner", model: "deepseek-ai/DeepSeek-R1", label: "拆分集" }

  function planEvent(event: string, data: Record<string, unknown> = {}): FlowAction {
    return { type: "plan_event", event, data }
  }

  function scriptEvent(event: string, data: Record<string, unknown> = {}): FlowAction {
    return { type: "script_event", event, data }
  }

  it("request_started 进入 waiting，且不追加消息、不改阶段", () => {
    const state = reduceFlow(initialFlowState, planEvent("request_started", STARTED))
    expect(state.request).toEqual({ status: "waiting", elapsedMs: null })
    expect(state.messages).toEqual([])
    expect(state.phase).toBe("idle")
  })

  it("分集流和剧本流都能收到 request_started", () => {
    const plan = reduceFlow(initialFlowState, planEvent("request_started", STARTED))
    const script = reduceFlow(initialFlowState, scriptEvent("request_started", STARTED))
    expect(plan.request.status).toBe("waiting")
    expect(script.request.status).toBe("waiting")
  })

  it("首条正文到达时 waiting → streaming（分集预览也算）", () => {
    const waiting = run(
      planEvent("request_started", STARTED),
      planEvent("job_queued", planData()),
    )
    // 队列事件只说明任务排上了，模型还没接手
    expect(waiting.request.status).toBe("waiting")

    const streaming = reduceFlow(
      waiting,
      planEvent("episode_preview", planData({ episode: planItem() })),
    )
    expect(streaming.request.status).toBe("streaming")
    expect(streaming.request.elapsedMs).toBeNull()
    expect(last(streaming).kind).toBe("episode")
  })

  it("剧本正文的第一段增量把 waiting 转成 streaming", () => {
    const waiting = run(
      scriptEvent("request_started", STARTED),
      scriptEvent("progress", { stage: "request" }),
    )
    // 「正在把原文交给模型」还只是请求发出，不能算已响应
    expect(waiting.request.status).toBe("waiting")

    const streaming = reduceFlow(
      waiting,
      scriptEvent("log", { stage: "script_draft", text: "雨夜，" }),
    )
    expect(streaming.request.status).toBe("streaming")
    expect(last(streaming).text).toBe("雨夜，")
  })

  it("没有 request_started 时正文照常追加，请求状态保持 idle（后端未部署新事件）", () => {
    const state = run(scriptEvent("log", { stage: "script_draft", text: "雨夜，" }))
    expect(state.request.status).toBe("idle")
    expect(state.messages.map((message) => message.kind)).toEqual(["text"])
  })

  it("相邻 thinking 合并成一条，不一片一条", () => {
    const state = run(
      planEvent("request_started", STARTED),
      planEvent("thinking", { text: "用户要我把三章拆成 60 秒一集。" }),
      planEvent("thinking", { text: "每章大约能拆两集。" }),
      planEvent("thinking", { text: "先给第一集起标题。" }),
    )
    expect(state.messages).toHaveLength(1)
    const message = last(state)
    expect(message.kind).toBe("thinking")
    expect(message.skill).toEqual(planSkill)
    expect(message.text).toBe("用户要我把三章拆成 60 秒一集。每章大约能拆两集。先给第一集起标题。")
    // 模型开始吐思考，也说明它已经响应了
    expect(state.request.status).toBe("streaming")
  })

  it("只收到思考、没收到 request_started 时不臆造请求状态", () => {
    const state = run(planEvent("thinking", { text: "先看三章。" }))
    expect(last(state).kind).toBe("thinking")
    expect(state.request.status).toBe("idle")
  })

  it("思考被正文打断后另起一条，不跨消息合并", () => {
    const state = run(
      planEvent("thinking", { text: "先想标题。" }),
      { type: "say", skill: planSkill, text: "中间的一句正文" },
      planEvent("thinking", { text: "再想时长。" }),
    )
    expect(state.messages.map((message) => message.kind)).toEqual(["thinking", "text", "thinking"])
    expect(state.messages.map((message) => message.text)).toEqual([
      "先想标题。",
      "中间的一句正文",
      "再想时长。",
    ])
  })

  it("空思考不造块（模型没给内容就不能假装有）", () => {
    const state = run({ type: "say", skill: planSkill, text: "占位" })
    expect(reduceFlow(state, planEvent("thinking", { text: "   " }))).toBe(state)
    expect(reduceFlow(state, planEvent("thinking", {}))).toBe(state)
  })

  it("合并后的单条思考不超过上限，并在末尾标注", () => {
    const chunk = "思".repeat(9000)
    const state = run(
      planEvent("thinking", { text: chunk }),
      planEvent("thinking", { text: chunk }),
      planEvent("thinking", { text: chunk }),
    )
    expect(state.messages).toHaveLength(1)
    const message = last(state)
    expect(message.text.length).toBe(FLOW_THINKING_TEXT_LIMIT + FLOW_THINKING_TRUNCATED_NOTE.length)
    expect(message.text.endsWith(FLOW_THINKING_TRUNCATED_NOTE)).toBe(true)
    // 到顶之后继续到达的思考不再增长，也不再造新对象
    expect(reduceFlow(state, planEvent("thinking", { text: "还有一句" }))).toBe(state)
  })

  it("thinking_truncated 在最后一条思考末尾补一句人话，重复到达不叠加", () => {
    const withThinking = run(planEvent("thinking", { text: "很长很长的思考" }))
    const truncated = reduceFlow(withThinking, planEvent("thinking_truncated", {}))

    expect(last(truncated).kind).toBe("thinking")
    expect(last(truncated).text).toBe(`很长很长的思考${FLOW_THINKING_TRUNCATED_NOTE}`)
    // 也保持单条，不会另起一条提示消息
    expect(truncated.messages).toHaveLength(1)
    expect(reduceFlow(truncated, planEvent("thinking_truncated", {}))).toBe(truncated)
  })

  it("没有思考块时 thinking_truncated 不凭空造一条", () => {
    const state = run({ type: "say", skill: planSkill, text: "占位" })
    expect(reduceFlow(state, planEvent("thinking_truncated", {}))).toBe(state)
  })

  it("thinking_omitted 追加到既有思考消息，重复同一事件不重复追加（幂等）", () => {
    const thinking = run(planEvent("thinking", { text: "很长很长的一段思考" }))
    const once = reduceFlow(thinking, planEvent("thinking_omitted", { omitted_chars: 120 }))

    // 仍然只有那一条思考消息：心跳不另起消息、更不另起卡片
    expect(once.messages).toHaveLength(1)
    const message = last(once)
    expect(message.kind).toBe("thinking")
    expect(message.text).toBe(`很长很长的一段思考${flowThinkingOmittedNote(120)}`)

    // 同一个 omitted_chars 重复到达：句子已在末尾，返回同一引用
    expect(reduceFlow(once, planEvent("thinking_omitted", { omitted_chars: 120 }))).toBe(once)
    // 文本里同义句只出现一次
    expect(once.messages[0]?.text.split("已省略约").length).toBe(2)
  })

  it("thinking_omitted 心跳只保留最后一次省略字数，不堆叠同义句", () => {
    const state = run(
      planEvent("thinking", { text: "想" }),
      planEvent("thinking_omitted", { omitted_chars: 120 }),
      planEvent("thinking_omitted", { omitted_chars: 480 }),
    )
    const message = last(state)
    expect(state.messages).toHaveLength(1)
    expect(message.text).toBe(`想${flowThinkingOmittedNote(480)}`)
  })

  it("没有思考块时 thinking_omitted 造一条 kind=thinking 的消息，不挂到正文上", () => {
    const state = run(
      planEvent("request_started", STARTED),
      planEvent("thinking_omitted", { omitted_chars: 64 }),
    )
    expect(state.messages).toHaveLength(1)
    expect(last(state).kind).toBe("thinking")
    expect(last(state).skill).toEqual(planSkill)
    expect(last(state).text).toBe(flowThinkingOmittedNote(64))
    // 省略事件也说明模型已响应
    expect(state.request.status).toBe("streaming")
  })

  it("thinking_omitted 不带可信字数时不改界面（不编造省略量）", () => {
    const state = run(planEvent("thinking", { text: "想" }))
    expect(reduceFlow(state, planEvent("thinking_omitted", {}))).toBe(state)
    expect(reduceFlow(state, planEvent("thinking_omitted", { omitted_chars: -1 }))).toBe(state)
  })

  it("新思考到达时摘掉上一轮省略提示，不把提示夹在新内容中间", () => {
    const omitted = run(
      planEvent("thinking", { text: "第一段" }),
      planEvent("thinking_omitted", { omitted_chars: 99 }),
    )
    const resumed = reduceFlow(omitted, planEvent("thinking", { text: "第二段" }))
    expect(last(resumed).text).toBe("第一段第二段")
  })

  it("request_finished 记录用时并进入 done", () => {
    const state = run(
      planEvent("request_started", STARTED),
      planEvent("thinking", { text: "想好了" }),
      planEvent("request_finished", { elapsed_ms: 3200, ok: true }),
    )
    expect(state.request).toEqual({ status: "done", elapsedMs: 3200 })
  })

  it("request_finished 的 ok:false 归为 failed，缺用时就是 null", () => {
    const state = reduceFlow(initialFlowState, planEvent("request_finished", { ok: false }))
    expect(state.request).toEqual({ status: "failed", elapsedMs: null })
    // 请求状态不擅自改页面阶段：失败提示仍由 job_failed / error 负责
    expect(state.phase).toBe("idle")
  })

  it("thinking 与普通消息共用 400 条上限", () => {
    let state: FlowState = initialFlowState
    for (let index = 0; index < 300; index += 1) {
      state = reduceFlow(state, planEvent("thinking", { text: `想 ${index}` }))
      state = reduceFlow(state, { type: "say", skill: planSkill, text: `写 ${index}` })
    }
    expect(state.messages).toHaveLength(FLOW_MESSAGE_LIMIT)
    expect(last(state).text).toBe("写 299")
  })

  it("没有思考事件时，消息流里一条思考块都没有", () => {
    const state = run(
      planEvent("request_started", STARTED),
      planEvent("job_queued", planData()),
      planEvent("episode_preview", planData({ episode: planItem() })),
      planEvent("progress", planData({ stage: "validating" })),
      planEvent("request_finished", { elapsed_ms: 800, ok: true }),
    )
    expect(state.messages.some((message) => message.kind === "thinking")).toBe(false)
    expect(state.request).toEqual({ status: "done", elapsedMs: 800 })
  })

  it("未知的请求类事件不改变状态（同一引用、不抛错）", () => {
    const state = run({ type: "say", skill: planSkill, text: "占位" })
    for (const action of [
      planEvent("request_progress", { elapsed_ms: 1 }),
      scriptEvent("request_progress", { elapsed_ms: 1 }),
      planEvent("thinking_delta", { text: "不该出现" }),
    ]) {
      expect(reduceFlow(state, action)).toBe(state)
    }
  })

  it("整链跑完却没收到 request_finished 时，状态条也要收尾成 done", () => {
    const streaming = run(
      planEvent("request_started", STARTED),
      planEvent("thinking", { text: "想好了" }),
    )
    expect(streaming.request.status).toBe("streaming")

    const finished = reduceFlow(streaming, { type: "finished" })
    expect(finished.request).toEqual({ status: "done", elapsedMs: null })
    expect(finished.phase).toBe("awaiting_confirm")
  })

  it("已经结束的请求不会被后来的流程失败改成「没成功」", () => {
    const done = run(
      planEvent("request_started", STARTED),
      planEvent("request_finished", { elapsed_ms: 900, ok: true }),
    )
    const failed = reduceFlow(done, { type: "failed", message: "后面的环节没成功" })
    expect(failed.request).toEqual({ status: "done", elapsedMs: 900 })
  })

  it("用户停止时请求状态回到 idle，状态条不再挂着", () => {
    const streaming = run(
      planEvent("request_started", STARTED),
      planEvent("thinking", { text: "想好了" }),
    )
    const cancelled = reduceFlow(streaming, { type: "cancelled" })
    expect(cancelled.request).toEqual({ status: "idle", elapsedMs: null })
    expect(cancelled.phase).toBe("cancelled")
  })

  it("拆分集失败时，正在输出中的请求归为 failed", () => {
    const streaming = run(
      planEvent("request_started", STARTED),
      planEvent("episode_preview", planData({ episode: planItem() })),
    )
    const failed = reduceFlow(streaming, planEvent("job_failed", planData({ stage: "validating" })))
    expect(failed.phase).toBe("failed")
    expect(failed.request.status).toBe("failed")
  })

  it("replan 把请求状态一起复位", () => {
    const before = run(
      planEvent("request_started", STARTED),
      planEvent("request_finished", { elapsed_ms: 1200, ok: true }),
    )
    expect(before.request.status).toBe("done")
    const after = reduceFlow(before, { type: "replan" })
    expect(after.request).toEqual({ status: "idle", elapsedMs: null })
  })
})

describe("行为 10：SSE 事件名归一化与阶段切换", () => {
  /** 剧本通道的 request_started：没有 sequence / at，只有 stage / skill / model / label */
  const SCRIPT_STARTED = {
    stage: "script_draft",
    skill: "drama-writer",
    model: "deepseek-ai/DeepSeek-R1",
    label: "写剧本",
  }
  /** 剧本通道的 request_finished：同样没有 sequence / at */
  const SCRIPT_FINISHED = { stage: "script_draft", elapsed_ms: 8000, ok: true }

  function planAction(event: string, data: Record<string, unknown> = {}): FlowAction {
    return { type: "plan_event", event, data }
  }

  function scriptAction(event: string, data: Record<string, unknown> = {}): FlowAction {
    return { type: "script_event", event, data }
  }

  it("分集跑完后开始写剧本，状态条从「本轮完成」回到「正在把请求发给大模型」", () => {
    const planDone = run(
      { type: "start", step: "plan_episodes" },
      planAction("request_started", { skill: "drama-planner", label: "拆分集" }),
      planAction("request_finished", { elapsed_ms: 3200, ok: true }),
    )
    expect(planDone.request).toEqual({ status: "done", elapsedMs: 3200 })

    const writing = reduceFlow(planDone, { type: "start", step: "write_script" })
    expect(writing.request).toEqual({ status: "waiting", elapsedMs: null })
    expect(writing.phase).toBe("running")
    expect(writing.step).toBe("write_script")
  })

  it("上一轮失败后开始写剧本同样回到 waiting", () => {
    const failed = run(
      { type: "start", step: "plan_episodes" },
      planAction("request_started", {}),
      planAction("request_finished", { ok: false }),
    )
    expect(failed.request.status).toBe("failed")
    expect(reduceFlow(failed, { type: "start", step: "write_script" }).request).toEqual({
      status: "waiting",
      elapsedMs: null,
    })
  })

  it("读原著阶段不重置上一轮的完成状态（本地解析不发模型请求）", () => {
    const done = run(
      { type: "start", step: "plan_episodes" },
      planAction("request_started", {}),
      planAction("request_finished", { elapsed_ms: 1200, ok: true }),
    )
    const reading = reduceFlow(done, { type: "start", step: "read_source" })
    expect(reading.request).toEqual({ status: "done", elapsedMs: 1200 })
  })

  it("done 之后再来 request_started 能回到 waiting（每阶段各自一对）", () => {
    const done = run(
      planAction("request_started", {}),
      planAction("request_finished", { elapsed_ms: 3200, ok: true }),
    )

    const next = reduceFlow(done, scriptAction("request_started", SCRIPT_STARTED))
    expect(next.request).toEqual({ status: "waiting", elapsedMs: null })

    const finished = reduceFlow(next, scriptAction("request_finished", SCRIPT_FINISHED))
    expect(finished.request).toEqual({ status: "done", elapsedMs: 8000 })
  })

  it("剧本通道的 SSE 形状没有 sequence / at，也能被正确识别", () => {
    const started = reduceFlow(initialFlowState, scriptAction("request_started", SCRIPT_STARTED))
    expect(started.request.status).toBe("waiting")

    const streaming = reduceFlow(
      started,
      scriptAction("thinking", { stage: "script_draft", text: "先写开场。" }),
    )
    expect(streaming.request.status).toBe("streaming")

    const done = reduceFlow(streaming, scriptAction("request_finished", SCRIPT_FINISHED))
    expect(done.request).toEqual({ status: "done", elapsedMs: 8000 })
  })

  it("只有 data 行、事件名写在 data.event 里时也能识别", () => {
    const data = { event: "request_started", stage: "script_draft", label: "写剧本" }
    expect(flowEventName("message", data)).toBe("request_started")
    // SSE 的 event 行优先，不因 data.event 不同而改判
    expect(flowEventName("thinking", data)).toBe("thinking")
    // 两个都没有就维持原样，交给 reducer 当未知事件放过
    expect(flowEventName("message", {})).toBe("message")
    expect(flowEventName("message", { event: "   " })).toBe("message")
  })

  it("没有 request_started 时收到 request_finished 也不崩", () => {
    const state = run({ type: "say", skill: planSkill, text: "占位" })
    const done = reduceFlow(state, scriptAction("request_finished", SCRIPT_FINISHED))
    expect(done.request).toEqual({ status: "done", elapsedMs: 8000 })
    expect(done.messages.map((message) => message.text)).toEqual(["占位"])
    expect(done.phase).toBe("idle")
  })

  it("分集 → 写剧本整条链：done → waiting → streaming → done（用新用时）", () => {
    const state = run(
      { type: "start", step: "plan_episodes" },
      planAction("request_started", { skill: "drama-planner", label: "拆分集" }),
      planAction("thinking", { text: "先看三章。" }),
      planAction("request_finished", { elapsed_ms: 3200, ok: true }),
      { type: "start", step: "write_script" },
      scriptAction("request_started", SCRIPT_STARTED),
      scriptAction("thinking", { stage: "script_draft", text: "先写开场。" }),
      scriptAction("log", { stage: "script_draft", text: "雨夜，" }),
      scriptAction("request_finished", SCRIPT_FINISHED),
    )
    expect(state.request).toEqual({ status: "done", elapsedMs: 8000 })
    expect(state.step).toBe("write_script")
    // 两个阶段的思考各自成块，不串在一起
    expect(state.messages.filter((message) => message.kind === "thinking")).toHaveLength(2)
  })
})

describe("preview helper 自检（保证上面断言基于真实形状）", () => {
  it("preview 默认值可被 FlowEpisodePreview 接受", () => {
    const value: FlowEpisodePreview = preview({ ep: 3 })
    expect(value).toEqual({
      ep: 3,
      title: "",
      seconds: null,
      targetSeconds: null,
      segments: null,
      chapters: [],
    })
  })
})
/**
 * 思考块自动收起（行为 10）。
 *
 * 组件只负责把纯函数结果接进界面，规则本身在这里用字面量消息流验证：
 * 后面出现「同技能」正文才收起、用户点过就不动、跨技能互不影响。
 */
describe("autoCollapsedThinkingSeqs：后面出现同技能正文时自动收起思考块", () => {
  function flowMessage(
    seq: number,
    kind: FlowMessage["kind"],
    skill: FlowSkill = scriptSkill,
    text = "",
  ): FlowMessage {
    return { seq, kind, skill, text }
  }

  it("后面没有正文时，思考块保持展开（空集）", () => {
    const messages: FlowMessage[] = [
      flowMessage(1, "thinking", scriptSkill, "先写开场。"),
      flowMessage(2, "progress", scriptSkill, "正在检查剧本有没有漏掉的原文"),
      flowMessage(3, "thinking", planSkill, "先看三章。"),
    ]

    expect(autoCollapsedThinkingSeqs(messages, new Set())).toEqual(new Set())
  })

  it("同技能正文出现后，前面的思考块自动收起", () => {
    const messages: FlowMessage[] = [
      flowMessage(1, "thinking", scriptSkill, "先写开场。"),
      flowMessage(2, "text", scriptSkill, "雨夜，长街。"),
    ]

    expect(autoCollapsedThinkingSeqs(messages, new Set())).toEqual(new Set([1]))
  })

  it("正文在思考块之前时不算数：只认「之后」", () => {
    const messages: FlowMessage[] = [
      flowMessage(1, "text", scriptSkill, "雨夜，长街。"),
      flowMessage(2, "thinking", scriptSkill, "补一段回忆。"),
    ]

    expect(autoCollapsedThinkingSeqs(messages, new Set())).toEqual(new Set())
  })

  it("用户手动展开后不再自动收起（userToggled 排除）", () => {
    const messages: FlowMessage[] = [
      flowMessage(1, "thinking", scriptSkill, "先写开场。"),
      flowMessage(2, "text", scriptSkill, "雨夜，长街。"),
    ]

    expect(autoCollapsedThinkingSeqs(messages, new Set([1]))).toEqual(new Set())
  })

  it("不同技能互不影响：一个技能的正文不收另一个技能的思考块", () => {
    const onlyWriterText: FlowMessage[] = [
      flowMessage(1, "thinking", planSkill, "先看三章。"),
      flowMessage(2, "text", scriptSkill, "雨夜，长街。"),
    ]
    expect(autoCollapsedThinkingSeqs(onlyWriterText, new Set())).toEqual(new Set())

    const bothHaveText: FlowMessage[] = [
      flowMessage(1, "thinking", planSkill, "先看三章。"),
      flowMessage(2, "thinking", scriptSkill, "先写开场。"),
      flowMessage(3, "text", planSkill, "分集已经拆好，共 3 集"),
      flowMessage(4, "text", scriptSkill, "雨夜，长街。"),
    ]
    expect(autoCollapsedThinkingSeqs(bothHaveText, new Set())).toEqual(new Set([1, 2]))
  })

  it("多条思考块各自判断，手动处理过的只影响自己", () => {
    const messages: FlowMessage[] = [
      flowMessage(1, "thinking", scriptSkill, "第一段思考。"),
      flowMessage(2, "text", scriptSkill, "第一段正文。"),
      flowMessage(3, "thinking", scriptSkill, "第二段思考。"),
      flowMessage(4, "text", scriptSkill, "第二段正文。"),
    ]

    expect(autoCollapsedThinkingSeqs(messages, new Set())).toEqual(new Set([1, 3]))
    // 用户只展开了第二块：第一块照常收起
    expect(autoCollapsedThinkingSeqs(messages, new Set([3]))).toEqual(new Set([1]))
  })
})
/**
 * 逐集写剧本：报错逐条原因（issues）、每集状态 reducer、连写队列纯函数。
 *
 * 对应任务 4 的三块纯逻辑：
 * A. error 事件带 issues → 消息文本每条一行「· 」前缀；没有 issues 时与现状一致；
 * B/C. episode_started / done / failed / reset / episodes_restored 的状态迁移；
 * D. nextPendingEp 升序取下一个未完成集，失败即停在调用方（不绕过失败集）。
 */
describe("逐集写剧本：报错逐条原因与每集状态", () => {
  describe("A. error 事件带逐条原因", () => {
    it("带 issues 时消息文本 = 主文案 + 每条一行「· 」前缀", () => {
      const state = reduceFlow(initialFlowState, {
        type: "script_event",
        event: "error",
        data: {
          stage: "validating",
          error: "剧本草稿未通过结构校验",
          issues: ["第 1 段缺少原文锚点", "第 3 段的语气注超过上限"],
        },
      })
      expect(state.phase).toBe("failed")
      expect(last(state).kind).toBe("error")
      expect(last(state).text).toBe(
        "剧本草稿未通过结构校验\n· 第 1 段缺少原文锚点\n· 第 3 段的语气注超过上限",
      )
      // 提示条只放主文案：逐条原因在消息流里换行显示，不把提示条撑爆
      expect(state.error).toBe("剧本草稿未通过结构校验")
    })

    it("没有 issues 时行为与现状完全一致（text 与 state.error 同为主文案）", () => {
      const state = reduceFlow(initialFlowState, {
        type: "script_event",
        event: "error",
        data: { stage: "validating", error: "第 3 段漏了原文" },
      })
      expect(last(state).text).toBe("第 3 段漏了原文")
      expect(state.error).toBe("第 3 段漏了原文")
    })

    it("缺 data.error 时兜底「写剧本没成功」，有 issues 就照样拼", () => {
      const state = reduceFlow(initialFlowState, {
        type: "script_event",
        event: "error",
        data: { stage: "script_draft", issues: ["唯一的病根"] },
      })
      expect(last(state).text).toBe("写剧本没成功\n· 唯一的病根")
      expect(state.error).toBe("写剧本没成功")
    })

    it("issues 形状不对（非数组 / 混入非字符串 / 全空白）时当没给", () => {
      for (const bad of [
        { issues: "第 1 段有问题" },
        { issues: [1, 2] },
        { issues: ["  ", ""] },
        { issues: null },
      ]) {
        const state = reduceFlow(initialFlowState, {
          type: "script_event",
          event: "error",
          data: { stage: "validating", error: "主文案", ...bad },
        })
        expect(last(state).text).toBe("主文案")
      }
    })

    it("issuesOf 只留非空字符串；issueTextOf 空数组返回主文案", () => {
      expect(issuesOf({ issues: ["a", " ", 3, null, "b"] })).toEqual(["a", "b"])
      expect(issuesOf({})).toEqual([])
      expect(issuesOf({ issues: [] })).toEqual([])
      expect(issueTextOf("主文案", [])).toBe("主文案")
      expect(issueTextOf("主文案", ["一", "二"])).toBe("主文案\n· 一\n· 二")
    })
  })

  describe("B/C. 每集状态 reducer", () => {
    it("episode_started → running；episode_done → done", () => {
      const started = reduceFlow(initialFlowState, { type: "episode_started", ep: 2 })
      expect(started.scriptStatus).toEqual({ 2: "running" })

      const done = reduceFlow(started, { type: "episode_done", ep: 2 })
      expect(done.scriptStatus).toEqual({ 2: "done" })
      // 已完成的集再次 done 不造新对象
      expect(reduceFlow(done, { type: "episode_done", ep: 2 })).toBe(done)
    })

    it("episode_failed 记录失败与逐条原因；再次 episode_started 覆盖为 running 并清掉旧原因", () => {
      const started = reduceFlow(initialFlowState, { type: "episode_started", ep: 3 })
      const failed = reduceFlow(started, {
        type: "episode_failed",
        ep: 3,
        issues: ["第 2 段缺锚点"],
      })
      expect(failed.scriptStatus).toEqual({ 3: "failed" })
      expect(failed.scriptIssues).toEqual({ 3: ["第 2 段缺锚点"] })

      const retried = reduceFlow(failed, { type: "episode_started", ep: 3 })
      expect(retried.scriptStatus).toEqual({ 3: "running" })
      // 重写这一集：上一轮的失败原因不再残留
      expect(retried.scriptIssues).toEqual({})
    })

    it("episode_failed 不带 issues 时清空旧原因；episode_reset 回到「还没写」", () => {
      const failed = reduceFlow(initialFlowState, {
        type: "episode_failed",
        ep: 2,
        issues: ["旧原因"],
      })
      const failedAgain = reduceFlow(failed, { type: "episode_failed", ep: 2 })
      expect(failedAgain.scriptStatus).toEqual({ 2: "failed" })
      expect(failedAgain.scriptIssues).toEqual({})

      const reset = reduceFlow(failedAgain, { type: "episode_reset", ep: 2 })
      expect(reset.scriptStatus).toEqual({})
      expect(reset.scriptIssues).toEqual({})
      // 没有记录的集 reset 不造新对象
      expect(reduceFlow(reset, { type: "episode_reset", ep: 2 })).toBe(reset)
    })

    it("episodes_restored 只补空白记录，绝不覆盖进行中 / 已完成 / 已失败", () => {
      const before = reduceFlow(initialFlowState, { type: "episode_started", ep: 2 })
      const restored = reduceFlow(before, {
        type: "episodes_restored",
        items: [
          { ep: 1, status: "done" },
          { ep: 2, status: "done" },
          { ep: 3, status: "done" },
        ],
      })
      expect(restored.scriptStatus).toEqual({ 1: "done", 2: "running", 3: "done" })

      // 已经全部有记录时不造新对象；集号非法时忽略
      expect(
        reduceFlow(restored, {
          type: "episodes_restored",
          items: [
            { ep: 1, status: "done" },
            { ep: 2, status: "done" },
            { ep: 3, status: "done" },
          ],
        }),
      ).toBe(restored)
      expect(reduceFlow(restored, { type: "episodes_restored", items: [] })).toBe(restored)
      expect(
        reduceFlow(restored, {
          type: "episodes_restored",
          items: [{ ep: 0, status: "done" }, { ep: -1, status: "done" }],
        }),
      ).toBe(restored)
    })

    it("每集状态的 ep 必须是正整数，非法值不改状态（小数按整数化处理，与 episodeOf 同口径）", () => {
      for (const bad of [0, -2, Number.NaN]) {
        expect(reduceFlow(initialFlowState, { type: "episode_started", ep: bad })).toBe(
          initialFlowState,
        )
      }
      expect(
        reduceFlow(initialFlowState, { type: "episode_started", ep: 1.5 }).scriptStatus,
      ).toEqual({ 1: "running" })
    })

    it("replan 清空每集状态与失败原因", () => {
      const before = reduceFlow(
        reduceFlow(initialFlowState, { type: "episode_failed", ep: 1, issues: ["原因"] }),
        { type: "episode_started", ep: 2 },
      )
      expect(Object.keys(before.scriptStatus)).toHaveLength(2)

      const after = reduceFlow(before, { type: "replan" })
      expect(after.scriptStatus).toEqual({})
      expect(after.scriptIssues).toEqual({})
    })

    it("done 事件按「正在写的集」说话：第 2 集不再谎称第一集", () => {
      const writingSecond = reduceFlow(initialFlowState, { type: "episode_started", ep: 2 })
      const said = reduceFlow(writingSecond, {
        type: "script_event",
        event: "done",
        data: { stage: "done" },
      })
      expect(last(said).text).toBe("第 2 集剧本写好了")

      // 第 1 集保持旧文案；没有每集状态记录时也保持旧文案（向后兼容）
      const writingFirst = reduceFlow(initialFlowState, { type: "episode_started", ep: 1 })
      expect(last(reduceFlow(writingFirst, { type: "script_event", event: "done", data: {} })).text).toBe(
        "第一集剧本写好了",
      )
      expect(last(reduceFlow(initialFlowState, { type: "script_event", event: "done", data: {} })).text).toBe(
        "第一集剧本写好了",
      )
    })
  })

  describe("D. nextPendingEp 连写队列纯函数", () => {
    const threeEps = [
      preview({ ep: 1 }),
      preview({ ep: 2, title: "第二集" }),
      preview({ ep: 3, title: "第三集" }),
    ]

    it("按集号升序取第一个「还没写成」的集，已完成的跳过", () => {
      expect(nextPendingEp(threeEps, {})).toBe(1)
      expect(nextPendingEp(threeEps, { 1: "done" })).toBe(2)
      expect(nextPendingEp(threeEps, { 1: "done", 2: "running" })).toBe(3)
    })

    it("全部写成返回 null；空分集列表返回 null", () => {
      expect(nextPendingEp(threeEps, { 1: "done", 2: "done", 3: "done" })).toBeNull()
      expect(nextPendingEp([], {})).toBeNull()
    })

    it("失败集挡路：不返回它后面的集（停队语义，重试入口在失败卡上）", () => {
      // 第 2 集失败时，连写不能绕过它去写第 3 集——nextPendingEp 视失败集为
      // 「还没写成」的第一站；页面层把它作为重试起点，重试又失败就整队停住
      expect(nextPendingEp(threeEps, { 1: "done", 2: "failed" })).toBe(2)
      expect(nextPendingEp(threeEps, { 2: "failed" })).toBe(1)
    })

    it("停队语义闭环：一集失败后，队列里剩余集号不会被继续取走", () => {
      // 模拟连写循环的判定材料：第 1 集已写、第 2 集写到一半失败了
      const status = { 1: "done" as const, 2: "failed" as const }
      // 剩余待写集里没有任何一个能被取走（第 2 集挡路，第 3 集排它后面）
      const remaining = threeEps.filter((episode) => episode.ep >= 2)
      expect(nextPendingEp(remaining, status)).toBe(2)
      expect(nextPendingEp(threeEps.filter((episode) => episode.ep > 2), status)).toBe(3)
      // 真正的「失败即停」在页面层：writeOneEpisode 返回 false 时循环直接终止，
      // 不会再调用 nextPendingEp（见 NovelFlowPage.runBatch 的注释）
    })
  })

  describe("E. 画风锁定：lockedStyleOf / styleSwitchDecision", () => {
    const lock = {
      base: "3D CG",
      card: "K01",
      group: "P01",
      label: "K01 3D 国漫半写实（参数组 P01）",
    }

    it("lockedStyleOf 认可完整合法的锁（卡号 K0x、参数组 Pxx）", () => {
      expect(lockedStyleOf(lock)).toEqual(lock)
    })

    it("lockedStyleOf 对缺字段、坏卡号、坏参数组一律当没有锁", () => {
      expect(lockedStyleOf(null)).toBeNull()
      expect(lockedStyleOf(undefined)).toBeNull()
      expect(lockedStyleOf({ ...lock, card: "" })).toBeNull()
      expect(lockedStyleOf({ ...lock, card: "K1" })).toBeNull()
      expect(lockedStyleOf({ ...lock, card: "KXX" })).toBeNull()
      expect(lockedStyleOf({ ...lock, group: "P1" })).toBeNull()
      expect(lockedStyleOf({ ...lock, base: "" })).toBeNull()
      expect(lockedStyleOf({ ...lock, label: "" })).toBeNull()
    })

    it("无锁时保持原有交互：点其它卡直接换选，点当前卡不动", () => {
      expect(styleSwitchDecision("K02", "K01", "")).toEqual({ kind: "direct" })
      expect(styleSwitchDecision("K01", "K01", "")).toEqual({ kind: "ignored" })
    })

    it("有锁时点其它卡：先确认，确认后才算换（code 随决策带回）", () => {
      expect(styleSwitchDecision("K02", "K01", "K01")).toEqual({ kind: "confirm", code: "K02" })
      expect(styleSwitchDecision("K05", "K01", "K01")).toEqual({ kind: "confirm", code: "K05" })
      // 更换过但还没写新的一集时，再点别的卡仍是「需确认」而不是直接换
      expect(styleSwitchDecision("K03", "K02", "K01")).toEqual({ kind: "confirm", code: "K03" })
    })

    it("有锁时点锁定卡：当前选着它就不动，选着别的就撤销更换", () => {
      expect(styleSwitchDecision("K01", "K01", "K01")).toEqual({ kind: "ignored" })
      // 确认换到 K02 后又点回锁定的 K01：回到锁定卡，等于撤销还没生效的更换
      expect(styleSwitchDecision("K01", "K02", "K01")).toEqual({ kind: "revert" })
    })

    it("画风锁提示（stage=script_draft 的 progress）透传后端给的人话", () => {
      const data = { stage: "script_draft", message: "画风已锁定为「K01 3D 国漫半写实（参数组 P01）」，本次沿用" }
      expect(humanProgress("progress", data)).toBe(data.message)
      // 没给 message 就不显示（空串不追加消息）
      expect(humanProgress("progress", { stage: "script_draft" })).toBe("")
      expect(humanProgress("progress", { stage: "script_draft", message: "   " })).toBe("")
    })
  })

  describe("F. 挂载恢复：episodeRestoreItemsOf / episodes_restored / shouldApplyRestore", () => {
    /** hub-data episode_matrix 的一条（后端 build_hub_data 的形状子集） */
    function matrixItem(overrides: Record<string, unknown> = {}): Record<string, unknown> {
      return {
        ep: 1,
        has_script_draft: false,
        has_failed_draft: false,
        failed_issues: [],
        ...overrides,
      }
    }

    describe("解析：episode_matrix → 恢复列表", () => {
      it("已写成的集恢复为 done，且优先于同集的旧失败稿", () => {
        const items = episodeRestoreItemsOf([
          matrixItem({ ep: 1, has_script_draft: true }),
          // 重试成功但失败稿还没清干净时：以写成稿为准，不能回退成失败
          matrixItem({ ep: 2, has_script_draft: true, has_failed_draft: true, failed_issues: ["旧原因"] }),
        ])
        expect(items).toEqual([
          { ep: 1, status: "done" },
          { ep: 2, status: "done" },
        ])
      })

      it("只有失败稿的集恢复为 failed，并带上最多 3 条逐条原因", () => {
        const items = episodeRestoreItemsOf([
          matrixItem({
            ep: 3,
            has_failed_draft: true,
            failed_issues: ["第一条原因", "第二条原因", "第三条原因", "第四条原因"],
          }),
        ])
        expect(items).toEqual([
          {
            ep: 3,
            status: "failed",
            issues: ["第一条原因", "第二条原因", "第三条原因"],
          },
        ])
      })

      it("原因里的非字符串与空白串被过滤；全被过滤时不造 issues 字段", () => {
        const dirty = episodeRestoreItemsOf([
          matrixItem({
            ep: 2,
            has_failed_draft: true,
            failed_issues: ["", "   ", 42, null, "真正的原因"],
          }),
        ])
        expect(dirty).toEqual([{ ep: 2, status: "failed", issues: ["真正的原因"] }])

        const clean = episodeRestoreItemsOf([
          matrixItem({ ep: 4, has_failed_draft: true, failed_issues: [] }),
        ])
        // 没有可显示的原因就不造空数组：徽标显示「失败」但没有原因列表
        expect(clean).toEqual([{ ep: 4, status: "failed" }])
      })

      it("两者都没有的集跳过（等于还没写）；非法项一律不补造", () => {
        const items = episodeRestoreItemsOf([
          matrixItem({ ep: 1 }), // 没写也没失败
          matrixItem({ ep: 0, has_script_draft: true }), // 集号非法
          matrixItem({ ep: -2, has_failed_draft: true }), // 集号非法
          "不是对象", // 形状不对
          null,
          matrixItem({ ep: 2, has_failed_draft: true }), // 失败稿正常收进
        ])
        expect(items).toEqual([{ ep: 2, status: "failed" }])
      })

      it("空矩阵返回空列表", () => {
        expect(episodeRestoreItemsOf([])).toEqual([])
      })
    })

    describe("reducer：episodes_restored 按恢复列表只补空白", () => {
      it("done / failed 混合恢复；失败原因一并落账", () => {
        const restored = reduceFlow(initialFlowState, {
          type: "episodes_restored",
          items: [
            { ep: 1, status: "done" },
            { ep: 2, status: "failed", issues: ["缺锚点", "对白越界"] },
          ],
        })
        expect(restored.scriptStatus).toEqual({ 1: "done", 2: "failed" })
        expect(restored.scriptIssues).toEqual({ 2: ["缺锚点", "对白越界"] })
      })

      it("只补空白：内存里进行中 / 已完成 / 已失败的集不被覆盖，也不丢内存里的失败原因", () => {
        const before = reduceFlow(
          reduceFlow(initialFlowState, { type: "episode_started", ep: 2 }),
          { type: "episode_failed", ep: 3, issues: ["内存里的原因"] },
        )
        const restored = reduceFlow(before, {
          type: "episodes_restored",
          items: [
            { ep: 1, status: "done" },
            { ep: 2, status: "failed", issues: ["盘上的原因"] }, // 正在写：不覆盖
            { ep: 3, status: "done" }, // 内存已失败：不回退成写成
          ],
        })
        expect(restored.scriptStatus).toEqual({ 1: "done", 2: "running", 3: "failed" })
        expect(restored.scriptIssues).toEqual({ 3: ["内存里的原因"] })
      })

      it("失败恢复不带原因时不造空数组；全部跳过时不造新对象", () => {
        const failedNoIssues = reduceFlow(initialFlowState, {
          type: "episodes_restored",
          items: [{ ep: 5, status: "failed" }],
        })
        expect(failedNoIssues.scriptStatus).toEqual({ 5: "failed" })
        expect(failedNoIssues.scriptIssues).toEqual({})

        // 纯 done 恢复不动 scriptIssues 的引用；非法集号忽略
        const doneOnly = reduceFlow(initialFlowState, {
          type: "episodes_restored",
          items: [{ ep: 1, status: "done" }],
        })
        expect(reduceFlow(doneOnly, { type: "episodes_restored", items: [{ ep: 1, status: "done" }] })).toBe(doneOnly)
        expect(
          reduceFlow(doneOnly, { type: "episodes_restored", items: [{ ep: 0, status: "failed" }] }),
        ).toBe(doneOnly)
      })
    })

    describe("时机：shouldApplyRestore 只在没开始跑时应用", () => {
      it("idle 且运行代数没变 → 应用", () => {
        expect(shouldApplyRestore("idle", 0, 0)).toBe(true)
        expect(shouldApplyRestore("idle", 3, 3)).toBe(true)
      })

      it("已经开跑 / 失败 / 停止 / 等确认 → 不应用", () => {
        expect(shouldApplyRestore("running", 0, 0)).toBe(false)
        expect(shouldApplyRestore("failed", 0, 0)).toBe(false)
        expect(shouldApplyRestore("cancelled", 0, 0)).toBe(false)
        expect(shouldApplyRestore("awaiting_confirm", 0, 0)).toBe(false)
      })

      it("发起恢复后用户点了开始（运行代数变了）→ 晚到的响应丢弃", () => {
        expect(shouldApplyRestore("idle", 0, 1)).toBe(false)
        expect(shouldApplyRestore("running", 0, 1)).toBe(false)
      })
    })
  })
})
/**
 * 出分镜：每集分镜状态机、分镜流式事件归并、摘要与恢复。
 *
 * 对应任务 9 的纯逻辑（连出队列与总闸触发判定已随「连出分镜」功能一并删除）：
 * A. storyboard_started / done / failed / reset / storyboard_restored 的状态迁移（只补空白恢复）；
 * B. storyboard_event 的 progress / log / preview / error 与生命周期事件归并；
 * C. storyboardSummaryOf / storyboardRestoredEpsOf：摘要与 has_storyboard 恢复解析。
 */
describe("出分镜：状态机与摘要", () => {
  /** 一条分镜预览文本（后端镜头预览的形状：第一行末尾带「· Ns」） */
  function shot(no: number, seconds: string): string {
    return `镜 ${no} · 民政局门口 · 特写 · ${seconds}\n他抬头看雨。\n\n`
  }

  describe("A. 每集分镜状态 reducer", () => {
    it("storyboard_started → running；重出清掉上一轮的原因与镜头摘要", () => {
      const failed = run(
        { type: "storyboard_started", ep: 2 },
        { type: "storyboard_failed", ep: 2, issues: ["上一轮的原因"] },
        { type: "storyboard_event", ep: 2, event: "preview", data: { kind: "storyboard_shot", index: 1, text: shot(1, "4s") } },
      )
      expect(failed.storyboardStatus).toEqual({ 2: "failed" })
      expect(failed.storyboardIssues).toEqual({ 2: ["上一轮的原因"] })
      expect(failed.storyboardShots[2]).toHaveLength(1)

      const retried = reduceFlow(failed, { type: "storyboard_started", ep: 2 })
      expect(retried.storyboardStatus).toEqual({ 2: "running" })
      // 重出这一集：旧原因与旧镜头都不残留
      expect(retried.storyboardIssues).toEqual({})
      expect(retried.storyboardShots).toEqual({})
      // 正在出的时候再发 started 不动（不重置也不造新对象）
      expect(reduceFlow(retried, { type: "storyboard_started", ep: 2 })).toBe(retried)
    })

    it("storyboard_done → done；已完成再次 done 不造新对象", () => {
      const started = reduceFlow(initialFlowState, { type: "storyboard_started", ep: 1 })
      const done = reduceFlow(started, { type: "storyboard_done", ep: 1 })
      expect(done.storyboardStatus).toEqual({ 1: "done" })
      expect(reduceFlow(done, { type: "storyboard_done", ep: 1 })).toBe(done)
    })

    it("storyboard_failed 记录失败与原因；不带原因时清空旧原因", () => {
      const failed = reduceFlow(initialFlowState, {
        type: "storyboard_failed",
        ep: 3,
        issues: ["第 2 镜缺动作", "镜头数对不上"],
      })
      expect(failed.storyboardStatus).toEqual({ 3: "failed" })
      expect(failed.storyboardIssues).toEqual({ 3: ["第 2 镜缺动作", "镜头数对不上"] })

      const failedAgain = reduceFlow(failed, { type: "storyboard_failed", ep: 3 })
      expect(failedAgain.storyboardStatus).toEqual({ 3: "failed" })
      expect(failedAgain.storyboardIssues).toEqual({})
    })

    it("storyboard_reset 回到「还没出」并清镜头摘要；没有记录时不动", () => {
      const withShots = run(
        { type: "storyboard_started", ep: 2 },
        { type: "storyboard_event", ep: 2, event: "preview", data: { kind: "storyboard_shot", index: 1, text: shot(1, "4s") } },
      )
      const reset = reduceFlow(withShots, { type: "storyboard_reset", ep: 2 })
      expect(reset.storyboardStatus).toEqual({})
      expect(reset.storyboardShots).toEqual({})
      expect(reduceFlow(reset, { type: "storyboard_reset", ep: 2 })).toBe(reset)
    })

    it("storyboard_restored 只补空白，绝不覆盖进行中 / 已完成 / 已失败；非法集号忽略", () => {
      const before = run(
        { type: "storyboard_started", ep: 2 },
        { type: "storyboard_failed", ep: 3, issues: ["内存里的原因"] },
      )
      const restored = reduceFlow(before, {
        type: "storyboard_restored",
        eps: [1, 2, 3, 4],
      })
      expect(restored.storyboardStatus).toEqual({ 1: "done", 2: "running", 3: "failed", 4: "done" })
      // 内存里的失败原因不丢
      expect(restored.storyboardIssues).toEqual({ 3: ["内存里的原因"] })

      // 已经全部有记录时不造新对象；非法集号忽略
      expect(reduceFlow(restored, { type: "storyboard_restored", eps: [1, 2, 3, 4] })).toBe(restored)
      expect(reduceFlow(restored, { type: "storyboard_restored", eps: [] })).toBe(restored)
      expect(
        reduceFlow(restored, { type: "storyboard_restored", eps: [0, -1, Number.NaN] }),
      ).toBe(restored)
    })

    it("storyboard_restored 挂载时恢复分镜镜头预览列表（持久化保真）", () => {
      const restored = reduceFlow(initialFlowState, {
        type: "storyboard_restored",
        eps: [1],
        shots: { 1: ["镜 1 · 全景 · 3s\n动作", "镜 2 · 中景 · 5s\n动作"] },
      })
      expect(restored.storyboardStatus[1]).toBe("done")
      expect(restored.storyboardShots[1]).toHaveLength(2)
      expect(restored.storyboardShots[1][0]).toContain("镜 1")
    })

    it("replan 清空分镜状态 / 原因 / 镜头摘要", () => {
      const before = run(
        { type: "storyboard_started", ep: 1 },
        { type: "storyboard_event", ep: 1, event: "preview", data: { kind: "storyboard_shot", index: 1, text: shot(1, "4s") } },
      )
      const after = reduceFlow(before, { type: "replan" })
      expect(after.storyboardStatus).toEqual({})
      expect(after.storyboardIssues).toEqual({})
      expect(after.storyboardShots).toEqual({})
    })

    it("ep 必须是正整数，非法值不改状态", () => {
      for (const bad of [0, -2, Number.NaN]) {
        expect(reduceFlow(initialFlowState, { type: "storyboard_started", ep: bad })).toBe(
          initialFlowState,
        )
        expect(
          reduceFlow(initialFlowState, {
            type: "storyboard_event",
            ep: bad,
            event: "progress",
            data: { stage: "request" },
          }),
        ).toBe(initialFlowState)
      }
    })
  })

  describe("B. storyboard_event：分镜流式事件归并", () => {
    it("progress 按分镜自己的文案追加（不借写剧本的措辞），并切到出分镜步骤", () => {
      const state = reduceFlow(initialFlowState, {
        type: "storyboard_event",
        ep: 1,
        event: "progress",
        data: { stage: "request", message: "已发起分镜生成请求" },
      })
      expect(last(state)).toMatchObject({
        skill: FLOW_SKILLS.storyboard,
        kind: "progress",
        text: "正在把这一集的剧本交给分镜模型",
      })
      expect(state.phase).toBe("running")
      expect(state.step).toBe("storyboard")
      // 表外 stage 不追加
      const idle = run({ type: "say", skill: FLOW_SKILLS.storyboard, text: "占位" })
      expect(
        reduceFlow(idle, {
          type: "storyboard_event",
          ep: 1,
          event: "progress",
          data: { stage: "model_error" },
        }),
      ).toBe(idle)
    })

    it("log 增量合并进分镜的正文块；stage 不是 storyboard 的 log 不认", () => {
      const merged = run(
        {
          type: "storyboard_event",
          ep: 1,
          event: "log",
          data: { stage: "storyboard", kind: "llm_output", text: "镜 1 · " },
        },
        {
          type: "storyboard_event",
          ep: 1,
          event: "log",
          data: { stage: "storyboard", kind: "llm_output", text: "民政局门口 · 特写" },
        },
      )
      expect(merged.messages).toHaveLength(1)
      expect(merged.messages[0].text).toBe("镜 1 · 民政局门口 · 特写")
      expect(merged.messages[0].skill).toEqual(FLOW_SKILLS.storyboard)

      const untouched = run({ type: "say", skill: FLOW_SKILLS.storyboard, text: "占位" })
      expect(
        reduceFlow(untouched, {
          type: "storyboard_event",
          ep: 1,
          event: "log",
          data: { stage: "validating", text: "不该被当成镜头输出" },
        }),
      ).toBe(untouched)
    })

    it("preview（storyboard_shot）不进消息流，累计成这一集的镜头摘要", () => {
      const state = run(
        {
          type: "storyboard_event",
          ep: 2,
          event: "preview",
          data: { kind: "storyboard_shot", index: 1, text: shot(1, "4s") },
        },
        {
          type: "storyboard_event",
          ep: 2,
          event: "preview",
          data: { kind: "storyboard_shot", index: 2, text: shot(2, "6s") },
        },
      )
      expect(state.messages).toEqual([])
      expect(state.storyboardShots[2]).toEqual([shot(1, "4s"), shot(2, "6s")])
      // 分集归集：第 1 集的镜头不混进来
      const other = reduceFlow(state, {
        type: "storyboard_event",
        ep: 1,
        event: "preview",
        data: { kind: "storyboard_shot", index: 1, text: shot(1, "5s") },
      })
      expect(other.storyboardShots[2]).toEqual([shot(1, "4s"), shot(2, "6s")])
      expect(other.storyboardShots[1]).toEqual([shot(1, "5s")])
      // kind 不是 storyboard_shot 的 preview 忽略
      expect(
        reduceFlow(state, {
          type: "storyboard_event",
          ep: 2,
          event: "preview",
          data: { kind: "script_scene", text: "不该混进来" },
        }),
      ).toBe(state)
    })

    it("error 拼逐条原因但不改 phase（分镜失败不拖垮整链）", () => {
      const confirmed = run(
        { type: "start", step: "write_script" },
        { type: "finished" },
      )
      expect(confirmed.phase).toBe("awaiting_confirm")
      const state = reduceFlow(confirmed, {
        type: "storyboard_event",
        ep: 1,
        event: "error",
        data: {
          stage: "validating",
          error: "剧本未通过剧本门禁",
          issues: ["第 1 段缺少原文锚点"],
        },
      })
      expect(state.phase).toBe("awaiting_confirm")
      expect(last(state)).toMatchObject({
        skill: FLOW_SKILLS.storyboard,
        kind: "error",
        text: "剧本未通过剧本门禁\n· 第 1 段缺少原文锚点",
      })
      // 缺 error 字段时兜底「出分镜没成功」
      const fallback = reduceFlow(initialFlowState, {
        type: "storyboard_event",
        ep: 1,
        event: "error",
        data: { stage: "validating" },
      })
      expect(last(fallback).text).toBe("出分镜没成功")
    })

    it("request_started / thinking / request_finished 走同一套生命周期，标签是分镜", () => {
      const started = reduceFlow(initialFlowState, {
        type: "storyboard_event",
        ep: 1,
        event: "request_started",
        data: { stage: "storyboard", skill: "drama-storyboard", label: "分镜" },
      })
      expect(started.request).toEqual({ status: "waiting", elapsedMs: null })
      expect(started.messages).toEqual([])

      const thinking = reduceFlow(started, {
        type: "storyboard_event",
        ep: 1,
        event: "thinking",
        data: { stage: "storyboard", text: "先拆第一场。" },
      })
      expect(last(thinking).kind).toBe("thinking")
      expect(last(thinking).skill).toEqual(FLOW_SKILLS.storyboard)
      expect(thinking.request.status).toBe("streaming")

      const finished = reduceFlow(thinking, {
        type: "storyboard_event",
        ep: 1,
        event: "request_finished",
        data: { stage: "storyboard", elapsed_ms: 9000, ok: true },
      })
      expect(finished.request).toEqual({ status: "done", elapsedMs: 9000 })
      // 未知事件不改变状态
      expect(
        reduceFlow(finished, {
          type: "storyboard_event",
          ep: 1,
          event: "mystery_event",
          data: {},
        }),
      ).toBe(finished)
    })
  })

  describe("C2. storyboardCardState：分镜卡档位状态", () => {
    const scriptDone = { 1: "done" as const, 2: "done" as const, 3: "done" as const }

    it("剧本没写成（未写 / 正在写 / 写失败）一律 blocked", () => {
      expect(storyboardCardState(9, {}, {})).toBe("blocked")
      expect(storyboardCardState(9, { 9: "running" as const }, {})).toBe("blocked")
      expect(storyboardCardState(9, { 9: "failed" as const }, {})).toBe("blocked")
    })

    it("剧本写好即可准备出分镜（剧本即正稿）", () => {
      expect(storyboardCardState(3, scriptDone, {})).toBe("ready")
      expect(storyboardCardState(1, scriptDone, {})).toBe("ready")
    })

    it("分镜自己的状态优先：running / done / failed 不被改写", () => {
      expect(storyboardCardState(1, scriptDone, { 1: "done" })).toBe("done")
      expect(storyboardCardState(2, scriptDone, { 2: "running" })).toBe("running")
      expect(storyboardCardState(3, scriptDone, { 3: "failed" })).toBe("failed")
    })
  })

  describe("C2b. 第七档 pending_assets 与待整理计数", () => {
    const scriptDone = { 1: "done" as const, 2: "done" as const, 3: "done" as const }

    it("资产锁定门禁已停用：写完剧本即可出分镜（ready），无需强制锁定", () => {
      expect(storyboardCardState(1, scriptDone, {})).toBe("ready")
      expect(storyboardCardState(1, scriptDone, {}, {})).toBe("ready")
      expect(storyboardCardState(1, scriptDone, {}, { 1: false })).toBe("ready")
      expect(storyboardCardState(1, scriptDone, {}, { 1: true })).toBe("ready")
      expect(storyboardCardState(2, scriptDone, {}, { 2: false })).toBe("ready")
    })

    it("分镜自身状态优先：出过 / 正在出 / 失败都照旧", () => {
      expect(storyboardCardState(1, scriptDone, { 1: "done" }, { 1: false })).toBe("done")
      expect(storyboardCardState(2, scriptDone, { 2: "running" }, { 2: false })).toBe(
        "running",
      )
      expect(storyboardCardState(3, scriptDone, { 3: "failed" }, { 3: false })).toBe(
        "failed",
      )
    })

    it("资产锁定门禁停用后，assetsPendingCount 始终为 0 不再阻断出分镜", () => {
      const episodes = [preview({ ep: 1 }), preview({ ep: 2 }), preview({ ep: 3 })]
      expect(assetsPendingCount(episodes, scriptDone, {}, { 1: false, 2: false, 3: true })).toBe(0)
      expect(assetsPendingCount(episodes, scriptDone, {}, { 1: false, 2: false })).toBe(0)
      expect(assetsPendingCount(episodes, scriptDone, {}, {})).toBe(0)
    })

    it("asset_lock_changed 落账幂等；replan 清空锁定态", () => {
      const unlocked = reduceFlow(initialFlowState, {
        type: "asset_lock_changed",
        ep: 2,
        locked: false,
      })
      expect(unlocked.assetLocked).toEqual({ 2: false })
      // 同值重复下发保持原引用
      expect(reduceFlow(unlocked, { type: "asset_lock_changed", ep: 2, locked: false })).toBe(
        unlocked,
      )
      const locked = reduceFlow(unlocked, { type: "asset_lock_changed", ep: 2, locked: true })
      expect(locked.assetLocked).toEqual({ 2: true })
      // 非法集号忽略
      expect(reduceFlow(initialFlowState, { type: "asset_lock_changed", ep: 0, locked: true })).toBe(
        initialFlowState,
      )
      expect(reduceFlow(locked, { type: "replan" }).assetLocked).toEqual({})
    })
  })

  describe("E. storyboardSummaryOf / storyboardRestoredEpsOf", () => {
    it("摘要：镜数照实报，时长从第一行末尾取并求和", () => {
      const summary = storyboardSummaryOf([shot(1, "4s"), shot(2, "6.5s")])
      expect(summary).toEqual({ count: 2, seconds: 10.5 })
    })

    it("摘要：取不到时长的镜头跳过，全部取不到时为 null（不编造）", () => {
      const partial = storyboardSummaryOf([shot(1, "4s"), "镜 2 · 场景 · 景别 · ?s\n没有时长"])
      expect(partial).toEqual({ count: 2, seconds: 4 })
      expect(storyboardSummaryOf(["没有时长信息的镜头"])).toEqual({ count: 1, seconds: null })
      expect(storyboardSummaryOf([])).toEqual({ count: 0, seconds: null })
    })

    it("恢复解析：has_storyboard 为 true 的集收进集号列表，其余一律不认", () => {
      expect(
        storyboardRestoredEpsOf([
          { ep: 1, has_storyboard: true },
          { ep: 2, has_storyboard: false }, // 没出过分镜
          { ep: 3 }, // 字段没给（任务 8 未合并前的形状）
          { ep: 4, has_storyboard: "yes" }, // 形状不对
          { ep: 0, has_storyboard: true }, // 集号非法
          "不是对象",
          null,
        ]),
      ).toEqual([1])
      expect(storyboardRestoredEpsOf([])).toEqual([])
    })
  })

  describe("F. 待出集数口径：只数可出的集", () => {
    const episodes = [preview({ ep: 1 }), preview({ ep: 2 }), preview({ ep: 3 })]
    const scriptDone = { 1: "done" as const, 2: "done" as const, 3: "done" as const }

    /** 待出集数：分镜卡处于 ready / failed 的集 */
    function pendingCountOf(
      storyboardStatus: Record<number, "running" | "done" | "failed">,
    ): number {
      return episodes.filter((episode) => {
        const card = storyboardCardState(episode.ep, scriptDone, storyboardStatus)
        return card === "ready" || card === "failed"
      }).length
    }

    it("三集都写好：待出 3 集（剧本即正稿）", () => {
      expect(pendingCountOf({})).toBe(3)
    })

    it("剧本写好即可进入待出（剧本即正稿）", () => {
      expect(pendingCountOf({})).toBe(3)
    })

    it("出失败的集算待出（重试是入口），正在出 / 已出完的不算", () => {
      // 第 1 集失败（算待出）+ 第 2、3 集还没出（也算待出）
      expect(pendingCountOf({ 1: "failed" })).toBe(3)
      // 第 1 集出完、第 2 集正在出：只剩第 3 集待出
      expect(pendingCountOf({ 1: "done", 2: "running" })).toBe(1)
      expect(
        pendingCountOf({ 1: "done", 2: "done", 3: "done" }),
      ).toBe(0)
    })
  })
})
/**
 * 挂载恢复：每集状态补空白（人工派生状态族已废除，后端不再有 script_reviews）。
 *
 * 全部用例零网络、零 DOM：只喂字面量对象给纯函数。
 */
describe("挂载恢复：episodes_restored 与 episodeRestoreItemsOf", () => {
  it("episodes_restored 补空白落账：已有状态不覆盖、不取消", () => {
    const restored = reduceFlow(initialFlowState, {
      type: "episodes_restored",
      items: [
        { ep: 1, status: "done" },
        { ep: 2, status: "done" },
      ],
    })
    expect(restored.scriptStatus).toEqual({ 1: "done", 2: "done" })

    // 再恢复一次：scriptStatus 已补过的集不被覆盖
    const again = reduceFlow(restored, {
      type: "episodes_restored",
      items: [{ ep: 2, status: "done" }],
    })
    expect(again.scriptStatus).toEqual({ 1: "done", 2: "done" })
  })

  it("episodes_restored 没有任何新集时原引用返回（scriptStatus 已补过）", () => {
    const doneOnly = run({ type: "episode_done", ep: 1 })
    expect(
      reduceFlow(doneOnly, {
        type: "episodes_restored",
        items: [{ ep: 1, status: "done" }],
      }),
    ).toBe(doneOnly)
  })

  it("episodes_restored 失败稿带逐条原因时原样落账；没带不造空数组", () => {
    const restored = reduceFlow(initialFlowState, {
      type: "episodes_restored",
      items: [{ ep: 1, status: "failed", issues: ["模型返回不完整"] }],
    })
    expect(restored.scriptStatus).toEqual({ 1: "failed" })
    expect(restored.scriptIssues).toEqual({ 1: ["模型返回不完整"] })
  })

  it("has_script_draft 的集恢复成 done（人工派生状态已废除）", () => {
    expect(
      episodeRestoreItemsOf([
        { ep: 1, has_script_draft: true },
        { ep: 2, has_script_draft: false },
        { ep: 3, has_script_draft: true },
      ]),
    ).toEqual([
      { ep: 1, status: "done" },
      { ep: 3, status: "done" },
    ])
  })

  it("失败稿恢复项带逐条原因（最多 3 条）", () => {
    expect(
      episodeRestoreItemsOf([{ ep: 5, has_failed_draft: true, failed_issues: ["原因"] }]),
    ).toEqual([{ ep: 5, status: "failed", issues: ["原因"] }])
  })
})
describe("重新生成剧本：作废下游与重生成队列", () => {
  const episodes = [preview({ ep: 1 }), preview({ ep: 2 }), preview({ ep: 3 })]

  /** 一集「已写好 + 已出分镜 + 有镜头摘要」的完整基线状态。 */
  function boardDone(ep: number): FlowState {
    return run(
      { type: "episode_done", ep },
      { type: "storyboard_started", ep },
      { type: "storyboard_event", ep, event: "preview", data: { kind: "storyboard_shot", text: "第一镜 · 4s" } },
      { type: "storyboard_done", ep },
    )
  }

  describe("A. reducer：episode_regenerated 作废该集下游", () => {
    it("scriptStatus 回到 done，清掉该集分镜状态 / 镜头摘要", () => {
      const base = boardDone(1)
      expect(base.storyboardStatus).toEqual({ 1: "done" })
      expect(base.storyboardShots).toEqual({ 1: ["第一镜 · 4s"] })

      const next = reduceFlow(base, { type: "episode_regenerated", ep: 1 })
      expect(next.scriptStatus).toEqual({ 1: "done" })
      expect(next.storyboardStatus).toEqual({})
      expect(next.storyboardIssues).toEqual({})
      expect(next.storyboardShots).toEqual({})
      // 旧的一轮失败原因也一并清掉（与 episode_started 的口径一致）
      expect(next.scriptIssues).toEqual({})
    })

    it("只动目标集：其它集的分镜状态原样", () => {
      const state = run(

        { type: "episode_done", ep: 1 },
        { type: "episode_done", ep: 2 },
        { type: "storyboard_started", ep: 1 },
        { type: "storyboard_done", ep: 1 },
      )
      const next = reduceFlow(state, { type: "episode_regenerated", ep: 1 })
      expect(next.scriptStatus).toEqual({ 1: "done", 2: "done" })
      expect(next.storyboardStatus).toEqual({})
    })

    it("重复 dispatch 原引用（幂等）；集号非法不改状态", () => {
      const state = run({ type: "episode_done", ep: 1 })
      const first = reduceFlow(state, { type: "episode_regenerated", ep: 1 })
      expect(reduceFlow(first, { type: "episode_regenerated", ep: 1 })).toBe(first)

      const base = run({ type: "episode_done", ep: 1 })
      for (const badEp of [0, -2, Number.NaN]) {
        expect(reduceFlow(base, { type: "episode_regenerated", ep: badEp })).toBe(base)
      }
    })

    it("重新生成失败（episode_failed）不动该集旧分镜状态", () => {
      // 失败路径与首写一致：旧剧本 / 旧分镜后端原样保留，前端内存也不动——
      // 「成功才作废」是唯一入口
      const state = boardDone(1)
      const failed = reduceFlow(state, {
        type: "episode_failed",
        ep: 1,
        issues: ["模型返回不完整"],
      })
      expect(failed.scriptStatus).toEqual({ 1: "failed" })
      expect(failed.storyboardStatus).toEqual({ 1: "done" })
      expect(failed.storyboardShots).toEqual({ 1: ["第一镜 · 4s"] })
    })
  })

  describe("B. 状态联动：重新生成成功后全部由既有状态机推导", () => {
    it("分镜卡从 done 档回到 ready 档（写完即可出分镜）", () => {
      const base = boardDone(1)
      expect(
        storyboardCardState(1, base.scriptStatus, base.storyboardStatus),
      ).toBe("done")

      const next = reduceFlow(base, { type: "episode_regenerated", ep: 1 })
      expect(
        storyboardCardState(1, next.scriptStatus, next.storyboardStatus),
      ).toBe("ready")
    })
  })

  describe("C. nextPendingRegenerate：重生成队列纯函数", () => {
    it("按集号升序取第一个 scriptStatus=done 的集，重生成的集靠 regenerated 推进", () => {
      const allDone = {
        1: "done" as const,
        2: "done" as const,
        3: "done" as const,
      }
      expect(nextPendingRegenerate(episodes, allDone, new Set())).toBe(1)
      expect(nextPendingRegenerate(episodes, allDone, new Set([1]))).toBe(2)
      expect(nextPendingRegenerate(episodes, allDone, new Set([1, 2]))).toBe(3)
      expect(nextPendingRegenerate(episodes, allDone, new Set([1, 2, 3]))).toBe(null)
    })

    it("只认已写好的集：未写 / 正在写 / 写失败的集跳过（failed 的去处是重试）", () => {
      expect(
        nextPendingRegenerate(episodes, { 1: "failed" as const, 2: "done" as const }, new Set()),
      ).toBe(2)
      expect(
        nextPendingRegenerate(episodes, { 1: "running" as const, 2: "done" as const }, new Set()),
      ).toBe(2)
      expect(nextPendingRegenerate(episodes, {}, new Set())).toBe(null)
    })

    it("没有分集或全部重生成完 → null", () => {
      expect(nextPendingRegenerate([], { 1: "done" as const }, new Set())).toBe(null)
    })
  })
})
/* ------------------------------------------------------------------------ *
 * 拆集请求载荷与密度提示的纯函数
 *
 * 集数只走智能推荐（模型按剧情自然断点决定），请求不再携带任何集数字段；
 * 「每集装不装得下」靠估算时长与目标时长的偏差提醒。
 * ------------------------------------------------------------------------ */
describe("拆集载荷与密度提示：splitPlanPayload / densityHintOf / scriptInitPayloadOf", () => {
  describe("A. splitPlanPayload：拆集请求追加参数", () => {
    it("集数只走智能推荐：拆集请求载荷恒为空对象", () => {
      expect(splitPlanPayload()).toEqual({})
    })

    it("用户自定义集数已下线：载荷里不存在 episode_count", () => {
      expect("episode_count" in splitPlanPayload()).toBe(false)
      expect(Object.keys(splitPlanPayload())).toEqual([])
    })

    it("拆集方式相关导出已下线：不再有类型/构造器要求传集数", () => {
      // 负数、小数、NaN 这类历史入参已经无从传入：函数根本不接收参数
      expect(splitPlanPayload.length).toBe(0)
      expect("splitModeToPayload" in novelFlow).toBe(false)
    })
  })

  describe("B. densityHintOf：估时与目标的偏差提示", () => {
    it("估算超过目标 1.3 倍 → dense（内容偏密）", () => {
      expect(densityHintOf(110, 60)).toBe("dense")
      // 恰好 1.3 倍不提示：只有「超过」才算偏密
      expect(densityHintOf(78, 60)).toBeNull()
      expect(densityHintOf(79, 60)).toBe("dense")
    })

    it("估算不足目标 0.7 倍 → sparse（内容偏疏）", () => {
      expect(densityHintOf(30, 60)).toBe("sparse")
      // 恰好 0.7 倍不提示：只有「不足」才算偏疏
      expect(densityHintOf(42, 60)).toBeNull()
      expect(densityHintOf(41, 60)).toBe("sparse")
    })

    it("偏差在阈值内 → null（不提示）", () => {
      expect(densityHintOf(60, 60)).toBeNull()
      expect(densityHintOf(70, 60)).toBeNull()
      expect(densityHintOf(50, 60)).toBeNull()
    })

    it("任一时长缺失或非正数 → null（不造提示）", () => {
      expect(densityHintOf(null, 60)).toBeNull()
      expect(densityHintOf(110, null)).toBeNull()
      expect(densityHintOf(null, null)).toBeNull()
      expect(densityHintOf(undefined, 60)).toBeNull()
      expect(densityHintOf(0, 60)).toBeNull()
      expect(densityHintOf(110, 0)).toBeNull()
      expect(densityHintOf(-5, 60)).toBeNull()
      expect(densityHintOf(110, Number.NaN)).toBeNull()
    })
  })

  describe("C. scriptInitPayloadOf：写剧本请求参数组装", () => {
    const episode = preview({ ep: 2, targetSeconds: 60 })
    const planSummary: FlowPlanSummary = {
      planId: "plan-abc",
      revision: 3,
      episodeCount: 1,
      episodes: [episode],
    }

    function payloadOf(target: number | null, opts?: { styleBase?: string; styleGroup?: string }) {
      return scriptInitPayloadOf({
        dramaName: "雨夜来客",
        dramaPath: "/dramas/x",
        styleBase: opts?.styleBase ?? "BASE",
        styleGroup: opts?.styleGroup ?? "P01",
        seam: "末帧回流",
        episode: preview({ ep: 1, targetSeconds: target }),
        plan: planSummary,
      })
    }

    it("按这一集的目标时长带上 target_duration，其余字段逐字对齐", () => {
      expect(
        payloadOf(60),
      ).toEqual({
        name: "雨夜来客",
        novel_text: "",
        novel_is_explicit: false,
        style_base: "BASE",
        style_group: "P01",
        seam_strategy: "末帧回流",
        ep: 1,
        dramaPath: "/dramas/x",
        novel_mode: "auto",
        plan_id: "plan-abc",
        plan_revision: 3,
        target_duration: 60,
      })
    })

    it("没选画风时画风整组不传（写剧本不拦画风），也没有 style_override", () => {
      const payload = payloadOf(60, { styleBase: "", styleGroup: "" })
      expect("style_base" in payload).toBe(false)
      expect("style_group" in payload).toBe(false)
      expect("style_override" in payload).toBe(false)
    })

    it("后端没给目标时长时不带 target_duration（由后端回退全局默认）", () => {
      const payload = payloadOf(null)
      expect("target_duration" in payload).toBe(false)
    })

    it("目标时长非法（0 / 负数）同样不带字段，绝不补造默认值", () => {
      expect("target_duration" in payloadOf(0)).toBe(false)
      expect("target_duration" in payloadOf(-60)).toBe(false)
    })
  })
})

/* ------------------------------------------------------------------------ *
 * 分集规划模式（C-FE-MODE@1）
 * 产品统一忠实转写：DEFAULT_PLAN_MODE 固定 faithful，随下一次分集规划请求
 * 以 mode 字段发送；planModeOf/planModePayload 归一化逻辑与签名不变。
 * ------------------------------------------------------------------------ */
describe("分集规划模式：DEFAULT_PLAN_MODE / planModeOf / planModePayload", () => {
  it("默认值是 faithful（忠实转写），未知/缺省输入一律回退 faithful", () => {
    expect(DEFAULT_PLAN_MODE).toBe("faithful")
    expect(planModeOf(undefined)).toBe("faithful")
    expect(planModeOf(null)).toBe("faithful")
    expect(planModeOf("")).toBe("faithful")
    expect(planModeOf("bogus")).toBe("faithful")
    expect(planModeOf(42)).toBe("faithful")
  })

  it("合法值原样保留，不做多余转换", () => {
    expect(planModeOf("faithful")).toBe("faithful")
    expect(planModeOf("adapted")).toBe("adapted")
  })

  it("默认 payload 带 mode: faithful，且只有 mode 一个键", () => {
    expect(planModePayload(DEFAULT_PLAN_MODE)).toEqual({ mode: "faithful" })
    // 不得夹带其他字段污染规划请求体
    expect(Object.keys(planModePayload(DEFAULT_PLAN_MODE))).toEqual(["mode"])
  })

  it("固定忠实转写口径 payload 带 mode: faithful，同样只有 mode 一个键", () => {
    expect(planModePayload("faithful")).toEqual({ mode: "faithful" })
    expect(Object.keys(planModePayload("faithful"))).toEqual(["mode"])
  })
})
/* ------------------------------------------------------------------------ *
 * 「重新做」：单一入口的发起参数与自动连写前置
 *
 * 一次弹窗完成「作废清单确认 + 拆集方式选择」；确认后固定走 replan 重拆，
 * 拆完无条件连写全部（复用既有连写队列），写完停在审核。
 * 旧的「重新拆 / 全部重来」两个入口与「这次要不要连写」标志位已删除：
 * A 段覆盖替代它们的 replanRequest，B 段用返回值形状证明标志位真的不在了。
 * ------------------------------------------------------------------------ */
describe("重新做：replanRequest / autoWriteBlockReasonOf", () => {
  describe("A. replanRequest：确认后的整链发起参数", () => {
    it("固定走 replan（重拆）；载荷恒为空", () => {
      expect(replanRequest()).toEqual({ chainMode: "replan", splitPayload: {} })
      expect(replanRequest().chainMode).toBe("replan")
      expect(replanRequest().splitPayload).toEqual({})
    })

    it("集数只走智能推荐：splitPayload 恒为 {}，不含 episode_count", () => {
      const request = replanRequest()
      expect("episode_count" in request.splitPayload).toBe(false)
      expect(Object.keys(request.splitPayload)).toEqual([])
    })

    it("重复调用形状稳定：永远只有 chainMode 与空载荷", () => {
      for (const _ of [0, 1, 12]) {
        expect(replanRequest()).toEqual({ chainMode: "replan", splitPayload: {} })
      }
    })
  })

  describe("B. 单一入口：请求里不再有「是否连写」的开关", () => {
    // 旧 shouldAutoWriteAfterPlan 的全部语义就是「这次要不要连写」。合并后 replan
    // 恒连写，标志位已从类型与实现中删除；这里用「返回值形状 + 全输入矩阵」做等价覆盖，
    // 防止有人把开关偷偷加回来（加回来就必须改这里，改不动就是契约被破坏）。
    it("返回值只有 chainMode 与 splitPayload 两个键，没有任何连写开关", () => {
      const request = replanRequest()
      expect(Object.keys(request).sort()).toEqual(["chainMode", "splitPayload"])
      expect("autoWrite" in request).toBe(false)
      expect("shouldAutoWrite" in request).toBe(false)
      expect(request.chainMode).toBe("replan")
    })

    it("任何调用时机 chainMode 恒为 replan（不存在「拆完不写」的请求）", () => {
      for (let attempt = 0; attempt < 6; attempt += 1) {
        expect(replanRequest().chainMode).toBe("replan")
      }
    })

    it("不接收任何入参：历史集数/拆集方式入参已无从传入（防御契约）", () => {
      expect(replanRequest.length).toBe(0)
      expect(replanRequest().splitPayload).toEqual({})
    })
  })

  describe("C. autoWriteBlockReasonOf：自动连写的启动前置（不满足必须如实说明）", () => {
    const runnable = {
      llmActive: false,
    }

    it("前置满足（没有互斥、计划里有集）→ null，直接开写", () => {
      expect(autoWriteBlockReasonOf({ ...runnable, episodeCount: 12 })).toBeNull()
      expect(autoWriteBlockReasonOf({ ...runnable, episodeCount: 1 })).toBeNull()
    })

    it("计划里没有集 → 说明原因，绝不静默", () => {
      expect(autoWriteBlockReasonOf({ ...runnable, episodeCount: 0 })).toBe(
        "分集里没有第 1 集，请重新拆",
      )
      expect(autoWriteBlockReasonOf({ ...runnable, episodeCount: -2 })).toBe(
        "分集里没有第 1 集，请重新拆",
      )
    })

    it("大模型请求在跑 → 说明原因，绝不静默（连写只此一条，不另起队列）", () => {
      expect(
        autoWriteBlockReasonOf({ ...runnable, llmActive: true, episodeCount: 12 }),
      ).toBe("还有别的任务在跑，等它停下来再连写")
    })
  })
})
/* ------------------------------------------------------------------------ *
 * 停止动作：按阶段分流（写剧本温和停止，分集取消 job）
 *
 * 「停止」是用户最顺手的动作，但两种阶段的正确收尾方式不同：
 * 分集是单个长任务，取消服务端 job 才有意义；写剧本是按集提交的，
 * 中断当前集只会丢这一集进度——那里只置停止标志，当前集写完即停。
 * 纯函数断言：四态各覆盖一次，并锁死「写剧本绝不落到 cancel_job」。
 * ------------------------------------------------------------------------ */
describe("stopActionOf：按阶段分流的停止动作", () => {
  it("写剧本 → 温和停止（当前集写完即停，不中断在跑的请求）", () => {
    expect(stopActionOf("write_script")).toBe("gentle_batch_stop")
  })

  it("分集 → 取消服务端 job（单个长任务，取消才有意义）", () => {
    expect(stopActionOf("plan_episodes")).toBe("cancel_job")
  })

  it("出分镜 / 资产清单 → 取消模型请求", () => {
    expect(stopActionOf("storyboard")).toBe("cancel_llm")
    expect(stopActionOf("asset_list")).toBe("cancel_llm")
  })

  it("读原著 / 无阶段（null）→ 丢弃本地这一轮（本地解析，没有独立取消接口）", () => {
    expect(stopActionOf("read_source")).toBe("drop_local")
    expect(stopActionOf(null)).toBe("drop_local")
  })

  it("全阶段对照表：每个 step 只落一个动作，绝不串味", () => {
    const table: Array<[FlowStep | null, StopAction]> = [
      ["plan_episodes", "cancel_job"],
      ["write_script", "gentle_batch_stop"],
      ["storyboard", "cancel_llm"],
      ["asset_list", "cancel_llm"],
      ["read_source", "drop_local"],
      [null, "drop_local"],
    ]
    for (const [step, expected] of table) {
      expect(stopActionOf(step)).toBe(expected)
    }
  })
})

/* ------------------------------------------------------------------------ *
 * 温和停止的兜底：连续无输出 → 升级为立即中断
 *
 * 原意是「本集写完就停」，但模型侧可能一个字节都不吐，当前集永远写不完，
 * 温和停止就永远不生效（点停止没反应）。判定口径：
 * 已请求温和停止 + 当前集仍在进行 + 距最后一段模型输出 ≥ 90 秒。
 * 计时起点是「最后一段输出到达时间」，不是「点击停止的时间」。
 * ------------------------------------------------------------------------ */
describe("shouldEscalateGentleStop：温和停止的 90 秒兜底", () => {
  /** 固定起点：断言只看差值，不依赖真实时钟 */
  const lastStreamAt = 1_700_000_000_000

  it("没请求温和停止：无论多久没输出都不升级（绝不主动中断请求）", () => {
    expect(
      shouldEscalateGentleStop({
        gentleStopRequested: false,
        streaming: true,
        lastStreamAt,
        now: lastStreamAt + 10 * GENTLE_STOP_IDLE_MS,
      }),
    ).toBe(false)
  })

  it("请求了停止但仍在正常吐字：不升级（本集写完再停的原意保留）", () => {
    expect(
      shouldEscalateGentleStop({
        gentleStopRequested: true,
        streaming: true,
        lastStreamAt,
        now: lastStreamAt + 10_000,
      }),
    ).toBe(false)
  })

  it("请求了停止 + 连续 90 秒没有新输出：升级为立即中断", () => {
    expect(
      shouldEscalateGentleStop({
        gentleStopRequested: true,
        streaming: true,
        lastStreamAt,
        now: lastStreamAt + GENTLE_STOP_IDLE_MS,
      }),
    ).toBe(true)
    expect(
      shouldEscalateGentleStop({
        gentleStopRequested: true,
        streaming: true,
        lastStreamAt,
        now: lastStreamAt + 5 * GENTLE_STOP_IDLE_MS,
      }),
    ).toBe(true)
  })

  it("边界：89.9 秒不升级，90.0 秒整升级", () => {
    const nearly = {
      gentleStopRequested: true,
      streaming: true,
      lastStreamAt,
    }
    expect(shouldEscalateGentleStop({ ...nearly, now: lastStreamAt + 89_900 })).toBe(false)
    expect(shouldEscalateGentleStop({ ...nearly, now: lastStreamAt + 90_000 })).toBe(true)
  })

  it("当前集已不在进行中（streaming=false）：没有可中断的对象，不升级", () => {
    expect(
      shouldEscalateGentleStop({
        gentleStopRequested: true,
        streaming: false,
        lastStreamAt,
        now: lastStreamAt + GENTLE_STOP_IDLE_MS,
      }),
    ).toBe(false)
  })

  it("阈值可注入（默认取常量）；没有计时起点（lastStreamAt≤0）不升级", () => {
    expect(GENTLE_STOP_IDLE_MS).toBe(90_000)
    expect(GENTLE_STOP_CHECK_INTERVAL_MS).toBe(5_000)
    // idleMs 注入优先：30 秒口径下 31 秒即升级
    expect(
      shouldEscalateGentleStop({
        gentleStopRequested: true,
        streaming: true,
        lastStreamAt,
        now: lastStreamAt + 31_000,
        idleMs: 30_000,
      }),
    ).toBe(true)
    // 还没发出请求（起点为 0）时宁可继续等，也不能在没收到数据前误杀
    for (const missing of [0, -1, Number.NaN]) {
      expect(
        shouldEscalateGentleStop({
          gentleStopRequested: true,
          streaming: true,
          lastStreamAt: missing,
          now: lastStreamAt + GENTLE_STOP_IDLE_MS,
        }),
      ).toBe(false)
    }
  })
})
/* ------------------------------------------------------------------------ *
 * 分镜提醒通道：warnings 与 issues 严格分离（契约 C-BOARD-UI@1）
 *
 * B1 warningsOf 归一化；B2 error 事件把提醒落到独立状态、红色文案不含提醒；
 * B3 无提醒时行为不变且清掉上一轮残留；
 * B4 done 提醒可读、重复 done 返回原引用、不带提醒时删除旧提醒；
 * B5 started / reset / replan 的清空与原引用条件。
 * 全部为纯函数断言：零网络、零 DOM。
 * ------------------------------------------------------------------------ */
describe("分镜提醒：warningsOf 与 storyboardWarnings 独立落账", () => {
  const autoFillWarning = "已自动补齐 1 个段末 end_frame（按动作终态生成）（不拦截）"
  const speechWarning =
    "镜 4 台词 22 字放在 4.0 秒的镜头里（约 5.5 字/秒）——配音可能稍赶；成片以实际时长为准，也可把 dur 延长到 5.5 秒（不拦截）"

  describe("B1. warningsOf 归一化", () => {
    it("只留非空字符串；缺失 / 非数组 / 非字符串一律当没给，绝不补造", () => {
      expect(warningsOf({ warnings: ["a", " ", 3, null, "b"] })).toEqual(["a", "b"])
      expect(warningsOf({})).toEqual([])
      expect(warningsOf({ warnings: [] })).toEqual([])
      expect(warningsOf({ warnings: null })).toEqual([])
      expect(warningsOf({ warnings: "已自动补齐 1 个段末 end_frame（不拦截）" })).toEqual([])
      expect(warningsOf({ warnings: { 0: "a" } })).toEqual([])
      expect(warningsOf({ warnings: [1, 2, "  ", ""] })).toEqual([])
    })
  })

  describe("B2. error 事件带 warnings：落独立状态，红色消息只拼真错误", () => {
    it("warnings 进 storyboardWarnings[ep]；issues 不因该事件被写入；消息文本不含提醒", () => {
      const state = run(
        { type: "storyboard_started", ep: 1 },
        {
          type: "storyboard_event",
          ep: 1,
          event: "error",
          data: {
            stage: "validating",
            error: "出分镜没成功",
            issues: ["真错误 A"],
            warnings: [autoFillWarning],
          },
        },
      )
      expect(state.storyboardWarnings[1]).toEqual([autoFillWarning])
      // 真错误仍由页面层的 storyboard_failed 落账，这里不抢写
      expect(state.storyboardIssues[1]).toBeUndefined()
      expect(last(state).kind).toBe("error")
      expect(last(state).text).toBe("出分镜没成功\n· 真错误 A")
      expect(last(state).text).not.toContain(autoFillWarning)
      expect(last(state).text).not.toContain("不拦截")
    })

    it("同一报错重复到达（相同提醒）幂等：提醒内容不变", () => {
      const first = reduceFlow(initialFlowState, {
        type: "storyboard_event",
        ep: 2,
        event: "error",
        data: { error: "出分镜没成功", issues: [], warnings: [autoFillWarning] },
      })
      const again = reduceFlow(first, {
        type: "storyboard_event",
        ep: 2,
        event: "error",
        data: { error: "出分镜没成功", issues: [], warnings: [autoFillWarning] },
      })
      expect(again.storyboardWarnings[2]).toEqual([autoFillWarning])
    })
  })

  describe("B3. 没有 warnings 时行为不变，且清掉上一轮残留", () => {
    it("storyboard_failed 只带 issues：不造提醒键，原因落账，消息文本与旧实现逐字一致", () => {
      const withWarning = run(
        { type: "storyboard_started", ep: 2 },
        { type: "storyboard_done", ep: 2, warnings: [autoFillWarning] },
      )
      expect(withWarning.storyboardWarnings[2]).toEqual([autoFillWarning])

      const failed = reduceFlow(withWarning, {
        type: "storyboard_failed",
        ep: 2,
        issues: ["镜头时长合计 44.0 秒，不在 52~80秒"],
      })
      expect(failed.storyboardStatus[2]).toBe("failed")
      expect(failed.storyboardIssues).toEqual({ 2: ["镜头时长合计 44.0 秒，不在 52~80秒"] })
      expect(failed.storyboardWarnings).toEqual({})

      const eventState = reduceFlow(failed, {
        type: "storyboard_event",
        ep: 2,
        event: "error",
        data: { stage: "validating", error: "出分镜没成功", issues: ["真错误 A"] },
      })
      expect(last(eventState).text).toBe(issueTextOf("出分镜没成功", ["真错误 A"]))
      expect(eventState.storyboardWarnings).toEqual({})
    })
  })

  describe("B4. done 提醒可读、重复 done 返回原引用、不带提醒时删除旧提醒", () => {
    it("done 带 warnings 可读到，状态为 done", () => {
      const started = reduceFlow(initialFlowState, { type: "storyboard_started", ep: 1 })
      const done = reduceFlow(started, {
        type: "storyboard_done",
        ep: 1,
        warnings: [autoFillWarning, speechWarning],
      })
      expect(done.storyboardStatus[1]).toBe("done")
      expect(done.storyboardWarnings[1]).toEqual([autoFillWarning, speechWarning])
    })

    it("重复 done（提醒逐条相同）返回同一引用", () => {
      const done = run(
        { type: "storyboard_started", ep: 1 },
        { type: "storyboard_done", ep: 1, warnings: [autoFillWarning] },
      )
      expect(
        reduceFlow(done, { type: "storyboard_done", ep: 1, warnings: [autoFillWarning] }),
      ).toBe(done)

      // 都不带提醒的重复 done 同样不造新对象（既有 toBe 断言的口径）
      const plain = run(
        { type: "storyboard_started", ep: 4 },
        { type: "storyboard_done", ep: 4 },
      )
      expect(reduceFlow(plain, { type: "storyboard_done", ep: 4 })).toBe(plain)
    })

    it("提醒不同则造新对象；done 不带提醒时删除该集旧提醒", () => {
      const done = run(
        { type: "storyboard_started", ep: 1 },
        { type: "storyboard_done", ep: 1, warnings: [autoFillWarning] },
      )
      const changed = reduceFlow(done, {
        type: "storyboard_done",
        ep: 1,
        warnings: [speechWarning],
      })
      expect(changed).not.toBe(done)
      expect(changed.storyboardWarnings[1]).toEqual([speechWarning])

      const cleared = reduceFlow(changed, { type: "storyboard_done", ep: 1 })
      expect(cleared.storyboardWarnings).toEqual({})
      expect(cleared.storyboardStatus[1]).toBe("done")
    })
  })

  describe("B5. started / reset / replan 清空提醒", () => {
    it("storyboard_started 删除该集提醒（重出即新一轮）", () => {
      const done = run(
        { type: "storyboard_started", ep: 3 },
        { type: "storyboard_done", ep: 3, warnings: [autoFillWarning] },
      )
      const restarted = reduceFlow(done, { type: "storyboard_started", ep: 3 })
      expect(restarted.storyboardStatus[3]).toBe("running")
      expect(restarted.storyboardWarnings).toEqual({})
      // 已在 running 的集再发 started 不改状态
      expect(reduceFlow(restarted, { type: "storyboard_started", ep: 3 })).toBe(restarted)
    })

    it("storyboard_reset 删除提醒；状态 / 原因 / 镜头摘要 / 提醒都无记录时返回原引用", () => {
      const failed = run(
        { type: "storyboard_started", ep: 2 },
        { type: "storyboard_failed", ep: 2, issues: ["真错误 A"], warnings: [autoFillWarning] },
      )
      expect(failed.storyboardWarnings[2]).toEqual([autoFillWarning])
      const reset = reduceFlow(failed, { type: "storyboard_reset", ep: 2 })
      expect(reset.storyboardWarnings).toEqual({})
      expect(reset.storyboardIssues).toEqual({})
      expect(reduceFlow(reset, { type: "storyboard_reset", ep: 2 })).toBe(reset)

      // 只剩提醒残留的集：reset 仍要真正清掉，不得原引用返回
      const onlyWarning = reduceFlow(initialFlowState, {
        type: "storyboard_event",
        ep: 5,
        event: "error",
        data: { error: "出分镜没成功", issues: [], warnings: [autoFillWarning] },
      })
      const cleared = reduceFlow(onlyWarning, { type: "storyboard_reset", ep: 5 })
      expect(cleared).not.toBe(onlyWarning)
      expect(cleared.storyboardWarnings).toEqual({})
    })

    it("replan 后 storyboardWarnings 为空对象", () => {
      const before = run(
        { type: "storyboard_started", ep: 1 },
        { type: "storyboard_done", ep: 1, warnings: [autoFillWarning] },
      )
      const after = reduceFlow(before, { type: "replan" })
      expect(after.storyboardWarnings).toEqual({})
    })
  })
})
/* ------------------------------------------------------------------------ *
 * 视频提示词：三态文案与状态落账（C-FRONTEND-PROMPTS@1）
 *
 * 状态真源始终是后端的编译锁判定；这里只验证前端的文案映射与
 * 「后端结果 → 内存缓存」的落账规则。全部为纯函数断言：零网络、零 DOM。
 * ------------------------------------------------------------------------ */
describe("显式补全与免费编译的前端契约", () => {
  afterEach(() => vi.unstubAllGlobals())

  const preflight: PromptsPreflightResponse = {
    ok: true, ep: 1, can_compile: false, prompts_status: "missing", prompts_note: "",
    model_file: "h3.model.json", model_missing: true, blockers: [], warnings: [],
    can_complete: true, missing_fields: ["SEG-01.visual"], incomplete_segments: ["SEG-01"],
    readiness: "needs_completion",
  }
  const partial: StoryboardCompletionResponse = {
    ok: false, saved: true, complete: false, missing_fields: ["SEG-02.audio"],
    attempts: [{ segment: "SEG-02", attempt: 2 }], written: ["SEG-01.visual"], skipped: [],
    error: "SEG-02 仍缺音频", uses_model: true, prompts_status: "stale", prompts_note: "源已更新",
  }

  it("can_complete 与旧 h3.model 缺失响应显示补全，显式 false 不被覆盖", () => {
    expect(novelFlow.canCompleteStoryboard(preflight)).toBe(true)
    expect(novelFlow.canCompleteStoryboard({ ...preflight, can_complete: undefined })).toBe(true)
    expect(novelFlow.canCompleteStoryboard({ ...preflight, can_complete: false })).toBe(false)
    expect(novelFlow.canCompleteStoryboard(undefined)).toBe(false)
    expect(novelFlow.canCompleteStoryboard({
      ...preflight, model_missing: false, can_complete: undefined,
      blockers: [{ level: "FAIL", gate: "source", code: "missing_h3.model", message: "缺失 h3.model", hint: "请补全", location: {} }],
    })).toBe(true)
    expect(promptStateLabel("missing", preflight).label).toBe("内容待补全")
    expect(promptStateLabel("stale", {
      ...preflight,
      readiness: "draft",
      can_rebuild_model: true,
      can_compile: false,
    })).toEqual({ label: "分镜模型未生成（可免费重建）", tone: "muted" })
  })

  it("确认说明明确限次、费用、保留有效内容且不自动编译或成片", () => {
    const text = novelFlow.STORYBOARD_COMPLETION_CONFIRMATION
    for (const expected of ["仅补全缺失字段", "保留已有有效字段和段落", "每个受影响段最多调用模型 2 次", "模型费用", "不全文重写", "不自动编译", "不代表自动成片", "媒体验证"]) {
      expect(text).toContain(expected)
    }
  })

  it("补全成功不掩盖资产或时长阻断，显示服务端诊断与 hint", () => {
    const blocked: PromptsPreflightResponse = {
      ...preflight, model_missing: false, can_complete: false, missing_fields: [], readiness: "blocked",
      blockers: [{ level: "FAIL", gate: "assets", code: "missing_asset", message: "资产缺失", hint: "请锁定清单", location: {} }],
      warnings: [{ level: "WARN", gate: "time", code: "duration", message: "时长偏短", hint: "请检查段长", location: {} }],
    }
    expect(promptStateLabel("missing", blocked)).toEqual({ label: "校验未通过（1 项）", tone: "destructive" })
    expect(novelFlow.promptPreflightNotices(blocked)).toEqual(["阻断（FAIL）：资产缺失；请锁定清单", "提醒（WARN）：时长偏短；请检查段长"])
  })

  it("付费补全只调用 complete_only 接口，携带 request_id 与取消 signal", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ...partial, ok: true, complete: true }), { status: 200 }))
    vi.stubGlobal("fetch", fetchMock)
    const controller = new AbortController()
    await api.completeStoryboard(1, "/test/drama", { requestId: "complete-1", signal: controller.signal })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("/api/storyboard/regenerate-episode-h3")
    expect(JSON.parse(init.body)).toEqual({ ep: 1, drama: "/test/drama", complete_only: true, request_id: "complete-1" })
    expect(init.signal).toBe(controller.signal)
  })

  it("422 保留 saved、written、attempts 与缺项，部分结果不报完成", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify(partial), { status: 422 })))
    const error = await api.completeStoryboard(1, "/test/drama").catch((value: unknown) => value)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).body).toEqual(partial)
    const result = novelFlow.storyboardCompletionOf((error as ApiError).body)
    expect(result).toEqual(partial)
    expect(novelFlow.storyboardCompletionNotices(result!)).toEqual([
      "部分补全已保存；内容待补全，尚未编译提示词。", "SEG-02 仍缺音频",
    ])
    expect(novelFlow.storyboardCompletionOf({ error: "network" })).toBeNull()
    const state = reduceFlow(initialFlowState, { type: "prompt_status", ep: 1, status: result!.prompts_status })
    expect(state.promptStatus[1]).toBe("stale")
    expect(state.storyboardStatus).toEqual({})
  })

  it("未验证的分段不能被旧 can_complete 放行，刷新说明不承诺创作", () => {
    const stale = { ...preflight, can_refresh: true, stale_fields: ["_meta.segment_sources.1"] }
    expect(novelFlow.canCompleteStoryboard(stale)).toBe(false)
    expect(novelFlow.canCompleteStoryboard({ ...stale, can_refresh: false })).toBe(false)
    expect(promptStateLabel("ok", stale).label).toBe("分段资料待刷新")
  })

  it("缺项只显示一次，不删除质量警告或未知模型错误", () => {
    const diagnostic = (code: string, message: string) => ({ level: "FAIL", gate: "h3", code, message, hint: "请检查", location: {} })
    const notices = novelFlow.promptPreflightNotices({
      ...preflight, missing_fields: ["summary.6", "summary.6", "sound.6"],
      blockers: [diagnostic("h3.model", "H3 模型还有 2 处没填：summary.6、sound.6"),
        diagnostic("preflight.model", "H3 模型还有 2 处没填：summary.6、sound.6"),
        diagnostic("h3.model", "JSON 内容不可读")],
      warnings: [{ ...diagnostic("assets.a6", "空间句缺少方位或结构锚点"), level: "WARN" }],
    })
    expect(notices).toHaveLength(3)
    expect(notices.join(" ").match(/summary\.6/g)).toHaveLength(1)
    expect(notices).toContain("阻断（FAIL）：JSON 内容不可读；请检查")
    expect(notices).toContain("提醒（WARN）：空间句缺少方位或结构锚点；请检查")
  })

  it("免费预检不调用模型、不注入 request_id", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(new Response(JSON.stringify(preflight), { status: 200 })))
    vi.stubGlobal("fetch", fetchMock)
    await api.preflightPrompts(1, "/test/drama")
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(["/api/storyboard/preflight-prompts"])
    for (const [, init] of fetchMock.mock.calls) {
      expect(JSON.parse(init.body)).toEqual({ ep: 1, drama: "/test/drama" })
    }
  })
})

describe("视频提示词：三态文案与状态落账", () => {
  describe("A. 三态文案与色调", () => {
    it("missing / ok / stale 的文案与色调精确匹配契约", () => {
      expect(promptStateLabel("missing")).toEqual({ label: "分镜草稿已保存", tone: "muted" })
      expect(promptStateLabel("ok")).toEqual({ label: "分镜提示词已就绪", tone: "success" })
      expect(promptStateLabel("stale")).toEqual({ label: "分镜已变更，需刷新提示词", tone: "destructive" })
    })
  })

  describe("B. reducer：promptStatus 落账", () => {
    it("initialFlowState 的 promptStatus 为空对象（缺省按 missing 展示）", () => {
      expect(initialFlowState.promptStatus).toEqual({})
    })

    it("prompt_status 单集更新；重复同值保持原引用；非法集号 / 非法状态不改状态", () => {
      const set = reduceFlow(initialFlowState, { type: "prompt_status", ep: 2, status: "stale" })
      expect(set.promptStatus).toEqual({ 2: "stale" })
      expect(reduceFlow(set, { type: "prompt_status", ep: 2, status: "stale" })).toBe(set)
      expect(reduceFlow(set, { type: "prompt_status", ep: 0, status: "ok" })).toBe(set)
      // 运行时坏值：类型层已禁止，这里验证实现不会把它写进状态
      expect(
        reduceFlow(set, { type: "prompt_status", ep: 1, status: "bogus" as unknown as PromptStatus }),
      ).toBe(set)
    })

    it("prompts_restored 批量恢复；跳过非法集号与非法状态；没有变化返回原引用", () => {
      const restored = reduceFlow(initialFlowState, {
        type: "prompts_restored",
        items: [
          { ep: 1, status: "ok" },
          { ep: 2, status: "stale" },
          { ep: 3, status: "missing" },
          { ep: 0, status: "ok" },
          { ep: 4, status: "bogus" as unknown as PromptStatus },
        ],
      })
      expect(restored.promptStatus).toEqual({ 1: "ok", 2: "stale", 3: "missing" })
      expect(
        reduceFlow(restored, { type: "prompts_restored", items: [{ ep: 1, status: "ok" }] }),
      ).toBe(restored)
    })

    it("storyboard_done 带 promptsStatus 时写入；不带时保留旧值", () => {
      const withStatus = run(
        { type: "storyboard_started", ep: 1 },
        { type: "storyboard_done", ep: 1, promptsStatus: "stale" },
      )
      expect(withStatus.promptStatus[1]).toBe("stale")

      // 同一轮再次 done 不带 promptsStatus：旧值必须保留
      const kept = reduceFlow(withStatus, { type: "storyboard_done", ep: 1 })
      expect(kept.promptStatus[1]).toBe("stale")
    })

    it("重复 done 且提示词状态不同时必须造新对象（不能被幂等判断吞掉）", () => {
      const done = run(
        { type: "storyboard_started", ep: 1 },
        { type: "storyboard_done", ep: 1, promptsStatus: "missing" },
      )
      const updated = reduceFlow(done, { type: "storyboard_done", ep: 1, promptsStatus: "ok" })
      expect(updated).not.toBe(done)
      expect(updated.promptStatus[1]).toBe("ok")
    })

    it("storyboard_started / failed / reset 不清 promptStatus（出分镜没成功时提示词没被改动）", () => {
      const withStatus = run(
        { type: "storyboard_started", ep: 2 },
        { type: "storyboard_done", ep: 2, promptsStatus: "ok" },
      )
      const started = reduceFlow(withStatus, { type: "storyboard_started", ep: 2 })
      expect(started.promptStatus[2]).toBe("ok")
      const failed = reduceFlow(withStatus, {
        type: "storyboard_failed",
        ep: 2,
        issues: ["镜头数对不上"],
      })
      expect(failed.promptStatus[2]).toBe("ok")
      const reset = reduceFlow(withStatus, { type: "storyboard_reset", ep: 2 })
      expect(reset.promptStatus[2]).toBe("ok")
    })
  })
})
/* ------------------------------------------------------------------------ *
 * 资产清单提取：流式事件落账与客户端消费（C-ASSET-STREAM@1）
 *
 * 事件顺序由后端冻结：request_started → thinking* → text* →
 * request_finished → done。这里验证两件事：
 * 1) reducer 把思考与 JSON 正文分别合并成一条，标签固定 drama-assets；
 * 2) 客户端按事件名分发，done 交回整份清单，error 交回后端原话。
 * ------------------------------------------------------------------------ */

function assetEvent(event: string, data: Record<string, unknown> = {}): FlowAction {
  return { type: "asset_event", event, data }
}

/** 资产提取的一小段 SSE 报文（事件名 + JSON data），与后端格式一致 */
function sseFrame(event: string, data: Record<string, unknown>): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

/** 一份最小的合法清单（reducer / 客户端都只关心字段名） */
function assetPayload() {
  return {
    ok: true,
    ep: 3,
    locked: false,
    revision: 7,
    migrated: false,
    items: [
      {
        code: "CHR-001",
        kind: "character",
        name: "张三",
        aliases: [],
        purpose: "主角",
        description: "",
        first_ep: 3,
        episodes: [3],
        source: "model",
        state: "ready",
        inherit_from_ep: null,
        has_image: false,
      },
    ],
    notes: [],
    degraded: false,
    degraded_reason: "",
    extracted: { characters: 1, scenes: 0, props: 0 },
  }
}

describe("资产清单提取：流式事件落账", () => {
  it("request_started：状态行进入等待中，消息流留下一条开始提示", () => {
    const state = run(
      assetEvent("request_started", {
        stage: "asset_extract",
        label: "提资产清单",
        model: "demo-model",
      }),
    )

    // 状态行：请求已发出，等模型接手
    expect(state.request).toEqual({ status: "waiting", elapsedMs: null })
    expect(last(state).kind).toBe("progress")
    expect(last(state).text).toBe("开始提资产清单")
    expect(last(state).skill).toEqual(FLOW_SKILLS.assets)
    // 资产提取只是清单步骤，不能把整条链说成「正在跑」
    expect(state.phase).toBe("idle")
  })

  it("thinking 三条：合并成一条淡灰思考消息，标签是 drama-assets", () => {
    const state = run(
      assetEvent("request_started", { stage: "asset_extract" }),
      assetEvent("thinking", { stage: "asset_extract", text: "先看人物。" }),
      assetEvent("thinking", { stage: "asset_extract", text: "再看场景。" }),
      assetEvent("thinking", { stage: "asset_extract", text: "最后看道具。" }),
    )

    const thinking = state.messages.filter((message) => message.kind === "thinking")
    expect(thinking).toHaveLength(1)
    expect(thinking[0].text).toBe("先看人物。再看场景。最后看道具。")
    expect(thinking[0].skill.name).toBe("drama-assets")
    // 第一条思考到达即视为模型已响应
    expect(state.request.status).toBe("streaming")
  })

  it("text 三条：合并成一条正文消息，JSON 原样保留、不串到思考块", () => {
    const chunks = ['{"items":', ' [{"name":', ' "张三"}]}']
    const state = run(
      assetEvent("request_started", { stage: "asset_extract" }),
      assetEvent("thinking", { stage: "asset_extract", text: "先想清楚要提取谁。" }),
      assetEvent("text", { stage: "asset_extract", text: chunks[0] }),
      assetEvent("text", { stage: "asset_extract", text: chunks[1] }),
      assetEvent("text", { stage: "asset_extract", text: chunks[2] }),
    )

    const texts = state.messages.filter((message) => message.kind === "text")
    expect(texts).toHaveLength(1)
    expect(texts[0].text).toBe('{"items": [{"name": "张三"}]}')
    expect(texts[0].skill.name).toBe("drama-assets")
    // 正文绝不拼进思考块：思考块里只有模型的原话
    const thinking = state.messages.filter((message) => message.kind === "thinking")
    expect(thinking).toHaveLength(1)
    expect(thinking[0].text).toBe("先想清楚要提取谁。")
    // 思考块出现在正文之前，顺序不被合并打乱
    expect(state.messages.map((message) => message.kind)).toEqual([
      "progress",
      "thinking",
      "text",
    ])
  })

  it("request_finished：只把状态行收尾为完成，不再追加「已返回」第二条提示", () => {
    const started = run(
      assetEvent("request_started", { stage: "asset_extract" }),
      assetEvent("text", { stage: "asset_extract", text: "{}" }),
    )
    const state = reduceFlow(
      started,
      assetEvent("request_finished", { stage: "asset_extract", ok: true, elapsed_ms: 1200 }),
    )

    expect(state.request).toEqual({ status: "done", elapsedMs: 1200 })
    // 一次提取只有一条过程状态行；结束说明由页面按结果只给一次
    expect(state.messages.filter((message) => message.kind === "progress")).toHaveLength(1)
    expect(last(state).kind).toBe("text")
  })

  it("没有思考事件时不产生空思考块；空正文也不追加消息", () => {
    const state = run(
      assetEvent("request_started", { stage: "asset_extract" }),
      assetEvent("thinking", { stage: "asset_extract", text: "   " }),
      assetEvent("text", { stage: "asset_extract", text: "" }),
      assetEvent("request_finished", { stage: "asset_extract", ok: true, elapsed_ms: 800 }),
    )

    expect(state.messages.some((message) => message.kind === "thinking")).toBe(false)
    expect(state.messages.some((message) => message.kind === "text")).toBe(false)
  })

  it("error：错误消息含后端原话与逐条原因，且不把整条链拖成失败", () => {
    const state = run(
      assetEvent("request_started", { stage: "asset_extract" }),
      assetEvent("error", {
        stage: "asset_extract",
        error: "剧本还没生成",
        issues: ["第 3 集还没审核"],
      }),
    )

    const error = state.messages.find((message) => message.kind === "error")
    expect(error?.text).toContain("剧本还没生成")
    expect(error?.text).toContain("第 3 集还没审核")
    expect(state.request.status).toBe("failed")
    expect(state.phase).toBe("idle")
    expect(state.error).toBe("")
  })

  it("done：缺失 request_finished 时也把状态条收尾，已收尾则保持原引用", () => {
    const waiting = run(
      assetEvent("request_started", { stage: "asset_extract" }),
      assetEvent("text", { stage: "asset_extract", text: "{}" }),
    )
    const settled = reduceFlow(waiting, assetEvent("done", { stage: "asset_extract" }))
    expect(settled.request.status).toBe("done")

    const finished = reduceFlow(
      waiting,
      assetEvent("request_finished", { stage: "asset_extract", ok: true, elapsed_ms: 900 }),
    )
    expect(reduceFlow(finished, assetEvent("done", { stage: "asset_extract" }))).toBe(finished)
  })

  it("cancelled：落一条中性说明，不报错也不把整条链拖成失败", () => {
    const state = run(
      assetEvent("request_started", { stage: "asset_extract" }),
      assetEvent("thinking", { stage: "asset_extract", text: "先看人物。" }),
      // 后端取消时可能先发一条 ok:false 的 request_finished，状态条不能被它说成失败
      assetEvent("request_finished", { stage: "asset_extract", ok: false, elapsed_ms: 300 }),
      assetEvent("cancelled", { stage: "asset_extract" }),
    )

    expect(last(state).kind).toBe("progress")
    expect(last(state).text).toBe("已停止，已保留能识别到的资产")
    expect(state.messages.some((message) => message.kind === "error")).toBe(false)
    // 停止不是失败：请求状态回到空闲，阶段不受影响
    expect(state.request).toEqual({ status: "idle", elapsedMs: null })
    expect(state.phase).toBe("idle")
  })

  it("正常一轮只有一条过程状态行，结束时不再重复同一件事", () => {
    const state = run(
      assetEvent("request_started", { stage: "asset_extract" }),
      assetEvent("thinking", { stage: "asset_extract", text: "先看人物。" }),
      assetEvent("text", { stage: "asset_extract", text: "{}" }),
      assetEvent("request_finished", { stage: "asset_extract", ok: true, elapsed_ms: 1200 }),
      assetEvent("done", { stage: "asset_extract" }),
    )

    const progress = state.messages.filter((message) => message.kind === "progress")
    expect(progress).toHaveLength(1)
    expect(progress[0].text).toBe("开始提资产清单")
  })

  it("done 降级完成：覆盖先到的 ok:false，状态条说「已降级完成」", () => {
    const state = run(
      assetEvent("request_started", { stage: "asset_extract" }),
      assetEvent("text", { stage: "asset_extract", text: "## 人物" }),
      // 模型解析失败时后端会先发 ok:false
      assetEvent("request_finished", { stage: "asset_extract", ok: false, elapsed_ms: 1590 }),
      assetEvent("done", {
        stage: "asset_extract",
        ep: 3,
        index: 1,
        total: 1,
        payload: {
          summary: { total: 1, succeeded: 0, degraded: 1, failed: 0, stopped_at_ep: null },
          episodes: [{ ep: 3, ok: true, degraded: true, degraded_reason: "模型没返回 JSON" }],
        },
      }),
    )

    expect(state.request.status).toBe("done")
    expect(state.request.degraded).toBe(true)
    expect(requestStatusText(state.request)).toBe(
      "已降级完成：模型这一步没成功，已用规则结果兜底，清单已保存",
    )
  })

  it("同批有集真失败：整轮保持失败，不被降级完成盖过去", () => {
    const state = run(
      assetEvent("request_started", { stage: "asset_extract" }),
      assetEvent("request_finished", { stage: "asset_extract", ok: false, elapsed_ms: 2000 }),
      assetEvent("done", {
        stage: "asset_extract",
        ep: 3,
        payload: {
          summary: { total: 2, succeeded: 0, degraded: 1, failed: 1, stopped_at_ep: 4 },
          episodes: [
            { ep: 3, ok: true, degraded: true },
            { ep: 4, ok: false, degraded: false },
          ],
        },
      }),
    )

    expect(state.request.status).toBe("failed")
  })

  it("error / request_failed：状态条带真实原因，不再只剩兜底文案", () => {
    const errored = run(
      assetEvent("error", {
        stage: "asset_extract",
        error: "提资产清单没成功：剧本还没生成",
      }),
    )
    expect(errored.request.status).toBe("failed")
    expect(requestStatusText(errored.request)).toBe("提资产清单没成功：剧本还没生成")

    const network = reduceFlow(initialFlowState, {
      type: "request_failed",
      detail: "HTTP 502",
    })
    expect(network.request.status).toBe("failed")
    expect(requestStatusText(network.request)).toBe("HTTP 502")
  })
})

describe("资产清单提取：面板停止入口", () => {
  it("只在提取中显示；正在停时禁用并换成「正在停…」", () => {
    expect(assetPanelStopAction(false, false)).toBeNull()
    expect(assetPanelStopAction(false, true)).toBeNull()
    expect(assetPanelStopAction(true, false)).toEqual({ label: "停止", disabled: false })
    expect(assetPanelStopAction(true, true)).toEqual({ label: "正在停…", disabled: true })
  })
})

describe("资产清单提取：客户端消费流式响应", () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it("按事件顺序回调，done 时 resolve payload 供页面应用", async () => {
    const payload = assetPayload()
    const body = [
      sseFrame("request_started", { stage: "asset_extract", label: "提资产清单", model: "m" }),
      sseFrame("thinking", { stage: "asset_extract", text: "先看人物。" }),
      sseFrame("text", { stage: "asset_extract", text: '{"items":[]}' }),
      sseFrame("request_finished", { stage: "asset_extract", ok: true, elapsed_ms: 1200 }),
      sseFrame("done", { stage: "asset_extract", payload }),
    ].join("")
    const fetchMock = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) =>
        new Response(body, {
          status: 200,
          headers: { "content-type": "text/event-stream" },
        }),
    )
    vi.stubGlobal("fetch", fetchMock)

    const seen: string[] = []
    const result = await api.streamAssetExtract("D:/dramas/demo", 3, {
      onEvent: (event) => seen.push(event),
    })

    expect(seen).toEqual(["request_started", "thinking", "text", "request_finished", "done"])
    expect(result.cancelled).toBe(false)
    expect(result.payload).toEqual(payload)
    expect(result.payload?.items[0]?.name).toBe("张三")
    expect(fetchMock).toHaveBeenCalledTimes(1)
    // 请求带 user 的 project 与集号；Accept 声明要事件流
    const init = fetchMock.mock.calls[0]?.[1] as RequestInit
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe("/api/assets/list/extract")
    expect(init.headers).toMatchObject({ Accept: "text/event-stream" })
    expect(JSON.parse(String(init.body))).toEqual({ project: "D:/dramas/demo", ep: 3 })
  })

  it("重新提取带 force：请求体仍是单集 ep，不换成 eps（一章一条工作流）", async () => {
    const payload = assetPayload()
    const body = [
      sseFrame("request_started", { stage: "asset_extract" }),
      sseFrame("done", { stage: "asset_extract", payload }),
    ].join("")
    const fetchMock = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) =>
        new Response(body, {
          status: 200,
          headers: { "content-type": "text/event-stream" },
        }),
    )
    vi.stubGlobal("fetch", fetchMock)

    await api.streamAssetExtract("D:/dramas/demo", 1, {}, undefined, true)

    const init = fetchMock.mock.calls[0]?.[1] as RequestInit
    const parsed = JSON.parse(String(init.body))
    expect(parsed).toEqual({ project: "D:/dramas/demo", ep: 1, force: true })
    // 单集路径绝不能带 eps：多集分支的「清单已锁定」门禁不该落在单章重新提取上
    expect(parsed).not.toHaveProperty("eps")
  })

  it("请求体带 request_id（与其它流式请求同源），AbortSignal 原样交给 fetch", async () => {
    const payload = assetPayload()
    const body = [
      sseFrame("request_started", { stage: "asset_extract" }),
      sseFrame("done", { stage: "asset_extract", payload }),
    ].join("")
    const fetchMock = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) =>
        new Response(body, {
          status: 200,
          headers: { "content-type": "text/event-stream" },
        }),
    )
    vi.stubGlobal("fetch", fetchMock)

    const controller = new AbortController()
    await api.streamAssetExtract(
      "D:/dramas/demo",
      3,
      {},
      { requestId: "rid-123", signal: controller.signal },
    )

    const init = fetchMock.mock.calls[0]?.[1] as RequestInit
    expect(JSON.parse(String(init.body))).toEqual({
      project: "D:/dramas/demo",
      ep: 3,
      request_id: "rid-123",
    })
    expect(init.signal).toBe(controller.signal)
  })

  it("AbortSignal：abort 后立即结束等待，不靠服务端跑满", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        (_input: RequestInfo | URL, init?: RequestInit) =>
          new Promise<Response>((_resolve, reject) => {
            init?.signal?.addEventListener("abort", () => {
              reject(new DOMException("The operation was aborted.", "AbortError"))
            })
          }),
      ),
    )

    const controller = new AbortController()
    const pending = api.streamAssetExtract(
      "D:/dramas/demo",
      3,
      {},
      { requestId: "rid-stop", signal: controller.signal },
    )
    controller.abort()

    await expect(pending).rejects.toThrow(/abort/i)
  })

  it("cancelled 事件：不报「中断」，用降级 payload 收尾并交回取消标记", async () => {
    const payload = {
      ...assetPayload(),
      items: [],
      notes: ["已停止：只保留了能确认的资产"],
    }
    const body = [
      sseFrame("request_started", { stage: "asset_extract" }),
      sseFrame("thinking", { stage: "asset_extract", text: "先看人物。" }),
      sseFrame("cancelled", { stage: "asset_extract", payload }),
    ].join("")
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async (_input: RequestInfo | URL, _init?: RequestInit) =>
          new Response(body, {
            status: 200,
            headers: { "content-type": "text/event-stream" },
          }),
      ),
    )

    const seen: string[] = []
    const result = await api.streamAssetExtract("D:/dramas/demo", 3, {
      onEvent: (event) => seen.push(event),
    })

    expect(seen).toEqual(["request_started", "thinking", "cancelled"])
    expect(result.cancelled).toBe(true)
    expect(result.payload?.items).toEqual([])
    expect(result.payload?.notes).toEqual(["已停止：只保留了能确认的资产"])
  })

  it("error 事件：reject 后端原话，describeRequestError 可直接展示", async () => {
    const body = sseFrame("error", {
      stage: "asset_extract",
      error: "剧本还没生成",
      issues: ["第 3 集还没审核"],
    })
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(body, {
            status: 200,
            headers: { "content-type": "text/event-stream" },
          }),
      ),
    )

    await expect(api.streamAssetExtract("D:/dramas/demo", 3)).rejects.toThrow("剧本还没生成")

    try {
      await api.streamAssetExtract("D:/dramas/demo", 3)
    } catch (error) {
      expect(describeRequestError(error)).toBe("剧本还没生成：第 3 集还没审核")
    }
  })
})
/* ------------------------------------------------------------------------ *
 * C-ASSET-UI-MULTI@1：待提取集 / 成本与汇总文案 / 按集归属 / 多集客户端
 * ------------------------------------------------------------------------ */

/** 多集结果里的一集：默认是成功且空清单，按用例覆盖 */
function extractEpisode(
  overrides: Partial<AssetExtractEpisodeResult> = {},
): AssetExtractEpisodeResult {
  return {
    ep: 1,
    ok: true,
    degraded: false,
    degraded_reason: "",
    revision: 1,
    locked: false,
    migrated: false,
    items: [],
    notes: [],
    extracted: { characters: 0, scenes: 0, props: 0 },
    prompts: { ok: 0, failed: 0, notes: [] },
    ...overrides,
  }
}

/** 多集汇总：默认全部成功、无停止，按用例覆盖 */
function extractSummary(overrides: Partial<AssetExtractSummary> = {}): AssetExtractSummary {
  return {
    total: 3,
    succeeded: 3,
    degraded: 0,
    failed: 0,
    skipped: 0,
    stopped_at_ep: null,
    prompts: { succeeded: 9, failed: 0 },
    ...overrides,
  }
}

describe("待提取集：剧本已写成 + 未锁定，升序", () => {
  const episodes = [
    preview({ ep: 1 }),
    preview({ ep: 2 }),
    preview({ ep: 3 }),
    preview({ ep: 4 }),
    preview({ ep: 5 }),
  ]

  it("两种条件全满足才入选；剧本未写成 / 已锁定分别排除", () => {
    // 1 全满足 → 入选；2 剧本未写成；3 已锁定；4、5 写成且未锁定
    expect(
      pendingExtractEps(
        episodes,
        { 1: "done", 2: "running", 3: "done", 4: "done", 5: "done" },
        { 3: true, 4: false },
      ),
    ).toEqual([1, 4, 5])
  })

  it("返回集号按升序，与 episodes 的到达顺序无关", () => {
    expect(
      pendingExtractEps(
        [preview({ ep: 3 }), preview({ ep: 1 }), preview({ ep: 2 })],
        { 1: "done", 2: "done", 3: "done" },
        {},
      ),
    ).toEqual([1, 2, 3])
  })

  it("locked 明确 false 与完全没有记录都算未锁定", () => {
    expect(
      pendingExtractEps(
        episodes,
        { 1: "done", 2: "done" },
        { 1: false },
      ),
    ).toEqual([1, 2])
  })

  it("没有候选集时返回空数组（多集按钮 N=0）", () => {
    expect(pendingExtractEps([], {}, {})).toEqual([])
    expect(pendingExtractEps(episodes, { 1: "done" }, { 1: true })).toEqual([])
  })
})

describe("多集提取的成本与汇总文案", () => {
  it("成本旁注：N=0 说明没有可提取的集；N>0 给出集数与调用次数", () => {
    expect(assetExtractManyCostNote(0)).toBe("所有已有正式剧本的集都已锁定清单，没有可提取的集")
    expect(assetExtractManyCostNote(3)).toBe("将提取 3 集（每集 1~3 次模型调用，视资产条数）")
  })

  it("无失败、无停止：清单与提示词计数一次给全", () => {
    expect(assetExtractSummaryText(extractSummary())).toBe(
      "清单：成功 3 集 / 降级 0 集 / 失败 0 集；提示词：成功 9 条 / 未生成 0 条",
    )
    expect(
      assetExtractSummaryText(
        extractSummary({ succeeded: 2, degraded: 1, prompts: { succeeded: 4, failed: 2 } }),
      ),
    ).toBe("清单：成功 2 集 / 降级 1 集 / 失败 0 集；提示词：成功 4 条 / 未生成 2 条")
  })

  it("有失败且传了 episodes：逐条点名后端 error 原文，多条用「；」连接", () => {
    const episodes = [
      extractEpisode({ ep: 1 }),
      extractEpisode({ ep: 2, ok: false, error: "提取资产清单失败：模型返回为空" }),
      extractEpisode({ ep: 3, ok: false, error: "提示词没生成" }),
    ]
    expect(
      assetExtractSummaryText(
        extractSummary({ total: 3, succeeded: 1, failed: 2, prompts: { succeeded: 2, failed: 0 } }),
        episodes,
      ),
    ).toBe(
      "清单：成功 1 集 / 降级 0 集 / 失败 2 集；提示词：成功 2 条 / 未生成 0 条" +
        "（第 2 集：提取资产清单失败：模型返回为空；第 3 集：提示词没生成）",
    )
  })

  it("只传 summary（单参数）时仍给出失败计数，不点名、不抛错、不出现 undefined", () => {
    const text = assetExtractSummaryText(
      extractSummary({ succeeded: 2, failed: 1, prompts: { succeeded: 3, failed: 1 } }),
    )
    expect(text).toBe("清单：成功 2 集 / 降级 0 集 / 失败 1 集；提示词：成功 3 条 / 未生成 1 条")
    expect(text).not.toContain("第 1 集")
    expect(text).not.toContain("undefined")
  })

  it("有停止：前缀带停止集号，尾部补未开始的集数", () => {
    expect(
      assetExtractSummaryText(
        extractSummary({ total: 3, succeeded: 1, degraded: 1, skipped: 1, stopped_at_ep: 2 }),
      ),
    ).toBe(
      "已在第 2 集停止：清单：成功 1 集 / 降级 1 集 / 失败 0 集；" +
        "提示词：成功 9 条 / 未生成 0 条；未开始 1 集",
    )
  })
})

describe("多集提取：过程区按集归属", () => {
  it("request_started：多集文案含第 X 集（i/N）与阶段；单集清单阶段文案保持原样", () => {
    const many = run(
      assetEvent("request_started", {
        stage: "asset_extract",
        ep: 2,
        index: 2,
        total: 3,
        phase: "list",
      }),
      assetEvent("request_started", {
        stage: "asset_extract",
        ep: 2,
        index: 2,
        total: 3,
        phase: "prompt",
      }),
    )
    const manyProgress = many.messages.filter((message) => message.kind === "progress")
    expect(manyProgress.map((message) => message.text)).toEqual([
      "第 2 集（2/3）· 提取清单",
      "第 2 集（2/3）· 生成提示词",
    ])
    expect(manyProgress.map((message) => message.ep)).toEqual([2, 2])

    const single = run(
      assetEvent("request_started", { stage: "asset_extract" }),
      assetEvent("request_started", { stage: "asset_extract", phase: "prompt" }),
    )
    const singleProgress = single.messages.filter((message) => message.kind === "progress")
    expect(singleProgress.map((message) => message.text)).toEqual([
      "开始提资产清单",
      "开始生成资产提示词",
    ])
    // 单集消息不带集号字段，避免过程区出现无意义的「第 X 集」
    expect(singleProgress[0]?.ep).toBeUndefined()
  })

  it("thinking：同一集相邻合并成一条，跨集必须断开", () => {
    const state = run(
      assetEvent("thinking", { stage: "asset_extract", ep: 1, text: "第 1 集先看人物。" }),
      assetEvent("thinking", { stage: "asset_extract", ep: 1, text: "再看场景。" }),
      assetEvent("thinking", { stage: "asset_extract", ep: 2, text: "第 2 集换一批人。" }),
    )
    const thinking = state.messages.filter((message) => message.kind === "thinking")
    expect(thinking).toHaveLength(2)
    expect(thinking[0]).toMatchObject({ ep: 1, text: "第 1 集先看人物。再看场景。" })
    expect(thinking[1]).toMatchObject({ ep: 2, text: "第 2 集换一批人。" })
  })

  it("text：不同集的正文各自成条，绝不拼进上一条", () => {
    const state = run(
      assetEvent("text", { stage: "asset_extract", ep: 1, text: '{"ep":1' }),
      assetEvent("text", { stage: "asset_extract", ep: 1, text: "}" }),
      assetEvent("text", { stage: "asset_extract", ep: 2, text: '{"ep":2}' }),
    )
    const texts = state.messages.filter((message) => message.kind === "text")
    expect(texts).toHaveLength(2)
    expect(texts[0]).toMatchObject({ ep: 1, text: '{"ep":1}' })
    expect(texts[1]).toMatchObject({ ep: 2, text: '{"ep":2}' })
  })

  it("cancelled：多集文案带停止集号与未开始集数；单集保持原文案", () => {
    const many = run(
      assetEvent("cancelled", {
        stage: "asset_extract",
        ep: 2,
        payload: {
          ok: true,
          cancelled: true,
          eps: [1, 2, 3],
          episodes: [extractEpisode({ ep: 1 }), extractEpisode({ ep: 2 })],
          summary: extractSummary({ total: 3, succeeded: 2, skipped: 1, stopped_at_ep: 2 }),
        },
      }),
    )
    expect(last(many).text).toBe("已在第 2 集停止：已完成 2 集，未开始 1 集")

    const single = run(assetEvent("cancelled", { stage: "asset_extract" }))
    expect(last(single).text).toBe("已停止，已保留能识别到的资产")
  })

  it("done：多集不追加汇总消息，明细统一由页面 notice 给出", () => {
    const started = run(
      assetEvent("request_started", {
        stage: "asset_extract",
        ep: 1,
        index: 1,
        total: 2,
        phase: "list",
      }),
    )
    const done = reduceFlow(
      started,
      assetEvent("done", {
        stage: "asset_extract",
        payload: { episodes: [extractEpisode()], summary: extractSummary(), cancelled: false },
      }),
    )
    expect(done.messages).toHaveLength(started.messages.length)
  })
})

describe("资产清单提取：多集客户端消费", () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it("done：解析 episodes + summary，事件按原样交给 onEvent", async () => {
    const episodes = [
      extractEpisode({ ep: 1 }),
      extractEpisode({ ep: 2, ok: false, error: "提取资产清单失败：模型返回为空" }),
    ]
    const summary = extractSummary({
      total: 2,
      succeeded: 1,
      failed: 1,
      prompts: { succeeded: 3, failed: 0 },
    })
    const body = [
      sseFrame("request_started", {
        stage: "asset_extract",
        ep: 1,
        index: 1,
        total: 2,
        phase: "list",
        label: "提取清单 · EP-001",
        model: "m",
      }),
      sseFrame("thinking", {
        stage: "asset_extract",
        ep: 1,
        index: 1,
        total: 2,
        phase: "list",
        text: "先看人物。",
      }),
      sseFrame("text", {
        stage: "asset_extract",
        ep: 1,
        index: 1,
        total: 2,
        phase: "list",
        text: "{}",
      }),
      sseFrame("request_finished", {
        stage: "asset_extract",
        ep: 1,
        index: 1,
        total: 2,
        phase: "list",
        ok: true,
        elapsed_ms: 1200,
      }),
      sseFrame("done", {
        stage: "asset_extract",
        payload: { ok: true, eps: [1, 2], episodes, summary, cancelled: false },
      }),
    ].join("")
    const fetchMock = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) =>
        new Response(body, {
          status: 200,
          headers: { "content-type": "text/event-stream" },
        }),
    )
    vi.stubGlobal("fetch", fetchMock)

    const seen: { event: string; data: Record<string, unknown> }[] = []
    const result = await api.streamAssetExtractMany("D:/dramas/demo", [1, 2], {
      onEvent: (event, data) => seen.push({ event, data }),
    })

    expect(seen.map((entry) => entry.event)).toEqual([
      "request_started",
      "thinking",
      "text",
      "request_finished",
      "done",
    ])
    // 事件原样转发：集号、序号、总数与阶段一个都不改
    expect(seen[1]?.data).toMatchObject({
      ep: 1,
      index: 1,
      total: 2,
      phase: "list",
      text: "先看人物。",
    })
    expect(result.cancelled).toBe(false)
    expect(result.episodes).toEqual(episodes)
    expect(result.summary).toEqual(summary)
    expect(result.episodes[1]?.error).toBe("提取资产清单失败：模型返回为空")
    // 请求体带 eps（不是 ep）；Accept 声明事件流
    const init = fetchMock.mock.calls[0]?.[1] as RequestInit
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe("/api/assets/list/extract")
    expect(init.headers).toMatchObject({ Accept: "text/event-stream" })
    expect(JSON.parse(String(init.body))).toEqual({ project: "D:/dramas/demo", eps: [1, 2] })
  })

  it("cancelled：带已完成集与 stopped_at_ep 收尾，cancelled 标记为 true", async () => {
    const summary = extractSummary({
      total: 3,
      succeeded: 1,
      skipped: 2,
      stopped_at_ep: 2,
      prompts: { succeeded: 2, failed: 0 },
    })
    const body = [
      sseFrame("request_started", {
        stage: "asset_extract",
        ep: 1,
        index: 1,
        total: 3,
        phase: "list",
      }),
      sseFrame("cancelled", {
        stage: "asset_extract",
        ep: 2,
        reason: "cancelled",
        payload: {
          ok: true,
          cancelled: true,
          eps: [1, 2, 3],
          episodes: [extractEpisode({ ep: 1 })],
          summary,
          stopped_at_ep: 2,
        },
      }),
    ].join("")
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async (_input: RequestInfo | URL, _init?: RequestInit) =>
          new Response(body, {
            status: 200,
            headers: { "content-type": "text/event-stream" },
          }),
      ),
    )

    const result = await api.streamAssetExtractMany("D:/dramas/demo", [1, 2, 3])
    expect(result.cancelled).toBe(true)
    expect(result.episodes.map((episode) => episode.ep)).toEqual([1])
    expect(result.summary.stopped_at_ep).toBe(2)
    expect(result.summary.skipped).toBe(2)
  })

  it("非 2xx：抛 ApiError，describeRequestError 给出后端原话与逐集原因", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({
              ok: false,
              error: "有 1 集不能提取",
              issues: ["第 3 集：剧本还没审核"],
              status: 409,
            }),
            { status: 409, headers: { "content-type": "application/json" } },
          ),
      ),
    )

    await expect(api.streamAssetExtractMany("D:/dramas/demo", [1, 3])).rejects.toBeInstanceOf(
      ApiError,
    )
    try {
      await api.streamAssetExtractMany("D:/dramas/demo", [1, 3])
    } catch (error) {
      expect(describeRequestError(error)).toBe("有 1 集不能提取：第 3 集：剧本还没审核")
    }
  })

  it("非事件流（200 + JSON）：同样抛 ApiError，不当成成功", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(JSON.stringify({ ok: true }), {
            status: 200,
            headers: { "content-type": "application/json" },
          }),
      ),
    )

    await expect(api.streamAssetExtractMany("D:/dramas/demo", [1])).rejects.toBeInstanceOf(ApiError)
  })
})
/**
 * C-TASK-CENTER@1：任务台账 → 任务中心与分镜卡。
 *
 * 全部是纯函数与请求构造断言：台账里 meta.project 记目录名、页面拿绝对路径，
 * 两侧比较必须按「目录名 + 忽略大小写 + 正反斜杠等价」，否则列表会空、卡片会误判。
 */
describe("任务台账 → 任务中心与分镜卡（C-TASK-CENTER@1）", () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  function studioTaskOf(overrides: Partial<StudioTask> = {}): StudioTask {
    return {
      id: "task-1",
      kind: "llm",
      kind_label: "大模型",
      title: "剧本转分镜 · EP-001",
      detail: "deepseek",
      model: "deepseek-chat",
      status: "running",
      status_label: "进行中",
      progress: null,
      done: 0,
      total: null,
      note: "",
      error: "",
      elapsed: 0,
      started_at: 1_700_000_000,
      updated_at: 1_700_000_100,
      finished_at: null,
      meta: { project: "demo", ep: 1, stage: "storyboard", request_id: "req-1" },
      ...overrides,
    }
  }

  it("剧目键：绝对路径 / 反斜杠 / 尾斜杠 / 大小写都归一到目录名", () => {
    expect(projectKeyOf("D:\\dramas\\Demo\\")).toBe("demo")
    expect(projectKeyOf("D:/dramas/demo")).toBe("demo")
    expect(projectKeyOf("  demo  ")).toBe("demo")
    expect(projectKeyOf("")).toBe("")
  })

  it("任务归属：台账记目录名、页面拿绝对路径也能对上；无项目名不算本剧目", () => {
    const task = studioTaskOf()
    expect(taskBelongsToProject(task, "D:/dramas/DEMO")).toBe(true)
    expect(taskBelongsToProject(task, "C:/other/drama")).toBe(false)
    // 「全部剧目」视图：不传项目时恒为真
    expect(taskBelongsToProject(task, "")).toBe(true)
    // 没有 meta.project 的任务不属于任何具体剧目
    expect(
      taskBelongsToProject(studioTaskOf({ meta: { ep: 1, stage: "storyboard" } }), "demo"),
    ).toBe(false)
  })

  it("后台分镜任务 → 集号：只认 running + llm + stage=storyboard", () => {
    expect(storyboardTaskEpOf(studioTaskOf())).toBe(1)
    // 已结束、其它类型、其它阶段、集号非法都不得误判成「后台运行中」
    expect(storyboardTaskEpOf(studioTaskOf({ status: "done" }))).toBeNull()
    expect(storyboardTaskEpOf(studioTaskOf({ status: "error" }))).toBeNull()
    expect(storyboardTaskEpOf(studioTaskOf({ kind: "image" }))).toBeNull()
    expect(
      storyboardTaskEpOf(studioTaskOf({ meta: { project: "demo", ep: 1, stage: "write_script" } })),
    ).toBeNull()
    expect(
      storyboardTaskEpOf(studioTaskOf({ meta: { project: "demo", ep: 0, stage: "storyboard" } })),
    ).toBeNull()
    expect(
      storyboardTaskEpOf(studioTaskOf({ meta: { project: "demo", stage: "storyboard" } })),
    ).toBeNull()
  })

  it("最近一条分镜任务：无匹配 null，多条按 finished_at ?? updated_at 取最新", () => {
    // 台账已淘汰 / 清空 → null，后台恢复据此按旧口径信任盘上状态
    expect(latestStoryboardTaskOf([], 1)).toBeNull()
    expect(
      latestStoryboardTaskOf(
        [studioTaskOf({ meta: { project: "demo", ep: 2, stage: "storyboard" } })],
        1,
      ),
    ).toBeNull()
    // 单条：状态不限，失败 / 取消的记录也要查得到
    const failed = studioTaskOf({ id: "t1", status: "error", error: "推理超限", finished_at: 100 })
    expect(latestStoryboardTaskOf([failed], 1)).toBe(failed)
    // 多条：finished_at 最新者胜
    const done = studioTaskOf({ id: "t2", status: "done", finished_at: 200 })
    expect(latestStoryboardTaskOf([failed, done], 1)).toBe(done)
    // finished_at 缺失时回退 updated_at
    const running = studioTaskOf({ id: "t3", finished_at: null, updated_at: 1_700_000_500 })
    expect(latestStoryboardTaskOf([done, running], 1)).toBe(running)
  })

  it("最近一条分镜任务：只认 llm + stage=storyboard + 本集集号", () => {
    const target = studioTaskOf({ id: "hit", meta: { project: "demo", ep: 3, stage: "storyboard" } })
    const tasks = [
      studioTaskOf({
        id: "kind",
        kind: "image",
        meta: { project: "demo", ep: 3, stage: "storyboard" },
        updated_at: 1_700_000_900,
      }),
      studioTaskOf({
        id: "stage",
        meta: { project: "demo", ep: 3, stage: "write_script" },
        updated_at: 1_700_000_900,
      }),
      studioTaskOf({
        id: "other-ep",
        meta: { project: "demo", ep: 4, stage: "storyboard" },
        updated_at: 1_700_000_900,
      }),
      target,
    ]
    expect(latestStoryboardTaskOf(tasks, 3)).toBe(target)
  })

  it("后台任务集号：去重升序，并按剧目过滤掉别人的任务", () => {
    const tasks = [
      studioTaskOf({ id: "a", meta: { project: "demo", ep: 2, stage: "storyboard" } }),
      studioTaskOf({ id: "b", meta: { project: "demo", ep: 1, stage: "storyboard" } }),
      studioTaskOf({ id: "c", meta: { project: "demo", ep: 2, stage: "storyboard" } }),
      studioTaskOf({ id: "d", kind: "image", meta: { project: "demo", ep: 3, stage: "storyboard" } }),
      studioTaskOf({ id: "e", status: "done", meta: { project: "demo", ep: 4, stage: "storyboard" } }),
      studioTaskOf({ id: "f", meta: { project: "another", ep: 5, stage: "storyboard" } }),
    ]
    expect(storyboardBackgroundEps(tasks)).toEqual([1, 2, 5])
    expect(storyboardBackgroundEps(tasks, "D:/dramas/demo")).toEqual([1, 2])
  })

  it("分镜卡新增 background_running 档：任务在跑时优先于剧本 / 清单判定", () => {
    // 刚回到页面：剧本与清单还没恢复，但台账说第 1 集正在跑
    expect(storyboardCardState(1, {}, {}, {}, { 1: true })).toBe("background_running")
    // 非本集不受影响，仍按原状态机（剧本没写成 → blocked）
    expect(storyboardCardState(2, {}, {}, {}, { 1: true })).toBe("blocked")
    // 没有后台任务时行为与扩展前完全一致
    expect(storyboardCardState(1, { 1: "done" }, {}, {}, {})).toBe("ready")
  })

  it("恢复后任务结束：hub 把 has_storyboard 恢复成 done，background 清空即回到 done 档", () => {
    // 任务结束时台账已不再 running → background 档消失
    const restored = run({ type: "storyboard_restored", eps: [1] })
    expect(restored.storyboardStatus[1]).toBe("done")
    expect(
      storyboardCardState(1, { 1: "done" }, restored.storyboardStatus, {}, {}),
    ).toBe("done")
    // 只补空白：本地已 failed 的集不会被「恢复成 done」覆盖
    const failed = run(
      { type: "storyboard_failed", ep: 1, issues: ["第 3 镜缺对白"] },
      { type: "storyboard_restored", eps: [1] },
    )
    expect(failed.storyboardStatus[1]).toBe("failed")
  })

  it("超 90 秒无新输出：只标黄提示，不等于失败，也不会自动停", () => {
    const now = 1_700_000_100
    // 恰好 90 秒：仍在阈值内，不提示
    expect(taskStallInfoOf(studioTaskOf({ updated_at: now - 90 }), now)).toEqual({
      stalled: false,
      minutes: 0,
      note: "",
    })
    const stalled = taskStallInfoOf(studioTaskOf({ updated_at: now - 91 }), now)
    expect(stalled.stalled).toBe(true)
    expect(stalled.note).toBe("已 1 分钟无新进展")
    expect(taskStallInfoOf(studioTaskOf({ updated_at: now - 305 }), now)).toEqual({
      stalled: true,
      minutes: 5,
      note: "已 5 分钟无新进展",
    })
    // 已结束的任务不再有新输出是正常的，不能提示成异常
    expect(
      taskStallInfoOf(studioTaskOf({ status: "done", updated_at: now - 3600 }), now).stalled,
    ).toBe(false)
  })

  it("超时判定优先读后端刷新的 last_activity（顶层），旧台账才退回 updated_at", () => {
    const now = 1_700_000_100
    const task = studioTaskOf({ updated_at: now - 600 })
    const withActivity = { ...task, last_activity: now - 10 } as StudioTask
    expect(taskStallInfoOf(withActivity, now).stalled).toBe(false)
    expect(taskStallInfoOf(task, now).stalled).toBe(true)
  })

  it("流内事件算活性：SSE 还在滚就不标黄，台账盲区不再误报", () => {
    const now = 1_700_000_100
    const task = studioTaskOf({ updated_at: now - 600 })
    // 流刚有事件到达：哪怕台账 10 分钟没刷新（心跳盲区），也按活跃算
    expect(taskStallInfoOf(task, now, { lastStreamEventAt: now - 5 }).stalled).toBe(false)
    // 流事件也停了超过 90 秒：照常标黄
    const stalled = taskStallInfoOf(task, now, { lastStreamEventAt: now - 305 })
    expect(stalled.stalled).toBe(true)
    expect(stalled.note).toBe("已 5 分钟无新进展")
    // 非法值（0 / NaN）不参与判定，退回台账时间戳
    expect(taskStallInfoOf(task, now, { lastStreamEventAt: 0 }).stalled).toBe(true)
    expect(taskStallInfoOf(task, now, { lastStreamEventAt: Number.NaN }).stalled).toBe(true)
    // 缺省（没有流内活性）行为不变
    expect(taskStallInfoOf(task, now).stalled).toBe(true)
  })

  it("停止请求：只有运行中的大模型任务能构造，request_id / project 原样带出", () => {
    expect(taskStopRequestOf(studioTaskOf())).toEqual({ requestId: "req-1", project: "demo" })
    // 生图 / 视频 / 配音不在大模型取消接口的管辖范围
    expect(taskStopRequestOf(studioTaskOf({ kind: "image" }))).toBeNull()
    expect(taskStopRequestOf(studioTaskOf({ status: "done" }))).toBeNull()
    expect(
      taskStopRequestOf(studioTaskOf({ meta: { project: "demo", ep: 1, stage: "storyboard" } })),
    ).toBeNull()
    expect(
      taskStopRequestOf(
        studioTaskOf({ meta: { project: "", ep: 1, stage: "storyboard", request_id: "req-1" } }),
      ),
    ).toBeNull()
  })

  it("停止请求实际打到 /api/llm/cancel，body 带 request_id 与 project", async () => {
    const fetchMock = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) =>
        new Response(
          JSON.stringify({ ok: true, accepted: true, status: "cancelled", known: true }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
    )
    vi.stubGlobal("fetch", fetchMock)

    const request = taskStopRequestOf(studioTaskOf())
    if (!request) throw new Error("运行中的分镜任务必须能构造停止请求")
    await api.cancelLLMRequest(request.requestId, request.project)

    const written = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(String(written[0])).toBe("/api/llm/cancel")
    expect(JSON.parse(String(written[1].body))).toMatchObject({
      request_id: "req-1",
      project: "demo",
    })
  })

  it("查看目标：已结束任务按 project / ep / stage 定位对应集", () => {
    expect(taskViewTargetOf(studioTaskOf({ status: "done" }))).toEqual({
      project: "demo",
      ep: 1,
      stage: "storyboard",
    })
    expect(taskViewTargetOf(studioTaskOf({ status: "error" }))).toEqual({
      project: "demo",
      ep: 1,
      stage: "storyboard",
    })
    // 还在跑的任务给的是「停止」，不是「查看」；没有集号也无处可去
    expect(taskViewTargetOf(studioTaskOf())).toBeNull()
    expect(
      taskViewTargetOf(studioTaskOf({ status: "done", meta: { project: "demo", stage: "storyboard" } })),
    ).toBeNull()
    // 缺 stage 时仍能按集定位，stage 为空串（不编造阶段名）
    expect(
      taskViewTargetOf(
        studioTaskOf({ status: "done", meta: { project: "demo", ep: 3 } }),
      ),
    ).toEqual({ project: "demo", ep: 3, stage: "" })
  })
})

describe("集数闸门：指定集数与实际集数", () => {
  const rawCheck = {
    requested: 2,
    actual: 3,
    match: false,
    requires_confirmation: true,
    episodes: [
      {
        ep: 1,
        chars: 900,
        chars_lower: 600,
        chars_upper: 1200,
        status: "ok",
        spans: [{ chapter: 1, start_line: 1, end_line: 3 }],
      },
      {
        ep: 2,
        chars: 1500,
        chars_lower: 600,
        chars_upper: 1200,
        status: "over",
        spans: [{ chapter: 2, start_line: 1, end_line: 2 }],
      },
      {
        ep: 3,
        chars: 300,
        chars_lower: 600,
        chars_upper: 1200,
        status: "under",
        spans: [{ chapter: 3, start_line: 1, end_line: 2 }],
      },
    ],
    out_of_range: [2, 3],
  }

  it("映射出实际集数与逐集字数、区间、偏短标记（旧计划的历史字段宽松读取）", () => {
    const check = episodeCountCheckOf(rawCheck)
    expect(check).not.toBeNull()
    expect(check).toMatchObject({
      requested: 2,
      actual: 3,
      match: false,
      requiresConfirmation: true,
      outOfRange: [2, 3],
    })
    expect(check!.rows).toEqual([
      { ep: 1, chars: 900, lower: 600, upper: 1200, status: "ok", spanLabels: ["第 1 章 1–3 行"] },
      { ep: 2, chars: 1500, lower: 600, upper: 1200, status: "over", spanLabels: ["第 2 章 1–2 行"] },
      { ep: 3, chars: 300, lower: 600, upper: 1200, status: "under", spanLabels: ["第 3 章 1–2 行"] },
    ])
  })

  it("没有用户设定集数（旧项目 / 智能推荐）时一律为空，界面不出现相关展示", () => {
    expect(episodeCountCheckOf(null)).toBeNull()
    expect(episodeCountCheckOf({ requested: null, actual: 3, requires_confirmation: false })).toBeNull()
    // 开工闸门已下线：不再有任何「先确认再开工」的判定函数
    expect("episodeCountGateOf" in novelFlow).toBe(false)
  })

  it("默认路径即便带着容量偏离，也不产生任何「需要确认」的集数提示", () => {
    const raw = {
      requested: null,
      actual: 3,
      match: null,
      requires_confirmation: false,
      count_status: "over",
      count_warning: "count_split_over: 实际 3 集 > 容量建议 1~2 集",
      balance_ratio: 3.32,
      balance_warning: "episode_imbalance: 第1集 1534 字 / 第3集 462 字 = 3.3 倍",
      balance_detail: {
        large_ep: 1,
        large_chars: 1534,
        small_ep: 3,
        small_chars: 462,
        ratio: 3.32,
      },
      capacity_hint: {
        total_source_chars: 2626,
        per_ep_chars: 2430,
        lo: 1,
        hi: 2,
        recommended: 1,
      },
      duration_mismatch: [
        {
          ep: 3,
          chars: 462,
          declared_seconds: 55,
          derived_seconds: 11.4,
          ratio: 4.8,
          target_seconds: 60,
        },
      ],
      episodes: [
        { ep: 1, chars: 1534, chars_lower: 486, chars_upper: 2700, status: "ok" },
        { ep: 2, chars: 630, chars_lower: 486, chars_upper: 2700, status: "ok" },
        { ep: 3, chars: 462, chars_lower: 486, chars_upper: 2700, status: "under" },
      ],
      out_of_range: [3],
    }
    const check = episodeCountCheckOf(raw)!
    expect(check).toMatchObject({
      requested: null,
      actual: 3,
      requiresConfirmation: false,
      countStatus: "over",
    })
    // 没有设定集数 → 永远不需要用户决策（旧字段 advisoryConfirm 已删除）
    expect(check).not.toHaveProperty("advisoryConfirm")
    // 确认判定与开工闸门整体下线：连函数都不再导出
    expect("episodeCountNeedsConfirmOf" in novelFlow).toBe(false)
    expect("episodeCountGateOf" in novelFlow).toBe(false)
    expect(check.capacity).toEqual({
      totalChars: 2626,
      perEpisodeChars: 2430,
      lo: 1,
      hi: 2,
      recommended: 1,
      // 后端 capacity_hint 没给 seconds_per_episode（旧计划）→ null，前端不编默认 90
      secondsPerEpisode: null,
    })
    expect(check.balance).toEqual({
      largeEp: 1,
      largeChars: 1534,
      smallEp: 3,
      smallChars: 462,
      ratio: 3.32,
    })
    expect(check.durations[0]).toMatchObject({ ep: 3, chars: 462, declaredSeconds: 55, derivedSeconds: 11.4 })
    // 只留客观事实：实际集数；不再有「应该几集」或容量建议的结论
    expect(check.actual).toBe(3)
    expect("episodeSplitFactTextOf" in novelFlow).toBe(false)
  })

  it("capacity_hint.seconds_per_episode 为字符串/0/负数/NaN 时一律 null（不编默认 90）", () => {
    const base = {
      total_source_chars: 2626,
      per_ep_chars: 2430,
      lo: 1,
      hi: 2,
      recommended: 1,
    }
    for (const seconds of ["90", 0, -90, Number.NaN, null, undefined]) {
      const check = episodeCountCheckOf({
        requested: null,
        actual: 1,
        requires_confirmation: false,
        count_status: "over",
        capacity_hint: { ...base, seconds_per_episode: seconds },
        episodes: [],
        out_of_range: [],
      })!
      expect(check.capacity?.secondsPerEpisode, String(seconds)).toBeNull()
    }

    // 合法正数原样透传（90 秒默认口径 / 60 秒旧口径都只认后端字段）
    for (const seconds of [90, 60, 75.5]) {
      const check = episodeCountCheckOf({
        requested: null,
        actual: 1,
        requires_confirmation: false,
        count_status: "over",
        capacity_hint: { ...base, seconds_per_episode: seconds },
        episodes: [],
        out_of_range: [],
      })!
      expect(check.capacity?.secondsPerEpisode, String(seconds)).toBe(seconds)
    }
  })

  it("默认路径：不再有任何开工确认框，也不带任何确认参数", () => {
    const advisory = episodeCountCheckOf({
      requested: null,
      actual: 3,
      requires_confirmation: false,
      count_status: "over",
      capacity_hint: { total_source_chars: 2626, per_ep_chars: 2430, lo: 1, hi: 2, recommended: 1 },
      episodes: [],
      out_of_range: [],
    })!

    // 容量偏离不是判据：整条「先确认再开工」的链路已删除
    expect(advisory.requiresConfirmation).toBe(false)
    expect("episodeCountGateOf" in novelFlow).toBe(false)
    expect("episodeCountNeedsConfirmOf" in novelFlow).toBe(false)
  })

  it("开工判定已下线：历史核对一致或不一致，都不再进确认流程", () => {
    const matched = episodeCountCheckOf({ ...rawCheck, requested: 3, match: true, requires_confirmation: false })!
    const mismatch = episodeCountCheckOf(rawCheck)!

    // 旧计划字段仍按宽松读取（历史信息），但没有任何函数据此要求用户确认
    expect(matched?.match).toBe(true)
    expect(mismatch?.match).toBe(false)
    expect("episodeCountGateOf" in novelFlow).toBe(false)
    expect("episodeCountCheckFromFailureOf" in novelFlow).toBe(false)
  })

  it("请求体：永远不带 confirm_episode_count_mismatch（该确认流程已下线）", () => {
    const plan: FlowPlanSummary = {
      planId: "plan-1",
      revision: 1,
      episodeCount: 2,
      episodes: [preview({ ep: 1 }), preview({ ep: 2 })],
    }
    const base = {
      dramaName: "门后",
      dramaPath: "/dramas/x",
      styleBase: "BASE",
      styleGroup: "P01",
      styleOverride: false,
      seam: "硬切" as const,
      episode: preview({ ep: 1 }),
      plan,
    }
    const payload = scriptInitPayloadOf(base)
    expect(payload).not.toHaveProperty("confirm_episode_count_mismatch")
    expect(Object.keys(payload)).not.toContain("confirm_episode_count_mismatch")
    // 旧调用方即使多传这个键，也不会被写进请求体（键被忽略）
    const legacyInput = { ...base, confirmEpisodeCountMismatch: true }
    expect(scriptInitPayloadOf(legacyInput)).not.toHaveProperty(
      "confirm_episode_count_mismatch",
    )
  })

  it("后端 409 集数确认兜底已下线：不再有 stage=episode_count 的解析函数", () => {
    expect("episodeCountCheckFromFailureOf" in novelFlow).toBe(false)
    // 旧计划的核对对象仍能被宽松读取，只是不再据此弹确认
    expect(episodeCountCheckOf(rawCheck)).toMatchObject({
      requested: 2,
      actual: 3,
      requiresConfirmation: true,
    })
  })
})

describe("W27：request_finished 的三态收尾（完成 / 降级 / 真失败）", () => {
  const scriptEvent = (event: string, data: Record<string, unknown> = {}): FlowAction => ({
    type: "script_event",
    event,
    data,
  })

  it("非资产技能（写剧本）降级：ok=false + degraded=true 显示降级完成", () => {
    const state = run(
      scriptEvent("request_started", { skill: "drama-writer", label: "写剧本" }),
      scriptEvent("request_finished", {
        ok: false,
        degraded: true,
        elapsed_ms: 1200,
        degraded_reason: "模型这一步没成功，已用规则结果兜底",
      }),
    )

    expect(state.request).toEqual({ status: "done", elapsedMs: 1200, degraded: true })
    expect(requestStatusText(state.request)).toBe(
      "已降级完成：模型这一步没成功，已用规则结果兜底，清单已保存",
    )
  })

  it("同一技能真失败（没有 degraded）：仍显示失败并带真实原因", () => {
    const state = run(
      scriptEvent("request_started", { skill: "drama-writer", label: "写剧本" }),
      scriptEvent("request_finished", { ok: false, elapsed_ms: 800 }),
      // 页面层 catch 的落点（W26 同一通道）
      { type: "request_failed", detail: "写剧本没成功：模型返回为空" },
    )

    expect(state.request.status).toBe("failed")
    expect(state.request.degraded).toBeUndefined()
    expect(requestStatusText(state.request)).toBe("写剧本没成功：模型返回为空")
  })

  it("降级与真失败同批出现：各自落位，真失败不被降级盖住", () => {
    const degraded = reduceFlow(
      initialFlowState,
      assetEvent("request_finished", { ep: 1, ok: false, degraded: true, elapsed_ms: 900 }),
    )
    expect(degraded.request).toEqual({ status: "done", elapsedMs: 900, degraded: true })

    // 第 2 集真失败：状态条必须翻成失败，且不能残留上一集的降级标记
    const failed = reduceFlow(
      degraded,
      assetEvent("request_finished", { ep: 2, ok: false, elapsed_ms: 700 }),
    )
    expect(failed.request.status).toBe("failed")
    expect(failed.request.degraded).toBeUndefined()
    expect(requestStatusText(failed.request)).toBe("这次请求没成功")
  })
})

describe("W28：degraded_kind → 三句不同措辞", () => {
  const kindOf = (kind?: string) =>
    reduceFlow(initialFlowState, {
      type: "asset_event",
      event: "request_finished",
      data: {
        ep: 1,
        ok: false,
        degraded: true,
        elapsed_ms: 1000,
        ...(kind === undefined ? {} : { degraded_kind: kind }),
      },
    }).request

  it("三种 kind 各给一句，且互不相同", () => {
    const list = requestStatusText(kindOf("asset_list_model_failed"))
    const noKey = requestStatusText(kindOf("asset_no_key"))
    const prompt = requestStatusText(kindOf("asset_prompt_batch"))

    expect(new Set([list, noKey, prompt]).size).toBe(3)
    expect(list).toContain("已用规则结果生成清单")
    expect(noKey).toContain("没有配置模型")
    expect(prompt).toContain("提示词没做完")
    // 原始枚举值一个都不许上屏
    for (const text of [list, noKey, prompt]) {
      expect(text).not.toContain("asset_")
    }
  })

  it("kind 缺失或未知：回落通用句", () => {
    const fallback = "已降级完成：模型这一步没成功，已用规则结果兜底，清单已保存"
    expect(requestStatusText(kindOf())).toBe(fallback)
    expect(requestStatusText(kindOf("unknown_kind"))).toBe(fallback)
    expect(kindOf("unknown_kind").degradedKind).toBeUndefined()
  })

  it("资产 done 覆盖收尾时保留 request_finished 的降级类别", () => {
    const started = reduceFlow(
      initialFlowState,
      assetEvent("request_finished", {
        ep: 1,
        ok: false,
        degraded: true,
        degraded_kind: "asset_prompt_batch",
        elapsed_ms: 900,
      }),
    )
    const done = reduceFlow(
      started,
      assetEvent("done", {
        ep: 1,
        payload: { ok: true, episodes: [{ ep: 1, degraded: true }] },
      }),
    )
    expect(done.request.degraded).toBe(true)
    expect(done.request.degradedKind).toBe("asset_prompt_batch")
    expect(requestStatusText(done.request)).toContain("提示词没做完")
  })
})
/* ------------------------------------------------------------------------ *
 * T36：相邻重复过滤与落盘复核（draft_persisted）
 *
 * 两件事都在「请求收发口径」之外，但直接决定界面上说什么：
 * 1) SSE 重连 / 后端重复派发时，同一条过程提示只保留一条（幂等，不白重渲染）；
 *    `appendMessages` / `isAdjacentDuplicate` 是 reducer 内部实现，这里全部经
 *    `reduceFlow` 的公开通道（say / asset_event）验证真实行为。
 * 2) 请求没收到完成信号但正稿已在盘：draft_persisted 把失败位收回运行态，
 *    并追加一条 progress 提示（**不是** error），状态条落成 done。
 * ------------------------------------------------------------------------ */

describe("T36 相邻重复过滤：同技能 + 同动作 + 同 kind + 同集 + 同文本才丢", () => {
  /** 过程提示统一走 kind="progress"（只有 progress / skill 参与相邻去重） */
  const progress = (text: string, skill: FlowSkill = scriptSkill): FlowAction => ({
    type: "say",
    skill,
    text,
    kind: "progress",
  })

  it("五要素全同：第二条直接丢弃，消息数组保持同一引用、seq 不推进", () => {
    const first = reduceFlow(initialFlowState, progress("正在让模型读这一批原著"))
    expect(first.messages).toHaveLength(1)
    expect(first.messages[0]).toMatchObject({
      seq: 1,
      kind: "progress",
      text: "正在让模型读这一批原著",
      skill: scriptSkill,
    })

    const second = reduceFlow(first, progress("正在让模型读这一批原著"))
    // 重复到达：不造新消息、不推进序号，消息数组同一引用（界面不白重渲染）
    expect(second.messages).toBe(first.messages)
    expect(second.messages).toHaveLength(1)
    expect(second.messages[0].seq).toBe(1)
  })

  it("换技能不算重复（不得跨技能去重）", () => {
    const state = reduceFlow(
      reduceFlow(initialFlowState, progress("同一句话", scriptSkill)),
      progress("同一句话", planSkill),
    )
    expect(state.messages.map((message) => message.skill.id)).toEqual(["writer", "planner"])
    expect(state.messages.map((message) => message.seq)).toEqual([1, 2])
  })

  it("换 kind 不算重复", () => {
    const state = reduceFlow(
      reduceFlow(initialFlowState, progress("同一句话")),
      { type: "say", skill: scriptSkill, text: "同一句话", kind: "skill" },
    )
    expect(state.messages.map((message) => message.kind)).toEqual(["progress", "skill"])
    expect(state.messages).toHaveLength(2)
  })

  it("文本不同不算重复", () => {
    const state = reduceFlow(
      reduceFlow(initialFlowState, progress("正在读原著")),
      progress("已经开始拆分集"),
    )
    expect(state.messages.map((message) => message.text)).toEqual(["正在读原著", "已经开始拆分集"])
  })

  it("换集不算重复：带集号的 progress 与无集号的同文本不互相吞", () => {
    // 资产提取 request_started：唯一会带 ep 的 progress 通道，文本 = 「第 1 集· 提取清单」
    const withEp = reduceFlow(
      initialFlowState,
      assetEvent("request_started", { ep: 1 }),
    )
    expect(withEp.messages[0]).toMatchObject({
      kind: "progress",
      ep: 1,
      text: "第 1 集· 提取清单",
      skill: FLOW_SKILLS.assets,
    })

    // 同技能、同 kind、同文本，但这一条没有集号 → 集不同，必须另起一条。
    // 若 isAdjacentDuplicate 漏掉 ep 判据，这里会被吞成 1 条（断言即失败）。
    const withoutEp = reduceFlow(
      withEp,
      progress("第 1 集· 提取清单", FLOW_SKILLS.assets),
    )
    expect(withoutEp.messages).toHaveLength(2)
    expect(withoutEp.messages[1].text).toBe(withoutEp.messages[0].text)
    expect(withoutEp.messages[1].ep).toBeUndefined()
  })

  it("同集 + 同文本：重复派发的 request_started 只留一条", () => {
    const state = reduceFlow(
      reduceFlow(initialFlowState, assetEvent("request_started", { ep: 1 })),
      assetEvent("request_started", { ep: 1 }),
    )
    expect(state.messages).toHaveLength(1)
    expect(state.messages[0].ep).toBe(1)
  })
})

describe("T36 appendMessages：连续重复只留一条，序号只在真的落消息时推进", () => {
  const progress = (text: string, skill: FlowSkill = scriptSkill): FlowAction => ({
    type: "say",
    skill,
    text,
    kind: "progress",
  })

  it("连续 3 条完全相同的 progress 只保留 1 条，后续 seq 仍然连续", () => {
    let state = initialFlowState
    for (let index = 0; index < 3; index += 1) {
      state = reduceFlow(state, progress("正在发出第 1 集"))
    }
    expect(state.messages).toHaveLength(1)
    expect(state.messages[0].seq).toBe(1)

    // 真的换了内容才推进：下一条 seq 必须是 2（被丢掉的重复不占号）
    const next = reduceFlow(state, progress("第 1 集已经写完"))
    expect(next.messages.map((message) => message.seq)).toEqual([1, 2])
  })

  it("全部被去重时消息数组同一引用，且 seq 停在原地（不空转）", () => {
    let state = initialFlowState
    for (let index = 0; index < 4; index += 1) {
      state = reduceFlow(state, progress(`不同的一句 ${index}`))
    }
    expect(state.messages.map((message) => message.seq)).toEqual([1, 2, 3, 4])

    const duplicated = reduceFlow(state, progress("不同的一句 3"))
    expect(duplicated.messages).toBe(state.messages)
    expect(duplicated.messages).toHaveLength(4)
    expect(duplicated.messages[3].seq).toBe(4)
  })
})

describe("T36 draft_persisted：正稿已落盘时把失败降级为提示", () => {
  const persistedText = "写第 2 集时没收到完成信号，但正稿已在盘，按完成继续"

  it("追加 kind=progress（不是 error），并把整链从 failed 拉回运行态、请求落 done", () => {
    const failed = reduceFlow(initialFlowState, {
      type: "failed",
      message: "写第 2 集时连接断了：没收到完成信号",
    })
    expect(failed.phase).toBe("failed")
    expect(failed.error).not.toBe("")

    const recovered = reduceFlow(failed, { type: "draft_persisted", text: persistedText })
    const message = last(recovered)

    expect(message.kind).toBe("progress")
    expect(message.kind).not.toBe("error")
    expect(message.text).toBe(persistedText)
    expect(message.skill).toEqual(FLOW_SKILLS.writer_script)

    expect(recovered.phase).toBe("running")
    expect(recovered.error).toBe("")
    expect(recovered.request.status).toBe("done")
    // 只追加这一条，不额外造消息
    expect(recovered.messages).toHaveLength(failed.messages.length + 1)
  })

  it("空白提示文本不改状态（不伪造提示）", () => {
    const failed = reduceFlow(initialFlowState, { type: "failed", message: "连接断了" })
    expect(reduceFlow(failed, { type: "draft_persisted", text: "   " })).toBe(failed)
  })
})

// ── 失败原因不再被「重试」吞掉（2026-11-11 用户现场）────────────────────
//
// 现场：后端 job 台账与 job_failed 事件的 message 里明明写着
// `API HTTP 402: ... account balance is insufficient`，提示条却只显示
// 「拆分集没成功，原文没有被改动」+「重试」，用户只能一直白点。
// 契约：`error` 逐字不变（既有测试锁着），真实原因另放 errorHint / errorDetail。

const BALANCE_ERROR =
  'API HTTP 402: {"code":30001,"message":"Sorry, your account balance is insufficient","data":null}'

describe("失败原因翻译", () => {
  it("余额不足给出可行动提示，并标记为重试无意义", () => {
    const advice = novelFlow.planFailureAdvice(BALANCE_ERROR)
    expect(advice.hint).toContain("余额不足")
    expect(advice.hint).toContain("充值")
    expect(advice.retryUseful).toBe(false)
  })

  it("密钥 / 限流 / 网络 / JSON 各有自己的大白话", () => {
    expect(novelFlow.planFailureAdvice("HTTP 401 Unauthorized").hint).toContain("密钥")
    expect(novelFlow.planFailureAdvice("429 too many requests").hint).toContain("频繁")
    expect(novelFlow.planFailureAdvice("Connection timed out").hint).toContain("网络")
    const jsonHint = novelFlow.planFailureAdvice(
      "JSON 解析自愈失败: Expecting property name enclosed in double quotes",
    ).hint
    expect(jsonHint).toContain("格式不对")
    // 后端已自动重出过几版，不能再暗示「点一次重试就是第一次尝试」
    expect(jsonHint).toContain("自动重出")
  })

  it("分集卡校验失败给下一步动作，不把技术原文当提示", () => {
    const hint = novelFlow.planFailureAdvice(
      "分集规划硬校验失败（已自动修正 3 轮）：至少要有 2 个被拒绝的候选断点；候选断点分布不合规",
    ).hint
    expect(hint).toContain("交回模型")
    expect(hint).toContain("重试")
    expect(hint).not.toContain("候选断点")
  })

  it("出处台账校验失败：说明正文已写完，不把技术原文当主提示", () => {
    const hint = novelFlow.planFailureAdvice(
      "出处台账自动修正 2 轮后仍未通过出处校验",
    ).hint
    expect(hint).toContain("正文已经写完")
    expect(hint).toContain("交回模型")
    expect(hint).toContain("重试")
    expect(hint).not.toContain("source_refs")
  })

  it("出处台账失败标题说清「正文已写完」，其余仍用通用标题", () => {
    expect(failureTitleOf("出处台账自动修正 2 轮后仍未通过出处校验")).toContain("剧本写完了")
    expect(failureTitleOf("剧本草稿未通过结构校验")).toBe("这一轮没跑完")
    expect(failureTitleOf("")).toBe("这一轮没跑完")
  })

  it("认不出来的错误不编造提示，空输入也不报错", () => {
    expect(novelFlow.planFailureAdvice("backend exploded").hint).toBe("")
    expect(novelFlow.planFailureAdvice("").hint).toBe("")
    expect(novelFlow.planFailureAdvice("").retryUseful).toBe(true)
  })

  it("failureRawOf 按 message / error / detail 取第一个非空", () => {
    expect(novelFlow.failureRawOf({ error: "E", message: "M" })).toBe("M")
    expect(novelFlow.failureRawOf({ error: "E" })).toBe("E")
    expect(novelFlow.failureRawOf({ message: "  ", detail: "D" })).toBe("D")
    expect(novelFlow.failureRawOf({})).toBe("")
  })
})

describe("job_failed 把真实原因带到界面但不污染 error", () => {
  it("余额不足：兜底文案逐字不变，hint 说充值，原文进折叠详情", () => {
    const state = novelFlow.reduceFlow(novelFlow.initialFlowState, {
      type: "plan_event",
      event: "job_failed",
      data: planData({ stage: "validating", message: BALANCE_ERROR }),
    })
    expect(state.phase).toBe("failed")
    expect(state.error).toBe("拆分集没成功，原文没有被改动")
    expect(state.error).not.toContain("402")
    expect(state.errorHint).toContain("余额不足")
    expect(state.errorDetail).toBe(BALANCE_ERROR)
  })

  it("未知错误：不泄进 error，但折叠详情仍可查", () => {
    const state = novelFlow.reduceFlow(novelFlow.initialFlowState, {
      type: "plan_event",
      event: "job_failed",
      data: planData({ stage: "validating", message: "backend exploded" }),
    })
    expect(state.error).toBe("拆分集没成功，原文没有被改动")
    expect(state.errorHint).toBe("")
    expect(state.errorDetail).toBe("backend exploded")
  })

  it("重开一轮时三个失败字段一起清空，不残留上一轮的余额提示", () => {
    const failed = novelFlow.reduceFlow(novelFlow.initialFlowState, {
      type: "plan_event",
      event: "job_failed",
      data: planData({ message: BALANCE_ERROR }),
    })
    const restarted = novelFlow.reduceFlow(failed, {
      type: "start",
      step: "plan_episodes",
    })
    expect(restarted.error).toBe("")
    expect(restarted.errorHint).toBe("")
    expect(restarted.errorDetail).toBe("")
  })

  it("写剧本流的 error 事件同样带上可行动原因", () => {
    const state = novelFlow.reduceFlow(novelFlow.initialFlowState, {
      type: "script_event",
      event: "error",
      data: { error: "写剧本没成功", message: BALANCE_ERROR },
    })
    expect(state.phase).toBe("failed")
    expect(state.errorHint).toContain("余额不足")
    expect(state.errorDetail).toBe(BALANCE_ERROR)
  })
})

describe("规划轨迹（P0-1）：trace_step 只收结构化动作与证据", () => {
  const traceEvent = (data: Record<string, unknown>) =>
    novelFlow.reduceFlow(novelFlow.initialFlowState, { type: "plan_event", event: "trace_step", data })

  it("trace_step 追加带 trace 结构的 progress 消息", () => {
    const state = traceEvent({
      step: "source-index", status: "complete", label: "索引 3 章 / 组成 1 个规划批次",
      rule: "plan.source_index", refs: ["ch-001..ch-003"],
    })
    const [message] = state.messages
    expect(message.kind).toBe("progress")
    expect(message.text).toBe("索引 3 章 / 组成 1 个规划批次")
    expect(message.trace).toMatchObject({ step: "source-index", status: "complete", rule: "plan.source_index" })
    expect(message.trace?.refs).toEqual(["ch-001..ch-003"])
  })

  it("缺 step 或缺 label 一律不追加（绝不编造步骤）", () => {
    expect(traceEvent({ status: "complete", label: "只有标签" }).messages).toHaveLength(0)
    expect(traceEvent({ step: "validate" }).messages).toHaveLength(0)
    expect(traceEvent({}).messages).toHaveLength(0)
  })

  it("未知状态回退 running，不臆断完成", () => {
    const state = traceEvent({ step: "validate", status: "奇怪状态", label: "校验中" })
    expect(state.messages[0].trace?.status).toBe("running")
  })

  it("latestTraceSteps 同名步骤只留最新状态，顺序按首现排", () => {
    const messages = [
      { trace: { step: "batch-1", status: "running" as const } },
      { trace: { step: "batch-1", status: "complete" as const, label: "第 1 批完成" } },
      { trace: { step: "validate", status: "complete" as const, rule: "boundary.coverage" } },
    ] as unknown as novelFlow.FlowMessage[]
    const steps = novelFlow.latestTraceSteps(messages)
    expect(steps.map((s) => s.step)).toEqual(["batch-1", "validate"])
    expect(steps[0]).toMatchObject({ status: "complete", label: "第 1 批完成" })
  })

  it("无 trace 的消息不进轨迹", () => {
    expect(novelFlow.latestTraceSteps([{ text: "正文", kind: "text" } as unknown as novelFlow.FlowMessage])).toEqual([])
  })
})
