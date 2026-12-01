import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, test, vi } from "vitest"

import {
  VideoBatchDialog,
  type VideoBatchCandidate,
} from "@/components/onboarding/novel/stages/VideoBatchDialog"

/**
 * 批量导出出片包预检契约（Wave 2 · 付费动作前置校验）：
 * 1) `prompt_state === "stale"` 的段必须在清单里禁勾，并写明为什么；
 * 2) 默认只勾「未出片且提示词就绪」的段，已有成片的段默认不勾；
 * 3) 确认只回传被勾选的段，且按段号升序（执行端据此顺序逐段触发出片包下载）。
 */

const CANDIDATES: VideoBatchCandidate[] = [
  { segmentId: 1, durationLabel: "15s", modelLabel: "Seedance 2.0", promptState: "ready", hasVideo: false },
  {
    segmentId: 2,
    durationLabel: "15s",
    modelLabel: "Seedance 2.0",
    promptState: "stale",
    hasVideo: false,
    staleReason: "本段分镜卡已改，出片提示词还是旧稿",
  },
  { segmentId: 3, durationLabel: "12s", modelLabel: "Seedance 2.0", promptState: "ready", hasVideo: true },
]

function setup(onConfirm = vi.fn()) {
  render(
    <VideoBatchDialog
      open
      onOpenChange={() => {}}
      candidates={CANDIDATES}
      onConfirm={onConfirm}
    />,
  )
  return onConfirm
}

describe("VideoBatchDialog 批量出片预检", () => {
  test("stale 段禁勾并注明原因，默认只勾未出片且就绪的段", () => {
    setup()

    const stale = screen.getByRole("checkbox", { name: "段 2" }) as HTMLButtonElement
    expect(stale.disabled).toBe(true)
    expect(screen.getByText("本段分镜卡已改，出片提示词还是旧稿")).toBeTruthy()
    expect(screen.getAllByText("需重编").length).toBe(1)

    // 已有成片的段默认不勾，只勾段 1
    expect((screen.getByRole("checkbox", { name: "段 1" }) as HTMLButtonElement).getAttribute("aria-checked")).toBe("true")
    expect((screen.getByRole("checkbox", { name: "段 3" }) as HTMLButtonElement).getAttribute("aria-checked")).toBe("false")
    expect(screen.getByText(/已选 1 段/)).toBeTruthy()
  })

  test("确认只执行勾选的段，且按段号升序回传", () => {
    const onConfirm = setup()

    // 先加勾段 3（重导一份包），此时应为 [1, 3]
    fireEvent.click(screen.getByRole("checkbox", { name: "段 3" }))
    expect(screen.getByText(/已选 2 段/)).toBeTruthy()

    // 再取消段 1，只剩段 3
    fireEvent.click(screen.getByRole("checkbox", { name: "段 1" }))
    expect(screen.getByText(/已选 1 段/)).toBeTruthy()

    fireEvent.click(screen.getByRole("button", { name: /逐段下载出片包/ }))
    expect(onConfirm).toHaveBeenCalledTimes(1)
    expect(onConfirm.mock.calls[0][0]).toEqual([3])
  })

  test("全选只覆盖可勾选段，stale 段永远进不了执行队列", () => {
    const onConfirm = setup()

    fireEvent.click(screen.getByRole("checkbox", { name: "全选可出片段" }))
    expect(screen.getByText(/已选 2 段/)).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: /逐段下载出片包/ }))
    expect(onConfirm.mock.calls[0][0]).toEqual([1, 3])
    expect((screen.getByRole("checkbox", { name: "段 2" }) as HTMLButtonElement).disabled).toBe(true)
  })

  test("一段都没勾时确认按钮不可点（避免空提交）", () => {
    setup()

    fireEvent.click(screen.getByRole("checkbox", { name: "段 1" }))
    const confirm = screen.getByRole("button", { name: /逐段下载出片包/ }) as HTMLButtonElement
    expect(confirm.disabled).toBe(true)
    expect(screen.getByText(/已选 0 段/)).toBeTruthy()
  })
})
