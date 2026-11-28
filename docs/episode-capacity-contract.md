# 单集容量口径契约（T0 · 历史归档）

> **状态：历史文档（2026-11-23）。** `scripts/episode_budget.py` / `episode_plan.py` / `gate_criteria.py`
> 已随 `scripts/` 收口退役，容量派生并入 `studio_core/chapter_budget.py`；当前判据与命令以
> `docs/production-rules.md` 为准。本文保留当时的推导与事故记录，不再作为执行入口。

本文件是「一集能装多少原文 / 多少台词 / 多少秒」的**唯一口径说明**。
任何模块要换算，只能调用 `scripts/episode_budget.py` 的 `chars_for_seconds()`
或 `seconds_for_chars()`，不得自带系数。

## 1. 唯一链

```
原文行字数 ──(SOURCE_SPEECH_YIELD)──> 屏幕台词字数 ──(SPEECH_RATE × 对白占比)──> 秒
```

| 量 | 符号 | 公式 | 单位 |
|---|---|---|---|
| 对白目标（可演上限） | `dialogue_chars` | `D = S × 4.5 × 0.675` | 字 |
| 原文目标（一集要读的原文） | `source_chars` | `R = D ÷ 0.075` | 字 |
| 叙述预算 | `narration_chars` | `N = R − D = D × 12.333` | 字 |

反向：`seconds_for_chars(chars)`；若传入的是原文行字数，加 `source_chars=True`
（内部先 `× 0.075` 折成台词字数）。

**60 秒基准参照值**：`D = 182.25` 字（区间 162.0–202.5）／`R = 2430` 字／`N = 2247.75` 字。

**90 秒基准参照值（默认单集）**：`D = 273.375` 字（区间 243.0–303.75）／`R = 3645` 字／`N = 3371.625` 字。

## 2. 三个系数的依据（不是拍的）

| 系数 | 值 | 依据 |
|---|---|---|
| `SPEECH_RATE` 中文对白语速 | 4.5 字/秒 | 四家独立开源短剧项目收敛值（`episode_budget.py` 头注有列名） |
| `SPEECH_SHARE` 对白占片长 | 0.60–0.75，标称取中值 0.675 | 同上的行业区间；标称值仅用于给出单一数字，区间仍保留 |
| `SOURCE_SPEECH_YIELD` 原文→屏幕台词 | 0.075 | ① 实证：`projects/12` 已交付 EP-001 的原文 span 1534 字 → 剧本台词 115 字 = **0.0750**（仓库里唯一一组「原文区间 + 同集成片剧本」配对样本）；② 交叉核对：旧口径 2100 字/60 秒反解为 0.0771–0.0964，与实证同量级；取实测值，落在旧口径下沿，迁移漂移最小 |

据此，旧代码里的 `× 35` 其实是 `4.5 × 0.675 ÷ 0.075 ≈ 34.9` 的**暗算值**——
它没算错，而是把三个系数揉成一个字面量，且与 `episode_budget` 不互通。

## 3. 职责划分

| 模块 | 职责 |
|---|---|
| `scripts/episode_budget.py` | **唯一真源**。持有 4 个常量；提供 `chars_for_seconds()` / `seconds_for_chars()`；`analyse()` 的 `cap_lo/cap_hi` 也从入口派生（`episode_budget.py:193`） |
| `scripts/episode_plan.py` | **只消费**。`DEFAULT_SOURCE_CHARS` 与 `build_candidate_plan()` 的 `target_chars` 均为 `int(round(chars_for_seconds(...)["source_chars"]))`（`episode_plan.py:29,272`），不再持有任何「字/秒」系数 |

`MIN_SOURCE_CHARS = 1400` 是**结构性下限**（防碎片集），不是换算系数；
`target_seconds < 34.6` 时会被它顶住，属显式例外，不参与换算。

## 4. 禁止

1. 不得再出现 `seconds * 35`、`chars / 4.5` 这类模块自有换算。
2. 不得把**叙述内容**算进「对白秒数」——对白秒数只由 `dialogue_chars ÷ 4.5` 得到。
3. 不得让「原文目标」与「对白目标」共用一个名字或单位（这是两量，不是一个量的两种精度）。
4. 新量必须先在 `episode_budget.py` 建函数并登记到本文件，再被消费。

## 5. 迁移与既有项目

- **读/校验不变**：`validate_plan()` / `migrate_legacy_plan()` 不触碰 `target_chars`，
  既有 `episode_plan.json` 的 spans、集数、校验结论均不变（实测三项目 `ok=True`、spans 不变）。
- **重新拆分才变**：`build_candidate_plan()`（离线草稿，`status=draft`，永不过付费门）
  的 `target_chars` 2100 → 2430（+15.7%），切点后移、集数可能减少。这是口径修正的预期结果，
  不是静默变更；`ready/approved/locked` 的语义计划不会被重算。
- 若需要保留旧切点，按原样读回既有 `episode_plan.json` 即可，无需迁移分支。

## 6. 遗留口径收口（T23 / T24 已处理）

| 位置 | 状态与结论 |
|---|---|
| `scripts/gate_criteria.py:97` | 常量同源（`eb.SPEECH_RATE` 等），数值与 `chars_for_seconds()` 入口一致；只是仍**自己乘**、未调入口。**不是第二值**，仅调用形式可优化，数值无需再改 |
| `scripts/check_script.py:36` | **已修（T23）**：删除本地 `SPEECH_RATE = 5.0`，改为 `from episode_budget import SPEECH_RATE`（转引，下游 `check_script.SPEECH_RATE` 引用不破） |
| `scripts/gate_criteria.py:110-135` | **已修（T23）**：`episode_notes()` ①② 的数字全部由 `eb.SPEECH_RATE` / 占比常量渲染，并明写「与①是同一个语速」，不再并排出现 4.5 与 5 |
| `scripts/build_h3.py:85` | 转发 `check_script.SPEECH_RATE`（→ `episode_budget`），随真源自动取 4.5；本身**不是**第二值 |
| `server/core/compilers.py` + `scripts/episode_budget.py` | **已修（T23/T24）**：切章目标字数由 `chars_for_seconds()["source_chars"]` 派生（旧写 2100）；T24 再把函数体内 `cutoff` 与 `note` 文案的「1800~2200 / 2100」收口为同一派生值，legacy 函数未改逻辑 |

**最终结论**：整集对白折算语速统一到 **4.5 字/秒**，唯一真源 `episode_budget.SPEECH_RATE`。
`CHARS_PER_SECOND_MAX = 5.6`（单镜「这句念不念得完」上限）与 `_SPEECH_FAST_RATE = 6.0`
（短台词最短可行时长按最快档）是**别的量**，语义不同，**不合并**。

## 7. 与 A2（`span.kind = used | deferred`）的接口约定 —— **已落地**

### 字段

```json
"source_spans": [
  {"chapter": 1, "start_line": 1, "end_line": 2, "source_refs": ["CH-001"]},
  {"chapter": 1, "start_line": 3, "end_line": 5, "source_refs": ["CH-001"],
   "kind": "deferred", "reason": "设定铺垫"}
]
```

- `kind`：`used`（缺省）| `deferred`。**缺省即 used**，旧 plan 零迁移。
- `deferred` 必须带 `reason`（一句为什么：设定铺垫 / 回忆 / 重复解释 / 留到后续集）。
- `deferred` 仍**逐行登记区间**：它不是「丢掉」，原著 100% 可追溯。

### 校验口径（`validate_plan`）

| 规则 | 结果 |
|---|---|
| `kind` 不在枚举内 | ERROR，两段式：点名集/章/行 + 给出可照抄的改法 |
| `deferred` 缺 `reason` | ERROR，两段式：点名行号 + 给 `"reason": "设定铺垫"` 示例 |
| `used` 与 `used` / `deferred` 与 `deferred` / `used` 与 `deferred` 重叠 | ERROR「来源区间重叠」 |
| 某行既无 `used` 也无 `deferred` 归属 | ERROR「未分配区间」+ 二选一改法（并入某集 / 标 deferred） |
| 旧 plan（span 无 `kind`） | 全部按 `used`，校验结论不变 |

### 与容量的接缝

- `_split_chapter()` 只累计 **used 行**字数；`deferred` 行自成区间、计 0 容量。
- `_span_chars()` 对 `deferred` 区间返回 `0`；`extract_episode_text()` 跳过 `deferred`，
  本集剧本上下文里不会出现延后内容。
- 换算入口 `chars_for_seconds()` **未改动**：A2 只改「哪些行参与累计」，不改系数。