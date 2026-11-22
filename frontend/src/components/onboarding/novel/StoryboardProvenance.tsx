import * as React from "react"

import { Badge } from "@/components/ui/badge"
import { absoluteTimeLabel, relativeTimeLabel } from "@/lib/relativeTime"

/**
 * 分镜产物溯源 meta 行：相对时间 + 生成模型，tooltip 给绝对时间；
 * 剧本比分镜新时补一枚漂移徽章（GitHub "branch is out-of-date" 口径）。
 * 每 30s 自刷新相对时间，不依赖父级重渲染节奏。生成中不显示（正在被覆盖）。
 */
export const StoryboardProvenance: React.FC<{
  generatedAt?: string
  model?: string
  stale?: boolean
  running?: boolean
}> = ({ generatedAt, model, stale, running }) => {
  const [, setTick] = React.useState(0)
  React.useEffect(() => {
    if (!generatedAt) return
    const timer = window.setInterval(() => setTick((t) => t + 1), 30_000)
    return () => window.clearInterval(timer)
  }, [generatedAt])

  if (!generatedAt || running) return null
  const relative = relativeTimeLabel(generatedAt)
  if (!relative) return null
  const tooltip = model
    ? `${absoluteTimeLabel(generatedAt)} 生成 · 模型 ${model}`
    : `${absoluteTimeLabel(generatedAt)} 生成`
  return (
    <>
      <span
        className="text-ui-label text-muted-foreground whitespace-nowrap cursor-default"
        title={tooltip}
      >
        {model ? `${relative}生成 · ${model}` : `${relative}生成`}
      </span>
      {stale ? (
        <Badge
          variant="outline"
          size="sm"
          className="border-warning/30 bg-warning/10 text-warning-strong shrink-0"
        >
          剧本已更新 · 分镜基于旧稿
        </Badge>
      ) : null}
    </>
  )
}
