import * as React from "react"

import { cn } from "@/lib/utils"
import {
  sceneSpanOf,
  scenesForParagraph,
  splitNovelParagraphs,
  type ScriptSourceMap,
} from "@/lib/scriptSourceMap"
import { ScriptReader } from "@/components/onboarding/novel/ScriptReader"
import { PaneLabel } from "@/components/onboarding/novel/stages/PaneLabel"
import type { ScriptStageStatus } from "@/components/onboarding/novel/stages/ScriptStageContent"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Spinner } from "@/components/ui/spinner"
import type { ChapterItem } from "@/types"

/**
 * 对照视图（原文 | 剧本）——活动段联动模型，取代旧的「双向滚动镜像」。
 *
 * 为什么不做连续镜像滚动：两栏内容长短不一，比例映射必然错位；两栏 scroll 事件
 * 互相回写会形成滚动打架（镜像回写的 scroll 事件在锁释放后才到达，触发反向镜像），
 * 这是对照视图滑动抖动的根因。CAT 工具（Smartcat/Trados/memoQ）的成熟做法是
 * 「活动段驱动」：高亮随滚动走，跳转只单向滚一次（用户滚动可原生打断平滑动画）。
 *
 * 联动规则（映射来自 GET /api/script/source-map，锚点=保真清单逐字出处+台词逐字命中）：
 *  · 滚动剧本栏 → IntersectionObserver 跟踪当前场景 → 原文栏对应段落高亮（只高亮不滚动）
 *  · 点击场景块 → 原文栏平滑滚到 para_start（映射驱动；未映射回退按场序估算比例）
 *  · 点击原文段落 → 反查引用它的场景 → 剧本栏平滑滚到该场景
 */

interface ScriptCompareViewProps {
  chapter: ChapterItem
  status: ScriptStageStatus
  scriptText: string
  sourceText: string
  sourceLoading: boolean
  sourceExcerptFallback: boolean
  scriptLoadFailed: boolean
  /** 场景↔段落映射；null/段落口径不一致时联动静默降级（不显示假映射） */
  sourceMap: ScriptSourceMap | null
  compareSourceRef: React.RefObject<HTMLDivElement | null>
  compareScriptRef: React.RefObject<HTMLDivElement | null>
  scriptPendingEmpty: React.ReactNode
  scriptMissingEmpty: React.ReactNode
  scriptFailedEmpty: React.ReactNode
}

function viewportOf(el: HTMLDivElement | null): HTMLElement | null {
  return el?.querySelector<HTMLElement>('[data-slot="scroll-area-viewport"]') ?? null
}

/** 视口内相对定位平滑滚动：不用 scrollIntoView（它会连带滚动所有可滚祖先，包括页面） */
function smoothScrollToNode(viewport: HTMLElement, node: HTMLElement, offsetPx: number) {
  const top =
    node.getBoundingClientRect().top - viewport.getBoundingClientRect().top + viewport.scrollTop - offsetPx
  viewport.scrollTo({ top: Math.max(0, top), behavior: "smooth" })
}

export function ScriptCompareView({
  chapter,
  status,
  scriptText,
  sourceText,
  sourceLoading,
  sourceExcerptFallback,
  scriptLoadFailed,
  sourceMap,
  compareSourceRef,
  compareScriptRef,
  scriptPendingEmpty,
  scriptMissingEmpty,
  scriptFailedEmpty,
}: ScriptCompareViewProps) {
  const paragraphs = React.useMemo(() => splitNovelParagraphs(sourceText), [sourceText])

  // 段落口径对齐才启用联动：前后端分段规则互为镜像，但正文源不一致（如摘要回退）
  // 时索引会失真——宁可不给联动，不给错联动。
  const mapReady =
    !!sourceMap &&
    sourceMap.has_script &&
    sourceMap.paragraphs_count === paragraphs.length &&
    sourceMap.total_scenes > 0

  const sceneSpans = React.useMemo(() => {
    const spans = new Map<number, { start: number; end: number }>()
    if (!mapReady || !sourceMap) return spans
    for (const scene of sourceMap.scenes) {
      const span = sceneSpanOf(sourceMap, scene.scene_no)
      if (span) spans.set(scene.scene_no, span)
    }
    return spans
  }, [mapReady, sourceMap])

  // 滚动剧本栏 → 跟踪当前场景（只驱动原文高亮，不驱动滚动）
  const [trackedSceneNo, setTrackedSceneNo] = React.useState<number | null>(null)

  React.useEffect(() => {
    setTrackedSceneNo(null) // 换章/换稿后旧场景号不再可信，等 IO 重新上报
    if (!mapReady || typeof IntersectionObserver === "undefined") return
    const viewport = viewportOf(compareScriptRef.current)
    if (!viewport) return
    const nodes = Array.from(viewport.querySelectorAll<HTMLElement>("[data-scene-no]"))
    if (nodes.length === 0) return
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue
          const sceneNo = Number((entry.target as HTMLElement).dataset.sceneNo)
          if (Number.isFinite(sceneNo)) setTrackedSceneNo(sceneNo)
        }
      },
      { root: viewport, rootMargin: "-12% 0px -68% 0px", threshold: 0.01 },
    )
    nodes.forEach((node) => observer.observe(node))
    return () => observer.disconnect()
  }, [mapReady, scriptText, compareScriptRef])

  const highlightedParas = React.useMemo(() => {
    const set = new Set<number>()
    if (!mapReady || trackedSceneNo === null) return set
    const span = sceneSpans.get(trackedSceneNo)
    if (span) {
      for (let p = span.start; p <= span.end; p += 1) set.add(p)
    }
    return set
  }, [mapReady, trackedSceneNo, sceneSpans])

  const handleSceneSelect = React.useCallback(
    (sceneNo: number) => {
      const viewport = viewportOf(compareSourceRef.current)
      if (!viewport) return
      const span = sceneSpans.get(sceneNo)
      if (span) {
        const node = viewport.querySelector<HTMLElement>(`[data-para="${span.start}"]`)
        if (node) smoothScrollToNode(viewport, node, 24)
        return
      }
      // 未映射场景：回退按场序估算比例（旧行为），功能不回退
      const sceneIndex = sceneNo - 1
      const maxScroll = viewport.scrollHeight - viewport.clientHeight
      const total = Math.max(sourceMap?.total_scenes ?? sceneIndex + 1, 1)
      viewport.scrollTo({
        top: Math.round(Math.max(0, maxScroll) * (total > 1 ? sceneIndex / (total - 1) : 0)),
        behavior: "smooth",
      })
    },
    [sceneSpans, compareSourceRef, sourceMap],
  )

  const handleParaClick = React.useCallback(
    (para: number) => {
      if (!mapReady) return
      const scenes = scenesForParagraph(sourceMap, para)
      if (scenes.length === 0) return
      const viewport = viewportOf(compareScriptRef.current)
      const node = viewport?.querySelector<HTMLElement>(`#scene-${scenes[0]}`)
      if (viewport && node) smoothScrollToNode(viewport, node, 16)
    },
    [mapReady, sourceMap, compareScriptRef],
  )

  return (
    <div className="mx-auto grid min-h-0 w-full max-w-[1360px] flex-1 grid-cols-1 gap-3 p-3 lg:grid-cols-2">
      <div
        ref={compareSourceRef}
        className="border-border bg-screenplay surface-inset flex min-h-0 flex-col overflow-hidden rounded-xl border"
      >
        <ScrollArea className="min-h-0 flex-1">
          <PaneLabel
            aside={
              mapReady && sourceMap
                ? `${sourceMap.mapped_scenes}/${sourceMap.total_scenes} 场已对照`
                : sourceText
                  ? `${sourceText.length.toLocaleString()} 字`
                  : "—"
            }
          >
            原文
          </PaneLabel>
          <div className="mx-auto w-full max-w-[580px] px-6 py-6">
            <h2 className="border-border mb-5 border-b pb-3 text-ui-heading font-semibold tracking-tight text-foreground">
              {chapter.num === 0
                ? `序章 · ${chapter.title}`
                : `第 ${chapter.num} 章${chapter.title ? ` · ${chapter.title}` : ""}`}
            </h2>
            {sourceLoading && !sourceText ? (
              <p className="text-ui-label text-muted-foreground flex items-center gap-2">
                <Spinner className="size-3.5" /> 正在加载原著正文…
              </p>
            ) : paragraphs.length > 0 ? (
              <div className="flex flex-col gap-4">
                {paragraphs.map((para, i) => {
                  const linked = mapReady && scenesForParagraph(sourceMap, i).length > 0
                  const highlighted = highlightedParas.has(i)
                  return (
                    <p
                      key={i}
                      data-para={i}
                      onClick={linked ? () => handleParaClick(i) : undefined}
                      className={cn(
                        "text-ui-body text-body-ink -mx-2 break-words rounded-md px-2 leading-[1.85] whitespace-pre-wrap",
                        highlighted && "bg-info/10 ring-info/30 ring-1",
                        linked && !highlighted && "hover:bg-muted/60 cursor-pointer",
                      )}
                    >
                      {para}
                    </p>
                  )
                })}
              </div>
            ) : (
              <p className="text-ui-body text-body-ink leading-[1.85]">（暂无正文内容）</p>
            )}
            {sourceExcerptFallback ? (
              <p className="text-ui-micro text-muted-foreground mt-6">当前展示本章摘要预览。</p>
            ) : null}
          </div>
        </ScrollArea>
      </div>
      <div
        ref={compareScriptRef}
        className="border-border bg-screenplay surface-inset flex min-h-0 flex-col overflow-hidden rounded-xl border"
      >
        <ScrollArea className="min-h-0 flex-1">
          <PaneLabel aside={scriptText ? `${scriptText.length.toLocaleString()} 字` : "—"}>
            标准剧本
          </PaneLabel>
          {scriptText ? (
            <div className="mx-auto w-full max-w-[580px] px-6 py-6">
              <h2 className="border-border mb-5 border-b pb-3 text-ui-heading font-semibold tracking-tight text-foreground">
                {chapter.num === 0
                  ? `序章 · ${chapter.title}`
                  : `第 ${chapter.num} 章${chapter.title ? ` · ${chapter.title}` : ""}`}
              </h2>
              <ScriptReader
                text={scriptText}
                anchorable
                activeSceneNo={mapReady ? trackedSceneNo : null}
                sceneSpans={sceneSpans.size > 0 ? sceneSpans : null}
                onSceneSelect={mapReady ? handleSceneSelect : undefined}
              />
            </div>
          ) : status === "done" ? (
            scriptLoadFailed ? (
              scriptMissingEmpty
            ) : (
              <div className="flex h-full flex-col items-center justify-center gap-3 p-8">
                <Spinner className="text-info size-6" />
                <p className="text-ui-label text-muted-foreground">正在读取剧本正稿…</p>
              </div>
            )
          ) : status === "failed" ? (
            scriptFailedEmpty
          ) : (
            scriptPendingEmpty
          )}
        </ScrollArea>
      </div>
    </div>
  )
}
