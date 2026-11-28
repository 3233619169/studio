export interface StoryboardShotRowProps {
  /** 镜号（真源 local_id / shot_id，退回数组序号） */
  shotId: number | string
  /** 已出帧的参考图地址；空 = 不画 16:9 黑框，只报镜号与时长 */
  frameUrl: string
  /** 真源 header 归一后的「景别 · 运镜」行 */
  header: string
  /** 真源秒数；undefined = 尚未编译，显示待编译占位 */
  duration?: number
  /** 时长未编译时的悬停说明 */
  pendingDurationTitle: string
  /** 画面动作 */
  text: string
  /** 台词 / 声音 */
  dialogue: string
}

/**
 * 只读的逐镜行（真源分镜卡的一行）。
 *
 * 纯展示：秒数是否可用由编排层判定（`const shotDur = sh.dur_sec` 等口径留在
 * ChapterTablePanel，源码断言与领域规则都只有一个出处），这里只负责排版。
 */
export function StoryboardShotRow({
  shotId,
  frameUrl,
  header,
  duration,
  pendingDurationTitle,
  text,
  dialogue,
}: StoryboardShotRowProps) {
  return (
    <div className="text-ui-label hover:bg-muted/35 flex gap-3 px-3.5 py-2.5 transition-colors">
      {/* 只给真帧留位：无 frameUrl 时不画 16:9 黑框，窄列只报镜号与时长 */}
      {frameUrl ? (
        <div className="border-stage-border bg-stage-muted w-24 shrink-0 self-start overflow-hidden rounded border">
          <div className="relative aspect-video">
            <img
              src={frameUrl}
              alt={`镜头 ${shotId}`}
              loading="lazy"
              className="size-full object-cover"
            />
          </div>
        </div>
      ) : (
        <div className="text-ui-micro flex w-16 shrink-0 flex-col items-start gap-0.5 pt-0.5 font-mono">
          <span className="text-foreground font-semibold">{`镜 ${shotId}`}</span>
          <span className="text-muted-foreground" title={pendingDurationTitle}>
            {duration !== undefined ? `${duration}s` : "待编译"}
          </span>
        </div>
      )}

      <div className="min-w-0 flex-1 space-y-1">
        <div className="text-ui-micro flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
          {frameUrl ? (
            <span className="text-foreground shrink-0 font-mono font-semibold">
              {`镜 ${shotId}`}
            </span>
          ) : null}
          {header ? (
            <span className="text-muted-foreground min-w-0 truncate">{header}</span>
          ) : null}
          {frameUrl && duration !== undefined ? (
            <span className="text-foreground shrink-0 font-mono font-semibold">{`· ${duration}s`}</span>
          ) : null}
        </div>
        {text ? (
          <div className="text-foreground leading-relaxed whitespace-pre-wrap">{text}</div>
        ) : null}
        {dialogue ? (
          <div className="text-ui-label border-primary/60 bg-muted/40 border-l-2 px-2.5 py-1 whitespace-pre-wrap">
            {dialogue}
          </div>
        ) : null}
      </div>
    </div>
  )
}
