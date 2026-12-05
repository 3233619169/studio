import * as React from "react"
import { toast } from "@/components/ui/sonner"

import { api } from "@/api/actions"
import { hasWorkerRestarted, type WorkerState, workerStateLabel } from "@/lib/serviceRestart"

interface UseWorkerRestartOptions {
  pollIntervalMs?: number
  timeoutMs?: number
  onRecovered?: () => void
}

/**
 * Worker 重启的状态机客户端。
 *
 * 判据不再只看心跳（15s 窗口会把 starting 误报成成功），而是跟监督器的
 * worker_state：stopping → starting → running。超时上限 120s，覆盖
 * 「排空 10s + 强杀 3s + 启动 + 首跳心跳」的最坏路径。
 */
export function useWorkerRestart(options?: UseWorkerRestartOptions) {
  const [confirmOpen, setConfirmOpen] = React.useState(false)
  const [restarting, setRestarting] = React.useState(false)
  const [phase, setPhase] = React.useState<WorkerState | undefined>(undefined)
  const restartingRef = React.useRef(false)
  const mountedRef = React.useRef(true)
  const {
    pollIntervalMs = 700,
    timeoutMs = 120_000,
    onRecovered,
  } = options ?? {}

  React.useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  const requestConfirm = React.useCallback(() => {
    if (restartingRef.current) return
    setConfirmOpen(true)
  }, [])

  const requestRestart = React.useCallback(async () => {
    if (restartingRef.current) return
    restartingRef.current = true
    setRestarting(true)
    setConfirmOpen(false)
    setPhase("stopping")
    toast.info("正在优雅重启 Worker：停止领取新任务 → 排空 → 新进程补位…")

    let previousWorkerIds: string[] = []
    try {
      previousWorkerIds = (await api.getSystemHealth()).worker_ids ?? []
    } catch {
      // 健康检查失败不阻断重启请求。
    }

    try {
      const response = await api.restartWorker()
      if (!response.ok || !response.restarting) {
        throw new Error(response.message || "Worker 重启请求失败")
      }
    } catch (error) {
      restartingRef.current = false
      setRestarting(false)
      setPhase(undefined)
      toast.error(error instanceof Error ? error.message : "Worker 重启请求失败")
      return
    }

    const deadline = Date.now() + timeoutMs
    let announcedStarting = false
    let latestPhase: WorkerState | undefined = "stopping"
    while (Date.now() < deadline) {
      if (!mountedRef.current) return
      await new Promise((resolve) => window.setTimeout(resolve, pollIntervalMs))
      if (!mountedRef.current) return
      try {
        const health = await api.getSystemHealth()
        const state = (health.worker_state as WorkerState | undefined) ?? undefined
        if (state) {
          latestPhase = state
          if (mountedRef.current) setPhase(state)
        }
        if (state === "starting" && !announcedStarting) {
          announcedStarting = true
          toast.info("旧 Worker 已退出，新进程启动中…")
        }
        if (hasWorkerRestarted(previousWorkerIds, health)) {
          if (!mountedRef.current) return
          toast.success("Worker 已恢复")
          onRecovered?.()
          restartingRef.current = false
          setRestarting(false)
          setPhase("running")
          return
        }
      } catch {
        // API 保持在线，短暂读取失败时继续轮询。
      }
    }

    restartingRef.current = false
    setRestarting(false)
    toast.error(
      `Worker 未能在 ${Math.round(timeoutMs / 1000)} 秒内恢复（当前：${workerStateLabel(latestPhase)}）。` +
        "详情见 .studio/worker.log 与 .studio/supervisor.status.json",
    )
  }, [onRecovered, pollIntervalMs, timeoutMs])

  return { confirmOpen, setConfirmOpen, requestConfirm, requestRestart, restarting, phase }
}
