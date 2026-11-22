import type { ScriptRefinement } from "@/types"

/**
 * 「按我的意见改一版」的展示口径：全是纯函数，组件只负责排版。
 *
 * 两条铁律：
 * 1. 审核是人看的，这里没有分数、等级或推荐动作可翻译——只有用户自己的意见
 *    和模型对每条意见的回话；
 * 2. 后端没给的字段一律不编：文案缺了就留空，不猜「大概是这个意思」。
 */

/**
 * 意见按行拆条：与后端 `script_refine.split_notes` 同口径（空行丢掉、顺序保留），
 * 前端拆一遍只为即时显示条数与禁用态，真正的拆分以后端为准。
 */
export function splitNotes(notes: string): string[] {
  return notes
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line.length > 0)
}

/** 一次精修记录的标题行：第几次改、几条意见、模型回了几条 */
export function refinementLabel(entry: ScriptRefinement | null | undefined): string {
  if (!entry) return ""
  const round = Number(entry.refine_round)
  const head = Number.isFinite(round) && round > 0 ? `第 ${round} 次按意见改` : "按意见改"
  return `${head} · ${entry.notes?.length ?? 0} 条意见 · 模型回话 ${entry.revision_notes?.length ?? 0} 条`
}

/** 流式过程态：thinking 交给官方 Reasoning，preview 是逐场的一句话进度 */
export interface RefineStreamState {
  phase: "idle" | "refining"
  thinking: string
  previews: string[]
  notes: string[]
  error: string
  issues: string[]
}

export const IDLE_REFINE_STREAM: RefineStreamState = {
  phase: "idle",
  thinking: "",
  previews: [],
  notes: [],
  error: "",
  issues: [],
}

/** 运行说明最多留几条：新的挤掉最旧的，避免过程文案无限堆高 */
const MAX_STREAM_NOTES = 6
const MAX_STREAM_PREVIEWS = 12

function pushNote(notes: string[], message: string): string[] {
  const text = message.trim()
  if (!text || notes[notes.length - 1] === text) return notes
  return [...notes, text].slice(-MAX_STREAM_NOTES)
}

function pushPreview(previews: string[], text: string): string[] {
  const value = text.trim()
  if (!value) return previews
  return [...previews, value].slice(-MAX_STREAM_PREVIEWS)
}

function textOf(data: Record<string, unknown>, key: string): string {
  const value = data[key]
  return typeof value === "string" ? value : ""
}

function issuesOf(data: Record<string, unknown>): string[] {
  const value = data.issues
  if (!Array.isArray(value)) return []
  return value.filter((item): item is string => typeof item === "string").slice(0, 8)
}

/**
 * 精修的 SSE 事件归并（纯函数，便于单测）。
 *
 * 只吃观测通道的事件：thinking（思考增量）、preview（逐场一句话）、
 * progress（阶段说明）；log 是原始 JSON 流，不上屏。
 * done / error / cancelled 的结算由调用方按返回值处理，这里只把 error 的原因留下。
 */
export function reduceRefineStream(
  state: RefineStreamState,
  event: string,
  data: Record<string, unknown>,
): RefineStreamState {
  switch (event) {
    case "thinking": {
      const delta = textOf(data, "text")
      return delta ? { ...state, thinking: state.thinking + delta } : state
    }
    case "preview":
      return { ...state, previews: pushPreview(state.previews, textOf(data, "text")) }
    case "progress":
      return { ...state, notes: pushNote(state.notes, textOf(data, "message")) }
    case "error":
      return {
        ...state,
        error: textOf(data, "error") || "请求没有成功",
        issues: issuesOf(data),
      }
    default:
      return state
  }
}
