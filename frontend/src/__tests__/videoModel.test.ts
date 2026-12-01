import { describe, expect, it } from "vitest"

import type { VideoModelRule } from "@/api/streaming"
import { initialFlowState, reduceFlow, toPositiveInt } from "@/lib/novelFlow"
import type { FlowAction, FlowState } from "@/lib/novelFlow"
import {
  DEFAULT_VIDEO_MODEL,
  SEGMENT_NOTICE_TITLES,
  VIDEO_MODEL_OPTIONS,
  normalizeVideoModel,
  promptTrackOf,
  segmentEditRuleHint,
  segmentNoticesByEp,
  segmentRuleHint,
  splitSegmentNotices,
  stripSegmentNotices,
  sumShotDurations,
  validateSegmentDurations,
} from "@/lib/videoModel"

/**
 * C-FRONTEND-VIDEO-MODEL@2 前端纯函数单测（零网络、零 DOM、零时间依赖）。
 *
 * 覆盖 plan §3.1 T2 acceptance 1~5：
 * 1. 模型归一：非法值一律回默认档；
 * 2. 区间提示只读 rule 字段（改字段文案跟着变，证明没有硬编码数字）；
 * 3. 段长条目按「超过单段上限 / 过短 / 偏碎」分三组，errors 在前、组内保序；
 * 4. 切换模型只清段长类条目，自动补齐与判断位等说明原样保留；
 * 5. reducer 的增删与幂等语义、重出分镜时清掉该章段长条目。
 */

function rule25(overrides: Partial<VideoModelRule> = {}): VideoModelRule {
  return {
    model: "seedance25",
    label: "Seedance 2.5",
    min_seconds: 12,
    max_seconds: 30,
    preferred_min_seconds: 25,
    preferred_max_seconds: 30,
    fragment_min_seconds: 16,
    fragment_max_seconds: 24,
    shot_min: 5,
    shot_max: 10,
    target_seconds: null,
    ...overrides,
  }
}

function rule20(overrides: Partial<VideoModelRule> = {}): VideoModelRule {
  return {
    model: "seedance20",
    label: "Seedance 2.0",
    min_seconds: 4,
    max_seconds: 15,
    preferred_min_seconds: 4,
    preferred_max_seconds: 15,
    fragment_min_seconds: null,
    fragment_max_seconds: null,
    shot_min: 2,
    shot_max: 5,
    target_seconds: 15,
    ...overrides,
  }
}

function run(...actions: FlowAction[]): FlowState {
  return actions.reduce((state, action) => reduceFlow(state, action), initialFlowState)
}

describe("SEGMENT_NOTICE_TITLES", () => {
  it("三组灰栏子标题逐字固定（契约 C-FRONTEND-VIDEO-MODEL@2）", () => {
    expect(SEGMENT_NOTICE_TITLES.mustSplit).toBe("必须拆")
    expect(SEGMENT_NOTICE_TITLES.tooShort).toBe("过短，需补镜或并段")
    expect(SEGMENT_NOTICE_TITLES.tooFragmentary).toBe("偏碎，建议合并")
  })
})

describe("toPositiveInt", () => {
  it("只接受正整数本身，不截断小数、不转换字符串", () => {
    expect(toPositiveInt(1.5)).toBeNull()
    expect(toPositiveInt("2")).toBeNull()
    expect(toPositiveInt(2)).toBe(2)
    expect(toPositiveInt(0)).toBeNull()
    expect(toPositiveInt(-1)).toBeNull()
    expect(toPositiveInt(Number.NaN)).toBeNull()
    expect(toPositiveInt(null)).toBeNull()
  })
})

describe("normalizeVideoModel", () => {
  it("非法值、空值、大小写异常一律归到默认档 2.0", () => {
    for (const value of [undefined, null, "", "   ", "Seedance-2.5", "s25", "2.5", 25, {}]) {
      expect(normalizeVideoModel(value)).toBe(DEFAULT_VIDEO_MODEL)
    }
    expect(DEFAULT_VIDEO_MODEL).toBe("seedance20")
  })

  it("三档合法值原样返回，允许首尾空白与大小写差异", () => {
    expect(normalizeVideoModel("seedance25")).toBe("seedance25")
    expect(normalizeVideoModel("seedance20")).toBe("seedance20")
    expect(normalizeVideoModel("h3")).toBe("h3")
    expect(normalizeVideoModel(" Seedance25 ")).toBe("seedance25")
    expect(normalizeVideoModel("H3")).toBe("h3")
  })

  it("选项顺序固定为 2.5 / 2.0 / H3", () => {
    expect(VIDEO_MODEL_OPTIONS.map((option) => option.value)).toEqual([
      "seedance25",
      "seedance20",
      "h3",
    ])
  })
})

describe("segmentRuleHint", () => {
  it("2.5 档同时给出推荐区间与碎段区，并明确建议合并", () => {
    const hint = segmentRuleHint(rule25())
    expect(hint).toContain("单段 12~30 秒")
    expect(hint).toContain("25~30 秒最稳")
    expect(hint).toContain("16~24 秒偏碎")
    expect(hint).toContain("合并")
  })

  it("数字全部来自 rule 字段：改字段值后文案跟着变", () => {
    const hint = segmentRuleHint(
      rule25({
        min_seconds: 13,
        max_seconds: 31,
        preferred_min_seconds: 26,
        preferred_max_seconds: 31,
        fragment_min_seconds: 17,
        fragment_max_seconds: 23,
      }),
    )
    expect(hint).toContain("单段 13~31 秒")
    expect(hint).toContain("26~31 秒最稳")
    expect(hint).toContain("17~23 秒偏碎")
    expect(hint).not.toContain("12~30")
  })

  it("2.0 与 H3 档显示平台区间、固定目标与尾段规则", () => {
    expect(segmentRuleHint(rule20())).toBe(
      "平台 4~15 秒；生成目标 15 秒，非尾段须精确 15 秒，尾段可 4~15 秒",
    )
    const h3 = segmentRuleHint(rule20({ model: "h3", label: "H3" }))
    expect(h3).toBe("平台 4~15 秒；生成目标 15 秒，非尾段须精确 15 秒，尾段可 4~15 秒")
  })

  it("2.0/H3 的固定目标与平台数字全部来自 rule 字段", () => {
    const hint = segmentRuleHint(
      rule20({ min_seconds: 5, max_seconds: 18, target_seconds: 16 }),
    )
    expect(hint).toBe("平台 5~18 秒；生成目标 16 秒，非尾段须精确 16 秒，尾段可 5~18 秒")
  })

  it("2.0/H3 缺固定目标时返回空串，不编造 15 秒", () => {
    expect(segmentRuleHint(rule20({ target_seconds: null }))).toBe("")
  })

  it("缺字段或未知 model 时返回空串，不编文案", () => {
    expect(segmentRuleHint(rule20({ min_seconds: Number.NaN }))).toBe("")
    expect(segmentRuleHint(rule20({ max_seconds: Number.POSITIVE_INFINITY }))).toBe("")
    // 2.5 缺碎段区字段：无法说清「偏碎」，整句不编
    expect(segmentRuleHint(rule25({ fragment_min_seconds: null }))).toBe("")
    expect(segmentRuleHint(rule25({ preferred_max_seconds: Number.NaN }))).toBe("")
    // 非法 model 不得退回别档的数字
    expect(segmentRuleHint(rule25({ model: "Seedance-2.5" }))).toBe("")
  })
})

describe("分镜卡段合计校验", () => {
  it("即时提示区分非尾段、尾段与 2.5 区间，数字取自规则", () => {
    expect(segmentEditRuleHint(rule20(), false)).toBe("非尾段必须精确 15 秒")
    expect(segmentEditRuleHint(rule20({ target_seconds: 16 }), true)).toBe("尾段 4~15 秒")
    expect(segmentEditRuleHint(rule25(), false)).toBe("2.5 按区间 12~30 秒")
  })

  it("合计保留小数，缺失或非法时长不按 0 参与合计", () => {
    expect(sumShotDurations([4.5, 5.25, 5.25])).toBe(15)
    expect(sumShotDurations([])).toBeNull()
    expect(sumShotDurations([4, Number.NaN])).toBeNull()
  })

  it("2.0/H3 非尾段必须精确目标，尾段允许平台区间", () => {
    expect(validateSegmentDurations(rule20(), [6, 6, 3], false)).toBeNull()
    expect(validateSegmentDurations(rule20({ model: "h3" }), [6, 6, 3], false)).toBeNull()
    expect(validateSegmentDurations(rule20(), [6, 6, 2], false)).toContain("非尾段合计 14 秒，必须精确 15 秒")
    expect(validateSegmentDurations(rule20(), [6, 6, 3], true)).toBeNull()
    expect(validateSegmentDurations(rule20(), [3.5], true)).toContain("尾段合计 3.5 秒不在平台区间 4~15 秒内")
    expect(validateSegmentDurations(rule20(), [6, 6, 6], true)).toContain("尾段合计 18 秒不在平台区间 4~15 秒内")
  })

  it("单镜限制 1.5~6 秒，2.5 按平台区间校验", () => {
    expect(validateSegmentDurations(rule20(), [1.5, 6, 6, 1.5], false)).toBeNull()
    expect(validateSegmentDurations(rule20(), [1, 6, 8], false)).toContain("第 1 镜时长须在 1.5~6 秒之间")
    expect(validateSegmentDurations(rule20(), [6, 6, 6.5], false)).toContain("第 3 镜时长须在 1.5~6 秒之间")
    expect(validateSegmentDurations(rule25(), [6, 6, 6], false)).toBeNull()
    expect(validateSegmentDurations(rule25(), [6, 5], false)).toContain("不在平台区间 12~30 秒内")
    expect(validateSegmentDurations(rule25(), [6, 6, 6, 6, 6], false)).toBeNull()
    expect(validateSegmentDurations(rule25(), [6, 6, 6, 6, 5, 3], false)).toContain("不在平台区间 12~30 秒内")
  })

  it("规则缺失时明确阻断，不拿默认模型数值放行", () => {
    expect(validateSegmentDurations(null, [7.5, 7.5], false)).toContain("规则未加载")
    expect(validateSegmentDurations(rule20({ target_seconds: null }), [15], false)).toContain("固定目标未配置")
    expect(validateSegmentDurations(rule20(), [], false)).toContain("请至少保留一个镜头")
  })
})

describe("splitSegmentNotices", () => {
  it("22 秒偏碎进 tooFragmentary、31 秒超上限进 mustSplit、过短进 tooShort", () => {
    const groups = splitSegmentNotices({
      errors: ["第 1 段 11 秒过短，请补镜或与相邻段合并"],
      warnings: [
        "第 2 段 22 秒偏碎，建议合并到 25~30 秒",
        "第 3 段 31 秒超过单段上限 30 秒，建议在第 4 镜后拆",
      ],
    })
    expect(groups.tooShort).toEqual(["第 1 段 11 秒过短，请补镜或与相邻段合并"])
    expect(groups.tooFragmentary).toEqual(["第 2 段 22 秒偏碎，建议合并到 25~30 秒"])
    expect(groups.mustSplit).toEqual(["第 3 段 31 秒超过单段上限 30 秒，建议在第 4 镜后拆"])
  })

  it("errors 排在 warnings 之前，组内保持原顺序", () => {
    const groups = splitSegmentNotices({
      errors: [
        "第 1 段 3 秒过短，请补镜",
        "第 2 段 32 秒超过单段上限 30 秒，建议拆",
      ],
      warnings: [
        "第 3 段 33 秒超过单段上限 30 秒，建议拆",
        "第 4 段 34 秒超过单段上限 30 秒，建议拆",
      ],
    })
    expect(groups.tooShort).toEqual(["第 1 段 3 秒过短，请补镜"])
    expect(groups.mustSplit).toEqual([
      "第 2 段 32 秒超过单段上限 30 秒，建议拆",
      "第 3 段 33 秒超过单段上限 30 秒，建议拆",
      "第 4 段 34 秒超过单段上限 30 秒，建议拆",
    ])
  })

  it("无法归类的段长条目兜底进 mustSplit，空输入三组都空", () => {
    const groups = splitSegmentNotices({
      errors: [],
      warnings: ["第 5 段有一句没识别出类别"],
    })
    expect(groups.mustSplit).toEqual(["第 5 段有一句没识别出类别"])
    expect(splitSegmentNotices({ errors: [], warnings: [] })).toEqual({
      mustSplit: [],
      tooShort: [],
      tooFragmentary: [],
    })
  })
})

describe("stripSegmentNotices", () => {
  it("只删三种段长类条目，其余说明原样保留并保序", () => {
    const warnings = [
      "已自动补齐第 3 镜的时长",
      "第 2 段 22 秒偏碎，建议合并到 25~30 秒",
      "判断位：第 2 段可在此处拆",
      "第 1 段 11 秒过短，请补镜或与相邻段合并",
      "第 3 段 31 秒超过单段上限 30 秒，建议在第 4 镜后拆",
      "台词占比偏高，建议减少台词",
    ]
    expect(stripSegmentNotices(warnings)).toEqual([
      "已自动补齐第 3 镜的时长",
      "判断位：第 2 段可在此处拆",
      "台词占比偏高，建议减少台词",
    ])
  })

  it("不满足「第 开头 + 含段 + 含锚词」的条目不删", () => {
    expect(
      stripSegmentNotices([
        "这段过短了（不是以第开头）",
        "第 1 段 12 秒合规",
        "第 12 章过短（用来验证）",
      ]),
    ).toEqual([
      "这段过短了（不是以第开头）",
      "第 1 段 12 秒合规",
      "第 12 章过短（用来验证）",
    ])
  })
})

describe("segmentNoticesByEp", () => {
  it("键转成正整数并过滤非法键，空数组条目原样保留给 reducer 决定", () => {
    const byEp = segmentNoticesByEp({
      "1": { warnings: ["a"], errors: [] },
      "2": { warnings: [], errors: ["b"] },
      "0": { warnings: ["忽略"], errors: [] },
      "-3": { warnings: ["忽略"], errors: [] },
      "x": { warnings: ["忽略"], errors: [] },
      "1.5": { warnings: ["忽略"], errors: [] },
    })
    expect(Object.keys(byEp)).toEqual(["1", "2"])
    expect(byEp[1]).toEqual({ warnings: ["a"], errors: [] })
    expect(byEp[2]).toEqual({ warnings: [], errors: ["b"] })
  })

  it("null / undefined 返回空对象", () => {
    expect(segmentNoticesByEp(null)).toEqual({})
    expect(segmentNoticesByEp(undefined)).toEqual({})
  })
})

describe("reduceFlow · segment_notices", () => {
  it("初始状态的 segmentNotices 是空对象", () => {
    expect(initialFlowState.segmentNotices).toEqual({})
  })

  it("写入成功 / 只有 errors 也写入", () => {
    const state = run(
      {
        type: "segment_notices",
        chapter: 3,
        notices: { warnings: ["第 1 段 22 秒偏碎，建议合并"], errors: [] },
      },
      { type: "segment_notices", chapter: 4, notices: { warnings: [], errors: ["第 1 段 3 秒过短"] } },
    )
    expect(state.segmentNotices[3]).toEqual({
      warnings: ["第 1 段 22 秒偏碎，建议合并"],
      errors: [],
    })
    expect(state.segmentNotices[4]).toEqual({ warnings: [], errors: ["第 1 段 3 秒过短"] })
  })

  it("非正整数 chapter 原样返回", () => {
    const state = run({
      type: "segment_notices",
      chapter: 1,
      notices: { warnings: ["w"], errors: [] },
    })
    expect(reduceFlow(state, { type: "segment_notices", chapter: 0, notices: { warnings: [], errors: [] } })).toBe(state)
    expect(reduceFlow(state, { type: "segment_notices", chapter: -2, notices: { warnings: [], errors: [] } })).toBe(state)
    // 小数不做截断：1.5 不得被当成第 1 章
    expect(reduceFlow(state, { type: "segment_notices", chapter: 1.5, notices: { warnings: [], errors: [] } })).toBe(state)
    expect(
      reduceFlow(state, { type: "segment_notices", chapter: Number.NaN, notices: { warnings: [], errors: [] } }),
    ).toBe(state)
  })

  it("两个数组都空 → 删除该章键", () => {
    const withNotices = run({
      type: "segment_notices",
      chapter: 2,
      notices: { warnings: ["w"], errors: ["e"] },
    })
    const cleared = reduceFlow(withNotices, {
      type: "segment_notices",
      chapter: 2,
      notices: { warnings: [], errors: [] },
    })
    expect(Object.prototype.hasOwnProperty.call(cleared.segmentNotices, 2)).toBe(false)
    // 本来就没有键时保持原引用
    expect(
      reduceFlow(cleared, { type: "segment_notices", chapter: 2, notices: { warnings: [], errors: [] } }),
    ).toBe(cleared)
  })

  it("内容相同返回原对象（含顺序敏感）", () => {
    const state = run({
      type: "segment_notices",
      chapter: 1,
      notices: { warnings: ["a", "b"], errors: ["c"] },
    })
    expect(
      reduceFlow(state, { type: "segment_notices", chapter: 1, notices: { warnings: ["a", "b"], errors: ["c"] } }),
    ).toBe(state)
    // 顺序不同视作不同内容，必须造新对象
    expect(
      reduceFlow(state, { type: "segment_notices", chapter: 1, notices: { warnings: ["b", "a"], errors: ["c"] } }),
    ).not.toBe(state)
  })
})

describe("reduceFlow · segment_notices_all", () => {
  it("整份替换，只保留非空项并过滤非法章号", () => {
    const state = run({ type: "segment_notices_all", byEp: { 1: { warnings: ["w"], errors: [] } } })
    const next = reduceFlow(state, {
      type: "segment_notices_all",
      byEp: {
        2: { warnings: ["x"], errors: [] },
        3: { warnings: [], errors: [] },
        0: { warnings: ["忽略"], errors: [] },
      },
    })
    expect(Object.keys(next.segmentNotices)).toEqual(["2"])
  })

  it("空对象清空全部键", () => {
    const state = run({ type: "segment_notices_all", byEp: { 1: { warnings: ["w"], errors: [] } } })
    const cleared = reduceFlow(state, { type: "segment_notices_all", byEp: {} })
    expect(cleared.segmentNotices).toEqual({})
  })

  it("内容相同返回原对象", () => {
    const state = run({
      type: "segment_notices_all",
      byEp: {
        1: { warnings: ["a"], errors: [] },
        2: { warnings: [], errors: ["b"] },
      },
    })
    expect(
      reduceFlow(state, {
        type: "segment_notices_all",
        byEp: {
          1: { warnings: ["a"], errors: [] },
          2: { warnings: [], errors: ["b"] },
        },
      }),
    ).toBe(state)
  })
})

describe("reduceFlow · 重出与灰栏替换", () => {
  it("storyboard_started 清掉该章的段长条目", () => {
    const state = run(
      { type: "segment_notices", chapter: 2, notices: { warnings: ["第 1 段 22 秒偏碎"], errors: [] } },
      { type: "segment_notices", chapter: 3, notices: { warnings: ["第 1 段 22 秒偏碎"], errors: [] } },
      { type: "storyboard_started", chapter: 2 },
    )
    expect(Object.prototype.hasOwnProperty.call(state.segmentNotices, 2)).toBe(false)
    expect(state.segmentNotices[3]).toBeDefined()
  })

  it("storyboard_warnings 只替换灰栏条目，不改出分镜状态与提示词三态", () => {
    const done = run(
      {
        type: "storyboard_done",
        chapter: 1,
        warnings: ["已自动补齐第 3 镜", "第 1 段 22 秒偏碎，建议合并"],
        promptsStatus: "ok",
      },
      { type: "storyboard_warnings", chapter: 1, warnings: ["已自动补齐第 3 镜"] },
    )
    expect(done.storyboardStatus[1]).toBe("done")
    expect(done.promptStatus[1]).toBe("ok")
    expect(done.storyboardWarnings[1]).toEqual(["已自动补齐第 3 镜"])
  })

  it("storyboard_warnings 空数组删键、相同内容返回原对象", () => {
    const done = run({
      type: "storyboard_done",
      chapter: 1,
      warnings: ["已自动补齐第 3 镜"],
    })
    expect(reduceFlow(done, { type: "storyboard_warnings", chapter: 1, warnings: ["已自动补齐第 3 镜"] })).toBe(
      done,
    )
    const cleared = reduceFlow(done, { type: "storyboard_warnings", chapter: 1, warnings: [] })
    expect(Object.prototype.hasOwnProperty.call(cleared.storyboardWarnings, 1)).toBe(false)
  })
})
describe("promptTrackOf · 出片模型 → 提示词轨（C-FRONTEND-VIDEO-MODEL@3）", () => {
  it("三档模型映射：seedance25/seedance20 走中文协议轨，h3 走英文协议轨", () => {
    expect(promptTrackOf("seedance25")).toBe("seedance")
    expect(promptTrackOf("seedance20")).toBe("seedance")
    expect(promptTrackOf("h3")).toBe("h3")
  })

  it("返回值与后端 update-segment-prompt 的 track 枚举一致（仅 h3 / seedance 两轨）", () => {
    for (const model of VIDEO_MODEL_OPTIONS.map((option) => option.value)) {
      expect(["h3", "seedance"]).toContain(promptTrackOf(model))
    }
  })
})