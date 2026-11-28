# UI / UX 优化重构方案：短剧工作台四区工作台

- 日期：2026-11-26（同日二次修订：行数复测、来源补官方链接、附 1:1 演示 HTML）
- 状态：提案（待确认形态，见 §0）；视觉形态已做成可交互演示 `docs/ui-redesign-demo/index.html`（见 §11）
- 依据：当前前端栈实测 + 三屏截图（分镜 / 剧本 / 资产）+ 行业对标（见 §2 来源表）
- 代码约定：简体中文沟通，标识符/文件名英文；后端长进程改后需重启（`start_web.ps1` / 顶栏按钮）

## 0. 结论先行（形态质疑优先）

**不要在现有长滚动单列上修修补补。它是根因。**

当前工作台的形态是「顶栏面包屑 + 阶段 Tab + 单列纵向长页面」：一章 15 段分镜要滚 15 张大卡，一部剧 1453 章要翻 29 页（`ChapterTablePanel.tsx:484 PAGE_SIZE=50`），资产 13 项全是同权重占位卡。信息架构在**结构上**就无法回答三个生产问题：「我在哪」「下一步是什么」「付费批量动作到底花多少钱」。任何只调颜色/间距的视觉打磨都是掩盖症状，违反 `AGENTS.md §3-1 根治优先`。

本文提出的根治形态：**四区工作台**——大纲（左）· 画布（中）· 检查器（右）· 轨道/任务坞（底）。剧本、分镜、资产三阶段共用同一骨架，只换中区画布内容；顶栏只做流程状态与全局动作。视觉与交互全部用现有栈实现（§7 映射表），不换框架、不引新运行时。

> 已确认（2026-11-26）：按四区形态做。左右栏取 `192px / 288px`——比建议值更窄，因为实测 1720px 屏上 240/320 会把分镜双栏压到 877px，段卡头被挤成竖排。窄屏优先保画布：≥1280 出左大纲，≥1536 才出右检查器，更窄退化为单列。

---

## 1. 现状审计（证据驱动）

### 1.1 技术栈实测

| 层 | 现状（来源） |
|---|---|
| 框架 | React 19.3 + Vite 8.3 + TS ~7.0.2（`frontend/package.json`） |
| 样式 | Tailwind 4.3.3 + `tw-animate-css`，OKLCH 设计令牌单一真源（`frontend/src/index.css:1-200`，`style:check` 禁硬编码色阶） |
| 组件 | shadcn/ui（Radix 1.x + `radix-ui`）共 35 个 `src/components/ui/*`；`lucide-react` 图标；`motion` 动效；`cmdk` 命令面板；`sonner` Toast；`recharts` 图表 |
| 路由/数据 | TanStack Router 1.170（URL 单一真源 `/p/{dramaId}/novel/{chapter}/{script\|assets\|storyboard}`，`src/router.tsx`），TanStack Query 5 + `openapi-fetch`（`src/api/studioClient.ts`），SSE 走 `src/api/streaming.ts` |
| 表单 | React Hook Form + Zod 4（已装，未全量铺开） |
| 体量红旗 | `NovelFlowPage.tsx` **2930 行**，`ChapterTablePanel.tsx` **3708 行**，`ChapterScriptLiveCanvas.tsx` 1342 行，`AssetGalleryPanel.tsx` 1070 行，`PromptStudioPage.tsx` 1958 行；五者合计约 11k 行（2026-11-26 晚复测，`Get-Content | Measure-Object -Line`）。任何视图改动都要穿过巨型组件，是不可测试的。 |
| 现有基建好的部分 | 设计令牌（亮/暗双色 OKLCH + Inter 变量字 + `text-ui-*` 字阶）、命令面板（Ctrl/⌘K）、任务轮询（运行中 2.5s / 空闲 10s，`OneClickShell.tsx:loadTasks`）、面包屑+侧栏壳、SSE 流式画布、OpenAPI 类型生成。P0 应保留这些，只重组信息架构。 |

### 1.2 三屏截图诊断（痛点编号 P1–P12，后续每条优化都可回溯编号）

**图 1 · 视听分镜（15 段 · 约 225s · spark-x2.6）**
- P1 信息重复税：每段大卡顶部都重复「下载参考图(2)/复制提示词/一键出片(API)/重出本段」四按钮+段头（段号·时长·镜头数·待出片）。15 段就是 60 次同义视觉噪音，滚动疲劳且误触概率随数量线性增长。
- P2 纯文本分镜：镜头是五条文本行（SCN-001/CHR-001/台词/声音/配乐），无缩略图、无时长比例时间尺、无画幅预览。看不出镜头节奏，`提示词`输入框空置与左列满屏文字形成刺眼不对称。
- P3 状态错位：红色「分镜已变更，需刷新提示词」贴在全局灌水位；哪一段失活、失活几镜、怎么修，看不出来（应内联到段内，见 §5.3）。
- P4 层级混乱：顶栏「出片模型 Seedance 2.0/画幅 16:9/720p/重新分镜/查看推演」全局与段级动作混排，分不清全局设置 vs 段级操作。
- P5 尾部埋点：每段底部「外部出片回填：拖入 MP4…选择视频」需要滚到卡底才可见，属高频入口埋在低位。

**图 2 · 剧本创作（第 2 章 · 3134 字 · 1890 字/2 场/29 角色）**
- P6 无导航长文：正文居中单列约 640px，1890 字从头滚到底，无目录、无场次锚点、无页内搜索、无进度。29 角色信息只出现在副标题「2 场·29 个角色」，跳转无处。
- P7 嵌套 Tab 迷宫：面包屑下正稿/对照/原著三态切换（与顶栏 1剧本/2资产/3分镜两级 Tab 叠床）。用户在两个 Tab 系统之间迷失。
- P8 出口无主次：「查看剧作推演/复制剧本/重新生成/下一步：进资产库→」四按钮同权并列，主线（下一步）被淹没。「复制剧本」鼓励外部粘贴的绕行形态。
- P9 文档式感缺失：无行号/场景分割视觉、无字数/时长门禁就地显式（台账/时长硬约束在 `docs/production-rules.md ④⑤`，界面不呈现）。

**图 3 · 资产库（第 2 章 · 共 13 项）**
- P10 全占位同权重：13 卡全部是「待出参考图 + 通用图标」，视觉重量相同。无法按紧急度/依赖度扫视；`AI出图`按钮在角色卡灰、场景/道具卡黑，暗示权重与状态无关。
- P11 筛选堆叠浪费：顶部三行过滤——「身份17/造型17/媒体0/搜索0」+「全部13/角色3/场景5/道具5」+「全部/已出图/待生成/搜索」，三层 Segmented Control 占满纵向空间，且「身份」语言与卡面「角色」语言不一致。
- P12 付费形态错误（形态级质疑）：「一键出图(13)」与「下一步：规划分镜→」并排同权：一键即批量调用付费出图，却无单价/总数/预计消耗/失败预算的确认层。这正是 `AGENTS.md §6 付费红线` 要防的形态——应改为先出预检清单、再单点确认。

**跨屏共性**
- C1 导航与位置感：面包屑「我的剧目 › 2 › 原著与章节」中的 `2` 是裸 ID（与项目名 `第2章·古神塔…` 混同）；侧栏只有 2 个一级入口，底部「章节1453 / 剧本2/1453 / 分镜0/1453」三数字与任何操作都不连通。一个剧 1453 章，用户不知道自己在第几百分比、下一章卡在哪。
- C2 危险与常规混级：顶栏 7 个图标按钮等权重——主题/任务/指令中心/设置/**重启服务**/退出/命令面板，其中重启是危险操作（`OneClickShell.tsx:headerActions`），不应与主题切换同级。
- C3 任务不可见：任务中心是 Modal（`TaskCenterModal`），有运行任务时必须关掉弹窗才能看正文；顶栏只有红点徽标。长任务（剧本 SSE、批量分镜、视频出片）缺乏持久坞。
- C4 键盘/搜索断裂：仅 Cmd+K 全局命令面板；资产搜索框标注 `/` 却无实际聚焦快捷；章节/分镜无 j/k 浏览。1453 章规模下键盘是生产力刚需。
- C5 依赖不可见：资产卡显示「提示词就绪·图未就绪」却不显示被谁引用（哪章/哪段），孤立而灭火。无法回答「改了叶飞的造型，哪些镜头要重出」。

---

## 2. 对标行业案例（8 组，来源可复核）

> 本节每条结论都有来源链接（检索日期 2026-11-26）。本地 `references/` 文档只作上下文，不作权威（`AGENTS.md §3-3`）。凡无法核实者标注「待核实」。

| # | 对标 | 它怎么做（可迁移模式） | 对应吸收进本方案 |
|---|---|---|---|
| B1 | **即梦短剧工作室**（字节，2026-10 上线） | 把剧本整理、角色/场景管理、分镜生成、视频制作整合进同一项目工作区；DreamScript 剧本模型 + DreamShot 分镜模型 + 共享资产。**官方产品手册**明确：资产先出「设定+提示词」供确认再批量生成；分镜逐镜检查人物/台词/动作/景别/节奏；视频「先出关键镜头样片、满意再批量」；片段页为「左资产栏 + 中镜头拆解 + 右预览播放器 + 底部胶片条」，批量生成页有全选/成本/逐集状态。来源：[即梦短剧工作室产品手册（官方）](https://jimeng.jianying.com/tutorials/drama-studio/product-manual)、[极客公园评测](http://m.toutiao.com/group/7701602903793975842/)、[DoNews 报道](https://www.donews.com/news/detail/4/6756464.html) | 四区骨架的项目容器；分镜「选中段 + 胶片条 + 预览」形态直接对标其片段页；批量付费先预检后执行（§5.4/§6 原则 3 的业界实证）。 |
| B2 | **InVideo × Kling VFX House** | 「推理优先的可控生产系统」：场景重建、环境改写、连续性与身份跨镜稳定、多镜头编辑；Omni Reference 绑定多参考进场景；短板用预设降低学习曲线。来源：[InVideo Kling o1 博客](https://invideo.io/blog/kling-o1-invideo/)、[PR Newswire 2025-12-03](https://www.prnewswire.com/news-releases/invideo-x-kling-launch-vfx-house-studiolevel-control-continuity-and-speed-302631322.html)、[Kling 4.0 页](https://invideo.io/ai-models/kling-4/) | 资产「身份/造型」绑定（@ 引用）进分镜提示词区；连续性标记（marks）在检查器呈现；预设风格卡降低从零写词成本。 |
| B3 | **Runway**（Workflows + Storyboarding） | 不依赖一次性写对 Prompt：拆输入（产品图、氛围参考、文字概念）并输出多镜分镜板；Workflows 把多步串起来可复用模板、自动衔接输出到输入，一键跑完整流水线。长片指南：故事板先拆镜（每镜 5–10s），逐镜写镜头/光线/站位/元素。来源：[ScreensDesign 分析](https://screensdesign.com/showcase/runwayml)、[Runway Workflows 官方页](https://runway.com/workflows)、[Runway 长片指南](https://help.runwayml.com/hc/en-us/articles/26871350018835-How-to-create-longer-videos-and-films) | 段→镜两级导航；模板化提示词编译（编译器已在 `studio_core`，界面只呈现编译结果与失活状态）；「编译」按钮取代散落的每段复制。 |
| B4 | **Toon Boom Storyboard Pro**（分镜专业工具） | 三视图：Stage（编辑单格）/ Thumbnails（按时间顺序左到右总览，可重排）/ Timeline。结构：Panel=一个动作，Scene=一个镜头（机位变化即新 Scene），Sequence=一组同地点 Scene。来源：[Storyboard Pro 界面文档](https://docs.toonboom.com/help/storyboard-pro-24/storyboard/getting-started/interface.html)、[故事板结构文档](https://docs.toonboom.com/help/storyboard-pro-20/storyboard/structure/about-storyboard-structure.html) | 分镜中区改为 Thumbnail 板（横向/网格总览）+ 选中镜 Stage 编辑；段分组 = 地点序列；时间尺按时长比例。 |
| B5 | **Frame.io V4 + ShotGrid + Eagle**（影视协作/资产平台） | Frame.io：面板式布局、Grid/List 双视图、卡片大小/宽高比/信息显隐可调、嵌套文件夹、Collections 智能文件夹。ShotGrid：面板可停靠在创作应用内，含活动流、任务、版本、发布。Eagle（设计师素材库）：瀑布流浏览、悬停/空格即预览、标签+智能文件夹+评分筛选、批量操作。来源：[Frame.io V4](https://frame.io/v4)、[Frame.io 项目布局文档](https://help.frame.io/en/articles/9101037-project-layout-overview)、[ShotGrid 集成文档](https://developers.shotgridsoftware.com/d587be80/)、[Eagle 官网](https://en.eagle.cool/) | 资产库 Grid/List 双视图 + 密度/宽高比控制；Collections（按章/按状态智能集合）；悬停即预览；活动流放检查器下半。 |
| B6 | **Highland / Final Draft / Boords**（编剧） | Highland 的胜点是克制：眼不累心不乱，Navigator 到处可达。Final Draft 13 官方新增 Navigator 2.0（直接在导航器里改场景标题、看角色出场统计）、Typewriter 居中滚动视图、Structure Lines 幕/场色条。来源：[Highland 2 评测](https://robertbrucecarter.com/writing/2018/12/a-review-of-highland-2-vs-final-draft/)、[Final Draft 13 Mac App Store（官方功能列表）](https://apps.apple.com/to/app/final-draft-13/id6450966627)、[Boords 选型](https://boords.com/best-scriptwriting-software) | 剧本阅读器：Navigator 大纲 + 专注正文；角色出场统计进检查器；去掉重复工具栏；修订/对照以链接而非塞满 Tab。 |
| B7 | **ComfyUI 生态**（H3Studio / Sonder Editor） | 时间线编辑室：场景排在时间线上，参考（角色/地点/声音）在适用处钉住；选中时间段生成，take 可对比保留或重做；H3Studio 的时间线编辑器把关键帧、参考 chip、短片 Reel 同屏；ComfyUI 官方三栏（左资产/中画布/右属性+错误）。来源：[ComfyUI 官方界面](https://docs.comfy.org/interface/overview)、[H3Studio（GitHub）](https://github.com/shootthesound/ComfyUI-H3Studio)、[Sonder Editor（GitHub）](https://github.com/SonderSaid/ComfyUI-Sonder-Editor) | 分镜底部时间线/Reel 条 + 参考 chip 钉在提示词上；「生成多个 Take 对比」是视频段天然形态；右栏属性+诊断合一。 |
| B8 | **Linear / Notion**（流水线追踪） | Linear：键盘优先（⌘K 命令菜单可达一切、单字母助记快捷键、悬停即显示快捷键）、项目里程碑与完成率图；Notion：数据库多视图仪表。来源：[Linear Level Up（官方）](https://linear.app/features/level-up)、[Linear Plan](https://linear.app/plan)、[Notion Charts 指南](https://www.notion.com/help/guides/charts-visualize-data-track-progress-in-notion) | 左大纲的进度环/完成率、章矩阵热力、门禁失败数回填到章列表；j/k、/、1/2/3 快捷键在按钮 tooltip 里就地可见。`recharts` 已在依赖里可直接用。 |
| B9 | **LTX Studio**（AI 分镜工作台） | 剧本粘贴后先给「场景×镜头数」拆解供编辑，**确认结构后才生成**（官方明言这是预算保护点）；反复出现的角色/道具自动抽成可复用 Elements 跨镜携带；单格 Retake 不动整条序列；画幅在生成时锁定。来源：[LTX 官方 How to Storyboard](https://ltx.studio/blog/how-to-storyboard?placement=hero_licensing_page)、[LTX 官方质量工作流](https://ltx.studio/blog/how-can-you-trust-ai) | 「先审拆解再花钱」与本项目编译器形态同构：分镜卡=中文真源，提示词=编译产物；失活只重编受影响段（Retake 语义），不做全章重跑。 |

**对标后的判读**：本产品的形态最接近 **B1（统一项目工作区）+ B4（分镜三视图）+ B5（资产双视图）+ B7（时间线/take 对比）** 的合集，不是通用 SaaS 表格。剧本侧则相对应 **B6 的克制文档**，而非再造一个 Final Draft。

---

## 3. 设计原则（五条，各附反例）

1. **一个故事数据库，一张图谱。** 章/场/资产/段/镜是同一图谱的不同视图（B1）。反例：资产卡不显示引用章节——改图不知道会炸哪里。
2. **失活向下传播，修复向上指引。** 后端已有三类失活来源（剧本改→分镜失活、资产改→提示词失活、`storyboard-stale.json`），界面必须把失活画在正文上并给出「一键重编」路径；不允许只贴一条红色横幅（P3）。
3. **批量付费动作必须经过清单。** 任何「全量」按钮先弹预检（项数、单价、预计消耗、失败预算），默认逐项勾选；不允许裸跑（P12，`AGENTS.md §6`）。
4. **全局一次，段级就位。** 全局设置（模型/画幅/分辨率）只在页头优级出现一次；段级操作只在选中段的画布/检查器出现（P4）。滚动页的第一屏必须回答全局问题。
5. **键盘可达，任务可见。** 1453 章规模下，模糊搜索、j/k、/、1/2/3 切换阶段是刚需；长任务住在持续可见的坞里，而不是 Modal 里（C3/C4）。

---

## 4. 目标信息架构：四区工作台

### 4.1 骨架（桌面 ≥1280px）

```text
┌─────────┬──────────────────────────────────────────────┐
│ 顶栏: 面包屑(剧名) · 阶段步进器1→2→3 · 命令面板 · 任务坞牌 │
├─────────┼─────────────┬───────────────────┬─────────────┤
│ 左大纲   │ 中画布       │ （中画布内部随阶段）│ 右检查器     │
│ 章目录   │ 剧本/资产板  │ 分镜板/UI          │ 选中对象详情 │
│ 240px可  │ flex-1       │                    │ 320px可折叠  │
│ 折叠     │              │                    │             │
├─────────┴─────────────┴───────────────────┴─────────────┤
│ 底坞: 时间线/胶片条 (分镜) · 任务队列 (全局) · 成本计数     │
└──────────────────────────────────────────────────────────┘
```

- 左大纲：虚拟化章节树（1453 行用 `@tanstack/react-virtual` **待新增**，见 §7）。每行显示章号+标题+三点状态（剧本/资产/分镜圆点）+失活角标；顶部迷你搜索+「跳到章」、进度条（完成率）。点击即导航（TanStack Router push）。解决 C1/P6。
- 中画布：每阶段一个画布，阶段内顶部只有「本阶段标题+元信息+主动作」。左→右→下滚动**只发生在一个容器里**（现状已有「内容区不滚动」优点，保留 `OneClickShell.tsx` 的 flex 注释设计）。
- 右检查器：选中对象的详情与操作（身份/造型/提示词绑定/门禁/溯源/活动）。关闭时中画布自动加宽。这是 B7「右栏属性+错误」与 B5「停靠面板」的合一。
- 底坞：两段式可折叠高 160–200px。上半为阶段时间线（分镜胶片条）；下行常驻任务列表（替代 Modal 独享，Modal 保留作全量视图）；右侧成本/Token 小数点（付费可见性，B2 连续性预算的可见化）。
- 顶栏：面包屑只留「短剧工坊 › 剧名 › 章/阶段」三级；剧名即切换器（下拉），不再用裸 ID；任务中心入口带真实条纹进度；重启/退出移入「账户」菜单或设置内，顶栏只剩常规动作（解决 C2）。

### 4.2 三阶段画布怎么切

| 阶段 | 中画布形态 | 左大纲 | 右检查器 | 底坞 |
|---|---|---|---|---|
| 1 剧本 | 文档阅读器：左半 Navigator 大纲（场次锚点）+ 右半正文；正稿/对照/原著用「视图开关」而非嵌套 Tab（文本对照用双栏同步滚动，`streamdown` 渲染 Markdown 待核实）。 | 章目录（现状） | 选中场：台账、伏笔、门禁诊断、溯源（`StoryboardProvenance` 模式扩展） | 本章任务（推演/生成/审稿） |
| 2 资产 | 资产板：Grid/List 双视图，卡按状态分组；每卡必须有真实缩略图或骨架屏，禁止千篇一律占位图标。 | 资产分组（角色/场景/道具）或伪装成章目录？建议复用章目录保持位置，下拉切换大纲模式 | 选中资产：身份/造型详情、引用清单、版本/take | 待出图队列 + 成本预检计数 |
| 3 分镜 | 三视图：Board 总览（Thumbnail 按时长比例）→ 单镜 Stage 编辑 → Reel（多段视频）。左右分栏改为「选中镜详情」抽屉，不要每段一个全宽大卡。 | 章目录 | 选中段：编译后提示词（只读编译产物 + 引用 chip + 重新编译）、段级诊断 | 胶片条（段时长比例 + 播放位）+ 出片队列 |

### 4.3 路由与 URL（不破坏现有契约）

现有 `/p/{dramaId}/novel/{chapter}/{stage}` 全部保留（`src/router.tsx` 注释已定义），只新增**画布内锚点**参数：`?focus=seg-{n}` / `?shot={m}` / `?asset={code}`（`validateSearch` 扩展）。面板不再维护 `sessionStorage` 副本的原则已经写死（`router.tsx` 头注释），只新增不回退。

---

## 5. 分镜/剧本/资产 三页级重构细则

### 5.1 章节列表（1453 章规模问题）

- **虚拟列表**（`@tanstack/react-virtual`，需新增，理由见 §7）取代 `PAGE_SIZE=50` 分页；行高固定 40px，滚动 60fps。分页控件删掉（100% 无用——滚动比翻页快）。来源：Frame.io/List 与 Notion 数据库虚拟化的教训（B5/B8）。
- 每行三态圆点 + 失活数字角标（一眼看见分镜需重编 3 镜），解决 C1「已完成 2/1453」信息断崖。
- 迷你进度条：剧本完成率/分镜完成率/预估剩余（`recharts` Area，B8 Linear Project Graph），放在大纲头，而非侧栏底三数。
- 键盘：`j/k` 上下、`Enter` 进入、`/` 专注搜索、`g 1/2/3` 跳阶段（阶段在顶栏步进器单键切换）。

### 5.2 剧本阅读器

- **场次锚点目录**：按 `【场景】` 解析生成可点击大纲（`ChapterTablePanel.tsx:295 parseScriptStoryboardShots` 已有解析思路，复用）。点击平滑定位并高亮 2s。
- **正稿/对照/原著三态**：保留语义，但把 `ToggleGroup` 从内容头挪到阅读器工具条，与阶段 Tab 在视觉上彻底分层（阶段 Tab 用 `TabsList` 大号，视图开关用分段尔即可）；对照视图双栏：左原著右正稿，同步滚动比例联动。这是 B6 Navigator + B1 同屏源稿的优雅形态。
- **门禁就地**：字数/对白时长/伏笔/台账四项以微型卡片置于正文右上（检查器形态），FAIL 红、WARN 黄、`production-rules.md ⑤` 的「机检看不见的四项人工核验」列为 Checklist 可勾选（本地存 `workspaceSession`，不落盘真源）。
- **主次按钮**：只留一个主按钮「下一步：资产→」（黑色实心），复制/推演/重新生成降级为幽灵按钮组。禁止「复制剧本」成为主路径（P8），但保留复制供外部协同。
- 无剧本时：空状态给出向导三步（选章→查台账→生成），而非大段空白（现有 `StageEmpty` 雏形可深化）。

### 5.3 分镜板（最高优先级重构）

- **总览板 → 单镜编辑**：顶部胶片条按段时长比例排段，每段一钮「展开」；选中段后中画布切换为该段的镜头列表（镜卡横向排：缩略图位 + 镜号/景别/运镜 + 时长徽 + 台词 + 状态角标），右检查器放编译提示词（只读折叠 + 引用 chip + 「重新编译」）。
- **失活内联**：`storyboard-stale.json` 的每段失活镜数显示在段角标；点进去右栏直接列出红/黄诊断，逐镜「重出本段」在镜级，不设全页横幅。
- **删除每段重复四按钮**：段级动作只在选中段出现；全局的「重新分镜/出片模型/画幅/720p」收拢为页头一个 `Popover` 的「全局设置」组（解决 P1/P4）。
- **时间尺**：胶片条按 3s/2s 真实比例滚动；播放位进度播放当前段预览视频（`/deliver/videos/` 逻辑已在 `ChapterTablePanel.tsx:771 pollVideoTask`，复用）。
- **外部回填**：拖放区从段卡底提为底坞右端「回填视频」槽（高频常驻），而非 15 个埋点。

### 5.4 资产板

- **双视图**：Grid（封面优先，B5）/ List（信息密集）切换，密度与宽高比开关；卡片比例支持 16:9/1:1/9:16（短剧竖屏默认 9:16）。
- **状态分组**：按「已出图 / 待出图 / 失败」分组标题 + 计数，待处理组自动置顶（现在是平铺 13 卡全占位）。
- **真实缩略图**：已出图用 `/assets/ref/{code}`（`types/index.ts:95` 已有字段），未出图用骨架 + 尺寸占位；生成中用 `Skeleton` shimmer，而非静止图标。
- **引用清单**：每卡底部头一行显示「被 N 章/M 段引用」，点击过滤大纲到相关章（解决 C5）。数据来源 `GET /api/assets/list` 已含 `looks`（`types/index.ts:151` v2 Registry 字段），引用数由前端 join 后端 `chapter_matrix` 待核实。
- **批量护栏**（P12 根治）：「批量出图」按钮点击后弹清单（勾选+单价+总预估+失败重跑策略），确认后进入底坞队列逐项执行；任何「一键」都走这条路。`AssetGalleryPanel.tsx` 的 `workbenchTab/kindFilter/stateFilter` 三过滤合并为单条工具栏（搜索+类型+状态下拉），只占一行。

---

## 6. 视觉系统（在现有令牌上收紧，不另起炉灶）

| 维度 | 现状 | 调整（全部以 `index.css` 令牌变量实现，`style:check` 安全） |
|---|---|---|
| 颜色 | OKLCH 中性黑白 + 语义色，亮/暗双色 | 保持。新增 `--stage` 深色播放器面（已存在，给分镜胶片条/预览视频/时间尺专用），正文区一律浅色/深色跟随 `--card`，不混用硬编码色。 |
| 字阶 | `text-ui-body 15px lh 1.7 / label 13px / title 22px / micro 11px` | 保持字阶，只调整阅读器正文为 16px/1.9（剧本 1890 字可读性）；资产卡微文案≥12px（现 11px 在 13 项拥挤时太小）。新增 `text-ui-doc` 令牌管正文。 |
| 间距与圆角 | `radius 0.5rem`，卡片 `border + shadow-xs` | 保持 radius；卡片内边距统一 12–16px 分档，段卡/镜卡/资产卡三级圆角递减（14/10/8），视觉层级靠密度而非阴影堆叠。 |
| 动效 | `motion` 已装 | 只用 `motion` 三个：段展开 `layout`、胶片条播放位滑块、任务坞展开。禁止全页滚动视差、弹跳图标（现有 `tw-animate-css` 的 `animate-pulse/ping` 在 Running 时保留即可）。 |
| 图标/空状态 | lucide 1.65 统一 | 资产/分镜的空状态插画用线框占位 + 骨架，不引插画库。 |
| 响应式 | 截图 ~2000px 宽下已挤 | ≥1280 四区；960–1280 自动收右检查器为抽屉；<960 退化为单列+底坞抽屉。手机不列 P1 范围（待确认）。 |

---

## 7. 技术映射：每一项优化落到哪支代码

> 原则：栈不换（§1.1），只重组与补两块依赖。任何改动都要过 `pnpm build`（含 `style:check` + tsc）与 `vitest`，不绕 gate。

| 优化 | 代码落点 | 依赖/注意 |
|---|---|---|
| 四区骨架 | `OneClickShell.tsx`（改 flex 布局）+ 新 `src/components/workbench/WorkbenchLayout.tsx`（大纲/画布/检查器/底坞槽） | 纯 CSS Grid + flex，不引入 `react-resizable-panels`（少一依赖）；折叠状态用 `useWorkspaceState`（`src/lib/workspaceSession.ts` 已有）。 |
| 虚拟章节列表 | `ChapterTablePanel.tsx:3629` 列表段、`lib/chapterCounts.ts` | **新增** `@tanstack/react-virtual`（与 Router/Query 同家族，版本对齐 5.x）。删除分页。 |
| 剧本 Navigator | 新 `src/components/script/SceneOutline.tsx` 复用 `parseScriptStoryboardShots`（`ChapterTablePanel.tsx:295`） | 无新依赖；滚动定位用 `scrollIntoView({block:'center'})`。 |
| 分镜板视图 | 新 `src/components/storyboard/StoryboardBoard.tsx` + `ShotCard.tsx` + `Filmstrip.tsx`，拆 `ChapterTablePanel.tsx` 分镜段（约从 3889 行中抽约 1200 行） | 胶片条用 CSS 比例宽度；播放位用 `motion` `animate`；预览用已有的 `pollVideoTask` 轮询。 |
| 资产双视图 | `AssetGalleryPanel.tsx` 1130 行内改 Grid/List；新 `AssetCard.tsx`、`AssetFilterBar.tsx`（三过滤合并一行） | 已有 `Skeleton`/`Badge` shadcn；缩略图字段 `types/index.ts:95`。 |
| 任务坞（持久） | `OneClickShell.tsx:loadTasks` 数据上提到 `TaskDock.tsx`；`TaskCenterModal` 保留作全量视图 | 轮询节奏沿用 2.5s/10s（`hooks/use-polling.ts`），改为 SSE 优先待核实（后端任务已 SSE=`src/api/streaming.ts`）。 |
| 批量护栏 | 新 `PaidBatchDialog.tsx`（Radix `Dialog` + `AlertDialog` 双模）+ 复用 `Pricing`/manifest 数据 | 单价数据源待核实（manifest 未必有；若无，先只展示项数与模型，不编造价格）。 |
| 阶段步进器 | `ChapterTablePanel.tsx:1933 Tabs` 改造：`TabsList` + 完成态徽 + 阻塞态禁点（Next/Prev 按钮在内容头，常驻） | 与顶栏步骤条合一，删掉第二处阶段切换。 |
| 键盘/命令 | 扩展 `cmdk` 的 `CommandDialog`（`OneClickShell.tsx` 命令面板已有）：加「跳转章节/切换阶段/复制当前段提示词/展开检查器」；`j/k`、`/`、`1/2/3` 注册在 `WorkbenchLayout` | `cmdk` 已装；`Kbd` 组件已装。 |
| 巨型组件拆分 | `NovelFlowPage.tsx` 3161 行 → `hooks/useChapterFlow.ts`（编排）+ `hooks/useScriptRun.ts`/`useStoryboardRun.ts`/`useAssetRun.ts`（分工）+ 视图层只渲染；`ChapterTablePanel.tsx` → `ChapterList.tsx`/`ScriptStage.tsx`/`AssetsStage.tsx`/`StoryboardStage.tsx` 四文件 | 不改 API 契约与 reducer 语义（`lib/novelFlow.ts`）；每拆一个文件跑一轮测试。 |
| 门禁/诊断展示 | 右检查器 `GatePanel.tsx` 读 `flow.storyboardIssues`/`scriptIssues`（已在 `NovelFlowPage` state 里）；Checklist 存工作区状态 | 与 `docs/production-rules.md` 四项人工核验清单一一对应。 |

**不引入的新运行时**：不引入 Zustand/Redux（TanStack Query + Router + React 状态已够）、不引入 Ant Design（与 shadcn 撞色系）、不引入表单库替换（RHF+Zod 已有）。

---

## 8. 分阶段落地路线（P0→P1→P2）

### P0 · 克制重构（2–3 周，低风险、高收益；不改后端）
1. 顶栏步进器合一 + 删第二处 Tabs（解 P7/P4）。
2. 分镜段角标内联失活 + 删除全页红横幅；「重新分镜」去重（解 P3）。
3. 资产三过滤合并一行；「一键出图」接批量清单护栏（解 P11/P12）。
4. 章节列表虚拟化 + 行三态圆点 + 进度条（解 C1）。
5. 任务坞常驻底坞；重启/退出收进账户菜单（解 C3/C2）。
6. 剧本主按钮唯一化；场次锚点大纲（解 P8/P6）。
7. 面包屑剧名化（裸 ID→剧名下拉）。**更正（见 §12）**：剧名缺失源于数据层只存目录名，不是前端 bug，需后端补 `meta.json.name` 后再做下拉。
- 验收：`pnpm build`、`pnpm test` 全过；1453 章滚动 60fps（手动录像核）；批量按钮无法裸跑（交互拦截测试）。

### P1 · 结构重构（3–5 周）
1. 四区骨架落地（大纲/画布/检查器/底坞），右检查器成为所有详情的主入口，删新截图式大卡。
2. 分镜 Board→Stage→Reel 三视图 + 胶片条。
3. 资产 Grid/List 双视图 + 引用清单。
4. `NovelFlowPage / ChapterTablePanel` 拆分（§7 最后一行），路由 `focus/shot/asset` 锚点新增。
- 验收：三阶段共享骨架；巨型文件各 <800 行；E2E（playwright）覆盖三阶段切换与深链刷新。

### P2 · 智能增强（持续，按需）
1. 剧本对照双栏同步滚动 + 门禁 Checklist 勾选持久化。
2. Take 对比（同段多视频版本留存，B7）、3D 导演台预览的入口（B1 内容待核实是否可访问 API）。
3. 键盘地图与移动端收尾；成本账本（Token×单价）真实接入后开放。
- 验收：以单章真实出片的一端到端时长对比现状基线（待实测）。

---

## 9. 指标、风险与明确不做

### 指标
- P0 验收指标：任务误触率（批量按钮二次确认拦截数）、回退率（从分镜页回滚的点击次数）；1453 章滚动帧率；剧本找场平均点击次数（现滚动 N 下降到 1）。
- P1 验收指标：单文件行数、页面首次可交互（FCP→TTI，用 vite bundle 分析，先基线后优化）、三阶段视图切换响应。

### 风险
| 风险 | 对策 |
|---|---|
| 巨型组件拆分引入回归 | 保持 reducer 与 API 签名不动，按视图垂直拆断，每拆必跑全量 vitest；旧文件标记废弃再删（不直接删）。 |
| 右检查器与画布滚动冲突 | 沿用「内容区不滚动」原则；检查器独立 `ScrollArea`（shadcn 已有）。长检查器分段锚点。 |
| 付费护栏摩擦过度 | 清单只拦批量，不拦单段单镜；单项保持一键。 |
| 令牌改动引发 `style:check` 失败 | 新增令牌先加 `index.css @theme` 再在组件引用；任何硬编码 hex 直接打回。 |

### 明确不做（P0 不做，等确认再说）
- 不新开「成片」一级阶段（现有流水线 `novel→episode→script→storyboard→assets→prompts→video` 不另加 Tab，成片由底坞 Reel 承接）。
- 不把登录/账户体系做进工作台（除非 auth 表单已只是 `AuthGate`，不新增）。
- 不为移动端单独画设计（仅保证退化可用）；不引入画布可视化图编辑器（Miro 类）；不换前端框架。

---

## 10. 待核实清单（需要你点头的点）

- [ ] 四区骨架方向（左大纲/右检查器/底坞）vs 保持单列：**待确认**（§0 形态质疑）。
- [ ] 右检查器宽度 320px 与左大纲 240px 是否合适（桌面优先 1440–1920）。
- [ ] `streamdown` 是否真支持剧本 Markdown 的场景解析渲染（查官网待核实）。
- [ ] 批量清单的单价来源：后端 manifest 是否有出图/出片单价；若无，P0 只展示项数+模型，不展示金额。
- [ ] 资产引用数（被 N 章/M 段引用）的数据是否经 `chapter_matrix` join 可出；若后端未给，P1 再补接口（不在 P0 临时造字段）。
- [ ] 3D 导演台（即梦）能力的实际访问方式（B1 来源里对界面细节多为转述，未亲测），P2 再跟进，不在本期依赖。

---

## 11. 1:1 可交互演示（本轮新增）

- 位置：`docs/ui-redesign-demo/index.html`（单文件自包含，原生 JS + 内联 CSS；资产缩略图在同目录 `assets/`，为风格示意图，非真实出图）。
- 覆盖：四区骨架 + 三阶段画布（剧本阅读器/资产板/分镜板）+ 底部胶片条与任务坞 + 右检查器 + 命令面板（Ctrl/⌘K）+ 批量出图预检弹窗 + 亮/暗双主题。
- 数据：章节名、字数、13 项资产名册、15 段分镜的镜头文本均取自三张真实截图；第 1 章剧本正文、第 2 章第二场、道具名等截图未覆盖处为**示例数据**，界面内以「演示数据」角标注明。
- 用途：给 §0 形态确认提供可视依据——看完演示再决定四区骨架是否立项，P0 清单可独立先行。
- 演示中刻意保留的「待核实」：批量预检只显示项数与模型，不显示金额（单价接口未接入，不编造价格）。

## 12. P0 落地记录（第一批，2026-11-26 夜）

用户确认「就按这个做」后，先在真实前端落地了三条**不改后端、可独立验证**的项。栈未动：React 19 + Vite 8 + Tailwind 4 + shadcn/ui + TanStack，零新增依赖。

| P0 项 | 状态 | 改动 | 证据 |
|---|---|---|---|
| P12 批量付费预检 | 已落地 | 新增 `frontend/src/components/assets/PaidBatchDialog.tsx`：逐项勾选、提示词未就绪项禁勾并标注原因、默认只勾「未出图且提示词就绪」、确认按钮显示项数；`AssetGalleryPanel.handleGenerateBatch(codes)` 改为只执行清单回传的 code，函数不再自行决定范围 | `pnpm build` + 614 tests 全过 |
| P11 三行过滤控制器 | 已落地 | 状态过滤 Tabs（全部/已出图/待生成）改为带「出图」前缀的 Select，彻底消除相邻两个同名「全部」的语义冲突；「全部状态」下网格把待出图排前（首屏先放可执行项） | 同上 |
| C3 顶栏动作分级 | 已落地 | `OneClickShell.headerActions` 重排三层：一级常驻（任务中心带计数、命令面板）；二级分段组（主题/指令中心/设置）；三级账户菜单（重启 API、退出登录，并写明「worker 任务不受影响 / 重启期间请求会短暂失败」） | 同上 |
| P0-4 任务坞常驻 | 已落地 | 新增 `frontend/src/components/onboarding/TaskDock.tsx`：作为 `SidebarInset` 末位 flex 兄弟常驻画布下方（不覆盖内容），只显示本剧目 running 任务，逐项「类型 · 标题 · 耗时 · 进度 · 停止」；空闲时整条 0 高度；可收起，收起≠取消；耗时以服务端 `server_time` 为基准 | 3 条坞契约测试 + 621 tests 全过 |
| P3 段级失活内联 | 已落地 | 段卡头部新增「提示词待重编」角标（`prompt_state === "stale"`，tooltip 指向「保存分镜卡自动重编译 / 重出本段」）；工具栏全局红徽标降级为 `N/M 段提示词待重编` 计数，tooltip 直接列出待重编段号；「资产清单改动 N 镜建议重出」红横幅降为 `N 镜待重出 · 资产已改` 角标，并删掉其重复的「重新规划」按钮——整章重规划只剩工具栏「重新分镜」一处 | `pnpm build` + 624 tests 全过 |
| P6 场次锚点 | 已落地 | `ScriptReader` 新增 `anchorable`（场景块挂 `scene-<n>`）；新增 `ScriptSceneNav` 横向锚点条（`场N · 场景名`，点击 `scrollIntoView` 跳转）；单场章时不渲染；对照视图不开启 anchorable，避免两栏重复 id | 3 条新测试（`scriptSceneNav.test.tsx`） |
| P0-1 章节列表信息层 | 已落地（虚拟化判定不做） | 表头加完成度进度条（剧本 `doneCount / chapters`）+ 行级 `N镜失活` 角标（点进该章分镜）。**虚拟化不必要**：现列表 `PAGE_SIZE = 50` 且 `slice` 分页（`ChapterTablePanel.tsx:484`、`:1371`），1453 章不会一次性进 DOM；再引 `@tanstack/react-virtual` 属无依据加依赖 | 同上 |
| P7 步进器合一 | 核验已满足，无需改动 | 全仓阶段入口只有一个 `TabsList`（`ChapterTablePanel.tsx:1932`）；剧本内容头的「正稿/对照/原著」是视图 `ToggleGroup`，不是第二套阶段入口。grep `1. 剧本创作` 仅命中该处 + 两条测试 | grep 证据 |
| 死令牌清扫 | 已落地 | `warning` 色阶在 `index.css` 中不存在（已按 shadcn 口径删除），但仍有 5 处代码在用死类名：`StoryboardProvenance`、`ChapterScriptLiveCanvas`、`TaskCenterModal`（refusal badge + 降级提示）、`MediaReviewDialog`；统一改语义令牌（注意类→`destructive`，进度类→`info`） | `style:check` + build |

### 落地过程中被否掉的一条

原 P0 第 7 条写「面包屑剧名化（裸 ID→剧名下拉）」。实测证据：`server/state.py:98 list_projects()` 的 `name` 直接取 `projects/` 下的目录名（该剧目录就叫 `2`），`meta.json` 里也只有章节清单、没有人类可读剧名。所以面包屑显示「2」不是前端 bug，是**数据层本来就没有剧名**。根因修法要在剧目创建/导入时写 `meta.json.name` 并在 `list_projects()` 里回填 `DramaInfo.label`，属于后端与产品口径变更（还要重启服务），不在本轮 UI 范围内——已降级为待立产品项，不用前端 `label || name` 回退来假装解决。

### P1 第一批：四区骨架第一刀（2026-11-26 深夜）

| 项 | 状态 | 改动 | 证据 |
|---|---|---|---|
| 左邻章大纲 | 已落地 | 新增 `ChapterMiniOutline.tsx`：±10/+12 章窗口（不是第二份全量章节表）、状态点（done/running/failed/pending）、`N镜` 失活角标、当前行 `scrollIntoView`、底部 `j / k` 提示；`w-48`，≥1280px 才出现 | `workbenchZones.test.tsx` 2 条 |
| 右本章检查器 | 已落地 | 新增 `WorkbenchInspector.tsx`：只读，回答「这一章什么状态、缺什么、下一步点哪」——当前阶段 + 剧本（字数/场次/角色）+ 资产（清单/已出图/提示词就绪）+ 分镜（段/镜/时长）+ 需要处理（分段失活/镜失活），底部 `1 / 2 / 3` 提示；`w-72`，≥1536px 才出现。资产明细未拉取时只报清单总数，出图/提示词就绪显示「—」（未拉取 ≠ 0，不报假缺口） | 4 条（含 unknown 态） |
| 键盘层 | 已落地 | `ChapterTablePanel` 增加 `1/2/3` 切阶段、`j/k` 切相邻章；`input/textarea/contentEditable` 与 `Ctrl/⌘/Alt` 组合一律不劫持，不环绕（末章再按 j 原地不动） | Playwright 实测：j 2→3 章、k 回 2 章；在提示词 textarea 输入 `1` 阶段不变 |
| 窄画布适配（根因） | 已落地 | 四区吃掉宽度后，分镜段卡头行（标题 + 摘要 + 编辑按钮）在窄列里把标题挤成竖排：改为 `flex-wrap` + 标题 `shrink-0 whitespace-nowrap`，让动作换行而不是压标题——修的是布局约束，不是给某一宽度打补丁 | 1720px 截图前后对比（标题已恢复横排） |
| 分镜段带（P2 的「尺」） | 已落地 | 新增 `StoryboardFilmStrip.tsx`：每段按 `duration_sec` 占比分宽（不是等分），状态色 = 待重编（描边红）/ 已出片（绿填充）/ 待出片（灰），**失活优先于已出片**（旧视频是按旧稿生成的，不该标绿）；图例 + 点段号跳转。段卡补 `id=segment-N` + `scroll-mt-4` | 3 条新测试（`storyboardFilmStrip.test.tsx`）；Playwright 实测点第 8 段后 ScrollArea `scrollTop` 0 → 5577 |
| 空分镜误判（严重态，顺手修） | 已落地 | 冷加载的 2–3 秒里分镜页会先渲染「本章分镜与出片提示词尚未规划 + 一键生成」——带付费入口的假空态，存在误点重跑风险。加 `storyboardSettled`（`/storyboard/view` 落地前为 false）与读取中面板，落盘后才允许出现空态 CTA | Playwright 三次冷加载轮询：`BOOT → LOADING → READY`，未再出现 EMPTY_CTA；1 条源码门禁测试 |

**Board 缩略板暂不做（形态问题）**：本项目分镜真源是「中文卡 + 提示词」，没有镜头帧图；做出来只会是 15 个同款占位框，属于假装成视频工具。等逐镜参考图/出片回传真的落到 `storyboard/ch-NNN.json` 再上 Board，否则先做段带更诚实（`AGENTS.md §3-2` 先指形态问题）。

### P1 第三刀：资产 Grid/List 双视图（2026-11-26）

| 项 | 状态 | 改动 | 证据 |
|---|---|---|---|
| 资产列表视图 | 已落地 | 新增 `AssetListView.tsx`：一行一项（缩略图 / 名称+code+作用 / 类型 / 参考图 / 提示词 / 动作），提示词徽标复用 `assetPromptBadge`（与网格同口径：待填提示词 / 提示词就绪 · 图未就绪 / 基线占位），出图入口仍是单张 `handleGenerateSingle`，不新增批量路径；隐藏 file input 与网格共用 ref map（两视图不会同时渲染） | 3 条新测试（`assetListView.test.tsx`）；Playwright 实测 13 行、切换后网格布局不变 |
| 视图切换 | 已落地 | 工具栏加网格/列表分段按钮（`aria-pressed` 标当前视图），状态存 `useWorkspaceState(assetScope, "assetView")`，按剧目/作用域记住，不因换章重置 | 同上 |

### P1 第四刀：分镜单段聚焦 + 检查器门禁（2026-11-26）

| 项 | 状态 | 改动 | 证据 |
|---|---|---|---|
| 单段聚焦 / 分段总览 | 已落地 | `StoryboardFilmStrip` 右上角分段按钮（`aria-pressed`），默认仍是「全部段」；聚焦时画布只渲染选中段（`visibleSegments`），但段带仍显示全量 15 段的状态色与失活计数——聚焦是「放大镜」，不是删掉其它段。点段带编号在聚焦模式下只切选中段，不再滚动（列表已只剩一段）；选中段在段带上加 `ring-2 ring-primary/50` | Playwright：全部段 15 张「编辑分镜卡」，点「单段聚焦」→ 1 张；点第 8 段 → 标题「段 8」；切回「全部段」→ 15 张。测试含默认两段 + 聚焦 1 段 + 复原 |
| 段索引不因聚焦错位 | 已落地 | 聚焦后 `map` 只用一段，若沿用 map 下标会把尾段误判成非尾段（尾段才允许 4~15 秒）。改为在段卡内 `findIndex` 按 `segment_id` 回算真实下标，尾段判定与保存门禁跟全量模式一致 | `chapterTablePanel.test.tsx` 聚焦后仍可编辑尾段并通过保存断言 |
| 检查器「本章门禁」 | 已落地 | 复用检查器 4 行门禁，全部真实数据：剧本正稿（状态 + 字数）、资产提示词 `8/13`、参考图 `0/13`、分镜提示词 `15 段 · 15 待重编`；未拉取（unknown）不显示绿灯，避免假通过 | `workbenchZones.test.tsx` 门禁行 |
| 人工核验清单 | 已落地 | 「人工核验 · 机检看不见」四项（钩子开场 / 情绪转折 / 台词口语化 / 台账与正文一致），勾选状态按 `studio:uiChecks:<剧目>:<章>` 存 localStorage，切章重新加载、换章不串；只记录人的判断，不参与任何自动门禁 | 3 条新测试；Playwright 勾选后 `aria-checked=true`、刷新页面仍在 |

聚焦模式截图：`docs/ui-redesign-demo/verify/storyboard-focus-mode.png`、`storyboard-focus-seg8.png`、`inspector-gates.png`；门禁后 `640 tests / 36 files` 全过，`frontend/dist` 已重建。

### P1 第五刀：演示壳层对齐（2026-11-26）

用户反馈「为什么和演示不像」后逐项对图（演示 1920×1000 截图 `verify/demo-1920.png` vs 真实前端 `verify/rail-storyboard.png`），差的不是配色，而是演示里的**壳层与内容形态**。这一刀只做能从真实数据长出来的部分：

| 项 | 状态 | 改动 | 证据 |
|---|---|---|---|
| 全局图标栏 rail | 已落地 | 16rem 文字侧栏收成 56px 图标栏（logo + 我的剧目 / 原著与章节 / 指令与词典中心 + 主题 / 设置）；顶栏去掉 SidebarTrigger 与主题/指令/设置三段按钮组，只留任务、命令与更多；岗位统计不再占一整列，剧本进度移到章节大纲底部（`2/1453`） | `workbenchSidebar.test.tsx` 5 条（含导航/主题/设置接线）；Playwright 实测 `nav[aria-label="主导航"]` 5 个按钮 |
| 章节大纲搜索/筛选/跳章 | 已落地 | 表头改「章节大纲 · 共 N 章」+ 搜索框（`/` 聚焦、Esc 清空）+ 状态筛选（全部/已生成/待开场/有失活）；默认仍渲染邻章窗口，搜索与筛选跨全量章节（命中上限 100 条，防 1453 行塞 DOM）；底部加「跳到章」输入（Enter 跳转）与 `j/k` 提示 | `workbenchZones.test.tsx` 10 条（搜索命中窗口外第 35 章、筛选有失活、跳章回车）；Playwright 搜索 `1400` 命中 1 行 |
| 16:9 镜头帧位 | 已落地 | 逐镜只读行左侧加 16:9 帧位：有 `frame_url/frame/image_url/thumbnail_url` 就显示真图，没有就明确标「16:9 帧位 · 待出图」，不用占位图冒充画面；底部标「镜 N / 时长」 | `rail-storyboard.png`；无帧项目不再是一行纯文字 |
| 底坞胶片条 | 已落地 | 段带从画布顶部移到底部（`dock` 变体，`border-t`），成为常驻胶片条：段宽按秒数、状态色、点段号跳段、右侧保留「全部段 / 单段聚焦」；画布滚动时胶片条固定可见 | `storyboardFilmStrip.test.tsx` 4 条；`rail-storyboard.png` |

仍然没有做成「一模一样」的三处，原因不是没时间，而是做了就是假象或撞现有架构：

1. **Board 封面墙/镜头缩略图**：演示里只有第 1–2 镜有图，其余是「16:9 帧位」占位——这一层已经按演示的方式落地；真正的封面墙要等逐镜帧图落库，现阶段铺 15 个同款灰框只是假装成视频工具。
2. **顶栏阶段步进器居中**：真实阶段入口只有 `ChapterTablePanel` 里那一个 `TabsList`（带每阶段计数），复制到顶栏会变成第二个步进器，违反 P7 已确认的「唯一入口」；要搬必须把 tab 状态和计数一起上提，属于 `NovelFlowPage/ChapterTablePanel` 拆分，不能在这一刀里硬拷。
3. **底坞任务行 + 回填槽**：`TaskDock` 仍是「有任务才出现」，回填槽仍在段卡底部（P5 未接）。演示把两者常驻化，需要先定「全局坞 vs 段级回填」的归属，不然会造出两个回填入口。

### P1 第六刀：剩下三项全部补齐（2026-11-26 深夜）

用户要求「三个都做」，即第五刀列出的三处偏差。这一刀把三项都落到真实代码，不靠 CSS 伪装：

| 项 | 状态 | 改动 | 证据 |
|---|---|---|---|
| 顶栏阶段步进器（唯一入口） | 已落地 | 新增 `DetailStageStepper.tsx`：三段胶囊 + 完成勾 + 当前章真实计数（剧本字数 / 资产项 / 分镜段数，失活加红点）。面板新增 `onStageMetaChange` 上报当前章三阶段口径，Shell 顶栏居中渲染；宽屏（≥1280）时面板隐藏自己的 `TabsList`，窄屏仍由面板接管——任何宽度都只有一个阶段入口。点阶段只改 `novelUiState.tab`（URL `.../{stage}`，replace），不复制第二份 tab 状态 | `detailStageStepper.test.tsx` 2 条；Playwright 实测点「资产库」URL 变 `/assets`、`aria-pressed` 跟随，页内 `TabsList` 计数 0；1200px 宽时顶栏步进器 0、页内 tabs 1 |
| 封面墙（Board） | 已落地 | 新增 `StoryboardBoard.tsx`：一段一张 16:9 封面（有 `frame_url/frame/image_url/thumbnail_url` 用真帧，没有明写「16:9 帧位 · 待出图」），标段号/时长/镜数/状态，失活描边红；点封面切到「单段聚焦」并定位该段。分镜工具栏加第三视图「封面墙 (N段)」，与「分段与出片 / 逐镜成稿」并列 | `storyboardBoard.test.tsx` 2 条；Playwright 封面墙渲染 15 块占位（本项目 0 张帧图，不拿参考图冒充） |
| 底坞任务行 + 回填槽（P5） | 已落地 | 胶片条下方加常驻任务行：当前段号 + 真实状态（提交中 / 排队中 / 成片已回填 / 待出片），右侧「回填视频 · 拖入 MP4」槽直接落到当前段（复用 `handleUploadSegmentVideo`），不再要求用户滚回段卡底部找回填区；没有进度数据时不编造百分比，真实队列进度仍由全局 `TaskDock` 呈现 | `final-workbench.png`（段 1 · 待出片 / 回填视频 · 拖入 MP4）；与 `TaskDock` 无重复入口：坞内只回填、队列只在 TaskDock |

门禁：`build` 通过，**647 tests / 38 files 全过**；截图 `stage-topbar.png`、`stage-topbar-assets.png`、`storyboard-board.png`、`final-workbench.png`。仍未做的只剩 `NovelFlowPage / ChapterTablePanel` 拆分、路由 `focus/shot/asset` 锚点，以及等逐镜帧图落库后的真封面（当前封面墙结构已就位，接图即用）。

响应式实测：1440px 只出左大纲、画布满宽；1720px 两侧齐全、中央画布约 925px；1920px 中央画布约 1120px，分镜双栏舒展。栈与依赖未动。

### 尚未启动（P0 之外）

- 任务坞只做「进行中」，**回填槽（P5）未接**：拖入回填仍埋在段卡底部，等资产/出片链路收紧后再定落点。
- 四区骨架、资产 Grid/List、分镜段带、单段聚焦、检查器门禁、图标栏 rail、大纲搜索/筛选/跳章、16:9 帧位、底部胶片条、顶栏阶段步进器、封面墙、底坞任务行/回填槽均已落地；仍属 P1 未开始的是：`NovelFlowPage / ChapterTablePanel` 拆分、路由 `focus/shot/asset` 锚点。封面墙的结构已按 16:9 帧位建好，等逐镜帧图真落库后直接显示真图。
- 本两批只改前端，未跑 `pytest`、未重启后端（无 server 改动）。界面级肉眼复验需在后端起服务后做。

## 附录 A：一页速查（P 编号 ↔ 修复）

| 编号 | 痛点一句话 | 修复位置 |
|---|---|---|
| P1 重复按钮税 | 15 段重复四按钮 | 分镜板：动作随选中段出现（§5.3） |
| P2 纯文本分镜 | 无图无尺 | Board 缩略图 + 胶片条比例尺 |
| P3 横幅失活 | 红横幅不指路 | 段角标数字 + 右栏逐镜诊断 |
| P4 全局段级混排 | 顶栏拥挤 | 全局设置收进 Popover |
| P5 回填埋点 | 拖入区埋在段卡底 | 底坞右端常驻槽 |
| P6 长文无导航 | 剧本无目录 | 场次锚点 Navigator |
| P7 嵌套 Tab | 两级 Tab 系统 | 步进器合一 + 视图开关分层 |
| P8 出口无主次 | 四按钮同权 | 唯一主按钮 |
| P9 文档读者感 | 无门禁就地 | 检查器门禁卡 + Checklist |
| P10 资产同权占位 | 13 全占位同权重 | 状态分组 + 真实缩略图/骨架 |
| P11 三行过滤浪费 | 纵向三行控制器 | 单行工具栏 |
| P12 批量付费裸奔 | 一键出图(13)裸跑 | 预检清单护栏（§6 原则 3） |

## 附录 B：查阅路径
- 前端栈：`frontend/package.json`、`frontend/src/index.css`、`frontend/src/router.tsx`、`frontend/src/App.tsx`、`frontend/src/components/onboarding/OneClickShell.tsx`、`frontend/src/components/onboarding/NovelFlowPage.tsx`、`frontend/src/components/onboarding/novel/ChapterTablePanel.tsx`
- 行业来源：见 §2 表内每个链接（Runway/Toon Boom/Frame.io/ShotGrid/Highland/Final Draft/ComfyUI/Linear/Notion/Kling/InVideo/即梦报道）

