import * as React from "react"
import { AlertCircle, Download, Film, ShieldCheck } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { FormDialog } from "@/components/onboarding/novel/FormDialog"
import { ScrollArea } from "@/components/ui/scroll-area"
import { cn } from "@/lib/utils"

/**
 * 批量导出出片包预检清单（`AGENTS.md §6 付费与危险操作红线`）。
 *
 * 与 `PaidBatchDialog` 同一骨架：先把「选哪些」摊开，再让人点确认，绝不一点即连打 N 次
 * 下载。本对话框不再假装能 API 直出：确认 = 逐段触发参考图包下载（ZIP，含一键复制提示词），
 * 用户到视频模型网页端生成后回段内上传成片。硬前置保留——`prompt_state === "stale"` 的段
 * 连导出包都会被后端出片门禁 409 拒掉，所以直接禁勾并写明原因。
 *
 * 金额口径：导出免费；网页端生成费用由平台收取。
 */

export interface VideoBatchCandidate {
  segmentId: number
  /** 段级时长文案（如 `15s`），来自真源 duration_label */
  durationLabel: string
  /** 出片模型短名（如 `Seedance 2.0` / `H3`），来自项目当前模型选择 */
  modelLabel: string
  promptState?: "ready" | "modified" | "stale"
  /** 已有成片：仍可勾选，语义是「再导一份包」而不是首次导出 */
  hasVideo: boolean
  /** stale 时的人话原因（`prompt_note`），用于行内说明为什么禁勾 */
  staleReason?: string
}

export interface VideoBatchDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  candidates: VideoBatchCandidate[]
  /** 确认回调：按段号顺序只回传被勾选的段，语义 = 逐段触发出片包下载 */
  onConfirm: (segmentIds: number[]) => void
}

function isStale(item: VideoBatchCandidate): boolean {
  return item.promptState === "stale"
}

function defaultSelection(candidates: VideoBatchCandidate[]): number[] {
  // 默认只勾「未出片且提示词已编译」的段：这正是用户点「批量导出」时的真实意图。
  // 已有成片的段默认不勾（重出是逐段决策，不该被批量默认吞掉）。
  return candidates
    .filter((item) => !item.hasVideo && !isStale(item))
    .map((item) => item.segmentId)
}

export function VideoBatchDialog({
  open,
  onOpenChange,
  candidates,
  onConfirm,
}: VideoBatchDialogProps) {
  const [selected, setSelected] = React.useState<number[]>([])

  // 每次「打开」都重置默认口径：上次取消留下的半勾状态不能带进下一次导出。
  // 只认 open 的 false→true 跳变——父级每次轮询都会重建 candidates 数组，
  // 若把它当重置信号，用户刚勾的段会被后台刷新悄悄抹掉。
  const wasOpen = React.useRef(false)
  React.useEffect(() => {
    if (open && !wasOpen.current) setSelected(defaultSelection(candidates))
    wasOpen.current = open
  }, [open, candidates])

  const selectable = candidates.filter((item) => !isStale(item))
  const selectableCount = selectable.length
  const staleCount = candidates.length - selectableCount
  // 勾选后数据可能失活：只剩仍可勾的 id 参与计数与提交，避免把 stale 段送进导出队列
  const selectedIds = selected.filter((id) => selectable.some((item) => item.segmentId === id))
  const selectedItems = candidates.filter((item) => selectedIds.includes(item.segmentId))
  const firstCount = selectedItems.filter((item) => !item.hasVideo).length
  const redoCount = selectedItems.filter((item) => item.hasVideo).length

  const toggle = React.useCallback((segmentId: number, checked: boolean) => {
    setSelected((current) =>
      checked
        ? current.includes(segmentId)
          ? current
          : [...current, segmentId]
        : current.filter((id) => id !== segmentId),
    )
  }, [])

  const toggleAll = React.useCallback(
    (checked: boolean) => {
      setSelected(checked ? selectable.map((item) => item.segmentId) : [])
    },
    [selectable],
  )

  return (
    <FormDialog
      open={open}
      onOpenChange={onOpenChange}
      contentClassName="max-w-2xl gap-0 p-0 sm:max-w-2xl"
      headerClassName="gap-1.5 border-b border-border/70 px-5 py-4"
      title={
        <>
          <ShieldCheck className="size-5 text-info-strong" />
          批量导出出片包
        </>
      }
      titleClassName="flex items-center gap-2 text-ui-title"
      description="按段号顺序逐段下载参考图包（ZIP，含一键复制提示词）。到视频模型网页端生成后，回段内上传成片。提示词待重编（stale）的段不可勾选——先在段内保存分镜卡，重编通过后再导出。"
      descriptionClassName="text-ui-label leading-relaxed"
      footerClassName="border-t border-border/70 px-5 py-3 sm:justify-between"
      footer={
        <>
          <span className="text-ui-label text-muted-foreground">
            {`已选 ${selectedIds.length} 段`}
            {firstCount > 0 ? ` · 首导 ${firstCount}` : ""}
            {redoCount > 0 ? ` · 重导 ${redoCount}` : ""}
          </span>
          <div className="flex items-center gap-2">
            <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
              取消
            </Button>
            <Button
              size="sm"
              className="gap-1.5"
              disabled={selectedIds.length === 0}
              onClick={() => onConfirm([...selectedIds].sort((a, b) => a - b))}
            >
              <Download className="size-3.5" />
              {`逐段下载出片包 (${selectedIds.length})`}
            </Button>
          </div>
        </>
      }
    >
      <div className="flex items-center gap-2 border-b border-border/60 bg-muted/30 px-5 py-2">
        <Checkbox
          id="video-batch-all"
          aria-label="全选可出片段"
          checked={selectableCount > 0 && selectedIds.length === selectableCount}
          onCheckedChange={(checked) => toggleAll(checked === true)}
          disabled={selectableCount === 0}
        />
        <label htmlFor="video-batch-all" className="text-ui-label cursor-pointer select-none">
          全选可出片段
        </label>
        <span className="text-ui-micro text-muted-foreground">
          {`可勾选 ${selectableCount} 段`}
          {staleCount > 0 ? ` · ${staleCount} 段提示词待重编` : ""}
        </span>
      </div>

      <ScrollArea className="max-h-[46vh] min-h-0">
        <div className="flex flex-col gap-0.5 px-3 py-2">
          {candidates.length === 0 ? (
            <p className="text-ui-label px-2 py-6 text-center text-muted-foreground">
              本章没有可导出的分段。
            </p>
          ) : (
            candidates.map((item) => {
              const stale = isStale(item)
              const checked = selected.includes(item.segmentId)
              return (
                <div
                  key={item.segmentId}
                  className={cn(
                    "flex items-center gap-2.5 rounded-md px-2 py-2 transition-colors",
                    stale ? "opacity-60" : "hover:bg-accent/60",
                  )}
                >
                  <Checkbox
                    id={`video-batch-${item.segmentId}`}
                    aria-label={`段 ${item.segmentId}`}
                    checked={checked}
                    disabled={stale}
                    onCheckedChange={(value) => toggle(item.segmentId, value === true)}
                  />
                  <label
                    htmlFor={`video-batch-${item.segmentId}`}
                    className={cn(
                      "flex min-w-0 flex-1 items-center gap-2",
                      stale ? "cursor-not-allowed" : "cursor-pointer",
                    )}
                  >
                    <Film className="size-3.5 shrink-0 text-muted-foreground" />
                    <span className="text-ui-label shrink-0 font-medium">{`段 ${item.segmentId}`}</span>
                    <span className="text-ui-micro shrink-0 font-mono text-muted-foreground">
                      {item.durationLabel}
                    </span>
                    <span className="text-ui-micro min-w-0 truncate text-muted-foreground">
                      {item.modelLabel}
                    </span>
                    {stale ? (
                      <span className="text-ui-micro min-w-0 truncate text-destructive-strong">
                        {item.staleReason || "提示词待重编"}
                      </span>
                    ) : null}
                  </label>
                  {item.hasVideo ? (
                    <Badge variant="secondary" size="sm" className="shrink-0">
                      已有成片 · 重导
                    </Badge>
                  ) : null}
                  {stale ? (
                    <Badge variant="destructive" size="sm" className="shrink-0 gap-1">
                      <AlertCircle className="size-2.5" />
                      需重编
                    </Badge>
                  ) : (
                    <Badge variant="success" size="sm" className="shrink-0">
                      提示词就绪
                    </Badge>
                  )}
                </div>
              )
            })
          )}
        </div>
      </ScrollArea>

      <div className="flex items-start gap-2 border-t border-border/60 px-5 py-3">
        <span className="text-ui-micro leading-relaxed text-muted-foreground">
          导出免费；网页端生成费用由平台收取。按段号顺序逐段触发下载（间隔 300ms 防浏览器拦截）；
          stale 段导不出包——后端导出路由有出片门禁 409。
        </span>
      </div>
    </FormDialog>
  )
}
