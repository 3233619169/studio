# 去 Skill 化与 Web 应用化改造方案

日期：2026-11-22
状态：已被 `docs/webapp-techstack-plan-2026-11-22.md` 取代（技术栈选型修订版）；本文保留作 skill 残留清单底稿。
前置事实：全部数据来自当前仓库实测（2026-11-22），不采信旧文档里"已完成"的表述。

---

## 0. 结论先行

1. **现在不是"Studio 取代了 Skill"，而是"Web 前端 + 两套引擎"的半迁移状态。** Web 层只有 8,772 行，真正的业务引擎仍留在 `scripts/`（60,576 行）。47 个 scripts 模块被 Web 加载（约 36,400 行，60%），另外 55 个（约 24,100 行，40%）只服务旧 CLI、旧测试或纯沉睡状态。
2. **旧入口已经删了，但旧世界还在依赖它。** 根 `SKILL.md` 已不存在，`CLAUDE.md` 继承了 skill frontmatter；`check_consistency.py`、`package_skill.py`、`release.py` 仍在读 `SKILL.md`，一跑就 `FileNotFoundError`。45 个测试文件、928 处仍在调用已被删除的 2 万行巨石 `studio_server` 的内部函数。
3. **测试网已经漏了。** 后端当前是 `1361 passed / 205 failed / 110 errors / 279 skipped`，不是 CHANGELOG 里的 1,958 全绿。前端是健康的：`731 passed / 26 files`，生产构建通过。两边差距说明问题不在 UI，在后端契约迁移。
4. **质量门禁在 Web 入口一道都没跑。** `drama_core.GATE_ORDER` 的八道门只被 CLI 调用；Web 的剧本、分镜、资产路由没有任何 `check_script / check_fidelity / check_dialogue / quality_score / scene_gate` 调用。同时 `/api/paid/preview` 返回写死的 `free-desktop-token`，`/api/audio-video/generate-segment-video` 明确返回"出片引擎尚未接线"。
5. **清理要分三层，不能一刀切。** 分发壳可以删；Agent 编排协议要拆掉换成 Web 任务模型；提示词与知识资产必须先迁移再删，否则会把真正的护城河一起扔掉。

**目标形态一句话：单用户自托管 Web 应用，浏览器是唯一入口；JSON 分镜是唯一真源，`shot_contract` + `build_h3` 是唯一 H3 编译器，SQLite 存状态，文件存产物，所有长任务走 jobs 表。**

工期诚实估算：全职单人 **9-11 周**到"可上线的单机 Web"；要接真实视频 API、关键帧候选和放映厅，再加 **3-4 周**（合计 12-15 周）。低于 7 周只能做到"删掉 skill 壳、Web 还能跑"，做不到完整 Web 应用。

---

## 1. 现状核查

### 1.1 代码与产物体量

| 指标 | 实测 | 含义 |
|---|---|---|
| Python | 232 文件 / 98,591 行（非空行） | 业务逻辑很厚，是真资产 |
| `server/` | 24 文件 / 8,772 行 | Web 层很薄，只做路由和编排 |
| `scripts/` | 102 文件 / 60,576 行 | 真正的引擎仍在 skill 目录 |
| `tests/` | 106 文件 / 29,243 行 | 测试量很大，但 45 个文件测的是已删除的旧巨石 |
| `frontend/src` | 139 文件 / 44,351 行 | UI 完整，但 `NovelFlowPage.tsx` 156KB / 3,314 行、`novelFlow.ts` 167KB / 3,672 行是两座新的单体 |
| 前端测试/构建 | 731 passed；build 通过 | 前端可直接保留，不需要重写 |
| 后端测试 | 1,361 passed / 205 failed / 110 errors / 279 skipped | 安全绳已部分断裂 |
| 版本控制 | 无 `.git` | 98,591 行代码没有历史，这是第一风险 |
| 依赖声明 | 无 `pyproject.toml`、无 `uv.lock` | 换机器靠 `server/requirements.txt` 手装 |
| 部署 | 无 Dockerfile、无 compose | 目前只有 `start_studio.ps1` 桌面启动 |
| API | 约 90 个路由 | 全部围绕"全局 active project"，没有项目作用域 |
| 媒体出片 | 未接线 | 只能导出参考图包 + 手动回填 MP4 |

### 1.2 Skill 层与 Web 层的真实关系

| 现象 | 证据 | 结论 |
|---|---|---|
| Web 仍从 `scripts/` 直接 import | 9 处 `sys.path.insert`，47 个模块可达 | `scripts/` 不是历史包袱，是当前运行时 |
| H3 编译器有两套 | `build_h3.py` 103KB / 1,716 行；`server/core/storyboard_compiler.py` 70KB / 1,266 行 | 能力不对等：board/九宫/打戏/轴线只在 build_h3 里 |
| 两套 LLM 调用 | `siliconflow_client.py` 2,561 行；`server/core/provider_router.py` 268 行 | Web 用新的，旧客户端只剩测试依赖 |
| 两套任务系统 | `pipeline_run/task_tracker/run_log`；`server/core/task_manager + jobs 表` | Web 的 jobs 表只覆盖一部分任务，novel 的"job"是同步假任务 |
| 两套提示词 | `skills/*/SKILL.md` 7 份（440 行 / 20,416 字符）；`prompt_registry.py` 17 个短提示词（79KB / 1,287 行） | skill 里的写作规范远比 Web 提示词细，迁移会掉质量 |
| 两套类型 | `frontend/contracts/studio-api.schema.json` + 手写 `types/index.ts`；FastAPI 自己有 OpenAPI | 契约不是单一真源 |

### 1.3 已经坏掉的 Skill 残留（实测）

- `scripts/check_consistency.py --quiet` → 直接 `FileNotFoundError: SKILL.md`，exit 1。
- `tests/test_modular_pipeline.py::test_subskills_manifest` → 直接失败，因为根 `SKILL.md` 不存在。
- `.install-manifest.json` 仍记录 `SKILL.md` 的 sha256；`.merkle-snapshot.json` 32KB 仍按 skill 目录树记账。
- `.studio_workspace_state.json` 当前指向 `.tmp/test_scratch/studio-process-restart-hg0ealsy`——一个测试残留目录。Studio 下次启动会把死目录当当前剧目。
- `.gitignore` 仍在忽略 `docs/` 和 `skills/`，同时不忽略 `projects/`；一旦 `git init`，会把 44MB 项目数据提交（Key 文件虽被忽略，仍是本机明文）。

### 1.4 Web 入口的四个硬缺口

1. **门禁缺失**：Web 路由 0 处调用八道门；`drama_core.collect_diagnostics()` 已经现成，接上即可，不需要重写门禁。
2. **任务模型缺失**：`/api/episode-plan/jobs` 的 `job_id` 是临时拼的，`cancel` 直接返回 cancelled，实际是同步阻塞；刷新/断线/重启都不可恢复。
3. **付费确认缺失**：`/api/paid/preview` 返回 `free: true / cost: 0 / free-desktop-token`，任何批量生图都绕过预算。接真实视频 API 前必须先修。
4. **桌面假设残留**：`/api/system/restart`（重启进程）、`/api/delivery/open-folder`（打开资源管理器）、`install_to_app=True`（直接写本机剪映草稿）、`allow_origins=["*"]`、`/deliver/{path}` 无路径归一，都是"局域网单机"假设，公网暴露即事故。

---

## 2. "为 Skill 存在"的产物分三层

### L1 分发壳：直接退场

| 产物 | 体量 | 处理 |
|---|---|---|
| `skills/` 7 个子技能目录 + `SKILL.md` | 440 行 / 20KB | 提示词迁移完成后删除 |
| `PORTING.md` | 31 行 | 移入 `docs/archive/`，不参与运行时 |
| `scripts/package_skill.py` | 283 行 | 删除；用 Docker 镜像替代 |
| `scripts/release.py` | 331 行 | 删除；版本改 `pyproject.toml` + `server/version.py` |
| `scripts/check_consistency.py` | 2,252 行 | 删除；文档一致性改 CI 的 markdown link check + 金样例 |
| `scripts/check_import_layers.py` | 92 行 | 删除；用 `import-linter` + 包结构约束替代 |
| `scripts/verify_all.py` | 484 行 | 删除；用 `make verify`（ruff + pytest + pnpm） |
| `.install-manifest.json` / `.merkle-snapshot.json` | 41KB | 删除 |
| `test_modular_pipeline.py` 的子技能断言 | 322 行中约 60 行 | 删除该测试函数，保留导出测试 |
| `CLAUDE.md` 的 skill frontmatter | 8 行 | 改写为 `README.md` + `AGENTS.md`，版本移出 |

**判断标准**：一个文件如果只服务"把目录打包给另一个 Agent 安装"，就属于 L1，直接删。

### L2 Agent 编排协议：拆掉，保留纯函数

| 产物 | 体量 | 现状 | 处理 |
|---|---|---|---|
| `scripts/drama.py` | 585 行 / 16 个子命令 | Agent 按 `SKILL.md` 逐条敲命令 | 退成 `tools/dev_cli.py`，只留 check/compile/export 三条调试命令 |
| `pipeline_run.py` | 1,500 行 | 一次 CLI 全流程 | 由 Web `jobs` 表替代 |
| `task_tracker.py` | 852 行 | 文件落盘的任务台账 | 由 SQLite `jobs` 替代 |
| `run_log.py` / `run_archive.py` | 1,332 行 | 运行日志/归档 | 由 `job_events` + 结构化日志替代 |
| `e2e_budget.py` | 400 行 | 按 SKILL 七步跑 E2E | 删除；改为 API E2E |
| `work_locks.py` | 170 行 | CLI 的锁 | 保留纯锁函数，删 CLI 入口 |
| `confirm_gate.py` | 130 行 | 文本确认令牌 | 由 Web 报价确认替代 |
| `roundtable.py` | 665 行 | 多 Agent 圆桌 | 删除；评审用 `judge_review` 单次调用 |
| `studio_contract/dramas/workflow` | 904 行 | 旧 Studio 内部协议 | 删除；被 `server/` 取代 |
| `studio_port.py` | 264 行 | 桌面动态选口 | 移入 `tools/`，仅开发用 |

**判断标准**：一个模块如果在解决"Agent 怎么按顺序跑、怎么续跑、怎么把结果写回文件"，就属于 L2。它的业务判断要保留，编排外壳要删。

### L3 提示词与知识资产：先迁移，再删壳

| 资产 | 体量 | 价值 | 处理 |
|---|---|---|---|
| `skills/drama-*`（7 份） | 20KB | 写作规范、停止条件、契约 | 逐份映射进 `prompt_registry` 的 17 个 prompt_id，加版本与金样例 |
| `references/*.md` | 37 份 / 7,966 行 / 约 0.96MB | 动作、打戏、构图、H3 协议、风格卡 | 保留为只读知识库，不整包进 system prompt；由 `knowledge selector` 按阶段注入 |
| `scripts/prompt_rules.py` | 167KB | 确定性提示词规则 | 保留，是前端"指令中心"的真源 |
| `scripts/stage_plan.py` | 677 行 | 按阶段选 references 切片 | 抽出纯选择函数，接 Web 的 prompt 预览 |
| `docs/PROMPT-BEST-PRACTICES.md` | 11KB | 提示词方法 | 保留，移入 `docs/spec/` |

**判断标准**：一段文字如果决定"模型该怎么写"，就属于 L3，不能因为它在 skill 目录里就删。正确做法是换一个运行时载体。

---

## 3. 目标 Web 形态

### 3.1 产品边界

- **单用户、自托管、浏览器唯一入口**。不做多租户、不做公网 SaaS、不做移动端 App、不做 3D 导演台。
- 四个屏幕：
  1. **项目台**：项目卡片、进度环、集数、花费、上次运行、继续。
  2. **创作台**：左栏集列表；中栏阶段画布（原文/分集/剧本/分镜/资产/出片）；右栏检查器（门禁结果、成本、当前镜）。
  3. **放映厅**：整集时间线、逐段播放、成片对比、导出 MP4/SRT/剪映 ZIP。
  4. **管理台**：模型与 Key、提示词版本、任务队列、备份、健康检查。
- URL 即状态：`/p/{项目}/.../{集}`，不再有全局 `active_project`。

### 3.2 目标架构

```
浏览器（项目台 / 创作台 / 放映厅 / 管理台）
   │ REST + SSE（TanStack Router + Query）
FastAPI（api/：projects / source / plan / script / storyboard / assets / render / jobs / admin）
   │
Job Service（jobs 表 + 单 worker + 幂等键 + job_events）
   ├─ 创作节点：episode_plan / script / storyboard / asset prompt（LLM）
   ├─ 门禁节点：drama_core.collect_diagnostics（八道门，纯函数）
   └─ 媒体节点：Seedream / Seedance 任务制 + comfy 修补
   │
engine/（原 scripts 的纯逻辑：gates / compile / assets / export / providers）
   │
SQLite（projects / episodes / artifacts / jobs / gates / costs / prompts）
   │
projects/<剧>/：原文、剧本、分镜、提示词、图片、视频仍是文件真源
```

### 3.3 设计纪律

- **一个引擎**：JSON 分镜 → `shot_contract` 契约 → `build_h3` 编译。`storyboard_compiler` 只保留 JSON 解析/保存/资产映射，编译函数在 parity 通过后删除。
- **一个门禁入口**：所有阶段完成后调 `drama_core.collect_diagnostics(project, ep, gates=...)`，结果落 `gates` 表并在 UI 显示。FAIL 默认阻断下一阶段，可显式 waiver。
- **一个任务模型**：所有超过 2 秒的操作都写 `jobs` 表；HTTP 只负责提交/查询/取消，SSE 只按 `job_id` 订阅，断线重连不重跑。
- **一个版本号**：`server/version.py` 为唯一真源，`pyproject.toml` 引用；删除从 `CLAUDE.md`/`SKILL.md` 解析版本的逻辑。
- **DB 存状态，文件存产物**：4K 视频不进 SQLite；但任务状态、门禁结果、产物索引、成本必须进 DB。

### 3.4 数据模型（SQLite，在现有 jobs 表上扩展）

| 表 | 关键字段 | 作用 |
|---|---|---|
| `projects` | id, slug, name, root_path, target_seconds, ratio, video_model, created_at | 项目索引，不再靠扫描目录 |
| `episodes` | project_id, ep, status, source_spans_json, updated_at | 集状态 |
| `artifacts` | project_id, ep, kind, path, sha256, version, created_at | 产物索引 |
| `jobs` | 现有字段 + project_id, kind, idempotency_key, cost_cny, provider_task_id | 统一任务 |
| `gates` | project_id, ep, gate, status, issues_json, artifact_sha, run_at | 门禁历史 |
| `costs` | job_id, provider, model, units, cny, settled | 成本台账 |
| `prompts` | id, version, system_prompt, user_template, updated_at | 提示词版本 |

### 3.5 API 作用域

旧 API 约 90 个，全部靠 `get_active_project_dir(project)` 的全局状态。目标按项目作用域重排：

| 组 | 目标前缀 | 替代的旧路由 |
|---|---|---|
| 项目 | `/api/projects`、`/api/p/{id}` | `/api/dramas/*`、`/api/project/hub-data` |
| 原文/分集 | `/api/p/{id}/source`、`/plan` | `/api/novel/*`、`/api/episode-plan/*` |
| 剧本 | `/api/p/{id}/script/{ep}` | `/api/script/*`、`/api/drama/initialize*` |
| 分镜 | `/api/p/{id}/storyboard/{ep}` | `/api/storyboard/*`、`/api/drama/storyboard*` |
| 资产 | `/api/p/{id}/assets` | `/api/assets/*` |
| 出片/导出 | `/api/p/{id}/render/{ep}`、`/export` | `/api/video/*`、`/api/export/*` |
| 任务 | `/api/jobs/*` | `/api/tasks/*` |
| 管理 | `/api/admin/*` | `/api/config/*`、`/api/system/*` |

迁移期可以保留 v1 兼容层 2-3 周，但**不允许 v1 永久存在**。前端改用 v2 后，v1 路由和 `client.ts` 的 90 个方法一起删。

---

## 4. 分阶段执行

### P0 止血与基线（2-3 天）

1. `git init`，先写 `.gitignore`：
   - 忽略 `projects/`（44MB 真实项目数据）、`.studio/`、`.tmp/`、`frontend/node_modules/`、`frontend/dist/`、`studio_config.json`、`*.log`、`*.out`。
   - 移除现有 `.gitignore` 对 `docs/`、`skills/` 的忽略（这两条是 skill 时代的反逻辑）。
2. 首个提交 `baseline: studio v4.3.0 before skill removal`，打 tag `pre-webapp`。
3. 密钥轮换：`projects/2/studio_config.json` 里有非空的文本/图像 Key（根配置是占位值）；先轮换，再迁 `.env`，项目配置只留引用。确认 `git grep` 搜不到 Key。
4. 清理 Agent 残留：`.codeartsdoer`（12MB/1,165 文件）、`.resultverify`（2.85MB/247）、`.screenshots`（3.07MB/70）、`.tmp`（11.2MB/231）、`.laoli-ref`（1MB/31）、`.trae`、`.workbuddy`、`.zcode`、`.superpowers`、`.arts`、`.opencode`、`.trae-html-share-packages`。合计约 30MB / 1,700+ 文件。先移 `.tmp/legacy-archive/`，一个发布周期后删。
5. 修复 `.studio_workspace_state.json`：删掉测试残留路径，或改为 `projects/2`。
6. 加 `pyproject.toml` + `uv.lock`（或继续 requirements 但锁哈希），Python 3.12+，当前 3.15.2 可保留。加 `ruff`、`pytest`、`pnpm` 一键 `make verify`。
7. 记录基线：`1361 passed / 205 failed / 110 errors / 279 skipped` 与逐项已知红项写成 `docs/test-baseline.md`，不许静默。

**验收**：`git log` 有首个提交；根目录只保留 `docs/frontend/projects/references/scripts/server/tests` + 根文件；`git grep -i "api_key"` 只命中 `.env.example`；后端基线可复现；前端 build/test 全绿。

### P1 断 Skill 分发壳（1-2 周）

1. 将 7 份 `skills/*/SKILL.md` 按下面的映射迁进 `prompt_registry`，每份加 `version` 和至少 1 条金样例：
   - `drama-planner` → `episode_plan`、`outline_extraction`
   - `drama-writer` → `script_draft`、`script_refine`、`script_completeness`、`dialogue_spoken_refine`
   - `drama-assets` → `asset_character_extract`、`asset_scene_prop_extract`、`asset_image_prompt`、`style_visual_director`
   - `drama-storyboard` → `storyboard_card_director`、`combat_storyboard_addon`、`spectacle_storyboard_addon`、`seedance_compiler_rules`
   - `drama-producer` → 预算/工单规则（代码侧）
   - `drama-editor` → 导出规则（代码侧）
   - `drama-reviewer` → `judge_review`、`moderation_rules`
2. 删除 L1 清单；`PORTING.md` 进 `docs/archive/`。
3. 先删除纯 skill 断言（`test_subskills_manifest`、`SKILL.md` 文档解析）；45 个旧巨石测试留到 P2 统一迁移，不在 P1 动业务断言。
4. `CLAUDE.md` 拆成：
   - `README.md`：人类快速开始、架构、命令。
   - `AGENTS.md`：Agent 行为守则，保留零污染条款，去掉 skill 打包条款。
   - `server/version.py`：唯一版本号。
5. `pipeline_spec.skill_version()` 改读 `server.version`；删除从 `CLAUDE.md`/`SKILL.md` 解析版本的正则。
6. 删除 `check_consistency`、`package_skill`、`release`、`check_import_layers`、`verify_all`、`.install-manifest`、`.merkle-snapshot`。
7. 文档收口：`docs/studio-rebuild-plan-2026-11-21.md`、`docs/webapp-jimeng-plan-2026-11-21.md`、`docs/jimeng-transform-plan-v2-2026-11-21.md` 移入 `docs/archive/`；删除空模板 `docs/PROJECT_GOALS.md`；保留 `docs/spec/` 下的容量契约、Seedance 协议、门禁索引、提示词最佳实践。

**验收**：`rg -l "SKILL\.md|package_skill|check_consistency"` 只命中 `docs/archive/`；`pytest` 不再出现 skill 文档失败；应用启动、创建项目、生成 1 集剧本仍可用。

### P2 立引擎：一个编译器 + 门禁接线（3-4 周）

1. **测试网先迁**：45 个文件 / 928 处 `studio_server.<fn>` 改为 `TestClient(create_app())` + API 断言。保留纯域测试（gates/compile/export）；删除只测旧巨石内部函数的用例。目标是 `0 collection errors`，并把 205 failed / 110 errors 清零或登记为已知红项。
2. **门禁接线（第一天就能做）**：新增 `GET /api/p/{id}/gates?ep=`，直接调 `drama_core.collect_diagnostics`；返回 `diagnostics + coverage + summary`。前端右栏显示八道门状态；剧本/分镜生成后自动跑对应门；FAIL 阻断下一阶段，WARN 可继续。
3. **编译器收口**：
   - 以 `storyboard/ep-NNN.json` 为唯一真源。
   - 新增 `storyboard_to_contract` 适配器，把 JSON 分镜映射为 `shot_contract` 契约。
   - H3 编译只走 `build_h3.render(project, ep, segments)`；`storyboard_compiler` 只保留 `parse_storyboard_card / load / save / asset_entry_map`。
   - `build_seedance` 作为 Seedance 适配器不变。
   - 金样例：用 `projects/2` 的 3 集，旧 Web 编译 vs 新 `build_h3` 编译逐字节 diff；允许有意差异，但必须逐条写明。
4. **提示词知识库**：`references/` 不动内容，新增 `server/core/knowledge.py`：按 stage/shot 特征选切片，单次注入上限（建议 8-12KB），缓存命中；禁止把 800KB 全塞 system prompt。
5. **旧 provider 退役**：`ProviderRouter` 补 `llm_cache` 的 `entry_key` 与内容指纹缓存、尝试预算、未结账统计；`siliconflow_client.py` 在 parity 后删除（2,561 行）。
6. **包结构**：`scripts/` 里被 Web 使用的 47 个模块迁到 `engine/`（`gates/`、`compile/`、`assets/`、`export/`、`providers/`），删除 9 处 `sys.path.insert`。先机械移动 + import 重写，不改逻辑。

**验收**：同一集 JSON 分镜只产出一份 H3 提示词；`build_h3` 金样例 diff 可解释；八道门在 Web 可见且能阻断；`pytest` 0 collection error；没有任何 `studio_server.<fn>` 引用。

### P3 立状态：jobs + 项目作用域 API + 前端路由（2-3 周）

1. 建 §3.4 的 7 张表；现有 `jobs/job_events` 直接扩展，不另起一套。
2. 所有长任务改成 `task_manager.submit`：
   - 分集规划、剧本初稿/精修、分镜生成、资产批量生图、视频提交、导出。
   - 每个任务带 `idempotency_key = sha256(project|ep|stage|inputs_hash|model|params)`。
   - 取消真正落 `cancelled`；进程 kill 后重启，`queued/running` 任务按 `provider_task_id` 续查或重排。
3. 新增 v2 项目作用域 API（§3.5），旧 v1 保留 2-3 周兼容；前端 `client.ts` 90 个方法收敛到按 feature 的 6 个模块。
4. 前端路由：`/p/{id}/source|plan|script/{ep}|storyboard/{ep}|assets|render/{ep}`；`App.tsx` 的 `URLSearchParams` 手写路由退场；TanStack Query 的 key 统一 `[project, ep, stage]`。
5. 拆分两座单体：
   - `NovelFlowPage.tsx` 156KB → `features/script`、`features/storyboard`、`features/assets`、`features/render`。
   - `novelFlow.ts` 167KB → 每阶段一个 controller + 共享事件归约。
   - 先搬不改行为，靠现有 731 个前端测试兜底。
6. 删除 `get_active_project_dir` 的全局语义：所有路由必须显式带 `project_id`；项目台切换不再是服务端状态，而是 URL 状态。

**验收**：在"分集规划中 / 剧本生成中 / 视频提交后"三个点 kill 进程，重启后都能续跑；付费调用零重复；两个浏览器各开一个项目互不串台；刷新页面不丢当前阶段。

### P4 Web 上线：安全、部署、成本（1-2 周）

| 风险 | 现状 | 目标 |
|---|---|---|
| 无认证 | 所有 API 开放 | 单用户登录（env 用户名/密码哈希 + 签名 Cookie）；API 全部鉴权；登录限流 |
| CORS | `allow_origins=["*"]` + credentials | 同源部署，删除通配 |
| 路径穿越 | `/deliver/{path}`、`/assets/ref/{filename}` 直接 `os.path.join` | 统一 `resolve_under(root, rel)`，拒绝 `..` 与符号链接 |
| Key 泄露 | `GET /api/config/get-settings` 返回 `api_key` 明文 | 只返回 `*_set: true`；Key 存 `.env`/keyring |
| 桌面端点 | restart / open-folder / 任意绝对路径 switch | 公网 API 删除；重启交给 supervisor；目录浏览改 ZIP 下载 |
| 假付费门 | `free-desktop-token` + `cost: 0` | 真实价目表 + 单集上限 + 二次确认 + `costs` 台账 |
| 出片上送 | 未接线 | v1 保持手动回填；接 Ark 前必须先过成本门 |
| 上传 | 无大小/MIME 限制 | 限制 200MB/文件、白名单 MIME、临时目录隔离 |

部署：

- `Dockerfile`：node 阶段构建 `frontend/dist` → python 阶段装依赖 → `python -m server`；单 worker（jobs 是进程内循环，多 worker 会重复调度）。
- `docker-compose.yml`：挂载 `./projects`、`./.studio`、`./.env`；健康检查 `/api/health`；日志走 stdout，不落 `studio.log`。
- 备份：每日 `sqlite3 .backup` + `projects` 增量归档；恢复脚本进 `tools/`。
- 反向代理可选 Caddy/Nginx；TLS 由代理负责。

**验收**：干净机器 `docker compose up` 可登录；创建项目→导入小说→生成 1 集→导出，全程只走浏览器；容器重启后续跑；`nmap`/curl 未登录访问全部 401；路径穿越测试 403。

### P5 完整生产（3-4 周，可后置）

1. `providers/ark.py`：Seedream 5.0 Pro 生图 + Seedance 2.5 任务制视频（首帧/尾帧/多参考/参考音频），模型名配置化。
2. 关键帧候选：每镜 2-4 张，点选主图；视频 2 候选点选；候选进 `artifacts`。
3. 放映厅：整集时间线、逐段播放、静帧+TTS+字幕预演；导出 MP4/SRT/剪映 ZIP（`export_jianying_project(out_dir=...)` 已支持，不写本机剪映库）。
4. 成本重写：`producer` 单价从真实价目表读，替换 0.25 元/秒的旧估算；单集上限默认 200 元。
5. 音频 A/B：Seedance 原生音频 vs CosyVoice2；响度 -14 LUFS、24fps、字幕。

---

## 5. 模块去向表（关键 30 项）

| 模块 | 行数 | Web 可达 | 处置 | 阶段 |
|---|---:|---|---|---|
| `check_consistency.py` | 2,252 | 否 | 删除（skill 文档对账） | P1 |
| `siliconflow_client.py` | 2,561 | 否 | 合并进 `providers/` 后删除 | P2 |
| `pipeline_run.py` | 1,500 | 否 | 删除（CLI 编排） | P2 |
| `asset_prompt.py` | 1,185 | 否 | 合并进资产提示词服务 | P2 |
| `task_tracker.py` | 852 | 否 | 删除（jobs 表替代） | P2 |
| `script_completeness.py` | 791 | 否 | 接入剧本续写/修复 | P2 |
| `run_archive.py` | 723 | 否 | 删除（job_events 替代） | P2 |
| `story_bible.py` | 688 | 否 | 接入人物圣经/资产提取 | P2 |
| `episode_plan_jobs.py` | 687 | 否 | 由 task_manager 重写 | P3 |
| `roundtable.py` | 665 | 否 | 删除（改单次 judge） | P1 |
| `run_log.py` | 609 | 否 | 删除 | P2 |
| `studio_contract.py` | 589 | 否 | 删除（旧 Studio 协议） | P1 |
| `adaptation_audit.py` | 587 | 否 | 接入改编保真门 | P2 |
| `drama.py` | 585 | 否 | 退成 `tools/dev_cli.py` | P1 |
| `verify_all.py` | 484 | 否 | 删除（make verify） | P1 |
| `e2e_budget.py` | 400 | 否 | 删除（改 API E2E） | P1 |
| `script_editorial.py` | 399 | 否 | 接入剧本精修 | P2 |
| `asset_gate.py` | 370 | 否 | 接入资产门禁 | P2 |
| `continuity_ledger.py` | 367 | 否 | 接入连续性台账 | P2 |
| `scene_gate.py` | 350 | 否 | 接入场景门 | P2 |
| `studio_config.py` | 338 | 否 | 删除（server/config 替代） | P2 |
| `release.py` | 331 | 否 | 删除 | P1 |
| `package_skill.py` | 283 | 否 | 删除 | P1 |
| `studio_port.py` | 264 | 否 | 移入 `tools/` | P1 |
| `llm_cancellation.py` | 239 | 否 | 删除（task_manager 替代） | P2 |
| `studio_workflow.py` | 203 | 否 | 删除 | P1 |
| `dialogue_alignment.py` | 197 | 否 | 接入台词对齐 | P2 |
| `llm_cache.py` | 179 | 否 | 并入 ProviderRouter | P2 |
| `action_repeat.py` | 119 | 否 | 接入重复动作门 | P2 |
| `check_import_layers.py` | 92 | 否 | 删除 | P1 |
| `token_budget.py` | 77 | 否 | 接入成本预算 | P3 |

**保留不动**：`drama_core`、`quality_score`、`shot_contract`、`build_h3`、`build_seedance`、`check_h3`、`check_seedance`、`check_script`、`check_fidelity`、`prompt_rules`、`video_model`、`ledger`、`export_jianying`、`validate_media`、`media_provenance`、`tts_duration`、`tts_budget`、`style_cards`、`novel_index`。这些是护城河，改接口不改判据。

---

## 6. 删除与新增的净账

| 类别 | 估算 |
|---|---|
| L1 分发壳退场 | 约 4,000 行 + 41KB manifest + 7 份 SKILL |
| L2 编排退场 | 约 6,800 行（部分转 `tools/`） |
| 旧 provider/config 替换 | 约 3,150 行 |
| 新增 jobs/API/安全/路由 | 约 4,000-5,000 行 |
| **净减** | **约 9,000-10,000 行（-9%~-10%）** |
| 工作区体积 | 约 -30MB / -1,700 文件（不含 node_modules/dist） |

这不是"为了少代码而删代码"。删掉的是补偿 skill 形态的适配层；保留的是判据、编译器和知识。**代码总量下降不多，但运行时路径从 3 条变成 1 条。**

---

## 7. 总验收清单

| # | 验收项 | 通过标准 |
|---|---|---|
| 1 | Skill 壳已断 | `rg -e "SKILL\.md" -e "package_skill" -e "check_consistency" -e "install-manifest"` 仅命中 archive |
| 2 | 后端测试 | 0 collection error；通过数 ≥ 1,361；已知红项有清单、有原因 |
| 3 | 前端测试/构建 | 731 passed；`pnpm build` 通过 |
| 4 | 单一编译器 | 3 集金样例 H3 提示词 diff 为 0 或逐条批准 |
| 5 | 门禁 | 八道门在 Web 可见；FAIL 阻断；coverage 区分 executed/skipped |
| 6 | 任务 | 三个 kill 点可续跑；付费调用零重复；取消真实生效 |
| 7 | 项目作用域 | 两个项目并行互不串台；URL 直达任意集 |
| 8 | 安全 | 未登录全 401；路径穿越 403；设置接口不返回 Key |
| 9 | 成本 | 报价来自价目表；单集上限生效；`costs` 有账 |
| 10 | 部署 | 干净机器 compose 启动即用；重启续跑；备份可恢复 |

---

## 8. 风险与止损

| 风险 | 触发信号 | 止损 |
|---|---|---|
| 删测试删掉了业务断言 | 通过数骤降、金样例失效 | 先迁 API 测试，再删旧文件；按测试名逐条对照 |
| 提示词迁移掉质量 | 生成稿比 skill 版短/空/格式坏 | 每份 skill 配 3 条金样例，迁移前后对比 |
| build_h3 适配器失真 | 分镜 JSON 映射后槽位缺、图号错 | 先做 3 集 parity，再删旧编译器 |
| 成本门未修就接视频 API | 单集账单按真实价目翻数倍 | P4 成本门通过前，视频保持手动回填 |
| 多 worker 重复调度 | 同一 job 被两个进程跑 | v1 锁 `--workers 1`；要扩 worker 先上外部队列 |
| 无 git 导致不可回滚 | 误删无法恢复 | P0 第一件事 `git init` + tag；删除先进 `.tmp/legacy-archive` |
| 现有项目数据损坏 | `projects/2` 被移动/覆盖 | 只读迁移；先备份 44MB 到 `.tmp/backup-projects`；不删原目录 |

---

## 9. 需要拍板的三个默认

| # | 决策 | 选项 | 本方案默认 |
|---|---|---|---|
| 1 | 产品形态 | 单用户自托管 Web / 公网多用户 SaaS | **单用户自托管**。SaaS 会引入租户、计费、权限，工期翻倍，且当前没有多用户需求 |
| 2 | v1 出片 | 继续手动回填 / v1 直连 Seedance | **v1 手动回填**，P5 再接 Ark。理由：成本门、幂等、任务恢复未完成前直连=烧钱 |
| 3 | 数据目录 | 保持 `projects/` / 迁到 `data/` | **保持 `projects/`**，只加 `.gitignore` 与挂载。避免移动 44MB 真实项目，减少事故面 |

如果这三项没有异议，执行顺序就是 P0 → P1 → P2 → P3 → P4，P5 后置。

---

## 10. 一句话总结

**先把"半迁移"收成"一条腿"：测试迁到 API、门禁接进 Web、任务收进 SQLite；再把 skill 的分发壳和 CLI 编排壳删掉；最后用 Docker + 登录 + 真实成本门把它变成能上线的 Web 应用。UI 不用重写，引擎不用重造，删的是适配层，留的是判据和知识。**
