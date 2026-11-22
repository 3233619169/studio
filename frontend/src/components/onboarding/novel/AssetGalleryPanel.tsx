import * as React from "react"
import {
  ArrowRight,
  Check,
  Clapperboard,
  Copy,
  Download,
  Edit3,
  Eye,
  FileText,
  Image as ImageIcon,
  Layers,
  Lock,
  MapPin,
  Maximize2,
  MoreHorizontal,
  Package,
  Palette,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Sparkles,
  Trash2,
  Unlock,
  Upload,
  User,
  X,
} from "lucide-react"
import { toast } from "sonner"

import { api } from "@/api/client"
import { AssetDetailDialog } from "@/components/onboarding/novel/AssetDetailDialog"
import { TooltipHint } from "@/components/common/TooltipHint"
import { AspectRatio } from "@/components/ui/aspect-ratio"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Field, FieldError } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Kbd } from "@/components/ui/kbd"
import { Label } from "@/components/ui/label"
import { ScrollArea } from "@/components/ui/scroll-area"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Separator } from "@/components/ui/separator"
import { Spinner } from "@/components/ui/spinner"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Textarea } from "@/components/ui/textarea"
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip"
import {
  assetImageBatchPreviewBodyOf,
  assetImageGenerateBodyOf,
  assetImagePreviewBodyOf,
  assetKindLabel,
} from "@/lib/novelFlow"
import type { AssetListItem, AssetUpdateItem } from "@/types"
import { cn } from "@/lib/utils"

type StatusNotice = { type: "success" | "error" | "info"; msg: string }

/**
 * 统一通知出口：交给 App 已挂载的 sonner Toaster。
 * 取代原先手写的 statusNotice 状态 + 4s 定时器 + 自绘 banner。
 */
function notify(notice: StatusNotice) {
  if (notice.type === "success") toast.success(notice.msg)
  else if (notice.type === "error") toast.error(notice.msg)
  else toast.info(notice.msg)
}

export interface AssetGalleryPanelProps {
  project: string
  ep: number
  dramaName?: string
  items: AssetListItem[]
  locked?: boolean
  loading?: boolean
  extracting?: boolean
  canRun?: boolean
  onExtract?: (force?: boolean) => void
  onUpdate?: (items: AssetUpdateItem[]) => Promise<void> | void
  onToggleLock?: (locked: boolean) => Promise<void> | void
  onRefresh?: () => void
  styleLabel?: string
  onOpenStylePicker?: () => void
  styleReady?: boolean
  onStartStoryboard?: (ep: number) => void
  onOpenAssetManage?: () => void
  onViewInference?: () => void
}

type KindFilter = "all" | "character" | "scene" | "prop"
type StateFilter = "all" | "ready" | "pending" | "locked"

export function AssetGalleryPanel({
  project,
  ep,
  dramaName: _dramaName = "",
  items = [],
  locked = false,
  loading = false,
  extracting = false,
  canRun = true,
  onExtract,
  onUpdate,
  onToggleLock,
  onRefresh,
  styleLabel = "选画风",
  onOpenStylePicker,
  styleReady = true,
  onStartStoryboard,
  onOpenAssetManage,
  onViewInference,
}: AssetGalleryPanelProps) {
  const [kindFilter, setKindFilter] = React.useState<KindFilter>("all")
  const [stateFilter, setStateFilter] = React.useState<StateFilter>("all")
  const [search, setSearch] = React.useState("")

  // 正在单张出图的资产 code
  const [generatingCode, setGeneratingCode] = React.useState<string | null>(null)
  // 批量生图中
  const [batchGenerating, setBatchGenerating] = React.useState(false)
  const [batchProgress, setBatchProgress] = React.useState({ current: 0, total: 0 })

  // 大图预览 Lightbox 资产条目
  const [lightboxItem, setLightboxItem] = React.useState<AssetListItem | null>(null)

  // 资产完整详情弹窗
  const [detailItem, setDetailItem] = React.useState<AssetListItem | null>(null)

  // 编辑资产弹窗/抽屉
  const [editingItem, setEditingItem] = React.useState<AssetListItem | null>(null)
  const [editForm, setEditForm] = React.useState({
    name: "",
    purpose: "",
    description: "",
    aliases: "",
    master_prompt: "",
    four_panel_prompt: "",
  })
  const [isSavingEdit, setIsSavingEdit] = React.useState(false)
  const [isGeneratingPromptInEdit, setIsGeneratingPromptInEdit] = React.useState(false)

  // 新增资产弹窗
  const [isAdding, setIsAdding] = React.useState(false)
  const [newAsset, setNewAsset] = React.useState({
    name: "",
    kind: "character" as "character" | "scene" | "prop",
    purpose: "",
    description: "",
    aliases: "",
  })
  /** 资产名称必填：点保存时再报错，而不是把按钮一直禁用（否则用户不知道缺什么） */
  const [newAssetNameError, setNewAssetNameError] = React.useState("")
  const newAssetNameRef = React.useRef<HTMLInputElement>(null)

  // 复制提示词状态 feedback
  const [copiedCode, setCopiedCode] = React.useState<string | null>(null)

  // 隐藏的本地文件直传 input 引用表
  const fileInputRefs = React.useRef<Record<string, HTMLInputElement | null>>({})

  // 分类统计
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
    }
  }, [items])
  const promptsReady = counts.total > 0 && counts.promptsPending === 0

  // 过滤后的资产列表
  const filteredItems = React.useMemo(() => {
    return items.filter((item) => {
      // 类别筛选
      if (kindFilter === "character" && item.kind !== "character" && item.kind !== "group")
        return false
      if (kindFilter === "scene" && item.kind !== "scene") return false
      if (kindFilter === "prop" && item.kind !== "prop") return false

      // 状态筛选
      const hasImg = Boolean(item.has_image || item.image_url)
      if (stateFilter === "ready" && !hasImg) return false
      if (stateFilter === "pending" && hasImg) return false
      if (stateFilter === "locked" && item.state !== "inherited" && !locked) return false

      // 搜索筛选
      if (search.trim()) {
        const q = search.trim().toLowerCase()
        const matchName = (item.name || "").toLowerCase().includes(q)
        const matchCode = (item.code || "").toLowerCase().includes(q)
        const matchDesc = (item.description || "").toLowerCase().includes(q)
        const matchPurpose = (item.purpose || "").toLowerCase().includes(q)
        const matchAliases = (item.aliases || []).some((a) => a.toLowerCase().includes(q))
        if (!matchName && !matchCode && !matchDesc && !matchPurpose && !matchAliases) return false
      }
      return true
    })
  }, [items, kindFilter, stateFilter, search, locked])

  // 单独生成指定资产图
  const handleGenerateSingle = React.useCallback(
    async (item: AssetListItem) => {
      if (!project) return
      if (!canRun) {
        notify({ type: "error", msg: "当前有任务正在运行中，请等待完成后再出图" })
        return
      }
      if (!item.has_prompt || item.prompt_baseline) {
        notify({
          type: "error",
          msg: item.prompt_baseline
            ? "「" + item.name + "」还是基线占位，先重新提取或手工补全提示词"
            : "「" + item.name + "」还没有资产提示词，请先生成提示词",
        })
        return
      }
      setGeneratingCode(item.code)
      notify({ type: "info", msg: `正在为「${item.name}」调起 AI 生图...` })
      try {
        const preview = await api.previewPaid(assetImagePreviewBodyOf(project, item.code))
        if (!preview || !preview.confirm_token) {
          throw new Error(preview?.error || "未获取到生图确认令牌，请检查配置或额度")
        }
        const body = assetImageGenerateBodyOf(project, item.code, preview.confirm_token)
        if (!body) {
          throw new Error("生图令牌生成异常")
        }
        const res = await api.generateAssetImage(body)
        if (res && res.ok === false) {
          throw new Error(typeof res.error === "string" ? res.error : "生图失败，请稍后重试")
        }
        notify({ type: "success", msg: `「${item.name}」视觉图已成功生成！` })
        onRefresh?.()
      } catch (err) {
        notify({ type: "error", msg: err instanceof Error ? err.message : "生成失败" })
      } finally {
        setGeneratingCode(null)
      }
    },
    [project, canRun, onRefresh],
  )

  // 一键批量生成未出图资产
  const handleGenerateBatch = React.useCallback(async () => {
    if (!project) return
    if (!canRun) {
      notify({ type: "error", msg: "当前有任务正在运行，请等待完成后再批量出图" })
      return
    }
    if (!promptsReady) {
      notify({ type: "error", msg: "还有资产提示词未就绪（基线占位/待生成），先补全再批量出图" })
      return
    }
    const pending = items.filter((it) => !it.has_image && !it.image_url
      && it.has_prompt && !it.prompt_baseline)
    if (pending.length === 0) {
      notify({ type: "info", msg: "本集所有资产已有视觉图，无需重复生成" })
      return
    }

    setBatchGenerating(true)
    setBatchProgress({ current: 0, total: pending.length })
    notify({ type: "info", msg: `准备为 ${pending.length} 项资产批量获取生图授权...` })

    try {
      const previewBody = assetImageBatchPreviewBodyOf(
        project,
        pending.map((it) => it.code),
      )
      if (!previewBody) throw new Error("无法组装批量预览请求")

      const preview = await api.previewPaid(previewBody)
      const tokenByCode = new Map<string, string>()
      for (const item of preview?.previews ?? []) {
        const code = String((item.params as Record<string, unknown> | undefined)?.code ?? "").trim()
        const token = typeof item.confirm_token === "string" ? item.confirm_token.trim() : ""
        if (code !== "" && token !== "") {
          tokenByCode.set(code, token)
        }
      }

      let successCount = 0
      for (let i = 0; i < pending.length; i++) {
        const item = pending[i]
        setBatchProgress({ current: i + 1, total: pending.length })
        const token = tokenByCode.get(item.code)
        if (!token) continue

        const body = assetImageGenerateBodyOf(project, item.code, token)
        if (!body) continue

        try {
          await api.generateAssetImage(body)
          successCount++
        } catch {
          // 单张失败不阻塞整批
        }
      }

      notify({
        type: "success",
        msg: `批量生成完成：成功生成 ${successCount} / ${pending.length} 张视觉图`,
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
  }, [project, canRun, items, promptsReady, onRefresh])

  // 本地图片直传替换
  const handleUploadImage = React.useCallback(
    async (item: AssetListItem, file: File) => {
      if (!file) return
      const reader = new FileReader()
      reader.onload = async (e) => {
        const dataUrl = e.target?.result as string
        if (!dataUrl) return
        notify({ type: "info", msg: `正在上传替换「${item.name}」的视觉参考图...` })
        try {
          const res = await api.uploadAssetImage(project, item.code, dataUrl)
          if (res && res.ok === false) {
            throw new Error(res.error || "图片上传保存失败")
          }
          notify({ type: "success", msg: `「${item.name}」的参考图已成功更新！` })
          onRefresh?.()
        } catch (err) {
          notify({ type: "error", msg: err instanceof Error ? err.message : "上传失败" })
        }
      }
      reader.readAsDataURL(file)
    },
    [project, onRefresh],
  )

  // 复制资产描述/提示词
  const handleCopyPrompt = React.useCallback((item: AssetListItem) => {
    const text = item.master_prompt || item.description || item.purpose || item.name
    navigator.clipboard.writeText(text).then(() => {
      setCopiedCode(item.code)
      notify({ type: "success", msg: `已复制「${item.name}」的生图提示词` })
      setTimeout(() => setCopiedCode(null), 1500)
    })
  }, [])

  // 在编辑弹窗中直接调用 AI 补齐三位一体提示词
  const handleAIGeneratePromptInEdit = React.useCallback(async () => {
    if (!editingItem || !project) return
    setIsGeneratingPromptInEdit(true)
    notify({ type: "info", msg: `正在为「${editingItem.name}」调用大模型补齐提示词...` })
    try {
      const res = await api.generateAssetPrompt({
        project,
        code: editingItem.code,
        name: editForm.name.trim() || editingItem.name,
        kind: editingItem.kind,
      })
      if (res && res.ok !== false) {
        const master = res.master_prompt || res.prompt_master || ""
        const fourPanel = res.four_panel_prompt || res.prompt_4panel || ""
        setEditForm((prev) => ({
          ...prev,
          master_prompt: master || prev.master_prompt,
          four_panel_prompt: fourPanel || prev.four_panel_prompt,
        }))
        setEditingItem((prev) =>
          prev
            ? {
                ...prev,
                master_prompt: master || prev.master_prompt,
                four_panel_prompt: fourPanel || prev.four_panel_prompt,
                has_prompt: true,
              }
            : null,
        )
        notify({ type: "success", msg: `「${editingItem.name}」提示词已由 AI 成功补齐！` })
        onRefresh?.()
      } else {
        throw new Error(res?.error || "AI 生成提示词失败")
      }
    } catch (err) {
      notify({
        type: "error",
        msg: err instanceof Error ? err.message : "AI 生成提示词失败",
      })
    } finally {
      setIsGeneratingPromptInEdit(false)
    }
  }, [editingItem, editForm.name, project, onRefresh])

  // 保存资产编辑
  const handleSaveEdit = React.useCallback(async () => {
    if (!editingItem) return
    setIsSavingEdit(true)
    try {
      // 1. 先写回真源 assets/*.md（母图生图词与四格板多视角词）
      // 必须先写回真源文件，后置的清单与台账读取才能直接包含最新提示词
      try {
        await api.updateAssetPrompt({
          project,
          code: editingItem.code,
          name: editForm.name.trim() || editingItem.name,
          master_prompt: editForm.master_prompt || "",
          four_panel_prompt: editForm.four_panel_prompt || "",
        })
      } catch (pErr) {
        console.warn("更新资产提示词真源失败:", pErr)
      }

      const updatedAliases = editForm.aliases
        .split(/[,，、/]/)
        .map((s) => s.trim())
        .filter(Boolean)

      const updatedList: AssetUpdateItem[] = items.map((it) => {
        if (it.code === editingItem.code) {
          return {
            code: it.code,
            kind: it.kind,
            name: editForm.name.trim() || it.name,
            purpose: editForm.purpose.trim(),
            description: editForm.description.trim(),
            aliases: updatedAliases,
            first_ep: it.first_ep,
            episodes: it.episodes,
            source: it.source,
          }
        }
        return {
          code: it.code,
          kind: it.kind,
          name: it.name,
          purpose: it.purpose,
          description: it.description,
          aliases: it.aliases,
          first_ep: it.first_ep,
          episodes: it.episodes,
          source: it.source,
        }
      })

      if (onUpdate) {
        await onUpdate(updatedList)
      } else {
        await api.updateAssetList(project, ep, updatedList)
      }

      notify({
        type: "success",
        msg: `资产「${editForm.name || editingItem.name}」设定已保存`,
      })
      setEditingItem(null)
      onRefresh?.()
    } catch (err) {
      notify({ type: "error", msg: err instanceof Error ? err.message : "保存资产失败" })
    } finally {
      setIsSavingEdit(false)
    }
  }, [editingItem, editForm, items, onUpdate, project, ep, onRefresh])

  // 新增资产
  const handleSaveNewAsset = React.useCallback(async () => {
    if (!newAsset.name.trim()) {
      setNewAssetNameError("请先填写资产名称")
      newAssetNameRef.current?.focus()
      return
    }
    setNewAssetNameError("")
    setIsSavingEdit(true)
    try {
      const aliases = newAsset.aliases
        .split(/[,，、/]/)
        .map((s) => s.trim())
        .filter(Boolean)

      const currentPayload: AssetUpdateItem[] = items.map((it) => ({
        code: it.code,
        kind: it.kind,
        name: it.name,
        purpose: it.purpose,
        description: it.description,
        aliases: it.aliases,
        first_ep: it.first_ep,
        episodes: it.episodes,
        source: it.source,
      }))

      currentPayload.push({
        code: "", // 后端自动分配 CHR/SCN/PROP 编码
        kind: newAsset.kind,
        name: newAsset.name.trim(),
        purpose: newAsset.purpose.trim() || "自定义新增",
        description: newAsset.description.trim(),
        aliases,
        first_ep: ep,
        episodes: [ep],
        source: "manual",
      })

      if (onUpdate) {
        await onUpdate(currentPayload)
      } else {
        await api.updateAssetList(project, ep, currentPayload)
      }
      notify({ type: "success", msg: `已添加新资产「${newAsset.name}」` })
      setIsAdding(false)
      setNewAssetNameError("")
      setNewAsset({ name: "", kind: "character", purpose: "", description: "", aliases: "" })
      onRefresh?.()
    } catch (err) {
      notify({ type: "error", msg: err instanceof Error ? err.message : "添加新资产失败" })
    } finally {
      setIsSavingEdit(false)
    }
  }, [newAsset, items, onUpdate, project, ep, onRefresh])

  // 删除单项资产
  const handleDeleteAsset = React.useCallback(
    async (item: AssetListItem) => {
      if (locked) {
        notify({ type: "error", msg: "当前集资产清单已锁定，请先解锁后再删除" })
        return
      }
      if (!confirm(`确定要删除资产「${item.name} (${item.code})」吗？`)) return

      const updatedPayload: AssetUpdateItem[] = items
        .filter((it) => it.code !== item.code)
        .map((it) => ({
          code: it.code,
          kind: it.kind,
          name: it.name,
          purpose: it.purpose,
          description: it.description,
          aliases: it.aliases,
          first_ep: it.first_ep,
          episodes: it.episodes,
          source: it.source,
        }))

      try {
        if (onUpdate) {
          await onUpdate(updatedPayload)
        } else {
          await api.updateAssetList(project, ep, updatedPayload)
        }
        notify({ type: "info", msg: `已移除资产「${item.name}」` })
        onRefresh?.()
      } catch (err) {
        notify({ type: "error", msg: err instanceof Error ? err.message : "删除失败" })
      }
    },
    [locked, items, onUpdate, project, ep, onRefresh],
  )

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col overflow-hidden bg-card">
      {/* 顶部统一控制栏：Shadcn Studio 多维筛选控制台风格 */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border bg-card px-4 py-2 shrink-0">
        {/* 左侧：集数与清单统计、分类过滤 Tabs、状态过滤 Tabs、实时搜索 */}
        <div className="flex flex-wrap items-center gap-2.5">
          {/* 集数与总项数 */}
          <div className="flex items-center gap-1.5 shrink-0">
            <span className="text-ui-label font-semibold text-foreground tracking-tight">
              {`第 ${ep} 集 · 资产清单`}
            </span>
            <Badge
              variant="secondary"
              size="sm"
              className="font-mono tabular-nums text-ui-micro bg-secondary/80 text-foreground border border-border/50"
            >
              {`共 ${counts.total} 项`}
            </Badge>
          </div>

          <Separator orientation="vertical" className="h-4 hidden md:block" />

          {/* 分类切换 Tabs：Shadcn Studio 计数药丸标签风格 */}
          <Tabs
            value={kindFilter}
            onValueChange={(val: any) => setKindFilter(val)}
            className="shrink-0"
          >
            <TabsList className="h-8 p-1 bg-muted/60 border border-border/40">
              <TabsTrigger
                value="all"
                className="px-2.5 text-ui-micro h-6 font-medium gap-1.5 data-[state=active]:bg-background data-[state=active]:text-foreground data-[state=active]:shadow-2xs"
              >
                <span>全部</span>
                <span className="rounded-full px-1.5 py-0.2 text-ui-micro font-mono bg-muted text-muted-foreground leading-none">
                  {counts.total}
                </span>
              </TabsTrigger>
              <TabsTrigger
                value="character"
                className="px-2 text-ui-micro h-6 font-medium gap-1.5 data-[state=active]:bg-background data-[state=active]:text-foreground data-[state=active]:shadow-2xs"
              >
                <User className="size-3 text-muted-foreground" />
                <span>角色</span>
                <span className="rounded-full px-1.5 py-0.2 text-ui-micro font-mono bg-muted text-muted-foreground leading-none">
                  {counts.characters}
                </span>
              </TabsTrigger>
              <TabsTrigger
                value="scene"
                className="px-2 text-ui-micro h-6 font-medium gap-1.5 data-[state=active]:bg-background data-[state=active]:text-foreground data-[state=active]:shadow-2xs"
              >
                <MapPin className="size-3 text-muted-foreground" />
                <span>场景</span>
                <span className="rounded-full px-1.5 py-0.2 text-ui-micro font-mono bg-muted text-muted-foreground leading-none">
                  {counts.scenes}
                </span>
              </TabsTrigger>
              <TabsTrigger
                value="prop"
                className="px-2 text-ui-micro h-6 font-medium gap-1.5 data-[state=active]:bg-background data-[state=active]:text-foreground data-[state=active]:shadow-2xs"
              >
                <Package className="size-3 text-muted-foreground" />
                <span>道具</span>
                <span className="rounded-full px-1.5 py-0.2 text-ui-micro font-mono bg-muted text-muted-foreground leading-none">
                  {counts.props}
                </span>
              </TabsTrigger>
            </TabsList>
          </Tabs>

          {/* 状态过滤 Tabs */}
          <Tabs
            value={stateFilter}
            onValueChange={(val: any) => setStateFilter(val)}
            className="shrink-0"
          >
            <TabsList className="h-8 p-1 bg-muted/60 border border-border/40">
              <TabsTrigger
                value="all"
                className="px-2.5 text-ui-micro h-6 font-medium data-[state=active]:bg-background data-[state=active]:text-foreground data-[state=active]:shadow-2xs"
              >
                全部
              </TabsTrigger>
              <TabsTrigger
                value="ready"
                className="px-2.5 text-ui-micro h-6 font-medium data-[state=active]:bg-background data-[state=active]:text-foreground data-[state=active]:shadow-2xs"
              >
                已出图
              </TabsTrigger>
              <TabsTrigger
                value="pending"
                className="px-2.5 text-ui-micro h-6 font-medium data-[state=active]:bg-background data-[state=active]:text-foreground data-[state=active]:shadow-2xs"
              >
                待生成
              </TabsTrigger>
            </TabsList>
          </Tabs>

          {/* 搜索框：带 Shadcn Studio Kbd 快捷键提示 */}
          <div className="relative w-36 lg:w-48">
            <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 size-3.5 text-muted-foreground pointer-events-none" />
            <Input
              aria-label="搜索资产设定"
              placeholder="搜索资产设定..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="h-8 pl-8 pr-7 text-ui-micro bg-background border-border/80"
            />
            {search ? (
              <button
                type="button"
                aria-label="清空搜索"
                onClick={() => setSearch("")}
                className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground cursor-pointer"
              >
                <X className="size-3" />
              </button>
            ) : (
              <Kbd className="absolute right-2 top-1/2 -translate-y-1/2 hidden sm:inline-flex">
                /
              </Kbd>
            )}
          </div>
        </div>

        {/* 右侧：画风、锁定、管理、重提、出图与下一步操作 */}
        <div className="flex flex-wrap items-center gap-1.5 ml-auto">
          {/* 画风卡快捷入口 */}
          {onOpenStylePicker ? (
            <TooltipHint hint="选择全局画风卡">
              <Button
                size="xs"
                variant="outline"
                onClick={onOpenStylePicker}
                className={cn(
                  "gap-1 cursor-pointer h-7 text-ui-micro",
                  !styleReady
                    ? "border-destructive text-destructive font-medium"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <Palette className="size-3 text-muted-foreground" />
                <span>画风: {styleLabel}</span>
              </Button>
            </TooltipHint>
          ) : null}

          {/* 锁定本集资产按钮 */}
          {onToggleLock ? (
            <TooltipHint hint={locked ? "资产已锁定，点击解锁" : "锁定当前集资产"}>
              <Button
                size="xs"
                variant="outline"
                onClick={() => onToggleLock(!locked)}
                className="gap-1 cursor-pointer h-7 text-ui-micro text-muted-foreground hover:text-foreground"
              >
                {locked ? <Lock className="size-3" /> : <Unlock className="size-3" />}
                <span>{locked ? "已锁定" : "未锁定"}</span>
              </Button>
            </TooltipHint>
          ) : null}

          {/* 添加资产 */}
          <Button
            size="xs"
            variant="outline"
            onClick={() => setIsAdding(true)}
            className="gap-1 cursor-pointer h-7 text-ui-micro"
          >
            <Plus className="size-3" />
            <span>添加资产</span>
          </Button>

          {/* 管理资产弹窗 */}
          {onOpenAssetManage ? (
            <Button
              size="xs"
              variant="outline"
              onClick={onOpenAssetManage}
              className="gap-1 cursor-pointer h-7 text-ui-micro"
            >
              管理资产
            </Button>
          ) : null}

          {/* 查看提炼推演 */}
          {onViewInference ? (
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={onViewInference}
                  className="gap-1 cursor-pointer h-7 text-ui-micro text-muted-foreground hover:text-foreground"
                >
                  <Eye className="size-3" />
                  <span>查看推演</span>
                </Button>
              </TooltipTrigger>
              <TooltipContent>查看大模型资产提炼推演过程</TooltipContent>
            </Tooltip>
          ) : null}

          {/* 重新提取资产 */}
          {onExtract ? (
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={() => onExtract(true)}
                  disabled={!canRun || extracting}
                  className="gap-1 cursor-pointer h-7 text-ui-micro text-muted-foreground hover:text-foreground"
                >
                  <RotateCcw className={cn("size-3", extracting && "animate-spin text-primary")} />
                  <span>{extracting ? "提取中…" : "重新提取"}</span>
                </Button>
              </TooltipTrigger>
              <TooltipContent>重新运行智能提炼覆盖当前清单</TooltipContent>
            </Tooltip>
          ) : null}

          <Separator orientation="vertical" className="h-4 hidden sm:block mx-0.5" />

          {/* 一键生成未出图资产：高对比度纯黑底白字；禁用原因垫 span 露出提示 */}
          {counts.total > counts.hasImages ? (
            <TooltipHint
              hint={
                !promptsReady
                  ? "还有资产提示词未就绪（基线占位/待生成），先补全再批量出图"
                  : undefined
              }
            >
              <span className="inline-flex cursor-not-allowed">
                <Button
                  size="xs"
                  variant="default"
                  disabled={!canRun || batchGenerating || !promptsReady}
                  onClick={handleGenerateBatch}
                  className="gap-1 cursor-pointer h-7 text-ui-micro text-primary-foreground shadow-xs font-medium bg-primary hover:bg-primary/90"
                >
                  {batchGenerating ? (
                    <>
                      <Spinner className="size-3 text-primary-foreground" />
                      <span>
                        生成中 ({batchProgress.current}/{batchProgress.total})
                      </span>
                    </>
                  ) : (
                    <>
                      <Sparkles className="size-3 text-primary-foreground" />
                      <span>一键出图 ({counts.total - counts.hasImages})</span>
                    </>
                  )}
                </Button>
              </span>
            </TooltipHint>
          ) : null}

          {/* 下一步：规划分镜：高对比度纯黑底白字；禁用原因垫 span 露出提示 */}
          {onStartStoryboard ? (
            <TooltipHint
              hint={
                promptsReady
                  ? "资产提示词已就绪，进入分镜阶段"
                  : `还有 ${counts.promptsPending} 个资产提示词未就绪（基线占位/缺字段），先补全再出分镜`
              }
            >
              <span className="inline-flex cursor-not-allowed">
                <Button
                  size="xs"
                  variant="default"
                  disabled={!canRun || !promptsReady}
                  onClick={() => {
                    if (!promptsReady) {
                      notify({
                        type: "error",
                        msg: `还有 ${counts.promptsPending} 个资产提示词未就绪：先补全或重新提取，再规划分镜`,
                      })
                      return
                    }
                    onStartStoryboard(ep)
                  }}
                  className="gap-1 cursor-pointer h-7 text-ui-micro text-primary-foreground shadow-xs font-medium bg-primary hover:bg-primary/90"
                >
                  <Clapperboard className="size-3 text-primary-foreground" />
                  <span>下一步：规划分镜</span>
                  <ArrowRight className="size-3 text-primary-foreground" />
                </Button>
              </span>
            </TooltipHint>
          ) : null}
        </div>
      </div>

      {/* 主工作区：现代图库网格 */}
      <ScrollArea className="flex-1 min-h-0 w-full bg-card">
        <div className="p-6 pb-32">
          {loading ? (
            <div className="flex h-64 flex-col items-center justify-center gap-3">
              <Spinner className="size-8 text-primary" />
              <p className="text-ui-label text-muted-foreground">正在载入本集资产图库...</p>
            </div>
          ) : filteredItems.length === 0 ? (
            <div className="flex h-72 flex-col items-center justify-center gap-4 rounded-xl border border-dashed p-8 text-center bg-muted/10">
              <div className="size-14 rounded-full bg-muted flex items-center justify-center text-muted-foreground">
                <ImageIcon className="size-7" />
              </div>
              <div className="space-y-1 max-w-sm">
                <h4 className="text-ui-body font-bold text-foreground">
                  {items.length === 0 ? "本集暂无资产数据" : "未找到匹配的资产"}
                </h4>
                <p className="text-ui-label text-muted-foreground">
                  {items.length === 0
                    ? "可点击「智能提炼资产」由 AI 自动从正稿提取人物、场景与道具，或手动添加。"
                    : "请尝试调整筛选类别或搜索关键词。"}
                </p>
              </div>
              {items.length === 0 && onExtract ? (
                <Button
                  size="sm"
                  disabled={!canRun || extracting}
                  onClick={() => onExtract(false)}
                  className="gap-1.5 cursor-pointer"
                >
                  <Sparkles className={cn("size-4", extracting && "animate-spin")} />
                  {extracting ? "正在智能提炼资产…" : "智能提炼本集资产"}
                </Button>
              ) : (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setKindFilter("all")
                    setStateFilter("all")
                    setSearch("")
                  }}
                >
                  重置筛选条件
                </Button>
              )}
            </div>
          ) : (
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 2xl:grid-cols-7 gap-3">
              {filteredItems.map((item, idx) => {
                const hasImg = Boolean(item.has_image || item.image_url)
                const isGenerating = generatingCode === item.code
                const kindMeta =
                  item.kind === "character" || item.kind === "group"
                    ? { icon: User, label: "角色" }
                    : item.kind === "scene"
                      ? { icon: MapPin, label: "场景" }
                      : { icon: Package, label: "道具" }
                const KindIcon = kindMeta.icon

                return (
                  <Card
                    key={item.code || `${item.name}-${idx}`}
                    className="group flex flex-col overflow-hidden rounded-xl border border-border bg-card shadow-xs transition-all duration-300 hover:shadow-md hover:border-foreground/30 hover:-translate-y-0.5"
                  >
                    {/* 视觉图主展示区 (1:1 紧凑方图)：Shadcn Studio Showcase Card 模式 */}
                    <AspectRatio ratio={1} className="relative w-full overflow-hidden bg-muted/30 border-b border-border/60">
                      {hasImg ? (
                        <>
                          <img
                            src={item.image_url || `/assets/ref/${item.code}.png`}
                            alt={item.name}
                            className="h-full w-full object-cover group-hover:scale-105 transition-transform duration-500 ease-out cursor-pointer"
                            onClick={() => setLightboxItem(item)}
                          />

                          {/* 悬浮操作蒙层：Shadcn Studio 磨砂交互层 */}
                          <div className="absolute inset-0 bg-background/80 backdrop-blur-xs opacity-0 group-hover:opacity-100 transition-all duration-200 flex flex-col justify-between p-2.5">
                            <div className="flex items-center justify-between">
                              <Badge
                                variant="outline"
                                size="sm"
                                className="font-mono text-ui-micro bg-background/90 text-foreground border-border/60 shadow-2xs"
                              >
                                {item.code}
                              </Badge>
                              <Tooltip>
                                <TooltipTrigger asChild>
                                  <Button
                                    size="icon-xs"
                                    variant="secondary"
                                    onClick={() => setLightboxItem(item)}
                                    className="size-6 bg-background/90 hover:bg-background text-foreground border border-border/60 shadow-2xs cursor-pointer"
                                  >
                                    <Maximize2 className="size-3" />
                                  </Button>
                                </TooltipTrigger>
                                <TooltipContent>放大查看原图</TooltipContent>
                              </Tooltip>
                            </div>

                            {/* 悬浮快速操作按钮 */}
                            <div className="flex items-center justify-center gap-1.5">
                              <Tooltip>
                                <TooltipTrigger asChild>
                                  <Button
                                    size="xs"
                                    variant="secondary"
                                    disabled={isGenerating || !canRun}
                                    onClick={() => handleGenerateSingle(item)}
                                    className="gap-1 bg-background/95 hover:bg-background text-foreground border border-border/60 shadow-xs cursor-pointer text-ui-micro h-6.5 px-2 font-medium"
                                  >
                                    {isGenerating ? (
                                      <Spinner className="size-3" />
                                    ) : (
                                      <RefreshCw className="size-3" />
                                    )}
                                    <span>换一版</span>
                                  </Button>
                                </TooltipTrigger>
                                <TooltipContent>重新生成视觉参考图</TooltipContent>
                              </Tooltip>
                              <Tooltip>
                                <TooltipTrigger asChild>
                                  <Button
                                    size="xs"
                                    variant="secondary"
                                    onClick={() => fileInputRefs.current[item.code]?.click()}
                                    className="gap-1 bg-background/95 hover:bg-background text-foreground border border-border/60 shadow-xs cursor-pointer text-ui-micro h-6.5 px-2 font-medium"
                                  >
                                    <Upload className="size-3" />
                                    <span>替换</span>
                                  </Button>
                                </TooltipTrigger>
                                <TooltipContent>上传本地图片替换参考图</TooltipContent>
                              </Tooltip>
                            </div>
                          </div>
                        </>
                      ) : (
                        /* 待出图占位区：官方标准极简占位，Shadcn Studio 居中徽标与黑白 CTA */
                        <div className="flex h-full w-full flex-col items-center justify-center p-3 text-center bg-muted/15">
                          <div className="size-9 rounded-full bg-background border border-border/80 flex items-center justify-center text-muted-foreground shadow-2xs mb-1.5 group-hover:scale-105 transition-transform duration-300">
                            <KindIcon className="size-4 text-muted-foreground" />
                          </div>
                          <span className="text-ui-micro font-medium text-foreground tracking-tight">
                            待出参考图
                          </span>
                          <span className="text-ui-micro text-muted-foreground line-clamp-1 max-w-[85%] mt-0.5">
                            {item.purpose || "形象未设定"}
                          </span>

                            {/* 单独生成指定资产图按钮：纯黑高对比度；禁用原因垫 span 露出提示 */}
                            <div className="flex items-center gap-1.5 mt-2">
                              <TooltipHint
                                hint={
                                  item.prompt_baseline
                                    ? "这是基线占位，先重新提取/手工补全资产提示词再出图"
                                    : !item.has_prompt
                                      ? "请先生成资产提示词"
                                      : undefined
                                }
                              >
                                <span className="inline-flex cursor-not-allowed">
                                  <Button
                                    size="xs"
                                    variant="default"
                                    disabled={isGenerating || !canRun || !item.has_prompt || Boolean(item.prompt_baseline)}
                                    onClick={(e) => {
                                      e.stopPropagation()
                                      handleGenerateSingle(item)
                                    }}
                                    className="h-6.5 px-3 gap-1 text-ui-micro text-primary-foreground font-medium cursor-pointer shadow-xs bg-primary hover:bg-primary/90"
                                  >
                                    {isGenerating ? (
                                      <>
                                        <Spinner className="size-3 text-primary-foreground" />
                                        <span>生成中</span>
                                      </>
                                    ) : (
                                      <>
                                        <Sparkles className="size-3 text-primary-foreground" />
                                        <span>AI 出图</span>
                                      </>
                                    )}
                                  </Button>
                                </span>
                              </TooltipHint>
                            <Tooltip>
                              <TooltipTrigger asChild>
                                <Button
                                  size="icon-xs"
                                  variant="outline"
                                  onClick={(e) => {
                                    e.stopPropagation()
                                    fileInputRefs.current[item.code]?.click()
                                  }}
                                  className="size-6.5 text-muted-foreground hover:text-foreground cursor-pointer shadow-2xs"
                                >
                                  <Upload className="size-3" />
                                </Button>
                              </TooltipTrigger>
                              <TooltipContent>上传本地图片</TooltipContent>
                            </Tooltip>
                          </div>
                        </div>
                      )}

                      {/* 浮动标签 */}
                      <div className="absolute top-2 left-2 pointer-events-none">
                        <Badge
                          variant="secondary"
                          size="sm"
                          className="gap-1 shadow-2xs backdrop-blur-md text-ui-micro font-normal bg-background/85 text-foreground border border-border/50"
                        >
                          <KindIcon className="size-2.5" />
                          <span>{kindMeta.label}</span>
                        </Badge>
                      </div>
                      <div className="absolute top-2 right-2 pointer-events-none">
                        <Badge
                          variant="outline"
                          size="sm"
                          className="font-mono text-ui-micro text-muted-foreground bg-background/85 shadow-2xs border-border/60"
                        >
                          {item.code}
                        </Badge>
                      </div>

                      {/* 隐藏的图片上传 input */}
                      <input
                        type="file"
                        accept="image/*"
                        ref={(el) => {
                          fileInputRefs.current[item.code] = el
                        }}
                        className="hidden"
                        onChange={(e) => {
                          const file = e.target.files?.[0]
                          if (file) handleUploadImage(item, file)
                        }}
                      />
                    </AspectRatio>

                    {/* 卡片详情内容区：CardHeader + CardFooter */}
                    <CardHeader className="p-2.5 pb-1 space-y-1">
                      <div className="flex items-center justify-between gap-1.5">
                        <TooltipHint hint={item.name}>
                          <CardTitle
                            className="text-ui-label font-semibold text-foreground truncate cursor-pointer hover:underline"
                            onClick={() => setDetailItem(item)}
                          >
                            {item.name}
                          </CardTitle>
                        </TooltipHint>
                        {item.prompt_baseline ? (
                          <Badge
                            variant="destructive"
                            size="sm"
                            className="h-4.5 px-1.5 text-ui-micro font-normal shrink-0"
                          >
                            基线占位
                          </Badge>
                        ) : item.has_prompt || item.master_prompt ? (
                          <Badge
                            variant="secondary"
                            size="sm"
                            className="h-4.5 px-1.5 text-ui-micro font-normal gap-1 bg-secondary/80 text-foreground border border-border/40 shrink-0"
                          >
                            <span className="size-1.5 rounded-full bg-success shrink-0" />
                            <span>已就绪</span>
                          </Badge>
                        ) : (
                          <Badge
                            variant="outline"
                            size="sm"
                            className="h-4.5 px-1.5 text-ui-micro font-normal gap-1 text-muted-foreground border border-border/60 shrink-0"
                          >
                            <span className="size-1.5 rounded-full bg-muted-foreground/60 shrink-0" />
                            <span>待填词</span>
                          </Badge>
                        )}
                      </div>

                      {/* 视觉描述/提示词 */}
                      <TooltipHint hint="点击复制提示词">
                        <CardDescription
                          className="text-ui-micro text-muted-foreground line-clamp-2 leading-relaxed cursor-pointer hover:text-foreground transition-colors"
                          onClick={() => handleCopyPrompt(item)}
                        >
                          {item.master_prompt || item.description || item.purpose || "暂无视觉描述"}
                        </CardDescription>
                      </TooltipHint>
                    </CardHeader>

                    <CardFooter className="p-2.5 pt-1.5 flex items-center justify-between border-t border-border/40 mt-auto text-ui-micro text-muted-foreground bg-muted/5">
                      <span className="truncate max-w-[65%]">
                        {item.purpose ? `作用: ${item.purpose}` : "基础设定"}
                      </span>

                      <div className="flex items-center gap-0.5">
                        <Tooltip>
                          <TooltipTrigger asChild>
                            <Button
                              size="icon-xs"
                              variant="ghost"
                              onClick={() => handleCopyPrompt(item)}
                              className="size-6 text-muted-foreground hover:text-foreground cursor-pointer"
                            >
                              {copiedCode === item.code ? (
                                <Check className="size-3 text-foreground" />
                              ) : (
                                <Copy className="size-3" />
                              )}
                            </Button>
                          </TooltipTrigger>
                          <TooltipContent>
                            {copiedCode === item.code ? "已复制提示词" : "复制生图提示词"}
                          </TooltipContent>
                        </Tooltip>

                        <DropdownMenu>
                          <TooltipHint hint="更多操作">
                            <DropdownMenuTrigger asChild>
                              <Button
                                size="icon-xs"
                                variant="ghost"
                                className="size-6 text-muted-foreground hover:text-foreground cursor-pointer"
                              >
                                <MoreHorizontal className="size-3" />
                              </Button>
                            </DropdownMenuTrigger>
                          </TooltipHint>
                          <DropdownMenuContent align="end" className="w-32">
                            <DropdownMenuItem onClick={() => setDetailItem(item)}>
                              <FileText className="size-3.5 mr-2" />
                              <span>查看档案</span>
                            </DropdownMenuItem>
                            <DropdownMenuItem
                              onClick={() => {
                                setEditingItem(item)
                                setEditForm({
                                  name: item.name,
                                  purpose: item.purpose || "",
                                  description: item.description || "",
                                  aliases: (item.aliases || []).join(", "),
                                  master_prompt: item.master_prompt || "",
                                  four_panel_prompt: item.four_panel_prompt || "",
                                })
                              }}
                            >
                              <Edit3 className="size-3.5 mr-2" />
                              <span>编辑资产</span>
                            </DropdownMenuItem>
                            <DropdownMenuItem onClick={() => fileInputRefs.current[item.code]?.click()}>
                              <Upload className="size-3.5 mr-2" />
                              <span>上传图片</span>
                            </DropdownMenuItem>
                            {!locked && (
                              <>
                                <DropdownMenuSeparator />
                                <DropdownMenuItem
                                  className="text-destructive focus:text-destructive"
                                  onClick={() => handleDeleteAsset(item)}
                                >
                                  <Trash2 className="size-3.5 mr-2" />
                                  <span>删除资产</span>
                                </DropdownMenuItem>
                              </>
                            )}
                          </DropdownMenuContent>
                        </DropdownMenu>
                      </div>
                    </CardFooter>
                  </Card>
                )
              })}
            </div>
          )}
        </div>
      </ScrollArea>

      {/* 大图预览 Lightbox 弹窗 */}
      <Dialog
        open={lightboxItem !== null}
        onOpenChange={(open) => {
          if (!open) setLightboxItem(null)
        }}
      >
        <DialogContent className="max-w-3xl overflow-hidden p-0">
          {lightboxItem ? (
            <div className="flex flex-col md:flex-row max-h-[85vh]">
              {/* 大图展示区 */}
              <div className="flex-1 bg-black/90 flex items-center justify-center p-4 min-h-[300px]">
                <img
                  src={lightboxItem.image_url || `/assets/ref/${lightboxItem.code}.png`}
                  alt={lightboxItem.name}
                  className="max-h-[75vh] max-w-full object-contain rounded"
                />
              </div>

              {/* 右侧属性信息面板 */}
              <div className="w-full md:w-80 p-5 flex flex-col justify-between border-l border-border/60 bg-card">
                <div className="space-y-4">
                  <DialogHeader className="p-0 text-left">
                    <div className="flex items-center gap-2">
                      <Badge variant="outline">{assetKindLabel(lightboxItem.kind)}</Badge>
                      <span className="font-mono text-ui-label text-muted-foreground">
                        {lightboxItem.code}
                      </span>
                    </div>
                    <DialogTitle className="text-ui-title mt-1.5">{lightboxItem.name}</DialogTitle>
                    {lightboxItem.aliases?.length ? (
                      <DialogDescription>
                        别名: {lightboxItem.aliases.join(" / ")}
                      </DialogDescription>
                    ) : null}
                  </DialogHeader>

                  <div className="space-y-2 text-ui-label">
                    <span className="font-semibold text-foreground">外观与环境设定：</span>
                    <p className="text-muted-foreground leading-relaxed bg-muted/20 p-2.5 rounded-md border border-border/60 text-ui-label max-h-48 overflow-y-auto">
                      {lightboxItem.description || lightboxItem.purpose || "暂无具体描述"}
                    </p>
                  </div>
                </div>

                <div className="space-y-2 pt-4 border-t mt-4">
                  <Button
                    size="sm"
                    className="w-full gap-1.5 cursor-pointer"
                    onClick={() => {
                      const link = document.createElement("a")
                      link.href = lightboxItem.image_url || `/assets/ref/${lightboxItem.code}.png`
                      link.download = `${lightboxItem.code}_${lightboxItem.name}.png`
                      link.click()
                    }}
                  >
                    <Download className="size-3.5" />
                    下载高清原图
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    className="w-full gap-1.5 cursor-pointer"
                    onClick={() => {
                      setLightboxItem(null)
                      handleGenerateSingle(lightboxItem)
                    }}
                  >
                    <RefreshCw className="size-3.5" />
                    重新生成一版
                  </Button>
                </div>
              </div>
            </div>
          ) : null}
        </DialogContent>
      </Dialog>

      {/* 编辑资产设定 Dialog */}
      <Dialog
        open={editingItem !== null}
        onOpenChange={(open) => {
          if (!open) setEditingItem(null)
        }}
      >
        <DialogContent className="max-w-xl max-h-[85vh] flex flex-col p-0 overflow-hidden">
          <DialogHeader className="px-6 pt-6 pb-2 border-b border-border/40">
            <div className="flex items-center justify-between gap-3">
              <DialogTitle className="text-ui-title font-semibold">
                编辑资产 · {editingItem?.code}
              </DialogTitle>
              {editingItem?.kind !== "group" && (
                <TooltipHint hint="调用大模型重新生成并补齐母图与四格板提示词">
                  <Button
                    size="xs"
                    variant="outline"
                    disabled={isGeneratingPromptInEdit || !canRun}
                    onClick={handleAIGeneratePromptInEdit}
                    className="gap-1.5 text-primary border-primary/30 hover:bg-primary/10 cursor-pointer"
                  >
                    {isGeneratingPromptInEdit ? (
                      <Spinner className="size-3" />
                    ) : (
                      <Sparkles className="size-3" />
                    )}
                    <span>AI 补齐提示词</span>
                  </Button>
                </TooltipHint>
              )}
            </div>
            <DialogDescription className="text-ui-micro text-muted-foreground mt-0.5">
              修改人物骨相、场景氛围、关键道具设定及多维生图提示词，修改后将写入真源并作为 AI 生图依据。
            </DialogDescription>
          </DialogHeader>

          <div className="flex-1 overflow-y-auto px-6 py-4 space-y-3.5 text-ui-label">
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <Label htmlFor="asset-edit-name" className="text-ui-label font-medium leading-normal text-foreground">资产名称</Label>
                <Input
                  id="asset-edit-name"
                  value={editForm.name}
                  onChange={(e) => setEditForm((prev) => ({ ...prev, name: e.target.value }))}
                  placeholder="例如：陆沉"
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="asset-edit-purpose" className="text-ui-label font-medium leading-normal text-foreground">定位/用途</Label>
                <Input
                  id="asset-edit-purpose"
                  value={editForm.purpose}
                  onChange={(e) => setEditForm((prev) => ({ ...prev, purpose: e.target.value }))}
                  placeholder="例如：男主角 / 集团总裁办公室"
                />
              </div>
            </div>

            <div className="space-y-1">
              <Label htmlFor="asset-edit-aliases" className="text-ui-label font-medium leading-normal text-foreground">别名（逗号分隔）</Label>
              <Input
                id="asset-edit-aliases"
                value={editForm.aliases}
                onChange={(e) => setEditForm((prev) => ({ ...prev, aliases: e.target.value }))}
                placeholder="例如：陆总, 沉哥"
              />
            </div>

            <div className="space-y-1">
              <Label htmlFor="asset-edit-description" className="text-ui-label font-medium leading-normal text-foreground">视觉基础外观设定</Label>
              <Textarea
                id="asset-edit-description"
                value={editForm.description}
                onChange={(e) => setEditForm((prev) => ({ ...prev, description: e.target.value }))}
                rows={2}
                className="w-full bg-card p-2.5 text-ui-label"
                placeholder="简述发型、五官、服饰体态或环境要点..."
              />
            </div>

            <div className="space-y-1">
              <div className="flex items-center justify-between">
                <Label
                  htmlFor="asset-edit-master-prompt"
                  className="text-ui-label font-medium leading-normal text-foreground flex items-center gap-1.5"
                >
                  <Sparkles className="size-3 text-primary" />
                  母图生图词 (Master Prompt)
                </Label>
                <span className="text-ui-micro text-muted-foreground">写入 assets/*.md 真源</span>
              </div>
              <Textarea
                id="asset-edit-master-prompt"
                value={editForm.master_prompt}
                onChange={(e) => setEditForm((prev) => ({ ...prev, master_prompt: e.target.value }))}
                rows={4}
                className="w-full font-mono text-ui-micro bg-card p-2.5 leading-relaxed"
                placeholder="母图提示词：镜头机位、主体骨相五官、衣着质感、光影空间、画质要求等..."
              />
            </div>

            {editingItem?.kind !== "prop" && editingItem?.kind !== "group" && (
              <div className="space-y-1">
                <div className="flex items-center justify-between">
                  <Label
                    htmlFor="asset-edit-four-panel"
                    className="text-ui-label font-medium leading-normal text-foreground flex items-center gap-1.5"
                  >
                    <Layers className="size-3 text-primary" />
                    四格拼板 / 多视角提示词 (Multi-View)
                  </Label>
                </div>
                <Textarea
                  id="asset-edit-four-panel"
                  value={editForm.four_panel_prompt}
                  onChange={(e) =>
                    setEditForm((prev) => ({ ...prev, four_panel_prompt: e.target.value }))
                  }
                  rows={3}
                  className="w-full font-mono text-ui-micro bg-card p-2.5 leading-relaxed"
                  placeholder="四格拼板/三视图提示词：正面、侧面、半身特写、全身立绘视角描述..."
                />
              </div>
            )}
          </div>

          <DialogFooter className="px-6 py-3 border-t border-border/60 bg-muted/20">
            <Button variant="outline" onClick={() => setEditingItem(null)}>
              取消
            </Button>
            <Button
              onClick={handleSaveEdit}
              disabled={isSavingEdit}
              className="gap-1.5 cursor-pointer"
            >
              {isSavingEdit ? <Spinner className="size-3.5" /> : null}
              保存设定与提示词
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 新增资产 Dialog */}
      <Dialog
        open={isAdding}
        onOpenChange={(open) => {
          setIsAdding(open)
          if (!open) setNewAssetNameError("")
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>添加新资产 · 第 {ep} 集</DialogTitle>
            <DialogDescription>手动向本集剧目添加人物、场景或关键道具。</DialogDescription>
          </DialogHeader>
          <div className="space-y-3 py-2 text-ui-label">
            <div className="grid grid-cols-2 gap-2">
              <div className="space-y-1">
                <Label htmlFor="asset-new-kind" className="text-ui-label font-medium leading-normal text-foreground">类别</Label>
                <Select
                  value={newAsset.kind}
                  onValueChange={(val) => setNewAsset((prev) => ({ ...prev, kind: val as any }))}
                >
                  <SelectTrigger id="asset-new-kind" className="w-full text-ui-label">
                    <SelectValue placeholder="选择类别" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="character">🎭 角色 (Character)</SelectItem>
                    <SelectItem value="scene">🏞️ 场景 (Scene)</SelectItem>
                    <SelectItem value="prop">⚔️ 道具 (Prop)</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <Field className="gap-1" data-invalid={Boolean(newAssetNameError)}>
                <Label htmlFor="asset-new-name" className="text-ui-label font-medium leading-normal text-foreground">资产名称</Label>
                <Input
                  ref={newAssetNameRef}
                  id="asset-new-name"
                  aria-invalid={Boolean(newAssetNameError)}
                  aria-describedby={newAssetNameError ? "asset-new-name-error" : undefined}
                  className="text-foreground"
                  value={newAsset.name}
                  onChange={(e) => {
                    setNewAssetNameError("")
                    setNewAsset((prev) => ({ ...prev, name: e.target.value }))
                  }}
                  placeholder="例如：苏清瑶"
                />
                {newAssetNameError ? (
                  <FieldError id="asset-new-name-error" className="text-ui-label">
                    {newAssetNameError}
                  </FieldError>
                ) : null}
              </Field>
            </div>
            <div className="space-y-1">
              <Label htmlFor="asset-new-purpose" className="text-ui-label font-medium leading-normal text-foreground">定位与用途</Label>
              <Input
                id="asset-new-purpose"
                value={newAsset.purpose}
                onChange={(e) => setNewAsset((prev) => ({ ...prev, purpose: e.target.value }))}
                placeholder="例如：女主角 / 订婚宴会厅"
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="asset-new-aliases" className="text-ui-label font-medium leading-normal text-foreground">别名（逗号分隔）</Label>
              <Input
                id="asset-new-aliases"
                value={newAsset.aliases}
                onChange={(e) => setNewAsset((prev) => ({ ...prev, aliases: e.target.value }))}
                placeholder="例如：清瑶, 苏小姐"
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="asset-new-description" className="text-ui-label font-medium leading-normal text-foreground">视觉外观设定 / 提示词</Label>
              <Textarea
                id="asset-new-description"
                value={newAsset.description}
                onChange={(e) => setNewAsset((prev) => ({ ...prev, description: e.target.value }))}
                rows={3}
                className="w-full bg-card p-2.5 text-ui-label"
                placeholder="发型骨相、服饰材质、场景机位或道具光影细节..."
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setIsAdding(false)}>
              取消
            </Button>
            <Button
              onClick={handleSaveNewAsset}
              disabled={isSavingEdit}
              className="gap-1.5 cursor-pointer"
            >
              {isSavingEdit ? <Spinner className="size-3.5" /> : null}
              添加并保存
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 资产完整档案与多维提示词详情弹窗 */}
      <AssetDetailDialog
        item={detailItem}
        notes={[]}
        onOpenChange={(open) => {
          if (!open) setDetailItem(null)
        }}
      />
    </div>
  )
}
