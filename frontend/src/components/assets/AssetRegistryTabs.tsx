import * as React from "react"
import { ChevronDown, ChevronUp, Film, Layers, Pencil, Plus, Sparkles, User } from "lucide-react"

import { IdentityEditorDialog } from "@/components/assets/IdentityEditorDialog"
import { LookEditorDialog } from "@/components/assets/LookEditorDialog"
import { MediaGrid } from "@/components/assets/MediaGrid"
import { ProposalQueueView } from "@/components/assets/ProposalQueueView"
import { RefPlanPreview } from "@/components/assets/RefPlanPreview"
import { traitLifecycleText, TRAIT_CATEGORY_LABEL } from "@/components/assets/traitLabels"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import type {
  AssetMediaIndex,
  RegistryIdentity,
  RegistryLook,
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

  const selectedIdentity = React.useMemo(
    () =>
      identities.find((id) => id.entity_id === selectedEntityId) || identities[0] || null,
    [identities, selectedEntityId],
  )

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
          <div className="flex items-center justify-end px-4 pt-3 shrink-0">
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
        {expanded && identities.length > 0 && selectedIdentity ? (
          <div className="px-4 py-3 border-b border-border/50 bg-muted/10 grid grid-cols-1 lg:grid-cols-[260px_1fr] gap-3 shrink-0">
            <div className="flex flex-wrap lg:flex-col gap-1.5 max-h-40 overflow-y-auto pr-1">
              {identities.map((id) => {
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
