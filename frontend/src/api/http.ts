export class ApiError extends Error {
  readonly status: number
  readonly body: unknown

  constructor(message: string, status: number, body: unknown) {
    super(message)
    this.name = "ApiError"
    this.status = status
    this.body = body
  }
}

export function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError"
}

/**
 * HTTP 错误响应体 → 一句人话（全站拒绝边界的唯一实现）。
 *
 * FastAPI 的 `HTTPException(detail=...)` 既可能是字符串也可能是结构化对象
 * （如 503 `{code, message}`、409 `{code, message, issues}`）。拒绝边界若直接
 * `String(detail)` 会把结构化对象渲染成 "[object Object]"，用户只看到乱码、
 * 拿不到「先运行 scripts/start_worker.ps1」这类可执行指引。
 *
 * 解包优先级：detail.message → detail.error → detail.code → detail(字符串)
 * → error → message → issues[0] → 兜底文案（缺省为「请求失败（HTTP N）」）。
 */
export function httpRejectReason(body: unknown, status: number, fallback?: string): string {
  const record =
    typeof body === "object" && body !== null && !Array.isArray(body)
      ? (body as Record<string, unknown>)
      : {}
  const detail = record.detail
  if (typeof detail === "object" && detail !== null && !Array.isArray(detail)) {
    const inner = detail as Record<string, unknown>
    if (typeof inner.message === "string" && inner.message.trim()) return inner.message
    if (typeof inner.error === "string" && inner.error.trim()) return inner.error
    if (typeof inner.code === "string" && inner.code.trim()) return inner.code
  }
  if (typeof detail === "string" && detail.trim()) return detail
  if (typeof record.error === "string" && record.error.trim()) return record.error
  if (typeof record.message === "string" && record.message.trim()) return record.message
  if (Array.isArray(record.issues)) {
    const first = record.issues.find(
      (item): item is string => typeof item === "string" && item.trim() !== "",
    )
    if (first) return first
  }
  return fallback ?? `请求失败（HTTP ${status}）`
}

/**
 * 把请求失败翻译成人能执行的一句话：服务拒绝用它的原文，
 * 只有真的连不上才归因到本地服务本身。
 */
export function describeRequestError(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (isAbortError(error)) return "请求已取消"
  if (error instanceof TypeError) return "后端不可达：本地服务没有响应，请检查启动窗口"
  return error instanceof Error ? error.message : "未知请求错误"
}

type RequestOptions = {
  timeoutMs?: number
}

function parseBody(text: string): unknown {
  if (!text.trim()) return undefined
  try {
    return JSON.parse(text) as unknown
  } catch {
    return text
  }
}

function errorMessage(body: unknown, status: number): string {
  return httpRejectReason(body, status)
}

/**
 * 统一处理 JSON 响应、HTTP 错误和可选超时。
 * 调用方仍可以通过 AbortSignal 主动取消请求。
 */
export async function requestJson<T>(
  input: RequestInfo | URL,
  init: RequestInit = {},
  options: RequestOptions = {},
): Promise<T> {
  const { timeoutMs } = options
  const controller = timeoutMs ? new AbortController() : undefined
  let timeoutId: number | undefined
  let removeAbortListener: (() => void) | undefined

  if (controller) {
    if (init.signal?.aborted) {
      controller.abort()
    } else if (init.signal) {
      const abort = () => controller.abort()
      init.signal.addEventListener("abort", abort, { once: true })
      removeAbortListener = () => init.signal?.removeEventListener("abort", abort)
    }
    timeoutId = window.setTimeout(() => controller.abort(), timeoutMs)
  }

  try {
    const response = await fetch(input, {
      ...init,
      signal: controller?.signal ?? init.signal,
    })
    const body = parseBody(await response.text())
    if (!response.ok) {
      throw new ApiError(errorMessage(body, response.status), response.status, body)
    }
    return body as T
  } finally {
    if (timeoutId !== undefined) window.clearTimeout(timeoutId)
    removeAbortListener?.()
  }
}
