import * as React from "react"
import { toast } from "@/components/ui/sonner"

import { api } from "@/api/actions"
import { useWorkspaceState } from "@/lib/workspaceSession"
import type {
  DictionaryEntry,
  DictionaryItem,
  DramaInfo,
  PromptItem,
  PromptTestRunResponse,
  StyleCardItem,
  StyleDetailResponse,
  StyleGroup,
  StyleRegistryData,
  StyleTestRunResponse,
} from "@/types"
import type { PromptEditorField } from "./PromptEditorCanvas"
import type { CatalogTab, PromptSubFilter } from "./promptCatalogModel"
import { computeDryRunSegments } from "./promptDiff"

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
    } catch (e) {
      toast.error(`获取指令配置异常: ${e instanceof Error ? e.message : String(e)}`)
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

export interface PromptStudioActionsInput {
  workspaceScope: string
  activePath: string
  activeDrama: DramaInfo | null | undefined
  selectedType: "prompt" | "dictionary" | "style"
  setSelectedType: (type: "prompt" | "dictionary" | "style") => void
  setSelectedId: (id: string) => void
  currentPrompt: PromptItem | null
  currentDict: DictionaryItem | null
  currentStyleCard: StyleCardItem | null
  stylesGroups: Array<{ card: string; code: string; baseline?: boolean }>
  loadData: () => Promise<void>
  drafts: PromptStudioDrafts
}

interface PendingGuardAction {
  description: string
  run: () => void
}

const DRY_RUN_DEFAULT_TEXT = "他猛地掐住对方的脖子，血液喷溅而出。"

/**
 * 指令沙箱调试的总超时：调试是付费模型调用，网关挂起时页面会永远停在
 * 「调试中」。超过该时长（默认 120 秒）中止等待并给出可读提示。
 */
const PROMPT_SANDBOX_TIMEOUT_MS = 120_000

/** 三类保存共用的执行壳：忙碌标记 → 调接口 → 成功提示 + 刷新 / 失败提示 */
async function runSaveAction(
  loadData: () => Promise<void>,
  setBusy: (busy: boolean) => void,
  call: () => Promise<{ ok: boolean }>,
  successMsg: string,
): Promise<boolean> {
  setBusy(true)
  try {
    const res = await call()
    if (res.ok) {
      toast.success(successMsg)
      await loadData()
      return true
    }
    toast.error("保存失败，请重试")
    return false
  } catch (e) {
    toast.error(`保存失败: ${e instanceof Error ? e.message : String(e)}`)
    return false
  } finally {
    setBusy(false)
  }
}

/** 三类重置共用的执行壳：确认 → 调接口 → 成功提示 + 刷新（+ 可选回填） */
async function runResetAction<T extends { ok: boolean } = { ok: boolean }>(
  loadData: () => Promise<void>,
  confirmText: string,
  call: () => Promise<T>,
  successMsg: string,
  after?: (res: T) => void,
): Promise<void> {
  if (!window.confirm(confirmText)) return
  try {
    const res = await call()
    if (res.ok) {
      toast.success(successMsg)
      await loadData()
      after?.(res)
    }
  } catch (e) {
    toast.error(`重置失败: ${e instanceof Error ? e.message : String(e)}`)
  }
}

/** 沙箱变量预填：契约示例值优先，检测到的槽位按语义给默认 mock 值 */
function buildVarDefaults(prompt: PromptItem): Record<string, string> {
  const defaults: Record<string, string> = {}
  for (const v of prompt.variables || []) defaults[v.name] = v.example || ""
  for (const vName of prompt.detected_variables || []) {
    if (!defaults[vName]) {
      defaults[vName] = vName === "ep" ? "1" : vName === "target_seconds" ? "90" : "测试文本内容..."
    }
  }
  return defaults
}

/**
 * 指令中心动作层：三类保存 / 重置、沙箱试跑与画风编译、
 * 未保存切换拦截（暂存 pendingAction → 留在当前 / 放弃修改 / 保存并切换）。
 */
export function usePromptStudioActions(input: PromptStudioActionsInput) {
  const {
    workspaceScope,
    activePath,
    activeDrama,
    selectedType,
    setSelectedType,
    setSelectedId,
    currentPrompt,
    currentDict,
    currentStyleCard,
    stylesGroups,
    loadData,
    drafts,
  } = input

  const {
    editSystemPrompt, editUserTemplate, editDictItems, dictJsonMode, dictRawJson,
    selectedGroupCode, styleDetail, editSlots, editH3Opening, editAssetCoreZh,
    setStyleDetail, setEditSlots, setEditH3Opening, setEditAssetCoreZh,
    setSelectedGroupCode, resetDrafts, isDirty,
  } = drafts

  // ---- 保存中标记 ----
  const [saving, setSaving] = React.useState(false)
  const [styleSaving, setStyleSaving] = React.useState(false)
  const [styleLocking, setStyleLocking] = React.useState(false)

  // ---- 沙箱运行时 ----
  const [sandboxVars, setSandboxVars] = React.useState<Record<string, string>>({})
  const [showAllVars, setShowAllVars] = React.useState(false)
  const [sandboxModel, setSandboxModel] = React.useState("")
  const [sandboxTemp, setSandboxTemp] = React.useState(0.7)
  const [testRunning, setTestRunning] = React.useState(false)
  const [testResult, setTestResult] = React.useState<PromptTestRunResponse | null>(null)
  /** 在途调试请求的控制器：超时 / 卸载据此中止，避免请求挂死页面 */
  const testRunAbortRef = React.useRef<AbortController | null>(null)
  React.useEffect(() => () => testRunAbortRef.current?.abort(), [])
  const [styleTestRunning, setStyleTestRunning] = React.useState(false)
  const [styleTestResult, setStyleTestResult] = React.useState<StyleTestRunResponse | null>(null)
  const [dryRunInput, setDryRunInput] = React.useState(DRY_RUN_DEFAULT_TEXT)

  // ---- 画风沙箱输入（会话持久化：单对象存储，patch 局部更新） ----
  const [styleSandboxDraft, setStyleSandboxDraft] = useWorkspaceState(workspaceScope, "styleSandboxDraft", {
    character: "核心主角，身穿玄青色古朴长袍，目光如炬，腰悬玉佩",
    scene: "青云宗主峰山门·云雾翻涌·白昼",
    action: "镜头缓推，右手按剑，风吹袍角微动",
  })

  // 未保存切换拦截
  const [pendingGuard, setPendingGuard] = React.useState<PendingGuardAction | null>(null)

  // 切换提示词时重置沙箱变量预填与试跑结果（草稿同步在草稿层）
  React.useEffect(() => {
    if (selectedType !== "prompt" || !currentPrompt) return
    setSandboxVars(buildVarDefaults(currentPrompt))
    setTestResult(null)
  }, [selectedType, currentPrompt])

  const resetSandboxVars = React.useCallback(() => {
    if (currentPrompt) setSandboxVars(buildVarDefaults(currentPrompt))
  }, [currentPrompt])

  // ---- 保存 ----
  const handleSavePrompt = React.useCallback(async (): Promise<boolean> => {
    if (!currentPrompt) return false
    return runSaveAction(
      loadData,
      setSaving,
      () => api.savePrompt(currentPrompt.id, editSystemPrompt, editUserTemplate, activePath || undefined),
      `已保存「${currentPrompt.name}」剧目自定义覆盖`,
    )
  }, [currentPrompt, editSystemPrompt, editUserTemplate, activePath, loadData])

  const handleSaveDictionary = React.useCallback(async (): Promise<boolean> => {
    if (!currentDict) return false
    let finalItems = editDictItems
    if (dictJsonMode) {
      try {
        finalItems = JSON.parse(dictRawJson)
      } catch {
        toast.error("JSON 格式错误，请检查语法")
        return false
      }
    }
    return runSaveAction(
      loadData,
      setSaving,
      () => api.saveDictionary(currentDict.id, finalItems, activePath || undefined),
      `已保存「${currentDict.name}」自定义词条`,
    )
  }, [currentDict, editDictItems, dictJsonMode, dictRawJson, activePath, loadData])

  const handleSaveStyleOverride = React.useCallback(async (): Promise<boolean> => {
    if (!currentStyleCard) return false
    if (!activePath) {
      toast.error("必须在指定剧目模式下保存画风微调")
      return false
    }
    return runSaveAction(
      loadData,
      setStyleSaving,
      () =>
        api.saveStyle(currentStyleCard.code, {
          group_code: selectedGroupCode,
          slots: editSlots,
          h3_opening: editH3Opening,
          asset_core_zh: editAssetCoreZh,
          project_dir: activePath,
        }),
      `已保存「${currentStyleCard.name}」剧目微调`,
    )
  }, [currentStyleCard, activePath, selectedGroupCode, editSlots, editH3Opening, editAssetCoreZh, loadData])

  /** ⌘S / 「保存并切换」共用的当前类型保存入口 */
  const saveCurrent = React.useCallback((): Promise<boolean> => {
    if (selectedType === "prompt") return handleSavePrompt()
    if (selectedType === "dictionary") return handleSaveDictionary()
    return handleSaveStyleOverride()
  }, [selectedType, handleSavePrompt, handleSaveDictionary, handleSaveStyleOverride])

  const handleSaveCurrent = React.useCallback(() => {
    if (!isDirty) {
      toast.info("当前内容无改动")
      return
    }
    void saveCurrent()
  }, [isDirty, saveCurrent])

  // ---- 重置 / 画风锁 ----
  const handleResetPrompt = React.useCallback(() => {
    if (!currentPrompt) return
    return runResetAction(
      loadData,
      `确定要将「${currentPrompt.name}」恢复为系统官方预设默认值吗？`,
      () => api.resetPrompt(currentPrompt.id, activePath || undefined),
      `已恢复「${currentPrompt.name}」为系统默认`,
    )
  }, [currentPrompt, activePath, loadData])

  const handleResetDictionary = React.useCallback(() => {
    if (!currentDict) return
    return runResetAction(
      loadData,
      `确定要将「${currentDict.name}」恢复为出厂标准词典吗？`,
      () => api.resetDictionary(currentDict.id, activePath || undefined),
      `已恢复「${currentDict.name}」为系统默认`,
    )
  }, [currentDict, activePath, loadData])

  const handleResetStyleOverride = React.useCallback(() => {
    if (!currentStyleCard) return
    return runResetAction(
      loadData,
      `确定要将「${currentStyleCard.name}」恢复为系统预设默认画风吗？`,
      () => api.resetStyle(currentStyleCard.code, selectedGroupCode, activePath || undefined),
      `已恢复「${currentStyleCard.name}」为系统默认`,
      (res) => {
        if (res.style) {
          setStyleDetail(res.style)
          setEditSlots(res.style.merged_slots || {})
          setEditH3Opening(res.style.h3_opening || "")
          setEditAssetCoreZh(res.style.asset_core_zh || "")
        }
      },
    )
  }, [currentStyleCard, selectedGroupCode, activePath, loadData, setStyleDetail, setEditSlots, setEditH3Opening, setEditAssetCoreZh])

  const handleLockStyleToDrama = React.useCallback(async () => {
    if (!currentStyleCard || !activeDrama) return
    setStyleLocking(true)
    try {
      const res = await api.setStyle({
        project: activePath,
        style_card: currentStyleCard.code,
        style_base: currentStyleCard.base,
        style_group: selectedGroupCode,
      })
      if (res.ok) {
        toast.success(`已成功将「${currentStyleCard.name} (${selectedGroupCode})」锁定为本剧画风！`)
        await loadData()
      } else {
        toast.error("锁定画风失败")
      }
    } catch (e) {
      toast.error(`锁定画风异常: ${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setStyleLocking(false)
    }
  }, [currentStyleCard, activeDrama, activePath, selectedGroupCode, loadData])

  // ---- 试跑 ----
  const handleRunSandboxTest = React.useCallback(async () => {
    if (!currentPrompt) return
    // 调试是付费模型调用：网关挂起时不能让页面永远停在「调试中」——
    // 总超时与卸载共用同一个 AbortController，先取消读端再清理计时器。
    const controller = new AbortController()
    testRunAbortRef.current = controller
    const timeoutId = window.setTimeout(() => controller.abort(), PROMPT_SANDBOX_TIMEOUT_MS)
    setTestRunning(true)
    setTestResult(null)
    try {
      const res = await api.testRunPrompt(
        {
          prompt_id: currentPrompt.id,
          system_prompt: editSystemPrompt,
          user_template: editUserTemplate,
          variables: sandboxVars,
          project_dir: activePath || undefined,
          model: sandboxModel || undefined,
          temperature: sandboxTemp,
        },
        controller.signal,
      )
      setTestResult(res)
      if (res.ok) toast.success(`模型调试响应成功 (${res.duration_ms}ms)`)
      else toast.error(`模型返回失败: ${res.error || "未知异常"}`)
    } catch (e) {
      if (controller.signal.aborted) {
        toast.error(`模型调试已中止（超过 ${Math.round(PROMPT_SANDBOX_TIMEOUT_MS / 1000)} 秒无响应或页面已离开）`)
      } else {
        toast.error(`沙箱执行异常: ${e instanceof Error ? e.message : String(e)}`)
      }
    } finally {
      window.clearTimeout(timeoutId)
      if (testRunAbortRef.current === controller) testRunAbortRef.current = null
      setTestRunning(false)
    }
  }, [currentPrompt, editSystemPrompt, editUserTemplate, sandboxVars, sandboxModel, sandboxTemp, activePath])

  const handleRunStyleSandbox = React.useCallback(async () => {
    if (!currentStyleCard) return
    setStyleTestRunning(true)
    try {
      const res = await api.testRunStyle({
        card_code: currentStyleCard.code,
        group_code: selectedGroupCode,
        character_desc: styleSandboxDraft.character,
        scene_desc: styleSandboxDraft.scene,
        shot_action: styleSandboxDraft.action,
        project_dir: activePath || undefined,
      })
      if (res.ok) {
        setStyleTestResult(res)
        toast.success("画风全模态提示词实时编译成功")
      } else {
        toast.error(`编译失败: ${res.error || "未知错误"}`)
      }
    } catch (e) {
      toast.error(`沙箱试跑异常: ${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setStyleTestRunning(false)
    }
  }, [currentStyleCard, selectedGroupCode, styleSandboxDraft, activePath])

  /** ⌘Enter：指令单测试跑 / 画风编译；词典模式无试跑语义 */
  const runCurrent = React.useCallback(() => {
    if (selectedType === "prompt") void handleRunSandboxTest()
    else if (selectedType === "style") void handleRunStyleSandbox()
    else toast.info("词典在编译管线后置替换，可在透视镜查看注入效果")
  }, [selectedType, handleRunSandboxTest, handleRunStyleSandbox])

  const handleCopyText = React.useCallback((text: string, label: string) => {
    navigator.clipboard.writeText(text)
    toast.success(`已复制 ${label}`)
  }, [])

  // ---- 受守卫的选择入口：isDirty 时暂存动作并弹拦截框 ----
  const requestGuarded = React.useCallback(
    (run: () => void, description: string) => {
      if (isDirty) setPendingGuard({ run, description })
      else run()
    },
    [isDirty],
  )

  const selectItem = React.useCallback(
    (type: "prompt" | "dictionary" | "style", id: string, name: string) =>
      requestGuarded(() => {
        setSelectedType(type)
        setSelectedId(id)
        if (type === "style") {
          const group = stylesGroups.find((grp) => grp.card === id && grp.baseline)
          if (group) setSelectedGroupCode(group.code)
        }
      }, `切换到「${name}」`),
    [requestGuarded, setSelectedType, setSelectedId, stylesGroups, setSelectedGroupCode],
  )

  const confirmDiscard = React.useCallback(() => {
    if (!pendingGuard) return
    resetDrafts()
    const run = pendingGuard.run
    setPendingGuard(null)
    run()
  }, [pendingGuard, resetDrafts])

  const confirmSaveAndRun = React.useCallback(async () => {
    if (!pendingGuard) return
    const saved = await saveCurrent()
    if (!saved) return
    const run = pendingGuard.run
    setPendingGuard(null)
    run()
  }, [pendingGuard, saveCurrent])

  // ---- 词典 Dry-Run 分段（含未保存草稿） ----
  const dryRunSegments = React.useMemo(() => {
    if (selectedType !== "dictionary") return []
    const rules = editDictItems.filter(
      (item): item is DictionaryEntry => typeof item !== "string" && Boolean(item.source),
    )
    return computeDryRunSegments(dryRunInput, rules)
  }, [selectedType, editDictItems, dryRunInput])

  return {
    saving,
    styleSaving,
    styleLocking,
    saveCurrent,
    handleSaveCurrent,
    handleResetPrompt,
    handleResetDictionary,
    handleResetStyleOverride,
    handleLockStyleToDrama,
    sandboxVars,
    setSandboxVars,
    showAllVars,
    setShowAllVars,
    sandboxModel,
    setSandboxModel,
    sandboxTemp,
    setSandboxTemp,
    resetSandboxVars,
    testRunning,
    testResult,
    handleRunSandboxTest,
    styleTestRunning,
    styleTestResult,
    handleRunStyleSandbox,
    dryRunInput,
    setDryRunInput,
    dryRunSegments,
    runCurrent,
    handleCopyText,
    pendingGuard,
    setPendingGuard,
    requestGuarded,
    selectItem,
    confirmDiscard,
    confirmSaveAndRun,
    styleSandbox: styleSandboxDraft,
    onStyleSandboxChange: (patch: { character?: string; scene?: string; action?: string }) =>
      setStyleSandboxDraft((prev) => ({ ...prev, ...patch })),
  }
}
