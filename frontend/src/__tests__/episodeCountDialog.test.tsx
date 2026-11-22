import { existsSync, readFileSync } from "node:fs"
import path from "node:path"

import { describe, expect, it } from "vitest"

import * as novelFlow from "@/lib/novelFlow"
import type { FlowPlanSummary } from "@/lib/novelFlow"
import { episodeCountCheckOf, scriptInitPayloadOf } from "@/lib/novelFlow"

/**
 * 「集数不符确认框」（initialize 侧）保持下线；规划侧按 laoli 分集选择门复活。
 *
 * 2026-11-10 晚重构：拆分集确认壳新增「智能推荐 / 自定义集数」选择门——
 * 自定义集数超出容量区间时后端 409 + capacity_conflict_audit，前端展示审计、
 * 二次确认才带 confirm_capacity_override 重发。旧 EpisodeCountDialog 与
 * confirm_episode_count_mismatch 仍是下线状态（本文件继续保护它们不回潮）。
 */

const PAGE_SOURCE = readFileSync(
  path.resolve(import.meta.dirname, "../components/onboarding/NovelFlowPage.tsx"),
  "utf8",
)

const DIALOG_PATH = path.resolve(
  import.meta.dirname,
  "../components/onboarding/novel/EpisodeCountDialog.tsx",
)

/** 旧计划里可能落盘的核对对象：只作历史信息，前端只读、不做判定。 */
const legacyRaw = {
  requested: 2,
  actual: 3,
  match: false,
  requires_confirmation: true,
  out_of_range: [3],
  episodes: [
    {
      ep: 1,
      chars: 900,
      chars_lower: 600,
      chars_upper: 1200,
      status: "ok",
      spans: [{ chapter: 1, start_line: 1, end_line: 3 }],
    },
    {
      ep: 2,
      chars: 1500,
      chars_lower: 600,
      chars_upper: 1200,
      status: "over",
      spans: [{ chapter: 2, start_line: 1, end_line: 2 }],
    },
    {
      ep: 3,
      chars: 300,
      chars_lower: 600,
      chars_upper: 1200,
      status: "under",
      spans: [{ chapter: 3, start_line: 1, end_line: 2 }],
    },
  ],
}

describe("集数不符确认框已下线", () => {
  it("组件文件已删除：不再有 EpisodeCountDialog / EpisodeCountBody", () => {
    expect(existsSync(DIALOG_PATH)).toBe(false)
  })

  it("确认框专属纯函数不再导出", () => {
    for (const name of [
      "episodeCountNeedsConfirmOf",
      "episodeCountGateOf",
      "episodeCountCheckFromFailureOf",
      "episodeCountSummaryTextOf",
      "episodeCountDialogTitleOf",
      "episodeCountActionLabelsOf",
      "episodeSplitFactTextOf",
      "EPISODE_COUNT_DIALOG_TITLE",
    ]) {
      expect(name in novelFlow, name).toBe(false)
    }
  })

  it("开工闸门相关类型与结构不再存在（FlowEpisodeCountPending / EpisodeCountGate）", () => {
    // 类型在运行时不可见：用「没有任何导出函数消费它们」的等价形状做保护
    expect("episodeCountGateOf" in novelFlow).toBe(false)
    expect("episodeCountNeedsConfirmOf" in novelFlow).toBe(false)
  })

  it("页面不再引用确认框组件，也不再渲染它", () => {
    expect(PAGE_SOURCE).not.toContain("EpisodeCountDialog")
    expect(PAGE_SOURCE).not.toContain("episodeCountPrompt")
  })

  it("规划侧选择门已复活：页面接 capacityConflictOf + confirm_capacity_override", () => {
    // 新闸门只在「拆分集」入口：默认 smart 不带集数字段；自定义先审计后确认
    expect(PAGE_SOURCE).toContain("capacityConflictOf")
    expect(PAGE_SOURCE).toContain("confirm_capacity_override")
    expect(PAGE_SOURCE).toContain("splitCountOptionsOf")
    expect(PAGE_SOURCE).toContain("countSelector")
    // 旧的「集数不符」确认文案不许借尸还魂
    expect(PAGE_SOURCE).not.toContain("回去改集数")
    expect(PAGE_SOURCE).not.toContain("分集结果和指定集数不一样")
  })

  it("旧计划的核对对象仍按宽松读取（历史信息，不判失败）", () => {
    const check = episodeCountCheckOf(legacyRaw)
    expect(check).not.toBeNull()
    expect(check).toMatchObject({ requested: 2, actual: 3, requiresConfirmation: true })
    expect(check!.rows).toHaveLength(3)
  })

  it("旧计划即便 requires_confirmation=true，也不再产生任何确认判定", () => {
    const check = episodeCountCheckOf(legacyRaw)!
    // 只剩只读镜像：没有任何导出的闸门函数可以据此要求用户确认
    expect(check.requiresConfirmation).toBe(true)
    expect("episodeCountNeedsConfirmOf" in novelFlow).toBe(false)
  })

  it("请求体不再携带 confirm_episode_count_mismatch", () => {
    const plan: FlowPlanSummary = {
      planId: "plan-1",
      revision: 1,
      episodeCount: 2,
      episodes: [
        {
          ep: 1,
          title: "第一集",
          seconds: null,
          targetSeconds: null,
          segments: null,
          chapters: [],
        },
      ],
    }
    const payload = scriptInitPayloadOf({
      dramaName: "门后",
      dramaPath: "/dramas/x",
      styleBase: "BASE",
      styleGroup: "P01",
      seam: "硬切",
      episode: plan.episodes[0],
      plan,
    })
    expect(payload).not.toHaveProperty("confirm_episode_count_mismatch")
  })

  it("后端 409 兜底解析不再存在：任何失败都按真失败处理", () => {
    expect("episodeCountCheckFromFailureOf" in novelFlow).toBe(false)
    // 页面不再有任何集数确认分支与确认等待函数
    expect(PAGE_SOURCE).not.toContain("episodeCountCheckFromFailureOf")
    expect(PAGE_SOURCE).not.toContain("requestEpisodeCountConfirm")
    // 失败分支仍会说清「这一集失败」并带上真实原因
    expect(PAGE_SOURCE).toContain('dispatch({ type: "episode_failed", ep: episode.ep })')
    expect(PAGE_SOURCE).toContain("describeRunFailure(error)")
  })

  it("旧的确认框文案常量不再出现在源码里", () => {
    expect(PAGE_SOURCE).not.toContain("分集结果和指定集数不一样")
    expect(PAGE_SOURCE).not.toContain("按实际集数继续")
  })

  it("确认壳带分集选择门：ToggleGroup 两档 + 自定义集数输入 + 冲突审计 Alert", () => {
    const dialogSource = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/SplitModeDialog.tsx"),
      "utf8",
    )
    expect(dialogSource).toContain("ToggleGroup")
    expect(dialogSource).toContain("智能推荐")
    expect(dialogSource).toContain("自定义集数")
    expect(dialogSource).toContain("conflict")
    expect(dialogSource).toContain("Alert")
    // 不传 countSelector 时仍是纯确认壳（「重新做」以外的调用方不受影响）
    expect(dialogSource).toContain("countSelector?")
  })

  it("非法集数输入禁用确认：正整数校验在弹窗内就地完成", () => {
    const dialogSource = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/SplitModeDialog.tsx"),
      "utf8",
    )
    expect(dialogSource).toContain("customCountInvalid")
    expect(dialogSource).toContain("disabled={confirmDisabled || customCountInvalid}")
  })
})