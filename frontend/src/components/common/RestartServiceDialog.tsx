import * as React from "react"

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { api } from "@/api/actions"
import { restartWarningOf } from "@/lib/serviceRestart"

export interface RestartServiceDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  restarting: boolean
  onConfirm: () => void
}

/**
 * 重启 API 的确认弹窗。
 *
 * 打开时自查一次任务台账：有运行中的 LLM 流时提示会中断；worker 中已排队的
 * 生成任务不在 API 进程内，重启不会取消它们。
 */
export function RestartServiceDialog({
  open,
  onOpenChange,
  restarting,
  onConfirm,
}: RestartServiceDialogProps) {
  const [runningWarning, setRunningWarning] = React.useState<"busy" | "idle">("idle")

  React.useEffect(() => {
    if (!open) return
    let cancelled = false
    api
      .getTasks()
      .then((response) => {
        if (!cancelled) setRunningWarning(restartWarningOf(response.running))
      })
      .catch(() => {
        if (!cancelled) setRunningWarning("idle")
      })
    return () => {
      cancelled = true
      setRunningWarning("idle")
    }
  }, [open])

  const busy = runningWarning === "busy"

  return (
    <AlertDialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (restarting) return
        onOpenChange(nextOpen)
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader className="pb-1">
          <AlertDialogTitle>
            <span className="text-ui-title">重启 API 服务？</span>
          </AlertDialogTitle>
          <AlertDialogDescription>
            <span className="text-ui-label">
              重启期间页面会短暂不可用，恢复后自动刷新。worker 中已排队的生成任务会继续执行。
            </span>
          </AlertDialogDescription>
        </AlertDialogHeader>
        {busy && (
          <div
            role="alert"
            className="rounded-xl border border-destructive/30 bg-destructive/10 p-3.5 space-y-1 shadow-2xs"
          >
            <p className="text-ui-label font-semibold text-destructive">
              正在流式生成的任务会中断
            </p>
            <p className="text-ui-label text-muted-foreground">等当前生成完成后再重启更稳妥</p>
          </div>
        )}
        <AlertDialogFooter className="-mx-6 -mb-6 mt-2 border-t border-border/60 bg-muted/20 px-6 py-3.5 rounded-b-2xl sm:justify-end items-center gap-2">
          <AlertDialogCancel disabled={restarting}>取消</AlertDialogCancel>
          <AlertDialogAction disabled={restarting} onClick={() => onConfirm()} className="shadow-xs">
            {restarting ? "正在重启…" : "重启并刷新"}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
