/**
 * 指令中心的纯函数层：行级 LCS Diff、沙箱变量渲染、词典 Dry-Run。
 * 不依赖 React —— 视图组件与单测共用同一份实现，避免逻辑在页面里再抄一遍。
 */

export type DiffLineStatus = "same" | "removed" | "added"

export interface DiffLine {
  text: string
  status: DiffLineStatus
}

/** 单序列 LCS：左栏取 same+removed，右栏取 same+added，两个面板共享一次计算 */
const DIFF_CELL_LIMIT = 1_000_000

export function computeLineDiff(defaultText: string, editText: string): DiffLine[] {
  const a = (defaultText ?? "").split("\n")
  const b = (editText ?? "").split("\n")
  const n = a.length
  const m = b.length

  // 超大文本的 O(n*m) LCS 表会拖垮交互：退化为同位对比，宁可粒度粗也不冻结页面
  if (n * m > DIFF_CELL_LIMIT) {
    const lines: DiffLine[] = []
    const max = Math.max(n, m)
    for (let i = 0; i < max; i += 1) {
      if (a[i] === b[i]) {
        if (a[i] !== undefined) lines.push({ text: a[i] as string, status: "same" })
      } else {
        if (a[i] !== undefined) lines.push({ text: a[i] as string, status: "removed" })
        if (b[i] !== undefined) lines.push({ text: b[i] as string, status: "added" })
      }
    }
    return lines
  }

  const dp: Uint32Array[] = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1))
  for (let i = n - 1; i >= 0; i -= 1) {
    for (let j = m - 1; j >= 0; j -= 1) {
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1])
    }
  }

  const lines: DiffLine[] = []
  let i = 0
  let j = 0
  while (i < n && j < m) {
    if (a[i] === b[j]) {
      lines.push({ text: a[i] as string, status: "same" })
      i += 1
      j += 1
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      lines.push({ text: a[i] as string, status: "removed" })
      i += 1
    } else {
      lines.push({ text: b[j] as string, status: "added" })
      j += 1
    }
  }
  while (i < n) {
    lines.push({ text: a[i] as string, status: "removed" })
    i += 1
  }
  while (j < m) {
    lines.push({ text: b[j] as string, status: "added" })
    j += 1
  }
  return lines
}

export function countDiffChanges(lines: DiffLine[]): { added: number; removed: number } {
  let added = 0
  let removed = 0
  for (const line of lines) {
    if (line.status === "added") added += 1
    else if (line.status === "removed") removed += 1
  }
  return { added, removed }
}

/** 把用户输入当字面量塞进正则（沙箱变量插槽） */
export const escapeRegExp = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")

export const estimateTokens = (text: string) => Math.round(text.length * 1.25)

export interface PreviewSegment {
  text: string
  /** injected=变量已注入高亮；missing=模板引用了该变量但值为空 */
  status: "plain" | "injected" | "missing"
}

/** 组装预览分段：变量槽按注入值切分，空值槽位标 missing 供告警高亮 */
export function renderTemplateSegments(
  template: string,
  variables: Record<string, string>,
): PreviewSegment[] {
  const keys = Object.keys(variables)
  if (!template) return []
  if (keys.length === 0) return [{ text: template, status: "plain" }]

  const segments: PreviewSegment[] = []
  const re = new RegExp(`\\{\\{\\s*(${keys.map(escapeRegExp).join("|")})\\s*\\}\\}`, "g")
  let lastIndex = 0
  let match: RegExpExecArray | null
  while ((match = re.exec(template)) !== null) {
    if (match.index > lastIndex) {
      segments.push({ text: template.slice(lastIndex, match.index), status: "plain" })
    }
    const value = variables[match[1]] ?? ""
    segments.push({ text: value, status: value ? "injected" : "missing" })
    lastIndex = match.index + match[0].length
  }
  if (lastIndex < template.length) {
    segments.push({ text: template.slice(lastIndex), status: "plain" })
  }
  return segments
}

/** 渲染整段文本（把变量槽换成注入值），供 Token 估算与完整复制 */
export function renderFullTemplate(template: string, variables: Record<string, string>): string {
  const segments = renderTemplateSegments(template, variables)
  return segments.map((seg) => seg.text).join("")
}

export interface DryRunRule {
  source: string
  target?: string
}

export interface DryRunSegment {
  text: string
  /** hit=命中规则并被替换 */
  status: "plain" | "hit"
  source?: string
  target?: string
}

/**
 * 词典规则即时试套：按 source 长度降序做单遍扫描，长词优先，
 * 命中处输出替换词并保留原始映射供 tooltip 展示。
 */
export function computeDryRunSegments(text: string, rules: DryRunRule[]): DryRunSegment[] {
  const usable = rules
    .filter((rule) => rule.source)
    .sort((x, y) => y.source.length - x.source.length)
  if (!text || usable.length === 0) {
    return text ? [{ text, status: "plain" }] : []
  }

  const segments: DryRunSegment[] = []
  let buffer = ""
  let cursor = 0
  outer: while (cursor < text.length) {
    for (const rule of usable) {
      if (text.startsWith(rule.source, cursor)) {
        if (buffer) {
          segments.push({ text: buffer, status: "plain" })
          buffer = ""
        }
        segments.push({
          text: rule.target || rule.source,
          status: "hit",
          source: rule.source,
          target: rule.target || rule.source,
        })
        cursor += rule.source.length
        continue outer
      }
    }
    buffer += text[cursor]
    cursor += 1
  }
  if (buffer) segments.push({ text: buffer, status: "plain" })
  return segments
}
