import { beforeEach, describe, expect, test } from "vitest"

import {
  defaultNovelUiState,
  normalizeNovelUiState,
  readLastNovelState,
  resolveNovelUiState,
  writeLastNovelState,
} from "@/lib/novelUiStateStorage"

describe("novelUiStateStorage · 跨路由工作台现场", () => {
  beforeEach(() => {
    localStorage.clear()
  })

  test("按剧目保存并恢复章 / 阶段 / 剧本视图", () => {
    writeLastNovelState("d-1", { chapter: 12, tab: "script", scriptView: "compare" })

    expect(readLastNovelState("d-1")).toEqual({
      chapter: 12,
      tab: "script",
      scriptView: "compare",
    })
  })

  test("不同剧目各自独立，不会串现场", () => {
    writeLastNovelState("d-1", { chapter: 12, tab: "assets", scriptView: null })
    writeLastNovelState("d-2", { chapter: 3, tab: "storyboard", scriptView: null })

    expect(readLastNovelState("d-1")?.chapter).toBe(12)
    expect(readLastNovelState("d-2")?.chapter).toBe(3)
    expect(readLastNovelState("d-3")).toBeNull()
  })

  test("没有有效章不落盘：pick / 列表态不能覆盖上一次现场", () => {
    writeLastNovelState("d-1", { chapter: 7, tab: "script", scriptView: "script" })
    writeLastNovelState("d-1", { chapter: null, tab: null, scriptView: null })

    expect(readLastNovelState("d-1")?.chapter).toBe(7)
  })

  test("归一化：非法章拒绝、非法阶段退回剧本、非剧本阶段清空剧本视图", () => {
    expect(normalizeNovelUiState({ chapter: 0, tab: "script", scriptView: "script" })).toBeNull()
    expect(normalizeNovelUiState({ chapter: 2, tab: null, scriptView: "source" })).toEqual({
      chapter: 2,
      tab: "script",
      scriptView: "source",
    })
    expect(normalizeNovelUiState({ chapter: 2, tab: "assets", scriptView: "source" })).toEqual({
      chapter: 2,
      tab: "assets",
      scriptView: null,
    })
  })

  test("记录损坏或缺失时，恢复默认第 1 章剧本", () => {
    localStorage.setItem("novel-studio:workbench:d-1", "{not-json")
    expect(readLastNovelState("d-1")).toBeNull()
    expect(resolveNovelUiState("d-1")).toEqual(defaultNovelUiState())
    expect(defaultNovelUiState()).toEqual({ chapter: 1, tab: "script", scriptView: "compare" })
  })

  test("v1 旧现场里的默认「正稿」一次性迁移为「对照」，之后显式选择不再被改", () => {
    localStorage.setItem(
      "novel-studio:workbench:d-1",
      JSON.stringify({ chapter: 5, tab: "script", scriptView: "script" })
    )
    expect(readLastNovelState("d-1")).toEqual({
      chapter: 5,
      tab: "script",
      scriptView: "compare",
    })

    // 迁移已写回 v2：用户此时主动切回「正稿」必须被如实保留
    writeLastNovelState("d-1", { chapter: 5, tab: "script", scriptView: "script" })
    expect(readLastNovelState("d-1")).toEqual({
      chapter: 5,
      tab: "script",
      scriptView: "script",
    })
  })

  test("没有剧目 id 时既不读也不写", () => {
    writeLastNovelState(null, { chapter: 9, tab: "script", scriptView: "script" })
    expect(readLastNovelState(null)).toBeNull()
    expect(Object.keys(localStorage)).toEqual([])
  })
})
