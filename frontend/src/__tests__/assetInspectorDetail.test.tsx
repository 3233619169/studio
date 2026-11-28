import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, test, vi } from "vitest"

import { AssetInspectorDetail } from "@/components/onboarding/novel/AssetInspectorDetail"
import type { AssetListItem, RegistryIdentity, RegistryLook } from "@/types"

/**
 * 资产详情（Inspector）契约：
 * 1) 不传回调时保持只读——生成/上传按钮都不渲染；
 * 2) 无图给「AI 生成」，有图给「重新生成」，都回调 onGenerate；
 * 3) 上传走隐藏 input，把文件与资产一起交给 onReplaceImage；
 * 4) 档案（资产 ID / 引用章节）默认折叠，不抢创作区。
 */

function makeAsset(overrides: Partial<AssetListItem> = {}): AssetListItem {
  return {
    code: "CHR-001",
    kind: "character",
    name: "叶飞",
    aliases: [],
    purpose: "主角",
    description: "青衫少年",
    first_chapter: 1,
    chapters: [2],
    source: "model",
    state: "pending",
    inherit_from_chapter: null,
    has_image: false,
    has_prompt: true,
    master_prompt: "青衫少年，背负断剑",
    ...overrides,
  }
}

describe("AssetInspectorDetail 动作入口", () => {
  test("未传回调时保持只读：不渲染生成 / 上传入口", () => {
    render(<AssetInspectorDetail asset={makeAsset()} />)

    expect(screen.queryByRole("button", { name: /AI 生成|重新生成/ })).toBeNull()
    expect(screen.queryByRole("button", { name: "上传" })).toBeNull()
    expect(screen.getByText("待生成")).toBeTruthy()
    expect(screen.getByText("CHR-001")).toBeTruthy()

    const refsTab = screen.getByRole("tab", { name: "版本与引用" })
    fireEvent.mouseDown(refsTab)
    fireEvent.click(refsTab)
    expect(screen.getByText("身份主键")).toBeTruthy()
  })

  test("无图给「AI 生成」，有图给「重新生成」，都回调 onGenerate", () => {
    const onGenerate = vi.fn()
    const { rerender } = render(
      <AssetInspectorDetail asset={makeAsset()} onGenerate={onGenerate} />,
    )

    fireEvent.click(screen.getByRole("button", { name: "AI 生成" }))
    expect(onGenerate).toHaveBeenCalledTimes(1)
    expect(onGenerate).toHaveBeenCalledWith(expect.objectContaining({ code: "CHR-001" }))

    rerender(
      <AssetInspectorDetail
        asset={makeAsset({ has_image: true, image_url: "/assets/ref/CHR-001.png" })}
        onGenerate={onGenerate}
      />,
    )
    fireEvent.click(screen.getByRole("button", { name: "重新生成" }))
    expect(onGenerate).toHaveBeenCalledTimes(2)
  })

  test("上传走隐藏 input，把文件与资产一起交给 onReplaceImage", () => {
    const onReplaceImage = vi.fn()
    render(<AssetInspectorDetail asset={makeAsset()} onReplaceImage={onReplaceImage} />)

    const input = screen.getByLabelText("选择 叶飞 的替换图文件") as HTMLInputElement
    const file = new File(["x"], "look.png", { type: "image/png" })
    fireEvent.change(input, { target: { files: [file] } })

    expect(onReplaceImage).toHaveBeenCalledWith(expect.objectContaining({ code: "CHR-001" }), file)
  })

  test("造型与多视图在检查器内管理，关联分镜段可直达", () => {
    const identity: RegistryIdentity = {
      entity_id: "ENT-CHR-001", base_code: "CHR-001", kind: "character", canonical_name: "叶飞",
      names: [{ text: "叶飞", kind: "canonical", chapter: 1 }], marks: [],
    }
    const look: RegistryLook = {
      uid: "LK-1", entity_id: "ENT-CHR-001", look_id: "CHR-001", variant_type: "base", label: "青衫常服",
      from: { chapter: 1, segment: 1 }, design_text: "青衫少年", variation_text: "", era: null, status: "active",
    }
    const onJumpSegment = vi.fn()
    render(
      <AssetInspectorDetail
        asset={makeAsset()}
        project="/p/demo"
        identities={[identity]}
        looks={[look]}
        onSaved={vi.fn()}
        onJumpSegment={onJumpSegment}
        storyboardSegments={[{ segment_id: 3, chapter: 1, duration_label: "10s", duration_sec: 10, shot_count: 1, full_prompt: "", ref_images: [{ slot: "Image1", code: "CHR-001", name: "叶飞" }] }]}
      />,
    )
    const refsTab = screen.getByRole("tab", { name: "版本与引用" })
    fireEvent.mouseDown(refsTab)
    fireEvent.click(refsTab)
    fireEvent.click(screen.getByRole("button", { name: "段 3" }))
    expect(onJumpSegment).toHaveBeenCalledWith(3)
    expect(screen.getByText("青衫常服")).toBeTruthy()
    expect(screen.getByRole("button", { name: "新增造型" })).toBeEnabled()
  })
})
