import * as React from "react"
import { Check, Clapperboard, Plus, RefreshCw, Trash2, X } from "lucide-react"
import { toast } from "sonner"

import { api } from "@/api/client"
import { describeRequestError } from "@/api/http"
import { StageAlertStack } from "@/components/common/StageAlertStack"
import { StageEmpty } from "@/components/common/StageEmpty"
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
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Checkbox } from "@/components/ui/checkbox"
import { Skeleton } from "@/components/ui/skeleton"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import {
  chapterCountsLoader,
  chapterKeyOf,
  collectChapterCounts,
  mergeChapterCounts,
  targetsOfDramas,
} from "@/lib/chapterCounts"
import { cn } from "@/lib/utils"
import type { DramaInfo } from "@/types"

/** 删除/撤销完成后的回调载荷：`activeDeleted` 表示当前剧目是否被一并删除。 */
export interface PickAfterDeleteInfo {
  deletedPaths: string[]
  activeDeleted: boolean
}

interface PickPageProps {
  dramas: DramaInfo[]
  loading: boolean
  activeDramaPath: string
  readError: string
  onRetry: () => void
  onPick: (drama: DramaInfo) => void
  onImport: () => void
  onAfterDelete?: (info: PickAfterDeleteInfo) => void
}

type PickStatusVariant = "muted" | "info" | "destructive"

interface PickStatus {
  label: string
  variant: PickStatusVariant
}

/** 三态判定：未开始 / 进行中 / 需要处理。数据口径沿用后端的 workspace_status。 */
function statusOf(drama: DramaInfo): PickStatus {
  if (drama.is_running) return { label: "进行中", variant: "info" }
  const workspace = drama.workspace_status
  if (workspace?.status === "failed") return { label: "需要处理", variant: "destructive" }

  const pendingWork =
    workspace?.status === "initializing" ||
    workspace?.status === "episode_plan_draft" ||
    workspace?.status === "episode_plan_locked" ||
    workspace?.status === "script_draft" ||
    (workspace?.initialized_episodes?.length ?? 0) > 0

  if (pendingWork) return { label: "进行中", variant: "info" }
  return { label: "未开始", variant: "muted" }
}

/* ============================ 卡片呈现常量 ============================ */

/**
 * 状态 → 圆点/文字配色：进行中用 info 蓝、需要处理用 destructive 红、未开始灰。
 * 语义色类可以和 text-ui-* 字号档共存（cn 的 tailwind-merge 已注册字号组）。
 */
const STATUS_TONE: Record<PickStatusVariant, { dot: string; text: string }> = {
  info: { dot: "bg-info", text: "text-info-strong" },
  destructive: { dot: "bg-destructive", text: "text-destructive-strong" },
  muted: { dot: "bg-muted-foreground/60", text: "text-muted-foreground" },
}

/** 封面 5 套柔和渐变：只用语义色，不引图片资源；书名哈希取模，保证同一本书颜色稳定。 */
const COVER_THEMES = [
  "from-primary to-primary/70",
  "from-info-strong to-info/75",
  "from-success-strong to-success/75",
  "from-accent-foreground to-accent/75",
  "from-destructive-strong to-destructive/75",
] as const

function coverThemeOf(name: string): string {
  let hash = 0
  for (let index = 0; index < name.length; index += 1) {
    hash = (hash * 31 + name.charCodeAt(index)) % 1000003
  }
  return COVER_THEMES[hash % COVER_THEMES.length]
}

/**
 * 列表顶部的次级新建入口：虚线卡，不是实心主按钮。
 * 只在有剧目时出现，空态仍由 `StageEmpty` 的大按钮负责，两种状态不会同时出现。
 */
function ImportDropCard({ onImport }: { onImport: () => void }) {
  return (
    <button
      type="button"
      onClick={onImport}
      className={cn(
        "group flex w-full items-center gap-3 rounded-xl border-2 border-dashed border-border p-3 text-left",
        "transition-colors duration-150",
        "hover:border-primary/60 hover:bg-primary/5",
        "focus-visible:ring-ring/50 focus-visible:outline-none focus-visible:ring-2"
      )}
    >
      <span className="bg-primary/10 text-primary flex size-9 shrink-0 items-center justify-center rounded-md transition-colors group-hover:bg-primary/15">
        <Plus aria-hidden="true" />
      </span>
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="text-ui-body text-foreground font-semibold transition-colors group-hover:text-primary">
          新增剧目
        </span>
        <span className="text-ui-label text-muted-foreground">
          先建一本剧，进去再传章节
        </span>
      </span>
    </button>
  )
}

/* ============================ 章节数（C-PICK-DATA@1） ============================ */

/**
 * 惰性读章节数：只为当前列表里的剧目各取一次，分批 4 个并行。
 * 缓存键、并发上限、失败 TTL、无原文短路全部收敛在 `@/lib/chapterCounts`。
 */
function useChapterCounts(dramas: DramaInfo[]): ReadonlyMap<string, number | null> {
  const [counts, setCounts] = React.useState<ReadonlyMap<string, number | null>>(
    () => new Map()
  )

  React.useEffect(() => {
    let cancelled = false

    void (async () => {
      const entries = await collectChapterCounts(chapterCountsLoader, targetsOfDramas(dramas))
      if (cancelled) return
      setCounts((previous) => mergeChapterCounts(previous, entries))
    })()

    return () => {
      cancelled = true
    }
  }, [dramas])

  return counts
}

/* ============================ 多选与删除（C-PICK-SELECTION@1） ============================ */

/** 本批可撤销的回收记录；`trashIds` 只保留尚未恢复的部分。 */
interface UndoBatch {
  trashIds: string[]
  count: number
}

function namesLabelOf(dramas: DramaInfo[]): string {
  const names = dramas.slice(0, 5).map((drama) => drama.name || "未命名剧目")
  const joined = names.join("、")
  return dramas.length > 5 ? `${joined} 等 ${dramas.length} 个` : joined
}

/* ================================== 页面 ================================== */

/**
 * ① 剧目选择 —— 全产品唯一入口。
 *
 * 一张卡就是一个动作（整卡可点，卡右上角另有独立勾选框做多选）；
 * 卡内只有两行：书名 + 章/集，状态用「圆点 + 同色文字」而不是彩色徽标。
 * 网格用最小卡宽自动填充，窗口变窄时横向滚动，不退回单列。
 */
export function PickPage({
  dramas,
  loading,
  activeDramaPath,
  readError,
  onRetry,
  onPick,
  onImport,
  onAfterDelete,
}: PickPageProps) {
  const chapterCounts = useChapterCounts(dramas)

  const [selected, setSelected] = React.useState<string[]>([])
  const [statusFilter, setStatusFilter] = React.useState<"all" | PickStatusVariant>("all")
  const [confirmOpen, setConfirmOpen] = React.useState(false)
  const [deleting, setDeleting] = React.useState(false)
  const [undo, setUndo] = React.useState<UndoBatch | null>(null)
  const [restoring, setRestoring] = React.useState(false)

  const statusCounts = React.useMemo(() => {
    const counts = { info: 0, muted: 0, destructive: 0 }
    for (const drama of dramas) {
      counts[statusOf(drama).variant] += 1
    }
    return counts
  }, [dramas])

  const displayedDramas = React.useMemo(() => {
    if (statusFilter === "all") return dramas
    return dramas.filter((drama) => statusOf(drama).variant === statusFilter)
  }, [dramas, statusFilter])

  const selectedDramas = React.useMemo(
    () => dramas.filter((drama) => selected.includes(drama.path)),
    [dramas, selected]
  )
  // 没有 path 的条目不能进删除请求：后端会把它判成「请选择要删除的剧目」，
  // 用户看到的就是一条与操作无关的报错。选择与全选都只认有 path 的卡。
  const selectableDramas = React.useMemo(() => dramas.filter((drama) => Boolean(drama.path)), [dramas])
  const allSelected = selectableDramas.length > 0 && selected.length === selectableDramas.length

  const toggleSelect = React.useCallback((path: string) => {
    if (!path) return
    setSelected((previous) =>
      previous.includes(path) ? previous.filter((item) => item !== path) : [...previous, path]
    )
  }, [])

  const toggleSelectAll = React.useCallback(() => {
    setSelected((previous) =>
      previous.length === selectableDramas.length ? [] : selectableDramas.map((drama) => drama.path)
    )
  }, [selectableDramas])

  const clearSelection = React.useCallback(() => setSelected([]), [])
  const closeUndo = React.useCallback(() => setUndo(null), [])

  const handleDelete = React.useCallback(async () => {
    // 只删「当前列表里仍然存在且已选中」的剧目：选择态与列表不同步时，
    // 宁可提示刷新，也不要把空/过期路径发给后端换来一句无关报错。
    const paths = selectedDramas.map((drama) => drama.path).filter(Boolean)
    if (paths.length === 0) {
      toast.error("所选剧目已不在列表中，请刷新后重试")
      setConfirmOpen(false)
      return
    }
    if (deleting) return
    setDeleting(true)
    try {
      const result = await api.deleteDramas(paths, paths.length)
      const deleted = result.deleted ?? []
      const skipped = result.skipped ?? []

      if (deleted.length === 0) {
        toast.error(result.message || result.error || "删除失败")
        return
      }

      if (skipped.length === 0) {
        toast.success(`已删除 ${deleted.length} 个剧目`)
      } else {
        toast.info(
          `已删除 ${deleted.length} 个，跳过 ${skipped.length} 个：${skipped[0]?.error ?? ""}`
        )
      }

      setUndo({ trashIds: deleted.map((item) => item.trash_id), count: deleted.length })
      setSelected([])

      const deletedPaths = deleted.map((item) => item.path)
      const activeDeleted =
        Boolean(activeDramaPath) &&
        deletedPaths.some((path) => path.toLowerCase() === activeDramaPath.toLowerCase())
      onAfterDelete?.({ deletedPaths, activeDeleted })
    } catch (error) {
      toast.error(describeRequestError(error))
    } finally {
      setDeleting(false)
      setConfirmOpen(false)
    }
  }, [activeDramaPath, deleting, onAfterDelete, selectedDramas])

  const handleRestore = React.useCallback(async () => {
    if (!undo || restoring) return
    setRestoring(true)
    const failed: string[] = []
    let restored = 0
    try {
      for (const trashId of undo.trashIds) {
        try {
          const res = await api.restoreDrama(trashId)
          if (res.ok) {
            restored += 1
          } else {
            failed.push(trashId)
            toast.error(res.error || "恢复失败")
          }
        } catch (error) {
          failed.push(trashId)
          toast.error(describeRequestError(error))
        }
      }
    } finally {
      setRestoring(false)
    }

    if (failed.length > 0) {
      setUndo({ trashIds: failed, count: failed.length })
      return
    }

    setUndo(null)
    if (restored > 0) toast.success(`已恢复 ${restored} 个剧目`)
    onAfterDelete?.({ deletedPaths: [], activeDeleted: false })
  }, [onAfterDelete, restoring, undo])

  return (
    <div className="scroll-region flex min-h-0 flex-1 flex-col gap-4">
      <div className="flex shrink-0 items-start justify-between gap-3">
        <div className="min-w-0 flex-1 flex flex-col gap-1">
          <h1 className="sr-only">我的剧目</h1>
          <p className="text-ui-body text-muted-foreground">
            {dramas.length > 0 ? "点一本接着往下做，做到哪一步都记着。" : "先建一本剧，进去再传章节。"}
          </p>
        </div>
        <Button variant="outline" onClick={onImport} className="shrink-0">
          <Plus aria-hidden="true" />
          新增剧目
        </Button>
      </div>

      {readError ? (
        <StageAlertStack
          items={[
            {
              level: "E1",
              code: "drama-list",
              summary: "剧目列表没读出来",
              details: [{ message: readError, hint: "检查本地 Studio 是否还在运行" }],
              action: (
                <Button variant="outline" onClick={onRetry}>
                  <RefreshCw />
                  重试
                </Button>
              ),
            },
          ]}
        />
      ) : null}

      {undo ? (
        <div className="bg-card flex shrink-0 flex-wrap items-center gap-2 rounded-xl border px-3 py-2">
          <span className="text-ui-label flex-1 text-muted-foreground" role="status">
            已删除 {undo.count} 个剧目
          </span>
          <Button variant="outline" size="sm" disabled={restoring} onClick={() => void handleRestore()}>
            {restoring ? "恢复中…" : "撤销"}
          </Button>
          <Button
            variant="ghost"
            size="icon-xs"
            aria-label="关闭提示"
            disabled={restoring}
            onClick={closeUndo}
          >
            <X />
          </Button>
        </div>
      ) : null}

      {loading ? (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(340px,1fr))] gap-3" aria-busy="true">
          {[0, 1, 2, 3, 4, 5].map((item) => (
            <Card key={item} className="flex-row items-center gap-3 p-3">
              <Skeleton className="h-14 w-10 shrink-0 rounded-md" />
              <div className="flex min-w-0 flex-1 flex-col gap-2">
                <Skeleton className="h-4 w-40" />
                <Skeleton className="h-3 w-24" />
              </div>
            </Card>
          ))}
        </div>
      ) : dramas.length === 0 ? (
        <StageEmpty
          className="min-h-[320px]"
          icon={Clapperboard}
          title="还没有剧目"
          description="先建一本剧，进去再传章节。"
          action={{ label: "新增剧目", onClick: onImport }}
        />
      ) : (
        <div className="flex flex-col gap-3">
          <ImportDropCard onImport={onImport} />

          {/* 状态筛选页签 */}
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <Tabs
              value={statusFilter}
              onValueChange={(val) => setStatusFilter(val as any)}
            >
              <TabsList className="h-8">
                <TabsTrigger value="all" className="text-ui-label px-2.5 py-1">
                  全部 ({dramas.length})
                </TabsTrigger>
                <TabsTrigger value="info" className="text-ui-label px-2.5 py-1">
                  进行中 ({statusCounts.info})
                </TabsTrigger>
                <TabsTrigger value="muted" className="text-ui-label px-2.5 py-1">
                  未开始 ({statusCounts.muted})
                </TabsTrigger>
                {statusCounts.destructive > 0 ? (
                  <TabsTrigger
                    value="destructive"
                    className="text-ui-label px-2.5 py-1 text-destructive"
                  >
                    需要处理 ({statusCounts.destructive})
                  </TabsTrigger>
                ) : null}
              </TabsList>
            </Tabs>
          </div>

          {selected.length > 0 ? (
            <div className="bg-card flex shrink-0 flex-wrap items-center gap-2 rounded-xl border px-3 py-2">
              <span className="text-ui-label font-medium tabular-nums">已选 {selected.length} 个</span>
              <Button variant="ghost" size="sm" onClick={toggleSelectAll}>
                {allSelected ? "取消全选" : "全选"}
              </Button>
              <Button variant="destructive" size="sm" onClick={() => setConfirmOpen(true)}>
                <Trash2 aria-hidden="true" />
                删除所选
              </Button>
              <Button variant="ghost" size="sm" onClick={clearSelection}>
                取消
              </Button>
            </div>
          ) : null}

          {displayedDramas.length === 0 ? (
            <div className="rounded-xl border border-dashed border-border/80 bg-muted/20 p-8 text-center flex flex-col items-center justify-center gap-2">
              <p className="text-ui-body text-muted-foreground font-medium">当前筛选下没有剧目</p>
              <Button variant="outline" size="sm" onClick={() => setStatusFilter("all")}>
                查看全部剧目
              </Button>
            </div>
          ) : (
            <ul className="grid grid-cols-[repeat(auto-fill,minmax(360px,1fr))] gap-3">
              {displayedDramas.map((drama) => {
              const status = statusOf(drama)
              const tone = STATUS_TONE[status.variant]
              const name = drama.name || "未命名剧目"
              const episodes = drama.episodes_count ?? 0
              const episodesLabel = episodes > 0 ? `${episodes} 集` : "尚未分集"
              const chapters = chapterCounts.get(chapterKeyOf(drama.path))
              const chaptersLabel =
                chapters === undefined || chapters === null ? "章节待识别" : `${chapters} 章`
              const initial = name.slice(0, 1)
              const isActive = drama.path.toLowerCase() === activeDramaPath.toLowerCase()
              const isSelected = selected.includes(drama.path)

              return (
                <li key={drama.id} className="min-w-0">
                  <div className="group relative h-full">
                    <button
                      type="button"
                      onClick={() => onPick(drama)}
                      className="block h-full w-full rounded-xl text-left focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none"
                      aria-label={`打开剧目 ${name}，${chaptersLabel}，${episodesLabel}，${status.label}`}
                    >
                      <Card
                        className={cn(
                          "h-full flex-row items-center gap-3 p-3 transition-all duration-150",
                          "group-hover:-translate-y-0.5 group-hover:border-primary/40 group-hover:shadow-md",
                          isActive && "ring-1 ring-primary/60"
                        )}
                      >
                        <div
                          className={cn(
                            "bg-gradient-to-br flex h-14 w-10 shrink-0 items-center justify-center overflow-hidden rounded-md",
                            coverThemeOf(name)
                          )}
                        >
                          <span
                            className="text-ui-title font-semibold"
                            style={{ color: "var(--primary-foreground)" }}
                          >
                            {initial}
                          </span>
                        </div>

                        <div className="flex min-w-0 flex-1 flex-col gap-1.5">
                          <TooltipHint hint={name}>
                            <span className="text-ui-body min-w-0 truncate font-semibold">
                              {name}
                            </span>
                          </TooltipHint>
                          <span className="flex min-w-0 items-center gap-2">
                            <span className="text-ui-label shrink-0 tabular-nums text-muted-foreground">
                              {chaptersLabel}
                            </span>
                            <span aria-hidden className="bg-border size-1 shrink-0 rounded-full" />
                            <span className="text-ui-label shrink-0 tabular-nums text-muted-foreground">
                              {episodesLabel}
                            </span>
                            <span
                              className={cn(
                                "text-ui-label ml-auto inline-flex shrink-0 items-center gap-1.5 font-medium",
                                tone.text,
                              )}
                            >
                              <span className={cn("size-2 shrink-0 rounded-full", tone.dot)} aria-hidden="true" />
                              {status.label}
                            </span>
                          </span>
                        </div>
                      </Card>
                    </button>

                    <div
                      className={cn(
                        "absolute top-2.5 right-2.5 z-10 transition-opacity",
                        isSelected
                          ? "opacity-100"
                          : "opacity-0 group-hover:opacity-100 focus-within:opacity-100"
                      )}
                      onClick={(e) => e.stopPropagation()}
                    >
                      <Checkbox
                        checked={isSelected}
                        onCheckedChange={() => toggleSelect(drama.path)}
                        aria-label={`选择剧目 ${name}`}
                        className="size-5 bg-card/90 shadow-2xs backdrop-blur-xs cursor-pointer"
                      />
                    </div>
                  </div>
                </li>
              )
            })}
          </ul>
        )}
      </div>
    )}

      <AlertDialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <AlertDialogContent>
          <AlertDialogHeader className="pb-1">
            <AlertDialogTitle>
              <span className="text-ui-title">{`删除 ${selected.length} 个剧目？`}</span>
            </AlertDialogTitle>
            <AlertDialogDescription>
              <span className="block text-ui-label">{namesLabelOf(selectedDramas)}</span>
              <span className="block text-ui-label">会移到本地回收目录，可撤销删除。</span>
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter className="-mx-6 -mb-6 mt-2 border-t border-border/60 bg-muted/20 px-6 py-3.5 rounded-b-2xl sm:justify-end items-center gap-2">
            <AlertDialogCancel disabled={deleting}>取消</AlertDialogCancel>
            <AlertDialogAction
              disabled={deleting}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90 shadow-xs"
              onClick={(event) => {
                event.preventDefault()
                void handleDelete()
              }}
            >
              {deleting ? "删除中…" : "删除"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}