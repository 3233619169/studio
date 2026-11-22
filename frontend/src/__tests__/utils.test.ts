import { describe, expect, it } from "vitest"

import { cn } from "@/lib/utils"

/**
 * `cn` 工具单测。
 *
 * shadcn 组件把 `className` 透传给 cn：条件类名与外部覆写必须按
 * clsx（条件展开）+ tailwind-merge（冲突消解，后者胜）的规则合并。
 * 一旦顺序被改反，组件默认样式会反过来覆盖调用方的覆写。
 */

describe("cn 类名合并", () => {
  it("拼接多个字符串并保留顺序", () => {
    expect(cn("flex", "items-center", "gap-2")).toBe("flex items-center gap-2")
  })

  it("忽略假值（false / null / undefined / 空串 / 0）", () => {
    expect(cn("flex", false, null, undefined, "", 0, "gap-2")).toBe("flex gap-2")
  })

  it("支持对象与数组两种条件写法", () => {
    expect(cn({ "rounded-sm": true, "rounded-lg": false }, ["px-2", ["py-1"]])).toBe(
      "rounded-sm px-2 py-1",
    )
  })

  it("同类工具类冲突时后者胜（调用方可覆写默认样式）", () => {
    expect(cn("px-2 py-4", "px-6")).toBe("py-4 px-6")
    expect(cn("bg-red-500", "bg-blue-500")).toBe("bg-blue-500")
  })

  it("不同族类名不互相吞噬（避免误删外部样式）", () => {
    expect(cn("bg-red-500 text-red-500", "font-bold")).toBe("bg-red-500 text-red-500 font-bold")
  })

  it("无入参返回空串，不产生多余空格", () => {
    expect(cn()).toBe("")
    expect(cn("", false)).toBe("")
  })
})