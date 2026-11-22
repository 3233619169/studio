import * as React from "react"

import { api } from "@/api/client"
import { hasServiceRecovered } from "@/lib/serviceRestart"
import { toast } from "sonner"

export interface UseServiceRestartOptions {
  /** 传 true 时不自动刷新页面（R3.6，仅旧侧边栏工作台场景使用） */
  hasUnsavedChanges?: boolean
  /** 健康轮询间隔毫秒数，默认 700（沿用抽取源） */
  pollIntervalMs?: number
  /** 等待上限毫秒数，默认 30000（R3.3） */
  timeoutMs?: number
}

export interface UseServiceRestartResult {
  /** 确认弹窗开关状态（由调用方绑定 RestartServiceDialog 的 open） */
  confirmOpen: boolean
  setConfirmOpen: (open: boolean) => void
  /** 打开确认弹窗（等价 setConfirmOpen(true)，restarting 中被忽略） */
  requestConfirm: () => void
  /** R1.3：重启中为 true；期间入口禁用、requestRestart 幂等短路 */
  restarting: boolean
  /** 执行重启（由弹窗确认按钮调用；重复调用直接短路返回） */
  requestRestart: () => Promise<void>
}

const DEFAULT_POLL_INTERVAL_MS = 700
const DEFAULT_TIMEOUT_MS = 30000

/**
 * 重启服务流程的唯一编排点：确认弹窗开关 + 重启执行 + 健康轮询 + 结果提示。
 * 流程自旧侧边栏本地实现原样迁移（探活记录实例标识 → 发起重启 → 700ms 轮询 /
 * 30s 上限 → 恢复刷新或未保存分支 → 超时/拒绝分支），恢复判定收敛到
 * lib 层 hasServiceRecovered；不渲染任何 UI，调用方只做接线。
 */
export function useServiceRestart(options?: UseServiceRestartOptions): UseServiceRestartResult {
  const [confirmOpen, setConfirmOpenState] = React.useState(false)
  const [restarting, setRestarting] = React.useState(false)
  // 幂等与卸载标记用 ref：异步轮询期间读到的是最新值，不受重渲染闭包影响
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
    // 重启中不接受再次打开确认弹窗（R1.3）
    if (restartingRef.current) return
    setConfirmOpenState(true)
  }, [])

  // 解构出的都是原始值：options 对象身份变化但值不变时，requestRestart 不重建
  const {
    hasUnsavedChanges = false,
    pollIntervalMs = DEFAULT_POLL_INTERVAL_MS,
    timeoutMs = DEFAULT_TIMEOUT_MS,
  } = options ?? {}

  const requestRestart = React.useCallback(
    async (): Promise<void> => {
      // 幂等防护：重启中重复触发直接短路（R1.3，不弹第二条提示）
      if (restartingRef.current) return
      restartingRef.current = true
      setRestarting(true)
      setConfirmOpenState(false)
      toast.info("正在重启，请稍等…")

      // 先探一次健康，记录重启前的实例标识；失败静默，仍继续发起重启
      let previousInstance: string | undefined
      try {
        previousInstance = (await api.getSystemHealth()).instance_id
      } catch {
        // 探活失败不阻断重启请求（既有行为）
      }

      try {
        const response = await api.restartStudio()
        previousInstance = response.instance_id || previousInstance
        if (!response.ok && !response.restarting) {
          // 服务端明确拒绝（如已在重启中）：提示原因并退出，不进入轮询（R3.2）
          restartingRef.current = false
          setRestarting(false)
          toast.error(response.error || "重启请求失败")
          return
        }
      } catch {
        // 重启会掐断连接，响应可能到不了前端：不当作失败，继续轮询（R3.7）
      }

      // 轮询健康检查，直到恢复或达到等待上限（R3.3）
      const deadline = Date.now() + timeoutMs
      while (Date.now() < deadline) {
        // 组件已卸载：静默退出，不再触碰状态与提示
        if (!mountedRef.current) return
        await new Promise((resolve) => window.setTimeout(resolve, pollIntervalMs))
        if (!mountedRef.current) return
        try {
          const health = await api.getSystemHealth()
          if (hasServiceRecovered(previousInstance, health)) {
            if (!mountedRef.current) return
            if (hasUnsavedChanges) {
              // 有未保存草稿：不自动刷新，提示保存后手动刷新（R3.6）
              restartingRef.current = false
              setRestarting(false)
              toast.info("服务已重启；本页有未保存内容，已停止自动刷新，保存后再手动刷新")
              return
            }
            toast.success("重启完成")
            window.location.reload()
            return
          }
        } catch {
          // 服务重启窗口期探活短暂失败属预期，继续下一轮
        }
      }

      // 等待上限内未恢复：提示去启动窗口查看，退出重启中状态（R3.5）
      restartingRef.current = false
      setRestarting(false)
      toast.error(`工作台服务未能在 ${timeoutMs / 1000} 秒内恢复，请检查启动窗口`)
    },

    [hasUnsavedChanges, pollIntervalMs, timeoutMs],
  )

  return { confirmOpen, setConfirmOpen, requestConfirm, restarting, requestRestart }
}