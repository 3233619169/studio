import type { NovelScriptView } from "@/lib/studioNav/types"

/**
 * 剧本创作的默认视图：对照（左原著 / 右正稿）。
 *
 * 这是「默认」的唯一真源：路由、跨路由现场存储、面板初始钻取都从这里取，
 * 避免每个入口各写一份 "script"。用户手动切到「剧本 / 原著」后仍按现场恢复。
 */
export const DEFAULT_SCRIPT_VIEW: NovelScriptView = "compare"
