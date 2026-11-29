import * as React from "react"

import { FormDialog } from "@/components/onboarding/novel/FormDialog"
import { Button } from "@/components/ui/button"

export interface ConfirmDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  description: string
  /** 描述之外的一段正文（如「确定把画风换成『xxx』吗？」） */
  body?: React.ReactNode
  cancelLabel: string
  confirmLabel: string
  confirmDisabled?: boolean
  onConfirm: () => void
}

/**
 * 通用确认弹窗：破坏性动作（重生成 / 更换画风等）的统一确认壳。
 * 说清后果再动手；确认动作与关门时机都由调用方决定。
 */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  body,
  cancelLabel,
  confirmLabel,
  confirmDisabled,
  onConfirm,
}: ConfirmDialogProps) {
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
      {body ? (
        <div className="rounded-xl border border-border/60 bg-muted/20 p-4 text-ui-body min-w-0 break-words shadow-2xs">
          {body}
        </div>
      ) : null}
    </FormDialog>
  )
}
