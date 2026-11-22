# MiniMax H3 每集视频提示词

> 依据官方两份指南整理：官方开源仓库 `MiniMax-AI/MiniMax-H3` 的 base-en.txt（T2VA/I2VA/FL2VA/L2VA 三字段基础格式）与 ref-en.txt（Full-Reference 六段式输出格式）——**两份的逐字副本在 `references/official/`**，出处、提交号、sha256 见 `official/README.md`，数值上限的 README 节选见 `official/readme-specs.md`；本文凡说「官方」都可在副本里逐词查到，`check_consistency.py` 会重算哈希。完整的 Prompting Guidance 官方原文明说没随仓库分发，只在 HuggingFace 发布页（`official/README.md` §四 引了那句）。
> **六段正文一律英文**，只有台词与画内文字保留原语言。Full-Reference 模式的 `detailed_description` 常规 350-500 英文词（对白密集集优先铺满对白时间线，不硬凑词数）。
> 规则来源分三层：**官方明文** / **实测**（社区踩坑，官方未写）/ **本项目约定**（如 `Image N = 图号`）。标「实测」的不要当官方规范引。
> **何时读**：写/查 H3 六段式依据、段间衔接、素材槽分配时；同一会话读一次就够。日常由 `drama.py scaffold` 生成 `model/ep-NNN.json`、填完 `apply` 一次编译，本文件只在查依据/例外/素材槽时读。

**目录**：§一 两种模式 / §二 一集怎么拆段（含段间衔接）/ §三 六段式模板 / §四 字段写法要点 / §五 素材绑定 / §六 硬约束 / §七 9 张素材怎么分配 / §八 多说话人高危提醒 / §九 机检与交付

## 一、两种模式，选哪个

| 模式 | 什么时候用 | 输出字段 |
|---|---|---|
| **Full-Reference（全能参考）** | **有角色/场景/道具资产图要投喂**——短剧主力模式 | 六段式 |
| T2VA（文生） | 零素材纯文字 | 三字段 |
| I2VA / FL2VA / L2VA | 有首帧/尾帧/首尾帧图 | 指令行 + 三字段 |

短剧连载必须锁定角色长相，所以**默认走 Full-Reference 六段式**。

> **两条官方路线，不是一主一备**：官方 README 明文——「H3-Context-IR is critical to the quality of the final output, so we strongly recommend **incorporating it into your generation pipeline** or **following the 'Prompting Guidance' to build your own context-processing system**」。也就是说官方给的选择是「接 Context-IR 服务」或「自己按规范建一套上下文层」，**没有说自建的一定比 Context-IR 差**。
> 本技能属于后者：六段式模板 + `check_h3.py` 机检就是那套「own context-processing system」，好处是可机检、参数透明、失败能定位到哪一句。**Context-IR 未开源**，只能走 `/video-generation-v2-h3-context-ir` 接口，把多模态输入自动增强成结构化提示词——素材组合极复杂、或本技能的机检反复不过而你又拿不到接口时，才改走它。
> 两条路线**二选一，不要在同一条请求里混写**（一边手写六段一边让 Context-IR 重排上下文，等于让两个口径互相改写，出了问题不知道该信谁）。

## 二、一集怎么拆段

H3 单次生成 **4-15 秒**。单集 60 秒，所以：

```
一集 60 秒 ÷ 每段 12-15 秒 ≈ 4-5 段
每段内含 2-5 个 [Shot N]
```

**这就是「逐镜头」的落地方式**：一条请求承载一段，段内在 `detailed_description` 里按 `[Shot N]` 逐镜描述。不要真的一镜一请求，成本会翻三倍且段间不连贯。

拆段原则：
- 在**场景切换**处断开（场景变了必然换段）
- 在**动作收尾**处断开（不要把动作劈成两半，H3 每段零记忆，劈开必穿帮）
- 每段末镜句尾写清**末帧状态**（谁、在哪、什么姿态、道具什么状态），供下一段首帧对齐

**文件里怎么排**：一集一份 `prompts/ep-NNN.md`，段与段之间用 `## 段 1 · 13s` / `## 段 2 · 12s` 标题或一行 `---` 隔开。**段头必须带秒数**（`13s` 或 `13 秒`，官方区间 4-15 的整数）：机检拿它当本段时间码的核对基准，段头没写就只能靠 `--duration` 或默认的 15 秒兜底，那种兜底会漏报「一段 10 秒的镜头写到 13 秒」这种超段。每段都是完整的六段式，**每段第一个字段必须是 `[subject_definitions]`**——机检就是靠这个段头切段的。一集 4-5 段＝4-5 个段头，只有一个段头说明只写了一段。

### 段间衔接：末帧回流（别只靠文字对齐）

上一节那条「末镜句尾写清末帧状态」是**弱约束**——文字挡不住发色、服制、道具位置的漂移。真正压住漂移的是把上段**末帧图**当下一段的**首帧锚**投进去：

1. 上段生成完，导出末帧 PNG，存 `assets/ref/ep-NNN-sN-last.png`
2. 下一段把它排成 **Image 1 / `<Picture 1>`**，其余角色、场景顺延。**投喂 role 互斥（官方硬规）**：这段全部素材（含帧锚图）都走 `role=reference_image`，帧锚图**不得**标 `role=first_frame`——官方 API 规定 first_frame/last_frame 与 reference 素材互斥，混投请求直接被拒
3. 六段式照写，`summary` 用组合类型，`retention_analysis` 单列一行：

```text
[summary]
[reference generation + keyframe completion] The target video continues from the
final state of the previous segment...

[retention_analysis]
<Picture 1> ([Shot 1] first frame): fully_preserved - the framing, wardrobe state,
and object positions of the previous segment's last frame are carried over.
```

4. `detailed_description` 首镜用官方句写锚：`[Shot 1] The shot begins from <Picture 1>.`。风格句位置**不变**，仍在 `[Shot 1]` 之前（Full-Reference 顺序）
5. 代价：占掉 1 张素材槽（9 张上限）。角色多于 6 人时优先保「首帧锚 + 主演 + 核心场景」，次要角色降级成文字描述

**接缝四律（写进 `detailed_description`，文字兜底，与首帧锚互补）**：

1. **末 1 秒硬定格**：段末镜最后 1 秒动作停住（收势/定身），这是给下一段首帧对齐的"停靠点"。末 1 秒**禁台词**——定格里说话会出音画错位。
2. **0.5 秒收束窗**：台词最晚在末 1 秒定格起点前 0.5 秒念完（语速预算按「镜长 − 1 − 0.5」算，见 `dialogue-doctor.md`）。段末镜若必须收台词，先让它说完，再留 0.5 秒空场收势。
3. **景别承接律**：跨段景别不要跳两级以上（特写 → 全景直接切会穿帮）。要跳，中间补一个建立/中景镜缓冲，或让下一段首镜从与上一段末景别相近处起。
4. **人物进出场律 + 背景锚点锁**：跨段续场时，末帧人物的**站位/朝向**就是下段首帧的起点；同场景固定物件位置（母版那三件）在 `detailed_description` 里**逐字复述锁位**，防跨段漂移。人物离场记方向（左出右入），回场方向相反。

**末帧可截性四要件（出稿自检 + 截帧前人眼核对 · 只做判据，不写进正文）**：

| 要件 | 判据 |
|---|---|
| ① 人在场 | 本段摆位全部人物都在画面内，无遮挡无出画（漏一个人 → 下段必缺人） |
| ② 朝向可用 | 主要人物面部/身体朝向可辨认；下段若需正脸，末帧不得全背对 |
| ③ 锚点可见 | 每名人物身后/侧后方至少一个可辨识背景物（墙/门/窗/柱/桌沿/灯位）清晰可辨 |
| ④ 无压屏 | 无字幕、水印、Logo、台标压住人物或背景锚点 |

> 四要件是「这一帧够不够格当下一段参考图」的判据——正文仍只写「末 1 秒定格」一句 + 前置 0.5 秒收束描述，不另起尾行。末镜景别以中全景/中景为主（装下本段全部在场人物），⛔ 禁大远景/远景收束（人物过小，尾帧提供不了脸部信息，伤主角脸一致）。

**末帧不可用时的三级处置（能用上面的不用下面的）**：

1. **反向重设计上一段末镜（首选）**——回头改上一段末 1 秒（定格区）与其前 0.5 秒（收束窗）：把收势、构图、朝向重新设计成「全员在场、无遮挡、无字幕压屏、锚点可辨、朝向可承接」的可截形态。下一段首帧质量，一半由上一段的尾巴决定；
2. **回退重绘**——依据是人眼看实际末帧（不是读文字），重绘图纳入段缝画面锁；
3. **末镜本身是空镜**——该段缝本来就不需要人物接续，直接按换机位硬切处理。

**只在接缝处用**：同场景跨段继续、动作被切段时才锚；换场景的那段不需要，用新的场景母版起段。

**别混格式**：若这段只需要首帧、不需要角色图，可退回 base 格式（I2VA 对齐行 + 三字段），此时风格句写在 `[Shot 1]` **之后**，对齐行原句：

```text
For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.
```

六段式与三字段**不能混在同一条提示词里**。

## 三、六段式模板（Full-Reference · 照这个顺序写，不可调换）

```text
[subject_definitions]
Image 1 = CHR-001 (Ye Fei 母图); Image 2 = CHR-002 (Lu Shiyan 母图); Image 3 = SCN-001 (民政局门口 母版).
<Subject 1> is the young woman in Image 1, with long black hair tied loosely,
pale oval face, thin brows, a faint mole under her right eye, wearing a washed
grey coat over a white knit sweater, holding a household registration booklet.
<Subject 2> is the man in Image 2, with short black hair combed back, sharp
jawline, cold flat gaze, wearing a charcoal suit, carrying a thin folder.
<Subject 3> is the civil affairs bureau entrance in Image 3, a grey stone
staircase with a low iron railing, overcast winter daylight.
<Audio 1> is the voice-timbre reference for <Subject 1> (S2).

[summary]
[reference generation] The target video shows <Subject 1> and <Subject 2>
exchanging words on the staircase of <Subject 3>, ending with <Subject 2> tearing
up a marriage certificate. <Audio 1> guides <Subject 1>'s vocal delivery.

[retention_analysis]
<Subject 1> (appears in [Shot 1], [Shot 3]): fully_preserved - her identity, grey
coat, and low hoarse voice are retained.
<Subject 2> (appears in [Shot 2], [Shot 4]): fully_preserved - his sharp jawline,
charcoal suit, and clipped fast voice are retained.
<Subject 3> (appears in [Shot 1], [Shot 2]): partially_preserved - the stone
staircase and railing are retained.
<Audio 1>: reference - its low, hoarse timbre guides <Subject 1>'s delivery
without copying the original signal.

[detailed_description]
Cinematic realism, flat overcast winter daylight, medium depth of field.
[Shot 1] <Subject 3> in a wide establishing shot. <Subject 1> stands two steps
below the landing, both hands gripping the booklet, knuckles pale.
[Shot 2] At 00:04.000, the camera cuts to a medium close-up of <Subject 2>
walking down the steps, gaze fixed past her shoulder.
<Subject 2> (S1), the man with a deep, clipped, fast voice, says at a brisk pace:
<d>[Chinese] 签了它，我们两清。</d>
[Shot 3] At 00:08.500, the shot cuts to a medium close-up of <Subject 1>. Her
feet stay planted. Wind lifts the corner of the booklet and she presses it down.
<Subject 1> (S2), the woman with a low, slightly hoarse, slow voice, says at an even pace:
<d>[Chinese] 你就这么急？</d>

[overall_soundscape]
Light winter wind, distant traffic hum, a flagpole rope clinking, footsteps on
stone, paper rustling.

[non_diegetic_music]
Sparse low piano, single notes, faint string drone underneath.
```

## 四、字段写法要点

### subject_definitions

- 每个可复用内容一行，**先定义后引用**，标签形如 `<Subject N>`
- **人物必须给足**：年龄、性别、发式、脸型、眉、眼、痣/疤等识别点、服装、持物、**音色（pitch / timbre / rate）**
- 音色是防串音的关键：同段多个说话人时，音高和语速要**反着写**（一低一高、一慢一快）
- **发声绑定用官方内联写法**：说话时直接写 **`<Subject N> (Sx)`**（官方 ref-en §5.4：`<Subject N>` 是视觉主体，`(Sx)` 是发声来源）。例：`<Subject 2> (S1) turns toward the woman and says, <d>[English] …</d>`。`(Sx)` 按**本段实际开口顺序**从 S1 起，和 Subject 编号无关；同一主体只能有一个 `(Sx)`，同一个 `(Sx)` 也只能属于一个主体。旧写法在定义行末尾写 `He/She speaks as (Sx).`，机检仍兼容，但模板与示例不再使用。`<d>` 里出现的每个 `(Sx)`（含复合 `(S1,S2)`）都必须能落到某个主体上（`check_h3.py` 会拦）
- 用 `<Audio N>` 锁音色时，行内 `(Sx)` 必须与该主体声明的 `(Sx)` 一致，不能张冠李戴
- 一个 `<Subject N>` 可从多张资产拼出（如「外貌来自 Image 1、动作来自 `<Video 1>`」），逐源说明
- 末行写 `Role:` 说明各主体锁什么（锁形象 / 锁场景 / 锁道具）

#### 四种标签（别混用）

| 标签 | 含义 | 短剧里何时用 |
|---|---|---|
| `<Subject N>` | 从资产中抽象出的**可复用可见内容**（人/物/场景/服装/道具/风格/动作/表情） | **角色、场景、道具**——主力 |
| `<Picture N>` | 作为**具体目标帧 / 分镜锚点**的图（首帧/关键帧/尾帧/分镜板） | 极少；只在锁动作起止态、段间帧衔接时用。**仅用来定义人物/场景/道具的图不标 `<Picture N>`，写平台槽位 `Image N`** |
| `<Video N>` | 被**编辑 / 续接 / 提供整片结构**的源视频 | 几乎不用（短剧不做视频编辑） |
| `<Audio N>` | 被**复制或参考**的音频信号 | 锁音色时用：`<Audio N> is the voice-timbre reference for <Subject N> (Sx)` |

> 一个视频文件带声音**不会自动产生** `<Audio N>`；只有当该音频有活跃角色（被复制/被参考）时才定义。

### summary

**必须以方括号 task-type 前缀开头**，一段英文概述目标视频与参考关系，**不引入新标签**。可组合多个类型（用 ` + `，不重复）：

| Task type | 何时用 |
|---|---|
| `reference generation` | 资产只做生成参考（不锁帧、不编辑源视频）——**短剧默认** |
| `keyframe completion` | 图片做首帧/关键帧/尾帧锚点 |
| `video editing` | 直接编辑源视频 |
| `video continuation` | 从源视频续接 |
| `audio reuse` | 音频信号整体/部分复制 |
| `audio reference` | 只参考音色/风格/节奏，不抄信号——**短剧锁音色默认** |

例：锁了角色音色 → `[reference generation + audio reference]`；只用图锁形象 → `[reference generation]`。

### retention_analysis

每行对应一个 `<Subject N>` / `<Picture N>` / `<Video N>` / `<Audio N>`，取值固定为以下英文词（**禁止在 retention 里写 (Sx) 说话人编号**）：

**可见内容**（Subject/Picture/Video）：

| 标记 | 含义 |
|---|---|
| `fully_preserved` | 定义的特征**全部保留** |
| `partially_preserved` | 仍被使用，但部分特征被改 |
| `attribute_transfer` | 特征被**转移到另一个目标主体** |
| `weak_reference` | 仅保留大致的风格/类别/构图相似 |

**音频**（Audio）：

| 标记 | 含义 |
|---|---|
| `fully_copy` | 源音频整体作为目标完整音轨 |
| `partially_copy` | 只复制部分时间/声层，或复制后增删替换 |
| `reference` | 不抄信号，只参考音色/节奏/风格/台词内容/声效质感——**短剧锁音色默认** |
| `weak_reference` | 只保留大致的类别/氛围相似 |

写法（写明出现在哪些镜 + 保留了什么具体特征）：

```text
<Subject 1> (appears in [Shot 1], [Shot 3]): fully_preserved - her identity, grey coat, and low hoarse voice are retained.
<Audio 1>: reference - its low, hoarse timbre guides <Subject 1>'s delivery without copying the original signal.
```

### detailed_description

- **Full-Reference 模式在 `[Shot 1]` 之前**先写 1-2 句总风格（光位/色温/景深/材质），不要整块塞画风锁，也不要写"电影感""唯美"这类空词。**注意顺序：Base 模式风格写在 `[Shot 1]` 之后，Full-Reference 写在 `[Shot 1]` 之前。**
- 首镜 `[Shot 1]` **不带时间戳**；后续 `At MM:SS.mmm,` 严格递增且不超过段时长
- 切镜用官方绑定短语，只用这五个：`the camera cuts to` / `the shot cuts to` / `the shot transitions to` / `the shot changes to` / `the shot switches to`
- **不要用 cross-dissolve / fade / wipe**，除非剧本明确要求
- 景别或角度微变时优先**移动机位**，不要切镜
- `[Shot 1]` 必须有一个**具名主体**，禁止「X 与 Y 同框」这种并列句式（会把同一张脸渲染成两张）
- **人物和场景必须用 `<Subject N>` 引用，不要只写名字。** 只写「Lin Wan stands…」等于没把参考图绑定到这个主体，白占素材槽
- 说话人绑定写作 **`<Subject N> (Sx)`**：`<Subject 2> (S1) turns toward the woman and says…`
- 空镜写成 `<Subject N> in an empty shot: …`，每段**至多 1 个空镜**
- 禁止悬空指代：「这只手」写成「她的右手」
- 只写**有什么**，不写「不要出现 X」——模型对否定不敏感，被禁的词根留在正文里照样会被画出来（H3 官方无 negative prompt 机制，base-en.txt 逐词核过）。实在需要排除时用**禁令三改法**（社区实践）：① **换词根**——「无血腥」→「嘴角只有一道浅痕」；② **主体优先句式**——把画面塞满真实内容，模型没有余量再生成违禁物（`the desk holds only a lamp and a letter`）；③ **触发器移除**——删掉会诱发该元素的上游词（写了「战场」就会来路人甲，改成「空旷的山道」）。`no extra people / no text` 这类短禁句只作兜底，不作主防线
- 抽象形容换成具象：不写成线/如注/轻蜷，写「雨滴砸在手背上溅开」
- **情绪镜只写脸**：给 A→B 的微变化（咬肌跳一下、视线下移半寸），纯表情镜**不要切手**；画面几乎不动时靠声轨撑（一声鼻息 + 环境音抽一拍）。细则见 `emotion-shots.md`
- **表演翻译成可见事实**：场次的目标/障碍/潜台词/节拍只留在 `fidelity/ep-NNN.json`，不进提示词。落进 `[Shot N]` 的只有四样——**走位（距离/高度）、视线、手部动作、呼吸节奏**；一次手段变化对一次切镜。禁止 `she wants to…` / `he tries to…` / `subtext` / `她心里…`：H3 没有这些字段，写了会被当画面内容渲染。完整映射表见 `scene-direction.md`
- **每镜最低三要素**（实测层）：每个 `[Shot N]` 里写清 ① 人物**位置/姿态**、② **背景元素**（至少一个可见物，防"悬浮头"空底）、③ 需要变光时写**光线变化**。背景元素写在动作句里自然带出：`splinters spin out toward the right edge of frame`
- **光影单一基准（段级继承）**（实测层）：`[Shot 1]` 之前那句总风格就是**本段光影的唯一基准**，后续镜行**只写增量**（"a shadow crosses his face"），不逐镜复述光位——逐镜都写一遍既费词数，还会让模型每次重新打光，反而漂

#### 机位三维度（motion type + amplitude + speed）

机位动作写成**句内自然英文**，不堆标签。幅度和速度只在影响结果时写（中幅度/常规速度可省）：

```
The camera pushes in with small amplitude at slow speed toward the folded letter in her hands.
The camera pans right with large amplitude at fast speed, revealing the open doorway.
```

机位词表：`Zoom In/Out`、`Push In/Pull Out`、`Pan Left/Right`、`Truck Left/Right`、`Tilt Up/Down`、`Pedestal Up/Down`、`Arc Shot`、`Tracking Shot`、`Static Shot`、`Shake Slightly/Strongly`、`POV`、`Roll Clockwise/Counterclockwise`。幅度：`with small/large amplitude`；速度：`at slow/fast speed`。

### 台词与口型控制（Lip-Sync & Audio Modes）

> **关键原则（吸收 Toonflow 视听物理隔离）**：生视频模型最容易出现内心独白乱对口型、双人同框说话人错位、或全员张嘴融化。必须对台词性质做严格的物理隔离与口型绑定！

公式：`说话人身份短语 (S编号) says <语气/语速>: <d>[Chinese] 台词原文</d>`

```text
The young woman with a low, hoarse, slow voice (S2) says at an even pace with active lip-sync:
<d>[Chinese] 你就这么急？</d>
```

#### 四种台词口型模式规范（必选其一）：
1. **普通对白（Dialogue · 激活口型）**：
   ```text
   <Subject 2> (S2) says at an even pace with active lip-sync: <d>[Chinese] 你就这么急？</d>
   (Note: only <Subject 2> (S2) moves lips to match the speech; <Subject 1> keeps lips closed listening.)
   ```
2. **内心独白（Inner Monologue / OS · 严禁张嘴）**：
   剧本出现 `(OS)` 或 `(内心独白)` 时，**禁止**写普通 says，强制标明 `inner monologue` 与 `silent lips`：
   ```text
   <Subject 1> (S1) in an inner monologue: <d>[Chinese] 原来三年前出卖我的，真的是你。</d>
   while his mouth remains firmly closed with silent lips, no mouth movement.
   ```
3. **画外音 / 旁白（Voiceover / VO · 全员闭嘴）**：
   ```text
   <Subject 1> (S1) says in an off-screen voiceover: <d>[Chinese] 那天夜里，整个宗门只活下来三个人。</d>
   while all visible characters on screen maintain completely closed lips, not speaking.
   ```
4. **无台词反应镜（Reaction / Ambient · 呼吸与环境声）**：
   无台词时不写 `<d>` 标签，只写呼吸、微表情与环境动效：
   ```text
   No dialogue. <Subject 1> maintains heavy silent breathing, jaw tight; sound of heavy rain lashing against the wooden frame.
   ```

---

### 结构化通用模型靶向模板（吸收 Toonflow 通用分镜/视频模式）

当使用支持纯 JSON 或多模态指令的视频/图像生成引擎（如 Nanobanana、Gemini、Wan 2.6、Flux 等）时，可直接调用以下结构化提示词标准契约：

#### 1. 结构化多参考图分镜首帧模板 (JSON Schema)
```json
{
  "role": "Create the confirmed storyboard frame while preserving the identities and spatial continuity of the supplied references.",
  "character_reference": [
    { "ref": "{{ref 1}}", "description": "Verified facial features, hairstyle, and wardrobe of Character A" },
    { "ref": "{{ref 2}}", "description": "Verified facial features, posture, and wardrobe of Character B" }
  ],
  "scene_reference": { "ref": "{{ref 3}}", "description": "Verified interior/exterior lighting and spatial geometry" },
  "continuity_rules": [
    "Preserve confirmed face, hairstyle, wardrobe, and prop ownership without mutation",
    "Keep adopted environment and established directional lighting",
    "Change ONLY framing, pose, eye-line, and expression specified in this shot",
    "Do NOT introduce unscripted bystanders, floating text, or watermark"
  ],
  "shot": {
    "scene_and_framing": "Eye-level medium two-shot, Character A left-frame 3/4 profile looking right, Character B right-frame looking left",
    "subject_and_action": "Character A points firmly at the dossier; Character B grips edge of table with grim expression",
    "style": "Cinematic 16:9, anamorphic bokeh, grounded realistic drama, muted natural color grading"
  },
  "negative": "Subtitles, watermark, identity drift, mutated hands, extra limbs, cartoonish exaggeration"
}
```

#### 2. 连续视频五段式时序模板 (Visual-Motion-Camera-Audio-Narrative)
适用于需要精细时间段动作控制（如 0-5s / 5-10s）的视频模型：
```text
[Visual]
<Subject 1>: verified identity anchors, seated left-foreground, active speaker.
<Subject 2>: verified identity anchors, standing right-background, silent listener.
Setting: <Scene 1> with directional cold moonlight from camera left.

[Motion]
0s-3.5s: <Subject 1> leans slightly forward, slamming palm on table; <Subject 2> flinches back half a step.
3.5s-7.0s: <Subject 1> holds position staring upward; <Subject 2> clenches fists, eyes wavering.

[Camera]
Medium shot, eye-level, slow subtle push-in toward <Subject 1> with small amplitude; continuous take without cut.

[Audio]
0s-3.0s: "[Chinese] 这一千万，你吞得下去吗？" — <Subject 1> (active lip-sync).
3.0s-7.0s: No dialogue; heavy tension, audible clock ticking and muffled thunderstorm outside.

[Narrative]
Power inversion beat: <Subject 1> seizes complete dominant authority over <Subject 2>.
```

- `(Sx)` 按**目标视频实际发声顺序**从 S1 起编，跨镜复用同一 ID，不说话的配角不给编号；多人同时说用复合 ID `(S1,S2)`
- 说话人若对应已定义主体，写成 **`<Subject N> (Sx)`**；`<Subject N>` 是视觉主体、(Sx) 是发声来源
- `<d>` 内只放语言标签 + 台词原文，**逐字不改**（含标点）
- **官方 `<d>` 文本清洗**（ref-en §5.4）：直接复用参考音频里的台词/旁白/歌词时逐字保留原语言；听不清的音节写 `[unclear]`，**不要猜、不要改写**。标点只用表达句子所需的基本符号 `, . ? !`，删掉重复波浪号、emoji、项目符号和装饰性标点；陈述句以 `.`、疑问句以 `?`、感叹句以 `!` 收尾。只参考音色、不复用内容时，不要照抄参考音频的原台词
- 语气必须写在 `<d>` **外面**，写进 `<d>` 里会被当成画面信息渲染
- 语气词要**具体可执行**（官方示例：`playful tone` / `amused cadence` / `measured delivery` / `at a brisk pace`），不写 `angry` / `sad` 这类裸情绪词——模型只能执行出泛化的吼叫或哭腔；语气来源：剧本层标点与重音 + 台账 `voice` 音色锚
- 画外声用官方固定公式（**固定短语 + 每个画外 `<d>` 块后紧跟闭口证据**）：

```text
<Subject 1> (S1) says in an off-screen voiceover: <d>[Chinese] …</d>
while his lips remain completely closed.
```

 - **心声**：同一公式加 `as an inner monologue`——`<Subject 1> (S1) says in an off-screen voiceover as an inner monologue: <d>…</d> while her lips remain completely closed.`
 - **电话/广播**：说话人不在画面里，写介质与画面倾听者的闭口——`A clipped male voice (S1) says through the phone speaker: <d>…</d> while the on-screen woman's lips remain completely closed.`
 - **说话人没有对应主体**（旁白、只出声不露脸的人）：官方允许「稳定声音描述 + `(Sx)`」，如 `A low, hoarse male voice (S1) says in an off-screen voiceover: …`；这不是未绑定。同一集里声音描述逐字稳定，别这段 low、那段 deep。
 - **配额与四种标记的完整规则**见 `voiceover-weaving.md`（本项目：每集合词 ≤30% 是画外音/心声；每段心声 ≤1 块）。

- **台词跨切镜**：同一句台词跨镜头，在两段连接处都写 `<scenetrans>` 并说明音频跨镜延续（`continues seamlessly across the cut`）；台词被视频结尾截断用 `<cutoff>`
- **画内文字**（招牌/字幕/纸条/界面）用英文双引号包住原语言原文，不翻译：

```text
A red neon sign reading "营业中" glows above the doorway.
```

### overall_soundscape / non_diegetic_music

- 环境音、物理音、非语言人声 → `overall_soundscape`（1-4 句连续段落）
- BGM → `non_diegetic_music`（1-3 句，写乐器/速度/节奏/动态，不写抽象情绪词）
- **台词一律不进这两段**（对白/演唱/现场音乐只留在 detailed_description）
- 非对白人声（轻笑、抽气、窃语）要么清理掉，要么写进 soundscape 当群杂，**不要留在正文**
- 无配乐时 `non_diegetic_music` 写 `N/A`（除非用户明确要求全片静音，才在 soundscape 也写 `N/A`）
- 用 `<Audio N>` 时，把复制/参考关系写进对应声层：环境音效写进 soundscape、观众向配乐写进 music；同一音频两种角色则两段各写一句

## 五、素材绑定：Image N = 图号（必做）

> **口径澄清（2026-10-24 对照官方 ref-en.txt）**：官方对参考图**没有**"第 1 张图 = `<Subject 1>`"的绑定条文——官方口径是 **Subject 按内容单元抽象定义，一个 Subject 可来自多张资产，一张资产也可供多个 Subject**。下面的"按投喂顺序一一绑定"是**本项目约定**：它把编号规则变简单、可机检、好排错，实测有效，但不要当官方规范引用。

**本项目的绑定纪律**：参考图按投喂顺序对应 `<Subject N>`——第 1 张图就是 `<Subject 1>`。顺序错了，人物就串了。

所以每段的 `subject_definitions` **第一行必须写死绑定关系**：

```text
[subject_definitions]
Image 1 = CHR-001 (Ye Fei 母图); Image 2 = SCN-001 (紫竹林 母版).
<Subject 1> is Ye Fei in Image 1, ...
<Subject 2> is a purple bamboo grove in Image 2 ...
Role: Image 1 locks the appearance of <Subject 1>; Image 2 locks the location of <Subject 2>.
```

三条规矩：

1. **Image N 与 `<Subject N>` 必须一一对应**，数量相等、编号一致；每段 `subject_definitions` 末尾还要有 `Role:` 行逐图说明「这张图给哪个 Subject 提供什么」（官方 ref-en §2.1 口径）。机检对缺失只报 WARN（不阻塞），但这条错了就是人物串脸，**交付前必须自己逐段核**。
 两套指代别混：`Image N` = 平台槽位（投喂的第几张图），用来定义 Subject 的来源；`<Picture N>` = 帧锚（首帧/关键帧/尾帧），只在段间帧衔接时出现。**图源写 `in Image 1`，不要写成 `in <Picture 1>`**，否则模型会当成帧锚去对齐构图。
2. **每段独立重编，按该段投喂顺序排**。同一张 CHR-001 在段 5 是 Image 1、在段 6 也可能是 Image 2——取决于这段先投谁。**不要照搬上一段的顺序。**
 两套编号互不决定：Subject 号跟投喂顺序，`(Sx)` 跟本段实际发声顺序，谁先开口不影响谁是 Subject 1。
3. **`conditions` 数组顺序必须等于提示词里的 Image 顺序**。机检覆盖不到——连同框人数、母图是否真出、同性别多说话人拆没拆，一并回 `SKILL.md` ⑤「机检看不到、必须人核的四条」逐条过（那一段是唯一真源，本文件不再抄一遍条目）。

图号前缀（角色/场景/道具/群像/音色锚）的唯一真源是 `asset-prompts.md` §六「图号约定」那一行，本文件不复制——`check_consistency.py` 拿那一行跟各检查器的图号正则对账，抄第二份就是给自己造分叉。

**整集还要有一张给用户看的投喂总表**（放提示词文件顶部，不进任何段的 H3 正文；`build_h3.py` 装配时自动生成，手写提示词也要补上）。`check_h3.py` 会拿这张表与各段 `Image N = 图号` 行对账——缺表、缺段、顺序或图号对不上都报 WARN：

| 段 | Image N | 图号 | 资产 | 控制什么 |
|---|---|---|---|---|
| 1 | Image 1 | CHR-001 | 叶飞 | 脸型骨相、发型、服制 |
| 1 | Image 2 | SCN-001 | 紫竹林 | 空间结构、固定物件位置 |

**缺图时降级**：把该主体的参考图降级为**文字描述**写进定义行，不写假的 Image 行。信息不丢，只丢「图锁定」强度。

**状态变体段（人物/场景/道具处于异常状态时）**：状态版图号带 `-S` 后缀（`CHR-001-S1 叶飞·重伤`），在 Image 行照常挂，定义行写「脸锁段复述 + 状态项」。判定、出图、生效区间、登记、与换装的分工，**唯一真源是 `asset-state-ledger.md`**，此处只立两条纪律：

1. **一段内同一主体只允许一个状态**——状态版与基态版不同段混投：`Image N = CHR-001` 和 `Image M = CHR-001-S1` 出现在同一段，等于让模型自己挑一个，必串。
2. **状态恢复段换回基态图号**，正文写恢复的可见事实（「她擦掉颧骨上的血，站直」），不写「恢复原状 / 回到之前」这类空词。
3. **状态段与亲密关系同框叠加时先拆段再升级**：状态版占投喂槽（每张 = 1 个 Image 额度），9 张配额内优先级低于基态母图（`asset-state-ledger.md` §〇 预算纪律）。

**音频参考（锁音色）**：另备一段配音/参考音频作 `<Audio N> is the voice-timbre reference for <Subject N> (Sx)`，retention 记 `reference`。参考音频 ≤ 3 段，且必须同时有图或视频。**图上零文字、零声纹波形。**

## 六、硬约束

| 项 | 值 |
|---|---|
| 单段时长 | 4-15 秒（**整数秒**取值：4,5,…,15） |
| 模型变体 | `MiniMax-H3`（768P/2K，4-15s，正片）· `MiniMax-H3-Highspeed`（768P，4-15s）· `MiniMax-H3-Lite`（480P/768P，4-15s）· `MiniMax-H3-Max`（480P/768P，**5-15s，不支持 4 秒与 2K**，调试试错用） |
| 单镜时长 | ≥ 1.5 秒【实测】——短于此做不出有效动作，只有糊；≤ 6 秒【实测，拆镜或补次要动作（机检 WARN）（纯表情镜 1-1.5s 豁免见 emotion-shots.md §五） |
| 每段镜数 | 7-10 秒 2-3 镜；11-15 秒 3-5 镜【实测】（真源 `check_h3.py` 的 `SEG_SHOT_BUDGET`，`action-craft.md` §一 与 `xuanhuan-spells.md` §六 的同款表都由它派生，改一处要三处同改，机检会抓） |
| 参考图 | ≤ 9 张 |
| 参考视频 | ≤ 3 段（每段 2-15s，总 ≤15s） |
| 参考音频 | ≤ 3 段，且必须同时有图或视频 |
| 素材总数 | ≤ 12 个 |
| 画幅 | 16:9（本项目） |
| 输出 | 24 FPS，32 kHz 立体声 |
| 正文语言 | 英文 |
| summary 前缀 | 必带方括号 task-type |
| 字段集合 | 六段固定、顺序固定，**不新增字段**（意图/潜台词/情绪标签一律转成可见事实写进 `[Shot N]`） |
| detailed_description 词数 | 常规 350-500 英文词（对白集优先铺满对白时间线） |
| 单段提示词字符上限 | ≤7000 字符（**官方 Prompt length limit**；超限请求被拒，check_h3.py 直接 FAIL） |

**官方 API 输入规格**（2026-10-25 核对 `platform.minimax.io/docs/guides/video-generation.md` 与 `api-reference/video-generation-v2-create.md`；格式、大小、时长机检看不到，交付前逐项人核）：

| 项 | 官方限 | 备注 |
|---|---|---|
| 参考图 | 参考图 ≤ 9 张（首帧 ≤ 1、尾帧 ≤ 1） | JPG/JPEG/PNG/WEBP/HEIC/HEIF；单张 ≤ 30 MB；宽高 [256, 5760] px；宽高比 [0.4, 2.5] |
| 参考视频 | 视频 ≤ 3 段 | MP4/MOV；H.264/AVC 或 H.265/HEVC，音轨 AAC/MP3；单段 ≤ 50 MB；每段 2-15s、总 ≤ 15s；宽高 [256, 5760]、比例 [0.4, 2.5] |
| 参考音频 | 音频 ≤ 3 段 | WAV/MP3；单段 ≤ 15 MB；每段 2-15s、总 ≤ 15s；**不能作为唯一输入**，必须同时有图或视频 |
| 混合输入 | 混合输入 ≤ 12 个文件 | 请求体总计 ≤ 64 MB；大文件用公网 URL，不要塞 Base64 |
| 提示词 | ≤ 7000 字符 | 每条请求必须有一个非空 text |
| 画幅 | t2va 必须显式给 ratio，不能 adaptive；i2va/fl2va 由输入图决定，ratio 只能是 adaptive | H3-Lite 暂不支持 adaptive；`extra.prompt_expansion_mode` 只有 H3-Max 认（默认 `balanced`） |
| 语言 | 11 种稳定支持 | 阿拉伯语/中文/英语/法语/德语/意大利语/日语/韩语/葡萄牙语/俄语/西班牙语；其他语言支持程度不一 |
| 任务保留 | 7 天 | 查询/列表/删除只覆盖最近 7 天，生成完及时下载 |

**官方请求没有 `seed` / `watermark` / `negative_prompt` 参数**：不要承诺「固定 seed」或「加负向词去掉 X」。要排除某物只能改正向写法（§四「禁令三改法」）。

**画质链路**（官方 README）：`H3-Base` 直接出的就是 768p（短边）、24 FPS、32 kHz 立体声；要 2K 得再接 `H3-Regenerate-2K`，用原始上下文把 768p 结果重生成一遍——它恢复的是细节与小字，救不了动作编排。官方另有 `H3-Context-IR` 可把多模态输入自动序列化成 Base 能吃的结构（本项目自建六段式上下文层，两条官方路线的取舍见 §一）。一句话：**提示词决定动作对不对，2K 重生成决定清不清楚**；正片交付按「768p 生成 → 2K 重生成」两步走。

## 七、9 张素材怎么分配

**只投角色母图、场景母版、道具图**；四格板、九宫格、五官特写一律不投（它们含拼版边界与重复脸，模型会当画面内容渲染）。按优先级投：

1. **首帧/尾帧锚图**（锁动作起止态，最高优先）
2. **主要角色**母图，每人 1 张
3. **核心场景**母版 1 张
4. 次要角色
5. 道具（多件拼一板算 1 张）

超限时，把靠后的素材降级——降法只有 §五「缺图时降级」那一条，此处不重述。

**别把额度浪费在定义了却不引用的素材上**：给了图但正文一次没提到的主体，白占一个槽位。

## 八、多说话人高危提醒

实测中反复出现的问题（**非官方声明**）：**同性别多说话人容易串音**（模型按音高/共振峰分人，不按提示词绑定）。缓解四条：

1. 声学画像拉满对比（音高、音质、语速反着写）
2. 一段尽量只留一个开口者，多人对话**拆段**
3. 清掉非对白人声词（一句未格式化的 chuckle 就能打乱全段路由）
4. 声音只前进不回头，A→B→A 恢复旧声必翻车

**实操结论**：男女主对话尽量拆成两段，各自主导；同性别配角对谈能改就改成旁听。

## 九、机检与交付

写完每集跑：

```bash
python <技能目录>/scripts/check_h3.py --project <项目目录>
```

`--project` 指到项目目录即可（自动取其中的 `prompts/`）。**段时长不用再手传**：每段段头写了秒数（`## 段 1 · 13s`）就以它为准；只在临时查单个文件时才用 `--duration 12` 兜底。写了 `--duration` 也只当段头没标秒数时生效。

FAIL 清零。重点看：时间码递增、切镜动词、正文中文残留、标签引用了却没定义、summary 前缀、retention 取值、(Sx) 顺序、Image/Subject 绑定。交付前再跑 `check_delivery.py` 确认三层齐全。

**机检口径的三条解释**（免得对着报错信息猜）：

- **素材槽按「整段里出现过的标签」数，不按 `<Subject>` 数**。`check_h3.py` 把 `Image N`、`<Video N>`、末帧回流锚图的 `<Picture N>` 和 `<Audio N>` 各自去重后对 ≤9/≤3/≤3/≤12 这四条官方限——**统计范围是整段正文，不只看 `[subject_definitions]`**：在 `[Shot 3]` 里写一句 `cut to <Video 2>`，那路视频就真的占一个官方视频槽，只按定义块计数会漏报。纯文字定义的 `<Subject>`（超限时降级成文字的那几个，§七）不占图槽，所以主体数 >9 只报 WARN，不 FAIL。槽位松了不等于画面能塞——一帧里站几个人机检看不见，那条上限归 `SKILL.md` ⑤ 的人工核验。
- **`(S1,S2)` 这种复合发声算两个说话人**，两个编号都得能落到主体上（官方内联写法 `<Subject 1> and <Subject 2> (S1,S2)`，或旧声明 `speaks as (Sx)`）。齐唱/重叠喊话写成一个标签不等于绑定了一个人。
- **叠化/淡入淡出默认 FAIL，但不是死路**。剧本确实写了「【转场】叠化」时，跑 `check_h3.py --allow-dissolve` 放行（降级成 WARN，仍要抽查成片）。⛔ 不许为了让门闭嘴把剧本的叠化改成硬切——那是改导演意图，不是修提示词。
## 十、故事板（独立产物，不进投喂）

> 形态来源：`.laoli-ref/sd-storyboard-engine_references/storyboard-sheet-template.md`（七态动作相位 / 每段一张 / 出口帧＝下段入口帧 / 面板边界≠剪辑点）。

### 10.1 它是什么、不是什么

| | 故事板（本节） | 投喂稿 `prompts/ep-NNN.md` |
|---|---|---|
| 产物 | `<项目>/previs/ep-NNN.md`（新目录，**不在 `prompts/` 下**） | `prompts/ep-NNN.md` |
| 内容 | 每段一张多面板：格号 / 相位 / 镜号 / 景别 / 机位 / 主体 / 出口帧 / 段缝落差 | 可直接发 MiniMax 的六段式英文正文 |
| 生成 | `build_h3.render_board()`（只读，**不写盘、不补锚点、不调出图**） | `build_h3.render()`（唯一投喂源） |
| 机检 | **不参与** `check_h3` 的投喂校验 | `check_h3.py` 逐段判 FAIL |
| 素材槽 | **不占**任何 Image 槽（纯文本提示词） | 按官方 ≤9/≤3/≤3/≤12 计 |

⛔ **两条红线**：① 故事板一个字都不进 `prompts/`、不进 `render()` 输出（`--self-test` 有断言）；② 故事板**不调用出图**，与素材形态 E 锁一致——它只是"这场戏怎么演"的文字预演，不是参考图。

### 10.2 格数下限（判类真源）

| 类型 | 格数 | 版式 | 判据（真源） |
|---|---|---|---|
| 文戏 | 4 | 2×2 四宫格 | 集标题无「（打戏）」 |
| 打戏 | 6 | 2×3 六宫格 | 集标题带「（打戏）」（`check_script.FIGHT_MARKER_RE`，全/半角括号都认），或契约 `is_combat=true`（`drama_core` 按同一标记写入） |
| 群战 | 8~9 | 2×4 / 3×3 | **打戏集 + 本段 ≥3 名角色主体**（3 人→8 格，≥4 人→9 格）；阈值与 `blocking.md`「≥3 人同框＝群戏」同源 |

非打戏的多人同框**不升格**：对话戏按动作相位拆 8 格，等于把文戏当打戏拍。

### 10.3 每格五要素 + 段缝

- 格必须含：**格号 / 相位（起始·过程·接触·顶点·结果·反应·出口）/ 镜号 / 景别 / 机位 / 主体**；画面基准逐字搬运契约判断位（`start`/`change`/`stop`），**不新造**。
- 机位展示用 T1 表现力词（`shot_contract.ANGLE_ADJ`）：`侧45度 / three-quarter angle`、`侧面 / profile angle`、`背面 / rear angle`、`荷兰角 / Dutch angle`、`手持轻中重 / light·moderate·heavy handheld`；平视是默认值。
- **段缝**：每段末格写「出口帧 → 下段首格」并给出**景别落差**：0 级（同档）/ 1 级（相邻，常规）/ >1 级（跳档，出 WARN，**不 FAIL**、不阻断投喂）。空镜不参与人物景别落差。
- **出口帧六项**：人物 / 手位 / 道具状态 / 光影 / 轴线 / 未完成动作。末镜是空镜时「人物」栏明说空镜，不拿 SCN 冒充人；契约没填的项标"未填"，不编造。
- **格序＝镜序**：镜数 ≥ 格数时按比例抽样（末格必是段末镜，出口帧必须来自段末镜）；镜数 < 格数时一镜拆多格，并标注"同镜第 N 相位；契约该判断位未拆细"。

### 10.4 命令

```bash
# 出故事板（只读；落 <项目>/previs/ep-NNN.md）
python <技能目录>/scripts/build_h3.py --project <项目目录> --episode 7 --board
# 或走资产工具的只读入口（不写 prompts/、不发资产号）
python <技能目录>/scripts/build_assets.py --storyboard --project <项目目录> --episode 7
# 指定段边界/落点
python .../build_h3.py --project <项目目录> --episode 7 --board --segments 3,3,2 --out <路径>
```

故事板与投喂稿共用同一套段边界（契约 `segments` → `plan_groups` → `validate_groups`），所以两边的段缝逐段对得上；段边界有硬伤时故事板**不出**，先改剧本或 `--segments`，避免"故事板一套、投喂另一套"。**面板边界≠剪辑点**：格变多不意味着要多切镜，切不切仍由导演的镜头策略决定。
