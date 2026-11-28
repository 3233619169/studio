import * as React from "react"
import { Check, Copy, Download, Fingerprint, ImageIcon, Maximize2, Pencil, Plus, Sparkles, Upload } from "lucide-react"

import type { H3SegmentPayload } from "@/api/streaming"
import { api } from "@/api/actions"
import { IdentityEditorDialog } from "@/components/assets/IdentityEditorDialog"
import { LookEditorDialog } from "@/components/assets/LookEditorDialog"
import { traitLifecycleText, TRAIT_CATEGORY_LABEL } from "@/components/assets/traitLabels"
import { MediaGrid } from "@/components/assets/MediaGrid"
import { notify } from "@/components/onboarding/novel/useAssetMediaActions"
import { Button } from "@/components/ui/button"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Spinner } from "@/components/ui/spinner"
import { plainPromptText } from "@/lib/promptText"
import { absoluteTimeLabel, relativeTimeLabel } from "@/lib/relativeTime"
import { cn } from "@/lib/utils"
import type { AssetListItem, AssetMediaIndex, RegistryIdentity, RegistryLook } from "@/types"

interface AssetInspectorDetailProps {
  asset: AssetListItem
  identities?: RegistryIdentity[]
  looks?: RegistryLook[]
  project?: string
  revision?: number
  mediaIndex?: AssetMediaIndex
  storyboardSegments?: H3SegmentPayload[]
  onJumpChapter?: (chapter: number) => void
  onJumpSegment?: (segmentId: number) => void
  onGenerate?: (asset: AssetListItem) => void
  onReplaceImage?: (asset: AssetListItem, file: File) => void
  isGenerating?: boolean
  canRun?: boolean
  onSaved?: () => void
  onLightbox?: (asset: AssetListItem) => void
}

const KIND_LABEL: Record<AssetListItem["kind"], string> = {
  character: "角色",
  group: "群像",
  scene: "场景",
  prop: "道具",
}

export function AssetInspectorDetail({
  asset,
  identities = [],
  looks = [],
  project,
  revision = 0,
  mediaIndex = {},
  storyboardSegments = [],
  onJumpChapter,
  onJumpSegment,
  onGenerate,
  onReplaceImage,
  isGenerating = false,
  canRun = true,
  onSaved,
  onLightbox,
}: AssetInspectorDetailProps) {
  const replaceInputRef = React.useRef<HTMLInputElement>(null)
  const identity = React.useMemo(
    () => identities.find((item) => item.base_code === asset.code) ?? identities.find((item) => item.canonical_name === asset.name),
    [identities, asset.code, asset.name],
  )
  const assetLooks = React.useMemo(
    () => (identity ? looks.filter((look) => look.entity_id === identity.entity_id && look.status !== "retired") : []),
    [identity, looks],
  )
  const [selectedLookUid, setSelectedLookUid] = React.useState(assetLooks[0]?.uid ?? "")
  React.useEffect(() => setSelectedLookUid(assetLooks[0]?.uid ?? ""), [asset.code, assetLooks])
  const [lookEditorOpen, setLookEditorOpen] = React.useState(false)
  const [editingLook, setEditingLook] = React.useState<RegistryLook | null>(null)
  const [identityEditorOpen, setIdentityEditorOpen] = React.useState(false)
  const names = identity?.names?.filter((name) => name.text) ?? []
  const marks = asset.marks ?? identity?.marks ?? []
  const traits = asset.traits ?? identity?.traits ?? []
  const voice = asset.voice || identity?.prompt_locks?.voice || ""
  const behaviorCn = asset.behavior_cn || identity?.prompt_locks?.behavior_cn || ""
  const behaviorEn = asset.behavior_en || identity?.prompt_locks?.behavior_en || ""
  const description = (asset.description || asset.purpose || "").trim()
  const referencedSegments = storyboardSegments.filter((segment) => segment.ref_images?.some((ref) => ref.code === asset.code))
  const initialPrompt = React.useMemo(() => plainPromptText(asset.master_prompt), [asset.master_prompt])
  const [draft, setDraft] = React.useState(initialPrompt)
  React.useEffect(() => {
    setDraft(initialPrompt)
  }, [asset.code, initialPrompt])
  const [saving, setSaving] = React.useState(false)
  const [copied, setCopied] = React.useState(false)
  const editable = Boolean(project) && Boolean(onSaved)
  const dirty = draft.trim() !== initialPrompt.trim()
  const promptReady = Boolean(asset.has_prompt) && !asset.prompt_baseline
  const generateDisabled = isGenerating || !canRun || !promptReady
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
      const res = await api.updateAssetPrompt({ project, code: asset.code, name: asset.name, master_prompt: next })
      if (res && res.ok === false) throw new Error(typeof res.error === "string" ? res.error : "保存失败")
      notify({ type: "success", msg: `「${asset.name}」的母图提示词已保存` })
      onSaved()
    } catch (err) {
      notify({ type: "error", msg: err instanceof Error ? err.message : "保存失败" })
    } finally {
      setSaving(false)
    }
  }

  const openNewLook = () => {
    setEditingLook(null)
    setLookEditorOpen(true)
  }

  return (
    <Tabs defaultValue="prompt" className="flex h-full min-h-0 flex-col bg-sidebar">
      <div className="shrink-0 border-b border-border p-4">
        <div className="flex min-w-0 items-center gap-2">
          <h2 className="text-ui-heading min-w-0 truncate font-semibold tracking-tight text-foreground">{asset.name}</h2>
          <span className="shrink-0 font-mono text-ui-micro text-muted-foreground">{asset.code}</span>
          <span className="ml-auto shrink-0 rounded-full bg-accent px-2 py-0.5 text-ui-micro text-muted-foreground">{KIND_LABEL[asset.kind]}</span>
        </div>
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

        <div
          className={cn("group relative mt-3 flex aspect-[16/10] items-center justify-center overflow-hidden rounded-md border border-border bg-stage", onLightbox && "cursor-zoom-in")}
          onClick={() => onLightbox?.(asset)}
        >
          {asset.image_url ? (
            <img src={asset.image_url} alt={asset.name} className={cn("size-full", asset.kind === "character" ? "object-top object-cover" : "object-cover")} />
          ) : (
            <div className="flex flex-col items-center gap-2 text-subtle-foreground">
              <ImageIcon className="size-6" strokeWidth={1.5} />
              <span className="text-ui-micro">待生成</span>
            </div>
          )}
          {asset.image_url ? (
            <div className="absolute top-2 right-2 flex gap-1 opacity-0 transition-opacity group-hover:opacity-100">
              <button type="button" aria-label="放大预览" onClick={(event) => { event.stopPropagation(); onLightbox?.(asset) }} className="flex size-6 cursor-pointer items-center justify-center rounded bg-stage/80 text-stage-foreground backdrop-blur">
                <Maximize2 className="size-3" />
              </button>
              <a href={asset.image_url} download aria-label="下载原图" onClick={(event) => event.stopPropagation()} className="flex size-6 cursor-pointer items-center justify-center rounded bg-stage/80 text-stage-foreground backdrop-blur">
                <Download className="size-3" />
              </a>
            </div>
          ) : null}
        </div>

        <TabsList className="mt-3 grid h-7 w-full grid-cols-2 rounded-md border border-border bg-canvas p-0.5">
          <TabsTrigger value="prompt" className="h-6 rounded text-ui-micro data-[state=active]:bg-accent data-[state=active]:text-foreground">提示词与设定</TabsTrigger>
          <TabsTrigger value="refs" className="h-6 rounded text-ui-micro data-[state=active]:bg-accent data-[state=active]:text-foreground">版本与引用</TabsTrigger>
        </TabsList>
      </div>

      <TabsContent value="prompt" className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
          <section className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-ui-label font-semibold text-foreground">生图提示词</h3>
              <div className="flex items-center gap-1">
                <span className="size-1.5 rounded-full bg-success" title="自动保存" />
                <Button size="icon-xs" variant="ghost" onClick={handleCopy} disabled={!draft.trim()} aria-label="复制提示词" className="size-6">
                  {copied ? <Check className="size-3 text-success-strong" /> : <Copy className="size-3" />}
                </Button>
              </div>
            </div>
            <textarea
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              readOnly={!editable}
              aria-label={`${asset.name} 的母图提示词`}
              placeholder="还没有母图提示词；可重新提取资产或在这里手工补全"
              className="text-ui-body min-h-[168px] w-full resize-y rounded-xl border border-border-strong bg-secondary px-3.5 py-3 leading-relaxed text-body-ink outline-none placeholder:text-subtle-foreground focus:border-primary"
            />
            <div className="flex items-center justify-between gap-2">
              <span className="text-ui-micro text-muted-foreground">{editable ? dirty ? "有未保存修改" : "已保存" : "只读"}</span>
              {editable ? (
                <Button size="xs" variant="outline" disabled={!dirty || saving} onClick={() => void handleSave()} className="h-6">
                  {saving ? <Spinner className="size-3" /> : <Check className="size-3" />}{saving ? "保存中…" : "保存"}
                </Button>
              ) : null}
            </div>
          </section>

          <section className="space-y-2">
            <h3 className="text-ui-label font-semibold text-foreground">设定描述</h3>
            <p className="text-ui-label line-clamp-3 leading-relaxed text-body-ink">{description || "（暂无设定描述）"}</p>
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
              <div className="rounded-md border border-border/60 bg-muted/15 p-2.5 text-ui-micro space-y-2">
                <div>
                  <span className="text-muted-foreground">H3 音色句：</span>
                  <span className="text-body-ink">{voice || "（暂无音色句）"}</span>
                </div>
                <div className="space-y-1">
                  <span className="text-muted-foreground">持久特征</span>
                  {traits.length > 0 ? traits.map((trait) => (
                    <div key={trait.trait_id} className="rounded border border-border/50 bg-background/60 px-2 py-1">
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
            <details className="rounded-md border border-border/60 bg-muted/10">
              <summary className="cursor-pointer px-3 py-2 text-ui-label font-semibold text-foreground">资产提示词分层详情</summary>
              <div className="space-y-2 border-t border-border/60 p-3">
                {promptLocks.map(([label, text]) => (
                  <div key={label} className="space-y-1 rounded border border-border/50 bg-background/60 p-2">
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
                  <MediaGrid compact initialLookUid={selectedLookUid} project={project} identities={identity ? [identity] : []} looks={assetLooks} mediaIndex={mediaIndex} onRefresh={onSaved} />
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
                  <div key={trait.trait_id} className="rounded border border-border/50 bg-muted/15 px-2 py-1 text-ui-micro">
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
        <div className="flex shrink-0 items-center gap-2 border-t border-border bg-sidebar p-3.5">
          {onGenerate ? (
            <Button size="sm" onClick={() => onGenerate(asset)} disabled={generateDisabled} aria-label={asset.image_url ? "重新生成" : "AI 生成"} className="h-10 flex-1 gap-1.5 rounded-lg bg-cta text-cta-foreground hover:bg-cta-hover hover:text-cta-foreground font-semibold">
              {isGenerating ? <Spinner className="size-3.5" /> : <Sparkles className="size-3.5" />}
              {isGenerating ? "生成中…" : asset.image_url ? "重新生成图像" : "AI 生成图像"}
            </Button>
          ) : null}
          {onReplaceImage ? (
            <Button size="sm" variant="outline" disabled={!canRun} onClick={() => replaceInputRef.current?.click()} className="h-10 gap-1.5 rounded-lg border border-border-strong bg-secondary text-foreground hover:bg-accent hover:text-foreground">
              <Upload className="size-3.5" />上传
            </Button>
          ) : null}
          <input ref={replaceInputRef} type="file" accept="image/*" aria-label={`选择 ${asset.name} 的替换图文件`} className="hidden" onChange={(event) => { const file = event.target.files?.[0]; if (file) onReplaceImage?.(asset, file); event.target.value = "" }} />
        </div>
      ) : null}

      {project && identity ? (
        <LookEditorDialog open={lookEditorOpen} project={project} revision={revision} identity={identity} look={editingLook} entityLooks={assetLooks} onOpenChange={setLookEditorOpen} onSaved={onSaved} />
      ) : null}
      {project ? (
        <IdentityEditorDialog open={identityEditorOpen} project={project} revision={revision} identity={identity ?? null} identities={identities} onOpenChange={setIdentityEditorOpen} onSaved={onSaved} />
      ) : null}
    </Tabs>
  )
}
