# 章节工作台（Chapter Workbench）重构施工蓝图 v2

> 适用范围：`frontend/src/index.css`、`OneClickShell.tsx`、`ChapterTablePanel.tsx`、`ChapterMiniOutline.tsx`、`WorkbenchInspector.tsx`、`ScriptReader.tsx`、`AssetGalleryPanel.tsx`、`AssetShowcaseCard.tsx`、`AssetInspectorDetail.tsx`、`StoryboardFilmStrip.tsx`、`StoryboardBoard.tsx`、`StoryboardSegmentInspector.tsx`。
> 本版重点纠偏上一轮落地后暴露的 6 项视觉退化，全部对标行业成熟音视频/剧作工作台（Linear / Final Draft / Runway / 即梦 / Premiere / Frame.io）。

---

## 0. 上轮方案导致“视觉效果变差”的 6 个直接原因（必读避坑）

1. **三栏悬浮圆角框套娃（Box-in-Box Fatigue）**：`OneClickShell` 外层 `p-3` 灰缝里嵌套 3 个 `rounded-lg border` 大容器，内部又嵌段卡/镜头卡/检查器卡，全屏横向出现 5 层圆角描边，界面碎裂且浪费 `44px` 宽度。
   - **行业正解**：改用 **Docked Split-Pane（无缝贴合分栏）**——左大纲（`bg-sidebar border-r`）、中画布（`bg-background`）、右检查器（`bg-sidebar border-l`）**零间距拼接（`gap-0`，无外 `rounded-lg` 与 `p-3` 缝隙）**。
2. **剧本对白变“彩色小药丸墙”**：`ScriptReader` 把 `（内心）叶飞（咬牙）：` 拆成每行开头一枚亮蓝框 `[内心]`，15 行对白连着 15 个边框标签，严重打断扫读流畅度。
   - **行业正解（Final Draft / Arc Studio）**：**正文阅读器禁止加边框药丸**。角色名加粗，发声方式与情绪（`内心 · 咬牙`）改为行内 `text-ui-micro text-muted-foreground` 纯文本轻注；`【场景】` 用一行通栏轻底横条（`bg-muted/70 rounded`）承载 `#1 地点 · 时间`。
3. **资产网格洗成“一片苍白死灰”且主按钮颠倒**：13 张无图卡的 `AI 出图` 被褪成白底细线按钮，整屏毫无视觉抓手；同时 `0/13` 尚未出图时，`一键出图 (13)` 却被弱化为白底描边，把 `下一步：规划分镜` 放成唯一实心黑按钮，误导跳过出图。
   - **行业正解（Runway / 即梦资产库）**：
     - 缩略图使用更紧凑的 `aspect-[4/3]`（避免 1:1 大空白占位占满首屏），卡内待出图态保留轻量聚焦的 `出图`（`bg-primary` 小按钮仅在无图可立即出图时高亮，提示词缺失时自动降为禁用描边），去掉每卡底栏多余的 `基础设定` 文字行（卡面只留：`[名称 + 状态圆点]` + `[2行提示词预览]` + `[Hover/底栏微图标]`）。
     - **工具栏动态主按钮**：当本章仍有待出图资产且至少 1 项提示词就绪时，`一键出图` 为 `variant="default"` 主按钮，`下一步：规划分镜` 为 `variant="outline"`；出图完成或无待出图项时，`下一步：规划分镜` 升为主按钮。
4. **分镜段卡“6 个白框叠罗汉” + `3s` 孤岛化**：去掉外层灰井后，5 个镜头变成了 5 个一模一样的独立圆角白框；`3s` 被 `justify-between` 甩到屏幕最右侧 700px 外；蓝色左框台词块像系统告警条。
   - **行业正解（即梦 / Boords / Premiere 分镜表）**：段卡内改用**一体式分割表（`rounded-lg border border-border overflow-hidden divide-y divide-border/70`，不再为每个镜头单独画圆角框）**；把 `镜 1 · 全景 · 推镜 · 3s` **紧凑聚合在左侧标题同组**（禁用 `justify-between` 甩远）；台词用克制中性引线 `border-l-2 border-foreground/25 bg-muted/40`。
5. **底部胶片条从“媒体时间轴”退化成“红框 Excel 格子”**：浅灰底框内塞黑底 `15s` 小角标 + 整排红字 `待重编`，廉价且刺眼。
   - **行业正解（Frame.io / CapCut / DaVinci）**：回归**暗色媒体托盘（Dark Media Tray）**：胶片条容器底色用 `--stage`（`#141417`），单帧底槽用 `--stage-muted`（`#222227`）+ `--stage-border`（`#34343B`），当前聚焦帧用高对比白边 `ring-1 ring-stage-foreground/70 border-stage-foreground`，状态只用右上角 `6px` 语义圆点 + 底部克制文字，不再用整排红框。
6. **右检查器总览态“三重信息重复” & 详情态下半截留白**：`2×2 KPI 方框` + `4 枚彩色门禁药丸` + `人工核验列表` 把同一批数字重复写 3 遍；分镜未编译提示词缩成 34px 一行，下方空出一大块。
   - **行业正解（Figma / Linear Inspector）**：总览态**删除 `2×2 KPI 方框` 与彩色药丸**，收拢为清晰的 3 组平铺列表：`当前阶段` + `本章门禁（4 行紧凑对齐：指标名左对齐 + 状态点与真实值右对齐）` + `需要处理` + `人工核验`；对象详情态提示词只读区加 `min-h-[140px]` 保持视觉重心稳定。

---

## 1. UX 优化清单（怎么改 + 解决什么体验问题）

1. **贴合式三栏工作台骨架（替代悬浮三白卡）**
   - **怎么改**：`OneClickShell` 工作台内容容器去掉 `p-2.5 xl:p-3`，改为 `p-0`；`ChapterTablePanel` 三栏容器去掉 `gap-2.5`，左 `ChapterMiniOutline` 用 `bg-sidebar border-r border-border rounded-none`（`w-[232px] 2xl:w-[248px]`），中画布用 `bg-background rounded-none border-0`，右 `WorkbenchInspector` 用 `bg-sidebar border-l border-border rounded-none`（`w-[296px] 2xl:w-[316px]`）。
   - **解决什么问题**：消除 5 层嵌套圆角边框与 44px 无效缝隙，建立稳定的专业桌面 IDE/NLE 分区感。

2. **剧本正文去“药丸噪点”，对照模式统一素净纸面**
   - **怎么改**：`ScriptReader` 中 `dialogue` 行的 `modeTag` 和 `emotionTag` 去除带边框蓝底药丸，改为角色名后紧跟 `text-ui-micro text-muted-foreground` 纯文本标注（例：`叶飞  内心 · 咬牙：`）；`scene` 行改用 `rounded bg-muted/70 px-2.5 py-1` 轻通栏条（`#1 场景名`）；`对照` 模式取消左栏 `bg-canvas/50` 半灰背景，双栏同为 `bg-background` 用 `border-r` 分隔，各自内距 `px-6 py-5`。
   - **解决什么问题**：消除蓝框药丸对长文审读的视觉干扰与阴阳割裂感。

3. **资产网格卡减负至 `4:3` 比例 + 工具栏动态主按钮**
   - **怎么改**：`AssetShowcaseCard` 媒体框由 `aspect-square` 改为 `aspect-[4/3]`（减少无图空白面积）；卡底信息区删除冗余 `CardFooter` 文字行（`基础设定`）与状态药丸，改在名称右侧放单枚 `8px` 状态圆点（Hover Tooltip 显示状态详情），Copy / 更多菜单收入卡片右上/底角紧凑微图标；`AssetGalleryPanel` 工具栏当 `counts.hasImages < counts.total` 且存在可出图项时，`一键出图` 设为 `variant="default"` 主按钮，`下一步：规划分镜` 改为 `variant="outline"`。
   - **解决什么问题**：首屏多展示一行资产、消除 13 张空卡苍白感与按钮主次倒置。

4. **分镜段卡改为“一体式分割表” + `3s` 就近对齐 + 暗色胶片轨**
   - **怎么改**：段卡头与控制栏精简后，将段标题下 `视听镜头与台词拆解` 内的 5 个独立白框改为 `rounded-lg border border-border overflow-hidden divide-y divide-border/70` 一体式列表；镜头行左侧 `16:9` 缩略图使用暗色帧位 `bg-stage-muted`；将时长 `{shotDur}s` 从 `justify-between` 最右端拉回镜号/景别/运镜紧邻处（`镜 1 · 全景 · 推镜 · 3s`）；台词块改为 `border-l-2 border-foreground/25 bg-muted/40`；`StoryboardFilmStrip` 底轨切换为 `bg-stage` 暗色托盘 + `bg-stage-muted` 暗色帧槽。
   - **解决什么问题**：解决镜头框套娃、时长视觉孤岛以及胶片条像白格贴黑贴纸的廉价感。

5. **右检查器砍掉重复 KPI 方框，统一紧凑对齐列表**
   - **怎么改**：`WorkbenchInspector` 总览模式移除 `KpiCell` 2×2 四格卡与彩色门禁药丸块，恢复「`本章门禁`（4 行左名右值对齐列表，保留 `8/13` 等真实数值）」+「`需要处理`」+「`人工核验`」；`StoryboardSegmentInspector` 只读提示词区设 `min-h-[140px]`。
   - **解决什么问题**：消灭同一数字写三遍的视觉噪音，同时保证 `workbenchZones.test.tsx` 断言 100% 稳定。

---

## 2. Design Tokens（精确色值与编译门禁）

> **编译门禁（`pnpm run build` -> `style:check`）**：业务 `.ts/.tsx` 严禁裸字号（`text-xs`/`text-sm`）与调色板类名（`zinc-*`/`slate-*`/`blue-*`）。全部精确色值仅配置于 `frontend/src/index.css`。

### 2.1 表面与语义色阶（`frontend/src/index.css` 增补/锁定）

| 语义令牌 (`@theme inline`) | 类名 | Light (`oklch` / `#Hex`) | Dark (`oklch` / `#Hex`) | 用途 |
| :--- | :--- | :--- | :--- | :--- |
| `--color-sidebar` | `bg-sidebar` | `oklch(0.98 0.002 260)` / `#F8F8FA` | `oklch(0.175 0 0)` / `#111111` | 最左导航轨、左章节大纲、右检查器（贴边不分缝） |
| `--color-canvas` | `bg-canvas` | `oklch(0.968 0.002 260)` / `#F5F5F7` | `oklch(0.115 0 0)` / `#050505` | 单栏剧本阅读井衬底、资产网格背景井 |
| `--color-background` / `--color-card` | `bg-background` / `bg-card` | `oklch(1 0 0)` / `#FFFFFF` | `oklch(0.145 0 0)` / `#0A0A0A` | 中央主画布、纸张卡、资产卡、分镜段卡 |
| `--color-muted` | `bg-muted` | `oklch(0.967 0 0)` / `#F4F4F5` | `oklch(0.24 0 0)` / `#202024` | 剧本场景标题条、台词引线底、筛选底槽 |
| `--color-border` | `border-border` | `oklch(0.918 0.002 260)` / `#E4E4E7` | `oklch(0.269 0 0)` / `#262626` | 1px 贴合分栏分割线、卡片与表格细线 |
| `--color-stage` | `bg-stage` | `oklch(0.19 0.006 285)` / `#141417` | `oklch(0.12 0 0)` / `#08080A` | 底部胶片条托盘背景、视频播放器底 |
| `--color-stage-muted` *(新增)* | `bg-stage-muted` | `oklch(0.25 0.007 285)` / `#222227` | `oklch(0.19 0.006 285)` / `#141417` | 胶片条单帧槽、未出图 `16:9` 镜头帧位 |
| `--color-stage-border` *(新增)* | `border-stage-border` | `oklch(0.33 0.008 285)` / `#34343B` | `oklch(0.28 0.006 285)` / `#27272D` | 胶片帧暗色描边 |
| `--color-stage-foreground` | `text-stage-foreground` | `oklch(0.967 0 0)` / `#F4F4F5` | `oklch(0.967 0 0)` / `#F4F4F5` | 暗色托盘与暗色帧位内文字/激活描边 |
| `--color-primary` | `bg-primary` | `oklch(0.21 0.006 285)` / `#18181B` | `oklch(0.985 0 0)` / `#FAFAFA` | 唯一主推进按钮、聚焦强调 |
| `--color-foreground` / `muted-foreground` | `text-foreground` / `text-muted-foreground` | `#09090B` / `#71717A` | `#FAFAFA` / `#A1A1AA` | 主正文与次级标注 |
| `--color-success-strong` / `destructive-strong` / `info-strong` | 语义文字 | `#15803D` / `#B91C1C` / `#1D4ED8` | `#49B96D` / `#EA6E63` / `#3CA9EE` | 状态文字与小圆点（禁止铺大面积高饱和底） |

### 2.2 字体、圆角与间距刻度

- **字号四档**（与 `index.css` 一致）：`text-ui-title` (22px/1.25; compact 18px)、`text-ui-body` (15px/1.7; compact 14px)、`text-ui-label` (13px/1.5; compact 12px)、`text-ui-micro` (11px/1rem，配合 `font-mono tabular-nums`)。
- **圆角**：三栏外框 `rounded-none`（贴边无缝）；主内容卡片（资产卡、分镜段卡、镜头列表框、剧本纸卡）`rounded-lg` (8px)；按钮/输入框/胶片帧 `rounded-md` (6px)；筛选胶囊与步进器 `rounded-full`。
- **间距**：三栏容器 `gap-0`；工作台页头 `px-5 py-2.5`；筛选/控制条 `px-5 py-2`；镜头分割表内每行 `p-3 gap-3`；检查器分区 `px-3.5 py-2.5`。

---

## 3. 布局骨架树（Docked Split-Pane 贴合式架构）

```tsx
<SidebarProvider className="flex h-dvh min-h-0 w-full overflow-hidden bg-background text-foreground">
  <WorkbenchSidebar /* w-14 shrink-0 bg-sidebar border-r border-border */ />
  <SidebarInset className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
    <header className="flex h-12 shrink-0 items-center gap-2 border-b border-border bg-card px-3">
      <Breadcrumb />
      <div className="hidden min-w-0 flex-1 justify-center px-2 xl:flex">
        <DetailStageStepper />
      </div>
      <div className="flex shrink-0 items-center gap-2">{headerActions}</div>
    </header>

    {/* 去掉 p-3 与外缝隙：三栏贴边无缝拼接 */}
    <div className="workbench-canvas flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-background">
      <div className="flex min-h-0 min-w-0 flex-1 flex-col p-0">
        {/* ChapterTablePanel: 三栏零间隙贴合 */}
        <div className="flex min-h-0 flex-1 gap-0">
          {/* 1. 左章节大纲：bg-sidebar + border-r，无外圆角 */}
          <ChapterMiniOutline /* className="hidden w-[232px] 2xl:w-[248px] shrink-0 flex-col border-r border-border bg-sidebar xl:flex" */ />

          {/* 2. 中央主舞台：bg-background，无外圆角与外框 */}
          <main className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-background">
            {/* Stage 页头：标题 + 唯一状态徽标 + 右侧主推进 CTA */}
            <div className="hidden shrink-0 items-center justify-between gap-3 border-b border-border px-5 py-2.5 xl:flex">
              <div className="flex min-w-0 items-center gap-2">
                <h1 className="truncate text-ui-title font-bold tracking-tight">第 {currentEp} 章 · {title}</h1>
              </div>
              <div className="flex shrink-0 items-center gap-2">{/* 阶段主按钮 */}</div>
            </div>

            {/* Stage 1 (Script): */}
            {/* - script: ScriptSceneNav + bg-canvas ScrollArea > max-w-[74ch] mx-auto my-5 rounded-lg border bg-card px-8 py-6 */}
            {/* - compare: grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[minmax(0,45fr)_minmax(0,55fr)] divide-x divide-border */}

            {/* Stage 2 (Assets): */}
            {/* - ScrollArea bg-canvas > p-4 pb-24 > grid grid-cols-[repeat(auto-fill,minmax(204px,1fr))] gap-3 */}

            {/* Stage 3 (Storyboard): */}
            {/* - ScrollArea bg-canvas > max-w-[1200px] mx-auto p-4 space-y-4 */}
            {/*   - 段卡: rounded-lg border bg-card p-4 > 段头 + 概要 + <div className="divide-y divide-border/70 rounded-lg border border-border overflow-hidden">镜头行</div> */}
            {/* - Docked Dark Filmstrip: StoryboardFilmStrip (bg-stage border-t border-stage-border) + 底部回填条 */}
          </main>

          {/* 3. 右侧检查器：bg-sidebar + border-l，无外圆角 */}
          <WorkbenchInspector /* className="hidden w-[296px] 2xl:w-[316px] shrink-0 flex-col border-l border-border bg-sidebar xl:flex" */ />
        </div>
      </div>
    </div>
    <TaskDock />
  </SidebarInset>
</SidebarProvider>
```

---

## 4. 标杆组件（Golden Sample）

### 4.1 资产卡片 `AssetShowcaseCard.tsx`（4:3 紧凑比例 + 单状态圆点 + 聚焦对比度）

```tsx
import * as React from "react"
import {
  Check,
  Copy,
  FileText,
  MapPin,
  Maximize2,
  MoreHorizontal,
  Package,
  RefreshCw,
  Sparkles,
  Upload,
  User,
} from "lucide-react"

import { TooltipHint } from "@/components/common/TooltipHint"
import { AspectRatio } from "@/components/ui/aspect-ratio"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Spinner } from "@/components/ui/spinner"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { assetPromptBadge } from "@/lib/novelFlow"
import { plainPromptText } from "@/lib/promptText"
import { cn } from "@/lib/utils"
import type { AssetListItem } from "@/types"

const KIND_META = {
  character: { icon: User, label: "角色" },
  group: { icon: User, label: "群像" },
  scene: { icon: MapPin, label: "场景" },
  prop: { icon: Package, label: "道具" },
} as const

export interface AssetShowcaseCardProps {
  item: AssetListItem
  selected: boolean
  isGenerating: boolean
  canRun: boolean
  isCopied: boolean
  registerFileInput: (code: string, el: HTMLInputElement | null) => void
  openFilePicker: (code: string) => void
  onSelect?: (item: AssetListItem) => void
  onOpenDetail: (item: AssetListItem) => void
  onLightbox: (item: AssetListItem) => void
  onGenerate: (item: AssetListItem) => void
  onUpload: (item: AssetListItem, file: File) => void
  onCopyPrompt: (item: AssetListItem) => void
}

export function AssetShowcaseCard({
  item,
  selected,
  isGenerating,
  canRun,
  isCopied,
  registerFileInput,
  openFilePicker,
  onSelect,
  onOpenDetail,
  onLightbox,
  onGenerate,
  onUpload,
  onCopyPrompt,
}: AssetShowcaseCardProps) {
  const imageSrc = item.image_url?.trim() || ""
  const kindMeta = KIND_META[item.kind] ?? KIND_META.prop
  const KindIcon = kindMeta.icon
  const promptBadge = assetPromptBadge(item)
  const masterPrompt = plainPromptText(item.master_prompt)
  const hasMasterPrompt = Boolean(masterPrompt)
  const promptReady = Boolean(item.has_prompt) && !item.prompt_baseline
  const generateDisabled = isGenerating || !canRun || !promptReady
  const generateHint = item.prompt_baseline
    ? "这是基线占位，先重新提取/手工补全资产提示词再出图"
    : !item.has_prompt
      ? "请先生成资产提示词"
      : undefined

  return (
    <Card
      role={onSelect ? "button" : undefined}
      tabIndex={onSelect ? 0 : undefined}
      onClick={(event) => {
        if ((event.target as HTMLElement).closest("button, a, input")) return
        onSelect?.(item)
      }}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault()
          onSelect?.(item)
        }
      }}
      className={cn(
        "group flex flex-col overflow-hidden rounded-lg border border-border bg-card shadow-2xs transition-all duration-150 hover:border-foreground/30 hover:shadow-sm",
        onSelect && "cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-ring",
        selected && "border-primary ring-1 ring-primary",
      )}
    >
      <AspectRatio ratio={4 / 3} className="relative w-full overflow-hidden border-b border-border/70 bg-muted/60">
        {imageSrc ? (
          <>
            <img
              src={imageSrc}
              alt={item.name}
              loading="lazy"
              onClick={() => onLightbox(item)}
              className="size-full cursor-pointer object-cover transition-transform duration-300 ease-out group-hover:scale-105"
            />
            <div className="absolute inset-0 flex flex-col justify-between bg-background/85 p-2 opacity-0 backdrop-blur-xs transition-opacity duration-150 group-hover:opacity-100">
              <div className="flex justify-end">
                <Button
                  size="icon-xs"
                  variant="secondary"
                  aria-label={`放大查看 ${item.name}`}
                  onClick={() => onLightbox(item)}
                  className="size-6 border border-border bg-card shadow-2xs"
                >
                  <Maximize2 className="size-3" />
                </Button>
              </div>
              <div className="flex items-center justify-center gap-1.5">
                <Button
                  size="xs"
                  variant="outline"
                  disabled={isGenerating || !canRun}
                  onClick={() => onGenerate(item)}
                  className="h-6.5 gap-1 bg-card px-2 text-ui-micro shadow-2xs"
                >
                  {isGenerating ? <Spinner className="size-3" /> : <RefreshCw className="size-3" />}
                  <span>换一版</span>
                </Button>
                <Button
                  size="xs"
                  variant="outline"
                  onClick={() => openFilePicker(item.code)}
                  className="h-6.5 gap-1 bg-card px-2 text-ui-micro shadow-2xs"
                >
                  <Upload className="size-3" />
                  <span>替换</span>
                </Button>
              </div>
            </div>
          </>
        ) : (
          <div className="flex size-full flex-col items-center justify-center gap-2 p-3 text-center">
            <div className="flex size-8 items-center justify-center rounded-full border border-border/80 bg-card text-muted-foreground">
              <KindIcon className="size-4" />
            </div>
            <div className="flex items-center gap-1.5">
              <TooltipHint hint={generateHint}>
                <span className={cn("inline-flex", generateDisabled && "cursor-not-allowed")}>
                  <Button
                    size="xs"
                    variant={promptReady ? "default" : "outline"}
                    disabled={generateDisabled}
                    onClick={(event) => {
                      event.stopPropagation()
                      onGenerate(item)
                    }}
                    className="h-6.5 gap-1 px-2.5 text-ui-micro font-medium"
                  >
                    {isGenerating ? <Spinner className="size-3" /> : <Sparkles className="size-3" />}
                    <span>{isGenerating ? "生成中" : "AI 出图"}</span>
                  </Button>
                </span>
              </TooltipHint>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    size="icon-xs"
                    variant="outline"
                    aria-label={`上传 ${item.name} 参考图`}
                    onClick={(event) => {
                      event.stopPropagation()
                      openFilePicker(item.code)
                    }}
                    className="size-6.5 bg-card text-muted-foreground hover:text-foreground"
                  >
                    <Upload className="size-3" />
                  </Button>
                </TooltipTrigger>
                <TooltipContent>上传本地图片</TooltipContent>
              </Tooltip>
            </div>
          </div>
        )}

        <div className="pointer-events-none absolute top-2 left-2">
          <Badge variant="secondary" size="sm" className="gap-1 border border-border/60 bg-card/90 text-ui-micro font-normal text-foreground shadow-2xs">
            <KindIcon className="size-2.5" />
            <span>{kindMeta.label}</span>
          </Badge>
        </div>
        <span className="pointer-events-none absolute top-2 right-2 rounded bg-card/90 px-1.5 py-0.5 font-mono text-ui-micro text-muted-foreground shadow-2xs">
          {item.code}
        </span>

        <input
          type="file"
          accept="image/*"
          ref={(el) => registerFileInput(item.code, el)}
          className="hidden"
          onChange={(event) => {
            const file = event.target.files?.[0]
            if (file) onUpload(item, file)
          }}
        />
      </AspectRatio>

      <div className="flex flex-1 flex-col gap-1.5 p-2.5">
        <div className="flex items-center justify-between gap-1.5">
          <TooltipHint hint={item.name}>
            <button
              type="button"
              onClick={() => onOpenDetail(item)}
              className="min-w-0 cursor-pointer truncate text-left text-ui-label font-semibold text-foreground hover:underline"
            >
              {item.name}
            </button>
          </TooltipHint>

          <div className="flex shrink-0 items-center gap-1">
            <TooltipHint hint={item.prompt_baseline ? "基线占位" : promptBadge.label}>
              <span
                aria-label={item.prompt_baseline ? "基线占位" : promptBadge.label}
                className={cn(
                  "size-2 shrink-0 rounded-full",
                  item.prompt_baseline
                    ? "bg-destructive"
                    : promptBadge.tone === "success"
                      ? "bg-success"
                      : "bg-muted-foreground/40",
                )}
              />
            </TooltipHint>
            <Button
              size="icon-xs"
              variant="ghost"
              aria-label={hasMasterPrompt ? `复制 ${item.name} 提示词` : `复制 ${item.name} 描述`}
              onClick={() => onCopyPrompt(item)}
              className="size-5 text-muted-foreground hover:text-foreground"
            >
              {isCopied ? <Check className="size-3 text-success-strong" /> : <Copy className="size-3" />}
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button size="icon-xs" variant="ghost" aria-label="更多操作" className="size-5 text-muted-foreground hover:text-foreground">
                  <MoreHorizontal className="size-3" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-32">
                <DropdownMenuItem onClick={() => onOpenDetail(item)}>
                  <FileText className="mr-2 size-3.5" />
                  <span>查看档案</span>
                </DropdownMenuItem>
                <DropdownMenuItem onClick={() => openFilePicker(item.code)}>
                  <Upload className="mr-2 size-3.5" />
                  <span>上传图片</span>
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </div>

        <p
          onClick={() => onCopyPrompt(item)}
          title={hasMasterPrompt ? "点击复制母图提示词" : "点击复制视觉描述"}
          className="line-clamp-2 cursor-pointer text-ui-micro leading-relaxed text-muted-foreground transition-colors hover:text-foreground"
        >
          {masterPrompt || item.description || item.purpose || "暂无视觉描述"}
        </p>
      </div>
    </Card>
  )
}
```

### 4.2 暗色胶片轨单帧规则（`StoryboardFilmStrip.tsx` 核心片段）

```tsx
<div className={cn("shrink-0 px-3 py-2", dock ? "border-t border-stage-border bg-stage text-stage-foreground" : "border-b border-border bg-card")}>
  {/* 单帧按钮保留 w-[104px] */}
  <button
    className={cn(
      "group w-[104px] shrink-0 cursor-pointer overflow-hidden rounded-md border bg-stage-muted text-left transition-all",
      activeId === seg.segment_id
        ? "border-stage-foreground ring-1 ring-stage-foreground/70 opacity-100"
        : "border-stage-border opacity-80 hover:opacity-100",
    )}
  >
    <div className="relative aspect-video overflow-hidden bg-stage">
      {/* 无图时居中显示序号 + 底部右下角 {seconds}s；右上角 6px 状态圆点 */}
    </div>
    <div className="flex items-center justify-between gap-1 px-1.5 py-1">
      <span className="text-ui-micro text-stage-foreground/85">{STATE_LABEL[state]}</span>
      <span className="text-ui-micro shrink-0 font-mono text-stage-foreground/60">{seg.shot_count ? `${seg.shot_count} 镜` : ""}</span>
    </div>
  </button>
</div>
```

> 注：需同步更新 `storyboardFilmStrip.test.tsx` 中若对浅色边框类的旧断言（该单测目前断言 `w-[104px]`、`border-destructive`、`border-success`、`ring-primary`，若保留测试兼容可将选中态设为 `border-primary ring-1 ring-primary` + 状态微边框 `border-destructive/40` / `border-success/40` 叠加在 `bg-stage-muted` 暗色帧槽上）。

---

## 5. 状态与逻辑保护清单

### 5.1 三态样式标准（Loading / Empty / Disabled）

- **Loading 态**：全屏读取用 `<Spinner className="size-6 text-primary" />` + `text-ui-label text-muted-foreground`；分镜阶段**在 `storyboardLoading || !storyboardSettled` 时绝对禁止渲染「一键生成分镜与提示词」**；行内操作按钮置 `disabled` 并内置 `<Spinner className="size-3" />`。
- **Empty / Error 态**：空态走 `<StageEmpty>`（一屏最多 1 个 primary 按钮）；筛选无结果给 `outline` 重置；生成失败保留 `bg-destructive/5` + `text-destructive-strong`。
- **Disabled 态**：需展示禁用原因的按钮必须外包 `<TooltipHint hint={reason}><span className={cn("inline-flex", disabled && "cursor-not-allowed")}><Button disabled={disabled} /></span></TooltipHint>`。

### 5.2 100% 保留的状态变量、事件与接口逻辑

1. **URL 单一真源路由**：`OneClickShell` / `NovelFlowPage` / `ChapterTablePanel` 中的 `novelUiState`、`detailLocation`、`commitDetail(patch, mode)`（换章 `push`，切换阶段/视图 `replace`）、`stageTabsExternal`、`onStageMetaChange`、`focusTarget` + `onFocusConsumed`。
2. **`ChapterTablePanel` 内部状态与派生判据**：
   - `sourceCache` / `sourceLoading` / `scriptCache` / `scriptLoadFailedEp` / `storyboardView` / `storyboardSettled` / `storyboardViewSeqRef` / `autoCompileKeyRef` / `localAssets` / `assetsLoading`。
   - `showsCanvas` 与 `forceCanvasEp`（**禁止在 running effect 中反写 `forceCanvasEp`**）。
   - 分镜状态：`storyboardViewMode`、`storyboardMode`（默认 `"focus"`）、`focusSegmentId`、`editingPrompt`、`savingPrompt`、`editingCardSeg`、`cardDraft`、`cardCastingErrors`、`savingCard`、`regeneratingSeg`、`segmentThinking`、`videoJobs`、`projectFormat`、`formatSaving`。
   - 资产与检查器状态：`selectedAssetCode`、`manualChecks`（`studio:uiChecks:${project}:${currentEp}`，`MANUAL_CHECK_ITEMS` 4 项不得更改）。
   - 导出辅助函数：`parseDialogueText`、`splitShotHeader`、`parseScriptStoryboardShots`、`ScriptReader`、`ScriptSceneNav`、`parseScriptBlocks`（`anchorable` 默认 `false`）。
3. **`AssetGalleryPanel` 状态与付费安全门**：`assetWorkbenchTab`、`kindFilter`、`stateFilter`、`search`、`assetView`、`batchCandidates`（全量含未就绪项，交 `<PaidBatchDialog>` 明示）、`handleUploadImage`（按 `identities` + `looks` 解析 `look.uid`）。
4. **快捷键守卫**：`Ctrl/⌘+K`（命令面板）、`/` + `Escape`（大纲搜索）、`1`/`2`/`3`（三阶段）、`j`/`k`（相邻章），在 `input`/`textarea`/`contentEditable` 内不劫持。
5. **全量后端接口**：`api.getNovelSource`、`api.getEpisodeScript`、`api.getAssetList`、`api.previewPaid`、`api.generateAssetImage`、`api.uploadAssetMedia`、`api.mutateAssets`、`api.resolveAssetProposals`、`api.getStoryboardView`、`api.h3Segments`、`api.ensurePrompts`、`api.getProjectFormat`、`api.setProjectFormat`、`api.recompilePrompts`、`api.updateSegmentPrompt`（区分 `seedance`/`h3` track）、`api.updateSegmentCard`（含 `force_clear_override` 二次确认）、`api.streamRegenerateSegment`、`api.generateSegmentVideo`、`api.importSegmentVideo`、`api.exportSegmentAssetsUrl`、`api.getTasksForProject`。
6. **既有 Vitest 契约文本与属性**：保留 `ChapterMiniOutline`（`aria-label="章节列表"`、`"共 N 章"`、`placeholder="搜索章节…"`、`aria-label="跳到指定章"`、`aria-current="true"`、`data-chapter-row`）、`WorkbenchInspector`（`"本章门禁"`、`"{N} 段提示词待重编"`、`"没有失活项"`、`role="checkbox"`）、`StoryboardFilmStrip`（`w-[104px]`、`aria-label="第 {id} 段，{s} 秒，{状态}"`、`"全部段"`/`"单段聚焦"`、`border-destructive`/`border-success`/`ring-primary`）、`AssetListView`（`aria-label="资产列表"`、`aria-label="选择 {name} 的参考图文件"`、`"出图"`/`"换一版"`）及 `ChapterTablePanel` 相关按钮与状态文案。
