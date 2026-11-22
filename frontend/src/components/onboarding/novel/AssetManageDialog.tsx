import * as React from "react"
import { Info } from "lucide-react"

import { AssetDetailDialog } from "@/components/onboarding/novel/AssetDetailDialog"
import { AssetListPanel } from "@/components/onboarding/novel/AssetListPanel"
import { StylePickerRow } from "@/components/onboarding/novel/StylePickerRow"
import { TooltipHint } from "@/components/common/TooltipHint"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { assetKindLabel, assetStateBadge } from "@/lib/novelFlow"
import type { AssetListItem, AssetUpdateItem } from "@/types"

export interface AssetManageView {
  items: AssetListItem[]
  locked: boolean
  notes: string[]
  degradedReason: string
  revision: number
}

export interface AssetManageDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  episodes: readonly { ep: number }[]
  views: Readonly<Record<number, AssetManageView>>
  canRun: boolean
  onUpdate: (ep: number, items: AssetUpdateItem[]) => void
  onToggleLock: (ep: number, locked: boolean) => void
  onGenerateImage: (ep: number, item: AssetListItem) => void
  /** 剧目路径：外部资产结果导入导出用 */
  dramaPath: string
  /** 外部结果导入成功后刷新该集清单 */
  onRefresh: (ep: number) => void
  /** 画风卡行：标签（stylePickerLabel 产物）与打开选择弹窗 */
  styleLabel: string
  onOpenStylePicker: () => void
  /** 画风是否已选：没选时在页头提示，出图另有后端的画风锁门兜底 */
  styleReady: boolean
  /** 出图台批量出图：勾选的资产一次报价、逐条带令牌生成 */
  onGenerateImages: (items: AssetListItem[]) => void
}

// 分类顺序对齐后端 KIND_ORDER：群像紧跟人物（同为人物类资产），再是场景、道具
const KIND_FILTERS = ["all", "character", "group", "scene", "prop"] as const

/**
 * 资产管理弹窗（C-ASSET-MANAGE）。
 *
 * 查看与管理三页签：按资产去重聚合 + 分类筛选、按集视图编辑/锁定/出图、
 * 出图台批量勾选一键出图。提取是剧本管理卡上的独立动作，这里不提供提取入口。
 * 页头带画风卡行：画风从「提取资产提示词」这一步起才被消费，入口挂在资产侧。
 */
export function AssetManageDialog({
  open,
  onOpenChange,
  episodes,
  views,
  canRun,
  onUpdate,
  onToggleLock,
  onGenerateImage,
  dramaPath,
  onRefresh,
  styleLabel,
  onOpenStylePicker,
  styleReady,
  onGenerateImages,
}: AssetManageDialogProps) {
  const [tab, setTab] = React.useState("assets")
  const [kind, setKind] = React.useState<string>("all")
  const [epFilter, setEpFilter] = React.useState<string>("all")
  const [epValue, setEpValue] = React.useState<string>("")
  const [detail, setDetail] = React.useState<{ item: AssetListItem; ep: number } | null>(null)
  /** 出图台勾选：存资产图号（跨集去重后的行以 code 为键） */
  const [deskSelected, setDeskSelected] = React.useState<ReadonlySet<string>>(new Set())

  /** 按资产名（缺省用图号）跨集合并：同一人物/场景只出现一次，出场集累加 */
  const rows = React.useMemo(() => {
    const map = new Map<string, { item: AssetListItem; eps: number[] }>()
    for (const [key, view] of Object.entries(views)) {
      const ep = Number(key)
      for (const item of view.items) {
        const nameKey = (item.name || item.code || "").trim().toLowerCase()
        if (!nameKey) continue
        const row = map.get(nameKey)
        if (row) {
          if (!row.eps.includes(ep)) row.eps.push(ep)
        } else {
          map.set(nameKey, { item, eps: [ep] })
        }
      }
    }
    return [...map.values()]
      .map((row) => ({ ...row, eps: [...row.eps].sort((a, b) => a - b) }))
      .sort((a, b) => (a.item.code || "").localeCompare(b.item.code || ""))
  }, [views])

  const filtered = rows.filter((row) => {
    if (kind !== "all" && row.item.kind !== kind) return false
    if (epFilter !== "all" && !row.eps.includes(Number(epFilter))) return false
    return true
  })

  const activeEp = epValue || String(episodes[0]?.ep ?? "")
  const activeView: AssetManageView = views[Number(activeEp)] ?? {
    items: [],
    locked: false,
    notes: [],
    degradedReason: "",
    revision: 0,
  }

  const lockedCount = episodes.filter((episode) => views[episode.ep]?.locked === true).length
  const readyCount = rows.filter((row) => row.item.state === "ready").length

  /* ---- 出图台：按出图状态分组，组内勾选后一键批量报价/生成 ---- */
  const deskGroups = React.useMemo(() => {
    const buckets: Record<string, { item: AssetListItem; eps: number[] }[]> = {
      pending: [],
      ready: [],
      inherited: [],
    }
    for (const row of rows) {
      const key =
        row.item.state === "ready" ? "ready" : row.item.state === "inherited" ? "inherited" : "pending"
      buckets[key].push(row)
    }
    return buckets
  }, [rows])

  /** 勾选的图号 → 找回行（生成回调要完整条目）；按图号去重 */
  const deskSelectedRows = React.useMemo(() => {
    const picked: { item: AssetListItem; eps: number[] }[] = []
    for (const row of rows) {
      const key = (row.item.code || row.item.name || "").trim()
      if (key && deskSelected.has(key)) picked.push(row)
    }
    return picked
  }, [rows, deskSelected])

  const toggleDeskRow = (key: string) => {
    setDeskSelected((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const toggleDeskGroup = (groupRows: { item: AssetListItem; eps: number[] }[]) => {
    const keys = groupRows
      .map((row) => (row.item.code || row.item.name || "").trim())
      .filter(Boolean)
    const allOn = keys.every((key) => deskSelected.has(key))
    setDeskSelected((prev) => {
      const next = new Set(prev)
      for (const key of keys) {
        if (allOn) next.delete(key)
        else next.add(key)
      }
      return next
    })
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[88dvh] max-w-5xl flex-col gap-4 overflow-hidden">
        <DialogHeader className="pb-1">
          <DialogTitle>
            <span className="text-ui-title">资产管理</span>
          </DialogTitle>
          <DialogDescription>
            <span className="text-ui-label">
              {`本剧目共 ${rows.length} 条资产 · 已出图 ${readyCount} 条 · 已锁定 ${lockedCount}/${episodes.length} 集`}
            </span>
          </DialogDescription>
        </DialogHeader>

        <StylePickerRow
          label={styleLabel}
          disabled={!canRun}
          onOpenPicker={onOpenStylePicker}
        />

        {styleReady ? null : (
          <p className="text-ui-label text-destructive">
            还没选画风：资产的服装材质、场景质感、道具细节都依赖画风，先选一张画风卡。
          </p>
        )}

        <Tabs value={tab} onValueChange={setTab} className="flex min-h-0 flex-1 flex-col gap-3">
          <div className="flex min-w-0 items-center justify-between gap-2 border-b border-border/50 pb-2">
            <TabsList className="h-9 p-1">
              <TabsTrigger value="assets" className="text-ui-label px-3">按资产</TabsTrigger>
              <TabsTrigger value="episodes" className="text-ui-label px-3">按集</TabsTrigger>
              <TabsTrigger value="image-desk" className="text-ui-label px-3">出图台</TabsTrigger>
            </TabsList>

            {tab === "assets" ? (
              <div className="ml-auto flex min-w-0 items-center gap-2">
                <ToggleGroup
                  type="single"
                  value={kind}
                  onValueChange={(value) => {
                    if (value) setKind(value)
                  }}
                  className="shadow-2xs"
                >
                  {KIND_FILTERS.map((value) => (
                    <ToggleGroupItem key={value} value={value} className="text-ui-label">
                      {value === "all" ? "全部" : assetKindLabel(value as AssetListItem["kind"])}
                    </ToggleGroupItem>
                  ))}
                </ToggleGroup>
                <Select value={epFilter} onValueChange={setEpFilter}>
                  <SelectTrigger className="w-28 text-ui-label shadow-2xs">
                    <SelectValue placeholder="全部集" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部集</SelectItem>
                    {episodes.map((episode) => (
                      <SelectItem key={episode.ep} value={String(episode.ep)}>
                        {`第 ${episode.ep} 集`}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            ) : (
              <div className="ml-auto flex min-w-0 items-center gap-2">
                <Select value={activeEp} onValueChange={setEpValue}>
                  <SelectTrigger className="w-28 text-ui-label shadow-2xs">
                    <SelectValue placeholder="选择集" />
                  </SelectTrigger>
                  <SelectContent>
                    {episodes.map((episode) => (
                      <SelectItem key={episode.ep} value={String(episode.ep)}>
                        {`第 ${episode.ep} 集`}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            )}
          </div>

          <TabsContent value="assets" className="mt-2 min-h-0 flex-1 overflow-y-auto">
            <div className="rounded-lg border">
              <Table className="[&_th]:px-4 [&_td]:px-4">
                <TableHeader className="bg-muted/50">
                  <TableRow>
                    <TableHead className="text-ui-label">图号</TableHead>
                    <TableHead className="text-ui-label">名称</TableHead>
                    <TableHead className="text-ui-label">类型</TableHead>
                    <TableHead className="text-ui-label">状态</TableHead>
                    <TableHead className="text-ui-label">出场集</TableHead>
                    <TableHead className="text-ui-label w-16">操作</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filtered.length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={6}>
                        <p className="text-ui-label text-muted-foreground">
                          还没有资产：先在剧本管理卡里点「资产提取」。
                        </p>
                      </TableCell>
                    </TableRow>
                  ) : (
                    filtered.map((row) => {
                      const status = assetStateBadge(row.item)
                      return (
                        <TableRow key={`${row.item.code}-${row.eps.join(",")}`}>
                          <TableCell className="text-ui-label tabular-nums text-muted-foreground">
                            {row.item.code || "—"}
                          </TableCell>
                          <TableCell>
                            <span className="text-ui-body min-w-0 truncate font-medium">
                              {row.item.name || "待编号资产"}
                            </span>
                          </TableCell>
                          <TableCell className="text-ui-label text-muted-foreground">
                            {assetKindLabel(row.item.kind)}
                          </TableCell>
                          <TableCell>
                            <Badge variant={status.tone} size="sm">
                              {status.label}
                            </Badge>
                          </TableCell>
                          <TableCell className="text-ui-label tabular-nums text-muted-foreground">
                            {row.eps.map((ep) => `第 ${ep} 集`).join("、")}
                          </TableCell>
                          <TableCell>
                            <TooltipHint hint="查看详情">
                              <Button
                                size="icon-sm"
                                variant="ghost"
                                aria-label={`查看 ${row.item.name || row.item.code} 详情`}
                                onClick={() => setDetail({ item: row.item, ep: row.eps[0] ?? 1 })}
                              >
                                <Info />
                              </Button>
                            </TooltipHint>
                          </TableCell>
                        </TableRow>
                      )
                    })
                  )}
                </TableBody>
              </Table>
            </div>
          </TabsContent>

          <TabsContent value="episodes" className="mt-2 min-h-0 flex-1 overflow-y-auto">
            <AssetListPanel
              key={`${activeEp}-${activeView.revision}`}
              ep={Number(activeEp)}
              items={activeView.items}
              locked={activeView.locked}
              loading={false}
              extracting={false}
              extractingScope={null}
              pendingEps={[]}
              saving={false}
              notes={activeView.notes}
              degradedReason={activeView.degradedReason}
              canRun={canRun}
              stopping={false}
              hideExtract
              onExtract={() => {}}
              onExtractMany={() => {}}
              onStop={() => {}}
              onUpdate={(items) => onUpdate(Number(activeEp), items)}
              onToggleLock={(locked) => onToggleLock(Number(activeEp), locked)}
              onGenerateImage={(item) => onGenerateImage(Number(activeEp), item)}
              dramaPath={dramaPath}
              onRefresh={onRefresh}
            />
          </TabsContent>

          {/* 出图台：按出图状态分组 → 批量勾选 → 一键报价生成（每条各签一次性令牌） */}
          <TabsContent value="image-desk" className="mt-2 flex min-h-0 flex-1 flex-col gap-2">
            <div className="min-h-0 flex-1 overflow-y-auto rounded-lg border">
              {rows.length === 0 ? (
                <p className="text-ui-label text-muted-foreground p-4">
                  还没有资产：先在剧本管理卡里点「资产提取」。
                </p>
              ) : (
                ([
                  ["pending", "待出图"],
                  ["ready", "已出图"],
                  ["inherited", "沿用"],
                ] as const).map(([groupKey, groupLabel]) => {
                  const groupRows = deskGroups[groupKey]
                  if (groupRows.length === 0) return null
                  const keys = groupRows
                    .map((row) => (row.item.code || row.item.name || "").trim())
                    .filter(Boolean)
                  const allOn = keys.every((key) => deskSelected.has(key))
                  return (
                    <div key={groupKey} className="border-border border-b last:border-b-0">
                      <div className="bg-muted/40 flex items-center gap-2 px-4 py-2">
                        <Checkbox
                          checked={allOn}
                          disabled={keys.length === 0}
                          onCheckedChange={() => toggleDeskGroup(groupRows)}
                          aria-label={`全选${groupLabel}资产`}
                        />
                        <span className="text-ui-label font-medium">{`${groupLabel}（${groupRows.length}）`}</span>
                      </div>
                      {groupRows.map((row) => {
                        const key = (row.item.code || row.item.name || "").trim()
                        const status = assetStateBadge(row.item)
                        return (
                          <div
                            key={`${groupKey}-${row.item.code}-${row.eps.join(",")}`}
                            className="flex items-center gap-3 border-border border-t px-4 py-2 first:border-t-0"
                          >
                            <Checkbox
                              checked={key !== "" && deskSelected.has(key)}
                              onCheckedChange={() => key && toggleDeskRow(key)}
                              aria-label={`选择 ${row.item.name || row.item.code}`}
                            />
                            <span className="text-ui-label w-20 shrink-0 truncate tabular-nums text-muted-foreground">
                              {row.item.code || "—"}
                            </span>
                            <span className="text-ui-body min-w-0 flex-1 truncate font-medium">
                              {row.item.name || "待编号资产"}
                            </span>
                            <span className="text-ui-label hidden shrink-0 text-muted-foreground sm:inline">
                              {assetKindLabel(row.item.kind)}
                            </span>
                            <Badge variant={status.tone} size="sm">
                              {status.label}
                            </Badge>
                          </div>
                        )
                      })}
                    </div>
                  )
                })
              )}
            </div>
            <div className="flex items-center justify-between gap-2 rounded-xl border border-border/60 bg-muted/20 px-4 py-2.5 shadow-2xs">
              <span className="text-ui-label text-muted-foreground font-medium">
                {`已选 ${deskSelectedRows.length} 条`}
              </span>
              <Button
                size="sm"
                disabled={!canRun || deskSelectedRows.length === 0}
                onClick={() => {
                  onGenerateImages(deskSelectedRows.map((row) => row.item))
                  setDeskSelected(new Set())
                }}
                className="shadow-xs"
              >
                {`批量出图（${deskSelectedRows.length}）`}
              </Button>
            </div>
          </TabsContent>
        </Tabs>
      </DialogContent>

      <AssetDetailDialog
        item={detail?.item ?? null}
        notes={detail ? (views[detail.ep]?.notes ?? []) : []}
        onOpenChange={(next) => {
          if (!next) setDetail(null)
        }}
      />
    </Dialog>
  )
}