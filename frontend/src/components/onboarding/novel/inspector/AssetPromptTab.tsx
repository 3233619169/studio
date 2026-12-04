import * as React from "react"
import { Check, Copy, Download } from "lucide-react"

import type { MediaRole } from "@/api/actions"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { ROLE_LABEL_MAP } from "@/lib/novelFlow/storyboard"
import { cn } from "@/lib/utils"
import type { RegistryLook } from "@/types"

export interface AssetPromptTabProps {
  assetName: string
  slotLabel: string
  draft: string
  editable: boolean
  dirty: boolean
  saving: boolean
  onDraftChange: (value: string) => void
  onSave: () => void
  /** 全身衍生视角（back/side）由总装配传入的两列前置参考卡（缺失项展示占位提示）。 */
  backReferences?: Array<{ label: string; url: string; missingHint: string }>
  pixelQaImages: Array<{ role: MediaRole; mediaId: string; url: string }>
  exportFilenameBase: string
}

/** 子造型没有独立视角提示词时，继承资产基线并显式追加本次造型变化。 */
export function appendLookVariation(
  prompt: string,
  look: RegistryLook | null,
  role: MediaRole,
): string {
  if (!look || look.variant_type === "base" || look.view_prompts?.[role]?.trim() || !prompt) return prompt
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

export function AssetPromptTab({
  assetName,
  slotLabel,
  draft,
  editable,
  dirty,
  saving,
  onDraftChange,
  onSave,
  backReferences,
  pixelQaImages,
  exportFilenameBase,
}: AssetPromptTabProps) {
  const [copied, setCopied] = React.useState(false)
  const [qaExporting, setQaExporting] = React.useState(false)
  const [qaExportError, setQaExportError] = React.useState("")

  const handleCopy = () => {
    const text = draft.trim()
    if (!text) return
    void navigator.clipboard.writeText(text)
    setCopied(true)
    window.setTimeout(() => setCopied(false), 1500)
  }

  const exportQaCollage = async () => {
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
      link.download = `${exportFilenameBase}-pixel-qa.png`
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

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <h3 className="text-ui-label font-semibold text-foreground">{`${slotLabel} · 生图提示词`}</h3>
          <span className={cn("text-ui-micro", dirty ? "font-medium text-warning-strong" : "text-muted-foreground")}>
            {dirty ? "未保存" : editable ? "已保存" : "只读"}
          </span>
        </div>
        <div className="flex items-center gap-1">
          <span className="font-mono text-ui-micro tabular-nums text-muted-foreground">{draft.length} 字</span>
          <Button size="icon-xs" variant="ghost" onClick={handleCopy} disabled={!draft.trim()} aria-label="复制提示词" className="size-6">
            {copied ? <Check className="size-3 text-success-strong" /> : <Copy className="size-3" />}
          </Button>
          {editable ? (
            <Button
              size="xs"
              variant="outline"
              disabled={!dirty || saving}
              onClick={onSave}
              title="快捷键 ⌘S / Ctrl+S"
              className="h-6 gap-1"
            >
              {saving ? <Spinner className="size-3" /> : <Check className="size-3" />}
              {saving ? "保存中…" : "保存"}
            </Button>
          ) : null}
        </div>
      </div>
      <textarea
        value={draft}
        onChange={(event) => onDraftChange(event.target.value)}
        onKeyDown={(event) => {
          if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
            event.preventDefault()
            if (editable && dirty && !saving) onSave()
          }
        }}
        readOnly={!editable}
        aria-label={`${assetName} 的母图提示词`}
        placeholder="还没有母图提示词；可重新提取资产或在这里手工补全"
        className="text-ui-body min-h-[210px] w-full resize-y rounded-xl border border-border-strong bg-secondary px-3.5 py-3 leading-relaxed text-body-ink outline-none placeholder:text-subtle-foreground focus:border-primary"
      />
      {backReferences && backReferences.length > 0 ? (
        <section className="space-y-2 rounded-md border border-border bg-stage-muted p-2.5" aria-label="背面生成前置参考">
          <h4 className="text-ui-micro font-medium text-foreground">全身视角生成前置参考</h4>
          <div className="grid grid-cols-2 gap-2">
            {backReferences.map(({ label, url, missingHint }) => (
              <figure key={label} className="min-w-0 space-y-1 rounded border border-border bg-background p-1.5">
                {url ? (
                  <img src={url} alt={`${label}参考缩略图`} className="aspect-[3/4] w-full rounded object-cover" />
                ) : (
                  <div className="flex aspect-[3/4] items-center justify-center rounded border border-dashed border-border text-center text-ui-micro text-muted-foreground">
                    {missingHint}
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
            ))}
          </div>
        </section>
      ) : null}
      {pixelQaImages.length >= 2 ? (
        <details className="rounded-md border border-border bg-stage-muted" data-testid="pixel-qa-collage">
          <summary className="cursor-pointer px-3 py-2 text-ui-micro font-medium text-foreground">多视图拼图对比</summary>
          <div className="space-y-2 border-t border-border p-3">
            <p className="text-ui-micro leading-relaxed text-muted-foreground">
              并排保留当前造型真实单图的原生像素，不缩放、不补画；仅在本地导出，不调用模型。
            </p>
            <div className="grid grid-cols-2 gap-2" aria-label="真实像素拼图缩略图">
              {pixelQaImages.map(({ role, mediaId, url }) => (
                <figure key={mediaId} className="min-w-0 space-y-1">
                  <img
                    src={url}
                    alt={`${ROLE_LABEL_MAP[role]} 真实像素缩略图`}
                    crossOrigin="anonymous"
                    className="aspect-[3/4] w-full rounded border border-border bg-stage-muted/40 object-contain"
                  />
                  <figcaption className="truncate text-center text-ui-micro text-muted-foreground">{ROLE_LABEL_MAP[role]}</figcaption>
                </figure>
              ))}
            </div>
            <Button size="xs" variant="outline" disabled={qaExporting} onClick={() => void exportQaCollage()} className="h-7 gap-1">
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
    </div>
  )
}