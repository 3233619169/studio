import * as React from "react"

import type { ChapterItem } from "@/types"
import type { FlowMessage, FlowRequestState, ScriptOutputMode } from "@/lib/novelFlow/types"
import type { ScriptSourceMap } from "@/lib/scriptSourceMap"
import { ChapterScriptLiveCanvas } from "@/components/onboarding/novel/ChapterScriptLiveCanvas"
import { ScriptCompareView } from "@/components/onboarding/novel/ScriptCompareView"
import { ScriptReader } from "@/components/onboarding/novel/ScriptReader"
import { PaneLabel } from "@/components/onboarding/novel/stages/PaneLabel"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Spinner } from "@/components/ui/spinner"

export type ScriptStageView = "script" | "compare" | "source"
export type ScriptStageStatus = "pending" | "running" | "done" | "failed"

export interface ScriptStageContentProps {
  view: ScriptStageView
  canvasShown: boolean
  chapter: ChapterItem
  status: ScriptStageStatus
  scriptText: string
  sourceText: string
  sourceLoading: boolean
  sourceExcerptFallback: boolean
  scriptLoadFailed: boolean
  readPct: number
  streamingActive: boolean
  scriptOutputMode?: ScriptOutputMode
  streamMessages?: readonly FlowMessage[]
  streamRequest?: FlowRequestState
  retryScript?: () => void
  onSwitchToScript: () => void
  onOpenAssetManage?: () => void
  onStartStoryboard?: (ep: number) => void
  scriptScrollRef: React.RefObject<HTMLDivElement | null>
  compareSourceRef: React.RefObject<HTMLDivElement | null>
  compareScriptRef: React.RefObject<HTMLDivElement | null>
  /** 场景↔原文段落映射（对照视图联动用；缺省/未对齐时联动降级） */
  sourceMap?: ScriptSourceMap | null
  scriptPendingEmpty: React.ReactNode
  scriptMissingEmpty: React.ReactNode
  scriptFailedEmpty: React.ReactNode
}

function withoutChapterHeading(text: string): string {
  return text.replace(/^\s*第\s*\d+\s*章[^\n]*\n+/, "").trimStart()
}

export function ScriptStageContent({
  view,
  canvasShown,
  chapter,
  status,
  scriptText,
  sourceText,
  sourceLoading,
  sourceExcerptFallback,
  scriptLoadFailed,
  streamingActive,
  scriptOutputMode,
  streamMessages,
  streamRequest,
  retryScript,
  onSwitchToScript,
  onOpenAssetManage,
  onStartStoryboard,
  scriptScrollRef,
  compareSourceRef,
  compareScriptRef,
  sourceMap = null,
  scriptPendingEmpty,
  scriptMissingEmpty,
  scriptFailedEmpty,
}: ScriptStageContentProps) {
  if (canvasShown) {
    return (
      <div className="min-h-0 flex-1">
        <ChapterScriptLiveCanvas
          chapter={chapter}
          streamMessages={streamMessages}
          streamRequest={streamRequest}
          streamingActive={streamingActive}
          isAssetExtract={false}
          isStoryboard={false}
          scriptOutputMode={scriptOutputMode}
          onSwitchToScript={onSwitchToScript}
          onOpenAssetManage={onOpenAssetManage}
          onStartStoryboard={onStartStoryboard}
          onRetryScript={retryScript}
        />
      </div>
    )
  }

  if (view === "source") {
    return sourceLoading && !sourceText ? (
      <div className="flex h-full min-h-0 flex-1 flex-col items-center justify-center gap-3 p-8">
        <Spinner className="text-info size-6" />
        <p className="text-ui-label text-muted-foreground">正在加载原著正文…</p>
      </div>
    ) : (
      <ScrollArea className="min-h-0 flex-1 bg-canvas">
        <div className="mx-auto my-6 w-full max-w-[760px] rounded-xl border border-border bg-screenplay surface-inset px-10 py-8">
          <PaneLabel>原文</PaneLabel>
          <h2 className="mb-5 border-b border-border pb-3 text-ui-heading font-semibold tracking-tight text-foreground">
            {chapter.num === 0
              ? `序章 · ${chapter.title}`
              : `第 ${chapter.num} 章${chapter.title ? ` · ${chapter.title}` : ""}`}
          </h2>
          <p className="text-ui-body leading-[1.85] break-words whitespace-pre-wrap text-body-ink">
            {withoutChapterHeading(sourceText) || "（暂无正文内容）"}
          </p>
          {sourceExcerptFallback ? (
            <p className="text-ui-micro mt-6 text-muted-foreground">当前展示本章摘要预览。</p>
          ) : null}
        </div>
      </ScrollArea>
    )
  }

  if (view === "compare") {
    return (
      <ScriptCompareView
        chapter={chapter}
        status={status}
        scriptText={scriptText}
        sourceText={sourceText}
        sourceLoading={sourceLoading}
        sourceExcerptFallback={sourceExcerptFallback}
        scriptLoadFailed={scriptLoadFailed}
        sourceMap={sourceMap}
        compareSourceRef={compareSourceRef}
        compareScriptRef={compareScriptRef}
        scriptPendingEmpty={scriptPendingEmpty}
        scriptMissingEmpty={scriptMissingEmpty}
        scriptFailedEmpty={scriptFailedEmpty}
      />
    )
  }

  if (status === "done") {
    return scriptText ? (
      <div ref={scriptScrollRef} className="flex min-h-0 flex-1 flex-col bg-canvas">
        <ScrollArea className="min-h-0 flex-1">
          <div className="mx-auto my-6 w-full max-w-[760px] rounded-xl border border-border bg-screenplay surface-inset px-10 py-8">
            <PaneLabel aside={`${scriptText.length.toLocaleString()} 字`}>标准剧本</PaneLabel>
            <h2 className="mb-5 border-b border-border pb-3 text-ui-heading font-semibold tracking-tight text-foreground">
              {chapter.num === 0
                ? `序章 · ${chapter.title}`
                : `第 ${chapter.num} 章${chapter.title ? ` · ${chapter.title}` : ""}`}
            </h2>
            <ScriptReader text={scriptText} anchorable />
          </div>
        </ScrollArea>
      </div>
    ) : scriptLoadFailed ? (
      scriptMissingEmpty
    ) : (
      <div className="flex h-full flex-col items-center justify-center gap-3 p-8">
        <Spinner className="text-info size-6" />
        <p className="text-ui-label text-muted-foreground">正在读取剧本正稿…</p>
      </div>
    )
  }

  return status === "failed" ? scriptFailedEmpty : scriptPendingEmpty
}
