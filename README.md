# Novel Short Drama Studio

单用户短剧制作 Web 应用：FastAPI 提供 API、任务队列与静态前端，React SPA 负责项目台、创作台、分镜、资产与导出；`studio_core/` 是唯一的确定性编译/门禁引擎，`scripts/` 只保留 6 个运维/门禁运行器。

## 快速启动（本机）

```powershell
uv sync --python 3.13 --group dev
pnpm --dir frontend install
pnpm --dir frontend run build

# 终端 1：API + 静态前端
.\scripts\start_web.ps1

# 终端 2：独立任务 worker（SQLite lease，崩溃可续）
.\scripts\start_worker.ps1
```

打开 `http://127.0.0.1:1661`。Windows 上所有后端命令统一走 `.\scripts\python.ps1`；不要直接调用 `.venv\Scripts\python.exe`。

工作台顶栏的重启按钮会请求 `POST /api/system/restart`：API 进程以 75 退出码结束，`start_web.ps1` 捕获后自动重拉；worker 是独立进程，已领取/排队任务不会因 API 重启而中断。

## Docker

```bash
cp .env.example .env
# 先写入登录口令与会话密钥（必须；启用登录时弱密钥会拒绝启动）
.\scripts\python.ps1 scripts\set_auth_password.py --enable
docker compose up --build
```

- `api`：FastAPI + 已构建前端，容器启动先执行 `alembic upgrade head`，健康检查 `/api/health`。
- `worker`：同一镜像，API 健康后启动，以 `python -m server.worker --poll 1.0` 领取持久任务。
- `litestream`：把 `.studio/studio.db` 持续复制到 `./data/backup/studio`。
- `caddy`：宿主 80/443。默认 `:80`；设置 `STUDIO_SITE_ADDRESS=your.domain` 后由 Caddy 自动申请证书。
- 数据卷：`./data/studio` → `/app/.studio`，`./projects` → `/app/projects`，`./data/backup` → `/backup`。

启动后访问 `http://127.0.0.1`（或配置的域名）。普通用户只看到登录页；`/api/health` 与登录端点公开，其余 API 未登录返回 401。

## 配置

`.env` 不入库，模板见 `.env.example`。关键项：

| 变量 | 作用 |
|---|---|
| `STUDIO_TEXT_API_BASE` / `STUDIO_TEXT_API_KEY` | 文本模型 |
| `STUDIO_IMAGE_API_BASE` / `STUDIO_IMAGE_API_KEY` | 生图模型 |
| `STUDIO_DATABASE_URL` | SQLite 路径；容器内由 Compose 固定为 `/app/.studio/studio.db` |
| `STUDIO_SESSION_SECRET` | Cookie 签名密钥；启用登录后不能是模板占位值 |
| `STUDIO_AUTH_ENABLED` / `STUDIO_AUTH_USERNAME` / `STUDIO_AUTH_PASSWORD_HASH` | 登录开关与口令 |
| `STUDIO_MAX_UPLOAD_MB` | 上传上限 |
| `STUDIO_ALLOW_EXTERNAL_PROJECTS` | 是否允许 `projects/` 之外的剧目路径（默认 false） |

启用登录（会同时生成非占位会话密钥）：

```powershell
.\scripts\python.ps1 scripts\set_auth_password.py --enable
```

## 架构

```
frontend/  React 19 + Vite + Tailwind + shadcn
   │ /api/* + SSE
server/    FastAPI + Pydantic v2
   ├── routers/   HTTP 契约与上传/SSE
   ├── core/      编排、provider、pricing、任务管理
   ├── db/        SQLAlchemy 2 ORM
   └── worker.py  独立 worker（SQLite lease）
studio_core/  唯一确定性领域核心：编译、门禁、导出、契约
scripts/      6 个运维/门禁运行器（verify_all、clean_workspace 等）
migrations/   Alembic
projects/     剧目真源与产物（数据，不入库）
```

- 任务状态：`.studio/studio.db` 的 `jobs` / `job_events`；API 只入队/查询，worker 领取执行，崩溃后 lease 过期可重领。
- 资产提取、批量提示词补全与剧本/分镜共用同一任务台账，任务中心可见进度并可取消；流式请求断开时任务落 `cancelled`，不会永久停在“进行中”。
- 切到指令中心再回原著与分集不会丢搜索、tab、选中项与资产筛选；工作区快照按剧目存在 sessionStorage。
- API 契约：单一来源是 FastAPI OpenAPI。`frontend/contracts/openapi.json` 与 `frontend/src/api/schema.d.ts` 由 `pnpm run api:generate` 生成，JSON 路由必须有 response schema。旧的 JSON Schema / `api.generated.ts` 生成链已删除。
- 前端新代码优先使用 `frontend/src/api/studioClient.ts` 的类型化 `studioApi`；`types/protocol.ts` 只保留手写的领域投影。

## 备份与恢复

- 持续备份：`litestream` 服务写入 `./data/backup/studio`。
- 手动恢复（停服后）：

```bash
docker compose stop api worker
docker run --rm -v "$PWD/data/studio:/app/.studio" -v "$PWD/data/backup:/backup" \
  -v "$PWD/litestream.yml:/etc/litestream.yml:ro" \
  litestream/litestream:0.3.13 restore -config /etc/litestream.yml /app/.studio/studio.db
docker compose start api worker
```

`litestream.yml` 中的数据库路径是容器内 `/app/.studio/studio.db`；恢复容器把同一卷挂在相同路径，恢复出的文件就是宿主 `./data/studio/studio.db`。

## Web 工作台（唯一入口）

产品入口只有 Web：项目台 → 分集/剧本 → 分镜工作台 → 资产 → 交付。
没有面向用户的 `studio` 命令；`studio_core` 由 FastAPI 进程和 `scripts/verify_all.py` 运维编排调用，门禁模块不提供模块级 `main()`。

```powershell
.\scripts\start_web.ps1
```

流程入口对应页面：

- 项目台：建项目、导入原著、查看章节计划与进度。
- 剧本页：写/改剧本，保存时跑剧本机检。
- 分镜工作台：以 `storyboard/ch-NNN.json` 为唯一 IR 编辑分镜，保存并编译 `prompts/ch-NNN.md`。
- 资产页：角色/场景/道具提示词与资产清单，提交出图任务。
- 交付页：编译锁、三层产物与交付预检报告。

## 测试与维护

```powershell
.\scripts\python.ps1 -m pytest -q
.\scripts\python.ps1 scripts\studio_rules_lint.py
pnpm --dir frontend test
pnpm --dir frontend run build
pnpm --dir frontend run api:check
pnpm --dir frontend exec playwright test

.\scripts\python.ps1 -m alembic upgrade head
.\scripts\python.ps1 scripts\verify_all.py --self-test
.\scripts\python.ps1 scripts\clean_workspace.py
```

`tests/fixtures/golden` 是历史 2.0 输入样本，只供单元测试取用，不再是当前 Web 契约的验收基线；`verify_all --self-test` 核的是编排与参数透传，不再要求旧夹具全绿。

Playwright 使用本机 Chrome（`channel: "chrome"`），不下载浏览器；9 条用例覆盖登录、建项目/导入、分集/剧本、分镜/出片 fail-fast、门禁/导出、管理台、深链路由、切页状态与提示词。后端基线见 `docs/test-baseline.md`；技术栈与实施状态见 `docs/webapp-techstack-plan-2026-11-22.md`。
