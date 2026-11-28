import * as React from "react"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

export interface PlanModeDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  description: string
  /** 描述之外的一句后果说明（全部重来用） */
  notice?: string
  cancelLabel: string
  confirmLabel: string
  confirmDisabled?: boolean
  onConfirm: () => void
}

/**
 * 确认弹窗壳：按章生成与「重新生成」共用同一份确认壳。
 *
 * 一章一条直出后没有任何数量选择：弹窗只承担「确认后果 → 发起」这一件事，
 * 旧的章数选择门（数量选项 / 容量冲突审计）已随一章一条直出删除。
 */
export function PlanModeDialog({
  open,
  onOpenChange,
  title,
  description,
  notice,
  cancelLabel,
  confirmLabel,
  confirmDisabled,
  onConfirm,
}: PlanModeDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader className="pb-1">
          <DialogTitle className="text-ui-title">{title}</DialogTitle>
          <DialogDescription className="text-ui-label mt-1">
            {description}
          </DialogDescription>
        </DialogHeader>
        {notice ? (
          <p className="text-ui-label min-w-0 text-muted-foreground">{notice}</p>
        ) : null}
        <DialogFooter className="-mx-6 -mb-6 mt-2 border-t border-border/60 bg-muted/20 px-6 py-3.5 rounded-b-2xl sm:justify-end items-center gap-2">
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            {cancelLabel}
          </Button>
          <Button onClick={onConfirm} disabled={confirmDisabled} className="shadow-xs">
            {confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}