export class LLMRequestCancelledError extends Error {
  readonly serverConfirmed: boolean

  constructor(serverConfirmed = true) {
    super(serverConfirmed
      ? "大模型请求已取消"
      : "本地已停止等待，服务端取消状态未确认")
    this.name = "LLMRequestCancelledError"
    this.serverConfirmed = serverConfirmed
  }
}

export function isLLMRequestCancelled(error: unknown): error is LLMRequestCancelledError {
  return error instanceof LLMRequestCancelledError
}
/** 空闲超时放弃等待时发给服务端的取消原因（与用户主动取消的文案区分开） */
export const IDLE_ABANDON_CANCEL_REASON = "客户端空闲超时放弃等待"

/**
 * 空闲超时取消通知的短超时。
 *
 * 走到这一步时页面已经等了 3 分钟、用户已经放弃：取消接口慢或挂掉都不能把它再卡一次，
 * 因此这里必须远小于 SSE 空闲阈值，超时即静默放弃（服务端若已从别处收尾，孤儿任务自会被清理）。
 */
const IDLE_ABANDON_CANCEL_TIMEOUT_MS = 4_000

/** 取消通知的结果：只用于提示文案，不参与「已停止等待」这个既成事实的判定 */
export type IdleAbandonOutcome = "accepted" | "not_accepted" | "failed" | "skipped"

/**
 * 空闲超时通知的完整相位：
 * - notified：已向服务端发出取消请求（**不代表服务端已受理**）；
 * - accepted / not_accepted / failed / skipped：接口的最终答复。
 */
export type IdleAbandonPhase = "none" | "notified" | IdleAbandonOutcome

/**
 * 解析这次空闲超时取消该带哪个 request_id。
 *
 * 优先级：
 * 1. 流内事件回传的 `request_id`（`request_started` 等）——服务端亲自确认过的那个；
 * 2. 本次请求真正发出去的那个 id——它不是伪造的：请求体里带的就是它，服务端也是按它登记的
 *    （`/llm/cancel` 支持 cancel-before-register，早于登记到达也生效）。
 *
 * 两者都没有时返回 null，调用方必须**跳过发送**：服务端 `request_id 无效` 会直接 400，
 * 传空字符串只会换来一次必败的请求。
 */
export function resolveIdleAbandonRequestId(
  streamRequestId: unknown,
  sentRequestId?: string,
): string | null {
  const echoed = typeof streamRequestId === "string" ? streamRequestId.trim() : ""
  if (echoed) return echoed
  const sent = typeof sentRequestId === "string" ? sentRequestId.trim() : ""
  return sent || null
}

/** 接口答复 → 相位：`accepted` 为 true 才算「服务端受理了取消」 */
function idleAbandonOutcomeOf(response: Response, body: unknown): IdleAbandonOutcome {
  if (!response.ok) return "failed"
  const record =
    typeof body === "object" && body !== null && !Array.isArray(body)
      ? (body as Record<string, unknown>)
      : {}
  return record.accepted === true ? "accepted" : "not_accepted"
}

/**
 * 空闲超时（前端放弃等待）后通知服务端取消这次模型调用。
 *
 * 契约（与 `/api/llm/cancel` 对齐）：
 * - 请求体 `{ project, request_id, reason }`；
 * - **短超时**（默认 {@link IDLE_ABANDON_CANCEL_TIMEOUT_MS}）、**失败静默**——本函数永不 reject；
 * - 没有可用 request_id 时不发请求，直接报 `skipped`（绝不伪造空串 / undefined）。
 */
export async function notifyCancellationAfterIdleTimeout(options: {
  /** 取消接口地址，由调用方拼上 API 前缀 */
  url: string
  requestId: string | null
  project?: string
  reason?: string
  timeoutMs?: number
  /** 结果回调（每次调用恰好一次）；回调自身抛错也会被吞掉 */
  onOutcome?: (outcome: IdleAbandonOutcome) => void
}): Promise<IdleAbandonOutcome> {
  const report = (outcome: IdleAbandonOutcome): IdleAbandonOutcome => {
    try {
      options.onOutcome?.(outcome)
    } catch {
      // 回调只是提示用的旁路，出错不能反过来影响取消请求的结论
    }
    return outcome
  }

  const requestId = typeof options.requestId === "string" ? options.requestId.trim() : ""
  if (!requestId) return report("skipped")

  const fetchImpl = typeof fetch === "function" ? fetch : undefined
  if (!fetchImpl) return report("failed")

  const controller = new AbortController()
  const timeoutMs = options.timeoutMs ?? IDLE_ABANDON_CANCEL_TIMEOUT_MS
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetchImpl(options.url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      // 与 studioClient.ts 同口径：开启登录态时不丢 session cookie
      credentials: "include",
      body: JSON.stringify({
        project: options.project ?? "",
        request_id: requestId,
        reason: options.reason ?? IDLE_ABANDON_CANCEL_REASON,
      }),
      signal: controller.signal,
    })
    const body = await response.json().catch(() => undefined)
    return report(idleAbandonOutcomeOf(response, body))
  } catch {
    // 超时 / 后端不可达 / 解析失败：一律静默，页面已经放弃等待，不能再抛出第二个错误
    return report("failed")
  } finally {
    clearTimeout(timer)
  }
}