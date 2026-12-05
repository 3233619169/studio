# 前端可维护性诊断与重构方案（2026-12-05）

- 目标：**提高可维护性**（不是减体积）。只出方案，不改代码。
- 技术栈不动：React 19 + Vite 8 + Tailwind 4 + shadcn/ui + TanStack，**不引新运行时**。
- 数据来源：本轮四个只读审计（`.tmp/maint-audit/A-structure.md` / `B-duplication.md` / `C-types.md` / `D-tests.md`）+ 既有体积审计（`.tmp/bundle-audit/`、`docs/frontend-bundle-audit-2026-12-05.md`）。
- 口径：行数 `[IO.File]::ReadAllLines().Count`（可复现 215 文件 / 68,437 行）；业务源码 40,643 行。

---

## 0. 结论（先行）

1. **可维护性的主要矛盾不是重复代码，是 11 个巨石文件。** 11 个 >800 行的非测试文件合计 **19,375 行，占业务源码 47.7%**；重复代码经指纹复核只有 **约 110 行 / 0.33%**。继续做大范围 DRY 抽象是错的方向。
2. **最该动的是三个文件，而且它们正好是最常改的**：`lib/novelFlow.ts`（3,907 行 / 117 导出 / 308 分支）、`NovelFlowPage.tsx`（3,167 行 / 66 hooks / 221 分支）、`ChapterTablePanel.tsx`（2,937 行 / 62 hooks / 179 分支 / 扇出 34 全仓最高）。`ChapterTablePanel` 近半年被改 13 次（+5,600/−2,663），却没有任何直接覆盖率记录。
3. **没有运行时循环依赖**：798 条静态边里 9 个环、2 个 SCC，**回边全部是 `import type`**（运行时值导入图 0 环）。真正的问题是 2 条 `lib → @/App` 的类型回环，以及 `lib/novelFlow.ts:9 → api/streaming.ts` 的**值导入倒置**——纯 reducer 反向依赖传输层，导致状态机单测必须绕过网络层。
4. **类型逃逸 381 处 / 9.37 每千行，风险高度集中**：`api/` 仅 3,699 行却占 95 处（25.7/千行，业务均值 2.7 倍），`api/actions.ts` 一个文件 62 处（44.35/千行，含 43 个 `any`）。`strict: true` 已开，抑制注释只有 2 处，说明团队不是靠关闸过关——问题是 API 助手签名整体丢了类型。
5. **测试投入与风险错配**：覆盖率只采 `src/lib/**`（11 个文件，行覆盖 96.75%），组件/api/hooks 不在采集范围；章节/剧本/分镜 UI **19,569 行源码只配 3,312 行测试（0.17）**，提示词工作台 **5,745 : 477（0.083）**；`TaskCenterModal`、`SettingsModal`、`usePromptStudioData`、`OneClickShell` 四个巨型文件在测试目录**零引用**。
6. **拆组件库对可维护性是净减分。** 现在你维护 3,564 行封装 + 一条依赖升级路径；自研 Dialog/Select/Menu/Tooltip/ScrollArea 后要自己维护 **约 39 项行为、17 项 APG 必需键盘交互**，外加 823 个 JSX 使用点的 API 迁移。加分方向是"收口 shadcn 用法"，不是"拆除"（见 §2）。

---

## 1. 诊断

### 1.1 巨型文件：11 个文件装了一半业务代码

| 文件 | 行数 | 导出 | 顶层函数 | hooks | 分支块 | 扇入 | 扇出 | 近半年触碰 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| lib/novelFlow.ts | 3,907 | 117 | 116 | 0 | 308 | 22 | 3 | 6（+4,857/−950） |
| onboarding/NovelFlowPage.tsx | 3,167 | 2 | 11 | 66 | 221 | 1 | 30 | 4（+4,554/−1,387） |
| onboarding/novel/ChapterTablePanel.tsx | 2,937 | 10 | 9 | 62 | 179 | 4 | **34** | **13（+5,600/−2,663）** |
| api/streaming.ts | 1,739 | 58 | 29 | 0 | 100 | 22 | 4 | 1（+1,739/0） |
| onboarding/novel/ChapterScriptLiveCanvas.tsx | 1,583 | 5 | 7 | 13 | 62 | 4 | 10 | 3（+1,781/−198） |
| api/actions.ts | 1,397 | 14 | 18 | 0 | 31 | **44** | 5 | 7（+1,446/−49） |
| modals/TaskCenterModal.tsx | 1,060 | 1 | 9 | 9 | 24 | 1 | 17 | 2（+1,078/−18） |
| assets/IdentityEditorDialog.tsx | 1,033 | 2 | 1 | 25 | 22 | 4 | 10 | 3（+1,034/−1） |
| modals/SettingsModal.tsx | 881 | 1 | 1 | 29 | 15 | 1 | 16 | — |
| prompts/usePromptStudioData.ts | 862 | 8 | 6 | 32 | 61 | 1 | 6 | — |
| onboarding/OneClickShell.tsx | 809 | 4 | 4 | 11 | 30 | 1 | 23 | 5（+1,105/−296） |

判读（用数字说事，不说"职责过多"）：

- `novelFlow.ts` **零 hooks、零组件、116 个顶层函数**：状态类型、action 联合、reducer、错误文案、时间/文案格式化、派生选择器全在一个文件，是"逻辑巨石"。
- `NovelFlowPage.tsx` **66 个 hooks 调用 + 221 个分支 + 只有 1 个导出组件**：编排、订阅、副作用、视图拼装四件事写在同一个函数体内。
- `ChapterTablePanel.tsx` **62 个 hooks + 38 个 useState + 扇出 34**：表格编辑、行内状态、缓存、弹窗开关、保存锁全在一处，且是全仓改动最频繁的文件。
- `api/actions.ts` 扇入 44（业务侧最高）：任何签名变动都会辐射 44 个文件，而它的 62 处类型逃逸又最集中——扇入与类型松散叠在同一文件，是最大的单点风险。

### 1.2 依赖结构：没有运行时环，但有三处倒置

| 指标 | 实测 |
|---|---|
| 内部静态边 | 798（其中 `import/export type` 138 条） |
| 动态 `import()` | 10（全部是 React.lazy 分包） |
| 全静态环 | 9 个 elementary 环 / 2 个 SCC |
| 运行时值导入环 | **0 环 / 0 SCC** |
| 硬分层越界 | 41 条，其中 33 条是 shadcn 惯例 `ui → lib/utils.ts` |

需要处理的三处（其余是噪声）：

- `lib/novelScriptView.ts:1`、`lib/novelUiStateStorage.ts:1` → `import type ... from "@/App"`：**lib 反向依赖 App**，构成 SCC-A 的 8 个类型环。
- `components/onboarding/NovelFlowPage.tsx:112`、`OneClickShell.tsx:22` → `@/App` 类型：页面反向依赖壳层。
- `lib/novelFlow.ts:9 → api/streaming.ts`（**值导入**）：纯状态机用 `recordStreamActivity` 之类的传输层函数，层次倒置。这是后续 A2 拆分的硬阻塞——不先断开，reducer 永远无法脱离网络层单测。

扇入枢纽（改动的辐射面）：`lib/utils.ts` 80、`types/index.ts` 66、`components/ui/button.tsx` 58、`api/actions.ts` 44、`ui/badge.tsx` 30。

### 1.3 重复逻辑：怀疑基本被证伪

- **"两套状态机"不存在**：`FlowState`/`FlowAction`/`reduceFlow` 只存在于 `lib/novelFlow.ts:383/482/1812`；`NovelFlowPage.tsx:408-411` 只做 `useState<FlowState>` + `dispatch`；`novel/` 下 38 个 useState 全部是面板局部 UI 态。唯一例外是页面手抄了 `groupForCard`（`NovelFlowPage.tsx:296-302` vs `lib/novelFlow.ts:3875-3881`，Jaccard 0.971，7 行）。
- **两个巨型面板没有重复的取数/轮询/分页/排序**：全站 0 分页、0 排序状态；轮询只在 `hooks/use-polling.ts` 与 `useTaskEventsStream.ts`。唯一双写是资产清单（`FlowState.assetLists` 与面板 `localAssets` 各一份，同一 `api.getAssetList` 拉两次）。
- **三个 prompt hook 实为一个文件的三个导出**（`usePromptStudioData.ts:32/175/507`），数据/草稿/动作分层清晰，无重复请求。
- **证实 12 组重复、约 110 行（0.33%）**：搜索热键 effect 逐字一致（`AssetGalleryPanel.tsx:196-206` ↔ `ChapterMiniOutline.tsx:96-106`，Jaccard 1.000）、`issuesTextOf` 同文件内重复（`streaming.ts:1039-1052` ↔ `1183-1196`，0.972）、`formatTaskDuration` ↔ `formatDuration`（`OneClickShell.tsx:118-124` ↔ `TaskCenterModal.tsx:108-114`，0.926）、`isObject` ↔ `isRecord`（0.923）、`assetHeroRole` ↔ `heroRoleForKind`（0.833）、`parseNovelChapter` ↔ `parseChapterParam`（0.765）。
- **Dialog 同构**：13 个 `*Dialog.tsx`；`ConfirmDialog.tsx:23-63` 与 `PlanModeDialog.tsx:25-63` 的 footer 按钮组逐字一致（0.822）；`IdentityEditorDialog.tsx:629-647` 与 `LookEditorDialog.tsx:178-194` 的外壳+错误条同构（0.885）。

> 结论：重复只值 110 行，**DRY 不是本轮的杠杆**；把 110 行抽成公共件可以作为副产物，不应单独立项。

### 1.4 类型逃逸：381 处，7 成风险在 api 层

| 分桶 | 行数 | any | 其他 `as` | 非空断言 | 抑制 | 合计 | 密度（/千行） |
|---|---:|---:|---:|---:|---:|---:|---:|
| 业务 | 40,643（指定分母） | 81 | 289 | 6（真实） | 2 | **381** | **9.37** |
| 其中 `api/` | 3,699 | 50 | 44 | 1 | 0 | 95 | **25.7** |
| 其中 `api/actions.ts` | 1,398 | 43 | 19 | 0 | 0 | **62** | **44.35** |
| 测试 | 16,107 | 4 | 158 | 12 | 0 | 174 | 10.80 |
| `schema.d.ts` | 7,085 | 0 | 0 | 0 | 0 | 0 | 0 |

真风险集中在三处（都有 file:line）：

- `api/actions.ts:530-533`：`get/post(path: any, init?: any)` + `body as any`，同文件另有 6 处 `post<any>`/`get<any>`——**助手签名整体丢了类型**，44 个调用方全部失去检查。
- `api/streaming.ts:1074-1079`、`1658-1664`：`parsed as StudioStreamEvent & Record<string, unknown>`、`as unknown as AssetListResponse`（业务内双重断言 4 处）——SSE 事件联合被整体覆盖。
- 12 处 `catch (e: any)`（`SettingsModal`、`usePromptStudioData`、`PromptInspectorView` 等），把 strict 下的 `unknown` 又打回 `any`。

无害惯例（不计入整改指标）：`as const` 29、Radix 回调枚举收窄 10+、shadcn 包装件 `as` 57（35 文件）、`as Record<string, unknown>` 34、`getElementById('root')!`。

严格开关现状：`strict: true`、`noFallthroughCasesInSwitch: true`；`noUncheckedIndexedAccess` / `exactOptionalPropertyTypes` / `noUnusedLocals` / `noUnusedParameters` 未开。CLI 试跑（未写回配置）：索引访问 **+258 错误（业务 120）**、可选属性 +108（业务 106）、未用变量/参数 +91（业务 76）；基线 `tsc --noEmit` 0 错误。

### 1.5 测试：96.75% 是"lib 子集"的假象

- `vitest.config.ts` 的 `coverage.include = ["src/lib/**/*.{ts,js}"]`：只有 11 个 lib 文件被采集（行 96.75%、语句 93.82%、函数 95.53%、分支 89.37%）。**组件、api、hooks 共 150 个文件不在采集范围**——不是 0%，是没有度量。
- 测试:源码 比值：novelFlow 类 **1.25**、资产 0.94、SSE 0.77、章节 UI **0.17**、提示词 **0.083**、其它（登录/管理台/HTTP 门面/types/ui）**0.014**。
- 测试目录**零引用**的巨型文件：`TaskCenterModal.tsx`(1,060)、`SettingsModal.tsx`(881)、`usePromptStudioData.ts`(862)、`OneClickShell.tsx`(809)。
- E2E 有 11 spec / 15 用例，覆盖登录→建剧→分集→资产→分镜→导出入口→管理台、深链与 URL 现场保持、主题与资产弹层；真实 LLM 与出片链路未覆盖。
- 高频改动 × 无覆盖率记录 Top：`ChapterTablePanel`(13 次)、`NovelFlowPage`(4)、`actions.ts`(7)、`PromptStudioPage`(3)、`AssetGalleryPanel`(4)。

---

## 2. 拆掉组件库：对可维护性是加分还是减分？

**结论：净减分，且是把一次性迁移成本换成永久维护成本。** 量化对比如下。

| 维度 | 现状（保留 shadcn + Radix） | 自研后（只留 Tailwind） |
|---|---|---|
| 你要维护的封装代码 | 3,564 行 / 35 文件，其中 **33 个被业务实际使用** | 仍要写同等样式层 + 新增 ~6 个原生实现模块 |
| 你要维护的行为项 | **0**（由 Radix 契约承担） | **约 39 项**：Dialog 10、Select 11、Menu 10、Tooltip 5、ScrollArea 3 |
| 你要维护的无障碍条目 | 0（Radix 保证；`components/ui` 里只有 `sr-only` 文案这类样式件） | **至少 17 项 APG 必需键盘交互**：Dialog 4+焦点归还、Listbox 2、Menu 触发器 2 + 菜单内 7 |
| 行为层代码量归属 | `vendor-ui` 里 @radix-ui 125,495 B，由上游维护 | 等价逻辑变成你仓库里的代码，升级/修 bug 都归你 |
| 升级成本 | 一次依赖版本 bump | 每次浏览器行为变化（滚动锁、焦点、`inert`、CSS `:has`）自己跟 |
| 使用点迁移面 | 0 | **215 条 import + 823 行 JSX 使用点** 需要改签名 |
| 回归保护 | 行为由上游测试 + 你的 E2E；删层后需要为每个浮层补键盘/读屏用例 | 自研后这些用例从"可选"变成"必需" |
| 现状的维护**负债**（该修的） | 双入口：4 个文件用伞包 `radix-ui`、17 个用 `@radix-ui/react-*`；`sidebar.tsx` 710 行业务零消费；21 个文件绕过 `ui/sonner` 直连 `toast()` | 拆层并不能消除这些债，只是把债换成更大的债 |

补充两条外部事实（来源见 §6）：shadcn/ui 官方明确"不是组件库，是把源码给你"（https://ui.shadcn.com/docs ）；Radix 单原语 gzip 成本 Dialog 12.9 kB、Select 29.7 kB、DropdownMenu 29.6 kB（https://bundlephobia.com/package/@radix-ui/react-dialog ）。也就是说，**删掉 ui 层省不下体积**（行为层仍在依赖里），**却要让 17 项 APG 交互变成你的常驻维护项**。

**加分方向是"收口"而不是"拆除"**（已计入 A5）：统一 Radix 导入入口（4 个文件）、删 `sidebar` 710 行死件、`toast` 统一走 `ui/sonner`（21 处绕过）、`ui` 层只做样式不改行为。这三件合计 **-756 行、-21 条绕过路径**，且不新增任何自研行为。

---

## 3. 重构方案（5 个动作，按执行顺序）

> 统一约束：每个动作 = 一个 `agent/<topic>` 分支上的一组 commit，**一个 commit 一个逻辑变更**；不 push、不开 PR（留给用户决定）；不引新依赖；不改 API 契约（`export_openapi.py` 必须零 diff）；每个动作单独可回滚。

### A1 · 先建护栏：把覆盖率口径扩到组件/api/hooks

| 项 | 内容 |
|---|---|
| 目标文件 | `frontend/vitest.config.ts`（`coverage.include`）、新增 `src/__tests__/` 用例 3 个 |
| 动作 | `coverage.include` 由 `src/lib/**` 扩到 `src/**/*.{ts,tsx}`，显式排除 `src/api/schema.d.ts`、`src/components/ui/**`、`src/__tests__/**`；阈值沿用现有 lines/fn/statements 70、branches 60（不提高，避免一上来就红） |
| 补测对象 | `ChapterTablePanel`（分章切换 + 行内保存失败回滚）、`NovelFlowPage`（dispatch 序列 → 视图状态）、`api/actions`（`get/post` 的路径与错误解包契约） |
| 预计规模 | 源码 0 行改动；测试 +约 600 行 |
| 风险 | 低。唯一风险是新口径把大量文件计为低覆盖，需先把阈值按现状落一次基线再逐步抬 |
| 验证 | `pnpm --dir frontend test`（绿）、`pnpm --dir frontend exec vitest run --coverage`（产出含 components/api 的 lcov） |
| 回滚 | 单 commit 回滚，无源码影响 |
| 为什么排第一 | A2/A3 是纯移动重构，4,798 行的 `novelFlow.test.ts` 只护得住 lib；两个页面/面板没有直接测试，先动手等于盲拆 |

### A2 · 拆 `lib/novelFlow.ts`：按职责分层，不按阶段切

| 项 | 内容 |
|---|---|
| 目标文件 | `lib/novelFlow.ts`（3,907 行 / 117 导出 / 308 分支） |
| 拆分边界 | **按职责**（阶段枚举已经承担了"按阶段"的维度，再按阶段切会把共享机制复制成 N 份）：`novelFlow/types.ts`（FlowState/FlowAction/请求态，约 550 行）→ `novelFlow/reduce.ts`（`reduceFlow` + 各事件 reducer，约 1,600 行）→ `novelFlow/selectors.ts`（派生/状态判定，约 700 行）→ `novelFlow/format.ts`（文案/时长/章节标题格式化，约 450 行）→ `novelFlow/index.ts`（公共 API barrel，约 60 行） |
| 预计减少 | 单文件 3,907 → 最大 1,600（**-59%**）；22 个引用方 0 改动（barrel 保持公共 API） |
| 前置 | `lib/novelFlow.ts:9 → api/streaming.ts` 的值导入先下沉（`recordStreamActivity` 属传输层，改为在调用方注入或挪到 `lib/streamActivity.ts`），否则拆分后子模块仍反向依赖 api |
| 风险 | 中。纯移动 + 重导出，行为不变；4,798 行测试是硬护栏 |
| 验证 | `pnpm --dir frontend test`（`novelFlow.test.ts` 一行不改必须全绿）、`pnpm --dir frontend run build`、手工回归 `/p/{id}/novel/{ch}/script` 走一遍分集→剧本→分镜 |
| 回滚 | 4 个 commit（types / reduce / selectors+format / barrel 收尾），任一 commit 可单独 revert |
| 副产物 | 顺手消掉 3 组重复：`groupForCard`（`NovelFlowPage.tsx:296-302` 改 import）、`isRecord`、`heroRoleForKind` |

### A3 · 拆两个巨型页面/面板：先抽 effect 层，再按视图区切

| 项 | 内容 |
|---|---|
| 目标文件 | `onboarding/NovelFlowPage.tsx`（3,167 行 / 66 hooks / 扇出 30）、`onboarding/novel/ChapterTablePanel.tsx`（2,937 行 / 62 hooks / 38 useState / 扇出 34） |
| 拆分边界 | **按状态机切片 + 副作用分层**，不是按行数均分：①`useNovelFlowSubscriptions`（台账轮询 + 任务流 + 流式编排，三个订阅合成一个 hook）②`useNovelFlowDerived`（`FlowState` → 视图模型的派生）③页面壳只留 JSX 组装；面板按**视图区**切：原文/剧本/分镜三个 tab 面板 + 行编辑器 + 弹窗宿主 |
| 预计减少 | NovelFlowPage 3,167 → 壳约 700（**-78%**），新增 3 个 hook（各 400–700）+ 2 个视图组件；ChapterTablePanel 2,937 → 面板约 800（**-73%**），3 个 tab 面板各 400–600、行编辑器约 600 |
| 风险 | **高**。hooks 顺序与 effect 依赖是行为的一部分；必须先有 A1 护栏 |
| 验证 | `pnpm --dir frontend test`、`pnpm --dir frontend run build`、E2E `07-routing` / `08-chapter-url` / `04-storyboard` 三支必须过；手工回归：章节切换、行内保存/失败、分段重生成、取消任务、资产弹层 |
| 回滚 | 每抽一个 hook / 一个视图区一个 commit；纯移动不改行为，可逐个 revert |

### A4 · api 层类型收口 + 依赖倒置修复

| 项 | 内容 |
|---|---|
| 目标文件 | `api/actions.ts`（62 处逃逸）、`api/streaming.ts`（24 处）、`lib/novelFlow.ts`（`isRecord` 等）、12 处 `catch (e: any)` |
| 动作 | ①`get/post/put` 签名收紧为 `path: string`、`init?: RequestInit`，删除 6 处 `post<any>`/`get<any>`，响应类型从 `schema.d.ts` 派生；②SSE 事件按 `event` 字段做窄化分支，替换 4 处 `as unknown as T`；③`catch (e: any)` → `unknown` + `ApiError` 守卫；④把 `parseSseFieldLines` / `consumeSseStream` 的纯解析部分下沉 `lib/streamEvents.ts`，断开 `lib → api` |
| 预计减少 | `api/actions.ts` 62 → ≤20；`api/` 95 → ≤45；业务逃逸 381 → 约 300 |
| 分步 | 先修 5 个索引访问热点（`ChapterScriptLiveCanvas` 15、`novelFlow` 15、`ChapterTablePanel` 14、`promptDiff` 11、`ChapterMiniOutline` 10，占业务 120 处的一半），再一次性开 `noUncheckedIndexedAccess`（TS 无按文件开关，只能全局） |
| 风险 | 中。类型收紧会在 tsc 暴露真实调用点错误——这正是收益；`exactOptionalPropertyTypes` 收益低（108 处多为语义差异），本轮不做 |
| 验证 | `pnpm --dir frontend run build`（含 `api:check:committed` 与双 tsconfig tsc）、`pnpm --dir frontend test`、`.\scripts\python.ps1 scripts\export_openapi.py` 零 diff |
| 回滚 | 签名收紧与解析下沉分两个 commit，各自可回滚 |

### A5 · 分层与一致性收尾（维护性净收益最直接的一组）

| 项 | 内容 | 量化 |
|---|---|---|
| 类型下沉 | 把 `App.tsx` 里的 `StudioLocation` / `NovelDetailTab` / `NovelScriptView` / `StudioNavigate` 移到 `types/studioNav.ts`，改 `lib/novelScriptView.ts:1`、`lib/novelUiStateStorage.ts:1`、`NovelFlowPage.tsx:112`、`OneClickShell.tsx:22` 四处 import | 消除 **9 个类型环 / 2 个 SCC** + 4 条越界，`lib → App` 反向依赖归零 |
| ui 入口统一 | 4 个用伞包 `radix-ui` 的文件（collapsible/switch/toggle-group/toggle）统一成 `@radix-ui/react-*` 直连 | 1 条依赖路径，避免同一原语两套版本解析 |
| 删死件 | `components/ui/sidebar.tsx`（710 行，业务零消费、仅 `workbenchSidebar.test.tsx` 包裹）+ `toggle.tsx` 并入 `toggle-group` | **-756 行**，`toggle-group.tsx:6` 1 处改动 |
| toast 收口 | 21 个业务文件 + 2 个测试改走 `@/components/ui/sonner`，不再直连 `sonner` | **-21 条绕过路径**，换 Toast 实现只改 1 处 |
| Dialog 同构 | `PlanModeDialog` 收进 `ConfirmDialog`（0.822）；新增 `EditorDialogShell`（外壳+错误条，0.885）给 Identity/Look 两个编辑器 | 约 **-110 行** 重复，13 个 Dialog 收敛成 3 种形态 |
| 门禁化 | 把 `.tmp/maint-audit/audit_structure.py` 提升为 `scripts/check_frontend_layers.py`，检查「运行时环 = 0」「lib 不依赖 api / App」「ui 不依赖业务」，接入 `pnpm run build` 前置 | 防回潮：本次修完的环与倒置不会再长回来 |
| 风险 | 低–中。删 sidebar 需同步改 1 个测试；类型下沉是编译期改动 |
| 验证 | 全部门禁 + 管理台 `/admin` 与任务中心手工点一遍（sidebar/toggle 相关） |
| 回滚 | 5 个独立 commit，互不依赖 |

---

## 4. 顺序与里程碑

依赖关系：A1 → A3（无护栏不拆页面）；A2 与 A3 可并行，但 A2 先做能提前拿到 `groupForCard` 等的收口；A4 独立，可与 A2 并行；A5 最后（门禁脚本要等 A4 的倒置修完才可能为 0）。

| 里程碑 | 内容 | 工期 | 出口条件 |
|---|---|---|---|
| M0 | A1 护栏 | 2–3 天 | 覆盖率产物包含 components/api；3 个新用例过 |
| M1 | A2 拆 novelFlow | 3–4 天 | `novelFlow.test.ts` 未改动且全绿；单文件 ≤1,600 行 |
| M2 | A3 拆两个页面/面板 | 5–7 天 | 两文件各 ≤900 行；E2E 07/08/04 过 |
| M3 | A4 类型收口 + 倒置修复 | 3 天 | `api/actions.ts` ≤20 处逃逸；lib 不再 import api |
| M4 | A5 分层收尾 + 门禁化 | 2–3 天 | `check_frontend_layers.py` 0 环 / 0 倒置，并接入 build |

每步的固定门禁（顺序不可省，与 AGENTS.md 一致）：

```powershell
.\scripts\python.ps1 -m pytest -q                     # 后端未动，仍须绿
pnpm --dir frontend test                              # vitest
pnpm --dir frontend run build                         # style:check + api:check:committed + tsc×2 + vite build
.\scripts\python.ps1 scripts\export_openapi.py        # 必须零 diff
git status --short                                    # 只应出现本步文件
.\scripts\python.ps1 scripts\clean_workspace.py       # 收尾自洁
```

手工回归点（每步都跑，URL 契约见 `frontend/src/router.tsx`）：`/`、`/p/{id}/novel/{ch}/script`、`/assets`、`/storyboard`、`/p/{id}/prompts`、`/prompts`、任务中心、设置、导出对话框；A5 另加 `/admin`。

---

## 5. 明确不做的

- **不拆 Radix / 不删 ui 层**：见 §2，净减分为维护性负债。
- **不做大范围 DRY**：重复只有 110 行（0.33%），抽象收益低于耦合成本；只做 A5 里点名的那几组。
- **不引状态库**（Zustand/Jotai/Redux）：`reduceFlow` 已经是单一真源，问题在文件体积与层次，不在状态方案。
- **不全量开 `exactOptionalPropertyTypes`**：108 处报错多为"可选属性传 undefined"的语义差异，收益低于噪音。
- **不动 `components/ui` 的行为实现**：ui 层只允许样式/API 收口，行为契约继续交给 Radix。

---

## 6. 证据与来源

- 诊断报告：`.tmp/maint-audit/A-structure.md`（依赖图 / 环 / 越界）、`B-duplication.md`（重复对与相似度）、`C-types.md`（逃逸与 tsc 试跑）、`D-tests.md`（覆盖率与 churn 交叉）。
- 机器结果：`nodes.csv`、`edges.csv`、`cycles.json`、`violations.csv`、`dup-fingerprints.json`、`per-file.csv`、`hits.csv`、`tsc-noUncheckedIndexedAccess.txt`、`_lcov.json`、`_gitlog.json`。
- 复现：`.\scripts\python.ps1 .tmp\maint-audit\audit_structure.py`、`pwsh .tmp\maint-audit\count_escapes.ps1`、`.\scripts\python.ps1 .tmp\maint-audit\analyze_dup.py`。
- 体积与组件库事实沿用：`docs/frontend-bundle-audit-2026-12-05.md`、`.tmp/bundle-audit/attribution.json`。
- 外部口径：shadcn 分发模型 https://ui.shadcn.com/docs ；Radix Dialog 体积 https://bundlephobia.com/package/@radix-ui/react-dialog ；APG Dialog / Listbox / Menu https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/ 、https://www.w3.org/WAI/ARIA/apg/patterns/listbox/ 、https://www.w3.org/WAI/ARIA/apg/patterns/menubar/ 。

## 7. 待核实

- A3 的拆分粒度（3 个 tab 面板 vs 2 个）需在动手前用一次 `ChapterTablePanel` 的渲染树截图确认，当前是按 props 契约（`ChapterTablePanel.tsx:313-421`）推定的。
- A4 中"放开 `noUncheckedIndexedAccess` 后业务侧剩余约 55 处"是按 120 − 65 估算，不是实测。
- 覆盖率产物存在漂移（`lib/scriptRefine.ts` / `streamSteps.ts` / `thinkingReveal.ts` 已删除仍在旧报告；`novelFlow.ts` 由 915 条语句涨到 3,907 行），A1 落地后需重跑一次 `pnpm test:coverage` 建立新基线。
- `motion` / `streamdown` / `@shadcn/react` 在 `src/` 外是否被引用未核（与维护性无关，属依赖卫生）。
