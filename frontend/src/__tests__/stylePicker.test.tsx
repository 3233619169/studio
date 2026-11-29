import { readFileSync } from "node:fs"
import path from "node:path"

import * as React from "react"
import { renderToString } from "react-dom/server"
import { describe, expect, test } from "vitest"

import { StyleCardGrid } from "@/components/onboarding/novel/StyleCardGrid"
import {
  STYLE_PICKER_EMPTY_LABEL,
  stylePickerLabel,
} from "@/lib/stylePicker"
import type { StyleCard } from "@/types"

/**
 * 画风选择器收敛到章节详情资产库面板（章节视图页头画风行）的回归探针
 * （node 环境，无 jsdom）。
 *
 * 三层验证，逐层对应冻结契约：
 * 1) 纯函数：`C-STYLE-PICKER@1` 的标签逐级回退行为表；
 * 2) 真实渲染（`renderToString`）：`StyleCardGrid` 与 `variant="list"` 仍可用
 *    （R5.1：组件本体不得被删）；
 * 3) 源码结构：画风入口挂在 ChapterTablePanel 的资产库面板（`C-CARD-HEADER-STYLE-BUTTON@1`
 *    经资产弹窗页头再演进为章节视图画风行）、章节规划不设画风门禁（`C-SPLIT-GATE@1`）、
 *    `C-STOP-ENTRY@1` / `C-STYLE-BLOCK-REMOVAL@1` / `C-STYLE-DIALOG-LOCK-TEXT@1`。
 *
 * 能力边界：node 无法挂载 Radix Dialog / 触发事件，故「点按钮 → 弹窗打开 → 选卡回显」
 * 归人工验收；本文件只冻结可静态判定的结构面。
 */

const PAGE_SOURCE = readFileSync(
  path.resolve(import.meta.dirname, "../components/onboarding/NovelFlowPage.tsx"),
  "utf8",
).replace(/\r\n/g, "\n")

/** 章节视图面板：画风入口与沉浸页停止入口的宿主（C-CARD-HEADER-STYLE-BUTTON@1 / C-STOP-ENTRY@1） */
const PANEL_SOURCE = readFileSync(
  path.resolve(
    import.meta.dirname,
    "../components/onboarding/novel/ChapterTablePanel.tsx",
  ),
  "utf8",
).replace(/\r\n/g, "\n")

const DIALOG_SOURCE = readFileSync(
  path.resolve(
    import.meta.dirname,
    "../components/onboarding/novel/StyleCardDialog.tsx",
  ),
  "utf8",
)

const noop = () => {}

/** `StyleCard` 最小可用夹具：其余字段只要求存在，不参与本文件断言 */
function styleCardOf(code: string, name: string): StyleCard {
  return {
    code,
    name,
    base: code,
    prototype: "",
    combat: "",
    vfx: "",
    slots: {},
    h3_opening: "",
    asset_core_zh: "",
    asset_sentence: "",
    asset_template: "",
  }
}

const STYLE_CARDS: readonly StyleCard[] = [
  styleCardOf("K03", "3D 国漫半写实"),
  styleCardOf("K07", "水墨国风"),
]

describe("stylePickerLabel：标题行按钮的标签逐级回退（C-STYLE-PICKER@1）", () => {
  test("未选画风（空串 / 纯空白）一律显示固定文案「选画风」", () => {
    expect(STYLE_PICKER_EMPTY_LABEL).toBe("选画风")

    expect(stylePickerLabel("", "3D 国漫半写实", "K03 参数组 P01")).toBe(
      STYLE_PICKER_EMPTY_LABEL,
    )
    expect(stylePickerLabel("   ", "3D 国漫半写实", "K03 参数组 P01")).toBe(
      STYLE_PICKER_EMPTY_LABEL,
    )
    // 未选态不得因为卡名 / 锁定标签存在而显示它们（R1.2）
    expect(stylePickerLabel("", null, "")).toBe("选画风")
  })

  test("已选画风且卡名可用时显示卡名（R1.3 第一优先级）", () => {
    expect(
      stylePickerLabel("K03", "3D 国漫半写实", "K03 3D 国漫半写实（参数组 P01）"),
    ).toBe("3D 国漫半写实")
  })

  test("卡名缺失（null）时回退锁定标签（R1.3 第二优先级）", () => {
    expect(
      stylePickerLabel("K03", null, "K03 3D 国漫半写实（参数组 P01）"),
    ).toBe("K03 3D 国漫半写实（参数组 P01）")
  })

  test("卡名与锁定标签都只有空白时回退卡号，不得显示空白（R1.3 第三优先级）", () => {
    expect(stylePickerLabel("K03", "  ", "  ")).toBe("K03")
  })

  test("首尾空格按 trim 口径判断：卡名非空即优先，锁定标签被忽略", () => {
    expect(stylePickerLabel(" K03 ", "3D 国漫半写实", "ignored")).toBe(
      "3D 国漫半写实",
    )
  })
})

describe("章节规划不设画风门禁（写剧本不拦画风的同口径）", () => {
  test("splitButtonDisabled 已随门禁移除：模块不再导出禁用口径", async () => {
    const stylePicker = await import("@/lib/stylePicker")
    expect("splitButtonDisabled" in stylePicker).toBe(false)
  })

  test("页面不再按画风禁用章节规划：门禁锚点零残留", () => {
    expect(PAGE_SOURCE).not.toContain("splitButtonDisabled")
    expect(PAGE_SOURCE).not.toContain("disabled={splitDisabled}")
    // 写剧本的「先选一张画风卡」硬拦也一并移除
    expect(PAGE_SOURCE).not.toContain("先选一张画风卡")
    expect(PAGE_SOURCE).not.toContain("选一张画风卡")
  })
})

describe("StyleCardGrid 与 list 形态仍可用（R5.1）", () => {
  test("list 形态渲染出「画风卡」分组与夹具卡名 / 卡号 / 选中态", () => {
    const html = renderToString(
      <StyleCardGrid
        cards={STYLE_CARDS}
        activeCode="K03"
        onSelect={noop}
        variant="list"
      />,
    )

    // 分组锚点（弹窗内的列表容器）：ToggleGroup type=single 输出 radiogroup
    expect(html).toContain('role="radiogroup"')
    expect(html).toContain('aria-label="画风卡"')
    // 两张夹具都渲染，卡名与卡号可见（组件与 props 未被改动）
    expect(html).toContain("3D 国漫半写实")
    expect(html).toContain("水墨国风")
    expect(html).toContain("K03")
    expect(html).toContain("K07")
    // list 分支独有的容器类名：证明 variant="list" 未被删除
    expect(html).toContain("flex min-w-0 flex-col gap-2")
    // 选中态来自 activeCode（K03 选中、K07 未选中）；ToggleGroup single 用 aria-checked
    expect(html).toContain('aria-checked="true"')
    expect(html).toContain('aria-checked="false"')
  })
})

describe("页面源码结构：画风入口挂在章节视图的资产库面板（C-CARD-HEADER-STYLE-BUTTON@1 演进）", () => {
  /** ChapterTablePanel 的 props 块：起点是标签，终点是任务卡三元链的下一分支 */
  const panelStart = PAGE_SOURCE.indexOf("<ChapterTablePanel")
  // 面板块终点：ChapterTablePanel 的收尾 prop
  // （旧的「章节列表 SectionCard」三元分支已下线，不能再做锚点）
  const panelEndAnchor = "onStopBackgroundStoryboard={stopBackgroundStoryboard}"
  const panelEnd = PAGE_SOURCE.indexOf(panelEndAnchor, panelStart) + panelEndAnchor.length
  const panelBlock =
    panelStart >= 0 && panelEnd > panelStart
      ? PAGE_SOURCE.slice(panelStart, panelEnd)
      : ""

  test("标签派生仍唯一，按钮文案经 styleLabel 传给章节视图的资产库面板", () => {
    // 标签派生是「按钮文案」与卡名回退的唯一来源，重复实现会出现两套口径
    expect(
      PAGE_SOURCE.split(
        "stylePickerLabel(activeCode, selectedCard?.name ?? null, lockedCardLabel)",
      ),
    ).toHaveLength(2)

    // 画风入口挂在章节视图：ChapterTablePanel 的页头画风卡行（选画风从章节详情进）。
    // 旧的「提取资产 / 资产管理」弹窗已整体移除，页面不再渲染它们；
    // 文件尾部的迁移注释残留旧 props 字样，不构成第二套入口。
    expect(panelStart).toBeGreaterThan(-1)
    expect(panelEnd).toBeGreaterThan(panelStart)
    expect(panelBlock).toContain("styleLabel={stylePickerButtonLabel}")
    expect(panelBlock).toContain("onOpenStylePicker={() => setStyleDialogOpen(true)}")
    expect(PAGE_SOURCE).not.toContain("<AssetExtractDialog")
    expect(PAGE_SOURCE).not.toContain("<AssetManageDialog")
    // 复用既有 styleDialogOpen 驱动唯一画风弹窗，不新建第二套选择器
    expect(PAGE_SOURCE).toContain("<StyleCardDialog")
    expect(PAGE_SOURCE).toContain("open={styleDialogOpen}")
  })

  test("重复剧本管理头栏已移除，画风入口不再占用全书操作条", () => {
    expect(PAGE_SOURCE).not.toContain("选择画风卡")
    expect(PAGE_SOURCE).not.toContain("FlowWorkspaceFrame")
    expect(PAGE_SOURCE).not.toContain('title="剧本管理"')
  })

})

describe("页面源码结构：章节规划门槛与重入保护（C-SPLIT-GATE@1）", () => {
  test("章节规划不设画风禁用口径（门禁已整体移除）", () => {
    expect(PAGE_SOURCE).not.toContain("splitButtonDisabled")
    expect(PAGE_SOURCE).not.toContain("disabled={splitDisabled}")
  })

  test("点击走 startPlan 守卫（运行中不另起一轮整链），且只有一处绑定", () => {
    expect(PAGE_SOURCE).toContain("const startPlan = () => {")
    expect(PAGE_SOURCE.split("onPlan={startPlan}")).toHaveLength(2)
  })

  test("startPlan 仍只开一次 start 门，被拦时走提示（不静默 return）", () => {
    // 复用说明：上面用例已锁 `const startPlan = () => {` 与 `onClick={startPlan}`
    // 的唯一性；scriptTaskCard.test.tsx 的 C-SPLIT-GATE@2 用例已锁「无裸 return」。
    // 这里只补本契约文件缺的一面：start 门的唯一性 + 拦截分支的先后顺序。
    // 入口收敛后 openPlanGate 不再带参数：全文件只有 startPlan 这一处调用。
    expect(PAGE_SOURCE.split("openPlanGate()")).toHaveLength(2)

    const startPlanIndex = PAGE_SOURCE.indexOf("const startPlan = () => {")
    const startPlanEnd = PAGE_SOURCE.indexOf("\n  }\n", startPlanIndex)
    expect(startPlanIndex).toBeGreaterThan(-1)
    expect(startPlanEnd).toBeGreaterThan(startPlanIndex)
    const startPlanBody = PAGE_SOURCE.slice(startPlanIndex, startPlanEnd)

    // 被整链拦住 → 先给可见提示，再 return；提示排在开章节规划门之前
    expect(startPlanBody).toContain("setNotice(planBusyNoticeOf(flow.step))")
    const noticeAt = startPlanBody.indexOf(
      "setNotice(planBusyNoticeOf(flow.step))",
    )
    const gateAt = startPlanBody.indexOf("openPlanGate()")
    expect(noticeAt).toBeGreaterThan(-1)
    expect(gateAt).toBeGreaterThan(noticeAt)

    // 「章节规划方式入口只走 start 门」的加固（不是简单把计数从 2 改成 1）：
    // 唯一的 start 门调用确实落在 startPlan 体内；「重新做」走自己的弹窗，
    // 不得绕过 startPlan 复用 start 门（旧 openPlanGate("replan") 必须为零）。
    expect(startPlanBody).toContain("openPlanGate()")
    const openReplanIndex = PAGE_SOURCE.indexOf(
      "const openReplan = React.useCallback(",
    )
    expect(openReplanIndex).toBeGreaterThan(-1)
    const openReplanEnd = PAGE_SOURCE.indexOf("\n  }, [", openReplanIndex)
    expect(openReplanEnd).toBeGreaterThan(openReplanIndex)
    const openReplanBlock = PAGE_SOURCE.slice(openReplanIndex, openReplanEnd)
    expect(openReplanBlock).toContain("setReplanOpen(true)")
    expect(openReplanBlock).not.toContain("openPlanGate")
    expect((PAGE_SOURCE.match(/openPlanGate\("replan"\)/g) ?? []).length).toBe(0)
  })
})

describe("页面源码结构：运行期停止入口（C-STOP-ENTRY@1 / R3）", () => {
  test("停止入口收敛到章节沉浸页：onStop={() => void stopSingleChapter()} 唯一挂在 ChapterTablePanel 上", () => {
    // 消息流停止按钮已随 T1 章节视图改造删除；章节沉浸页三个阶段（剧本 / 资产 / 分镜）
    // 的停止按钮都经 ChapterTablePanel 的 handleStop 回调 onStop → 页面的 stopSingleChapter。
    expect(PAGE_SOURCE.split("onStop={() => void stopSingleChapter()}")).toHaveLength(2)
    const panelStart = PAGE_SOURCE.indexOf("<ChapterTablePanel")
    const stopAt = PAGE_SOURCE.indexOf("onStop={() => void stopSingleChapter()}")
    expect(stopAt).toBeGreaterThan(panelStart)
    // 硬停止本体仍在页面：掐断在途请求、收回运行开关
    expect(PAGE_SOURCE).toContain("const stopSingleChapter = React.useCallback(")
    // 面板内是「点停止 → 清画布意图 → 回调页面停止」的链路
    expect(PANEL_SOURCE).toContain("onStop?.()")
  })

  test("取消态与统一停止入口：章节视图保留禁用判定与停止文案", () => {
    const panelStart = PAGE_SOURCE.indexOf("<ChapterTablePanel")
    const panelEnd = PAGE_SOURCE.indexOf(
      ") : displayedChapters.length > 0 ? (",
      panelStart,
    )
    const panelBlock = PAGE_SOURCE.slice(panelStart, panelEnd)
    expect(panelBlock).toMatch(/isCancelling=\{llm\.status ===/)
    expect(panelBlock).toContain("onStop={() => void stopSingleChapter()}")
    expect(PANEL_SOURCE).toContain('isCancelling ? "正在停止…" : "停止生成"')
    expect(PANEL_SOURCE).toMatch(/disabled=\{isCancelling/)
  })
})

describe("页面源码结构：旧画风区块已删除（C-STYLE-BLOCK-REMOVAL@1 / R1.6）", () => {
  test("七项旧内容在页面源码中零残留", () => {
    const removedAnchors = [
      // 可见性开关与提示行（删块后无消费点）
      "styleSectionVisible",
      "styleProblem",
      // 旧区块说明句
      "决定整部剧的画面和镜头",
      // 锁定摘要行与卡列表未到达提示
      "本剧画风 · ",
      "还没读到画风卡",
      // 列表形态只应存在于 StyleCardDialog，页面不得直接渲染
      'variant="list"',
    ]

    for (const anchor of removedAnchors) {
      expect(PAGE_SOURCE).not.toContain(anchor)
    }

    // 旧区块标题「选一张画风卡」与两处写剧本守卫 notice「先选一张画风卡」
    // 都已随「写剧本不拦画风」移除：裸子串否决现在成立（零残留）。
    expect(PAGE_SOURCE).not.toContain("选一张画风卡")
  })
})

describe("弹窗源码结构：未锁形态不渲染锁定文案（C-STYLE-DIALOG-LOCK-TEXT@1 / R4）", () => {
  test("hasLock 条件控制 description prop，且说明句逐字保留", () => {
    expect(DIALOG_SOURCE).toContain('const hasLock = lockedCode.trim() !== ""')
    // FormDialog 改造后：说明句经 FormDialog 的 description prop 传入，
    // hasLock 条件决定「传 span 内容」还是「传 undefined」（未锁时不渲染）
    expect(DIALOG_SOURCE).toContain("description={")
    expect(DIALOG_SOURCE).toContain("hasLock ? (")
    expect(DIALOG_SOURCE).toContain(": undefined")

    const descriptionPropIndex = DIALOG_SOURCE.indexOf("description={")
    const hasLockIndex = DIALOG_SOURCE.indexOf("hasLock ? (")
    const fallbackIndex = DIALOG_SOURCE.indexOf(": undefined")
    expect(descriptionPropIndex).toBeGreaterThan(-1)
    expect(hasLockIndex).toBeGreaterThan(descriptionPropIndex)
    expect(fallbackIndex).toBeGreaterThan(hasLockIndex)

    // 说明句必须挂在条件分支内，未锁时不会渲染
    const lockedText =
      "当前锁定「${lockedLabel}」。换卡要先确认，之后的每一章都会按新画风走，已写好的章不受影响。"
    const lockedTextIndex = DIALOG_SOURCE.indexOf(lockedText)
    expect(lockedTextIndex).toBeGreaterThan(hasLockIndex)
    expect(lockedTextIndex).toBeLessThan(fallbackIndex)

    // 有锁时的说明句与改造前逐字一致（R4.2）
    expect(DIALOG_SOURCE).toContain(lockedText)
  })
})