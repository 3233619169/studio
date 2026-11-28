/**
 * 目录筛选的纯类型与常量：目录组件、页面层与单测共用，
 * 独立成无组件模块以保证 Fast Refresh 只看到组件导出。
 */

/** 目录一级分段：全部 / 指令 / 词典 / 画风（计数只出现在分组标头，防止 252px 内四列挤断字） */
export type CatalogTab = "all" | "prompt" | "dict" | "style"

/** 指令二级业务段：style_review 合并 style+review 两类，修复旧版点「指令」漏掉 17 条的缺陷 */
export type PromptSubFilter =
  | "all"
  | "script"
  | "plan"
  | "moderation"
  | "assets"
  | "storyboard"
  | "style_review"

export const CATALOG_TABS: CatalogTab[] = ["all", "prompt", "dict", "style"]

/** catalogTab 落在 sessionStorage 里的旧值可能是 "script"/"dictionaries"，读出后统一消毒 */
export const sanitizeCatalogTab = (value: string): CatalogTab => {
  if (value === "script") return "prompt"
  if (value === "dictionaries") return "dict"
  return (CATALOG_TABS as string[]).includes(value) ? (value as CatalogTab) : "all"
}

export const PROMPT_SUB_FILTERS: Array<{ id: PromptSubFilter; label: string }> = [
  { id: "all", label: "全部" },
  { id: "script", label: "转剧本" },
  { id: "plan", label: "大纲" },
  { id: "moderation", label: "降敏" },
  { id: "assets", label: "资产" },
  { id: "storyboard", label: "分镜" },
  { id: "style_review", label: "画风与评审" },
]
