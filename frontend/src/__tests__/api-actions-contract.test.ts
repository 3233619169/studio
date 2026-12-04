/**
 * api/actions 传输契约测试（A1′ 用例 a）。
 *
 * 只打 mock fetch，不触真实网络。覆盖：
 * - get/post 的 path 拼接与 method；
 * - query 参数序列化、JSON body 序列化与 Content-Type；
 * - 非 2xx 的错误解包（FastAPI detail 对象 / 字符串 / 兜底）与 ApiError 形态。
 */
import { afterEach, describe, expect, it, vi } from "vitest"

import { api } from "@/api/actions"
import { ApiError } from "@/api/http"

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  })
}

interface CapturedRequest {
  url: string
  method: string
  headers: Headers
  rawBody: string | null
}

function captureFetch(response: Response) {
  const calls: CapturedRequest[] = []
  const handler = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    if (input instanceof Request) {
      const rawBody = input.body ? await input.text() : null
      calls.push({ url: input.url, method: input.method, headers: input.headers, rawBody })
    } else {
      const url = new URL(String(input), window.location.origin).toString()
      const rawBody = typeof init?.body === "string" ? init.body : null
      calls.push({
        url,
        method: init?.method ?? "GET",
        headers: new Headers(init?.headers ?? {}),
        rawBody,
      })
    }
    return response
  })
  vi.stubGlobal("fetch", handler)
  return { calls, handler }
}

async function bodyJson(req: CapturedRequest): Promise<Record<string, unknown>> {
  return req.rawBody ? (JSON.parse(req.rawBody) as Record<string, unknown>) : {}
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe("api/actions GET 契约", () => {
  it("getDramas：GET 打到 /api/dramas/list，无 body，原样返回 data", async () => {
    const { calls } = captureFetch(
      jsonResponse({ ok: true, dramas: [], active: { path: "/p", name: "剧目" } }),
    )

    const data = await api.getDramas()

    expect(calls).toHaveLength(1)
    const req = calls[0]
    expect(req.method).toBe("GET")
    expect(new URL(req.url).pathname).toBe("/api/dramas/list")
    expect(req.rawBody).toBeNull()
    expect(data).toEqual({ ok: true, dramas: [], active: { path: "/p", name: "剧目" } })
  })

  it("getChapterIndex：project 进入 query string", async () => {
    const { calls } = captureFetch(jsonResponse({ ok: true, chapters: [] }))

    await api.getChapterIndex("/proj/a-drama")

    const req = calls[0]
    expect(req.method).toBe("GET")
    const url = new URL(req.url)
    expect(url.pathname).toBe("/api/novel/chapters")
    expect(url.searchParams.get("project")).toBe("/proj/a-drama")
  })
})

describe("api/actions POST 契约", () => {
  it("switchDrama：POST /api/dramas/switch，body 同时带 path 与 project", async () => {
    const { calls } = captureFetch(jsonResponse({ ok: true, active_path: "/proj/a" }))

    await api.switchDrama("/proj/a")

    const req = calls[0]
    expect(req.method).toBe("POST")
    expect(new URL(req.url).pathname).toBe("/api/dramas/switch")
    expect(req.headers.get("content-type")).toContain("application/json")
    expect(await bodyJson(req)).toEqual({ path: "/proj/a", project: "/proj/a" })
  })

  it("parseChapters：正文与 project 序列化进 JSON body", async () => {
    const { calls } = captureFetch(jsonResponse({ ok: true, chapters: [] }))

    await api.parseChapters("第一章 少年入门\n第二章 暗流", "/proj/b")

    const req = calls[0]
    expect(req.method).toBe("POST")
    expect(new URL(req.url).pathname).toBe("/api/novel/parse-chapters")
    expect(await bodyJson(req)).toEqual({ text: "第一章 少年入门\n第二章 暗流", project: "/proj/b" })
  })
})

describe("api/actions 非 2xx 错误解包", () => {
  it("detail 为结构化对象：解出 message，抛 ApiError 且带 status/body", async () => {
    captureFetch(jsonResponse({ detail: { code: "EMPTY_TEXT", message: "章节正文为空" } }, 400))

    let caught: unknown
    try {
      await api.getChapterIndex("/proj/a")
    } catch (err) {
      caught = err
    }
    expect(caught).toBeInstanceOf(ApiError)
    const e = caught as ApiError
    expect(e.name).toBe("ApiError")
    expect(e.status).toBe(400)
    expect(e.message).toContain("章节正文为空")
    expect(e.body).toEqual({ detail: { code: "EMPTY_TEXT", message: "章节正文为空" } })
  })

  it("detail 为字符串：原样作为错误文案", async () => {
    captureFetch(jsonResponse({ detail: "剧目被占用" }, 409))

    await expect(api.switchDrama("/proj/a")).rejects.toMatchObject({
      name: "ApiError",
      status: 409,
      message: expect.stringContaining("剧目被占用"),
    })
  })

  it("无 detail / error / message 可解：回落到 HTTP 状态兜底文案", async () => {
    captureFetch(jsonResponse({}, 500))

    await expect(api.getChapterIndex()).rejects.toMatchObject({
      name: "ApiError",
      status: 500,
      message: expect.stringContaining("HTTP 500"),
    })
  })

  it("downloadJianyingDraft：POST body 序列化，422 解包 detail.message 成 ApiError", async () => {
    const { calls } = captureFetch(jsonResponse({ detail: { message: "导出被拒：缺正稿" } }, 422))

    await expect(api.downloadJianyingDraft("/proj/a", 3)).rejects.toMatchObject({
      name: "ApiError",
      status: 422,
      message: expect.stringContaining("导出被拒：缺正稿"),
    })

    const req = calls[0]
    expect(req.method).toBe("POST")
    expect(new URL(req.url).pathname).toBe("/api/export/jianying/download")
    expect(await bodyJson(req)).toEqual({ project: "/proj/a", chapter: 3 })
  })

  it("downloadJianyingDraft：2xx 从 content-disposition 解析文件名并返回 blob", async () => {
    const response = new Response("zip-bytes", {
      status: 200,
      headers: { "Content-Disposition": 'attachment; filename="ch-003_jianying.zip"' },
    })
    captureFetch(response)

    const result = await api.downloadJianyingDraft("/proj/a", 3)
    expect(result.filename).toBe("ch-003_jianying.zip")
    // 跨 realm 下 blob 构造器不一致，只断言可观察的体积（响应体原样落盘）。
    expect((result.blob as { size: number }).size).toBe(9)
  })
})
