import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, test, vi } from "vitest"

import { PaidBatchDialog, type PaidBatchCandidate } from "@/components/assets/PaidBatchDialog"

/**
 * 批量付费预检护栏的交互拦截测试（方案 §8 验收项「批量按钮无法裸跑」）。
 *
 * 契约：
 * 1) 提示词未就绪的项不可勾选（`待补提示词` + checkbox 禁用），全选只覆盖就绪项；
 * 2) 默认只勾「未出图且就绪」的项，已有图的项需要人明确勾成换版；
 * 3) 确认回调只回传被勾选的 code，界面勾了什么就执行什么；
 * 4) 一项都没勾时确认按钮禁用——付费动作不能空转。
 */

const CANDIDATES: PaidBatchCandidate[] = [
  { code: "CHR-001", name: "叶飞", kind: "character", hasImage: false, promptReady: true },
  { code: "CHR-002", name: "张超", kind: "character", hasImage: false, promptReady: true },
  { code: "SCN-001", name: "紫竹林", kind: "scene", hasImage: true, promptReady: true },
  { code: "PRP-009", name: "残破玉简", kind: "prop", hasImage: false, promptReady: false },
]

function setup(onConfirm = vi.fn()) {
  render(
    <PaidBatchDialog open onOpenChange={() => {}} candidates={CANDIDATES} onConfirm={onConfirm} />,
  )
  return onConfirm
}

function selectionText(n: number) {
  return screen.getByText(new RegExp(`已选 ${n} 项`))
}

describe("PaidBatchDialog 批量付费预检", () => {
  test("提示词未就绪项禁勾，默认只勾未出图且就绪项", () => {
    setup()

    const blocked = screen.getByRole("checkbox", { name: /残破玉简/ }) as HTMLButtonElement
    expect(blocked.disabled).toBe(true)
    expect(screen.getByText("待补提示词")).toBeTruthy()

    // 默认态：两个未出图角色被勾，已出图场景不勾（换版是逐项决策）
    expect(selectionText(2)).toBeTruthy()
    expect(screen.getByText(/首出 2/)).toBeTruthy()
    expect(screen.getByText(/可勾选 3 项/)).toBeTruthy()
  })

  test("确认只回传被勾选的 code", () => {
    const onConfirm = setup()

    fireEvent.click(screen.getByRole("checkbox", { name: /紫竹林/ }))
    expect(selectionText(3)).toBeTruthy()
    expect(screen.getByText(/换版 1/)).toBeTruthy()

    fireEvent.click(screen.getByRole("button", { name: /确认出图 \(3\)/ }))
    expect(onConfirm).toHaveBeenCalledTimes(1)
    expect(onConfirm.mock.calls[0][0]).toEqual(["CHR-001", "CHR-002", "SCN-001"])
  })

  test("取消勾选到 0 项时确认按钮禁用", () => {
    setup()
    const all = screen.getByRole("checkbox", { name: /全选可出图项/ })
    fireEvent.click(all) // 全选
    fireEvent.click(all) // 全不选

    expect(selectionText(0)).toBeTruthy()
    const confirm = screen.getByRole("button", { name: /确认出图 \(0\)/ }) as HTMLButtonElement
    expect(confirm.disabled).toBe(true)
  })

  test("全选只覆盖可出图项，不把未就绪项塞进清单", () => {
    const onConfirm = setup()
    fireEvent.click(screen.getByRole("checkbox", { name: /全选可出图项/ }))
    expect(selectionText(3)).toBeTruthy()

    fireEvent.click(screen.getByRole("button", { name: /确认出图 \(3\)/ }))
    expect(onConfirm.mock.calls[0][0]).toEqual(["CHR-001", "CHR-002", "SCN-001"])
  })
})
