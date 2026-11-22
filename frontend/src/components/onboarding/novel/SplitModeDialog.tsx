import * as React from "react"

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import type { CapacityConflictAudit } from "@/types"

export type SplitCountMode = "smart" | "custom"

/** 集数选择门的受控状态：不传 selector 时弹窗退化为纯确认壳（「重新做」沿用） */
export interface SplitCountSelector {
  mode: SplitCountMode
  onModeChange: (mode: SplitCountMode) => void
  customCount: string
  onCustomCountChange: (value: string) => void
  /** 后端 409 容量冲突审计：展示代价并要求二次确认（确认键文案由调用方切换） */
  conflict?: CapacityConflictAudit | null
}

export interface SplitModeDialogProps {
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
  /** 分集选择门（laoli 阶段④）：智能推荐 / 自定义集数 */
  countSelector?: SplitCountSelector
}

/**
 * 确认弹窗：拆分集与「全部重来」共用同一份确认壳。
 *
 * 带 countSelector 时渲染集数选择门：默认智能推荐（集数由剧情自然断点决定）；
 * 自定义集数是硬约束，超出容量区间时先展示冲突审计、二次确认才放行。
 */
export function SplitModeDialog({
  open,
  onOpenChange,
  title,
  description,
  notice,
  cancelLabel,
  confirmLabel,
  confirmDisabled,
  onConfirm,
  countSelector,
}: SplitModeDialogProps) {
  const customSelected = countSelector?.mode === "custom"
  const customCountInvalid =
    customSelected && !/^[1-9]\d*$/.test(countSelector.customCount.trim())
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader className="pb-1">
          <DialogTitle className="text-ui-title">{title}</DialogTitle>
          <DialogDescription className="text-ui-label mt-1">
            {description}
          </DialogDescription>
        </DialogHeader>
        {countSelector ? (
          <div className="flex flex-col gap-3">
            <ToggleGroup
              type="single"
              variant="outline"
              value={countSelector.mode}
              onValueChange={(value) => {
                if (value === "smart" || value === "custom") countSelector.onModeChange(value)
              }}
              aria-label="分集方式"
              className="w-full justify-center shadow-2xs"
            >
              <ToggleGroupItem value="smart" className="flex-1 text-ui-label">智能推荐</ToggleGroupItem>
              <ToggleGroupItem value="custom" className="flex-1 text-ui-label">自定义集数</ToggleGroupItem>
            </ToggleGroup>
            {customSelected ? (
              <div className="rounded-xl border border-border/60 bg-muted/20 p-4 shadow-2xs">
                <Field data-invalid={customCountInvalid || undefined}>
                  <FieldLabel htmlFor="split-custom-count" className="text-ui-label font-medium">总集数</FieldLabel>
                  <Input
                    id="split-custom-count"
                    inputMode="numeric"
                    autoComplete="off"
                    placeholder="例如 12"
                    value={countSelector.customCount}
                    aria-invalid={customCountInvalid || undefined}
                    onChange={(event) => countSelector.onCustomCountChange(event.target.value)}
                    className="text-ui-label mt-1"
                  />
                  <FieldDescription>
                    集数是硬约束：必须恰好拆出这么多集；依据仍是剧情断点，不为凑数断因果。
                  </FieldDescription>
                </Field>
              </div>
            ) : (
              <div className="rounded-xl border border-border/60 bg-muted/20 p-3.5 shadow-2xs">
                <p className="text-ui-label text-muted-foreground">
                  集数由剧情自然断点决定：先穷举候选断点，逐条过七问，通过的才落集。
                </p>
              </div>
            )}
            {countSelector.conflict ? (
              <Alert variant="destructive">
                <AlertTitle>
                  {countSelector.conflict.conflict_status === "BELOW_RANGE"
                    ? "低于容量区间"
                    : "超出容量区间"}
                  ：{countSelector.conflict.requested_episode_count} 集 / 容量约{" "}
                  {countSelector.conflict.capacity_range.lo}~{countSelector.conflict.capacity_range.hi} 集
                </AlertTitle>
                <AlertDescription>
                  <p>{countSelector.conflict.cost}</p>
                  <p className="mt-1">
                    本轮原文 {countSelector.conflict.planning_source_chars.toLocaleString()} 字。
                    确认后仍按 {countSelector.conflict.requested_episode_count} 集执行。
                  </p>
                </AlertDescription>
              </Alert>
            ) : null}
          </div>
        ) : null}
        {notice ? (
          <p className="text-ui-label min-w-0 text-muted-foreground">{notice}</p>
        ) : null}
        <DialogFooter className="-mx-6 -mb-6 mt-2 border-t border-border/60 bg-muted/20 px-6 py-3.5 rounded-b-2xl sm:justify-end items-center gap-2">
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            {cancelLabel}
          </Button>
          <Button onClick={onConfirm} disabled={confirmDisabled || customCountInvalid} className="shadow-xs">
            {confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}