import * as React from "react"

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"

/**
 * 原生 title= 的 shadcn 替代：把提示挂到任意元素上，Portal 渲染、不挤压布局。
 * Radix Tooltip.Root 不产生 DOM 节点，TooltipTrigger asChild 直接把行为合入子元素，
 * 因此包一层不会改变现有结构与样式。
 *
 * hint 为空（undefined/null/空串）时原样透传子元素——用于 writeBlockedReason ?? undefined
 * 这类条件提示。
 */
export function TooltipHint({
  hint,
  children,
  side = "top",
}: {
  hint?: React.ReactNode
  children: React.ReactElement
  side?: "top" | "right" | "bottom" | "left"
}) {
  if (hint === undefined || hint === null || hint === "") {
    return children
  }
  return (
    <Tooltip>
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipContent side={side}>{hint}</TooltipContent>
    </Tooltip>
  )
}
