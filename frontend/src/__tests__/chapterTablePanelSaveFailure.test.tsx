/**
 * ChapterTablePanel 分章切换与保存失败回滚（A1′ 用例 b）。
 *
 * 覆盖既有套件未触达的两条分支：
 * 1. 切章后分镜请求带上新章号与项目路径（旧章响应不得覆盖新章）；
 * 2. 行内保存分镜卡失败（ApiError 带结构化 findings）时：错误清单可见，
 *    本地草稿不被回滚成服务端旧值（保存根本没落地），编辑器不被错误关闭。
 *
 * 说明：未整体降级为纯函数测试——既有套件已证明面板可在 jsdom 内以
 * spyOn(api) 方式稳定渲染；本文件沿用同一套 mock 口径，不引入额外路由 /
 * QueryClientProvider 上下文（面板本体未直接消费 react-query 与 router hook）。
 */
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest"
import { fireEvent, render, waitFor } from "@testing-library/react"

import type { ChapterItem } from "@/types"
import { api } from "@/api/actions"
import { ApiError } from "@/api/http"
import { ChapterTablePanel } from "@/components/onboarding/novel/ChapterTablePanel"

const mockChapters: ChapterItem[] = [
  { num: 1, title: "初入江湖", chars: 2850, line_count: 50, excerpt: "第一章", status: "done" },
  { num: 2, title: "惊动四方", chars: 3100, line_count: 55, excerpt: "第二章", status: "done" },
]

const videoModelRule = {
  model: "seedance20" as const,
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
}

function segmentFor(chapter: number, summary: string) {
  return {
    segment_id: 1,
    chapter,
    summary,
    full_prompt: `${summary}提示词`,
    seedance_prompt: `${summary}Seedance`,
    duration_label: "15s",
    duration_sec: 15,
    shot_count: 3,
    prompt_state: "ready" as const,
    subjects: [{ entity_id: "ENT-1", slot: 1, name: "叶飞" }],
    shots: [5, 5, 5].map((dur, index) => ({
      local_id: index + 1,
      header: `全景｜固定｜${dur}s`,
      description: `${summary} 镜头 ${index + 1}`,
      dialogue: "",
      dur_sec: dur,
      size: "全景",
      move: "固定",
    })),
  }
}

function segmentsResponse(chapter: number, summary: string) {
  const segment = segmentFor(chapter, summary)
  return {
    ok: true,
    chapter,
    segments: [segment],
    count: 1,
    total_shots: 3,
    total_sec: 15,
  }
}

function renderPanel(chapter: number, project = "/test/project") {
  const props = {
    dramaName: "测试剧目",
    project,
    chapters: mockChapters,
    selectedChapter: chapter,
    runningChapter: null,
    scriptStatus: { 1: "done" as const, 2: "done" as const },
    onSelectChapter: vi.fn(),
    onStartChapter: vi.fn(),
    onUploadNovel: vi.fn(),
    outlineOpen: false,
    videoModel: "seedance20" as const,
    videoModelRule,
  }
  const view = render(
    <ChapterTablePanel
      {...props}
      detailLocation={{ chapter, tab: "storyboard", view: "script" }}
    />,
  )
  return {
    ...view,
    rerenderChapter(nextChapter: number, nextProject = project) {
      view.rerender(
        <ChapterTablePanel
          {...props}
          project={nextProject}
          selectedChapter={nextChapter}
          detailLocation={{ chapter: nextChapter, tab: "storyboard", view: "script" }}
        />,
      )
    },
  }
}

beforeEach(() => {
  sessionStorage.clear()
  vi.spyOn(api, "getProjectFormat").mockResolvedValue({ ok: false } as never)
  vi.spyOn(api, "getEpisodeScript").mockImplementation(async (_project, chapter) => ({
    ok: true,
    chapter,
    script_content: `第 ${chapter} 章剧本`,
  }) as never)
  vi.spyOn(api, "getStoryboardView").mockResolvedValue({ ok: false } as never)
})

afterEach(() => {
  vi.restoreAllMocks()
})

test("切章：分镜请求带上新章号与项目路径", async () => {
  const h3Segments = vi
    .spyOn(api, "h3Segments")
    .mockImplementation(async (chapter) => segmentsResponse(chapter, `第${chapter}章分镜`) as never)

  const view = renderPanel(1)
  await waitFor(() => expect(h3Segments).toHaveBeenCalledWith(1, "/test/project"))
  await waitFor(() => expect(view.getAllByText("第1章分镜")).toBeTruthy())

  view.rerenderChapter(2)
  await waitFor(() => expect(h3Segments).toHaveBeenCalledWith(2, "/test/project"))
  await waitFor(() => expect(view.getAllByText("第2章分镜")).toBeTruthy())
})

test("保存分镜卡失败：casting findings 可见，本地草稿保留，编辑器不关闭", async () => {
  vi.spyOn(api, "h3Segments").mockImplementation(async (chapter) =>
    segmentsResponse(chapter, "第一章分镜") as never,
  )
  const updateCard = vi.spyOn(api, "updateSegmentCard").mockRejectedValue(
    new ApiError(
      "保存分镜卡失败：选人未过",
      422,
      {
        detail: {
          code: "CASTING_REJECTED",
          message: "选人未过",
          findings: [{ code: "casting.missing", entity_id: "ENT-1", message: "主角缺造型" }],
        },
      },
    ),
  )

  const view = renderPanel(1)
  await waitFor(() => expect(view.getAllByText("第一章分镜")).toBeTruthy())

  fireEvent.click(view.getAllByRole("button", { name: "编辑分镜卡" })[0])
  const summaryInput = await view.findByPlaceholderText("本段核心情节与视听冲突一句话")
  fireEvent.change(summaryInput, { target: { value: "失败时保留的本地草稿" } })

  fireEvent.click(view.getByRole("button", { name: /保存分镜卡/ }))

  // 失败解包出的 casting findings 必须渲染进编辑器错误清单。
  await waitFor(() =>
    expect(view.getByText(/\[casting\.missing\].*主角缺造型/)).toBeTruthy(),
  )
  expect(updateCard).toHaveBeenCalledTimes(1)
  expect(updateCard).toHaveBeenCalledWith(
    expect.objectContaining({
      ep: 1,
      chapter: 1,
      project: "/test/project",
      summary_cn: "失败时保留的本地草稿",
    }),
  )

  // 保存未落地：本地草稿不被服务端旧值回滚，编辑器保持打开。
  expect((summaryInput as HTMLTextAreaElement).value).toBe("失败时保留的本地草稿")
  expect(view.queryByRole("dialog", { name: "编辑段 1 分镜卡" })).toBeTruthy()
})
