# Novel Short Drama Studio

单用户短剧制作 Web 应用。FastAPI 提供 API 与静态前端，React SPA 负责工作台；`scripts/` 保留确定性编译引擎。不是 Skill 包，也不是桌面壳。

## 架构

```
frontend/ (React 19 + Vite + Tailwind + shadcn)
        │  /api/*  +  SSE
server/  FastAPI 2.1 + Pydantic v2
        ├── routers/        HTTP 契约
        ├── core/           业务编排、provider、pricing、task manager
        ├── db/             SQLAlchemy 2 ORM + engines
        └── worker.py       独立任务 worker（SQLite lease）
scripts/                编译/导出/清洗等确定性引擎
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

# 另开一个进程跑 durable worker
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
```

- 契约文件：`frontend/contracts/openapi.json`。
- 类型：`frontend/src/api/schema.d.ts`（自动生成，勿手改）。
- 新代码优先用 `frontend/src/api/studioClient.ts` 的 `studioApi`；旧的 `client.ts` 正在逐步迁移。

## 测试与门禁

```powershell
.\scripts\python.ps1 -m pytest -q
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
