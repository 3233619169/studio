import * as React from "react"
import { toast } from "sonner"

import { api } from "@/api/actions"
import type { DictionaryEntry, DictionaryItem, PromptItem, StyleCardItem, StyleDetailResponse } from "@/types"
import type { PromptEditorField } from "./PromptEditorCanvas"

export interface PromptStudioDraftsInput {
  selectedType: "prompt" | "dictionary" | "style"
  currentPrompt: PromptItem | null
  currentDict: DictionaryItem | null
  currentStyleCard: StyleCardItem | null
  activePath: string
}

/**
 * 指令中心草稿层：三类编辑草稿 + 切换选中项时的同步 + 统一脏标记 +
 * 光标变量插入（受控 ref + selectionStart/End 保留聚焦选区）。
 * 切页时组件常驻草稿保留；刷新后从服务端重新载入，不把旧草稿覆盖新配置。
 */
export function usePromptStudioDrafts(input: PromptStudioDraftsInput) {
  const { selectedType, currentPrompt, currentDict, currentStyleCard, activePath } = input

  // ---- 画风参数组选择（详情拉取与保存共用） ----
  const [selectedGroupCode, setSelectedGroupCode] = React.useState("P01")

  // ---- 提示词草稿 ----
  const [editSystemPrompt, setEditSystemPrompt] = React.useState("")
  const [editUserTemplate, setEditUserTemplate] = React.useState("")

  // ---- 词典草稿 ----
  const [editDictItems, setEditDictItems] = React.useState<Array<DictionaryEntry | string>>([])
  const [dictJsonMode, setDictJsonMode] = React.useState(false)
  const [dictRawJson, setDictRawJson] = React.useState("")

  // ---- 画风草稿 ----
  const [styleDetail, setStyleDetail] = React.useState<StyleDetailResponse["style"] | null>(null)
  const [editSlots, setEditSlots] = React.useState<Record<string, string>>({})
  const [editH3Opening, setEditH3Opening] = React.useState("")
  const [editAssetCoreZh, setEditAssetCoreZh] = React.useState("")

  // 切换提示词选中时同步草稿与沙箱变量预填
  React.useEffect(() => {
    if (selectedType === "prompt" && currentPrompt) {
      setEditSystemPrompt(currentPrompt.system_prompt)
      setEditUserTemplate(currentPrompt.user_template)
    }
  }, [selectedType, currentPrompt])

  // 切换词典选中时同步草稿
  React.useEffect(() => {
    if (selectedType === "dictionary" && currentDict) {
      setEditDictItems(currentDict.items || [])
      setDictJsonMode(false)
      setDictRawJson(JSON.stringify(currentDict.items || [], null, 2))
    }
  }, [selectedType, currentDict])

  // 画风详情按卡 + 参数组拉取，返回后重置草稿
  React.useEffect(() => {
    if (selectedType !== "style" || !currentStyleCard) return
    let cancelled = false
    void api
      .getStyle(currentStyleCard.code, selectedGroupCode, activePath || undefined)
      .then((res) => {
        if (cancelled) return
        if (res.ok && res.style) {
          setStyleDetail(res.style)
          setEditSlots(res.style.merged_slots || {})
          setEditH3Opening(res.style.h3_opening || "")
          setEditAssetCoreZh(res.style.asset_core_zh || "")
        }
      })
    return () => {
      cancelled = true
    }
  }, [selectedType, currentStyleCard, selectedGroupCode, activePath])

  // ---- 统一脏标记 ----
  const isDirty = React.useMemo(() => {
    if (selectedType === "prompt") {
      if (!currentPrompt) return false
      return (
        editSystemPrompt !== (currentPrompt.system_prompt || "") ||
        editUserTemplate !== (currentPrompt.user_template || "")
      )
    }
    if (selectedType === "dictionary") {
      if (!currentDict) return false
      const baseline = currentDict.items || []
      if (dictJsonMode) return dictRawJson !== JSON.stringify(baseline, null, 2)
      return JSON.stringify(editDictItems) !== JSON.stringify(baseline)
    }
    if (!styleDetail) return false
    return (
      JSON.stringify(editSlots) !== JSON.stringify(styleDetail.merged_slots || {}) ||
      editH3Opening !== (styleDetail.h3_opening || "") ||
      editAssetCoreZh !== (styleDetail.asset_core_zh || "")
    )
  }, [
    selectedType,
    currentPrompt,
    currentDict,
    styleDetail,
    editSystemPrompt,
    editUserTemplate,
    editDictItems,
    dictJsonMode,
    dictRawJson,
    editSlots,
    editH3Opening,
    editAssetCoreZh,
  ])

  const resetDrafts = React.useCallback(() => {
    if (currentPrompt) {
      setEditSystemPrompt(currentPrompt.system_prompt)
      setEditUserTemplate(currentPrompt.user_template)
    }
    if (currentDict) {
      setEditDictItems(currentDict.items || [])
      setDictRawJson(JSON.stringify(currentDict.items || [], null, 2))
      setDictJsonMode(false)
    }
    if (styleDetail) {
      setEditSlots(styleDetail.merged_slots || {})
      setEditH3Opening(styleDetail.h3_opening || "")
      setEditAssetCoreZh(styleDetail.asset_core_zh || "")
    }
  }, [currentPrompt, currentDict, styleDetail])

  // ---- 词典条目操作：全部按下标写回（word_list 严禁按值 indexOf 定位，重复词条会改错行） ----
  const handleAddDictRow = React.useCallback(() => {
    if (!currentDict) return
    // 头部插入：新词条立刻可见，不必滚动到底部
    setEditDictItems((prev) => [
      currentDict.type === "mapping" ? { source: "新敏感词", target: "替换词", note: "自定义规则" } : "新词条",
      ...prev,
    ])
  }, [currentDict])

  const handleDeleteDictRow = React.useCallback(
    (index: number) => setEditDictItems((prev) => prev.filter((_, i) => i !== index)),
    [],
  )

  const handleUpdateDictMapping = React.useCallback(
    (index: number, field: keyof DictionaryEntry, value: string) => {
      setEditDictItems((prev) =>
        prev.map((item, i) =>
          i === index ? { ...(typeof item === "string" ? { source: item } : item), [field]: value } : item,
        ),
      )
    },
    [],
  )

  const handleUpdateDictWord = React.useCallback(
    (index: number, value: string) => setEditDictItems((prev) => prev.map((item, i) => (i === index ? value : item))),
    [],
  )

  const handleToggleDictJsonMode = React.useCallback(() => {
    if (!dictJsonMode) {
      setDictRawJson(JSON.stringify(editDictItems, null, 2))
      setDictJsonMode(true)
      return
    }
    try {
      setEditDictItems(JSON.parse(dictRawJson))
      setDictJsonMode(false)
    } catch {
      toast.error("JSON 格式错误")
    }
  }, [dictJsonMode, editDictItems, dictRawJson])

  // ---- 变量插入：受控 ref + selectionStart/End 保留聚焦选区 ----
  const systemPromptRef = React.useRef<HTMLTextAreaElement | null>(null)
  const userTemplateRef = React.useRef<HTMLTextAreaElement | null>(null)
  /** 变量插入位置真源：最后聚焦编辑器的字段与 selectionStart/End（-1 表示未聚焦过） */
  const lastSelectionRef = React.useRef<{ field: PromptEditorField; start: number; end: number }>({
    field: "user",
    start: -1,
    end: -1,
  })

  const handleFieldSelect = React.useCallback(
    (field: PromptEditorField, event: React.SyntheticEvent<HTMLTextAreaElement>) => {
      const el = event.currentTarget
      lastSelectionRef.current = {
        field,
        start: el.selectionStart ?? 0,
        end: el.selectionEnd ?? 0,
      }
    },
    [],
  )

  const handleInsertVariable = React.useCallback(
    (vName: string) => {
      const snippet = `{{${vName}}}`
      const { field, start, end } = lastSelectionRef.current
      const current = field === "system" ? editSystemPrompt : editUserTemplate
      const from = start < 0 ? current.length : Math.min(start, current.length)
      const to = end < 0 ? current.length : Math.min(end, current.length)
      const next = current.slice(0, from) + snippet + current.slice(to)
      if (field === "system") setEditSystemPrompt(next)
      else setEditUserTemplate(next)
      // 受控更新后恢复焦点与选区：textarea 常驻不重挂载时 React 不丢焦点，
      // 焦点漂移到变量胶囊时这里把光标拉回插入点
      requestAnimationFrame(() => {
        const el = field === "system" ? systemPromptRef.current : userTemplateRef.current
        if (!el) return
        el.focus()
        const pos = from + snippet.length
        try {
          el.setSelectionRange(pos, pos)
        } catch {
          // 元素已卸载时忽略选区恢复
        }
      })
    },
    [editSystemPrompt, editUserTemplate],
  )

  return {
    selectedGroupCode,
    setSelectedGroupCode,
    editSystemPrompt,
    setEditSystemPrompt,
    editUserTemplate,
    setEditUserTemplate,
    editDictItems,
    setEditDictItems,
    dictJsonMode,
    setDictJsonMode,
    dictRawJson,
    setDictRawJson,
    styleDetail,
    setStyleDetail,
    editSlots,
    setEditSlots,
    editH3Opening,
    setEditH3Opening,
    editAssetCoreZh,
    setEditAssetCoreZh,
    isDirty,
    resetDrafts,
    handleAddDictRow,
    handleDeleteDictRow,
    handleUpdateDictMapping,
    handleUpdateDictWord,
    handleToggleDictJsonMode,
    systemPromptRef,
    userTemplateRef,
    handleFieldSelect,
    handleInsertVariable,
  }
}

export type PromptStudioDrafts = ReturnType<typeof usePromptStudioDrafts>
