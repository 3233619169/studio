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
import { Spinner } from "@/components/ui/spinner"
import type { PaidPreview } from "@/types"

export interface AssetBatchQuoteDialogProps {
  open: boolean
  /** 关门动作：同时清掉目标条目 / 报价 / 错误三份状态 */
  onClose: () => void
  /** 勾选了几条资产 */
  count: number
  /** 批量报价响应（batch=true，逐条工单在 previews 里） */
  quote: PaidPreview | null
  loading: boolean
  error: string
  /** 确认生成请求进行中（按钮禁用 + 文案切换） */
  saving: boolean
  onConfirm: () => void
}

/**
 * 批量出图确认弹窗：多条资产一次报价、拿到逐条一次性确认令牌，
 * 用户确认后逐条生成。任一条被阻断时如实列出，阻断项不扣费。
 */
export function AssetBatchQuoteDialog({
  open,
  onClose,
  count,
  quote,
  loading,
  error,
  saving,
  onConfirm,
}: AssetBatchQuoteDialogProps) {
  const previews = quote?.previews ?? []
  const blocked = previews.filter((item) => item.problems && item.problems.length > 0)
  const generateCount = previews.length - blocked.length
  const canConfirm =
    !loading && !saving && generateCount > 0 && previews.some((item) => Boolean(item.confirm_token))

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
    >
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>
            <span className="text-ui-title">{`批量生成 ${count} 张图？`}</span>
          </DialogTitle>
          <DialogDescription>
            <span className="text-ui-label">{`每条资产母图 1 张 · 逐条独立报价`}</span>
          </DialogDescription>
        </DialogHeader>

        {loading ? (
          <p className="text-ui-label flex items-center gap-2 text-muted-foreground">
            <Spinner />
            正在核算这一批的费用…
          </p>
        ) : error ? (
          <p className="text-ui-label text-destructive">{error}</p>
        ) : quote ? (
          <div className="flex flex-col gap-2">
            <div className="border-border flex items-center justify-between gap-2 rounded-lg border p-2">
              <span className="text-ui-label text-muted-foreground">
                {blocked.length > 0
                  ? `${count} 条中 ${generateCount} 条可生成、${blocked.length} 条被阻断`
                  : `共 ${generateCount} 张`}
              </span>
              <span className="text-ui-label shrink-0 font-mono tabular-nums">
                {typeof quote.cost?.estimated_cny === "number"
                  ? `¥${quote.cost.estimated_cny.toFixed(2)}`
                  : "按 token 计费"}
              </span>
            </div>
            {blocked.length > 0 ? (
              <div className="flex flex-col gap-0.5">
                {blocked.flatMap((item, index) =>
                  (item.problems ?? []).map((problem, problemIndex) => (
                    <p
                      key={`${index}-${problemIndex}`}
                      className="text-ui-label text-destructive"
                    >
                      {problem.message}
                      {problem.fix ? `：${problem.fix}` : ""}
                    </p>
                  )),
                )}
              </div>
            ) : null}
            <p className="text-ui-label text-muted-foreground">
              确认后逐条生成；每条各扣各的费，被阻断的不扣费。
            </p>
          </div>
        ) : null}

        <DialogFooter className="gap-2">
          <Button variant="outline" onClick={onClose}>
            先不生成
          </Button>
          <Button onClick={onConfirm} disabled={!canConfirm}>
            {saving ? "正在提交…" : `确认生成（${generateCount}）`}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
