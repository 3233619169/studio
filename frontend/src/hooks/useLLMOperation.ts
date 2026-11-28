import * as React from "react"
import type { LLMRequestOptions } from "@/api/streaming"
import { isAbortError } from "@/api/http"
import { LLMRequestCancelledError, type IdleAbandonPhase } from "@/api/llmCancellation"
import { studioApi, studioData } from "@/api/studioClient"

export type LLMOperationStatus = "idle" | "running" | "cancelling" | "cancelled" | "unconfirmed"

type ActiveOperation = {
  requestId: string
  project: string
  controller: AbortController
  cancelRequested: boolean
  cancelConfirmed: boolean
  cancelUnconfirmed: boolean
  /**
   * durable 提交回传的真实 job_id（去重复用附着到旧任务时就是旧任务的 id）。
   * 「停止」优先直调 /api/tasks/{job_id}/cancel——/llm/cancel 按 request_id 反查，
   * 对 reused 附着的任务找不到原始请求，取消会落空。
   */
  jobId: string
  /** 空闲超时放弃等待时，服务端取消通知走到了哪一步（只影响文案，不改变已放弃的事实） */
  idleAbandon: IdleAbandonPhase
  /** 本次请求的起点（毫秒时间戳）：用于判定这把锁是不是已经卡死失效 */
  startedAt: number
}

/** 失效锁阈值：超过这个时长还没收尾的 operation 视为卡死，允许新请求接管 */
const DEFAULT_STALE_MS = 15 * 60 * 1000

/**
 * 判定一把锁是否已失效、可被新请求接管：
 * - controller 已经 abort（本地已停止等待，旧请求不会再回来收尾）；
 * - 或这把锁已经活了超过 staleMs（典型：上一次 SSE 等不到结算帧，run 的 finally 永远跑不到）。
 *
 * 其余情况一律算「真的还在跑」——互斥保护靠它保住，绝不放开成可并发。
 */
export function isStaleLock(
  operation: Pick<ActiveOperation, "controller" | "startedAt">,
  staleMs: number,
  now = Date.now(),
): boolean {
  return operation.controller.signal.aborted || now - operation.startedAt >= staleMs
}

/**
 * 请求 ID 生成：`crypto.randomUUID` 只在安全上下文（https / localhost）可用，
 * 经局域网 IP + http 访问时直接调用会在每次请求起点抛 TypeError。
 * 退化路径用 getRandomValues 拼出同样形状的 v4 UUID；再不行才用时间戳兜底。
 */
function createRequestId(): string {
  const cryptoRef = globalThis.crypto
  if (cryptoRef && typeof cryptoRef.randomUUID === "function") return cryptoRef.randomUUID()
  if (cryptoRef && typeof cryptoRef.getRandomValues === "function") {
    const bytes = cryptoRef.getRandomValues(new Uint8Array(16))
    bytes[6] = (bytes[6] & 0x0f) | 0x40
    bytes[8] = (bytes[8] & 0x3f) | 0x80
    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0"))
    return [
      hex.slice(0, 4).join(""),
      hex.slice(4, 6).join(""),
      hex.slice(6, 8).join(""),
      hex.slice(8, 10).join(""),
      hex.slice(10, 16).join(""),
    ].join("-")
  }
  return `req-${Date.now().toString(16)}-${Math.random().toString(16).slice(2, 10)}`
}

/**
 * 状态条文案（纯函数，便于单测）：只陈述**已经确定**的事实。
 *
 * 空闲超时这条路径上，我们最多只能说「已通知服务端停止这次生成」——
 * 只有接口回了 accepted 才补一句「服务端已受理」，绝不把「已发出」说成「已取消成功」。
 */
export function llmOperationStatusText(
  status: LLMOperationStatus,
  idleAbandon: IdleAbandonPhase = "none",
): string {
  if (status === "cancelling") return "正在向服务端发送取消信号…"
  if (status === "cancelled") return "请求已取消。已写入结果与已产生费用不会回滚。"
  if (status !== "unconfirmed") return ""
  switch (idleAbandon) {
    case "accepted":
      return "已通知服务端停止这次生成，服务端已受理。"
    case "not_accepted":
      return "已通知服务端停止这次生成，但服务端没能中途停止。"
    case "failed":
      return "已停止等待，但取消通知没有送达服务端。"
    case "notified":
      return "已通知服务端停止这次生成，正在等待服务端确认。"
    default:
      // none / skipped：没有可用的 request_id（或走的是用户主动取消），只能承认未确认
      return "本地已停止等待，服务端取消状态未确认。"
  }
}

export function useLLMOperation(
  project = "",
  options: { staleMs?: number } = {},
) {
  const staleMs = options.staleMs ?? DEFAULT_STALE_MS
  const activeRef = React.useRef<ActiveOperation | null>(null)
  const resetTimerRef = React.useRef<number | undefined>(undefined)
  const [status, setStatus] = React.useState<LLMOperationStatus>("idle")
  const [idleAbandon, setIdleAbandon] = React.useState<IdleAbandonPhase>("none")

  React.useEffect(() => () => {
    if (resetTimerRef.current !== undefined) window.clearTimeout(resetTimerRef.current)
  }, [])

  const clearResetTimer = React.useCallback(() => {
    if (resetTimerRef.current !== undefined) {
      window.clearTimeout(resetTimerRef.current)
      resetTimerRef.current = undefined
    }
  }, [])

  const run = React.useCallback(async <T,>(
    invoke: (request: LLMRequestOptions) => Promise<T>,
  ): Promise<T> => {
    const existing = activeRef.current
    if (existing) {
      // 互斥保护保留：旧请求还活着时仍按原样拒绝，绝不放开成可并发。
      // 只在确认这把锁已失效时才接管，典型场景是上一次 SSE 等不到结算帧、
      // reader.read() 永久挂起，run 的 finally 永远跑不到，锁就一直挂着。
      const stale = isStaleLock(existing, staleMs)
      if (!stale) throw new Error("当前已有大模型请求正在运行")
      // 失效锁自愈：清锁 + 状态回 idle，让用户的重试能真的发出新请求。
      // 这里不 abort 旧 controller：服务端那次调用可能已经完成并落盘，abort 只会让它白跑。
      activeRef.current = null

      setStatus("idle")
    }
    clearResetTimer()
    const operation: ActiveOperation = {
      requestId: createRequestId(),
      project,
      controller: new AbortController(),
      cancelRequested: false,
      cancelConfirmed: false,
      cancelUnconfirmed: false,
      jobId: "",
      idleAbandon: "none",
      startedAt: Date.now(),
    }
    activeRef.current = operation
    setIdleAbandon("none")
    setStatus("running")
    try {
      return await invoke({
        requestId: operation.requestId,
        signal: operation.controller.signal,
        isCancellationConfirmed: () => operation.cancelConfirmed || operation.cancelUnconfirmed,
        // 流层只负责上报进度；这里只更新文案，不拨 status 为 cancelled，也不吞掉即将抛出的超时错误
        onIdleAbandon: (phase) => {
          operation.idleAbandon = phase
          setIdleAbandon(phase)
        },
        // durable 提交拿到 job_id（可能是 reused 附着的旧任务）立即记下，取消据此直调台账
        onJobId: (jobId) => {
          operation.jobId = jobId
        },
      })
    } catch (error) {
      if (operation.cancelRequested || isAbortError(error)) {
        throw new LLMRequestCancelledError(!operation.cancelUnconfirmed)
      }
      throw error
    } finally {
      if (activeRef.current === operation) {
        activeRef.current = null
        const finalStatus: LLMOperationStatus = operation.cancelRequested
          ? operation.cancelUnconfirmed ? "unconfirmed" : "cancelled"
          // 空闲超时放弃等待：本地已停、服务端状态未确认，与用户取消失败同一个展示位
          : operation.idleAbandon !== "none" ? "unconfirmed" : "idle"
        setStatus(finalStatus)
        if (finalStatus !== "idle") {
          resetTimerRef.current = window.setTimeout(() => setStatus("idle"), 4000)
        }
      }
    }
  }, [project, staleMs, clearResetTimer])

  const cancel = React.useCallback(async () => {
    const operation = activeRef.current
    if (!operation || operation.cancelRequested) return
    operation.cancelRequested = true
    setStatus("cancelling")
    // 优先按台账 job id 取消：durable 任务（尤其 reused 附着的旧任务）只有
    // job_id 是稳定入口，/llm/cancel 按 request_id 反查可能找不到原始请求。
    if (operation.jobId) {
      try {
        const res = await studioData<{ status?: string }>(
          studioApi.POST("/api/tasks/{job_id}/cancel", {
            params: { path: { job_id: operation.jobId } },
          }),
          "取消任务失败",
        )
        if (activeRef.current !== operation) return
        const status = String(res.status || "")
        // 任务已经到终态：没有可取消的对象，保持运行态让结果自然收尾
        if (["done", "failed", "cancelled"].includes(status)) {
          operation.cancelRequested = false
          setStatus("running")
          return
        }
        operation.cancelConfirmed = true
        operation.controller.abort()
        return
      } catch {
        // 台账取消没送达：落到 /llm/cancel 兜底（请求内任务仍走这条路）
      }
    }
    try {
      const response = await studioData<{ status: string }>(
        studioApi.POST("/api/llm/cancel", {
          body: {
            request_id: operation.requestId,
            project: operation.project,
            reason: "用户取消大模型请求",
          },
        }),
        "取消大模型请求失败"
      )
      if (activeRef.current !== operation) return
      if (["completed", "committing", "failed"].includes(response.status)) {
        operation.cancelRequested = false
        setStatus("running")
        return
      }
      operation.cancelConfirmed = true
      operation.controller.abort()
    } catch {
      if (activeRef.current !== operation) return
      operation.cancelUnconfirmed = true
      operation.controller.abort()
      setStatus("unconfirmed")
    }
  }, [])

  /**
   * 兜底自愈：只清掉本地互斥锁并把状态拨回 idle。
   *
   * 不给服务端发取消、也不 abort 任何信号——服务端那次调用可能已经完成并写盘，
   * abort 只会让它白跑一趟。供页面在「用户点重试」之前调用，作为 lock 卡死时的最后保险。
   */
  const forceReset = React.useCallback(() => {
    activeRef.current = null
    clearResetTimer()
    setStatus("idle")
  }, [clearResetTimer])

  const active = status === "running" || status === "cancelling"
  const statusText = llmOperationStatusText(status, idleAbandon)

  return { run, cancel, forceReset, status, active, statusText }
}
