# 改造方案：novel-to-short-drama → 单用户单场景「即梦」式 Web 工作台

日期：2026-11-21。范围：放弃"全自动 skill / 无头 Agent 驱动"使用场景，改造为单用户、单机自托管、人在环的可视化创作应用（对标即梦「短剧工作室」）。本方案基于代码实态调研与 2026 年技术栈核实，不受历史文档结论约束。

---

## 0. 结论先行

1. **只上两个外部件**：LiteLLM（LLM 网关）+ LangGraph 1.x（流水线运行时）。其余环节全部自持。
2. **手里已有 60% 的"即梦底座"**：八阶段流水线注册表、契约链、确定性门禁、Seedance 提示词协议、画风锁/角色锁。真正缺的是四样：网关、持久化运行时、官方视频 API、可视化。
3. **最大的成品质量杠杆不是框架，是换模型**：当前视频引擎是 SiliconFlow 上的 CogVideoX-5b（2023-2024 年代），Seedance 已出到 2.x（4K/30s/首尾帧/3D 白模），中间隔着两代。

## 1. 对标：即梦「短剧工作室」（2026-10 上线）能力拆解

| 即梦能力 | 本项目对应资产 | 差距 |
|---|---|---|
| Agent 理解故事、跨期管理角色形象并映射到分镜 | 资产库/角色卡/三视图/cast_lock/needs_card 纪律 | 数据层已具备；缺 UI（角色跨集对照墙）与运行时 |
| 3–5 关键帧 → AI 补全过渡帧（首尾帧链） | 六槽位契约已含 `end_frame` 选填槽、首帧锁纪律 | 需 Seedance 2.x 官方 API 的首尾帧输入 |
| 风格锁定 | 画风锁（02/03 文档 + 资产锁门禁） | 已具备 |
| Agent 调专业 Skill 链：脚本→分镜→视频→剪辑 | pipeline_spec 八阶段线性链 + 确定性编译 | 缺：人机中断/恢复原语、可视化 |

结论：本项目的数据与纪律层已经是"小云雀"形态；要补的是**执行层**（人在环工作流）与**表达层**（官方模型 API + 可视化）。

## 2. 代码实态（决定方案的四个事实）

1. **已经手搓了一个迷你 LLM 网关**：`scripts/siliconflow_client.py`（2883 行，纯 urllib）——OpenAI 兼容 wire、主→备模型链、尝试预算、SSE 流式 + JSON 修复、reasoning wire 适配、图像/TTS/视频端点；`llm_cache.py`（203 行）内容指纹缓存；`llm_cancellation.py`（286 行）进程内取消注册表。只支持 OpenAI 兼容格式，未接火山方舟原生 API。
2. **三套重叠的异步/任务系统，全部 daemon 线程 + 文件落盘，无 DB**：`pipeline_run.py`（1751 行，步骤状态机）、`episode_plan_jobs.py`（787 行，job 状态机 + SSE 事件 + 崩溃恢复）、`task_tracker.py`（960 行，台账 + 成本估算）。功能重叠、真源分散、重启即死。
3. **视频引擎落后两代**：真实出片只有 SiliconFlow `/video/submit`（当前 CogVideoX-5b）与本地 ComfyUI；`build_seedance.py`（451 行）只是"可粘贴提示词"适配器，不是 API 客户端。
4. **工程地基缺失**：无 requirements/pyproject、Python 3.8 语法无版本钉、前端无路由库（手写 URLSearchParams + popstate）、`client.ts` 2043 行 70 个手写方法、契约 schema 468 行手工维护。HTTP 层为 22,360 行单文件 `studio_server.py`。

值得保留的实态优点：`studio_contract.py`（653 行）"Python 读模型 → JSON Schema → TS 生成类型"契约链、`quality_score.py` C1-C16 规则门、`roundtable.py` 五席规则化审查（不调 LLM）、`producer.py` 四类工单（清单不是执行器）、`export_jianying.py`（772 行，剪映原生草稿 + FCPXML）。

## 3. 技术栈定案（2026-11 已验证）

| 层 | 选型 | 现状处置 | 依据 |
|---|---|---|---|
| LLM 网关 | **LiteLLM**（SDK 内嵌，pin 版本） | 替换 siliconflow_client 的 chat/结构化/流式/缓存/回退/成本 | 140+ providers、约 7ms 开销、spend tracking；2026 有供应链事故先例 → **必须锁版本** |
| 流水线运行时 | **LangGraph 1.x + SqliteSaver checkpointer** | 替换 pipeline_run / episode_plan_jobs / task_tracker 三套系统 | 1.0 于 2025-10 GA，2026 已大规模生产；checkpoint + HITL interrupt 是其招牌能力 |
| Durable 后手 | DBOS（仅当媒体轮询需要更强持久化时再加） | 暂不引入 | 2026 对比结论：库形态、零额外服务、最轻 |
| API 层 | FastAPI + Pydantic v2 | 替换 studio_server.py 路由层 | OpenAPI 自动契约，接管前端类型生成 |
| 持久化 | SQLite（WAL）+ SQLAlchemy 2 + Alembic | 新增 | 单用户单机不需要 Postgres；checkpointer/jobs/候选/成本/验收记录入 DB |
| 前端 | React 19 + Vite + shadcn/Tailwind 4（不动）+ **TanStack Router/Query**（新增） | 手写路由与 fetch 层退役 | 深链 + 服务端状态缓存/失效 |
| 图像模型 | **Seedream 5.0 Pro**（火山方舟） | 替换 a6api/gpt-image-2 | 即梦同源、多主体一致性 |
| 视频模型 | **Seedance 2.x**（方舟任务制 API，首尾帧输入） | 替换 CogVideoX-5b；ComfyUI 保留为本地引擎 | Seedance 1.5 Pro 已于 2026-11 从 BytePlus 下线，直接上 2.x；4K/30s/关键帧补全 |
| TTS | CosyVoice2（SiliconFlow）保留 | 保留 | 方舟亦有同源 TTS，可后续归一 |
| 剪映导出 | export_jianying.py 原样保留 | 保留 | 单机自托管下"本机路径耦合"是特性不是缺陷 |
| 媒体适配 | 新增 `ark_client.py`（~200 行，任务制视频 + 图像） | 新增；comfy_client 保留 | LiteLLM 对非 chat 端点（image/tts/video 任务制）覆盖参差，媒体端点保留薄适配层是务实选择 |
| Python | 3.12 + uv + pyproject（首个依赖声明文件） | 新增 | 任何第三方依赖的前提 |

## 4. 目标架构

```
浏览器：React 19 + TanStack Router（剧目库/集工作台/时间线深链）+ TanStack Query + shadcn
   │ REST + SSE
FastAPI（routers：pipeline / script / storyboard / assets / media / delivery / contract）
   │
LangGraph 运行时（checkpointer = SQLite）
   ├─ 创作子图（规划/剧本/分镜槽位）：interrupt() = 分场确认、预算确认、验收；自精修内循环
   ├─ 门禁节点：drama_core / quality_score / scene_gate …（纯函数，原样不动）
   └─ 媒体节点：ark_client 提交/轮询（带重试策略）、ComfyUI 提交/轮询
   │
LiteLLM：统一 chat/结构化调用 + 回退链 + 缓存 + 成本记账
   → xf-yun spark / a6api / SiliconFlow / 火山方舟（密钥全部入 .env）
   │
SQLite：runs、checkpoints、jobs、候选记录、费用、验收历史
projects/<剧>/：媒体与文档仍是文件真源，DB 只放状态与索引
```

设计纪律（延续既有哲学）：
- **LangGraph 是"跑者"不是"作者"**：提示词仍由 `shot_contract`/`build_h3` 确定性编译，门禁仍是确定性代码节点，`GATE_ORDER` 不变。
- **interrupt() 替代确认点**：分场确认、算力预算预览、媒体验收三类人在环点改为 graph interrupt + resume，天然获得断点续跑。
- **自精修内循环**（draft → 模型自评 → revise）是生成阶段多 pass，不产生 FAIL 判定、不进门禁清单。
- **三套旧任务系统的语义保全清单**：SSE 事件流（episode_plan_jobs 的 events_after）、崩溃恢复（recover_jobs）、request_id 取消、成本估算（task_tracker.estimate_cost）——在 LangGraph + DB 上逐一有对应物后才删旧码。

## 5. 分阶段实施（每阶段有独立验收物）

- **P0 地基（先决条件）**：pyproject + uv + Python 3.12；FastAPI 骨架 + SQLite/Alembic；LiteLLM 接管全部文本调用，密钥迁入 .env；建立新旧服务 golden diff 比对工具（同请求双打、字节级比对）。
- **P1 运行时替换**：八阶段 → LangGraph 父图 + 8 子图；interrupt 三类确认点；astream_events → SSE；删除 task_tracker / episode_plan_jobs / pipeline_run。
- **P2 API 与契约迁移**：studio_server 路由按域迁入 FastAPI；openapi-typescript 替换手工 468 行 schema（studio_contract.py 读模型保留）；旧 handler 退役。
- **P3 前端即梦化**：TanStack Router/Query 接管；镜级候选画廊（n 候选、点选主图、备选进剪辑单）；段级 Animatic 时间线（图 + TTS + 字幕同步预览，节奏曲线叠加 emotion_curve）；单镜增编秒级预览（--changed-only 语义进 UI）。
- **P4 媒体升级**：ark_client（Seedream 5.0 Pro 图像、Seedance 2.x 视频、首尾帧输入）；producer 工单对接任务制 API；关键镜多候选；预算门保留。
- **P5 清理退役**：删 SKILL.md 无头路径、外部 Agent 状态灯/文件互通；SKILL.md 改写为仓库开发文档；CLI 降级为内部调试工具。

## 6. 关键文件去向表

| 现有 | 去向 |
|---|---|
| siliconflow_client.py (2883) | chat/结构化部分 → LiteLLM；媒体端点逻辑 → ark_client；JSON 修复函数保留为工具 |
| llm_cache.py / llm_cancellation.py | → LiteLLM 缓存/取消语义（stage 白名单改用 metadata 标签） |
| pipeline_run.py (1751) / episode_plan_jobs.py (787) / task_tracker.py (960) | → LangGraph + SQLite（语义保全清单见 §4） |
| studio_server.py (22360) | 路由 → FastAPI routers；读模型逻辑已在 studio_contract.py 的保留 |
| studio_contract.py (653) | 保留（读模型装配层） |
| drama_core / quality_score / scene_gate / build_h3 / shot_contract / ledger / producer / episode_plan(校验层) | 全部保留，作为 graph 节点调用的领域函数 |
| build_seedance.py (451) | 保留为提示词协议层，新增 ark_client 走 API 直提 |
| comfy_client.py (297) / export_jianying.py (772) | 保留 |
| 前端 onboarding/OneClickShell + 手写路由 | → TanStack Router 页面树；83 个组件可大部分沿用 |

## 7. 风险与诚实账

1. **成本上升**：全文喂养 + 内循环 + 多候选会显著抬高单集 token/媒体费用——这是买成品质量的支出，预算门禁原样保留。
2. **LiteLLM 供应链风险**：2026 年已有事故先例；必须 pin 版本、升级前人工 review changelog。
3. **LangGraph ≠ 通用 durable execution**：对单用户单机够用；若媒体轮询任务规模上来，按需补 DBOS（库形态、零服务）。
4. **方舟依赖**：Seedance/Seedream 计费与模型迭代节奏快（1.5 Pro 已退役）；ark_client 按 endpoint 配置化，模型名不写死。
5. **迁移期双轨必须真跑**：golden diff 不通过不切流；96 个 pytest + vitest 全程作为回归底线。

## 8. 参考来源

- LiteLLM 官网（140+ providers / spend tracking）：https://www.litellm.ai
- LiteLLM 自托管网关 2026 评测（~7.1ms 开销、供应链风险提示）：https://www.activepieces.com/blog/litellm-open-source-ai-gateway-llm-proxy-2026
- 火山方舟视频生成教程/任务 API：https://www.volcengine.com/docs/ark/video-generation-tutorial 、https://www.volcengine.com/docs/82379/1521309
- 即梦官网（短剧工作室）：https://jimeng.jianying.com
- 2026 Durable Engine 对比（Temporal 最重、DBOS 零服务、Hatchet 灵活）：https://hatchet.run/versus/hatchet-vs-temporal
- LangGraph 1.0（2025-10 GA，checkpoint/HITL 生产验证）：LangChain 官方文档 release 1.0
