import * as React from "react"
import { toast } from "sonner"
import {
  AlertTriangle,
  Boxes,
  Clapperboard,
  FileText,
  ListChecks,
  MoreHorizontal,
  RefreshCw,
  Sparkles,
  Upload,
} from "lucide-react"

import { api, isRequestRejected } from "@/api/client"
import type {
  PromptsPreflightResponse,
  SceneGateReport,
  StoryboardCompletionResponse,
  VideoModelRule,
} from "@/api/client"
import { ApiError, describeRequestError, isAbortError } from "@/api/http"
import { isLLMRequestCancelled } from "@/api/llmCancellation"
import { StageEmpty } from "@/components/common/StageEmpty"
import { TooltipHint } from "@/components/common/TooltipHint"
import { ImportNovelPanel } from "@/components/onboarding/ImportNovelPanel"

import { ConfirmDialog } from "@/components/onboarding/novel/ConfirmDialog"
import { SceneConfirmDialog } from "@/components/onboarding/novel/SceneConfirmDialog"
import { SplitModeDialog } from "@/components/onboarding/novel/SplitModeDialog"
import { StyleCardDialog } from "@/components/onboarding/novel/StyleCardDialog"
import { ExternalResultDialog } from "@/components/onboarding/novel/ExternalResultDialog"

import { ChapterTablePanel } from "@/components/onboarding/novel/ChapterTablePanel"
import { EpisodeRows } from "@/components/onboarding/novel/EpisodeRows"
import { SectionCard } from "@/components/onboarding/novel/SectionCard"
import type { ChapterItem, ScriptEpisodeView } from "@/types"

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"

import { Button } from "@/components/ui/button"

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,

  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"

import { Spinner } from "@/components/ui/spinner"

import { useLLMOperation } from "@/hooks/useLLMOperation"

import {
  FLOW_SKILLS,
  assetStatsOf,
  canCompleteStoryboard,
  promptPreflightNotices,
  storyboardCompletionOf,
  storyboardCompletionNotices,
  STORYBOARD_COMPLETION_CONFIRMATION,



  episodeCountCheckOf,
  episodesForChapter,
  episodeRestoreItemsOf,
  failureTitleOf,
  flowEventName,

  initialFlowState,
  isPromptStatus,
  issuesOf,
  lockedStyleOf,
  nextPendingEp,

  planModePayload,
  planSummaryOf,
  latestStoryboardTaskOf,
  reduceFlow,
  replanRequest,
  scriptInitPayloadOf,

  shouldApplyRestore,
  splitFinishedMessageOf,

  storyboardBackgroundEps,
  storyboardRestoredEpsOf,
  storyboardTaskEpOf,
  styleSwitchDecision,
  taskBelongsToProject,
  taskStopRequestOf,
  warningsOf,
  writeEntryBlockedReasonOf,
  latestTraceSteps,
  type FlowAction,
  type FlowEpisodePreview,
  type FlowEpisodeScriptStatus,
  type FlowEpisodeCountCheck,
  type FlowPlanSummary,
  type FlowState,
  type FlowStep,

  type PromptStatus,
  type SeamStrategy,
  type StoryboardAssetStats,
} from "@/lib/novelFlow"
import type { ImportSummary } from "@/lib/novelImport"

import {
  DEFAULT_VIDEO_MODEL,
  normalizeVideoModel,
  segmentNoticesByEp,
  segmentRuleHint,
  stripSegmentNotices,
  type VideoModel,
} from "@/lib/videoModel"
import { stylePickerLabel } from "@/lib/stylePicker"
import type { CapacityConflictAudit, DramaInfo, PipelineNumbers, StudioTask, StyleCard, StyleLockInfo, StyleModel } from "@/types"
import type { AssetChangeImpact, AssetListItem, AssetListResponse, AssetUpdateItem } from "@/types"

/** C-PAGE@1：与 OneClickShell（T4）的 props 契约，字段名与含义一个字都不能改 */
/**
 * 任务中心「查看」的落点：写剧本落分集任务、资产落资产面板，其余交分镜面板。
 * 与 `taskViewTargetOf` 的 stage 字段一一对应；不认识的值按分镜处理。
 */
const SCRIPT_TASK_STAGES = new Set(["script", "script_draft", "write_script", "episodes"])
const ASSET_TASK_STAGES = new Set(["asset", "assets", "extract_assets"])

/** 整链运行中的当前步骤 → 人话：按钮被拦时必须说清「现在在做什么」 */
function busyStepLabelOf(step: FlowStep | null): string {
  if (step === "read_source") return "读原著"
  if (step === "plan_episodes") return "拆分集"
  return "处理中"
}

/** 拆集入口被整链拦住时的统一提示：既说原因，也给出「停止」这个唯一出口 */
function splitBusyNoticeOf(step: FlowStep | null): string {
  return `现在正在${busyStepLabelOf(step)}，等它跑完再拆；要立刻停下就点「停止」。`
}

/**
 * 页面瞬时提示的唯一出口：走 shadcn 官方 sonner 提示条（`ui/sonner.tsx`），
 * 不再在页面顶部压一条全宽 Alert 横幅——横幅离触发动作太远，也不是官方 Alert 的用法。
 *
 * 放在模块层而不是组件里：它只是一次性动作，不带任何组件状态，也就不该进依赖数组；
 * 固定 id 让后一条替换前一条（与原来单值 notice 的语义一致），空串＝关掉当前提示。
 */
let flowNoticeToastId: string | number | null = null
function setNotice(message: string) {
  if (flowNoticeToastId !== null) {
    toast.dismiss(flowNoticeToastId)
    flowNoticeToastId = null
  }
  const text = message.trim()
  if (!text) return
  flowNoticeToastId = toast.info(text, { closeButton: true })
}

/**
 * 后端「分场待确认」事件的形状校验（P0-1）。
 * 形状不对一律当「没给」：不补造场次、不猜指纹——猜一个指纹过去只会让后端
 * 判成「确认的那一版对不上」，用户看到的仍是一次莫名其妙的失败。
 */
function sceneGateReportOf(data: Record<string, unknown> | null | undefined): SceneGateReport | null {
  if (!data) return null
  const rawScenes = data.scenes
  const hash = typeof data.scene_plan_hash === "string" ? data.scene_plan_hash.trim() : ""
  if (!Array.isArray(rawScenes) || !hash) return null
  const scenes: SceneGateReport["scenes"] = []
  for (const item of rawScenes) {
    if (!item || typeof item !== "object") return null
    const row = item as Record<string, unknown>
    const index = Number(row.index)
    if (!Number.isFinite(index) || index <= 0) return null
    scenes.push({
      index,
      place: typeof row.place === "string" ? row.place : "",
      time: typeof row.time === "string" ? row.time : "",
      inout: typeof row.inout === "string" ? row.inout : "",
      actions: Number(row.actions) || 0,
      dialogues: Number(row.dialogues) || 0,
      shots: Number(row.shots) || 0,
      tones: Number(row.tones) || 0,
    })
  }
  const diagnostics: SceneGateReport["diagnostics"] = []
  if (Array.isArray(data.diagnostics)) {
    for (const item of data.diagnostics) {
      if (!item || typeof item !== "object") continue
      const row = item as Record<string, unknown>
      if (typeof row.message !== "string") continue
      diagnostics.push({
        level: typeof row.level === "string" ? row.level : "WARN",
        code: typeof row.code === "string" ? row.code : "",
        message: row.message,
        hint: typeof row.hint === "string" ? row.hint : "",
        scene: Number(row.scene) || null,
      })
    }
  }
  // 同码归并（后端按 code 算好）：一条根因只摆一行，缺字段时按逐条诊断画
  const summary: NonNullable<SceneGateReport["diagnostics_summary"]> = []
  if (Array.isArray(data.diagnostics_summary)) {
    for (const item of data.diagnostics_summary) {
      if (!item || typeof item !== "object") continue
      const row = item as Record<string, unknown>
      if (typeof row.message !== "string") continue
      summary.push({
        level: typeof row.level === "string" ? row.level : "WARN",
        code: typeof row.code === "string" ? row.code : "",
        count: Number(row.count) || 1,
        message: row.message,
        hint: typeof row.hint === "string" ? row.hint : "",
        scenes: Array.isArray(row.scenes) ? row.scenes.map(Number).filter(Number.isFinite) : [],
      })
    }
  }
  const ep = Number(data.ep)
  return {
    ep: Number.isFinite(ep) ? ep : null,
    ok: diagnostics.every((d) => d.level !== "FAIL"),
    scenes,
    diagnostics,
    diagnostics_summary: summary.length > 0 ? summary : undefined,
    scene_plan_hash: hash,
    source: typeof data.source === "string" ? data.source : "",
  }
}

/**
 * 「重新分集」链路里的集数说明句：只写进运行日志，不弹框、不阻断。
 * 只报事实——实际拆出几集；不存在「用户设定过几集」这回事。
 */
function replanCountNoticeOf(check: FlowEpisodeCountCheck | null): string | null {
  if (!check) return null
  return `实际拆出 ${check.actual} 集。`
}

export interface NovelFlowPageProps {
  /** 当前剧目；为 null 时不展示「开始」，只给一句「先在我的剧目里选一本书」 */
  drama: DramaInfo | null
  /** 画风卡来源 = PipelineManifest.styles；为 null 时禁用开始并提示「还读不到画风清单」 */
  styleModel: StyleModel | null
  /** 段数估算来源 = PipelineManifest.numbers；为 null 时段数列留空 */
  numbers: PipelineNumbers | null
  /** 剧目列表读取失败的原因（沿用 OneClickShell 的 readError） */
  readError: string
  onRetryRead: () => void
  /** 返回「我的剧目」——唯一回退入口 */
  onBack: () => void

  /**
   * 从任务中心「查看」带来的落点：滚到这一集的分镜卡并展开。
   * 一次性目标；消费后由父层清空（不改变阶段、不重新发起任何请求）。
   */
  focusTarget?: { ep: number; stage: string } | null
  onFocusConsumed?: () => void
  /** 上报侧栏底部要展示的流程统计；只读派生，不影响页面任何动作 */
  onStatsChange?: (stats: {
    episodes: number
    scriptDone: number

    storyboardDone: number
  }) => void
}

type SourceStatus = "loading" | "ready" | "empty" | "error"

interface SourceState {
  status: SourceStatus
  chapters: number
  chars: number
  message: string
}

interface PlanInfo {
  /** 后端已确认「只追加成立且确实有新章节」时才 > 0 */
  pending: number
  summary: FlowPlanSummary | null
  stale: boolean
}

/**
 * 一集的清单读取视图：只缓存后端给的结果。
 * state / inherit_from_ep / has_image 都不在这里推导——组件照后端字段渲染。
 */
interface AssetListView {
  items: AssetListItem[]
  locked: boolean
  notes: string[]
  degradedReason: string
  revision: number
}


/** 集数只走智能推荐：分集弹窗只做确认，不再提供任何拆集方式选项。 */

const INITIAL_SOURCE: SourceState = { status: "loading", chapters: 0, chars: 0, message: "" }
const INITIAL_PLAN: PlanInfo = { pending: 0, summary: null, stale: false }

/**
 * 「已经写好、只是没收到完成信号」的提示文案。
 *
 * 写剧本的 SSE 结算帧丢失（断线 / 超时）时，后端其实已经把正稿落盘；
 * 这时把失败降级成这句提示，不显示「失败 + 重试这一集」。
 */
const SCRIPT_PERSISTED_NOTICE = "剧本其实已经写好了（后端已保存），刚才只是没收到完成信号。"

/** 「重新分集」弹窗的固定后果说明；运行中被拦时这句仍然保留，后面再拼拦截原因 */
const REPLAN_NOTICE =
  "确认后先作废上述内容，再重新分集；拆完停在分集结果，写剧本要另外点。"


/**
 * 把外层请求的取消信号转发给本集自己的 controller。
 *
 * 写剧本的兜底要「立即中断」：直接 abort 本集 controller 就会断开在途的流式
 * 连接，不必等 llm.cancel() 的服务端往返；同时 llm 自己的取消（用户切阶段 /
 * 别的停止入口）仍要通过这条转发生效，两路谁先来都断流。
 * 返回解绑函数：本集请求收尾时调用，避免长时间挂着监听。
 */
function forwardAbort(source: AbortSignal, target: AbortController): () => void {
  if (source.aborted) {
    target.abort()
    return () => undefined
  }
  const onAbort = () => target.abort()
  source.addEventListener("abort", onAbort, { once: true })
  return () => source.removeEventListener("abort", onAbort)
}

/** 字数说人话：过万用「万字」 */
function formatChars(chars: number): string {
  if (!Number.isFinite(chars) || chars <= 0) return "0 字"
  if (chars >= 10000) {
    return `${(chars / 10000).toFixed(1).replace(/\.0$/, "")} 万字`
  }
  return `${Math.round(chars)} 字`
}


/**
 * C-STYLE@1 第 3 条：参数组取该卡「基线组」，没有基线组就取该卡第一组。
 * 空串表示这张卡没有可用参数组。
 */
function groupForCard(styleModel: StyleModel | null, cardCode: string): string {
  if (!styleModel || !cardCode) return ""
  const groups = styleModel.groups.filter((group) => group.card === cardCode)
  if (groups.length === 0) return ""
  const baseline = groups.find((group) => group.baseline)
  return (baseline ?? groups[0]).code
}

/** 失败原因翻成一句人话（R3.10）：不把原始堆栈或英文错误码当唯一信息 */

function describeRunFailure(error: unknown): string {
  if (isRequestRejected(error)) {
    return `还没法开始写剧本：${error.message}`
  }
  if (error instanceof ApiError) {
    if (error.status === 409) return error.message || "上一次还没结束，等一会儿再试"
    return error.message || "有一环没成功，请再试一次"
  }
  return describeRequestError(error)
}

/**
 * 未登记门（C-ASSET-GATE@1）拦截报文里的清单 → 失败卡逐条原因。
 * 只认非空字符串 name；形状不对当没给，绝不补造。
 */
function unregisteredIssuesOf(data: Record<string, unknown>): string[] {
  if (!Array.isArray(data.unregistered)) return []
  const out: string[] = []
  for (const item of data.unregistered) {
    if (typeof item !== "object" || item === null) continue
    const row = item as Record<string, unknown>
    const name = typeof row.name === "string" ? row.name.trim() : ""
    if (!name) continue
    const kind = row.kind === "scene" ? "场景" : "角色"
    const line = typeof row.line === "number" && row.line > 0 ? `（第 ${row.line} 行）` : ""
    out.push(`${name}${line} · ${kind}未登记`)
  }
  return out
}

/** 后台运行中的集号数组 → 分镜卡 / 连出队列判定用的 Record 形状 */
function backgroundRecordOf(eps: readonly number[]): Record<number, true> {
  return Object.fromEntries(eps.map((ep) => [ep, true as const]))
}

/**
 * 单集提取收尾的一句人话（停止 / 降级 / 正常三种）。
 *
 * 只读后端给的字段：`cancelled` 与 `degraded/degraded_reason` 都由服务端冻结语义，
 * 这里不自行判定成功，也不把「降级」说成失败——降级清单已经落盘了，补提即可。
 */
function assetExtractOneNoticeText(
  ep: number,
  payload: AssetListResponse,
  cancelled: boolean,
): string {
  // 影响面（P2）：清单内容真的变了且本集已有分镜 → 后端已落失效标记，这里把镜头数说出来
  const staleSuffix =
    payload.impact?.stale === true
      ? `；本集已有 ${payload.impact.shots} 个镜头需重新出分镜`
      : ""
  if (cancelled) return `第 ${ep} 集已停止提取：清单保留到停止前完成的部分`
  if (payload.degraded === true) {
    const reason = typeof payload.degraded_reason === "string" ? payload.degraded_reason.trim() : ""
    return `第 ${ep} 集只列出了能确定识别的部分${reason ? `（${reason}）` : ""}，可再点「重新提取」补齐${staleSuffix}`
  }
  const total = Array.isArray(payload.items) ? payload.items.length : 0
  const counts = payload.extracted
  const detail = counts
    ? `（本次识别 人物 ${counts.characters} · 场景 ${counts.scenes} · 道具 ${counts.props}）`
      : ""
  return `第 ${ep} 集资产清单已更新：共 ${total} 项${detail}${staleSuffix}`
}


/**
 * 出分镜 done 事件里的 `result.prompts_status`（C-STORYBOARD-RESULT@1）。
 * result 不是对象、字段缺失或值不在三态里时一律当没给，不抛错也不补造。
 */
function promptsStatusOfResult(result: unknown): PromptStatus | undefined {
  if (typeof result !== "object" || result === null || Array.isArray(result)) return undefined
  const value = (result as Record<string, unknown>).prompts_status
  return isPromptStatus(value) ? value : undefined
}

/**
 * 自定义集数的容量冲突（409 + stage=capacity_conflict）：只有审计字段齐全才认，
 * 其余 409 仍走 describeRunFailure 的通用文案。
 */
function capacityConflictOf(error: unknown): CapacityConflictAudit | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  const body = error.body
  if (typeof body !== "object" || body === null || Array.isArray(body)) return null
  const record = body as Record<string, unknown>
  if (record.stage !== "capacity_conflict") return null
  const audit = record.capacity_conflict_audit as CapacityConflictAudit | undefined
  if (!audit || typeof audit.requested_episode_count !== "number" || !audit.capacity_range) return null
  return audit
}

/**
 * 容量冲突留在运行日志里的一句：只说「哪一步需要确认」。
 * 区间与代价只讲一次，由弹窗完整展示；这里再复述一遍会被单行截断，也读着重复。
 */
function capacityConflictNoticeOf(audit: CapacityConflictAudit): string {
  const range = `${audit.capacity_range.lo}~${audit.capacity_range.hi}`
  const side = audit.conflict_status === "BELOW_RANGE" ? "低于" : "超出"
  return `自定义集数 ${audit.requested_episode_count} 集${side}容量区间（约 ${range} 集），去弹窗里确认。`
}

/**
 * 集数选择门 → 请求选项：smart 不带任何集数字段；自定义集数正整数才传。
 * 冲突审计后集数没变 → 这次点击就是二次确认（带 override）；
 * 改了集数 → 按新集数重新审计，绝不把旧确认挪给新数字。
 */
function splitCountOptionsOf(
  mode: "smart" | "custom",
  customCount: string,
  conflict: CapacityConflictAudit | null,
): { episodeCount?: number; confirmCapacityOverride?: boolean } | undefined {
  if (mode !== "custom") return undefined
  const count = Number.parseInt(customCount.trim(), 10)
  if (!Number.isInteger(count) || count <= 0) return undefined
  if (conflict && conflict.requested_episode_count === count) {
    return { episodeCount: count, confirmCapacityOverride: true }
  }
  return { episodeCount: count }
}






/**
 * 「原著与分集」屏：导入 → 点一次开始 → 看谁在干活、写出来什么 → 停下确认。
 *
 * 状态约定（C-PAGE@1）：
 * - 全部流式事件都经 reduceFlow 归并，界面只渲染 FlowState；
 * - 不写 URL，回退只走 onBack；
 * - 确认动作只出现在底部一处，一次会话最多触发一次。
 */
/**
 * memo 化：任务中心轮询每 2.5s 更新一次外壳统计，外壳重渲染不再连带整个
 * 工作台重渲染；工作台自身的 flow 状态变化照常触发内部渲染。
 */
export const NovelFlowPage = React.memo(function NovelFlowPage(props: NovelFlowPageProps) {
  // 换剧目时用 key 整体重挂载：流式状态、已读章节数、画风选择都不会串到另一本书
  return <NovelFlowBody key={props.drama?.path ?? "none"} {...props} />
})

function NovelFlowBody({
  drama,
  styleModel,
  numbers,
  readError,
  onRetryRead,
  onBack,
  focusTarget,
  onFocusConsumed,
  onStatsChange,
}: NovelFlowPageProps) {
  const project = drama?.path ?? ""

  const [flow, setFlow] = React.useState<FlowState>(initialFlowState)
  const flowRef = React.useRef<FlowState>(initialFlowState)
  const dispatch = React.useCallback((action: FlowAction) => {
    const next = reduceFlow(flowRef.current, action)
    flowRef.current = next
    setFlow(next)
  }, [])

  const [source, setSource] = React.useState<SourceState>(INITIAL_SOURCE)
  const [planInfo, setPlanInfo] = React.useState<PlanInfo>(INITIAL_PLAN)

  /**
   * 分场确认点（P0-1）：定稿→逐镜之间那一次确认。
   * `sceneConfirm` 是「弹窗里正等着人点头的那一集 + 后端算出的清单」；
   * `sceneHashRef` 存用户已确认过的指纹，下一轮请求原样带回去（用一次就消耗）。
   */
  const [sceneConfirm, setSceneConfirm] = React.useState<{
    ep: number
    report: SceneGateReport
  } | null>(null)
  const sceneHashRef = React.useRef<Record<number, string>>({})
  /** 服务端剧本快照（scripts/ 落盘成稿的集）的 ref 镜像：出分镜门禁在刷新页面后也要能读到 */
  const reviewEpisodesRef = React.useRef<ScriptEpisodeView[]>([])

  const [selectedCode, setSelectedCode] = React.useState("")
  const [seam, setSeam] = React.useState<SeamStrategy>("末帧回流")
  /** 当前剧目的出片模型（随剧目保存；挂载后由后端设置覆盖，缺省按 2.0） */
  const [videoModel, setVideoModel] = React.useState<VideoModel>(DEFAULT_VIDEO_MODEL)
  /** 后端给的当前模型段长规则；下拉提示只读它，不在组件里写区间数字 */
  const [videoModelRule, setVideoModelRule] = React.useState<VideoModelRule | null>(null)
  /** 切换出片模型是否在途：在途时禁用下拉，避免两次请求互相覆盖 */
  const [videoModelSaving, setVideoModelSaving] = React.useState(false)
  const [importOpen, setImportOpen] = React.useState(false)

  /**
   * 每次导入/刷新结束自增：给「剧本成稿快照」effect 当重拉信号（R6.4）。
   * 原著正文阅读区已移入章节面板（sourceCache），页面层不再常驻原文状态。
   */
  const [sourceEpoch, setSourceEpoch] = React.useState(0)

  /**
   * 任务台账证明「这一集正在后台出分镜」：离开页面后旧连接已断，
   * 这是回来后唯一可信的进行中证据。空对象 = 没有后台任务。
   */
  const [backgroundStoryboard, setBackgroundStoryboard] = React.useState<Record<number, true>>({})
  /** 每集是否在发送停止请求：只防同一集连点 */
  const [backgroundStopping, setBackgroundStopping] = React.useState<Record<number, boolean>>({})
  /** 还没开始 / 跳过拆分时，是否展示进入页面读到的已有分集 */
  const [baselineVisible, setBaselineVisible] = React.useState(true)
  /** 连写是否在进行中：给「停止连写」按钮用（停止标志本身放 ref，避免渲染竞态） */
  const [batchActive, setBatchActive] = React.useState(false)
  /** 智能章节列表（由 parseChapters 返回，一章一行） */
  const [parsedChapters, setParsedChapters] = React.useState<ChapterItem[]>([])
  /** 用户在章节表格中选中的章节号 */
  const [selectedChapter, setSelectedChapter] = React.useState<number | null>(() => {
    try {
      const saved = sessionStorage.getItem(`studio:${project}:selectedChapter`)
      if (saved) {
        const num = parseInt(saved, 10)
        if (!isNaN(num) && num > 0) return num
      }
    } catch {}
    return null
  })

  // 状态记忆与持久化：切页或刷新时不重置选中章节
  React.useEffect(() => {
    if (!project || selectedChapter === null) return
    try {
      sessionStorage.setItem(`studio:${project}:selectedChapter`, String(selectedChapter))
    } catch {}
  }, [selectedChapter, project])

  React.useEffect(() => {
    if (!project) return
    try {
      const saved = sessionStorage.getItem(`studio:${project}:selectedChapter`)
      if (saved) {
        const num = parseInt(saved, 10)
        if (!isNaN(num) && num > 0) {
          setSelectedChapter(num)
        }
      }
    } catch {}
  }, [project])
  /** 直接上传整本小说中 */
  const [directUploading, setDirectUploading] = React.useState(false)

  /** 画风管理弹窗：锁定态收纳成一行摘要后，「查看画风」在这里打开完整画风卡 */
  const [styleDialogOpen, setStyleDialogOpen] = React.useState(false)
  /** 已生成剧本列表（/script/episodes）：章节状态恢复与章节面板剧本缓存的唯一来源 */
  const [reviewEpisodes, setReviewEpisodes] = React.useState<ScriptEpisodeView[] | null>(null)

  /** 分集前的确认弹窗：确认后才把请求发出去 */
  const [splitGateOpen, setSplitGateOpen] = React.useState(false)
  /** 「重新分集」确认弹窗：作废清单一次问完 */
  const [replanOpen, setReplanOpen] = React.useState(false)

  /** 分集选择门（laoli 阶段④）：默认智能推荐；自定义集数是硬约束 */
  const [splitCountMode, setSplitCountMode] = React.useState<"smart" | "custom">("smart")
  const [splitCustomCount, setSplitCustomCount] = React.useState("")
  /** 容量冲突审计：后端 409 后重开弹窗展示，二次确认才带 override 重发 */
  const [capacityConflict, setCapacityConflict] = React.useState<{
    audit: CapacityConflictAudit
    mode: "start" | "replan"
  } | null>(null)
  /**
   * 运行中点了确认时的拦截原因：弹窗保持打开，原因就写在这里。
   * 关掉弹窗只在页面提示，用户会以为「点了没反应」——R7 要求说明当前在拆分集。
   */
  const [splitGateBusyNotice, setSplitGateBusyNotice] = React.useState("")
  const [replanBusyNotice, setReplanBusyNotice] = React.useState("")
  /** 每集「生成视频提示词」是否进行中：只防同一集重复点击，不参与出分镜互斥 */
  const [promptBusy, setPromptBusy] = React.useState<Record<number, boolean>>({})
  /** 每集预检阻断项 / 编译说明：后端 message 与 hint 原样展示，不做术语转义 */
  const [promptNotices, setPromptNotices] = React.useState<Record<number, readonly string[]>>({})
  const [promptPreflight, setPromptPreflight] = React.useState<Record<number, PromptsPreflightResponse>>({})
  const [completionEp, setCompletionEp] = React.useState<number | null>(null)
  const [pendingCompletionEp, setPendingCompletionEp] = React.useState<number | null>(null)
  const [refreshingEp, setRefreshingEp] = React.useState<number | null>(null)
  const [promptPreflightEpoch, setPromptPreflightEpoch] = React.useState(0)
  const promptScopeRef = React.useRef({ project })

  /* ---- 资产清单（第 4 步）：按集缓存后端视图，动作全部串行在同一套互斥下 ---- */
  const [assetLists, setAssetLists] = React.useState<Record<number, AssetListView>>({})
  const assetListsRef = React.useRef<Record<number, AssetListView>>({})
  /** 当前正在整理哪一集：null 表示还没有可整理的集（无正式剧本 / 没有分集） */
  const [assetEp, setAssetEp] = React.useState<number | null>(null)
  const [, setAssetLoading] = React.useState(false)
  /** 当前提取范围：单集；null 表示没有在提取（面板据此外观与禁用） */
  const [assetExtractingScope, setAssetExtractingScope] = React.useState<
    "single" | null
  >(null)
  const [assetRunningEp, setAssetRunningEp] = React.useState<number | null>(null)
  const [, setAssetSaving] = React.useState(false)
  /** 分镜失效名单（P2）：集号 → 需重出的镜头数；由后端 `.studio/storyboard-stale.json` 派生 */
  const [storyboardStaleShots, setStoryboardStaleShots] = React.useState<
    Record<number, number>
  >({})

  /** 外部分集计划弹窗：null=关闭；否则记录打开时落在哪个页签 */
  const [planExternalMode, setPlanExternalMode] = React.useState<"export" | "import" | null>(null)
  /** 外部剧本弹窗：null=关闭；否则记录打开时落在哪个页签 */
  const [scriptExternalMode, setScriptExternalMode] = React.useState<"export" | "import" | null>(null)
  /** 外部分镜弹窗：null=关闭；否则记录打开时落在哪个页签 */
  const [storyboardExternalMode, setStoryboardExternalMode] = React.useState<"export" | "import" | null>(null)

  /**
   * 整链重跑 / 重新拆集前清空资产清单的本地缓存。
   *
   * replan 会把 flow.assetLocked 清空，但缓存不清时预取会按「已加载」跳过，
   * 结果面板继续显示旧锁定态、出分镜的全局门却把同一集判成未锁定。
   * 清掉后由预取重新 GET 清单，locked 按接口重新回填，两边口径才能重新一致。
   */
  const resetAssetCache = React.useCallback(() => {
    assetListsRef.current = {}
    setAssetLists({})
    setAssetEp(null)
  }, [])

  const runIdRef = React.useRef(0)
  const abortRef = React.useRef<AbortController | null>(null)
  const planJobRef = React.useRef("")
  /** 分镜未登记门的二次确认（按集号）：被拦下的那一集下一次发起自动带上，发起即清空 */
  const ackUnregisteredRef = React.useRef<Record<number, boolean>>({})
  /** 连写「温和停止」标志：只置位，当前集写完即停，不中断进行中的请求 */
  const batchStopRef = React.useRef(false)
  /**
   * 最后一段模型流式输出到达的时间戳（毫秒）；0 表示本轮还没发出写剧本请求。
   * 温和停止的兜底计时以它为起点，而不是「点击停止的时间」。
   */
  const lastStreamAtRef = React.useRef(0)
  /** 温和停止兜底检查器：只在已点停止且当前集仍在进行时运行，集结束必须清掉 */
  const gentleStopTimerRef = React.useRef<number | null>(null)
  /** 当前这一集写剧本请求的 controller：兜底升级时直接 abort 它断开在途流 */
  const scriptAbortRef = React.useRef<AbortController | null>(null)
  /** 连写进行中的镜像：队列互斥与重入判定读它取最新值，不受渲染时序影响 */
  const batchActiveRef = React.useRef(false)
  /** 提示词动作进行中的镜像：重复点击时同步判定，不依赖渲染时序 */
  const promptBusyRef = React.useRef<Record<number, boolean>>({})
  const promptRevisionRef = React.useRef<Record<number, number>>({})
  const completionNoticesRef = React.useRef<Record<number, string[]>>({})
  /** 切换出片模型进行中的镜像：双击下拉时同步挡住第二次请求 */
  const videoModelSavingRef = React.useRef(false)

  /** 画风锁（后端 03-画风锁.md 的结构化摘要）：null 表示还没有锁定的画风 */
  const [styleLock, setStyleLock] = React.useState<StyleLockInfo | null>(null)
  /** 更换画风确认弹窗的目标卡编号；空串表示弹窗没开 */
  const [pendingSwitchCode, setPendingSwitchCode] = React.useState("")

  const llm = useLLMOperation(project)

  React.useEffect(() => {
    promptScopeRef.current = { project }
    promptBusyRef.current = {}
    promptRevisionRef.current = {}
    completionNoticesRef.current = {}
    videoModelSavingRef.current = false
    setVideoModelSaving(false)
    setPromptBusy({})
    setPromptNotices({})
    setPromptPreflight({})
    setCompletionEp(null)
    setPendingCompletionEp(null)
    setRefreshingEp(null)
    return () => { promptScopeRef.current = { project: "" } }
  }, [project])

  const applyPromptPreflight = React.useCallback((ep: number, preflight: PromptsPreflightResponse) => {
    setPromptPreflight((current) => ({ ...current, [ep]: preflight }))
    dispatch({ type: "prompt_status", ep, status: preflight.prompts_status })
  }, [dispatch])

  // 已保存的分镜先做免费预检，让补全入口在恢复页面和新草稿落盘后都可见。
  React.useEffect(() => {
    if (!project) return
    let alive = true
    const scope = promptScopeRef.current
    for (const [key, status] of Object.entries(flow.storyboardStatus)) {
      const ep = Number(key)
      if (status === "running") delete completionNoticesRef.current[ep]
      if ((status !== "done" && status !== "failed") || promptBusyRef.current[ep]) continue
      const revision = promptRevisionRef.current[ep] ?? 0
      void api.preflightPrompts(ep, project).then((preflight) => {
        if (!alive || promptScopeRef.current !== scope || promptBusyRef.current[ep]
          || (promptRevisionRef.current[ep] ?? 0) !== revision) return
        applyPromptPreflight(ep, preflight)
        setPromptNotices((current) => ({
          ...current, [ep]: [...(completionNoticesRef.current[ep] ?? []), ...promptPreflightNotices(preflight)],
        }))
      }).catch(() => { /* 点击免费编译时会再次预检并展示请求错误。 */ })
    }
    return () => { alive = false }
  }, [project, flow.storyboardStatus, promptPreflightEpoch, applyPromptPreflight])

  /**
   * 真实流信号：左栏输出区「本轮是否还在吐字」的唯一来源。
   *
   * 不用 `flow.phase === "running"`，也不用 `llm.active` 推导：运行标记只要锁没
   * 释放（锁泄漏）就会永远是 true，最后一行会永久停在 running、脉动不止。
   * 这里的信号只在真正发起流式请求时置 true，并在 finally 里立刻回落——
   * 超时 / 失败 / 取消 / 结算帧丢失都一样，不会悬着。
   *
   * 计数器而不是布尔：拆集流与写剧本流可能短暂嵌套（整链里先拆集再写第一集），
   * 内层结束时不能把外层仍在跑的流说成结束。
   */
  const [streaming, setStreaming] = React.useState(false)
  const streamDepthRef = React.useRef(0)
  const beginStream = React.useCallback(() => {
    streamDepthRef.current += 1
    setStreaming(true)
  }, [])
  const endStream = React.useCallback(() => {
    streamDepthRef.current = Math.max(0, streamDepthRef.current - 1)
    if (streamDepthRef.current === 0) setStreaming(false)
  }, [])

  /**
   * 收掉温和停止的兜底检查器。
   *
   * 必须在三个时点清掉：本集收尾（无论成败 / 中断）、连写队列收尾、组件卸载。
   * 漏清会在下一集里按上一集的计时误触发 abort。
   */
  const clearGentleStopWatch = React.useCallback(() => {
    if (gentleStopTimerRef.current !== null) {
      window.clearInterval(gentleStopTimerRef.current)
      gentleStopTimerRef.current = null
    }
  }, [])

  React.useEffect(() => clearGentleStopWatch, [clearGentleStopWatch])

  const refreshPlan = React.useCallback(async (target: string) => {
    try {
      const response = await api.getEpisodePlan(target)
      if (!response.ok) {
        setPlanInfo(INITIAL_PLAN)
        return
      }
      const summary = response.plan ? planSummaryOf(response.plan) : null
      setPlanInfo({
        pending: response.plan?.append_pending_chapters ?? 0,
        summary,
        stale: response.plan?.status === "stale",
      })
    } catch {
      // 分集读取失败不阻塞主流程：当作「还没有计划」处理
      setPlanInfo(INITIAL_PLAN)
    }
  }, [])

  /** 章节数的唯一口径是 parse-chapters（C-HTTP-IMPORT@1） */
  const refresh = React.useCallback(
    async (target: string) => {

      try {
        const parsed = await api.parseChapters("", target)
        if (parsed.ok && (parsed.chapters_count ?? 0) > 0) {
          if (parsed.chapters) {
            setParsedChapters(parsed.chapters)
            setSelectedChapter((prev) => prev ?? (parsed.recommended_chapter ?? parsed.chapters?.[0]?.num ?? 1))
          }
          setSource({
            status: "ready",
            chapters: parsed.chapters_count ?? 0,
            chars: parsed.total_chars ?? 0,
            message: "",
          })
        } else {
          setParsedChapters([])
          setSelectedChapter(null)
          setSource({ status: "empty", chapters: 0, chars: 0, message: "" })
        }
      } catch (error) {
        if (error instanceof ApiError && error.status === 400) {
          setSource({ status: "empty", chapters: 0, chars: 0, message: "" })
        } else {
          setSource({
            status: "error",
            chapters: 0,
            chars: 0,
            message: describeRequestError(error),
          })
        }
      } finally {
        // 概况每次读完（含重新导入触发的 refresh）都让阅读区重读原文（R6.4）：
        // 只自增序号，是否真的读取由「已导入且 0 集」的 effect 决定。
        setSourceEpoch((value) => value + 1)
      }
    },
    [],
  )

  // 进入页面即读原著概况（章节数的唯一口径）
  React.useEffect(() => {
    if (!project) return
    void refresh(project)
  }, [project, refresh])

  // 进入页面即恢复分集与每集状态：已分过集的项目不用点开始，
  // 就能直接在任务卡上「写这一集 / 写剧本」。
  // 两个请求并行；应用恢复前再查一次「还没开始跑」——用户已经点了开始的话，
  // 晚到的恢复响应一律丢弃，绝不打断进行中的读原著 / 拆分集 / 写剧本。
  React.useEffect(() => {
    if (!project) return
    let alive = true
    const startEpoch = runIdRef.current
    const appliesNow = () =>
      alive && shouldApplyRestore(flowRef.current.phase, startEpoch, runIdRef.current)
    const restorePlan = api
      .getEpisodePlan(project)
      .then((response) => {
        if (!appliesNow()) return
        const plan = response.ok && response.exists ? response.plan ?? null : null
        // 首次使用（还没有计划）：什么都不设置，页面空态与「开始」行为不变
        if (!plan) return
        const summary = planSummaryOf(plan)
        if (!summary) return
        setPlanInfo({
          pending: plan.append_pending_chapters ?? 0,
          summary,
          // 原著改过、旧分集失效时照常显示已有集，页顶的提示会引导重新拆
          stale: plan.status === "stale",
        })
        setBaselineVisible(true)
      })
      .catch(() => {
        // 分集读不到就当还没有计划：不阻塞、不报错
      })
    const restoreStatus = api
      .getDramaHubData(project)
      .then((hub) => {
        if (!appliesNow()) return
        // 只补空白：内存里已有进行中 / 已失败 / 已完成的集不会被覆盖（reducer 保证）
        dispatch({ type: "episodes_restored", items: episodeRestoreItemsOf(hub.episode_matrix) })
        // 分镜恢复：has_storyboard 是后端后补的字段，没给就当还没有分镜，
        // 不报错也不补造（storyboardRestoredEpsOf 里过滤），合并后自动生效
        const restoredEps = storyboardRestoredEpsOf(hub.episode_matrix ?? [])
        const restoredShots: Record<number, string[]> = {}
        for (const raw of hub.episode_matrix ?? []) {
          if (raw && typeof raw === "object" && Array.isArray((raw as any).storyboard_shots)) {
            const epNum = Number((raw as any).ep)
            if (epNum > 0) {
              restoredShots[epNum] = (raw as any).storyboard_shots
            }
          }
        }
        if (hub.storyboard_shots && typeof hub.storyboard_shots === "object") {
          for (const [k, v] of Object.entries(hub.storyboard_shots)) {
            const epNum = Number(k)
            if (epNum > 0 && Array.isArray(v)) {
              restoredShots[epNum] = v as string[]
            }
          }
        }
        dispatch({
          type: "storyboard_restored",
          eps: restoredEps,
          shots: restoredShots,
        })
        // 资产清单锁定态：hub 带了 asset_locked 就按集落账；没带时保持「没锁定」，
        // 首次拉清单会用接口的 locked 回填（见下方按集恢复的 effect）。
        for (const raw of hub.episode_matrix ?? []) {
          const locked = (raw as { asset_locked?: unknown }).asset_locked
          if (typeof locked !== "boolean") continue
          const ep = typeof raw?.ep === "number" ? raw.ep : Number.NaN
          if (!Number.isInteger(ep) || ep < 1) continue
          dispatch({ type: "asset_lock_changed", ep, locked })
        }
        // 提示词三态按磁盘哈希恢复：刷新页面不得把所有已有提示词显示成「未生成」。
        // 失败只记录不阻塞页面（缺省展示 missing），晚到的结果由 appliesNow 丢弃。
        void api
          .getPromptsStatus(undefined, project)
          .then((response) => {
            if (!appliesNow() || !response.ok) return
            dispatch({
              type: "prompts_restored",
              items: response.episodes
                .filter((item) => !promptBusyRef.current[item.ep] && !promptRevisionRef.current[item.ep])
                .map((item) => ({ ep: item.ep, status: item.prompts_status })),
            })
          })
          .catch(() => {
            // 读不到提示词状态不影响页面：按钮按「未生成」展示，点击后仍会重新预检
          })
      })
      .catch(() => {
        // 恢复不了就当一集都没写过：不影响页面
      })
    void Promise.all([restorePlan, restoreStatus])
    return () => {
      alive = false
    }
  }, [project, dispatch])

  /* ------------------------------------------------------------------ *
   * 后台运行中的分镜任务（C-TASK-CENTER@1）
   *
   * 用户离开页面不取消任务：这里只对照任务台账恢复「后台运行中」这一档，
   * 不重连旧流（旧连接已断）。任务跑完后重新读一次 hub-data，按后端落盘的
   * has_storyboard 把分镜卡恢复成 done；台账读不到时保持现状，绝不改写成「从未开始」。
   * ------------------------------------------------------------------ */
  const backgroundEpsRef = React.useRef<number[]>([])
  const backgroundKeyRef = React.useRef("")
  const backgroundTasksRef = React.useRef<Record<number, StudioTask>>({})

  /**
   * 把一份台账快照落到「后台运行中」状态：仍在跑的集保留，消失的集视为结束。
   * 本地正在出的集不算后台（台账里前台流式请求也是一条 running 任务）：
   * 排除后分镜卡才显示「正在出分镜」而不是「后台运行中」。挂机恢复的旧任务
   * 本地没有 running 记录，不受影响。
   * 有集结束时统一重读一次 hub-data —— 后端落盘才是分镜完成的唯一真源。
   */
  const applyBackgroundSnapshot = React.useCallback(
    async (tasks: readonly StudioTask[], projectPath: string) => {
      const localRunning = flowRef.current.storyboardStatus
      const nextEps = storyboardBackgroundEps(tasks, projectPath).filter(
        (ep) => localRunning[ep] !== "running",
      )
      const previousEps = backgroundEpsRef.current
      const finished = previousEps.filter((ep) => !nextEps.includes(ep))
      backgroundEpsRef.current = nextEps

      // 停止按钮需要 request_id：按集缓存这一轮的任务快照
      const nextTasks: Record<number, StudioTask> = {}
      for (const task of tasks) {
        const ep = storyboardTaskEpOf(task)
        if (ep === null) continue
        if (!taskBelongsToProject(task, projectPath)) continue
        nextTasks[ep] = task
      }
      backgroundTasksRef.current = nextTasks

      const nextKey = nextEps.join(",")
      if (nextKey !== backgroundKeyRef.current) {
        backgroundKeyRef.current = nextKey
        setBackgroundStoryboard(backgroundRecordOf(nextEps))
      }

      if (finished.length > 0) {
        // 任务终态优先于盘上旧分镜（C-BACKGROUND-FAIL@1）：has_storyboard 可能
        // 只是上一轮旧分镜还在盘上，failed / cancelled 的集不得被恢复成 done。
        const failedOrCancelled = new Set<number>()
        for (const ep of finished) {
          const task = latestStoryboardTaskOf(tasks, ep)
          if (!task) continue
          if (task.status === "error") {
            failedOrCancelled.add(ep)
            // issues 取任务 error 字段：非空才包数组，空不造
            const reason = typeof task.error === "string" ? task.error.trim() : ""
            dispatch({
              type: "storyboard_failed",
              ep,
              ...(reason ? { issues: [task.error] } : {}),
            })
          } else if (task.status === "cancelled") {
            failedOrCancelled.add(ep)
            // 与 runOneStoryboard 的用户停止口径一致：回到「还没出」，不标失败
            dispatch({ type: "storyboard_reset", ep })
          }
        }
        try {
          const hub = await api.getDramaHubData(projectPath)
          dispatch({ type: "episodes_restored", items: episodeRestoreItemsOf(hub.episode_matrix) })
          const restoredEps = storyboardRestoredEpsOf(hub.episode_matrix ?? []).filter(
            (ep) => !failedOrCancelled.has(ep),
          )
          const restoredShots: Record<number, string[]> = {}
          for (const raw of hub.episode_matrix ?? []) {
            if (raw && typeof raw === "object" && Array.isArray((raw as any).storyboard_shots)) {
              const epNum = Number((raw as any).ep)
              if (epNum > 0) {
                restoredShots[epNum] = (raw as any).storyboard_shots
              }
            }
          }
          if (hub.storyboard_shots && typeof hub.storyboard_shots === "object") {
            for (const [k, v] of Object.entries(hub.storyboard_shots)) {
              const epNum = Number(k)
              if (epNum > 0 && Array.isArray(v)) {
                restoredShots[epNum] = v as string[]
              }
            }
          }
          // 被判 failed / cancelled 的集连旧镜头预览一起拦下，避免 reset 后灰栏残留
          for (const key of Object.keys(restoredShots)) {
            const epNum = Number(key)
            if (failedOrCancelled.has(epNum)) delete restoredShots[epNum]
          }
          dispatch({
            type: "storyboard_restored",
            eps: restoredEps,
            shots: restoredShots,
          })
        } catch {
          // hub 读不到：保留当前展示，下一轮轮询会再试
        }
      }
    },
    [dispatch],
  )

  // 进入页面即对照一次任务台账；有后台任务时每 3 秒对照，没有时退到 10 秒
  React.useEffect(() => {
    if (!project) {
      // 没有剧目时只清空缓存；state 初始就是空对象，不需要同步 setState
      backgroundEpsRef.current = []
      backgroundTasksRef.current = {}
      backgroundKeyRef.current = ""
      return
    }
    let alive = true
    let timer: number | undefined
    let inFlight = false

    const tick = async () => {
      if (!alive || inFlight) return
      inFlight = true
      try {
        const res = await api.getTasksForProject(project)
        if (alive && res.ok) await applyBackgroundSnapshot(res.tasks, project)
      } catch {
        // 台账读不到不影响页面：保持上一份快照
      } finally {
        inFlight = false
        if (alive) {
          const delay = backgroundEpsRef.current.length > 0 ? 3000 : 10000
          timer = window.setTimeout(() => void tick(), delay)
        }
      }
    }
    void tick()
    return () => {
      alive = false
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [project, applyBackgroundSnapshot])

  /** 停一集后台分镜：只走大模型取消接口，不碰其它集、不取消整链 */
  const stopBackgroundStoryboard = React.useCallback(async (ep: number) => {
    const task = backgroundTasksRef.current[ep]
    const request = task ? taskStopRequestOf(task) : null
    if (!request) {
      setNotice(`第 ${ep} 集没有可停止的后台任务，可能已经结束`)
      return
    }
    setBackgroundStopping((current) => ({ ...current, [ep]: true }))
    try {
      // 台账 meta.project 只是目录名；优先用当前剧目的完整路径，后端按路径定位项目
      await api.cancelLLMRequest(request.requestId, project || request.project)
      setNotice(`已发出停止请求，第 ${ep} 集的分镜不会再继续生成`)
    } catch (error) {
      setNotice(describeRequestError(error))
    } finally {
      setBackgroundStopping((current) => {
        const next = { ...current }
        delete next[ep]
        return next
      })
    }
  }, [project])

  // 任务中心「查看」的落点：写剧本/拆集落分集任务，资产落资产面板，其余交分镜面板。
  // 放到下一帧执行，避免与面板自身的滚动同帧级联重渲染。
  React.useEffect(() => {
    if (!focusTarget) return
    const stage = focusTarget.stage
    const timer = window.setTimeout(() => {

      if (SCRIPT_TASK_STAGES.has(stage)) {
        document
          .getElementById("flow-episodes")
          ?.scrollIntoView({ behavior: "smooth", block: "start" })
        onFocusConsumed?.()
        return
      }
      if (ASSET_TASK_STAGES.has(stage)) {
        // 资产任务中心「查看」直接滚动到章节资产库
        document
          .getElementById("flow-episodes")
          ?.scrollIntoView({ behavior: "smooth", block: "start" })
        onFocusConsumed?.()
      }
    }, 0)
    return () => window.clearTimeout(timer)
  }, [focusTarget, onFocusConsumed])

  // 进入页面即读当前剧目的出片模型：设置、唯一一组段长规则与已出分镜的重判结果一起回来。
  // 只读、免费；读不到或字段缺失时静默保留默认档，不阻塞页面（R7.4）。
  React.useEffect(() => {
    if (!project) return
    let alive = true
    api
      .getVideoModel(project)
      .then((response) => {
        if (!alive || !response.ok) return
        setVideoModel(normalizeVideoModel(response.video_model))
        setVideoModelRule(response.segment_rule ?? null)
        dispatch({ type: "segment_notices_all", byEp: segmentNoticesByEp(response.episodes) })
      })
      .catch(() => {
        // 读不到就按默认档展示：下拉仍可用，切换时后端会再判一次
      })
    return () => {
      alive = false
    }
  }, [project, dispatch])

  // 进入页面即读画风锁：生成过一次的剧锁在哪张卡上，选中态就回到哪张卡
  React.useEffect(() => {
    if (!project) return
    let alive = true
    api
      .getDramaHubData(project)
      .then((hub) => {
        // 锁信息形状不对时按「还没有锁」处理，不阻塞选卡
        if (alive) setStyleLock(lockedStyleOf(hub.style_lock))
      })
      .catch(() => {
        if (alive) setStyleLock(null)
      })
    return () => {
      alive = false
    }
  }, [project])

  // 卸载时不取消任务：离开页面允许挂机跑完（产品要求）。
  // 这里只让晚到的流式事件失效，不 abort 请求、也不调任何取消接口——
  // 真正的停止只能由用户显式点击「停止」。
  React.useEffect(
    () => () => {
      runIdRef.current += 1
    },
    [],
  )

  // 引用稳定的卡片列表：它同时是下方「已锁回填」effect 的依赖
  const cards = React.useMemo(() => styleModel?.cards ?? [], [styleModel])

  // 已锁剧目的回填：优先用后端 03-画风锁.md 的结构化字段（锁才是画风真源），
  // 读不到锁时退回剧目 style 文案的卡号前缀（如「K01 …」）做尽力推断
  const lockedCardCode = React.useMemo(() => {
    if (cards.length === 0) return ""
    if (styleLock && cards.some((card) => card.code === styleLock.card)) {
      return styleLock.card
    }
    const fromLabel = /^(K\d{2})/.exec((drama?.style ?? "").trim())?.[1] ?? ""
    return cards.some((card) => card.code === fromLabel) ? fromLabel : ""
  }, [cards, drama?.style, styleLock])

  // 用户点过的卡优先；没点过就用剧目的锁定画风；两者都没有就留空
  const activeCode = cards.some((card) => card.code === selectedCode) ? selectedCode : lockedCardCode

  const selectedCard: StyleCard | null = React.useMemo(
    () => cards.find((card) => card.code === activeCode) ?? null,
    [activeCode, cards],
  )


  /**
   * 画风卡确认时立即落锁（03-画风锁.md）：这是画风锁唯一的落笔入口，
   * 写剧本不再落锁。成功回填 styleLock，失败如实提示（本地选中态保留，
   * 重新点一次卡即可重试落锁）。
   */
  const applyStyleLock = React.useCallback(
    (card: StyleCard) => {
      if (!project) return
      const styleBase = card.base?.trim() ?? ""
      const styleGroup = groupForCard(styleModel, card.code)
      if (!styleBase || !styleGroup) {
        setNotice("这张画风卡缺少影像基底或参数组")
        return
      }
      api
        .setStyle({ project, style_card: card.code, style_base: styleBase, style_group: styleGroup })
        .then((response) => {
          const lock = response?.style_lock
          if (lock) {
            setStyleLock({
              base: lock.base,
              card: lock.card,
              group: lock.group,
              label: lock.label,
            })
          }
          setNotice(`画风已锁定「${card.name}」`)
        })
        .catch((error: unknown) => {
          setNotice(describeRequestError(error))
        })
    },
    [project, styleModel],
  )

  /** 点画风卡：锁定态决策——点锁定卡不动（或撤销更换），点其它卡先弹窗确认 */
  const handleStyleSelect = React.useCallback(
    (code: string) => {
      const decision = styleSwitchDecision(code, activeCode, lockedCardCode)
      switch (decision.kind) {
        case "ignored":
          return
        case "revert":
          // 点锁定卡 = 回到锁定卡，撤销还没生效的更换（锁不动）
          setSelectedCode(lockedCardCode)
          return
        case "direct": {
          // 没有锁：点卡即确认，立即落锁（画风锁唯一落笔入口）
          const card = cards.find((item) => item.code === code) ?? null
          setSelectedCode(code)
          if (card) applyStyleLock(card)
          return
        }
        case "confirm":
          setPendingSwitchCode(decision.code)
          return
      }
    },
    [activeCode, cards, lockedCardCode, applyStyleLock],
  )

  /** 确认更换画风：立即用新卡覆盖画风锁，之后的每一集都按新画风走 */
  const confirmStyleSwitch = React.useCallback(() => {
    if (!pendingSwitchCode) return
    const card = cards.find((item) => item.code === pendingSwitchCode) ?? null
    setSelectedCode(pendingSwitchCode)
    setPendingSwitchCode("")
    if (card) applyStyleLock(card)
  }, [pendingSwitchCode, cards, applyStyleLock])

  const pendingSwitchCard: StyleCard | null = React.useMemo(
    () => cards.find((card) => card.code === pendingSwitchCode) ?? null,
    [cards, pendingSwitchCode],
  )

  /** 这一轮写完：把链路状态收回非运行态 */
  const finishChain = React.useCallback(() => {
    dispatch({ type: "finished" })
  }, [dispatch])

  /**
   * 写一集剧本：从发起请求到记录这一集的成败。
   *
   * 返回 true 表示这一集正常收尾（可以接着写下一集）；
   * 返回 false 表示失败或被停止——调用方必须停住，不得绕过它写后面的集。
   * 每时刻至多一个写剧本请求：这里复用 llm.run 的互斥封装。
   *
   * allowRewrite（重新生成语义，默认 false 保持首次生成不变）：
   * - 这一路本来就是「对已写好的集再写一遍」，无需跳过「已完成拒写」类
   *   前置校验（现有实现本就没有这类校验，拒写靠 UI 只给未写集出按钮）；
   * - 成功收尾 dispatch episode_regenerated（而非 episode_done）：新稿
   *   覆盖旧稿的同时，把该集旧的派生状态与分镜状态从内存里清掉，与后端
   *   作废动作对齐——分镜卡自然回到「待出分镜」档。
   * 失败路径与首写完全一致（episode_failed）：旧稿、旧派生状态、旧分镜
   * 后端本来就原样保留，前端内存不动。
   */
  /**
   * 只读复核：这一集的正稿（.studio/script-drafts/ep-NNN.md）是否已经在后端盘上。
   *
   * 数据源复用现成的 Hub 接口 episode_matrix[].has_script_draft，不新增后端接口；
   * 只查这一集、只在集号明确时执行。网络错误 / 形状不符一律返回 null（= 不知道），
   * 调用方据此保持原有失败处理——复核失败绝不抛错，也绝不谎称「已经写好」。
   */
  const scriptDraftExistsOf = React.useCallback(
    async (ep: number): Promise<boolean | null> => {
      if (!Number.isInteger(ep) || ep <= 0) return null
      const target = drama?.path ?? ""
      if (!target) return null
      try {
        const hub = await api.getDramaHubData(target)
        const matrix = Array.isArray(hub.episode_matrix) ? hub.episode_matrix : []
        const row = matrix.find((item) => item.ep === ep)
        return row ? row.has_script_draft === true : null
      } catch {
        // 复核是只读兜底：网络 / 服务端错误就跳过，让调用方按原有失败处理
        return null
      }
    },
    [drama],
  )

  /**
   * 释放某一集挂着的「进行中」标记，供每轮请求的 finally 调用。
   *
   * 为什么必须有：写剧本 / 出分镜都有 `if (!alive()) return false` 的换代早退
   * （用户点了停止，或开了新一轮），那条路径会跳过 done / failed / reset 的全部落账
   * dispatch，标记就永远停在 running——分集卡、章节画布、「停止生成」按钮都读它。
   * 放在 finally 而不是各分支里，是为了让「谁发起、谁释放」成为与请求生命周期
   * 绑定的不变量：新增退出路径也不会漏。
   * 只动还挂着 running 的集，正常落账（done / failed）的集一律不碰。
   */
  const releaseEpisodeFlag = React.useCallback(
    (kind: "script" | "storyboard", ep: number) => {
      const map = kind === "script" ? flowRef.current.scriptStatus : flowRef.current.storyboardStatus
      if (map[ep] !== "running") return
      dispatch({ type: kind === "script" ? "episode_reset" : "storyboard_reset", ep })
    },
    [dispatch],
  )

  /**
   * 真正把一集交给后端写：只负责单集请求与事件，退出时按原语义 dispatch 成败。
   *
   * 收尾的「以落盘为准」复核不在这一层做：attempt 的所有退出路径都收口在
   * writeOneEpisode（对外唯一入口）里，只读复核只在那里执行一次。
   */
  const attemptWriteEpisode = React.useCallback(
    // 具名函数表达式：409 兜底会递归重试一次，用自身名字引用，不读正在初始化的外层变量
    async function attemptWriteEpisodeImpl(
      episode: FlowEpisodePreview,
      activePlan: FlowPlanSummary,
      allowRewrite: boolean,
      onRequestStarted: () => void,
    ): Promise<boolean> {
      if (!drama) return false
      // 写剧本不拦画风：没选画风就整组不传，提示词省略画风两行；
      // 选了卡却发现缺基底/参数组才是错误（卡数据不完整）。
      const styleBase = selectedCard?.base?.trim() ?? ""
      const styleGroup = groupForCard(styleModel, selectedCard?.code ?? "")
      if (selectedCard && (!styleBase || !styleGroup)) {
        setNotice("这张画风卡缺少影像基底或参数组")
        return false
      }

      const target = drama.path
      const runId = runIdRef.current
      const alive = () => runIdRef.current === runId


      setNotice("")
      dispatch({ type: "start", step: "write_script" })
      // 从这里开始会真的发出流式请求：外层据此判断「有没有完成信号可丢」
      onRequestStarted()
      // 兜底计时起点 = 请求真正发出的这一刻：模型从一开始就一个字节不吐时，
      // 也要能从请求发出算满 90 秒后升级中断（点击停止的时间不是起点）。
lastStreamAtRef.current = Date.now()
      // 本集请求自己的 controller：兜底升级时直接 abort 它，立刻断开在途的流式连接，
      // 不用等 cancel API 往返（服务端卡死时那次往返本身也可能排不上队）。
      const scriptController = new AbortController()
      scriptAbortRef.current = scriptController
      dispatch({ type: "episode_started", ep: episode.ep })
      dispatch({
        type: "say",
        skill: FLOW_SKILLS.writer_script,
        kind: "skill",
        text: allowRewrite
          ? `开始重新生成第 ${episode.ep} 集剧本`
          : episode.title
            ? `开始写第 ${episode.ep} 集：${episode.title}`
            : `开始写第 ${episode.ep} 集剧本`,
      })

      // 后端校验没过时会发一条带逐条原因（issues）的报错：这里截下来给失败卡用
      let issues: string[] = []
      try {
        await llm.run(async (request) => {
          // llm 的取消信号仍要生效：转发到本集 controller，两路任一取消都断流
          const detach = forwardAbort(request.signal, scriptController)
          try {
            return await api.initDramaPipelineStream(
              // 组装规则集中在纯函数里：按这一集的目标时长写剧本
              // （target_duration 取分集卡的 target_seconds，后端没给就不带字段）
              scriptInitPayloadOf({
                dramaName: drama.name,
                dramaPath: target,
                styleBase,
                styleGroup,
                seam,
                episode,
                plan: activePlan,

              }),
              (event, data) => {
                if (event === "error") issues = issuesOf(data)
                const name = flowEventName(event, data)
                // 每收到一段模型输出就刷新兜底计时：thinking / text 都算「还在吐字」，
                // 只要还在吐字，温和停止就继续等这一集自然写完。
                if (name === "thinking" || name === "text") lastStreamAtRef.current = Date.now()
                // 写剧本的 SSE 与分集 job 通道走同一套归并：started / thinking / finished 都吃进来
                if (alive()) dispatch({ type: "script_event", event: name, data })
              },
              // 用本集 controller 的 signal：兜底的强制中断直接断这条流
              { ...request, signal: scriptController.signal },
            )
          } finally {
            detach()
          }
        })
      } catch (error) {
        if (!alive()) return false
        if (isLLMRequestCancelled(error) || isAbortError(error)) {
          // 用户主动停止不算失败：这一集回到「还没写」，下次接着写
          dispatch({ type: "episode_reset", ep: episode.ep })
          dispatch({ type: "cancelled" })
          return false
        }
        // 集数确认流程已下线：后端不再返回集数不符的 409，任何失败都按真失败处理
        dispatch({ type: "episode_failed", ep: episode.ep })
        dispatch({ type: "failed", message: describeRunFailure(error) })
        return false
      } finally {
        // 这一轮请求已结束：可中断的对象不存在了，清掉以免下一次重试误伤
        if (scriptAbortRef.current === scriptController) scriptAbortRef.current = null
        // 不变量：running 标记随本轮请求一起释放，不依赖下面任何一条退出路径自觉补 dispatch
        releaseEpisodeFlag("script", episode.ep)
      }
      if (!alive()) return false
      // 报错事件已经在归并里把阶段置为 failed：这一集算失败，整队在这里停住
      if (flowRef.current.phase === "failed") {
        dispatch({ type: "episode_failed", ep: episode.ep, issues })
        return false
      }
      if (flowRef.current.phase === "cancelled") {
        dispatch({ type: "episode_reset", ep: episode.ep })
        return false
      }
      // 重新生成成功：新稿覆盖旧稿，旧的派生状态与分镜状态随动作作废；
      // 首次生成走原样落账（这两类状态本来就没有该集，不受影响）
      dispatch({
        type: allowRewrite ? "episode_regenerated" : "episode_done",
        ep: episode.ep,
      })
      return true
    },
    [dispatch, drama, llm, releaseEpisodeFlag, seam, selectedCard, styleModel],
  )

  /**
   * 写一集剧本（对外唯一入口）：请求结束后一律以落盘为准复核。
   *
   * 为什么需要复核：写剧本的 SSE 结算帧（done / request_finished）可能丢失
   * （断线、空闲超时、连接被掐），但后端其实已经写好正稿。只看「有没有收到
   * 完成信号」会把这一集说成失败，用户看到红栏 + 重试，而盘上明明是好的。
   *
   * 规则（attempt 的所有退出路径统一收口到这里）：
   * - 成功 → 直接返回 true，不额外发请求；
   * - 失败 / 取消 / 超时 → 发起前先记基线（盘上是否已有这一集的正稿），
   *   结束后只读复核一次：
   *   - 本轮发起前无稿、失败后出现稿 → 盘上稿必然是本轮产物（完成事件丢失），
   *     标 done（重写语义走 episode_regenerated），失败降级为提示，返回 true；
   *   - 本轮发起前已有旧稿 → 不得降级：盘上稿可能只是上一轮旧稿，收回失败
   *     文案、标 done 会把本轮失败洗白成「已经写好了」，用户会拿旧稿当新稿
   *     继续走分镜——保持失败显示，返回 false；
   *   - 基线未知 / 不存在 / 复核本身失败 → 保守按失败处理，保持原有失败 /
   *     取消语义，返回 false。
   * 只有真的发出过请求才复核：画风缺失这类早退没有「完成信号」可丢。
   */
  const writeOneEpisode = React.useCallback(
    async (
      episode: FlowEpisodePreview,
      activePlan: FlowPlanSummary,
      allowRewrite = false,
    ): Promise<boolean> => {
      const ep = episode.ep
      const runId = runIdRef.current
      let requestStarted = false
      try {
        // 基线：本轮发起前这一集盘上是否已有正稿。null = 不知道（复核接口
        // 失败 / 形状不符），保守按失败处理——基线未知时不允许任何成功降级。
        const hasDraftBefore = await scriptDraftExistsOf(ep)
        const written = await attemptWriteEpisode(episode, activePlan, allowRewrite, () => {
          // 幂等：重复进入同一轮时流信号只置一次（finally 也只回落一次）
          if (requestStarted) return
          requestStarted = true
          // 请求真正发出的这一刻才亮流信号；早退（画风缺失）不亮
          beginStream()
        })
        if (written) return true
        if (!requestStarted) return false
        // 这一轮已经被换掉（点了停止 / 重新开始）：复核结果不再落到界面
        if (runIdRef.current !== runId) return false
        // 只读复核：正稿在盘 = 这一集可用，失败 / 取消 / 超时都不该把它说成没写成
        const persisted = await scriptDraftExistsOf(ep)
        if (runIdRef.current !== runId) return false
        // 降级门槛：仅当「本轮发起前盘上无稿（hasDraftBefore === false）、
        // 失败后出现稿（persisted === true）」时，盘上稿才可信为本轮产物
        // （完成事件丢失的兜底成立）。其余情形一律不降级：旧稿在盘
        // （hasDraftBefore === true）时盘上稿可能只是上一轮旧稿，收回失败
        // 文案、标 done 会把本轮失败洗白成「已经写好了」；基线未知（null）
        // 保守按失败处理——宁显示失败，不谎报成功。
        if (persisted !== true || hasDraftBefore !== false) return false
        // 顺序要求：先置提示、后 dispatch，最终展示的提示一定是「已经写好了」，
        // 不会被 attempt 刚发出去的失败 / 取消文案盖掉。
        setNotice(SCRIPT_PERSISTED_NOTICE)
        dispatch({ type: allowRewrite ? "episode_regenerated" : "episode_done", ep })
        // 把「请求失败」的状态条与错误文案收回、追加一句提示（失败降级为提示）；
        // 整链 phase 也一并回到可继续的运行态，调用方随后照常收尾。
        dispatch({ type: "draft_persisted", text: SCRIPT_PERSISTED_NOTICE })
        return true
      } finally {
        // 无论成功、失败、超时还是提前返回，流信号都在这里立刻回落（反抖动 M1）
        if (requestStarted) endStream()
        // 本集已收尾：兜底检查器与计时起点一并清掉，绝不留到下一集误触发
        clearGentleStopWatch()
        lastStreamAtRef.current = 0
      }
    },
    [attemptWriteEpisode, beginStream, clearGentleStopWatch, dispatch, endStream, scriptDraftExistsOf],
  )

  /**
   * 写剧本：按集号升序把这一轮要写的集一集一集写完。
   * - 默认只写还没写成的集；
   * - allowRewriteAll 时从第 1 集起重写全部已写成的集（保留分集，只换剧本）；
   * - 一集正常收尾 → 自动发起下一集；
   * - 任何一集失败 → 整队停住（已经写成的保留，失败的那集标红等重试）；
   * - 点「停止连写」只置停止标志：当前集写完就停，不中断正在写的请求。
   */
  const runBatch = React.useCallback(async (allowRewriteAll = false) => {
    const activePlan = flowRef.current.plan ?? planInfo.summary
    if (!activePlan || activePlan.episodes.length === 0) return
    // 防重入：本队列在跑就不重开（setBatchActive 是异步的，
    // 同帧双击读不到渲染值，必须用 ref 镜像挡）
    if (batchActiveRef.current) {
      return
    }

    batchStopRef.current = false
    batchActiveRef.current = true
    setBatchActive(true)
    try {
      if (allowRewriteAll) {
        for (const episode of activePlan.episodes) {
          if (batchStopRef.current) {
            dispatch({ type: "cancelled" })
            return
          }
          // 重写全部：每一集都按「重写」收尾，旧派生状态与分镜随动作作废
          const written = await writeOneEpisode(episode, activePlan, true)
          if (!written) return
        }
      } else {
        for (;;) {
          if (batchStopRef.current) {
            dispatch({ type: "cancelled" })
            return
          }
          const ep = nextPendingEp(activePlan.episodes, flowRef.current.scriptStatus)
          if (ep === null) break
          const episode = activePlan.episodes.find((item) => item.ep === ep)
          if (!episode) break
          // 失败 / 被停止都会返回 false：整队停住，不再问下一集。
          // 失败集的重试按「重写」收尾（allowRewrite）：后端对写成功的集
          // 无条件作废旧派生状态与旧分镜，前端内存必须同步对齐——
          // 从没写成的集两个收尾动作等价，无副作用。
          const isRetry = flowRef.current.scriptStatus[ep] === "failed"
          const written = await writeOneEpisode(episode, activePlan, isRetry)
          if (!written) return
        }
      }
      finishChain()
    } finally {
      clearGentleStopWatch()
      batchStopRef.current = false
      batchActiveRef.current = false
      setBatchActive(false)
    }
  }, [clearGentleStopWatch, dispatch, finishChain, planInfo.summary, writeOneEpisode])

  /**
   * 出一集分镜：把已写成的剧本交给分镜模型，逐镜拆出来。
   *
   * 返回 true 表示这一集正常收尾（可以接着出下一集）；
   * 返回 false 表示失败或被停止——调用方必须停住，不得绕过它出后面的集。
   * 前置校验：这一集的剧本必须已经写成；同一时刻至多一个大模型请求（llm.run 互斥）。
   */
  const runOneStoryboard = React.useCallback(
    async (episode: FlowEpisodePreview): Promise<boolean> => {
      if (!drama) return false
      // 剧本还没写成的集不能出分镜：连出队列已经过滤，这里兜底防手动误触。
      // 判据双源：本会话跑过的集在 scriptStatus；刷新页面后脚本状态清空，改看服务端
      // 剧本快照（scripts/ep-NNN.md 落盘即算成稿）——否则刷新后点「重新分镜」会静默无反应。
      const scriptReady =
        flowRef.current.scriptStatus[episode.ep] === "done" ||
        reviewEpisodesRef.current.some((row) => row.ep === episode.ep && row.text.trim().length > 0)
      if (!scriptReady) {
        setNotice(`第 ${episode.ep} 集还没有成稿剧本，先写剧本再出分镜`)
        return false
      }
      // 资产锁定门禁已停用：写完剧本即可继续出分镜
      // 后台正在出的集不再本地重出：新端点没有同集冲突门，重发就是重复扣费；
      // 等后台跑完由台账恢复收尾（队列选取已跳过后台集，这里兜手动路径）
      if (backgroundEpsRef.current.includes(episode.ep)) {
        setNotice(`第 ${episode.ep} 集正在后台出分镜，等它跑完就不用重复出`)
        return false
      }
      if (llm.active) {
        setNotice("已有任务正在运行，等它完成（或停止）后再发起新任务")
        return false
      }

      const target = drama.path
      const runId = runIdRef.current
      const alive = () => runIdRef.current === runId
      // 被未登记门拦过的那一集：这次再发起就是用户的显式确认，标记随请求消耗（无论成败）
      const acknowledgeUnregistered = ackUnregisteredRef.current[episode.ep] === true
      delete ackUnregisteredRef.current[episode.ep]
      // 分场确认过的指纹：同样只消耗一次——剧本改了（指纹变了）后端会再拦一次
      const scenePlanHash = sceneHashRef.current[episode.ep]
      delete sceneHashRef.current[episode.ep]

      dispatch({ type: "start", step: "storyboard" })
      dispatch({ type: "storyboard_started", ep: episode.ep })
      setSelectedChapter(episode.ep)
      dispatch({
        type: "say",
        skill: FLOW_SKILLS.storyboard,
        kind: "skill",
        text: episode.title
          ? `开始出第 ${episode.ep} 集分镜：${episode.title}`
          : `开始出第 ${episode.ep} 集分镜`,
      })

      // 后端校验没过时会发一条带逐条原因（issues）的报错：这里截下来给失败卡用。
      // 提醒（warnings）是另一个通道：成功与失败都可能带，随收尾动作一起落账，
      // 与真错误严格分开——红色消息里绝不拼提醒。
      let issues: string[] = []
      let warnings: string[] = []
      // 资产清单三计数随失败报文一起带回；形状不对当没给（不补造，也不显示）
      let assetStats: StoryboardAssetStats | null = null
      // 提示词三态随 done 事件一起带回（C-STORYBOARD-RESULT@1）：形状不对就当没给
      let promptsStatus: PromptStatus | undefined
      // 分场门（P0-1）：后端没放行时带回这一集的分场清单，交给确认弹窗。
      // 用数组承接而不是单个变量：回调里的赋值不计入控制流收窄，单个变量会被收成 null。
      const sceneGates: SceneGateReport[] = []
      try {
        await llm.run(async (request) =>
          // 剧本内容由后端从剧本里读：这里只传集号与项目
          api.generateStoryboardStream(episode.ep, "", target, (event, data) => {
            if (event === "error") {
              issues = issuesOf(data)
              warnings = warningsOf(data)
              assetStats = assetStatsOf(data)
              // 未登记门（C-ASSET-GATE@1）：清单进失败卡，并记下这一集的确认标记，
              // 用户下次再点同一集直接带确认放行
              if (data.stage === "asset_coverage") {
                ackUnregisteredRef.current[episode.ep] = true
                issues = unregisteredIssuesOf(data)
              }
              // 分场门（P0-1）：这不是失败，是「先看一眼再拆」——取值交给弹窗
              if (data.stage === "scene_confirm") {
                const gate = sceneGateReportOf(data)
                if (gate) sceneGates.push(gate)
              }
            }
            if (event === "done") {
              warnings = warningsOf(data)
              promptsStatus = promptsStatusOfResult(data.result)
            }
            if (alive()) {
              dispatch({
                type: "storyboard_event",
                ep: episode.ep,
                event: flowEventName(event, data),
                data,
              })
            }
          }, request, { acknowledgeUnregistered, scenePlanHash }),
        )
      } catch (error) {
        if (isLLMRequestCancelled(error) || isAbortError(error) || !alive()) {
          // 用户主动停止不算失败：这一集回到「还没出」，下次接着出
          dispatch({ type: "storyboard_reset", ep: episode.ep })
          dispatch({ type: "finished" })
          return false
        }
        dispatch({
          type: "say",
          skill: FLOW_SKILLS.storyboard,
          kind: "error",
          text: describeRunFailure(error),
        })
        dispatch({ type: "storyboard_failed", ep: episode.ep })
        dispatch({ type: "finished" })
        return false
      } finally {
        // 与写剧本同一不变量：进行中标记随本轮请求一起释放
        releaseEpisodeFlag("storyboard", episode.ep)
      }
      if (!alive()) return false
      // 分场门拦下：这一集回到「还没出」，把清单交给确认弹窗；不算失败、不写失败卡。
      // 确认后前端带着「用户看到的这一版」指纹重发一次（后端会再核一遍）。
      const sceneGate = sceneGates[0] ?? null
      if (sceneGate) {
        dispatch({ type: "storyboard_reset", ep: episode.ep })
        dispatch({ type: "finished" })
        setSceneConfirm({
          ep: episode.ep,
          report: sceneGate,
        })
        // 无 FAIL 的分场已由后端自动确认（2026-11-21 起不再要求人手点一下），
        // 走到这里的只有结构性 FAIL：提示直接说「改剧本」，不再说「确认一下」。
        const failCount = sceneGate.diagnostics.filter((d) => d.level === "FAIL").length
        setNotice(
          failCount > 0
            ? `第 ${episode.ep} 集分场有 ${failCount} 处结构问题，先改剧本再拆镜头`
            : `第 ${episode.ep} 集的分场需要先处理，看看弹窗里的提示`,
        )
        return false
      }
      // 校验没过（422）在分镜通道里是一条带逐条原因的报错事件，不抛错：
      // 整链状态收回确认态，成败都显示在分镜卡上
      if (issues.length > 0) {
        dispatch({
          type: "storyboard_failed",
          ep: episode.ep,
          issues,
          warnings,
          assetStats: assetStats ?? undefined,
        })
      } else {
        dispatch({ type: "storyboard_done", ep: episode.ep, warnings, promptsStatus })
      }
      dispatch({ type: "finished" })
      return issues.length === 0
    },
    [dispatch, drama, llm, releaseEpisodeFlag],
  )
  /**
   * 切换出片模型：先乐观更新下拉，再让后端落盘并免费重判。
   *
   * - 成功：整份替换每集的段长条目；已有分镜文件、派生状态、提示词**文件**一律不动，
   *   也不重新出分镜（后端只读现有 model/ep-NNN.json）。但提示词**状态**要按新模型
   *   重判一次：锁里记过更早的模型就变「需重编译」，切档前的老产物（锁里没有模型
   *   字段）维持原状。
   * - 失败：下拉回滚到原值，灰栏与段长条目保持原样，用既有错误提示通道说明原因。
   */
  const handleVideoModelChange = React.useCallback(
    async (next: VideoModel) => {
      if (!project) return
      if (next === videoModel) return
      // 出分镜 / 后台挂机任务进行中不切换：控件已置灰，这里再用镜像挡一次竞态。
      // 后台正在出的集按旧模型继续跑，中途换模型会让同一批分镜口径不一致。
      if (
        flowRef.current.phase === "running" ||
        backgroundEpsRef.current.length > 0
      ) {
        setNotice("有分镜任务正在运行，等它结束后再切换出片模型")
        return
      }
      if (videoModelSavingRef.current || llm.active || Object.values(promptBusyRef.current).some(Boolean)) return
      const scope = promptScopeRef.current
      videoModelSavingRef.current = true
      setVideoModelSaving(true)
      const previous = videoModel
      setVideoModel(next)
      try {
        const response = await api.setVideoModel(next, project)
        if (promptScopeRef.current !== scope) return
        if (!response.ok) {
          throw new Error("切换出片模型没成功，请稍后再试")
        }
        setVideoModel(normalizeVideoModel(response.video_model))
        setVideoModelRule(response.segment_rule ?? null)
        dispatch({ type: "segment_notices_all", byEp: segmentNoticesByEp(response.episodes) })
        // 当前校验依赖出片模型；使旧的在途预检失效，再复用已有只读预取。
        for (const key of Object.keys(flowRef.current.storyboardStatus)) {
          const ep = Number(key)
          promptRevisionRef.current[ep] = (promptRevisionRef.current[ep] ?? 0) + 1
        }
        setPromptPreflight({})
        setPromptNotices({})
        setPendingCompletionEp(null)
        setPromptPreflightEpoch((current) => current + 1)
        // 灰栏里旧模型留下的段长条目逐集替换；自动补齐 / 判断位等其它说明原样保留
        for (const [key, warnings] of Object.entries(flowRef.current.storyboardWarnings ?? {})) {
          const ep = Number(key)
          if (!Number.isInteger(ep) || ep <= 0) continue
          dispatch({ type: "storyboard_warnings", ep, warnings: stripSegmentNotices(warnings) })
        }
        // 每集提示词状态不在这里单独重读：`promptPreflightEpoch` 刚被 +1，
        // 下面的免费预检 effect 会按 `_prompts_status_of`（唯一判据）回写状态与说明。
      } catch (error) {
        if (promptScopeRef.current === scope) {
          setVideoModel(previous)
          setNotice(describeRequestError(error))
        }
      } finally {
        if (promptScopeRef.current === scope) {
          videoModelSavingRef.current = false
          setVideoModelSaving(false)
        }
      }
    },
    [project, videoModel, dispatch, llm.active],
  )

  /** 分镜面板用的稳定回调（面板已 memo 化，内联箭头会让 memo 失效） */
  const handleVideoModelChangeForPanel = React.useCallback(
    (value: VideoModel) => {
      void handleVideoModelChange(normalizeVideoModel(value))
    },
    [handleVideoModelChange],
  )
  /**
   * 自动 ensure：分镜 tab 打开或模型/剧本变化后，严格预检通过且产物缺失/过期时
   * 免费编译一次。缺项/模型未重建时后端只返回 skipped，不产生模型费用。
   */
  const runEnsurePrompts = React.useCallback(async (ep: number) => {
    if (!project || promptScopeRef.current.project !== project) return
    if (promptBusyRef.current[ep] === true) return
    if (batchActiveRef.current || videoModelSavingRef.current
      || backgroundEpsRef.current.length > 0) return
    const scope = promptScopeRef.current
    const revision = (promptRevisionRef.current[ep] ?? 0) + 1
    promptRevisionRef.current[ep] = revision
    const alive = () => promptScopeRef.current === scope && promptRevisionRef.current[ep] === revision
    promptBusyRef.current = { ...promptBusyRef.current, [ep]: true }
    setPromptBusy((current) => ({ ...current, [ep]: true }))
    try {
      const result = await api.ensurePrompts(ep, project)
      if (!alive()) return
      if (result.preflight) applyPromptPreflight(ep, result.preflight)
      if (result.compiled) {
        setPromptPreflightEpoch((value) => value + 1)
        // 自动编译成功：上一轮“待补全/未编译”的说明已失效，不能继续挂在卡面。
        delete completionNoticesRef.current[ep]
        setPromptNotices((current) => {
          const next = { ...current }
          delete next[ep]
          return next
        })
      }
      if (!result.ok) {
        setPromptNotices((current) => ({
          ...current,
          [ep]: [result.error || `第 ${ep} 集提示词自动编译失败`, ...(result.issues ?? [])],
        }))
      }
      // 成功/无需编译不铺卡面：状态徽标会从“正在编译”切到真实产物状态。
    } catch (error) {
      if (!alive()) return
      setPromptNotices((current) => ({
        ...current, [ep]: [`自动编译失败：${describeRequestError(error)}`],
      }))
    } finally {
      if (promptScopeRef.current === scope) {
        promptBusyRef.current = { ...promptBusyRef.current, [ep]: false }
        setPromptBusy((current) => {
          const next = { ...current }
          delete next[ep]
          return next
        })
      }
    }
  }, [project, applyPromptPreflight])

  const runCompleteStoryboard = React.useCallback(async (ep: number) => {
    if (!project || promptScopeRef.current.project !== project
      || Object.values(promptBusyRef.current).some(Boolean) || videoModelSavingRef.current
      || !canCompleteStoryboard(promptPreflight[ep])) return
    const scope = promptScopeRef.current
    const alive = () => promptScopeRef.current === scope
    promptRevisionRef.current[ep] = (promptRevisionRef.current[ep] ?? 0) + 1
    promptBusyRef.current = { ...promptBusyRef.current, [ep]: true }
    setPromptBusy((current) => ({ ...current, [ep]: true }))
    setCompletionEp(ep)
    setPendingCompletionEp(null)
    let notices: string[] = []
    try {
      let result: StoryboardCompletionResponse
      try {
        result = await llm.run((request) => api.completeStoryboard(ep, project, request))
      } catch (error) {
        // 422 不等于没有落盘：保留 saved / missing_fields 与服务端原话。
        const partial = error instanceof ApiError && error.status === 422
          ? storyboardCompletionOf(error.body) : null
        if (!partial) throw error
        result = partial
      }
      if (!alive()) return
      notices = storyboardCompletionNotices(result)
      dispatch({ type: "prompt_status", ep, status: result.prompts_status })
    } catch (error) {
      if (!alive()) return
      notices = [isLLMRequestCancelled(error)
        ? "已停止等待补全；已保存内容与已产生费用不会回滚。"
        : describeRequestError(error)]
    } finally {
      if (alive()) {
        completionNoticesRef.current[ep] = notices
        setPromptNotices((current) => ({ ...current, [ep]: notices }))
        // 完整、部分保存或取消都重读真源；资产/时长阻断不伪装成 ready。
        try {
          const preflight = await api.preflightPrompts(ep, project)
          if (alive()) {
            applyPromptPreflight(ep, preflight)
            setPromptNotices((current) => ({
              ...current, [ep]: [...notices, ...promptPreflightNotices(preflight)],
            }))
          }
        } catch (error) {
          if (alive()) setPromptNotices((current) => ({
            ...current, [ep]: [...notices, `重新校验失败：${describeRequestError(error)}`],
          }))
        } finally {
          if (alive()) {
            promptBusyRef.current = { ...promptBusyRef.current, [ep]: false }
            setPromptBusy((current) => ({ ...current, [ep]: false }))
            setCompletionEp((current) => current === ep ? null : current)
          }
        }
      }
    }
  }, [project, llm, dispatch, applyPromptPreflight, promptPreflight])

  /**
   * 分场确认（P0-1）：用户点了「确认分场」之后，带着这一版指纹重发被拦的那一集。
   * 指纹只进本集一次，剧本改了（指纹变了）后端会再拦一次，不会悄悄放行。
   */
  const confirmSceneGate = React.useCallback(() => {
    const pending = sceneConfirm
    if (!pending) return
    sceneHashRef.current[pending.ep] = pending.report.scene_plan_hash
    setSceneConfirm(null)
    const activePlan = flowRef.current.plan ?? planInfo.summary
    const episode = activePlan?.episodes.find((item) => item.ep === pending.ep)
    if (episode) void runOneStoryboard(episode)
  }, [sceneConfirm, planInfo.summary, runOneStoryboard])




  /**
   * 分集链路（「开始」/「重新分集」）：只读原著与拆分集，拆完即收尾。
   * 写剧本不在这条链里——分集完成后由任务卡的「写这一集 / 写剧本」单独发起。
   */
  const runChain = React.useCallback(
    async (mode: "start" | "replan",
           options?: { episodeCount?: number; confirmCapacityOverride?: boolean }) => {

      // 入口防御：已有链在跑（读原著 / 拆分集 / 写剧本中）都不得并发再起一轮。
      // 按钮层已经挡住，但菜单 / 确认弹窗等路径可能绕过——这里也必须给出可见提示，
      // 绝不静默 return（静默就是用户看到的「点了没反应、也没报错」）。
      if (flowRef.current.phase === "running") {
        setNotice(splitBusyNoticeOf(flowRef.current.step))
        return
      }
      if (!drama) return

      const target = drama.path
      const runId = (runIdRef.current += 1)
      const alive = () => runIdRef.current === runId

      setNotice("")
      setBaselineVisible(false)
      // 新一轮整链开始：上一轮可能残留的温和停止兜底与停止标志一并清掉。
      // 不清的话，旧检查器几秒后命中会 abort 掉新链正在写的这一集（跨链误伤）。
      clearGentleStopWatch()
      batchStopRef.current = false
      lastStreamAtRef.current = 0
      dispatch({ type: "replan" })
      resetAssetCache()
      setImportOpen(false)

      const controller = new AbortController()
      abortRef.current = controller

      try {
        // ① 读原著（本地解析，无流式接口）
        if (mode === "start") {
          dispatch({ type: "start", step: "read_source" })
          dispatch({ type: "say", skill: FLOW_SKILLS.planner_read, kind: "skill", text: "开始读原著" })

          const parsed = await api.parseChapters("", target)
          if (!alive()) return
          if (!parsed.ok || (parsed.chapters_count ?? 0) <= 0) {
            setSource({ status: "empty", chapters: 0, chars: 0, message: "" })
            dispatch({ type: "failed", message: "还没导入原文，先导入再开始" })
            return
          }
          const chapters = parsed.chapters_count ?? 0
          const chars = parsed.total_chars ?? 0
          setSource({ status: "ready", chapters, chars, message: "" })
          dispatch({
            type: "say",
            skill: FLOW_SKILLS.planner_read,
            text: `原著共 ${chapters} 章、${formatChars(chars)}，已经按章节排好`,
          })
        }

        // ② 拆分集：已有可用计划且没有新章节时直接跳过
        dispatch({ type: "start", step: "plan_episodes" })
        // 计划读不到时按「还没有计划」处理：宁可全量拆一次，也不把网络抖动当成失败
        const planResponse = await api.getEpisodePlan(target).catch(() => null)
        if (!alive()) return

        const existingPlan =
          planResponse?.ok && planResponse.exists ? planResponse.plan ?? null : null
        const existingSummary = existingPlan ? planSummaryOf(existingPlan) : null
        const pending = existingPlan?.append_pending_chapters ?? 0
        setPlanInfo({ pending, summary: existingSummary, stale: existingPlan?.status === "stale" })


        const planUsable = existingPlan !== null && existingPlan.status !== "stale"
        const skipPlanning = mode === "start" && planUsable && pending === 0

        if (skipPlanning) {
          dispatch({
            type: "say",
            skill: FLOW_SKILLS.planner_split,
            text: "原著没有新章节，这次不重拆，直接继续；要重新拆请点「重新拆集」",
          })
          // 旧集继续用：把进入页面读到的分集重新显示出来
          setBaselineVisible(true)
        } else {
          // 追加剧目只规划新章节；其余情况全量拆
          const scope = mode === "replan" ? "all" : planUsable && pending > 0 ? "unplanned" : "all"
          // 集数选择门：默认智能推荐（不带集数字段）；自定义集数先过容量冲突审计，
          // 409 时重开确认弹窗展示审计，用户二次确认后才带 override 重发。
          let created: Awaited<ReturnType<typeof api.createEpisodePlanJob>>
          try {
            created = await api.createEpisodePlanJob({
              dramaPath: target,
              scope,
              text: "",
              // 产品统一忠实转写：分集规划固定以 faithful 发送，不再提供改编模式切换
              ...planModePayload("faithful"),
              ...(options?.episodeCount ? { episode_count: options.episodeCount } : {}),
              ...(options?.confirmCapacityOverride ? { confirm_capacity_override: true } : {}),
            })
          } catch (error) {
            const conflict = capacityConflictOf(error)
            if (conflict && alive()) {
              // 容量冲突只是二次确认：审计留在弹窗里，页面退回可操作状态。
              // 绝不落成 failed——那会让用户看到「弹窗没关、只多了红字、整页变失败态」。
              setCapacityConflict({ audit: conflict, mode })
              if (mode === "replan") {
                setReplanBusyNotice("")
                setReplanOpen(true)
              } else {
                setSplitGateBusyNotice("")
                setSplitGateOpen(true)
              }
              // 回到 idle（未开始）而不是 failed：本链什么都没跑成，
              // 按钮保持可用、二次确认才能真的再次发起。旧计划仍按 planInfo 展示。
              dispatch({ type: "replan" })
              setBaselineVisible(true)
              dispatch({
                type: "say",
                skill: FLOW_SKILLS.planner_split,
                kind: "progress",
                text: capacityConflictNoticeOf(conflict),
              })
              return
            }
            throw error
          }
          if (!alive()) return
          // 冲突确认通过（或本次无冲突）：审计展示随之收掉
          setCapacityConflict(null)

          const jobId = created.job?.job_id ?? ""
          // 弹窗只在「任务真的建起来」之后才关：创建前就关会让遮罩经历一次
          // false→true 抖动，409 二次确认时遮罩会残留成一层点不动的模糊层。
          if (mode === "replan") setReplanOpen(false)
          else setSplitGateOpen(false)
          setCapacityConflict(null)
          if (!created.ok || !jobId) {
            dispatch({ type: "failed", message: created.error || "没能开始拆分集，请再试一次" })
            return
          }

          planJobRef.current = jobId
          // 拆集也是一条真实的流：输出区的 live 由它驱动，连接一结束立刻回落
          beginStream()
          try {
            await api.streamEpisodePlanJob(
              jobId,
              target,
              0,
              (event, data) => {
                // 事件名可能写在 SSE 的 event 行，也可能只在 data.event 里，统一取一次
                if (alive()) dispatch({ type: "plan_event", event: flowEventName(event, data), data })
              },
              controller.signal,
            )
          } finally {
            endStream()
          }
          if (!alive()) return
          planJobRef.current = ""

          if (flowRef.current.phase === "failed" || flowRef.current.phase === "cancelled") return
          // plan_saved 已把新计划落进 flow：后面的恢复、写剧本与自动连写都以它为准
          const replannedPlan = flowRef.current.plan
          if (!replannedPlan) {
            dispatch({ type: "failed", message: "拆分集没有给出结果，请再试一次" })
            return
          }

          // 拆集成功落定：新计划已生效，页顶的「分集失效」提示与待补章节数随之清掉
          setPlanInfo({ pending: 0, summary: replannedPlan, stale: false })
          const freshPlan = await api.getEpisodePlan(target).catch(() => null)
          if (!alive()) return

          // 「重新分集」：拆集成功落定就收尾，不再自动连写任何一集——
          // 写剧本是独立动作，由任务卡的「写这一集 / 写剧本」单独发起。
          // 集数偏差只写进运行日志：不弹框、不阻断（人工核对时看得到，流程照走）。
          if (mode === "replan") {
            const countNote = replanCountNoticeOf(
              episodeCountCheckOf(freshPlan?.episode_count_check),
            )
            if (countNote) {
              dispatch({
                type: "say",
                skill: FLOW_SKILLS.planner_split,
                kind: "progress",
                text: countNote,
              })
            }
            dispatch({
              type: "say",
              skill: FLOW_SKILLS.planner_split,
              text: splitFinishedMessageOf(replannedPlan.episodes.length),
            })
            dispatch({ type: "finished" })
            return
          }
        }

        // ③ 每集状态恢复：后端已经写成 / 留了失败稿的集，这里补进来，写过的不再重复写
        try {
          const hub = await api.getDramaHubData(target)
          if (alive()) {
            dispatch({
              type: "episodes_restored",
              items: episodeRestoreItemsOf(hub.episode_matrix),
            })
          }
        } catch {
          // 恢复不了就当一集都没写过：不影响主流程
        }
        if (!alive()) return

        // ④ 分集收尾：拆完就停在这里，绝不自动写任何一集。
        // 写剧本是独立动作（任务卡的「写这一集」/「写剧本」），由用户自己发起。
        const completedPlan = flowRef.current.plan ?? existingSummary
        if (!completedPlan) {
          dispatch({ type: "failed", message: "拆分集没有给出结果，请再试一次" })
          return
        }
        dispatch({
          type: "say",
          skill: FLOW_SKILLS.planner_split,
          text: splitFinishedMessageOf(completedPlan.episodes.length),
        })
        dispatch({ type: "finished" })
      } catch (error) {
        if (!alive()) return
        if (isLLMRequestCancelled(error) || isAbortError(error)) {
          dispatch({ type: "cancelled" })
          return
        }
        if (mode === "replan") setReplanOpen(false)
        else setSplitGateOpen(false)
        setCapacityConflict(null)
        dispatch({ type: "failed", message: describeRunFailure(error) })
      } finally {
        if (alive()) {
          abortRef.current = null
          planJobRef.current = ""
        }
      }
    },
    [dispatch, drama, resetAssetCache,
     beginStream, clearGentleStopWatch, endStream],
  )

  /** 打开分集确认弹窗（只服务「开始」）：确认后才发起分集链路 */
  const openSplitGate = React.useCallback(() => {
    setSplitGateBusyNotice("")
    // 同一时刻只允许一个确认弹窗：两个都开会让遮罩叠成两层，关掉一个还剩一层。
    setReplanOpen(false)
    setCapacityConflict(null)
    setSplitGateOpen(true)
  }, [])

  /** 确认分集：关门后发起分集链路；自定义集数先过容量冲突审计，确认后才带 override */
  const confirmSplitGate = React.useCallback(() => {
    // 确认这一刻别的链可能仍在跑：弹窗保持打开并在框内说明原因，
    // 绝不静默丢掉这次确认，也不关门让人以为已经发起；runChain 入口有同一道防御。
    if (flowRef.current.phase === "running") {
      setSplitGateBusyNotice(splitBusyNoticeOf(flowRef.current.step))
      setNotice(splitBusyNoticeOf(flowRef.current.step))
      return
    }
    setSplitGateBusyNotice("")
    // 不在这里关弹窗：关闭挪到「任务真的建起来」之后。
    // 先关再因 409 重开会造成遮罩 false→true 抖动，残留一层点不动的模糊层。
    void runChain("start", splitCountOptionsOf(
      splitCountMode, splitCustomCount,
      capacityConflict?.mode === "start" ? capacityConflict.audit : null))
  }, [runChain, splitCountMode, splitCustomCount, capacityConflict])

  /** 打开「重新分集」确认弹窗：作废清单 + 与首次拆分共用的集数选择门 */
  const openReplan = React.useCallback(() => {
    setReplanBusyNotice("")
    // 与「开始」互斥：避免两个确认弹窗同时 open 造成双层遮罩。
    setSplitGateOpen(false)
    setCapacityConflict(null)
    setReplanOpen(true)
  }, [])

  /**
   * 确认「重新分集」：关弹窗 → 发起分集链路。
   * 作废下游 → 重新分集 → 停在分集结果；写剧本要另外点，不再自动连写。
   */
  const confirmReplan = React.useCallback(() => {
    // 与「开始」同一条防御：运行中再确认必须说明当前正在拆分集，不能静默丢弃这次点击
    if (flowRef.current.phase === "running") {
      setReplanBusyNotice(splitBusyNoticeOf(flowRef.current.step))
      setNotice(splitBusyNoticeOf(flowRef.current.step))
      return
    }
    const request = replanRequest()
    setReplanBusyNotice("")
    // 同上：确认不立刻关门，交给 runChain 在任务创建成功（或失败收场）时关闭。
    void runChain(request.chainMode, splitCountOptionsOf(
      splitCountMode, splitCustomCount,
      capacityConflict?.mode === "replan" ? capacityConflict.audit : null))
  }, [runChain, splitCountMode, splitCustomCount, capacityConflict])

  /**
   * 停止生成：章节画布、底部总闸、任务中心共用的硬停止。
   *
   * 这里只负责两件事——掐断在途请求、收回运行开关。进行中标记（scriptStatus /
   * storyboardStatus 的 running）不在这里逐类补 reset，由两条不变量保证：
   * - 链级 cancelled 在 reducer 里统一收回所有 running（releaseRunningEpisodes）；
   * - 每个请求在自己的 finally 里释放本集标记，换代早退也逃不掉。
   * 同理不再追加 finished：那会把 phase 从 cancelled 改回确认态，
   * 「已停止」立刻被「请确认」覆盖，停止反馈等于没发生。
   */
  const stopSingleChapter = React.useCallback(async () => {
    // 硬停止：流计数直接归零，不只退一层。嵌套流（连写里套拆集）时 endStream 只减 1，
    // writerRunActive 会留在 true，改编剧本的画布就继续按「生成中」渲染。
    streamDepthRef.current = 0
    setStreaming(false)
    scriptAbortRef.current?.abort()
    abortRef.current?.abort()
    batchStopRef.current = true
    if (gentleStopTimerRef.current !== null) {
      window.clearInterval(gentleStopTimerRef.current)
      gentleStopTimerRef.current = null
    }
    runIdRef.current += 1
    dispatch({ type: "cancelled" })
    setNotice("已停止生成")
    try {
      await llm.cancel()
    } catch {
      // ignore
    }
  }, [dispatch, llm])

  const handleImported = React.useCallback(
    (summary: ImportSummary) => {
      if (summary.imported > 0) {
        setNotice(summary.message)
        // 全部成功才自动收起；有失败时留在页面上，让用户看清是哪个文件
        if (summary.ok) setImportOpen(false)
        void refresh(project)
        // 导入新章节后「新加了 N 章 / 分集对不上」的提示口径要跟着刷新
        void refreshPlan(project)
      }
    },
    [project, refresh, refreshPlan],
  )

  const handleDirectUploadNovel = React.useCallback(
    async (file: File) => {
      if (!project) return
      setDirectUploading(true)
      try {
        const res = await api.uploadNovel(file, project, "replace")
        if (res.ok) {
          toast.success(res.message || "小说上传成功")
          const parsed = await api.parseChapters("", project)
          if (parsed.ok && parsed.chapters) {
            setParsedChapters(parsed.chapters)
            setSelectedChapter(parsed.recommended_chapter ?? parsed.chapters[0]?.num ?? 1)
            setSource({
              status: "ready",
              chapters: parsed.chapters_count ?? parsed.chapters.length,
              chars: parsed.total_chars ?? 0,
              message: "",
            })
          }
          await refreshPlan(project)
        } else {
          toast.error(res.error || "小说上传失败")
        }
      } catch (err) {
        toast.error(describeRequestError(err))
      } finally {
        setDirectUploading(false)
      }
    },
    [project, refreshPlan],
  )

  const handleStartChapterScript = React.useCallback(
    async (chapter: ChapterItem, rewrite = false, preferredEp?: number) => {
      if (!drama) return
      setSelectedChapter(chapter.num)

      let activePlan = flow.plan ?? planInfo.summary
      if (!activePlan) {
        const freshPlan = await api.getEpisodePlan(drama.path).catch(() => null)
        if (freshPlan?.plan) {
          activePlan = planSummaryOf(freshPlan.plan)
        }
      }

      if (!activePlan) {
        await api.parseChapters("", drama.path).catch(() => null)
        const freshPlan = await api.getEpisodePlan(drama.path).catch(() => null)
        if (freshPlan?.plan) {
          activePlan = planSummaryOf(freshPlan.plan)
        }
      }

      if (!activePlan) {
        toast.error("未能初始化分集计划，请确认原著已导入")
        return
      }

      const blockedReason = writeEntryBlockedReasonOf({
        hasPlan: activePlan !== null,
        stale: planInfo.stale,
      })
      if (blockedReason) {
        setNotice(blockedReason)
        toast.error(blockedReason)
        return
      }

      // 章是来源边界，不是集边界：只按 source_spans 解析，绝不拿 chapter.num 冒充集号。
      const matched = episodesForChapter(activePlan, chapter.num)
      if (matched.length === 0) {
        const message = "本章未进入当前分集计划，请先在分集规划中把本章纳入某一集"
        setNotice(message)
        toast.error(message)
        return
      }

      const scoped = preferredEp
        ? matched.filter((episode) => episode.ep === preferredEp)
        : matched
      const targets = scoped.length > 0 ? scoped : matched
      const status = flowRef.current.scriptStatus
      let queue = rewrite ? targets : targets.filter((episode) => status[episode.ep] !== "done")
      if (queue.length === 0) {
        if (rewrite) {
          queue = targets
        } else {
          toast.success("本章剧本已全部生成")
          return
        }
      }

      const multi = queue.length > 1
      if (multi) {
        batchStopRef.current = false
        batchActiveRef.current = true
        setBatchActive(true)
      }
      try {
        for (const episode of queue) {
          if (multi && batchStopRef.current) break
          const isRetry = status[episode.ep] === "failed"
          const written = await writeOneEpisode(episode, activePlan, rewrite || isRetry)
          if (!written) break
        }
        if (multi) finishChain()
      } finally {
        if (multi) {
          batchStopRef.current = false
          batchActiveRef.current = false
          setBatchActive(false)
        }
      }

      // 刷新章节列表状态
      try {
        const freshChapters = await api.parseChapters("", drama.path)
        if (freshChapters?.ok && freshChapters.chapters) {
          setParsedChapters(freshChapters.chapters)
        }
      } catch {
        // ignore
      }
    },
    [drama, planInfo.stale, flow.plan, planInfo.summary, writeOneEpisode, finishChain],
  )

  /** 展示用的分集：本轮拆出来的优先，还没开始时显示进入页面读到的分集。
      memo 稳定引用：派生状态回调依赖它，不 memo 会每渲染重建回调 */
  const displayedEpisodes = React.useMemo(
    () =>
      flow.episodes.length > 0
        ? flow.episodes
        : baselineVisible
          ? (planInfo.summary?.episodes ?? [])
          : [],
    [flow.episodes, baselineVisible, planInfo.summary],
  )

  /** 每集写剧本状态：任务卡与侧栏统计共用同一口径 */
  const episodeStatusOf = React.useCallback(
    (ep: number): FlowEpisodeScriptStatus | null => flow.scriptStatus[ep] ?? null,
    [flow.scriptStatus],
  )
  const doneEps = displayedEpisodes
    .filter((episode) => episodeStatusOf(episode.ep) === "done")
    .map((episode) => episode.ep)
  /**
   * 剧本已有成稿时拉一次全文快照：写完新一集（done 集数变化）/ 页面刷新信号
   * （sourceEpoch）都会重拉；这份快照只服务章节状态恢复与章节面板剧本缓存。
   */
  React.useEffect(() => {
    if (!project) return
    let cancelled = false
    api
      .getScriptEpisodes(project || undefined)
      .then((response) => {
        if (cancelled) return
        const rows = response.episodes ?? []
        reviewEpisodesRef.current = rows
        setReviewEpisodes(rows)
      })
      .catch(() => {
        // 快照读不到就算了：不弹错、不清旧值，剧本行只少一段对照
      })
    return () => {
      cancelled = true
    }
  }, [project, doneEps.length, sourceEpoch])
  const storyboardDoneCount = displayedEpisodes.filter(
    (episode) => flow.storyboardStatus[episode.ep] === "done",
  ).length

  /** 侧栏底部统计上报给外壳：纯展示派生，不改页面状态 */
  React.useEffect(() => {
    onStatsChange?.({
      episodes: displayedEpisodes.length,
      scriptDone: doneEps.length,
      storyboardDone: storyboardDoneCount,
    })
  }, [
    onStatsChange,
    displayedEpisodes.length,
    doneEps.length,

    storyboardDoneCount,
  ])

  /** 整链在跑但不是写剧本阶段（读原著 / 拆分集 / 出分镜中）：不能另起任何请求 */
  const writingStep = flow.step === "write_script"
  const chainBusy = flow.phase === "running" && !writingStep

  /**
   * 拆集入口不设画风门禁（画风只服务资产提示词起的链路）；
   * 运行中再点不得另起一轮整链（R2.5），
   * 且必须说明被拦的原因——静默 return 会让用户以为「点了没反应、也没报错」。
   */
  const startSplit = () => {
    if (chainBusy) {
      setNotice(splitBusyNoticeOf(flow.step))
      return
    }
    openSplitGate()
  }

  /* ---- 资产清单：可整理的集、当前集视图与互斥 ---- */
  /**
   * 可整理清单的集：剧本已写成。
   * 无正式剧本的集连剧本都没有，清单页无从提取（后端会拒），所以不列出来。
   */
  const assetCandidates = React.useMemo(
    () =>
      displayedEpisodes.filter(
        (episode) =>
          flow.scriptStatus[episode.ep] === "done",
      ),
    [displayedEpisodes, flow.scriptStatus],
  )
  /**
   * 还没锁定清单的集（底部「下一步：整理资产清单」优先落到第一集）。
   * 没有 locked 记录（还没拉到清单）也按「没锁定」算：宁可先不让出分镜，
   * 也不在清单状态未知时把请求发出去。
   */
  const pendingAssetEps = React.useMemo(
    () => assetCandidates.filter((episode) => flow.assetLocked[episode.ep] !== true),
    [assetCandidates, flow.assetLocked],
  )

  /** 写剧本 / 拆集 / 资产提取 / 分镜生成的运行记录 */
  const writerRunMessages = React.useMemo(
    () =>
      flow.messages.filter(
        (message) =>
          message.skill.id === "planner" ||
          message.skill.id === "writer" ||
          message.skill.id === "assets" ||
          message.skill.id === "storyboard",
      ),
    [flow.messages],
  )

  /** 当前正在跑分镜的集 */
  const storyboardRunningEp = React.useMemo(() => {
    const runningEntry = displayedEpisodes.find(
      (e) => flow.storyboardStatus[e.ep] === "running",
    )
    return runningEntry ? runningEntry.ep : null
  }, [displayedEpisodes, flow.storyboardStatus])
  /**
   * 左栏输出区是否仍在吐字：只读真实流信号 `streaming`（beginStream / endStream）。
   *
   * 不再由 `flow.phase === "running"` 或 `llm.active` 推导——只要大模型锁泄漏，
   * 运行标记就会永远为真，最后一行会永久停在 running、脉动不止（用户看到的抖动）。
   */
  const writerRunActive = streaming


  /* ---- 分镜板块（右栏主体）的状态口径，同样全部从 FlowState 读 ---- */
  const activeAssetEp =
    assetEp !== null && assetCandidates.some((episode) => episode.ep === assetEp)
      ? assetEp
      : (pendingAssetEps[0]?.ep ?? assetCandidates[0]?.ep ?? null)


  /** 清单动作与大模型请求 / 写剧本连写互斥（C-ASSET-UI@1 (d) 竞态口径） */
  const assetCanRun = !llm.active && !batchActive

  /* ------------------------------------------------------------------ *
   * 资产清单数据与动作
   *
   * 所有动作先看互斥，再加锁串行；成功后一律以接口返回为准重建视图，
   * 前端不自己推图号 / 状态 / 是否锁定。
   * ------------------------------------------------------------------ */

  /** 把接口响应落成视图，并把 locked 回填到 FlowState（刷新恢复的唯一入口） */
  const applyAssetList = React.useCallback(
    (ep: number, response: AssetListResponse) => {
      const view: AssetListView = {
        items: Array.isArray(response.items) ? response.items : [],
        locked: response.locked === true,
        notes: Array.isArray(response.notes) ? response.notes : [],
        degradedReason:
          typeof response.degraded_reason === "string" && response.degraded_reason.trim()
            ? response.degraded_reason
            : response.degraded === true
              ? "这次只列出了能确定识别的部分，其余需要重新提取补齐"
              : "",
        revision: typeof response.revision === "number" ? response.revision : 0,
      }
      const next = { ...assetListsRef.current, [ep]: view }
      assetListsRef.current = next
      setAssetLists(next)
      dispatch({ type: "asset_lock_changed", ep, locked: view.locked })
    },
    [dispatch],
  )

  /** 读一集的清单；silent 时不做整面板 loading（挂载恢复 / 后台补齐用） */
  const loadAssetList = React.useCallback(
    async (ep: number, silent = false): Promise<AssetListResponse | null> => {
      if (!project) return null
      if (!silent) setAssetLoading(true)
      try {
        const response = await api.getAssetList(project, ep)
        if (!response || response.ok !== true) {
          throw new Error("资产清单没读出来")
        }
        applyAssetList(ep, response)
        return response
      } catch (error) {
        if (!silent) setNotice(describeRequestError(error))
        return null
      } finally {
        if (!silent) setAssetLoading(false)
      }
    },
    [project, applyAssetList],
  )

  /** 接口返回了影响面就直接记下（省一次网络）；镜头数为 0 的边界交给一次重读兜底 */
  const recordAssetImpact = React.useCallback(
    (ep: number, impact?: AssetChangeImpact) => {
      if (!impact || impact.stale !== true) return
      setStoryboardStaleShots((prev) => ({ ...prev, [ep]: impact.shots }))
    },
    [],
  )

  /**
   * 单集提取 / 重新提取：一章一条工作流里的资产动作走这条。
   *
   * 为什么与多集分开：多集接口带「清单已锁定 / 还没有剧本」的批量门禁，其中「已锁定」
   * 在本项目里的真实语义是「下游已经引用了这份清单」（见 asset_list 的迁移口径），
   * 它不该拦住一次单章的重新提炼；而「还没有剧本」由四标签页自己的前置状态保证。
   * 服务端单集分支（请求体只有 `ep`）本来就只校验「本集有没有剧本」，返回的单集清单
   * 字段与多集里每集的结果同源，直接 applyAssetList 即可。
   *
   * 复用 llm.run 的互斥与取消：request_id / AbortSignal 与其它流式请求同源，
   * 面板里的「停止」调 llm.cancel()，服务端才会真的把这次调用收掉。
   */
  const runAssetExtractOne = React.useCallback(async (ep: number, force: boolean = false) => {
    if (!assetCanRun) {
      setNotice("有任务正在运行，等它结束后再提取资产清单")
      return
    }
    const runId = runIdRef.current
    const alive = () => runIdRef.current === runId
    setAssetExtractingScope("single")
    setAssetRunningEp(ep)
    setNotice("")
    beginStream()
    try {
      const result = await llm.run((request) =>
        api.streamAssetExtract(
          project || undefined,
          ep,
          {
            // 单集事件的 ep/phase 由后端带；原样交给归并层，与多集同一套落法
            onEvent: (event, data) => {
              if (alive()) {
                dispatch({ type: "asset_event", event: flowEventName(event, data), data })
              }
            },
          },
          request,
          force,
        ),
      )
      if (!alive()) return
      if (result.payload) {
        applyAssetList(ep, result.payload)
        setNotice(assetExtractOneNoticeText(ep, result.payload, result.cancelled))
        recordAssetImpact(ep, result.payload.impact)
      } else {
        // 取消且后端没有留下可用清单：只重读，不凭空写状态
        await loadAssetList(ep, true)
        setNotice("已停止提取")
      }
    } catch (error) {
      if (!alive()) return
      if (isLLMRequestCancelled(error) || isAbortError(error)) {
        // 本地先停下（服务端可能还在收尾）：落一条中性说明，再只读重读本集
        dispatch({ type: "asset_event", event: "cancelled", data: { stage: "asset_extract" } })
        await loadAssetList(ep, true)
        setNotice("已停止提取：已完成的清单已保留")
        return
      }
      // 错误事件的后端原话由 describeRequestError 原样交回
      const message = describeRequestError(error)
      dispatch({ type: "request_failed", detail: message })
      setNotice(message)
    } finally {
      setAssetExtractingScope(null)
      setAssetRunningEp(null)
      endStream()
    }
  }, [
    project,
    assetCanRun,
    applyAssetList,
    dispatch,
    llm,
    loadAssetList,
    beginStream,
    endStream,
    recordAssetImpact,
  ])

  /** 保存整份清单（改名 / 用途 / 描述 / 删除 / 合并 / 新增都走这里） */
  const runAssetUpdate = React.useCallback(
    async (ep: number, items: AssetUpdateItem[]) => {
      if (!assetCanRun) {
        setNotice("有任务正在运行，等它结束后再修改资产清单")
        return
      }
      setAssetSaving(true)
      try {
        const response = await api.updateAssetList(project || undefined, ep, items)
        applyAssetList(ep, response)
        if (response.impact?.stale) {
          setNotice(`第 ${ep} 集清单已保存：本集 ${response.impact.shots} 个镜头需重新出分镜`)
        }
        recordAssetImpact(ep, response.impact)
      } catch (error) {
        // 409 的原文（被哪一集占用、为什么不能删）由后端给，前端原样展示
        setNotice(describeRequestError(error))
      } finally {
        setAssetSaving(false)
      }
    },
    [project, assetCanRun, applyAssetList, recordAssetImpact],
  )

  /** 确认锁定 / 解锁修改清单（只改清单本身，不自动发起分镜） */
  const runAssetToggleLock = React.useCallback(
    async (ep: number, locked: boolean) => {
      if (!assetCanRun) {
        setNotice("有任务正在运行，等它结束后再改锁定状态")
        return
      }
      setAssetSaving(true)
      try {
        const response = locked
          ? await api.lockAssetList(project || undefined, ep)
          : await api.unlockAssetList(project || undefined, ep)
        applyAssetList(ep, response)
        if (!locked) {
          setNotice(response.warning || `第 ${ep} 集已解锁，可以继续修改清单`)
          return
        }
        setNotice(`第 ${ep} 集资产清单已锁定`)
      } catch (error) {
        setNotice(describeRequestError(error))
      } finally {
        setAssetSaving(false)
      }
    },
    [project, assetCanRun, applyAssetList],
  )


  /* ---- 资产清单的挂载恢复与切换：每集清单都按接口 locked 回填 ---- */
  /** 这几种集号组合变了才重新拉：避免每次渲染都发请求 */
  const assetFetchKey = assetCandidates.map((episode) => episode.ep).join(",")
  /** 进入资产清单步骤：对还没加载过的候选集做一次只读预取（零模型调用） */
  const assetStepActive = flow.step === "asset_list"
  React.useEffect(() => {
    if (!project) return
    for (const episode of assetCandidates) {
      // 已加载过的不重复请求；预取失败时 ref 里仍没有值，下次进入这一步会再试一次
      if (assetListsRef.current[episode.ep] !== undefined) continue
      // 后台补齐：不打断用户，也不弹 loading；失败不覆盖提示条、不阻断
      void loadAssetList(episode.ep, true)
    }
  }, [project, assetFetchKey, assetStepActive, assetCandidates, loadAssetList])

  /** 当前集还没缓存时补拉一次（切集时给面板 loading） */
  React.useEffect(() => {
    if (activeAssetEp === null) return
    if (assetListsRef.current[activeAssetEp]) return
    void loadAssetList(activeAssetEp)
  }, [activeAssetEp, loadAssetList])

  /**
   * 底部「下一步：整理资产清单」：只切到第 4 步并滚到清单面板，
   * 不触发 onConfirmNext；确认动作留给清单面板的「确认锁定并继续分镜」。
   */

  /** 当前已锁定画风卡的展示名（资产侧弹窗页头共用） */
  const lockedCardLabel =
    cards.find((card) => card.code === lockedCardCode)?.name ?? styleLock?.label ?? lockedCardCode

  /** 画风卡行按钮的可见标签（资产侧弹窗页头共用）：未选=「选画风」，已选=卡名（C-STYLE-PICKER@1） */
  const stylePickerButtonLabel = stylePickerLabel(activeCode, selectedCard?.name ?? null, lockedCardLabel)
  /** 画风是否已选：选过卡即算（与后端 asset_style_gate 的口径一致，不要求锁文件已写） */
  const styleReady = Boolean(activeCode) || styleLock !== null


  /** 资产管理已改为独立弹窗：右栏只保留分镜，不再挂资产清单面板 */

  const running = flow.phase === "running"
  /** 阅读区标题行两按钮（拆分集 / 重新导入）与「导入章节」图标同一守卫（R3.4） */
  const sourceTextActionsDisabled = running || batchActive
  // 下拉提示只读后端规则：规则属于别的档位（刚切、响应未回）时先不显示，避免旧数字误导
  const videoModelHint =
    videoModelRule && videoModelRule.model === videoModel ? segmentRuleHint(videoModelRule) : ""
  /** 提示词/分镜按钮的禁用只认真实队列态；`llm.active` 不参与，
   *  否则一把卡死的锁会把所有入口一起锁死，连自愈都点不到。 */
  const promptActionsDisabled = batchActive
    || videoModelSaving || Object.values(promptBusy).some(Boolean) || Object.keys(backgroundStoryboard).length > 0
  const videoModelLocked = promptActionsDisabled || llm.active
  const hasExistingContent = source.status === "ready" || planInfo.summary !== null


  /* ---- 分集任务卡（写剧本阶段）的状态口径，全部从 FlowState 读 ---- */
  const activePlanForActions = flow.plan ?? planInfo.summary
  /**
   * 左栏结构开关：空剧目也算「有结构」——卡与有内容时同构。
   * loading 是瞬态、error 是异常态，均不进入归一结构（各自保留既有提示）。
   */
  const sourceStructureVisible = source.status === "empty" || source.status === "ready"
  // 「剧本管理」卡常驻：拆集本来就是这张卡的动作，无分集时卡片内展示空态行
  // （空剧目「去导入」/ 已导入未拆集「拆分集」），不再用整页空态替换卡片。
  // 恢复出来的分集（还没点开始、但有计划摘要）也照旧显示，可直接「写这一集」。
  const taskCardVisible = sourceStructureVisible
  /**
   * 「当前没有分集」的唯一真源：表格体（空态 / 阅读区 vs 逐集表格）与标题行
   * （阅读区形态下换成「拆分集 / 重新导入」）都消费它，不再各自写一遍长度判断。
   */
  const noEpisodes = displayedEpisodes.length === 0
  /** 待写集数：没写过、也没失败的集（失败集必须先重试，连写不绕过它） */
  const pendingEpCount = displayedEpisodes.filter((episode) => {
    const status = episodeStatusOf(episode.ep)
    return status !== "done" && status !== "failed"
  }).length

  const runningEpisode =
    displayedEpisodes.find((episode) => episodeStatusOf(episode.ep) === "running") ?? null
  const failedEpisode =
    displayedEpisodes.find((episode) => episodeStatusOf(episode.ep) === "failed") ?? null

  /** 写剧本入口的禁用原因（C-FLOW-STAGE@1）：null 表示可以发起 */
  const writeBlockedReason = writeEntryBlockedReasonOf({
    hasPlan: activePlanForActions !== null,
    stale: planInfo.stale,
  })


  /**
   * 「重新分集」（会作废全部剧本）：与写剧本连写互斥；
   * 分集链路在跑（chainBusy）时同样不允许。
   * 后台还有分镜任务时不允许：重拆作废的正是后台任务正在写的那些集。
   * 后台集读 state 镜像（渲染期不能读 ref；快照里 ref 与 state 同步落）。
   */
  const canRedoAll =
    !chainBusy &&
    !llm.active &&
    !batchActive &&
    Object.keys(backgroundStoryboard).length === 0 &&
    activePlanForActions !== null
  /**
   * 「重写剧本」（保留分集）：不动分集，把每一集剧本都重写一遍。
   * 互斥口径与写剧本队列一致；分集缺失或失效时不许写（后端会 409）。
   */
  const canRewriteAll =
    !chainBusy &&
    !llm.active &&
    !batchActive &&
    Object.keys(backgroundStoryboard).length === 0 &&
    writeBlockedReason === null


  /**
   * 章节列表聚合：以 parsedChapters 为主，若项目未解析章节（如分集旧项目）则以 displayedEpisodes 回显；
   * 同时融合最新的 scriptStatus 与 reviewEpisodes 状态，确保已生成剧本的章节状态准确为 done。
   */
  const effectiveChapters = React.useMemo(() => {
    const reviewDoneSet = new Set<number>()
    if (reviewEpisodes) {
      for (const e of reviewEpisodes) {
        if (e.text?.trim()) {
          reviewDoneSet.add(e.ep)
        }
      }
    }

    if (parsedChapters && parsedChapters.length > 0) {
      return parsedChapters.map((c) => {
        const epNum = c.episode || c.num
        const isDone =
          flow.scriptStatus[epNum] === "done" ||
          flow.scriptStatus[c.num] === "done" ||
          reviewDoneSet.has(epNum) ||
          reviewDoneSet.has(c.num) ||
          c.status === "done"
        if (isDone && c.status !== "done") {
          return { ...c, status: "done" as const }
        }
        return c
      })
    }
    return displayedEpisodes.map((ep) => {
      const isDone =
        flow.scriptStatus[ep.ep] === "done" ||
        reviewDoneSet.has(ep.ep)
      return {
        num: ep.ep,
        episode: ep.ep,
        title: ep.title || `第 ${ep.ep} 集`,
        chars: ep.chars ?? (ep.seconds ? Math.round(ep.seconds * 15) : 0),
        status: isDone ? ("done" as const) : ("pending" as const),
      }
    })
  }, [parsedChapters, displayedEpisodes, flow.scriptStatus, reviewEpisodes])

  /* 停止之后的状态提示走 sonner 提示条（shadcn 官方 toast），不再在页面里压一块琥珀色警告框。
     duration: Infinity + 关闭按钮 = 一条能一直留着的提示条：看得到「再试一次」，也能自己收掉。
     只按 phase 变化触发：runChain / statusText 随着渲染一直在变，若写进依赖数组，
     这条 effect 会在 cancelled 期间被无关的状态更新重跑，把刚弹出的提示条当成
     「离开 cancelled」又关掉——所以用 ref 取它们的最新值。 */
  const previousPhaseRef = React.useRef(flow.phase)
  const cancelledNoticeRef = React.useRef({ statusText: llm.statusText, retry: runChain })
  React.useEffect(() => {
    cancelledNoticeRef.current = { statusText: llm.statusText, retry: runChain }
  })

  React.useEffect(() => {
    const previous = previousPhaseRef.current
    previousPhaseRef.current = flow.phase
    const { statusText, retry } = cancelledNoticeRef.current
    if (flow.phase === "cancelled" && previous !== "cancelled") {
      toast.info("已经停下", {
        id: "flow-cancelled",
        description: `上面已经做出来的内容不会回滚，可以接着再试一次。${statusText ? ` ${statusText}` : ""}`,
        duration: Number.POSITIVE_INFINITY,
        closeButton: true,
        action: { label: "再试一次", onClick: () => void retry("start") },
      })
    } else if (flow.phase !== "cancelled" && previous === "cancelled") {
      toast.dismiss("flow-cancelled")
    }
  }, [flow.phase])

  /* 离开本页时收掉这条常驻提示条，别让它跟着跳到别的剧目页。 */
  React.useEffect(() => () => { toast.dismiss("flow-cancelled") }, [])

  /* 空态判断放在全部 hooks 之后：此分支之后不再声明任何 hook，
     否则切换剧目时 hooks 调用数量会变化（React 会直接报错）。 */
  if (!drama) {
    return (
      <StageEmpty
        icon={FileText}
        title="先在我的剧目里选一本书"
        description="选中一本后，这里会显示它读进来多少章，再帮你拆分集、写第一集。"
        action={{ label: "回到我的剧目", onClick: onBack }}
      />
    )
  }

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-3">
      {/* 顶部操作条已移除：拆分集/重新导入收进「剧本管理」卡标题行，
          画风入口挂在资产侧弹窗（提取资产 / 资产管理）页头的画风卡行 */}

      <div className="flex min-h-0 flex-1 flex-col gap-3">
        <ImportNovelPanel
        open={importOpen}
        dramaName={drama.name || "这个剧目"}
          project={project}
          hasExistingContent={hasExistingContent}
          onImported={handleImported}
          onClose={() => setImportOpen(false)}
        />


      {/* 全宽剧本管理工作台大页面 */}
      <div className="scroll-region flex h-full min-h-0 flex-1 flex-col gap-3">
        {readError ? (
          <Alert variant="destructive">
            <AlertTriangle />
            <AlertTitle>剧目清单没读全</AlertTitle>
            <AlertDescription className="text-ui-label">
              {readError}
              <span className="mt-2 block">
                <Button size="sm" variant="outline" onClick={onRetryRead}>
                  <RefreshCw />
                  重试
                </Button>
              </span>
            </AlertDescription>
          </Alert>
        ) : null}

        {source.status === "loading" ? (
          <p className="text-muted-foreground text-ui-label flex items-center gap-2">
            <Spinner />
            正在读原著概况…
          </p>
        ) : null}

        {source.status === "error" ? (
          <Alert variant="destructive">
            <AlertTriangle />
            <AlertTitle>章节数没读出来</AlertTitle>
            <AlertDescription className="text-ui-label">
              {source.message}
              <span className="mt-2 block">
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setSource(INITIAL_SOURCE)
                    void refresh(project)
                  }}
                >
                  重试
                </Button>
              </span>
            </AlertDescription>
          </Alert>
        ) : null}

        {planInfo.pending > 0 ? (
          <Alert variant="info" role="status">
            <Sparkles />
            <AlertTitle>{`新加了 ${planInfo.pending} 章，只会补新集，不会改动已经做好的集`}</AlertTitle>
            <AlertDescription className="text-ui-label">
              已经拆好的集和写好的剧本都保持原样，新内容会接在后面。
            </AlertDescription>
          </Alert>
        ) : null}

        {planInfo.stale ? (
          <Alert variant="destructive">
            <AlertTriangle />
            <AlertTitle>分集和现在的原文对不上了</AlertTitle>
            <AlertDescription className="text-ui-label">
              原著改过之后，旧的分集已经失效。去点「重新分集（会作废全部剧本）」，会重新拆一遍，旧剧本也会作废，无法恢复。
            </AlertDescription>
          </Alert>
        ) : null}


        {/* 主任务链：分集 → 写剧本 */}
        {taskCardVisible ? (
              <SectionCard
                id="flow-episodes"
                headerStacked
                hideHeader
                className="min-h-0 flex-1 border-0 shadow-none bg-card"
                icon={ListChecks}
                title="剧本管理"
                titleAction={
                  <>

                    <TooltipHint hint="导入章节">
                      <Button
                        size="icon-sm"
                        variant="ghost"
                        aria-label="导入章节"
                        disabled={running || batchActive}
                        onClick={() => setImportOpen(true)}
                      >
                        <Upload />
                      </Button>
                    </TooltipHint>
                    <TooltipHint hint="进入资产库">
                      <Button
                        size="icon-sm"
                        variant="ghost"
                        aria-label="资产库"
                        onClick={() => {
                          document
                            .getElementById("flow-episodes")
                            ?.scrollIntoView({ behavior: "smooth", block: "start" })
                        }}
                      >
                        <Boxes />
                      </Button>
                    </TooltipHint>
                  </>
                }
                description={
                  <span className="text-ui-label">
                    {runningEpisode
                      ? `正在制作第 ${runningEpisode.ep} 章 · 共 ${effectiveChapters.length} 章`
                      : `共 ${effectiveChapters.length} 章 · 已制作 ${doneEps.length} 集`}
                  </span>
                }
                action={
                  <>

                      {/* 阅读区形态（已导入且 0 集）：动作区只留「拆分集 / 重新导入」两个既有动作（R3.1）；
                          依赖分集才成立的动作（资产提取 / 写剧本 / 外部模型往返 / 更多）在其余状态原样保留。 */}
                      {noEpisodes && source.status === "ready" ? (
                      <>
                        <Button
                          size="sm"
                          onClick={startSplit}
                        >
                          拆分集
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={sourceTextActionsDisabled}
                          onClick={() => setImportOpen(true)}
                        >
                          重新导入
                        </Button>
                      </>
                    ) : (
                      <>
                      {/* 一章一条工作流：资产提取只在本章四个 tab 里发生，工具栏不再提供
                          跨集「资产提取（N）」批量入口（P3）。 */}
                      {assetExtractingScope !== null ? (
                        <Button
                          size="sm"
                          variant="ghost"
                          className="shrink-0 text-muted-foreground"
                          onClick={() => llm.cancel()}
                          disabled={llm.status === ("cancel" + "ling")}
                        >
                          {llm.status === ("cancel" + "ling") ? "正在停…" : "停止提取"}
                        </Button>
                      ) : null}
                      {batchActive ? (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            // 温和停止：让正在写的这一集写完，后面不再接着写
                            batchStopRef.current = true
                          }}
                        >
                          停止连写
                        </Button>
                      ) : (
                        /* 禁用按钮上的提示：Radix Tooltip 在 disabled 按钮上不触发，
                           外面垫一层可接事件的 span 才能把 writeBlockedReason 露出来 */
                        <TooltipHint hint={writeBlockedReason ?? undefined}>
                          <span className="inline-flex cursor-not-allowed">
                            <Button
                              size="sm"
                              disabled={
                                // 没有可用分集或分集已失效时写剧本无从谈起：
                                // 按钮必须是禁用态，并用 writeBlockedReason 说清原因
                                writeBlockedReason !== null ||
                                chainBusy ||
                                llm.active ||
                                Boolean(failedEpisode) ||
                                pendingEpCount === 0
                              }
                              onClick={() => {
                                // 禁用态之外的兜底：状态刚变时也必须给出可见原因
                                if (writeBlockedReason !== null) {
                                  setNotice(writeBlockedReason)
                                  return
                                }
                                void runBatch()
                              }}
                            >
                              {`写剧本（${pendingEpCount} 集待写）`}
                            </Button>
                          </span>
                        </TooltipHint>
                      )}
                      <Button size="sm" variant="outline" onClick={() => setPlanExternalMode("export")}>
                        外部模型往返
                      </Button>
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button size="icon-sm" variant="outline" aria-label="更多分集操作">
                            <MoreHorizontal />
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end" className="w-64">

                          {/* 分集与写剧本拆成两个并列动作：前者作废全部下游重拆，
                              后者只换剧本、保留分集。链在跑时该项是灰的，点选被拦时
                              说明原因，用户不会只在灰项上反复点却什么反馈都拿不到。 */}
                          <DropdownMenuItem
                            className="text-destructive focus:text-destructive"
                            disabled={!canRedoAll}
                            onSelect={() => {
                              if (chainBusy) {
                                setNotice(splitBusyNoticeOf(flow.step))
                                return
                              }
                              openReplan()
                            }}
                          >
                            重新分集（会作废全部剧本）
                          </DropdownMenuItem>
                          {/* 写剧本与分集是两个独立动作：这一项只重写剧本，保留现有分集 */}
                          <DropdownMenuItem
                            disabled={!canRewriteAll}
                            onSelect={() => {
                              if (writeBlockedReason !== null) {
                              setNotice(writeBlockedReason)
                              return
                            }
                            void runBatch(true)
                          }}
                        >
                          重写剧本（保留分集）
                        </DropdownMenuItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                    </>
                  )}
                  </>
                }
                bodyClassName="min-h-0 flex-1 p-0 gap-0 h-full"
              >

                <ChapterTablePanel
                  dramaName={drama.name || "这个剧目"}
                  project={project}
                  chapters={effectiveChapters}
                  plan={flow.plan ?? planInfo.summary}
                  selectedChapter={selectedChapter}
                  runningEp={runningEpisode?.ep ?? null}
                  assetRunningEp={assetRunningEp}
                  assetExtracting={assetExtractingScope !== null}
                  storyboardRunningEp={storyboardRunningEp}
                  storyboardShots={flow.storyboardShots}
                  storyboardStaleShots={storyboardStaleShots}
                  onStartStoryboard={(ep) => {
                    const epObj = displayedEpisodes.find((e) => e.ep === ep)
                    if (epObj) {
                      void runOneStoryboard(epObj)
                    } else {
                      setNotice(`第 ${ep} 集不在当前分集计划里，请先完成分集规划再出分镜`)
                    }
                  }}
                  hasStoryboardForEp={(ep) => {
                    const shots = flow.storyboardShots[ep]
                    return Boolean((shots && shots.length > 0) || flow.storyboardStatus[ep] === "done")
                  }}
                  assetLists={assetLists}
                  onStartAssetExtract={(ep, force) => void runAssetExtractOne(ep, force)}
                  onRefreshAssetList={(ep) => void loadAssetList(ep, true)}
                  styleLabel={stylePickerButtonLabel}
                  onOpenStylePicker={() => setStyleDialogOpen(true)}
                  styleReady={styleReady}
                  onUpdateAssetList={(ep, items) => void runAssetUpdate(ep, items)}
                  onToggleAssetLock={(ep, locked) => void runAssetToggleLock(ep, locked)}
                  hasAssetsForEp={(ep) => {
                    const list = assetLists[ep]?.items
                    return Boolean(list && list.length > 0)
                  }}
                  assetCountForEp={(ep) => {
                    return assetLists[ep]?.items?.length ?? 0
                  }}
                  scriptStatus={flow.scriptStatus}
                  planTrace={latestTraceSteps(flow.messages)}
                  planTraceRunning={flow.phase === "running" && flow.step === "plan_episodes"}
                  onSelectChapter={(num) => setSelectedChapter(num)}
                  onStartChapter={(c, rewrite, episode) =>
                    void handleStartChapterScript(c, rewrite, episode)
                  }
                  onRetryScript={() => {
                    // 一键重试以当前画布章节的失败状态为条件：无失败集时静默不动作，
                    // 有则按重写口径（rewrite=true）复用既有写剧本链路（R3）
                    const chapter = effectiveChapters.find((c) => c.num === selectedChapter)
                    if (!chapter) return
                    const failedEp = episodesForChapter(
                      flow.plan ?? planInfo.summary,
                      chapter.num,
                    ).find((episode) => flow.scriptStatus[episode.ep] === "failed")
                    if (!failedEp) return
                    void handleStartChapterScript(chapter, true, failedEp.ep)
                  }}
                  reviewEpisodes={reviewEpisodes ?? undefined}
                  onUploadNovel={handleDirectUploadNovel}
                  uploading={directUploading}
                  disabled={batchActive}
                  streamMessages={writerRunMessages}
                  streamRequest={flow.request}
                  streamingActive={writerRunActive}
                  numbers={numbers}
                  onStop={() => void stopSingleChapter()}
                  isCancelling={llm.status === ("cancel" + "ling")}
                  focusTarget={focusTarget}
                  onFocusConsumed={onFocusConsumed}
                  storyboardStatus={flow.storyboardStatus}
                  promptStatus={flow.promptStatus}
                  promptBusy={promptBusy}
                  promptPreflight={promptPreflight}
                  completionEp={completionEp}
                  completionDisabled={promptActionsDisabled}
                  refreshingEp={refreshingEp}
                  refreshDisabled={promptActionsDisabled}
                  onCompleteStoryboard={(ep) => {
                    if (!promptActionsDisabled && canCompleteStoryboard(promptPreflight[ep])) {
                      setPendingCompletionEp(ep)
                    }
                  }}
                  onCancelCompletion={() => void llm.cancel()}
                  completionCancelling={llm.status === "cancelling"}
                  promptNotices={promptNotices}
                  onEnsurePrompts={runEnsurePrompts}
                  segmentNotices={flow.segmentNotices}
                  storyboardWarnings={flow.storyboardWarnings}
                  storyboardIssues={flow.storyboardIssues}
                  seam={seam}
                  onSeamChange={setSeam}
                  seamLocked={running}
                  videoModel={videoModel}
                  onVideoModelChange={handleVideoModelChangeForPanel}
                  videoModelLocked={videoModelLocked}
                  videoModelHint={videoModelHint}
                  onOpenExternal={() => setStoryboardExternalMode("export")}
                  backgroundStoryboard={backgroundStoryboard}
                  backgroundStopping={backgroundStopping}
                  onStopBackgroundStoryboard={stopBackgroundStoryboard}
                />

              </SectionCard>
            ) : displayedEpisodes.length > 0 ? (
              <SectionCard
                id="flow-episodes"
                icon={Clapperboard}
                title="分集"
                skill="drama-planner · 拆分集"
                description={`共 ${displayedEpisodes.length} 集 · 按来源章节分组`}
                bodyClassName="gap-1.5"
              >
                <EpisodeRows episodes={displayedEpisodes} numbers={numbers} />
              </SectionCard>
            ) : null}

            {/* 过程区与历史区已移除：运行记录改为按功能板块内嵌，不再常驻 */}

          {flow.phase === "failed" ? (
              <Alert variant="destructive">
                <AlertTriangle />
                <AlertTitle>{failureTitleOf(flow.error)}</AlertTitle>
                <AlertDescription className="text-ui-label">
                  {flow.error || "有一个环节没成功，已经做好的内容没有被删掉。"}
                  {/* 能诊断的原因说成人话：余额不足这类错误光给「重试」会让人一直白点 */}
                  {flow.errorHint ? (
                    <span className="mt-2 block font-medium">{flow.errorHint}</span>
                  ) : null}
                  {/* 后端原始报错只放折叠区，不塞进面向用户的主文案 */}
                  {flow.errorDetail ? (
                    <details className="mt-2 block">
                      <summary className="cursor-pointer">查看详细原因</summary>
                      <code className="mt-1 block whitespace-pre-wrap break-all opacity-80">
                        {flow.errorDetail}
                      </code>
                    </details>
                  ) : null}
                  <span className="mt-2 block">
                    <Button size="sm" variant="outline" onClick={() => void runChain("start")}>
                      重试
                    </Button>
                  </span>
                </AlertDescription>
              </Alert>
            ) : null}

        </div>
      </div>

      {/* 底部操作栏已移除：章节、状态与主操作统一放在页面操作条 */}
      {/* 资产库弹窗已移除，画风配置契约已全部整合进章节详情的资产库面板 */}
      {/* styleLabel={stylePickerButtonLabel} onOpenStylePicker={() => setStyleDialogOpen(true)} */}

      <ExternalResultDialog
        kind="episode-plan"
        open={planExternalMode !== null}
        initialMode={planExternalMode ?? "export"}
        onOpenChange={(open) => {
          if (!open) setPlanExternalMode(null)
        }}
        dramaPath={project}
        onImported={() => {
          void refreshPlan(project)
        }}
      />

      <ExternalResultDialog
        kind="script-draft"
        open={scriptExternalMode !== null}
        initialMode={scriptExternalMode ?? "export"}
        onOpenChange={(open) => {
          if (!open) setScriptExternalMode(null)
        }}
        dramaPath={project}
        ep={displayedEpisodes[0]?.ep ?? 1}
        onImported={(result) => {
          const ep = Number(result.ep || displayedEpisodes[0]?.ep || 1)
          dispatch({ type: "episode_regenerated", ep })
        }}
      />

      <ExternalResultDialog
        kind="storyboard"
        open={storyboardExternalMode !== null}
        initialMode={storyboardExternalMode ?? "export"}
        onOpenChange={(open) => {
          if (!open) setStoryboardExternalMode(null)
        }}
        dramaPath={project}
        ep={displayedEpisodes[0]?.ep ?? 1}
        onImported={(result) => {
          const ep = Number(result.ep || displayedEpisodes[0]?.ep || 1)
          dispatch({ type: "episode_regenerated", ep })
        }}
      />

      {/* 分场确认（定稿→逐镜之间）：场地/时段/内外都是后端算出来的事实，
          用户只回答「就按这几场去拆镜头吗」；FAIL 存在时确认按钮不可用。 */}
      <SceneConfirmDialog
        open={sceneConfirm !== null}
        ep={sceneConfirm?.ep ?? null}
        report={sceneConfirm?.report ?? null}
        confirmDisabled={sceneConfirm?.report.ok === false}
        onOpenChange={(open) => {
          if (!open) setSceneConfirm(null)
        }}
        onConfirm={confirmSceneGate}
      />

      {/* 分集前的确认弹窗（只服务「开始」）：确认后才把请求发出去；取消只关门，什么都不发。 */}
      <SplitModeDialog
        open={splitGateOpen}
        onOpenChange={(open) => {
          if (!open) {
            setSplitGateBusyNotice("")
            setCapacityConflict(null)
            setSplitGateOpen(false)
          }
        }}
        title="开始拆分集？"
        description="按剧情自然断点自动拆，每集约 90 秒（60~180 秒）。拆完停在分集结果，写剧本要单独点。"
        notice={splitGateBusyNotice || undefined}
        cancelLabel="先不拆"
        confirmLabel={capacityConflict?.mode === "start" ? "仍按该集数执行" : "开始"}
        onConfirm={confirmSplitGate}
        countSelector={{
          mode: splitCountMode,
          onModeChange: (mode) => {
            setSplitCountMode(mode)
            setCapacityConflict(null)
          },
          customCount: splitCustomCount,
          onCustomCountChange: (value) => {
            setSplitCustomCount(value)
            setCapacityConflict(null)
          },
          conflict: capacityConflict?.mode === "start" ? capacityConflict.audit : null,
        }}
      />

      {/* 「重新分集」确认弹窗：作废清单一次问完，确认即发起。
          只重拆分集，拆完停在分集结果，不再自动写剧本。 */}
      <SplitModeDialog
        open={replanOpen}
        onOpenChange={(open) => {
          if (!open) {
            setReplanBusyNotice("")
            setCapacityConflict(null)
            setReplanOpen(false)
          }
        }}
        title="重新分集？"
        description="重新分集会作废：当前的分集计划、全部已写好的剧本、全部分镜和历史产物记录，无法恢复。"
        notice={replanBusyNotice ? `${replanBusyNotice} ${REPLAN_NOTICE}` : REPLAN_NOTICE}
        cancelLabel="取消"
        confirmLabel={capacityConflict?.mode === "replan" ? "仍按该集数执行" : "重新开始"}
        onConfirm={confirmReplan}
        countSelector={{
          mode: splitCountMode,
          onModeChange: (mode) => {
            setSplitCountMode(mode)
            setCapacityConflict(null)
          },
          customCount: splitCustomCount,
          onCustomCountChange: (value) => {
            setSplitCustomCount(value)
            setCapacityConflict(null)
          },
          conflict: capacityConflict?.mode === "replan" ? capacityConflict.audit : null,
        }}
      />

      <ConfirmDialog
        open={pendingCompletionEp !== null}
        onOpenChange={(open) => { if (!open) setPendingCompletionEp(null) }}
        title={`补全第 ${pendingCompletionEp ?? ""} 集缺失内容？`}
        description={STORYBOARD_COMPLETION_CONFIRMATION}
        cancelLabel="先不补全"
        confirmLabel="确认补全（调用模型）"
        confirmDisabled={promptActionsDisabled || !canCompleteStoryboard(promptPreflight[pendingCompletionEp ?? -1])}
        onConfirm={() => { if (pendingCompletionEp !== null) void runCompleteStoryboard(pendingCompletionEp) }}
      />

      {/* 更换画风确认弹窗：有画风锁时点其它卡先过这一道，确认后才算换 */}
      <ConfirmDialog
        open={pendingSwitchCard !== null}
        onOpenChange={(open) => {
          if (!open) setPendingSwitchCode("")
        }}
        title="更换画风？"
        description="更换画风会影响之后所有集的生成，已写好的集不受影响。"
        body={pendingSwitchCard ? `确定把画风换成「${pendingSwitchCard.name}」吗？` : "确定更换画风吗？"}
        cancelLabel="先不换"
        confirmLabel="确定更换"
        onConfirm={confirmStyleSwitch}
      />

      {/* 集数确认框已整体下线：集数只走智能推荐，不存在「用户设定 N 集」，
          也就没有「和设定不一样」需要用户确认的场景。 */}

      {/* 画风管理弹窗：锁定态把画风卡收纳成一行摘要后的查看入口。
          在这里点卡走同一套锁定决策：换别的卡仍会先弹「更换画风？」确认。 */}
      <StyleCardDialog
        open={styleDialogOpen}
        onOpenChange={setStyleDialogOpen}
        lockedLabel={lockedCardLabel}
        cards={cards}
        activeCode={activeCode}
        onSelect={handleStyleSelect}
        disabled={running}
        lockedCode={lockedCardCode}
      />

    </div>
  )
}
