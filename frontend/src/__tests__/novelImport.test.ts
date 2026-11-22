import { describe, expect, it } from "vitest"

import {
  IMPORT_MAX_BYTES,
  IMPORT_ACCEPT,
  describeRejection,
  extensionOf,
  isSupportedName,
  planImport,
  rejectReasonOf,
  summarizeImport,
  type ImportFileResult,
  type ImportPlan,
} from "@/lib/novelImport"

/**
 * 导入批次内核单测。
 *
 * 覆盖 C-HTTP-IMPORT@1 的第 1~4 条消费规则：
 * 串行顺序、只有第一份用所选方式、失败即停并保留前面结果、duplicate 视为成功。
 */

const kb = (value: number) => value * 1024

const file = (name: string, size = kb(10)) => ({ name, size })

describe("desc 基础判定", () => {
  it("accept 串与契约后缀一致", () => {
    expect(IMPORT_ACCEPT).toBe(".txt,.md,.docx")
    expect(IMPORT_MAX_BYTES).toBe(25 * 1024 * 1024)
  })

  it("后缀大小写都能识别", () => {
    expect(extensionOf("a.TXT")).toBe(".txt")
    expect(extensionOf("第 1 章.md")).toBe(".md")
    expect(extensionOf("noext")).toBe("")
    expect(extensionOf("trailing.")).toBe("")
  })

  it("只接受 txt / md / docx", () => {
    expect(isSupportedName("a.txt")).toBe(true)
    expect(isSupportedName("a.DOCX")).toBe(true)
    expect(isSupportedName("a.pdf")).toBe(false)
    expect(isSupportedName("a.txt.exe")).toBe(false)
  })

  it("预检三类失败：格式、体积、空文件", () => {
    expect(rejectReasonOf(file("a.pdf"))).toBe("unsupported_type")
    expect(rejectReasonOf(file("a.txt", IMPORT_MAX_BYTES + 1))).toBe("too_large")
    expect(rejectReasonOf(file("a.txt", 0))).toBe("empty")
  })

  it("正好 25 MB 仍然可以导入", () => {
    expect(rejectReasonOf(file("a.txt", IMPORT_MAX_BYTES))).toBe(null)
  })

  it("失败原因里带文件名与上限，不出现内部词", () => {
    const tooLarge = describeRejection("too_large", "长篇小说.txt")
    const unsupported = describeRejection("unsupported_type", "封面.pdf")
    const empty = describeRejection("empty", "空.md")

    expect(tooLarge).toContain("长篇小说.txt")
    expect(tooLarge).toContain("25 MB")
    expect(unsupported).toContain(".txt、.md、.docx")
    expect(empty).toContain("空")
    for (const text of [tooLarge, unsupported, empty]) {
      for (const banned of ["流水线", "编排", "门禁", "台账", "SSE", "流式"]) {
        expect(text).not.toContain(banned)
      }
    }
  })
})

describe("planImport 拆批次", () => {
  it("替换 + 3 个文件：只有第一份 replace，其余 append", () => {
    const plan = planImport([file("1.txt"), file("2.md"), file("3.docx")], "replace", false)

    expect(plan.steps.map((step) => step.mode)).toEqual(["replace", "append", "append"])
    expect(plan.steps.map((step) => step.fileName)).toEqual(["1.txt", "2.md", "3.docx"])
    expect(plan.steps.map((step) => step.order)).toEqual([1, 2, 3])
    expect(plan.steps.map((step) => step.fileIndex)).toEqual([0, 1, 2])
  })

  it("追加 + 3 个文件：第一份也用 append", () => {
    const plan = planImport([file("1.txt"), file("2.txt")], "append", true)
    expect(plan.steps.map((step) => step.mode)).toEqual(["append", "append"])
  })

  it("被拒文件不占第一份的位置", () => {
    const plan = planImport([file("封面.pdf"), file("1.txt"), file("2.txt")], "replace", true)

    expect(plan.rejected).toHaveLength(1)
    expect(plan.rejected[0].fileName).toBe("封面.pdf")
    expect(plan.rejected[0].order).toBe(1)
    // 第一份真正上传的是 1.txt，它才拿 replace
    expect(plan.steps.map((step) => [step.fileName, step.mode])).toEqual([
      ["1.txt", "replace"],
      ["2.txt", "append"],
    ])
    // fileIndex 仍指向原始选择顺序，调用方据此取 File 对象
    expect(plan.steps.map((step) => step.fileIndex)).toEqual([1, 2])
  })

  it("保持用户选择顺序，不重排", () => {
    const plan = planImport([file("c.txt"), file("a.txt"), file("b.txt")], "append", false)
    expect(plan.steps.map((step) => step.fileName)).toEqual(["c.txt", "a.txt", "b.txt"])
  })

  it("替换且已有内容才需要二次确认", () => {
    expect(planImport([file("a.txt")], "replace", true).needsReplaceConfirm).toBe(true)
    expect(planImport([file("a.txt")], "replace", false).needsReplaceConfirm).toBe(false)
    expect(planImport([file("a.txt")], "append", true).needsReplaceConfirm).toBe(false)
    // 全是不可导的文件：问用户「要不要替换」没有意义
    expect(planImport([file("a.pdf")], "replace", true).needsReplaceConfirm).toBe(false)
  })
})

const planOf = (modes: ImportPlan["steps"][number]["mode"][]): ImportPlan => ({
  mode: modes[0] ?? "append",
  steps: modes.map((mode, index) => ({
    fileName: `${index + 1}.txt`,
    mode,
    order: index + 1,
    fileIndex: index,
  })),
  rejected: [],
  needsReplaceConfirm: false,
})

const ok = (order: number, extra: Partial<ImportFileResult> = {}): ImportFileResult => ({
  fileName: `${order}.txt`,
  order,
  ok: true,
  ...extra,
})

const fail = (order: number, error = "这个文件坏掉了"): ImportFileResult => ({
  fileName: `${order}.txt`,
  order,
  ok: false,
  error,
})

describe("summarizeImport 归并结果", () => {
  it("三个都成功：ok 且计数等于总数", () => {
    const summary = summarizeImport(planOf(["replace", "append", "append"]), [
      ok(1, { words: 1200 }),
      ok(2, { words: 2400 }),
      ok(3, { words: 3600 }),
    ])

    expect(summary.ok).toBe(true)
    expect(summary.imported).toBe(3)
    expect(summary.total).toBe(3)
    expect(summary.failedFile).toBe("")
    expect(summary.words).toBe(3600)
    expect(summary.message).toBe("已导入 3 个文件")
  })

  it("duplicate 算成功，但单独列出来并提示没有重复加", () => {
    const summary = summarizeImport(planOf(["append", "append"]), [
      ok(1, { duplicate: true, words: 800 }),
      ok(2, { words: 1600 }),
    ])

    expect(summary.ok).toBe(true)
    expect(summary.imported).toBe(2)
    expect(summary.duplicates).toEqual(["1.txt"])
    expect(summary.message).toContain("没有重复加")
    // 字数取最后一次成功响应
    expect(summary.words).toBe(1600)
  })

  it("第 2 个失败：保留前 1 个成功结果并说清是谁没导成", () => {
    const summary = summarizeImport(planOf(["replace", "append", "append"]), [ok(1), fail(2)])

    expect(summary.ok).toBe(false)
    expect(summary.imported).toBe(1)
    expect(summary.total).toBe(3)
    expect(summary.failedFile).toBe("2.txt")
    expect(summary.reason).toBe("这个文件坏掉了")
    expect(summary.message).toBe("已导入 1 个文件，2.txt 没导成：这个文件坏掉了")
  })

  it("全失败：ok=false 且不给「已导入」的错觉", () => {
    const summary = summarizeImport(planOf(["replace", "append"]), [fail(1)])

    expect(summary.ok).toBe(false)
    expect(summary.imported).toBe(0)
    expect(summary.message).toBe("1.txt 没导成：这个文件坏掉了")
    expect(summary.words).toBe(null)
  })

  it("预检被拒排在前面时，优先报告更靠前的那个问题", () => {
    const plan = planImport([file("封面.pdf"), file("1.txt")], "append", false)
    const summary = summarizeImport(plan, [fail(2, "服务端拒绝了")])

    expect(summary.total).toBe(2)
    expect(summary.failedFile).toBe("封面.pdf")
    expect(summary.message).toContain("封面.pdf")
  })

  it("一个文件都没选：给出空结论", () => {
    const summary = summarizeImport(planImport([], "append", false), [])
    expect(summary.ok).toBe(false)
    expect(summary.total).toBe(0)
    expect(summary.message).toBe("还没有选中文件")
  })

  it("只有不可导文件：total 不为 0，ok 为 false", () => {
    const plan = planImport([file("x.pdf"), file("y.exe")], "replace", false)
    const summary = summarizeImport(plan, [])

    expect(summary.ok).toBe(false)
    expect(summary.total).toBe(2)
    expect(summary.imported).toBe(0)
    expect(summary.failedFile).toBe("x.pdf")
  })
})