import * as React from "react"
import { AspectRatio } from "@/components/ui/aspect-ratio"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Separator } from "@/components/ui/separator"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip"
import {
  Check,
  Copy,
  Image as ImageIcon,
  Layers,
  Lock,
  MapPin,
  Package,
  Sparkles,
  User,
} from "lucide-react"
import { assetKindLabel, assetPromptBadge, assetStateBadge } from "@/lib/novelFlow"
import type { AssetListItem } from "@/types"

const SOURCE_LABEL: Record<AssetListItem["source"], string> = {
  rule: "规则识别",
  model: "模型提取",
  manual: "手动添加",
}

function DetailRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="grid grid-cols-[5rem_1fr] items-baseline gap-2 py-0.5">
      <span className="text-ui-micro text-muted-foreground">{label}</span>
      <span className="text-ui-micro font-medium text-foreground min-w-0 break-words">{value}</span>
    </div>
  )
}

export interface AssetDetailDialogProps {
  /** 当前查看的资产；null 表示弹窗关闭 */
  item: AssetListItem | null
  /** 这一集清单的说明（与条目无关的整集级提示） */
  notes: readonly string[]
  onOpenChange: (open: boolean) => void
}

/**
 * 资产详情弹窗：Shadcn Studio 实体档案检查器 (Inspector) 模式。
 * 包含左侧高分辨率视觉预览与核心档案卡片，右侧分层多维提示词检视与特征锁。
 */
export function AssetDetailDialog({ item, notes, onOpenChange }: AssetDetailDialogProps) {
  const [copiedKey, setCopiedKey] = React.useState<string | null>(null)

  const handleCopy = React.useCallback((key: string, text: string) => {
    if (!text) return
    navigator.clipboard.writeText(text).then(() => {
      setCopiedKey(key)
      setTimeout(() => setCopiedKey(null), 1500)
    })
  }, [])

  const status = item ? assetStateBadge(item) : null
  const promptBadge = item ? assetPromptBadge(item) : null
  const episodesText =
    item && item.episodes.length > 0
      ? `第 ${item.episodes.join("、")} 集`
      : "还没登记集"

  const KindIcon = item
    ? item.kind === "character" || item.kind === "group"
      ? User
      : item.kind === "scene"
        ? MapPin
        : Package
    : Package

  return (
    <Dialog open={item !== null} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-4xl max-h-[88vh] flex flex-col p-0 overflow-hidden">
        {item ? (
          <>
            {/* 顶部标题栏：Shadcn Studio 实体头检视规范 */}
            <DialogHeader className="px-6 py-3.5 border-b border-border/60 bg-muted/20 shrink-0">
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2.5 min-w-0">
                  <div className="size-8 rounded-lg bg-background border border-border/80 flex items-center justify-center text-muted-foreground shadow-2xs shrink-0">
                    <KindIcon className="size-4 text-foreground" />
                  </div>
                  <div className="min-w-0">
                    <DialogTitle className="flex items-center gap-2">
                      <span className="text-ui-title font-semibold text-foreground truncate">
                        {item.name || item.code || "待编号资产"}
                      </span>
                      <Badge variant="outline" size="sm" className="font-mono text-ui-micro bg-background/80">
                        {item.code || "待编号"}
                      </Badge>
                      <Badge variant="secondary" size="sm" className="text-ui-micro font-normal">
                        {assetKindLabel(item.kind)}
                      </Badge>
                    </DialogTitle>
                    <DialogDescription className="text-ui-micro text-muted-foreground mt-0.5">
                      资产视觉档案 · 母图生图词 · 四格拼板/多视角与特征锁检视
                    </DialogDescription>
                  </div>
                </div>

                <div className="flex items-center gap-1.5 shrink-0">
                  {status ? (
                    <Badge variant={status.tone} size="sm">
                      {status.label}
                    </Badge>
                  ) : null}
                  {promptBadge ? (
                    <Badge variant={promptBadge.tone} size="sm">
                      {promptBadge.label}
                    </Badge>
                  ) : null}
                </div>
              </div>
            </DialogHeader>

            {/* 主工作区：左右双栏结构 */}
            <div className="flex-1 overflow-y-auto p-6">
              <div className="grid grid-cols-1 md:grid-cols-[260px_1fr] gap-6">
                {/* 左栏：视觉呈现与基础元数据卡片 */}
                <div className="flex flex-col gap-4">
                  {/* 1:1 视觉图展示框 */}
                  <div className="rounded-xl border border-border/80 overflow-hidden bg-muted/20 shadow-xs">
                    <AspectRatio ratio={1} className="relative w-full overflow-hidden bg-muted/30">
                      {item.has_image || item.image_url ? (
                        <img
                          src={item.image_url || `/assets/ref/${item.code}.png`}
                          alt={item.name}
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <div className="flex h-full w-full flex-col items-center justify-center p-4 text-center">
                          <div className="size-10 rounded-full bg-background border border-border/80 flex items-center justify-center text-muted-foreground shadow-2xs mb-2">
                            <KindIcon className="size-5" />
                          </div>
                          <span className="text-ui-micro font-medium text-foreground">
                            暂无视觉参考图
                          </span>
                          <span className="text-ui-micro text-muted-foreground mt-0.5">
                            可通过 AI 出图或手动上传
                          </span>
                        </div>
                      )}
                    </AspectRatio>
                  </div>

                  {/* 关键元数据清单 */}
                  <div className="rounded-xl border border-border/60 bg-muted/15 p-3.5 space-y-2 text-ui-micro shadow-2xs">
                    <div className="flex items-center justify-between pb-1.5 border-b border-border/40">
                      <span className="text-muted-foreground">资产图号</span>
                      <span className="font-mono font-medium text-foreground">{item.code}</span>
                    </div>
                    <div className="flex items-center justify-between py-1 border-b border-border/40">
                      <span className="text-muted-foreground">来源渠道</span>
                      <span className="font-medium text-foreground">{SOURCE_LABEL[item.source]}</span>
                    </div>
                    <div className="flex items-center justify-between py-1 border-b border-border/40">
                      <span className="text-muted-foreground">首次登场</span>
                      <span className="font-medium text-foreground">{`第 ${item.first_ep} 集`}</span>
                    </div>
                    <div className="flex items-center justify-between py-1 border-b border-border/40">
                      <span className="text-muted-foreground">涉及集数</span>
                      <span className="font-medium text-foreground truncate max-w-[140px] text-right">
                        {episodesText}
                      </span>
                    </div>
                    <div className="flex items-center justify-between pt-1">
                      <span className="text-muted-foreground">生图词状态</span>
                      <span className="font-medium text-foreground">
                        {item.has_prompt ? "已就绪" : "待填词"}
                      </span>
                    </div>
                  </div>
                </div>

                {/* 右栏：4-Tab 多维提示词与设定拆解面板 */}
                <div className="flex flex-col min-w-0">
                  <Tabs defaultValue="prompt" className="w-full flex flex-col gap-4">
                    <TabsList className="grid w-full grid-cols-4 h-8 p-1 bg-muted/60 border border-border/40">
                      <TabsTrigger
                        value="prompt"
                        className="gap-1.5 text-ui-micro font-medium data-[state=active]:bg-background data-[state=active]:text-foreground data-[state=active]:shadow-2xs"
                      >
                        <Sparkles className="size-3 text-muted-foreground" />
                        <span>母图词</span>
                      </TabsTrigger>
                      <TabsTrigger
                        value="views"
                        className="gap-1.5 text-ui-micro font-medium data-[state=active]:bg-background data-[state=active]:text-foreground data-[state=active]:shadow-2xs"
                      >
                        <Layers className="size-3 text-muted-foreground" />
                        <span>多视角</span>
                      </TabsTrigger>
                      <TabsTrigger
                        value="lock"
                        className="gap-1.5 text-ui-micro font-medium data-[state=active]:bg-background data-[state=active]:text-foreground data-[state=active]:shadow-2xs"
                      >
                        <Lock className="size-3 text-muted-foreground" />
                        <span>外观锁</span>
                      </TabsTrigger>
                      <TabsTrigger
                        value="basic"
                        className="gap-1.5 text-ui-micro font-medium data-[state=active]:bg-background data-[state=active]:text-foreground data-[state=active]:shadow-2xs"
                      >
                        <User className="size-3 text-muted-foreground" />
                        <span>全档案</span>
                      </TabsTrigger>
                    </TabsList>

                    {/* Tab 1: 母图提示词 */}
                    <TabsContent value="prompt" className="space-y-3 mt-0">
                      <div className="rounded-xl border border-border/60 bg-muted/20 p-4 space-y-2.5">
                        <div className="flex items-center justify-between">
                          <span className="text-ui-label font-medium text-foreground flex items-center gap-1.5">
                            <Sparkles className="size-3.5 text-primary" />
                            母图生图提示词 (Master Prompt)
                          </span>
                          {item.master_prompt ? (
                            <Tooltip>
                              <TooltipTrigger asChild>
                                <Button
                                  size="xs"
                                  variant="ghost"
                                  onClick={() => handleCopy("master", item.master_prompt || "")}
                                  className="h-7 px-2 text-ui-micro gap-1 text-primary hover:bg-primary/10 cursor-pointer"
                                >
                                  {copiedKey === "master" ? (
                                    <>
                                      <Check className="size-3 text-success-strong" />
                                      <span>已复制</span>
                                    </>
                                  ) : (
                                    <>
                                      <Copy className="size-3" />
                                      <span>复制提示词</span>
                                    </>
                                  )}
                                </Button>
                              </TooltipTrigger>
                              <TooltipContent>复制完整生图词至剪贴板</TooltipContent>
                            </Tooltip>
                          ) : null}
                        </div>
                        {item.master_prompt ? (
                          <div className="rounded-lg bg-card border border-border/50 p-3.5 text-ui-micro font-mono text-foreground/90 whitespace-pre-wrap leading-relaxed max-h-64 overflow-y-auto shadow-2xs">
                            {item.master_prompt}
                          </div>
                        ) : (
                          <div className="rounded-lg bg-card/40 border border-dashed border-border/60 p-6 text-center text-ui-label text-muted-foreground">
                            {item.description || item.purpose
                              ? `未生成独立母图提示词，当前将使用资产描述：「${item.description || item.purpose}」作为生图底词`
                              : "暂无视觉外观设定，建议点击「编辑」补充设定或使用 AI 生成"}
                          </div>
                        )}
                        {item.prompt_updated_at ? (
                          <p className="text-ui-micro text-muted-foreground/70">
                            提示词更新时间：{item.prompt_updated_at}
                          </p>
                        ) : null}
                      </div>
                    </TabsContent>

                    {/* Tab 2: 四格/多视角 */}
                    <TabsContent value="views" className="space-y-3 mt-0">
                      <div className="rounded-xl border border-border/60 bg-muted/20 p-4 space-y-2.5">
                        <div className="flex items-center justify-between">
                          <span className="text-ui-label font-medium text-foreground flex items-center gap-1.5">
                            <Layers className="size-3.5 text-primary" />
                            四格拼板 / 三视图提示词 (Multi-View)
                          </span>
                          {item.four_panel_prompt ? (
                            <Tooltip>
                              <TooltipTrigger asChild>
                                <Button
                                  size="xs"
                                  variant="ghost"
                                  onClick={() => handleCopy("views", item.four_panel_prompt || "")}
                                  className="h-7 px-2 text-ui-micro gap-1 text-primary hover:bg-primary/10 cursor-pointer"
                                >
                                  {copiedKey === "views" ? (
                                    <>
                                      <Check className="size-3 text-success-strong" />
                                      <span>已复制</span>
                                    </>
                                  ) : (
                                    <>
                                      <Copy className="size-3" />
                                      <span>复制视角词</span>
                                    </>
                                  )}
                                </Button>
                              </TooltipTrigger>
                              <TooltipContent>复制多视角拼板提示词</TooltipContent>
                            </Tooltip>
                          ) : null}
                        </div>
                        {item.four_panel_prompt ? (
                          <div className="rounded-lg bg-card border border-border/50 p-3.5 text-ui-micro font-mono text-foreground/90 whitespace-pre-wrap leading-relaxed max-h-64 overflow-y-auto shadow-2xs">
                            {item.four_panel_prompt}
                          </div>
                        ) : (
                          <div className="rounded-lg bg-card/40 border border-dashed border-border/60 p-6 text-center text-ui-label text-muted-foreground">
                            {item.kind === "prop"
                              ? "道具类资产通常不采用人物四格板规范，以母图与特写图为主"
                              : item.kind === "group"
                                ? "群像类资产按 references/asset-prompts.md 采用 3 格横拼 16:9 制式"
                                : "暂无多视角拼板提示词"}
                          </div>
                        )}
                      </div>
                    </TabsContent>

                    {/* Tab 3: 外观锁/音色 */}
                    <TabsContent value="lock" className="space-y-3 mt-0">
                      <div className="rounded-xl border border-border/60 bg-muted/20 p-4 space-y-3">
                        <div className="space-y-2">
                          <div className="flex items-center justify-between">
                            <span className="text-ui-label font-medium text-foreground flex items-center gap-1.5">
                              <Lock className="size-3.5 text-primary" />
                              英文外观特征锁 (Appearance Lock)
                            </span>
                            {item.appearance_lock ? (
                              <Tooltip>
                                <TooltipTrigger asChild>
                                  <Button
                                    size="xs"
                                    variant="ghost"
                                    onClick={() => handleCopy("lock", item.appearance_lock || "")}
                                    className="h-7 px-2 text-ui-micro gap-1 text-primary hover:bg-primary/10 cursor-pointer"
                                  >
                                    {copiedKey === "lock" ? (
                                      <>
                                        <Check className="size-3 text-success-strong" />
                                        <span>已复制</span>
                                      </>
                                    ) : (
                                      <>
                                        <Copy className="size-3" />
                                        <span>复制外观锁</span>
                                      </>
                                    )}
                                  </Button>
                                </TooltipTrigger>
                                <TooltipContent>复制外观锁定词</TooltipContent>
                              </Tooltip>
                            ) : null}
                          </div>
                          {item.appearance_lock ? (
                            <div className="rounded-lg bg-card border border-border/50 p-3.5 text-ui-micro font-mono text-foreground/90 whitespace-pre-wrap leading-relaxed max-h-40 overflow-y-auto shadow-2xs">
                              {item.appearance_lock}
                            </div>
                          ) : (
                            <p className="text-ui-micro text-muted-foreground">暂无独立英文外观锁</p>
                          )}
                        </div>

                        {item.h3_sentence ? (
                          <div className="space-y-1.5 pt-2 border-t border-border/40">
                            <span className="text-ui-label font-medium text-foreground">
                              {item.kind === "character" ? "音色定义" : "空间/形态锚定"}
                            </span>
                            <p className="text-ui-micro font-mono text-foreground/80 bg-card p-2.5 rounded-lg border border-border/40 shadow-2xs">
                              {item.h3_sentence}
                            </p>
                          </div>
                        ) : null}
                      </div>
                    </TabsContent>

                    {/* Tab 4: 全档案 */}
                    <TabsContent value="basic" className="space-y-3 mt-0">
                      <div className="rounded-xl border border-border/60 bg-muted/20 p-4 flex min-w-0 flex-col gap-2 shadow-2xs">
                        <DetailRow label="资产图号" value={item.code} />
                        <DetailRow label="资产类别" value={assetKindLabel(item.kind)} />
                        <DetailRow label="别名" value={item.aliases.length > 0 ? item.aliases.join("、") : "—"} />
                        <DetailRow label="定位用途" value={item.purpose || "—"} />
                        <DetailRow label="视觉描述" value={item.description || "—"} />
                        <DetailRow label="涉及集数" value={episodesText} />
                        <DetailRow label="首次登场" value={`第 ${item.first_ep} 集`} />
                        <DetailRow label="来源渠道" value={SOURCE_LABEL[item.source]} />
                        <DetailRow label="视觉成图" value={item.has_image ? "已生成参考图" : "未生成"} />

                        {notes.length > 0 ? (
                          <div className="flex min-w-0 flex-col gap-1 pt-2 border-t border-border/50 mt-1">
                            <span className="text-ui-micro text-muted-foreground font-medium">本集说明</span>
                            {notes.map((note, index) => (
                              <p key={index} className="text-ui-micro min-w-0 break-words text-muted-foreground">
                                {`· ${note}`}
                              </p>
                            ))}
                          </div>
                        ) : null}
                      </div>
                    </TabsContent>
                  </Tabs>
                </div>
              </div>
            </div>

            <DialogFooter className="px-6 py-3 border-t border-border/60 bg-muted/20 sm:justify-end items-center shrink-0">
              <Button variant="outline" size="sm" onClick={() => onOpenChange(false)} className="cursor-pointer">
                关闭
              </Button>
            </DialogFooter>
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  )
}
