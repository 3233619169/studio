import * as React from "react"
import { TooltipHint } from "@/components/common/TooltipHint"
import { Message, MessageContent } from "@/components/ui/message"
import { Bubble, BubbleContent } from "@/components/ui/bubble"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import type { ChapterItem } from "@/types"
import type { FlowMessage, FlowRequestState, ScriptOutputMode } from "@/lib/novelFlow/types"
import { FLOW_SKILLS } from "@/lib/novelFlow/shared"
import { Check, Copy, Film, Images, Sparkles, RotateCcw } from "lucide-react"
import {
  ChainOfThought,
  ChainOfThoughtStep,
  type ChainOfThoughtStatus,
} from "@/components/ai-elements/chain-of-thought"
import { cn } from "@/lib/utils"

export interface LiveDramaAssetItem {
  name: string
  core?: string
  kind?: string
  role?: string
  code?: string
  category?: string
  desc?: string
  master_prompt?: string
  four_panel_prompt?: string
  appearance_lock?: string
  has_prompt?: boolean
  voice?: string
  traits?: Array<{ label_cn: string; category?: string; requires_full_body?: boolean }>
  marks?: Array<{ label: string }>
}

export interface ChapterScriptLiveCanvasProps {
  chapter: ChapterItem
  streamMessages?: readonly FlowMessage[]
  streamRequest?: FlowRequestState
  streamingActive?: boolean
  isChapterRunning?: boolean

  isAssetExtract?: boolean
  isStoryboard?: boolean
  /** 剧本输出模式（C-STREAM@1）：tool=正文无逐字流，正文区「创作中…」占位、完成后整块渲染；缺省按 text（现状零变化） */
  scriptOutputMode?: ScriptOutputMode
  existingAssets?: Array<LiveDramaAssetItem | { name: string; kind?: string; role?: string }>
  existingShots?: readonly string[]
  onSwitchToScript?: () => void
  onOpenAssetManage?: () => void
  onStartStoryboard?: (ep: number) => void
  /** 写剧本失败消息（kind="error"）行内的一键重试回调；缺省不渲染按钮 */
  onRetryScript?: () => void
}

export interface LiveDramaScenePlan {
  name: string
  function?: string
  objective?: string
}

export interface LiveDramaReasoningState {
  isAssetExtract: boolean
  isStoryboard: boolean
  summary: string
  promise: string
  protagonistGoal: string
  antagonistPressure: string
  turn: string
  hookQuestion: string
  hook: string
  characters: Array<{
    name: string
    role?: string
    has_prompt?: boolean
    master_prompt?: string
    four_panel_prompt?: string
    appearance_lock?: string
    voice?: string
    traits?: Array<{ label_cn: string; category?: string; requires_full_body?: boolean }>
    marks?: Array<{ label: string }>
  }>
  sceneNames: string[]
  scenePlans: LiveDramaScenePlan[]
  sceneParts: string[]
  props: string[]
  shots: string[]
  latestProgress: string
  assetItems: LiveDramaAssetItem[]
  promptPhaseActive: boolean
  promptProgressText: string
}

/**
 * 实时解析大模型结构化剧作推演流：
 * 将大模型生成的真实思考过程（summary 剧情提炼、chapter_intent 戏剧设计、hook 黄金卡点、场次规划）
 * 实时解析大模型结构化剧作推演流，抽出生图、分镜与剧本可用的结果字段，供平铺产出卡片展示。
 */
function extractLiveDramaState(
  streamMessages: readonly FlowMessage[],
  isAssetExtractProp?: boolean,
  existingAssets?: Array<{ name: string; kind?: string; role?: string }>,
  isStoryboardProp?: boolean,
  existingShots?: readonly string[],
): LiveDramaReasoningState {
  // 1. 最新进度文案（如「正在请求模型…」「模型已开始返回…」）
  const progressMsgs = streamMessages.filter((m) => m.kind === "progress")
  const latestProgress = progressMsgs[progressMsgs.length - 1]?.text || ""

  // 2. 结构化场景预览 (由后端 script_scene_preview 产生的场景标记卡片)
  const sceneParts = streamMessages
    .filter((m) => m.kind === "text" && m.scene)
    .map((m) => m.text.trim())
    .filter(Boolean)

  // 3. 原始流式 JSON
  const rawJson = streamMessages
    .filter((m) => m.kind === "text" && !m.scene)
    .map((m) => m.text)
    .join("")

  const isStoryboard = Boolean(
    isStoryboardProp ??
      (streamMessages.some((m) => m.skill?.id === "storyboard") ||
        (existingShots && existingShots.length > 0)),
  )

  const isAssetExtract = Boolean(
    !isStoryboard &&
      (isAssetExtractProp ??
        (streamMessages.some((m) => m.skill?.id === "assets") ||
          (rawJson.includes('"props"') && rawJson.includes('"characters"')) ||
          rawJson.includes("资产清单") ||
          rawJson.includes("## 道具") ||
          rawJson.includes("## 场景"))),
  )

  // 提取镜头摘要列表（针对分镜生成）
  const shots: string[] = []
  if (existingShots && existingShots.length > 0) {
    shots.push(...existingShots)
  }
  const previewShots = streamMessages
    .filter((m) => m.skill?.id === "storyboard" && m.kind === "text")
    .map((m) => m.text.trim())
    .filter(Boolean)
  for (const s of previewShots) {
    if (!shots.includes(s)) shots.push(s)
  }

  const extractField = (key: string): string => {
    const regex = new RegExp(`"${key}"\\s*:\\s*"((?:[^"\\\\]|\\\\.)*)"?`)
    const match = regex.exec(rawJson)
    if (!match) return ""
    return match[1].replace(/\\n/g, "\n").replace(/\\"/g, '"').trim()
  }

  const summary = extractField("summary")
  const promise = extractField("promise")
  const protagonistGoal = extractField("protagonist_goal")
  const antagonistPressure = extractField("antagonist_pressure")
  const turn = extractField("turn")
  const hookQuestion = extractField("hook_question") || extractField("question")
  const hookTrigger = extractField("trigger")
  const rawHook = extractField("hook")
  const hook = hookQuestion || hookTrigger || rawHook

  // 提取道具名单
  const props: string[] = []
  const propsMatch = /"props"\s*:\s*\[([\s\S]*?)(\]|$)/.exec(rawJson)
  if (propsMatch) {
    const propRegex = /"name"\s*:\s*"([^"]+)"/g
    let pm = propRegex.exec(propsMatch[1])
    while (pm !== null) {
      if (pm[1] && !props.includes(pm[1])) {
        props.push(pm[1])
      }
      pm = propRegex.exec(propsMatch[1])
    }
  }

  // 提取角色小传名单（兼容资产提取与剧本提取）
  const characters: Array<{
    name: string
    role?: string
    has_prompt?: boolean
    master_prompt?: string
    four_panel_prompt?: string
    appearance_lock?: string
    voice?: string
    traits?: Array<{ label_cn: string; category?: string; requires_full_body?: boolean }>
    marks?: Array<{ label: string }>
  }> = []
  type LiveCharacter = (typeof characters)[number]
  const asRecord = (value: unknown): Record<string, unknown> | null =>
    value !== null && typeof value === "object" && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : null
  const textOf = (value: unknown): string => (typeof value === "string" ? value.trim() : "")
  const characterFromValue = (value: unknown): LiveCharacter | null => {
    const row = asRecord(value)
    if (!row) return null
    const name = textOf(row.name)
    if (!name) return null
    const traits = Array.isArray(row.traits)
      ? row.traits.flatMap((item) => {
          const trait = asRecord(item)
          const label = textOf(trait?.label_cn)
          if (!trait || !label) return []
          return [{
            label_cn: label,
            category: textOf(trait.category),
            requires_full_body: trait.requires_full_body === true,
          }]
        })
      : []
    const marks = Array.isArray(row.marks)
      ? row.marks.flatMap((item) => {
          const mark = asRecord(item)
          const label = textOf(mark?.label)
          return mark && label ? [{ label }] : []
        })
      : []
    return {
      name,
      role: textOf(row.role_tag) || textOf(row.role),
      voice: textOf(row.voice),
      traits,
      marks,
      has_prompt: row.has_prompt === true,
      master_prompt: textOf(row.master_prompt),
      four_panel_prompt: textOf(row.four_panel_prompt),
      appearance_lock: textOf(row.appearance_lock),
    }
  }
  const characterFromFragment = (fragment: string): LiveCharacter | null => {
    const nameMatch = /"name"\s*:\s*"([^"]+)"/.exec(fragment)
    if (!nameMatch) return null
    const role = /"(?:role_tag|role)"\s*:\s*"([^"]*)"/.exec(fragment)?.[1] || ""
    const voice = /"voice"\s*:\s*"([^"]*)"/.exec(fragment)?.[1] || ""
    const traits: NonNullable<LiveCharacter["traits"]> = []
    const traitsMatch = /"traits"\s*:\s*\[([\s\S]*?)(?:\]|$)/.exec(fragment)
    if (traitsMatch) {
      const traitRegex = /\{[^{}]*\}/g
      let traitMatch = traitRegex.exec(traitsMatch[1])
      while (traitMatch !== null) {
        try {
          const parsed = characterFromValue({ name: nameMatch[1], traits: [JSON.parse(traitMatch[0])] })
          if (parsed?.traits?.[0]) traits.push(parsed.traits[0])
        } catch {
          const label = /"label_cn"\s*:\s*"([^"]+)"/.exec(traitMatch[0])?.[1]
          if (label) traits.push({ label_cn: label })
        }
        traitMatch = traitRegex.exec(traitsMatch[1])
      }
    }
    const marks: NonNullable<LiveCharacter["marks"]> = []
    const marksMatch = /"marks"\s*:\s*\[([\s\S]*?)(?:\]|$)/.exec(fragment)
    if (marksMatch) {
      const markRegex = /\{[^{}]*\}/g
      let markMatch = markRegex.exec(marksMatch[1])
      while (markMatch !== null) {
        try {
          const parsed = characterFromValue({ name: nameMatch[1], marks: [JSON.parse(markMatch[0])] })
          if (parsed?.marks?.[0]) marks.push(parsed.marks[0])
        } catch {
          const label = /"label"\s*:\s*"([^"]+)"/.exec(markMatch[0])?.[1]
          if (label) marks.push({ label })
        }
        markMatch = markRegex.exec(marksMatch[1])
      }
    }
    return { name: nameMatch[1], role, voice, traits, marks }
  }

  let parsedRoot: unknown = null
  try {
    parsedRoot = JSON.parse(rawJson)
  } catch {
    parsedRoot = null
  }
  const parsedCharacters = asRecord(parsedRoot)?.characters
  if (Array.isArray(parsedCharacters)) {
    for (const value of parsedCharacters) {
      const character = characterFromValue(value)
      if (character && !characters.some((item) => item.name === character.name)) characters.push(character)
    }
  }

  const charsMatch = /"characters"\s*:\s*\[([\s\S]*?)(\]|$)/.exec(rawJson)
  if (characters.length === 0 && charsMatch) {
    const starts = Array.from(charsMatch[1].matchAll(/"name"\s*:\s*"([^"]+)"/g))
    for (let index = 0; index < starts.length; index += 1) {
      const start = starts[index].index ?? 0
      const end = starts[index + 1]?.index ?? charsMatch[1].length
      const character = characterFromFragment(charsMatch[1].slice(start, end))
      if (character && !characters.some((item) => item.name === character.name)) characters.push(character)
    }
  } else if (characters.length === 0) {
    const charRegex = /"name"\s*:\s*"([^"]+)"\s*,\s*"(?:role_tag|role)"\s*:\s*"([^"]*)"/g
    let match: RegExpExecArray | null
    while ((match = charRegex.exec(rawJson)) !== null) {
      const name = match[1]
      const role = match[2]
      if (name && !characters.some((item) => item.name === name)) {
        characters.push({ name, role })
      }
    }
  }

  // 提取规划中的场景列表与功能/目标
  const sceneNames: string[] = []
  const scenePlans: LiveDramaScenePlan[] = []
  const scenesMatch = /"scenes"\s*:\s*\[([\s\S]*?)(\]|$)/.exec(rawJson)
  if (scenesMatch) {
    const sceneRegex =
      /"name"\s*:\s*"([^"]+)"(?:[\s\S]*?"function"\s*:\s*"([^"]+)")?(?:[\s\S]*?"objective"\s*:\s*"([^"]+)")?/g
    let sm = sceneRegex.exec(scenesMatch[1])
    while (sm !== null) {
      const sName = sm[1]
      const sFn = sm[2] || ""
      const sObj = sm[3] || ""
      if (sName) {
        if (!sceneNames.includes(sName)) {
          sceneNames.push(sName)
        }
        if (!scenePlans.some((p) => p.name === sName && p.function === sFn)) {
          scenePlans.push({ name: sName, function: sFn, objective: sObj })
        }
      }
      sm = sceneRegex.exec(scenesMatch[1])
    }
  }

  // 兼容 Markdown 格式列表输出（当模型返回 Markdown 文本时）
  if (characters.length === 0 && props.length === 0 && sceneNames.length === 0) {
    let currentSection: "characters" | "scenes" | "props" | null = null
    for (const rawLine of rawJson.split("\n")) {
      const line = rawLine.trim()
      if (!line) continue
      if (line.includes("人物") || line.includes("角色")) {
        currentSection = "characters"
        continue
      }
      if (line.includes("场景")) {
        currentSection = "scenes"
        continue
      }
      if (line.includes("道具")) {
        currentSection = "props"
        continue
      }
      if (line.includes("忽略") || line.includes("说明") || line.includes("候选")) {
        currentSection = null
        continue
      }
      const mItem =
        /^-\s*\*\*([^\*]+)\*\*/.exec(line) ||
        /^\d+[\.、]\s*\*\*([^\*]+)\*\*/.exec(line) ||
        /^-\s*([^\s（\(]+)/.exec(line)
      if (mItem && currentSection) {
        const item = mItem[1].replace(/（[^）]+）|\([^\)]+\)/g, "").trim()
        if (item && !["人物", "角色", "场景", "道具", "忽略", "无"].includes(item)) {
          if (currentSection === "characters") {
            if (!characters.some((c) => c.name === item)) characters.push({ name: item })
          } else if (currentSection === "scenes") {
            if (!sceneNames.includes(item)) sceneNames.push(item)
          } else if (currentSection === "props") {
            if (!props.includes(item)) props.push(item)
          }
        }
      }
    }
  }

  // 4. 从已落盘台账 / 既有资产列表补齐（当模型通过缓存返回或已落盘时）
  const assetItems: LiveDramaAssetItem[] = []
  if (existingAssets && existingAssets.length > 0) {
    for (const rawIt of existingAssets) {
      if (!rawIt || !rawIt.name) continue
      const it = rawIt as LiveDramaAssetItem
      assetItems.push(it)
      if (
        it.kind === "character" ||
        (!it.kind && !props.includes(it.name) && !sceneNames.includes(it.name))
      ) {
        const existing = characters.find((c) => c.name === it.name)
        if (!existing) {
          characters.push({
            name: it.name,
            role: it.role,
            has_prompt: it.has_prompt ?? Boolean(it.master_prompt),
            master_prompt: it.master_prompt,
            four_panel_prompt: it.four_panel_prompt,
            appearance_lock: it.appearance_lock,
            voice: it.voice,
            traits: it.traits,
            marks: it.marks,
          })
        } else {
          existing.has_prompt = it.has_prompt ?? Boolean(it.master_prompt)
          existing.master_prompt = it.master_prompt
          existing.four_panel_prompt = it.four_panel_prompt
          existing.appearance_lock = it.appearance_lock || existing.appearance_lock
          existing.voice = it.voice || existing.voice
          existing.traits = it.traits?.length ? it.traits : existing.traits
          existing.marks = it.marks?.length ? it.marks : existing.marks
        }
      } else if (it.kind === "scene") {
        if (!sceneNames.includes(it.name)) sceneNames.push(it.name)
      } else if (it.kind === "prop") {
        if (!props.includes(it.name)) props.push(it.name)
      }
    }
  }

  // 补全已从 JSON 解析的角色提示词状态
  for (const c of characters) {
    if (!c.master_prompt) {
      const match = assetItems.find((it) => it.name === c.name)
      if (match) {
        c.has_prompt = match.has_prompt ?? Boolean(match.master_prompt)
        c.master_prompt = match.master_prompt
        c.four_panel_prompt = match.four_panel_prompt
        c.appearance_lock = match.appearance_lock || c.appearance_lock
        c.voice = match.voice || c.voice
        c.traits = match.traits?.length ? match.traits : c.traits
        c.marks = match.marks?.length ? match.marks : c.marks
      }
    }
  }

  const promptProgressMsgs = streamMessages.filter(
    (m) => m.phase === "prompt" || (m.kind === "progress" && m.text.includes("提示词")),
  )
  const promptProgressText =
    promptProgressMsgs[promptProgressMsgs.length - 1]?.text || ""
  const promptPhaseActive = promptProgressMsgs.length > 0

  return {
    isAssetExtract,
    isStoryboard,
    summary,
    promise,
    protagonistGoal,
    antagonistPressure,
    turn,
    hookQuestion,
    hook,
    characters,
    sceneNames,
    scenePlans,
    sceneParts,
    props,
    shots,
    latestProgress,
    assetItems,
    promptPhaseActive,
    promptProgressText,
  }
}

/**
 * 真实过程文案 → 稳定步骤名（名词短语，进行时/完成时都能用）。
 * 只做展示归一，不参与状态判定；匹配不上就退回原文（去掉「正在」与句末标点）。
 */
const LIVE_STEP_RULES: ReadonlyArray<{ pattern: RegExp; label: string }> = [
  { pattern: /按章节排队|原文交给写作模型|剧本交给分镜模型|读取本[章集]/, label: "读取本章原著" },
  { pattern: /模型正在思考/, label: "推演剧情与冲突" },
  { pattern: /模型正在往下写|撰写正文/, label: "撰写正文" },
  { pattern: /检查剧本|校验原文|核对每一[章集]|检查每一镜/, label: "校验原文覆盖" },
]

function stepLabelFor(text: string): string {
  // 1. 先清洗章节前缀（画布已处于本章视图，步骤名无需冗余携带「第 X 章·」）
  const clean = text
    .replace(/^第\s*\d+\s*章(?:[（(]\d+\/\d+[）)])?·\s*/, "")
    .trim()

  for (const rule of LIVE_STEP_RULES) {
    if (rule.pattern.test(clean) || rule.pattern.test(text)) return rule.label
  }
  return clean.replace(/^正在/, "").replace(/[…。！？]+$/, "").trim()
}

/**
 * 思考推演流展示视窗（行业最佳实践）：
 * 1. 完整展示：不切片、不截断，完整保留模型的推理推演过程；
 * 2. 独立滚动：固定视口高度（max-h-72）配合 overflow-y-auto，支持自由滚动查看；
 * 3. 智能吸底：流式推进中自动滚动到底部跟随打字机输出；用户手动向上回看时自动暂停吸底，回到底部时恢复；
 * 4. 状态动效：流式输出带呼吸光标；首字未达前带探索提示。
 */
function LiveThinkingLog({
  text,
  isStreaming,
  fallbackText = "模型深度思考推演中…",
}: {
  text: string
  isStreaming?: boolean
  fallbackText?: string
}) {
  const scrollRef = React.useRef<HTMLDivElement>(null)
  const isAutoScrollLockedRef = React.useRef(true)

  const handleScroll = React.useCallback(() => {
    const el = scrollRef.current
    if (!el) return
    const isNearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 36
    isAutoScrollLockedRef.current = isNearBottom
  }, [])

  React.useEffect(() => {
    if (isStreaming && isAutoScrollLockedRef.current && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight
    }
  }, [text, isStreaming])

  if (!text && !isStreaming) return null

  return (
    <div className="mt-2 w-full">
      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="max-h-72 w-full overflow-y-auto overscroll-contain rounded-md border border-border/50 bg-background/50 p-3 font-mono text-ui-micro leading-relaxed text-muted-foreground select-text"
      >
        {text ? (
          <div className="whitespace-pre-wrap break-words">
            {text}
            {isStreaming && (
              <span
                aria-hidden="true"
                className="inline-block h-3.5 w-1.5 translate-y-0.5 bg-primary/70 animate-pulse ml-0.5 align-baseline"
              />
            )}
          </div>
        ) : isStreaming ? (
          <div className="flex items-center gap-2 py-1 text-muted-foreground animate-pulse select-none">
            <Sparkles className="size-3.5 text-primary/70 shrink-0" />
            <span>{fallbackText}</span>
          </div>
        ) : null}
      </div>
    </div>
  )
}

/**
 * 产出卡片：只陈述结果，不再伪装成「第 x/y 步」的推理进度
 */
function ResultCard({
  title,
  meta,
  children,
}: {
  title: React.ReactNode
  meta?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <section className="rounded-lg border border-border/60 bg-muted/15">
      <div className="flex items-center justify-between gap-2 border-b border-border/50 px-3 py-2">
        <h3 className="text-ui-label font-semibold text-foreground">{title}</h3>
        {meta ? (
          <span className="font-mono text-ui-micro text-muted-foreground">{meta}</span>
        ) : null}
      </div>
      <div className="space-y-2 p-3">{children}</div>
    </section>
  )
}

/** 一行「标签 + 正文」；正文为空时整行不渲染 */
function ResultRow({ label, text }: { label: string; text?: string }) {
  if (!text) return null
  return (
    <div className="text-ui-label leading-relaxed text-foreground">
      <span className="font-semibold">{label}</span>
      <span className="ml-1">{text}</span>
    </div>
  )
}

function CopyThinkingButton({
  text,
  label = "复制思考",
  showCount = false,
}: {
  text: string
  label?: string
  showCount?: boolean
}) {
  const [copied, setCopied] = React.useState(false)
  const resetTimerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null)

  React.useEffect(() => {
    return () => {
      if (resetTimerRef.current) clearTimeout(resetTimerRef.current)
    }
  }, [])

  const handleCopy = React.useCallback(
    async (e: React.MouseEvent) => {
      e.stopPropagation()
      try {
        await navigator.clipboard.writeText(text)
        setCopied(true)
        if (resetTimerRef.current) clearTimeout(resetTimerRef.current)
        resetTimerRef.current = setTimeout(() => setCopied(false), 2000)
      } catch {
        // 非安全上下文下剪贴板不可用：不谎报「已复制」
      }
    },
    [text],
  )

  if (!text) return null

  return (
    <div className="inline-flex items-center gap-2 shrink-0">
      {showCount && (
        <span className="font-mono text-ui-micro text-muted-foreground select-none">
          {text.length.toLocaleString()} 字
        </span>
      )}
      <TooltipHint hint={`复制${label.replace(/^复制/, "") || "内容"}`}>
        <button
          type="button"
          onClick={handleCopy}
          className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-ui-micro font-sans text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors ml-auto cursor-pointer"
        >
          {copied ? (
            <>
              <Check className="size-3 text-success-strong" />
              <span className="text-success-strong font-medium">已复制</span>
            </>
          ) : (
            <>
              <Copy className="size-3" />
              <span>{label}</span>
            </>
          )}
        </button>
      </TooltipHint>
    </div>
  )
}

export function ChapterScriptLiveCanvas({
  chapter,
  streamMessages = [],
  streamRequest,
  streamingActive = false,
  isChapterRunning = false,

  isAssetExtract: propIsAssetExtract,
  isStoryboard: propIsStoryboard,
  existingAssets,
  existingShots,
  scriptOutputMode = "text",
  onSwitchToScript,
  onOpenAssetManage,
  onStartStoryboard: _onStartStoryboard,
  onRetryScript,
}: ChapterScriptLiveCanvasProps) {
  const scriptScrollEndRef = React.useRef<HTMLDivElement | null>(null)

  const num = chapter.chapter ?? chapter.num

  // 先按章切一刀：模式推断与内容呈现都只看本章，别章的消息不能改写本章画布的形态
  const chapterMessages = React.useMemo(
    () => streamMessages.filter((message) => (message.chapter ?? num) === num),
    [streamMessages, num],
  )

  // 再判本章画布是哪条流：显式 prop 优先；缺省时写剧本优先，只有本章确实没有正文流才认资产/分镜。
  // 三条真实调用路径都显式传了 isAssetExtract / isStoryboard，这里只是兜底，不能反客为主。
  const modeIsStoryboard = Boolean(
    propIsStoryboard ??
      (chapterMessages.some((message) => message.skill.id === "storyboard") ||
        (existingShots && existingShots.length > 0)),
  )
  const modeIsAssetExtract = Boolean(
    !modeIsStoryboard &&
      (propIsAssetExtract ??
        (chapterMessages.some((message) => message.skill.id === "assets") &&
          !chapterMessages.some((message) => message.skill.id === "writer"))),
  )

  // 画布只呈现「本章 + 本技能」这一条流：不把别的章、别的技能的思考拼进来
  const scopeSkillId = modeIsStoryboard ? "storyboard" : modeIsAssetExtract ? "assets" : "writer"
  const scopedMessages = React.useMemo(() => {
    return chapterMessages.filter((message) => message.skill.id === scopeSkillId)
  }, [chapterMessages, scopeSkillId])

  // 流式失败收尾消息（kind="error"，只认本章本技能）：失败必须如实显示，不洗白（C-PERSISTED-BASELINE@1）。
  // 「重试本章剧本」按钮只挂在写剧本失败上——资产/分镜失败不挂写剧本重试（R3）。
  const errorMessages = React.useMemo(
    () => scopedMessages.filter((message) => message.kind === "error"),
    [scopedMessages],
  )

  // 一次请求只有一条连续思考流：只取本章本技能最后一段思考，多轮历史不拼成一条
  const lastReasoningMessage = React.useMemo(
    () => scopedMessages.filter((message) => message.kind === "thinking").at(-1),
    [scopedMessages],
  )
  const reasoningText = lastReasoningMessage?.text.trim() ?? ""

  // 官方口径：最后一条「内容型」消息仍是 thinking，才算思考还在流。
  // 但过程区不因正文到达而结束：正文阶段本身就是「撰写正文」这一步，仍在跑。
  // 过程区是否仍在跑：必须同时满足「有请求在跑」+「全流最后一条消息就是本章本技能」。
  // 否则批量连写时，看第 2 章的画布会被第 5 章的流点亮，显示成「正在思考」。
  const lastStreamMessage = streamMessages.at(-1)
  const lastScopedMessage = scopedMessages.at(-1)
  const traceRunning = Boolean(
    streamingActive &&
      (isChapterRunning === true ||
        (lastStreamMessage &&
          lastStreamMessage.skill.id === scopeSkillId &&
          (lastStreamMessage.chapter ?? num) === num) ||
        (modeIsAssetExtract &&
          lastScopedMessage &&
          lastScopedMessage.kind === "progress" &&
          !lastScopedMessage.text.includes("完成"))),
  )

  // C-STREAM@1：tool 模式下后端不把模型 JSON 参数增量转发为 text 事件，正文没有逐字流。
  // 思考块流式与自动滚动沿用既有实现（thinking 事件照旧），正文区只给「创作中…」占位，
  // 完成后正稿经既有落库刷新链路整块渲染（ScriptReader）。分镜 / 资产画布不受 mode 影响。
  const scriptToolPending = scriptOutputMode === "tool" && !modeIsStoryboard && !modeIsAssetExtract

  // 后端真实过程信号：progress 是「模型正在思考 / 正在往下写 / 正在校验」这类真实阶段，
  // 不是从半截 JSON 猜出来的步骤。没有 progress 就不显示步骤，绝不编 x/y。
  const progressMessages = React.useMemo(
    () =>
      scopedMessages.filter(
        (message) => message.kind === "progress" && message.text.trim() !== "",
      ),
    [scopedMessages],
  )

  const liveSteps = React.useMemo(() => {
    const seen = new Set<string>()
    const steps: Array<{ id: string; label: string }> = []
    for (const message of progressMessages) {
      const label = stepLabelFor(message.text)
      if (!label || seen.has(label)) continue
      seen.add(label)
      steps.push({ id: `step-${message.seq}`, label })
    }
    // 只保留最近 6 条：历史阶段不该把当前阶段挤出摘要行
    const recent = steps.slice(-6)
    return recent.map((step, index) => ({
      ...step,
      // 官方口径：running | error | undefined（完成态不带 status）
      status:
        traceRunning && index === recent.length - 1
          ? ("running" as const)
          : undefined,
    }))
  }, [progressMessages, traceRunning])

  const currentStepLabel = liveSteps.at(-1)?.label ?? ""
  const hasTrace = Boolean(reasoningText) || liveSteps.length > 0

  // 摘要行只放「最新一句」：让用户不展开也知道模型此刻在想什么
  const reasoningTail = React.useMemo(() => {
    if (!reasoningText) return ""
    const flat = reasoningText.replace(/\s+/g, " ").trim()
    const cut = Math.max(
      flat.lastIndexOf("。"),
      flat.lastIndexOf("！"),
      flat.lastIndexOf("？"),
      flat.lastIndexOf("；"),
    )
    const clause = flat.slice(cut + 1).trim() || flat
    return clause.length > 48 ? `…${clause.slice(-48)}` : clause
  }, [reasoningText])

  // 从流式数据中提取真实的 AI 思考推理状态与短剧正稿（只读本章本技能）
  const {
    isAssetExtract,
    isStoryboard,
    summary,
    promise,
    protagonistGoal,
    antagonistPressure,
    turn,
    hookQuestion,
    characters,
    sceneNames,
    scenePlans,
    props,
    shots,
    assetItems,
    promptProgressText,
  } = React.useMemo(() => {
    return extractLiveDramaState(
      scopedMessages,
      propIsAssetExtract,
      existingAssets,
      propIsStoryboard,
      existingShots,
    )
  }, [scopedMessages, propIsAssetExtract, existingAssets, propIsStoryboard, existingShots])

  const totalAssetsCount = characters.length + (sceneNames.length || scenePlans.length) + props.length
  // 真实统计具备提示词的资产总数，绝无虚假兜底
  const compiledPromptsCount = React.useMemo(() => {
    let count = 0
    characters.forEach((c) => {
      const matched = assetItems.find((a) => a.name === c.name || a.core === c.name)
      if (c.has_prompt || c.master_prompt || matched?.has_prompt || matched?.master_prompt) {
        count += 1
      }
    })
    const scenes = sceneNames.length > 0 ? sceneNames : scenePlans.map((s) => s.name)
    scenes.forEach((s) => {
      const matched = assetItems.find((a) => a.name === s || a.core === s)
      if (matched?.has_prompt || matched?.master_prompt) {
        count += 1
      }
    })
    props.forEach((p) => {
      const matched = assetItems.find((a) => a.name === p || a.core === p)
      if (matched?.has_prompt || matched?.master_prompt) {
        count += 1
      }
    })
    return count
  }, [characters, sceneNames, scenePlans, props, assetItems])

  const hasPromptsReady = totalAssetsCount > 0 && compiledPromptsCount === totalAssetsCount

  // 开合交给官方 `open ?? running`（ChainOfThought 内部）：跟随运行态，用户点过即归用户。
  // 官方口径：耗时由服务端随请求状态下发（elapsedMs），前端不再自记秒表；
  // 后端将来补 reasoning_ms 专用口径时换数据源即可。
  const reasoningDurationSeconds =
    streamRequest?.elapsedMs && streamRequest.elapsedMs > 0
      ? Math.round(streamRequest.elapsedMs / 1000)
      : undefined

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col bg-card">

      {/* 核心工作区：单层全局顶级平滑滚动，绝无嵌套 overflow-hidden，彻底消除滚动条冲突与高度跳动 */}
      <div className="min-h-0 flex-1 overflow-y-auto bg-card">
        <div className="mx-auto max-w-3xl flex flex-col gap-6 p-6">
          {/* 用户请求气泡（基于 shadcn/ui Message 与 Bubble 原语，纯中性浅灰底，杜绝灰蓝偏色） */}
          <Message align="end">
            <MessageContent>
              <Bubble
                align="end"
                variant="muted"
                className="bg-muted/40 border-border/60 text-foreground shadow-none"
              >
                <BubbleContent className="text-ui-body">
                  {isStoryboard
                    ? `拆解规划第 ${num} 章中文分镜卡（景别运镜、逐镜画面与对白 · 自动编译双语出片提示词）`
                    : isAssetExtract
                      ? `提炼第 ${num} 章核心资产清单并同步生成高保真生图提示词（人物外貌服制锚定、空间环境置景、关键道具特写 · 母图 Prompt 与四格三视图自动编译）`
                      : `以此章原著转写第 ${num} 章剧本（原著第 ${chapter.num} 章 · ${chapter.chars.toLocaleString()} 字 · 逐字保留原文）`}
                </BubbleContent>
              </Bubble>
            </MessageContent>
          </Message>

          {/* Assistant 回复：官方 AI Elements Chain of Thought（单一连续思考流）+ 平铺产出 */}
          <Message align="start">
            <MessageContent className="w-full gap-4">
              {/* 官方 pattern：一行摘要（当前真实阶段 + 最新一句思考）+ 可展开的真实步骤。
                  开合走 `open ?? running`：流式期间展开，用户不展开也能看到在做什么 */}
              {hasTrace || traceRunning ? (
                <ChainOfThought
                  running={traceRunning}
                  title={
                    traceRunning
                      ? currentStepLabel
                        ? currentStepLabel.startsWith("正在")
                          ? currentStepLabel
                          : `正在${currentStepLabel}`
                        : "正在思考"
                      : liveSteps.length > 1
                        ? `已完成 ${liveSteps.length} 步`
                        : "思考完成"
                  }
                  description={traceRunning ? reasoningTail : undefined}
                  duration={traceRunning ? undefined : reasoningDurationSeconds}
                  action={<CopyThinkingButton text={reasoningText} label="复制思考" showCount />}
                >
                  {liveSteps.length > 1
                    ? liveSteps.map((step) => (
                        <ChainOfThoughtStep key={step.id} status={step.status} title={step.label} />
                      ))
                    : null}
                  {reasoningText || traceRunning ? (
                    <LiveThinkingLog
                      text={reasoningText}
                      isStreaming={traceRunning}
                      fallbackText={
                        modeIsAssetExtract
                          ? "正在分析剧本与生成资产提示词，等待模型思考流回传..."
                          : undefined
                      }
                    />
                  ) : null}
                </ChainOfThought>
              ) : null}

              {/* C-STREAM@1 tool 模式：正文没有逐字流，正文区只给「创作中…」占位，等 job 完成后整块渲染正稿 */}
              {scriptToolPending && streamingActive ? (
                <div className="flex items-center gap-2 rounded-lg border border-dashed border-border/60 bg-muted/20 px-3 py-3 font-sans text-ui-label text-muted-foreground">
                  <Spinner className="size-3.5 text-muted-foreground" />
                  <span>剧本创作中…</span>
                </div>
              ) : null}

              {/* 运行中只给阶段与思考：剧本产出（提炼/节奏/场次/镜头/资产）一律等本轮结束再渲染，
                  避免半截 JSON 边流边被解析成「实时渲染剧本」 */}
              {!traceRunning ? (
                <>
              {isStoryboard ? (
                <>
                  {sceneNames.length > 0 || scenePlans.length > 0 ? (
                    <ResultCard
                      title="分镜涉及空间场景"
                      meta={`${sceneNames.length || scenePlans.length} 处`}
                    >
                      <div className="flex flex-wrap items-center gap-1.5">
                        {(sceneNames.length > 0
                          ? sceneNames
                          : scenePlans.map((scene) => scene.name)
                        ).map((sceneName, index) => (
                          <Badge
                            key={`${sceneName}-${index}`}
                            variant="outline"
                            size="sm"
                            className="border-border bg-muted/40 font-mono text-ui-label text-muted-foreground"
                          >
                            {sceneName}
                          </Badge>
                        ))}
                      </div>
                    </ResultCard>
                  ) : null}

                  {shots.length > 0 ? (
                    <ResultCard title="逐镜分镜成稿" meta={`共 ${shots.length} 镜`}>
                      <div className="space-y-2">
                        {shots.map((shotText, index) => (
                          <div
                            key={`shot-${index}`}
                            className="space-y-1.5 rounded-md border border-border/60 bg-card p-2.5"
                          >
                            <Badge
                              variant="outline"
                              size="sm"
                              className="border-primary/30 bg-primary/10 font-mono text-primary"
                            >
                              镜头 {index + 1}
                            </Badge>
                            <div className="whitespace-pre-wrap text-ui-label leading-relaxed text-muted-foreground">
                              {shotText}
                            </div>
                          </div>
                        ))}
                      </div>
                    </ResultCard>
                  ) : streamingActive ? (
                    <div className="text-ui-label text-muted-foreground">
                      正在逐镜成稿，镜头生成后会在这里出现…
                    </div>
                  ) : null}
                </>
              ) : isAssetExtract ? (
                <>
                  {characters.length > 0 ? (
                    <ResultCard title="登场人物" meta={`共 ${characters.length} 位`}>
                      <div className="flex flex-wrap items-center gap-1.5">
                        {characters.map((character) => (
                          <Badge
                            key={character.name}
                            variant="secondary"
                            size="sm"
                            className="border-border bg-muted/40 font-mono text-ui-label text-foreground"
                          >
                            {character.name}
                            {character.role ? ` · ${character.role}` : ""}
                          </Badge>
                        ))}
                      </div>
                    </ResultCard>
                  ) : null}

                  {sceneNames.length > 0 || scenePlans.length > 0 ? (
                    <ResultCard
                      title="核心空间场景"
                      meta={`${sceneNames.length || scenePlans.length} 处`}
                    >
                      <div className="flex flex-wrap items-center gap-1.5">
                        {(sceneNames.length > 0
                          ? sceneNames
                          : scenePlans.map((scene) => scene.name)
                        ).map((sceneName, index) => (
                          <Badge
                            key={`${sceneName}-${index}`}
                            variant="outline"
                            size="sm"
                            className="border-border bg-muted/40 font-mono text-ui-label text-muted-foreground"
                          >
                            {sceneName}
                          </Badge>
                        ))}
                      </div>
                    </ResultCard>
                  ) : null}

                  {props.length > 0 ? (
                    <ResultCard title="关键实物道具" meta={`共 ${props.length} 件`}>
                      <div className="flex flex-wrap items-center gap-1.5">
                        {props.map((propName, index) => (
                          <Badge
                            key={`${propName}-${index}`}
                            variant="secondary"
                            size="sm"
                            className="border-border bg-muted text-ui-label text-muted-foreground"
                          >
                            {propName}
                          </Badge>
                        ))}
                      </div>
                    </ResultCard>
                  ) : null}

                  {totalAssetsCount > 0 ? (
                    <ResultCard
                      title="生图提示词编译"
                      meta={`${compiledPromptsCount}/${totalAssetsCount} 份`}
                    >
                      <div className="space-y-1.5">
                        {characters.map((character) => (
                          <div
                            key={`prompt-character-${character.name}`}
                            className="flex flex-wrap items-center gap-1.5 rounded-md border border-border/40 bg-muted/30 px-2 py-1"
                          >
                            <Badge
                              variant="secondary"
                              size="sm"
                              className="bg-muted/60 font-medium text-foreground"
                            >
                              角色 · {character.name}
                            </Badge>
                            {character.master_prompt ? (
                              <span className="flex items-center gap-1 text-ui-micro text-success-strong">
                                <Check className="size-3" />
                                母图生图词
                              </span>
                            ) : (
                              <span className="text-ui-micro text-muted-foreground">
                                母图生图词待生成
                              </span>
                            )}
                            <span className="text-ui-micro text-muted-foreground">·</span>
                            {character.four_panel_prompt ? (
                              <span className="flex items-center gap-1 text-ui-micro text-success-strong">
                                <Check className="size-3" />
                                四格三视图
                              </span>
                            ) : (
                              <span className="text-ui-micro text-muted-foreground">
                                四格三视图待生成
                              </span>
                            )}
                          </div>
                        ))}

                        {(sceneNames.length > 0
                          ? sceneNames
                          : scenePlans.map((scene) => scene.name)
                        ).map((sceneName, index) => {
                          const matched = assetItems.find(
                            (item) => item.name === sceneName || item.core === sceneName,
                          )
                          const masterPrompt = matched?.master_prompt || ""
                          return (
                            <div
                              key={`prompt-scene-${index}`}
                              className="flex flex-wrap items-center gap-1.5 rounded-md border border-border/40 bg-muted/30 px-2 py-1"
                            >
                              <Badge
                                variant="outline"
                                size="sm"
                                className="bg-muted/40 font-medium text-muted-foreground"
                              >
                                场景 · {sceneName}
                              </Badge>
                              {masterPrompt ? (
                                <span className="flex items-center gap-1 text-ui-micro text-success-strong">
                                  <Check className="size-3" />
                                  空间母版词
                                </span>
                              ) : (
                                <span className="text-ui-micro text-muted-foreground">
                                  空间母版词待生成
                                </span>
                              )}
                            </div>
                          )
                        })}

                        {props.map((propName, index) => {
                          const matched = assetItems.find(
                            (item) => item.name === propName || item.core === propName,
                          )
                          const masterPrompt = matched?.master_prompt || ""
                          return (
                            <div
                              key={`prompt-prop-${index}`}
                              className="flex flex-wrap items-center gap-1.5 rounded-md border border-border/40 bg-muted/30 px-2 py-1"
                            >
                              <Badge
                                variant="outline"
                                size="sm"
                                className="bg-muted/40 font-medium text-muted-foreground"
                              >
                                道具 · {propName}
                              </Badge>
                              {masterPrompt ? (
                                <span className="flex items-center gap-1 text-ui-micro text-success-strong">
                                  <Check className="size-3" />
                                  特写生图词
                                </span>
                              ) : (
                                <span className="text-ui-micro text-muted-foreground">
                                  特写生图词待生成
                                </span>
                              )}
                            </div>
                          )
                        })}
                      </div>
                    </ResultCard>
                  ) : null}
                </>
              ) : (
                <>
                  {summary || turn || antagonistPressure ? (
                    <ResultCard title="原著核心提炼">
                      <ResultRow label="【核心情节】" text={summary} />
                      <ResultRow label="【局势逆转】" text={turn} />
                      <ResultRow label="【核心困境】" text={antagonistPressure} />
                    </ResultCard>
                  ) : null}

                  {promise || protagonistGoal || hookQuestion || characters.length > 0 ? (
                    <ResultCard title="90 秒节奏与章末钩子">
                      <ResultRow label="【剧情承诺 / 情绪爽点】" text={promise} />
                      <ResultRow label="【主角 90 秒行动动机】" text={protagonistGoal} />
                      <ResultRow label="【章末黄金悬念钩子】" text={hookQuestion} />
                      {characters.length > 0 ? (
                        <div className="flex flex-wrap items-center gap-1.5 border-t border-border/50 pt-1.5">
                          <span className="text-ui-label font-medium text-muted-foreground">
                            【登场人物与戏剧功能】
                          </span>
                          {characters.map((character) => (
                            <Badge
                              key={character.name}
                              variant="secondary"
                              size="sm"
                              className="border-border bg-muted/40 font-mono text-ui-label text-muted-foreground"
                            >
                              {character.name}
                              {character.role ? ` · ${character.role}` : ""}
                            </Badge>
                          ))}
                        </div>
                      ) : null}
                    </ResultCard>
                  ) : null}

                  {scenePlans.length > 0 ? (
                    <ResultCard title="场次规划" meta={`共 ${scenePlans.length} 场`}>
                      <div className="space-y-1.5">
                        {scenePlans.map((scene, index) => (
                          <div
                            key={`${scene.name}-${index}`}
                            className="space-y-1 rounded-md border border-border/60 bg-card p-2"
                          >
                            <div className="flex items-center justify-between gap-2 font-medium text-foreground">
                              <span className="text-ui-label">
                                第 {index + 1} 场 · {scene.name}
                              </span>
                              {scene.function ? (
                                <Badge
                                  variant="outline"
                                  size="sm"
                                  className="text-ui-label text-muted-foreground"
                                >
                                  {scene.function}
                                </Badge>
                              ) : null}
                            </div>
                            {scene.objective ? (
                              <div className="text-ui-label leading-relaxed text-muted-foreground">
                                <span className="font-medium">戏剧目标：</span>
                                {scene.objective}
                              </div>
                            ) : null}
                          </div>
                        ))}
                      </div>
                    </ResultCard>
                  ) : null}
                </>
              )}
                </>
              ) : null}

              {/* 生成状态与收尾动作栏 */}
              {streamingActive ? (
                <div className="flex items-center gap-2 pt-2 text-ui-label text-muted-foreground font-sans">
                  <Spinner className="size-3.5 text-muted-foreground" />
                  <span>
                    {isStoryboard
                      ? `AI 正在逐镜撰写第 ${num} 章短剧分镜…`
                      : isAssetExtract
                        ? promptProgressText || `AI 正在提炼第 ${num} 章资产并编译生图提示词…`
                        : `AI 正在撰写第 ${num} 章剧本…`}
                  </span>
                  <span
                    aria-hidden="true"
                    className="inline-block ml-0.5 h-3.5 w-1 bg-foreground/70 animate-pulse align-middle drama-cursor-blink"
                  />
                </div>
              ) : (
                <div className="space-y-3 pt-3 border-t border-border/60">
                  {isAssetExtract ? (
                    <div className="rounded-lg border border-border/70 bg-card p-3 shadow-xs space-y-3">
                      <div className="flex items-center justify-between border-b border-border/50 pb-2">
                        <div className="flex items-center gap-2">
                          <div className="flex size-7 items-center justify-center rounded-md bg-primary/10 text-primary">
                            <Sparkles className="size-4" />
                          </div>
                          <div>
                            <div className="font-semibold text-ui-body text-foreground">
                              第 {num} 章核心视听资产与生图提示词成果
                            </div>
                            <div className="text-ui-micro text-muted-foreground">
                              基于 03-画风锁 编译高保真母图 Prompt、四格三视图板词与外观锁
                            </div>
                          </div>
                        </div>
                        <Badge
                          variant="secondary"
                          size="sm"
                          className={cn(
                            "font-mono text-ui-micro",
                            hasPromptsReady
                              ? "bg-primary/10 text-primary border-primary/30"
                              : compiledPromptsCount > 0
                                ? "bg-info/10 text-info-strong border-info/30"
                                : "bg-muted text-muted-foreground border-border/60",
                          )}
                        >
                          {hasPromptsReady
                            ? `提示词 ${compiledPromptsCount}/${totalAssetsCount} 全部就绪`
                            : compiledPromptsCount > 0
                              ? `提示词 ${compiledPromptsCount}/${totalAssetsCount} 已就绪`
                              : `提示词 ${compiledPromptsCount}/${totalAssetsCount} 待生成`}
                        </Badge>
                      </div>

                      {/* 资产卡片网格 */}
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                        {characters.map((c) => {
                          const matched = assetItems.find((a) => a.name === c.name || a.core === c.name)
                          const masterPrompt = c.master_prompt || matched?.master_prompt || ""
                          const fourPanelPrompt = c.four_panel_prompt || matched?.four_panel_prompt || ""
                          const appearanceLock = c.appearance_lock || matched?.appearance_lock || ""
                          const voice = c.voice || matched?.voice || ""
                          const traits = c.traits ?? matched?.traits ?? []
                          const marks = c.marks ?? matched?.marks ?? []
                          return (
                            <div
                              key={c.name}
                              className="rounded-md border border-border/60 bg-muted/20 p-2.5 space-y-2 hover:bg-muted/30 transition-colors"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <div className="flex items-center gap-1.5">
                                  <Badge
                                    variant="secondary"
                                    size="sm"
                                    className="font-medium bg-muted/60 text-foreground"
                                  >
                                    角色
                                  </Badge>
                                  <span className="font-semibold text-ui-label text-foreground">
                                    {c.name}
                                  </span>
                                  {c.role ? (
                                    <span className="text-ui-micro text-muted-foreground">· {c.role}</span>
                                  ) : null}
                                </div>
                                {masterPrompt ? (
                                  <span className="text-ui-micro text-success-strong flex items-center gap-0.5">
                                    <Check className="size-3" />
                                    {`${masterPrompt.length}字`}
                                  </span>
                                ) : (
                                  <span className="text-ui-micro text-muted-foreground">
                                    待补提示词
                                  </span>
                                )}
                              </div>

                              {masterPrompt ? (
                                <div className="rounded bg-background/80 p-2 text-ui-micro text-muted-foreground border border-border/40 space-y-1">
                                  <div className="flex items-center justify-between text-ui-micro font-medium text-foreground">
                                    <span>母图生图词 (3:4 · 柔和正面光)</span>
                                    <CopyThinkingButton text={masterPrompt} label="复制" />
                                  </div>
                                  <div className="line-clamp-2 leading-relaxed select-text">
                                    {masterPrompt}
                                  </div>
                                </div>
                              ) : null}

                              <div className="flex flex-wrap items-center gap-1.5 pt-0.5 text-ui-micro text-muted-foreground">
                                {fourPanelPrompt ? (
                                  <span className="inline-flex items-center gap-1 text-success-strong">
                                    <Check className="size-3" /> 四格多角度三视图
                                  </span>
                                ) : (
                                  <span className="inline-flex items-center gap-1 text-muted-foreground">
                                    四格三视图待出
                                  </span>
                                )}
                                <span>·</span>
                                {appearanceLock ? (
                                  <span className="inline-flex items-center gap-1 text-success-strong">
                                    <Check className="size-3" /> 英文外观锁
                                  </span>
                                ) : (
                                  <span className="inline-flex items-center gap-1 text-muted-foreground">
                                    英文外观锁
                                  </span>
                                )}
                                {voice ? (
                                  <span className="inline-flex items-center gap-1 text-success-strong" title={voice}>
                                    <Check className="size-3" /> 音色已建档
                                  </span>
                                ) : null}
                              </div>

                              {traits.length > 0 || marks.length > 0 ? (
                                <div className="flex flex-wrap items-center gap-1">
                                  {traits.map((trait, index) => (
                                    <Badge
                                      key={`trait-${index}`}
                                      variant="outline"
                                      size="sm"
                                      className="border-info/30 bg-info/10 text-info-strong"
                                      title={trait.category}
                                    >
                                      {trait.label_cn}{trait.requires_full_body ? " · R2 全身" : ""}
                                    </Badge>
                                  ))}
                                  {marks.map((mark, index) => (
                                    <Badge
                                      key={`mark-${index}`}
                                      variant="outline"
                                      size="sm"
                                      className="border-border/60 bg-warning/10 text-warning-strong"
                                    >
                                      {mark.label}
                                    </Badge>
                                  ))}
                                </div>
                              ) : null}
                            </div>
                          )
                        })}

                        {(sceneNames.length > 0 ? sceneNames : scenePlans.map((s) => s.name)).map(
                          (sName, idx) => {
                            const matched = assetItems.find((a) => a.name === sName || a.core === sName)
                            const masterPrompt = matched?.master_prompt || ""
                            return (
                              <div
                                key={`scene-${idx}`}
                                className="rounded-md border border-border/60 bg-muted/20 p-2.5 space-y-2 hover:bg-muted/30 transition-colors"
                              >
                                <div className="flex items-center justify-between gap-2">
                                  <div className="flex items-center gap-1.5">
                                    <Badge
                                      variant="outline"
                                      size="sm"
                                      className="font-medium bg-muted/40 text-muted-foreground"
                                    >
                                      场景
                                    </Badge>
                                    <span className="font-semibold text-ui-label text-foreground">
                                      {sName}
                                    </span>
                                  </div>
                                  {masterPrompt ? (
                                    <span className="text-ui-micro text-success-strong flex items-center gap-0.5">
                                      <Check className="size-3" />
                                      {`${masterPrompt.length}字`}
                                    </span>
                                  ) : (
                                    <span className="text-ui-micro text-muted-foreground">
                                      待补空间置景词
                                    </span>
                                  )}
                                </div>

                                {masterPrompt ? (
                                  <div className="rounded bg-background/80 p-2 text-ui-micro text-muted-foreground border border-border/40 space-y-1">
                                    <div className="flex items-center justify-between text-ui-micro font-medium text-foreground">
                                      <span>场景母版词 (16:9 · 氛围置景)</span>
                                      <CopyThinkingButton text={masterPrompt} label="复制" />
                                    </div>
                                    <div className="line-clamp-2 leading-relaxed select-text">
                                      {masterPrompt}
                                    </div>
                                  </div>
                                ) : (
                                  <div className="text-ui-micro text-muted-foreground">
                                    空间格局、主光源机位与环境氛围置景词待生成
                                  </div>
                                )}
                              </div>
                            )
                          },
                        )}

                        {props.map((pName, idx) => {
                          const matched = assetItems.find((a) => a.name === pName || a.core === pName)
                          const masterPrompt = matched?.master_prompt || ""
                          return (
                            <div
                              key={`prop-${idx}`}
                              className="rounded-md border border-border/60 bg-muted/20 p-2.5 space-y-2 hover:bg-muted/30 transition-colors"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <div className="flex items-center gap-1.5">
                                  <Badge
                                    variant="outline"
                                    size="sm"
                                    className="font-medium bg-muted/40 text-muted-foreground"
                                  >
                                    道具
                                  </Badge>
                                  <span className="font-semibold text-ui-label text-foreground">
                                    {pName}
                                  </span>
                                </div>
                                {masterPrompt ? (
                                  <span className="text-ui-micro text-success-strong flex items-center gap-0.5">
                                    <Check className="size-3" />
                                    {`${masterPrompt.length}字`}
                                  </span>
                                ) : (
                                  <span className="text-ui-micro text-muted-foreground">
                                    待补特写词
                                  </span>
                                )}
                              </div>

                              {masterPrompt ? (
                                <div className="rounded bg-background/80 p-2 text-ui-micro text-muted-foreground border border-border/40 space-y-1">
                                  <div className="flex items-center justify-between text-ui-micro font-medium text-foreground">
                                    <span>特写生图词 (1:1 · 材质质感)</span>
                                    <CopyThinkingButton text={masterPrompt} label="复制" />
                                  </div>
                                  <div className="line-clamp-2 leading-relaxed select-text">
                                    {masterPrompt}
                                  </div>
                                </div>
                              ) : (
                                <div className="text-ui-micro text-muted-foreground">
                                  实物材质、高光反光与交互特写生图词待生成
                                </div>
                              )}
                            </div>
                          )
                        })}
                      </div>
                    </div>
                  ) : null}

                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-2 text-ui-label text-muted-foreground font-sans">
                      <Check className="size-4 text-success-strong" />
                      <span className="font-medium">
                        {isStoryboard
                          ? `第 ${num} 章中文分镜卡生成完成（共 ${shots.length} 镜 · 双语出片提示词已编译落盘）`
                          : isAssetExtract
                            ? hasPromptsReady
                              ? `第 ${num} 章核心资产与生图提示词全部就绪（人物 ${characters.length} · 场景 ${sceneNames.length || scenePlans.length} · 道具 ${props.length} · 提示词 ${compiledPromptsCount}/${totalAssetsCount} 已就绪）`
                              : `第 ${num} 章核心资产清单提取完成（人物 ${characters.length} · 场景 ${sceneNames.length || scenePlans.length} · 道具 ${props.length} · 提示词 ${compiledPromptsCount}/${totalAssetsCount}）`
                            : `第 ${num} 章剧作思考推演已就绪`}
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      {onSwitchToScript ? (
                        <Button
                          size="xs"
                          variant={isAssetExtract ? "default" : "outline"}
                          onClick={onSwitchToScript}
                          className={cn(
                            "cursor-pointer",
                            isAssetExtract ? "bg-primary text-primary-foreground hover:bg-primary/90" : "",
                          )}
                        >
                          {isAssetExtract ? (
                            <>
                              <Images className="mr-1 size-3" />
                              进入资产库出图
                            </>
                          ) : isStoryboard ? (
                            <>
                              <Film className="mr-1 size-3" />
                              查看分镜正文
                            </>
                          ) : (
                            <>
                              <Film className="mr-1 size-3" />
                              查看剧本正文
                            </>
                          )}
                        </Button>
                      ) : null}
                      {!isStoryboard && isAssetExtract && onOpenAssetManage ? (
                        <Button
                          size="xs"
                          variant="outline"
                          onClick={onOpenAssetManage}
                          className="cursor-pointer"
                        >
                          管理资产清单
                        </Button>
                      ) : null}
                    </div>
                  </div>
                </div>
              )}

              <div ref={scriptScrollEndRef} />

              {/* 流式失败收尾：失败消息如实显示；重试按钮只挂写剧本失败（流式进行中禁用，样式跟随现有按钮体系） */}
              {errorMessages.map((message) => (
                <div
                  key={message.seq}
                  className="flex items-start gap-2.5 rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2.5"
                >
                  <span className="min-w-0 flex-1 break-words text-ui-label text-destructive leading-relaxed font-sans select-text">
                    {message.text}
                  </span>
                  {onRetryScript &&
                  message.skill.id === FLOW_SKILLS.writer_script.id ? (
                    <Button
                      size="xs"
                      variant="outline"
                      disabled={streamingActive}
                      onClick={onRetryScript}
                      className="gap-1.5 shrink-0 cursor-pointer"
                    >
                      <RotateCcw className="size-3" />
                      重试本章剧本
                    </Button>
                  ) : null}
                </div>
              ))}
            </MessageContent>
          </Message>
        </div>
      </div>
    </div>
  )
}
