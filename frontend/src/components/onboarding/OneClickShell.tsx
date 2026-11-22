import * as React from "react"
import {
  Clapperboard,
  Command as CommandIcon,
  FolderOpen,
  ListChecks,
  Moon,
  RotateCw,
  Settings,
  Sparkles,
  Sun,
} from "lucide-react"
import { toast } from "sonner"

import { api } from "@/api/client"
import { isAbortError } from "@/api/http"
import { RestartServiceDialog } from "@/components/common/RestartServiceDialog"
import { TaskCenterModal } from "@/components/modals/TaskCenterModal"
import { useTheme } from "@/components/theme-provider"
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from "@/components/ui/breadcrumb"
import { Button } from "@/components/ui/button"
import { ButtonGroup } from "@/components/ui/button-group"
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command"
import { Kbd } from "@/components/ui/kbd"
import { Separator } from "@/components/ui/separator"
import { SidebarInset, SidebarProvider, SidebarTrigger } from "@/components/ui/sidebar"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { PickPage } from "@/components/onboarding/PickPage"
import type { PickAfterDeleteInfo } from "@/components/onboarding/PickPage"
import { WorkbenchSidebar } from "@/components/onboarding/novel/WorkbenchSidebar"
import type { WorkbenchStats } from "@/components/onboarding/novel/WorkbenchSidebar"
import { NovelFlowPage } from "@/components/onboarding/NovelFlowPage"
import { PromptStudioPage } from "@/components/prompts/PromptStudioPage"
import { useServiceRestart } from "@/hooks/useServiceRestart"
import { usePolling } from "@/hooks/use-polling"
import { projectKeyOf, taskBelongsToProject, taskStopRequestOf, taskViewTargetOf } from "@/lib/novelFlow"
import type { DramaInfo, PipelineNumbers, StudioTask, StudioTaskListResponse, StyleModel } from "@/types"

/**
 * 页面路径：我的剧目 · 原著与分集 · 指令与词典中心
 */
export type OneClickView = "pick" | "novel" | "prompts"

export interface OneClickNavOptions {
  replace?: boolean
  dramaId?: string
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
}: OneClickShellProps) {
  const [commandOpen, setCommandOpen] = React.useState(false)
  const [taskCenterOpen, setTaskCenterOpen] = React.useState(false)
  const [taskData, setTaskData] = React.useState<StudioTaskListResponse | null>(null)
  /** 任务中心「查看」的一次性落点：消费后由 NovelFlowPage 回调清空 */
  const [novelFocus, setNovelFocus] = React.useState<{ ep: number; stage: string } | null>(null)
  /** 剧目页上报的流程统计：只用于侧栏底部的只读展示 */
  const [novelStats, setNovelStats] = React.useState<WorkbenchStats | null>(null)
  const clearNovelFocus = React.useCallback(() => setNovelFocus(null), [])
  /** 工作台的回列表回调：稳定引用，任务轮询重渲染外壳时不打破 NovelFlowPage 的 memo */
  const handleBackToPick = React.useCallback(() => onNavigate("pick"), [onNavigate])
  const restart = useServiceRestart()
  const project = activeDrama?.path ?? ""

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
        if (res.ok) setTaskData(res)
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

  usePolling({
    intervalMs: taskCenterOpen || runningTaskCount > 0 ? 2500 : 10000,
    run: loadTasks,
  })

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
      const request = taskStopRequestOf(task)
      if (!request) return
      await api.cancelLLMRequest(request.requestId, project || request.project)
    },
    [project]
  )

  /** 「查看」只跳到本剧目对应集；别的剧目的任务先提示切换，绝不偷偷切走当前剧目 */
  const handleViewTask = React.useCallback(
    (task: StudioTask) => {
      const target = taskViewTargetOf(task)
      if (!target) return
      if (project && projectKeyOf(project) !== projectKeyOf(target.project)) {
        toast.info("这个任务属于另一个剧目，先回到「我的剧目」切换后再查看")
        return
      }
      setTaskCenterOpen(false)
      setNovelFocus({ ep: target.ep, stage: target.stage })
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

  // 主题快捷切换：只翻 light/dark；「跟随系统」的三态精控在设置弹窗里
  const { resolved, toggle: toggleTheme } = useTheme()

  const headerActions = (
    <>
        <ButtonGroup className="shrink-0">
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="outline"
                size="icon-sm"
                onClick={toggleTheme}
                aria-label={resolved === "dark" ? "切换到浅色主题" : "切换到深色主题"}
              >
                {resolved === "dark" ? <Sun /> : <Moon />}
              </Button>
            </TooltipTrigger>
            <TooltipContent>
              {resolved === "dark" ? "切换到浅色主题" : "切换到深色主题"}
            </TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="outline"
                size="icon-sm"
                className="relative"
                onClick={openTaskCenter}
                aria-label={
                  runningTaskCount > 0 ? `任务中心，${runningTaskCount} 项进行中` : "任务中心"
                }
              >
                <ListChecks />
                {runningTaskCount > 0 ? (
                  <span
                    aria-hidden
                    className="bg-primary text-primary-foreground absolute -top-1 -right-1 flex min-w-4 items-center justify-center rounded-full px-1 text-2xs font-semibold tabular-nums"
                  >
                    {runningTaskCount > 99 ? "99+" : runningTaskCount}
                  </span>
                ) : null}
              </Button>
            </TooltipTrigger>
            <TooltipContent>
              {runningTaskCount > 0 ? `任务中心 · ${runningTaskCount} 项进行中` : "任务中心"}
            </TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant={view === "prompts" ? "secondary" : "outline"}
                size="icon-sm"
                onClick={() => onNavigate(view === "prompts" ? (activeDrama ? "novel" : "pick") : "prompts")}
                aria-label="指令与词典中心"
              >
                <Sparkles />
              </Button>
            </TooltipTrigger>
            <TooltipContent>指令与词典中心</TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="outline"
                size="icon-sm"
                onClick={onOpenSettings}
                aria-label="设置"
              >
                <Settings />
              </Button>
            </TooltipTrigger>
            <TooltipContent>设置</TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="outline"
                size="icon-sm"
                disabled={restart.restarting}
                onClick={restart.requestConfirm}
                aria-label="重启服务"
              >
                <RotateCw className={restart.restarting ? "animate-spin" : undefined} />
              </Button>
            </TooltipTrigger>
            <TooltipContent>{restart.restarting ? "正在重启…" : "重启服务"}</TooltipContent>
          </Tooltip>
        </ButtonGroup>

        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={() => setCommandOpen(true)}
              aria-label="命令面板"
            >
              <CommandIcon />
            </Button>
          </TooltipTrigger>
          <TooltipContent>
            <span className="flex items-center gap-1.5">
              命令面板 <Kbd>Ctrl</Kbd>
              <Kbd>K</Kbd>
            </span>
          </TooltipContent>
        </Tooltip>
    </>
  )

  return (
    <SidebarProvider
      className="bg-background text-foreground flex h-dvh min-h-0 w-full overflow-hidden"
      style={{ "--sidebar-width": "16rem" } as React.CSSProperties}
    >
      <WorkbenchSidebar
        view={view}
        dramaName={view === "novel" ? (activeDrama?.name ?? "") : ""}
        hasDrama={Boolean(activeDrama)}
        stats={view === "novel" ? novelStats : null}
        onNavigate={(next) => onNavigate(next)}
      />

      <SidebarInset className="border-border flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden border-l">
        <header className="border-border bg-card/95 supports-[backdrop-filter]:bg-card/80 flex h-14 shrink-0 items-center gap-2 border-b px-4 backdrop-blur">
          <SidebarTrigger className="-ml-1" />
          <Separator orientation="vertical" className="mr-1 data-[orientation=vertical]:h-4" />
          <Breadcrumb>
            <BreadcrumbList className="text-ui-body flex-nowrap items-center gap-1.5 overflow-hidden">
              {view === "prompts" ? (
                <BreadcrumbItem className="min-w-0">
                  <BreadcrumbPage className="text-ui-body min-w-0 truncate font-semibold">
                    指令与词典中心
                  </BreadcrumbPage>
                </BreadcrumbItem>
              ) : view === "novel" && activeDrama ? (
                <>
                  <BreadcrumbItem className="shrink-0">
                    <BreadcrumbLink asChild>
                      <button
                        type="button"
                        onClick={() => onNavigate("pick")}
                        className="text-ui-body cursor-pointer text-muted-foreground"
                      >
                        我的剧目
                      </button>
                    </BreadcrumbLink>
                  </BreadcrumbItem>
                  <BreadcrumbSeparator className="shrink-0" />
                  <BreadcrumbItem className="min-w-0">
                    <span className="text-ui-body max-w-64 truncate text-muted-foreground">
                      {activeDrama.name}
                    </span>
                  </BreadcrumbItem>
                  <BreadcrumbSeparator className="shrink-0" />
                  <BreadcrumbItem className="min-w-0">
                    <BreadcrumbPage className="text-ui-body min-w-0 truncate font-semibold">
                      原著与分集
                    </BreadcrumbPage>
                  </BreadcrumbItem>
                </>
              ) : (
                <BreadcrumbItem className="min-w-0">
                  <BreadcrumbPage className="text-ui-body min-w-0 truncate font-semibold">
                    我的剧目
                  </BreadcrumbPage>
                </BreadcrumbItem>
              )}
            </BreadcrumbList>
          </Breadcrumb>

          <div className="ml-auto flex shrink-0 items-center gap-2">{headerActions}</div>
        </header>

        {/* 内容区不滚动：滚动只发生在页面自己的滚动容器里，避免「页面 + 面板」双滚动 */}
        {/* 状态保留机制：左侧栏切页时保持 NovelFlowPage 挂载，不重置章节及分镜/资产/剧本 tab 状态 */}
        <div className="workbench-canvas flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          {view === "prompts" ? (
            <div className="flex min-h-0 min-w-0 flex-1 flex-col p-0">
              <PromptStudioPage
                activeDrama={activeDrama}
                onBackToWorkflow={() => onNavigate(activeDrama ? "novel" : "pick")}
              />
            </div>
          ) : null}

          <div
            className={`flex min-h-0 min-w-0 flex-1 flex-col p-4 ${
              view === "pick" || (!activeDrama && view !== "prompts") ? "" : "hidden"
            }`}
          >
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
          </div>

          {activeDrama ? (
            <div
              className={`flex min-h-0 min-w-0 flex-1 flex-col p-4 ${
                view === "novel" ? "" : "hidden"
              }`}
            >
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
                onStatsChange={setNovelStats}
              />
            </div>
          ) : null}
        </div>
      </SidebarInset>

      <RestartServiceDialog
        open={restart.confirmOpen}
        onOpenChange={restart.setConfirmOpen}
        restarting={restart.restarting}
        onConfirm={() => void restart.requestRestart()}
      />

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

      <CommandDialog open={commandOpen} onOpenChange={setCommandOpen}>
        <CommandInput placeholder="输入操作，例如剧目、设置" />
        <CommandList>
          <CommandEmpty>没有匹配的操作</CommandEmpty>
          <CommandGroup heading="导航">
            <CommandItem
              onSelect={() => {
                setCommandOpen(false)
                onNavigate("pick")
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
                原著与分集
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
    </SidebarProvider>
  )
}
