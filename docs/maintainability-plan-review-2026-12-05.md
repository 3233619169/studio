# A1–A5 可维护性改造方案 · 2026 行业对标评审

- 被审对象：`docs/maintainability-refactor-plan-2026-12-05.md`
- 评审日期：2026-12-05
- 评审方式：六条独立轴并行取证（模块粒度 / React 19 组件瘦身 / 依赖方向与 barrel / 类型严格性 / 测试与门禁 / 架构约束与 UI 选型），每条结论附来源 URL 与日期；六份原始评审在 `.tmp/plan-review/01–06`。
- 约束复核：只评审、未改任何源码或配置；未重跑体积/重复度统计；未建 feature flag；技术栈固定 React 19 + Vite 8 + Tailwind 4 + shadcn/ui + TanStack。

---

## 0 结论

**整体判定：属「有落伍项」——主流骨架、五处该修的落后点。**

方案在三个最容易踩坑的判断上是对的，且与 2026 主流一致：不做大范围 DRY（重复只有 0.33%）、不拆组件库（收口而非拆除）、重构以「纯移动 + 既有测试做护栏 + 可逐个 revert」为形态。但这套方案的**质量门禁模型**明显落后于 2026 实践：覆盖率仍是「全量 aggregate 硬阈值」而不是「基线 ratchet + 增量门禁」；拆分后保留 60 行 `index.ts` barrel（Vite 官方性能指南明确反对应用内部走自己的 barrel）；`types/studioNav.ts` 继续往已有 66 扇入的类型大桶加料；整个类型轴漏掉了 2026 年唯一可行的 type-aware lint 层；`pnpm test` 不带 `--coverage` 导致 A1 的阈值**永远不会被评估**。

一句话：**方向可以照做，门禁必须重写；否则做完 A1–A5，代码会变整齐，但防回潮能力仍然是零。**

---

## 1 逐条裁决

| 动作 | 判定 | 判定要点 | 关键依据（来源见 §5） |
|---|---|---|---|
| **A1** 护栏：覆盖率扩到 `src/**` + 补 3 用例 | **应修正** | 方向（扩口径）主流；但门禁模型错配：全量 aggregate 70/60 要么立刻变红、要么因 `pnpm test` 不带 `--coverage` 而形同虚设；缺基线 ratchet、缺增量门禁、缺产物卫生 | Vitest 支持 per-glob 阈值（v2.0，2024-07-23）；Chromium 只卡增量覆盖率默认 70%；Sonar 质量门只对新代码要求 80%；Google「不在全库强制阈值」 |
| **A2** 拆 `novelFlow.ts` | **主流，1 处应修正** | 拆逻辑巨石 + 保 API + 测试护栏是低风险主流做法；但 `reduce.ts ≈1,600` 仍是计划/剧本/分镜三段混装，应降为 300–400 行编排器 + 三段子机 | ESLint `max-lines` 默认 300、官方建议区间 100–500；Sonar S104 约 1000 行；Ousterhout §4.6「classitis」；FSD「先业务切片再片内分段」 |
| **A2** 留 60 行 `index.ts` barrel | **有争议（偏应修正）** | rolldown 下 prod tree-shaking 基本可穿透（体积差 0.0%），但 dev 按需 transform、`tsc`/LSP/测试启动图遍历、环放大三类代价仍在；应用内部走自己 barrel 是明确反模式 | Vite 性能指南「Avoid Barrel Files」；rolldown v1.1.4 把 `lazyBarrel` 默认回退 false 且 dev 强制关闭；Atlassian 去 barrel：构建 -75% |
| **A3** 拆 3,167 / 2,937 行页面与面板 | **主流，3 处应修正 + 1 缺项** | 「按视图区切 + 抽副作用 hook」与官方口径一致；但 −78%/−73% 只是壳文件口径（hooks 数、分支数、耦合不降）；三个订阅合成一个 catch-all hook 违反「不要把同步不同事物的 Effect 合并」；漏了 Query 承接服务端状态与 React Compiler 评估 | react.dev《Reusing Logic with Custom Hooks》；KCD「出现真实痛点再拆，NOT BEFORE」；TanStack Query 不是本地状态替代品；Compiler 1.0 只做记忆化 |
| **A4** 类型收口 | **应修正，且整轴有关键缺项** | 签名收紧/SSE 窄化/`catch(any)→unknown`/zod 边界方向正确；但「先修 5 热点再一次性全局开 `noUncheckedIndexedAccess`」是 big-bang，出口条件写成「修完热点」而非「tsc 0 错误」；**整个方案没有 type-aware lint 层** | strictest 2.0.9 含该开关，但 Vite/Vitest 仓未开、TanStack Query 开；TS 无按目录严格开关；oxlint type-aware 2026-07-22 stable，覆盖 60/62；typescript-eslint peer `<6.1.0`，TS 7.0.2 不可用 |
| **A5** 分层收尾 + 门禁化 | **部分主流、部分应修正** | 类型下沉方向对，但落点应就近而非塞进 `types/` 大桶；自研 `check_frontend_layers.py` 在本仓约束下合理（单包、oxlint、Python 门禁传统），但边提取不该用正则 | 类型就近放置主流口径；dependency-cruiser 18.9.0（2026-11-22）是唯一值得评估的成熟替代，但 TS 支持区间不含 7.0.x；ESLint 系会逼出第二条 lint 运行时 |
| **§2/§5** 保留 shadcn + Radix、不拆组件库 | **主流且正确，需加一条观察项** | Radix 未废弃（WorkOS 维护，`react-dialog` 1.3.1 仍在发版）；Base UI 虽 2025-12-11 GA 且 2026-07-02 成为 shadcn 新项目默认，官方明确存量 Radix 无需迁移 | shadcn changelog《Base UI as the Default》原文「Radix is not being deprecated」；Medal.tv 迁移复盘只有定性「感觉更快」，无量化 |

---

## 2 与 2026 实践冲突的具体处（点名 + 替代）

### 2.1 A1 的「全量 70/60 硬阈值」——三处叠加导致既无效又过时

**冲突点**

1. 全局 aggregate 门槛与业界主流错配。业界阻断对象是**改动行/新代码**：Chromium 用增量覆盖率默认 70% 阻断 CL；Sonar「Sonar way」对**新代码**要求 80%；Google 明确「不在全库强制阈值，由项目自定」；Azure DevOps 默认「已更改行 70%」且**默认不阻断**。
2. Vitest 官方口径坑：**glob 阈值只是附加地板，全局阈值仍把所有文件（含 glob 命中）计入 aggregate**（"This is different from Jest behavior"）。给 `src/components/**` 设 30% 并不能把它从全局 70% 的分子分母里摘出去。
3. 更严重的是执行链路：本仓 `test` 脚本是 `vitest run`，**不带 `--coverage`**；阈值只在 `test:unit:coverage` 时评估。A1 不改脚本，则扩口径后阈值一次都不会被检查——"形式化通过"。
4. 方案自己的风险栏写了「先落基线再逐步抬」，但**动作表没排这一步**，属于方案内部未闭合。

**替代做法**

- 扩口径同批做三件：`coverage.clean: true` 显式确认、`frontend/coverage/` 进 `.gitignore`、`exclude` 从 lib 专用泛化为 `**/*.d.ts` + `src/api/schema.d.ts` + `src/components/ui/**` + `src/__tests__/**`。
- 先跑一次全量 coverage **落基线快照**（aggregate + 分目录），全局阈值先贴基线水位或本轮不设硬阻断；`'src/lib/**'` 用 per-glob 保留 70/60 地板。
- 加 **ratchet**：读数只许上升不许下降；`thresholds.autoUpdate` 可做单向棘轮，但需人工 review。
- 覆盖率单独成 CI job（或在 build 前置加一次 `--coverage`），否则阈值永远不生效。
- 可选：`coverage.changed` 做增量门禁，对齐 Google CL / Sonar 新代码思路。

### 2.2 A2 保留 60 行 `index.ts` barrel——用一次性机械成本换永久图税

**冲突点**：Vite 官方性能指南至今列「Avoid Barrel Files」；rolldown 的 `experimental.lazyBarrel` 在 v1.1.4（2026-07-01）因 `strictExecutionOrder` 正确性问题**把默认值回退为 false，且 dev 模式强制关闭**。所以「现代打包器能穿透 barrel」只在 prod 体积成立（有基准显示 301.8KB → 301.8KB，0.0%），dev/`tsc`/LSP/Vitest 启动的图遍历代价与环放大风险没消失。**22 个引用方 / 27 条 import** 是可 codemod 的一次性改动，不值得换永久负债。

**替代做法**：拆分后引用方直连子模块（`@/lib/novelFlow/reduce`、`@/lib/novelFlow/types`）。可分两阶段保住可回滚：先纯移动 + 临时 barrel 保绿 → 收尾 commit 用 codemod 改 27 条语句、删 barrel。若要保留边界，只能用**具名白名单 re-export**（禁 `export *`）+ lint 禁止深越界，不要靠 barrel 本身提供封装。

### 2.3 A5 的 `types/studioNav.ts`——跳出了 App，又跳进了 god module

**冲突点**：`types/index.ts` 已 re-export 约 100 个跨域类型、**66 个文件引用**。把导航四类型再塞进去并经 `types/index.ts` 出口，是继续给大桶加料。

**替代做法**：落 `src/lib/studioNav/types.ts`（与消费 lib 邻域）或 `src/router/types.ts`（邻接 `router.tsx`），四处消费方 deep import，**不再经 `types/index.ts` 二次导出**。跳出 `App.tsx` 断类型回环这个方向本身是对的，保留。

### 2.4 整份方案缺 type-aware lint 层——这是 2026 最大缺口

**冲突点**：本仓 lint 是 oxlint 1.90.0，`.oxlintrc.json` 只有两条 react 规则，**未开 `typeAware`、未装后端包**，`no-explicit-any` 与 `no-unsafe-*` 全未启用。方案 A4 用「逃逸处数 62→≤20」作目标，但**没有任何 CI 防回潮闸门**，存量可以重新上涨而门禁不红。

**替代做法（关键，且不违反技术栈约束）**

1. 先上**无需类型信息**的 `typescript/no-explicit-any`（`restriction` 组，原生规则，带 `fixToUnknown` 修复）——零成本、立刻生效。
2. 再装 `oxlint-tsgolint`（跟踪 TS 7.0.2）并在 `.oxlintrc.json` 开 `options.typeAware: true`，逐步启用 `no-unsafe-assignment / argument / return / member-access`、`no-floating-promises`。oxlint type-aware 已于 **2026-07-22 stable，覆盖 60/62 条 typescript-eslint 规则**。
3. **不要写「引入 typescript-eslint `strictTypeChecked`」**：官方 peer 范围 `>=4.8.4 <6.1.0`，本仓 TS 7.0.2 直接不可用（tsgo 后端要 7.1 nightly + 并排 TS6，实验态）。
4. 把逃逸计数脚本接进 CI，**any 与 `as`/非空断言分开计数**（方案现在混在一个 381 里）；阈值只允许下降。

### 2.5 A4 的 big-bang 开闸——出口条件写错了对象

**冲突点**：TS **没有按文件/按目录的严格开关**（`compilerOptions` 作用于整个项目根）；官方分批手段只有 project references（对 SPA 偏重，要 `composite` + `declaration` + `tsc -b`）或逐行 `@ts-expect-error`。方案「修完 5 热点就全局开」把残余风险压到一个 commit，而出口条件写的是「修完热点」不是「0 错误」。

**替代做法**：翻开关前用 CLI 试跑拿**按文件的完整剩余错误清单**（已有基数：业务 120 处，5 个热点约占一半）；二选一——(a) 翻开关同时对存量逐行 `@ts-expect-error` 登记、按文件排期删（天然防腐烂：无错误时会报 unused directive）；(b) 对短期修不完的目录另立 tsconfig。**出口条件改为 `tsc -p tsconfig.app.json --noEmit` 0 错误**。

另：`exactOptionalPropertyTypes` 延后可以接受（官方默认 false，108 处多为语义差异噪音），但要标注为「已知债」，不能写成「不需要」；`noUnusedLocals` / `noUnusedParameters` / `noImplicitOverride` / `noImplicitReturns` 是方案未覆盖的缺项（strictest 与 Vite 模板均开）。

### 2.6 A3 把「壳文件 −78%」当作复杂度下降 + catch-all subscription hook

**冲突点**：66 个 hooks 收进 3 个 400–700 行的大 Hook，是**代码搬家**：hook 总数、分支总数、数据流耦合都不变，被抽走的代码进入新 Hook 与新视图组件，系统总量基本持平。且把「台账轮询 + 任务流 SSE + 流式编排」合成一个 `useNovelFlowSubscriptions`，正撞在官方「同步不同事物的 Effect 不应合并」的告诫上。

**替代做法**

- 按外部源拆**三个窄 hook**，共享的取消/清理机制下沉内部工具，不做 catch-all。
- 派生层 `useNovelFlowDerived` 写成**渲染期纯函数/选择器**，不要新增同步 state 副本。
- 台账轮询迁 `useQuery` + `refetchInterval`（含完成任务返回 `false` 停轮询）；SSE 回调走 `invalidateQueries` / `setQueryData`；**长连接保留在 `taskStreamBus`**（Query 是拉模型，连接生命周期不归它）。Query 已是现有依赖（`^5.108.2`），不引新包。
- 收益口径改为「可定位性 / 可测性 / diff 冲突面」，不再用壳文件行数百分比。
- **XState 明确否决**：v5 稳定（2023-12-01）、v6 仍 beta（2026-11-23），引入即违反「不引新运行时/不引状态库」，且 4,798 行测试已兜底的 reducer 换运行时风险收益倒挂。用纯函数 `canTransition` guard 替代其可读性收益。
- **可选 P2**：评估 React Compiler，但必须写清它**只优化重渲染，不减 hooks/不拆组件**，定位为纯性能层；且它是 devDependency（`babel-plugin-react-compiler` / `@rolldown/plugin-babel` / `@babel/core`），不构成新运行时，但需按方案里「不引新依赖」条款单独批准，并先有 A1 覆盖再开。

### 2.7 一处事实口径不一致（必须先复核）

方案 §1.2 与 A2 前置、A4 第④项都建立在「`lib/novelFlow.ts:9 → api/streaming.ts` 是值导入」之上。**本轮直读当前源码未复现**：`novelFlow.ts` 对 `@/api/streaming`、`@/api/actions` 均为 `import type`，全文件无值导入；`recordStreamActivity` 已在 `lib/streamActivity.ts`，由 `api/streaming.ts` 反向引入。

处理：动手前先跑一次边扫描（区分 value / type-only / dynamic）。若值边确已消失，删掉 A2 的「断值导入」前置动作与 A4 ④，改为「确认无值边」的断言式门禁——不要为一条已消失的边设计注入。**同理，这类 type-only 边不应计入「层次越界」指标**（本仓 138 条 type-only 边）。

### 2.8 门禁脚本的实现方式（保留自研，但别用正则）

自研 `check_frontend_layers.py` 在本仓约束下**不算落后**：单仓单包、无 Nx/Turborepo、oxlint 已就位、已有 `check_import_layers.py` 与 `studio_rules_lint.py` 的 Python 门禁传统。替代方案的代价都不划算——boundaries / import-x / Sheriff / Nx 都会逼出第二套 ESLint + typescript-eslint + resolver 链；oxlint 原生无环检测与分层规则，JS 插件仍 alpha 且不暴露模块解析器。

但有一点必须改：**边提取用 TypeScript 编译器 API，不要用正则**。正则对多行 import、`import type`、动态 `import()`、注释内字样都会失真；本仓门禁要卡的就是这三类边的区分，正则口径本身就是风险源。

**dependency-cruiser 记为触发项**：18.9.0（2026-11-22）是唯一不需要 ESLint、且原生支持 `dependencyTypes: ["type-only"]` 与 dynamic import 的成熟工具。但它的 TS 支持区间是 `>=2.0.0 <7.0.0 || >=7.1.0 <8.0.0`，本仓 7.0.2 落在空档（需 `@swc/core` 回退解析器）。触发条件：分层规则超过 5 条、或需要层间依赖矩阵/基线豁免/依赖图可视化，再评估。

---

## 3 修订版动作序列

保留原方案的三条硬约束：**纯移动不改行为、每个 commit 单独可回滚、每步过现有门禁**。标注 **必须改 / 可选优化**。

### A1′ 护栏与覆盖率门禁（必须改）— 3–4 天

| Commit | 内容 | 说明 |
|---|---|---|
| 1 | `coverage.include` 扩 `src/**`；`exclude` 泛化（`**/*.d.ts`、`schema.d.ts`、`components/ui/**`、`__tests__/**`）；`coverage.clean: true`；`frontend/coverage/` 入 `.gitignore`；**全局阈值先移除硬阻断**，`'src/lib/**'` per-glob 保留 70/60 | 0 行业务源码改动 |
| 2 | 跑一次全量 `--coverage` **落基线快照**存档 `.tmp/` | 这一步原方案缺失，是后续一切的前提 |
| 3 | 补 `ChapterTablePanel` / `NovelFlowPage` / `api/actions` 三个用例（约 600 行，纯测试） | 原方案对象不变 |
| 4 | ratchet：读数只许下降；覆盖率单独成 CI job（`--coverage`） | 不改这一步，阈值等于没设 |
| 可选 | `coverage.changed` 增量门禁；对 4 个零引用巨石各补 1 条冒烟用例 | `TaskCenterModal` / `SettingsModal` / `usePromptStudioData` / `OneClickShell` |

### A2′ 拆 `novelFlow.ts`（必须改 1 处边界）

| 步骤 | 内容 |
|---|---|
| 0 | **复核 value/type 边**（§2.7）；若值边已消失，删除「断值导入」前置 |
| 1 | `types.ts ≈550`（同原案） |
| 2 | `shared.ts ≈600–700`：跨阶段共享解析/判定/资产角色表 |
| 3 | `plan.ts / script.ts / storyboard.ts` 各 ≈500–800：三段子机 + 各自 reducer case |
| 4 | `reduce.ts` **≈300–400**：纯编排器，按 case 分派到子机（**替代原 1,600**） |
| 5 | 临时 barrel 保绿 → codemod 改 27 条 import → **删 barrel**（必须改） |
| 出口 | 编排器 ≤400 行、无跨阶段混装、`novelFlow.test.ts` 一行不改全绿 |

### A3′ 拆页面与面板（应修正）— 6–8 天

| 优先级 | 内容 |
|---|---|
| P0 | 先 A1′ 护栏；按视图区切 tab 面板 + 行编辑器 + 弹窗宿主；**动手前先定 props 契约与状态归属** |
| P1 | 订阅 hook **按外部源拆三个窄 hook**，不做 catch-all；derived 走渲染期纯函数 |
| P1 | 台账轮询迁 Query `refetchInterval`；SSE → `invalidateQueries`/`setQueryData`；长连接留在 `taskStreamBus` |
| P2（可选） | 评估 React Compiler（annotation 模式起步 + compiler diagnostics；定位为性能层，需单独批准） |
| 拒绝 | XState、任何全局状态库；不复活 `*Container.tsx` / `*.presentational.tsx` 旧范式命名 |

### A4′ 类型与 lint（应修正 + 补缺项，可与 A2′/A3′ 并行）— 4–5 天

| 优先级 | 内容 |
|---|---|
| P0 | `api/actions.ts` 助手签名 `path: string` / `init?: RequestInit`、删 6 处 `post<any>`；SSE 按 `event` 窄化替 4 处 `as unknown as T`；12 处 `catch(e:any)→unknown + ApiError` 守卫 |
| P0 | **oxlint 补 type-aware 层**：先 `typescript/no-explicit-any`（原生），再装 `oxlint-tsgolint` + `typeAware: true` 启 `no-unsafe-*` / `no-floating-promises` |
| P1 | zod 只在信任边界（SSE 事件、外部 JSON、URL/localStorage 解析）建 schema；**不做 zod 单轨反向生成 OpenAPI**（契约源头在 Python、要求零 diff） |
| P1 | `noUncheckedIndexedAccess`：先 CLI 试跑出实测清单 → 翻开关 + 逐行 `@ts-expect-error` 登记（或目录级 tsconfig）；**出口 = tsc 0 错误** |
| P2（必须补） | `noUnusedLocals` / `noUnusedParameters` / `noImplicitOverride` / `noImplicitReturns`（strictest 与 Vite 模板均开） |
| 记录 | `exactOptionalPropertyTypes` 记为已知债，不写「不需要」；branded types 只在有统一边界构造点的标识上试点，不做仓库级 |
| 禁止 | 引入 typescript-eslint `strictTypeChecked`（TS 7.0.2 不支持） |

### A5′ 分层收尾与门禁化（部分应修正）— 3 天

| 内容 | 判定 |
|---|---|
| 导航类型落 `src/lib/studioNav/types.ts` 或 `src/router/types.ts`，**不进 `types/index.ts`** | 必须改（替代 `types/studioNav.ts`） |
| 伞包 `radix-ui` 4 个文件改 `@radix-ui/react-*` 直连 | 保留 |
| 删 `sidebar.tsx` 710 行 + `toggle` 并入 `toggle-group` | 保留 |
| 21 处 `toast()` 走 `ui/sonner` | 保留 |
| `check_frontend_layers.py`：卡「运行时值导入环 = 0」「lib 不依赖 api/App」「ui 不依赖业务」；**type-only 边不计越界**；边提取用 TS compiler API | 保留 + 必须改实现方式 |
| dependency-cruiser 记为触发项，不现在引入 | 记录 |

### 里程碑

| 里程碑 | 内容 | 工期 | 出口条件 |
|---|---|---|---|
| M0 | A1′ | 3–4 天 | 基线快照入库；覆盖率进 CI job；3 个用例绿 |
| M1 | A2′ | 3–5 天 | `novelFlow.test.ts` 未改动全绿；编排器 ≤400 行；无 barrel |
| M2 | A3′ | 6–8 天 | 两文件各 ≤900 行；E2E 07/08/04 过；订阅 hook 按源拆分 |
| M3 | A4′ | 4–5 天（可并行） | `actions.ts` 显式 any = 0；type-aware lint 开启；tsc 0 错误 |
| M4 | A5′ | 3 天 | 门禁脚本 0 环 / 0 倒置；类型不再进 `types/index.ts` |

固定门禁（顺序不可省）：`pytest -q` → `pnpm --dir frontend test` → `pnpm --dir frontend run build` → `export_openapi.py` 零 diff → `git status` 只含本步文件 → `clean_workspace.py`。

手工回归点（按 `router.tsx` URL 契约）：`/`、`/p/{id}/novel/{ch}/{script|assets|storyboard}`、`/p/{id}/prompts`、`/prompts`、任务中心、设置、导出；A5′ 加 `/admin`。

---

## 4 保留 / 否决清单

**保留**：不拆 Radix/ui 层；不做大范围 DRY（只做点名的那几组）；不引状态库；不做 zod 单轨；纯移动重构 + 无 feature flag + 逐个可 revert；`§5` 排除清单全部有效。

**否决（原方案已排除，复核后仍应排除）**：引入 XState；引入任何全局状态库；全量开 `exactOptionalPropertyTypes`；仓库级 branded types。

**本轮新增否决**：保留 `index.ts` barrel 作为永久架构形态；把 `types/` 继续当类型垃圾桶；用正则做分层门禁；把覆盖率硬阈值留在不带 `--coverage` 的 `pnpm test` 里。

---

## 5 来源清单

### 5.1 模块粒度与拆分

| 标题 | URL | 日期 | 类型 |
|---|---|---|---|
| ESLint `max-lines`（默认 300；官方「无客观最大值，建议 100–500」） | https://eslint.org/docs/latest/rules/max-lines/ | 访问 2026-12-05 | 官方规范 |
| Sonar Community — S3776 默认 15 的由来（「I can't give you a scientific formula」） | https://community.sonarsource.com/t/s3776-reason-for-the-current-default-value-of-15/127103 | 2026-11-11 | 官方员工论坛 |
| Sonar Community — S104 单文件 1000 行（员工答复） | https://community.sonarsource.com/t/lines-of-code-in-single-file-as-quality-gate-metric/4546 | 2018-11-24 | 官方员工论坛 |
| Ousterhout — Stanford CS190 wrapup（Classes should be deep / Shallow classes 红旗） | https://web.stanford.edu/~ouster/cs190-winter23/slides/wrapup.pdf | Winter 2023 | 课程官方讲义 |
| FSD — Layers（先业务切片、片内 segment 分段） | https://feature-sliced.design/docs/reference/layers | 访问 2026-12-05 | 官方规范 |
| FSD Blog — What is Feature-Sliced Design（学习曲线 / 切片边界模糊） | https://feature-sliced.design/zh/blog/what-is-feature-sliced | 2025-12-04 | 官方博客 |
| CodeOpinion — VSA isn't technical（切片间耦合仍需管理） | https://codeopinion.com/vertical-slice-architecture-isnt-technical/ | 2025-01-02 | 维护者博客 |
| Jeremy Miller — Vertical slices and the ceremony problem | https://jeremydmiller.com/tag/net/ | 2026-09-29 | 维护者博客 |

### 5.2 React 19 组件瘦身

| 标题 | URL | 日期 | 类型 |
|---|---|---|---|
| React Compiler v1.0（「first stable release … fully production-ready」） | https://react.dev/blog/2025/10/07/react-compiler-1 | 2025-10-07 | 官方博客 |
| React Compiler — Introduction（只记忆化组件与 hooks，不拆结构） | https://react.dev/learn/react-compiler/introduction | 访问 2026-12-05 | 官方文档 |
| React Compiler — Installation（`@vitejs/plugin-react` 6.x `reactCompilerPreset`） | https://react.dev/learn/react-compiler/installation | 访问 2026-12-05 | 官方文档 |
| Reusing Logic with Custom Hooks（好的 Hook 让调用方更声明式；过度抽象弊大于利） | https://react.dev/learn/reusing-logic-with-custom-hooks | 访问 2026-12-05 | 官方文档 |
| Kent C. Dodds — When to break up a component（「NOT BEFORE」） | https://kentcdodds.com/blog/when-to-break-up-a-component-into-multiple-components | 2019-07-19 | 维护者博客 |
| Kent C. Dodds — Don't Sync State. Derive It! | https://kentcdodds.com/blog/dont-sync-state-derive-it | 2019-09-30 | 维护者博客 |
| TanStack Query — Overview（server state 定位） | https://tanstack.com/query/v5/docs/framework/react/overview | 访问 2026-12-05 | 官方文档 |
| TanStack Query — Does this replace client state（明确「不是」） | https://tanstack.com/query/latest/docs/framework/react/guides/does-this-replace-client-state | 访问 2026-12-05 | 官方文档 |
| TanStack Query — Polling（`refetchInterval` 返回 false 停轮询） | https://tanstack.com/query/latest/docs/framework/react/guides/polling | 访问 2026-12-05 | 官方文档 |
| TanStack Query — QueryClient（`setQueryData` / `invalidateQueries`） | https://tanstack.com/query/latest/docs/reference/QueryClient | 访问 2026-12-05 | 官方文档 |
| XState v5 is here | https://stately.ai/blog/2023-12-01-xstate-v5 | 2023-12-01 | 官方博客 |
| XState v6 beta（未 GA） | https://stately.ai/blog | 2026-11-23 | 官方博客索引 |
| 归档官方文档 — HOC「not commonly used in modern React code」 | https://legacy.reactjs.org/docs/higher-order-components.html | 归档 | 官方归档 |

### 5.3 依赖方向与 barrel

| 标题 | URL | 日期 | 类型 |
|---|---|---|---|
| Vite — Performance（Avoid Barrel Files） | https://vite.dev/guide/performance.md | 访问 2026-12-05 | 官方文档 |
| Vite issue #8237（dev 模式 barrel 拉全图） | https://github.com/vitejs/vite/issues/8237 | 2022-05-19 | 官方 issue |
| Vite 8.0（Rolldown 单一打包器） | https://main.vite.dev/blog/announcing-vite8 | 2026-03-12 | 官方博客 |
| Rolldown v1.1.4（`lazyBarrel` 默认回退 false、dev 强制关闭） | https://github.com/rolldown/rolldown/releases/tag/v1.1.4 | 2026-07-01 | 官方 release |
| Atlassian — 75% Faster Builds by Removing Barrel Files | https://www.atlassian.com/blog/how-we-build/faster-builds-when-removing-barrel-files | 2025-06-26 | 厂商工程博客 |
| Vercel — Optimized Package Imports（冷启动模块数基准） | https://vercel.com/blog/how-we-optimized-package-imports-in-next-js | 2023-10-13 | 厂商工程博客 |
| ReactUse — Barrel Files & Tree Shaking（552 kB → 64 kB） | https://reactuse.com/blog/barrel-files-tree-shaking/ | 2026-08-06 | 工程复盘 |
| Cockburn — Hexagonal Architecture（原文） | https://alistair.cockburn.us/hexagonal-architecture | 2005-09-04 | 原始论文 |
| Cockburn — Hexagonal Architecture Explained（2025 更新版） | https://alistaircockburn.com/hexarch%20v1.1b%20DIFFS%2020250420-1012%20paper+epub.docx.pdf | 2025-04-20 | 作者更新版 |
| Marco Lenzo — The Clean Architecture Trap | https://marcolenzo.eu/the-clean-architecture-trap/ | 2025-09-20 | 个人博客批评 |
| OpenReplay — Organize Type Definitions（colocation 递进规则） | https://blog.openreplay.com/organize-typescript-type-definitions/ | 2026-03-04 | 工程文章 |

### 5.4 类型严格性

| 标题 | URL | 日期 | 类型 |
|---|---|---|---|
| Announcing TypeScript 4.1（`noUncheckedIndexedAccess` 为何不进 strict） | https://devblogs.microsoft.com/typescript/announcing-typescript-4-1/ | 2020-11-19 | 官方博客 |
| TSConfig Reference — noUncheckedIndexedAccess（默认 false） | https://www.typescriptlang.org/tsconfig/noUncheckedIndexedAccess | 访问 2026-12-05 | 官方文档 |
| @tsconfig/strictest 2.0.9（含 noUncheckedIndexedAccess / exactOptional / noUnused*） | https://www.npmjs.com/package/@tsconfig/strictest | 约 2026-11 | 官方基座包 |
| TanStack Query 根 tsconfig（开 `noUncheckedIndexedAccess`） | https://cdn.jsdelivr.net/gh/TanStack/query@main/tsconfig.json | main 抓取 2026-12-05 | 仓库配置 |
| Vite `tsconfig.base.json`（未开） | https://cdn.jsdelivr.net/gh/vitejs/vite@main/packages/vite/tsconfig.base.json | main 抓取 2026-12-05 | 仓库配置 |
| Vitest `tsconfig.base.json`（未开） | https://cdn.jsdelivr.net/gh/vitest-dev/vitest@main/tsconfig.base.json | main 抓取 2026-12-05 | 仓库配置 |
| TS Handbook — Project References（官方多项目机制） | https://www.typescriptlang.org/docs/handbook/project-references.html | 2026-11-26 更新 | 官方手册 |
| TS 3.9 Release Notes — `@ts-expect-error`（无错误时报 unused，天然防腐烂） | https://www.typescriptlang.org/docs/handbook/release-notes/typescript-3-9.html | 访问 2026-12-05 | 官方发布说明 |
| Oxlint — Type-Aware Linting（stable；60/62 规则；需后端包） | https://oxc.rs/docs/guide/usage/linter/type-aware.html | 访问 2026-12-05 | 官方文档 |
| Oxc Blog — Type-Aware Linting Stable | https://oxc.rs/blog/2026-07-22-type-aware-linting-stable.html | 2026-07-22 | 官方博客 |
| Oxlint — typescript/no-explicit-any（restriction，原生非类型感知） | https://oxc.rs/docs/guide/usage/linter/rules/typescript/no-explicit-any | 访问 2026-12-05 | 官方文档 |
| typescript-eslint — Dependency Versions（TS 范围 `<6.1.0`） | https://typescript-eslint.io/users/dependency-versions/ | 访问 2026-12-05 | 官方文档 |
| typescript-eslint — Typed Linting（projectService / strictTypeChecked） | https://typescript-eslint.io/getting-started/typed-linting/ | 访问 2026-12-05 | 官方文档 |
| ESLint v9.24.0 — Bulk Suppressions（规则置 error、存量不报） | https://eslint.org/blog/2025/04/eslint-v9.24.0-released/ | 2025-04-04 | 官方博客 |
| openapi-typescript README（maintenance mode 声明） | https://cdn.jsdelivr.net/gh/openapi-ts/openapi-typescript@main/README.md | main 抓取 2026-12-05 | 仓库 README |
| Zod v4（`toJSONSchema` / `fromJSONSchema` / brand） | https://zod.dev/v4 | 访问 2026-12-05 | 官方文档 |

### 5.5 测试与门禁

| 标题 | URL | 日期 | 类型 |
|---|---|---|---|
| Vitest — Coverage 指南（include/exclude、v8 vs Istanbul） | https://vitest.dev/guide/coverage | 2026-11-02 更新 | 官方文档 |
| Vitest — coverage 配置（**per-glob thresholds** / perFile / autoUpdate / changed / clean） | https://vitest.dev/config/coverage | 访问 2026-12-05 | 官方文档 |
| Vitest v2 迁移（glob 阈值 API；coverage.all 默认开） | https://v2.vitest.dev/guide/migration | 2024-07-23 | 官方文档 |
| Martin Fowler — Test Coverage（「little use as a numeric statement」） | https://martinfowler.com/bliki/TestCoverage.html | 2012-04-17 | 维护者博客 |
| Code Coverage at Google（不设全库阈值） | https://dl.acm.org/doi/10.1145/3338906.3338906 | 2019-08-13 | 学术论文 |
| Chromium — Code Coverage in Gerrit（增量覆盖率默认 70% 阻断 CL） | https://chromium.googlesource.com/chromium/src/+/HEAD/docs/testing/code_coverage_in_gerrit.md | HEAD 抓取 2026-12-05 | 工程文档 |
| Microsoft Learn — 代码覆盖率结果（已更改行 70%，默认不阻断） | https://learn.microsoft.com/zh-cn/azure/devops/pipelines/test/review-code-coverage-results?view=azure-devops | 2026-09-30 | 官方文档 |
| SonarQube Cloud — Quality Gates（新代码覆盖 ≥80%） | https://docs.sonarsource.com/sonarqube-cloud/standards/managing-quality-gates/introduction-to-quality-gates/ | 2026-03-14 | 官方文档 |
| Codecov — Common Configurations（`target: auto`） | https://docs.codecov.com/v4.6/docs/common-recipe-list | 2025-12-01 | 官方文档 |
| StrykerJS — Vitest Runner（since v7.0；不支持 browser mode） | https://stryker-mutator.io/docs/stryker-js/vitest-runner/ | 访问 2026-12-05 | 官方文档 |
| Stryker core 10.1.1 | https://registry.npmjs.org/@stryker-mutator/core/latest | 2026-10-23 | 包注册表 |
| Vitest 4.0 — Browser Mode is Stable | https://vitest.dev/blog/vitest-4 | 2025-10-22 | 官方博客 |
| Playwright — Component testing（gallery 模型；旧 experimental-ct 移除） | https://playwright.dev/docs/test-components | 访问 2026-12-05 | 官方文档 |
| Playwright — Release notes（1.62 新 CT / 1.65 移除旧包） | https://playwright.dev/docs/release-notes | 访问 2026-12-05 | 官方文档 |
| Jest — configuration（coverageThreshold 支持 global/glob/目录） | https://jestjs.io/docs/configuration | 访问 2026-12-05 | 官方文档 |

### 5.6 架构约束与 UI 选型

| 标题 | URL | 日期 | 类型 |
|---|---|---|---|
| dependency-cruiser 18.9.0 | https://registry.npmjs.org/dependency-cruiser/latest | 2026-11-22 | 包注册表 |
| dependency-cruiser FAQ（type-only / dynamic / alias / tsconfig） | https://github.com/sverweij/dependency-cruiser/blob/main/doc/faq.md | 访问 2026-12-05 | 官方文档 |
| eslint-plugin-boundaries 7.4.5（`dependency.kind` value/type/typeof） | https://www.jsboundaries.dev/docs/rules/dependencies/ | 访问 2026-12-05 | 官方文档 |
| Oxlint — Config（jsPlugins alpha） | https://oxc.rs/docs/guide/usage/linter/config | 访问 2026-12-05 | 官方文档 |
| Sheriff（`@softarc/eslint-plugin-sheriff`） | https://github.com/sheriff-arch/sheriff | 访问 2026-12-05 | 官方仓库 |
| Nx — Enforce Module Boundaries | https://nx.dev/docs/kb/enforce-module-boundaries | 2026-11-23 更新 | 官方文档 |
| shadcn/ui — Introduction（「not a component library」） | https://ui.shadcn.com/docs | 访问 2026-12-05 | 官方文档 |
| shadcn changelog — Base UI as the Default（「Radix is not being deprecated」） | https://ui.shadcn.com/docs/changelog/2026-07-base-ui-default | 2026-07-02 | 官方 changelog |
| shadcn changelog — React Aria | https://ui.shadcn.com/docs/changelog/2026-07-react-aria | 2026-07 | 官方 changelog |
| Radix Primitives 仓库（Maintained by @workos） | https://github.com/radix-ui/primitives | 访问 2026-12-05 | 官方仓库 |
| Base UI v1.0.0 release | https://base-ui.com/react/overview/releases/v1-0-0 | 2025-12-11 | 官方发布页 |
| Base UI Releases（latest 1.9.0） | https://base-ui.com/react/overview/releases | 2026-10-09 | 官方发布页 |
| React Aria Releases（v1.0.0 GA） | https://react-aria.adobe.com/releases/ | 2023-12-20 | 官方发布页 |
| Ark UI Introduction（headless / Zag.js） | https://ark-ui.com/docs/overview/introduction | 访问 2026-12-05 | 官方文档 |
| Medal.tv — W-Key in Frontend（Radix → Base UI，定性） | https://medal.tv/blog/posts/w-key-in-frontend-synergizing-technology-and-product | 2026-06-23 | 团队工程博客 |
| Dirstarter — Base UI migration（`asChild`→`render` 等破坏面样本） | https://dirstarter.com/changelog/base-ui-migration | 2026-04-08 | 项目 changelog |

---

## 6 待核实

1. **`lib/novelFlow.ts → api/streaming.ts` 值导入是否仍存在**（§2.7）：本轮直读未复现，审计基线可能已过期。动手前必须跑一次边扫描确认，否则 A2 前置与 A4 ④ 会为一条不存在的边设计注入。
2. **扩口径后的真实 aggregate 覆盖率**：本轮按禁令未跑 `vitest run --coverage`；「大概率远低于 70%」是基于测试:源码比的推断，必须实测落基线。
3. **`noUncheckedIndexedAccess` 开闸后的真实剩余错误**：方案的「业务剩余约 55 处」是 120 − 65 估算，非实测。
4. **dependency-cruiser 与本仓 TS ~7.0.2 的兼容**：DC 18.9.0 声明的 TS 区间不含 7.0.x，需 `@swc/core` 回退解析器实测；另有「未装 TS 时静默 cruise 0 模块并退出 0」与「`no-circular` 默认 warn」两个坑。
5. **oxlint 1.90.0 与 `oxlint-tsgolint` / `tsrs` 的版本配对**：未本地安装实测；60/62 中缺失的 2 条规则名称未取得。
6. **oxlint 是否支持 ESLint 式 bulk suppression 基线文件**：仅确认行内抑制注释与 `--report-unused-disable-directives`，存量基线机制未查到。
7. **ESLint boundaries 对动态 `import()` 的分类口径**：官方文档只明确 value/type/typeof，`ImportExpression` 是否纳入策略未说明。
8. **Medal.tv / Vendure / Makerkit 三案的量化数据**：均未给组件迁移数、工时与 bundle 差值；Makerkit 有商业立场。本评审只按原文定性记录，不外推。
9. **70/60 阈值的原始出处**：`vitest.config.ts` 注释引用的 `docs/studio-flow-redesign/03-test-matrix.md` 在仓库内未检索到，阈值依据文档已丢失，建议补回。
10. **React Compiler 在本仓的 Rules of React 合规度**：启用前需跑 compiler diagnostics，本轮未审计组件层 hook 写法。

---

## 7 明确不做

- 不重跑体积 / 重复度统计（沿用 `.tmp/bundle-audit/`、`.tmp/maint-audit/` 既有结论）。
- 不改任何源码、配置、依赖（本文件只出评审与修订序列）。
- 不建 feature flag；不做灰度；不 push、不开 PR。
