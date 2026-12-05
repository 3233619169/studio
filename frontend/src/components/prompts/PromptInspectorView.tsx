import * as React from "react"
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  Cpu,
  FileText,
  Layers,
  MessageSquare,
  Palette,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Swords,
  Video,
  X,
} from "lucide-react"
import { toast } from "@/components/ui/sonner"

import { api } from "@/api/actions"
import type { VideoModelRule } from "@/api/streaming"
import { cn } from "@/lib/utils"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Separator } from "@/components/ui/separator"
import { Skeleton } from "@/components/ui/skeleton"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { ColorPaletteBar, TextWithColorChips } from "./ColorPaletteSwatch"
import type {
  CompiledLayerItem,
  PreviewCompiledPromptResponse,
  PromptAuditLog,
  PromptSectionItem,
} from "@/types"

export interface PromptInspectorViewProps {
  projectDir?: string
  dramaId?: string
  initialStage?: "script" | "assets" | "storyboard"
  initialCard?: string
  initialGroup?: string
  onClose?: () => void
}

/**
 * 预览编译器对「资产未就绪」的拒绝不是系统异常，而是可执行的业务前置条件：
 * 缺 approved/video_ready 参考图或资产英文外观锁仍有占位符时，给用户可操作的资产
 * 工作台入口，而不是显示一条红色「装配编译失败」。
 */
function isAssetReadinessError(text: string | null | undefined): boolean {
  const value = String(text || "")
  return /没有 approved\/video_ready/.test(value) || /含未完成占位符/.test(value)
}

const STYLE_OPTIONS = [
  { card: "K01", group: "P15", name: "P15【暗黑修真·墨煞】", base: "3D CG", desc: "对标仙逆/黑神话，玄黑墨煞与暗金符文" },
  { card: "K01", group: "P16", name: "P16【神魔史诗·曜金】", base: "3D CG", desc: "对标武庚纪，玄黑曜金与高燃神力光晕" },
  { card: "K01", group: "P01", name: "P01【新国风 3D 院线】", base: "3D CG", desc: "高精度 3D 东方美学院线级质感" },
  { card: "K01", group: "P02", name: "P02【东方玄幻暗黑】", base: "3D CG", desc: "暗沉压抑沉浸式修真光影" },
  { card: "K02", group: "P05", name: "P05【2D 传统水墨写意】", base: "2D 手绘（厚涂）", desc: "传统水墨宣纸留白与浓淡笔触" },
  { card: "K02", group: "P06", name: "P06【新国风青绿工笔】", base: "2D 手绘（厚涂）", desc: "千里江山矿物青绿与工笔重彩" },
  { card: "K01", group: "P08", name: "P08【近未来赛博朋克】", base: "3D CG", desc: "高对比霓虹光雨与金属机械" },
]

export function PromptInspectorView({
  projectDir,
  dramaId,
  initialStage = "storyboard",
  initialCard = "K01",
  initialGroup = "P01",
  onClose,
}: PromptInspectorViewProps) {
  // 真实业务链路三阶段：转剧本 (script) | 资产提取与设定 (assets) | 分镜与双轨出片 (storyboard)
  const [stage, setStage] = React.useState<"script" | "assets" | "storyboard">(initialStage)
  const [ep, setEp] = React.useState<number>(1)

  // 三档出片引擎：Seedance 2.5 英文 @ImageN / Seedance 2.0 中文 @图片N / MiniMax H3 六段式
  const [targetModel, setTargetModel] = React.useState<"seedance25" | "seedance20" | "h3">("seedance20")
  const [sceneType, setSceneType] = React.useState<"combat" | "dialogue">("combat")
  const [selectedCard, setSelectedCard] = React.useState<string>(initialCard)
  const [selectedGroup, setSelectedGroup] = React.useState<string>(initialGroup)

  const [loading, setLoading] = React.useState(false)
  const [copied, setCopied] = React.useState(false)
  const [copiedSectionId, setCopiedSectionId] = React.useState<string | null>(null)
  const [previewData, setPreviewData] = React.useState<PreviewCompiledPromptResponse | null>(null)
  const [videoModelRule, setVideoModelRule] = React.useState<VideoModelRule | null>(null)
  const [expandedLayerId, setExpandedLayerId] = React.useState<string | null>(null)
  const [auditDrawerOpen, setAuditDrawerOpen] = React.useState(false)
  const [errorMsg, setErrorMsg] = React.useState<string | null>(null)
  const [previewBlocked, setPreviewBlocked] = React.useState(false)

  const assetCodes = React.useMemo(() => {
    const matched = (errorMsg || "").match(/[A-Z]{2,4}-\d{2,4}/g) || []
    return Array.from(new Set(matched))
  }, [errorMsg])

  const goAssetWorkbench = React.useCallback(() => {
    if (!dramaId) return
    window.location.assign(`/p/${encodeURIComponent(dramaId)}/novel/${ep}/assets`)
  }, [dramaId, ep])

  const fetchPreview = React.useCallback(async () => {
    setLoading(true)
    try {
      const res = await api.previewCompiledPrompt({
        stage,
        chapter: ep,
        target_model: targetModel,
        scene_type: sceneType,
        style_card: selectedCard,
        style_group: selectedGroup,
        project_dir: projectDir || undefined,
      })
      if (res.ok) {
        setPreviewData(res)
        setPreviewBlocked(false)
        setErrorMsg(null)
      } else {
        const blocked = isAssetReadinessError(res.error)
        setPreviewData(null)
        setPreviewBlocked(blocked)
        setErrorMsg(res.error || "未知异常")
        // 资产未就绪是可执行的前置条件，由画布内的引导面板承接，不再弹红色全局错误。
        if (!blocked) toast.error(`透视预览失败: ${res.error || "未知异常"}`)
      }
    } catch (e) {
      setPreviewData(null)
      setPreviewBlocked(false)
      setErrorMsg(e instanceof Error ? e.name : String(e))
      toast.error(`透视镜加载失败: ${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setLoading(false)
    }
  }, [stage, ep, targetModel, sceneType, selectedCard, selectedGroup, projectDir])

  React.useEffect(() => {
    fetchPreview()
  }, [fetchPreview])

  React.useEffect(() => {
    setVideoModelRule(null)
    if (!projectDir) return
    let alive = true
    void api.getVideoModel(projectDir).then((response) => {
      if (alive && response.ok && response.segment_rule) {
        setVideoModelRule(response.segment_rule as VideoModelRule)
      }
    }).catch(() => {
      // 规则不可读时保留「时长待编译」，不拿旧模型的数字兜底。
    })
    return () => { alive = false }
  }, [projectDir])

  const applicableRule = videoModelRule?.model === targetModel ? videoModelRule : null
  const durationLabel = (() => {
    if (!applicableRule) return "时长待编译"
    if (
      typeof applicableRule.target_seconds === "number" &&
      Number.isFinite(applicableRule.target_seconds)
    ) {
      return `${applicableRule.target_seconds}s 目标`
    }
    if (
      Number.isFinite(applicableRule.min_seconds) &&
      Number.isFinite(applicableRule.max_seconds)
    ) {
      return `${applicableRule.min_seconds}~${applicableRule.max_seconds}s`
    }
    return "时长待编译"
  })()

  const handleCopyAll = () => {
    if (!previewData?.final_prompt) return
    navigator.clipboard.writeText(previewData.final_prompt)
    setCopied(true)
    toast.success("已复制全部提交 Payload 到剪贴板")
    setTimeout(() => setCopied(false), 2000)
  }

  const handleCopySection = (content: string, id: string, title: string) => {
    if (!content) return
    navigator.clipboard.writeText(content)
    setCopiedSectionId(id)
    toast.success(`已复制「${title}」`)
    setTimeout(() => setCopiedSectionId(null), 2000)
  }

  const getAuditIcon = (level: string) => {
    switch (level) {
      case "warn":
        return <AlertTriangle className="size-3.5 shrink-0 text-destructive" />
      case "error":
        return <ShieldAlert className="size-3.5 shrink-0 text-destructive" />
      default:
        return <CheckCircle2 className="size-3.5 shrink-0 text-primary" />
    }
  }

  const getSectionIcon = (id: string) => {
    switch (id) {
      case "master_prompt":
        return <Sparkles className="size-4 shrink-0 text-primary" />
      case "turnaround_prompt":
        return <Layers className="size-4 shrink-0 text-primary" />
      case "llm_extraction":
        return <Cpu className="size-4 shrink-0 text-primary" />
      case "system_prompt":
        return <FileText className="size-4 shrink-0 text-primary" />
      case "user_payload":
        return <FileText className="size-4 shrink-0 text-primary" />
      case "storyboard_compiled":
        return <Video className="size-4 shrink-0 text-primary" />
      default:
        return <FileText className="size-4 shrink-0 text-primary" />
    }
  }

  const modelToggle = (
    <ToggleGroup
      type="single"
      size="sm"
      value={targetModel}
      onValueChange={(val) => val && setTargetModel(val as "seedance25" | "seedance20" | "h3")}
      className="w-fit max-w-full flex-wrap rounded-lg border border-border-strong bg-stage-muted p-0.5"
    >
      <ToggleGroupItem
        value="seedance25"
        className="h-7 px-2 text-ui-label font-medium text-muted-foreground data-[state=on]:bg-card-elevated data-[state=on]:text-foreground data-[state=on]:shadow-2xs"
      >
        Seedance 2.5 英文 @ImageN
      </ToggleGroupItem>
      <ToggleGroupItem
        value="seedance20"
        className="h-7 px-2 text-ui-label font-medium text-muted-foreground data-[state=on]:bg-card-elevated data-[state=on]:text-foreground data-[state=on]:shadow-2xs"
      >
        Seedance 2.0 中文 @图片N
      </ToggleGroupItem>
      <ToggleGroupItem
        value="h3"
        className="h-7 px-2 text-ui-label font-medium text-muted-foreground data-[state=on]:bg-card-elevated data-[state=on]:text-foreground data-[state=on]:shadow-2xs"
      >
        MiniMax H3 六段式
      </ToggleGroupItem>
    </ToggleGroup>
  )

  const sceneToggle = (
    <ToggleGroup
      type="single"
      size="sm"
      value={sceneType}
      onValueChange={(val) => val && setSceneType(val as "combat" | "dialogue")}
      className="w-fit max-w-full flex-wrap rounded-lg border border-border-strong bg-stage-muted p-0.5"
    >
      <ToggleGroupItem
        value="combat"
        className="h-7 gap-1 px-2 text-ui-label font-medium text-muted-foreground data-[state=on]:bg-card-elevated data-[state=on]:text-foreground data-[state=on]:shadow-2xs"
      >
        <Swords className="size-3 text-primary" />
        打戏
      </ToggleGroupItem>
      <ToggleGroupItem
        value="dialogue"
        className="h-7 gap-1 px-2 text-ui-label font-medium text-muted-foreground data-[state=on]:bg-card-elevated data-[state=on]:text-foreground data-[state=on]:shadow-2xs"
      >
        <MessageSquare className="size-3 text-primary" />
        文戏
      </ToggleGroupItem>
    </ToggleGroup>
  )

  const statsBadges = (
    <>
      <Badge variant="outline" size="sm" className="font-mono text-ui-micro tabular-nums">
        {previewData?.stats.char_count || 0} 字符
      </Badge>
      {stage === "storyboard" ? (
        <Badge variant="outline" size="sm" className="font-mono text-ui-micro tabular-nums">
          {previewData?.stats.shot_count || "—"} 镜 · {durationLabel}
        </Badge>
      ) : null}
      <Badge variant="outline" size="sm" className="font-mono text-ui-micro">
        {previewData?.style_code || "K01-P01"}
      </Badge>
    </>
  )

  const auditButton = (
    <Button
      variant={auditDrawerOpen ? "secondary" : "outline"}
      size="sm"
      onClick={() => setAuditDrawerOpen(!auditDrawerOpen)}
      className="text-ui-label"
    >
      <CheckCircle2 className="size-3.5 text-primary" />
      <span className="truncate">审计小票 ({previewData?.audit_logs.length || 0})</span>
      {auditDrawerOpen ? (
        <ChevronDown className="size-3 text-muted-foreground" />
      ) : (
        <ChevronRight className="size-3 text-muted-foreground" />
      )}
    </Button>
  )

  const copyAllButton = (
    <Button
      variant={copied ? "default" : "secondary"}
      size="sm"
      onClick={handleCopyAll}
      disabled={!previewData?.final_prompt}
      className="text-ui-label font-medium"
    >
      {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
      {copied ? "已复制全部" : "一键复制全部"}
    </Button>
  )

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col bg-background text-foreground">
      {/* 顶部极简 Studio 导航栏 (基于 shadcn/ui Tabs 与 Select 构建) */}
      <header className="flex h-auto min-h-14 shrink-0 flex-wrap items-center justify-between gap-3 border-b border-border bg-background px-4 py-2">
        {/* 左侧：返回指令库与透视镜标题 */}
        <div className="flex min-w-0 items-center gap-3">
          {onClose ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={onClose}
              className="shrink-0 text-ui-label text-muted-foreground hover:text-foreground"
            >
              <ArrowLeft className="size-4" />
              返回指令库
            </Button>
          ) : null}
          {onClose ? <Separator orientation="vertical" className="h-4 shrink-0" /> : null}

          <div className="flex shrink-0 items-center gap-2">
            <Layers className="size-4 shrink-0 text-primary" />
            <span className="truncate text-ui-body font-semibold text-foreground">
              分镜提示词装配透视镜
            </span>
          </div>
        </div>

        {/* 中间：全链路三阶段导航 Tabs (官方 Lucide 图标，无重复图标，无 Emoji) */}
        <div className="flex min-w-0 items-center justify-center">
          <Tabs value={stage} onValueChange={(val) => setStage(val as "script" | "assets" | "storyboard")}>
            <TabsList className="h-9 gap-0.5 rounded-lg border border-border-strong bg-stage-muted p-0.5">
              <TabsTrigger value="script" className="min-w-0 gap-1 px-2.5 py-1 text-ui-label font-medium">
                <FileText className="size-3.5 shrink-0" />
                <span className="truncate">转剧本链路</span>
              </TabsTrigger>
              <TabsTrigger value="assets" className="min-w-0 gap-1 px-2.5 py-1 text-ui-label font-medium">
                <Sparkles className="size-3.5 shrink-0" />
                <span className="truncate">资产提取与设定</span>
              </TabsTrigger>
              <TabsTrigger value="storyboard" className="min-w-0 gap-1 px-2.5 py-1 text-ui-label font-medium">
                <Video className="size-3.5 shrink-0" />
                <span className="truncate">分镜与双轨出片</span>
              </TabsTrigger>
            </TabsList>
          </Tabs>
        </div>

        {/* 右侧：上下文控制 (章数与画风卡采用 shadcn/ui Select 组件) */}
        <div className="flex shrink-0 gap-2.5">
          {/* 章数选择 */}
          <Select value={String(ep)} onValueChange={(val) => setEp(Number(val))}>
            <SelectTrigger size="sm" className="h-8 w-24 text-ui-label">
              <SelectValue />
            </SelectTrigger>
            <SelectContent align="end">
              <SelectItem value="1" className="text-ui-label">第 1 章</SelectItem>
              <SelectItem value="2" className="text-ui-label">第 2 章</SelectItem>
              <SelectItem value="3" className="text-ui-label">第 3 章</SelectItem>
            </SelectContent>
          </Select>

          {/* 画风中枢锁选择 */}
          <Select
            value={`${selectedCard}-${selectedGroup}`}
            onValueChange={(val) => {
              const [c, g] = val.split("-")
              setSelectedCard(c)
              setSelectedGroup(g)
            }}
          >
            <SelectTrigger size="sm" className="h-8 min-w-[170px] text-ui-label">
              <Palette className="mr-1.5 size-3.5 shrink-0 text-muted-foreground" />
              <SelectValue />
            </SelectTrigger>
            <SelectContent align="end">
              {STYLE_OPTIONS.map((opt) => (
                <SelectItem
                  key={`${opt.card}-${opt.group}`}
                  value={`${opt.card}-${opt.group}`}
                  className="text-ui-label"
                >
                  {opt.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          <Button
            variant="outline"
            size="sm"
            onClick={fetchPreview}
            disabled={loading}
            aria-label="刷新装配编译"
            className="h-8 shrink-0 gap-1.5 px-2.5 text-ui-label text-muted-foreground hover:text-foreground"
          >
            <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
            刷新
          </Button>
        </div>
      </header>

      {/* 主体工作区 */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* 左栏：装配时序流水线 */}
        <div className="border-border flex w-[370px] shrink-0 flex-col border-r bg-background">
          <div className="surface-inset border-border flex h-12 shrink-0 items-center justify-between gap-2 border-b bg-card px-4">
            <div className="min-w-0">
              <span className="block truncate text-ui-body font-semibold text-foreground">
                装配时序流水线 (Assembly Pipeline)
              </span>
              <p className="truncate text-ui-micro text-muted-foreground">
                《{previewData?.project_name || "混沌古神"}》第 {previewData?.chapter || ep} 章
              </p>
            </div>
            <Badge variant="secondary" size="sm" className="shrink-0 font-mono text-ui-micro tabular-nums">
              共 {previewData?.layers?.length || 0} 层
            </Badge>
          </div>

          <ScrollArea className="h-full min-h-0 flex-1">
            <div className="space-y-2 p-3">
              {!previewData ? (
                <div className="py-8 text-center text-ui-label text-muted-foreground">
                  {previewBlocked
                    ? "资产未就绪，流水线待资产完成后生成"
                    : errorMsg
                      ? "编译失败，流水线不可用"
                      : loading
                        ? "装配编译中…"
                        : "点击刷新开始装配编译"}
                </div>
              ) : null}
              {previewData?.layers?.map((layer: CompiledLayerItem) => {
                const isExpanded = expandedLayerId === layer.layer_id
                return (
                  <div
                    key={layer.layer_id}
                    onClick={() => setExpandedLayerId(isExpanded ? null : layer.layer_id)}
                    className={cn(
                      "cursor-pointer rounded-lg border p-3 transition-colors",
                      isExpanded
                        ? "border-border-strong bg-secondary shadow-2xs"
                        : "border-border bg-card hover:border-primary/30",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex min-w-0 items-center gap-2">
                        <div className="flex size-5 shrink-0 items-center justify-center rounded-full bg-primary/10 text-ui-micro font-semibold text-primary tabular-nums">
                          {layer.layer_no}
                        </div>
                        <span className="truncate text-ui-label font-medium text-foreground">
                          {layer.label}
                        </span>
                      </div>
                      {isExpanded ? (
                        <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" />
                      ) : (
                        <ChevronRight className="size-3.5 shrink-0 text-muted-foreground" />
                      )}
                    </div>

                    <div className="mt-1.5 flex items-center">
                      <Badge
                        variant="outline"
                        size="sm"
                        className="max-w-full truncate font-mono text-ui-micro text-muted-foreground"
                      >
                        {layer.source}
                      </Badge>
                    </div>

                    <p className="mt-2 text-ui-label leading-relaxed text-muted-foreground">
                      {layer.summary}
                    </p>

                    {isExpanded && layer.snippet ? (
                      <div className="border-border bg-canvas mt-2.5 rounded-md border p-2.5 font-mono text-ui-micro leading-relaxed text-body-ink whitespace-pre-wrap break-words">
                        {layer.snippet}
                      </div>
                    ) : null}
                  </div>
                )
              })}
            </div>
          </ScrollArea>
        </div>

        {/* 右栏：最终提交 Payload 预览与审计（L0 凹槽画布） */}
        <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-canvas">
          {/* 画布顶部工具栏 */}
          <div className="flex h-auto min-h-12 shrink-0 flex-wrap items-center justify-between gap-3 border-b border-border bg-background px-5 py-2">
            <div className="flex min-w-0 flex-wrap items-center gap-3">
              <span className="truncate text-ui-body font-semibold text-foreground">
                最终真实提交 Payload
              </span>
              {stage === "storyboard" ? modelToggle : null}
              {stage === "storyboard" ? sceneToggle : null}
            </div>

            <div className="flex shrink-0 items-center gap-2">
              {statsBadges}
              <Separator orientation="vertical" className="h-4" />
              {auditButton}
              {copyAllButton}
            </div>
          </div>

          {/* 收敛式审计小票抽屉 */}
          {auditDrawerOpen ? (
            <div className="shrink-0 space-y-2.5 border-b border-border bg-background p-4">
              <div className="flex items-center justify-between gap-2 text-ui-label font-semibold text-foreground">
                <span className="flex min-w-0 items-center gap-1.5">
                  <ShieldAlert className="size-3.5 shrink-0 text-primary" />
                  <span className="truncate">防打架消解、画风锁定与时序合规小票</span>
                </span>
                <Button
                  variant="ghost"
                  size="icon-xs"
                  onClick={() => setAuditDrawerOpen(false)}
                  aria-label="收起审计小票"
                  className="shrink-0 text-muted-foreground hover:text-foreground"
                >
                  <X className="size-3.5" />
                </Button>
              </div>
              <div className="grid grid-cols-1 gap-2 pt-1 md:grid-cols-2 lg:grid-cols-3">
                {previewData?.audit_logs.map((log: PromptAuditLog, idx: number) => (
                  <div
                    key={idx}
                    className="border-border bg-card rounded-lg border p-2.5 text-ui-label"
                  >
                    <div className="flex items-start gap-2">
                      <div className="mt-0.5">{getAuditIcon(log.level)}</div>
                      <div className="min-w-0 flex-1 break-words">
                        <span className="font-semibold text-foreground">{log.title}：</span>
                        <span className="text-muted-foreground">{log.detail}</span>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ) : null}

          {/* 结构化提示词卡片列表画布 (每个独立提示词独立封装为 Card 组件) */}
          <ScrollArea className="h-full min-h-0 flex-1 bg-canvas">
            <div className="p-6">
              {errorMsg ? (
                previewBlocked ? (
                  <div className="mx-auto max-w-5xl space-y-3 rounded-xl border border-border bg-card p-4 shadow-xs">
                    <div className="flex items-start gap-2.5">
                      <div className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full bg-primary/10">
                        <Layers className="size-3.5 text-primary" />
                      </div>
                      <div className="min-w-0 space-y-1">
                        <p className="text-ui-label font-semibold text-foreground">
                          资产尚未就绪，暂无法编译最终提示词
                        </p>
                        <p className="text-ui-label leading-relaxed text-muted-foreground">
                          当前剧目缺少 approved / video_ready 参考图，且资产英文外观锁仍含未完成占位符。请先到资产工作台补齐资产卡、生成并审批参考图，再回来重新编译。
                        </p>
                      </div>
                    </div>
                    {assetCodes.length > 0 ? (
                      <div className="flex flex-wrap items-center gap-1.5">
                        {assetCodes.map((code) => (
                          <Badge
                            key={code}
                            variant="outline"
                            size="sm"
                            className="font-mono text-ui-micro"
                          >
                            {code}
                          </Badge>
                        ))}
                      </div>
                    ) : null}
                    <div className="flex flex-wrap items-center gap-2">
                      {dramaId ? (
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={goAssetWorkbench}
                          className="text-ui-label"
                        >
                          <Layers className="size-3.5" />
                          前往资产工作台
                        </Button>
                      ) : null}
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={fetchPreview}
                        disabled={loading}
                        className="text-ui-label"
                      >
                        <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
                        重新检查
                      </Button>
                    </div>
                    <details className="border-border bg-secondary w-full rounded-md border px-3 py-2">
                      <summary className="cursor-pointer select-none text-ui-micro text-muted-foreground">
                        技术详情
                      </summary>
                      <p className="mt-2 max-h-40 overflow-y-auto whitespace-pre-wrap break-words font-mono text-ui-micro leading-relaxed text-muted-foreground">
                        {errorMsg}
                      </p>
                    </details>
                  </div>
                ) : (
                  <div className="mx-auto max-w-5xl space-y-3 rounded-lg border border-destructive/40 bg-destructive/5 p-3">
                    <div className="flex items-center gap-2 text-ui-label font-semibold text-destructive-strong">
                      <ShieldAlert className="size-4 shrink-0" />
                      装配编译失败
                    </div>
                    <div className="max-h-40 overflow-y-auto">
                      <p className="whitespace-pre-wrap break-words font-mono text-ui-label leading-relaxed text-destructive-strong">
                        {errorMsg}
                      </p>
                    </div>
                    <div className="flex justify-end">
                      <Button variant="outline" size="sm" onClick={fetchPreview} className="text-ui-label">
                        <RefreshCw className="size-3.5" />
                        重新编译
                      </Button>
                    </div>
                  </div>
                )
              ) : loading && !previewData ? (
                <div className="mx-auto max-w-5xl space-y-4">
                  {[0, 1, 2].map((i) => (
                    <div
                      key={i}
                      className="space-y-3 rounded-xl border border-border bg-card p-4 shadow-xs"
                    >
                      <Skeleton className="h-4 w-40" />
                      <Skeleton className="h-3 w-full" />
                      <Skeleton className="h-3 w-4/5" />
                      <Skeleton className="h-3 w-3/5" />
                    </div>
                  ))}
                </div>
              ) : previewData?.sections && previewData.sections.length > 0 ? (
                <div className="mx-auto max-w-5xl space-y-4">
                  {previewData.sections.map((sec: PromptSectionItem) => (
                    <div
                      key={sec.id}
                      className="surface-inset overflow-hidden rounded-xl border border-border bg-card"
                    >
                      <div className="flex items-center justify-between gap-2 border-b border-border bg-background px-4 py-3">
                        <div className="flex min-w-0 items-center gap-2">
                          {getSectionIcon(sec.id)}
                          <span className="truncate text-ui-body font-semibold text-foreground">
                            {sec.title}
                          </span>
                          {sec.badge ? (
                            <Badge
                              variant={(sec.badge_variant as "default" | "secondary" | "outline" | "destructive" | "success" | "info" | "muted") || "secondary"}
                              size="sm"
                              className="shrink-0 font-mono text-ui-micro"
                            >
                              {sec.badge}
                            </Badge>
                          ) : null}
                        </div>
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => handleCopySection(sec.content, sec.id, sec.title)}
                          className="shrink-0 text-ui-label"
                        >
                          {copiedSectionId === sec.id ? (
                            <Check className="size-3.5 text-primary" />
                          ) : (
                            <Copy className="size-3.5" />
                          )}
                          {copiedSectionId === sec.id ? "已复制" : "复制此提示词"}
                        </Button>
                      </div>
                      {sec.description ? (
                        <div className="border-border text-ui-label border-b px-4 py-2 leading-relaxed text-muted-foreground">
                          {sec.description}
                        </div>
                      ) : null}
                      {sec.content.includes("#") ? (
                        <div className="px-4 pt-4">
                          <ColorPaletteBar text={sec.content} title="资产基底取色盘" />
                        </div>
                      ) : null}
                      <div className="whitespace-pre-wrap break-words bg-card p-4 font-mono text-ui-body leading-relaxed text-body-ink">
                        {sec.content.includes("#") ? (
                          <TextWithColorChips text={sec.content} />
                        ) : (
                          sec.content
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="mx-auto max-w-5xl whitespace-pre-wrap break-words rounded-xl border border-border bg-card p-6 font-mono text-ui-body leading-relaxed text-foreground shadow-xs">
                  {previewData?.final_prompt || "装配编译中..."}
                </div>
              )}
            </div>
          </ScrollArea>
        </div>
      </div>
    </div>
  )
}
