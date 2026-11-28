import { Database, FileEdit, Palette, RefreshCw } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { cn } from "@/lib/utils"
import { PromptEditorCanvas } from "./PromptEditorCanvas"
import { PromptDiffView } from "./PromptDiffView"
import { DictionaryEditorCanvas } from "./DictionaryEditorCanvas"
import { StyleEditorCanvas } from "./StyleEditorCanvas"
import { EmptyBlock, CARD_CLASS } from "./PromptSharedPrimitives"
import type { DictionaryEntry, DictionaryItem, PromptItem, StyleCardItem, StyleDetailResponse, StyleGroup } from "@/types"

export interface PromptCanvasRouterProps {
  loading: boolean
  selectedType: "prompt" | "dictionary" | "style"
  showDiff: boolean
  currentPrompt: PromptItem | null
  currentDict: DictionaryItem | null
  currentStyleCard: StyleCardItem | null
  onLoadData: () => void
  // 提示词草稿与编辑接线
  editSystemPrompt: string
  editUserTemplate: string
  onSystemChange: (v: string) => void
  onUserChange: (v: string) => void
  systemRef: React.RefObject<HTMLTextAreaElement | null>
  userRef: React.RefObject<HTMLTextAreaElement | null>
  onFieldSelect: (field: "system" | "user", event: React.SyntheticEvent<HTMLTextAreaElement>) => void
  onInsertVariable: (name: string) => void
  onExpandField: (field: "system" | "user") => void
  onCopyText: (text: string, label: string) => void
  // 词典草稿
  editDictItems: Array<DictionaryEntry | string>
  dictJsonMode: boolean
  dictRawJson: string
  onRawJsonChange: (v: string) => void
  onAddDictRow: () => void
  onDeleteDictRow: (index: number) => void
  onUpdateDictMapping: (index: number, field: keyof DictionaryEntry, value: string) => void
  onUpdateDictWord: (index: number, value: string) => void
  // 画风草稿
  styleGroups: StyleGroup[]
  selectedGroupCode: string
  onSelectGroup: (code: string) => void
  styleDetail: StyleDetailResponse["style"] | null
  editSlots: Record<string, string>
  onSlotChange: (slotNo: number, value: string) => void
  editH3Opening: string
  onH3Change: (v: string) => void
  editAssetCoreZh: string
  onAssetCoreChange: (v: string) => void
  styleReadOnly: boolean
  lockedCardCode?: string | null
  lockedGroupCode?: string | null
}

/** 按选中类型路由到三套画布：加载骨架 / 空态兜底在这里统一处理 */
export function PromptCanvasRouter(props: PromptCanvasRouterProps) {
  const {
    loading,
    selectedType,
    showDiff,
    currentPrompt,
    currentDict,
    currentStyleCard,
    onLoadData,
    styleReadOnly,
  } = props

  if (loading && !currentPrompt && !currentDict && !currentStyleCard) {
    return (
      <div className="flex w-full flex-col gap-5">
        <div className={cn(CARD_CLASS, "space-y-3 p-5")}>
          <Skeleton className="h-6 w-72" />
          <Skeleton className="h-3 w-full" />
          <Skeleton className="h-3 w-2/3" />
        </div>
        {[0, 1].map((i) => (
          <div key={i} className={cn(CARD_CLASS, "space-y-3 p-5")}>
            <Skeleton className="h-4 w-40" />
            <Skeleton className="h-24 w-full" />
          </div>
        ))}
      </div>
    )
  }

  if (selectedType === "prompt") {
    if (!currentPrompt) {
      return (
        <div className={cn(CARD_CLASS, "mx-auto w-full")}>
          <EmptyBlock
            icon={<FileEdit className="size-8 opacity-40" />}
            title="暂无可用指令"
            hint="点击左栏刷新指令库，或先在剧目工作台导入小说。"
            action={
              <Button variant="outline" size="sm" onClick={onLoadData} className="text-ui-label">
                <RefreshCw className="size-3.5" />
                刷新指令库
              </Button>
            }
          />
        </div>
      )
    }
    if (showDiff) {
      return (
        <PromptDiffView
          prompt={currentPrompt}
          editSystemPrompt={props.editSystemPrompt}
          editUserTemplate={props.editUserTemplate}
          onSystemChange={props.onSystemChange}
          onUserChange={props.onUserChange}
          systemRef={props.systemRef}
          userRef={props.userRef}
          onFieldSelect={props.onFieldSelect}
        />
      )
    }
    return (
      <PromptEditorCanvas
        prompt={currentPrompt}
        editSystemPrompt={props.editSystemPrompt}
        editUserTemplate={props.editUserTemplate}
        onSystemChange={props.onSystemChange}
        onUserChange={props.onUserChange}
        systemRef={props.systemRef}
        userRef={props.userRef}
        onFieldSelect={props.onFieldSelect}
        onInsertVariable={props.onInsertVariable}
        onExpandField={props.onExpandField}
        onCopyText={props.onCopyText}
      />
    )
  }

  if (selectedType === "dictionary") {
    return currentDict ? (
      <DictionaryEditorCanvas
        dict={currentDict}
        editItems={props.editDictItems}
        jsonMode={props.dictJsonMode}
        rawJson={props.dictRawJson}
        onRawJsonChange={props.onRawJsonChange}
        onAddRow={props.onAddDictRow}
        onDeleteRow={props.onDeleteDictRow}
        onUpdateMapping={props.onUpdateDictMapping}
        onUpdateWord={props.onUpdateDictWord}
      />
    ) : (
      <div className={cn(CARD_CLASS, "mx-auto w-full")}>
        <EmptyBlock
          icon={<Database className="size-8 opacity-40" />}
          title="暂无规范控制词典"
          hint="刷新指令库后，词典会出现在左栏「规范控制词典」分组。"
        />
      </div>
    )
  }

  return currentStyleCard ? (
    <StyleEditorCanvas
      card={currentStyleCard}
      groups={props.styleGroups}
      selectedGroupCode={props.selectedGroupCode}
      onSelectGroup={props.onSelectGroup}
      styleDetail={props.styleDetail}
      editSlots={props.editSlots}
      onSlotChange={props.onSlotChange}
      editH3Opening={props.editH3Opening}
      onH3Change={props.onH3Change}
      editAssetCoreZh={props.editAssetCoreZh}
      onAssetCoreChange={props.onAssetCoreChange}
      readOnly={styleReadOnly}
      lockedCardCode={props.lockedCardCode}
      lockedGroupCode={props.lockedGroupCode}
      onCopyText={props.onCopyText}
    />
  ) : (
    <div className={cn(CARD_CLASS, "mx-auto w-full")}>
      <EmptyBlock
        icon={<Palette className="size-8 opacity-40" />}
        title="未读取到画风中枢"
        hint="画风注册表为空时会回退到系统默认 3D 国漫半写实。"
      />
    </div>
  )
}
