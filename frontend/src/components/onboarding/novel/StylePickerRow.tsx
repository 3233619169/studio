import * as React from "react"

import { TooltipHint } from "@/components/common/TooltipHint"
import { Button } from "@/components/ui/button"

export interface StylePickerRowProps {
  /** 按钮可见文案：stylePickerLabel 的产物（未选=「选画风」，已选=卡名） */
  label: string
  /** 运行中禁点换卡 */
  disabled?: boolean
  /** 打开画风卡选择弹窗 */
  onOpenPicker: () => void
}

/**
 * 画风卡行（C-STYLE-PICKER@1 新入口）：资产侧弹窗页头共用的摘要行。
 * 画风选择只在提取资产提示词起的链路上用到，入口因此挂在
 * 「提取资产」与「资产管理」两个弹窗页头，不再出现在剧本管理卡标题行。
 */
export function StylePickerRow({ label, disabled, onOpenPicker }: StylePickerRowProps) {
  return (
    <div className="flex items-center gap-2">
      <span className="text-ui-label shrink-0 text-muted-foreground">画风</span>
      <TooltipHint hint="选择画风卡">
        <Button
          size="xs"
          variant="outline"
          className="min-w-0 max-w-[10rem] shrink-0"
          disabled={disabled}
          onClick={onOpenPicker}
        >
          <span className="truncate text-ui-label">{label}</span>
        </Button>
      </TooltipHint>
    </div>
  )
}
