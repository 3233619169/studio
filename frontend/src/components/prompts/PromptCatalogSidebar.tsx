import * as React from "react"
import { Database, FileEdit, Palette, RefreshCw, Search, Sparkles, X } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { cn } from "@/lib/utils"
import type { DictionaryItem, PromptItem, StyleCardItem } from "@/types"
import { PromptCatalogItem } from "@/components/prompts/PromptCatalogItem"
import { EmptyBlock } from "@/components/prompts/PromptSharedPrimitives"
import { PROMPT_SUB_FILTERS } from "./promptCatalogModel"
import type { CatalogTab, PromptSubFilter } from "./promptCatalogModel"

export interface PromptCatalogSidebarProps {
  loading: boolean
  onRefresh: () => void
  /** 抽屉形态才给关闭入口；左侧固定栏不传 */
  onClose?: () => void
  searchQuery: string
  onSearchChange: (value: string) => void
  /** `/` 快捷键聚焦搜索框用 */
  searchInputRef?: React.RefObject<HTMLInputElement | null>
  catalogTab: CatalogTab
  onCatalogTabChange: (tab: CatalogTab) => void
  promptSub: PromptSubFilter
  onPromptSubChange: (sub: PromptSubFilter) => void
  styles: StyleCardItem[]
  prompts: PromptItem[]
  dictionaries: DictionaryItem[]
  selectedType: "prompt" | "dictionary" | "style"
  selectedId: string
  /** 当前选中项是否存在未保存草稿（只在选中行上亮琥珀点） */
  isDirty: boolean
  onSelectStyle: (card: StyleCardItem) => void
  onSelectPrompt: (prompt: PromptItem) => void
  onSelectDictionary: (dict: DictionaryItem) => void
  onClearFilters: () => void
}

interface CategoryGroup {
  category: string
  name: string
  items: PromptItem[]
}

/** 无搜索且二级为全部时按流水线阶段分组；搜索态打平，保证命中项不被埋进分组 */
function groupPromptsByCategory(prompts: PromptItem[]): CategoryGroup[] {
  const groups: CategoryGroup[] = []
  const index = new Map<string, CategoryGroup>()
  for (const prompt of prompts) {
    let group = index.get(prompt.category)
    if (!group) {
      group = { category: prompt.category, name: prompt.category_name, items: [] }
      index.set(prompt.category, group)
      groups.push(group)
    }
    group.items.push(prompt)
  }
  return groups
}

/**
 * 左侧目录树：搜索 + 四段分段轨道 + 三段分组列表（画风 / 指令 / 词典）。
 * 纯受控组件：筛选结果由页面算好传进来，这里只负责呈现与回传选择。
 */
export function PromptCatalogSidebar({
  loading,
  onRefresh,
  onClose,
  searchQuery,
  onSearchChange,
  searchInputRef,
  catalogTab,
  onCatalogTabChange,
  promptSub,
  onPromptSubChange,
  styles,
  prompts,
  dictionaries,
  selectedType,
  selectedId,
  isDirty,
  onSelectStyle,
  onSelectPrompt,
  onSelectDictionary,
  onClearFilters,
}: PromptCatalogSidebarProps) {
  const categoryGroups = React.useMemo(() => {
    if (searchQuery || catalogTab === "dict" || catalogTab === "style") return null
    return groupPromptsByCategory(prompts)
  }, [prompts, searchQuery, catalogTab])

  const handleSearchKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Escape") {
      event.stopPropagation()
      onSearchChange("")
      event.currentTarget.blur()
    }
  }

  const groupHeader = (icon: React.ReactNode, label: string, count: number) => (
    <div className="text-ui-micro text-muted-foreground flex items-center justify-between gap-2 px-2 pb-1 pt-3 font-semibold tracking-wider uppercase">
      <span className="flex min-w-0 items-center gap-1.5">
        <span className="text-primary shrink-0">{icon}</span>
        <span className="truncate">{label}</span>
      </span>
      <span className="shrink-0 font-mono tabular-nums">{count}</span>
    </div>
  )

  return (
    <>
      <div className="border-border flex h-12 shrink-0 items-center justify-between gap-2 border-b px-3">
        <div className="flex min-w-0 items-center gap-2">
          <Sparkles className="text-primary size-4 shrink-0" />
          <span className="text-ui-title text-foreground truncate whitespace-nowrap font-semibold">
            指令与词典库
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={onRefresh}
            disabled={loading}
            aria-label="刷新指令库"
            className="shrink-0"
          >
            <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
          </Button>
          {onClose ? (
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={onClose}
              aria-label="关闭指令目录"
              className="shrink-0"
            >
              <X className="size-3.5" />
            </Button>
          ) : null}
        </div>
      </div>

      <div className="border-border shrink-0 space-y-2.5 border-b p-2.5">
        <div className="relative">
          <Search className="text-subtle-foreground pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2" />
          <input
            ref={searchInputRef}
            type="search"
            placeholder="搜索指令、降敏规则、词典..."
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            onKeyDown={handleSearchKeyDown}
            autoComplete="off"
            className="border-border-strong bg-secondary text-ui-label text-foreground placeholder:text-subtle-foreground h-8 w-full rounded-lg border pr-7 pl-8 outline-none focus:border-primary"
          />
          {searchQuery ? (
            <button
              type="button"
              onClick={() => onSearchChange("")}
              aria-label="清空搜索"
              className="text-muted-foreground hover:text-foreground hover:bg-accent absolute top-1/2 right-1.5 flex size-5 -translate-y-1/2 cursor-pointer items-center justify-center rounded-md transition-colors"
            >
              <X className="size-3" />
            </button>
          ) : (
            <kbd className="border-border text-subtle-foreground absolute top-1/2 right-2 -translate-y-1/2 rounded border px-1 font-mono text-ui-micro">
              /
            </kbd>
          )}
        </div>

        <div className="border-border-strong bg-stage-muted grid grid-cols-4 gap-0.5 rounded-xl border p-1">
          {(
            [
              { id: "all", label: "全部" },
              { id: "prompt", label: "指令" },
              { id: "dict", label: "词典" },
              { id: "style", label: "画风" },
            ] as Array<{ id: CatalogTab; label: string }>
          ).map((tab) => {
            const active = tab.id === catalogTab
            return (
              <button
                key={tab.id}
                type="button"
                aria-pressed={active}
                onClick={() => onCatalogTabChange(tab.id)}
                className={cn(
                  "text-ui-micro h-7 cursor-pointer rounded-lg px-1 whitespace-nowrap transition-colors",
                  active
                    ? "bg-primary text-primary-foreground font-semibold"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {tab.label}
              </button>
            )
          })}
        </div>

        {catalogTab === "prompt" ? (
          <div className="flex flex-wrap gap-1">
            {PROMPT_SUB_FILTERS.map((sub) => {
              const active = sub.id === promptSub
              return (
                <button
                  key={sub.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => onPromptSubChange(sub.id)}
                  className={cn(
                    "text-ui-micro cursor-pointer rounded-full border px-2 py-0.5 transition-colors",
                    active
                      ? "border-border-strong bg-secondary text-foreground font-medium"
                      : "border-transparent text-muted-foreground hover:text-foreground",
                  )}
                >
                  {sub.label}
                </button>
              )
            })}
          </div>
        ) : null}
      </div>

      {loading ? (
        <div className="min-h-0 flex-1 space-y-1.5 overflow-hidden p-2.5">
          {[0, 1, 2, 3, 4, 5].map((i) => (
            <Skeleton key={i} className="h-11 w-full rounded-lg" />
          ))}
        </div>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto p-2">
          <div className="pb-2">
            {(catalogTab === "all" || catalogTab === "style") && styles.length > 0 ? (
              <div className="space-y-0.5">
                {groupHeader(<Palette className="size-3.5" />, "视觉画风中枢 (Style Cards)", styles.length)}
                {styles.map((card) => (
                  <PromptCatalogItem
                    key={card.code}
                    title={card.name}
                    subtitle={card.code}
                    active={selectedType === "style" && selectedId === card.code}
                    isOverride={card.is_override}
                    isDirty={selectedType === "style" && isDirty}
                    onSelect={() => onSelectStyle(card)}
                  />
                ))}
              </div>
            ) : null}

            {(catalogTab === "all" || catalogTab === "prompt") && prompts.length > 0 ? (
              <div className="space-y-0.5">
                {groupHeader(<FileEdit className="size-3.5" />, "大模型提示词指令", prompts.length)}
                {categoryGroups ? (
                  categoryGroups.map((group) => (
                    <React.Fragment key={group.category}>
                      <div className="text-ui-micro text-muted-foreground px-2 pt-2 pb-1 font-medium">
                        {group.name}
                      </div>
                      {group.items.map((p) => (
                        <PromptCatalogItem
                          key={p.id}
                          title={p.name}
                          subtitle={p.id}
                          active={selectedType === "prompt" && selectedId === p.id}
                          isOverride={p.is_override}
                          isDirty={selectedType === "prompt" && isDirty}
                          onSelect={() => onSelectPrompt(p)}
                        />
                      ))}
                    </React.Fragment>
                  ))
                ) : (
                  prompts.map((p) => (
                    <PromptCatalogItem
                      key={p.id}
                      title={p.name}
                      subtitle={p.id}
                      active={selectedType === "prompt" && selectedId === p.id}
                      isOverride={p.is_override}
                      isDirty={selectedType === "prompt" && isDirty}
                      onSelect={() => onSelectPrompt(p)}
                    />
                  ))
                )}
              </div>
            ) : null}

            {(catalogTab === "all" || catalogTab === "dict") && dictionaries.length > 0 ? (
              <div className="space-y-0.5">
                {groupHeader(<Database className="size-3.5" />, "规范控制词典", dictionaries.length)}
                {dictionaries.map((d) => (
                  <PromptCatalogItem
                    key={d.id}
                    title={d.name}
                    subtitle={d.id}
                    active={selectedType === "dictionary" && selectedId === d.id}
                    isOverride={d.is_override}
                    isDirty={selectedType === "dictionary" && isDirty}
                    onSelect={() => onSelectDictionary(d)}
                  />
                ))}
              </div>
            ) : null}

            {prompts.length === 0 && dictionaries.length === 0 && styles.length === 0 ? (
              <EmptyBlock
                icon={<Search className="size-8 opacity-40" />}
                title="未找到匹配的指令、画风卡或词典"
                hint="换个关键词，或清空当前筛选条件。"
                action={
                  <Button variant="outline" size="sm" onClick={onClearFilters} className="text-ui-label">
                    清空筛选
                  </Button>
                }
              />
            ) : null}
          </div>
        </div>
      )}
    </>
  )
}
