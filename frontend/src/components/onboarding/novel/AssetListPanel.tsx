import * as React from "react"
import { Boxes, ClipboardCopy, ClipboardPaste, Info, X } from "lucide-react"

import { AssetDetailDialog } from "@/components/onboarding/novel/AssetDetailDialog"
import { ExternalResultDialog } from "@/components/onboarding/novel/ExternalResultDialog"
import { SectionCard } from "@/components/onboarding/novel/SectionCard"
import { TooltipHint } from "@/components/common/TooltipHint"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "@/components/ui/empty"
import { Input } from "@/components/ui/input"
import {
  assetExtractManyCostNote,
  assetKindLabel,
  assetPanelStopAction,
  assetStateBadge,
  assetUpdateItemOf,
} from "@/lib/novelFlow"
import type { AssetListItem, AssetUpdateItem } from "@/types"
import { cn } from "@/lib/utils"

/**
 * 资产清单面板（C-ASSET-UI-MULTI@1）：第 4 步的主体。
 *
 * 只做三件事：展示后端算好的每条资产（图号 / 类型 / 名称 / 用途 / 描述 / 状态 / 出场集）、
 * 提供锁定前的编辑（改名 / 用途 / 描述 / 删除 / 合并）、逐条「生成这张图」入口。
 * 清单只由提取生成：面板不再提供任何手动新增入口，存量条目照常展示与编辑。
 * 状态、图号、名称归一全部由后端决定：这里不推导、不编号、不猜状态。
 *
 * 布局纪律：每一条资产是一行 `flex-nowrap` + `truncate`，长文本单行截断、绝不换行；
 * 不写手机端断点（窄栏里靠横向挤压与截断，而不是折行）。
 */
export interface AssetListPanelProps {
  /** 当前正在整理的集号（清单按集读取，锁定也按集） */
  ep: number
  items: readonly AssetListItem[]
  locked: boolean
  loading: boolean
  /** 等价于 `extractingScope !== null`，供停止按钮判定 */
  extracting: boolean
  /** 当前提取范围：单集 / 多集；null 表示没有在提取 */
  extractingScope: "single" | "many" | null
  /** 升序待提取集（已有正式剧本 + 清单未锁定） */
  pendingEps: readonly number[]
  saving: boolean
  /** 后端返回的清单说明（迁移跳过行、提取补充说明等），原样展示 */
  notes: readonly string[]
  /** 提取降级原因（未配置模型 / 调用失败）；空串表示没有降级 */
  degradedReason: string
  /** 现在能不能发起清单动作（大模型请求 / 两个连出队列任一在跑时为 false） */
  canRun: boolean
  /** 提取中是否正在向服务端发送取消信号（停止按钮据此禁用） */
  stopping: boolean
  onExtract: () => void
  /** 多集提取入口：一次动作覆盖全部待提取集 */
  onExtractMany: () => void
  /** 提取中的停止入口：复用页面的大模型取消（同一个 request_id） */
  onStop: () => void
  onUpdate: (items: AssetUpdateItem[]) => void
  onToggleLock: (locked: boolean) => void
  onGenerateImage: (item: AssetListItem) => void
  /** 剧目路径：外部提示词导出 / 结果导入要用 */
  dramaPath: string
  /** 外部结果导入成功后刷新这一集的清单 */
  onRefresh?: (ep: number) => void
  /** 资产管理视图：隐藏提取入口与成本说明，提取只从剧本管理卡进入 */
  hideExtract?: boolean
}

interface DraftFields {
  name: string
  purpose: string
  description: string
}

/** 同一份草稿里只保留名称 / 用途 / 描述三个可编辑文本字段 */
function draftOf(item: AssetListItem): DraftFields {
  return { name: item.name, purpose: item.purpose, description: item.description }
}

/** 去重且保持首次出现顺序：合并时写 aliases 用 */
function uniqueText(values: readonly string[]): string[] {
  const seen = new Set<string>()
  const result: string[] = []
  for (const value of values) {
    const text = value.trim()
    if (!text || seen.has(text)) continue
    seen.add(text)
    result.push(text)
  }
  return result
}

function AssetListPanelImpl({
  ep,
  items,
  locked,
  loading,
  extracting,
  extractingScope,
  pendingEps,
  saving,
  notes,
  degradedReason,
  canRun,
  stopping,
  onExtract,
  onExtractMany,
  onStop,
  onUpdate,
  onToggleLock,
  onGenerateImage,
  dramaPath,
  onRefresh,
  hideExtract = false,
}: AssetListPanelProps) {
  const [drafts, setDrafts] = React.useState<Record<string, DraftFields>>({})
  /** 外部结果弹窗：null=关闭；否则记录打开时落在哪个页签 */
  const [externalMode, setExternalMode] = React.useState<"export" | "import" | null>(null)
  /** 合并选择：最多两条，先选的是目标条目（名称保留、另一条名进 aliases） */
  const [selected, setSelected] = React.useState<string[]>([])
  /** 待确认删除的条目：非 null 时弹确认框——删除不可撤，单击 X 不直接删 */
  const [pendingDelete, setPendingDelete] = React.useState<AssetListItem | null>(null)
  /** 正在查看详情的条目：行内长文本被截断，详情弹窗是触屏也能到达的完整入口 */
  const [detailItem, setDetailItem] = React.useState<AssetListItem | null>(null)

  // 草稿按条目懒创建：没编辑过的字段直接回退到后端值；父组件按 revision 重挂载，
  // 每次保存 / 提取后草稿自动归位（不在 effect 里 setState，避免多余渲染）。
  const busy = loading || extracting || saving
  const disabled = !canRun || busy
  /** 提取中的停止入口：不在提取中时不显示（口径见 assetPanelStopAction） */
  const stopAction = assetPanelStopAction(extracting, stopping)
  /** 多集按钮旁的成本口径：N 集各 1~3 次模型调用；N=0 时说明没有可提取的集 */
  const manyCostNote = assetExtractManyCostNote(pendingEps.length)
  /** 头部统计：只按后端给的派生状态计数，不在这里推断图片是否存在 */
  const readyCount = items.filter((item) => item.state === "ready").length
  const inheritedCount = items.filter((item) => item.state === "inherited").length
  const waitingCount = items.length - readyCount - inheritedCount

  const toggleSelected = React.useCallback((code: string) => {
    setSelected((current) => {
      if (current.includes(code)) return current.filter((item) => item !== code)
      if (current.length >= 2) return [current[1], code]
      return [...current, code]
    })
  }, [])

  const patchDraft = (item: AssetListItem, field: keyof DraftFields, value: string) => {
    setDrafts((current) => ({
      ...current,
      [item.code]: { ...(current[item.code] ?? draftOf(item)), [field]: value },
    }))
  }

  /**
   * 失焦提交一个字段：用当前 props.items 全量重建请求体，只替换这一条的这一项。
   * 名称清空不提交（后端会拒），直接把草稿还原成后端值。
   */
  const commitField = (item: AssetListItem, field: keyof DraftFields) => {
    const draft = drafts[item.code]
    if (!draft) return
    const value = field === "name" ? draft.name.trim() : draft[field]
    if (field === "name" && !value) {
      setDrafts((current) => ({ ...current, [item.code]: draftOf(item) }))
      return
    }
    if (value === item[field]) return
    const payload = items.map(assetUpdateItemOf)
    const target = payload.find((entry) => entry.code === item.code)
    if (!target) return
    target[field] = value
    onUpdate(payload)
  }

  const removeItem = (item: AssetListItem) => {
    onUpdate(items.filter((entry) => entry.code !== item.code).map(assetUpdateItemOf))
  }

  /** 合并为一条：保留先选中的条目，把另一条的名称并入它的 aliases，再删除另一条 */
  const mergeSelected = () => {
    if (selected.length !== 2) return
    const kept = items.find((item) => item.code === selected[0])
    const merged = items.find((item) => item.code === selected[1])
    if (!kept || !merged) return
    const payload = items
      .filter((item) => item.code !== merged.code)
      .map(assetUpdateItemOf)
    const target = payload.find((entry) => entry.code === kept.code)
    if (!target) return
    target.aliases = uniqueText([...target.aliases, merged.name, ...merged.aliases]).filter(
      (alias) => alias !== target.name,
    )
    onUpdate(payload)
    setSelected([])
  }


  return (
    <SectionCard
      icon={Boxes}
      title="资产清单"
      skill="drama-assets · 资产清单"
      description={
        inheritedCount > 0
          ? `第 ${ep} 集 · 共 ${items.length} 条 · 已出图 ${readyCount} · 沿用 ${inheritedCount} · 待出图 ${waitingCount}`
          : `第 ${ep} 集 · 共 ${items.length} 条 · 已出图 ${readyCount} · 待出图 ${waitingCount}`
      }
      badge={
        <Badge variant={locked ? "success" : "muted"} size="sm" className="shrink-0">
          {locked ? "已锁定" : "未锁定"}
        </Badge>
      }
      titleAction={
        <div className="flex items-center gap-1">
          <TooltipHint hint="复制资产提示词到外部模型">
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label="复制资产提示词"
              onClick={() => setExternalMode("export")}
            >
              <ClipboardCopy />
            </Button>
          </TooltipHint>
          <TooltipHint hint="粘贴外部模型返回的资产结果">
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label="粘贴外部资产结果"
              onClick={() => setExternalMode("import")}
            >
              <ClipboardPaste />
            </Button>
          </TooltipHint>
        </div>
      }
      action={
        <>
          {!locked && selected.length === 2 ? (
            <Button size="sm" variant="outline" onClick={mergeSelected}>
              合并为一条
            </Button>
          ) : null}
          <Button
            size="sm"
            variant={locked ? "ghost" : "default"}
            disabled={disabled || (!locked && items.length === 0)}
            onClick={() => onToggleLock(!locked)}
          >
            {locked ? "解锁修改" : "确认锁定并继续分镜"}
          </Button>
        </>
      }
      bodyClassName="gap-2"
    >
      {hideExtract ? null : (
        <div className="flex min-w-0 flex-col gap-1.5">
          {/* 提取区：只放与「生成清单」相关的动作；窄栏横向滚动，不折行 */}
          <div className="flex min-w-0 flex-nowrap items-center gap-1.5 overflow-x-auto">
            <Button
              size="sm"
              variant="outline"
              className="shrink-0"
              disabled={disabled}
              aria-label="提取本集"
              onClick={onExtract}
            >
              {extractingScope === "single"
                ? "提取中"
                : items.length > 0
                  ? "重新提取"
                  : "提取清单"}
            </Button>
            <Button
              size="sm"
              variant="outline"
              className="shrink-0"
              disabled={disabled || pendingEps.length === 0}
              onClick={onExtractMany}
            >
              {extractingScope === "many"
                ? "提取中…"
                : `提取全部待提集（${pendingEps.length}）`}
            </Button>
            {/* 提取中的停止入口：整链没在 running，底部主停止按钮不渲染，这里必须能找到 */}
            {stopAction ? (
              <Button
                size="sm"
                variant="outline"
                className="shrink-0"
                disabled={stopAction.disabled}
                onClick={onStop}
              >
                {stopAction.label}
              </Button>
            ) : null}
          </div>
          <p className="text-ui-label min-w-0 break-words text-muted-foreground">
            {manyCostNote}
          </p>
        </div>
      )}

      {/* 提取降级（未配置模型 / 调用失败）：灰栏原样说明，不阻断锁定 */}
      {degradedReason ? (
        <p className="text-ui-label min-w-0 rounded-md border border-border bg-muted/30 p-1.5 text-muted-foreground">
          {degradedReason}
        </p>
      ) : null}

      {notes.length > 0 ? (
        <div className="flex min-w-0 flex-col gap-0.5">
          {notes.map((note, index) => (
            <p
              key={index}
              className="text-ui-label min-w-0 break-words text-muted-foreground"
            >
              {`· ${note}`}
            </p>
          ))}
        </div>
      ) : null}

      {loading ? (
        <p className="text-ui-label text-muted-foreground">正在读取资产清单…</p>
      ) : items.length === 0 ? (
        <Empty className="bg-card min-h-32 rounded-lg border border-dashed">
          <EmptyHeader>
            <EmptyTitle className="text-ui-body">还没有资产清单</EmptyTitle>
            <EmptyDescription className="text-ui-label">
              从这一集的剧本提取人物、群像、场景、道具；每集 1~3 次模型调用，不会出图。
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      ) : (
        <div className="flex min-w-0 flex-col gap-1">
          {items.map((item) => {
            const draft = drafts[item.code] ?? draftOf(item)
            const status = assetStateBadge(item)

            const isSelected = selected.includes(item.code)
            return (
              <div
                key={item.code || `${item.kind}-${item.name}`}
                className={cn(
                  "flex min-w-0 flex-col gap-2 rounded-lg border p-4 transition-colors duration-150",
                  isSelected
                    ? "border-primary/50 bg-primary/5"
                    : "border-border hover:bg-muted/40"
                )}
              >
                {/* 第一行：身份与状态；操作只留一个生成图 + 删除 */}
                <div className="flex min-w-0 items-center gap-1.5">
                  {!locked ? (
                    <Checkbox
                      checked={isSelected}
                      onCheckedChange={() => toggleSelected(item.code)}
                      aria-label={`选择 ${item.name}`}
                      className="size-4 shrink-0"
                    />
                  ) : null}
                  <Badge variant="muted" size="sm" className="shrink-0 font-mono">
                    {item.code || "待编号"}
                  </Badge>
                  <Badge variant="outline" size="sm" className="shrink-0">
                    {assetKindLabel(item.kind)}
                  </Badge>
                  <Input
                    className="h-7 min-w-0 flex-1"
                    value={draft.name}
                    disabled={locked || disabled}
                    aria-label={`${item.code} 名称`}
                    onChange={(event) => patchDraft(item, "name", event.target.value)}
                    onBlur={() => commitField(item, "name")}
                  />

                  <Badge variant={status.tone} size="sm" className="shrink-0">
                    {status.label}
                  </Badge>
                  {item.state !== "ready" ? (
                    <Button
                      size="sm"
                      variant="outline"
                      className="shrink-0"
                      disabled={disabled}
                      onClick={() => onGenerateImage(item)}
                    >
                      生成这张图
                    </Button>
                  ) : null}
                  <TooltipHint hint="查看详情">
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      className="shrink-0"
                      aria-label={`查看 ${item.name || item.code} 详情`}
                      onClick={() => setDetailItem(item)}
                    >
                      <Info />
                    </Button>
                  </TooltipHint>
                  {!locked ? (
                    <TooltipHint hint="删除这条资产">
                      <Button
                        size="icon-sm"
                        variant="ghost"
                        className="shrink-0"
                        aria-label={`删除 ${item.name}`}
                        disabled={disabled}
                        onClick={() => setPendingDelete(item)}
                      >
                        <X />
                      </Button>
                    </TooltipHint>
                  ) : null}
                </div>

                {/* 第二行：用途 + 描述，各有独立宽度，不再挤在名称那一行 */}
                <div className="flex min-w-0 items-center gap-2">
                  <Input
                    className="h-7 w-28 shrink-0"
                    value={draft.purpose}
                    disabled={locked || disabled}
                    placeholder="用途"
                    aria-label={`${item.code} 用途`}
                    onChange={(event) => patchDraft(item, "purpose", event.target.value)}
                    onBlur={() => commitField(item, "purpose")}
                  />
                  <Input
                    className="h-7 min-w-0 flex-1"
                    value={draft.description}
                    disabled={locked || disabled}
                    placeholder="外观或用途描述"
                    aria-label={`${item.code} 描述`}
                    onChange={(event) => patchDraft(item, "description", event.target.value)}
                    onBlur={() => commitField(item, "description")}
                  />
                </div>
              </div>
            )
          })}
        </div>
      )}


      {locked ? (
        <p className="text-ui-label text-muted-foreground">
          已锁定：如需改名或删条目，先点「解锁修改」。
        </p>
      ) : null}

      {/* 删除确认：单点 X 不直接删，条目一旦保存就不可在本页恢复 */}
      <AlertDialog
        open={pendingDelete !== null}
        onOpenChange={(open) => {
          if (!open) setPendingDelete(null)
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>删除这条资产？</AlertDialogTitle>
            <AlertDialogDescription>
              {pendingDelete
                ? `「${pendingDelete.name || pendingDelete.code || "待编号"}」会从第 ${ep} 集的清单里删除。如需恢复，只能重新提取（会重新识别与编号）。`
                : ""}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>先不删</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                const target = pendingDelete
                setPendingDelete(null)
                if (target) removeItem(target)
              }}
            >
              删除
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AssetDetailDialog
        item={detailItem}
        notes={notes}
        onOpenChange={(open) => {
          if (!open) setDetailItem(null)
        }}
      />

      <ExternalResultDialog
        kind="asset"
        open={externalMode !== null}
        initialMode={externalMode ?? "export"}
        onOpenChange={(open) => {
          if (!open) setExternalMode(null)
        }}
        dramaPath={dramaPath}
        ep={ep}
        onImported={() => onRefresh?.(ep)}
      />
    </SectionCard>
  )
}

/**
 * memo 化：清单行数多、重渲染代价高；props 全部引用稳定（页面侧 useCallback）
 * 时，写剧本流式等无关更新不再连带重渲染。
 */
export const AssetListPanel = React.memo(AssetListPanelImpl)
