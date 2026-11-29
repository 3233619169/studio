import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { describe, expect, test, vi } from "vitest"

import { api } from "@/api/actions"
import { AssetInspectorDetail } from "@/components/onboarding/novel/AssetInspectorDetail"
import {
  assetViewRolesForKind,
  OPTIONAL_VIEW_ROLES_BY_KIND,
  PRIMARY_VIEW_ROLES_BY_KIND,
  UPSTREAM_SHEET_ROLES_BY_KIND,
} from "@/lib/novelFlow"
import type { AssetListItem, AssetMediaItemResponse, RegistryIdentity, RegistryLook } from "@/types"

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

function makeIdentity(): RegistryIdentity {
  return {
    entity_id: "ENT-CHR-001",
    base_code: "CHR-001",
    kind: "character",
    canonical_name: "叶飞",
    names: [],
    marks: [],
  }
}

function makeLook(overrides: Partial<RegistryLook> = {}): RegistryLook {
  return {
    uid: "LK-1",
    entity_id: "ENT-CHR-001",
    look_id: "CHR-001",
    variant_type: "base",
    label: "常服",
    from: { chapter: 1, segment: 1 },
    design_text: "青衫少年",
    variation_text: "",
    era: null,
    status: "active",
    ...overrides,
  }
}

function makeMedia(overrides: Partial<AssetMediaItemResponse> = {}): AssetMediaItemResponse {
  return {
    look_uid: "LK-1",
    role: "appearance",
    media_id: "MED-1",
    object_id: "OBJ-1",
    version: 1,
    sha256: "a".repeat(64),
    file: "assets/objects/appearance.png",
    status: "approved",
    integrity: "ok",
    video_ready: false,
    ...overrides,
  }
}

describe("AssetInspectorDetail 动作入口", () => {
  test("未传回调时保持只读：不渲染生成 / 上传入口", () => {
    render(<AssetInspectorDetail asset={makeAsset()} />)

    expect(screen.queryByRole("button", { name: /AI 生成|重新生成/ })).toBeNull()
    expect(screen.queryByRole("button", { name: "上传" })).toBeNull()
    expect(screen.queryByRole("group", { name: "Look 状态/换装" })).toBeNull()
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

  test("切换背面视角后上传写入精确 target_role / target_look_uid / target_prompt", () => {
    const identity: RegistryIdentity = {
      entity_id: "ENT-CHR-001", base_code: "CHR-001", kind: "character", canonical_name: "叶飞", names: [], marks: [],
    }
    const look: RegistryLook = {
      uid: "LK-1", entity_id: "ENT-CHR-001", look_id: "CHR-001", variant_type: "base", label: "青衫常服",
      from: { chapter: 1, segment: 1 }, design_text: "青衫少年", variation_text: "", era: null, status: "active",
    }
    const onReplaceImage = vi.fn()
    render(
      <AssetInspectorDetail
        asset={makeAsset({ has_prompt: false, master_prompt: "", view_prompts: { appearance: "hero", back: "back prompt" } })}
        identities={[identity]}
        looks={[look]}
        onReplaceImage={onReplaceImage}
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: /背面/ }))
    const file = new File(["x"], "back.png", { type: "image/png" })
    fireEvent.change(screen.getByLabelText("选择 叶飞 的替换图文件"), { target: { files: [file] } })

    expect(onReplaceImage).toHaveBeenCalledWith(expect.objectContaining({
      code: "CHR-001",
      target_role: "back",
      target_look_uid: "LK-1",
      target_prompt: "back prompt",
    }), file)
  })

  test("背面视角待审媒体可就地通过审图", async () => {
    const review = vi.spyOn(api, "reviewAssetMedia").mockResolvedValue({} as AssetMediaItemResponse)
    const identity: RegistryIdentity = {
      entity_id: "ENT-CHR-001", base_code: "CHR-001", kind: "character", canonical_name: "叶飞", names: [], marks: [],
    }
    const look: RegistryLook = {
      uid: "LK-1", entity_id: "ENT-CHR-001", look_id: "CHR-001", variant_type: "base", label: "青衫常服",
      from: { chapter: 1, segment: 1 }, design_text: "青衫少年", variation_text: "", era: null, status: "active",
    }
    const entry: AssetMediaItemResponse = {
      look_uid: "LK-1", role: "back", media_id: "MED-BACK", object_id: "OBJ-BACK", version: 1,
      sha256: "b".repeat(64), file: "assets/objects/back.png", status: "needs_review", integrity: "ok", video_ready: false,
    }
    const onSaved = vi.fn()
    render(
      <AssetInspectorDetail
        asset={makeAsset({ view_prompts: { appearance: "hero", back: "back prompt" } })}
        identities={[identity]}
        looks={[look]}
        project="/p/demo"
        mediaIndex={{ "LK-1": { back: [entry] } }}
        onSaved={onSaved}
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: /背面/ }))
    fireEvent.click(screen.getByRole("button", { name: "通过审图" }))

    await waitFor(() => expect(review).toHaveBeenCalledWith("/p/demo", expect.objectContaining({
      lookUid: "LK-1",
      mediaId: "MED-BACK",
      role: "back",
      decision: "approve",
      expectedSha256: "b".repeat(64),
    })))
    expect(onSaved).toHaveBeenCalled()
  })

  test("角色黄金三槽平铺，特殊侧颜与上游母板默认折叠", () => {
    expect(PRIMARY_VIEW_ROLES_BY_KIND).toEqual({
      character: ["appearance", "full_body_proportion", "back"],
      scene: ["location", "location_reverse"],
      prop: ["prop_form"],
      group: ["crowd_uniform"],
    })
    expect(OPTIONAL_VIEW_ROLES_BY_KIND).toEqual({
      character: ["side"],
      scene: [],
      prop: [],
      group: [],
    })
    expect(UPSTREAM_SHEET_ROLES_BY_KIND).toEqual({
      character: ["master_sheet"],
      scene: ["master_sheet"],
      prop: ["master_sheet"],
      group: ["master_sheet"],
    })
    expect(assetViewRolesForKind("character")).toEqual([
      "appearance",
      "full_body_proportion",
      "back",
      "side",
    ])

    render(
      <AssetInspectorDetail
        asset={makeAsset()}
        identities={[makeIdentity()]}
        looks={[makeLook()]}
      />,
    )

    const primaryGroup = screen.getByRole("group", { name: "生图视角" })
    expect(within(primaryGroup).getAllByRole("button")).toHaveLength(3)
    expect(within(primaryGroup).getByRole("button", { name: /母图 · 半身锁脸/ })).toBeTruthy()
    expect(within(primaryGroup).getByRole("button", { name: /^全身正面/ })).toBeTruthy()
    expect(within(primaryGroup).getByRole("button", { name: /^全身背面/ })).toBeTruthy()
    expect(screen.queryByRole("button", { name: /3\/4 侧颜|状态\/战损视图/ })).toBeNull()

    const summary = screen.getByText("特殊侧颜与上游母板（按需展开）")
    const details = summary.closest("details") as HTMLDetailsElement
    expect(details).not.toHaveAttribute("open")
    expect(within(details).getByText("特征侧颜 · 仅单侧刀疤/独眼罩/异色瞳/单侧发饰等非对称特征开启")).toBeTruthy()
    expect(within(details).getByText(/上游设定母板 · 非 QA · 不投视频 · 仅作外部出图拆图底板/)).toBeTruthy()
    expect(within(primaryGroup).queryByRole("button", { name: /特征侧颜/ })).toBeNull()
    expect(within(primaryGroup).queryByRole("button", { name: /上游设定母板/ })).toBeNull()
  })

  test("Tab1 顶部 Look 可切换，子造型独立提示词优先且继承基线追加变化限定", () => {
    const base = makeLook({
      label: "常服",
      view_prompts: { appearance: "常服半身", back: "常服背面" },
    })
    const damaged = makeLook({
      uid: "LK-2",
      look_id: "CHR-001-S1",
      variant_type: "state",
      label: "战损",
      parent_uid: "LK-1",
      variation_text: "袖口撕裂带血",
      view_prompts: { appearance: "战损半身", full_body_proportion: "战损全身独立稿" },
    })
    const outfit = makeLook({
      uid: "LK-3",
      look_id: "CHR-001-O1",
      variant_type: "outfit",
      label: "换装A",
      parent_uid: "LK-1",
      design_text: "白袍金纹",
      view_prompts: { appearance: "换装A半身" },
    })
    render(
      <AssetInspectorDetail
        asset={makeAsset({
          view_prompts: { appearance: "资产半身基线", back: "资产背面基线" },
        })}
        project="/p/demo"
        identities={[makeIdentity()]}
        looks={[base, damaged, outfit]}
        onSaved={vi.fn()}
      />,
    )

    const lookGroup = screen.getByRole("group", { name: "Look 状态/换装" })
    const heading = screen.getByRole("heading", { name: "生图提示词" })
    expect(lookGroup.compareDocumentPosition(heading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    const textarea = screen.getByLabelText("叶飞 的母图提示词") as HTMLTextAreaElement
    expect(textarea.value).toBe("常服半身")

    fireEvent.click(within(lookGroup).getByRole("button", { name: "战损" }))
    expect(textarea.value).toBe("战损半身")
    fireEvent.click(screen.getByRole("button", { name: /^全身正面/ }))
    expect(textarea.value).toBe("战损全身独立稿")

    fireEvent.click(screen.getByRole("button", { name: /^全身背面/ }))
    expect(textarea.value).toContain("资产背面基线")
    expect(textarea.value).toContain("【当前造型：战损 / 袖口撕裂带血】")
    expect(textarea.value).not.toContain("常服背面")

    fireEvent.click(within(lookGroup).getByRole("button", { name: "换装A" }))
    expect(textarea.value).toContain("资产背面基线")
    expect(textarea.value).toContain("【当前造型：换装A / 白袍金纹】")

    fireEvent.click(within(lookGroup).getByRole("button", { name: "[+ 新增状态/换装]" }))
    expect(screen.getByRole("dialog")).toBeTruthy()
  })

  test("当前 Look 至少两张真实单图时渲染零算力像素拼图 QA 区", () => {
    render(
      <AssetInspectorDetail
        asset={makeAsset()}
        identities={[makeIdentity()]}
        looks={[makeLook()]}
        mediaIndex={{
          "LK-1": {
            appearance: [makeMedia()],
            full_body_proportion: [makeMedia({
              role: "full_body_proportion",
              media_id: "MED-FULL",
              file: "assets/objects/full-body.png",
            })],
          },
        }}
      />,
    )

    const summary = screen.getByText("真实像素一致性拼图（零算力 QA）")
    const details = summary.closest("details") as HTMLDetailsElement
    fireEvent.click(summary)
    expect(within(details).getAllByRole("img")).toHaveLength(2)
    expect(within(details).getByRole("img", { name: "母图 · 半身锁脸 真实像素缩略图" })).toBeTruthy()
    expect(within(details).getByRole("img", { name: "全身正面 真实像素缩略图" })).toBeTruthy()
    expect(within(details).getByRole("button", { name: "导出拼图 PNG" })).toBeEnabled()
  })

  test("背面缺少全身正面时禁用 AI 串联生成但上传保持可用", () => {
    const identity = makeIdentity()
    const look = makeLook()
    const onGenerate = vi.fn()
    const props = {
      asset: makeAsset({ view_prompts: { appearance: "半身母图", back: "背面提示词" } }),
      identities: [identity],
      looks: [look],
      onGenerate,
      onReplaceImage: vi.fn(),
    }
    const view = render(<AssetInspectorDetail {...props} />)

    fireEvent.click(screen.getByRole("button", { name: /全身背面/ }))
    expect(screen.getByText("需先有「全身正面」，才能与半身母图串联生成背面（外部手工图生图可直接上传）")).toBeTruthy()
    expect(screen.getByRole("button", { name: "AI 生成" })).toBeDisabled()
    expect(screen.getByRole("button", { name: "上传" })).toBeEnabled()

    view.rerender(
      <AssetInspectorDetail
        {...props}
        mediaIndex={{
          "LK-1": {
            full_body_proportion: [makeMedia({
              role: "full_body_proportion",
              media_id: "MED-FULL-ONLY",
              file: "assets/objects/full-body-only.png",
              status: "needs_review",
            })],
          },
        }}
      />,
    )
    expect(screen.getByText("需先有「半身母图」，才能与全身正面串联生成背面（外部手工图生图可直接上传）")).toBeTruthy()
    expect(screen.getByRole("button", { name: "AI 生成" })).toBeDisabled()

    view.rerender(
      <AssetInspectorDetail
        {...props}
        mediaIndex={{
          "LK-1": {
            appearance: [makeMedia()],
            full_body_proportion: [makeMedia({
              role: "full_body_proportion",
              media_id: "MED-FULL",
              file: "assets/objects/full-body.png",
              status: "needs_review",
            })],
          },
        }}
      />,
    )
    expect(screen.queryByText("需先有「全身正面」，才能与半身母图串联生成背面（外部手工图生图可直接上传）")).toBeNull()
    expect(screen.getByRole("button", { name: "AI 生成" })).toBeEnabled()
    expect(screen.getByRole("img", { name: "半身母图参考缩略图" })).toBeTruthy()
    expect(screen.getByRole("img", { name: "全身正面参考缩略图" })).toBeTruthy()
    expect(screen.getByRole("link", { name: "下载半身母图参考" })).toBeTruthy()
    expect(screen.getByRole("link", { name: "下载全身正面参考" })).toBeTruthy()
  })
})
