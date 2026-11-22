# 技术栈选型与 Web 应用化完整方案

日期：2026-11-22
状态：修订版，取代 `docs/skill-to-webapp-plan-2026-11-22.md`
原则：所有数字来自当前仓库实测；技术选型只看收益、成本和风险，不做"新框架收集"。

> 实施更新（2026-11-22）：运行时固定 **Python 3.13**，不是本文初稿写的 3.15。本机 3.15 + 项目内 venv 新建 SQLite 时 `CREATE TABLE` 静默不落盘，已用 3.13 外部解释器 + `.venv/Lib/site-packages` 验证可写；入口统一为 `scripts/python.ps1`。契约生成改用 **openapi-typescript 6.7.6 + openapi-fetch 0.17**，因为 `@hey-api/openapi-ts 0.99` 与 TypeScript 7 不兼容（`ts.SyntaxKind` undefined）。P4 的 React Hook Form / TanStack Router / Playwright 尚未全部接入。

---

## 0. 直接回答

**主技术栈不需要换血，需要换骨。**

| 层 | 结论 | 动作 |
|---|---|---|
| 后端 | **不换** | Python 3.15 + FastAPI + Pydantic 继续，补 settings/SSE/retry/auth 库 |
| 前端 | **不换** | React 19 + Vite 8 + TS 7 + Tailwind 4 + shadcn + TanStack Query 继续，补 Router/表单/表格/图表 |
| 数据库 | **不换引擎，换访问层** | SQLite 继续；裸 `sqlite3` → SQLAlchemy 2 + Alembic |
| 进程模型 | **换** | API 进程内线程 → API + 独立 worker + SQLite lease |
| 契约/路由/测试 | **换** | OpenAPI + Hey API / TanStack Router / Testing Library + Playwright |

- **不换**：Python 3.15.2 + FastAPI 0.165 + Pydantic 2.14 + SQLite + React 19 + Vite 8 + TypeScript 7 + Tailwind 4 + shadcn/Radix。这套底座已经在新版本区间，换掉任何一个都是负收益。
- **换 4 个自研层**：裸 `sqlite3` 查询层换 SQLAlchemy 2 + Alembic；手写 JSON 契约 + 2,020 行 `client.ts` 换 FastAPI `response_model` + OpenAPI + Hey API 代码生成；`URLSearchParams` 手写路由换 TanStack Router；源码字符串测试换 Testing Library + Playwright。
- **重写 1 个任务层**：API 进程内线程换独立 worker + SQLite lease（约 600 行自研）。没有现成 SQLite 队列同时提供 lease、心跳、取消、幂等；Celery/RQ/Dramatiq 要 Redis，Huey 的 SQLite 存储缺这些语义。这里保留自研是权衡，不是偷懒。
- **补 9 类成熟件**：`pydantic-settings`、`itsdangerous` + `argon2-cffi` + `slowapi`、`Zustand`、`React Hook Form + Zod`、`TanStack Table`、`Recharts`、`Playwright`、`Litestream`、`Caddy`；替换层另引入 `sse-starlette`、`tenacity`。每一个都对应一个已存在的缺口，不是增加花样。
- **拒绝 6 类诱惑**：Django/DRF、Litestar、Node/Go 重写后端、Next.js、Postgres + Redis 队列、LangGraph 接管主流程。理由在 §4，全部量化；完整拒绝清单见 §3.4。
- **路线**：标准路线 **12-14 周**上线单机 Web；快速路线 7-8 周（保留技术债）；完整生产 15-18 周。
- **交付形态**：单机 Web（浏览器访问），保留现有项目台/创作台/分镜/资产/导出；新增登录、任务中心、门禁面板、管理台；PowerShell 启动脚本退役。
- **不做（v1）**：多租户、SaaS 计费、分布式消息队列、移动端原生 App、公网多用户；触发条件见 §3.5。

一句话：**业务引擎逻辑不动，基础设施换成行业标准件。**

---

## 1. 现状技术栈审计

### 1.1 后端

| 层 | 现状 | 版本/体量 | 判断 |
|---|---|---|---|
| 语言 | Python | 3.15.2 | 保持 |
| Web 框架 | FastAPI | 0.165.0 | 保持 |
| 数据校验 | Pydantic | 2.14.4 | 保持 |
| ASGI | Uvicorn | 0.54.0 | 保持，生产锁单 worker |
| HTTP 客户端 | httpx | 0.28.1 | 保持 |
| 图像 | Pillow | 13.0.0 | 保持 |
| JSON 修复 | json-repair | 0.64.9 | 保持 |
| 数据库 | 裸 `sqlite3` + WAL | 2 张表、389 行 `db.py` | 可保留引擎，访问层要换 |
| 迁移 | 无，`CREATE TABLE IF NOT EXISTS` | 0 | 必须补 |
| 任务 | 自研 `TaskManager` 线程 + SQLite 台账 | 258 行 | 语义要重写，框架不必换 |
| SSE | 自研 `StreamingResponse` | 约 10 个流式端点 | 换 `sse-starlette` |
| 重试 | 手写 `for attempt in range(3)` | 无退避 | 换 `tenacity` |
| 配置 | Pydantic + JSON 文件 | `server/config.py` | 项目配置保留，应用环境变量补 `pydantic-settings` |
| 认证 | 无 | 0 | 必须补 |
| API 契约 | 102 个路由，`response_model=0` | OpenAPI 实际是空壳 | 必须补 |
| 异步 | 99 个 `async def`，30 个 `def`；DB 调用是同步 `sqlite3` | 事件循环会被阻塞 | SQLAlchemy async 或线程池 |

### 1.2 前端

| 层 | 现状 | 版本/体量 | 判断 |
|---|---|---|---|
| 框架 | React | 19.3.1 | 保持 |
| 构建 | Vite | 8.3.5 | 保持 |
| 语言 | TypeScript | 7.0.2，strict | 保持 |
| 样式 | Tailwind 4.3 + shadcn/Radix | 37 个运行时依赖 | 保持 |
| 服务端状态 | TanStack Query | 5.108.2 | 保持 |
| 路由 | 无，`view=` + `drama=` 查询参数 | 3 个视图 | 换 TanStack Router |
| 本地状态 | 自研 reducer | `novelFlow.ts` 3,672 行 | 拆，不换 XState |
| 表单 | 手写 state | 无表单库 | 新表单用 RHF + Zod |
| 表格 | 自研 | 无表格库 | 大表用 TanStack Table |
| API 客户端 | 手写 `client.ts` | 90 个方法、2,020 行 | 换 OpenAPI 生成 |
| 类型 | 手写 `types/index.ts` 22KB + 生成的 `api.generated.ts` 7KB + 手写 JSON schema 19KB | 3 套类型 | 收敛成 1 套 |
| 测试 | Vitest，26 文件、10,616 行、731 用例；0 个 Testing Library、48 处 `renderToString`、33 处 `readFileSync` | 大量源码字符串断言 | 补真实 DOM + E2E |
| 图表 | 无 | 0 | 管理台用 Recharts |

### 1.3 工程与部署

| 项 | 现状 | 判断 |
|---|---|---|
| 依赖管理 | `server/requirements.txt` 8 个包；前端 pnpm 10.33 | Python 换 `uv` + lockfile |
| 版本控制 | 无 `.git` | P0 必须先补 |
| 部署 | `start_studio.ps1` 动态选口 + 打开浏览器 | 换 Docker Compose |
| 反向代理/TLS | 无 | 公网暴露时 Caddy |
| 备份 | 无 | Litestream 或 cron `.backup` |
| 日志 | 文件 `studio.log` / `studio.err.log` | 改 stdout + 结构化 |
| CI | 无 | 补 `uv run` + `pnpm` + Playwright |

---

## 2. 选型原则

1. **引擎不换，基础设施换。** `scripts/` 里 60,576 行判据、编译器、门禁是护城河；它们只改接口，不重写。
2. **单用户优先。** 不为"可能的多用户"提前引入 Redis、Postgres、消息队列。每个分布式组件都要多一个容器、多一类故障。
3. **单一真源。** 类型只能有一个源头：Pydantic → OpenAPI → TS。禁止再维护第三套 JSON schema。
4. **买通用，造核心。** 认证、迁移、SSE、重试、路由、测试用成熟件；分镜契约、门禁、提示词规则自己造。
5. **每个新依赖必须满足一条**：替换 ≥200 行自研代码，或消除一类确定的 bug，或让一类测试从"字符串断言"变成真实行为。否则不加。

---

## 3. 选型矩阵

### 3.1 保留不动

| 层 | 选择 | 理由 |
|---|---|---|
| 后端语言/框架 | Python 3.15 + FastAPI + Pydantic | 60,576 行引擎和 1,361 个通过测试都在 Python；FastAPI 的 OpenAPI、异步、SSE 能力足够 |
| 数据库引擎 | SQLite WAL | 单用户单写者，WAL 已够；44MB 项目数据 + 2 张状态表，不需要 Postgres |
| 前端框架 | React 19 + Vite 8 + TS 7 | 44,351 行 UI 已成型；构建秒级；没有 SSR 需求 |
| UI 体系 | Tailwind 4 + shadcn/Radix | 已是 2026 主流组合；换组件库等于重做视觉 |
| 服务端状态 | TanStack Query 5 | 缓存、重试、失效、乐观更新都现成；不换 SWR/Redux Query |
| 业务引擎 | `drama_core`、`build_h3`、`shot_contract`、门禁、`prompt_rules` | 判据是产品差异，不是基础设施 |
| 媒体适配 | 自研 `ProviderRouter`、ComfyUI 客户端、剪映导出 | 268 行覆盖当前 provider；LiteLLM 太重，视频任务 API 也不标准 |
| 前端测试运行器 | Vitest 5 | 快、与 Vite 同源；只补 DOM/E2E，不换 Jest |

### 3.2 替换自研层

| 自研层 | 现状 | 换成 | 为什么 | 工期 |
|---|---|---|---|---|
| DB 访问 | 裸 `sqlite3`，2 表，无迁移 | **SQLAlchemy 2 async + aiosqlite + Alembic** | 8 张表后 `CREATE IF NOT EXISTS` 必然漂移；33 个调用点、3 个 import 点，改造成本可控；解决 async 路由里同步 DB 阻塞事件循环 | 1-1.5 周 |
| API 契约 | 手写 JSON schema + 90 方法 `client.ts` + 3 套类型 | **FastAPI `response_model` + OpenAPI + `@hey-api/openapi-ts`** | 102 个路由 0 个 response_model，契约靠人手同步；生成后类型、SDK、TanStack Query hooks、Zod 全从一处出 | 2-3 周 |
| 路由 | `view=` / `drama=` 查询参数 | **TanStack Router 1.x** | 项目作用域 URL、深链、刷新恢复、类型安全；与 TanStack Query 同族 | 0.5-1 周 |
| 测试方式 | 源码字符串 + `renderToString` | **Testing Library + jsdom + MSW + Playwright** | 731 个用例里大量 `readFileSync`/`renderToString`，改代码就红、真坏却不一定红；需要真实 DOM 与浏览器流 | 1.5-2 周 |
| SSE | 自研 `StreamingResponse` 拼帧 | **sse-starlette 3.x** | 自动 ping、断线重连、`Last-Event-ID`；少一类手写协议 bug | 2 天 |
| 重试 | 手写 3 次循环，无退避 | **tenacity 9.x** | 指数退避、jitter、按异常类型重试；付费调用不重复 | 1 天 |
| 任务执行 | API 进程内线程 + 协程表 | **独立 worker 进程 + SQLite lease（约 600 行自研）** | 崩溃可续、重启可续、取消可落库；不引入 Redis。没有现成 SQLite 队列同时提供 lease/心跳/取消/幂等，Huey 的 SQLite 存储也不够 | 1 周 |
| 启动/部署 | PowerShell 动态端口 | **Dockerfile + Compose + Caddy** | 固定入口、可复现、可远程；动态端口是桌面时代产物 | 1 周 |

### 3.3 新增成熟件

| 能力 | 选择 | 用在哪 | 为什么 | 工期 |
|---|---|---|---|---|
| 应用配置 | **pydantic-settings 2.x** | `.env`、密钥、端口、数据目录 | 类型化环境变量，启动即校验；项目级 JSON 配置保留 | 1 天 |
| 认证 | **itsdangerous 2.x + argon2-cffi + slowapi** | 单用户登录、Cookie、登录限流 | 单用户不需要 `fastapi-users` 的用户表/注册/OAuth；三件套约 150 行 | 3-5 天 |
| 本地 UI 状态 | **Zustand 5.x** | 面板、选中集/镜、当前任务 | 比自研 reducer 少样板；只接管 UI 状态，不接管流程状态 | 2 天 |
| 表单 | **React Hook Form 7 + Zod 4** | 项目创建、设置、资产编辑 | 非受控表单性能好；Zod 可直接用 OpenAPI 生成的 schema | 3-5 天 |
| 大表 | **TanStack Table 8.x** | 资产库、镜头表、成本表 | 排序/筛选/列可见性/虚拟化现成；headless，不绑 UI | 3 天 |
| 图表 | **Recharts 3.x** | 管理台成本/进度 | React 19 兼容；比手写 SVG 省一周 | 2 天 |
| 浏览器测试 | **Playwright（当前稳定版）** | 8 条关键流 | 真浏览器、真下载、真 SSE；源码断言替代不了 | 1 周 |
| SQLite 备份 | **Litestream 0.3.x** | 持续复制 DB 到本地/S3 | 比 cron `.backup` 少丢数据；单二进制 sidecar | 0.5 天 |
| TLS/反代 | **Caddy 2.x** | 公网/局域网 HTTPS | 自动证书、配置短；Nginx 也行，但 Caddy 更省事 | 0.5 天 |

### 3.4 拒绝更换

| 诱惑 | 换的成本 | 换来的收益 | 结论 |
|---|---|---|---|
| Django + DRF | 102 路由重写、10-12 周；同步模型与 SSE 不匹配 | 自带 admin/ORM | 拒绝。admin 可用 `sqladmin` 另补，不值得重写 |
| Litestar | 102 路由重写、2-3 周；生态和团队熟悉度低 | 微基准更快 | 拒绝。单用户下性能不是瓶颈 |
| Node/Go 重写后端 | 60,576 行、1,361 测试、门禁 parity；3-6 个月 | 统一语言 | 拒绝。收益是审美，成本是重造护城河 |
| Next.js / SvelteKit | 44,351 行 UI 重写、4-6 周；多一个 Node 服务 | SSR、文件路由 | 拒绝。本地单用户不需要 SSR |
| Postgres | 迁移 1-2 周、多一个容器、备份/升级 | 并发写、SQL 能力 | 拒绝 v1。单写者 SQLite WAL 足够；多用户再上 |
| Redis + Celery/RQ/Dramatiq | 多 2 个容器、1-2 周；任务状态双写 | 分布式 worker | 拒绝 v1。单机 worker + SQLite lease 已够；并发 >2 再上 |
| LangGraph 接管主流程 | 2-3 周改造 + 调试成本；与 jobs/checkpoint 重复 | 多 Agent 图编排 | 拒绝 v1。主流程是确定性文件契约，不是自由 Agent；评审子图以后可加 |
| XState 重写流程 | 3-4 周；3,672 行 reducer 迁移 | 状态机可视化 | 拒绝 v1。先拆 reducer，状态 bug 仍多再评估 |
| GraphQL | 2-3 周；单客户端无收益 | 按需取数 | 拒绝。REST + SSE 足够 |
| `fastapi-users` | 用户表、注册、OAuth 全套；单用户用不上 | 多用户认证 | 拒绝 v1。多用户再换 |
| LiteLLM | 重依赖、代理层、成本追踪；视频任务不标准 | 100+ provider | 拒绝 v1。268 行 ProviderRouter 够用 |
| MUI/Chakra | 视觉重做、44K 行迁移 | 组件齐全 | 拒绝。Tailwind + shadcn 已是当前体系 |

### 3.5 条件性更换（触发再换）

| 触发条件 | 换什么 | 不提前换的理由 |
|---|---|---|
| 真的做公网多用户/SaaS | Postgres + `fastapi-users` + Redis 队列 | 现在没有租户、计费、权限需求；提前上=多 3 个容器和一套迁移 |
| 同时跑 >2 个重型媒体任务 | Dramatiq 或 RQ + Redis | 单 worker 串行足够；视频任务本身就是分钟级，排队不影响 |
| 素材放到远程/多机 | S3/OSS + 签名 URL | 本地 44MB 项目目录够用；远程存储增加一致性复杂度 |
| 引入多 Agent 评审/分支 | LangGraph 子图 | 主流程是确定性契约；只有评审需要图编排 |
| 放映厅需要 HLS/字幕/章节 | Vidstack | v1 原生 `<video>` 够用；播放器是 P5 的事 |
| 提示词回归超过 100 条 | Promptfoo | 现在金样例 + pytest 够；Promptfoo 适合规模化评测 |
| JSON 结构化输出变多 | Instructor | 当前多数输出是长文/槽位，不是简单 JSON；`json_repair` 够用 |

---

## 4. 为什么主栈不换：量化账

| 方案 | 一次性成本 | 持续成本 | 收益 | 判决 |
|---|---|---|---|---|
| 保持 Python/FastAPI | 0 | 低 | 引擎、测试、门禁全部复用 | **采用** |
| Django/DRF | 10-12 周 | 中（同步、SSE 补丁） | admin/ORM | 拒绝 |
| Litestar | 2-3 周 | 低 | 微基准 | 拒绝 |
| Node/Go 后端 | 3-6 个月 | 高（双语言） | 统一语言 | 拒绝 |
| Next.js | 4-6 周 | 中（Node 服务） | SSR | 拒绝 |
| Postgres | 1-2 周 | 中（容器/备份） | 并发 | 拒绝 v1 |
| Redis 队列 | 1-2 周 | 中（容器/双写） | 分布式 | 拒绝 v1 |
| LangGraph | 2-3 周 | 高（抽象/调试） | 图编排 | 拒绝 v1 |
| XState | 3-4 周 | 中（学习/迁移） | 状态机 | 拒绝 v1 |

**结论**：主栈已经是 2026 的主流组合，真正缺的不是"更好的语言/框架"，而是**迁移、契约、认证、任务、测试**这五个基础设施层。换语言是把 60K 行资产重造一遍，换基础设施才是把钱花在缺口上。

---

## 5. 目标技术栈

| 层 | 选择 | 版本 | 角色 |
|---|---|---|---|
| Python | CPython | 3.15.2（Docker 锁定；若关键依赖无 3.15 wheel 回退 3.13） | 运行时 |
| 包管理 | uv | 0.11.2 | 依赖 + lockfile + 虚拟环境 |
| Lint/格式 | ruff | 最新稳定 | Python 统一 lint/format |
| 类型检查 | pyright | 最新稳定 | 新代码 basic/strict；legacy `engine/` 逐步收紧 |
| Web | FastAPI | 0.165.x | API + OpenAPI |
| ASGI | Uvicorn | 0.54.x | 单 worker；worker 独立进程 |
| 校验 | Pydantic | 2.14.x | 请求/响应/配置 |
| 配置 | pydantic-settings | 2.x | `.env` 类型化 |
| DB | SQLite 3 + WAL | 系统内置 | 状态库 |
| ORM/迁移 | SQLAlchemy 2 async + aiosqlite + Alembic 1.x | 2.x / 1.x | 模型 + 迁移 |
| 任务 | 自研 worker + SQLite lease | 新写约 600 行 | 持久任务 |
| SSE | sse-starlette | 3.x | 事件流 |
| 重试 | tenacity | 9.x | Provider/网络重试 |
| 认证 | itsdangerous + argon2-cffi + slowapi | 2.x / 23+ / 0.1.x | 单用户会话 |
| 日志 | stdlib logging + JSON formatter | 内置 | stdout |
| 前端 | React + Vite + TypeScript | 19.3 / 8.3 / 7.0 | SPA |
| 样式 | Tailwind + shadcn/Radix | 4.3 / 当前 | UI |
| 路由 | TanStack Router | 1.x | 项目作用域 URL |
| 数据 | TanStack Query | 5.x | 服务端状态 |
| 本地状态 | Zustand | 5.x | UI 状态 |
| 表单 | React Hook Form + Zod | 7.x / 4.x | 表单 + 运行时校验 |
| 表格 | TanStack Table | 8.x | 资产/镜头/成本表 |
| 图表 | Recharts | 3.x | 管理台 |
| API 客户端 | @hey-api/openapi-ts | 最新稳定 | 类型/SDK/Query hooks/Zod |
| 单测 | Vitest + Testing Library + jsdom + MSW | 5.x / 16.x / 最新稳定 / 2.x | 组件/交互 |
| E2E | Playwright | 最新稳定 | 关键流 |
| 部署 | Docker + Compose + Caddy + Litestream | 最新稳定 | 单机 Web |

---

## 6. 目标架构

```
浏览器（项目台 / 创作台 / 放映厅 / 管理台）
   │  TanStack Router + Query + SSE
Caddy（可选 TLS / 反代）
   │
FastAPI（api/：projects / source / plan / script / storyboard / assets / render / jobs / admin）
   │  Pydantic response_model → OpenAPI → Hey API
SQLAlchemy async ── SQLite WAL（projects / episodes / artifacts / jobs / gates / costs / prompts）
   │
Worker 进程（claim job → 执行 → 心跳/租约 → 完成/失败/取消）
   ├─ 创作节点：LLM（prompt_registry + knowledge selector）
   ├─ 门禁节点：drama_core.collect_diagnostics（八道门）
   └─ 媒体节点：Seedream / Seedance / ComfyUI
   │
engine/（原 scripts 纯逻辑：gates / compile / assets / export / providers）
   │
projects/<剧>/：原文、剧本、分镜、提示词、图片、视频
```

**关键变化**：API 不再自己跑长任务；API 只写 `jobs` 行，worker 认领并执行；SSE 只读 `job_events`。这样刷新、断线、重启、换 worker 都不丢任务。

### 6.1 目标目录

```
server/
  app.py                 # FastAPI 装配：CORS/异常/路由/健康检查
  api/                   # 路由，一域一模块：projects/source/plan/script/storyboard/assets/render/jobs/admin
  core/                  # settings、db session、security、sse、logging
  models/                # SQLAlchemy 模型
  schemas/               # Pydantic 请求/响应模型
  worker.py              # python -m server.worker
engine/                  # 从 scripts/ 迁入的纯业务逻辑（不 import server）
frontend/src/
  routes/                # TanStack Router 文件路由
  features/              # project/plan/script/storyboard/assets/render/admin
  api/generated/         # Hey API 输出，只读
  stores/                # Zustand UI 状态
alembic/                 # 迁移脚本
tests/                   # pytest：domain/api/integration/e2e
projects/                # 文件真源，不进 DB
```

边界：`engine/` 不 import `server/`；`server/api/` 不直接写 SQL，只调 repository/service；生成代码不改，业务封装在 `frontend/src/api/` 薄层。

---

## 7. 数据模型与契约

### 7.1 SQLAlchemy 模型（8 张表）

| 表 | 关键字段 | 说明 |
|---|---|---|
| `projects` | id, slug, name, root_path, target_seconds, ratio, video_model, created_at | 项目索引 |
| `episodes` | project_id, ep, status, source_spans_json, updated_at | 集状态 |
| `artifacts` | project_id, ep, kind, path, sha256, version, created_at | 产物索引 |
| `jobs` | id, type, project_id, ep, status, progress, idempotency_key, payload, result, error, attempts, lease_owner, lease_expires_at, cancel_requested, created_at, updated_at | 统一任务 |
| `job_events` | id, job_id, event_type, message, data, created_at | SSE 事件流 |
| `gates` | id, project_id, ep, gate, status, issues_json, artifact_sha, run_at | 门禁历史 |
| `costs` | id, job_id, provider, model, units, cny, settled | 成本台账 |
| `prompts` | id, version, system_prompt, user_template, updated_at | 提示词版本 |

`projects/` 仍是文件真源；DB 只存索引、状态、事件、成本。4K 视频不进库。

`prompts` 表只存版本化覆盖与金样例；内置 18 个 `prompt_id` 由代码 seed，禁止在 DB 里直接改生产提示词。

### 7.2 契约链

```
Pydantic response_model
   → FastAPI /openapi.json
   → 提交 openapi.json
   → @hey-api/openapi-ts 生成 types + sdk + TanStack Query hooks + Zod
   → frontend 直接 import
```

- 102 个路由当前 `response_model=0`，这是最大的契约缺口。P4 先给 UI 实际调用的约 70 个路由补 Pydantic 响应模型，P5 补齐其余保留的管理/内部路由；P5 会删掉桌面端点，所以验收按"保留路由 100%"，不追求数字仍是 102。
- 删除 `frontend/contracts/studio-api.schema.json`、`scripts/generate-contract-types.mjs`、`src/types/api.generated.ts`。
- 流式端点例外：保留手写 `EventSource`/fetch 流包装，因为代码生成器不擅长 SSE；但事件类型仍从 OpenAPI 的 `JobEvent` 模型生成。
- CI 增加 `openapi.json` 与生成代码的 diff 检查；契约漂移直接红。

### 7.3 任务状态机

`queued → running → succeeded / failed / cancelled`；`running` 带 `lease_expires_at`，worker 每 10 秒续租。进程崩溃后租约到期，任务回 `queued`，`attempts + 1`，超过 `max_attempts` 落 `failed`。付费调用用 `idempotency_key` 防重复。

流式 token 不走 API 直连转发：worker 按 100-200ms 批量写 `job_events`，SSE 按事件 `id` 续传。这样刷新/断线只补事件，不会每个 token 写一次 SQLite。

---

## 8. 三条路线

| 路线 | 范围 | 工期 | 代价 | 适合 |
|---|---|---|---|---|
| **快速** | P0 止血 + P1 断 skill + 门禁接线 + 真 jobs + 单用户登录 + Docker；保留裸 SQL、手写 client、查询参数路由、源码测试 | 7-8 周 | 技术债留到 v2：契约仍双源、SQL 无迁移、URL 不可深链、测试仍脆 | 只想先上线自己用 |
| **标准（推荐）** | 快速路线 + SQLAlchemy/Alembic + OpenAPI/Hey API + TanStack Router + Testing Library/Playwright + worker 进程 | 12-14 周 | 前期多 4-6 周全在基础设施，但后面每加一个功能都省时间 | 要长期维护、要产品化 |
| **完整** | 标准路线 + Seedream/Seedance 真实出片 + 关键帧候选 + 放映厅 + 成本重写 | 15-18 周 | 依赖外部 API 稳定性；需要真实账单验证 | 要端到端出片 |

**默认走标准路线。** 如果 8 周内必须上线，选快速路线，但把"契约双源、无迁移、无深链"写进 v2 欠账清单，不许当成已完成。

---

## 9. 分阶段执行（标准路线）

### P0 止血与基线（3-5 天）

1. `git init`，首个提交 + tag `pre-webapp`；`.gitignore` 补 `projects/`、`.studio/`、`.studio_workspace_state.json`、`.env`、`frontend/dist/`、`node_modules/`；把 `docs/` 从忽略里移出（设计文档要版本化），`skills/` 继续忽略到 P1 删除。
2. 轮换 `projects/2/studio_config.json` 里的非空 Key；迁 `.env`；`git grep` 确认无密钥。
3. 清理 Agent 残留：`.codeartsdoer` 12MB/1,165 文件、`.resultverify` 2.85MB/247、`.screenshots` 3.07MB/70、`.tmp` 11.2MB/231、`.laoli-ref` 1MB/31，合计约 30MB/1,700 文件；先进 `.tmp/legacy-archive/`。
4. 修 `.studio_workspace_state.json` 的测试残留路径。
5. `uv` 接管依赖：`pyproject.toml` + `uv.lock`，锁定 Python 3.15.2；`ruff` + `pytest` + `pnpm` 收敛到 `scripts/verify.ps1`（Windows 原生，不依赖 make）。
6. 记录基线：后端 `1361 passed / 205 failed / 110 errors / 279 skipped`；前端 `731 passed`；逐项写入 `docs/test-baseline.md`，并标出迁移中必须保留的 retained baseline。

**验收**：首个提交可回滚；根目录只保留核心目录；无密钥；基线可复现。

### P1 断 Skill 分发壳（1-2 周）

| 类别 | 删除/迁移 | 说明 |
|---|---|---|
| 分发壳 | `skills/` 7 份 SKILL.md、`PORTING.md`、`package_skill.py` 283 行、`release.py` 331 行、`verify_all.py` 484 行、`.install-manifest.json`、`.merkle-snapshot.json` | 先归档再删；Docker 镜像替代打包 |
| 文档一致性 | `check_consistency.py` 2,252 行；启动即读 `SKILL.md`，实测 `FileNotFoundError` | 删除文档侧 gate；只把少量业务不变量（时长、槽位、降级条件）抽成 pytest |
| 检查器 | `check_import_layers.py` 92 行 | 改造成 `scripts/check_layers.py`：入口 `server.app`，扫描 `engine/` + `server/`；不要连同分层检查一起删 |
| 编排壳 | `drama.py` 585 行、`pipeline_run.py` 1,500 行、`task_tracker.py` 852 行、`run_log.py` 609 行、`run_archive.py` 723 行、`e2e_budget.py` 400 行、`roundtable.py` 665 行、`studio_contract/dramas/workflow` 904 行 | 业务函数保留，编排入口删除 |
| 提示词 | 7 份 skill → 18 个 `prompt_id` | 每份 3 条金样例，迁移前后 diff |
| 文档 | 旧 4 份 plan（`webapp-jimeng`、`studio-rebuild`、`jimeng-transform-v2`、`skill-to-webapp`）→ `docs/archive/`；空 `PROJECT_GOALS.md` 删除 | 只留一份现行方案 |

**验收**：`rg -e "SKILL\.md" -e "package_skill" -e "check_consistency"` 只命中 archive；应用仍能创建项目、生成 1 集剧本。

映射口径：`drama-planner` → `episode_plan` / `outline_extraction`；`drama-writer` → `script_draft` / `script_refine` / `script_completeness` / `dialogue_spoken_refine`；`drama-assets` → `asset_character_extract` / `asset_scene_prop_extract` / `asset_image_prompt` / `style_visual_director`；`drama-storyboard` → `storyboard_card_director` / `segment_card_refine` / `combat_storyboard_addon` / `spectacle_storyboard_addon` / `seedance_compiler_rules`；`drama-producer` / `drama-editor` → 预算与导出规则（代码侧）；`drama-reviewer` → `judge_review` / `moderation_rules` / `moderation_physical`。合计 18 个。

### P2 技术底座（2-3 周）

1. **SQLAlchemy 2 async + Alembic**：把 `db.py` 389 行改为 models + repository；`jobs/job_events` 迁移到 Alembic 首版；容器 entrypoint 先跑一次 `alembic upgrade head`，api/worker 不各自迁移。
2. **独立 worker**：`python -m server.worker`，claim job + lease + heartbeat + retry + cancel；API 只写 job。
3. **pydantic-settings**：`.env` 管端口、数据目录、密钥、会话密钥；项目 JSON 配置保留。
4. **sse-starlette**：替换手写流；支持 `Last-Event-ID` 与 15 秒 ping。
5. **tenacity**：Provider 调用统一重试策略，指数退避 + jitter。
6. **uv/ruff/pyright**：新模块 strict，legacy `engine/` 先 basic、不强制；P3 迁移时逐步收紧。

**验收**：空库 `alembic upgrade head` 成功；强杀 worker（Windows `Stop-Process -Force` / Linux `kill -9`）后任务自动续跑；一个 LLM 任务从 API → worker → SSE 全程可见。

### P3 统一引擎 + 门禁（3-4 周）

1. 45 个测试文件、928 处 `studio_server.<fn>` 按意图分流：HTTP/路由行为 → `TestClient`；纯域逻辑 → 改 import `engine`；只测旧巨石内部实现的 → 删除或重写。0 collection error。
2. `GET /api/p/{id}/gates?ep=` 直接调 `drama_core.collect_diagnostics`；八道门 UI 可见，FAIL 阻断。
3. JSON 分镜 → `shot_contract` 适配器；`build_h3.render` 唯一 H3 编译器；3 集金样例逐字节 diff。
4. `references/` 做 knowledge selector；单次注入 8-12KB；不整包塞 prompt。
5. `llm_cache` 并入 ProviderRouter；把仍被使用的 SiliconFlow 调用抽成 `providers/siliconflow.py` 薄适配器，再退役 2,561 行巨石。
6. `scripts/` 当前 47 个被 Web 使用的模块迁到 `engine/` 包（P1 已删除的分发/编排壳除外）；删 9 处 `sys.path.insert`。

**验收**：一集只产一份 H3 提示词；门禁可阻断；`pytest` 无旧巨石引用。

### P4 API 契约与前端（3 周，契约生成可与 P3 后半并行）

**实施状态（2026-11-22）**：96 paths 已导出，所有 JSON 路由都有非空 response schema；核心域模型已命名（drama/hub/task/settings/health/auth/paid/prompt/style/dictionary）。`client.ts` 尚未删除、TanStack Router / RHF / Playwright 尚未接入，见 `docs/test-baseline.md` §5。

1. UI 实际调用的约 70 个路由补 `response_model`；生成 `openapi.json`；Hey API 生成 types/sdk/hooks/Zod；删手写 `client.ts` 90 方法。其余 32 个管理/内部路由在 P5 补完；P5 删除桌面端点后按保留路由计 100%。
2. TanStack Router 接管 `/p/{id}/...`；旧 `view=` URL 302 到新路由（用临时重定向，避免浏览器永久缓存）。
3. 前端拆分：`NovelFlowPage.tsx` 3,314 行、`novelFlow.ts` 3,672 行按阶段拆；Zustand 只管 UI 状态。
4. 新表单用 RHF + Zod；资产/镜头表用 TanStack Table；管理台加 Recharts 成本图。
5. 项目作用域 API v2；删全局 `active_project`；v1 兼容 2-3 周后删除。

**验收**：刷新任意集页面直达；90 个手写客户端方法归零；OpenAPI 生成代码可编译；两个项目并行不串台。

### P5 上线与安全（1.5-2 周）

**实施状态（2026-11-22）**：认证、路径约束、密钥脱敏、上传上限、Docker/Compose/Caddy 文件已落地；本机 Docker 引擎无法启动，容器未实构建；Playwright 未接入。登录默认关闭，启用时用 `scripts/set_auth_password.py --enable` 写正式 hash。

| 项 | 目标 |
|---|---|
| 认证 | 单用户登录；`itsdangerous` 签名 Cookie；`argon2` 哈希；`slowapi` 登录限流 |
| CORS | 同源部署；删 `allow_origins=["*"]` |
| 路径 | 统一 `resolve_under(root, rel)`；拒 `..` 与符号链接 |
| 密钥 | 设置接口只返回 `*_set: true`；Key 只存 `.env` |
| 桌面端点 | 删 `start_studio.ps1`、`studio_port.py`、restart / open-folder / 任意绝对路径 switch |
| 付费门 | 真实价目表 + 单集上限 + 二次确认 + `costs` 台账 |
| 上传 | 200MB/文件、MIME 白名单、临时目录隔离 |
| 部署 | Dockerfile 多阶段；Compose api + worker + Caddy + Litestream；`/api/health` |
| 契约 | 其余管理/内部路由补 `response_model`；删除桌面端点后按保留路由计 100% |
| 测试 | Playwright 8 条：登录、建项目、导入、规划、剧本、分镜、门禁阻断、导出 |

**验收**：干净机器 `docker compose up` 可用；未登录全 401；路径穿越 403；容器重启续跑。

### P6 完整生产（3-4 周，可后置）

1. `providers/ark.py`：Seedream 5.0 Pro + Seedance 2.5 任务制视频。
2. 关键帧候选：每镜 2-4 张；视频 2 候选；候选进 `artifacts`。
3. 放映厅：时间线、逐段播放、TTS/字幕预演；导出 MP4/SRT/剪映 ZIP。
4. 成本重写：`producer` 单价从真实价目表读，替换 0.25 元/秒旧估算；单集上限默认 200 元。
5. 音频 A/B：Seedance 原生 vs CosyVoice2；-14 LUFS、24fps、字幕。

---

## 10. 测试策略

| 层 | 工具 | 覆盖 |
|---|---|---|
| 纯域 | pytest | 门禁、契约、编译器、导出；不碰 HTTP/DB |
| API | pytest + TestClient | UI 实际调用的约 70 个路由；project 作用域；错误码 |
| 集成 | pytest + 临时 SQLite + worker | job 认领/续租/取消/重试/幂等 |
| 金样例 | pytest + fixtures | 3 集 H3 提示词逐字节 diff |
| 契约 | `openapi.json` diff | 生成代码过期即红 |
| 组件 | Vitest + Testing Library + MSW | 8 个核心组件：分镜卡、任务中心、门禁面板、资产表、设置、登录、路由、导出 |
| E2E | Playwright | 8 条关键流；含 SSE 断线重连 |
| 安全 | pytest | 未登录 401、路径穿越 403、CORS、Key 不返回 |

**停止条件**：`0 collection error`、`0 failed / 0 error`（skip 单列）、UI 70 路由契约 100%、8 条 E2E 绿、后端有效通过数 ≥ P0 记录的 retained baseline、前端保留用例全绿且 8 个核心组件有 DOM 测试。允许把纯源码断言替换为行为测试，但每删一条要在 `docs/test-baseline.md` 登记替换项，不许净减少覆盖。

---

## 11. 风险与止损

| 风险 | 触发 | 止损 |
|---|---|---|
| SQLAlchemy async + SQLite 锁 | `database is locked` | 单 worker；WAL + `busy_timeout=5000`；所有写短事务；API 只写 job 行，重活串行 |
| OpenAPI 补模型拖长 | 102 路由补不完 | 先补 UI 实际调用的 70 个；其余保留路由 P5 补；未补的暂用 `dict` 并标 TODO；桌面端点直接删，不补 |
| Hey API 生成噪音 | 生成文件巨大/难改 | 生成代码只读；业务封装在手写 `api/` 薄层；流式端点不进生成器 |
| Router 迁移破坏深链 | 旧链接 404 | 旧 `view=` 全部 302；保留 4 周；Playwright 回归 |
| Testing Library 与 Radix | jsdom 缺 `ResizeObserver`/`matchMedia` | `test/setup.ts` 补 polyfill；复杂交互交给 Playwright |
| 依赖加太多 | 启动/构建变慢 | 只加 §3.3 清单；每个新依赖必须在 PR 说明替换了什么 |
| Python 3.15 wheel 缺失 | 某个库装不上 | 先 `uv lock` 验证；关键库无 wheel 则 Docker 回退 3.13，代码不改 |
| greenlet/aiosqlite 3.15 兼容 | SQLAlchemy async 启动失败 | 回退 SQLAlchemy sync + FastAPI 线程池；DB 仍是同一套模型/迁移 |
| 工期超 | P2/P3 延期 | 切快速路线：砍 SQLAlchemy/Hey API/Router，先上线；欠账写清单 |

---

## 12. 需要拍板的四个默认

| # | 决策 | 选项 | 默认 |
|---|---|---|---|
| 1 | 路线 | 快速 / **标准** / 完整 | **标准**：12-14 周，基础设施一次到位 |
| 2 | DB 访问层 | 继续裸 SQL + 版本号 / **SQLAlchemy + Alembic** | **SQLAlchemy + Alembic**：8 张表后迁移是刚需 |
| 3 | API 契约 | 继续手写 client / **OpenAPI + Hey API** | **OpenAPI + Hey API**：102 路由 0 response_model 是最大缺口 |
| 4 | 部署边界 | **单机自托管** / 公网 | **单机自托管**：公网要额外做多用户、审计、限流 |

如果这四项无异议，执行顺序：P0 → P1 → P2 → P3 → P4 → P5，P6 后置。

---

## 13. 一句话总结

**不用换 Python、FastAPI、React、Vite、SQLite；要换的是四个自研基础设施：DB 访问、API 契约、路由、测试方式；任务层重写为独立 worker + lease。业务引擎逻辑不动，通用基础设施换成行业标准件，唯一保留的自研是 SQLite 持久任务——这才是"完整 Web 应用"的正确打开方式。**
