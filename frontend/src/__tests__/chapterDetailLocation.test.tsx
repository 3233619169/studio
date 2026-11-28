import * as React from "react"
import { render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest"

import type { ChapterItem } from "@/types"
import { api } from "@/api/actions"
import {
  ChapterTablePanel,
  type DetailLocation,
} from "@/components/onboarding/novel/ChapterTablePanel"

const chapters = [
  {
    num: 2,
    title: "惊动四方",
    chars: 2400,
    line_count: 40,
    excerpt: "青云峰上风起云涌……",
  },
] as unknown as ChapterItem[]

function renderPanel(detailLocation: DetailLocation, onDetailLocationChange = vi.fn()) {
  const utils = render(
    <ChapterTablePanel
      dramaName="测试剧目"
      project="/test/project"
      chapters={chapters}
      selectedChapter={2}
      runningChapter={null}
      scriptStatus={{ 2: "done" }}
      onSelectChapter={vi.fn()}
      onStartChapter={vi.fn()}
      onViewScript={vi.fn()}
      onUploadNovel={vi.fn()}
      detailLocation={detailLocation}
      onDetailLocationChange={onDetailLocationChange}
    />,
  )
  return { ...utils, onDetailLocationChange }
}

describe("ChapterTablePanel 钻取位置受控契约（URL 为唯一真源）", () => {
  beforeEach(() => {
    sessionStorage.clear()
    vi.spyOn(api, "getEpisodeScript").mockResolvedValue({
      ok: true,
      chapter: 2,
      script_content: "## 第 2 章 · 惊动四方\n李长老：此子根骨奇佳。",
    } as never)
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  test("挂载时不上报，且不向 sessionStorage 写入钻取状态", async () => {
    const { onDetailLocationChange } = renderPanel({ chapter: 2, tab: "script", view: "script" })

    // 等剧本加载 mock 被消费（台词在对白拆分节点里，用 textContent 断言）
    await waitFor(() => expect(api.getEpisodeScript).toHaveBeenCalled())
    await waitFor(() => expect(document.body.textContent).toContain("此子根骨奇佳"))
    expect(onDetailLocationChange).not.toHaveBeenCalled()
    expect(Object.keys(sessionStorage).filter((key) => /detail/i.test(key))).toEqual([])
  })

  test("阶段页签收敛顶栏：面板内不再渲染 tab 角色，钻取切换由 DetailStageStepper 承接", async () => {
    const { onDetailLocationChange } = renderPanel({ chapter: 2, tab: "script", view: "script" })

    await waitFor(() => expect(api.getEpisodeScript).toHaveBeenCalled())
    await waitFor(() => expect(document.body.textContent).toContain("此子根骨奇佳"))
    expect(screen.queryByRole("tab")).toBeNull()
    expect(onDetailLocationChange).not.toHaveBeenCalled()
  })

  test("章节列表页已下线：详情页不再提供「返回章节列表」入口", async () => {
    renderPanel({ chapter: 2, tab: "script", view: "script" })

    await waitFor(() => expect(api.getEpisodeScript).toHaveBeenCalled())
    await waitFor(() => expect(document.body.textContent).toContain("此子根骨奇佳"))
    expect(screen.queryByText("返回章节列表")).toBeNull()
  })

  test("未指定剧本视图时默认对照：进入剧本创作即左原著 / 右正稿并排", async () => {
    render(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={chapters}
        selectedChapter={2}
        runningChapter={null}
        scriptStatus={{ 2: "done" }}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onViewScript={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={2}
        initialDetailTab="script"
      />,
    )

    await waitFor(() => expect(screen.getByText("原文")).toBeTruthy())
    expect(screen.getByText("标准剧本")).toBeTruthy()
  })
})
