import * as React from "react"
import { Film, Play } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { cn } from "@/lib/utils"

export interface BoardSegment {
  segment_id: number
  duration_sec: number
  shot_count?: number
  prompt_state?: "ready" | "modified" | "stale"
  video_url?: string
  summary?: string
  ref_images?: Array<{ slot?: string; name?: string; image_url?: string }>
  shots?: Array<{ local_id?: number; [key: string]: unknown }>
  /** 老数据可能只有段级时长文案 */
  duration_label?: string
}

const FRAME_KEYS = ["frame_url", "frame", "image_url", "thumbnail_url"] as const

function firstFrame(segment: BoardSegment): string | null {
  for (const shot of segment.shots ?? []) {
    for (const key of FRAME_KEYS) {
      const value = shot[key]
      if (typeof value === "string" && value.length > 0) return value
    }
  }
  return null
}

/** 首镜头行「中景｜固定｜3s」→ 景别 / 运镜；头行缺失时退回段级字段，不编造 */
function firstShotBrief(segment: BoardSegment): {
  framing: string
  movement: string
  excerpt: string
} {
  const shot = segment.shots?.[0]
  const header = shot && typeof shot.header === "string" ? shot.header : ""
  const parts = header
    .split(/[｜|·]/)
    .map((part) => part.trim())
    .filter(Boolean)
    .map((part) => part.replace(/\s*\d+(?:\.\d+)?\s*s(?:ec)?\s*$/i, "").trim())
    .filter(Boolean)
  const dialogue = shot && typeof shot.dialogue === "string" ? shot.dialogue : ""
  const description = shot && typeof shot.description === "string" ? shot.description : ""
  return {
    framing: parts[0] ?? "",
    movement: parts[1] ?? "",
    excerpt: dialogue || description || segment.summary || "",
  }
}

/**
 * 无成片时的暗房舞台：不画一块「16:9 帧位」的黑砖头了事，而是在这块帧位里
 * 诚实摆出「本段参考素材是谁」+「首镜怎么拍、第一句说什么」。
 * 参考图贴片明确标注 `参考素材`，绝不冒充成片帧。
 */
function StageFrame({ segment }: { segment: BoardSegment }) {
  const refs = (segment.ref_images ?? []).slice(0, 4)
  const brief = firstShotBrief(segment)
  return (
    <div className="flex size-full flex-col gap-1.5 p-2">
      {refs.length > 0 ? (
        <div className="flex shrink-0 items-center gap-1 overflow-hidden">
          <span className="text-ui-micro shrink-0 rounded-sm bg-stage px-1 py-0.5 font-medium leading-none text-body-ink">
            参考素材
          </span>
          {refs.map((ref, index) => {
            const slot = (ref.slot ?? "").replace(/[^0-9]/g, "") || String(index + 1)
            return (
              <span
                key={`${ref.slot ?? index}-${index}`}
                className="relative h-7 w-11 shrink-0 overflow-hidden rounded-sm border border-stage-border bg-stage"
              >
                {ref.image_url ? (
                  <img
                    src={ref.image_url}
                    alt={`段 ${segment.segment_id} 参考素材 ${slot}`}
                    loading="lazy"
                    className="size-full object-cover"
                  />
                ) : (
                  <span className="text-ui-micro flex size-full items-center justify-center font-mono text-muted-foreground">
                    {slot}
                  </span>
                )}
                <span className="text-ui-micro absolute right-0 bottom-0 rounded-tl-sm bg-stage/85 px-0.5 font-mono leading-none text-body-ink">
                  {slot}
                </span>
              </span>
            )
          })}
        </div>
      ) : null}

      <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-0.5 text-center">
        <span className="text-ui-label font-mono font-semibold leading-none text-stage-foreground">
          {segment.segment_id}
        </span>
        {brief.framing || brief.movement ? (
          <span className="text-ui-micro leading-none text-body-ink">
            {[brief.framing, brief.movement].filter(Boolean).join(" · ")}
          </span>
        ) : null}
        {brief.excerpt ? (
          <p className="text-ui-micro line-clamp-2 max-w-[22rem] leading-snug text-muted-foreground">
            {brief.excerpt}
          </p>
        ) : null}
        <span className="text-ui-micro leading-none text-subtle-foreground">16:9 帧位</span>
      </div>
    </div>
  )
}

/** 已成片：悬停静音预览（进入播放、离开暂停），不自动播、不占带宽 */
function HoverVideo({ src, label }: { src: string; label: string }) {
  const videoRef = React.useRef<HTMLVideoElement | null>(null)
  return (
    <div className="group/video relative size-full">
      <video
        ref={videoRef}
        src={src}
        muted
        playsInline
        preload="metadata"
        aria-label={label}
        className="size-full object-cover"
        onMouseEnter={() => {
          void videoRef.current?.play().catch(() => {})
        }}
        onMouseLeave={() => {
          videoRef.current?.pause()
        }}
      />
      <span
        aria-hidden
        className="pointer-events-none absolute bottom-1.5 left-1.5 flex items-center gap-1 rounded bg-stage/75 px-1 py-0.5 text-ui-micro leading-none text-body-ink transition-opacity group-hover/video:opacity-0"
      >
        <Play className="size-3" />
        悬停预览
      </span>
    </div>
  )
}

/**
 * 分镜封面墙：一段一张 16:9 封面 + 段概要 + 参考图数 + 展开入口，点开即进入单段聚焦。
 *
 * 无视频/无逐镜帧图时不再只画一个写着「16:9 帧位」的空黑框（15 个灰框长得一模一样，
 * 用户扫不出哪段是空场、哪段是对峙）：改在暗房舞台框里摊开参考素材贴片与首镜摘要。
 * 已有 `video_url` 时直接在封面里悬停静音预演。
 */
export function StoryboardBoard({
  segments,
  onOpen,
}: {
  segments: BoardSegment[]
  onOpen: (segmentId: number) => void
}) {
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="text-ui-micro flex shrink-0 items-center gap-2 border-b border-border/60 px-4 py-2 text-muted-foreground">
        <span>封面墙</span>
        <span className="text-subtle-foreground">·</span>
        <span>{`${segments.length} 段 · 点击任意封面进入单段聚焦`}</span>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        <div className="mx-auto grid max-w-[1200px] grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
          {segments.map((segment) => {
            const frame = firstFrame(segment)
            const stale = segment.prompt_state === "stale"
            const done = !stale && Boolean(segment.video_url)
            const refCount = segment.ref_images?.length ?? 0
            const shotCount = segment.shot_count ?? segment.shots?.length ?? 0
            const hasVisual = Boolean(segment.video_url || frame)
            return (
              <button
                key={segment.segment_id}
                type="button"
                onClick={() => onOpen(segment.segment_id)}
                className={cn(
                  "group flex cursor-pointer flex-col overflow-hidden rounded-xl border border-border bg-card text-left transition-colors hover:border-border-strong surface-inset",
                )}
              >
                <div
                  className={cn(
                    "relative aspect-video overflow-hidden",
                    hasVisual ? "bg-stage" : "bg-stage-muted",
                  )}
                >
                  {segment.video_url ? (
                    <HoverVideo src={segment.video_url} label={`段 ${segment.segment_id} 成片预览`} />
                  ) : frame ? (
                    <img
                      src={frame}
                      alt={`段 ${segment.segment_id} 封面`}
                      loading="lazy"
                      className="size-full object-cover"
                    />
                  ) : (
                    <div className="size-full text-stage-foreground">
                      <StageFrame segment={segment} />
                    </div>
                  )}
                  <Badge
                    variant="default"
                    className="bg-primary text-primary-foreground absolute top-1.5 left-1.5 px-1.5 py-0 font-mono text-ui-micro"
                  >
                    {`段 ${segment.segment_id}`}
                  </Badge>
                  <span
                    className="text-ui-micro absolute right-1.5 top-1.5 flex items-center gap-1 rounded bg-background/85 px-1.5 py-0 font-medium text-muted-foreground"
                  >
                    <span
                      aria-hidden
                      className={cn(
                        "size-1.5 rounded-full",
                        stale ? "bg-destructive" : done ? "bg-success" : "bg-muted-foreground/50",
                      )}
                    />
                    {stale ? "待重编" : done ? "已出片" : "待出片"}
                  </span>
                </div>

                <div className="flex flex-1 flex-col gap-1 px-2.5 py-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-ui-label font-semibold text-foreground">{`段 ${segment.segment_id}`}</span>
                    <span className="text-ui-micro tabular-nums text-muted-foreground">
                      {`${segment.duration_label || `${segment.duration_sec}s`} · ${shotCount} 镜`}
                    </span>
                  </div>
                  {segment.summary ? (
                    <p className="text-ui-micro line-clamp-2 leading-relaxed text-muted-foreground">
                      {segment.summary}
                    </p>
                  ) : (
                    <p className="text-ui-micro leading-relaxed text-muted-foreground">暂无段概要</p>
                  )}
                  <div className="mt-auto flex items-center justify-between pt-0.5">
                    <span className="flex items-center gap-1 text-ui-micro text-muted-foreground">
                      <Film className="size-3 shrink-0 opacity-60" aria-hidden />
                      {refCount > 0 ? `参考图 ${refCount}` : "无参考图"}
                    </span>
                    <span className="text-ui-micro font-medium text-primary">展开 →</span>
                  </div>
                </div>
              </button>
            )
          })}
        </div>
      </div>
    </div>
  )
}
