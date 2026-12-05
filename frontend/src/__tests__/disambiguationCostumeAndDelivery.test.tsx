import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, test, vi } from "vitest"

import { api } from "@/api/actions"
import { assetKindLabel, assetViewRolesForKind } from "@/lib/novelFlow/storyboard"
import { AssetRegistryTabs } from "@/components/assets/AssetRegistryTabs"
import { IdentityEditorDialog } from "@/components/assets/IdentityEditorDialog"
import { LookEditorDialog } from "@/components/assets/LookEditorDialog"
import { ProposalQueueView } from "@/components/assets/ProposalQueueView"
import { DeliveryDialog } from "@/components/onboarding/novel/DeliveryDialog"
import type {
  RegistryIdentity,
  RegistryLook,
  RegistryOrganization,
  RegistryProposal,
} from "@/types"

const CHR_1: RegistryIdentity = {
  entity_id: "ENT-CHR-001",
  base_code: "CHR-001",
  kind: "character",
  canonical_name: "张三",
  names: [
    { text: "张三", kind: "canonical", source: "script", chapter: 1, evidence: "", confidence: 1, confirmed: true },
    { text: "三少", kind: "alias", source: "script", chapter: 1, evidence: "", confidence: 0.9, confirmed: true },
    { text: "灰衣少年", kind: "epithet", source: "script", chapter: 1, evidence: "", confidence: 0.5, confirmed: false },
  ],
  distinct_from: ["ENT-CHR-002"],
}

const CHR_2: RegistryIdentity = {
  entity_id: "ENT-CHR-002",
  base_code: "CHR-002",
  kind: "character",
  canonical_name: "李四",
  names: [
    { text: "李四", kind: "canonical", source: "script", chapter: 2, evidence: "", confidence: 1, confirmed: true },
  ],
  distinct_from: ["ENT-CHR-001"],
}

const COS_1: RegistryIdentity = {
  entity_id: "ENT-COS-001",
  base_code: "COS-001",
  kind: "costume",
  canonical_name: "青云宗·外门弟子制式",
  names: [
    { text: "青云宗·外门弟子制式", kind: "canonical", source: "script", chapter: 1, evidence: "", confidence: 1, confirmed: true },
  ],
}

const LOOK_CHR_1: RegistryLook = {
  uid: "LK-000001",
  entity_id: "ENT-CHR-001",
  look_id: "CHR-001",
  variant_type: "base",
  label: "常服",
  from: { chapter: 1, segment: 1 },
  design_text: "青白交领",
  variation_text: "",
  era: null,
  status: "active",
  costume_look_uid: "LK-000010",
}

const LOOK_COS_1: RegistryLook = {
  uid: "LK-000010",
  entity_id: "ENT-COS-001",
  look_id: "COS-001",
  variant_type: "base",
  label: "标准制式",
  from: { chapter: 1, segment: 1 },
  design_text: "青白交领细麻布",
  variation_text: "",
  era: null,
  status: "active",
}

const ORG_1: RegistryOrganization = {
  org_id: "ORG-001",
  name: "青云宗",
  category: "sect",
  chapter: 1,
  aliases: [],
  visual_palette: "青白",
  insignia: "云纹玉佩",
  outsider_contrast_rule: "",
  rank_uniforms: [
    {
      rank: "外门弟子",
      palette: "青白",
      fabric: "细麻布",
      silhouette: "广袖长袍",
      accessories: "腰牌",
      evidence: "原文",
      costume_entity_id: "ENT-COS-001",
      costume_look_uid: "LK-000010",
    },
    {
      rank: "内门弟子",
      palette: "月白",
      fabric: "锦缎",
      silhouette: "窄袖长衫",
      accessories: "玉带",
      evidence: "原文",
    },
  ],
}

describe("Phase 1-4 UI 闭环验证", () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  test("AssetRegistryTabs 展示服饰 (costume) 分类过滤与组织制式 COS-001 徽标及绑定入口", async () => {
    const mutateSpy = vi
      .spyOn(api, "mutateAssets")
      .mockResolvedValueOnce({ revision: 2, created: [{ entity_id: "ENT-COS-002", look_uid: "LK-000011" }], findings: [] })
      .mockResolvedValueOnce({ revision: 3, created: [], findings: [] })

    render(
      <AssetRegistryTabs
        project="/p/demo"
        revision={1}
        identities={[CHR_1, COS_1]}
        looks={[LOOK_CHR_1, LOOK_COS_1]}
        mediaIndex={{}}
        proposals={[]}
        organizations={{ "ORG-001": ORG_1 }}
        activeTab="identities"
        onTabChange={vi.fn()}
      />,
    )

    // 显示 COS-001 绑定徽标与未绑定的生成按钮
    expect(screen.getByRole("button", { name: "COS-001" })).toBeTruthy()
    const bindBtn = screen.getByRole("button", { name: "生成/绑定服饰资产" })
    fireEvent.click(bindBtn)

    await waitFor(() => expect(mutateSpy).toHaveBeenCalledTimes(2))
    expect(mutateSpy.mock.calls[0][1].ops[0]).toMatchObject({
      op: "add_identity",
      kind: "costume",
      base_code: "COS-002",
    })

    // 切换到服饰 (costume) 过滤标签只显示服饰身份
    fireEvent.click(screen.getByRole("button", { name: "服饰 (costume)" }))
    expect(screen.getAllByText("青云宗·外门弟子制式").length).toBeGreaterThanOrEqual(1)
  })

  test("LookEditorDialog 可选择并解绑 costume_look_uid 提交 update_look", async () => {
    const mutateSpy = vi.spyOn(api, "mutateAssets").mockResolvedValue({
      revision: 4,
      created: [],
      findings: [],
    })

    render(
      <LookEditorDialog
        open
        project="/p/demo"
        revision={3}
        identity={CHR_1}
        look={LOOK_CHR_1}
        entityLooks={[LOOK_CHR_1]}
        allLooks={[LOOK_CHR_1, LOOK_COS_1]}
        identities={[CHR_1, COS_1]}
        onOpenChange={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole("combobox", { name: "绑定制式服饰 (costume_look_uid)" }))
    fireEvent.click(await screen.findByRole("option", { name: "不绑定（独立服饰）" }))
    fireEvent.click(screen.getByRole("button", { name: "保存到注册表" }))

    await waitFor(() => expect(mutateSpy).toHaveBeenCalledTimes(1))
    expect(mutateSpy.mock.calls[0][1]).toMatchObject({
      expected_revision: 3,
      ops: [
        {
          op: "update_look",
          look_uid: "LK-000001",
          patch: { costume_look_uid: null },
        },
      ],
    })
  })

  test("ProposalQueueView 点击标记为不同人提交 add_distinct_from + set_proposal(rejected)", async () => {
    const mutateSpy = vi.spyOn(api, "mutateAssets").mockResolvedValue({
      revision: 5,
      created: [],
      findings: [],
    })
    const mergeProposal: RegistryProposal = {
      proposal_id: "PROP-abc",
      proposal_key: "PK-abc",
      kind: "merge",
      status: "proposed",
      payload: {
        source_entity_id: "ENT-CHR-002",
        target_entity_id: "ENT-CHR-001",
        canonical_name: "李四 ⇄ 张三",
      },
      evidence: "同称灰衣少年",
      confidence: 0.5,
      created_at: "2026-12-05T00:00:00Z",
    }

    render(
      <ProposalQueueView
        project="/p/demo"
        revision={4}
        proposals={[mergeProposal]}
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: "标记为不同人" }))
    await waitFor(() => expect(mutateSpy).toHaveBeenCalledTimes(1))
    expect(mutateSpy.mock.calls[0][1]).toMatchObject({
      expected_revision: 4,
      ops: [
        {
          op: "add_distinct_from",
          entity_id: "ENT-CHR-002",
          other_entity_id: "ENT-CHR-001",
        },
        {
          op: "set_proposal",
          proposal_key: "PK-abc",
          status: "rejected",
        },
      ],
    })
  })

  test("IdentityEditorDialog 区分展示 alias/epithet 徽标并支持移除 distinct_from", async () => {
    const mutateSpy = vi.spyOn(api, "mutateAssets").mockResolvedValue({
      revision: 6,
      created: [],
      findings: [],
    })

    render(
      <IdentityEditorDialog
        open
        project="/p/demo"
        revision={5}
        identity={CHR_1}
        identities={[CHR_1, CHR_2]}
        onOpenChange={vi.fn()}
      />,
    )

    expect(screen.getAllByText("专属别名 (alias)").length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText("泛指称谓 (epithet)").length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText("已排除同名实体 (distinct_from)")).toBeTruthy()
    expect(screen.getAllByText("李四").length).toBeGreaterThanOrEqual(1)

    fireEvent.click(screen.getByRole("button", { name: "移除" }))
    await waitFor(() => expect(mutateSpy).toHaveBeenCalledTimes(1))
    expect(mutateSpy.mock.calls[0][1]).toMatchObject({
      expected_revision: 5,
      ops: [
        {
          op: "remove_distinct_from",
          entity_id: "ENT-CHR-001",
          other_entity_id: "ENT-CHR-002",
        },
      ],
    })
  })

  test("DeliveryDialog 支持交付预检 PASS/WARN/FAIL 报告展示与剪映草稿下载", () => {
    const onRunPreflight = vi.fn()
    const onDownloadJianying = vi.fn()

    render(
      <DeliveryDialog
        open
        onOpenChange={vi.fn()}
        episodes={[1]}
        busy={{}}
        formatBusy={{}}
        allFormatBusy={false}
        errors={{}}
        onDownloadJianying={onDownloadJianying}
        onDownloadScriptFormat={vi.fn()}
        onRunPreflight={onRunPreflight}
        preflightReports={{
          1: {
            ok: true,
            project: "/p/demo",
            project_id: "demo",
            chapter: 1,
            status: "blocked",
            blocking: true,
            counts: { blocker: 1, advisory: 1, info: 0, waived: 0, expired: 0, unmapped: 0 },
            groups: [
              {
                namespace: "asset",
                label: "资产",
                blocker: 1,
                items: [
                  {
                    rule_id: "asset.hero.missing",
                    gate: "asset",
                    level: "FAIL",
                    severity: "blocker",
                    namespace: "asset",
                    message: "CHR-001 缺少已过审主母图",
                    hint: "请在媒体页生成或上传主母图",
                  },
                  {
                    rule_id: "script.duration.warn",
                    gate: "script",
                    level: "WARN",
                    severity: "advisory",
                    namespace: "script",
                    message: "第 1 章时长略偏短",
                    fix_action: "补充动作节拍",
                  },
                ],
              },
            ],
            coverage: { asset: "executed" },
            generated_at: "2026-12-05T12:00:00Z",
          },
        }}
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: "交付预检" }))
    expect(onRunPreflight).toHaveBeenCalledWith(1)

    expect(screen.getByText("asset.hero.missing")).toBeTruthy()
    expect(screen.getByText("CHR-001 缺少已过审主母图")).toBeTruthy()
    expect(screen.getByText(/请在媒体页生成或上传主母图/)).toBeTruthy()
    expect(screen.getByText("script.duration.warn")).toBeTruthy()

    fireEvent.click(screen.getByRole("button", { name: "下载剪映草稿" }))
    expect(onDownloadJianying).toHaveBeenCalledWith(1)
  })

  test("costume 类别文案/视角映射与 api.deliveryPreflight 参数透传", async () => {
    expect(assetKindLabel("costume")).toBe("服饰")
    expect(assetViewRolesForKind("costume")).toEqual(["appearance", "back", "detail"])

    const seenBodies: unknown[] = []
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (input instanceof Request) {
        seenBodies.push(await input.clone().json())
      } else {
        seenBodies.push(JSON.parse(String(init?.body || "{}")))
      }
      return new Response(JSON.stringify({ ok: true, status: "pass", blocking: false, groups: [], counts: {} }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    })
    vi.stubGlobal("fetch", fetchMock)
    try {
      await api.deliveryPreflight("/p/demo", 1)
      await api.deliveryPreflight("/p/demo", 2, { fresh: false, write: true })
      expect(fetchMock).toHaveBeenCalledTimes(2)
      expect(seenBodies[0]).toEqual({ project: "/p/demo", chapter: 1, fresh: true, write: false })
      expect(seenBodies[1]).toEqual({ project: "/p/demo", chapter: 2, fresh: false, write: true })
    } finally {
      vi.unstubAllGlobals()
    }
  })
})
