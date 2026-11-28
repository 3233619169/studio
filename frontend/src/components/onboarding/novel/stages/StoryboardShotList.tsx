import { Clapperboard, Clock, MapPin, Sparkles } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { ScrollArea } from "@/components/ui/scroll-area"
import { cn } from "@/lib/utils"
import {
  SegmentNoticeBlock,
  SystemNoticeList,
} from "@/components/onboarding/novel/stages/StoryboardNotices"
import type { StoryboardShotItem } from "@/components/onboarding/novel/stages/storyboardWorkbenchTypes"

export interface StoryboardShotListProps {
  currentEp: number
  shots: StoryboardShotItem[]
  hasSegments: boolean
  promptNotices?: readonly string[]
  segmentNotices?: { readonly warnings: readonly string[]; readonly errors: readonly string[] }
  onGeneratePrompts: () => void
}

/** 传统逐镜成稿视图；只展示已有镜头与提醒，不另行推导业务数据。 */
export function StoryboardShotList({
  currentEp,
  shots,
  hasSegments,
  promptNotices,
  segmentNotices,
  onGeneratePrompts,
}: StoryboardShotListProps) {
  return (
    <ScrollArea className="min-h-0 flex-1">
      <div className="w-full max-w-[1400px] mx-auto p-4 sm:p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-primary/5 p-4">
          <div>
            <h3 className="text-ui-body font-bold text-foreground flex items-center gap-2">
              <Clapperboard className="size-4 text-primary" />
              {`第 ${currentEp} 章 · 导演视听分镜表 · 共 ${shots.length} 镜`}
            </h3>
            <p className="text-ui-label text-muted-foreground mt-0.5">
              严格按照短剧 90 秒黄金卡点规划，包含镜头景别、机位运镜、画面调度与台词声效。
            </p>
          </div>
          {!hasSegments ? (
            <Button size="sm" variant="default" onClick={onGeneratePrompts} className="gap-1.5">
              <Sparkles className="size-3.5" />
              生成分段出片提示词
            </Button>
          ) : null}
        </div>

        {promptNotices?.length ? <SystemNoticeList warnings={promptNotices} /> : null}
        {segmentNotices ? <SegmentNoticeBlock notices={segmentNotices} /> : null}

        <div className="space-y-3">
          {shots.map((shot) => (
            <div
              key={shot.index}
              className="rounded-lg border bg-card surface-inset p-4 space-y-2.5 transition-all hover:border-primary/30"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/50 pb-2">
                <div className="flex items-center gap-1.5 flex-wrap">
                  <Badge variant="default" className="font-mono text-ui-label px-2 py-0.5 bg-primary">
                    {`镜 ${shot.index}`}
                  </Badge>
                  <Badge variant="secondary" className="font-mono text-ui-label">
                    {shot.size}
                  </Badge>
                  <Badge variant="outline" className="font-mono text-ui-label">
                    {shot.movement}
                  </Badge>
                  <Badge
                    variant="outline"
                    className="font-mono text-ui-label text-muted-foreground flex items-center gap-1"
                  >
                    <Clock className="size-2.5" />
                    {shot.duration}
                  </Badge>
                </div>
                {shot.scene ? (
                  <span className="text-ui-label text-muted-foreground flex items-center gap-1 truncate max-w-[280px]">
                    <MapPin className="size-3 text-muted-foreground shrink-0" />
                    {shot.scene}
                  </span>
                ) : null}
              </div>

              {shot.action ? (
                <div className="text-ui-body text-foreground leading-relaxed">
                  <span className="text-muted-foreground font-medium mr-1.5">【画面】</span>
                  {shot.action}
                </div>
              ) : null}

              {shot.lines && shot.lines.length > 0 ? (
                <div className="space-y-1 pt-1">
                  {shot.lines.map((ln, lIdx) => (
                    <div
                      key={lIdx}
                      className={cn(
                        "rounded-md px-3 py-1.5 text-ui-body leading-relaxed",
                        ln.role === "章末钩子" || ln.role === "集末钩子" || ln.role === "钩子"
                          ? "bg-primary/10 border border-primary/30 text-primary font-medium"
                          : ln.isThought
                            ? "bg-muted/40 text-muted-foreground italic"
                            : "bg-primary/5 text-foreground",
                      )}
                    >
                      <span className="font-semibold text-primary mr-1.5">
                        {ln.isThought
                          ? `（心声）${ln.role}：`
                          : ln.isVoiceover
                            ? `（画外音）${ln.role}：`
                            : `${ln.role}：`}
                      </span>
                      <span>{ln.text}</span>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          ))}
        </div>
      </div>
    </ScrollArea>
  )
}
