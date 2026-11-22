# 依据与出处（为什么这么定）

> 用途：别人问「凭什么是这样」时，直接翻这里对号。
> **能力边界先说清**：这份文档里真正"权威"的只有第一、二节（官方明文、行业标准）。第四节学术研究只支持"参考图的背景/姿态会污染结果"这一条方向性结论，不支撑任何具体数值。第三、五节是实践共识，第六节是我们自己拍的。
> **禁止**：把第三、五、六节的结论说成"官方规定"。已经被用户抓到过一次（`conflicting angles` 那句），别再犯。

## 〇、结论速查

| 我们的做法 | 依据等级 | 出处 |
|---|---|---|
| 参考图 ≤9 张、混合输入 ≤12 个文件 | **官方** | H3 README 的 Ref2VA 输入规格（逐字节选 `official/readme-specs.md` §二） |
| 输出 4–15 秒、默认短边 768、24 FPS、32 kHz 立体声 | **官方** | H3 README 规格表（同上 §一） |
| 输入图宽高 [256, 5760] px、比例 [0.4, 2.5]、单张 ≤30 MB | **官方** | API guide / video-generation-v2-create |
| 提示词 ≤7000 字符 | **官方** | API guide「Prompt length limit」 |
| 角色参考图 ≤3 张即可锁人（跨厂商佐证） | **官方** | Google Veo 3.1 发布公告 |
| **纯白底 #FFFFFF + 商品占 85% + 零文字水印** | **行业标准（电商）** | Amazon 主图规范 |
| 多角度转向表 / 中性姿态 / 构造线对齐 | **行业标准（动画）** | model sheet / character turnaround |
| 参考图的背景会污染生成结果 | **学术** | DisenBooth、SpotDiff |
| 正面、无遮挡、均匀光、单一主体 | **社区共识**（官方未写） | 多篇第三方 H3 指南 |
| 母图用**柔和正面光**，不用侧逆光 | **社区共识** | 多篇指南把 strong backlighting 列为反例 |
| 母图 3:4 / 1536×2048、场景母版 16:9 / 2048×1152、四格与道具 1:1、按比例取像素验收 | **本项目自定** | 无外部依据 |

---

## 一、官方明文（可直接引，别改写）

**MiniMax H3 —— README（官方仓库 `MiniMax-AI/MiniMax-H3`，提交 `d21241f0a4b3acbb34c97dae47fa417b7065e438`，中英两版都核过；规格条文的逐字节选见 `references/official/readme-specs.md`，含中英差异）**

> 输出时长：4–15 秒
> 输出宽高比：支持多种宽高比，包括但不限于 21:9、16:9、4:3、1:1、3:4 和 9:16
> 输出分辨率：支持多种分辨率尺寸。默认短边为 768 像素。可通过 H3-Regenerate-2K 实现 2K 生成
> H3-Base-Ref2VA 全参考模式：**图像 ≤ 9 张**；视频 ≤ 3 段、每段 2–15 秒、总时长 ≤ 15 秒；音频 ≤ 3 段；**混合输入：所有输入类型的文件总数最多为 12 个**

**输入媒体官方规格**（`platform.minimax.io/docs/guides/video-generation.md`，2026-10-25 读取）：

> 图像：JPG / JPEG / PNG / WEBP / HEIC / HEIF；单文件 ≤30 MB；宽高 [256, 5760]；宽高比 [0.4, 2.5]
> 视频：MP4 / MOV；H.264/AVC、H.265/HEVC；音轨 AAC / MP3；单文件 ≤50 MB；≤3 段；每段 2–15 秒、总 ≤15 秒
> 音频：WAV / MP3；单文件 ≤15 MB；≤3 段；每段 2–15 秒、总 ≤15 秒
> 混合输入 ≤12 个文件；请求体 ≤64 MB；提示词 ≤7000 字符

**更正（2026-10-25）**：旧版本文曾写「官方对音频段长零规定，2-15 秒仅适用于视频段」——现在的官方 README 与 guide 都明文规定音频同样每段 2–15 秒、总 ≤15 秒。该旧结论作废；`voice-anchors.md` 的「本项目自定」标注已同步改掉。

**API 层另外三条官方事实**：① 请求没有 `seed` / `watermark` / `negative_prompt` 参数；② 模型变体 `MiniMax-H3`（768P/2K，4–15s）、`MiniMax-H3-Highspeed`（768P，4–15s）、`MiniMax-H3-Lite`（480P/768P，4–15s）、`MiniMax-H3-Max`（480P/768P，5–15s，不支持 4 秒与 2K），`extra.prompt_expansion_mode` 只有 Max 支持；③ t2va 必须显式给 ratio（不能 adaptive），i2va/fl2va 由输入图决定、ratio 只能是 adaptive，H3-Lite 暂不支持 adaptive。任务查询/列表/删除只覆盖最近 7 天，生成完及时下载。

**MiniMax H3 —— 两份提示词指南（`base-en.txt` / `ref-en.txt`，逐字副本在 `references/official/`）**

> 全文不含 `white background` / `plain background` / `resolution` / `turnaround` / `conflicting` / `obstruction` / `clear defining features` / `negative prompt` 任何一处。
> 内容安全同样零字：`safety` / `moderation` / `nsfw` / `copyright` / `celebrity` / `public figure` / `likeness` / `watermark` / `gore` 在两份指南里 0 命中。
> `background` 合计 7 处：5 处是 "background music"（base-en §2.2 与 §4.7、ref-en §1 表行 / §2.4 / §6），2 处指画面环境本身（ref-en §2.1 把 "Scenes, backgrounds, or environments" 列为 `<Subject N>` 可用内容，§4.2 说目标视频新增的动作/背景/情节不算失真）。`white` 只在 ref-en §7 完整示例出现 4 次，全是那只白萨摩耶。

2026-10-25 按本地副本重跑确认，出处/提交号/sha256 见 `references/official/README.md`；`check_consistency.py` 的「官方副本 ↔ 逐字校验」门每次都会重算哈希并重搜这些词，所以这条结论不会再靠记忆存活。

即：**官方对参考图的画布、背景、构图、分辨率、图片来源零规定，也没有 negative prompt 机制。** 任何声称"官方要求白底/单构图"的说法都是错的。
但**别读成「H3 不设内容门槛」**：官方 README 有 **Safety Guardrails** 一节，明文「用户提交的文本、图片、视频以及增强后的提示词都会过自动审核，疑似违法/色情/侵犯第三方权利的内容可能被拦截」，且官方承认有误报误放。指南零字 ≠ 产品零审，`platform-safety.md` 那套转译服务于 H3 侧与下游平台两道关。

**Google Veo 3.1 —— 官方发布公告（2025-10-15）**

> "You can now guide the generation process by providing **up to 3 reference images** of a character, object, or scene. This is helpful for **maintaining character consistency across multiple shots** or applying a specific style to your video."

用途：证明"少量参考图锁人"是跨厂商的通用做法，不是我们发明的。注意它只说 3 张，没规定背景。

---

## 二、行业标准（非 AI，但正是我们数值的真正来源）

### 2.1 纯白底 + 主体占比 + 零文字：来自电商主图规范

**Amazon 产品图片指南（Seller Central G1881 / 全球开店 listing 页）**

> 主图片应该采用**纯白色背景（RGB 色值为 255,255,255）**
> 商品应占据主图 **85% 以上**
> 不得展示不出售的配件或者标志/水印/色块/文字等
> 图片的最长边不应低于 1,600 像素

这条解释了我们的三个做法从哪来：**纯白 #FFFFFF**、**主体占画面比例下限**、**零文字零水印**。区别只在数值——电商要 85%，我们写 55-65%（因为母图要留出肩线与轮廓，不能裁太紧）和道具 60%+。

**引用时必须说清**：这是电商图片标准，不是 AI 视频标准。它证明的是"这套做法在工业界是成熟的"，不能证明"H3 要求这样"。

### 2.2 多角度转向表 + 中性姿态：来自动画 model sheet

**Wikipedia「Model sheet」+ Binus 大学 DKV 专业《Character Turnarounds》**

> "Model sheets are required when multiple artists are involved in the production of an animated film, game, or comic to help maintain **continuity in characters from scene to scene**."
> "The standard views include the **front, side, 3/4 front, 3/4 back, and back**... drawn standing in a **neutral pose**, often called a 'T-pose' or 'A-pose'."
> "Artists use **construction lines**... horizontal guidelines... to ensure that anatomy, facial features, and clothing details remain at the exact same height across all views."

这条支撑我们两件事：① 四格板的设计（多角度 + 中性姿态 + 对齐）不是瞎编，是动画工业的老办法；② **model sheet 是给人看的工具，不是给模型看的输入**——这正是我们把"资产工具"和"H3 投喂图"分家的依据。

**注意**：它也不支持"多角度拼图能直接喂给 AI 视频模型"。工业上 model sheet 的读者是人。

---

## 三、社区共识（弱证据，只能当经验谈）

多篇第三方 H3 指南口径一致，但 **MiniMax 官方从未写过**，且彼此不完全一致：

| 结论 | 出现处 |
|---|---|
| 背景简洁/纯净，不与主体抢注意力 | pixmind、videoai、domoai 三篇 |
| 一张图一个主体，两个主体模型会猜 | videoai |
| 正面或近正面，极端角度信息少 | pixmind、aiproductads |
| 无遮挡（帽子、墨镜、手挡脸） | aiproductads、weshop、pixmind |
| 光照均匀，不混色温 | aiproductads、weshop |
| 图上不要有文字（会被重绘而糊掉） | videoai |
| 多角度各占一张参考槽更好 | veo3ai、domoai（**与本技能主张相反**） |

最后一行值得记：**社区在此处是分裂的**。我们选"单张母图"，理由是我们只有 9 个素材槽且要同时装角色+场景，不是因为多角度一定更差。

---

## 四、学术证据（只支持方向，不支撑数值）

**DisenBooth（arXiv:2305.03374）**

> "information regarding the subject will be **inevitably entangled** with information irrelevant to the subject identity, such as **the background or the pose** of the subject."
> "the identity-irrelevant information... may dominate the generation process... e.g., DreamBooth... **overfits to the input image background**."

**SpotDiff（arXiv:2510.07340）**

> 把 pose 与 background 明确称为 "nuisance factors"，需要显式 disentangle 才能保住主体身份。

**这两条能得出的结论**：参考图里的背景与姿态会跟"这个人是谁"混在一起被带进结果，所以参考图要**去掉环境、去掉姿态变化**。
**不能得出的结论**：必须纯白、必须 3:4、必须 2048 像素。论文没说这些。

---

## 五、本项目自定（无外部依据，写清楚免得被当标准）

| 数值/做法 | 真实理由 |
|---|---|
| 纯白而不是浅灰/纯色 | 可抠、可复用、与电商主图惯例一致；**没有证据说纯白效果更好** |
| 母图 3:4 / 1536×2048 | 同等短边下脸部像素最多；换 4:5 或 2:3 不会更差 |
| 场景母版 16:9 / 2048×1152 | 与 H3 输出同比例，避免被裁；属推断 |
| 四格 1:1 / 2048² | 2×2 均分后每格 1024 见方，够看脸 |
| 道具 1:1、占 60%+ | 参照电商 85% 下调，因为道具形态多为细长，占满反而裁掉两端 |
| 四角像素验收、改比例整批重出 | 验收口径，非行业规矩 |
| 豆包/Gemini 各自"常见崩法" | 实操观察，未系统验证；平台改版即失效 |

---

## 六、怎么引用这份文档

- 被问"为什么白底" → 引 §2.1（电商标准）+ §4（背景污染），并主动说明"H3 官方没规定"。
- 被问"为什么不能一图多角度喂 H3" → 引 §2.2（model sheet 是给人的）+ §3 末行（社区分裂，我们选了单图）。
- 被问"3:4 是谁定的" → 直接承认 §5，是我们定的。
- **任何时候都不许**把 §3/§5/§6 包装成"官方要求"或"最佳实践"。

---

## 七、最优做法（按证据取舍后的最终建议）

证据只支持一件事：**参考图的职责是把"这是谁"讲清楚，不是好看。** 由此推出四条，按重要性排序：

| 优先 | 做法 | 为什么（对应依据） |
|---|---|---|
| 1 | **脸够大、够正、无遮挡**：半身、脸占画面上 1/3、正面或微侧 | identity 信号就是像素与角度，别的都是次要（§3 社区 + §4 学术：身份特征靠可见几何） |
| 2 | **光要平**：正面偏 15-30° 主光（模板例 20°）+ 弱补光，光比 1:2~1:3 | 强逆光/硬阴影会压暗五官、吃掉轮廓（§3 明确把 strong backlighting 列为反例） |
| 3 | **背景无信息**：纯白或浅灰，无第二人、无道具、无文字 | 背景会与身份纠缠被带进生成（§4 DisenBooth）；白底同时满足可抠与电商惯例（§2.1） |
| 4 | **一组一光**：整套母图同光位同色温 | 参考图之间冲突会互相稀释（§3 社区一致口径） |

**明确不推荐的组合**：白底 + 强侧逆光金边。轮廓光在白底上等于没有，人物边缘会和背景粘成灰边，脸还被压暗——这是之前技能里的写法，已改掉。

**取舍说明**：白底和 3:4 都不是"最正确"，是"最不容易出错"。若你更看重画面质感，浅灰无缝底 + 柔和侧光完全等价，只要全剧统一。

---

## 八、参考图档位（R1/R2、S1/S2）的依据（2026-10-24 补）

用户问"别人都用三视图投 H3 / 听说场景最好正面+俯视"后，检索 2026 年社区实践得出的分层结论：

| 结论 | 证据等级 | 出处与说明 |
|---|---|---|
| **最小参考起步，缺角度才补** | **H3 社区实测流程**（astorie） | 每个镜头只投当前机位需要的参考；镜头转到参考没覆盖的角度时才加 view-specific reference。与本技能 R1/S1 默认档完全同向 |
| **场景补区域视图有效** | **H3 同 seed 对照实测**（stableyogi location sheet；社区原话——那是平台 UI 里的说法，本项目出图接口没有 seed 参数，落地写法见 `prompt_rules.SEED_RULE`） | 同一书店、同 seed 跑 6 镜头：单图 vs 四视图（全景+柜台+反打+高机位，每张单独投、提示词点名各管哪个区域）。反打/门口/高机位 3 镜头多图版明显更稳，3 镜头打平，**0 个变差**。收益恰好落在首图没拍到的面 |
| **每张参考图必须声明职责** | 社区一致（stableyogi / movey / astorie） | "The location is Picture 1. Picture 2 is the counter area…"——不写分工，模型不知道镜头转向时该信哪张 |
| **拼图 vs 分图的取舍** | **H3 工作流对比**（movey） | 拼一张 = 省 1 槽但每格像素缩水；分图 = 细节好但费槽+要维护对应关系。"There is no prize for filling every slot"。本项目选择：每张都是单主体（R2 用单张侧脸而非四格拼图直投） |
| **三视图直投 + 固定声明词** | 社区单方经验（中文社区） | "图片1为角色全套三视图设定图，锁定所有镜头…"开头声明。无对照数据，与本项目单母图流派并存 |
| 角色参考 2-4 张、同光照、无滤镜；>8-10 张收益递减（高于 Veo 的 ≤3，因 H3 槽位更多） | 跨模型社区共识（domer / imgveo / aicraft） | 非官方；适用于通用视频模型，H3 槽位更多（9 张）但结论方向一致 |
| H3 官方对参考图数量/视角的规定 | **官方明文** | 仍然只有 ≤9 图、混合 ≤12 文件。视角策略零字，R1/R2、S1/S2 全部是社区+本项目约定 |

**升级路径总则**（写进 asset-prompts.md 与接线单模板）：默认单槽；打戏集/侧面背面镜头多 → 角色升 R2（+3/4 侧脸单图）；反打/高机位/走位调度 → 场景升 S2（+反打或俯瞰）。升级图与主图同源产出，固定物件/外观逐字一致，Role 行写明"只供结构/布局，不供光照"。

---

## 九、道具/群演/否定词/安全四模块的依据

| 结论 | 证据等级 | 出处 |
|---|---|---|
| **道具单实例锁**（同道具多图 → 模型生成两实例）+ 四要素 + 小道具朝向规则 | 社区实践；**H3 官方对道具参考零字** | 已按 `PRP-` 口径改写进 `props-and-crowd.md` |
| **群像两层制**：GRP-N 群像资产卡（锁长相）vs 人群密度句（锁分布），判据"跨段要不要长得一样"；B 级群像格内不刻个体脸 | 社区实践（同上 §三，含 2026-10-16 用户反馈核验）；**H3 官方对群演零字** | 卡模板 7 字段照搬，编号 `GRP-` 与 `CHR-/SCN-/PRP-` 并列 |
| **禁令三改法**（换词根 / 主体优先句式 / 触发器移除） | 社区实践；**H3 官方无 negative prompt 机制**（base-en.txt 逐词核过，2026-10-24） | 压缩进 `h3-video-prompt.md` 否定词条目 |
| **安全转译词典**（高危拦截词 → 物理证据转译，中英两套） | 社区实践；**H3 侧就有自动审核**（README Safety Guardrails 明文，见 `official/readme-specs.md` §三），下游平台是第二道——旧版写的「H3 本体无内容门槛声明」是错的，已改 | `platform-safety.md` + `check_script.py` GORE_WORDS WARN |
| 参考图上限（I2VA=1 / FL2VA=2 隐含、Ref2VA ≤9 明文） | **官方** | base-en.txt 固定句式 + README 输入规格（与 §八 一致，再次核过） |

移植纪律：全部标"社区实践"，无一条冒充官方；文档放 `references/` 按需读，不进每集常驻 token。

---

## 十、外部方法论依据（2026-10-24 检索归档）

| 方法论 | 证据等级 | 出处与说明 |
|---|---|---|
| **Save the Cat 15 节拍** | **惯例层（成熟行业方法论）** | Blake Snyder, *Save the Cat!* 2005；小说版 Jessica Brody 2018 改用百分比定位：Catalyst ≈10%、Midpoint ≈50%、All Is Lost ≈75%。官方立场明确「节拍是诊断工具不是填空模板」。支撑 emotion-beat 全剧节拍与 episode-architecture 的结构诊断用法 |
| **短剧行业量化指标**（前 3 秒划走率最高、前 5 秒无强钩子完播率显著下滑——漫森短剧总编讲座转述；爽点间隔 30-50 秒、每分钟转折 2.0-3.0 次、动作密度 ≥2 次/分钟——ArcLight 2025 微短剧报告，自述为参考框架；台词需可切片传播：句短、情绪极端） | **行业转述——只可用于方向性判断，禁止当精确阈值写进机检口径** | 未溯源一手数据。支撑黄金 3 秒、爆点间隔 9 集、钩子四类型等规则的合理性 |
| **Agent skill 编写规范**（reference 按需加载、超 300 行加目录、SKILL.md 中写明阅读时机、解释为什么、祈使句、保持通用） | **官方指南** | Anthropic skill-creator（github.com/anthropics/skills）。支撑本 skill references 的结构约定 |
| **换装/亲缘/群体角色管理**（同一人物多套造型：第一套为基准、后续套以垫图/同 seed 派生（同行原话；本项目移植时只保留垫图那条——出图接口没有 seed 参数）、脸型五官逐字复用仅换服装、服装 8 字段含**鞋袜必填**、每套独立图号；亲缘 T1→T2 梯队推导 + 家族服装共享点缀色「色彩呼应」） | **惯例层（开源套件，有实测修正记录）** | 适配移植进 asset-prompts「换装」节与亲缘「色彩呼应」。另佐证：火山引擎开发者社区（角色 DNA 文字档案 + 单一变量原则——换装时只改服装描述、其余锚点不动） |
| **改编保真不是逐字照搬**（fidelity 只是评价改编的标准之一；媒介转换必然改变部分内容） | **学术（专著）** | Linda Hutcheon, *A Theory of Adaptation*（2006，2012 二版）。支撑 `fidelity.md` 的 A0–A4 分级、五把锁与「可压缩、不可新增信息」的边界；不支撑任何具体百分比 |
| **场景价值翻转**（每场把某个价值从正极推到负极或反之；没有翻转的场是说明性场） | **惯例层（编剧方法论）** | Robert McKee, *Story*（1997）场景/节拍/价值 charge 章节。支撑 `scene-direction.md` 的 `value_start → value_end` 与 `static: true` 例外；H3 官方无此字段，属本项目内部证据表 |
| **五诫与转折诊断**（激励事件 / 递进复杂化 / 危机 / 高潮 / 结局；每场至少一个转折） | **惯例层（编剧方法论）** | Shawn Coyne, *The Story Grid*（2015）。支撑「三个节拍里手段没换＝还没成戏」的诊断口径 |
| **表演是动作不是情绪**（objective / obstacle / tactic；beats 是 tactic 变化点；情绪是动作的结果） | **惯例层（表演教学）** | Ed Hooks, *Acting for Animators*。支撑 `scene-direction.md` 的目标/障碍/手段/节拍，以及「禁裸情绪词、只写可见反应」 |
| **走位/轴线/景别信息距离**（180° 规则、30° 规则、越肩与反应镜覆盖） | **惯例层（影视制作通行做法）** | 影视制作教材与行业实践通识；**H3 官方对机位与调度零规定**。支撑 `blocking.md` 的轴线自查与 `scene-direction.md` 的景别映射 |

> 以上六条都是方法论层，**不构成任何 H3 官方口径**。H3 官方只规定输入规格与六段字段（§一），没有「意图/潜台词/情绪」字段；这些概念只活在本项目的 `fidelity/` 证据表里，进提示词前必须翻译成可见事实。
