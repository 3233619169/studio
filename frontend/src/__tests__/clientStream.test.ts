import { afterEach, describe, expect, it, vi } from "vitest"

import { api } from "@/api/actions"
import { ATTACHABLE_STAGES } from "@/hooks/useActiveJobAttach"
import {
  connectGlobalTaskSse,
  connectJobSse,
  consumeSseStream,
  type LLMRequestOptions,
} from "@/api/streaming"
import {
  IDLE_ABANDON_CANCEL_REASON,
  notifyCancellationAfterIdleTimeout,
  resolveIdleAbandonRequestId,
} from "@/api/llmCancellation"
import { isStaleLock, llmOperationStatusText } from "@/hooks/useLLMOperation"

/**
 * T35 空闲看门狗 / 锁失效判定单测（docs/studio-flow-redesign，node 环境）。
 *
 * 被测对象全是生产代码里真实导出的实现，测试侧只手造 `ReadableStream` / `Response`：
 * - `consumeSseStream(response, process, interruptText, { requireSettled, idleTimeoutMs })`
 *   是四个流式端点共用的唯一读帧器，空闲看门狗在这一层兜住「服务端不关连接也不再发帧」；
 * - `isStaleLock(operation, staleMs, now)` 是锁接管的唯一判据，互斥保护靠它保住。
 *
 * 覆盖点（对应验收清单 A1-A7）：
 * 1. 正常结束的流不被误伤；
 * 2. 挂起的流按失败上抛超时文案（**不得静默 return**），开放订阅同样如此；
 * 3. 收到任何一帧就重置计时，总时长超过阈值也照样跑完；
 * 4. 正常 EOF 但没结算 → 抛原有「中断」文案，与超时文案严格区分；
 * 5. 空闲阈值的人话文案（分钟 / 秒 / 毫秒三档）与两个默认阈值；
 * 6. 锁失效判定：正跑着的锁不算失效（互斥保留），abort / 超时才允许接管。
 *
 * 时间类用例全部用真实计时器或 fake timers 的 `advanceTimersByTimeAsync` 推进，
 * 不 sleep、不依赖墙钟，保证确定性。
 */

const encoder = new TextEncoder()

/** 与后端一致的 SSE 帧：event + JSON data + 空行收尾 */
function sseFrame(event: string, data: Record<string, unknown>): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

function sseResponse(stream: ReadableStream<Uint8Array>): Response {
  return new Response(stream, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  })
}

/** 一次性推完所有帧后关流：正常的短连接 */
function closedStream(chunks: readonly string[]): ReadableStream<Uint8Array> {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk))
      controller.close()
    },
  })
}

/**
 * 永不结束、也不发任何帧的流：模拟「服务端既不关连接也不再发数据」。
 *
 * `read()` 会永久挂起，只有 `reader.cancel()` 能让它以 done:true 收尾——
 * 这正是空闲看门狗要打断的那种挂死状态。`cancelled()` 用来验证看门狗真的掐了读端。
 */
function hangingStream(): { response: Response; cancelled: () => boolean } {
  let cancelCount = 0
  const stream = new ReadableStream<Uint8Array>({
    start() {
      // 故意什么都不做：不 enqueue、不 close
    },
    cancel() {
      cancelCount += 1
    },
  })
  return { response: sseResponse(stream), cancelled: () => cancelCount > 0 }
}

/** 只发一帧就挂住：服务端推过一条进度后既不关连接也不再发数据 */
function oneFrameThenHang(): { response: Response; cancelled: () => boolean } {
  let cancelCount = 0
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode(sseFrame("progress", { n: 1 })))
      // 不 close：后续 read() 永久挂起
    },
    cancel() {
      cancelCount += 1
    },
  })
  return { response: sseResponse(stream), cancelled: () => cancelCount > 0 }
}

/** 每隔 intervalMs 推一帧 tick，推满 ticks 帧后补一帧 endEvent 并关流 */
function tickingStream(
  ticks: number,
  intervalMs: number,
  endEvent: string,
): ReadableStream<Uint8Array> {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      let sent = 0
      const pump = () => {
        if (sent >= ticks) {
          controller.enqueue(encoder.encode(sseFrame(endEvent, { ok: true })))
          controller.close()
          return
        }
        sent += 1
        controller.enqueue(encoder.encode(sseFrame("tick", { n: sent })))
        setTimeout(pump, intervalMs)
      }
      pump()
    },
  })
}

const neverSettles = () => false

const INTERRUPT_TEXT = "流式响应中断"

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe("A1 正常结束的流不误伤", () => {
  it("两个帧按到达顺序分发，收到结算帧后 resolve", async () => {
    const events: string[] = []
    await expect(
      consumeSseStream(
        sseResponse(closedStream([sseFrame("start", { n: 1 }), sseFrame("done", { ok: true })])),
        (event) => {
          events.push(event)
          return event === "done"
        },
        INTERRUPT_TEXT,
      ),
    ).resolves.toBeUndefined()
    expect(events).toEqual(["start", "done"])
  })

  it("requireSettled=false 的开放订阅在正常 EOF 时静默结束（不抛错）", async () => {
    const events: string[] = []
    await expect(
      consumeSseStream(
        sseResponse(closedStream([sseFrame("job_started", { job: "J1" })])),
        (event) => {
          events.push(event)
          return false
        },
        "规划事件连接中断",
        { requireSettled: false },
      ),
    ).resolves.toBeUndefined()
    expect(events).toEqual(["job_started"])
  })
})

describe("A2 / A3 挂起的流必须按失败上抛（不得静默 return）", () => {
  it("永不结束的流：空闲看门狗掐断读端并抛超时文案", async () => {
    const hang = hangingStream()
    const pending = consumeSseStream(hang.response, neverSettles, INTERRUPT_TEXT, {
      idleTimeoutMs: 300,
    })
    const error = await pending.then(
      () => null,
      (reason: unknown) => reason,
    )

    expect(error).toBeInstanceOf(Error)
    const message = (error as Error).message
    expect(message).toContain("没有收到任何数据")
    expect(message).toContain("刷新页面就能看到结果")
    // 超时不能被说成「中断」：两种失败的处置方式不同
    expect(message).not.toContain(INTERRUPT_TEXT)
    // 看门狗确实取消了读端，而不是靠别的方式跳出读循环
    expect(hang.cancelled()).toBe(true)
  })

  it("requireSettled=false 的开放订阅同样拒绝（不把没结算的流当成功）", async () => {
    const hang = hangingStream()
    const pending = consumeSseStream(hang.response, neverSettles, "规划事件连接中断", {
      requireSettled: false,
      idleTimeoutMs: 300,
    })
    const outcome = await pending.then(
      () => "resolved" as const,
      (reason: unknown) => reason,
    )

    // 关键断言：绝不能走 resolve 分支
    expect(outcome).toBeInstanceOf(Error)
    expect((outcome as Error).message).toContain("没有收到任何数据")
    expect(hang.cancelled()).toBe(true)
  })
})

describe("A4 收到任何一帧就重置计时", () => {
  it("每 100ms 一帧、总时长超过阈值（8 帧 ≈ 800ms > 400ms）也能正常结束", async () => {
    const events: string[] = []
    await expect(
      consumeSseStream(
        sseResponse(tickingStream(8, 100, "done")),
        (event) => {
          events.push(event)
          return event === "done"
        },
        INTERRUPT_TEXT,
        // 阈值比「两帧之间的间隔」宽，但远小于总时长
        { idleTimeoutMs: 400 },
      ),
    ).resolves.toBeUndefined()

    expect(events.filter((event) => event === "tick")).toHaveLength(8)
    expect(events[events.length - 1]).toBe("done")
  })

  it("收到过一帧后服务端又挂住：仍按空闲超时上抛（计时在每帧上重置，不是只看总时长）", async () => {
    const hang = oneFrameThenHang()
    const pending = consumeSseStream(hang.response, neverSettles, INTERRUPT_TEXT, {
      idleTimeoutMs: 400,
    })
    const error = await pending.then(
      () => null,
      (reason: unknown) => reason,
    )

    expect(error).toBeInstanceOf(Error)
    expect((error as Error).message).toContain("没有收到任何数据")
    expect(hang.cancelled()).toBe(true)
  })
})

describe("A4b `: ping` 与 heartbeat 的看门狗语义（业务空闲与 TCP 保活彻底解耦）", () => {
  it("`: ping` 注释帧不清零业务空闲计时器：只有 ping 的流照样按超时失败", async () => {
    vi.useFakeTimers()
    let cancelCount = 0
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode(": ping\n\n"))
        // 之后每 100ms 再发一帧 ping、永不 close：服务端 15s ping 的加速模型。
        // 若 ping 会清零看门狗，这条流永远超不了时——正是被修复的缺陷。
        let sent = 0
        const pump = () => {
          try {
            sent += 1
            controller.enqueue(encoder.encode(`: ping-${sent}\n\n`))
            setTimeout(pump, 100)
          } catch {
            // 看门狗掐断读端后流已关闭：停止保活即可，不视为错误
          }
        }
        setTimeout(pump, 100)
      },
      cancel() {
        cancelCount += 1
      },
    })
    const events: string[] = []
    const pending = consumeSseStream(
      sseResponse(stream),
      (event) => {
        events.push(event)
        return false
      },
      INTERRUPT_TEXT,
      { idleTimeoutMs: 300 },
    )
    const settled = pending.then(
      () => "resolved" as const,
      (reason: unknown) => reason,
    )
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(1_000) // 10 帧 ping，远超 300ms 阈值
    const outcome = await settled
    vi.useRealTimers()

    expect(outcome).toBeInstanceOf(Error)
    expect((outcome as Error).message).toContain("没有收到任何数据")
    expect(cancelCount).toBeGreaterThan(0)
    // 注释帧没有数据行：不进业务回调，也不产生任何假事件
    expect(events).toEqual([])
  })

  it("event:heartbeat 心跳帧续命看门狗，且不进业务回调（不触发上层业务错误或假文本）", async () => {
    vi.useFakeTimers()
    let cancelCount = 0
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode(sseFrame("heartbeat", { heartbeat: true })))
        // 之后不再发任何帧、不 close：心跳刷新过计时器后服务端挂住的最小模型
      },
      cancel() {
        cancelCount += 1
      },
    })
    const events: string[] = []
    const pending = consumeSseStream(
      sseResponse(stream),
      (event) => {
        events.push(event)
        return false
      },
      INTERRUPT_TEXT,
      { idleTimeoutMs: 300 },
    )
    const settled = pending.then(
      () => "resolved" as const,
      (reason: unknown) => reason,
    )
    await vi.advanceTimersByTimeAsync(0)
    // 心跳帧把计时器重置到 t=300：299ms 时看门狗仍在挂起（恰好只剩它一个定时器）
    await vi.advanceTimersByTimeAsync(299)
    expect(vi.getTimerCount()).toBe(1)
    await vi.advanceTimersByTimeAsync(1)
    const outcome = await settled
    vi.useRealTimers()

    expect(outcome).toBeInstanceOf(Error)
    expect((outcome as Error).message).toContain("没有收到任何数据")
    expect(cancelCount).toBeGreaterThan(0)
    // heartbeat 只续命看门狗与活性时间戳，绝不进业务回调
    expect(events).toEqual([])
  })
})

describe("A4c connectJobSse 的排队看门狗（queueTimeoutMs）", () => {
  /**
   * 挂住但可从外部收口的流 + 接线 abort 信号的 fetch stub：
   * 真实 fetch 在信号 abort 时会取消响应体（挂起的 read 以 done 收尾），
   * stub 必须模拟同一语义，否则排队超时的 abort 无法收口读循环。
   */
  function abortableHangStream(frames: readonly string[] = []) {
    let closer: (() => void) | null = null
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const frame of frames) controller.enqueue(encoder.encode(frame))
        closer = () => {
          try {
            controller.close()
          } catch {
            // 已经关闭：收口幂等
          }
        }
      },
    })
    const response = sseResponse(stream)
    const stubFetch = vi.fn((_input: unknown, init?: { signal?: AbortSignal }) => {
      const onAbort = () => closer?.()
      const signal = init?.signal
      if (signal?.aborted) onAbort()
      else signal?.addEventListener("abort", onAbort, { once: true })
      return Promise.resolve(response)
    })
    return { response, stubFetch }
  }

  it("queueTimeoutMs 内没有任何执行证据帧：精确中止并给出「排队超时」专用提示", async () => {
    vi.useFakeTimers()
    const hang = abortableHangStream()
    vi.stubGlobal("fetch", hang.stubFetch)

    const pending = connectJobSse("/api/tasks/j1/events", () => undefined, {
      queueTimeoutMs: 500,
    })
    const settled = pending.then(
      () => "resolved" as const,
      (reason: unknown) => reason,
    )
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(500)
    const outcome = await settled
    vi.useRealTimers()

    expect(outcome).toBeInstanceOf(Error)
    expect((outcome as Error).message).toContain("排队超时")
    expect((outcome as Error).message).toContain("start_worker")
  })

  it("收到 running 状态帧即离开排队阶段：排队看门狗解除，业务空闲看门狗接管", async () => {
    vi.useFakeTimers()
    const hang = abortableHangStream([sseFrame("status", { status: "running" })])
    vi.stubGlobal("fetch", hang.stubFetch)

    const controller = new AbortController()
    const pending = connectJobSse("/api/tasks/j1/events", () => undefined, {
      queueTimeoutMs: 500,
      signal: controller.signal,
    })
    const settled = pending.then(
      () => "resolved" as const,
      (reason: unknown) => reason,
    )
    await vi.advanceTimersByTimeAsync(0)
    // 远超排队阈值：running 帧已解除排队看门狗，剩下的唯一定时器是业务空闲看门狗
    await vi.advanceTimersByTimeAsync(2_000)
    expect(vi.getTimerCount()).toBe(1)

    controller.abort()
    await vi.advanceTimersByTimeAsync(600)
    const outcome = await settled
    vi.useRealTimers()

    // 用户主动 abort 走 AbortError 收场（connectJobSse 的信号优先级最高），
    // 绝不能被误判成「排队超时」——两种失败的处置方式不同。
    expect(outcome).toBeInstanceOf(DOMException)
    expect((outcome as DOMException).name).toBe("AbortError")
    expect((outcome as Error).message).not.toContain("排队超时")
  })
})

describe("A5 正常 EOF 但没收到结算", () => {
  it("抛原有「中断」文案，且不沾超时文案（两种失败严格区分）", async () => {
    const customInterrupt = "连接中断，还没收到结算"
    const error = await consumeSseStream(
      sseResponse(closedStream([sseFrame("tick", { n: 1 })])),
      neverSettles,
      customInterrupt,
      { requireSettled: true, idleTimeoutMs: 60_000 },
    ).then(
      () => null,
      (reason: unknown) => reason,
    )

    expect(error).toBeInstanceOf(Error)
    expect((error as Error).message).toBe(customInterrupt)
    expect((error as Error).message).not.toContain("没有收到任何数据")
    expect((error as Error).message).not.toContain("刷新页面就能看到结果")
  })
})

describe("A6 空闲阈值的人话文案（经公开 idleTimeoutMs 选项驱动）", () => {
  const timeoutMessageOf = async (idleTimeoutMs: number): Promise<string> => {
    vi.useFakeTimers()
    const hang = hangingStream()
    const pending = consumeSseStream(hang.response, neverSettles, INTERRUPT_TEXT, { idleTimeoutMs })
    // 先挂上 handler，避免 fake timers 推进期间出现无人接管的 rejection
    const settled = pending.then(
      () => "resolved" as const,
      (reason: unknown) => reason,
    )
    await vi.advanceTimersByTimeAsync(idleTimeoutMs)
    const outcome = await settled
    vi.useRealTimers()
    expect(outcome).toBeInstanceOf(Error)
    return (outcome as Error).message
  }

  it("180_000 → 「3 分钟」", async () => {
    expect(await timeoutMessageOf(180_000)).toBe(
      "连接超过 3 分钟没有收到任何数据，已停止等待。如果后台其实已经完成，刷新页面就能看到结果。",
    )
  })

  it("30_000 → 「30 秒」", async () => {
    expect(await timeoutMessageOf(30_000)).toBe(
      "连接超过 30 秒没有收到任何数据，已停止等待。如果后台其实已经完成，刷新页面就能看到结果。",
    )
  })

  it("300 → 「300 毫秒」", async () => {
    expect(await timeoutMessageOf(300)).toBe(
      "连接超过 300 毫秒没有收到任何数据，已停止等待。如果后台其实已经完成，刷新页面就能看到结果。",
    )
  })

  it("不传 idleTimeoutMs 时默认阈值是 3 分钟（SSE 长任务口径）", async () => {
    expect(await timeoutMessageOf(180_000)).toContain("连接超过 3 分钟")

    vi.useFakeTimers()
    const hang = hangingStream()
    const pending = consumeSseStream(hang.response, neverSettles, INTERRUPT_TEXT)
    const settled = pending.then(
      () => "resolved" as const,
      (reason: unknown) => reason,
    )
    // 默认阈值没到之前不得提前失败
    await vi.advanceTimersByTimeAsync(179_000)
    expect(vi.getTimerCount()).toBe(1)
    await vi.advanceTimersByTimeAsync(1_000)
    const outcome = await settled
    vi.useRealTimers()
    expect(outcome).toBeInstanceOf(Error)
    expect((outcome as Error).message).toContain("连接超过 3 分钟没有收到任何数据")
  })

  it("规划 job 事件流默认放宽到 10 分钟；看门狗超时按游标重连而不是上抛", async () => {
    vi.useFakeTimers()
    // 首连先发一帧 progress（执行证据）：排队看门狗解除，业务空闲看门狗（600s）接管
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(async () => oneFrameThenHang().response)
      .mockImplementation(async () => sseResponse(closedStream([sseFrame("error", { error: "late" })])))
    vi.stubGlobal("fetch", fetchMock)

    const pending = api.streamChapterPlanJob("J1", "D:/d", 0, () => undefined)
    const settled = pending.then(
      () => "resolved" as const,
      (reason: unknown) => reason,
    )
    // fetch + consumeSseStream 都是异步链：等看门狗真的挂上再推进时间
    for (let guard = 0; guard < 20 && vi.getTimerCount() === 0; guard += 1) {
      await vi.advanceTimersByTimeAsync(0)
    }
    expect(vi.getTimerCount()).toBe(1)

    // 10 分钟空闲看门狗触发 → 视为瞬断 → 退避重连 → 第二次连接直接终态结算
    await vi.advanceTimersByTimeAsync(600_000)
    await vi.advanceTimersByTimeAsync(500)

    const outcome = await settled
    vi.useRealTimers()
    expect(outcome).toBe("resolved")
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })
})

describe("A7 锁失效判定 isStaleLock（互斥保护保留）", () => {
  const STALE_MS = 900_000

  function lockOf(startedAt: number, abort = false) {
    const controller = new AbortController()
    if (abort) controller.abort()
    return { controller, startedAt }
  }

  it("刚创建的锁不算失效：正跑着的请求仍然互斥，同一时刻只有一个大模型请求", () => {
    const now = 1_000_000
    expect(isStaleLock(lockOf(now), STALE_MS, now)).toBe(false)
  })

  it("已 abort 的锁算失效：本地已停止等待，允许新请求接管", () => {
    const now = 1_000_000
    expect(isStaleLock(lockOf(now, true), STALE_MS, now)).toBe(true)
  })

  it("恰好活了 staleMs：算失效（>= 边界）", () => {
    const now = 1_000_000
    expect(isStaleLock(lockOf(now - STALE_MS), STALE_MS, now)).toBe(true)
  })

  it("活了 staleMs-1：还没到阈值，不算失效", () => {
    const now = 1_000_000
    expect(isStaleLock(lockOf(now - STALE_MS + 1), STALE_MS, now)).toBe(false)
  })
})
/* ------------------------------------------------------------------ *
 * A8 空闲超时（前端放弃等待）后必须真正取消服务端任务
 *
 * 现场故障：模型侧一个字节都不吐 → 前端 3 分钟空闲超时放弃等待，但服务端那次调用
 * 仍在 running（孤儿任务），一直占着该章的生成锁，用户点「重试这一章」撞 409。
 * 修复点：看门狗触发时向 `/api/llm/cancel` 发一次取消（带 request_id 与 reason），
 * 短超时 + 失败静默，且**不改变**原超时错误的文案与类型。
 * ------------------------------------------------------------------ */

/** 3 分钟空闲超时的原文（一个字符都不能变） */
const IDLE_TIMEOUT_TEXT =
  "连接超过 3 分钟没有收到任何数据，已停止等待。如果后台其实已经完成，刷新页面就能看到结果。"

/** 取消接口的 JSON 答复 */
function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  })
}

/** 推一帧后挂住：服务端给了 request_started 却再也不发数据 */
function frameThenHang(
  event: string,
  data: Record<string, unknown>,
): { response: Response; cancelled: () => boolean } {
  let cancelCount = 0
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode(sseFrame(event, data)))
      // 不 close：后续 read() 永久挂起，只有看门狗能让它收尾
    },
    cancel() {
      cancelCount += 1
    },
  })
  return { response: sseResponse(stream), cancelled: () => cancelCount > 0 }
}

type FetchCall = { url: string; body: Record<string, unknown> | undefined }

/**
 * 桩 fetch：流请求返回给定 Response，取消请求走 cancelOf；
 * 所有调用（含请求体）按顺序记录，供断言「调用几次、带了什么」。
 */
function stubStudioFetch(
  streamResponse: Response,
  cancelOf?: (init?: RequestInit) => Response | Promise<Response>,
): FetchCall[] {
  const calls: FetchCall[] = []
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined
      calls.push({ url, body: body as Record<string, unknown> | undefined })
      if (url === "/api/llm/cancel") {
        return cancelOf
          ? cancelOf(init)
          : jsonResponse({ ok: true, accepted: true, status: "cancel_requested", known: true })
      }
      return streamResponse
    }),
  )
  return calls
}

function requestOf(overrides: Partial<LLMRequestOptions> = {}): LLMRequestOptions {
  return { requestId: "req-sent-1", signal: new AbortController().signal, ...overrides }
}

/** 推进微任务链（fake timers 下 fetch / json / cancel 之间有多层 await） */
async function settleMicrotasks(rounds = 20): Promise<void> {
  for (let i = 0; i < rounds; i += 1) await vi.advanceTimersByTimeAsync(0)
}

/** 等看门狗真的挂上（fetch → 读帧 → armIdleTimer 是一条异步链） */
async function waitForWatchdog(): Promise<void> {
  for (let guard = 0; guard < 50 && vi.getTimerCount() === 0; guard += 1) {
    await vi.advanceTimersByTimeAsync(0)
  }
}

describe("A8 空闲超时 → 取消服务端任务", () => {
  it("放弃等待时调用 /api/llm/cancel 恰好 1 次（request_id 取流内回传 + 原因），原超时错误照旧抛出", async () => {
    vi.useFakeTimers()
    const hang = frameThenHang("request_started", { request_id: "srv-req-9" })
    const calls = stubStudioFetch(hang.response)
    const phases: string[] = []

    const pending = api.generateStoryboardStream(1, "", "D:/d", () => undefined, requestOf({
      onIdleAbandon: (phase) => phases.push(phase),
    }))
    const settled = pending.then(
      () => null,
      (reason: unknown) => reason,
    )
    await waitForWatchdog()
    expect(vi.getTimerCount()).toBe(1)

    await vi.advanceTimersByTimeAsync(180_000)
    const error = await settled
    await settleMicrotasks()

    // 原错误一字不差、类型仍是 Error：取消只是旁路，不改写已放弃的事实
    expect(error).toBeInstanceOf(Error)
    expect((error as Error).message).toBe(IDLE_TIMEOUT_TEXT)
    expect(hang.cancelled()).toBe(true)

    const cancels = calls.filter((call) => call.url === "/api/llm/cancel")
    expect(cancels).toHaveLength(1)
    expect(cancels[0].body).toEqual({
      project: "D:/d",
      request_id: "srv-req-9",
      reason: "客户端空闲超时放弃等待",
    })
    expect(phases).toEqual(["notified", "accepted"])
    vi.useRealTimers()
  })

  it("流内没回传 request_id 时用「本次真正发出去的 id」（不是伪造），仍只发一次", async () => {
    vi.useFakeTimers()
    const hang = hangingStream()
    const calls = stubStudioFetch(hang.response)

    const pending = api.generateStoryboardStream(1, "", "D:/d", () => undefined, requestOf({
      requestId: "req-sent-42",
    }))
    const settled = pending.then(
      () => null,
      (reason: unknown) => reason,
    )
    await waitForWatchdog()
    await vi.advanceTimersByTimeAsync(180_000)
    const error = await settled
    await settleMicrotasks()

    expect((error as Error).message).toBe(IDLE_TIMEOUT_TEXT)
    const cancels = calls.filter((call) => call.url === "/api/llm/cancel")
    expect(cancels).toHaveLength(1)
    expect(cancels[0].body?.request_id).toBe("req-sent-42")
    expect(cancels[0].body?.reason).toBe(IDLE_ABANDON_CANCEL_REASON)
    vi.useRealTimers()
  })

  it("写剧本入口（用户现场那条链路）放弃等待时同样带 project 与 request_id 取消", async () => {
    vi.useFakeTimers()
    const hang = frameThenHang("request_started", { request_id: "srv-script-1" })
    const calls = stubStudioFetch(hang.response)

    const pending = api.initDramaPipelineStream({
      name: "剧目",
      novel_text: "正文",
      style_base: "写实",
      style_group: "默认",
      chapter: 1,
      dramaPath: "D:/d",
    }, () => undefined, requestOf())
    const settled = pending.then(
      () => null,
      (reason: unknown) => reason,
    )
    await waitForWatchdog()
    await vi.advanceTimersByTimeAsync(180_000)
    const error = await settled
    await settleMicrotasks()

    expect((error as Error).message).toBe(IDLE_TIMEOUT_TEXT)
    const cancels = calls.filter((call) => call.url === "/api/llm/cancel")
    expect(cancels).toHaveLength(1)
    expect(cancels[0].body).toEqual({
      project: "D:/d",
      request_id: "srv-script-1",
      reason: "客户端空闲超时放弃等待",
    })
    vi.useRealTimers()
  })

  it("正常完成：一次取消都不发", async () => {
    const calls = stubStudioFetch(
      sseResponse(closedStream([
        sseFrame("request_started", { request_id: "srv-ok" }),
        sseFrame("text", { text: "第一场" }),
        sseFrame("done", { ok: true }),
      ])),
    )
    const final = await api.generateStoryboardStream(1, "", "D:/d", () => undefined, requestOf())
    expect(final).toEqual({ ok: true })
    expect(calls.filter((call) => call.url === "/api/llm/cancel")).toHaveLength(0)
  })

  it("用户主动取消（已发过取消）：空闲路径不重复调用取消接口", async () => {
    vi.useFakeTimers()
    const hang = frameThenHang("request_started", { request_id: "srv-cancel" })
    const calls = stubStudioFetch(hang.response)

    const pending = api.generateStoryboardStream(1, "", "D:/d", () => undefined, requestOf({
      isCancellationConfirmed: () => true,
    }))
    const settled = pending.then(
      () => null,
      (reason: unknown) => reason,
    )
    await waitForWatchdog()
    await vi.advanceTimersByTimeAsync(180_000)
    const error = await settled
    await settleMicrotasks()

    expect((error as Error).message).toBe(IDLE_TIMEOUT_TEXT)
    expect(calls.filter((call) => call.url === "/api/llm/cancel")).toHaveLength(0)
    vi.useRealTimers()
  })

  it("服务端主动关流（收到 cancelled）：抛取消错误，不发取消请求", async () => {
    const calls = stubStudioFetch(
      sseResponse(closedStream([sseFrame("cancelled", { cancelled: true })])),
    )
    await expect(
      api.generateStoryboardStream(1, "", "D:/d", () => undefined, requestOf()),
    ).rejects.toThrow("大模型请求已取消")
    expect(calls.filter((call) => call.url === "/api/llm/cancel")).toHaveLength(0)
  })

  it("连接被服务端关闭但没结算：抛原有中断错误，不发取消请求", async () => {
    const calls = stubStudioFetch(
      sseResponse(closedStream([sseFrame("progress", { n: 1 })])),
    )
    await expect(
      api.generateStoryboardStream(1, "", "D:/d", () => undefined, requestOf()),
    ).rejects.toThrow("流式响应中断")
    expect(calls.filter((call) => call.url === "/api/llm/cancel")).toHaveLength(0)
  })
})

describe("A9 取消接口失败必须静默（不得改写超时错误、不得再卡住页面）", () => {
  it("取消接口 500：超时错误照旧抛出，通知相位以 failed 收尾", async () => {
    vi.useFakeTimers()
    const hang = frameThenHang("request_started", { request_id: "srv-500" })
    const calls = stubStudioFetch(hang.response, () => jsonResponse({ ok: false, error: "取消服务内部错误" }, 500))
    const phases: string[] = []

    const pending = api.generateStoryboardStream(1, "", "D:/d", () => undefined, requestOf({
      onIdleAbandon: (phase) => phases.push(phase),
    }))
    const settled = pending.then(
      () => null,
      (reason: unknown) => reason,
    )
    await waitForWatchdog()
    await vi.advanceTimersByTimeAsync(180_000)
    const error = await settled
    await settleMicrotasks()

    expect((error as Error).message).toBe(IDLE_TIMEOUT_TEXT)
    expect(calls.filter((call) => call.url === "/api/llm/cancel")).toHaveLength(1)
    expect(phases).toEqual(["notified", "failed"])
    vi.useRealTimers()
  })

  it("取消接口一直不答复：4 秒短超时自行放弃，原来的超时错误仍然抛得出", async () => {
    vi.useFakeTimers()
    const hang = frameThenHang("request_started", { request_id: "srv-hang" })
    const calls = stubStudioFetch(
      hang.response,
      (init) =>
        new Promise<Response>((_resolve, reject) => {
          // 只认 signal 的 abort：模拟「取消接口本身挂死」
          init?.signal?.addEventListener("abort", () => {
            reject(new DOMException("aborted", "AbortError"))
          })
        }),
    )
    const phases: string[] = []

    const pending = api.generateStoryboardStream(1, "", "D:/d", () => undefined, requestOf({
      onIdleAbandon: (phase) => phases.push(phase),
    }))
    const settled = pending.then(
      () => null,
      (reason: unknown) => reason,
    )
    await waitForWatchdog()
    await vi.advanceTimersByTimeAsync(180_000)
    // 超时错误不能被挂死的取消接口拖延：必须在取消请求结束之前就已经抛出
    const error = await settled
    expect((error as Error).message).toBe(IDLE_TIMEOUT_TEXT)

    // 4 秒短超时到点后自行 abort，静默收尾
    await vi.advanceTimersByTimeAsync(4_000)
    await settleMicrotasks()
    expect(phases).toEqual(["notified", "failed"])
    expect(calls.filter((call) => call.url === "/api/llm/cancel")).toHaveLength(1)
    vi.useRealTimers()
  })
})

describe("A10 没有 request_id 时不得伪造", () => {
  it("consumeSseStream 如实上报 null（流内没有 request_id）", async () => {
    vi.useFakeTimers()
    const hang = oneFrameThenHang()
    const notices: Array<{ requestId: string | null }> = []
    const pending = consumeSseStream(hang.response, neverSettles, INTERRUPT_TEXT, {
      idleTimeoutMs: 300,
      onIdleTimeout: (notice) => notices.push(notice),
    })
    const settled = pending.then(
      () => null,
      (reason: unknown) => reason,
    )
    await vi.advanceTimersByTimeAsync(300)
    await settled

    expect(notices).toEqual([{ requestId: null }])
    vi.useRealTimers()
  })

  it("consumeSseStream 优先上报 request_started 里的 request_id", async () => {
    vi.useFakeTimers()
    const hang = frameThenHang("request_started", { request_id: "srv-echo" })
    const notices: Array<{ requestId: string | null }> = []
    const pending = consumeSseStream(hang.response, neverSettles, INTERRUPT_TEXT, {
      idleTimeoutMs: 300,
      onIdleTimeout: (notice) => notices.push(notice),
    })
    const settled = pending.then(
      () => null,
      (reason: unknown) => reason,
    )
    await vi.advanceTimersByTimeAsync(300)
    await settled

    expect(notices).toEqual([{ requestId: "srv-echo" }])
    vi.useRealTimers()
  })

  it("两个来源都没有 → 不伪造：不发取消请求，相位为 skipped", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ ok: true }))
    vi.stubGlobal("fetch", fetchMock)
    const phases: string[] = []

    const outcome = await notifyCancellationAfterIdleTimeout({
      url: "/api/llm/cancel",
      requestId: resolveIdleAbandonRequestId(undefined, "   "),
      project: "D:/d",
      onOutcome: (phase) => phases.push(phase),
    })

    expect(outcome).toBe("skipped")
    expect(phases).toEqual(["skipped"])
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("解析优先级：流内回传值优先；都空时为 null（永不返回空串）", () => {
    expect(resolveIdleAbandonRequestId("srv-1", "req-sent")).toBe("srv-1")
    expect(resolveIdleAbandonRequestId(null, "req-sent")).toBe("req-sent")
    expect(resolveIdleAbandonRequestId("  ", "  ")).toBeNull()
    expect(resolveIdleAbandonRequestId(undefined, undefined)).toBeNull()
  })
})

describe("A11 状态条文案不得谎报取消成功", () => {
  it("未确认 + 已发出通知：只说「已通知」，不说已取消成功", () => {
    const text = llmOperationStatusText("unconfirmed", "notified")
    expect(text).toContain("已通知服务端停止这次生成")
    expect(text).not.toContain("已取消")
  })

  it("服务端受理才可以说已受理；其余失败路径如实说明", () => {
    expect(llmOperationStatusText("unconfirmed", "accepted")).toContain("服务端已受理")
    expect(llmOperationStatusText("unconfirmed", "failed")).toContain("没有送达服务端")
    expect(llmOperationStatusText("unconfirmed", "skipped")).toBe(
      "本地已停止等待，服务端取消状态未确认。",
    )
    expect(llmOperationStatusText("unconfirmed", "none")).toBe(
      "本地已停止等待，服务端取消状态未确认。",
    )
  })

  it("其它状态文案保持原样", () => {
    expect(llmOperationStatusText("idle")).toBe("")
    expect(llmOperationStatusText("running")).toBe("")
    expect(llmOperationStatusText("cancelling")).toBe("正在向服务端发送取消信号…")
    expect(llmOperationStatusText("cancelled")).toBe(
      "请求已取消。已写入结果与已产生费用不会回滚。",
    )
  })
})
describe("connectGlobalTaskSse：观察者契约（永不放弃 / 4xx 即停 / 游标续传）", () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.useRealTimers()
  })

  it("瞬断退避重连不设上限：30 次失败（超过旧实现 24 次死亡线）后仍在重试，恢复后继续收帧", async () => {
    vi.useFakeTimers()
    const controller = new AbortController()
    let calls = 0
    const fetchMock = vi.fn(async () => {
      calls += 1
      if (calls <= 30) throw new TypeError("network down")
      return sseResponse(closedStream([sseFrame("task_update", { n: calls })]))
    })
    vi.stubGlobal("fetch", fetchMock)

    const pending = connectGlobalTaskSse(
      undefined,
      () => undefined,
      { signal: controller.signal },
    )
    const settled = pending.then(
      () => "resolved" as const,
      (reason: unknown) => reason,
    )
    for (let guard = 0; guard < 20 && fetchMock.mock.calls.length === 0; guard += 1) {
      await vi.advanceTimersByTimeAsync(0)
    }
    while (fetchMock.mock.calls.length < 31) {
      await vi.advanceTimersByTimeAsync(10_000)
    }
    // 一次 10s 推进会连发多个短退避计时器，所以只锁下界：跨过旧实现 24 次死亡线仍在重试
    expect(fetchMock.mock.calls.length).toBeGreaterThanOrEqual(31)

    controller.abort()
    await vi.advanceTimersByTimeAsync(10_000)
    expect(await settled).toBe("resolved")
  })

  it("确定性 4xx 直接停：不重试、不抛错（轮询对账仍然兜底）", async () => {
    const fetchMock = vi.fn(async () =>
      new Response(JSON.stringify({ detail: "任务不存在" }), {
        status: 404,
        headers: { "Content-Type": "application/json" },
      }),
    )
    vi.stubGlobal("fetch", fetchMock)
    await expect(connectGlobalTaskSse(undefined, () => undefined)).resolves.toBeUndefined()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it("重连携带 Last-Event-ID 与 after 游标（断点续传）", async () => {
    vi.useFakeTimers()
    const controller = new AbortController()
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(async () =>
        sseResponse(closedStream(['id: 5\nevent: snapshot\ndata: {"cursor":5}\n\n'])),
      )
      .mockImplementationOnce(async () =>
        sseResponse(closedStream(['id: 6\nevent: task_update\ndata: {"project":"2"}\n\n'])),
      )
    vi.stubGlobal("fetch", fetchMock)
    const events: Array<[string, unknown]> = []
    const pending = connectGlobalTaskSse("D:/drama", (event, data) => events.push([event, data]), {
      signal: controller.signal,
    })
    const settled = pending.then(
      () => "resolved" as const,
      (reason: unknown) => reason,
    )
    for (let guard = 0; guard < 20 && fetchMock.mock.calls.length === 0; guard += 1) {
      await vi.advanceTimersByTimeAsync(0)
    }
    while (fetchMock.mock.calls.length < 2) {
      await vi.advanceTimersByTimeAsync(10_000)
    }

    expect(events).toEqual([
      ["snapshot", { cursor: 5 }],
      ["task_update", { project: "2" }],
    ])
    const [secondUrl, secondInit] = fetchMock.mock.calls[1] as [string, RequestInit]
    expect(secondUrl).toContain("/api/tasks/events?project=D%3A%2Fdrama&after=5")
    expect((secondInit.headers as Record<string, string>)["Last-Event-ID"]).toBe("5")

    controller.abort()
    await vi.advanceTimersByTimeAsync(10_000)
    expect(await settled).toBe("resolved")
  })
})

describe("useActiveJobAttach：可重附着阶段集合", () => {
  it("chapter_direct 可接回（章节规划 F5 后不再与事件流脱钩）", () => {
    expect(ATTACHABLE_STAGES.has("chapter_direct")).toBe(true)
    expect(ATTACHABLE_STAGES.has("script_draft")).toBe(true)
  })
})
