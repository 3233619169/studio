import * as React from "react"
import { ClipboardCopy, ClipboardPaste, Loader2 } from "lucide-react"

import { api, normalizeRepeatReport, type ScriptRepeatReport } from "@/api/actions"
import type {
  ExternalAssetExport,
  ExternalImportResult,
  ExternalPlanExport,
  ExternalPromptMessage,
  ExternalScriptExport,
  ExternalStoryboardExport,
} from "@/api/streaming"
import { ApiError } from "@/api/http"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { FieldError, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"

export type ExternalResultKind = "asset" | "chapter-plan" | "script-draft" | "storyboard"

const KIND_TEXT: Record<ExternalResultKind, { title: string; exportHint: string; importHint: string }> = {
  asset: {
    title: "外部资产结果",
    exportHint: "先选「清单」或「提示词」，再复制给外部模型。清单阶段会带上本章剧本，提示词阶段只带清单内容。",
    importHint: "把外部模型返回的 JSONL 原样贴回来，一行一条；坏行会单独报出来，不影响其它条。提取模式支持多块结果连续粘贴多个 JSON 对象，直接贴进同一个导入框即可。",
  },
  "chapter-plan": {
    title: "外部章节计划",
    exportHint: "按批次复制给外部模型。第 1 批直接可用；第 2 批起请先填前面批次已产出的章数。",
    importHint: "把外部模型返回的 JSON 贴回来（只需 schema_version 与 chapters）。逐章校验，字段缺失会报错。",
  },
  "script-draft": {
    title: "外部剧本结果",
    exportHint: "复制的是本章剧本的完整 system + user，与引擎生成用的是同一份。粘贴出去的原文会一并带走，请注意场合。",
    importHint: "把外部模型返回的剧本 JSON 原样贴回来。引文必须逐字来自本章原文，缺字段或错字都会逐条报出，不会自动补。",
  },
  storyboard: {
    title: "外部分镜结果",
    exportHint: "复制的是本章分镜的完整 system + user，与引擎生成同一份，末尾额外说明镜头卡三键。剧本原文会一并带走，请注意场合。",
    importHint: "把外部模型返回的分镜 JSON 原样贴回来。镜号、时长、台词逐字、cast/is_combat/combat 三键都会逐条校验，不会自动补。",
  },
}

function messagesText(messages?: ExternalPromptMessage[]): string {
  return (messages || []).map((message) => message.content).join("\n\n")
}

/**
 * 从刚保存的剧本 JSON 里取动作拍判据的输入（repeat-check 的 analysis）：
 * 顶层含 scenes 就用顶层；有 analysis 子对象且含 scenes 就用子对象。
 * 解析不出（粘贴的不是 JSON）返回 null，调用方跳过这次检查——保存链路绝不因此报错。
 */
function scriptAnalysisOfRaw(raw: string): Record<string, unknown> | null {
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    return null
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return null
  const record = parsed as Record<string, unknown>
  const candidate = record.analysis
  if (
    typeof candidate === "object" &&
    candidate !== null &&
    !Array.isArray(candidate) &&
    Array.isArray((candidate as Record<string, unknown>).scenes)
  ) {
    return candidate as Record<string, unknown>
  }
  return Array.isArray(record.scenes) ? record : null
}

/**
 * 从失败响应里取出「逐条问题」：issues 数组、单条定位（position）、
 * 以及计划校验的 validation.errors。三类都可能同时出现，按序合并。
 */
export function issuesOf(error: unknown): string[] {
  if (!(error instanceof ApiError) || !error.body || typeof error.body !== "object") return []
  const record = error.body as Record<string, unknown>
  const out: string[] = []
  if (Array.isArray(record.issues)) {
    out.push(...record.issues.filter((item): item is string => typeof item === "string"))
  }
  const position = record.position
  if (position && typeof position === "object") {
    const data = position as Record<string, unknown>
    const line = Number(data.line || 0)
    const column = Number(data.column || 0)
    const snippet = typeof data.snippet === "string" ? data.snippet : ""
    if (line > 0) {
      out.push(`第 ${line} 行${column > 0 ? `第 ${column} 列` : ""}${snippet ? `：${snippet}` : ""}`)
    }
  }
  const validation = record.validation
  if (validation && typeof validation === "object") {
    const errors = (validation as Record<string, unknown>).errors
    if (Array.isArray(errors)) {
      out.push(...errors.filter((item): item is string => typeof item === "string"))
    }
  }
  return out
}

/** 失败响应里的「回喂文本」：一段可直接复制回外部模型的问题清单。 */
export function repairPromptOf(error: unknown): string {
  if (!(error instanceof ApiError) || !error.body || typeof error.body !== "object") return ""
  const value = (error.body as Record<string, unknown>).repair_prompt
  return typeof value === "string" ? value : ""
}

function warningsOf(error: unknown): string[] {
  if (!(error instanceof ApiError) || !error.body || typeof error.body !== "object") return []
  const value = (error.body as Record<string, unknown>).warnings
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : []
}

export interface ExternalResultDialogProps {
  kind: ExternalResultKind
  open: boolean
  onOpenChange: (open: boolean) => void
  dramaPath: string
  /** 资产 / 剧本阶段按章导入导出；计划阶段不用 */
  ep?: number
  /**
   * 打开时滚到哪一段：上段复制提示词 / 下段粘贴结果。
   * 两段始终同时渲染；这里只决定初始滚动位置，不切换可见内容。
   */
  initialMode?: "export" | "import"
  onImported?: (result: ExternalImportResult) => void
}

/**
 * 外部模型结果的统一出入口：一边展示可复制的 system+user，一边收粘贴结果。
 * 只负责「拿提示词 / 交原始文本 / 展示逐条错误」，落盘与校验全在后端。
 */
export function ExternalResultDialog({
  kind,
  open,
  onOpenChange,
  dramaPath,
  ep,
  initialMode = "export",
  onImported,
}: ExternalResultDialogProps) {
  const text = KIND_TEXT[kind]
  /** 下段（粘贴结果）的锚点：从导入入口打开时滚到这里 */
  const importSectionRef = React.useRef<HTMLElement | null>(null)
  const [assetStage, setAssetStage] = React.useState<"list" | "prompt">("list")
  const [loading, setLoading] = React.useState(false)
  const [error, setError] = React.useState("")
  const [copied, setCopied] = React.useState("")
  const [raw, setRaw] = React.useState("")
  const [issues, setIssues] = React.useState<string[]>([])
  const [notes, setNotes] = React.useState<string[]>([])
  const [assetExport, setAssetExport] = React.useState<ExternalAssetExport | null>(null)
  const [planExport, setPlanExport] = React.useState<ExternalPlanExport | null>(null)
  const [scriptExport, setScriptExport] = React.useState<ExternalScriptExport | null>(null)
  const [storyboardExport, setStoryboardExport] = React.useState<ExternalStoryboardExport | null>(null)
  const [repairPrompt, setRepairPrompt] = React.useState("")

  const [scriptEp, setScriptEp] = React.useState(ep ?? 1)
  const [result, setResult] = React.useState<ExternalImportResult | null>(null)
  /** 剧本保存后的动作拍检查结果：非阻断提示条展示；失败静默（绝不干扰保存） */
  const [repeatReport, setRepeatReport] = React.useState<ScriptRepeatReport | null>(null)

  React.useEffect(() => {
    if (!open) return
    setAssetStage("list")
    setError("")
    setCopied("")
    setRaw("")
    setIssues([])
    setNotes([])
    setResult(null)
    setAssetExport(null)
    setPlanExport(null)
    setScriptExport(null)
    setStoryboardExport(null)
    setRepairPrompt("")

    setScriptEp(ep ?? 1)
    setRepeatReport(null)
  }, [open, ep])

  // initialMode 只决定初始滚动位置：从「粘贴结果」入口点开时直接落到下段。
  React.useEffect(() => {
    if (!open || initialMode !== "import") return
    importSectionRef.current?.scrollIntoView({ block: "start" })
  }, [open, initialMode])

  const loadExport = React.useCallback(async () => {
    if (!open) return
    setLoading(true)
    setError("")
    try {
      if (kind === "chapter-plan") {
        setPlanExport(await api.exportChapterPlanMessages({
          dramaPath,

        }))
      } else if (kind === "script-draft") {
        setScriptExport(await api.exportScriptDraftMessages({
          dramaPath,
          chapter: scriptEp,
        }))
      } else if (kind === "storyboard") {
        setStoryboardExport(await api.exportStoryboardMessages({
          dramaPath,
          chapter: scriptEp,
        }))
      } else {
        setAssetExport(await api.exportAssetPrompt(dramaPath, ep ?? 1, assetStage))
      }
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "提示词导出失败")
    } finally {
      setLoading(false)
    }
  }, [open, kind, dramaPath, ep, assetStage, scriptEp])

  React.useEffect(() => {
    void loadExport()
  }, [loadExport])

  const copy = async (value: string, tag: string) => {
    try {
      await navigator.clipboard.writeText(value)
      setCopied(tag)
      setError("")
    } catch {
      setError("复制失败：浏览器拒绝了剪贴板访问，请手动全选复制")
    }
  }

  const submit = async () => {
    if (!raw.trim()) {
      setError("请先粘贴外部模型返回的内容")
      return
    }
    setLoading(true)
    setError("")
    setIssues([])
    setNotes([])
    setResult(null)
    setRepairPrompt("")
    try {
      const response = kind === "chapter-plan"
        ? await api.importChapterPlan(dramaPath, raw)
        : kind === "script-draft"
          ? await api.importScriptDraft({ project: dramaPath, chapter: scriptEp, raw })
          : kind === "storyboard"
            ? await api.importStoryboardResult({ project: dramaPath, chapter: scriptEp, raw })
            : await api.importAssetResult({
                project: dramaPath,
                chapter: ep ?? 1,
                stage: assetStage,
                raw,
              })
      setResult(response)
      setIssues(response.issues || [])
      setNotes(response.notes || [])
      onImported?.(response)
      // 剧本保存成功的顺路批（C-BIBLE-INJECT@1）：把刚保存的剧本 JSON 喂给动作拍
      // 重复判据。解析不出或请求失败都静默——检查是增强，绝不干扰已经成功的保存。
      if (kind === "script-draft") {
        setRepeatReport(null)
        const analysis = scriptAnalysisOfRaw(raw)
        if (analysis) {
          void api.checkScriptRepeat(dramaPath, analysis)
            .then((check) => {
              const report = check.ok ? normalizeRepeatReport(check.report) : null
              if (report) setRepeatReport(report)
            })
            .catch(() => undefined)
        }
      }
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "导入失败")
      setIssues(issuesOf(exc))
      setNotes(warningsOf(exc))
      setRepairPrompt(repairPromptOf(exc))
    } finally {
      setLoading(false)
    }
  }

  const exportEmpty = kind === "chapter-plan"
    ? !planExport?.batches?.length
    : kind === "script-draft"
      ? !scriptExport?.messages?.length
      : kind === "storyboard"
        ? !storyboardExport?.messages?.length
        : assetStage === "list"
          ? !assetExport?.messages?.length && !assetExport?.batches?.length
          : !assetExport?.batches?.length
  const markerHash = result?.marker?.sha256
    || (result?.plan as { _meta?: { imported_external?: { sha256_of_input?: string } } } | undefined)
      ?._meta?.imported_external?.sha256_of_input
    || ""

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[88dvh] max-w-4xl flex-col gap-4 overflow-hidden">
        <DialogHeader className="pb-1">
          <DialogTitle>
            <span className="text-ui-title">{text.title}</span>
          </DialogTitle>
          <DialogDescription>
            <span className="text-ui-label">
              上段复制提示词给外部模型；下段把模型返回的结果贴回来，按契约逐条校验。
            </span>
          </DialogDescription>
        </DialogHeader>

        {error ? (
          <div className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-ui-label text-destructive">
            {error}
          </div>
        ) : null}

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1">
          <section className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex items-center gap-2 text-ui-label font-medium">
                <ClipboardCopy className="size-3.5 text-muted-foreground" />
                ① 复制提示词
              </div>
              {loading ? <Loader2 className="size-4 animate-spin text-muted-foreground" /> : null}
              <div className="ml-auto flex items-center gap-1">
                {kind === "asset" ? (
                  <>
                    <Button
                      size="xs"
                      variant={assetStage === "list" ? "default" : "outline"}
                      onClick={() => setAssetStage("list")}
                    >
                      资产清单
                    </Button>
                    <Button
                      size="xs"
                      variant={assetStage === "prompt" ? "default" : "outline"}
                      onClick={() => setAssetStage("prompt")}
                    >
                      资产提示词
                    </Button>
                  </>
                ) : null}
                <Button size="xs" variant="outline" onClick={() => void loadExport()} disabled={loading}>
                  重新加载
                </Button>
              </div>
            </div>
            <div className="text-ui-label text-muted-foreground">{text.exportHint}</div>

            <div className="space-y-3">
            {kind === "chapter-plan" && planExport ? (
              <div className="flex flex-wrap items-end gap-3">

                <div className="text-ui-label text-muted-foreground">
                  {planExport.batches[0]?.prior_chapters
                    ? `前 ${planExport.batches[0].prior_chapters} 章已按已保存计划计入（上一章出口：${planExport.batches[0].prior_exit || "未填"}）`
                    : "从第 1 章起（无前面批次）"}
                </div>
              </div>
            ) : null}

            {kind === "script-draft" || kind === "storyboard" ? (
              <div className="text-ui-label">
                <FieldLabel htmlFor="external-export-ep" className="mb-1 text-ui-label leading-normal text-muted-foreground">
                  章号
                </FieldLabel>
                <Input
                  id="external-export-ep"
                  type="number"
                  min={1}
                  className="h-8 w-24"
                  value={scriptEp}
                  onChange={(event) => setScriptEp(Math.max(1, Number(event.target.value) || 1))}
                />
              </div>
            ) : null}

            {kind === "asset" && assetStage === "list" && assetExport?.messages && !(assetExport.batches && assetExport.batches.length > 1) ? (
              <div className="space-y-2">
                <div className="text-ui-label text-muted-foreground">
                  {`system ${assetExport.chars?.system ?? 0} 字 · user ${assetExport.chars?.user ?? 0} 字 · 合计 ${assetExport.chars?.total ?? 0} 字`}
                </div>
                <div className="text-ui-label text-muted-foreground">
                  {`含原著原文 ${assetExport.source_included_chars ?? 0} 字（原文共 ${assetExport.source_chars ?? 0} 字${assetExport.source_truncated ? "，已截断到 16000 字" : ""}）`}
                </div>
                <div className="max-h-[42dvh] space-y-2 overflow-y-auto rounded-md border border-border bg-muted/30 p-3">
                  {assetExport.messages.map((message, index) => (
                    <div key={`${message.role}-${index}`} className="space-y-1">
                      <div className="text-ui-label font-medium text-muted-foreground">{message.role}</div>
                      <pre className="whitespace-pre-wrap break-words font-mono text-ui-label">{message.content}</pre>
                    </div>
                  ))}
                </div>
                <Button size="sm" onClick={() => void copy(messagesText(assetExport.messages), "list")}>
                  <ClipboardCopy className="mr-1" />
                  {copied === "list" ? "已复制" : "复制完整提示词"}
                </Button>
              </div>
            ) : null}

            {kind === "asset" && assetStage === "list" && assetExport?.batches && assetExport.batches.length > 1 ? (
              <div className="space-y-3">
                {assetExport.batches.map((batch, idx) => {
                  const batchKey = `${batch.batch}-${batch.chunk_index ?? idx + 1}`
                  const totalChars = typeof batch.chars === "number" ? batch.chars : batch.chars.total
                  const chunkTotal = batch.chunk_total ?? assetExport?.batches?.length ?? idx + 1
                  return (
                    <div key={batchKey} className="space-y-2 rounded-md border border-border p-3">
                      <div className="text-ui-label text-muted-foreground">
                        {`${batch.batch} · 第 ${batch.chunk_index ?? idx + 1}/${chunkTotal} 块 · 合计 ${totalChars} 字`}
                      </div>
                      <div className="max-h-[30dvh] overflow-y-auto rounded-md bg-muted/30 p-2">
                        {batch.messages.map((message, index) => (
                          <pre
                            key={`${message.role}-${index}`}
                            className="whitespace-pre-wrap break-words font-mono text-ui-label"
                          >
                            {message.content}
                          </pre>
                        ))}
                      </div>
                      <Button size="sm" onClick={() => void copy(messagesText(batch.messages), batchKey)}>
                        <ClipboardCopy className="mr-1" />
                        {copied === batchKey ? "已复制" : "复制这一批"}
                      </Button>
                    </div>
                  )
                })}
                {(assetExport.notes || []).map((note) => (
                  <div key={note} className="text-ui-label text-muted-foreground">{note}</div>
                ))}
              </div>
            ) : null}

            {kind === "asset" && assetStage === "prompt" && assetExport?.batches?.length ? (
              <div className="space-y-3">
                {assetExport.batches.map((batch) => (
                  <div key={batch.batch} className="space-y-2 rounded-md border border-border p-3">
                    <div className="text-ui-label text-muted-foreground">
                      {`${batch.batch} · ${batch.codes.join("、")} · 合计 ${typeof batch.chars === "number" ? batch.chars : batch.chars.total} 字`}
                    </div>
                    <div className="max-h-[30dvh] overflow-y-auto rounded-md bg-muted/30 p-2">
                      {batch.messages.map((message, index) => (
                        <pre
                          key={`${message.role}-${index}`}
                          className="whitespace-pre-wrap break-words font-mono text-ui-label"
                        >
                          {message.content}
                        </pre>
                      ))}
                    </div>
                    <Button size="sm" onClick={() => void copy(messagesText(batch.messages), batch.batch)}>
                      <ClipboardCopy className="mr-1" />
                      {copied === batch.batch ? "已复制" : "复制这一批"}
                    </Button>
                  </div>
                ))}
                {(assetExport.notes || []).map((note) => (
                  <div key={note} className="text-ui-label text-muted-foreground">{note}</div>
                ))}
              </div>
            ) : null}

            {kind === "chapter-plan" && planExport?.batches?.length ? (
              <div className="space-y-2">
                <div className="text-ui-label text-muted-foreground">
                  {`本章提示词消息 · 预计从 CH-${String(planExport.batches[0].first_chapter).padStart(3, "0")} 起 · 合计 ${planExport.batches[0].chars.total} 字`}
                </div>
                <div className="max-h-[42dvh] overflow-y-auto rounded-md border border-border bg-muted/30 p-3">
                  {planExport.batches[0].messages.map((message, index) => (
                    <div key={`${message.role}-${index}`} className="space-y-1">
                      <div className="text-ui-label font-medium text-muted-foreground">{message.role}</div>
                      <pre className="whitespace-pre-wrap break-words font-mono text-ui-label">{message.content}</pre>
                    </div>
                  ))}
                </div>
                <Button size="sm" onClick={() => void copy(messagesText(planExport.batches[0].messages), "plan")}>
                  <ClipboardCopy className="mr-1" />
                  {copied === "plan" ? "已复制" : "复制这一批"}
                </Button>
                <div className="text-ui-label text-muted-foreground">{planExport.note}</div>
              </div>
            ) : null}

            {kind === "script-draft" && scriptExport?.messages?.length ? (
              <div className="space-y-2">
                <div className="text-ui-label text-muted-foreground">
                  {`第 ${scriptExport.chapter} 章 · system ${scriptExport.chars?.system ?? 0} 字 · user ${scriptExport.chars?.user ?? 0} 字 · 合计 ${scriptExport.chars?.total ?? 0} 字`}
                </div>
                <div className="text-ui-label text-muted-foreground">
                  {`含原著原文 ${scriptExport.source_included_chars ?? 0} 字（本章原文共 ${scriptExport.source_chars ?? 0} 字${scriptExport.source_truncated ? "，中段已压缩" : ""}）`}
                </div>
                <div className="max-h-[42dvh] space-y-2 overflow-y-auto rounded-md border border-border bg-muted/30 p-3">
                  {scriptExport.messages.map((message, index) => (
                    <div key={`${message.role}-${index}`} className="space-y-1">
                      <div className="text-ui-label font-medium text-muted-foreground">{message.role}</div>
                      <pre className="whitespace-pre-wrap break-words font-mono text-ui-label">{message.content}</pre>
                    </div>
                  ))}
                </div>
                <Button size="sm" onClick={() => void copy(messagesText(scriptExport.messages), "script")}>
                  <ClipboardCopy className="mr-1" />
                  {copied === "script" ? "已复制" : "复制完整提示词"}
                </Button>
                <div className="text-ui-label text-muted-foreground">{scriptExport.note}</div>
              </div>
            ) : null}

            {kind === "storyboard" && storyboardExport?.messages?.length ? (
              <div className="space-y-2">
                <div className="text-ui-label text-muted-foreground">
                  {`第 ${storyboardExport.chapter} 章 · system ${storyboardExport.chars?.system ?? 0} 字 · user ${storyboardExport.chars?.user ?? 0} 字 · 合计 ${storyboardExport.chars?.total ?? 0} 字`}
                </div>
                <div className="text-ui-label text-muted-foreground">
                  {`剧本原文 ${storyboardExport.source_included_chars ?? 0} 字（本章剧本共 ${storyboardExport.source_chars ?? 0} 字${storyboardExport.source_truncated ? "，已截断到 16000 字" : ""}；占 user 提示词 ${Math.round((storyboardExport.source_ratio ?? 0) * 100)}%）`}
                </div>
                <div className="max-h-[42dvh] space-y-2 overflow-y-auto rounded-md border border-border bg-muted/30 p-3">
                  {storyboardExport.messages.map((message, index) => (
                    <div key={`${message.role}-${index}`} className="space-y-1">
                      <div className="text-ui-label font-medium text-muted-foreground">{message.role}</div>
                      <pre className="whitespace-pre-wrap break-words font-mono text-ui-label">{message.content}</pre>
                    </div>
                  ))}
                </div>
                <Button size="sm" onClick={() => void copy(messagesText(storyboardExport.messages), "storyboard")}>
                  <ClipboardCopy className="mr-1" />
                  {copied === "storyboard" ? "已复制" : "复制完整提示词"}
                </Button>
                <div className="text-ui-label text-muted-foreground">{storyboardExport.note}</div>
              </div>
            ) : null}

            {!loading && exportEmpty ? (
              <div className="text-ui-label text-muted-foreground">
                {kind === "asset" && assetStage === "prompt"
                  ? "本章没有待填的提示词字段：清单里的资产块都已有内容，这一步跳过，不是失败。"
                  : "没有可导出的内容。"}
              </div>
            ) : null}
            </div>
          </section>

          <div className="border-t border-border" />

          <section ref={importSectionRef} className="space-y-2">
            <div className="flex items-center gap-2 text-ui-label font-medium">
              <ClipboardPaste className="size-3.5 text-muted-foreground" />
              ② 粘贴结果
            </div>
            <div className="text-ui-label text-muted-foreground">{text.importHint}</div>
            {kind === "script-draft" || kind === "storyboard" ? (
              <div className="flex items-center gap-2 text-ui-label">
                <FieldLabel htmlFor="external-import-ep" className="text-ui-label leading-normal text-muted-foreground">
                  章号
                </FieldLabel>
                <Input
                  id="external-import-ep"
                  type="number"
                  min={1}
                  className="h-8 w-24"
                  value={scriptEp}
                  onChange={(event) => setScriptEp(Math.max(1, Number(event.target.value) || 1))}
                />
              </div>
            ) : null}
            <Textarea
              id="external-raw"
              aria-label="粘贴外部模型返回的结果"
              aria-invalid={issues.length > 0}
              aria-describedby={issues.length > 0 ? "external-import-issues" : undefined}
              className="min-h-[220px] resize-y font-mono text-ui-label"
              placeholder={kind === "chapter-plan"
                ? '{"schema_version":4,"chapters":[...]}'
                : kind === "script-draft"
                  ? '{"schema_version":2,"title":"...","source_map":[...],"characters":[...],"scenes":[...]}'
                  : kind === "storyboard"
                    ? '{"title":"...","hook":"...","shots":[{"no":1,"size":"中景","angle":"平视","move":"缓推","dur":4.4,...}]}'
                    : '{"kind":"character","name":"沈青","role_tag":"女主"}'}
              value={raw}
              onChange={(event) => setRaw(event.target.value)}
            />
            {result ? (
              <div className="space-y-1 rounded-md border border-border bg-muted/30 px-3 py-2 text-ui-label">
                {kind === "chapter-plan" ? (
                  <div>
                    {`计划已保存并通过校验（共 ${
                      Array.isArray((result.plan as { chapters?: unknown[] } | undefined)?.chapters)
                        ? ((result.plan as { chapters: unknown[] }).chapters.length)
                        : 0
                    } 章）`}
                  </div>
                ) : kind === "script-draft" ? (
                  <div>
                    {`第 ${result.chapter ?? scriptEp} 章剧本已导入 · ${result.chars?.script ?? 0} 字`}
                  </div>
                ) : kind === "storyboard" ? (
                  <div>{`第 ${result.chapter ?? scriptEp} 章分镜已写入 ${result.written_shots ?? result.written ?? 0} 镜 · model 已更新`}</div>
                ) : (
                  <div>{`写入 ${result.written ?? 0} 条 · 失败 ${result.skipped ?? 0} 条`}</div>
                )}
                {markerHash ? (
                  <div className="text-muted-foreground">{`来源标记：${result.marker?.ledger || "章节计划 _meta"} · ${markerHash.slice(0, 12)}…`}</div>
                ) : null}
                {kind === "script-draft" && result.warnings?.length
                  ? result.warnings.slice(0, 5).map((warning, index) => (
                      <div key={`warning-${index}`} className="text-muted-foreground">{`已自动规范化：${warning}`}</div>
                    ))
                  : null}
              </div>
            ) : null}
            {kind === "script-draft" && repeatReport ? (
              <div className="space-y-1 rounded-md border border-border bg-muted/30 px-3 py-2 text-ui-label">
                <div>
                  {repeatReport.window_repeats.length + repeatReport.flat_runs.length > 0
                    ? `动作拍检查：${repeatReport.window_repeats.length} 处重复、${repeatReport.flat_runs.length} 段单一语料（共 ${repeatReport.budget.action_beats} 个动作拍，约 ${Math.round(repeatReport.budget.estimated_seconds)} 秒）`
                    : `动作拍检查：共 ${repeatReport.budget.action_beats} 个动作拍，没有发现重复或单一语料`}
                </div>
                {repeatReport.window_repeats.length + repeatReport.flat_runs.length > 0 ? (
                  <details>
                    <summary className="cursor-pointer text-muted-foreground">展开明细</summary>
                    <ul className="mt-1 max-h-40 space-y-1 overflow-y-auto text-muted-foreground">
                      {repeatReport.window_repeats.map((item, index) => (
                        <li key={`repeat-${index}`}>
                          {`第 ${item.scene} 场第 ${item.index} 拍：动词「${item.verb}」在近 3 拍内重复${item.text ? `——${item.text}` : ""}`}
                        </li>
                      ))}
                      {repeatReport.flat_runs.map((item, index) => (
                        <li key={`flat-${index}`}>
                          {`第 ${item.scene} 场第 ${item.start} 拍起连续 ${item.length} 拍同一${item.dimension === "verb" ? "动词" : "宾语"}（单一语料）`}
                        </li>
                      ))}
                    </ul>
                  </details>
                ) : null}
                <div className="text-muted-foreground">这只是提示，不影响已保存的剧本；要改动作拍回到剧本再调整。</div>
              </div>
            ) : null}
            {issues.length ? (
              <FieldError
                id="external-import-issues"
                className="space-y-1 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-ui-label"
              >
                <div className="text-ui-label font-medium text-destructive">{`逐条问题（${result?.total_issues ?? issues.length}）`}</div>
                <ul className="max-h-40 space-y-1 overflow-y-auto text-ui-label text-destructive">
                  {issues.map((issue, index) => (
                    <li key={`${index}-${issue}`}>{issue}</li>
                  ))}
                </ul>
              </FieldError>
            ) : null}
            {repairPrompt ? (
              <div className="space-y-1 rounded-md border border-border bg-background px-3 py-2">
                <div className="flex items-center justify-between gap-2">
                  <div className="text-ui-label font-medium">把下面这段贴回外部模型</div>
                  <Button size="xs" variant="outline" onClick={() => void copy(repairPrompt, "repair")}>
                    <ClipboardCopy className="mr-1" />
                    {copied === "repair" ? "已复制" : "复制"}
                  </Button>
                </div>
                <pre className="max-h-40 overflow-y-auto whitespace-pre-wrap break-words font-mono text-ui-label text-muted-foreground">
                  {repairPrompt}
                </pre>
              </div>
            ) : null}
            {notes.map((note) => (
              <div key={note} className="text-ui-label text-muted-foreground">{note}</div>
            ))}
          </section>
        </div>

        <DialogFooter className="-mx-6 -mb-6 mt-2 border-t border-border/60 bg-muted/20 px-6 py-3.5 rounded-b-2xl sm:justify-end items-center gap-2">
          <Button variant="ghost" onClick={() => onOpenChange(false)}>关闭</Button>
          <Button onClick={() => void submit()} disabled={loading} className="shadow-xs">导入</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
