import * as React from "react"
import { AlertTriangle, Check, Copy, Cpu, History, Info, Layers, Maximize2, Plus, Tag, Wand2 } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { cn } from "@/lib/utils"
import type { PromptItem } from "@/types"
import {
  DocumentHero,
  MetaItem,
  PanelCard,
  WellTextarea,
} from "./PromptSharedPrimitives"
import { estimateTokens } from "./promptDiff"

export type PromptEditorField = "system" | "user"

export interface PromptEditorCanvasProps {
  prompt: PromptItem
  editSystemPrompt: string
  editUserTemplate: string
  onSystemChange: (value: string) => void
  onUserChange: (value: string) => void
  systemRef: React.RefObject<HTMLTextAreaElement | null>
  userRef: React.RefObject<HTMLTextAreaElement | null>
  /** 记录最后聚焦字段与选区：变量插入位置的真源 */
  onFieldSelect: (field: PromptEditorField, event: React.SyntheticEvent<HTMLTextAreaElement>) => void
  onInsertVariable: (name: string) => void
  onExpandField: (field: PromptEditorField) => void
  onCopyText: (text: string, label: string) => void
}

const VARIABLE_CHIP_VISIBLE = 8

/** 变量胶囊：已引用=success、必填未引用=warning、选填未引用=虚线 */
function variableChipClass(inserted: boolean, missingRequired: boolean) {
  if (inserted) return "border-success/40 bg-success/10 text-success-strong"
  if (missingRequired) return "border-warning/60 bg-warning/10 text-warning-strong"
  return "border-dashed border-border-strong bg-secondary text-muted-foreground hover:border-primary hover:text-foreground"
}

/**
 * 指令画布：文档头 + System/User 双编辑卡 + 光标变量条 + 插槽契约表。
 * 全部编辑值与 refs 由页面层持有；本组件只做呈现与回传。
 */
export function PromptEditorCanvas({
  prompt,
  editSystemPrompt,
  editUserTemplate,
  onSystemChange,
  onUserChange,
  systemRef,
  userRef,
  onFieldSelect,
  onInsertVariable,
  onExpandField,
  onCopyText,
}: PromptEditorCanvasProps) {
  const [copiedField, setCopiedField] = React.useState<PromptEditorField | null>(null)

  const detectedVars = prompt.detected_variables || []
  const varTotal = detectedVars.length
  const sysVarCount = detectedVars.filter((v) => editSystemPrompt.includes(`{{${v}}}`)).length
  const userVarCount = detectedVars.filter((v) => editUserTemplate.includes(`{{${v}}}`)).length
  const missingRequired = (prompt.variables || []).filter(
    (v) =>
      v.required &&
      !editSystemPrompt.includes(`{{${v.name}}}`) &&
      !editUserTemplate.includes(`{{${v.name}}}`),
  )

  const handleCopy = (field: PromptEditorField) => {
    const text = field === "system" ? editSystemPrompt : editUserTemplate
    onCopyText(text, field === "system" ? "System Prompt" : "User Template")
    setCopiedField(field)
    window.setTimeout(() => setCopiedField(null), 2000)
  }

  const renderVarChip = (vName: string) => {
    const inserted =
      editSystemPrompt.includes(`{{${vName}}}`) || editUserTemplate.includes(`{{${vName}}}`)
    const spec = prompt.variables?.find((v) => v.name === vName)
    const missingRequiredChip = Boolean(spec?.required) && !inserted
    return (
      <button
        key={vName}
        type="button"
        onClick={() => onInsertVariable(vName)}
        title={
          missingRequiredChip
            ? `必填变量尚未写入模板：${spec?.label || vName}`
            : spec
              ? `${spec.label}${spec.required ? "（必填）" : ""}`
              : vName
        }
        className={cn(
          "inline-flex h-6 max-w-full cursor-pointer items-center gap-1 rounded-md border px-2 font-mono text-ui-micro transition-colors",
          variableChipClass(inserted, missingRequiredChip),
        )}
      >
        {inserted ? (
          <Check className="size-3 shrink-0" />
        ) : missingRequiredChip ? (
          <AlertTriangle className="size-3 shrink-0" />
        ) : (
          <Plus className="size-3 shrink-0" />
        )}
        <span className="truncate">{`{{${vName}}}`}</span>
      </button>
    )
  }

  const variableBar = (
    <div
      data-testid="variableBar"
      className="border-border bg-card flex flex-wrap items-center gap-1.5 border-b px-4 py-2"
    >
      <span className="text-ui-micro text-muted-foreground mr-1">
        插槽变量 · 点击插入到当前光标（System / User）:
      </span>
      {varTotal === 0 ? (
        <span className="text-ui-micro text-muted-foreground">当前模板无插槽变量</span>
      ) : null}
      {detectedVars.slice(0, VARIABLE_CHIP_VISIBLE).map(renderVarChip)}
      {detectedVars.length > VARIABLE_CHIP_VISIBLE ? (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              className="border-border-strong bg-secondary text-muted-foreground hover:border-primary hover:text-foreground inline-flex h-6 cursor-pointer items-center gap-1 rounded-md border border-dashed px-2 font-mono text-ui-micro transition-colors"
            >
              还有 {detectedVars.length - VARIABLE_CHIP_VISIBLE} 个
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="max-h-64 overflow-y-auto">
            <DropdownMenuLabel className="text-ui-label">点击插入到光标处</DropdownMenuLabel>
            {detectedVars.slice(VARIABLE_CHIP_VISIBLE).map((vName) => renderVarChip(vName))}
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
    </div>
  )

  return (
    <div className="flex w-full flex-col gap-5">
      <DocumentHero
        kicker={
          <>
            <Badge variant="secondary" size="sm" className="shrink-0">
              {prompt.category_name}
            </Badge>
            <span className="text-ui-micro text-muted-foreground font-mono">{prompt.id}</span>
            <Badge variant={prompt.is_override ? "info" : "outline"} size="sm" className="shrink-0">
              {prompt.is_override ? "剧目级已覆写" : "出厂默认规范"}
            </Badge>
          </>
        }
        title={prompt.name}
        description={prompt.description || undefined}
        meta={
          <>
            <MetaItem
              icon={<Cpu className="size-3.5 text-muted-foreground" />}
              label="推荐模型"
              value={prompt.recommended_model || "通用大语言模型"}
            />
            <MetaItem
              icon={<Tag className="size-3.5 text-muted-foreground" />}
              label="所属类别"
              value={prompt.category_name}
            />
            {prompt.updated_at ? (
              <MetaItem
                icon={<History className="size-3.5 text-muted-foreground" />}
                label="最后更新"
                value={prompt.updated_at}
              />
            ) : null}
            <MetaItem
              icon={<Info className="size-3.5 text-muted-foreground" />}
              label="契约变量覆盖率"
              value={`${sysVarCount + userVarCount}/${varTotal}`}
            />
          </>
        }
      />

      <PanelCard
        icon={<Wand2 className="size-4 text-primary" />}
        code="SYS"
        title="System Prompt（系统角色定位与核心格式规范）"
        description="定义大模型的人设、业务铁律、短剧节奏标准与严禁违规项，作为 System 角色首位注入。"
        meta={`${editSystemPrompt.length} 字符 · ≈ ${estimateTokens(editSystemPrompt)} tok · 变量 ${sysVarCount}/${varTotal}`}
        actions={
          <>
            <Button
              variant="ghost"
              size="icon-xs"
              onClick={() => onExpandField("system")}
              aria-label="全屏编辑 System Prompt"
              title="全屏专注编辑"
              className="text-muted-foreground hover:text-foreground"
            >
              <Maximize2 className="size-3.5" />
            </Button>
            <Button
              variant="ghost"
              size="icon-xs"
              onClick={() => handleCopy("system")}
              aria-label="复制 System Prompt"
              title="复制"
              className="text-muted-foreground hover:text-foreground"
            >
              {copiedField === "system" ? (
                <Check className="size-3.5 text-success-strong" />
              ) : (
                <Copy className="size-3.5" />
              )}
            </Button>
          </>
        }
      >
        <WellTextarea
          ref={systemRef}
          value={editSystemPrompt}
          onChange={(e) => onSystemChange(e.target.value)}
          onFocus={(e) => onFieldSelect("system", e)}
          onSelect={(e) => onFieldSelect("system", e)}
          className="min-h-[260px] max-h-[520px]"
          placeholder="请输入系统级人设与指令..."
          spellCheck={false}
        />
      </PanelCard>

      <PanelCard
        icon={<Layers className="size-4 text-primary" />}
        code="USER"
        title="User Template（任务执行与插槽变量模板）"
        description="用于构建发给大模型的真实任务请求；点击变量胶囊可插入到最后聚焦的编辑器光标处。"
        meta={`${editUserTemplate.length} 字符 · ≈ ${estimateTokens(editUserTemplate)} tok · 变量 ${userVarCount}/${varTotal}`}
        actions={
          <>
            <Button
              variant="ghost"
              size="icon-xs"
              onClick={() => onExpandField("user")}
              aria-label="全屏编辑 User Template"
              title="全屏专注编辑"
              className="text-muted-foreground hover:text-foreground"
            >
              <Maximize2 className="size-3.5" />
            </Button>
            <Button
              variant="ghost"
              size="icon-xs"
              onClick={() => handleCopy("user")}
              aria-label="复制 User Template"
              title="复制"
              className="text-muted-foreground hover:text-foreground"
            >
              {copiedField === "user" ? (
                <Check className="size-3.5 text-success-strong" />
              ) : (
                <Copy className="size-3.5" />
              )}
            </Button>
          </>
        }
        afterHeader={variableBar}
      >
        <WellTextarea
          ref={userRef}
          value={editUserTemplate}
          onChange={(e) => onUserChange(e.target.value)}
          onFocus={(e) => onFieldSelect("user", e)}
          onSelect={(e) => onFieldSelect("user", e)}
          className="min-h-[260px] max-h-[520px]"
          placeholder="请输入用户提示词模板，变量使用 {{变量名}}..."
          spellCheck={false}
        />
      </PanelCard>

      {prompt.variables && prompt.variables.length > 0 ? (
        <PanelCard
          icon={<Info className="size-4 text-primary" />}
          title="插槽变量契约"
          meta={`${prompt.variables.length} 个变量`}
          bodyClassName="p-0"
        >
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-36 text-ui-label">插槽代码</TableHead>
                <TableHead className="w-40 text-ui-label">变量名称</TableHead>
                <TableHead className="w-24 text-ui-label">约束</TableHead>
                <TableHead className="text-ui-label">示例取值参考</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {prompt.variables.map((v) => (
                <TableRow key={v.name}>
                  <TableCell className="text-info-strong font-mono text-ui-micro">
                    {`{{${v.name}}}`}
                  </TableCell>
                  <TableCell className="text-foreground text-ui-label font-medium whitespace-normal break-words">
                    {v.label}
                  </TableCell>
                  <TableCell>
                    <Badge variant={v.required ? "default" : "outline"} size="sm" className="text-ui-micro">
                      {v.required ? "必填" : "选填"}
                    </Badge>
                  </TableCell>
                  <TableCell className="text-muted-foreground font-mono text-ui-micro whitespace-normal break-words">
                    {v.example || "—"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          {missingRequired.length > 0 ? (
            <p className="text-warning-strong border-border text-ui-label flex flex-wrap items-center gap-1.5 border-t px-4 py-3">
              <AlertTriangle className="size-3.5 shrink-0" />
              必填变量尚未写入模板：
              {missingRequired.map((v) => (
                <button
                  key={v.name}
                  type="button"
                  onClick={() => onInsertVariable(v.name)}
                  className="text-warning-strong font-mono underline decoration-dotted underline-offset-2"
                >
                  {`{{${v.name}}}`}
                </button>
              ))}
            </p>
          ) : null}
        </PanelCard>
      ) : null}
    </div>
  )
}
