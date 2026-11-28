import { fireEvent, render, screen } from "@testing-library/react"
import { createRef } from "react"
import { describe, expect, test, vi } from "vitest"

import { ScriptCompareView } from "@/components/onboarding/novel/ScriptCompareView"
import type { ScriptSourceMap } from "@/lib/scriptSourceMap"

/**
 * 对照视图联动契约（活动段模型取代双向镜像滚动后的行为锁）：
 *  · 原文按段落渲染（data-para），索引与后端映射契约一致
 *  · 映射就绪时场景头挂「原文 N–M 段」指示、段落可反查场景
 *  · 段落口径失配（前后端分段不一致/摘要回退）时联动整体降级，不给错联动
 */

const SOURCE_TEXT = [
  "第1章 他是个疯子",
  "",
  "　　玄天宗，杂役峰，紫竹林。",
  "",
  "　　“一个月！”",
  "",
  "　　“只剩一个月！”",
  "",
].join("\n")

const SCRIPT_TEXT = [
  "## 第 1 章 · 测试",
  "",
  "【场景】紫竹林 · 晨 · 外",
  "叶飞：一个月！只剩一个月！",
  "",
  "【场景】地窖 · 夜 · 内",
  "叶飞：戏还在排。",
].join("\n")

const chapter = {
  num: 1,
  title: "他是个疯子",
  chars: 100,
  excerpt: "",
  status: "done" as const,
  has_script: true,
}

function makeMap(paragraphsCount: number): ScriptSourceMap {
  return {
    ok: true,
    ep: 1,
    chapter: 1,
    schema_version: 1,
    has_source: true,
    has_script: true,
    paragraphs_count: paragraphsCount,
    manifest_found: true,
    manifest_filled: true,
    scenes: [
      {
        scene_no: 1,
        scene_name: "紫竹林 · 晨 · 外",
        mapped: true,
        para_start: 1,
        para_end: 2,
        anchors: [{ para: 1, para_end: 2, kind: "fidelity_dialogue", quote: "一个月！", speaker: "叶飞" }],
      },
      { scene_no: 2, scene_name: "地窖 · 夜 · 内", mapped: false, para_start: null, para_end: null, anchors: [] },
    ],
    mapped_scenes: 1,
    total_scenes: 2,
    stats: {},
    message: "",
  }
}

function renderView(map: ScriptSourceMap | null) {
  const sourceRef = createRef<HTMLDivElement>()
  const scriptRef = createRef<HTMLDivElement>()
  const utils = render(
    <ScriptCompareView
      chapter={chapter}
      status="done"
      scriptText={SCRIPT_TEXT}
      sourceText={SOURCE_TEXT}
      sourceLoading={false}
      sourceExcerptFallback={false}
      scriptLoadFailed={false}
      sourceMap={map}
      compareSourceRef={sourceRef}
      compareScriptRef={scriptRef}
      scriptPendingEmpty={null}
      scriptMissingEmpty={null}
      scriptFailedEmpty={null}
    />,
  )
  const viewports = utils.container.querySelectorAll<HTMLElement>('[data-slot="scroll-area-viewport"]')
  return { ...utils, sourceViewport: viewports[0], scriptViewport: viewports[1] }
}

describe("ScriptCompareView 段落映射联动", () => {
  test("原文按段落渲染，场景头挂映射区间指示与已对照数", () => {
    const { container } = renderView(makeMap(3))
    const paras = container.querySelectorAll("[data-para]")
    expect(paras).toHaveLength(3)
    expect(screen.getByText("原文 2–3 段")).toBeTruthy() // para 1-2 → 展示 1 起始
    expect(screen.getByText("1/2 场已对照")).toBeTruthy()
    expect(container.querySelector('[data-scene-mapped="true"]')).toBeTruthy()
  })

  test("点击已映射场景块：原文栏滚到该场首段（视口相对滚动，一次）", () => {
    const view = renderView(makeMap(3))
    const scrollTo = vi.fn()
    view.sourceViewport.scrollTo = scrollTo as unknown as typeof Element.prototype.scrollTo
    const sceneBlock = view.container.querySelector('[id="scene-1"]')!
    fireEvent.click(sceneBlock)
    expect(scrollTo).toHaveBeenCalledTimes(1)
    expect(scrollTo.mock.calls[0][0].behavior).toBe("smooth")
    expect(scrollTo.mock.calls[0][0].top).toBeGreaterThanOrEqual(0)
  })

  test("点击被引用段落：反查场景并滚剧本栏；未被引用段落不可点", () => {
    const view = renderView(makeMap(3))
    const scrollTo = vi.fn()
    view.scriptViewport.scrollTo = scrollTo as unknown as typeof Element.prototype.scrollTo
    fireEvent.click(view.container.querySelector('[data-para="1"]')!) // 场 1 区间内
    expect(scrollTo).toHaveBeenCalledTimes(1)
    scrollTo.mockClear()
    fireEvent.click(view.container.querySelector('[data-para="0"]')!) // 区间外
    expect(scrollTo).toHaveBeenCalledTimes(0)
  })

  test("段落口径失配时联动整体降级：无映射指示、场景点击不给联动", () => {
    const view = renderView(makeMap(99)) // 后端 99 段 vs 前端 3 段
    expect(screen.queryByText(/场已对照/)).toBeNull()
    expect(view.container.querySelector("[data-scene-mapped]")).toBeNull()
    const scrollTo = vi.fn()
    view.sourceViewport.scrollTo = scrollTo as unknown as typeof Element.prototype.scrollTo
    fireEvent.click(view.container.querySelector('[id="scene-1"]')!)
    expect(scrollTo).toHaveBeenCalledTimes(0) // 宁可无联动，不给错联动
  })

  test("无映射（sourceMap=null）时对照视图仍正常渲染双栏", () => {
    const { container } = renderView(null)
    expect(container.querySelectorAll("[data-para]").length).toBeGreaterThan(0)
    expect(container.querySelector('[id="scene-1"]')).toBeTruthy()
  })
})
