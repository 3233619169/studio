/**
 * 项目画幅与分辨率预设：与后端 `setProjectFormat` 的枚举一一对应
 * （`studio_core/storyboard_compiler.py` 的 VALID_RATIOS / VALID_RESOLUTIONS）。
 * 只做展示文案，合法性判定仍以后端为准。
 */
export const RATIO_OPTIONS = [
  { value: "16:9", label: "16:9 横" },
  { value: "9:16", label: "9:16 竖" },
  { value: "4:3", label: "4:3 横" },
  { value: "3:4", label: "3:4 竖" },
  { value: "1:1", label: "1:1 方" },
  { value: "21:9", label: "21:9 宽" },
] as const

export const RESOLUTION_OPTIONS = ["480p", "720p", "1080p", "4k"] as const
