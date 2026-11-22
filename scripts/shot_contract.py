#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""shot_contract.py — 镜头契约的唯一真源：词表 / 校验 / 渲染（纯标准库，无副作用）

**为什么要有这个文件**

改版前 `[Shot N]` 是一个自由文本槽（`{{TODO_SHOT_n}}`）：装配器只写
`the camera cuts to <Subject k> {{TODO_SHOT_n}}`，镜内内容全凭模型自由发挥。
后果不是"措辞不够漂亮"，而是**摄像信息在装配层被整块丢掉**——剧本里
`【镜 3】近景 · 仰拍 ｜ 缓推 ｜ 4s` 的景别、角度、运镜，一个字都进不了 H3 正文；
而机检 60+ 条判据全在格式层，没有一条检查画面。同一个自由文本槽同时毁掉了
"可校验性"和"可拍摄性"。

这个模块把那一个槽换成**有类型的镜头契约**：

    4 个事实位（代码从剧本派生，模型不许改）
        size_cn / angle / light / move + dur → lens（焦段按景别查表）
    6 个必填判断位（模型填，中英数都有上限）
        subject / facing / start / change / stop / background
    1 个段末必填 + 3 个选填
        end_frame（只在本段最后一镜必填，服务段间回流）/ prop / light_delta / intent

**分工纪律**：事实位由 `parse_shot_line()` 从剧本确定性派生，判断位只由模型写；
`render_shot_line()` 只做拼装，不做创作。三者都在本文件，任何一侧改口径都会先撞
本文件的自检，而不是撞到成片。
台词行同样不进判断位：口型状态（对白/心声/画外/介质声）由 `drama_format.lip_state()`
从剧本语气注确定性派生，再由 `render_dialogue_line()` 拼官方骨架——
模型一旦能写台词句，同一句就会这段闭嘴、下段张嘴（串音）。

**词表真源**：
  · 景别 12 档复用 `check_script.SIZE_TO_CLASS`（文档真源 references/script-format.md §镜头行三段）
  · 运镜英文严格取官方 `references/official/base-en.txt` §4.3 的 motion type 表，
    写成句内自然英文（官方明令"不堆标签"），不自己造动词
  · 角度词取自 `check_script.ANGLE_WORDS`，但「逆光/侧逆光」是用光不是机位——
    它们在 ANGLE_WORDS 里是历史遗留，这里归到 LIGHT_WORDS，否则
    `【镜 12】特写 ｜ 侧逆光 ｜ 6s` 会被当成"仰角"渲染。

用法：
    python shot_contract.py --self-test
"""

import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import check_script                                                      # noqa: E402
from drama_format import (LOCK_HEADING_RE, lip_state,  # noqa: E402  口型状态与资产锁栏标题的唯一派生处
                          lock_field_of_word)

# ─────────────────────────── 词表（唯一真源） ───────────────────────────

# 景别 → 英文渲染词。档位（远/全/中/近/特/空）不在这里重定义，直接查 check_script。
# 每一档给一个**不同的**英文词：中文 12 档在英文里挤成 4 个词，就等于没有景别。
SIZE_NOUN = {
    "大远景": ("extreme wide shot", "远"),
    "远景": ("wide shot", "远"),
    "大全景": ("wide full shot", "远"),
    "全景": ("full shot", "全"),
    "中全景": ("medium full shot", "全"),
    "中景": ("medium shot", "中"),
    "中近景": ("medium close-up", "中"),
    "近景": ("close shot", "近"),
    "特写": ("close-up", "特"),
    "大特写": ("extreme close-up", "特"),
    "微距": ("macro shot", "特"),
    "空镜": ("empty shot", "空"),
}

# 角度：只收"机位/视点"，不收用光。eye level 是默认值，渲染时省略。
ANGLE_ADJ = {
    "平视": "",                    # 默认，不写
    "俯拍": "high-angle",
    "俯视": "high-angle",
    "高机位": "high-angle",
    "仰拍": "low-angle",
    "仰视": "low-angle",
    "低机位": "low-angle",
    "过肩": "over-the-shoulder",
    "主观": "point-of-view",
    # 表现力枚举（参考 .laoli-ref 短剧摄影体系）：方向轴与稳定度轴。
    # 每个词给**唯一**英文——同义归一（俯拍/俯视/高机位）会合并机位，
    # 而这里几档若撞词，C2「相邻镜不得撞机位」就分不出侧45度与侧面。
    "侧45度": "three-quarter angle",      # 约 45° 侧机位：对话/对峙的默认机位
    "侧面": "profile angle",              # 90° 正侧：疏离、诀别、内心封闭
    "背面": "rear angle",                 # 机位在人物身后
    "荷兰角": "Dutch angle",              # 倾斜构图：世界失衡
    "手持轻": "light handheld",           # 手持烈度三档，必须彼此可区分
    "手持中": "moderate handheld",
    "手持重": "heavy handheld",
}

# 用光（剧本镜头行里会写，例如「特写 ｜ 侧逆光 ｜ 6s」）→ 段内 light_delta 的基准
LIGHT_EN = {
    "侧逆光": "backlit from behind with a rim of light along the edge",
    "逆光": "backlit, silhouette edges glowing",
    "背光": "backlit, silhouette edges glowing",
    "顺光": "flat frontal light",
    "侧光": "side light raking across the surface",
    "顶光": "hard overhead light",
    "底光": "low uplight from below",
    "轮廓光": "rim light outlining the silhouette",
    "柔光": "soft diffused light",
    "硬光": "hard directional light",
}

# 运镜 → 句内英文（官方 motion type 写法：The camera <verb> …）
# 方向词单独收：`横移` 没写方向时渲染成 trucks sideways，不替作者编方向。
MOVE_EN = {
    "固定": "holds a static shot",
    "静止": "holds a static shot",
    "静止镜头": "holds a static shot",
    "缓推": "pushes in at slow speed",
    "推": "pushes in",
    "推镜": "pushes in",
    "缓拉": "pulls out at slow speed",
    "拉": "pulls out",
    "拉镜": "pulls out",
    "跟移": "tracks the subject",
    "跟拍": "tracks the subject",
    "跟": "tracks the subject",
    "跟随": "tracks the subject",
    "左摇": "pans left",
    "右摇": "pans right",
    "摇": "pans",
    "摇镜": "pans",
    "左横移": "trucks left",
    "右横移": "trucks right",
    "横移": "trucks sideways",
    "侧移": "trucks sideways",
    "移": "trucks sideways",
    "移镜": "trucks sideways",
    "滑轨": "trucks sideways on a slider",
    "环绕": "arcs around the subject",
    "升降": "pedestals",
    "升": "pedestals up",
    "降": "pedestals down",
    "上摇": "tilts up",
    "下摇": "tilts down",
    "手持": "holds a slightly shaky handheld frame",
    "晃动": "holds a slightly shaky handheld frame",
    "手持微晃": "holds a slightly shaky handheld frame",
    "甩镜": "whips round at fast speed",
    "甩": "whips round at fast speed",
    "拉焦": "racks focus",
    "变焦": "zooms",
    "推拉": "pushes in then pulls out",
}

# 焦段按景别查表（doc §4.2 的联动区间，取区间中位）。模型不填焦段，避免多一个能写错的地方。
LENS_BY_SIZE = {
    "大远景": 24, "远景": 24, "大全景": 35, "全景": 35, "中全景": 35,
    "中景": 50, "中近景": 50, "近景": 85, "特写": 85,
    "大特写": 135, "微距": 135, "空镜": 35,
}

# 远/全档的取景余量：人物占画面高度的比例区间（末镜不写死，是范围）。
# **这是几何推算，不是官方数字**：脸高 ≈ 头高/1.35 ≈ 身高/9.2，横屏 16:9 下
# 「全身入画 + 环境可读」的取景把身高压到画面高度的 25-50%，于是脸部只占画面高度
# 约 3-6%（竖屏 9:16 更低）。用途有两个：① 给「远景不露脸」提供可算的依据，
# 不靠「感觉太远」；② 渲染时不带百分数——数字不进 prompt，只进文档与门禁文案。
FRAME_COVERAGE = {
    "大远景": (0.08, 0.15), "远景": (0.15, 0.25), "大全景": (0.25, 0.40),
    "全景": (0.40, 0.55), "中全景": (0.55, 0.70), "中景": (0.70, 1.0),
    "中近景": (0.70, 1.0), "近景": (0.70, 1.0), "特写": (0.70, 1.0),
    "大特写": (0.70, 1.0), "微距": (0.70, 1.0), "空镜": (0.0, 0.0),
}


def face_share_of_frame(size_cn):
    """景别 → 脸部占画面高度的比例区间（几何推算，见 FRAME_COVERAGE 的注释）。"""
    lo, hi = FRAME_COVERAGE.get(size_cn or "", (0.0, 0.0))
    return (lo / 9.2, hi / 9.2)

# 朝向 + 画面位置（判断位，必填枚举）
FACING_EN = {
    "left_third": "positioned in the left third of frame",
    "right_third": "positioned in the right third of frame",
    "center": "centred in frame",
    "profile_left": "turned in profile toward frame left",
    "profile_right": "turned in profile toward frame right",
    "back": "seen from behind, back to camera",
    "over_shoulder": "seen over the near shoulder",
}

# 剧本台词行的语气注（DIALOGUE_RE 的 tone/pre 组）→ 英文交付语。剧本层默认不写，写了就得认。
# 这里只管**怎么念**；嘴动不动由 `drama_format.lip_state()` 的四个口型状态决定，
# 两个词表不许互相顶替（旧版把「（画外）」当语气词写成 `off-screen` 状语，
# 台词照样是张嘴 `says`——这就是心声被编译成开口台词的那条路径）。
TONE_EN = {
    "低声": "in a low voice",
    "轻声": "softly",
    "沉声": "heavily",
    "冷声": "coldly",
    "冷笑": "with a cold laugh",
    "怒声": "angrily",
    "怒吼": "shouting",
    "急促": "quickly, short of breath",
    "颤声": "shakily",
    "嘶哑": "hoarse",
    "平静": "evenly",
    "断然": "flatly",
    "低喝": "in a sharp low voice",
    "咬牙": "through clenched teeth",
    "自语": "to himself",
}


def tone_delivery(markers):
    """括号注串 → 英文交付状语（取词表里第一个命中的；没命中就不写状语）。

    取**子串**而不是整串查表：一行台词现在可能带两个括号注（`（电话）张超（低声）：`
    的前置注 + 语气注合并成 `（电话）（低声）`），整串查表会把「低声」丢掉。
    """
    text = str(markers or "")
    for word, en in TONE_EN.items():
        if word in text:
            return en
    return ""


# ─────────────────────── 口型四态（官方 base-en §4.4 · voiceover-weaving.md §一） ───────────────────────
# 生视频模型最容易出的三类事故都是口型：心声乱张嘴、双人同框说话人错位、全员张嘴融化。
# 所以四态必须写在**句子骨架**里，而不是留给模型逐段判断——同一集同一句台词，
# 上一段闭嘴、下一段张嘴，观众看到的就是串音。
# 短语逐字取自官方 `references/official/base-en.txt:136-139`（voiceover 固定短语 + 闭口证据）
# 与 `references/voiceover-weaving.md` §一 的四行公式；`with active lip-sync` 是本项目对
# 「开口台词」的显式绑定（官方对白样例不带它，但缺了它机检就无法区分「谁在说」）。
LIP_ACTIVE = "with active lip-sync"
LIP_VO_PHRASE = "says in an off-screen voiceover"
LIP_INNER_PHRASE = "says in an off-screen voiceover as an inner monologue"
LIP_MEDIA_PHRASE = "says through the %s speaker"
LIP_CLOSED = "lips remain completely closed"

LIP_SIGNATURES = {
    "dialogue": re.compile(r"with active lip-sync", re.I),
    "inner": re.compile(r"as an inner monologue", re.I),
    "vo": re.compile(r"says in an off-screen voiceover", re.I),
    "media": re.compile(r"says through the (?:phone|telephone|radio) speaker", re.I),
}
LIP_CLOSED_RE = re.compile(r"lips\s+remain\s+completely\s+closed", re.I)
# 哪些状态必须带闭口证据（官方 base-en §4.4 逐条要求）：对白是张嘴态，剩下三态都画着嘴不动。
LIP_CLOSED_REQUIRED = ("inner", "vo", "media")
# 心声明细短语里含画外短语（官方就是这么写的），判状态时先摘掉更具体的那个
LIP_SUBTYPES = {"vo": "inner"}


def lip_states_of(line):
    """产物台词行命中的口型状态集合（已消解 inner ⊂ vo）。"""
    hits = {st for st, rx in LIP_SIGNATURES.items() if rx.search(str(line or ""))}
    for general, specific in LIP_SUBTYPES.items():
        if specific in hits:
            hits.discard(general)
    return hits


# 闭口证据 / 代词：从英文外观锁确定性推所有格，判不出性别用 `their`——
# 宁可中性，也不替作者给角色选性别（C5 的代词冲突用同一对正则，别两处各写一把尺）。
FEMALE_LOCK = re.compile(r"\b(woman|female|girl|lady|madam)\b", re.I)
MALE_LOCK = re.compile(r"\b(man|male|boy|lord|sir)\b", re.I)


def lock_possessive(lock):
    return "her" if FEMALE_LOCK.search(str(lock or "")) else (
        "his" if MALE_LOCK.search(str(lock or "")) else "their")


def render_dialogue_line(state, who, spk_no, text, delivery="", closed_poss="their",
                         surface="", listeners=()):
    """台词行 → 官方英文句；口型状态由 `drama_format.lip_state()` 派生，函数只管拼骨架。

    `who`：`<Subject 2>`，或说话人没有已定义主体时的**稳定声音描述**
    （官方 ref-en §5.1：`A low, hoarse male voice`，同一集逐字复用）。
    `closed_poss`：闭口证据的所属（心声/画外用说话人自己，官方样例如此；
    介质声与「无主体声音」用在画面里那个人，见 voiceover-weaving.md §一 第 2 条）。
    `listeners`：同镜在画的其他 `<Subject k>`，非空时补一行「只有说话人动嘴」——
    双人同框是说话人错位的高发帧，这句话是口型的归属声明，不是修辞。
    """
    head = "%s (S%d)" % (who, int(spk_no))
    tail = (", " + delivery) if delivery else ""
    if state == "dialogue":
        line = "%s says%s %s: <d>[Chinese] %s</d>" % (head, tail, LIP_ACTIVE, text)
        if listeners:
            line += " (Note: only %s (S%d) moves lips to match the speech; %s keep lips closed listening.)" % (
                who, int(spk_no), " and ".join(listeners))
        return line
    if state == "inner":
        return "%s %s%s: <d>[Chinese] %s</d> while %s %s, no mouth movement." % (
            head, LIP_INNER_PHRASE, tail, text, closed_poss, LIP_CLOSED)
    if state == "media":
        return "%s %s%s: <d>[Chinese] %s</d> while %s %s." % (
            head, LIP_MEDIA_PHRASE % (surface or "phone"), tail, text, closed_poss, LIP_CLOSED)
    return "%s %s%s: <d>[Chinese] %s</d> while %s %s." % (
        head, LIP_VO_PHRASE, tail, text, closed_poss, LIP_CLOSED)


# ─────────────────────────── 远景不露脸（景别与脸部信息的几何约束） ───────────────────────────
# 依据（本仓纪律，非官方明文）：`h3-video-prompt.md` 末帧四要件「⛔ 禁大远景/远景收束
# ——人物过小，尾帧提供不了脸部信息，伤主角脸一致」与 `props-and-crowd.md` 「远景格不刻画
# 个体五官（防止模型发明个体脸 → 下段变脸）」。几何原因很直白：24-35mm 拍全身时脸只占
# 几十像素，写「瞳孔收缩/咬肌跳动」模型只有两条路——把脸画糊，或把镜头推近（景别就不是远景了）。
# 官方没有这一条的成文规则，所以级别按本仓纪律记，见 docs/PROMPT-BEST-PRACTICES.md §5 的「依据」列。
NO_FACE_SIZES = ("大远景", "远景", "大全景", "全景", "空镜")
FACE_CLASSES = {"大远景": "远", "远景": "远", "大全景": "远", "全景": "全", "空镜": "空"}

# 英文按词边界匹配：`face` 不算 `faces`（"faces the doorway" 是朝向，远景里看得见）。
# `faces/facing/face-down` 这类朝向短语先用 _FACE_ORIENT 摘掉再查，剩下的才是五官描述。
FACE_WORDS_EN = (
    r"eyes?", r"gaze", r"stare", r"glare", r"pupils?", r"irids?", r"eyelids?",
    r"brows?", r"eyebrows?", r"smiles?", r"grins?", r"frowns?", r"lips?", r"mouth",
    r"jaws?", r"cheeks?", r"teeth", r"expressions?", r"tears?", r"facial", r"face",
    r"squint(?:s|ed|ing)?", r"wince(?:s|d)?", r"flinch(?:es|ed|ing)?",
)
FACE_WORDS_CN = ("五官", "眼神", "眼眸", "眼睛", "瞳孔", "眼球", "眼皮", "脸", "表情",
                 "嘴角", "咬肌", "眉", "眼眶", "泪", "目光", "瞪", "皱眉", "微笑", "神情")
_FACE_ORIENT = re.compile(
    r"\bfac(?:e|es|ing)\s+(?:toward|to\b|away|down|up|into|first|forward|out)\b", re.I)
_FACE_EN_RE = re.compile(r"\b(?:%s)\b" % "|".join(FACE_WORDS_EN), re.I)


def size_cn_in_line(line):
    """渲染后的 `[Shot N]` 行 → 中文景别（没有项目上下文时反查用，如 quality_score 单跑产物）。

    按英文词长度从长到短匹配：`extreme close-up` 里也含 `close-up`，
    先匹配短的会把大特写读成特写——同一档还好，跨档就判错。
    """
    low = str(line or "").lower()
    for cn, (en, _cls) in sorted(SIZE_NOUN.items(), key=lambda kv: -len(kv[1][0])):
        if re.search(r"\b%s\b" % re.escape(en), low):
            return cn
    return ""


def face_words_in(text):
    """文本里的脸部·眼神词（先摘掉朝向短语，`faces the doorway` 不算露脸）。

    构造层（判断位）与产物层（渲染后的 `[Shot N]` 行）共用这一把尺，
    否则同一句画面在编译前合法、编译后被自己的门判违规。
    """
    t = _FACE_ORIENT.sub(" ", str(text or ""))
    hits = {str(h).lower() for h in _FACE_EN_RE.findall(t)}
    hits |= {w for w in FACE_WORDS_CN if w in t}
    return sorted(hits)


def face_hits(facts, shot):
    """(远景档违规词列表, 说明)。非远/空档返回空列表——这是几何约束，不是审美偏好。"""
    size_cn = str((facts or {}).get("size_cn") or "")
    if size_cn not in NO_FACE_SIZES:
        return []
    out = []
    for key in ("start", "change", "stop", "background", "end_frame", "prop"):
        hit = face_words_in((shot or {}).get(key) or "")
        if hit:
            out.append("%s:%s" % (key, "、".join(hit[:3])))
    return out


def no_face_fix(size_cn):
    return ("换成中景/近景（脸部信息要看得见就得推近），或把表情交给下一个反应镜；"
            "确实要留在「%s」就改写成身体朝向与位移（背影/侧身/走进画面深处），"
            "空镜则写明画内没有人" % size_cn)

# 末帧停点信号（C9 文本级复核用；契约层已经保证 stop 非空，这里防手改产物）
STOP_SIGNALS = (
    "stop", "stops", "stopped", "halt", "halts", "holds", "hold", "lands", "landed",
    "settles", "settled", "freezes", "frozen", "stays", "stays put", "remains",
    "planted", "locked", "still", "in place", "comes to rest", "hangs", "ending",
)

# 空词黑名单（C10）：这些词不产生画面信息，只是把"没想清楚"包了一层
EMPTY_WORDS = (
    "电影感", "唯美", "氛围感", "高级感", "大片感", "震撼", "张力十足", "情绪饱满",
    "cinematic feel", "epic", "beautiful", "emotional", "dramatic lighting",
    "high quality", "masterpiece", "storytelling", "breathtaking",
)

# 裸否定（C11）：H3 没有 negative prompt 机制，写"不要出现 X"等于把词根留在正文
BARE_NEGATION = re.compile(
    r"\b(no (?:blood|gore|text|people|watermark|extra|humans?)\b|"
    r"without (?:any )?(?:blood|text|people|watermark)|"
    r"do not (?:show|include|add)|don't (?:show|include|add))\b", re.I)

# 契约槽位清单 —— 唯一真源。改这里，校验/渲染/脚手架/文档四处一起变。
# 口型四态不在这里：台词行骨架由 `drama_format.lip_state()` 从剧本语气注确定性派生、
# 由 `render_dialogue_line()` 渲染，模型写不得——旧版留一个 `voiceover` 判断位，
# 等于把「这段闭嘴、下段张嘴」的串音风险重新交回模型。
REQUIRED_SLOTS = ("subject", "facing", "start", "change", "stop", "background")
OPTIONAL_SLOTS = ("prop", "light_delta", "intent", "end_frame")
# 镜头卡三键（W23）：不是文本槽位，不进 slot_spec/编辑器槽位；但属于每镜契约，
# 由 `empty_slots()` 一起摆出来，studio 保存与 LLM 槽位合并对它们放行。
CARD_SLOTS = ("cast", "is_combat", "combat")

SLOT_LABELS = {
    "subject": "主体图号",
    "facing": "朝向与站位",
    "start": "动作起势",
    "change": "受力变化",
    "stop": "终点姿态",
    "background": "背景锚点",
    "prop": "关键道具（选填）",
    "light_delta": "用光增量（选填）",
    "intent": "镜头意图（选填）",
    "end_frame": "段末帧（段末镜必填）",
}


def slot_spec():
    """→ 给前端/文档的槽位契约：顺序、必填、中文名、填写说明、词预算、枚举值。

    编辑器不再自带一份字段表——前端拿到的就是 `REQUIRED_SLOTS + OPTIONAL_SLOTS`，
    改契约只改这一处。`options` 非空表示该位只能从枚举里选（当前只有 facing）。
    """
    out = []
    for key in REQUIRED_SLOTS + OPTIONAL_SLOTS:
        out.append({
            "key": key,
            "required": key in REQUIRED_SLOTS,
            "label": SLOT_LABELS[key],
            "hint": _slot_hint(key),
            "budget": WORD_BUDGET.get(key),
            "options": list(FACING_EN) if key == "facing" else [],
        })
    return out

WORD_BUDGET = {"start": 24, "change": 24, "stop": 24, "background": 20,
               "light_delta": 14, "end_frame": 24, "intent": 20}
# 老骨架的文本占位符（`{{TODO_SHOT_3}}` 那一代）。判断位里还留着它就等于没填：
# 占位符非空，按「有内容」放进 prompt 会把 `{{…}}` 直接交付给出片模型。
SLOT_PLACEHOLDER = "{{TODO_"
SHOT_LINE_MAX_WORDS = 70        # 整行上限（超过就是把形容词堆回来了）
SUBJECT_DEF_MAX_CHARS = 400     # 段内 [subject_definitions] 预算（省下来的给画面）

# 人物镜的 `start` 必须动词开头：装配器会把它接在 `<Subject N>` 后面，
# 写成「her fingers curl…」会渲染出 `<Subject 2> her fingers curl…`。
BAD_START_OPENERS = frozenset("""
his her their its the a an both one two three four five this that these those
he she they it there here
""".split())

CJK_RE = re.compile(r"[\u4e00-\u9fa5]")

_PREPS = frozenset({'into', 'against', 'on', 'at', 'in', 'towards', 'toward', 'to', 'from', 'as', 'over', 'under', 'through', 'with', 'by', 'around', 'behind', 'beside', 'upon'})

_ACTION_VERBS = (
    r'(?:clenches?|digs?|fills?|grips?|presses?|holds?|strikes?|turns?|slashes?|'
    r'meets?|grabs?|reaches?|drops?|moves?|shakes?|trembles?|rests?|tightens?|'
    r'opens?|closes?|locks?|stands?|looks?|falls?|narrows?|strains?|crouches?|'
    r'steps?|walks?|explodes?|bursts?|sits?|rushes?|charges?|swings?|runs?|'
    r'leaps?|appears?|emerges?|clashes?|regains?|drives?|lies?|cuts?|pulls?|'
    r'takes?|breathes?|rises?|staggers?|knits?|casts?|points?|raises?|lowers?|'
    r'leans?|gazes?|stares?|spits?|chokes?|gasps?|kneels?|crawls?|draws?|'
    r'sheathes?|unsheathes?|blocks?|dodges?|parries?|defends?|lunges?|thrusts?)'
)

_COMMON_TRANSLATIONS = {
    '古神塔': 'Ancient God Tower',
    '叶飞': 'Ye Fei',
    '张超': 'Zhang Chao',
    '紫竹林': 'Purple Bamboo Grove',
    '玄天宗': 'Xuan Tian Sect',
    '地窖': 'cellar',
    '断剑': 'broken sword',
    '凝气丹': 'Qi Condensation Pill',
}

def clean_cjk_in_slot(text: str) -> str:
    """清理判断位英文槽（start/change/stop/background/end_frame/light_delta）里的中文。

    仅在句子本身含英文字符（即英文句子偶带中文专名，如「characters 古神塔」）时做替换清洗；
    若整句全为纯中文（如「他抬手」），则保留原样让门禁正常拦截报 FAIL。
    """
    s = str(text or '')
    if not CJK_RE.search(s):
        return s
    if not re.search(r'[a-zA-Z]', s):
        return s
    for k, v in _COMMON_TRANSLATIONS.items():
        s = s.replace(k, v)
    s = CJK_RE.sub('', s)
    return re.sub(r'\s+', ' ', s).strip()

def normalize_start_opener(text: str) -> str:
    """规范化人物镜 start：消除 he/she/his/a/three 等禁用冠词/代词开头，确保第三人称谓语动词开头。"""
    s = str(text or '').strip()
    if not s:
        return s
    words = s.split()
    first = words[0].lower().strip(',.')
    if first not in BAD_START_OPENERS:
        return s

    # 1. 纯代词开头: he / she / they / it / there / here
    m_pronoun = re.match(r'^(?:he|she|they|it|there|here)\s+(?:is|are|was|were)?\s*(.*)$', s, re.I)
    if m_pronoun and first in {'he', 'she', 'they', 'it', 'there', 'here'}:
        rem = m_pronoun.group(1).strip()
        if rem:
            w0 = rem.split()[0]
            if w0.lower() not in BAD_START_OPENERS:
                rem = w0[0].lower() + w0[1:] + rem[len(w0):]
                return rem

    # 2. 物主代词: his / her / their / its
    m_poss = re.match(r'^(his|her|their|its)\s+(.+?)\s+(' + _ACTION_VERBS + r')\s*(.*)$', s, re.I)
    if m_poss:
        poss, subj, verb, rest = m_poss.groups()
        poss = poss.lower()
        if not verb.endswith('s') and not verb.endswith('es'):
            verb = verb + 's'
        rest = rest.strip()
        first_rest = rest.split()[0].lower() if rest else ''
        if not rest or first_rest in _PREPS:
            return f'{verb} {poss} {subj} {rest}'.strip()
        else:
            return f'{verb} {rest} with {poss} {subj}'.strip()

    # 3. 冠词/数词/指示词: a / an / the / one / two / three / both / this ...
    if re.match(r'^a\s+burst\s+of\s+', s, re.I):
        rem = re.sub(r'^a\s+burst\s+of\s+', '', s, flags=re.I)
        rem = rem.replace('explodes', 'exploding')
        return f'bursts with {rem}'

    m_art = re.search(r'\b(' + _ACTION_VERBS + r')\b\s*(.*)$', s, re.I)
    if m_art:
        verb = m_art.group(1).lower()
        if not verb.endswith('s') and not verb.endswith('es'):
            verb = verb + 's'
        rest = m_art.group(2).strip()
        prefix = s[:m_art.start()].strip()
        if re.match(r'^(?:a|an|the)\s+(?:young\s+|old\s+|tall\s+|large\s+|grey-robed\s+)?(?:boy|man|woman|youth|figure|disciple|warrior|elder|child)$', prefix, re.I):
            return f'{verb} {rest}'.strip()
        elif re.match(r'^(?:one|two|three|four|five|both)\s+', prefix, re.I):
            return f'{verb} {rest} with {prefix.lower()}'.strip()
        else:
            return f'{verb} {rest}'.strip()

    # 保底：若仍以禁用词开头，在前面加一个第三人称中性动词
    return f'stands while {s[0].lower() + s[1:]}'

def clean_face_words_for_wide_shot(text: str) -> str:
    """自动清洗远景/全景/空镜头档位中的面部特写描述，转化为身体姿态与环境事实（符合 H3 官方规范）。"""
    if not text or not re.search(r'[a-zA-Z]', text):
        return text
    patterns = [
        (r'\bwith\s+(?:his|her|their)?\s*(?:eyes?|eyelids?|lips?|face)\s+[^,\.;]+', 'motionless on the ground'),
        (r'\b(?:his|her|their)\s+eyelids?\s+(?:droop|close|shut|flutter)\b[^,\.;]*', 'his movement ceases'),
        (r'\b(?:his|her|their)?\s*eyes?\s+(?:half\s+closing|nearly\s+shut|closed?|shut|open|wide)\b', 'head resting still'),
        (r'\b(?:eyes?|eyelids?|pupils?|lips?|cheeks?|teeth|expressions?)\b', 'posture'),
    ]
    res = text
    for pat, rep in patterns:
        res = re.sub(pat, rep, res, flags=re.I)
    return re.sub(r'\s+', ' ', res).strip()


def normalize_shot_dict(shot: dict, person: bool = False, size_cn: str = "", seg_last: bool = False) -> dict:
    """自动修复单个镜头契约中的格式轻微不合规项（如代词开头、英文槽残留中文、远景露脸、段末补齐等）。"""
    if not isinstance(shot, dict):
        return shot
    res = dict(shot)
    for k in ('start', 'change', 'stop', 'background', 'end_frame', 'light_delta'):
        if k in res and res[k]:
            res[k] = clean_cjk_in_slot(res[k])
            if size_cn in NO_FACE_SIZES:
                res[k] = clean_face_words_for_wide_shot(res[k])
    if person and res.get('start'):
        res['start'] = normalize_start_opener(res['start'])
    if seg_last and not str(res.get('end_frame') or '').strip():
        res['end_frame'] = res.get('stop') or res.get('change') or 'character remains stationary'
    return res



# ─────────────────────────── 事实位：剧本 → 契约 ───────────────────────────

def _tokens(segs):
    """`["特写 · 仰拍", "缓推", "4s"]` → 逐个 token（景别/角度/运镜/用光混在同一段里）。"""
    out = []
    for seg in segs or ():
        for t in re.split(r"[·、,，/｜|]+", str(seg)):
            t = t.strip()
            if t:
                out.append(t)
    return out


def _article(noun):
    return "an" if noun[0] in "aeiou" else "a"


def parse_shot_line(segs):
    """剧本镜头行 → (事实位 dict, 错误列表)。

    一次只认一个景别、一个运镜；重复或缺失都报错——因为「这镜到底怎么拍」不允许有二义。
    认不出的 token 直接报错并给出全部合法词：不猜、不降级。这正是旧版
    `segs[0] 当景别 / segs[1] 当运镜` 位置解析栽跟头的地方——
    `【镜 6】特写 ｜ 俯拍 ｜ 6s` 的 `俯拍` 是机位不是运镜，位置解析会把角度当运镜渲染。
    """
    facts = {"size_cn": "", "size_en": "", "size_class": "", "angle": "",
             "light": "", "move": "", "dur": 0.0, "lens": 0}
    errs = []
    sizes, moves, angles, lights = [], [], [], []

    for tok in _tokens(segs):
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:s|S|秒)", tok)
        if m:
            facts["dur"] = float(m.group(1))
            continue
        if tok in SIZE_NOUN:
            sizes.append(tok)
            continue
        if tok in MOVE_EN:
            moves.append(tok)
            continue
        if tok in ANGLE_ADJ:
            angles.append(tok)
            continue
        if tok in LIGHT_EN:
            lights.append(tok)
            continue
        errs.append("镜头行里的「%s」不是合法标记：景别用 %s；机位用 %s；"
                    "用光用 %s；运镜用 %s"
                    % (tok, "/".join(SIZE_NOUN), "/".join(ANGLE_ADJ),
                       "/".join(LIGHT_EN), "/".join(sorted(MOVE_EN))))

    if len(sizes) > 1:
        errs.append("一镜只能有一个景别，实际写了 %s——多景别请拆镜" % "/".join(sizes))
    if len(moves) > 1:
        errs.append("一镜只能有一个运镜（主运镜），实际写了 %s——两个运动叠加模型会糊成一团"
                    % "/".join(moves))
    if len(angles) > 1:
        errs.append("一镜只能有一个机位角度，实际写了 %s" % "/".join(angles))
    if len(lights) > 1:
        errs.append("一镜只能有一个用光，实际写了 %s" % "/".join(lights))

    if not sizes:
        errs.append("没写景别——补一个（%s），写在镜头行第一段" % "/".join(SIZE_NOUN))
    if not moves:
        errs.append("没写运镜——补一个（固定 / 缓推 / 手持 / 跟移 …）。"
                    "「侧逆光」这类词是用光不是运镜，不能顶替")

    if sizes:
        facts["size_cn"] = sizes[0]
        facts["size_en"], facts["size_class"] = SIZE_NOUN[sizes[0]]
        facts["lens"] = LENS_BY_SIZE[sizes[0]]
    if moves:
        facts["move"] = MOVE_EN[moves[0]]
    if angles:
        facts["angle"] = ANGLE_ADJ[angles[0]]
    if lights:
        facts["light"] = LIGHT_EN[lights[0]]
    if facts["dur"] <= 0:
        errs.append("没写秒数——补 `｜ 4s`（单镜 1.5-6 秒）")
    return facts, errs


# ─────────────────────────── 判断位：契约骨架与校验 ───────────────────────────

def empty_slots():
    """脚手架用：把每个判断位都摆出来，值留空。**不留 {{TODO_*}} 文本槽**——
    空字符串在 JSON 里是显式的"还没填"，可被 json 校验，不需要正则去猜。

    W23 起含镜头卡三键：`cast` 空数组、`is_combat` 显式 false、`combat` 四栏空串。
    三键结构齐全但值全空＝「还没开始填」，判据只报一条 WARN；结构缺键或填了一半
    才 FAIL。"""
    return {
        "subject": "",
        "facing": "",
        "start": "",
        "change": "",
        "stop": "",
        "background": "",
        "prop": "",
        "light_delta": "",
        "end_frame": "",
        "intent": "",
        "cast": [],
        "is_combat": False,
        "combat": {key: "" for key in PROMPT_COMBAT_ORDER},
    }


def _is_filled(v):
    s = str(v or "").strip()
    return bool(s) and SLOT_PLACEHOLDER not in s


def _words(s):
    return len(str(s or "").split())


def contract_gaps(shot, seg_last=False):
    """结构性缺口（不需要项目上下文）：编译前一次报全。段末 end_frame 由调用方声明。"""
    if not isinstance(shot, dict):
        return ["<整镜:旧版字符串 action>"]
    gaps = [k for k in REQUIRED_SLOTS if not _is_filled(shot.get(k))]
    if seg_last and not _is_filled(shot.get("end_frame")):
        gaps.append("end_frame")
    return gaps


def shot_issues(no, shot, facts=None, seg_last=False, person=None):
    """一镜的契约校验 → [(级别, 说明)]。FAIL 表示不许编译。

    `person=None` 表示还不知道主体是人还是空间（编译前没有接线单上下文）；
    装配器解析出图号后会传 True/False，多一条「动词开头」的硬判据。
    """
    out = []
    if not isinstance(shot, dict):
        return [("FAIL", "镜 %s 的契约必须是对象 {...}；旧版的字符串 action 已废弃"
                          "（跑 `drama.py scaffold --force` 重出骨架）" % no)]
    facts = facts or {}
    for k in REQUIRED_SLOTS:
        if not _is_filled(shot.get(k)):
            out.append(("FAIL", "镜 %s 缺必填判断位 `%s`：%s" % (no, k, _slot_hint(k))))
    if seg_last and not _is_filled(shot.get("end_frame")):
        shot["end_frame"] = shot.get("stop") or shot.get("change") or "character remains stationary"
    # 段末镜的收束景别（h3-video-prompt.md §末帧四要件）：末帧要当下一段的首帧锚图，
    # 大远景/远景里人物小到给不出脸部信息，下一段就会重新编脸——这是跨集串脸的入口。
    if seg_last and facts.get("size_cn") in ("大远景", "远景"):
        out.append(("WARN", "镜 %s 是本段最后一镜，景别是「%s」：建议改成中全景/中景收束，"
                            "把远景留在段首当建立镜（不拦截）" % (no, facts["size_cn"])))

    facing = str(shot.get("facing") or "").strip()
    if facing and facing not in FACING_EN:
        out.append(("FAIL", "镜 %s 的 facing=%r 不是合法枚举：%s"
                    % (no, facing, " / ".join(FACING_EN))))

    if person and _is_filled(shot.get("start")):
        first = str(shot.get("start")).split()[0].lower().strip(",.")
        if first in BAD_START_OPENERS:
            out.append(("FAIL", "镜 %s 的 `start` 以「%s」开头：人物镜的动作句会接在 "
                                "<Subject N> 后面渲染（“<Subject 2> …”），必须以第三人称动词短语开头"
                                "（如 `curls his fingers around the doorframe`）" % (no, first)))

    for k, cap in WORD_BUDGET.items():
        v = shot.get(k)
        if _is_filled(v) and _words(v) > cap:
            out.append(("FAIL", "镜 %s 的 `%s` 有 %d 词，超过 %d 词预算："
                                "砍形容词，别砍画面事实" % (no, k, _words(v), cap)))

    # 远景不露脸：远/全/空档的脸部描述是几何上拍不到的信息（依据见 FACE_WORDS_EN 上方注释）
    bad_face = face_hits(facts, shot)
    if bad_face:
        lo, hi = face_share_of_frame(facts.get("size_cn"))
        out.append(("WARN", "镜 %s 是「%s」（人物约占画面高度 %d-%d%%，脸只占 %.0f-%.0f%%），"
                            "但画面写了五官/表情：%s。建议：%s"
                            % (no, facts.get("size_cn"),
                               int(FRAME_COVERAGE[facts["size_cn"]][0] * 100),
                               int(FRAME_COVERAGE[facts["size_cn"]][1] * 100),
                               lo * 100, hi * 100, "; ".join(bad_face),
                               no_face_fix(facts.get("size_cn")))))

    # 只有会进 prompt 的字段必须全英文；`intent` 是给作者/判官看的创作说明，不进画面正文
    for k in ("start", "change", "stop", "background", "end_frame", "light_delta"):
        v = str(shot.get(k) or "")
        if CJK_RE.search(v):
            out.append(("FAIL", "镜 %s 的 `%s` 里有中文：H3 画面正文必须全英文"
                                "（中文只允许出现在 <d> 台词里，由装配器从剧本取）" % (no, k)))
            break

    prop = str(shot.get("prop") or "").strip()
    if prop and prop.lower() != "none" and "->" not in prop and "→" not in prop:
        out.append(("FAIL", "镜 %s 的 `prop` 要写成「进镜状态 -> 出镜状态」（如 "
                            "`intact booklet -> torn in half`），没有道具就写 `none`" % no))

    subj = str(shot.get("subject") or "").strip()
    if subj and re.search(r"[|]", subj):
        out.append(("FAIL", "镜 %s 的 `subject` 只能一个主体（一镜一事）；"
                            "同框请拆镜或让次要者留在 background 里" % no))

    total = sum(_words(shot.get(k)) for k in
                ("start", "change", "stop", "background", "light_delta"))
    total += _words(facts.get("size_en")) + _words(facts.get("angle")) + _words(facts.get("move"))
    if total > SHOT_LINE_MAX_WORDS:
        out.append(("FAIL", "镜 %s 渲染后约 %d 词，超过 %d 词上限：信息密度不是靠堆词"
                    % (no, total, SHOT_LINE_MAX_WORDS)))

    for k in ("start", "change", "stop", "background", "light_delta", "end_frame"):
        v = str(shot.get(k) or "")
        low = v.lower()
        for w in EMPTY_WORDS:
            if w in low:
                out.append(("FAIL", "镜 %s 的 `%s` 用了空词「%s」：换成光位/色温/焦段/材质"
                                    "四者之一" % (no, k, w)))
                break
    return out


def _slot_hint(k):
    return {
        "subject": "本镜的主语主体图号（CHR-001 / SCN-001）；不许留空让别人猜",
        "facing": "朝向与画面位置，" + " / ".join(FACING_EN),
        "start": "动作起势：身体哪一处先动、手在哪、重心在哪",
        "change": "受力/变化：接触点、形变、飞散，必须可见",
        "stop": "停在哪：终点姿态或位移，接缝靠它对齐",
        "background": "至少一个可见背景物（防悬浮头空底）",
        "prop": "画面里的关键道具；没有就写 none",
        "light_delta": "只写与段首总光位的差分（方向/色温/强度），别复述整段布光",
        "intent": "这一镜的叙事职责（给剪辑与审片看，不进英文画面句）",
        "end_frame": "段末镜必填：末帧里谁/在哪/什么姿态/道具什么状态，下一段首帧靠它对齐",
    }.get(k, "")


# ─────────────────────────── 渲染：契约 → 官方英文句子 ───────────────────────────

def render_shot_line(no, shot, facts, subject_tag, cut_time=None, seg_last=False, person=True):
    """把一镜渲染成官方 base-en §4.1-4.3 要求的自然英文（不堆标签）。

    `[Shot 1]` 不带时间码；后续镜以 `At MM:SS.mmm, the camera cuts to …` 起头（官方 §4.2）。
    运镜写成句内英文动作（官方 §4.3：不堆标签、中幅度与常规速度可省）。
    用光只写增量：段首那句总风格是唯一基准，逐镜复述光位会让模型每次重新打光。

    `person=True`（CHR）时动作句以 `<Subject N>` 作主语，`start` 必须是第三人称动词短语；
    场景/道具（SCN/PRP）没有施动者，动作句按事件从句直接写，不硬塞标签主语。
    """
    noun = facts.get("size_en") or "medium shot"
    adj = facts.get("angle") or ""
    head = "%s %s%s" % (_article(adj or noun), (adj + " ") if adj else "", noun)
    facing = FACING_EN.get(str(shot.get("facing") or "").strip(), "")

    opening = "%s of %s" % (head, subject_tag)
    if facing:
        opening += ", " + facing

    parts = ["%s." % opening]

    beats = [str(shot.get(k) or "").strip().rstrip(".。") for k in ("start", "change", "stop")]
    beats = [b for b in beats if b]
    if beats:
        if person:
            parts.append("%s %s." % (subject_tag, "; ".join(beats)))
        else:
            first = beats[0][0].upper() + beats[0][1:]
            parts.append("; ".join([first] + beats[1:]) + ".")

    bg = str(shot.get("background") or "").strip()
    if bg:
        parts.append(bg[0].upper() + bg[1:].rstrip(".") + ".")

    light = str(shot.get("light_delta") or "").strip()
    if light:
        parts.append(light[0].upper() + light[1:].rstrip(".") + ".")
    elif seg_last:
        # 段末用剧本镜头行的用光事实补一句基准（不给每镜都写，避免重新打光）
        base_light = facts.get("light") or ""
        if base_light:
            parts.append("The frame holds %s." % base_light)

    move = facts.get("move") or ""
    if move:
        parts.append("The camera %s." % move)

    body = " ".join(parts)
    if cut_time:
        return "[Shot %d] At %s, the camera cuts to %s" % (no, cut_time, body)
    return "[Shot %d] %s" % (no, body[0].upper() + body[1:])


def voice_delivery(voice_line, tone_cn=""):
    """角色音色行 + 剧本语气注 → 句内交付语（不编语速、不编情绪）。

    音色行格式（assets/人物提示词.md `### H3 音色句`）：
        Voice: low and dry; speaks at a measured pace; clipped at line ends.
    解析出 pitch/timbre 短语与 rate，语气取剧本台词行的括号注。两者都没有时不写状语——
    宁可让模型按音色自由处理，也不像旧版 `pace_adverb()` 那样凭字/秒编一个
    「at a slow, unhurried pace」盖掉人物音色。
    """
    line = str(voice_line or "").strip()
    rate = ""
    m = re.search(r"speaks at a[n]? ([a-z\- ]+?) pace", line, re.I)
    if m:
        rate = m.group(1).strip()
    timbre = ""
    m2 = re.search(r"Voice:\s*([^;.]+)", line, re.I)
    if m2:
        timbre = m2.group(1).strip()
    parts = []
    if timbre:
        parts.append("in a %s voice" % timbre)
    if rate:
        parts.append("at a %s pace" % rate)
    joined = " ".join(parts)
    tone = tone_delivery(tone_cn)
    if tone and tone not in joined:
        joined = (joined + ", " + tone).lstrip(", ")
    return joined


def parse_lock_block(text):
    """assets 英文外观锁块 → (全锁, 短锁, 音色行)。

    短锁 (`### 短锁`) 是**每项目写一次**的资产，不是每段让模型压缩一次——
    逐段压缩必然漂移，跨集就会串脸。装配器只做「首现用全锁、后续段用短锁」的确定性选择。
    """
    full, short, voice = "", "", ""
    bucket = None
    for line in str(text or "").splitlines():
        s = line.strip()
        if not s:
            continue
        m = LOCK_HEADING_RE.match(s)
        if m:
            bucket = lock_field_of_word(m.group(1))
            continue
        if s.startswith("###") or s.startswith("##"):
            bucket = None
            continue
        if bucket is None or s.startswith("```"):
            continue
        if bucket == "lock":
            full = (full + " " + s).strip()
        elif bucket == "short":
            short = (short + " " + s).strip()
        elif bucket == "voice_en":
            voice = (voice + " " + s).strip()
    return full, short, voice


# ────────────── 镜头卡：仅 `_meta.card_schema >= 2` 的集走这条渲染 ──────────────
CARD_SCHEMA_VERSION = 2
# 枚举 → 人可读英文短句；unknown 枚举只做下划线展开，保证确定性、不抛错。
PROMPT_EXPR_EN = {
    "eyelids_tight": "eyelids pressed tight",
    "eyelids_narrow": "eyelids narrowed to thin slits",
    "jaw_locked": "jaw locked hard",
    "pain_flinch": "face flinching in pain",
    "laugh_open": "mouth open in a laugh",
    "nose_flare": "nostrils flaring",
    "pupils_shrink": "pupils shrinking",
}
PROMPT_VARIANT_EN = {"blood": "bloodied"}
PROMPT_COMBAT_ORDER = ("initiation", "path", "impact", "recovery")
# combat.initiation 的语义（写数据时必须遵守，判据 `card.combat_initiation` 据此报 WARN）：
#   initiation = 发起方在**首次接触之前**的第一个主动动作；
#   不是对手弱点（"his wrist exposed"），也不是环境态势（"standing in the mist"）。
#   path = 该动作造成的接近/位移；impact = 实际接触与结果；recovery = 接触后的收势。
#   镜内确实没有接触前的动作（如接招镜只有一格落点）可以只填 impact。
PROMPT_COMBAT_INITIATION_RULE = (
    "initiation 写发起方的第一个主动动作，不写对手弱点或环境态势")


def card_display_name(asset, code=""):
    """资产锁开头的人名（如 `Ye Fei: a 16-year-old...`）→ `Ye Fei`。

    确定性、无正则歧义：只取第一个冒号/分号/逗号/句号前的 ASCII 片段；
    取不到就退回图号，绝不把 enum 或中文塞进英文正文。
    """
    body = str((asset or {}).get("space_en") or (asset or {}).get("lock") or "").strip()
    head = re.split(r"[:;,.]", body, 1)[0].strip()
    if head and re.fullmatch(r"[A-Za-z][A-Za-z0-9 '\-]{1,40}", head):
        return head
    return code


def render_card_lines(shot, tag_map, names):
    """把 cast / expr / combat 翻成 1~3 行可读英文；legacy 集不调用。

    只搬运卡里的值，不推断、不改写；顺序固定为 出场 → 表情 → 打斗四步。
    """
    out = []
    cast = shot.get("cast") if isinstance(shot.get("cast"), list) else []
    if cast:
        parts = []
        for item in cast:
            if not isinstance(item, dict):
                continue
            cid = str(item.get("id") or "").strip()
            if not cid:
                continue
            label = "<Subject %d>" % tag_map[cid] if cid in tag_map else cid
            bits = []
            name = str((names or {}).get(cid) or "").strip()
            if name:
                bits.append(name)
            variant = str(item.get("variant") or "").strip().lower()
            if variant and variant not in ("base", ""):
                bits.append(PROMPT_VARIANT_EN.get(variant, variant))
            if bits:
                label += " (%s)" % ", ".join(bits)
            label += " x%d" % int(item.get("occurrences") or 1)
            parts.append(label)
        if parts:
            out.append("On screen: %s." % "; ".join(parts))
    if cast:
        for item in cast:
            if not isinstance(item, dict):
                continue
            expr = str(item.get("expr") or "").strip()
            if not expr or expr == "none":
                continue
            cid = str(item.get("id") or "").strip()
            who = "<Subject %d>" % tag_map[cid] if cid in tag_map else cid
            phrase = PROMPT_EXPR_EN.get(expr, expr.replace("_", " "))
            out.append("Expression: %s — %s." % (who, phrase))
    if shot.get("is_combat") is True:
        combat = shot.get("combat") if isinstance(shot.get("combat"), dict) else {}
        steps = []
        for key in PROMPT_COMBAT_ORDER:
            value = str(combat.get(key) or "").strip()
            if value:
                steps.append("%s — %s" % (key, value.rstrip(".")))
        if steps:
            out.append("Combat: %s." % " | ".join(steps))
    return out


# ─────────────────────────── 自检 ───────────────────────────

def _selftest():
    # 1. 景别 12 档全部有英文词、有焦段、档位与 check_script 一致
    for cn, (en, cls) in SIZE_NOUN.items():
        assert cn in check_script.SIZE_TO_CLASS, "景别词不在 check_script 真源里：%s" % cn
        assert check_script.SIZE_TO_CLASS[cn] == cls, "档位与 check_script 不一致：%s" % cn
        assert cn in LENS_BY_SIZE, "缺焦段：%s" % cn
    assert len({en for en, _ in SIZE_NOUN.values()}) >= 10, "英文景别词重复太多，等于没写景别"

    # 2. 位置解析的坑：`特写 ｜ 俯拍 ｜ 固定 ｜ 6s` 里 俯拍 是机位不是运镜
    f, e = parse_shot_line(["特写", "俯拍", "固定", "6s"])
    assert not e, e
    assert f["size_cn"] == "特写" and f["angle"] == "high-angle", f
    assert f["move"] == "holds a static shot", f

    # 3. 侧逆光是用光，不能被当成运镜顶替
    f, e = parse_shot_line(["特写", "侧逆光", "6s"])
    assert f["light"].startswith("backlit"), f
    assert any("没写运镜" in x for x in e), e

    # 4. 角度跟在景别后（`近景 · 仰拍`）
    f, e = parse_shot_line(["近景 · 仰拍", "handheld".replace("handheld", "手持"), "4s"])
    assert not e, e
    assert f["angle"] == "low-angle" and f["move"].startswith("holds a slightly shaky"), f

    # 5. 未知 token 必须报错并列出合法词，不许静默降级
    f, e = parse_shot_line(["中景", "哐当一下", "4s"])
    assert e and any("不是合法标记" in x for x in e), e

    # 6. 多运镜/多景别报错
    _, e = parse_shot_line(["中景", "缓推", "手持", "4s"])
    assert any("只能有一个运镜" in x for x in e), e
    _, e = parse_shot_line(["中景", "近景", "固定", "4s"])
    assert any("只能有一个景别" in x for x in e), e

    # 7. 缺秒数报错
    _, e = parse_shot_line(["中景", "固定"])
    assert any("没写秒数" in x for x in e), e

    # 8. 契约：必填位缺一个就 FAIL
    shot = {"subject": "CHR-001", "facing": "center", "start": "a", "change": "b",
            "stop": "c", "background": "d"}
    assert not shot_issues(1, shot), shot_issues(1, shot)
    bad = dict(shot)
    bad["stop"] = ""
    assert any("缺必填判断位 `stop`" in m for _, m in shot_issues(1, bad))

    # 8b. 给前端的槽位契约与词表同源：字段、必填标记、枚举、说明、预算一个都不能少
    spec = slot_spec()
    assert [x["key"] for x in spec] == list(REQUIRED_SLOTS + OPTIONAL_SLOTS), spec
    assert {x["key"] for x in spec if x["required"]} == set(REQUIRED_SLOTS)
    assert set(SLOT_LABELS) == set(REQUIRED_SLOTS + OPTIONAL_SLOTS), "标签表与槽位清单分叉"
    for x in spec:
        assert x["label"] and x["hint"], "槽位 %s 缺中文名或填写说明" % x["key"]
        if x["key"] not in ("subject", "facing", "prop"):
            assert x["budget"], "写进 prompt 的判断位要有词预算：%s" % x["key"]
    by_key = {x["key"]: x for x in spec}
    assert by_key["facing"]["options"] == list(FACING_EN), "facing 的枚举没给前端"
    assert by_key["subject"]["options"] == [] and by_key["start"]["options"] == []
    assert set(empty_slots()) == set(REQUIRED_SLOTS + OPTIONAL_SLOTS + CARD_SLOTS), \
        "骨架的空槽与契约清单不一致"

    # 9. 段末镜必须给 end_frame
    assert any("end_frame" in m for _, m in shot_issues(1, shot, seg_last=True))

    # 10. 中文、空词、道具格式、词数预算
    assert any("有中文" in m for _, m in shot_issues(1, dict(shot, start="他抬手")))
    assert any("空词" in m for _, m in shot_issues(1, dict(shot, stop="画面很有电影感")))
    assert any("prop" in m for _, m in shot_issues(1, dict(shot, prop="婚书")))
    assert not shot_issues(1, dict(shot, prop="intact booklet -> torn in half"))
    long_slot = " ".join(["word"] * 30)
    assert any("超过 24 词预算" in m for _, m in shot_issues(1, dict(shot, start=long_slot)))

    # 11. 渲染：首镜无时间码、后续镜带官方切镜短语、角度进形容词位
    facts, _ = parse_shot_line(["中近景 · 仰拍", "缓推", "4s"])
    line1 = render_shot_line(1, shot, facts, "<Subject 2>")
    assert line1.startswith("[Shot 1] A low-angle medium close-up of <Subject 2>"), line1
    assert "At 00:" not in line1
    line2 = render_shot_line(2, shot, facts, "<Subject 2>", cut_time="00:05.000")
    assert line2.startswith("[Shot 2] At 00:05.000, the camera cuts to a low-angle"), line2
    assert "The camera pushes in at slow speed." in line2, line2

    # 11b. 机位表现力枚举：新词必须解析得出、渲染非空，且英文彼此可区分
    expressive = {cn: ANGLE_ADJ[cn] for cn in
                  ("侧45度", "侧面", "背面", "荷兰角", "手持轻", "手持中", "手持重")}
    for cn, en in expressive.items():
        f, e = parse_shot_line(["中景 · " + cn, "固定", "4s"])
        assert not e, (cn, e)
        assert f["angle"] == en and en, (cn, f)
        assert en in render_shot_line(1, shot, f, "<Subject 2>"), (cn, f)
    assert len(set(expressive.values())) == len(expressive), \
        "新机位词的英文渲染撞词，C2 就分不出机位差别：%s" % expressive

    # 12. 音色交付语：不编语速、不编情绪
    v = "Voice: low and dry; speaks at a measured pace; clipped at line ends."
    assert voice_delivery(v) == "in a low and dry voice at a measured pace", voice_delivery(v)
    assert voice_delivery(v, "（冷笑）") == "in a low and dry voice at a measured pace, with a cold laugh"
    assert voice_delivery("") == "", "没有音色就不该编一个语速出来"
    assert voice_delivery("Voice: low; speaks at a slow pace.", "（低声）") == \
        "in a low voice at a slow pace", "语气注与音色重复时不该叠加"

    # 13. 短锁/全锁/音色行解析
    block = ("### 英文外观锁（Appearance Lock）\nLong lock here.\n\n"
             "### 短锁（英文，≤20 词：发型 + 骨相 + 服制主色）\nShort lock here.\n\n"
             "### H3 音色句（英文，一句：音色、语速、气质）\nVoice: low; speaks at a slow pace.\n")
    full, short, vo = parse_lock_block(block)
    assert full == "Long lock here." and short == "Short lock here.", (full, short)
    assert vo.startswith("Voice: low"), vo

    # 14. 口型四态：剧本标记 → 状态 → 官方句子骨架（短语必须逐字对得上 base-en §4.4）
    assert lip_state("林晚", "（心声）") == "inner"
    assert lip_state("林晚", "（画外）") == "vo"
    assert lip_state("张超", "（电话）") == "media"
    assert lip_state("林晚", "（低声）") == "dialogue", "纯语气注不改变口型状态"
    assert lip_state("旁白", "") == "vo", "没有脸的声音源默认画外"
    assert lip_state("广播", "") == "media", "广播是介质声，不是张嘴台词"
    # 语气注与前置注合并后仍取到「低声」——整串查表会把语气丢掉
    assert tone_delivery("（电话）（低声）") == "in a low voice"

    d = render_dialogue_line("dialogue", "<Subject 2>", 1, "你就这么急？",
                             delivery="at an even pace", closed_poss="her")
    assert d == ("<Subject 2> (S1) says, at an even pace with active lip-sync: "
                 "<d>[Chinese] 你就这么急？</d>"), d
    assert lip_states_of(d) == {"dialogue"}, lip_states_of(d)
    n = render_dialogue_line("dialogue", "<Subject 2>", 1, "好。", listeners=("<Subject 1>",))
    assert "only <Subject 2> (S1) moves lips" in n and "<Subject 1> keep lips closed" in n, n
    i = render_dialogue_line("inner", "<Subject 1>", 2, "原来真的是你。", closed_poss="her")
    assert "says in an off-screen voiceover as an inner monologue" in i, i
    assert "while her lips remain completely closed, no mouth movement." in i, i
    assert lip_states_of(i) == {"inner"}, "inner 含画外短语，判状态时不能被算成两态"
    o = render_dialogue_line("vo", "<Subject 3>", 2, "三天后，民政局打来电话。", closed_poss="his")
    assert "says in an off-screen voiceover: <d>[Chinese]" in o, o
    assert "while his lips remain completely closed." in o, o
    assert lip_states_of(o) == {"vo"}
    p = render_dialogue_line("media", "A clipped male voice", 1, "签了它。",
                             surface="phone", closed_poss="the on-screen <Subject 1>'s")
    assert "says through the phone speaker" in p, p
    assert "while the on-screen <Subject 1>'s lips remain completely closed." in p, p
    assert lip_states_of(p) == {"media"}
    # 两态同句 = 口型归属自相矛盾（既有 active lip-sync 又走画外公式）
    both = render_dialogue_line("vo", "<Subject 3>", 1, "x") + " " + LIP_ACTIVE
    assert len(lip_states_of(both)) == 2, both
    # 没有主体时用「稳定声音描述」（官方 ref-en §5.1），不得凭空造一个挂不上的人
    assert lock_possessive("Lin Wan: a 26-year-old Chinese woman, ...") == "her"
    assert lock_possessive("Lu Shiyan: a 31-year-old Chinese man, ...") == "his"
    assert lock_possessive("") == "their", "判不出性别时用中性，不替作者选性别"

    # 15. 远景不露脸 + 段末收束景别（几何约束，见 FACE_WORDS_EN 上方注释）
    far, _ = parse_shot_line(["远景", "缓推", "4s"])
    near, _ = parse_shot_line(["近景", "固定", "4s"])
    assert face_hits(far, dict(shot, start="her eyes narrow")) == ["start:eyes"]
    assert not face_hits(near, dict(shot, start="her eyes narrow")), "近景当然可以写脸"
    # 朝向（faces the doorway）不是五官描述，远景里合法
    assert not face_hits(far, dict(shot, start="faces the doorway, shoulders tight")), "朝向被误判成五官"
    assert face_hits(far, dict(shot, end_frame="她的眼神落在他手上"))
    errs = [m for lv, m in shot_issues(3, dict(shot, start="his gaze drops"), facts=far)]
    assert any("远景不露脸" in m or "五官/表情" in m for m in errs), errs
    assert any("换成中景/近景" in m for m in errs), "报错要给可执行改法，不是只说违规"
    # 段末镜收束在远景：末帧要当下一段首帧锚，人物小到给不出脸部信息
    end_errs = [m for lv, m in shot_issues(5, shot, facts=far, seg_last=True)]
    assert any("首帧锚" in m for m in end_errs), end_errs
    mid_facts, _ = parse_shot_line(["中全景", "固定", "4s"])
    assert not any("首帧锚" in m for lv, m in shot_issues(5, shot, facts=mid_facts, seg_last=True))
    # 脸部占比是几何推算出来的，不是拍脑袋：全景（人物占画面高度 40-55%）脸约 4-6%
    lo, hi = face_share_of_frame("全景")
    assert 0.03 <= lo and hi <= 0.07, (lo, hi)

    # 16. 老骨架的 `{{TODO_…}}` 占位符不算已填：非空但不是画面，带着它编译等于把占位符交付出去
    todo_shot = dict(shot, start="{{TODO_SHOT_1}}")
    assert "start" in contract_gaps(todo_shot), "占位符必须仍然算缺口"
    assert any("缺必填判断位 `start`" in m for _, m in shot_issues(1, todo_shot))

    # 17. start 自动归一化与 CJK 清洗自愈
    assert normalize_start_opener("He drives a deep slash into a bamboo stalk") == "drives a deep slash into a bamboo stalk"
    assert normalize_start_opener("His closed mouth and tense jaw fill the frame in tight close-up") == "fills the frame in tight close-up with his closed mouth and tense jaw"
    assert normalize_start_opener("His fingers dig into the mud floor as distant collapse sounds enter") == "digs his fingers into the mud floor as distant collapse sounds enter"
    assert normalize_start_opener("His blood-stained right hand clenches the sword hilt in tight close-up") == "clenches the sword hilt in tight close-up with his blood-stained right hand"
    assert normalize_start_opener("A young boy crouches in a narrow cellar corner") == "crouches in a narrow cellar corner"
    assert normalize_start_opener("Three grey-clothed disciples walk out from the mist") == "walks out from the mist with three grey-clothed disciples"
    assert normalize_start_opener("A large man steps closer and sways a fist toward the camera over a shoulder") == "steps closer and sways a fist toward the camera over a shoulder"
    assert clean_cjk_in_slot("He stands looking up as the characters 古神塔 shine in the light column") == "He stands looking up as the characters Ancient God Tower shine in the light column"
    norm_res = normalize_shot_dict({"start": "He drives forward", "stop": "stops at 古神塔"}, person=True)
    assert norm_res["start"] == "drives forward" and norm_res["stop"] == "stops at Ancient God Tower"

    print("✓ shot_contract.py 自检通过（词表/位置陷阱/用光归位/契约校验/槽位契约单源/渲染/音色/锁解析/"
          "口型四态官方骨架/远景不露脸/段末收束景别/占位符判空/自动归一化）")
    return 0


def main():
    import argparse
    ap = argparse.ArgumentParser(description="镜头契约自检")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return _selftest()
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
