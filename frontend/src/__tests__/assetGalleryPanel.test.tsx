import * as React from "react"
import { fireEvent, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { beforeEach, describe, expect, test, vi } from "vitest"

import { AssetGalleryPanel } from "@/components/onboarding/novel/AssetGalleryPanel"
import type { AssetListItem, RegistryIdentity, RegistryLook, RegistryProposal } from "@/types"

const ITEM: AssetListItem = {
  code: "CHR-001", kind: "character", name: "叶飞", aliases: ["小叶子"], purpose: "主角", description: "青衫少年，背负断剑",
  first_chapter: 1, chapters: [2], source: "model", state: "pending", inherit_from_chapter: null,
  has_image: false, has_prompt: true, master_prompt: "青衫少年，背负断剑",
}
const READY_ITEM: AssetListItem = { ...ITEM, code: "SCN-001", kind: "scene", name: "紫竹林", has_image: true, image_url: "/assets/ref/SCN-001.png" }
const IDENTITY: RegistryIdentity = { entity_id: "ENT-CHR-001", base_code: "CHR-001", kind: "character", canonical_name: "叶飞", names: [{ text: "叶飞", kind: "canonical", chapter: 1 }] }
const LOOK_BASE: RegistryLook = { uid: "LK-000001", entity_id: "ENT-CHR-001", look_id: "CHR-001", variant_type: "base", label: "青衫常服", from: { chapter: 1, segment: 1 }, design_text: "青衫少年", variation_text: "", era: null, status: "active" }
const PROPOSAL: RegistryProposal = { proposal_id: "PROP-1", proposal_key: "PK-1", kind: "new_look", status: "proposed", payload: { label: "白裙夜行", variant_type: "outfit" }, evidence: "第2章换装", confidence: 0.9, group_id: "G-1", created_at: "2026-11-26T00:00:00Z" }

function renderPanel(overrides: Partial<React.ComponentProps<typeof AssetGalleryPanel>> = {}) {
  const onSelectAsset = vi.fn()
  const onStartStoryboard = vi.fn()
  render(<AssetGalleryPanel project="/p/demo" ep={2} items={[ITEM]} revision={1} identities={[IDENTITY]} looks={[LOOK_BASE]} proposals={[PROPOSAL]} onSelectAsset={onSelectAsset} onStartStoryboard={onStartStoryboard} {...overrides} />)
  return { onSelectAsset, onStartStoryboard }
}

describe("AssetGalleryPanel 统一资产工作台", () => {
  beforeEach(() => { sessionStorage.clear(); localStorage.clear() })

  test("无图卡只展示编号、类别与引用数，操作收敛到检查器", () => {
    renderPanel()
    expect(screen.getAllByText("CHR-001").length).toBeGreaterThan(0)
    expect(screen.getByText("待生成")).toBeTruthy()
    expect(screen.getByText("引用 0 处 · 1 造型")).toBeTruthy()
    expect(screen.queryByRole("button", { name: "AI 生成" })).toBeNull()
    expect(screen.queryByRole("button", { name: "上传" })).toBeNull()
    expect(screen.getByRole("button", { name: "批量生图 (1)" })).toBeTruthy()
    expect(screen.queryByText("剧本管理")).toBeNull()
    expect(screen.queryByRole("button", { name: "切换章节" })).toBeNull()
  })

  test("选择资产只通知父级统一检查器", () => {
    const { onSelectAsset } = renderPanel({ items: [{ ...ITEM, prompt_baseline: true }] })
    fireEvent.click(screen.getByRole("button", { name: "查看资产 叶飞" }))
    expect(onSelectAsset).toHaveBeenCalledWith(expect.objectContaining({ code: "CHR-001" }))
    expect(screen.queryByRole("button", { name: "关闭资产详情" })).toBeNull()
  })

  test("选择资产显示描边、勾选标记与无障碍选中状态，卡面不再展示提示词状态", async () => {
    const user = userEvent.setup()
    const secondItem = { ...ITEM, code: "CHR-002", name: "柳依依", has_prompt: false }
    renderPanel({ items: [ITEM, secondItem] })

    const firstCard = screen.getByRole("button", { name: "查看资产 叶飞" })
    const secondCard = screen.getByRole("button", { name: "查看资产 柳依依" })
    expect(firstCard).toHaveAttribute("aria-pressed", "false")
    expect(screen.queryByText("提示词就绪")).toBeNull()
    expect(screen.queryByText("待填提示词")).toBeNull()

    await user.click(secondCard)

    expect(secondCard).toHaveAttribute("aria-pressed", "true")
    expect(secondCard).toHaveAttribute("data-selected", "true")
    expect(secondCard.className).toContain("ring-cta/50")
    expect(within(secondCard).getByLabelText("已选中")).toBeTruthy()
    expect(firstCard).toHaveAttribute("aria-pressed", "false")
  })

  test("分类筛选与网格选择共用同一资产详情入口", async () => {
    const user = userEvent.setup()
    const { onSelectAsset } = renderPanel({ items: [ITEM, READY_ITEM] })
    await user.click(screen.getByRole("button", { name: /场景/ }))
    expect(screen.queryByRole("button", { name: "查看资产 叶飞" })).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: "查看资产 紫竹林" }))
    expect(onSelectAsset).toHaveBeenCalledWith(expect.objectContaining({ code: "SCN-001" }))
  })

  test("去重检查从工具条图标打开队列抽屉", async () => {
    const user = userEvent.setup()
    renderPanel()
    await user.click(screen.getByRole("button", { name: "去重检查" }))
    expect(screen.getByRole("dialog")).toBeTruthy()
    expect(screen.getByText("待审提案")).toBeTruthy()
    expect(screen.getByText("白裙夜行")).toBeTruthy()
  })

  test("批量生图按钮随缺图状态变化，付费弹窗跟随语义表面", async () => {
    const user = userEvent.setup()
    const { rerender } = render(<AssetGalleryPanel project="/p/demo" ep={2} items={[ITEM]} />)
    await user.click(screen.getByRole("button", { name: "批量生图 (1)" }))
    const dialog = screen.getByRole("dialog")
    expect(dialog).toHaveClass("bg-card")
    expect(dialog.className).not.toMatch(/asset-studio|surface/)
    fireEvent.click(screen.getByRole("button", { name: "取消" }))
    rerender(<AssetGalleryPanel project="/p/demo" ep={2} items={[READY_ITEM]} />)
    expect(screen.getByRole("button", { name: "批量生图 (0)" })).toBeDisabled()
  })

  test("引用数与造型数来自已加载分镜和 v2 名册", () => {
    renderPanel({
      storyboardSegments: [{ segment_id: 1, chapter: 2, duration_label: "10s", duration_sec: 10, shot_count: 1, full_prompt: "", ref_images: [{ slot: "Image1", code: "CHR-001", name: "叶飞" }] }],
    })
    expect(screen.getByText("引用 1 处 · 1 造型")).toBeTruthy()
  })

  test("外部 mediaActions 的生成态只反映为卡片状态点", () => {
    const handleGenerateSingle = vi.fn()
    const handleUploadImage = vi.fn()
    const { container, rerender } = render(<AssetGalleryPanel project="/p/demo" ep={2} items={[ITEM]} mediaActions={{ generatingCode: null, handleGenerateSingle, handleUploadImage }} />)
    expect(screen.queryByRole("button", { name: "AI 生成" })).toBeNull()
    rerender(<AssetGalleryPanel project="/p/demo" ep={2} items={[ITEM]} mediaActions={{ generatingCode: "CHR-001", handleGenerateSingle, handleUploadImage }} />)
    expect(container.querySelector('[data-asset-code="CHR-001"] .bg-info')).toBeTruthy()
  })
})
