import { render, screen } from "@testing-library/react"
import { describe, expect, test } from "vitest"

import { classifyScriptLine, parseScriptBlocks, ScriptReader } from "@/components/onboarding/novel/ScriptReader"

/**
 * 剧本块解析的顺序契约（缺陷回归）：
 * 旧实现把「以（开头」优先判成舞台指示，导致 `（内心）叶飞（咬牙）：一个月！` 整句被当成
 * direction，角色名与台词都不再结构化——右检查器的「出场角色」统计也因此漏人。
 * 这里锁死三件事：台词优先于舞台指示、动作用独立类型、场景/钩子不被台词正则误吞。
 */

describe("parseScriptBlocks 台词与动作优先级", () => {
  test("带发声方式前缀与情绪后缀的台词拆成 name + modeTag + emotionTag", () => {
    const blocks = parseScriptBlocks("（内心）叶飞（咬牙）：一个月！只剩一个月！")
    expect(blocks[0]).toMatchObject({
      kind: "dialogue",
      name: "叶飞",
      modeTag: "内心",
      emotionTag: "咬牙",
      text: "一个月！只剩一个月！",
    })
    expect(classifyScriptLine("（内心）叶飞（咬牙）：一个月！")).toBe("dialogue")
  })

  test("纯舞台指示仍是 direction，不抢成台词", () => {
    const blocks = parseScriptBlocks("（碎石从穹顶落下）")
    expect(blocks[0]).toMatchObject({ kind: "direction", text: "（碎石从穹顶落下）" })
  })

  test("【动作】独立成 action 块并剥掉裸前缀", () => {
    const blocks = parseScriptBlocks("【动作】叶飞握紧断剑，指节发白。")
    expect(blocks[0]).toEqual({ kind: "action", text: "叶飞握紧断剑，指节发白。" })
    expect(classifyScriptLine("【动作】叶飞握紧断剑")).toBe("action")
  })

  test("场景与集末钩子不被台词正则误判", () => {
    const blocks = parseScriptBlocks("【场景】紫竹林 · 清晨\n【集末钩子】断剑出鞘，剑光映出塔影。")
    expect(blocks[0].kind).toBe("scene")
    expect(blocks[1].kind).toBe("hook")
    expect(classifyScriptLine("【场景】紫竹林 · 清晨")).toBe("scene")
  })
})

describe("ScriptReader 排版", () => {
  test("台词行用行内轻注，动作行不显示【动作】字样", () => {
    render(<ScriptReader text={"（内心）叶飞（咬牙）：一个月！\n【动作】断剑嗡鸣。"} />)
    expect(screen.getByText("叶飞")).toBeTruthy()
    expect(screen.getByText("内心 · 咬牙")).toBeTruthy()
    expect(screen.getByText("断剑嗡鸣。")).toBeTruthy()
    expect(screen.queryByText(/【动作】/)).toBeNull()
  })
})
