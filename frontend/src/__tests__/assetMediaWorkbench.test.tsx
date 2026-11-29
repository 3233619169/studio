import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { File as NodeFile } from "node:buffer"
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
      appearance: [mediaEntry()],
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

describe("媒体对象 URL（C-MEDIA-FRONTEND@1）", () => {
  test("assets/objects 相对路径统一改写为 /assets/objects/<basename>", () => {
    expect(mediaObjectUrl(`assets/objects/${SHA_A}.png`)).toBe(`/assets/objects/${SHA_A}.png`)
    expect(mediaObjectUrl(`/assets/objects/${SHA_B}.webp`)).toBe(`/assets/objects/${SHA_B}.webp`)
    expect(mediaObjectUrl(`assets/other/ref.png`)).toBe("/assets/other/ref.png")
    expect(mediaObjectUrl("")).toBe("")
  })
})

describe("媒体 actions 请求形状（C-MEDIA-API@1）", () => {
  test("uploadAssetMedia 走 upload-replace multipart，键为 file/look_uid/role/provider_policy", async () => {
    const fetchMock = vi.fn(async (_request: RequestInfo | URL) =>
      jsonResponse(mediaEntry({ status: "needs_review", video_ready: false })),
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

  test("reviewAssetMedia / setAssetHero 只传 v2 字段与 CAS 期望值", async () => {
    const fetchMock = vi.fn(async (_request: RequestInfo | URL) => jsonResponse(mediaEntry()))
    vi.stubGlobal("fetch", fetchMock)

    await api.reviewAssetMedia("/p/demo", {
      lookUid: "LK-000001",
      mediaId: "MED-000001",
      decision: "approve",
      expectedSha256: SHA_A,
      expectedRegistryRevision: 7,
    })
    await api.setAssetHero("/p/demo", { lookUid: "LK-000001", mediaId: "MED-000001" })

    const reviewReq = fetchMock.mock.calls[0][0] as Request
    expect(new URL(reviewReq.url).pathname).toBe("/api/assets/review")
    const reviewBody = (await reviewReq.clone().json()) as Record<string, unknown>
    expect(reviewBody).toMatchObject({
      project: "/p/demo",
      look_uid: "LK-000001",
      media_id: "MED-000001",
      decision: "approve",
      expected_sha256: SHA_A,
      expected_registry_revision: 7,
    })

    const heroReq = fetchMock.mock.calls[1][0] as Request
    expect(new URL(heroReq.url).pathname).toBe("/api/assets/set-hero")
    const heroBody = (await heroReq.clone().json()) as Record<string, unknown>
    expect(heroBody).toMatchObject({
      project: "/p/demo",
      look_uid: "LK-000001",
      media_id: "MED-000001",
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

  test("按 role 固定分组，展示 version/status/integrity/video_ready", () => {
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
    expect(screen.getByText("外观母图")).toBeTruthy()
    expect(screen.getAllByText("v1").length).toBeGreaterThan(0)
    expect(screen.getAllByText("approved").length).toBeGreaterThan(0)
    expect(screen.getByText("video_ready")).toBeTruthy()
  })

  test("审图通过走 reviewAssetMedia(approve) 并带 CAS 期望值", async () => {
    const reviewSpy = vi.spyOn(api, "reviewAssetMedia").mockResolvedValue(mediaEntry())
    const onRefresh = vi.fn()

    render(
      <MediaGrid
        project="/p/demo"
        identities={[IDENTITY]}
        looks={[LOOK_BASE]}
        mediaIndex={mediaIndexOf()}
        onRefresh={onRefresh}
      />,
    )

    fireEvent.click(screen.getAllByRole("button", { name: "审图" })[0])
    fireEvent.click(await screen.findByRole("button", { name: "通过" }))

    await waitFor(() => expect(reviewSpy).toHaveBeenCalledTimes(1))
    expect(reviewSpy.mock.calls[0][0]).toBe("/p/demo")
    expect(reviewSpy.mock.calls[0][1]).toMatchObject({
      lookUid: "LK-000001",
      mediaId: "MED-000001",
      decision: "approve",
      role: "appearance",
      expectedSha256: SHA_A,
    })
    await waitFor(() => expect(onRefresh).toHaveBeenCalled())
  })

  test("设置 hero 走 setAssetHero，上传替换走 uploadAssetMedia(files)", async () => {
    const heroSpy = vi
      .spyOn(api, "setAssetHero")
      .mockResolvedValue(mediaEntry({ version: 2 }))
    const uploadSpy = vi
      .spyOn(api, "uploadAssetMedia")
      .mockResolvedValue(mediaEntry({ status: "needs_review", video_ready: false }))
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

    const heroButton = screen.getAllByRole("button", { name: /Hero/ })[0]
    fireEvent.click(heroButton)
    await waitFor(() => expect(heroSpy).toHaveBeenCalledWith("/p/demo", {
      lookUid: "LK-000001",
      mediaId: "MED-000001",
    }))

    const uploadInput = view.getByTestId("asset-media-upload-input") as HTMLInputElement
    fireEvent.click(screen.getAllByRole("button", { name: "上传 外观母图" })[0])
    const file = new File([new Uint8Array([9])], "upload.png", { type: "image/png" })
    fireEvent.change(uploadInput, { target: { files: [file] } })

    await waitFor(() => expect(uploadSpy).toHaveBeenCalledTimes(1))
    expect(uploadSpy.mock.calls[0][0]).toBe("/p/demo")
    expect(uploadSpy.mock.calls[0][1]).toMatchObject({
      lookUid: "LK-000001",
      role: "appearance",
    })
    expect(uploadSpy.mock.calls[0][1].file).toBeInstanceOf(File)
  })

  test("无造型时渲染空态", () => {
    render(<MediaGrid project="/p/demo" identities={[]} looks={[]} mediaIndex={{}} />)
    expect(screen.getByText(/暂无 v2 内容寻址媒体记录/)).toBeTruthy()
  })
})

describe("RefPlanPreview 造型详情预览", () => {
  test("派生 slot/lineage/role/video_ready 与 dropped，展示预算口径", () => {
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
      />,
    )

    expect(screen.getByText("ref_plan 预览")).toBeTruthy()
    expect(screen.getByText(/#1/)).toBeTruthy()
    expect(screen.getByText(/#2/)).toBeTruthy()
    expect(screen.getByText(/预算 2/)).toBeTruthy()
    expect(screen.getByText(/未入槽（dropped · 1）/)).toBeTruthy()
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

    expect(screen.getByRole("button", { name: "上传 外观母图" })).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: "AI 生成 全身背面" }))
    expect(onGenerateRole).toHaveBeenCalledWith(LOOK_BASE, "back")
  })

  test("旧视角无历史媒体时不显示空槽，有历史媒体仍显示卡片与审图", () => {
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
    expect(within(refs).getByText("视角 · 特征侧颜 (按需)")).toBeTruthy()
    expect(within(refs).getByText("视角 · 全身背面")).toBeTruthy()
    expect(screen.queryByText("视角 · 四分之三侧")).toBeNull()
    expect(screen.queryByText("视角 · 状态视图")).toBeNull()
    expect(screen.queryByRole("button", { name: "AI 生成 四分之三侧" })).toBeNull()
    expect(screen.queryByRole("button", { name: "AI 生成 状态视图" })).toBeNull()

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

    expect(within(refs).getByText("四分之三侧")).toBeTruthy()
    expect(within(refs).getByRole("button", { name: "审图" })).toBeTruthy()
    expect(within(screen.getByRole("region", { name: "外观与状态" })).getByText("状态视图")).toBeTruthy()
    expect(within(screen.getByRole("region", { name: "外观与状态" })).getByRole("button", { name: "审图" })).toBeTruthy()
    expect(screen.queryByText("视角 · 四分之三侧")).toBeNull()
    expect(screen.queryByText("视角 · 状态视图")).toBeNull()
  })

  test("场景多视图参考只保留反向场景空槽", () => {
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
    expect(within(refs).getByText("视角 · 反向场景")).toBeTruthy()
    expect(within(refs).queryByText("视角 · 全身正面")).toBeNull()
    expect(within(refs).queryByText("视角 · 特征侧颜 (按需)")).toBeNull()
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

  test("目标视角提示词与 look 定位保持兼容优先级", () => {
    const item = {
      code: "CHR-001", kind: "character", name: "叶飞", target_role: "back",
      target_look_uid: "LK-MISSING", target_prompt: "target prompt",
      view_prompts: { back: "stored prompt" },
    } as unknown as AssetListItem
    expect(resolveRolePromptFromItem(item, "back")).toBe("target prompt")
    expect(resolveAssetImageTarget(item, [IDENTITY], [LOOK_BASE])).toEqual({
      lookUid: "LK-000001", role: "back", prompt: "target prompt",
    })
    expect(ROLE_LABEL_MAP.full_body_proportion).toBe("全身正面")
    expect(ROLE_LABEL_MAP.master_sheet).toBe("上游设定母板 (不投视频)")
  })
})