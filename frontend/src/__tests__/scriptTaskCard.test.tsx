import { readFileSync } from "node:fs"
import path from "node:path"

import { describe, expect, test } from "vitest"

/**
 * 「剧本管理」卡常驻的回归探针（node 环境，读页面源码做结构断言）。
 *
 * 背景：无分集时页面曾用整页 StageEmpty 替换掉整张卡，用户明确要求
 * 「拆集本来就是这张卡的动作，卡不能消失」。T1 章节视图改造后卡体由
 * ChapterTablePanel 恒渲染，可见性只由原著结构决定（渲染测试无法覆盖
 * 3800 行页面组件的完整挂载，故对源码条件做结构断言）。
 */

const PAGE_SOURCE = readFileSync(
  path.resolve(import.meta.dirname, "../components/onboarding/NovelFlowPage.tsx"),
  "utf8",
)


describe("剧本管理卡常驻（无分集 / 拆集中）", () => {

  test("页面源码：可见性只由原著结构决定，章节视图恒渲染", () => {
    const visibleCondition = PAGE_SOURCE.match(/const taskCardVisible = ([^\n]+)/)?.[1]
    // 空剧目与已就绪共用同一套两栏结构（结构开关与内容状态解耦）
    expect(visibleCondition?.trim()).toBe("sourceStructureVisible")
    // 不再随分集数量或 running 变化 → 无分集 / 拆集中卡都不会消失
    expect(visibleCondition).not.toContain("displayedEpisodes")
    expect(visibleCondition).not.toContain("running")

    // 整页空态已删除：StageEmpty 不再承载「还没有分集」
    expect(PAGE_SOURCE).not.toMatch(/<StageEmpty[\s\S]{0,300}还没有分集/)
    // 右栏大占位不得回归：「还没导入原文」只能出现在 dispatch 的失败文案里。
    // 注：既有业务失败文案（runChain 的 message）仍含这四个字，故只锁 StageEmpty 大占位与 title。
    expect(PAGE_SOURCE).not.toMatch(/<StageEmpty[\s\S]{0,400}还没导入原文/)
    expect(PAGE_SOURCE).not.toContain('title="还没导入原文"')

    // 卡片渲染条件不再挂 activePlanForActions（操作按钮各自禁用/隐藏）
    const taskCardAt = PAGE_SOURCE.indexOf("{taskCardVisible ? (")
    expect(taskCardAt).toBeGreaterThan(-1)

    // 章节视图恒渲染（T1）：卡体由 ChapterTablePanel 承载。旧的表格体空态分支、
    // mode="import" 变体与 NovelSourceView 整块阅读区都随章节视图改造一并移除，
    // 不得回潮。
    const chapterPanelAt = PAGE_SOURCE.indexOf("<ChapterTablePanel")
    expect(chapterPanelAt).toBeGreaterThan(taskCardAt)
    expect(PAGE_SOURCE).not.toContain('mode="import"')
    expect(PAGE_SOURCE).not.toContain("<NovelSourceView")

    // 左栏画风区块整块已删除（`styleSectionVisible ? (` 不再存在）；保护意图成对迁移到
    // 「章节详情资产库面板画风行 + 拆分集不设画风门禁 + 章节沉浸页停止入口」，不得只删
    // 旧断言不补回。锚点出处：C-STYLE-BLOCK-REMOVAL@1 / C-CARD-HEADER-STYLE-BUTTON@1
    // （演进为章节视图画风行）/ C-SPLIT-GATE@1（门禁移除）/ C-STOP-ENTRY@1
    // （停止入口断言详见 stylePicker.test.tsx）。
    expect(PAGE_SOURCE).not.toContain("styleSectionVisible ? (")
    expect(PAGE_SOURCE).toContain("styleLabel={stylePickerButtonLabel}")
    expect(PAGE_SOURCE).not.toContain("splitButtonDisabled")
    expect(PAGE_SOURCE).not.toContain("disabled={splitDisabled}")

    // 「无分集」收敛为单一真源：字面量只定义一次，其余位置一律消费 noEpisodes
    expect(PAGE_SOURCE).toContain(
      "const noEpisodes = displayedEpisodes.length === 0",
    )
    // 全文只有这一处「无分集」判断
    expect(PAGE_SOURCE.split("displayedEpisodes.length === 0")).toHaveLength(2)

    // noEpisodes 的消费点收敛到标题行动作区：阅读区形态（已导入且 0 集）出现
    // 「拆分集」+「重新导入」两个既有动作
    const readyActionIndex = PAGE_SOURCE.indexOf(
      'noEpisodes && source.status === "ready"',
    )
    expect(readyActionIndex).toBeGreaterThan(-1)
    const readyActionBlock = PAGE_SOURCE.slice(
      readyActionIndex,
      readyActionIndex + 800,
    )
    expect(readyActionBlock).toContain("拆分集")
    expect(readyActionBlock).toContain("重新导入")
    // 两个按钮必须复用既有入口，不得新开拆集 / 导入流程。
    // 拆集按钮改为经 startSplit 守卫（C-SPLIT-GATE@1）再进既有 openSplitGate()：
    // 窗口内锁按钮绑定，定义处锁既有入口仍在——比原来的裸窗口断言更强。
    expect(readyActionBlock).toContain("onClick={startSplit}")
    expect(readyActionBlock).toContain("setImportOpen(true)")

    const startSplitIndex = PAGE_SOURCE.indexOf("const startSplit = () => {")
    expect(startSplitIndex).toBeGreaterThan(-1)
    expect(PAGE_SOURCE.slice(startSplitIndex, startSplitIndex + 300)).toContain(
      "openSplitGate()",
    )
  })
})
/**
 * 拆集入口「不再静默拦截」的结构化探针（T25 语义修复）。
 *
 * 背景：整链在读原著 / 拆分集中时，拆集入口曾直接 `if (chainBusy) return`，
 * 用户看到的是「点了没反应、也没报错」。修复要求三条路径都给出可见提示：
 * ① 标题行「拆分集」按钮（startSplit）；② 「更多」菜单里的「重新分集」一级项；
 * ③ runChain 入口（菜单 / 确认弹窗等绕过按钮层的路径）。
 *
 * 与上面「剧本管理卡常驻」用例同源，都读 PAGE_SOURCE：
 * 页面组件依赖 Radix + 请求状态，node 环境无法完整挂载，故对源码结构做断言。
 */
describe("拆集入口不再静默拦截（C-SPLIT-GATE@2）", () => {
  const startSplitIndex = PAGE_SOURCE.indexOf("const startSplit = () => {")
  const startSplitEnd = PAGE_SOURCE.indexOf("\n  }\n", startSplitIndex)
  /** 只截 startSplit 函数体：后面的资产清单块不算「体内」 */
  const startSplitBody =
    startSplitIndex >= 0 && startSplitEnd > startSplitIndex
      ? PAGE_SOURCE.slice(startSplitIndex, startSplitEnd)
      : ""

  test("startSplit：被整链拦住时先给提示再 return，绝不裸 return", () => {
    expect(startSplitIndex).toBeGreaterThan(-1)
    expect(startSplitEnd).toBeGreaterThan(startSplitIndex)

    // 拦截分支必须把「现在在做什么 / 想立刻停怎么办」说出来
    expect(startSplitBody).toContain("setNotice(splitBusyNoticeOf(flow.step))")
    // 回归防线：没有提示的裸 return 会让用户以为「点了没反应」
    expect(startSplitBody).not.toContain("if (chainBusy) return")

    // 提示排在开拆集门之前：被拦时根本走不到 openSplitGate
    const noticeAt = startSplitBody.indexOf(
      "setNotice(splitBusyNoticeOf(flow.step))",
    )
    const gateAt = startSplitBody.indexOf("openSplitGate()")
    expect(noticeAt).toBeGreaterThan(-1)
    expect(gateAt).toBeGreaterThan(noticeAt)

    // 入口收敛后 start 门不再带参数（「重新做」另走 openReplan）：
    // 定义处锁成零参，全文件只有 startSplit 这一处调用。
    expect(PAGE_SOURCE).toContain("const openSplitGate = React.useCallback(() => {")
    expect(PAGE_SOURCE.split("openSplitGate()")).toHaveLength(2)
  })

  test("splitBusyNoticeOf：读原著 / 拆分集 / 处理中三段映射与提示模板都在", () => {
    const labelIndex = PAGE_SOURCE.indexOf("function busyStepLabelOf")
    const noticeIndex = PAGE_SOURCE.indexOf("function splitBusyNoticeOf")
    const noticeEnd = PAGE_SOURCE.indexOf("\n}\n", noticeIndex)
    expect(labelIndex).toBeGreaterThan(-1)
    expect(noticeIndex).toBeGreaterThan(labelIndex)
    expect(noticeEnd).toBeGreaterThan(noticeIndex)

    const labelBlock = PAGE_SOURCE.slice(labelIndex, noticeIndex)
    // 当前步 → 人话：读原著 / 拆分集，其余一律「处理中」
    expect(labelBlock).toContain('if (step === "read_source") return "读原著"')
    expect(labelBlock).toContain('if (step === "plan_episodes") return "拆分集"')
    expect(labelBlock).toContain('return "处理中"')
    // 精确匹配顺序即优先级：读原著分支必须排在兜底之前
    expect(labelBlock.indexOf('"读原著"')).toBeLessThan(
      labelBlock.indexOf('"处理中"'),
    )

    // 统一模板：既说原因，也给出「停止」这个唯一出口
    const noticeBlock = PAGE_SOURCE.slice(noticeIndex, noticeEnd)
    expect(noticeBlock).toContain("现在正在")
    expect(noticeBlock).toContain("等它跑完再拆")
    expect(noticeBlock).toContain("「停止」")
  })

  test("菜单一级项「重新分集」：整链在跑时置灰，点选被拦时给出提示", () => {
    const replanIndex = PAGE_SOURCE.indexOf("openReplan()")
    expect(replanIndex).toBeGreaterThan(-1)
    // 窗口覆盖一级菜单项本体（禁用判定 + onSelect 里的拦截提示）
    const replanWindow = PAGE_SOURCE.slice(replanIndex - 900, replanIndex + 400)

    // 文案逐字：分集与写剧本已拆成两个独立一级项，旧的合并项全页零残留。
    // split 长度 = 出现次数 + 1：长度 3 表示该文案全页 2 处——
    // ① 菜单一级项本体（本条用例锁）；② 分集失效（stale）提示的引导句（下一条用例锁）。
    // 弹窗标题是「重新分集？」，不含这串完整文案。
    expect(PAGE_SOURCE.split("重新分集（会作废全部剧本）")).toHaveLength(3)
    expect(PAGE_SOURCE).not.toContain("重新做")
    expect(PAGE_SOURCE).not.toContain("全部重来")
    expect(PAGE_SOURCE).not.toContain("重新拆（会作废旧剧本）")
    // 窗口内确实落在菜单一级项本体上
    expect(replanWindow).toContain("重新分集（会作废全部剧本）")
    // 整链在跑时不可点：禁用挂在 canRedoAll 上，而 canRedoAll 含 !chainBusy
    expect(replanWindow).toContain("disabled={!canRedoAll}")
    const canRedoAllBlock = PAGE_SOURCE.slice(
      PAGE_SOURCE.indexOf("const canRedoAll ="),
      PAGE_SOURCE.indexOf("const canRedoAll =") + 320,
    )
    expect(canRedoAllBlock).toContain("!chainBusy")

    // 拦截提示只在点选时出现一次：置灰之外还要说明原因，绝不静默丢掉这次点击
    expect(replanWindow).toContain("if (chainBusy) {")
    expect(replanWindow).toContain("setNotice(splitBusyNoticeOf(flow.step))")
    const noticeCount =
      replanWindow.split("setNotice(splitBusyNoticeOf(").length - 1
    expect(noticeCount).toBe(1)

    // 「重新分集」入口只剩菜单一级项一处
    expect(PAGE_SOURCE.split("openReplan()")).toHaveLength(2)
    // 它不得再复用到 start 门：旧 openSplitGate("replan") 必须为零
    expect((PAGE_SOURCE.match(/openSplitGate\("replan"\)/g) ?? []).length).toBe(0)
  })

  test("「更多」菜单收成两个一级项，「重新分集」与「重写剧本」并列且各自置灰", () => {
    const menuStart = PAGE_SOURCE.indexOf("<DropdownMenuContent")
    const menuEnd = PAGE_SOURCE.indexOf("</DropdownMenuContent>", menuStart)
    expect(menuStart).toBeGreaterThan(-1)
    expect(menuEnd).toBeGreaterThan(menuStart)
    const menu = PAGE_SOURCE.slice(menuStart, menuEnd)

    // 分集与写剧本是两个独立一级项：重新分集作废下游，重写剧本保留分集
    expect(menu).toContain("重新分集（会作废全部剧本）")
    expect(menu).toContain("重写剧本（保留分集）")
    // 只剩一项的子菜单整层删除：页面不再使用任何 Sub* 组件
    expect(PAGE_SOURCE).not.toContain("DropdownMenuSub")
    // 一级菜单内不得有「重新生成」：全部集重写入口已下线；
    // 单集「重新生成」按钮也随审核链路清理一并移除（重试走章节画布的既有写剧本链路）。
    expect(menu).not.toContain("重新生成")
    expect(menu).not.toContain("停止重生成")
    // 「剧本生成」一级项已随审核链路下线（T9），不得回潮
    expect(menu).not.toContain("剧本生成")
    // 上下顺序：重新分集在上（作废全部下游），重写剧本在下（保留分集）
    const replanAt = menu.indexOf("重新分集（会作废全部剧本）")
    const rewriteAt = menu.indexOf("重写剧本（保留分集）")
    expect(replanAt).toBeGreaterThan(-1)
    expect(rewriteAt).toBeGreaterThan(replanAt)
    // 一级项沿用原来的置灰口径：各自的「整链在跑」互斥都含 !chainBusy
    expect(menu).toContain("disabled={!canRedoAll}")
    expect(menu).toContain("disabled={!canRewriteAll}")
    // 「重写剧本」只重写剧本、不碰分集：直接走 runBatch(true)
    expect(menu).toContain("void runBatch(true)")
  })

  test("分集失效（stale）提示只引导到「重新分集」，不误导到只服务空计划的「开始」", () => {
    const staleStart = PAGE_SOURCE.indexOf("原著改过之后，旧的分集已经失效")
    expect(staleStart).toBeGreaterThan(-1)

    // 只取 stale 这一句来断言：不能全页断言「开始」零出现（start 路径仍合法存在「开始」）
    const staleEnd = PAGE_SOURCE.indexOf("无法恢复。", staleStart)
    expect(staleEnd).toBeGreaterThan(staleStart)
    const staleSentence = PAGE_SOURCE.slice(
      staleStart,
      staleEnd + "无法恢复。".length,
    )

    // 入口指得对：stale 的正确出口是「重新分集」，而不是只服务「还没有任何分集计划」的「开始」
    expect(staleSentence).toContain("重新分集（会作废全部剧本）")
    expect(staleSentence).not.toContain("开始")
    // 后果说清：这是用户判断「要不要现在重做」的唯一依据，后续清理不得删掉这句
    expect(staleSentence).toContain("旧剧本也会作废，无法恢复")
  })

  test("runChain 入口防御：整链在跑时同样给提示而不是静默 return", () => {
    const runChainIndex = PAGE_SOURCE.indexOf("const runChain = React.useCallback(")
    expect(runChainIndex).toBeGreaterThan(-1)
    const entryWindow = PAGE_SOURCE.slice(runChainIndex, runChainIndex + 900)

    // 整链只做「读原著 + 拆分集」：任何 running 阶段都不许并发再起一轮，
    // 不再为写剧本留豁免（写剧本走独立的 runBatch，与整链互斥）。
    expect(entryWindow).toContain('if (flowRef.current.phase === "running") {')
    expect(entryWindow).not.toContain('step !== "write_script"')
    expect(entryWindow).toContain(
      "setNotice(splitBusyNoticeOf(flowRef.current.step))",
    )
    // 与按钮层同一条防线：不允许出现裸 return
    expect(entryWindow).not.toContain(
      'if (flowRef.current.phase === "running") return',
    )
    // 先给提示、再 return：拦住的同时必须说清「现在在做什么」
    expect(entryWindow.indexOf("setNotice(splitBusyNoticeOf(")).toBeGreaterThan(
      entryWindow.indexOf('flowRef.current.phase === "running"'),
    )
  })

  test("完成态提示：两条分集收尾都走 splitFinishedMessageOf，并紧接着 finished", () => {
    const finishedTails = [
      "text: splitFinishedMessageOf(replannedPlan.episodes.length),",
      "text: splitFinishedMessageOf(completedPlan.episodes.length),",
    ]

    for (const tail of finishedTails) {
      const tailIndex = PAGE_SOURCE.indexOf(tail)
      expect(tailIndex).toBeGreaterThan(-1)
      // 提示与 finished 成对：分集收尾的同一时刻就把下一步交代清楚
      expect(PAGE_SOURCE.slice(tailIndex, tailIndex + 200)).toContain(
        'dispatch({ type: "finished" })',
      )
    }

    // 分集收尾只有这两条：文案统一由纯函数生成，新增收尾要同步这里
    expect(PAGE_SOURCE.split("splitFinishedMessageOf(")).toHaveLength(3)

    // 整链不再自动连写剧本，也不再谎称「去资产清单」：下一步是用户自己点写剧本
    expect(PAGE_SOURCE).not.toContain("下一步：去资产清单")
    const flowLib = readFileSync(
      path.resolve(import.meta.dirname, "../lib/novelFlow.ts"),
      "utf8",
    )
    const fnStart = flowLib.indexOf("export function splitFinishedMessageOf(")
    expect(fnStart).toBeGreaterThan(-1)
    const fnBlock = flowLib.slice(fnStart, fnStart + 220)
    expect(fnBlock).toContain("下一步：写剧本")
    // 一集都没拆出来时要有单独的可执行提示，不能复用「已完成」
    expect(fnBlock).toContain("分集没有产出任何一集")
  })
})

/**
 * 「重新分集」单一入口的验收锚点（C-FE-REPLAN-ENTRY@1 / C-FE-CHAIN@1）。
 *
 * 分集与写剧本已拆成两个独立动作：一次弹窗同时表达两件事——作废什么（description
 * 四类内容）与拆完去哪（notice：拆完停在分集结果，写剧本另外点）。确认后固定走 replan，
 * 拆完即收尾，不再自动连写任何一集。
 */
describe("「重新分集」单一入口（C-FE-REPLAN-ENTRY@1 / C-FE-CHAIN@1）", () => {
  test("「重新分集？」弹窗把作废清单与拆完去向一次说清，且走 confirmReplan", () => {
    const dialogIndex = PAGE_SOURCE.indexOf('title="重新分集？"')
    expect(dialogIndex).toBeGreaterThan(-1)
    const dialogBlock = PAGE_SOURCE.slice(dialogIndex, dialogIndex + 700)

    // description 必须逐项点名四类被作废内容，不能只说「相关记录」
    for (const item of [
      "当前的分集计划",
      "全部已写好的剧本",
      "全部分镜",
      "历史产物记录",
    ]) {
      expect(dialogBlock).toContain(item)
    }
    expect(dialogBlock).toContain("无法恢复")

    // notice：拆完停在分集结果，写剧本是独立动作——用户看得到下一步
    expect(dialogBlock).toContain("REPLAN_NOTICE")
    const noticeStart = PAGE_SOURCE.indexOf("const REPLAN_NOTICE =")
    expect(noticeStart).toBeGreaterThan(-1)
    const noticeBlock = PAGE_SOURCE.slice(noticeStart, noticeStart + 250)
    expect(noticeBlock).toContain("拆完停在分集结果")
    expect(noticeBlock).toContain("写剧本要另外点")
    expect(noticeBlock).not.toContain("逐集写完全部剧本")
    expect(noticeBlock).not.toContain("停下等你审核")

    // 确认按钮走「重新分集」自己的一条路，不再复用 start 门的 confirm
    expect(dialogBlock).toContain("onConfirm={confirmReplan}")
    expect(dialogBlock).not.toContain("onConfirm={confirmSplitGate}")
    // 集数选择门与「开始」共用同一套
    expect(dialogBlock).toContain("countSelector={{")
  })

  test("confirmReplan 用 replanRequest 组参数，弹窗关闭交给任务创建成功后", () => {
    const confirmIndex = PAGE_SOURCE.indexOf(
      "const confirmReplan = React.useCallback(",
    )
    expect(confirmIndex).toBeGreaterThan(-1)
    const confirmEnd = PAGE_SOURCE.indexOf("\n  }, [", confirmIndex)
    expect(confirmEnd).toBeGreaterThan(confirmIndex)
    const confirmBlock = PAGE_SOURCE.slice(confirmIndex, confirmEnd)

    // 运行中再确认必须说明原因，不能静默丢弃这次点击
    expect(confirmBlock).toContain(
      "setReplanBusyNotice(splitBusyNoticeOf(flowRef.current.step))",
    )
    expect(confirmBlock).toContain("const request = replanRequest()")
    // 确认这一刻不关门：先关再因 409 重开会造成遮罩抖动与残留模糊层
    expect(confirmBlock).not.toContain("setReplanOpen(false)")
    // 关门挪到「任务真的建起来」之后（成功）与失败收场两处
    expect(PAGE_SOURCE.split('if (mode === "replan") setReplanOpen(false)')).toHaveLength(3)
    // 2026-11-10 晚：laoli 分集选择门复活——集数选项经 splitCountOptionsOf 统一组装
    //（smart 不带字段；自定义正整数才传；冲突确认后才带 override）
    expect(confirmBlock).toContain(
      "void runChain(request.chainMode, splitCountOptionsOf(",
    )
    expect(confirmBlock).not.toContain("splitPayload")
    // 不再有「这次要不要连写」的标志位：确认动作本身不碰任何连写开关
    expect(confirmBlock).not.toContain("autoWrite")
    expect(PAGE_SOURCE).not.toContain("shouldAutoWriteAfterPlan")
  })

  test("分集选择门：确认壳带 ToggleGroup 两档与集数输入，旧选择器符号不回潮", () => {
    const dialogSource = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/SplitModeDialog.tsx"),
      "utf8",
    )

    // 新选择门：智能推荐 / 自定义集数两档 + 正整数输入 + 冲突审计
    expect(PAGE_SOURCE).toContain("splitCountMode")
    expect(PAGE_SOURCE).toContain("splitCountOptionsOf")
    expect(dialogSource).toContain("ToggleGroup")
    expect(dialogSource).toContain("智能推荐")
    expect(dialogSource).toContain("自定义集数")
    expect(dialogSource).toContain("Input")
    // 旧一代选择器符号不允许回潮（那套已被选择门取代）
    expect(PAGE_SOURCE).not.toContain("splitModePicker")
    expect(PAGE_SOURCE).not.toContain("splitCountText")
    expect(PAGE_SOURCE).not.toContain("先定一下总共拆成多少集")
    expect(dialogSource).not.toContain("picker")
  })

  test("replan 分支：拆完即收尾，不再连写剧本也不再问连写前置", () => {
    // 页内有两处 `if (mode === "replan") {`（409 重开弹窗 / 拆完收尾），
    // 用 countNote 这一行锚定「拆完收尾」那一个分支。
    const branchStart = PAGE_SOURCE.indexOf(
      'if (mode === "replan") {\n            const countNote',
    )
    const branchEnd = PAGE_SOURCE.indexOf("// ③ 每集状态恢复", branchStart)
    expect(branchStart).toBeGreaterThan(-1)
    expect(branchEnd).toBeGreaterThan(branchStart)
    const branch = PAGE_SOURCE.slice(branchStart, branchEnd)

    // 集数偏差只写进运行日志：不弹框、不阻断
    expect(branch).toContain("replanCountNoticeOf(")
    // 拆完停在分集结果：收尾文案 + finished，不再自动连写任何一集
    expect(branch).toContain(
      "text: splitFinishedMessageOf(replannedPlan.episodes.length)",
    )
    expect(branch).toContain('dispatch({ type: "finished" })')
    // 分集链到此为止，后面的每集恢复 / 写剧本不在 replan 分支里
    expect(branch).toContain("return")
    expect(branch).not.toContain("void runBatch")
    expect(branch).not.toContain("autoWriteBlockReasonOf")
    // 旧标志位 / 旧入口 / 连写前置判定在整页不再出现
    expect(PAGE_SOURCE).not.toContain("autoWriteBlockReasonOf")
    expect(PAGE_SOURCE).not.toContain("autoWriteAfterPlanRef")
    expect(PAGE_SOURCE).not.toContain("redoAllChainRequest")
  })
})
/**
 * 顶部「停止」= 硬停止（stopSingleChapter）：掐断在途请求、收回运行开关。
 *
 * 历史：曾按阶段分流（stopActionOf 温和停止）；该 handler 无任何按钮调用，
 * 属死代码，已随分镜/提示词清理删除。纯函数 stopActionOf /
 * shouldEscalateGentleStop 仍留在 novelFlow.ts 供后续流程复用，
 * 四态覆盖见 novelFlow.test.ts。
 */
describe("顶部「停止」= 硬停止（stopSingleChapter）", () => {
  test("硬停止掐断在途请求并统一收回运行态；旧的按阶段分流入口已删", () => {
    const handlerStart = PAGE_SOURCE.indexOf("const stopSingleChapter = React.useCallback(")
    expect(handlerStart).toBeGreaterThan(-1)
    const handlerEnd = PAGE_SOURCE.indexOf("\n  }, [dispatch, llm])", handlerStart)
    expect(handlerEnd).toBeGreaterThan(handlerStart)
    const handler = PAGE_SOURCE.slice(handlerStart, handlerEnd)

    // 硬停止三要素：流计数归零、本地状态统一收回、模型侧取消
    expect(handler).toContain("streamDepthRef.current = 0")
    expect(handler).toContain('dispatch({ type: "cancelled" })')
    expect(handler).toContain("await llm.cancel()")
    // 连写停止标志一并置位：嵌套链路不会留下半截运行态
    // （分镜连出队列已删，storyboardStopRef 随之移除）
    expect(handler).toContain("batchStopRef.current = true")
    expect(handler).not.toContain("storyboardStopRef")

    // 停止按钮确实接在硬停止上
    expect(PAGE_SOURCE).toContain("onStop={() => void stopSingleChapter()}")

    // 旧的按阶段分流 stop handler 已整体删除
    expect(PAGE_SOURCE).not.toContain("const stop = React.useCallback(")
    expect(PAGE_SOURCE).not.toContain("stopActionOf(")
  })
})