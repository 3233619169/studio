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

export interface AssetQuoteDialogProps {
  open: boolean
  /** 关门动作：同时清掉目标条目 / 报价 / 错误三份状态 */
  onClose: () => void
  itemName: string
  quote: PaidPreview | null
  loading: boolean
  error: string
  /** 确认生成请求进行中（按钮禁用 + 文案切换） */
  saving: boolean
  onConfirm: () => void
}

/**
 * 逐条出图确认弹窗：先报价、拿到确认令牌，用户确认后才发出生成请求。
 * 拿不到令牌（被阻断 / 报价失败）时确认按钮一律不放行。
 */
export function AssetQuoteDialog({
  open,
  onClose,
  itemName,
  quote,
  loading,
  error,
  saving,
  onConfirm,
}: AssetQuoteDialogProps) {
  return (
    <Dialog open={open} onOpenChange={(next) => {
      if (!next) onClose()
    }}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>
            <span className="text-ui-title">生成这张图？</span>
          </DialogTitle>
          <DialogDescription>
            <span className="text-ui-label">{`${itemName} · 母图 1 张`}</span>
          </DialogDescription>
        </DialogHeader>

        {loading ? (
          <p className="text-ui-label flex items-center gap-2 text-muted-foreground">
            <Spinner />
            正在核算这一次的费用…
          </p>
        ) : error ? (
          <p className="text-ui-label text-destructive">{error}</p>
        ) : quote ? (
          <div className="flex flex-col gap-2">
            <div className="border-border flex items-center justify-between gap-2 rounded-lg border p-2">
              <span className="text-ui-label text-muted-foreground">
                {quote.work_order?.kind === "image"
                  ? `本次 ${quote.work_order?.count ?? 1} 张`
                  : "本次 1 张"}
              </span>
              <span className="text-ui-label shrink-0 font-mono tabular-nums">
                {typeof quote.cost?.estimated_cny === "number"
                  ? `¥${quote.cost.estimated_cny.toFixed(2)}`
                  : "按 token 计费"}
              </span>
            </div>
            {quote.problems && quote.problems.length > 0 ? (
              <div className="flex flex-col gap-0.5">
                {quote.problems.map((problem, index) => (
                  <p key={index} className="text-ui-label text-destructive">
                    {problem.message}
                    {problem.fix ? `：${problem.fix}` : ""}
                  </p>
                ))}
              </div>
            ) : (
              <p className="text-ui-label text-muted-foreground">
                确认后只生成这一张；令牌单次有效。
              </p>
            )}
          </div>
        ) : null}

        <DialogFooter className="gap-2">
          <Button variant="outline" onClick={onClose}>
            先不生成
          </Button>
          <Button
            onClick={onConfirm}
            disabled={
              loading ||
              saving ||
              !quote?.confirm_token ||
              Boolean(quote?.problems && quote.problems.length > 0)
            }
          >
            {saving ? "正在提交…" : "确认生成"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
