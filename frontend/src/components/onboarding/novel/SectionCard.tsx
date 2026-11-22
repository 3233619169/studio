import * as React from "react"
import type { LucideIcon } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { cn } from "@/lib/utils"

export interface SectionCardProps {
  /** 可选的功能图标：以中性小图标出现在标题前，不做彩色底块 */
  icon?: LucideIcon
  title: string
  /** 英文 skill 标识（drama-planner / drama-writer …） */
  skill?: string
  /** 标题下的一行说明或统计口径 */
  description?: React.ReactNode
  /** 右侧动作区：一个区段只放一个主操作 */
  action?: React.ReactNode
  /** 标题行右侧的轻量动作（如导入入口）：只放图标按钮，不抢 CardAction 的主操作 */
  titleAction?: React.ReactNode
  /** 标题行里的状态徽标 */
  badge?: React.ReactNode
  /** 滚动定位锚点（侧栏点击时用） */
  id?: string
  /**
   * 标题行放不下时改成三段式：标题/说明占满一行，动作另起一行右对齐。
   * 左栏 40% 且动作区有 2 个按钮时，标题会被压到只剩几十像素，必须换行。
   */
  headerStacked?: boolean
  /** 当内容为全屏/全宽工作台大页面时隐藏外层冗余卡头 */
  hideHeader?: boolean
  className?: string
  bodyClassName?: string
  children: React.ReactNode
}

/**
 * 工作台区段卡：严格使用 shadcn 官方 Card 组合
 * （CardHeader / CardTitle / CardDescription / CardAction / CardContent）。
 *
 * 视觉上不加大色块、渐变或自绘分割线——这些交给官方组件的默认样式，
 * 以保证和官方 dashboard 模板同一套观感。
 */
export function SectionCard({
  icon: Icon,
  title,
  skill,
  description,
  action,
  titleAction,
  badge,
  id,
  headerStacked = false,
  hideHeader = false,
  className,
  bodyClassName,
  children,
}: SectionCardProps) {
  return (
    <Card id={id} className={cn("min-w-0 shrink-0 gap-4 py-0", hideHeader && "border-0 shadow-none p-0 gap-0", className)}>
      {!hideHeader ? (
        <CardHeader className={cn("px-6 pt-6", headerStacked && "flex flex-col gap-3")}>
          <CardTitle className="flex min-w-0 items-center gap-2">
            {Icon ? (
              <Icon className="size-4 shrink-0 text-muted-foreground" />
            ) : null}
            <span className="text-ui-body min-w-0 truncate font-semibold">{title}</span>
            {skill ? (
              <Badge variant="outline" size="sm" className="shrink-0 font-mono">
                {skill}
              </Badge>
            ) : null}
            {badge}
            {titleAction ? (
              <span className="ml-auto flex shrink-0 items-center gap-1">{titleAction}</span>
            ) : null}
          </CardTitle>

          {description ? (
            <CardDescription>
              <span className="text-ui-label">{description}</span>
            </CardDescription>
          ) : null}

          {action ? (
            <CardAction className={cn(headerStacked && "flex-nowrap self-stretch justify-end")}>
              {action}
            </CardAction>
          ) : null}
        </CardHeader>
      ) : null}

      <CardContent className={cn("flex min-w-0 flex-col gap-3 px-6 pb-6", hideHeader && "p-0 gap-0 h-full flex-1", bodyClassName)}>
        {children}
      </CardContent>
    </Card>
  )
}