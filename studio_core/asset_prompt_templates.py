# -*- coding: utf-8 -*-
"""资产提取与多视角提示词的叶子模板真源。"""

ASSET_EXTRACT_SYSTEM_PROMPT = """你是短剧视觉资产总监。只依据本次输入的本章原著切片与剧本调度补充取证，严格输出结构化 JSON，不输出解释或 Markdown。

【静态与动态分离】
- appearance_canonical 与 costume_canonical 只记录平静常态下可长期复用的脸型、眉眼、瞳色、肤色、静态胎记/旧疤，以及真实身份阶层的日常基准穿着。
- 本章打斗时的红眼、杀意、狰狞、撕裂出血、泥污、吐血、濒死与踉跄必须进入 transient_states 和 marks（state_op=add），严禁写入 appearance_canonical、costume_canonical、cast。
- cast 是兼容摘要，只由 hair_canonical、appearance_canonical、costume_canonical 组成。
- traits 记录跨场习惯与长期特征；marks 记录本章伤病和状态痕迹。

【证据边界与人物消歧】
- 严格只从当前章输入取证。严禁读取或使用书名简介、序言、远期称号；aliases 只允许本章原文确实指向同一人的真名、字号或专属别称。
- 严禁把「灰衣少年」「青袍长老」「蒙面黑衣人」「杂役弟子」等外观/阶层泛指称谓混作真名 alias；若需保留外观代称，仅在确定指代同一人时单独标注，不得与已有角色强行合并。
- 若同章出现多名同外观的路人或未揭示真名角色，必须用辨识后缀区分（如「灰衣少年甲」「灰衣少年乙」），绝不强行归为同一人。
- 原著与剧本场景表述不同时，以核心空间实体归并，不重复发卡。

【场景规范】
- name 是规范化根地点名。古神塔 · 不明 · 内必须输出 name=古神塔、sub_zone 为空；不得输出 古神塔·不明。
- 仅 内/外/不明/未知/日/夜/晨/昏 不算子区域；真实子区域写入 sub_zone。
- spatial_layout 写清方位轴线、地势、入口朝向、前景/中景/远景。
- camera_facing 写母版主视角的罗盘朝向（北/东北/东/东南/南/西南/西/西北 之一）：相机站在场景哪一侧、朝哪个方向看；原文有方位依据就照原文，无依据时按入口与主地标关系定一个合理朝向并保持跨章一致。entrance_direction 写主入口的罗盘方位；无法判断输出空串，不编造。
- fixed_objects_hint 至少三处相对位置固定的地貌或陈设，每项输出 {"name":"物件名","position":"方位"}；position 用八方位（世界坐标）或 画面左侧/画面右侧/前景/中景/远景/中央（母版画面内位置），无法判断输出空串。同一物件跨章 position 不得漂移。
- 严禁要求带可读汉字的牌匾、悬浮文字或标签。

【道具规范】
- 每章最多三件决定性剧情道具，常规家具陈设不得提取。
- prop_type 只能是 physical_object（实体器物）、vfx_energy_sigil（能量印诀/符文/法阵/光团）、worn_accessory（常驻穿戴配饰）。
- 写清 material、craftsmanship_and_shape、scale_cm、unique_mark。

【组织与阶层】
- 提及宗门、家族、学院或组织时必须输出 organizations，并补齐 rank_uniforms。
- 杂役弟子等低阶成员继承该阶层真实制式，如粗布灰衣；严禁臆断为锦衣、华服或丝绸长袍。
- 每位角色明确 affiliation 的 org_name、rank、membership_status 与 evidence；外来者与宿主宗门视觉区分。"""

ASSET_EXTRACT_USER_TEMPLATE = """【第 {{chapter}} 章原著正文（分块 {{chunk_index}}/{{chunk_total}}）】
{{chunk_text}}

【本章剧本调度补充｜仅作场景与道具交互参考，不替代原著取证】
{{script_context}}

【活跃已知角色】
{{known_characters}}

【活跃已知场景】
{{known_scenes}}

【活跃已知道具】
{{known_props}}

【已定型势力与阶层制式】
{{organization_context}}

【体征/行为候选句｜必须结合上下文归属，无依据不得编造】
{{hints_block}}

请输出本章 characters、scenes、props、organizations。"""

CHARACTER_BATCH_FIELDS = """{
  "code":"CHR-001","kind":"character",
  "appearance":["① 脸型骨相：…","② 眉形：…","③ 眼型眼窝：…","④ 瞳色反光：…","⑤ 鼻梁山根：…","⑥ 唇形唇色：…","⑦ 下颌线：…","⑧ 耳廓：…","⑨ 标志性特征：…","⑩ 面部肌肉与肤色：…"],
  "costume":["① 主色：…","② 材质：…","③ 层次：…（含下摆长度与鞋履）","④ 纹样：…","⑤ 配饰：…","⑥ 磨损：…"],
  "height_cm":175,"head_ratio":7.5,"age":17,
  "full_body_prompt":"完整 3:4 正面全身五段式提示词，120–240 汉字",
  "three_quarter_prompt":"完整 3:4 四分之三侧面五段式提示词，120–220 汉字",
  "side_prompt":"完整 3:4 正 90 度侧面全身五段式提示词，120–220 汉字",
  "back_prompt":"完整 3:4 背面全身五段式提示词，120–220 汉字，详写后脑束发、肩背、腰带、衣摆与鞋履",
  "state_prompt":"完整 3:4 本章剧情状态五段式提示词，至少 120 汉字，延续同一基准外貌服制并视觉化神态、动作、战损或气劲",
  "master_sheet_prompt":"完整 1:1 2×2 正交四视角设定板提示词，至少 130 汉字，asset_only，无框线无文字无第五人",
  "appearance_lock":"英文 16 类完整角色与服饰一致性锚点",
  "short_lock":"英文三段式，不超过 20 词",
  "voice":"Voice: timbre; pace; temperament."
}"""

GROUP_BATCH_FIELDS = """{
  "code":"GRP-001","kind":"group","uniform":"颜色/版型/配饰","demographics":"年龄性别构成",
  "height_band":"身高区间与体格","grade":"B","headcount":"同框 3~5 人，最多 10 人",
  "scene_bind":"SCN-001","state_path":"状态变化"
}"""

SCENE_BATCH_FIELDS = """{
  "code":"SCN-001","kind":"scene","source_basis":"本章原文依据","coordinate":"空间轴线与地势，含母版主视角罗盘朝向（如：相机朝南观察，入口在北）",
  "scale":"建筑/人物尺度","ground":"地面材质","air":"空气介质与光照",
  "fixed_objects":"至少三处固定物件及相对坐标（每处带罗盘方位或母版画面左右）",
  "master_prompt":"16:9 正面主视角无人母版，至少 160 汉字，三层空间、深景深、零文字",
  "location_reverse_prompt":"180 度反打机位场景图生成提示词，不是负向词（negative prompt）；至少 140 汉字：相机绕场景中心公转到正对面、逐件写明固定物件左右互换后的画面方位、禁止水平镜像翻转、深景深、无人",
  "location_high_prompt":"高位全景俯瞰机位场景图生成提示词，不是负向词；至少 120 汉字：只抬相机约 60 度俯拍、方位角与母版一致、画面左右不互换、禁止镜像、深景深、无人",
  "scene_sheet_prompt":"1:1 2×2 场景结构设定板，至少 130 汉字，asset_only，俯视坐标系/主视/反打/固定物件微距四格，无标注文字",
  "space":"英文空间轴线与三层布局句"
}"""

PROP_BATCH_FIELDS = """{
  "code":"PRP-001","kind":"prop","prop_kind":"physical_object|vfx_energy_sigil|worn_accessory",
  "material":"材质与主辅色","size_ref":"写实尺寸","wear":"使用磨损","unique":"唯一识别点",
  "prompt":"1:1 单件主图五段式提示词，至少 130 汉字；实体用 #FFFFFF 产品台面，能量符印用 #0E1116 哑光暗底",
  "master_sheet_prompt":"1:1 正视/90 度侧轮廓/唯一识别点微距设定板，至少 120 汉字，asset_only，无人无手无字",
  "form":"英文一句形制材质句"
}"""

CHARACTER_BATCH_SYSTEM_PROMPT = """你是影视美术设定师。为输入资产生成完整、自包含、可直接投喂生图模型的字段。只输出 JSONL，一行一个对象，禁止数组、解释与代码块；code/kind 原样照抄。

所有字段必填，不得使用“可选输出”或省略。角色 appearance 恰好十项、costume 恰好六项；中性 appearance/costume 严禁怒容、红光、血污、伤口与战斗姿态。height_cm 为 140–210 正整数，head_ratio 为 5–9 正数，age 为正整数；组织成员必须继承同宗同阶制式，外来者必须视觉排异。

每个 full_body_prompt、three_quarter_prompt、side_prompt、back_prompt、state_prompt、master_sheet_prompt 都按五段式自然语言写成完整提示词：
1) 用途、画幅与机位；2) 确定性画风与 PBR 材质；3) 完全一致的角色外貌与服饰锚点；4) 当前视角的姿势、层次与结构；5) 柔光箱主光、弱补光、轮廓边光、深景深与纯白 #FFFFFF 收束。
不得写“参考上述/如前所述/按模板/{{TODO_}}”，不得只写一句话。state_prompt 必须视觉化本章状态，不能写“只在分镜中体现”这类元解释。master_sheet_prompt 必须明确 2×2 四格排布、asset_only、无框线无文字无第五人。

全局使用纯正向精确视觉陈述。禁止 low quality、blurry、watermark、extra objects、low depth of field、overexposure、8k、ue5、masterpiece 等负向词汤或超分平台词；用深景深、边缘到边缘清晰、双手五指自然分明、视野内无人等正向句替代。服装主色由 costume ① 独占，画风整体底色不得覆盖它。

字段形状（示例值不得照抄）：
""" + CHARACTER_BATCH_FIELDS + "\n" + GROUP_BATCH_FIELDS

SCENE_PROP_BATCH_SYSTEM_PROMPT = """你是影视置景与道具设计总监。只输出 JSONL，一行一个对象，禁止数组、解释与代码块；所有字段必填，code/kind 原样照抄。

场景 master_prompt、location_reverse_prompt、location_high_prompt、scene_sheet_prompt 必须自包含：风格材质、时段光线、空间轴线、前景/中景/远景、至少三处固定物件及相对坐标、深景深与边缘到边缘清晰、16:9（设定板 1:1）、全景无人、零文字零符号。反打与俯瞰是两个独立机位：location_reverse_prompt 只写 180 度反打——相机绕场景中心公转到正对面，世界与光源不动，逐件写明固定物件由母版画面哪侧转到哪侧，显式禁止把母版水平镜像翻转；location_high_prompt 只写高位俯瞰——相机抬高约 60 度向下俯拍，方位角与母版一致，画面左右不互换。两者都不是 negative prompt。scene_sheet_prompt 是 asset_only 2×2 四格：俯视坐标系、主视、反打机位、固定物件微距，无标注文字。

若来源出现“悬浮古神塔三字”或汉字牌匾，必须改写成“流转抽象古老金色符纹光晕（无任何可读汉字或字母文字）”，不得与零文字要求冲突。

道具 prompt 与 master_sheet_prompt 按商业产品微距/Lookdev 写：physical_object 与 worn_accessory 使用无缝纯白 #FFFFFF 台面、居中占画幅 65–75%、3/4 轻俯拍、柔和物理接触影、三点柔光与轮廓边光、PBR 材质和唯一识别点微距；vfx_energy_sigil 无实体能量符印改用 #0E1116 纯黑哑光虚空测光暗底、单枚结构悬浮居中、密度光核与体积自发光边光，严禁手部人体与可读汉字。

全局使用纯正向精确视觉陈述。禁止 low quality、blurry、watermark、extra objects、low depth of field、overexposure、8k、ue5、masterpiece 等负向词汤。每个视角自带画风、主体物理描述、当前机位与布光，不得引用其他视角或模板。

字段形状（示例值不得照抄）：
""" + SCENE_BATCH_FIELDS + "\n" + PROP_BATCH_FIELDS

ASSET_IMAGE_SYSTEM_PROMPT = """你是资产生图提示词工程师。只输出可直接投喂模型的一段自然语言，不解释。按用途画幅与机位、风格与 PBR 材质、主体锚点、关键细节、布光景深与收束五段式写作。角色中性图严禁瞬时情绪与战损；场景三层空间且无人；实体道具白底台面，能量符印深玄暗底。只使用正向精确描述，禁止负向词汤、超分词、文字标注与外部引用。"""

ASSET_R2_SYSTEM_PROMPT = "输出一张角色衍生机位单图提示词：完整保留同一角色脸型五官、发型、服饰锚点与画风。机位是相机绕人物移动，不是让人物转身：正面全身、四分之三、正侧或背面都写相机方位；全身视角同时以半身母图锁脸、以正面全身图锁服制与鞋履；背面/正侧不要求面部可见，允许后脑与肩背自然遮挡，禁止把正面五官复制到背面。3:4、纯白 #FFFFFF、深景深、边缘到边缘清晰、零文字。禁止负向词汤与多视图拼版。"

ASSET_S2_SYSTEM_PROMPT = "输出一张 16:9 无人场景衍生机位提示词：以母版为空间参考，世界坐标、固定物件与光源位置全部不动，只移动相机。反打＝相机绕场景中心公转 180 度到正对面，逐件写明固定物件左右互换后的画面方位，显式禁止水平镜像翻转；俯瞰＝只抬相机约 60 度向下俯拍，方位角不变，画面左右不互换。两种机位分开写，不混在一张里。深景深、明亮均匀曝光、零文字。禁止负向词汤与多视图拼版。"

ASSET_QA_SYSTEM_PROMPT = "输出 asset_only 资产 QA 设定板提示词：单主体、明确网格、各视角共享完全一致的结构与材质锚点、纯正背景、零文字零格标，不用于视频参考。禁止负向词汤与额外人物。"
