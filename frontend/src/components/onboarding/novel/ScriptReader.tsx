import * as React from "react"

import { cn } from "@/lib/utils"

/**
 * 剧本行类型：按【标记】与「角色：台词」形态分块着色，
 * 让「审戏」比「读代码」轻松——场景块淡蓝、钩子块淡金、对白缩进。
 */
export type ScriptLineKind = "heading" | "scene" | "hook" | "dialogue" | "action" | "plain"

/**
 * 台词头识别：先吞掉可选的发声方式前缀（（内心）/（画外音）），
 * 再取角色名，最后允许尾部括号标注情绪（（咬牙））。
 * 顺序很关键：旧实现在 `（内心）叶飞（咬牙）：` 上先命中「以（开头 = 舞台指示」，
 * 把整句误判成 direction；这里把 dialogue 提到 direction 之前，并显式拆出标签。
 */
const DIALOGUE_PATTERN =
  /^((?:（[^）]{1,8}）|\([^)]{1,8}\))?\s*[^：【】\s]{1,16}(?:（[^）]{1,8}）)?)\s*[:：]\s*(.*)$/

const ACTION_PREFIX = /^【动作】\s*/

const MODE_WORDS = ["心声", "内心", "画外音", "画外", "旁白", "独白"]

export function classifyScriptLine(line: string): ScriptLineKind {
  const trimmed = line.trim()
  if (!trimmed) return "plain"
  if (trimmed.startsWith("##")) return "heading"
  if (trimmed.startsWith("【场景】")) return "scene"
  if (trimmed.startsWith("【集末钩子】") || trimmed.startsWith("【钩子】")) return "hook"
  if (ACTION_PREFIX.test(trimmed)) return "action"
  // 台词优先于舞台指示：带前缀括号的「（内心）叶飞（咬牙）：」也是对白
  if (DIALOGUE_PATTERN.test(trimmed)) return "dialogue"
  return "plain"
}

/** 台词头拆分结果：发声方式、角色名、情绪标注三者分开，渲染才能各就各位 */
function splitDialogueSpeaker(raw: string): { name: string; modeTag?: string; emotionTag?: string } {
  let rest = raw.trim()
  let modeTag: string | undefined
  const leading = rest.match(/^[（(]([^）)]{1,8})[）)]\s*/)
  if (leading) {
    modeTag = leading[1].trim()
    rest = rest.slice(leading[0].length)
  }
  let emotionTag: string | undefined
  const trailing = rest.match(/[（(]([^）)]{1,8})[）)]\s*$/)
  if (trailing) {
    const tag = trailing[1].trim()
    // 尾部标签也可能是发声方式（叶飞（心声）），此时归到 mode 而不是情绪
    if (MODE_WORDS.some((word) => tag.includes(word))) {
      modeTag = modeTag ?? tag
    } else {
      emotionTag = tag
    }
    rest = rest.slice(0, trailing.index ?? rest.length).trim()
  }
  return { name: rest.trim(), modeTag, emotionTag }
}

/** 剧本分块：场景为一级结构（每条【场景】开启一个 section），其余行归属当前场景 */
export type ScriptBlock =
  | { kind: "heading"; text: string }
  | { kind: "scene"; text: string; sceneNo: number }
  | { kind: "dialogue"; name: string; text: string; modeTag?: string; emotionTag?: string }
  | { kind: "direction"; text: string }
  | { kind: "action"; text: string }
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
    if (ACTION_PREFIX.test(trimmed)) {
      blocks.push({ kind: "action", text: trimmed.replace(ACTION_PREFIX, "") })
      continue
    }
    const dialogueMatch = trimmed.match(DIALOGUE_PATTERN)
    if (dialogueMatch) {
      const speaker = splitDialogueSpeaker(dialogueMatch[1])
      blocks.push({
        kind: "dialogue",
        name: speaker.name || dialogueMatch[1].trim(),
        text: dialogueMatch[2] || "",
        modeTag: speaker.modeTag,
        emotionTag: speaker.emotionTag,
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
 * 场景标题条做一级分隔，对白缩进并突出角色名，舞台指示浅灰斜体，章末钩子收尾卡。
 *
 * `anchorable`：给每个场景块挂稳定 id（`scene-<序号>`），供「场次锚点」跳转。
 * 只在单栏正稿视图打开；对照视图两栏同时渲染 ScriptReader，开启会产生重复 id。
 *
 * 对照视图的映射联动（可选）：
 * `sceneSpans` 场景号 → 原文段落区间（映射驱动，上层从 sourceMap 算好）→
 * 场景头挂「原文 N–M 段」指示；`activeSceneNo` 受控高亮（选中/滚动跟踪的场景）；
 * `onSceneSelect` 点击场景头回调（对照视图用它把原文栏滚到对应段落）。
 */
export interface ScriptReaderProps {
  text: string
  anchorable?: boolean
  activeSceneNo?: number | null
  sceneSpans?: Map<number, { start: number; end: number }> | null
  onSceneSelect?: (sceneNo: number) => void
}

export function ScriptReader({
  text,
  anchorable = false,
  activeSceneNo = null,
  sceneSpans = null,
  onSceneSelect,
}: ScriptReaderProps) {
  const blocks = React.useMemo(() => parseScriptBlocks(text), [text])
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      {blocks.map((block, index) => {
        if (block.kind === "blank") {
          return <div key={index} aria-hidden="true" className="h-1.5" />
        }
        if (block.kind === "heading") {
          // 文档首行的「第 N 章 · …」与画布页头同义：paper 内不再重复一次章标题，
          // 只保留真正的结构小标题（如「第一场」这类 `##`）。
          if (/^第\s*\d+\s*章/.test(block.text)) {
            return null
          }
          return (
            <h3
              key={index}
              className="mt-4 min-w-0 break-words border-b border-border pb-2 text-ui-title font-semibold tracking-tight text-foreground first:mt-0"
            >
              {block.text}
            </h3>
          )
        }
        if (block.kind === "scene") {
          const active = activeSceneNo === block.sceneNo
          const span = sceneSpans?.get(block.sceneNo)
          return (
            <div
              key={index}
              id={anchorable ? `scene-${block.sceneNo}` : undefined}
              data-scene-no={anchorable ? block.sceneNo : undefined}
              data-scene-mapped={anchorable && span ? "true" : undefined}
              onClick={onSceneSelect ? () => onSceneSelect(block.sceneNo) : undefined}
              className={cn(
                "mt-5 flex min-w-0 scroll-mt-16 items-center gap-2 rounded-lg border border-border border-l-[3px] bg-card-elevated px-3.5 py-2.5 first:mt-0",
                active ? "border-l-primary bg-primary/5" : "border-l-info",
                onSceneSelect ? "cursor-pointer" : undefined,
              )}
            >
              <span className="text-ui-micro shrink-0 font-mono text-info-strong">{`#${block.sceneNo}`}</span>
              <span className="text-ui-title min-w-0 break-words font-semibold text-foreground">
                {block.text.replace(/^【场景】\s*/, "")}
              </span>
              {span ? (
                <span className="text-ui-micro ml-auto shrink-0 rounded-full bg-info/10 px-2 py-0.5 font-medium text-info-strong">
                  {`原文 ${span.start + 1}${span.end > span.start ? `–${span.end + 1}` : ""} 段`}
                </span>
              ) : null}
            </div>
          )
        }
        if (block.kind === "hook") {
          return (
            <div
              key={index}
              className="mt-3 min-w-0 break-words rounded-lg border border-border bg-card px-3.5 py-2.5 text-ui-label leading-relaxed text-body-ink"
            >
              {block.text}
            </div>
          )
        }
        if (block.kind === "action") {
          return (
            <p
              key={index}
              className="mt-1 min-w-0 break-words text-ui-body leading-[1.75] text-body-ink"
            >
              {block.text}
            </p>
          )
        }
        if (block.kind === "dialogue") {
          const annotation = [block.modeTag, block.emotionTag].filter(Boolean).join(" · ")
          return (
            <p
              key={index}
              className="min-w-0 break-words pl-4 text-ui-body leading-[1.75] text-body-ink"
            >
              <span className="text-ui-body font-semibold text-foreground">{block.name}</span>
              {annotation ? (
                <span className="text-ui-micro ml-1.5 text-muted-foreground">{annotation}</span>
              ) : null}
              <span className="text-foreground">：</span>
              <span className="text-body-ink">{block.text}</span>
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
          <p key={index} className="min-w-0 break-words text-ui-body leading-[1.75] text-body-ink">
            {block.text}
          </p>
        )
      })}
    </div>
  )
}

/**
 * 场次锚点条：把「这章有几场、每场在哪」压成一行可点的锚点。
 *
 * 为什么不做成左侧竖排目录：正文区本身只有 74ch，再切一列会把阅读宽度挤到 40 字以下；
 * 一行横向 chip 与翻页式阅读的动线一致，也不占纵向空间。点击直接滚动到对应场景块
 * （`scrollIntoView` 会连带处理 ScrollArea 视口），比全文搜索「第几场」快。
 */
export interface ScriptSceneNavProps {
  text: string
  /** 阅读进度（右侧百分比条）；0~100 */
  progress?: number
  /** 受控高亮：当前正在读的场次号（不传时按可视区域自动跟踪） */
  activeSceneNo?: number
  /**
   * 点击场次的联动回调。ratio 为该场在整章中的估算位置（0~1），
   * 对照视图用它把左栏原著大致滚到同一进度的段落。
   */
  onSceneJump?: (sceneNo: number, ratio: number) => void
}

export function ScriptSceneNav({ text, progress, activeSceneNo, onSceneJump }: ScriptSceneNavProps) {
  const scenes = React.useMemo(() => {
    const found: Array<{ sceneNo: number; label: string }> = []
    for (const block of parseScriptBlocks(text)) {
      if (block.kind !== "scene") continue
      const label = block.text.replace(/^【场景】\s*/, "").trim() || `第 ${block.sceneNo} 场`
      found.push({ sceneNo: block.sceneNo, label })
    }
    return found
  }, [text])

  // 未受控时跟踪当前视口里的场次：IntersectionObserver 只按「顶部带」判定，
  // 避免长场景在屏幕中段时把高亮跳到下一场。jsdom 没有该 API 时静默跳过。
  const [observedSceneNo, setObservedSceneNo] = React.useState<number | null>(null)
  React.useEffect(() => {
    if (activeSceneNo !== undefined || typeof IntersectionObserver === "undefined") return
    const nodes = scenes
      .map((scene) => document.getElementById(`scene-${scene.sceneNo}`))
      .filter((node): node is HTMLElement => Boolean(node))
    if (nodes.length === 0) return
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue
          const sceneNo = Number((entry.target as HTMLElement).dataset.sceneNo)
          if (Number.isFinite(sceneNo)) setObservedSceneNo(sceneNo)
        }
      },
      { rootMargin: "-12% 0px -68% 0px", threshold: 0.01 },
    )
    nodes.forEach((node) => observer.observe(node))
    return () => observer.disconnect()
  }, [scenes, activeSceneNo, text])

  if (scenes.length < 2 && progress === undefined) return null

  const currentSceneNo = activeSceneNo ?? observedSceneNo

  const jumpToScene = (sceneNo: number, index: number) => {
    setObservedSceneNo(sceneNo)
    document.getElementById(`scene-${sceneNo}`)?.scrollIntoView({
      behavior: "smooth",
      block: "start",
    })
    if (onSceneJump) {
      const ratio = scenes.length > 1 ? index / (scenes.length - 1) : 0
      onSceneJump(sceneNo, ratio)
    }
  }

  return (
    <div className="flex w-full min-w-0 items-center overflow-x-auto bg-transparent px-0">
      <div
        aria-label="场次锚点"
        className="no-scrollbar flex min-w-0 flex-1 items-center gap-1.5 overflow-x-auto py-1"
      >
        <span className="text-ui-micro shrink-0 font-medium text-muted-foreground">{`场次 ${scenes.length}`}</span>
        {scenes.map((scene, index) => {
          const active = currentSceneNo === scene.sceneNo
          return (
            <button
              key={scene.sceneNo}
              type="button"
              aria-current={active ? "true" : undefined}
              aria-pressed={active}
              onClick={() => jumpToScene(scene.sceneNo, index)}
              className={cn(
                "text-ui-micro flex h-7 max-w-40 shrink-0 cursor-pointer items-center truncate rounded-full border px-2.5 transition-colors",
                active
                  ? "border-primary bg-primary font-semibold text-primary-foreground"
                  : "border-border bg-secondary hover:bg-accent hover:text-foreground",
              )}
              title={scene.label}
            >
              {`场${scene.sceneNo} · ${scene.label}`}
            </button>
          )
        })}
      </div>
      {progress !== undefined ? (
        <div className="flex shrink-0 items-center gap-2 border-l border-border/50 px-3">
          <span className="text-ui-micro font-mono tabular-nums text-muted-foreground">{`${Math.round(progress)}%`}</span>
          <span className="h-1 w-20 overflow-hidden rounded-full bg-muted">
            {/* 进度随滚动逐帧更新：只动 transform（compositor 合成），动 width 会逐帧 reflow */}
            <span
              className="block h-full w-full origin-left rounded-full bg-primary transition-transform duration-100 ease-out"
              style={{ transform: `scaleX(${Math.max(0, Math.min(100, progress)) / 100})` }}
            />
          </span>
        </div>
      ) : null}
    </div>
  )
}
