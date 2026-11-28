import { afterEach, describe, expect, it, vi } from "vitest"
import { renderHook } from "@testing-library/react"

import {
  connectJobSse,
  consumeSseStream,
  isLocalActiveJob,
  type LLMRequestOptions,
  parseSseFieldLines,
  registerLocalActiveJob,
  StreamIdleTimeoutError,
  submitJobAndStream,
  unregisterLocalActiveJob,
} from "@/api/streaming"
import { subscribeTaskEvents, waitForJobsViaTaskBus } from "@/api/taskStreamBus"
import { attachFrameActions, initialFlowState, reduceFlow } from "@/lib/novelFlow"
import { useActiveJobAttach } from "@/hooks/useActiveJobAttach"
import type { StudioTask } from "@/types"

/**
 * SSE 加固施工单（Step 11.2）前端回归锁。
 *
 * 覆盖六项：
 * 1. submitJobAndStream 走真实 durable JSON 路径时，空闲超时只发 1 次
 *    /api/llm/cancel 并立即抛 StreamIdleTimeoutError，绝不发起第 2 次重连；
 * 2. connectJobSse 断线续传携带游标（finally 内推进），并以 highWaterId
 *    过滤重复回放帧（exactly-once）；
 * 3. WHATWG 解析：data: 只剥冒号后 1 个空格、BOM 剥离、EOF 半截 JSON
 *    抛中断错误而非裸 SyntaxError；
 * 4. taskStreamBus：多订阅者共享 1 条全局 SSE，全部取消后才释放连接；
 *    waitForJobsViaTaskBus 多任务等待零额外 SSE 开销；
 * 5. useActiveJobAttach：同秒任务可接回、本地活跃任务不重复接回、
 *    断点续接携带已记录 cursor 不从 0 重放；
 * 6. reduceFlow 同时消费 text 与 log 事件；attachFrameActions 统一事件名。
 */

const encoder = new TextEncoder()

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

function sseResponse(stream: ReadableStream<Uint8Array>): Response {
  return new Response(stream, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  })
}

function closedStream(chunks: readonly string[]): ReadableStream<Uint8Array> {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk))
      controller.close()
    },
  })
}

function sseFrame(event: string, data: Record<string, unknown>): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  })
}

/**
 * fetch 入参归一：openapi-fetch（studioClient）把请求包成 Request 对象
 * 转发给 globalThis.fetch，URL 必须从 request.url 取。
 */
function urlOf(input: RequestInfo | URL): string {
  if (typeof input === "string") return input
  if (input instanceof URL) return input.href
  return (input as Request).url
}

/** 推帧后在下一次拉取时报网络错误：error() 会丢弃已入队帧，必须在 pull 里错 */
function framesThenNetworkError(frames: string): Response {
  return sseResponse(
    new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode(frames))
      },
      pull(controller) {
        controller.error(new TypeError("network down"))
      },
    }),
  )
}

/**
 * 推一帧后挂住的流；stub 里把 abort 接到流关闭上（真实 fetch 在信号 abort 时
 * 会取消响应体，挂起的 read 以 done 收尾——stub 必须模拟同一语义）。
 */
function abortAwareStubFetch(
  handler: (url: string, init?: RequestInit) => Response | undefined,
): ReturnType<typeof vi.fn> {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = urlOf(input)
    const response = handler(url, init)
    if (response) return response
    // 默认：全局任务流挂住但可从 abort 收口
    let closer: (() => void) | null = null
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        closer = () => {
          try {
            controller.close()
          } catch {
            // 已关闭：收口幂等
          }
        }
      },
    })
    const onAbort = () => closer?.()
    init?.signal?.addEventListener("abort", onAbort, { once: true })
    if (init?.signal?.aborted) onAbort()
    return sseResponse(stream)
  })
}

function frameThenHang(event: string, data: Record<string, unknown>): Response {
  return sseResponse(
    new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode(sseFrame(event, data)))
        // 不 close：后续 read 永久挂起，只有看门狗能让它收尾
      },
    }),
  )
}

async function flushMicrotasks(rounds = 20): Promise<void> {
  for (let i = 0; i < rounds; i += 1) await Promise.resolve()
}

async function waitForWatchdog(): Promise<void> {
  for (let guard = 0; guard < 50 && vi.getTimerCount() === 0; guard += 1) {
    await vi.advanceTimersByTimeAsync(0)
  }
}

function taskOf(
  id: string,
  status: "running" | "submitted",
  stage: string,
  startedAt: number = Math.floor(Date.now() / 1000),
): StudioTask {
  return {
    id,
    kind: "llm",
    kind_label: "",
    title: "",
    detail: "",
    model: "",
    status,
    status_label: "",
    progress: 0,
    done: 0,
    total: 1,
    note: "",
    error: "",
    elapsed: 0,
    started_at: startedAt,
    updated_at: startedAt,
    finished_at: null,
    meta: { stage },
  } as unknown as StudioTask
}

describe("durable 提交的空闲超时语义（StreamIdleTimeoutError 锁死）", () => {
  it("真实 durable JSON 路径：180s 空闲超时只发 1 次取消并立即上抛，绝不重连", async () => {
    vi.useFakeTimers()
    const urls: string[] = []
    const fetchMock = abortAwareStubFetch((url) => {
      urls.push(url)
      if (url.endsWith("/script/jobs")) {
        return jsonResponse({ ok: true, job_id: "j9", events_url: "/api/tasks/j9/events" })
      }
      if (url === "/api/tasks/j9/events") {
        return frameThenHang("request_started", { request_id: "srv-9" })
      }
      if (url === "/api/llm/cancel") {
        return jsonResponse({ ok: true, accepted: true })
      }
      urls.pop()
      return undefined
    })
    vi.stubGlobal("fetch", fetchMock)

    const request: LLMRequestOptions = { requestId: "req-9", signal: new AbortController().signal }
    const pending = submitJobAndStream("/script/jobs", { project: "D:/d" }, () => undefined, request)
    const settled = pending.then(
      () => "resolved" as const,
      (reason: unknown) => reason,
    )
    await waitForWatchdog()
    await vi.advanceTimersByTimeAsync(180_000)
    const outcome = await settled
    await flushMicrotasks()
    vi.useRealTimers()

    // 原超时文案一字不差，且类型可精确判别（不再靠字符串匹配）
    expect(outcome).toBeInstanceOf(StreamIdleTimeoutError)
    expect((outcome as Error).message).toContain("3 分钟没有收到任何数据")
    // 绝不为刚被自己取消的任务发起第二次事件流连接
    expect(urls.filter((url) => url === "/api/tasks/j9/events")).toHaveLength(1)
    // 取消恰好送出 1 次
    expect(urls.filter((url) => url === "/api/llm/cancel")).toHaveLength(1)
    // 流结束（抛错）后本地活跃任务已注销
    expect(isLocalActiveJob("j9")).toBe(false)
  })

  it("durable 提交期间任务登记为本地活跃（F5 重附着据此去重）", async () => {
    vi.useFakeTimers()
    const fetchMock = abortAwareStubFetch((url) => {
      if (url.endsWith("/script/jobs")) {
        return jsonResponse({ ok: true, job_id: "j-live", events_url: "/api/tasks/j-live/events" })
      }
      if (url === "/api/tasks/j-live/events") {
        return frameThenHang("request_started", { request_id: "srv-live" })
      }
      return undefined
    })
    vi.stubGlobal("fetch", fetchMock)

    const pending = submitJobAndStream(
      "/script/jobs",
      { project: "D:/d" },
      () => undefined,
      { requestId: "req-live", signal: new AbortController().signal },
    )
    const settled = pending.then(() => null, () => null)
    await flushMicrotasks()
    // 流挂住期间（消费中）任务在册
    expect(isLocalActiveJob("j-live")).toBe(true)
    await vi.advanceTimersByTimeAsync(180_000)
    await settled
    vi.useRealTimers()
    // 流结束（超时放弃）后注销
    expect(isLocalActiveJob("j-live")).toBe(false)
  })
})

describe("connectJobSse 断点续传与客户端去重护栏", () => {
  it("网络异常后续传携带 after=2 / Last-Event-ID: 2，重复回放帧被 highWaterId 过滤", async () => {
    vi.useFakeTimers()
    const calls: Array<{ url: string; lastEventId: string | null }> = []
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = urlOf(input)
      const headers = (init?.headers ?? {}) as Record<string, string>
      calls.push({ url, lastEventId: headers["Last-Event-ID"] ?? null })
      if (calls.length === 1) {
        // 第一条连接：两帧后网络异常（pull 时才 error，保证帧先被读完）
        return framesThenNetworkError(
          'id: 1\nevent: status\ndata: {"status":"running"}\n\n'
          + 'id: 2\nevent: progress\ndata: {"n":1}\n\n',
        )
      }
      if (calls.length === 2) {
        // 重连：服务端重复回放 id<=2，再发新帧 id:3 终态
        return sseResponse(
          closedStream([
            'id: 1\nevent: status\ndata: {"status":"running"}\n\n',
            'id: 2\nevent: progress\ndata: {"n":1}\n\n',
            'id: 3\nevent: done\ndata: {"ok":true}\n\n',
          ]),
        )
      }
      return sseResponse(closedStream([]))
    })
    vi.stubGlobal("fetch", fetchMock)

    const events: string[] = []
    const cursors: number[] = []
    const pending = connectJobSse(
      "/api/tasks/j1/events",
      (event) => {
        events.push(event)
      },
      { queueTimeoutMs: 0, onEventId: (id) => cursors.push(id) },
    )
    const settled = pending.then(
      () => "resolved" as const,
      (reason: unknown) => reason,
    )
    await vi.advanceTimersByTimeAsync(0)
    // 首轮退避 ≤500ms（与假定时器步长兼容）
    await vi.advanceTimersByTimeAsync(600)
    const outcome = await settled
    vi.useRealTimers()

    expect(outcome).toBe("resolved")
    expect(calls).toHaveLength(2)
    // 游标在 finally 内推进：异常路径也不会带着旧游标（甚至 after=0）重连
    expect(calls[1].url).toContain("after=2")
    expect(calls[1].lastEventId).toBe("2")
    // exactly-once：重复回放的 id<=2 帧不进业务回调
    expect(events).toEqual(["status", "progress", "done"])
    // 游标经 onEventId 回报给外部订阅者（断点续接有据可依）
    expect(cursors).toContain(2)
    expect(cursors[cursors.length - 1]).toBe(3)
  })
})

describe("WHATWG SSE 解析合规", () => {
  it("data: 字段只剥冒号后至多 1 个空格（trimStart 是缺陷，正文前导空格是业务内容）", () => {
    expect(parseSseFieldLines(["data:   hello"]).data).toEqual(["  hello"])
    expect(parseSseFieldLines(["data: x"]).data).toEqual(["x"])
    expect(parseSseFieldLines(["data:x"]).data).toEqual(["x"])
  })

  it("字段语义：event / id（非负整数）/ retry（全数字毫秒）/ 注释行忽略", () => {
    expect(
      parseSseFieldLines([": ping", "event: tick", "id: 12", "retry: 3000", 'data: {"n":1}']),
    ).toEqual({ event: "tick", id: 12, retryMs: 3000, data: ['{"n":1}'] })
    expect(parseSseFieldLines(["id: not-a-number", "data: x"]).id).toBeNull()
    expect(parseSseFieldLines(["retry: soon", "data: x"]).retryMs).toBeNull()
  })

  it("首块可选 UTF-8 BOM 被剥离", async () => {
    const events: string[] = []
    await expect(
      consumeSseStream(
        sseResponse(
          closedStream(["\uFEFF" + sseFrame("start", { n: 1 }), sseFrame("done", { ok: true })]),
        ),
        (event) => {
          events.push(event)
          return event === "done"
        },
        "中断",
      ),
    ).resolves.toBeUndefined()
    // BOM 不剥离的话首行会变成 "\uFEFFevent: start"，事件名解析失败
    expect(events).toEqual(["start", "done"])
  })

  it("EOF 半截 JSON 抛中断错误而非裸 SyntaxError", async () => {
    const outcome = await consumeSseStream(
      sseResponse(closedStream(['event: tick\ndata: {"n": 1'])),
      () => false,
      "自定义中断文案",
      { requireSettled: false },
    ).then(
      () => "resolved" as const,
      (reason: unknown) => reason,
    )
    expect(outcome).toBeInstanceOf(Error)
    expect((outcome as Error).message).toBe("自定义中断文案")
    expect(outcome).not.toBeInstanceOf(SyntaxError)
  })
})

describe("taskStreamBus 全局 SSE 多路复用", () => {
  it("3 个订阅者共享同一条 /api/tasks/events；全部取消后才释放连接槽位", async () => {
    let sseConnections = 0
    let aborted = false
    const fetchMock = abortAwareStubFetch((url, init) => {
      if (url.includes("/api/tasks/events")) {
        sseConnections += 1
        init?.signal?.addEventListener("abort", () => {
          aborted = true
        }, { once: true })
      }
      return undefined
    })
    vi.stubGlobal("fetch", fetchMock)

    const unsubscribers = [
      subscribeTaskEvents({ project: "bus-a", onUpdate: () => undefined }),
      subscribeTaskEvents({ project: "bus-a", onUpdate: () => undefined }),
      subscribeTaskEvents({ project: "bus-a", onUpdate: () => undefined }),
    ]
    await flushMicrotasks()
    // 3 个订阅者只有 1 条长连接
    expect(sseConnections).toBe(1)
    expect(aborted).toBe(false)

    unsubscribers[0]()
    unsubscribers[1]()
    await flushMicrotasks()
    // 还有订阅者在：连接保持
    expect(aborted).toBe(false)

    unsubscribers[2]()
    await flushMicrotasks()
    // 最后一个订阅者离开：立即关闭连接并释放槽位
    expect(aborted).toBe(true)

    const unsub4 = subscribeTaskEvents({ project: "bus-a", onUpdate: () => undefined })
    await flushMicrotasks()
    // 槽位已释放：新订阅者重建连接
    expect(sseConnections).toBe(2)
    unsub4()
    await flushMicrotasks()
  })

  it("waitForJobsViaTaskBus：10 个任务同时等待只开 1 条共享 SSE，初始对账即时结算", async () => {
    const urls: string[] = []
    const tasks = Array.from({ length: 10 }, (_, index) => ({
      id: `w-${index}`,
      status: "done",
    }))
    const fetchMock = abortAwareStubFetch((url) => {
      urls.push(url)
      if (url.includes("/api/tasks/list")) {
        return jsonResponse({ ok: true, tasks })
      }
      return undefined
    })
    vi.stubGlobal("fetch", fetchMock)

    const result = await waitForJobsViaTaskBus(
      Array.from({ length: 10 }, (_, index) => `w-${index}`),
      { project: "bus-w", timeoutMs: 5000 },
    )

    expect(Object.keys(result)).toHaveLength(10)
    expect(Object.values(result).every((status) => status === "done")).toBe(true)
    // 零额外 SSE 连接开销：整批等待只共用总线上的 1 条全局流
    expect(urls.filter((url) => url.includes("/api/tasks/events"))).toHaveLength(1)
  })
})

describe("useActiveJobAttach F5 重附着", () => {
  it("同秒内提交的非本地 submitted 任务可被接回；本地活跃任务不重复接回", async () => {
    const urls: string[] = []
    const fetchMock = abortAwareStubFetch((url) => {
      urls.push(url)
      return undefined
    })
    vi.stubGlobal("fetch", fetchMock)

    const sameSecond = Math.floor(Date.now() / 1000)
    const { unmount } = renderHook(
      ({ jobs }: { jobs: StudioTask[] }) => useActiveJobAttach({ jobs, onFrame: () => undefined }),
      { initialProps: { jobs: [taskOf("j-now", "submitted", "script_draft", sameSecond)] } },
    )
    await flushMicrotasks()
    // 不再按秒级截断过滤：同秒任务照常接回
    expect(urls.some((url) => url.includes("/api/tasks/j-now/events"))).toBe(true)

    // 本地注册表命中：不重复接回
    registerLocalActiveJob("j-local")
    renderHook(
      ({ jobs }: { jobs: StudioTask[] }) => useActiveJobAttach({ jobs, onFrame: () => undefined }),
      { initialProps: { jobs: [taskOf("j-local", "running", "script_draft", sameSecond)] } },
    ).unmount()
    await flushMicrotasks()
    expect(urls.some((url) => url.includes("/api/tasks/j-local/events"))).toBe(false)
    unregisterLocalActiveJob("j-local")

    unmount()
    await flushMicrotasks()
  })

  it("断点续接：重附着携带已记录 cursor，绝不从 after=0 重放", async () => {
    vi.useFakeTimers()
    const calls: Array<{ url: string; lastEventId: string | null }> = []
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = urlOf(input)
      const headers = (init?.headers ?? {}) as Record<string, string>
      calls.push({ url, lastEventId: headers["Last-Event-ID"] ?? null })
      if (calls.length === 1) {
        // 首连：吐一帧 id:2 后网络异常（pull 时才 error，保证帧先被读完）
        return framesThenNetworkError('id: 2\nevent: progress\ndata: {"n":1}\n\n')
      }
      // 之后一律 404：确定性失败立即终止该次订阅（无重试计时器）
      return jsonResponse({ detail: "任务不存在" }, 404)
    })
    vi.stubGlobal("fetch", fetchMock)

    const { rerender, unmount } = renderHook(
      ({ jobs }: { jobs: StudioTask[] }) => useActiveJobAttach({ jobs, onFrame: () => undefined }),
      { initialProps: { jobs: [taskOf("j-cursor", "running", "script_draft")] } },
    )
    await flushMicrotasks()
    expect(calls).toHaveLength(1)
    expect(calls[0].url).not.toContain("after=")

    // 首连的游标（id:2）已记录；退避 ≤500ms 后第二次尝试（404）确定性终止
    await vi.advanceTimersByTimeAsync(600)
    await flushMicrotasks()
    expect(calls).toHaveLength(2)

    // 新任务加入使 attachKey 变化 → j-cursor 按已记录游标断点续接
    rerender({ jobs: [taskOf("j-cursor", "running", "script_draft"), taskOf("j-other", "running", "assets")] })
    await flushMicrotasks()
    const jCursorCalls = calls.filter((call) => call.url.includes("/api/tasks/j-cursor/events"))
    expect(jCursorCalls.length).toBeGreaterThanOrEqual(3)
    expect(jCursorCalls[jCursorCalls.length - 1].url).toContain("after=2")
    expect(jCursorCalls[jCursorCalls.length - 1].lastEventId).toBe("2")
    // 新任务从 0 开始（不沾其它任务的游标）
    expect(calls.some((call) => call.url.includes("/api/tasks/j-other/events"))).toBe(true)

    unmount()
    await flushMicrotasks()
    vi.useRealTimers()
  })
})

describe("reduceFlow / attachFrameActions 事件语义", () => {
  it("reduceScriptEvent 同时消费 text 与 log 事件（durable 与旧灰度双口径）", () => {
    const withText = reduceFlow(initialFlowState, {
      type: "script_event",
      event: "text",
      data: { text: "第一段正文。", stage: "script_draft" },
    })
    expect(withText.scriptChars).toBe(6)

    const withLog = reduceFlow(withText, {
      type: "script_event",
      event: "log",
      data: { text: "第二段正文。", stage: "script_draft", kind: "llm_output" },
    })
    expect(withLog.scriptChars).toBe(12)
    // 同技能正文增量合并进同一条消息
    const last = withLog.messages[withLog.messages.length - 1]
    expect(last.text).toBe("第一段正文。第二段正文。")

    // 其它 stage 的 text 帧不进剧本正文
    const untouched = reduceFlow(withLog, {
      type: "script_event",
      event: "text",
      data: { text: "分镜正文", stage: "storyboard" },
    })
    expect(untouched.scriptChars).toBe(12)
  })

  it("attachFrameActions 统一先解析事件名：payload.event 形态同样走到对应分支", () => {
    // 只有 data: 行、名字放在 payload.event 的旧形态：终态判断同样生效
    const actions = attachFrameActions({ stage: "script_draft", ep: 1 }, "message", { event: "done" })
    expect(actions).toEqual([
      { type: "script_event", event: "done", data: { event: "done" } },
      { type: "episode_done", chapter: 1 },
    ])
    // chapter_direct 分支同样使用统一名字
    const planActions = attachFrameActions({ stage: "chapter_direct" }, "message", { event: "batch" })
    expect(planActions).toEqual([
      { type: "plan_event", event: "batch", data: { event: "batch" } },
    ])
  })
})
