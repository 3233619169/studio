# 资产提示词编译器 v2 · 解决方案（2026-11-29）

> 范围：小说 → 剧本链路里的「资产提示词」阶段（角色 / 场景 / 道具 / 群像的母图、四视角、四格板与设定板）。
> 本文只给方案与验收口径，不含代码实现。所有结论带证据：仓库路径 + 行号、任务日志、产物原文。
> 与既有文档的关系：参考图层沿用 `docs/reference-feed-and-asset-image-overhaul-v4-2026-11-22.md` 的 L0/L1/L2/L3 四层与「单主体 / 单视图 / 单职责」铁律；本文补的是**文本提示词层**的编译器、事实模型与门禁。

---

## 0. 一句话结论

当前资产提示词不是「文案写得不够华丽」，而是**事实层、编译层、呈现层没有分开**：模型把小说读成字段，写路径把字段原文存成 `prompt_locks`，投影层再把字段原样拼成提示词。于是「身高，身高」这种重复 token、`脸型骨相：` 这种内部标签、`红光逼人` 与 `眼神平视平静` 这种矛盾，会一路固化到出图。

**方案：Facts → Compiler → PromptPack → Reference Image → QA 五段式。**
LLM 只负责取证（结构化事实 + 证据 + 置信度），不再负责写提示词；提示词由纯函数编译器按「用途 / 画幅 → 画风 / 材质 → 主体锚点 → 可见细节 → 布光 / 景深 / 收束」生成；下游视角只写变化量，身份交给参考图；门禁从关键词黑名单升级为结构、覆盖、矛盾、重复、跨角色差异五类硬门。

目标产物：叶飞母图从 700+ 字降到 260–320 字，10/10 外观项有明确去向（可见项入画，不可见项路由到全身 / 手部图），零标签、零重复、零矛盾；同一份事实可编译出 Seedream / GPT Image / Gemini 三种方言。

---

## 1. 现场：产物里能逐条对上的 11 个病灶

### 1.1 产物证据（`projects/2/assets/人物提示词.md`，2026-11-29 18:17）

| # | 产物原文 / 现象 | 触发位置 | 性质 |
|---|---|---|---|
| D1 | `体型锚：身高约 170cm，头身比 7，身高，身高，修长挺拔`，紧接着又重复同一行 | `studio_core/asset_prompt.py:619` 把模型原文直接存进 `body`；`studio_core/asset_render.py:116-122` 先输出 `pl.hair`（其中已含年龄锚 / 体型锚 / 发型锚），再输出 `pl.body` | 重复 token + 重复行 |
| D2 | 母图只含 `面部肌肉与肤色`、`标志性特征`、`脸型骨相`、`眼型眼窝` 四项，眉 / 瞳 / 鼻 / 唇 / 下颌 / 耳全部丢失 | `studio_core/asset_prompt.py:1703` 只遍历 `("⑩", "⑨", "①", "③")` | 10 项里丢 6 项 |
| D3 | 母图里出现 `面部肌肉与肤色：…；标志性特征：…；脸型骨相：…` | `studio_core/asset_prompt.py:1676-1682` 的 `_master_prompt_piece` 只剥圈号，不剥字段标签 | 内部 schema 泄漏成画面语言 |
| D4 | 同段里 `红光逼人` 与 `神情中性闭合、眼神平视平静` 并存；`薄唇紧抿…怒意` 与 `中性` 并存 | 外观 ③ / ⑥ 原样入母图；`studio_core/asset_prompt.py:194` 的 `_NEUTRAL_MASTER_TAIL` 固定写「平静」 | 语义矛盾 |
| D5 | `眼裂狭长，，红光逼人`；`唯一识别点：；` | 模型输出空槽 / 双逗号，写路径无空槽校验 | 空槽与标点粘连 |
| D6 | 叶飞与张超的服装 6/6 完全相同：灰褐 / 粗布 / 简陋灰衣 / 无纹饰 / 无配饰 / 磨白起毛 | 组织制式 `rank_uniforms` 只到「灰褐 + 粗布 + 简陋灰衣」；A9 只比脸、英文锁，不比服装形制细节（`studio_core/check_assets_lock.py:346-380`） | 角色克隆 |
| D7 | 张超的 ⑨ 标志性特征写成 `常态中性` | `studio_core/asset_prompt.py:230-265` 的 `_extract_transient_state_phrases` 空值兜底被写进身份槽 | 空值污染身份 |
| D8 | 场景 `location_reverse` 整段是 `low quality, blurry, low depth of field, cinematic look, low angle, overexposed glare…` | `projects/2/assets/registry_events.jsonl` EV-000073；与 `studio_core/asset_prompt_templates.py:103` 「全局使用纯正向精确视觉陈述，禁止负向词汤」直接冲突 | 负向词汤回流，写入/巡检没拦住 |
| D9 | 场景母图写 `悬浮古神塔三字`，与「零文字」冲突；尾部 `16:9…无人…零文字` 重复两遍 | `projects/2/assets/registry_events.jsonl` EV-000073；`_sanitize_scene_text_contradictions` 存在，但该批次写入没有经过它，或它没有覆盖该字段 | 规则没落到写路径 / 门禁没拦住 |
| D10 | 任务日志固定报 `大模型提取未启用或调用异常 ('types.SimpleNamespace' object has no attribute 'api_base')`，产物仍标 `fact_status=confirmed` | `server/job_runners/asset_runner.py:276` 用 `except Exception` 吞掉并降级 | 静默降级 + 假确认 |
| D11 | `check_project('projects/2')` 只返回 3 条：A10「叶飞母图含红光」+ 2 条 A5 音色 WARN | `studio_core/check_assets_lock.py:191` 只查母图关键词；没有标签、重复、空槽、覆盖、矛盾、服装差异判据 | 门禁假绿 |

### 1.2 任务日志证据

- `.studio/llm_trace` 下共 **811 条** `asset_extract` 轨迹，其中 **787 条** `status=error`，错误文案高度一致：`大模型提取未启用或调用异常 ('types.SimpleNamespace' object has no attribute 'api_base')，已由确定性规则自动提取`。最近一次 18:22 的四条轨迹仍是 error（`asset_extract_1795947736846_2e819ded` 等）。
- `projects/2/assets/asset_provenance.json` 的 `prompt_regeneration` 明确记录：`"model_available": false`，方法为 `manual_regression_rewrite`，备注「填槽模型不可用（无 LLM 填槽配置），按 C-ASSET-REGEN@1 降级……手工差异化重写两个角色块」。
- 结论：现在的产物不是「模型写得差」，而是**模型通道大面积没跑通 + 确定性兜底 + 人工补写**三层叠加。任何只改提示词文案的方案都会再次被同一条链路打回。

### 1.3 门禁证据

`studio_core/check_assets_lock.py` 的 A1–A11 以「条数齐不齐 / 关键词有没有」为主：

- A1 只数外观 10 条、服装 6 条；
- A2 只查英文锁 16 类；
- A9 只比外观、服装文本、英文锁、音色的相似度；
- A10 只查母图里的「红光 / 杀气 / 鲜血」等关键词。

它抓不到：字段标签、重复 token、空槽、母图只覆盖 4/10、`红光` 与 `平静` 的矛盾、两个角色服装 6/6 相同、场景负向词汤、`悬浮汉字`。所以「门禁通过」不等于「提示词可投」。

---

## 2. 行业 2026 怎么做

### 2.1 五条共识

1. **提示词是自然语言，不是关键词或字段表。** Seedream 官方指南要求用「主体 + 行为 + 环境」的连贯自然语言，风格 / 色彩 / 光影 / 构图只用短语补充，并明确反对「一个女孩，撑伞，林荫街道，油画笔触」式的词堆。OpenAI 也明确「好提示词不必长，1–3 句清晰的话通常就够」。
2. **身份靠参考图，文字只写变化量。** Gemini 3 图像模型单次最多可混合 14 张参考图，其中角色一致性最多 4–5 张；官方要求「明确每张图的角色，例如 Image A 管姿态、Image B 管画风、Image C 管背景」。Nano Banana 的实践口径是「两张参考图：一张脸特写锁脸，一张全身 / 三视图锁身材与服装；每次只改一个轴」。
3. **角色设定板是规格书，不是拼贴。** 2026 年的 turnaround 指南反复强调：一次生成不要试图解决所有格；先定正面，审核通过后再旋转；背面是模型最容易「编造」的区域。这与本项目既有 L3「四格板只做资产 QA、不投视频」的定位一致。
4. **约束写成「保持 X 不变」，不要写负向词汤。** OpenAI Cookbook 与 Gemini 官方都建议：「只改 X，其他一切保持不变」；多图输入按索引说明各自作用。现代模型对「low quality, blurry, watermark」这类负向词汤不敏感，反而会被当成画面内容。
5. **按模型写方言，不写一份通稿。** Seedream 吃连贯自然语言；GPT Image 吃「场景 → 主体 → 关键细节 → 约束」的分段结构；Gemini 吃「参考图角色 + 保持项 + 只改变项」。同一份事实应编译成不同方言，而不是把 700 字通稿丢给所有模型。

### 2.2 对照表

| 维度 | 2026 行业做法 | 当前做法 | 差距 |
|---|---|---|---|
| 提示词形态 | 自然语言短句，主体 + 行为 + 环境，美学用短语 | 字段标签 + 分号拼接，700+ 字 | 模型读到的是 schema，不是画面 |
| 身份来源 | 参考图锁脸 / 发型 / 服装，文字写机位与光 | 全靠文字复述，且只复述 4/10 | 文字越写越长，身份越漂 |
| 设定板 | 先正面，后旋转；背面单独校对 | 四格板与母图同一套字段，一次生成 | 背面 / 侧面靠模型猜 |
| 约束 | 正向描述 + 「保持 X 不变」 | 模板里塞「负向：…」，场景反打整段负向词 | 规则自相矛盾 |
| 模型适配 | 按模型能力写方言、按槽位配参考图 | 一份 `master_prompt` 打所有模型 | 长提示词在短方言模型上被稀释 |

---

## 3. 根因：不是文案问题，是三层没有分层

### R1 数据层：`prompt_locks` 是自由文本快照，不是 typed facts

`studio_core/contracts.py` 的 `PromptLocks` 把 `face`、`hair`、`body`、`outfit_form` 全定义成 `str`。字符串里可以同时存在：

- 重复 token：`身高，身高`；
- 空槽：`眼裂狭长，，红光逼人`；
- 标签：`脸型骨相：`；
- 情绪解释：`透出狠戾与不驯`；
- 空值兜底：`常态中性`。

没有类型、没有长度、没有「这一项是否可见于这个机位」、没有「这是永久特征还是本章瞬时状态」。`fact_status=confirmed` 是写路径自动盖章，不是证据校验。

### R2 编译层：字符串拼接冒充编译器

`_compose_character_master_prompt`（`studio_core/asset_prompt.py:1684-1725`）做了四件事，每一件都在制造缺陷：

1. 只取 `⑩⑨①③` 四项，顺序还是「肤色 → 标志 → 骨相 → 眼」，不是人像的自然顺序；
2. `_master_prompt_piece` 只剥圈号，不剥 `脸型骨相：` 这类标签；
3. 把 `_costume_color_precedence_rule` 这种**写给读者看的规则句**塞进画面描述：「服装主色以灰褐色为唯一准绳；画风整体底色仅作用于环境……」；
4. 末尾固定拼 `_NEUTRAL_MASTER_TAIL`，于是「红光逼人」和「眼神平视平静」必然同段。

没有长度预算、没有去重、没有矛盾消解、没有「这一项在当前机位看不看得见」的可见性路由。

### R3 写入层：清洗函数存在，但不在写路径上

`_strip_measure`、`_sanitize_scene_text_contradictions`、`_clean_multiline_neutral` 都存在，`repair_registry_prompts` 也会调用；但 `_persist_prompt_locks`（`studio_core/asset_prompt.py:704-808`）只做「剥英文画风 + 中性清洗」，不做体型清洗、场景汉字清洗、空槽拒绝。`_extract_locks_from_row_and_block:619` 更是把 `body_line` 原样传给编译器。

结果：**修复函数在 A 路径，写盘在 B 路径**。代码里明明有 `_strip_measure`，产物里仍然有 `身高，身高`。

### R4 任务层：异常被吞，降级不告知

`asset_runner.py:276` 的 `except Exception` 把任何异常都转成「确定性规则自动提取」，任务继续，`fact_status` 继续 `confirmed`。用户在 UI 看不到「模型没跑通」，只看到一批看起来完整的资产卡。这是最危险的一条：**它让所有下游缺陷都带上了「已确认」的伪装**。

### R5 门禁层：关键词黑名单替代结构校验

A1–A11 的判据是「数量 + 关键词 + 文本相似度」，不是「结构 + 覆盖 + 矛盾 + 可见性 + 跨角色差异」。所以：

- 母图只覆盖 4/10，A1 仍然绿，因为 A1 数的是 `外观 10 项` 小节，不是母图；
- 服装 6/6 相同，A9 仍然绿，因为 A9 的指纹里服装只占一部分权重；
- 场景负向词汤，`validate_view_prompt_quality` 里虽然有 `_NEGATIVE_SOUP_RE`，但它只在写入 / 修复时调用，不在 `check_project` 对已存 `view_prompts` 的巡检里调用。

### R6 模型适配层：一份通稿打所有模型

`target_image_size_for_role` 只解决了尺寸，没有解决「方言」。Seedream 要连贯自然语言，GPT Image 要分段 + 约束，Gemini 要参考图角色声明。同一份 `master_prompt` 同时投三个模型，至少两个会被稀释。

---

## 4. 目标架构：Facts → Compiler → PromptPack → Reference → QA

```
小说原文 / 剧本
      │  取证（LLM，可失败，失败不写 confirmed）
      ▼
Facts（typed / evidence / persistence / visible_in）
      │  纯函数编译（0 LLM）
      ▼
PromptPlan（asset × role × model_profile）
      │  绑定参考图角色
      ▼
PromptPack（text + reference_roles + size + params + hash）
      │  生图
      ▼
Image + provenance
      │  机检 + 人工审核
      ▼
Approved Hero ──► 下游视角只编译 delta（机位 / 姿态 / 光）
```

### 4.1 Facts：先定「什么是真的」，再谈「怎么写」

角色事实建议拆成：

```text
CharacterFacts
├─ identity: name, age:int, gender, height_cm:int, head_ratio:float, build:enum
├─ hair: style, loose_strands, band, color
├─ face[10]: bone, brows, eyes, iris, nose, lips, jaw, ears, skin, signature
│   each: text, persistence(permanent|chapter|scene), visible_in[half_body|full_body|hand_insert|profile], evidence, confidence
├─ costume[6]: primary_color, material, layer, pattern, accessories, wear
│   each: text, persistence, evidence
├─ state: transient_states[]（红光、杀意、血污、踉跄…）
└─ locks: must_not_change[]（发型、骨相、标志性特征、服制主色）
```

三条硬规则：

1. **每个字段只允许一个值、一个来源、一个置信度。** 「身高，身高」在 schema 层就写不进去。
2. **每个字段必须声明 `persistence`。** 「红光」是 `scene`，「干涸旧渍」是 `permanent_wear`；编译器只把 `permanent_wear` 放进母图，`scene` 一律进 `state_view`。这比关键词黑名单可靠，也不会出现「红光被拦、血渍放行」的双标。
3. **每个字段必须声明 `visible_in`。** 半身母图看不到掌心，就把 `signature` 路由到 `full_body` 与 `hand_insert`，而不是硬塞进母图让模型猜。

### 4.2 Compiler：纯函数，按五段式写

输入：`Facts + StyleLock + RoleSpec + ModelProfile`。输出：一段自然语言。五段式固定：

1. **用途 / 画幅 / 机位**：3:4 竖版，正面半身，胸腰以上居中，脸占上 1/3，头顶留白。
2. **画风 / 色彩 / 材质**：只取与本资产相关的画风句；不相关的材质（如「丝绸 / 玉石」）不出现，避免模型给粗布少年加玉佩。
3. **主体锚点**：年龄、身高、头身比、体型、发型、服制主色。
4. **可见细节**：按人像自然顺序「骨相 → 眉 → 眼 → 瞳 → 鼻 → 唇 → 下颌 → 耳 → 肤色 → 标志」，每项只说一次；`visible_in` 不匹配的项不写。
5. **布光 / 景深 / 收束**：柔光、光比、焦段、深景深、纯白背景、零文字零水印。

编译器自带六个算子：

| 算子 | 作用 | 对应病灶 |
|---|---|---|
| `strip_labels` | 去掉 `脸型骨相：` 等 schema 标签 | D3 |
| `dedupe` | 去连续重复 token 与重复分句 | D1 |
| `route_state` | 按 `persistence` 把瞬时状态移出母图 | D4 / D7 |
| `route_visibility` | 按 `visible_in` 决定字段进哪张图 | D2 / 掌心旧伤 |
| `resolve_conflict` | 矛盾对（红光 / 平静、怒意 / 中性）取母图侧，另一侧进状态图 | D4 |
| `budget` | 母图 220–320 字、视角 120–220 字、设定板 160–260 字（工程预算，不是模型硬限制） | 700 字通稿 |

### 4.3 PromptPack：把「文本」和「参考图」一起交付

```text
PromptPack
├─ role: appearance | full_body_proportion | three_quarter | side | back | state_view | master_sheet
├─ text: 编译后的自然语言
├─ reference_roles: [{image: "CHR-001/appearance", role: "face+hair+costume", must_keep: [...]}]
├─ size / aspect
├─ constraints: {must_keep[], may_change[]}
├─ facts_hash / prompt_hash
└─ model_profile: seedream | gpt_image | gemini | generic
```

`reference_roles` 是这次改造的关键：现在 `image_runner.py` 已经会把母图作为 `reference_images` 传给生图接口，但提示词正文没有告诉模型「图 1 是身份参考、只改机位」。行业做法是**每张图明确分工**，否则模型会把参考图当构图模板，连站姿和背景一起抄。

### 4.4 Reference-first：母图是唯一身份源，下游只写 delta

- **母图**：没有参考图，文本必须覆盖全部可见身份项（9–10 项）。
- **全身 / 3/4 / 正侧 / 背面**：以母图为 `Image 1`，文本只写「保持脸型、眉形、眼型、瞳色、鼻唇、发型、服制主色；只改变机位为 X、姿态为 Y、光为 Z」。
- **状态图**：以母图为身份参考，文本只写状态增量（红光、血污、踉跄），并声明「身份与服制不变」。
- **四格板 / 设定板**：L3 资产 QA，不投视频；文本写清 2×2 排布、同比例、同光照、无第五人。

### 4.5 QA gates：从「关键词」升级为「结构 + 覆盖 + 矛盾 + 差异」

建议新增 G1–G10（可落在 `check_assets_lock.py` 与 `asset_prompt.validate_view_prompt_quality`）：

| 门 | 判据 | 拦什么 |
|---|---|---|
| G1 覆盖 | 母图必须覆盖 10/10 外观项；不可见项必须有 `visible_in` 路由记录 | D2 |
| G2 标签 | 不得出现 `脸型骨相：`、`标志性特征：`、`服装主色以…为唯一准绳` 等 schema / 规则句 | D3 |
| G3 重复 | 连续重复 token、重复分句、重复尾句 = 0 | D1 / D9 |
| G4 空槽 | `：；`、`，，`、`唯一识别点：` 后为空 = 0 | D5 |
| G5 矛盾 | `红光`×`平静`、`怒意`×`中性`、`血污`×`干净` 等矛盾对 = 0 | D4 |
| G6 差异 | 跨角色脸 / 服装指纹相似度低于阈值；同组织制服允许同色，但必须有发型 / 配饰 / 标志差异 | D6 |
| G7 预算 | 按 role 与 model_profile 检查字数上限 | 700 字通稿 |
| G8 参考 | 有参考图的视角必须含 `reference_roles` 与「保持 X 不变」句 | 参考图白传 |
| G9 场景 | 无人、零文字、无反打负向词、固定物件 ≥3 | D8 / D9 |
| G10 溯源 | `prompt_hash` + `facts_hash` + `model_profile` 落 provenance；换模型 / 换事实必须重编译 | 假确认 |

### 4.6 失败策略：宁可红，不要假绿

- 取证失败（模型不可用 / 鉴权失败 / 输出不合法）→ 任务进入 `degraded`，UI 明示「资产提示词未生成：模型不可用」，**不写 `fact_status=confirmed`**，不投影到 `人物提示词.md`。
- 规则兜底只能生成「候选事实」，状态是 `proposed`，必须人工确认后才能编译。
- 生图失败 / 空 prompt → 任务失败，不写 `done`。
- 任何「降级」都必须带 `degraded_reason` 进 provenance 与 UI，而不是只写 logger。

### 4.7 当前实现契约

- `PromptLocks.compile_status` 只允许 `success / failed / unknown`；编译异常写 `failed` 快照，清空未验证输出并返回调用方失败。
- `issues / needs_facts / compile_error / prompt_profile / prompt_hash / facts_digest` 全部持久化；G1 从同一编译结论派生，不再只看事实缺口。
- `registry.identity.kind` 是运行时唯一类型真源；历史错型只能由审计建议后显式 `rekind_identity`，运行期不按名字或设计文本猜类型。
- `asset_prompt_migrate` 只暴露审计/重建 API，不提供 `argparse/main`，Web 运行路径不加载 CLI 外壳。

---

## 5. 改造清单

### P0 · 根治当前产物（1–2 天，不调付费模型）

| 项 | 文件 / 函数 | 动作 | 验收 |
|---|---|---|---|
| P0-1 | `studio_core/asset_prompt.py:1684-1725` `_compose_character_master_prompt` | 10 项全取、自然顺序、剥标签、去重、去规则句、按 `visible_in` 过滤、长度预算 | 叶飞母图不再出现 `脸型骨相：` / `身高，身高`，10 项有去向 |
| P0-2 | `studio_core/asset_prompt.py:609-640` `_extract_locks_from_row_and_block` | `body_line` 先过 `_strip_measure`；`face` / `costume` 先过空槽与矛盾检查 | `body` 不再含重复「身高」 |
| P0-3 | `studio_core/asset_prompt.py:704-808` `_persist_prompt_locks` | 写盘前统一跑 `normalize_locks(kind, locks)`：measure / scene sanitize / 空槽拒绝 / 去重 | 写路径与 repair 路径同源 |
| P0-4 | `studio_core/asset_render.py:116-122` | `pl.hair` 已含体型锚时不再重复输出 `pl.body`；或把 `hair` 收缩为纯发型锚 | 投影不再出现重复行 |
| P0-5 | `studio_core/build_assets.py:75-95`、`asset_prompt_templates.py` | 删除「负向：…」块；反打提示词改为纯正向；场景母版去重尾句 | `location_reverse` 不再出现 `low quality…` |
| P0-6 | `server/job_runners/asset_runner.py:276` | 区分配置错误 / 鉴权错误 / 模型错误；降级写 `degraded_reason`，不写 confirmed | 任务日志与 UI 能看到「模型没跑通」 |
| P0-7 | `studio_core/check_assets_lock.py` | 增加 G1–G6 的结构门（先不要求 G7–G10） | `check_project('projects/2')` 能报出 D1–D6，而不是只报红光 |

### P1 · 编译器与事实层（3–5 天）

| 项 | 文件 | 动作 |
|---|---|---|
| P1-1 | `studio_core/contracts.py` | 新增 `CharacterFacts` / `CostumeFacts` / `AppearanceItem`（text / persistence / visible_in / evidence / confidence），`PromptLocks` 保留兼容字段 |
| P1-2 | 新 `studio_core/asset_prompt_compiler.py` | 纯函数 `compile_prompt_pack(kind, facts, style, role, profile)`；golden 测试 |
| P1-3 | 新 `studio_core/prompt_profiles.py` | `seedream` / `gpt_image` / `gemini` / `generic` 四套方言与预算 |
| P1-4 | `server/job_runners/image_runner.py` | 把 `reference_roles` 注入正文；下游视角自动追加「保持 X 不变，只改 Y」 |
| P1-5 | `projects/<id>/assets/*` 迁移 | 旧 `prompt_locks` 用一次性解析器转 Facts；不重写用户原文，只做只读回退 |
| P1-6 | 测试 | 叶飞 / 张超 / 一个场景 / 一个道具的 golden prompt；断言 G1–G6 全绿 |

### P2 · 评估与规模化（1–2 周）

- 跨角色差异求解器：A9 相似度超阈值时，给出「换发型 / 加配饰 / 换标志性特征」的可选方案，人工确认后写回 Facts。
- Prompt A/B 面板：同一 Facts 编译三方言，人工 0–2 分打分（身份 / 脸 / 服制 / 构图 / 无伪影），结果回写 `asset_provenance.json`。
- 版本化：`facts_hash + profile_version + prompt_hash`，换任一因子必须重编译，避免「旧提示词套新模型」。

---

## 6. 叶飞：从「字段转储」到「视觉描述」

### 6.1 现状问题标注（对应你贴的那段）

| 原文片段 | 问题 | 处理 |
|---|---|---|
| `身高约 170cm，头身比 7，身高，身高，修长挺拔` | 重复 token | 编译器去重，Facts 只存 `height_cm=170, head_ratio=7, build=修长挺拔` |
| `面部肌肉与肤色：…；标志性特征：…；脸型骨相：…` | schema 标签入画 | `strip_labels` |
| `红光逼人` + `神情中性闭合、眼神平视平静` | 矛盾 | `红光` 进 `state_view`；母图只留 `深赤色瞳仁` |
| `薄唇紧抿，唇色偏暗，带压抑的怒意与焦灼` | 情绪解释 | 编译为 `薄唇，唇色偏暗`；怒意进状态图 |
| `掌心与指节布满练剑崩裂的旧伤` 放在半身母图 | 机位不可见 | `visible_in=["full_body","hand_insert"]`，母图不写 |
| `双手不遮挡面容与衣领` | 半身画幅下不可验证 | 改为 `双手自然垂落于身侧`；不再写不可见约束 |
| `服装主色以「灰褐色」为唯一准绳…` | 规则句入画 | 移出正文，作为 `constraints.must_keep` |
| `丝绸/玉石/珍珠/金丝…只做局部` | 本角色「无配饰」，这条材质指令没有落点，只会诱导模型加玉佩 | 只保留与本角色相关的材质：粗棉、旧皮、深色木 |

### 6.2 目标母图（约 300 字，纯视觉，可直接投）

```text
3:4 竖版角色母图，正面半身，胸腰以上居中，脸部占画面上三分之一，头顶留白。
国风玄幻游戏美术，风格化 CGI 三维半写实渲染，PBR 物理材质；低饱和灰蓝、墨黑、月白为基底，紫、酒红、暗金仅作局部点缀；本角色只出现哑光粗棉、旧皮与深色木，无丝绸、无玉石、无金属配饰。
十八岁少年叶飞，身高约 170cm，头身比 7，修长挺拔；黑色束发，碎发自然垂落，粗布束带。
清瘦冷峻的骨相，颧骨微突，下颌窄而锋利，眉骨高耸；浓黑斜眉，眉峰压低；眼窝深陷，眼裂狭长，深赤色瞳仁；鼻梁高挺、山根窄直，鼻头略有棱角；薄唇，唇色偏暗；下颌线清晰利落；耳廓薄而略长，耳轮外展；冷白肤色，面部肌肉线条紧实，额角与颧侧有浅淡青筋。
灰褐色粗布简陋灰衣，无纹饰、无配饰，衣身与袖口磨白起毛、有破口，边缘留有干涸深色旧渍与尘土。
柔和正面主光，光比 1:2，85mm 中长焦，深景深，纯白背景 #FFFFFF，无渐变、无投影、无文字、无水印。
```

> 掌心 / 指节旧伤**故意不写入母图**：半身画幅看不到。它由 `visible_in` 路由到 R2 全身图与手部特写。这是「覆盖 10/10」的正确含义——不是每一项都塞进每一张图，而是每一项都有明确去向。

### 6.3 目标全身图（参考图增量，约 150 字）

```text
3:4 竖版全身立姿，头顶到鞋完整入画，人物占画面高度 85–95%。
以图 1（CHR-001 母图）为唯一身份参考：保持脸型、眉形、眼型、深赤色瞳仁、鼻唇、黑色束发与灰褐粗布服制，不改变人物身份。
只改变机位为正面全身、姿态为自然垂手；掌心与指节的练剑旧裂伤清晰可见。
柔和正面平光，深景深，纯白背景 #FFFFFF，无地面投影、无文字、无水印。
```

### 6.4 Facts 片段（示例，不是最终字段表）

```json
{
  "name": "叶飞", "age": 18, "height_cm": 170, "head_ratio": 7, "build": "修长挺拔",
  "face": {
    "bone": {"text": "清瘦冷峻，颧骨微突，下颌窄而锋利，眉骨高耸", "persistence": "permanent", "visible_in": ["half_body","full_body","profile"]},
    "brows": {"text": "浓黑斜眉，眉峰压低", "persistence": "permanent", "visible_in": ["half_body","full_body","profile"]},
    "eyes": {"text": "眼窝深陷，眼裂狭长", "persistence": "permanent", "visible_in": ["half_body","full_body","profile"]},
    "iris": {"text": "深赤色瞳仁", "persistence": "permanent", "visible_in": ["half_body","full_body","profile"]},
    "nose": {"text": "鼻梁高挺，山根窄直，鼻头略有棱角", "persistence": "permanent", "visible_in": ["half_body","full_body","profile"]},
    "lips": {"text": "薄唇，唇色偏暗", "persistence": "permanent", "visible_in": ["half_body","full_body","profile"]},
    "jaw": {"text": "下颌线清晰利落", "persistence": "permanent", "visible_in": ["half_body","full_body","profile"]},
    "ears": {"text": "耳廓薄而略长，耳轮外展", "persistence": "permanent", "visible_in": ["half_body","full_body","profile"]},
    "skin": {"text": "冷白肤色，面部肌肉线条紧实，额角与颧侧有浅淡青筋", "persistence": "permanent", "visible_in": ["half_body","full_body"]},
    "signature": {"text": "掌心与指节练剑旧裂伤", "persistence": "permanent", "visible_in": ["full_body","hand_insert"]}
  },
  "state": [
    {"text": "红光逼人", "persistence": "scene", "route": "state_view"},
    {"text": "薄唇紧抿，压抑怒意", "persistence": "scene", "route": "state_view"}
  ]
}
```

### 6.5 三种方言

| 模型 | 写法 | 参考图声明 |
|---|---|---|
| Seedream 4.0/5.0 | 连贯自然语言，一段写完；不写负向词 | `参考图1中的角色作为唯一身份参考，保留脸型、发型与灰褐粗布服制；生成正面全身立姿…` |
| GPT Image | 分段：Purpose / Subject / Style / Composition / Constraints | `Use Image 1 as the identity reference. Keep face, hair and costume unchanged. Change only pose and background.` |
| Gemini / Nano Banana | 短句 + 逐图分工 | `Image 1: face and hair reference. Image 2: full-body costume reference. Keep identity; change only camera angle and lighting.` |

---

## 7. 验收标准

### 7.1 机检（不花钱）

- `check_project('projects/2')` 在重编译后 **0 FAIL**；A5 音色 WARN 可保留到音色补齐。
- G1–G6 全绿：10/10 外观有去向、0 标签、0 重复、0 空槽、0 矛盾、跨角色服装指纹低于阈值。
- 母图字数 220–320；视角 120–220；设定板 160–260。
- 所有有参考图的视角都含 `reference_roles` 与「保持 X 不变」句。
- `asset_provenance.json` 记录 `facts_hash / prompt_hash / model_profile`；换模型必须重编译。

### 7.2 人工（不花钱，先看提示词）

- 随机抽 10 条提示词，评审 3 人，按 0–2 分打分：身份可读性、无矛盾、无标签、机位可执行、参考图分工清楚。
- 目标：平均 ≥1.5/2，且没有一条出现「红光 + 平静」这类硬矛盾。

### 7.3 A/B（花钱，需你单独批准）

- 3 个角色 × 4 个视角 × 3 个模型 = 36 张，先各出 1 张；只测「参考图 + 新编译器」是否比旧提示词更稳，不测「三视图有没有用」。
- 评分：身份 / 脸 / 服制 / 构图 / 无伪影，0–2 分；5 人盲评。
- 不在本方案内自动跑任何付费生图。

---

## 8. 风险与取舍

| 风险 | 说明 | 对策 |
|---|---|---|
| 过度压缩 | 细节太少，脸会「泛化」 | 母图保留 9–10 项可见身份；预算按模型方言调 |
| 参考图质量是天花板 | 母图错，文字救不回来 | 母图必须 `approved` 后才能编译下游；`needs_review` 不投 |
| 旧项目迁移 | `prompt_locks` 是自由文本，解析可能失败 | 保留 legacy 只读回退；迁移只在新项目 / 重编译时启用 |
| 模型方言漂移 | 官方指南会更新 | `prompt_profiles` 版本化；每次换模型跑 golden 回归 |
| 门禁误杀 | 正向描述里可能含「血」等词 | 用 `persistence` 而非关键词判定；永久旧渍与瞬时血污分开 |

---

## 9. 参考来源

### 9.1 行业（2026 口径）

- Seedream 4.0–5.0 提示词指南（火山方舟）：自然语言「主体 + 行为 + 环境」，风格 / 色彩 / 光影 / 构图用短语补充；反对关键词堆。
  https://console.volcengine.com/ark/region:cn-beijing/docs/seedream-4-0-5-0-prompt-guide
- BytePlus ModelArk Seedream 4.0–4.5 prompt guide：参考图生成时明确「参考目标」与「生成场景」；多图输入要说明每张图参考什么。
  https://docs.byteplus.com/en/docs/modelark/1829186
- Gemini API 图像生成文档：单次最多 14 张参考图；角色一致性最多 4–5 张。
  https://ai.google.dev/gemini-api/docs/nanobanana?hl=zh-cn
- Google Nano Banana Pro 提示技巧：上传图片时明确每张图的角色（姿态 / 画风 / 背景）。
  https://blog.google/products-and-platforms/products/gemini/prompting-tips-nano-banana-pro/
- Google DeepMind Gemini 3 Pro Image：最多 5 个角色、14 个对象的一致性。
  https://deepmind.google/models/gemini-image/pro/
- OpenAI Cookbook · GPT Image prompting fundamentals：固定顺序「场景 → 主体 → 关键细节 → 约束」；复杂请求用短标签分段；多图输入按索引说明作用。
  https://raw.githubusercontent.com/wuyoscar/GPT-Image2-Skill/master/skills/gpt-image/references/openai-cookbook.md
- OpenAI Academy · Creating images with ChatGPT：好提示词不必长，1–3 句通常够；约束直接写「不要额外文字 / logo」；编辑写「只改 X，其他不变」。
  https://openai.com/academy/image-generation/
- 角色 turnaround 生产口径：设定板是规格书，不是拼贴；先定正面，再旋转；背面是模型最容易编造的区域。
  https://www.elser.ai/blog/ai-character-turnaround-prompts-front-side-back-views
  https://thecascadehub.com/generating-character-reference-sheets-and-turnarounds-that-stay-on-model/
- Nano Banana 跨图一致性实践：两张参考图（脸特写 + 全身），复制粘贴同一段「角色条款」，每次只改一个轴。
  https://nanobananapro2.org/docs/guides/cross-image-character-consistency-guide

### 9.2 项目内证据

- `projects/2/assets/人物提示词.md`（2026-11-29 18:17，revision 73）：D1–D7 的原文。
- `projects/2/assets/registry_events.jsonl` EV-000073：D8 的负向词汤、D9 的悬浮汉字与重复尾句。
- `.studio/llm_trace/asset_extract_*`：811 条轨迹 / 787 条 error；最近 18:22 仍 error。
- `projects/2/assets/asset_provenance.json`：`model_available: false`、`manual_regression_rewrite`。
- `studio_core/asset_prompt.py:194, 609-640, 704-808, 1676-1725`；`studio_core/asset_render.py:116-122`；`studio_core/build_assets.py:75-95`；`studio_core/check_assets_lock.py:191, 346-380`；`server/job_runners/asset_runner.py:276`。

---

## 10. 需要你拍板的 4 件事

1. **是否按这个五段式重构？** 还是只先做 P0（把当前产物救回来），P1 编译器稍后上。
2. **模型优先级？** 项目配置是 `spark-x2.6` 文本 + `gpt-image-2` 生图；要不要同时准备 Seedream 5.0 与 Gemini 方言，还是先只做 GPT Image 一套。
3. **是否重编 `projects/2`？** 重编只改文本、不花钱；但会覆盖现有 `prompt_locks` 快照，需要你确认。建议先在 `.tmp/` 做 diff 预览，确认后再写盘。
4. **是否做付费 A/B？** 36 张图的成本需要你单独批准；不做 A/B 也能靠机检 + 人工读提示词验收 P0/P1。

---

**一句话收束：** 先把「事实」和「提示词」分开，再把「参考图」和「文字」分工；LLM 只取证，编译器只写画面，门禁只认结构。这样「身高，身高」「红光 + 平静」「4/10 外观」不是靠人眼抓，而是根本写不出来。
