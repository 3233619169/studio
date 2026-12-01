/**
 * C-FRONTEND-VIDEO-MODEL@2 · 出片模型的前端纯函数
 *
 * 边界：
 * - 无 IO、无 React、不读时间、不写 console；只做归一、文案拼装与条目分组。
 * - 段长数值一律来自后端 `segment_rule`（rule 字段），这里绝不写第二组区间数字，
 *   也不做「duration > 15」这类二次判定——判定真源在 Python 一处。
 * - 灰色栏里的三条稳定锚词由后端保证逐字包含：
 *   「超过单段上限」「过短」「偏碎」；前端只按锚词分组，不改写后端文案。
 */
import type { VideoModelChapterNotices, VideoModelRule } from "@/api/streaming"

export type VideoModel = "seedance25" | "seedance20" | "h3"

/** 项目未设置过或设置非法时一律按 2.0 判定（与后端 DEFAULT_VIDEO_MODEL 同值） */
export const DEFAULT_VIDEO_MODEL: VideoModel = "seedance20"

/**
 * 下拉选项：顺序固定为 2.5 / 2.0 / H3（契约 C-VIDEO-MODEL@1）。
 * hint 只写语义，不写任何区间数字：具体秒数只来自后端 segment_rule。
 */
export const VIDEO_MODEL_OPTIONS: readonly {
  value: VideoModel
  label: string
  hint: string
}[] = [
  { value: "seedance25", label: "Seedance 2.5 (原生音画同步)", hint: "多参考图 @ImageN、英文正文；默认全参考图，不混首尾帧" },
  { value: "seedance20", label: "Seedance 2.0 (豆包协议)", hint: "中文 @图片N，提示词复制 + 参考图一键打包" },
  { value: "h3", label: "Minimax H3", hint: "全模态音画联合，API / ComfyUI 出片" },
]

/** 后端允许的三个枚举值；归一与校验共用一份，避免两处漂移 */
const VIDEO_MODEL_VALUES: readonly VideoModel[] = ["seedance25", "seedance20", "h3"]

/**
 * 出片模型 → 提示词轨（C-FRONTEND-VIDEO-MODEL@3）。
 * seedance20 / seedance25 都走 Seedance 中文协议轨（@图片N / @ImageN），
 * h3 走 H3 英文协议轨；与后端 update-segment-prompt 的 track 语义一致。
 */
export function promptTrackOf(model: VideoModel): "h3" | "seedance" {
  return model === "h3" ? "h3" : "seedance"
}

/**
 * 把后端 / 本地存储里的值归一为三档之一。
 * 只接受「去空白 + 转小写后精确等于枚举」；`Seedance-2.5` / `2.5` / `s25` 一律归默认。
 */
export function normalizeVideoModel(value: unknown): VideoModel {
  if (typeof value !== "string") return DEFAULT_VIDEO_MODEL
  const normalized = value.trim().toLowerCase()
  if (VIDEO_MODEL_VALUES.includes(normalized as VideoModel)) {
    return normalized as VideoModel
  }
  return DEFAULT_VIDEO_MODEL
}

/** 数字字段是否可用：非空且有限；null 与 NaN 都视为缺字段 */
function isUsableSeconds(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value)
}

/**
 * 下拉当前档的一句提示；每一档的数字都从 rule 字段取值。
 * 缺字段 / 未知 model → 空串（不编文案，也不退回别档的数字）。
 */
export function segmentRuleHint(rule: VideoModelRule): string {
  if (!rule || typeof rule !== "object") return ""
  const model = rule.model
  if (model !== "seedance25" && model !== "seedance20" && model !== "h3") return ""

  const min = rule.min_seconds
  const max = rule.max_seconds
  if (!isUsableSeconds(min) || !isUsableSeconds(max)) return ""

  if (model === "seedance25") {
    const preferredMin = rule.preferred_min_seconds
    const preferredMax = rule.preferred_max_seconds
    const fragmentMin = rule.fragment_min_seconds
    const fragmentMax = rule.fragment_max_seconds
    if (
      !isUsableSeconds(preferredMin) ||
      !isUsableSeconds(preferredMax) ||
      !isUsableSeconds(fragmentMin) ||
      !isUsableSeconds(fragmentMax)
    ) {
      return ""
    }
    return `单段 ${min}~${max} 秒；${preferredMin}~${preferredMax} 秒最稳，${fragmentMin}~${fragmentMax} 秒偏碎，建议合并`
  }

  const target = rule.target_seconds
  if (!isUsableSeconds(target)) return ""

  return `平台 ${min}~${max} 秒；生成目标 ${target} 秒，非尾段须精确 ${target} 秒，尾段可 ${min}~${max} 秒`
}

/** 单镜输入边界：与后端 SHOT_DUR 对齐，前端只保留这一处。 */
export const SHOT_DURATION_RANGE = { min: 1.5, max: 6 } as const

/** 分镜卡编辑区的即时规则提示；所有秒数均来自当前模型规则。 */
export function segmentEditRuleHint(
  rule: VideoModelRule | null | undefined,
  isFinal: boolean,
): string {
  if (!rule || typeof rule !== "object") return "出片模型规则未加载，暂无法校验段合计"
  const min = rule.min_seconds
  const max = rule.max_seconds
  if (!isUsableSeconds(min) || !isUsableSeconds(max)) return "出片模型规则未加载，暂无法校验段合计"
  if (rule.model === "seedance25") return `2.5 按区间 ${min}~${max} 秒`
  const target = rule.target_seconds
  if (!isUsableSeconds(target)) return "固定目标未配置，暂无法校验段合计"
  return isFinal ? `尾段 ${min}~${max} 秒` : `非尾段必须精确 ${target} 秒`
}

/** 合计镜头时长；空值或非有限值返回 null，绝不把缺失时长当成 0。 */
export function sumShotDurations(durations: readonly number[]): number | null {
  if (durations.length === 0) return null
  let total = 0
  for (const duration of durations) {
    if (!Number.isFinite(duration)) return null
    total += duration
  }
  return Number(total.toFixed(6))
}

/** 保存分镜卡前的段合计门禁；返回明确的人话错误，不修改任何镜头时长。 */
export function validateSegmentDurations(
  rule: VideoModelRule | null | undefined,
  durations: readonly number[],
  isFinal: boolean,
): string | null {
  if (!rule || typeof rule !== "object") return "出片模型规则未加载，无法校验时长，请刷新后重试"
  const min = rule.min_seconds
  const max = rule.max_seconds
  if (!isUsableSeconds(min) || !isUsableSeconds(max)) return "平台区间未加载，无法校验时长，请刷新后重试"

  if (rule.model !== "seedance25" && !isUsableSeconds(rule.target_seconds)) {
    return "固定目标未配置，无法校验时长，请刷新后重试"
  }

  const invalidShotIndex = durations.findIndex(
    (duration) =>
      !Number.isFinite(duration) ||
      duration < SHOT_DURATION_RANGE.min ||
      duration > SHOT_DURATION_RANGE.max,
  )
  if (invalidShotIndex >= 0) {
    return `第 ${invalidShotIndex + 1} 镜时长须在 ${SHOT_DURATION_RANGE.min}~${SHOT_DURATION_RANGE.max} 秒之间`
  }
  const total = sumShotDurations(durations)
  if (total === null) return "请至少保留一个镜头并填写有效时长"

  if (rule.model === "seedance25") {
    return total < min || total > max
      ? `本段合计 ${total} 秒不在平台区间 ${min}~${max} 秒内，请手动调整镜头时长`
      : null
  }

  const target = rule.target_seconds
  if (!isFinal && isUsableSeconds(target) && Math.abs(total - target) > 1e-6) {
    return `非尾段合计 ${total} 秒，必须精确 ${target} 秒，请手动调整镜头时长`
  }
  if (isFinal && (total < min || total > max)) {
    return `尾段合计 ${total} 秒不在平台区间 ${min}~${max} 秒内，请手动调整镜头时长`
  }
  return null
}

/** 灰栏三组子标题：逐字固定（契约 C-FRONTEND-VIDEO-MODEL@2），组件与单测共用一份 */
export const SEGMENT_NOTICE_TITLES = {
  mustSplit: "必须拆",
  tooShort: "过短，需补镜或并段",
  tooFragmentary: "偏碎，建议合并",
} as const

/** 灰栏三组的可读结构：组内保序，errors 组优先于 warnings 组 */
export interface SegmentNoticeGroups {
  /** 超上限必须拆 + 无法归类的兜底条目 */
  mustSplit: string[]
  /** 段过短（真错误，需补镜或并段） */
  tooShort: string[]
  /** 2.5 档的碎段区，建议合并 */
  tooFragmentary: string[]
}

/**
 * 把一次重判的 warnings / errors 分成三组供灰栏分标题渲染。
 * 顺序：errors 在前（阻断优先），warnings 在后；组内保持后端给的顺序。
 */
export function splitSegmentNotices(notices: VideoModelChapterNotices): SegmentNoticeGroups {
  const groups: SegmentNoticeGroups = { mustSplit: [], tooShort: [], tooFragmentary: [] }
  const ordered = [...(notices?.errors ?? []), ...(notices?.warnings ?? [])]
  for (const text of ordered) {
    if (text.includes("超过单段上限")) {
      groups.mustSplit.push(text)
    } else if (text.includes("过短")) {
      groups.tooShort.push(text)
    } else if (text.includes("偏碎")) {
      groups.tooFragmentary.push(text)
    } else {
      // 兜底：后端新加、尚未归类的段长条目仍要让人看见，归入「必须拆」组
      groups.mustSplit.push(text)
    }
  }
  return groups
}

/** 段长类条目的稳定锚词（后端保证逐字包含，前端不得用同义词替换） */
const SEGMENT_NOTICE_ANCHORS = ["超过单段上限", "过短", "偏碎"] as const

/**
 * 切换出片模型后，把上一套模型留下的段长类条目从灰栏里清掉。
 *
 * 只删同时满足「第」开头 + 含「段」+ 三锚词之一的条目；「已自动补齐…」
 * 「判断位」「台词占比」等其它说明原样保留且顺序不变——它们与新模型无关。
 */
export function stripSegmentNotices(warnings: readonly string[]): string[] {
  return warnings.filter((text) => {
    if (!text.startsWith("第")) return true
    if (!text.includes("段")) return true
    return !SEGMENT_NOTICE_ANCHORS.some((anchor) => text.includes(anchor))
  })
}

/**
 * 把 HTTP 响应的 `episodes`（键为章号字符串，字段名沿用后端响应）转成以正整数为键的内存状态。
 * 非正整数键与形状不对的条目一律跳过，绝不补造空数组。
 */
export function segmentNoticesByEp(
  episodes: Record<string, VideoModelChapterNotices> | null | undefined,
): Record<number, VideoModelChapterNotices> {
  const byEp: Record<number, VideoModelChapterNotices> = {}
  for (const [key, notices] of Object.entries(episodes ?? {})) {
    const ep = Number(key)
    if (!Number.isInteger(ep) || ep <= 0) continue
    byEp[ep] = {
      warnings: Array.isArray(notices?.warnings) ? [...notices.warnings] : [],
      errors: Array.isArray(notices?.errors) ? [...notices.errors] : [],
    }
  }
  return byEp
}