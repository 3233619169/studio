import * as React from "react"

import { FormDialog } from "@/components/onboarding/novel/FormDialog"
import { Button } from "@/components/ui/button"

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
    <FormDialog
      open={open}
      onOpenChange={onOpenChange}
      contentClassName="max-w-md"
      headerClassName="pb-1"
      title={title}
      titleClassName="text-ui-title"
      description={description}
      descriptionClassName="text-ui-label mt-1"
      footerClassName="-mx-6 -mb-6 mt-2 border-t border-border/60 bg-muted/20 px-6 py-3.5 rounded-b-2xl sm:justify-end items-center gap-2"
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            {cancelLabel}
          </Button>
          <Button onClick={onConfirm} disabled={confirmDisabled} className="shadow-xs">
            {confirmLabel}
          </Button>
        </>
      }
    >
      {notice ? (
        <p className="text-ui-label min-w-0 text-muted-foreground">{notice}</p>
      ) : null}
    </FormDialog>
  )
}