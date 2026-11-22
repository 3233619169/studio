import * as React from "react"

import { api, type LLMRequestOptions } from "@/api/client"
import { describeRequestError, isAbortError } from "@/api/http"
import { isLLMRequestCancelled } from "@/api/llmCancellation"
import {
  IDLE_REFINE_STREAM,
  reduceRefineStream,
  splitNotes,
  type RefineStreamState,
} from "@/lib/scriptRefine"
import type { ScriptRefineLog } from "@/types"

/** 页面持有的大模型互斥通道：精修走它，才能和写剧本共用一把锁与一个「停止」 */
export interface RefineLlmChannel {
  run: <T>(invoke: (request: LLMRequestOptions) => Promise<T>) => Promise<T>
  cancel: () => Promise<void>
  active: boolean
}

export interface UseScriptRefineOptions {
  project: string | undefined
  /** 当前审阅的集；null 表示还没有可选的集（弹窗空态） */
  ep: number | null
  llm: RefineLlmChannel
  /** 精修成功后回报新正稿全文：页面刷新弹窗里的剧本与该集下游状态 */
  onRefined?: (ep: number, scriptContent: string) => void
}

/**
 * 「按我的意见改一版」的状态机：用户写完意见 → 模型改 → 出一个新正式版本。
 *
 * 口径与后端逐条对齐：
 * - 日志（GET）是渲染唯一真源：done 载荷只用来判断成败与取新全文，落账内容重读一次；
 * - 精修通过页面的 llm.run 发出，所以写剧本进行中时这里发不出去，「停止」也是同一个 cancel；
 * - 准入门只有一个：意见非空。没有 AI 评审、没有等级、没有授权记录，
 *   意见过长或剧本不存在由后端回 400/404，文案原样上屏。
 */
export function useScriptRefine({ project, ep, llm, onRefined }: UseScriptRefineOptions) {
  const [log, setLog] = React.useState<ScriptRefineLog | null>(null)
  const [loading, setLoading] = React.useState(false)
  const [error, setError] = React.useState("")
  const [stream, setStream] = React.useState<RefineStreamState>(IDLE_REFINE_STREAM)
  const [notes, setNotes] = React.useState("")
  /** 一次动作的结果提示（已出一版 / 已停止），原样来自后端文案 */
  const [notice, setNotice] = React.useState("")

  const epRef = React.useRef<number | null>(ep)
  epRef.current = ep
  const llmRef = React.useRef(llm)
  llmRef.current = llm
  const callbackRef = React.useRef(onRefined)
  callbackRef.current = onRefined

  const fetchLog = React.useCallback(
    async (targetEp: number, targetProject: string | undefined) => {
      setLoading(true)
      try {
        const response = await api.getScriptRefineLog(targetProject, targetEp)
        // 读回来的瞬间用户可能已经切集：只认「还是同一集」的结果
        if (epRef.current !== targetEp) return null
        setLog(response)
        return response
      } catch (fetchError) {
        if (epRef.current !== targetEp) return null
        setLog(null)
        setError(describeRequestError(fetchError))
        return null
      } finally {
        if (epRef.current === targetEp) setLoading(false)
      }
    },
    [],
  )

  /** 切集 / 换剧目：过程态与未提交的意见都作废，日志重读（记录是按集存的） */
  React.useEffect(() => {
    setStream(IDLE_REFINE_STREAM)
    setNotice("")
    setNotes("")
    setError("")
    if (ep === null) {
      setLog(null)
      setLoading(false)
      return
    }
    void fetchLog(ep, project)
  }, [ep, project, fetchLog])

  const running = stream.phase !== "idle"
  const noteItems = React.useMemo(() => splitNotes(notes), [notes])

  /** 发起一次精修（流式）：成功后这一集的旧派生状态与分镜都被后端作废 */
  const startRefine = React.useCallback(async () => {
    const targetEp = epRef.current
    if (targetEp === null || llmRef.current.active) return
    if (splitNotes(notes).length === 0) {
      setNotice("先写下要改什么，模型只按你的意见改")
      return
    }
    setError("")
    setNotice("")
    setStream({ ...IDLE_REFINE_STREAM, phase: "refining" })
    try {
      const result = await llmRef.current.run((request) =>
        api.runScriptRefineStream(
          { project, ep: targetEp, notes },
          (event, data) => {
            if (epRef.current !== targetEp) return
            setStream((prev) => reduceRefineStream(prev, event, data))
          },
          request,
        ),
      )
      if (epRef.current !== targetEp) return
      if (result?.ok) {
        setStream((prev) => ({ ...prev, phase: "idle" }))
        setNotice(result.message || "新版本已生成")
        callbackRef.current?.(targetEp, result.script_content ?? "")
        await fetchLog(targetEp, project)
        return
      }
      // error 事件不抛错：原因与逐条 issues 已经在 stream 里，这里只收相位
      setStream((prev) => ({
        ...prev,
        phase: "idle",
        error: prev.error || result?.error || "精修没有成功，原剧本保持不变",
        issues: prev.issues.length > 0 ? prev.issues : (result?.issues ?? []),
      }))
    } catch (runError) {
      if (epRef.current !== targetEp) return
      if (isLLMRequestCancelled(runError) || isAbortError(runError)) {
        setStream((prev) => ({ ...prev, phase: "idle" }))
        setNotice("已停止：原剧本与精修记录保持不变")
        return
      }
      setStream((prev) => ({
        ...prev,
        phase: "idle",
        error: prev.error || describeRequestError(runError),
      }))
    }
  }, [notes, project, fetchLog])

  /** 手动重读日志（精修之外，用户也可以自己刷一次） */
  const refresh = React.useCallback(() => {
    if (epRef.current === null) return
    void fetchLog(epRef.current, project)
  }, [project, fetchLog])

  return {
    log,
    loading,
    error,
    notice,
    stream,
    running,
    notes,
    setNotes,
    noteItems,
    refresh,
    startRefine,
  }
}
