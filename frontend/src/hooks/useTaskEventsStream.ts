import * as React from "react"

import { subscribeTaskEvents } from "@/api/taskStreamBus"

/**
 * 任务账本事件订阅（替代 2.5s 轮询）。
 *
 * - snapshot：连接建立时的全量任务 + Worker 在线状态，用它补齐初始数据；
 * - task_update：任意任务的状态级变更（status/progress/done/error/cancelled），
 *   调用方按需合并或重新拉一次列表。
 *
 * 这是观察流：断开只是本端停止观察，后台 Worker 里的任务不受影响。
 * 底层连接经 taskStreamBus 引用计数共享：多个页面 / 组件同时订阅同一
 * 作用域时，全应用只维持 1 条全局 SSE（HTTP/1.1 六连接上限不再被挤占）。
 */
export function useTaskEventsStream(options: {
  project?: string
  enabled?: boolean
  onSnapshot?: (data: Record<string, unknown>) => void
  onUpdate?: (data: Record<string, unknown>) => void
}): void {
  const { project, enabled = true, onSnapshot, onUpdate } = options
  const snapshotRef = React.useRef(onSnapshot)
  const updateRef = React.useRef(onUpdate)

  React.useEffect(() => {
    snapshotRef.current = onSnapshot
    updateRef.current = onUpdate
  }, [onSnapshot, onUpdate])

  React.useEffect(() => {
    if (!enabled) return
    const unsubscribe = subscribeTaskEvents({
      project,
      onSnapshot: (data) => snapshotRef.current?.(data),
      onUpdate: (data) => updateRef.current?.(data),
    })
    return unsubscribe
  }, [project, enabled])
}
