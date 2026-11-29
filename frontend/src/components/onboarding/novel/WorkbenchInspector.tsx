import * as React from "react"
import { ListChecks } from "lucide-react"

import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

/**
 * 钻取页右侧检查器（Docked Split-Pane 的右栏 · Obsidian 哑光炭灰面板）。
 *
 * 职责边界：只承载「选中对象详情」——分镜段提示词 / 资产详情。
 * 旧「本章检查器」概览（当前阶段 JumpChip / 本章进度 / 本章门禁 / 人工核验）已整体移除：
 * 阶段切换由顶栏 DetailStageStepper 唯一承接，进度与计数由各阶段工具条按真实数据展示。
 * 调用方保证「有选中对象才渲染检查器」，因此本组件只做 detail 的容器。
 */
export interface WorkbenchInspectorProps {
  /** 检查器标题；分镜阶段显示「分镜 · 段 N 提示词」，资产阶段显示「资产 · 名称」 */
  heading?: string
  /** 选中对象的段级/资产级详情；调用方在无详情时不渲染本组件 */
  detail: React.ReactNode
  /**
   * 容器形态：
   * - `docked`（默认）＝ ≥1280 的常驻右栏，窄屏整栏隐藏；
   * - `drawer`＝ <1280 由 Sheet 侧滑抽屉承载，铺满抽屉宽度、不再自带隐藏断点。
   * 按断点给 `hidden xl:flex` 会让小屏用户彻底点不到检查器（P1 修复）。
   */
  variant?: "docked" | "drawer"
}

export function WorkbenchInspector({
  heading,
  detail,
  variant = "docked",
}: WorkbenchInspectorProps) {
  return (
    <aside
      aria-label={heading ?? "详情检查器"}
      className={cn(
        "border-border flex min-h-0 flex-col overflow-hidden",
        variant === "docked"
          ? "hidden xl:flex w-[520px] 2xl:w-[640px] shrink-0 flex-col overflow-hidden rounded-2xl bg-background surface-island"
          : "h-full w-full min-w-0 flex-1 border-l-0",
      )}
    >
      {detail}
    </aside>
  )
}

/**
 * 检查器开关：资产推演画布工具条使用。
 * 不写 `hidden xl:inline-flex`——小屏点开的是 Sheet 抽屉，入口必须一直在。
 * 只报真实门禁通过数（`gateOk/gateTotal`），没有门禁就不编造分母。
 */
export function InspectorToggleButton({
  open,
  gateOk,
  gateTotal,
  onClick,
  className,
}: {
  open: boolean
  gateOk?: number
  gateTotal?: number
  onClick: () => void
  className?: string
}) {
  const showGate = typeof gateTotal === "number" && gateTotal > 0
  return (
    <Button
      size="xs"
      variant="outline"
      aria-pressed={open}
      onClick={onClick}
      title="展开/收起检查器"
      className={cn("h-7 cursor-pointer gap-1", className)}
    >
      <ListChecks className="size-3" />
      质检
      {showGate ? (
        <span className="font-mono text-muted-foreground">{`${gateOk ?? 0}/${gateTotal}`}</span>
      ) : null}
    </Button>
  )
}
