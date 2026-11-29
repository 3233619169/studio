# Novel Short Drama Studio

单用户短剧制作 Web 应用。FastAPI 提供 API 与静态前端，React SPA 负责工作台；`studio_core/` 承载打包后的确定性编译/校验/导出内核与 Pydantic v2 领域契约，`scripts/` 仅保留 6 个运维/门禁工具脚本与 PowerShell 启动脚本（业务兼容垫片已清零）。不是 Skill 包，也不是桌面壳。

## 架构

```
frontend/ (React 19 + Vite + Tailwind + shadcn)
        │  /api/*  +  SSE
server/  FastAPI + Pydantic v2（直接 import studio_core）
        ├── routers/        HTTP 契约
        ├── core/           业务编排、provider、pricing、task manager（含核心兼容垫片）
        ├── db/             SQLAlchemy 2 ORM + engines
        └── worker.py       独立任务 worker（SQLite lease）
studio_core/            成包领域/编译/校验/导出核心（contracts.py, compilers.py, storyboard_compiler.py 等）
scripts/                运维与门禁脚本（verify_all / check_import_layers / clean_workspace / export_openapi / studio_rules_lint / set_auth_password）与启动脚本
migrations/             Alembic
projects/               剧目真源与产物
frontend/dist/          构建产物，由 FastAPI 挂载
```

## 本地运行

```powershell
# 依赖（首次）
uv sync --python 3.13 --group dev

# 后端 + 已构建前端（推荐）
.\scripts\start_web.ps1

# durable worker：API 内置 supervisor 在心跳缺失时自动拉起（约 20s 内生效），
# 日志在 .studio/worker.log；start_worker.ps1 仅作为手动兜底
.\scripts\start_worker.ps1

# 前端开发
pnpm --dir frontend dev
```

Windows 上必须通过 `.\scripts\python.ps1` 或两个启动脚本运行后端。仓库内的 `.venv\Scripts\python.exe` 启动器在本机受文件写入限制，直接建 SQLite 表会得到空 schema；包装脚本使用仓库外的稳定解释器并注入 `.venv` 依赖。

## 数据库

- SQLite 文件：`<workspace>/.studio/studio.db`，WAL 模式。
- 生产升级：`.\scripts\python.ps1 -m alembic upgrade head`。
- `init_db()` 只做 additive 自愈（补 `lease_owner` / `lease_expires_at` / `attempts` / `cancel_requested`），不做破坏性变更。
- 任务表：`jobs`、`job_events`；worker 用 lease 领取，崩溃后租约过期可被其他 worker 接管。

## API 契约

```powershell
.\scripts\python.ps1 scripts\export_openapi.py
pnpm --dir frontend run api:generate
pnpm --dir frontend run api:check
pnpm --dir frontend run api:check:committed
```

- 契约文件：`frontend/contracts/openapi.json`。
- 类型：`frontend/src/api/schema.d.ts`（自动生成，勿手改）。
- 新代码统一用 `frontend/src/api/studioClient.ts` 的 `studioApi`；旧的 `client.ts` 已删除。
- 章节目录是物化视图：读 `GET /api/novel/chapters`，写只在导入时走
  `POST /api/novel/parse-chapters`；不要再让读接口重解析原著或重写切片。
  详见 `docs/chapter-catalog.md`。

## 测试与门禁

```powershell
.\scripts\python.ps1 -m pytest -q
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/python.ps1 scripts/check_import_layers.py
pnpm --dir frontend test
pnpm --dir frontend run build
.\scripts\python.ps1 scripts\clean_workspace.py
```

## 配置与安全

- `.env` 保存密钥，已被忽略；`.env.example` 是模板。
- 设置接口不回传明文 Key，只回 `has_api_key` / `has_image_api_key`。
- 路径访问统一走 `server/security.resolve_under`，拒绝绝对路径与 `..` 越界。
- 生产部署建议启用登录：
  ```powershell
  .\scripts\python.ps1 scripts\set_auth_password.py --enable
  ```
- Docker：`docker compose up --build`；Caddy 反代到 `api:8088`。

## 工作区卫生

根目录只保留核心目录与仓库文件。临时文件放 `.tmp/`，禁止根目录 `.bak-*` / `*.out` / `*.log`。任务结束运行 `scripts/clean_workspace.py`。
## 行为守则指针

AI 行为纪律统一见 `AGENTS.md`：§3 方案纪律（根治优先不打补丁、形态问题必须先指出、对标行业、结论带源）、§4 项目用途与业务概念、§5 代码与交流约定、§6 付费与危险操作红线、§7 提交纪律（基线干净、验证过才提交、一个提交一件事、不自动 push）。动业务代码前先读 §4 的流水线概念图。
