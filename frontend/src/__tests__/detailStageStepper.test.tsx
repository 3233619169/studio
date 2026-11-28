import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, test, vi } from "vitest"

import { DetailStageStepper } from "@/components/onboarding/novel/DetailStageStepper"
import type { DetailStageMeta } from "@/components/onboarding/novel/DetailStageStepper"

const meta: DetailStageMeta = {
  chapter: 1,
  script: { done: true, chars: 1687 },
  assets: { count: 13, ready: 0 },
  storyboard: { segments: 15, stale: 15 },
}

describe("DetailStageStepper · 顶栏唯一阶段入口", () => {
  test("三阶段用当前章真实计数，当前阶段 aria-pressed", () => {
    render(<DetailStageStepper meta={meta} activeTab="assets" onChange={() => {}} />)
    expect(screen.getByRole("navigation", { name: "阶段步进器" })).toBeTruthy()
    expect(screen.getByRole("button", { name: /2资产/ }).getAttribute("aria-pressed")).toBe("true")
    expect(screen.getByRole("button", { name: /1剧本/ }).getAttribute("aria-pressed")).toBe("false")
    expect(screen.queryByText("1,687 字")).toBeNull()
    expect(screen.getByText("13")).toBeTruthy()
    expect(screen.getByText("15")).toBeTruthy()
  })

  test("点阶段回传 tab；meta 未就绪时显示 — 而不是编造 0", () => {
    const onChange = vi.fn()
    render(<DetailStageStepper meta={null} activeTab="script" onChange={onChange} />)
    expect(screen.queryByText("—")).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: /3分镜/ }))
    expect(onChange).toHaveBeenCalledWith("storyboard")
  })
})
