import * as React from "react"
import { AlertTriangle, CheckCircle2, FileText, Upload, XCircle } from "lucide-react"

import { api } from "@/api/actions"
import { describeRequestError } from "@/api/http"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group"
import { Spinner } from "@/components/ui/spinner"
import { cn } from "@/lib/utils"
import {
  IMPORT_ACCEPT,
  planImport,
  summarizeImport,
  type ImportFileResult,
  type ImportMode,
  type ImportSummary,
} from "@/lib/novelImport"

export interface ImportNovelPanelProps {
  /** 弹窗开关：由页面「剧本管理 / 导入章节」控制 */
  open: boolean
  dramaName: string
  /** 剧目目录（后端 project 参数） */
  project: string
  /** 剧目已有原文 / 章节计划 / 剧本任一内容：选「替换」时必须二次确认 */
  hasExistingContent: boolean
  /** 全部结束后回调：imported > 0 时调用，页面据此刷新章节数 */
  onImported: (summary: ImportSummary) => void
  /** 导入进行中/结束：页面据此禁用「开始」，避免边导边读旧章节 */
  onBusyChange?: (busy: boolean) => void
  onClose: () => void
}

type RowStage = "pending" | "uploading" | "ok" | "failed"

interface RowState {
  order: number
  fileName: string
  mode: ImportMode
  stage: RowStage
  note: string
}

/** 模式对应的后果说明（R2.4：选中后必须有一句直白说明） */
const MODE_COPY: Record<ImportMode, { label: string; hint: string }> = {
  append: {
    label: "追加（推荐）",
    hint: "把新章节接在原文最后。已经生成好的章节计划和写好的剧本都不会动。",
  },
  replace: {
    label: "替换",
    hint: "只保留这次选的文件。原来的章节计划、章节和写好的剧本都会失效。",
  },
}

function formatSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`
  return `${bytes} 字节`
}

/**
 * 导入章节弹窗：由「剧本管理」卡头或空态「导入原著」触发。
 *
 * 多文件按 C-HTTP-IMPORT@1 的规则串行上传：第 1 个用所选方式，其余一律追加；
 * 中途失败就停下并保留前面已导入的文件。逐文件给出成功 / 失败说明。
 */
export function ImportNovelPanel({
  open,
  dramaName,
  project,
  hasExistingContent,
  onImported,
  onBusyChange,
  onClose,
}: ImportNovelPanelProps) {
  const inputRef = React.useRef<HTMLInputElement | null>(null)
  const uploadingRef = React.useRef(false)

  const [files, setFiles] = React.useState<File[]>([])
  const [mode, setMode] = React.useState<ImportMode>("append")
  const [rows, setRows] = React.useState<RowState[]>([])
  const [running, setRunning] = React.useState(false)
  const [confirming, setConfirming] = React.useState(false)
  const [confirmedReplace, setConfirmedReplace] = React.useState(false)
  const [summary, setSummary] = React.useState<ImportSummary | null>(null)

  // 页面用这个信号禁用「开始」：导入没结束就发起生成会读到旧章节
  React.useEffect(() => {
    onBusyChange?.(running)
  }, [running, onBusyChange])

  const plan = React.useMemo(
    () => planImport(files.map((file) => ({ name: file.name, size: file.size })), mode, hasExistingContent),
    [files, mode, hasExistingContent],
  )

  const resetOutcome = React.useCallback(() => {
    setRows([])
    setSummary(null)
    setConfirming(false)
    setConfirmedReplace(false)
  }, [])

  const handlePick = React.useCallback(
    (event: React.ChangeEvent<HTMLInputElement>) => {
      const picked = Array.from(event.target.files ?? [])
      setFiles(picked)
      resetOutcome()
      // 允许再次选同一个文件：不清空 value 浏览器不会触发 change
      event.target.value = ""
    },
    [resetOutcome],
  )

  const handleModeChange = React.useCallback(
    (next: ImportMode) => {
      setMode(next)
      resetOutcome()
    },
    [resetOutcome],
  )

  const upload = React.useCallback(async () => {
    if (uploadingRef.current) return
    const steps = plan.steps
    if (steps.length === 0) return

    uploadingRef.current = true
    setRunning(true)
    setConfirming(false)
    setSummary(null)
    setRows(
      steps.map((step) => ({
        order: step.order,
        fileName: step.fileName,
        mode: step.mode,
        stage: "pending",
        note: "",
      })),
    )

    const results: ImportFileResult[] = []
    for (const step of steps) {
      const file = files[step.fileIndex]
      if (!file) continue

      setRows((current) =>
        current.map((row) => (row.order === step.order ? { ...row, stage: "uploading" } : row)),
      )

      try {
        const response = await api.uploadNovel(file, project, step.mode)
        const duplicate = response.duplicate === true
        results.push({
          fileName: step.fileName,
          order: step.order,
          ok: true,
          duplicate,
          words: response.words ?? null,
        })
        setRows((current) =>
          current.map((row) =>
            row.order === step.order
              ? {
                  ...row,
                  stage: "ok",
                  note: duplicate
                    ? response.message || "之前导过，没有重复加"
                    : response.message || "导好了",
                }
              : row,
          ),
        )
      } catch (error) {
        const reason = describeRequestError(error)
        results.push({
          fileName: step.fileName,
          order: step.order,
          ok: false,
          error: reason,
        })
        setRows((current) =>
          current.map((row) =>
            row.order === step.order ? { ...row, stage: "failed", note: reason } : row,
          ),
        )
        // 契约第 3 条：失败即停，后面的文件不再上传
        break
      }
    }

    const nextSummary = summarizeImport(plan, results)
    setSummary(nextSummary)
    setRunning(false)
    uploadingRef.current = false

    // 只要有一份成功就刷新章节数（失败的文件不拦着已经导入的内容生效）
    if (nextSummary.imported > 0) onImported(nextSummary)
  }, [files, onImported, plan, project])

  const handlePrimary = React.useCallback(() => {
    if (running || plan.steps.length === 0) return
    if (plan.needsReplaceConfirm && !confirmedReplace) {
      setConfirming(true)
      return
    }
    void upload()
  }, [confirmedReplace, plan.needsReplaceConfirm, plan.steps.length, running, upload])

  const handleConfirmReplace = React.useCallback(() => {
    setConfirmedReplace(true)
    setConfirming(false)
    void upload()
  }, [upload])

  const uploadingRow = rows.find((row) => row.stage === "uploading")
  const doneCount = rows.filter((row) => row.stage === "ok" || row.stage === "failed").length

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next && !running) onClose() }}>
      <DialogContent className="flex max-h-[85dvh] max-w-2xl flex-col gap-4 overflow-hidden">
        <DialogHeader>
          <DialogTitle>导入章节</DialogTitle>
          <DialogDescription>
            {`给《${dramaName}》导入章节：可以一次选多个文件，会按你选的顺序一个一个导进去。`}
          </DialogDescription>
        </DialogHeader>
        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto pr-1">
      <input
        ref={inputRef}
        type="file"
        multiple
        accept={IMPORT_ACCEPT}
        onChange={handlePick}
        className="hidden"
        aria-label="选择原著文件"
      />

      <div className="flex min-w-0 items-center gap-3">
        <Button variant="outline" onClick={() => inputRef.current?.click()} disabled={running}>
          <Upload />
          选择文件
        </Button>
        <p className="text-muted-foreground text-ui-label min-w-0 truncate">支持 .txt、.md、.docx，单个文件不超过 25 MB。</p>
      </div>

      {files.length === 0 ? (
        <div className="border-border text-muted-foreground rounded-lg border border-dashed px-4 py-6 text-center text-ui-label">
          还没有选文件。
        </div>
      ) : (
        <ul className="flex flex-col gap-2">
          {files.map((file, index) => {
            const order = index + 1
            const rejected = plan.rejected.find((item) => item.order === order)
            return (
              <li
                key={`${file.name}-${order}`}
                className="border-border flex min-w-0 items-start gap-3 rounded-lg border px-3 py-2"
              >
                <FileText className="text-muted-foreground mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <div className="min-w-0 flex-1 flex flex-col gap-0.5">
                  <p className="text-ui-label min-w-0 truncate font-medium">{file.name}</p>
                  <p
                    className={cn(
                      "text-ui-label",
                      rejected ? "text-destructive" : "text-muted-foreground",
                    )}
                  >
                    {rejected ? rejected.message : formatSize(file.size)}
                  </p>
                </div>
              </li>
            )
          })}
        </ul>
      )}

      <div className="min-w-0 flex flex-col gap-2">
        <p className="text-ui-label font-medium text-foreground">怎么处理这次的文件</p>
        <RadioGroup
          value={mode}
          onValueChange={(val) => handleModeChange(val as ImportMode)}
          disabled={running}
          aria-label="导入方式"
          className="grid min-w-0 grid-cols-2 gap-3"
        >
          {(Object.keys(MODE_COPY) as ImportMode[]).map((value) => {
            const copy = MODE_COPY[value]
            const checked = mode === value
            return (
              <label
                key={value}
                className={cn(
                  "flex items-start gap-3 rounded-lg border p-3.5 text-left transition-colors cursor-pointer",
                  checked
                    ? "border-primary bg-primary/5 shadow-2xs"
                    : "border-border hover:bg-muted/30 hover:border-primary/40",
                  running && "pointer-events-none opacity-60"
                )}
              >
                <RadioGroupItem value={value} className="mt-0.5" />
                <div className="flex min-w-0 flex-1 flex-col gap-1">
                  <div className="flex items-center gap-2">
                    <span className="text-ui-label font-semibold">{copy.label}</span>
                    {checked ? (
                      <Badge variant="info" size="sm">
                        已选
                      </Badge>
                    ) : null}
                  </div>
                  <p className="text-muted-foreground text-ui-label leading-relaxed">{copy.hint}</p>
                </div>
              </label>
            )
          })}
        </RadioGroup>
      </div>

      {confirming ? (
        <Alert variant="destructive">
          <AlertTriangle />
          <AlertTitle>替换会把已有内容换掉</AlertTitle>
          <AlertDescription className="text-ui-label">
            这个剧目已经有内容了。选「替换」后，原来的章节计划、章节和写好的剧本都会失效。
            <span className="mt-2 flex flex-nowrap gap-2">
              <Button size="sm" variant="outline" onClick={handleConfirmReplace}>
                确定替换
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>
                先不换
              </Button>
            </span>
          </AlertDescription>
        </Alert>
      ) : null}

      {rows.length > 0 ? (
        <ul className="flex flex-col gap-2" aria-live="polite">
          {rows.map((row) => (
            <li
              key={`row-${row.order}`}
              className="border-border flex min-w-0 items-start gap-3 rounded-lg border px-3 py-2"
            >
              <span className="mt-0.5 shrink-0" aria-hidden="true">
                {row.stage === "ok" ? (
                  <CheckCircle2 className="text-success size-4" />
                ) : row.stage === "failed" ? (
                  <XCircle className="text-destructive size-4" />
                ) : row.stage === "uploading" ? (
                  <Spinner className="size-4" />
                ) : (
                  <FileText className="text-muted-foreground size-4" />
                )}
              </span>
              <div className="min-w-0 flex-1 flex flex-col gap-0.5">
                <p className="text-ui-label min-w-0 truncate font-medium">
                  {row.fileName}
                  <span className="text-muted-foreground font-normal">
                    {` · 按${row.mode === "replace" ? "替换" : "追加"}导入`}
                  </span>
                </p>
                <p
                  className={cn(
                    "text-ui-label",
                    row.stage === "failed" ? "text-destructive" : "text-muted-foreground",
                  )}
                >
                  {row.stage === "pending"
                    ? "等着导入"
                    : row.stage === "uploading"
                      ? "正在导入…"
                      : row.note}
                </p>
              </div>
            </li>
          ))}
        </ul>
      ) : null}

      {summary ? (
        <Alert variant={summary.ok ? "success" : "destructive"} role="status">
          {summary.ok ? <CheckCircle2 /> : <AlertTriangle />}
          <AlertTitle>{summary.ok ? "导入完成" : "有文件没导成"}</AlertTitle>
          <AlertDescription className="text-ui-label">{summary.message}</AlertDescription>
        </Alert>
      ) : null}

      <div className="flex min-w-0 items-center justify-between gap-3">
        <p className="text-muted-foreground text-ui-label min-w-0 truncate">
          {running
            ? `正在导入第 ${doneCount + 1}/${plan.steps.length} 个…`
            : `${plan.steps.length} 个文件可以导入${plan.rejected.length > 0 ? `，${plan.rejected.length} 个要先修好` : ""}`}
        </p>
        <div className="flex shrink-0 items-center gap-2">
          <Button variant="ghost" onClick={onClose} disabled={running}>
            关闭
          </Button>
          <Button onClick={handlePrimary} disabled={running || plan.steps.length === 0}>
            {running ? (
              <>
                <Spinner />
                正在导入…
              </>
            ) : (
              "开始导入"
            )}
          </Button>
        </div>
      </div>

      {uploadingRow ? (
        <p className="sr-only" role="status">
          {`正在导入 ${uploadingRow.fileName}`}
        </p>
      ) : null}
        </div>
      </DialogContent>
    </Dialog>
  )
}