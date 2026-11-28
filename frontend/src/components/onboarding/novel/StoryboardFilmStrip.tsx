import * as React from "react"
import { Clapperboard, PlayCircle } from "lucide-react"

import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

export type FilmStripSegmentState = "done" | "ready" | "stale" | "pending"

export interface FilmStripSegment {
  segment_id: number
  duration_sec: number
  shot_count?: number
  prompt_state?: "ready" | "modified" | "stale"
  video_url?: string
  frame_url?: string
  summary?: string
}

export interface StoryboardFilmStripProps {
  segments: FilmStripSegment[]
  onJump: (segmentId: number) => void
  mode?: "all" | "focus"
  onModeChange?: (mode: "all" | "focus") => void
  activeId?: number | null
  dock?: boolean
  onOpenReel?: () => void
}

const STATE_DOT: Record<FilmStripSegmentState, string> = {
  done: "bg-success",
  ready: "bg-warning",
  stale: "bg-destructive",
  pending: "bg-muted-foreground/50",
}

const STATE_LABEL: Record<FilmStripSegmentState, string> = {
  done: "已成片",
  ready: "提示词就绪",
  stale: "待重编",
  pending: "待生成",
}

function segmentState(segment: FilmStripSegment): FilmStripSegmentState {
  if (segment.prompt_state === "stale") return "stale"
  if (segment.video_url) return "done"
  if (segment.prompt_state === "ready" || segment.prompt_state === "modified") return "ready"
  return "pending"
}

export function StoryboardFilmStrip({
  segments,
  onJump,
  activeId = null,
  dock = false,
  onOpenReel,
}: StoryboardFilmStripProps) {
  if (segments.length === 0) return null

  const doneCount = segments.filter((segment) => segmentState(segment) === "done").length
  const hasVideo = segments.some((segment) => Boolean(segment.video_url))

  return (
    <div
      className={cn(
        "flex shrink-0 flex-col overflow-hidden rounded-2xl bg-background surface-island",
        dock ? "h-[156px]" : "border-b",
      )}
    >
      <div className="flex h-9 shrink-0 items-center justify-between border-b border-border px-4">
        <div className="flex items-center gap-3">
          <span className="text-ui-label font-semibold text-foreground">时间线</span>
          <span className="font-mono text-ui-micro text-muted-foreground tabular-nums">已成片 {doneCount}/{segments.length}</span>
        </div>
        {onOpenReel ? (
          <Button size="xs" variant="ghost" disabled={!hasVideo} onClick={onOpenReel} className="h-6 gap-1 px-1.5 text-ui-micro">
            <PlayCircle className="size-3" />连片预演
          </Button>
        ) : null}
      </div>
      <div className="flex min-h-0 flex-1 items-center gap-2.5 overflow-x-auto px-4 py-1" role="list" aria-label="分镜时间线">
        {segments.map((segment) => {
          const state = segmentState(segment)
          const seconds = Math.max(0, segment.duration_sec || 0)
          const active = activeId === segment.segment_id
          return (
            <button
              key={segment.segment_id}
              type="button"
              role="listitem"
              onClick={() => onJump(segment.segment_id)}
              title={`第 ${segment.segment_id} 段 · ${seconds}s · ${STATE_LABEL[state]}`}
              aria-label={`第 ${segment.segment_id} 段，${seconds} 秒，${STATE_LABEL[state]}`}
              className={cn(
                "group w-[164px] shrink-0 cursor-pointer overflow-hidden rounded-xl border border-border bg-card text-left transition-colors",
                active ? "border-transparent bg-card-elevated ring-2 ring-primary" : "hover:border-border-strong",
              )}
            >
              <div className="relative aspect-video overflow-hidden bg-stage">
                {segment.video_url ? (
                  <video src={segment.video_url} muted preload="metadata" className="size-full object-cover" aria-hidden />
                ) : segment.frame_url ? (
                  <img src={segment.frame_url} alt={`第 ${segment.segment_id} 段画面`} loading="lazy" className="size-full object-cover" />
                ) : (
                  <span className="flex size-full items-center justify-center"><Clapperboard className="size-4 text-subtle-foreground" strokeWidth={1.25} /></span>
                )}
                <span className="absolute top-1 left-1 rounded bg-stage/80 px-1.5 font-mono text-ui-micro leading-tight text-stage-foreground">{String(segment.segment_id).padStart(2, "0")}</span>
                <span className="absolute top-1 right-1 font-mono text-ui-micro text-stage-foreground">{seconds}s</span>
                <span aria-hidden className={cn("absolute right-1 bottom-1 size-1.5 rounded-full", STATE_DOT[state])} />
              </div>
              <div className="flex h-5 items-center px-2">
                <span className="text-ui-micro w-full truncate text-body-ink">{segment.summary || `段 ${segment.segment_id}`}</span>
              </div>
            </button>
          )
        })}
      </div>
    </div>
  )
}
