import * as React from "react"
import { Search, X } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { useVirtualizer } from "@tanstack/react-virtual"

import { cn } from "@/lib/utils"
import type { ChapterItem } from "@/types"

export type OutlineStatus = "pending" | "running" | "done" | "failed"

export interface ChapterMiniOutlineProps {
  chapters: ChapterItem[]
  currentNum: number
  statusOf: (chapter: ChapterItem) => OutlineStatus
  staleShots?: Record<number, number>
  onJump: (chapter: ChapterItem) => void
  open?: boolean
  onClose?: () => void
  outlineActions?: React.ReactNode
  /** 资产 / 分镜阶段以覆盖层抽屉出现，不挤占主工作区 */
  overlay?: boolean
}

const DOT_CLASS: Record<OutlineStatus, string> = {
  done: "bg-success",
  running: "bg-info animate-pulse",
  failed: "bg-destructive",
  pending: "bg-border",
}

type OutlineFilter = "all" | "done" | "pending" | "stale"

const FILTER_LABEL: Record<OutlineFilter, string> = {
  all: "全部",
  done: "已生成",
  pending: "待开场",
  stale: "有失活",
}

export function ChapterMiniOutline({
  chapters,
  currentNum,
  statusOf,
  staleShots = {},
  onJump,
  open = true,
  onClose,
  outlineActions,
  overlay = false,
}: ChapterMiniOutlineProps) {
  const scrollRef = React.useRef<HTMLDivElement>(null)
  const searchRef = React.useRef<HTMLInputElement>(null)
  const [query, setQuery] = React.useState("")
  const [filter, setFilter] = React.useState<OutlineFilter>("all")

  const searching = query.trim().length > 0 || filter !== "all"
  const visibleRows = React.useMemo(() => {
    if (!searching) return chapters
    const keyword = query.trim().toLowerCase()
    return chapters.filter((chapter) => {
      if (filter === "done" && statusOf(chapter) !== "done") return false
      if (filter === "pending" && statusOf(chapter) !== "pending") return false
      if (filter === "stale" && (staleShots[chapter.num] ?? 0) === 0) return false
      if (!keyword) return true
      return (
        chapter.title.toLowerCase().includes(keyword) ||
        String(chapter.num) === keyword ||
        String(chapter.num).padStart(3, "0").includes(keyword)
      )
    })
  }, [chapters, filter, query, searching, staleShots, statusOf])

  const scriptDoneCount = React.useMemo(
    () => chapters.filter((chapter) => statusOf(chapter) === "done").length,
    [chapters, statusOf],
  )
  const activeIndex = visibleRows.findIndex((chapter) => chapter.num === currentNum)
  const virtualizer = useVirtualizer({
    count: visibleRows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 36,
    overscan: 6,
    initialRect: { width: 244, height: 600 },
    getItemKey: (index) => visibleRows[index].num,
  })

  React.useEffect(() => {
    if (activeIndex >= 0) virtualizer.scrollToIndex(activeIndex, { align: "auto" })
  }, [activeIndex, virtualizer])

  React.useEffect(() => {
    virtualizer.measure()
  }, [query, filter, open, virtualizer])

  React.useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) return
      const target = event.target as HTMLElement | null
      if (target?.closest("input, textarea, [contenteditable='true']")) return
      event.preventDefault()
      searchRef.current?.focus()
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [])

  if (!open || (chapters.length === 0 && !outlineActions)) return null

  const scriptPct = chapters.length > 0 ? Math.round((scriptDoneCount / chapters.length) * 100) : 0
  const scriptPctLabel = scriptDoneCount > 0 && scriptPct === 0 ? "<1%" : `${scriptPct}%`

  return (
    <aside
      aria-label="章节列表"
      className={cn(
        "bg-background z-30 flex shrink-0 flex-col overflow-hidden",
        overlay
          ? "absolute inset-y-2 left-2 w-[264px] rounded-2xl surface-island shadow-2xl"
          : "w-[252px] rounded-2xl surface-island",
      )}
    >
      <div className="border-border flex shrink-0 flex-col gap-1.5 border-b px-3 py-2.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-ui-title font-semibold text-foreground">章节列表</span>
          <span className="flex items-center gap-1.5">
            <span className="text-ui-micro text-muted-foreground font-mono tabular-nums">
              {`共 ${chapters.length} 章`}
            </span>
            {onClose ? (
              <button
                type="button"
                aria-label="收起章节目录"
                title="收起目录释放画布 ( [ )"
                onClick={onClose}
                className="text-muted-foreground hover:bg-accent hover:text-foreground flex size-5 cursor-pointer items-center justify-center rounded"
              >
                <X className="size-3" />
              </button>
            ) : null}
          </span>
        </div>

        {outlineActions ? <div className="px-0.5">{outlineActions}</div> : null}

        <div className="relative">
          <Search aria-hidden className="text-muted-foreground pointer-events-none absolute top-1/2 left-2 size-3 -translate-y-1/2" />
          <input
            ref={searchRef}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                setQuery("")
                event.currentTarget.blur()
              }
            }}
            placeholder="搜索章节…"
            className="text-ui-label h-8 w-full rounded-lg border border-border-strong bg-secondary pr-7 pl-7 text-foreground outline-none placeholder:text-subtle-foreground focus-visible:border-primary"
          />
          {query ? (
            <button
              type="button"
              aria-label="清空搜索"
              onClick={() => {
                setQuery("")
                searchRef.current?.focus()
              }}
              className="text-muted-foreground hover:text-foreground absolute top-1/2 right-1.5 flex size-4 -translate-y-1/2 cursor-pointer items-center justify-center"
            >
              <X className="size-3" />
            </button>
          ) : (
            <span className="text-ui-micro border-border/70 text-muted-foreground pointer-events-none absolute top-1/2 right-1.5 -translate-y-1/2 rounded border px-1 font-mono">
              /
            </span>
          )}
        </div>

        <div className="flex rounded-md border border-border bg-background/60 p-0.5" role="group" aria-label="章节筛选">
          {(Object.keys(FILTER_LABEL) as OutlineFilter[]).map((key) => (
            <button
              key={key}
              type="button"
              aria-pressed={filter === key}
              onClick={() => setFilter(key)}
              className={cn(
                "text-ui-micro flex h-7 flex-1 cursor-pointer items-center justify-center rounded px-1 text-center whitespace-nowrap transition-colors",
                filter === key
                  ? "bg-primary font-semibold text-primary-foreground"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {FILTER_LABEL[key]}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-2 pt-0.5">
          <div className="bg-muted h-1 min-w-0 flex-1 overflow-hidden rounded-full">
            <div
              className="bg-primary h-full rounded-full"
              style={{ width: `${scriptPct}%`, minWidth: scriptDoneCount > 0 ? 3 : undefined }}
            />
          </div>
          <span className="text-ui-micro text-muted-foreground shrink-0 font-mono tabular-nums">
            {scriptPctLabel}
          </span>
        </div>
      </div>

      <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto" data-testid="chapter-outline-scroll">
        {visibleRows.length === 0 ? (
          <div className="text-ui-micro px-2 py-3 text-muted-foreground">没有匹配的章节</div>
        ) : (
          <div className="relative w-full" style={{ height: `${virtualizer.getTotalSize()}px` }}>
            {virtualizer.getVirtualItems().map((item) => {
              const chapter = visibleRows[item.index]
              const status = statusOf(chapter)
              const stale = staleShots[chapter.num] ?? 0
              const isActive = chapter.num === currentNum
              return (
                <button
                  key={item.key}
                  type="button"
                  data-chapter-row={chapter.num}
                  data-virtual-index={item.index}
                  onClick={() => {
                    if (!isActive) onJump(chapter)
                  }}
                  aria-current={isActive ? "true" : undefined}
                  className={cn(
                    "absolute top-0 left-0 flex h-9 w-full items-center gap-2 rounded-md px-2 text-left transition-colors",
                    isActive
                      ? "bg-card-elevated text-foreground ring-1 ring-border-strong ring-inset"
                      : "text-muted-foreground hover:bg-accent hover:text-foreground",
                  )}
                  style={{ transform: `translateY(${item.start}px)` }}
                >
                  <span aria-hidden className={cn("size-1.5 shrink-0 rounded-full", DOT_CLASS[status])} />
                  <span className="text-ui-micro text-muted-foreground shrink-0 font-mono tabular-nums">
                    {chapter.num === 0 ? "序" : String(chapter.num).padStart(3, "0")}
                  </span>
                  <span
                    className={cn(
                      "text-ui-label min-w-0 flex-1 truncate",
                      isActive ? "font-semibold text-foreground" : "text-muted-foreground",
                    )}
                    title={chapter.title}
                  >
                    {chapter.title || "（无标题）"}
                  </span>
                  {stale > 0 ? (
                    <Badge
                      variant="outline"
                      className="border-destructive/40 text-ui-micro text-destructive-strong shrink-0 px-1"
                    >
                      {`${stale}镜`}
                    </Badge>
                  ) : null}
                </button>
              )
            })}
          </div>
        )}
      </div>

      <div className="text-ui-micro flex shrink-0 items-center justify-between gap-2 border-t border-border/60 px-3 py-1 text-muted-foreground">
        <span className="flex min-w-0 flex-1 items-center gap-1.5">
          <span className="shrink-0">剧本</span>
          <span className="min-w-0 truncate tabular-nums">{`${scriptDoneCount}/${chapters.length}`}</span>
        </span>
        {searching ? <span className="shrink-0 tabular-nums">{`${visibleRows.length} 项`}</span> : null}
      </div>
    </aside>
  )
}
