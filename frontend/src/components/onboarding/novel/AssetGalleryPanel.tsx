import * as React from "react"
import { Image as ImageIcon, Layers, MoreHorizontal, RefreshCw, Search, Sparkles, X } from "lucide-react"

import { api } from "@/api/actions"
import type { MediaRole } from "@/api/actions"
import type { H3SegmentPayload } from "@/api/streaming"
import { waitForJobsViaTaskBus } from "@/api/taskStreamBus"
import { Button } from "@/components/ui/button"
import { ProposalQueueView } from "@/components/assets/ProposalQueueView"
import { PaidBatchDialog, type PaidBatchCandidate } from "@/components/assets/PaidBatchDialog"
import { AssetShowcaseCard } from "@/components/onboarding/novel/AssetShowcaseCard"
import { ExternalResultDialog } from "@/components/onboarding/novel/ExternalResultDialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { Spinner } from "@/components/ui/spinner"
import {
  assetImageBatchPreviewBodyOf,
  assetImageGenerateBodyOf,
  heroRoleForKind,
  resolveAssetImageTarget,
  resolveRolePromptFromItem,
  ROLE_LABEL_MAP,
} from "@/lib/novelFlow"
import { useWorkspaceState } from "@/lib/workspaceSession"
import { absoluteTimeLabel, relativeTimeLabel } from "@/lib/relativeTime"
import { notify, useAssetMediaActions, type AssetMediaActions } from "@/components/onboarding/novel/useAssetMediaActions"
import type {
  AssetListItem,
  AssetMediaIndex,
  RegistryIdentity,
  RegistryLook,
  RegistryProposal,
} from "@/types"
import { cn } from "@/lib/utils"

/**
 * 资产库页面（LTX Studio 式沉浸画廊）
 *
 * 信息架构：
 *   52px 单行顶栏（章节下拉 / 阶段导航 / 画风 + 状态灯 + 唯一 CTA）
 *   → 44px 无框筛选条（全部·角色·场景·道具 + 极简搜索 + 仅看缺图）
 *   → 大画幅画廊（容器查询：≥1152px 中栏 5 列 / ≥768px 4 列 / ≥512px 3 列 / 更窄 2 列；右栏 ≥1536px 视口 640px）
 *   → 右侧详情抽屉（默认收起，点卡片滑出）
 *
 * 业务边界：过滤/搜索/锁状态都不改；出图、批量补图、上传、提示词保存全部沿用
 * 既有 `useAssetMediaActions`、`api.generateAssetImage`、`api.updateAssetPrompt`。
 */
export interface AssetGalleryPanelProps {
  project: string
  ep: number
  items: AssetListItem[]
  revision?: number
  identities?: RegistryIdentity[]
  looks?: RegistryLook[]
  mediaIndex?: AssetMediaIndex
  proposals?: RegistryProposal[]
  storyboardSegments?: H3SegmentPayload[]

  locked?: boolean
  loading?: boolean
  extracting?: boolean
  canRun?: boolean
  onExtract?: (force?: boolean) => void
  onRefresh?: () => void
  styleLabel?: string
  onOpenStylePicker?: () => void
  onStartStoryboard?: (ep: number) => void
  onOpenAssetManage?: () => void
  onViewInference?: () => void
  selectedCode?: string
  onSelectAsset?: (item: AssetListItem) => void
  /**
   * 外部共享的出图 / 上传动作（可选）：与父级其他区域共享同一个「生成中」状态。
   * 不传时面板内部自建一份。
   */
  mediaActions?: AssetMediaActions

  /** 外部模型往返落盘的章号；不传时用 ep */
  currentChapterNum?: number
}

type KindFilter = "all" | "character" | "scene" | "prop"

const KIND_TABS: Array<{ value: KindFilter; label: string }> = [
  { value: "all", label: "全部" },
  { value: "character", label: "角色" },
  { value: "scene", label: "场景" },
  { value: "prop", label: "道具" },
]

export function AssetGalleryPanel({
  project,
  ep,
  items = [],
  revision = 0,
  identities = [],
  looks = [],
  mediaIndex = {},
  proposals = [],
  storyboardSegments = [],

  locked = false,
  loading = false,
  extracting = false,
  canRun = true,
  onExtract,
  onRefresh,
  styleLabel = "选画风",
  onOpenStylePicker,
  onOpenAssetManage,
  onViewInference,
  selectedCode,
  onSelectAsset,
  mediaActions,

  currentChapterNum,
}: AssetGalleryPanelProps) {
  const assetScope = `${project || "global"}:ep${ep}`
  const [kindFilter, setKindFilter] = useWorkspaceState<KindFilter>(assetScope, "assetKindFilter", "all")
  const [search, setSearch] = useWorkspaceState(assetScope, "assetSearch", "")

  const internalMediaActions = useAssetMediaActions({ project, canRun, identities, looks, onRefresh })
  const media = mediaActions ?? internalMediaActions

  const [batchGenerating, setBatchGenerating] = React.useState(false)
  const [batchProgress, setBatchProgress] = React.useState({ current: 0, total: 0 })
  const [batchDialogOpen, setBatchDialogOpen] = React.useState(false)
  const [batchViewScope, setBatchViewScope] = React.useState<"master" | "full_body_proportion">("master")
  const [proposalsOpen, setProposalsOpen] = React.useState(false)
  const [externalOpen, setExternalOpen] = React.useState(false)
  const searchRef = React.useRef<HTMLInputElement>(null)
  /** 批量等待的取消柄：组件卸载即断开任务总线订阅（后台任务照跑，只是不再等待） */
  const batchAbortRef = React.useRef<AbortController | null>(null)
  React.useEffect(() => {
    return () => {
      batchAbortRef.current?.abort()
      batchAbortRef.current = null
    }
  }, [])
  /** 未受控场景（测试 / 独立使用）下的选中态；有 selectedCode 时始终以父层为准 */
  const [internalSelectedCode, setInternalSelectedCode] = React.useState<string | null>(null)

  const counts = React.useMemo(() => {
    let characters = 0
    let scenes = 0
    let props = 0
    let hasImages = 0
    let promptsReady = 0
    for (const item of items) {
      if (item.kind === "character" || item.kind === "group") characters++
      else if (item.kind === "scene") scenes++
      else if (item.kind === "prop") props++
      if (item.has_image || item.image_url) hasImages++
      if (item.has_prompt && !item.prompt_baseline) promptsReady++
    }
    return {
      total: items.length,
      characters,
      scenes,
      props,
      hasImages,
      promptsReady,
      promptsPending: items.length - promptsReady,
      missing: items.length - hasImages,
    }
  }, [items])

  const pendingProposalsCount = React.useMemo(
    () => proposals.filter((proposal) => proposal.status === "proposed").length,
    [proposals],
  )

  const referenceCounts = React.useMemo(() => {
    const counts: Record<string, number> = {}
    for (const segment of storyboardSegments) {
      for (const ref of segment.ref_images ?? []) counts[ref.code] = (counts[ref.code] ?? 0) + 1
    }
    return counts
  }, [storyboardSegments])

  const lookCounts = React.useMemo(() => {
    const counts: Record<string, number> = {}
    for (const look of looks) {
      const identity = identities.find((item) => item.entity_id === look.entity_id)
      if (identity) counts[identity.base_code] = (counts[identity.base_code] ?? 0) + 1
    }
    return counts
  }, [identities, looks])

  React.useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) return
      const target = event.target as HTMLElement | null
      if (target?.closest("input, textarea, [contenteditable='true']")) return
      event.preventDefault()
      searchRef.current?.focus()
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [])

  const batchCandidates = React.useMemo<PaidBatchCandidate[]>(
    () =>
      items
        .filter((item) => {
          if (batchViewScope === "master") return !(item.has_image || item.image_url)
          if (item.kind !== "character") return false
          const role: MediaRole = "full_body_proportion"
          const target = resolveAssetImageTarget(item, identities, looks, { role })
          const hasTargetImage = Boolean(
            target && (mediaIndex[target.lookUid]?.[role] ?? []).some(
              (entry) => entry.status === "approved" && entry.integrity === "ok",
            ),
          )
          return !hasTargetImage
        })
        .map((item) => {
          const role: MediaRole = batchViewScope === "master" ? heroRoleForKind(item.kind) : "full_body_proportion"
          const target = resolveAssetImageTarget(item, identities, looks, { role })
          const hasTargetImage = batchViewScope === "master"
            ? Boolean(item.has_image || item.image_url)
            : Boolean(
                target && (mediaIndex[target.lookUid]?.[role] ?? []).some(
                  (entry) => entry.status === "approved" && entry.integrity === "ok",
                ),
              )
          return {
            code: item.code,
            name: item.name,
            kind: item.kind,
            hasImage: hasTargetImage,
            promptReady: Boolean(!item.prompt_baseline && resolveRolePromptFromItem(item, role)),
            roleLabel: ROLE_LABEL_MAP[role],
          }
        }),
    [items, identities, looks, mediaIndex, batchViewScope],
  )

  const filteredItems = React.useMemo(() => {
    const list = items.filter((item) => {
      if (kindFilter === "character" && item.kind !== "character" && item.kind !== "group") return false
      if (kindFilter === "scene" && item.kind !== "scene") return false
      if (kindFilter === "prop" && item.kind !== "prop") return false

      if (search.trim()) {
        const q = search.trim().toLowerCase()
        const matchName = (item.name || "").toLowerCase().includes(q)
        const matchCode = (item.code || "").toLowerCase().includes(q)
        const matchDesc = (item.description || "").toLowerCase().includes(q)
        const matchPurpose = (item.purpose || "").toLowerCase().includes(q)
        const matchAliases = (item.aliases || []).some((alias) => alias.toLowerCase().includes(q))
        if (!matchName && !matchCode && !matchDesc && !matchPurpose && !matchAliases) return false
      }
      return true
    })
    // 待补图排在最前：首屏先放可执行项，不让已就绪卡片把缺口挤出视线。
    return [...list].sort((a, b) => {
      const aReady = a.has_image || a.image_url ? 1 : 0
      const bReady = b.has_image || b.image_url ? 1 : 0
      return aReady - bReady
    })
  }, [items, kindFilter, search])

  const latestUpdatedAt = React.useMemo(() => {
    let latest = ""
    let latestTime = Number.NEGATIVE_INFINITY
    for (const item of items) {
      for (const value of [item.updated_at, item.prompt_updated_at, item.media_updated_at]) {
        if (!value) continue
        const parsed = Date.parse(value)
        if (Number.isFinite(parsed) && parsed > latestTime) {
          latest = value
          latestTime = parsed
        }
      }
    }
    return latest
  }, [items])
  const latestUpdatedLabel = relativeTimeLabel(latestUpdatedAt)

  const activeCode = selectedCode ?? internalSelectedCode
  const selectItem = React.useCallback(
    (item: AssetListItem) => {
      setInternalSelectedCode(item.code)
      onSelectAsset?.(item)
    },
    [onSelectAsset],
  )

  const handleGenerateBatch = React.useCallback(
    async (codes: string[]) => {
      if (!project) return
      if (!canRun) {
        notify({ type: "error", msg: "当前有任务正在运行，请等待完成后再批量出图" })
        return
      }
      const batchRoleFor = (item: AssetListItem): MediaRole =>
        batchViewScope === "master" ? heroRoleForKind(item.kind) : "full_body_proportion"
      const pending = items.filter((item) => {
        if (!codes.includes(item.code) || item.prompt_baseline) return false
        const role = batchRoleFor(item)
        if (!resolveRolePromptFromItem(item, role)) return false
        if (batchViewScope === "master") return !item.has_image && !item.image_url
        if (item.kind !== "character") return false
        const target = resolveAssetImageTarget(item, identities, looks, { role })
        return !(target && (mediaIndex[target.lookUid]?.[role] ?? []).some(
          (entry) => entry.status === "approved" && entry.integrity === "ok",
        ))
      })
      if (pending.length === 0) {
        notify({ type: "info", msg: "清单里没有可执行的资产：请勾选提示词就绪的项" })
        return
      }
      // Fail-Before-Spend：没有造型记录的条目先剔除并明确告知，绝不为其调报价接口
      //（后端对缺 look_uid/role 的生图 422，先报价只会白耗确认令牌）。
      const resolvable: Array<{
        item: (typeof pending)[number]
        lookUid: string
        role: MediaRole
        prompt: string
        view: string
      }> = []
      const unresolvableNames: string[] = []
      for (const it of pending) {
        const role = batchRoleFor(it)
        const prompt = resolveRolePromptFromItem(it, role)
        const target = resolveAssetImageTarget(it, identities, looks, { role, prompt })
        if (target && prompt) {
          resolvable.push({
            item: it,
            lookUid: target.lookUid,
            role,
            prompt,
            view: batchViewScope === "master" ? "master" : "full_body_proportion",
          })
        } else unresolvableNames.push(it.name)
      }
      if (unresolvableNames.length > 0) {
        notify({
          type: "info",
          msg: `「${unresolvableNames.join("、")}」还没有 v2 造型记录，已跳过（不耗费令牌）`,
        })
      }
      if (resolvable.length === 0) {
        notify({
          type: "error",
          msg: "勾选的资产都没有 v2 造型记录（look_uid），无法生图；请先重新提取资产",
        })
        return
      }
      setBatchDialogOpen(false)
      setBatchGenerating(true)
      setBatchProgress({ current: 0, total: resolvable.length })
      notify({ type: "info", msg: `准备为 ${resolvable.length} 项资产批量获取生图授权...` })

      try {
        const previewBody = assetImageBatchPreviewBodyOf(
          project,
          resolvable.map((entry) => entry.item.code),
          batchViewScope === "master" ? "master" : "full_body_proportion",
        )
        if (!previewBody) throw new Error("无法组装批量预览请求")

        const preview = await api.previewPaid(previewBody)
        const tokenByCode = new Map<string, string>()
        for (const item of preview?.previews ?? []) {
          const code = String((item.params as Record<string, unknown> | undefined)?.code ?? "").trim()
          const token = typeof item.confirm_token === "string" ? item.confirm_token.trim() : ""
          if (code !== "" && token !== "") tokenByCode.set(code, token)
        }

        // 只收集成功入队的 jobId：整批经全局任务总线共享同一条观察 SSE 等终态。
        // 绝不为每张图单开一条 per-job SSE——HTTP/1.1 同源 6 连接上限会被 N 张
        // 图直接撞穿，引发连接饥饿、排队看门狗误报和取消接口阻塞。
        const jobIds: string[] = []
        for (let i = 0; i < resolvable.length; i++) {
          const entry = resolvable[i]
          setBatchProgress({ current: i + 1, total: resolvable.length })
          const token = tokenByCode.get(entry.item.code)
          if (!token) continue

          const clientRequestId =
            typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
              ? `asset-img-${crypto.randomUUID()}`
              : `asset-img-${Date.now()}-${Math.random().toString(16).slice(2)}-${entry.item.code}`
          const body = assetImageGenerateBodyOf(project, entry.item.code, token, {
            lookUid: entry.lookUid,
            role: entry.role,
            prompt: entry.prompt,
            view: entry.view,
            clientRequestId,
          })
          if (!body) continue

          try {
            const res = await api.generateAssetImage(body)
            const envelope = res as { job_id?: string; job?: { id?: string } }
            const jobId = envelope?.job_id || envelope?.job?.id || ""
            if (!jobId) throw new Error("生图任务缺少事件流地址")
            jobIds.push(jobId)
          } catch {
            // 入队失败：单张不阻塞整批（终态统计时按未成功计）
          }
        }
        const controller = new AbortController()
        batchAbortRef.current = controller
        const outcomes = jobIds.length > 0
          ? await waitForJobsViaTaskBus(jobIds, {
              project,
              signal: controller.signal,
              timeoutMs: 5 * 60 * 1000,
            })
          : {}
        batchAbortRef.current = null
        const successCount = jobIds.filter((id) => outcomes[id] === "done").length

        notify({
          type: "success",
          msg: `批量出图完成：成功 ${successCount} / ${resolvable.length} 张视觉图`,
        })
        onRefresh?.()
      } catch (err) {
        notify({
          type: "error",
          msg: err instanceof Error ? err.message : "批量生图异常中断",
        })
      } finally {
        setBatchGenerating(false)
        setBatchProgress({ current: 0, total: 0 })
      }
    },
    [project, canRun, items, identities, looks, mediaIndex, batchViewScope, onRefresh],
  )

  const primary = batchGenerating
    ? {
        label: "一键补图",
        busy: true,
        disabled: true,
        busyLabel: `补图中 ${batchProgress.current}/${batchProgress.total}`,
        onClick: () => undefined,
      }
    : (batchViewScope === "master" ? counts.missing : batchCandidates.length) > 0
      ? {
          label: `批量生图 (${batchViewScope === "master" ? counts.missing : batchCandidates.length})`,
          disabled: !canRun,
          onClick: () => setBatchDialogOpen(true),
        }
      : {
          label: "批量生图 (0)",
          disabled: true,
          onClick: () => undefined,
        }

  return (
    <div
      className="flex h-full min-h-0 flex-1 flex-col overflow-hidden rounded-2xl bg-background surface-island"
      data-locked={locked || undefined}
    >
      <div className="flex h-13 shrink-0 items-center justify-between gap-3 border-b border-border bg-background px-5">
        <div className="flex min-w-0 items-center gap-2">
          <h2 className="text-ui-heading shrink-0 font-semibold tracking-tight text-foreground">章内资产</h2>
          <div className="h-4 w-px bg-border-strong" />
          <div role="group" aria-label="资产类型筛选" className="flex min-w-0 items-center gap-1 rounded-xl border border-border-strong bg-stage-muted p-1">
            {KIND_TABS.map((tab) => {
              const count =
                tab.value === "all" ? counts.total : tab.value === "character" ? counts.characters : tab.value === "scene" ? counts.scenes : counts.props
              const active = kindFilter === tab.value
              return (
                <button
                  key={tab.value}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setKindFilter(tab.value)}
                  className={cn(
                    "text-ui-body flex h-9 shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-lg px-3.5 font-medium transition-colors",
                    active ? "bg-primary text-primary-foreground font-semibold" : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  <span>{tab.label}</span>
                  <span className="text-ui-micro font-mono tabular-nums">{count}</span>
                </button>
              )
            })}
          </div>
          <div className="relative w-[220px]">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <input
              ref={searchRef}
              aria-label="搜索资产设定"
              placeholder="搜索资产名称 / ID..."
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              className="text-ui-label h-9 w-full rounded-lg border border-border-strong bg-secondary pr-7 pl-8 text-foreground outline-none placeholder:text-subtle-foreground focus:border-ring"
            />
            {search ? (
              <button type="button" aria-label="清空搜索" onClick={() => setSearch("")} className="absolute top-1/2 right-2 flex size-4 -translate-y-1/2 cursor-pointer items-center justify-center text-muted-foreground hover:text-foreground">
                <X className="size-3" />
              </button>
            ) : null}
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {latestUpdatedAt && latestUpdatedLabel ? (
            <span
              title={absoluteTimeLabel(latestUpdatedAt)}
              className="whitespace-nowrap text-ui-micro text-muted-foreground"
            >
              {`上次更新：${latestUpdatedLabel}`}
            </span>
          ) : null}
          <button
            type="button"
            onClick={() => setProposalsOpen(true)}
            aria-label="去重检查"
            title="去重检查"
            className="relative flex size-9 cursor-pointer items-center justify-center rounded-md border border-border bg-secondary text-muted-foreground transition-colors hover:border-input hover:text-foreground"
          >
            <Layers className="size-4" />
            {pendingProposalsCount > 0 ? (
              <span className="absolute -top-0.5 -right-0.5 size-1.5 rounded-full bg-warning" />
            ) : null}
          </button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button size="icon-xs" variant="ghost" aria-label="更多资产操作" className="size-9"><MoreHorizontal className="size-4" /></Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-56">
              {onOpenStylePicker ? <DropdownMenuItem onSelect={onOpenStylePicker}><Sparkles />{`画风 · ${styleLabel}`}</DropdownMenuItem> : null}
              {onExtract ? <DropdownMenuItem onSelect={() => onExtract(true)} disabled={!canRun || extracting}><RefreshCw />{extracting ? "正在提取资产…" : "重新提取资产"}</DropdownMenuItem> : null}
              {onViewInference ? <DropdownMenuItem onSelect={onViewInference}>查看提取推演</DropdownMenuItem> : null}
              {project ? <DropdownMenuItem onSelect={() => setExternalOpen(true)}>外部模型往返</DropdownMenuItem> : null}
              {onOpenAssetManage ? <DropdownMenuItem onSelect={onOpenAssetManage}>管理身份名册</DropdownMenuItem> : null}
            </DropdownMenuContent>
          </DropdownMenu>
          <div role="group" aria-label="批量生图目标视角" className="flex h-9 shrink-0 items-center rounded-lg border border-border-strong bg-secondary p-0.5">
            <button
              type="button"
              aria-pressed={batchViewScope === "master"}
              onClick={() => setBatchViewScope("master")}
              disabled={batchGenerating}
              className={cn(
                "h-8 cursor-pointer rounded-md px-2.5 text-ui-micro font-medium transition-colors",
                batchViewScope === "master" ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:text-foreground",
              )}
            >
              主母图
            </button>
            <button
              type="button"
              aria-pressed={batchViewScope === "full_body_proportion"}
              onClick={() => setBatchViewScope("full_body_proportion")}
              disabled={batchGenerating}
              className={cn(
                "h-8 cursor-pointer rounded-md px-2.5 text-ui-micro font-medium transition-colors",
                batchViewScope === "full_body_proportion" ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:text-foreground",
              )}
            >
              R2 全身
            </button>
          </div>
          <Button size="xs" variant="outline" onClick={primary.onClick} disabled={primary.disabled} className="h-9 shrink-0 gap-1.5 rounded-lg border-0 bg-cta px-3.5 text-ui-label text-cta-foreground hover:bg-cta-hover hover:text-cta-foreground font-semibold">
            {batchGenerating ? <Spinner className="size-3.5" /> : <Sparkles className="size-3.5" />}
            {batchGenerating ? primary.busyLabel : primary.label}
          </Button>
        </div>
      </div>

      <ScrollArea className="@container min-h-0 w-full flex-1">
        <div className="grid w-full grid-cols-2 @lg:grid-cols-3 @3xl:grid-cols-4 @6xl:grid-cols-5 content-start gap-3 p-4">
          {loading ? (
            <div className="col-span-full flex h-64 flex-col items-center justify-center gap-3">
              <Spinner className="size-6 text-muted-foreground" />
              <p className="text-ui-label text-muted-foreground">正在载入本章资产图库...</p>
            </div>
          ) : filteredItems.length === 0 ? (
            <div className="col-span-full flex h-72 flex-col items-center justify-center gap-3 text-center">
              <div className="flex size-14 items-center justify-center rounded-2xl bg-card border border-border-strong text-muted-foreground">
                <ImageIcon className="size-6" strokeWidth={1.5} />
              </div>
              <div className="max-w-sm space-y-1">
                <h3 className="text-ui-heading font-semibold text-foreground">
                  {items.length === 0 ? "本章暂无资产数据" : "未找到匹配的资产"}
                </h3>
                <p className="text-ui-label leading-5 text-muted-foreground">
                  {items.length === 0 ? "提取人物、场景与道具，或从右侧检查器手动新增身份。" : "调整类型或搜索关键词再试。"}
                </p>
              </div>
              {items.length === 0 && onExtract ? (
                <Button variant="outline" size="sm" disabled={!canRun || extracting} onClick={() => onExtract(false)} className="h-9 border-0 bg-cta text-cta-foreground hover:bg-cta-hover hover:text-cta-foreground font-semibold">
                  {extracting ? <Spinner className="size-3" /> : <Sparkles className="size-3" />}
                  {extracting ? "正在提取资产…" : "提取资产（含提示词）"}
                </Button>
              ) : (
                <Button variant="ghost" size="sm" onClick={() => { setKindFilter("all"); setSearch("") }}>
                  重置筛选条件
                </Button>
              )}
            </div>
          ) : (
            filteredItems.map((item) => (
              <AssetShowcaseCard
                key={item.code || item.name}
                item={item}
                identity={identities.find((identity) => identity.base_code === item.code || identity.canonical_name === item.name)}
                selected={Boolean(activeCode && activeCode === item.code)}
                isGenerating={media.generatingCode === item.code}
                lookCount={lookCounts[item.code] ?? 0}
                referenceCount={referenceCounts[item.code] ?? 0}
                onSelect={selectItem}
              />
            ))
          )}
        </div>
      </ScrollArea>

      <Sheet open={proposalsOpen} onOpenChange={setProposalsOpen}>
        <SheetContent side="right" className="w-full overflow-y-auto sm:max-w-xl">
          <SheetHeader>
            <SheetTitle>待审提案</SheetTitle>
            <SheetDescription>审阅 AI 增量提取结果；类别变更保留人工处理。</SheetDescription>
          </SheetHeader>
          <ProposalQueueView
            project={project}
            revision={revision}
            proposals={proposals.filter((proposal) => proposal.status === "proposed")}
            onResolved={() => onRefresh?.()}
          />
        </SheetContent>
      </Sheet>

      <PaidBatchDialog
        open={batchDialogOpen}
        onOpenChange={setBatchDialogOpen}
        candidates={batchCandidates}
        busy={batchGenerating}
        onConfirm={handleGenerateBatch}
      />

      {project ? (
        <ExternalResultDialog
          kind="asset"
          open={externalOpen}
          initialMode="export"
          onOpenChange={setExternalOpen}
          dramaPath={project}
          ep={currentChapterNum ?? ep}
            onImported={() => onRefresh?.()}
        />
      ) : null}
    </div>
  )
}
