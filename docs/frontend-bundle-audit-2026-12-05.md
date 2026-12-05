# 前端体积与代码量审计（2026-12-05）

- 范围：`frontend/`（React 19 + Vite 8 / rolldown + Tailwind 4），只读审计，未改一行业务代码
- 分支：`agent/prune-codebase`，审计开始时工作区干净
- 口径：行数 = `[IO.File]::ReadAllLines().Count`（含空行），可精确复现 215 文件 / 68,437 行基线；
  体积 = 文件字节（raw）与 `GZipStream Optimal` 实测（gzip，含 gzip 头）
- 构建：`npx vite build --sourcemap --outDir .tmp/bundle-audit/dist-build`（vite 8.3.5），
  重建产物与既有 `frontend/dist` 逐文件差 40–50 B，下表统一用重建快照

---

## 0. 结论

1. **「删掉 shadcn/ui 层 → 少 80% 代码」不成立，差一个数量级。** 整个 ui 层 35 文件 3,564 行，
   只占全仓 ts/tsx 的 5.21%、占业务源码 40,643 行的 **8.77%**；删 80% 需要 32,514 行（业务源码口径），
   整层删完还差约 71 个百分点。**把测试、生成物、整个 ui 层全删也只有 -39%**（68,437 → 41,722 行）。
2. **ui 层也没有可删的死物。** 35 个组件里 33 个被业务实际引用；只有 `sidebar`（710 行，仅测试里
   `SidebarProvider` 残留接线）和 `toggle`（46 行，仅被 `toggle-group` 引用）属于可清，
   严格「不碰业务即可删」= 0 行，宽松口径 = 756 行（-1.1%）。
3. **首屏 JS 747,834 B raw / 234,383 B gzip**，加唯一 CSS（22,554 B gzip）合计 **256,937 B gzip**。
   对照 web.dev「关键路径压缩后 ≤170 KB」的经验法则，超出约 48%。
4. **首屏的大头不是应用代码，是框架与表单校验。** index chunk 262,870 B 里第三方占 87.5%：
   zod 77,805、@tanstack/router-core 51,501、react-hook-form 34,754、@tanstack/query-core 31,119，
   应用自身只有 28,092 B（10.7%）。zod + rhf + resolvers 合计 115,857 B 进首屏，只因
   `AuthGate.tsx:6` 静态 import 了 `LoginPage`。
5. **`vendor-ui` 234,613 B 里 @radix-ui 占 125,495 B（53.8%），而首屏真正需要的 Radix 只有约 4.8 KB**
   （slot / label / separator）。`vite.config.ts` 把全部 Radix 固定进一个 chunk，而该 chunk 被 index
   静态 import + `modulepreload`，于是只有懒加载页面才用的 Select / Menu / ScrollArea / Dialog / Accordion /
   Tabs / 定位引擎（@floating-ui 21,699 B）全都被压到首屏。**这是首屏最大的一处结构性浪费。**
6. **两个最大 chunk（占 JS raw 45.4%）都已是懒加载**：AdminDashboard 462,682 B（98.3% 是 recharts
   273,225 + d3 72,869 + table-core 46,127，应用代码仅 3,856 B）、NovelFlowPage 419,685 B（77.9% 是
   应用自身 tsx，最大单文件 `ChapterTablePanel.tsx` 38,439 B）。
7. **不改组件库的可行优化合计约 -77 KB gzip 首屏**（vendor-ui 分组拆分 ≈ -40 KB、LoginPage 懒加载
   ≈ -37 KB，均为按归因折算的估算值，需重建复核），256,937 → 约 180 KB gzip；再加构建期裁剪字体
   5 个非拉丁子集（部署体积 -85,188 B）与 Tailwind 扫描范围收拢（CSS -2,123 B）。

---

## 1. 产物实测

### 1.1 首屏（index.html 的 module script + modulepreload）

| 资源 | raw B | gzip B |
|---|---:|---:|
| index-CfV_r3aN.js | 262,870 | 84,189 |
| rolldown-runtime-XKyaHtl9.js | 726 | 435 |
| vendor-react-C1iE8mnY.js | 218,804 | 68,325 |
| vendor-ui-DqcS6YWe.js | 234,613 | 71,143 |
| vendor-icons-Dht0sBWR.js | 30,821 | 10,291 |
| **JS 小计** | **747,834** | **234,383** |
| index-CG_7EKr2.css | 140,332 | 22,554 |
| **首屏合计** | **888,166** | **256,937** |

### 1.2 懒加载 chunk（不在首屏）

| chunk | raw B | gzip B | 内容构成 |
|---|---:|---:|---|
| AdminDashboard | 462,682 | 130,281 | 第三方 98.3%：recharts 273,225 / d3 系 72,869 / @tanstack/table-core 46,127 / redux 栈 28,950 / es-toolkit 17,085 / decimal.js-light 12,914 |
| NovelFlowPage | 419,685 | 119,654 | 应用自身 77.9%（311,924）：ChapterTablePanel 38,439、NovelFlowPage.tsx 33,344、ChapterScriptLiveCanvas 27,780；第三方 react-zoom-pan-pinch 48,926 + virtual 35,808 |
| PromptStudioPage | 114,057 | 29,695 | 提示词工作台 |
| OneClickShell | 103,148 | 30,908 | 壳层，内部再懒加载上面三页 |
| actions | 31,722 | 11,071 | 共享 API / 流式 |
| SettingsModal / PickPage / NewDramaModal | 23,382 / 19,854 / 4,845 | 7,513 / 6,811 / 2,260 | |

合计 JS raw 1,945,804 / gzip 579,684；JS+CSS raw 2,086,136 / gzip 602,238。

### 1.3 index / vendor-ui 逐模块归因

index（262,870 B，应用 28,092 B）：

| 包 | raw B |
|---|---:|
| zod | 77,805 |
| @tanstack/router-core | 51,501 |
| react-hook-form | 34,754 |
| @tanstack/query-core | 31,119 |
| @tanstack/react-router | 12,711 |
| openapi-fetch | 6,503 |
| @hookform/resolvers | 3,298 |

vendor-ui（234,613 B）：

| 分组 | raw B | 占比 |
|---|---:|---:|
| @radix-ui 系 | 125,495 | 53.8% |
| sonner | 33,498 | 14.4% |
| tailwind-merge | 28,304 | 12.1% |
| cmdk | 11,181 | 4.8% |
| @floating-ui 系 | 21,699 | 9.3% |
| react-remove-scroll 系 | 7,224 | 3.1% |
| cva + clsx | 957 | 0.4% |
| motion | **0** | 声明依赖但 src 零引用，未进包 |

Radix 内部大头：select 19,023 / scroll-area 13,325 / menu 8,810 / collection 8,322 / tooltip 8,106 /
radio-group 5,382 / dismissable-layer 5,252 / dialog 4,958 / popper 4,589 / focus-scope 4,284。

**首屏真实需要的 Radix**：入口静态链（main → router → App/AuthGate/LoginPage → ui/button、field、input、
spinner、sonner、card）只用到 slot 2,646 + label 299 + separator 476 + primitive 947 + compose-refs 460
≈ 4,828 B。其余约 120,667 B 的 Radix 与 11,181 B 的 cmdk 都只服务懒加载页面，却被同一 chunk 带进首屏。

---

## 2. 源码体量：分母校准

| 桶 | 文件 | 行数 | 占 68,437 |
|---|---:|---:|---:|
| 全仓 ts/tsx | 215 | 68,437 | 100% |
| 业务源码（剔除 ui / 测试 / 生成物 / types） | 124 | **40,643** | 59.39% |
| `components/ui/`（shadcn 封装层） | 35 | 3,564 | 5.21% |
| 测试（`__tests__` 52 + `test/setup.ts`） | 53 | 16,067 | 23.48% |
| `api/schema.d.ts`（OpenAPI 生成） | 1 | 7,084 | 10.35% |
| `types/` | 2 | 1,079 | 1.58% |

> 与 `Measure-Object -Line` 口径（如 `__tests__` 14,393 行）的差异来自空行处理；本表口径可精确复现 68,437 基线。

### 2.1 ui 层引用矩阵（摘要）

- 业务实际用到：33 文件 / 2,808 行。Top：button 56 处、badge 30、spinner 21、dialog 14、scroll-area 8、input 8、select 7、tabs 7、toggle-group 5。
- 仅测试引用：`sidebar` 710 行（业务零消费，`WorkbenchSidebar.tsx` 只用 tooltip）。
- 仅 ui 内互引：`toggle` 46 行（被 `toggle-group.tsx:6` 引用）。
- 零引用：0。
- 业务绕过 ui 直连第三方：只有 sonner 的 `toast()`（21 个业务文件 + 2 个测试）；无 `@radix-ui/*`、`cmdk`、`motion` 直连。
- 依赖里零 import：`motion`、`streamdown`、`@shadcn/react`、`@radix-ui/react-aspect-ratio`、`@radix-ui/react-collapsible`、`@radix-ui/react-use-controllable-state`。

### 2.2 三档真实删除量

| 档 | 动作 | 行数 | 连带改动 |
|---|---|---:|---|
| A | 删零引用 + 仅互引（严格） | 0 | — |
| A′ | 再加仅测试引用（宽松） | 756 | `toggle-group.tsx:6` 1 处、`workbenchSidebar.test.tsx` 1 处 |
| B | 删整个 ui 层 | 3,564 | **215 条 import**（业务 213、测试 2）、**823 行 JSX 使用点**、`<Toaster>` 挂载点 2 处 |
| C | 保高频（业务引用 ≥5，留 9 文件 749 行） | 2,815 | 26 个文件的自研/替换 |

自研成本（Top5 按引用）：button（低，仅 asChild 需要 Slot）、badge（极低）、spinner（极低）、
**dialog（高：portal / 焦点陷阱 / 焦点归还 / body 滚动锁 / Esc 与遮罩关闭 / aria 标题描述关联全在
Radix 契约里，本仓 `dialog.tsx` 只写样式）**、scroll-area（中：滚动条几何与视口同步）。

---

## 3. 「少 80% 代码」的算术

| 分母口径 | 分母行数 | 删 80% 需删 | 只剩 |
|---|---:|---:|---:|
| D1 全仓 ts/tsx | 68,437 | 54,750 | 13,687 |
| D2 非测试源码 | 52,370 | 41,896 | 10,474 |
| D3 纯业务源码 | 40,643 | 32,514 | 8,129 |

- ui 层占 D3 的 **8.77%**，全删也只到 -8.8%，离 80% 差约 71 个百分点。
- 极端叠加：整个 ui 层 + 全部测试 + 生成物 schema = 26,715 行 = -39%，剩下仍是 41,722 行业务代码。
- 结论：**80% 级别的减量只能来自业务源码本身**——`components/onboarding/novel` 9,339 行、
  `prompts` 5,745 行、`lib` 5,248 行、`assets` 3,142 行；那是删功能，不是删组件库。
  这与 `docs/code-halving-plan-2026-11-30.md` 的结论一致（前端合理减量约 8k / -12%~15%）。

---

## 4. 可行优化路径（按 gzip 收益）

| # | 动作 | 首屏 gzip | 部署 raw | 改动面 | 风险 | 证据 |
|---|---|---:|---:|---|---|---|
| 1 | **拆 vendor-ui 分组**：把 Radix 按「入口必需（slot/label/separator）」与「页面级（select/menu/dialog/tabs/accordion/scroll-area/tooltip + floating-ui）」拆两个 chunk，后者跟随懒加载页面 | ≈ **-40 KB**（估） | -131,848 | 1（`vite.config.ts:52-74`）+ 复核 | 中：缓存粒度变细；需确认入口链无隐式拉取 | 首屏真实 Radix 需求约 4,828 B，其余 120,667 B + cmdk 11,181 B 只在懒加载页用 |
| 2 | **LoginPage 懒加载**（`AuthGate.tsx:6` 改 `React.lazy` + Suspense） | ≈ **-37 KB**（估；raw 上界 -115,857） | 同左 | 2（AuthGate、LoginPage） | 中：未认证首屏多一次 chunk 往返，需 loading 兜底；zod 被 NewDramaModal 共享，需重建复核实际迁出量 | zod 77,805 + rhf 34,754 + resolvers 3,298 全在 index |
| 3 | 只装 latin / latin-ext 字体子集（`main.tsx:6` 改按子集入口，或构建期裁 woff2 + `@font-face`） | 0（`unicode-range` 按需下载） | **-85,188** | 1–2 | 低：非拉丁字符回退系统字体 | 7 个 woff2 共 218,512 B；cyrillic/greek/vietnamese 子集源码字符计数为 0 |
| 4 | 收拢 Tailwind 内容扫描，排除根目录 `prompt-studio-redesign-demo.html` | ≈ -0.34 KB | -2,123 | 1（`@source` / content 配置） | 低 | CSS 1,623 条规则里 26 个孤儿类（zinc/amber/emerald 色阶等）全部来自该 demo 页 |
| 5 | 清死依赖：`motion`、`streamdown`、`@shadcn/react`、3 个未直连 Radix 包 | 0 | 0 | 1（`package.json`） | 低，删前跑 `pnpm why` | 三者 bundle 归因均为 0 字节 |
| 6 | 图标再压缩 | 0 | 0 | — | — | 全部具名 import，vendor-icons 30,821 B 已是按需结果 |

结论路径：**#1 + #2 后首屏约 180 KB gzip（-30%）**，这是不动产品功能的实际上限；
要到 170 KB 以下还要再动 vendor-react（218,804 B，React 本体）或路由/Query 框架，收益与风险都不划算。

---

## 5. 为什么不建议「去组件库只留 Tailwind」

- **shadcn/ui 不是运行时依赖**：CLI 把源码复制进 `components/ui/`，代码本来就在自有源码里；
  打进 bundle 的是 Radix / cmdk / sonner。删封装层本身几乎不省体积，省体积要删的是行为层。
  https://ui.shadcn.com/docs 、https://ui.shadcn.com/docs/new
- **Radix 原语体积**（Bundlephobia，含传递依赖，2026-12-05）：Dialog 12.9 kB gz、Tooltip 18.8 kB gz、
  Select 29.7 kB gz、DropdownMenu 29.6 kB gz。https://bundlephobia.com/package/@radix-ui/react-dialog
- **自研的硬成本是 APG 条目**：Dialog 4 个键盘行为 + 焦点归还；Listbox 必需 2 个方向键（Home/End、
  type-ahead 为推荐）；Menu 触发器 2 键 + 菜单内 7 个必需键位。
  https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/ 、
  https://www.w3.org/WAI/ARIA/apg/patterns/listbox/ 、
  https://www.w3.org/WAI/ARIA/apg/patterns/menubar/
- **行业先例**：公开可核验的「成熟项目拆掉 headless 行为层、只留 Tailwind + 原生」并披露体积与
  无障碍结果的复盘，**未找到可靠来源**；能找到的迁移都是「换另一个 headless 库」（如 Medal.tv 从
  Radix 迁 Base UI，bundle 22 MB → 2.7 MB 是整栈迁移的结果，行为层始终保留）。
  https://medal.tv/blog/posts/w-key-in-frontend-synergizing-technology-and-product
- **首屏预算口径**：web.dev 经验法则「关键路径压缩后 ≤170 KB」；Lighthouse 只对单文件 >20 KiB
  未使用代码告警；CWV 阈值 LCP 2.5 s / INP 200 ms / CLS 0.1。
  https://web.dev/articles/codelab-setting-performance-budgets-with-webpack 、
  https://developer.chrome.com/docs/lighthouse/performance/unused-javascript 、
  https://web.dev/articles/vitals

---

## 6. 建议

1. **先把「少 80% 代码」从议题里划掉**，换成可验收的预算：首屏 gzip ≤180 KB（当前 256.9 KB）。
2. **P0（低风险、收益最大）**：拆 vendor-ui 分组 + LoginPage 懒加载；两处都只需改 1–2 个文件，
   改完必须重建并用 `attribution` 复核实际迁出字节（本报告的 gzip 是折算值，不是实测）。
3. **P0 顺带**：字体子集裁剪（部署 -85 KB，运行时按需）、Tailwind 扫描收拢（清 26 个孤儿类）。
4. **P1 卫生**：删 `sidebar`（710 行仅测试引用）与 `toggle` 合并、清 6 个零 import 依赖；
   这部分是「代码整洁」而非「体积优化」，合计 -756 行。
5. **不要做**：为凑数字拆 Radix 自研 dialog/select/menu，或删 ui 层——省不下体积（行为层仍在依赖里），
   却要自己承担 823 行使用点改写与 APG 无障碍回归。

---

## 7. 证据与可复现命令

```powershell
# 带 sourcemap 重建（产物只落 .tmp）
npx vite build --sourcemap --outDir C:\Users\qy\novel-studio\.tmp\bundle-audit\dist-build --emptyOutDir

# 行数（精确复现 68,437）
$all = Get-ChildItem C:\Users\qy\novel-studio\frontend\src -Recurse -File -Include *.ts,*.tsx
($all | ForEach-Object { [IO.File]::ReadAllLines($_.FullName).Count } | Measure-Object -Sum).Sum

# ui 组件引用计数（路径段边界，避免 toggle 误配 toggle-group）
Select-String -Path $all.FullName -Pattern "@/components/ui/button(?=['""/])"
```

配套机器结果：`.tmp/bundle-audit/` 下 `attribution.json`（逐模块归因）、`asset-sizes.csv`（raw/gzip）、
`ui-matrix-final.csv`（引用矩阵）、`bypass-biz.csv`、`build.log`。

## 8. 待核实

- #1 / #2 的 gzip 收益是按 chunk 压缩比折算的估算值，落地后必须重建复核（zod 被 `NewDramaModal` 共享，
  拆分后可能有公共 chunk 残留）。
- 运行期是否真的下载 latin-ext 子集，取决于实际渲染文本（`unicode-range` 行为），未在浏览器 Network 面板实测。
- `motion` / `streamdown` / `@shadcn/react` 与 3 个 Radix 包在 `src/` 外（构建脚本、e2e）是否被引用，未跑 `pnpm why` 核实。
- AdminDashboard 内 redux / es-toolkit / decimal.js-light 归因为 recharts 与 table-core 的传递依赖，
  未逐条解析直接引入边。
