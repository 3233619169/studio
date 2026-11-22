# 资产提示词实测反馈与调优纪律库

> 本文件汇集说好（shuohao-skills）、漫剧老李以及行业针对生图与视频模型（Qwen Image、Midjourney、GPT Image 与 MiniMax H3）真实出图的大量排坑结论。

---

## 一、生图模型行为铁律（为什么提示词必须由脚本结构化拼装）

1. **改图模型只听第一句取景**
   - **大头照（特写）**：首句必须是 `Zoom in to an extreme close-up head-and-shoulders portrait, passport-photo framing...`。若只写 `close-up`，模型常画成半身；
   - **正面全身（母图）**：必须显式指定几何轴线：`shoulders and hips squarely facing the lens, nose centered on the midline`。若只写 `facing the camera`，模型习惯性画成 20°~30° 微侧身，后续派生必歪；
   - **背面**：必须显式指令 `Rotate the camera 180 degrees around...`，并禁止 `face, buttons` 等正面特征。

2. **一致性清单宜短不宜长**
   - 派生特写时，**严禁把全身母图的长文本整段重复粘贴进派生图**；
   - 特写只列人脸、头发、衣领。若带上下装和鞋履，模型会为了画鞋强行将景别拉远成半身或全身。

3. **严禁用词禁区**
   - **严禁使用** `model sheet / turnaround / character sheet / three-view`：生图模型看到这些词会在单张画布上强行画多个视图小人；
   - **严禁写** `photorealistic / hyper-realistic`：会诱导模型输出带有强烈塑料感和假皮感的游戏 CG，写实画风请用 `A real photograph, not a render, 85mm lens, natural daylight`；
   - **严禁中文字符入图**：提示词中若出现中文标题或中文标注，会被模型画成扭曲的水印乱码。

---

## 二、MiniMax H3 投喂权威决策（母图 vs 三视图）

### 1. 结论
- **直接投喂 MiniMax H3：默认只投【独立母图（3:4 竖）】×1**；五官特写（1:1 方）**按图槽预算追加**，不是无条件双图（真源 `prompt_rules.CLOSEUP_RULE`：本段图槽上限 `check_h3.IMG_MAX` 张，先给"这段真的在画的人/景/物"，只剩空槽且该角色这段确实有近景/特写档才加）；
- **三视图 / 四格板：仅作为本地美术设计和人体比例归档使用，严禁将三视图/四格板直接作为参考图投喂 MiniMax**。

### 2. 为什么不能投三视图？
- MiniMax H3 的 Ref2VA（多模态参考）会将单张输入图理解为“一个在场实体的当前状态”；
- 投喂包含正/侧/背三视的拼图时，模型会将画面中的多个视图误判为**“画面中同时站着 3 个长得很像的人”**，直接导致成片中出现人物分身、鬼影或多头肢体畸变；
- 投喂"正面全身母图（锁服制身姿） + 五官特写图（锁骨相眼眸）"，模型能最清晰地剥离面部特征与身体特征——**这是图槽有富余时的最优解**（官方允许一个主体由多张参考图定义），不是每段都要凑满两张：多占的那一格本来属于另一个主体。
