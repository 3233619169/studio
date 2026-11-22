/**
 * 画风选择器的纯计算口径（无 React、无 IO）。
 * 画风入口挂在资产侧弹窗（提取资产 / 资产管理）页头的画风卡行，
 * 「按钮文案」从这里取，避免各弹窗各写一遍。
 */

/** 未选画风时按钮上的固定文案 */
export const STYLE_PICKER_EMPTY_LABEL = "选画风"

/**
 * 画风卡行按钮的可见标签。
 * 未选 → 「选画风」；已选 → 卡名 → 锁定标签 → 卡号（逐级回退，trim 后非空才采用）。
 */
export function stylePickerLabel(
  activeCode: string,
  cardName: string | null,
  fallbackLabel: string,
): string {
  const code = activeCode.trim()
  if (code === "") return STYLE_PICKER_EMPTY_LABEL
  const name = cardName?.trim() ?? ""
  if (name !== "") return name
  const fallback = fallbackLabel.trim()
  if (fallback !== "") return fallback
  return code
}