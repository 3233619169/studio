import * as React from "react"
import { ChevronDown } from "lucide-react"

import { cn } from "@/lib/utils"

/** 实体输入井统一走原生 input + 显式 bg-secondary，绕开 ui/input 的 dark:bg-input/30 覆盖 */
export const SANDBOX_INPUT_CLASS =
  "border-border-strong bg-secondary dark:bg-secondary text-ui-label text-foreground placeholder:text-subtle-foreground h-8 w-full rounded-lg border px-2.5 outline-none transition-colors focus:border-primary"

/** 吸底操作坞容器与全宽主 CTA */
export const SANDBOX_FOOTER_CLASS = "border-border bg-sidebar shrink-0 border-t p-3.5"

export const SANDBOX_CTA_CLASS =
  "bg-cta text-cta-foreground text-ui-label hover:bg-cta-hover h-10 w-full font-semibold"

export interface SandboxSectionProps {
  icon: React.ReactNode
  title: string
  defaultOpen?: boolean
  extra?: React.ReactNode
  children: React.ReactNode
}

/** 扁平发丝线分区：可折叠头部 + 内容区，禁止多层圆角框嵌套 */
export const SandboxSection: React.FC<SandboxSectionProps> = ({
  icon,
  title,
  defaultOpen = true,
  extra,
  children,
}) => {
  const [open, setOpen] = React.useState(defaultOpen)
  return (
    <section className="border-border px-4 py-3.5">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full cursor-pointer items-center justify-between gap-2 text-left"
      >
        <span className="text-ui-label text-foreground flex min-w-0 items-center gap-2 font-semibold">
          <span className="text-primary shrink-0">{icon}</span>
          <span className="truncate">{title}</span>
        </span>
        <span className="flex shrink-0 items-center gap-2">
          {extra}
          <ChevronDown
            className={cn("text-muted-foreground size-3.5 transition-transform", !open && "-rotate-90")}
          />
        </span>
      </button>
      {open ? <div className="pt-3">{children}</div> : null}
    </section>
  )
}
