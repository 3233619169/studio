import * as React from "react"
import { Building2, ChevronDown, ChevronUp, Film, Layers, Pencil, Plus, Sparkles, User } from "lucide-react"
import { toast } from "@/components/ui/sonner"

import { api, mediaObjectUrl } from "@/api/actions"
import { IdentityEditorDialog } from "@/components/assets/IdentityEditorDialog"
import { LookEditorDialog } from "@/components/assets/LookEditorDialog"
import { MediaGrid } from "@/components/assets/MediaGrid"
import { ProposalQueueView } from "@/components/assets/ProposalQueueView"
import { RefPlanPreview } from "@/components/assets/RefPlanPreview"
import { traitLifecycleText, TRAIT_CATEGORY_LABEL } from "@/components/assets/traitLabels"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Spinner } from "@/components/ui/spinner"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import type {
  AssetMediaIndex,
  RegistryIdentity,
  RegistryLook,
  RegistryOrganization,
  RegistryOrganizationRankUniform,
  RegistryProposal,
} from "@/types"

export type AssetWorkbenchTab = "identities" | "looks" | "media" | "proposals"

export interface AssetRegistryTabsProps {
  project: string
  revision: number
  identities: RegistryIdentity[]
  looks: RegistryLook[]
  mediaIndex: AssetMediaIndex
  proposals: RegistryProposal[]
  organizations?: Record<string, RegistryOrganization>

  activeTab: AssetWorkbenchTab
  onTabChange: (tab: AssetWorkbenchTab) => void
  onRefresh?: () => Promise<void> | void
  /** 可选：身份页下方的资产图库网格或空态 */
  children?: React.ReactNode
  /** 资产画廊里默认收起四 Tab，只留一行计数；「展开名册」再露出完整工作台 */
  defaultCollapsed?: boolean
  /** 受控折叠态：画廊把「档案库」药丸放进筛选工具栏时由外部持有 */
  collapsed?: boolean
  onCollapsedChange?: (collapsed: boolean) => void
  /** 折叠时不渲染独立横条（触发入口在外部工具栏的药丸按钮上） */
  hideCollapsedBar?: boolean
  /** 收起按钮文案：画廊里叫「返回画廊」，独立使用时保持「收起名册」 */
  collapseLabel?: string
}

interface OrganizationFormState {
  orgId: string
  name: string
  category: NonNullable<RegistryOrganization["category"]>
  visualPalette: string
  insignia: string
  outsiderContrastRule: string
  rankUniformsText: string
}

const EMPTY_ORGANIZATION_FORM: OrganizationFormState = {
  orgId: "",
  name: "",
  category: "sect",
  visualPalette: "",
  insignia: "",
  outsiderContrastRule: "",
  rankUniformsText: "",
}

function rankUniformLine(uniform: RegistryOrganizationRankUniform): string {
  return [
    uniform.rank,
    uniform.palette ?? "",
    uniform.fabric ?? "",
    uniform.silhouette ?? "",
    uniform.accessories ?? "",
    uniform.evidence ?? "",
  ].join(" | ").replace(/(?:\s*\|\s*){5}$/, "")
}

function parseRankUniforms(text: string): RegistryOrganizationRankUniform[] {
  return text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean).map((line) => {
    const [rank, palette = "", fabric = "", silhouette = "", accessories = "", evidence = ""] =
      line.split("|").map((part) => part.trim())
    return { rank, palette, fabric, silhouette, accessories, evidence }
  }).filter((uniform) => uniform.rank)
}

/**
 * 资产页四 tab 工作台：身份 / 造型 / 媒体 / 提案。
 * 身份详情展示 names / marks / looks；造型编辑通过 LookEditorDialog 直走 `/api/assets/mutate`。
 */
export function AssetRegistryTabs({
  project,
  revision,
  identities,
  looks,
  mediaIndex,
  proposals,
  organizations = {},

  activeTab,
  onTabChange,
  onRefresh,
  children,
  defaultCollapsed = false,
  collapsed: collapsedProp,
  onCollapsedChange,
  hideCollapsedBar = false,
  collapseLabel = "收起名册",
}: AssetRegistryTabsProps) {
  const [expandedLocal, setExpandedLocal] = React.useState(!defaultCollapsed)
  const expanded = collapsedProp === undefined ? expandedLocal : !collapsedProp
  const setExpanded = React.useCallback(
    (next: boolean) => {
      setExpandedLocal(next)
      onCollapsedChange?.(!next)
    },
    [onCollapsedChange],
  )
  const collapse = () => {
    onTabChange("identities")
    setExpanded(false)
  }
  const [selectedEntityId, setSelectedEntityId] = React.useState<string | null>(null)
  const [editingLook, setEditingLook] = React.useState<{
    identity: RegistryIdentity
    look: RegistryLook | null
  } | null>(null)

  const [identityEditor, setIdentityEditor] = React.useState<{
    identity: RegistryIdentity | null
  } | null>(null)
  const [organizationEditorOpen, setOrganizationEditorOpen] = React.useState(false)
  const [organizationForm, setOrganizationForm] = React.useState<OrganizationFormState>(EMPTY_ORGANIZATION_FORM)
  const [organizationBusy, setOrganizationBusy] = React.useState(false)
  const [kindFilter, setKindFilter] = React.useState<"all" | RegistryIdentity["kind"]>("all")
  const [bindingUniformKey, setBindingUniformKey] = React.useState<string | null>(null)

  const filteredIdentities = React.useMemo(
    () =>
      kindFilter === "all"
        ? identities
        : identities.filter((id) => id.kind === kindFilter),
    [identities, kindFilter],
  )

  const selectedIdentity = React.useMemo(
    () =>
      filteredIdentities.find((id) => id.entity_id === selectedEntityId) ||
      filteredIdentities[0] ||
      identities.find((id) => id.entity_id === selectedEntityId) ||
      identities[0] ||
      null,
    [filteredIdentities, identities, selectedEntityId],
  )

  const identityById = React.useMemo(
    () => new Map(identities.map((id) => [id.entity_id, id])),
    [identities],
  )

  const lookByUid = React.useMemo(
    () => new Map(looks.map((lk) => [lk.uid, lk])),
    [looks],
  )

  const createAndBindCostume = async (
    organization: RegistryOrganization,
    uniform: RegistryOrganizationRankUniform,
  ) => {
    const key = `${organization.org_id}:${uniform.rank}`
    setBindingUniformKey(key)
    try {
      const maxNo = identities.reduce((max, id) => {
        const m = /^COS-(\d+)$/.exec(id.base_code)
        return m ? Math.max(max, Number(m[1])) : max
      }, 0)
      const cosCode = `COS-${String(maxNo + 1).padStart(3, "0")}`
      const cosEntityId = `ENT-${cosCode}`
      const cosName = `${organization.name}·${uniform.rank}制式`
      const cosDesign = [
        uniform.palette ? `配色：${uniform.palette}` : "",
        uniform.fabric ? `面料：${uniform.fabric}` : "",
        uniform.silhouette ? `版型：${uniform.silhouette}` : "",
        uniform.accessories ? `配饰：${uniform.accessories}` : "",
        organization.insignia ? `徽记：${organization.insignia}` : "",
      ]
        .filter(Boolean)
        .join("；")
      const createdRes = await api.mutateAssets(project, {
        expected_revision: revision,
        ops: [
          {
            op: "add_identity",
            entity_id: cosEntityId,
            base_code: cosCode,
            kind: "costume",
            canonical_name: cosName,
          },
          {
            op: "add_look",
            entity_id: cosEntityId,
            variant_type: "base",
            label: "标准制式",
            from: { chapter: 1, segment: 1 },
            design_text: cosDesign,
            fact_status: "script",
          },
        ],
      })
      const rawLookUid = (createdRes.created ?? []).find((item) => typeof item.look_uid === "string")?.look_uid
      const createdLookUid: string | null = typeof rawLookUid === "string" ? rawLookUid : null
      await api.mutateAssets(project, {
        expected_revision: createdRes.revision,
        ops: [
          {
            op: "upsert_organization",
            organization: {
              ...organization,
              rank_uniforms: (organization.rank_uniforms ?? []).map((row) =>
                row.rank === uniform.rank
                  ? {
                      ...row,
                      costume_entity_id: cosEntityId,
                      costume_look_uid: createdLookUid,
                    }
                  : row,
              ),
            },
          },
        ],
      })
      toast.success(`已创建并绑定服饰资产 ${cosCode}（${cosName}）`)
      setKindFilter("all")
      setSelectedEntityId(cosEntityId)
      await onRefresh?.()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "生成/绑定服饰资产失败")
    } finally {
      setBindingUniformKey(null)
    }
  }

  const looksByEntity = React.useMemo(() => {
    const map = new Map<string, RegistryLook[]>()
    for (const lk of looks) {
      const arr = map.get(lk.entity_id) || []
      arr.push(lk)
      map.set(lk.entity_id, arr)
    }
    return map
  }, [looks])

  const selectedLooks = selectedIdentity ? looksByEntity.get(selectedIdentity.entity_id) || [] : []
  const pendingProposalsCount = proposals.filter((p) => p.status === "proposed").length

  const openNewOrganization = () => {
    const maxNo = Object.keys(organizations).reduce((max, orgId) => {
      const matched = /^ORG-(\d+)$/.exec(orgId)
      return matched ? Math.max(max, Number(matched[1])) : max
    }, 0)
    setOrganizationForm({ ...EMPTY_ORGANIZATION_FORM, orgId: `ORG-${String(maxNo + 1).padStart(3, "0")}` })
    setOrganizationEditorOpen(true)
  }

  const openEditOrganization = (organization: RegistryOrganization) => {
    setOrganizationForm({
      orgId: organization.org_id,
      name: organization.name,
      category: organization.category ?? "sect",
      visualPalette: organization.visual_palette ?? "",
      insignia: organization.insignia ?? "",
      outsiderContrastRule: organization.outsider_contrast_rule ?? "",
      rankUniformsText: (organization.rank_uniforms ?? []).map(rankUniformLine).join("\n"),
    })
    setOrganizationEditorOpen(true)
  }

  const saveOrganization = async () => {
    const name = organizationForm.name.trim()
    if (!name) {
      toast.error("请填写组织名称")
      return
    }
    const rankUniforms = parseRankUniforms(organizationForm.rankUniformsText)
    if (rankUniforms.length === 0) {
      toast.error("请至少填写一个阶层制式")
      return
    }
    const existing = organizations[organizationForm.orgId]
    const organization: RegistryOrganization = {
      ...(existing ?? {}),
      org_id: organizationForm.orgId,
      name,
      category: organizationForm.category,
      chapter: existing?.chapter ?? 1,
      aliases: existing?.aliases ?? [],
      visual_palette: organizationForm.visualPalette.trim(),
      insignia: organizationForm.insignia.trim(),
      outsider_contrast_rule: organizationForm.outsiderContrastRule.trim(),
      rank_uniforms: rankUniforms,
    }
    setOrganizationBusy(true)
    try {
      await api.mutateAssets(project, {
        expected_revision: revision,
        ops: [{ op: "upsert_organization", organization }],
      })
      toast.success(`已保存组织「${name}」`)
      setOrganizationEditorOpen(false)
      await onRefresh?.()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "保存组织失败")
    } finally {
      setOrganizationBusy(false)
    }
  }

  return (
    <Tabs
      value={activeTab}
      onValueChange={(v) => onTabChange(v as AssetWorkbenchTab)}
      className="flex flex-col flex-1 min-h-0"
    >
      {expanded ? (
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 border-b border-border/60 bg-muted/20 shrink-0">
          <TabsList className="h-8 p-1 bg-muted/60 border border-border/40">
            <TabsTrigger value="identities" className="text-ui-micro gap-1.5 h-6 cursor-pointer">
              <User className="size-3" />
              <span>身份</span>
              <Badge variant="secondary" size="sm" className="font-mono text-ui-micro">
                {identities.length}
              </Badge>
            </TabsTrigger>
            <TabsTrigger value="looks" className="text-ui-micro gap-1.5 h-6 cursor-pointer">
              <Layers className="size-3" />
              <span>造型</span>
              <Badge variant="secondary" size="sm" className="font-mono text-ui-micro">
                {looks.length}
              </Badge>
            </TabsTrigger>
            <TabsTrigger value="media" className="text-ui-micro gap-1.5 h-6 cursor-pointer">
              <Film className="size-3" />
              <span>媒体</span>
              <Badge variant="secondary" size="sm" className="font-mono text-ui-micro">
                {Object.keys(mediaIndex).length}
              </Badge>
            </TabsTrigger>
            <TabsTrigger value="proposals" className="text-ui-micro gap-1.5 h-6 cursor-pointer">
              <Sparkles className="size-3" />
              <span>提案</span>
              {pendingProposalsCount > 0 ? (
                <Badge variant="info" size="sm" className="font-mono text-ui-micro">
                  {pendingProposalsCount}
                </Badge>
              ) : (
                <Badge variant="secondary" size="sm" className="font-mono text-ui-micro">
                  {proposals.length}
                </Badge>
              )}
            </TabsTrigger>
          </TabsList>

          <div className="flex items-center gap-2">
            <span className="text-ui-micro font-mono text-muted-foreground">rev {revision}</span>
            <Button
              size="xs"
              variant="ghost"
              onClick={collapse}
              className="text-ui-micro h-6 gap-1 text-muted-foreground hover:text-foreground cursor-pointer"
            >
              {collapseLabel}
              <ChevronUp className="size-3" />
            </Button>
          </div>
        </div>
      ) : hideCollapsedBar ? null : (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 px-4 py-2">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <span className="text-ui-label font-semibold text-foreground">身份档案</span>
            <span className="text-ui-micro text-muted-foreground">
              {`身份 ${identities.length} · 造型 ${looks.length} · 媒体 ${Object.keys(mediaIndex).length} · 提案 ${proposals.length}`}
            </span>
          </div>
          <Button
            size="xs"
            variant="ghost"
            onClick={() => setExpanded(true)}
            className="text-ui-micro h-6 gap-1 text-muted-foreground hover:text-foreground cursor-pointer"
          >
            展开名册
            <ChevronDown className="size-3" />
          </Button>
        </div>
      )}

      {/* Tab 1: 身份 + 详情（含 names / marks / looks）+ 既有的章节图库 */}
      <TabsContent value="identities" className="flex flex-col flex-1 min-h-0 mt-0">
        {expanded ? (
          <div className="flex flex-wrap items-center justify-between gap-2 px-4 pt-3 shrink-0">
            <div className="flex flex-wrap items-center gap-1" role="group" aria-label="身份类型筛选">
              {(
                [
                  { value: "all", label: "全部" },
                  { value: "character", label: "角色" },
                  { value: "costume", label: "服饰 (costume)" },
                  { value: "scene", label: "场景" },
                  { value: "prop", label: "道具" },
                  { value: "group", label: "群像" },
                ] as const
              ).map((tab) => (
                <Button
                  key={tab.value}
                  size="xs"
                  variant={kindFilter === tab.value ? "default" : "outline"}
                  onClick={() => setKindFilter(tab.value)}
                  className="h-6 cursor-pointer"
                >
                  {tab.label}
                </Button>
              ))}
            </div>
            <Button
              size="xs"
              variant="outline"
              onClick={() => setIdentityEditor({ identity: null })}
              className="h-6 gap-1 cursor-pointer"
            >
              <Plus className="size-3" />
              <span>新增身份</span>
            </Button>
          </div>
        ) : null}
        {expanded && activeTab === "identities" ? (
          <section className="mx-4 mt-3 rounded-lg border border-border/60 bg-muted/10 p-3 text-ui-micro space-y-2 shrink-0">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 font-semibold text-foreground">
                <Building2 className="size-3.5 text-muted-foreground" />
                宗门 / 家族制式档案
                <Badge variant="secondary" size="sm">{Object.keys(organizations).length}</Badge>
              </div>
              <Button size="xs" variant="outline" onClick={openNewOrganization} className="h-6 gap-1 cursor-pointer">
                <Plus className="size-3" />新增组织
              </Button>
            </div>
            {Object.keys(organizations).length === 0 ? (
              <p className="text-muted-foreground">暂无组织制式；提取资产后可在这里补充同宗同阶制服与外来者排异规则。</p>
            ) : (
              <div className="grid grid-cols-1 gap-2 lg:grid-cols-2">
                {Object.entries(organizations).map(([orgId, organization]) => (
                  <div key={orgId} className="rounded border border-border/50 bg-background/70 p-2 space-y-1">
                    <div className="flex flex-wrap items-center justify-between gap-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-medium text-foreground">{organization.name}</span>
                        <Badge variant="outline" size="sm">{organization.category ?? "sect"}</Badge>
                        <span className="font-mono text-muted-foreground">{orgId}</span>
                      </div>
                      <Button size="xs" variant="ghost" onClick={() => openEditOrganization(organization)} className="h-6 cursor-pointer">
                        <Pencil className="size-3" />编辑
                      </Button>
                    </div>
                    <div className="text-muted-foreground">主色：{organization.visual_palette || "—"}</div>
                    <div className="text-muted-foreground">徽记：{organization.insignia || "—"}</div>
                    <div className="text-muted-foreground">外来者排异：{organization.outsider_contrast_rule || "—"}</div>
                    <div className="space-y-1">
                      {(organization.rank_uniforms ?? []).map((uniform) => {
                        const cosIdent = uniform.costume_entity_id
                          ? identityById.get(uniform.costume_entity_id)
                          : undefined
                        const cosLook = uniform.costume_look_uid
                          ? lookByUid.get(uniform.costume_look_uid)
                          : undefined
                        const cosMediaList = cosLook
                          ? mediaIndex[cosLook.uid]?.appearance ?? []
                          : []
                        const cosMedia =
                          cosMediaList.find((m) => m.is_hero && m.integrity === "ok") ||
                          cosMediaList.find((m) => m.integrity === "ok")
                        const bindKey = `${organization.org_id}:${uniform.rank}`
                        return (
                          <div
                            key={uniform.rank}
                            className="flex flex-wrap items-center justify-between gap-2 rounded border border-border/40 bg-muted/20 px-1.5 py-1"
                          >
                            <div className="min-w-0">
                              <span className="font-medium text-foreground">{uniform.rank}</span>
                              <span className="text-muted-foreground">
                                {` · ${uniform.palette || "—"} · ${uniform.fabric || "—"} · ${uniform.silhouette || "—"}`}
                              </span>
                              {uniform.accessories ? (
                                <span className="text-muted-foreground">{` · 配饰 ${uniform.accessories}`}</span>
                              ) : null}
                            </div>
                            {cosIdent ? (
                              <div className="flex items-center gap-1.5 shrink-0">
                                {cosMedia ? (
                                  <img
                                    src={mediaObjectUrl(project, cosMedia.object_id)}
                                    alt={cosIdent.canonical_name}
                                    className="size-6 rounded object-cover border border-border/50"
                                  />
                                ) : null}
                                <Button
                                  size="xs"
                                  variant="secondary"
                                  onClick={() => {
                                    setKindFilter("all")
                                    setSelectedEntityId(cosIdent.entity_id)
                                  }}
                                  className="h-6 font-mono cursor-pointer"
                                >
                                  {cosIdent.base_code}
                                </Button>
                              </div>
                            ) : (
                              <Button
                                size="xs"
                                variant="outline"
                                disabled={bindingUniformKey === bindKey}
                                onClick={() => void createAndBindCostume(organization, uniform)}
                                className="h-6 shrink-0 cursor-pointer"
                              >
                                {bindingUniformKey === bindKey ? <Spinner className="size-3" /> : null}
                                生成/绑定服饰资产
                              </Button>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  </div>
                ))}
              </div>
            )}
            {organizationEditorOpen ? (
              <div className="space-y-2 rounded border border-primary/40 bg-background p-2.5">
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-[1fr_140px]">
                  <div className="space-y-1">
                    <Label htmlFor="organization-name" className="text-ui-micro">组织名称</Label>
                    <Input id="organization-name" value={organizationForm.name} onChange={(event) => setOrganizationForm((current) => ({ ...current, name: event.target.value }))} placeholder="如：玄天宗" />
                  </div>
                  <div className="space-y-1">
                    <Label className="text-ui-micro">类别</Label>
                    <Select value={organizationForm.category} onValueChange={(value) => setOrganizationForm((current) => ({ ...current, category: value as OrganizationFormState["category"] }))}>
                      <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="sect">宗门</SelectItem>
                        <SelectItem value="clan">家族</SelectItem>
                        <SelectItem value="institution">机构</SelectItem>
                        <SelectItem value="faction">势力</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <div className="space-y-1">
                    <Label htmlFor="organization-palette" className="text-ui-micro">视觉主色</Label>
                    <Input id="organization-palette" value={organizationForm.visualPalette} onChange={(event) => setOrganizationForm((current) => ({ ...current, visualPalette: event.target.value }))} placeholder="如：粗布灰、墨绿" />
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="organization-insignia" className="text-ui-micro">宗门徽记</Label>
                    <Input id="organization-insignia" value={organizationForm.insignia} onChange={(event) => setOrganizationForm((current) => ({ ...current, insignia: event.target.value }))} placeholder="如：灰莲纹袖标" />
                  </div>
                </div>
                <div className="space-y-1">
                  <Label htmlFor="organization-outsider-rule" className="text-ui-micro">外来者视觉排异规则</Label>
                  <Input id="organization-outsider-rule" value={organizationForm.outsiderContrastRule} onChange={(event) => setOrganizationForm((current) => ({ ...current, outsiderContrastRule: event.target.value }))} placeholder="如：访客使用暖褐色，不得佩戴灰莲徽记" />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="organization-ranks" className="text-ui-micro">阶层制式（每行：阶层 | 主色 | 面料 | 版型 | 配饰 | 依据）</Label>
                  <textarea id="organization-ranks" value={organizationForm.rankUniformsText} onChange={(event) => setOrganizationForm((current) => ({ ...current, rankUniformsText: event.target.value }))} placeholder={"杂役弟子 | 灰色 | 粗布 | 短打窄袖 | 无 | 原著"} className="min-h-[72px] w-full resize-y rounded-lg border border-border bg-background px-2.5 py-2 text-ui-micro leading-relaxed outline-none focus:border-primary" />
                </div>
                <div className="flex justify-end gap-2">
                  <Button size="xs" variant="outline" onClick={() => setOrganizationEditorOpen(false)} disabled={organizationBusy} className="h-7 cursor-pointer">取消</Button>
                  <Button size="xs" onClick={() => void saveOrganization()} disabled={organizationBusy} className="h-7 gap-1 cursor-pointer">
                    {organizationBusy ? <Spinner className="size-3" /> : null}保存组织
                  </Button>
                </div>
              </div>
            ) : null}
          </section>
        ) : null}
        {expanded && identities.length > 0 && selectedIdentity ? (
          <div className="px-4 py-3 border-b border-border/50 bg-muted/10 grid grid-cols-1 lg:grid-cols-[260px_1fr] gap-3 shrink-0">
            <div className="flex flex-wrap lg:flex-col gap-1.5 max-h-40 overflow-y-auto pr-1">
              {filteredIdentities.map((id) => {
                const active = id.entity_id === selectedIdentity.entity_id
                return (
                  <button
                    key={id.entity_id}
                    type="button"
                    onClick={() => setSelectedEntityId(id.entity_id)}
                    className={`text-left px-2.5 py-1.5 rounded-lg border text-ui-micro transition cursor-pointer flex items-center justify-between gap-2 ${
                      active
                        ? "border-primary bg-primary/10 text-foreground font-medium"
                        : "border-border/60 bg-card hover:bg-muted/40 text-muted-foreground"
                    }`}
                  >
                    <span className="truncate">{id.canonical_name}</span>
                    <span className="font-mono shrink-0">{id.base_code}</span>
                  </button>
                )
              })}
            </div>

            <div className="rounded-lg border border-border/70 bg-card p-3 space-y-2 text-ui-micro">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="text-ui-label font-semibold text-foreground">
                    {selectedIdentity.canonical_name}
                  </span>
                  <Badge variant="outline" size="sm" className="font-mono">
                    {selectedIdentity.entity_id}
                  </Badge>
                  <Badge variant="secondary" size="sm">
                    {selectedIdentity.kind}
                  </Badge>
                  {selectedIdentity.affiliation ? (
                    <Badge variant="info" size="sm">
                      {`${selectedIdentity.affiliation.org_name || "未知组织"} · ${selectedIdentity.affiliation.rank || "阶层未定"} · ${selectedIdentity.affiliation.membership_status || "unknown"}`}
                    </Badge>
                  ) : null}
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <Button
                    size="xs"
                    variant="outline"
                    onClick={() => setIdentityEditor({ identity: selectedIdentity })}
                    className="h-6 gap-1 cursor-pointer"
                  >
                    <Pencil className="size-3" />
                    <span>编辑身份</span>
                  </Button>
                  {!selectedIdentity.no_portrait && selectedIdentity.kind !== "voice" ? (
                    <Button
                      size="xs"
                      variant="outline"
                      onClick={() => setEditingLook({ identity: selectedIdentity, look: null })}
                      className="h-6 gap-1 cursor-pointer"
                    >
                      <Plus className="size-3" />
                      <span>新增造型</span>
                    </Button>
                  ) : null}
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-2">
                <div className="rounded border border-border/50 bg-muted/15 p-2 space-y-1">
                  <div className="font-medium text-muted-foreground">名册与别名 (names)</div>
                  <div className="flex flex-wrap gap-1">
                    {(selectedIdentity.names || []).map((n, i) => (
                      <Badge key={i} variant={n.confirmed ? "secondary" : "outline"} size="sm">
                        {`${n.text} (${n.kind})`}
                      </Badge>
                    ))}
                  </div>
                </div>
                <div className="rounded border border-border/50 bg-muted/15 p-2 space-y-1">
                  <div className="font-medium text-muted-foreground">连续性印记 (marks)</div>
                  {(selectedIdentity.marks || []).length === 0 ? (
                    <span className="text-muted-foreground">暂无永久/阶段印记</span>
                  ) : (
                    <div className="flex flex-wrap gap-1">
                      {(selectedIdentity.marks || []).map((m) => (
                        <Badge key={m.mark_id} variant={m.clear ? "outline" : "info"} size="sm">
                          {`${m.mark_id}: ${m.label}`}
                        </Badge>
                      ))}
                    </div>
                  )}
                </div>
                <div className="rounded border border-border/50 bg-muted/15 p-2 space-y-1">
                  <div className="font-medium text-muted-foreground">
                    持久特征 (traits · {(selectedIdentity.traits || []).length})
                  </div>
                  {(selectedIdentity.traits || []).length === 0 ? (
                    <span className="text-muted-foreground">暂无跨章持久特征</span>
                  ) : (
                    <div className="space-y-1">
                      {(selectedIdentity.traits || []).map((t) => (
                        <div key={t.trait_id} className="rounded border border-border/50 bg-background px-1.5 py-1">
                          <div className="flex flex-wrap items-center gap-1">
                            <span className="font-mono text-muted-foreground">{t.trait_id}</span>
                            <Badge variant="secondary" size="sm">
                              {TRAIT_CATEGORY_LABEL[t.category] ?? t.category}
                            </Badge>
                            <span className="text-foreground">{t.label_cn}</span>
                            {t.requires_full_body ? (
                              <Badge variant="info" size="sm">R2 全身</Badge>
                            ) : null}
                          </div>
                          <div className="text-muted-foreground">
                            {traitLifecycleText(t)}
                            {t.visual_cue_cn ? ` · ${t.visual_cue_cn}` : ""}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                  {selectedIdentity.prompt_locks?.behavior_cn ? (
                    <div className="text-muted-foreground">行为锁：{selectedIdentity.prompt_locks.behavior_cn}</div>
                  ) : null}
                </div>
                <div className="rounded border border-border/50 bg-muted/15 p-2 space-y-1">
                  <div className="font-medium text-muted-foreground">所属造型 (looks · {selectedLooks.length})</div>
                  <div className="flex flex-wrap gap-1">
                    {selectedLooks.map((lk) => (
                      <button
                        key={lk.uid}
                        type="button"
                        onClick={() => setEditingLook({ identity: selectedIdentity, look: lk })}
                        className="rounded border border-border/70 bg-background px-1.5 py-0.5 hover:border-primary cursor-pointer"
                      >
                        {`${lk.look_id} · ${lk.label}`}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          </div>
        ) : null}
        {children}
      </TabsContent>

      {/* Tab 2: 造型编辑器列表 */}
      <TabsContent value="looks" className="flex-1 min-h-0 overflow-y-auto p-4 mt-0 space-y-3">
        {identities.length === 0 ? (
          <div className="rounded-xl border border-dashed p-8 text-center text-ui-label text-muted-foreground">
            请先通过提取提案建立 v2 身份/造型档案
          </div>
        ) : (
          identities.map((id) => {
            const idLooks = looksByEntity.get(id.entity_id) || []
            return (
              <div key={id.entity_id} className="rounded-xl border border-border/70 bg-card p-3.5 space-y-2">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2 text-ui-label font-semibold">
                    <span>{id.canonical_name}</span>
                    <Badge variant="outline" size="sm" className="font-mono">
                      {id.base_code}
                    </Badge>
                  </div>
                  {!id.no_portrait && id.kind !== "voice" ? (
                    <Button
                      size="xs"
                      variant="outline"
                      onClick={() => setEditingLook({ identity: id, look: null })}
                      className="h-7 gap-1 cursor-pointer"
                    >
                      <Plus className="size-3" />
                      <span>新增造型</span>
                    </Button>
                  ) : null}
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2">
                  {idLooks.map((lk) => (
                    <div
                      key={lk.uid}
                      className="rounded-lg border border-border/60 bg-muted/15 p-2.5 text-ui-micro space-y-1 flex flex-col justify-between"
                    >
                      <div className="space-y-1">
                        <div className="flex items-center justify-between gap-1.5">
                          <span className="font-medium text-foreground">{`${lk.look_id} · ${lk.label}`}</span>
                          <Badge variant="secondary" size="sm">
                            {lk.variant_type}
                          </Badge>
                        </div>
                        <div className="text-muted-foreground">
                          {`ch.${lk.from?.chapter ?? 1}${lk.from?.segment ? ` seg.${lk.from.segment}` : ""}`}
                          {lk.era ? ` · era=${lk.era}` : ""}
                        </div>
                        {lk.variation_text || lk.design_text ? (
                          <p className="text-body-ink line-clamp-2">
                            {lk.variation_text || lk.design_text}
                          </p>
                        ) : null}
                      </div>
                      <div className="flex justify-end pt-1">
                        <Button
                          size="xs"
                          variant="ghost"
                          onClick={() => setEditingLook({ identity: id, look: lk })}
                          className="h-6 text-ui-micro cursor-pointer"
                        >
                          编辑造型
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )
          })
        )}
      </TabsContent>

      {/* Tab 3: 媒体分组（审图 / hero / 上传替换 / ref_plan 预览） */}
      <TabsContent value="media" className="flex-1 min-h-0 overflow-y-auto p-4 mt-0 space-y-3">
        <MediaGrid
          project={project}
          identities={identities}
          looks={looks}
          mediaIndex={mediaIndex}
          onRefresh={onRefresh}
          renderPreview={(look) => (
            <RefPlanPreview
              look={look}
              looks={looks}
              mediaIndex={mediaIndex}
              identity={identities.find((id) => id.entity_id === look.entity_id) || null}
            />
          )}
        />
      </TabsContent>

      {/* Tab 4: 提取提案队列 */}
      <TabsContent value="proposals" className="flex-1 min-h-0 overflow-y-auto p-4 mt-0">
        <ProposalQueueView
          project={project}
          revision={revision}
          proposals={proposals}
          onResolved={async () => {
            await onRefresh?.()
          }}
        />
      </TabsContent>

      <IdentityEditorDialog
        open={identityEditor !== null}
        project={project}
        revision={revision}
        identity={identityEditor?.identity ?? null}
        identities={identities}
        organizations={organizations}
        onOpenChange={(isOpen) => {
          if (!isOpen) setIdentityEditor(null)
        }}
        onSaved={async () => {
          await onRefresh?.()
        }}
      />

      <LookEditorDialog
        open={editingLook !== null}
        project={project}
        revision={revision}
        identity={editingLook?.identity ?? null}
        look={editingLook?.look ?? null}
        entityLooks={editingLook ? looksByEntity.get(editingLook.identity.entity_id) || [] : []}
        allLooks={looks}
        identities={identities}
        onOpenChange={(isOpen) => {
          if (!isOpen) setEditingLook(null)
        }}
        onSaved={async () => {
          await onRefresh?.()
        }}
      />


    </Tabs>
  )
}
