/**
 * 全局任务事件多路复用总线（Step 9）。
 *
 * 背景：HTTP/1.1 下浏览器对同源最多 6 条并发连接。批量生图过去为每个任务
 * 单开一条 per-job SSE，N 张图直接撞穿上限，引发连接饥饿、排队看门狗误报、
 * 取消接口被阻塞。行业通行解法（含本仓库全局观察流自身）是**单条全局观察流
 * 多路复用**：同一作用域无论多少组件订阅，全应用至多维持 1 条
 * `connectGlobalTaskSse` 长连接，引用计数共享，最后一个订阅者离开才关闭。
 *
 * `waitForJobsViaTaskBus` 在共享总线之上等一批任务的终态：订阅生效后立即
 * 并发拉一次台账做初始对账（防任务在订阅生效前已极快完成），零额外 SSE
 * 连接开销。
 */

import { api } from "@/api/actions"
import { connectGlobalTaskSse } from "@/api/streaming"

type TaskEventListener = (event: string, data: Record<string, unknown>) => void

interface BusScope {
  listeners: Set<TaskEventListener>
  controller: AbortController | null
  /** 最近一次 snapshot：迟到的订阅者靠它补初始状态 */
  lastSnapshot: Record<string, unknown> | null
}

/** (project || "") 作用域 → 共享连接状态；"" 表示全部剧目 */
const scopes = new Map<string, BusScope>()

function scopeKeyOf(project?: string): string {
  return (project ?? "").trim()
}

/**
 * 订阅全局任务事件流（引用计数共享）。
 *
 * - 同一 `(project || "")` 作用域的全部订阅者复用同一条 SSE 长连接；
 * - 最后一个订阅者取消订阅时立即 abort 连接并释放作用域槽位；
 * - 新订阅者加入时若已有缓存快照，微任务投递一次（避免错失初始状态）。
 *
 * 返回取消订阅函数；重复调用无害。
 */
export function subscribeTaskEvents(options: {
  project?: string
  onSnapshot?: (data: Record<string, unknown>) => void
  onUpdate?: (data: Record<string, unknown>) => void
}): () => void {
  const key = scopeKeyOf(options.project)
  let scope = scopes.get(key)
  if (!scope) {
    scope = { listeners: new Set(), controller: null, lastSnapshot: null }
    scopes.set(key, scope)
  }
  const currentScope = scope

  const listener: TaskEventListener = (event, data) => {
    if (event === "snapshot") {
      currentScope.lastSnapshot = data
      options.onSnapshot?.(data)
    } else if (event === "task_update") {
      options.onUpdate?.(data)
    }
  }
  currentScope.listeners.add(listener)

  if (!currentScope.controller) {
    const controller = new AbortController()
    currentScope.controller = controller
    void connectGlobalTaskSse(
      options.project?.trim() || undefined,
      (event, data) => {
        for (const item of currentScope.listeners) item(event, data)
      },
      { signal: controller.signal },
    )
      .catch(() => {
        // 连接失败不阻塞页面：低频对账轮询仍在；下一个订阅者会重建连接
      })
      .finally(() => {
        // 连接自行结束（如 4xx 停流）：清掉槽位，后续订阅者可重建
        if (currentScope.controller === controller) currentScope.controller = null
      })
  } else if (currentScope.lastSnapshot && options.onSnapshot) {
    // 迟到的订阅者也要拿到初始状态：微任务投递一次最近缓存的快照
    const snapshot = currentScope.lastSnapshot
    Promise.resolve().then(() => {
      if (currentScope.listeners.has(listener)) options.onSnapshot?.(snapshot)
    })
  }

  return () => {
    currentScope.listeners.delete(listener)
    if (currentScope.listeners.size === 0) {
      // 最后一个订阅者离开：立即关闭连接并释放作用域
      currentScope.controller?.abort()
      scopes.delete(key)
    }
  }
}

/** 共享总线等待的终态（对齐 StudioTaskStatus 的 done / error / cancelled） */
export type TerminalJobStatus = "done" | "error" | "cancelled"

/** task_update 帧的状态归一：event 是 job_events 事件名，status 是账本任务状态 */
function terminalStatusOfFrame(data: Record<string, unknown>): TerminalJobStatus | null {
  const event = typeof data.event === "string" ? data.event : ""
  const status = typeof data.status === "string" ? data.status : ""
  if (event === "done" || status === "done") return "done"
  if (event === "error" || status === "failed") return "error"
  if (event === "cancelled" || status === "cancelled") return "cancelled"
  return null
}

function terminalStatusOfTask(status: string): TerminalJobStatus | null {
  if (status === "done") return "done"
  if (status === "error") return "error"
  if (status === "cancelled") return "cancelled"
  return null
}

/**
 * 通过共享任务总线等待一批任务终态。
 *
 * - 只开 **1 条**共享 SSE（经由 subscribeTaskEvents），10 个任务同时等待也不
 *   新增任何 TCP 连接；
 * - 订阅建立后立即并发拉一次台账做初始兜底对账（任务可能在订阅生效前就完成）；
 * - 支持 AbortSignal 与超时；期满 / 中止时以已收集到的部分结果收尾。
 */
export async function waitForJobsViaTaskBus(
  jobIds: string[],
  options: {
    project?: string
    signal?: AbortSignal
    timeoutMs?: number
  } = {},
): Promise<Record<string, TerminalJobStatus>> {
  const ids = Array.from(
    new Set(jobIds.map((id) => String(id || "").trim()).filter(Boolean)),
  )
  const settled: Record<string, TerminalJobStatus> = {}
  if (ids.length === 0) return settled

  let unsubscribe: (() => void) | null = null
  let timeoutTimer: ReturnType<typeof setTimeout> | undefined
  let finished = false
  const outerSignal = options.signal

  const cleanup = () => {
    finished = true
    if (timeoutTimer !== undefined) {
      clearTimeout(timeoutTimer)
      timeoutTimer = undefined
    }
    unsubscribe?.()
    unsubscribe = null
    outerSignal?.removeEventListener("abort", onOuterAbort)
    controller.signal.removeEventListener("abort", onLocalAbort)
  }

  const controller = new AbortController()
  const onOuterAbort = () => controller.abort()
  outerSignal?.addEventListener("abort", onOuterAbort, { once: true })

  let resolvePromise!: (value: Record<string, TerminalJobStatus>) => void
  const promise = new Promise<Record<string, TerminalJobStatus>>((resolve) => {
    resolvePromise = resolve
  })

  const onLocalAbort = () => {
    if (finished) return
    cleanup()
    resolvePromise(settled)
  }
  controller.signal.addEventListener("abort", onLocalAbort, { once: true })

  const markSettled = (jobId: string, status: TerminalJobStatus): boolean => {
    if (!ids.includes(jobId) || settled[jobId]) return false
    settled[jobId] = status
    return true
  }

  const finishIfReady = () => {
    if (finished) return
    if (ids.every((id) => settled[id] !== undefined)) {
      cleanup()
      resolvePromise(settled)
    }
  }

  timeoutTimer = setTimeout(() => {
    if (finished) return
    cleanup()
    resolvePromise(settled)
  }, options.timeoutMs ?? 5 * 60 * 1000)

  unsubscribe = subscribeTaskEvents({
    project: options.project,
    onUpdate: (data) => {
      if (finished) return
      const jobId = typeof data.job_id === "string" ? data.job_id.trim() : ""
      if (!jobId) return
      const status = terminalStatusOfFrame(data)
      if (status && markSettled(jobId, status)) finishIfReady()
    },
  })

  // 初始兜底对账：订阅生效前任务可能已经极快完成，事件帧永远不会再补
  try {
    const list = options.project?.trim()
      ? await api.getTasksForProject(options.project, controller.signal)
      : await api.getTasks(undefined, controller.signal)
    for (const task of list.tasks ?? []) {
      const id = String(task.id || "").trim()
      const status = terminalStatusOfTask(task.status)
      if (status && markSettled(id, status)) continue
    }
    finishIfReady()
  } catch {
    // 初始对账失败不致命：事件流与超时兜底仍在
  }

  return promise
}
