# 声音与配乐（BGM · 音效 · 混音 · H3 声层）

> **何时读**：定 BGM/音效、写 `[non_diegetic_music]`、或发现「对白被音乐压住」时。一次读完。
> **分工**：`voice-anchors.md` 管音色锚与 `<Audio N>` 额度；`h3-video-prompt.md` 管六段式字段格式；本文件管「声音怎么设计、怎么混、怎么登记、怎么翻进 H3」。
> **口径**：除标注「官方」的条目外，响度/ducking/层级的数值都是**本项目约定**，不是 MiniMax 官方规范。H3 只负责生成，不负责混音；成片响度在后期统一。

## 一、四层声场与优先级

| 层 | 内容 | 相对对白电平（本项目） | 谁让谁 |
|---|---|---|---|
| **对白** | 台词、画外音、心声 | 0 dB（基准） | 永远第一 |
| **动作音效** | 脚步、衣料、碰撞、开门、巴掌 | -6 ~ -12 dB | 让对白，不让环境 |
| **环境底噪** | 风、雨、车流、室内 room tone | -18 ~ -24 dB | 让对白与动作 |
| **配乐** | BGM、主题旋律 | 对白下 -12 ~ -18 dB；空场可到 -6 ~ -12 dB | 让所有实声 |

**三条混音纪律**：

1. **同一秒只有一个主角**：对白在说，音乐只做垫底；对白停了，音乐才能抬头。
2. **保住 2–4 kHz 辅音区**：音乐里少放密集高频/人声采样，否则「签了它」会被听成「见了它」。
3. **交付前统一响度**：目标 -14 LUFS integrated、true peak ≤ -1 dBTP（本项目约定）；平台会二次归一化，别靠拉响取胜。

## 二、BGM Cue Sheet（每首/每段一张）

| 字段 | 填什么 | 例 |
|---|---|---|
| `cue_id` | 本集内唯一编号 | `EP003-M02` |
| `scene` | 场次/节拍 | 第 7 场·拍 3「照片滑出」 |
| `in / out` | 入点/出点（按成片秒数，允许 ±0.5s） | `00:23.5 → 00:31.0` |
| `function` | establish / transition / underscore / reveal / release / outro | `reveal` |
| `curve` | 情绪曲线：起点 → 峰值 → 落点（不写裸情绪词） | 低频悬停 → 弦乐上行 → 硬停 |
| `instrumentation` | 主奏 + 配器 | 大提琴拨弦 + 低频脉冲 |
| `tempo` | BPM | 72 |
| `key` | 调性/和声色彩 | D 小调，持续低音 |
| `dynamics` | 入点电平、峰值、是否 duck | 入 -18 dB，峰值 -10 dB，对白段 duck -6 dB |
| `ending` | hard stop / resolve / fade | hard stop（接照片特写） |
| `source` | 版权来源/授权编号 | 自制 / 曲库授权 #… / AI 生成（平台条款已核） |

**一集 2–4 个 cue 足够**；60 秒里 6 个以上 cue 会让情绪跳来跳去。

## 三、Ducking（对白自动避让）

- 对白一起，音乐降 **-6 ~ -9 dB**；对白停，**300–500 ms** 内回到原电平。
- attack **50–100 ms**，release **300–500 ms**；不要每个字都抽一下，按**短语**避让。
- 音乐里有人声采样/歌词时，对白段直接换**纯器乐版**，不靠 ducking 硬压。
- 手机外放检查一次：小喇叭上对白与音乐最容易糊在一起。

## 四、静音也是配乐

- **静音是重音**，不是没做完：揭示前抽掉音乐、撞击后留 0.5–2 秒空白，比加一层鼓更响。
- 一集最多 **1 次**「全静音」；其余用 **N/A 配乐 + 保留环境底噪**，避免死寂。
- H3 里 `[non_diegetic_music]` 写 `N/A` 表示无配乐；**只有用户明确要求全片静音**，才在 `overall_soundscape` 也写 `N/A`。
- 静音前后要有**声音落差**：先有雨声/呼吸，再抽掉，观众才听得出来。

## 五、四种配乐模式

| 模式 | 是什么 | 适用 | H3 写法 |
|---|---|---|---|
| **A 纯实声** | 只有环境与动作，无 BGM | 现实主义、审讯、葬礼 | music `N/A`，soundscape 写环境层 |
| **B 非叙事配乐** | 观众向 BGM，角色听不到 | 大多数情绪戏、爽点 | music 写乐器/速度/动态 |
| **C 混合** | 有源音乐（手机/电视/收音机）+ 非叙事配乐 | 都市、民国、夜店 | soundscape 写有源音乐，music 写配乐层 |
| **D 静音** | 全片/段落无声音 | 极端冲击、致敬、用户要求 | music `N/A`；全静音才连 soundscape 一起 `N/A` |

**有源音乐 vs 配乐**：角色能听到的音乐（手机铃声、酒吧驻唱）写进 `overall_soundscape`；只有观众能听到的配乐写进 `non_diegetic_music`。同一段音乐两种角色时，两段各写一句（`h3-video-prompt.md` §六）。

## 六、音效（SFX）

| 类 | 例 | 写法/注意 |
|---|---|---|
| 动作 | 脚步、衣料、开门、巴掌、刀剑 | 跟着可见动作走；接触点才响，不要提前 |
| 环境 | 风、雨、车流、蝉、室内底噪 | 一条连续底，不要每镜换 |
| 非语言人声 | 呼吸、鼻息、抽气、轻笑、窃语 | 进 `overall_soundscape`，不进 `<d>` |
| 介质 | 电话听筒、广播、监控底噪 | 写清介质，必要时加带宽限制感 |
| 标志音效 | 主角剑鸣、宗门钟声 | 走 `voice-anchors.md` ⑦，额度优先级最低 |

**三条纪律**：

1. 同一秒叠不超过 **3 层**（动作 + 环境 + 人声），再多就糊。
2. 音效必须有**可见/可解释的来源**；无源 whoosh 只在明确类型风格里用。
3. 标志音效一集 **≤2 次**，多了不值钱。

## 七、音乐搜索词（曲库检索先用这个）

找曲库（Epidemic Sound / Artlist / 平台曲库）时按公式拼：

**搜索词 = 情绪 + 功能 + 乐器/音色 + 速度/密度 + 限制**

```text
示例：克制悲伤 + 铺底 + 钢琴/氛围垫 + 慢速 + 无人声
```

**英文优先用素材库常见词**：

```text
subtle / restrained / emotional / cinematic / underscore / ambient / tension /
suspense / no vocals / soft piano / low drone / slow build / minimal
```

| 场景功能 | 中文搜索词 | 英文搜索词 |
|---|---|---|
| 克制悲伤 | 克制悲伤 钢琴 铺底 无人声 电影感 慢速 | subtle sad piano underscore, restrained emotional piano, no vocals, soft ambient pad |
| 悬疑压迫 | 悬疑 低频 压迫 氛围 无旋律 无人声 | dark suspense drone, low tension underscore, cinematic thriller ambience, no melody |
| 情绪递进 | 情绪递进 逐渐增强 弦乐 氛围 电影配乐 无人声 | slow build emotional strings, cinematic crescendo, gradual emotional underscore |
| 温暖治愈 | 温暖 治愈 原声吉他 轻钢琴 无人声 | warm acoustic guitar, gentle piano, hopeful soft underscore, no vocals |
| 都市孤独 | 都市 孤独 夜晚 电子氛围 冷感 无人声 | urban loneliness ambient, night city synth pad, cold emotional underscore |
| 反转冲击 | 反转 冲击音 突停 低频 悬念 | plot twist hit, cinematic stinger, sudden stop, low impact, suspense hit |
| 喜剧停顿 | 喜剧 尴尬 静音一拍 轻打击 短音效 | awkward comedy sting, light pizzicato, comedic pause, short funny hit |
| 追逐动作 | 紧张 追逐 鼓点 加速 动作 无人声 | action chase percussion, tense rhythm, fast cinematic drums, no vocals |
| 结尾悬念 | 悬念结尾 未解决 低频 延音 下集钩子 | unresolved ending drone, cliffhanger sting, suspense tail, low sustained note |

**检索优先于生成**：曲库能找到就不走 AI 生成（更快、版权清）；找不到再按 §八 九项写 AI 提示词。搜不顺的时候，把本集 Cue Sheet 的 `curve` 一行（起点→峰值→落点）直接当中文搜索词用。

## 八、AI 配乐提示词九项

给 Suno/Udio 类工具或作曲助手时，按九项写，缺一项就容易生成「万能悲伤钢琴」：

1. **用途**：这场戏在叙事上做什么（揭示/转场/垫底/收尾）。
2. **时长与段落**：总长、是否有前奏/转折/收尾。
3. **BPM**：具体数字（60–80 抒情、90–110 叙事、120+ 动作）。
4. **拍号/律动**：4/4、3/4、6/8；是否有切分/脉冲。
5. **调性与和声**：大/小调、持续低音、是否避免解决。
6. **主奏乐器**：1–2 件，别列一整个乐团。
7. **配器密度**：稀疏/中/厚；留给人声的频段。
8. **动态弧线**：入点弱 → 中段起 → 峰值 → 落点；写清哪里停。
9. **收尾方式**：硬停/解决/淡出/留尾音。

**模板**：

```text
用途：第 7 场照片滑出的揭示段，垫在对白下；
时长 28 秒，前 6 秒只有低频脉冲，第 12 秒弦乐进入，第 24 秒硬停；
72 BPM，4/4，D 小调，持续低音不解决；
主奏大提琴拨弦 + 低频合成脉冲；配器稀疏，中高频留空；
动态从 -18 dB 起，峰值 -10 dB，结尾硬停。
```

**三条禁令**：不写艺术家/乐队/作品名；不写「像某某电影」；对白段不要人声/歌词。版权与授权见 §十。

## 九、H3 声层映射

```text
[overall_soundscape]
Steady rain taps the awning. Footsteps approach on wet stone, then stop.
One shallow inhale, a beat of held breath.

[non_diegetic_music]
A low cello pulse at 72 BPM, sparse and unresolved, rising slightly under the
dialogue and stopping hard at the cut.
```

- `overall_soundscape`：1–4 句连续段落；环境 + 物理音 + 非语言人声；**不放 `<d>`、不放 BGM**。
- `non_diegetic_music`：1–3 句；写乐器/速度/节奏/动态，**不写「悲伤」「紧张」这类抽象情绪词**；无配乐写 `N/A`。
- 台词只放 `detailed_description`；声音两段里出现 `<d>` 直接 FAIL。
- **跨段 BGM 不归 H3 管**：每段独立生成，段与段之间的音乐连续要在剪辑/混音里做；提示词只保证每段的调性/BPM/配器一致。
- `<Audio N>` 参考音频：≤3 段、每段 2–15 秒、总 ≤15 秒，且必须与图/视频同投；额度优先级 **音色锚 > 标志音效 > 主题 BGM**（`voice-anchors.md` ⑦）。
- **不要承诺「固定 seed」**：官方请求没有 `seed` 参数；跨集一致靠文字锁 + 参考音频 + 后期。

## 十、版权与授权

- **不用商业歌曲/影视原声**，不写「某歌手风格」「某电影原声感」——名字既侵权又会被模型乱猜。
- 三条合法来源：① 曲库授权（保留授权编号/截图）；② 委托/自制；③ AI 生成（核对平台商用条款与训练来源声明）。
- 每首 cue 在 Cue Sheet 的 `source` 栏留凭证编号；项目档案里存授权文件，交付时不附音乐文件除非用户要求。
- 音效同样查授权：影视音效库的单个音效也可能限制商用/平台分发。
- 平台自带曲库优先（若红果后台提供）；用平台曲库也要登记曲目 ID，避免跨集重复到串戏。

## 十一、Cue Sheet 模板

```markdown
| cue_id | scene | in/out | function | curve | instrumentation | BPM | key | dynamics | ending | source |
|---|---|---|---|---|---|---|---|---|---|---|
| EP003-M01 | 第 5 场·拍 1 | 00:03.0→00:11.5 | underscore | 低频悬停→轻微上行→收回 | 大提琴拨弦+脉冲 | 72 | Dm | 入 -18，峰值 -12，duck -6 | 收回接对白 | 自制 |
| EP003-M02 | 第 7 场·拍 3 | 00:23.5→00:31.0 | reveal | 悬停→弦乐上行→硬停 | 弦乐+低频 | 72 | Dm | 入 -18，峰值 -10，duck -6 | hard stop | 曲库 #A-1024 |
```

## 十二、机检边界与交付前自检

`check_h3.py` 已兜住：声音两段混入 `<d>`、`<Audio N>` 超限/纯音频、字段缺失。**混音电平、ducking、版权、音乐是否好听，机器都看不见**，交付前人核：

- [ ] 对白段音乐已 duck，手机外放能听清每个字；
- [ ] 一集 2–4 个 cue，没有每 5 秒换一首；
- [ ] 静音只用 1 次，前后有声音落差；
- [ ] 有源音乐在 soundscape、配乐在 music，没有混层；
- [ ] 每首 cue 的 `source` 有授权编号；
- [ ] 没有艺术家/作品名进提示词；
- [ ] 跨段 BGM 的调性/BPM 一致，接缝在后期对过。
