import * as React from "react"

import { cn } from "@/lib/utils"

export interface PromptCatalogItemProps {
  title: string
  subtitle: string
  active: boolean
  isOverride?: boolean
  /** 仅当前选中项可能有未保存草稿：琥珀点优先于覆写蓝点 */
  isDirty?: boolean
  onSelect: () => void
}

/**
 * 目录降噪条目：副行只留 id，右侧圆点只表达异常/变更信号
 * （未保存=琥珀、剧目覆写=蓝、出厂默认=无点），不再给每行挂图标和「出厂默认」汉字。
 */
export const PromptCatalogItem: React.FC<PromptCatalogItemProps> = ({
  title,
  subtitle,
  active,
  isOverride = false,
  isDirty = false,
  onSelect,
}) => (
  <button
    type="button"
    onClick={onSelect}
    aria-current={active ? "true" : undefined}
    title={title}
    className={cn(
      "group relative flex w-full cursor-pointer flex-col justify-center gap-0.5 rounded-lg px-2.5 py-2 text-left transition-colors",
      "min-h-[44px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50",
      active
        ? "bg-card-elevated text-foreground ring-border-strong ring-1 ring-inset before:absolute before:top-2.5 before:bottom-2.5 before:left-0 before:w-0.5 before:rounded-full before:bg-primary"
        : "text-foreground hover:bg-accent",
    )}
  >
    <span className="flex min-w-0 items-center justify-between gap-2">
      <span className="text-ui-label min-w-0 flex-1 truncate font-medium">{title}</span>
      {isDirty ? (
        <span
          className="bg-warning size-1.5 shrink-0 rounded-full"
          title="未保存修改"
        />
      ) : isOverride ? (
        <span className="bg-info size-1.5 shrink-0 rounded-full" title="剧目级已覆写" />
      ) : null}
    </span>
    <span className="text-ui-micro text-muted-foreground truncate font-mono tabular-nums">
      {subtitle}
    </span>
  </button>
)
