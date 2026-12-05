import * as React from "react"
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clapperboard,
  Copy,
  Eye,
  Image as ImageIcon,
  MessageSquareText,
  Mic,
  Radio,
  RotateCw,
  Sparkles,
  Square,
  Trash2,
  Wrench,
  XCircle,
} from "lucide-react"
import { toast } from "@/components/ui/sonner"

import { api } from "@/api/actions"
import type { LlmTraceGate, LlmTraceSummary } from "@/api/actions"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible"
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
import { useLlmTraceDetailQuery, useTaskLlmTracesQuery } from "@/hooks/queries"
import { cn } from "@/lib/utils"
import { relativeTimeLabel } from "@/lib/relativeTime"
import {
  countClearableStudioTasks,
  getStudioTaskStatusPresentation,
} from "@/lib/studioTaskStatus"
import { taskBelongsToProject, taskCancelIdOf, taskStallInfoOf, taskStopRequestOf, taskViewTargetOf } from "@/lib/novelFlow/storyboard"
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
  /** 「查看」跳转到对应章。缺省时不渲染查看按钮（没有可去的地方）。 */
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
type StatusFilter = "all" | "running" | "error" | "done"
const STATUS_FILTERS: Array<{ value: StatusFilter; label: string }> = [
  { value: "all", label: "全部状态" },
  { value: "running", label: "进行中" },
  { value: "error", label: "失败" },
  { value: "done", label: "已完成" },
]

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
  /** 传入后整行可点击，进入任务详情子视图 */
  onSelect?: (task: StudioTask) => void
}> = ({ task, now, stopping, onStop, onView, onSelect }) => {
  const Icon = KIND_ICONS[task.kind] || Wrench
  const running = task.status === "running"
  // 排队中（submitted）的任务尚未被 Worker 领取，同样可以直接取消；
  // 生图 / 视频等非 llm 任务统一走台账 job id 取消，不再按 kind 挡住。
  const cancellable = task.status === "running" || task.status === "submitted"
  const badge = getStudioTaskStatusPresentation(task.status)
  const elapsed = running ? now - task.started_at : task.elapsed

  const batchIndex = Number(task.meta?.batch_index || 0)
  const batchTotal = Number(task.meta?.batch_total || 0)
  const isBatch = batchTotal > 1 && batchIndex > 0
  const batchLabel = isBatch ? `${batchIndex}/${batchTotal}` : ""

  // 90 秒无新输出：只提示、不自动停（停止是用户的决定）。
  // 活性含流内事件：模型在吐字时台账 updated_at 可能不动，事件在滚就绝不标黄。
  // 双键记账取较大值：流内 request_id（有 request_started 的流）与台账 job id
  // （心跳携带 job_id / 重附着后未收到 request_started 的流）任一在滚都算活。
  const stall = taskStallInfoOf(task, now, {
    lastStreamEventAt: Math.max(
      getStreamActivity(streamRequestIdOf(task.meta)),
      getStreamActivity(task.id),
    ),
  })
  // 统一任务总线优先：资产提取/提示词补全等任务没有独立 llm request_id，
  // 但都能按台账 job id 调 /api/tasks/{job_id}/cancel。
  const cancelId = taskCancelIdOf(task)
  const stopRequest = taskStopRequestOf(task)
  const canStop = Boolean(cancelId || stopRequest)
  const viewTarget = taskViewTargetOf(task)
  const canView = Boolean(viewTarget && onView)

  let percent: number | null = null
  if (task.status === "done") {
    percent = 100
  } else if (running && isBatch) {
    percent = Math.min(99, Math.max(0, ((batchIndex - 1) / batchTotal) * 100))
  } else if (running && task.progress != null) {
    // 服务端契约 progress 已是 0..100，这里只钳位；再乘 100 会把 45% 变成 4500%。
    percent = Math.min(100, Math.max(0, task.progress))
  }

  const subtitle = [task.detail, task.meta?.project, batchLabel ? `批量 ${batchLabel}` : ""]
    .filter(Boolean)
    .join(" · ")

  return (
    <div
      role={onSelect ? "button" : undefined}
      tabIndex={onSelect ? 0 : undefined}
      onClick={onSelect ? () => onSelect(task) : undefined}
      onKeyDown={
        onSelect
          ? (event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault()
                onSelect(task)
              }
            }
          : undefined
      }
      className={cn(
        "rounded-xl border border-border/70 bg-card/70 p-3.5 shadow-2xs transition-all hover:shadow-xs",
        onSelect &&
          "cursor-pointer hover:border-border focus-visible:ring-ring/50 focus-visible:ring-[3px] focus-visible:outline-none",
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

          {(cancellable || canView) && (
            <div className="mt-2.5 flex min-w-0 items-center gap-2">
              {cancellable && canStop ? (
                <Button
                  size="xs"
                  variant="outline"
                  disabled={stopping}
                  onClick={(event) => {
                    event.stopPropagation()
                    onStop(task)
                  }}
                  className="gap-1 shadow-2xs"
                >
                  <Square className="size-3" />
                  {stopping ? "正在停…" : "停止"}
                </Button>
              ) : null}
              {cancellable && !canStop && task.kind !== "llm" ? (
                <span className="text-muted-foreground text-ui-label truncate">
                  {`${task.kind_label || "这类"}任务请到对应页面停止`}
                </span>
              ) : null}
              {canView ? (
                <Button
                  size="xs"
                  variant="outline"
                  onClick={(event) => {
                    event.stopPropagation()
                    onView?.(task)
                  }}
                  className="gap-1 shadow-2xs"
                >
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

/* ===================== 模型调用留痕（llm-trace，C-TRACE-UI@1） ===================== */

const EMPTY_TRACES: readonly LlmTraceSummary[] = []

/** raw_output 超过该字数默认折叠展示，一键可展开全文 */
const RAW_COLLAPSE_CHARS = 2000

type TraceBadgeVariant = NonNullable<React.ComponentProps<typeof Badge>["variant"]>

/** status 六态徽章：ok=绿 / running=蓝（进行中）/ cache_hit=灰 / error=红 / refusal=黄 / cancelled=灰 */
const TRACE_STATUS_META: Record<
  string,
  { label: string; variant: TraceBadgeVariant; className?: string }
> = {
  ok: { label: "成功", variant: "success" },
  running: {
    label: "进行中",
    variant: "outline",
    // 后端派生态：begin 占位未收口 = 调用正在流式进行，蓝色与任务行 running 视觉对齐
    className: "border-info/30 bg-info/10 text-info-strong",
  },
  cache_hit: { label: "缓存", variant: "muted" },
  error: { label: "失败", variant: "destructive" },
  refusal: {
    label: "拒答",
    variant: "outline",
    // 设计系统已删除 warning 档（Badge 无 warning variant，index.css 也无 --warning 色阶），
    // 原来的 border-warning/30 是死类名、实际不生效；拒答按「注意但非错误」并入 destructive。
    className: "border-destructive/30 text-destructive-strong",
  },
  cancelled: { label: "已取消", variant: "muted" },
}

function TraceStatusBadge({ status }: { status: string }) {
  const meta = TRACE_STATUS_META[status]
  return (
    <Badge
      variant={meta?.variant ?? "outline"}
      size="sm"
      className={cn("shrink-0", meta?.className)}
    >
      {meta?.label ?? (status || "未知")}
    </Badge>
  )
}

/** 门禁三态：true=✓ / false=✗ / null 不显示 */
function TraceGateMark({ gateOk }: { gateOk: boolean | null }) {
  if (gateOk == null) return null
  const ok = Boolean(gateOk)
  return (
    <span
      className={cn("shrink-0", ok ? "text-success-strong" : "text-destructive")}
      title={ok ? "门禁通过" : "门禁未通过"}
    >
      {ok ? <CheckCircle2 className="size-3.5" /> : <XCircle className="size-3.5" />}
    </span>
  )
}

/** trace started_at 是 Unix 秒；relativeTimeLabel 吃 ISO 字符串，这里桥接 */
function formatTraceTime(startedAt: number): string {
  if (!Number.isFinite(startedAt) || startedAt <= 0) return ""
  const iso = new Date(startedAt * 1000).toISOString()
  return relativeTimeLabel(iso) || formatClock(startedAt)
}

/** duration_ms 可读化：≥1000 显示秒，其余显示毫秒 */
function formatTraceDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return ""
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`
  return `${Math.round(ms)}ms`
}

/** messages 字段是后端 Any（契约）：正常为 [{role, content}]，畸形时整体退化为一条 raw JSON */
function traceMessagesOf(messages: unknown): Array<{ role: string; content: string }> {
  if (messages == null) return []
  if (!Array.isArray(messages)) {
    return [{ role: "raw", content: JSON.stringify(messages, null, 2) }]
  }
  return (messages as unknown[]).map((item) => {
    const entry = (item ?? {}) as Record<string, unknown>
    const role = typeof entry.role === "string" ? entry.role : "unknown"
    const content =
      typeof entry.content === "string"
        ? entry.content
        : entry.content == null
          ? ""
          : JSON.stringify(entry.content, null, 2)
    return { role, content }
  })
}

function traceGateOf(gate: unknown): LlmTraceGate | null {
  if (gate == null || typeof gate !== "object" || Array.isArray(gate)) return null
  const entry = gate as Record<string, unknown>
  return {
    name: typeof entry.name === "string" ? entry.name : "",
    ok: Boolean(entry.ok),
    errors: Array.isArray(entry.errors) ? entry.errors.map((item) => String(item)) : [],
  }
}

/**
 * 单条留痕展开详情面板：错误摘要 / 门禁结果（name + errors 逐条）/
 * messages 提示词（默认折叠可展开 + 一键复制）/ raw_output（超长折叠+展开 + 一键复制）/
 * 次要信息行。全文在面板打开时按需拉取。
 */
const TraceDetailPanel: React.FC<{
  traceId: string
  onCopyTraceField: (label: string, text: string) => void
}> = ({ traceId, onCopyTraceField }) => {
  const detailQuery = useLlmTraceDetailQuery(traceId)
  const [messagesOpen, setMessagesOpen] = React.useState(false)
  const [rawExpanded, setRawExpanded] = React.useState(false)
  const traceDetail = detailQuery.data?.trace ?? null

  if (detailQuery.isPending) {
    return (
      <div className="text-muted-foreground border-border/60 border-t px-3 py-3 text-ui-label">
        正在加载调用详情…
      </div>
    )
  }
  if (detailQuery.isError || !traceDetail) {
    return (
      <div className="text-destructive border-border/60 border-t px-3 py-3 text-ui-label">
        调用详情读取失败，请稍后重试
      </div>
    )
  }

  const gate = traceGateOf(traceDetail.gate)
  const messages = traceMessagesOf(traceDetail.messages)
  const messagesText = messages.map((message) => `[${message.role}]\n${message.content}`).join("\n\n")
  const rawLong = traceDetail.raw_output.length > RAW_COLLAPSE_CHARS
  const metaRows = [
    { label: "base_url", value: traceDetail.base_url },
    {
      label: "temperature",
      value: traceDetail.temperature == null ? "" : String(traceDetail.temperature),
    },
    { label: "schema_name", value: traceDetail.schema_name },
    {
      label: "tokens",
      value:
        (traceDetail.total_tokens || 0) > 0
          ? `${traceDetail.total_tokens?.toLocaleString()} (提示: ${traceDetail.prompt_tokens || 0} / 输出: ${traceDetail.completion_tokens || 0})`
          : "",
    },
    { label: "attempts", value: traceDetail.attempts > 0 ? String(traceDetail.attempts) : "" },
    { label: "finish_reason", value: traceDetail.finish_reason },
    { label: "run_id", value: traceDetail.run_id },
  ].filter((row) => row.value)

  return (
    <div className="border-border/60 bg-muted/20 space-y-3 border-t px-3 py-3">
      {traceDetail.error && (
        <div className="text-destructive text-ui-body leading-relaxed break-words">
          {traceDetail.error}
        </div>
      )}

      {gate && (
        <div className="border-border/60 bg-card/60 rounded-lg border p-2.5">
          <div className="flex items-center gap-2">
            <span className="text-ui-label font-semibold">门禁 {gate.name || "未命名"}</span>
            <TraceGateMark gateOk={gate.ok} />
          </div>
          {gate.errors.length > 0 ? (
            <div className="mt-1.5 space-y-1">
              {gate.errors.map((err, index) => (
                <div
                  key={index}
                  className="text-destructive text-ui-body leading-relaxed break-words"
                >
                  {err}
                </div>
              ))}
            </div>
          ) : (
            <div className="text-muted-foreground mt-1 text-ui-label">
              {gate.ok ? "校验通过，无错误项" : "门禁未返回具体错误"}
            </div>
          )}
        </div>
      )}

      {messages.length > 0 && (
        <div className="border-border/60 bg-card/60 rounded-lg border p-2.5">
          <div className="flex items-center justify-between gap-2">
            <button
              type="button"
              onClick={() => setMessagesOpen((value) => !value)}
              className="hover:bg-accent flex min-w-0 items-center gap-1 rounded-md px-1 py-0.5 text-ui-label font-semibold"
              aria-expanded={messagesOpen}
            >
              <ChevronDown
                className={cn("size-3.5 shrink-0 transition-transform", !messagesOpen && "-rotate-90")}
              />
              提示词（{messages.length} 条）
            </button>
            <Button
              size="xs"
              variant="ghost"
              className="gap-1 text-ui-label"
              onClick={() => onCopyTraceField("提示词", messagesText)}
            >
              <Copy className="size-3" />
              复制
            </Button>
          </div>
          {messagesOpen && (
            <div className="mt-2 space-y-2">
              {messages.map((message, index) => (
                <div key={index} className="space-y-1">
                  <Badge variant="outline" size="sm">{message.role}</Badge>
                  <pre className="bg-muted/50 max-h-64 overflow-auto rounded-md p-2.5 font-mono text-ui-body leading-relaxed break-all whitespace-pre-wrap">
                    {message.content}
                  </pre>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      <div className="border-border/60 bg-card/60 rounded-lg border p-2.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-ui-label font-semibold">原始返回</span>
          <Button
            size="xs"
            variant="ghost"
            className="gap-1 text-ui-label"
            onClick={() => onCopyTraceField("原始返回", traceDetail.raw_output)}
          >
            <Copy className="size-3" />
            复制
          </Button>
        </div>
        <pre
          className={cn(
            "bg-muted/50 mt-2 overflow-auto rounded-md p-2.5 font-mono text-ui-body leading-relaxed break-all whitespace-pre-wrap",
            rawLong && !rawExpanded && "max-h-64",
          )}
        >
          {traceDetail.raw_output || "（模型原始返回为空）"}
        </pre>
        {rawLong && (
          <button
            type="button"
            onClick={() => setRawExpanded((value) => !value)}
            className="text-primary mt-1.5 text-ui-label hover:underline"
          >
            {rawExpanded ? "收起" : `展开全部（${traceDetail.raw_output.length} 字）`}
          </button>
        )}
      </div>

      {metaRows.length > 0 && (
        <div className="grid grid-cols-1 gap-x-6 gap-y-1 sm:grid-cols-2">
          {metaRows.map((row) => (
            <div key={row.label} className="flex min-w-0 items-baseline gap-1.5 text-ui-label">
              <span className="text-muted-foreground shrink-0 font-mono">{row.label}</span>
              <span className="min-w-0 truncate font-mono" title={row.value}>
                {row.value}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

/** 留痕列表行：时间 / stage / model / status 徽章 / 耗时 / 门禁 ✓✗，点击展开详情面板 */
const TraceRow: React.FC<{
  item: LlmTraceSummary
  open: boolean
  onTraceToggle: (traceId: string) => void
  onCopyTraceField: (label: string, text: string) => void
}> = ({ item, open, onTraceToggle, onCopyTraceField }) => {
  return (
    <div className="border-border/60 bg-card/60 overflow-hidden rounded-lg border">
      <button
        type="button"
        onClick={() => onTraceToggle(item.trace_id)}
        className="hover:bg-muted/40 flex w-full items-center gap-2 px-3 py-2 text-left"
        aria-expanded={open}
      >
        <ChevronRight
          className={cn("text-muted-foreground size-3.5 shrink-0 transition-transform", open && "rotate-90")}
        />
        <span className="text-muted-foreground shrink-0 font-mono text-ui-label tabular-nums">
          {formatTraceTime(item.started_at) || "—"}
        </span>
        <span className="min-w-0 flex-1 truncate text-ui-body font-medium">
          {item.stage || "未知阶段"}
        </span>
        {item.model && (
          <Badge variant="outline" size="sm" className="max-w-[180px] shrink-0 truncate font-mono">
            {item.model}
          </Badge>
        )}
        <TraceStatusBadge status={item.status} />
        {(item.total_tokens || 0) > 0 && (
          <span className="text-muted-foreground shrink-0 font-mono text-ui-label tabular-nums">
            {item.total_tokens?.toLocaleString()} tok
          </span>
        )}
        <span className="text-muted-foreground shrink-0 font-mono text-ui-label tabular-nums">
          {item.status === "running" ? "…" : formatTraceDuration(item.duration_ms) || "—"}
        </span>
        <TraceGateMark gateOk={item.gate_ok} />
      </button>
      {open && <TraceDetailPanel traceId={item.trace_id} onCopyTraceField={onCopyTraceField} />}
    </div>
  )
}

/**
 * 任务详情「模型调用」折叠区块：留痕列表（started_at 降序，后端保证）+
 * 行点击逐条展开。任务运行中或含未决 trace 时自动轮询刷新。
 */
const TaskLlmTraceSection: React.FC<{ task: StudioTask }> = ({ task }) => {
  const [openTraceId, setOpenTraceId] = React.useState<string | null>(null)
  const isRunning = task.status === "running"
  const llmTracesQuery = useTaskLlmTracesQuery(task.id, isRunning)
  const llmTraces = llmTracesQuery.data?.items ?? EMPTY_TRACES
  const total = llmTracesQuery.data?.total ?? 0

  const onTraceToggle = React.useCallback((traceId: string) => {
    setOpenTraceId((current) => (current === traceId ? null : traceId))
  }, [])

  const onCopyTraceField = React.useCallback((label: string, text: string) => {
    if (!text) return
    navigator.clipboard
      .writeText(text)
      .then(() => toast.success(`已复制${label}`))
      .catch(() => toast.error("复制失败，请手动选择文本复制"))
  }, [])

  return (
    <section className="border-border/60 bg-card/40 rounded-xl border">
      <Collapsible defaultOpen>
        <div className="hover:bg-muted/30 flex w-full items-center gap-2 rounded-xl px-3.5 py-2.5 text-left">
          <CollapsibleTrigger className="flex min-w-0 flex-1 items-center gap-2 text-left">
            <MessageSquareText className="text-muted-foreground size-4 shrink-0" />
            <span className="text-ui-body font-semibold">模型调用</span>
            {total > 0 && (
              <Badge variant="muted" size="sm" className="px-1 py-0 text-ui-micro font-mono">
                {total}
              </Badge>
            )}
            <ChevronDown className="text-muted-foreground ml-auto size-4" />
          </CollapsibleTrigger>
          <Button
            type="button"
            variant="ghost"
            size="icon-xs"
            className="text-muted-foreground hover:text-foreground size-6 shrink-0"
            onClick={(e) => {
              e.stopPropagation()
              llmTracesQuery.refetch()
            }}
            title="刷新模型调用记录"
            disabled={llmTracesQuery.isFetching}
          >
            <RotateCw className={cn("size-3.5", llmTracesQuery.isFetching && "animate-spin")} />
          </Button>
        </div>
        <CollapsibleContent>
          <div className="px-3.5 pb-3.5">
            {llmTracesQuery.isError ? (
              <div className="border-destructive/40 bg-destructive/[0.06] text-destructive rounded-lg border px-3 py-2.5 text-ui-body">
                模型调用记录读取失败，请稍后重试
              </div>
            ) : llmTracesQuery.isPending ? (
              <div className="text-muted-foreground px-1 py-2.5 text-ui-label">
                正在加载模型调用记录…
              </div>
            ) : total === 0 || llmTraces.length === 0 ? (
              <div className="border-border/60 rounded-lg border border-dashed px-3.5 py-4 text-center">
                {isRunning ? (
                  <div className="flex items-center justify-center gap-2 text-ui-label text-muted-foreground">
                    <span className="size-2 rounded-full bg-info animate-pulse" />
                    <span>模型调用排队或正在推理中，稍后将自动刷新…</span>
                  </div>
                ) : task.meta?.degraded || task.note?.includes("规则") || task.note?.includes("兜底") ? (
                  <div className="space-y-1.5 text-left">
                    <div className="flex items-center gap-1.5 text-destructive-strong text-ui-body font-medium">
                      <AlertCircle className="size-4 shrink-0" />
                      <span>未发起远端大模型调用（已降级为确定性规则/本地兜底完成）</span>
                    </div>
                    <div className="text-muted-foreground text-ui-label pl-5">
                      原因：{(task.meta?.degraded_reason as string | undefined) || task.note || "未配置 API Key 或模型网关异常"}
                    </div>
                  </div>
                ) : task.kind !== "llm" ? (
                  <div className="text-muted-foreground text-ui-label">
                    当前任务类型为【{task.kind_label || task.kind}】，由专用管线执行，不产生大模型文本调用
                  </div>
                ) : (
                  <div className="space-y-1">
                    <div className="text-muted-foreground text-ui-label">
                      本任务暂无大模型调用记录
                    </div>
                    <div className="text-muted-foreground text-ui-micro">
                      若预期发起调用，请在「工作室设置」中检查 API Key 与模型配置
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <div className="space-y-2">
                {llmTraces.map((item) => (
                  <TraceRow
                    key={item.trace_id}
                    item={item}
                    open={openTraceId === item.trace_id}
                    onTraceToggle={onTraceToggle}
                    onCopyTraceField={onCopyTraceField}
                  />
                ))}
              </div>
            )}
          </div>
        </CollapsibleContent>
      </Collapsible>
    </section>
  )
}

/** 任务详情子视图：返回列表 + 任务概要 + 「模型调用」留痕区块 */
const TaskDetailView: React.FC<{
  task: StudioTask
  onBack: () => void
}> = ({ task, onBack }) => {
  const Icon = KIND_ICONS[task.kind] || Wrench
  const badge = getStudioTaskStatusPresentation(task.status)
  const subtitle = [task.detail, task.meta?.project].filter(Boolean).join(" · ")

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="border-border/60 border-b px-6 pt-3 pb-3.5">
        <div className="flex min-w-0 items-center gap-2">
          <Button
            variant="ghost"
            size="icon-sm"
            className="shrink-0"
            onClick={onBack}
            aria-label="返回任务列表"
          >
            <ArrowLeft className="size-4" />
          </Button>
          <span className="border-border/40 bg-muted text-muted-foreground flex size-7 shrink-0 items-center justify-center rounded-lg border">
            <Icon className="size-4" />
          </span>
          <span className="min-w-0 flex-1 truncate text-ui-body font-semibold">{task.title}</span>
          <Badge variant={badge.variant} size="sm" className="shrink-0">
            {badge.label}
          </Badge>
        </div>
        {subtitle && (
          <div
            className="text-muted-foreground mt-1.5 truncate pl-11 text-ui-body leading-relaxed"
            title={subtitle}
          >
            {subtitle}
          </div>
        )}
        {task.error && (
          <div className="text-destructive mt-1.5 line-clamp-3 pl-11 text-ui-body leading-relaxed">
            {task.error}
          </div>
        )}
      </div>
      <div className="min-h-0 flex-1 px-6">
        <ScrollArea className="h-full min-h-0">
          <div className="py-4 pr-3">
            <TaskLlmTraceSection key={task.id} task={task} />
          </div>
        </ScrollArea>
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
  const [statusFilter, setStatusFilter] = React.useState<StatusFilter>("all")
  // 默认只看当前剧目；没有当前剧目时只能看全部
  const [scope, setScope] = React.useState<Scope>(currentProject ? "project" : "all")
  const [now, setNow] = React.useState(() => Date.now() / 1000)
  const [clearing, setClearing] = React.useState(false)
  const [stoppingId, setStoppingId] = React.useState<string | null>(null)
  // 任务详情子视图：点击任务行进入，返回按钮回到列表
  const [detailTaskId, setDetailTaskId] = React.useState<string | null>(null)

  React.useEffect(() => {
    if (!open) return
    const timer = setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => clearInterval(timer)
  }, [open])

  // 详情视图是会话内导航：弹窗关闭后回到任务列表
  React.useEffect(() => {
    if (!open) setDetailTaskId(null)
  }, [open])

  const tasks = data?.tasks ?? EMPTY_TASKS
  const detailTask = detailTaskId
    ? tasks.find((task) => task.id === detailTaskId) ?? null
    : null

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
    () => scoped.filter((task) =>
      (filter === "all" || task.kind === filter) &&
      (statusFilter === "all" || task.status === statusFilter),
    ),
    [scoped, filter, statusFilter],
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
    const cancelId = taskCancelIdOf(task)
    const request = taskStopRequestOf(task)
    if ((!cancelId && !request) || stoppingId) return
    // 后端按项目校验 request_id：跨剧目停止注定被拒，先让用户切到那个剧目
    if (currentProject && !taskBelongsToProject(task, currentProject)) {
      toast.info("这个任务属于另一个剧目，先切换到该剧目再停止")
      return
    }
    setStoppingId(task.id)
    try {
      if (onStop) {
        await onStop(task)
      } else if (cancelId) {
        await api.cancelTask(cancelId)
      } else {
        // 兜底：旧 llm/cancel 入口（工作台内直接发起、没有任务台账的请求）
        await api.cancelLLMRequest(request!.requestId, request!.project)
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
      <SheetContent side="right" className="flex w-full flex-col gap-0 p-0 sm:max-w-2xl surface-inset">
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

        {data?.worker_online === false ? (
          <div className="border-destructive/40 bg-destructive/[0.06] text-destructive mx-6 mt-3 rounded-xl border px-3.5 py-2.5 text-ui-body leading-relaxed">
            后台执行进程（Worker）未启动或已离线：新任务会入队失败，已排队任务不会被执行。
            请在服务器上运行 scripts/start_worker.ps1 后重试。
          </div>
        ) : null}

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

        {detailTask ? (
          <TaskDetailView task={detailTask} onBack={() => setDetailTaskId(null)} />
        ) : (
        <>
        <div className="mx-6 mt-3 flex flex-wrap items-center gap-1.5" role="group" aria-label="任务状态筛选">
          {STATUS_FILTERS.map((item) => (
            <button
              key={item.value}
              type="button"
              aria-pressed={statusFilter === item.value}
              onClick={() => setStatusFilter(item.value)}
              className={cn(
                "cursor-pointer rounded-md border px-2.5 py-1 text-ui-label transition-colors",
                statusFilter === item.value ? "border-primary/40 bg-primary/10 text-primary" : "border-border text-muted-foreground hover:bg-accent",
              )}
            >
              {item.label}
            </button>
          ))}
        </div>
        <Tabs value={filter} onValueChange={(v) => setFilter(v as typeof filter)} className="flex min-h-0 flex-1 flex-col gap-3 px-6 pt-4">
          <TabsList className="grid h-10 w-full grid-cols-5 p-1">
            {KIND_FILTERS.map((item) => {
              const n =
                item.value === "all"
                  ? scoped.length
                  : scoped.filter((t) => t.kind === item.value).length
              return (
                <TabsTrigger key={item.value} value={item.value} className="text-ui-label dark:data-[state=active]:bg-secondary">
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
                    onSelect={(target) => setDetailTaskId(target.id)}
                  />
                ))
              )}
              </div>
            </ScrollArea>
          </TabsContent>
        </Tabs>
        </>
        )}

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