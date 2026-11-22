import { describe, expect, it } from "vitest"

import { issuesOf } from "@/components/onboarding/novel/ExternalResultDialog"
import { ApiError } from "@/api/http"

/**
 * 导入失败时上屏的「逐条问题」：
 * 后端的 issues 数组、单条 JSON 定位、分集校验错误，三者都要能落到同一份列表里，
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

  it("分集校验错误跟在定位后面", () => {
    const error = new ApiError("校验失败", 422, {
      issues: ["第 2 行：缺少 name"],
      validation: { errors: ["第 2 集缺少 source_spans"], warnings: ["第 1 集偏短"] },
    })
    expect(issuesOf(error)).toEqual(["第 2 行：缺少 name", "第 2 集缺少 source_spans"])
  })

  it("非 ApiError 或空 body 不产出任何条目", () => {
    expect(issuesOf(new Error("网络错误"))).toEqual([])
    expect(issuesOf(new ApiError("无内容", 500, undefined))).toEqual([])
    expect(issuesOf(new ApiError("空对象", 500, {}))).toEqual([])
  })
})
