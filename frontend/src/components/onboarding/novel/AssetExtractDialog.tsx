import * as React from "react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Progress } from "@/components/ui/progress"
import { Spinner } from "@/components/ui/spinner"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { StylePickerRow } from "@/components/onboarding/novel/StylePickerRow"

export interface AssetExtractDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** 可提取的集（已有正式剧本 + 清单未锁定） */
  episodes: readonly number[]
  /** 已经有清单条目的集：默认不勾，避免重复扣费 */
  extracted: Readonly<Record<number, boolean>>
  /** 正在提取时禁止再次确认 */
  running: boolean
  onConfirm: (eps: number[]) => void
  onStop: () => void
  /** 画风卡行：标签（stylePickerLabel 产物）与打开选择弹窗 */
  styleLabel: string
  onOpenStylePicker: () => void
  /** 画风是否已选：没选就不许提取，避免拿到一套与最终画风不符的设定 */
  styleReady: boolean
}

/**
 * 资产提取的范围确认弹窗。
 *
 * 只负责「选哪些集、确认提取」，不承载清单管理与锁定；提取进度显示在
 * 剧本管理卡的运行记录里，因此确认后立即关闭。
 * 页头带画风卡行：画风从「提取资产提示词」这一步起才被消费，入口就挂在这里。
 */
export function AssetExtractDialog({
  open,
  onOpenChange,
  episodes,
  extracted,
  running,
  onConfirm,
  onStop,
  styleLabel,
  onOpenStylePicker,
  styleReady,
}: AssetExtractDialogProps) {
  const unextracted = episodes.filter((ep) => extracted[ep] !== true)
  const [selected, setSelected] = React.useState<string[]>(() =>
    (unextracted.length > 0 ? unextracted : episodes).map((ep) => String(ep)),
  )

  const selectedEps = selected.map((value) => Number(value)).filter((ep) => Number.isFinite(ep))

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogHeader className="pb-1">
          <DialogTitle>
            <span className="text-ui-title">提取资产</span>
          </DialogTitle>
          <DialogDescription>
            <span className="text-ui-label">
              提取只生成/更新资产清单，不锁定、不出图。每集约 1~3 次模型调用。
            </span>
          </DialogDescription>
        </DialogHeader>

        <StylePickerRow
          label={styleLabel}
          disabled={running}
          onOpenPicker={onOpenStylePicker}
        />

        {styleReady ? null : (
          <p className="text-ui-label text-destructive">
            先选一张画风卡再提取：服装材质、场景质感、道具细节都由画风决定。
          </p>
        )}

        {running ? (
          <div className="rounded-xl border border-primary/25 bg-primary/5 p-4 space-y-2.5 shadow-2xs">
            <div className="flex items-center justify-between text-ui-body font-medium">
              <span className="flex items-center gap-2">
                <Spinner className="size-4 text-primary" />
                <span>正在提取资产清单…</span>
              </span>
              <Badge variant="outline" className="animate-pulse">实时提取中</Badge>
            </div>
            <p className="text-ui-label text-muted-foreground">
              AI 正在深入解析剧本，提炼角色（外貌特征、服制）、场景空间结构与关键实物道具。提取完成后将自动合并。
            </p>
            <Progress className="h-1.5 animate-pulse" value={100} />
          </div>
        ) : null}

        {episodes.length === 0 ? (
          <p className="text-ui-label text-muted-foreground">
            没有可提取的集：先写剧本。
          </p>
        ) : (
          <ToggleGroup
            type="multiple"
            value={selected}
            disabled={running}
            onValueChange={setSelected}
            className="flex max-h-64 min-h-0 flex-col items-stretch gap-2 overflow-y-auto pr-1"
          >
            {episodes.map((ep) => {
              const had = extracted[ep] === true
              return (
                <ToggleGroupItem
                  key={ep}
                  value={String(ep)}
                  disabled={running}
                  className="border-border/70 flex w-full items-center justify-between gap-2 rounded-xl border p-3 shadow-2xs transition-all hover:border-border"
                >
                  <span className="text-ui-body font-medium">{`第 ${ep} 集`}</span>
                  <Badge variant={had ? "destructive" : "muted"} size="sm">
                    {had ? "已提取，会覆盖" : "未提取"}
                  </Badge>
                </ToggleGroupItem>
              )
            })}
          </ToggleGroup>
        )}

        <DialogFooter className="-mx-6 -mb-6 mt-3 border-t border-border/60 bg-muted/20 px-6 py-3.5 rounded-b-2xl sm:justify-end items-center gap-2">
          {running ? (
            <Button variant="outline" onClick={onStop} className="gap-1.5 shadow-2xs">
              <Spinner />
              停止提取
            </Button>
          ) : null}
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            {running ? "后台进行" : "取消"}
          </Button>
          <Button
            disabled={running || selectedEps.length === 0 || !styleReady}
            onClick={() => {
              onConfirm(selectedEps)
            }}
            title={styleReady ? undefined : "先选一张画风卡"}
            className="gap-1.5 shadow-xs"
          >
            {running ? (
              <>
                <Spinner className="mr-1.5 size-3.5" />
                正在提取…
              </>
            ) : (
              `开始提取（${selectedEps.length} 集）`
            )}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}