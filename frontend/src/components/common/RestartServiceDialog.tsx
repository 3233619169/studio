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
import { api } from "@/api/client"
import { restartWarningOf } from "@/lib/serviceRestart"

export interface RestartServiceDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** 重启中：弹窗不可关闭（点遮罩/取消均无效），按钮显示进行中 */
  restarting: boolean
  /** R2.4：确认回调——调用方绑定 useServiceRestart().requestRestart */
  onConfirm: () => void
  /** R3.6：true 时确认按钮文案为「重启但不刷新」，描述补未保存提示（仅旧侧边栏传） */
  hasUnsavedChanges?: boolean
}

/**
 * 重启服务的共享确认弹窗（旧侧边栏与 oneclick 顶栏共用）。
 *
 * 打开瞬间自查一次任务台账（running 计数）：有进行中的生成任务时追加强警告
 * 「正在生成的任务会中断」，但确认按钮保持可用——警告不拦截（R2.2–R2.4）。
 * 只做确认弹窗渲染与任务自查，不执行重启动作（确认回调交给调用方）。
 */
export function RestartServiceDialog({
  open,
  onOpenChange,
  restarting,
  onConfirm,
  hasUnsavedChanges = false,
}: RestartServiceDialogProps) {
  const [runningWarning, setRunningWarning] = React.useState<"busy" | "idle">("idle")

  // 弹窗打开瞬间自查一次任务台账；关闭（open 变 false）时经 cleanup 丢弃结果，
  // 再次打开重新自查（不缓存陈旧状态）。判定或请求失败静默按 "idle" 处理，不阻塞确认（R2.3）。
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
      // 关闭即丢弃本次自查结果，避免下次打开闪现陈旧判定
      setRunningWarning("idle")
    }
  }, [open])

  const busy = runningWarning === "busy"

  return (
    <AlertDialog
      open={open}
      onOpenChange={(nextOpen) => {
        // 重启中不可关闭：点遮罩 / Esc / 取消都无效（沿用抽取源守卫）
        if (restarting) return
        onOpenChange(nextOpen)
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader className="pb-1">
          <AlertDialogTitle>
            <span className="text-ui-title">重启服务？</span>
          </AlertDialogTitle>
          <AlertDialogDescription>
            <span className="text-ui-label">
              重启期间界面会短暂不可用，恢复后自动刷新页面。
              {hasUnsavedChanges
                ? "当前有未保存草稿：重启完成后本页不会自动刷新，请先保存再手动刷新。"
                : busy
                  ? null
                  : "未保存内容不会自动保存。"}
            </span>
          </AlertDialogDescription>
        </AlertDialogHeader>
        {busy && (
          <div
            role="alert"
            className="rounded-xl border border-destructive/30 bg-destructive/10 p-3.5 space-y-1 shadow-2xs"
          >
            <p className="text-ui-label font-semibold text-destructive">
              正在生成的任务会中断
            </p>
            <p className="text-ui-label text-muted-foreground">等任务完成后再重启更稳妥</p>
          </div>
        )}
        <AlertDialogFooter className="-mx-6 -mb-6 mt-2 border-t border-border/60 bg-muted/20 px-6 py-3.5 rounded-b-2xl sm:justify-end items-center gap-2">
          <AlertDialogCancel disabled={restarting}>取消</AlertDialogCancel>
          <AlertDialogAction disabled={restarting} onClick={() => onConfirm()} className="shadow-xs">
            {restarting ? "正在重启…" : hasUnsavedChanges ? "重启但不刷新" : "重启并刷新"}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}