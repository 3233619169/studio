import * as React from "react"
import { Film, PlayCircle, SkipForward } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog"
import { cn } from "@/lib/utils"

/**
 * 连片预演（影院模态）：按 `segment_id` 顺序把已出片的分段连起来看一遍。
 *
 * 为什么单独做：分镜段卡是「逐段审」，15 段连着看才能发现节奏问题（前松后紧、
 * 同机位连续、钩子落在段尾）。这里只做「顺序播放」，不做转场/剪辑/导出——
 * 真剪辑仍走剪映草稿；播放器不做假进度条，进度段宽按真实 `duration_sec` 分配。
 *
 * 未出片段不黑屏干等：显示一张 2 秒提示卡后自动跳过，也可手动「跳过本段」。
 */

export interface ReelSegment {
  segment_id: number
  duration_sec: number
  video_url?: string
  summary?: string
  /** 当前段字幕：优先首句台词，没有就用段概要 */
  subtitle?: string
  prompt_state?: "ready" | "modified" | "stale"
}

export interface StoryboardReelDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** 段列表（组件内部仍按 segment_id 排序，不依赖调用方顺序） */
  segments: ReelSegment[]
  chapterLabel?: string
  /** 跳过待出片段后停留毫秒（默认 2000，测试可调小） */
  skipDelayMs?: number
}

const SKIP_NOTICE_MS = 2000

export function StoryboardReelDialog({
  open,
  onOpenChange,
  segments,
  chapterLabel,
  skipDelayMs = SKIP_NOTICE_MS,
}: StoryboardReelDialogProps) {
  const ordered = React.useMemo(
    () => [...segments].sort((a, b) => a.segment_id - b.segment_id),
    [segments],
  )
  const [index, setIndex] = React.useState(0)
  /** index === ordered.length 表示放完；最后一次 onEnded 不循环重播 */
  const finished = index >= ordered.length
  const current = finished ? null : ordered[index]
  const playable = ordered.filter((seg) => Boolean(seg.video_url)).length
  const totalSeconds = ordered.reduce((acc, seg) => acc + (seg.duration_sec || 0), 0)

  // 每次打开都从第 1 段起播：上次看到哪一段是临时状态，不该带到下一次预演
  React.useEffect(() => {
    if (open) setIndex(0)
  }, [open])

  const goNext = React.useCallback(() => {
    setIndex((currentIndex) => Math.min(currentIndex + 1, ordered.length))
  }, [ordered.length])

  // 待出片段：给一张 2 秒提示卡后自动跳过，别让整场预演卡在一段空镜上。
  // 依赖只放原始值（段号），避免父级每轮轮询重建数组时把计时器一直重置。
  const pendingSegmentId = current && !current.video_url ? current.segment_id : null
  React.useEffect(() => {
    if (!open || pendingSegmentId === null) return
    const timer = window.setTimeout(goNext, skipDelayMs)
    return () => window.clearTimeout(timer)
  }, [open, pendingSegmentId, goNext, skipDelayMs])

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-4xl gap-0 border-stage-border bg-stage p-0 text-stage-foreground sm:max-w-4xl">
        <DialogTitle className="sr-only">连片预演</DialogTitle>
        <DialogDescription className="sr-only">
          按段号顺序连播已出片段，遇到待出片段自动跳过
        </DialogDescription>

        <div className="flex items-center justify-between gap-3 border-b border-stage-border px-4 py-2.5">
          <span className="flex min-w-0 items-center gap-2">
            <Film className="size-4 shrink-0 text-body-ink" aria-hidden />
            <span className="text-ui-label font-semibold">连片预演</span>
            {chapterLabel ? (
              <span className="text-ui-micro min-w-0 truncate text-muted-foreground">{chapterLabel}</span>
            ) : null}
          </span>
          <span className="text-ui-micro shrink-0 font-mono text-muted-foreground">
            {finished
              ? `已播完 ${ordered.length} 段`
              : `第 ${index + 1}/${ordered.length} 段 · 段 ${current?.segment_id ?? "—"}`}
            {` · 可播 ${playable}`}
          </span>
        </div>

        <div className="relative flex aspect-video w-full items-center justify-center bg-stage">
          {current?.video_url ? (
            <video
              key={current.segment_id}
              src={current.video_url}
              aria-label={`第 ${current.segment_id} 段成片`}
              className="size-full object-contain"
              controls
              autoPlay
              onEnded={goNext}
            />
          ) : finished ? (
            <div className="flex flex-col items-center gap-2 text-center">
              <PlayCircle className="size-8 text-subtle-foreground" aria-hidden />
              <p className="text-ui-label font-medium">本场预演结束</p>
              <p className="text-ui-micro text-muted-foreground">{`共 ${ordered.length} 段 · 约 ${Math.round(totalSeconds)} 秒`}</p>
              <Button
                size="sm"
                variant="outline"
                onClick={() => setIndex(0)}
                className="mt-1 gap-1.5 border-stage-border bg-transparent text-stage-foreground hover:bg-stage-foreground/10"
              >
                <PlayCircle className="size-3.5" />
                重新播放
              </Button>
            </div>
          ) : (
            <div className="flex flex-col items-center gap-1.5 px-6 text-center">
              <Badge variant="outline" className="gap-1 border-stage-border font-mono text-stage-foreground">
                {`段 ${current?.segment_id ?? "—"}`}
              </Badge>
              <p className="text-ui-label font-medium">
                {current?.prompt_state === "stale" ? "本段提示词待重编，暂无成片" : "本段尚未出片"}
              </p>
              <p className="text-ui-micro text-muted-foreground">
                {`${skipDelayMs / 1000} 秒后自动跳过；也可点下方「跳过本段」继续看后面的成片。`}
              </p>
              <Button
                size="xs"
                variant="outline"
                onClick={goNext}
                className="mt-1 gap-1 border-stage-border bg-transparent text-stage-foreground hover:bg-stage-foreground/10"
              >
                <SkipForward className="size-3" />
                跳过本段
              </Button>
            </div>
          )}
        </div>

        {!finished && current ? (
          <div className="flex items-center justify-between gap-3 px-4 py-1.5">
            <div className="min-w-0 flex-1">
              <p className="text-ui-micro line-clamp-1 leading-relaxed text-body-ink">
                {current.subtitle || current.summary || "本段暂无台词/动作摘要"}
              </p>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              <Button
                size="xs"
                variant="ghost"
                disabled={index === 0}
                onClick={() => setIndex((i) => Math.max(0, i - 1))}
                className="h-6 gap-1 text-body-ink hover:bg-stage-foreground/10 hover:text-stage-foreground"
              >
                上一段
              </Button>
              <Button
                size="xs"
                variant="ghost"
                onClick={goNext}
                className="h-6 gap-1 text-body-ink hover:bg-stage-foreground/10 hover:text-stage-foreground"
              >
                下一段
              </Button>
            </div>
          </div>
        ) : null}

        {/* 进度条 = 段序比例尺：宽度按真实秒数分配，点哪段跳哪段 */}
        <div className="flex gap-0.5 border-t border-stage-border px-4 py-2" role="group" aria-label="连片预演段落进度">
          {ordered.map((seg, segIndex) => {
            const active = !finished && segIndex === index
            const watched = finished || segIndex < index
            return (
              <button
                key={seg.segment_id}
                type="button"
                aria-label={`跳到第 ${seg.segment_id} 段`}
                aria-current={active ? "true" : undefined}
                onClick={() => setIndex(segIndex)}
                style={{ flexGrow: Math.max(seg.duration_sec || 1, 1) }}
                className={cn(
                  "group min-w-0 cursor-pointer rounded-sm px-1 py-1 text-left transition-colors",
                  active
                    ? "bg-stage-foreground text-stage"
                    : watched
                      ? "bg-stage-foreground/20 text-body-ink hover:bg-stage-foreground/30"
                      : "bg-stage-muted text-muted-foreground hover:bg-stage-foreground/15",
                )}
                title={`段 ${seg.segment_id} · ${seg.video_url ? "已出片" : "待出片"}`}
              >
                <span className="text-ui-micro block truncate font-mono leading-none">{`段 ${seg.segment_id}`}</span>
              </button>
            )
          })}
        </div>
      </DialogContent>
    </Dialog>
  )
}
