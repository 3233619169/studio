import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, test, vi } from "vitest"

import { StoryboardReelDialog } from "@/components/onboarding/novel/stages/StoryboardReelDialog"

/**
 * 连片预演契约（Wave 2 · 视听分镜工作台）：
 * 1) 段序以 `segment_id` 为准，调用方传乱序也不影响播放顺序；
 * 2) 当前段 `ended` 后自动切下一段（不是循环重播）；
 * 3) 待出片段给一张提示卡 + 手动跳过，跳完即收场；
 * 4) 进度条按段可点，点哪段跳哪段。
 */

const REEL = [
  { segment_id: 2, duration_sec: 15, video_url: "https://x/2.mp4", summary: "第二段对峙" },
  { segment_id: 1, duration_sec: 10, video_url: "https://x/1.mp4", summary: "第一段空镜" },
  { segment_id: 3, duration_sec: 12, summary: "第三段待出片" },
]

function setup(skipDelayMs = 60_000) {
  render(
    <StoryboardReelDialog
      open
      onOpenChange={() => {}}
      segments={REEL}
      chapterLabel="第 7 章"
      skipDelayMs={skipDelayMs}
    />,
  )
}

describe("StoryboardReelDialog 连片预演", () => {
  test("按 segment_id 排序起播，当前段 ended 后自动切下一段", () => {
    setup()

    // 传进来的数组第 1 项是段 2，播放仍从段 1 开始
    expect(screen.getByLabelText("第 1 段成片")).toBeTruthy()
    expect(screen.getByText(/第 1\/3 段 · 段 1/)).toBeTruthy()

    fireEvent.ended(screen.getByLabelText("第 1 段成片"))

    expect(screen.getByLabelText("第 2 段成片")).toBeTruthy()
    expect(screen.getByText(/第 2\/3 段 · 段 2/)).toBeTruthy()
    expect(screen.queryByLabelText("第 1 段成片")).toBeNull()
  })

  test("待出片段显示提示卡，手动跳过直接进下一段/收场", () => {
    setup()

    fireEvent.click(screen.getByRole("button", { name: "跳到第 3 段" }))
    expect(screen.getByText("本段尚未出片")).toBeTruthy()
    expect(screen.getByText(/秒后自动跳过/)).toBeTruthy()

    fireEvent.click(screen.getByRole("button", { name: /跳过本段/ }))
    expect(screen.getByText("本场预演结束")).toBeTruthy()
    expect(screen.getByRole("button", { name: /重新播放/ })).toBeTruthy()
  })

  test("进度条按段可点：点第 2 段直接切到第 2 段成片", () => {
    setup()

    fireEvent.click(screen.getByRole("button", { name: "跳到第 2 段" }))
    expect(screen.getByLabelText("第 2 段成片")).toBeTruthy()
    expect(screen.getByRole("button", { name: "跳到第 2 段" }).getAttribute("aria-current")).toBe("true")
    expect(screen.getByText("第二段对峙")).toBeTruthy()
  })

  test("重新播放回到第 1 段", () => {
    setup()

    fireEvent.click(screen.getByRole("button", { name: "跳到第 3 段" }))
    fireEvent.click(screen.getByRole("button", { name: /跳过本段/ }))
    fireEvent.click(screen.getByRole("button", { name: /重新播放/ }))
    expect(screen.getByLabelText("第 1 段成片")).toBeTruthy()
    expect(screen.getByText(/第 1\/3 段 · 段 1/)).toBeTruthy()
  })

  test("关闭态不渲染播放器", () => {
    render(
      <StoryboardReelDialog open={false} onOpenChange={vi.fn()} segments={REEL} />,
    )
    expect(screen.queryByText("连片预演")).toBeNull()
  })
})
