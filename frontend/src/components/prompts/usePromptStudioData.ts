import * as React from "react"
import { toast } from "sonner"

import { api } from "@/api/actions"
import type { DictionaryItem, PromptItem, StyleCardItem, StyleGroup, StyleRegistryData } from "@/types"
import type { CatalogTab, PromptSubFilter } from "./promptCatalogModel"

export interface PromptStudioFilters {
  catalogTab: CatalogTab
  promptSub: PromptSubFilter
  searchQuery: string
}

/**
 * 指令中心数据层：注册表拉取、当前选中项、目录筛选。
 * 筛选状态（会话持久化）由页面层传入，这里只负责派生与返回。
 */
export function usePromptStudioData(
  activePath: string,
  selectedId: string,
  filters: PromptStudioFilters,
) {
  const { catalogTab, promptSub, searchQuery } = filters

  const [prompts, setPrompts] = React.useState<PromptItem[]>([])
  const [dictionaries, setDictionaries] = React.useState<DictionaryItem[]>([])
  const [stylesData, setStylesData] = React.useState<StyleRegistryData | null>(null)
  const [loading, setLoading] = React.useState(true)

  const loadData = React.useCallback(async () => {
    setLoading(true)
    try {
      const res = await api.getPrompts(activePath || undefined)
      if (res.ok) {
        setPrompts(res.prompts || [])
        setDictionaries(res.dictionaries || [])
        if (res.styles) {
          setStylesData(res.styles)
        } else {
          try {
            const sRes = await api.getStyles(activePath || undefined)
            if (sRes.ok) setStylesData(sRes.styles)
          } catch {
            // 画风注册表缺失不阻塞主列表
          }
        }
      } else {
        toast.error("载入指令库失败")
      }
    } catch (e: any) {
      toast.error(`获取指令配置异常: ${e?.message || e}`)
    } finally {
      setLoading(false)
    }
  }, [activePath])

  React.useEffect(() => {
    void loadData()
  }, [loadData])

  const currentPrompt = React.useMemo(
    () => prompts.find((p) => p.id === selectedId) || prompts[0] || null,
    [prompts, selectedId],
  )

  const currentDict = React.useMemo(
    () => dictionaries.find((d) => d.id === selectedId) || dictionaries[0] || null,
    [dictionaries, selectedId],
  )

  const currentStyleCard = React.useMemo(() => {
    if (!stylesData?.cards?.length) return null
    // 画风全局唯一锁定为 3D 国漫半写实 (K01)
    const k01 = stylesData.cards.find((c) => c.code === "K01")
    return k01 || stylesData.cards[0] || null
  }, [stylesData])

  const currentCardGroups = React.useMemo(() => {
    if (!stylesData?.groups?.length || !currentStyleCard) return []
    return stylesData.groups.filter((g) => g.card === currentStyleCard.code)
  }, [stylesData, currentStyleCard])

  const filteredPrompts = React.useMemo(() => {
    if (catalogTab !== "all" && catalogTab !== "prompt") return []
    const q = searchQuery.trim().toLowerCase()
    return prompts.filter((p) => {
      const matchCat =
        catalogTab === "all" ||
        promptSub === "all" ||
        (promptSub === "style_review"
          ? p.category === "style" || p.category === "review"
          : p.category === promptSub)
      const matchQuery =
        !q ||
        p.name.toLowerCase().includes(q) ||
        p.id.toLowerCase().includes(q) ||
        p.description.toLowerCase().includes(q)
      return matchCat && matchQuery
    })
  }, [prompts, catalogTab, promptSub, searchQuery])

  const filteredDicts = React.useMemo(() => {
    if (catalogTab !== "all" && catalogTab !== "dict") return []
    const q = searchQuery.trim().toLowerCase()
    return dictionaries.filter(
      (d) =>
        !q ||
        d.name.toLowerCase().includes(q) ||
        d.id.toLowerCase().includes(q) ||
        d.description.toLowerCase().includes(q),
    )
  }, [dictionaries, catalogTab, searchQuery])

  const filteredStyles = React.useMemo(() => {
    if (catalogTab !== "all" && catalogTab !== "style") return []
    const q = searchQuery.trim().toLowerCase()
    const cards: StyleCardItem[] = stylesData?.cards?.length
      ? [stylesData.cards.find((c) => c.code === "K01") || stylesData.cards[0]]
      : []
    return cards.filter(
      (c) =>
        c &&
        (!q ||
          c.code.toLowerCase().includes(q) ||
          c.name.toLowerCase().includes(q) ||
          c.base.toLowerCase().includes(q)),
    )
  }, [stylesData, catalogTab, searchQuery])

  return {
    prompts,
    dictionaries,
    stylesData,
    loading,
    loadData,
    currentPrompt,
    currentDict,
    currentStyleCard,
    currentCardGroups,
    filteredPrompts,
    filteredDicts,
    filteredStyles,
  }
}

export type PromptStudioData = ReturnType<typeof usePromptStudioData>
