import * as React from "react"
import { toast } from "sonner"

import { api } from "@/api/actions"
import { useWorkspaceState } from "@/lib/workspaceSession"
import type {
  DictionaryEntry,
  DictionaryItem,
  DramaInfo,
  PromptItem,
  PromptTestRunResponse,
  StyleCardItem,
  StyleTestRunResponse,
} from "@/types"
import { computeDryRunSegments } from "./promptDiff"
import type { PromptStudioDrafts } from "./usePromptStudioDrafts"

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
  } catch (e: any) {
    toast.error(`保存失败: ${e?.message || e}`)
    return false
  } finally {
    setBusy(false)
  }
}

/** 三类重置共用的执行壳：确认 → 调接口 → 成功提示 + 刷新（+ 可选回填） */
async function runResetAction(
  loadData: () => Promise<void>,
  confirmText: string,
  call: () => Promise<{ ok: boolean }>,
  successMsg: string,
  after?: (res: { ok: boolean }) => void,
): Promise<void> {
  if (!window.confirm(confirmText)) return
  try {
    const res = await call()
    if (res.ok) {
      toast.success(successMsg)
      await loadData()
      after?.(res)
    }
  } catch (e: any) {
    toast.error(`重置失败: ${e?.message || e}`)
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
      (res: any) => {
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
    } catch (e: any) {
      toast.error(`锁定画风异常: ${e?.message || e}`)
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
    } catch (e: any) {
      if (controller.signal.aborted) {
        toast.error(`模型调试已中止（超过 ${Math.round(PROMPT_SANDBOX_TIMEOUT_MS / 1000)} 秒无响应或页面已离开）`)
      } else {
        toast.error(`沙箱执行异常: ${e?.message || e}`)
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
    } catch (e: any) {
      toast.error(`沙箱试跑异常: ${e?.message || e}`)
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
