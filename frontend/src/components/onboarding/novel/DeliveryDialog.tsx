import { AlertTriangle, ChevronDown, ShieldCheck } from "lucide-react"

import type { DeliveryPreflightItem, DeliveryPreflightResponse } from "@/api/actions"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Spinner } from "@/components/ui/spinner"

/** 单页预览上限：超过的章收进「展开其余 N 章」折叠区 */
const DELIVERY_PREVIEW_LIMIT = 12

export interface DeliveryDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** 剧本已写完、可交付的章号列表（调用方口径：deliverableChapters） */
  episodes: number[]
  /** 每章「下载剪映草稿」是否进行中 */
  busy: Record<number, boolean>
  /** 每章「行业标准剧本」是否导出中 */
  formatBusy: Record<number, boolean>
  /** 全部导出是否进行中 */
  allFormatBusy: boolean
  /** 每章下载失败的错误条文案 */
  errors: Record<number, string>
  onDownloadJianying: (chapter: number) => void
  /** chapter 缺省导出全部 */
  onDownloadScriptFormat: (chapter?: number) => void
  /** 每章交付预检状态、报告与错误 */
  preflightBusy?: Record<number, boolean>
  preflightReports?: Record<number, DeliveryPreflightResponse>
  preflightErrors?: Record<number, string>
  onRunPreflight?: (chapter: number) => void
}

function preflightLevelDisplay(item: DeliveryPreflightItem): {
  label: "PASS" | "WARN" | "FAIL"
  variant: "success" | "secondary" | "destructive"
} {
  const lvl = String(item.level || "").toUpperCase()
  if (lvl === "FAIL") return { label: "FAIL", variant: "destructive" }
  if (lvl === "WARN") return { label: "WARN", variant: "secondary" }
  return { label: "PASS", variant: "success" }
}

/**
 * 交付弹窗：底部交付卡片收进弹窗后的壳。只管展示与按钮排布，
 * 下载动作、预检报告与 busy/errors 状态都由调用方（NovelFlowPage）持有。
 */
export function DeliveryDialog({
  open,
  onOpenChange,
  episodes,
  busy,
  formatBusy,
  allFormatBusy,
  errors,
  onDownloadJianying,
  onDownloadScriptFormat,
  preflightBusy = {},
  preflightReports = {},
  preflightErrors = {},
  onRunPreflight,
}: DeliveryDialogProps) {
  /** 单章下载行：预览区与折叠区共用同一渲染，避免两份 JSX 漂移 */
  const renderDeliveryRow = (chapter: number) => {
    const report = preflightReports[chapter]
    const reportItems = report ? report.groups.flatMap((group) => group.items) : []
    const reportLevel: "PASS" | "WARN" | "FAIL" = report
      ? report.blocking || report.status === "blocked"
        ? "FAIL"
        : report.counts.advisory > 0 || report.status === "skipped"
          ? "WARN"
          : "PASS"
      : "PASS"

    return (
      <div key={chapter} className="flex flex-col gap-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-ui-label shrink-0">第 {chapter} 章</span>
          <Button
            size="sm"
            variant="outline"
            disabled={preflightBusy[chapter] === true || !onRunPreflight}
            onClick={() => onRunPreflight?.(chapter)}
          >
            {preflightBusy[chapter] ? <Spinner className="size-3.5" /> : <ShieldCheck className="size-3.5" />}
            {preflightBusy[chapter] ? "预检中…" : "交付预检"}
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={busy[chapter] === true}
            onClick={() => onDownloadJianying(chapter)}
          >
            {busy[chapter] ? <Spinner className="size-3.5" /> : null}
            {busy[chapter] ? "打包中…" : "下载剪映草稿"}
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={formatBusy[chapter] === true}
            onClick={() => onDownloadScriptFormat(chapter)}
          >
            {formatBusy[chapter] ? <Spinner className="size-3.5" /> : null}
            {formatBusy[chapter] ? "导出中…" : "行业标准剧本"}
          </Button>
        </div>
        {preflightErrors[chapter] ? (
          <Alert variant="destructive">
            <AlertTriangle />
            <AlertDescription className="text-ui-label">{preflightErrors[chapter]}</AlertDescription>
          </Alert>
        ) : null}
        {report ? (
          <div className="rounded-lg border border-border/70 bg-muted/20 p-2.5 space-y-1.5 text-ui-micro">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <Badge
                  variant={
                    reportLevel === "FAIL"
                      ? "destructive"
                      : reportLevel === "WARN"
                        ? "secondary"
                        : "success"
                  }
                  size="sm"
                >
                  {reportLevel}
                </Badge>
                <span className="font-medium text-foreground">交付预检报告</span>
              </div>
              <span className="font-mono text-muted-foreground">
                {`阻断 ${report.counts.blocker} · 提醒 ${report.counts.advisory}`}
              </span>
            </div>
            {reportItems.length === 0 ? (
              <div className="text-muted-foreground">PASS · 全部交付门禁校验通过，可下载剪映草稿。</div>
            ) : (
              <div className="space-y-1">
                {reportItems.map((item, idx) => {
                  const lvl = preflightLevelDisplay(item)
                  const guidance = item.hint || item.fix_action
                  return (
                    <div
                      key={`${item.rule_id}-${idx}`}
                      className="rounded border border-border/50 bg-background/80 px-2 py-1 space-y-0.5"
                    >
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge variant={lvl.variant} size="sm">
                          {lvl.label}
                        </Badge>
                        {item.rule_id ? (
                          <span className="font-mono text-muted-foreground">{item.rule_id}</span>
                        ) : null}
                        <span className="text-foreground">{item.message}</span>
                      </div>
                      {guidance ? (
                        <div className="text-muted-foreground">{`修复指引：${guidance}`}</div>
                      ) : null}
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        ) : null}
        {errors[chapter] ? (
          <Alert variant="destructive">
            <AlertTriangle />
            <AlertDescription className="text-ui-label">{errors[chapter]}</AlertDescription>
          </Alert>
        ) : null}
      </div>
    )
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader className="pb-1">
          <DialogTitle className="text-ui-title">交付</DialogTitle>
          <DialogDescription className="text-ui-label mt-1">
            {`${episodes.length} 章剧本已完成 · 每章一键打包为剪映草稿压缩包`}
          </DialogDescription>
        </DialogHeader>
        <div className="flex max-h-[70dvh] flex-col gap-2 overflow-y-auto">
          <Button
            variant="outline"
            size="sm"
            className="self-start"
            disabled={allFormatBusy}
            onClick={() => onDownloadScriptFormat()}
          >
            {allFormatBusy ? <Spinner className="size-3.5" /> : null}
            {allFormatBusy ? "导出中…" : "行业标准剧本（全部章节）"}
          </Button>
          {episodes.slice(0, DELIVERY_PREVIEW_LIMIT).map((chapter) => renderDeliveryRow(chapter))}
          {episodes.length > DELIVERY_PREVIEW_LIMIT ? (
            <Collapsible>
              <CollapsibleTrigger asChild>
                <Button
                  variant="ghost"
                  size="sm"
                  className="self-start gap-1 text-muted-foreground hover:text-foreground"
                >
                  <ChevronDown className="size-3.5" />
                  展开其余 {episodes.length - DELIVERY_PREVIEW_LIMIT} 章
                </Button>
              </CollapsibleTrigger>
              <CollapsibleContent className="flex flex-col gap-2 pt-2">
                {episodes.slice(DELIVERY_PREVIEW_LIMIT).map((chapter) => renderDeliveryRow(chapter))}
              </CollapsibleContent>
            </Collapsible>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  )
}