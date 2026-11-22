import { describe, expect, it } from "vitest"

import {
  countClearableStudioTasks,
  getStudioTaskStatusPresentation,
  isStudioTaskStatusClearable,
} from "@/lib/studioTaskStatus"

/**
 * 任务状态展示映射单测（03-test-matrix.md §5.4 U-15）。
 *
 * 展示层是「状态 → 文案/配色」的唯一映射点：映射漂移会让用户看到
 * "进行中"却实际已失败，或把在途任务当成可清理任务。
 */

describe("U-15 getStudioTaskStatusPresentation 全量映射", () => {
  it("七种已知状态逐一映射到 variant/label", () => {
    const table: Array<[string, string, string]> = [
      ["running", "info", "进行中"],
      ["done", "success", "完成"],
      ["error", "destructive", "失败"],
      ["submitted", "secondary", "已提交"],
      ["needs_query", "info", "待查询"],
      ["cancel_requested", "info", "正在取消"],
      ["cancelled", "muted", "已取消"],
    ]
    for (const [status, variant, label] of table) {
      expect(getStudioTaskStatusPresentation(status)).toEqual({ variant, label })
    }
  })

  it("未知状态 / 空值一律回落为 muted + 未知状态，不抛错", () => {
    for (const status of ["whatever", "", "RUNNING", "null"]) {
      expect(getStudioTaskStatusPresentation(status)).toEqual({
        variant: "muted",
        label: "未知状态",
      })
    }
  })

  it("映射是幂等的：重复调用同一状态结果稳定，且查询未知状态不会污染已知映射", () => {
    const first = getStudioTaskStatusPresentation("running")
    expect(getStudioTaskStatusPresentation("running")).toStrictEqual(first)
    // 先查未知状态再查已知状态：若实现把未知状态写回映射表，这里会暴露
    getStudioTaskStatusPresentation("whatever")
    expect(getStudioTaskStatusPresentation("running")).toStrictEqual({
      variant: "info",
      label: "进行中",
    })
  })
})

describe("isStudioTaskStatusClearable 仅终态可清理", () => {
  it("done / error / cancelled 为 true", () => {
    expect(isStudioTaskStatusClearable("done")).toBe(true)
    expect(isStudioTaskStatusClearable("error")).toBe(true)
    expect(isStudioTaskStatusClearable("cancelled")).toBe(true)
  })

  it("在途与等待态为 false（清理在途任务会丢失进度）", () => {
    for (const status of ["running", "submitted", "needs_query", "cancel_requested"]) {
      expect(isStudioTaskStatusClearable(status)).toBe(false)
    }
    expect(isStudioTaskStatusClearable("")).toBe(false)
    // d.ts 声明为 string；这里刻意验证运行期收到 undefined 时不误判为可清理
    const looseClearable = isStudioTaskStatusClearable as unknown as (status?: unknown) => boolean
    expect(looseClearable(undefined)).toBe(false)
  })
})

describe("countClearableStudioTasks 统计终态任务数", () => {
  it("缺省参数返回 0，不抛错", () => {
    expect(countClearableStudioTasks()).toBe(0)
    expect(countClearableStudioTasks({})).toBe(0)
  })

  it("只累加 done/error/cancelled，忽略在途状态", () => {
    expect(
      countClearableStudioTasks({ done: 2, error: 1, cancelled: 3, running: 9, submitted: 4 }),
    ).toBe(6)
  })

  it("字符串数字与缺项按运行期宽松归一（后端可能回传字符串）", () => {
    const loose = countClearableStudioTasks as unknown as (
      counts?: Record<string, unknown>,
    ) => number
    expect(loose({ done: "2", error: undefined, cancelled: null })).toBe(2)
    expect(loose({ done: "-1", error: 0 })).toBe(-1)
  })
})