import * as React from "react"

import { api } from "@/api/actions"
import { hasServiceRecovered } from "@/lib/serviceRestart"
import { toast } from "@/components/ui/sonner"

export interface UseServiceRestartOptions {
  /** 健康轮询间隔毫秒数 */
  pollIntervalMs?: number
  /** 等待恢复的上限毫秒数 */
  timeoutMs?: number
}

export interface UseServiceRestartResult {
  confirmOpen: boolean
  setConfirmOpen: (open: boolean) => void
  requestConfirm: () => void
  restarting: boolean
  requestRestart: () => Promise<void>
}

const DEFAULT_POLL_INTERVAL_MS = 700
const DEFAULT_TIMEOUT_MS = 30000

/**
 * 重启 API 的唯一编排点：确认弹窗 + 发起退出 + 健康轮询 + 恢复刷新。
 * 后端退出窗口内的连接拒绝是预期行为，轮询继续直到实例标识变化。
 */
export function useServiceRestart(options?: UseServiceRestartOptions): UseServiceRestartResult {
  const [confirmOpen, setConfirmOpenState] = React.useState(false)
  const [restarting, setRestarting] = React.useState(false)
  const restartingRef = React.useRef(false)
  const mountedRef = React.useRef(true)

  React.useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  const setConfirmOpen = React.useCallback((open: boolean) => {
    setConfirmOpenState(open)
  }, [])

  const requestConfirm = React.useCallback(() => {
    if (restartingRef.current) return
    setConfirmOpenState(true)
  }, [])

  const { pollIntervalMs = DEFAULT_POLL_INTERVAL_MS, timeoutMs = DEFAULT_TIMEOUT_MS } =
    options ?? {}

  const requestRestart = React.useCallback(async (): Promise<void> => {
    if (restartingRef.current) return
    restartingRef.current = true
    setRestarting(true)
    setConfirmOpenState(false)
    toast.info("正在重启 API 服务，请稍等…")

    let previousInstance: string | undefined
    try {
      previousInstance = (await api.getSystemHealth()).instance_id
    } catch {
      // 探活失败不阻断重启请求
    }

    try {
      const response = await api.restartService()
      previousInstance = response.instance_id || previousInstance
      if (!response.ok && !response.restarting) {
        restartingRef.current = false
        setRestarting(false)
        toast.error(response.message || "重启请求失败")
        return
      }
    } catch {
      // 进程退出会掐断响应，不当作失败，继续轮询
    }

    const deadline = Date.now() + timeoutMs
    while (Date.now() < deadline) {
      if (!mountedRef.current) return
      await new Promise((resolve) => window.setTimeout(resolve, pollIntervalMs))
      if (!mountedRef.current) return
      try {
        const health = await api.getSystemHealth()
        if (hasServiceRecovered(previousInstance, health)) {
          if (!mountedRef.current) return
          toast.success("API 服务已恢复")
          window.location.reload()
          return
        }
      } catch {
        // 重启窗口期的短暂失败属预期
      }
    }

    restartingRef.current = false
    setRestarting(false)
    toast.error(`API 服务未能在 ${Math.round(timeoutMs / 1000)} 秒内恢复，请检查启动窗口`)
  }, [pollIntervalMs, timeoutMs])

  return { confirmOpen, setConfirmOpen, requestConfirm, restarting, requestRestart }
}
