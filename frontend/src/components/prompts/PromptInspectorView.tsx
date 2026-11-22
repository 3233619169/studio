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
import { toast } from "sonner"

import { api } from "@/api/client"
import { cn } from "@/lib/utils"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader } from "@/components/ui/card"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Separator } from "@/components/ui/separator"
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
  initialStage?: "script" | "assets" | "storyboard"
  initialCard?: string
  initialGroup?: string
  onClose?: () => void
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
  initialStage = "storyboard",
  initialCard = "K01",
  initialGroup = "P01",
  onClose,
}: PromptInspectorViewProps) {
  // 真实业务链路三阶段：转剧本 (script) | 资产提取与设定 (assets) | 分镜与双轨出片 (storyboard)
  const [stage, setStage] = React.useState<"script" | "assets" | "storyboard">(initialStage)
  const [ep, setEp] = React.useState<number>(1)

  // 双轨出片引擎：仅 Seedance 2.0 视听协议 与 MiniMax H3 官方六段式
  const [targetModel, setTargetModel] = React.useState<"seedance" | "h3">("seedance")
  const [sceneType, setSceneType] = React.useState<"combat" | "dialogue">("combat")
  const [selectedCard, setSelectedCard] = React.useState<string>(initialCard)
  const [selectedGroup, setSelectedGroup] = React.useState<string>(initialGroup)

  const [loading, setLoading] = React.useState(false)
  const [copied, setCopied] = React.useState(false)
  const [copiedSectionId, setCopiedSectionId] = React.useState<string | null>(null)
  const [previewData, setPreviewData] = React.useState<PreviewCompiledPromptResponse | null>(null)
  const [expandedLayerId, setExpandedLayerId] = React.useState<string | null>(null)
  const [auditDrawerOpen, setAuditDrawerOpen] = React.useState(false)

  const fetchPreview = React.useCallback(async () => {
    setLoading(true)
    try {
      const res = await api.previewCompiledPrompt({
        stage,
        ep,
        target_model: targetModel,
        scene_type: sceneType,
        style_card: selectedCard,
        style_group: selectedGroup,
        project_dir: projectDir || undefined,
      })
      if (res.ok) {
        setPreviewData(res)
      } else {
        toast.error(`透视预览失败: ${res.error || "未知异常"}`)
      }
    } catch (e: any) {
      toast.error(`透视镜加载失败: ${e?.message || e}`)
    } finally {
      setLoading(false)
    }
  }, [stage, ep, targetModel, sceneType, selectedCard, selectedGroup, projectDir])

  React.useEffect(() => {
    fetchPreview()
  }, [fetchPreview])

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
        return <AlertTriangle className="size-3.5 text-destructive shrink-0" />
      case "error":
        return <ShieldAlert className="size-3.5 text-destructive shrink-0" />
      default:
        return <CheckCircle2 className="size-3.5 text-primary shrink-0" />
    }
  }

  const getSectionIcon = (id: string) => {
    switch (id) {
      case "master_prompt":
        return <Sparkles className="size-4 text-primary shrink-0" />
      case "turnaround_prompt":
        return <Layers className="size-4 text-primary shrink-0" />
      case "llm_extraction":
        return <Cpu className="size-4 text-primary shrink-0" />
      case "system_prompt":
        return <FileText className="size-4 text-primary shrink-0" />
      case "user_payload":
        return <FileText className="size-4 text-primary shrink-0" />
      case "storyboard_compiled":
        return <Video className="size-4 text-primary shrink-0" />
      default:
        return <FileText className="size-4 text-primary shrink-0" />
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col bg-background text-foreground">
      {/* 顶部极简 Studio 导航栏 (基于 shadcn/ui Tabs 与 Select 构建) */}
      <header className="flex h-14 shrink-0 items-center justify-between border-b border-border bg-card/80 px-4 backdrop-blur">
        {/* 左侧：返回指令库与透视镜标题 */}
        <div className="flex items-center gap-3 min-w-0">
          {onClose && (
            <Button
              variant="ghost"
              size="sm"
              onClick={onClose}
              className="h-8 gap-1.5 px-2.5 text-ui-label text-muted-foreground hover:text-foreground shrink-0"
            >
              <ArrowLeft className="size-4" />
              返回指令库
            </Button>
          )}
          {onClose && <Separator orientation="vertical" className="h-4 shrink-0" />}

          <div className="flex items-center gap-2 shrink-0">
            <Layers className="size-4 text-primary" />
            <span className="text-ui-body font-semibold text-foreground">
              分镜提示词装配透视镜
            </span>
          </div>
        </div>

        {/* 中间：全链路三阶段导航 Tabs (官方 Lucide 图标，无重复图标，无 Emoji) */}
        <div className="flex items-center justify-center">
          <Tabs value={stage} onValueChange={(val) => setStage(val as any)}>
            <TabsList className="h-9 bg-muted/60 p-1 border border-border/60">
              <TabsTrigger value="script" className="gap-1.5 text-ui-label font-medium">
                <FileText className="size-3.5" />
                转剧本链路
              </TabsTrigger>
              <TabsTrigger value="assets" className="gap-1.5 text-ui-label font-medium">
                <Sparkles className="size-3.5" />
                资产提取与设定
              </TabsTrigger>
              <TabsTrigger value="storyboard" className="gap-1.5 text-ui-label font-medium">
                <Video className="size-3.5" />
                分镜与双轨出片
              </TabsTrigger>
            </TabsList>
          </Tabs>
        </div>

        {/* 右侧：上下文控制 (集数与画风卡采用 shadcn/ui Select 组件) */}
        <div className="flex items-center gap-2.5 shrink-0">
          {/* 集数选择 */}
          <Select value={String(ep)} onValueChange={(val) => setEp(Number(val))}>
            <SelectTrigger size="sm" className="h-8 w-24 text-ui-label">
              <SelectValue />
            </SelectTrigger>
            <SelectContent align="end">
              <SelectItem value="1" className="text-ui-label">第 1 集</SelectItem>
              <SelectItem value="2" className="text-ui-label">第 2 集</SelectItem>
              <SelectItem value="3" className="text-ui-label">第 3 集</SelectItem>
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
              <Palette className="size-3.5 mr-1.5 text-muted-foreground shrink-0" />
              <SelectValue />
            </SelectTrigger>
            <SelectContent align="end">
              {STYLE_OPTIONS.map((opt) => (
                <SelectItem key={`${opt.card}-${opt.group}`} value={`${opt.card}-${opt.group}`} className="text-ui-label">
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
            className="h-8 gap-1.5 px-2.5 text-ui-label text-muted-foreground hover:text-foreground"
          >
            <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
            刷新
          </Button>
        </div>
      </header>

      {/* 主体工作区 */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* 左栏：装配时序流水线 */}
        <div className="flex w-[370px] shrink-0 flex-col border-r border-border bg-card/30">
          <div className="flex h-12 shrink-0 items-center justify-between border-b border-border px-4 bg-muted/10">
            <div className="min-w-0">
              <span className="text-ui-body font-semibold text-foreground truncate block">
                装配时序流水线 (Assembly Pipeline)
              </span>
              <p className="text-ui-label text-muted-foreground truncate">
                《{previewData?.project_name || "混沌古神"}》第 {previewData?.ep || ep} 集
              </p>
            </div>
            <Badge variant="secondary" className="font-mono text-ui-label shrink-0">
              共 {previewData?.layers.length || 0} 层
            </Badge>
          </div>

          <ScrollArea className="h-full min-h-0 flex-1">
            <div className="p-3.5 space-y-2.5">
              {previewData?.layers.map((layer: CompiledLayerItem) => {
                const isExpanded = expandedLayerId === layer.layer_id
                return (
                  <div
                    key={layer.layer_id}
                    onClick={() => setExpandedLayerId(isExpanded ? null : layer.layer_id)}
                    className={cn(
                      "cursor-pointer rounded-lg border p-3 transition-colors",
                      isExpanded
                        ? "border-primary/50 bg-card shadow-2xs"
                        : "border-border/70 bg-card/60 hover:border-primary/30 hover:bg-card"
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <div className="flex size-5 shrink-0 items-center justify-center rounded-full bg-primary/10 text-ui-label font-bold text-primary">
                          {layer.layer_no}
                        </div>
                        <span className="text-ui-body font-medium text-foreground truncate">
                          {layer.label}
                        </span>
                      </div>
                      {isExpanded ? (
                        <ChevronDown className="size-3.5 text-muted-foreground shrink-0" />
                      ) : (
                        <ChevronRight className="size-3.5 text-muted-foreground shrink-0" />
                      )}
                    </div>

                    <div className="mt-1.5 flex items-center">
                      <Badge variant="outline" className="font-mono text-ui-label text-muted-foreground truncate max-w-full">
                        {layer.source}
                      </Badge>
                    </div>

                    <p className="mt-2 text-ui-label text-muted-foreground leading-relaxed">
                      {layer.summary}
                    </p>

                    {isExpanded && layer.snippet && (
                      <div className="mt-2.5 rounded-md border border-border/80 bg-muted/40 p-2.5 font-mono text-ui-label text-foreground whitespace-pre-wrap break-all shadow-inner">
                        {layer.snippet}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          </ScrollArea>
        </div>

        {/* 右栏：最终提交 Payload 预览与审计 */}
        <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-background">
          {/* 画布顶部工具栏 */}
          <div className="flex h-12 shrink-0 items-center justify-between border-b border-border bg-card/40 px-5">
            <div className="flex items-center gap-3 min-w-0">
              <span className="text-ui-body font-semibold text-foreground truncate">
                最终真实提交 Payload
              </span>

              {/* 分镜出片阶段专属：双轨出片引擎切换 ToggleGroup */}
              {stage === "storyboard" && (
                <ToggleGroup
                  type="single"
                  size="sm"
                  value={targetModel}
                  onValueChange={(val) => val && setTargetModel(val as any)}
                  className="border border-border/70 bg-muted/40 p-0.5 rounded-lg"
                >
                  <ToggleGroupItem
                    value="seedance"
                    className="h-7 px-2.5 text-ui-label font-medium data-[state=on]:bg-card data-[state=on]:text-foreground data-[state=on]:shadow-2xs"
                  >
                    Seedance 2.0 视听协议
                  </ToggleGroupItem>
                  <ToggleGroupItem
                    value="h3"
                    className="h-7 px-2.5 text-ui-label font-medium data-[state=on]:bg-card data-[state=on]:text-foreground data-[state=on]:shadow-2xs"
                  >
                    MiniMax H3 六段式
                  </ToggleGroupItem>
                </ToggleGroup>
              )}

              {/* 分镜出片阶段专属：场景模式切换 ToggleGroup */}
              {stage === "storyboard" && (
                <ToggleGroup
                  type="single"
                  size="sm"
                  value={sceneType}
                  onValueChange={(val) => val && setSceneType(val as any)}
                  className="border border-border/70 bg-muted/40 p-0.5 rounded-lg"
                >
                  <ToggleGroupItem
                    value="combat"
                    className="h-7 px-2.5 text-ui-label gap-1 font-medium data-[state=on]:bg-card data-[state=on]:text-foreground data-[state=on]:shadow-2xs"
                  >
                    <Swords className="size-3 text-primary" />
                    打戏
                  </ToggleGroupItem>
                  <ToggleGroupItem
                    value="dialogue"
                    className="h-7 px-2.5 text-ui-label gap-1 font-medium data-[state=on]:bg-card data-[state=on]:text-foreground data-[state=on]:shadow-2xs"
                  >
                    <MessageSquare className="size-3 text-primary" />
                    文戏
                  </ToggleGroupItem>
                </ToggleGroup>
              )}
            </div>

            <div className="flex items-center gap-2.5 shrink-0">
              <Badge variant="outline" className="font-mono text-ui-label">
                {previewData?.stats.char_count || 0} 字符
              </Badge>
              {stage === "storyboard" && (
                <Badge variant="outline" className="font-mono text-ui-label">
                  {previewData?.stats.shot_count || 4} 镜 · {previewData?.stats.duration_sec || 12}s
                </Badge>
              )}
              <Badge variant="outline" className="font-mono text-ui-label">
                {previewData?.style_code || "K01-P01"}
              </Badge>

              <Separator orientation="vertical" className="h-4" />

              {/* 审计小票触发按钮 */}
              <Button
                variant={auditDrawerOpen ? "secondary" : "outline"}
                size="sm"
                onClick={() => setAuditDrawerOpen(!auditDrawerOpen)}
                className="h-8 gap-1.5 px-2.5 text-ui-label"
              >
                <CheckCircle2 className="size-3.5 text-primary" />
                <span>审计小票 ({previewData?.audit_logs.length || 0})</span>
                {auditDrawerOpen ? (
                  <ChevronDown className="size-3 text-muted-foreground" />
                ) : (
                  <ChevronRight className="size-3 text-muted-foreground" />
                )}
              </Button>

              <Button
                variant={copied ? "default" : "secondary"}
                size="sm"
                onClick={handleCopyAll}
                disabled={!previewData?.final_prompt}
                className="h-8 gap-1.5 px-3 text-ui-label font-medium shadow-xs"
              >
                {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
                {copied ? "已复制全部" : "一键复制全部"}
              </Button>
            </div>
          </div>

          {/* 收敛式审计小票抽屉 */}
          {auditDrawerOpen && (
            <div className="shrink-0 border-b border-border bg-muted/20 p-4 space-y-2.5">
              <div className="flex items-center justify-between text-ui-label font-semibold text-foreground">
                <span className="flex items-center gap-1.5">
                  <ShieldAlert className="size-3.5 text-primary" />
                  防打架消解、画风锁定与时序合规小票
                </span>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setAuditDrawerOpen(false)}
                  className="size-6 p-0 text-muted-foreground hover:text-foreground"
                >
                  <X className="size-3.5" />
                </Button>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2 pt-1">
                {previewData?.audit_logs.map((log: PromptAuditLog, idx: number) => (
                  <Card key={idx} className="p-2.5 bg-card border-border/80 text-ui-label">
                    <div className="flex items-start gap-2">
                      <div className="mt-0.5">{getAuditIcon(log.level)}</div>
                      <div className="min-w-0 flex-1">
                        <span className="font-semibold text-foreground">{log.title}：</span>
                        <span className="text-muted-foreground">{log.detail}</span>
                      </div>
                    </div>
                  </Card>
                ))}
              </div>
            </div>
          )}

          {/* 结构化提示词卡片列表画布 (每个独立提示词独立封装为 Card 组件) */}
          <ScrollArea className="h-full min-h-0 flex-1 bg-muted/10">
            <div className="p-6">
              {previewData?.sections && previewData.sections.length > 0 ? (
                <div className="mx-auto max-w-5xl space-y-4">
                  {previewData.sections.map((sec: PromptSectionItem) => (
                    <Card key={sec.id} className="border-border/80 bg-card overflow-hidden shadow-xs">
                      <CardHeader className="flex flex-row items-center justify-between border-b border-border/60 bg-muted/30 px-4 py-2.5">
                        <div className="flex items-center gap-2 min-w-0">
                          {getSectionIcon(sec.id)}
                          <span className="text-ui-body font-semibold text-foreground truncate">
                            {sec.title}
                          </span>
                          {sec.badge && (
                            <Badge
                              variant={(sec.badge_variant as any) || "secondary"}
                              className="font-mono text-ui-label shrink-0"
                            >
                              {sec.badge}
                            </Badge>
                          )}
                        </div>
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => handleCopySection(sec.content, sec.id, sec.title)}
                          className="h-7 gap-1 px-2.5 text-ui-label shrink-0"
                        >
                          {copiedSectionId === sec.id ? (
                            <Check className="size-3.5 text-primary" />
                          ) : (
                            <Copy className="size-3.5" />
                          )}
                          {copiedSectionId === sec.id ? "已复制" : "复制此提示词"}
                        </Button>
                      </CardHeader>
                      {sec.description && (
                        <div className="border-b border-border/40 bg-muted/10 px-4 py-2 text-ui-label text-muted-foreground leading-relaxed">
                          {sec.description}
                        </div>
                      )}
                      {sec.content.includes("#") ? (
                        <div className="p-4 pb-0">
                          <ColorPaletteBar text={sec.content} title="资产基底取色盘" />
                        </div>
                      ) : null}
                      <CardContent className="p-4 font-mono text-ui-body leading-relaxed whitespace-pre-wrap break-all text-foreground bg-card">
                        {sec.content.includes("#") ? (
                          <TextWithColorChips text={sec.content} />
                        ) : (
                          sec.content
                        )}
                      </CardContent>
                    </Card>
                  ))}
                </div>
              ) : (
                <Card className="mx-auto max-w-5xl border-border/80 bg-card p-6 font-mono text-ui-body leading-relaxed text-foreground whitespace-pre-wrap break-all shadow-xs">
                  {previewData?.final_prompt || "装配编译中..."}
                </Card>
              )}
            </div>
          </ScrollArea>
        </div>
      </div>
    </div>
  )
}
