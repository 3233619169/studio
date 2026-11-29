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
import { restartWarningOf, workerStateLabel } from "@/lib/serviceRestart"

export interface RestartServiceDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  restarting: boolean
  onConfirm: () => void
  target?: "api" | "worker"
  /** 重启中的状态机相位（stopping/starting/…），用于显示进度代替笼统的「正在重启」。 */
  phase?: string
}

export function RestartServiceDialog({
  open,
  onOpenChange,
  restarting,
  onConfirm,
  target = "api",
  phase,
}: RestartServiceDialogProps) {
  const [runningWarning, setRunningWarning] = React.useState<"busy" | "idle">("idle")

  React.useEffect(() => {
    if (!open) return
    let cancelled = false
    api
      .getTasks()
      .then((response) => {
        const blockingTasks = target === "worker"
          ? response.running + Number(response.counts?.submitted || 0)
          : response.running
        if (!cancelled) setRunningWarning(restartWarningOf(blockingTasks))
      })
      .catch(() => {
        if (!cancelled) setRunningWarning("idle")
      })
    return () => {
      cancelled = true
      setRunningWarning("idle")
    }
  }, [open, target])

  const busy = runningWarning === "busy"
  const workerTarget = target === "worker"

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
            <span className="text-ui-title">{workerTarget ? "重启 Worker？" : "重启 API 服务？"}</span>
          </AlertDialogTitle>
          <AlertDialogDescription>
            <span className="text-ui-label">
              {workerTarget
                ? "仅在任务队列为空时允许重启。重启期间新任务提交会暂时失败，API 与页面保持可用。"
                : "重启期间页面会短暂不可用，恢复后自动刷新。worker 中已排队的生成任务会继续执行。"}
            </span>
          </AlertDialogDescription>
        </AlertDialogHeader>
        {busy && (
          <div
            role="alert"
            className="rounded-xl border border-destructive/30 bg-destructive/10 p-3.5 space-y-1 shadow-2xs"
          >
            <p className="text-ui-label font-semibold text-destructive">
              {workerTarget ? "Worker 队列仍有任务" : "正在流式生成的任务会中断"}
            </p>
            <p className="text-ui-label text-muted-foreground">
              {workerTarget ? "请等待排队中和运行中的任务清空后再重启" : "等当前生成完成后再重启更稳妥"}
            </p>
          </div>
        )}
        <AlertDialogFooter className="-mx-6 -mb-6 mt-2 border-t border-border/60 bg-muted/20 px-6 py-3.5 rounded-b-2xl sm:justify-end items-center gap-2">
          <AlertDialogCancel disabled={restarting}>取消</AlertDialogCancel>
          <AlertDialogAction disabled={restarting} onClick={() => onConfirm()} className="shadow-xs">
            {restarting
              ? workerTarget && phase
                ? workerStateLabel(phase) + "…"
                : "正在重启…"
              : workerTarget
                ? "重启 Worker"
                : "重启并刷新"}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
