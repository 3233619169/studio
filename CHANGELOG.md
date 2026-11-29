# Changelog

格式参照 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。本项目当前没有正式版本号发布节奏：2026-11 的增量按日期倒序归组为日期锚点节，同日多个批次以小节标题区分；此前的正式发布见文末 4.x 节。

## [2026-11-29]

### 输出 token 预算扫尾：全通道不设限（C-BUDGET@4）

**根因**：C-BUDGET@3 已把剧本主通道改为 `script_max_tokens=None`（不传 `max_tokens`），但分镜批量、章节要素提取、资产提取/提示词补全/提示词沙箱、单段重出仍残留 8000/12000/16000 的显式小上限——同一缺陷类未扫清。小上限不省成本（计费按实际生成量），只把成功调用变成截断失败、再触发重试重复付费；深度推理模型思考与正文共享输出额度，小上限正是「只有思维链没有正文」与 `finish_reason=length` 的事故源。行业对标：[OpenAI 控制响应长度](https://help.openai.com/en/articles/5072518-controlling-the-length-of-openai-model-responses)（`max_output_tokens`/`max_completion_tokens` 可选，长度靠 prompt/verbosity、思考量靠 `reasoning.effort`，推理 token 计入输出用量）、[Anthropic Messages](https://docs.claude.com/en/api/messages)（`max_tokens` 必传，正确形态是设到模型硬上限而非小值）、[LangChain `max_tokens` 默认 None](https://reference.langchain.com/v0.3/python/google_vertexai/chat_models/langchain_google_vertexai.chat_models.ChatVertexAI.html)、[Vercel AI SDK `maxOutputTokens` 可选](https://ai-sdk.dev/v5/docs/reference/ai-sdk-core/generate-text)。

- 删除 `STORYBOARD_MAX_TOKENS`（structured_llm 与 router 两处同名常量，router 侧已是死代码）与 `CHAPTER_EXTRACTION_MAX_TOKENS`；6 类调用点统一不传 `max_tokens`（工厂 None/0/负 = 不传参数语义不变，模型自然写完）。
- 显式设值模式（`script_max_tokens>0`）与溢出提档护栏（C-OVERFLOW-GUARD@1 / C-OVERFLOW-LENGTH@1）原样保留，留给需要硬上限的场合；不设限路径无参数可提档属预期语义，length 异常仍走既有失败路径并追加设置建议。
- `tests/test_asset_extract_route.py` 提示词补全预算断言改为「不传」；`references/script-format.md`、`references/troubleshooting.md` 的 16000 预算口径同步改为不设限，并重编译 `references/_studio_rules.generated.json`（源文档 sha 新鲜度门禁，生成物随因同提交）。
- 验证：后端 **837 passed / 1 skipped**、前端 **779 passed / 51 files**、`pnpm build`、`check_import_layers`（88 模块）、`studio_rules_lint`（规则 12 · 片段 12 · blocker 7）全绿。

## [2026-11-28]

### 全局任务流三项回归根治：project 单口径 + 观察者自愈 + 规划流统一（C-GLOBAL-STREAM-FIX@1）

**收尾补全（同日第二轮）**：F5 重接回 `chapter_direct` 真正落到 flow——attach 帧到 FlowAction 的映射抽成 `novelFlow.attachFrameActions` 纯函数（唯一真源，章节规划不分章、绕过 ep>0 守卫走 `plan_event` 通道，与直接流共用 `reducePlanEvent`；script_draft/storyboard/assets 分支语义逐字保持，无章号帧明确丢弃），`NovelFlowPage.onFrame` 只按序 dispatch；novelFlow.test.ts 新增 3 用例锁分支与丢弃语义。前端 **738 passed / 49 files**。复核确认 `job_events` 双索引并存：`idx_job_events_job_id (job_id, id)`（理想索引）早已存在，遗留 `ix_job_events_id_job (id, job_id)` 仅冗余、无需新增索引。

**根因**：`jobs.project` 列值域不 canonical（绝对路径与目录名并存），三个读路径各用一套口径——写入用目录名（job_submit）、快照 `list_jobs` 用四路 LIKE 模糊匹配、全局事件流 `list_global_task_events` 用精确匹配——导致前端传绝对路径时新任务的实时 `task_update` 帧全部被过滤掉，只剩 30s 轮询兜底。

- **project 单口径（根治）**：`project_key()` 下沉到 `server/core/db.py` 成为存储层不变量——`create_or_attach_job` 写入归一、`list_jobs` / `list_global_task_events` 读侧共用精确匹配；`init_db` 新增遗留行无损自愈（路径形 → 目录名，幂等）。四路 LIKE 连带消灭：同名子串剧目互误伤（"demo" LIKE 进 "demo2"）的隐患一并去除。`job_submit.project_key` 改为 re-export，单一实现。
- **全局观察流自愈**：服务端空闲 ≥15s 补一帧 `event:heartbeat`（`tasks.py GLOBAL_STREAM_HEARTBEAT_SECONDS`，id=当前游标不写账本；observer 传输保活语义，与 per-job 的 running-gated 业务心跳刻意不同）；前端 `connectGlobalTaskSse` 改观察者契约——瞬断退避重连**永不放弃**（旧实现累计 24 次失败后静默死亡，页面安静约半小时后全局流失效只剩轮询），确定性 4xx / 协议不对直接停，重连带 `Last-Event-ID` 游标续传。
- **章节规划流统一**：`apiStreamChapterPlanJob` 的手写单发 fetch 改走 `connectJobSse`（指数退避重连、游标续传、排队看门狗、`StudioRequestRejectedError` 统一错误契约）；`ATTACHABLE_STAGES` 补 `chapter_direct`（F5 后章节规划任务重新接入事件流，不再脱钩）。
- 顺带修复：`latest_global_event_id()` 补上与其余助手一致的 `init_db` 纪律（空库直接查询会 OperationalError）。
- 测试：新增 `tests/test_project_scope_filter.py` 6 用例（遗留行自愈/写侧归一/精确口径防子串误伤/全局流过滤与快照同口径/心跳保活/间隔裕量），前端重写 chapter-plan 订阅用例并新增观察者契约 4 用例（30 次失败不死线/4xx 即停/游标续传/空闲超时重连不抛）；后端 **778 passed / 1 skipped**、前端 **735 passed / 49 files**、`tsc`、`pnpm build`、`check_import_layers`、`studio_rules_lint` 全绿。实测：dev reload 后真实台账遗留绝对路径行已全部归一（`select distinct project` 仅剩目录名）。

### Worker 自愈：API 内置 supervisor 自动拉起离线 Worker（C-WORKER-SELFHEAL@1）

**问题形态**：本地 dev 模式下 Worker 是独立进程，`start_web.ps1` 只管 API；忘开 Worker 时入队直接 503（fail-fast 熔断），用户面对「请在服务器上运行 scripts/start_worker.ps1」的手动指引。行业对标（[FastAPI 官方建议重活用独立任务队列](https://fastapi.tiangolo.com/tutorial/background-tasks)、[Rails Solid Queue supervisor 自动重启死掉的 worker](https://github.com/rails/solid_queue)、Compose `restart: unless-stopped`）：自愈靠监督器自动拉起，不靠人记住手动开窗。

- 新增 `server/worker_supervisor.py`：API lifespan 内周期检查 `worker_heartbeats`（首次推迟 20s > 心跳窗口 15s，防 start_dev 并发双开的竞态），离线且冷却期（45s）已过时以 `sys.executable -m server.worker --poll 1.0` 拉起**真正的独立进程**（Windows `CREATE_NO_WINDOW` / POSIX `start_new_session`，日志重定向 `.studio/worker.log`，落 `.studio/worker.pid`）。只拉起不杀进程——Worker 生命周期独立于 API 是架构前提（dev 热重载绝不能连带杀掉正在跑付费任务的 Worker）。
- 开关 `STUDIO_AUTO_SPAWN_WORKER`（默认 true）：docker-compose 的 api 服务显式置 0（worker 由 `restart: unless-stopped` 的独立服务监督，职责不重叠）；`start_worker.ps1` 手动路径保留，心跳互认天然互斥。
- 熔断闸门（`ensure_worker_online` 503）原样保留作为兜底横幅；自愈让它在 ≤20s 内自清。
- 测试：新增 `tests/test_worker_supervisor.py` 6 用例（开关闸门/在线跳过/离线拉起+冷却防双开/日志滚动/循环周期与立即收敛/lifespan 装配）；后端 **772 passed / 1 skipped**、`check_import_layers`（87 模块）、`studio_rules_lint` 全绿。端到端实测：dev reload 生效后 API 于 ~20s 自动拉起 Worker（pid 落盘、心跳入表、积压 queued 任务被正常清偿）。

### 剧本页对照视图：段落映射联动 + 滚动抖动根治（C-SRCMAP@1）

**抖动根因**（依据 [web.dev 动画性能指南](https://web.dev/articles/animations-guide)：动 layout 属性逐帧 reflow；[MDN scroll-behavior](https://developer.mozilla.org/en-US/docs/Web/CSS/Reference/Properties/scroll-behavior)：smooth 滚动在主线程）：

- 旧对照视图用**双向滚动镜像**（两栏 scrollTop 按比例互写 + rAF 单帧解锁）：镜像写入的 scroll 事件在锁释放后才到达，触发反向镜像形成滚动打架；且比例映射对内容长短不一的两栏必然错位。已整体删除。
- 场景跳转同时跑两个 smooth 滚动（剧本栏 `scrollIntoView` + 原文栏比例 `scrollTo`），互相竞争。
- 进度条 `transition-[width]` 逐帧改布局属性 → 改 `scaleX` transform（compositor 合成）。

**段落映射**（对标 CAT 工具行业模式——[Smartcat 编辑器](https://help.smartcat.com/editor-functionalities-overview)、[Wordbee Segments](https://help.wordbee.com/wbt/the-segments)、[Smartling CAT](https://help.smartling.com/en-us/articles/16965795-cat-tool-overview)：源/目标行级绑定 + 活动段高亮 + 段驱动单向滚动，不做连续镜像）：

- 新增 `studio_core/script_source_map.py`（确定性、只读、零模型调用）：锚点只收逐字核验过的证据——保真清单 `fidelity/ch-NNN.json` 里过门的 `source_quote`（dialogue/facts）+ 剧本台词行逐字命中（复用 `check_fidelity.norm` 归一口径与 `MIN_QUOTE` 下限）。定位用「全段归一化串 + 段偏移表」支持**跨段 quote** 精确落区间；转述场景如实 `mapped=false`，不猜、不模糊匹配凑数。段落口径 = 去章头后按空白行分段（`split_paragraphs` 唯一实现，前端 `lib/scriptSourceMap.ts` 镜像副本，两端单测锁同一组用例）。
- 新增 `GET /api/script/source-map`（`ScriptSourceMapResponse`，OpenAPI 113 paths）；映射随剧本文本 revision 重拉（重新生成剧本后缓存失效）。
- 对照视图重构为 `ScriptCompareView`（活动段模型）：原文按 `data-para` 段落渲染；滚动剧本栏 → IntersectionObserver 跟踪当前场景 → 原文对应段落高亮（只高亮不滚动）；点击场景块 → 原文栏平滑滚到首段；点击原文段落 → 反查引用场景 → 剧本栏滚到该场景；场景头挂「原文 N–M 段」指示与「M/N 场已对照」计数。段落口径失配（摘要回退/分段不一致）时联动整体降级——宁可无联动，不给错联动。视口内相对定位滚动（不再用 `scrollIntoView` 连带滚动页面）。
- 段落映射的已知边界（诚实降级）：剧本是重写体，纯转述场景（真实项目实测如场 1/4）没有逐字锚点即不映射；保真清单填完过门后映射覆盖率自动上升。未接入生成期锚点（会改付费生成 schema，超出本次范围）。
- 测试：新增 `tests/test_script_source_map.py`（10 用例：跨段定位/锚点绑定/骨架降级/端点契约）与前端 `scriptSourceMap.test.ts`（镜像用例）+ `scriptCompareView.test.tsx`（联动行为锁）；后端 **758 passed / 1 skipped**、前端 **719 passed / 49 files**、`tsc`、`pnpm build`、`api:check`（113 paths）、`check_import_layers`（87 模块）、`studio_rules_lint` 全绿。

## [2026-11-27]

### 持久化 SSE 与异步任务架构：任务账本 + 独立 Worker + F5 重附着（C-DURABLE-SSE@1）

- 5 个 AI 阶段（剧本生成/精修、资产提取、分章分镜、单段重出、章节规划、资产生图）从 HTTP 请求协程迁入 durable job：`jobs` 新增 `client_request_id / active_dedupe_key / max_attempts / kind`，新增 `pending_cancels` 与 `worker_heartbeats`；付费任务 `max_attempts=1`，负租约过期直接 failed，终态清空 dedupe key。
- 新增 `JobEventBuffer`（150ms/120 字合并 text/thinking）与 `job_events` 落盘；`/api/tasks/events`、`/api/tasks/{job_id}/events` 支持 `Last-Event-ID` / `?after=` 游标续传，`Caddyfile` 对 SSE 关闭压缩。
- `server/worker.py` 改为 `llm=2 / image=3 / video=2 / default=4` 分类并发池，租约心跳 + 0.5s 取消监听；业务拆入 `server/job_runners/`，`GeneratorExit` 不再取消任务；旧 `/stream` 端点删除。
- 前端 `streaming.ts` 增加 `connectJobSse`（6 次重连、游标续传、终态 done/error/cancelled），5 个入口改走 `/jobs`；`useActiveJobAttach` 支持 F5 后按 running 任务重附着，OneClickShell 轮询降为 30s 对账。
- 测试：后端 **747 passed / 1 skipped**；前端 **690 passed / 46 files**；`tsc --noEmit`、`pnpm build`、`api:generate`、`api:check`（112 paths）、`verify_all --self-test` 全绿；Playwright 仍有 8 条 UI 重构后的选择器漂移失败，与本改造无关。

## [2026-11-25]

### 门禁纯函数化：verify_all 不再调模块 main（C-GATEPURE@1）

- 八道门禁删除 CLI 入口：`build_cast`、`check_assets_lock`、`check_script`、`check_fidelity`、`check_h3`、`check_delivery`、`content_gate` 删除 `main()` 与 argparse；`ledger` 删除 59 个参数的命令行解析，`cmd_*` 内部改用 `types.SimpleNamespace` 承载参数。
- 统一纯函数出口：七道门新增 `run_gate(project, ...)`，台账新增 `verify_project(project)`，返回 `(退出码, 输出文本)`，不再读写 `sys.argv`。
- `scripts/verify_all.py` 删除 `_run_module_main`、`child_cmd`、`run_subprocess`、`run_inproc` 与 `--inproc/--jobs`，按固定顺序直接调用纯函数；130 章全量实测从子进程模式约 1.2s 降到约 0.3s。
- 顺带修正内容门：未指定 `--chapter/--all` 时默认扫描全部 storyboard 章；`--summary-only` 仍照打 FAIL 明细，不再只给退出码。
- 新增守卫：`test_web_only.py` 断言八门无 `def main()`、八门无 argparse、`verify_all` 无子进程 CLI 适配层；`test_legacy_chapter_count_removed.py` 改为断言 `ledger.main` 不存在。
- 验证：后端 640 passed / 1 skipped；`verify_all --self-test`、`check_import_layers`（77 模块）、`studio_rules_lint` PASS；前端 593 passed / 27 files，`api:check`（108 paths）、`tsc --noEmit`、`pnpm build` PASS；`clean_workspace` 无残留。

### Web-only 深层清理：旧 model/ 实现实删（C-WEBONLY@2）

- 删除 `studio_core/contract_h3.py`、`compile_manifest.py`、`quality_score.py`、`check_continuity.py`；`drama_core.py` 重写为 `gate_engine.py`，只读 `storyboard/ch-NNN.json`，`load_model/scaffold_model/compile_model/apply_model/input_hashes/lock_status` 全部移除。
- `export_cutlist`、`producer`、`ref_manifest`、`ledger`、`build_assets`、`dedup_shots` 的 `model/` 读写改到 storyboard / `.studio/ref-plans`；`dramas.create` 不再创建 `model/`；旧集迁移不再改 `model/`。
- API 契约改名为 `storyboard_file` / `storyboard_missing` / `artifacts.storyboard`；前端页面、类型与 OpenAPI schema 同步；`tests/fixtures/golden/model/` 归档删除，新增 `test_web_only.py::test_core_has_no_legacy_model_io` 守卫。
- 验证：后端 638 passed / 1 skipped；`verify_all --self-test`、`check_import_layers`（77 模块）、`studio_rules_lint` PASS；前端 593 passed / 27 files，`api:check`（108 paths）、`tsc --noEmit`、`pnpm build` PASS；`clean_workspace` 无残留。

### 剧本生成「字数下限」判据修正（C-FLOOR@1）

- 删除 `max(int(target_seconds * 20), len(source)//2)`：20 字/秒 是 5.6 字/秒的 3.57 倍，476 秒的章要求 9521 字（原文只有 2666 字），任何忠实改编都不可达——模型三写三败后整轮失败。
- 新增 `chapter_budget.script_body_floor(target_seconds, source_chars)`：阈值 = `max(秒×5.6÷2, 原文÷2)` 的「半程兜底」，只拦腰斩稿；节奏合不合拍由时长折算判（台词字/语速 + 动作拍×拍时），不由字数判。
- 净稿 system 改为插槽模板（`{{target_seconds}}` / `{{speech_lo}}` / `{{speech_hi}}`），`render_prompt_ex` 按本章真实秒数渲染：修掉注册期无参渲染把「0 秒 / 0~0 字」固化进 system 的 bug；`{{chapter}}` 由 `ep` 别名填上；旧 `render_prompt` 入口共用同一套变量派生。
- 下限门回喂文案改为「按本章 X 秒 × 5.6 字/秒折算……不要注水」，删除「思考挤占输出预算」的错误归因（`script_max_tokens=null` 时不成立）。
- 新增 `tests/test_script_floor_gate.py`（任意章节的下限可满足性 + 事故数值不回流）与 `tests/test_script_prompt_render.py`（真实秒数与章号渲染）。
- 验证：相关 6 个测试文件 97 passed；`chapter_budget --self-test` 通过；全量 778 passed / 85 failed（失败集中在 `chapter_quota` / `segment_contract` / `source_manifest` / `shot_continuity` 等未完成的在途改动，与本次无关）。

## [2026-11-23]

### Web 回归修复：路由常驻、任务台账、提示词去围栏

- 路由不再因视图变化重建整个 `App`：`router.tsx` 删除 `key`，`App` 通过 effect 同步浏览器前进/后退，URL 指向另一剧目时调用 `/api/dramas/switch`。`PromptStudioPage` 改为常驻 `hidden`，换剧目才重置。
- 工作区状态按剧目持久化到 sessionStorage：搜索、tab、选中项、画风子 tab、沙箱变量、资产筛选与搜索在“指令中心 ↔ 原著与分集”切换后保留。
- 资产提取登记为 `asset_extract`、批量提示词补全登记为 `asset_prompt_fill`，SSE 回传 `job_id`；任务中心优先走统一取消，SSE 断开落 `cancelled`。
- 角色/场景/道具母图提示词统一剥离 Markdown 围栏：后端 `plain_prompt_text()` 清洗 DTO，前端 `plainPromptText()` 在复制、卡片、编辑与 AI 结果处兜底。
- 验证：后端 774 passed / 1 skipped；前端 745 passed / 32 files；构建通过；OpenAPI 101 paths；Playwright 9 passed。

## [2026-11-22]

### 奇观调度模块落地（异象/出场/比例/六维色彩/构图/残影）

- 新增 `references/spectacle-direction.md`：天地异象四等存在方式（背景/环境/身体/规则）、强者出场三拍、人物比例锁定与同框合同、双角色六维色彩映射、六构图与机位配对、空间合同五栏、H3/Seedance 落法与七查。
- `references/action-craft.md` 新增 `五之六、残影四要素与 ACT 配额`：形状/数量/颜色/存续、三种残影类型、A/C/T 视角配额与四查；`references/blocking.md` 新增「空间合同」五栏与运动闭环/环境交互要求。
- `references/combat-index.md` 增加奇观/出场/比例/色彩/构图/残影路由；`references/delivery-layers.md` 的「接缝与打戏调度」增加奇观与残影指针；`scripts/stage_plan.py` 在 write/h3 阶段按需挂载 `spectacle-direction.md` 与残影小节。
- `references/voice-anchors.md` 增加按情绪取用的语气词库与三问；`references/dialogue-doctor.md` 增加 `2.3 内心独白：第一人称 + 闭口`，机检新增 **F 心声第三人称**（`check_dialogue.py`，全 WARN、不阻断）。
- `scripts/combat_router.py` 新增 `--spectacle` 五栏奇观卡（异象/出场/比例/六维色彩/构图与空间锚点），保留原四栏招式卡与 `--self-test`。
- 指令中心双入口：`prompt_registry` 新增 `spectacle_storyboard_addon`（storyboard 分类，分镜视频页可见）；`server/routers/prompts.py` 在 combat 场景的装配层插入 `spectacle_rules` 并重排层号（dialogue 仍 6 层，combat 7 层）。
- `episode_card_sys_prompt()` / `segment_card_sys_prompt()` 增补奇观调度与心声第一人称压缩规则，实际生成链路同步生效，不只停留于展示层。
- `skills/drama-storyboard/SKILL.md` 增可选奇观模块；`skills/drama-reviewer/SKILL.md` 增 4 条奇观/空间 WARN。
- 未实施即梦/Dreamina 适配（用户明确不用即梦）。

### Seedance 段首「格式 + 画风」双行与项目画幅真源

- `compile_seedance_segment()` 段首新增两行：`格式：Xs｜比例 构图｜分辨率`（`studio_config.format` 派生）与 `画风：`（画风锁 `video_style_zh` 逐段逐字复用）。场景与站位合并为一行；横屏左右并置、竖屏前后错开；镜头正文已写死站位时不再追加全局站位句（防方向相反打架）。
- `style_cards.resolve_style()` 新增 `video_style_zh`：从 11 槽派生视频用中文画风句，剔除纯白背景、深景深、均匀曝光、母图光比等白底资产图专用参数；不新增画风锁文件块，历史项目零迁移。
- `studio_config.json` 新增 `format.ratio` / `format.resolution`；新增 `GET/POST /api/project/format`。前端章节面板增加画幅与分辨率选择，切换后 `ensure-prompts(force=true)` 强制重编译当集提示词。
- `check_seedance.py` 增第七项：缺格式行/画风行、比例/分辨率与项目配置不符（FAIL），比例在格式行外重复、格式行时长与段头不符（WARN）；参考图声明与字数改为按段核对（修复多段稿只查首段的老口子）。
- `build_seedance._adapt_seedance20()` 同步输出格式行 + 画风行；`drama_core` 画幅优先读 `studio_config.format`，旧项目回落 `drama_meta.ratio`。
- 重编 `projects/2/prompts/ep-001.seedance.md`：五段首两行齐备，`check_seedance.py --ratio 16:9 --resolution 720p` 跑出 0 FAIL 0 WARN。

## [2026-11-21]

### P0 调用层收口：幂等键覆盖精修/分镜 + 尝试预算 + 未结账

- `llm_cache.entry_key` 键加 `base_url`（换供应商网关后同名模型不互相回放）并新增
  `explicit` 调用方开关：`True`=校验型调用点显式缓存（无视白名单），`False`=重 roll
  永不缓存，缺省仍按 `llm_cache_stages` 白名单。`chat_structured` 改为逐候选算键：
  后备模型产出的结果落**自己的键**（不再串到主模型键下），候选序首个命中即零供应商
  请求回放。
- 剧本精修首步（`script_refine` stage）与分镜生成（`storyboard` stage）接确定性缓存
  （幂等键 stage|inputsHash）：同底稿同意见 / 同剧本同上下文的重入（崩溃恢复、断点
  重跑）直接复用上次**校验通过**的结果。精修成功后底稿变更 → 键随输入演进；分镜
  产物已在（`storyboard_done`）说明是主动重 roll → `explicit=False` 绕开。缓存落盘
  在全部校验门之后：未过校验的稿子永不回放，重试天然拿到全新一版。流式路径本身
  不接缓存——创意结果的确定性复用在 handler 层做（校验权在那里）。
- 新增单候选尝试预算 `_AttemptBudget`（`NOVEL2DRAMA_MAX_ATTEMPTS`，默认 12，钳
  1..48）：按「发往供应商的 HTTP 请求」计数，解析重出与严格降级在升级前看余额，
  耗尽立即收口抛最后的错误——堵死「解析重试 × 严格降级 × HTTP 重试」的乘积风暴
  （配置拉满时单候选 25+ 次请求）。每个候选各持一张新预算，后备链恢复力不变。
- 未结账入预算（纪律 1 的缺失半边）：流式被丢弃尝试（瞬态重试/降级重试）已收到的
  usage 吸进 `unsettled_prompt_tokens` / `unsettled_completion_tokens`，成功、失败、
  取消三路都落台账；`estimate_cost` 合并计价；`task_tracker.run_spend` 新增
  `unsettled_est_cny` 桶（error/cancelled 按已知用量估算，不猜单价之外的数）；
  `_deny_over_budget` 口径改为 settled + running_est + unsettled_est——中断的任务
  不再从预算里凭空消失。
- `tests/conftest.py` 新增 autouse 隔离：LLM 缓存每测试指向独立 tmp 目录并前后清空
  （handler 侧缓存是跨进程落盘状态，不隔离会让下一次运行直接回放上一次的产物、
  模型调用桩不再被触发）。
- 验证：全量 1958 passed / 2 skipped；5 个失败均为既有存量红项（资产块年龄 1、
  Seedance 模板 3、Seedance 门 1），与本改造无关。

### 资产不再阻断出分镜（分镜只绑资产编号）

- 删除 `/api/drama/storyboard[/stream]` 前置的 `check_episode_assets` FAIL 409：资产提示词缺块、
  基线/模板占位、A0~A11 FAIL 都不再拦住出分镜。
- 出分镜 handler 里的 `asset_list_gate` 不再回 409：清单非空仍自动补一次锁定，清单为空/未锁定
  直接放行（资产图与图号随后补齐）。
- `_storyboard_external_context`（导出提示词 / 导入外部结果共用）改为附注式：
  `check_episode_assets` 的条目以 `asset_warnings` 随 payload 回传，只提示不阻断。
- 文档同步：`skills/drama-storyboard/SKILL.md` 输入契约把「资产锁」降为软输入；
  `references/asset-state-ledger.md` 补「提示词未就绪不阻断」。

## [2026-11-20]

### 废除审核稿双轨，统一单链剧本 → 分镜

- 删除 `approved-scripts` 读取、写入与 `approved_script_path()`：正式剧本唯一落点
  `.studio/script-drafts/ep-NNN.md`，逐镜稿唯一落点 `scripts/ep-NNN.md`；
  分镜生成改为读正式剧本，成功后不再删除正式剧本、也不再写 approved 镜像。
- 删除 `/api/workflow/approve` / `/api/workflow/reopen` 与审批门；生产入口不再要求
  `production_ready`，只保留同集运行互斥。工作流状态机改为 0–4 单链，状态字符串
  `script_review` → `script_draft`，旧值保留只读兼容。
- 剧本保存、重新生成、精修、版本恢复都会级联归档该集旧 `scripts` / `model` / `lock` /
  `prompts` 到 `.studio/archive/ep-NNN/<时间戳>/`；`StoryboardView` 随即归零，
  `生成本集分镜` 重新可用。此前只清模型不归档逐镜稿，是“重新生成剧本后仍显示旧 21 镜”的根因。
- `clear_all_episode_products` 增加逐镜稿清理计数；`script/draft/save` 的内容变化判定
  与 `script/restore-version` 的 draft 恢复都触发同一条级联。
- 诊断码 `script.review.*` → `script.draft.*`；旧函数名 `script_review_text_diagnostics` /
  `approved_script_plan_issues` / `reconcile_approved_script_dialogues` 同步改为
  `script_draft_text_diagnostics` / `draft_script_plan_issues` / `reconcile_draft_dialogues`。
- 前端用户文案与类型统一为“正式剧本 / 逐镜稿 / 分镜模型 / 提示词”；分镜 tab 增加
  “重新生成分镜（覆盖逐镜稿）”恢复入口。
- 验证：后端 1875 passed / 2 skipped（另有 5 个与本改造无关的存量红项：资产块年龄断言 1 条、
  Seedance 失败过滤 1 条、参考图装配 3 条，见文末）；前端 733 passed；`pnpm build` 通过。

### 转剧本九项改造落地（确认点 / 审计 / 增量编译 / 平台无关载荷）

背景：九项改造的问题集中在
「判据只在产物上炸、改一镜要整集重来、过程不可审」。九项全部落地，纪律不变：只增不改、
判据一律代码确定性计算、轻门禁只 WARN、语法常量从既有模块转引。
（本批次尚未升号：`release.py --bump` 要求全绿，当前仍被存量红项挡住，见文末。）

#### ① 定稿 → 逐镜之间的分场确认点 + 分场轻门禁

- 新增 `scripts/scene_gate.py`：解析定稿（`script-drafts/` 优先、逐镜稿兜底）→ 场次清单；
  FAIL 五条（无场景头 / 缺地点 / 空场 / 钩子后还有内容 / 集号不符），WARN 五条（缺时段、
  缺内外、相邻同场可并、哑场、看不到转折迹象）。`scene_plan_hash` 只覆盖
  场序/地点/时段/内外/动作数/台词数——改台词不动指纹，改地点或加减场次必动。
- `studio_server.py`：新增只读 `GET /api/drama/storyboard/scenes`（与门禁同一份清单同一指纹）；
  出分镜 handler 在**资产门之后、写逐镜稿之前**加分场门：结构 FAIL → 422，无指纹/指纹不符 → 409，
  payload 统一带 `stage:"scene_confirm"`；拦截时 `studio_workflow.finish(cancelled=True)`，
  否则 `begin` 留下的 running 锁会把这一集永久挡住。
- `drama.py scenes --project … --episode …`：CLI 侧同一入口，SKILL.md 阶段 3 第一步。
- 前端：`client.ts` 新增 `StoryboardScene` / `SceneGateReport` / `getStoryboardScenes`，
  出分镜请求支持 `scene_plan_hash`；新增 `SceneConfirmDialog.tsx`（只摆事实：场次/地点/时段/内外/
  动作数/台词数 + FAIL/WARN，FAIL 在就锁住确认按钮）；`NovelFlowPage` 在分场拦下时
  **回滚成「还没出」而不是落一张失败卡**，确认后带指纹重发，连出队列可续。

#### ② 规划 Trace / ③ 断点 A/B / ④ 台词处方 / ⑤ 双向审计 / ⑥ extractor 判据

- `episode_plan.py`：规划阶段的切分理由与断点指标随计划一起产出（Trace 属展示层，不进契约）。
- 页面切分方案面板接 `generatePlanAlternatives` / `selectPlanAlternative`：**生成不等于切换**，
  切换会作废已写正稿时必须提示重新确认集数。
- `check_dialogue.py` + `references/dialogue-prescription.md`：台词逐条处方（保留哪句、删哪句、
  改哪个字），判据在代码里算。
- `adaptation_audit.py`：保留率 + 膨胀率双向审计（改少与改多都要能看见）。
- `asset_extract.py`：火宝 extractor 的判据移植（只借判据，不搬其黑箱改写路线）。

#### ⑦ 镜级增量编译（本次新增）

- 新增 `scripts/compile_manifest.py`：每镜输入（整份契约判断位 + 剧本事实位 + 台词 + 解析出的图号）
  算 sha256，每段再记主体表、首现集合、**本段实际用到**的那几栏资产正文摘要，
  台账落 `.studio/compile_manifest.json`。
- `drama.py apply --changed-only`：差分后只重编指纹变了的段，其余段沿用上次产物字节
  （先校验那段确实等于台账哈希才敢沿用）；门禁照旧全量跑。默认关闭，不传即与升级前逐字节相同。
- 报告分三类：`重编`（本段的镜真变了，理由点名到「镜 5：contract.start」）、`复用`、
  `级联`（自己没改、被上游首现集合/主体表/资产正文顶掉）。指纹判「没变」而字节有变时
  采用新字节并记 `compile.fingerprint_gap`，绝不静默复用。
- 边界写清楚：本仓 `<Subject N>` / `Image N` **按段重新编号**，所以图号顺延不传导到下游段；
  真正向下游传导的只有首现集合（全锁↔短锁）。

#### ⑧ 症状索引 / ⑨ 平台无关载荷

- `docs/gate-symptom-index.md`：规则码 / 症状 / 怎么改 / 文档锚点 / 反例，给缺 `hint` 的检查器补 `hint`，不新增门。
- `export_payload.py`：`drama.py payload` 导出「剥壳 .txt + 图槽表 + 清单 JSON」，与剪映链路并列，不替代。

验证：`pytest tests` 1905 passed / 5 failed（存量红项见下）/ 2 skipped；新增
`tests/test_compile_manifest.py`（14 项，含 golden 逐字节、单镜改动只重编一段、级联与指纹缺口）
与 `tests/test_scene_gate.py`（15 项）；前端 `tsc -b` ✓、`vitest run` 24 文件 732 项 ✓。
存量红项（本次未动、与九项无关）：`test_build_seedance.py` 3 项、`test_seedance_gate.py` 1 项、
`test_asset_blocks.py` 1 项；`release.py --check` 另被 `check_consistency` / `verify_all` /
`package_skill` 的存量死链挡住，因此版本号留待 `--bump` 收尾。

### 推理过程组件对齐官方 shadcn AI Elements（Trace 重建 + open ?? running）

背景：`ai-elements/reasoning.tsx` 抄自官方已淘汰的 AI SDK Elements legacy 版；开合状态机放错层
（组件内 ref 定时器 + 画布父级约 60 行平行实现，两套已漂移）；reasoning 计时在客户端
`Date.now()` 记了两次，违背官方「服务端测量、随消息元数据下发」口径；`ui/trace.tsx` 手抄版
偏离官方 radix-rhea 源（裸 neutral 色值、丢 focus-visible 焦点环、伪「官方 keepMounted」注释）。
官方 radix 迁移配方见 ui.shadcn.com/docs/ai-elements/radix/reasoning.md（Migrating from AI SDK
Elements 一节）。

#### R1 · Trace 原语对齐官方 radix-rhea

- `ui/trace.tsx` 按官方源重写：语义色（`text-muted-foreground` / `text-destructive`）替代裸色阶；
  span 化 `TraceLine`（`w-fit max-w-full min-w-0`）+ `focus-visible:ring-3` 焦点环；running 态微光
  由 `data-[status=running]:*:data-[slot=trace-title]:shimmer` CSS 工具类承担，`shimmer.tsx`
  （motion/react 版）删除；触发器改官方 ChevronRight 90° 旋转；折叠内容接官方高度动画。
- `index.css` 补 `@utility shimmer / shimmer-none`、`@keyframes shimmer` 与 accordion
  down/up keyframes（此前 `animate-accordion-*` 类在主题里无定义，Accordion 动画一直空转）。
- `TraceCollapsibleContent` 保留 `forceMount` 通路（常挂时补 `data-[state=closed]:hidden`）：
  收起态与 SSR 首屏思考流仍在 DOM，画布归属测试断言不依赖挂载状态。

#### R2 · reasoning.tsx 按官方迁移配方重建（导出名与 props 不变）

- 开合改为官方 `open ?? running` 语义：用户没碰过就跟随流式（思考时展开、结束即收起），
  一旦点过即归用户（`??` 短路）；删除 `isControlled` 旁路、`hasAutoClosed`、`closeTimerRef`
  全套命令式机关与 1 秒延迟收起。
- Trigger：`status="running"` + LoaderCircle/CircleCheck 取代 BrainIcon+Shimmer；文案
  「正在思考 / 思考完成 / 思考完成 · Ns」。

#### R3 · chain-of-thought.tsx 改为官方 pattern 组合；画布状态机拆除

- 摘要行 = TraceCollapsible（`running / status / title / description / duration / action`），
  步骤 = TraceLine（官方 `running | error | undefined`，删除自创的 `"complete"`/`"pending"` 枚举）；
  无可展开内容时按官方口径返回裸行、不给徒劳触发器。
- `ChapterScriptLiveCanvas` 删除父级开合状态机（5 个 state/ref + 3 个 effect）；耗时改走
  `streamRequest.elapsedMs`（服务端口径），两处客户端计时删除；开合交给组件内
  `open ?? running`，用户操作优先由声明式短路保证。
- `LiveThinkingLog` 改 `Array.from` 码点切块（emoji/生僻字代理对不再被 60 字符窗口劈开）、
  `space-y` → `gap`；ScriptRefinePanel 去掉失效的 `mb-0`。

验证：`tsc -b` ✓；`pnpm test` 707/707 ✓；`pnpm build`（contracts/style/vite）✓。

## [2026-11-19]

### Seedance 2.0 档切换官方中文协议；新增交付级机检（永不反拦编译）

背景：2.0/2.5 共用的英文时间段适配稿（`Shot N [mm:ss-mm:ss]` 时间段、自然引号台词、
`Sound:`/`Music:` 字段行）与 Seedance 2.0 官方协议（火山引擎《Doubao Seedance 2.0 系列提示词
指南》：全中文符号体系、台词 `{}`、音效 `<>`、配乐 `（）`、`@图片N` 参考图声明、时间层用镜头
顺序不写秒数、中文 ≤500 字 / 英文 ≤1000 词）存在协议级偏差，且没有交付级机检。协议口径与
业界两仓（zenstory-ai/drama-skills、eternityspring/shuohao-skills：H3/Seedance 分别出协议、
资产层不分模型）交叉印证。资产层本轮不动；2.5 档行为逐字冻结。

#### R1 · 2.0 档官方中文协议适配稿

- `build_seedance.adapt()` 按 `video_model` 分两条渲染路径：`seedance20` 产出官方中文协议稿
  （头部中文用法块 / `### 参考图` 段 `@图片N = 中文名（defs 描述原文）` / `镜头N：` 顺序分段
  无时间码 / 台词 `{}` / 音效 `<>` / 配乐 `（）` / 段尾 `【约束】` 段；协议标记中文化、镜头
  内容正文保留 H3 原文语言，不翻译不改写）；`seedance25` 输出与既有自检断言逐字一致。
- 2.0 档禁渲染元素清单：`<d>` / `<Subject` / `<Picture` / `(S1)` 式说话人标记 / `@ImageN` /
  `At MM:SS.mmm` 切点 / `Shot N [mm:ss-mm:ss]` 时间段 / `Total duration` / `Aspect ratio` 行
  （时长与画幅比例只出现在头部用法块）。
- `adapt()` 新增第 5 个可选参数 `names`（图号 → 中文名）；本轮调用方一律不传，走 H3 defs
  内嵌名退化路径；2.5 档忽略该参数。

#### R2 · 交付级对账机检（check_seedance）

- 新增 `scripts/check_seedance.py`：`seedance_issues(text, dialogues, video_model)` 纯函数 +
  CLI + `--self-test`（与 `check_h3` 同规格，不读盘）。2.0 档六项：H3 标记残留 FAIL、台词
  逐字对账 FAIL、引用未声明图号 FAIL、`【` 字幕风险 WARN、字数双口径 WARN（中文 >500 字 /
  英文 >1000 词分别计数）、缺约束段或无字幕约束 WARN；非 2.0 档降级为 H3 残留 WARN。
  非法输入（空文本 / 未知模型档）返回空 issues 而非抛异常。

#### R3 · 编译与段级 API 接线

- `compile_model` 在 seedance20 档落盘后执行机检：issues 追加进 diags（来源标签
  `seedance.check`），**不改变 ok 判定与 H3 产物**——H3 是唯一真源，Seedance 稿是衍生交付物，
  「生成动作永不挡人」；机检异常降级为 WARN，编译继续。
- 编译 lock 新增 `seedance_gate` 键（`{"FAIL": N, "WARN": N}` 计数，仅 seedance20 档写入）；
  该键不参与 `lock_status` 的 stale 判定（既有语义不动）。
- 段级接口 payload 新增 `seedance_issues` 字段（该段机检消息列表，level 拼在消息文本前缀；
  非 2.0 档为空列表）。

#### R4 · 文档与前端文案

- 新增 `docs/seedance-protocol.md`：H3↔Seedance 2.0 协议七维对照表（语言 / 时间表达 / 参考图 /
  台词 / 音效配乐 / 结构 / 字数）、适配稿字面结构与 2.0 档禁渲染元素清单、机检六项判据与
  语义说明。
- 出片设置弹窗常驻说明更新为分档表述（2.0 官方中文协议稿 / 2.5 英文稿，镜头内容保留原文）；
  `H3SegmentPayload` 类型注释更新并新增可选字段 `seedance_issues`。

### 场景九宫格降级为可选工具（母版-only 合法）

依据 forest-laoli-h3 v2.1.1 `asset-layer.md` §2.2 真机结论：多视角拼图投喂导致 H28 尺度膨胀，
H3 只投母版一张、换景别靠正文机位词。批量链路不再要求/生成九宫格；场景块显式声明九宫格段
时才按 9 格契约必交。母版必出、H3 投喂纪律（九宫格不投 H3）、模板契约行全部不动。

#### R1 · 批量提取：场景批字段收缩

- `asset_prompt.py` `_SCENE_FIELDS` 收缩为 `master_prompt` + `space`（不再含 grid/lock_ref/focal）；
  `_batch_system_prompt` 场景批删除「grid 恰好 9 条、focal 固定 50mm」「lock_ref on/off」两条硬性
  要求并重编号；`_render_scene` 只渲染母版成品块 + H3 空间句，不落九宫格小节与契约行——
  grid/lock_ref/focal 缺失不再计 failed（缺 master/space 仍保持占位并计 failed，既有语义不变）。
- `tests/test_asset_prompt.py` 九宫格相关断言同步改为新形态。

#### R2 · 交付机检：母版-only 合法

- `check_delivery.py` 场景分支删除「资产契约 v2 的场景块没有九宫格段 → FAIL」——无九宫格段的
  场景块只走画幅/无人/母版成品小节/年代锚/白底检查，九宫格零报告。
- 块内显式写了九宫格段时既有判定全保留（8 字段 WARN、新稿缺 9 格 FAIL、lock_ref/焦段 WARN），
  FAIL/WARN 措辞统一改为「块内声明了九宫格，就必须完整」语义；文件内 self-test 九宫格用例
  重写为两态（无九宫格段→零九宫格报告；有九宫格段缺 9 格且 wiring_v2→FAIL）。

#### R3 · 模板与骨架：可选措辞

- `ledger.py` `SCENES_TMPL` 九宫格段首新增可选声明行，「怎么用」第 3/5 条改为可选口径；
  示例段与 `九宫格契约：v2`/`全图共 9 格` 契约行逐字保留（既有 self-test 断言不破坏）。
- `asset_list.py` `_skeleton` 返回字符串逐字不变，仅 docstring 改为 v2 可选口径。

#### R4 · 批量补齐：场景只补 master+space

- `studio_server.py` `generate_asset_prompt` 在 kind=scene 且 `target_field="all"` 时不再索要与落盘
  `prompt_board`（九宫格成品）；预览 todo 计算同判据（场景缺 master 或 space 才入 todo）。
  单条显式 `target_field="prompt_board"` 按需生成保留。

#### 文档同步（R5）

- `references/asset-prompts.md` §三 开头新增决策注记、「两类图都要出」改可选口径、§七 交付清单
  三行同步。

## [2026-11-18]

### 停止生成不再卡「生成中」；出片模型进入编译锁身份

用户口径：同类缺陷一次收干净、立不变量，不逐点打补丁。

#### 停止生成：运行标记的唯一归属是 reducer

- 根因：`attemptWriteEpisode` / `runOneStoryboard` 停止时先推进 `runIdRef` 再 abort，
  fetch 的 reject 落到 catch 时 `alive()` 已为假，done / failed / reset 三种落账全被跳过，
  `scriptStatus[ep]` 永久停在 `running`；而「停止生成」按钮、`streamingActive` 与画布
  判据全读它，整块卡死。
- `novelFlow.ts` 新增 `releaseRunningEpisodes(state)`：只删 running、保留 done/failed，
  无 running 时保持同引用；在 `cancelled` / `finished` / `failed` / `job_cancelled` /
  `job_interrupted` 五个链级终态统一调用。`cancelled` 另收回旧报错（`NO_FAILURE`）。
- `NovelFlowPage.tsx` 新增 `releaseEpisodeFlag(kind, ep)`：读 `flowRef.current` 对应 map，
  只在仍是 running 时 dispatch `episode_reset` / `storyboard_reset`，并在两条请求链的
  `finally` 调用——换代早退（runId 已变）也能收回。
- `stopSingleChapter` / `stopStoryboardBatch` 删掉 find-first 单集 reset 与多余的
  `finished`（它会把 phase 从 cancelled 拨回 awaiting_confirm），改为流计数硬归零。
- `ChapterTablePanel.tsx` 画布判据收敛为 `showsCanvas(mode, isRunning, hasResult)`；
  `forceCanvasEp` 退化为纯「用户主动查看推演」，删掉三个自动打开 effect 与
  Tabs `onValueChange` 写入。
- 新增 8 项回归（`novelFlow.test.ts` 5、`chapterTablePanel.test.tsx` 3）。

#### 出片模型：编译输入的身份，不是源文件账

- 现象「选了 Seedance 提示词还是英文」不是遗漏：`video_model` 只派生段长 / 镜数 /
  排段教学（`video_model.py` 的 `SegmentRule`），提示词正文永远是 H3/ComfyUI 英文协议
  （`prompt_rules.SLOT_RULES` 明确「全英文」、`shot_contract.render_shot_line` 是唯一
  镜行渲染处；早期评估曾把「Seedance 第二套协议编译器」列为不值得做）。
- 真缺陷：`drama_core.input_hashes` 不含 `video_model`，切档后旧产物仍判 `ok`，
  界面继续显示「已编译」，用户看到的是切档前按旧段长排的产物，段长不合规只能到
  出片前拦截才暴露。
- 修复：`compile_model` 把 `video_model` 写进 `model/ep-NNN.lock.json`；`lock_status`
  只在锁**记过**该字段且与当前不一致时判 `stale`（说明带两档 label）。存量锁没有该
  字段一律不追认，不制造一次集体 stale（用户选定口径）。该字段刻意不进 `input_hashes`：
  那份哈希回答的是「源文件改没改」。
- 前端：设置弹窗出片模型下方常驻说明「视频提示词固定按 H3 协议编译（英文正文）；
  出片模型只决定段长与镜数，不改提示词语言」；提示词徽章 `title` 显示后端
  `prompts_note`（stale 原因可查）。切档后的状态重判走既有免费预检 effect，
  不新增第二条读盘路径。
- 新增 `tests/test_prompt_lock_video_model.py`（5 项）：锁记录模型、切档变 stale、
  存量锁不追认、脏值先归一、模型不进 `input_hashes`。

验证：`pytest` 1763 passed / 2 skipped；`vitest` 751 passed（26 files）；`tsc -b` 干净；
`oxlint` 0 error（69 warning）；`pnpm build` 成功；8088 重启后 `GET /` 200、
`GET /api/storyboard/prompts-status?ep=1` 对存量锁仍 `ok`；`clean_workspace.py` 干净。

### 资产变更影响面 + 分镜失效标记；锁字段改义为 referenced_eps

对齐可灵元素库 / 小云雀的返工口径：资产与集解耦、资产内容不可变、变更先告知影响面、
不靠「重抽覆盖已锁资产」。一章一条工作流下，四标签页只服务当前章。

#### P2 · 资产变更影响面

- `asset_list.py` 新增：「引用锚点」`referenced_eps` / `mark_referenced` / `unmark_referenced`；
  「分镜失效」`ep_signature` / `change_impact` / `mark_stale` / `clear_stale` / `stale_view`。
  标记落 `.studio/storyboard-stale.json`（`{version, eps:{集:{shots,reason,asset_revision,marked_at}}}`）。
- 判据只看**本集可见字段**（图号/名称/描述/别名/用途）的指纹：同一 core 只追加出场集
  的幂等合并不会造出假变更；没有分镜的集不产生影响面。
- `POST /api/assets/list/extract`（单集，含 force）与 `POST /api/assets/list/update` 的响应
  在影响面成立时带 `impact: {has_storyboard, shots, stale, asset_revision, reason}`。
- `apply_shot_plan` 分镜落盘成功后自动 `mark_referenced` + `clear_stale`：出分镜即视为
  下游引用，重出即清失效（顺序固定为先 mark 再 clear，避免自己把自己标失效）。
- 新增 `GET /api/storyboard/stale`：键为集号，只回磁盘上仍有 `model/ep-NNN.json` 的集。
- 前端：`AssetListResponse.impact` 类型；资产动作收尾在影响面成立时提示
  「本集已有 N 个镜头需重新出分镜」；分镜 tab 顶部常驻提示条 + 「重出分镜」按钮。
- 新增 `tests/test_storyboard_stale.py`（10 项）：幂等合并不算变更、无分镜不落标记、
  落标记/清标记/名单过滤、旧字段兼容读与迁移写。

#### P3 · `locked_eps` 改义为 `referenced_eps`

- 语义：不是「本集禁止再提取」，而是「这一集的资产已被下游引用」（迁移时本就是
  「已有分镜的集号」）。读盘新字段优先、缺省回退旧字段 `locked_eps`，旧文件不改一字
  也能读；任何一次 `save_list` 后磁盘迁移成 `referenced_eps`（属预期，不是回归）。
- `asset_gate.asset_list_gate`、`studio_server` 的 GET / SSE / 降级视图 / lock / unlock
  全部改走 `asset_list.referenced_eps` / `is_referenced` / 直接写新字段；接口响应仍叫
  `locked`，不改前端契约。
- 删除工具栏跨集「资产提取（N）」批量入口（`handleAssetExtractMany` / `runAssetExtractMany`
  / `pendingExtractEps` / `unextractedEps` / `setExtractOpen`）：一章一条工作流里，提取
  只发生在当前章的四标签页。后端多集 `eps` 契约（C-ASSET-MULTI@1）与其回归测试保留。
- 验证：`pytest tests` 全绿（含新增 10 项）；`tsc -b` / `novelFlow.test.ts` 334 项 /
  `oxlint`（0 error）/ `pnpm build`（含 contracts:check 与色板令牌检查）通过；
  实测 `GET /api/assets/list?ep=1` 仍 `locked:true`（旧字段可读）、
  `GET /api/storyboard/stale` 返回 `stale:{}`、`{"ep":2}` 仍是 409「还没有剧本」。

### 单章「重新提取资产」不再被多集门禁拦成 409

现象：`POST /api/assets/list/extract` 打 409 `有 1 集不能提取：第 1 集：资产清单已锁定`，
但界面是「一章一条工作流」，四个标签页（原著 / 剧本 / 资产 / 分镜）都只作用于当前章。

- 根因是**路径残留而非数据问题**：`ChapterTablePanel` 的「重新提取」经
  `onStartAssetExtract` 调的是多集方法 `runAssetExtractMany([ep], force)`，请求体发成
  `{"eps":[1]}`，于是落进 `_asset_extract_gate_many`；单集分支 `{"ep":1}` 本来就不做锁定
  校验，两条路径对同一动作给出相反结论。
- 语义口径：`locked_eps` 的真实来源是「已有分镜的集号」（`asset_list.py` 迁移逻辑），
  它表达的是**下游已引用**，不是「本集内容禁止再抽取」；而 `merge_extracted` 对同 core
  的实体只追加出场集、不改 `name/code/description/first_ep`，重复提取本身幂等，不存在
  覆盖已锁内容的路径。
- 前端新增 `runAssetExtractOne(ep, force)`：单章资产动作走单集接口 `streamAssetExtract`，
  单集返回体字段与多集里每集结果同源，直接 `applyAssetList` 落视图；`client.ts` 的
  `streamAssetExtract` 补 `force`（服务端两条分支都读 `body.force`，此前前端没发，
  导致单集路径没有「显式重跑」语义）。
- 批量工具栏（`资产提取（N）`，多集 `eps`）保持原门禁不动：批量覆盖锁定集仍需先解锁。
- 验证：`tsc -b` 通过；`novelFlow.test.ts` 334 项通过（新增「force 请求体仍只有 ep、
  不带 eps」断言）；实测 `ep:2` 返回「第 2 集还没有剧本」而非批量包装的锁定报错。

## [2026-11-12]

### 生成期硬阻断下线（用户选定「只删生成期硬阻断」）

现场：`/api/drama/initialize/stream` 报 `JSON 解析自愈失败: Expecting ':' delimiter:
line 89 column 23`，「这一轮没跑完」。查 `projects/2/.studio/script-drafts/ep-002.failed.json`：
星火 `spark-x2.6` 把 10 处 `"function": "…"` 写成 `"function: "…"`（键名漏闭合引号），
严格 `json_schema` 只是请求参数、网关并不做约束解码；旧自愈链只认围栏 / 尾逗号 /
全角引号 / 补括号 → 抛 `ValueError` → SSE `error` → 结构诊断、自动修复、完整性续写、
出处台账、落稿五步全被跳过。11-11 还有同类：出处台账被长度截断，而截断恢复底线
只认 `scenes`，`source_map` 必然恢复失败，同样判死整轮。

- `scripts/siliconflow_client.py`：
  - 新增键名缺闭合引号的**确定性恢复**（只补引号、不动值、修完必须 `json.loads`
    + 结构底线），真实失败稿已能还原成 7 场 / 24 个 `function` 值。
  - 截断恢复底线放宽为「非空对象 + 至少一个非空列表字段」，台账 / 分集不再被
    `scenes` 卡死；剧本正文的 `scenes` 空壳门仍独立保留。
  - 解析失败改抛 `StructuredOutputParseError(ValueError)`，文案逐字不变；新增
    `_call_with_parse_retry`：默认 2 次（共 3 次尝试）有界重出，环境变量
    `NOVEL2DRAMA_PARSE_RETRIES` 可调（0 关闭）。**只重试解析类错误**，
    402 / 401 / 取消 / 拒答 / 推理吃满预算导致正文为空一律原样抛；`on_retry`
    通知上层清缓冲与播报，回调自身异常不打断重试；最终失败带 `auto_retries`。
- `scripts/studio_server.py`：写剧本、精修、分镜、分集任务、资产提取、多集清单
  六处流式调用统一接 `on_retry`——清掉增量预览缓冲、推 `model_retry` 进度，
  **不结束 SSE、不发 error**；最终仍失败才保留 `ep-*.failed.json`（新增
  `diagnostics.auto_retries`）与旧稿，响应带 `auto_retries`。
- 前端 `novelFlow.ts`：JSON 失败提示改成「系统已经自动重出过几版」，
  `humanProgress` 透传 `model_retry` 人话，不再让用户以为点一次重试是第一次尝试。
- **保留**（用户选定 A）：落稿前的结构 / 完整性 / 出处门，不把空壳稿或半截稿
  冒充「写完了」；过程中不打断模型生成，最终仍给明确原因与可恢复草稿。
- 验收：`pytest 1254 passed`、前端 `vitest 684 passed`、`pnpm run build`
  （含 `tsc -b` / contracts:check / style:check）通过；`studio_server.py --self-test`、
  `siliconflow_client.py --self-test` 通过；`check_consistency.py` FAIL 0 / WARN 1
  （既有多前缀并存提示）。新增 10 项 Python + 1 项前端回归。
- 生效方式：后端是常驻进程，需重启 studio 服务后新逻辑才起作用。

#### 同日追加 · 分集卡校验只修 1 轮就把技术错误甩给用户

用户第二轮反馈「正常 skill 跑应该把错误返回给大模型，而不是返回错误跟我说，这一轮没跑完」：
`/api/episode-plan/jobs` 报「分集规划硬校验失败（已自动修正 1 轮）：至少要有 2 个被拒绝
的候选断点…」。查 `projects/2/.studio/episode-plan-jobs/2834df2c…`：修 1 轮后第二版
冒出新的边界审查错误，代码就直接 `raise ValueError` → `job_failed`。错误里还夹着
「分集计划尚未完成自动校验」——那是 `plan.status` 的代码侧派生状态，模型只交
`boundaries`，根本改不了它，回喂只是误导。

- `_run_episode_plan_job` 把 1 轮改成**有界多轮 self-repair**：默认 3 轮
  （`NOVEL2DRAMA_PLAN_REPAIR_ROUNDS` 可调），每轮把**最新**校验错误回喂模型；
  连续两轮错误完全相同即停，不无限烧钱；集数配额重排并入循环且整个任务只做一次。
- 回喂前过滤模型改不了的派生错误；只剩这类错误时直接收口，不做无意义重出。
- 修复轮进度改成人话「正在自动修正第 N 轮，这一轮不会中断」，逐条技术错误
  移到事件的 `issues` 字段（供折叠/排查），不再当面向用户的进度文案。
- 前端 `novelFlow.ts`：`repairing` 进度透传人话；新增分集卡校验失败的兜底 hint
  （给下一步动作，不显示「候选断点」等技术原文）。
- 保留底线：修到上限仍不通过才 `job_failed`，且**不落未通过校验的计划覆盖旧数据**；
  失败文案带实际修正轮数。
- 验收：`pytest 1256 passed`、前端 `vitest 686 passed`、`pnpm run build` 通过；
  `studio_server.py --self-test`、`check_consistency.py` FAIL 0 / WARN 1。
  新增 2 项 Python + 2 项前端回归；旧「1 轮」契约用例改为显式注入 1 轮。
- 已重启工作台服务（当时无活跃任务），`/api/pipeline/runs` 200。

#### 同日追加 · 出处台账「修 2 轮仍失败」把 source_refs 技术错误甩给用户

第三张截图：`出处台账自动修正 2 轮后仍未通过出处校验`，下面摊开 4 行
`第 N 场第 M 个节拍的 source_refs 无法回指 source_map`，底部仍是「这一轮没跑完」。

查 `projects/2/.studio/script-drafts/ep-001.failed.json` 与当轮运行日志
`run-logs/ep-001/script_draft/20261111T233916Z-defbce8c.jsonl`，根因不是模型改不对：

- 净稿 4 场共 53 拍（18/13/11/11）；台账模型的**三次输出**（初版 + 2 轮修复）
  `scene_refs` 完全一致，都只覆盖前 17/10/11/11 拍，尾部 1+3=4 拍漏了条目。
- 两轮修复的 `prompt_tokens` 都是 16715，第二轮 `cached_tokens=16704`：
  模型看到的几乎是同一份提示，于是把整份台账原样重出。约 10k completion
  tokens / 160 秒全部空转，然后才把技术错误判给用户。
- 修复提示只说「第 N 拍的 `source_refs` 无法回指 `source_map`」，没说**缺的是
  一条 beat 条目**、也没给可照抄的 JSON；`annotation_repair_messages` 还只截前 5 条
  issue。模型把「无法回指」理解成 id 写错，自然改不动。
- 进度文案 `出处台账第 N 轮修正：<技术原文>` 直接把内部字段名当面向用户的播报。

按「确定性问题不烧模型、语义问题完整回喂」收口，落稿前的出处门**仍然保留**：

- `scripts/script_editorial.py` 新增 `normalize_editorial_refs(clean_draft, annotation)`：
  对着净稿真实场号/拍号补齐 `scene_refs`，缺条目补 1 起序号，缺回指按**本场已声明的
  出处范围**保守回填；顺带归整 characters / hook 的缺回指与非法 id。
  **只动索引**：不改 quote、不新增 `source_map` 条目、不动剧本正文一个字；
  `source_map` 本身没有合法 id 时原样返回交回模型，绝不凭空造 S1。
  每处改动都写进 `fixes` 供审核追溯。真实失败稿复算：4 errors → 0，0 次额外模型调用。
- 新增 `editorial_gaps(draft)`：把「第几场第几拍、补成什么」输出成结构化缺口行；
  `annotation_repair_messages` 现在带**全部** issue（`REPAIR_MAX_ISSUES=20`）、
  可照抄的逐拍 JSON 片段，并在模型原样重出时点破「上一版完全相同，必须真的改」。
- `studio_server.py::script_editorial_repair_rounds`：入口与每轮模型返回后都先做确定性
  归一并**重新诊断**（不沿用基于旧台账计算的 errors）；进度改成
  「出处台账有 N 处没对上，系统已自动补齐，剧本正文一个字没改」/
  「正在把清单交回模型改，这一轮不会中断」，技术原文只在 `issues`、
  `repair_history`、`failed.json` 与 `editorial_autofixes` 里；`auto_fixed` 带上回填数。
  质量门不拆：真修不好仍保留失败稿、不覆盖旧正稿。
- 前端 `novelFlow.ts`：新增出处台账失败的兜底 hint、`failureTitleOf()`
  （改成「剧本写完了，出处台账还没核对完」，不再笼统说「这一轮没跑完」）、
  `friendlyIssues()` 把同类技术错误合并成一行人话、`annotating` 进度透传人话；
  `NovelFlowPage.tsx` 表格行改显人话，原始校验信息收进「查看原始校验信息」折叠区。
- 验收：全量 `pytest 1265 passed`、`vitest 693 passed`、`pnpm run build`
  （含 `tsc -b` / contracts:check / style:check）、`studio_server.py --self-test`、
  `py_compile`、`check_consistency.py` FAIL 0 / WARN 1 全通过；
  新增 9 项 Python + 7 项前端回归，含失败稿形状的端点闭环（2 次模型调用直接落正稿）。
- 生效方式：后端常驻进程，改完需重启 studio 服务；**未**擅自重跑付费生成。

#### 同日追加 · 剧本写完了日志窗口还停在「模型正在思考」

用户截图：`✓ 写剧本 · 已写 4.5 千字` 行头已是完成态，展开的说明区却依次写着
「模型正在往下写 / 正在检查剧本有没有漏掉的原文 / **模型正在思考**」。

根因在前端，与后端生成无关：

- 后端 `_stream_event(self, "done", response)` 确实发了终态事件，但
  `reduceScriptEvent` 的 `done` 分支只追加一条 `kind: "text"` 的正文收尾句
  （「第一集剧本写好了」），它被合并进 `bodyText`、藏在**折叠的展开体**里；
  常显的运行说明区没有终态句。
- 出处台账阶段会再发一次 `model_request` 进度（「模型正在思考」），
  于是说明区最后一行永远是这句进行中状态。
- `composeNotesText` 溢出错位：说明超过 4 行时只保留**最早** 3 条 + 溢出汇总，
  就算补上终态句也会被挤掉。

改动（纯前端，后端无需重启）：

- `novelFlow.ts` 新增 `SCRIPT_DONE_NOTE = "已写完"`；`done` 分支先写一条
  `kind: "progress"` 的终态说明进常显说明区，正文收尾句仍放最后
  （既有 `last()` / phase 契约不变）。
- `streamSteps.ts`：
  - 溢出策略改为「最早 2 条 + 溢出汇总行 + **最新一条**」，隐藏条数语义不变，
    总行数仍 ≤ 4；最新状态不再被旧进度挤掉。
  - 新增 `settledNotes()`：完成行有终态句时，去掉「模型正在思考 / 正在检查…」
    这类过期进行中说明，并把终态句**挪到最后一行**（连写多集时 `done` 会来多次，
    整句去重会让「已写完」停在第一次出现的位置）。没有终态句的记录原样保留。
  - `StreamAction` 增加只读 `notes`（去重后原文），供 `streamStepRows` 按行状态重算。
- 顺带修复上一轮遗留缺口：`model_retry` / `repairing` / `annotating` 三个 stage
  在 `humanProgress` 里已有人话映射，却没进 `SCRIPT_PROGRESS_STAGES` 白名单，
  后端发的过程播报从未显示。现在放行，自愈 / 校验回喂 / 台账补齐过程可见。
- 验收：`vitest 703 passed`（新增 10 项，含一条 SSE 事件序列 → reducer → 步骤行 →
  SSR 渲染的端到端回归）、`pnpm run build` 通过；服务端已提供新 bundle
  `index-Crjt2z3h.js`，刷新页面即可生效。

## [2026-11-11]

### 六阶段编剧链重构（对齐 manju-laoli-skill 链路）

定位「剧本正文缩水 / 分集抖动」为链路退化而非模型变笨：同一本 2964 字原文被拆成
2/2/3 集，某集只覆盖 722 字原文、估计 15 秒却挂 90 秒目标，剧本只吃这一薄片 →
`projects/12/ep-002.md` 实测 414 字 / 2 场 / 62 字台词。

- 新增 `scripts/script_pipeline.py`：六阶段状态机、锁稿门、STALE 传播、分集卡 v2
  可选字段、定点补写任务、反捧杀词表；`upgrade_plan_v2()` 读侧虚拟升级，不改存量文件、
  不把 v1 伪装成 v2。
- 新增 `scripts/story_bible.py` / `roundtable.py` / `continuity_ledger.py`：全剧开发圣经、
  五席圆桌 + 用户决策门、事件 / 钩子 / 连续性三本账。
- 分集阶段：user 提示词接入九遍策划规则；plan 落盘 `contract_version` / `staged_issues` /
  可执行 `staged_repair`（建议集数 + 动作）。
- 剧本阶段：user 提示词接入契约逐项兑现清单、台词字数下限、情节点密度、过渡即戏点；
  追加「上一集出口 + 上集正文末段 + 未兑现钩子」上下文；引擎与导出共用同一构造口。
- 请求体显式写入 `max_tokens`（单批 8000，对齐预算铁律）；新增 `models.script` 独立剧本
  模型档与失败回落；`script_max_tokens` 进全局配置。
- `.analysis.json` 新增结构化 `contract_gaps`；每集落稿后自动登记三本账并生成圆桌审核记录。
- 生成前预检只播报「旧版分集卡 / 空台账 / 未核销圆桌意见」，不拦死存量项目。
- 新增 `GET/POST /api/script/pipeline` 与前端六阶段折叠面板；新增 11 项回归测试。
- 保留：B4 净稿 + editorial 双层、来源覆盖硬校验、八道门禁、golden 回归；远端 48 份
  规则库 / Seedance 锁 / 七段式投喂不搬进本地 H3 链路。

#### 同日修复 · 生成过程被一句环境音描写打断

用户截图反馈「不应该出现这种直接阻断模型生成」。根因不是模型失败：流式增量预览
`script_scene_preview()` 对半成品 JSON 调严格渲染器，模型把一句无说话人的环境音写成
`type=dialogue` 就抛 `ValueError("台词行必须有说话人")`，异常从 `on_script_delta`
冒泡，整个请求在模型还在写时被打断。

- 预览改为纯展示、永不抛异常；两处发射点外层再加 `try/except`，未来任何新增预览
  字段都不能重演「一句描写判死整集」。
- 诊断阶段把无说话人的 `dialogue` **原地改判 `action`**：原文一字不丢、不编造角色；
  正文渲染与 `script_completeness` 同步放行，仍保留「已给 speaker 但未登记」硬门。
- 六阶段辅助面板在接口不可用（后端旧进程 404）时静默隐藏，不弹红字、不显示假进度。
- 新增 `tests/test_script_preview_fault_tolerance.py`（7 项）与两条端到端流式回归，
  含「预览渲染器必抛异常也不能打断生成」反证；修订 R5-4 与 completeness 旧契约。

#### 同日修复 · 六阶段面板在存量项目上显示一排假「未开始」

实测 `projects/12` 已有 3 集正文，但 `script_pipeline_state.json` 从没写过（生产链路
只写正文，不写阶段状态），面板六格全是 `NOT_STARTED`，锁稿门也因此无路可走。

- 新增 `script_pipeline.reconcile_with_evidence()`：**读侧虚拟回填**，只把
  `NOT_STARTED` 且磁盘确有产物的阶段显示为 `IN_PROGRESS`；不写盘、不覆盖
  `LOCKED` / `STALE`、不进 `gate` / `upstream_ready` 判据。
- `script_pipeline_view()` 新增 `evidence` / `inferred_count` / `evidence_note` 与每阶段
  `evidence` / `inferred` / `authoritative_status`；正文证据覆盖三个落点（审核稿 /
  `approved-scripts` / 交付 `scripts/`）。
- 前端把推断格子明确标成「已有产物」并显示「还没走锁稿门；状态文件未被改写」，
  不冒充「已定稿」。
- 新增 5 项回归，含端到端「正稿交付 → 圆桌记录 + 三本账 + 面板证据」闭环。

#### 同日修复 · 失败提示把真实原因吞成一句「重试」

用户截图「这一轮没跑完 / 拆分集没成功，原文没有被改动」。查 `studio.err.log` 与
4 份 `episode-plan-jobs/*/state.json`，真实错误一致为
`API HTTP 402: account balance is insufficient`（模型账户余额不足），
既不是链路重构引入，也不是 JSON 解析问题。后端早已把原因写进 `job_failed`
事件的 `message`，是前端 `reduceFlow` 无条件返回固定兜底文案把它吞掉了，
用户只能对着「重试」反复白点。

- `novelFlow.ts` 新增 `planFailureAdvice()` / `failureRawOf()`：把 402 余额不足、
  401 密钥、429 限流、网络超时、JSON 格式等可诊断错误翻成「一句大白话 + 下一步动作」；
  认不出来的不编造提示。
- `FlowState` 新增 `errorHint`（人话原因）与 `errorDetail`（折叠区技术原文），
  **既有 `error` 逐字不变**（已有测试锁着「后端原始报错不得泄进面向用户字段」）。
  `NO_FAILURE` 保证重开一轮时三个字段一起清空，不残留上一轮的余额提示。
- 失败提示条显示可行动原因，原始报错收进「查看详细原因」折叠区；写剧本流的
  `error` 事件同样覆盖。
- 新增 9 项前端回归（余额/密钥/限流/网络/JSON、字段隔离、重置、写剧本流）。

验收：全量 `pytest` 1244 passed；前端 `vitest 683 passed`；`script_pipeline 36` /
`story_bible 44` / `roundtable 39` / `continuity_ledger 15` 自检全绿；
`check_consistency.py` FAIL 0 / WARN 1（既有多前缀并存提示）；`py_compile`
与 `pnpm run build`（含 `tsc -b` / contracts:check / style:check）通过。

## 4.3.0 — 2026-11-01

补齐媒体验收与成片终审闭环，接入音频段映射、浏览器媒体 Range 预览、重试指标与交付前哈希校验

## 4.2.0 — 2026-11-01

修正H3段号与段级镜头映射，分离静态首帧和段视频提示词，补齐段内源时间码与剪映/FCPXML段级素材复用。加入真实媒体QC、人工验收状态与渲染阻断门，并修复一章预算E2E夹具。

## 4.1.0 — 2026-10-31

- 补齐提示词最佳实践文档，明确 C1-C16 内容门、阈值和生成结果验收流程。
- 将首轮出图稳定性定义为可统计的首轮验收率，并要求记录提示词、模型、参考图和请求元数据。
- 补充发布版本与技能元数据的对账基线。
