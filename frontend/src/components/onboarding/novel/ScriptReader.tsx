import * as React from "react"

/**
 * 剧本行类型：按【标记】与「角色：台词」形态分块着色，
 * 让「审戏」比「读代码」轻松——场景块淡蓝、钩子块淡黄、对白缩进。
 */
export type ScriptLineKind = "heading" | "scene" | "hook" | "dialogue" | "plain"

export function classifyScriptLine(line: string): ScriptLineKind {
  const trimmed = line.trim()
  if (!trimmed) return "plain"
  if (trimmed.startsWith("##")) return "heading"
  if (trimmed.startsWith("【场景】")) return "scene"
  if (trimmed.startsWith("【集末钩子】") || trimmed.startsWith("【钩子】")) return "hook"
  // 角色名：冒号前的短行（对白）；【】开头但不是场景/钩子的按普通行渲染
  if (/^[^：【】\s]{1,12}[:：]/.test(trimmed)) return "dialogue"
  return "plain"
}

/** 剧本分块：场景为一级结构（每条【场景】开启一个 section），其余行归属当前场景 */
export type ScriptBlock =
  | { kind: "heading"; text: string }
  | { kind: "scene"; text: string; sceneNo: number }
  | { kind: "dialogue"; name: string; text: string }
  | { kind: "direction"; text: string }
  | { kind: "hook"; text: string }
  | { kind: "plain"; text: string }
  | { kind: "blank" }

export function parseScriptBlocks(text: string): ScriptBlock[] {
  const blocks: ScriptBlock[] = []
  let sceneNo = 0
  for (const line of text.split("\n")) {
    const trimmed = line.trim()
    if (!trimmed) {
      blocks.push({ kind: "blank" })
      continue
    }
    if (trimmed.startsWith("##")) {
      blocks.push({ kind: "heading", text: trimmed.replace(/^#+\s*/, "") })
      continue
    }
    if (trimmed.startsWith("【场景】")) {
      sceneNo += 1
      blocks.push({ kind: "scene", text: trimmed, sceneNo })
      continue
    }
    if (trimmed.startsWith("【集末钩子】") || trimmed.startsWith("【钩子】")) {
      blocks.push({ kind: "hook", text: trimmed })
      continue
    }
    const dialogueMatch = trimmed.match(/^([^：【】\s]{1,12})[:：]\s*(.*)$/)
    if (dialogueMatch) {
      blocks.push({
        kind: "dialogue",
        name: dialogueMatch[1],
        text: dialogueMatch[2] || trimmed,
      })
      continue
    }
    if (trimmed.startsWith("（") || trimmed.startsWith("(")) {
      blocks.push({ kind: "direction", text: trimmed })
      continue
    }
    blocks.push({ kind: "plain", text: trimmed })
  }
  return blocks
}

/**
 * 剧本正稿阅读器：按场景分块的剧本化排版——
 * 场景标题条做一级分隔，对白缩进并突出角色名，舞台指示浅灰斜体，集末钩子收尾卡。
 */
export function ScriptReader({ text }: { text: string }) {
  const blocks = React.useMemo(() => parseScriptBlocks(text), [text])
  return (
    <div className="flex min-w-0 flex-col gap-1.5 px-6 py-5">
      {blocks.map((block, index) => {
        if (block.kind === "blank") {
          return <div key={index} aria-hidden="true" className="h-1.5" />
        }
        if (block.kind === "heading") {
          return (
            <h3
              key={index}
              className="mt-4 min-w-0 break-words border-b border-border/60 pb-2 text-ui-title font-semibold tracking-tight text-foreground first:mt-0"
            >
              {block.text}
            </h3>
          )
        }
        if (block.kind === "scene") {
          return (
            <div
              key={index}
              className="mt-5 flex min-w-0 items-center gap-2 border-t border-border/50 pt-3 first:mt-0"
            >
              <span className="flex size-5 shrink-0 items-center justify-center rounded-md bg-info/15 font-mono text-ui-micro font-semibold text-info-strong">
                {block.sceneNo}
              </span>
              <span className="min-w-0 break-words text-ui-label font-semibold text-info-strong">
                {block.text}
              </span>
            </div>
          )
        }
        if (block.kind === "hook") {
          return (
            <div
              key={index}
              className="mt-4 flex items-start gap-2.5 rounded-lg border border-primary/30 bg-primary/10 px-4 py-3"
            >
              <span className="mt-1.5 size-2 shrink-0 rounded-full bg-primary animate-pulse" />
              <p className="min-w-0 break-words text-ui-label font-semibold leading-relaxed text-primary">
                {block.text}
              </p>
            </div>
          )
        }
        if (block.kind === "dialogue") {
          return (
            <p
              key={index}
              className="min-w-0 break-words pl-5 text-ui-body leading-7 text-foreground/90"
            >
              <span className="font-semibold text-foreground">{`${block.name}：`}</span>
              <span>{block.text}</span>
            </p>
          )
        }
        if (block.kind === "direction") {
          return (
            <p
              key={index}
              className="min-w-0 break-words pl-5 text-ui-label italic leading-relaxed text-muted-foreground"
            >
              {block.text}
            </p>
          )
        }
        return (
          <p
            key={index}
            className="min-w-0 break-words text-ui-body leading-7 text-foreground/85"
          >
            {block.text}
          </p>
        )
      })}
    </div>
  )
}