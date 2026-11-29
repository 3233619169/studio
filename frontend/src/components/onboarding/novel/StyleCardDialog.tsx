import * as React from "react"

import { StyleCardGrid } from "@/components/onboarding/novel/StyleCardGrid"
import { FormDialog } from "@/components/onboarding/novel/FormDialog"
import { Button } from "@/components/ui/button"
import type { StyleCard } from "@/types"

export interface StyleCardDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** 锁定摘要行上的卡名（锁信息 + 卡名回退后的整句） */
  lockedLabel: string
  cards: readonly StyleCard[]
  activeCode: string
  onSelect: (code: string) => void
  disabled?: boolean
  lockedCode: string
}

/**
 * 画风管理弹窗：锁定态把画风卡收纳成一行摘要后的查看入口。
 * 在这里点卡走同一套锁定决策：换别的卡仍会先弹「更换画风？」确认。
 */
export function StyleCardDialog({
  open,
  onOpenChange,
  lockedLabel,
  cards,
  activeCode,
  onSelect,
  disabled,
  lockedCode,
}: StyleCardDialogProps) {
  // 还没有画风锁时，说明句里的「当前锁定「」」是空信息，直接不渲染（R4.1）
  const hasLock = lockedCode.trim() !== ""
  return (
    <FormDialog
      open={open}
      onOpenChange={onOpenChange}
      contentClassName="max-w-lg"
      headerClassName=""
      title={<span className="text-ui-title">画风卡</span>}
      description={
        hasLock ? (
          <span className="text-ui-label">
            {`当前锁定「${lockedLabel}」。换卡要先确认，之后的每一章都会按新画风走，已写好的章不受影响。`}
          </span>
        ) : undefined
      }
      footerClassName="-mx-6 -mb-6 mt-2 border-t border-border/60 bg-muted/20 px-6 py-3.5 rounded-b-2xl sm:justify-end items-center"
      footer={
        <Button variant="outline" onClick={() => onOpenChange(false)}>
          关闭
        </Button>
      }
    >
      <StyleCardGrid
        cards={cards}
        activeCode={activeCode}
        onSelect={onSelect}
        disabled={disabled}
        lockedCode={lockedCode}
        variant="list"
      />
    </FormDialog>
  )
}
