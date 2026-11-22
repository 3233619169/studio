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
  if (typeof body === "object" && body !== null) {
    const record = body as Record<string, unknown>
    if (typeof record.error === "string" && record.error.trim()) return record.error
    if (typeof record.message === "string" && record.message.trim()) return record.message
  }
  return `请求失败（HTTP ${status}）`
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
