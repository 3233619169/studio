# 平台安全转译词典（按需读 · 打戏集出稿前过一遍）

> 依据分层：H3 官方**两份提示词指南**（`references/official/`）对内容安全零字，逐词可查；但 **H3 产品层有审核**——README 的 Safety Guardrails 明文「提交的文本/图片/视频与增强后的提示词都过自动审核，疑似违法、色情、侵权内容可能被拦」，且官方承认有误报误放（节选见 `references/official/readme-specs.md` §三）。
> 转译词属**社区实践**（非官方规范）。**不承诺 100% 通过**——H3 侧会拒请求，下游平台会拒上架，两道都得让。
> 原则：暴力**结果与感受**可以保留，直白的伤害**过程词**换成本地物理证据（裂纹、震颤、受力形变）。

## 一、高危拦截词 → 物理转译对照

| 维度 | 高危词（剧本动作行 / H3 正文都避免） | 转译写法（保留打击感的物理证据） |
|---|---|---|
| 击打受力 | 狠狠砸扁、打断骨头、击碎内脏 | 重拳沉劲贯入；拳峰接触点肌肉剧烈凹陷；骨骼受力脆响；整个人重重撞退横飞 |
| 面部创伤 | 满脸鲜血、打爆眼球、牙齿崩碎 | 嘴角擦出深色血痕；眉骨破损泛红；汗水混着细碎水珠飞溅；头颅剧烈后仰受力偏转 |
| 致命打击 | 刺穿喉咙、割喉、扭断脖子毙命 | 指尖如枪直抵咽喉寸许；双手反向扣颈翻摔；反关节别臂制伏 |
| 环境破坏 | 炸飞碎尸、血流成河 | 地面瓷砖寸寸龟裂；石柱爆开蛛网裂纹；碎石被气浪推散；雨水倒影剧烈震颤 |
| 内脏外露 | 肠子（check_script.py GORE_WORDS 含「肠子」，词典必须覆盖） | 腹部受力蜷缩，身体弓起护住腹部 |

## 二、英文正文对照（H3 六段式用）

| 高危（英文） | 转译（英文） |
|---|---|
| blood sprays / guts / crushing his skull | a dark streak at the corner of his mouth; the impact sends him flying backward |
| slits her throat / snaps his neck | the blade stops a hair from her throat; an arm-bar takedown pins him to the ground |
| explodes into gore | the stone pillar bursts into spiderweb cracks, debris pushed apart by the shockwave |

## 三、使用纪律

1. **改写位置**：剧本【动作】行与 H3 正文 `[Shot N]` 都要过；台词里角色"说"出的暴力词属对白，一般不拦，但能含蓄就含蓄。**台词侧不做机检，人工把握——拿不准的走 `red-cart-spec.md` 审核敏感点表。**
2. **不打折扣**：转译只换伤害过程词，**打斗的节奏、招式、胜负不动**（招式卡照常走 `action-craft.md`）
3. **机检提示**：`check_script.py` 对高危词报 WARN 并给转译建议——WARN 可留，但交付说明里要列出
4. 平台不同松紧不同：红果/即梦偏紧，H3 官方本身不设内容门槛——拦截发生在**下游平台分发**环节
