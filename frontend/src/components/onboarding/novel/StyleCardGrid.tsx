import * as React from "react"
import { Check } from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import type { StyleCard } from "@/types"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { cn } from "@/lib/utils"

/** 描述文本里的十六进制色值 */
const HEX_COLOR = /#[0-9a-fA-F]{6}\b/g

/**
 * 近白（#FFFFFF / #FEFEFE / #FAFAFA 之类）是素材背景色，不是画风主色，必须剔除。
 * 但纯黑不能一刀切：K01 的墨黑本来就是主色之一。
 */
function isNearWhite(hex: string): boolean {
  const r = parseInt(hex.slice(1, 3), 16)
  const g = parseInt(hex.slice(3, 5), 16)
  const b = parseInt(hex.slice(5, 7), 16)
  if ([r, g, b].some((value) => Number.isNaN(value))) return false
  return Math.min(r, g, b) >= 245
}

/** 兜底色：中性灰蓝、彼此有区分度，按卡片顺序错开，绝不出现纯白 */
const FALLBACK_PALETTES: readonly (readonly string[])[] = [
  ["#4f6d8f", "#7f9cba", "#c3d2e2"],
  ["#5d7d80", "#8fadaf", "#c8d9d8"],
  ["#6b7b8f", "#98a6b8", "#d0d9e3"],
  ["#566273", "#8b95a4", "#c4cad3"],
  ["#6f6f85", "#9d9db0", "#cfcfdc"],
]

/**
 * 取色顺序：先只看「色彩：…；」这一段——描述里素材背景段会写纯白 #FFFFFF，
 * 高光段也会混入别的颜色，直接全局提取会把背景色当画风主色。
 * 剔掉近白后不足 3 个就用兜底色补齐，一个都没有则整组用兜底；色带与色点共用这一组。
 */
function paletteOf(card: StyleCard, index: number): string[] {
  const text = `${card.asset_sentence} ${card.asset_core_zh}`
  const colorSegment = /色彩[:：]([^；。]+)/.exec(text)?.[1] ?? ""
  const seen = new Set<string>()
  const colors: string[] = []
  for (const match of colorSegment.match(HEX_COLOR) ?? []) {
    const key = match.toLowerCase()
    if (seen.has(key) || isNearWhite(match)) continue
    seen.add(key)
    colors.push(match)
    if (colors.length === 5) break
  }

  const fallback = FALLBACK_PALETTES[index % FALLBACK_PALETTES.length] ?? FALLBACK_PALETTES[0]
  if (colors.length < 3) {
    for (const color of fallback) {
      const key = color.toLowerCase()
      if (seen.has(key)) continue
      seen.add(key)
      colors.push(color)
      if (colors.length === 3) break
    }
  }

  return colors.slice(0, 5)
}

function gradientOf(colors: readonly string[]): string {
  if (colors.length <= 1) {
    const only = colors[0] ?? "#7f9cba"
    return `linear-gradient(90deg, ${only} 0%, ${only} 100%)`
  }
  const step = 100 / (colors.length - 1)
  const stops = colors.map((color, index) => `${color} ${Math.round(index * step)}%`).join(", ")
  return `linear-gradient(90deg, ${stops})`
}

/** 完整描述：核心描述优先，摘要与它重复时不再重复一遍 */
function fullDescriptionOf(card: StyleCard): string {
  const core = card.asset_core_zh.trim()
  const sentence = card.asset_sentence.trim()
  if (!core) return sentence
  if (!sentence || core.includes(sentence)) return core
  return `${core}\n\n${sentence}`
}

export interface StyleCardGridProps {
  cards: readonly StyleCard[]
  /** 当前选中的卡片编号；空串表示还没选 */
  activeCode: string
  onSelect: (code: string) => void
  /** 运行中禁止改选 */
  disabled?: boolean
  /** 已锁定的画风卡编号（03-画风锁.md 的卡号）；空串表示还没有锁定的画风 */
  lockedCode?: string
  /**
   * 展示形态：
   * - "grid"（默认）三列大卡，色带在上；
   * - "list" 一行一张的紧凑列表（右栏 360px 宽时用），色点、名称、编号、选中勾在行内。
   */
  variant?: "grid" | "list"
  className?: string
}

/** 锁定徽标：字号与颜色令牌分属 tailwind-merge 不同分组，可直接共存 */
function LockedBadge() {
  return (
    <span className="text-2xs border-border/70 shrink-0 rounded-full border px-1.5 py-px leading-none text-muted-foreground">
      已锁定
    </span>
  )
}

/**
 * 画风卡：色带/色点由描述里的色值生成，完整描述收进「看细节」弹窗，
 * 卡面只留名称、编号、色点，避免被截断成省略号。
 * 已锁定的卡带「已锁定」徽标：之后每一章都按它生成，换卡要走确认。
 */
export function StyleCardGrid({
  cards,
  activeCode,
  onSelect,
  disabled = false,
  lockedCode = "",
  variant = "grid",
  className,
}: StyleCardGridProps) {
  const [detailCode, setDetailCode] = React.useState("")
  const detailCard = cards.find((card) => card.code === detailCode) ?? null
  const isList = variant === "list"

  return (
    <>
      <ToggleGroup
        type="single"
        value={activeCode}
        onValueChange={(value) => {
          if (value) onSelect(value)
        }}
        disabled={disabled}
        aria-label="画风卡"
        spacing={2}
        className={cn(
          "w-full items-stretch",
          isList ? "flex min-w-0 flex-col gap-2" : "grid min-w-0 grid-cols-[repeat(auto-fill,minmax(260px,380px))] justify-center gap-3",
          className,
        )}
      >
        {cards.map((card, index) => {
          const selected = card.code === activeCode
          const locked = card.code === lockedCode
          const colors = paletteOf(card, index)

          if (isList) {
            return (
              <div key={card.code} className="relative min-w-0">
                <ToggleGroupItem
                  value={card.code}
                  className={cn(
                    "relative flex h-auto w-full min-w-0 items-center justify-start gap-2 overflow-hidden whitespace-normal rounded-lg border p-3 pr-16 text-left transition duration-150",
                    "hover:bg-transparent hover:text-foreground",
                    selected
                      ? "border-primary bg-primary/5"
                      : "border-border bg-card hover:border-primary/40",
                    "data-[state=on]:border-primary data-[state=on]:bg-primary/5 data-[state=on]:text-foreground",
                  )}
                >
                  <span className="flex shrink-0 items-center gap-1" aria-hidden>
                    {colors.map((color) => (
                      <span
                        key={color}
                        className="border-border/60 size-2.5 shrink-0 rounded-full border"
                        style={{ backgroundColor: color }}
                      />
                    ))}
                  </span>
                  <span className="text-ui-label min-w-0 flex-1 truncate font-medium">
                    {card.name}
                  </span>
                  {locked ? <LockedBadge /> : null}
                  <span className="text-2xs shrink-0 font-mono text-muted-foreground">
                    {card.code}
                  </span>
                  {selected ? (
                    <Check className="size-4 shrink-0 text-primary" strokeWidth={3} />
                  ) : null}
                  {selected ? (
                    <span aria-hidden className="bg-primary absolute inset-y-0 left-0 w-[3px]" />
                  ) : null}
                </ToggleGroupItem>

                {/* 独立于整行按钮，避免按钮嵌套；点它不会改变选中 */}
                <Button
                  type="button"
                  variant="ghost"
                  size="xs"
                  className="absolute right-1 top-1/2 z-10 -translate-y-1/2 text-muted-foreground"
                  aria-label={`看 ${card.name || card.code} 的细节`}
                  onClick={() => setDetailCode(card.code)}
                >
                  看细节
                </Button>
              </div>
            )
          }

          return (
            <div
              key={card.code}
              className="relative w-full min-w-0"
            >
              <ToggleGroupItem
                value={card.code}
                className={cn(
                  "relative flex h-full w-full min-w-0 flex-col items-stretch justify-start gap-0 overflow-hidden whitespace-normal rounded-xl border p-0 text-left transition duration-150",
                  "hover:bg-transparent hover:text-foreground hover:translate-y-0",
                  selected
                    ? "border-primary bg-primary/5"
                    : "border-border bg-card hover:-translate-y-px hover:border-primary/40 hover:shadow-sm",
                  "data-[state=on]:border-primary data-[state=on]:bg-primary/5 data-[state=on]:text-foreground",
                )}
              >
                <span
                  aria-hidden
                  className="block h-16 w-full shrink-0"
                  style={{ backgroundImage: gradientOf(colors) }}
                />

                <span className="flex min-w-0 flex-col gap-2 p-4 pb-12">
                  <span className="flex min-w-0 items-baseline justify-between gap-1.5">
                    <span className="text-ui-body min-w-0 flex-1 font-semibold break-words">
                      {card.name}
                    </span>
                    {locked ? <LockedBadge /> : null}
                    <span className="text-ui-label text-muted-foreground shrink-0 font-mono">
                      {card.code}
                    </span>
                  </span>
                  <span className="flex items-center gap-1.5">
                    {colors.map((color) => (
                      <span
                        key={color}
                        aria-hidden
                        className="border-border/60 size-4 shrink-0 rounded-full border"
                        style={{ backgroundColor: color }}
                      />
                    ))}
                  </span>
                </span>

                {selected ? (
                  <>
                    <span aria-hidden className="bg-primary absolute inset-y-0 left-0 w-[3px]" />
                    <span
                      aria-hidden
                      className="bg-primary text-primary-foreground absolute top-2 right-2 flex size-5 items-center justify-center rounded-full shadow-sm"
                    >
                      <Check className="size-3" strokeWidth={3} />
                    </span>
                  </>
                ) : null}
              </ToggleGroupItem>

              {/* 独立于整卡按钮，避免按钮嵌套；点它不会改变选中 */}
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="text-muted-foreground absolute right-2 bottom-2 z-10"
                aria-label={`看 ${card.name || card.code} 的细节`}
                onClick={() => setDetailCode(card.code)}
              >
                看细节
              </Button>
            </div>
          )
        })}
      </ToggleGroup>

      <Dialog
        open={detailCard !== null}
        onOpenChange={(open) => {
          if (!open) setDetailCode("")
        }}
      >
        <DialogContent className="max-h-[85vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>
              <span className="text-ui-title">
                {detailCard?.name || detailCard?.code || "画风细节"}
              </span>
            </DialogTitle>
            <DialogDescription>
              <span className="text-ui-label font-mono">{detailCard?.code ?? ""}</span>
            </DialogDescription>
          </DialogHeader>
          <p className="text-ui-body min-w-0 leading-relaxed break-words whitespace-pre-line">
            {detailCard
              ? fullDescriptionOf(detailCard) || "这张画风卡还没有更详细的说明。"
              : ""}
          </p>
        </DialogContent>
      </Dialog>
    </>
  )
}