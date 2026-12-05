import createClient from 'openapi-fetch'

import { ApiError, httpRejectReason } from './http'
import type { paths } from './schema'

/**
 * Typed OpenAPI client generated from the FastAPI contract.
 *
 * The UI calls this client directly; there is no hand-written HTTP method list
 * left to drift from the backend. Streaming endpoints stay in
 * `client.ts` because OpenAPI does not model SSE.
 */
export const studioApi = createClient<paths>({
  // Request() needs an absolute origin; the browser would resolve a relative
  // one, but Node tests and SSR do not. The API itself remains same-origin.
  baseUrl:
    typeof window !== 'undefined' && window.location?.origin
      ? window.location.origin
      : 'http://localhost',
  credentials: 'include',
  // openapi-fetch otherwise closes over the fetch at module-load time, which
  // breaks test doubles installed after import and any runtime fetch shim.
  fetch: (request: Request) => globalThis.fetch(request),
})

export type StudioApi = typeof studioApi

/**
 * Turn an openapi-fetch result into data-or-throw, so callers keep using the
 * existing `ApiError` / try-catch surface instead of checking `error` everywhere.
 */
export async function studioData<T>(
  request: Promise<{ data?: unknown; error?: unknown; response: Response }>,
  label = '请求失败',
): Promise<T> {
  const { data, error, response } = await request
  if (error !== undefined || !response.ok) {
    const body = error ?? (await response.clone().json().catch(() => undefined))
    // 结构化 detail（FastAPI HTTPException 对象形态）必须解包出 message，
    // 否则用户只看到 "HTTP 503" 甚至 "[object Object]"，拿不到可执行的指引。
    const detail = httpRejectReason(body, response.status)
    throw new ApiError(`${label}：${detail}`, response.status, body)
  }
  if (data === undefined) throw new ApiError(`${label}：响应为空`, response.status, data)
  return data as T
}
