import * as React from "react"
import { Box, Mountain, UserRound } from "lucide-react"

import { cn } from "@/lib/utils"
import { absoluteTimeLabel, relativeTimeLabel } from "@/lib/relativeTime"
import type { AssetListItem, RegistryIdentity } from "@/types"

const KIND_META = {
  character: { label: "角色", Icon: UserRound },
  group: { label: "群像", Icon: UserRound },
  scene: { label: "场景", Icon: Mountain },
  prop: { label: "道具", Icon: Box },
} as const

export interface AssetShowcaseCardProps {
  item: AssetListItem
  identity?: RegistryIdentity
  selected: boolean
  isGenerating: boolean
  lookCount?: number
  referenceCount?: number
  onSelect?: (item: AssetListItem) => void
}

export function AssetShowcaseCard({
  item,
  identity,
  selected,
  isGenerating,
  lookCount = 0,
  referenceCount = 0,
  onSelect,
}: AssetShowcaseCardProps) {
  const imageSrc = item.image_url?.trim() || ""
  const meta = KIND_META[item.kind] ?? KIND_META.prop
  const Icon = meta.Icon
  const traits = item.traits ?? identity?.traits ?? []
  const updated = item.updated_at || item.prompt_updated_at || item.media_updated_at || ""
  const updatedLabel = relativeTimeLabel(updated)

  return (
    <button
      type="button"
      aria-label={`查看资产 ${item.name}`}
      data-asset-code={item.code || undefined}
      onClick={() => onSelect?.(item)}
      className={cn(
        "group block w-full cursor-pointer overflow-hidden rounded-xl border border-border bg-card surface-inset text-left transition-all",
        selected
          ? "border-transparent bg-card-elevated ring-2 ring-primary"
          : "hover:border-border-strong hover:bg-card-elevated",
      )}
    >
      <div className="relative flex aspect-[4/3] w-full items-center justify-center overflow-hidden bg-stage-muted">
        {imageSrc ? (
          <img
            src={imageSrc}
            alt={item.name}
            loading="lazy"
            className={cn("size-full", item.kind === "character" ? "object-top object-cover" : "object-cover")}
          />
        ) : (
          <div className="flex flex-col items-center gap-2 text-ui-label text-muted-foreground">
            <Icon className="size-5" strokeWidth={1.5} />
            <span className="text-ui-micro">待生成</span>
          </div>
        )}

        <span className="absolute top-2 left-2 rounded bg-stage/80 px-1.5 py-0.5 font-mono text-ui-micro text-body-ink backdrop-blur-sm">
          {item.code}
        </span>
        {imageSrc || isGenerating ? (
          <span
            aria-hidden
            className={cn(
              "absolute top-2 right-2 size-1.5 rounded-full",
              isGenerating ? "animate-pulse bg-info" : "bg-success",
            )}
          />
        ) : null}
      </div>

      <div className="flex flex-col gap-1 px-3.5 py-3">
        <div className="flex items-center justify-between gap-2">
          <span className="text-ui-title min-w-0 truncate font-semibold text-foreground">{item.name}</span>
          <span className="text-ui-micro text-muted-foreground">{meta.label}</span>
        </div>
        <span className="text-ui-micro font-mono text-muted-foreground">
          引用 {referenceCount} 处{lookCount > 0 ? ` · ${lookCount} 造型` : ""}
        </span>
        <span className="flex flex-wrap items-center gap-1 text-ui-micro">
          <span className={item.has_prompt ? "text-success-strong" : "text-muted-foreground"}>
            {item.has_prompt ? "提示词就绪" : "待填提示词"}
          </span>
          {traits.slice(0, 2).map((trait, index) => (
            <span key={`${trait.trait_id}-${index}`} className="rounded bg-info/10 px-1.5 py-0.5 text-info-strong">
              {trait.label_cn}
            </span>
          ))}
          {traits.length > 2 ? <span className="text-muted-foreground">+{traits.length - 2}</span> : null}
          {traits.some((trait) => trait.requires_full_body) ? (
            <span className="rounded bg-primary/10 px-1.5 py-0.5 text-primary">R2全身</span>
          ) : null}
        </span>
        {updated && updatedLabel ? (
          <span title={absoluteTimeLabel(updated)} className="text-ui-micro text-muted-foreground">
            {`上次更新：${updatedLabel}`}
          </span>
        ) : null}
      </div>
    </button>
  )
}
