import { describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen } from "@testing-library/react"

import { SegmentSubjectsCastingBar } from "@/components/storyboard/SegmentCastingEditor"
import type { SubjectSlotModel } from "@/types"

/**
 * 首尾帧供给闭环（C-SEG-CASTING@3）：first_last 槽位从纯展示升级为可上传。
 * reference 模式不渲染帧槽；上传回调把 kind（role）与 File 原样上抛。
 */

const SUBJECTS = [
  {
    slot: 1,
    entity_id: "ENT-CHR-001",
    look_uid: "LK-000001",
    look_id: "CHR-001",
    name: "陆沉",
  },
] as unknown as SubjectSlotModel[]

const BASE_PROPS = {
  subjects: SUBJECTS,
  registryLooks: [],
  onSubjectsChange: vi.fn(),
  onFrameModeChange: vi.fn(),
}

function renderBar(
  overrides: {
    frameMode?: "reference" | "first_last"
    onUploadFrame?: (kind: "first_frame" | "last_frame", file: File) => void
  } = {},
) {
  const { frameMode = "first_last", onUploadFrame } = overrides
  return render(
    <SegmentSubjectsCastingBar
      {...BASE_PROPS}
      frameMode={frameMode}
      onUploadFrame={onUploadFrame}
    />,
  )
}

describe("SegmentSubjectsCastingBar · 首尾帧槽位上传", () => {
  it("reference 模式不渲染帧槽与上传入口", () => {
    renderBar({ frameMode: "reference", onUploadFrame: vi.fn() })
    expect(screen.queryByLabelText("首尾帧双槽位")).toBeNull()
    expect(screen.queryByRole("button", { name: "上传首帧" })).toBeNull()
    expect(screen.queryByRole("button", { name: "上传尾帧" })).toBeNull()
  })

  it("first_last 模式空槽出现上传按钮，选文件后触发 onUploadFrame('first_frame', file)", () => {
    const onUploadFrame = vi.fn()
    renderBar({ frameMode: "first_last", onUploadFrame })
    expect(screen.getByLabelText("首尾帧双槽位")).toBeDefined()
    fireEvent.click(screen.getByRole("button", { name: "上传首帧" }))
    const file = new File(["x"], "first.png", { type: "image/png" })
    fireEvent.change(screen.getByLabelText("上传首帧"), { target: { files: [file] } })
    expect(onUploadFrame).toHaveBeenCalledWith("first_frame", file)
  })

  it("尾帧槽位上传触发 onUploadFrame('last_frame', file)", () => {
    const onUploadFrame = vi.fn()
    renderBar({ frameMode: "first_last", onUploadFrame })
    const file = new File(["x"], "last.png", { type: "image/png" })
    fireEvent.click(screen.getByRole("button", { name: "上传尾帧" }))
    fireEvent.change(screen.getByLabelText("上传尾帧"), { target: { files: [file] } })
    expect(onUploadFrame).toHaveBeenCalledWith("last_frame", file)
  })

  it("未传 onUploadFrame 时槽位只读展示「未备图」，不出现上传入口", () => {
    renderBar({ frameMode: "first_last" })
    expect(screen.queryByRole("button", { name: "上传首帧" })).toBeNull()
    expect(screen.getByText("First Frame · 未备图")).toBeDefined()
  })
})