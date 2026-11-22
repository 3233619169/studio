import { describe, expect, it } from "vitest"

import { absoluteTimeLabel, relativeTimeLabel } from "@/lib/relativeTime"

/** 固定基准：2026-11-21 22:39:51 本地时间（与产物 generated_at 的 ISO 带时区格式对齐） */
const NOW = new Date(2026, 10, 21, 22, 39, 51).getTime()

function isoAgo(ms: number): string {
  return new Date(NOW - ms).toISOString()
}

describe("relativeTime 相对时间标签", () => {
  it("分钟内是「刚刚」，小时内报分钟，天内报小时", () => {
    expect(relativeTimeLabel(isoAgo(0), NOW)).toBe("刚刚")
    expect(relativeTimeLabel(isoAgo(59_000), NOW)).toBe("刚刚")
    expect(relativeTimeLabel(isoAgo(60_000), NOW)).toBe("1 分钟前")
    expect(relativeTimeLabel(isoAgo(22 * 60_000), NOW)).toBe("22 分钟前")
    expect(relativeTimeLabel(isoAgo(60 * 60_000), NOW)).toBe("1 小时前")
    expect(relativeTimeLabel(isoAgo(5 * 60 * 60_000), NOW)).toBe("5 小时前")
  })

  it("跨天报天数，一周以上退回绝对日期", () => {
    expect(relativeTimeLabel(isoAgo(26 * 60 * 60_000), NOW)).toBe("1 天前")
    expect(relativeTimeLabel(isoAgo(6 * 24 * 60 * 60_000), NOW)).toBe("6 天前")
    expect(relativeTimeLabel(isoAgo(8 * 24 * 60 * 60_000), NOW)).toMatch(/^\d{1,2}月\d{1,2}日$/)
  })

  it("未来时间戳（时钟偏差）按刚刚处理，不出现负数", () => {
    expect(relativeTimeLabel(new Date(NOW + 5 * 60_000).toISOString(), NOW)).toBe("刚刚")
  })

  it("非法输入返回空串，不抛错", () => {
    expect(relativeTimeLabel("", NOW)).toBe("")
    expect(relativeTimeLabel("not-a-date", NOW)).toBe("")
  })

  it("absoluteTimeLabel 给本地格式化；带时区偏移的 ISO 正确换算", () => {
    const iso = new Date(2026, 10, 21, 22, 39, 51).toISOString()
    expect(absoluteTimeLabel(iso)).toBe("2026-11-21 22:39:51")
    expect(absoluteTimeLabel("bad")).toBe("bad")
  })
})
