import { readFileSync } from "node:fs"
import path from "node:path"
import { describe, expect, test } from "vitest"

import type { SceneGateReport } from "@/api/client"
import {
  sceneConfirmCopy,
  sceneRows,
  splitSceneDiagnostics,
} from "@/components/onboarding/novel/SceneConfirmDialog"

/**
 * 分场确认点（P0-1）的呈现与接线。
 *
 * A 段验弹窗「只摆事实、不评价剧本」：场次/地点/时段/内外/动作数/台词数照后端原样画，
 * FAIL 在就锁住确认按钮。弹窗本体是 portal（SSR 渲不出内容），所以这一层验的是
 * 组件真正在用的那三个呈现函数——红线都在函数里，不在 JSX 里。
 * B 段验页面接线里两个最容易接错的地方：指纹是不是真带回去了、拦下时有没有被
 * 误落成失败卡。
 */

const okReport: SceneGateReport = {
  ep: 3,
  ok: true,
  scenes: [
    { index: 1, place: "紫竹林", time: "日", inout: "外", actions: 3, dialogues: 5, shots: 8, tones: 2 },
    { index: 2, place: "祠堂", time: "夜", inout: "内", actions: 2, dialogues: 4, shots: 6, tones: 1 },
  ],
  diagnostics: [
    {
      level: "WARN",
      code: "scene.mergeable",
      message: "第 1、2 场同为「紫竹林·日·外」，可以并成一场",
      hint: "",
      scene: 2,
    },
  ],
  scene_plan_hash: "abc123",
}

const failReport: SceneGateReport = {
  ...okReport,
  ok: false,
  diagnostics: [
    {
      level: "FAIL",
      code: "scene.no_place",
      message: "第 2 场没有地点",
      hint: "【场景】 地点 · 日 · 外",
      scene: 2,
    },
    ...okReport.diagnostics,
  ],
}

describe("分场确认点：弹窗呈现", () => {
  test("把每一场的地点、时段、内外、动作数、台词数照后端原样画出来", () => {
    const rows = sceneRows(okReport)
    const copy = sceneConfirmCopy(okReport.ep, false)

    expect(copy.title).toBe("确认第 3 集的分场")
    expect(rows).toHaveLength(2)
    expect(rows[0]).toMatchObject({ index: 1, place: "紫竹林", time: "日", inout: "外", actions: 3, dialogues: 5 })
    expect(rows[1]).toMatchObject({ index: 2, place: "祠堂", time: "夜", inout: "内", actions: 2, dialogues: 4 })
  })

  test("缺值摆占位符、不补造地点或时段；场次按后端给的顺序，不重排", () => {
    const rows = sceneRows({
      ...okReport,
      scenes: [
        { index: 2, place: "", time: "", inout: "", actions: 1, dialogues: 0, shots: 2 },
        { index: 1, place: "紫竹林", time: "日", inout: "外", actions: 3, dialogues: 5, shots: 8 },
      ],
    })

    expect(rows.map((row) => row.index)).toEqual([2, 1])
    expect(rows[0]).toMatchObject({ place: "（缺地点）", time: "（缺时段）", inout: "（缺内外）" })
  })

  test("没有报告时一行都不画：宁可不弹，也不弹一个空清单", () => {
    expect(sceneRows(null)).toEqual([])
    expect(sceneRows({ ...okReport, scenes: [] })).toEqual([])
    expect(sceneConfirmCopy(null, false).title).toBe("确认分场")
  })

  test("只有 WARN 时不算拦下，确认按钮可用、取消文案是「先不拆」", () => {
    const view = splitSceneDiagnostics(okReport)
    const copy = sceneConfirmCopy(okReport.ep, view.blocked)

    expect(view.fails).toHaveLength(0)
    expect(view.warns).toHaveLength(1)
    expect(view.blocked).toBe(false)
    expect(copy.cancel).toBe("先不拆")
    expect(copy.confirm).toBe("确认分场，拆镜头")
  })

  test("有 FAIL 就锁住：只有 FAIL 算拦下，WARN 混在里面也一样锁", () => {
    const view = splitSceneDiagnostics(failReport)
    const copy = sceneConfirmCopy(failReport.ep, view.blocked)

    expect(view.fails.map((d) => d.code)).toEqual(["scene.no_place"])
    expect(view.warns).toHaveLength(1)
    expect(view.blocked).toBe(true)
    expect(copy.cancel).toBe("回去改剧本")
  })
})

describe("分场确认点：页面接线", () => {
  const pageSource = readFileSync(
    path.resolve(import.meta.dirname, "../components/onboarding/NovelFlowPage.tsx"),
    "utf8",
  )

  test("确认过的指纹随请求带回，且只在本集用一次就消耗掉", () => {
    const runBlock = pageSource.slice(
      pageSource.indexOf("const scenePlanHash = sceneHashRef.current[episode.ep]"),
      pageSource.indexOf("delete sceneHashRef.current[episode.ep]"),
    )
    expect(runBlock).toContain("const scenePlanHash = sceneHashRef.current[episode.ep]")
    // 读与删必须挨着：剧本改了后端会再拦一次，不能留着旧指纹悄悄放行
    expect(pageSource).toContain("delete sceneHashRef.current[episode.ep]")
    expect(pageSource).toContain("{ acknowledgeUnregistered, scenePlanHash }")
  })

  test("拦下时先收卡片再弹窗，绝不落成失败卡", () => {
    const gateBranch = pageSource.slice(
      pageSource.indexOf("const sceneGate = sceneGates[0] ?? null"),
      pageSource.indexOf("if (issues.length > 0) {"),
    )

    expect(gateBranch).toContain('dispatch({ type: "storyboard_reset", ep: episode.ep })')
    expect(gateBranch).toContain("setSceneConfirm({")
    expect(gateBranch).toContain("return false")
    // 位置：必须在 issues 判空之前，否则 409 会因为 issues 为空而落成 done 卡
    expect(pageSource.indexOf("const sceneGate = sceneGates[0] ?? null")).toBeLessThan(
      pageSource.indexOf("if (issues.length > 0) {"),
    )
  })

  test("确认 handler 写指纹 → 关弹窗 → 重发被拦的这一集", () => {
    const confirmBlock = pageSource.slice(
      pageSource.indexOf("const confirmSceneGate"),
      pageSource.indexOf("分集链路（「开始」/「重新分集」"),
    )

    expect(confirmBlock).toContain("sceneHashRef.current[pending.ep] = pending.report.scene_plan_hash")
    expect(confirmBlock).toContain("setSceneConfirm(null)")
    expect(confirmBlock).toContain("void runOneStoryboard(episode)")
    // 确认只做「记账 + 重发」，不自己拼请求体
    expect(confirmBlock).not.toContain("generateStoryboardStream")
  })

  test("弹窗四个 prop 真的接到了 state 上", () => {
    expect(pageSource).toContain("open={sceneConfirm !== null}")
    expect(pageSource).toContain("ep={sceneConfirm?.ep ?? null}")
    expect(pageSource).toContain("report={sceneConfirm?.report ?? null}")
    expect(pageSource).toContain("onConfirm={confirmSceneGate}")
  })
})
