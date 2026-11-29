import * as React from "react"
import { Check, Copy, Download, Fingerprint, ImageIcon, Maximize2, PanelRightClose, Pencil, Plus, Sparkles, Star, Upload } from "lucide-react"

import type { H3SegmentPayload } from "@/api/streaming"
import { api, mediaObjectUrl, type MediaRole } from "@/api/actions"
import { IdentityEditorDialog } from "@/components/assets/IdentityEditorDialog"
import { LookEditorDialog } from "@/components/assets/LookEditorDialog"
import { traitLifecycleText, TRAIT_CATEGORY_LABEL } from "@/components/assets/traitLabels"
import { MediaGrid } from "@/components/assets/MediaGrid"
import { notify } from "@/components/onboarding/novel/useAssetMediaActions"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Spinner } from "@/components/ui/spinner"
import { plainPromptText } from "@/lib/promptText"
import {
  heroRoleForKind,
  OPTIONAL_VIEW_ROLES_BY_KIND,
  PRIMARY_VIEW_ROLES_BY_KIND,
  resolveRolePromptFromItem,
  ROLE_ASPECT_HINT,
  ROLE_LABEL_MAP,
  UPSTREAM_SHEET_ROLES_BY_KIND,
} from "@/lib/novelFlow"
import { absoluteTimeLabel, relativeTimeLabel } from "@/lib/relativeTime"
import { cn } from "@/lib/utils"
import type { AssetListItem, AssetMediaIndex, AssetMediaItemResponse, RegistryIdentity, RegistryLook, RegistryOrganization } from "@/types"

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
  onLightbox?: (asset: AssetListItem) => void
  onCollapse?: () => void
}

const KIND_LABEL: Record<AssetListItem["kind"], string> = {
  character: "角色",
  group: "群像",
  scene: "场景",
  prop: "道具",
}

type MediaEntryWithHero = AssetMediaItemResponse & { is_hero?: boolean }

/** 参考图只取可用文件，优先级：approved hero → approved → 非 rejected。 */
function selectReferenceEntry(
  entries: readonly AssetMediaItemResponse[],
): MediaEntryWithHero | undefined {
  const usable = entries.filter((entry) => entry.integrity === "ok" && Boolean(entry.file))
  const priorities: Array<(entry: MediaEntryWithHero) => boolean> = [
    (entry) => entry.status === "approved" && entry.is_hero === true,
    (entry) => entry.status === "approved",
    (entry) => entry.status !== "rejected",
  ]
  for (const matches of priorities) {
    for (let index = usable.length - 1; index >= 0; index -= 1) {
      if (matches(usable[index])) return usable[index]
    }
  }
  return undefined
}

/** 子造型没有独立视角提示词时，继承资产基线并显式追加本次造型变化。 */
function appendLookVariation(
  prompt: string,
  look: RegistryLook | null,
  role: MediaRole,
): string {
  if (!look || look.variant_type === "base" || look.view_prompts?.[role]?.trim() || !prompt) {
    return prompt
  }
  const change = (look.variation_text?.trim() || look.design_text?.trim()) ?? ""
  const qualifier = [look.label.trim(), change].filter(Boolean).join(" / ")
  return qualifier ? `${prompt}\n\n【当前造型：${qualifier}】` : prompt
}

function loadSameOriginImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const target = new URL(src, window.location.href)
    if (target.origin !== window.location.origin) {
      reject(new Error("只能导出同源图片"))
      return
    }
    const image = new Image()
    image.crossOrigin = "anonymous"
    image.onload = () => resolve(image)
    image.onerror = () => reject(new Error("图片加载失败，可能被跨域规则阻止"))
    image.src = target.href
  })
}

export function AssetInspectorDetail({
  asset,
  identities = [],
  looks = [],
  project,
  revision = 0,
  mediaIndex = {},
  organizations = {},
  storyboardSegments = [],
  onJumpChapter,
  onJumpSegment,
  onGenerate,
  onReplaceImage,
  isGenerating = false,
  canRun = true,
  onSaved,
  onLightbox,
  onCollapse,
}: AssetInspectorDetailProps) {
  const replaceInputRef = React.useRef<HTMLInputElement>(null)
  const directLook = React.useMemo(
    () => looks.find((look) => look.look_id === asset.code && look.status !== "retired") ?? null,
    [looks, asset.code],
  )
  const identity = React.useMemo(
    () => identities.find((item) => item.entity_id === directLook?.entity_id)
      ?? identities.find((item) => item.base_code === asset.code)
      ?? identities.find((item) => item.canonical_name === asset.name),
    [identities, directLook?.entity_id, asset.code, asset.name],
  )
  const assetLooks = React.useMemo(
    () => (identity ? looks.filter((look) => look.entity_id === identity.entity_id && look.status !== "retired") : []),
    [identity, looks],
  )
  const defaultLookUid = directLook?.uid
    ?? assetLooks.find((look) => look.variant_type === "base")?.uid
    ?? assetLooks[0]?.uid
    ?? ""
  const [selectedLookUid, setSelectedLookUid] = React.useState(defaultLookUid)
  React.useEffect(() => setSelectedLookUid(defaultLookUid), [asset.code, defaultLookUid])
  const [selectedRole, setSelectedRole] = React.useState<MediaRole>(() => heroRoleForKind(asset.kind))
  React.useEffect(() => setSelectedRole(heroRoleForKind(asset.kind)), [asset.code, asset.kind])
  const [lookEditorOpen, setLookEditorOpen] = React.useState(false)
  const [editingLook, setEditingLook] = React.useState<RegistryLook | null>(null)
  const [identityEditorOpen, setIdentityEditorOpen] = React.useState(false)
  const [mediaActionBusy, setMediaActionBusy] = React.useState(false)
  const [qaExporting, setQaExporting] = React.useState(false)
  const [qaExportError, setQaExportError] = React.useState("")
  const activeLook = assetLooks.find((look) => look.uid === selectedLookUid) ?? assetLooks[0] ?? null
  const heroRole = heroRoleForKind(asset.kind)
  const primaryRoles = PRIMARY_VIEW_ROLES_BY_KIND[asset.kind]
  const optionalRoles = OPTIONAL_VIEW_ROLES_BY_KIND[asset.kind]
  const upstreamRoles = UPSTREAM_SHEET_ROLES_BY_KIND[asset.kind]
  const promptItem = React.useMemo<AssetListItem>(() => ({
    ...asset,
    view_prompts: { ...(asset.view_prompts ?? {}), ...(activeLook?.view_prompts ?? {}) },
  }), [asset, activeLook?.view_prompts])
  const names = identity?.names?.filter((name) => name.text) ?? []
  const marks = asset.marks ?? identity?.marks ?? []
  const traits = asset.traits ?? identity?.traits ?? []
  const voice = asset.voice || identity?.prompt_locks?.voice || ""
  const behaviorCn = asset.behavior_cn || identity?.prompt_locks?.behavior_cn || ""
  const behaviorEn = asset.behavior_en || identity?.prompt_locks?.behavior_en || ""
  const description = (asset.description || asset.purpose || "").trim()
  const referencedSegments = storyboardSegments.filter((segment) => segment.ref_images?.some((ref) => ref.code === asset.code))
  const initialPrompt = React.useMemo(
    () => appendLookVariation(
      resolveRolePromptFromItem(promptItem, selectedRole),
      activeLook,
      selectedRole,
    ),
    [promptItem, activeLook, selectedRole],
  )
  const [draft, setDraft] = React.useState(initialPrompt)
  React.useEffect(() => {
    setDraft(initialPrompt)
  }, [asset.code, activeLook?.uid, selectedRole, initialPrompt])
  const [saving, setSaving] = React.useState(false)
  const [copied, setCopied] = React.useState(false)
  const editable = Boolean(project) && Boolean(onSaved)
  const dirty = draft.trim() !== initialPrompt.trim()
  const promptReady = Boolean(draft.trim()) && !asset.prompt_baseline
  const activeMediaEntry = activeLook
    ? (mediaIndex[activeLook.uid]?.[selectedRole] ?? []).at(-1) as MediaEntryWithHero | undefined
    : undefined
  const activeRoleMap: AssetMediaIndex[string] = activeLook ? (mediaIndex[activeLook.uid] ?? {}) : {}
  const heroEntries = (activeRoleMap[heroRole] ?? []) as MediaEntryWithHero[]
  const heroEntry = selectReferenceEntry(heroEntries)
  const heroPreviewUrl = heroEntry?.file ? mediaObjectUrl(heroEntry.file) : (asset.image_url || "")
  const appearanceReference = selectReferenceEntry(activeRoleMap.appearance ?? [])
  const fullBodyReference = selectReferenceEntry(activeRoleMap.full_body_proportion ?? [])
  const backMissingAppearance = selectedRole === "back" && !appearanceReference
  const backMissingFullBody = selectedRole === "back" && !fullBodyReference
  const generateDisabled = isGenerating || !canRun || !promptReady || backMissingAppearance || backMissingFullBody
  const previewUrl = activeMediaEntry?.file
    ? mediaObjectUrl(activeMediaEntry.file)
    : selectedRole === heroRole
      ? heroPreviewUrl
      : ""
  const pixelQaRoles: readonly MediaRole[] = asset.kind === "character"
    ? ["appearance", "full_body_proportion", "back", "side"]
    : asset.kind === "scene"
      ? ["location", "location_reverse"]
      : []
  const seenPixelQaMedia = new Set<string>()
  const pixelQaImages = pixelQaRoles.flatMap((role) => {
    const entry = selectReferenceEntry(activeRoleMap[role] ?? [])
    if (!entry || seenPixelQaMedia.has(entry.media_id)) return []
    seenPixelQaMedia.add(entry.media_id)
    return [{ role, entry, url: mediaObjectUrl(entry.file) }]
  })
  const affiliation = asset.affiliation ?? identity?.affiliation ?? null
  const availableOrganizations = React.useMemo(
    () => asset.organization ? { ...organizations, [asset.organization.org_id]: asset.organization } : organizations,
    [organizations, asset.organization],
  )
  const organization = affiliation
    ? availableOrganizations[affiliation.org_id ?? ""] ?? Object.values(availableOrganizations).find((item) => item.name === affiliation.org_name)
    : undefined
  const rankUniform = affiliation && organization
    ? organization.rank_uniforms?.find((uniform) => uniform.rank === affiliation.rank)
      ?? organization.rank_uniforms?.find((uniform) => (affiliation.rank ?? "").includes(uniform.rank) || uniform.rank.includes(affiliation.rank ?? ""))
    : undefined
  const promptUpdated = asset.prompt_updated_at || identity?.prompt_locks?.updated_at || ""
  const mediaUpdated = asset.media_updated_at || ""
  const updated = asset.updated_at || promptUpdated || mediaUpdated || identity?.updated_at || ""
  const updatedLabel = relativeTimeLabel(updated)
  const promptLocks = [
    ["四格板提示词", plainPromptText(asset.four_panel_prompt ?? identity?.prompt_locks?.four_panel_prompt)],
    ["服装 6 项", plainPromptText(asset.costume_text ?? (asset.kind === "character" ? identity?.prompt_locks?.outfit_form : ""))],
    ["外观 10 项 / 设定结构", String(asset.appearance_text ?? identity?.prompt_locks?.face ?? "").trim()],
    ["英文外观锁（Appearance Lock）", String(asset.appearance_lock ?? identity?.prompt_locks?.outfit_detail ?? "").trim()],
    ["短锁", String(asset.short_lock ?? identity?.prompt_locks?.silhouette ?? "").trim()],
  ].filter((entry): entry is [string, string] => Boolean(entry[1]))

  const handleCopy = () => {
    const text = draft.trim() || description || asset.name
    if (!text) return
    void navigator.clipboard.writeText(text)
    setCopied(true)
    window.setTimeout(() => setCopied(false), 1500)
  }

  const copyPromptLock = (text: string) => {
    if (!navigator.clipboard) return
    void navigator.clipboard.writeText(text).then(
      () => notify({ type: "success", msg: "提示词已复制" }),
      () => notify({ type: "error", msg: "复制失败，请手动选择文本" }),
    )
  }

  const handleSave = async () => {
    if (!project || !onSaved) return
    const next = draft.trim()
    if (!next) {
      notify({ type: "error", msg: "提示词不能为空" })
      return
    }
    setSaving(true)
    try {
      const res = await api.updateAssetPrompt({
        project,
        code: asset.code,
        name: asset.name,
        role: selectedRole,
        look_uid: activeLook?.uid,
        prompt: next,
      })
      if (res && res.ok === false) throw new Error(typeof res.error === "string" ? res.error : "保存失败")
      notify({ type: "success", msg: `「${asset.name}」的${ROLE_LABEL_MAP[selectedRole]}提示词已保存` })
      onSaved()
    } catch (err) {
      notify({ type: "error", msg: err instanceof Error ? err.message : "保存失败" })
    } finally {
      setSaving(false)
    }
  }

  const approveActiveMedia = async () => {
    if (!project || !activeLook || !activeMediaEntry) return
    setMediaActionBusy(true)
    try {
      await api.reviewAssetMedia(project, {
        lookUid: activeLook.uid,
        mediaId: activeMediaEntry.media_id,
        role: selectedRole,
        decision: "approve",
        expectedSha256: activeMediaEntry.sha256,
      })
      notify({ type: "success", msg: "当前视角已通过审图" })
      onSaved?.()
    } catch (error) {
      notify({ type: "error", msg: error instanceof Error ? error.message : "审图失败" })
    } finally {
      setMediaActionBusy(false)
    }
  }

  const setActiveHero = async () => {
    if (!project || !activeLook || !activeMediaEntry) return
    setMediaActionBusy(true)
    try {
      await api.setAssetHero(project, { lookUid: activeLook.uid, mediaId: activeMediaEntry.media_id })
      notify({ type: "success", msg: "当前视角已设为 Hero" })
      onSaved?.()
    } catch (error) {
      notify({ type: "error", msg: error instanceof Error ? error.message : "设置 Hero 失败" })
    } finally {
      setMediaActionBusy(false)
    }
  }

  const actionAsset: AssetListItem = {
    ...asset,
    target_role: selectedRole,
    target_look_uid: activeLook?.uid,
    target_prompt: draft.trim(),
  }

  const openNewLook = () => {
    setEditingLook(null)
    setLookEditorOpen(true)
  }

  const exportPixelQaCollage = async () => {
    if (qaExporting || pixelQaImages.length < 2) return
    setQaExporting(true)
    setQaExportError("")
    let objectUrl = ""
    try {
      const images = await Promise.all(pixelQaImages.map((item) => loadSameOriginImage(item.url)))
      const sizes = images.map((image) => ({ width: image.naturalWidth, height: image.naturalHeight }))
      if (sizes.some((size) => size.width <= 0 || size.height <= 0)) {
        throw new Error("图片没有可用的真实像素尺寸")
      }
      const canvas = document.createElement("canvas")
      canvas.width = sizes.reduce((total, size) => total + size.width, 0)
      canvas.height = Math.max(...sizes.map((size) => size.height))
      const context = canvas.getContext("2d")
      if (!context) throw new Error("浏览器无法创建画布")
      let offsetX = 0
      images.forEach((image, index) => {
        context.drawImage(image, offsetX, 0, sizes[index].width, sizes[index].height)
        offsetX += sizes[index].width
      })
      const blob = await new Promise<Blob>((resolve, reject) => {
        canvas.toBlob((result) => {
          if (result) resolve(result)
          else reject(new Error("画布未能生成 PNG"))
        }, "image/png")
      })
      objectUrl = URL.createObjectURL(blob)
      const link = document.createElement("a")
      link.href = objectUrl
      link.download = `${asset.code}-${activeLook?.uid ?? "look"}-pixel-qa.png`
      document.body.appendChild(link)
      link.click()
      link.remove()
    } catch (error) {
      setQaExportError(error instanceof Error ? error.message : "拼图导出失败")
    } finally {
      if (objectUrl) window.setTimeout(() => URL.revokeObjectURL(objectUrl), 0)
      setQaExporting(false)
    }
  }

  const renderRolePill = (role: MediaRole) => {
    const hasImage = Boolean(activeLook && (activeRoleMap[role]?.length ?? 0) > 0)
    return (
      <button
        key={role}
        type="button"
        aria-pressed={selectedRole === role}
        onClick={() => setSelectedRole(role)}
        className={cn(
          "flex cursor-pointer items-center gap-1 rounded-full border px-2 py-1 text-ui-micro transition-colors",
          selectedRole === role ? "border-primary bg-primary/10 text-foreground" : "border-border bg-background text-muted-foreground hover:text-foreground",
        )}
      >
        <span className={cn("size-1.5 rounded-full", hasImage ? "bg-success" : "bg-muted-foreground/40")} title={hasImage ? "已有图片" : "暂无图片"} />
        <span>{ROLE_LABEL_MAP[role]}</span>
        <span className="text-muted-foreground">{ROLE_ASPECT_HINT[role]}</span>
        {role === "master_sheet" ? <span className="text-warning-strong">不投视频</span> : null}
      </button>
    )
  }

  return (
    <Tabs defaultValue="prompt" className="flex h-full min-h-0 flex-col bg-sidebar">
      <div className="shrink-0 border-b border-border">
        <div className="flex h-12 items-center gap-2 px-4">
          <h2 className="text-ui-heading min-w-0 truncate font-semibold tracking-tight text-foreground">{asset.name}</h2>
          <span className="shrink-0 font-mono text-ui-micro text-muted-foreground">{asset.code}</span>
          <span className="ml-auto shrink-0 rounded-full bg-accent px-2 py-0.5 text-ui-micro text-muted-foreground">{KIND_LABEL[asset.kind]}</span>
          {onCollapse ? (
            <Button size="icon-xs" variant="ghost" className="size-6 shrink-0" aria-label="收起检查器" onClick={onCollapse}>
              <PanelRightClose className="size-3.5" />
            </Button>
          ) : null}
        </div>
        <div className="px-4 pb-2">
          {affiliation ? (
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <Badge variant="info" size="sm">
                {`${affiliation.org_name || organization?.name || "未知组织"} · ${affiliation.rank || "阶层未定"} · ${affiliation.membership_status || "unknown"}`}
              </Badge>
              {organization ? (
                <Badge variant="outline" size="sm">
                  {organization.visual_palette || "制式主色未定"}
                </Badge>
              ) : null}
            </div>
          ) : null}
          <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-ui-micro text-muted-foreground">
            {updated && updatedLabel ? (
              <span title={absoluteTimeLabel(updated)}>{`上次更新：${updatedLabel}`}</span>
            ) : (
              <span>上次更新：暂无记录</span>
            )}
            {promptUpdated && mediaUpdated && promptUpdated !== mediaUpdated ? (
              <>
                <span title={absoluteTimeLabel(promptUpdated)}>{`提示词 ${relativeTimeLabel(promptUpdated)}`}</span>
                <span>·</span>
                <span title={absoluteTimeLabel(mediaUpdated)}>{`出图 ${relativeTimeLabel(mediaUpdated)}`}</span>
              </>
            ) : null}
          </div>
        </div>

        <div className="px-4 pb-3">
          <div
            className={cn("group relative flex h-[240px] items-center justify-center overflow-hidden rounded-md border border-border bg-stage", onLightbox && "cursor-zoom-in")}
            onClick={() => onLightbox?.(asset)}
          >
            {previewUrl ? (
              <img src={previewUrl} alt={asset.name} className="size-full object-contain" />
            ) : (
              <div className="flex flex-col items-center gap-2 text-subtle-foreground">
                <ImageIcon className="size-6" strokeWidth={1.5} />
                <span className="text-ui-micro">待生成</span>
              </div>
            )}
            <span className="absolute bottom-2 left-2 rounded bg-stage/80 px-1.5 py-0.5 font-mono text-ui-micro text-body-ink backdrop-blur-sm">
              {`${ROLE_LABEL_MAP[selectedRole]} · ${ROLE_ASPECT_HINT[selectedRole]}`}
            </span>
            {previewUrl ? (
              <div className="absolute top-2 right-2 flex gap-1 opacity-0 transition-opacity group-hover:opacity-100">
                <button type="button" aria-label="放大预览" onClick={(event) => { event.stopPropagation(); onLightbox?.(asset) }} className="flex size-6 cursor-pointer items-center justify-center rounded bg-stage/80 text-stage-foreground backdrop-blur">
                  <Maximize2 className="size-3" />
                </button>
                <a href={previewUrl} download aria-label="下载原图" onClick={(event) => event.stopPropagation()} className="flex size-6 cursor-pointer items-center justify-center rounded bg-stage/80 text-stage-foreground backdrop-blur">
                  <Download className="size-3" />
                </a>
              </div>
            ) : null}
          </div>
        </div>

        {activeMediaEntry?.status === "needs_review" && project ? (
          <div className="px-4 pb-2">
            <div className="mt-2 flex justify-end">
              <Button size="xs" variant="outline" onClick={() => void approveActiveMedia()} disabled={mediaActionBusy} className="h-7 gap-1 cursor-pointer">
                <Check className="size-3" />通过审图
              </Button>
            </div>
          </div>
        ) : null}
        {activeMediaEntry?.status === "approved" && selectedRole === heroRole && !activeMediaEntry.is_hero && project ? (
          <div className="px-4 pb-2">
            <div className="mt-2 flex justify-end">
              <Button size="xs" variant="outline" onClick={() => void setActiveHero()} disabled={mediaActionBusy} className="h-7 gap-1 cursor-pointer">
                <Star className="size-3" />设为 Hero
              </Button>
            </div>
          </div>
        ) : null}
        {selectedRole !== heroRole && !activeMediaEntry && heroPreviewUrl ? (
          <div className="px-4 pb-2">
            <div className="mt-2 flex items-center gap-2 rounded-md border border-border bg-stage-muted p-2">
              <img src={heroPreviewUrl} alt="外部图生图参考母图" className="size-12 rounded border border-border object-cover" />
              <div className="min-w-0 flex-1 space-y-1">
                <div className="text-ui-micro font-medium text-foreground">外部图生图参考母图</div>
                <p className="text-ui-micro leading-relaxed text-muted-foreground">
                  如需在外部工具图生图，可下载母图并复制下方当前视角提示词，出图后直接点击底部「上传」写入此视角
                </p>
                <a href={heroPreviewUrl} download aria-label="下载母图参考" className="text-ui-micro font-medium text-primary underline underline-offset-2">
                  下载母图参考
                </a>
              </div>
            </div>
          </div>
        ) : null}
      </div>

      <TabsList className="mx-4 mb-3 grid h-9 shrink-0 grid-cols-2 rounded-lg border border-border bg-canvas p-1">
        <TabsTrigger value="prompt" className="h-6 rounded text-ui-micro data-[state=active]:bg-accent data-[state=active]:text-foreground">提示词与设定</TabsTrigger>
        <TabsTrigger value="refs" className="h-6 rounded text-ui-micro data-[state=active]:bg-accent data-[state=active]:text-foreground">版本与引用</TabsTrigger>
      </TabsList>

      <TabsContent value="prompt" className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
          <section className="space-y-3">
            {assetLooks.length > 0 || identity ? (
              <div className="flex flex-wrap gap-1.5" role="group" aria-label="Look 状态/换装">
                {assetLooks.map((look) => (
                  <button
                    key={look.uid}
                    type="button"
                    aria-pressed={activeLook?.uid === look.uid}
                    onClick={() => setSelectedLookUid(look.uid)}
                    title={look.variant_type}
                    className={cn(
                      "cursor-pointer rounded-full border px-2.5 py-1 text-ui-micro transition-colors",
                      activeLook?.uid === look.uid
                        ? "border-primary bg-primary/10 font-medium text-foreground"
                        : "border-border bg-background text-muted-foreground hover:text-foreground",
                    )}
                  >
                    {look.label}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={openNewLook}
                  disabled={!project || !identity || !onSaved}
                  className="cursor-pointer rounded-full border border-dashed border-border px-2.5 py-1 text-ui-micro text-muted-foreground transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
                >
                  [+ 新增状态/换装]
                </button>
              </div>
            ) : null}
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-ui-label font-semibold text-foreground">生图提示词</h3>
              <div className="flex items-center gap-1">
                <span className="size-1.5 rounded-full bg-success" title="自动保存" />
                <Button size="icon-xs" variant="ghost" onClick={handleCopy} disabled={!draft.trim()} aria-label="复制提示词" className="size-6">
                  {copied ? <Check className="size-3 text-success-strong" /> : <Copy className="size-3" />}
                </Button>
              </div>
            </div>
            <div className="flex flex-wrap gap-1.5" role="group" aria-label="生图视角">
              {primaryRoles.map(renderRolePill)}
            </div>

            {selectedRole === "back" ? (
              <section className="space-y-2 rounded-md border border-border bg-stage-muted p-2.5" aria-label="背面生成参考图">
                <h4 className="text-ui-micro font-medium text-foreground">背面串联参考（当前 Look）</h4>
                <div className="grid grid-cols-2 gap-2">
                  {([
                    { role: "appearance", label: "半身母图", entry: appearanceReference },
                    { role: "full_body_proportion", label: "全身正面", entry: fullBodyReference },
                  ] as const).map(({ role, label, entry }) => {
                    const url = entry?.file ? mediaObjectUrl(entry.file) : ""
                    return (
                      <figure key={role} className="min-w-0 space-y-1 rounded border border-border bg-background p-1.5">
                        {url ? (
                          <img src={url} alt={`${label}参考缩略图`} className="aspect-[3/4] w-full rounded object-cover" />
                        ) : (
                          <div className="flex aspect-[3/4] items-center justify-center rounded border border-dashed border-border text-center text-ui-micro text-muted-foreground">
                            暂无{label}
                          </div>
                        )}
                        <figcaption className="flex items-center justify-between gap-1 text-ui-micro">
                          <span className="truncate">{label}</span>
                          {url ? (
                            <a href={url} download aria-label={`下载${label}参考`} className="shrink-0 font-medium text-primary underline underline-offset-2">
                              下载
                            </a>
                          ) : null}
                        </figcaption>
                      </figure>
                    )
                  })}
                </div>
                {backMissingFullBody ? (
                  <p role="alert" className="text-ui-micro leading-relaxed text-warning-strong">
                    需先有「全身正面」，才能与半身母图串联生成背面（外部手工图生图可直接上传）
                  </p>
                ) : backMissingAppearance ? (
                  <p role="alert" className="text-ui-micro leading-relaxed text-warning-strong">
                    需先有「半身母图」，才能与全身正面串联生成背面（外部手工图生图可直接上传）
                  </p>
                ) : null}
              </section>
            ) : null}

            <details className="rounded-md border border-border bg-stage-muted">
              <summary className="cursor-pointer px-3 py-2 text-ui-micro font-medium text-foreground">特殊侧颜与上游母板（按需展开）</summary>
              <div className="space-y-3 border-t border-border p-3">
                {optionalRoles.map((role) => (
                  <div key={role} className="space-y-1.5">
                    <p className="text-ui-micro leading-relaxed text-muted-foreground">
                      特征侧颜 · 仅单侧刀疤/独眼罩/异色瞳/单侧发饰等非对称特征开启
                    </p>
                    <div className="flex flex-wrap gap-1.5">{renderRolePill(role)}</div>
                  </div>
                ))}
                {upstreamRoles.map((role) => (
                  <div key={role} className="space-y-1.5">
                    <p className="text-ui-micro leading-relaxed text-muted-foreground">
                      上游设定母板 · 非 QA · 不投视频 · 仅作外部出图拆图底板
                    </p>
                    <div className="flex flex-wrap gap-1.5">{renderRolePill(role)}</div>
                  </div>
                ))}
              </div>
            </details>

            <textarea
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
                  event.preventDefault()
                  if (editable && dirty && !saving) void handleSave()
                }
              }}
              readOnly={!editable}
              aria-label={`${asset.name} 的母图提示词`}
              placeholder="还没有母图提示词；可重新提取资产或在这里手工补全"
              className="text-ui-body min-h-[300px] w-full resize-y rounded-xl border border-border-strong bg-secondary px-3.5 py-3 leading-relaxed text-body-ink outline-none placeholder:text-subtle-foreground focus:border-primary"
            />
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="text-ui-micro text-muted-foreground">{editable ? dirty ? "有未保存修改" : "已保存" : "只读"}</span>
                <span className="font-mono text-ui-micro tabular-nums text-muted-foreground">{draft.length} 字</span>
              </div>
              {editable ? (
                <Button size="xs" variant="outline" disabled={!dirty || saving} onClick={() => void handleSave()} className="h-6">
                  {saving ? <Spinner className="size-3" /> : <Check className="size-3" />}{saving ? "保存中…" : "保存"}
                </Button>
              ) : null}
            </div>

            {pixelQaImages.length >= 2 ? (
              <details className="rounded-md border border-border bg-stage-muted" data-testid="pixel-qa-collage">
                <summary className="cursor-pointer px-3 py-2 text-ui-micro font-medium text-foreground">真实像素一致性拼图（零算力 QA）</summary>
                <div className="space-y-2 border-t border-border p-3">
                  <p className="text-ui-micro leading-relaxed text-muted-foreground">
                    并排保留当前 Look 真实单图的原生像素，不缩放、不补画；仅在本地导出，不调用模型。
                  </p>
                  <div className="grid grid-cols-2 gap-2" aria-label="真实像素拼图缩略图">
                    {pixelQaImages.map(({ role, entry, url }) => (
                      <figure key={entry.media_id} className="min-w-0 space-y-1">
                        <img
                          src={url}
                          alt={`${ROLE_LABEL_MAP[role]} 真实像素缩略图`}
                          crossOrigin="anonymous"
                          className="aspect-[3/4] w-full rounded border border-border bg-muted/30 object-contain"
                        />
                        <figcaption className="truncate text-center text-ui-micro text-muted-foreground">
                          {ROLE_LABEL_MAP[role]}
                        </figcaption>
                      </figure>
                    ))}
                  </div>
                  <Button
                    size="xs"
                    variant="outline"
                    disabled={qaExporting}
                    onClick={() => void exportPixelQaCollage()}
                    className="h-7 gap-1"
                  >
                    {qaExporting ? <Spinner className="size-3" /> : <Download className="size-3" />}
                    {qaExporting ? "正在导出…" : "导出拼图 PNG"}
                  </Button>
                  {qaExportError ? (
                    <p role="alert" className="text-ui-micro leading-relaxed text-destructive">
                      拼图导出失败：{qaExportError}
                    </p>
                  ) : null}
                </div>
              </details>
            ) : null}
          </section>

          {affiliation ? (
            <section className="space-y-2 rounded-md border border-border bg-stage-muted p-2.5 text-ui-micro">
              <h3 className="text-ui-label font-semibold text-foreground">势力归属与阶层制式</h3>
              <div className="text-muted-foreground">
                {`${organization?.name || affiliation.org_name || "未知组织"} · ${affiliation.rank || "阶层未定"} · ${affiliation.membership_status || "unknown"}`}
              </div>
              {organization ? (
                <div className="space-y-1 text-muted-foreground">
                  <div>组织主色：{organization.visual_palette || "—"}</div>
                  <div>宗门徽记：{organization.insignia || "—"}</div>
                  <div>外来者排异：{organization.outsider_contrast_rule || "—"}</div>
                  {rankUniform ? (
                    <div>
                      {`本阶制式：${rankUniform.palette || "—"} · ${rankUniform.fabric || "—"} · ${rankUniform.silhouette || "—"} · ${rankUniform.accessories || "无配饰"}`}
                    </div>
                  ) : null}
                </div>
              ) : null}
              {affiliation.evidence ? <div className="text-muted-foreground">依据：{affiliation.evidence}</div> : null}
            </section>
          ) : null}

          <section className="space-y-2">
            <h3 className="text-ui-label font-semibold text-foreground">设定描述</h3>
            <p className="text-ui-label leading-relaxed text-body-ink">{description || "（暂无设定描述）"}</p>
          </section>

          {asset.kind === "character" || traits.length > 0 || marks.length > 0 || voice || behaviorCn || behaviorEn ? (
            <section className="space-y-2 border-t border-border pt-3">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-ui-label font-semibold text-foreground">角色特征与声音档案</h3>
                {project && onSaved ? (
                  <Button size="xs" variant="outline" className="h-6" onClick={() => setIdentityEditorOpen(true)}>
                    <Fingerprint className="size-3" />编辑特征 / 身份
                  </Button>
                ) : null}
              </div>
              <div className="rounded-md border border-border bg-stage-muted p-2.5 text-ui-micro space-y-2">
                <div>
                  <span className="text-muted-foreground">H3 音色句：</span>
                  <span className="text-body-ink">{voice || "（暂无音色句）"}</span>
                </div>
                <div className="space-y-1">
                  <span className="text-muted-foreground">持久特征</span>
                  {traits.length > 0 ? traits.map((trait) => (
                    <div key={trait.trait_id} className="rounded border border-border bg-background px-2 py-1">
                      <div className="flex flex-wrap items-center gap-1">
                        <span className="rounded bg-accent px-1">{TRAIT_CATEGORY_LABEL[trait.category] ?? trait.category}</span>
                        <span className="font-medium text-foreground">{trait.label_cn}</span>
                        <span className="text-muted-foreground">{traitLifecycleText(trait)}</span>
                        {trait.requires_full_body ? <span className="text-primary">R2 全身</span> : null}
                      </div>
                      {trait.visual_cue_cn ? <p className="text-muted-foreground">{trait.visual_cue_cn}</p> : null}
                      {trait.kinematic_en ? <p className="font-mono text-muted-foreground">{trait.kinematic_en}</p> : null}
                    </div>
                  )) : <p className="text-muted-foreground">暂无持久特征</p>}
                </div>
                {behaviorCn || behaviorEn ? (
                  <div>
                    <span className="text-muted-foreground">行为动作锁：</span>
                    <span className="text-body-ink">{behaviorCn || "—"}</span>
                    {behaviorEn ? <p className="font-mono text-muted-foreground">{behaviorEn}</p> : null}
                  </div>
                ) : null}
                {marks.some((mark) => !mark.clear) ? (
                  <div className="flex flex-wrap items-center gap-1">
                    <span className="text-muted-foreground">外伤 / 状态标记：</span>
                    {marks.filter((mark) => !mark.clear).map((mark) => (
                      <span key={mark.mark_id} className="rounded bg-warning/10 px-1.5 py-0.5 text-warning-strong">{mark.label}</span>
                    ))}
                  </div>
                ) : null}
              </div>
            </section>
          ) : null}

          {promptLocks.length > 0 ? (
            <details className="rounded-md border border-border bg-stage-muted">
              <summary className="cursor-pointer px-3 py-2 text-ui-label font-semibold text-foreground">资产提示词分层详情</summary>
              <div className="space-y-2 border-t border-border p-3">
                {promptLocks.map(([label, text]) => (
                  <div key={label} className="space-y-1 rounded border border-border bg-background p-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-ui-micro font-medium text-foreground">{label}</span>
                      <Button size="icon-xs" variant="ghost" className="size-6" aria-label={`复制${label}`} onClick={() => copyPromptLock(text)}>
                        <Copy className="size-3" />
                      </Button>
                    </div>
                    <p className="line-clamp-4 whitespace-pre-wrap break-words text-ui-micro leading-relaxed text-muted-foreground select-text">{text}</p>
                  </div>
                ))}
              </div>
            </details>
          ) : null}
        </TabsContent>

        <TabsContent value="refs" className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
          <section className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-ui-label font-semibold text-foreground">历史版本</h3>
              <Button size="xs" variant="outline" className="h-6" onClick={openNewLook} disabled={!project || !identity || !onSaved}><Plus className="size-3" />新增造型</Button>
            </div>
            {assetLooks.length > 0 ? (
              <>
                <div className="flex flex-wrap gap-1.5">
                  {assetLooks.map((look) => (
                    <button key={look.uid} type="button" onClick={() => setSelectedLookUid(look.uid)} className={cn("rounded-md border px-2 py-1 text-ui-micro", selectedLookUid === look.uid ? "border-primary bg-accent text-foreground" : "border-border text-muted-foreground")}>
                      {look.label}
                    </button>
                  ))}
                </div>
                <Button size="xs" variant="ghost" className="h-6 self-end" onClick={() => { setEditingLook(assetLooks.find((look) => look.uid === selectedLookUid) ?? assetLooks[0]); setLookEditorOpen(true) }} disabled={!project || !onSaved}>
                  <Pencil className="size-3" />编辑当前造型
                </Button>
                {project ? (
                  <MediaGrid
                    compact
                    initialLookUid={selectedLookUid}
                    project={project}
                    identities={identity ? [identity] : []}
                    looks={assetLooks}
                    mediaIndex={mediaIndex}
                    onRefresh={onSaved}
                    onGenerateRole={onGenerate ? (look, role) => {
                      const lookPromptItem: AssetListItem = {
                        ...asset,
                        view_prompts: { ...(asset.view_prompts ?? {}), ...(look.view_prompts ?? {}) },
                      }
                      onGenerate({
                        ...asset,
                        target_role: role,
                        target_look_uid: look.uid,
                        target_prompt: appendLookVariation(
                          resolveRolePromptFromItem(lookPromptItem, role),
                          look,
                          role,
                        ),
                      })
                    } : undefined}
                    generatingKey={isGenerating && activeLook ? `generate:${activeLook.uid}:${selectedRole}` : null}
                  />
                ) : null}
              </>
            ) : (
              <p className="text-ui-micro text-muted-foreground">该资产还没有造型与多视图记录。</p>
            )}
          </section>

          <section className="space-y-2 border-t border-border pt-3">
            <h3 className="text-ui-label font-semibold text-foreground">引用分镜</h3>
            {referencedSegments.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {referencedSegments.map((segment) => (
                  <Button key={segment.segment_id} size="xs" variant="outline" className="h-6" onClick={() => onJumpSegment?.(segment.segment_id)} disabled={!onJumpSegment}>段 {segment.segment_id}</Button>
                ))}
              </div>
            ) : <p className="text-ui-micro text-muted-foreground">暂未被分镜引用</p>}
          </section>

          {asset.chapters?.length ? (
            <section className="space-y-2 border-t border-border pt-3">
              <h3 className="text-ui-label font-semibold text-foreground">引用章节</h3>
              <div className="flex flex-wrap gap-1.5">
                {asset.chapters.map((chapter) => (
                  <Button key={chapter} size="xs" variant="outline" className="h-6" onClick={() => onJumpChapter?.(chapter)} disabled={!onJumpChapter}>第 {chapter} 章</Button>
                ))}
              </div>
            </section>
          ) : null}

          <section className="space-y-2 border-t border-border pt-3">
            <h3 className="text-ui-label font-semibold text-foreground">身份与连续性</h3>
            <div className="grid grid-cols-2 gap-2 text-ui-micro">
              <span className="text-muted-foreground">身份主键</span><span className="truncate text-right font-mono">{identity?.entity_id ?? "—"}</span>
              <span className="text-muted-foreground">别名</span><span className="text-right">{[...(asset.aliases ?? []), ...names.map((name) => name.text)].filter((name, index, all) => all.indexOf(name) === index).join(" / ") || "—"}</span>
            </div>
            {marks.length > 0 ? <p className="text-ui-micro text-muted-foreground">{marks.map((mark) => mark.label).join(" · ")}</p> : null}
            {(identity?.traits ?? []).length > 0 ? (
              <div className="space-y-1">
                <span className="text-ui-micro text-muted-foreground">持久特征与动作约束</span>
                {(identity?.traits ?? []).map((trait) => (
                  <div key={trait.trait_id} className="rounded border border-border bg-stage-muted px-2 py-1 text-ui-micro">
                    <div className="flex flex-wrap items-center gap-1">
                      <span className="font-mono text-muted-foreground">{trait.trait_id}</span>
                      <span className="rounded bg-accent px-1">{TRAIT_CATEGORY_LABEL[trait.category] ?? trait.category}</span>
                      <span className="text-foreground">{trait.label_cn}</span>
                      <span className="text-muted-foreground">{traitLifecycleText(trait)}</span>
                      {trait.requires_full_body ? <span className="text-primary">R2 全身</span> : null}
                    </div>
                    {trait.visual_cue_cn ? <p className="text-muted-foreground">{trait.visual_cue_cn}</p> : null}
                  </div>
                ))}
              </div>
            ) : null}
            {identity?.prompt_locks?.behavior_cn || identity?.prompt_locks?.behavior_en ? (
              <p className="text-ui-micro text-muted-foreground">
                行为锁：{identity?.prompt_locks?.behavior_cn || "—"} / {identity?.prompt_locks?.behavior_en || "—"}
              </p>
            ) : null}
            {project ? <Button size="xs" variant="outline" className="h-7" onClick={() => setIdentityEditorOpen(true)} disabled={!onSaved}><Fingerprint className="size-3" />{identity ? "编辑身份 / 别名 / 特征" : "新增身份"}</Button> : null}
          </section>
        </TabsContent>

      {onGenerate || onReplaceImage ? (
        <div className="flex shrink-0 items-center gap-2 border-t border-border bg-sidebar p-4">
          {onGenerate ? (
            <Button size="sm" onClick={() => onGenerate(actionAsset)} disabled={generateDisabled} aria-label={activeMediaEntry || (selectedRole === heroRole && asset.image_url) ? "重新生成" : "AI 生成"} className="h-10 flex-1 gap-1.5 rounded-lg bg-cta text-cta-foreground hover:bg-cta-hover hover:text-cta-foreground font-semibold">
              {isGenerating ? <Spinner className="size-3.5" /> : <Sparkles className="size-3.5" />}
              {isGenerating ? "生成中…" : activeMediaEntry || (selectedRole === heroRole && asset.image_url) ? "重新生成图像" : "AI 生成图像"}
            </Button>
          ) : null}
          {onReplaceImage ? (
            <Button size="sm" variant="outline" disabled={!canRun} onClick={() => replaceInputRef.current?.click()} className="h-10 gap-1.5 rounded-lg border border-border-strong bg-secondary text-foreground hover:bg-accent hover:text-foreground">
              <Upload className="size-3.5" />上传
            </Button>
          ) : null}
          <input ref={replaceInputRef} type="file" accept="image/*" aria-label={`选择 ${asset.name} 的替换图文件`} className="hidden" onChange={(event) => { const file = event.target.files?.[0]; if (file) onReplaceImage?.(actionAsset, file); event.target.value = "" }} />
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
