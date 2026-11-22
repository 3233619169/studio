import { readFileSync } from "node:fs"
import path from "node:path"

import * as React from "react"
import { renderToString } from "react-dom/server"
import { describe, expect, test } from "vitest"

import { ScriptRefinePanel } from "@/components/onboarding/novel/ScriptRefinePanel"
import { IDLE_REFINE_STREAM } from "@/lib/scriptRefine"
import type { ScriptRefineLog } from "@/types"

/**
 * 「按我的意见改一版」面板的渲染回归（node 环境 + renderToString）。
 *
 * 审核是人看的，所以锁的是「这里没有任何 AI 评分」这几条：
 * - 准入门只有一个：意见非空时按钮才可点；
 * - 页面上出现的每条意见与每条模型回话都来自后端落账的记录，不自己补写；
 * - 剧本已变（stale）时明说记录已失效；
 * - 运行中给停止入口，思考过程走官方 AI Elements Reasoning（源码结构断言，
 *   renderToString 不适合承载 Streamdown 的 markdown 渲染）。
 */

const PANEL_SOURCE = readFileSync(
  path.resolve(import.meta.dirname, "../components/onboarding/novel/ScriptRefinePanel.tsx"),
  "utf8",
)


function logOf(patch: Partial<ScriptRefineLog> = {}): ScriptRefineLog {
  return {
    ok: true,
    ep: 1,
    draft_hash: "current-hash",
    refinements: [],
    latest: null,
    stale: false,
    ...patch,
  }
}

function renderPanel(patch: Partial<React.ComponentProps<typeof ScriptRefinePanel>> = {}) {
  const html = renderToString(
    <ScriptRefinePanel
      ep={1}
      log={null}
      loading={false}
      error=""
      notice=""
      stream={IDLE_REFINE_STREAM}
      running={false}
      notes=""
      noteItems={[]}
      onNotesChange={() => {}}
      llmBusy={false}
      llmStatusText=""
      onStartRefine={() => {}}
      onCancel={() => {}}
      onRefresh={() => {}}
      {...patch}
    />,
  )
  // React SSR 会在插值造成的相邻文本节点之间插 `<!-- -->`，浏览器里没有这些注释。
  // 断言文案前先抹掉，否则跨插值的整句永远匹配不上。
  return html.replaceAll("<!-- -->", "")
}

/** 找出某个按钮的 HTML 片段：按可见文案定位，避免依赖 DOM 查询库 */
function buttonHtmlOf(html: string, label: string): string {
  const index = html.indexOf(`>${label}<`)
  if (index < 0) throw new Error(`没有找到按钮：${label}`)
  const start = html.lastIndexOf("<button", index)
  const end = html.indexOf("</button>", index)
  return html.slice(start, end)
}

/**
 * 按钮是否真的禁用：SSR 下 React 把 disabled 渲染成 `disabled=""` 属性。
 * 不能用 toContain("disabled")——按钮基类里就带 `disabled:pointer-events-none`
 * 这样的工具类，字符串永远命中。
 */
function isDisabled(fragmentHtml: string): boolean {
  return /\sdisabled=""/.test(fragmentHtml)
}

function textareaHtmlOf(html: string): string {
  const start = html.indexOf("<textarea")
  if (start < 0) throw new Error("没有找到意见输入框")
  return html.slice(start, html.indexOf("</textarea>", start))
}

describe("还没有意见：讲清楚这一步在做什么", () => {
  test("说明与入口都在，意见为空时按钮禁用", () => {
    const html = renderPanel()
    expect(html).toContain("第 1 集 · 读完正文，把要改的写在下面")
    expect(html).toContain("一行一条意见")
    expect(html).toContain("模型只按这些意见改")
    expect(html).toContain("还没有意见")
    expect(isDisabled(buttonHtmlOf(html, "按我的意见改一版"))).toBe(true)
    expect(isDisabled(textareaHtmlOf(html))).toBe(false)
  })

  test("整块面板没有任何 AI 评分口径：审核是人看的", () => {
    const html = renderPanel({
      log: logOf({
        refinements: [
          {
            refine_round: 1,
            old_draft_hash: "a",
            new_draft_hash: "b",
            notes: ["补一句对手的利益"],
            refined_at: 1,
            model: "deepseek-reasoner",
            revision_notes: ["已补"],
            formal_revision_count: 1,
          },
        ],
      }),
    })
    for (const banned of ["等级", "总分", "评分", "推荐动作", "风险确认"]) {
      expect(html).not.toContain(banned)
    }
  })
})

describe("写了意见：条数即时上屏，按钮放开", () => {
  const NOTES = "第 2 场对手扣证据的动机没立住，补一句他自己的利益\n集尾钩子换成下一集第一个动作"
  const ITEMS = NOTES.split("\n")

  test("意见原文回填到输入框，计数与拆条一致", () => {
    const html = renderPanel({ notes: NOTES, noteItems: ITEMS })
    expect(textareaHtmlOf(html)).toContain("第 2 场对手扣证据的动机没立住，补一句他自己的利益")
    expect(html).toContain("2 条意见")
    expect(isDisabled(buttonHtmlOf(html, "按我的意见改一版"))).toBe(false)
  })

  test("页面写剧本占着互斥锁时发不出去，只把状态条原样上屏", () => {
    const html = renderPanel({
      notes: NOTES,
      noteItems: ITEMS,
      llmBusy: true,
      llmStatusText: "正在向服务端发送取消信号…",
    })
    expect(isDisabled(buttonHtmlOf(html, "按我的意见改一版"))).toBe(true)
    expect(html).toContain("正在向服务端发送取消信号…")
  })

  test("意见只有空行时仍然禁用（后端准入门同口径）", () => {
    const html = renderPanel({ notes: "\n   \n", noteItems: [] })
    expect(html).toContain("还没有意见")
    expect(isDisabled(buttonHtmlOf(html, "按我的意见改一版"))).toBe(true)
  })
})

describe("运行中：过程输出可停止", () => {
  test("逐场进度与阶段说明上屏，输入框与执行按钮都让位", () => {
    const html = renderPanel({
      running: true,
      stream: {
        ...IDLE_REFINE_STREAM,
        phase: "refining",
        previews: ["第 1 场：对峙保留", "第 2 场：补对手动机"],
        notes: ["已按你的 2 条意见发起精修"],
      },
    })
    expect(html).toContain("正在按你的意见改这一集…")
    expect(html).toContain("第 1 场：对峙保留")
    expect(html).toContain("第 2 场：补对手动机")
    expect(html).toContain("已按你的 2 条意见发起精修")
    expect(isDisabled(buttonHtmlOf(html, "停止"))).toBe(false)
    expect(isDisabled(textareaHtmlOf(html))).toBe(true)
    expect(html).not.toContain(">按我的意见改一版<")
  })

  test("互斥状态条不在运行中重复出现（运行块已经给了进度）", () => {
    const html = renderPanel({ running: true, llmBusy: true, llmStatusText: "正在写第 3 集" })
    expect(html).not.toContain("正在写第 3 集")
  })
})

describe("已落账的精修记录：意见与回话都来自后端", () => {
  test("最新一条展开意见原文与模型逐条回话", () => {
    const html = renderPanel({
      log: logOf({
        refinements: [
          {
            refine_round: 2,
            old_draft_hash: "old",
            new_draft_hash: "new",
            notes: ["第 2 场补对手的利益", "集尾钩子换成下一集第一个动作"],
            refined_at: 1,
            model: "deepseek-reasoner",
            revision_notes: ["已补一句他自己的利益", "钩子已改，原文有出处"],
            formal_revision_count: 1,
          },
        ],
      }),
    })
    expect(html).toContain("第 2 次按意见改 · 2 条意见 · 模型回话 2 条")
    expect(html).toContain("1. 第 2 场补对手的利益")
    expect(html).toContain("2. 集尾钩子换成下一集第一个动作")
    expect(html).toContain("已补一句他自己的利益")
    expect(html).toContain("钩子已改，原文有出处")
    expect(html).not.toContain("剧本已变，这条记录已失效")
  })

  test("剧本又变过（stale）时明说记录已失效", () => {
    const html = renderPanel({
      log: logOf({
        stale: true,
        refinements: [
          {
            refine_round: 1,
            old_draft_hash: "old",
            new_draft_hash: "new",
            notes: ["补一句动机"],
            refined_at: 1,
            model: "deepseek-reasoner",
            revision_notes: ["已补"],
            formal_revision_count: 1,
          },
        ],
      }),
    })
    expect(html).toContain("剧本已变，这条记录已失效")
  })

  test("此前改过几次只列标题，不重复展开意见原文", () => {
    const entry = (round: number) => ({
      refine_round: round,
      old_draft_hash: `old-${round}`,
      new_draft_hash: `new-${round}`,
      notes: [`第 ${round} 次的意见`],
      refined_at: round,
      model: "deepseek-reasoner",
      revision_notes: [`第 ${round} 次的回话`],
      formal_revision_count: 1,
    })
    const html = renderPanel({ log: logOf({ refinements: [entry(1), entry(2), entry(3)] }) })
    expect(html).toContain("此前还改过 2 次")
    expect(html).toContain("第 3 次的意见")
    expect(html).not.toContain("第 1 次的意见")
    expect(html).not.toContain("第 1 次的回话")
  })
})

describe("结果与错误：只显示后端给过的话", () => {
  test("一次动作的结果提示原样上屏", () => {
    expect(renderPanel({ notice: "精修稿已生成；请重新生成后再继续" })).toContain(
      "精修稿已生成；请重新生成后再继续",
    )
  })

  test("校验失败的原因与逐条 issues 一起上屏", () => {
    const html = renderPanel({
      stream: {
        ...IDLE_REFINE_STREAM,
        error: "精修输出未通过校验，原剧本保持不变",
        issues: ["缺 revision_notes", "净稿正文为空"],
      },
    })
    expect(html).toContain("精修输出未通过校验，原剧本保持不变")
    expect(html).toContain("缺 revision_notes")
    expect(html).toContain("净稿正文为空")
  })

  test("请求级错误优先于流内错误，两者不叠成一句", () => {
    const html = renderPanel({ error: "服务没起来", stream: { ...IDLE_REFINE_STREAM, error: "超时" } })
    expect(html).toContain("服务没起来")
    expect(html).not.toContain("超时")
  })
})

describe("模型思考过程用官方 AI Elements Reasoning 组件", () => {
  test("面板从 @/components/ai-elements/reasoning 引入并在流式时挂载", () => {
    expect(PANEL_SOURCE).toContain("@/components/ai-elements/reasoning")
    expect(PANEL_SOURCE).toContain("<ReasoningContent>{stream.thinking}</ReasoningContent>")
    expect(PANEL_SOURCE).toMatch(/<Reasoning[^>]*isStreaming/)
  })

})
