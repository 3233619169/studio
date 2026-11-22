import * as React from "react"

import type { SceneGateReport } from "@/api/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

export interface SceneConfirmDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  ep: number | null
  report: SceneGateReport | null
  confirmDisabled?: boolean
  onConfirm: () => void
}

/**
 * 诊断按级别分成两类：FAIL 决定能不能往下走，其余一律按提示画。
 * 判定放在这里而不是散在组件里，是为了让「什么算拦下」只有一处口径。
 */
export function splitSceneDiagnostics(report: SceneGateReport | null): {
  fails: SceneGateReport["diagnostics"]
  warns: SceneGateReport["diagnostics"]
  blocked: boolean
} {
  const all = report?.diagnostics ?? []
  const fails = all.filter((d) => d.level === "FAIL")
  const warns = all.filter((d) => d.level !== "FAIL")
  return { fails, warns, blocked: fails.length > 0 }
}

/** 供表格渲染的行数据：缺值摆占位符，绝不补造地点或时段。 */
export function sceneRows(report: SceneGateReport | null): Array<{
  index: number
  place: string
  time: string
  inout: string
  actions: number
  dialogues: number
}> {
  return (report?.scenes ?? []).map((scene) => ({
    index: scene.index,
    place: scene.place || "（缺地点）",
    time: scene.time || "（缺时段）",
    inout: scene.inout || "（缺内外）",
    actions: scene.actions,
    dialogues: scene.dialogues,
  }))
}

/** 三处文案：标题带集号；有 FAIL 时点明「先改剧本」，没有 FAIL 才谈确认。 */
export function sceneConfirmCopy(
  ep: number | null,
  blocked: boolean,
): { title: string; cancel: string; confirm: string } {
  return {
    title: ep
      ? (blocked ? `第 ${ep} 集的分场需要先改剧本` : `确认第 ${ep} 集的分场`)
      : (blocked ? "分场检查" : "确认分场"),
    cancel: blocked ? "回去改剧本" : "先不拆",
    confirm: "确认分场，拆镜头",
  }
}

/**
 * 分场确认（定稿 → 逐镜之间的确认点）。
 *
 * 只摆后端算出来的事实：第几场、地点、时段、内外、动作数、台词数，以及轻门禁的
 * 提示。**不在这里评价剧本**，也不让用户改数据——改剧本回剧本面板，
 * 这里只回答一个问题：「就按这几场去拆镜头吗？」
 */
export function SceneConfirmDialog({
  open,
  onOpenChange,
  ep,
  report,
  confirmDisabled = false,
  onConfirm,
}: SceneConfirmDialogProps) {
  const { fails, warns, blocked } = splitSceneDiagnostics(report)
  const rows = sceneRows(report)
  const copy = sceneConfirmCopy(ep, blocked)
  // 优选后端归并后的摘要：一条根因（如整集缺时段）只占一行，不再刷屏
  const warnLines = (report?.diagnostics_summary ?? [])
    .filter((d) => d.level !== "FAIL")
    .map((d, i) => ({ key: d.code + String(i), message: d.message }))
  const warnRows = warnLines.length > 0
    ? warnLines
    : warns.map((d, i) => ({ key: d.code + String(i), message: d.message }))

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogHeader className="pb-1">
          <DialogTitle className="text-ui-title">{copy.title}</DialogTitle>
          <DialogDescription className="text-ui-label mt-1">
            {blocked
              ? "结构性 FAIL 必须先改定稿（缺地点、空场、钩子后有内容）；WARN 只是提示，不拦。改完再拆镜头。"
              : "拆镜头会按下面这几场逐个切。场次或地点不对，现在改剧本最省事。"}
          </DialogDescription>
        </DialogHeader>

        <div className="rounded-xl border border-border/60 bg-muted/20 shadow-2xs">
          <div className="flex items-center justify-between border-b border-border/60 px-3 py-2">
            <span className="text-ui-label text-muted-foreground tabular-nums">
              共 {rows.length} 场
            </span>
            {report?.source ? (
              <span className="font-mono text-ui-micro text-muted-foreground">{report.source}</span>
            ) : null}
          </div>
          <div className="max-h-64 overflow-auto">
            <table className="w-full text-ui-label">
              <thead className="sticky top-0 bg-muted/60 backdrop-blur">
                <tr className="text-muted-foreground">
                  <th className="w-10 px-2 py-1 text-left font-medium">场</th>
                  <th className="px-2 py-1 text-left font-medium">地点</th>
                  <th className="w-16 px-2 py-1 text-left font-medium">时段</th>
                  <th className="w-10 px-2 py-1 text-left font-medium">内外</th>
                  <th className="w-14 px-2 py-1 text-right font-medium">动作</th>
                  <th className="w-14 px-2 py-1 text-right font-medium">台词</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.index} className="border-t border-border/40">
                    <td className="px-2 py-1 font-mono tabular-nums">{row.index}</td>
                    <td className="max-w-0 truncate px-2 py-1" title={row.place}>
                      {row.place}
                    </td>
                    <td className="px-2 py-1">{row.time}</td>
                    <td className="px-2 py-1">{row.inout}</td>
                    <td className="px-2 py-1 text-right font-mono tabular-nums">{row.actions}</td>
                    <td className="px-2 py-1 text-right font-mono tabular-nums">{row.dialogues}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        {report && (fails.length > 0 || warnRows.length > 0) ? (
          <div className="space-y-1.5">
            {fails.map((d) => (
              <div key={d.code + String(d.scene)} className="text-ui-label text-destructive">
                <Badge variant="destructive" size="sm" className="mr-1.5 font-mono">
                  FAIL
                </Badge>
                {d.message}
                {d.hint ? <span className="text-muted-foreground">（{d.hint}）</span> : null}
              </div>
            ))}
            {warnRows.map((d) => (
              <div key={d.key} className="text-ui-label text-muted-foreground">
                <Badge variant="outline" size="sm" className="mr-1.5 font-mono">
                  WARN
                </Badge>
                {d.message}
              </div>
            ))}
          </div>
        ) : (
          <p className="text-ui-label text-muted-foreground">分场结构没问题。</p>
        )}

        <DialogFooter className="-mx-6 -mb-6 mt-2 items-center gap-2 rounded-b-2xl border-t border-border/60 bg-muted/20 px-6 py-3.5 sm:justify-end">
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            {copy.cancel}
          </Button>
          <Button onClick={onConfirm} disabled={blocked || confirmDisabled} className="shadow-xs">
            {copy.confirm}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
