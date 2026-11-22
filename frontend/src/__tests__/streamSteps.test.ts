import { describe, expect, test } from "vitest"

import type { FlowEpisodePreview, FlowMessage, FlowSkill } from "@/lib/novelFlow"
import {
  aggregateSteps,
  estimateTextLines,
  resolveOpenStepSeq,
  resolveOpenStepView,
  shouldAutoCollapse,
  streamStepRows,
  AUTO_COLLAPSE_CHAR_LIMIT,
  AUTO_COLLAPSE_ESTIMATED_CHARS_PER_LINE,
  AUTO_COLLAPSE_LINE_LIMIT,
  STREAM_STEP_AUTO_COLLAPSED_TEXT,
  STREAM_STEP_LABEL_MAX_CHARS,
  STREAM_STEP_NOTES_LIMIT,
  STREAM_STEP_WAITING_KEY,
  STREAM_STEP_WAITING_TEXT,
  type StreamStepRow,
} from "@/lib/streamSteps"

/**
 * `C-STREAM-AGGREGATE@2` / `C-STEP-LABEL@2` / `C-STEP-OPEN-VIEW@2` 的纯函数单测
 * （node 环境，不碰 DOM）。
 *
 * 步骤行的「聚合切分 / 每行摘要 / 每行状态 / 等待行 / 徽标去重 / 折叠意图 / 阈值自动收起」
 * 只有这一个真源，因此行为表 A（折叠意图 9 行）、G（聚合 11 行）、B（行编排 8 行）、
 * D（摘要与防碎片 12 行）、E（阈值与视图 7 行）必须逐条锁死，
 * 组件层不再有第二套聚合、折叠或标题规则。
 */

const PLANNER: FlowSkill = { id: "planner", name: "drama-planner", action: "拆分集" }
const WRITER: FlowSkill = { id: "writer", name: "drama-writer", action: "写剧本" }

const EPISODE_PREVIEW: FlowEpisodePreview = {
  ep: 1,
  title: "",
  seconds: null,
  targetSeconds: null,
  segments: null,
  chapters: [],
}

function message(
  seq: number,
  kind: FlowMessage["kind"],
  text: string,
  extra: Partial<FlowMessage> = {},
): FlowMessage {
  return { seq, skill: PLANNER, text, kind, ...extra }
}

/**
 * 构造若干「各自独立成行」的可展开动作行。
 *
 * 同一技能下每行给不同的集号，保证聚合键不同、不会被折叠成同一行；
 * 最后一条是正文（「正在吐字」），因此 live 时不会额外补合成等待行。
 */
function rowsOf(anchorSeqs: readonly number[], live = true): StreamStepRow[] {
  const messages = anchorSeqs.map((seq) => message(seq, "text", `第 ${seq} 行正文`, { ep: seq }))
  return streamStepRows(messages, live)
}

/** 只有正文的动作行（writer · ep 1，当前步） */
function bodyRowOf(text: string, extra: Partial<FlowMessage> = {}): StreamStepRow {
  const rows = streamStepRows([message(1, "text", text, { skill: WRITER, ep: 1, ...extra })], true)
  return rows[0]
}

describe("resolveOpenStepSeq：单层单开（行为表 A，9 行）", () => {
  test("A1 无事件 → null", () => {
    // live 时空列表仍会合成一行「等待」，但它不可展开 → 没有可展开行
    const rows = streamStepRows([], true)
    expect(rows.every((row) => row.expandable === false)).toBe(true)
    expect(resolveOpenStepSeq(rows, new Map<string, boolean>(), true)).toBeNull()
  })

  test("A2 默认跟随当前步：a-1,a-2,a-3 + live → a-3", () => {
    const rows = rowsOf([1, 2, 3])
    expect(resolveOpenStepSeq(rows, new Map<string, boolean>(), true)).toBe("a-3")
  })

  test("A3 本轮已结束 → 全部收起（R5.7）", () => {
    const rows = rowsOf([1, 2, 3], false)
    expect(resolveOpenStepSeq(rows, new Map<string, boolean>(), false)).toBeNull()
  })

  test("A4 用户手动展开历史行（运行中）→ a-1", () => {
    const rows = rowsOf([1, 2, 3])
    expect(resolveOpenStepSeq(rows, new Map<string, boolean>([["a-1", true]]), true)).toBe("a-1")
  })

  test("A5 用户手动展开的历史行跑完后仍保持（R5.7）→ a-1", () => {
    const rows = rowsOf([1, 2, 3], false)
    expect(resolveOpenStepSeq(rows, new Map<string, boolean>([["a-1", true]]), false)).toBe("a-1")
  })

  test("A6 用户手动收起当前步 → null", () => {
    const rows = rowsOf([1, 2, 3])
    expect(resolveOpenStepSeq(rows, new Map<string, boolean>([["a-3", false]]), true)).toBeNull()
  })

  test("A7 用户手动收起某条历史行 → 不影响当前步（仍是 a-3）", () => {
    const rows = rowsOf([1, 2, 3])
    expect(resolveOpenStepSeq(rows, new Map<string, boolean>([["a-2", false]]), true)).toBe("a-3")
  })

  test("A8 手动记录指向已被裁掉的行 → 回落到当前步 a-402", () => {
    const rows = rowsOf([401, 402])
    expect(resolveOpenStepSeq(rows, new Map<string, boolean>([["a-5", true]]), true)).toBe("a-402")
  })

  test("A9 多个 true（防御性）→ 取行序最后 a-2", () => {
    const rows = rowsOf([1, 2, 3])
    const manualOpen = new Map<string, boolean>([
      ["a-1", true],
      ["a-2", true],
    ])
    expect(resolveOpenStepSeq(rows, manualOpen, true)).toBe("a-2")
  })
})

describe("aggregateSteps：按技能 + 动作 + 集聚合（行为表 G，11 行）", () => {
  test("G1 10 条同键正文 → 1 个动作，正文逐字相接", () => {
    const messages = Array.from({ length: 10 }, (_, index) =>
      message(index + 1, "text", `第${index + 1}段`),
    )
    const actions = aggregateSteps(messages)

    expect(actions).toHaveLength(1)
    expect(actions[0].anchorSeq).toBe(1)
    expect(actions[0].lastSeq).toBe(10)
    expect(actions[0].key).toBe("a-1")
    expect(actions[0].bodyText).toBe(messages.map((item) => item.text).join(""))
  })

  test("G2 ep1 三条 + ep2 两条 → 2 个动作，两段正文互不拼接", () => {
    const actions = aggregateSteps([
      message(1, "text", "A1", { ep: 1 }),
      message(2, "text", "A2", { ep: 1 }),
      message(3, "text", "A3", { ep: 1 }),
      message(4, "text", "B1", { ep: 2 }),
      message(5, "text", "B2", { ep: 2 }),
    ])

    expect(actions).toHaveLength(2)
    expect(actions[0].ep).toBe(1)
    expect(actions[0].bodyText).toBe("A1A2A3")
    expect(actions[1].ep).toBe(2)
    expect(actions[1].bodyText).toBe("B1B2")
  })

  test("G3 2 thinking + 2 text（同键）→ 1 个动作，kind 为 body", () => {
    const actions = aggregateSteps([
      message(1, "thinking", "思考一"),
      message(2, "thinking", "思考二"),
      message(3, "text", "正文一"),
      message(4, "text", "正文二"),
    ])

    expect(actions).toHaveLength(1)
    expect(actions[0].kind).toBe("body")
    expect(actions[0].thinkingText).toBe("思考一思考二")
    expect(actions[0].bodyText).toBe("正文一正文二")
  })

  test("G4 text + progress + text（同键）→ 正文两段直接相接，不插分隔符", () => {
    const actions = aggregateSteps([
      message(1, "text", "前半"),
      message(2, "progress", "处理中"),
      message(3, "text", "后半"),
    ])

    expect(actions).toHaveLength(1)
    expect(actions[0].bodyText).toBe("前半后半")
    expect(actions[0].bodyText).not.toBe("前半\n后半")
    expect(actions[0].tailText).toBe("处理中")
  })

  test("G5 场景卡 + 普通正文（同键）→ 2 个动作，第一个是场景卡", () => {
    const actions = aggregateSteps([
      message(1, "text", "场景卡正文", { scene: true }),
      message(2, "text", "后续正文"),
    ])

    expect(actions).toHaveLength(2)
    expect(actions[0].sceneCard).toBe(true)
    expect(actions[0].bodyText).toBe("场景卡正文")
    expect(actions[1].sceneCard).toBe(false)
    expect(actions[1].bodyText).toBe("后续正文")
  })

  test("G6 error + text（同键）→ 2 个动作，第一个 kind 为 error", () => {
    const actions = aggregateSteps([
      message(1, "error", "写剧本没成功"),
      message(2, "text", "正文"),
    ])

    expect(actions).toHaveLength(2)
    expect(actions[0].kind).toBe("error")
    expect(actions[0].errorText).toBe("写剧本没成功")
    expect(actions[1].kind).toBe("body")
  })

  test("G7 episode + text（同键）→ 2 个动作，第一个是集摘要快照", () => {
    const actions = aggregateSteps([
      message(1, "episode", "分集完成", { episode: EPISODE_PREVIEW }),
      message(2, "text", "正文"),
    ])

    expect(actions).toHaveLength(2)
    expect(actions[0].kind).toBe("episode")
    expect(actions[0].episodeText).toBe("分集完成")
    expect(actions[0].episode).toEqual(EPISODE_PREVIEW)
    expect(actions[1].kind).toBe("body")
  })

  test("G8 换行 / 多空格 / 全角字符逐字保真", () => {
    const first = "第一行\n第二行   多个空格"
    const second = "全角：，。！"
    const actions = aggregateSteps([
      message(1, "text", first),
      message(2, "text", second),
    ])

    expect(actions).toHaveLength(1)
    expect(actions[0].bodyText).toBe(first + second)
    expect(actions[0].bodyText).toContain("\n")
    expect(actions[0].bodyText).toContain("   多个空格")
  })

  test("G9 换技能（planner → writer）→ 2 个动作", () => {
    const actions = aggregateSteps([
      message(1, "text", "拆集阶段"),
      message(2, "text", "写剧本阶段", { skill: WRITER }),
    ])

    expect(actions).toHaveLength(2)
    expect(actions[0].skill).toBe(PLANNER)
    expect(actions[1].skill).toBe(WRITER)
  })

  test("G10 空输入 → []", () => {
    expect(aggregateSteps([])).toEqual([])
  })

  test("G11 连续两条 error → 各自独立成行，不合并", () => {
    const actions = aggregateSteps([
      message(1, "error", "第一个失败"),
      message(2, "error", "第二个失败"),
    ])

    expect(actions).toHaveLength(2)
    expect(actions[0].kind).toBe("error")
    expect(actions[1].kind).toBe("error")
    expect(actions[0].key).toBe("a-1")
    expect(actions[1].key).toBe("a-2")
  })
})

describe("streamStepRows：行状态 / 摘要 / 徽标（行为表 B，8 行）", () => {
  test("B1 1 条 thinking + live → 1 行 running / 拆分集 · 思考中…，无等待行", () => {
    const rows = streamStepRows([message(1, "thinking", "先按章节节奏拆分集……")], true)

    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({
      key: "a-1",
      seq: 1,
      lastSeq: 1,
      kind: "thinking",
      status: "running",
      label: "拆分集 · 思考中…",
      skillBadge: "drama-planner · 拆分集",
    })
    expect(rows.some((row) => row.kind === "waiting")).toBe(false)
  })

  test("B2 thinking + text（同键）→ 合并为 1 行 body，思考与正文都有值", () => {
    const rows = streamStepRows(
      [
        message(1, "thinking", "先按章节节奏拆分集……"),
        message(2, "text", "第 1 集开场：深夜的写字楼里只剩一盏灯。"),
      ],
      true,
    )

    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({
      key: "a-1",
      seq: 1,
      lastSeq: 2,
      kind: "body",
      status: "running",
    })
    expect(rows[0].thinkingText).toBe("先按章节节奏拆分集……")
    expect(rows[0].bodyText).toBe("第 1 集开场：深夜的写字楼里只剩一盏灯。")
    // 标题是字数摘要，不是正文首行，也不是 JSON 碎片
    expect(rows[0].label).toBe("拆分集 · 已写 19 字")
    expect(rows[0].label).not.toBe(rows[0].bodyText)
    expect(rows.some((row) => row.kind === "waiting")).toBe(false)
  })

  test("B3 1 条 episode + live → 完成行 + 末尾合成等待行", () => {
    const rows = streamStepRows(
      [message(1, "episode", "分集完成：共 12 集", { episode: EPISODE_PREVIEW })],
      true,
    )

    expect(rows).toHaveLength(2)
    expect(rows[0]).toMatchObject({
      key: "a-1",
      seq: 1,
      status: "done",
      kind: "episode",
      label: "分集完成：共 12 集",
    })
    expect(rows[0].episode).toEqual(EPISODE_PREVIEW)
    expect(rows[1]).toMatchObject({
      key: STREAM_STEP_WAITING_KEY,
      seq: null,
      lastSeq: null,
      kind: "waiting",
      status: "waiting",
      label: "等待",
      expandable: false,
      skillBadge: null,
      epBadge: null,
    })
  })

  test("B4 1 条 error + live → failed + 首行文案 + 末尾等待行", () => {
    const rows = streamStepRows(
      [message(1, "error", "提资产清单没成功：剧本还没生成\n第二行说明")],
      true,
    )

    expect(rows).toHaveLength(2)
    expect(rows[0]).toMatchObject({
      key: "a-1",
      kind: "error",
      status: "failed",
      expandable: true,
      label: "提资产清单没成功：剧本还没生成",
    })
    expect(rows[0].errorText).toBe("提资产清单没成功：剧本还没生成\n第二行说明")
    expect(rows[1]).toMatchObject({ key: STREAM_STEP_WAITING_KEY, status: "waiting", seq: null })
  })

  test("B5 60 字单行正文 → 标题为字数摘要，不再截断正文", () => {
    const body = "长".repeat(60)
    const rows = streamStepRows([message(1, "text", body, { skill: WRITER })], true)

    expect(rows).toHaveLength(1)
    expect(rows[0].label).toBe("写剧本 · 已写 60 字")
    expect(rows[0].bodyText).toHaveLength(60)
    expect(rows[0].label).not.toBe(rows[0].bodyText)
    expect(rows[0].label.length).toBeLessThan(STREAM_STEP_LABEL_MAX_CHARS)
  })

  test("B6 全空白正文 → 字数摘要为 0，正文原样保留且仍可展开", () => {
    const body = "\n  \n"
    const rows = streamStepRows([message(1, "text", body, { skill: WRITER })], true)

    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({
      kind: "body",
      bodyText: body,
      label: "写剧本 · 已写 0 字",
      expandable: true,
      seq: 1,
      status: "running",
    })
  })

  test("B7 同键连续 2 条 progress → 1 行，标题取最后一条原文", () => {
    const rows = streamStepRows(
      [message(1, "progress", "开始拆分集"), message(2, "progress", "拆分第 1 集")],
      true,
    )

    expect(rows).toHaveLength(1)
    expect(rows[0].kind).toBe("progress")
    expect(rows[0].skillBadge).toBe("drama-planner · 拆分集")
    expect(rows[0].label).toBe("拆分第 1 集")
    expect(rows[0].tailText).toBe("开始拆分集\n拆分第 1 集")
    expect(rows.some((row) => row.kind === "waiting")).toBe(false)
  })

  test("B8 ep1 两条 + ep2 一条 → 2 行，集号徽标分别为 1、2", () => {
    const rows = streamStepRows(
      [
        message(1, "text", "第 1 集正文 A", { skill: WRITER, ep: 1 }),
        message(2, "text", "第 1 集正文 B", { skill: WRITER, ep: 1 }),
        message(3, "text", "第 2 集正文", { skill: WRITER, ep: 2 }),
      ],
      true,
    )

    expect(rows).toHaveLength(2)
    expect(rows[0].epBadge).toBe(1)
    expect(rows[1].epBadge).toBe(2)
    // 同集增量被聚合进第一行，正文不丢字
    expect(rows[0].bodyText).toBe("第 1 集正文 A第 1 集正文 B")
  })
})

describe("摘要与 JSON 碎片防护（行为表 D，12 行）", () => {
  test("D1 正文首行是 JSON 碎片 → 标题是字数摘要，且不含任何 JSON 字符", () => {
    const head = 's":["S43"]}}'
    const body = `${head}\n${"长".repeat(1200 - head.length)}`
    const rows = streamStepRows([message(1, "text", body, { skill: WRITER, ep: 1 })], true)

    expect(rows[0].label).toBe("写剧本 · 第 1 集 · 已写 1.2 千字")
    expect(rows[0].label).not.toMatch(/[{}\]"]/)
  })

  test("D2 正文 999 字、无集号 → 「写剧本 · 已写 999 字」", () => {
    const rows = streamStepRows([message(1, "text", "字".repeat(999), { skill: WRITER })], true)
    expect(rows[0].label).toBe("写剧本 · 已写 999 字")
  })

  test("D3 正文 1200 字、集 1 → 「写剧本 · 第 1 集 · 已写 1.2 千字」", () => {
    const rows = streamStepRows(
      [message(1, "text", "字".repeat(1200), { skill: WRITER, ep: 1 })],
      true,
    )
    expect(rows[0].label).toBe("写剧本 · 第 1 集 · 已写 1.2 千字")
  })

  test("D4 正文 12000 字 → 「写剧本 · 第 1 集 · 已写 12 千字」", () => {
    const rows = streamStepRows(
      [message(1, "text", "字".repeat(12000), { skill: WRITER, ep: 1 })],
      true,
    )
    expect(rows[0].label).toBe("写剧本 · 第 1 集 · 已写 12 千字")
  })

  test("D5 只有 thinking 且进行中 → 「拆分集 · 思考中…」", () => {
    const rows = streamStepRows([message(1, "thinking", "先想一想")], true)
    expect(rows[0].label).toBe("拆分集 · 思考中…")
  })

  test("D6 只有 thinking 且已结束 → 「拆分集 · 思考」", () => {
    const rows = streamStepRows([message(1, "thinking", "先想一想")], false)
    expect(rows[0].label).toBe("拆分集 · 思考")
  })

  test("D7 只有 progress 原文 → 标题取最后一条原文", () => {
    const rows = streamStepRows([message(1, "progress", "拆分第 1 集")], true)
    expect(rows[0].label).toBe("拆分第 1 集")
  })

  test("D8 只有 progress 且原文是 JSON 片段 → 不标题化，退到进行中摘要", () => {
    const rows = streamStepRows([message(1, "progress", '{"ep":1}')], true)
    expect(rows[0].label).toBe("拆分集 · 进行中")
    expect(rows[0].label).not.toMatch(/[{}\]"]/)
  })

  test("D9 episode 原文 → 标题逐字取原文", () => {
    const rows = streamStepRows(
      [message(1, "episode", "分集完成：共 12 集", { episode: EPISODE_PREVIEW })],
      true,
    )
    expect(rows[0].label).toBe("分集完成：共 12 集")
  })

  test("D10 error 原文多行 → 标题只取第一行", () => {
    const rows = streamStepRows([message(1, "error", "写剧本没成功\n第二行")], true)
    expect(rows[0].label).toBe("写剧本没成功")
  })

  test("D11 长正文 → 标题既不等于正文，也不包含正文前 20 字", () => {
    const body = "正文开头这二十个字必须不出现在标题里" + "字".repeat(1200)
    const rows = streamStepRows([message(1, "text", body, { skill: WRITER, ep: 1 })], true)

    expect(rows[0].label).not.toBe(rows[0].bodyText)
    expect(rows[0].label).not.toContain(rows[0].bodyText.slice(0, 20))
  })

  test("D12 60 字 progress 原文 → 截到 48 字，末字符为省略号", () => {
    const rows = streamStepRows([message(1, "progress", "进".repeat(60))], true)

    expect(rows[0].label).toHaveLength(STREAM_STEP_LABEL_MAX_CHARS)
    expect(rows[0].label.endsWith("…")).toBe(true)
    expect(rows[0].label.slice(0, -1)).toHaveLength(STREAM_STEP_LABEL_MAX_CHARS - 1)
  })
})

describe("阈值与视图（行为表 E，7 行）", () => {
  // 口径（leader 转达的向后兼容澄清）：字数按非空白字符计；阈值为严格大于
  // AUTO_COLLAPSE_LINE_LIMIT(8) 行 或 AUTO_COLLAPSE_CHAR_LIMIT(400) 非空白字，取或。
  test("E1 280 字 / 7 行（行数与字数都未超）→ 不收起", () => {
    const text = Array.from({ length: 7 }, () => "字".repeat(40)).join("\n")
    const row = bodyRowOf(text)

    expect(estimateTextLines(text)).toBe(7)
    expect(row.bodyText.replace(/\s/g, "").length).toBe(280)
    expect(shouldAutoCollapse(row)).toBe(false)
    expect(resolveOpenStepView([row], new Map<string, boolean>(), true)).toEqual({
      openKey: "a-1",
      autoCollapsedKey: null,
    })
  })

  test("E2 360 字 / 9 行（行数先到）→ 自动收起并标注", () => {
    const text = Array.from({ length: 9 }, () => "字".repeat(40)).join("\n")
    const row = bodyRowOf(text)

    expect(estimateTextLines(text)).toBe(9)
    expect(row.bodyText.replace(/\s/g, "").length).toBe(360)
    expect(shouldAutoCollapse(row)).toBe(true)
    expect(resolveOpenStepView([row], new Map<string, boolean>(), true)).toEqual({
      openKey: null,
      autoCollapsedKey: "a-1",
    })
  })

  test("E3 单段 401 字（字符兜底超限）→ 自动收起并标注", () => {
    const row = bodyRowOf("字".repeat(401))

    expect(row.bodyText.replace(/\s/g, "").length).toBe(401)
    expect(shouldAutoCollapse(row)).toBe(true)
    expect(resolveOpenStepView([row], new Map<string, boolean>(), true)).toEqual({
      openKey: null,
      autoCollapsedKey: "a-1",
    })
  })

  test("E4 恰好 8 行 / 320 字 → 不收起（严格大于才触发）", () => {
    // 40 字/行折算下「正好 8 行且正好 400 字」不可能同时成立（400 字至少 10 行），
    // 故取行数边界上可构造的最大文本：8 行 × 40 字 = 320 字。
    const text = Array.from({ length: 8 }, () => "字".repeat(40)).join("\n")
    const row = bodyRowOf(text)

    expect(estimateTextLines(text)).toBe(AUTO_COLLAPSE_LINE_LIMIT)
    expect(row.bodyText.replace(/\s/g, "").length).toBe(320)
    expect(row.bodyText.replace(/\s/g, "").length).toBeLessThanOrEqual(
      AUTO_COLLAPSE_CHAR_LIMIT,
    )
    expect(shouldAutoCollapse(row)).toBe(false)
    expect(resolveOpenStepView([row], new Map<string, boolean>(), true)).toEqual({
      openKey: "a-1",
      autoCollapsedKey: null,
    })
  })

  test("E5 自动收起行被用户手动展开 → 永不自动收起", () => {
    const row = bodyRowOf("字".repeat(401))
    expect(resolveOpenStepView([row], new Map<string, boolean>([["a-1", true]]), true)).toEqual({
      openKey: "a-1",
      autoCollapsedKey: null,
    })
  })

  test("E6 用户主动收起长行 → 收起且不带自动收起标注", () => {
    const row = bodyRowOf("字".repeat(401))
    expect(resolveOpenStepView([row], new Map<string, boolean>([["a-1", false]]), true)).toEqual({
      openKey: null,
      autoCollapsedKey: null,
    })
  })

  test("E7 阈值判定幂等，且不修改入参", () => {
    const row = bodyRowOf("字".repeat(401))
    const rows = [row]
    const rowsSnapshot = structuredClone(rows)
    const manualOpen = new Map<string, boolean>([["a-1", true]])
    const manualSnapshot = [...manualOpen.entries()]

    const first = resolveOpenStepView(rows, manualOpen, true)
    const second = resolveOpenStepView(rows, manualOpen, true)
    const third = resolveOpenStepView(rows, manualOpen, true)

    expect(second).toEqual(first)
    expect(third).toEqual(first)
    expect(rows).toEqual(rowsSnapshot)
    expect([...manualOpen.entries()]).toEqual(manualSnapshot)
  })
})

describe("estimateTextLines：行数估算", () => {
  test("空串 → 0", () => {
    expect(estimateTextLines("")).toBe(0)
  })

  test("单短行 → 1", () => {
    expect(estimateTextLines("一行")).toBe(1)
  })

  test("多行逐段相加", () => {
    expect(estimateTextLines("一\n二\n三")).toBe(3)
  })

  test("40 字整 → 1，41 字 → 2（每行按 40 字折算）", () => {
    expect(estimateTextLines("字".repeat(AUTO_COLLAPSE_ESTIMATED_CHARS_PER_LINE))).toBe(1)
    expect(estimateTextLines("字".repeat(AUTO_COLLAPSE_ESTIMATED_CHARS_PER_LINE + 1))).toBe(2)
  })

  test("全空白文本 → 0（不虚增行数）", () => {
    expect(estimateTextLines("\n   \n\t")).toBe(0)
  })
})

/**
 * C-STEP-NOTES@2（2026-11-12 用户现场）：剧本已写完、行头也打了 ✓，
 * 日志窗口最后一行却还停在「模型正在思考」。根因是 done 只写了正文收尾句，
 * 常显说明区没有终态句；而旧的溢出策略只留最早 3 条，补上的终态句也会被挤掉。
 */
describe("C-STEP-NOTES@2 完成行收口终态说明", () => {
  const PROGRESS_NOTES = [
    "正在把这一集的原文交给写作模型",
    "模型正在思考",
    "模型正在往下写",
    "正在检查剧本有没有漏掉的原文",
  ] as const
  const BODY = "第 1 集开场：深夜的写字楼里只剩一盏灯。"

  function writtenMessages(extraNotes: readonly string[] = []): FlowMessage[] {
    const notes = [...PROGRESS_NOTES, ...extraNotes]
    return [
      ...notes.map((text, index) =>
        message(index + 1, "progress", text, { skill: WRITER, ep: 1 }),
      ),
      message(100, "text", BODY, { skill: WRITER, ep: 1 }),
      message(101, "progress", "已写完", { skill: WRITER, ep: 1 }),
    ]
  }

  test("完成行：最后一行是「已写完」，不再出现「模型正在思考」", () => {
    const rows = streamStepRows(writtenMessages(), false)
    expect(rows).toHaveLength(1)
    const lines = rows[0].notesText.split("\n")
    expect(lines[lines.length - 1]).toBe("已写完")
    expect(rows[0].notesText).not.toContain("模型正在思考")
    expect(lines.length).toBeLessThanOrEqual(STREAM_STEP_NOTES_LIMIT)
    // 正文摘要标题不受影响，仍按字数说话
    expect(rows[0].label).toContain("已写 ")
    expect(rows[0].status).toBe("done")
    expect(rows[0].tailText).toBe(rows[0].notesText)
  })

  test("运行中的行不收口：当前进度仍常显", () => {
    const running = writtenMessages().filter((item) => item.text !== "已写完")
    const rows = streamStepRows(running, true)
    expect(rows[0].notesText).toContain("正在检查剧本有没有漏掉的原文")
    expect(rows[0].notesText).toContain("模型正在思考")
  })

  test("说明超过上限时，终态句仍是最后一行", () => {
    const extra = Array.from({ length: 12 }, (_, index) => `补充进度 ${index + 1}`)
    const rows = streamStepRows(writtenMessages(extra), false)
    const lines = rows[0].notesText.split("\n")
    expect(lines.length).toBeLessThanOrEqual(STREAM_STEP_NOTES_LIMIT)
    expect(lines[lines.length - 1]).toBe("已写完")
    expect(rows[0].notesText).toContain("…（还有")
  })

  test("连写多集：终态句被去重后仍挪到最后一行", () => {
    const notes = [
      "模型正在思考",
      "已写完",
      "画风已锁定为「K01」，本次沿用",
      "正在检查剧本有没有漏掉的原文",
    ]
    const rows = streamStepRows(
      notes.map((text, index) =>
        message(index + 1, "progress", text, { skill: WRITER, ep: 1 }),
      ),
      false,
    )
    const lines = rows[0].notesText.split("\n")
    expect(lines[lines.length - 1]).toBe("已写完")
    expect(lines.filter((line) => line === "已写完")).toHaveLength(1)
    expect(rows[0].notesText).toContain("画风已锁定")
  })

  test("没有终态句的历史记录原样保留，不被误改", () => {
    const rows = streamStepRows(
      PROGRESS_NOTES.map((text, index) =>
        message(index + 1, "progress", text, { skill: WRITER, ep: 1 }),
      ),
      false,
    )
    expect(rows[0].notesText).toContain("模型正在思考")
    expect(rows[0].notesText).toContain("正在检查剧本有没有漏掉的原文")
  })
})

describe("不变性与导出常量", () => {
  test("aggregateSteps 不修改入参数组", () => {
    const messages: FlowMessage[] = [
      message(1, "thinking", "先想一想"),
      message(2, "text", "正文第一段", { ep: 1 }),
      message(3, "episode", "分集完成", { episode: EPISODE_PREVIEW }),
      message(4, "error", "这一步没成功"),
    ]
    const snapshot = structuredClone(messages)

    aggregateSteps(messages)

    expect(messages).toEqual(snapshot)
  })

  test("streamStepRows 不修改入参数组", () => {
    const messages: FlowMessage[] = [
      message(1, "thinking", "先想一想"),
      message(2, "text", "正文第一段", { ep: 1 }),
      message(3, "episode", "分集完成", { episode: EPISODE_PREVIEW }),
      message(4, "error", "这一步没成功"),
    ]
    const snapshot = structuredClone(messages)

    streamStepRows(messages, true)

    expect(messages).toEqual(snapshot)
  })

  test("resolveOpenStepSeq 不修改 manualOpen", () => {
    const rows = rowsOf([1, 2, 3])
    const manualOpen = new Map<string, boolean>([
      ["a-2", true],
      ["a-3", false],
    ])
    const snapshot = [...manualOpen.entries()]

    resolveOpenStepSeq(rows, manualOpen, true)

    expect([...manualOpen.entries()]).toEqual(snapshot)
  })

  test("常量口径：截断 48、等待文案逐字、阈值 8 行 / 400 字 / 40 字每行", () => {
    expect(STREAM_STEP_LABEL_MAX_CHARS).toBe(48)
    expect(STREAM_STEP_WAITING_TEXT).toBe("等待")
    expect(STREAM_STEP_WAITING_KEY).toBe("step-waiting")
    expect(STREAM_STEP_AUTO_COLLAPSED_TEXT).toBe("内容较长，已收起")
    expect(AUTO_COLLAPSE_LINE_LIMIT).toBe(8)
    expect(AUTO_COLLAPSE_CHAR_LIMIT).toBe(400)
    expect(AUTO_COLLAPSE_ESTIMATED_CHARS_PER_LINE).toBe(40)
  })
})