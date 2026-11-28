# Novel Studio 前端重构施工规范（对齐 Obsidian Cinema Studio / 图1 质感）

> **致下游执行模型（必读）**：
> 底座 4 个核心文件已完成改造并全量通过门禁（`frontend/src/index.css`、`OneClickShell.tsx`、`DetailStageStepper.tsx`、`WorkbenchInspector.tsx`）。
> 你只需**按 Task 1 → Task 5 顺序逐个执行**。严禁自由发挥配色、严禁更改 API 参数名/State 键名/路由契约、严禁引入新依赖或新建 HTML 预览文件。每完成 1 个 Task 必须立即跑完验证命令再进下一个 Task。

---

## 0. Global Guardrails（硬禁令与必用规范）

### 0.1 编译门禁硬禁令（违反任一条都会导致 `pnpm --dir frontend run build` 直接报错失败）
1. **禁止裸字号**（`frontend/scripts/check-type-tokens.mjs` 强制扫描）：
   - 业务 `.ts / .tsx` 文件中**严禁出现** `text-xs`、`text-sm`、`text-base`、`text-lg`、`text-xl`、`text-2xl`、`text-3xl`、`text-[12px]` 等任意字号。
   - **只能使用**已定义的 4 档字号令牌：
     - `text-ui-title`（标题 / 20px）
     - `text-ui-body`（剧本正文 / 15px）
     - `text-ui-label`（常规标签、按钮、控件文字 / 13px）
     - `text-ui-micro`（编号、角标、微提示 / 11px，常配 `font-mono tabular-nums`）
2. **禁止 Tailwind 调色板色阶**（`frontend/scripts/check-palette-tokens.mjs` 强制扫描）：
   - 业务 `.ts / .tsx` 文件中**严禁出现** `bg-zinc-*`、`text-slate-*`、`border-gray-*`、`bg-blue-*`、`text-amber-*`、`bg-emerald-*`、`bg-red-*`、`bg-neutral-*` 等任何带色阶的调色板类（`StyleCardGrid.tsx` 除外）。
   - **必须全部使用语义令牌**：
     - 表面层：`bg-canvas`（深舞台井 `#050507`）、`bg-background`（主画布 `#09090b`）、`bg-sidebar`（侧栏/检查器 `#111114`）、`bg-card`（内容面/面板 `#141418`）、`bg-secondary`（分段容器底 `#1c1c22`）、`bg-muted`（轻底槽 `#18181d`）、`bg-stage` / `bg-stage-muted`（媒体托盘/播放器暗槽）。
     - 文字与边框：`text-foreground`、`text-muted-foreground`、`border-border`、`border-input`、`border-stage-border`、`text-stage-foreground`。
     - 主动作与激活态（**严格区分**）：
       - **唯一 Primary CTA**（全屏最多 1 个）：`bg-primary text-primary-foreground hover:bg-primary/90`（电光钴蓝 `#2563eb`）。
       - **激活态白胶囊**（导航项、分段切换选中项）：`bg-foreground text-background font-semibold`（图1标志性的高对比纯白胶囊）。
     - 状态语义：小圆点用 `bg-success` / `bg-destructive` / `bg-warning` / `bg-info`；文字用 `text-success-strong` / `text-destructive-strong` / `text-warning-strong` / `text-info-strong`。
3. **禁止的反模式（Anti-Slop）**：
   - **禁止**在侧栏或检查器内部做「卡片套卡片」或加 `shadow-md` / `shadow-lg` / `shadow-[0_0_...]` 发光特效。
   - **禁止**引入不存在的 UI 原语：`frontend/src/components/ui/popover.tsx` **不存在**！需要浮层菜单或参数气泡时，统一使用现有的 `@/components/ui/dropdown-menu`、`@/components/ui/dialog` 或 `@/components/ui/sheet`。
   - **禁止**用整排彩色描边药丸或大面积高饱和背景表达状态（`6px` 圆点 + 克制文字即可）。
   - **禁止**使用原生 `window.confirm` / `window.alert`，确认弹窗统一走 `ConfirmDialog`。

### 0.2 必用公共原语与钩子
- UI 组件：`Button`、`Badge`、`Input`、`Textarea`、`Select`、`Tabs`、`ToggleGroup`、`DropdownMenu`、`Dialog`、`Sheet`、`ScrollArea`、`Separator`、`Skeleton`、`Spinner`（均来自 `@/components/ui/*`）。
- 业务共享组件：`ConfirmDialog`、`StageEmpty`、`TooltipHint`、`WorkbenchInspector`（已支持 `onClose?: () => void`）。
- 会话持久化：`useWorkspaceState(scope, key, initial)`（来自 `@/lib/workspaceSession`）。

### 0.3 每次完成 Task 后的必跑门禁
```powershell
pnpm --dir frontend run build
pnpm --dir frontend test
```

---

## Task 1：左导航轨与千章大纲改造（对齐图1 纯白激活胶囊 + 百章快跳）

### 1. 修改文件路径
- `frontend/src/components/onboarding/novel/WorkbenchSidebar.tsx`
- `frontend/src/components/onboarding/novel/ChapterMiniOutline.tsx`

### 2. 删除 / 收纳的旧元素
- `WorkbenchSidebar.tsx`：
  - 删除 Logo 容器上的 `surface-inset` 和 `bg-gradient-to-b from-secondary to-card` 金属渐变压边，改用干净的哑光暗底圆角框 `bg-secondary border-border`。
  - 删除 `RailButton` 选中态的 `before:bg-primary ...` 侧边竖杠与半透明 `bg-sidebar-accent`，改为图1同款高对比纯白胶囊 `bg-foreground text-background`；Logo 内图标改为 `text-foreground`（把 `--primary` 钴蓝严格留给画布主 CTA）。
- `ChapterMiniOutline.tsx`：
  - 筛选按钮激活态从 `border-foreground bg-foreground text-background` 收敛为无缝分段器容器 `bg-background/60 p-0.5 rounded-md border border-border` 内的纯白胶囊。
  - 在 `pageCount > 1` 的底部分页条左侧**保留**原有 `上一页` / `下一页` / `{page}/{pageCount}` 按钮（单测强依赖），并在其旁边**新增**「百章区间快跳」`<Select>`（如 `001-100`、`101-200`…），解决 1453 章翻页需连续点击的问题。

### 3. 精确布局结构与核心代码示范
- `WorkbenchSidebar` 容器：`w-12 shrink-0 flex-col items-center gap-1.5 border-r border-border bg-background py-2.5 z-30`（与图1最左纯黑导航轨一致）。
- `ChapterMiniOutline` 容器：`hidden w-[244px] shrink-0 flex-col overflow-hidden border-r border-border bg-sidebar xl:flex`。

**Golden Sample（`WorkbenchSidebar.tsx` 的 `RailButton` 与 Logo 区）**：
```tsx
function RailButton({
  label,
  active = false,
  onClick,
  children,
}: {
  label: string
  active?: boolean
  onClick?: () => void
  children: ReactNode
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          data-active={active || undefined}
          onClick={onClick}
          className={cn(
            "relative flex size-8 cursor-pointer items-center justify-center rounded-md transition-colors",
            active
              ? "bg-foreground text-background"
              : "text-muted-foreground hover:bg-accent hover:text-foreground",
          )}
        >
          {children}
          <span className="sr-only">{label}</span>
        </button>
      </TooltipTrigger>
      <TooltipContent side="right">{label}</TooltipContent>
    </Tooltip>
  )
}
```

**Golden Sample（`ChapterMiniOutline.tsx` 百章区间快跳，保留原翻页按钮）**：
```tsx
{pageCount > 1 ? (
  <div className="flex shrink-0 items-center gap-1">
    <select
      aria-label="选择章节区间"
      value={page}
      onChange={(event) => setManualPage(Number(event.target.value))}
      className="text-ui-micro bg-background border-border text-muted-foreground h-5 rounded border px-1 font-mono outline-none focus-visible:border-ring"
    >
      {Array.from({ length: pageCount }, (_, idx) => {
        const start = idx * PAGE_SIZE + 1
        const end = Math.min((idx + 1) * PAGE_SIZE, visibleRows.length)
        return (
          <option key={idx + 1} value={idx + 1}>
            {`${start}-${end}`}
          </option>
        )
      })}
    </select>
    {/* 保留原有 上一页 / {page}/{pageCount} / 下一页 按钮，确保单测不断 */}
  </div>
) : null}
```

### 4. 逻辑保护契约（100% 保留）
- `WorkbenchSidebarProps` 接口、`inDramaModule = view === "pick" || view === "novel"`、`stats` 无障碍摘要文本（`"章节"`, `"剧本"`, `"分镜"` 供 `workbenchSidebar.test.tsx` 断言）、按钮 `aria-label`（`"我的剧目"`、`"指令与词典中心"`、`"切换到浅色主题"`/`"切换到深色主题"`、`"设置"`、`"命令面板"`）。
- `ChapterMiniOutlineProps` 接口、`PAGE_SIZE = 100`、`SEARCH_LIMIT = 100`、`/` 与 `Escape` 快捷键监听、文本与属性：`"章节列表"`、`"共 N 章"`、`placeholder="搜索章节…"`、`"有失活"`、`aria-label="跳到指定章"`、`aria-label="上一页"`、`aria-label="下一页"`、`{page}/{pageCount}`、`aria-current="true"`、`data-chapter-row`。

### 5. 验收检查表
- [ ] 左导航轨选中项呈纯白实底黑字胶囊，无多余竖线与渐变阴影。
- [ ] `ChapterMiniOutline` 可通过下拉直接跳到第 801-900 章，且旧的 `上一页`/`下一页` 单测全部通过。
- [ ] `pnpm --dir frontend run build && pnpm --dir frontend test` 全绿。

---

## Task 2：剧本创作视图与跨阶段检查器联调（消除双主按钮与对照脱节）

### 1. 修改文件路径
- `frontend/src/components/onboarding/novel/ChapterTablePanel.tsx`（仅限剧本阶段、`storyboardView` 预加载、以及传给 `WorkbenchInspector` 的接线；**不动**第 2820~3985 行的分镜区块，分镜留给 Task 4）
- `frontend/src/components/onboarding/novel/ScriptReader.tsx`

### 2. 删除 / 收纳的旧元素
- `ChapterTablePanel.tsx`（剧本目录条与对比区）：
  - 导演条（`2323-2555` 行）背景由 `bg-card` 改为 `bg-background border-b border-border px-5 h-11`，取消不必要的 `flex-wrap` 冗余高度，次级按钮（`查看剧作推演`、`复制剧本`、`重新生成`）统一为安静的 `ghost` 按钮。
  - 「对照」模式（`2608-2649` 行）：在左右双栏上方**保留** `<ScriptSceneNav text={activeScriptText} />`（注意：仅右侧 `<ScriptReader text={activeScriptText} anchorable />` 开启 `anchorable`，左侧原著是纯文本 `<p>`，不会重复 id！），并为左原著 / 右剧本两个 `ScrollArea` viewport 添加按滚动比例同步（通过 ref 监听 scroll 并用 `syncingScrollRef` 防递归）。
  - 检查器默认折叠策略：`inspectorOpen`（`625` 行）接入 `useWorkspaceState<boolean>(workspaceScope, "inspectorOpen", false)`（剧本/对照默认把宽度还给阅读区，点工具栏 `质检 1/4` 随时展开；同时把 `onClose={() => setInspectorOpen(false)}` 传给 `WorkbenchInspector`）。
  - 修复假缺口计数：`1643-1669` 行的 `api.getStoryboardView(currentEp, project)` 改为只要 `currentEp > 0 && project` 即拉取摘要（不只限 `detailTab === "storyboard"`），使在剧本/资产页看右检查器时不再出现 `15 段 · — 镜 · 225 秒` 的假空缺口。
- `ScriptReader.tsx`：
  - 将 `ScriptSceneNav` 外容器从 `bg-muted/20` 对齐为 `bg-sidebar/70 border-b border-border/70 px-5`，场次 chip 使用简洁中性边框 `border-border/80 bg-background/60`。
  - `ScriptReader` 场景条改用 `bg-secondary/80 text-foreground`，钩子块 `border-l-2 border-primary/70 bg-secondary/50`。

### 3. 精确布局结构与核心代码示范
- 单栏剧本/原著阅读井：`bg-canvas` 外井 + 居中 `mx-auto my-6 max-w-[72ch] rounded-lg border border-border bg-card px-9 py-7`。
- 双栏对照：`grid min-h-0 flex-1 grid-cols-1 divide-y divide-border lg:grid-cols-[minmax(0,44fr)_minmax(0,56fr)] lg:divide-x lg:divide-y-0`，左栏 `bg-background`（原著文本 `text-muted-foreground` 降噪），右栏 `bg-card/40`（正稿精排 `text-foreground`）。

**Golden Sample（对照模式比例同步滚动 Hook，放入 `ChapterTablePanel.tsx`）**：
```tsx
const compareLeftRef = React.useRef<HTMLDivElement>(null)
const compareRightRef = React.useRef<HTMLDivElement>(null)
const syncingCompareRef = React.useRef<"left" | "right" | null>(null)

React.useEffect(() => {
  if (detailTab !== "script" || detailView !== "compare") return
  const leftVp = compareLeftRef.current?.querySelector<HTMLElement>('[data-slot="scroll-area-viewport"]')
  const rightVp = compareRightRef.current?.querySelector<HTMLElement>('[data-slot="scroll-area-viewport"]')
  if (!leftVp || !rightVp) return

  const sync = (source: HTMLElement, target: HTMLElement, side: "left" | "right") => {
    if (syncingCompareRef.current && syncingCompareRef.current !== side) return
    const srcMax = source.scrollHeight - source.clientHeight
    const dstMax = target.scrollHeight - target.clientHeight
    if (srcMax <= 0 || dstMax <= 0) return
    syncingCompareRef.current = side
    target.scrollTop = (source.scrollTop / srcMax) * dstMax
    requestAnimationFrame(() => { syncingCompareRef.current = null })
  }
  const onLeft = () => sync(leftVp, rightVp, "left")
  const onRight = () => sync(rightVp, leftVp, "right")
  leftVp.addEventListener("scroll", onLeft, { passive: true })
  rightVp.addEventListener("scroll", onRight, { passive: true })
  return () => {
    leftVp.removeEventListener("scroll", onLeft)
    rightVp.removeEventListener("scroll", onRight)
  }
}, [detailTab, detailView, activeScriptText, activeSourceText])
```

### 4. 逻辑保护契约（100% 保留）
- `ChapterTablePanelProps` 全部 props 与回调（`commitDetail`、`showsCanvas`、`forceCanvasEp` 不在 running effect 中反写）。
- `ScriptReader` 与 `ScriptSceneNav` 导出名、参数默认值 `anchorable = false`、`parseScriptBlocks` 优先级（台词优先于 direction，不显示 `【动作】` 字样，单场章不渲染 `ScriptSceneNav`）。
- 保留 `"已生成剧本"`、`"短剧正稿"`、`"复制剧本"`、`"重新生成"`、`"复制原文"`、`"以此章写剧本"`、`"开始生成本章剧本"`、`"下一步：进入资产库"` 等测试依赖文案。
- 保留 `useEffect` 中的 `storyboardViewSeqRef` 竞态锁、`autoCompileKeyRef` 自动编译、`MANUAL_CHECK_ITEMS` 4 项及 `localStorage` key `studio:uiChecks:${project}:${currentEp}`。

### 5. 验收检查表
- [ ] 全屏剧本/对照页只有导演条右端 1 个蓝色 Primary CTA，顶栏不再有第二个「下一步：…」。
- [ ] 进入对照视图默认双栏宽敞阅读（检查器可由 `质检` 按钮按需呼出），点击场次锚点可定位右栏并带动左原著比例同步。
- [ ] `pnpm --dir frontend run build && pnpm --dir frontend test` 全绿。

---

## Task 3：资产库工作台与档案库抽屉化重构（消减工具栏噪音 + 空卡降噪）

### 1. 修改文件路径
- `frontend/src/components/onboarding/novel/AssetGalleryPanel.tsx`
- `frontend/src/components/onboarding/novel/AssetShowcaseCard.tsx`
- `frontend/src/components/onboarding/novel/AssetInspectorDetail.tsx`
- `frontend/src/components/onboarding/novel/ChapterTablePanel.tsx`（仅第 2780 行传入 `AssetInspectorDetail` 的 `onJumpChapter` 回调）

### 2. 删除 / 收纳的旧元素
- `AssetGalleryPanel.tsx`：
  - 将右侧 4 枚无文字小图标按钮中的低频 3 项（`查看推演`、`重新提取（含提示词）`、附加工具）收进一个 `DropdownMenu`（触发按钮 `MoreHorizontal` / `工具`，`aria-label="资产工具"`）；**必须保留可见的 `管理资产` 按钮**（`chapterTablePanel.test.tsx:747` 断言 SSR HTML 包含 `"管理资产"`）和带当前画风名称的按钮（如 `画风 · {styleLabel}`）。
  - 消除 `AssetRegistryTabs` 纵向挤扁网格问题：在 `AssetGalleryPanel` 中，当 `registryOpen === true`（点亮「档案库 · N」按钮）时，**隐藏下方的资产网格/列表**（`registryOpen ? null : <ScrollArea ... />`），让身份/造型/媒体/提案档案库独占中画布，点「收起名册」或再点「档案库」立即恢复资产网格。
  - 在「全部状态」下若同时存在未出图和已出图资产，提供轻量分组头或分割标签（`待出图 (N)` / `已就绪 (M)`）。
- `AssetShowcaseCard.tsx`：
  - 13 张未出图卡片降噪：无图 `4:3` 区域改为 `bg-stage-muted/60`（暗色下深炭槽）+ 极克制的线框图标与细线 `outline`「出图」小按钮（**不再在 13 张卡上同时渲染 13 个实心主按钮抢焦点**，只有 Hover 卡面或 `promptReady` 时微亮描边）。
  - 选中态高亮改用 `border-foreground ring-1 ring-foreground/40`（图1纯白选框质感）。
- `AssetInspectorDetail.tsx`：
  - 预览区统一从 `aspect-square` 改为 `aspect-[4/3]`；去掉内部冗余嵌套 `rounded-lg border bg-card` 框，改用平铺 `border-b border-border/70 pb-3`。
  - 「引用清单」的 `第 N 章` 芯片改成可点击 `<button>`（传入新增可选回调 `onJumpChapter?: (chapter: number) => void`），点击直接跳转到该章分镜。

### 3. 精确布局结构与核心代码示范
- `AssetGalleryPanel` 工具栏：`flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-border bg-background px-5 py-2`。
- 唯一 Primary CTA：沿用 `batchIsPrimary` 判据——有未出图且提示词就绪项时，`一键出图 (N)` 用 `variant="default"`（钴蓝），`下一步：规划分镜` 用 `variant="outline"`；否则 `下一步：规划分镜` 为 `variant="default"`。

**Golden Sample（`AssetShowcaseCard.tsx` 无图降噪区）**：
```tsx
<div className="flex size-full flex-col items-center justify-center gap-2 bg-muted/40 p-3 text-center">
  <div className="flex size-8 items-center justify-center rounded-full border border-border bg-card text-muted-foreground">
    <KindIcon className="size-3.5" />
  </div>
  <div className="flex items-center gap-1.5 opacity-85 transition-opacity group-hover:opacity-100">
    <TooltipHint hint={generateHint}>
      <span className={cn("inline-flex", generateDisabled && "cursor-not-allowed")}>
        <Button
          size="xs"
          variant="outline"
          disabled={generateDisabled}
          onClick={(event) => {
            event.stopPropagation()
            onGenerate(item)
          }}
          className={cn(
            "h-6.5 gap-1 px-2.5 text-ui-micro font-medium",
            promptReady ? "border-border bg-card text-foreground hover:bg-accent" : "opacity-60",
          )}
        >
          {isGenerating ? <Spinner className="size-3" /> : <Sparkles className="size-3" />}
          <span>{isGenerating ? "生成中" : "出图"}</span>
        </Button>
      </span>
    </TooltipHint>
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          size="icon-xs"
          variant="ghost"
          aria-label={`上传 ${item.name} 参考图`}
          onClick={(event) => {
            event.stopPropagation()
            openFilePicker(item.code)
          }}
          className="size-6.5 text-muted-foreground hover:bg-accent hover:text-foreground"
        >
          <Upload className="size-3" />
        </Button>
      </TooltipTrigger>
      <TooltipContent>上传本地图片</TooltipContent>
    </Tooltip>
  </div>
</div>
```

### 4. 逻辑保护契约（100% 保留）
- `AssetGalleryPanel` 全部状态与付费预检链路：`useWorkspaceState` 的 `assetWorkbenchTab`/`kindFilter`/`stateFilter`/`search`/`assetView`、`batchCandidates`（必须包含全部无图资产交 `<PaidBatchDialog>` 明示不可勾原因）、`handleGenerateBatch(codes)`、`handleUploadImage`（按 `identities` + `looks` 解析 `look.uid`）。
- 单测依赖属性与文案：`aria-label="资产列表"`、`aria-label="选择 {name} 的参考图文件"`、`aria-label="按出图状态筛选"`、`"管理资产"`、`"下一步：规划分镜"`、`"3 项资产"`（`{counts.total} 项资产`）、`"已出图"`、`"待出图"`、`"基线占位"`、`"待填提示词"`、`"提示词已就绪"`、`/^(出图|换一版)$/`。
- **不得破坏** `AssetRegistryTabs` 独立渲染时的默认值（`assetWorkbench.test.tsx` 直接渲染 `<AssetRegistryTabs>` 测试四 Tab）。

### 5. 验收检查表
- [ ] 资产网格首屏视觉焦点集中在卡片名称与图位，不再出现 13 个高饱和实心按钮墙。
- [ ] 打开「档案库 · N」时主资产视图切换为档案库，不再把网格压成一条缝。
- [ ] 点击右检查器「引用清单」里的 `第 N 章` 可跳转至对应章节。
- [ ] `pnpm --dir frontend run build && pnpm --dir frontend test` 全绿。

---

## Task 4：分镜工作台全面对齐图1（工具栏瘦身 + 消假框 + 胶片轨降噪 + 修复串章）

### 1. 修改文件路径
- `frontend/src/components/onboarding/novel/ChapterTablePanel.tsx`（第 763~891、1173~1261、2820~3775 行）
- `frontend/src/components/onboarding/novel/StoryboardFilmStrip.tsx`
- `frontend/src/components/onboarding/novel/StoryboardBoard.tsx`
- `frontend/src/components/onboarding/novel/StoryboardSegmentInspector.tsx`

### 2. 删除 / 收纳的旧元素
- `ChapterTablePanel.tsx`（分镜工具栏 `2823-3128`）：
  - **绝对禁令（单测保护）**：分镜视图输出 HTML 中**严禁出现** `"更多"`、`"出片设置"`、`"连出分镜"`、`"重新编译提示词"` 这 4 个词（`chapterTablePanel.test.tsx:830, 869, 870, 873` 明确 `not.toContain`）！
  - 将 `出片模型 / 画幅 / 分辨率` 三个独立 Select 与 `重新分镜`、`查看推演` 收纳到一个紧凑 `Dialog`（或 `DropdownMenu`）参数配置弹窗中，触发按钮显示当前配置摘要：`{videoModelLabel} · {projectFormat.ratio} · {projectFormat.resolution}`（`aria-label="参数与重规划配置"`），彻底消灭截断与双行挤爆。
  - 逐镜列表（`3564-3579`）：**删除空 `16:9 帧位` 大黑框**。仅当 `frameUrl` 存在时才渲染左侧 `w-24 aspect-video` 缩略图；无 `frameUrl` 时左侧只留紧凑窄列 `w-16 shrink-0` 显示 `镜 {shotId}` 与 `{shotDur}s`（mono 数值），把横向宽度全量还给画面描述与台词。
  - 修复 `videoJobs` 串章缺陷（`763` 行）：将 key 从 `segId` 改为 `${currentEp}:${segId}`（定义 `videoJobKey(currentEp, segId)` 辅助函数），切换章节不再错把第 1 章任务态显示到第 2 章。
  - 替换 `1228` 行原生 `window.confirm`：改为状态 `overrideConfirmSegId: number | null` + `<ConfirmDialog>`。
  - 在「全部段」模式下：去掉每张无视频段卡底部重复的巨大虚线拖放区（保留成片 `<video>` 预览区，外部回填统一交由底部胶片条下方的回填槽或单段聚焦执行）；在「单段聚焦」模式下，段卡标题左侧增加 `上一段` / `下一段` 切换微按钮。
  - `StoryboardSegmentInspector` 的 `onSelectAsset` 接入：点击绑定素材可跳转到 Stage 2 并自动选中该资产（`setSelectedAssetCode(code); setDetailTab("assets")`）。
- `StoryboardFilmStrip.tsx`：
  - 对齐图1底部深炭媒体托盘：`bg-stage border-t border-stage-border text-stage-foreground`；去掉高饱和亮红 `待重编` 文字与粗重框，改用超轻状态点 `size-1.5 rounded-full` + 低饱和边框 `border-destructive/30` / `border-success/30`（**必须保留**类名中含 `w-[104px]`、`border-destructive`、`border-success`、`ring-primary` 字串以通过 `storyboardFilmStrip.test.tsx`）。
- `StoryboardBoard.tsx`：
  - 将卡片外框从高饱和 `border-destructive/50` / `border-success/50` 收敛为 `border-border` + 右上角紧凑状态点，无真帧时仍保留 `"16:9 帧位"` 字样（`storyboardBoard.test.tsx:21` 断言），底色使用深暗 `bg-stage-muted`。
- `StoryboardSegmentInspector.tsx`：
  - 绑定素材项（`116-138` 行）改为可点击 `<button>`（传入新增可选 `onSelectRef?: (code: string) => void`），点击即跳至资产库定位该素材；去掉内部嵌套卡片边框，改用平铺 `border-b border-border/70`。

### 3. 精确布局结构与核心代码示范
**Golden Sample（无帧图时不渲染假黑框的逐镜行，`ChapterTablePanel.tsx`）**：
```tsx
<div
  key={sIdx}
  className="flex gap-3 px-3.5 py-2.5 text-ui-label transition-colors hover:bg-muted/35"
>
  {frameUrl ? (
    <div className="w-24 shrink-0 self-start overflow-hidden rounded border border-stage-border bg-stage-muted">
      <div className="relative aspect-video">
        <img src={frameUrl} alt={`镜头 ${shotId}`} loading="lazy" className="size-full object-cover" />
      </div>
    </div>
  ) : (
    <div className="flex w-14 shrink-0 flex-col items-start gap-0.5 pt-0.5 font-mono text-ui-micro">
      <span className="font-semibold text-foreground">{`镜 ${shotId}`}</span>
      <span className="text-muted-foreground">
        {typeof shotDur === "number" && Number.isFinite(shotDur) ? `${shotDur}s` : "待编译"}
      </span>
    </div>
  )}

  <div className="min-w-0 flex-1 space-y-1">
    <div className="text-ui-micro flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
      {frameUrl ? <span className="shrink-0 font-mono font-semibold text-foreground">{`镜 ${shotId}`}</span> : null}
      {shotHeader ? <span className="min-w-0 truncate text-muted-foreground">{shotHeader}</span> : null}
      {frameUrl && typeof shotDur === "number" && Number.isFinite(shotDur) ? (
        <span className="shrink-0 font-mono font-semibold text-foreground">{`· ${shotDur}s`}</span>
      ) : null}
    </div>
    {shotText ? <div className="whitespace-pre-wrap leading-relaxed text-foreground">{shotText}</div> : null}
    {shotDialogue ? (
      <div className="text-ui-label whitespace-pre-wrap border-l-2 border-primary/60 bg-muted/40 px-2.5 py-1">
        {shotDialogue}
      </div>
    ) : null}
  </div>
</div>
```

### 4. 逻辑保护契约（100% 保留）
- 严禁触动 `ensurePrompts` 自动编译逻辑、`validateSegmentDurations`（尾段 4~15 秒与非尾段精确校验）、`handleSaveSegmentCard`、`handleRegenerateSingleSegment`、`handleUploadSegmentVideo`、`storyboardLoading || !storyboardSettled` 守卫（绝不在读取未落地前渲染「一键生成分镜与提示词」）。
- 保留全部单测文本与标签：`"编辑分镜卡"`、`"保存分镜卡"`、`"单段聚焦"`、`"全部段"`、`"分镜提示词已就绪"`、`"段长提醒 · 按当前出片模型"`、`"第 2 章 · 导演视听分镜表"`、`aria-label="第 {id} 段，{s} 秒，{状态}"`、`"16:9 帧位"`、`border-destructive` / `border-success` / `ring-primary`、`w-[104px]`；且**禁止**在分镜页面文本里出现 `"更多"`、`"出片设置"`、`"连出分镜"`、`"重新编译提示词"`。

### 5. 验收检查表
- [ ] 分镜顶部栏不再出现截断的三个挤在一起的 Select，参数与重规划收进单一摘要弹窗。
- [ ] 逐镜列表在无帧图时告别 5 个黑色假方块，单镜文字阅读区宽敞舒展。
- [ ] `videoJobs` 切章不串号，分镜卡覆盖提示走 `ConfirmDialog` 而非 `window.confirm`。
- [ ] `pnpm --dir frontend run build && pnpm --dir frontend test` 全绿。

---

## Task 5：指令中心与剧目列表统一底座质感（`PromptStudioPage.tsx` + `PickPage.tsx`）

### 1. 修改文件路径
- `frontend/src/components/prompts/PromptStudioPage.tsx`
- `frontend/src/components/onboarding/PickPage.tsx`

### 2. 删除 / 收纳的旧元素
- `PromptStudioPage.tsx`：
  - 外层底色从 `bg-muted/40` 改为 `bg-background`；右栏从 `bg-card` 改为 `bg-sidebar`（与主工作台同一套 Docked Split-Pane 表面层次）。
  - `CARD_CLASS` 去掉 `shadow-xs` 和过重边框套娃，改为扁平 `rounded-lg border border-border bg-card`；头部从两行（`py-3 flex-col`）收拢为单行（`h-12 flex items-center justify-between gap-3`）。
  - `WellTextarea` 确保深色模式下清晰可辨：`border-input bg-background/70 focus-within:border-ring focus-within:bg-background`。
- `PickPage.tsx`：
  - 删除列表顶部的重复入口 `<ImportDropCard onImport={onImport} />`（空态仍保留 `StageEmpty`），只保留右上角单一蓝色 Primary CTA「新增剧目」（`variant="default"`）。
  - 删除 `COVER_THEMES` 五色随机渐变，剧目首字徽标改用统一低调哑光方块 `bg-secondary border border-border text-foreground`（当前激活剧目才用 `bg-foreground text-background` 纯白激活标记），删除 `group-hover:-translate-y-0.5 shadow-md` 浮动动画，改为干净的 `hover:border-foreground/30`。

### 3. 精确布局结构与核心代码示范
**Golden Sample（`PromptStudioPage.tsx` 单行头部 + 扁平化 `PanelCard` 表面）**：
```tsx
const CARD_CLASS = "rounded-lg border border-border bg-card"

// PromptStudioPage 主栏头部改为单行 h-12：
<header className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-border bg-background px-5">
  <div className="flex min-w-0 items-center gap-2.5">
    <Button
      variant="outline"
      size="icon-sm"
      onClick={() => setCatalogOpen(true)}
      aria-label="打开指令目录"
      className="shrink-0 lg:hidden"
    >
      <PanelLeft className="size-4" />
    </Button>
    <h1 className="min-w-0 truncate text-ui-body font-semibold text-foreground">
      {headerTitle}
    </h1>
    <div className="hidden min-w-0 items-center gap-1.5 sm:flex">{headerMeta}</div>
  </div>
  <div className="flex shrink-0 items-center gap-1.5">
    {headerActions}
    {headerActions ? <Separator orientation="vertical" className="h-4" /> : null}
    <Button
      variant={sandboxOpen ? "secondary" : "outline"}
      size="icon-sm"
      onClick={() => setSandboxOpen(!sandboxOpen)}
      aria-label={sandboxOpen ? "收起右侧沙箱" : "展开右侧沙箱"}
      className="hidden shrink-0 xl:inline-flex"
    >
      {sandboxOpen ? <PanelRightClose className="size-4" /> : <PanelRightOpen className="size-4" />}
    </Button>
  </div>
</header>
```

### 4. 逻辑保护契约（100% 保留）
- `PromptStudioPage` 保留全部 API 调用（`getPrompts`、`savePrompt`、`resetPrompt`、`saveDictionary`、`resetDictionary`、`saveStyle`、`resetStyle`、`setStyle`、`testRunPrompt`、`testRunStyle`）及沙箱变量插入与 `PromptInspectorView` 挂载逻辑。
- 保留 `promptStudio.test.tsx` 断言文本：`"视觉画风中枢"`、`"指令与词典库"`、`"搜索指令、降敏规则、词典..."`、`"透视镜"`、`"透视镜装配"`，不得出现 `"返回编剧工作台"`、`"大模型指令与控制词典中台"`。
- `PickPage` 保留 `useChapterCounts`、批量勾选、删除与 `handleRestore` 撤销删除全部逻辑及 `AlertDialog` 确认流程。

### 5. 验收检查表
- [ ] `PromptStudioPage` 与主工作台共用同一套 Obsidian 暗房表面色阶与单行头栏，输入框边界清晰。
- [ ] `PickPage` 顶部只剩 1 个「新增剧目」蓝色主按钮，剧目卡告别五颜六色渐变方块。
- [ ] 全量跑完：`pnpm --dir frontend run build && pnpm --dir frontend test` 全绿，且执行 `.\scripts\python.ps1 scripts\clean_workspace.py` 无根目录残留。
