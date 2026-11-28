import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, test, vi } from "vitest"

import { StoryboardFilmStrip } from "@/components/onboarding/novel/StoryboardFilmStrip"

const SEGMENTS = [
  { segment_id: 1, duration_sec: 15, shot_count: 5, prompt_state: "stale" as const, summary: "紫竹林劈竹" },
  { segment_id: 2, duration_sec: 30, shot_count: 6, prompt_state: "ready" as const, video_url: "/videos/2.mp4", summary: "掌心伤口" },
  { segment_id: 3, duration_sec: 15, shot_count: 4, prompt_state: "ready" as const, summary: "张超挑衅" },
]

describe("StoryboardFilmStrip", () => {
  test("头行只汇总已成片数量，不重复段数与总时长", () => {
    render(<StoryboardFilmStrip segments={SEGMENTS} onJump={() => {}} />)
    expect(screen.getByText("已成片 1/3")).toBeTruthy()
    expect(screen.queryByText(/3 段 · 约 60 秒/)).toBeNull()
  })

  test("每格固定 164px，状态按 已成片 > 待重编 > 提示词就绪 取", () => {
    render(<StoryboardFilmStrip segments={SEGMENTS} onJump={() => {}} />)
    const first = screen.getByLabelText("第 1 段，15 秒，待重编")
    const second = screen.getByLabelText("第 2 段，30 秒，已成片")
    const third = screen.getByLabelText("第 3 段，15 秒，提示词就绪")
    expect(first.className).toContain("w-[164px]")
    expect(second.className).toContain("w-[164px]")
    expect(third.className).toContain("w-[164px]")
    expect(first.querySelector(".bg-destructive")).toBeTruthy()
    expect(second.querySelector(".bg-success")).toBeTruthy()
    expect(third.querySelector(".bg-warning")).toBeTruthy()
  })

  test("点段号回传 segment_id", () => {
    const onJump = vi.fn()
    render(<StoryboardFilmStrip segments={SEGMENTS} onJump={onJump} />)
    fireEvent.click(screen.getByLabelText("第 3 段，15 秒，提示词就绪"))
    expect(onJump).toHaveBeenCalledWith(3)
  })

  test("聚焦段有高亮环且标题保持单行", () => {
    render(<StoryboardFilmStrip segments={SEGMENTS} onJump={() => {}} activeId={2} />)
    const active = screen.getByLabelText("第 2 段，30 秒，已成片")
    expect(active.className).toContain("ring-primary")
    expect(active.querySelector(".truncate")?.textContent).toBe("掌心伤口")
  })
})
