import * as React from "react"
import {
  ChevronDown,
  ChevronLeft,
  Clapperboard,
  Cpu,
  Download,
  FolderOpen,
  List,
  ListChecks,
  LogOut,
  MoreHorizontal,
  RotateCw,
  Settings,
  Sparkles,
} from "lucide-react"
import { toast } from "sonner"

import { api } from "@/api/actions"
import { useAuthMe, useLogout } from "@/api/auth"
import { isAbortError } from "@/api/http"
import type { NovelUiState } from "@/App"
import { TaskCenterModal } from "@/components/modals/TaskCenterModal"
import { RestartServiceDialog } from "@/components/common/RestartServiceDialog"
import { Button } from "@/components/ui/button"
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Spinner } from "@/components/ui/spinner"
import type { PickAfterDeleteInfo } from "@/components/onboarding/PickPage"
import { DetailStageStepper } from "@/components/onboarding/novel/DetailStageStepper"
import type { DetailStageMeta, DetailTabKey } from "@/components/onboarding/novel/DetailStageStepper"
import { WorkbenchSidebar } from "@/components/onboarding/novel/WorkbenchSidebar"
import { usePolling } from "@/hooks/use-polling"
import { useTaskEventsStream } from "@/hooks/useTaskEventsStream"
import { useServiceRestart } from "@/hooks/useServiceRestart"
import { useWorkerRestart } from "@/hooks/useWorkerRestart"
import { projectKeyOf, taskBelongsToProject, taskCancelIdOf, taskStopRequestOf, taskViewTargetOf } from "@/lib/novelFlow/storyboard"
import { DEFAULT_SCRIPT_VIEW } from "@/lib/novelScriptView"
import { useWorkspaceState } from "@/lib/workspaceSession"
import type { DramaInfo, PipelineNumbers, StudioTask, StudioTaskListResponse, StyleModel } from "@/types"

/**
 * 页面路径：我的剧目（模块）→ 剧目内的章节工作台，以及独立的指令与词典中心。
 * 章节工作台不是一级导航，只在剧目容器内部出现。
 */
export type OneClickView = "pick" | "novel" | "prompts"

/**
 * 三个一级页面各自独立分包：外壳（顶栏 / 任务坞 / 侧栏）保持静态导入，
 * 谁的页面被访问过才拉取谁的 chunk，首屏不再背着指令中心与工作台的整包代码。
 * 首次访问后由 mountedViews 保活，切页不会卸载页面、不重置章节与阶段状态。
 */
const PromptStudioPage = React.lazy(async () => {
  const mod = await import("@/components/prompts/PromptStudioPage")
  return { default: mod.PromptStudioPage }
})

const PickPage = React.lazy(async () => {
  const mod = await import("@/components/onboarding/PickPage")
  return { default: mod.PickPage }
})

const NovelFlowPage = React.lazy(async () => {
  const mod = await import("@/components/onboarding/NovelFlowPage")
  return { default: mod.NovelFlowPage }
})

/** 分包加载占位：与四区骨架同尺寸，切页时内容区不跳动、不遮挡外壳 */
function LazyViewFallback() {
  return (
    <div className="bg-background flex min-h-0 flex-1 items-center justify-center gap-2 p-8">
      <Spinner className="text-primary size-5" />
      <span className="text-ui-label text-muted-foreground">正在加载工作台…</span>
    </div>
  )
}

export interface OneClickNavOptions {
  replace?: boolean
  dramaId?: string
  /** 显式指定要恢复/写入的工作台现场；不传时由 App 按剧目记忆解析。 */
  novelUiState?: NovelUiState
}

export interface OneClickShellProps {
  view: OneClickView
  dramas: DramaInfo[]
  dramasLoading: boolean
  activeDrama: DramaInfo | null
  styleModel: StyleModel | null
  /** 画风数值（manifest.numbers），供「约多少段」使用；缺省 null */
  numbers: PipelineNumbers | null
  readError: string
  onRetryRead: () => void
  onNavigate: (view: OneClickView, options?: OneClickNavOptions) => void
  onPickDrama: (drama: DramaInfo) => void
  onAfterDramaDelete?: (info: PickAfterDeleteInfo) => void
  onImportNovel: () => void
  onOpenSettings: () => void
  /** 章节钻取的整组视图状态：App 持有并写 URL，Shell 原样透传给 NovelFlowPage，零加工 */
  novelUiState: NovelUiState
  onNovelUiStateChange: (next: NovelUiState, mode: "push" | "replace") => void
}

/** 顶栏任务浮层的耗时口径：与任务中心一致，绝不显示负数 */
function formatTaskDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ${s % 60}s`
  return `${Math.floor(m / 60)}h ${m % 60}m`
}


/**
 * 阶段计数只在「值」变化时替换引用：面板的派生快照即使重新计算，
 * 只要数字没变就不该触发外壳重渲染（否则会把整页再渲染一遍）。
 */
function sameStageMeta(a: DetailStageMeta | null, b: DetailStageMeta | null): boolean {
  if (a === b) return true
  if (!a || !b) return false
  return (
    a.chapter === b.chapter &&
    a.title === b.title &&
    a.total === b.total &&
    a.index === b.index &&
    a.deliveryCount === b.deliveryCount &&
    a.script.done === b.script.done &&
    a.script.chars === b.script.chars &&
    a.assets.count === b.assets.count &&
    a.assets.ready === b.assets.ready &&
    a.storyboard.segments === b.storyboard.segments &&
    a.storyboard.stale === b.storyboard.stale
  )
}


/**
 * 工作室唯一外壳：固定顶栏 + 内容区（最宽 1600）。
 *
 * 骨架用 flex 定高，不用 `calc(100dvh - Npx)`：页头、底栏、页面内滚动区各占各的主轴空间，
 * 任何一处改高度都不会把页面顶出视口或露出空白带。
 */
export function OneClickShell({
  view,
  dramas,
  dramasLoading,
  activeDrama,
  styleModel,
  numbers,
  readError,
  onRetryRead,
  onNavigate,
  onPickDrama,
  onAfterDramaDelete,
  onImportNovel,
  onOpenSettings,
  novelUiState,
  onNovelUiStateChange,
}: OneClickShellProps) {
  const [commandOpen, setCommandOpen] = React.useState(false)
  const [taskCenterOpen, setTaskCenterOpen] = React.useState(false)
  const [taskData, setTaskData] = React.useState<StudioTaskListResponse | null>(null)
  /**
   * Worker 存活状态：任务队列没有 Worker 就不会被执行。首次数据到达前按在线
   * 处理（不误报）；snapshot / 台账响应 / 健康检查三处任一报离线即告警。
   */
  const [workerOnline, setWorkerOnline] = React.useState(true)
  /**
   * 已访问过的一级页面：首屏只挂当前页，访问过才拉分包并保持挂载。
   * 切页后页面不卸载，章节 / 阶段 / 剧本 tab 的现场因此不会丢。
   */
  const [visitedViews, setVisitedViews] = React.useState<OneClickView[]>(() => [view])
  React.useEffect(() => {
    setVisitedViews((prev) => (prev.includes(view) ? prev : [...prev, view]))
  }, [view])
  /** 顶栏阶段步进器：当前章三阶段计数（面板上报） */
  const [stageMeta, setStageMeta] = React.useState<DetailStageMeta | null>(null)
  /** 上报入口按字段去重：同值快照直接丢弃，避免「上报 → 渲染 → 再上报」的循环 */
  const handleStageMetaChange = React.useCallback((next: DetailStageMeta | null) => {
    setStageMeta((prev) => (sameStageMeta(prev, next) ? prev : next))
  }, [])
  const project = activeDrama?.path ?? ""
  /** 任务中心「查看」的一次性落点：消费后由 NovelFlowPage 回调清空 */
  const [novelFocus, setNovelFocus] = React.useState<{ chapter: number; stage: string } | null>(null)
  /** 章节目录折叠态持久化：记忆创作者在剧目内的侧栏偏好（[ 键或顶栏随时展开） */
  const [outlineOpen, setOutlineOpen] = useWorkspaceState<boolean>(
    project || "global",
    "outlineOpen",
    true,
  )
  const toggleOutline = React.useCallback(() => setOutlineOpen((current) => !current), [setOutlineOpen])
  /** 顶栏「交付」只发信号，真正的交付弹窗与状态仍归 NovelFlowPage 所有 */
  const [deliverySignal, setDeliverySignal] = React.useState(0)
  const openDelivery = React.useCallback(() => setDeliverySignal((n) => n + 1), [])
  const clearNovelFocus = React.useCallback(() => setNovelFocus(null), [])
  /** 工作台的回列表回调：稳定引用，任务轮询重渲染外壳时不打破 NovelFlowPage 的 memo */
  const handleBackToPick = React.useCallback(() => onNavigate("pick"), [onNavigate])
  const handleSidebarNavigate = React.useCallback(
    (nextView: OneClickView) => {
      if (nextView === "pick" && view === "prompts" && activeDrama) {
        onNavigate("novel", { dramaId: activeDrama.id })
        return
      }
      onNavigate(nextView)
    },
    [activeDrama, onNavigate, view],
  )
  const detailChapterOpen = view === "novel" && Boolean(activeDrama) && novelUiState.chapter !== null
  const activeDetailTab: DetailTabKey = novelUiState.tab ?? "script"
  React.useEffect(() => {
    if (detailChapterOpen) setOutlineOpen(activeDetailTab === "script")
  }, [activeDetailTab, detailChapterOpen, setOutlineOpen])
  const currentStageMeta = stageMeta?.chapter === novelUiState.chapter ? stageMeta : null
  const handleStageChange = React.useCallback(
    (tab: DetailTabKey) => {
      setOutlineOpen(tab === "script")
      onNovelUiStateChange(
        { chapter: novelUiState.chapter, tab, scriptView: novelUiState.scriptView ?? DEFAULT_SCRIPT_VIEW },
        "replace",
      )
    },
    [novelUiState.chapter, novelUiState.scriptView, onNovelUiStateChange, setOutlineOpen],
  )
  const handlePrimaryAction = React.useCallback(() => {
    if (activeDetailTab === "script") handleStageChange("assets")
    else if (activeDetailTab === "assets") handleStageChange("storyboard")
    else openDelivery()
  }, [activeDetailTab, handleStageChange, openDelivery])
  const primaryLabel = activeDetailTab === "script" ? "进入资产库 →" : activeDetailTab === "assets" ? "进入分镜台 →" : "导出成片"

  /**
   * 任务台账轮询：顶栏徽标与任务中心弹窗共用同一份数据。
   * 运行中 / 弹窗打开时 2.5 秒一次，其余 10 秒一次（离开页面也不影响任务本身）。
   */
  const loadTasks = React.useCallback(
    async (signal?: AbortSignal) => {
      try {
        const res = project
          ? await api.getTasksForProject(project, signal)
          : await api.getTasks(undefined, signal)
        if (res.ok) {
          setTaskData(res)
          setWorkerOnline(res.worker_online !== false)
        }
      } catch (error) {
        if (isAbortError(error)) return
      }
    },
    [project]
  )

  const runningTaskCount = React.useMemo(() => {
    if (!taskData) return 0
    if (!project) return taskData.running
    return taskData.tasks.filter(
      (task) => task.status === "running" && taskBelongsToProject(task, project)
    ).length
  }, [taskData, project])

  // 低频对账：SSE 只负责「有事发生」的即时刷新；30s 拉一次兜住漏帧 / 断线期间的变化。
  usePolling({
    intervalMs: 30000,
    run: loadTasks,
  })

  // 任务状态变更由全局 SSE 推送，避免 2.5s 轮询把页面和数据库一直占着。
  const taskRefreshTimer = React.useRef<number | undefined>(undefined)
  React.useEffect(() => () => {
    if (taskRefreshTimer.current !== undefined) window.clearTimeout(taskRefreshTimer.current)
  }, [])
  const refreshTasksSoon = React.useCallback(() => {
    if (taskRefreshTimer.current !== undefined) return
    taskRefreshTimer.current = window.setTimeout(() => {
      taskRefreshTimer.current = undefined
      void loadTasks()
    }, 600)
  }, [loadTasks])

  useTaskEventsStream({
    project,
    onSnapshot: (data) => {
      // snapshot 自带 worker_online：Worker 掉线第一时间上屏，不等下一轮台账轮询
      if (typeof data.worker_online === "boolean") setWorkerOnline(data.worker_online)
      refreshTasksSoon()
    },
    onUpdate: () => refreshTasksSoon(),
  })

  /** 底坞只读「本剧目正在跑的任务」：跨剧目任务在任务中心里看，避免坞里混入别人的进度 */
  const runningTasks = React.useMemo(() => {
    if (!taskData) return []
    return taskData.tasks
      .filter(
        (task) => task.status === "running" && (!project || taskBelongsToProject(task, project)),
      )
      .sort((a, b) => a.started_at - b.started_at)
  }, [taskData, project])

  // 以服务端时间为基准算耗时：本地时钟偏移会让「已跑 3m」变成负数或越跑越离谱
  const taskClock = taskData?.server_time ?? Math.floor(Date.now() / 1000)

  const openTaskCenter = React.useCallback(() => {
    setTaskCenterOpen(true)
    void loadTasks()
  }, [loadTasks])

  const handleClearTasks = React.useCallback(async () => {
    try {
      const res = await api.clearTasks()
      if (res.ok) toast.success(res.message || "已清空已结束的任务")
      await loadTasks()
    } catch {
      toast.error("清空任务记录失败")
    }
  }, [loadTasks])

  const handleStopTask = React.useCallback(
    async (task: StudioTask) => {
      const cancelId = taskCancelIdOf(task)
      const request = taskStopRequestOf(task)
      if (!cancelId && !request) return
      // 统一任务总线的 job id 是权威入口；/llm/cancel 只保留给没有台账的旧请求
      if (cancelId) {
        await api.cancelTask(cancelId)
        return
      }
      await api.cancelLLMRequest(request!.requestId, project || request!.project)
    },
    [project]
  )

  /** 「查看」只跳到本剧目对应章；别的剧目的任务先提示切换，绝不偷偷切走当前剧目 */
  const handleViewTask = React.useCallback(
    (task: StudioTask) => {
      const target = taskViewTargetOf(task)
      if (!target) return
      if (project && projectKeyOf(project) !== projectKeyOf(target.project)) {
        toast.info("这个任务属于另一个剧目，先回到「我的剧目」切换后再查看")
        return
      }
      setTaskCenterOpen(false)
      setNovelFocus({ chapter: target.ep, stage: target.stage })
      if (view !== "novel") onNavigate("novel")
    },
    [onNavigate, project, view]
  )

  // 命令面板：Ctrl/⌘K 保留；输入框里不劫持，避免影响搜索与备注。
  React.useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() !== "k" || !(event.metaKey || event.ctrlKey)) return
      const target = event.target as HTMLElement | null
      const tag = target?.tagName?.toLowerCase()
      if (tag === "input" || tag === "textarea" || target?.isContentEditable) return
      event.preventDefault()
      setCommandOpen((current) => !current)
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [])

  // 工作台键盘：1/2/3 切阶段（演示页 v4），[ 折叠章节目录；输入框内一律不劫持
  React.useEffect(() => {
    if (!detailChapterOpen) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return
      const target = event.target as HTMLElement | null
      const tag = target?.tagName?.toLowerCase()
      if (tag === "input" || tag === "textarea" || target?.isContentEditable) return
      if (event.key === "1" || event.key === "2" || event.key === "3") {
        event.preventDefault()
        handleStageChange(
          event.key === "1" ? "script" : event.key === "2" ? "assets" : "storyboard",
        )
        return
      }
      if (event.key === "[") {
        event.preventDefault()
        toggleOutline()
      }
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [detailChapterOpen, handleStageChange, toggleOutline])

  const { data: auth } = useAuthMe()
  const serviceRestart = useServiceRestart()
  const handleWorkerRecovered = React.useCallback(() => {
    void loadTasks()
  }, [loadTasks])
  const workerRestart = useWorkerRestart({ onRecovered: handleWorkerRecovered })
  const logout = useLogout()
  const showLogout = Boolean(auth?.auth_enabled && auth.user)
  const handleLogout = React.useCallback(async () => {
    try {
      await logout()
      toast.success("已退出登录")
    } catch {
      toast.error("退出登录失败")
    }
  }, [logout])

  const headerActions = (
    <>
        {/* 任务：顶栏浮层先给「正在跑什么 + 真实进度」，全量台账仍由任务中心承接。
            Modal 会遮住正文，长任务时代价太高——演示页 v4 的形态。 */}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              size="sm"
              className="h-9 gap-2 rounded-lg border border-border bg-card px-3 text-ui-label"
              aria-label={
                !workerOnline
                  ? "任务队列，Worker 离线"
                  : runningTaskCount > 0
                    ? `任务队列，${runningTaskCount} 项进行中`
                    : "任务队列"
              }
            >
              <ListChecks className="size-4" />
              <span>任务</span>
              {!workerOnline ? (
                <span aria-hidden className="size-1.5 animate-pulse rounded-full bg-destructive" />
              ) : runningTaskCount > 0 ? (
                <>
                  <span aria-hidden className="size-1.5 animate-pulse rounded-full bg-cta" />
                  <span className="font-mono text-ui-micro tabular-nums">{runningTaskCount}</span>
                </>
              ) : null}
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-80 p-0">
            <div className="border-border flex items-center justify-between border-b px-3 py-2">
              <span className="text-ui-label font-semibold">任务队列</span>
              <span className="text-ui-micro text-muted-foreground tabular-nums">
                {`${runningTaskCount} 项进行中`}
              </span>
            </div>
            {!workerOnline ? (
              <div className="border-destructive/40 bg-destructive/[0.06] text-destructive border-b px-3 py-2 text-ui-label leading-relaxed">
                后台执行进程（Worker）未启动或已离线：新任务会入队失败，已排队任务不会被执行。
                请在服务器上运行 scripts/start_worker.ps1 后重试。
              </div>
            ) : null}
            <div className="max-h-64 space-y-1.5 overflow-y-auto p-2">
              {runningTasks.length === 0 ? (
                <div className="text-ui-micro text-muted-foreground px-2 py-6 text-center">
                  当前没有进行中的任务
                </div>
              ) : (
                runningTasks.slice(0, 4).map((task) => {
                  const batchIndex = Number(task.meta?.batch_index || 0)
                  const batchTotal = Number(task.meta?.batch_total || 0)
                  // 服务端已输出 0..100 口径的 progress，这里只做钳位，绝不再乘 100
                  const percent =
                    batchTotal > 1 && batchIndex > 0
                      ? Math.min(99, ((batchIndex - 1) / batchTotal) * 100)
                      : typeof task.progress === "number"
                        ? Math.min(99, Math.max(0, task.progress))
                        : task.total && task.total > 0
                          ? Math.min(99, (task.done / task.total) * 100)
                          : null
                  return (
                    <div key={task.id} className="border-border bg-card rounded-lg border p-2.5">
                      <div className="flex items-baseline justify-between gap-2">
                        <span className="text-ui-label min-w-0 truncate font-medium">
                          {task.title}
                        </span>
                        <span className="text-ui-micro text-muted-foreground shrink-0 font-mono tabular-nums">
                          {percent === null ? formatTaskDuration(taskClock - task.started_at) : `${Math.round(percent)}%`}
                        </span>
                      </div>
                      <div className="bg-muted mt-1.5 h-0.5 overflow-hidden rounded-full">
                        <div
                          className="bg-primary h-full rounded-full transition-[width]"
                          style={{ width: `${percent ?? 6}%` }}
                        />
                      </div>
                      <div className="text-ui-micro text-muted-foreground mt-1.5 flex justify-between gap-2">
                        <span className="truncate">{task.kind_label}</span>
                        <span className="shrink-0 font-mono">
                          {formatTaskDuration(taskClock - task.started_at)}
                        </span>
                      </div>
                    </div>
                  )
                })
              )}
            </div>
            <DropdownMenuItem
              onSelect={openTaskCenter}
              className="text-ui-label border-border justify-center gap-1.5 border-t py-2"
            >
              <ListChecks className="size-3.5" />
              打开任务中心
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>

        <Button
          variant="ghost"
          size="icon-sm"
          onClick={serviceRestart.requestConfirm}
          disabled={serviceRestart.restarting}
          aria-label={serviceRestart.restarting ? "API 正在重启" : "重启 API"}
          title={serviceRestart.restarting ? "API 正在重启…" : "重启 API 服务"}
          className="size-9 rounded-lg hover:bg-accent"
        >
          <RotateCw className={`size-4 ${serviceRestart.restarting ? "animate-spin" : ""}`} />
        </Button>
        <Button
          variant="ghost"
          size="icon-sm"
          onClick={workerRestart.requestConfirm}
          disabled={workerRestart.restarting}
          aria-label={workerRestart.restarting ? "Worker 正在重启" : "重启 Worker"}
          title={workerRestart.restarting ? "Worker 正在重启…" : "重启 Worker"}
          className={`size-9 rounded-lg hover:bg-accent ${!workerOnline ? "text-destructive" : ""}`}
        >
          <Cpu className={`size-4 ${workerRestart.restarting ? "animate-spin" : ""}`} />
        </Button>

        <Button
          variant="ghost"
          size="icon-sm"
          onClick={onOpenSettings}
          aria-label="设置"
          title="设置"
          className="size-9 rounded-lg border border-border bg-card hover:border-border-strong"
        >
          <Settings className="size-4" />
        </Button>

        {showLogout ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label="更多系统操作"
                className="size-9 rounded-lg hover:bg-accent"
              >
                <MoreHorizontal />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-52">
              <DropdownMenuItem
                onSelect={() => void handleLogout()}
                className="text-ui-label text-destructive-strong focus:text-destructive-strong gap-2"
              >
                <LogOut />
                退出登录
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}

        {detailChapterOpen ? (
          <Button
            size="sm"
            onClick={handlePrimaryAction}
            className="ml-1 h-9 shrink-0 gap-1.5 rounded-lg bg-primary px-4 text-ui-label font-semibold text-primary-foreground shadow-xs hover:bg-primary/90"
          >
            {activeDetailTab === "storyboard" ? <Download className="size-3.5" /> : null}
            {primaryLabel}
          </Button>
        ) : null}
    </>
  )

  /**
   * 三个一级页面的可见与挂载判据：
   * 可见 = 当前 view 命中（无剧目时回落到「我的剧目」）；
   * 挂载 = 可见 或 曾经访问过一轮，后者保证切页后页面还活着、状态不丢。
   */
  const promptVisible = view === "prompts"
  const pickVisible = view === "pick" || (!activeDrama && view !== "prompts")
  const novelVisible = Boolean(activeDrama) && view === "novel"

  return (
    <div className="bg-canvas text-foreground flex h-dvh min-h-0 w-full justify-center overflow-hidden p-2.5">
      <div className="flex h-full min-h-0 w-full flex-col gap-2.5 overflow-hidden">
        <header className="relative flex h-14 shrink-0 items-center justify-between rounded-2xl bg-background surface-island px-4">
          <div className="flex min-w-0 items-center gap-1.5">
            {detailChapterOpen ? (
              <>
                <Button
                  variant="ghost"
                  size="icon-sm"
                  onClick={() => onNavigate("pick")}
                  aria-label="返回项目列表"
                  title="返回项目列表"
                  className="size-9 rounded-lg"
                >
                  <ChevronLeft className="size-4" />
                </Button>
                <div className="h-5 w-px bg-border-strong" />
                <button
                  type="button"
                  onClick={toggleOutline}
                  aria-label="章节目录"
                  aria-expanded={outlineOpen}
                  title="展开/收起章节目录 ( [ )"
                  className="flex h-9 max-w-[300px] min-w-0 cursor-pointer items-center gap-2 rounded-lg border border-border bg-card px-3 text-ui-label font-medium text-foreground hover:border-border-strong hover:bg-accent"
                >
                  <List className="size-3.5 shrink-0 text-muted-foreground" />
                  <span className="truncate font-mono text-ui-label text-foreground">
                    {`#${String(currentStageMeta?.index ?? novelUiState.chapter ?? 1).padStart(2, "0")} ${currentStageMeta?.title || activeDrama?.name || "未命名章节"}`}
                  </span>
                  <ChevronDown className={`size-3.5 shrink-0 text-muted-foreground transition-transform ${outlineOpen ? "rotate-180" : ""}`} />
                </button>
              </>
            ) : (
              <div className="flex min-w-0 items-center gap-2">
                <span className="text-ui-heading truncate font-semibold tracking-tight text-foreground">
                  {view === "prompts" ? "指令与词典中心" : "我的剧目"}
                </span>
                {view === "prompts" && activeDrama ? (
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => onNavigate("novel")}
                    className="h-8 rounded-lg border border-border-strong bg-card px-3 text-ui-label text-foreground"
                  >
                    {`返回《${activeDrama.name}》`}
                  </Button>
                ) : null}
              </div>
            )}
          </div>

          {detailChapterOpen ? (
            <div className="absolute left-1/2 -translate-x-1/2">
              <DetailStageStepper meta={currentStageMeta} activeTab={activeDetailTab} onChange={handleStageChange} />
            </div>
          ) : null}

          <div className="flex min-w-0 items-center justify-end gap-1.5">{headerActions}</div>
        </header>

        <div className="flex min-h-0 min-w-0 flex-1 gap-2.5 overflow-hidden">
          <WorkbenchSidebar
            view={view}
            stats={null}
            onNavigate={handleSidebarNavigate}
            onOpenSettings={onOpenSettings}
          />

          <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
            {promptVisible || visitedViews.includes("prompts") ? (
              <div
                className={`flex min-h-0 min-w-0 flex-1 flex-col ${promptVisible ? "" : "hidden"}`}
              >
                <React.Suspense fallback={<LazyViewFallback />}>
                  <PromptStudioPage
                    key={activeDrama?.path ?? "global"}
                    activeDrama={activeDrama}
                    onBackToWorkflow={() => onNavigate(activeDrama ? "novel" : "pick")}
                  />
                </React.Suspense>
              </div>
            ) : null}

            {pickVisible || visitedViews.includes("pick") ? (
              <div
                className={`flex min-h-0 min-w-0 flex-1 flex-col rounded-2xl bg-background surface-island p-6 ${
                  pickVisible ? "" : "hidden"
                }`}
              >
                <React.Suspense fallback={<LazyViewFallback />}>
                  <PickPage
                    dramas={dramas}
                    loading={dramasLoading}
                    activeDramaPath={activeDrama?.path ?? ""}
                    readError={readError}
                    onRetry={onRetryRead}
                    onPick={onPickDrama}
                    onAfterDelete={onAfterDramaDelete}
                    onImport={onImportNovel}
                  />
                </React.Suspense>
              </div>
            ) : null}

            {activeDrama && (novelVisible || visitedViews.includes("novel")) ? (
              <div
                className={`flex min-h-0 min-w-0 flex-1 flex-col ${novelVisible ? "" : "hidden"}`}
              >
                <React.Suspense fallback={<LazyViewFallback />}>
                  <NovelFlowPage
                    key={activeDrama.path}
                    drama={activeDrama}
                    styleModel={styleModel}
                    numbers={numbers}
                    readError={readError}
                    onRetryRead={onRetryRead}
                    onBack={handleBackToPick}
                    focusTarget={novelFocus}
                    onFocusConsumed={clearNovelFocus}
                    novelUiState={novelUiState}
                    onNovelUiStateChange={onNovelUiStateChange}
                    onStageMetaChange={handleStageMetaChange}
                    stageTabsExternal
                    outlineOpen={outlineOpen}
                    onCloseOutline={() => setOutlineOpen(false)}
                    deliverySignal={deliverySignal}
                    runningTaskCount={runningTaskCount}
                    onOpenTaskCenter={openTaskCenter}
                  />
                </React.Suspense>
              </div>
            ) : null}
          </div>
        </div>
      </div>

      <TaskCenterModal
        open={taskCenterOpen}
        onOpenChange={setTaskCenterOpen}
        data={taskData}
        onClear={handleClearTasks}
        currentProject={project}
        onStop={handleStopTask}
        onView={handleViewTask}
        onRefresh={() => void loadTasks()}
      />

      <RestartServiceDialog
        open={serviceRestart.confirmOpen}
        onOpenChange={serviceRestart.setConfirmOpen}
        restarting={serviceRestart.restarting}
        onConfirm={() => void serviceRestart.requestRestart()}
      />
      <RestartServiceDialog
        open={workerRestart.confirmOpen}
        onOpenChange={workerRestart.setConfirmOpen}
        restarting={workerRestart.restarting}
        onConfirm={() => void workerRestart.requestRestart()}
        target="worker"
        phase={workerRestart.phase}
      />

      <CommandDialog open={commandOpen} onOpenChange={setCommandOpen}>
        <CommandInput placeholder="输入操作，例如剧目、设置" />
        <CommandList>
          <CommandEmpty>没有匹配的操作</CommandEmpty>
          <CommandGroup heading="导航">
            <CommandItem
              onSelect={() => {
                setCommandOpen(false)
                // 与侧栏同语义：在指令中心有活跃剧目时回工作现场，其余场景去列表
                if (view === "prompts" && activeDrama) onNavigate("novel")
                else onNavigate("pick")
              }}
            >
              <FolderOpen />
              我的剧目
            </CommandItem>
            {activeDrama ? (
              <CommandItem
                onSelect={() => {
                  setCommandOpen(false)
                  onNavigate("novel", { dramaId: activeDrama.id })
                }}
              >
                <Clapperboard />
                回到当前剧目
              </CommandItem>
            ) : null}
            <CommandItem
              onSelect={() => {
                setCommandOpen(false)
                onNavigate("prompts")
              }}
            >
              <Sparkles />
              指令与词典中心
            </CommandItem>
          </CommandGroup>
          <CommandGroup heading="其它">
            <CommandItem
              onSelect={() => {
                setCommandOpen(false)
                onOpenSettings()
              }}
            >
              <Settings />
              设置
            </CommandItem>
          </CommandGroup>
        </CommandList>
      </CommandDialog>
    </div>
  )
}
