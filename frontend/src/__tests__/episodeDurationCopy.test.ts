import { readFileSync } from "node:fs"
import path from "node:path"

import * as React from "react"
import { renderToString } from "react-dom/server"
import { describe, expect, it } from "vitest"

import { EpisodeRows } from "@/components/onboarding/novel/EpisodeRows"
import {
  episodeCountCheckOf,
  episodeOf,
  FLOW_SKILLS,
  initialFlowState,
  reduceFlow,
} from "@/lib/novelFlow"
import type { FlowEpisodePreview, FlowState } from "@/lib/novelFlow"

/**
 * 前端口径对齐的回归探针（node 环境，零 DOM、零网络）。
 *
 * 冻结契约 `C-UI-COPY@1`（plan §2.2.552-587）：
 * 1) 拆集方式说明逐字为「按剧情自然断点自动拆，每集约 90 秒（60~180 秒）。」；
 * 2) `plan_saved` 只报原文事实（原文字数直取后端）——容量不是集数判据，
 *    所以不再出现「容量建议约 N 集」或「按多少秒一集估算约 N 集」；
 * 3) `capacityHintOf` 对非法 `seconds_per_episode` 返回 `null`，绝不补默认 90；
 * 4) `EpisodeRows` 原料口径（`C-CHARS-BASIS@1`）：原料行只认后端 `chars`
 *    （缺失/非数/负数不渲染、不虚构默认值），< chars_floor 附「低于下限」warn 徽标、
 *    > chars_ceiling 附「超出上限」danger 徽标；floor/ceiling 缺失或为 0 不渲染对照区间；
 *    「目标 X 秒」与「本集原料约 N 字」分列展示；「折算约」不再是分集行主口径。
 *
 * 能力边界：node 无法挂载 Radix / 触发交互，「浏览器上的实际渲染」归 T6 人工验收；
 * 本文件只冻结可由纯函数与源码字符串判定的口径。
 */

const PAGE_SOURCE = readFileSync(
  path.resolve(import.meta.dirname, "../components/onboarding/NovelFlowPage.tsx"),
  "utf8",
)

const ROWS_SOURCE = readFileSync(
  path.resolve(import.meta.dirname, "../components/onboarding/novel/EpisodeRows.tsx"),
  "utf8",
)

const FLOW_SOURCE = readFileSync(
  path.resolve(import.meta.dirname, "../lib/novelFlow.ts"),
  "utf8",
)

/** 观察 `plan_saved` 追加的那条分集文案（与页面消费路径同一 reducer）。 */
function planSavedTextOf(rawPlan: Record<string, unknown>): string {
  const state = reduceFlow(initialFlowState, {
    type: "plan_event",
    event: "plan_saved",
    data: { plan: rawPlan },
  })
  return lastTextOf(state)
}

function lastTextOf(state: FlowState): string {
  const message = state.messages[state.messages.length - 1]
  if (!message) throw new Error("消息流为空，无法取最后一条")
  return message.text
}

function singleEpisodePlan(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    schema_version: 1,
    plan_id: "plan-duration",
    revision: 1,
    status: "ready",
    episode_count: 1,
    episodes: [{
      ep: 1,
      episode_id: "EP-001",
      title: "雨夜来客",
      target_seconds: 90,
      source_spans: [{ chapter: 1, start_line: 1, end_line: 10 }],
    }],
    ...overrides,
  }
}

const BASIS = "原文 2626 字"

const CAPACITY_HINT_BASE = {
  total_source_chars: 2626,
  per_ep_chars: 3645,
  lo: 1,
  hi: 1,
  recommended: 1,
}

// ───────────────── ① 拆集说明文案逐字 ─────────────────

describe("① 拆集方式提示文案", () => {
  const EXPECTED = "按剧情自然断点自动拆，每集约 90 秒（60~180 秒）。"

  it("页面文案逐字为「每集约 90 秒（60~180 秒）」", () => {
    expect(PAGE_SOURCE).toContain(EXPECTED)
  })

  it("旧口径「每集约 60 秒」在页面源码里零残留", () => {
    expect(PAGE_SOURCE).not.toContain("每集约 60 秒")
    expect(PAGE_SOURCE).not.toContain("每约 60 秒")
  })

  it("落库文案里不再出现写死的「按 60 秒一集」", () => {
    expect(FLOW_SOURCE).not.toContain("按 60 秒一集")
  })
})

// ───────────────── ② plan_saved 的原文事实（容量不再是判据） ─────────────────

describe("② plan_saved 只报原文事实，不给集数结论", () => {
  it("hint 给了秒数也不估算集数：只报原文字数", () => {
    const text = planSavedTextOf(singleEpisodePlan({
      capacity_hint: { ...CAPACITY_HINT_BASE, basis: BASIS, seconds_per_episode: 90 },
    }))
    expect(text).toBe("分集已经拆好，共 1 集。原文 2626 字。")
    expect(text).not.toContain("秒")
    expect(text).not.toContain("约")
  })

  it("计划顶层 target_seconds=60 的旧项目同样只报字数（不按秒数反推集数）", () => {
    const text = planSavedTextOf(singleEpisodePlan({
      target_seconds: 60,
      capacity_hint: { ...CAPACITY_HINT_BASE, basis: BASIS },
    }))
    expect(text).toBe("分集已经拆好，共 1 集。原文 2626 字。")
    expect(text).not.toContain("60 秒")
    expect(text).not.toContain("容量")
  })

  it("recommended / seconds_per_episode 都缺 → 仍只报字数，不含任何集数建议", () => {
    const text = planSavedTextOf(singleEpisodePlan({
      capacity_hint: { ...CAPACITY_HINT_BASE, basis: BASIS },
    }))
    expect(text).toBe("分集已经拆好，共 1 集。原文 2626 字。")
    expect(text).not.toContain("秒")
    expect(text).not.toContain("容量建议")
  })

  it("集数结论彻底退场：秒数与建议集数都不再进文案", () => {
    const text = planSavedTextOf(singleEpisodePlan({
      target_seconds: 60,
      capacity_hint: { ...CAPACITY_HINT_BASE, basis: BASIS, seconds_per_episode: 90 },
    }))
    // 旧口径「按 90 秒一集估算约 N 集」已删除：容量不是集数的判据
    expect(text).not.toContain("估算")
    expect(text).not.toContain("容量建议")
    expect(text).toContain("原文 2626 字")
  })

  it("basis 为空 / 字数非法时整句不出（不编数字）", () => {
    for (const capacity_hint of [
      { ...CAPACITY_HINT_BASE, basis: "", seconds_per_episode: 90 },
      { ...CAPACITY_HINT_BASE, basis: BASIS, total_source_chars: 0, seconds_per_episode: 90 },
      { basis: BASIS, recommended: 1, seconds_per_episode: 90 },
    ]) {
      expect(planSavedTextOf(singleEpisodePlan({ capacity_hint })))
        .toBe("分集已经拆好，共 1 集")
    }
  })
})

// ───────────────── ③ capacityHintOf 的秒数解析 ─────────────────

describe("③ capacity_hint.seconds_per_episode 解析", () => {
  it("字符串 / 0 / 负数 / NaN / 缺失 → secondsPerEpisode 为 null（不编默认 90）", () => {
    for (const seconds of ["90", 0, -90, Number.NaN, null, undefined]) {
      const check = episodeCountCheckOf({
        requested: null,
        actual: 1,
        requires_confirmation: false,
        count_status: "over",
        capacity_hint: { ...CAPACITY_HINT_BASE, seconds_per_episode: seconds },
        episodes: [],
        out_of_range: [],
      })
      expect(check?.capacity?.secondsPerEpisode, String(seconds)).toBeNull()
    }
  })

  it("合法正数原样透传（90 / 60 / 小数）", () => {
    for (const seconds of [90, 60, 75.5]) {
      const check = episodeCountCheckOf({
        requested: null,
        actual: 1,
        requires_confirmation: false,
        count_status: "over",
        capacity_hint: { ...CAPACITY_HINT_BASE, seconds_per_episode: seconds },
        episodes: [],
        out_of_range: [],
      })
      expect(check?.capacity?.secondsPerEpisode, String(seconds)).toBe(seconds)
    }
  })
})

// ───────────────── ④ 分集行：原料口径展示（C-CHARS-BASIS@1） ─────────────────

function preview(overrides: Partial<FlowEpisodePreview> = {}): FlowEpisodePreview {
  return {
    ep: 1,
    title: "",
    seconds: null,
    targetSeconds: null,
    chars: null,
    charsFloor: null,
    charsCeiling: null,
    segments: null,
    chapters: [],
    ...overrides,
  }
}

function renderRows(episodes: FlowEpisodePreview[]): string {
  return renderToString(
    React.createElement(EpisodeRows, { episodes, numbers: null }),
  )
}

describe("④ 分集行原料口径展示", () => {
  it("原料行格式：「本集原料约 N 字」直取后端 chars，目标时长分列展示", () => {
    const html = renderRows([preview({ ep: 1, title: "雨夜来客", chars: 3645, targetSeconds: 90 })])
    expect(html).toContain("本集原料约 3645 字")
    expect(html).toContain("目标 90 秒")
    // 秒口径不再是分集行主口径：「折算约」退场
    expect(html).not.toContain("折算约")
  })

  it("异常判定：chars < chars_floor → warn「低于下限」；chars > chars_ceiling → danger「超出上限」", () => {
    const under = renderRows([preview({ chars: 100, charsFloor: 2400, charsCeiling: 4400 })])
    expect(under).toContain("低于下限")
    expect(under).not.toContain("超出上限")

    const over = renderRows([preview({ chars: 6000, charsFloor: 2400, charsCeiling: 4400 })])
    expect(over).toContain("超出上限")
    expect(over).not.toContain("低于下限")
  })

  it("区间内（含 floor 与 ceiling 边界）中性：无异常徽标，原料行照常展示", () => {
    for (const chars of [2400, 3600, 4400]) {
      const html = renderRows([preview({ chars, charsFloor: 2400, charsCeiling: 4400 })])
      expect(html, String(chars)).not.toContain("低于下限")
      expect(html, String(chars)).not.toContain("超出上限")
      expect(html, String(chars)).toContain(`本集原料约 ${chars} 字`)
    }
  })

  it("floor / ceiling 为 0 或缺失时不渲染对照区间：原料行照常、不判异常", () => {
    for (const [charsFloor, charsCeiling] of [
      [null, null],
      [0, 0],
    ] as Array<[number | null, number | null]>) {
      const html = renderRows([preview({ chars: 100, charsFloor, charsCeiling })])
      expect(html, `floor=${charsFloor} ceiling=${charsCeiling}`).toContain("本集原料约 100 字")
      expect(html, `floor=${charsFloor} ceiling=${charsCeiling}`).not.toContain("低于下限")
      expect(html, `floor=${charsFloor} ceiling=${charsCeiling}`).not.toContain("超出上限")
    }

    // 只缺 floor：不判「低于下限」；ceiling 有效时照判
    const missingFloor = renderRows([preview({ chars: 100, charsCeiling: 4400 })])
    expect(missingFloor).not.toContain("低于下限")
    expect(missingFloor).not.toContain("超出上限")

    // 只缺 ceiling：不判「超出上限」，floor 仍有效
    const missingCeiling = renderRows([preview({ chars: 1000, charsFloor: 2400 })])
    expect(missingCeiling).not.toContain("超出上限")
    expect(missingCeiling).toContain("低于下限")
  })

  it("chars=0 是后端口径下的合法事实：照常渲染，floor 有效时判「低于下限」", () => {
    const neutral = renderRows([preview({ chars: 0 })])
    expect(neutral).toContain("本集原料约 0 字")
    expect(neutral).not.toContain("低于下限")

    const under = renderRows([preview({ chars: 0, charsFloor: 2400 })])
    expect(under).toContain("低于下限")
  })

  it("脏值不渲染原料行：缺失/负数/NaN 都不虚构数字，目标行照常", () => {
    for (const chars of [null, -3645, Number.NaN] as Array<number | null>) {
      const html = renderRows([preview({ chars, targetSeconds: 90 })])
      expect(html, String(chars)).not.toContain("本集原料约")
      expect(html, String(chars)).toContain("目标 90 秒")
    }
  })

  it("目标时长缺失时只展示原料行，不补默认目标", () => {
    const html = renderRows([preview({ chars: 3645, targetSeconds: null })])
    expect(html).toContain("本集原料约 3645 字")
    expect(html).not.toContain("目标")
  })

  it("文案只陈述单集事实：不出现「容量建议」与总量结论", () => {
    const html = renderRows([preview({ chars: 3645, targetSeconds: 90 })])
    expect(html).not.toContain("容量建议")
    expect(html).not.toContain("估算约")
    expect(ROWS_SOURCE).not.toContain("容量建议")
  })

  it("组件源码口径已切换：「本集原料约 N 字」为主口径，「折算约」零残留", () => {
    expect(ROWS_SOURCE).toContain("本集原料约")
    expect(ROWS_SOURCE).not.toContain("折算约")
    expect(ROWS_SOURCE).toContain("低于下限")
    expect(ROWS_SOURCE).toContain("超出上限")
    expect(ROWS_SOURCE).toContain("目标 90 秒 · 5 段")
  })

  it("行数据组装传递 chars/chars_floor/chars_ceiling：episodeOf 直取后端值", () => {
    const episode = episodeOf({ ep: 1, chars: 3645, chars_floor: 2400, chars_ceiling: 4400 }, null)
    expect(episode?.chars).toBe(3645)
    expect(episode?.charsFloor).toBe(2400)
    expect(episode?.charsCeiling).toBe(4400)
  })

  it("episodeOf 对 0 / 非法 floor-ceiling 与脏 chars 按没给处理（前端遇 0 不渲染对照区间）", () => {
    const zero = episodeOf({ ep: 1, chars: 3645, chars_floor: 0, chars_ceiling: 0 }, null)
    expect(zero?.chars).toBe(3645)
    expect(zero?.charsFloor).toBeNull()
    expect(zero?.charsCeiling).toBeNull()

    const dirty = episodeOf({ ep: 1, chars: -5, chars_floor: "abc" }, null)
    expect(dirty?.chars).toBeNull()
    expect(dirty?.charsFloor).toBeNull()
  })
})

// ───────────────── ⑤ 技能标签未被口径改动波及 ─────────────────

describe("⑤ 拆集技能标签保持原样", () => {
  it("拆分集仍是 drama-planner / 拆分集", () => {
    expect(FLOW_SKILLS.planner_split).toEqual({
      id: "planner",
      name: "drama-planner",
      action: "拆分集",
    })
  })
})