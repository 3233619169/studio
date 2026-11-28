import { existsSync, readFileSync } from "node:fs"
import path from "node:path"

import { describe, expect, it } from "vitest"

import * as novelFlow from "@/lib/novelFlow"

/**
 * 「章节规划确认弹窗」（PlanModeDialog，原 SplitModeDialog）与旧数量校验弹窗退场的回归探针。
 *
 * C-FE-UI@1：确认弹窗 title「按章生成剧本？」、description「按章直出剧本，每章一份。
 * 生成完停在结果页，写剧本要单独点。」；按章直出后不存在「智能推荐 / 自定义数量」
 * 选择门（请求载荷恒空，章号由原著章节决定），旧 EpisodeCountDialog 与
 * confirm_episode_count_mismatch 保持下线状态（本文件继续保护它们不回潮）。
 */

const PAGE_SOURCE = readFileSync(
  path.resolve(import.meta.dirname, "../components/onboarding/NovelFlowPage.tsx"),
  "utf8",
).replace(/\r\n/g, "\n")

const DIALOG_PATH = path.resolve(
  import.meta.dirname,
  "../components/onboarding/novel/EpisodeCountDialog.tsx",
)

const PLAN_DIALOG_PATH = path.resolve(
  import.meta.dirname,
  "../components/onboarding/novel/PlanModeDialog.tsx",
)

describe("集数校验弹窗保持下线", () => {
  it("组件文件已删除：不再有 EpisodeCountDialog / EpisodeCountBody", () => {
    expect(existsSync(DIALOG_PATH)).toBe(false)
  })

  it("确认框专属纯函数不再导出", () => {
    for (const name of [
      "episodeCountCheckOf",
      "chapterCountCheckOf",
      "episodeCountNeedsConfirmOf",
      "episodeCountGateOf",
      "episodeCountCheckFromFailureOf",
      "episodeCountSummaryTextOf",
      "episodeCountDialogTitleOf",
      "episodeCountActionLabelsOf",
      "episodeSplitFactTextOf",
      "EPISODE_COUNT_DIALOG_TITLE",
      "splitPlanPayload",
    ]) {
      expect(name in novelFlow, name).toBe(false)
    }
  })

  it("页面不再引用确认框组件，也不再渲染它", () => {
    expect(PAGE_SOURCE).not.toContain("EpisodeCountDialog")
    expect(PAGE_SOURCE).not.toContain("episodeCountPrompt")
  })

  it("旧的确认框文案常量不再出现在源码里", () => {
    expect(PAGE_SOURCE).not.toContain("分集结果和指定集数不一样")
    expect(PAGE_SOURCE).not.toContain("按实际集数继续")
  })

  it("后端 409 兜底解析不再存在：任何失败都按真失败处理", () => {
    expect("episodeCountCheckFromFailureOf" in novelFlow).toBe(false)
    // 页面不再有任何旧数量确认分支与确认等待函数
    expect(PAGE_SOURCE).not.toContain("episodeCountCheckFromFailureOf")
    expect(PAGE_SOURCE).not.toContain("requestEpisodeCountConfirm")
    // 失败分支仍会说清真实原因，不再有旧数量确认分支
    expect(PAGE_SOURCE).toContain("message: describeRunFailure(error)")
  })
})

describe("章节规划确认弹窗（PlanModeDialog）", () => {
  it("弹窗文件存在，确认文案由页面入口逐字对齐 C-FE-UI@1", () => {
    expect(existsSync(PLAN_DIALOG_PATH)).toBe(true)
    const dialogSource = readFileSync(PLAN_DIALOG_PATH, "utf8")
    // 弹窗是通用确认壳：文案是调用方传入的 props，分别锁壳与页面。
    expect(dialogSource).toContain("title: string")
    expect(dialogSource).toContain("description: string")
    expect(PAGE_SOURCE).toContain("按章生成剧本？")
    expect(PAGE_SOURCE).toContain("按章直出剧本，每章一份。生成完停在结果页，写剧本要单独点。")
  })

  it("页面入口锚点：startPlan / openPlanGate（C-FE-UI@1 冻结锚点）", () => {
    expect(PAGE_SOURCE).toContain("const startPlan = () => {")
    expect(PAGE_SOURCE).toContain("onPlan={startPlan}")
    expect(PAGE_SOURCE).toContain("openPlanGate()")
    // 旧拆分入口零残留
    expect(PAGE_SOURCE).not.toContain("startSplit")
    expect(PAGE_SOURCE).not.toContain("openSplitGate")
    expect(PAGE_SOURCE).not.toContain("splitBusyNoticeOf")
  })

  it("集数选择门已随按章直出退场：弹窗与页面不再有自定义章数输入", () => {
    const dialogSource = existsSync(PLAN_DIALOG_PATH)
      ? readFileSync(PLAN_DIALOG_PATH, "utf8")
      : ""
    for (const source of [PAGE_SOURCE, dialogSource]) {
      expect(source).not.toContain("splitCountOptionsOf")
      expect(source).not.toContain("countSelector")
      expect(source).not.toContain("自定义集数")
      expect(source).not.toContain("confirm_capacity_override")
    }
    // 「智能推荐」作为旧数量概念一并退场
    expect(dialogSource).not.toContain("智能推荐")
  })

  it("请求体不携带任何旧数量确认字段（splitPlanPayload 已删除，载荷恒空）", () => {
    expect("splitPlanPayload" in novelFlow).toBe(false)
    expect(PAGE_SOURCE).not.toContain("confirm_episode_count_mismatch")
    expect(PAGE_SOURCE).not.toContain("confirmCapacityOverride")
  })
})