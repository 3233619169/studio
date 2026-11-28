import * as React from "react"

/** 剧本阶段各栏顶部的粘性栏头：左侧栏名，右侧 aside（字数/映射状态等元信息） */
export function PaneLabel({ children, aside }: { children: React.ReactNode; aside?: React.ReactNode }) {
  return (
    <div className="border-border bg-card-elevated/60 sticky top-0 z-10 flex h-10 items-center justify-between border-b px-6 backdrop-blur-sm">
      <span className="text-ui-label font-semibold text-foreground">{children}</span>
      {aside ? <span className="text-ui-micro font-mono text-muted-foreground">{aside}</span> : null}
    </div>
  )
}
