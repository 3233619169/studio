import * as React from "react"
import {
  CheckCircle2,
  Clapperboard,
  Eye,
  Image as ImageIcon,
  Mic,
  Radio,
  Sparkles,
  Square,
  Trash2,
  Wrench,
  XCircle,
} from "lucide-react"
import { toast } from "sonner"

import { api } from "@/api/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "@/components/ui/empty"
import { Progress } from "@/components/ui/progress"
import { ScrollArea } from "@/components/ui/scroll-area"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { cn } from "@/lib/utils"
import {
  countClearableStudioTasks,
  getStudioTaskStatusPresentation,
} from "@/lib/studioTaskStatus"
import {
  taskBelongsToProject,
  taskStallInfoOf,
  taskStopRequestOf,
  taskViewTargetOf,
} from "@/lib/novelFlow"
import { getStreamActivity, streamRequestIdOf } from "@/lib/streamActivity"
import type { StudioTask, StudioTaskKind, StudioTaskListResponse } from "@/types"

interface TaskCenterModalProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  data: StudioTaskListResponse | null
  onClear: () => Promise<void>
  /**
   * 当前剧目（绝对路径或目录名）。传入后弹窗默认只显示本剧目的任务，
   * 并提供「全部剧目」切换；不传时等价于「全部剧目」。
   */
  currentProject?: string
  /** 停止一个运行中的任务。缺省时由弹窗自己调用 /llm/cancel。 */
  onStop?: (task: StudioTask) => Promise<void>
  /** 「查看」跳转到对应集。缺省时不渲染查看按钮（没有可去的地方）。 */
  onView?: (task: StudioTask) => void
  /** 停止成功后通知外部重新拉取台账；缺省时等外部轮询自然刷新。 */
  onRefresh?: () => void
}

const KIND_ICONS: Record<StudioTaskKind, React.ElementType> = {
  llm: Sparkles,
  image: ImageIcon,
  video: Clapperboard,
  audio: Mic,
  system: Wrench,
}

const KIND_FILTERS: { value: "all" | StudioTaskKind; label: string }[] = [
  { value: "all", label: "全部" },
  { value: "llm", label: "大模型" },
  { value: "image", label: "生图" },
  { value: "video", label: "视频" },
  { value: "audio", label: "配音" },
]

type Scope = "project" | "all"

/** 空台账的稳定引用：`data?.tasks || []` 每次渲染都会造新数组，让下面的 memo 永远失效 */
const EMPTY_TASKS: readonly StudioTask[] = []

function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ${s % 60}s`
  return `${Math.floor(m / 60)}h ${m % 60}m`
}

function formatClock(ts: number): string {
  const d = new Date(ts * 1000)
  const p = (n: number) => String(n).padStart(2, "0")
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

const TaskRow: React.FC<{
  task: StudioTask
  now: number
  stopping: boolean
  onStop: (task: StudioTask) => void
  onView?: (task: StudioTask) => void
}> = ({ task, now, stopping, onStop, onView }) => {
  const Icon = KIND_ICONS[task.kind] || Wrench
  const running = task.status === "running"
  const badge = getStudioTaskStatusPresentation(task.status)
  const elapsed = running ? now - task.started_at : task.elapsed

  const batchIndex = Number(task.meta?.batch_index || 0)
  const batchTotal = Number(task.meta?.batch_total || 0)
  const isBatch = batchTotal > 1 && batchIndex > 0
  const batchLabel = isBatch ? `${batchIndex}/${batchTotal}` : ""

  // 90 秒无新输出：只提示、不自动停（停止是用户的决定）。
  // 活性含流内事件：模型在吐字时台账 updated_at 可能不动，事件在滚就绝不标黄。
  const stall = taskStallInfoOf(task, now, {
    lastStreamEventAt: getStreamActivity(streamRequestIdOf(task.meta)),
  })
  // 只有大模型任务能从任务中心停；其余任务去各自页面停
  const stopRequest = taskStopRequestOf(task)
  const viewTarget = taskViewTargetOf(task)
  const canView = Boolean(viewTarget && onView)

  let percent: number | null = null
  if (task.status === "done") {
    percent = 100
  } else if (running && isBatch) {
    percent = Math.min(99, Math.max(0, ((batchIndex - 1) / batchTotal) * 100))
  } else if (running && task.progress != null) {
    percent = task.progress * 100
  }

  const subtitle = [task.detail, task.meta?.project, batchLabel ? `批量 ${batchLabel}` : ""]
    .filter(Boolean)
    .join(" · ")

  return (
    <div
      className={cn(
        "rounded-xl border border-border/70 bg-card/70 p-3.5 shadow-2xs transition-all hover:shadow-xs",
        running && "border-info/40 bg-info/[0.04]",
        // 超时用红色：设计系统只保留「正常 / 出问题」两档，卡住就是需要处理的问题
        stall.stalled && "border-destructive/50 bg-destructive/[0.06]",
      )}
    >
      <div className="flex items-start gap-3">
        <span
          className={cn(
            "mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-lg border",
            running
              ? "border-info/30 bg-info/15 text-info-strong shadow-2xs"
              : task.status === "error"
                ? "border-destructive/30 bg-destructive/10 text-destructive"
                : "border-border/40 bg-muted text-muted-foreground"
          )}
        >
          <Icon className="size-4" />
        </span>

        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            <span className="min-w-0 max-w-full truncate text-ui-body font-semibold">{task.title}</span>
            <Badge variant={badge.variant} size="sm">
              {running && (
                <span className="bg-current size-1.5 animate-pulse rounded-full" />
              )}
              {badge.label}
            </Badge>
            {task.model && (
              <Badge variant="outline" size="sm" className="max-w-[220px] truncate">
                {task.model}
              </Badge>
            )}
            <span className="text-muted-foreground ml-auto shrink-0 font-mono text-ui-label tabular-nums">
              {formatClock(task.started_at)} · {formatDuration(elapsed)}
            </span>
          </div>

          {subtitle && (
            <div className="text-muted-foreground mt-1 break-words text-ui-body leading-relaxed">{subtitle}</div>
          )}

          {(running || task.status === "done") && (
            <Progress
              className={cn("mt-2 h-1.5 rounded-full", percent == null && "animate-pulse")}
              value={percent ?? 100}
              indicatorClassName={
                task.status === "error"
                  ? "bg-destructive"
                  : running && percent == null
                    ? "bg-info/60"
                    : undefined
              }
            />
          )}

          {stall.stalled ? (
            <div className="text-destructive-strong mt-1.5 break-words text-ui-body leading-relaxed">
              {stall.note}
            </div>
          ) : null}

          {task.error ? (
            <div className="text-destructive mt-1.5 line-clamp-3 text-ui-body leading-relaxed">
              {task.error}
            </div>
          ) : task.note ? (
            <div className="text-muted-foreground mt-1.5 break-words text-ui-body leading-relaxed">{task.note}</div>
          ) : null}

          {(running || canView) && (
            <div className="mt-2.5 flex min-w-0 items-center gap-2">
              {running && stopRequest ? (
                <Button
                  size="xs"
                  variant="outline"
                  disabled={stopping}
                  onClick={() => onStop(task)}
                  className="gap-1 shadow-2xs"
                >
                  <Square className="size-3" />
                  {stopping ? "正在停…" : "停止"}
                </Button>
              ) : null}
              {running && !stopRequest && task.kind !== "llm" ? (
                <span className="text-muted-foreground text-ui-label truncate">
                  {`${task.kind_label || "这类"}任务请到对应页面停止`}
                </span>
              ) : null}
              {canView ? (
                <Button size="xs" variant="outline" onClick={() => onView?.(task)} className="gap-1 shadow-2xs">
                  <Eye className="size-3" />
                  查看
                </Button>
              ) : null}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

export const TaskCenterModal: React.FC<TaskCenterModalProps> = ({
  open,
  onOpenChange,
  data,
  onClear,
  currentProject,
  onStop,
  onView,
  onRefresh,
}) => {
  const [filter, setFilter] = React.useState<"all" | StudioTaskKind>("all")
  // 默认只看当前剧目；没有当前剧目时只能看全部
  const [scope, setScope] = React.useState<Scope>(currentProject ? "project" : "all")
  const [now, setNow] = React.useState(() => Date.now() / 1000)
  const [clearing, setClearing] = React.useState(false)
  const [stoppingId, setStoppingId] = React.useState<string | null>(null)

  React.useEffect(() => {
    if (!open) return
    const timer = setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => clearInterval(timer)
  }, [open])

  const tasks = data?.tasks ?? EMPTY_TASKS

  // 剧目范围优先，再叠加类型筛选：两个条件互不掩盖
  const scoped = React.useMemo(() => {
    if (scope === "all" || !currentProject) return tasks
    return tasks.filter((task) => taskBelongsToProject(task, currentProject))
  }, [tasks, scope, currentProject])

  const counts = React.useMemo(
    () => ({
      done: scoped.filter((task) => task.status === "done").length,
      error: scoped.filter((task) => task.status === "error").length,
      submitted: scoped.filter((task) => task.status === "submitted").length,
      // 清空按钮要能清掉用户主动停止的任务，计数口径与 tooltip 保持一致
      cancelled: scoped.filter((task) => task.status === "cancelled").length,
    }),
    [scoped],
  )
  const running = scoped.filter((task) => task.status === "running").length
  const finished = countClearableStudioTasks(counts)

  const filtered = React.useMemo(
    () => (filter === "all" ? scoped : scoped.filter((t) => t.kind === filter)),
    [scoped, filter],
  )

  const handleClear = async () => {
    setClearing(true)
    try {
      await onClear()
    } finally {
      setClearing(false)
    }
  }

  const handleStop = async (task: StudioTask) => {
    const request = taskStopRequestOf(task)
    if (!request || stoppingId) return
    // 后端按项目校验 request_id：跨剧目停止注定被拒，先让用户切到那个剧目
    if (currentProject && !taskBelongsToProject(task, currentProject)) {
      toast.info("这个任务属于另一个剧目，先切换到该剧目再停止")
      return
    }
    setStoppingId(task.id)
    try {
      if (onStop) {
        await onStop(task)
      } else {
        // 缺省实现：直接打后端的取消接口，旧入口（工作台）也能停
        await api.cancelLLMRequest(request.requestId, request.project)
      }
      toast.success("已发出停止请求，这一次不会再继续生成")
      onRefresh?.()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "停止失败，请稍后再试")
    } finally {
      setStoppingId(null)
    }
  }

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex w-full flex-col gap-0 p-0 sm:max-w-2xl">
        <SheetHeader className="border-b border-border/60 px-6 pt-6 pb-3 pr-12">
          <div className="flex items-center gap-3">
            <div className="bg-primary/10 text-primary flex size-9 shrink-0 items-center justify-center rounded-lg border border-primary/20 shadow-2xs">
              <Radio className="size-4" />
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <SheetTitle className="text-ui-title">任务中心</SheetTitle>
                {running > 0 && (
                  <Badge variant="info" size="sm" className="gap-1.5">
                    <span className="bg-current size-1.5 animate-pulse rounded-full" />
                    {running} 项进行中
                  </Badge>
                )}
              </div>
              <SheetDescription className="text-ui-label mt-0.5">
                实时展示大模型调用、生图、视频与配音任务状态，关闭窗口不影响后台执行。
              </SheetDescription>
            </div>
          </div>
        </SheetHeader>

        <div className="mx-6 mt-4 flex flex-wrap items-center justify-between gap-2.5 rounded-xl border border-border/60 bg-muted/20 px-3.5 py-2.5 shadow-2xs">
          <ToggleGroup
            type="single"
            value={scope}
            onValueChange={(value) => {
              if (value) setScope(value as Scope)
            }}
            variant="outline"
            size="sm"
            className="shadow-2xs"
          >
            <ToggleGroupItem value="project" disabled={!currentProject} className="text-ui-label">
              只看当前剧目
            </ToggleGroupItem>
            <ToggleGroupItem value="all" className="text-ui-label">全部剧目</ToggleGroupItem>
          </ToggleGroup>

          <div className="flex flex-wrap items-center gap-2.5">
            <span className="text-muted-foreground flex items-center gap-1 text-ui-label font-medium">
              <CheckCircle2 className="text-success size-3.5" />
              完成 <span className="tabular-nums font-mono">{counts.done}</span>
            </span>
            <span className="text-muted-foreground flex items-center gap-1 text-ui-label font-medium">
              <XCircle className="text-destructive size-3.5" />
              失败 <span className="tabular-nums font-mono">{counts.error}</span>
            </span>
            <span className="text-muted-foreground flex items-center gap-1 text-ui-label font-medium">
              <Clapperboard className="size-3.5" />
              已提交 <span className="tabular-nums font-mono">{counts.submitted}</span>
            </span>
            <Button
              variant="ghost"
              size="sm"
              className="gap-1 text-ui-label"
              disabled={clearing || finished === 0}
              onClick={handleClear}
            >
              <Trash2 className="size-3" />
              清空已结束
            </Button>
          </div>
        </div>

        <Tabs value={filter} onValueChange={(v) => setFilter(v as typeof filter)} className="flex min-h-0 flex-1 flex-col gap-3 px-6 pt-4">
          <TabsList className="grid h-10 w-full grid-cols-5 p-1">
            {KIND_FILTERS.map((item) => {
              const n =
                item.value === "all"
                  ? scoped.length
                  : scoped.filter((t) => t.kind === item.value).length
              return (
                <TabsTrigger key={item.value} value={item.value} className="text-ui-label">
                  <span>{item.label}</span>
                  {n > 0 && (
                    <Badge variant="muted" size="sm" className="ml-1 px-1 py-0 text-ui-micro font-mono">
                      {n}
                    </Badge>
                  )}
                </TabsTrigger>
              )
            })}
          </TabsList>

          <TabsContent value={filter} className="mt-1 min-h-0 flex-1">
            <ScrollArea className="h-full min-h-0 w-full">
              <div className="flex flex-col gap-2.5 pr-3 pb-4">
              {filtered.length === 0 ? (
                <Empty className="border-0 py-10">
                  <EmptyHeader>
                    <EmptyTitle className="text-ui-body">暂无任务记录</EmptyTitle>
                    <EmptyDescription className="text-ui-label">
                      {running > 0
                        ? "当前分类没有任务，切换其他标签查看"
                        : scope === "project" && currentProject
                          ? "这个剧目还没有任务；切到「全部剧目」可以看到其它剧目的记录"
                          : "执行大纲生成、生图、配音或视频渲染后，这里会实时显示进度"}
                    </EmptyDescription>
                  </EmptyHeader>
                </Empty>
              ) : (
                filtered.map((task) => (
                  <TaskRow
                    key={task.id}
                    task={task}
                    now={now}
                    stopping={stoppingId === task.id}
                    onStop={(target) => void handleStop(target)}
                    onView={onView}
                  />
                ))
              )}
              </div>
            </ScrollArea>
          </TabsContent>
        </Tabs>

        <div className="mt-auto flex items-center justify-between gap-2 border-t border-border/60 bg-muted/20 px-6 py-3.5">
          <span className="text-muted-foreground text-ui-label">
            最近任务保存在本地，服务重启后仍可查看
          </span>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
        </div>
      </SheetContent>
    </Sheet>
  )
}