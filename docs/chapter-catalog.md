# 章节目录物化视图（Chapter Catalog）

章节列表的读写路径在 2026-11 完成一次结构性收敛：**列表不再每次进入都重解析原著**，
状态也不再由前端用多份异步数据现场拼装。

## 1. 问题

旧实现中：

- `POST /api/novel/parse-chapters` 是列表页唯一的章节数据来源，每次进入都会重读全文
  （约 348 万字）、重新切章并重写 1453 个 `chapters/ch-*.txt`；实测约 1.05s 同步阻塞事件循环。
- 响应只有 `num / title / chars`，没有状态；前端 `getChapterStatus()` 在渲染时把
  `scriptStatus`（内存）、`scriptCache`（懒加载）、`reviewDoneSet`（全量剧本快照）拼在一起。
- 页面挂载还会拉两次全量剧本快照、两次 10MB `hub-data`（含原文 `contents`）、两次 5.5MB 分集计划。

因此每次进入列表都必然先转圈，等这些请求排完才有状态。

## 2. 结构

```
写路径（低频）
  import / 换书 / 显式重建 ──> POST /api/novel/parse-chapters
                               ├─ 写 chapters/ch-*.txt（生产管线依赖的切片）
                               └─ 重建 .studio/chapter-catalog.json

真源（各自独立变更）
  00-原著全文.txt
  chapter_plan.json
  scripts/ch-*.md

读路径（高频）
  GET /api/novel/chapters ──> chapter_catalog.load_catalog()
                              ├─ 三个指纹（source / plan / scripts）不变：直接返回缓存
                              ├─ 只有 scripts 变化：复用章节表，只重算状态
                              └─ source 或 plan 变化：从 plan.source_index 重算章节表
```

`server/core/chapter_catalog.py` 是唯一实现；目录文件为 `.studio/chapter-catalog.json`
（原子写、进程内 single-flight、ETag = 指纹）。

## 3. 状态语义

每个章节行由服务端一次性给出：

| 字段 | 含义 |
| --- | --- |
| `episodes` | 该章命中的全部集号（来自 `chapter_plan.json` 的 `source_spans`） |
| `episode` | 首个命中集号；未进入计划为 `null` |
| `done_episodes` | 其中已有 `scripts/ch-NNN.md` 且非空的集号 |
| `has_script` | `done_episodes` 非空 |
| `status` | `done` / `pending`（持久态）；`running` / `failed` 只由前端会话覆盖 |

前端叠加顺序：本会话 `scriptStatus`（running/failed/done）→ 已加载的 `scriptCache` →
服务端 `status/has_script` → `pending`。刷新页面后唯一可信来源是服务端目录。

## 4. 读接口契约

```
GET /api/novel/chapters?project=<path>
200:
{
  "ok": true,
  "schema_version": 1,
  "chapters_count": 1453,
  "total_chars": 3486xxx,
  "recommended_chapter": 1,
  "planning_method": "chapter_direct",
  "stale": false,
  "chapters": [ { ...ChapterIndexItem } ],
  "stats": { "chapters_count": ..., "done_chapters": ... }
}
Headers: ETag: "<fingerprint>", Cache-Control: private, no-cache
304: If-None-Match 命中，无响应体
```

其它读路径同步收敛：

- `GET /api/episode-plan?summary=1`：保留流程字段（`ep/title/target_seconds/source_spans`），
  丢弃每集 `beats/evidence`；1453 集由约 5.5MB 降到约 100KB。
- `GET /api/project/hub-data`：默认 `contents=null`，只给文档元数据；需要正文时显式
  `include_contents=1`。前端当前没有任何地方读取 `contents`。
- `server/app.py` 增加 `GZipMiddleware`（≥1KB，SSE 跳过）。

## 5. 前端缓存

`frontend/src/hooks/queries.ts` 的 `useChapterIndexQuery`：

- Query key：`["chapter-index", project]`，`staleTime: 60s`，`gcTime: 30min`；
- 页面卸载不清缓存，再次进入列表先用缓存渲染，后台按 ETag 重取；
- 写操作（导入、写剧本、拆集）后 `invalidateQueries`，下一次进入按指纹增量更新；
- `ChapterTablePanel` 不再拉全量剧本快照，打开某一集时才 `GET /api/script/get?ep=N`。

## 6. 性能口径（本项目 `projects/2`，348 万字 / 1453 章）

| 操作 | 旧实现 | 新实现 |
| --- | --- | --- |
| 进入章节列表（后端） | 约 1.05s（重写 1453 文件） | 首次建目录 0.056s；之后 0.001s |
| 章节列表响应 | 约 200KB，无状态 | 约 290KB，gzip 后约 40KB，含状态 |
| 分集计划 | 5.5MB × 2 次 | 约 100KB × 1 次（summary） |
| hub-data | 10.1MB × 2 次 | 约几 KB × 2 次 |

## 7. 重建与排障

- 换书/导入：前端调用 `POST /api/novel/parse-chapters`（写路径），不要新增读接口写盘逻辑。
- 老项目首次访问会自动生成 `.studio/chapter-catalog.json`；指纹不匹配时按上述规则增量刷新。
- 目录文件损坏或手工改过章节：删除 `.studio/chapter-catalog.json`，下次读会自动重建；
  章节切片需要重切时走 `parse-chapters`。
- 若状态与 `scripts/` 不一致：确认 `scripts/ep-*.md` 非空，`scripts` 指纹会随
  `mtime_ns + size` 变化。
