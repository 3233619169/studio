# 改编保真契约（每集一张证据表）

> **何时读**：写第一集前读一次；之后每集的骨架由 `ledger.py fill --project <项目目录> --episode N` 装配（台词逐字出处它去找、找不到的打 `{{TODO_QUOTE_n}}` 槽），你只填 `{{TODO_*}}` 判断位，再跑 `check_fidelity.py`。
>
> **保真 ≠ 逐字照搬。** 60 秒一集必须压缩、合并、重排；保真的是**因果链、人物、世界规则、关键证据、结局**，不是句数。
> 本文件是惯例层方法，不是 H3 官方规定。依据：Hutcheon《A Theory of Adaptation》（fidelity 只是改编的一种视角，不是唯一成功标准）+ McKee 场景价值翻转 + Story Grid 五问（激励事件/递进复杂/危机/高潮/结局）+ Ed Hooks 表演三要素（目标/障碍/战术）。出处见 `evidence.md` §十。

---

## 一、五把锁：这五类东西不许动

| 锁 | 锁什么 | 允许 | 禁止 |
|---|---|---|---|
| **身份** | 谁是谁、姓名、出身、外貌识别点 | 合并同功能配角（须登记台账并重跑人物表） | 换人做关键事、给主角加原著没有的身份/血脉/师承 |
| **关系** | 亲属、主仆、敌友、亏欠 | 压缩相处过程，直接用结果 | 改亲缘、改阵营、加原著没有的旧情/婚约/血仇 |
| **能力与规则** | 修为境界、招式效果、世界规矩、代价 | 用画面/旁人台词解释 | 临时加能力、改规则代价、让角色知道他不该知道的事 |
| **证据与道具** | 照片、信、令牌、伤口、账册等 | 换载体但保留信息与因果（须登记） | 凭空造证据、改证据内容、让道具自己消失/出现 |
| **因果与结局** | 谁因什么做了什么、结果如何 | 调整呈现顺序、压缩中间步骤 | 改胜负、改生死、改主线结局、把别人的功劳挪给主角 |

> 一句话判据：**删掉这场戏，后面的剧情还成立吗？** 成立 → 可以压；不成立 → 必须保，且要在 `facts` 里留证据。

---

## 二、证据分级：每一镜都要能回答「出处在哪」

| 级别 | 名称 | 定义 | 例子 |
|---|---|---|---|
| **A0** | 原文直引 | 台词、动作、细节在原著能逐字找到 | 原文「他把婚书撕成两半」→ 镜 5 同动作 |
| **A1** | 同义改写 | 事实不变，只换可拍的说法 | 原文「他怒极」→ 只给脸部特写（不加砸桌） |
| **A2** | 压缩合并 | 多句/多段合成一镜，事实不减 | 原文三段赶路 → 一个空镜 + 一句「三日后」 |
| **A3** | 连接补足 | 只为可拍性补的连接件：走位、反应、环境声、转场 | 原文「两人对视」→ 补「她后退半步」？**不行**，见下 |
| **A4** | 待定 | 原著没写、又必须补的信息 | 记 `open_questions`，**不许直接进剧本** |

**A3 的窄门**：只允许四类，且必须能在同一段原文找到依据——

1. **blocking**：原文写了位置/动作，补中间路径（原文「他走到门口」→ 补起身、绕过桌角）；
2. **reaction**：原文写了听者/旁观者，补可见微反应（咬肌、视线、呼吸）；
3. **sound**：原文环境里的声音，补成声轨（风声、纸响、脚步）；
4. **transition**：原文时间/空间跳跃，补硬切或黑场。

**A3 绝不能承载新剧情信息**：不能新增事件、台词、身份、能力、证据、关系、胜负。一旦承载，就升级为 A4，停下问用户。
**原著只写表情，就只给脸**；补握拳、砸桌、摔门都算新增动作（`emotion-shots.md`）。

---

## 三、每集清单：`fidelity/ep-NNN.json`

一集一份，与剧本同集号。它是**内部档案**，不算交付件，但缺了不能交付。模板见 `fidelity/_模板.json`。

```json
{
 "episode": 7,
 "chapter": 7,
 "chapter_title": "祠堂撕婚",
 "source_file": "chapters/ch-007.txt",
 "source_span": "第7章 开篇至族老散场",
 "scenes": [
 {
 "script_scene": "陆家祠堂",
 "function": "当众退婚，逼林晚交出婚书",
 "value_start": "林晚被支配",
 "value_end": "林晚握有照片筹码",
 "objective": "林晚想保住婚书与三年名分",
 "obstacle": "陆时衍与族老当众施压",
 "tactic": "先用旧情试探，再用照片反制",
 "subtext": "她已决定离开，只差一个公开的理由",
 "beats": ["起势：陆时衍下台阶要婚书", "加压：当众撕毁", "转折：照片从夹层滑出", "落点：林晚要求当众念字"],
 "power_start": "陆高林低",
 "power_end": "两人对峙",
 "static": false,
 "source": "第7章前半"
 }
 ],
 "facts": [
 {
 "id": "F1",
 "type": "event",
 "text": "陆时衍当众撕毁婚书",
 "source_quote": "他把婚书抽过去，当着她的面撕成两半。",
 "shots": [5, 6],
 "fidelity": "verbatim"
 }
 ],
 "dialogue": [
 {
 "speaker": "陆时衍",
 "line": "签了它，我们两清。",
 "mode": "verbatim",
 "source_quote": "签了它，我们两清。",
 "source_type": "dialogue"
 }
 ],
 "additions": [
 {
 "type": "reaction",
 "text": "林晚没有躲，只是盯着那两半纸",
 "basis": "原文：她盯着落在地上的碎纸，一动不动。",
 "shots": [6]
 }
 ],
 "omissions": [
 {
 "text": "族老之间的两句寒暄",
 "reason": "compression"
 }
 ]
}
```

### 字段纪律

| 字段 | 必填 | 说明 |
|---|---|---|
| `episode` / `chapter` | 是 | 与文件名、剧本集号、台账章号一致 |
| `source_file` | 否 | 原著章节文本路径；存在时门禁会逐条核对 `source_quote` |
| `source_span` | 是 | 本集吃掉的原文范围，一句话说清 |
| `scenes[]` | 是 | 每个 `【场景】` 一条；字段见上，`beats` 3-5 条 |
| `facts[]` | 是 | 五把锁的事实，每条至少绑 1 个镜号；`id` 全集唯一 |
| `dialogue[]` | 有台词就必填 | **剧本里每一句台词都要有一条**；`mode` 见下 |
| `additions[]` | 否 | 只收 A3 四类；`basis` 必须引原文，不能写「为了节奏」 |
| `omissions[]` | 否 | 删掉的原著内容与原因；挪到后面的写 `to_ep` |

`facts[].type` 只用：`event` / `identity` / `relationship` / `ability` / `rule` / `evidence` / `outcome` / `setting`。
`facts[].fidelity` 只用：`verbatim` / `paraphrase` / `compression`。
`dialogue[].mode` 只用：`verbatim` / `split` / `narration_to_dialogue` / `monologue_to_vo`（四种模式的适用条件见 §四）。
`dialogue[].source_type` 只用：`dialogue`（原著就是对白）/ `narration`（叙述转台词）/ `monologue`（独白转画外）。
`additions[].type` 只用：`blocking` / `reaction` / `sound` / `transition`。
`omissions[].reason` 只用（`check_fidelity.py` 的 `OMISSION_REASONS`，写别的直接 FAIL）：

| reason | 什么情况 | 附带要求 |
|---|---|---|
| `compression` | 压缩篇幅：多场并一场、多句并一句、删重复铺垫 | 五把锁的事实不能落进这条——事实少了是魔改，不是压缩 |
| `moved` | 挪到后面的集 | **必须写 `to_ep`**（挪到第几集），否则 FAIL；删掉的和挪走的不能混 |
| `platform_safety` | 高危词被平台拦截，转译不成画面 | 转译对照见 `platform-safety.md`；`check_script.py` 报的是 WARN，交付说明里要逐条列出改了哪些 |
| `user_request` | 用户明确要求删 | 备注里写清是哪一次要求，别拿它当节奏借口 |
| `duplicate` | 原著自身重复（同一信息说了三遍） | 只删重复的表述，留下的一处仍要有 `facts` 条目 |

只有 `moved` 允许带 `to_ep`；其它 reason 写了 `to_ep` 会 WARN——那是「其实没删，只是挪了」的信号，混着用等于台账说谎。

---

## 四、台词出处：四种合法模式

| mode | 什么情况 | 要求 |
|---|---|---|
| `verbatim` | 原著原句 | `source_quote` 与原句一致，只允许断句/标点标准化 |
| `split` | 一句长台词拆成多句 | 每条都引同一句原文，`part` 写 `1/2`、`2/2` |
| `narration_to_dialogue` | 原著叙述转成角色台词 | `source_type: narration`，`source_quote` 必须是那段叙述；不许加原著没有的信息 |
| `monologue_to_vo` | 心理独白转自语/画外音 | `source_type: monologue`，`source_quote` 是独白原文 |

**没有第五种。** 合并两句、换说话人、给配角加词，都算新写台词。台词不够时的顺序：断句 → 叙述转台词 → 独白转画外 → 还不够就拆集（`script-format.md`）。

---

## 五、场景意图：调度与表演的输入

`scenes[]` 不只是保真台账，它同时是**场次意图表**：

- `objective` / `obstacle` / `tactic` / `subtext` 决定演员怎么演、镜头抓什么；
- `value_start` / `value_end` 必须不同（除非 `static: true` 并写明「纯过场」）；相同 = 这场戏没有发生任何事；
- `power_start` / `power_end` 必须不同（除非 `static: true`）；相同 = 空间没参与叙事；
- `beats` 3-5 条，每条必须是一次**战术变化**，不是「他说话/她说话」的流水账。

这些字段**只进内部档案，不进 H3 提示词**。怎么翻译成可见表演与镜头，见 `scene-direction.md`。

---

## 六、改编的四个合法动作（只动形式，不动信息）

| 动作 | 可以做什么 | 边界 |
|---|---|---|
| **压缩** | 多场并一场、多句并一句、删重复铺垫与路人反应 | 五把锁的事实不能少；删掉的写进 `omissions`，不许假装原著没写 |
| **合并** | 同功能配角合一、同场景的相邻事件并置 | 台账登记 + 重跑人物表；不改变「谁做了什么、结果如何」 |
| **重排** | 在本集范围内调整揭示顺序、先给观众看结果再补原因 | 不改变角色「何时知道」；不提前吃后章内容；伏笔位置记台账 |
| **外化** | 叙述转台词、心理独白转画外、环境描写转声轨 | 只换载体，不加信息；分别标 `narration_to_dialogue` / `monologue_to_vo` / `additions.type: sound` |

**四个动作都不许产生新事实。** 一旦新事实出现，就不是改编，是续写：停笔，记 `open_questions`。

---

## 七、每集六步

1. **划范围**：写 `source_span`，只吃这一段，不提前挪用后章。
2. **锁五件事**：从原文抽出身份/关系/规则/证据/因果各至少一条，进 `facts`。
3. **写场次意图**：每个场景填 `function`、价值翻转、目标/障碍/战术/潜台词、3-5 个节拍。
4. **写剧本**：逐镜写，每一镜回指 `facts` 或 `additions`。
5. **补台词出处**：逐句填 `dialogue`；叙述转台词的标 `narration_to_dialogue`。
6. **跑门禁**：`python <技能目录>/scripts/check_fidelity.py --project <项目目录>`，FAIL 清零再写下一集。

---

## 八、门禁查什么

`check_fidelity.py` 做机器能判的九件事：

| # | 检查 | 级别 |
|---|---|---|
| 1 | `fidelity/ep-NNN.json` 存在且集号一致 | FAIL |
| 2 | 每个剧本场景在 `scenes[]` 有对应条目 | FAIL |
| 3 | `beats` 3-5 条；价值/权力翻转填写（或 `static`） | FAIL / WARN |
| 4 | `facts` 非空；`shots` 指向真实存在的镜号 | FAIL |
| 5 | 剧本每句台词都在 `dialogue[]` 里，反之亦然 | FAIL |
| 6 | `mode` 合法；非 `verbatim` 必须有 `source_quote` | FAIL |
| 7 | `additions` 只收四类；`basis` 不能空 | FAIL |
| 8 | `omissions.reason` 合法；`moved` 必须有 `to_ep` | FAIL |
| 9 | `source_quote` / `basis` 逐条回原文核对；原文读不到（没写 `source_file`、路径失效、空文件）时**按「一条都没核对」FAIL**，不是跳过 | FAIL |

**第 9 条为什么从 WARN 提上来**：原文读不到时，老写法是「无从核对就闭嘴」，报表照样打勾——那是编戏口子最大的一个：清单里写什么都能过。「没核对」不等于「核对通过」，所以默认 FAIL。报表始终显示 `出处核对 18/25`，分母是清单里的引文条数。

**唯一合法放行**：连载输入只有片段、原著暂时切不进 `chapters/` 时，加 `--allow-unverified-source`（`verify_all.py` 同名开关透传）。它只把这条降级成 WARN，**报表仍写「N 条无原文可核」，交付话里也必须带上这个数**；补进原文后必须重跑。⛔ 别为了让门闭嘴删引文或清空 `source_file`。

**机检查不到、必须人核的**：合并角色是否伤及主线、删掉的支线是否影响后文回收。

**清单没动、第 9 条却成片 FAIL**（引文「在原文里找不到」）：多半是原著那一章改过。跑 `ledger.py revise --project ... --chapter N --note 改了什么` 打标，它会列出过期的已完成集；按新稿重写这些集的 `source_quote` 与对应台词/事实，核过后 `--clear` 撤标。⛔ 删引文、清空 `source_file` 或放宽门禁都不算修好。

---

## 九、常见误判

| 写法 | 判定 | 正确做法 |
|---|---|---|
| 「为了节奏加一场追杀」 | ❌ 新增事件 | 删；或从原著找同等功能的冲突 |
| 「把旁白改成跟班喊出来」 | ✅ 叙述转台词 | 标 `narration_to_dialogue` + 引原文 |
| 「他脸色一沉，加一个砸杯」 | ❌ 新增动作 | 只给脸部特写；原著有杯才拍杯 |
| 「两个跟班合成一个人」 | ✅ 合并角色 | 台账登记 + 重跑人物表 + 检查关系 |
| 「三章压一集」 | ✅ 压缩 | `source_span` 覆盖三章，五把锁事实不能少 |
| 「让女主提前知道真相」 | ❌ 改因果 | 按原章节点揭示；要改先问，记 `open_questions` |
| 「加一阵风表示气氛」 | ✅ 环境声/空气介质 | 原文同场景有风才加；`additions.type: sound` |
| 「给照片加一行新字」 | ❌ 造证据 | 原文有什么字就拍什么字 |
---

## 十、跨集叙事账（内容层，只记账不判）

> **何时用**：每集登记完（`ledger.py record`）或 `episode_plan.json` 更新后跑一次 `build`；`ledger.py status` 每轮自动读它。
> 它解决的是**跨集失忆**：一个事件有没有唯一主归属集、钩子抛了有没有兑现、悬念是不是只增不减。
> **当前只记账不判**：本账不产生 FAIL/WARN、不阻断任何流程、不改 `status` 退出码。是否升级为门另行决定（见 §10.5）。

### 10.1 落盘位置与三本账

账本是**契约数据**，不是 `status` 拼出来的字符串。三本账写在同一个 JSON：

```
<项目>/narrative/narrative_ledger.json
```

它属于**内容层**，与生产进度台账 `ledger.json`、与喂给写作/出片链路的 `episode_plan.json` 分开存放。

| 账 | JSON 键 | 主键 | 一句话 |
|---|---|---|---|
| 事件因果账 | `event_ledger[]` | `event_id` | 谁因什么做了什么、结果如何；一事件只归一个主归属集 |
| 钩子兑现账 | `hook_ledger[]` | `hook_id` | 哪集抛出什么承诺、哪集兑现；`payoff_episode=null` = 未兑现 |
| 悬念存量 | `suspense_stock[]` | `episode` | 按集统计「新增 / 兑现 / 集末仍悬」 |

**事件因果账字段**

| 字段 | 必填 | 来源 | 说明 |
|---|---|---|---|
| `event_id` | 是 | 推导 | `EV-<集号3位>-<集内序号2位>`，如 `EV-001-02` |
| `episode` | 是 | `plan.episodes[].ep` | 事件产生的集 |
| `owner_episode` | 是 | 推导（首现集）/ `narrative set --owner-ep` | **一事件只归一个集**；同文事件在后续集再现只进 `appears_in` |
| `title` | 是 | 可选 `narrative_events` / 本集独有的 `major_beats` / `plan.title` | 跨集复用的 beat（如「施压」「反制」）视为节拍模板，**不记成事件** |
| `trigger` | 是（可为「待填」） | 可选 `narrative_events[].trigger`，或人工 `set` | 触发因；**脚本不猜** |
| `result` | 是（可为「待填」） | 可选 `narrative_events[].result`，或人工 `set` | 结果；**脚本不猜** |
| `granularity` | 是 | 推导 | `event`=具体事件；`episode`=只有集标题时的集级占位 |
| `appears_in[]` | 是 | 推导 | 同文事件出现过的集号（主归属仍是首现集） |
| `context` | 否 | `plan.entering_state/exit_state/local_payoff` 原文 | 只作补填线索，**不是因果结论** |
| `source` / `status` / `note` | 否 | 推导 / 人工 | `derived`=结构推导，`filled`=因果已补全 |

**钩子兑现账字段**

| 字段 | 必填 | 来源 | 说明 |
|---|---|---|---|
| `hook_id` | 是 | 推导 | `HK-<集号3位>-<集内序号2位>`，如 `HK-001-01` |
| `episode` | 是 | 抛出集 | 哪集抛出 |
| `promise` | 是 | 可选 `narrative_hooks[].promise` / `plan.hook` / `plan.exit_state` | 向观众承诺了什么 |
| `payoff_episode` | 是（可为 `null`） | 可选 `narrative_hooks[].payoff_episode`，或人工 `set --pay-ep` | 兑现集；`null` = 未兑现（显示「待填」） |
| `paid` | 是 | 由 `payoff_episode` 派生 | 是否已兑现 |
| `hook_type` | 否 | 可选 `narrative_hooks[].hook_type`，或人工 `set --hook-type` | 身份反转 / 危机升级 / 信息差… |
| `appears_in[]` / `source` / `status` / `note` | 否 | 推导 / 人工 | 同事件账 |

### 10.2 怎么写入

```bash
# 从分集计划生成/刷新三本账（可重复跑）
python <技能目录>/scripts/ledger.py narrative build --project <项目目录>

# 人工补因果：只补缺的，不要为了好看编因果
python <技能目录>/scripts/ledger.py narrative set --project <项目目录> \
    --event EV-001-02 --trigger "张超逼交凝气丹" --result "叶飞出手反击"

# 人工补兑现：payoff_episode=3；--pay-ep 0 改回未兑现
python <技能目录>/scripts/ledger.py narrative set --project <项目目录> \
    --hook HK-001-01 --pay-ep 3 --hook-type 身份反转
```

- `build` 会保留人工填过的 `trigger` / `result` / `owner_episode` / `payoff_episode` / `hook_type` / `note`：先按主键匹配，主键对不上再按正文匹配，避免重排 plan 丢掉人工值。
- 分集计划可以用**可选**字段喂更准的账本（**不改变必填结构**，旧 plan 照常读）：

```json
{
  "ep": 1,
  "narrative_events": [
    {"title": "祠堂撕婚", "trigger": "族老当众逼交婚书", "result": "婚书被撕，名分作废"}
  ],
  "narrative_hooks": [
    {"promise": "玉佩从夹层滑出", "payoff_episode": 4, "hook_type": "身份反转"}
  ]
}
```

- 缺原因、缺结果、缺兑现集时**一律留 `待填`**：脚本不拿模型自由文本硬猜。`context` 里只照录 `entering_state/exit_state/local_payoff` 原文，供人补填时参考。

### 10.3 怎么读

```bash
# 三本账人类可读视图；--episode 只看一集；--json 出原始账本
python <技能目录>/scripts/ledger.py narrative show --project <项目目录> [--episode 7] [--json]

# status 会自动读账本，输出「跨集叙事账」块与「最近钩子」
python <技能目录>/scripts/ledger.py status --project <项目目录>
```

`status` 的「最近钩子」只来自 `hook_ledger`（未兑现、按抛出集倒序取 3 条）；`emotion_beats.note` 不再冒充钩子兑现数据，只作为「最近情绪节拍」备注保留。账本缺失时 `status` 只打印建账命令，不报警、不改退出码。

### 10.4 悬念存量口径

```
open(e) = open(e-1) + new(e) - paid(e)
new(e)   = 第 e 集抛出的钩子数
paid(e)  = payoff_episode == e 的钩子数
```

只展开「计划集号 ∪ 抛出集号 ∪ 合法兑现集号」范围内的连续集；越界兑现集（例如脏数据写成 9999）不展开，只在 `notes` 里点出。**未兑现数只增不减** = 悬念只堆不收的信号，先记账，看不看得懂由人判断。

### 10.5 边界（当前只记账不判）

- **不新增门禁**：`build/set/show/status` 都不产生 FAIL/WARN，不阻断流程。没有「未兑现钩子超过 N 条就 FAIL」这类判定。
- **不改 `episode_plan.json` 必填结构**：`narrative_events` / `narrative_hooks` 是可选字段；旧 plan（没有这两个字段）按 `major_beats` / `hook` / `exit_state` 记账，仍缺的写「待填」。
- **不进投喂/出片链路**：账本只被 `status` 与人工查询读，不写进 prompts、不参与分镜与交付门。
- **将来若要升级为门**：应挂在内容门（`check_delivery` / `verify_all` 的内容层，与 C1-C16 同层），单独立项、单独定阈值；不要在 `ledger.py status` 里把打印改成报错。
