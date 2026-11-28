import { Code2, Copy, Cpu, Play, Sliders, Terminal } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import type { DictionaryItem, PromptTestRunResponse, PromptVariable, StyleTestRunResponse } from "@/types"
import { EmptyBlock } from "@/components/prompts/PromptSharedPrimitives"
import { PromptDictSandbox } from "./PromptDictSandbox"
import { PromptStyleSandbox } from "./PromptStyleSandbox"
import type { StyleSandboxDraft } from "./PromptStyleSandbox"
import { SandboxSection, SANDBOX_CTA_CLASS, SANDBOX_FOOTER_CLASS, SANDBOX_INPUT_CLASS } from "./sandboxSection"
import type { DryRunSegment, PreviewSegment } from "./promptDiff"

export type { StyleSandboxDraft }

export interface PromptSandboxPanelProps {
  selectedType: "prompt" | "dictionary" | "style"
  // ---- 指令沙箱：模型覆盖与变量注入 ----
  sandboxVars: Record<string, string>
  onSandboxVarChange: (key: string, value: string) => void
  variableSpecs: PromptVariable[]
  showAllVars: boolean
  onToggleAllVars: () => void
  model: string
  onModelChange: (value: string) => void
  temperature: number
  onTemperatureChange: (value: number) => void
  onResetVars: () => void
  // ---- 指令沙箱：实时组装预览 ----
  renderedPreview: PreviewSegment[]
  previewFullText: string
  hasTemplate: boolean
  // ---- 指令沙箱：试跑响应 ----
  testResult: PromptTestRunResponse | null
  testRunning: boolean
  onRunTest: () => void
  // ---- 词典 Dry-Run ----
  dict?: DictionaryItem
  dictItemCount: number
  dryRunInput: string
  onDryRunInputChange: (value: string) => void
  dryRunSegments: DryRunSegment[]
  onOpenInspector: () => void
  // ---- 画风沙箱 ----
  styleSandbox: StyleSandboxDraft
  onStyleSandboxChange: (patch: Partial<StyleSandboxDraft>) => void
  styleTestResult: StyleTestRunResponse | null
  styleTestRunning: boolean
  onRunStyleSandbox: () => void
  onCopyText: (text: string, label: string) => void
}

const TEMP_PRESETS = [0.3, 0.5, 0.7]

/** 右侧调试沙箱路由：指令三段式工作流 / 词典 Dry-Run / 画风全模态编译。
 * 只负责呈现与回传，运行状态、结果与草稿都留在页面层 hooks。 */
export function PromptSandboxPanel(props: PromptSandboxPanelProps) {
  if (props.selectedType === "dictionary") {
    return (
      <PromptDictSandbox
        dict={props.dict}
        dictItemCount={props.dictItemCount}
        dryRunInput={props.dryRunInput}
        onDryRunInputChange={props.onDryRunInputChange}
        dryRunSegments={props.dryRunSegments}
        onOpenInspector={props.onOpenInspector}
      />
    )
  }
  if (props.selectedType === "style") {
    return (
      <PromptStyleSandbox
        styleSandbox={props.styleSandbox}
        onStyleSandboxChange={props.onStyleSandboxChange}
        styleTestResult={props.styleTestResult}
        styleTestRunning={props.styleTestRunning}
        onRunStyleSandbox={props.onRunStyleSandbox}
        onCopyText={props.onCopyText}
      />
    )
  }
  return <PromptSandboxBody {...props} />
}

/** 指令模式：模型覆盖与变量注入 → 实时组装预览 → 试跑响应 */
function PromptSandboxBody({
  sandboxVars,
  onSandboxVarChange,
  variableSpecs,
  showAllVars,
  onToggleAllVars,
  model,
  onModelChange,
  temperature,
  onTemperatureChange,
  onResetVars,
  renderedPreview,
  previewFullText,
  hasTemplate,
  testResult,
  testRunning,
  onRunTest,
  onCopyText,
}: PromptSandboxPanelProps) {
  const varKeys = Object.keys(sandboxVars)
  const injectedCount = renderedPreview.filter((seg) => seg.status === "injected").length
  const missingCount = renderedPreview.filter((seg) => seg.status === "missing").length

  return (
    <>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="border-border flex flex-col divide-y divide-border">
          <SandboxSection
            icon={<Sliders className="size-3.5" />}
            title="模型覆盖与变量注入"
            extra={
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation()
                  onResetVars()
                }}
                className="text-info-strong text-ui-micro hover:underline"
              >
                重置示例值
              </button>
            }
          >
            <div className="space-y-2.5">
              <div className="grid grid-cols-[84px_minmax(0,1fr)] items-center gap-2">
                <label className="text-ui-label text-muted-foreground" htmlFor="sandboxModel">
                  模型
                </label>
                <input
                  id="sandboxModel"
                  value={model}
                  onChange={(e) => onModelChange(e.target.value)}
                  placeholder="留空沿用网关默认"
                  className={SANDBOX_INPUT_CLASS}
                />
              </div>
              <div className="grid grid-cols-[84px_minmax(0,1fr)] items-center gap-2">
                <span className="text-ui-label text-muted-foreground">Temperature</span>
                <div className="flex items-center gap-1.5">
                  <input
                    aria-label="Temperature 数值"
                    type="number"
                    min={0}
                    max={1}
                    step={0.1}
                    value={temperature}
                    onChange={(e) => {
                      const next = Number(e.target.value)
                      onTemperatureChange(Number.isFinite(next) ? Math.min(1, Math.max(0, next)) : 0.7)
                    }}
                    className={cn(SANDBOX_INPUT_CLASS, "w-14 font-mono tabular-nums")}
                  />
                  {TEMP_PRESETS.map((preset) => (
                    <button
                      key={preset}
                      type="button"
                      onClick={() => onTemperatureChange(preset)}
                      className={cn(
                        "border-border text-muted-foreground h-7 cursor-pointer rounded-md border px-2 font-mono text-ui-micro tabular-nums transition-colors",
                        temperature === preset
                          ? "border-border-strong bg-card-elevated text-foreground"
                          : "bg-card hover:text-foreground",
                      )}
                    >
                      {preset}
                    </button>
                  ))}
                </div>
              </div>

              <div className="pt-1">
                <div className="text-ui-label text-foreground mb-2 flex items-center justify-between gap-2 font-medium">
                  <span>插槽变量填充 (Mock)</span>
                  <span className="text-ui-micro text-muted-foreground font-mono tabular-nums">
                    {varKeys.length} 个
                  </span>
                </div>
                {varKeys.length > 0 ? (
                  <div className="space-y-2">
                    {(showAllVars ? varKeys : varKeys.slice(0, 4)).map((k) => {
                      const spec = variableSpecs.find((v) => v.name === k)
                      return (
                        <div key={k} className="space-y-1">
                          <div className="flex items-center gap-1.5">
                            <span className="text-ui-micro text-foreground font-medium">{spec?.label || k}</span>
                            <span className="text-info-strong font-mono text-ui-micro">{`{{${k}}}`}</span>
                            {spec?.required && !sandboxVars[k] ? (
                              <span className="border-warning/40 text-warning-strong rounded border px-1 text-ui-micro">
                                必填
                              </span>
                            ) : null}
                          </div>
                          <input
                            value={sandboxVars[k] || ""}
                            onChange={(e) => onSandboxVarChange(k, e.target.value)}
                            aria-label={`变量 ${k} 示例值`}
                            className={cn(SANDBOX_INPUT_CLASS, "font-mono")}
                          />
                        </div>
                      )
                    })}
                    {varKeys.length > 4 ? (
                      <button
                        type="button"
                        onClick={onToggleAllVars}
                        className="text-info-strong text-ui-micro cursor-pointer hover:underline"
                      >
                        {showAllVars ? "收起变量" : `展开全部 ${varKeys.length} 个变量`}
                      </button>
                    ) : null}
                  </div>
                ) : (
                  <EmptyBlock
                    icon={<Terminal className="size-7 opacity-40" />}
                    title="当前模板无需额外变量插槽"
                    hint="模板正文不含 {{变量}} 占位，可直接试跑。"
                  />
                )}
              </div>
            </div>
          </SandboxSection>

          <SandboxSection
            icon={<Code2 className="size-3.5" />}
            title="实时组装预览"
            extra={
              <Button
                variant="ghost"
                size="icon-xs"
                onClick={(e) => {
                  e.stopPropagation()
                  onCopyText(previewFullText, "组装文本")
                }}
                aria-label="复制组装文本"
                className="text-muted-foreground hover:text-foreground"
              >
                <Copy className="size-3" />
              </Button>
            }
          >
            <div className="text-ui-micro text-muted-foreground mb-2 flex items-center gap-2.5">
              <span className="inline-flex items-center gap-1">
                <span className="bg-success size-2 rounded-sm" />
                已注入 {injectedCount}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="bg-warning size-2 rounded-sm" />
                缺失 {missingCount}
              </span>
            </div>
            <div className="border-border bg-canvas max-h-56 overflow-y-auto rounded-xl border p-3">
              {hasTemplate ? (
                <span className="text-ui-body text-body-ink font-mono leading-[1.65] break-words whitespace-pre-wrap">
                  {renderedPreview.map((seg, i) =>
                    seg.status === "plain" ? (
                      <span key={i}>{seg.text}</span>
                    ) : seg.status === "injected" ? (
                      <span
                        key={i}
                        className="border-success/50 bg-success/15 text-success-strong rounded-sm border-b px-0.5"
                      >
                        {seg.text}
                      </span>
                    ) : (
                      <span
                        key={i}
                        className="border-warning/40 bg-warning/15 text-warning-strong rounded-sm border px-0.5"
                      >
                        {seg.text || "（空值）"}
                      </span>
                    ),
                  )}
                </span>
              ) : (
                <span className="text-ui-label text-muted-foreground">（模板内容为空）</span>
              )}
            </div>
          </SandboxSection>

          <SandboxSection icon={<Terminal className="size-3.5" />} title="试跑响应">
            {testRunning ? (
              <div className="flex items-center justify-center gap-2 py-6 text-center">
                <span className="border-border-strong border-t-foreground size-3.5 animate-spin rounded-full border-2" />
                <span className="text-ui-label text-muted-foreground">推理生成中…</span>
              </div>
            ) : testResult ? (
              <div
                className={cn(
                  "rounded-xl border p-3",
                  testResult.ok ? "border-border bg-card" : "border-destructive/50 bg-destructive/10",
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-ui-label text-foreground flex min-w-0 items-center gap-1.5 font-medium">
                    <Cpu className="text-primary size-3.5 shrink-0" />
                    <span className="truncate">{testResult.model}</span>
                  </span>
                  <Badge
                    variant={testResult.ok ? "success" : "destructive"}
                    size="sm"
                    className="text-ui-micro shrink-0 font-mono tabular-nums"
                  >
                    {testResult.duration_ms} ms · ~{testResult.tokens_est} tok
                  </Badge>
                </div>
                <div
                  className={cn(
                    "border-border bg-canvas mt-2 max-h-64 overflow-y-auto rounded-lg border p-3 font-mono leading-[1.65] break-words whitespace-pre-wrap",
                    testResult.ok ? "text-body-ink" : "text-destructive-strong",
                  )}
                >
                  {testResult.output}
                </div>
                <div className="mt-2 flex items-center justify-between gap-2">
                  {testResult.error ? (
                    <p className="text-ui-micro text-destructive-strong min-w-0 font-mono break-words">
                      {testResult.error}
                    </p>
                  ) : (
                    <span />
                  )}
                  <Button
                    variant="ghost"
                    size="icon-xs"
                    onClick={() => onCopyText(testResult.output, "试跑结果")}
                    aria-label="复制试跑结果"
                    className="text-muted-foreground hover:text-foreground shrink-0"
                  >
                    <Copy className="size-3" />
                  </Button>
                </div>
              </div>
            ) : (
              <div className="text-muted-foreground flex flex-col items-center justify-center gap-1.5 py-5 text-center">
                <Play className="size-7 opacity-40" />
                <p className="text-ui-label">填好变量后点击下方试跑</p>
                <p className="text-ui-micro text-subtle-foreground">或按 Ctrl / ⌘ + Enter</p>
              </div>
            )}
          </SandboxSection>
        </div>
      </div>

      <div className={SANDBOX_FOOTER_CLASS}>
        <Button onClick={onRunTest} disabled={testRunning} className={SANDBOX_CTA_CLASS}>
          <Play className={cn("size-4", testRunning && "animate-spin")} />
          {testRunning ? "模型推理中…" : "立即单测试跑 (Test Run)"}
        </Button>
      </div>
    </>
  )
}
