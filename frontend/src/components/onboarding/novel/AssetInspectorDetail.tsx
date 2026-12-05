import * as React from "react"
import { PanelRightClose, Pencil, Sparkles, Upload } from "lucide-react"

import type { H3SegmentPayload } from "@/api/streaming"
import { api, mediaObjectUrl, type MediaRole } from "@/api/actions"
import { IdentityEditorDialog } from "@/components/assets/IdentityEditorDialog"
import { LookEditorDialog } from "@/components/assets/LookEditorDialog"
import { notify } from "@/components/onboarding/novel/useAssetMediaActions"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Spinner } from "@/components/ui/spinner"
import { OPTIONAL_VIEW_ROLES_BY_KIND, PRIMARY_VIEW_ROLES_BY_KIND, ROLE_LABEL_MAP, UPSTREAM_SHEET_ROLES_BY_KIND, heroRoleForKind, resolveRolePromptFromItem } from "@/lib/novelFlow/storyboard"
import { absoluteTimeLabel, relativeTimeLabel } from "@/lib/relativeTime"
import { cn } from "@/lib/utils"
import type { AssetListItem, AssetMediaIndex, RegistryIdentity, RegistryLook, RegistryOrganization } from "@/types"

import { appendLookVariation, AssetPromptTab } from "./inspector/AssetPromptTab"
import { AssetProfileTab } from "./inspector/AssetProfileTab"
import { AssetVersionRefsTab } from "./inspector/AssetVersionRefsTab"
import { AssetVisualStage } from "./inspector/AssetVisualStage"
import { selectActiveMediaEntry, selectReferenceEntry, type MediaEntryWithHero } from "./inspector/mediaSelection"

interface AssetInspectorDetailProps {
  asset: AssetListItem
  identities?: RegistryIdentity[]
  looks?: RegistryLook[]
  project?: string
  revision?: number
  mediaIndex?: AssetMediaIndex
  organizations?: Record<string, RegistryOrganization>
  storyboardSegments?: H3SegmentPayload[]
  onJumpChapter?: (chapter: number) => void
  onJumpSegment?: (segmentId: number) => void
  onGenerate?: (asset: AssetListItem) => void
  onReplaceImage?: (asset: AssetListItem, file: File) => void
  isGenerating?: boolean
  canRun?: boolean
  onSaved?: () => void
  onLightbox?: (payload: { url: string; name: string; subtitle?: string }) => void
  onCollapse?: () => void
}

const KIND_LABEL: Record<AssetListItem["kind"], string> = { character: "角色", group: "群像", costume: "服饰", scene: "场景", prop: "道具" }

const TAB_TRIGGER_CLS =
  "h-7 rounded-lg text-ui-label data-[state=active]:bg-primary data-[state=active]:font-semibold data-[state=active]:text-primary-foreground"

const LOOK_PILL_CLS = "cursor-pointer rounded-full border px-2.5 py-1 text-ui-micro transition-colors"
const LOOK_PILL_ACTIVE_CLS = "border-primary bg-primary font-semibold text-primary-foreground"
const LOOK_PILL_IDLE_CLS = "border-border-strong bg-secondary text-muted-foreground hover:text-foreground"
const NEW_LOOK_BTN_CLS =
  "cursor-pointer rounded-full border border-dashed border-border px-2.5 py-1 text-ui-micro text-muted-foreground transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"

export function AssetInspectorDetail({
  asset, identities = [], looks = [], project, revision = 0, mediaIndex = {}, organizations = {},
  storyboardSegments = [], onJumpChapter, onJumpSegment, onGenerate, onReplaceImage,
  isGenerating = false, canRun = true, onSaved, onLightbox, onCollapse,
}: AssetInspectorDetailProps) {
  const replaceInputRef = React.useRef<HTMLInputElement>(null)
  const directLook = React.useMemo(() => looks.find((look) => look.look_id === asset.code && look.status !== "retired") ?? null, [looks, asset.code])
  const identity = React.useMemo(
    () => identities.find((item) => item.entity_id === directLook?.entity_id) ?? identities.find((item) => item.base_code === asset.code) ?? identities.find((item) => item.canonical_name === asset.name),
    [identities, directLook?.entity_id, asset.code, asset.name],
  )
  const assetLooks = React.useMemo(() => (identity ? looks.filter((look) => look.entity_id === identity.entity_id && look.status !== "retired") : []), [identity, looks])
  const defaultLookUid = directLook?.uid ?? assetLooks.find((look) => look.variant_type === "base")?.uid ?? assetLooks[0]?.uid ?? ""
  const [selectedLookUid, setSelectedLookUid] = React.useState(defaultLookUid)
  React.useEffect(() => setSelectedLookUid(defaultLookUid), [asset.code, defaultLookUid])
  const [selectedRole, setSelectedRole] = React.useState<MediaRole>(() => heroRoleForKind(asset.kind))
  React.useEffect(() => setSelectedRole(heroRoleForKind(asset.kind)), [asset.code, asset.kind])
  const [lookEditorOpen, setLookEditorOpen] = React.useState(false)
  const [editingLook, setEditingLook] = React.useState<RegistryLook | null>(null)
  const [identityEditorOpen, setIdentityEditorOpen] = React.useState(false)
  const [mediaActionBusy, setMediaActionBusy] = React.useState(false)
  const [saving, setSaving] = React.useState(false)
  const activeLook = assetLooks.find((look) => look.uid === selectedLookUid) ?? assetLooks[0] ?? null
  const heroRole = heroRoleForKind(asset.kind)
  const primaryRoles = PRIMARY_VIEW_ROLES_BY_KIND[asset.kind]
  const optionalRoles = OPTIONAL_VIEW_ROLES_BY_KIND[asset.kind]
  const upstreamRoles = UPSTREAM_SHEET_ROLES_BY_KIND[asset.kind]
  const allRoles = React.useMemo(() => [...primaryRoles, ...optionalRoles, ...upstreamRoles], [primaryRoles, optionalRoles, upstreamRoles])
  const promptItem = React.useMemo<AssetListItem>(() => ({ ...asset, view_prompts: { ...(asset.view_prompts ?? {}), ...(activeLook?.view_prompts ?? {}) } }), [asset, activeLook?.view_prompts])
  const initialPrompt = React.useMemo(() => appendLookVariation(resolveRolePromptFromItem(promptItem, selectedRole), activeLook, selectedRole), [promptItem, activeLook, selectedRole])
  const editable = Boolean(project) && Boolean(onSaved)
  // 草稿缓存：切 Look/视角保留未保存文本并回填；轮询刷新 initialPrompt 不覆盖 dirty 草稿
  const draftKey = `${asset.code}:${activeLook?.uid ?? ""}:${selectedRole}`
  const draftCacheRef = React.useRef<Record<string, string>>({})
  const [draft, setDraft] = React.useState(initialPrompt)
  const handleDraftChange = React.useCallback((value: string) => {
    draftCacheRef.current[draftKey] = value
    setDraft(value)
  }, [draftKey])
  React.useEffect(() => {
    setDraft(draftCacheRef.current[draftKey] ?? initialPrompt)
  }, [draftKey, initialPrompt])
  const dirty = draft.trim() !== initialPrompt.trim()
  const promptReady = Boolean(draft.trim()) && !asset.prompt_baseline
  const activeRoleMap: AssetMediaIndex[string] = activeLook ? (mediaIndex[activeLook.uid] ?? {}) : {}
  // 视口主条目按 hero → 最新 approved → 最新可用解析，绝不盲取最后一条损坏/已驳回条目
  const activeMediaEntry = activeLook ? selectActiveMediaEntry(mediaIndex[activeLook.uid]?.[selectedRole] ?? [], selectedRole === heroRole) : undefined
  const heroEntry = selectReferenceEntry(activeRoleMap[heroRole] ?? [])
  const heroPreviewUrl = heroEntry?.file ? mediaObjectUrl(heroEntry.file, project) : (asset.image_url || "")
  const appearanceReference = selectReferenceEntry(activeRoleMap.appearance ?? [])
  const fullBodyReference = selectReferenceEntry(activeRoleMap.full_body_proportion ?? [])
  // 全身衍生视角（back/side）统一双参考前置：半身锁脸 + 全身正面锁服制与鞋履
  const needsFullBodyRefs = selectedRole === "back" || selectedRole === "side"
  const backMissingAppearance = needsFullBodyRefs && !appearanceReference
  const backMissingFullBody = needsFullBodyRefs && !fullBodyReference
  const generateDisabled = isGenerating || !canRun || !promptReady || backMissingAppearance || backMissingFullBody
  const previewUrl = activeMediaEntry?.file ? mediaObjectUrl(activeMediaEntry.file, project) : selectedRole === heroRole ? heroPreviewUrl : ""
  const slotLabel = ROLE_LABEL_MAP[selectedRole]
  const hasExistingMedia = Boolean(activeMediaEntry) || (selectedRole === heroRole && Boolean(asset.image_url))
  const pixelQaRoles: readonly MediaRole[] = asset.kind === "character"
    ? ["appearance", "full_body_proportion", "back", "side"]
    : asset.kind === "scene" ? ["location", "location_reverse", "location_high"] : []
  const seenPixelQaMedia = new Set<string>()
  const pixelQaImages = pixelQaRoles.flatMap((role) => {
    const entry = selectReferenceEntry(activeRoleMap[role] ?? [])
    if (!entry || seenPixelQaMedia.has(entry.media_id)) return []
    seenPixelQaMedia.add(entry.media_id)
    return [{ role, mediaId: entry.media_id, url: mediaObjectUrl(entry.file, project) }]
  })
  const affiliation = asset.affiliation ?? identity?.affiliation ?? null
  const availableOrganizations = React.useMemo(() => (asset.organization ? { ...organizations, [asset.organization.org_id]: asset.organization } : organizations), [organizations, asset.organization])
  const organization = affiliation ? availableOrganizations[affiliation.org_id ?? ""] ?? Object.values(availableOrganizations).find((item) => item.name === affiliation.org_name) : undefined
  const rankUniform = affiliation && organization ? organization.rank_uniforms?.find((uniform) => uniform.rank === affiliation.rank) ?? organization.rank_uniforms?.find((uniform) => (affiliation.rank ?? "").includes(uniform.rank) || uniform.rank.includes(affiliation.rank ?? "")) : undefined
  const updated = asset.updated_at || asset.prompt_updated_at || asset.media_updated_at || identity?.updated_at || ""
  const updatedLabel = relativeTimeLabel(updated)
  const updatedTitle = [absoluteTimeLabel(updated), asset.prompt_updated_at ? `提示词 ${relativeTimeLabel(asset.prompt_updated_at)}` : "", asset.media_updated_at ? `出图 ${relativeTimeLabel(asset.media_updated_at)}` : ""].filter(Boolean).join("\n")
  const versionCount = allRoles.reduce((total, role) => total + (activeRoleMap[role]?.length ?? 0), 0)
  const referencedSegments = storyboardSegments.filter((segment) => segment.ref_images?.some((ref) => ref.code === asset.code))
  const backReferences = [
    { label: "半身母图", url: appearanceReference?.file ? mediaObjectUrl(appearanceReference.file, project) : "", missingHint: "暂无半身母图" },
    { label: "全身正面", url: fullBodyReference?.file ? mediaObjectUrl(fullBodyReference.file, project) : "", missingHint: "暂无全身正面" },
  ]
  const actionAsset: AssetListItem = { ...asset, target_role: selectedRole, target_look_uid: activeLook?.uid, target_prompt: draft.trim() }

  const persistPrompt = async (): Promise<boolean> => {
    if (!project || !onSaved) return false
    const next = draft.trim()
    if (!next) {
      notify({ type: "error", msg: "提示词不能为空" })
      return false
    }
    setSaving(true)
    try {
      const res = await api.updateAssetPrompt({ project, code: asset.code, name: asset.name, role: selectedRole, look_uid: activeLook?.uid, prompt: next })
      if (res && res.ok === false) throw new Error(typeof res.error === "string" ? res.error : "保存失败")
      delete draftCacheRef.current[draftKey]
      notify({ type: "success", msg: `「${asset.name}」的${slotLabel}提示词已保存` })
      onSaved()
      return true
    } catch (err) {
      notify({ type: "error", msg: err instanceof Error ? err.message : "保存失败" })
      return false
    } finally {
      setSaving(false)
    }
  }

  // 生成前自动保存：脏草稿先落盘，失败中止生图，绝不拿未保存提示词付费生成
  const handleGenerateClick = async () => {
    if (editable && dirty) {
      const saved = await persistPrompt()
      if (!saved) return
    }
    onGenerate?.(actionAsset)
  }

  const setActiveHero = async (entry: MediaEntryWithHero, role: MediaRole) => {
    if (!project || !activeLook) return
    setMediaActionBusy(true)
    try {
      await api.setAssetHero(project, { lookUid: activeLook.uid, mediaId: entry.media_id })
      notify({ type: "success", msg: `「${asset.name}」的${ROLE_LABEL_MAP[role]}已设为当前主图` })
      onSaved?.()
    } catch (error) {
      notify({ type: "error", msg: error instanceof Error ? error.message : "设置主图失败" })
    } finally {
      setMediaActionBusy(false)
    }
  }

  const openNewLook = () => { setEditingLook(null); setLookEditorOpen(true) }
  const openEditLook = () => { setEditingLook(activeLook); setLookEditorOpen(true) }

  return (
    <Tabs defaultValue="prompt" className="flex h-full min-h-0 flex-col bg-sidebar">
      {/* 区1 · 紧凑头部与造型上下文条 */}
      <div className="shrink-0 border-b border-border bg-sidebar">
        <div className="flex h-12 items-center justify-between gap-2 px-4">
          <div className="flex min-w-0 items-center gap-2">
            <h2 className="text-ui-heading min-w-0 truncate font-semibold tracking-tight text-foreground">{asset.name}</h2>
            <span className="shrink-0 font-mono text-ui-micro text-muted-foreground">{asset.code}</span>
            <span className="shrink-0 rounded-md bg-secondary px-2 py-0.5 text-ui-micro text-body-ink">{KIND_LABEL[asset.kind]}</span>
            {affiliation ? <Badge variant="info" size="sm" className="shrink-0 whitespace-nowrap">{`${affiliation.org_name || organization?.name || "未知组织"} · ${affiliation.rank || "阶层未定"}`}</Badge> : null}
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            {updated && updatedLabel ? <span className="text-ui-micro tabular-nums text-muted-foreground" title={updatedTitle}>{`更新于 ${updatedLabel}`}</span> : null}
            {onCollapse ? <Button size="icon-xs" variant="ghost" className="size-7" aria-label="收起检查器" onClick={onCollapse}><PanelRightClose className="size-3.5" /></Button> : null}
          </div>
        </div>
        {assetLooks.length > 0 || identity ? (
          <div className="flex flex-wrap items-center justify-between gap-2 px-4 pb-2.5">
            <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="造型 / 状态">
              {assetLooks.map((look) => (
                <button
                  key={look.uid} type="button" aria-pressed={activeLook?.uid === look.uid}
                  onClick={() => setSelectedLookUid(look.uid)} title={look.variant_type}
                  className={cn(LOOK_PILL_CLS, activeLook?.uid === look.uid ? LOOK_PILL_ACTIVE_CLS : LOOK_PILL_IDLE_CLS)}
                >
                  {look.label}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-1">
              <Button size="xs" variant="ghost" className="h-6 gap-1 text-ui-micro" onClick={openEditLook} disabled={!project || !activeLook || !onSaved}><Pencil className="size-3" />编辑</Button>
              <button type="button" onClick={openNewLook} disabled={!project || !identity || !onSaved} className={NEW_LOOK_BTN_CLS}>+ 新增造型</button>
            </div>
          </div>
        ) : null}
      </div>

      {/* 区2 · 横向双栏视觉舞台 */}
      <AssetVisualStage
        asset={asset} actionAsset={actionAsset} project={project} activeRoleMap={activeRoleMap}
        selectedRole={selectedRole} heroRole={heroRole} primaryRoles={primaryRoles}
        optionalRoles={optionalRoles} upstreamRoles={upstreamRoles} activeMediaEntry={activeMediaEntry}
        previewUrl={previewUrl} heroPreviewUrl={heroPreviewUrl}
        backMissingAppearance={backMissingAppearance} backMissingFullBody={backMissingFullBody}
        onSelectRole={setSelectedRole} onReplaceImage={onReplaceImage} onLightbox={onLightbox}
        onPickReplaceFile={onReplaceImage ? () => replaceInputRef.current?.click() : undefined}
      />

      {/* 区3 · 三段分栏控制轨 */}
      <div className="shrink-0 border-b border-border bg-sidebar px-4 py-2.5">
        <TabsList className="grid h-9 w-full grid-cols-3 gap-1 rounded-xl border border-border-strong bg-stage-muted p-1">
          <TabsTrigger value="prompt" className={TAB_TRIGGER_CLS}>提示词</TabsTrigger>
          <TabsTrigger value="profile" className={TAB_TRIGGER_CLS}>档案与特征</TabsTrigger>
          <TabsTrigger value="versions" className={TAB_TRIGGER_CLS}>
            版本与引用<span className="ml-1 font-mono text-ui-micro">{versionCount}</span>
          </TabsTrigger>
        </TabsList>
      </div>

      {/* 区4 · 可滚动内容体 */}
      <TabsContent value="prompt" className="min-h-0 flex-1 overflow-y-auto p-4">
        <AssetPromptTab
          assetName={asset.name} slotLabel={slotLabel} draft={draft} editable={editable}
          dirty={dirty} saving={saving} onDraftChange={handleDraftChange} onSave={() => void persistPrompt()}
          backReferences={needsFullBodyRefs ? backReferences : undefined}
          pixelQaImages={pixelQaImages} exportFilenameBase={`${asset.code}-${activeLook?.uid ?? "look"}`}
        />
      </TabsContent>
      <TabsContent value="profile" className="min-h-0 flex-1 overflow-y-auto p-4">
        <AssetProfileTab
          asset={asset} identity={identity} organization={organization} rankUniform={rankUniform}
          canEditIdentity={editable} onEditIdentity={() => setIdentityEditorOpen(true)}
        />
      </TabsContent>
      <TabsContent value="versions" className="min-h-0 flex-1 overflow-y-auto p-4">
        <AssetVersionRefsTab
          asset={asset} project={project} activeRoleMap={activeRoleMap} allRoles={allRoles}
          heroRole={heroRole} heroBusy={mediaActionBusy} referencedSegments={referencedSegments}
          onSelectRole={setSelectedRole} onJumpSegment={onJumpSegment} onJumpChapter={onJumpChapter}
          onSetHero={project ? (entry, role) => void setActiveHero(entry, role) : undefined} onLightbox={onLightbox}
        />
      </TabsContent>

      {/* 区5 · 紧凑底部操作栏：仅当回调存在时渲染（只读契约） */}
      {onGenerate || onReplaceImage ? (
        <div className="flex shrink-0 items-center justify-between gap-2 border-t border-border bg-sidebar px-4 py-3">
          <div className="min-w-0 flex-1 truncate text-ui-micro text-muted-foreground">
            {`当前：${slotLabel}`}{dirty ? " · 将自动保存修改并生成" : ""}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {onReplaceImage ? (
              <Button
                type="button" variant="outline" disabled={!canRun} onClick={() => replaceInputRef.current?.click()}
                className="h-9 shrink-0 gap-1.5 rounded-lg border-border-strong bg-secondary px-3.5 text-foreground hover:bg-accent hover:text-foreground"
              >
                <Upload className="size-3.5" />上传替换
              </Button>
            ) : null}
            {onGenerate ? (
              <Button
                type="button" onClick={() => void handleGenerateClick()} disabled={generateDisabled}
                aria-label={hasExistingMedia ? "重新生成" : "AI 生成"}
                className="h-9 shrink-0 gap-1.5 rounded-lg bg-cta px-4 font-semibold text-cta-foreground hover:bg-cta-hover hover:text-cta-foreground"
              >
                {isGenerating ? <Spinner className="size-3.5" /> : <Sparkles className="size-3.5" />}
                {isGenerating ? "生成中…" : hasExistingMedia ? "重新生成" : "AI 生成"}
              </Button>
            ) : null}
          </div>
          <input
            ref={replaceInputRef} type="file" accept="image/*" className="hidden"
            aria-label={`选择 ${asset.name} 的替换图文件`}
            onChange={(event) => { const file = event.target.files?.[0]; if (file) onReplaceImage?.(actionAsset, file); event.target.value = "" }}
          />
        </div>
      ) : null}

      {project && identity ? (
        <LookEditorDialog open={lookEditorOpen} project={project} revision={revision} identity={identity} look={editingLook} entityLooks={assetLooks} onOpenChange={setLookEditorOpen} onSaved={onSaved} />
      ) : null}
      {project ? (
        <IdentityEditorDialog open={identityEditorOpen} project={project} revision={revision} identity={identity ?? null} identities={identities} organizations={availableOrganizations} onOpenChange={setIdentityEditorOpen} onSaved={onSaved} />
      ) : null}
    </Tabs>
  )
}
