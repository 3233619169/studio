"use client"

import * as React from "react"
import { CircleAlertIcon, CircleCheckIcon, LoaderCircleIcon } from "lucide-react"
import {
  Trace,
  TraceCollapsible,
  TraceCollapsibleContent,
  TraceCollapsibleTrigger,
  TraceDescription,
  TraceIcon,
  TraceLine,
  TraceTitle,
} from "@/components/ui/trace"
import { cn } from "@/lib/utils"

/**
 * 官方 Chain of Thought pattern（ui.shadcn.com/docs/ai-elements/radix/chain-of-thought.md）：
 * TraceCollapsible 摘要行 + 展开后的步骤 TraceLines。
 *
 * 开合走官方 `open ?? running`：跟随运行态（运行中展开、结束即收起），
 * 用户一旦点过开合就归用户（?? 短路），不做任何隐式定时器副作用。
 * 摘要行容器沿用本项目的卡片语言（细边框 + muted 底），line 本身是官方 TraceLine。
 */

export type ChainOfThoughtStatus = "running" | "error"

/** 官方口径：running → 旋转 loader，error → 警示圈，完成态不带 status → 对勾 */
export function StatusIcon({ status }: { status?: ChainOfThoughtStatus }) {
  if (status === "running") {
    return <LoaderCircleIcon className="animate-spin" />
  }
  if (status === "error") {
    return <CircleAlertIcon />
  }
  return <CircleCheckIcon />
}

export type ChainOfThoughtProps = {
  className?: string
  /** 本轮是否仍在运行：驱动 `open ?? running` 的跟随行为 */
  running: boolean
  /** 摘要行标题（running 用进行时，完成用完成时，由调用方保证时态） */
  title: React.ReactNode
  /** 摘要行状态覆盖；缺省随 running 推导 */
  status?: ChainOfThoughtStatus
  /** 摘要行右侧的实时补充：当前正在做什么（单行截断） */
  description?: React.ReactNode
  /** 完成后展示的耗时（秒）；官方口径由服务端测量下发 */
  duration?: number
  /** 摘要行右侧操作区（复制等），与触发器并列，避免 button 套 button */
  action?: React.ReactNode
  /** 展开内容：步骤 TraceLines + 思考正文 */
  children?: React.ReactNode
}

export function ChainOfThought({
  className,
  running,
  title,
  status,
  description,
  duration,
  action,
  children,
}: ChainOfThoughtProps) {
  // undefined = 用户还没碰过开合
  const [open, setOpen] = React.useState<boolean>()
  const lineStatus = status ?? (running ? "running" : undefined)

  const line = (
    <TraceLine status={lineStatus}>
      <TraceIcon>
        <StatusIcon status={lineStatus} />
      </TraceIcon>
      <TraceTitle>{title}</TraceTitle>
      {description ? (
        <span className="min-w-0 truncate">{description}</span>
      ) : null}
      {typeof duration === "number" ? (
        <TraceDescription>{duration}s</TraceDescription>
      ) : null}
    </TraceLine>
  )

  const summaryRow = (
    <div className="flex items-center justify-between gap-2 rounded-md border border-border/60 bg-muted/20 px-2.5 py-1.5">
      {children ? (
        <TraceCollapsibleTrigger className="min-w-0 flex-1">
          {line}
        </TraceCollapsibleTrigger>
      ) : (
        // 官方口径：没有可展开内容时返回裸行，不给徒劳的触发器
        <div className="min-w-0 flex-1">{line}</div>
      )}
      {action ? <div className="shrink-0">{action}</div> : null}
    </div>
  )

  if (!children) {
    return <div className={cn("w-full", className)}>{summaryRow}</div>
  }

  return (
    <div className={cn("w-full", className)}>
      <TraceCollapsible open={open ?? running} onOpenChange={setOpen}>
        {summaryRow}
        <TraceCollapsibleContent
          forceMount
          className="mt-1.5 ml-0 pl-0 rounded-md border border-border/60 bg-muted/20 px-3 py-2"
        >
          <Trace className="gap-1">{children}</Trace>
        </TraceCollapsibleContent>
      </TraceCollapsible>
    </div>
  )
}

export type ChainOfThoughtStepProps = {
  className?: string
  status?: ChainOfThoughtStatus
  title: React.ReactNode
  description?: React.ReactNode
}

/** 一个真实动作一行：running 用进行时标题，完成用完成时标题（由调用方保证） */
export function ChainOfThoughtStep({
  className,
  status,
  title,
  description,
}: ChainOfThoughtStepProps) {
  return (
    <TraceLine status={status} className={cn("min-w-0", className)}>
      <TraceIcon>
        <StatusIcon status={status} />
      </TraceIcon>
      <TraceTitle className="whitespace-normal">{title}</TraceTitle>
      {description ? <TraceDescription>{description}</TraceDescription> : null}
    </TraceLine>
  )
}

ChainOfThought.displayName = "ChainOfThought"
ChainOfThoughtStep.displayName = "ChainOfThoughtStep"
StatusIcon.displayName = "StatusIcon"
