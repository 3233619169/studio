# 测试基线与迁移记录

日期：2026-11-22
运行时：Windows，Python 3.13（`.python-version`），Node 22 / pnpm 10.33

## 1. 当前基线

| 套件 | 命令 | 结果 |
|---|---|---|
| 后端保留测试 | `.\scripts\python.ps1 -m pytest -q` | **776 passed / 1 skipped / 1 warning，110.81s** |
| 前端单测 | `pnpm --dir frontend test` | **731 passed / 26 files，6.36s** |
| 前端构建 | `pnpm --dir frontend run build` | 通过（contracts/style/tsc/vite） |
| OpenAPI 契约 | `.\scripts\python.ps1 -m pytest -q tests\test_openapi_contract.py` | 3 passed |
| DB / worker lease | `tests/test_db_repository.py`、`tests/test_worker_lease.py` | 8 passed |

唯一 skip 为保留套件内既有的条件跳过，不是新增忽略。唯一 warning 来自 Starlette 对 `httpx` TestClient 的弃用提示，不影响结果。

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

保留套件从 P1 的 764 passed / 5 failed / 1 skipped，修到 776 passed / 0 failed：

| 原失败 | 处理 |
|---|---|
| `test_stub_char_blocks_have_single_age_and_no_age_fail` | 骨架已不写年龄；断言改为“不出现具体年龄” |
| `test_styles_registry` 两条 | 产品逻辑只保留 K01 与 K01 的 5 个参数组；期望从 5 卡/14 组改为 1 卡/5 组 |
| `test_target_episodes_closure` | 移除对 `projects/2` 私有 fixture 文件的依赖，改为纯内存三集用例 |
| `test_e2e_full_stack_pipeline` | 视频直出未接线时按 fail-fast 断言；异步链改为持久任务入队 + 独立 worker 领取执行 |

## 4. 新增测试

| 文件 | 覆盖 |
|---|---|
| `tests/test_db_repository.py` | SQLAlchemy repository、lease 字段、旧库自愈 |
| `tests/test_worker_lease.py` | worker 认领、心跳、取消、过期 lease 重领 |
| `tests/test_openapi_contract.py` | 所有 JSON 路由必须有非空 response schema；operationId 唯一；核心模型存在 |
| `tests/test_auth_web.py` | 认证开启时 health 公开、业务 401、登录/登出 Cookie、上传上限 413 |

## 5. 已知测试层缺口

- Playwright 8 条端到端用例尚未落地；当前只有后端 TestClient 与 Vitest DOM 测试。
- 前端仍有手写 `client.ts`；生成的 `schema.d.ts` 已覆盖 96 paths，但业务组件尚未全面切到生成客户端。
- `scripts/` 域引擎尚未迁入 `engine/` 包，仍通过 `sys.path` 引用。
- Docker 构建未在本机验证：Docker Desktop 引擎无法启动（`com.docker.service` 停止，WSL 状态异常）。
