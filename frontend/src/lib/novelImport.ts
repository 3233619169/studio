/**
 * 导入原著的批次内核（纯函数）
 *
 * 后端 `POST /api/novel/upload` 一次只接受一个文件（C-HTTP-IMPORT@1），
 * 所以「用户一次选 N 个文件」必须由前端拆成 N 次**串行**请求：
 * - 第 1 个文件用用户选的方式（replace / append）；
 * - 第 2..N 个文件一律 append，这样「替换 + 多文件」= 只保留本次所选文件的拼接结果。
 *
 * 本模块只负责「算清楚要发几次、每次带什么方式、结果怎么汇报」，
 * 不做 IO、不碰 DOM、不拿 File 对象本身（只读 name / size）。
 */

/** 单个文件上限（后端硬限制，见 C-HTTP-IMPORT@1） */
export const IMPORT_MAX_BYTES = 25 * 1024 * 1024

/** 给 `<input accept>` 用的后缀串 */
export const IMPORT_ACCEPT = ".txt,.md,.docx"

const IMPORT_EXTENSIONS = [".txt", ".md", ".docx"] as const

export type ImportMode = "replace" | "append"

export type ImportRejectReason = "unsupported_type" | "too_large" | "empty"

/** planImport 的输入：只读文件名与字节数，任何浏览器对象都能满足 */
export interface ImportFileRef {
  name: string
  size: number
}

export interface ImportStep {
  fileName: string
  /** 实际发给后端的 mode：只有第一份能拿到用户选的方式 */
  mode: ImportMode
  /** 用户在文件选择器里的顺序（从 1 开始），用于稳定汇报顺序 */
  order: number
  /** 在原始 File[] 里的下标，调用方据此取 File 对象 */
  fileIndex: number
}

export interface ImportRejection {
  fileName: string
  reason: ImportRejectReason
  /** 面向用户的一句中文，可直接渲染 */
  message: string
  order: number
}

export interface ImportPlan {
  mode: ImportMode
  /** 真正要上传的文件，保持用户选择顺序 */
  steps: ImportStep[]
  /** 预检就失败、不会发请求的文件 */
  rejected: ImportRejection[]
  /** 选「替换」且剧目已有内容时必须先让用户再确认一次 */
  needsReplaceConfirm: boolean
}

export interface ImportFileResult {
  fileName: string
  order: number
  ok: boolean
  /** 后端判定为同一份文件：算成功，但没重复追加 */
  duplicate?: boolean
  words?: number | null
  /** 失败原因（一句中文） */
  error?: string
}

export interface ImportSummary {
  /** 没有任何文件掉队时为 true（全部成功且至少导入了一个） */
  ok: boolean
  /** 成功写入的文件数；duplicate 计入成功 */
  imported: number
  /** 本次一共想过要导入几个文件（含预检被拒的） */
  total: number
  /** 第一个没导成的文件名；全部成功时为空串 */
  failedFile: string
  /** 对应失败原因（一句中文）；全部成功时为空串 */
  reason: string
  /** 之前导过、这次没有重复追加的文件名 */
  duplicates: string[]
  /** 全部结束后当前原文的字数（取最后一次成功响应）；无从得知时为 null */
  words: number | null
  /** 可直接显示的一句中文结论 */
  message: string
}

/** 取小写后缀（含点）；没有后缀返回空串 */
export function extensionOf(name: string): string {
  const trimmed = name.trim()
  const dot = trimmed.lastIndexOf(".")
  if (dot <= 0 || dot === trimmed.length - 1) return ""
  return trimmed.slice(dot).toLowerCase()
}

export function isSupportedName(name: string): boolean {
  const extension = extensionOf(name)
  return (IMPORT_EXTENSIONS as readonly string[]).includes(extension)
}

/** 预检：返回 null 表示这个文件可以上传 */
export function rejectReasonOf(file: ImportFileRef): ImportRejectReason | null {
  if (!isSupportedName(file.name)) return "unsupported_type"
  if (file.size > IMPORT_MAX_BYTES) return "too_large"
  if (file.size <= 0) return "empty"
  return null
}

/** 预检失败原因 → 一句人话（R2.7：说清是哪个文件、什么原因） */
export function describeRejection(reason: ImportRejectReason, fileName: string): string {
  switch (reason) {
    case "unsupported_type":
      return `${fileName} 不是能导入的格式，只能选 .txt、.md、.docx`
    case "too_large":
      return `${fileName} 超过 25 MB，先拆小一点再导`
    case "empty":
      return `${fileName} 是空文件，里面没有文字`
    default:
      return `${fileName} 没法导入`
  }
}

/**
 * 把「多文件 × 替换/追加」拆成有序的上传计划。
 *
 * 关键规则（C-HTTP-IMPORT@1 第 1、2 条）：只有实际要上传的第一份用所选方式，
 * 其余全部 append —— 这样「替换 + 多文件」的最终结果才只含本次所选文件。
 * 预检被拒的文件不占「第一份」的位置：它后面第一个能上传的文件才拿用户选的方式。
 */
export function planImport(
  files: readonly ImportFileRef[],
  mode: ImportMode,
  hasExistingContent: boolean,
): ImportPlan {
  const steps: ImportStep[] = []
  const rejected: ImportRejection[] = []

  files.forEach((file, index) => {
    const order = index + 1
    const reason = rejectReasonOf(file)
    if (reason !== null) {
      rejected.push({
        fileName: file.name,
        reason,
        message: describeRejection(reason, file.name),
        order,
      })
      return
    }
    steps.push({
      fileName: file.name,
      // 第一份真正上传的文件才用用户选的方式
      mode: steps.length === 0 ? mode : "append",
      order,
      fileIndex: index,
    })
  })

  return {
    mode,
    steps,
    rejected,
    // 只有「替换」会动到已有内容，且必须有东西可导时才需要二次确认
    needsReplaceConfirm: mode === "replace" && hasExistingContent && steps.length > 0,
  }
}

interface Failure {
  fileName: string
  reason: string
  order: number
}

/**
 * 归并上传结果。
 *
 * 契约第 3 条要求「第 k 次失败时停止后续、保留前 k-1 次结果」，
 * 调用方在循环里 break 即可；本函数只按 order 找出排在最前的那个问题
 * （预检被拒的也可能排在前面），据此给出可读结论。
 */
export function summarizeImport(
  plan: ImportPlan,
  results: readonly ImportFileResult[],
): ImportSummary {
  const total = plan.steps.length + plan.rejected.length
  const succeeded = results.filter((result) => result.ok)
  const duplicates = succeeded
    .filter((result) => result.duplicate === true)
    .map((result) => result.fileName)

  // 结果按上传顺序排列，第一个 false 就是停下那一份
  const failedResult = results.find((result) => !result.ok)
  const firstRejected = plan.rejected[0]

  let failure: Failure | null = null
  if (firstRejected && (!failedResult || firstRejected.order < failedResult.order)) {
    failure = {
      fileName: firstRejected.fileName,
      reason: firstRejected.message,
      order: firstRejected.order,
    }
  } else if (failedResult) {
    failure = {
      fileName: failedResult.fileName,
      reason: failedResult.error?.trim() || "这个文件没导进去",
      order: failedResult.order,
    }
  }

  const lastSucceeded = succeeded[succeeded.length - 1]
  const words = lastSucceeded?.words ?? null
  const imported = succeeded.length
  const ok = failure === null && total > 0 && imported === plan.steps.length

  return {
    ok,
    imported,
    total,
    failedFile: failure?.fileName ?? "",
    reason: failure?.reason ?? "",
    duplicates,
    words,
    message: summaryMessage({ ok, imported, total, failure, duplicates }),
  }
}

function summaryMessage(input: {
  ok: boolean
  imported: number
  total: number
  failure: Failure | null
  duplicates: readonly string[]
}): string {
  const { ok, imported, total, failure, duplicates } = input
  if (total === 0) return "还没有选中文件"

  const duplicateNote =
    duplicates.length > 0 ? `（其中 ${duplicates.length} 个之前导过，没有重复加）` : ""

  if (ok) return `已导入 ${imported} 个文件${duplicateNote}`
  if (!failure) return `已导入 ${imported} 个文件${duplicateNote}`
  if (imported > 0) {
    return `已导入 ${imported} 个文件${duplicateNote}，${failure.fileName} 没导成：${failure.reason}`
  }
  return `${failure.fileName} 没导成：${failure.reason}`
}