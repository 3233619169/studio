import type { LucideIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty"
import { cn } from "@/lib/utils"

interface StageEmptyAction {
  label: string
  onClick: () => void
  disabled?: boolean
  /** 禁用时必须说明“缺什么/先做什么”，与 5.3 的 disabledReason 约定一致 */
  disabledReason?: string
}

interface StageEmptySecondary {
  label: string
  onClick: () => void
}

interface StageEmptyProps {
  icon?: LucideIcon
  title: string
  description: string
  action: StageEmptyAction
  secondary?: StageEmptySecondary
  className?: string
}

/**
 * 空状态唯一出口：保证一屏只有一个 primary 动作，次级动作只能是 ghost。
 * 标题说缺什么，正文说为什么缺，按钮说补什么（5.5）。
 */
export function StageEmpty({
  icon: Icon,
  title,
  description,
  action,
  secondary,
  className,
}: StageEmptyProps) {
  return (
    <Empty className={cn("min-h-0 flex-1", className)}>
      {Icon ? (
        <EmptyMedia variant="icon">
          <Icon aria-hidden="true" />
        </EmptyMedia>
      ) : null}

      <EmptyHeader>
        <EmptyTitle className="text-ui-body font-semibold">{title}</EmptyTitle>
        <EmptyDescription className="max-w-md text-ui-body leading-relaxed">
          {description}
        </EmptyDescription>
      </EmptyHeader>

      <EmptyContent>
        <Button onClick={action.onClick} disabled={action.disabled}>
          {action.label}
        </Button>
        {action.disabled && action.disabledReason ? (
          <p className="text-ui-label text-muted-foreground">{action.disabledReason}</p>
        ) : null}
        {secondary ? (
          <Button variant="ghost" size="sm" onClick={secondary.onClick}>
            {secondary.label}
          </Button>
        ) : null}
      </EmptyContent>
    </Empty>
  )
}