import type { StudioTaskStatus } from "@/types"

/** 任务徽标的配色档：Badge 组件变体的子集（不含 default / outline / warning：warning 已从设计系统删除） */
export type StudioTaskBadgeVariant =
  | "success"
  | "destructive"
  | "secondary"
  | "muted"
  | "info"

/** 状态 → 徽标配色 + 一句人话。未知状态走 getStudioTaskStatusPresentation 的兜底。 */
const STATUS_PRESENTATION: Record<
  StudioTaskStatus,
  { variant: StudioTaskBadgeVariant; label: string }
> = {
  running: { variant: "info", label: "进行中" },
  done: { variant: "success", label: "完成" },
  error: { variant: "destructive", label: "失败" },
  submitted: { variant: "secondary", label: "已提交" },
  needs_query: { variant: "info", label: "待查询" },
  cancel_requested: { variant: "info", label: "正在取消" },
  cancelled: { variant: "muted", label: "已取消" },
}

/** 终态集合：进入终态的任务才允许被「清空已结束」清掉 */
const TERMINAL_STATUSES = new Set<StudioTaskStatus>(["done", "error", "cancelled"])

export function getStudioTaskStatusPresentation(status: string): {
  variant: StudioTaskBadgeVariant
  label: string
} {
  return STATUS_PRESENTATION[status as StudioTaskStatus] || { variant: "muted", label: "未知状态" }
}

export function isStudioTaskStatusClearable(status: string): boolean {
  return TERMINAL_STATUSES.has(status as StudioTaskStatus)
}

export function countClearableStudioTasks(counts: Partial<Record<string, number>> = {}): number {
  let total = 0
  for (const status of TERMINAL_STATUSES) {
    total += Number(counts[status] || 0)
  }
  return total
}
