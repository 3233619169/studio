import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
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
 * 资产检查器契约（C-INSPECTOR-TABS@1 / C-LIGHTBOX-PAYLOAD@1 / C-MEDIA-SELECTION@1 / C-API-REVIEW-REMOVAL@1）：
 * 1) 不传回调时保持只读——生成 / 上传替换 / 造型上下文条都不渲染，审图入口零残留；
 * 2) 5 区布局 + 三段 Tab（提示词 / 档案与特征 / 版本与引用）：造型上下文条与特征区块唯一呈现；
 * 3) 草稿保护（R6）：切视角保留未保存草稿、轮询刷新不覆盖 dirty，生成前先自动保存、失败中止生图；
 * 4) 版本栈「设为主图」走 api.setAssetHero；放大预览 onLightbox 收到当前视角 { url, name, subtitle }；
 * 5) 上传即自动生效：拖拽图片到视口直接触发 onReplaceImage，无任何 needs_review 卡点。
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

function openTab(tabName: string | RegExp) {
  const tab = screen.getByRole("tab", { name: tabName })
  // Radix TabsTrigger 在 mousedown（左键）时激活
  fireEvent.mouseDown(tab)
  fireEvent.click(tab)
}

describe("AssetInspectorDetail 动作入口", () => {
  test("未传回调时保持只读：不渲染生成 / 上传替换入口与造型上下文条", () => {
    render(<AssetInspectorDetail asset={makeAsset()} />)

    expect(screen.queryByRole("button", { name: /AI 生成|重新生成/ })).toBeNull()
    expect(screen.queryByRole("button", { name: "上传替换" })).toBeNull()
    expect(screen.queryByRole("group", { name: "造型 / 状态" })).toBeNull()
    // 审图流程整体删除：任何状态下都不再有审图按钮
    expect(screen.queryByRole("button", { name: "审图" })).toBeNull()
    expect(screen.getByText("待生成")).toBeTruthy()
    expect(screen.getByText("CHR-001")).toBeTruthy()

    openTab(/版本与引用/)
    expect(screen.getByText("当前造型尚未生成或上传图片")).toBeTruthy()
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

  test("拖拽图片到预览视口直接触发 onReplaceImage 上传替换", () => {
    const onReplaceImage = vi.fn()
    render(<AssetInspectorDetail asset={makeAsset()} onReplaceImage={onReplaceImage} />)

    const file = new File(["x"], "drop.png", { type: "image/png" })
    fireEvent.drop(screen.getByText("待生成"), { dataTransfer: { files: [file] } })

    expect(onReplaceImage).toHaveBeenCalledTimes(1)
    expect(onReplaceImage).toHaveBeenCalledWith(
      expect.objectContaining({ code: "CHR-001", target_role: "appearance" }),
      file,
    )
  })

  test("三段 Tab 渲染且区块唯一呈现：造型上下文条唯一、档案区块唯一", () => {
    render(
      <AssetInspectorDetail
        asset={makeAsset()}
        identities={[makeIdentity()]}
        looks={[makeLook()]}
        project="/p/demo"
        onSaved={vi.fn()}
      />,
    )

    expect(screen.getByRole("tab", { name: "提示词" })).toBeTruthy()
    expect(screen.getByRole("tab", { name: "档案与特征" })).toBeTruthy()
    expect(screen.getByRole("tab", { name: /版本与引用/ })).toBeTruthy()

    // 造型选择收敛到区 1 唯一一份（R4：删除 Tab1 / Tab2 重复 Look 选择器）
    expect(screen.getAllByRole("group", { name: "造型 / 状态" })).toHaveLength(1)
    expect(screen.getAllByRole("button", { name: "+ 新增造型" })).toHaveLength(1)

    openTab("档案与特征")
    // 特征 / 音色 / 行为锁收敛到「档案与特征」唯一呈现（R4：删除 Tab1 重复区块）
    expect(screen.getAllByText("基础设定")).toHaveLength(1)
    expect(screen.getAllByText("角色特征与声音档案")).toHaveLength(1)
  })

  test("档案与特征 Tab 展示更新时间、音色、持久特征与 R2 全身徽章", () => {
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

    expect(screen.getByText("更新于 刚刚")).toBeTruthy()

    openTab("档案与特征")
    expect(screen.getByText(/Voice: low and clear/)).toBeTruthy()
    expect(screen.getAllByText("左肩微塌").length).toBeGreaterThan(0)
    expect(screen.getByText("R2 全身")).toBeTruthy()
    expect(screen.getAllByText("left shoulder droops").length).toBeGreaterThan(0)
  })

  test("dirty 草稿不随 master_prompt 刷新被覆盖，切资产才回填新提示词", () => {
    const { rerender } = render(<AssetInspectorDetail asset={makeAsset({ master_prompt: "第一版母图" })} />)
    const textarea = screen.getByLabelText("叶飞 的母图提示词") as HTMLTextAreaElement
    fireEvent.change(textarea, { target: { value: "未保存草稿" } })
    expect(textarea.value).toBe("未保存草稿")

    rerender(<AssetInspectorDetail asset={makeAsset({ master_prompt: "第二版母图" })} />)
    // R6：后端轮询刷新 initialPrompt 不静默覆盖用户正在编辑的草稿
    expect(textarea.value).toBe("未保存草稿")

    rerender(<AssetInspectorDetail asset={makeAsset({ code: "CHR-002", name: "张超", master_prompt: "张超母图" })} />)
    expect((screen.getByLabelText("张超 的母图提示词") as HTMLTextAreaElement).value).toBe("张超母图")
  })

  test("切视角保留未保存草稿，生成前先自动保存脏草稿再回调 onGenerate", async () => {
    const updatePrompt = vi.spyOn(api, "updateAssetPrompt").mockResolvedValue({ ok: true } as never)
    const onGenerate = vi.fn()
    render(
      <AssetInspectorDetail
        asset={makeAsset({ view_prompts: { appearance: "基线提示", back: "背面提示" } })}
        identities={[makeIdentity()]}
        looks={[makeLook()]}
        project="/p/demo"
        onGenerate={onGenerate}
        onSaved={vi.fn()}
      />,
    )

    const textarea = screen.getByLabelText("叶飞 的母图提示词") as HTMLTextAreaElement
    expect(textarea.value).toBe("基线提示")
    fireEvent.change(textarea, { target: { value: "手工改过的提示" } })

    fireEvent.click(screen.getByRole("button", { name: /^全身正面/ }))
    expect((screen.getByLabelText("叶飞 的母图提示词") as HTMLTextAreaElement).value).not.toBe("手工改过的提示")

    // 切回原视角：草稿缓存回填，未保存修改不丢
    fireEvent.click(screen.getByRole("button", { name: /^半身母图/ }))
    expect((screen.getByLabelText("叶飞 的母图提示词") as HTMLTextAreaElement).value).toBe("手工改过的提示")
    expect(screen.getByText(/将自动保存修改并生成/)).toBeTruthy()

    fireEvent.click(screen.getByRole("button", { name: "AI 生成" }))
    await waitFor(() =>
      expect(updatePrompt).toHaveBeenCalledWith(expect.objectContaining({
        project: "/p/demo",
        code: "CHR-001",
        role: "appearance",
        look_uid: "LK-1",
        prompt: "手工改过的提示",
      })),
    )
    await waitFor(() => expect(onGenerate).toHaveBeenCalledTimes(1))
    expect(onGenerate).toHaveBeenCalledWith(expect.objectContaining({
      target_role: "appearance",
      target_prompt: "手工改过的提示",
    }))
  })

  test("生成前保存脏草稿失败时中止生图，绝不拿未保存提示词付费", async () => {
    const updatePrompt = vi.spyOn(api, "updateAssetPrompt").mockRejectedValue(new Error("保存失败"))
    const onGenerate = vi.fn()
    render(
      <AssetInspectorDetail
        asset={makeAsset({ view_prompts: { appearance: "基线提示" } })}
        identities={[makeIdentity()]}
        looks={[makeLook()]}
        project="/p/demo"
        onGenerate={onGenerate}
        onSaved={vi.fn()}
      />,
    )

    fireEvent.change(screen.getByLabelText("叶飞 的母图提示词"), { target: { value: "未保存草稿" } })
    fireEvent.click(screen.getByRole("button", { name: "AI 生成" }))

    await waitFor(() => expect(updatePrompt).toHaveBeenCalledTimes(1))
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0))
    })
    expect(onGenerate).not.toHaveBeenCalled()
  })

  test("版本栈对非主图条目提供「设为主图」，点击走 api.setAssetHero", async () => {
    const setHero = vi.spyOn(api, "setAssetHero").mockResolvedValue({} as AssetMediaItemResponse)
    const onSaved = vi.fn()
    render(
      <AssetInspectorDetail
        asset={makeAsset()}
        identities={[makeIdentity()]}
        looks={[makeLook()]}
        project="/p/demo"
        mediaIndex={{
          "LK-1": {
            appearance: [
              makeMedia({ version: 1, created_at: "2099-01-01T00:00:00Z" }),
              makeMedia({ version: 2, media_id: "MED-2", is_hero: true, created_at: "2099-01-01T01:00:00Z" }),
            ],
          },
        }}
        onSaved={onSaved}
      />,
    )

    openTab(/版本与引用/)
    expect(screen.getByText("当前主图")).toBeTruthy()

    fireEvent.click(screen.getByRole("button", { name: "设为主图" }))
    await waitFor(() =>
      expect(setHero).toHaveBeenCalledWith("/p/demo", { lookUid: "LK-1", mediaId: "MED-1" }),
    )
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
  })

  test("点击预览视口触发 onLightbox，负载为当前视角的 url/name/subtitle", () => {
    const onLightbox = vi.fn()
    render(
      <AssetInspectorDetail
        asset={makeAsset()}
        identities={[makeIdentity()]}
        looks={[makeLook()]}
        mediaIndex={{ "LK-1": { appearance: [makeMedia()] } }}
        onLightbox={onLightbox}
      />,
    )

    fireEvent.click(screen.getByRole("img", { name: "叶飞" }))

    expect(onLightbox).toHaveBeenCalledWith({
      url: "/assets/objects/appearance.png",
      name: "叶飞",
      subtitle: "半身母图",
    })
  })

  test("点击版本缩略图触发 onLightbox，负载为当前版本的 url/name/subtitle", () => {
    const onLightbox = vi.fn()
    render(
      <AssetInspectorDetail
        asset={makeAsset()}
        identities={[makeIdentity()]}
        looks={[makeLook()]}
        mediaIndex={{ "LK-1": { appearance: [makeMedia()] } }}
        onLightbox={onLightbox}
      />,
    )

    openTab(/版本与引用/)
    fireEvent.click(screen.getByRole("button", { name: "查看大图 半身母图 v1" }))

    expect(onLightbox).toHaveBeenCalledWith({
      url: "/assets/objects/appearance.png",
      name: "叶飞",
      subtitle: "半身母图",
    })
  })

  test("造型上下文条可切换 Look，子造型独立提示词优先且继承基线追加变化限定", () => {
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

    const lookGroup = screen.getByRole("group", { name: "造型 / 状态" })
    const heading = screen.getByRole("heading", { name: /生图提示词/ })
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

    // 「+ 新增造型」按钮位于造型 group 之外的右侧（design.md §3.1），用 screen 级查询
    fireEvent.click(screen.getByRole("button", { name: "+ 新增造型" }))
    expect(screen.getByRole("dialog")).toBeTruthy()
  })

  test("角色黄金三槽平铺，补充视角与设定母板默认折叠", () => {
    expect(PRIMARY_VIEW_ROLES_BY_KIND).toEqual({
      character: ["appearance", "full_body_proportion", "back"],
      scene: ["location", "location_reverse"],
      prop: ["prop_form"],
      group: ["crowd_uniform"],
      costume: ["appearance", "back", "detail"],
    })
    expect(OPTIONAL_VIEW_ROLES_BY_KIND).toEqual({
      character: ["side"],
      scene: ["location_high"],
      prop: [],
      group: [],
      costume: [],
    })
    expect(UPSTREAM_SHEET_ROLES_BY_KIND).toEqual({
      character: ["master_sheet"],
      scene: ["master_sheet"],
      prop: ["master_sheet"],
      group: ["master_sheet"],
      costume: [],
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
    expect(within(primaryGroup).getByRole("button", { name: /半身母图/ })).toBeTruthy()
    expect(within(primaryGroup).getByRole("button", { name: /^全身正面/ })).toBeTruthy()
    expect(within(primaryGroup).getByRole("button", { name: /^全身背面/ })).toBeTruthy()
    expect(screen.queryByRole("button", { name: /特征侧颜|多格设定母板/ })).toBeNull()

    const expand = screen.getByRole("button", { name: "补充视角与设定母板" })
    expect(expand.getAttribute("aria-expanded")).toBe("false")
    fireEvent.click(expand)
    expect(expand.getAttribute("aria-expanded")).toBe("true")
    expect(screen.getByRole("button", { name: /特征侧颜/ })).toBeTruthy()
    expect(screen.getByRole("button", { name: /多格设定母板/ })).toBeTruthy()
    expect(within(primaryGroup).queryByRole("button", { name: /特征侧颜/ })).toBeNull()

    // 上游母板选中后底部 1 行提示条只给规格语义，不再硬塞长规格进胶囊
    fireEvent.click(screen.getByRole("button", { name: /多格设定母板/ }))
    expect(screen.getByText("仅作拆图参考，不直接用于视频生成")).toBeTruthy()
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

  test("背面缺少前置视角时禁用 AI 生成并提示补齐，上传替换保持可用", () => {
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

    fireEvent.click(screen.getByRole("button", { name: /^全身背面/ }))
    expect(screen.getByText(/全身视角生成需先补齐「全身正面」前置视角；AI 生成前请先补齐前置视角，外部手工生图可直接上传/)).toBeTruthy()
    expect(screen.getByRole("button", { name: "AI 生成" })).toBeDisabled()
    expect(screen.getByRole("button", { name: "上传替换" })).toBeEnabled()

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
    expect(screen.getByText(/全身视角生成需先补齐「半身母图」前置视角；AI 生成前请先补齐前置视角，外部手工生图可直接上传/)).toBeTruthy()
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
    expect(screen.queryByText(/背面生成需先补齐「全身正面」前置视角/)).toBeNull()
    expect(screen.getByRole("button", { name: "AI 生成" })).toBeEnabled()
    expect(screen.getByRole("img", { name: "半身母图参考缩略图" })).toBeTruthy()
    expect(screen.getByRole("img", { name: "全身正面参考缩略图" })).toBeTruthy()
    expect(screen.getByRole("link", { name: "下载半身母图参考" })).toBeTruthy()
    expect(screen.getByRole("link", { name: "下载全身正面参考" })).toBeTruthy()
  })

  test("当前 Look 至少两张真实单图时渲染多视图拼图对比折叠面板", () => {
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

    const summary = screen.getByText("多视图拼图对比")
    const details = summary.closest("details") as HTMLDetailsElement
    fireEvent.click(summary)
    expect(within(details).getAllByRole("img")).toHaveLength(2)
    expect(within(details).getByRole("img", { name: "半身母图 真实像素缩略图" })).toBeTruthy()
    expect(within(details).getByRole("img", { name: "全身正面 真实像素缩略图" })).toBeTruthy()
    expect(within(details).getByRole("button", { name: "导出拼图 PNG" })).toBeEnabled()
  })
})
