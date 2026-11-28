import { Check, Code2, Eye, History, Lock, PanelLeft, PanelRightClose, PanelRightOpen, RotateCcw } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

export interface PromptStudioTopbarProps {
  // 面包屑
  breadcrumbCategory: string
  selectedId: string
  selectedType: "prompt" | "dictionary" | "style"
  overrideLabel: string
  styleLocked: boolean
  isDirty: boolean
  // 次级动作
  showReset: boolean
  onReset: () => void
  /** 画风模式专属：恢复系统默认（与画风锁按钮解耦） */
  showStyleReset?: boolean
  showDiffToggle: boolean
  showDiff: boolean
  onToggleDiff: () => void
  showJsonToggle: boolean
  jsonMode: boolean
  onToggleJson: () => void
  showStyleLock: boolean
  styleLockLabel: string
  onLockStyle: () => void
  styleLocking: boolean
  onOpenInspector: () => void
  // 主保存动作
  saveLabel: string
  saving: boolean
  saveEnabled: boolean
  onSave: () => void
  // 壳体开关
  isCatalogInline: boolean
  onOpenCatalogDrawer: () => void
  sandboxVisible: boolean
  onToggleSandbox: () => void
}

/**
 * 中栏 48px 顶栏：轻量面包屑 + 状态胶囊 + 次级动作 + 主保存动作。
 * 24px 文档主标题放画布 Document Hero，这里绝不塞标题。
 */
export function PromptStudioTopbar({
  breadcrumbCategory,
  selectedId,
  selectedType,
  overrideLabel,
  styleLocked,
  isDirty,
  showReset,
  onReset,
  showStyleReset = false,
  showDiffToggle,
  showDiff,
  onToggleDiff,
  showJsonToggle,
  jsonMode,
  onToggleJson,
  showStyleLock,
  styleLockLabel,
  onLockStyle,
  styleLocking,
  onOpenInspector,
  saveLabel,
  saving,
  saveEnabled,
  onSave,
  isCatalogInline,
  onOpenCatalogDrawer,
  sandboxVisible,
  onToggleSandbox,
}: PromptStudioTopbarProps) {
  return (
    <header className="border-border flex h-12 shrink-0 items-center justify-between gap-3 border-b bg-background px-5">
      <div className="flex min-w-0 items-center gap-2.5">
        {!isCatalogInline ? (
          <Button
            variant="outline"
            size="icon-sm"
            onClick={onOpenCatalogDrawer}
            aria-label="打开指令目录"
            className="shrink-0"
          >
            <PanelLeft className="size-4" />
          </Button>
        ) : null}
        <div className="flex min-w-0 items-center gap-2">
          <span className="text-ui-label text-muted-foreground truncate">{breadcrumbCategory}</span>
          <span className="text-subtle-foreground text-ui-micro">/</span>
          <span className="border-border bg-secondary text-ui-micro text-foreground rounded border px-1.5 py-0.5 font-mono">
            {selectedId}
          </span>
          {selectedType === "style" && styleLocked ? (
            <Badge variant="secondary" size="sm" className="shrink-0 gap-1">
              <Lock className="size-3" />
              画风锁已生效
            </Badge>
          ) : (
            <Badge variant="muted" size="sm" className="shrink-0">
              {overrideLabel}
            </Badge>
          )}
          {isDirty ? (
            <Badge
              variant="muted"
              size="sm"
              className="border-warning/40 bg-warning/15 text-warning-strong shrink-0 gap-1"
            >
              <span className="bg-warning size-1.5 rounded-full" />
              未保存草稿
            </Badge>
          ) : null}
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-1.5">
        {showReset ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={onReset}
            className="text-ui-label text-muted-foreground hover:text-destructive-strong"
          >
            <RotateCcw className="size-3.5" />
            恢复默认
          </Button>
        ) : null}
        {showStyleLock ? (
          <Button
            variant="outline"
            size="sm"
            onClick={onLockStyle}
            disabled={styleLocking}
            className="text-ui-label"
          >
            <Lock className="size-3.5" />
            {styleLockLabel}
          </Button>
        ) : null}
        {showStyleReset ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={onReset}
            className="text-ui-label text-muted-foreground hover:text-foreground"
          >
            <RotateCcw className="size-3.5" />
            恢复系统默认
          </Button>
        ) : null}
        {showDiffToggle ? (
          <Button
            variant={showDiff ? "secondary" : "outline"}
            size="sm"
            aria-pressed={showDiff}
            onClick={onToggleDiff}
            className="text-ui-label"
          >
            <History className="size-3.5" />
            对比出厂
          </Button>
        ) : null}
        {showJsonToggle ? (
          <Button
            variant={jsonMode ? "secondary" : "outline"}
            size="sm"
            aria-pressed={jsonMode}
            onClick={onToggleJson}
            className="text-ui-label"
          >
            <Code2 className="size-3.5" />
            {jsonMode ? "切回表格" : "RAW JSON"}
          </Button>
        ) : null}
        <Button variant="outline" size="sm" onClick={onOpenInspector} className="text-ui-label">
          <Eye className="size-3.5" />
          透视镜装配
        </Button>

        <Button
          size="sm"
          onClick={onSave}
          disabled={!saveEnabled || saving}
          aria-label={saveEnabled ? saveLabel : "已保存"}
          className={cn(
            "text-ui-label",
            saveEnabled ? "bg-cta text-cta-foreground hover:bg-cta-hover font-semibold" : "",
          )}
        >
          <Check className="size-3.5" />
          {saveEnabled ? (saving ? "保存中…" : saveLabel) : "已保存"}
        </Button>

        <span className="h-4 w-px bg-border" />
        <Button
          variant={sandboxVisible ? "secondary" : "outline"}
          size="icon-sm"
          onClick={onToggleSandbox}
          aria-label={sandboxVisible ? "收起沙箱调试" : "打开沙箱调试"}
          className="shrink-0"
        >
          {sandboxVisible ? <PanelRightClose className="size-4" /> : <PanelRightOpen className="size-4" />}
        </Button>
      </div>
    </header>
  )
}
