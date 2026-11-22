import { afterEach, describe, expect, it, vi } from "vitest"

import { api, isRequestRejected, type LLMRequestOptions } from "@/api/client"
import { LLMRequestCancelledError } from "@/api/llmCancellation"
import { ApiError } from "@/api/http"

/** 用一段 SSE 文本构造一个真实的 Response（带 text/event-stream 头） */
function sseResponse(text: string, init: { status?: number; contentType?: string } = {}): Response {
  const encoder = new TextEncoder()
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode(text))
      controller.close()
    },
  })
  return new Response(stream, {
    status: init.status ?? 200,
    headers: { "Content-Type": init.contentType ?? "text/event-stream" },
  })
}

/** 用一段 JSON 构造一个失败 Response */
function jsonResponse(body: unknown, status = 400): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  })
}

function requestOptions(): LLMRequestOptions & { requestId: string } {
  const controller = new AbortController()
  return { requestId: "req-test", signal: controller.signal }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe("postStudioStream：SSE 统一读帧", () => {
  it("按帧分发事件，done 的 payload 作为返回值", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        sseResponse(
          'event: progress\ndata: {"stage":"storyboard"}\n\n' +
            'event: done\ndata: {"ok":true,"result":{"shots":3}}\n\n',
        )
      ),
    )
    const events: Array<[string, unknown]> = []
    const final = await api.generateStoryboardStream(1, "", "D:/d", (event, data) => {
      events.push([event, data])
    }, requestOptions())
    expect(events.map(([event]) => event)).toEqual(["progress", "done"])
    expect(final).toEqual({ ok: true, result: { shots: 3 } })
  })

  it("CRLF 分隔的帧同样能切", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        sseResponse(
          'event: progress\r\ndata: {"n":1}\r\n\r\n' +
            'event: done\r\ndata: {"ok":true}\r\n\r\n',
        ),
      ),
    )
    const events: string[] = []
    await api.generateStoryboardStream(1, "", "D:/d", (event) => {
      events.push(event)
    }, requestOptions())
    expect(events).toEqual(["progress", "done"])
  })

  it("EOF 前的尾帧没有空行收尾也不丢（兜底派发）", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        sseResponse('event: progress\ndata: {"n":1}\n\nevent: done\ndata: {"ok":true}'),
      ),
    )
    const events: string[] = []
    const final = await api.generateStoryboardStream(1, "", "D:/d", (event) => {
      events.push(event)
    }, requestOptions())
    expect(events).toEqual(["progress", "done"])
    expect(final).toEqual({ ok: true })
  })

  it("非 2xx / 非 SSE 响应：抛 StudioRequestRejectedError 并拼上逐条原因", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse({ error: "剧本为空", issues: ["第 1 集没有剧本"] }, 409),
      ),
    )
    const error = await api
      .generateStoryboardStream(1, "", "D:/d", () => {}, requestOptions())
      .catch((e: unknown) => e)
    expect(isRequestRejected(error)).toBe(true)
    if (isRequestRejected(error)) {
      expect(error.status).toBe(409)
      expect(error.message).toContain("剧本为空")
      expect(error.message).toContain("第 1 集没有剧本")
    }
  })

  it("流内 error 事件不抛错：payload 作为返回值交回（成败判定由调用方收尾）", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        sseResponse(
          'event: error\ndata: {"ok":false,"error":"校验没过","issues":["镜头超长"]}\n\n',
        ),
      ),
    )
    const final = await api.generateStoryboardStream(1, "", "D:/d", () => {}, requestOptions())
    expect(final).toEqual({ ok: false, error: "校验没过", issues: ["镜头超长"] })
  })

  it("cancelled 事件：抛 LLMRequestCancelledError", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => sseResponse('event: cancelled\ndata: {"cancelled":true}\n\n')),
    )
    await expect(
      api.generateStoryboardStream(1, "", "D:/d", () => {}, requestOptions()),
    ).rejects.toBeInstanceOf(LLMRequestCancelledError)
  })

  it("EOF 都没等到结算事件：抛中断错误", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => sseResponse('event: progress\ndata: {"n":1}\n\n')),
    )
    await expect(
      api.generateStoryboardStream(1, "", "D:/d", () => {}, requestOptions()),
    ).rejects.toThrow("流式响应中断")
  })
})

describe("streamEpisodePlanJob：规划事件订阅", () => {
  const noop = () => undefined

  it("逐帧分发事件；EOF 无结算事件也算正常收流", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        sseResponse(
          'event: job_started\ndata: {"job":"J1"}\n\n' +
            'event: progress\ndata: {"ep":1}\n\n',
        ),
      ),
    )
    const events: Array<[string, unknown]> = []
    await api.streamEpisodePlanJob("J1", "D:/d", 0, (event, data) => {
      events.push([event, data])
    })
    expect(events.map(([event]) => event)).toEqual(["job_started", "progress"])
  })

  it("尾帧无空行收尾不丢：终止事件（如 job_failed）也能收到", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => sseResponse('event: job_failed\ndata: {"error":"模型超时"}')),
    )
    const events: Array<[string, unknown]> = []
    await api.streamEpisodePlanJob("J1", "D:/d", 0, (event, data) => {
      events.push([event, data])
    })
    expect(events).toEqual([["job_failed", { error: "模型超时" }]])
  })

  it("非 2xx JSON 错误体：抛 ApiError 并带后端原话（不再是泛化 HTTP 文案）", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse({ ok: false, error: "任务不存在" }, 404)),
    )
    const error = await api
      .streamEpisodePlanJob("J1", "D:/d", 0, noop)
      .catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).status).toBe(404)
    expect((error as ApiError).message).toBe("任务不存在")
  })
})
