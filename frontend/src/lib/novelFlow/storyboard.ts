/**
 * novelFlow · storyboard（由 .tmp/exec/a2/split-novel-flow.mjs 从 novelFlow.ts 机械拆分）。
 * 依赖方向：storyboard → shared / types；本文件不被入口 barrel 二次加工。
 */

import type { AssetListItem, RegistryIdentity, RegistryLook, StudioTask } from "@/types"
import type { AssetExtractChapterResult, AssetExtractSummary, VideoModelChapterNotices } from "@/api/streaming"
import type { MediaRole } from "@/api/actions"
import type { AssetImageGenerateTarget, FlowAction, FlowChapterPreview, FlowChapterScriptStatus, FlowMessage, FlowPatch, FlowSkill, FlowState, StoryboardAssetStats, StoryboardCardState, TaskStallInfo, TaskStallOptions, TaskStopRequest, TaskViewTarget } from "./types"
import { FLOW_SKILLS, appendFrom, appendScriptText, commit, humanProgress, isAssetListState, isPromptStatus, isRecord, issueTextOf, issuesOf, nonNegativeInt, recordOf, reduceLifecycleEvent, requestStateOf, requestWithModelOutput, sameNotices, sameTextList, settleRequest, toIntegerPositive, toPositiveInt, warningsOf } from "./shared"

/* ------------------------------------------------------------------------ *
 * 分镜事件（storyboard_event）
 *
 * 与写剧本共用同一套生命周期事件（request_started / thinking /
 * request_finished），但技能标签、进度文案、镜头摘要都按分镜自己的口径：
 * - preview（kind="storyboard_shot"）不进消息流，累计成这一章的镜头摘要，
 *   供分镜卡的「查看分镜」展示；
 * - error 不改 phase：分镜的成败显示在分镜卡上，不把整条链拖成失败。
 * ep 由页面层随 action 带入（一次请求只出一章），reducer 不猜归属。
 * ------------------------------------------------------------------------ */

/** 分镜进度的文案表。同一 stage 的受众动作与写剧本不同（交出去的是剧本），单独一张表；空串表示不面向用户 */

function storyboardProgressText(data: Record<string, unknown>): string {
  const stage = typeof data.stage === "string" ? data.stage : ""
  switch (stage) {
    case "request":
      return "正在把这一章的剧本交给分镜模型"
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

export function reduceStoryboardEvent(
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

    case "text": {
      // durable 流的真实事件名（storyboard_runner emit_delta("text", ...)）：
      // 中文分镜卡草稿正文按增量合并进同一条正文消息。与 log 事件同一落点，
      // 保留 log 兼容旧灰度端点。
      const text = typeof data.text === "string" ? data.text : ""
      if (!text) return state
      return appendScriptText(state, FLOW_SKILLS.storyboard, text, {
        phase: "running",
        step: "storyboard",
        request: requestWithModelOutput(state.request),
      })
    }

    case "batch": {
      // storyboard_runner 的批次推进帧（{index,total,message}）：写一条过程提示，
      // 刷新活跃态——批次间隔可能长达数分钟，没有这条用户会以为已经卡死。
      const index = toIntegerPositive(data.index)
      const total = toIntegerPositive(data.total)
      const rawMessage = typeof data.message === "string" ? data.message.trim() : ""
      const text =
        rawMessage ||
        (index !== null && total !== null ? `第 ${index}/${total} 批分镜生成中` : "")
      if (!text) return state
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.storyboard, kind: "progress", text }],
        {
          phase: "running",
          step: "storyboard",
          request: requestWithModelOutput(state.request),
        },
      )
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
 * done 的 payload 里是否含「降级完成」的章：
 * 单章响应直接带 degraded；多章响应看 summary.degraded 与逐章 chapters。
 */

function assetDoneDegraded(data: Record<string, unknown>): boolean {
  const payload = recordOf(data.payload)
  const summary = recordOf(payload.summary)
  // 有章真没提成：整轮仍是失败，不能被同批其它章的「降级完成」盖过去
  if (typeof summary.failed === "number" && summary.failed > 0) return false
  if (payload.degraded === true) return true
  if (typeof summary.degraded === "number" && summary.degraded > 0) return true
  return Array.isArray(payload.chapters)
    ? payload.chapters.some((item) => recordOf(item).degraded === true)
    : false
}

function isSameAsLastSkillMessage(
  state: FlowState,
  skill: FlowSkill,
  kind: FlowMessage["kind"],
  text: string,
  chapter?: number,
): boolean {
  const last = state.messages.at(-1)
  return Boolean(
    last &&
      last.skill.id === skill.id &&
      last.chapter === chapter &&
      last.kind === kind &&
      last.text === text,
  )
}

export function reduceAssetEvent(
  state: FlowState,
  event: string,
  data: Record<string, unknown>,
): FlowState {
  // 多章事件带公共字段 chapter / index / total；单章事件不新增这些字段，全部按 undefined 处理。
  // phase 只在提示词阶段出现，缺省按清单阶段（C-ASSET-MULTI@1）。
  const ep = typeof data.chapter === "number" ? data.chapter : undefined
  const phase = data.phase === "prompt" ? "prompt" : "list"

  // 请求状态 / 思考过程与正文同通道，先统一拦一层；思考按章归属，绝不跨章合并
  const lifecycle = reduceLifecycleEvent(state, event, data, FLOW_SKILLS.assets, ep)

  switch (event) {
    case "request_started": {
      if (lifecycle === undefined) return state
      const index = typeof data.index === "number" ? data.index : null
      const total = typeof data.total === "number" ? data.total : null
      const text =
        ep !== undefined
          ? `第 ${ep} 章${index !== null && total !== null ? `（${index}/${total}）` : ""}· ${
              phase === "prompt" ? "生成提示词" : "提取清单"
            }`
          : phase === "prompt"
            ? "开始生成资产提示词"
            : "开始提资产清单"
      return appendFrom(lifecycle, [
        { skill: FLOW_SKILLS.assets, kind: "progress", text, chapter: ep, phase },
      ])
    }

    case "request_finished": {
      // 只剩状态条收尾：结束说明由页面按结果（成功 / 降级 / 失败 / 停止）给一次，
      // 不再往消息流追加第二条「已返回」，避免同一件事说两遍
      return lifecycle ?? state
    }

    case "progress": {
      const text = humanProgress(event, data) || (typeof data.message === "string" ? data.message.trim() : "")
      if (!text) return state
      const nextRequest =
        data.phase === "prompt" || text.includes("思考") || text.includes("生成")
          ? requestWithModelOutput(state.request)
          : state.request
      if (isSameAsLastSkillMessage(state, FLOW_SKILLS.assets, "progress", text, ep)) {
        return nextRequest === state.request ? state : commit(state, { request: nextRequest })
      }
      return appendFrom(
        state,
        [{ skill: FLOW_SKILLS.assets, kind: "progress", text, chapter: ep, phase }],
        { request: nextRequest },
      )
    }

    case "thinking":
    case "thinking_truncated":
    case "thinking_omitted":
      return lifecycle ?? state

    case "text": {
      // 模型正文就是清单 JSON：原样累积、不格式化、不改写；多章按章各自成条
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
      // 多章：收起「已在第 X 章停止」，并说明已完成 / 未开始的章数（C-ASSET-MULTI@1）。
      const payload = recordOf(data.payload)
      const summary = recordOf(payload.summary)
      const stoppedAtEp = typeof summary.stopped_at_ep === "number" ? summary.stopped_at_ep : null
      const finished = Array.isArray(payload.chapters) ? payload.chapters.length : 0
      const skipped = typeof summary.skipped === "number" ? summary.skipped : 0
      const text =
        stoppedAtEp !== null
          ? `已在第 ${stoppedAtEp} 章停止：已完成 ${finished} 章，未开始 ${skipped} 章`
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
        [{ skill: FLOW_SKILLS.assets, kind: "error", text: issueTextOf(main, issues), chapter: ep }],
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
      // 多章：整批汇总由页面 notice 统一给出，消息流不再追加第二条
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

export function storyboardCardState(
  ep: number,
  scriptStatus: Record<number, FlowChapterScriptStatus>,
  storyboardStatus: Record<number, FlowChapterScriptStatus>,
  /**
   * 每章资产清单锁定态。审核与资产锁定门禁已停用，保持参数签名兼容。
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

/** 任务台账里「正在后台出这一章分镜」的章号；不是这类任务时返回 null。 */

export function storyboardTaskEpOf(task: StudioTask): number | null {
  if (task.kind !== "llm") return null
  if (task.status !== "running") return null
  const meta = taskMetaOf(task)
  if (meta.stage !== "storyboard") return null
  // 单段重出（storyboard_segment）的 job 也带 stage="storyboard"，但它有
  // meta.segment_id >= 1：只重出一段，绝不冒充「整章正在出分镜」，
  // 否则章节画布会被单段任务顶成整章 running。
  const segmentId = toIntegerPositive(meta.segment_id)
  if (segmentId !== null && segmentId > 0) return null
  return toIntegerPositive(meta.ep)
}

/**
 * 台账里该章最近一条出分镜任务（状态不限，含失败 / 已取消）。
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

/** 任务台账里「正在后台出这一章分镜」的章号（升序去重）。 */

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

/**
 * 统一任务总线的通用停止入口：运行中 / 排队中的任务（不分 kind）只要有台账
 * job id，就能调 `POST /api/tasks/{job_id}/cancel`。
 *
 * - 排队中（submitted）的任务尚未被 Worker 领取，取消即立刻终态，不再空转；
 * - 生图 / 视频等非 llm 任务与 llm 任务同一入口，取消由后端 Worker 协程执行；
 * - 不再要求 meta.project：跨剧目的任务由任务中心弹窗提示切换，这里只负责
 *   「有 id 就能停」。没有有效 id 的任务返回 null（页面不渲染停止按钮）。
 */

export function taskCancelIdOf(task: StudioTask): string | null {
  if (task.status !== "running" && task.status !== "submitted") return null
  const jobId = String(task.id || "").trim()
  if (!jobId) return null
  return jobId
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

/**
 * 「查看」跳转目标：已结束（成功 / 失败）且带章号的任务才能定位到对应章。
 *
 * 还在跑的任务不给查看——它要的是「停止」；没有章号的任务无法定位，返回 null。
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

/* ------------------------------------------------------------------------ *
 * 资产清单的展示与请求构造（C-ASSET-UI@1）
 *
 * 全部是不碰 IO 的纯函数：组件只负责把返回值贴到界面上 / 交给 api。
 * 口径边界：`state` / `inherit_from_chapter` / `has_image` 是后端派生字段，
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
 * 待提取的章：剧本已写成 + 清单未锁定，章号升序。
 * 剧本即正稿：写完剧本即可提取资产。
 */

export function pendingExtractEps(
  chapters: readonly FlowChapterPreview[],
  scriptStatus: Record<number, FlowChapterScriptStatus>,

  assetLocked: Record<number, boolean>,
): number[] {
  const result: number[] = []
  for (const chapter of chapters) {
    if (scriptStatus[chapter.chapter] !== "done") continue
    if (assetLocked[chapter.chapter] === true) continue
    result.push(chapter.chapter)
  }
  return result.sort((a, b) => a - b)
}

/** 多章提取按钮旁的成本说明：N=0 时说明没有可提取的章 */

export function assetExtractManyCostNote(count: number): string {
  if (count <= 0) return "所有已有正式剧本的章都已锁定清单，没有可提取的章"
  return `将提取 ${count} 章（每章 1~3 次模型调用，视资产条数）`
}

/**
 * 多章提取结束后的汇总文案（页面 notice 的唯一来源）。
 *
 * - 无失败、无停止：成功 / 降级 / 失败计数 + 提示词条数；
 * - 有失败：末尾追加「（第 X 章：<后端 error 原文>）」，多条用「；」连接；
 * - 有停止：前缀「已在第 X 章停止：」，并补「未开始 N 章」。
 *
 * `episodes` 是可选明细：只传 summary 时仍然给出「失败 K 章」，不点名、不猜原因；
 * 传了明细才逐条点名，且原因原样使用后端 error，不做改写。
 */

export function assetExtractSummaryText(
  summary: AssetExtractSummary,
  episodes: readonly AssetExtractChapterResult[] = [],
): string {
  const failed = episodes.filter((chapter) => chapter.ok !== true)
  const stoppedAtEp = typeof summary.stopped_at_ep === "number" ? summary.stopped_at_ep : null
  const stopped = stoppedAtEp !== null ? `已在第 ${stoppedAtEp} 章停止：` : ""
  const skipped = stoppedAtEp !== null ? `；未开始 ${summary.skipped} 章` : ""
  const details =
    failed.length > 0
      ? `（${failed
          .map((chapter) => {
            const reason =
              typeof chapter.error === "string" && chapter.error.trim()
                ? chapter.error
                : "提取资产清单失败"
            return `第 ${chapter.chapter} 章：${reason}`
          })
          .join("；")}）`
      : ""
  return (
    `${stopped}清单：成功 ${summary.succeeded} 章 / 降级 ${summary.degraded} 章 / ` +
    `失败 ${summary.failed} 章；提示词：成功 ${summary.prompts.succeeded} 条 / ` +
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
): "人物" | "群像" | "服饰" | "场景" | "道具" {
  switch (kind) {
    case "character":
      return "人物"
    case "group":
      return "群像"
    case "costume":
      return "服饰"
    case "scene":
      return "场景"
    default:
      return "道具"
  }
}

/** 状态徽标文案与色调的唯一映射点（组件不得自行拼状态文案） */

export function assetStateBadge(
  item: Pick<AssetListItem, "state" | "inherit_from_chapter">,
): { label: string; tone: "muted" | "success" | "info" } {
  switch (item.state) {
    case "ready":
      return { label: "已出图", tone: "success" }
    case "inherited":
      return {
        label:
          item.inherit_from_chapter === null ? "沿用之前的图" : `沿用第 ${item.inherit_from_chapter} 章`,
        tone: "info",
      }
    default:
      return { label: "待出图", tone: "muted" }
  }
}

/** 资产提示词就绪状态徽标（提示词已就绪 / 待填提示词） */

export function assetPromptBadge(
  item: {
    has_prompt?: boolean
    master_prompt?: string
    prompt_status?: "ready" | "pending" | "missing"
    video_ready?: boolean
  },
): { label: string; tone: "success" | "muted" } {
  if (item.video_ready === true) {
    return { label: "视频参考就绪", tone: "success" }
  }
  const ready = item.prompt_status
    ? item.prompt_status === "ready"
    : Boolean(
        item.has_prompt ||
          (typeof item.master_prompt === "string" && item.master_prompt.trim().length > 0),
      )
  if (item.video_ready === false) {
    return { label: ready ? "提示词就绪 · 图未就绪" : "待填提示词", tone: "muted" }
  }
  return ready ? { label: "提示词已就绪", tone: "success" } : { label: "待填提示词", tone: "muted" }
}

/** 各资产 kind 的黄金主视角；顺序同时用于检查器平铺槽与媒体工作台。 */

export const PRIMARY_VIEW_ROLES_BY_KIND = {
  character: ["appearance", "full_body_proportion", "back"],
  scene: ["location", "location_reverse"],
  prop: ["prop_form"],
  group: ["crowd_uniform"],
  costume: ["appearance", "back", "detail"],
} as const satisfies Record<AssetListItem["kind"], readonly MediaRole[]>

/** 仅在有明确特征需求时展开的可选视角。 */

export const OPTIONAL_VIEW_ROLES_BY_KIND = {
  character: ["side"],
  scene: ["location_high"],
  prop: [],
  group: [],
  costume: [],
} as const satisfies Record<AssetListItem["kind"], readonly MediaRole[]>

/** 上游拆图参考，不属于当前资产的成片 QA 槽位。 */

export const UPSTREAM_SHEET_ROLES_BY_KIND = {
  character: ["master_sheet"],
  scene: ["master_sheet"],
  prop: ["master_sheet"],
  group: ["master_sheet"],
  costume: [],
} as const satisfies Record<AssetListItem["kind"], readonly MediaRole[]>

/** 旧导出兼容：历史调用方仍可读取完整角色集合。 */

export const VIEW_ROLES_BY_KIND = {
  character: ["appearance", "full_body_proportion", "three_quarter", "side", "back", "state_view", "master_sheet"],
  scene: ["location", "location_reverse", "location_high", "master_sheet"],
  prop: ["prop_form", "master_sheet"],
  group: ["crowd_uniform", "state_view", "master_sheet"],
  costume: ["appearance", "back", "detail"],
} as const satisfies Record<AssetListItem["kind"], readonly MediaRole[]>

/** 视角短名：槽位按钮与版本栈的主标签（C-ROLE-LABELS@1）。 */

export const ROLE_LABEL_MAP: Record<MediaRole, string> = {
  appearance: "半身母图",
  full_body_proportion: "全身正面",
  three_quarter: "3/4 侧颜",
  side: "特征侧颜",
  back: "全身背面",
  detail: "徽记材质特写",
  state_view: "状态/战损视图",
  location: "场景母版",
  location_reverse: "180° 反打",
  location_high: "高位俯瞰",
  prop_form: "道具主图",
  crowd_uniform: "群像制式",
  master_sheet: "多格设定母板",
  first_frame: "首帧",
  last_frame: "尾帧",
}

/** 比例角标：槽位按钮上的画幅短标；非固定画幅视角显示 —。 */

export const ROLE_ASPECT_RATIO: Record<MediaRole, string> = {
  appearance: "3:4",
  full_body_proportion: "3:4",
  three_quarter: "3:4",
  side: "3:4",
  back: "3:4",
  detail: "1:1",
  state_view: "3:4",
  location: "16:9",
  location_reverse: "16:9",
  location_high: "16:9",
  prop_form: "1:1",
  crowd_uniform: "16:9",
  master_sheet: "—",
  first_frame: "—",
  last_frame: "—",
}

/** 1 行规格微提示：右栏底部提示条专用，不再塞进视角胶囊。 */

export const ROLE_ASPECT_HINT: Record<MediaRole, string> = {
  appearance: "3:4 · 半身锁脸 · 独立主图",
  full_body_proportion: "3:4 · 垫半身母图生成",
  three_quarter: "3:4 · 垫母图生成",
  side: "3:4 · 串联垫半身 + 全身正面 · 仅不对称特征（刀疤/独眼罩/异色瞳/单侧发饰）",
  back: "3:4 · 串联垫半身 + 全身正面",
  detail: "1:1 · 徽记/腰牌/刺绣与面料特写",
  state_view: "3:4 · 垫母图生成",
  location: "16:9 · 无人深景深",
  location_reverse: "16:9 · 垫母版 · 相机公转 180°，禁止镜像",
  location_high: "16:9 · 垫母版 · 只抬俯仰角，左右不互换",
  prop_form: "1:1 · 纯白无缝底 · 单件居中无手持",
  crowd_uniform: "16:9 · 无个体脸",
  master_sheet: "仅作拆图参考，不直接用于视频生成",
  first_frame: "视频帧",
  last_frame: "视频帧",
}

export function heroRoleForKind(kind: AssetListItem["kind"]): MediaRole {
  if (kind === "scene") return "location"
  if (kind === "prop") return "prop_form"
  if (kind === "group") return "crowd_uniform"
  return "appearance"
}

export function assetViewRolesForKind(kind: AssetListItem["kind"]): readonly MediaRole[] {
  return [
    ...PRIMARY_VIEW_ROLES_BY_KIND[kind],
    ...OPTIONAL_VIEW_ROLES_BY_KIND[kind],
  ]
}

export function resolveRolePromptFromItem(item: AssetListItem, role: MediaRole): string {
  if (item.target_prompt && (!item.target_role || item.target_role === role)) {
    return item.target_prompt.trim()
  }
  const explicit = String(item.view_prompts?.[role] ?? "").trim()
  if (explicit) return explicit
  if (role === heroRoleForKind(item.kind)) return String(item.master_prompt ?? "").trim()
  if (role === "master_sheet") return String(item.four_panel_prompt ?? "").trim()
  return ""
}

/** 出图预览请求体：动作、项目、图号与目标视角。 */

export function assetImagePreviewBodyOf(
  project: string,
  code: string,
  view: string = "master",
): Record<string, string> {
  return { action: "asset-image", project, code, view, drama: project }
}

/**
 * 资产条目 → v2 造型定位：后端 `asset_image` job 的必填 look_uid / role 解析器。
 *
 * - lookUid：先按造型卡自身的 look_id 直查；再经身份（base_code / 规范名）
 *   定位基础造型，最后退回该身份的首条造型。找不到任何造型记录返回 null，
 *   调用方必须在调 `/api/paid/preview` 之前就此打住——没有 look_uid 的生图
 *   注定被后端 422 拒掉，先报价只会白耗一次确认令牌。
 * - role：角色 / 群像母图 `appearance`、场景 `location`、道具 `prop_form`。
 */

export function resolveAssetImageTarget(
  item: AssetListItem,
  identities: readonly RegistryIdentity[],
  looks: readonly RegistryLook[],
  override?: { role?: MediaRole; lookUid?: string; prompt?: string },
): { lookUid: string; role: MediaRole; prompt?: string } | null {
  const role = override?.role ?? item.target_role ?? heroRoleForKind(item.kind)
  const code = (item.code || "").trim()
  const resolvedPrompt = String(
    override?.prompt ?? item.target_prompt ?? resolveRolePromptFromItem(item, role) ?? "",
  ).trim()

  const requestedLookUid = override?.lookUid ?? item.target_look_uid
  const requestedLook = requestedLookUid ? looks.find((lk) => lk.uid === requestedLookUid) : null
  if (requestedLook) {
    return resolvedPrompt
      ? { lookUid: requestedLook.uid, role, prompt: resolvedPrompt }
      : { lookUid: requestedLook.uid, role }
  }
  const direct = looks.find((lk) => lk.look_id === code)
  if (direct) {
    return resolvedPrompt ? { lookUid: direct.uid, role, prompt: resolvedPrompt } : { lookUid: direct.uid, role }
  }

  const identity =
    identities.find((id) => id.base_code === code) ||
    identities.find((id) => id.canonical_name === item.name) ||
    null
  if (identity) {
    const entityLooks = looks.filter((lk) => lk.entity_id === identity.entity_id)
    const base =
      entityLooks.find((lk) => lk.variant_type === "base") ||
      entityLooks.find((lk) => !lk.parent_uid) ||
      entityLooks[0]
    if (base) return resolvedPrompt ? { lookUid: base.uid, role, prompt: resolvedPrompt } : { lookUid: base.uid, role }
  }
  return null
}

/**
 * 出图执行请求体：必须带确认令牌 + look_uid + role（后端 422 校验前移，缺了就别发）。
 * 没拿到令牌（用户还没确认 / 报价被阻断）或缺造型定位时返回 null ——
 * 调用方据此**不发请求**，这是「未确认绝不生成」在类型层的兜底。
 */

export function assetImageGenerateBodyOf(
  project: string,
  code: string,
  confirmToken: string | undefined,
  target: AssetImageGenerateTarget | null,
): Record<string, unknown> | null {
  const token = typeof confirmToken === "string" ? confirmToken.trim() : ""
  if (!token) return null
  const lookUid = typeof target?.lookUid === "string" ? target.lookUid.trim() : ""
  if (!lookUid || !target?.role) return null
  return {
    project,
    drama: project,
    code,
    view: target.view ?? "master",
    look_uid: lookUid,
    role: target.role,
    prompt: target.prompt ?? "",
    prompt_sha: target.promptSha ?? "",
    model: target.model ?? "",
    attempt: target.attempt ?? 1,
    confirm_token: token,
    ...(target.clientRequestId ? { client_request_id: target.clientRequestId } : {}),
  }
}

/**
 * 批量出图预览请求体：多条 items 一次报价，服务端给每条各签一张确认令牌。
 * 逐条的生成请求体仍走 assetImageGenerateBodyOf（各带各的令牌）。
 */

export function assetImageBatchPreviewBodyOf(
  project: string,
  codes: readonly string[],
  view: string = "master",
): Record<string, unknown> | null {
  const items = codes
    .map((code) => code.trim())
    .filter((code) => code !== "")
    .map((code) => ({ code, view }))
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
 * 挂载恢复的纯工具（分镜部分）
 * ------------------------------------------------------------------------ */

/**
 * hub-data 的 chapter_matrix → 已出过分镜的章号列表。
 *
 * has_storyboard 是后端后补的字段：没给（undefined）或不是 true 时按
 * 「还没有分镜」处理，不报错也不补造；章号不合法的项跳过。
 */

export function storyboardRestoredEpsOf(matrix: readonly unknown[]): number[] {
  const eps: number[] = []
  for (const raw of matrix) {
    if (!isRecord(raw)) continue
    if (raw.has_storyboard !== true) continue
    const chapter = toIntegerPositive(raw.chapter)
    if (chapter === null) continue
    eps.push(chapter)
  }
  return eps
}

export function reduceAssetLockChangedCase(state: FlowState, action: Extract<FlowAction, { type: "asset_lock_changed" }>): FlowState {
    // 清单锁定只影响本章的分镜准入：同值重复下发保持原引用（幂等）
    const ep = toIntegerPositive(action.chapter)
    if (ep === null) return state
    if (state.assetLocked[ep] === action.locked) return state
    return commit(state, { assetLocked: { ...state.assetLocked, [ep]: action.locked } })
}

export function reduceStoryboardStartedCase(state: FlowState, action: Extract<FlowAction, { type: "storyboard_started" }>): FlowState {
    const ep = toIntegerPositive(action.chapter)
    if (ep === null) return state
    if (state.storyboardStatus[ep] === "running") return state
    // 重出这一章：上一轮的失败原因、提醒与镜头摘要都不再保留
    const storyboardIssues = { ...state.storyboardIssues }
    delete storyboardIssues[ep]
    const storyboardWarnings = { ...state.storyboardWarnings }
    delete storyboardWarnings[ep]
    const storyboardShots = { ...state.storyboardShots }
    delete storyboardShots[ep]
    // 重出这一章：上一轮失败时带回的清单计数一并清掉，新一轮会重新带
    const storyboardAssetStats = { ...state.storyboardAssetStats }
    delete storyboardAssetStats[ep]
    // 重出这一章：上一轮按旧模型重判的段长条目一并清掉，新一轮结果会重新写入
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

export function reduceStoryboardDoneCase(state: FlowState, action: Extract<FlowAction, { type: "storyboard_done" }>): FlowState {
    const ep = toIntegerPositive(action.chapter)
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

export function reduceStoryboardFailedCase(state: FlowState, action: Extract<FlowAction, { type: "storyboard_failed" }>): FlowState {
    const ep = toIntegerPositive(action.chapter)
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
    // 旧版本后端不带时清掉该章上一轮残留，绝不补造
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

export function reduceStoryboardResetCase(state: FlowState, action: Extract<FlowAction, { type: "storyboard_reset" }>): FlowState {
    const ep = toIntegerPositive(action.chapter)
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

export function reduceStoryboardWarningsCase(state: FlowState, action: Extract<FlowAction, { type: "storyboard_warnings" }>): FlowState {
    // 切换出片模型成功后，只替换灰栏里的旧段长条目；不动出分镜状态与提示词三态
    const ep = toIntegerPositive(action.chapter)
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

export function reduceSegmentNoticesCase(state: FlowState, action: Extract<FlowAction, { type: "segment_notices" }>): FlowState {
    // 段长消息的 chapter 必须是正整数本身：小数不截断、不落账，避免覆盖别的章
    const ep = toPositiveInt(action.chapter)
    if (ep === null) return state
    const warnings = action.notices?.warnings ?? []
    const errors = action.notices?.errors ?? []
    // 两个数组都空：删掉该章键，不留空对象
    if (warnings.length === 0 && errors.length === 0) {
      if ((state.segmentNotices ?? {})[ep] === undefined) return state
      const segmentNotices = { ...state.segmentNotices }
      delete segmentNotices[ep]
      return commit(state, { segmentNotices })
    }
    const next: VideoModelChapterNotices = { warnings: [...warnings], errors: [...errors] }
    if (sameNotices((state.segmentNotices ?? {})[ep], next)) return state
    return commit(state, {
      segmentNotices: { ...state.segmentNotices, [ep]: next },
    })
}

export function reduceSegmentNoticesAllCase(state: FlowState, action: Extract<FlowAction, { type: "segment_notices_all" }>): FlowState {
    // 挂载恢复与切换成功都是整份替换：只保留非空项，键统一转成正整数
    const next: Record<number, VideoModelChapterNotices> = {}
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

export function reduceStoryboardRestoredCase(state: FlowState, action: Extract<FlowAction, { type: "storyboard_restored" }>): FlowState {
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

export function reducePromptStatusCase(state: FlowState, action: Extract<FlowAction, { type: "prompt_status" }>): FlowState {
    // 单章更新：后端预检 / 编译 / 出分镜结果给出的三态，原样落账
    const ep = toIntegerPositive(action.chapter)
    if (ep === null) return state
    if (!isPromptStatus(action.status)) return state
    if (state.promptStatus[ep] === action.status) return state
    return commit(state, { promptStatus: { ...state.promptStatus, [ep]: action.status } })
}

export function reducePromptsRestoredCase(state: FlowState, action: Extract<FlowAction, { type: "prompts_restored" }>): FlowState {
    // 批量恢复：挂载时按磁盘哈希恢复三态，坏值 / 非法章号跳过，绝不补造
    let changed = false
    const promptStatus = { ...state.promptStatus }
    for (const item of action.items) {
      const chapter = toIntegerPositive(item?.chapter)
      if (chapter === null || !isPromptStatus(item?.status)) continue
      if (promptStatus[chapter] === item.status) continue
      promptStatus[chapter] = item.status
      changed = true
    }
    if (!changed) return state
    return commit(state, { promptStatus })
}
