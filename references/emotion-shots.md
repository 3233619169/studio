# 情绪镜头：原著给多少，镜头就给多少

> **何时读**：写情绪、反应镜头时；原著只写表情/神色、不知道镜头给什么时；表情镜被生成成鬼脸或静图时。

> **第一原则：不许为了「可拍」给角色加动作。** 原著只写了表情，就只给脸；原著写了动作，才拍动作。
> 用肢体去「翻译」表情（脸色一沉 → 握拳砸桌）就是加戏，和编台词同罪。
>
> 官方文档没有情绪/表情规则——`facial expression`、`emotion`、`micro-expression` 在 base 指南里一次都没出现。能依据的只有三条：每个细节要**可见可听**、`actions and reactions` 是合法描述要素、非语言人声归 `overall_soundscape`。下面的分级与写法属**本项目规范 + 惯例**，不是官方要求。

---

## 一、先看原著给了什么（三级）

| 原著写法 | 例子 | 给什么镜头 | 禁止 |
|---|---|---|---|
| **只写表情／神色** | 「他脸色一沉」「她眼圈红了」 | **脸部特写 `close-up`**，只写脸和颈 | ❌ 加握拳、砸桌、摔门、转身走 |
| **表情 + 身体动作** | 「他脸色一沉，把手里的杯子顿在桌上」 | 先脸（1-1.5s），再动作（中景或手部），**两个镜** | ❌ 加第三样原文没有的动作 |
| **只有情绪词** | 「他怒火中烧」 | 先在**同一段**找可见细节借用；找不到才做最小表情化（眼神／呼吸）；仍不行记 `open_questions` | ❌ 自行发明动作来「外化」 |

判据一句话：**这个动作在原著里能找到出处吗？找不到就是在加戏。**

第三级要特别克制：情绪词是作者的概括，不是授权你补动作。最小表情化只动脸，不加肢体。

---

## 二、脸部特写里写什么（只许脸和颈）

五个可观察维度，挑 1-2 个，不要全写：

| 维度 | 可写 | 别写 |
|---|---|---|
| 眼 | 视线偏移、眼皮抬／垂、瞳孔收缩、眨眼变慢 | 「眼神凌厉」这类形容词 |
| 下颌／咬肌 | 咬肌跳一下、牙关收紧、下巴抬起半寸 | 「咬牙切齿」（会被做成夸张鬼脸） |
| 唇 | 抿成一条线、松开、下唇轻颤 | 「冷笑」（含义模糊，容易出怪表情） |
| 呼吸 | 鼻翼张合一次、屏住半拍、一次缓慢呼气 | 「深吸一口气」（幅度过大像表演叹气） |
| 喉／颈 | 喉结上下一次、颈部筋绷起 | — |

**表情镜也必须有变化**，否则模型交一张静图。写「从 A 到 B」，不写「他很生气」：

✗ 他很生气。　✓ His jaw tightens once, then his gaze drops half an inch and holds.

> 同一角色的眼戏习惯、反应延迟、三拍呼吸与 0–5 强度，见 `performance-archive.md`；本节只管「这一镜的脸怎么给」。

```text
Her jaw tightens once, the muscle at the hinge jumping, then her gaze drops
half an inch and stays there.
```

---

## 三、六种常见情绪（全部只写脸）

| 情绪 | 原著常见写法 | 脸部信号（挑 1-2） | 镜长 | 声音 |
|---|---|---|---|---|
| 不悦 | 脸色一沉 | 咬肌跳一下 + 视线下移半寸 | close-up 2s | 环境音照旧 |
| 压着的怒 | 眼里冒火 | 鼻翼张合一次 + 牙关收紧 | close-up 2-3s | 一声鼻息，之后静 0.5-1 秒 |
| 爆发 | 勃然大怒 | 瞳孔收缩 + 颈部筋绷起 | close-up 1.5s，**原著写了动作才接动作镜** | 撞击 + 余振 |
| 震惊 | 愣住 | 眼皮抬起、呼吸停半拍、视线定住 | close-up 1s | 环境音抽空 |
| 心虚 | 神色闪躲 | 视线避开、吞咽、嘴角压一下 | close-up 2s | 呼吸变浅 |
| 忍住哭 | 眼圈红了 | 眨眼变慢、下唇颤、吸气发抖 | close-up 2-3s | 一次抽气 |

---

## 四、H3 怎么写（六段式里的一个镜）

```text
[Shot 2] At 00:04.200, the shot cuts to a close-up of <Subject 2>'s face. His jaw
tightens once, the muscle at the hinge jumping, then his gaze drops half an inch
and holds. The camera holds a static shot.
```

```text
[overall_soundscape]
One sharp exhale through the nose, then nothing for 0.5-1 second.
```

四条注意：

1. **特写写 `close-up` 或 `tight close-up`**。`extreme close-up` 官方示例里没出现过（社区常用），能用但别依赖（每集 extreme close-up ≤1 个，且只用于瞳孔级细节；普通 close-up 能胜任就不上）。
2. **纯表情镜不要切手**。一切手就变成两个信息点，脸的微表情被稀释——这正是「硬加动作」在提示词层的表现。
3. **说完台词再切表情**。说话时切特写，口型和表情会互相抢；表情镜里角色闭嘴，可以套官方写法 `lips remain completely closed`。
4. **声音撑住静止**。纯表情镜画面几乎不动，全靠呼吸声和「环境音抽掉一拍」，否则观众会觉得卡了。

---

## 五、时长与配额

- 情绪特写 2-3 秒；纯震惊 1-1.5 秒
- **纯表情镜豁免**：无动作、靠声轨撑节奏的静止特写可到 1-1.5 秒（震惊 1s）；凡接动作或切镜的镜仍按全局单镜 ≥1.5 秒执行。豁免仅限纯表情镜，一集 ≤3 个的配额不变。
- **一集情绪特写 ≤3 个**，多了就不值钱
- 一个情绪只给一个镜，不要「眼 + 手 + 背影」三连——三连是加戏，也是稀释

---

## 六、翻车对照

| 症状 | 原因 | 改法 |
|---|---|---|
| 出来是静止图 | 只写状态，没写变化 | 改成 A→B 的微变化 |
| 表情夸张像鬼脸 | 用了「咬牙切齿」「狰狞」 | 换成咬肌、牙关这类小肌肉词 |
| 脸糊、细节软 | 768p 基础生成 | 重要特写走 `H3-Regenerate-2K`，或改用眼部局部 |
| 情绪没到位 | 只有画面没有声音 | 呼吸／鼻息进 soundscape，环境音抽一拍 |
| 加了原著没有的戏 | 用肢体「翻译」表情 | 删掉肢体，只给脸 |

## 七、FACS 微表情配方精编

> FACS（面部动作编码系统）把表情拆成"哪块肌肉做什么"。**AU 编号只是内部索引，禁止写进提示词**——投喂只用下面的中文信号词或英文 kernel（kernel 全部是正向可见描述，符合 H3「只写有什么」与无负面机制，可直接进 `detailed_description`）。与 §二 的五维信号同源，这里补的是**区分度**（真假笑、对称不对称）和**时序**。

**时序三则（比选哪个表情更重要）**：
1. **峰值对齐台词重音字**——情绪最高点落在那句话的重音上，不在句尾；
2. **结尾留 0.3-0.5 秒余韵**——表情到顶后缓收，不戛然归零；
3. **真惊讶 1 秒内转走**——持续超过 1-2 秒的"惊讶"是演的；连续微表情最多 2 个变化，再多就是鬼脸。

**强度三档**：痕（几乎不可见，克制型角色全用这档）／显（清晰可见）／强 = 峰值那一镜取 §二各维度的上限级动作词（如瞳孔收缩+颈部筋绷起），一集仅爆点镜可用 1 次。

**高频配方（按红果文戏频率排序）**：

| 想要的感觉 | 可见信号 | 英文 kernel（可直接进 detailed_description） |
|---|---|---|
| 真笑 | 眼尾主动眯、眼下隆起，嘴角斜上扬，先嘴后眼约 0.3 秒 | *eyes crinkle at the outer corners, mouth corners lift naturally, warm and symmetrical* |
| 皮笑肉不笑 | 只动嘴角、眼睛完全不动，略不对称，收得快或僵住 | *only mouth corners pull up, eyes unmoved, slightly asymmetrical, the smile doesn't reach the eyes* |
| 冷怒（克制型主用） | 眉下压聚拢、上睑微瞪下睑收紧、唇抿成线，几乎不动 | *brows lowered and drawn together, hard staring eyes, lips press thin, contained stillness, minimal motion* |
| 强忍悲伤 | 内眉头上挑同时眉心拧、眼湿、唇越抿越紧——嘴越紧眼越湿张力越大 | *inner brows rise while pulling together, glistening eyes, pressed lips holding back* |
| 轻蔑 | **单侧**嘴角提起、微仰头、半垂睑俯视——不对称是关键，越淡越刺人 | *a subtle asymmetric raise of one mouth corner, chin tilts slightly up, looking down through half-lidded eyes* |
| 愣住/被说中 | 唇分一小缝、眉极轻一抬、一拍停顿，随后抿唇收回 | *lips part softly, brows flick up, a one-beat freeze, then the lips press and recover* |
| 隐忍/发狠前 | 唇变薄内收再压紧、眼睑收窄，爆发前的静止最压迫 | *lips thin and press, lids narrow, a held charged stillness before action* |
| 心虚泄露 | 嘴角一绷、眨眼变密、眼神先移再强行看回、一次吞咽——全部痕级 | *a fleeting lip press, increased blink rate, eyes dart then force back, one swallow, all involuntary* |
| 释然 | 眉心舒展、肩落下、缓缓吐气、嘴角松扬 | *the furrowed brow releases, shoulders drop with a slow exhale, mouth corners relax into a gentle lift* |
## 八、台词镜的表演下限（内容层 WARN · ACT）

> 判据实现在 `scripts/quality_score.py:check_acting()`，词表在 `scripts/emotion_trans.py`
> （`FACS_MAP` / `VAGUE_TERMS` / `find_vague()`）。这一条**永远只 WARN**：它指出「这一镜没在演」，
> 不阻断保存、不改 `render()` 的投喂稿。理由是本 skill 已有 10 条 FAIL 判据，再加硬门只会加剧报错疲劳。

**判什么**：镜行挂了台词时，这一镜的画面描述必须**同时**有两样东西，缺任一即提醒：

| 要素 | 认什么 | 正例 | 反例 |
|---|---|---|---|
| 具体神态 | FACS 四区（眉 / 眼 / 颧颊 / 嘴下颌）的**部位 + 肌肉动作**，或**明确目光落点** | 「牙关紧咬」「嘴角下压」「目光落在他手背上」「正眼看她」 | 「脸色恶狠」「她很愤怒」「表情复杂」 |
| 具体动作 | 动作行里至少一个**可执行动词**（手/脚/躯干/位移） | 「攥紧剑柄」「抬手推开木门」「回身夺照片」 | 「压着嗓子开口」「从喉间迸出怒喝」（发声不是表演动作） |

**空泛结果词**（`VAGUE_TERMS`）：开心 / 难过 / 愤怒 / 悲伤 / 冷漠 / 邪魅 / 冷笑 / 讥笑 / 恶狠 / 恨意……
出现在神态位（动作行 + 台词前置注/语气注，**不含 `<>` 里的台词正文**）即点名，
并用 `FACS_MAP` 给肌肉级改写建议。建议只进 WARN 文案，**不改稿**：

```text
「愤怒」→ 双眉紧压深锁，下颌咬肌凸起硬结，鼻翼轻张，胸口剧烈起伏一拍
「冷笑」→ 一侧嘴角短促上挑5毫米，下眼睑轻微收紧，下颌微扬
```

**不判的三种情况**（避免误杀）：

1. **远 / 全 / 空镜**（`shot_contract.NO_FACE_SIZES`）：C16 已按几何禁止这些景别写脸，
   在这里要求「瞳孔收缩」等于让导演两门都过不去——不判。
2. **没有台词的镜**：这不是台词镜，表演可以交给上下镜。
3. **纯表情镜的「缺动作」**：§五 允许近乎静止的纯表情特写（一集 ≤3 个，1-3 秒）。
   这类镜可以只有神态；**把台词标（画外）或挂到相邻反应镜**，ACT 的改法里已经写明这条路。

**与 §一「不许加戏」的关系**：ACT 要求的是**可拍信号**，不是给情绪补动作。
原著只写表情时，只把「难过」换成本节 §二 的肌肉信号，不要加握拳、砸桌、转身。

**真实稿的典型误报**：特写里只有道具/手部（婚书、照片、令牌）却挂着台词——画面里没有脸，
要求「神态」不成立。正确改法不是硬加表情，而是把这句标（画外）或挂到相邻反应镜。
