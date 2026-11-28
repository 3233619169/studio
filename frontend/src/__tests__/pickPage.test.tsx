import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, test, vi } from "vitest"

import { PickPage } from "@/components/onboarding/PickPage"
import { writeLastNovelState } from "@/lib/novelUiStateStorage"
import type { DramaInfo } from "@/types"

/**
 * 「我的剧目」页契约（Wave 3）：
 * 1) 剧目 >= 4 才出现轻量搜索框，按书名 / 路径过滤；
 * 2) 搜索与状态 Tabs 叠加生效，清空后恢复；
 * 3) 有历史工作台现场时，卡面副标题行给出「上次：第 X 章 · 阶段」微标签。
 */

function makeDrama(overrides: Partial<DramaInfo> = {}): DramaInfo {
  return {
    id: "d-1",
    name: "叶飞传",
    path: "C:/dramas/叶飞传",
    workspace_status: { status: "initialized", has_source: false },
    ...overrides,
  }
}

const DRAMAS: DramaInfo[] = [
  makeDrama({ id: "d-1", name: "叶飞传", path: "C:/dramas/叶飞传" }),
  makeDrama({ id: "d-2", name: "紫竹林", path: "C:/dramas/紫竹林" }),
  makeDrama({ id: "d-3", name: "断剑", path: "C:/dramas/断剑" }),
  makeDrama({ id: "d-4", name: "古神塔", path: "C:/dramas/古神塔" }),
]

function renderPage(dramas: DramaInfo[]) {
  render(
    <PickPage
      dramas={dramas}
      loading={false}
      activeDramaPath=""
      readError=""
      onRetry={vi.fn()}
      onPick={vi.fn()}
      onImport={vi.fn()}
    />,
  )
}

describe("PickPage 搜索与上次现场", () => {
  beforeEach(() => {
    localStorage.clear()
  })

  test("剧目 >= 4 时出现搜索框，按书名过滤并可清空", async () => {
    renderPage(DRAMAS)

    const input = screen.getByLabelText("搜索剧目")
    fireEvent.change(input, { target: { value: "紫竹" } })

    await waitFor(() => {
      expect(screen.getByText("紫竹林")).toBeTruthy()
      expect(screen.queryByText("叶飞传")).toBeNull()
      expect(screen.queryByText("古神塔")).toBeNull()
    })

    fireEvent.click(screen.getByRole("button", { name: "清空剧目搜索" }))
    await waitFor(() => expect(screen.getByText("叶飞传")).toBeTruthy())
  })

  test("搜索同时匹配路径，未命中时给出空态并一键复位", async () => {
    renderPage(DRAMAS)

    fireEvent.change(screen.getByLabelText("搜索剧目"), { target: { value: "断剑" } })
    await waitFor(() => expect(screen.getByText("断剑")).toBeTruthy())

    fireEvent.change(screen.getByLabelText("搜索剧目"), { target: { value: "不存在的剧" } })
    await waitFor(() => expect(screen.getByText("没有匹配的剧目")).toBeTruthy())

    fireEvent.click(screen.getByRole("button", { name: "查看全部剧目" }))
    await waitFor(() => expect(screen.getByText("叶飞传")).toBeTruthy())
  })

  test("剧目少于 4 时不渲染搜索框", async () => {
    renderPage(DRAMAS.slice(0, 3))
    expect(screen.queryByLabelText("搜索剧目")).toBeNull()
    // 章节数预取是异步的，等它落账后再结束，避免 act 警告
    await waitFor(() => expect(screen.getByText("叶飞传")).toBeTruthy())
  })

  test("有历史现场时卡面显示「上次：第 X 章 · 阶段」微标签", async () => {
    writeLastNovelState("d-1", { chapter: 12, tab: "storyboard", scriptView: null })
    writeLastNovelState("d-2", { chapter: 3, tab: "assets", scriptView: null })

    renderPage(DRAMAS)

    await waitFor(() => {
      expect(screen.getByText("上次：第 12 章 · 分镜")).toBeTruthy()
      expect(screen.getByText("上次：第 3 章 · 资产")).toBeTruthy()
    })
  })

  test("有历史现场时显示续作入口，点击直接恢复该剧目", async () => {
    writeLastNovelState("d-2", { chapter: 3, tab: "assets", scriptView: null })
    const onPick = vi.fn()
    render(
      <PickPage dramas={DRAMAS} loading={false} activeDramaPath="" readError="" onRetry={vi.fn()} onPick={onPick} onImport={vi.fn()} />,
    )
    const continueButton = screen.getByRole("button", { name: /最近正在制作/ })
    await waitFor(() => expect(screen.getAllByText("章节待识别").length).toBe(DRAMAS.length))
    expect(continueButton.textContent).toContain("第 3 章 · 资产")
    fireEvent.click(continueButton)
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ id: "d-2" }))
  })
})
