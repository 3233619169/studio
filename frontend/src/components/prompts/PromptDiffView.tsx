import * as React from "react"
import { History } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { cn } from "@/lib/utils"
import type { PromptItem } from "@/types"
import { PanelCard, WellTextarea } from "./PromptSharedPrimitives"
import { countDiffChanges, computeLineDiff } from "./promptDiff"
import type { DiffLine } from "./promptDiff"
import type { PromptEditorField } from "./PromptEditorCanvas"

export interface PromptDiffViewProps {
  prompt: PromptItem
  editSystemPrompt: string
  editUserTemplate: string
  onSystemChange: (value: string) => void
  onUserChange: (value: string) => void
  systemRef: React.RefObject<HTMLTextAreaElement | null>
  userRef: React.RefObject<HTMLTextAreaElement | null>
  onFieldSelect: (field: PromptEditorField, event: React.SyntheticEvent<HTMLTextAreaElement>) => void
}

/** 左栏「出厂标准」：LCS 行级高亮，被改/删除行打 destructive 左线 */
const DiffDefaultPane: React.FC<{ label: string; lines: DiffLine[] }> = ({ label, lines }) => (
  <div className="flex min-w-0 flex-col gap-1.5">
    <div className="text-ui-micro text-muted-foreground flex items-center justify-between font-semibold tracking-wider uppercase">
      <span>{label}</span>
      <span className="font-mono normal-case">DEFAULT</span>
    </div>
    <div className="border-border bg-canvas max-h-[520px] min-h-[260px] overflow-auto rounded-xl border p-3">
      {lines.map((line, idx) => (
        <span
          key={idx}
          className={cn(
            "text-ui-body -mx-3 block px-3 font-mono leading-[1.7] whitespace-pre-wrap break-all",
            line.status === "removed" ? "border-destructive/50 bg-destructive/10 text-body-ink border-l-2" : "text-body-ink",
          )}
        >
          {line.text === "" ? " " : line.text}
        </span>
      ))}
    </div>
  </div>
)

/**
 * 「对比出厂」行级 Diff：按 design.md §5.2.4 ——
 * 左侧只读出厂稿带增删高亮，右侧保留可编辑 WellTextarea，顶部徽标统计 +N / -M。
 */
export function PromptDiffView({
  prompt,
  editSystemPrompt,
  editUserTemplate,
  onSystemChange,
  onUserChange,
  systemRef,
  userRef,
  onFieldSelect,
}: PromptDiffViewProps) {
  const systemDiff = React.useMemo(
    () => computeLineDiff(prompt.default_system_prompt || "", editSystemPrompt),
    [prompt.default_system_prompt, editSystemPrompt],
  )
  const userDiff = React.useMemo(
    () => computeLineDiff(prompt.default_user_template || "", editUserTemplate),
    [prompt.default_user_template, editUserTemplate],
  )

  const renderSection = (
    field: PromptEditorField,
    code: "SYS" | "USER",
    title: string,
    lines: DiffLine[],
    value: string,
    onChange: (next: string) => void,
    textareaRef: React.RefObject<HTMLTextAreaElement | null>,
  ) => {
    const { added, removed } = countDiffChanges(lines)
    return (
      <PanelCard
        icon={<History className="size-4 text-primary" />}
        code={code}
        title={title}
        meta={
          <span className="border-border inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-mono text-ui-micro tabular-nums">
            <span className="text-success-strong">+{added}</span>
            <span className="text-destructive-strong">-{removed}</span>
            <span className="text-muted-foreground">行改动</span>
          </span>
        }
      >
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <DiffDefaultPane label="出厂标准" lines={lines} />
          <div className="flex min-w-0 flex-col gap-1.5">
            <div className="text-ui-micro text-muted-foreground flex items-center justify-between font-semibold tracking-wider uppercase">
              <span>当前编辑</span>
              <span className="font-mono normal-case">DRAFT</span>
            </div>
            <WellTextarea
              ref={textareaRef}
              value={value}
              onChange={(e) => onChange(e.target.value)}
              onFocus={(e) => onFieldSelect(field, e)}
              onSelect={(e) => onFieldSelect(field, e)}
              className="min-h-[260px] max-h-[520px]"
              placeholder={field === "system" ? "请输入系统级人设与指令..." : "请输入用户提示词模板，变量使用 {{变量名}}..."}
              spellCheck={false}
            />
          </div>
        </div>
      </PanelCard>
    )
  }

  return (
    <div className="flex w-full flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
        <h2 className="text-ui-heading font-semibold tracking-tight text-foreground">对比出厂标准</h2>
        <Badge variant="outline" size="sm" className="font-mono text-ui-micro">
          行级对比 · 左出厂 / 右可编辑
        </Badge>
      </div>
      {renderSection("system", "SYS", "System Prompt 对比", systemDiff, editSystemPrompt, onSystemChange, systemRef)}
      {renderSection("user", "USER", "User Template 对比", userDiff, editUserTemplate, onUserChange, userRef)}
    </div>
  )
}
