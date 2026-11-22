# 改造方案：从「小说转短剧 Skill」到单用户单场景「即梦」

日期：2026-11-21
范围：放弃「可导入豆包 / Dify / Coze / Cursor 的全自动 skill」使用场景，改造为单用户、单机、人在环的可视化短剧生产应用。
方法：全部结论来自当前仓库代码实测 + 2026-11 官方文档核实；不采信 `SKILL.md` / `PORTING.md` / `docs/webapp-jimeng-plan-2026-11-21.md` 的既有结论。

---

## 0. 结论先行

1. **值得换，而且这是当前最高杠杆的一次架构决策。** Skill 约束不是护城河，它是当前技术债的主要来源：纯标准库、Python 3.8、文件当数据库、CLI 优先、外部 Agent 互通，这五条把你逼出了 2.5 万行补偿性代码。
2. **不上 Agent 框架（LangGraph 或同类）。** 你的生产链是「确定性流水线 + 固定生成节点 + 四类人工断点」，不是 agent 图。缺的是持久化任务表、幂等键、崩溃恢复，这三样用一个 SQLite `jobs` 表 + worker 就解决，LangGraph 给不了其中最关键的一项：付费媒体调用的幂等。
3. **不上 LLM 网关（LiteLLM 或同类）。** 单用户不需要网关的路由、虚拟密钥、多租户预算。LiteLLM 在 2026 年 3 月和 10 月各发生一次 PyPI 供应链投毒（v1.82.7/1.82.8、v1.107.0，载荷专门偷 `.env` 里的 LLM API Key），而你现在的密钥就是明文放在 `studio_config.json`。更关键的是，网关只覆盖 chat，不覆盖 Seedance / Seedream 的任务制媒体端点，而那才是你 90% 的钱和 90% 的复杂度。
4. **真正要上的三样**：SQLite 状态层、火山方舟官方媒体客户端、镜头级「关键帧 → 候选 → 预演 → 出片」工作流。
5. **最大的成品质量杠杆不是框架，是换模型**：CogVideoX-5b（2023-2024 年代，5B，无原生音频）→ Seedance 2.5（2026 年中发布，模型版本 `260628`，4-30 秒、4K、50 个参考素材、原生音频）；gpt-image-2 转售 → Seedream 5.0 Pro（0.30 元/张起，即梦同源）。
6. **成本会涨 5-12 倍。** 现在 `producer.py` 用 0.25 元/秒估视频、0.15 元/张估图片；换 Seedance 2.5 1080p 后单集实际约 349 元，旧预算门会低估 12 倍。预算门必须先于模型切换重写。

---

## 1. 代码实态（决定方案的事实）

| 指标 | 实测 | 含义 |
|---|---|---|
| Python | 102 个文件，80,750 行 | 域逻辑很厚，是真资产 |
| `studio_server.py` | 20,614 行，`ThreadingTCPServer`，149 个 `/api/...` 字面量 | HTTP 层是单文件巨石 |
| `siliconflow_client.py` | 2,568 行，纯 `urllib` | 手搓了一个迷你网关 |
| 任务系统 | `pipeline_run.py` 1,500 + `episode_plan_jobs.py` 687 + `task_tracker.py` 852 | 三套重叠、全部文件落盘、无事务 |
| 持久化 | 无 SQLite / 无 SQLAlchemy / 无迁移 | 重启即死，状态散在 JSON |
| 依赖声明 | 无 `requirements.txt` / 无 `pyproject.toml` | `json_repair` 是可选导入，缺失时静默降级 |
| 版本控制 | 无 `.git` | 80,750 行 Python + 30,897 行 TS 没有版本历史 |
| 前端 | React 19.3 + Vite 8.3 + Tailwind 4.3 + Radix/shadcn | 技术栈本身是 2026 主流，问题在结构 |
| 前端巨石 | `client.ts` 1,825 行 / 72 个方法；`NovelFlowPage.tsx` 3,908 行；`ChapterTablePanel.tsx` 3,118 行 | 手写路由 + 手写 fetch 层 |
| 测试 | 93 个测试文件；CHANGELOG 记录 1,958 passed / 2 skipped（含 5 个存量红项） | 回归网很厚，是改造的安全绳 |
| 密钥 | `studio_config.json` 明文存文本与图像两个 Key | 需要立即轮换并迁出仓库 |

**已经具备、且必须原样保留的护城河**

- `drama_core.GATE_ORDER` 八道门禁 + `quality_score.py` C1-C16 内容门：确定性、可回归、不调模型。
- `shot_contract.py` 六槽位契约 + `build_h3.py` 确定性编译：模型只填「这一镜拍什么」，句式、时间码、口型态、台词骨架全部代码派生。
- `build_seedance.py`：已经把 H3 编译稿确定性适配成 Seedance 2.0 / 2.5 官方协议（`@ImageN`、`镜头N：`、`{}` 台词、`<>` 音效、`（）` 配乐）。
- `video_model.py`：已经把 Seedance 2.5 的段规则写进去了（12-30 秒硬区间、25-30 秒推荐、5-10 镜），默认档仍是 2.0。
- `cast_lock.py`：一张脸的唯一真源 + L1-L4 一致性杠杆（参考图 > 族裔簇 > 反漂移账 > 逐器官），这是比「提示词写细一点」高一个层级的东西。
- `episode_plan.py`：来源区间覆盖硬校验；`check_fidelity.py`：台词逐字出处。
- `export_jianying.py`：剪映原生草稿 + FCPXML，单机场景下是本机路径耦合的合法特性。

**结论：这不是从零重造，是「最后一公里接线」。** 剧本、分镜、资产、提示词、门禁、剪映导出都已经在；缺的是官方视频 API、关键帧候选、预演时间线、状态层、以及一个不是巨石的前端。

---

## 2. Skill 约束的真实成本

放弃「导入豆包当 skill 跑」不是丢掉一个渠道，而是解掉五条硬约束：

| 约束 | 逼出了什么 | 解掉后换成什么 |
|---|---|---|
| 纯标准库 | 2,568 行手写 HTTP / SSE / JSON 修复；`json_repair` 只能可选导入 | `openai` SDK + `httpx` + 显式依赖，`uv` 锁哈希 |
| Python 3.8 | 不能用 `match`、`TaskGroup`、现代 typing | Python 3.12 + 完整类型 |
| 文件当数据库 | 三套任务系统、无事务、重启即死 | SQLite WAL + 一张 `jobs` 表 |
| CLI 优先 + 外部 Agent 互通 | 149 个端点塞进一个 `BaseHTTPRequestHandler` | FastAPI 六个 router + OpenAPI 生成前端类型 |
| 无依赖声明 | 换机器就静默降级 | `pyproject.toml` + `uv.lock` + `--require-hashes` |

粗略估计（按模块结构估算，非逐行统计）：当前工程里大约 30-40% 的代码是在补偿这五条约束，而不是在生产短剧。**这就是你要换的东西。**

代价是失去「一句 prompt 让豆包全自动跑完」的分发形态。但这个形态本来就不是成品质量的瓶颈——瓶颈是模型代际和迭代速度。即梦自己也是从「小云雀一键成片」转向「分镜、机位、局部修正」的，2026-10-26 上线的短剧工作室主打的是 3D 导演台、智能预演、单镜定点重拍，不是「一键」。

---

## 3. 产品定义：单用户单场景「即梦」

一句话：**你把一部中文小说丢进去，它在三个屏幕上把你带到 20 集、每集 90 秒、可发布的成片。**

### 三个屏幕

1. **项目台**：剧目卡片墙。进度环、集数、已花费、上次运行、继续按钮。不要第二个入口。
2. **创作台**：左栏集列表，中栏阶段画布（剧本 / 分镜 / 资产 / 预演 / 成片），右栏检查器（当前镜详情、成本、与 AI 对话）。
3. **放映厅**：整集时间线、逐镜播放、成片对比、导出剪映 / SRT / MP4。

### 五个核心交互

1. **一句话立项**：30 秒内出 logline、人物、分集大纲；可改，不锁死。
2. **一键跑集**：只在四类断点停——来源覆盖、预算、缺资产、门禁失败。其余全自动。
3. **镜头级返工**：点一镜 → 改六槽位或说人话 → 只重编这一镜 → 只重生成这一镜。`--changed-only` 的段级增量编译已经有，补镜级即可。
4. **预演省钱**：静态关键帧 + TTS + 字幕先跑一遍 animatic，节奏不对就不花视频钱。
5. **候选挑选**：每镜 2-4 张图，点选主图；视频 2 候选，点选。即梦的「抽卡」体验靠这个，不靠降价。

### 明确不做（v1）

多用户 / 协作 / 权限、3D 导演台、模型训练 / LoRA、分发投放、移动端 App。

---

## 4. 技术选型（2026-11 核实）

| 层 | 选型 | 替换什么 | 依据 |
|---|---|---|---|
| 运行时 | Python 3.12 + `uv` + `pyproject.toml` | 无依赖声明 | `uv` 支持 `exclude-newer` 依赖冷却；PyPI 2026 已建议全局设 3 天冷却 |
| API | FastAPI + Pydantic v2 | `studio_server.py` 路由层 | OpenAPI 自动契约，接管前端类型生成 |
| 持久化 | SQLite（WAL）+ SQLModel + Alembic | JSON 文件状态 | 单用户单机不需要 Postgres；WAL + `busy_timeout` 足够 |
| 任务运行时 | **自建 `jobs` 表 + worker**（不引 LangGraph / DBOS / Temporal） | `pipeline_run` + `episode_plan_jobs` + `task_tracker` | 线性流水线 + 四类断点；需要的是幂等与恢复，不是图编排 |
| 文本调用 | `openai` SDK + 自写 `providers/`（约 300 行） | `siliconflow_client.py` 的 chat 部分 | 官方 SDK 处理 SSE / 重试 / 结构化；不引 LiteLLM |
| 结构化输出 | Pydantic + `json_repair`（显式依赖） | 手写 JSON 修复链 | 保留修复能力，但不再静默降级 |
| 对话改稿层 | **Pydantic AI 2.x，只用于「与 AI 对话」这一个模块**（可选） | 无 | MIT、类型安全、依赖树小；不需要 LangGraph |
| 图像 | **Seedream 5.0 Pro**（火山方舟） | a6api / gpt-image-2 转售 | 0.30 元/张起（≤2.61MP），即梦同源，多图参考；套餐/控制台口径可能不同，以实际账单为准 |
| 视频 | **Seedance 2.5**（`doubao-seedance-2-5-260628`） | SiliconFlow CogVideoX-5b | 2026 年中（模型版本 260628）；4-30 秒、480P-4K、30 图 + 10 视频 + 10 音频参考、原生音频 |
| 视频备份 | Seedance 2.5 flash（480p 0.44 / 720p 0.99 元/秒）、Wan 3.0（约 0.42 元/秒） | — | 打样 / 补片段用，不做主链 |
| TTS | CosyVoice2 保留；A/B 对比 SeedAudio 1.0 / Seedance 原生音频 | — | 对白驱动短剧，中文台词可控性优先 |
| 本地 | ComfyUI 只做修补（去手、换脸、局部重绘） | 不再做整段视频 | 1080 8G 本地跑不出可发布的 1080p 视频 |
| 前端 | 保留 React 19 / Vite 8 / Tailwind 4 / shadcn；新增 TanStack Router + TanStack Query | 手写 URLSearchParams + 72 方法 client | 深链、缓存、失效、并发请求 |
| 契约 | FastAPI OpenAPI → `openapi-typescript` | 手写 `api.generated.ts` / 手工 schema | 单一真源 |
| 桌面 | Tauri 2 + PyInstaller sidecar（P5 可选） | 浏览器 + 端口 | 50-70MB，vs Electron 150-250MB；用系统 WebView |
| 导出 | `export_jianying.py` 原样保留 | — | 单机剪映草稿是刚需 |

### 为什么不上 Agent 框架

| 判断项 | 你的实际情况 | LangGraph 能带来什么 | 结论 |
|---|---|---|---|
| 控制流 | 固定 8 技术阶段 / 5 用户阶段，线性 | 条件边、子图、并行 | 用不上 |
| 人工断点 | 已有 4 类 + `confirm_token` 预算确认 | `interrupt()` | 已有等价物 |
| 崩溃恢复 | 已有 run 快照 JSON + `recover_jobs` | checkpointer | 能替代，但不解决付费幂等 |
| 付费媒体调用 | 视频/图像是任务制，重试会重复计费 | **无原生工具调用幂等** | 必须自建幂等键 |
| 复杂度 | 单用户、单进程 | 图心智 + 额外依赖 | 负收益 |

LangGraph 1.0 的招牌是 durable state 和 HITL，但 2026 年的生产复盘明确指出：**checkpointed state ≠ durable execution**，节点内的副作用调用没有幂等原语，重试会重复执行。你的副作用是「花 100 块生成一段视频」，这条不能靠框架兜底，必须自己在提交前写 `idempotency_key`、提交后存 provider task id、重试时先查任务状态。

**什么时候答案会翻转**：如果你要做「自由多步工具调用」的通用创作 Agent（用户说一句话，模型自己决定先查资料、再改剧本、再调三个模型），或者要做多人协作 + 多日审批 + 审计，那再上 LangGraph / Temporal。现在不是。

### 为什么不上 LLM 网关

| 判断项 | 事实 | 结论 |
|---|---|---|
| 用户规模 | 1 个用户、1 台机器 | 不需要虚拟密钥、租户预算、路由策略 |
| Provider 数量 | 文本 2-3 家、图像 1 家、视频 1 家、TTS 1 家 | 一个 300 行适配层够 |
| 媒体端点 | Seedance / Seedream 是 `contents/generations/tasks` 任务制 | LiteLLM 覆盖参差，仍要自写 |
| 供应链 | 2026-03-24 与 2026-10-21 两次投毒，载荷偷 `.env` 的 LLM Key | 对本项目是灾难级风险 |
| 本地密钥 | 明文 `studio_config.json` | 先轮换、再迁 `.env` / OS keyring |

**结论：把 `siliconflow_client.py` 拆成 `providers/`（chat 用 `openai` SDK，媒体用 `httpx` + 任务轮询），保留 `llm_cache.py` 的内容指纹缓存，把 fallback / 重试 / 取消 / 成本记账留在自己的代码里。** 这不是「再手搓一个网关」，是把 2,568 行的混合体拆成三层：协议适配、能力路由、业务调用。

**什么时候答案会翻转**：多用户 SaaS、对外提供 API、需要按用户计费/限流、或 provider 超过 5 家并频繁换模型。那时再考虑 LiteLLM，而且只作为库、锁死版本、哈希校验，绝不做 proxy 服务。

---

## 5. 目标架构

```
浏览器（3 屏：项目台 / 创作台 / 放映厅）
   │  REST + SSE（TanStack Query 缓存）
FastAPI（app/api：projects / episodes / script / storyboard / assets / media / config）
   │
Run Service（app/jobs：jobs 表 + worker + 幂等键 + SSE 事件）
   ├─ 创作节点：episode_plan / script / storyboard / assets（调 LLM，写候选）
   ├─ 门禁节点：drama_core / quality_score / scene_gate / check_fidelity（纯函数，原样调用）
   └─ 媒体节点：ark_client（Seedream / Seedance 任务制）+ comfy_client（修补）
   │
Providers（app/providers：ark / siliconflow / xf / a6api，统一 ModelSpec）
   │
SQLite（runs / steps / jobs / artifacts / candidates / costs / reviews）
   │
projects/<剧>/：剧本、提示词、图片、视频、音频仍是文件真源（DB 只存状态与索引）
```

### 设计纪律（延续既有哲学，不改）

- **LLM 提议，代码裁决**：提示词仍由 `shot_contract` / `build_h3` / `build_seedance` 确定性编译；门禁仍是纯函数。
- **DB 存状态，文件存产物**：不要把 4K 视频塞进 SQLite；也不要把 run 状态继续散在 JSON。
- **付费调用必须幂等**：`idempotency_key = sha256(project|episode|stage|inputs_hash|model|params)`；提交前查 `media_provenance`，提交后存 `provider_task_id`，重试先 `GET task`。
- **一个数字只有一个真源**：段长、镜数、秒数继续走 `video_model.py` / `prompt_rules.py` / `episode_budget.py`，新 API 不许重述。
- **新前端只连新 API，旧前端只连旧 API**：双轨 4-6 周，不搞大爆炸重写。

### 数据模型（SQLite）

| 表 | 关键字段 | 作用 |
|---|---|---|
| `projects` | id, name, root_path, target_seconds, ratio, video_model, created_at | 剧目索引 |
| `episodes` | project_id, ep, status, source_spans, target_seconds, updated_at | 集状态 |
| `runs` | id, project_id, ep, kind, status, started_at, finished_at, error | 一次一键跑 |
| `steps` | run_id, stage, status, attempt, started_at, finished_at, output_ref | 阶段推进 |
| `jobs` | id, kind, target_ref, idempotency_key, status, attempts, heartbeat, payload, result, cost_cny | 统一任务表 |
| `artifacts` | id, project_id, ep, kind, path, sha256, bytes, created_at | 产物索引 |
| `candidates` | id, artifact_kind, target_ref, provider, model, params_hash, path, score, selected | 候选图 / 候选视频 |
| `costs` | id, job_id, provider, model, units, unit_price, cny, settled | 成本台账 |
| `reviews` | id, artifact_id, reviewer, verdict, note, created_at | 验收记录 |

### API 路由（新前端只用这六个）

- `/api/projects`：列表、创建、切换、删除。
- `/api/episodes`：集列表、状态、来源区间。
- `/api/script`：生成、精修、版本、diff、保存。
- `/api/storyboard`：分场确认、骨架、槽位、编译、增量编译。
- `/api/assets`：资产清单、候选图、选图、三视图、换图。
- `/api/media`：关键帧、段视频、TTS、预演渲染、成片、导出。

旧 `studio_server.py` 保留在 `8089`，新 FastAPI 在 `8088`；旧前端继续用旧端口，新前端只连新端口。等新前端覆盖主流程后删除旧服务。

---

## 6. 质量工作流：真正提升成品的地方

按杠杆排序，不按实现难度：

| 杠杆 | 现在 | 改造后 | 预期收益 | 成本 |
|---|---|---|---|---|
| 1. 视频模型 | CogVideoX-5b | Seedance 2.5 | 代际跃迁：30 秒连贯、原生音频、参考图控制、4K | 1.51 元/秒（720p） |
| 2. 图像模型 | gpt-image-2 转售 | Seedream 5.0 Pro | 角色一致性、多人融合、4K、即梦同源 | 0.30 元/张 |
| 3. 关键帧先行 | 直接文生视频 | 每镜先出关键帧，人工确认后再动画 | 把「开盲盒」变成「可控动画」；返工从整集降到单镜 | 关键帧 0.30 元/张 |
| 4. 候选挑选 | 单张直出 | 每镜 2-4 张，点选主图 | 体感质量提升最大、单位成本最低 | 0.30-0.90 元/镜 |
| 5. 预演 | 无 | 静帧 + TTS + 字幕时间线 | 节奏问题在花视频钱之前暴露 | 几乎为零 |
| 6. 音频 | 独立 TTS | Seedance 原生音频 vs TTS A/B | 口型、环境声、配乐一次成型 | 需实测 |
| 7. 成品打磨 | 基础拼接 | 响度 -14 LUFS、24fps、字幕、色温统一 | 发布级完成度 | 低 |

### 关键帧 → 段视频的闭环

```
正式剧本
  → 逐镜稿（scripts/ep-NNN.md）
  → 六槽位骨架（model/ep-NNN.json）
  → 关键帧候选（2-4 张/镜，Seedream 5.0 Pro）
  → 人选主图
  → Seedance 2.5：
       首帧 + 尾帧（图生视频-首尾帧）
       或 多参考图（@ImageN，角色 + 场景 + 道具）
       或 参考音频（台词驱动口型）
  → 4-30 秒段视频
  → 技术 QC（ffprobe / 解码 / 时长 / 音轨）
  → 时间线预演
  → 整集拼接
```

这就是即梦短剧工作室「3-5 关键帧 → AI 补全过渡帧」的同一套逻辑。你已经有 `end_frame` 槽位、`build_seedance.py` 的 `@ImageN` 协议、`shot_contract` 的六槽位，缺的只是「候选 → 选图 → 提交任务 → 轮询 → 回填」这四步的 UI 和 API。

如果成品形态是漫剧 / 动态漫而不是真人短剧，这套闭环更成立：关键帧就是成片主体，视频模型只负责运镜、口型和氛围；资产一致性的权重要再提高一档。

### 一致性怎么保证

不要指望「提示词写得更细」。按 `cast_lock.py` 的 L1-L4 杠杆执行：

1. **L1 参考图**：每个角色一张母图 + 三视图；每镜把主图作为 `@ImageN` 送进 Seedance。
2. **L2 族裔簇 + 画风卡**：中文国漫簇显式在前，避免英文骨相词把脸拉成欧美。
3. **L3 反漂移账**：只给人和门看，不进模型提示词。
4. **L4 逐器官**：只用于角色之间区分，配额 ≤3。

再加两条工程手段：
- **同一角色的所有镜头共享同一个 `subject_id` 和同一组参考图哈希**，图换了就标 stale。
- **段内首尾帧来自同一张关键帧谱系**，不允许 A 镜用 B 角色的母图。

---

## 7. 成本模型（必须先重写预算门）

官方刊例价（火山方舟，2026-11-19，16:9，5 秒输出，不含输入视频）：

| 模型 | 480p | 720p | 1080p | 4K |
|---|---|---|---|---|
| Seedance 2.5（元/秒） | 0.67 | 1.51 | 3.74 | 6.03 |
| Seedance 2.5 flash（元/秒） | 0.44 | 0.99 | 不支持 | 不支持 |
| Seedance 2.0（元/秒） | 0.46 | 0.99 | 2.48 | 5.05 |

### 单集 90 秒的实际账单

| 项目 | 720p | 1080p | 4K |
|---|---|---|---|
| 视频（90 秒） | 135.9 | 336.6 | 542.7 |
| 关键帧 + 资产（约 40 张 × 0.30） | 12.0 | 12.0 | 12.0 |
| TTS（约 500 字） | ~0.03 | ~0.03 | ~0.03 |
| **单集合计** | **~148** | **~349** | **~555** |
| 20 集 | ~2,960 | ~6,980 | ~11,100 |
| 20 集 + 30% 返工 | ~3,848 | ~9,074 | ~14,430 |

对比现在 `producer.py` 的估算：视频 0.25 元/秒、图片 0.15 元/张 → 单集约 28.5 元。**1080p 实际是旧估算的 12 倍，720p 是 5 倍。**

### 预算策略

- **默认 720p**：手机端分发足够，成本可控。
- **1080p 只给 hero shot**：片头、片尾、封面、关键反转。
- **480p 只做预演**：animatic 用静帧 + 480p 草稿，确认后再出 720p/1080p。
- **单集硬上限**：默认 200 元，可在项目设置里改；超限必须二次确认。
- **每次付费动作前展示报价**：复用现有 `producer` 工单 + `confirm_token`，但单价从真实价目表读，不写死。
- **成本台账**：`costs` 表按 job 记账，`settled` 与 `unsettled_est` 分开；失败/取消按已知用量估算，不猜。

---

## 8. 分阶段实施

按「每周有可验收产物」切，不按技术层切。

### P0 止血与地基（3-5 天）

- `git init` + 基线提交（当前 80,750 行 Python 无版本控制，这是第一风险）。
- `pyproject.toml` + `uv` + Python 3.12；锁哈希；`exclude-newer = P7D`。
- 密钥迁出 `studio_config.json`：轮换文本/图像两个 Key，写入 `.env`（`.gitignore`）或 OS keyring；配置里只留引用。
- 删除根目录的 `studio.err.log` / `studio.log` 等运行日志；跑 `scripts/clean_workspace.py` 复核。
- 加 `ruff` + `pytest` + `vitest` 一键脚本；把 5 个存量红项登记为已知基线，不许静默。
- **验收**：`uv run pytest` 与基线一致；`git log` 有首个提交；`git grep` 搜不到明文 Key；根目录只剩核心目录。

### P1 状态层与任务收口（2 周）

- SQLite WAL + `busy_timeout=5000` + 单写线程；建 §5 的 8 张表。
- 统一 `jobs` worker：按 kind 并发（沿用 `kind_concurrency`）、heartbeat、attempts、幂等键。
- `pipeline_run` / `episode_plan_jobs` / `task_tracker` 三套语义逐条映射：SSE 事件、`request_id` 取消、崩溃恢复、成本估算。
- 媒体提交前查 `idempotency_key`，提交后存 `provider_task_id`；重试先查任务，不重复下单。
- **验收**：在「分集规划中 / 剧本生成中 / 视频提交后」三个点 kill 进程，重启后都能续跑；付费调用零重复。

### P2 新 API 与新前端主干（3 周）

- `app/` FastAPI 骨架，六个 router；Pydantic schema 作为唯一契约；`openapi-typescript` 生成前端类型。
- 新前端三屏：项目台、创作台、放映厅；TanStack Router + Query；旧前端继续跑旧端口。
- 先迁「项目列表 / 集状态 / 剧本生成 / 分镜 / 资产 / 媒体任务」六条主链，覆盖 80% 交互。
- **验收**：从新建项目到生成 1 段视频，全程只走新 UI；旧 UI 同时可用；同一操作两边结果字节一致（golden diff）。

### P3 质量工作流（3 周）

- 关键帧候选：每镜 2-4 张，点选主图，候选进 `candidates` 表。
- 段视频提交：首尾帧 / 多参考图 / 参考音频三种模式，按 `video_model` 分派。
- animatic 时间线：静帧 + TTS + 字幕，拖拽调序，时长自动对齐。
- 单镜返工：只重编这一镜、只重生成这一镜；段级 `--changed-only` 下沉到镜级。
- `ark_client.py`：Seedream / Seedance 任务制，模型名配置化，不写死。
- 预算门重写：真实价目表 + 单集上限 + 报价确认。
- **验收**：90 秒单集端到端产出；单镜返工不重跑整集；成本预估与账单偏差 < 5%。

### P4 成品打磨（2 周）

- 音频 A/B：Seedance 原生音频 vs CosyVoice2/SeedAudio + 口型对齐；按盲测选默认。
- 响度 -14 LUFS、24fps 统一、字幕烧录 / SRT、色温与对比统一。
- 封面、标题、简介、分集钩子文案生成。
- **验收**：3 集、3 人盲评；一致性 / 可看性 / 钩子强度 ≥ 4/5；发布级 MP4 可直接上传。

### P5 打包（1 周，可选）

- Tauri 2 + PyInstaller sidecar（50-70MB），或继续本地 Web + 一键启动脚本。
- 托盘、自动启动后端、日志目录、备份。
- **验收**：干净 Windows 机器安装即用，不需要装 Python。

**总工期诚实估算**：全职单人 10-12 周；有强 AI 辅助且严格守范围 6-8 周。任何声称「两周改完」的方案都在骗你——光是 149 个端点的双轨迁移和 1,958 个测试的回归就不是两周。

---

## 9. 明确不做

1. **不重写门禁与编译器**：`drama_core` / `quality_score` / `shot_contract` / `build_h3` / `build_seedance` 是资产，不是债。
2. **不上 LangGraph / LiteLLM / Temporal / DBOS**：单用户线性流水线，收益为负；需要时再按「翻转条件」加。
3. **不做多用户 / SaaS / 权限 / 计费**：单用户单场景，别引入租户模型。
4. **不做 3D 导演台 v1**：Three.js + 机位 + 轨迹是大工程，不是当前质量瓶颈；关键帧 + 预演已经能拿到 80% 收益。
5. **不做 4K 全片**：720p 是分发常态，1080p 给 hero shot，4K 只做封面。
6. **不删测试**：1,958 个用例是改造期间唯一的安全绳；红项要登记，不许静默。
7. **不把 CLI 当用户入口**：CLI 降级为内部调试工具，用户入口只有三个屏幕。

---

## 10. 需要你拍板的四件事

| # | 决策 | 选项 | 建议 |
|---|---|---|---|
| 1 | 画幅 | 16:9 横屏 / 9:16 竖屏 / 双画幅 | 若目标是抖音/快手/小程序，**默认 9:16**，16:9 作为可选。注意 `asset_prompt.py` 把「16:9 横构图」写死在母图提示词里，改画幅不是改一个参数，要改构图规则与资产比例 |
| 2 | 单集时长 | 90 秒 / 120-180 秒 | v1 保持 90 秒；`target_seconds` 已可配置，先别同时改画幅和时长 |
| 3 | 单集预算 | 720p ~148 / 1080p ~349 | **默认 720p + hero shot 1080p**，单集上限 200 元 |
| 4 | 是否做桌面壳 | 本地 Web / Tauri 2 | 先本地 Web；P4 成片稳定后再包 Tauri，别在 P0 就陷进 PyInstaller |

---

## 11. 与仓库内旧方案的分歧

`docs/webapp-jimeng-plan-2026-11-21.md` 的结论是「只上两个外部件：LiteLLM + LangGraph 1.x」。本方案不采纳，理由是可验证的事实，不是口味：

| 旧方案 | 本方案 | 证据 |
|---|---|---|
| LiteLLM 做网关 | 不上，自写 300 行 providers | 2026-03-24 与 2026-10-21 两次 PyPI 投毒；载荷偷 `.env` LLM Key；本项目密钥明文 |
| LangGraph 做运行时 | 不上，SQLite `jobs` + worker | 线性流水线；LangGraph 无工具调用幂等；你的副作用是付费视频 |
| 三套任务系统 → LangGraph | 三套 → 一张 `jobs` 表 | 语义保全清单更短，迁移风险更低 |
| 未提关键帧 / 候选 / 预演 | 作为 P3 核心 | 即梦 2026-10-26 短剧工作室的主打就是 3D 导演台、智能预演、单镜重拍 |
| 未提成本重估 | 先重写预算门 | 旧 `producer.py` 0.25 元/秒，1080p 实际 3.74 元/秒，低估 12 倍 |

旧方案里「换 Seedream / Seedance」的判断是对的；错在把两个框架当成质量杠杆。**质量杠杆是模型 + 工作流，不是编排框架。**

---

## 12. 参考来源

- 火山方舟 Seedance 2.5 模型详情与限制：https://console.volcengine.com/ark/region:cn-beijing/model/detail?name=doubao-seedance-2-5
- 火山方舟视频生成任务 API（首尾帧 / 多参考 / duration）：https://docs.volcengine.com/docs/ark/create-video-generation-task-api?lang=zh
- 火山方舟模型价格（Seedance 2.5 各分辨率元/秒、Seedream 5.0 Pro 元/张）：https://ark.volcengine.com/region:cn-beijing/docs/model-pricing
- 即梦短剧工作室产品手册：https://jimeng.jianying.com/tutorials/drama-studio/product-manual
- 即梦短剧工作室上线报道（DreamScript / DreamShot / 3D 导演台 / 智能预演 / 单镜重拍）：https://36kr.com/p/4053455559627651
- Seedance 2.5 发布信息（2026 年中，模型版本 260628，4-30 秒，50 参考素材）：https://www.seedance.tv/zh/seedance-2-5
- LiteLLM 2026-03 供应链事件：https://docs.litellm.ai/blog/security-update-march-2026
- LiteLLM 2026-10 供应链事件：https://www.litellm.ai/blog?post=security-incident-oct-21-2026
- PyPI 对 LiteLLM / Telnyx 投毒的事件报告与依赖冷却建议：https://blog.pypi.org/posts/2026-04-02-incident-report-litellm-telnyx-supply-chain-attack/
- LangGraph 1.0 发布（2025-10）：https://blog.langchain.com/langchain-langgraph-1dot0/
- 「checkpointed state ≠ durable execution」的生产复盘：https://maketocreate.com/durable-execution-for-ai-agents-temporal-vs-restate-vs-inngest-2026/
- Pydantic AI 概览（类型化、结构化输出、durable 引擎集成）：https://pydantic.dev/docs/ai/overview/
- Tauri 2 + PyInstaller sidecar 体积对比：https://v2.tauri.app/
- 2026 视频模型横评（Seedance 2.5 / Wan 3.0 / Kling 3.0 的画质、提示词还原与单价）：抖音实测视频，见搜索结果 `seedance2.5 可灵3.0 对比`

---

## 附：一句话总结

**把「让豆包替我跑」换成「让我自己盯着三块屏幕跑」，用 SQLite 换掉三套文件任务系统，用官方 Seedance 2.5 / Seedream 5.0 Pro 换掉转售链，用关键帧 + 候选 + 预演换掉盲盒出片；Agent 框架和 LLM 网关都不上，钱花在模型和返工粒度上。**
