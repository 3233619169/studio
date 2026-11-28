# 门禁症状索引（Rule-Code → 症状 → 怎么改 → 文档锚点）

> **Web 唯一入口**：所有门禁都在 Web 工作台执行并展示——剧本门在剧本页，分镜/内容门在分镜页，编译锁与平台规格在交付页；本表是这些 FAIL/WARN 的索引，判据统一位于 `studio_core/`。
> **何时读**：任何一道门报 FAIL/WARN 之后，先来这里对号入座，再翻对应文档。
> 真源纪律：本表只做**索引**，判据原文一律以代码为准；每行标注真源文件。
> 码的现状（诚实声明）：显式规则码集中在 `shot.*`（连续性）与 `script.draft.*`（正式剧本门）；
> 其余门由 `gate_engine.code_for(gate, msg)` 从消息派生（`studio_core/gate_engine.py`），
> 所以本表以「门 × 症状关键词」为主键——搜 FAIL 消息里的关键词即可定位本表。
> 改判据不改这里会漂移：新增/更名症状时同步本表（没有自动文档门，靠 code review 与 pytest）。

## 一、排障顺序（先看这个）

1. 在剧本页 / 分镜工作台 / 交付页查看对应门的 `[gate] FAIL n · WARN n`——先看 FAIL 所在的**门**；
2. 在本表找到对应行 → 按「怎么改」处理；
3. 处理不了 → 看项目台的章节进度与「下一层缺什么」；仍处理不了再翻「文档锚点」列的原始文档。
4. 确认是误报且确属项目特殊性 → 走豁免（`studio_core/gate_waivers.py`，逐条留理由），**不许改判据放水**。

## 二、script 门（剧本格式与节奏）

真源：`studio_core/check_script.py`（`check_episode`；WARN 不影响退出码，只有 FAIL 计入）。

| 症状（消息关键词） | 级别 | 怎么改 | 文档锚点 |
|---|---|---|---|
| 无【镜】行 / 镜数不足 | FAIL | 补逐镜稿；每集 ≥13 镜（档位随 target 变） | script-format.md §逐镜 |
| 缺时长 / 总时长不足 | FAIL | 每镜写秒数；核对单镜 1.5–6s | script-format.md#硬指标 |
| 台词占比不足 / 超 75% | FAIL/WARN | 折算 4.5 字/秒（唯一真源 `prompt_rules.SPEECH_RATE`）；打戏 18% 起 | dialogue-doctor.md §二 |
| 逐镜字数不足 / 超软上限 | FAIL/WARN | 台词按 4.5 字/秒折算；动作压缩 | script-format.md §镜行 |
| 未建卡说话人 | FAIL | 台词说话人必须在人物表/接线单建卡 | script-format.md#建卡 |
| 无【场景】/ 场景数超上限 | FAIL/WARN | 每集 1–3 场；场景头 `地点 · 时间 · 内外` | script-format.md:129-141 |
| 无钩子（非忠实模式） | FAIL | 集末写【集末钩子】；必须制造新信息缺口 | episode-architecture.md |
| 第 N 镜与上一镜景别＋机位完全一样 | WARN | 改相邻镜的景别或机位 | script-format.md:70 |
| 超长台词（>30 字） | WARN | 断句→转述→画外→拆集（不许编第五种） | fidelity.md#台词出处 |
| 空泛情绪词 / 情绪词（动作行） | WARN | 情绪落成动作与表情信号，不写结论词 | emotion-beat.md |
| 表外说话人 | WARN | 台词说话人加进人物表 | script-format.md |
| 剧本正文 N 字低于下限 | FAIL（生成通道 C-FLOOR） | 字数不是配额：阈值 = `max(秒×5.6÷2, 原文÷2)`（`chapter_budget.script_body_floor`）；先查原文切片是否被截断，再按原文逐段补齐，不许注水 | `server/routers/script.py:559-567` |

## 三、script.draft 门（正式剧本，进 Studio 逐场）

真源：`server/core/compilers.py` 的剧本草稿解析 + `studio_core/check_script.py`。

| 码 / 症状 | 级别 | 怎么改 |
|---|---|---|
| `script.draft.parse` 解析不出集 | FAIL | 集标题行 `## 第 N 集 · 标题` 缺失或错字 |
| `script.draft.episode` 集号断档 | FAIL | 集号连续；不要跳号 |
| `script.draft.stage` 场景块结构错 | FAIL | 每场必有【场景】头；场景内才写动作/台词 |
| `script.draft.lip_marker` 括号注形态 | FAIL | 对白括号注用（画外/电话/心声/低声…）等受控形态 |
| 场景外动作 / 钩子后有内容 | FAIL | 动作进场景块；【集末钩子】是最后一行 |

## 四、fidelity 门（保真出处）

真源：`studio_core/check_fidelity.py`（五把锁 `fidelity.md:12-42`；omissions 理由集 `:63`）。

| 症状 | 级别 | 怎么改 | 文档锚点 |
|---|---|---|---|
| 台词找不到出处 / 出处对不上 | FAIL | 只允许 verbatim/split/narration_to_dialogue/monologue_to_vo 四种；不够就断句→转述→画外→拆集 | fidelity.md#台词出处 |
| 身份/关系/能力/道具/因果 篡改 | FAIL | 回原著核对五把锁；改剧本而不是改清单 | fidelity.md#五把锁 |
| A3 连接补足承载新剧情信息 | FAIL | A3 只许 blocking/reaction/sound/transition | fidelity.md#证据分级 |
| omission 缺理由 / moved 缺 to_ep | FAIL | reason 从 compression/moved/platform_safety/user_request/duplicate 里选 | fidelity.md:127-135 |
| additions 无依据 | FAIL | 新增内容必须能落到原著细节或 open_questions | fidelity.md |

## 五、consistency 门（连续性）

真源：`studio_core/check_continuity.py`（显式码：`:61/:65/:69`）。

| 码 | 症状 | 怎么改 |
|---|---|---|
| `shot.continuity_break` | 相邻镜状态/位置跳变 | 补过渡动作或改镜序；末帧结束姿态要接得上 |
| `shot.transition_break` | 转场方式断裂 | 段间转场写明（硬切/定格/维持句） |
| `shot.weapon_chain_break` | 兵器连贯性断裂 | 兵器出现/收起要有镜；对照 combat-index |

## 六、assets / h3 / content 门（资产锁与提示词）

真源：`studio_core/check_assets_lock.py`（中文16项↔英文锁）、`studio_core/check_h3.py`、`studio_core/quality_score.py`（C1-C16）、`studio_core/check_delivery.py`（图号正则）。

| 症状 | 级别 | 怎么改 | 文档锚点 |
|---|---|---|---|
| 提示词对不上 assets 里的块 | FAIL | 缺块跑 `build_assets` 补骨架；{{TODO_*}} 填完再编译 | asset-state-ledger.md |
| 图号对不上接线单（CHR/SCN/PRP） | FAIL | 以 `04-素材接线单.md` 为真源改图号 | asset-state-ledger.md |
| 段级 {{TODO_*}} 残留 | FAIL | 填概要/声层/配乐/画外音；`--check` 有槽=半成品 | `studio_core/contract_h3.py` |
| 含否定式表述（H13） | WARN | 正文只写「有什么」，不写「不要什么」 | PROMPT-BEST-PRACTICES.md §5 |
| C1-C16 内容门 FAIL | FAIL | 对照 docs/PROMPT-BEST-PRACTICES.md §5 的条目改写 | 同左 |
| 主体超 IMG_MAX 被裁 | WARN | 段内合并主体或拆段 | `studio_core/contract_h3.py`（IMG_MAX） |

## 七、delivery 门（台账与媒体）

真源：`studio_core/check_delivery.py`、`studio_core/ledger.py`、`studio_core/validate_media.py`。

| 症状 | 级别 | 怎么改 |
|---|---|---|
| 台账事件缺 / 章号错 | FAIL | 在剧本页「登记本章」补登记；章号与 source_spans 对齐 |
| 媒体文件缺失/时长不符 | FAIL | 在资产/交付页重跑对应生成任务；缺的素材重新生成后再登记 |
| coverage.skipped | — | 该门缺输入本轮未核验——**不算通过**，补输入重跑 |

## 八、规划层（episode_plan 校验，不属八道门但常混进来）

真源：`studio_core/chapter_plan.py`（`validate_plan`、七问/状态台阶）。

| 症状（消息关键词） | 怎么改 |
|---|---|
| 没有交出候选断点清单 | 模型修复轮会重试；持续失败检查提示词与批次大小 |
| 理由只是「够 90 秒/换章/字数/容量」 | 断点理由必须是故事理由；时长是结果不是切割尺 |
| R0 状态未变不能作集尾 | 换一个真有不可逆状态变化的点 |
| 整章未分配 / 覆盖超容差 | 调整 source_spans；不允许大章富余抵小章缺口 |
| span 越界 / 重叠 | 修计划区间；`adaptation_audit.py` 会把这类对账不平列成 error |

## 九、台词探测（A–E，只报不改）

真源：`studio_core/check_dialogue.py`（`fix_hint` 随每条命中输出；台账 `address_ledger.json`）。
A 书面虚词 → 处方 `references/dialogue-prescription.md §二`；B/C → §三 撒碎屑四法；
D 漂移 / E 未登记 → §一 称呼台账。全部 WARN、退出码 0、不并入 verify_all。

## 十、审计产物（只读，不进门）

真源：`studio_core/adaptation_audit.py`（保留率/膨胀率两账）、`studio_core/export_payload.py`（平台无关载荷）。
审计 error（span 越界/整章消失）不阻断交付但必须人工看完；膨胀率超限（adapted 1.30 /
faithful 1.20）说明在扩写而不是改编。
