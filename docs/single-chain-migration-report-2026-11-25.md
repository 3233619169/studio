# Web-only 单链路迁移报告

- 日期：2026-11-25
- 范围：`studio_core/`、`server/`、`scripts/`、`frontend/src/`、`tests/`、`docs/`、`projects/2`
- 目标：删除 CLI 壳与模块级入口，产品只保留 Web；清除旧 `model/` 读路径，统一到 `storyboard/ch-NNN.json` 单 IR；不留兼容层。

## 1. 收口后的链路

```
Web 工作台（唯一产品入口）
  └─ /api/*  →  server/（FastAPI）  →  studio_core/（唯一确定性领域核心）
                                      ├─ storyboard/ch-NNN.json（唯一创作 IR）
                                      ├─ prompts/ch-NNN.md / .seedance.md
                                      ├─ h3/h3-prompts-chN.md
                                      └─ .studio/source_manifest.json（编译锁）
```

- 没有 `studio` 命令，没有 `studio_core/cli/`，没有模块级 `if __name__ == "__main__"` 入口。
- `scripts/` 只保留 6 个运维/门禁运行器；它们不是产品命令，只给 CI、运维与 `verify_all` 使用。
- `verify_all.py` 直接调用八道门的纯函数（`run_gate()` / `verify_project()`），不再有模块 `main()` 适配器，也不再起子进程。

## 2. 关键改动

### 2.1 删除 CLI 壳

- 删除整个 `studio_core/cli/`。
- `pyproject.toml` 删除 `[project.scripts] studio = "studio_core.cli.main:main"`。
- 核心模块 56 处 `if __name__ == "__main__": legacy_entry(...)` 全部删除，`studio_core` 内 `if __name__` 计数为 0。
- `studio_core/__init__.py` 明确：产品入口只有 Web；门禁入口只暴露纯函数，不再保留 `main()`。
- `ledger.py` 的 `_STUDIO_SUBCOMMANDS` 改为 `_WEB_ACTIONS`，`cmd_of()` 返回 Web 工作台定位，不再生成 `studio ...` 提示。
- `scripts/verify_all.py` 删除 `_run_module_main` / `child_cmd` / 子进程通路，改为按固定顺序直接调用八道门的纯函数。
- `scripts/check_import_layers.py` 删除「CLI 隔离」规则，保留 `server/` 顶层不得 import 纯门禁模块的启动图规则。
- 删除 `tests/test_cli_surface.py`，新增 `tests/test_web_only.py` 守卫：无 CLI 包、无 `studio` script、无模块入口。

### 2.2 删除旧 `model/` 读路径

- `asset_list.py`：`storyboard_shot_count()` 与 `_storyboard_chapters()` 只读 `storyboard/ch-NNN.json`，删除 `model/chapter-NNN.json` 回退与 `MODEL_DIR`。
- `check_delivery.py`：编译锁只认 `storyboard/ch-NNN.json` + `.studio/source_manifest.json`；没有 storyboard 直接 FAIL，不再回退 `model/ch-NNN.json` + 旧 lock。
- `check_delivery` 的台账字段从旧 `episodes_done` 改为当前 `chapters_done`，与 `ledger.py` 同一口径。
- `projects/2/model/` 已迁出并归档到 `.tmp/archive/projects-2-model-2026-11-25/`；该章当前真源是 `projects/2/storyboard/ch-001.json`（15 段 / 75 镜）。

### 2.3 夹具与自检

- `tests/fixtures/golden/` 保留为历史 2.0 输入样本，供单元测试取用；不再作为 `verify_all` 的全绿验收基线。
- `verify_all --self-test` 删除「旧金样例必须全套门禁全绿」断言，改为核编排、参数透传与 run-log；当前自检通过。
- `check_delivery` 自检改为构造 `storyboard/ch-001.json` + `source_manifest`，不再创建 `model/` 临时目录。
- `asset_list` 自检的存量迁移样例改用 `storyboard/ch-001.json`。

### 2.4 文档

- `README.md` 删除「命令行（唯一入口）」章节，改为 Web 工作台流程与测试命令。
- `docs/production-rules.md` 的 `studio project/doctor/...` 全部改为 Web 页面操作。
- `docs/gate-symptom-index.md` 删除 Web/CLI 边界与 CLI 排障命令，改为页面诊断。
- `docs/test-baseline.md` 更新测试基线与验收命令，删除 CLI 命令。

## 3. 验证

| 检查 | 结果 |
|---|---|
| 后端 pytest | 640 passed / 1 skipped |
| 前端 vitest | 593 passed / 27 files |
| `api:check` | PASS（108 paths） |
| `tsc -p tsconfig.app.json --noEmit` | PASS |
| `pnpm build` | PASS（style:check + app/node 类型检查 + vite build） |
| `verify_all --self-test` | PASS |
| `asset_list` self-test | PASS（只读 storyboard） |
| `check_delivery` self-test | PASS（storyboard + source_manifest 编译锁） |
| `projects/2/model` | 已归档删除，盘上不存在 |

## 4. 边界与残留（深层清理后）

1. `gate_engine.py`（原 `drama_core.py`）只读 storyboard，不再有 `model/` 装载、脚手架、编译、应用入口；`contract_h3.py`、`compile_manifest.py`、`quality_score.py`、`check_continuity.py` 已删除。
2. `tests/fixtures/golden/model/` 已归档到 `.tmp/archive/tests-golden-model-2026-11-25/`；当前测试只使用 storyboard 样本。
3. 回滚备份：`.tmp/backups/2026-11-25-web-only/`（入口收口前）与 `.tmp/backups/2026-11-25-model-purge/`（深层清理前/后）。
