import { describe, expect, test } from "vitest"

import {
  IDLE_REFINE_STREAM,
  reduceRefineStream,
  refinementLabel,
  splitNotes,
  type RefineStreamState,
} from "@/lib/scriptRefine"
import type { ScriptRefinement } from "@/types"

/**
 * 「按我的意见改一版」的展示口径回归：全是纯函数，组件只负责排版。
 *
 * 锁两条铁律：
 * - 意见拆条与后端 `script_refine.split_notes` 同口径（空行丢掉、顺序保留），
 *   否则「N 条意见」的计数会与后端实际处理的条数对不上；
 * - 后端没给的字段一律不编：文案缺了就留空，事件里没有的键原样透传。
 */

function entryOf(patch: Partial<ScriptRefinement> = {}): ScriptRefinement {
  return {
    refine_round: 1,
    old_draft_hash: "old-hash",
    new_draft_hash: "new-hash",
    notes: ["第 2 场对手扣证据的动机没立住"],
    refined_at: 1_800_000_000,
    model: "deepseek-reasoner",
    revision_notes: ["已补一句他自己的利益"],
    formal_revision_count: 1,
    ...patch,
  }
}

describe("splitNotes：与后端同口径的意见拆条", () => {
  test("按行拆开，保留顺序", () => {
    expect(splitNotes("第一条\n第二条\n第三条")).toEqual(["第一条", "第二条", "第三条"])
  })

  test("丢掉空行与只有空白的行，逐行 trim", () => {
    expect(splitNotes("  第一条  \n\n   \n\t第二条\t\n")).toEqual(["第一条", "第二条"])
  })

  test("没有意见时是空数组（准入门靠它禁用按钮）", () => {
    expect(splitNotes("")).toEqual([])
    expect(splitNotes("\n\n")).toEqual([])
  })
})

describe("refinementLabel：一条记录只说后端给了的事实", () => {
  test("第几次改、几条意见、模型回了几条", () => {
    expect(refinementLabel(entryOf({ refine_round: 2, revision_notes: ["回话一", "回话二"] }))).toBe(
      "第 2 次按意见改 · 1 条意见 · 模型回话 2 条",
    )
  })

  test("轮次缺失或非正数时不编数字", () => {
    expect(refinementLabel(entryOf({ refine_round: 0 }))).toBe("按意见改 · 1 条意见 · 模型回话 1 条")
  })

  test("没有记录时是空串，不是「第 NaN 次」", () => {
    expect(refinementLabel(null)).toBe("")
    expect(refinementLabel(undefined)).toBe("")
  })

  test("数组缺失按 0 条算，不炸", () => {
    const partial = entryOf({ notes: [], revision_notes: [] })
    expect(refinementLabel(partial)).toBe("第 1 次按意见改 · 0 条意见 · 模型回话 0 条")
  })
})

describe("reduceRefineStream：thinking / preview / progress / error", () => {
  function reduce(
    event: string,
    data: Record<string, unknown>,
    state: RefineStreamState = IDLE_REFINE_STREAM,
  ): RefineStreamState {
    return reduceRefineStream(state, event, data)
  }

  test("thinking 增量逐段拼接（交给官方 Reasoning 渲染）", () => {
    const first = reduce("thinking", { text: "先看用户点了哪几场，" })
    const second = reduce("thinking", { text: "再核对原文事实。" }, first)
    expect(second.thinking).toBe("先看用户点了哪几场，再核对原文事实。")
  })

  test("thinking 没有正文时原样返回同一个状态对象", () => {
    expect(reduce("thinking", { text: "" })).toBe(IDLE_REFINE_STREAM)
    expect(reduce("thinking", { text: 42 })).toBe(IDLE_REFINE_STREAM)
  })

  test("preview 逐条累积，空串不入列", () => {
    const state = reduce("preview", { text: "第 1 场：对峙保留" })
    expect(reduce("preview", { text: "  " }, state).previews).toEqual(["第 1 场：对峙保留"])
    expect(reduce("preview", { text: "第 2 场：补对手动机" }, state).previews).toEqual([
      "第 1 场：对峙保留",
      "第 2 场：补对手动机",
    ])
  })

  test("preview 最多留 12 条，新的挤掉最旧的", () => {
    let state = IDLE_REFINE_STREAM
    for (let index = 1; index <= 14; index += 1) {
      state = reduce("preview", { text: `第 ${index} 场` }, state)
    }
    expect(state.previews).toHaveLength(12)
    expect(state.previews[0]).toBe("第 3 场")
    expect(state.previews[11]).toBe("第 14 场")
  })

  test("progress 说明去掉首尾空白，连续重复只留一条", () => {
    const once = reduce("progress", { message: "  已按你的 2 条意见发起精修  " })
    expect(once.notes).toEqual(["已按你的 2 条意见发起精修"])
    expect(reduce("progress", { message: "已按你的 2 条意见发起精修" }, once).notes).toEqual([
      "已按你的 2 条意见发起精修",
    ])
  })

  test("progress 最多留 6 条说明", () => {
    let state = IDLE_REFINE_STREAM
    for (let index = 1; index <= 8; index += 1) {
      state = reduce("progress", { message: `第 ${index} 段` }, state)
    }
    expect(state.notes).toEqual(["第 3 段", "第 4 段", "第 5 段", "第 6 段", "第 7 段", "第 8 段"])
  })

  test("error 留下原因与逐条 issues，非字符串项被过滤", () => {
    const state = reduce("error", {
      error: "精修输出未通过校验，原剧本保持不变",
      issues: ["缺 revision_notes", 7, "净稿正文为空"],
    })
    expect(state.error).toBe("精修输出未通过校验，原剧本保持不变")
    expect(state.issues).toEqual(["缺 revision_notes", "净稿正文为空"])
  })

  test("error 没带原因时只写「请求没有成功」，不猜细节", () => {
    expect(reduce("error", {}).error).toBe("请求没有成功")
    expect(reduce("error", { issues: "不是数组" }).issues).toEqual([])
  })

  test("error 的 issues 最多 8 条", () => {
    const state = reduce("error", {
      error: "校验失败",
      issues: Array.from({ length: 12 }, (_, index) => `第 ${index + 1} 条`),
    })
    expect(state.issues).toHaveLength(8)
    expect(state.issues[7]).toBe("第 8 条")
  })

  test("log / done / 未知事件不改过程态（结算由调用方按返回值处理）", () => {
    expect(reduce("log", { text: '{"script_text":"…"}' })).toBe(IDLE_REFINE_STREAM)
    expect(reduce("done", { ok: true })).toBe(IDLE_REFINE_STREAM)
    expect(reduce("whatever", {})).toBe(IDLE_REFINE_STREAM)
  })

  test("相位由调用方拨，reducer 不自己收尾", () => {
    expect(reduce("done", { ok: true }).phase).toBe("idle")
    expect(reduce("thinking", { text: "…" }, { ...IDLE_REFINE_STREAM, phase: "refining" }).phase).toBe(
      "refining",
    )
  })
})
