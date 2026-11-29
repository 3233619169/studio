# 测试基线与迁移记录

日期：2026-11-29（当前基线）；2026-11-28（上一基线）；2026-11-27/25/23（下方历史迁移记录）
运行时：Windows，Python 3.13（`.python-version`），Node 22 / pnpm 10.33

## 1. 当前基线

| 套件 | 命令 | 结果 |
|---|---|---|
| 后端全量测试 | `.\scripts\python.ps1 -m pytest -q` | **882 passed / 1 skipped / 1 warning，60.1s** |
| 前端单测 | `pnpm --dir frontend test` | **787 passed / 51 files，18.6s** |
| 前端构建 | `pnpm --dir frontend run build` | 令牌检查、契约检查、TypeScript 与 Vite 生产构建通过 |
| OpenAPI 契约 | `pnpm --dir frontend run api:check` | 通过：**114 paths**，JSON 与 `schema.d.ts` 均与后端一致 |
| 架构依赖门禁 | `.\scripts\python.ps1 scripts/check_import_layers.py` | 通过：顶层启动图与全量函数内 import 方向均无越界 |
| Playwright E2E | `pnpm --dir frontend exec playwright test` | **14 passed，38.4s** |
| DB / worker lease | `tests/test_db_repository.py`、`tests/test_worker_lease.py`、`tests/test_durable_job_ledger.py` | 已纳入后端全量；覆盖 epoch、旧 Owner 迟到终态、unknown 不重试 |

唯一 skip 为保留套件内既有的条件跳过，不是新增忽略。唯一 warning 来自 `PydanticAIDeprecationWarning`（`structured_llm.py` 的 `usage()` 调用），不影响结果。

## 2. 重构前原始基线

在 P0 记录、未改动代码时运行：

| 套件 | 结果 |
|---|---|
| 后端全量 | **1306 passed / 263 failed / 159 errors / 279 skipped / 1 warning，129.20s** |
| 前端 | **731 passed / 26 files** |

原始日志：`.tmp/pytest-baseline.txt`、`.tmp/frontend-test-baseline.txt`。

该结果与方案文档引用的旧数字（1361/205/110）不一致；本文以仓库实测为准。

## 3. 为什么保留测试数变少

P1 把 55 个直接依赖已退役 Skill/桌面编排模块的测试移入 `.tmp/legacy-archive/p1-legacy-tests-20261122`。这些测试导入的模块已经不存在，保留它们等于保留死代码。当前保留的是 Web 应用实际使用的域逻辑、HTTP 路由、DB、worker、认证与契约测试。

保留套件从 P1 的 764 passed / 5 failed / 1 skipped，修到 776 passed / 0 failed；随后移除 `tests/test_studio_port.py`（桌面动态选口已退役，33 条用例随之归档），P1 收尾时为 **743 passed / 1 skipped**；P2–P5 新增测试后以 §1 的 774 为准。

## 3.1 去桌面收尾（2026-11-22）

- `scripts/studio_port.py`、`scripts/start_studio.ps1`、`scripts/studio_config.py` 与对应测试移入 `.tmp/legacy-archive/p1-desktop-restart-20261122/`。
- `scripts/llm_cache.py` 不再 import `studio_config`：缓存目录由 `NOVEL2DRAMA_LLM_CACHE_DIR` 或仓库根 `.tmp/llm_cache` 决定，全局配置读取返回空字典，stage 白名单与 TTL 使用显式默认。
- 版本收敛到 `server/version.py`：`server.app` 元数据与 `scripts/pipeline_spec.app_version()` 同读一个常量，OpenAPI 契约测试新增防漂移断言。
- `references/` 与脚本用法里的 `<技能目录>` 占位统一改为仓库根相对路径 `scripts/`，不再指导用户去找不存在的 Skill 目录。

| 原失败 | 处理 |
|---|---|
| `test_stub_char_blocks_have_single_age_and_no_age_fail` | 骨架已不写年龄；断言改为“不出现具体年龄” |
| `test_styles_registry` 两条 | 产品逻辑只保留 K01 与 K01 的 5 个参数组；期望从 5 卡/14 组改为 1 卡/5 组 |
| `test_target_episodes_closure` | 移除对 `projects/2` 私有 fixture 文件的依赖，改为纯内存三集用例 |
| `test_e2e_full_stack_pipeline` | 视频直出未接线时按 fail-fast 断言；异步链改为持久任务入队 + 独立 worker 领取执行 |

## 3.2 重启入口与资产提示词（2026-11-22）

- `POST /api/system/restart` 让 API 进程以退出码 75 退出，`scripts/start_web.ps1` 捕获后自动重拉；
  前端顶栏 `RotateCw` 按钮打开确认弹窗，健康轮询到新 `instance_id` 后自动刷新。
  Docker 由 compose 的 `restart: unless-stopped` 负责重拉；worker 为独立进程，不随 API 重启中断。
- 真实进程验证：`start_web.ps1` 启动 8123 端口，`POST /api/system/restart` 返回 200，
  启动器日志出现 `API restart requested; starting a new process...`，健康检查得到与旧值不同的新 `instance_id`。
- 资产提取在合并清单后自动调用 `asset_prompt.fill_prompts`：先按接线单补提示词骨架
  （首次提取时连资产提示词文件一起创建），再按人物/场景道具两批调用文本模型写回。
  清单项的就绪状态改为读资产块 `prompt_state`：`ready` / `pending` / `missing`，不再用
  `description` 或 `purpose` 误判。
- `POST /api/assets/prompts/fill` 提供手动补全；资产面板在 `promptsPending > 0` 时显示
  “生成提示词 (n)”按钮。

## 3.3 Web 回归修复（2026-11-23）

- 路由不再按 `view` 重建整个 `App`：`router.tsx` 移除传给 `<App>` 的 `key`，浏览器前进/后退通过
  `routedView` effect 同步，URL 指定另一剧目时走 `/api/dramas/switch`。
- `PromptStudioPage` 改为常驻、按视图 `hidden`，换剧目才按 `key` 重置；搜索、tab、选中项、
  画风子 tab、沙箱变量与资产筛选/搜索写入按剧目隔离的 sessionStorage。
- 资产提取与批量提示词补全进入统一任务台账（`asset_extract` / `asset_prompt_fill`），
  `request_started` / `done` 回传 `job_id`；任务中心对运行中的大模型任务优先走
  `POST /api/tasks/{job_id}/cancel`。SSE 客户端断开时任务落 `cancelled`，不再永久“进行中”。
- 提示词 DTO 统一去 Markdown 围栏：后端 `plain_prompt_text()` 清洗角色/场景/道具母图，
  前端 `plainPromptText()` 在复制、卡片、编辑弹窗与 AI 结果处兜底。
- 新增 Playwright 用例“切到指令中心再回原著与分集，页面状态不丢”；全套 9 条通过。

## 3.4 统一执行方案 G0–G5 落地（2026-11-23）

`docs/unified-execution-plan-2026-11-23.md` 的 G0–G4 代码已全部落地；G1 的服务端导出 409 / 前端交付预检面板已在后续 Web 化重构中移除，但 `/api/delivery/preflight` 作为 Web 交付页的只读报告端点保留，它不阻断导出。

- G0：`references/studio_rules.toml`（12 规则 + 12 片段）、`studio_core/compile_studio_rules.py`、`scripts/studio_rules_lint.py`、`studio_core/rule_registry.py`；`diag()` 带 `rule_id`，golden 130 条逐条一致。
- G1：`studio_core/delivery_report.py` 唯一聚合器；`POST /api/delivery/preflight` 调用 `build()` / `write()`；导出 409 与旧 `GateDeliveryPanel.tsx` 已删除。
- G2：`script_state` 状态机、保存/门/状态端点、分镜入口剧本门 409、资产 upsert/validator、删 8k、新项目默认 `studio_config.json`（只写 `gates.script`）。
- G3：`source_manifest`、豁免 `scope_hash`/`rule_id`/过期、delivery fix 动作、`rule_usage` 追溯。
- G4：提示词三层合成、七信号条件挂载、`check_delivery_spec` 画幅/时长/字幕/AI 标识、剪映 manifest。
- G5：`STUDIO_RULES_MODE=off|shadow|on` 与 `gates.script=warn` 回滚；导出没有 gate，`gates.export` 已从新项目配置移除。盲评/成本指标需人工按方案 §10 执行，代码侧不伪造评分。

新增回归：`test_rule_blockers.py`、`test_studio_rules.py`、`test_delivery_report.py`、`test_script_state.py`、`test_asset_upsert.py`、`test_source_manifest.py`、`test_gate_waivers_rule_id.py`、`test_rule_usage.py`、`test_delivery_spec_manifest.py`、`test_signals.py`、`test_prompt_layers.py`、`test_ref_manifest_m1.py`、`test_task_manager_bus.py`、`test_web_export_gates.py`。

当前实测（2026-11-25 22:30 复测）：后端 **638 passed / 1 skipped**，前端 **593 passed / 27 files**，`tsc -p tsconfig.app.json --noEmit` 通过；规则 catalog `sha256:fbc5d1f01ed0`（规则 12 · 片段 12 · blocker 7）。`scripts/verify_all.py` 已删除 `_run_module_main` / 子进程适配层，八道门禁入口收敛为 `run_gate()` / `verify_project()` 纯函数（`ledger` 内部 `cmd_*` 仍供 Web 调用，参数用 `types.SimpleNamespace` 承载）。

验收命令（全绿）：

```powershell
.\scripts\python.ps1 -m pytest -q
.\scripts\python.ps1 scripts\studio_rules_lint.py
.\scripts\python.ps1 scripts\check_import_layers.py
```

示例项目 `projects/2` 的内容门仍可能带 advisory；门禁按 severity 判 blocker，样例资产缺字段保留为待补内容，不用代码伪造清零。

## 3.5 持久化 SSE 与异步任务改造（2026-11-27）

按《novel-studio 持久化 SSE 与异步任务架构改造执行蓝图》把 5 个 AI 阶段（剧本生成/精修、资产提取、分章分镜、单段重出、章节规划、资产生图）从“HTTP 请求内执行、断线即取消”迁到任务账本 + 独立 worker。

- 账本：`jobs` 新增 `client_request_id / active_dedupe_key / max_attempts / kind`，新增 `pending_cancels`、`worker_heartbeats`；`create_or_attach_job` 提供幂等复用，付费任务 `max_attempts=1` 且负租约直接 failed；终态清空 dedupe key。
- 事件：新增 `server/core/job_events.py::JobEventBuffer`（150ms/120 字合并 text/thinking），事件落 `job_events` 表；`/api/tasks/events` 与 `/api/tasks/{job_id}/events` 支持 `Last-Event-ID` / `?after=` 续传。
- Worker：`server/worker.py` 改为 `llm=2 / image=3 / video=2 / default=4` 分类并发池，0.5s 取消监听、租约心跳；业务逻辑拆入 `server/job_runners/`，测试与 worker 共用 `execute_job`。
- 网关：5 个 `/jobs` 提交端点统一 `JobSubmitResponse` 信封；旧 `/stream` 端点已删除，OpenAPI 从 119 收敛到 112 paths；`Caddyfile` 对 SSE 关闭压缩。
- 前端：`streaming.ts` 增加 `connectJobSse`（6 次重连、游标续传、终态唯一），`actions.ts` 5 个入口全部改走 `/jobs`；`useActiveJobAttach` 在 F5 后按 running 任务重附着，OneClickShell 轮询降为 30s 对账 + 600ms 去抖。
- 测试：新增 `tests/test_durable_job_ledger.py`、`tests/test_worker_runners.py`、`tests/test_durable_transport.py`、`tests/_stage_runner.py`；旧 SSE 路由测试迁移为 Runner 账本语义，断言统一为“成功只有 done、失败只有 error”。

`ruff check --select F` 对新架构文件全绿；全仓仍有历史 UP/E 违规与 node-id 旧文件的 F401，保持基线不扩大。

## 4. 新增测试

| 文件 | 覆盖 |
|---|---|
| `tests/test_db_repository.py` | SQLAlchemy repository、lease 字段、旧库自愈 |
| `tests/test_worker_lease.py` | worker 认领、心跳、取消、过期 lease 重领 |
| `tests/test_openapi_contract.py` | 所有 JSON 路由必须有非空 response schema；operationId 唯一；核心模型存在 |
| `tests/test_auth_web.py` | 认证开启时 health 公开、业务 401、登录/登出 Cookie、上传上限 413；启用登录时拒绝空 hash/占位密钥 |
| `tests/test_web_export_gates.py` | `GET /api/gates` 映射、`POST /api/export/jianying/download` ZIP 流 |
| `tests/test_system_restart.py` | 重启请求置 pending、返回实例标识、重复请求 409 |
| `tests/test_asset_prompt_state.py` | `prompt_state` 的 ready/pending/missing、首次提取自动建提示词文件、假模型填槽后真正写回、三类母图去围栏 |
| `tests/test_asset_prompt_fill_route.py` | 批量补全登记 `asset_prompt_fill` 并正常完结 |
| `tests/test_asset_extract_route.py` | 提取成功回传 `job_id`、台账 `asset_extract` / `done` / `stage=assets` |
| `tests/test_task_manager_bus.py` | 客户端断开不再取消任务；进程内取消只打断协程，终态由 worker 落账 |
| `tests/test_durable_job_ledger.py` | 幂等 attach、终态清 key、付费任务负租约 failed、事件写盘 |
| `tests/test_worker_runners.py` | 5 个 job handler 的成功/失败终态与事件序列 |
| `tests/test_durable_transport.py` | `Last-Event-ID` 游标续传、cancel-before-register、kind 路由、心跳可见 |
| `frontend/src/__tests__/loginPage.test.tsx` | 登录表单 Zod 拦截、成功跳转 |
| `frontend/src/__tests__/promptText.test.ts` | 前端去围栏、空值与多余空行 |
| `frontend/src/__tests__/workspaceSession.test.ts` | 按剧目隔离读写、scope/key 切换与清理 |
| `frontend/e2e/specs/*.spec.ts` | 9 条：登录、建项目/导入、分集/剧本、分镜/出片 fail-fast、门禁/导出、管理台、深链路由、切页状态、提示词 |
| `tests/test_source_manifest.py` | 文件级源清单、aggregate 排除台账、stale 判定、豁免 scope 不受台账影响 |
| `tests/test_waivers_web.py` | Web 逐条豁免：理由必填、重复拒绝、scope_hash 写盘与内容变化过期 |
| `tests/test_gate_waivers_rule_id.py` | 豁免按 rule_id/code 双匹配、scope_hash 过期 |
| `tests/test_rule_usage.py` | 规则片段引用、rule_usage 落库/JSONL、追溯 |
| `tests/test_delivery_spec_manifest.py` | 画幅/时长/字幕/AI 标识/片头、manifest 哈希与门禁 |
| `tests/test_signals.py` | 七信号正反例、纯对白零增量、条件片段预算 |
| `tests/test_prompt_layers.py` | 创作覆盖保留契约、旧签名兼容、`STUDIO_RULES_MODE=off` 回滚 |
| `tests/test_ref_manifest_m1.py` | M1 编号占位降级 WARN、M2 仍 FAIL |
| `tests/test_script_state.py` / `tests/test_asset_upsert.py` | 状态机、409 前置、十次 upsert 单块、422 待补字段 |
| `tests/test_single_chain.py` | storyboard 单 IR 资产清单、source_manifest 新鲜度、手改 prompt 被拒、交付页与 `delivery_report` 共用报告 |
| `tests/test_import_graph.py` | API 启动图不装载门禁模块；`limits` 叶子与延迟导入守卫 |

## 5. 已知测试层缺口

- Docker 构建与 `docker compose up` 未在本机验证：Docker Desktop 引擎无法启动（`com.docker.service` 停止，启动报 unable to start）；已做 `docker compose config --quiet` 语法校验。
- 本机生产模式 smoke 已做：`/api/health` 200、未登录 `/api/dramas/list` 401、`/p/demo/novel` 200、登录 200、登录后列表 200；不是容器验收。
- 前端仍有部分组件经 `api/actions.ts` 门面访问生成客户端；手写 HTTP 端点表已清零，`api/streaming.ts` 只保留 SSE 解析与传输类型。
- `scripts/` 已收口为 6 个运维/门禁运行器；域引擎在 `studio_core/`，`server/` 直接 import，无 `sys.path` 兼容垫片。
- P6 真出片、MP4/SRT/TTS 成片未接线，出片端点按 fail-fast 断言。
