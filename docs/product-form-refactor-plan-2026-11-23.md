> **历史方案（已废止）**：本文的 Skill/CLI 双入口设计未被采纳。当前产品只保留 Web，CLI 已删除；下文所有 `studio` 命令均为历史记录，不代表现行操作。

# 短剧工坊形态重构方案：从 Web 应用回归 Skill/CLI 内核

- 日期：2026-11-23
- 状态：**已废止**；Web-only 收口见 `docs/single-chain-migration-report-2026-11-25.md`
- 取代：`docs/webapp-techstack-plan-2026-11-22.md` 中“Skill/桌面包 → 单机 Web”的入口结论
- 保留：`scripts/` 确定性引擎、`references/studio_rules.toml` 规则主表、`projects/` 文件真源、现有测试基线

## 0. 直接结论

**Web 应用本身不是错，错在把它做成了产品主体和门禁所有者。**

正确形态是三层，不是三层页面：

```text
        ┌──────────────── 项目文件（唯一内容真源） ────────────────┐
        │  projects/<项目>/scripts、assets、prompts、ledger…        │
        └──────────────────────────┬──────────────────────────────┘
                                   │
                    ┌──────────────┴──────────────┐
                    │        studio_core          │
                    │ 编译 / 规则 / 校验 / 导出 / 清单 │
                    └───────┬─────────────┬───────┘
                            │             │
                    ┌───────┴──────┐ ┌────┴─────────┐
                    │ Skill（主入口）│ │ CLI（主执行） │
                    │ 对话里编排流程 │ │ 本地/CI 硬执行 │
                    └───────┬──────┘ └────┬─────────┘
                            │             │
                    ┌───────┴─────────────┴───────┐
                    │ Web（可选驾驶舱，不是真源）  │
                    │ 项目浏览 / 报告 / 导出 / 审计 │
                    └─────────────────────────────┘
```

一句话：**Skill 管流程，CLI 管硬校验，Web 管看和操作。**

当前仓库把顺序做反了：Web 成了主产品，Skill 退役，门禁从“创作流程里的检查”变成“浏览器里的审批”。结果是：

- 单用户本地工具却背上登录、worker、Docker、107 个 API、13 个 router；
- 内容创作被拆成表单点击，Agent 的编排能力反而被削弱；
- 质量建议和硬错误混在一个红色列表里，用户被 86 条 advisory 吓住；
- 真正的硬门（编译锁）又没有可执行的修复或豁免路径，变成“墙”。

## 1. 事实核对：现在的体量已经不是“给引擎加个界面”

以下数字来自当前仓库实测：

| 项 | 当前值 | 说明 |
|---|---:|---|
| 后端 Python 代码 | 约 12,385 行 | `server/`，不含迁移 |
| 前端 TS/TSX | 约 52,083 行 | `frontend/src/` |
| 确定性引擎 | 约 54,189 行 | `scripts/*.py`，99 个模块 |
| OpenAPI path | 107 | 单用户本地工具 |
| Router | 13 个 | 路由层已在做业务编排 |
| 文档 | 17 份 | 多份方案互相取代 |
| 后端测试 | 846 passed / 1 skipped | 大部分是引擎与 HTTP 契约 |
| 前端测试 | 749 passed / 32 files | UI 与状态层 |
| 当前项目报告 | 1 blocker + 86 advisory | `projects/2` ep1 |

这组数字说明：**引擎仍是核心，但 Web 壳的复杂度已经超过引擎本身。** 对一个“单机单用户、任务串行、暂不服务公网多租户”的产品，这不是合理配比。

`docs/PROJECT_GOALS.md` 自己写的边界是：

- 单机单用户，任务串行；
- 暂不服务公网多租户、账号体系、计费与团队权限；
- 数据留在本机。

而 `docs/webapp-techstack-plan-2026-11-22.md` 却把交付形态定成“单机 Web + 登录 + 任务中心 + 管理台 + Docker”，并注明该目标变更“待确认”。**这次形态质疑，本质上就是那个“待确认”从未真正确认。**

## 2. 四种形态对比

| 形态 | 适合谁 | 优点 | 代价 | 门禁能否真执行 |
|---|---|---|---|---|
| 纯 Skill | 个人、对话创作 | 最快、零部署、上下文连续 | 无批量界面、无持久任务、Agent 可能跳步 | 不能，Skill 只是提示 |
| Skill + CLI | 个人、愿意开终端 | Skill 编排、CLI 硬执行、文件真源 | 需要基本命令行能力 | 能，CLI 是硬入口 |
| Web 应用为主 | 多人民队、远程协作 | 可视化、账号、任务、审计 | 重、慢、表单化、维护高 | 能，但容易过度阻断 |
| Skill + CLI + 可选 Web | 个人为主、团队可选 | 三种入口同一引擎、可裁剪 | 需要先划清边界 | 能，且不会把 Web 变成审批 |

**推荐第四种，但默认发行版只带 Skill + CLI；Web 作为团队版/调试版可选安装。**

理由：

1. 你的主场景是“和 Agent 一起改剧本”，不是“登录后台填表”。
2. 单用户本地不需要账号、租户、计费、远程队列。
3. 真正需要强制的校验必须落在 CLI/引擎，不能靠 Web 按钮，也不能靠 SKILL.md 的自觉。
4. Web 仍有价值：项目总览、报告抽屉、diff、批量导出、审片交接。它的价值是“看得清”，不是“替你判断”。

## 3. 三种“门”必须分开

当前最大的概念混淆，是把三种完全不同强度的检查都叫“门禁”。

| 层 | 归谁 | 形态 | 能否阻断 | 典型内容 |
|---|---|---|---|---|
| 创作指导 | Skill / references | 提示词、导演手册、检查清单 | **不阻断**，只提醒 | 镜头密度、钩子、台词节奏、情绪镜 |
| 工程校验 | CLI / studio_core | 确定性函数、JSON 报告 | **可阻断**，但只收不可逆错误 | 缺剧本、缺提示词、产物损坏、编译锁、平台硬规格 |
| 展示与决策 | Web | 报告、状态 chip、豁免、审计 | **不自己判**，只展示引擎结论 | 红/黄/灰分级、逐条豁免、导出 |

**Skill 里的“门禁”不是门禁，是流程提醒。** 模型可以不执行；要强制，必须让 CLI 在导出时拒绝。Web 也不能自己数 FAIL——它只读 `gate_report.json`。

这条边界一旦定下，很多争论会自动消失：

- 86 条质量建议属于第一层，永远不该让浏览器变红；
- 编译锁、缺文件属于第二层，由 CLI 决定；
- “为什么用户点不了导出”属于第三层，Web 只负责解释和给出口。

## 4. 门禁 2.0：按交付模式分级

不再有一套“7 条 blocker 对所有场景生效”。改成三种模式：

| 检查 | `draft` 草稿导出 | `delivery` 交付导出 | `publish` 平台送审 |
|---|---|---|---|
| 缺集 / 缺剧本 | **阻断** | **阻断** | **阻断** |
| 缺 `prompts/ep-NNN.md` / 无 `[Shot 1]` | **阻断** | **阻断** | **阻断** |
| 产物损坏 / JSON 解析失败 | **阻断** | **阻断** | **阻断** |
| 编译锁过期（产物不是当前源） | 警告，manifest 标 `stale` | **阻断 / 可逐条豁免** | **阻断** |
| 分镜引用未登记图号 | 警告 | **阻断 / 可逐条豁免** | **阻断** |
| 画风锁缺失/待定 | 警告 | **阻断 / 可逐条豁免** | **阻断** |
| 台词丢失、平台画幅/时长/AI 标识 | 信息 | 平台硬规格**阻断**；台词丢失**阻断/豁免** | **阻断** |
| 镜头数、字数、台词占比、资产字段完整度 | 信息 | 警告 | 警告 |
| 风格/节奏/表演建议 | 信息 | 信息 | 信息 |

默认规则：

- **草稿导出只拦“文件不存在/损坏”三类**，任何质量建议都不拦；
- **交付导出才拦编译锁、图号、画风、台词和平台规格**；
- **所有阻断项都可逐条豁免**：理由 ≥4 字、写 `ledger.json → overrides[]`、带 `scope_hash`，源内容一变自动过期；
- 不提供“全部放行”“force=true”“按 FAIL 总数一键通过”。

这样，用户永远不会遇到“我只是想看看草稿，却被 86 条建议锁死”的情况。

## 5. 目标结构

### 5.1 逻辑分层

```text
studio_core/                  # 唯一业务真源；当前 scripts/ 的演进目标
  domain/                     # 项目、集、资产、台账、剧本、分镜
  rules/                      # studio_rules.toml 加载与规则查询
  compile/                    # 编译、提示词合成、模型检查
  gate/                       # 确定性校验 + gate_report 生成
  export/                     # 剪映草稿、manifest、ZIP
  cli/                        # studio 命令入口，薄封装
skill/
  SKILL.md                    # 只写流程、触发、退出条件、命令调用
  references/                 # 只放 Agent 需要读的创作方法，不放硬规则副本
  workflows/                  # 单集、整季、修复、导出
projects/                     # 文件真源，不进数据库
web/                          # 可选驾驶舱
  server/                     # 薄适配器，不持有规则
  frontend/                   # 项目浏览、报告、diff、导出
```

迁移期不要求把 99 个 `scripts/*.py` 全部搬家。先加 `studio_core` facade，让 CLI 和 Web 都调它；稳定后再按域搬迁。**不要为了目录漂亮做一次性大重写。**

### 5.2 CLI 命令面（目标 8 条）

```text
studio project list|show
studio doctor        --project <p> --ep <n> --json
studio compile       --project <p> --ep <n>
studio gate          --project <p> --ep <n> --mode draft|delivery|publish --json
studio export        --project <p> --ep <n> --mode draft|delivery
studio fix           --project <p> --ep <n> --action <id> [--execute --confirm-token]
studio waive         --project <p> --ep <n> --code <code> --reason <text>
studio report        --project <p> --ep <n> --json
```

原则：

- 所有命令都有 `--json`；退出码 0/1/2 区分“通过/有问题/用法错误”；
- 所有命令只读写 `projects/`，不依赖数据库；
- `gate` 产出 `reports/ep-NNN.gate.json`，带 `mode`、`status`、`items`、`waived`、`source_hash`、`engine_version`；
- `export` 把 `gate_report` 和 `manifest.json` 一起写进 ZIP；
- 没有服务端也能完整跑完一集。

### 5.3 Skill 包（薄，不复制规则）

`SKILL.md` 只保留：

1. 触发条件：小说转短剧、分镜、资产、导出、修复；
2. 输入：项目目录、集号、模式（draft/delivery）；
3. 步骤：读项目 → 跑 `studio doctor` → 按报告修复/豁免 → `studio export`；
4. 退出条件：报告通过，或用户明确选择草稿模式；
5. 禁止：手改生成物、绕过 `studio gate`、在提示词里复制规则正文。

`references/` 只放 Agent 需要的创作方法，例如：

- `references/script-format.md`
- `references/dialogue-doctor.md`
- `references/blocking.md`
- `references/asset-prompt.md`
- `references/platform-delivery.md`

**硬规则不抄进 Skill。** Skill 只告诉 Agent“去跑哪条命令”，规则正文在 `studio_core/rules`。

### 5.4 Web 的角色

Web 保留，但降级为“驾驶舱”：

必须做：

- 项目/集浏览；
- 运行 `doctor / compile / gate / export`；
- 展示 `gate_report.json` 的分组、diff、历史；
- 逐条豁免与审计；
- 下载 ZIP、查看 manifest。

不许做：

- 自己计算 blocker 数；
- 自己维护一套规则表；
- 在 router 里写业务判据；
- 让每个页面都能改内容真源；
- 把“交付门禁”做成独立主页面。

目标 API 面从 107 收到约 15 条：

```text
auth/session（仅团队模式）
projects list/show
episodes list/show
run action（compile/gate/export/fix）
task status / SSE
gate report
waive
export download
manifest
```

现有 107 条不立即删；先标 `legacy`，统计 2 周调用量，再分批下线。直接删会把现有前端和自动化打断。

## 6. 分阶段落地

### Phase 0：冻结（1 天）

- 停止在 `server/routers`、`frontend` 新增门禁/校验逻辑；
- 新校验只允许进 `studio_core`；
- Web 端只读 `gate_report`，不再自己判；
- 形成本方案并拍板。

验收：没有新 route、没有新前端规则。

### Phase 1：CLI facade（3–5 天）

- 新增 `studio` 命令入口，包装现有 `scripts/`；
- 先实现 `doctor / gate / export` 三条；
- 输出 JSON schema 固定；
- 用 `projects/2` 跑通一集。

验收：CLI 导出的 ZIP 与 Web 导出的 ZIP 哈希一致；`gate_report` 的 `source_hash` 一致。

### Phase 2：门禁 2.0（3–5 天）

- `draft|delivery|publish` 三模式；
- 硬阻断最小集；
- `gate_report.json` 落盘；
- 豁免走 `ledger`，Web 只调 CLI。

验收：草稿模式在 `projects/2` 可一键导出；交付模式仍能拦住编译锁；同一报告 ID 在 CLI/Web 一致。

### Phase 3：Skill 包（3–5 天）

- 写薄 `SKILL.md`；
- 5 份 references；
- 安装/分发脚本；
- 在对话里跑完一集。

验收：只靠 Skill + CLI，不启动 Web，完成 1 集草稿导出；工具调用 ≤ 8 次；报告可读。

### Phase 4：Web 降级（1 周）

- 新增 `web/server` 薄适配层，调用 `studio_core`；
- 移除 router 里的规则计算；
- 107 条 route 标 legacy；
- 登录/worker/Docker 改为“团队模式可选”，本地模式默认关闭。

验收：关掉 Web 不影响 CLI/Skill；Web 报告与 CLI 完全一致；本地启动不需要登录。

### Phase 5：清理与发行（3–5 天）

- 归档被取代的 Web 方案；
- 更新 `PROJECT_GOALS` 的入口定义；
- 发行三种包：Skill 包、CLI、可选 Web；
- 保留测试基线，新增三入口一致性测试。

验收：三入口同项目同集 `report_id`、`source_hash`、`manifest` 哈希一致；文档只有一份现行方案。

总工期：约 3 周（15 个工作日），不含 P6 出片。

## 7. 明确保留 / 降级 / 删除

### 保留

- `scripts/` 确定性编译、规则表、台账、导出引擎；
- `projects/` 文件真源；
- 846 条后端测试中与引擎/契约相关的部分；
- `gate_report`、manifest、豁免审计；
- Web 的项目浏览、报告、导出、diff。

### 降级

- Web：主产品 → 可选驾驶舱；
- 登录/worker/Docker：默认能力 → 团队模式可选；
- “交付门禁”独立面板：独立页面 → 导出旁的状态 chip + 报告抽屉；
- 107 条 API：全量契约 → 约 15 条核心契约 + legacy 迁移。

### 删除（Phase 5 后）

- 把 Skill 规则正文复制到前端的重复实现；
- router 里的 blocker 判定与计数；
- 独立“第八道门”页面；
- 被取代的 Web 化方案文档；
- 无调用量的 legacy 路由。

**不删**：引擎、规则主表、项目数据、测试、导出格式。

## 8. 验收指标

| 指标 | 目标 |
|---|---|
| 三入口一致性 | 同一项目/集/模式，`report_id`、`source_hash`、manifest 哈希一致 |
| 草稿导出 | 文件存在即可导出，不受质量建议阻断；1 次点击 |
| 交付导出 | 只拦 3–4 类不可逆错误；其余可豁免 |
| Web 端点 | ≤ 20 条核心 API；legacy 路由有下线日期 |
| 门禁归属 | 规则只存在于 `studio_core/rules`；router 中 blocker 计数为 0 |
| 本地启动 | 无登录、无 worker、无 Docker 也能跑完一集 |
| Skill 跑通 | 对话内 ≤ 8 次工具调用完成一集草稿 |
| 误报/豁免 | 误报率 <10%、豁免率 <20%；超过先修判据，不删门 |
| 测试 | 现有 846/749 基线不退；新增三入口一致性测试 |

## 9. 风险与对策

| 风险 | 后果 | 对策 |
|---|---|---|
| Skill 不能强制 | Agent 跳过检查，直接导出 | 硬校验放 CLI；导出命令拒绝；Skill 只负责调用 |
| Web 用户不习惯 CLI | 短期体验下降 | Web 保留驾驶舱；按钮调用同一 CLI，不要求用户开终端 |
| 旧前端依赖 107 路由 | 直接删会断 | legacy 标注 + 2 周调用统计 + 分批下线 |
| 文件真源并发 | 多人同时改会冲突 | 单用户默认；团队模式加锁/租约，不引入第二套内容数据库 |
| 迁移期两套真相 | 报告不一致 | Phase 0 冻结；只允许 `studio_core` 算；三入口对账测试 |
| 规则继续膨胀 | 又变成红色墙 | 新增规则必须声明层（指导/校验/平台）与模式；质量规则不许进 blocker |

## 10. 需要拍板的 4 件事

1. **主用户是个人还是团队？** 推荐默认个人：Skill + CLI 为主，Web 可选。
2. **Web 是否保留？** 推荐保留为驾驶舱，不再作为主产品；不做公网 SaaS。
3. **硬阻断最小集？** 推荐：缺剧本、缺提示词、产物损坏、平台硬规格（仅交付）；编译锁/图号/画风可豁免。
4. **发行方式？** 推荐 Skill 包 + `uv`/pipx CLI；Docker 只给团队版，不作为个人安装前置。

这四件事确认后，Phase 0 就可以开始；不需要先删代码，也不需要先重写引擎。

## 11. 最终判断

- **“检查”有必要**：一集工程包是跨文件引用，文件系统没有外键，必须有一层确定性校验。
- **“Web 应用作为主产品”没有必要**：单用户本地场景背不动 107 个 API、登录、worker、Docker 和 17 份方案文档。
- **“Skill 里的门禁”不成立**：Skill 是提示，不是执行；真正的门禁必须在 CLI/引擎。
- **正确形态**：Skill 编排、CLI 执行、Web 观察；一个引擎，三种入口，同一份报告。

如果只做一件事：**先把 `studio gate --mode draft|delivery` 做出来，让草稿永远能出，交付才拦硬错误。** 这一步做完，再谈 Web 留多少。
