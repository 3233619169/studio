#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""drama_format.py — 剧本格式标记的唯一一份定义（纯标准库，无副作用）

为什么要有这个文件：`CH_RE` / `DIALOGUE_RE` / `TIME_WORDS` / `VOICE_ONLY` / `norm_name`
原先在五个脚本里各抄一份，抄的过程已经出过事——`check_delivery.py` 的 `TIME_WORDS`
少了「闪回」，同一个场景行在保真门和交付门里切出来的地点不一样；`norm_name`
一份剥全角冒号一份不剥。剧本格式是 docs/production-rules.md 向用户承诺的契约，契约只该有一处定义。

**不收进来了的**：`SCENE_RE` / `ACTION_RE` / `SHOT_RE` 等按脚本报错需求各留本地——
它们的捕获组个数与「空内容算不算命中」是有意不同的，强行统一会让某个门突然开始
把 `【场景】`（空地点）当合法场景。改动词表时同步 `references/script-format.md`，
pytest 契约测试 会拿这张契约与文档对账。

用法（六个脚本都在 scripts/ 下运行，同目录直接 import）：
    from drama_format import CH_RE, DIALOGUE_RE, TIME_WORDS, VOICE_ONLY, norm_name
    from drama_format import lip_state, dialogue_markers   # 台词行 → 口型状态（确定性）
    from drama_format import SLOT_RE          # 骨架待填槽（build_h3/check_h3、ledger fill/check_fidelity）
"""
# no-self-test：库文件，本文件没有独立自检；判据由 check_script/check_h3 --self-test（格式契约单源）
# 与 build_assets --self-test（entity_core / is_state_variant）、shot_contract --self-test（口型四态派生）覆盖。
# 资产锁栏那几张表（LOCK_* / CODE_KIND_PREFIXES）由 `prompt_rules --self-test` 逐条核对：
# 它拿「写盘的标题」反查「读回来的字段名」，两张表一分叉就判红。

import os
import re

from studio_core import fsio

# ─── 路径与读取：唯一定义处 ───
# 为什么落在这个文件：`gate_engine` 顶层 import 了 build_h3 / check_delivery / check_script，
# 所以那三个模块**不能**反向 import core（会成环，只能像 check_delivery:920 那样在函数里
# 延迟 import）。本文件只依赖标准库，是没有回边的叶子，放这里双方都能拿，不必各抄一份。
# 曾经 build_h3.read 是 gate_engine.read 的逐字副本、prompt_path 有两份写法不同的拷贝——
# 抄出来的副本不会一起改，改一处另一处就成了静默的另一种口径。

def read(path):
    """读文本（失败返回空串）。实现在 `fsio.read_text`：universal newlines 会把 `\\r\\n`
    归一成 `\\n`，哈希与内容判断因此对换行符免疫（见 gate_engine.hash_text_file）。"""
    return fsio.read_text(path)


def prompt_path(project, chapter):
    """→ `<项目>/prompts/ch-NNN.md`。章号统一转 int：`%03d` 与 f-string 两种写法结果必须一致。"""
    return os.path.join(project, "prompts", "ch-%03d.md" % int(chapter))


# 章标题：`## 第 3 章 · 雨夜夺钥`。num=章号，title=章标题（可能为空）。
CH_RE = re.compile(r"^##\s*第\s*(?P<num>\d{1,4})\s*章\s*[·\.、:：\-]?\s*(?P<title>.*)$")

# 台词行：`林晚（低声）：内容`。说话人 ≤12 字，语气括号注 ≤12 字且可不写。
# 用**命名组**而不是编号组：这几个脚本从前各抄一份、编号错位正是当时最静默的一类 bug
# （少抄一个括号组，「台词」就变成括号里的「（低声）」，门还是绿的）。
# 括号组写成「外层捕获 + 内层非捕获」：不写语气注时也捕获空串而不是 None，
# 导出脚本可以直接拼进 f-string，不会印出 None。
# `pre` 组治 `script-format.md:133` 自己举的例子 `（电话）张超：……`——介质声的标记写在
# 名字**前面**，旧正则第一个字符要求汉字/字母，这类台词行整条匹配不上，装配器就看不见
# 「这是电话里的声音」，把它当开口台词渲染成张嘴口型（`（画外）` 同理写在前面时）。
DIALOGUE_RE = re.compile(
    r"^(?P<pre>[（(](?:画外|画外音|心声|内心|独白|电话|广播|录音)[）)])?\s*"
    r"(?P<speaker>[\u4e00-\u9fa5A-Za-z][\u4e00-\u9fa5A-Za-z0-9·]{0,11})"
    r"(?P<tone>(?:[（(][^）)]{0,12}[）)])?)"
    r"\s*[：:]\s*(?P<line>.+)$"
)

# 场景行时间/内外标记：只用来从地点串里剔除，本身不是地点。
# 「内/外」是摄影棚标记，「闪回/雨夜/雪夜」是时间与氛围标记，都不是文件名的一部分。
TIME_WORDS = {"日", "夜", "清晨", "早晨", "上午", "中午", "下午", "黄昏", "傍晚", "晚上",
              "白天", "凌晨", "黎明", "破晓", "正午", "午后", "深夜", "子夜", "雨夜", "雪夜",
              "内", "外", "闪回"}

# 不出角色卡的声音来源：旁白/群声/设备音这类没有脸，人物表与分镜都不该要求它们有卡。
VOICE_ONLY = {"旁白", "画外音", "众人", "路人", "群演", "广播", "电话", "系统", "字幕", "提示", "全体"}

# ─────────────── 口型状态（台词层唯一派生处） ───────────────
# 剧本只有三种中文标记（`references/script-format.md` §画外音、心声、电话声）：
# 「（画外）」「（心声）」「（电话）」，不写 OS / VO 英文缩写。
# 状态在**这里**确定性派生、由 `shot_contract.render_dialogue_line()` 渲染成官方英文句：
# 口型态一旦交给模型逐段判断，就会出现「心声写成张嘴台词」——同一章里同一句台词，
# 上一段闭嘴、下一段张嘴，观众看到的就是串音。渲染侧的英文短语真源在 shot_contract。
LIP_STATES = ("dialogue", "inner", "vo", "media")
LIP_MARKER = (
    ("心声", "inner"), ("内心", "inner"), ("独白", "inner"),
    ("画外音", "vo"), ("画外", "vo"),
    ("电话", "media"), ("广播", "media"), ("录音", "media"),
)
# 介质声在 H3 里的可数表面（`check_h3.PHONE_RE` 认 phone/telephone/radio 三种写法）
MEDIA_SURFACE = {"电话": "phone", "广播": "radio", "录音": "radio"}


def dialogue_markers(m):
    """DIALOGUE_RE 的 match → 该行的标记串（前置注 + 语气注），口型与语气共用。
    """
    return " ".join(x.strip() for x in (m.group("pre"), m.group("tone")) if x and x.strip())


def lip_state(speaker, markers=""):
    """台词行 → 口型状态（`dialogue` / `inner` / `vo` / `media`），不询问模型。

    优先级：显式中文标记 > 说话人本身是「不出卡的声音源」。
    `（低声）` 这类纯语气注不改变状态——它只描述怎么念，嘴动不动由这里的四个状态决定。
    支持在 markers 或 speaker 前缀中检测口型注（如「（心声）叶飞」）。
    """
    text = str(markers or "") + " " + str(speaker or "")
    for word, state in LIP_MARKER:
        if word in text:
            return state
    sp = norm_name(speaker)
    if sp in VOICE_ONLY:
        return "media" if sp in MEDIA_SURFACE else "vo"
    return "dialogue"


def media_surface(markers=""):
    """介质声的英文表面词（`through the phone speaker` / `through the radio speaker`）。"""
    for word, surface in MEDIA_SURFACE.items():
        if word in str(markers or ""):
            return surface
    return "phone"


def needs_card(speaker, state):
    """这个说话人要一张角色卡吗？只有「可能露脸」的台词才算——判据只在这里写一次。

    `state` 是 `lip_state` 的结果（不要在这里再派生一次，解析处已经算过）。
    `dialogue` 要张嘴、`inner` 的闭嘴证据也写在说话人自己脸上，两者都必须有脸有卡；
    `vo`/`media` 只在画外发声，官方走「稳定声音描述 + (Sx)」，没有脸也成立。
    消费方共用它：`check_script`（未建卡的说话人）、`build_assets`（要不要发图号）。
    以前各自判：于是资产侧给门外喊话的更夫发了 CHR 号、要他补英文外观锁，
    还白占本段一个 ≤9 的图槽，把真正在画的角色挤出去。
    """
    return state in ("dialogue", "inner") and norm_name(speaker) not in VOICE_ONLY


# 骨架的待填槽：`build_h3.py`（镜头提示词）与 `ledger.py fill`（保真证据表）写，
# 模型用 Edit 就地填，`check_h3.py` / `check_fidelity.py` 拿它判 FAIL。
# **只用 ASCII**：中文与【】会撞上 check_h3 的「正文应全英文」和「方括号标记泄漏」。
# 定义收在这里而不是四份脚本各写一份：槽的名字一旦分叉，装配器写的门就不认。
SLOT_RE = re.compile(r"\{\{TODO_[A-Za-z0-9_\-]*\}\}")


def norm_name(s):
    """地点/人名归一：去括号注解、去空白、剥分隔与标点。

    `str(s or "")` 是故意的——台账与保真清单是手写的 JSON，脏值要能比对下去，
    不能因为某条 speaker 是 None 就抛栈把整道门带崩。
    """
    s = re.sub(r"[（(].*?[)）]", "", str(s or ""))
    return re.sub(r"\s", "", s).strip("·、，,。：:")


# ─────────────── 资产卡锁栏：小标题与字段名的唯一口径 ───────────────
# 收在这里的原因和 SLOT_RE 一样，而且更贵：`### 英文外观锁 / ### 短锁 / ### H3 音色句…`
# 原来在 `build_h3.LOCK_BODY`、`shot_contract.parse_lock_block`、`server.parse_all_asset_prompts`
# 各写一份正则、各写一份「标题→字段」映射。场景本来只有「空间句」，但按角色写的那几张表
# 会把任何 H3 句子一律塞进 `appearance_lock`（旧 :733 就是）——前端在「外观锁」栏里编辑场景的
# 空间句，写盘时又落到别的标题下，机检两边各查各的，门还是全绿。
# canonical 标题文本在 `prompt_rules.ASSET_LOCK_FIELDS`（那边管「模型该返回什么、该落哪个标题」），
# 这里只管「读回来时归到哪个字段」；两边的一致性由 `prompt_rules --self-test` 逐条核对。
LOCK_WORDS = ("英文外观锁", "短锁", "音色句", "空间句", "形制句")
LOCK_FIELD_OF_WORD = {"英文外观锁": "lock", "短锁": "short",
                      "音色句": "voice_en", "空间句": "space_en", "形制句": "space_en"}
# 解析器会写进的那几个字段名（顺序稳定，决定「这块资产有没有这一栏」的查法）
LOCK_FIELDS = tuple(dict.fromkeys(LOCK_FIELD_OF_WORD[w] for w in LOCK_WORDS))
# 写盘时的完整标题文本（`### ` 后面那串）。谁生成资产卡都从这里取，别再手打括号：
# 标题一字之差，`prompt_rules` 生成的栏和 `gate_engine.preflight` 查的栏就查不到对方。
LOCK_HEADING_TEXT = {
    "英文外观锁": "英文外观锁（Appearance Lock）",
    "短锁": "短锁",
    "音色句": "H3 音色句（英文，一句：音色、语速、气质）",
    "空间句": "H3 空间句（英文，一句：空间结构与固定物件）",
    "形制句": "H3 形制句（英文，一句：形制与材质）",
}
# 「每项目只填一次」的英文锚点：音色句/空间句/形制句（锁类不算锚点）
ANCHOR_WORDS = tuple(w for w in LOCK_WORDS if w not in ("英文外观锁", "短锁"))
# `### 英文外观锁（Appearance Lock）`、`### H3 音色句（英文，一句：…）`：
# H3 前缀按历史写法可省，括号里的说明不进字段名，但 **匹配到行尾**——
# 消费方拿 `m.end()` 当正文起点，截在关键词后面就把「（Appearance Lock）」读成了正文。
LOCK_HEADING_RE = re.compile(
    r"(?m)^#{3}\s*(?:H3\s*)?(" + "|".join(LOCK_WORDS) + r")[^\n]*")


def lock_field_of_word(word):
    """小标题关键词 → 解析字段名；认不出就抛错，别静默把一栏读丢。"""
    if word not in LOCK_FIELD_OF_WORD:
        raise ValueError("未知锁栏标题：%r（只支持 %s）" % (word, "/".join(LOCK_WORDS)))
    return LOCK_FIELD_OF_WORD[word]


def lock_heading_field(line):
    """锁栏标题行 → 解析字段名；不是锁栏返回 ""。"""
    m = LOCK_HEADING_RE.match(str(line or "").strip())
    return lock_field_of_word(m.group(1)) if m else ""


# ─────────────── 图号前缀 → 资产类别 ───────────────
# `PRP` 是本仓库唯一实际在用的道具前缀（`ledger.py:463`、金样例 `PRP-001`）。
# 旧版 `server.asset_kind_from_code` 只认 `PROP-`，于是每个道具都落进「未知类别」：
# 既拿不到 1:1 的默认画幅，`gate_engine.preflight` 又按「不是 CHR 就当场景」给它要「H3 空间句」，
# 而装配器 `build_h3` 补的是形制句——两边永远对不上，门查的栏和实际填的栏不是同一栏。
# `GRP` 是群像卡（家丁/弟子/侍卫队）：锁「这群人长得一样」，与角色同属人物类，
# 但形态是 3 格横拼群像板而不是四格板（`references/props-and-crowd.md` §二）。
# 排在 `CHR` 之后与 `asset_list.KIND_ORDER` 一致（character 0 / group 1 / scene 2 / prop 3）。
CODE_KIND_PREFIXES = (("CHR", "character"), ("GRP", "group"), ("SCN", "scene"),
                      ("PRP", "prop"), ("PROP", "prop"), ("VOICE", "voice"))


def image_kind_from_code(code):
    """图号 → 出图类别（character/scene/prop/voice）；认不出返回 ""（由调用方决定默认画幅）。"""
    c = str(code or "").strip().upper()
    for prefix, kind in CODE_KIND_PREFIXES:
        if c.startswith(prefix):
            return kind
    return ""


def lock_kind_from_code(code):
    """图号 → 该查哪一栏英文锁。音色卡的声音写在人物块里，所以和 `build_h3` 一样按人物算。"""
    kind = image_kind_from_code(code)
    return kind if kind in ("scene", "prop") else "character"


# ─────────────── 资产卡：文件 ↔ 类别 ↔ `## 角色：X` 标题 ───────────────
# 这三件事原来在 `server.parse_all_asset_prompts`、`build_h3.LOCK_HEADING`、
# `check_assets_lock.NAME_H2`、`check_delivery.SEC_RE` 各写一份。`server` 那份还写错——
# 它按 `PROP-` 找道具，而仓库里道具图号统一是 `PRP-`（`ledger.py:463`、金样例 `PRP-001`），
# 于是道具的名称→图号映射建不起来，前端按图号查提示词永远查不到，道具也拿不到 1:1 默认画幅。
# 顺序与 `asset_list.KIND_ORDER` 一致：character 0 / group 1 / scene 2 / prop 3。
# 群像卡单独一个文件（标题 `## 群像：`）：混进人物提示词会被 `build_h3` 当角色主体挂上，
# 但**标题词必须在这里登记**，否则 `ASSET_BLOCK_RE`/`ASSET_BLOCK_STOP` 认不出这个块（门与写盘两边都漏）。
ASSET_FILE_KIND = {"人物提示词.md": "character", "群像提示词.md": "group",
                   "场景提示词.md": "scene", "道具提示词.md": "prop"}
ASSET_KIND_CN = {"character": "角色", "group": "群像", "scene": "场景", "prop": "道具"}
ASSET_FILE_FOR_KIND = {v: k for k, v in ASSET_FILE_KIND.items()}   # 类别 → 资产卡文件
ASSET_BLOCK_RE = re.compile(
    r"(?m)^##\s*(?:%s)\s*[：:]\s*(.+?)\s*$" % "|".join(ASSET_KIND_CN.values()))
# 块边界的前瞻（写盘时「本资产小节到哪为止」用它，别再拼一遍标题词）
ASSET_BLOCK_STOP = r"(?=^##\s+(?:%s)[：:]|\Z)" % "|".join(ASSET_KIND_CN.values())


def asset_block_head(kind, name):
    """→ `## 场景：祠堂`（写盘用的小节标题）。"""
    return "## %s：%s" % (ASSET_KIND_CN.get(kind, "角色"), str(name or "").strip())


# ─────────────── 实体身份（归名核心 / 状态变体）——唯一一份定义 ───────────────
# 三个消费方共用同一把尺：`build_assets.py` 发图号前先按核心名认人、
# `check_delivery.py` 对账「同一个人占了两个图号」、`build_h3.py` 解析接线单别名。
# 收在这里而不是各脚本一份：`references/asset-state-ledger.md` §二 写死
# 「同编号派生，不新建 CHR-YYY」，算法一旦分叉就变成「装配认得、门认不出」。

DERIVED_WORDS = ("四格板", "母图", "母版", "定妆照", "定妆", "三视图", "设定图",
                 "立绘", "参考图", "概念图", "图")
# 状态词表 = asset-state-ledger §一（场景）+ §二（人物）的触发清单，只收「结构级变化」。
# 不收换装（§三：换装是独立 Outfit 图号，`-S` 不许混用），也不收一闪而过的状态（走文字锁）。
STATE_WORDS = ("重伤", "昏迷", "毁容", "醉酒", "黑化", "怪物化", "老年", "幼年",
               "火后", "废墟", "水淹", "塌方", "残破", "染血", "受伤", "中毒",
               "失明", "断臂", "破损", "烧毁")


def _strip_derived(n):
    """剥掉尾部的派生图词：`叶飞 母图`/`紫竹林母版` → `叶飞`/`紫竹林`。留一个词都不剩时原样返回。"""
    for w in DERIVED_WORDS:
        if n.endswith(w) and len(n) > len(w):
            return n[:-len(w)]
    return n


def entity_core(name):
    """台账名称列 / 资产块标题 / 剧本说话人 → 归名核心。

    `叶飞·重伤昏迷`、`叶飞 四格板 + 母图`、`叶飞（少年）` 全都回到 `叶飞`。
    状态后缀与派生图词不是第二个人：少了这一步，「叶飞·重伤」会被当成新人另发一个
    CHR 号，同一张脸从此有两套外观锁，跨章必串脸。
    """
    n = norm_name(name)
    if not n:
        return ""
    parts = [p for p in re.split(r"[·/|＋+、，,\s]+", _strip_derived(n)) if p]
    if not parts:
        return n
    for p in parts:
        if not any(w in p for w in STATE_WORDS):
            return _strip_derived(p)
    return _strip_derived(parts[0])


def is_state_variant(name):
    """这串名字是不是「基态名 + 状态词」——是就该登记成 `CHR-XXX-S1` 派生行，不是新发一个基态号。"""
    n = norm_name(name)
    core = entity_core(n)
    return bool(core) and core != n and any(w in n for w in STATE_WORDS)

