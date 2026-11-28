import * as React from "react"
import { X } from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog"
import { WellTextarea } from "./PromptSharedPrimitives"
import { estimateTokens } from "./promptDiff"
import type { PromptEditorField } from "./PromptEditorCanvas"

export interface PromptExpandEditorDialogProps {
  open: boolean
  field: PromptEditorField
  /** 打开时的草稿值：弹窗内独立编辑，「写入并关闭」才落回页面草稿 */
  initialValue: string
  onConfirm: (nextValue: string) => void
  onOpenChange: (open: boolean) => void
}

const FIELD_TITLE: Record<PromptEditorField, string> = {
  system: "System Prompt",
  user: "User Template",
}

/** 全屏专注编辑弹窗：Esc 关闭不写回，「写入并关闭」保存草稿 */
export function PromptExpandEditorDialog({
  open,
  field,
  initialValue,
  onConfirm,
  onOpenChange,
}: PromptExpandEditorDialogProps) {
  const [draft, setDraft] = React.useState(initialValue)
  const wasOpenRef = React.useRef(false)

  // 仅在「打开」沿触发重置：弹窗关闭期间页面草稿的更新不打扰本地态
  React.useEffect(() => {
    if (open && !wasOpenRef.current) setDraft(initialValue)
    wasOpenRef.current = open
  }, [open, initialValue])

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        showCloseButton={false}
        className="flex h-[88vh] w-[calc(100vw-4rem)] max-w-4xl flex-col gap-0 overflow-hidden rounded-2xl p-4 sm:max-w-4xl"
      >
        <div className="flex items-center justify-between gap-3 pb-3">
          <div className="min-w-0">
            <DialogTitle className="text-ui-heading font-semibold text-foreground">
              全屏专注编辑 · {FIELD_TITLE[field]}
            </DialogTitle>
            <DialogDescription className="text-ui-label text-muted-foreground mt-1">
              Esc 关闭不写回 · 「写入并关闭」保存草稿
            </DialogDescription>
          </div>
          <Button variant="ghost" size="icon-sm" onClick={() => onOpenChange(false)} aria-label="关闭全屏编辑">
            <X className="size-3.5" />
          </Button>
        </div>
        <WellTextarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          className="min-h-0 flex-1 max-h-none resize-none"
          spellCheck={false}
        />
        <div className="flex items-center justify-between gap-3 pt-3">
          <span className="text-ui-micro text-muted-foreground font-mono tabular-nums">
            {draft.length} 字符 · ≈ {estimateTokens(draft)} tok
          </span>
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="sm" onClick={() => onOpenChange(false)} className="text-ui-label">
              取消
            </Button>
            <Button
              size="sm"
              onClick={() => onConfirm(draft)}
              className="bg-cta text-cta-foreground text-ui-label hover:bg-cta-hover font-semibold"
            >
              写入并关闭
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
