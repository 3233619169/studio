/**
 * 页面路径：我的剧目（模块）→ 剧目内的章节工作台，以及独立的指令与词典中心。
 * 章节工作台不是一级导航，只在剧目容器内部出现。
 */
export type OneClickView = "pick" | "novel" | "prompts"

/** 章节工作台的阶段页签；ChapterTablePanel 的本地 DetailTab 与此值集一致（结构兼容） */
export type NovelDetailTab = "script" | "assets" | "storyboard"

/**
 * 章节工作台的整组视图状态：chapter 为 null = 尚未进入任何章节（pick 等场景），
 * tab 为 null = 未指定。URL → App → Shell → Flow → Panel 全链路里它是同一形状的唯一载体。
 */
/** 剧本阶段内的视图：正稿 / 原著对照 / 原著（仅 tab=script 时有意义，编入 URL 的 ?view=） */
export type NovelScriptView = "script" | "compare" | "source"

export interface NovelUiState {
  chapter: number | null
  tab: NovelDetailTab | null
  scriptView: NovelScriptView | null
}

export interface StudioLocation {
  view: OneClickView
  dramaId: string | null
  chapter: number | null
  tab: NovelDetailTab | null
  scriptView?: NovelScriptView | null
}

/** 第 4 参 uiState 仅 view === "novel" 时有意义（编入 URL 的 chapter/tab），其它视图调用方不传 */
export type StudioNavigate = (
  view: OneClickView,
  dramaId: string | null,
  mode: "push" | "replace",
  uiState?: NovelUiState
) => void
