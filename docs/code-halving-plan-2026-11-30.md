# 代码减半方案（只读审计，未改一行业务代码）

- 日期：2026-11-30
- 状态：方案，未实施
- 范围：只给方案。审计脚本在 `.tmp/audit_*.py`，产物 `.tmp/audit_*.json`，全部只读
- 口径：行数为文件物理行（含注释与空行），不含 `frontend/contracts/openapi.json`

---

## 0. 结论

**"删一半 + 功能界面任何不变"在当前形态下不可满足，缺口约 26 个百分点。**

实测可安全删除的上限：

| 计法 | 可删行 | 降幅 | 代价 |
|---|---|---|---|
| 纯净删除：只删 Web 够不到的代码 + 同步测试 + 前端死物 | ≈ 26.6k | **-16%** | 无，功能界面不动 |
| 再加 docstring/注释治理 | ≈ 38.6k | **-24%** | 可读性下降 |
| 界面不动的极限（再加门禁外迁、导出收口、测试砍到冒烟） | ≈ 54.6k | **-33%** | 门禁脱离主体、回归保护变薄 |
| 50% | 82k | — | 只有删主干 UI 或核心业务才可达，见 §6 |

原因不是"代码写得烂"（后端行级重复率 0.1%、前端 0.5%，死函数仅 1,187 行），而是两件事：
**studio_core 同时服务 Web 运行时和离线交付门禁两条入口**；**前端 68.8k 行里没有可删的死组件**，减半等于砍界面。

---

## 1. 基线实测

| 区域 | 文件 | 行数 | 测试行 | 注释占比 |
|---|---|---|---|---|
| `studio_core/` | 94 | 58,354 | — | 40.4%（31,389 / 77,654，与 server 合并口径）|
| `server/` | 57 | 19,300 | — | 同上 |
| 后端 `tests/` | 106 | 23,145 | — | 21.2% |
| `frontend/src/` 手写 | 171 | 53,115 | — | 1.8% |
| `frontend/src/__tests__` | 51 | 15,777 | — | — |
| `scripts/` | 6 | 1,248 | — | — |
| **合计（手写，去生成物 `schema.d.ts` 7,039 行）** | | **≈ 163.9k** | 38.9k | |

关键可达性数据（`ast` 调用图，根 = 114 个 FastAPI 端点实际触达的 264 个函数）：

- `studio_core` 顶层 1,719 个 def：**567 个 / 16,371 行（34.5%）Web 不可达**
- 整模块零可达 def：**9 个 / 3,033 行**（`stage_plan`、`adaptation_audit`、`check_ref_manifest`、`export_payload`、`emotion_trans`、`chapter_quota`、`init_ref_manifest`、`tts_budget`、`token_budget`）
- 49 个模块带 `argparse` CLI，CLI 胶水 ≈ 6,923 行（多数已计入上面的 16,371）
- 前端零引用源文件：**468 行**；未用 shadcn 组件：5 个 / 261 行
- 前端行级重复（8 行窗口跨文件）：0.5%；后端 0.1%

复现：

```powershell
.\scripts\python.ps1 .tmp\audit_graph.py     # 模块级引用桶
.\scripts\python.ps1 .tmp\audit_callgraph2.py # 函数级 Web 可达性
.\scripts\python.ps1 .tmp\audit_funcs3.py     # 严格死函数
.\scripts\python.ps1 .tmp\audit_fe.py         # 前端规模/死组件
```

---

## 2. 为什么减不到一半

**2.1 双产品入口（最大一类缺口）**
`scripts/verify_all.py` 依赖 `ledger`、`check_script`、`check_fidelity`、`check_h3`、`check_delivery`、`check_assets_lock`、`content_gate`、`build_cast` 跑八道交付门禁；server 侧完全不调用 `ledger`、`cast_lock`、`asset_prompt_kernel`、`asset_facts`、`check_ref_manifest`。这部分不是"死代码"，是"另一个产品入口"：删了 Web 界面不动，但交付验收能力消失。而 `docs/production-os-strategy-2026-11-30.md` 把八道门禁定义为核心竞争力——两者冲突，必须先决定门禁归属。

**2.2 世代并存，而不是复制粘贴**
`cast_lock`（777 行不可达）与 `asset_render` + `asset_prompt.render_block` 是三套人物提示词渲染；`prompt_rules`（354 行不可达）与 `server/core/prompt_registry`（1,492 行）是两套系统提示词来源；`asset_prompt_kernel` 只剩 1 个入口被 Web 用到。合并收益是"少三份维护面"，不是"少三倍行数"——重复率只有 0.1%。

**2.3 注释，不是代码**
后端每 10 行有 4 行是 docstring/注释。`ledger.cmd_selftest` 单个函数 157 行、`asset_migrate._build_plan` 702 行，都是"注释比逻辑多"的典型。要凑一半，注释是唯一不需要动界面的 12k 量级空间，代价是可读性和 CLI 帮助文本。

---

## 3. 三档方案

| 档 | 动作 | 删除量 | 累计 | 界面 | 功能 |
|---|---|---|---|---|---|
| A 纯净删除 | §4 清单全部执行 | 26.6k | -16% | 不变 | 不变（删的都是 UI 够不到的） |
| B A + 注释治理 | 可达部分 docstring 压 50% | +12k | -24% | 不变 | 不变，可读性下降 |
| C 界面不动的极限 | B + 门禁外迁 + 导出收口 + 测试砍到冒烟 | +16k | -33% | 不变 | 门禁/回归能力变薄 |
| D 冲 50% | C + §6 里改界面的四项 | +11k | -39% | **变** | **减** |

推荐 A；B 只在明确接受"注释密度下降"时做；C 是"界面不动"的理论上限；D 不该以"凑数"为目标启动。

---

## 4. 档 A 执行清单（6 个 PR，每个独立可回归）

**PR1 整模块删除（3,033 行，9 文件）**

`stage_plan` 743 / `adaptation_audit` 582 / `check_ref_manifest` 495 / `export_payload` 381 / `emotion_trans` 218 / `chapter_quota` 210 / `init_ref_manifest` 175 / `tts_budget` 132 / `token_budget` 97。

前置确认：这 9 个模块在 server 侧零调用（已核）；`check_ref_manifest` 只被 `verify_all` 与测试使用，删除即放弃该离线门禁——若保留门禁，本项只删 `check_ref_manifest`，其余 8 个照删（2,538 行）。

**PR2 模块内函数瘦身（≈8,400 行，另 5,500 行分散在其余 40 余模块，按同一判据逐个处理）**
按不可达 def 行数排序，改"删函数"而不是"删模块"，保留同模块的可达函数：

| 模块 | 可删 def 行 | 删除内容 |
|---|---|---|
| `ledger` | 2,479 | 全部 `cmd_*` + narrative 族；**保留** `verify_project` 及门禁依赖链 |
| `cast_lock` | 777 | `render_char`/`photo_block`/`master_block`/`grid_block`/`zh_blocks` 等 24 个渲染函数 |
| `asset_facts` | 754 | 仅 1 个入口被 Web 用，其余 37 个解析函数 |
| `asset_prompt` | 698 | `_batch_system_prompt`/`build_messages`/`fill_prompts`/`import_rows` 等 CLI 批量路径 |
| `check_h3` | 668 | 仅 `run_gate` 保留，`cmd_*`/`main` 删除 |
| `export_cutlist` | 619 | Web 侧走 `/export/script`、`/export/jianying`，剪切单导出无入口 |
| `asset_prompt_kernel` | 608 | 整模块只剩 1 个入口，收敛进 `asset_render` 后删文件 |
| `asset_extract` | 594 | `cmd_selftest`/`main` + 旧合并路径 |
| `contracts` | ≈217 | 28 个模型不在 openapi（67 个全量中）：其中 14 个仍被 `server/`/`studio_core` 显式引用，**不可删**；真死物 4 个 81 行（`AssetMigrationStatus` 13、`CompiledSegmentBundle` 18、`RegistryEvent` 38、`StoryboardSegment` 12）直接删；链式候选 10 个 136 行（`ProposedXxx` 6 个、`RefDroppedModel`、`SourceManifest`、`AssetMigrationStep`、`StoryboardShot`、`_LegacyRefSlotModel`）随 `RefPlanModel`/`RefPlan` 链一并判定。2026-11-30 已核实，脚本 `.tmp/audit_contracts_*.py` 可复现 |
| `chapter_budget` | 425 | CLI 估算路径 |
| `prompt_rules` | 354 | 与 `prompt_registry` 重复的 5 个 system prompt 构造器 |

**PR3 模块收口（≈1,700 行）**
84 个平铺模块 → 按域收成 12 个包（`assets/`、`storyboard/`、`script/`、`checks/`、`export/`…），删除每模块自带的 `_now_iso`/`_read_text`/`_canonical_json`/`from __future__` 样板（实测 22 份私有 helper 副本、69 处 `import os`）。

**PR4 测试同步（≈6,000 行）**
`tests/` 中 42.6%（9,866 行）的文件涉及被删能力。删 PR1/PR2 对应测试，保留跨层集成测试；不新增快照测试。

**PR5 前端死物（468 行）**
`components/common/ThinkingBlock.tsx` 111、`breadcrumb.tsx` 109、`button-group.tsx` 83、`stages/StoryboardShotRow.tsx` 81、`popover.tsx` 36、`kbd.tsx` 28、`types/protocol.contract.ts` 15、`aspect-ratio.tsx` 5。

**PR6 前端结构合并（≈1,500 行）**
14 个 `*Dialog.tsx` 共约 3.7k 行，其中 6 个是"标题 + 表单 + 取消/确认"同构（`ConfirmDialog`/`PlanModeDialog`/`StyleCardDialog`/`StoryboardConfigDialog`/`StoryboardReelDialog`/`VideoBatchDialog`），抽 `FormDialog` 基础件；`usePromptStudioData`/`usePromptStudioActions`/`usePromptStudioDrafts` 三个 hook 合并为一个数据层。**视图结构不动**，只换实现。

每个 PR 的门禁（顺序不可省）：

```powershell
.\scripts\python.ps1 -m pytest -q
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/python.ps1 scripts/check_import_layers.py
pnpm --dir frontend test
pnpm --dir frontend run build
.\scripts\python.ps1 scripts\export_openapi.py   # 必须零 diff
```

---

## 5. 前端专项：为什么到不了 50%

| 事实 | 数据 |
|---|---|
| 手写源码 | 53,115 行 / 171 文件 |
| 零引用 | 仅 468 行（0.9%）——没有历史遗留页面 |
| 行级重复 | 0.5% |
| 主干三件 | `novelFlow.ts` 3,593 + `NovelFlowPage.tsx` 2,939 + `ChapterTablePanel.tsx` 2,857 = 9.4k（18%），全是状态机与编排，删不掉 |
| 测试 | 15,777 行，对源码比 30%，属正常覆盖 |

所以前端合理减量是 8k 左右（-12%~15%，含测试去重）。要再往下，只有三条路，每条都改界面：删提示词工作台（≈4.5k）、删章节表格版式（2.9k）、把三种编辑器合并成一种（≈1.2k）。

---

## 6. 冲 50%：单项清单与总账

| 动作 | 省行 | 界面变化 | 业务代价 |
|---|---|---|---|
| 卸掉离线门禁包（`ledger`/`check_*`/`verify_all` 迁到独立 `studio_gates/`） | 6,000 | 无 | 核心资产从 Web 主体剥离，需独立维护 CI |
| 导出格式 6 → 2（删 cutlist/shotlist/production/payload） | 2,000 | 无（UI 只挂 2 个） | 失去平台适配面 |
| 删提示词工作台 + 把 3 种编辑器并成 1 种 | 5,700 | **变** | 少一个功能入口 |
| 删章节表格视图（保留阶段页） | 2,900 | **变** | 少一种阅读模式 |
| 删多视频模型分支（只留 Seedance） | 1,500 | **变** | 放弃 H3/Dreamina |
| 注释治理（后端压到 20%） | 12,000 | 无 | 可读性、CLI help |
| 测试砍到冒烟级 | 8,000 | 无 | 回归保护下降 |

即使全做，C + 改界面四项 = 64.7k / -39%；最后 11 个百分点只能从主干 UI（`novelFlow` + `NovelFlowPage` + `ChapterTablePanel`，9.4k）或核心业务（剧本/分镜/资产三段流水线）里砍，那已不是"精简"，是"砍产品"。

上表与三档数字均为区间中点，误差约 ±2 个百分点（测试同步量取决于保留多少集成测试）。

---

## 7. 风险与验收

1. **静态可达 ≠ 运行时可达**：动态注册（`prompt_registry`、job runner 分发表、`getattr`）已用"字符串字面量保守判活"兜底，但仍有盲区。落地时按域删，一域一 PR，每域跑一次 UI 冒烟。
2. **openapi 零 diff** 是硬指标（114 个端点，2 个未匹配项是静态文件下载，正常）。
3. **UI 冒烟清单**（URL 契约见 `frontend/src/router.tsx`）：`/`、`/p/{id}/novel/{ch}/script|assets|storyboard`、`/p/{id}/prompts`、`/prompts`、任务中心、设置、导出对话框。
4. **分支**：`agent/prune-codebase`，不直推 `master`；每个 PR 一个逻辑变更，验收过再提交。
5. **不要动** `projects/`、`.studio/`、别人的未提交改动（当前 worktree 有 20 项修改，属他人进行中的工作）。

---

## 8. 建议

先做 PR1 + PR5（4 天量级，无争议，-3.5k），拿到"删得动、门禁还绿"的信心；再评估 PR2 里 `ledger`/`cast_lock` 两块——它们决定你是"保留双入口"还是"收口成单入口"。**不建议为了"减半"这个数字去删门禁或删界面**：那是把资产换成行数。

---

## 9. 复核记录（2026-11-30 第二轮）

本节为方案发布后的抽查复核，全程只读，未改一行业务代码。

1. **9 个零可达模块**：文件全部存在，行数与 §4 PR1 基本一致（`chapter_quota` 实测 209 行，微差）；`server/` 对 `stage_plan`/`adaptation_audit`/`emotion_trans`/`init_ref_manifest`/`tts_budget`/`token_budget` 零引用已确认；`check_ref_manifest` 仅被 `scripts/verify_all.py` 引用，与 §2.1 门禁归属判断一致。
2. **contracts「待核实」已闭环**：全量 67 个模型，28 个不在 openapi components.schemas；其中 14 个仍被 `server/`/`studio_core` 显式引用（内部契约，不可删）；真死物 4 个 81 行；链式候选 10 个 136 行（随 `RefPlanModel`/`RefPlan` 链判定，而 `RefPlan` 又被 `check_ref_manifest`/`check_delivery` 引用，与门禁归属决策联动）。PR2 表中该项已由 445 修正为 ≈217 行，对分档总账影响 <0.2 个百分点，结论不变。复现脚本 `.tmp/audit_contracts_openapi.py`、`.tmp/audit_contracts_nest.py`、`.tmp/audit_contracts_lines.py`。
3. **PR5 路径修正**：`ThinkingBlock.tsx` 实际位于 `frontend/src/components/common/ThinkingBlock.tsx`，§4 PR5 已改。
4. **基线说明**：本方案审计基于当前工作树（HEAD `8f0dd2a` + asset-inspector-rework 施工的 21 项未提交改动）。当前实测 `novelFlow.ts` 3,904 行、`ChapterTablePanel.tsx` 3,012 行（与 §5 表中数字有数百行出入，系施工增量的口径差，不改变结论量级）。
