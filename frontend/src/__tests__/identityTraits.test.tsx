import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, test, vi } from "vitest"

import { api } from "@/api/actions"
import { IdentityEditorDialog } from "@/components/assets/IdentityEditorDialog"
import { AssetRegistryTabs } from "@/components/assets/AssetRegistryTabs"
import { AssetInspectorDetail } from "@/components/onboarding/novel/AssetInspectorDetail"
import type { AssetListItem, RegistryCharacterTrait, RegistryIdentity, RegistryLook } from "@/types"

/**
 * 人物持久特征（CharacterTrait）工作台契约：
 * 1) 名册详情 / 检查器展示 traits（类别、标签、生命周期、R2 徽章）与 behavior_cn；
 * 2) 新增 / 编辑 / 标定康复 / 删除特征全部走既有 /api/assets/mutate；
 * 3) 保存行为锁写入 prompt_locks.behavior_* 且 fact_status=confirmed；
 * 4) 检查器中特征 / 音色 / 行为锁收敛到「档案与特征」Tab 唯一呈现（R4 零重复）。
 */

const TRAIT: RegistryCharacterTrait = {
  trait_id: "T-01",
  category: "gait_disability",
  label_cn: "左腿微跛拄木拐",
  visual_cue_cn: "左腿发力滞后拖拽、重心压在右手木拐上，步态一深一浅",
  kinematic_en: "limps unevenly dragging stiff left leg, leaning on a wooden cane",
  triggers: ["locomotion", "standing"],
  requires_full_body: true,
  since: { chapter: 1, segment: null },
  clear: null,
  evidence: "他拄着一根木拐，左腿明显拖拽。",
  fact_status: "script",
}

const IDENTITY: RegistryIdentity = {
  entity_id: "ENT-CHR-001",
  base_code: "CHR-001",
  kind: "character",
  canonical_name: "叶飞",
  names: [
    { text: "叶飞", kind: "canonical", source: "script", chapter: 1, evidence: "", confidence: 1, confirmed: true },
  ],
  marks: [],
  traits: [TRAIT],
  prompt_locks: {
    voice: "",
    behavior_cn: "左腿拖拽、重心压在木拐上",
    behavior_en: "limps unevenly dragging stiff left leg",
    fact_status: "confirmed",
  },
}

const LOOK: RegistryLook = {
  uid: "LK-000001",
  entity_id: "ENT-CHR-001",
  look_id: "CHR-001",
  variant_type: "base",
  label: "青衫常服",
  from: { chapter: 1, segment: 1 },
  design_text: "青衫少年",
  variation_text: "",
  era: null,
  status: "active",
}

function makeAsset(): AssetListItem {
  return {
    code: "CHR-001",
    kind: "character",
    name: "叶飞",
    aliases: [],
    purpose: "主角",
    description: "青衫少年",
    first_chapter: 1,
    chapters: [1],
    source: "model",
    state: "ready",
    inherit_from_chapter: null,
    has_image: false,
    has_prompt: true,
    master_prompt: "青衫少年",
  }
}

describe("人物持久特征工作台", () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  test("AssetRegistryTabs 身份详情渲染 traits 类别/生命周期/R2 徽章与行为锁", () => {
    render(
      <AssetRegistryTabs
        project="/p/demo"
        revision={1}
        identities={[IDENTITY]}
        looks={[LOOK]}
        mediaIndex={{}}
        proposals={[]}
        activeTab="identities"
        onTabChange={vi.fn()}
      />,
    )

    expect(screen.getByText("步态残障")).toBeTruthy()
    expect(screen.getByText("左腿微跛拄木拐")).toBeTruthy()
    expect(screen.getByText(/R2 全身/)).toBeTruthy()
    expect(screen.getByText(/左腿拖拽、重心压在木拐上/)).toBeTruthy()
    expect(screen.getByText(/第 1 章/)).toBeTruthy()
  })

  test("AssetInspectorDetail 档案与特征 Tab 唯一呈现持久特征与行为锁", () => {
    render(<AssetInspectorDetail asset={makeAsset()} identities={[IDENTITY]} looks={[LOOK]} />)

    // Radix TabsTrigger 在 mousedown（左键）时激活
    const profileTab = screen.getByRole("tab", { name: "档案与特征" })
    fireEvent.mouseDown(profileTab)
    fireEvent.click(profileTab)

    expect(screen.getByText("角色特征与声音档案")).toBeTruthy()
    // R4：特征 / 行为锁从 Tab1 删除，全仓库检查器内只出现这一份
    expect(screen.getAllByText("左腿微跛拄木拐")).toHaveLength(1)
    // 标签与值分属两个 span（testing-library 只匹配元素直接文本节点），分别断言并各自保持唯一
    expect(screen.getAllByText("行为动作锁：")).toHaveLength(1)
    expect(screen.getAllByText("左腿拖拽、重心压在木拐上")).toHaveLength(1)
    expect(screen.getByText("R2 全身")).toBeTruthy()
    expect(screen.getByText("左腿发力滞后拖拽、重心压在右手木拐上，步态一深一浅")).toBeTruthy()
    expect(screen.getByText("limps unevenly dragging stiff left leg")).toBeTruthy()
  })

  test("新增特征走 add_trait 并自动分配 T-02 编号", async () => {
    const mutateSpy = vi.spyOn(api, "mutateAssets").mockImplementation(async (_project, body) => ({
      revision: body.expected_revision + 1,
      created: [],
      findings: [],
    }))
    render(
      <IdentityEditorDialog
        open
        project="/p/demo"
        revision={3}
        identity={IDENTITY}
        identities={[IDENTITY]}
        onOpenChange={vi.fn()}
        onSaved={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: "新增特征" }))
    fireEvent.change(screen.getByLabelText("特征标签 (label_cn)"), { target: { value: "左撇子" } })
    fireEvent.change(screen.getByLabelText("可视锚 (visual_cue_cn)"), { target: { value: "惯用左手持物" } })
    fireEvent.click(screen.getByRole("button", { name: "保存特征" }))

    await waitFor(() => expect(mutateSpy).toHaveBeenCalledTimes(1))
    expect(mutateSpy.mock.calls[0][1]).toMatchObject({
      expected_revision: 3,
      ops: [
        {
          op: "add_trait",
          entity_id: "ENT-CHR-001",
          trait: {
            trait_id: "T-02",
            category: "gait_disability",
            label_cn: "左撇子",
            fact_status: "confirmed",
            since: { chapter: 1, segment: null },
          },
        },
      ],
    })
  })

  test("编辑特征走 update_trait，标定康复走 clear_trait，删除走 remove_trait", async () => {
    const mutateSpy = vi.spyOn(api, "mutateAssets").mockImplementation(async (_project, body) => ({
      revision: body.expected_revision + 1,
      created: [],
      findings: [],
    }))
    render(
      <IdentityEditorDialog
        open
        project="/p/demo"
        revision={5}
        identity={IDENTITY}
        identities={[IDENTITY]}
        onOpenChange={vi.fn()}
        onSaved={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: "编辑" }))
    fireEvent.change(screen.getByLabelText("特征标签 (label_cn)"), { target: { value: "左腿微跛（已改拄双拐）" } })
    fireEvent.click(screen.getByRole("button", { name: "保存特征" }))

    await waitFor(() => expect(mutateSpy).toHaveBeenCalledTimes(1))
    expect(mutateSpy.mock.calls[0][1]).toMatchObject({
      ops: [
        {
          op: "update_trait",
          entity_id: "ENT-CHR-001",
          trait_id: "T-01",
          label_cn: "左腿微跛（已改拄双拐）",
        },
      ],
    })

    fireEvent.click(screen.getByRole("button", { name: "标定康复" }))
    fireEvent.change(screen.getByLabelText("康复章号"), { target: { value: "15" } })
    fireEvent.click(screen.getByRole("button", { name: "确认康复" }))

    await waitFor(() => expect(mutateSpy).toHaveBeenCalledTimes(2))
    expect(mutateSpy.mock.calls[1][1]).toMatchObject({
      ops: [
        {
          op: "clear_trait",
          entity_id: "ENT-CHR-001",
          trait_id: "T-01",
          clear: { event: "人工标定康复", chapter: 15, segment: null },
        },
      ],
    })

    fireEvent.click(screen.getByRole("button", { name: "删除" }))
    await waitFor(() => expect(mutateSpy).toHaveBeenCalledTimes(3))
    expect(mutateSpy.mock.calls[2][1]).toMatchObject({
      ops: [{ op: "remove_trait", entity_id: "ENT-CHR-001", trait_id: "T-01" }],
    })
  })

  test("保存行为锁写入 prompt_locks.behavior_* 且 fact_status=confirmed", async () => {
    const mutateSpy = vi.spyOn(api, "mutateAssets").mockImplementation(async (_project, body) => ({
      revision: body.expected_revision + 1,
      created: [],
      findings: [],
    }))
    render(
      <IdentityEditorDialog
        open
        project="/p/demo"
        revision={2}
        identity={IDENTITY}
        identities={[IDENTITY]}
        onOpenChange={vi.fn()}
        onSaved={vi.fn()}
      />,
    )

    fireEvent.change(screen.getByLabelText("英文行为锁"), {
      target: { value: "limps unevenly, leaning weight onto a wooden cane" },
    })
    fireEvent.click(screen.getByRole("button", { name: "保存行为锁" }))

    await waitFor(() => expect(mutateSpy).toHaveBeenCalledTimes(1))
    expect(mutateSpy.mock.calls[0][1]).toMatchObject({
      ops: [
        {
          op: "update_identity",
          entity_id: "ENT-CHR-001",
          patch: {
            prompt_locks: {
              behavior_cn: "左腿拖拽、重心压在木拐上",
              behavior_en: "limps unevenly, leaning weight onto a wooden cane",
              fact_status: "confirmed",
            },
          },
        },
      ],
    })
  })
})
