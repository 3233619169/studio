import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest"

import { ChapterMiniOutline } from "@/components/onboarding/novel/ChapterMiniOutline"
import { InspectorToggleButton, WorkbenchInspector } from "@/components/onboarding/novel/WorkbenchInspector"
import type { ChapterItem } from "@/types"

/**
 * 四区骨架契约（方案 P1）：
 * 1) 左侧章节列表在数据层是全量，全部行进入列表；
 * 2) 当前章高亮且点击自身不触发跳转，点邻章才回调；
 * 3) 右检查器只承载「选中对象详情」（资产详情 / 分镜段提示词），
 *    旧概览面板（阶段 chip / 本章进度 / 门禁 / 人工核验）已删除。
 */

function makeChapters(count: number): ChapterItem[] {
  return Array.from({ length: count }, (_, idx) => ({
    num: idx + 1,
    title: `章节 ${idx + 1}`,
    chars: 1000,
    excerpt: "",
  })) as ChapterItem[]
}

describe("ChapterMiniOutline", () => {
  beforeEach(() => {
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(600)
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(244)
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(600)
    vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(244)
  })
  afterEach(() => vi.restoreAllMocks())
  test("章节列表显示全量总数，并高亮当前章", () => {
    const chapters = makeChapters(40)
    render(
      <ChapterMiniOutline
        chapters={chapters}
        currentNum={20}
        statusOf={() => "done"}
        onJump={() => {}}
      />,
    )
    expect(screen.getByText("章节列表")).toBeTruthy()
    expect(screen.getByText("共 40 章")).toBeTruthy()
    expect(screen.getByText("章节 1")).toBeTruthy()
    expect(screen.queryByText("章节 40")).toBeNull()
    expect(screen.getByText("章节 20").closest("button")?.getAttribute("aria-current")).toBe("true")
  })

  test("120 章使用虚拟滚动且保留当前章定位，不再提供分页器", async () => {
    const { container } = render(
      <ChapterMiniOutline
        chapters={makeChapters(120)}
        currentNum={105}
        statusOf={() => "pending"}
        onJump={() => {}}
      />,
    )
    expect(screen.queryByRole("button", { name: "上一页" })).toBeNull()
    expect(screen.queryByRole("button", { name: "下一页" })).toBeNull()
    expect(screen.queryByLabelText("选择章节区间")).toBeNull()
    expect(container.querySelector("[style*='height: 4320px']")).toBeTruthy()
    expect(container.querySelectorAll("[data-virtual-index]").length).toBeLessThan(120)
    fireEvent.scroll(screen.getByTestId("chapter-outline-scroll"), { target: { scrollTop: 3500 } })
    await waitFor(() => {
      expect(screen.getByText("章节 105").closest("button")?.getAttribute("aria-current")).toBe("true")
    })
  })

  test("点邻章回调，点当前章不回调", () => {
    const onJump = vi.fn()
    render(
      <ChapterMiniOutline chapters={makeChapters(5)} currentNum={2} statusOf={() => "pending"} onJump={onJump} />,
    )
    fireEvent.click(screen.getByText("章节 3").closest("button")!)
    expect(onJump).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByText("章节 2").closest("button")!)
    expect(onJump).toHaveBeenCalledTimes(1)
  })

  test("搜索跨全量章节：远端章也能命中", () => {
    render(
      <ChapterMiniOutline chapters={makeChapters(40)} currentNum={20} statusOf={() => "done"} onJump={() => {}} />,
    )
    fireEvent.change(screen.getByPlaceholderText("搜索章节…"), { target: { value: "35" } })
    expect(screen.getByText("章节 35")).toBeTruthy()
    expect(screen.queryByText("章节 20")).toBeNull()
  })

  test("筛选有失活只看有 staleShots 的章；跳章输入已并入顶部搜索，不再有独立 # 输入框", () => {
    const onJump = vi.fn()
    render(
      <ChapterMiniOutline
        chapters={makeChapters(40)}
        currentNum={20}
        statusOf={() => "done"}
        staleShots={{ 7: 2 }}
        onJump={onJump}
      />,
    )
    fireEvent.click(screen.getByRole("button", { name: "有失活" }))
    expect(screen.getByText("章节 7")).toBeTruthy()
    expect(screen.queryByText("章节 20")).toBeNull()
    expect(screen.queryByLabelText("跳到指定章")).toBeNull()
  })
})

describe("WorkbenchInspector", () => {
  test("只承载选中对象详情：detail 渲染进 aside，概览面板零残留", () => {
    const { container } = render(
      <WorkbenchInspector heading="分镜 · 段 3 提示词" detail={<div>段 3 提示词内容</div>} />,
    )
    expect(screen.getByText("段 3 提示词内容")).toBeTruthy()
    expect(screen.getByRole("complementary", { name: "分镜 · 段 3 提示词" })).toBeTruthy()
    expect(container.querySelector("aside")?.className).toContain("xl:flex")
    expect(screen.queryByText("当前阶段")).toBeNull()
    expect(screen.queryByText("本章进度")).toBeNull()
    expect(screen.queryByText("本章门禁")).toBeNull()
    expect(screen.queryByText("人工核验 · 机检看不见")).toBeNull()
  })

  test("drawer 形态铺满抽屉，不带 xl 隐藏", () => {
    const { container } = render(
      <WorkbenchInspector variant="drawer" detail={<div>资产详情</div>} />,
    )
    expect(screen.getByText("资产详情")).toBeTruthy()
    expect(container.querySelector("aside")?.className).not.toContain("hidden xl:flex")
  })

  test("InspectorToggleButton 只报真实门禁数，无门禁不编造分母", () => {
    render(<InspectorToggleButton open={false} gateOk={2} gateTotal={4} onClick={() => {}} />)
    expect(screen.getByText("质检")).toBeTruthy()
    expect(screen.getByText("2/4")).toBeTruthy()
  })
})
