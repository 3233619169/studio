import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { File as NodeFile } from "node:buffer"
import { toast } from "@/components/ui/sonner"
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest"

import { api, deriveAssetItems, mediaObjectUrl } from "@/api/actions"
import { AssetRegistryTabs } from "@/components/assets/AssetRegistryTabs"
import { MediaGrid } from "@/components/assets/MediaGrid"
import { RefPlanPreview, deriveRefPlanPreview } from "@/components/assets/RefPlanPreview"
import { resolveAssetImageTarget, resolveRolePromptFromItem, ROLE_LABEL_MAP } from "@/lib/novelFlow"
import type {
  AssetListItem,
  AssetMediaIndex,
  AssetMediaItemResponse,
  RegistryIdentity,
  RegistryLook,
  RegistryOrganization,
} from "@/types"

/**
 * 媒体工作台契约（C-MEDIA-OBJECT-URL@1 / C-API-REVIEW-REMOVAL@1 / C-ROLE-LABELS@1）：
 * 1) mediaObjectUrl 双参签名：传 project 时为 assets/objects 路径追加多项目查询参数；
 * 2) 审图流程整体删除：MediaGrid 无审图按钮，卡片操作收口为「设为主图」+ 上传替换，
 *    上传即自动生效（toast「已上传并设为当前图」）；
 * 3) 槽位 / 卡片文案走 ROLE_LABEL_MAP 中文短名，英文状态徽章（approved / video_ready）零残留。
 */

const SHA_A = "a".repeat(64)
const SHA_B = "b".repeat(64)

const IDENTITY: RegistryIdentity = {
  entity_id: "ENT-CHR-001",
  base_code: "CHR-001",
  kind: "character",
  canonical_name: "叶飞",
  names: [],
  marks: [],
}

const LOOK_BASE: RegistryLook = {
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

const LOOK_STATE: RegistryLook = {
  uid: "LK-000002",
  entity_id: "ENT-CHR-001",
  look_id: "CHR-001-S1",
  variant_type: "state",
  label: "战损染血",
  parent_uid: "LK-000001",
  face_ref_uid: "LK-000001",
  from: { chapter: 1, segment: 2 },
  design_text: "青衫少年",
  variation_text: "袖口撕裂带血",
  era: null,
  status: "active",
}

function mediaEntry(overrides: Partial<AssetMediaItemResponse> = {}): AssetMediaItemResponse {
  return {
    look_uid: "LK-000001",
    role: "appearance",
    media_id: "MED-000001",
    object_id: "OBJ-1",
    version: 1,
    sha256: SHA_A,
    file: `assets/objects/${SHA_A}.png`,
    status: "approved",
    integrity: "ok",
    aspect_ratio: "1:1",
    provider_policy: "trusted_model_output",
    video_ready: true,
    ...overrides,
  }
}

function mediaIndexOf(): AssetMediaIndex {
  return {
    "LK-000001": {
      appearance: [mediaEntry({ is_hero: true })],
      side: [
        mediaEntry({
          role: "side",
          media_id: "MED-SIDE-1",
          sha256: SHA_B,
          file: `assets/objects/${SHA_B}.webp`,
          video_ready: false,
        }),
      ],
    },
    "LK-000002": {
      state_view: [
        mediaEntry({
          role: "state_view",
          media_id: "MED-STATE-1",
          status: "rejected",
          video_ready: false,
        }),
      ],
    },
  }
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  })
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe("媒体对象 URL（C-MEDIA-OBJECT-URL@1）", () => {
  test("assets/objects 相对路径统一改写，传 project 时追加多项目查询参数", () => {
    expect(mediaObjectUrl(`assets/objects/${SHA_A}.png`)).toBe(`/assets/objects/${SHA_A}.png`)
    expect(mediaObjectUrl(`/assets/objects/${SHA_B}.webp`)).toBe(`/assets/objects/${SHA_B}.webp`)
    expect(mediaObjectUrl(`assets/objects/${SHA_A}.png`, "/p/demo")).toBe(
      `/assets/objects/${SHA_A}.png?project=${encodeURIComponent("/p/demo")}`,
    )
    // 非 objects 路径（如 /assets/ref/...）不追加查询参数；空 file 返回空串
    expect(mediaObjectUrl("assets/other/ref.png", "/p/demo")).toBe("/assets/other/ref.png")
    expect(mediaObjectUrl("")).toBe("")
    expect(mediaObjectUrl("", "/p/demo")).toBe("")
  })
})

describe("媒体 actions 请求形状（C-MEDIA-API@1）", () => {
  test("uploadAssetMedia 走 upload-replace multipart，键为 file/look_uid/role/provider_policy", async () => {
    const fetchMock = vi.fn(async (_request: RequestInfo | URL) =>
      jsonResponse(mediaEntry()),
    )
    vi.stubGlobal("fetch", fetchMock)

    const file = new NodeFile([new Uint8Array([1, 2, 3])], "look.png", {
      type: "image/png",
    }) as unknown as File
    const appendSpy = vi.spyOn(FormData.prototype, "append")
    await api.uploadAssetMedia("/p/demo", {
      file,
      lookUid: "LK-000001",
      role: "appearance",
      providerPolicy: "anime",
    })

    const request = fetchMock.mock.calls[0][0] as Request
    const url = new URL(request.url)
    expect(url.pathname).toBe("/api/assets/upload-replace")
    expect(request.method).toBe("POST")
    const entries = appendSpy.mock.calls.map((c) => [c[0], c[1]])
    expect(entries.map(([key]) => key)).toEqual([
      "file",
      "look_uid",
      "role",
      "provider_policy",
      "project",
      "drama",
    ])
    expect(entries.find(([key]) => key === "file")?.[1]).toBe(file)
    expect(entries.find(([key]) => key === "look_uid")?.[1]).toBe("LK-000001")
    expect(entries.find(([key]) => key === "role")?.[1]).toBe("appearance")
    expect(entries.find(([key]) => key === "provider_policy")?.[1]).toBe("anime")
    expect(entries.find(([key]) => key === "project")?.[1]).toBe("/p/demo")
    appendSpy.mockRestore()
  })

  test("setAssetHero 只传 v2 字段与 CAS 期望值（前端审图 API 已删除）", async () => {
    const fetchMock = vi.fn(async (_request: RequestInfo | URL) => jsonResponse(mediaEntry()))
    vi.stubGlobal("fetch", fetchMock)

    await api.setAssetHero("/p/demo", { lookUid: "LK-000001", mediaId: "MED-000001" })

    const heroReq = fetchMock.mock.calls[0][0] as Request
    expect(new URL(heroReq.url).pathname).toBe("/api/assets/set-hero")
    const heroBody = (await heroReq.clone().json()) as Record<string, unknown>
    expect(heroBody).toMatchObject({
      project: "/p/demo",
      drama: "/p/demo",
      look_uid: "LK-000001",
      media_id: "MED-000001",
      expected_media_revision: null,
    })
  })

  test("check / gc-report / gc / repair 命中只读体检与清理端点", async () => {
    const fetchMock = vi.fn(async (_request: RequestInfo | URL) =>
      jsonResponse({ ok: true, findings: [] }),
    )
    vi.stubGlobal("fetch", fetchMock)

    await api.checkAssetMedia("/p/demo")
    await api.assetGcReport("/p/demo")
    await api.assetGc("/p/demo", { confirm: true, includeOrphans: true })
    await api.repairAssetMedia("/p/demo", { dryRun: true })

    const paths = fetchMock.mock.calls.map((call) => new URL((call[0] as Request).url).pathname)
    expect(paths).toEqual([
      "/api/assets/check",
      "/api/assets/gc-report",
      "/api/assets/gc",
      "/api/assets/repair",
    ])
    const gcBody = (await (fetchMock.mock.calls[2][0] as Request).clone().json()) as Record<
      string,
      unknown
    >
    expect(gcBody).toMatchObject({ confirm: true, include_orphans: true })
    const repairBody = (await (fetchMock.mock.calls[3][0] as Request).clone().json()) as Record<
      string,
      unknown
    >
    expect(repairBody).toMatchObject({ dry_run: true })
  })

  test("generateAssetImage 携带 confirmToken 与 look_uid 提交任务（不再同步生图）", async () => {
    const fetchMock = vi.fn(async (_request: RequestInfo | URL) =>
      jsonResponse({ ok: true, job: { id: "JOB-1" } }),
    )
    vi.stubGlobal("fetch", fetchMock)

    const result = await api.generateAssetImage({
      project: "/p/demo",
      lookUid: "LK-000001",
      role: "appearance",
      prompt: "青衫少年",
      promptSha: SHA_B,
      model: "seedream",
      attempt: 2,
      confirmToken: "token-1",
    })

    expect(result.ok).toBe(true)
    const request = fetchMock.mock.calls[0][0] as Request
    expect(new URL(request.url).pathname).toBe("/api/assets/generate-image")
    const body = (await request.clone().json()) as Record<string, unknown>
    expect(body).toMatchObject({
      project: "/p/demo",
      look_uid: "LK-000001",
      role: "appearance",
      prompt_sha: SHA_B,
      model: "seedream",
      attempt: 2,
      confirm_token: "token-1",
      provider_policy: "trusted_model_output",
    })
  })
})

describe("MediaGrid 媒体工作台", () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  test("按 role 固定分组，展示版本 / 当前主图状态，审图入口与英文徽章零残留", () => {
    render(
      <MediaGrid
        project="/p/demo"
        identities={[IDENTITY]}
        looks={[LOOK_BASE, LOOK_STATE]}
        mediaIndex={mediaIndexOf()}
      />,
    )

    expect(screen.getByText("外观与状态")).toBeTruthy()
    expect(screen.getByText("多视图参考")).toBeTruthy()
    expect(screen.getByText("首尾帧")).toBeTruthy()
    expect(screen.getByText("拼版母图")).toBeTruthy()
    expect(screen.getByText("半身母图")).toBeTruthy()
    expect(screen.getAllByText("v1").length).toBeGreaterThan(0)
    // 上传即自动生效：主图状态用「当前主图」徽章，非主图卡片保留「设为主图」按钮
    expect(screen.getAllByText("当前主图").length).toBeGreaterThan(0)
    expect(screen.getAllByRole("button", { name: "设为主图" }).length).toBeGreaterThan(0)
    expect(screen.queryByRole("button", { name: "审图" })).toBeNull()
    expect(screen.queryByText("approved")).toBeNull()
    expect(screen.queryByText("video_ready")).toBeNull()
  })

  test("设置主图走 setAssetHero，上传替换走 uploadAssetMedia(files)，toast 为中文语义", async () => {
    const heroSpy = vi
      .spyOn(api, "setAssetHero")
      .mockResolvedValue(mediaEntry({ version: 2 }))
    const uploadSpy = vi
      .spyOn(api, "uploadAssetMedia")
      .mockResolvedValue(mediaEntry())
    const successSpy = vi.spyOn(toast, "success")
    const onRefresh = vi.fn()

    const view = render(
      <MediaGrid
        project="/p/demo"
        identities={[IDENTITY]}
        looks={[LOOK_BASE]}
        mediaIndex={mediaIndexOf()}
        onRefresh={onRefresh}
      />,
    )

    // appearance 条目已是主图（当前主图徽章），首个可点击的是 side 卡片按钮
    const heroButton = screen.getAllByRole("button", { name: "设为主图" })[0]
    fireEvent.click(heroButton)
    await waitFor(() => expect(heroSpy).toHaveBeenCalledWith("/p/demo", {
      lookUid: "LK-000001",
      mediaId: "MED-SIDE-1",
    }))
    expect(successSpy).toHaveBeenCalledWith("已设为当前主图")

    const uploadInput = view.getByTestId("asset-media-upload-input") as HTMLInputElement
    fireEvent.click(screen.getAllByRole("button", { name: "上传 半身母图" })[0])
    const file = new File([new Uint8Array([9])], "upload.png", { type: "image/png" })
    fireEvent.change(uploadInput, { target: { files: [file] } })

    await waitFor(() => expect(uploadSpy).toHaveBeenCalledTimes(1))
    expect(uploadSpy.mock.calls[0][0]).toBe("/p/demo")
    expect(uploadSpy.mock.calls[0][1]).toMatchObject({
      lookUid: "LK-000001",
      role: "appearance",
    })
    expect(uploadSpy.mock.calls[0][1].file).toBeInstanceOf(File)
    expect(successSpy).toHaveBeenCalledWith("已上传并设为当前图")
    await waitFor(() => expect(onRefresh).toHaveBeenCalled())
  })

  test("无造型时渲染空态", () => {
    render(<MediaGrid project="/p/demo" identities={[]} looks={[]} mediaIndex={{}} />)
    expect(screen.getByText(/暂无 v2 内容寻址媒体记录/)).toBeTruthy()
  })
})

describe("RefPlanPreview 造型详情预览", () => {
  test("派生 slot/lineage/role 与已就绪徽章，展示预算口径与多项目 URL", () => {
    const plan = deriveRefPlanPreview(LOOK_STATE, [LOOK_BASE, LOOK_STATE], mediaIndexOf())

    // 自身 state_view 被驳回 → dropped；血统链的 approved 媒体成为槽位
    expect(plan.slots.map((slot) => slot.role)).toEqual(["appearance", "side"])
    expect(plan.slots[0].lineage).toBe("parent")
    expect(plan.slots[0].video_ready).toBe(true)
    expect(plan.dropped).toHaveLength(1)
    expect(plan.dropped[0]).toMatchObject({ role: "state_view", look_uid: "LK-000002" })
    expect(plan.route).toBe("reference")

    render(
      <RefPlanPreview
        look={LOOK_STATE}
        looks={[LOOK_BASE, LOOK_STATE]}
        mediaIndex={mediaIndexOf()}
        identity={IDENTITY}
        project="/p/demo"
      />,
    )

    expect(screen.getByText("ref_plan 预览")).toBeTruthy()
    expect(screen.getByText(/#1/)).toBeTruthy()
    expect(screen.getByText(/#2/)).toBeTruthy()
    expect(screen.getByText(/预算 2/)).toBeTruthy()
    expect(screen.getByText(/未入槽（dropped · 1）/)).toBeTruthy()
    expect(screen.getByText("已就绪")).toBeTruthy()
    expect(screen.getByText("未就绪")).toBeTruthy()
    // 槽位缩略图经 mediaObjectUrl(file, project) 携带多项目查询参数
    const slotImages = screen.getAllByRole("img")
    expect(slotImages).toHaveLength(2)
    expect(slotImages[0].getAttribute("src")).toContain("?project=%2Fp%2Fdemo")
  })

  test("无可用参考图时渲染中文空态", () => {
    render(
      <RefPlanPreview
        look={LOOK_STATE}
        looks={[LOOK_BASE, LOOK_STATE]}
        mediaIndex={{}}
        identity={IDENTITY}
      />,
    )
    expect(screen.getByText("暂无可用参考图")).toBeTruthy()
  })

  test("媒体 tab 集成 MediaGrid 与 RefPlanPreview", () => {
    render(
      <AssetRegistryTabs
        project="/p/demo"
        revision={3}
        identities={[IDENTITY]}
        looks={[LOOK_BASE, LOOK_STATE]}
        mediaIndex={mediaIndexOf()}
        proposals={[]}
        activeTab="media"
        onTabChange={vi.fn()}
      />,
    )

    expect(screen.getByText("外观与状态")).toBeTruthy()
    expect(screen.getByText("ref_plan 预览")).toBeTruthy()
    expect(screen.getByText(/共 2 条媒体/)).toBeTruthy()
  })

  test("MediaGrid 为精确背面视角提供上传与 AI 生成入口", () => {
    const onGenerateRole = vi.fn()
    render(
      <MediaGrid
        project="/p/demo"
        identities={[IDENTITY]}
        looks={[LOOK_BASE]}
        mediaIndex={{}}
        onGenerateRole={onGenerateRole}
      />,
    )

    expect(screen.getByRole("button", { name: "上传 半身母图" })).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: "AI 生成 全身背面" }))
    expect(onGenerateRole).toHaveBeenCalledWith(LOOK_BASE, "back")
  })

  test("旧视角无历史媒体时不显示空槽，有历史媒体仍显示卡片与设为主图", () => {
    const onGenerateRole = vi.fn()
    const view = render(
      <MediaGrid
        project="/p/demo"
        identities={[IDENTITY]}
        looks={[LOOK_BASE]}
        mediaIndex={{}}
        onGenerateRole={onGenerateRole}
      />,
    )

    const refs = screen.getByRole("region", { name: "多视图参考" })
    expect(within(refs).getByText("视角 · 全身正面")).toBeTruthy()
    expect(within(refs).getByText("视角 · 特征侧颜")).toBeTruthy()
    expect(within(refs).getByText("视角 · 全身背面")).toBeTruthy()
    expect(screen.queryByText("视角 · 3/4 侧颜")).toBeNull()
    expect(screen.queryByText("视角 · 状态/战损视图")).toBeNull()
    expect(screen.queryByRole("button", { name: "AI 生成 3/4 侧颜" })).toBeNull()
    expect(screen.queryByRole("button", { name: "AI 生成 状态/战损视图" })).toBeNull()

    view.rerender(
      <MediaGrid
        project="/p/demo"
        identities={[IDENTITY]}
        looks={[LOOK_BASE]}
        mediaIndex={{
          "LK-000001": {
            three_quarter: [mediaEntry({
              role: "three_quarter",
              media_id: "MED-LEGACY-3Q",
              file: `assets/objects/${SHA_B}.png`,
            })],
            state_view: [mediaEntry({
              role: "state_view",
              media_id: "MED-LEGACY-STATE",
              status: "rejected",
              file: `assets/objects/${SHA_B}.png`,
            })],
          },
        }}
      />,
    )

    expect(within(refs).getByText("3/4 侧颜")).toBeTruthy()
    expect(within(refs).getByRole("button", { name: "设为主图" })).toBeTruthy()
    expect(within(screen.getByRole("region", { name: "外观与状态" })).getByText("状态/战损视图")).toBeTruthy()
    expect(within(screen.getByRole("region", { name: "外观与状态" })).getByRole("button", { name: "设为主图" })).toBeTruthy()
    expect(screen.queryByText("视角 · 3/4 侧颜")).toBeNull()
    expect(screen.queryByText("视角 · 状态/战损视图")).toBeNull()
  })

  test("场景多视图参考保留 180° 反打与高位俯瞰两个正交空槽", () => {
    const sceneIdentity: RegistryIdentity = {
      ...IDENTITY,
      base_code: "SCN-001",
      kind: "scene",
      canonical_name: "竹林",
    }
    const sceneLook: RegistryLook = { ...LOOK_BASE, look_id: "SCN-001" }
    render(
      <MediaGrid
        project="/p/demo"
        identities={[sceneIdentity]}
        looks={[sceneLook]}
        mediaIndex={{}}
      />,
    )

    const refs = screen.getByRole("region", { name: "多视图参考" })
    expect(within(refs).getByText("视角 · 180° 反打")).toBeTruthy()
    expect(within(refs).getByText("视角 · 高位俯瞰")).toBeTruthy()
    expect(within(refs).queryByText("视角 · 全身正面")).toBeNull()
    expect(within(refs).queryByText("视角 · 特征侧颜")).toBeNull()
    expect(within(refs).queryByText("视角 · 全身背面")).toBeNull()
  })

  test("身份页展示势力制式并可 upsert_organization", async () => {
    const organization: RegistryOrganization = {
      org_id: "ORG-001",
      name: "玄天宗",
      category: "sect",
      visual_palette: "粗布灰",
      insignia: "灰莲纹",
      outsider_contrast_rule: "访客使用暖褐色",
      rank_uniforms: [{ rank: "杂役弟子", palette: "灰色", fabric: "粗布", silhouette: "短打窄袖", accessories: "无", evidence: "原著" }],
    }
    const mutate = vi.spyOn(api, "mutateAssets").mockResolvedValue({ ok: true, revision: 4 } as never)
    render(
      <AssetRegistryTabs
        project="/p/demo"
        revision={3}
        identities={[{ ...IDENTITY, affiliation: { org_id: "ORG-001", org_name: "玄天宗", rank: "杂役弟子", membership_status: "member", evidence: "原著" } }]}
        looks={[LOOK_BASE]}
        mediaIndex={{}}
        proposals={[]}
        organizations={{ "ORG-001": organization }}
        activeTab="identities"
        onTabChange={vi.fn()}
      />,
    )

    expect(screen.getByText("玄天宗")).toBeTruthy()
    expect(screen.getByText(/粗布灰/)).toBeTruthy()
    expect(screen.getAllByText(/杂役弟子/).length).toBeGreaterThan(0)

    fireEvent.click(screen.getByRole("button", { name: "新增组织" }))
    fireEvent.change(screen.getByLabelText("组织名称"), { target: { value: "青云门" } })
    fireEvent.change(screen.getByLabelText(/阶层制式/), { target: { value: "外门弟子 | 青色 | 棉布 | 直襟长袍 | 木牌 | 原著" } })
    fireEvent.click(screen.getByRole("button", { name: "保存组织" }))

    await waitFor(() => expect(mutate).toHaveBeenCalledWith("/p/demo", expect.objectContaining({
      expected_revision: 3,
      ops: [expect.objectContaining({ op: "upsert_organization", organization: expect.objectContaining({ name: "青云门" }) })],
    })))
  })

  test("组织制式随资产项透传，兼容旧清单快照投影", () => {
    const organization: RegistryOrganization = {
      org_id: "ORG-001", name: "玄天宗", category: "sect", visual_palette: "粗布灰",
      insignia: "木牌", outsider_contrast_rule: "访客换色", rank_uniforms: [],
    }
    const items = deriveAssetItems({
      revision: 1,
      identities: [{ ...IDENTITY, affiliation: { org_id: "ORG-001", org_name: "玄天宗", rank: "杂役弟子", membership_status: "member" } }],
      looks: [LOOK_BASE], media_index: {}, proposals: [], organizations: { "ORG-001": organization },
    })
    expect(items[0].organization?.name).toBe("玄天宗")
  })

  test("目标视角提示词与 look 定位保持兼容优先级，视角短名走 C-ROLE-LABELS@1 映射", () => {
    const item = {
      code: "CHR-001", kind: "character", name: "叶飞", target_role: "back",
      target_look_uid: "LK-MISSING", target_prompt: "target prompt",
      view_prompts: { back: "stored prompt" },
    } as unknown as AssetListItem
    expect(resolveRolePromptFromItem(item, "back")).toBe("target prompt")
    expect(resolveAssetImageTarget(item, [IDENTITY], [LOOK_BASE])).toEqual({
      lookUid: "LK-000001", role: "back", prompt: "target prompt",
    })
    expect(ROLE_LABEL_MAP).toEqual({
      appearance: "半身母图",
      full_body_proportion: "全身正面",
      three_quarter: "3/4 侧颜",
      side: "特征侧颜",
      back: "全身背面",
      detail: "徽记材质特写",
      state_view: "状态/战损视图",
      location: "场景母版",
      location_reverse: "180° 反打",
      location_high: "高位俯瞰",
      prop_form: "道具主图",
      crowd_uniform: "群像制式",
      master_sheet: "多格设定母板",
      first_frame: "首帧",
      last_frame: "尾帧",
    })
  })
})