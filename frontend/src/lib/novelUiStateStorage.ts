import type { NovelDetailTab, NovelScriptView, NovelUiState } from "@/lib/studioNav/types"
import { DEFAULT_SCRIPT_VIEW } from "@/lib/novelScriptView"

/**
 * 工作台钻取现场的跨路由快照。
 *
 * 路由层每条地址各自挂载一个 App，离开 /p/:id/novel/:chapter/:stage 去指令中心
 * 会卸载整个工作台；URL 在 prompts 上又不携带 chapter/tab。若只靠内存 state，
 * 回来时 chapter 为空就会重新落回已下线的章节列表。这里按剧目保存最后一次
 * 有效的「章 + 阶段 + 剧本视图」，由 App 在挂载时恢复。
 *
 * 只存 chapter 非空的有效现场；pick/prompts 等“未进入章节”的状态不落盘。
 */
const STORAGE_PREFIX = "novel-studio:workbench:"

/**
 * 现场记录版本。v1（无字段）时代的默认视图是「正稿」，且每次写入都会把默认值落盘；
 * 默认改成「对照」后，v1 记录里的 "script" 多半不是用户主动选择，读到时一次性迁移。
 * 迁移后的写入带 v2，此后用户手动选「正稿」就会被如实保留。
 */
const STORAGE_VERSION = 2

type StoredNovelUiState = NovelUiState & { v?: number }

const DETAIL_TABS: readonly NovelDetailTab[] = ["script", "assets", "storyboard"]
const SCRIPT_VIEWS: readonly NovelScriptView[] = ["script", "compare", "source"]

function storageKey(dramaId: string): string {
  return `${STORAGE_PREFIX}${dramaId}`
}

function isDetailTab(value: unknown): value is NovelDetailTab {
  return typeof value === "string" && (DETAIL_TABS as readonly string[]).includes(value)
}

function isScriptView(value: unknown): value is NovelScriptView {
  return typeof value === "string" && (SCRIPT_VIEWS as readonly string[]).includes(value)
}

function getStorage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage
  } catch {
    return null
  }
}

/**
 * 归一化一组钻取状态：章必须是正整数；tab 非法则退回 script；剧本视图只在
 * script 阶段有意义，其余阶段一律置空。归一化失败（没有有效章）返回 null。
 */
export function normalizeNovelUiState(state: NovelUiState | null | undefined): NovelUiState | null {
  const chapter = state?.chapter
  if (typeof chapter !== "number" || !Number.isInteger(chapter) || chapter <= 0) return null
  const tab = isDetailTab(state?.tab) ? state.tab : "script"
  const scriptView =
    tab === "script" && isScriptView(state?.scriptView)
      ? state.scriptView
      : tab === "script"
        ? DEFAULT_SCRIPT_VIEW
        : null
  return { chapter, tab, scriptView }
}

/** 读取该剧目最后一次有效的工作台现场；没有记录或记录损坏时返回 null。 */
export function readLastNovelState(dramaId: string | null | undefined): NovelUiState | null {
  if (!dramaId) return null
  const store = getStorage()
  if (!store) return null
  try {
    const raw = store.getItem(storageKey(dramaId))
    if (!raw) return null
    const stored = JSON.parse(raw) as StoredNovelUiState
    const normalized = normalizeNovelUiState(stored)
    if (!normalized) return null
    // v1 记录迁移：旧默认「正稿」是自动落盘的，升级后按新默认「对照」读一次。
    if (
      typeof stored?.v !== "number" &&
      normalized.tab === "script" &&
      normalized.scriptView === "script"
    ) {
      const migrated: NovelUiState = { ...normalized, scriptView: DEFAULT_SCRIPT_VIEW }
      writeLastNovelState(dramaId, migrated)
      return migrated
    }
    return normalized
  } catch {
    return null
  }
}

/** 保存该剧目的工作台现场；chapter 为空（列表/未进入剧目）时不写入。 */
export function writeLastNovelState(
  dramaId: string | null | undefined,
  state: NovelUiState | null | undefined
): void {
  if (!dramaId) return
  const normalized = normalizeNovelUiState(state)
  const store = getStorage()
  if (!normalized || !store) return
  try {
    store.setItem(storageKey(dramaId), JSON.stringify({ ...normalized, v: STORAGE_VERSION }))
  } catch {
    // localStorage 满或被禁用时静默降级：本次仍可依靠内存 state 工作。
  }
}

/** 该剧目没有历史现场时的默认入口：第 1 章 · 剧本创作（对照视图）。 */
export function defaultNovelUiState(): NovelUiState {
  return { chapter: 1, tab: "script", scriptView: DEFAULT_SCRIPT_VIEW }
}

/** 恢复该剧目的工作台现场；没有记录时落到默认的第 1 章剧本页。 */
export function resolveNovelUiState(dramaId: string | null | undefined): NovelUiState {
  return readLastNovelState(dramaId) ?? defaultNovelUiState()
}
