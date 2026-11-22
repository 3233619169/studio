# 官方指南逐字副本（「官方要求 X」这句话的真源）

本目录三个文件：`base-en.txt` / `ref-en.txt` 是官方两份提示词指南的**只读逐字副本**，`readme-specs.md` 是官方 README 的规格节选（时长/素材槽/分辨率/安全护栏）。
本套件凡是说「官方规定 / 官方没写」的地方，判据都从这里来；`check_h3.py` 的六段字段、标签写法、`(Sx)` 绑定同样以两份指南为准。
固化到本地的原因：上一版文档里写着「本机没有官方副本，只能凭记忆引用」——凭记忆的结论已经错过一次（把「音频段长官方零规定」当事实写了很久）。有副本，结论就能逐词查、能被机检复核。

## 一、版本与校验

| 文件 | 管什么模式 | 字节 | sha256 |
|---|---|---|---|
| `base-en.txt` | T2VA / I2VA / FL2VA / L2VA（文本与首尾帧） | 15773 | 2cfebc096a6e08370f288d468d90b60f7f9bcb938f94bf090816e910e48e75fc |
| `ref-en.txt` | Full-Reference（Ref2VA 全参考）改写输出格式 | 23553 | 1e574f356716ad55612247ffb7bbccbcdb484ad96599d63c7dca1af186b1fab7 |

- 仓库：GitHub `MiniMax-AI/MiniMax-H3`
- 提交：`d21241f0a4b3acbb34c97dae47fa417b7065e438`
- 上游路径：`skills/h3-prompt-writing/references/`
- 抓取日期：2026-10-25
- 上游自己的说明（仓库 README「Prompt Writing Skill」节）：这两份是随 `h3-prompt-writing` 技能分发的两份提示词指南，`base-en.txt` 管文本/关键帧模式，`ref-en.txt` 管全参考模式。

**校验**：`check_consistency.py` 的「官方副本 ↔ 逐字校验」门会重算 sha256 与这张表对账，并复查下面第三节那些「官方零规定」的检索词在两份文件里仍然是 0 命中。所以：

⛔ **一个字都别改。** 改内容 → sha256 对不上，门直接红；换版本 → 必须整批重抓、同步这张表与提交号，再重新逐词核对全套「官方」结论。想只改一句来让某条门过关，是这套件最不能犯的错。

## 二、这两份里被本技能当判据用的东西

| 判据 | 出处 | 落在哪 |
|---|---|---|
| 六段结构：`subject_definitions` / `summary` / `retention_analysis` / `detailed_description` / `overall_soundscape` / `non_diegetic_music` | ref-en §1 | `check_h3.py` 段名与顺序 |
| 六段正文全写英文，只有 `<d>` 里的台词/歌词和画面内可见文字保留原语言 | ref-en 开头 | `check_h3.py` 正文英文检查 |
| `<Subject N>` 用于可复用的可见内容（人/物/**场景背景**/服装道具/风格动作） | ref-en §2.1 | 主体定义口径 |
| `<Picture N>` / `<Video N>` / `<Audio N>` 的用法与 `At MM:SS.mmm` 时码 | ref-en §2.2–2.4、§5.1 | `check_h3.py` 时码与标签 |
| 发声绑定写在台词行内联 `<Subject N> (S1,S2)` | ref-en §5.4 | `(Sx)` 编号核对 |
| `retention_analysis` 的保留度取值与「新加动作/背景不算失真」 | ref-en §4、§207 附近 | 保留度词表 |
| 无配乐写 `N/A`；`non_diegetic_music` 只写配器/速度/节奏/动态，禁抽象情绪词 | base §162、ref §6 | `check_h3.py` 音乐段判据 |
| 单段提示词 ≤7000 字符、输出 4–15 秒 | **不在**这两份里：4–15 秒在官方 README 规格表（见 `readme-specs.md` §一），≤7000 字符在 API 文档 | 见 `references/evidence.md` §一 |

## 三、这两份里**没有**的东西（同样重要）

两组词逐词检索，两份各 0 命中（2026-10-25 用本地副本重跑确认；`check_consistency.py` 每次交付都重搜一遍）：

- **参考图与负面词**：`white background` · `plain background` · `resolution` · `turnaround` · `conflicting` · `obstruction` · `clear defining features` · `negative prompt`
- **内容安全**：`safety` · `moderation` · `nsfw` · `pornograph` · `copyright` · `celebrity` · `public figure` · `likeness` · `watermark` · `gore`

`background` 两份合计出现 7 次，其中 5 次是 "background music"（base-en §2.2 三字段释义 L48、§4.7 写法要求 L162；ref-en §1 表行 L22、§2.4 `<Audio N>` L95、§6 L290），
另外 2 次指**画面环境本身**（ref-en §2.1 L44 把 "Scenes, backgrounds, or environments" 列为 `<Subject N>` 可用内容；§4.2 L207 说目标视频新增的动作/背景/情节不算失真）。
`white` 只在 ref-en §7 完整示例里出现 4 次（L313/323/330/331），全是那只白萨摩耶。

结论照旧且现在可复现：**官方对参考图的画布、背景、构图、分辨率、图片来源、以及 negative prompt 机制，零规定。**
凡是把白底 / 3:4 / 单主体讲成「官方要求」的，都是错的——出处见 `references/evidence.md` §二·§五（那是电商主图规范与本项目自定）。
**但「指南零字」不等于「H3 不审内容」**：提示词指南不管安全，README 的 Safety Guardrails 管——自动审核会拦文本/图/视频与增强后的提示词。安全这一层的官方原文见 `readme-specs.md` §三。

## 四、什么时候该重抓

上游动了格式（新增段、改标签写法、放出 negative prompt 通道），或者 `check_h3.py` 反复 FAIL 而你确认自己按文档写的。步骤：

1. 拉上游对应文件，逐字替换本目录两份；顺带重抓 README，核对 `readme-specs.md` 的四段节选还逐字成立（它的 sha256 也要跟着更新）。
2. 重算 sha256、字节数，更新本节第一张表和提交号、抓取日期。
3. 重跑第三节的检索词，把结论变化同步进 `references/evidence.md` §一 与 `h3-video-prompt.md` §六。
4. `python -S scripts/verify_all.py --skill`，看「官方副本 ↔ 逐字校验」和官方限那两道门。

⛔ 别为了「让门红着好看」去改判据常量；判据错了就改判据，但要说清是官方口径变了，不是本项目放宽。
