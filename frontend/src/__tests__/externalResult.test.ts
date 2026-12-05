import { afterEach, describe, expect, it, vi } from "vitest"

import { issuesOf } from "@/components/onboarding/novel/ExternalResultDialog"
import { api } from "@/api/actions"
import { ApiError } from "@/api/http"

/**
 * 导入失败时上屏的「逐条问题」：
 * 后端的 issues 数组、单条 JSON 定位、章节校验错误，三者都要能落到同一份列表里，
 * 且顺序稳定（issues → position → validation.errors）。
 */
describe("外部结果导入的逐条错误", () => {
  it("issues 数组原样保留顺序", () => {
    const error = new ApiError("导入失败", 200, {
      ok: false,
      issues: ["第 4 行：缺少 name", "第 5 行：缺少 kind（取值为 character/scene/prop）"],
    })
    expect(issuesOf(error)).toEqual([
      "第 4 行：缺少 name",
      "第 5 行：缺少 kind（取值为 character/scene/prop）",
    ])
  })

  it("JSON 解析失败把行号、列号与片段拼成一句", () => {
    const error = new ApiError("解析失败", 400, {
      position: { line: 3, column: 9, snippet: '{"ep": 1,,}' },
    })
    expect(issuesOf(error)).toEqual(['第 3 行第 9 列：{"ep": 1,,}'])
  })

  it("章节校验错误跟在定位后面", () => {
    const error = new ApiError("校验失败", 422, {
      issues: ["第 2 行：缺少 name"],
      validation: { errors: ["第 2 章缺少 source_spans"], warnings: ["第 1 章偏短"] },
    })
    expect(issuesOf(error)).toEqual(["第 2 行：缺少 name", "第 2 章缺少 source_spans"])
  })

  it("非 ApiError 或空 body 不产出任何条目", () => {
    expect(issuesOf(new Error("网络错误"))).toEqual([])
    expect(issuesOf(new ApiError("无内容", 500, undefined))).toEqual([])
    expect(issuesOf(new ApiError("空对象", 500, {}))).toEqual([])
  })
})

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  })
}

interface CapturedRequest {
  url: string
  method: string
  rawBody: string | null
}

function captureFetch(response: Response) {
  const calls: CapturedRequest[] = []
  const handler = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    if (input instanceof Request) {
      calls.push({
        url: input.url,
        method: input.method,
        rawBody: input.body ? await input.text() : null,
      })
    } else {
      calls.push({
        url: new URL(String(input), window.location.origin).toString(),
        method: init?.method ?? "GET",
        rawBody: typeof init?.body === "string" ? init.body : null,
      })
    }
    return response
  })
  vi.stubGlobal("fetch", handler)
  return calls
}

async function bodyJson(req: CapturedRequest): Promise<Record<string, unknown>> {
  return req.rawBody ? (JSON.parse(req.rawBody) as Record<string, unknown>) : {}
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

/**
 * 外部模型往返传参对齐：
 * - 资产侧历史别名 "list" 不得透传后端，必须映射为 "extract"；
 * - 剧本侧 chapter 与 ep 双写，避免旧后端/旧调用静默回退到第 1 章。
 */
describe("外部模型往返传参对齐", () => {
  it("资产导出：list 映射为 extract，不带 ep", async () => {
    const calls = captureFetch(jsonResponse({ ok: true }))

    await api.exportAssetPrompt("p", 2, "list")

    const req = calls[0]
    expect(req.method).toBe("GET")
    const url = new URL(req.url)
    expect(url.pathname).toBe("/api/assets/prompts/export")
    expect(url.searchParams.get("project")).toBe("p")
    expect(url.searchParams.get("chapter")).toBe("2")
    expect(url.searchParams.get("stage")).toBe("extract")
    expect(url.searchParams.has("ep")).toBe(false)
  })

  it("资产导出：prompt 阶段原样传 prompt", async () => {
    const calls = captureFetch(jsonResponse({ ok: true }))

    await api.exportAssetPrompt("p", 3, "prompt")

    const url = new URL(calls[0].url)
    expect(url.searchParams.get("chapter")).toBe("3")
    expect(url.searchParams.get("stage")).toBe("prompt")
  })

  it("资产导入：list 映射 extract，chapter 保留", async () => {
    const calls = captureFetch(jsonResponse({ ok: true }))

    await api.importAssetResult({ project: "p", chapter: 2, stage: "list", raw: '{"kind":"character"}' })

    const body = await bodyJson(calls[0])
    expect(body).toMatchObject({
      project: "p",
      chapter: 2,
      stage: "extract",
      raw: '{"kind":"character"}',
    })
  })

  it("剧本导出：query 同时含 chapter 与 ep 且同值", async () => {
    const calls = captureFetch(jsonResponse({ ok: true }))

    await api.exportScriptDraftMessages({ dramaPath: "p", chapter: 4 })

    const url = new URL(calls[0].url)
    expect(url.pathname).toBe("/api/script/draft/export-messages")
    expect(url.searchParams.get("project")).toBe("p")
    expect(url.searchParams.get("chapter")).toBe("4")
    expect(url.searchParams.get("ep")).toBe("4")
  })

  it("剧本导入：body 同时含 chapter 与 ep 且同值", async () => {
    const calls = captureFetch(jsonResponse({ ok: true }))

    await api.importScriptDraft({ project: "p", chapter: 4, raw: "{}" })

    const body = await bodyJson(calls[0])
    expect(body).toMatchObject({ project: "p", chapter: 4, ep: 4, raw: "{}" })
  })
})
