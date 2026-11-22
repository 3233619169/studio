# 打戏素材路由（先在这里选小节，再切片读）

> **何时读**：本集集标题标了「（打戏）」、或原著这段确属交手/追击/大场面。
> **怎么用**：在下表找到本集要拍的那一类，**只取一行**，跑右边那条命令切片读进来。
> 五本素材库合计约 15 万字符——整本读一次就把本章的预算吃光了，所以这里只当目录用。
>
> ```bash
> python <技能目录>/scripts/stage_plan.py --section references/combat-moves.md#一、剑法
> ```
>
> ⛔ 路由只决定「读哪一节」，不改变任何判据：素材库管**打什么招**，`action-craft.md` 管
> **怎么写成画面**；两边都没写的东西不许凭印象补，回到原著找依据（`fidelity.md` §二 证据分级）。

## 〇、动手顺序（三步，不许跳）

| 步 | 读什么 | 干什么 |
|---|---|---|
| 1 | `action-craft.md#二、招式卡` | 先定四栏（起手式/发力链/轨迹/命中效果），没有四栏就别写打戏镜 |
| 2 | 下表选 1-2 个素材小节 | 只借招式骨架与元素皮肤，按剧本题材替换元素 |
| 3 | `action-craft.md#五之三、打戏三域与攻防框架` | 三轮攻防轮换 + 冲击帧三级分配 + 机位行为句 |

写实域再加 `action-craft.md#五之四、防守三态与大幅闪避`；同场 ≥2 人交手加
`action-craft.md#五之五、群战调度`；大招/法阵/巨兽加 `action-craft.md#四、尺度四件套`。
天地异象、强者首次出场、法相/神兽同框、双角色特效对撞、残影/瞬身，另走
`spectacle-direction.md#〇、什么时候用` 选一节；残影四要素与 ACT 配额走
`action-craft.md#五之六、残影四要素与 ACT 配额`。

## 一、通用招式库（水墨/玄幻向，武器族全量）

`references/combat-moves.md` —— 每族都是「招表 + 参数详版」，取一节就够一族用。

| 本集打什么 | 切片读 |
|---|---|
| 剑 / 仙剑 | `combat-moves.md#一、剑法` |
| 刀 | `combat-moves.md#二、刀法` |
| 长枪 | `combat-moves.md#三、枪法` |
| 拳掌 / 体修徒手 | `combat-moves.md#四、拳法` |
| 锁链 / 软兵 / 骨伞 | `combat-moves.md#五、锁链` |
| 法术对轰 | `combat-moves.md#六、法术招式` |
| 拔刀术 / 一击必杀 | `combat-moves.md#七、拔刀术` |
| 法阵 / 领域 | `combat-moves.md#八、大型法阵系统` |
| 招牌大招、成体系连招（C17–C27 验证过） | `combat-moves.md#第二部分` |
| 给主角定招式池与粒子配色 | `combat-moves.md#第三部分` |
| 徒手/体修对决的运镜与打击感语言 | `combat-moves.md#第四部分` |
| 写特效前选元素（三层复合） | `combat-moves.md#第五部分` |
| 三层结构说不清、要正本 | `combat-moves.md#第六部分` |
| 选战场 / 场景母版 | `combat-moves.md#第七部分` |

用之前先读一遍 `combat-moves.md#调用纪律`（招式名禁止原样输出、双轨制判定都在那里）。

## 二、真人写实流派（R1 档，22 门）

`references/real-combat-styles.md` —— **先读取用原则**（只取神不取形），再按流派取一节：

| 要什么 | 切片读 |
|---|---|
| 取用原则 / 写实转译对照 | `real-combat-styles.md#取用原则` |
| 角色 ↔ 技法绑定总览 | `real-combat-styles.md#技法总览` |
| 某一流派的核心 12 式与专属镜头 | `real-combat-styles.md#一·14、咏春拳`（换成对应 § 号） |
| 虚构身法 → 写实位移转译 | `real-combat-styles.md#一、10` |
| 冷兵/热兵器写实移植的镜头法则 | `real-combat-styles.md#二、兵器写实移植` |

## 三、真人连招与五痛点（R1 档）

`references/real-combat-combos.md` —— 按「准则」取，一条准则一节，别整本读。

| 本集缺什么 | 切片读 |
|---|---|
| 开局一上来就打（无试探） | `real-combat-combos.md#准则1·开局无试探` |
| 连招怎么按武学合理串 | `real-combat-combos.md#准则2·连招按武学合理组合` |
| 手部攻击太单一 | `real-combat-combos.md#准则6·手部攻击多元化` |
| 踢击部位太单一 | `real-combat-combos.md#准则8·踢击部位多样化` |
| 打戏没有情绪拐点 | `real-combat-combos.md#准则10·情绪拐点必选` |
| 终结技前缺一口气（呼吸帧） | `real-combat-combos.md#准则11·终结技前呼吸帧` |
| 空间维度不变化 | `real-combat-combos.md#准则12·空间维度变化` |
| 终结技三幕结构 | `real-combat-combos.md#准则13·终结技三幕结构` |
| 攻防转换没有化劲 | `real-combat-combos.md#准则14·攻防转换要有化劲` |
| 上下肢配合不足 | `real-combat-combos.md#准则15·上下肢配合` |
| 主战/破招/终结怎么分层分配 | `real-combat-combos.md#十一、角色技法分层分配` |
| 肉搏五痛点（循环/滑步/无重量…） | `real-combat-combos.md#附、写实版五痛点根治参数` |

R1 转译门是本库专用前置：`real-combat-combos.md#〇、R1 转译门`。

## 四、玄幻法术与大场面（R3 档）

| 要什么 | 切片读 |
|---|---|
| 法术输出的五件套与三段式时序 | `xuanhuan-spells.md#一、法术输出五件套` |
| 大招等级 → 尺寸/消耗定档 | `xuanhuan-spells.md#三、法术等级` |
| 大范围特效/天劫/灭城的比例尺铁律 | `xuanhuan-spells.md#四、大场面视觉比例尺铁律` |
| 巨兽/法相/巨物召唤的比例尺 | `xuanhuan-spells.md#4.1` |
| 法天象地特殊比例尺 | `xuanhuan-spells.md#4.2` |
| 剑气的气质倾向（8 类） | `xuanhuan-spells.md#五、8 类剑气气质倾向层` |
| 特效锚定附着（让特效长在身上） | `xuanhuan-spells.md#5.1` |
| 国漫 CG 母版正向 Prompt | `xuanhuan-spells.md#6.2` |
| 国风水墨特效 8 种规格 | `xuanhuan-spells.md#7.2` |

### 奇观、出场与空间（R3 档，按需）

| 要什么 | 切片读 |
|---|---|
| 天劫/血月/雷云/黑气/天地变色的存在方式 | `spectacle-direction.md#一、天地异象四等存在方式` |
| 强者/反派/法相/神兽第一次登场 | `spectacle-direction.md#二、强者出场三拍` |
| 巨物与人同框、法相压城、群战主次比例 | `spectacle-direction.md#三、人物比例锁定与同框合同` |
| 双角色特效对撞、武器光晕、残影配色 | `spectacle-direction.md#四、双角色六维色彩映射合同` |
| 对峙/对轰/冲刺/被击飞/登场的构图与机位 | `spectacle-direction.md#五、六构图与机位配对` |
| 每段锁站位、距离、高低差、参照物 | `spectacle-direction.md#六、空间合同` |
| 瞬身/高速位移/分身/残影 | `action-craft.md#五之六、残影四要素与 ACT 配额` |

## 五、法器、剑阵与投摔（R3 档）

| 要什么 | 切片读 |
|---|---|
| 杀人技的动力链（发力怎么写才可信） | `xuanhuan-arsenal.md#一、杀人技` |
| 具体拳种/腿法的招式条目 | `xuanhuan-arsenal.md#二、经典拳法与打击武学` |
| 擒拿 / 投摔 / 关节锁定 | `xuanhuan-arsenal.md#三、关节锁定与投摔绝技` |
| 正统剑法、居合、轻功、修仙剑招 | `xuanhuan-arsenal.md#四、兵器、轻功与修仙剑招` |
| 光柱类特效的转译总则 | `xuanhuan-arsenal.md#六、光柱转译总则` |
| 符文剑阵（五套对比 + 成片模板） | `xuanhuan-arsenal.md#七、五套符文剑阵` |

## 六、切片读完后剩下的规矩（只有三条）

1. **招式名不进提示词**：库里的名字是内部代号，进剧本必须展开成起手式→发力链→轨迹→命中效果。
2. **元素是皮肤，骨架才复用**：水墨/樱花/黑金雷电按本剧题材换，招式骨架与尺度档位保留。
3. **库里的米数、秒数、帧数只用来定档**，进 H3 前按 `action-craft.md` 转成画框分数 + 宏观量级 + 参照物。

> 需要「打戏三域」「冲击帧三级」「群战调度」「防守三态」的写法本体，一律回
> `action-craft.md`——本文件只做路由，规则不在这里重定义。
