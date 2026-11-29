import * as React from "react"
import { ImageIcon, MapPin, Package, ShieldCheck, Sparkles, User } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { ScrollArea } from "@/components/ui/scroll-area"
import { cn } from "@/lib/utils"

/**
 * 批量付费动作的预检清单（`AGENTS.md §6 付费与危险操作红线`）。
 *
 * 为什么必须有这一层：批量出图一次点击就会连打 N 次付费生图接口，
 * 现状是「点按钮 → 取授权 → 立刻整批执行」，人没有任何确认与退出的机会，
 * 也无法先看清这批到底包含哪些项。这里把「选哪些」与「立即花钱」拆成两步：
 * 1) 逐项勾选，提示词未就绪的项不可勾（避免基线占位图浪费调用）；
 * 2) 确认后才进入执行队列。
 *
 * 金额口径：后端 `pricing` 未提供资产出图单价投影，因此本清单**只确认项数与范围**，
 * 不显示金额——不编造价格（`AGENTS.md §3-4` 结论带源）。单价接口接入后在此处补金额行。
 */

export interface PaidBatchCandidate {
  code: string
  name: string
  /** character / scene / prop / group，用于左侧类型图标 */
  kind: string
  /** 已有参考图：仍可勾选，语义是「换一版」而非首次出图 */
  hasImage: boolean
  /** 提示词是否可用（有母图提示词且非基线占位）；false 时禁止勾选 */
  promptReady: boolean
  /** 当前批量目标视角的中文名，用于确认清单明确范围 */
  roleLabel?: string
}

export interface PaidBatchDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  candidates: PaidBatchCandidate[]
  /** 执行中：确认按钮转 loading 且清单不可改 */
  busy?: boolean
  /** 确认回调：只回传被勾选的 code 列表 */
  onConfirm: (codes: string[]) => void
}

const KIND_ICON: Record<string, React.ComponentType<{ className?: string }>> = {
  character: User,
  group: User,
  scene: MapPin,
  prop: Package,
}

const KIND_LABEL: Record<string, string> = {
  character: "角色",
  group: "角色",
  scene: "场景",
  prop: "道具",
}

function defaultSelection(candidates: PaidBatchCandidate[]): string[] {
  // 默认只勾「未出图且提示词就绪」的项：这是用户点「一键出图」时的真实意图。
  // 已有图的项默认不勾（换版是逐项决策，不该被批量默认吞掉）。
  return candidates.filter((item) => !item.hasImage && item.promptReady).map((item) => item.code)
}

export function PaidBatchDialog({
  open,
  onOpenChange,
  candidates,
  busy = false,
  onConfirm,
}: PaidBatchDialogProps) {
  const [selected, setSelected] = React.useState<string[]>([])

  // 每次打开都重置为默认口径：上次取消时留下的半勾状态不能带到下一次付费动作里。
  React.useEffect(() => {
    if (open) setSelected(defaultSelection(candidates))
  }, [open, candidates])

  const selectableCount = candidates.filter((item) => item.promptReady).length
  const blockedCount = candidates.length - selectableCount
  const selectedItems = candidates.filter((item) => selected.includes(item.code))
  const newCount = selectedItems.filter((item) => !item.hasImage).length
  const replaceCount = selectedItems.filter((item) => item.hasImage).length

  const toggle = React.useCallback((code: string, checked: boolean) => {
    setSelected((current) =>
      checked ? (current.includes(code) ? current : [...current, code]) : current.filter((c) => c !== code),
    )
  }, [])

  const toggleAll = React.useCallback(
    (checked: boolean) => {
      setSelected(checked ? candidates.filter((item) => item.promptReady).map((item) => item.code) : [])
    },
    [candidates],
  )

  return (
    <Dialog open={open} onOpenChange={busy ? undefined : onOpenChange}>
      <DialogContent className="max-w-2xl gap-0 p-0 sm:max-w-2xl">
        <DialogHeader className="gap-1.5 border-b border-border/70 px-5 py-4">
          <DialogTitle className="flex items-center gap-2 text-ui-title">
            <ShieldCheck className="size-5 text-destructive-strong" />
            批量出图 · 预检清单
          </DialogTitle>
          <DialogDescription className="text-ui-label leading-relaxed">
            确认后才会调用付费生图接口。提示词未就绪的项不可勾选——先补全提示词，避免基线占位图浪费调用。
          </DialogDescription>
        </DialogHeader>

        <div className="flex items-center gap-2 border-b border-border/60 bg-muted/30 px-5 py-2">
          <Checkbox
            id="paid-batch-all"
            aria-label="全选可出图项"
            checked={selectableCount > 0 && selected.length === selectableCount}
            onCheckedChange={(checked) => toggleAll(checked === true)}
            disabled={busy || selectableCount === 0}
          />
          <label htmlFor="paid-batch-all" className="text-ui-label cursor-pointer select-none">
            全选可出图项
          </label>
          <span className="text-ui-micro text-muted-foreground">
            {`可勾选 ${selectableCount} 项`}
            {blockedCount > 0 ? ` · ${blockedCount} 项提示词未就绪` : ""}
          </span>
        </div>

        <ScrollArea className="max-h-[46vh] min-h-0">
          <div className="flex flex-col gap-0.5 px-3 py-2">
            {candidates.length === 0 ? (
              <p className="text-ui-label px-2 py-6 text-center text-muted-foreground">
                本章没有可出图的资产。
              </p>
            ) : (
              candidates.map((item) => {
                const Icon = KIND_ICON[item.kind] ?? ImageIcon
                const checked = selected.includes(item.code)
                return (
                  <div
                    key={item.code}
                    className={cn(
                      "flex items-center gap-2.5 rounded-md px-2 py-2 transition-colors",
                      item.promptReady ? "hover:bg-accent/60" : "opacity-60",
                    )}
                  >
                    <Checkbox
                      id={`paid-batch-${item.code}`}
                      checked={checked}
                      disabled={busy || !item.promptReady}
                      onCheckedChange={(value) => toggle(item.code, value === true)}
                    />
                    <label
                      htmlFor={`paid-batch-${item.code}`}
                      className={cn(
                        "flex min-w-0 flex-1 items-center gap-2",
                        item.promptReady ? "cursor-pointer" : "cursor-not-allowed",
                      )}
                    >
                      <Icon className="size-3.5 shrink-0 text-muted-foreground" />
                      <span className="text-ui-label min-w-0 truncate font-medium">{item.name}</span>
                      <span className="text-ui-micro font-mono text-muted-foreground">{item.code}</span>
                      <span className="text-ui-micro text-muted-foreground">{KIND_LABEL[item.kind] ?? item.kind}</span>
                      {item.roleLabel ? <Badge variant="outline" size="sm" className="shrink-0">{item.roleLabel}</Badge> : null}
                    </label>
                    {item.hasImage ? (
                      <Badge variant="secondary" size="sm" className="shrink-0">
                        已有图 · 换版
                      </Badge>
                    ) : null}
                    {item.promptReady ? (
                      <Badge variant="success" size="sm" className="shrink-0">
                        提示词就绪
                      </Badge>
                    ) : (
                      <Badge variant="destructive" size="sm" className="shrink-0">
                        待补提示词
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
            本清单只确认项数与范围：出图单价未接入投影，此处不显示金额。确认后逐项执行，
            失败项单独提示、不整批回滚；执行期间可在任务中心中止。
          </span>
        </div>

        <DialogFooter className="border-t border-border/70 px-5 py-3 sm:justify-between">
          <span className="text-ui-label text-muted-foreground">
            {`已选 ${selected.length} 项`}
            {newCount > 0 ? ` · 首出 ${newCount}` : ""}
            {replaceCount > 0 ? ` · 换版 ${replaceCount}` : ""}
          </span>
          <div className="flex items-center gap-2">
            <Button variant="outline" size="sm" onClick={() => onOpenChange(false)} disabled={busy}>
              取消
            </Button>
            <Button
              size="sm"
              className="gap-1.5"
              disabled={busy || selected.length === 0}
              onClick={() => onConfirm(selected)}
            >
              <Sparkles className="size-3.5" />
              {busy ? "正在执行…" : `确认出图 (${selected.length})`}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
