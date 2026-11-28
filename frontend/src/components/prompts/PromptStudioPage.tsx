import * as React from "react"
import { PanelRightClose } from "lucide-react"

import { useMediaQuery } from "@/hooks/use-media-query"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { useWorkspaceState } from "@/lib/workspaceSession"
import { PromptCatalogSidebar } from "./PromptCatalogSidebar"
import { sanitizeCatalogTab } from "./promptCatalogModel"
import type { PromptSubFilter } from "./promptCatalogModel"
import type { PromptEditorField } from "./PromptEditorCanvas"
import { PromptCanvasRouter } from "./PromptCanvasRouter"
import { PromptSandboxPanel } from "./PromptSandboxPanel"
import { PromptStudioTopbar } from "./PromptStudioTopbar"
import { PromptStudioOverlays } from "./PromptStudioOverlays"
import { estimateTokens, renderFullTemplate, renderTemplateSegments } from "./promptDiff"
import { usePromptStudioData } from "./usePromptStudioData"
import { usePromptStudioDrafts } from "./usePromptStudioDrafts"
import { usePromptStudioActions } from "./usePromptStudioActions"
import type { DramaInfo } from "@/types"

export interface PromptStudioPageProps {
  activeDrama?: DramaInfo | null
  onBackToWorkflow?: () => void
}

/** 指令与词典中心编排层：状态经三层 hook（数据/草稿/动作）收敛，本文件只做壳体与接线 */
export const PromptStudioPage: React.FC<PromptStudioPageProps> = ({ activeDrama }) => {
  const activePath = activeDrama?.path || ""
  const workspaceScope = activePath || "global"

  // 断点：>=1024 左目录内联 / >=1280 右沙箱内联 / >=1536 Diff 双栏可全宽
  const isCatalogInline = useMediaQuery("(min-width: 1024px)")
  const isSandboxInline = useMediaQuery("(min-width: 1280px)")
  const isDiffWide = useMediaQuery("(min-width: 1536px)")

  // ---- 会话持久化的界面状态 ----
  const [searchQuery, setSearchQuery] = useWorkspaceState(workspaceScope, "promptSearch", "")
  const [rawCatalogTab, setCatalogTab] = useWorkspaceState<string>(workspaceScope, "promptTab", "all")
  const catalogTab = sanitizeCatalogTab(rawCatalogTab)
  const [promptSub, setPromptSub] = useWorkspaceState<PromptSubFilter>(workspaceScope, "promptSubFilter", "all")
  const [selectedType, setSelectedType] = useWorkspaceState<"prompt" | "dictionary" | "style">(
    workspaceScope,
    "promptSelectionType",
    "prompt",
  )
  const [selectedId, setSelectedId] = useWorkspaceState<string>(workspaceScope, "promptSelectionId", "script_draft")
  const [sandboxOpen, setSandboxOpen] = useWorkspaceState(workspaceScope, "sandboxOpen", true)

  // ---- 弹层与抽屉 ----
  const [showDiff, setShowDiff] = React.useState(false)
  const [catalogDrawerOpen, setCatalogDrawerOpen] = React.useState(false)
  const [sandboxDrawerOpen, setSandboxDrawerOpen] = React.useState(false)
  const [inspectorExpanded, setInspectorExpanded] = React.useState(false)
  const [expandField, setExpandField] = React.useState<PromptEditorField | null>(null)

  const searchInputRef = React.useRef<HTMLInputElement | null>(null)

  // ---- 三层数据 / 草稿 / 动作 ----
  const data = usePromptStudioData(activePath, selectedId, { catalogTab, promptSub, searchQuery })
  const drafts = usePromptStudioDrafts({
    selectedType,
    currentPrompt: data.currentPrompt,
    currentDict: data.currentDict,
    currentStyleCard: data.currentStyleCard,
    activePath,
  })
  const actions = usePromptStudioActions({
    workspaceScope,
    activePath,
    activeDrama,
    selectedType,
    setSelectedType,
    setSelectedId,
    currentPrompt: data.currentPrompt,
    currentDict: data.currentDict,
    currentStyleCard: data.currentStyleCard,
    stylesGroups: data.currentCardGroups,
    loadData: data.loadData,
    drafts,
  })

  // 切换指令 / 关闭对比态时退出 Diff（草稿同步在草稿层）
  React.useEffect(() => {
    setShowDiff(false)
  }, [selectedType, data.currentPrompt])

  // ---- 沙箱组装预览（Token 估算 / 变量高亮） ----
  const previewSegments = React.useMemo(
    () => renderTemplateSegments(drafts.editUserTemplate, actions.sandboxVars),
    [drafts.editUserTemplate, actions.sandboxVars],
  )
  const previewFullText = React.useMemo(
    () => renderFullTemplate(drafts.editUserTemplate, actions.sandboxVars),
    [drafts.editUserTemplate, actions.sandboxVars],
  )
  const estimatedTokens = React.useMemo(
    () =>
      estimateTokens(
        renderFullTemplate(drafts.editSystemPrompt, actions.sandboxVars) + previewFullText,
      ),
    [drafts.editSystemPrompt, previewFullText, actions.sandboxVars],
  )

  // ---- 键盘快捷键：/ 聚焦搜索 · ⌘S 保存 · ⌘Enter 试跑 ----
  React.useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      const inEditable = Boolean(
        target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable),
      )
      if ((event.metaKey || event.ctrlKey) && !event.altKey && (event.key === "s" || event.key === "S")) {
        event.preventDefault()
        actions.handleSaveCurrent()
        return
      }
      if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
        event.preventDefault()
        actions.runCurrent()
        return
      }
      if (event.key === "/" && !inEditable) {
        event.preventDefault()
        searchInputRef.current?.focus()
      }
    }
    window.addEventListener("keydown", handleKeyDown)
    return () => window.removeEventListener("keydown", handleKeyDown)
  }, [actions])

  // ---- Diff 双栏保宽：视口 <1536px 进入对比态收起右栏，退出时恢复 ----
  const autoCollapsedRef = React.useRef(false)
  const prevShowDiffRef = React.useRef(false)
  React.useEffect(() => {
    const enteringDiff = showDiff && !prevShowDiffRef.current
    prevShowDiffRef.current = showDiff
    if (enteringDiff && !isDiffWide && isSandboxInline && sandboxOpen) {
      autoCollapsedRef.current = true
      setSandboxOpen(false)
    }
    if (!showDiff && autoCollapsedRef.current) {
      autoCollapsedRef.current = false
      if (isSandboxInline) setSandboxOpen(true)
    }
  }, [showDiff, isDiffWide, isSandboxInline, sandboxOpen, setSandboxOpen])

  // ---- 左目录共享 props（内联栏与抽屉共用同一份，选中联动只维护一次） ----
  const catalogSidebarProps = {
    loading: data.loading,
    onRefresh: () => actions.requestGuarded(() => void data.loadData(), "刷新指令库"),
    searchQuery,
    onSearchChange: setSearchQuery,
    searchInputRef,
    catalogTab,
    onCatalogTabChange: setCatalogTab,
    promptSub,
    onPromptSubChange: setPromptSub,
    styles: data.filteredStyles,
    prompts: data.filteredPrompts,
    dictionaries: data.filteredDicts,
    selectedType,
    selectedId,
    isDirty: drafts.isDirty,
    onSelectPrompt: (p: { id: string; name: string }) => actions.selectItem("prompt", p.id, p.name),
    onSelectDictionary: (d: { id: string; name: string }) => actions.selectItem("dictionary", d.id, d.name),
    onSelectStyle: (c: { code: string; name: string }) => actions.selectItem("style", c.code, c.name),
    onClearFilters: () => {
      setSearchQuery("")
      setCatalogTab("all")
      setPromptSub("all")
    },
  }
  const renderCatalogSidebar = (onClose?: () => void) => (
    <PromptCatalogSidebar {...catalogSidebarProps} onClose={onClose} />
  )

  const sandboxPanel = (
    <PromptSandboxPanel
      selectedType={selectedType}
      sandboxVars={actions.sandboxVars}
      onSandboxVarChange={(key, value) => actions.setSandboxVars((prev) => ({ ...prev, [key]: value }))}
      variableSpecs={data.currentPrompt?.variables || []}
      showAllVars={actions.showAllVars}
      onToggleAllVars={() => actions.setShowAllVars((v) => !v)}
      model={actions.sandboxModel}
      onModelChange={actions.setSandboxModel}
      temperature={actions.sandboxTemp}
      onTemperatureChange={actions.setSandboxTemp}
      onResetVars={actions.resetSandboxVars}
      renderedPreview={previewSegments}
      previewFullText={previewFullText}
      hasTemplate={Boolean(drafts.editUserTemplate)}
      testResult={actions.testResult}
      testRunning={actions.testRunning}
      onRunTest={() => void actions.handleRunSandboxTest()}
      dict={data.currentDict || undefined}
      dictItemCount={drafts.editDictItems.length}
      dryRunInput={actions.dryRunInput}
      onDryRunInputChange={actions.setDryRunInput}
      dryRunSegments={actions.dryRunSegments}
      onOpenInspector={() => setInspectorExpanded(true)}
      styleSandbox={actions.styleSandbox}
      onStyleSandboxChange={actions.onStyleSandboxChange}
      styleTestResult={actions.styleTestResult}
      styleTestRunning={actions.styleTestRunning}
      onRunStyleSandbox={() => void actions.handleRunStyleSandbox()}
      onCopyText={actions.handleCopyText}
    />
  )

  const styleReadOnly = !activePath
  const saveEnabled = drafts.isDirty && !(selectedType === "style" && styleReadOnly)

  const sandboxVisible = isSandboxInline && sandboxOpen

  // <1280px 沙箱抽屉内容：标题栏 + 与内联栏同一份面板
  const sandboxDrawerBody = (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="border-border flex h-12 shrink-0 items-center justify-between gap-2 border-b bg-background px-4">
        <span className="text-ui-title text-foreground font-semibold">沙箱调试</span>
        <Button
          variant="ghost"
          size="icon-sm"
          onClick={() => setSandboxDrawerOpen(false)}
          aria-label="关闭沙箱抽屉"
        >
          <PanelRightClose className="size-4" />
        </Button>
      </div>
      {sandboxPanel}
    </div>
  )

  const saveLabel =
    selectedType === "prompt" ? "保存覆写" : selectedType === "dictionary" ? "保存词典" : "保存剧目微调"
  const overrideLabel = (() => {
    if (selectedType === "dictionary") return data.currentDict?.is_override ? "剧目级已覆写" : "出厂标准词典"
    if (selectedType === "prompt") return data.currentPrompt?.is_override ? "剧目级已覆写" : "出厂默认规范"
    return drafts.styleDetail?.is_override ? "剧目自定义微调" : "出厂基准画风"
  })()

  return (
    <div className="bg-canvas flex h-full min-h-0 w-full min-w-0 flex-1 items-stretch justify-center gap-2.5 overflow-hidden">
      {/* 左目录：>=1024px 内联浮岛；<1024px 由顶栏按钮唤起抽屉。
          显隐交给 Tailwind 断点类（jsdom 中仍保留 DOM 供单测断言），行为由 matchMedia 驱动 */}
      <aside className="surface-island hidden w-[252px] shrink-0 flex-col overflow-hidden rounded-2xl bg-background lg:flex">
        {renderCatalogSidebar()}
      </aside>

      <main
        className={cn(
          "surface-island flex min-h-0 min-w-0 flex-col overflow-hidden rounded-2xl bg-background transition-[max-width] duration-200",
          showDiff ? "max-w-[1160px]" : "max-w-[860px]",
        )}
      >
        <PromptStudioTopbar
          breadcrumbCategory={
            selectedType === "prompt"
              ? data.currentPrompt?.category_name || "指令"
              : selectedType === "dictionary"
                ? data.currentDict?.category_name || "词典"
                : "画风"
          }
          selectedId={selectedId}
          selectedType={selectedType}
          overrideLabel={overrideLabel}
          styleLocked={Boolean(drafts.styleDetail?.is_locked)}
          isDirty={drafts.isDirty}
          showReset={
            (selectedType === "prompt" && Boolean(data.currentPrompt?.is_override)) ||
            (selectedType === "dictionary" && Boolean(data.currentDict?.is_override))
          }
          onReset={
            selectedType === "dictionary"
              ? () => void actions.handleResetDictionary()
              : () => void actions.handleResetPrompt()
          }
          showStyleReset={selectedType === "style"}
          showDiffToggle={selectedType === "prompt"}
          showDiff={showDiff}
          onToggleDiff={() => setShowDiff((v) => !v)}
          showJsonToggle={selectedType === "dictionary"}
          jsonMode={drafts.dictJsonMode}
          onToggleJson={drafts.handleToggleDictJsonMode}
          showStyleLock={selectedType === "style" && Boolean(activeDrama)}
          styleLockLabel={drafts.styleDetail?.is_locked ? "重新确认画风锁" : "设为本剧画风锁"}
          onLockStyle={() => void actions.handleLockStyleToDrama()}
          styleLocking={actions.styleLocking}
          onOpenInspector={() => setInspectorExpanded(true)}
          saveLabel={saveLabel}
          saving={actions.saving || actions.styleSaving}
          saveEnabled={saveEnabled}
          onSave={actions.handleSaveCurrent}
          isCatalogInline={isCatalogInline}
          onOpenCatalogDrawer={() => setCatalogDrawerOpen(true)}
          sandboxVisible={sandboxVisible}
          onToggleSandbox={() => {
            if (isSandboxInline) setSandboxOpen(!sandboxOpen)
            else setSandboxDrawerOpen(true)
          }}
        />

        <div className="bg-canvas min-h-0 flex-1 overflow-y-auto overscroll-contain p-6">
          <PromptCanvasRouter
            loading={data.loading}
            selectedType={selectedType}
            showDiff={showDiff}
            currentPrompt={data.currentPrompt}
            currentDict={data.currentDict}
            currentStyleCard={data.currentStyleCard}
            onLoadData={() => void data.loadData()}
            editSystemPrompt={drafts.editSystemPrompt}
            editUserTemplate={drafts.editUserTemplate}
            onSystemChange={drafts.setEditSystemPrompt}
            onUserChange={drafts.setEditUserTemplate}
            systemRef={drafts.systemPromptRef}
            userRef={drafts.userTemplateRef}
            onFieldSelect={drafts.handleFieldSelect}
            onInsertVariable={drafts.handleInsertVariable}
            onExpandField={setExpandField}
            onCopyText={actions.handleCopyText}
            editDictItems={drafts.editDictItems}
            dictJsonMode={drafts.dictJsonMode}
            dictRawJson={drafts.dictRawJson}
            onRawJsonChange={drafts.setDictRawJson}
            onAddDictRow={drafts.handleAddDictRow}
            onDeleteDictRow={drafts.handleDeleteDictRow}
            onUpdateDictMapping={drafts.handleUpdateDictMapping}
            onUpdateDictWord={drafts.handleUpdateDictWord}
            styleGroups={data.currentCardGroups}
            selectedGroupCode={drafts.selectedGroupCode}
            onSelectGroup={drafts.setSelectedGroupCode}
            styleDetail={drafts.styleDetail}
            editSlots={drafts.editSlots}
            onSlotChange={(slotNo, value) =>
              drafts.setEditSlots((prev) => ({ ...prev, [String(slotNo)]: value }))
            }
            editH3Opening={drafts.editH3Opening}
            onH3Change={drafts.setEditH3Opening}
            editAssetCoreZh={drafts.editAssetCoreZh}
            onAssetCoreChange={drafts.setEditAssetCoreZh}
            styleReadOnly={styleReadOnly}
            lockedCardCode={data.stylesData?.locked_card_code}
            lockedGroupCode={data.stylesData?.locked_group_code}
          />
        </div>
      </main>

      {/* 右沙箱：>=1280px 且未收起时内联浮岛；<1280px 转抽屉 */}
      {sandboxOpen ? (
        <aside className="surface-island hidden w-[360px] shrink-0 flex-col overflow-hidden rounded-2xl bg-background xl:flex">
          <div className="border-border flex h-12 shrink-0 items-center justify-between gap-2 border-b bg-background px-4">
            <span className="text-ui-title text-foreground font-semibold">沙箱调试</span>
            {selectedType === "prompt" ? (
              <Badge variant="muted" size="sm" className="font-mono tabular-nums">
                ~{estimatedTokens} tok
              </Badge>
            ) : null}
          </div>
          {sandboxPanel}
        </aside>
      ) : null}

      <PromptStudioOverlays
        pendingGuardDescription={actions.pendingGuard?.description || null}
        onStay={() => actions.setPendingGuard(null)}
        onDiscard={actions.confirmDiscard}
        onSaveAndSwitch={() => void actions.confirmSaveAndRun()}
        expandField={expandField}
        expandInitialValue={expandField === "system" ? drafts.editSystemPrompt : drafts.editUserTemplate}
        onExpandConfirm={(next) => {
          if (expandField === "system") drafts.setEditSystemPrompt(next)
          else drafts.setEditUserTemplate(next)
          setExpandField(null)
        }}
        onExpandOpenChange={(open) => {
          if (!open) setExpandField(null)
        }}
        inspectorOpen={inspectorExpanded}
        onInspectorOpenChange={setInspectorExpanded}
        inspectorKey={`dialog-inspector-${selectedType}`}
        inspectorProps={{
          projectDir: activePath,
          dramaId: activeDrama?.id,
          initialStage: selectedType === "style" ? "assets" : "storyboard",
          initialCard: data.currentStyleCard?.code || "K01",
          initialGroup: drafts.selectedGroupCode || "P01",
        }}
        catalogDrawerOpen={catalogDrawerOpen}
        onCatalogDrawerOpenChange={setCatalogDrawerOpen}
        catalogSidebar={renderCatalogSidebar(() => setCatalogDrawerOpen(false))}
        sandboxDrawerOpen={sandboxDrawerOpen}
        onSandboxDrawerOpenChange={setSandboxDrawerOpen}
        sandboxDrawer={sandboxDrawerBody}
      />
    </div>
  )
}
