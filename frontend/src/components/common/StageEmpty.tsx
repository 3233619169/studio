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
    <Empty
      className={cn(
        "flex min-h-0 flex-1 flex-col items-center justify-center p-8 text-center",
        className,
      )}
    >
      {Icon ? (
        <EmptyMedia
          variant="icon"
          className="mb-4 flex size-14 items-center justify-center rounded-2xl border border-border-strong bg-card text-foreground shadow-sm"
        >
          <Icon aria-hidden="true" className="size-6" />
        </EmptyMedia>
      ) : null}

      <EmptyHeader>
        <EmptyTitle className="text-ui-display font-semibold tracking-tight text-foreground">
          {title}
        </EmptyTitle>
        <EmptyDescription className="mt-2 max-w-md text-ui-body leading-relaxed text-muted-foreground">
          {description}
        </EmptyDescription>
      </EmptyHeader>

      <EmptyContent>
        <Button
          onClick={action.onClick}
          disabled={action.disabled}
          className="h-10 rounded-lg bg-cta px-5 text-ui-body font-semibold text-cta-foreground hover:bg-cta-hover shadow-sm"
        >
          {action.label}
        </Button>
        {action.disabled && action.disabledReason ? (
          <p className="text-ui-label text-muted-foreground">{action.disabledReason}</p>
        ) : null}
        {secondary ? (
          <Button
            variant="outline"
            size="sm"
            onClick={secondary.onClick}
            className="h-9 border-border-strong bg-secondary text-foreground"
          >
            {secondary.label}
          </Button>
        ) : null}
      </EmptyContent>
    </Empty>
  )
}