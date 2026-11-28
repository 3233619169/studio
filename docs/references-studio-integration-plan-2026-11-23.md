# references 接入方案 v3（已合并，勿单独执行）

> **已被取代：2026-11-23。** 本方案的 L1–L7 与 37 份文档处置已与
> `delivery-preflight-tech-plan-2026-11-23.md` 的 R1–R6 / N1–N3 合并为
> [`unified-execution-plan-2026-11-23.md`](./unified-execution-plan-2026-11-23.md)。
> 执行、排期、验收一律以合并方案为准；本文件保留作设计依据与逐条对照。

> 2026-11-23 · 取代同日 v2「规则编译 + 门禁闭环」
> v3 回答两个问题：**要不要引入新技术？哪些功能逻辑必须重定义？**

---

## 0. 直接回答

**不需要引入新技术栈。** 不建知识库、不接向量库/embedding、不新增服务、不换模型、不加运行时依赖。全部改动都在现有 FastAPI + SQLite + React + Python 标准库内完成。

**需要重定义 7 条功能逻辑**，其中 3 条是用户可感知的产品语义变化，4 条是内部契约：

| # | 功能逻辑 | 性质 | 是否新技术 | 影响面 |
|---|---|---|---|---|
| L1 | 剧本从“生成即保存”改为“生成 → 门禁 → 修复 → 放行” | **产品语义变化** | 否 | 剧本保存、分镜前置、任务状态 |
| L2 | 提示词从“整条可覆盖”改为“创作层 + 硬契约层 + 项目批注层” | **内部契约** | 否 | `prompt_registry`、项目覆盖、分镜入口 |
| L3 | 资产提示词从“生成即追加”改为“校验 → 补齐 → 更新块” | **产品语义变化** | 否 | 资产生成、追加逻辑、`video_ready` |
| L4 | 同一套提示词改为“按信号条件挂载” | **内部契约** | 否 | 分镜生成、单段重出 |
| L5 | 门禁从“CLI 可选”改为“生成任务的一部分” | **内部契约** | 否 | 任务总线、SSE、任务中心 |
| L6 | 交付从“事后查过期”改为“源头变更即失效” | **产品语义变化** | 否 | 提示词状态、导出、交付门 |
| L7 | 生成从“无记录”改为“规则级可追溯” | **内部契约** | 否 | `job_events`、任务详情 |

**37 份文档的实际改动量：**

| 类型 | 数量 | 要做什么 |
|---|---|---|
| T1 纯提示词片段 | 10 份 | 写入规则册，生成时挂载；不新增校验 |
| T2 提示词 + 保存/校验逻辑 | 2 份 | 资产六条、画风锁整句，需要 validator |
| T3 编译器/门禁/工作流 | 4 份 | 不改提示词，改代码与状态 |
| T4 不接/只做人核 | 21 份 | 不进生成链路 |

所以真正的工作不是“引入技术”，而是**把已经写对的规则接进已经跑错的流程**。

---

## 1. 先看四个现有逻辑错误（不是文档缺失）

这些是实跑 `projects/2` 和读代码时确认的，不是推测：

### 1.1 剧本保存没有门禁，分镜前置只看文件存在

- `server/routers/script.py::save_script_draft` 直接 `open(..., "w")` 写 `scripts/ep-001.md`，返回“保存成功”，不跑 `check_script`。
- `server/routers/storyboard.py::_episode_source_state` 只看真源 JSON / 剧本 / 编译产物“存在与新鲜”，不看剧本门禁是否通过。
- 结果：35 秒、8 镜、台词 21.6%、无钩子的剧本可以一路进分镜，最后成片只有 58 秒。

### 1.2 资产提示词是“追加”，不是“更新”

- `server/routers/assets.py::update_asset_prompt` 每次生成都向 `assets/人物提示词.md` 追加：

```text
### CHR-001 - 叶飞
（提示词正文）
```

- 但资产块的真源锚点是 `## 角色：叶飞`。追加的 `### CHR-001` 既不是同一个块，也不会替换旧内容。
- 结果：同一个角色可能出现多个提示词段，旧段还留着“年龄锚：待定”；`check_delivery` 报“缺年龄锚/深景深/画风句”，本质是**保存逻辑错了**。

### 1.3 资产生图有绕过风格锁的兜底

- `server/routers/assets.py::generate_asset_image` 在没有 prompt 时拼：

```text
Master shot of ..., stylized CG game character, masterpiece, cinematic lighting, ultra detailed 8k
```

- 这句话直接违反 `style-lock.md` 的“不要写 8K/UE5/光追”，也绕过了画风锁整句。
- 结果：同一项目里，走 API 生成的图和手填提示词生成的图风格不一致。

### 1.4 交付过期只在最后才发现

- `check_delivery` 的 `delivery.lock` 能查出“源文件已变、产物是旧的”，但这是导出前最后一刻。
- 中途改剧本、改资产、改画风锁都不会让 `prompts/ep-001.md` 失效；用户继续在旧产物上工作。
- 结果：交付时才发现，返工已经发生。

**这四条都不是“references 没接入”，而是功能逻辑本身缺失。** 不先修这四条，接多少文档都不会改善成片。

---

## 2. 为什么不需要新技术

| 常见方案 | 为什么不做 |
|---|---|
| 向量库 / embedding / RAG | 923 KB、6 个调用点；80% 规则可用确定性映射；检索会引入延迟、成本和不确定性，且没有失败证据支持 |
| 知识库服务 / 文档浏览器 | 用户不需要“看文档”，需要“这一集别出错”；目录页不改变生成结果 |
| 新模型 / 新 Agent 框架 | 问题在契约与流程，不在模型能力；换模型只会换一种失败方式 |
| 新数据库 | `job_events` 已有 SQLite；规则册用 TOML（Python 3.11+ `tomllib`）即可，零依赖 |
| 新前端框架 | 只在现有任务中心/资产编辑器加三个面板，不新增页面体系 |

**唯一可选的“新技术”**：如果未来动作集盲评持续低于 3.5 分、重生成率 >2 段/集，才考虑给 `combat-moves` / `real-combat-styles` 做 FTS5 trigram + 可选 `sqlite-vec` 的单卡检索。触发条件写进指标，不提前做。

“把文档片段编译成 Python 常量”不是新技术，只是**规格编译**（类似 design token / policy compilation）：文档是源，产物是代码，CI 校验源与产物一致。

---

## 3. 需要重定义的 7 条功能逻辑

### L1 剧本状态机：生成即保存 → 生成 → 门禁 → 修复 → 放行

**现状**

```
LLM 生成 → 直接写 scripts/ep-001.md → 分镜只检查文件存在
```

**新逻辑**

```
draft（生成/手改）
  → gate（check_script 同步跑）
  → repaired（最多 1 次定向修复）
  → ready（FAIL=0）或 blocked（仍有 FAIL）
  → 只有 ready 才能进入分镜生成/编译
```

**具体定义**

- `save_script_draft` 仍然允许保存，但返回 `gate_status`；保存的是“草稿”，不是“可开工稿”。
- 新增 `POST /api/script/draft/gate`（按当前文件 hash 跑门，缓存结果）与 `GET /api/script/draft/status`。
- `storyboard preflight` 增加一条：剧本 `ready=false` → 409，返回 FAIL 清单与“先修复”入口。
- 人工豁免沿用 `gate_waivers`：必须写理由，状态变 `waived`，记录在案。
- 旧项目默认 `enforcement=warn`，不阻断；新项目默认 `block`。

**验收**

- `projects/2` ep1：修复后 `check_script` FAIL 0；未修复时无法进入分镜。
- 保存草稿仍可用；不会因为手改一句就丢掉全部内容。

### L2 提示词所有权：整条覆盖 → 三层合成

**现状**

- `prompt_registry` 的项目覆盖是整条 `system_prompt` / `user_template` 替换。
- `storyboard_card_director` 走 `get_prompt`，`script_draft` 走 `render_prompt`，两条路径不一致。
- 结果是：项目覆盖可以无意中删掉硬契约；分镜入口的附加规则无处安放。

**新逻辑**

| 层 | 内容 | 谁可以改 | 是否可被项目覆盖 |
|---|---|---|---|
| 创作层 | 角色、语气、创作偏好、示例 | 用户/编辑 | 可以 |
| 硬契约层 | 镜数、时长、台词容量、资产六条、画风句、钩子位置 | 代码 + 规则册 | **不可以**；只能走豁免 |
| 项目批注层 | 本项目特殊约定 | 用户 | 可以，追加 |

- `get_prompt` 与 `render_prompt` 都统一返回三层合成结果；旧接口保留，新增 `render_prompt_ex` 带 `blocks` 与 `source_hash`。
- 项目覆盖只作用于创作层；硬契约层始终追加在 system prompt 末尾。
- `PromptStudio` 展示“本条提示词的生效层”，不是文档浏览器。

**验收**

- 覆盖 `script_draft` 的创作文案后，交付契约仍然存在。
- 同一提示词不会出现两条相同规则（8-gram 重叠 lint）。

### L3 资产提示词语义：生成即追加 → 校验 → 补齐 → 更新块

**现状**

```
生成 prompt → 用户复制 → update_prompt 追加 ### CHR-xxx → 旧块还在
```

**新逻辑**

```
生成 prompt
  → validate（确定性检查）
  → 可自动补的：画风句、规格句、no people、深景深、曝光
  → 必须来自原文/资产卡的：年龄锚、原文依据 → 缺失则 needs_input
  → upsert 到 ## 角色：名称 块（不是追加 ### CHR）
  → video_ready = prompt_valid && image_exists && ref_manifest_registered
```

**具体定义**

- `POST /api/assets/generate-prompt` 返回增加 `validation: {ok, missing[], auto_fixed[]}`。
- `POST /api/assets/update_prompt` 改为**按资产名 upsert 块**：定位 `## 角色：X` / `## 场景：X`，替换整块；找不到才新建；不再追加 `### CHR-xxx`。
- 写入前跑 `validate_asset_prompt`；缺 source-derived 字段返回 422 + 字段清单，不静默写入。
- `generate-image` 无 prompt 时走 `render_asset_prompt`，删除 `8k` 兜底。
- `video_ready` 改为派生值；已有资产标 `legacy`，重新校验后转正。

**验收**

- `projects/2` 资产 5 类 WARN（画风句/年龄锚/深景深/曝光/no people/原文依据）清零。
- 同一资产重复生成 10 次，文件里仍只有一个块。

### L4 条件规则：一套提示词 → 按信号挂载

**现状**

- 所有集用同一份 `storyboard_card_director`；打戏、群戏、情绪戏没有差异。
- `combat_storyboard_addon` / `spectacle_storyboard_addon` 只在预览接口出现，主链路不挂。

**新逻辑**

- 新增 `server/core/signals.py`：从剧本/分镜确定性提取信号，不调用 LLM。

| 信号 | 判定方式 | 触发的规则 |
|---|---|---|
| `combat` | 复用 `scripts/combat_router.py` 命中，或动作行含打击动词 | `action-craft` 镜头预算/一招 1–2 镜/蓄力-发力-收势 |
| `group` | 段内有名主体 ≥3 | `blocking` 权力几何/节拍闭环/群戏三级 |
| `prop_chain` | 同一道具名出现在 ≥2 镜或有转手 | `props-and-crowd` 单实例锁 |
| `vo` | 剧本含（画外音）/（心声） | `voiceover-weaving` 配额与四种正当用途 |
| `dialogue_heavy` | 台词行 ≥ 阈值 | `scene-direction` 场次意图/反应镜 |
| `emotion` | 情绪词命中或特写占比 > 阈值 | `emotion-shots` 脸颈特写/六情绪/配额 |
| `dialogue_flags` | `check_dialogue` 命中 A/B/C/D | `dialogue-prescription` 对应处方 |

- 每个信号有反例测试；默认保守（判不准就不挂），并记录 `signals` 供复盘。
- 规则以片段形式追加，不替换原 prompt；单次总增量 ≤1 KB。

**验收**

- 打戏集挂战斗块，纯对白集不挂；纯对白集 token 增量 0。
- 同一集重复生成，信号结果稳定（确定性）。

### L5 门禁归属：CLI 可选 → 生成任务的一部分

**现状**

- `check_script` / `check_h3` / `check_delivery` 是命令行工具；Studio 生成后不自动跑。
- 任务中心看不到门禁结果，只有编译 issues。

**新逻辑**

- 新增 `server/core/gate_runner.py`：调用现有判定函数，输出统一 `Issue{gate, level, code, match, message, file, line}`。
- 生成任务内按阶段跑：剧本生成 → `check_script`；资产 prompt → `validate_asset_prompt`；分镜编译 → `check_h3`；导出前 → `check_delivery`。
- 门禁结果作为任务事件与状态，不是“另一个页面”。
- 不复制判据；加契约测试保证 JSON 与 CLI 文本逐条一致。

**验收**

- 每次剧本生成都有 `script` 门记录；每次编译都有 `h3` 记录。
- 同一 FAIL 在 CLI 与 Studio 的 code/message 一致。

### L6 交付新鲜度：事后查 → 源头变更即失效

**现状**

- `delivery.lock` 能查过期，但知道得太晚。
- 改剧本/资产/画风锁后，`prompts/ep-001.md` 可能仍是旧的。

**新逻辑**

- 每次提示词编译记录 `source_manifest`（剧本/资产/接线单/画风锁/台账的 hash）。
- 任一源变化 → 该集提示词状态变 `stale`；任务中心与导出按钮显示“需重编译”。
- 保存资产/改画风锁后，可选择自动重编译（异步任务）或标记 stale；导出前必须 `fresh` 或人工确认。
- 资产保存时同步登记 `ref_manifest`，避免 `delivery.image` 事后才发现。

**验收**

- 改一句剧本后，`prompts` 状态立即 `stale`；重编译后 `fresh`。
- `projects/2` 的 `delivery.lock` 与 `delivery.image` FAIL 清零。

### L7 可追溯：无记录 → 规则级使用记录

**现状**

- 生成用了什么提示词、什么规则，无从查。
- 出问题只能从头复现。

**新逻辑**

- `job_events` 增加 `rule_usage`：`stage / gate / codes / blocks(source, hash) / attempt / before / after / chars`。
- 任务详情右侧抽屉展示：本条用了哪几条规则、来自哪份文档哪一节、修复前后 FAIL 变化。
- 只读引用，不做文档浏览；点击规则可看片段原文与来源 hash。

**验收**

- 100% 生成任务有 `rule_usage`。
- 任一条 FAIL 可追到规则来源与修复动作。

---

## 4. 37 份文档：按“改动类型”重排

### 4.1 T1 纯提示词片段（10 份）

只写文本，不改校验逻辑；其中 3 份 P0、7 份 P1。

| 文档 | 优先级 | 触发 | 编译内容 | 目标 |
|---|---|---|---|---|
| `script-format.md` | P0 | 总是 | 镜数/时长/字数/台词占比/场次/镜行格式 | `script_draft` |
| `episode-architecture.md` | P0 | 总是 | 七种钩子 + 前三集强度递增 | `script_draft` |
| `dialogue-doctor.md` | P0 | 总是；修复时按句 | 语速预算、单句上限、超时拆分 | `script_draft` / repair |
| `blocking.md` | P1 | `group` | 权力几何、节拍闭环、群戏三级 | `storyboard_card_director` |
| `props-and-crowd.md` | P1 | `prop_chain` / 群演 | 道具单实例锁、群演两层 | 分镜 |
| `action-craft.md` | P1 | `combat` | 12 秒 ≤3 镜、一招 1–2 镜、蓄力-发力-收势 | 分镜 |
| `emotion-shots.md` | P1 | `emotion` | 脸颈特写、六情绪信号、特写配额 | 分镜 |
| `scene-direction.md` | P1 | `dialogue_heavy` | 场次意图两句、反应镜演信息变化 | 剧本/分镜 |
| `voiceover-weaving.md` | P1 | `vo` | 配额、四种正当用途、禁止解释画面 | 分镜 |
| `dialogue-prescription.md` | P1 | `dialogue_flags` | 按 A/B/C/D 给对应处方 | 剧本修复 |

### 4.2 T2 提示词 + 保存/校验逻辑（2 份）

| 文档 | 优先级 | 需要的逻辑（不是文本） | 目标 |
|---|---|---|---|
| `asset-prompts.md` | P0 | `validate_asset_prompt`：年龄锚/原文依据/no people/深景深/曝光/无文字/不拼版；`update_prompt` 改 upsert | 资产 prompt / 保存 |
| `style-lock.md` | P0 | 读取「资产图画风句」整句；保存时逐字校验；兜底生图禁用 8k/UE5 | 资产 prompt / 生图兜底 |

### 4.3 T3 编译器/门禁/工作流（4 份）

| 文档 | 为什么不是提示词 | 要改的代码/状态 |
|---|---|---|
| `h3-video-prompt.md` | H3 由编译器确定性装配；当前 FAIL 0 | 修 `<Subject N>` Image 声明对账；继续做 `check_h3` 规格 |
| `delivery-layers.md` | 判据已在 `check_delivery`；当前 FAIL 是过期与登记 | `source_manifest` + stale 状态 + 自动重编译 + ref_manifest 登记 |
| `combat-dictionary.md` | 词典已存在但生成链路不读；动作 prompt 已有动词/物理规则 | 要么把 `combat_physics_rules` 挂进 `combat` 条件块，要么删除，禁止假覆盖 |
| `platform-safety.md` | 审核词典已被 preflight 读取；当前无平台模式 | 有平台选择时再接平台差异；否则不动 |

### 4.4 T4 不接 / 只做人核（21 份）

**T4-1 人核/Agent 参考（11 份）**

| 文档 | 原因 |
|---|---|
| `fidelity.md` | `fidelity/ep-001.json` 仍是 `{{TODO_*}}` 骨架；没有证据数据，注入只会让模型编出处 |
| `asset-state-ledger.md` | 当前只有单集，没有换装/战损变体；等有多集状态再进 `prop_chain` |
| `performance-archive.md` | 9 KB 表演细节，现有分镜已有情绪外化；再注入会稀释格式指令 |
| `story-surgery.md` | 改编期人工决策，发生在规划前，没有 LLM 调用点 |
| `emotion-beat.md` | 服务台账，不是生成提示词；台账未消费 |
| `sound-and-music.md` | Studio 无音频生成/混音链路；H3 只需声层短语 |
| `voice-anchors.md` | 配置了 CosyVoice，但无 TTS 工作流 |
| `red-cart-spec.md` | 无平台选择器，属于发行阶段 |
| `casting-evidence.md` | 选角 A/B 记录，不是生成输入 |
| `evidence.md` | 证据分级元文档，供 Judge/评审引用 |
| `troubleshooting.md` | 排障手册，给人/Agent |

**T4-2 已覆盖或不接（10 份）**

| 文档 | 判定 |
|---|---|
| `style-cards.md` | 已接入：`style_cards.py` → `/api/styles` → 画风锁 → 提示词 |
| `spectacle-direction.md` | 已覆盖：`episode_card_sys_prompt()` 第 6 条已内联五条奇观规则 |
| `combat-index.md` | 素材库路由，无“选流派/选招式”入口 |
| `combat-moves.md`（97 KB） | 长尾库，整本进上下文会爆；当前动作 H3 无 FAIL |
| `real-combat-combos.md`（57 KB） | 同上 |
| `real-combat-styles.md`（132 KB） | 同上 |
| `xuanhuan-arsenal.md`（34 KB） | 同上 |
| `xuanhuan-spells.md`（56 KB） | 同上 |
| `style-library.md` | 与 `style-cards.md` 重复 |
| `prompt-feedback.md` | 实现决策记录，无运行时消费者 |

**合计：10 + 2 + 4 + 21 = 37。**

---

## 5. 三个需要拍板的开关

这三个开关决定“重定义到什么程度”，建议值已给出：

| 开关 | 选项 | 建议 | 影响 |
|---|---|---|---|
| 剧本 FAIL 是否阻断进入分镜 | 阻断 / 仅警告 | **新项目阻断，旧项目仅警告；豁免须写理由** | 防止 35 秒/8 镜稿流入成片 |
| 资产 `video_ready` 是否自动派生 | 保持手填 / 自动派生 | **自动派生，旧资产给 2 周 legacy 期** | 避免“标记 ready 但提示词不合格” |
| 硬契约是否允许项目覆盖 | 自由覆盖 / 仅豁免 | **仅豁免，不允许自由改** | 防止项目覆盖把交付契约删掉 |

如果三项都选“维持现状”，方案仍可做 T1/T3，但 L1/L3/L6 的收益会消失，成片改善无法保证。

---

## 6. 代码改动清单（无新依赖）

| 模块 | 改动 | 依赖 | 估算 |
|---|---|---|---|
| `references/_studio_rules.toml` | 规则册：P0/P1 片段 + 来源 + match | `tomllib`（标准库） | 20–30 条 |
| `scripts/compile_studio_rules.py` | 生成 `server/core/studio_rules_generated.py` + hash | 标准库 | ~120 行 |
| `scripts/studio_rules_lint.py` | 重复/裸数字/长度/源 hash/目标校验 | 标准库 | ~150 行 |
| `server/core/studio_rules.py` | `prevent()` / `repair()` / `record()` | 现有 | ~120 行 |
| `server/core/gate_runner.py` | 统一门禁适配器 | 现有 check_* | ~180 行 |
| `scripts/check_*.py` | 增加 `--json`（或暴露判定函数） | 标准库 | ~60 行 |
| `server/routers/script.py` | 保存返回 gate；新增 gate/status；生成后修复 | 现有 | ~150 行 |
| `server/routers/assets.py` | `update_prompt` 改 upsert；生成返回 validation；删 8k 兜底 | 现有 | ~200 行 |
| `server/core/asset_prompt_spec.py` | 画风句整句注入；`validate_asset_prompt` | 现有 | ~120 行 |
| `server/routers/storyboard.py` | `_episode_card_sys_prompt` 挂条件块；signals | 现有 | ~150 行 |
| `server/core/signals.py` | 七个信号 + 反例测试 | 标准库 | ~150 行 |
| `server/core/storyboard_compiler.py` | Subject Image 对账修复 | 现有 | ~30 行 |
| `server/core/events.py` / 任务总线 | `rule_usage` 事件 | 现有 SQLite | ~60 行 |
| 前端任务中心/资产编辑器/PromptStudio | 门禁徽标、资产字段清单、规则使用抽屉 | 现有 React | ~350 行 |

**总计约 1,300–1,700 行 + 测试；零新增运行时依赖。**

---

## 7. 新旧工作流对比

### 剧本

```
旧：生成 → 写文件 → 分镜（只看文件存在）
新：生成 → check_script → FAIL? 定向修复（≤1 次）→ ready → 分镜
                              └→ 仍 FAIL → blocked（人工豁免须理由）
```

### 资产

```
旧：生成 prompt → 复制 → update_prompt 追加 ### CHR → 旧块残留 → 交付时报警
新：生成 prompt → validate → 自动补画风句/规格/no people → source 字段缺失则 needs_input
                → upsert ## 角色：X 块 → video_ready 派生 → 编译时直接用
```

### 交付

```
旧：改剧本/资产 → 继续用旧 prompts → 导出时 delivery.lock FAIL
新：改源 → prompts 标记 stale → 自动重编译/提示 → fresh 才允许导出
```

---

## 8. 冲突治理（保留 v2 的硬规则）

1. **优先级**：机检常量 > 项目豁免（有理由）> 编译契约 > 创作层提示词。
2. **数值零重复**：镜数/时长用 `check_script.shot_total_range()` / `shot_min_for()`；整集台词容量用 `episode_budget.SPEECH_RATE`（4.5）；单镜念得完用 `CHARS_PER_SECOND_MAX`（5.6）。两个速率不许互相替代。
3. **一规则只出现一次**：与原 prompt 的 8-gram 重叠 ≥0.8 → 拒绝编译；已覆盖的站位/动词/奇观规则不再注入。
4. **硬契约不可被项目覆盖删除**：只能走豁免，豁免记录 `gate_waivers`。
5. **灰度**：`STUDIO_RULES_MODE=off|shadow|on`；`GATE_ENFORCEMENT=warn|block`；旧项目默认 warn。

---

## 9. 收益怎么证明

### 9.1 基线（2026-11-23 实跑 `projects/2` ep1）

- `check_script`: FAIL 5 / WARN 5。
- `check_delivery`: FAIL 4 / WARN 42（6 类）。
- `check_h3`: FAIL 0 / WARN 4。

### 9.2 门槛与指标

| 层级 | 指标 | 目标 |
|---|---|---|
| 门禁 | script FAIL | 5 → 0 |
| 门禁 | 资产 5 类 WARN | 5 类 → 0 |
| 门禁 | delivery FAIL | 4 → 0（过期/图号两类） |
| 行为 | 进入分镜时 script 未 ready 的次数 | 0（豁免除外） |
| 先验质量 | 盲评：镜头信息密度/动作可读性/台词可听性/角色一致性/连续性/追看性 | ≥ +0.5（5 分制） |
| 成本 | tokens / 修复次数 | ≤ +15% / ≤0.5 次每集 |
| 成片（外部渲染） | 6 段视频首次可用率 / 重生成率 | 重生成 −20% 或可用率 +15% |

上线门槛：**门禁清零 + 盲评不退**。未做外部渲染前，不宣称“成片已验证”。

---

## 10. 排期（逻辑先行，文本后置）

| 天 | 工作 | 交付 |
|---|---|---|
| D1–D2 | `gate_runner` + `--json`；规则册 + lint；基线报告 | 门禁可机器读 |
| D3–D4 | L1 剧本状态机 + P0 三个剧本片段 + 定向修复 | ep1 script FAIL 0 |
| D5 | L3 资产 upsert + validator + 画风句整句 | 资产 WARN 清零 |
| D6–D7 | L2 三层合成 + L4 signals + 分镜条件块 | 打戏/群戏/对白各一集 A/B |
| D8 | L6 新鲜度 + ref_manifest + 编译器对账 | delivery FAIL 0 |
| D9 | L7 可追溯 + 盲评 | 评测报告 |
| D10 | 灰度 `on`、文档、回滚演练 | 可回滚上线 |

**最小可用 5 天**：L1 + L3。当前 9 个 FAIL 里 8 个在这两段，先拿收益，再谈条件规则。

---

## 11. 风险

| 风险 | 对策 |
|---|---|
| 阻断太严，用户难受 | 旧项目 warn；新项目 block；豁免留理由；UI 给“只改这几项”的修复按钮 |
| 修复烧钱/变慢 | 最多 1 次；只喂 FAIL 项；修复 prompt ≤0.5 KB；记录 attempt |
| 信号误判 | 每个信号有正反例测试；判不准默认不挂；记录 flags 复盘 |
| 规则重复 | 8-gram lint；已覆盖清单硬编码禁止注入 |
| 资产字段补不出 | 返回 `needs_input` 字段清单；不凭空编年龄/出处；允许人工填 |
| 旧资产 `video_ready` 失效 | 2 周 legacy 期，重新校验后转正 |
| 文档漂移 | 源 hash + CI stale 检查 |
| 覆盖层删掉契约 | 硬契约层独立追加；项目覆盖只改创作层 |

---

## 12. 明确不做什么

1. 不建知识库/向量库/文档浏览器。
2. 不把 37 份文档都接进去；21 份不进生成。
3. 不把长尾素材库塞进 prompt；触发条件未到不碰。
4. 不让提示词替代门禁；门禁仍是唯一裁判。
5. 不改 references 正文；只加规则册 sidecar。
6. 不做音频/TTS 接入。

---

## 13. 验收清单

```powershell
.\scripts\python.ps1 scripts\studio_rules_lint.py
.\scripts\python.ps1 scripts\compile_studio_rules.py --check

.\scripts\python.ps1 scripts\check_script.py --project projects\2 --ep 1 --json
.\scripts\python.ps1 scripts\check_h3.py --project projects\2 --ep 1 --json
.\scripts\python.ps1 scripts\check_delivery.py --project projects\2 --ep 1 --json

.\scripts\python.ps1 -m pytest -q tests\test_studio_rules.py tests\test_gate_runner.py tests\test_signals.py
```

- [ ] ep1 `check_script` FAIL 0；未 ready 时不能进分镜。
- [ ] 资产 5 类 WARN 清零；同一资产重复生成只有一个块。
- [ ] `delivery.lock` / `delivery.image` FAIL 0；改源后 prompts 立即 stale。
- [ ] 打戏集挂战斗块、对白集不挂；纯对白集 token 增量 0。
- [ ] 每次生成有 `rule_usage`；能从 FAIL 追到 `doc#section + hash`。
- [ ] 硬契约在项目覆盖后仍存在；重复规则 lint 为 0。
- [ ] `STUDIO_RULES_MODE=off` / `GATE_ENFORCEMENT=warn` 可一键回滚。

---

## 附录：判定口径

- 基线来自 2026-11-23 对 `projects/2` 的 `check_script --ep 1`、`check_h3 --ep 1`、`check_delivery --ep 1` 实跑输出。
- 逻辑错误来自代码核对：`save_script_draft`、`_episode_source_state`、`update_asset_prompt`、`generate_asset_image`、`delivery.lock`。
- 词典挂载：13 个词典只有 `moderation_cn`、`moderation_en`、`seedance_constraints` 被 `diagnostics` 读取；动作/站位/口型词典只在 UI 列表出现。
- “37 份改动类型”按“是否需要改代码/状态”划分，不按文档体量划分。
