\# 指令与词典中心（Prompt Studio）重构施工方案（执行锁死版）



> \*\*目标\*\*：彻底解决当前指令中心页面「明度塌陷无质感、全屏均等小字无标题、列表与右侧栏过度密集、视野失焦太宽、未保存切换丢草稿、把全屏透视镜硬塞进窄右栏」等结构性问题，使视觉材质与交互语法 \*\*100% 统一至剧目页面工作台设计语言\*\*。  

> \*\*技术红线\*\*：仅改造前端视图与交互状态，\*\*不修改后端任何路由与契约\*\*（\[server/routers/prompts.py](file:///c:/Users/qy/novel-studio/server/routers/prompts.py)）；不新增第三方依赖；全部代码必须通过 `pnpm --dir frontend run build`（含 `style:check`）与 `pnpm --dir frontend test`。



\---



\## §0 执行铁律（编码模型必须严格遵守）



1\. \*\*禁止硬编码色值与裸字号\*\*：

&#x20;  - 受 \[check-palette-tokens.mjs](file:///c:/Users/qy/novel-studio/frontend/scripts/check-palette-tokens.mjs) 门禁约束，除豁免文件 \[ColorPaletteSwatch.tsx](file:///c:/Users/qy/novel-studio/frontend/src/components/prompts/ColorPaletteSwatch.tsx) 外，\*\*严禁\*\*出现 `#hex`、`rgb(...)`、`bg-white`、`text-black`、`bg-zinc-\*` / `slate-\*` / `gray-\*` 等 Tailwind 调色板类名。所有颜色只允许使用 \[index.css](file:///c:/Users/qy/novel-studio/frontend/src/index.css) 定义的语义令牌。

&#x20;  - 受 \[check-type-tokens.mjs](file:///c:/Users/qy/novel-studio/frontend/scripts/check-type-tokens.mjs) 门禁约束，业务组件\*\*严禁\*\*出现 `text-xs`、`text-sm`、`text-base`、`text-lg`、`text-\[13px]` 等原生/任意字号，只允许使用 \[index.css#L221-L234](file:///c:/Users/qy/novel-studio/frontend/src/index.css#L221-L234) 中已注册至 \[utils.ts#L10-L16](file:///c:/Users/qy/novel-studio/frontend/src/lib/utils.ts#L10-L16) 的 6 个语义字号档：`text-ui-display`、`text-ui-heading`、`text-ui-title`、`text-ui-body`、`text-ui-label`、`text-ui-micro`。

2\. \*\*禁止使用稀释透明底与稀释边框\*\*：

&#x20;  - \*\*禁止\*\*在卡片内部或输入区域继续使用 `bg-muted/25`、`bg-muted/35`、`bg-muted/40` 充当块底色；\*\*禁止\*\*使用 `border-border/50`、`border-border/60`、`border-border/70`、`border-border/80`。结构分隔统一用 `border-border`，可交互控件外框统一用 `border-border-strong`。

3\. \*\*规避 Tailwind 深色原语覆盖陷阱（实测已知坑）\*\*：

&#x20;  - \[input.tsx#L11](file:///c:/Users/qy/novel-studio/frontend/src/components/ui/input.tsx#L11) 自带 `dark:bg-input/30`（选择器优先级高于无前缀 `bg-secondary` / `bg-card`）。因此所有实体输入井必须使用\*\*原生 `<input>`\*\*（与剧目页 \[ChapterMiniOutline.tsx#L159-L171](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/ChapterMiniOutline.tsx#L159-L171)、\[AssetGalleryPanel.tsx#L410-L417](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/AssetGalleryPanel.tsx#L410-L417) 同构）或显式附带 `bg-secondary dark:bg-secondary border-border-strong`。

&#x20;  - \[tabs.tsx#L34](file:///c:/Users/qy/novel-studio/frontend/src/components/ui/tabs.tsx#L34) 自带 `dark:data-\[state=active]:border-border/40` 与 `data-\[state=active]:bg-background`；所有分段开关（Segmented Control）\*\*禁止直接裸用默认 `<TabsList>`\*\*，统一改为与剧目页同构的 `<button aria-pressed>` 分段轨道（`bg-stage-muted border border-border-strong` + 激活态 `bg-primary text-primary-foreground`）。

4\. \*\*禁止单文件膨胀\*\*：将现状 2026 行的 \[PromptStudioPage.tsx](file:///c:/Users/qy/novel-studio/frontend/src/components/prompts/PromptStudioPage.tsx) 拆分为受控子模块（每个文件控制 ≤ 450 行），保持外部导出 `PromptStudioPage` 与 `PromptStudioPageProps` 不变。



\---



\## §1 根因诊断与行业对标



\### 1.1 现状根因与剧目页设计语言对齐表



| 问题现象 | 代码实测根因（当前位置） | 剧目页面同构标准（真源位置） | 本次锁死根治手段 |

|---|---|---|---|

| \*\*对比度弱、文字无质感\*\* | 主画布用 `bg-background` (`#121215`) 托底，卡片内层叠加 `bg-muted/25` 与 `bg-muted/35` 混浊灰；`User Template` 没用 `WellTextarea`，直接用 `bg-muted/35` + `border-border/80`；多处正文使用 `text-muted-foreground` (`#b0b0ba`) | \[ScriptStageContent.tsx#L182-L193](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/stages/ScriptStageContent.tsx#L182-L193) 采用 `bg-canvas` (`#040406`) 衬底 + `bg-screenplay`/`bg-card` (`#1b1b20`) `surface-inset` 卡片 + \[StoryboardSegmentInspector.tsx#L139](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/StoryboardSegmentInspector.tsx#L139) `bg-secondary` (`#24242b`) `border-border-strong` 输入井 + `text-body-ink` (`#e4e4e7`) 正文 | 执行严格五级固态明度台阶（§3），清零 `bg-muted/\*` 稀释层与 `border-border/\*` 弱边框 |

| \*\*视野太广、空旷失焦\*\* | 3 栏硬撑满 `1826px\~2466px`（1920/2560 屏），左 `272px` + 右 `400px` + 无上限 `<main>`，卡片 `800px` 浮在无边 `#121215` 中，顶条标题与按钮相距上千像素 | \[PickPage.tsx#L319](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/PickPage.tsx#L319) 收敛 `max-w-\[1240px]`；\[ChapterMiniOutline.tsx#L131](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/ChapterMiniOutline.tsx#L131) 左 `252px` + \[WorkbenchInspector.tsx#L124](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/WorkbenchInspector.tsx#L124) 右 `360px` + `bg-canvas` 凹槽居中 `max-w-\[760px]` 文稿纸 | 保留 \[OneClickShell.tsx#L553](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/OneClickShell.tsx#L553) 外壳顶栏全宽（保护 `3840px` E2E 测试），内部工作台三栏总宽锁死 `max-w-\[1480px]` 居中，中栏 `<main>` 常规上限 `860px`、内文 `max-w-\[760px]`（§2） |

| \*\*文字一样大小、无标题\*\* | 唯一 `<h1>` 被塞进 `48px` 工具条（`18px`）；画布内说明/表格/User 编辑器/目录全部混用 `13px` (`text-ui-label`) 与 `15px` (`text-ui-title`)，零 `24px` (`text-ui-display`) 与 `18px` (`text-ui-heading`) | \[PickPage.tsx#L322](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/PickPage.tsx#L322) 页面主标题用 `text-ui-display` (`24px`)；\[ScriptStageContent.tsx#L186](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/stages/ScriptStageContent.tsx#L186) 章节标题用 `text-ui-heading` (`18px`)；正文用 `text-ui-body` (`14px`) | 中区顶部释放 `48px` 条为面包屑+动作条，画布顶部引入 `text-ui-display` (`24px`) 文档主标题区，全页严格锁死 6 档字阶（§4） |

| \*\*右栏形态错位、垂直堆 8 层\*\* | 将全屏双栏 `PromptInspectorView` (`embedded`) 硬塞进 `400px` 窄右栏，导致阶段Tab + 章节/画风下拉 + 260px 空流水线 + 3 层堆叠按钮 + 报错卡挤成一团 | \[WorkbenchInspector.tsx#L18-L28](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/WorkbenchInspector.tsx#L18-L28) 与 \[StoryboardSegmentInspector.tsx#L70-L166](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/StoryboardSegmentInspector.tsx#L70-L166)：右栏 `360px` 单一职责、发丝线分隔、底部吸底 CTA | \*\*形态纠偏\*\*：从 360px 右栏移除 `embedded` 透视镜；右栏专注「沙箱调试」，透视镜只在顶部「透视镜装配」按钮触发全屏 Dialog 打开（§5.3/§5.4） |

| \*\*「指令」筛漏分类 \& 切换丢草稿\*\* | \[PromptStudioPage.tsx#L715](file:///c:/Users/qy/novel-studio/frontend/src/components/prompts/PromptStudioPage.tsx#L715) 点「指令」设 `activeTab="script"`，漏掉 `style`/`review` 类指令；切条目 `useEffect` 直接覆盖 `editSystemPrompt` 不弹窗拦截 | \[prompt\_registry.py#L596-L650](file:///c:/Users/qy/novel-studio/server/core/prompt\_registry.py#L596-L650) 存在 7 个指令分类；\[AssetInspectorDetail.tsx#L84,L182](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/AssetInspectorDetail.tsx#L84) 脏态绑定保存按钮禁用 | 拆正交筛选状态并补全 7 类分组；三类资产统一接 `isDirty` 脏态护栏与未保存切换确认弹窗（§5.1/§5.5） |



\### 1.2 行业标杆对标与交互痛点转化



| 行业产品模式 | 核心优秀实践（来源事实） | 解决的真实痛点 | 落入本方案的锁定机制 |

|---|---|---|---|

| \*\*Langfuse Prompt Management + Playground\*\* | 1. 编辑器与 Playground 共享实时变量解析，无需切出即可填 Mock 值看渲染预览；2. `System / User` 消息块视觉同权、高对比代码井；3. `Ctrl/Cmd + Enter` 快捷键即时运行 | 改一段 System Prompt 后要来回切 3 个 Tab 才能填变量→看渲染→跑结果 | 右栏改为单流向工作流（变量与模型参数 → 实时高亮预览 → 试跑结果），支持 `Ctrl/Cmd+Enter` 试跑与 `Ctrl/Cmd+S` 保存 |

| \*\*PromptLayer Prompt Registry\*\* | 1. 顶部只留轻量 Slug/ID 面包屑与保存状态，主画布顶部放清晰资产名称（Document Hero）；2. 修改前后提供直观行级 Diff 高亮，而非两个纯黑文本框让人眼盲对比 | 当前在 `800px` 里开双栏对比被压成 `370px` 窄条，且无增删高亮 | 开启「对比出厂」自动拓宽中栏容器至 `1120px` 并启用行级增删 Diff 高亮（`bg-success/10` / `bg-destructive/10`） |

| \*\*Anthropic Workbench / OpenAI Playground\*\* | 1. 编辑器区给予充足垂直可视高度与一键全屏弹窗展开；2. `Model / Temperature` 参数轻量置顶可见；3. 输入变量与 Template 双向关联，缺失必填变量主动告警 | 当前 `rows={8}` 只有 8 行高度，长指令来回嵌套滚动；变量统计 `5/6` 误导以为缺变量 | 编辑器提升至 `min-h-\[260px]` + 卡片右上角「全屏专注编辑」弹窗按钮；接入 `api.testRunPrompt` 已支持的 `model` / `temperature` 覆盖；全局契约计算精确到「必填变量缺失提示」 |



\---



\## §2 锁死像素尺寸与布局收敛宽度规范



> \*\*绝对约束\*\*：以下所有宽度、高度、圆角、间距、断点必须按表精确写死 Tailwind 类名，禁止更改。



\### 2.1 宏观骨架与视口收敛（保护超宽屏全宽外壳 E2E 测试）



```text

OneClickShell 外壳 (p-2.5 = 10px, gap-2.5 = 10px, bg-canvas #040406)

├── 顶栏 <header> (h-14 = 56px, w-full, rounded-2xl, bg-background surface-island) ← 保持 100% 视口宽-20px

└── 下半主行 (flex-1 min-h-0 flex gap-2.5)

&#x20;   ├── WorkbenchSidebar (w-16 = 64px, shrink-0, rounded-2xl, bg-background surface-island)

&#x20;   └── PromptStudioPage 根容器 (flex-1 min-w-0 flex justify-center overflow-hidden bg-canvas)

&#x20;       └── 三栏收敛舞台 (flex h-full min-h-0 w-full justify-center gap-2.5)

&#x20;           ├── \[左栏 · >=1024px/lg 固定] w-\[252px] shrink-0 rounded-2xl bg-background surface-island

&#x20;           ├── \[中栏 · 主工作区] flex-1 min-w-0 rounded-2xl bg-background surface-island

&#x20;           │   ├── 常规态：<main> max-w-\[860px]；内部 scroll-region bg-canvas px-6 py-6，正文叠层 max-w-\[760px] mx-auto

&#x20;           │   └── 对比态(showDiff)：<main> max-w-\[1160px]；正文叠层 max-w-\[1120px] mx-auto

&#x20;           └── \[右栏 · >=1280px/xl 可收起] w-\[360px] shrink-0 rounded-2xl bg-background surface-island

```



\*\*锁死关键像素对照表\*\*：



| 区域 / 元素 | 锁死像素值 | 对应 Tailwind 类名 | 剧目页同源参照 |

|---|---|---|---|

| 页面外框间距 / 栏间隙 | `10px` | `p-2.5` / `gap-2.5` | \[OneClickShell.tsx#L551-L552](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/OneClickShell.tsx#L551-L552) |

| 浮岛容器圆角 | `16px` | `rounded-2xl` | \[OneClickShell.tsx#L553](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/OneClickShell.tsx#L553), \[ChapterMiniOutline.tsx#L131](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/ChapterMiniOutline.tsx#L131) |

| 左侧目录栏固定宽 | `252px` | `w-\[252px] shrink-0` | \[ChapterMiniOutline.tsx#L131](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/ChapterMiniOutline.tsx#L131) |

| 右侧沙箱栏固定宽 | `360px` | `w-\[360px] shrink-0` | \[WorkbenchInspector.tsx#L124,L190](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/WorkbenchInspector.tsx#L124) |

| 窄屏左侧目录 Sheet 宽 | `300px` (上限 `88vw`) | `w-\[min(88vw,300px)] sm:max-w-\[300px]` | 对齐抽屉规范 |

| 窄屏右侧沙箱 Sheet 宽 | `380px` (上限 `92vw`) | `w-\[min(92vw,380px)] sm:max-w-\[380px]` | \[ChapterTablePanel.tsx#L3139](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/ChapterTablePanel.tsx#L3139) |

| 中栏 `<main>` 收敛上限 | 常规 `860px` / Diff `1160px` | `max-w-\[860px]` / `max-w-\[1160px]` | 确保 1920\~3840px 屏三栏收敛至 `1492px` 内，关右栏时 `<main>` 不拉长成 1600px |

| 中栏正文叠层宽度 | 常规 `760px` / Diff `1120px` | `max-w-\[760px]` / `max-w-\[1120px]` | \[ScriptStageContent.tsx#L106,L184](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/stages/ScriptStageContent.tsx#L106) |

| 三栏面板内顶栏高度 | `48px` | `h-12 shrink-0` | \[ChapterTablePanel.tsx#L2544](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/ChapterTablePanel.tsx#L2544), \[StoryboardWorkbench.tsx#L182](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/stages/StoryboardWorkbench.tsx#L182) |

| 卡片圆角 / 内边距 / 纵向间距 | `12px` / `16px` / `20px` | `rounded-xl` / `p-4` (`header px-4 py-3`) / `gap-5` | \[ScriptStageContent.tsx#L184](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/stages/ScriptStageContent.tsx#L184) |

| 搜索框 / 常规按钮 / 主 CTA 高 | `32px` / `32px` / `36px` | `h-8` / `h-8` (`size="sm"`) / `h-9` (右栏吸底 CTA `h-10`) | \[ChapterMiniOutline.tsx#L170](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/ChapterMiniOutline.tsx#L170), \[StoryboardSegmentInspector.tsx#L156](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/StoryboardSegmentInspector.tsx#L156) |

| 目录列表单行高度 \& 内边距 | `min-h-\[44px]` | `px-2.5 py-2 rounded-lg` | 较剧目 `36px` 单行目录增高 8px 容纳副行 `id` 而保持行间呼吸感 |

| 提示词编辑区默认最小高度 | `260px` (展开上限 `520px`) | `min-h-\[260px] max-h-\[520px]` | 告别现行 8 行小窗；弹窗全屏编辑器给 `h-\[calc(90vh-140px)]` |



\### 2.2 响应式断点矩阵（禁止出现空白或隐藏入口死区）



| 视口宽度 | 左目录 (`PromptCatalogSidebar`) | 中画布 (`<main>`) | 右沙箱 (`PromptSandboxPanel`) | 顶栏入口按钮 |

|---|---|---|---|---|

| `< 1024px` (`< lg`) | 隐藏；点中栏左上角 `PanelLeft` (`32×32`) 打开左侧 `Sheet` | `flex-1` 铺满，内文 `max-w-\[760px]` | 隐藏；点中栏右上角 `PanelRightOpen` 打开右侧 `Sheet` | 左抽屉钮 + 右抽屉钮\*\*均可见\*\* |

| `1024px \~ 1279px` (`lg \~ < xl`) | \*\*常驻 `252px`\*\* | `flex-1` (`668px\~913px`) | 隐藏；点中栏右上角 `PanelRightOpen` 打开右侧 `Sheet` | 左抽屉钮隐藏；\*\*右抽屉钮可见\*\* |

| `1280px \~ 3840px` (`>= xl`) | \*\*常驻 `252px`\*\* | `flex-1 max-w-\[860px]`（Diff 态 `max-w-\[1160px]`）；内文 `max-w-\[760px]` | \*\*常驻 `360px`\*\*（可点右上角 `PanelRightClose` 收起释放画布） | 左抽屉钮隐藏；右栏收起/展开钮可见 |



\---



\## §3 锁死五级明度台阶与文字对比度规范



所有色值严禁手写 HEX，必须通过 \[index.css](file:///c:/Users/qy/novel-studio/frontend/src/index.css) 语义类名引用，确保亮暗主题与 `style:check` 全通过：



\### 3.1 表面明度台阶（相邻层级明度差必须 ≥ 4%，零半透明泥糊层）



| 台阶 | 语义类名 | \[index.css](file:///c:/Users/qy/novel-studio/frontend/src/index.css) 实测色值 | 必须叠放位置与类名组合 |

|---|---|---|---|

| \*\*L0 最深凹槽\*\* | `bg-canvas` / `bg-stage` | `#040406` | 页面外缝隙、`PromptStudioPage` 根容器、中栏 `<main>` 滚动视口底色（`scroll-region min-h-0 flex-1 bg-canvas`）、代码 Diff 只读原版块底色（配 `border border-border`） |

| \*\*L0.5 轨道槽\*\* | `bg-stage-muted` | `#0b0b0e` | 所有分段控制器凹槽底座：`rounded-xl border border-border-strong bg-stage-muted p-1` |

| \*\*L1 面板壳体\*\* | `bg-background` / `bg-sidebar` | `#121215` | 左栏浮岛、中栏顶条（`h-12 border-b border-border bg-background`）、右栏浮岛（`bg-background surface-island`）与右栏吸底 Footer（`bg-sidebar border-t border-border`） |

| \*\*L2 内容卡片\*\* | `bg-card` / `bg-screenplay` | `#1b1b20` | 中栏所有编辑卡片（`System Prompt` / `User Template` / 变量契约 / 词典 / 画风槽位卡）：统一使用 `rounded-xl border border-border bg-card surface-inset` |

| \*\*L3 实体控件与井\*\* | `bg-secondary` / `bg-card-elevated` | `#24242b` | 搜索输入框、Prompt `<Textarea>` 外井、表格内 `<input>`、右栏 Variable 输入框、次级按钮、左栏当前选中行（`bg-card-elevated ring-1 ring-border-strong ring-inset`） |

| \*\*L4 悬浮高亮\*\* | `bg-accent` | `#2e2e37` | 列表行 `hover:bg-accent`、Ghost 按钮 `hover:bg-accent`、轻量下拉悬浮项 |

| \*\*CTA 主动作\*\* | `bg-cta` / `hover:bg-cta-hover` | `#2563eb` / `#3b82f6` | 中栏保存按钮（仅在 `isDirty` 激活时）、右栏吸底「立即单测试跑 (Test Run)」与「沙箱编译全模态提示词」、画风锁确认主按钮（搭配 `text-cta-foreground font-semibold`） |

| \*\*高对比激活胶囊\*\* | `bg-primary` | `#fafafa` | 分段控制器的选中按钮（搭配 `text-primary-foreground font-semibold`），与 \[DetailStageStepper.tsx#L57](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/DetailStageStepper.tsx#L57)、\[ChapterMiniOutline.tsx#L201](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/ChapterMiniOutline.tsx#L201) 一致 |



\### 3.2 文字墨色与语义色使用锁



| 墨色层级 | 类名 | 实测色值 | 对比度基线（相对 `#1b1b20`） | 锁死使用范围 |

|---|---|---|---|---|

| \*\*I1 最亮主墨\*\* | `text-foreground` | `#ffffff` | 17.4:1 | `h1`、`h2`、卡片标题、激活列表项名称、表格头、按钮主文案 |

| \*\*I2 正文墨色\*\* | `text-body-ink` | `#e4e4e7` | 13.7:1 | 文档说明正文、所有 `<textarea>` 输入内容、Diff 文本、词典条目输入文本、沙箱预览/输出正文（\*\*禁止再用暗灰 `text-muted-foreground` 写大片正文和编辑输入！\*\*） |

| \*\*I3 次级信息\*\* | `text-muted-foreground` | `#b0b0ba` | 7.6:1 | 副标题说明、MetaItem 键名、目录次行 `id`、未激活按钮、图标 |

| \*\*I4 最弱辅助\*\* | `text-subtle-foreground` | `#7c7c88` | 4.3:1 | \*\*严禁用于任何需要阅读的信息或标签！\*\*仅允许用于 `placeholder`、`/` 快捷键框、`·` 分隔点 |

| \*\*语义高亮\*\* | `text-info-strong` / `text-success-strong` / `text-warning-strong` / `text-destructive-strong` | `#a5b4fc` / `#4ade80` / `#fbbf24` / `#f87171` | > 8:1 | `{{var}}` 变量标签用 `info` 家族；已绑定/已注入/测试通过用 `success`；未保存草稿/缺失必填变量告警用 `warning`；重置/错误/禁止项用 `destructive` |



\---



\## §4 锁死六档字号层级规范（彻底解决「全屏一样大小」）



全页只准使用下表 6 档字号，对应 \[index.css#L221-L234](file:///c:/Users/qy/novel-studio/frontend/src/index.css#L221-L234) 与 \[index.css#L403-L410](file:///c:/Users/qy/novel-studio/frontend/src/index.css#L403-L410)：



| 层级 | Token 类名 | 桌面端字号 / 行高 | Compact 降档 | 字重 \& 字体 | 唯一指定落位 |

|---|---|---|---|---|---|

| \*\*T1 文档主标题\*\* | `text-ui-display` | `24px` (`1.5rem`) / `1.25` | `20px` / `1.25` | `font-semibold tracking-tight text-foreground` | \*\*中区画布顶部 Document Hero `<h1>`\*\*（指令名 / 词典名 / 画风名），1:1 对齐 \[PickPage.tsx#L322](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/PickPage.tsx#L322) |

| \*\*T2 区块二级标题\*\* | `text-ui-heading` | `18px` (`1.125rem`) / `1.35` | `16px` / `1.35` | `font-semibold tracking-tight text-foreground` | 中区结构分割大标题（如「指令编排模板」「词条管理」「11 维视觉参数矩阵」「透视镜总览」主标题） |

| \*\*T3 面板与卡片标题\*\* | `text-ui-title` | `15px` (`0.9375rem`) / `1.4` | `15px` / `1.4` | `font-semibold text-foreground` | 左栏顶标题「指令与词典库」、右栏顶标题「沙箱调试」、每张 `PanelCard` 标题（「System Prompt」「User Template」「插槽变量契约」等） |

| \*\*T4 正文与编辑器代码\*\* | `text-ui-body` | `14px` (`0.875rem`) / `1.65` | `14px` / `1.65` | `text-body-ink`（代码/Prompt 额外加 `font-mono leading-\[1.7]`） | 文档描述正文、System Prompt 编辑区、User Template 编辑区、Diff 对比文本、词典表格与词条输入框、沙箱渲染预览与模型输出正文（\*\*System 与 User 严格统一为 `14px`\*\*） |

| \*\*T5 控件与元数据\*\* | `text-ui-label` | `13px` (`0.8125rem`) / `1.45` | `12px` / `1.45` | `font-medium` | 按钮、搜索框、左栏目录主标题、分段控制器选项、表格表头 `TableHead`、MetaItem 键值、变量芯片中文名、卡片简短导语 |

| \*\*T6 微文案与计数\*\* | `text-ui-micro` | `12px` (`0.75rem`) / `1.35` | `11px` / `1.35` | `font-mono tabular-nums` | 目录副行 `id`、分类计数、Token/字符数、Badge 徽章、`{{var}}` 代码芯片、快捷键提示（`⌘S` / `/`） |



\---



\## §5 四大模块重构细则与痛点根治



\### 5.1 左侧指令与词典目录（\[PromptCatalogSidebar.tsx](file:///c:/Users/qy/novel-studio/frontend/src/components/prompts/PromptCatalogSidebar.tsx) \& \[PromptCatalogItem.tsx](file:///c:/Users/qy/novel-studio/frontend/src/components/prompts/PromptCatalogItem.tsx)）



1\. \*\*顶部栏（`h-12 border-b border-border px-3`）\*\*：

&#x20;  - 保留标题文本 \*\*`指令与词典库`\*\*（`text-ui-title font-semibold text-foreground`，\*\*锁死用于 E2E 与单测断言\*\*），右侧仅放刷新图标按钮（`size="icon-xs"`）与抽屉模式关闭按钮 `×`。

2\. \*\*搜索与高对比轨道（`border-b border-border p-2.5 space-y-2.5`）\*\*：

&#x20;  - 搜索框改为原生 `<input>`：`h-8 w-full rounded-lg border border-border-strong bg-secondary pl-7 pr-7 text-ui-label text-foreground outline-none placeholder:text-subtle-foreground focus-visible:border-primary`。

&#x20;  - \*\*锁死 `placeholder="搜索指令、降敏规则、词典..."`\*\*（E2E `07-routing.spec.ts` 与 `promptStudio.test.tsx` 依赖）。

&#x20;  - 全局监听 `/` 键聚焦搜索框、`Esc` 清空并失焦（若焦点在 `<input>/<textarea>/\[contenteditable]` 内不劫持 `/`），空搜索时右侧显示 `border border-border text-subtle-foreground text-ui-micro px-1 rounded` 的 `/` 角标，有输入时显示清空按钮 `×`。

&#x20;  - \*\*修复分类状态机与孤儿类别 Bug\*\*：

&#x20;    - 一级 4 段切换轨道：`rounded-xl border border-border-strong bg-stage-muted p-1 grid grid-cols-4 gap-0.5`：

&#x20;      1. `all` → `全部` + count（仅在宽足够时显示或悬停/简短 `全部`）——为防止 `252px` 内 4 列挤断字，按钮使用 `text-ui-micro h-7 rounded-lg px-1 flex items-center justify-center gap-1 whitespace-nowrap`，激活态 `bg-primary text-primary-foreground font-semibold`，未激活 `text-muted-foreground hover:text-foreground`。四项文案：`全部` / `指令` / `词典` / `画风`（计数用微字号紧随或省略「全部」冗余总数：`全部`、`指令 21`、`词典 14`、`画风 1` 实测 `232px/4=58px` 会截断 `指令 21`！\*\*锁死写法\*\*：四项只写短字 `全部` / `指令` / `词典` / `画风`，总计数字放进下面各分组右端标头 `21` / `14` / `1`，彻底消灭 4 列挤成省略号的问题！）。

&#x20;    - 当选中 `指令` 时，下方展开精简横向可换行的二级业务段标签（`flex flex-wrap gap-1`）：`全部` / `转剧本` (`script`) / `大纲` (`plan`) / `降敏` (`moderation`) / `资产` (`assets`) / `分镜` (`storyboard`) / `画风与评审` (`style\_review`，匹配 `p.category === "style" || p.category === "review"`)。\*\*禁止像旧版那样点「指令」只过滤出 `script` 导致其余 17 条指令消失！\*\*

3\. \*\*分组列表与降噪条目\*\*：

&#x20;  - 分组标头保持 \*\*`视觉画风中枢 (Style Cards)`\*\*、\*\*`大模型提示词指令`\*\*、\*\*`规范控制词典`\*\*（\*\*前两项文案锁死，单测与 `08-prompts.spec.ts` 断言\*\*），字号 `text-ui-micro font-semibold tracking-wider text-muted-foreground uppercase`，右侧显示当前组数量 `tabular-nums`。

&#x20;  - 在「大模型提示词指令」下（且二级筛选为 `全部`、无搜索词时），按 `category\_name` 渲染轻量粘性/静态子小标题（`text-ui-micro font-medium text-muted-foreground px-2 pt-2 pb-1`），使 21 条指令按流水线阶段自然分区，不再像一块铁板一样密密麻麻往下排。

&#x20;  - \*\*条目指纹重构（`PromptCatalogItem`）\*\*：

&#x20;    - 去掉每行末尾「出厂默认」绿色圆点与「· 出厂默认」重复汉字，降低 80% 视觉噪音。

&#x20;    - 行状态只表达异常/变更信号：

&#x20;      - 若 `isDirty`（当前有未保存修改）：右侧亮 `size-1.5 rounded-full bg-warning` 琥珀点；

&#x20;      - 若 `isOverride`（剧目已覆写）：右侧亮 `size-1.5 rounded-full bg-info` 蓝点；

&#x20;      - 其余出厂默认项不加圆点，副行仅显示简洁 `id`（`text-ui-micro font-mono text-muted-foreground`）。

&#x20;    - 选中态严格对齐 \[ChapterMiniOutline.tsx#L245-L247](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/ChapterMiniOutline.tsx#L245-L247)：`bg-card-elevated text-foreground ring-1 ring-border-strong ring-inset`（加左侧 `2px bg-primary` 竖条或纯框高对比），未选中态 `text-foreground hover:bg-accent`。



\---



\### 5.2 中区画布与编辑器（\[PromptStudioPage.tsx](file:///c:/Users/qy/novel-studio/frontend/src/components/prompts/PromptStudioPage.tsx) 拆分为独立子文件）



建议拆分结构（均放在 `frontend/src/components/prompts/`）：

\- `PromptStudioPage.tsx`（≤ 420 行：状态持有、数据拉取、脏态拦截、Shortcuts、`3-pane` 壳体与 Modal/Sheet 编排）

\- `PromptEditorCanvas.tsx`（Prompt 文档头 + System/User 统一编辑器 + 变量契约表）

\- `PromptDiffView.tsx`（纯前端轻量 LCS 行级 Diff 视图，用于「对比出厂」模式）

\- `PromptExpandEditorDialog.tsx`（全高宽屏专注编辑弹窗 `max-w-4xl h-\[88vh]`）

\- `DictionaryEditorCanvas.tsx`（词典文档头 + 词内搜索 + 顶部新增 + Mapping/WordList/JSON 编辑）

\- `StyleEditorCanvas.tsx`（画风文档头 + 全局只读提示 + 参数组选择 + 3 分组 11 槽矩阵）



\*\*中区锁定细节\*\*：



1\. \*\*中区顶栏（`h-12 shrink-0 flex items-center justify-between gap-3 border-b border-border bg-background px-5`）\*\*：

&#x20;  - \*\*不再把 24px 标题塞在 `48px` 顶栏里！\*\*

&#x20;  - 左侧为轻量面包屑与状态胶囊：

&#x20;    - 窄屏（`< lg`）显示 `PanelLeft` 按钮打开左目录 Sheet；

&#x20;    - 面包屑：`分类名`（`text-ui-label text-muted-foreground`）`/` `id`（`font-mono text-ui-micro text-foreground bg-secondary px-1.5 py-0.5 rounded border border-border`）+ 覆写徽标（`剧目级已覆写` / `出厂默认规范`）+ 未保存徽标（仅 `isDirty` 时出现：`bg-warning/15 border-warning/40 text-warning-strong`，带琥珀点）。

&#x20;  - 右侧动作组：

&#x20;    - 次级动作（`size="sm"`，`h-8`，`variant="outline"`/`ghost"`）：`恢复默认`（仅 `isOverride` 时出现）、`对比出厂`（Prompt 模式，激活态 `bg-card-elevated border-border-strong text-foreground`）、`RAW JSON`（Dictionary 模式）、\*\*`透视镜装配`（`variant="outline"`，保留 Exact 文案，点击打开全屏 `PromptInspectorView` Dialog，注意去掉旧代码里 `hidden lg:inline-flex` 避免小屏找不到！）\*\*；

&#x20;    - 主保存动作（`h-8 px-3.5 text-ui-label font-semibold`）：

&#x20;      - 当 `isDirty` 为 `true`（且允许保存）时：\*\*`bg-cta text-cta-foreground hover:bg-cta-hover`\*\*（带未保存标记与 `⌘S` 提示）；

&#x20;      - 当 `!isDirty` 时：禁用态 `variant="outline" disabled`，文案仍含「保存覆写 / 保存词典 / 保存剧目微调」或显示「已保存」（确保 `aria-label` 与按钮可见不产生误点击）；

&#x20;    - 垂直分隔线 `h-4 w-px bg-border` + 右栏沙箱收起/展开按钮（`<1280px` 触发右抽屉 Sheet，`>=1280px` 切换内联 360px 栏，\*\*始终可见，不再只在 `xl` 显示！\*\*）。



2\. \*\*中区滚动舞台与 Document Hero（解决「无标题文字」+「视野太广」）\*\*：

&#x20;  - 中区 `<div className="scroll-region min-h-0 flex-1 bg-canvas px-6 py-6">`；内部宽度容器在常规态为 `mx-auto flex w-full max-w-\[760px] flex-col gap-5`，在 `showDiff` 态为 `mx-auto flex w-full max-w-\[1120px] flex-col gap-5`。

&#x20;  - \*\*Document Hero Header（每个条目画布顶部第一块）\*\*：

&#x20;    - 置于透明 `bg-canvas` 顶部（或轻盈底部 `border-b border-border pb-5` 分隔，与 `ScriptStageContent` 文档头同源），包含：

&#x20;      1. 状态与代码行：`Badge`（`category\_name`）+ `font-mono text-ui-micro text-muted-foreground`（如 `script\_draft`）+ 锁定/覆写状态标签；

&#x20;      2. \*\*主标题 `<h1 className="mt-2 text-ui-display font-semibold tracking-tight text-foreground">{headerTitle}</h1>`\*\*（`24px` 实打实的文档大标题！）；

&#x20;      3. 说明正文 `<p className="mt-2 text-ui-body leading-\[1.65] text-body-ink">`（超过 120 字默认 `line-clamp-3` 并附「展开说明 / 收起说明」）；

&#x20;      4. 规格元数据条（`mt-3 flex flex-wrap items-center gap-x-5 gap-y-2 text-ui-label`）：`推荐模型`、`所属类别`、`最后更新`、`契约变量覆盖率 X/Y`。



3\. \*\*System Prompt 与 User Template 统一编辑卡片（痛点：两块不同质感、8 行太小、变量只插 User）\*\*：

&#x20;  - \*\*统一 `WellTextarea` 规范\*\*：两块必须使用完全一致的 `WellTextarea` 容器：`rounded-xl border border-border-strong bg-secondary transition-\[border-color,box-shadow] focus-within:border-primary focus-within:ring-2 focus-within:ring-ring/30`，内部 `<Textarea>` 锁死 `min-h-\[260px] max-h-\[520px] resize-y border-0 bg-transparent px-3.5 py-3 font-mono text-ui-body leading-\[1.7] text-body-ink placeholder:text-subtle-foreground focus-visible:ring-0`。

&#x20;  - \*\*卡片头简洁化\*\*：

&#x20;    - 去掉旧版卡片头下方独立的一整条 `bg-muted/25` 描述块；改为在卡头副行用 `text-ui-label text-muted-foreground` 单行说明，字数/估算 Token/本块引用变量数放卡头右侧（`text-ui-micro font-mono text-muted-foreground tabular-nums`）。

&#x20;    - 卡片右上角提供两个高频图标/轻按钮：`全屏编辑`（`Maximize2`，打开 `PromptExpandEditorDialog`）+ `复制`（`Copy` -> `Check` 2 秒反馈）。

&#x20;  - \*\*光标双向插槽变量栏\*\*：

&#x20;    - 追踪 `lastFocusedFieldRef`（`"system" | "user"`，默认 `"user"`），记录 `systemPromptRef` 和 `userTemplateRef`。

&#x20;    - 变量条渲染在 `User Template` 卡片（或统一变量条置于两块之间，带「插入到当前光标位置（System / User）」提示），\*\*点击任意变量胶囊精确插入当前最后聚焦的文本框光标处\*\*。

&#x20;    - 变量胶囊样式：

&#x20;      - 已在任意模板出现：`border-success/40 bg-success/10 text-success-strong`；

&#x20;      - 属于 `required: true` 且 \*\*System 和 User 均未引用\*\*：高对比警告态 `border-warning/60 bg-warning/10 text-warning-strong` + 标题提示「必填变量尚未写入模板」；

&#x20;      - 未插入选填变量：`border-dashed border-border-strong bg-secondary text-muted-foreground hover:border-primary hover:text-foreground`。

&#x20;  - \*\*插槽变量说明表\*\*：保留 `PanelCard`，表格内文字使用 `text-ui-label`（表头 `text-muted-foreground`、变量名 `text-foreground`、示例代码 `text-ui-micro font-mono text-body-ink`、代码插槽 `text-info-strong`），避免全灰暗。



4\. \*\*「对比出厂 (`showDiff`)」行级 Diff 视图（`PromptDiffView.tsx`）\*\*：

&#x20;  - 开启后中栏自动拓宽为 `max-w-\[1160px]`（内文 `max-w-\[1120px]`）。

&#x20;  - 若右栏在 `1280px\~1535px` 屏下挤占导致 Diff 列宽 `< 480px`，自动在 Diff 开启期间收起右栏（关闭 Diff 时自动恢复先前展开状态），保证对比双栏每列 ≥ `500px`！

&#x20;  - 实现一个轻量的纯函数行级对比器（按行比对 `defaultText` 与 `editText`）：左侧「出厂标准」用 `bg-canvas border border-border` 展示删除/被改行（`bg-destructive/10 border-l-2 border-destructive text-body-ink`），右侧保留可编辑 `WellTextarea` 并顶部显示变更行统计徽标（`+N / -M 行改动`）。



5\. \*\*词典与画风中台交互痛点修复\*\*：

&#x20;  - \*\*词典画布 (`DictionaryEditorCanvas.tsx`)\*\*：

&#x20;    - 在映射表/词汇表卡头增加词条内过滤 `<input>`（本地过滤 `source / target / note` 或 `word`，清空按钮 `×`）。

&#x20;    - \*\*「添加词条」改为头部插入\*\*（`\[newItem, ...editDictItems]`）并自动通过 `ref` 聚焦第一行第一个输入框，同时仅在未搜索状态下允许或添加后自动清空词内过滤词。

&#x20;    - `word\_list` 从 4 列挤迫网格改为 `grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5`，每个词条项使用 `bg-secondary border-border-strong` + `text-ui-body`（`14px`）。

&#x20;  - \*\*画风中台 (`StyleEditorCanvas.tsx`)\*\*：

&#x20;    - 当 `!activeDrama`（全局 `/prompts` 模式）时，在 Document Hero 下方显示全宽信息条（`rounded-xl border border-info/30 bg-info/10 px-4 py-3 text-ui-label text-info-strong`）：说明当前为全局基准只读参考，进入具体剧目后可保存剧目微调；\*\*同时禁用该模式下无效的槽位/文本修改或明确标记「只读预览」\*\*，避免用户改了 10 分钟才发现保存按钮不能点。

&#x20;    - 11 参数槽位按三大视觉分组折叠/分区呈现：「组一 · 流派、人物骨相、光影与核心色盘 (1–4)」「组二 · 空间氛围、焦段、材质与运镜 (5–8)」「组三 · 特效、边界锁与负向严禁项 (9–11)」，降低视觉压迫感；Slot 11 左侧加 `border-l-\[3px] border-l-destructive`（对齐 \[ScriptReader.tsx#L154](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/ScriptReader.tsx#L154) 场景左色线语法）。



\---



\### 5.3 右侧调试沙箱（\[PromptSandboxPanel.tsx](file:///c:/Users/qy/novel-studio/frontend/src/components/prompts/PromptSandboxPanel.tsx)）



1\. \*\*彻底移除右栏 `沙箱编译 | 透镜预览` Tab 与 `embedded` 版 `PromptInspectorView`\*\*（这是造成截图中右栏堆叠 8 层的根因）。

2\. \*\*右栏顶栏（`h-12 border-b border-border bg-background px-4 flex items-center justify-between`）\*\*：

&#x20;  - 标题：`沙箱调试`（`text-ui-title font-semibold text-foreground`）+ 实时 Token 估算徽标（`\~{estimatedTokens} tok`，`text-ui-micro font-mono`）+ 收起钮。

3\. \*\*Prompt 模式三段式顺滑工作流（告别 3-Tab 盲切）\*\*：

&#x20;  - 采用与 \[WorkbenchInspector.tsx#L61-L79](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/WorkbenchInspector.tsx#L61-L79) \*\*完全一致的扁平发丝线分区（`border-b border-border px-4 py-3.5`），禁止套多层圆角框\*\*：

&#x20;    1. \*\*分区一 · 模型覆盖与变量注入\*\*：

&#x20;       - 轻量可折叠「调参」行：允许用户覆写 `model`（可选输入或留空沿用网关默认）与 `temperature`（`0.0 \~ 1.0` 步进或快捷档 `0.3 / 0.5 / 0.7`，直接透传给 `api.testRunPrompt`，后端 \[prompts.py#L67-L68](file:///c:/Users/qy/novel-studio/server/routers/prompts.py#L67-L68) 已原生支持）。

&#x20;       - 插槽变量输入框列表：优先展示当前模板中实际出现的变量（若 > 4 个给「展开全部 N 个」开关），每项显示中文 `label` + `{{key}}` (`text-info-strong font-mono text-ui-micro`) + `bg-secondary border-border-strong` 输入框；右上角提供「重置示例值」微按钮。

&#x20;    2. \*\*分区二 · 实时组装预览（可折叠，默认展开）\*\*：

&#x20;       - 折叠头显示「组装预览」与高亮图例；展开区为 `rounded-xl border border-border bg-canvas p-3 font-mono text-ui-body leading-\[1.65] text-body-ink max-h-56 overflow-y-auto`。

&#x20;       - 变量值已注入处以 `bg-success/15 text-success-strong border-b border-success/50 px-1 rounded-sm` 高亮；\*\*未填或空值变量占位符\*\*以 `bg-warning/15 text-warning-strong border border-warning/40 px-1 rounded-sm` 告警高亮。右上角带「复制组装文本」图标钮。

&#x20;    3. \*\*分区三 · 试跑响应（默认展开主视区）\*\*：

&#x20;       - 若未运行：居中轻量提示「填好变量后点击下方试跑，或按 `⌘/Ctrl + Enter`」；

&#x20;       - 运行中：显示 Spinner + 模型名 + 「推理生成中…」；

&#x20;       - 完成后：展示模型名 + `Badge`（耗时 `ms` + `tokens\_est`）+ 一键复制结果钮 + `bg-canvas border border-border`（错误用 `border-destructive/50 bg-destructive/10 text-destructive-strong`）输出区（`text-ui-body font-mono leading-\[1.65]`）。

&#x20;  - \*\*底部吸底操作坞（`shrink-0 border-t border-border bg-sidebar p-3.5`）\*\*：

&#x20;    - 全宽主 CTA 按钮：`h-10 w-full rounded-lg bg-cta text-cta-foreground hover:bg-cta-hover text-ui-label font-semibold` —— `立即单测试跑 (Test Run)`（或「模型推理中…」）。

4\. \*\*Dictionary 模式右栏（本地规则 Dry-Run 快检器）\*\*：

&#x20;  - 保留词典摘要（类型/词条数/覆写状态）+ 新增\*\*「规则即时试套」测试文本框\*\*：用户输入一段示例台词/动作描述，前端即时按当前 `editDictItems`（含未保存草稿）模拟命中词高亮与替换后输出，解决词典编辑盲试痛点！底部提供「在透视镜中查看管线注入」按钮（触发 `setInspectorExpanded(true)`）。

5\. \*\*Style 模式右栏\*\*：

&#x20;  - 保持角色/场景/动作 3 个 `bg-secondary border-border-strong` 输入框 + 底部吸底 `bg-cta` 按钮「沙箱编译全模态提示词」+ 编译输出卡片（含 `ColorPaletteBar` 与 `TextWithColorChips`）。



\---



\### 5.4 全链路装配透视镜弹窗（\[PromptInspectorView.tsx](file:///c:/Users/qy/novel-studio/frontend/src/components/prompts/PromptInspectorView.tsx)）



1\. \*\*承载形态\*\*：由顶栏「透视镜装配」按钮或词典右栏触发全宽 Dialog（`h-\[90vh] w-\[calc(100vw-2rem)] max-w-\[1440px]`），彻底释放 370px 左栏 + 宽屏 Payload 展示空间。

2\. \*\*质感与对比度同步升级\*\*：

&#x20;  - 将内层 `bg-muted/25`、`bg-muted/40` 全部替换为 L0 `bg-canvas`（右区 Payload 滚动背景）、L1 `bg-background`（顶栏与左流水线栏）、L2 `bg-card surface-inset`（流水线层卡、Payload 卡片、资产未就绪引导卡）、L3 `bg-secondary border-border-strong`（激活层卡、ToggleGroup/Select 控件）。

&#x20;  - Payload `sections` 内的代码展示区从 `bg-muted/35 text-ui-label` 升级为 `bg-canvas border border-border text-ui-body font-mono leading-\[1.7] text-body-ink p-4 rounded-xl`。

&#x20;  - \*\*锁定所有单元测试断言文本\*\*（见 §6.3）。



\---



\### 5.5 脏态保护与键盘快捷系统



1\. \*\*全类型 `isDirty` 统一计算\*\*：

&#x20;  - `prompt`：`editSystemPrompt !== (currentPrompt.system\_prompt || "") || editUserTemplate !== (currentPrompt.user\_template || "")`

&#x20;  - `dictionary`：比较序列化后词条（`dictJsonMode` 时以 `dictRawJson` 校验对比 `currentDict.items`）

&#x20;  - `style`：`JSON.stringify(editSlots) !== JSON.stringify(styleDetail?.merged\_slots || {}) || editH3Opening !== (styleDetail?.h3\_opening || "") || editAssetCoreZh !== (styleDetail?.asset\_core\_zh || "")`

2\. \*\*未保存切换拦截 (`AlertDialog`)\*\*：

&#x20;  - 在点击左栏另一条 Style / Prompt / Dictionary 或点击「刷新」前，若 `isDirty === true`（且不是全局变量只读态），暂存 `pendingAction` 并弹出确认框：「当前有未保存修改，切换将丢失草稿」，提供三操作：`保存并切换` / `放弃修改` / `留在当前`（取消）。

3\. \*\*键盘快捷键\*\*（均做表单输入防冲突检查，除了全局明确放行的保存与运行键）：

&#x20;  - `/`（非输入框内）：聚焦左侧搜索框；`Esc`（在搜索框内）：清空并失焦。

&#x20;  - `Ctrl/Cmd + S`（在指令中心可见时，含编辑器聚焦态）：`preventDefault()` 后触发当前类型保存（若 `!isDirty` 给轻量 `toast.info("当前内容无改动")`）。

&#x20;  - `Ctrl/Cmd + Enter`（在编辑器或沙箱聚焦时，且 `selectedType !== "dictionary"`）：`preventDefault()` 后触发单测试跑或画风沙箱编译。



\---



\## §6 入口回归、路由保活与门禁锁死清单



> \*\*硬性验收基准\*\*：重构完成后，以下路由、组件挂载行为、测试选择器、门禁脚本必须 100% 保持通过，禁止修改现有 E2E/单测的断言来迁就实现。



\### 6.1 路由与外壳入口回归锁



1\. \*\*URL 契约（\[router.tsx](file:///c:/Users/qy/novel-studio/frontend/src/router.tsx) 不得破坏）\*\*：

&#x20;  - `/prompts`（全局模式，`activeDrama = null`）

&#x20;  - `/p/$dramaId/prompts`（剧目模式，`activeDrama` 绑定）

&#x20;  - `/?view=prompts`（旧链接重定向替换至 `/prompts`）

2\. \*\*全局壳体入口（\[OneClickShell.tsx](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/OneClickShell.tsx) \& \[WorkbenchSidebar.tsx](file:///c:/Users/qy/novel-studio/frontend/src/components/onboarding/novel/WorkbenchSidebar.tsx) 不得改动行为）\*\*：

&#x20;  - 左侧导航栏 `WorkbenchSidebar` 按钮 `aria-label="指令与词典中心"` 保持触发 `onNavigate("prompts")` 且高亮。

&#x20;  - 顶栏 `h-14` 保持 100% 视口宽（`window.innerWidth - 20`），停留在 `prompts` 时显示「指令与词典中心」及「返回《剧名》」按钮。

&#x20;  - `CommandDialog`（`⌘K`）保持「指令与词典中心」导航项。

&#x20;  - `visitedViews` 保活机制（`hidden` 隐藏而非卸载）与 \[useWorkspaceState](file:///c:/Users/qy/novel-studio/frontend/src/lib/workspaceSession.ts)（`promptSearch`、`promptTab`、`promptSelectionType`、`promptSelectionId`、`sandboxOpen` 等）保持完整，确保从指令中心切回剧目列表再返回时\*\*不重新请求 `/api/dramas/list` 且保留搜索词与选中态\*\*。



\### 6.2 现有测试锁死字符串（严禁改名或删掉！）



执行模型必须逐字检查以下字符串在对应视图渲染后真实可见存在于 DOM 中：



1\. \*\*来自 \[promptStudio.test.tsx](file:///c:/Users/qy/novel-studio/frontend/src/\_\_tests\_\_/promptStudio.test.tsx) 与 \[07-routing.spec.ts](file:///c:/Users/qy/novel-studio/frontend/e2e/specs/07-routing.spec.ts) 与 \[08-prompts.spec.ts](file:///c:/Users/qy/novel-studio/frontend/e2e/specs/08-prompts.spec.ts)\*\*：

&#x20;  - `PromptStudioPage` 渲染后必含：

&#x20;    - `"指令与词典库"`

&#x20;    - 输入框 `placeholder="搜索指令、降敏规则、词典..."`

&#x20;    - `"大模型提示词指令"`（默认 `"all"` 视图可见）

&#x20;    - `"视觉画风中枢"`（`getPrompts` 返回 `styles.cards` 后可见）

&#x20;    - `"透视镜装配"`（及 `"透视镜"` 关键词）

&#x20;  - `PromptStudioPage` 渲染后\*\*绝不能包含\*\*：

&#x20;    - `"返回编剧工作台"`、`"大模型指令与控制词典中台"`、`"全局系统模式"`

&#x20;  - `PromptInspectorView` 独立渲染必含：

&#x20;    - `"分镜提示词装配透视镜"`、`"转剧本链路"`、`"资产提取与设定"`、`"分镜与双轨出片"`

&#x20;    - `"装配时序流水线 (Assembly Pipeline)"`、`"审计小票"`、`"最终真实提交 Payload"`

&#x20;    - `"Seedance 2.5 英文 @ImageN"`、`"Seedance 2.0 中文 @图片N"`、`"MiniMax H3 六段式"`

&#x20;    - `"打戏"`、`"文戏"`、`"时长待编译"`（规则加载后为 `"15s 目标"`）

&#x20;  - `PromptInspectorView` \*\*绝不能包含\*\*：`"即梦"`、`"Dreamina"`、`"12s"`



\### 6.3 必须新增的单元测试（补充进 \[promptStudio.test.tsx](file:///c:/Users/qy/novel-studio/frontend/src/\_\_tests\_\_/promptStudio.test.tsx)）



1\. \*\*字号层级与主标题验证\*\*：渲染 `PromptStudioPage` 并加载 `script\_draft` 后，画布内存在 `<h1>` 且带有 `text-ui-display` 类名，System 与 User 编辑器均带有 `text-ui-body` 与 `bg-secondary` 样式所在外井。

2\. \*\*「指令」分类全量覆盖验证\*\*：点击左侧「指令」分段按钮后，`style`（如 `style\_visual\_director`）与 `review`（如 `judge\_review`）类别的提示词仍然可被浏览与筛选，不再被旧逻辑截断。

3\. \*\*未保存切换拦截验证\*\*：修改 System Prompt 触发 `isDirty` 后点击另一条指令，页面弹出未保存确认弹窗且原修改未丢失；确认放弃后才切换。

4\. \*\*词典即时试套验证\*\*：切换到映射表词典，在右栏 Dry-Run 测试框输入包含 `source` 原词的句子，实时输出正确替换为 `target` 的文本。

5\. \*\*双向变量插入验证\*\*：聚焦 System Prompt 编辑器后点击变量胶囊，变量插入 System Prompt 文本中；聚焦 User Template 后点击变量胶囊，插入 User Template 中。



\### 6.4 施工完成后的强制验收命令（顺序执行，全绿方可交差）



```powershell

pnpm --dir frontend run style:check

pnpm --dir frontend run lint

pnpm --dir frontend run build

pnpm --dir frontend test

.\\scripts\\python.ps1 scripts\\clean\_workspace.py

```



若本机已起 E2E 环境，追加运行：

```powershell

pnpm --dir frontend run test:e2e -- e2e/specs/07-routing.spec.ts e2e/specs/08-prompts.spec.ts

```



> \*\*最终自检清单（交付前逐条打钩）\*\*：

> - \[ ] `PromptStudioPage.tsx` 已拆分为独立画布模块，单文件 ≤ 450 行

> - \[ ] 所有业务文件零 `bg-muted/25` / `bg-muted/35` / `border-border/50\~80` / 裸字号 / `#hex` 硬编码

> - \[ ] 文档主标题 `<h1>` 为 `text-ui-display`（24px），正文与编辑器统一 `text-ui-body`（14px）`text-body-ink`

> - \[ ] 左侧栏 `252px`、右侧栏 `360px`、常规态三栏总宽 ≤ `1480px` 居中、正文叠层 `760px`

> - \[ ] 右栏彻底移除 `embedded` 透视镜；顶部「透视镜装配」按钮正常呼出全屏 `PromptInspectorView` Dialog

> - \[ ] 所有测试锁死字符串、路由保活、键盘 `/` / `Esc` / `⌘S` / `⌘Enter` 与 `style:check` + `build` + `vitest` 全过

