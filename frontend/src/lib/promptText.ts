/**
 * 提示词正文归一化：Markdown 代码围栏只属于 .md 文件，不属于 API / 剪贴板。
 * 后端已经统一剥一次；前端再兜一次，防止旧缓存或模型粘贴把 ```text 带进界面。
 */
export function plainPromptText(text: unknown): string {
  let raw = String(text ?? "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim()
  if (!raw) return ""
  // 只删整行围栏，保留围栏前后的正文；不假设提示词只有一个代码块。
  raw = raw.replace(/^\s*```[^\n]*\n?/gm, "")
  return raw.replace(/\n{3,}/g, "\n\n").trim()
}
