import * as React from "react"
import {
  AlertCircle,
  ArrowRight,
  BookOpen,
  Brain,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clapperboard,
  Clock,
  Columns2,
  Copy,
  Download,
  Eye,
  FileVideo,
  Film,
  MapPin,
  Package,
  Pencil,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  Sparkles,
  Upload,
  UploadCloud,
} from "lucide-react"
import { toast } from "sonner"

import type { ChapterItem, ScriptEpisodeView, AssetUpdateItem, AssetListItem } from "@/types"
import { api } from "@/api/client"
import type { H3SegmentPayload, StoryboardView } from "@/api/client"
import { AssetGalleryPanel } from "@/components/onboarding/novel/AssetGalleryPanel"
import { ChapterScriptLiveCanvas } from "@/components/onboarding/novel/ChapterScriptLiveCanvas"
import { ScriptReader, parseScriptBlocks } from "@/components/onboarding/novel/ScriptReader"
import { StoryboardProvenance } from "@/components/onboarding/novel/StoryboardProvenance"
import { StageEmpty } from "@/components/common/StageEmpty"
import { ThinkingBlock } from "@/components/common/ThinkingBlock"
import { TooltipHint } from "@/components/common/TooltipHint"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Separator } from "@/components/ui/separator"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Spinner } from "@/components/ui/spinner"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { FlowMessage, FlowRequestState, FlowPlanSummary, StyleNumbers, PlanTraceStep } from "@/lib/novelFlow"
import {
  episodesForChapter,
  promptStateLabel,
  canCompleteStoryboard,
  type SeamStrategy,
  type FlowEpisodeScriptStatus,
} from "@/lib/novelFlow"
import { ChainOfThought, ChainOfThoughtStep } from "@/components/ai-elements/chain-of-thought"
import {
  VIDEO_MODEL_OPTIONS,
  type VideoModel,
  SEGMENT_NOTICE_TITLES,
  splitSegmentNotices,
} from "@/lib/videoModel"
import type { PromptStatus, PromptsPreflightResponse } from "@/api/client"
import { cn } from "@/lib/utils"

/** 创作三阶段：剧本创作（内含原著对照）➔ 资产库 ➔ 视听分镜 */
export type DetailTab = "script" | "assets" | "storyboard"

/** 剧本创作 tab 内的三种视图：正稿 / 原著对照 / 原著 */
export type DetailScriptView = "script" | "compare" | "source"

/** 兼容入口：外部仍可传 "source"（旧「本章原著」tab），映射为剧本创作 tab 的原著视图 */
export type DetailTabInput = DetailTab | "source"

/** 详情阶段页签的统一样式（避免四个触发器各写一遍） */
const stageTriggerCls =
  "text-ui-label gap-1.5 px-3 py-1 font-medium data-[state=active]:bg-background data-[state=active]:text-foreground data-[state=active]:shadow-2xs cursor-pointer"

/** 工具栏复制按钮：四处（原文/剧本/分镜/提示词）同一套「已复制」反馈，收拢为一个组件 */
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
    <Button size="xs" variant="outline" onClick={onCopy} disabled={disabled} className="shrink-0">
      {copied ? (
        <Check className="size-3 text-success-strong" />
      ) : (
        <Copy className="size-3" />
      )}
      {copied ? copiedLabel : label}
    </Button>
  )
}

function SystemNoticeList({
  warnings,
  title = "校验与待处理项",
}: {
  warnings: readonly string[]
  title?: string
}) {
  if (!warnings || warnings.length === 0) return null
  return (
    <div className="flex w-full min-w-0 flex-col gap-0.5 rounded-md border border-border bg-muted/30 p-2.5">
      <p className="text-ui-label font-medium text-muted-foreground">{title}</p>
      {warnings.map((warning, index) => (
        <p key={index} className="text-ui-label min-w-0 break-words text-muted-foreground">
          {`· ${warning}`}
        </p>
      ))}
    </div>
  )
}

function SegmentNoticeGroup({ title, items }: { title: string; items: readonly string[] }) {
  if (!items || items.length === 0) return null
  return (
    <div className="flex w-full min-w-0 flex-col gap-0.5">
      <p className="text-ui-label font-medium text-muted-foreground">{title}</p>
      {items.map((item, index) => (
        <p key={index} className="text-ui-label min-w-0 break-words text-muted-foreground">
          {`· ${item}`}
        </p>
      ))}
    </div>
  )
}

function SegmentNoticeBlock({
  notices,
}: {
  notices: { readonly warnings: readonly string[]; readonly errors: readonly string[] }
}) {
  if (!notices) return null
  const groups = splitSegmentNotices({
    warnings: [...notices.warnings],
    errors: [...notices.errors],
  })
  const total = groups.mustSplit.length + groups.tooShort.length + groups.tooFragmentary.length
  if (total === 0) return null
  return (
    <div className="flex w-full min-w-0 flex-col gap-1 rounded-md border border-border bg-muted/30 p-2.5">
      <p className="text-ui-label font-medium text-muted-foreground">段长提醒 · 按当前出片模型</p>
      <SegmentNoticeGroup title={SEGMENT_NOTICE_TITLES.mustSplit} items={groups.mustSplit} />
      <SegmentNoticeGroup title={SEGMENT_NOTICE_TITLES.tooShort} items={groups.tooShort} />
      <SegmentNoticeGroup
        title={SEGMENT_NOTICE_TITLES.tooFragmentary}
        items={groups.tooFragmentary}
      />
    </div>
  )
}

export interface StoryboardShotItem {
  index: number
  heading: string
  size: string
  movement: string
  duration: string
  scene: string
  action: string
  lines: Array<{
    role: string
    text: string
    isVoiceover?: boolean
    isThought?: boolean
  }>
  raw: string
}

/** 分镜卡行内编辑草稿：真源字段的本地编辑态 */
export interface StoryboardCardDraft {
  summary_cn: string
  soundscape_cn: string
  music_cn: string
  shots: Array<{
    no: number
    size: string
    move: string
    dur_sec: number
    action_cn: string
    dialogue_text: string
  }>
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
      } else if (trimmed.startsWith("【集末钩子】") || trimmed.startsWith("【钩子】")) {
        currentShot.lines.push({
          role: "集末钩子",
          text: trimmed.replace(/^【(?:集末钩子|钩子)】\s*/, ""),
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
  /** 当前分集计划：章→集的唯一真源；不传时退回章节自带映射（兼容旧测试） */
  plan?: FlowPlanSummary | null
  selectedChapter: number | null
  runningEp: number | null
  assetRunningEp?: number | null
  assetExtracting?: boolean
  storyboardRunningEp?: number | null
  storyboardShots?: Record<number, string[]>
  /** 本集分镜因资产清单改动而失效时的镜头数（P2）：有值就提示「N 个镜头需重出」 */
  storyboardStaleShots?: Record<number, number>
  onStartStoryboard?: (ep: number) => void
  hasStoryboardForEp?: (ep: number) => boolean
  assetLists?: Record<
    number,
    {
      items?: any[]
      locked?: boolean
      notes?: string[]
      degradedReason?: string
      revision?: number
    }
  >
  onStartAssetExtract?: (ep: number, force?: boolean) => void
  onOpenAssetManage?: () => void
  hasAssetsForEp?: (ep: number) => boolean
  assetCountForEp?: (ep: number) => number
  scriptStatus?: Record<number, "pending" | "running" | "done" | "failed">
  onSelectChapter: (num: number) => void
  onStartChapter: (chapter: ChapterItem, rewrite?: boolean, episode?: number) => void
  onViewScript?: (ep: number) => void
  onUploadNovel: (file: File) => Promise<void>
  uploading?: boolean
  disabled?: boolean

  reviewEpisodes?: ScriptEpisodeView[]
  initialDetailChapter?: number | null
  initialDetailTab?: DetailTabInput
  streamMessages?: readonly FlowMessage[]
  streamRequest?: FlowRequestState
  streamingActive?: boolean
  numbers?: StyleNumbers | null
  onStop?: () => void
  isCancelling?: boolean
  focusTarget?: { ep: number; stage?: string } | null
  onFocusConsumed?: () => void
  storyboardStatus?: Record<number, FlowEpisodeScriptStatus>
  promptStatus?: Record<number, PromptStatus>
  promptBusy?: Record<number, boolean>
  promptPreflight?: Record<number, PromptsPreflightResponse>
  completionEp?: number | null
  completionDisabled?: boolean
  completionCancelling?: boolean
  onCompleteStoryboard?: (ep: number) => void
  /** 免费重建分镜模型：模型缺失时由逐镜剧本生成骨架，不调用模型 */
  refreshingEp?: number | null
  refreshDisabled?: boolean
  onCancelCompletion?: () => void
  promptNotices?: Record<number, readonly string[]>
  /** 自动 ensure：分镜 tab 打开或输入变化时，严格预检通过且产物缺失/过期就免费编译；失败后离开 tab 再回来会重试 */
  onEnsurePrompts?: (ep: number) => void
  segmentNotices?: Record<
    number,
    { readonly warnings: readonly string[]; readonly errors: readonly string[] }
  >
  storyboardWarnings?: Record<number, string[]>
  storyboardIssues?: Record<number, string[]>
  seam?: SeamStrategy
  onSeamChange?: (value: SeamStrategy) => void
  seamLocked?: boolean
  videoModel?: VideoModel
  onVideoModelChange?: (value: VideoModel) => void
  videoModelLocked?: boolean
  videoModelHint?: string

  onOpenExternal?: () => void
  backgroundStoryboard?: Record<number, true>
  backgroundStopping?: Record<number, boolean>
  onStopBackgroundStoryboard?: (ep: number) => void
  styleLabel?: string
  onOpenStylePicker?: () => void
  styleReady?: boolean
  onUpdateAssetList?: (ep: number, items: AssetUpdateItem[]) => Promise<void> | void
  onToggleAssetLock?: (ep: number, locked: boolean) => Promise<void> | void
  onRefreshAssetList?: (ep: number) => void
  /** 写剧本失败一键重试：按当前失败集透传给推演画布的失败消息按钮（R3） */
  onRetryScript?: () => void
  /** 规划轨迹（P0-1）：后端 trace_step 的真实步骤（已按步骤名去重取最新状态） */
  planTrace?: PlanTraceStep[]
  /** 规划任务是否正在跑（决定轨迹卡的 running 态摘要行） */
  planTraceRunning?: boolean
}

const PAGE_SIZE = 50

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
      ? "正在拆分集…"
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
  selectedChapter,
  runningEp,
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

  reviewEpisodes,
  initialDetailChapter = null,
  initialDetailTab = "script",
  streamMessages = [],
  streamRequest,
  streamingActive = false,
  numbers: _numbers = null,
  onStop,
  isCancelling = false,
  focusTarget = null,
  onFocusConsumed,
  storyboardStatus = {},
  promptStatus = {},
  promptBusy = {},
  promptPreflight = {},
  completionEp = null,
  completionDisabled = false,
  completionCancelling = false,
  onCompleteStoryboard,
  refreshingEp = null,
  refreshDisabled = false,
  onCancelCompletion,
  promptNotices = {},
  onEnsurePrompts,
  segmentNotices = {},
  storyboardWarnings = {},
  storyboardIssues = {},
  seam = "末帧回流",
  onSeamChange,
  seamLocked = false,
  videoModel = "seedance20",
  onVideoModelChange,
  videoModelLocked = false,
  videoModelHint = "",

  onOpenExternal,
  backgroundStoryboard = {},
  backgroundStopping = {},
  onStopBackgroundStoryboard,
  styleLabel = "选画风",
  onOpenStylePicker,
  styleReady = true,
  onUpdateAssetList,
  onToggleAssetLock,
  onRefreshAssetList,
  onRetryScript,
  planTrace = [],
  planTraceRunning = false,
}: ChapterTablePanelProps) {
  const fileInputRef = React.useRef<HTMLInputElement | null>(null)
  const [dragOver, setDragOver] = React.useState(false)
  const [search, setSearch] = React.useState("")
  const [statusFilter, setStatusFilter] = React.useState<"all" | "pending" | "done">("all")
  const [currentPage, setCurrentPage] = React.useState(1)

  // 深度钻取状态（Master-Detail In-Place Navigation）
  const [detailChapter, setDetailChapter] = React.useState<ChapterItem | null>(() => {
    if (typeof initialDetailChapter === "number") {
      return chapters.find((c) => c.num === initialDetailChapter) ?? null
    }
    return null
  })
  const [detailTab, setDetailTab] = React.useState<DetailTab>(() => {
    if (initialDetailTab === "source") return "script"
    if (initialDetailTab) return initialDetailTab
    try {
      const saved = sessionStorage.getItem(`studio:${project}:detailTab`)
      if (saved === "script" || saved === "assets" || saved === "storyboard") {
        return saved
      }
    } catch {}
    return "script"
  })
  // 剧本创作 tab 内的视图：默认看正稿；旧入口传 "source" 时落在原著视图
  const [detailView, setDetailView] = React.useState<DetailScriptView>(() => {
    if (initialDetailTab === "source") return "source"
    try {
      const saved = sessionStorage.getItem(`studio:${project}:detailView`)
      if (saved === "script" || saved === "compare" || saved === "source") {
        return saved
      }
    } catch {}
    return "script"
  })

  // 状态记忆与持久化：切页或刷新时不重置当前 tab 与视图
  React.useEffect(() => {
    if (!project) return
    try {
      sessionStorage.setItem(`studio:${project}:detailTab`, detailTab)
    } catch {}
  }, [detailTab, project])

  React.useEffect(() => {
    if (!project) return
    try {
      sessionStorage.setItem(`studio:${project}:detailView`, detailView)
    } catch {}
  }, [detailView, project])

  React.useEffect(() => {
    if (!project) return
    try {
      const savedTab = sessionStorage.getItem(`studio:${project}:detailTab`)
      if (savedTab === "script" || savedTab === "assets" || savedTab === "storyboard") {
        setDetailTab(savedTab)
      }
      const savedView = sessionStorage.getItem(`studio:${project}:detailView`)
      if (savedView === "script" || savedView === "compare" || savedView === "source") {
        setDetailView(savedView)
      }
    } catch {}
  }, [project])
  // 一章命中多集时，详情头部允许在命中集之间切换；切换章节/计划时归零到首集。
  const [detailEpisode, setDetailEpisode] = React.useState<number | null>(null)
  React.useEffect(() => {
    setDetailEpisode(null)
  }, [detailChapter?.num, plan?.planId, plan?.revision])

  // 章→集号列表：有计划只认 source_spans；完全没有计划时才兼容章节自带 mapping。
  const episodeNumbersOfChapter = React.useCallback(
    (chapter: ChapterItem): number[] => {
      const mapped = episodesForChapter(plan, chapter.num).map((episode) => episode.ep)
      if (mapped.length > 0) return mapped
      if (!plan || plan.episodes.length === 0) return [chapter.episode ?? chapter.num]
      return []
    },
    [plan],
  )

  // 响应外部 focusTarget 导航
  React.useEffect(() => {
    if (!focusTarget) return
    const ep = focusTarget.ep
    const target = chapters.find((c) => episodeNumbersOfChapter(c).includes(ep))
    if (target) {
      setDetailChapter(target)
      const stage = (focusTarget.stage || "").toLowerCase()
      if (stage.includes("storyboard") || stage.includes("prompt")) {
        setDetailTab("storyboard")
      } else if (stage.includes("asset")) {
        setDetailTab("assets")
      } else {
        setDetailTab("script")
        setDetailView("script")
      }
    }
    onFocusConsumed?.()
  }, [focusTarget, chapters, episodeNumbersOfChapter, onFocusConsumed])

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

  // 外部开始跑剧本 / 资产提取 / 出分镜时，自动钻取到那一集并切到对应阶段；
  // 画布本身随 running 派生显示，这里只负责「看到哪儿」，不写画布开关。
  React.useEffect(() => {
    if (assetRunningEp === null) return
    const target = chapters.find((c) => episodeNumbersOfChapter(c).includes(assetRunningEp))
    if (target) {
      setDetailChapter(target)
    }
    setDetailTab("assets")
  }, [assetRunningEp, chapters, episodeNumbersOfChapter])

  React.useEffect(() => {
    if (storyboardRunningEp === null) return
    const target = chapters.find((c) => episodeNumbersOfChapter(c).includes(storyboardRunningEp))
    if (target) {
      setDetailChapter(target)
    }
    setDetailTab("storyboard")
  }, [storyboardRunningEp, chapters, episodeNumbersOfChapter])

  React.useEffect(() => {
    if (runningEp === null) return
    const target = chapters.find((c) => episodeNumbersOfChapter(c).includes(runningEp))
    if (target) {
      setDetailChapter(target)
    }
    setDetailTab("script")
  }, [runningEp, chapters, episodeNumbersOfChapter])

  // 正文与剧本内容缓存
  const [sourceCache, setSourceCache] = React.useState<Record<number, string>>({})
  const [sourceLoading, setSourceLoading] = React.useState(false)
  const [scriptCache, setScriptCache] = React.useState<Record<number, string>>({})
  const [storyboardView, setStoryboardView] = React.useState<StoryboardView | null>(null)
  const storyboardViewSeqRef = React.useRef(0)
  /** 自动编译去重键：同一组输入只自动触发一次；失败也留键，避免渲染循环重试。 */
  const autoCompileKeyRef = React.useRef<string | null>(null)
  const [scriptLoading, setScriptLoading] = React.useState(false)

  // 复制反馈状态
  const [copiedSource, setCopiedSource] = React.useState(false)
  const [copiedScript, setCopiedScript] = React.useState(false)

  const [copiedSegment, setCopiedSegment] = React.useState<number | null>(null)
  const [copiedSeedance, setCopiedSeedance] = React.useState<number | null>(null)
  const [videoJobs, setVideoJobs] = React.useState<
    Record<number, { status: "submitting" | "queued" | "done" | "error"; url?: string; message?: string }>
  >({})
  // 项目画幅：提示词「格式」行与手工提交设置共用；切换后强制重编译当集
  const [projectFormat, setProjectFormat] = React.useState<{ ratio: string; resolution: string }>({
    ratio: "16:9",
    resolution: "720p",
  })
  const [formatSaving, setFormatSaving] = React.useState(false)

  // 视听分镜主工作台状态：分段卡片流 vs 传统纯逐镜表
  const [storyboardViewMode, setStoryboardViewMode] = React.useState<"segments" | "shots">(() => {
    try {
      const saved = sessionStorage.getItem(`studio:${project}:storyboardViewMode`)
      if (saved === "segments" || saved === "shots") return saved
    } catch {}
    return "segments"
  })

  React.useEffect(() => {
    if (!project) return
    try {
      sessionStorage.setItem(`studio:${project}:storyboardViewMode`, storyboardViewMode)
    } catch {}
  }, [storyboardViewMode, project])
  const [storyboardSegments, setStoryboardSegments] = React.useState<H3SegmentPayload[]>([])
  const [storyboardLoading, setStoryboardLoading] = React.useState(false)
  const [reconfirmRegenOpen, setReconfirmRegenOpen] = React.useState(false)
  const [editingPrompt, setEditingPrompt] = React.useState<Record<number, string>>({})
  const [savingPrompt, setSavingPrompt] = React.useState<Record<number, boolean>>({})
  // 分镜卡行内编辑（即梦式：改中文卡 → 真源更新 → 自动重编译该段提示词）
  const [editingCardSeg, setEditingCardSeg] = React.useState<number | null>(null)
  const [cardDraft, setCardDraft] = React.useState<StoryboardCardDraft | null>(null)
  const [savingCard, setSavingCard] = React.useState<Record<number, boolean>>({})
  const [regeneratingSeg, setRegeneratingSeg] = React.useState<Record<number, boolean>>({})
  const [segmentThinking, setSegmentThinking] = React.useState<Record<number, { text: string; elapsedSec: number; done: boolean }>>({})
  const videoTimers = React.useRef<Record<number, number>>({})
  React.useEffect(() => () => {
    Object.values(videoTimers.current).forEach((timer) => window.clearTimeout(timer))
  }, [])

  const pollVideoTask = React.useCallback(
    async (segId: number, taskId: string, targetFile: string, attempt = 0) => {
      if (attempt > 120) {
        setVideoJobs((prev) => ({ ...prev, [segId]: { status: "error", message: "等待出片超时，请到任务台账查看" } }))
        return
      }
      try {
        const data = await api.getTasksForProject(project)
        const task = data.tasks?.find((item) => item.id === taskId)
        if (task?.status === "done") {
          const target = String(task.meta?.target || targetFile || "")
          const url = `/deliver/videos/${target.split(/[\\/]/).pop()}`
          setVideoJobs((prev) => ({ ...prev, [segId]: { status: "done", url } }))
          return
        }
        if (task?.status === "error" || task?.status === "cancelled") {
          setVideoJobs((prev) => ({
            ...prev,
            [segId]: { status: "error", message: task.error || task.note || "出片失败" },
          }))
          return
        }
      } catch {
        // 台账查询失败不终止渲染，下一轮继续
      }
      videoTimers.current[segId] = window.setTimeout(
        () => void pollVideoTask(segId, taskId, targetFile, attempt + 1),
        3000,
      )
    },
    [project],
  )

  const generateSegmentVideo = React.useCallback(
    async (seg: H3SegmentPayload, format: "h3" | "seedance" = "h3") => {
      if (seg.prompt_state === "stale") {
        setVideoJobs((prev) => ({
          ...prev,
          [seg.segment_id]: {
            status: "error",
            message: seg.prompt_note || "提示词已过期，先重新编译并通过质量门",
          },
        }))
        return
      }
      const prompt = format === "seedance" && seg.seedance_prompt ? seg.seedance_prompt : seg.full_prompt
      setVideoJobs((prev) => ({ ...prev, [seg.segment_id]: { status: "submitting" } }))
      try {
        const res = await api.generateSegmentVideo({
          project,
          ep: seg.ep,
          segment_id: seg.segment_id,
          prompt,
          engine: "comfyui",
        })
        if (!res?.ok) {
          setVideoJobs((prev) => ({
            ...prev,
            [seg.segment_id]: { status: "error", message: res?.error || "出片请求被拒绝" },
          }))
          return
        }
        setVideoJobs((prev) => ({
          ...prev,
          [seg.segment_id]: { status: "queued", message: res.message || `任务 ${res.task_id || ""}` },
        }))
        if (res.task_id) {
          void pollVideoTask(seg.segment_id, String(res.task_id), String(res.target_file || ""))
        }
      } catch (error) {
        setVideoJobs((prev) => ({
          ...prev,
          [seg.segment_id]: {
            status: "error",
            message: error instanceof Error ? error.message : "出片请求失败",
          },
        }))
      }
    },
    [pollVideoTask, project],
  )

  const loadSegments = React.useCallback(
    async (ep: number) => {
      setStoryboardLoading(true)
      try {
        const res = await api.h3Segments(ep, project)
        const segs = res.segments ?? []
        setStoryboardSegments(segs)
        setStoryboardLoading(false)
        return segs
      } catch (err) {
        setStoryboardLoading(false)
        return []
      }
    },
    [project],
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

  // 高性能缓存：已有正式剧本的集号 Set 与正文 Map，O(1) 替代千章下的多次全量数组扫描
  const reviewDoneSet = React.useMemo(() => {
    const s = new Set<number>()
    if (reviewEpisodes) {
      for (const e of reviewEpisodes) {
        if (e.text?.trim()) {
          s.add(e.ep)
        }
      }
    }
    return s
  }, [reviewEpisodes])

  const reviewTextByEp = React.useMemo(() => {
    const m = new Map<number, string>()
    if (reviewEpisodes) {
      for (const e of reviewEpisodes) {
        if (e.text) m.set(e.ep, e.text)
      }
    }
    return m
  }, [reviewEpisodes])

  // 章节状态汇总：按分集计划命中的全部集汇总，不再拿章节号当集号。
  // 计划存在但本章未命中任何 source_spans → 不回退，按 pending 处理。
  const getChapterStatus = React.useCallback(
    (c: ChapterItem): "pending" | "running" | "done" | "failed" => {
      const epNums = episodeNumbersOfChapter(c)
      if (epNums.some((epNum) => runningEp === epNum)) return "running"
      if (epNums.some((epNum) => scriptStatus[epNum] === "running")) return "running"
      if (epNums.some((epNum) => scriptStatus[epNum] === "done")) return "done"
      if (epNums.some((epNum) => scriptStatus[epNum] === "failed")) return "failed"
      if (epNums.some((epNum) => scriptCache[epNum])) return "done"
      if (epNums.some((epNum) => reviewDoneSet.has(epNum))) return "done"
      if (epNums.length === 0) return "pending"
      if (c.status) return c.status
      return "pending"
    },
    [episodeNumbersOfChapter, runningEp, scriptStatus, scriptCache, reviewDoneSet],
  )

  // 同步当前钻取章节的最新状态与元数据
  const currentDetailChapter = React.useMemo(() => {
    if (!detailChapter) return null
    return chapters.find((c) => c.num === detailChapter.num) ?? detailChapter
  }, [chapters, detailChapter])

  const plannedEpisodes = React.useMemo(
    () => (currentDetailChapter ? episodesForChapter(plan, currentDetailChapter.num) : []),
    [currentDetailChapter, plan],
  )
  // 兼容旧测试/旧数据：只在根本没有分集计划时退回章节自带 mapping；
  // 有计划但本章未命中任何 source_spans，就保持 0（明确显示“未进入分集计划”）。
  const legacyEpisode =
    !plan || plan.episodes.length === 0
      ? currentDetailChapter?.episode ?? currentDetailChapter?.num ?? null
      : null
  const selectedDetailEpisode =
    detailEpisode !== null && plannedEpisodes.some((episode) => episode.ep === detailEpisode)
      ? detailEpisode
      : null
  const currentEp = selectedDetailEpisode ?? plannedEpisodes[0]?.ep ?? legacyEpisode ?? 0
  const currentEpisode =
    plannedEpisodes.find((episode) => episode.ep === currentEp) ?? null
  const chapterUnmapped =
    Boolean(currentDetailChapter && plan && plan.episodes.length > 0 && plannedEpisodes.length === 0)
  const currentEpisodeSeconds =
    currentEpisode?.targetSeconds ?? currentEpisode?.seconds ?? null

  /** 切画幅：先落 studio_config，再强制重编译当集提示词（格式行 + 站位随比例变）。 */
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
          toast.success(`画幅已切换为 ${res.ratio} / ${res.resolution}，本集提示词已重编译`)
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
    toast.success(`正在下载第 ${currentEp} 集第 ${segId} 段参考素材包 (ZIP)`)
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

  // 分镜跑完自动刷新分段面板（画布不再接管后，留在本页就能看到新稿；本轮跑哪集刷哪集）
  const prevStoryboardRunningRef = React.useRef<number | null>(null)
  React.useEffect(() => {
    const prev = prevStoryboardRunningRef.current
    prevStoryboardRunningRef.current = storyboardRunningEp ?? null
    if (prev !== null && storyboardRunningEp === null && currentEp !== null && prev === currentEp) {
      void loadSegments(currentEp)
    }
  }, [storyboardRunningEp, currentEp, loadSegments])

  const handleSaveSegmentPrompt = React.useCallback(
    async (segId: number, text: string) => {
      setSavingPrompt((prev) => ({ ...prev, [segId]: true }))
      try {
        const res = await api.updateSegmentPrompt({
          ep: currentEp,
          segment_id: segId,
          prompt: text,
          track: videoModel === "seedance20" ? "seedance" : "h3",
          project,
        })
        if (res.ok && res.segments) {
          setStoryboardSegments(res.segments)
          setEditingPrompt((prev) => {
            const next = { ...prev }
            delete next[segId]
            return next
          })
          toast.success(text.trim() ? `第 ${currentEp} 集第 ${segId} 段手改稿已保存（与分镜卡不同步）` : `第 ${segId} 段手改稿已清除，回到编译稿`)
        } else {
          toast.error(res.error || "保存提示词失败")
        }
      } catch (err) {
        toast.error(`网络异常：${err instanceof Error ? err.message : String(err)}`)
      } finally {
        setSavingPrompt((prev) => ({ ...prev, [segId]: false }))
      }
    },
    [currentEp, project, videoModel],
  )

  const startEditSegmentCard = React.useCallback(
    (seg: H3SegmentPayload) => {
      const shots = (seg.shots || []).map((sh, idx) => {
        const headerParts = splitShotHeader(sh.header || "")
        const estDur = seg.shots?.length ? Math.round(seg.duration_sec / seg.shots.length) : 4
        return {
          no: sh.local_id || idx + 1,
          size: sh.size || headerParts.size,
          move: sh.move || headerParts.move,
          dur_sec: sh.dur_sec ?? estDur,
          action_cn: sh.description || "",
          dialogue_text: sh.dialogue || "",
        }
      })
      setCardDraft({
        summary_cn: seg.summary || "",
        soundscape_cn: seg.soundscape_cn || "",
        music_cn: seg.music_cn || "",
        shots,
      })
      setEditingCardSeg(seg.segment_id)
    },
    [],
  )

  const handleSaveSegmentCard = React.useCallback(
    async (segId: number, force = false) => {
      if (!cardDraft) return
      setSavingCard((prev) => ({ ...prev, [segId]: true }))
      try {
        const res = await api.updateSegmentCard({
          ep: currentEp,
          segment_id: segId,
          summary_cn: cardDraft.summary_cn,
          soundscape_cn: cardDraft.soundscape_cn,
          music_cn: cardDraft.music_cn,
          shots: cardDraft.shots.map((sh) => ({
            no: sh.no,
            size: sh.size,
            move: sh.move,
            dur_sec: sh.dur_sec,
            action_cn: sh.action_cn,
            dialogue: parseDialogueText(sh.dialogue_text),
          })),
          force_clear_override: force,
          project,
        })
        if (res.ok && res.segments) {
          setStoryboardSegments(res.segments)
          setEditingCardSeg(null)
          setCardDraft(null)
          setEditingPrompt((prev) => {
            const next = { ...prev }
            delete next[segId]
            return next
          })
          toast.success(`第 ${segId} 段分镜卡已保存，提示词已自动重新编译`)
        } else if (res.needs_override_clear) {
          setSavingCard((prev) => ({ ...prev, [segId]: false }))
          if (window.confirm("该段有手改提示词稿；保存分镜卡将覆盖手改稿并重新编译，是否继续？")) {
            await handleSaveSegmentCard(segId, true)
          }
          return
        } else {
          toast.error(res.error || "保存分镜卡失败")
        }
      } catch (err) {
        toast.error(`网络异常：${err instanceof Error ? err.message : String(err)}`)
      } finally {
        setSavingCard((prev) => ({ ...prev, [segId]: false }))
      }
    },
    [cardDraft, currentEp, project],
  )

  const handleRegenerateSingleSegment = React.useCallback(
    async (segId: number) => {
      setRegeneratingSeg((prev) => ({ ...prev, [segId]: true }))
      setSegmentThinking((prev) => ({
        ...prev,
        [segId]: { text: "", elapsedSec: 0, done: false },
      }))

      const timerId = window.setInterval(() => {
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
            ep: currentEp,
            segment_id: segId,
            project,
          },
          (event, data) => {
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
        )

        if (res.ok && res.segments) {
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
          toast.success(`第 ${segId} 段分镜与提示词已重新生成！`)
        } else {
          toast.error(res.error || "单段重新规划失败")
        }
      } catch (err) {
        toast.error(`请求异常：${err instanceof Error ? err.message : String(err)}`)
      } finally {
        window.clearInterval(timerId)
        setRegeneratingSeg((prev) => ({ ...prev, [segId]: false }))
        setSegmentThinking((prev) => {
          const current = prev[segId]
          if (!current) return prev
          return { ...prev, [segId]: { ...current, done: true } }
        })
      }
    },
    [currentEp, project],
  )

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
      (runningEp === currentEp ||
        runningEp === currentDetailChapter.num ||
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

  /** 当前钻取集的分镜落账状态（episode / num 两种编号都认） */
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
   * 1. 这一集在这一阶段确实正在跑——running 由状态机派生，停止 / 完成 / 失败都会
   *    随链级终态一起收回；
   * 2. 用户主动点「查看剧作推演 / 推理过程」（forceCanvasEp 命中当前集），且该阶段
   *    确实有落账结果可看，看完由头部「查看正文」退出。
   *
   * 被停止的那一集既没有 running 也没有结果，画布因此自动退回正常视图。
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

  // 当某一章节/集开始运行时，自动跳转进入该章的对应阶段展示 Chain of Thought 推理过程
  React.useEffect(() => {
    if (typeof runningEp === "number") {
      const runChapter = chapters.find((c) => episodeNumbersOfChapter(c).includes(runningEp))
      if (runChapter) {
        setDetailChapter(runChapter)
        setDetailTab("script")
      }
    } else if (typeof assetRunningEp === "number") {
      const runChapter = chapters.find((c) => episodeNumbersOfChapter(c).includes(assetRunningEp))
      if (runChapter) {
        setDetailChapter(runChapter)
        setDetailTab("assets")
      }
    } else if (typeof storyboardRunningEp === "number") {
      const runChapter = chapters.find((c) => episodeNumbersOfChapter(c).includes(storyboardRunningEp))
      if (runChapter) {
        setDetailChapter(runChapter)
        setDetailTab("storyboard")
      }
    }
  }, [runningEp, assetRunningEp, storyboardRunningEp, chapters, episodeNumbersOfChapter])

  // 过滤后的章节列表
  const filteredChapters = React.useMemo(() => {
    const q = search.trim().toLowerCase()
    return chapters.filter((c) => {
      // 搜索筛选
      const matchSearch =
        !q ||
        c.title.toLowerCase().includes(q) ||
        String(c.num).includes(q) ||
        `第${c.num}章`.includes(q)
      if (!matchSearch) return false

      // 状态筛选
      const st = getChapterStatus(c)
      if (statusFilter === "pending") return st === "pending" || st === "failed"
      if (statusFilter === "done") return st === "done"
      return true
    })
  }, [chapters, search, statusFilter, getChapterStatus])

  // 分页计算
  const totalPages = Math.max(1, Math.ceil(filteredChapters.length / PAGE_SIZE))
  const paginatedChapters = React.useMemo(() => {
    const start = (currentPage - 1) * PAGE_SIZE
    return filteredChapters.slice(start, start + PAGE_SIZE)
  }, [filteredChapters, currentPage])

  // 重置分页
  React.useEffect(() => {
    setCurrentPage(1)
  }, [search, statusFilter])

  // 统计数据
  const totalChars = React.useMemo(
    () => chapters.reduce((sum, c) => sum + (c.chars || 0), 0),
    [chapters],
  )
  const doneCount = React.useMemo(
    () => chapters.filter((c) => getChapterStatus(c) === "done").length,
    [chapters, getChapterStatus],
  )

  // 找到选中的章节对象
  const activeChapter = React.useMemo(
    () => chapters.find((c) => c.num === selectedChapter) ?? null,
    [chapters, selectedChapter],
  )

  // 同步外部传入的 reviewEpisodes 到本地缓存
  React.useEffect(() => {
    if (!reviewEpisodes || reviewEpisodes.length === 0) return
    setScriptCache((prev) => {
      const next = { ...prev }
      for (const e of reviewEpisodes) {
        if (e.text) next[e.ep] = e.text
      }
      return next
    })
  }, [reviewEpisodes])

  // 打开剧本创作（正稿/原著）/ 资产提炼 / 视听分镜钻取详情；
  // 兼容旧入口 "source"（原「本章原著」tab）→ 剧本创作 tab 的原著视图
  const handleOpenDetail = React.useCallback(
    (chapter: ChapterItem, tab: DetailTabInput = "script") => {
      onSelectChapter(chapter.num)
      setDetailChapter(chapter)
      setDetailTab(tab === "source" ? "script" : tab)
      setDetailView(tab === "source" ? "source" : "script")
      if (tab !== "source" && onViewScript) {
        const firstEp = episodeNumbersOfChapter(chapter)[0]
        if (firstEp) onViewScript(firstEp)
      }
    },
    [episodeNumbersOfChapter, onSelectChapter, onViewScript],
  )

  // 异步获取当前钻取章节的原著全文（原著视图与对照视图都依赖）
  React.useEffect(() => {
    if (!currentDetailChapter || detailTab !== "script" || detailView === "script") return
    const num = currentDetailChapter.num
    if (sourceCache[num]) return

    let cancelled = false
    setSourceLoading(true)
    api
      .getNovelSource(project, num)
      .then((res) => {
        if (cancelled) return
        const hit = res.chapters?.find((item) => item.no === num)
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

  // 挂载时若传入了 project 且尚未有剧本缓存，预载一次剧本列表填充缓存，秒开已制作章节
  React.useEffect(() => {
    if (!project) return
    let cancelled = false
    api
      .getScriptEpisodes(project)
      .then((res) => {
        if (cancelled) return
        if (res.episodes && res.episodes.length > 0) {
          setScriptCache((prev) => {
            const next = { ...prev }
            for (const item of res.episodes) {
              if (item.ep && item.text) {
                next[item.ep] = item.text
              }
            }
            return next
          })
        }
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [project])

  // 异步获取当前钻取集的剧本正稿（剧本正稿/对照、资产与分镜阶段皆按需预载；纯原著阅读不拉剧本）
  React.useEffect(() => {
    if (
      !currentDetailChapter ||
      (detailTab === "script" && detailView === "source") ||
      currentEp <= 0
    )
      return
    const ep = currentEp
    if (scriptCache[ep]) return

    const fromProps = reviewTextByEp.get(ep)
    if (fromProps) {
      setScriptCache((prev) => ({ ...prev, [ep]: fromProps }))
      return
    }

    let cancelled = false
    setScriptLoading(true)
    Promise.all([
      api.getScriptEpisodes(project).catch(() => ({ ok: false, episodes: [] })),
      api.getEpisodeScript(project, ep).catch(() => ({ ok: false, ep, script_content: "" })),
    ])
      .then(([epsRes, singleRes]) => {
        if (cancelled) return
        setScriptCache((prev) => {
          const next = { ...prev }
          let changed = false
          if (epsRes?.episodes) {
            for (const item of epsRes.episodes) {
              if (item.ep && item.text) {
                next[item.ep] = item.text
                changed = true
              }
            }
          }
          if (singleRes?.script_content) {
            next[ep] = singleRes.script_content
            changed = true
          }
          // 未取到任何内容时保持原引用：否则 effect 依赖 scriptCache 会无限重跑
          return changed ? next : prev
        })
      })
      .finally(() => {
        if (!cancelled) setScriptLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [currentDetailChapter, currentEp, detailTab, detailView, project, reviewEpisodes, scriptCache])

  // 异步获取当前集资产列表（当进入资产页签或外部有资产时）
  const [localAssets, setLocalAssets] = React.useState<Record<number, AssetListItem[]>>({})
  const [assetsLoading, setAssetsLoading] = React.useState(false)

  const refreshLocalAssets = React.useCallback(
    async (ep: number, showLoading = false) => {
      if (showLoading) setAssetsLoading(true)
      try {
        const res = await api.getAssetList(project, ep)
        if (res?.ok && Array.isArray(res.items)) {
          setLocalAssets((prev) => ({ ...prev, [ep]: res.items }))
        }
      } catch {
        // ignore
      } finally {
        if (showLoading) setAssetsLoading(false)
      }
    },
    [project],
  )

  // 每次进入资产 tab 时使用 SWR 策略：有缓存先渲染，静默拉取最新提示词与资产覆盖
  React.useEffect(() => {
    if (!currentDetailChapter || detailTab !== "assets" || currentEp <= 0) return
    const ep = currentEp
    const hasCached = Boolean(localAssets[ep] && localAssets[ep].length > 0)
    void refreshLocalAssets(ep, !hasCached)
  }, [currentDetailChapter, detailTab, refreshLocalAssets])

  // 监听当前集资产提取状态，提取完成后立即拉取最新提示词与资产清单
  const prevAssetRunningRef = React.useRef(isCurrentChapterAssetRunning)
  React.useEffect(() => {
    if (prevAssetRunningRef.current && !isCurrentChapterAssetRunning) {
      void refreshLocalAssets(currentEp, false)
      onRefreshAssetList?.(currentEp)
    }
    prevAssetRunningRef.current = isCurrentChapterAssetRunning
  }, [isCurrentChapterAssetRunning, currentEp, refreshLocalAssets, onRefreshAssetList])

  /**
   * 分镜 tab 的统一视图：镜头列表、模型/提示词/锁状态都从 `/storyboard/view` 读，
   * 不再用剧本解析镜头，也不再用 lock_status 猜模型是否存在。
   */
  React.useEffect(() => {
    if (detailTab !== "storyboard" || !project || currentEp <= 0) {
      setStoryboardView(null)
      return
    }
    let alive = true
    const seq = storyboardViewSeqRef.current + 1
    storyboardViewSeqRef.current = seq
    api.getStoryboardView(currentEp, project)
      .then((view) => {
        if (!alive || storyboardViewSeqRef.current !== seq) return
        if (view?.ok) setStoryboardView(view)
      })
      .catch(() => {
        // 视图失败不阻塞页面：已有缓存/剧本解析仍可显示，状态由预检兜底。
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
    if (!storyboardView || storyboardView.ep !== currentEp) return
    if (!storyboardView.can_compile || storyboardView.prompts_status === "ok") return
    if (promptBusy[currentEp] === true || isCurrentChapterStoryboardRunning) return
    const key = [
      project || "",
      currentEp,
      storyboardView.script?.mtime || "",
      storyboardView.artifacts?.model?.mtime || "",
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

  // 当前钻取集的文本提取：只认当前集号，不拿章节号当别名
  const activeScriptText = React.useMemo(() => {
    if (!currentDetailChapter || currentEp <= 0) return ""
    const ep = currentEp
    return scriptCache[ep] || reviewTextByEp.get(ep) || ""
  }, [currentDetailChapter, currentEp, scriptCache, reviewTextByEp])

  const activeSourceText = React.useMemo(() => {
    if (!currentDetailChapter) return ""
    const num = currentDetailChapter.num
    return sourceCache[num] || currentDetailChapter.excerpt || ""
  }, [currentDetailChapter, sourceCache])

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

  const scriptMetaLabel = React.useMemo(() => {
    const parts: string[] = [`第 ${currentEp} 集短剧正稿`]
    if (scriptStats.chars > 0) parts.push(`${scriptStats.chars.toLocaleString()} 字`)
    if (scriptStats.scenes > 0) parts.push(`${scriptStats.scenes} 场`)
    if (scriptStats.roles > 0) parts.push(`${scriptStats.roles} 个角色`)
    if (currentEpisodeSeconds) parts.push(`约 ${currentEpisodeSeconds} 秒`)
    return parts.join(" · ")
  }, [currentEp, scriptStats, currentEpisodeSeconds])

  // 同步外部 assetLists 到 localAssets，保证钻取面板状态保持最新
  React.useEffect(() => {
    if (assetLists?.[currentEp]?.items) {
      setLocalAssets((prev) => ({ ...prev, [currentEp]: assetLists[currentEp].items || [] }))
    }
  }, [assetLists, currentEp])

  // 当前钻取集的资产条目提取与分类
  const activeAssetItems = React.useMemo(() => {
    if (localAssets[currentEp] && localAssets[currentEp].length > 0) {
      return localAssets[currentEp]
    }
    const fromProp = assetLists?.[currentEp]?.items
    if (fromProp && fromProp.length > 0) return fromProp
    return []
  }, [assetLists, currentEp, localAssets])

  // 当前钻取集的视听分镜逐镜解析
  const parsedStoryboardShots = React.useMemo(() => {
    return parseScriptStoryboardShots(activeScriptText)
  }, [activeScriptText])

  const effectiveShots = React.useMemo(() => {
    if (storyboardView?.ep === currentEp && storyboardView.display?.shots?.length) {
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

  /** 提示词徽标：补全/刷新有自己的文案；普通 promptBusy 就是自动生成在跑。 */
  const promptBadge = React.useMemo(() => {
    if (promptBusy[currentEp] === true && completionEp !== currentEp && refreshingEp !== currentEp) {
      return { label: "正在生成出片提示词…", tone: "muted" as const }
    }
    return promptStateLabel(promptStatus[currentEp] ?? "missing", promptPreflight[currentEp])
  }, [promptBusy, currentEp, completionEp, refreshingEp, promptStatus, promptPreflight])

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

  /* ---- 详情视图复用片段：剧本阶段空态（StageEmpty 统一出口）与分镜菜单可见性 ---- */
  const scriptPendingEmpty = (
    <StageEmpty
      icon={Film}
      title={chapterUnmapped ? "本章未进入分集计划" : `本章剧本尚未生成（第 ${currentEp} 集）`}
      description={
        chapterUnmapped
          ? "请先在分集规划中把本章纳入某一集，再生成剧本；未进入计划的章不能拿章节号冒充集号。"
          : `点击下方按钮，AI 将根据本章《${currentDetailChapter?.title ?? ""}》（约 ${
              currentDetailChapter?.chars?.toLocaleString() ?? 0
            } 字）自动提炼戏剧冲突、人物对话，并输出第 ${currentEp} 集${
              currentEpisodeSeconds ? `约 ${currentEpisodeSeconds} 秒` : ""
            }标准化短剧正稿。`
      }
      action={{
        label: chapterUnmapped ? "请先完成分集规划" : "开始生成本章剧本",
        disabled: disabled || runningEp !== null || chapterUnmapped,
        disabledReason: chapterUnmapped
          ? "本章尚未进入任何一集的分集计划，先生成或调整分集规划"
          : undefined,
        onClick: () => {
          if (!currentDetailChapter) return
          setDetailTab("script")
          setDetailView("script")
          onStartChapter(currentDetailChapter, false, currentEpisode?.ep)
        },
      }}
    />
  )

  const scriptMissingEmpty = (
    <StageEmpty
      icon={Film}
      title="未能读取到本集剧本正稿文件"
      description="剧本文件可能已被移动或尚未落盘；重新生成一次即可恢复，不影响原著正文与资产。"
      action={{
        label: "重新生成剧本",
        onClick: () => {
          if (!currentDetailChapter) return
          setDetailTab("script")
          setDetailView("script")
          onStartChapter(currentDetailChapter, true, currentEpisode?.ep)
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
        第 {currentEp} 集剧本生成未完成
      </h3>
      <p className="text-ui-label text-muted-foreground max-w-md">
        生成过程中未通过前置检查或模型连接超时。您可以点击下方按钮重新发起生成，章节原著正文与已解析章节不受影响。
      </p>
      <Button
        size="sm"
        disabled={disabled || runningEp !== null || !currentDetailChapter}
        onClick={() => {
          if (!currentDetailChapter) return
          setDetailTab("script")
          setDetailView("script")
          onStartChapter(currentDetailChapter, true, currentEpisode?.ep)
        }}
        className="mt-2"
      >
        <RotateCcw className="mr-1.5 size-3.5" />
        重新生成第 {currentEp} 集剧本
      </Button>
    </div>
  )

  const hasPromptViews = promptStatus[currentEp] === "ok"

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col gap-2">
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
        <div className="flex h-full min-h-0 flex-1 flex-col gap-2">
          {/* 顶栏：返回上一页、章节标题、页签切换 */}
          <div className="flex flex-wrap items-center justify-between gap-2.5 rounded-lg border border-border/60 bg-card px-3 py-2 shadow-xs">
            <div className="flex items-center gap-2 min-w-0">
              <Button
                size="xs"
                variant="ghost"
                onClick={() => setDetailChapter(null)}
                className="gap-1 shrink-0 text-muted-foreground hover:text-foreground"
              >
                <ChevronLeft className="size-3.5" />
                返回章节列表
              </Button>
              <Separator orientation="vertical" className="h-4 shrink-0" />
              <div className="flex items-center gap-2 min-w-0">
                <BookOpen className="size-3.5 text-primary shrink-0" />
                <TooltipHint hint={currentDetailChapter.title}>
                  <span className="text-ui-body font-semibold truncate">
                    {currentDetailChapter.num === 0 ? "序章" : `第 ${currentDetailChapter.num} 章`} ·{" "}
                    {currentDetailChapter.title}
                  </span>
                </TooltipHint>

                {/* 次级元数据：字数、规划方式、分集对照（轻量排版，避免胶囊堆叠） */}
                <div className="flex items-center gap-1.5 text-ui-micro text-muted-foreground shrink-0 font-sans">
                  <span className="font-mono tabular-nums">
                    {currentDetailChapter.chars
                      ? `${currentDetailChapter.chars.toLocaleString()} 字`
                      : "—"}
                  </span>
                  {plan?.planningMethod === "chapter_direct" ? (
                    <>
                      <span className="text-muted-foreground/40">·</span>
                      <TooltipHint hint="当前分集计划是一章一集的快速草稿；要按剧情切集，请在分集规划里重做">
                        <span className="cursor-help text-muted-foreground hover:text-foreground">
                          快速草稿 · 一章一集
                        </span>
                      </TooltipHint>
                    </>
                  ) : null}
                  {chapterUnmapped ? (
                    <>
                      <span className="text-muted-foreground/40">·</span>
                      <span className="text-destructive font-medium font-mono tabular-nums">
                        未进入分集计划
                      </span>
                    </>
                  ) : plannedEpisodes.length > 1 ? (
                    <>
                      <span className="text-muted-foreground/40">·</span>
                      <Select
                        value={String(currentEp)}
                        onValueChange={(value) => setDetailEpisode(Number(value))}
                      >
                        <SelectTrigger className="h-6 w-auto min-w-20 gap-1 border-input bg-background/60 px-1.5 text-ui-micro">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {plannedEpisodes.map((episode) => (
                            <SelectItem key={episode.ep} value={String(episode.ep)}>
                              对应第 {episode.ep} 集
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </>
                  ) : (
                    <>
                      <span className="text-muted-foreground/40">·</span>
                      <span className="font-mono tabular-nums">
                        {currentEp > 0 ? `对应第 ${currentEp} 集` : "未分集"}
                      </span>
                    </>
                  )}
                </div>

                {/* 主状态徽标：单一醒目展示，层级清晰 */}
                {runningEp === currentEp ||
                runningEp === currentDetailChapter.num ||
                getChapterStatus(currentDetailChapter) === "running" ? (
                  <Badge
                    variant="default"
                    size="sm"
                    className="gap-1 animate-pulse px-1.5 shrink-0"
                  >
                    <Spinner className="size-3" />
                    正在写剧本
                  </Badge>
                ) : getChapterStatus(currentDetailChapter) === "done" ? (
                  <Badge
                    variant="secondary"
                    size="sm"
                    className="gap-1 text-success-strong bg-success/10 px-1.5 shrink-0"
                  >
                    <CheckCircle2 className="size-3 text-success-strong" />
                    已生成剧本
                  </Badge>
                ) : getChapterStatus(currentDetailChapter) === "failed" ? (
                  <Badge variant="destructive" size="sm" className="px-1.5 shrink-0">
                    生成失败
                  </Badge>
                ) : (
                  <Badge
                    variant="outline"
                    size="sm"
                    className="text-muted-foreground px-1.5 shrink-0"
                  >
                    待开始
                  </Badge>
                )}
              </div>
            </div>

            {/* 创作三阶段流程步进器（剧本创作（含原著对照） ➔ 资产 ➔ 分镜） */}
            <Tabs
              value={detailTab}
              onValueChange={(val: any) => {
                setDetailTab(val)
                // 离开剧本创作 tab = 收起用户主动打开的推演画布；
                // 生成中的画布随 running 派生显示，不需要在这里额外打开
                if (val !== "script") setForceCanvasEp(null)
              }}
              className="shrink-0 overflow-x-auto no-scrollbar"
            >
              <TabsList className="h-8 p-1 bg-muted/60 border border-border/40">
                {/* 1. 剧本创作（原著对照 + 改编剧本正稿） */}
                <TabsTrigger value="script" className={stageTriggerCls}>
                  <Film className="size-3.5" />
                  <span>1. 剧本创作</span>
                  {isCurrentChapterScriptRunning ? (
                    <span className="size-1.5 rounded-full bg-primary animate-ping" />
                  ) : getChapterStatus(currentDetailChapter) === "done" ? (
                    <CheckCircle2 className="size-3 text-muted-foreground" />
                  ) : null}
                </TabsTrigger>

                {/* 2. 资产库 */}
                <TabsTrigger value="assets" className={stageTriggerCls}>
                  <Sparkles className="size-3.5" />
                  <span>2. 资产库</span>
                  {isCurrentChapterAssetRunning ? (
                    <span className="size-1.5 rounded-full bg-primary animate-ping" />
                  ) : activeAssetItems.length > 0 || (assetCountForEp?.(currentEp) ?? 0) > 0 ? (
                    <Badge
                      variant="secondary"
                      size="sm"
                      className="px-1.5 text-ui-micro font-mono bg-secondary/80 border border-border/40"
                    >
                      {assetCountForEp?.(currentEp) || activeAssetItems.length}项
                    </Badge>
                  ) : null}
                </TabsTrigger>

                {/* 3. 视听分镜 */}
                <TabsTrigger value="storyboard" className={stageTriggerCls}>
                  <Clapperboard className="size-3.5" />
                  <span>3. 视听分镜</span>
                  {isCurrentChapterStoryboardRunning ? (
                    <span className="size-1.5 rounded-full bg-primary animate-ping" />
                  ) : effectiveShots.length > 0 || hasStoryboardForEp?.(currentEp) ? (
                    <Badge
                      variant="secondary"
                      size="sm"
                      className="px-1.5 text-ui-micro font-mono bg-secondary/80 border border-border/40"
                    >
                      {effectiveShots.length ? `${effectiveShots.length}镜` : "已生成"}
                    </Badge>
                  ) : null}
                </TabsTrigger>
              </TabsList>
            </Tabs>
          </div>


          {/* 内容展示区：各视图自带内容头（标题/状态 + 动作），动作与内容绑定 */}
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-lg border bg-card">
            {detailTab === "script" ? (
              <div className="flex min-h-0 flex-1 flex-col">
                {/* 内容头：视图切换 + 元信息 | 动作 */}
                <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5 border-b border-border/60 px-3 py-2">
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    {canvasScriptShown ? (
                      // 推演画布接管内容区：标题 + 流式状态，退出入口在右侧
                      <>
                        <span className="text-ui-label font-medium text-foreground whitespace-nowrap">
                          {isCurrentChapterScriptRunning
                            ? `第 ${currentEp} 集 · AI 实时撰写中`
                            : `第 ${currentEp} 集 · 剧作推演`}
                        </span>
                        {isCurrentChapterScriptRunning ? (
                          <Badge
                            variant="outline"
                            size="sm"
                            className="gap-1 border-primary/40 text-primary animate-pulse font-mono shrink-0"
                          >
                            <span className="size-1.5 rounded-full bg-primary animate-ping" />
                            实时流式撰写中
                          </Badge>
                        ) : null}
                      </>
                    ) : (
                      <>
                        {/* 三态视图切换：正稿 / 原著对照 / 原著 */}
                        <ToggleGroup
                          type="single"
                          size="sm"
                          variant="outline"
                          spacing={0}
                          value={detailView}
                          onValueChange={(val) => {
                            if (val) setDetailView(val as DetailScriptView)
                          }}
                          className="shrink-0"
                        >
                          <ToggleGroupItem value="script" className="h-7 gap-1 px-2.5 text-ui-label">
                            <Film className="size-3" />
                            剧本
                          </ToggleGroupItem>
                          <ToggleGroupItem value="compare" className="h-7 gap-1 px-2.5 text-ui-label">
                            <Columns2 className="size-3" />
                            对照
                          </ToggleGroupItem>
                          <ToggleGroupItem value="source" className="h-7 gap-1 px-2.5 text-ui-label">
                            <BookOpen className="size-3" />
                            原著
                          </ToggleGroupItem>
                        </ToggleGroup>
                        <span className="text-ui-label text-muted-foreground min-w-0 truncate">
                          {detailView === "source"
                            ? `原著正文 · ${
                                activeSourceText
                                  ? `${activeSourceText.length.toLocaleString()} 字`
                                  : currentDetailChapter.chars
                                    ? `${currentDetailChapter.chars.toLocaleString()} 字`
                                    : "—"
                              }`
                            : scriptMetaLabel}
                        </span>
                      </>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0 flex-wrap justify-end">
                    {detailView === "source" && !canvasScriptShown ? (
                      // 原著视图：复制原文 + 阶段推进
                      <>
                        <CopyButton
                          label="复制原文"
                          copied={copiedSource}
                          onCopy={handleCopySource}
                          disabled={!activeSourceText}
                        />
                        {getChapterStatus(currentDetailChapter) !== "done" ? (
                          <Button
                            size="xs"
                            disabled={disabled || runningEp !== null}
                            onClick={() => {
                              setDetailView("script")
                              onStartChapter(currentDetailChapter, false, currentEpisode?.ep)
                            }}
                          >
                            <Play className="size-3 fill-current" />
                            以此章写剧本
                          </Button>
                        ) : (
                          <Button size="xs" onClick={() => setDetailView("script")} className="gap-1">
                            <Film className="size-3" />
                            下一步：改编剧本
                            <ArrowRight className="size-3" />
                          </Button>
                        )}
                      </>
                    ) : (
                      // 正稿 / 对照视图：推演、复制、重新生成与下一步
                      <>
                        {canvasScriptShown &&
                        scriptResultSettled(currentDetailChapter) &&
                        !isCurrentChapterScriptRunning ? (
                          <Button
                            size="xs"
                            variant="outline"
                            onClick={() => setForceCanvasEp(null)}
                            className="gap-1"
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
                            className="gap-1 text-muted-foreground hover:text-foreground"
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
                                className="text-muted-foreground hover:text-destructive"
                                disabled={disabled || runningEp !== null}
                                onClick={() => {
                                  setDetailView("script")
                                  onStartChapter(currentDetailChapter, true, currentEpisode?.ep)
                                }}
                              >
                                <RotateCcw className="size-3" />
                                重新生成
                              </Button>
                            </TooltipTrigger>
                            <TooltipContent>重新生成这一集剧本，将覆盖现有正稿</TooltipContent>
                          </Tooltip>
                        ) : getChapterStatus(currentDetailChapter) === "failed" ? (
                          <Button
                            size="xs"
                            variant="outline"
                            disabled={disabled || runningEp !== null}
                            onClick={() => {
                              setDetailView("script")
                              onStartChapter(currentDetailChapter, true, currentEpisode?.ep)
                            }}
                          >
                            <RotateCcw className="size-3" />
                            重试生成
                          </Button>
                        ) : null}
                        {getChapterStatus(currentDetailChapter) === "done" &&
                        !isCurrentChapterScriptRunning ? (
                          <Button
                            size="xs"
                            onClick={() => {
                              setDetailTab("assets")
                              if (
                                !hasAssetsForEp?.(currentEp) &&
                                activeAssetItems.length === 0 &&
                                onStartAssetExtract
                              ) {
                                setForceCanvasEp({ ep: currentEp, mode: "asset" })
                                onStartAssetExtract(currentEp, false)
                              }
                            }}
                            className="gap-1"
                          >
                            <Sparkles className="size-3" />
                            下一步：进入资产库
                            <ArrowRight className="size-3" />
                          </Button>
                        ) : null}
                      </>
                    )}
                  </div>
                </div>

                {/* 内容体：推演画布 / 正稿 / 对照 / 原著 */}
                {canvasScriptShown ? (
                  <div className="min-h-0 flex-1">
                    <ChapterScriptLiveCanvas
                      chapter={currentDetailChapter}
                      streamMessages={streamMessages}
                      streamRequest={streamRequest}
                      streamingActive={streamingActive || isCurrentChapterScriptRunning}
                      isAssetExtract={false}
                      isStoryboard={false}
                      onStop={handleStop}
                      isCancelling={isCancelling}
                      onSwitchToScript={() => {
                        setForceCanvasEp(null)
                        void refreshLocalAssets(currentEp, false)
                        onRefreshAssetList?.(currentEp)
                      }}
                      onOpenAssetManage={onOpenAssetManage}
                      onStartStoryboard={onStartStoryboard}
                      /* 按当前失败集透传一键重试：非运行中且当前集剧本确为 failed 才挂出按钮 */
                      onRetryScript={
                        currentDetailChapter &&
                        !isCurrentChapterScriptRunning &&
                        scriptStatus[currentEp] === "failed"
                          ? onRetryScript
                          : undefined
                      }
                    />
                  </div>
                ) : detailView === "source" ? (
                  // 原著全文阅读
                  sourceLoading && !activeSourceText ? (
                    <div className="flex h-full min-h-0 flex-1 flex-col items-center justify-center gap-3 p-8">
                      <Spinner className="size-6 text-primary" />
                      <p className="text-ui-label text-muted-foreground">正在加载原著正文…</p>
                    </div>
                  ) : (
                    <ScrollArea className="min-h-0 flex-1">
                      <div className="mx-auto max-w-3xl p-6">
                        <h2 className="text-ui-title font-bold text-foreground mb-4 pb-2 border-b">
                          {currentDetailChapter.num === 0
                            ? "序章"
                            : `第 ${currentDetailChapter.num} 章`}{" "}
                          {currentDetailChapter.title}
                        </h2>
                        <div className="text-ui-body font-sans text-foreground/90 whitespace-pre-wrap leading-relaxed space-y-4">
                          {activeSourceText || "（暂无正文内容）"}
                        </div>
                        {!sourceCache[currentDetailChapter.num] && currentDetailChapter.excerpt ? (
                          <div className="mt-6 rounded-md border border-dashed border-border/70 bg-muted/20 p-3 text-ui-label text-muted-foreground">
                            提示：当前展示本章摘要预览。点击「以此章写剧本」时，AI
                            将直接从小说文件中深入解析本章全部正文细节。
                          </div>
                        ) : null}
                      </div>
                    </ScrollArea>
                  )
                ) : detailView === "compare" ? (
                  // 原著对照：左原著灰底窄栏 + 右剧本，翻译工作台式并排阅读
                  <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
                    <div className="min-h-0 overflow-hidden border-b border-border/60 bg-muted/20 lg:border-b-0 lg:border-r">
                      <ScrollArea className="h-full">
                        <div className="p-4">
                          <h3 className="mb-3 border-b border-border/50 pb-1.5 text-ui-label font-semibold text-foreground">
                            原著 ·{" "}
                            {currentDetailChapter.num === 0
                              ? "序章"
                              : `第 ${currentDetailChapter.num} 章`}{" "}
                            {currentDetailChapter.title}
                          </h3>
                          {sourceLoading && !activeSourceText ? (
                            <p className="flex items-center gap-2 text-ui-label text-muted-foreground">
                              <Spinner className="size-3.5" /> 正在加载原著正文…
                            </p>
                          ) : (
                            <p className="text-ui-label leading-6 text-foreground/80 whitespace-pre-wrap break-words">
                              {activeSourceText || "（暂无正文内容）"}
                            </p>
                          )}
                        </div>
                      </ScrollArea>
                    </div>
                    <div className="flex min-h-0 flex-col overflow-hidden">
                      {activeScriptText ? (
                        <ScrollArea className="min-h-0 flex-1">
                          <div className="mx-auto max-w-3xl">
                            <ScriptReader text={activeScriptText} />
                          </div>
                        </ScrollArea>
                      ) : getChapterStatus(currentDetailChapter) === "done" ? (
                        scriptLoading && !activeScriptText ? (
                          <div className="flex h-full flex-col items-center justify-center gap-3 p-8">
                            <Spinner className="size-6 text-primary" />
                            <p className="text-ui-label text-muted-foreground">正在读取剧本正稿…</p>
                          </div>
                        ) : (
                          scriptMissingEmpty
                        )
                      ) : getChapterStatus(currentDetailChapter) === "failed" ? (
                        scriptFailedEmpty
                      ) : (
                        scriptPendingEmpty
                      )}
                    </div>
                  </div>
                ) : getChapterStatus(currentDetailChapter) === "done" ? (
                  scriptLoading && !activeScriptText ? (
                    <div className="flex h-full flex-col items-center justify-center gap-3 p-8">
                      <Spinner className="size-6 text-primary" />
                      <p className="text-ui-label text-muted-foreground">正在读取剧本正稿…</p>
                    </div>
                  ) : activeScriptText ? (
                    <ScrollArea className="min-h-0 flex-1">
                      <div className="mx-auto max-w-3xl">
                        <ScriptReader text={activeScriptText} />
                      </div>
                    </ScrollArea>
                  ) : (
                    scriptMissingEmpty
                  )
                ) : getChapterStatus(currentDetailChapter) === "failed" ? (
                  scriptFailedEmpty
                ) : (
                  scriptPendingEmpty
                )}
              </div>
            ) : detailTab === "assets" ? (
              // 资产阶段：流式 LiveCanvas vs 现代 AI 资产图库
              canvasAssetShown ? (
                <div className="flex min-h-0 flex-1 flex-col">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 px-3 py-2">
                    <div className="flex min-w-0 items-center gap-2">
                      <span className="text-ui-label font-medium text-foreground whitespace-nowrap">
                        第 {currentEp} 集 · 资产深度提炼推演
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
                      {onStartAssetExtract ? (
                        <Button
                          size="xs"
                          variant="ghost"
                          disabled={isCurrentChapterAssetRunning || disabled || runningEp !== null}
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
                      isAssetExtract={true}
                      isStoryboard={false}
                      existingAssets={activeAssetItems}
                      onStop={handleStop}
                      isCancelling={isCancelling}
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
                <div className="min-h-0 flex-1">
                  <AssetGalleryPanel
                  project={project}
                  ep={currentEp}
                  dramaName={dramaName}
                  items={activeAssetItems as any}
                  locked={Boolean(assetLists?.[currentEp]?.locked)}
                  loading={assetsLoading}
                  extracting={isCurrentChapterAssetRunning}
                  canRun={!disabled && runningEp === null && !isCurrentChapterAssetRunning}
                  onExtract={(force) => {
                    if (onStartAssetExtract) {
                      onStartAssetExtract(currentEp, force)
                    }
                  }}
                  onViewInference={() => {
                    setForceCanvasEp({ ep: currentEp, mode: "asset" })
                  }}
                  onUpdate={async (updatedItems) => {
                    if (onUpdateAssetList) {
                      await onUpdateAssetList(currentEp, updatedItems)
                    } else {
                      await api.updateAssetList(project, currentEp, updatedItems)
                    }
                    try {
                      const res = await api.getAssetList(project, currentEp)
                      if (res && res.items) {
                        setLocalAssets((prev) => ({ ...prev, [currentEp]: res.items }))
                      }
                    } catch {
                      // ignore getAssetList error
                    }
                  }}
                  onToggleLock={async (newLocked) => {
                    if (onToggleAssetLock) {
                      await onToggleAssetLock(currentEp, newLocked)
                    } else {
                      const res = newLocked
                        ? await api.lockAssetList(project, currentEp)
                        : await api.unlockAssetList(project, currentEp)
                      setLocalAssets((prev) => ({ ...prev, [currentEp]: res.items }))
                    }
                  }}
                  onRefresh={() => {
                    onRefreshAssetList?.(currentEp)
                    void api.getAssetList(project, currentEp).then((res) => {
                      if (res && res.items) {
                        setLocalAssets((prev) => ({ ...prev, [currentEp]: res.items }))
                      }
                    })
                  }}
                  styleLabel={styleLabel}
                  onOpenStylePicker={onOpenStylePicker}
                  styleReady={styleReady}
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
                  onViewInference={() => setForceCanvasEp({ ep: currentEp, mode: "asset" })}
                  />
                </div>
              )
            ) : detailTab === "storyboard" ? (
              <div className="flex min-h-0 flex-1 flex-col">
                {/* 视听分镜顶部控制栏 */}
                <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5 border-b border-border/60 px-3 py-2">
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <span className="text-ui-label font-medium text-foreground whitespace-nowrap">
                      {storyboardSegments.length > 0
                        ? `共 ${storyboardSegments.length} 个分段 · 约 ${
                            Math.round(storyboardSegments.reduce((acc, s) => acc + (s.duration_sec || 15), 0))
                          } 秒`
                        : effectiveShots.length > 0
                          ? `共 ${effectiveShots.length} 镜`
                          : "分镜镜头"}
                    </span>
                    <StoryboardProvenance
                      generatedAt={storyboardView?.artifacts?.model?.generated_at}
                      model={storyboardView?.artifacts?.model?.model}
                      stale={storyboardView?.stale}
                      running={isCurrentChapterStoryboardRunning}
                    />
                    {isCurrentChapterStoryboardRunning ? (
                      <Badge
                        variant="outline"
                        size="sm"
                        className="gap-1 border-primary/40 text-primary animate-pulse font-mono shrink-0"
                      >
                        <span className="size-1.5 rounded-full bg-primary animate-ping" />
                        分镜与提示词实时规划中
                      </Badge>
                    ) : null}

                    {/* 提示词状态 Badge */}
                    {(storyboardSegments.length > 0 || effectiveShots.length > 0 || promptPreflight[currentEp]) ? (
                      promptPreflight[currentEp]?.prompts_note ? (
                        <Tooltip>
                          <TooltipTrigger asChild>
                            <Badge
                              variant={promptBadge.tone}
                              className="text-ui-label shrink-0 cursor-default"
                            >
                              {promptBadge.label}
                            </Badge>
                          </TooltipTrigger>
                          <TooltipContent className="max-w-72">
                            {promptPreflight[currentEp]?.prompts_note}
                          </TooltipContent>
                        </Tooltip>
                      ) : (
                        <Badge
                          variant={promptBadge.tone}
                          className="text-ui-label shrink-0"
                        >
                          {promptBadge.label}
                        </Badge>
                      )
                    ) : null}

                    {/* 资产失效提醒 */}
                    {(storyboardStaleShots[currentEp] ?? 0) > 0 ? (
                      <div className="flex items-center gap-1.5 rounded-md border border-destructive/40 bg-destructive/10 px-2 py-0.5 text-ui-label text-destructive shrink-0">
                        <AlertCircle className="size-3 shrink-0" />
                        <span>{`资产清单改动：${storyboardStaleShots[currentEp]} 个镜头建议重出`}</span>
                        <Button
                          size="xs"
                          variant="outline"
                          className="h-6 cursor-pointer"
                          onClick={() => setReconfirmRegenOpen(true)}
                        >
                          重新规划
                        </Button>
                      </div>
                    ) : null}
                  </div>

                  <div className="flex items-center gap-2 shrink-0 flex-wrap justify-end">
                    {/* 视图模式切换：分段卡片流 vs 传统逐镜成稿 */}
                    {storyboardSegments.length > 0 && effectiveShots.length > 0 && !isCurrentChapterStoryboardRunning && !canvasStoryboardShown && (
                      <div className="flex items-center rounded-lg border border-border/60 bg-muted/40 p-0.5">
                        <button
                          type="button"
                          className={cn(
                            "px-2.5 py-1 text-ui-micro font-medium rounded-md transition-all cursor-pointer",
                            storyboardViewMode === "segments"
                              ? "bg-card text-foreground shadow-xs font-semibold"
                              : "text-muted-foreground hover:text-foreground"
                          )}
                          onClick={() => setStoryboardViewMode("segments")}
                        >
                          分段与出片 ({storyboardSegments.length}段)
                        </button>
                        <button
                          type="button"
                          className={cn(
                            "px-2.5 py-1 text-ui-micro font-medium rounded-md transition-all cursor-pointer",
                            storyboardViewMode === "shots"
                              ? "bg-card text-foreground shadow-xs font-semibold"
                              : "text-muted-foreground hover:text-foreground"
                          )}
                          onClick={() => setStoryboardViewMode("shots")}
                        >
                          逐镜成稿 ({effectiveShots.length}镜)
                        </button>
                      </div>
                    )}

                    {/* 快速切换出片模型 */}
                    <div className="flex items-center gap-1.5 border-l border-border/60 pl-2">
                      <span className="text-ui-micro text-muted-foreground font-medium whitespace-nowrap">出片模型:</span>
                      <Select
                        value={videoModel}
                        onValueChange={(val) => onVideoModelChange?.(val as VideoModel)}
                        disabled={videoModelLocked || isCurrentChapterStoryboardRunning}
                      >
                        <SelectTrigger size="sm" className="h-7 w-32 text-ui-micro font-medium">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {VIDEO_MODEL_OPTIONS.map((opt) => (
                            <SelectItem key={opt.value} value={opt.value} className="text-ui-micro">
                              {opt.label}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>

                    {/* 画幅：与提示词「格式」行同源；切换后强制重编译当集 */}
                    <div className="flex items-center gap-1.5">
                      <span className="text-ui-micro text-muted-foreground font-medium whitespace-nowrap">画幅:</span>
                      <Select
                        value={projectFormat.ratio}
                        onValueChange={(val) => void handleFormatChange(val, projectFormat.resolution)}
                        disabled={formatSaving || videoModelLocked || isCurrentChapterStoryboardRunning}
                      >
                        <SelectTrigger size="sm" className="h-7 w-20 text-ui-micro font-medium">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {[
                            { value: "16:9", label: "16:9 横" },
                            { value: "9:16", label: "9:16 竖" },
                            { value: "4:3", label: "4:3 横" },
                            { value: "3:4", label: "3:4 竖" },
                            { value: "1:1", label: "1:1 方" },
                            { value: "21:9", label: "21:9 宽" },
                          ].map((opt) => (
                            <SelectItem key={opt.value} value={opt.value} className="text-ui-micro">
                              {opt.label}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                      <Select
                        value={projectFormat.resolution}
                        onValueChange={(val) => void handleFormatChange(projectFormat.ratio, val)}
                        disabled={formatSaving || videoModelLocked || isCurrentChapterStoryboardRunning}
                      >
                        <SelectTrigger size="sm" className="h-7 w-[4.5rem] text-ui-micro font-medium">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {["480p", "720p", "1080p", "4k"].map((res) => (
                            <SelectItem key={res} value={res} className="text-ui-micro">
                              {res}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>

                    {/* 显眼的【重新分镜】主按钮（已有分镜时常驻，解决无重新分镜问题） */}
                    {(storyboardSegments.length > 0 || effectiveShots.length > 0) && onStartStoryboard && (
                      <Button
                        size="xs"
                        variant="outline"
                        disabled={isCurrentChapterStoryboardRunning || runningEp === currentEp}
                        onClick={() => setReconfirmRegenOpen(true)}
                        className="gap-1 text-primary border-primary/40 hover:bg-primary/10 cursor-pointer"
                        title="点击重新规划本集全部镜头与出片提示词"
                      >
                        <RefreshCw className="size-3" />
                        重新分镜
                      </Button>
                    )}

                    {/* 推演画布手动入口（唯一入口）：运行中或已有分段/落账结果时可见，
                        画布打开时变为「查看正文」退出。原「推演过程」按钮与本按钮同义，已合并到这里。 */}
                    {currentEp !== null &&
                      (isCurrentChapterStoryboardRunning ||
                        currentStoryboardStatus === "done" ||
                        currentStoryboardStatus === "failed" ||
                        storyboardSegments.length > 0 ||
                        effectiveShots.length > 0) &&
                      (canvasStoryboardShown ? (
                        <Button
                          size="xs"
                          variant="ghost"
                          onClick={() => setForceCanvasEp(null)}
                          className="gap-1 text-muted-foreground hover:text-foreground cursor-pointer"
                          title="退出推演画布，回到分段工坊"
                        >
                          <Eye className="size-3" />
                          查看正文
                        </Button>
                      ) : (
                        <Button
                          size="xs"
                          variant="ghost"
                          onClick={() => setForceCanvasEp({ ep: currentEp, mode: "storyboard" })}
                          className="gap-1 text-muted-foreground hover:text-foreground cursor-pointer"
                          title="查看本轮分镜的模型推演过程（流式中文分镜卡草稿）"
                        >
                          <Brain className="size-3" />
                          查看推演
                        </Button>
                      ))}

                    {/* 尚未生成分镜时的主生成按钮 */}
                    {storyboardSegments.length === 0 &&
                      effectiveShots.length === 0 &&
                      getChapterStatus(currentDetailChapter) === "done" &&
                      onStartStoryboard &&
                      !isCurrentChapterStoryboardRunning && (
                        <Button
                          size="xs"
                          variant="default"
                          disabled={
                            runningEp === currentEp ||
                            (storyboardRunningEp !== null && storyboardRunningEp !== undefined
                              && storyboardRunningEp === currentEp)
                          }
                          onClick={() => {
                            setForceCanvasEp({ ep: currentEp, mode: "storyboard" })
                            onStartStoryboard(currentEp)
                          }}
                          className="gap-1 cursor-pointer bg-primary hover:bg-primary/90 text-primary-foreground"
                        >
                          <Clapperboard className="size-3" />
                          一键生成分镜与提示词
                        </Button>
                      )}

                    {/* 补全缺失内容入口 */}
                    {onCompleteStoryboard && canCompleteStoryboard(promptPreflight[currentEp]) ? (
                      <Button
                        size="xs"
                        variant="outline"
                        disabled={promptBusy[currentEp] === true}
                        onClick={() => onCompleteStoryboard(currentEp)}
                        className="gap-1 cursor-pointer"
                      >
                        {promptBusy[currentEp] === true ? (
                          <>
                            <Spinner className="size-3" />
                            正在补全…
                          </>
                        ) : (
                          <>
                            <Sparkles className="size-3" />
                            补全缺失内容（调用模型）
                          </>
                        )}
                      </Button>
                    ) : null}
                  </div>
                </div>

                {/* 运行中提示条：分镜阶段画布不再自动接管，留在分段工坊视图对照当前稿 */}
                {isCurrentChapterStoryboardRunning && !canvasStoryboardShown && (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-primary/30 bg-primary/5 px-4 py-2.5 shadow-2xs">
                    <span className="text-ui-label text-foreground flex items-center gap-2">
                      <Spinner className="size-3.5 text-primary animate-spin" />
                      正在重新拆解本集中文分镜卡（流式生成中），完成后自动刷新分段面板；下方保持当前稿可随时对照
                    </span>
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={() => setForceCanvasEp({ ep: currentEp, mode: "storyboard" })}
                      className="gap-1 text-muted-foreground hover:text-foreground cursor-pointer"
                    >
                      <Brain className="size-3" />
                      查看推演
                    </Button>
                  </div>
                )}
                {canvasStoryboardShown ? (
                  <div className="min-h-0 flex-1">
                    <ChapterScriptLiveCanvas
                      chapter={currentDetailChapter}
                      streamMessages={streamMessages}
                      streamRequest={streamRequest}
                      streamingActive={streamingActive || isCurrentChapterStoryboardRunning}
                      isAssetExtract={false}
                      isStoryboard={true}
                      existingAssets={activeAssetItems}
                      existingShots={effectiveShots.map((s) => s.action || s.heading)}
                      onStop={handleStop}
                      isCancelling={isCancelling}
                      onSwitchToScript={() => {
                        setForceCanvasEp(null)
                        void refreshLocalAssets(currentEp, false)
                        onRefreshAssetList?.(currentEp)
                      }}
                      onOpenAssetManage={onOpenAssetManage}
                      onStartStoryboard={onStartStoryboard}
                    />
                  </div>
                ) : storyboardSegments.length > 0 && storyboardViewMode === "segments" ? (
                  /* ===================== 全新一体化：分段视听与出片工坊卡片流 ===================== */
                  <ScrollArea className="min-h-0 flex-1">
                    <div className="w-full max-w-[1600px] mx-auto p-4 sm:p-6 space-y-6">
                      {/* 分段卡片列表 */}
                      <div className="space-y-4">
                        {storyboardSegments.map((seg) => {
                          const isSeedance = videoModel === "seedance20"
                          const currentPrompt =
                            isSeedance && seg.seedance_prompt ? seg.seedance_prompt : seg.full_prompt
                          const isCopied =
                            (isSeedance ? copiedSeedance : copiedSegment) === seg.segment_id
                          const refImgs = seg.ref_images || []
                          const hasVideo = Boolean(seg.video_url)
                          const job = videoJobs[seg.segment_id]
                          const isGenerating =
                            job?.status === "submitting" || job?.status === "queued"
                          const isRegenerating = regeneratingSeg[seg.segment_id] === true
                          const isSaving = savingPrompt[seg.segment_id] === true
                          const promptVal =
                            editingPrompt[seg.segment_id] !== undefined
                              ? editingPrompt[seg.segment_id]
                              : currentPrompt
                          const isModified =
                            editingPrompt[seg.segment_id] !== undefined &&
                            editingPrompt[seg.segment_id] !== currentPrompt
                          // 真源模式（storyboard JSON 中文卡）才提供分镜卡编辑；legacy 英文解析段不可编辑
                          const hasCardSource = Boolean(
                            seg.shots && seg.shots.length > 0 && (seg.shots[0] as any).size !== undefined,
                          )
                          const isCardEditing = editingCardSeg === seg.segment_id && cardDraft !== null
                          const hasOverride = seg.prompt_state === "modified"

                          return (
                            <div
                              key={seg.segment_id}
                              className="rounded-xl border border-border/80 bg-card p-4 sm:p-5 flex flex-col gap-4 shadow-xs transition-all hover:border-primary/40"
                            >
                              {/* 卡片头部行 */}
                              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/50 pb-3">
                                <div className="flex items-center gap-2">
                                  <Badge variant="default" className="font-mono px-2.5 py-0.5 text-ui-label font-bold bg-primary">
                                    段 {seg.segment_id}
                                  </Badge>
                                  <span className="text-ui-label font-medium text-foreground">
                                    {seg.duration_label || `${seg.duration_sec}s`} · {seg.shot_count || (seg.shots?.length ?? 1)} 个镜头
                                  </span>
                                  {hasVideo ? (
                                    <Badge variant="success" className="gap-1">
                                      <Check className="size-3" /> 成片已就绪
                                    </Badge>
                                  ) : isGenerating ? (
                                    <Badge variant="info" className="gap-1 animate-pulse">
                                      <Spinner className="size-3" /> {job?.message || "正在生成视频…"}
                                    </Badge>
                                  ) : (
                                    <Badge variant="outline" className="text-muted-foreground">
                                      待出片
                                    </Badge>
                                  )}
                                </div>

                                {/* 头部动作按钮组 */}
                                <div className="flex items-center gap-1.5 flex-wrap">
                                  {refImgs.length > 0 && (
                                    <Button
                                      size="xs"
                                      variant="outline"
                                      className="h-7 gap-1 cursor-pointer"
                                      onClick={() => handleDownloadSegmentAssets(seg.segment_id)}
                                      title="一键打包下载本段所有参考图"
                                    >
                                      <Download className="size-3 text-primary" />
                                      下载参考图 ({refImgs.length})
                                    </Button>
                                  )}

                                  <Button
                                    size="xs"
                                    variant={isCopied ? "default" : "outline"}
                                    className="h-7 gap-1 cursor-pointer transition-colors"
                                    onClick={() =>
                                      isSeedance
                                        ? void copySeedancePrompt(seg)
                                        : void copySegmentPrompt(seg)
                                    }
                                  >
                                    {isCopied ? <Check className="size-3" /> : <Copy className="size-3" />}
                                    {isCopied ? "已复制提示词" : "复制提示词"}
                                  </Button>

                                  <Button
                                    size="xs"
                                    variant="default"
                                    className="h-7 gap-1 cursor-pointer bg-primary hover:bg-primary/90 text-primary-foreground"
                                    disabled={isGenerating || isRegenerating}
                                    onClick={() => void generateSegmentVideo(seg, isSeedance ? "seedance" : "h3")}
                                  >
                                    <Film className="size-3" />
                                    {isGenerating ? "出片中…" : "一键出片 (API)"}
                                  </Button>

                                  <Button
                                    size="xs"
                                    variant="ghost"
                                    className="h-7 gap-1 text-muted-foreground hover:text-foreground cursor-pointer"
                                    disabled={isRegenerating || isGenerating}
                                    onClick={() => void handleRegenerateSingleSegment(seg.segment_id)}
                                    title="大模型仅重新规划此段视听与提示词"
                                  >
                                    {isRegenerating ? <Spinner className="size-3" /> : <RefreshCw className="size-3" />}
                                    重出本段
                                  </Button>
                                </div>
                              </div>

                              {/* 核心双栏展示：左侧视听镜头与台词 | 右侧出片提示词与参考图 */}
                              <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start">
                                {/* 左侧：视听镜头与剧情调度 (占 6 列，宽屏宽敞展示) */}
                                <div className="xl:col-span-6 rounded-lg border border-border/50 bg-muted/15 p-4 space-y-3.5">
                                  <div className="flex items-center justify-between border-b border-border/40 pb-2">
                                    <span className="text-ui-label font-medium text-foreground flex items-center gap-1.5">
                                      <Clapperboard className="size-3.5 text-primary" />
                                      视听镜头与台词拆解
                                    </span>
                                    <span className="flex items-center gap-1.5">
                                      {seg.summary && !isCardEditing && (
                                        <span className="text-ui-micro text-muted-foreground truncate max-w-64" title={seg.summary}>
                                          {seg.summary}
                                        </span>
                                      )}
                                      {hasCardSource && !isCardEditing && (
                                        <Button
                                          size="xs"
                                          variant="ghost"
                                          className="h-6 gap-1 text-muted-foreground hover:text-foreground cursor-pointer"
                                          onClick={() => startEditSegmentCard(seg)}
                                          title="编辑中文分镜卡，保存后自动重新编译本段提示词"
                                        >
                                          <Pencil className="size-3" />
                                          编辑分镜卡
                                        </Button>
                                      )}
                                      {isCardEditing && (
                                        <Button
                                          size="xs"
                                          variant="ghost"
                                          className="h-6 text-muted-foreground hover:text-foreground cursor-pointer"
                                          onClick={() => {
                                            setEditingCardSeg(null)
                                            setCardDraft(null)
                                          }}
                                        >
                                          取消
                                        </Button>
                                      )}
                                    </span>
                                  </div>

                                  {isCardEditing && cardDraft ? (
                                    <>
                                      <div className="space-y-1.5">
                                        <div className="text-ui-micro text-muted-foreground font-medium">本段概括</div>
                                        <textarea
                                          value={cardDraft.summary_cn}
                                          onChange={(e) => setCardDraft({ ...cardDraft, summary_cn: e.target.value })}
                                          className="w-full min-h-[52px] rounded-md border border-input bg-card px-3 py-2 text-ui-label leading-relaxed focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary resize-y"
                                          placeholder="本段核心情节与视听冲突一句话"
                                        />
                                        <div className="grid grid-cols-2 gap-2 pt-1">
                                          <div className="space-y-1">
                                            <div className="text-ui-micro text-muted-foreground font-medium">声音（环境音/拟音）</div>
                                            <textarea
                                              value={cardDraft.soundscape_cn}
                                              onChange={(e) => setCardDraft({ ...cardDraft, soundscape_cn: e.target.value })}
                                              className="w-full min-h-[44px] rounded-md border border-input bg-card px-3 py-2 text-ui-label leading-relaxed focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary resize-y"
                                              placeholder="竹剑破空声、晨间轻风"
                                            />
                                          </div>
                                          <div className="space-y-1">
                                            <div className="text-ui-micro text-muted-foreground font-medium">配乐</div>
                                            <textarea
                                              value={cardDraft.music_cn}
                                              onChange={(e) => setCardDraft({ ...cardDraft, music_cn: e.target.value })}
                                              className="w-full min-h-[44px] rounded-md border border-input bg-card px-3 py-2 text-ui-label leading-relaxed focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary resize-y"
                                              placeholder="低张力弦乐缓慢脉冲"
                                            />
                                          </div>
                                        </div>
                                      </div>

                                      <div className="space-y-2.5 max-h-[460px] overflow-y-auto pr-1.5">
                                        {cardDraft.shots.map((sh, sIdx) => (
                                          <div key={sIdx} className="rounded-md border bg-card/90 p-3 text-ui-label space-y-1.5 shadow-2xs">
                                            <div className="flex items-center justify-between gap-2">
                                              <Badge variant="outline" className="px-1.5 py-0 text-ui-micro font-mono">
                                                镜头 {sh.no}
                                              </Badge>
                                              <div className="flex items-center gap-1.5 flex-1 justify-end">
                                                <input
                                                  value={sh.size}
                                                  onChange={(e) => {
                                                    const next = [...cardDraft.shots]
                                                    next[sIdx] = { ...sh, size: e.target.value }
                                                    setCardDraft({ ...cardDraft, shots: next })
                                                  }}
                                                  className="w-24 rounded-md border border-input bg-card px-2 py-1 text-ui-micro focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary"
                                                  placeholder="景别"
                                                />
                                                <input
                                                  value={sh.move}
                                                  onChange={(e) => {
                                                    const next = [...cardDraft.shots]
                                                    next[sIdx] = { ...sh, move: e.target.value }
                                                    setCardDraft({ ...cardDraft, shots: next })
                                                  }}
                                                  className="w-24 rounded-md border border-input bg-card px-2 py-1 text-ui-micro focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary"
                                                  placeholder="运镜"
                                                />
                                                <input
                                                  type="number"
                                                  min={0.5}
                                                  max={15}
                                                  step={0.5}
                                                  value={sh.dur_sec}
                                                  onChange={(e) => {
                                                    const next = [...cardDraft.shots]
                                                    next[sIdx] = { ...sh, dur_sec: Number(e.target.value) || 4 }
                                                    setCardDraft({ ...cardDraft, shots: next })
                                                  }}
                                                  className="w-16 rounded-md border border-input bg-card px-2 py-1 text-ui-micro focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary"
                                                  title="本镜时长（秒）"
                                                />
                                                <span className="text-ui-micro text-muted-foreground">s</span>
                                              </div>
                                            </div>
                                            <textarea
                                              value={sh.action_cn}
                                              onChange={(e) => {
                                                const next = [...cardDraft.shots]
                                                next[sIdx] = { ...sh, action_cn: e.target.value }
                                                setCardDraft({ ...cardDraft, shots: next })
                                              }}
                                              className="w-full min-h-[56px] rounded-md border border-input bg-card px-3 py-2 text-ui-label leading-relaxed focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary resize-y"
                                              placeholder="画面：角色动作、微表情、环境细节"
                                            />
                                            <textarea
                                              value={sh.dialogue_text}
                                              onChange={(e) => {
                                                const next = [...cardDraft.shots]
                                                next[sIdx] = { ...sh, dialogue_text: e.target.value }
                                                setCardDraft({ ...cardDraft, shots: next })
                                              }}
                                              className="w-full min-h-[40px] rounded-md border border-input bg-primary/5 px-3 py-2 text-ui-label text-primary leading-relaxed focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary resize-y"
                                              placeholder="台词 叶飞（心声）：一个月！只剩一个月！（每行一条，可标心声/画外音）"
                                            />
                                          </div>
                                        ))}
                                      </div>

                                      <Button
                                        size="sm"
                                        variant="default"
                                        className="gap-1 bg-success hover:bg-success/90 text-success-foreground cursor-pointer"
                                        disabled={savingCard[seg.segment_id] === true}
                                        onClick={() => void handleSaveSegmentCard(seg.segment_id)}
                                      >
                                        {savingCard[seg.segment_id] ? <Spinner className="size-3" /> : <Check className="size-3" />}
                                        保存分镜卡（自动更新出片提示词）
                                      </Button>
                                    </>
                                  ) : (
                                    <>
                                      {/* 逐镜展开 */}
                                      <div className="space-y-2.5 max-h-[460px] overflow-y-auto pr-1.5">
                                        {seg.shots && seg.shots.length > 0 ? (
                                          seg.shots.map((sh: any, sIdx: number) => {
                                            const shotId = sh.local_id || sh.shot_id || sIdx + 1
                                            const shotDur = sh.dur_sec
                                              ? Math.round(sh.dur_sec)
                                              : seg.shots?.length
                                                ? Math.round(seg.duration_sec / seg.shots.length)
                                                : 4
                                            const shotText = sh.description || sh.text || ""
                                            const shotDialogue = sh.dialogue || ""
                                            return (
                                              <div key={sIdx} className="rounded-md border bg-card/90 p-3 text-ui-label space-y-1.5 shadow-2xs">
                                                <div className="font-semibold text-primary flex items-center justify-between">
                                                  <span className="flex items-center gap-1.5">
                                                    <Badge variant="outline" className="px-1.5 py-0 text-ui-micro font-mono">
                                                      镜头 {shotId}
                                                    </Badge>
                                                    {sh.header && <span className="text-foreground text-ui-micro font-normal">{sh.header}</span>}
                                                  </span>
                                                  <span className="text-ui-micro text-muted-foreground font-normal">
                                                    约 {shotDur}s
                                                  </span>
                                                </div>
                                                {shotText ? (
                                                  <div className="text-foreground leading-relaxed whitespace-pre-wrap">
                                                    {shotText}
                                                  </div>
                                                ) : null}
                                                {shotDialogue ? (
                                                  <div className="text-primary bg-primary/10 border border-primary/20 rounded px-2.5 py-1 text-ui-label font-medium whitespace-pre-wrap">
                                                    {shotDialogue}
                                                  </div>
                                                ) : null}
                                              </div>
                                            )
                                          })
                                        ) : (
                                          <div className="text-ui-label text-muted-foreground leading-relaxed bg-card/60 p-3 rounded-md">
                                            {seg.detailed_description || "本段暂无拆细镜头，可根据右侧提示词直接提交出片。"}
                                          </div>
                                        )}
                                      </div>
                                      {(seg.soundscape_cn || seg.music_cn) && (
                                        <div className="flex flex-wrap gap-x-4 gap-y-1 text-ui-micro text-muted-foreground border-t border-border/40 pt-2">
                                          {seg.soundscape_cn && <span>声音：{seg.soundscape_cn}</span>}
                                          {seg.music_cn && <span>配乐：{seg.music_cn}</span>}
                                        </div>
                                      )}
                                    </>
                                  )}
                                </div>

                                {/* 右侧：出片提示词与参考图 (占 6 列) */}
                                <div className="xl:col-span-6 rounded-lg border border-border/50 bg-muted/15 p-4 space-y-3.5">
                                  <div className="flex items-center justify-between border-b border-border/40 pb-2">
                                    <div className="flex items-center gap-2">
                                      <span className="text-ui-label font-medium text-foreground flex items-center gap-1.5">
                                        <Sparkles className="size-3.5 text-primary" />
                                        {isSeedance ? "Seedance 2.0 中文协议提示词" : "MiniMax H3 全模态提示词"}
                                      </span>
                                      <Badge variant="outline" className="text-ui-micro px-1.5 py-0 font-mono">
                                        {isSeedance ? "@图片绑定" : "全模态"}
                                      </Badge>
                                      {hasOverride && (
                                        <Badge variant="destructive" className="text-ui-micro px-1.5 py-0 gap-1" title="当前提示词为手改稿，与左侧分镜卡不同步；编辑分镜卡保存后会覆盖手改稿">
                                          <Pencil className="size-2.5" />
                                          手改稿 · 与分镜卡不同步
                                        </Badge>
                                      )}
                                    </div>

                                    {isModified && (
                                      <Button
                                        size="xs"
                                        variant="default"
                                        className="h-6 gap-1 bg-success hover:bg-success/90 text-success-foreground"
                                        disabled={isSaving}
                                        onClick={() => void handleSaveSegmentPrompt(seg.segment_id, promptVal)}
                                      >
                                        {isSaving ? <Spinner className="size-2.5" /> : <Check className="size-2.5" />}
                                        保存修改
                                      </Button>
                                    )}
                                  </div>

                                  {/* 绑定的参考图槽位 */}
                                  {refImgs.length > 0 ? (
                                    <div className="flex flex-wrap items-center gap-2 pb-1 border-b border-border/40">
                                      <span className="text-ui-micro text-muted-foreground font-medium shrink-0">绑定素材:</span>
                                      {refImgs.map((ref, rIdx) => (
                                        <div
                                          key={rIdx}
                                          className="flex items-center gap-1.5 rounded-md border border-border/60 bg-card px-2 py-1 text-ui-micro shadow-2xs"
                                        >
                                          {ref.image_url ? (
                                            <img
                                              src={ref.image_url}
                                              alt={ref.name}
                                              className="size-5 rounded object-cover border border-border"
                                            />
                                          ) : (
                                            <div className="size-5 rounded bg-primary/10 text-primary flex items-center justify-center font-bold text-ui-micro">
                                              {ref.slot.replace("Image ", "")}
                                            </div>
                                          )}
                                          <span className="font-semibold text-primary">{ref.slot}</span>
                                          <span className="text-foreground">{ref.name}</span>
                                        </div>
                                      ))}
                                    </div>
                                  ) : null}

                                  {/* 深度思考过程展示（流式展开 / 完成后折叠微胶囊） */}
                                  {Boolean(segmentThinking[seg.segment_id]?.text || isRegenerating) && (
                                    <ThinkingBlock
                                      thinking={segmentThinking[seg.segment_id]?.text || ""}
                                      isThinking={isRegenerating}
                                      elapsedSec={segmentThinking[seg.segment_id]?.elapsedSec || 0}
                                      className="mb-2.5"
                                    />
                                  )}

                                  {/* 提示词文本框 */}
                                  <div className="relative">
                                    <textarea
                                      value={promptVal}
                                      onChange={(e) => {
                                        const val = e.target.value
                                        setEditingPrompt((prev) => ({ ...prev, [seg.segment_id]: val }))
                                      }}
                                      className="w-full min-h-[300px] lg:min-h-[340px] rounded-md border border-input bg-card px-3.5 py-2.5 text-ui-label font-mono leading-relaxed focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary resize-y"
                                      placeholder="视频生成提示词..."
                                    />
                                  </div>
                                </div>
                              </div>

                              {/* 成片预览或视频导入拖拽区 */}
                              {hasVideo ? (
                                <div className="rounded-lg border border-success/30 bg-success/5 p-3 flex flex-col sm:flex-row items-center gap-3">
                                  <video
                                    src={seg.video_url}
                                    controls
                                    className="w-full sm:w-64 max-h-40 rounded-md bg-black"
                                  />
                                  <div className="flex-1 text-ui-label space-y-1">
                                    <div className="font-medium text-foreground flex items-center gap-1.5">
                                      <Check className="size-4 text-success" />
                                      本段视频成片已就绪
                                    </div>
                                    <p className="text-ui-micro text-muted-foreground">
                                      可直接在上方预览播放，或重新拖拽新的 MP4 覆盖。点击右上角【导出剪映】可一键生成全片剪辑草稿。
                                    </p>
                                  </div>
                                  <label className="cursor-pointer">
                                    <Button size="xs" variant="outline" asChild>
                                      <span>重新替换视频</span>
                                    </Button>
                                    <input
                                      type="file"
                                      accept="video/mp4,video/*"
                                      className="hidden"
                                      onChange={(e) => {
                                        const f = e.target.files?.[0]
                                        if (f) void handleUploadSegmentVideo(seg.segment_id, f)
                                      }}
                                    />
                                  </label>
                                </div>
                              ) : (
                                <div
                                  onDragOver={(e) => { e.preventDefault(); e.stopPropagation(); }}
                                  onDrop={(e) => {
                                    e.preventDefault()
                                    e.stopPropagation()
                                    const f = e.dataTransfer.files?.[0]
                                    if (f) void handleUploadSegmentVideo(seg.segment_id, f)
                                  }}
                                  className="border border-dashed border-border/80 hover:border-primary/50 hover:bg-primary/5 rounded-lg p-2.5 flex items-center justify-between gap-2 text-ui-micro text-muted-foreground transition-colors"
                                >
                                  <div className="flex items-center gap-2">
                                    <FileVideo className="size-4 text-muted-foreground/70" />
                                    <span>外部出片回填：在即梦/豆包网页生成后，直接将 MP4 文件拖拽到此区域即可自动回填入库</span>
                                  </div>
                                  <label className="cursor-pointer shrink-0">
                                    <Button size="xs" variant="ghost" className="h-6 text-ui-micro gap-1" asChild>
                                      <span>选择视频</span>
                                    </Button>
                                    <input
                                      type="file"
                                      accept="video/mp4,video/*"
                                      className="hidden"
                                      onChange={(e) => {
                                        const f = e.target.files?.[0]
                                        if (f) void handleUploadSegmentVideo(seg.segment_id, f)
                                      }}
                                    />
                                  </label>
                                </div>
                              )}
                            </div>
                          )
                        })}
                      </div>
                    </div>
                  </ScrollArea>
                ) : (effectiveShots.length > 0 || promptPreflight[currentEp]) ? (
                  /* ===================== 传统逐镜成稿列表 ===================== */
                  <ScrollArea className="min-h-0 flex-1">
                    <div className="w-full max-w-[1400px] mx-auto p-4 sm:p-6 space-y-4">
                      {/* 分镜统计横幅 */}
                      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-primary/5 p-4">
                        <div>
                          <h3 className="text-ui-body font-bold text-foreground flex items-center gap-2">
                            <Clapperboard className="size-4 text-primary" />
                            {`第 ${currentEp} 集 · 导演视听分镜表 · 共 ${effectiveShots.length} 镜`}
                          </h3>
                          <p className="text-ui-label text-muted-foreground mt-0.5">
                            严格按照短剧 90 秒黄金卡点规划，包含镜头景别、机位运镜、画面调度与台词声效。
                          </p>
                        </div>
                        {storyboardSegments.length === 0 && (
                          <Button
                            size="sm"
                            variant="default"
                            onClick={() => setReconfirmRegenOpen(true)}
                            className="gap-1.5"
                          >
                            <Sparkles className="size-3.5" />
                            生成分段出片提示词
                          </Button>
                        )}
                      </div>

                      {/* 提示词校验待处理项 */}
                      {promptNotices[currentEp]?.length ? (
                        <SystemNoticeList warnings={promptNotices[currentEp]} />
                      ) : null}

                      {/* 分段段长与模型提醒 */}
                      {segmentNotices[currentEp] ? (
                        <SegmentNoticeBlock notices={segmentNotices[currentEp]} />
                      ) : null}

                      {/* 逐镜成稿列表 */}
                      <div className="space-y-3">
                        {effectiveShots.map((shot) => (
                          <div
                            key={shot.index}
                            className="rounded-lg border bg-card p-4 space-y-2.5 transition-all hover:border-primary/30"
                          >
                            {/* 镜号与视听参数 */}
                            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/50 pb-2">
                              <div className="flex items-center gap-1.5 flex-wrap">
                                <Badge
                                  variant="default"
                                  className="font-mono text-ui-label px-2 py-0.5 bg-primary"
                                >
                                  {`镜 ${shot.index}`}
                                </Badge>
                                <Badge variant="secondary" className="font-mono text-ui-label">
                                  {shot.size}
                                </Badge>
                                <Badge variant="outline" className="font-mono text-ui-label">
                                  {shot.movement}
                                </Badge>
                                <Badge
                                  variant="outline"
                                  className="font-mono text-ui-label text-muted-foreground flex items-center gap-1"
                                >
                                  <Clock className="size-2.5" />
                                  {shot.duration}
                                </Badge>
                              </div>
                              {shot.scene && (
                                <span className="text-ui-label text-muted-foreground flex items-center gap-1 truncate max-w-[280px]">
                                  <MapPin className="size-3 text-muted-foreground/60 shrink-0" />
                                  {shot.scene}
                                </span>
                              )}
                            </div>

                            {/* 画面动作 */}
                            {shot.action && (
                              <div className="text-ui-body text-foreground leading-relaxed">
                                <span className="text-muted-foreground font-medium mr-1.5">
                                  【画面】
                                </span>
                                {shot.action}
                              </div>
                            )}

                            {/* 台词与声音 */}
                            {shot.lines && shot.lines.length > 0 && (
                              <div className="space-y-1 pt-1">
                                {shot.lines.map((ln, lIdx) => (
                                  <div
                                    key={lIdx}
                                    className={cn(
                                      "rounded-md px-3 py-1.5 text-ui-body leading-relaxed",
                                      ln.role === "集末钩子" || ln.role === "钩子"
                                        ? "bg-primary/10 border border-primary/30 text-primary font-medium"
                                        : ln.isThought
                                          ? "bg-muted/40 text-muted-foreground italic"
                                          : "bg-primary/5 text-foreground",
                                    )}
                                  >
                                    <span className="font-semibold text-primary mr-1.5">
                                      {ln.isThought
                                        ? `（心声）${ln.role}：`
                                        : ln.isVoiceover
                                          ? `（画外音）${ln.role}：`
                                          : `${ln.role}：`}
                                    </span>
                                    <span>{ln.text}</span>
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    </div>
                  </ScrollArea>
                ) : getChapterStatus(currentDetailChapter) !== "done" ? (
                  <StageEmpty
                    icon={Clapperboard}
                    title="请先生成本章短剧正稿"
                    description="视听分镜需要基于改编完成的短剧剧本，以便按 90 秒节奏拆解每个镜头的调度与机位。"
                    action={{ label: "前往改编剧本", onClick: () => setDetailTab("script") }}
                  />
                ) : backgroundStoryboard[currentEp] ? (
                  <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center bg-muted/5">
                    <div className="bg-primary/10 text-primary flex size-12 items-center justify-center rounded-full mb-1">
                      <Spinner className="size-6" />
                    </div>
                    <h3 className="text-ui-body font-semibold">第 {currentEp} 集分镜后台生成中…</h3>
                    <p className="text-ui-label text-muted-foreground max-w-md">
                      可以离开页面，跑完自动落盘刷新。
                    </p>
                    {onStopBackgroundStoryboard && (
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => onStopBackgroundStoryboard(currentEp)}
                        disabled={backgroundStopping[currentEp]}
                      >
                        {backgroundStopping[currentEp] ? "正在停…" : "停止生成"}
                      </Button>
                    )}
                  </div>
                ) : (
                  <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center bg-muted/5">
                    <div className="bg-primary/10 text-primary flex size-12 items-center justify-center rounded-full mb-1">
                      <Clapperboard className="size-6" />
                    </div>
                    <h3 className="text-ui-body font-semibold">本集分镜与出片提示词尚未规划</h3>
                    <p className="text-ui-label text-muted-foreground max-w-md">
                      点击下方按钮，短剧视听总监将根据本集短剧正稿，智能规划景别运镜与视听节奏，同时生成多段分镜与对应的标准视频提示词。
                    </p>
                    <div className="flex flex-wrap items-center justify-center gap-2 mt-2">
                      {onStartStoryboard && (
                        <Button
                          size="sm"
                          onClick={() => {
                            setForceCanvasEp({ ep: currentEp, mode: "storyboard" })
                            onStartStoryboard(currentEp)
                          }}
                          className="bg-primary hover:bg-primary/90 text-primary-foreground cursor-pointer gap-1.5"
                        >
                          <Clapperboard className="size-3.5" />
                          一键生成分镜与提示词
                        </Button>
                      )}
                    </div>
                  </div>
                )}

                {/* 重新分镜二次确认弹窗 */}
                <Dialog open={reconfirmRegenOpen} onOpenChange={setReconfirmRegenOpen}>
                  <DialogContent className="max-w-md">
                    <DialogHeader>
                      <DialogTitle className="flex items-center gap-2">
                        <RefreshCw className="size-4 text-primary" />
                        重新生成第 {currentEp} 集分镜与提示词？
                      </DialogTitle>
                      <DialogDescription className="text-ui-label text-muted-foreground mt-2 leading-relaxed">
                        重新规划将基于当前剧本正稿与资产库，由短剧导演大模型重新拆解为中文分镜卡（4~6 段视听镜头），并自动编译双语出片提示词（旧分镜与手改稿将被覆盖）。
                      </DialogDescription>
                    </DialogHeader>
                    <DialogFooter className="mt-4 gap-2">
                      <Button variant="outline" size="sm" onClick={() => setReconfirmRegenOpen(false)}>
                        取消
                      </Button>
                      <Button
                        variant="default"
                        size="sm"
                        onClick={() => handleRegenerateAllStoryboard(currentEp)}
                        className="bg-primary hover:bg-primary/90 text-primary-foreground gap-1.5"
                      >
                        <RefreshCw className="size-3.5" />
                        确认重新规划
                      </Button>
                    </DialogFooter>
                  </DialogContent>
                </Dialog>
              </div>
            ) : null}
          </div>
        </div>
      ) : (
        /* ================= 章节表格模式（Master Table View） ================= */
        <>
          {/* 工具栏：搜索、状态过滤、统计、更换小说 */}
          <div className="flex flex-col gap-2 rounded-lg border border-border/70 bg-card p-2.5">
            {/* 上行：搜索与状态筛选胶囊 */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 flex-1 min-w-[200px]">
                <div className="relative min-w-[140px] flex-1 max-w-xs">
                  <Search className="text-muted-foreground absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2" />
                  <Input
                    placeholder="搜索章节名称或序号…"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    className="h-8 pl-8 text-ui-label"
                  />
                </div>

                {/* 状态过滤胶囊 */}
                <div className="flex shrink-0 items-center gap-1">
                  <Button
                    size="xs"
                    variant={statusFilter === "all" ? "secondary" : "ghost"}
                    onClick={() => setStatusFilter("all")}
                  >
                    全部 ({chapters.length})
                  </Button>
                  <Button
                    size="xs"
                    variant={statusFilter === "pending" ? "secondary" : "ghost"}
                    onClick={() => setStatusFilter("pending")}
                  >
                    待制作 ({chapters.length - doneCount})
                  </Button>
                  <Button
                    size="xs"
                    variant={statusFilter === "done" ? "secondary" : "ghost"}
                    onClick={() => setStatusFilter("done")}
                  >
                    已生成 ({doneCount})
                  </Button>
                </div>
              </div>

              {/* 右侧：外部往返 */}
              <div className="flex items-center gap-1.5 shrink-0 flex-wrap">
                {onOpenExternal ? (
                  <TooltipHint hint="外部模型往返（复制/粘贴）">
                    <Button size="xs" variant="outline" onClick={onOpenExternal}>
                      <Sparkles className="mr-1 size-3.5" />
                      外部往返
                    </Button>
                  </TooltipHint>
                ) : null}
              </div>
            </div>

            {/* 下行：统计与快捷操作 */}
            <div className="flex items-center justify-between gap-2 pt-0.5 border-t border-border/40">
              <span className="text-ui-label text-muted-foreground tabular-nums truncate">
                共 {chapters.length} 章 · {(totalChars / 10000).toFixed(1)} 万字
              </span>

              <div className="flex items-center gap-1.5 shrink-0">
                {activeChapter && getChapterStatus(activeChapter) !== "done" ? (
                  <Button
                    size="xs"
                    disabled={disabled || runningEp !== null}
                    onClick={() => {
                      handleOpenDetail(activeChapter, "script")
                      onStartChapter(activeChapter)
                    }}
                  >
                    <Play className="mr-1 size-3.5 fill-current" />
                    选中开始 (第 {activeChapter.num} 章)
                  </Button>
                ) : null}

                <TooltipHint hint="更换或重新上传小说">
                  <Button
                    size="xs"
                    variant="outline"
                    disabled={uploading}
                    onClick={() => fileInputRef.current?.click()}
                  >
                    {uploading ? (
                      <Spinner className="size-3.5" />
                    ) : (
                      <UploadCloud className="mr-1 size-3.5" />
                    )}
                    重新上传
                  </Button>
                </TooltipHint>
              </div>
            </div>
          </div>

          {/* 章节表格组件（一章一行） */}
          <div className="min-h-0 flex-1 overflow-auto rounded-lg border">
            {/* 「选」列单选由 RadioGroup 统一承载：受控值 + 方向键切换，替代原生 radio */}
            <RadioGroup
              value={String(selectedChapter ?? "")}
              onValueChange={(val) => onSelectChapter(Number(val))}
              className="w-full"
            >
            <Table className="w-full table-fixed [&_th]:px-2 [&_td]:px-2">
              <TableHeader className="bg-muted/50 sticky top-0 z-10 shadow-sm backdrop-blur">
                <TableRow>
                  <TableHead className="text-ui-label w-8 p-1 text-center">选</TableHead>
                  <TableHead className="text-ui-label w-28 tabular-nums">章号</TableHead>
                  <TableHead className="text-ui-label">章节标题</TableHead>
                  <TableHead className="text-ui-label w-20 text-right tabular-nums">字数</TableHead>
                  <TableHead className="text-ui-label w-28 text-center">状态</TableHead>
                  <TableHead className="text-ui-label w-28 text-center">分镜 · 提示词</TableHead>
                  <TableHead className="text-ui-label w-28 text-right">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {paginatedChapters.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={7} className="h-32 text-center text-muted-foreground">
                      没有符合条件的章节
                    </TableCell>
                  </TableRow>
                ) : (
                  paginatedChapters.map((c) => {
                    const st = getChapterStatus(c)
                    const isSelected = selectedChapter === c.num
                    const epNums = episodeNumbersOfChapter(c)
                    const unmapped = epNums.length === 0
                    const isRunning = epNums.some((n) => runningEp === n) || st === "running"
                    const hasSb = epNums.some((n) => {
                      const sbStatus = storyboardStatus[n]
                      const shots = storyboardShots?.[n]
                      return Boolean((shots && shots.length > 0) || sbStatus === "done")
                    })
                    const isSbRunning = epNums.some(
                      (n) => storyboardRunningEp === n || storyboardStatus[n] === "running",
                    )
                    const promptOk = epNums.some((n) => promptStatus[n] === "ok")
                    const shots = epNums
                      .map((n) => storyboardShots?.[n] ?? [])
                      .find((items) => items.length > 0)

                    return (
                      <TableRow
                        key={c.num}
                        data-chapter-row={c.num}
                        className={cn(
                          "cursor-pointer transition-colors",
                          isSelected && "bg-primary/5 hover:bg-primary/10",
                          isRunning && "bg-info/5",
                        )}
                        onClick={() => onSelectChapter(c.num)}
                      >
                        {/* 选中单选框 */}
                        <TableCell
                          className="w-8 p-1 text-center"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <RadioGroupItem
                            value={String(c.num)}
                            aria-label={`选中第 ${c.num} 章`}
                            className="size-3.5 cursor-pointer"
                          />
                        </TableCell>

                        {/* 章号 */}
                        <TableCell className="text-ui-label w-28 whitespace-nowrap font-mono font-medium tabular-nums">
                          {c.num === 0 ? "序章" : `第 ${c.num} 章`}
                        </TableCell>

                        {/* 章节标题与摘要提示 */}
                        <TableCell className="min-w-0">
                          <TooltipHint hint={c.title}>
                            <span
                              className="text-ui-body block min-w-0 truncate font-medium hover:text-primary transition-colors"
                              onClick={(e) => {
                                e.stopPropagation()
                                handleOpenDetail(c, st === "done" ? "script" : "source")
                              }}
                            >
                              {c.title}
                            </span>
                          </TooltipHint>
                        </TableCell>

                        {/* 字数 */}
                        <TableCell className="text-ui-label w-20 text-right font-mono tabular-nums text-muted-foreground">
                          {c.chars ? `${c.chars.toLocaleString()} 字` : "—"}
                        </TableCell>

                        {/* 状态徽标 */}
                        <TableCell className="w-28 text-center">
                          {isRunning ? (
                            <Badge
                              variant="default"
                              size="sm"
                              className="gap-1 animate-pulse px-1.5"
                            >
                              <Spinner className="size-3" />
                              正在写剧本
                            </Badge>
                          ) : st === "done" ? (
                            <Badge
                              variant="secondary"
                              size="sm"
                              className="gap-1 text-success-strong bg-success/10 px-1.5"
                            >
                              <CheckCircle2 className="size-3 text-success-strong" />
                              已生成剧本
                            </Badge>
                          ) : st === "failed" ? (
                            <Badge variant="destructive" size="sm" className="px-1.5">
                              生成失败
                            </Badge>
                          ) : (
                            <Badge
                              variant="outline"
                              size="sm"
                              className="text-muted-foreground px-1.5"
                            >
                              待开始
                            </Badge>
                          )}
                        </TableCell>

                        {/* 分镜 · 提示词 */}
                        <TableCell
                          className="w-28 text-center"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <div className="flex items-center justify-center gap-1 flex-wrap">
                            {isSbRunning ? (
                              <Badge
                                variant="default"
                                size="sm"
                                className="px-1 text-ui-micro font-mono bg-primary animate-pulse"
                              >
                                分镜中
                              </Badge>
                            ) : hasSb ? (
                              <TooltipHint hint={shots?.length ? `分镜 ${shots.length} 镜` : "分镜已就绪"}>
                                <Badge
                                  variant="secondary"
                                  size="sm"
                                  className="px-1 text-ui-micro font-mono text-primary bg-primary/10 cursor-pointer"
                                  onClick={() => handleOpenDetail(c, "storyboard")}
                                >
                                  {shots?.length ? `${shots.length}镜` : "分镜✓"}
                                </Badge>
                              </TooltipHint>
                            ) : null}
                            {promptOk ? (
                              <TooltipHint hint="视频提示词已生成">
                                <Badge
                                  variant="secondary"
                                  size="sm"
                                  className="px-1 text-ui-micro font-mono text-info bg-info/10 border border-info/30"
                                >
                                  提示词
                                </Badge>
                              </TooltipHint>
                            ) : null}
                            {!hasSb && !isSbRunning && !promptOk ? (
                              <span className="text-ui-label text-muted-foreground/60">—</span>
                            ) : null}
                          </div>
                        </TableCell>

                        {/* 操作区 */}
                        <TableCell className="w-28 text-right" onClick={(e) => e.stopPropagation()}>
                          <div className="flex items-center justify-end gap-1">
                            {/* 原文预览按钮 -> 深度钻取本章原著 */}
                            <TooltipHint hint="查看本章原文">
                              <Button
                                size="icon-xs"
                                variant="ghost"
                                onClick={() => handleOpenDetail(c, "source")}
                              >
                                <Eye className="size-3.5 text-muted-foreground" />
                              </Button>
                            </TooltipHint>

                            {st === "done" ? (
                              <>
                                <Button
                                  size="xs"
                                  variant="outline"
                                  onClick={() => handleOpenDetail(c, "script")}
                                >
                                  查看剧本
                                </Button>
                                <TooltipHint hint="重新生成这一集剧本">
                                  <Button
                                    size="xs"
                                    variant="ghost"
                                    disabled={disabled || runningEp !== null || unmapped}
                                    onClick={() => {
                                      handleOpenDetail(c, "script")
                                      onStartChapter(c, true)
                                    }}
                                  >
                                    <RotateCcw className="size-3" />
                                  </Button>
                                </TooltipHint>
                              </>
                            ) : st === "failed" ? (
                              <Button
                                size="xs"
                                variant="destructive"
                                disabled={disabled || runningEp !== null || unmapped}
                                onClick={() => {
                                  handleOpenDetail(c, "script")
                                  onStartChapter(c, true)
                                }}
                              >
                                重试
                              </Button>
                            ) : (
                              <Button
                                size="xs"
                                disabled={disabled || runningEp !== null || unmapped}
                                onClick={() => {
                                  handleOpenDetail(c, "script")
                                  onStartChapter(c)
                                }}
                              >
                                {unmapped ? "未分集" : "开始"}
                              </Button>
                            )}
                          </div>
                        </TableCell>
                      </TableRow>
                    )
                  })
                )}
              </TableBody>
            </Table>
            </RadioGroup>
          </div>

          {/* 分页控制栏 */}
          {totalPages > 1 ? (
            <div className="flex items-center justify-between px-2 py-1 text-ui-label text-muted-foreground">
              <span>
                显示第 {(currentPage - 1) * PAGE_SIZE + 1} -{" "}
                {Math.min(currentPage * PAGE_SIZE, filteredChapters.length)} 章（共{" "}
                {filteredChapters.length} 章）
              </span>
              <div className="flex items-center gap-1.5">
                <Button
                  size="xs"
                  variant="outline"
                  disabled={currentPage <= 1}
                  onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                >
                  <ChevronLeft className="size-3" />
                  上一页
                </Button>
                <span className="font-mono tabular-nums px-1">
                  {currentPage} / {totalPages}
                </span>
                <Button
                  size="xs"
                  variant="outline"
                  disabled={currentPage >= totalPages}
                  onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
                >
                  下一页
                  <ChevronRight className="size-3" />
                </Button>
              </div>
            </div>
          ) : null}
        </>
      )}

    </div>
  )
}
