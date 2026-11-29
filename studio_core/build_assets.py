#!/usr/bin/env python3
"""build_assets.py — 资产占位骨架的内存模板与实体身份判据（legacy CLI）。

为什么身份判据要在这里：装配器每次处理镜头都可能遇到同一角色的不同写法，
判错一次的代价是同一张脸有两套外观锁，跨章必串脸。所以名字判据只有三种出口：
① 认得出（精确/别名/核心名命中）→ 视为已登记；
② 认不准（像两个以上图号）→ 出声让人判定；
③ 没登记过 → 出声提示去资产清单补登记。
自动并号/自动发号都是不许存在的第四种出口：模型看不见就没人纠错。

生产链路（提示词补全、编译、预检）不再读写 `04-素材接线单.md` 与
`assets/*提示词.md`：接线单由资产清单渲染，提示词真源是 `asset_store` 的 registry +
`asset_render` 投影。本模块只保留内存里的骨架模板（`_stub_*`，供 `asset_prompt`
填槽渲染，不写盘）与只读的「未登记名字」检测。
"""

import os
import re
import tempfile


from studio_core import prompt_grammar # noqa: E402  状态版派生句的唯一写法（原来这里在承诺「同 seed」）

# 剧本/分镜里显式声明群像的唯一写法：`【群像】宋府家丁`（名字里不要带人数与动作）。
GROUP_MARKER_RE = re.compile(r"【\s*(?:群像|人群)\s*】\s*([^|\n]+)")


def _stub_char(code, name, delta=False, pending=False):
    """人物卡骨架。外观 10 项只给占位待填槽，不硬编码任何「通用脸」。

    为什么外观必须占位：骨架不知道角色长相；旧版在这里硬编码一套通用外观
    10 项与 K01/P01 原文依据，填槽链路把它当「已定稿」照抄，两个角色就克隆成
    一张脸（A9 唯一性门的根治对象）。占位块仍带 `{{TODO_}}` 槽——
    `check_assets_lock.is_placeholder_block` 按**内容**识别占位块并跳过结构
    检查（占位块只是填槽输入，不是「已经填好的真条目」）。

    ``pending=True``（接线单补块用）时标题带「（待填）」。仓库既有写法已支持
    带注块名（`## 角色：林晚（主角）`）。
    """
    title = f"{name}（待填）" if pending else name
    if delta:
        base = code.split("-S")[0]
        head = f"\n## 角色：{title}\n\n### 英文外观锁（Appearance Lock）\n{{{{TODO_APPEARANCE_{code}}}}}\n"
        return (head +
                "\n> 状态版（asset-state-ledger §二）：" + prompt_grammar.derive_clause(base, "character") + "；"
                "脸锁段逐字复用 " + base + "，这里只写变化项（伤、姿态、可动度）。\n\n")

    # pending=True 仍给完整骨架：`asset_prompt.fill_prompts` 要能直接填
    # 四格板/母图/外观锁。只给两行短头会让填槽模型因「缺静态小节」整条失败。
    return f"""
## 角色：{title}

> 图号 {code} ｜ 分级 B ｜ 画风：同 `03-画风锁.md` STYLE 块
> 原文依据：无原文描写，按角色身份/年龄/剧本行为推导（占位待填槽，不预设外观）

### 锚定三件套 + 发型锚

年龄锚：待填（有原著岁数照抄，缺省按身份年龄段给出正整数估值）
性别锚：待定（面部线条清晰）
体型锚：修长挺拔，约 175cm
发型锚：黑色束发，发丝轮廓清晰

### 反漂移清单（每章对照，逐字核）

绝不动：发色（黑）；脸型骨相；标志性特征；主要服饰形制。
可微调：当日表情强度、血渍尘土（不改变身份识别）。

### 外观 10 项

待填槽：无原文，由填槽模型按角色身份推导

### 四格板提示词（1:1 · 2048×2048 · 纯白 · asset_only：只做资产 QA，不投视频）

```text
{{{{TODO_CHAR_4PANEL_{code}}}}} {name}，身份/年龄按锚定三件套与设定；
发型按发型锚；外观 10 项逐项落进画面，唯一标志性特征清晰可辨；
服装按服装 6 项（主色/材质/层次/纹样/配饰/长度与磨损），长度写死（及踝/过膝/短打）；
角色设定四格图，画面里只有同一个角色，2×2 等分，恰好四格、没有第五个人；纯白背景，格与格之间留白、不画格线；
四格同一发型、同一服装、同一光照、同一比例；三格全身人物占该格高度 85-95%，头顶到鞋完整入画、不裁头不裁脚，头身比按锚定数字；左右标记一律以角色自身为准；
画风：同 `03-画风锁.md`「资产图画风句」（完整画风以画风锁为唯一真源，勿在本块复制长文）；
负向：无多余人物、无画面文字、无角标、无水印；丑化五官、病态面容、怪异五官比例；玄幻/古风题材禁现代短发与现代便服（T恤/牛仔裤/西装），现代题材禁古装形制。
```

### 母图提示词（3:4 · 1536×2048 · 正面半身平视 · 纯白 · 柔和正面光）

```text
{{{{TODO_CHAR_MASTER_{code}}}}} {name}，身份/年龄按锚定三件套与设定；
发型按发型锚；外观 10 项按块内内容落进画面（唯一标志性特征必入画）；服装按服装 6 项；
正面半身居中站姿（胸腰以上入画，头顶留白，脸部占画面上三分之一），表情中性闭合，眼神平静直视，不持武器道具，双手不遮挡面容与衣领；
柔和正面主光，光比 1:2，无硬阴影；85mm 中长焦，深景深；
纯白背景（#FFFFFF），背景无渐变、无投影、无道具；
画风：同 `03-画风锁.md`「资产图画风句」（完整画风以画风锁为唯一真源，勿在本块复制长文）；
负向：无多余人物、无画面文字、无水印；丑化五官、病态面容、怪异五官比例；玄幻/古风题材禁现代短发与现代便服，现代题材禁古装形制。
```

### 英文外观锁（Appearance Lock）
{{{{TODO_APPEARANCE_{code}}}}}

### H3 音色句（英文，一句：音色、语速、气质）
{{{{TODO_VOICE_{code}}}}}
"""


def _stub_scene(code, name, delta=False, pending=False):
    title = f"{name}（待填）" if pending else name
    delta_note = ""
    if delta:
        base = code.split("-S")[0]
        delta_note = (
            "；状态版（asset-state-ledger §一）：" + prompt_grammar.derive_clause(base, "scene") + "；"
            "固定物件位置与 " + base + " 逐字一致，只改状态本身。"
        )
    return f"""
## 场景：{title}

> 图号 {code} ｜ 画风：同 `03-画风锁.md`「资产图画风句」{delta_note}

原文依据：{{{{TODO_SCENE_SOURCE_{code}}}}}

### 母版五件事

| 项 | 内容 |
|---|---|
| 坐标系 | {{{{TODO_SCENE_COORD_{code}}}}} |
| 尺度参照 | {{{{TODO_SCENE_SCALE_{code}}}}} |
| 地面 | {{{{TODO_SCENE_GROUND_{code}}}}} |
| 空气介质 | {{{{TODO_SCENE_AIR_{code}}}}} |
| 固定物件 | {{{{TODO_SCENE_OBJECTS_{code}}}}} |

### 母图提示词（16:9 · 2048×1152 · 场景母版 · 无人）

```text
{{{{TODO_SCENE_MASTER_{code}}}}}
```

### S2 单图提示词（16:9 · 2048×1152 · 反打/俯瞰 · 需垫场景母版生成）

```text
16:9 场景单图，同一空间的 180 度反打或高角俯瞰视角；2048×1152，以场景母版为参考图生成，无人、深景深、固定陈设相对位置与母版逐字一致；零文字、零水印。
```

### H3 空间句（英文，一句：空间结构与固定物件）
{{{{TODO_SCENE_SPACE_{code}}}}}
"""


def _stub_prop(code, name, delta=False, pending=False):
    """道具卡骨架。小节与 `assets/道具提示词.md` 的模板同形（形态与材质 + 1:1 纯白 + 形制句），
    否则 `check_assets_lock` 的 A6 会按「缺 H3 形制句」判 FAIL——补块不能引入一批新 FAIL。"""
    title = f"{name}（待填）" if pending else name
    head = f"\n## 道具：{title}\n\n### H3 形制句（英文，一句：形制与材质）\n{{{{TODO_FORM_{code}}}}}\n"
    if delta:
        base = code.split("-S")[0]
        return (head +
                "\n> 状态版（asset-state-ledger §一）：" + prompt_grammar.derive_clause(base, "prop") + "；"
                "形制与材质与 " + base + " 逐字一致，只改状态本身。\n\n")
    return f"""
## 道具：{title}

> 图号 {code} ｜ 单件道具 ｜ 画风：同 `03-画风锁.md` STYLE 块
> 原文依据：原著未写该道具的形制与材质，按剧情需要定死（补块占位，待填）

### 形态与材质

- 材质/颜色：待填
- 尺寸参照：待填
- 磨损状态：待填
- 唯一识别点（必填）：待填

### 提示词（1:1 · 1024×1024 · 纯白）

```text
{{{{TODO_PROP_{code}}}}}
```

### H3 形制句（英文，一句：形制与材质）
{{{{TODO_FORM_{code}}}}}
"""


def _stub_group(code, name, delta=False, pending=False):
    """群像卡骨架（GRP）——**不是角色四格板**。

    形态依据 `references/props-and-crowd.md` §二：群像卡锁「长相」= 统一制式/年龄性别构成/
    体态带/可辨识度分级/人数带/场景绑定/状态轨迹；出图是一张 16:9、3 格横拼
    （制式特写 / 3~5 人合影 / 远景群像），合影与远景**不刻画个体五官**——
    照抄角色四格会逼模型给群演发明个体脸，下一段就换脸。

    单独写在 `assets/群像提示词.md`，标题用 `## 群像：`：混进人物提示词会被
    `asset_wiring.parse_assets` 当角色块、被投喂清单当主体挂上（群像不进 subject_definitions）。
    """
    title = f"{name}（待填）" if pending else name
    if delta:
        base = code.split("-S")[0]
        return (f"\n## 群像：{title}\n\n"
                f"> 状态版（asset-state-ledger §一）：同编号派生，沿用 {base} 的统一制式；"
                f"只写人数/装备/伤亡等变化项，不重写个体长相。\n\n")
    return f"""
## 群像：{title}

> 图号 {code} ｜ 群像卡 B 级 ｜ 画风：同 `03-画风锁.md` STYLE 块
> 原文依据：原著未单列该群体的长相，按剧情需要定死（补卡占位，待填）

【群像资产 {code}】{name}

① 统一制式：待填（逐项写颜色/版型/配饰，禁「统一着装」空话）
② 年龄性别构成：待填
③ 体态身高带：待填
④ 可辨识度分级：B 级（无个体脸；有台词或特写者先升 CHR- 走母图流程）
⑤ 数量与密度基准：同框 4~6 人，最多 10 人
⑥ 场景绑定：待填（绑 SCN- 图号）
⑦ 状态轨迹：无状态变化

### 群像板提示词（16:9 · 2048×1152 · 3 格横拼）

```text
群像定妆板，3 格横向并排：左格制式细节特写、中格 3~5 人合影、右格远景群像；
16:9 横构图，2048×1152，50mm 无畸变，深景深、边缘到边缘清晰、明亮均匀曝光；
合影与远景格不刻画个体五官，只保留统一制式、体态与配色；画面里禁止出现主角；
{{{{TODO_GROUP_{code}}}}}
零文字、零标签、零水印。
```
"""


def _shot_groups(shot):
    """镜头里显式声明的群像名：`group` / `groups` 字段，或 action 里的 `【群像】名字`。

    只收显式声明，不做词表猜测（「弟子」「家丁」这类词在动作句里出现 ≠ 要建群像卡；
    误建的代价是给群演写死一张脸）。写法在 `references/asset-prompts.md` §六 有说明。
    """
    if not isinstance(shot, dict):
        return []
    out = []
    for key in ("group", "groups"):
        value = shot.get(key)
        if isinstance(value, str):
            value = [value]
        if isinstance(value, (list, tuple)):
            for item in value:
                name = str(item or "").strip()
                if name:
                    out.append(name)
    for m in GROUP_MARKER_RE.finditer(str(shot.get("action") or "")):
        # 只取标记后的第一个词作为群像名；`【群像】宋府家丁 四人分列两侧` 里
        # 「四人分列两侧」是描述，不是另一个群像（否则同一群人会发两三个号）。
        name = re.split(r"[\s，,、。；;：:]+", m.group(1).strip())[0]
        if name:
            out.append(name)
    return out


def _alias_index(entries, assets):
    """已登记身份 → {可匹配名: 图号}。来源：已传入的接线单条目 + 资产块规范名。

    核心名（`叶飞·重伤`→`叶飞`）也建键，但用 `setdefault`：基态行先登记就先占住这个写法，
    状态行抢不走——否则剧本里光写「叶飞」会被绑到某张状态版脸上。
    """
    from studio_core import asset_wiring
    from studio_core.drama_format import entity_core, norm_name
    idx = {}
    for code, label in entries:
        names = list(asset_wiring.wiring_aliases(label, assets))
        if norm_name(label):
            names.append(label)
        for n in names:
            n = norm_name(n)
            if not n:
                continue
            idx.setdefault(n, code)
            core = entity_core(n)
            if core:
                idx.setdefault(core, code)
    return idx


def _lookup(name, idx):
    """名字 → (命中图号集合, 是否精确)。精确=归名或核心名逐字对上已登记的写法。"""
    from studio_core.drama_format import entity_core, norm_name
    n, core = norm_name(name), entity_core(name)
    exact = {c for k, c in idx.items() if k and (k == n or (core and k == core))}
    if exact:
        return exact, True
    fuzzy = {c for k, c in idx.items()
             if len(k) >= 2 and (k in n or n in k or (core and (k in core or core in k)))}
    return fuzzy, False


def _unregistered_notes(kind, names, idx):
    """只读出口：只报「没登记过」，不发号、不写台账、不写提示词 MD。

    接线单的唯一写入者是资产清单（`asset_list.render_wiring_sheet`），提示词真源是 registry。
    这里必须把未登记的名字说出来——沉默会让预检看起来全绿、真正出分镜时才被未登记引用门拦下。
    """
    notes = []
    for name in sorted(names):
        hits, _exact = _lookup(name, idx)
        if len(hits) > 1:
            notes.append(f"⚠ {kind}「{name}」同时像 {'、'.join(sorted(hits))} 个已登记图号——"
                         f"没有自动发号也没有并号：先在资产清单 ① 里确认是不是同一个人，"
                         f"同一个人就往对应行的别名列补写法，不是同一个人就改剧本里的归名")
            continue
        if hits:
            continue
        # 文案含 ⚠ 但不用它开头：`gate_engine` 把行首 ⚠ 当 WARN，未登记在预检阶段是
        # 说明（真正拦截发生在出分镜的未登记引用门），不该升级成告警噪音。
        notes.append(f"未在资产清单登记 {kind}「{name}」：⚠ 已跳过自动发号，接线单与提示词未改动；"
                     f"请先到「资产清单」步骤补登记并锁定")
    return notes


def auto_stub_assets(project, chapter, shots, entries, assets, allow_mint=False):
    """扫本章出场的角色/场景，报告未登记的名字；返回说明列表。

    ``allow_mint`` 保留仅为调用兼容：自动发号与 04/提示词 MD 写盘已退役，
    任何取值都只做只读检测——接线单与提示词的真源分别是资产清单渲染与 registry。
    """
    return _run(project, chapter, shots, entries, assets, allow_mint=allow_mint)


def _run(project, chapter, shots, entries, assets, allow_mint=False):
    from studio_core.check_delivery import place_candidates     # 地点名切法与交付门同一个口径
    from studio_core.drama_format import lip_state, needs_card

    speakers, scenes, groups = set(), set(), set()
    for s in shots:
        for who, tone, _line in s["lines"]:
            who_clean = re.sub(r"[（\(].*?[)）]", "", who).strip()
            # 只有「可能露脸」的台词才算角色卡候选（判据 `drama_format.needs_card`，
            # 与 check_script 同一处）：本章始终不露脸的人走官方「稳定声音描述」。
            if who_clean and needs_card(who_clean, lip_state(who, tone)):
                speakers.add(who_clean)
        # 群像：只认显式声明（`group` / `groups` 字段或 action 里的 `【群像】名字`），
        # 不从人名/动作里猜——猜错就是给一群群演发一张资产卡并锁死长相。
        groups.update(_shot_groups(s))
        # 场景：优先读 `asset_wiring.collect_shots` 的独立 `place` 字段。action 是动作描述，
        # 不含 `【场景】` 标记——旧版只从 action 里抠，于是 scenes 常年为空，SCN 块不补。
        place = str(s.get("place") or "").strip()
        if place:
            cands = place_candidates(place)
            if cands:
                scenes.add(cands[0])
            continue
        # 旧格式（action 里带 `【场景】`）保留回退：老剧本/自制 shots 仍能识别地点名
        sm = re.search(r"【\s*场景\s*】\s*(.+)$", s.get("action", ""), re.M)
        if sm:
            # 「陆家祠堂 · 日 · 外」的地点名是「陆家祠堂」——必须走 place_candidates。
            cands = place_candidates(sm.group(1))
            if cands:
                scenes.add(cands[0])

    idx = _alias_index(entries, assets)
    notes = []
    notes.extend(_unregistered_notes("CHR", speakers, idx))
    notes.extend(_unregistered_notes("SCN", scenes, idx))
    notes.extend(_unregistered_notes("GRP", groups, idx))
    return notes


def strip_prompt_tags(text):
    """去掉成品块首行的语言/平台标签（历史数据迁移）。

    成品围栏只留中文正文；`【中文 · 豆包】`、`【中文 · 即梦】`
    这类行首标签连同换行一起删，正文一个字不动。
    """
    return re.sub(r"(?m)^[ \t]*【中文[^】\n]*】[ \t]*\r?\n?", "", text)


def strip_english_image_blocks(text):
    """移除生图提示词里的【英文 · Gemini】块（历史数据迁移）。

    只删生图译文；`### 英文外观锁` 与 `### H3 音色句/空间句/形制句`
    是 H3 英文视频提示词的锚点，必须保留。
    """
    # 英文块可能落在围栏里（后面是 ```），也可能是老数据里漏在围栏外的裸段（后面直接接标题）
    text = re.sub(r"(?:\r?\n){2,}【英文[^\n]*】[\s\S]*?(?=\r?\n```|\r?\n#{1,6}\s|\Z)", "", text)
    text = re.sub(r",\s*'英文[^']*':\s*'(?:[^'\\]|\\.)*'\s*", "", text)
    text = re.sub(r"\{\s*'中文[^']*':\s*'((?:[^'\\]|\\.)*)'\s*\}", r"\1", text)
    return text


def cmd_selftest(_a):
    """内存模板与只读检测的判据：占位语义、迁移正则、未登记只出声且零写盘。"""
    import shutil
    from studio_core.drama_format import SLOT_RE, entity_core, is_state_variant

    assert entity_core("叶飞·重伤昏迷") == "叶飞", entity_core("叶飞·重伤昏迷")
    assert entity_core("叶飞 四格板 + 母图") == "叶飞", entity_core("叶飞 四格板 + 母图")
    assert entity_core("紫竹林") == "紫竹林"
    assert is_state_variant("叶飞·重伤") and not is_state_variant("叶飞")
    assert not is_state_variant("叶飞 母图"), "母图不是状态，别给它派生 -S1"

    # ⑥ 占位块语义（克隆根治，C-ASSET-STUB@1）：外观是待填槽，不是定稿外观
    _stub = _stub_char("CHR-009", "占位测试")
    assert "待填槽：无原文，由填槽模型按角色身份推导" in _stub, _stub
    assert "标准鹅蛋脸" not in _stub, "stub 不得再硬编码通用外观 10 项"
    assert "K01" not in _stub and "P01" not in _stub, "原文依据不得硬编码画风卡编号"
    assert "{{TODO_APPEARANCE_CHR-009}}" in _stub
    from studio_core.check_assets_lock import is_placeholder_block
    assert is_placeholder_block("占位测试", _stub), "占位块必须仍可按内容识别（TODO 槽）"
    assert SLOT_RE.search("{{TODO_APPEARANCE_CHR-001-S1}}"), "槽名必须 ASCII，否则门看不见"

    _mig = strip_english_image_blocks("```text\n【中文 · 豆包】\n中文词\n\n【英文 · Gemini】\nenglish words\n```")
    assert "【英文" not in _mig and "中文词" in _mig, _mig
    # 老项目多为 CRLF：只认 \n 的迁移正则会整段漏掉，英文块原样留下
    _mig_crlf = strip_english_image_blocks(
        "```text\r\n【中文 · 豆包】\r\n中文词\r\n\r\n【英文 · Gemini】\r\nenglish words\r\n```")
    assert "【英文" not in _mig_crlf and "中文词" in _mig_crlf, repr(_mig_crlf)
    # 老数据里漏在围栏外的裸英文段：后面直接接标题，没有闭合 ```，也要清掉
    _mig_bare = strip_english_image_blocks(
        "```text\n中文词\n```\n\n【英文 · Gemini】\nenglish words\n\n### 下一节\n中文正文")
    assert "【英文" not in _mig_bare and "english words" not in _mig_bare and "下一节" in _mig_bare, repr(_mig_bare)
    # 块首语言/平台标签也要去掉（含「幼年版」这类变体）；行文里顺口提一句的不动
    _tag = strip_prompt_tags("```text\n【中文 · 豆包】\n中文词\n```")
    assert _tag == "```text\n中文词\n```", repr(_tag)
    _tag2 = strip_prompt_tags("正文\n【中文 · 豆包 · 幼年版】\n中文词\n说明（【中文】块）保留\n")
    assert "【中文 · 豆包" not in _tag2 and "（【中文】块）" in _tag2, repr(_tag2)
    _tag3 = strip_prompt_tags("```text\n【中文 · 豆包】生成角色\n```")
    assert _tag3 == "```text\n生成角色\n```", repr(_tag3)

    d = tempfile.mkdtemp()
    try:
        # 只读出口：未登记的名字只出声，目录里一个文件都不许新增（发号与写盘已退役）
        notes = _run(d, 1, [{"lines": [], "action": "【群像】宋府家丁 四人分列两侧"}], [], [])
        assert any("登记 GRP「宋府家丁」" in n for n in notes), notes
        assert os.listdir(d) == [], "已退役的 scaffold 不得写盘"
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print("✓ self-test 通过（核心名归一 / 歧义只出声不并号 / 槽名 ASCII / "
          "未登记只出声且零写盘 / stub 外观占位不硬编码 K01/P01）")
    return 0


def main():
    import argparse
    p = argparse.ArgumentParser(description="资产占位模板与实体身份（legacy 库文件；--self-test 单跑判据）")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    if a.self_test:
        return cmd_selftest(a)
    return 0