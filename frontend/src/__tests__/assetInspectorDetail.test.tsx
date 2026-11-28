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

  test("默认 Tab 展示更新时间、音色、持久特征与 R2 全身徽章", () => {
    const identity: RegistryIdentity = {
      entity_id: "ENT-CHR-001",
      base_code: "CHR-001",
      kind: "character",
      canonical_name: "叶飞",
      names: [],
      updated_at: "2099-01-01T00:00:00Z",
      prompt_locks: {
        voice: "Voice: low and clear; measured pace.",
        behavior_cn: "左肩微塌",
        behavior_en: "left shoulder droops",
      },
      traits: [{
        trait_id: "T-01",
        category: "posture_body",
        label_cn: "左肩微塌",
        visual_cue_cn: "左肩低于右肩",
        kinematic_en: "left shoulder droops",
        triggers: ["always"],
        requires_full_body: true,
        since: { chapter: 1, segment: 1 },
        evidence: "原著",
        fact_status: "confirmed",
      }],
    }
    render(<AssetInspectorDetail asset={makeAsset()} identities={[identity]} />)

    expect(screen.getByText("上次更新：刚刚")).toBeTruthy()
    expect(screen.getByText(/Voice: low and clear/)).toBeTruthy()
    expect(screen.getAllByText("左肩微塌").length).toBeGreaterThan(0)
    expect(screen.getByText("R2 全身")).toBeTruthy()
    expect(screen.getAllByText("left shoulder droops").length).toBeGreaterThan(0)
  })

  test("切换资产或刷新 master_prompt 时同步 textarea 草稿", () => {
    const { rerender } = render(<AssetInspectorDetail asset={makeAsset({ master_prompt: "第一版母图" })} />)
    const textarea = screen.getByLabelText("叶飞 的母图提示词") as HTMLTextAreaElement
    fireEvent.change(textarea, { target: { value: "未保存草稿" } })
    expect(textarea.value).toBe("未保存草稿")

    rerender(<AssetInspectorDetail asset={makeAsset({ master_prompt: "第二版母图" })} />)
    expect(textarea.value).toBe("第二版母图")

    rerender(<AssetInspectorDetail asset={makeAsset({ code: "CHR-002", name: "张超", master_prompt: "张超母图" })} />)
    expect((screen.getByLabelText("张超 的母图提示词") as HTMLTextAreaElement).value).toBe("张超母图")
  })
})
