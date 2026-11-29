# 部署与上线检查

日期：2026-11-23
目标形态：单机自托管 Web，浏览器访问；不面向公网多租户。

## 1. 生产启动

```powershell
cp .env.example .env
.\scripts\python.ps1 scripts\set_auth_password.py --enable   # 写 hash、生成会话密钥、打开登录
docker compose up --build -d
docker compose ps
```

- `api` 启动时执行 `alembic upgrade head`，再启动 Uvicorn；健康检查命中 `/api/health`。
- `worker` 等 `api` 健康后启动，以 `python -m server.worker --poll 1.0` 领取任务。
- `litestream` 等 `api` 健康后开始复制 `studio.db` 到 `./data/backup/studio`。
- `caddy` 等 `api` 健康后启动；默认 `:80`，设置 `STUDIO_SITE_ADDRESS=your.domain` 后自动申请 TLS。

数据目录：

| 宿主 | 容器 | 内容 |
|---|---|---|
| `./data/studio` | `/app/.studio` | SQLite、运行状态 |
| `./projects` | `/app/projects` | 剧目源文件与产物（宿主已有项目直接可见） |
| `./data/backup` | `/backup` | Litestream 文件副本 |

## 2. 验收清单

| 检查 | 命令 / 操作 | 通过标准 |
|---|---|---|
| 容器健康 | `docker compose ps` | `api` healthy；worker/litestream/caddy running |
| 公开健康 | `curl -fsS http://127.0.0.1/api/health` | `{"ok":true,"auth_enabled":true}` |
| 未登录拦截 | `curl -i http://127.0.0.1/api/dramas/list` | 401 |
| 登录 | 浏览器打开站点 | 登录页可提交；错误口令提示；成功进入工坊 |
| SPA 深链 | `curl -I http://127.0.0.1/p/demo/novel` | 200，返回 index.html |
| 任务续跑 | 提交长任务后 `docker compose restart worker` | 未派发付费调用的安全任务可在租约过期后重排；已派发但结果不确定的任务进入 `unknown` 并停止自动重试，按 `request_id` 人工对账 |
| 资产任务可见 | 触发资产提取，打开任务中心 | 出现 `asset_extract` 任务，进度更新，可取消 |
| 切页状态 | 在指令中心填搜索词，切到原著与分集再切回 | 搜索词、tab、选中项与资产筛选仍在 |
| 提示词正文 | 打开角色/场景/道具提示词 | 正文不含 ` ```text ` 围栏 |
| API 重启 | 顶栏重启按钮或 `POST /api/system/restart` | 页面自动刷新；worker 独立进程，已排队任务继续 |
| 备份 | `docker compose logs litestream` | 持续复制，无 fatal |
| 恢复演练 | 见 §4 | 恢复出的 DB 可启动并保留任务/项目 |

本机验证记录：Windows 主机 Docker Desktop 引擎无法启动（`com.docker.service` 停止，启动报 “Docker Desktop is unable to start”），因此 **未实际执行镜像构建与 `docker compose up`**。已完成 `docker compose config --quiet` 语法校验，以及非容器生产模式的本机 smoke：`/api/health` 200、未登录 `/api/dramas/list` 401、`/p/demo/novel` SPA 200、登录 200、登录后 `/api/dramas/list` 200。

## 3. 安全配置

- 启用登录时，`server/settings.py` 会拒绝空 `STUDIO_AUTH_PASSWORD_HASH` 和模板占位 `STUDIO_SESSION_SECRET`，服务直接启动失败，避免“以为开了登录其实可伪造 Cookie”。
- Docker/公网模式固定设置 `STUDIO_DEPLOYMENT_MODE=public`；未同时启用认证时 API 拒绝启动。本地开发保持 `local`，仅用于 loopback。
- 正式环境 `STUDIO_COOKIE_SECURE=true`（仅在 HTTPS 下启用）。
- `STUDIO_CORS_ORIGINS` 只填实际前端来源；同源部署可留空。
- `STUDIO_ALLOW_EXTERNAL_PROJECTS` 保持 `false`；剧目路径只允许 `projects/` 内。
- 上传上限默认 200MB；类型白名单与临时目录隔离在路由层执行。
- `.env`、`data/`、`projects/` 均不入库；设置接口只返回 `*_set` 布尔值。

## 4. 备份恢复

```powershell
docker compose stop api worker
docker run --rm `
  -v "${PWD}/data/studio:/app/.studio" `
  -v "${PWD}/data/backup:/backup" `
  -v "${PWD}/litestream.yml:/etc/litestream.yml:ro" `
  litestream/litestream:0.3.13 restore -config /etc/litestream.yml /app/.studio/studio.db
docker compose start api worker
```

恢复前先把现有 `./data/studio/studio.db` 改名留档。恢复后检查 `alembic_version` 与任务列表。

## 5. 已知边界

- 当前 Caddy 默认 HTTP；公网必须设置域名启用自动 TLS，或在可信反代后运行。
- Litestream 副本落在本机 `./data/backup`；要抗整机故障，需要把 replica 改成 S3/远端并单独配置凭据。
- Docker 镜像构建尚未在本机执行；干净机器首次 `up --build` 需要网络拉取 `node:22-alpine`、`python:3.13-slim`、`uv`、`caddy`、`litestream`。
- 资产提取与批量提示词补全是请求内流式任务：台账可见、可取消，刷新页面会断开 SSE 并落 `cancelled`，重试需重新发起；它们没有迁到独立 worker 的后台续跑语义。
- P6 真出片（Seedream/Seedance、MP4/SRT 成片）未接线，出片端点保持 fail-fast；部署只覆盖到剪映 ZIP 导出。
