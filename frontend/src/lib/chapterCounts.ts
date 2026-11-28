/**
 * 「我的剧目」页的章节数取数内核（C-PICK-DATA@1）。
 *
 * 从 PickPage.tsx 抽出的纯逻辑，目的是让缓存/并发/重试口径可以脱离 DOM 做单测：
 * 1. 缓存键 = 剧目路径 trim + 小写，页面会话内有效；
 * 2. 全局在途上限 4，跨多次渲染/挂载共享同一个信号量；
 * 3. 同 key 并发去重，只打一次后端；
 * 4. 失败按「章节待识别」(null) 处理，30 秒 TTL 内不重试，成功后不再过期；
 * 5. `has_source === false` 直接短路，不打 400 噪音请求。
 *
 * 全部函数零 DOM 依赖：组件侧只保留 hook 壳。
 */

/**
 * 章节数读路径：与「原著与章节」屏同一个物化目录接口（ETag/304）。
 * 绝不能再走 POST `/api/novel/parse-chapters`：那是导入/换书时的写路径，
 * 会把整本原著重新切章并重写 N 个切片文件（每次页面会话都触发一次）。
 */
export const CHAPTER_ENDPOINT = "/api/novel/chapters"
/** 同一时刻最多 4 个在途请求，避免一屏卡片把本地服务打满 */
export const MAX_CHAPTER_REQUESTS = 4
/** 识别失败只挡 30 秒：用户补完原著再回来时还能重新识别 */
export const CHAPTER_RETRY_AFTER_MS = 30_000

/** 组件只关心这两个字段；其余 DramaInfo 字段与本模块无关。 */
export interface ChapterCountSource {
  path: string
  workspace_status?: { has_source: boolean } | undefined
}

export interface ChapterCountTarget {
  path: string
  /** 明确为 false 时才短路；undefined 视为「后端没给结论」，照常请求 */
  hasSource?: boolean
}

interface ChapterCacheEntry {
  /** null 表示"没识别出来"，卡片显示「章节待识别」，绝不用 0 冒充 */
  chapters: number | null
  at: number
}

export interface ChapterCountsLoader {
  /** 读一个剧目的章节数；未命中缓存时走网络，同 key 自动去重 */
  load(key: string, path: string): Promise<number | null>
  /** 当前已拿到并发名额的请求数，用于验证上限 */
  inFlightCount(): number
}

export interface ChapterCountsLoaderOptions {
  /** 取数实现；默认 POST `CHAPTER_ENDPOINT`。测试注入假实现避免真实网络 */
  fetchCount?: (path: string) => Promise<number | null>
  /** 时间源；默认 `Date.now`，测试注入可控时钟验证 TTL */
  now?: () => number
  maxConcurrent?: number
  retryAfterMs?: number
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

function asNumber(value: unknown): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null
  if (typeof value === "string" && value.trim()) {
    const parsed = Number(value)
    return Number.isFinite(parsed) ? parsed : null
  }
  return null
}

/**
 * 后端口径收敛：只有正整数才算识别成功。
 * 0 / 负数 / 非法值一律回 null（渲染层显示「章节待识别」），避免用 0 冒充结果。
 */
export function normalizeChapterCount(value: unknown): number | null {
  const parsed = asNumber(value)
  if (parsed === null || parsed <= 0) return null
  return Math.floor(parsed)
}

/** `{chapters_count}` → 章节数；payload 不是对象或缺字段时返回 null。 */
export function readChaptersCount(payload: unknown): number | null {
  const root = asRecord(payload)
  if (!root) return null
  return normalizeChapterCount(root.chapters_count)
}

/** 缓存键就用剧目路径（大小写无关），与「原著与章节」屏的 project 参数一致。 */
export function chapterKeyOf(path: string): string {
  return path.trim().toLowerCase()
}

/** 组件列表 → 取数目标；判定字段只取 `workspace_status.has_source`。 */
export function targetsOfDramas(dramas: readonly ChapterCountSource[]): ChapterCountTarget[] {
  return dramas.map((drama) => ({
    path: drama.path,
    hasSource: drama.workspace_status?.has_source,
  }))
}

/** 默认取数：读物化目录的 `chapters_count`，project 走 query，不触发任何写盘。 */
export async function defaultFetchChapterCount(path: string): Promise<number | null> {
  const response = await fetch(`${CHAPTER_ENDPOINT}?project=${encodeURIComponent(path.trim())}`, {
    method: "GET",
    headers: { Accept: "application/json" },
  })
  if (!response.ok) return null
  const payload: unknown = await response.json()
  return readChaptersCount(payload)
}

/**
 * 创建一个取数器。生产环境只创建一次（模块级单例），
 * 保证「在途 ≤ 4」由整个页面会话共享，而不是每次渲染各算一次。
 */
export function createChapterCountsLoader(
  options: ChapterCountsLoaderOptions = {},
): ChapterCountsLoader {
  const fetchCount = options.fetchCount ?? defaultFetchChapterCount
  const now = options.now ?? (() => Date.now())
  const retryAfterMs = options.retryAfterMs ?? CHAPTER_RETRY_AFTER_MS
  const maxConcurrent = Math.max(1, options.maxConcurrent ?? MAX_CHAPTER_REQUESTS)

  const cache = new Map<string, ChapterCacheEntry>()
  const inflight = new Map<string, Promise<number | null>>()

  // 信号量：release 时名额直接转交给排队者，在途数量保持不变
  let acquired = 0
  const waiters: Array<() => void> = []

  async function acquire(): Promise<void> {
    if (acquired < maxConcurrent) {
      acquired += 1
      return
    }
    await new Promise<void>((resolve) => waiters.push(resolve))
  }

  function release(): void {
    const next = waiters.shift()
    if (next) {
      next()
      return
    }
    acquired = Math.max(0, acquired - 1)
  }

  function load(key: string, path: string): Promise<number | null> {
    const cached = cache.get(key)
    // 成功结果永不过期；失败结果只挡 TTL，过点即可重试
    if (cached && (cached.chapters !== null || now() - cached.at < retryAfterMs)) {
      return Promise.resolve(cached.chapters)
    }

    const pending = inflight.get(key)
    if (pending) return pending

    const task = (async (): Promise<number | null> => {
      await acquire()
      try {
        return normalizeChapterCount(await fetchCount(path))
      } catch {
        // 单个卡片识别失败只降级该卡文案，不弹全局错误
        return null
      } finally {
        release()
      }
    })()

    inflight.set(key, task)

    return (async (): Promise<number | null> => {
      try {
        const chapters = await task
        cache.set(key, { chapters, at: now() })
        return chapters
      } finally {
        inflight.delete(key)
      }
    })()
  }

  return {
    load,
    inFlightCount: () => acquired,
  }
}

/** 页面会话内的共享实例：缓存与信号量都由它持有。 */
export const chapterCountsLoader = createChapterCountsLoader()

/**
 * 批量取章节数：每批最多 `batchSize` 个并行，批与批之间串行。
 * - 空路径直接忽略（没有 book 就没有可识别的对象）；
 * - `hasSource === false` 的剧目返回 null 且不发请求。
 * 返回条目顺序与输入顺序一致，便于直接合并进组件状态。
 */
export async function collectChapterCounts(
  loader: ChapterCountsLoader,
  targets: readonly ChapterCountTarget[],
  batchSize: number = MAX_CHAPTER_REQUESTS,
): Promise<Array<[string, number | null]>> {
  const usable = targets.filter((target) => target.path.trim() !== "")
  const size = Math.max(1, Math.floor(batchSize) || 1)
  const entries: Array<[string, number | null]> = []

  for (let start = 0; start < usable.length; start += size) {
    const batch = usable.slice(start, start + size)
    const results = await Promise.all(
      batch.map(async (target): Promise<[string, number | null]> => {
        const key = chapterKeyOf(target.path)
        // 明确没有原著的剧目不必打后端（400 是预期噪音），直接按"待识别"渲染
        if (target.hasSource === false) return [key, null]
        return [key, await loader.load(key, target.path.trim())]
      }),
    )
    entries.push(...results)
  }

  return entries
}

/** 值没变化时返回原 Map，避免组件多做一次无意义的重渲染。 */
export function mergeChapterCounts(
  previous: ReadonlyMap<string, number | null>,
  entries: ReadonlyArray<[string, number | null]>,
): ReadonlyMap<string, number | null> {
  let changed = false
  const next = new Map(previous)
  for (const [key, chapters] of entries) {
    if (next.has(key) && next.get(key) === chapters) continue
    next.set(key, chapters)
    changed = true
  }
  return changed ? next : previous
}