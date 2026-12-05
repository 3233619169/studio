// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { ExternalResultDialog } from "@/components/onboarding/novel/ExternalResultDialog"

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  })
}

/**
 * 资产提取（清单）模式多分块展示：后端把一次导出拆成多个 batch 时，
 * 前端必须逐块渲染复制卡片，每块一个独立复制入口，禁止只展示第一批。
 * 卡片结构与提示词阶段一致，本用例只锁「复制入口数量」这一可观察口径。
 */
describe("外部资产提取模式多分块展示", () => {
  it("list 模式返回 2 个批次时渲染 2 个独立复制入口", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse({
          ok: true,
          stage: "list",
          ep: 2,
          batches: [
            {
              batch: "1/2",
              codes: [],
              messages: [
                { role: "system", content: "system-1" },
                { role: "user", content: "user-1" },
              ],
              chars: { system: 7, user: 5, total: 12 },
            },
            {
              batch: "2/2",
              codes: [],
              messages: [
                { role: "system", content: "system-2" },
                { role: "user", content: "user-2" },
              ],
              chars: { system: 7, user: 5, total: 12 },
            },
          ],
        }),
      ),
    )

    render(
      <ExternalResultDialog kind="asset" open onOpenChange={() => {}} dramaPath="p" ep={2} />,
    )

    await waitFor(() => {
      expect(screen.getAllByRole("button", { name: /复制这一批/ })).toHaveLength(2)
    })
    expect(screen.getByText("1/2 · 第 1/2 块 · 合计 12 字")).toBeTruthy()
    expect(screen.getByText("2/2 · 第 2/2 块 · 合计 12 字")).toBeTruthy()
  })

  /**
   * 真实后端格式：提取批次是 `batch="extract"` + `chars` 整数 + chunk_index/chunk_total。
   * 三个可观察口径：多块时不残留单块复制框、标题不出现 undefined、复制状态按块隔离。
   */
  it("多块提取按真实后端结构渲染：无单块框、字数安全、复制状态不串台", async () => {
    const writeText = vi.fn(async () => undefined)
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    })
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse({
          ok: true,
          stage: "extract",
          ep: 2,
          messages: [
            { role: "system", content: "system-1" },
            { role: "user", content: "user-1" },
          ],
          batches: [
            {
              batch: "extract",
              chunk_index: 1,
              chunk_total: 2,
              items: [],
              messages: [
                { role: "system", content: "system-1" },
                { role: "user", content: "user-1" },
              ],
              chars: 120,
            },
            {
              batch: "extract",
              chunk_index: 2,
              chunk_total: 2,
              items: [],
              messages: [
                { role: "system", content: "system-2" },
                { role: "user", content: "user-2" },
              ],
              chars: 130,
            },
          ],
        }),
      ),
    )

    render(
      <ExternalResultDialog kind="asset" open onOpenChange={() => {}} dramaPath="p" ep={2} />,
    )

    await waitFor(() => {
      expect(screen.getAllByRole("button", { name: /复制这一批/ })).toHaveLength(2)
    })
    // 1) 多块时不再同时渲染单块「复制完整提示词」
    expect(screen.queryByRole("button", { name: /复制完整提示词/ })).toBeNull()
    // 2) 字数取整数 chars，标题不出现 undefined
    expect(screen.queryByText(/undefined/)).toBeNull()
    expect(screen.getByText("extract · 第 1/2 块 · 合计 120 字")).toBeTruthy()
    expect(screen.getByText("extract · 第 2/2 块 · 合计 130 字")).toBeTruthy()

    // 3) 点第 1 块只让第 1 块变为已复制，第 2 块保持可复制
    fireEvent.click(screen.getAllByRole("button", { name: /复制这一批/ })[0])
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /已复制/ })).toBeTruthy()
    })
    expect(screen.getAllByRole("button", { name: /复制这一批/ })).toHaveLength(1)
    expect(writeText).toHaveBeenCalledTimes(1)
  })
})
