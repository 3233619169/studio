import { cn } from "@/lib/utils"

export type DetailTabKey = "script" | "assets" | "storyboard"

export interface DetailStageMeta {
  chapter: number
  title?: string
  total?: number
  index?: number
  deliveryCount?: number
  script: { done: boolean; chars: number }
  assets: { count: number; ready: number }
  storyboard: { segments: number; stale: number }
}

export interface DetailStageStepperProps {
  meta: DetailStageMeta | null
  activeTab: DetailTabKey
  onChange: (tab: DetailTabKey) => void
  className?: string
}

const STAGES: Array<{ key: DetailTabKey; index: string; label: string }> = [
  { key: "script", index: "1", label: "剧本" },
  { key: "assets", index: "2", label: "资产" },
  { key: "storyboard", index: "3", label: "分镜" },
]

function countOf(key: DetailTabKey, meta: DetailStageMeta | null): number | null {
  if (!meta) return null
  if (key === "assets") return meta.assets.count
  if (key === "storyboard") return meta.storyboard.segments
  return null
}

export function DetailStageStepper({ meta, activeTab, onChange, className }: DetailStageStepperProps) {
  return (
    <nav
      aria-label="阶段步进器"
      className={cn(
        "flex h-11 items-center gap-1 rounded-xl border border-border-strong bg-stage-muted p-1",
        className,
      )}
    >
      {STAGES.map((stage) => {
        const active = stage.key === activeTab
        const count = countOf(stage.key, meta)
        return (
          <button
            key={stage.key}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(stage.key)}
            className={cn(
              "flex h-9 min-w-[116px] cursor-pointer items-center justify-center gap-2 rounded-lg px-4 text-ui-body font-semibold transition-all",
              active
                ? "bg-primary text-primary-foreground shadow-sm"
                : "text-muted-foreground hover:bg-accent hover:text-foreground",
            )}
          >
            <span
              className={cn(
                "flex size-5 items-center justify-center rounded-md font-mono text-ui-micro font-semibold",
                active ? "bg-primary-foreground/12" : "bg-card-elevated text-muted-foreground",
              )}
            >
              {stage.index}
            </span>
            <span>{stage.label}</span>
            {count !== null ? (
              <span
                className={cn(
                  "rounded-md px-1.5 py-0.5 font-mono text-ui-micro tabular-nums",
                  active
                    ? "bg-primary-foreground/12 text-primary-foreground"
                    : "bg-card-elevated text-body-ink",
                )}
              >
                {count}
              </span>
            ) : null}
          </button>
        )
      })}
    </nav>
  )
}
