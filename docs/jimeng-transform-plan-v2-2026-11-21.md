# 改造方案 v2：novel-to-short-drama → 单用户单场景「即梦」式创作工作台

日期：2026-11-21。方法：**基于真实代码逐项核实（T1，带文件:行号证据）+ 2026-11-21 联网技术核实（T2，带来源 URL）**，独立得出结论；本文推翻同目录 `webapp-jimeng-plan-2026-11-21.md` 的两个关键选型（LiteLLM、LangGraph），推翻理由见 §5。

---

## 0. 结论先行

1. **不上 LLM 网关，不上 Agent 框架**。两个判断都有硬事实支撑（§3、§5）：LangGraph 1.2.x 与 LiteLLM 1.110.x 均要求 Python ≥3.10，本项目实测 Python 3.8.6 **直接装不上**；即便升到 3.12，这两个组件对「单用户单机 + 固定线性流水线 + 方舟单账号」也是净负担。
2. **最大的成品质量杠杆是换模型层，不是换框架**：当前图像走无背书第三方中转（a6api/gpt-image-2），视频是 CogVideoX-5b（2024-08 论文模型，落后商用两代以上）。改为**火山方舟官方直连一家**：Seedream 5.0 管图、Seedance 2.5 管关键视频（首尾帧衔接）、CogVideoX-2 管批量图生视频（0.5 元/次 vs Seedance≈10 元/条）。方舟单账号即可覆盖文本+图+视频+音频——**单账号单账单本身就是"不需要网关"的最强论据**。
3. **手里的 2883 行手搓客户端（siliconflow_client.py）就是这个项目最好的"网关"**：唯一 LLM 路径、OpenAI 兼容 wire、主备链、SSE、JSON 自愈、缓存、取消。保留它，只新增一个 ~250 行 `ark_client.py` 适配方舟任务制 API。
4. **架构改造的方向是"收敛内部复杂度"**，不是引入外部框架：三套重叠任务系统合一（SQLite 状态 + 文件产物真源）、22360 行单文件服务端按域拆分、前端路由/数据层现代化、删除无头 Agent 路径。
5. **工程地基是先决条件**：Python 3.12 + pyproject + uv + 密钥迁 .env（当前 `studio_config.json` 明文存放 3 个真实 API Key，转正式工作台前必须先解决）。

---

## 1. 对标即梦「短剧工作室」（2026-11-21 官网核实）

即梦官网已上线：短剧工作室（短剧全流程创作）、剧本选题库、智能编辑、视频局部重拍、Seedream 5.5、3D 导演台、动作捕捉。社区「短剧漫剧」区存在《丑狐》第五集、《长生不老》第九集等多集连续作品——跨集角色形象管理在实际运转。**无公开第三方 REST API**（官方仅提供终端用户级"即梦插件与 CLI"）。

| 即梦能力 | 本项目对应资产（代码证据） | 差距 |
|---|---|---|
| Agent 理解故事、跨集角色形象管理 | 资产库/角色卡/cast_lock/三视图纪律；`studio_contract.py:368/498/572` 读模型 | 数据层已具备；缺 UI（跨集角色对照墙）与一致化运行时 |
| 关键帧 → AI 补全过渡帧（首尾帧链） | 六槽位契约已含 `end_frame` 选填槽（shot_contract.slot_spec） | 需方舟 `return_last_frame:true`（T2 已验证该参数存在）打通链路 |
| 风格锁定 | 画风锁 03 文档 + 资产锁门禁（asset_gate.py） | 已具备 |
| 脚本→分镜→视频→剪辑全流程 | pipeline_spec 八阶段链 + 确定性门禁（GATE_ORDER）+ export_jianying.py（772 行剪映原生草稿） | 缺：统一任务运行时、候选画廊、Animatic 时间线 |

结论：数据与纪律层已是"小即梦"形态，要补的是**模型表达层**（官方 API）与**工作台表达层**（候选/时间线/对照墙），而不是运行时框架。

---

## 2. 代码实态（T1 核实，决定方案的四个事实）

1. **唯一 LLM 路径 + 手搓客户端**：`studio_server.py:130` 仅 import 一个 `SiliconFlowClient`；排除该文件后全仓 `requests.post/get` 零匹配。三方法：`chat_completion`（siliconflow_client.py:1376）、`chat_structured`（:1507）、`chat_structured_stream`（:1711），服务端约 15 个调用点。图像 `/images/generations`（:2195）、TTS `/audio/speech`（:2470）、视频 `/video/submit`（:2486）+ `/video/{id}/status`（:2530）、ComfyUI 本地 8188（comfy_client.py）。`llm_cache.py` 内容指纹缓存、`llm_cancellation.py` 进程内取消注册表。
2. **三套重叠任务系统，全 daemon 线程 + 文件落盘，无 DB**：`task_tracker.py`（960 行，全局付费任务台账 → `.studio/tasks.jsonl`，studio_server.py:22029）；`pipeline_run.py`（1751 行，RunState 状态机 → `{project}/.studio/runs/{run_id}.json`，:198）；`episode_plan_jobs.py`（787 行，分集 job + 原生 SSE，:328/:360-500）。三者各自实现状态机+落盘+取消+崩溃恢复；仅分集 job 有原生 SSE，其余靠前端轮询。
3. **"Seedance 2.5"目前只是界面档位和粘贴稿**：`video_model.py:80` 三档规则唯一真源（2.5→段 12~30s/镜 5~10；2.0/H3→4~15s/镜 2~5），但 `build_seedance.py`（451 行）docstring 自认是提示词适配器（"不是第二个编译器"）；实际出片走硅基流动 `/video/submit`（CogVideoX-5b）。即：UI 已经为 Seedance 2.5 准备好段长纪律，**API 客户端层是空的**。
4. **工程地基**：无 requirements/pyproject（106 个脚本，Python 3.8.6 实测）；`studio_server.py` 22360 行单文件巨型 if-elif 路由；前端自研路由（App.tsx:53-58/245），`client.ts` 71 个手写 fetch 方法，无路由/缓存/状态库；契约链 = 手写 `frontend/contracts/studio-api.schema.json` → json-schema-to-typescript → `api.generated.ts`（build 前 contracts:check 防落后）；纯文件持久化，全仓 sqlite/postgres 零匹配。
   **值得保留的实态优点**：CLI 是薄封装（drama.py:33 / ledger.py:2030 / studio_server.py:89 共享 drama_core）；96 个 pytest 文件 1565 用例 + 24 个 vitest 文件是改造的回归底线；`quality_score.py` C1-C16 规则门、`roundtable.py` 五席规则化审查（不调 LLM）、`producer.py` 算力预算工单、`export_jianying.py` 剪映直出。

---

## 3. 2026 技术核实（T2，2026-11-21 联网验证）

| 层 | 现状 | 2026 核实结果 | 来源 |
|---|---|---|---|
| 视频 API | 硅基流动 CogVideoX-5b | 方舟任务制 API（POST 创建 → GET `/contents/generations/tasks/{id}` 轮询），支持 `return_last_frame`（尾帧 URL，首尾帧链成立）、`generate_audio`、50 个参考素材；**Seedance 2.5 在售**（30s/720P/1080P 口径有出入，按 720P 预算）；Seedance 1.5 Pro 已无在售迹象 | volcengine.com/docs/82379/1521309、volcengine.com/activity/seedance25 |
| 批量视频 | 同上 | 智谱 **CogVideoX-2（0.5 元/次）**官方文档明示"适合微短剧内容量产"，另有免费 CogVideoX-Flash；量级差 20 倍（Seedance≈10.5 元/条 15s 480p） | docs.bigmodel.cn、seed.bytedance.com |
| 图像 API | a6api 中转 gpt-image-2 | **Seedream 5.0 方舟在售**（官方另有 5.5）；与视频同账号同密钥；a6api 无官方背书，稳定性/合规风险 | volcengine.com/activity/seedance25 |
| TTS | CosyVoice2（SiliconFlow） | 可保留；方舟语音模型可用同账号归一（额度页明示覆盖语言/图像/语音） | 同上 |
| LLM 网关 | 手搓 2883 行客户端 | **LiteLLM 1.110.2 要求 Python ≥3.10**（3.8.6 装不上）；Proxy 形态需 PG+Redis；**2026 年一年 10 条 GHSA、3 条 Critical**（认证绕过/未认证文件读/Salt Key 提权）；视频任务制端点无原生支持 | PyPI、github.com/advisories |
| Agent 框架 | 无 | **LangGraph 1.2.24 要求 Python ≥3.10**（装不上）；DBOS 3.6.0 同样 ≥3.10；LangGraph 一年内多次 yanked 版本（1.1.7/1.2.3）；官方自述适用"运行时才知道下一步"的场景 | PyPI release 历史 |
| 文本模型 | spark-x2.6（讯飞官方） | 合理保留；或加 deepseek/qwen 官方 API 做创作备选 | xinghuo.xfyun.cn/sparkapi |

---

## 4. 目标架构

```
浏览器：React 19（不动）+ TanStack Router（深链）+ TanStack Query（服务端状态缓存/失效）
   │ REST + SSE
FastAPI（routers：pipeline / script / storyboard / assets / media / delivery / tasks）
   │
任务运行时（自研轻量，SQLite WAL 标准库）：
   ├─ 一张 jobs 表 + 一张 events 表（三套任务系统合一）
   ├─ 状态机 = 现有 RunState 语义（queued/running/done/failed/cancelled/needs_input/interrupted）
   ├─ 人机确认点 = needs_input 状态 + 前端弹窗（分场确认/预算门禁/媒体验收），恢复 = 可重入阶段产物
   └─ 媒体节点：ark_client 提交/轮询（带重试）、ComfyUI 提交/轮询（保留）
   │
模型层：
   ├─ siliconflow_client.py（保留）：文本 chat/结构化/流式 + 缓存 + 取消
   ├─ ark_client.py（新增 ~250 行）：Seedream 5.0 图像、Seedance 2.5 任务制视频（首尾帧）、方舟 TTS
   ├─ 智谱 CogVideoX-2 批量档（并入 ark_client 同款任务制适配）
   └─ 密钥全部迁 .env（新文件，加入 .gitignore）
   │
SQLite（标准库 sqlite3）：jobs、events、候选记录、费用、验收历史
projects/<剧>/：媒体与文档仍是文件真源，DB 只放状态与索引
```

设计纪律（延续既有哲学）：
- **代码是"跑者"，模型是"作者"**：提示词仍由 `shot_contract`/`build_h3`/`prompt_rules` 确定性编译，门禁仍是 `GATE_ORDER` 确定性代码，全部原样保留作为领域函数。
- **不引入 agent 语义**：流程是固定八阶段，下一步永远由代码决定；确认点用 needs_input + 弹窗（现有 UX 已验证），不用框架 interrupt。
- **首尾帧链是新能力**：段 N 的尾帧（`return_last_frame:true`）作为段 N+1 的首帧输入，配合现有 `end_frame` 槽位纪律，把"镜间跳变"压到最低——这是产出质量的第二大杠杆。

---

## 5. 与既有文档 `webapp-jimeng-plan-2026-11-21.md` 的分歧声明

该文档建议 LiteLLM + LangGraph 1.x，本文**推翻**，理由：

1. **硬性不兼容**：两者都要求 Python ≥3.10，项目实测 3.8.6。文档未验证此事实。即便升 3.12 后可装，也继续不推荐——
2. **LiteLLM 是纯负担**：多一个常驻 Proxy + PG + Redis（单机个人工作台不需要）；2026 年 10 条 GHSA（3 Critical）是持续运维负债；视频任务制端点它根本不覆盖，`ark_client.py` 反正要手写——网关只省了文本层 2-3 个 if/else。
3. **LangGraph 用不上它的招牌能力**：checkpoint/interrupt 解决的"断点续跑+人在环"，项目已经用「阶段即产物文件 + 可重入 + needs_input + 确认弹窗」等价实现（pipeline_run.py RunState 语义），且无框架黑盒、调试直读落盘 JSON。
4. **方舟单账号覆盖文/图/视/音**，上游从 3-4 家收敛到 1+1（方舟 + 讯飞文本），网关存在的核心理由（多 provider 归一）消失。

该文档其余部分（FastAPI、SQLite、TanStack、模型升级方向）与本文一致，予以吸收。

---

## 6. 分阶段实施（每阶段独立验收物）

- **P0 地基与安全（先决条件）**
  - Python 3.12 迁移：pyproject + uv + 依赖声明；全量 1565 pytest 回归；3.8→3.12 兼容性排查（`distutils` 等移除项）。
  - **密钥出库**：`studio_config.json` 里 3 个明文 API Key 迁 `.env`（加 `.gitignore`），config 只留非敏感键。
  - 验收物：`uv run pytest` 全绿；`studio_config.json` 无密钥。

- **P1 模型层升级（成品质量第一杠杆）**
  - 新增 `scripts/ark_client.py`（~250 行）：方舟图像同步/视频任务制 API（提交/轮询/取消/下载）、`return_last_frame` 首尾帧链、错误归一。
  - 接线：图像默认 Seedream 5.0（替换 a6api 中转，engine 选择器加 `ark`）；视频引擎三档 `siliconflow / comfyui / ark`（ark 档 = Seedance 2.5 关键镜 + CogVideoX-2 批量镜的性价比分流）；`video_model.py` 三档规则不动（2.5 档段长纪律直接对上真 API）。
  - 验收物：单镜真实出片（Seedream 首帧 → Seedance 2.5 图生视频），端到端走现有 `/api/audio-video/generate-segment-video` 预算门禁。

- **P2 任务系统合一（后端收敛）**
  - SQLite：`jobs` + `events` 两张表接管 task_tracker / pipeline_run / episode_plan_jobs 三套落盘；SSE 统一为 events 表 tail；崩溃恢复统一为 interrupted→可重入。
  - 语义保全清单（删旧码前逐项有对应物）：SSE 事件流（episode_plan_jobs.events_after）、request_id 取消（llm_cancellation）、成本估算（task_tracker.estimate_cost）、分集 job 崩溃恢复（recover_jobs）。
  - 验收物：三个 `/api/tasks|/api/pipeline/runs|/api/episode-plan/jobs` 端点族合一到 `/api/jobs`，前端无感切换。

- **P3 服务端拆分与契约自动化**
  - `studio_server.py`（22360 行）按域拆 FastAPI routers；`studio_contract.py` 读模型保留；OpenAPI → `openapi-typescript` 替换手写 468 行 `studio-api.schema.json`（schema 漂移从"人工纪律"变"构建期错误"）。
  - 验收物：golden diff 工具（同请求双打新旧服务，字节级比对）通过后切流。

- **P4 前端即梦化**
  - TanStack Router（剧目库/集工作台/时间线深链）+ TanStack Query；`client.ts` 71 个手写方法退役。
  - 新工作台表达层：镜级候选画廊（关键镜 n 候选、点选主图、备选进剪辑单）；段级 Animatic 时间线（图 + TTS + 字幕同步预览，叠 emotion_curve 节奏曲线）；跨集角色对照墙（资产库跨集一眼核形象漂移）。
  - 验收物：单集「剧本→分镜→出片→预览」全程不离开一个页面深链。

- **P5 清理退役**
  - 删无头 Agent 路径：external_result.py（385 行）+ export_payload.py（384 行）+ 6 个 export/import 端点 + ExternalResultDialog.tsx（T1 核实删除范围封闭）。
  - SKILL.md 改写为仓库开发文档（保留管线 SOP 部分）；CLI 降级为内部调试工具（薄封装属性保留，drama_core 不动）。
  - 验收物：`python scripts/clean_workspace.py` + 全量回归绿。

---

## 7. 关键文件去向表

| 现有 | 去向 |
|---|---|
| siliconflow_client.py（2883） | **保留**（文本三方法 + 缓存 + 取消）；图像/TTS/视频端点随 P1 逐步切 ark |
| ark_client.py | 新增（方舟图像 + 任务制视频 + TTS 薄适配） |
| comfy_client.py（297） | 保留（本地零成本引擎） |
| task_tracker / pipeline_run / episode_plan_jobs（3498 行） | P2 合一 → SQLite jobs/events 后删除 |
| studio_server.py（22360） | P3 按域拆 FastAPI routers；读模型逻辑保留在 studio_contract.py |
| build_seedance.py（451） | 保留为提示词协议层；出片改走 ark_client |
| video_model.py / drama_core / quality_score / scene_gate / build_h3 / shot_contract / ledger / producer | **全部保留**，是领域函数真源 |
| export_jianying.py（772） | 保留（单机自托管下"本机路径耦合"是特性） |
| external_result.py / export_payload.py / ExternalResultDialog | P5 删除 |
| 前端 App.tsx 自研路由 + client.ts（71 方法） | P4 → TanStack Router/Query；83 个业务组件大部分沿用 |

---

## 8. 风险与诚实账

1. **成本上升是买质量的支出**：Seedance 2.5≈10.5 元/条 15s，全用会贵；方案内置性价比分流（批量 CogVideoX-2 0.5 元/次、关键镜才上 Seedance），producer 预算门禁原样保留。
2. **Python 3.8→3.12 是全项目最大单点迁移**：1565 用例是底线；先迁再装任何新依赖，顺序不能反。
3. **方舟模型迭代快**（1.5 Pro 已无在售迹象、2.5 分辨率口径有出入）：ark_client 模型名走配置不写死；720P 为预算基准。
4. **双轨迁移必须真跑**：P2/P3 的 golden diff 不通过不切流。
5. **Seedream 5.0 对"多主体一致性"的实测**：上线前先跑一轮本项目资产图真实用例（角色三视图/同场景多镜），确认一致性达标再全量切，不达标则图像保留 gpt-image-2 官方直连备选。

---

## 9. 参考来源（2026-11-21 抓取验证）

- 方舟视频生成任务 API（查询/轮询/状态机/return_last_frame）：https://www.volcengine.com/docs/82379/1521309
- Seedance 2.5 官方活动页（30s/参考素材/局部编辑）：https://www.volcengine.com/activity/seedance25
- Seedance 2.0 官方页（四模态输入）：https://seed.bytedance.com/zh/seedance2_0
- 即梦官网（短剧工作室入口/剧本选题库/社区多集作品）：https://jimeng.jianying.com
- LiteLLM 1.110.2（Python ≥3.10）：https://pypi.org/project/litellm/
- LiteLLM 官方安全公告（2026 年 GHSA 列表）：https://github.com/llm-over-litellm/litellm/security/advisories（GitHub advisories 首页检索）
- LangGraph 1.2.24（Python ≥3.10、yanked 历史）：https://pypi.org/project/langgraph/#history
- CogVideoX-2（0.5 元/次、微短剧量产）：https://docs.bigmodel.cn
- 讯飞 Spark X2.6 官方：https://xinghuo.xfyun.cn/sparkapi