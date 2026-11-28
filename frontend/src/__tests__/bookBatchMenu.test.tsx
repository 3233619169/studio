import * as React from "react"
import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, test, vi } from "vitest"

import { BookBatchMenu } from "@/components/onboarding/novel/BookBatchMenu"

function props() {
  return {
    chapterCount: 1453,
    pendingCount: 1451,
    busy: false,
    running: false,
    writeBlockedReason: null,
    canRedoAll: true,
    canRewriteAll: true,
    onImport: vi.fn(),
    onPlan: vi.fn(),
    onWrite: vi.fn(),
    onStop: vi.fn(),
    onExternal: vi.fn(),
    onReplan: vi.fn(),
    onRewrite: vi.fn(),
  }
}

describe("BookBatchMenu", () => {
  test("全书动作收进单一菜单，主画布不再提供批量写稿 CTA", async () => {
    const actions = props()
    const user = userEvent.setup()
    render(<BookBatchMenu {...actions} />)
    expect(screen.queryByRole("button", { name: /写剧本/ })).toBeNull()
    await user.click(screen.getByRole("button", { name: "全书批处理" }))
    expect(screen.getByText("1453 章 · 1451 章待写")).toBeTruthy()
    await user.click(screen.getByRole("menuitem", { name: /批量写剧本/ }))
    await user.click(screen.getByRole("button", { name: "全书批处理" }))
    await user.click(screen.getByRole("menuitem", { name: "外部模型导出 / 回填" }))
    expect(actions.onWrite).toHaveBeenCalledTimes(1)
    expect(actions.onExternal).toHaveBeenCalledTimes(1)
  })

  test("无章节时保留按章生成，运行中切换为温和停止", async () => {
    const actions = { ...props(), chapterCount: 0, pendingCount: 0, running: true }
    const user = userEvent.setup()
    render(<BookBatchMenu {...actions} />)
    await user.click(screen.getByRole("button", { name: "全书批处理" }))
    await user.click(screen.getByRole("menuitem", { name: "按章生成" }))
    await user.click(screen.getByRole("button", { name: "全书批处理" }))
    await user.click(screen.getByRole("menuitem", { name: "停止连写" }))
    expect(actions.onPlan).toHaveBeenCalledTimes(1)
    expect(actions.onStop).toHaveBeenCalledTimes(1)
  })
})
