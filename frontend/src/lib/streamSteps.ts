/**
 * C-STREAM-AGGREGATE@2 / C-STEP-LABEL@2 / C-STEP-OPEN-VIEW@2 · 步骤行的唯一纯计算来源
 *
 * 职责（单向数据流，只有这一条路径）：
 *   FlowMessage[] ──aggregateSteps──> StreamAction[] ──streamStepRows──> StreamStepRow[]
 *   manualOpen ──resolveOpenStepView──> { openKey, autoCollapsedKey }
 *
 * 边界（契约 §2.2）：
 * - 纯函数，无 IO：不引入 UI 框架、不碰浏览器全局对象、不读写本地存储、不读系统时钟、不写控制台；
 * - 只做 type-only 导入，不引入任何运行时依赖（组件与 node 单测都能直接消费）；
 * - 任何输入都返回数组 / 数字 / 布尔 / null，不抛错，不修改入参。
 *
 * 反抖动口径：
 * - 行数由「技能 + 动作 + 集」决定，正文再长也只是一行（M2）；
 * - 标题只给摘要，正文首行绝不参与标题（JSON 碎片防护）；
 * - 自动展开行超过阈值即收起，用户手点开的永不被自动收。
 * - 系统固定的运行说明（progress / skill）不进正文：按整句去重后压进 `notesText`，
 *   最多 4 行；它渲染在标题下方、正文上方，因此不会随事件到来把正文往下推。
 */

import type { FlowEpisodePreview, FlowMessage, FlowSkill } from "@/lib/novelFlow"

/** 行状态：四态，与 StepStatusIcon 一一对应（✓ / 脉动点 / ✗ / 时钟） */
export type StreamStepStatus = "done" | "running" | "failed" | "waiting"

/** 行类别：决定行头图标之外，还决定展开体渲染哪几段 */
export type StreamStepKind = "body" | "thinking" | "progress" | "episode" | "error" | "waiting"

/** 合成「等待」行的稳定 key（真实行一律 `a-<anchorSeq>`，不会撞车） */
export const STREAM_STEP_WAITING_KEY = "step-waiting"

/** 合成「等待」行的固定文案（R5.10，逐字） */
export const STREAM_STEP_WAITING_TEXT = "等待"

/** 非摘要类标题（原文标题）的截断长度：47 字 + 「…」 */
export const STREAM_STEP_LABEL_MAX_CHARS = 48

/** 自动收起时行头的标注文案（R3.1，逐字） */
export const STREAM_STEP_AUTO_COLLAPSED_TEXT = "内容较长，已收起"

/** 自动收起：展开体估算行数上限（严格大于才收起） */
export const AUTO_COLLAPSE_LINE_LIMIT = 8

/** 自动收起：展开体字符数上限（严格大于才收起；与行数先到者生效） */
export const AUTO_COLLAPSE_CHAR_LIMIT = 400

/** 行数估算：每行按 40 个中文字符折算 */
export const AUTO_COLLAPSE_ESTIMATED_CHARS_PER_LINE = 40

/** 运行说明（`notesText`）最多占用的行数（含末尾的溢出汇总行） */
export const STREAM_STEP_NOTES_LIMIT = 4

/** 说明条数超过上限时，真实说明保留的条数（其余压成一行汇总） */
const STREAM_STEP_NOTES_KEEP = 3

/** 聚合后的一个「动作」：同一技能 + 同一动作 + 同一集的一组连续消息 */
export interface StreamAction {
  /** 聚合首条消息 seq：行 key 的唯一来源，聚合增长时不变（R1.7） */
  anchorSeq: number
  /** 聚合内最后一条消息 seq：判定 running 用 */
  lastSeq: number
  /** 渲染 key / 折叠键：`a-${anchorSeq}` */
  key: string
  skill: FlowSkill
  /** 集号；无集号为 null */
  ep: number | null
  /** 动作主体类别（派生规则见下） */
  kind: StreamStepKind
  /** 参与本动作的消息，按到达顺序，只读 */
  messages: readonly FlowMessage[]
  /** 思考全文：thinking 消息的 text 首尾直接相接 */
  thinkingText: string
  /** 正文全文：text 且非 scene 消息的 text 首尾直接相接 */
  bodyText: string
  /**
   * 运行说明：progress / skill 消息的 text 按出现顺序收集、按整句去重后
   * 用 "\n" 连接，最多 STREAM_STEP_NOTES_LIMIT 行（见 composeNotesText）。
   * 只承载固定说明，绝不承载模型正文。
   */
  notesText: string
  /**
   * 去重后的运行说明原文（未截断）。`streamStepRows` 知道行状态后据此重算
   * `notesText`：完成行要收掉仍声称「正在进行」的旧说明，让终态句落在最后一行。
   */
  notes: readonly string[]
  /**
   * @deprecated 旧字段，值与 `notesText` 完全一致；仅为既有调用方类型兼容保留。
   * 渲染层不再单独使用它——系统说明统一走上方的 `notesText`。
   */
  tailText: string
  /** 集摘要快照原文（kind === "episode"），否则 null */
  episodeText: string | null
  /** 集摘要结构化数据，否则 null */
  episode: FlowEpisodePreview | null
  /** 失败原文（kind === "error"），否则 null */
  errorText: string | null
  /** 是否场景卡独占动作（scene === true） */
  sceneCard: boolean
}

/** 一行：要么是一个动作，要么是末尾合成的「等待」行 */
export interface StreamStepRow {
  /** 渲染 key：动作行 `a-<anchorSeq>`，等待行 STREAM_STEP_WAITING_KEY */
  key: string
  /** 稳定标识数字（= anchorSeq）；等待行为 null */
  seq: number | null
  /** 聚合内最后一条消息 seq；等待行为 null */
  lastSeq: number | null
  kind: StreamStepKind
  status: StreamStepStatus
  /** 摘要标题（或原文标题），单行、已截断 */
  label: string
  /** 是否可展开；等待行与空内容行为 false */
  expandable: boolean
  thinkingText: string
  bodyText: string
  /** 运行说明（去重 + 上限 4 行），渲染在标题下方、正文展开体上方 */
  notesText: string
  /** @deprecated 旧字段，等于 `notesText`；仅为类型兼容保留 */
  tailText: string
  episodeText: string | null
  episode: FlowEpisodePreview | null
  errorText: string | null
  /** 技能徽标文案（`drama-writer · 写剧本`），无需显示时 null */
  skillBadge: string | null
  /** 集号徽标，无需显示时 null */
  epBadge: number | null
}

/** 视图态：实际展开的行 + 因过长被自动收起、需要标注的行 */
export interface OpenStepView {
  /** 实际展开的行 key；null 表示全部收起 */
  openKey: string | null
  /** 需要显示「内容较长，已收起」的行 key；null 表示不显示 */
  autoCollapsedKey: string | null
}

/**
 * 「正在吐字」的三类事件：只有它们的「最后一条」才算进行中。
 * skill / episode / error 是已完成快照——即使本轮还在跑，它们也不该显示脉动点。
 */
const LIVES: ReadonlySet<FlowMessage["kind"]> = new Set<FlowMessage["kind"]>([
  "thinking",
  "text",
  "progress",
])

/** 内部累加态：比公开的 StreamAction 多一个不导出的聚合键 */
interface ActionDraft {
  anchorSeq: number
  lastSeq: number
  key: string
  skill: FlowSkill
  ep: number | null
  kind: StreamStepKind
  messages: FlowMessage[]
  thinkingText: string
  bodyText: string
  /** 去重后的运行说明原文（未截断），对外由 composeNotesText 折算成 notesText */
  notes: string[]
  episodeText: string | null
  episode: FlowEpisodePreview | null
  errorText: string | null
  sceneCard: boolean
  /** 聚合键 `${skill.id}|${skill.action}|${ep ?? ""}`；不导出，只用于切分 */
  actionKey: string
}

/** 聚合键：技能 + 动作 + 集（换技能 / 换动作 / 换集即另起一行） */
function actionKeyOf(message: FlowMessage): string {
  return `${message.skill.id}|${message.skill.action}|${message.ep ?? ""}`
}

/** 溢出汇总行文案：「…（还有 2 条运行说明）」 */
function notesOverflowText(hidden: number): string {
  return `…（还有 ${hidden} 条运行说明）`
}

/** 判定某一行是不是溢出汇总行（汇总行不算「一条说明」，取最后一条时要跳过） */
function isNotesOverflowLine(line: string): boolean {
  return line.startsWith("…（还有 ") && line.endsWith(" 条运行说明）")
}

/**
 * 运行说明合成为一行文本：按整句去重后的顺序用 "\n" 连接。
 *
 * 条数 ≤ STREAM_STEP_NOTES_LIMIT 时全部原样保留；
 * 超出时保留最早 2 条 + 溢出汇总行 + **最新一条**。上限恒定，后续说明不会再撑高行。
 *
 * 为什么把「最新一条」挤进来（C-STEP-NOTES@2）：旧实现只留最早 3 条，剧本写完
 * 之后追加的终态句「已写完」会被溢出汇总吃掉，用户看到最后一行仍是
 * 「模型正在思考」，以为这一轮没跑完。最新状态比第 3 条旧进度更该被看到；
 * 隐藏条数相应改成「总条数 - 最早保留数 - 最新 1 条」，语义仍是「还有几条没列」。
 */
function composeNotesText(notes: readonly string[]): string {
  if (notes.length === 0) return ""
  if (notes.length <= STREAM_STEP_NOTES_LIMIT) return notes.join("\n")

  const keptCount = STREAM_STEP_NOTES_KEEP - 1
  const kept = notes.slice(0, keptCount)
  const latest = notes[notes.length - 1]
  const hidden = notes.length - keptCount - 1
  return [...kept, notesOverflowText(hidden), latest].join("\n")
}

/** 仍声称「正在进行」的说明：行完成后不该继续挂在日志里 */
const STALE_PROGRESS_NOTE_RE =
  /模型正在思考|模型正在往下写|正在往下写|正在请求模型|正在检查|正在把|正在补齐|正在修正|正在自动|正在核对|正在让模型|正在等待|轮修正|正在重出/

/** 终态说明：只有真的收到终态句才收口旧进度，不改没有终态标记的历史记录 */
const TERMINAL_NOTE_RE = /^(已写完|.*写好了|本轮完成)/

/**
 * 完成行的说明收口：有终态句时，把「模型正在思考」这类过期进度从可见说明里去掉，
 * 只留已发生的事实，并把终态句**挪到最后一行**。
 *
 * 连写多集时 `done` 会来多次：整句去重让「已写完」停在第一次出现的位置，
 * 后续集的说明会排在它后面；不挪到末尾的话，最后一集写完日志又会停在旧说明上。
 * 没有终态句则原样保留（历史回看 / 其它技能不被动到）。
 */
function settledNotes(notes: readonly string[]): readonly string[] {
  const terminal = notes.filter((note) => TERMINAL_NOTE_RE.test(note))
  if (terminal.length === 0) return notes
  const facts = notes.filter(
    (note) => !TERMINAL_NOTE_RE.test(note) && !STALE_PROGRESS_NOTE_RE.test(note),
  )
  return [...facts, terminal[terminal.length - 1]]
}

/**
 * 记一条运行说明：按整句去重（折叠连续空白后比较整句），空句直接丢弃。
 *
 * 去重键用折叠空白后的整句，而不是前缀 / 相似度：只消灭「同一句重发」
 * （SSE 重放、多段 progress 复述），不同说明即使很像也都保留。
 */
function pushNote(draft: ActionDraft, text: string): void {
  const note = text.replace(/\s+/g, " ").trim()
  if (note === "" || draft.notes.includes(note)) return
  draft.notes.push(note)
}

/** 动作 kind 派生：先命中先返回（场景卡 > 正文 > 思考 > 失败 > 集摘要 > 过程） */
function kindOf(draft: ActionDraft): StreamStepKind {
  if (draft.sceneCard) return "body"
  if (draft.bodyText !== "") return "body"
  if (draft.thinkingText !== "") return "thinking"
  if (draft.errorText !== null) return "error"
  if (draft.episodeText !== null) return "episode"
  return "progress"
}

/** 新建动作：字段逐条落到契约规定的位置 */
function createDraft(message: FlowMessage): ActionDraft {
  const draft: ActionDraft = {
    anchorSeq: message.seq,
    lastSeq: message.seq,
    key: `a-${message.seq}`,
    skill: message.skill,
    ep: message.ep ?? null,
    kind: "progress",
    messages: [message],
    thinkingText: "",
    bodyText: "",
    notes: [],
    episodeText: null,
    episode: null,
    errorText: null,
    sceneCard: false,
    actionKey: actionKeyOf(message),
  }

  if (message.kind === "thinking") {
    draft.thinkingText = message.text
  } else if (message.kind === "text") {
    draft.bodyText = message.text
    draft.sceneCard = message.scene === true
  } else if (message.kind === "progress" || message.kind === "skill") {
    pushNote(draft, message.text)
  } else if (message.kind === "episode") {
    draft.episodeText = message.text
    draft.episode = message.episode ?? null
  } else {
    draft.errorText = message.text
  }

  draft.kind = kindOf(draft)
  return draft
}

/** 并入上一动作：文本累加不插入任何分隔符（R1.3），运行说明按整句去重收集 */
function mergeInto(draft: ActionDraft, message: FlowMessage): void {
  if (message.kind === "thinking") {
    draft.thinkingText += message.text
  } else if (message.kind === "text") {
    draft.bodyText += message.text
  } else {
    // progress / skill（episode / error 永远不会走到这里，见 canMerge）
    pushNote(draft, message.text)
  }

  draft.lastSeq = message.seq
  draft.messages = [...draft.messages, message]
  draft.kind = kindOf(draft)
}

/** 能否并入上一动作：聚合键一致，且双方都不是独占类型 / 场景卡 */
function canMerge(draft: ActionDraft | undefined, message: FlowMessage): draft is ActionDraft {
  if (!draft) return false
  if (draft.actionKey !== actionKeyOf(message)) return false
  if (draft.sceneCard) return false
  if (draft.kind === "episode" || draft.kind === "error") return false
  if (message.kind === "episode" || message.kind === "error") return false
  if (message.scene === true) return false
  return true
}

/** 内部累加态 → 公开的只读动作（运行说明在这一步折算成带上限的 notesText） */
function toAction(draft: ActionDraft): StreamAction {
  const notesText = composeNotesText(draft.notes)

  return {
    anchorSeq: draft.anchorSeq,
    lastSeq: draft.lastSeq,
    key: draft.key,
    skill: draft.skill,
    ep: draft.ep,
    kind: draft.kind,
    messages: draft.messages,
    thinkingText: draft.thinkingText,
    bodyText: draft.bodyText,
    notesText,
    notes: [...draft.notes],
    // 旧字段与 notesText 同值：历史调用方读到的仍是一条说明一行，不含正文
    tailText: notesText,
    episodeText: draft.episodeText,
    episode: draft.episode,
    errorText: draft.errorText,
    sceneCard: draft.sceneCard,
  }
}

/**
 * 把消息流折叠为动作序列（R1）。
 *
 * 顺序遍历、不排序；同技能同动作同集的连续消息合并为一个动作，
 * 换集 / 换技能 / 场景卡 / 集摘要 / 错误才另起一行。
 */
export function aggregateSteps(messages: readonly FlowMessage[]): StreamAction[] {
  const drafts: ActionDraft[] = []

  for (const message of messages) {
    const last = drafts.length > 0 ? drafts[drafts.length - 1] : undefined
    if (canMerge(last, message)) {
      mergeInto(last, message)
      continue
    }
    drafts.push(createDraft(message))
  }

  return drafts.map(toAction)
}

/** 单行化：取第一个非空行，行内连续空白折叠为一个空格 */
function singleLine(text: string): string {
  for (const line of text.split(/\r?\n/)) {
    const trimmed = line.trim()
    if (trimmed) return trimmed.replace(/\s+/g, " ").trim()
  }
  return ""
}


/** 原文标题截断：超过 48 字则 47 字 + 「…」 */
function truncate(text: string): string {
  if (text.length > STREAM_STEP_LABEL_MAX_CHARS) {
    return `${text.slice(0, STREAM_STEP_LABEL_MAX_CHARS - 1)}…`
  }
  return text
}

/** 字数口径：非空白字符数（全空白正文显示「已写 0 字」） */
function countChars(text: string): number {
  return text.replace(/\s/g, "").length
}

/** 「已写字数」：999 字 / 1.2 千字 / 12 千字 */
function formatChars(count: number): string {
  if (count < 1000) return `${count} 字`
  if (count < 10000) return `${(count / 1000).toFixed(1)} 千字`
  return `${Math.round(count / 1000)} 千字`
}

/**
 * JSON 碎片判定：任一命中即禁止作为标题。
 *
 * 正文首行常见 `s":["S43"]}}` 这类被切碎的报文，直接当标题会让用户看到
 * 一屏 JSON；这里用「首尾字符 / 未闭合引号 / 键值形态 / 闭合符后紧跟键」四类特征拦住。
 */
function looksLikeJsonFragment(text: string): boolean {
  const line = singleLine(text)
  if (line === "") return false

  const first = line[0]
  const last = line[line.length - 1]
  if (first === "{" || first === "[" || first === "}" || first === "]" || first === '"') {
    return true
  }
  if (last === "}" || last === "]") return true

  const quoteCount = line.split('"').length - 1
  if (quoteCount % 2 === 1) return true

  if (/^"?[A-Za-z_][A-Za-z0-9_-]*"?\s*:/.test(line)) return true
  if (/^[}\],;]\s*"?[A-Za-z_]/.test(line)) return true

  return false
}

/** 标题拼接：非空段用「 · 」连接 */
function joinLabel(parts: readonly string[]): string {
  return parts.filter((part) => part !== "").join(" · ")
}

/** 集号段：`第 N 集`，无集号为空串 */
function epSegmentOf(ep: number | null): string {
  return ep === null ? "" : `第 ${ep} 集`
}

/**
 * 最后一条真实运行说明：跳过空行与「…（还有 N 条运行说明）」汇总行。
 *
 * 汇总行不是说明本身，拿它当标题会让用户只看到「还有 N 条」，不知道在做什么。
 */
function lastNoteLine(notesText: string): string {
  const lines = notesText.split(/\r?\n/)
  for (let index = lines.length - 1; index >= 0; index -= 1) {
    const trimmed = lines[index].trim()
    if (trimmed === "" || isNotesOverflowLine(trimmed)) continue
    return trimmed.replace(/\s+/g, " ").trim()
  }
  return ""
}

/**
 * 摘要标题（C-STEP-LABEL@2，按优先级第一条命中）。
 *
 * 正文类标题永远不读正文首行：正文分支只给「已写 X 字」，
 * 结构性保证标题里不会出现 JSON 碎片。
 */
function labelFor(action: StreamAction, status: StreamStepStatus): string {
  const epSegment = epSegmentOf(action.ep)

  if (action.episodeText !== null) {
    const episodeLabel = truncate(singleLine(action.episodeText))
    return episodeLabel !== ""
      ? episodeLabel
      : joinLabel([action.skill.action, epSegment, STREAM_STEP_WAITING_TEXT])
  }

  if (action.errorText !== null) {
    const errorLabel = truncate(singleLine(action.errorText))
    return errorLabel !== "" ? errorLabel : joinLabel([action.skill.action, epSegment, "失败"])
  }

  if (action.bodyText !== "") {
    return joinLabel([action.skill.action, epSegment, `已写 ${formatChars(countChars(action.bodyText))}`])
  }

  // 正文还没到时，用最后一条运行说明当标题：用户能直接看到「现在在做什么」。
  // 说明本身也会去重与封顶，所以标题不会随每条 progress 无限变化。
  if (action.notesText !== "") {
    const lastNote = truncate(lastNoteLine(action.notesText))
    if (lastNote !== "" && !looksLikeJsonFragment(lastNote)) return lastNote
    return joinLabel([action.skill.action, epSegment, status === "running" ? "进行中" : "已完成"])
  }

  if (action.thinkingText !== "") {
    return joinLabel([action.skill.action, epSegment, status === "running" ? "思考中…" : "思考"])
  }

  return joinLabel([action.skill.action, epSegment, STREAM_STEP_WAITING_TEXT])
}

/** 行状态：先判失败，再判「聚合末条 = 全局末条且正在吐字」，其余都算完成 */
function statusOf(action: StreamAction, tail: FlowMessage | null, live: boolean): StreamStepStatus {
  if (action.kind === "error") return "failed"
  if (live && tail !== null && action.lastSeq === tail.seq && LIVES.has(tail.kind)) return "running"
  return "done"
}

/** 技能徽标去重：只在首个动作、或技能/动作变化时显示 */
function skillBadgeOf(action: StreamAction, previous: StreamAction | null): string | null {
  if (!previous) return `${action.skill.name} · ${action.skill.action}`
  if (previous.skill.name !== action.skill.name || previous.skill.action !== action.skill.action) {
    return `${action.skill.name} · ${action.skill.action}`
  }
  return null
}

/** 集号徽标去重：只在首个动作、或集号变化时显示 */
function epBadgeOf(action: StreamAction, previous: StreamAction | null): number | null {
  if (action.ep === null) return null
  if (!previous || previous.ep !== action.ep) return action.ep
  return null
}

/**
 * 把动作序列编排为步骤行（含末尾可能出现的合成「等待」行）。
 *
 * 行数 = 动作数：正文继续增长时动作不变，因此列表高度稳定（反抖动 M2）。
 *
 * @param messages 已由 reduceFlow 归并的事件流
 * @param live 本轮是否仍在跑：决定末行是否「进行中」、是否补「等待」行
 */
export function streamStepRows(
  messages: readonly FlowMessage[],
  live: boolean,
): StreamStepRow[] {
  const actions = aggregateSteps(messages)
  const tail = messages.length > 0 ? messages[messages.length - 1] : null

  const rows = actions.map((action, index): StreamStepRow => {
    const previous = index > 0 ? actions[index - 1] : null
    const status = statusOf(action, tail, live)
    // 完成行收口过期进度 + 让终态句成为最后一条可见说明；
    // 运行中的行原样保留，避免把正在发生的过程抹掉。
    const notesText = composeNotesText(
      status === "done" ? settledNotes(action.notes) : action.notes,
    )

    return {
      key: action.key,
      seq: action.anchorSeq,
      lastSeq: action.lastSeq,
      kind: action.kind,
      status,
      label: labelFor(action, status),
      // 只有正文区真的有模型内容才可展开：只剩运行说明的行，说明已常显在标题下方，
      // 再给一个空展开体只会制造「点开什么都没有」的困惑。
      expandable:
        action.thinkingText !== "" ||
        action.bodyText !== "" ||
        action.episodeText !== null ||
        action.errorText !== null,
      thinkingText: action.thinkingText,
      bodyText: action.bodyText,
      notesText,
      // 旧别名恒等于当前行实际使用的说明（完成行可能与 action.notesText 不同）
      tailText: notesText,
      episodeText: action.episodeText,
      episode: action.episode,
      errorText: action.errorText,
      skillBadge: skillBadgeOf(action, previous),
      epBadge: epBadgeOf(action, previous),
    }
  })

  // 本轮还在跑、但最后一条不是「正在吐字」的事件时，末尾补一行时钟「等待」：
  // 让用户知道模型还在算，而不是卡死了（R5.10）。
  if (live && (tail === null || !LIVES.has(tail.kind))) {
    rows.push({
      key: STREAM_STEP_WAITING_KEY,
      seq: null,
      lastSeq: null,
      kind: "waiting",
      status: "waiting",
      label: STREAM_STEP_WAITING_TEXT,
      expandable: false,
      thinkingText: "",
      bodyText: "",
      notesText: "",
      tailText: "",
      episodeText: null,
      episode: null,
      errorText: null,
      skillBadge: null,
      epBadge: null,
    })
  }

  return rows
}

/**
 * 展开体行数估算：按 40 字一行折算，空白段计 0 行（不虚增）。
 *
 * 空串 → 0；单短行 → 1；40 字整 → 1；41 字 → 2；多行相加。
 */
export function estimateTextLines(text: string): number {
  if (text === "") return 0

  let lines = 0
  for (const segment of text.split(/\r?\n/)) {
    if (segment.trim() === "") continue
    lines += Math.max(1, Math.ceil(segment.length / AUTO_COLLAPSE_ESTIMATED_CHARS_PER_LINE))
  }
  return lines
}

/**
 * 展开体字符数：思考 + 正文 + 集摘要 + 失败 + 运行说明。
 *
 * 与标题的「已写 X 字」同一口径：只数非空白字符（换行 / 空格不算字），
 * 避免长缩进 / 空行把阈值提前触发。运行说明虽然渲染在展开体之外，
 * 仍计入阈值——保持「>8 行 / >400 字才自动收起」这条既有口径不变。
 */
function expandedCharCount(row: StreamStepRow): number {
  return (
    countChars(row.thinkingText) +
    countChars(row.bodyText) +
    countChars(row.episodeText ?? "") +
    countChars(row.errorText ?? "") +
    countChars(row.notesText)
  )
}

/**
 * 是否应自动收起（8 行 / 400 字，先到者；严格大于才收起）。
 *
 * 只对「可展开且不是等待行」生效；用户手点展开的判定在 resolveOpenStepView。
 */
export function shouldAutoCollapse(row: StreamStepRow): boolean {
  if (!row.expandable) return false
  if (row.kind === "waiting") return false

  const lines =
    estimateTextLines(row.thinkingText) +
    estimateTextLines(row.bodyText) +
    estimateTextLines(row.episodeText ?? "") +
    estimateTextLines(row.errorText ?? "") +
    estimateTextLines(row.notesText)

  return lines > AUTO_COLLAPSE_LINE_LIMIT || expandedCharCount(row) > AUTO_COLLAPSE_CHAR_LIMIT
}

/**
 * 单层单开：算出当前应当展开的行 key；null 表示全部收起。
 *
 * 判定顺序（行为表 A，逐条实现）：
 * 1. 没有可展开行 → null；
 * 2. 用户要求展开的某行仍在列表里 → 取行序最大的那一行（防御多个 true）；
 * 3. 用户明确要求收起当前可展开行 → null（不因时间空档回弹）；
 * 4. 本轮在跑 → 最后一个可展开行；
 * 5. 本轮已结束 → null。
 *
 * @param manualOpen 用户手动选择：行 key → 是否展开；调用方保证至多一个 true
 * @param live 本轮是否仍在跑
 */
export function resolveOpenStepSeq(
  rows: readonly StreamStepRow[],
  manualOpen: ReadonlyMap<string, boolean>,
  live: boolean,
): string | null {
  const expandable = rows.filter((row) => row.expandable)
  if (expandable.length === 0) return null

  // 按行序遍历，取最后一个为 true 的行：手动记录指向已裁掉的行时自然被忽略（A8）
  let manualKey: string | null = null
  for (const row of rows) {
    if (manualOpen.get(row.key) === true) manualKey = row.key
  }
  if (manualKey !== null) return manualKey

  const lastExpandable = expandable[expandable.length - 1]
  if (manualOpen.get(lastExpandable.key) === false) return null
  return live ? lastExpandable.key : null
}

/**
 * 折叠视图：把「展开意图」与「长度阈值」合成一次派生结果。
 *
 * - 用户手点展开（true）优先，永不自动收（R3.2）；
 * - 自动展开的长内容超阈值 → 收起并标注（R3.1）；
 * - 用户主动收起（false）已在 resolveOpenStepSeq 返回 null，不带标注。
 */
export function resolveOpenStepView(
  rows: readonly StreamStepRow[],
  manualOpen: ReadonlyMap<string, boolean>,
  live: boolean,
): OpenStepView {
  const intentKey = resolveOpenStepSeq(rows, manualOpen, live)
  if (intentKey === null) return { openKey: null, autoCollapsedKey: null }

  const row = rows.find((item) => item.key === intentKey)
  if (!row) return { openKey: null, autoCollapsedKey: null }
  if (manualOpen.get(row.key) === true) return { openKey: row.key, autoCollapsedKey: null }
  if (!shouldAutoCollapse(row)) return { openKey: row.key, autoCollapsedKey: null }
  return { openKey: null, autoCollapsedKey: row.key }
}