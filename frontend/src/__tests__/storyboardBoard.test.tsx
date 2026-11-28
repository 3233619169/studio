import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, test, vi } from "vitest"

import { StoryboardBoard } from "@/components/onboarding/novel/StoryboardBoard"

const segments = [
  {
    segment_id: 1,
    duration_sec: 15,
    shot_count: 5,
    prompt_state: "stale" as const,
    shots: [{ local_id: 1, frame_url: "https://example.com/frame-1.jpg" }],
  },
  { segment_id: 2, duration_sec: 15, shot_count: 3, prompt_state: "ready" as const, shots: [{ local_id: 1 }] },
]

describe("StoryboardBoard · 封面墙", () => {
  test("有帧显示真图，无帧明说待出图；失活优先于状态文案", () => {
    render(<StoryboardBoard segments={segments} onOpen={() => {}} />)
    expect(screen.getByRole("img", { name: "段 1 封面" }).getAttribute("src")).toBe("https://example.com/frame-1.jpg")
    expect(screen.getByText(/16:9 帧位/)).toBeTruthy()
    expect(screen.getAllByText("待重编").length).toBe(1)
  })

  test("点封面回传段号（由面板切到单段聚焦）", () => {
    const onOpen = vi.fn()
    render(<StoryboardBoard segments={segments} onOpen={onOpen} />)
    fireEvent.click(screen.getByRole("button", { name: /段 2/ }))
    expect(onOpen).toHaveBeenCalledWith(2)
  })
})
