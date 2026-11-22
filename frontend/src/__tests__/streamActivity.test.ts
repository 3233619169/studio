import { afterEach, describe, expect, it, vi } from "vitest"

import { getStreamActivity, recordStreamActivity, streamRequestIdOf } from "@/lib/streamActivity"

afterEach(() => {
  vi.useRealTimers()
})

describe("streamActivity 流内活性台账", () => {
  it("记录与读取：request_id → 最近一次事件时间", () => {
    expect(getStreamActivity("req-1")).toBe(0)
    recordStreamActivity("req-1", 1_700_000_000)
    expect(getStreamActivity("req-1")).toBe(1_700_000_000)
  })

  it("只前进不回退：迟到的旧事件帧不覆盖新时间", () => {
    recordStreamActivity("req-mono", 1_700_000_200)
    recordStreamActivity("req-mono", 1_700_000_100)
    expect(getStreamActivity("req-mono")).toBe(1_700_000_200)
  })

  it("缺省时间取当前时钟；requestId 缺失 / 空白是空操作", () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date("2026-11-21T21:00:00Z"))
    recordStreamActivity(null)
    recordStreamActivity("  ")
    expect(getStreamActivity(null)).toBe(0)

    recordStreamActivity("req-now")
    expect(getStreamActivity("req-now")).toBe(Date.now() / 1000)
  })

  it("容量护栏：超出上限丢最旧记录，台账不会无限膨胀", () => {
    // 先占满上限，再放一条新的 → 最旧的被挤出
    for (let i = 0; i < 200; i += 1) recordStreamActivity(`req-cap-${i}`, 1_700_000_000 + i)
    expect(getStreamActivity("req-cap-0")).toBeGreaterThan(0)
    recordStreamActivity("req-cap-new", 1_700_000_500)
    expect(getStreamActivity("req-cap-0")).toBe(0)
    expect(getStreamActivity("req-cap-new")).toBe(1_700_000_500)
  })

  it("streamRequestIdOf：优先 stream_request_id，旧台账退回 request_id", () => {
    expect(streamRequestIdOf({ stream_request_id: "req-stream", request_id: "job-1" })).toBe("req-stream")
    expect(streamRequestIdOf({ request_id: "job-1" })).toBe("job-1")
    expect(streamRequestIdOf({})).toBe("")
    expect(streamRequestIdOf(null)).toBe("")
    expect(streamRequestIdOf(undefined)).toBe("")
  })
})
