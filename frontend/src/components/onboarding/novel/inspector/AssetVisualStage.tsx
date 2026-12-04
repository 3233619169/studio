import * as React from "react"
import { ChevronDown, Download, ImageIcon, Maximize2 } from "lucide-react"

import { mediaObjectUrl, type MediaRole } from "@/api/actions"
import { ROLE_ASPECT_HINT, ROLE_ASPECT_RATIO, ROLE_LABEL_MAP } from "@/lib/novelFlow/storyboard"
import { cn } from "@/lib/utils"
import type { AssetListItem, AssetMediaIndex } from "@/types"

import { latestEntryOf, selectReferenceEntry, type MediaEntryWithHero } from "./mediaSelection"

export interface AssetVisualStageProps {
  asset: AssetListItem
  /** 携带 target_role / target_look_uid 的操作资产，供拖拽上传替换定向写入当前视角。 */
  actionAsset: AssetListItem
  project?: string
  activeRoleMap: AssetMediaIndex[string]
  selectedRole: MediaRole
  heroRole: MediaRole
  primaryRoles: readonly MediaRole[]
  optionalRoles: readonly MediaRole[]
  upstreamRoles: readonly MediaRole[]
  activeMediaEntry?: MediaEntryWithHero
  previewUrl: string
  heroPreviewUrl: string
  backMissingAppearance: boolean
  backMissingFullBody: boolean
  onSelectRole: (role: MediaRole) => void
  onPickReplaceFile?: () => void
  onReplaceImage?: (asset: AssetListItem, file: File) => void
  onLightbox?: (payload: { url: string; name: string; subtitle?: string }) => void
}

export function AssetVisualStage({
  asset,
  actionAsset,
  project,
  activeRoleMap,
  selectedRole,
  heroRole,
  primaryRoles,
  optionalRoles,
  upstreamRoles,
  activeMediaEntry,
  previewUrl,
  heroPreviewUrl,
  backMissingAppearance,
  backMissingFullBody,
  onSelectRole,
  onPickReplaceFile,
  onReplaceImage,
  onLightbox,
}: AssetVisualStageProps) {
  const [dragOver, setDragOver] = React.useState(false)
  const [imgError, setImgError] = React.useState(false)
  const [showExtraRoles, setShowExtraRoles] = React.useState(false)
  const extraRoles = React.useMemo(
    () => [...optionalRoles, ...upstreamRoles],
    [optionalRoles, upstreamRoles],
  )
  const hasImage = Boolean(previewUrl) && !imgError

  React.useEffect(() => setImgError(false), [previewUrl])
  // 选中补充视角或其已有媒体时自动展开槽位轨（只展开不收回）
  React.useEffect(() => {
    const extraTouched =
      extraRoles.includes(selectedRole) ||
      extraRoles.some((role) => (activeRoleMap[role]?.length ?? 0) > 0)
    if (extraTouched) setShowExtraRoles(true)
  }, [extraRoles, selectedRole, activeRoleMap])

  const heroReference = selectReferenceEntry(activeRoleMap[heroRole] ?? [])
  const heroDownloadUrl = heroReference?.file
    ? mediaObjectUrl(heroReference.file, project)
    : heroPreviewUrl
  const hasCurrentRoleMedia = (activeRoleMap[selectedRole]?.length ?? 0) > 0
  const slotLabel = ROLE_LABEL_MAP[selectedRole]
  const lightboxPayload = hasImage && onLightbox
    ? { url: previewUrl, name: asset.name, subtitle: slotLabel }
    : null

  const handleDrop = (event: React.DragEvent) => {
    event.preventDefault()
    setDragOver(false)
    const file = Array.from(event.dataTransfer.files).find((item) => item.type.startsWith("image/"))
    if (file && onReplaceImage) onReplaceImage(actionAsset, file)
  }

  const handleViewportClick = () => {
    if (lightboxPayload) {
      onLightbox?.(lightboxPayload)
      return
    }
    if (!hasImage && !imgError && onPickReplaceFile) onPickReplaceFile()
  }

  const renderSlotButton = (role: MediaRole) => {
    const entries = activeRoleMap[role] ?? []
    const latest = latestEntryOf(entries)
    const thumbUrl = latest?.file ? mediaObjectUrl(latest.file, project) : ""
    const selected = selectedRole === role
    return (
      <button
        key={role}
        type="button"
        aria-pressed={selected}
        onClick={() => onSelectRole(role)}
        className={cn(
          "flex w-full cursor-pointer items-center gap-2 rounded-lg border px-2 py-1.5 text-left transition-colors",
          selected
            ? "border-primary bg-card-elevated text-foreground"
            : "border-border bg-secondary text-muted-foreground hover:border-border-strong hover:text-foreground",
        )}
      >
        <span className="size-8 shrink-0 overflow-hidden rounded border border-border bg-stage" aria-hidden="true">
          {thumbUrl ? (
            <img src={thumbUrl} alt="" className="size-full object-cover" />
          ) : (
            <ImageIcon className="m-auto size-3.5 text-subtle-foreground" strokeWidth={1.5} />
          )}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-ui-label font-medium">{ROLE_LABEL_MAP[role]}</span>
          <span className="block font-mono text-ui-micro text-muted-foreground">{ROLE_ASPECT_RATIO[role]}</span>
        </span>
        <span
          className={cn("size-2 shrink-0 rounded-full", entries.length > 0 ? "bg-success" : "bg-muted-foreground/40")}
          title={entries.length > 0 ? "已出图" : "待生成"}
        />
      </button>
    )
  }

  return (
    <div className="shrink-0 border-b border-border bg-background px-4 py-3">
      <div className="grid grid-cols-1 items-stretch gap-3 sm:grid-cols-[200px_minmax(0,1fr)] 2xl:grid-cols-[224px_minmax(0,1fr)]">
        <div
          className={cn(
            "group relative flex h-[200px] 2xl:h-[224px] items-center justify-center overflow-hidden rounded-xl border bg-stage transition-colors",
            dragOver ? "border-primary bg-cta-tint" : "border-border",
            lightboxPayload && "cursor-zoom-in",
          )}
          onDragOver={(event) => {
            if (!onReplaceImage) return
            event.preventDefault()
            setDragOver(true)
          }}
          onDragLeave={(event) => {
            event.preventDefault()
            setDragOver(false)
          }}
          onDrop={handleDrop}
          onClick={handleViewportClick}
        >
          {hasImage ? (
            <img src={previewUrl} alt={asset.name} onError={() => setImgError(true)} className="size-full object-contain" />
          ) : imgError ? (
            <div className="flex flex-col items-center gap-2 px-3 text-center">
              <ImageIcon className="size-6 text-subtle-foreground" strokeWidth={1.5} />
              <p className="text-ui-micro font-medium text-warning-strong">图片加载失败</p>
              <p className="text-ui-micro leading-relaxed text-muted-foreground">图片文件读取失败，请重新上传或检查项目路径</p>
              {onPickReplaceFile ? (
                <button
                  type="button"
                  onClick={(event) => {
                    event.stopPropagation()
                    onPickReplaceFile()
                  }}
                  className="cursor-pointer rounded-md border border-border-strong bg-secondary px-2 py-1 text-ui-micro text-foreground hover:bg-accent"
                >
                  重新上传
                </button>
              ) : null}
            </div>
          ) : (
            <div className="flex flex-col items-center gap-1.5 text-subtle-foreground">
              <ImageIcon className="size-6" strokeWidth={1.5} />
              <span className="text-ui-micro">待生成</span>
              {onPickReplaceFile ? <span className="text-ui-micro">拖入或点击上传</span> : null}
            </div>
          )}
          {dragOver ? (
            <div className="absolute inset-0 flex items-center justify-center rounded-xl border-2 border-dashed border-primary bg-cta-tint text-ui-label font-semibold text-foreground">
              松开上传至此视角
            </div>
          ) : null}
          {hasImage ? (
            <>
              <div className="absolute top-2 right-2 flex gap-1 opacity-0 transition-opacity group-hover:opacity-100">
                {lightboxPayload ? (
                  <button
                    type="button"
                    aria-label="放大预览"
                    onClick={(event) => {
                      event.stopPropagation()
                      onLightbox?.(lightboxPayload)
                    }}
                    className="flex size-7 cursor-pointer items-center justify-center rounded-md bg-stage/80 text-stage-foreground backdrop-blur"
                  >
                    <Maximize2 className="size-3.5" />
                  </button>
                ) : null}
                <a
                  href={previewUrl}
                  download
                  aria-label="下载原图"
                  onClick={(event) => event.stopPropagation()}
                  className="flex size-7 cursor-pointer items-center justify-center rounded-md bg-stage/80 text-stage-foreground backdrop-blur"
                >
                  <Download className="size-3.5" />
                </a>
              </div>
              <span className="absolute bottom-2 left-2 rounded bg-stage/80 px-1.5 py-0.5 font-mono text-ui-micro text-body-ink backdrop-blur-sm">
                {`${slotLabel} · ${ROLE_ASPECT_RATIO[selectedRole]}`}{activeMediaEntry?.is_hero ? " · 主图" : ""}
              </span>
            </>
          ) : null}
        </div>

        <div className="flex min-w-0 flex-col justify-between gap-2">
          <div className="flex items-center justify-between gap-2">
            <span className="text-ui-micro font-medium text-muted-foreground">视角槽位</span>
            <span className="font-mono text-ui-micro text-muted-foreground">{ROLE_ASPECT_RATIO[selectedRole]}</span>
          </div>
          <div className="space-y-1.5" role="group" aria-label="生图视角">
            {primaryRoles.map(renderSlotButton)}
          </div>
          {extraRoles.length > 0 ? (
            <div className="space-y-1.5">
              <button
                type="button"
                aria-expanded={showExtraRoles}
                onClick={() => setShowExtraRoles((value) => !value)}
                className="flex cursor-pointer items-center gap-1 rounded-lg px-1 py-0.5 text-left text-ui-micro font-medium text-muted-foreground hover:text-foreground"
              >
                <ChevronDown className={cn("size-3 transition-transform", showExtraRoles && "rotate-180")} />
                补充视角与设定母板
              </button>
              {showExtraRoles ? <div className="space-y-1.5">{extraRoles.map(renderSlotButton)}</div> : null}
            </div>
          ) : null}
          <div className="rounded-lg border border-border bg-stage-muted px-2.5 py-1.5 text-ui-micro text-muted-foreground">
            {(selectedRole === "back" || selectedRole === "side") && (backMissingAppearance || backMissingFullBody) ? (
              <span className="text-warning-strong">
                {backMissingFullBody
                  ? "全身视角生成需先补齐「全身正面」前置视角"
                  : "全身视角生成需先补齐「半身母图」前置视角"}
                ；AI 生成前请先补齐前置视角，外部手工生图可直接上传
              </span>
            ) : !hasCurrentRoleMedia && heroDownloadUrl ? (
              <span>
                已自动绑定主图作垫图参考 ·{" "}
                <a href={heroDownloadUrl} download className="font-medium text-primary underline underline-offset-2">
                  下载主图
                </a>
              </span>
            ) : (
              <span>{ROLE_ASPECT_HINT[selectedRole]}</span>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}