import { afterEach, describe, expect, it, vi } from "vitest"

import {
  chapterCountsLoader,
  chapterKeyOf,
  CHAPTER_ENDPOINT,
  CHAPTER_RETRY_AFTER_MS,
  collectChapterCounts,
  createChapterCountsLoader,
  defaultFetchChapterCount,
  MAX_CHAPTER_REQUESTS,
  mergeChapterCounts,
  normalizeChapterCount,
  readChaptersCount,
  targetsOfDramas,
} from "@/lib/chapterCounts"
import type { ChapterCountTarget } from "@/lib/chapterCounts"

/**
 * C-PICK-DATA@1「我的剧目」章节数取数内核单测。
 *
 * 被测逻辑在原 PickPage.tsx 内是未导出的模块级状态（缓存/信号量/inflight），
 * node 环境下无法直测，故按写集约定抽到 `src/lib/chapterCounts.ts` 后在此验证：
 * ① 缓存键 = 路径 trim + 小写；
 * ② 同 key 并发去重，全局在途 ≤ 4；
 * ③ 失败 30 秒 TTL 内不重试、成功永不过期；
 * ④ `has_source === false` 直接短路不发请求；
 * ⑤ 0 / 非法值一律按「章节待识别」(null)，绝不用 0 冒充。
 *
 * 全部用例零网络、零 DOM：fetch 由 `fetchCount` 注入，时间由 `now` 注入。
 */

interface Deferred<T> {
  promise: Promise<T>
  resolve: (value: T) => void
}

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

/** 让已排队的微任务/定时器跑一轮，用于观察并发窗口内真实发生的请求数。 */
function tick(): Promise<void> {
  return new Promise<void>((resolve) => setTimeout(resolve, 0))
}

function target(path: string, hasSource?: boolean): ChapterCountTarget {
  return { path, hasSource }
}

describe("缓存键：路径 trim + 小写", () => {
  it("大小写与首尾空格不同的同一路径映射到同一个键", () => {
    expect(chapterKeyOf("  D:\\Novels\\Rain.TXT  ")).toBe("d:\\novels\\rain.txt")
    expect(chapterKeyOf("d:/novels/rain.txt")).toBe("d:/novels/rain.txt")
  })

  it("空串与纯空白都归一为空串", () => {
    expect(chapterKeyOf("")).toBe("")
    expect(chapterKeyOf("   ")).toBe("")
  })
})

describe("readChaptersCount：解析后端 chapters_count", () => {
  it("数字与数字串都接受，小数向下取整", () => {
    expect(readChaptersCount({ chapters_count: 12 })).toBe(12)
    expect(readChaptersCount({ chapters_count: "7" })).toBe(7)
    expect(readChaptersCount({ chapters_count: " 8 " })).toBe(8)
    expect(readChaptersCount({ chapters_count: 12.9 })).toBe(12)
  })

  it("0 / 负数 / 非法串 / 缺字段一律回 null（绝不用 0 冒充结果）", () => {
    expect(readChaptersCount({ chapters_count: 0 })).toBeNull()
    expect(readChaptersCount({ chapters_count: -3 })).toBeNull()
    expect(readChaptersCount({ chapters_count: "0" })).toBeNull()
    expect(readChaptersCount({ chapters_count: "abc" })).toBeNull()
    expect(readChaptersCount({})).toBeNull()
  })

  it("payload 不是对象或为数组时回 null", () => {
    expect(readChaptersCount(null)).toBeNull()
    expect(readChaptersCount("12")).toBeNull()
    expect(readChaptersCount([{ chapters_count: 12 }])).toBeNull()
  })

  it("NaN / Infinity 不算有效章节数", () => {
    expect(normalizeChapterCount(Number.NaN)).toBeNull()
    expect(normalizeChapterCount(Number.POSITIVE_INFINITY)).toBeNull()
  })
})

describe("loader：成功路径与缓存", () => {
  it("首次请求写入缓存，二次读取不再打后端", async () => {
    const fetchCount = vi.fn<(path: string) => Promise<number | null>>().mockResolvedValue(18)
    const loader = createChapterCountsLoader({ fetchCount })

    expect(await loader.load("d:/novel/a.txt", "D:/Novel/A.txt")).toBe(18)
    expect(await loader.load("d:/novel/a.txt", "D:/Novel/A.txt")).toBe(18)

    expect(fetchCount).toHaveBeenCalledTimes(1)
    expect(fetchCount).toHaveBeenCalledWith("D:/Novel/A.txt")
  })

  it("成功结果永不过期：过很久仍命中缓存", async () => {
    let nowValue = 0
    const fetchCount = vi.fn<(path: string) => Promise<number | null>>().mockResolvedValue(9)
    const loader = createChapterCountsLoader({ fetchCount, now: () => nowValue })

    expect(await loader.load("k", "P")).toBe(9)
    nowValue = CHAPTER_RETRY_AFTER_MS * 100

    expect(await loader.load("k", "P")).toBe(9)
    expect(fetchCount).toHaveBeenCalledTimes(1)
  })

  it("fetch 返回 0 或负数时统一按「待识别」处理", async () => {
    const zeroLoader = createChapterCountsLoader({
      fetchCount: vi.fn<(path: string) => Promise<number | null>>().mockResolvedValue(0),
    })
    expect(await zeroLoader.load("k", "P")).toBeNull()

    const negativeLoader = createChapterCountsLoader({
      fetchCount: vi.fn<(path: string) => Promise<number | null>>().mockResolvedValue(-2),
    })
    expect(await negativeLoader.load("k", "P")).toBeNull()
  })

  it("fetch 抛异常时降级为 null，不向外抛", async () => {
    const loader = createChapterCountsLoader({
      fetchCount: vi.fn<(path: string) => Promise<number | null>>().mockRejectedValue(
        new Error("network down"),
      ),
    })
    await expect(loader.load("k", "P")).resolves.toBeNull()
  })
})

describe("失败 TTL：30 秒内不重试，到点允许重试", () => {
  it("29_999ms 命中失败缓存，30_000ms 才重新请求", async () => {
    let nowValue = 0
    const fetchCount = vi
      .fn<(path: string) => Promise<number | null>>()
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce(12)
    const loader = createChapterCountsLoader({ fetchCount, now: () => nowValue })

    expect(await loader.load("k", "P")).toBeNull()

    nowValue = CHAPTER_RETRY_AFTER_MS - 1
    expect(await loader.load("k", "P")).toBeNull()
    expect(fetchCount).toHaveBeenCalledTimes(1)

    nowValue = CHAPTER_RETRY_AFTER_MS
    expect(await loader.load("k", "P")).toBe(12)
    expect(fetchCount).toHaveBeenCalledTimes(2)

    // 重试成功后覆盖为具体章节数，之后不再受 TTL 影响
    nowValue = CHAPTER_RETRY_AFTER_MS * 10
    expect(await loader.load("k", "P")).toBe(12)
    expect(fetchCount).toHaveBeenCalledTimes(2)
  })
})

describe("并发：同 key 去重 + 全局在途 ≤ 4", () => {
  it("同 key 并发只打一次后端，两个调用拿到同一结果", async () => {
    const gate = deferred<number | null>()
    const fetchCount = vi.fn<(path: string) => Promise<number | null>>(() => gate.promise)
    const loader = createChapterCountsLoader({ fetchCount })

    const first = loader.load("k", "P")
    const second = loader.load("k", "P")
    await tick()
    expect(fetchCount).toHaveBeenCalledTimes(1)

    gate.resolve(21)
    expect(await first).toBe(21)
    expect(await second).toBe(21)
    expect(fetchCount).toHaveBeenCalledTimes(1)
  })

  it("不同 key 同时在途不超过 4，第 5 个必须排队等名额", async () => {
    const gates = Array.from({ length: 5 }, () => deferred<number | null>())
    let active = 0
    let peak = 0
    const fetchCount = vi.fn(async (path: string): Promise<number | null> => {
      active += 1
      peak = Math.max(peak, active)
      try {
        return await gates[Number(path.slice(1))].promise
      } finally {
        active -= 1
      }
    })

    const loader = createChapterCountsLoader({ fetchCount })
    const loads = ["a", "b", "c", "d", "e"].map((key, index) =>
      loader.load(key, `p${index}`),
    )

    await tick()
    expect(fetchCount).toHaveBeenCalledTimes(MAX_CHAPTER_REQUESTS)
    expect(peak).toBe(MAX_CHAPTER_REQUESTS)
    expect(loader.inFlightCount()).toBe(MAX_CHAPTER_REQUESTS)

    // 释放一个名额后由第 5 个接棒，峰值不得上升
    gates[0].resolve(10)
    await tick()
    expect(fetchCount).toHaveBeenCalledTimes(5)
    expect(peak).toBe(MAX_CHAPTER_REQUESTS)

    for (let index = 1; index < gates.length; index += 1) gates[index].resolve(index * 10)
    const results = await Promise.all(loads)

    expect(results).toEqual([10, 10, 20, 30, 40])
    expect(loader.inFlightCount()).toBe(0)
  })

  it("inFlightCount 反映占用并在完成后归零", async () => {
    const gate = deferred<number | null>()
    const loader = createChapterCountsLoader({ fetchCount: () => gate.promise })

    const pending = loader.load("k", "P")
    await tick()
    expect(loader.inFlightCount()).toBe(1)

    gate.resolve(5)
    await pending
    expect(loader.inFlightCount()).toBe(0)
  })
})

describe("collectChapterCounts：批量取数与无原文短路", () => {
  it("has_source === false 不发请求，直接按「待识别」返回", async () => {
    const fetchCount = vi.fn<(path: string) => Promise<number | null>>().mockResolvedValue(9)
    const loader = createChapterCountsLoader({ fetchCount })

    const entries = await collectChapterCounts(loader, [
      target("D:/Novels/A.txt", false),
      target("D:/Novels/B.txt", true),
    ])

    expect(entries).toEqual([
      ["d:/novels/a.txt", null],
      ["d:/novels/b.txt", 9],
    ])
    expect(fetchCount).toHaveBeenCalledTimes(1)
    expect(fetchCount).toHaveBeenCalledWith("D:/Novels/B.txt")
  })

  it("has_source 缺失（undefined）不等于 false，照常请求", async () => {
    const fetchCount = vi.fn<(path: string) => Promise<number | null>>().mockResolvedValue(7)
    const loader = createChapterCountsLoader({ fetchCount })

    const entries = await collectChapterCounts(loader, [target("D:/Novel/A.txt")])

    expect(entries).toEqual([["d:/novel/a.txt", 7]])
    expect(fetchCount).toHaveBeenCalledWith("D:/Novel/A.txt")
  })

  it("空路径与纯空白路径被忽略，不产生条目也不发请求", async () => {
    const fetchCount = vi.fn<(path: string) => Promise<number | null>>().mockResolvedValue(3)
    const loader = createChapterCountsLoader({ fetchCount })

    const entries = await collectChapterCounts(loader, [target(""), target("   ")])

    expect(entries).toEqual([])
    expect(fetchCount).not.toHaveBeenCalled()
  })

  it("默认每批 4 个：6 个剧目时第 5、6 个等第一批结束才启动", async () => {
    const gates = Array.from({ length: 6 }, () => deferred<number | null>())
    let active = 0
    let peak = 0
    const fetchCount = vi.fn(async (path: string): Promise<number | null> => {
      active += 1
      peak = Math.max(peak, active)
      try {
        return await gates[Number(path.slice(1))].promise
      } finally {
        active -= 1
      }
    })
    const loader = createChapterCountsLoader({ fetchCount })
    const targets = Array.from({ length: 6 }, (_, index) => target(`P${index}`, true))

    const pending = collectChapterCounts(loader, targets)
    await tick()
    expect(fetchCount).toHaveBeenCalledTimes(MAX_CHAPTER_REQUESTS)
    expect(peak).toBe(MAX_CHAPTER_REQUESTS)

    for (let index = 0; index < MAX_CHAPTER_REQUESTS; index += 1) {
      gates[index].resolve((index + 1) * 10)
    }
    await tick()
    expect(fetchCount).toHaveBeenCalledTimes(6)

    gates[4].resolve(50)
    gates[5].resolve(60)
    const entries = await pending

    expect(entries).toEqual([
      ["p0", 10],
      ["p1", 20],
      ["p2", 30],
      ["p3", 40],
      ["p4", 50],
      ["p5", 60],
    ])
    expect(peak).toBe(MAX_CHAPTER_REQUESTS)
  })

  it("batchSize 非正数时退化为逐条串行", async () => {
    const gates = Array.from({ length: 3 }, () => deferred<number | null>())
    let active = 0
    let peak = 0
    const fetchCount = vi.fn(async (path: string): Promise<number | null> => {
      active += 1
      peak = Math.max(peak, active)
      try {
        return await gates[Number(path.slice(1))].promise
      } finally {
        active -= 1
      }
    })
    const loader = createChapterCountsLoader({ fetchCount })

    const pending = collectChapterCounts(
      loader,
      [target("P0", true), target("P1", true), target("P2", true)],
      0,
    )
    await tick()
    expect(fetchCount).toHaveBeenCalledTimes(1)
    expect(peak).toBe(1)

    gates[0].resolve(1)
    await tick()
    expect(fetchCount).toHaveBeenCalledTimes(2)

    gates[1].resolve(2)
    gates[2].resolve(3)
    expect(await pending).toEqual([
      ["p0", 1],
      ["p1", 2],
      ["p2", 3],
    ])
    expect(peak).toBe(1)
  })
})

describe("mergeChapterCounts：只在值变化时换引用", () => {
  it("新增或更新条目时返回新 Map，旧条目保留", () => {
    const previous = new Map<string, number | null>([
      ["a", 3],
      ["b", null],
    ])

    const next = mergeChapterCounts(previous, [
      ["a", 3],
      ["c", 8],
    ])

    expect(next).not.toBe(previous)
    expect([...next.entries()]).toEqual([
      ["a", 3],
      ["b", null],
      ["c", 8],
    ])
  })

  it("值完全一致时返回原引用，避免无意义重渲染", () => {
    const previous = new Map<string, number | null>([
      ["a", 3],
      ["b", null],
    ])

    expect(mergeChapterCounts(previous, [["a", 3], ["b", null]])).toBe(previous)
    expect(mergeChapterCounts(previous, [])).toBe(previous)
  })

  it("null → 具体章节数算变化", () => {
    const previous = new Map<string, number | null>([["a", null]])
    const next = mergeChapterCounts(previous, [["a", 12]])

    expect(next).not.toBe(previous)
    expect(next.get("a")).toBe(12)
  })
})

describe("targetsOfDramas：只取 path 与 has_source", () => {
  it("有 workspace_status 时映射 has_source，缺失时为 undefined", () => {
    expect(
      targetsOfDramas([
        { path: "A.txt", workspace_status: { has_source: false } },
        { path: "B.txt" },
      ]),
    ).toEqual([
      { path: "A.txt", hasSource: false },
      { path: "B.txt", hasSource: undefined },
    ])
  })
})

describe("defaultFetchChapterCount：请求形状与文本口径", () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it("POST parse-chapters，project 透传且 text 留空（读已落盘原著）", async () => {
    const fetchMock = vi.fn<(input: string, init: RequestInit) => Promise<Response>>()
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify({ chapters_count: 42 }), { status: 200 }),
    )
    vi.stubGlobal("fetch", fetchMock)

    await expect(defaultFetchChapterCount("D:/Novel/A.txt")).resolves.toBe(42)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe(CHAPTER_ENDPOINT)
    expect(init.method).toBe("POST")
    expect(init.headers).toEqual({
      "Content-Type": "application/json",
      Accept: "application/json",
    })
    expect(JSON.parse(String(init.body))).toEqual({ project: "D:/Novel/A.txt", text: "" })
  })

  it("非 2xx 时直接返回 null，不解析 body", async () => {
    const json = vi.fn<() => Promise<unknown>>()
    const fetchMock = vi
      .fn<(input: string, init: RequestInit) => Promise<Response>>()
      .mockResolvedValue({ ok: false, json } as unknown as Response)
    vi.stubGlobal("fetch", fetchMock)

    await expect(defaultFetchChapterCount("P")).resolves.toBeNull()
    expect(json).not.toHaveBeenCalled()
  })
})

describe("常量口径与模块单例", () => {
  it("并发上限 4、失败 TTL 30 秒，默认实例初始空闲", () => {
    expect(MAX_CHAPTER_REQUESTS).toBe(4)
    expect(CHAPTER_RETRY_AFTER_MS).toBe(30_000)
    expect(chapterCountsLoader.inFlightCount()).toBe(0)
  })
})