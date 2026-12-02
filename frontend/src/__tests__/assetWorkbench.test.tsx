import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { beforeEach, describe, expect, test, vi } from "vitest"

import { api } from "@/api/actions"
import { AssetRegistryTabs } from "@/components/assets/AssetRegistryTabs"

import { ProposalQueueView } from "@/components/assets/ProposalQueueView"
import { LookEditorDialog } from "@/components/assets/LookEditorDialog"
import { IdentityEditorDialog } from "@/components/assets/IdentityEditorDialog"
import { ChapterTablePanel } from "@/components/onboarding/novel/ChapterTablePanel"
import type { AssetListItem, AssetMediaItemResponse, RegistryIdentity, RegistryLook, RegistryProposal } from "@/types"

const IDENTITY_CHR1: RegistryIdentity = {
  entity_id: "ENT-CHR-001",
  base_code: "CHR-001",
  kind: "character",
  canonical_name: "叶飞",
  names: [
    { text: "叶飞", kind: "canonical", source: "script", chapter: 1, evidence: "主角", confidence: 1, confirmed: true },
    { text: "小叶子", kind: "alias", source: "script", chapter: 1, evidence: "师姐称呼", confidence: 0.9, confirmed: true },
  ],
  marks: [{ mark_id: "M-01", zone: "wrist", kind: "scar", severity: "medium", target: "body", label: "左腕剑疤", since: { chapter: 1, segment: 1 }, clear: null }],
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

describe("Task 2.4 v2 资产工作台与分镜 casting 编辑器", () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  test("资产页选中卡片后可打开大图，并在弹层内缩放、平移和按 Esc 关闭", async () => {
    const asset: AssetListItem = {
      code: "CHR-001",
      kind: "character",
      name: "叶飞",
      aliases: [],
      purpose: "主角",
      description: "青衫少年",
      first_chapter: 1,
      chapters: [1],
      source: "model",
      state: "pending",
      inherit_from_chapter: null,
      has_image: true,
      image_url: "/assets/ref/CHR-001.png",
      has_prompt: true,
      master_prompt: "青衫少年",
    }
    const media: AssetMediaItemResponse = {
      look_uid: LOOK_BASE.uid,
      role: "appearance",
      media_id: "MED-1",
      object_id: "OBJ-1",
      version: 1,
      sha256: "a".repeat(64),
      file: "assets/objects/appearance.png",
      status: "approved",
      integrity: "ok",
      video_ready: false,
    }
    vi.spyOn(api, "getAssetList").mockResolvedValue({ items: [asset] } as never)
    vi.spyOn(api, "getProjectFormat").mockResolvedValue({ ok: false } as never)
    vi.spyOn(api, "getEpisodeScript").mockResolvedValue({ ok: false } as never)
    vi.spyOn(api, "getStoryboardView").mockResolvedValue({ ok: false } as never)
    vi.spyOn(window, "matchMedia").mockImplementation((query: string) => ({
      matches: true,
      media: query,
      onchange: null,
      addListener() {},
      removeListener() {},
      addEventListener() {},
      removeEventListener() {},
      dispatchEvent() { return false },
    }) as unknown as MediaQueryList)

    render(
      <ChapterTablePanel
        dramaName="测试"
        project="/p/demo"
        chapters={[{ num: 1, title: "第一章", chars: 500, chapter: 1 }]}
        selectedChapter={1}
        runningChapter={null}
        scriptStatus={{ 1: "done" }}
        assetLists={{
          1: {
            items: [asset],
            revision: 1,
            identities: [IDENTITY_CHR1],
            looks: [LOOK_BASE],
            media_index: { [LOOK_BASE.uid]: { appearance: [media] } },
          },
        }}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={1}
        initialDetailTab="assets"
      />,
    )

    const card = await screen.findByRole("button", { name: "查看资产 叶飞" })
    fireEvent.click(card)
    expect(card).toHaveAttribute("aria-pressed", "true")
    expect(card).toHaveAttribute("data-selected", "true")

    fireEvent.click(await screen.findByRole("button", { name: "放大预览" }))
    const dialog = await screen.findByRole("dialog")
    const image = within(dialog).getByRole("img", { name: "叶飞" })
    const viewport = within(dialog).getByLabelText("图片缩放预览区域")
    const content = dialog.querySelector(".react-transform-component") as HTMLElement
    expect(within(dialog).getByRole("heading", { name: "叶飞" })).toBeTruthy()
    expect(image).toHaveAttribute(
      "src",
      "/assets/objects/appearance.png?project=%2Fp%2Fdemo",
    )
    expect(within(dialog).getByText("100%")).toBeTruthy()
    expect(within(dialog).getByRole("button", { name: "缩小图片" })).toBeDisabled()

    fireEvent.click(within(dialog).getByRole("button", { name: "放大图片" }))
    await waitFor(() => expect(within(dialog).getByText("150%")).toBeTruthy())
    await waitFor(() => expect(content.style.transform).toContain("scale(1.5)"))

    fireEvent.click(within(dialog).getByRole("button", { name: "重置缩放" }))
    await waitFor(() => expect(within(dialog).getByText("100%")).toBeTruthy())
    await waitFor(() => expect(content.style.transform).toContain("scale(1)"))

    fireEvent.wheel(dialog, { deltaY: -200 })
    await waitFor(() => expect(within(dialog).getByText("120%")).toBeTruthy())
    fireEvent.wheel(viewport, { deltaY: -200 })
    await waitFor(() => {
      const value = Number.parseInt(dialog.querySelector('[aria-live="polite"]')?.textContent ?? "0", 10)
      expect(value).toBeGreaterThan(120)
    })

    fireEvent.click(within(dialog).getByRole("button", { name: "重置缩放" }))
    fireEvent.keyDown(dialog, { key: "Escape", code: "Escape" })
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
  })

  test("AssetRegistryTabs 渲染四 tab（身份/造型/媒体/提案）及身份 names/marks/looks 详情", () => {
    const proposals: RegistryProposal[] = [
      {
        proposal_id: "PROP-1",
        proposal_key: "PK-1",
        kind: "new_identity",
        status: "proposed",
        payload: { canonical_name: "柳依依", kind: "character" },
        evidence: "第2章登场",
        confidence: 0.9,
        group_id: "G-123",
        created_at: "2026-11-26T00:00:00Z",
      },
      {
        proposal_id: "PROP-2",
        proposal_key: "PK-2",
        kind: "new_look",
        status: "proposed",
        payload: { label: "白裙夜行", variant_type: "outfit" },
        evidence: "第2章换装",
        confidence: 0.85,
        group_id: "G-123",
        created_at: "2026-11-26T00:00:00Z",
      },
    ]

    render(
      <AssetRegistryTabs
        project="/p/demo"
        revision={3}
        identities={[IDENTITY_CHR1]}
        looks={[LOOK_BASE, LOOK_STATE]}
        mediaIndex={{
          "LK-000001": {
            appearance: [
              {
                look_uid: "LK-000001",
                role: "appearance",
                media_id: "MED-000001",
                object_id: "OBJ-1",
                version: 1,
                sha256: "a".repeat(64),
                file: `assets/objects/${"a".repeat(64)}.png`,
                status: "approved",
                integrity: "ok",
                video_ready: true,
              },
            ],
          },
        }}
        proposals={proposals}
        activeTab="identities"
        onTabChange={vi.fn()}
      />,
    )

    expect(screen.getByRole("tab", { name: /身份/ })).toBeTruthy()
    expect(screen.getByRole("tab", { name: /造型/ })).toBeTruthy()
    expect(screen.getByRole("tab", { name: /媒体/ })).toBeTruthy()
    expect(screen.getByRole("tab", { name: /提案/ })).toBeTruthy()
    expect(screen.getByText(/小叶子/)).toBeTruthy()
    expect(screen.getByText(/左腕剑疤/)).toBeTruthy()
    expect(screen.getByText(/CHR-001-S1 · 战损染血/)).toBeTruthy()
  })

  test("LookEditorDialog 保存造型走 /api/assets/mutate 且主键使用 look_uid 而非 look_id", async () => {
    const mutateSpy = vi.spyOn(api, "mutateAssets").mockResolvedValue({
      revision: 4,
      created: [],
      findings: [],
    })
    const onSaved = vi.fn()

    render(
      <LookEditorDialog
        open
        project="/p/demo"
        revision={3}
        identity={IDENTITY_CHR1}
        look={LOOK_STATE}
        entityLooks={[LOOK_BASE, LOOK_STATE]}
        onOpenChange={vi.fn()}
        onSaved={onSaved}
      />,
    )

    fireEvent.change(screen.getByLabelText("变化细节 (variation_text)"), {
      target: { value: "左臂包扎绷带" },
    })
    fireEvent.click(screen.getByRole("button", { name: "保存到注册表" }))

    await waitFor(() => expect(mutateSpy).toHaveBeenCalledTimes(1))
    const [, req] = mutateSpy.mock.calls[0]
    expect(req.expected_revision).toBe(3)
    expect(req.ops[0]).toMatchObject({
      op: "update_look",
      look_uid: "LK-000002",
    })
    expect((req.ops[0] as Record<string, unknown>).look_id).toBeUndefined()
    expect(onSaved).toHaveBeenCalledWith(4)
  })

  test("ProposalQueueView 整组采纳并标明 kind_change 仅人工", async () => {
    const resolveSpy = vi.spyOn(api, "resolveAssetProposals").mockResolvedValue({
      revision: 5,
      created: [],
      findings: [],
    })

    render(
      <ProposalQueueView
        project="/p/demo"
        revision={4}
        proposals={[
          {
            proposal_id: "P1",
            proposal_key: "PK-ID",
            kind: "new_identity",
            status: "proposed",
            payload: { canonical_name: "柳依依" },
            evidence: "第2章登场",
            confidence: 0.9,
            group_id: "G-PAIR",
            created_at: "2026-11-26T00:00:00Z",
          },
          {
            proposal_id: "P2",
            proposal_key: "PK-LK",
            kind: "new_look",
            status: "proposed",
            payload: { label: "战损" },
            evidence: "第2章受伤",
            confidence: 0.9,
            group_id: "G-PAIR",
            created_at: "2026-11-26T00:00:00Z",
          },
          {
            proposal_id: "P3",
            proposal_key: "PK-KC",
            kind: "kind_change",
            status: "proposed",
            payload: { entity_id: "ENT-PRP-001", from_kind: "prop", to_kind: "character" },
            evidence: "剑灵化形",
            confidence: 0.8,
            created_at: "2026-11-26T00:00:00Z",
          },
        ]}
      />,
    )

    expect(screen.getAllByText("仅人工").length).toBeGreaterThanOrEqual(1)
    fireEvent.click(screen.getByRole("button", { name: "整组采纳" }))

    await waitFor(() => expect(resolveSpy).toHaveBeenCalledTimes(1))
    expect(resolveSpy.mock.calls[0][1]).toMatchObject({
      expected_revision: 4,
      proposal_keys: ["PK-ID", "PK-LK"],
      decision: "accepted",
    })
  })


  test("分镜段编辑器：改 subjects 保留 look_uid，改 shot cast_overrides 保存后重开仍在", async () => {
    const segInitial = {
      segment_id: 1,
      chapter: 1,
      duration_label: "12s",
      duration_sec: 12,
      shot_count: 2,
      full_prompt: "prompt",
      frame_mode: "reference" as const,
      subjects: [
        {
          slot: 1,
          entity_id: "ENT-CHR-001",
          look_uid: "LK-000001",
          look_id: "CHR-001",
          name: "叶飞",
          text_only: false,
        },
      ],
      shots: [
        {
          local_id: 1,
          header: "中景｜固定｜6s",
          description: "叶飞站立",
          dur_sec: 6,
          size: "中景",
          move: "固定",
          cast_overrides: [],
        },
        {
          local_id: 2,
          header: "特写｜固定｜6s",
          description: "叶飞负伤",
          dur_sec: 6,
          size: "特写",
          move: "固定",
          cast_overrides: [{ entity_id: "ENT-CHR-001", look_uid: "LK-000002", evidence: "战损镜头" }],
        },
      ],
    }

    vi.spyOn(api, "getProjectFormat").mockResolvedValue({ ok: false } as never)
    vi.spyOn(api, "getEpisodeScript").mockResolvedValue({ ok: true, chapter: 1, script_content: "【镜 1】中景｜固定｜6s" } as never)
    vi.spyOn(api, "getStoryboardView").mockResolvedValue({ ok: false } as never)
    vi.spyOn(api, "h3Segments").mockResolvedValue({
      ok: true,
      chapter: 1,
      segments: [segInitial],
      count: 1,
      total_shots: 2,
      total_sec: 12,
    } as never)

    const updateCard = vi.spyOn(api, "updateSegmentCard").mockImplementation(async (body) => {
      const updatedSeg = {
        ...segInitial,
        subjects: body.subjects ?? segInitial.subjects,
        shots: segInitial.shots.map((sh, i) => ({
          ...sh,
          cast_overrides: body.shots?.[i]?.cast_overrides ?? sh.cast_overrides,
        })),
      }
      return {
        ok: true,
        chapter: 1,
        segments: [updatedSeg],
        count: 1,
        total_shots: 2,
        total_sec: 12,
        recompiled: true,
      }
    })

    const view = render(
      <ChapterTablePanel
        dramaName="测试"
        project="/p/demo"
        chapters={[{ num: 1, title: "第一章", chars: 500, chapter: 1 }]}
        selectedChapter={1}
        runningChapter={null}
        scriptStatus={{ 1: "done" }}
        assetLists={{ 1: { items: [], revision: 1, identities: [IDENTITY_CHR1], looks: [LOOK_BASE, LOOK_STATE] } }}
        videoModel="seedance25"
        videoModelRule={{
          model: "seedance25",
          label: "Seedance 2.5",
          min_seconds: 4,
          max_seconds: 15,
          preferred_min_seconds: 4,
          preferred_max_seconds: 15,
          fragment_min_seconds: null,
          fragment_max_seconds: null,
          shot_min: 2,
          shot_max: 5,
          target_seconds: null,
        }}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={1}
        initialDetailTab="storyboard"
      />,
    )

    await waitFor(() => expect(view.getByText("叶飞站立")).toBeTruthy())
    fireEvent.click(view.getAllByRole("button", { name: "编辑分镜卡" })[0])
    expect(view.getAllByText(/默认 look \/ 本镜覆盖/)).toHaveLength(2)
    fireEvent.click(view.getByRole("button", { name: /保存分镜卡/ }))

    await waitFor(() => expect(updateCard).toHaveBeenCalledTimes(1))
    const payload = updateCard.mock.calls[0][0]
    expect(payload.subjects?.[0].look_uid).toBe("LK-000001")
    expect(payload.shots?.[1]?.cast_overrides?.[0]?.look_uid).toBe("LK-000002")

    // 保存后重开分镜卡编辑，subjects look_uid 与 shot cast_overrides 仍在
    // （编辑入口已收敛为段头铅笔唯一一处）
    await waitFor(() => expect(view.getAllByRole("button", { name: "编辑分镜卡" })).toHaveLength(1))
    fireEvent.click(view.getAllByRole("button", { name: "编辑分镜卡" })[0])
    expect(view.getAllByText(/本镜覆盖 ×1/)).toHaveLength(1)
  })

  test("AssetRegistryTabs 身份详情提供编辑身份 / 新增身份入口", () => {
    render(
      <AssetRegistryTabs
        project="/p/demo"
        revision={3}
        identities={[IDENTITY_CHR1]}
        looks={[LOOK_BASE, LOOK_STATE]}
        mediaIndex={{}}
        proposals={[]}
        activeTab="identities"
        onTabChange={vi.fn()}
      />,
    )

    const editEntry = screen.getByRole("button", { name: "编辑身份" })
    expect(editEntry).toBeTruthy()
    expect(screen.getByRole("button", { name: "新增身份" })).toBeTruthy()

    fireEvent.click(editEntry)
    expect(screen.getByRole("dialog")).toBeTruthy()
    expect(screen.getByText(/编辑身份 · 叶飞/)).toBeTruthy()
  })

  test("IdentityEditorDialog 改名 / 添加别名 / 确认别名全部走 /api/assets/mutate", async () => {
    const mutateSpy = vi.spyOn(api, "mutateAssets").mockImplementation(async (_project, body) => ({
      revision: body.expected_revision + 1,
      created: [],
      findings: [],
    }))
    const onSaved = vi.fn()
    const identityWithPending: RegistryIdentity = {
      ...IDENTITY_CHR1,
      names: [
        {
          text: "叶飞",
          kind: "canonical",
          source: "script",
          chapter: 1,
          evidence: "主角",
          confidence: 1,
          confirmed: true,
        },
        {
          text: "叶师兄",
          kind: "title",
          source: "script",
          chapter: 2,
          evidence: "同门称呼",
          confidence: 0.6,
          confirmed: false,
        },
      ],
    }

    render(
      <IdentityEditorDialog
        open
        project="/p/demo"
        revision={3}
        identity={identityWithPending}
        identities={[identityWithPending]}
        onOpenChange={vi.fn()}
        onSaved={onSaved}
      />,
    )

    fireEvent.change(screen.getByLabelText("规范名 (canonical_name)"), {
      target: { value: "叶非" },
    })
    fireEvent.click(screen.getByRole("button", { name: "保存名称" }))

    await waitFor(() => expect(mutateSpy).toHaveBeenCalledTimes(1))
    expect(mutateSpy.mock.calls[0][1]).toMatchObject({
      expected_revision: 3,
      ops: [{ op: "update_identity", entity_id: "ENT-CHR-001", patch: { canonical_name: "叶非" } }],
    })

    fireEvent.change(screen.getByLabelText("新别名"), { target: { value: "叶子" } })
    fireEvent.click(screen.getByRole("button", { name: "添加别名" }))

    await waitFor(() => expect(mutateSpy).toHaveBeenCalledTimes(2))
    expect(mutateSpy.mock.calls[1][1]).toMatchObject({
      expected_revision: 4,
      ops: [
        {
          op: "add_name",
          entity_id: "ENT-CHR-001",
          name: { text: "叶子", kind: "alias" },
        },
      ],
    })

    fireEvent.click(screen.getAllByRole("button", { name: "确认" })[0])

    await waitFor(() => expect(mutateSpy).toHaveBeenCalledTimes(3))
    expect(mutateSpy.mock.calls[2][1]).toMatchObject({
      expected_revision: 5,
      ops: [{ op: "confirm_name", entity_id: "ENT-CHR-001", text: "叶师兄" }],
    })
    expect(onSaved).toHaveBeenLastCalledWith(6)
  })

  test("IdentityEditorDialog 选择目标身份并提交 merge_identity", async () => {
    const mutateSpy = vi.spyOn(api, "mutateAssets").mockResolvedValue({
      revision: 4,
      created: [],
      findings: [],
    })
    const otherIdentity: RegistryIdentity = {
      entity_id: "ENT-CHR-002",
      base_code: "CHR-002",
      kind: "character",
      canonical_name: "柳依依",
      names: [],
    }

    render(
      <IdentityEditorDialog
        open
        project="/p/demo"
        revision={3}
        identity={IDENTITY_CHR1}
        identities={[IDENTITY_CHR1, otherIdentity]}
        onOpenChange={vi.fn()}
      />,
    )

    fireEvent.click(screen.getAllByRole("radio")[0])
    fireEvent.click(screen.getByRole("button", { name: "合并身份" }))

    await waitFor(() => expect(mutateSpy).toHaveBeenCalledTimes(1))
    expect(mutateSpy.mock.calls[0][1]).toMatchObject({
      expected_revision: 3,
      ops: [
        {
          op: "merge_identity",
          source_entity_id: "ENT-CHR-001",
          target_entity_id: "ENT-CHR-002",
        },
      ],
    })
  })

  test("IdentityEditorDialog 新增身份派生 entity_id 并提交 add_identity", async () => {
    const mutateSpy = vi.spyOn(api, "mutateAssets").mockResolvedValue({
      revision: 8,
      created: [{ entity_id: "ENT-CHR-010" }],
      findings: [],
    })

    render(
      <IdentityEditorDialog
        open
        project="/p/demo"
        revision={7}
        identity={null}
        identities={[]}
        onOpenChange={vi.fn()}
      />,
    )

    fireEvent.change(screen.getByLabelText("资产代号 (base_code)"), { target: { value: "chr-010" } })
    fireEvent.change(screen.getByLabelText("规范名 (canonical_name)"), {
      target: { value: "陆青" },
    })
    fireEvent.click(screen.getByRole("button", { name: "创建身份" }))

    await waitFor(() => expect(mutateSpy).toHaveBeenCalledTimes(1))
    expect(mutateSpy.mock.calls[0][1]).toMatchObject({
      expected_revision: 7,
      ops: [
        {
          op: "add_identity",
          entity_id: "ENT-CHR-010",
          base_code: "CHR-010",
          kind: "character",
          canonical_name: "陆青",
        },
      ],
    })
  })
})
