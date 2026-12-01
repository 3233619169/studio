import * as React from "react"
import { ArrowUpRight, Check, Copy, Download, Image as ImageIcon, RefreshCw, Save, Upload } from "lucide-react"

import type { H3SegmentPayload } from "@/api/streaming"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { cn } from "@/lib/utils"

export interface StoryboardSegmentInspectorProps {
  segment: H3SegmentPayload
  ratio: string
  resolution: string
  prompt: string
  basePrompt: string
  isSaving: boolean
  isCopied: boolean
  isRegenerating: boolean
  thinkingText?: string
  thinkingElapsedSec?: number
  generatedAt?: string
  model?: string
  chapterStale?: boolean
  running?: boolean
  modelLabel?: string
  missingAssetCount?: number
  onPromptChange: (value: string) => void
  onSavePrompt: () => void
  onCopyPrompt: () => void
  onDownloadRefs: () => void
  onSelectRef?: (code: string) => void
  onUpload?: (file: File) => void
  onGoAssets?: () => void
  onOpenConfig?: () => void
}

export function StoryboardSegmentInspector({
  segment,
  ratio,
  resolution,
  prompt,
  basePrompt,
  isSaving,
  isCopied,
  isRegenerating,
  modelLabel,
  missingAssetCount = 0,
  onPromptChange,
  onSavePrompt,
  onCopyPrompt,
  onDownloadRefs,
  onSelectRef,
  onUpload,
  onGoAssets,
  onOpenConfig,
}: StoryboardSegmentInspectorProps) {
  const uploadRef = React.useRef<HTMLInputElement>(null)
  const refs = segment.ref_images || []
  const isModified = prompt !== basePrompt
  const seconds = segment.duration_sec || 0
  const status = segment.video_url ? "已成片" : segment.prompt_state === "stale" ? "待重编" : "待生成"
  const statusDot = segment.video_url ? "bg-success" : segment.prompt_state === "stale" ? "bg-destructive" : "bg-warning"

  return (
    <div className="flex h-full min-h-0 flex-col bg-sidebar">
      <div className="flex h-12 shrink-0 items-center justify-between border-b border-border px-4">
        <h2 className="text-ui-heading font-mono font-semibold text-foreground">段 {String(segment.segment_id).padStart(2, "0")}</h2>
        <span className="flex items-center gap-1.5 rounded-full border border-border bg-card-elevated px-2 py-0.5 text-ui-micro text-body-ink">
          <span className={cn("size-1.5 rounded-full", statusDot)} />
          {status}
        </span>
      </div>

      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-4">
        <section className="space-y-2">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-ui-label font-semibold text-foreground">绑定参考资产</h3>
            <span className="font-mono text-ui-micro text-muted-foreground">{refs.length} 项</span>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {refs.map((ref, index) => (
              <button
                key={`${ref.slot}-${ref.code}-${index}`}
                type="button"
                disabled={!onSelectRef}
                onClick={() => onSelectRef?.(ref.code)}
                title={onSelectRef ? `跳转到资产库定位「${ref.name}」` : undefined}
                className="flex h-8 cursor-pointer items-center gap-1.5 rounded-lg border border-border-strong bg-secondary px-2 text-ui-micro font-medium text-body-ink transition-colors enabled:hover:border-input disabled:cursor-default"
              >
                <span className="relative size-5 overflow-hidden rounded-full bg-stage">
                  {ref.image_url ? <img src={ref.image_url} alt={ref.name} className="size-full object-cover" /> : <span className="flex size-full items-center justify-center"><ImageIcon className="size-3 text-muted-foreground" /></span>}
                  {!ref.image_url ? <span className="absolute right-0 bottom-0 size-1 rounded-full bg-warning" /> : null}
                </span>
                {ref.name}
                {/* 芯片点击是「跳转到资产库定位」，不是移除绑定：用外跳箭头，
                    不用 ×（会被误读成关闭/删除绑定资产） */}
                <ArrowUpRight className="size-3 shrink-0 text-muted-foreground" />
              </button>
            ))}
            {refs.length === 0 ? <span className="text-ui-micro text-muted-foreground">未绑定参考资产</span> : null}
          </div>
        </section>

        <section className="space-y-2">
          <h3 className="text-ui-label font-semibold text-foreground">生成参数</h3>
          {/* 首列给模型名 1.6 倍弹性宽度，其余列按内容自适应：
              等宽四分会把「Seedance 2.0」截成 Seedan... */}
          <div className="grid grid-cols-[minmax(0,1.6fr)_auto_auto_auto] gap-1.5">
            <button type="button" onClick={onOpenConfig} className="h-8 truncate rounded-lg border border-border-strong bg-secondary px-2 text-left text-ui-micro font-medium text-body-ink hover:border-input">{modelLabel || "图生视频"}</button>
            <span className="flex h-8 items-center justify-center rounded-lg border border-border-strong bg-secondary px-2.5 font-mono text-ui-micro font-medium text-body-ink">{ratio}</span>
            <span className="flex h-8 items-center justify-center rounded-lg border border-border-strong bg-secondary px-2.5 font-mono text-ui-micro font-medium text-body-ink">{resolution}</span>
            <span className="flex h-8 items-center justify-center rounded-lg border border-border-strong bg-secondary px-2.5 font-mono text-ui-micro font-medium text-body-ink">{seconds}s</span>
          </div>
        </section>

        <section className="flex min-h-[180px] flex-1 flex-col gap-2">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-ui-label font-semibold text-foreground">视频提示词</h3>
            <div className="flex items-center gap-0.5">
              {isModified ? <Badge variant="outline" className="h-5 px-1.5">手改稿</Badge> : null}
              <Button size="icon-xs" variant="ghost" className="size-6" onClick={onSavePrompt} disabled={isSaving || !isModified} aria-label="保存提示词" title="保存提示词">
                {isSaving ? <Spinner className="size-3" /> : <Save className="size-3" />}
              </Button>
              <Button size="icon-xs" variant="ghost" className="size-6" onClick={onCopyPrompt} aria-label="复制提示词" title="复制提示词">
                {isCopied ? <Check className="size-3 text-success-strong" /> : <Copy className="size-3" />}
              </Button>
              <Button size="icon-xs" variant="ghost" className="size-6" onClick={onDownloadRefs} disabled={refs.length === 0} aria-label="下载参考图" title="下载参考图">
                <Download className="size-3" />
              </Button>
            </div>
          </div>
          <textarea
            value={prompt}
            onChange={(event) => onPromptChange(event.target.value)}
            aria-label="本段提示词"
            placeholder="描述镜头运动、角色动作、光影氛围与连续性约束..."
            className="text-ui-body min-h-[190px] w-full flex-1 resize-y rounded-xl border border-border-strong bg-secondary px-3.5 py-3 leading-relaxed text-body-ink outline-none placeholder:text-subtle-foreground focus:border-ring"
          />
          <div className="flex items-center justify-between text-ui-micro text-muted-foreground">
            <span>{segment.prompt_state === "stale" ? "提示词已过期，保存分镜卡后会自动重编" : "由分镜卡编译，可临时手改"}</span>
            {isRegenerating ? <RefreshCw className="size-3 animate-spin text-info-strong" /> : null}
          </div>
        </section>
      </div>

      <div className="shrink-0 space-y-2 border-t border-border bg-sidebar p-3.5">
        {missingAssetCount > 0 ? (
          <div className="flex items-center justify-between gap-2 text-ui-micro text-warning-strong">
            <span className="flex min-w-0 items-center gap-1.5"><span className="size-1.5 shrink-0 rounded-full bg-warning" />关联资产尚未生图 ({missingAssetCount})</span>
            <button type="button" onClick={onGoAssets} className="shrink-0 font-medium hover:underline">去补齐 →</button>
          </div>
        ) : null}
        {/* 真实出片路径：下载参考图包 + 复制提示词 → 外部网页生成 → 上传成片回填。
            后端 generate-segment-video 是诚实 fail-fast 桩，UI 不假装能 API 直出。 */}
        <p className="text-ui-micro leading-relaxed text-muted-foreground">
          参考图包 + 提示词 → 到即梦/H3 网页生成 → 上传成片回填
        </p>
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            onClick={onDownloadRefs}
            disabled={refs.length === 0}
            aria-label="导出出片包"
            className="h-10 flex-1 gap-1.5 rounded-lg bg-cta text-cta-foreground hover:bg-cta-hover font-semibold"
          >
            <Download className="size-4" />
            导出出片包
          </Button>
          <Button size="icon-sm" variant="outline" onClick={() => uploadRef.current?.click()} disabled={!onUpload} aria-label="上传本地视频" title="上传本地视频" className="size-10 rounded-lg border-border-strong bg-secondary">
            <Upload className="size-4" />
          </Button>
          <input ref={uploadRef} type="file" accept="video/mp4,video/*" className="hidden" onChange={(event) => { const file = event.target.files?.[0]; if (file) onUpload?.(file); event.target.value = "" }} />
        </div>
      </div>
    </div>
  )
}
