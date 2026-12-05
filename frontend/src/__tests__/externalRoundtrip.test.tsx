// @vitest-environment jsdom
import { render, screen, waitFor } from "@testing-library/react"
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
    expect(screen.getByText("1/2 · 合计 12 字")).toBeTruthy()
    expect(screen.getByText("2/2 · 合计 12 字")).toBeTruthy()
  })
})
