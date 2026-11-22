---
name: novel-short-drama-studio
version: 4.3.0
description: 现代化单用户单场景短剧工坊（Minimax H3 & Seedance 2.0 双轨视听引擎）
compatibility: Python 3.8+, Node 18+
---

# 🎬 小说转短剧现代化桌面工坊 (Novel Short Drama Studio)

本项目为**单用户、单场景的现代化短剧制作工坊**（对标“即梦”级交互体验）。让用户低学习成本使用。

---

## 🏗️ 系统架构与数据流

本系统采用**单向确定性编译流水线（Deterministic Compilation Pipeline）**，不引入黑盒 Agent 讨论循环，用户即为唯一总导演：

```
[小说原著] ──► [章节解析/分集规划] ──► [剧本/场次编导] ──► [资产库(双轨)] ──► [分段视听出片] ──► [剪映草稿直出]
```

### 1. 核心模块布局
* `server/`：现代模块化 FastAPI 后端服务。
  * `config.py`：Pydantic v2 强类型项目配置。
  * `state.py`：工作区与活跃剧目（`projects/<书名>`）解析。
  * `core/provider_router.py`：轻量异步 API 路由层（OpenAI 兼容协议 / FLUX.1 生图 / SSE 流式打字机）。
  * `core/asset_manager.py`：资产卡片扫描、参考图存盘与 Seedance 参考图 ZIP 打包。
  * `core/compilers.py`：H3 六段式与 Seedance 2.0 中文协议确定性解析与装配。
  * `routers/`：RESTful 业务路由（剧目、原著、剧本、资产、分镜、视频、导出、系统）。
* `frontend/`：桌面交互工坊（React + Vite + Tailwind CSS + Lucide Icons）。
  * 分段视听出片工坊（`ChapterTablePanel.tsx`）：双模型切换、参考图缩略条、一键打包 ZIP、一键复制提示词、外部 MP4 拖拽回填、剪映直出。
* `projects/`：剧目物理隔离存储区（真源文档：`00-原著全文.txt`、`04-素材接线单.md`、`assets/ref/`、`deliver/videos/` 等）。
* `scripts/`：确定性编译算法引擎（`build_seedance.py`、`build_h3.py`、`export_jianying.py`、`clean_workspace.py` 等）。

---

## 🎥 视听双轨引擎规范 (Minimax H3 & Seedance 2.0)

两个模型均在生成视频的同时**直接原生合成声音与口型**，但控制协议截然不同：

| 维度 | Minimax H3 编译链路 | Seedance 2.0 编译链路 |
| :--- | :--- | :--- |
| **资产映射** | `Image 1` ~ `Image 9`（代码自动组装） | `@图片1` ~ `@图片N`（按序号映射） |
| **音色控制** | 英文修饰语绑定在 `[subject_definitions]`（如 `(S1) a deep, calm baritone`） | 中文角色音色标签（如 `【音色：冷冽低沉青年男声】`） |
| **对白口型** | `<d>[Chinese]台词</d>` 配合 `active lip-sync` | `{台词}` 配合段尾 `【口型与台词严格匹配，非说话人保持闭口】` |
| **交付机制** | API 自动轮询 / ComfyUI 直连 | **一键复制提示词 + 一键打包下载参考图 ZIP + 外部成片拖拽回填** |

---

## 🛠️ 常用开发与运行命令

### 1. 启动桌面工坊
```powershell
# 推荐桌面启动（自动探测可用端口并打开工坊）
powershell scripts/start_studio.ps1

# 或直接运行后端服务
python scripts/studio_server.py --port 8088
```

### 2. 前端开发与构建
```bash
cd frontend
pnpm run dev          # 启动前端开发调试服务
pnpm run build        # 生产构建（严格执行类型契约与设计系统色板字号检查）
```

### 3. 工作区自洁规范
```bash
python scripts/clean_workspace.py
```

---

## 🛡️ AI Agent 行为与卫生铁律 (Zero-Pollution Policy)

所有协助开发维护本仓库的 AI 助手（Claude, Antigravity, Cursor, Trae 等）必须严格遵循：

1. **根目录零污染**：
   * 根目录仅允许保留核心文件夹（`docs/`, `frontend/`, `projects/`, `references/`, `scripts/`, `server/`, `skills/`, `tests/`）与主要规范文件。
   * **严禁在根目录创建 `.bak-*` 备份**（如 `.bak-w0` 等）；临时快照仅限放入 `.tmp/`。
   * **严禁在根目录重定向生成 `*.out` 或 `*.log` 文件**（一律重定向至 `.tmp/`，如 `pytest > .tmp/test.out`）。
2. **任务收尾自洁义务**：
   * 在结束任务前，必须执行 `python scripts/clean_workspace.py`。
