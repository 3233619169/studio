import * as React from "react"
import {
  AlertCircle,
  ArrowRight,
  BookOpen,
  Check,
  CheckCircle2,
  Clapperboard,
  Columns2,
  Copy,
  Eye,
  Film,
  Package,
  Play,
  RotateCcw,
  Sparkles,
  Square,
  UploadCloud,
} from "lucide-react"
import { toast } from "sonner"

import type {
  AssetListItem,
  AssetMediaIndex,
  ChapterItem,
  RegistryIdentity,
  RegistryLook,
  RegistryOrganization,
  RegistryProposal,
} from "@/types"
import { api } from "@/api/actions"
import { ApiError } from "@/api/http"
import type { H3SegmentPayload, StoryboardView, VideoModelRule } from "@/api/streaming"
import { AssetGalleryPanel } from "@/components/onboarding/novel/AssetGalleryPanel"

import { AssetInspectorDetail } from "@/components/onboarding/novel/AssetInspectorDetail"
import { useAssetMediaActions } from "@/components/onboarding/novel/useAssetMediaActions"
import { ChapterMiniOutline } from "@/components/onboarding/novel/ChapterMiniOutline"
import { ChapterScriptLiveCanvas } from "@/components/onboarding/novel/ChapterScriptLiveCanvas"
import type { DetailStageMeta } from "@/components/onboarding/novel/DetailStageStepper"
import { StoryboardSegmentInspector } from "@/components/onboarding/novel/StoryboardSegmentInspector"
import {
  InspectorToggleButton,
  WorkbenchInspector,
} from "@/components/onboarding/novel/WorkbenchInspector"
import { parseScriptBlocks, ScriptSceneNav } from "@/components/onboarding/novel/ScriptReader"
import { ScriptStageContent } from "@/components/onboarding/novel/stages/ScriptStageContent"
import { sceneSpanOf, type ScriptSourceMap } from "@/lib/scriptSourceMap"
import { StoryboardWorkbench } from "@/components/onboarding/novel/stages/StoryboardWorkbench"
import {
  videoJobKey,
  type StoryboardCardDraft,
  type StoryboardShotItem,
} from "@/components/onboarding/novel/stages/storyboardWorkbenchTypes"
export type { StoryboardCardDraft, StoryboardShotItem } from "@/components/onboarding/novel/stages/storyboardWorkbenchTypes"

import type { CastingErrorFinding } from "@/components/storyboard/SegmentCastingEditor"
import { StageEmpty } from "@/components/common/StageEmpty"
import { TooltipHint } from "@/components/common/TooltipHint"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent } from "@/components/ui/dialog"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { Spinner } from "@/components/ui/spinner"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { FlowMessage, FlowRequestState, FlowPlanSummary, PlanTraceStep, ScriptOutputMode } from "@/lib/novelFlow"
import {
  chapterOfWork,
  promptStateLabel,
  type FlowChapterScriptStatus,
} from "@/lib/novelFlow"
import { ChainOfThought, ChainOfThoughtStep } from "@/components/ai-elements/chain-of-thought"
import {
  VIDEO_MODEL_OPTIONS,
  SHOT_DURATION_RANGE,
  segmentEditRuleHint,
  sumShotDurations,
  validateSegmentDurations,
  type VideoModel,
  SEGMENT_NOTICE_TITLES,
  promptTrackOf,
  splitSegmentNotices,
} from "@/lib/videoModel"
import type { PromptStatus, PromptsPreflightResponse } from "@/api/streaming"
import { useWorkspaceState } from "@/lib/workspaceSession"
import { DEFAULT_SCRIPT_VIEW } from "@/lib/novelScriptView"
import { cn } from "@/lib/utils"

/** 创作三阶段：剧本创作（内含原著对照）➔ 资产库 ➔ 视听分镜 */
export type DetailTab = "script" | "assets" | "storyboard"

/** 剧本创作 tab 内的三种视图：正稿 / 原著对照 / 原著 */
export type DetailScriptView = "script" | "compare" | "source"

/** 兼容入口：外部仍可传 "source"（旧「本章原著」tab），映射为剧本创作 tab 的原著视图 */
export type DetailTabInput = DetailTab | "source"

/** 钻取位置：chapter 为 null = 尚未进入章节（章节列表页已下线，面板此时不渲染列表）。与 URL 的 章 / 阶段 / 视图 一一对应，是面板唯一的钻取状态。 */
export interface DetailLocation {
  chapter: number | null
  tab: DetailTab
  view: DetailScriptView
}

/** 详情阶段页签的统一样式（避免四个触发器各写一遍）
 *  激活态用 `bg-card` 而不是 `bg-background`：浅色下是白胶囊，暗色下是
 * 比 `bg-muted/80` 轨更高一层的哑光卡片色；`bg-background` 在暗色里会
 * 变成一块比轨道更黑的凹槽，和「激活 = 抬起」的语义相反。 */
const stageTriggerCls =
  "text-ui-label gap-1.5 px-3 py-1 font-medium data-[state=active]:bg-card data-[state=active]:text-foreground dark:data-[state=active]:bg-secondary data-[state=active]:shadow-2xs cursor-pointer"

/** 工具栏复制按钮：四处（原文/剧本/分镜/提示词）同一套「已复制」反馈，收拢为一个组件 */
/** 检查器成栏断点（与 `xl` 对齐）：≥1280 与画布并排；更窄时改由 Sheet 侧滑抽屉承载同一份内容 */
function useWideInspectorLayout(): boolean {
  const query = "(min-width: 1280px)"
  const [wide, setWide] = React.useState<boolean>(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false
    return window.matchMedia(query).matches
  })
  React.useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return
    const mql = window.matchMedia(query)
    setWide(mql.matches)
    const onChange = (event: MediaQueryListEvent) => setWide(event.matches)
    mql.addEventListener?.("change", onChange)
    return () => mql.removeEventListener?.("change", onChange)
  }, [])
  return wide
}

function CopyButton({
  label,
  copiedLabel = "已复制",
  copied,
  onCopy,
  disabled,
}: {
  label: string
  copiedLabel?: string
  copied: boolean
  onCopy: () => void
  disabled?: boolean
}) {
  return (
    <Button
      size="xs"
      variant="ghost"
      onClick={onCopy}
      disabled={disabled}
      className="text-muted-foreground hover:text-foreground h-7 shrink-0 gap-1"
    >
      {copied ? (
        <Check className="size-3 text-success-strong" />
      ) : (
        <Copy className="size-3" />
      )}
      {copied ? copiedLabel : label}
    </Button>
  )
}

/** 把「叶飞（心声，压抑）：台词」多行文本解析回结构化台词（保存分镜卡用）。
 *  括号标注可含情绪段：心声/画外音决定发声方式，其余段是情绪。 */
export function parseDialogueText(text: string): Array<{ speaker: string; speaker_code?: string | null; mode: string; emotion: string; line: string }> {
  const out: Array<{ speaker: string; speaker_code?: string | null; mode: string; emotion: string; line: string }> = []
  for (const raw of (text || "").split(/\n+/)) {
    const line = raw.trim()
    if (!line) continue
    const labeled = line.match(/^(.+?)（([^（）]*)）：([\s\S]+)$/)
    if (labeled) {
      const parts = labeled[2].split(/[，,、]/).map((p) => p.trim()).filter(Boolean)
      let mode = "on_screen"
      const emotionParts: string[] = []
      for (const part of parts) {
        if (part.includes("心声") || part.includes("内心")) mode = "inner"
        else if (part.includes("画外") || part.includes("旁白")) mode = "voiceover"
        else emotionParts.push(part)
      }
      out.push({
        speaker: labeled[1].trim(),
        mode,
        emotion: emotionParts.join("，"),
        line: labeled[3].trim(),
      })
      continue
    }
    const plain = line.match(/^(.+?)：([\s\S]+)$/)
    if (plain) {
      out.push({ speaker: plain[1].trim(), mode: "on_screen", emotion: "", line: plain[2].trim() })
    }
  }
  return out
}

/** 从段头/镜 header（「全景｜缓推｜4s」）拆出景别与运镜（legacy 兜底） */
export function splitShotHeader(header: string): { size: string; move: string } {
  const parts = (header || "").split(/[｜|]/).map((p) => p.trim())
  return { size: parts[0] || "中景", move: parts[1] || "固定机位" }
}

/** 兼容旧响应缺 chapter 的段；一旦给了章号，就必须与请求章一致。 */
function segmentMatchesChapter(segment: { chapter?: number }, chapter: number): boolean {
  return segment.chapter === undefined || segment.chapter === chapter
}

function responseMatchesChapter(
  response: { chapter?: number } | null | undefined,
  chapter: number,
): boolean {
  return response?.chapter === undefined || response.chapter === chapter
}

/**
 * 从短剧剧本文本中高效解析逐镜视听分镜（镜号、景别、运镜、时长、画面动作、台词与钩子）
 */
export function parseScriptStoryboardShots(text: string): StoryboardShotItem[] {
  if (!text || !text.includes("【镜")) return []
  const lines = text.split("\n")
  const shots: StoryboardShotItem[] = []
  let currentScene = ""
  let currentShot: StoryboardShotItem | null = null

  for (const line of lines) {
    const trimmed = line.trim()
    if (!trimmed) continue

    if (trimmed.startsWith("【场景】")) {
      currentScene = trimmed.replace(/^【场景】\s*/, "")
      continue
    }

    const shotHeaderMatch = trimmed.match(/^【镜\s*(\d+)】(.*)$/)
    if (shotHeaderMatch) {
      if (currentShot && currentShot.index !== undefined) {
        shots.push(currentShot)
      }
      const shotNum = parseInt(shotHeaderMatch[1], 10)
      const rest = shotHeaderMatch[2].trim()
      const parts = rest
        .split(/[｜|·~～-]/)
        .map((s) => s.trim())
        .filter(Boolean)
      const durationPart = parts.find((p) => /^\d+(\.\d+)?s$/i.test(p)) || ""
      const remaining = parts.filter((p) => p !== durationPart)
      const size = remaining[0] || "中景"
      const movement = remaining.slice(1).join(" · ") || "固定"

      currentShot = {
        index: shotNum,
        heading: trimmed,
        size,
        movement,
        duration: durationPart || "4s",
        scene: currentScene,
        action: "",
        lines: [],
        raw: trimmed,
      }
      continue
    }

    if (currentShot) {
      currentShot.raw = `${currentShot.raw}\n${trimmed}`
      if (trimmed.startsWith("【动作】")) {
        currentShot.action = trimmed.replace(/^【动作】\s*/, "")
      } else if (
        trimmed.startsWith("【章末钩子】") ||
        trimmed.startsWith("【集末钩子】") ||
        trimmed.startsWith("【钩子】")
      ) {
        currentShot.lines.push({
          role: "章末钩子",
          text: trimmed.replace(/^【(?:章末钩子|集末钩子|钩子)】\s*/, ""),
          isThought: false,
        })
      } else {
        const isThought = trimmed.startsWith("（心声）") || trimmed.startsWith("(心声)")
        const isVoiceover =
          trimmed.startsWith("（画外音）") ||
          trimmed.startsWith("(画外音)") ||
          trimmed.startsWith("（旁白）")
        const clean = trimmed.replace(/^[（(](?:心声|画外音|旁白)[）)]\s*/, "")
        const colonMatch = clean.match(/^([^：:\s]{1,12})[:：]\s*(.*)$/)
        if (colonMatch) {
          currentShot.lines.push({
            role: colonMatch[1],
            text: colonMatch[2],
            isThought,
            isVoiceover,
          })
        } else if (currentShot.action) {
          currentShot.action += ` ${trimmed}`
        }
      }
    }
  }

  if (currentShot && currentShot.index !== undefined) {
    shots.push(currentShot)
  }

  return shots
}

export interface ChapterTablePanelProps {
  dramaName: string
  project: string
  chapters: ChapterItem[]
  /** 当前章节计划：章号条目的唯一真源；不传时退回章节自带 chapter 字段（兼容旧测试） */
  plan?: FlowPlanSummary | null
  /** 当前选中章（兼容字段）：钻取位置由 detailLocation 承担后不再参与渲染 */
  selectedChapter: number | null
  runningChapter: number | null
  assetRunningEp?: number | null
  assetExtracting?: boolean
  storyboardRunningEp?: number | null
  storyboardShots?: Record<number, string[]>
  /** 本章分镜因资产清单改动而失效时的镜头数（P2）：有值就提示「N 个镜头需重出 */
  storyboardStaleShots?: Record<number, number>
  onStartStoryboard?: (ep: number) => void
  hasStoryboardForEp?: (ep: number) => boolean
  assetLists?: Record<
    number,
    {
      items?: Array<AssetListItem | { name: string; kind?: string; role?: string; purpose?: string }>
      locked?: boolean
      notes?: string[]
      degradedReason?: string
      revision?: number
      identities?: RegistryIdentity[]
      looks?: RegistryLook[]
      media_index?: AssetMediaIndex
      organizations?: Record<string, RegistryOrganization>
      proposals?: RegistryProposal[]

    }
  >
  onStartAssetExtract?: (ep: number, force?: boolean) => void
  onOpenAssetManage?: () => void
  hasAssetsForEp?: (ep: number) => boolean
  assetCountForEp?: (ep: number) => number
  scriptStatus?: Record<number, "pending" | "running" | "done" | "failed">
  onSelectChapter: (num: number) => void
  onStartChapter: (chapter: ChapterItem, rewrite?: boolean) => void
  onViewScript?: (ep: number) => void
  onUploadNovel: (file: File) => Promise<void>
  uploading?: boolean
  disabled?: boolean

  /** 非受控初值（仅在未传 detailLocation 时生效）；不读写 sessionStorage */
  initialDetailChapter?: number | null
  initialDetailTab?: DetailTabInput | null
  /** 受控钻取位置：传入即由上层（URL）单一持有，面板不再维护自己的副本 */
  detailLocation?: DetailLocation
  /** 任一钻取位置变化都经此上报：章变化 push（换章），阶段与视图变化 replace */
  onDetailLocationChange?: (next: DetailLocation, mode: "push" | "replace") => void
  /** 把当前章的三阶段计数上报给顶栏步进器（唯一统计来源；null = 未打开章节） */
  onStageMetaChange?: (meta: DetailStageMeta | null) => void
  /** 顶栏已接管阶段入口时，页内不再渲染第二套 TabsList */
  stageTabsExternal?: boolean
  streamMessages?: readonly FlowMessage[]
  streamRequest?: FlowRequestState
  streamingActive?: boolean
  /** 剧本输出模式（C-STREAM@1）：tool=画布正文区「创作中…」占位；缺省按 text（现状逐字流渲染零变化） */
  scriptOutputMode?: ScriptOutputMode

  onStop?: () => void
  isCancelling?: boolean
  focusTarget?: { chapter: number; stage?: string } | null
  onFocusConsumed?: () => void
  storyboardStatus?: Record<number, FlowChapterScriptStatus>
  promptStatus?: Record<number, PromptStatus>
  promptBusy?: Record<number, boolean>
  promptPreflight?: Record<number, PromptsPreflightResponse>
  promptNotices?: Record<number, readonly string[]>
  /** 自动 ensure：分镜 tab 打开或输入变化时，严格预检通过且产物缺失/过期就免费编译；失败后离开 tab 再回来会重试 */
  onEnsurePrompts?: (ep: number) => void
  segmentNotices?: Record<
    number,
    { readonly warnings: readonly string[]; readonly errors: readonly string[] }
  >
  storyboardWarnings?: Record<number, string[]>
  storyboardIssues?: Record<number, string[]>
  videoModel?: VideoModel
  onVideoModelChange?: (value: VideoModel) => void
  videoModelLocked?: boolean
  videoModelHint?: string
  /** 当前出片模型的唯一段长规则；编辑分镜卡时用于即时校验与保存前阻断。 */
  videoModelRule?: VideoModelRule | null

  /** 章节目录折叠：由外壳统一控制（顶栏章号切换器 / 图标栏 / [ 快捷键） */
  outlineOpen?: boolean
  /** 目录头部的收起按钮 */
  onCloseOutline?: () => void
  outlineActions?: React.ReactNode
  /** 可交付（剧本已写完）章数：> 0 且给了 onOpenDelivery 时才显示「交付」入口 */
  deliveryCount?: number
  /** 打开交付弹窗（交付动作与状态都在页面层） */
  onOpenDelivery?: () => void
  backgroundStoryboard?: Record<number, true>
  backgroundStopping?: Record<number, boolean>
  onStopBackgroundStoryboard?: (ep: number) => void
  styleLabel?: string
  onOpenStylePicker?: () => void
  styleReady?: boolean
  onRefreshAssetList?: (ep: number) => void
  /** 写剧本失败一键重试：按当前失败章透传给推演画布的失败消息按钮（R3） */
  onRetryScript?: () => void
  /** 规划轨迹（P0-1）：后端 trace_step 的真实步骤（已按步骤名去重取最新状态） */
  planTrace?: PlanTraceStep[]
  /** 规划任务是否正在跑（决定轨迹卡的 running 态摘要行） */
  planTraceRunning?: boolean
}

/**
 * 规划轨迹卡（P0-1）：把后端 trace_step 的**动作与证据**渲染成可展开的
 * ChainOfThought。摘要先行（完成几步/哪一步没过），展开后每步一行：
 * 步骤名 + 规则码 + 来源引用；running/error 态由后端事件决定，不由前端推断。
 */
function PlanTraceCard({ steps, running }: { steps: PlanTraceStep[]; running: boolean }) {
  const errorStep = steps.find((step) => step.status === "error")
  const title = errorStep
    ? errorStep.label || `「${errorStep.step}」这步没过`
    : running
      ? "正在按章生成…"
      : `规划轨迹 · ${steps.length} 步`
  return (
    <ChainOfThought
      running={running}
      title={title}
      description={errorStep?.rule || undefined}
      className="shrink-0"
    >
      {steps.map((step) => (
        <ChainOfThoughtStep
          key={step.step}
          status={step.status === "running" || step.status === "error" ? step.status : undefined}
          title={step.label || step.step}
          description={[step.rule, ...(step.refs ?? [])].filter(Boolean).join(" · ") || undefined}
        />
      ))}
    </ChainOfThought>
  )
}

export function ChapterTablePanel({
  dramaName,
  project,
  chapters,
  plan = null,
  runningChapter,
  assetRunningEp = null,
  assetExtracting: _assetExtracting = false,
  storyboardRunningEp = null,
  storyboardShots,
  storyboardStaleShots = {},
  onStartStoryboard,
  hasStoryboardForEp,
  assetLists,
  onStartAssetExtract,
  onOpenAssetManage,
  hasAssetsForEp,
  assetCountForEp,
  scriptStatus = {},
  onSelectChapter,
  onStartChapter,
  onViewScript,
  onUploadNovel,
  uploading = false,
  disabled = false,

  initialDetailChapter = null,
  initialDetailTab = null,
  detailLocation: controlledDetail,
  onDetailLocationChange,
  onStageMetaChange,
  stageTabsExternal = false,
  streamMessages = [],
  streamRequest,
  streamingActive = false,
  scriptOutputMode,

  onStop,
  isCancelling = false,
  focusTarget = null,
  onFocusConsumed,
  storyboardStatus = {},
  promptStatus = {},
  promptBusy = {},
  promptPreflight = {},
  promptNotices = {},
  onEnsurePrompts,
  segmentNotices = {},
  storyboardWarnings = {},
  storyboardIssues = {},
  videoModel = "seedance20",
  onVideoModelChange,
  videoModelLocked = false,
  videoModelHint = "",
  videoModelRule = null,

  deliveryCount,
  onOpenDelivery,
  outlineOpen = true,
  onCloseOutline,
  outlineActions,
  backgroundStoryboard = {},
  backgroundStopping = {},
  onStopBackgroundStoryboard,
  styleLabel = "选画风",
  onOpenStylePicker,
  styleReady = true,
  onRefreshAssetList,
  onRetryScript,
  planTrace = [],
  planTraceRunning = false,
}: ChapterTablePanelProps) {
  const fileInputRef = React.useRef<HTMLInputElement | null>(null)
  const [dragOver, setDragOver] = React.useState(false)
  // 工作区状态按剧目隔离持久化（R3）：sessionStorage 快照在重载后恢复
  const workspaceScope = project || "global"
  /**
   * 右检查器：≥1280 成栏（收起后画布吃掉 300px）；<1280 退化成 Sheet 侧滑抽屉，
   * 不再用 `hidden xl:flex` 把小屏用户彻底挡在门外。
   *
   * 默认 false 仍然成立，但进入有内容的资产/分镜阶段会自动展开（除非用户显式关过），
   * 否则「提示词」在画布上根本看不见也点不出来（v2 修复的截图 2/3 问题）。
   */
  const [inspectorOpen, setInspectorOpen] = useWorkspaceState<boolean>(
    workspaceScope,
    "inspectorOpen",
    false,
  )
  const inspectorWide = useWideInspectorLayout()
  /** 用户显式关过检查器：自动展开策略不再抢回来（换段、换章、数据刷新都不硬弹） */
  const inspectorDismissedRef = React.useRef(false)
  const toggleInspector = React.useCallback(() => {
    // 关闭 → 记为「用户显式关过」，自动展开策略从此不再抢；打开 → 解除该标记
    inspectorDismissedRef.current = inspectorOpen
    setInspectorOpen(!inspectorOpen)
  }, [inspectorOpen, setInspectorOpen])
  const closeInspector = React.useCallback(() => {
    inspectorDismissedRef.current = true
    setInspectorOpen(false)
  }, [setInspectorOpen])

  // 钻取位置（Master-Detail）：受控时完全由 detailLocation（URL）驱动；非受控时面板自持。
  // 所有写入都经 commitDetail，内部不再存在与 URL 分叉的第二份副本。
  const [localDetail, setLocalDetail] = React.useState<DetailLocation>(() => ({
    chapter: initialDetailChapter,
    tab: initialDetailTab === "source" ? "script" : (initialDetailTab ?? "script"),
    view: initialDetailTab === "source" ? "source" : DEFAULT_SCRIPT_VIEW,
  }))
  const detail = controlledDetail ?? localDetail
  // 同一事件内多次提交（如 focusTarget 先钻章再切阶段）必须基于最新值合并，不能读到旧闭包
  const detailRef = React.useRef(detail)
  React.useLayoutEffect(() => {
    detailRef.current = detail
  }, [detail])
  const commitDetail = React.useCallback(
    (patch: Partial<DetailLocation>, mode?: "push" | "replace") => {
      const cur = detailRef.current
      const next: DetailLocation = { ...cur, ...patch }
      if (next.chapter === cur.chapter && next.tab === cur.tab && next.view === cur.view) return
      detailRef.current = next
      if (onDetailLocationChange) {
        onDetailLocationChange(next, mode ?? (next.chapter !== cur.chapter ? "push" : "replace"))
      } else {
        setLocalDetail(next)
      }
    },
    [onDetailLocationChange],
  )
  const detailChapterNum = detail.chapter
  const detailChapter = React.useMemo<ChapterItem | null>(
    () => (detailChapterNum === null ? null : (chapters.find((c) => c.num === detailChapterNum) ?? null)),
    [chapters, detailChapterNum],
  )
  const detailTab = detail.tab
  const detailView = detail.view
  const setDetailChapter = React.useCallback(
    (c: ChapterItem | null) => commitDetail({ chapter: c?.num ?? null }),
    [commitDetail],
  )
  const setDetailTab = React.useCallback(
    (t: DetailTab) => commitDetail({ tab: t }, "replace"),
    [commitDetail],
  )
  const setDetailView = React.useCallback(
    (v: DetailScriptView) => commitDetail({ view: v }, "replace"),
    [commitDetail],
  )

  // 同步当前钻取章节的最新状态与元数据。
  // 必须早于下方 generateSegmentVideo（其依赖 currentEp）：块级 const 用在声明之前会触发 TDZ。
  const currentDetailChapter = React.useMemo(() => {
    if (!detailChapter) return null
    return chapters.find((c) => c.num === detailChapter.num) ?? detailChapter
  }, [chapters, detailChapter])

  /** 本章对应的计划条目：一章一条直出，命中即唯一 */
  const plannedChapter = React.useMemo(
    () => (currentDetailChapter ? chapterOfWork(plan, currentDetailChapter.num) : null),
    [currentDetailChapter, plan],
  )
  // 无计划时章号退回章节自带 chapter 字段；有计划但本章未命中就保持 0（明确显示「未进入章节计划」）。
  const currentEp =
    plannedChapter?.chapter ??
    currentDetailChapter?.chapter ??
    currentDetailChapter?.num ??
    0

  /** 异步响应只允许写回发起时的 project + chapter；快速 A→B→A 也靠请求身份区分。 */
  const chapterScopeRef = React.useRef({ project, chapter: currentEp })
  const isCurrentChapterScope = React.useCallback(
    (projectPath: string, chapter: number) =>
      chapterScopeRef.current.project === projectPath && chapterScopeRef.current.chapter === chapter,
    [],
  )

  // 章→章号：一章一条直出后章号即计划条目号；无计划时退回章节自带 chapter 字段。
  const chapterNumberOf = React.useCallback(
    (chapter: ChapterItem): number => chapter.chapter ?? chapter.num,
    [],
  )

  // 响应外部 focusTarget 导航
  React.useEffect(() => {
    if (!focusTarget) return
    const ep = focusTarget.chapter
    const target = chapters.find((c) => chapterNumberOf(c) === ep)
    if (target) {
      // 自动钻取不写浏览器历史（R4）：统一 replace，但仍整组回写 URL，保证 URL 为唯一真源
      const stage = (focusTarget.stage || "").toLowerCase()
      if (stage.includes("storyboard") || stage.includes("prompt")) {
        commitDetail({ chapter: target.num, tab: "storyboard" }, "replace")
      } else if (stage.includes("asset")) {
        commitDetail({ chapter: target.num, tab: "assets" }, "replace")
      } else {
        commitDetail({ chapter: target.num, tab: "script", view: "script" }, "replace")
      }
    }
    onFocusConsumed?.()
  }, [focusTarget, chapters, chapterNumberOf, commitDetail, onFocusConsumed])

  // 智能画布：只记录「用户主动要看推理过程」这一意图（点「查看剧作推演 / 推理过程」打开，
  // 点「查看正文」关闭）。正在生成中的画布由 running 直接派生（见 showsCanvas），
  // 不再往这里写状态——否则停止后必须逐个入口清这个标记，漏一个就卡在生成中的 UI 上。
  const [forceCanvasEp, setForceCanvasEp] = React.useState<{
    ep: number
    mode: "script" | "asset" | "storyboard"
  } | null>(null)

  const handleStop = React.useCallback(() => {
    setForceCanvasEp(null)
    onStop?.()
  }, [onStop])

  // 外部开始跑剧本 / 资产提取 / 出分镜时，自动钻取到那一章并切到对应阶段；
  // 画布本身随 running 派生显示，这里只负责「看到哪儿」，不写画布开关。
  React.useEffect(() => {
    if (assetRunningEp === null) return
    const target = chapters.find((c) => chapterNumberOf(c) === assetRunningEp)
    commitDetail(
      target ? { chapter: target.num, tab: "assets" } : { tab: "assets" },
      "replace",
    )
  }, [assetRunningEp, chapters, chapterNumberOf, commitDetail])

  React.useEffect(() => {
    if (storyboardRunningEp === null) return
    const target = chapters.find((c) => chapterNumberOf(c) === storyboardRunningEp)
    commitDetail(
      target ? { chapter: target.num, tab: "storyboard" } : { tab: "storyboard" },
      "replace",
    )
  }, [storyboardRunningEp, chapters, chapterNumberOf, commitDetail])

  React.useEffect(() => {
    if (runningChapter === null) return
    const target = chapters.find((c) => chapterNumberOf(c) === runningChapter)
    commitDetail(
      target ? { chapter: target.num, tab: "script" } : { tab: "script" },
      "replace",
    )
  }, [runningChapter, chapters, chapterNumberOf, commitDetail])

  // 正文与剧本内容缓存
  const [sourceCache, setSourceCache] = React.useState<Record<number, string>>({})
  const [sourceLoading, setSourceLoading] = React.useState(false)
  const [scriptCache, setScriptCache] = React.useState<Record<number, string>>({})
  /** 场景↔原文段落映射缓存（对照视图联动；拉不到/为空时联动静默降级） */
  const [sourceMapCache, setSourceMapCache] = React.useState<Record<number, ScriptSourceMap | null>>({})
  const [storyboardView, setStoryboardView] = React.useState<StoryboardView | null>(null)
  /** 视图请求是否已落地。空分镜 ≠ 尚未规划：请求未回前不能弹「一键生成」付费入口。 */
  const [storyboardSettled, setStoryboardSettled] = React.useState(false)
  const storyboardViewSeqRef = React.useRef(0)
  /** 自动编译去重键：同一组输入只自动触发一次；失败也留键，避免渲染循环重试。 */
  const autoCompileKeyRef = React.useRef<string | null>(null)
  /** 剧本读取失败的章号：失败后不再一直转圈，退回「未能读取」空态 */
  const [scriptLoadFailedEp, setScriptLoadFailedEp] = React.useState<number | null>(null)

  // 复制反馈状态
  const [copiedSource, setCopiedSource] = React.useState(false)
  const [copiedScript, setCopiedScript] = React.useState(false)
  // 剧本阅读进度：滚动剧本视口时更新（演示页场次条右侧的百分比）
  const [scriptReadPct, setScriptReadPct] = React.useState(0)
  const scriptScrollRef = React.useRef<HTMLDivElement>(null)
  // 原著对照双栏：两栏各自滚动，按滚动比例同步（栏高不同也能从头对到尾）
  const compareSourceRef = React.useRef<HTMLDivElement>(null)
  const compareScriptRef = React.useRef<HTMLDivElement>(null)

  const [copiedSegment, setCopiedSegment] = React.useState<number | null>(null)
  const [copiedSeedance, setCopiedSeedance] = React.useState<number | null>(null)
  const [videoJobs, setVideoJobs] = React.useState<
    Record<string, { status: "submitting" | "queued" | "done" | "error"; url?: string; message?: string }>
  >({})
  // 项目画幅：提示词「格式」行与手工提交设置共用；切换后强制重编译当章
  const [projectFormat, setProjectFormat] = React.useState<{ ratio: string; resolution: string }>({
    ratio: "16:9",
    resolution: "720p",
  })
  const [formatSaving, setFormatSaving] = React.useState(false)
  /** 顶栏参数摘要只显示当前模型的短名，详细项收进弹窗 */
  const videoModelLabel = React.useMemo(
    () => VIDEO_MODEL_OPTIONS.find((opt) => opt.value === videoModel)?.label ?? videoModel,
    [videoModel],
  )

  // 视听分镜主工作台状态：分段卡片流 / 传统逐镜表 / 封面墙
  const [storyboardViewMode, setStoryboardViewMode] = React.useState<"segments" | "shots" | "board">(() => {
    try {
      const saved = sessionStorage.getItem(`studio:${project}:storyboardViewMode`)
      if (saved === "segments" || saved === "shots" || saved === "board") return saved
    } catch {}
    return "segments"
  })
  const [focusSegmentId, setFocusSegmentId] = React.useState<number | null>(null)
  // 资产页：选中卡片 → 右检查器展开身份 / 提示词 / 引用清单
  const [selectedAssetCode, setSelectedAssetCode] = React.useState<string | null>(null)
  const [assetLightbox, setAssetLightbox] = React.useState<{ url: string; name: string; subtitle?: string } | null>(null)

  React.useEffect(() => {
    if (!project) return
    try {
      sessionStorage.setItem(`studio:${project}:storyboardViewMode`, storyboardViewMode)
    } catch {}
  }, [storyboardViewMode, project])
  const [storyboardSegments, setStoryboardSegments] = React.useState<H3SegmentPayload[]>([])
  const [storyboardLoading, setStoryboardLoading] = React.useState(false)
  const [reconfirmRegenOpen, setReconfirmRegenOpen] = React.useState(false)
  /** 分镜参数与重规划：三个 Select 与两个低频动作收进单一摘要弹窗，顶栏只留一枚触发钮 */
  const [configDialogOpen, setConfigDialogOpen] = React.useState(false)
  /** 保存分镜卡命中手改稿时的二次确认：段号存这里，由 ConfirmDialog 接管（不弹原生 confirm） */
  const [overrideConfirmSegId, setOverrideConfirmSegId] = React.useState<number | null>(null)
  const [editingPrompt, setEditingPrompt] = React.useState<Record<number, string>>({})
  const [savingPrompt, setSavingPrompt] = React.useState<Record<number, boolean>>({})
  // 分镜卡行内编辑（即梦式：改中文卡 → 真源更新 → 自动重编译该段提示词）
  const [editingCardSeg, setEditingCardSeg] = React.useState<number | null>(null)
  const [cardDraft, setCardDraft] = React.useState<StoryboardCardDraft | null>(null)
  const [cardCastingErrors, setCardCastingErrors] = React.useState<CastingErrorFinding[]>([])
  const [savingCard, setSavingCard] = React.useState<Record<number, boolean>>({})
  const [regeneratingSeg, setRegeneratingSeg] = React.useState<Record<number, boolean>>({})
  const [segmentThinking, setSegmentThinking] = React.useState<Record<number, { text: string; elapsedSec: number; done: boolean }>>({})
  /** 单段重出在途时的 AbortController 与台账 job id（segId → 各自一条） */
  const segmentAbortRef = React.useRef<Record<number, AbortController>>({})
  const segmentJobRef = React.useRef<Record<number, string>>({})
  const segmentLoadSeqRef = React.useRef(0)
  const segmentLoadAbortRef = React.useRef<AbortController | null>(null)
  const mutationAbortRef = React.useRef(new Map<string, AbortController>())
  const cardDraftRef = React.useRef<StoryboardCardDraft | null>(cardDraft)
  const editingCardSegRef = React.useRef<number | null>(editingCardSeg)
  const videoTimers = React.useRef<Record<string, number>>({})

  React.useLayoutEffect(() => {
    cardDraftRef.current = cardDraft
    editingCardSegRef.current = editingCardSeg
  }, [cardDraft, editingCardSeg])

  // 父组件用 project + chapter key 重挂载作为第一道隔离；直接换 props 时也要
  // 同步失效旧请求并清空编辑态，不能等旧响应返回后才补救。
  React.useLayoutEffect(() => {
    chapterScopeRef.current = { project, chapter: currentEp }
    storyboardViewSeqRef.current += 1
    segmentLoadSeqRef.current += 1
    segmentLoadAbortRef.current?.abort()
    segmentLoadAbortRef.current = null
    for (const controller of mutationAbortRef.current.values()) controller.abort()
    mutationAbortRef.current.clear()
    for (const controller of Object.values(segmentAbortRef.current)) controller.abort()
    segmentAbortRef.current = {}
    segmentJobRef.current = {}
    autoCompileKeyRef.current = null
    cardDraftRef.current = null
    editingCardSegRef.current = null
    setStoryboardSegments([])
    setStoryboardLoading(false)
    setStoryboardView(null)
    setStoryboardSettled(false)
    setFocusSegmentId(null)
    setEditingPrompt({})
    setSavingPrompt({})
    setEditingCardSeg(null)
    setCardDraft(null)
    setCardCastingErrors([])
    setSavingCard({})
    setRegeneratingSeg({})
    setSegmentThinking({})
    setOverrideConfirmSegId(null)
    setSelectedAssetCode(null)
    setAssetLightbox(null)
    setScriptLoadFailedEp(null)
    return () => {
      segmentLoadSeqRef.current += 1
      segmentLoadAbortRef.current?.abort()
      segmentLoadAbortRef.current = null
      for (const controller of mutationAbortRef.current.values()) controller.abort()
      mutationAbortRef.current.clear()
      for (const controller of Object.values(segmentAbortRef.current)) controller.abort()
      segmentAbortRef.current = {}
      segmentJobRef.current = {}
    }
  }, [project, currentEp])

  React.useEffect(() => () => {
    Object.values(videoTimers.current).forEach((timer) => window.clearTimeout(timer))
  }, [])

  const pollVideoTask = React.useCallback(
    async (chapter: number, segId: number, taskId: string, targetFile: string, attempt = 0) => {
      const jobKey = videoJobKey(chapter, segId)
      if (attempt > 120) {
        setVideoJobs((prev) => ({ ...prev, [jobKey]: { status: "error", message: "等待出片超时，请到任务台账查看" } }))
        return
      }
      try {
        const data = await api.getTasksForProject(project)
        const task = data.tasks?.find((item) => item.id === taskId)
        if (task?.status === "done") {
          const target = String(task.meta?.target || targetFile || "")
          const url = `/deliver/videos/${target.split(/[\\/]/).pop()}`
          setVideoJobs((prev) => ({ ...prev, [jobKey]: { status: "done", url } }))
          return
        }
        if (task?.status === "error" || task?.status === "cancelled") {
          setVideoJobs((prev) => ({
            ...prev,
            [jobKey]: { status: "error", message: task.error || task.note || "出片失败" },
          }))
          return
        }
      } catch {
        // 台账查询失败不终止渲染，下一轮继续
      }
      videoTimers.current[jobKey] = window.setTimeout(
        () => void pollVideoTask(chapter, segId, taskId, targetFile, attempt + 1),
        3000,
      )
    },
    [project],
  )

  const generateSegmentVideo = React.useCallback(
    async (seg: H3SegmentPayload, format: "h3" | "seedance" = "h3") => {
      const chapter = currentEp
      if (!isCurrentChapterScope(project, chapter) || !segmentMatchesChapter(seg, chapter)) {
        toast.error("这段分镜不属于当前章节，无法出片")
        return
      }
      const jobKey = videoJobKey(chapter, seg.segment_id)
      if (seg.prompt_state === "stale") {
        setVideoJobs((prev) => ({
          ...prev,
          [jobKey]: {
            status: "error",
            message: seg.prompt_note || "提示词已过期，先重新编译并通过质量门",
          },
        }))
        return
      }
      const prompt = format === "seedance" && seg.seedance_prompt ? seg.seedance_prompt : seg.full_prompt
      setVideoJobs((prev) => ({ ...prev, [jobKey]: { status: "submitting" } }))
      try {
        const res = await api.generateSegmentVideo({
          project,
          chapter,
          segment_id: seg.segment_id,
          prompt,
          engine: "comfyui",
        })
        if (!res?.ok) {
          setVideoJobs((prev) => ({
            ...prev,
            [jobKey]: { status: "error", message: res?.error || "出片请求被拒绝" },
          }))
          return
        }
        setVideoJobs((prev) => ({
          ...prev,
          [jobKey]: { status: "queued", message: res.message || `任务 ${res.task_id || ""}` },
        }))
        if (res.task_id) {
          void pollVideoTask(chapter, seg.segment_id, String(res.task_id), String(res.target_file || ""))
        }
      } catch (error) {
        setVideoJobs((prev) => ({
          ...prev,
          [jobKey]: {
            status: "error",
            message: error instanceof Error ? error.message : "出片请求失败",
          },
        }))
      }
    },
    [currentEp, isCurrentChapterScope, pollVideoTask, project],
  )

  const loadSegments = React.useCallback(
    async (ep: number) => {
      const projectPath = project
      if (!isCurrentChapterScope(projectPath, ep)) return []
      segmentLoadAbortRef.current?.abort()
      const controller = new AbortController()
      segmentLoadAbortRef.current = controller
      const seq = ++segmentLoadSeqRef.current
      const isCurrentRequest = () =>
        !controller.signal.aborted &&
        segmentLoadSeqRef.current === seq &&
        isCurrentChapterScope(projectPath, ep)
      setStoryboardLoading(true)
      try {
        const res = await api.h3Segments(ep, projectPath)
        if (!isCurrentRequest()) return []
        const segs = res.segments ?? []
        if (!responseMatchesChapter(res, ep) || segs.some((seg) => !segmentMatchesChapter(seg, ep))) {
          return []
        }
        setStoryboardSegments(segs)
        setStoryboardLoading(false)
        return segs
      } catch {
        if (isCurrentRequest()) setStoryboardLoading(false)
        return []
      } finally {
        if (segmentLoadAbortRef.current === controller) segmentLoadAbortRef.current = null
      }
    },
    [project, isCurrentChapterScope],
  )

  React.useEffect(() => {
    if (!project) return
    let cancelled = false
    void api.getProjectFormat(project).then((res) => {
      if (!cancelled && res.ok) {
        setProjectFormat({ ratio: res.ratio, resolution: res.resolution })
      }
    }).catch(() => {})
    return () => {
      cancelled = true
    }
  }, [project])

  const copySegmentPrompt = React.useCallback(async (seg: H3SegmentPayload) => {
    if (seg.prompt_state === "stale") return
    try {
      await navigator.clipboard.writeText(seg.full_prompt)
      setCopiedSegment(seg.segment_id)
      window.setTimeout(() => setCopiedSegment(null), 1500)
    } catch {
      setCopiedSegment(null)
    }
  }, [])

  const copySeedancePrompt = React.useCallback(async (seg: H3SegmentPayload) => {
    if (!seg.seedance_prompt || seg.prompt_state === "stale") return
    try {
      await navigator.clipboard.writeText(seg.seedance_prompt)
      setCopiedSeedance(seg.segment_id)
      window.setTimeout(() => setCopiedSeedance(null), 1500)
    } catch {
      setCopiedSeedance(null)
    }
  }, [])

  // 处理文件拖拽
  const handleDragOver = React.useCallback((e: React.DragEvent) => {
    e.preventDefault()
    e.stopPropagation()
    setDragOver(true)
  }, [])

  const handleDragLeave = React.useCallback((e: React.DragEvent) => {
    e.preventDefault()
    e.stopPropagation()
    setDragOver(false)
  }, [])

  const handleDrop = React.useCallback(
    async (e: React.DragEvent) => {
      e.preventDefault()
      e.stopPropagation()
      setDragOver(false)
      const file = e.dataTransfer.files?.[0]
      if (file) {
        await onUploadNovel(file)
      }
    },
    [onUploadNovel],
  )

  const handleFileChange = React.useCallback(
    async (e: React.ChangeEvent<HTMLInputElement>) => {
      const file = e.target.files?.[0]
      if (file) {
        await onUploadNovel(file)
        e.target.value = ""
      }
    },
    [onUploadNovel],
  )

  // 章节状态汇总：按章节计划命中的章号汇总，编号恒等式下不存在任何中间编号层。
  // 计划存在但本章未命中 → 按 pending 处理。
  const getChapterStatus = React.useCallback(
    (c: ChapterItem): "pending" | "running" | "done" | "failed" => {
      const num = chapterNumberOf(c)
      if (runningChapter === num || scriptStatus[num] === "running") return "running"
      if (scriptStatus[num] === "done" || scriptCache[num]) return "done"
      if (scriptStatus[num] === "failed") return "failed"
      // 服务端目录里的 done / running 是跨页面唯一真源（c.status 或 has_script）。
      if (c.status === "running") return "running"
      if (c.status === "done" || c.has_script) return "done"
      if (c.status === "failed") return "failed"
      return "pending"
    },
    [chapterNumberOf, runningChapter, scriptStatus, scriptCache],
  )

  // 同步当前钻取章节的最新状态与元数据（定义已前移到 generateSegmentVideo 之前）
  const chapterUnmapped = Boolean(
    currentDetailChapter && plan && plan.chapters.length > 0 && !plannedChapter,
  )

  /** 切画幅：先落 studio_config，再强制重编译当章提示词（格式行 + 站位随比例变）。 */
  const handleFormatChange = React.useCallback(
    async (nextRatio: string, nextResolution: string) => {
      if (!project || formatSaving) return
      if (nextRatio === projectFormat.ratio && nextResolution === projectFormat.resolution) return
      setFormatSaving(true)
      try {
        const res = await api.setProjectFormat(nextRatio, nextResolution, project)
        setProjectFormat({ ratio: res.ratio, resolution: res.resolution })
        const compile = await api.recompilePrompts(currentEp, project)
        if (compile.ok && compile.recompiled) {
          await loadSegments(currentEp)
          toast.success(`画幅已切换为 ${res.ratio} / ${res.resolution}，本章提示词已重编译`)
        } else {
          toast.warning(`画幅已切换为 ${res.ratio}，但提示词重编译失败，请稍后点「重新分镜」`)
        }
      } catch (err) {
        toast.error(`画幅切换失败：${err instanceof Error ? err.message : String(err)}`)
      } finally {
        setFormatSaving(false)
      }
    },
    [project, currentEp, formatSaving, projectFormat, loadSegments],
  )

  const handleDownloadSegmentAssets = React.useCallback((segId: number) => {
    if (!currentEp) return
    const url = api.exportSegmentAssetsUrl(currentEp, segId, project)
    window.open(url, "_blank")
    toast.success(`正在下载第 ${currentEp} 章第 ${segId} 段参考素材包 (ZIP)`)
  }, [currentEp, project])

  const handleUploadSegmentVideo = React.useCallback(
    async (segId: number, file: File) => {
      if (!file || !currentEp) return
      try {
        toast.info(`正在上传并导入第 ${segId} 段成片视频...`)
        const res = await api.importSegmentVideo(project, currentEp, segId, file)
        if (!res.ok) throw new Error(res.error || "视频导入失败")
        toast.success(res.message || `第 ${segId} 段视频已导入成功！`)
        void loadSegments(currentEp)
      } catch (err: unknown) {
        toast.error(err instanceof Error ? err.message : "导入异常")
      }
    },
    [currentEp, project, loadSegments]
  )


  React.useEffect(() => {
    if (detailTab === "storyboard" && currentEp) {
      void loadSegments(currentEp)
    }
  }, [detailTab, currentEp, loadSegments])

  // 分镜跑完自动刷新分段面板（画布不再接管后，留在本页就能看到新稿；本轮跑哪章刷哪章）
  const prevStoryboardRunningRef = React.useRef<number | null>(null)
  React.useEffect(() => {
    const prev = prevStoryboardRunningRef.current
    prevStoryboardRunningRef.current = storyboardRunningEp ?? null
    if (prev !== null && storyboardRunningEp === null && currentEp !== null && prev === currentEp) {
      void loadSegments(currentEp)
    }
  }, [storyboardRunningEp, currentEp, loadSegments])

  const beginSegmentMutation = React.useCallback(
    (kind: "prompt" | "card", projectPath: string, ep: number, segId: number) => {
      const key = `${kind}:${ep}:${segId}`
      mutationAbortRef.current.get(key)?.abort()
      const controller = new AbortController()
      mutationAbortRef.current.set(key, controller)
      // 保存响应是本章最新真源；在途读取不能随后覆盖它。
      segmentLoadAbortRef.current?.abort()
      segmentLoadSeqRef.current += 1
      setStoryboardLoading(false)
      return {
        key,
        isCurrent: () =>
          !controller.signal.aborted &&
          mutationAbortRef.current.get(key) === controller &&
          isCurrentChapterScope(projectPath, ep),
      }
    },
    [isCurrentChapterScope],
  )

  const applySavedSegment = React.useCallback(
    (ep: number, segId: number, response: { chapter?: number; segments?: H3SegmentPayload[] } | null | undefined) => {
      if (!responseMatchesChapter(response, ep)) return false
      const saved = response?.segments?.find(
        (segment) => segment.segment_id === segId && segmentMatchesChapter(segment, ep),
      )
      if (!saved) return false
      setStoryboardSegments((prev) =>
        prev.map((segment) => (segment.segment_id === segId ? saved : segment)),
      )
      return true
    },
    [],
  )

  const handleSaveSegmentPrompt = React.useCallback(
    async (segId: number, text: string) => {
      const ep = currentEp
      const projectPath = project
      const track = promptTrackOf(videoModel)
      const target = storyboardSegments.find((segment) => segment.segment_id === segId)
      if (ep <= 0 || !target || !segmentMatchesChapter(target, ep)) {
        toast.error("当前章节没有这段分镜，无法保存提示词")
        return
      }
      const request = beginSegmentMutation("prompt", projectPath, ep, segId)
      setSavingPrompt((prev) => ({ ...prev, [segId]: true }))
      try {
        const res = await api.updateSegmentPrompt({
          chapter: ep,
          segment_id: segId,
          prompt: text,
          track,
          project: projectPath,
        })
        if (!request.isCurrent()) return
        if (res.ok && res.segments && applySavedSegment(ep, segId, res)) {
          setEditingPrompt((prev) => {
            if (prev[segId] !== text) return prev
            const next = { ...prev }
            delete next[segId]
            return next
          })
          toast.success(text.trim() ? `第 ${ep} 章第 ${segId} 段手改稿已保存（与分镜卡不同步）` : `第 ${segId} 段手改稿已清除，回到编译稿`)
        } else {
          toast.error(res.error || "保存提示词失败")
        }
      } catch (err) {
        if (request.isCurrent()) {
          toast.error(`网络异常：${err instanceof Error ? err.message : String(err)}`)
        }
      } finally {
        if (request.isCurrent()) {
          mutationAbortRef.current.delete(request.key)
          setSavingPrompt((prev) => {
            const next = { ...prev }
            delete next[segId]
            return next
          })
        }
      }
    },
    [beginSegmentMutation, applySavedSegment, currentEp, project, storyboardSegments, videoModel],
  )

  const startEditSegmentCard = React.useCallback(
    (seg: H3SegmentPayload) => {
      if (!segmentMatchesChapter(seg, currentEp)) {
        toast.error("这段分镜不属于当前章节，无法编辑")
        return
      }
      const shots = (seg.shots || []).map((sh, idx) => {
        const headerParts = splitShotHeader(sh.header || "")
        const headerDuration = sh.header?.match(/(?:^|[｜|·~～\s])(\d+(?:\.\d+)?)s(?:\s|$)/i)
        return {
          no: sh.local_id || idx + 1,
          size: sh.size || headerParts.size,
          move: sh.move || headerParts.move,
          // 缺时长必须由用户填写；不按镜头数均摊，避免把估算值当真源保存。
          dur_sec: sh.dur_sec ?? (headerDuration ? Number(headerDuration[1]) : Number.NaN),
          action_cn: sh.description || "",
          dialogue_text: sh.dialogue || "",
          cast_overrides: sh.cast_overrides ? sh.cast_overrides.map((ov) => ({ ...ov })) : undefined,
        }
      })
      setCardCastingErrors([])
      setCardDraft({
        summary_cn: seg.summary || "",
        soundscape_cn: seg.soundscape_cn || "",
        music_cn: seg.music_cn || "",
        frame_mode: seg.frame_mode || "reference",
        subjects: seg.subjects ? seg.subjects.map((s) => ({ ...s })) : undefined,
        shots,
      })
      setEditingCardSeg(seg.segment_id)
    },
    [currentEp],
  )

  const handleSaveSegmentCard = React.useCallback(
    async (segId: number, force = false) => {
      if (!cardDraft) return
      const ep = currentEp
      const projectPath = project
      const target = storyboardSegments.find((segment) => segment.segment_id === segId)
      if (ep <= 0 || !target || !segmentMatchesChapter(target, ep)) {
        toast.error("当前章节没有这段分镜，无法保存分镜卡")
        return
      }
      // 冻结发起时的草稿：保存期间继续输入不能改变已发出的请求，也不能被旧响应清空。
      const draft = structuredClone(cardDraft)
      const draftKey = JSON.stringify(draft)
      const promptAtStart = editingPrompt[segId]
      const isFinal = storyboardSegments[storyboardSegments.length - 1]?.segment_id === segId
      const durationError = validateSegmentDurations(
        videoModelRule,
        draft.shots.map((shot) => shot.dur_sec),
        isFinal,
      )
      if (durationError) {
        toast.error(`无法保存分镜卡：${durationError}`)
        return
      }
      const request = beginSegmentMutation("card", projectPath, ep, segId)
      setSavingCard((prev) => ({ ...prev, [segId]: true }))
      setCardCastingErrors([])
      try {
        const res = await api.updateSegmentCard({
          ep,
          chapter: ep,
          segment_id: segId,
          summary_cn: draft.summary_cn,
          soundscape_cn: draft.soundscape_cn,
          music_cn: draft.music_cn,
          ...(draft.subjects && draft.subjects.length > 0
            ? { subjects: draft.subjects, frame_mode: draft.frame_mode }
            : {}),
          shots: draft.shots.map((sh) => ({
            no: sh.no,
            size: sh.size,
            move: sh.move,
            dur_sec: sh.dur_sec,
            action_cn: sh.action_cn,
            dialogue: parseDialogueText(sh.dialogue_text),
            ...(sh.cast_overrides !== undefined ? { cast_overrides: sh.cast_overrides } : {}),
          })),
          force_clear_override: force,
          project: projectPath,
        })
        if (!request.isCurrent()) return
        if (res.ok && res.segments && applySavedSegment(ep, segId, res)) {
          const draftUnchanged =
            editingCardSegRef.current === segId && JSON.stringify(cardDraftRef.current) === draftKey
          if (draftUnchanged) {
            editingCardSegRef.current = null
            cardDraftRef.current = null
            setEditingCardSeg(null)
            setCardDraft(null)
            setEditingPrompt((prev) => {
              if (prev[segId] !== promptAtStart) return prev
              const next = { ...prev }
              delete next[segId]
              return next
            })
          }
          setCardCastingErrors([])
          if (res.recompiled) {
            toast.success(`第 ${segId} 段分镜卡已保存，提示词已自动重新编译`)
          } else {
            toast.warning(res.message || `第 ${segId} 段草稿已保存；补齐出片字段与参考图后可编译`)
          }
        } else if (res.needs_override_clear) {
          if (editingCardSegRef.current === segId) setOverrideConfirmSegId(segId)
        } else {
          toast.error(res.error || "保存分镜卡失败")
        }
      } catch (err) {
        if (!request.isCurrent()) return
        const draftUnchanged =
          editingCardSegRef.current === segId && JSON.stringify(cardDraftRef.current) === draftKey
        if (err instanceof ApiError && err.body && typeof err.body === "object") {
          const detail = (err.body as Record<string, unknown>).detail
          if (detail && typeof detail === "object" && !Array.isArray(detail)) {
            const detailRec = detail as Record<string, unknown>
            const findings = Array.isArray(detailRec.findings)
              ? (detailRec.findings as CastingErrorFinding[])
              : []
            if (findings.length > 0 && draftUnchanged) {
              setCardCastingErrors(findings)
            } else if (typeof detailRec.message === "string" && draftUnchanged) {
              setCardCastingErrors([
                {
                  code: typeof detailRec.code === "string" ? detailRec.code : undefined,
                  message: detailRec.message,
                },
              ])
            }
          }
        }
        toast.error(`网络异常：${err instanceof Error ? err.message : String(err)}`)
      } finally {
        if (request.isCurrent()) {
          mutationAbortRef.current.delete(request.key)
          setSavingCard((prev) => {
            const next = { ...prev }
            delete next[segId]
            return next
          })
        }
      }
    },
    [beginSegmentMutation, applySavedSegment, cardDraft, currentEp, editingPrompt, project, storyboardSegments, videoModelRule],
  )

  const handleRegenerateSingleSegment = React.useCallback(
    async (segId: number) => {
      const ep = currentEp
      const projectPath = project
      const target = storyboardSegments.find((segment) => segment.segment_id === segId)
      if (ep <= 0 || !target || !segmentMatchesChapter(target, ep)) {
        toast.error("当前章节没有这段分镜，无法重新规划")
        return
      }
      setRegeneratingSeg((prev) => ({ ...prev, [segId]: true }))
      setSegmentThinking((prev) => ({
        ...prev,
        [segId]: { text: "", elapsedSec: 0, done: false },
      }))

      // 每段独立的 AbortController 与台账 job id：停止或切章时先失效本地流。
      segmentAbortRef.current[segId]?.abort()
      const controller = new AbortController()
      segmentAbortRef.current[segId] = controller
      segmentJobRef.current[segId] = ""
      const isOwner = () => segmentAbortRef.current[segId] === controller
      const isCurrent = () =>
        !controller.signal.aborted && isOwner() && isCurrentChapterScope(projectPath, ep)

      const timerId = window.setInterval(() => {
        if (!isCurrent()) return
        setSegmentThinking((prev) => {
          const current = prev[segId]
          if (!current || current.done) return prev
          return {
            ...prev,
            [segId]: { ...current, elapsedSec: current.elapsedSec + 1 },
          }
        })
      }, 1000)

      try {
        toast.info(`正在为第 ${segId} 段重新规划视听与提示词...`)
        let streamedPrompt = ""

        const res = await api.streamRegenerateSegment(
          {
            chapter: ep,
            segment_id: segId,
            project: projectPath,
          },
          (event, data) => {
            if (!isCurrent()) return
            if (event === "thinking" && typeof data?.text === "string") {
              setSegmentThinking((prev) => {
                const current = prev[segId] || { text: "", elapsedSec: 0, done: false }
                return {
                  ...prev,
                  [segId]: {
                    ...current,
                    text: current.text + data.text,
                  },
                }
              })
            } else if (event === "text" && typeof data?.text === "string") {
              streamedPrompt += data.text
              setEditingPrompt((prev) => ({
                ...prev,
                [segId]: streamedPrompt,
              }))
            }
          },
          controller.signal,
          (jobId) => {
            if (isCurrent()) segmentJobRef.current[segId] = jobId
          },
        )

        if (!isCurrent()) return
        if (res.ok && res.segments && responseMatchesChapter(res, ep)
          && res.segments.every((segment: H3SegmentPayload) => segmentMatchesChapter(segment, ep))) {
          setStoryboardSegments(res.segments)
          setSegmentThinking((prev) => {
            const current = prev[segId] || { text: "", elapsedSec: 0, done: false }
            return {
              ...prev,
              [segId]: { ...current, text: res.thinking || current.text, done: true },
            }
          })
          setEditingPrompt((prev) => {
            const next = { ...prev }
            delete next[segId]
            return next
          })
          if (res.recompiled) {
            toast.success(`第 ${segId} 段分镜与提示词已重新生成！`)
          } else {
            toast.warning(res.message || `第 ${segId} 段草稿已保存；补齐出片字段与参考图后可编译`)
          }
        } else {
          toast.error(res.error || "单段重新规划失败")
        }
      } catch (err) {
        if (!isOwner() || !isCurrentChapterScope(projectPath, ep)) return
        // 用户点「停止重出」会 abort 本地流：这是预期退出路径，不当作异常报错
        if (controller.signal.aborted) {
          toast.info(`第 ${segId} 段的重出已停止`)
        } else {
          toast.error(`请求异常：${err instanceof Error ? err.message : String(err)}`)
        }
      } finally {
        window.clearInterval(timerId)
        if (isOwner() && isCurrentChapterScope(projectPath, ep)) {
          delete segmentAbortRef.current[segId]
          delete segmentJobRef.current[segId]
          setRegeneratingSeg((prev) => ({ ...prev, [segId]: false }))
          setSegmentThinking((prev) => {
            const current = prev[segId]
            if (!current) return prev
            return { ...prev, [segId]: { ...current, done: true } }
          })
        }
      }
    },
    [currentEp, project, storyboardSegments, isCurrentChapterScope],
  )

  /** 停止单段重出：先取消后端台账 job（付费调用真正停下），再 abort 本地流收尾 */
  const handleStopSegmentRegenerate = React.useCallback((segId: number) => {
    const jobId = segmentJobRef.current[segId]
    if (jobId) {
      void api.cancelTask(jobId).catch(() => undefined)
    }
    segmentAbortRef.current[segId]?.abort()
  }, [])

  const handleRegenerateAllStoryboard = React.useCallback(
    (ep: number) => {
      setReconfirmRegenOpen(false)
      // 不再强制打开推演画布：分镜流式正文就是中文分镜卡草稿，与分段面板重复，
      // 留在分段工坊视图里看运行中提示条即可；想看推演用工具栏「查看推演」手动进。
      if (onStartStoryboard) {
        onStartStoryboard(ep)
      }
    },
    [onStartStoryboard],
  )


  const isCurrentChapterScriptRunning =
    (currentDetailChapter &&
      (runningChapter === currentEp ||
        runningChapter === currentDetailChapter.num ||
        getChapterStatus(currentDetailChapter) === "running")) ??
    false

  const isCurrentChapterAssetRunning = Boolean(
    currentDetailChapter &&
      assetRunningEp !== null &&
      (assetRunningEp === currentEp || assetRunningEp === currentDetailChapter.num),
  )

  const isCurrentChapterStoryboardRunning = Boolean(
    currentDetailChapter &&
      storyboardRunningEp !== null &&
      (storyboardRunningEp === currentEp || storyboardRunningEp === currentDetailChapter.num),
  )

  /** 当前钻取章的分镜落账状态（chapter / num 两种编号都认） */
  const currentStoryboardStatus =
    storyboardStatus?.[currentEp] ??
    (currentDetailChapter ? storyboardStatus?.[currentDetailChapter.num] : undefined)

  /** 剧本是否已落账（写成或失败）——决定「推演画布」还有没有内容可看 */
  const scriptResultSettled = (chapter: ChapterItem): boolean => {
    const status = getChapterStatus(chapter)
    return status === "done" || status === "failed"
  }

  /**
   * 画布展示判据（剧本 / 资产 / 分镜三个阶段同一口径）。
   *
   * 只有两种情况挂实时流式画布：
    * 1. 这一章在这一阶段确实正在跑——running 由状态机派生，停止 / 完成 / 失败都会
   *    随链级终态一起收回；
    * 2. 用户主动点「查看剧作推演 / 推理过程」（forceCanvasEp 命中当前章），且该阶段
   *    确实有落账结果可看，看完由头部「查看正文」退出。
   *
    * 被停止的那一章既没有 running 也没有结果，画布因此自动退回正常视图。
   * 判据收在这一处，各停止入口（章节按钮、底部总闸、任务中心）就不必各自记得清
   * forceCanvasEp——少清一处就是「点了停止还停在生成中的 UI」。
   */
  const showsCanvas = (
    mode: "script" | "asset" | "storyboard",
    isRunning: boolean,
    hasResult: boolean,
  ): boolean =>
    isRunning ||
    (forceCanvasEp !== null &&
      forceCanvasEp.mode === mode &&
      (forceCanvasEp.ep === currentEp || forceCanvasEp.ep === currentDetailChapter?.num) &&
      hasResult)

  // 打开剧本创作（正稿/原著）/ 资产提炼 / 视听分镜钻取详情；
  // 兼容旧入口 "source"（原「本章原著」tab）→ 剧本创作 tab 的原著视图
  const handleOpenDetail = React.useCallback(
    (chapter: ChapterItem, tab: DetailTabInput = "script") => {
      onSelectChapter(chapter.num)
      commitDetail(
        {
          chapter: chapter.num,
          tab: tab === "source" ? "script" : tab,
          view: tab === "source" ? "source" : DEFAULT_SCRIPT_VIEW,
        },
        "push",
      )
      if (tab !== "source" && onViewScript) {
        onViewScript(chapterNumberOf(chapter))
      }
    },
    [chapterNumberOf, commitDetail, onSelectChapter, onViewScript],
  )

  /** j/k 相邻章：索引以 chapters 为准，找不到邻章就原地不动（不做环绕，避免「从末章跳回首章」的错觉） */
  const jumpAdjacentChapter = React.useCallback(
    (delta: number) => {
      if (!currentDetailChapter) return
      const index = chapters.findIndex((chapter) => chapter.num === currentDetailChapter.num)
      const target = index < 0 ? undefined : chapters[index + delta]
      if (!target) return
      const tab = detailTab === "script" && detailView === "source" ? "source" : detailTab
      handleOpenDetail(target, tab)
    },
    [chapters, currentDetailChapter, detailTab, detailView, handleOpenDetail],
  )

  /**
   * 键盘地图（方案 P1 键盘层）：1/2/3 切阶段、j/k 切相邻章。
   * 输入框、文本域、contentEditable 里一律不劫持——搜索与分镜卡编辑优先。
   */
  React.useEffect(() => {
    if (!currentDetailChapter) return
    const handler = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return
      const el = event.target as HTMLElement | null
      const tag = el?.tagName?.toLowerCase()
      if (tag === "input" || tag === "textarea" || el?.isContentEditable) return
      if (event.key === "1") {
        event.preventDefault()
        setDetailTab("script")
      } else if (event.key === "2") {
        event.preventDefault()
        setDetailTab("assets")
      } else if (event.key === "3") {
        event.preventDefault()
        setDetailTab("storyboard")
      } else if (event.key.toLowerCase() === "j") {
        event.preventDefault()
        jumpAdjacentChapter(1)
      } else if (event.key.toLowerCase() === "k") {
        event.preventDefault()
        jumpAdjacentChapter(-1)
      }
    }
    window.addEventListener("keydown", handler)
    return () => window.removeEventListener("keydown", handler)
  }, [currentDetailChapter, jumpAdjacentChapter])

  // 异步获取当前钻取章节的原著全文（原著视图与对照视图都依赖）
  React.useEffect(() => {
    if (!currentDetailChapter || detailTab !== "script" || detailView === "script") return
    const num = currentDetailChapter.num
    if (sourceCache[num]) return

    let cancelled = false
    setSourceLoading(true)
    api
      .getNovelSource(project, num)
      .then((res: any) => {
        if (cancelled) return
        const hit = res.chapters?.find((item: any) => item.no === num)
        const text = hit?.text || (res as any).text || currentDetailChapter.excerpt || ""
        setSourceCache((prev) => ({ ...prev, [num]: text }))
      })
      .catch(() => {
        if (cancelled) return
        setSourceCache((prev) => ({
          ...prev,
          [num]: currentDetailChapter.excerpt || "",
        }))
      })
      .finally(() => {
        if (!cancelled) setSourceLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [currentDetailChapter, detailTab, detailView, project, sourceCache])

  // 异步获取当前钻取章的剧本正稿（剧本正稿/对照、资产与分镜阶段皆按需预载；纯原著阅读不拉剧本）
  React.useEffect(() => {
    if (
      !currentDetailChapter ||
      (detailTab === "script" && detailView === "source") ||
      currentEp <= 0
    )
      return
    const ep = currentEp
    if (scriptCache[ep]) return

    let cancelled = false
    setScriptLoadFailedEp(null)
    api
      .getEpisodeScript(project, ep)
      .then((singleRes) => {
        if (cancelled) return
        if (singleRes?.script_content) {
          setScriptCache((prev) => ({ ...prev, [ep]: singleRes.script_content }))
        }
      })
      .catch(() => {
        if (!cancelled) setScriptLoadFailedEp(ep)
      })

    return () => {
      cancelled = true
    }
  }, [currentDetailChapter, currentEp, detailTab, detailView, project, scriptCache])

  // 异步获取当前章资产列表（当进入资产页签或外部有资产时）
  const [localAssets, setLocalAssets] = React.useState<
    Record<number, Array<AssetListItem | { name: string; kind?: string; role?: string; purpose?: string }>>
  >({})
  const [assetsLoading, setAssetsLoading] = React.useState(false)

  const refreshLocalAssets = React.useCallback(
    async (ep: number, showLoading = false) => {
      if (showLoading) setAssetsLoading(true)
      try {
        const res = await api.getAssetList(project, ep)
        if (res && Array.isArray(res.items)) {
          setLocalAssets((prev) => ({ ...prev, [ep]: res.items as unknown as AssetListItem[] }))
        }
      } catch {
        // ignore
      } finally {
        if (showLoading) setAssetsLoading(false)
      }
    },
    [project],
  )

  /**
   * 资产阶段「出图 / 上传成功后刷新」的唯一口径：
   * 同时刷新面板本地清单与上层资产缓存，卡片和右检查器共用同一份，不再各自抄一遍。
   */
  const refreshAssetStage = React.useCallback(() => {
    void refreshLocalAssets(currentEp, false)
    onRefreshAssetList?.(currentEp)
  }, [currentEp, onRefreshAssetList, refreshLocalAssets])

  /**
   * 分镜段首/尾帧上传（first_last 供给闭环）：
   * Fail-Before-Spend——解析不到段内唯一主体 look 时不发请求；媒体落库后
   * 刷新资产缓存与分镜段（提交一的 asset_deps 判鲜会让本章提示词自动待重编）。
   */
  const handleUploadSegmentFrame = React.useCallback(
    async (segId: number, kind: "first_frame" | "last_frame", file: File) => {
      if (!file || !currentEp) return
      const target = storyboardSegments.find((segment) => segment.segment_id === segId)
      if (!target || !segmentMatchesChapter(target, currentEp)) {
        toast.error("当前章节没有这段分镜，无法上传首尾帧")
        return
      }
      const subjectLookUids = (target.subjects ?? [])
        .map((subject) => subject.look_uid || "")
        .filter(Boolean)
      if (subjectLookUids.length !== 1) {
        toast.error("本段主体没有唯一的已选造型 (look_uid)，先在分镜卡里确认默认造型再上传首尾帧")
        return
      }
      const lookUid = subjectLookUids[0]
      try {
        toast.info(`正在上传第 ${segId} 段${kind === "first_frame" ? "首帧" : "尾帧"}...`)
        await api.uploadAssetMedia(project, {
          file,
          lookUid,
          role: kind,
          frameKey: { chapter: currentEp, segment: segId, kind },
        })
        toast.success(`第 ${currentEp} 章第 ${segId} 段${kind === "first_frame" ? "首帧" : "尾帧"}已上传`)
        refreshAssetStage()
        void loadSegments(currentEp)
      } catch (err: unknown) {
        toast.error(err instanceof Error ? err.message : "首尾帧上传异常")
      }
    },
    [currentEp, project, storyboardSegments, refreshAssetStage, loadSegments]
  )

  // 每次进入资产 tab 时使用 SWR 策略：有缓存先渲染，静默拉取最新提示词与资产覆盖
  React.useEffect(() => {
    if (!currentDetailChapter || detailTab !== "assets" || currentEp <= 0) return
    const ep = currentEp
    const hasCached = Boolean(localAssets[ep] && localAssets[ep].length > 0)
    void refreshLocalAssets(ep, !hasCached)
  }, [currentDetailChapter, detailTab, refreshLocalAssets])

  // 监听当前章资产提取状态，提取完成后立即拉取最新提示词与资产清单
  const prevAssetRunningRef = React.useRef(isCurrentChapterAssetRunning)
  React.useEffect(() => {
    if (prevAssetRunningRef.current && !isCurrentChapterAssetRunning) {
      void refreshLocalAssets(currentEp, false)
      onRefreshAssetList?.(currentEp)
    }
    prevAssetRunningRef.current = isCurrentChapterAssetRunning
  }, [isCurrentChapterAssetRunning, currentEp, refreshLocalAssets, onRefreshAssetList])

  /**
   * 分镜章级摘要：任何阶段都提前拉 `/storyboard/view`，检查器与阶段门禁不必等进入分镜 tab。
   * 页面显示仍以 storyboardView.chapter === 当前章 为判据，切章瞬间不会串章。
   */
  React.useEffect(() => {
    if (!project || currentEp <= 0) {
      setStoryboardView(null)
      setStoryboardLoading(false)
      setStoryboardSettled(false)
      return
    }
    let alive = true
    const seq = storyboardViewSeqRef.current + 1
    storyboardViewSeqRef.current = seq
    setStoryboardLoading(true)
    setStoryboardSettled(false)
    api.getStoryboardView(currentEp, project)
      .then((view) => {
        if (!alive || storyboardViewSeqRef.current !== seq) return
        if (view?.ok && responseMatchesChapter(view, currentEp)) setStoryboardView(view)
      })
      .catch(() => {
        // 视图失败不阻塞页面：已有缓存/剧本解析仍可显示，状态由预检兜底。
      })
      .finally(() => {
        if (!alive || storyboardViewSeqRef.current !== seq) return
        setStoryboardLoading(false)
        setStoryboardSettled(true)
      })
    return () => { alive = false }
  }, [detailTab, project, currentEp, promptPreflight?.[currentEp], storyboardStatus?.[currentEp]])

  /**
   * 编辑即编译：进入分镜 tab、模型/剧本发生变化后，只要严格预检真的能编译，
   * 就自动 ensure 一次。没有缺项、没有模型、正在补全/出分镜时一律不触发。
   * 同一组输入只尝试一次，避免 effect 循环；失败后没有手动编译入口，
   * 恢复路径是离开分镜 tab 再回来——离开时清掉去重键，回来重试一次。
   */
  React.useEffect(() => {
    if (detailTab === "storyboard") return
    // 离开 tab 清键（用户动作驱动，不会形成渲染循环）：下次进入时 ensure 可再试一次
    autoCompileKeyRef.current = null
  }, [detailTab])
  React.useEffect(() => {
    if (detailTab !== "storyboard" || !onEnsurePrompts) return
    if (!storyboardView || storyboardView.chapter !== currentEp) return
    if (!storyboardView.can_compile || storyboardView.prompts_status === "ok") return
    if (promptBusy[currentEp] === true || isCurrentChapterStoryboardRunning) return
    const key = [
      project || "",
      currentEp,
      storyboardView.script?.mtime || "",
      storyboardView.artifacts?.storyboard?.mtime || "",
      storyboardView.prompts_status,
    ].join("|")
    if (autoCompileKeyRef.current === key) return
    autoCompileKeyRef.current = key
    onEnsurePrompts(currentEp)
  }, [
    detailTab,
    project,
    currentEp,
    storyboardView,
    promptBusy,
    isCurrentChapterStoryboardRunning,
    onEnsurePrompts,
  ])

  // 当前钻取章的文本提取：只认当前章号，编号恒等式下不引入别名
  const activeScriptText = React.useMemo(() => {
    if (!currentDetailChapter || currentEp <= 0) return ""
    const ep = currentEp
    return scriptCache[ep] || ""
  }, [currentDetailChapter, currentEp, scriptCache])

  const activeSourceText = React.useMemo(() => {
    if (!currentDetailChapter) return ""
    const num = currentDetailChapter.num
    return sourceCache[num] || currentDetailChapter.excerpt || ""
  }, [currentDetailChapter, sourceCache])

  // 当前钻取章的映射（undefined=未拉取，null=拉取失败或无映射）
  const scriptSourceMap = React.useMemo(() => {
    if (!currentDetailChapter || currentEp <= 0) return null
    return sourceMapCache[currentEp] ?? null
  }, [currentDetailChapter, currentEp, sourceMapCache])

  /**
   * 场景↔原文段落映射（GET /api/script/source-map）：只读确定性接口，锚点=
   * 保真清单逐字出处 + 台词行逐字命中。对照视图联动（高亮/跳转）的数据源。
   * 旧的「两栏 scrollTop 比例镜像同步」已删除——比例映射内容错位、镜像回写
   * 的 scroll 事件在锁释放后才到达触发反向镜像，是对照视图滑动抖动的根因；
   * 联动改由 ScriptCompareView 的活动段模型承担。
   */
  const sourceMapFetchedWithRef = React.useRef<Record<number, string>>({})
  React.useEffect(() => {
    if (!currentDetailChapter || detailTab !== "script" || detailView !== "compare") return
    if (!activeScriptText) return // 剧本没落地就没有场景可映射
    const ep = currentEp
    // 同一章重新生成剧本后原文映射会变：剧本文本与上次拉取时不一致就必须重拉
    const cached = sourceMapCache[ep]
    const fetchedWith = sourceMapFetchedWithRef.current[ep]
    if (cached !== undefined && fetchedWith === activeScriptText) return

    let cancelled = false
    api
      .getScriptSourceMap(project, ep)
      .then((res) => {
        if (cancelled) return
        sourceMapFetchedWithRef.current[ep] = activeScriptText
        setSourceMapCache((prev) => ({ ...prev, [ep]: res ?? null }))
      })
      .catch(() => {
        if (cancelled) return
        // 失败也记 revision：与 scriptCache 同策略不自动重试，避免每次渲染重拉
        sourceMapFetchedWithRef.current[ep] = activeScriptText
        setSourceMapCache((prev) => ({ ...prev, [ep]: null }))
      })

    return () => {
      cancelled = true
    }
  }, [currentDetailChapter, detailTab, detailView, currentEp, activeScriptText, project, sourceMapCache])

  // 剧本正稿结构统计（场景数 / 出场角色数），供内容头元信息展示
  const scriptStats = React.useMemo(() => {
    if (!activeScriptText) return { chars: 0, scenes: 0, roles: 0 }
    const blocks = parseScriptBlocks(activeScriptText)
    const roleNames = new Set(
      blocks.filter((b) => b.kind === "dialogue").map((b) => (b.kind === "dialogue" ? b.name : "")),
    )
    return {
      chars: activeScriptText.length,
      scenes: blocks.filter((b) => b.kind === "scene").length,
      roles: roleNames.size,
    }
  }, [activeScriptText])

  // 同步外部 assetLists 到 localAssets，保证钻取面板状态保持最新
  React.useEffect(() => {
    if (assetLists?.[currentEp]?.items) {
      setLocalAssets((prev) => ({
        ...prev,
        [currentEp]: (assetLists[currentEp].items || []) as Array<
          AssetListItem | { name: string; kind?: string; role?: string; purpose?: string }
        >,
      }))
    }
  }, [assetLists, currentEp])

  // 当前钻取章的资产条目提取与分类
  const activeAssetItems = React.useMemo(() => {
    if (localAssets[currentEp] && localAssets[currentEp].length > 0) {
      return localAssets[currentEp]
    }
    const fromProp = assetLists?.[currentEp]?.items
    if (fromProp && fromProp.length > 0) return fromProp
    return []
  }, [assetLists, currentEp, localAssets])

  // 当前钻取章的视听分镜逐镜解析
  const parsedStoryboardShots = React.useMemo(() => {
    return parseScriptStoryboardShots(activeScriptText)
  }, [activeScriptText])

  const effectiveShots = React.useMemo(() => {
    if (storyboardView?.chapter === currentEp && storyboardView.display?.shots?.length) {
      return storyboardView.display.shots
    }
    if (parsedStoryboardShots.length > 0) return parsedStoryboardShots
    const fromProps = storyboardShots?.[currentEp]
    if (fromProps && fromProps.length > 0) {
      return fromProps.map((s, idx) => ({
        index: idx + 1,
        heading: `【镜 ${idx + 1}】`,
        size: "中景",
        movement: "固定",
        duration: "4s",
        scene: "",
        action: s,
        lines: [],
        raw: s,
      }))
    }
    return []
  }, [storyboardView, currentEp, parsedStoryboardShots, storyboardShots])

  /** 提示词徽标：普通 promptBusy 就是自动生成在跑。 */
  const promptBadge = React.useMemo(() => {
    if (promptBusy[currentEp] === true) {
      return { label: "正在生成出片提示词…", tone: "muted" as const }
    }
    return promptStateLabel(promptStatus[currentEp] ?? "missing", promptPreflight[currentEp])
  }, [promptBusy, currentEp, promptStatus, promptPreflight])

  /**
   * 失活的精确落点：按段统计 prompt_state=stale 的段数。
   * 原来工具栏只挂一条「分镜已变更，需刷新提示词」的全局红徽标，用户看完不知道该动哪一段；
   * 现在改成「N/M 段待重编」的去向汇总，具体哪一段失活由段卡头部角标回答（P3）。
   */
  const staleSegments = React.useMemo(
    () => storyboardSegments.filter((seg) => seg.prompt_state === "stale"),
    [storyboardSegments],
  )

  // 聚焦段的选中值跟随数据：换章/重新生成后旧 id 可能不存在，回落到第一段
  React.useEffect(() => {
    if (storyboardSegments.length === 0) {
      setFocusSegmentId(null)
      return
    }
    setFocusSegmentId((prev) =>
      prev !== null && storyboardSegments.some((seg) => seg.segment_id === prev)
        ? prev
        : storyboardSegments[0].segment_id,
    )
  }, [storyboardSegments])

  const focusedSegment = React.useMemo(
    () => storyboardSegments.find((seg) => seg.segment_id === focusSegmentId) ?? storyboardSegments[0] ?? null,
    [storyboardSegments, focusSegmentId],
  )
  const dockSegment = focusedSegment
  const dockJob = dockSegment
    ? videoJobs[videoJobKey(dockSegment.chapter || currentEp, dockSegment.segment_id)]
    : undefined
  const dockStatusLabel =
    dockJob?.status === "submitting"
      ? "提交中"
      : dockJob?.status === "queued"
        ? "排队中"
        : dockSegment?.video_url
          ? "成片已回填"
          : "待出片"
  /** 右检查器：选中段的编译产物 / 绑定素材 / 提示词（与画布共用同一份状态） */
  const inspectorIsSeedance = promptTrackOf(videoModel) === "seedance"
  const inspectorBasePrompt = focusedSegment
    ? inspectorIsSeedance && focusedSegment.seedance_prompt
      ? focusedSegment.seedance_prompt
      : focusedSegment.full_prompt
    : ""
  const inspectorPrompt = focusedSegment
    ? editingPrompt[focusedSegment.segment_id] !== undefined
      ? editingPrompt[focusedSegment.segment_id]
      : inspectorBasePrompt
    : ""
  const inspectorPromptCopied = focusedSegment
    ? (inspectorIsSeedance ? copiedSeedance : copiedSegment) === focusedSegment.segment_id
    : false
  const inspectorPromptSaving = focusedSegment
    ? savingPrompt[focusedSegment.segment_id] === true
    : false

  /**
   * 检查器只承载「选中对象详情」：分镜阶段有段即有焦点段，资产阶段选中资产才展开，
   * 让「提示词」这一阶段核心产物默认可见；用户显式关过就不再抢回来。
   * 剧本页没有详情对象（detailTab === "script" 时 inspectorNode 返回 null），天然不加载。
   */
  React.useEffect(() => {
    if (inspectorDismissedRef.current) return
    const hasContent =
      detailTab === "storyboard"
        ? storyboardSegments.length > 0
        : detailTab === "assets"
          ? Boolean(selectedAssetCode)
          : false
    if (!hasContent) return
    setInspectorOpen(true)
  }, [detailTab, storyboardSegments.length, selectedAssetCode, setInspectorOpen])

  /** 连片预演清单：字幕优先首句台词，其次动作描述，最后段概要 */
  const [reelOpen, setReelOpen] = React.useState(false)
  const reelSegments = React.useMemo(
    () =>
      storyboardSegments.map((seg) => {
        const firstShot = seg.shots?.[0]
        const dialogue = typeof firstShot?.dialogue === "string" ? firstShot.dialogue : ""
        const description = typeof firstShot?.description === "string" ? firstShot.description : ""
        return {
          segment_id: seg.segment_id,
          duration_sec: seg.duration_sec,
          video_url: seg.video_url,
          summary: seg.summary,
          subtitle: dialogue || description || seg.summary,
          prompt_state: seg.prompt_state,
        }
      }),
    [storyboardSegments],
  )

  /** 批量出片：只把「未出片且提示词已编译」的段放进默认清单，stale 段禁勾并注明原因 */
  const [videoBatchOpen, setVideoBatchOpen] = React.useState(false)
  const [videoBatchBusy, setVideoBatchBusy] = React.useState(false)
  const videoBatchCandidates = React.useMemo(
    () =>
      storyboardSegments.map((seg) => ({
        segmentId: seg.segment_id,
        durationLabel: seg.duration_label || `${seg.duration_sec}s`,
        modelLabel: videoModelLabel,
        promptState: seg.prompt_state,
        hasVideo: Boolean(seg.video_url),
        staleReason: seg.prompt_note,
      })),
    [storyboardSegments, videoModelLabel],
  )
  const videoBatchSelectableCount = storyboardSegments.filter(
    (seg) => !seg.video_url && seg.prompt_state !== "stale",
  ).length

  /** 确认后按段号顺序逐段提交：单段失败只影响该段，不整批回滚（与预检清单文案一致） */
  const handleConfirmVideoBatch = React.useCallback(
    async (segmentIds: number[]) => {
      setVideoBatchBusy(true)
      try {
        for (const segmentId of segmentIds) {
          const target = storyboardSegments.find((seg) => seg.segment_id === segmentId)
          if (!target) continue
          await generateSegmentVideo(target, promptTrackOf(videoModel))
        }
      } finally {
        setVideoBatchBusy(false)
        setVideoBatchOpen(false)
      }
    },
    [storyboardSegments, generateSegmentVideo, inspectorIsSeedance],
  )

  /** 检查器用到的资产口径：与资产卡一致（有图=已出图；提示词就绪=有母图提示词且非基线）。
   *  清单总数在未拉取明细时回退到 `assetCountForEp`，但出图/提示词就绪保持 unknown——不拿 0 冒充缺口。 */
  const inspectorAssets = React.useMemo(() => {
    let ready = 0
    let promptsReady = 0
    for (const item of activeAssetItems as AssetListItem[]) {
      if (item.has_image || item.image_url) ready++
      if (item.has_prompt && !item.prompt_baseline) promptsReady++
    }
    const loaded = activeAssetItems.length > 0
    return {
      total: activeAssetItems.length || assetCountForEp?.(currentEp) || 0,
      ready,
      promptsReady,
      loaded,
    }
  }, [activeAssetItems, assetCountForEp, currentEp])

  /** 资产页头：角色/场景/道具分组口径，和资产卡的 kind 过滤器同源 */
  const assetKindCounts = React.useMemo(() => {
    const counts = { character: 0, scene: 0, prop: 0 }
    for (const item of activeAssetItems as AssetListItem[]) {
      if (item.kind === "character" || item.kind === "group") counts.character++
      else if (item.kind === "scene") counts.scene++
      else if (item.kind === "prop") counts.prop++
    }
    return counts
  }, [activeAssetItems])

  /** 右检查器的选中资产：默认第一项，点卡片切换；章内资产未加载时为空 */
  const selectedAsset = React.useMemo(() => {
    const list = activeAssetItems as AssetListItem[]
    if (!list.length) return null
    return list.find((item) => item.code === selectedAssetCode) ?? list[0]
  }, [activeAssetItems, selectedAssetCode])

  // 换章后回到默认第一项，避免检查器停留在上一章的资产
  React.useEffect(() => {
    setSelectedAssetCode(null)
  }, [currentEp])

  /**
   * 资产阶段动作：画布卡片与右检查器共享同一份「生成中」状态与付费预检逻辑。
   * 检查器此前只做展示（回调没接），真实页面看不到出图入口；共用这份 Hook 后，
   * 卡片上转圈的资产在检查器里也同步显示「生成中…」，且不存在第二套付费逻辑。
   */
  const assetCanRun = !disabled && runningChapter === null && !isCurrentChapterAssetRunning
  const assetMediaActions = useAssetMediaActions({
    project,
    canRun: assetCanRun,
    identities: assetLists?.[currentEp]?.identities,
    looks: assetLists?.[currentEp]?.looks,
    onRefresh: refreshAssetStage,
  })

  /** 本章门禁：全部由真实数据算；未拉取（unknown）一律不算通过，避免报假绿灯 */
  const inspectorGates = React.useMemo(() => {
    const scriptDone = currentDetailChapter ? getChapterStatus(currentDetailChapter) === "done" : false
    const scriptChars = scriptStats.chars || currentDetailChapter?.chars || 0
    const assetsLoaded = inspectorAssets.loaded !== false
    const promptsOk =
      assetsLoaded && inspectorAssets.total > 0 && inspectorAssets.promptsReady >= inspectorAssets.total
    const imagesOk = assetsLoaded && inspectorAssets.total > 0 && inspectorAssets.ready >= inspectorAssets.total
    const promptsCompiled = storyboardSegments.length > 0 && staleSegments.length === 0
    return [
      {
        label: "剧本正稿",
        value: scriptDone ? (scriptChars > 0 ? `${scriptChars.toLocaleString()} 字` : "已生成") : "未生成",
        ok: scriptDone,
      },
      {
        label: "资产提示词",
        value: inspectorAssets.total > 0 ? `${inspectorAssets.promptsReady}/${inspectorAssets.total}` : "—",
        ok: promptsOk,
      },
      {
        label: "参考图",
        value: inspectorAssets.total > 0 ? `${inspectorAssets.ready}/${inspectorAssets.total}` : "—",
        ok: imagesOk,
      },
      {
        label: "分镜提示词",
        value:
          storyboardSegments.length > 0
            ? `${storyboardSegments.length} 段 · ${staleSegments.length} 待重编`
            : "未规划",
        ok: promptsCompiled,
      },
    ]
  }, [currentDetailChapter, inspectorAssets, scriptStats, staleSegments, storyboardSegments])

  /** 顶栏步进器的唯一数据来源：面板把当前章三阶段真实计数上报，顶栏不自己猜。
   *  上报对象必须只在「值」变化时换引用：父级每次渲染都可能带来新的回调/派生对象，
   *  若把对象或函数身份写进依赖，effect 会在每轮渲染后再 setState 一次，形成
   *  「上报 → 外壳重渲染 → 父级新引用 → 再上报」的重渲染环（实测空闲 2s 63 次 commit）。
   *  所以这里先把依赖收敛为原始值，再产出稳定的 payload。 */
  const stageMetaPayload = React.useMemo<DetailStageMeta | null>(() => {
    if (!currentDetailChapter || currentEp <= 0) return null
    const scriptDone = getChapterStatus(currentDetailChapter) === "done"
    return {
      chapter: currentEp,
      title: currentDetailChapter.title || "",
      total: chapters.length,
      index: Math.max(1, chapters.findIndex((chapter) => chapter.num === currentDetailChapter.num) + 1),
      deliveryCount: deliveryCount ?? 0,
      script: { done: scriptDone, chars: scriptStats.chars || currentDetailChapter.chars || 0 },
      assets: { count: inspectorAssets.total, ready: inspectorAssets.ready },
      storyboard: { segments: storyboardSegments.length, stale: staleSegments.length },
    }
  }, [
    chapters,
    currentDetailChapter,
    currentEp,
    deliveryCount,
    getChapterStatus,
    inspectorAssets.total,
    inspectorAssets.ready,
    scriptStats.chars,
    staleSegments.length,
    storyboardSegments.length,
  ])

  React.useEffect(() => {
    onStageMetaChange?.(stageMetaPayload)
  }, [onStageMetaChange, stageMetaPayload])

  /* ---- 三个阶段画布的唯一展示判据：头部工具栏与内容区共用，口径不会走偏 ---- */
  const canvasScriptShown = showsCanvas(
    "script",
    isCurrentChapterScriptRunning,
    currentDetailChapter ? scriptResultSettled(currentDetailChapter) : false,
  )
  const canvasAssetShown = showsCanvas(
    "asset",
    isCurrentChapterAssetRunning,
    hasAssetsForEp?.(currentEp) === true || activeAssetItems.length > 0,
  )
  const canvasStoryboardShown = showsCanvas(
    "storyboard",
    // 分镜阶段运行中不自动接管内容区：流式正文=中文分镜卡草稿，与分段面板重复。
    // 画布只剩手动入口（工具栏「查看推演」），生成中/生成后均可看，运行中传进第三参放行。
    false,
    isCurrentChapterStoryboardRunning ||
      currentStoryboardStatus === "done" ||
      currentStoryboardStatus === "failed" ||
      effectiveShots.length > 0,
  )

  // 剧本阅读进度：Radix ScrollArea 的 viewport 不冒泡 scroll，直接挂原生监听
  React.useEffect(() => {
    if (detailTab !== "script" || detailView !== "script" || canvasScriptShown) {
      setScriptReadPct(0)
      return
    }
    const root = scriptScrollRef.current
    const viewport = root?.querySelector('[data-slot="scroll-area-viewport"]') as HTMLElement | null
    if (!viewport) return
    const onScroll = () => {
      const max = viewport.scrollHeight - viewport.clientHeight
      setScriptReadPct(max > 0 ? (viewport.scrollTop / max) * 100 : 0)
    }
    onScroll()
    viewport.addEventListener("scroll", onScroll, { passive: true })
    return () => viewport.removeEventListener("scroll", onScroll)
  }, [detailTab, detailView, canvasScriptShown, activeScriptText, currentEp])

  // 复制原著与剧本与分镜
  const handleCopySource = React.useCallback(() => {
    if (!activeSourceText) return
    void navigator.clipboard.writeText(activeSourceText)
    setCopiedSource(true)
    setTimeout(() => setCopiedSource(false), 2000)
  }, [activeSourceText])

  const handleCopyScript = React.useCallback(() => {
    if (!activeScriptText) return
    void navigator.clipboard.writeText(activeScriptText)
    setCopiedScript(true)
    setTimeout(() => setCopiedScript(false), 2000)
  }, [activeScriptText])

  /**
   * 画布的一键重试只在「非运行中且当前章剧本确为 failed」时挂出：
   * 门禁留在这里（编排层），画布本身不判断状态。
   */
  const canvasRetryScript: (() => void) | undefined =
    currentDetailChapter &&
    !isCurrentChapterScriptRunning &&
    scriptStatus[currentEp] === "failed"
      ? onRetryScript
      : undefined

  /* ---- 详情视图复用片段：剧本阶段空态（StageEmpty 统一出口）与分镜菜单可见性 ---- */
  const scriptPendingEmpty = (
    <StageEmpty
      icon={Film}
      title={chapterUnmapped ? "本章未进入章节计划" : `本章剧本尚未生成（第 ${currentEp} 章）`}
      description={
        chapterUnmapped
          ? "请先点「按章生成」产出包含本章的章节计划，再回来生成剧本。"
          : `点击下方按钮，AI 将根据本章《${currentDetailChapter?.title ?? ""}》（约 ${
              currentDetailChapter?.chars?.toLocaleString() ?? 0
            } 字）自动提炼戏剧冲突、人物对话，并输出第 ${currentEp} 章标准化短剧正稿。`
      }
      action={{
        label: chapterUnmapped ? "请先完成按章生成" : "开始生成本章剧本",
        disabled: disabled || runningChapter !== null || chapterUnmapped,
        disabledReason: chapterUnmapped
          ? "本章尚未进入章节计划，先完成按章生成"
          : undefined,
        onClick: () => {
          if (!currentDetailChapter) return
          setDetailTab("script")
          setDetailView("script")
          onStartChapter(currentDetailChapter, false)
        },
      }}
    />
  )

  const scriptMissingEmpty = (
    <StageEmpty
      icon={Film}
      title="未能读取到本章剧本正稿文件"
      description="剧本文件可能已被移动或尚未落盘；重新生成一次即可恢复，不影响原著正文与资产。"
      action={{
        label: "重新生成剧本",
        onClick: () => {
          if (!currentDetailChapter) return
          setDetailTab("script")
          setDetailView("script")
          onStartChapter(currentDetailChapter, true)
        },
      }}
    />
  )

  // 生成失败是错误态而非空态：保留 destructive 语义色，不走通用空态组件
  const scriptFailedEmpty = (
    <div className="flex h-full min-h-0 flex-1 flex-col items-center justify-center gap-3 p-8 text-center bg-destructive/5">
      <div className="bg-destructive/10 text-destructive flex size-12 items-center justify-center rounded-full mb-1">
        <AlertCircle className="size-6" />
      </div>
      <h3 className="text-ui-body font-semibold text-foreground">
        第 {currentEp} 章剧本生成未完成
      </h3>
      <p className="text-ui-label text-muted-foreground max-w-md">
        生成过程中未通过前置检查或模型连接超时。您可以点击下方按钮重新发起生成，章节原著正文与已解析章节不受影响。
      </p>
      <Button
        size="sm"
        disabled={disabled || runningChapter !== null || !currentDetailChapter}
        onClick={() => {
          if (!currentDetailChapter) return
          setDetailTab("script")
          setDetailView("script")
          onStartChapter(currentDetailChapter, true)
        }}
        className="mt-2"
      >
        <RotateCcw className="mr-1.5 size-3.5" />
        重新生成第 {currentEp} 章剧本
      </Button>
    </div>
  )

  // 章节列表页已下线：已有章节但没有选中章时不再渲染全章表格。
  // 空项目仍走上方上传空态；无效章号由 NovelFlowPage 自动落到有效章。
  // 旧「章节表格模式（Master Table View）」整段（搜索/状态筛选/分页/单选表）
  // 在下面这个守卫成立时永远不可达，已连同其死状态与死 import 一并删除。
  if (chapters.length > 0 && !currentDetailChapter) return null

  /**
   * 检查器只承载「选中对象详情」，一份 props、两种容器复用：≥1280 常驻右栏，<1280 侧滑抽屉。
   * 没有选中对象（含剧本页）返回 null，不渲染空栏；概览面板已删除，阶段切换由顶栏承接。
   */
  const inspectorHasDetail =
    (detailTab === "storyboard" && Boolean(focusedSegment)) ||
    (detailTab === "assets" && Boolean(selectedAsset))
  const inspectorNode = (variant: "docked" | "drawer") =>
    inspectorHasDetail ? (
    <WorkbenchInspector
      variant={variant}
      heading={
        detailTab === "storyboard" && focusedSegment
          ? `分镜 · 段 ${focusedSegment.segment_id} 提示词`
          : detailTab === "assets" && selectedAsset
            ? `资产 · ${selectedAsset.name}`
            : undefined
      }
      detail={
        detailTab === "storyboard" && focusedSegment ? (
          <div className="flex min-h-0 flex-1 flex-col">
            {regeneratingSeg[focusedSegment.segment_id] === true ? (
              <div className="border-border/60 flex items-center justify-between gap-2 border-b px-3 py-2">
                <span className="text-ui-label text-muted-foreground min-w-0 truncate">
                  第 {focusedSegment.segment_id} 段正在重新规划…
                </span>
                <Button
                  size="xs"
                  variant="outline"
                  className="gap-1 shadow-2xs"
                  onClick={() => handleStopSegmentRegenerate(focusedSegment.segment_id)}
                >
                  <Square className="size-3" />
                  停止重出
                </Button>
              </div>
            ) : null}
            <StoryboardSegmentInspector
              key={focusedSegment.segment_id}
              segment={focusedSegment}
            ratio={projectFormat.ratio}
            resolution={projectFormat.resolution}
            prompt={inspectorPrompt}
            basePrompt={inspectorBasePrompt}
            isSaving={inspectorPromptSaving}
            isCopied={inspectorPromptCopied}
            isRegenerating={regeneratingSeg[focusedSegment.segment_id] === true}
            thinkingText={segmentThinking[focusedSegment.segment_id]?.text}
            thinkingElapsedSec={segmentThinking[focusedSegment.segment_id]?.elapsedSec}
            generatedAt={storyboardView?.artifacts?.storyboard?.generated_at}
            model={storyboardView?.artifacts?.storyboard?.model}
            chapterStale={storyboardView?.stale}
            running={isCurrentChapterStoryboardRunning}
            modelLabel={videoModelLabel}
            isGenerating={dockJob?.status === "submitting" || dockJob?.status === "queued"}
            canGenerate={!disabled && dockSegment?.prompt_state !== "stale"}
            missingAssetCount={(focusedSegment.ref_images ?? []).filter((ref) => !ref.image_url).length}
            onPromptChange={(value) =>
              setEditingPrompt((prev) => ({ ...prev, [focusedSegment.segment_id]: value }))
            }
            onSavePrompt={() => void handleSaveSegmentPrompt(focusedSegment.segment_id, inspectorPrompt)}
            onCopyPrompt={() =>
              void (inspectorIsSeedance
                ? copySeedancePrompt(focusedSegment)
                : copySegmentPrompt(focusedSegment))
            }
            onDownloadRefs={() => handleDownloadSegmentAssets(focusedSegment.segment_id)}
            onSelectRef={(code) => {
              setSelectedAssetCode(code)
              setDetailTab("assets")
              setInspectorOpen(true)
            }}
            onGenerate={() => {
              if (focusedSegment) void generateSegmentVideo(focusedSegment, promptTrackOf(videoModel))
            }}
            onUpload={(file) => {
              if (focusedSegment) void handleUploadSegmentVideo(focusedSegment.segment_id, file)
            }}
            onGoAssets={() => setDetailTab("assets")}
            onOpenConfig={() => setConfigDialogOpen(true)}
            />
          </div>
        ) : detailTab === "assets" && selectedAsset ? (
          <AssetInspectorDetail
            key={selectedAsset.code}
            asset={selectedAsset}
            identities={assetLists?.[currentEp]?.identities ?? []}
            looks={assetLists?.[currentEp]?.looks ?? []}
            project={project}
            revision={assetLists?.[currentEp]?.revision ?? 0}
            mediaIndex={assetLists?.[currentEp]?.media_index ?? {}}
            organizations={assetLists?.[currentEp]?.organizations ?? {}}
            storyboardSegments={storyboardSegments}
            onSaved={() => void refreshAssetStage()}
            onLightbox={(payload) => {
              setAssetLightbox(payload)
            }}
            onJumpSegment={(segmentId) => {
              setDetailTab("storyboard")
              setStoryboardViewMode("segments")
              setFocusSegmentId(segmentId)
              setInspectorOpen(true)
            }}
            onGenerate={(item) => {
              void assetMediaActions.handleGenerateSingle(item)
            }}
            onReplaceImage={(item, file) => {
              void assetMediaActions.handleUploadImage(item, file)
            }}
            isGenerating={assetMediaActions.generatingCode === selectedAsset.code}
            canRun={assetCanRun}
            onCollapse={toggleInspector}
            onJumpChapter={(chapter) => {
              const target = chapters.find((item) => item.num === chapter)
              if (target) handleOpenDetail(target, "storyboard")
            }}
          />
        ) : null
      }
    />
    ) : null

  return (
    <div className={cn("flex h-full min-h-0 flex-1 flex-col", detailTab === "assets" ? "gap-0" : "gap-2")}>
      <input
        ref={fileInputRef}
        type="file"
        accept=".txt,.docx,.md"
        className="hidden"
        onChange={handleFileChange}
      />

      {/* 规划轨迹（P0-1）：只渲染后端 trace_step 事件的**真实动作与证据**，
          绝不从自由文本猜步骤；步骤名/状态/规则码可回溯 gate-symptom-index.md */}
      {planTrace.length > 0 ? (
        <PlanTraceCard steps={planTrace} running={planTraceRunning} />
      ) : null}

      {/* 空态或拖拽上传区 */}
      {chapters.length === 0 ? (
        <div
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          className={cn(
            "flex flex-1 flex-col items-center justify-center rounded-lg border-2 border-dashed p-8 text-center transition-colors",
            dragOver ? "border-primary bg-primary/5" : "border-border hover:border-primary/50",
          )}
        >
          {uploading ? (
            <div className="flex flex-col items-center gap-3">
              <Spinner className="size-8" />
              <p className="text-ui-body font-medium">正在上传并解析章节目录…</p>
              <p className="text-ui-label text-muted-foreground">
                正在智能探测编码并提取每一章，请稍候
              </p>
            </div>
          ) : (
            <div className="flex max-w-sm flex-col items-center gap-3">
              <div className="bg-primary/10 text-primary flex size-12 items-center justify-center rounded-full">
                <UploadCloud className="size-6" />
              </div>
              <h3 className="text-ui-body font-semibold">上传整本小说</h3>
              <p className="text-ui-label text-muted-foreground">
                拖拽小说文件到此处，或点击下方按钮选择。支持{" "}
                <span className="font-medium text-foreground">.txt、.docx、.md</span> 格式。
              </p>
              <Button size="sm" onClick={() => fileInputRef.current?.click()}>
                选择小说文件
              </Button>
            </div>
          )}
        </div>
      ) : currentDetailChapter ? (
        /* ================= 钻取详情模式（Master-Detail In-Place View） ================= */
        <div className={cn("flex h-full min-h-0 flex-1 flex-col", detailTab === "assets" ? "gap-0" : "gap-2")}>
          <div className="relative flex min-h-0 flex-1 gap-2.5 bg-canvas">
            {outlineOpen && detailTab !== "script" ? (
              <button
                type="button"
                aria-label="关闭章节目录"
                onClick={onCloseOutline}
                className="absolute inset-0 z-20 cursor-default bg-stage/60 backdrop-blur-[1px]"
              />
            ) : null}
            <ChapterMiniOutline
              chapters={chapters}
              currentNum={currentEp}
              open={outlineOpen}
              onClose={onCloseOutline}
              outlineActions={outlineActions}
              overlay={detailTab !== "script"}
              statusOf={(chapter) => getChapterStatus(chapter) as "pending" | "running" | "done" | "failed"}
              staleShots={storyboardStaleShots}
              onJump={(chapter) =>
                handleOpenDetail(
                  chapter,
                  detailTab === "script" && detailView === "source" ? "source" : detailTab,
                )
              }
            />

            <div
              className={cn(
                "flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden",
                detailTab === "script"
                  ? "rounded-2xl bg-background surface-island"
                  : "bg-canvas",
              )}
            >
          {/* 内容展示区：各视图自带内容头（标题/状态 + 动作），动作与内容绑定 */}
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden border-0 bg-canvas">
            {detailTab === "script" ? (
              <div className="flex min-h-0 flex-1 flex-col">
                {/* 单行导演条：左 = 场次锚点（ScriptSceneNav），右 = 视图切换 + ghost 操作。
                    章名/状态/字数不再在此重复：顶栏步进器与阅读纸张各自唯一承接。 */}
                <div className="border-border bg-background shrink-0 rounded-t-2xl border-b px-4">
                  {/* 章节级语义标题：视觉上的章号只在顶栏保留，读屏仍需要稳定 heading */}
                  <h2 className="sr-only">
                    {currentDetailChapter.num === 0
                      ? `序章 · ${currentDetailChapter.title}`
                      : `第 ${currentDetailChapter.num} 章${currentDetailChapter.title ? ` · ${currentDetailChapter.title}` : ""}`}
                  </h2>
                  <div className="flex h-12 min-w-0 items-center justify-between gap-x-3 overflow-hidden">
                    <div className="flex min-w-0 items-center">
                      <ScriptSceneNav
                        text={activeScriptText}
                        onSceneJump={(sceneNo, ratio) => {
                          const viewport = compareSourceRef.current?.querySelector<HTMLElement>(
                            '[data-slot="scroll-area-viewport"]',
                          )
                          if (!viewport) return
                          const span = sceneSpanOf(scriptSourceMap, sceneNo)
                          if (span) {
                            // 映射驱动：滚到该场原文首段（视口内相对定位，不动页面滚动）
                            const node = viewport.querySelector<HTMLElement>(
                              `[data-para="${span.start}"]`,
                            )
                            if (node) {
                              const top =
                                node.getBoundingClientRect().top -
                                viewport.getBoundingClientRect().top +
                                viewport.scrollTop -
                                24
                              viewport.scrollTo({ top: Math.max(0, top), behavior: "smooth" })
                              return
                            }
                          }
                          // 未映射（保真清单未填/无逐字锚点）：回退场序估算比例
                          const maxScroll = viewport.scrollHeight - viewport.clientHeight
                          viewport.scrollTo({ top: Math.round(Math.max(0, maxScroll) * ratio), behavior: "smooth" })
                        }}
                      />
                    </div>

                    <div className="flex shrink-0 items-center gap-2">
                      {canvasScriptShown ? null : (
                        <ToggleGroup
                          type="single"
                          size="sm"
                          variant="outline"
                          spacing={0}
                          value={detailView === "source" ? "compare" : detailView}
                          onValueChange={(val) => {
                            if (val) setDetailView(val as DetailScriptView)
                          }}
                          className="h-9 shrink-0 rounded-lg border border-border-strong bg-stage-muted p-0.5"
                        >
                          <ToggleGroupItem
                            value="script"
                            className="h-7 rounded-md px-3 text-ui-label font-medium data-[state=on]:bg-primary data-[state=on]:text-primary-foreground"
                          >
                            <Film className="size-3" />
                            纯剧本
                          </ToggleGroupItem>
                          <ToggleGroupItem
                            value="compare"
                            className="h-7 rounded-md px-3 text-ui-label font-medium data-[state=on]:bg-primary data-[state=on]:text-primary-foreground"
                          >
                            <Columns2 className="size-3" />
                            对照
                          </ToggleGroupItem>
                          <ToggleGroupItem value="source" className="hidden">原著</ToggleGroupItem>
                        </ToggleGroup>
                      )}
                      <div className="flex items-center justify-end gap-1.5">

                    {detailView === "source" && !canvasScriptShown ? (
                      <CopyButton
                        label="复制原文"
                        copied={copiedSource}
                        onCopy={handleCopySource}
                        disabled={!activeSourceText}
                      />
                    ) : (
                      <>
                        {canvasScriptShown &&
                        scriptResultSettled(currentDetailChapter) &&
                        !isCurrentChapterScriptRunning ? (
                          <Button
                            size="xs"
                            variant="outline"
                            onClick={() => setForceCanvasEp(null)}
                            className="h-7 gap-1"
                          >
                            <Film className="size-3 text-info" />
                            查看剧本正文
                          </Button>
                        ) : null}
                        {!canvasScriptShown &&
                        scriptResultSettled(currentDetailChapter) &&
                        !isCurrentChapterScriptRunning ? (
                          <Button
                            size="xs"
                            variant="ghost"
                            onClick={() => setForceCanvasEp({ ep: currentEp, mode: "script" })}
                            className="text-muted-foreground hover:text-foreground h-7 gap-1"
                          >
                            <Eye className="size-3" />
                            查看剧作推演
                          </Button>
                        ) : null}
                        {getChapterStatus(currentDetailChapter) === "done" && activeScriptText ? (
                          <CopyButton
                            label="复制剧本"
                            copied={copiedScript}
                            onCopy={handleCopyScript}
                          />
                        ) : null}
                        {getChapterStatus(currentDetailChapter) === "done" && activeScriptText ? (
                          <Tooltip>
                            <TooltipTrigger asChild>
                              <Button
                                size="xs"
                                variant="ghost"
                                className="text-muted-foreground hover:text-destructive h-7"
                                disabled={disabled || runningChapter !== null}
                                onClick={() => {
                                  setDetailView("script")
                                  onStartChapter(currentDetailChapter, true)
                                }}
                              >
                                <RotateCcw className="size-3" />
                                重新生成
                              </Button>
                            </TooltipTrigger>
                            <TooltipContent>重新生成本章剧本，将覆盖现有正稿</TooltipContent>
                          </Tooltip>
                        ) : null}
                      </>
                    )}

                      </div>
                    </div>
                  </div>
                </div>

                {/* 内容体：推演画布 / 正稿 / 对照 / 原著（纯展示子组件，状态仍由本层持有） */}
                <ScriptStageContent
                  view={detailView}
                  canvasShown={canvasScriptShown}
                  chapter={currentDetailChapter}
                  status={getChapterStatus(currentDetailChapter)}
                  scriptText={activeScriptText}
                  sourceText={activeSourceText}
                  sourceLoading={sourceLoading}
                  sourceExcerptFallback={
                    !sourceCache[currentDetailChapter.num] && Boolean(currentDetailChapter.excerpt)
                  }
                  scriptLoadFailed={scriptLoadFailedEp === currentEp}
                  readPct={scriptReadPct}
                  streamingActive={streamingActive || isCurrentChapterScriptRunning}
                  scriptOutputMode={scriptOutputMode}
                  streamMessages={streamMessages}
                  streamRequest={streamRequest}
                  retryScript={canvasRetryScript}
                  onSwitchToScript={() => {
                    setForceCanvasEp(null)
                    void refreshLocalAssets(currentEp, false)
                    onRefreshAssetList?.(currentEp)
                  }}
                  onOpenAssetManage={onOpenAssetManage}
                  onStartStoryboard={onStartStoryboard}
                  scriptScrollRef={scriptScrollRef}
                  compareSourceRef={compareSourceRef}
                  compareScriptRef={compareScriptRef}
                  sourceMap={scriptSourceMap}
                  scriptPendingEmpty={scriptPendingEmpty}
                  scriptMissingEmpty={scriptMissingEmpty}
                  scriptFailedEmpty={scriptFailedEmpty}
                />
              </div>
            ) : detailTab === "assets" ? (
              // 资产阶段：流式 LiveCanvas vs 现代 AI 资产图库
              canvasAssetShown ? (
                <div className="flex min-h-0 flex-1 flex-col">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 px-3 py-2">
                    <div className="flex min-w-0 items-center gap-2">
                      <span className="text-ui-label font-medium text-foreground whitespace-nowrap">
                        第 {currentEp} 章 · 资产深度提炼推演
                      </span>
                      {isCurrentChapterAssetRunning ? (
                        <Badge
                          variant="outline"
                          size="sm"
                          className="gap-1 animate-pulse font-mono shrink-0"
                        >
                          <span className="size-1.5 rounded-full bg-primary animate-ping" />
                          实时资产提取中
                        </Badge>
                      ) : null}
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      {canvasAssetShown && (streamingActive || isCurrentChapterAssetRunning) ? (
                        <Button
                          size="xs"
                          variant="destructive"
                          disabled={isCancelling}
                          onClick={handleStop}
                          className="gap-1.5 shadow-xs cursor-pointer"
                        >
                          <Square className="size-3 fill-current" />
                          {isCancelling ? "正在停止…" : "停止生成"}
                        </Button>
                      ) : null}
                      {/* 资产推演画布同样保留检查器入口：这一阶段的门禁最容易卡在缺项上 */}
                      <InspectorToggleButton
                        open={inspectorOpen}
                        gateOk={inspectorGates.filter((gate) => gate.ok).length}
                        gateTotal={inspectorGates.length}
                        onClick={toggleInspector}
                      />
                      {onStartAssetExtract ? (
                        <Button
                          size="xs"
                          variant="ghost"
                          disabled={isCurrentChapterAssetRunning || disabled || runningChapter !== null}
                          onClick={() => onStartAssetExtract(currentEp, true)}
                          className="gap-1 cursor-pointer text-muted-foreground hover:text-foreground"
                          title="重新运行智能提炼覆盖当前清单"
                        >
                          <RotateCcw className={cn("size-3", isCurrentChapterAssetRunning && "animate-spin text-primary")} />
                          <span>{isCurrentChapterAssetRunning ? "提炼中…" : "重新提炼"}</span>
                        </Button>
                      ) : null}
                      <Button
                        size="xs"
                        variant="outline"
                        onClick={() => {
                          setForceCanvasEp(null)
                          void refreshLocalAssets(currentEp, false)
                          onRefreshAssetList?.(currentEp)
                        }}
                        className="gap-1"
                      >
                        <Package className="size-3" />
                        返回资产库
                      </Button>
                    </div>
                  </div>
                  <div className="min-h-0 flex-1">
                    <ChapterScriptLiveCanvas
                      chapter={currentDetailChapter}
                      streamMessages={streamMessages}
                      streamRequest={streamRequest}
                      streamingActive={streamingActive || isCurrentChapterAssetRunning}
                      isChapterRunning={isCurrentChapterAssetRunning}
                      isAssetExtract={true}
                      isStoryboard={false}
                      existingAssets={activeAssetItems}

                      onSwitchToScript={() => {
                        setForceCanvasEp(null)
                        void refreshLocalAssets(currentEp, false)
                        onRefreshAssetList?.(currentEp)
                      }}
                      onOpenAssetManage={onOpenAssetManage}
                      onStartStoryboard={onStartStoryboard}
                    />
                  </div>
                </div>
              ) : getChapterStatus(currentDetailChapter) !== "done" ? (
                <StageEmpty
                  icon={Sparkles}
                  title="请先生成本章短剧正稿"
                  description="资产库需要基于改编完成的短剧剧本，以便精准分析人物对白、冲突场景与交互道具。"
                  action={{ label: "前往改编剧本", onClick: () => setDetailTab("script") }}
                />
              ) : (
                <div className="flex min-h-0 flex-1 flex-col">
                  <AssetGalleryPanel
                  project={project}
                  ep={currentEp}
                  items={activeAssetItems as unknown as AssetListItem[]}
                  revision={assetLists?.[currentEp]?.revision ?? 0}
                  identities={assetLists?.[currentEp]?.identities ?? []}
                  looks={assetLists?.[currentEp]?.looks ?? []}
                  mediaIndex={assetLists?.[currentEp]?.media_index ?? {}}
                  proposals={assetLists?.[currentEp]?.proposals ?? []}
                  storyboardSegments={storyboardSegments}
                  selectedCode={selectedAsset?.code}
                  mediaActions={assetMediaActions}
                  onSelectAsset={(item) => {
                    setSelectedAssetCode(item.code)
                    setInspectorOpen(true)
                  }}
                  currentChapterNum={currentEp}

                  locked={Boolean(assetLists?.[currentEp]?.locked)}
                  loading={assetsLoading}
                  extracting={isCurrentChapterAssetRunning}
                  canRun={assetCanRun}
                  onExtract={(force) => {
                    if (onStartAssetExtract) {
                      onStartAssetExtract(currentEp, force)
                    }
                  }}
                  onViewInference={() => {
                    setForceCanvasEp({ ep: currentEp, mode: "asset" })
                  }}
                  onRefresh={refreshAssetStage}
                  styleLabel={styleLabel}
                  onOpenStylePicker={onOpenStylePicker}
                  onStartStoryboard={(ep) => {
                    setDetailTab("storyboard")
                    if (
                      effectiveShots.length === 0 &&
                      !hasStoryboardForEp?.(ep) &&
                      onStartStoryboard
                    ) {
                      setForceCanvasEp({ ep, mode: "storyboard" })
                      onStartStoryboard(ep)
                    }
                  }}
                  onOpenAssetManage={onOpenAssetManage}
                  />
                </div>
              )
            ) : detailTab === "storyboard" ? (
<StoryboardWorkbench
                config={{
                  videoModel,
                  videoModelLocked,
                  videoModelHint,
                  videoModelLabel,
                  videoModelRule,
                  projectFormat,
                  formatSaving,
                  onVideoModelChange,
                  onFormatChange: (ratio, resolution) => void handleFormatChange(ratio, resolution),
                }}
                data={{
                  currentEp,
                  segments: storyboardSegments,
                  shots: effectiveShots,
                  staleSegments,
                  focusedSegment,
                  assetItems: activeAssetItems as AssetListItem[],
                  looks: assetLists?.[currentEp]?.looks ?? [],
                  mediaIndex: assetLists?.[currentEp]?.media_index ?? {},
                  promptBusy,
                  promptPreflight,
                  promptNotices,
                  segmentNotices,
                  promptBadge,
                  chapter: currentDetailChapter,
                  streamMessages,
                  streamRequest,
                }}
                actions={{
                  setDetailTab,
                  onShowCanvas: () => setForceCanvasEp({ ep: currentEp, mode: "storyboard" }),
                  onHideCanvas: () => setForceCanvasEp(null),
                  onStop: handleStop,
                  onStartStoryboard,
                  onOpenAssetManage,
                  onStopBackgroundStoryboard,
                  onEnsurePrompts,
                  onSaveSegmentPrompt: handleSaveSegmentPrompt,
                  onCopySegmentPrompt: copySegmentPrompt,
                  onCopySeedancePrompt: copySeedancePrompt,
                  onDownloadSegmentAssets: handleDownloadSegmentAssets,
                  onUploadSegmentVideo: handleUploadSegmentVideo,
                  onUploadSegmentFrame: handleUploadSegmentFrame,
                  onRegenerateSingleSegment: handleRegenerateSingleSegment,
                  onRegenerateAllStoryboard: handleRegenerateAllStoryboard,
                  onStartEditSegmentCard: startEditSegmentCard,
                  onSaveSegmentCard: handleSaveSegmentCard,
                  onGenerateSegmentVideo: generateSegmentVideo,
                  onConfirmVideoBatch: handleConfirmVideoBatch,
                  onRefreshAssets: () => {
                    setForceCanvasEp(null)
                    void refreshLocalAssets(currentEp, false)
                    onRefreshAssetList?.(currentEp)
                  },
                  onOpenSegment: (segmentId) => {
                    setFocusSegmentId(segmentId)
                    setStoryboardViewMode("segments")
                    setInspectorOpen(true)
                  },
                  onFocusSegment: (segmentId) => {
                    setFocusSegmentId(segmentId)
                    inspectorDismissedRef.current = false
                    setInspectorOpen(true)
                  },
                }}
                state={{
                  scriptDone: getChapterStatus(currentDetailChapter) === "done",
                  runningChapter,
                  isCurrentChapterStoryboardRunning,
                  currentStoryboardStatus,
                  streamingActive,
                  isCancelling,
                  canvasStoryboardShown,
                  storyboardLoading,
                  storyboardSettled,
                  backgroundStoryboard: backgroundStoryboard[currentEp] === true,
                  backgroundStopping: backgroundStopping[currentEp] === true,
                  storyboardViewMode,
                  copiedSegment,
                  copiedSeedance,
                  editingCardSeg,
                  cardDraft,
                  cardCastingErrors,
                  savingCard,
                  configDialogOpen,
                  reconfirmRegenOpen,
                  overrideConfirmSegId,
                  reelOpen,
                  videoBatchOpen,
                  videoBatchBusy,
                  setStoryboardViewMode,
                  setFocusSegmentId,
                  setEditingCardSeg,
                  setCardDraft,
                  setConfigDialogOpen,
                  setReconfirmRegenOpen,
                  setOverrideConfirmSegId,
                  setReelOpen,
                  setVideoBatchOpen,
                }}
              />
            ) : null}
          </div>

            </div>

            {inspectorOpen && inspectorHasDetail && inspectorWide ? inspectorNode("docked") : null}

            <Sheet
              open={inspectorOpen && inspectorHasDetail && !inspectorWide}
              onOpenChange={(next) => {
                if (!next) closeInspector()
              }}
              modal={false}
            >
              <SheetContent
                side="right"
                showOverlay={false}
                showCloseButton={false}
                className="flex w-3/4 flex-col gap-0 border-l border-border bg-sidebar p-0 sm:max-w-[640px]"
              >
                <SheetHeader className="sr-only">
                  <SheetTitle>本章检查器</SheetTitle>
                  <SheetDescription>当前阶段的门禁与选中对象详情</SheetDescription>
                </SheetHeader>
                {inspectorNode("drawer")}
              </SheetContent>
            </Sheet>
          </div>
        </div>
      ) : null}

      <Dialog open={assetLightbox !== null} onOpenChange={(open) => { if (!open) setAssetLightbox(null) }}>
        <DialogContent className="max-w-3xl overflow-hidden p-0">
          {assetLightbox?.url ? (
            <div className="flex min-h-[320px] flex-col items-center justify-center gap-2 bg-stage p-4">
              <img src={assetLightbox.url} alt={assetLightbox.name} className="max-h-[80vh] max-w-full object-contain" />
              <div className="flex items-center gap-2">
                <span className="text-ui-label font-medium text-foreground">{assetLightbox.name}</span>
                {assetLightbox.subtitle ? <span className="rounded-md bg-secondary px-2 py-0.5 text-ui-micro text-body-ink">{assetLightbox.subtitle}</span> : null}
              </div>
            </div>
          ) : null}
        </DialogContent>
      </Dialog>
    </div>
  )
}
