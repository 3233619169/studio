import { afterEach, describe, expect, it, vi } from "vitest"

import { api } from "@/api/actions"
import { httpRejectReason } from "@/api/http"
import { isRequestRejected, type LLMRequestOptions } from "@/api/streaming"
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
        jsonResponse({ error: "剧本为空", issues: ["第 1 章没有剧本"] }, 409),
      ),
    )
    const error = await api
      .generateStoryboardStream(1, "", "D:/d", () => {}, requestOptions())
      .catch((e: unknown) => e)
    expect(isRequestRejected(error)).toBe(true)
    if (isRequestRejected(error)) {
      expect(error.status).toBe(409)
      expect(error.message).toContain("剧本为空")
      expect(error.message).toContain("第 1 章没有剧本")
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

describe("streamChapterPlanJob：规划事件订阅（统一 connectJobSse 语义）", () => {
  const noop = () => undefined

  it("逐帧分发事件；终态帧结算后正常返回，不发起重连", async () => {
    const fetchMock = vi.fn(async () =>
      sseResponse(
        'event: job_started\ndata: {"job":"J1"}\n\n' +
          'event: progress\ndata: {"ep":1}\n\n' +
          'event: error\ndata: {"error":"模型超时"}\n\n',
      ),
    )
    vi.stubGlobal("fetch", fetchMock)
    const events: Array<[string, unknown]> = []
    const settled = await api.streamChapterPlanJob("J1", "D:/d", 0, (event, data) => {
      events.push([event, data])
    })
    expect(events.map(([event]) => event)).toEqual(["job_started", "progress", "error"])
    expect(settled).toBeDefined()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it("断线后按 Last-Event-ID 游标续传，不从头重放（回归：旧实现一断就抛「规划事件连接中断」）", async () => {
    const firstBody =
      'id: 1\nevent: job_started\ndata: {"job":"J1"}\n\n' +
      'id: 2\nevent: progress\ndata: {"ep":1}\n\n'
    const secondBody =
      'id: 3\nevent: progress\ndata: {"ep":2}\n\n' +
      'id: 4\nevent: done\ndata: {"ok":true}\n\n'
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(async () => sseResponse(firstBody))
      .mockImplementationOnce(async () => sseResponse(secondBody))
    vi.stubGlobal("fetch", fetchMock)
    const events: Array<[string, unknown]> = []
    const settled = await api.streamChapterPlanJob("J1", "D:/d", 0, (event, data) => {
      events.push([event, data])
    })
    expect(events.map(([event]) => event)).toEqual(["job_started", "progress", "progress", "done"])
    expect(settled).toBeDefined()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    const [secondUrl, secondInit] = fetchMock.mock.calls[1] as [string, RequestInit]
    expect(secondUrl).toContain("/api/tasks/J1/events?after=2")
    expect((secondInit.headers as Record<string, string>)["Last-Event-ID"]).toBe("2")
  })

  it("尾帧无空行收尾不丢：终止事件也能收到并结算", async () => {
    const fetchMock = vi.fn(async () =>
      sseResponse('event: error\ndata: {"error":"模型超时"}'),
    )
    vi.stubGlobal("fetch", fetchMock)
    const events: Array<[string, unknown]> = []
    await api.streamChapterPlanJob("J1", "D:/d", 0, (event, data) => {
      events.push([event, data])
    })
    expect(events).toEqual([["error", { error: "模型超时" }]])
  })

  it("非 2xx JSON 错误体：抛统一拒绝错误并带后端原话；确定性 4xx 不重试", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ ok: false, error: "任务不存在" }, 404))
    vi.stubGlobal("fetch", fetchMock)
    const error = await api
      .streamChapterPlanJob("J1", "D:/d", 0, noop)
      .catch((e: unknown) => e)
    expect(isRequestRejected(error)).toBe(true)
    expect((error as { status: number }).status).toBe(404)
    expect((error as { message: string }).message).toBe("任务不存在")
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it("结构化 detail（503 worker.offline）：5xx 先按瞬断重试，耗尽后才解包出可执行指引上抛", async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn(async () =>
      jsonResponse(
        {
          detail: {
            code: "worker.offline",
            message:
              "后台执行进程（Worker）未启动或已离线，无法启动生成任务。请先运行 scripts/start_worker.ps1 后重试。",
          },
        },
        503,
      ),
    )
    vi.stubGlobal("fetch", fetchMock)
    const pending = api
      .streamChapterPlanJob("J1", "D:/d", 0, noop)
      .then((value) => value, (reason: unknown) => reason)
    for (let guard = 0; guard < 20 && fetchMock.mock.calls.length === 0; guard += 1) {
      await vi.advanceTimersByTimeAsync(0)
    }
    // MAX_SSE_RECONNECTS=6：第 7 次失败后按失败上抛
    while (fetchMock.mock.calls.length < 7) {
      await vi.advanceTimersByTimeAsync(4_000)
    }
    const error = await pending
    vi.useRealTimers()
    expect(isRequestRejected(error)).toBe(true)
    expect((error as { message: string }).message).toContain("start_worker.ps1")
    expect((error as { message: string }).message).not.toContain("[object Object]")
    expect(fetchMock).toHaveBeenCalledTimes(7)
  })
})

describe("拒绝边界的结构化 detail 解包（Worker 离线熔断的用户可见文案）", () => {
  it("httpRejectReason：detail.message → detail 字符串 → error → message → issues[0] → 兜底", () => {
    const workerOffline = {
      detail: {
        code: "worker.offline",
        message: "后台执行进程（Worker）未启动或已离线，无法启动生成任务。",
      },
    }
    expect(httpRejectReason(workerOffline, 503)).toBe(
      "后台执行进程（Worker）未启动或已离线，无法启动生成任务。",
    )
    // 只有 code 没有 message 时退回 code（仍是人能读的标识，不是 [object Object]）
    expect(
      httpRejectReason({ detail: { code: "script.not_ready" } }, 409),
    ).toBe("script.not_ready")
    expect(httpRejectReason({ detail: "旧式字符串 detail" }, 400)).toBe("旧式字符串 detail")
    expect(httpRejectReason({ error: "顶层 error" }, 400)).toBe("顶层 error")
    expect(httpRejectReason({ message: "顶层 message" }, 400)).toBe("顶层 message")
    expect(httpRejectReason({ issues: ["第一条原因", "第二条"] }, 400)).toBe("第一条原因")
    expect(httpRejectReason({}, 502)).toBe("请求失败（HTTP 502）")
    // 调用方可给流式语境专属兜底
    expect(httpRejectReason({}, 502, "流式请求失败（HTTP 502）")).toBe("流式请求失败（HTTP 502）")
  })

  it("durable 提交收到 503 结构化 detail：StudioRequestRejectedError 带完整指引（用户原始报错的回归）", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse(
          {
            detail: {
              code: "worker.offline",
              message:
                "后台执行进程（Worker）未启动或已离线，无法启动生成任务。请先运行 scripts/start_worker.ps1 后重试。",
            },
          },
          503,
        ),
      ),
    )
    const error = await api
      .initDramaPipelineStream({ dramaPath: "D:/d", ep: 1 }, () => undefined)
      .catch((e: unknown) => e)
    expect(isRequestRejected(error)).toBe(true)
    const message = (error as { message: string }).message
    expect(message).toContain("后台执行进程（Worker）未启动或已离线")
    expect(message).toContain("scripts/start_worker.ps1")
    expect(message).not.toContain("[object Object]")
  })

  it("409 script.not_ready 的 blocker 对象数组：reason 取 detail.message，附逐条 blocker 消息", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse(
          {
            detail: {
              code: "script.not_ready",
              message: "第 1 章剧本还有 2 条 blocker，先修复再进分镜",
              issues: [
                { rule_id: "a", message: "镜 3 缺时长" },
                { rule_id: "b", message: "镜 7 缺台词" },
              ],
            },
          },
          409,
        ),
      ),
    )
    const error = await api
      .initDramaPipelineStream({ dramaPath: "D:/d", ep: 1 }, () => undefined)
      .catch((e: unknown) => e)
    expect(isRequestRejected(error)).toBe(true)
    const message = (error as { message: string }).message
    expect(message).toContain("第 1 章剧本还有 2 条 blocker")
    expect(message).toContain("镜 3 缺时长")
    expect(message).not.toContain("[object Object]")
  })
})
