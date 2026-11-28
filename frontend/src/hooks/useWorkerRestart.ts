import * as React from "react"
import { toast } from "sonner"

import { api } from "@/api/actions"
import { hasWorkerRestarted } from "@/lib/serviceRestart"

interface UseWorkerRestartOptions {
  pollIntervalMs?: number
  timeoutMs?: number
  onRecovered?: () => void
}

export function useWorkerRestart(options?: UseWorkerRestartOptions) {
  const [confirmOpen, setConfirmOpen] = React.useState(false)
  const [restarting, setRestarting] = React.useState(false)
  const restartingRef = React.useRef(false)
  const mountedRef = React.useRef(true)
  const { pollIntervalMs = 700, timeoutMs = 60_000, onRecovered } = options ?? {}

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
    toast.info("正在重启 Worker，请稍等…")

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
      toast.error(error instanceof Error ? error.message : "Worker 重启请求失败")
      return
    }

    const deadline = Date.now() + timeoutMs
    while (Date.now() < deadline) {
      if (!mountedRef.current) return
      await new Promise((resolve) => window.setTimeout(resolve, pollIntervalMs))
      if (!mountedRef.current) return
      try {
        const health = await api.getSystemHealth()
        if (hasWorkerRestarted(previousWorkerIds, health)) {
          if (!mountedRef.current) return
          toast.success("Worker 已恢复")
          onRecovered?.()
          restartingRef.current = false
          setRestarting(false)
          return
        }
      } catch {
        // API 保持在线，短暂读取失败时继续轮询。
      }
    }

    restartingRef.current = false
    setRestarting(false)
    toast.error(`Worker 未能在 ${Math.round(timeoutMs / 1000)} 秒内恢复，请检查 Worker 日志`)
  }, [onRecovered, pollIntervalMs, timeoutMs])

  return { confirmOpen, setConfirmOpen, requestConfirm, restarting, requestRestart }
}
