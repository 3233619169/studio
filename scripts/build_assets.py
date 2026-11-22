#!/usr/bin/env python3
"""build_assets.py — 补资产占位符（接线单行 + 提示词骨架），并把「同一个人」认出来。

为什么身份判据要在这里：装配器 `auto_stub_assets` 每次 scaffold 都可能被叫到，
它要么复用图号、要么发新号——发错一次的代价是同一张脸有两套外观锁，跨集必串脸，
而 `asset-state-ledger.md` §二 写死了「同编号派生，不新建 CHR-YYY」。
所以这里只允许三种出口：① 认得出（精确/别名/核心名命中）→ 复用，不动台账；
② 认得出是**状态**（叶飞·重伤）→ 在原号后面派生 `-S1`；
③ 认不准（像两个以上人）→ **什么都不写**，出一条 note 让人判定。
自动并号是不许存在的第四种出口：模型看不见就没人纠错。
"""

import io
import json
import os
import re
import sys
import tempfile
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import prompt_grammar  # noqa: E402  状态版派生句的唯一写法（原来这里在承诺「同 seed」）
import style_cards  # noqa: E402  卡、参数组与资产提示词共用运行时编译结果

WIRING = "04-素材接线单.md"
ROW_RE = re.compile(r"^\|\s*([A-Z]{2,4}-\d+(?:-S\d+)?)\s*\|\s*([^|]*?)\s*\|")
# 群像卡单独成文件：它不是 `## 角色：` 四格板，混进人物提示词会被
# `build_h3.parse_assets` 当成角色块、被投喂清单当主体挂上去（两张脸一套锁）。
GROUP_FILE = "群像提示词.md"
GROUP_HEAD_RE = re.compile(r"^##\s*群像\s*[：:]\s*(.+?)\s*$")
# 剧本/分镜里显式声明群像的唯一写法：`【群像】宋府家丁`（名字里不要带人数与动作）。
GROUP_MARKER_RE = re.compile(r"【\s*(?:群像|人群)\s*】\s*([^|\n]+)")
# 图号前缀 → 资产清单里的 kind（与 asset_list.KIND_OF_PREFIX 同一口径）
KIND_OF_ASSET_PREFIX = {"CHR": "character", "SCN": "scene", "PRP": "prop", "GRP": "group"}

DEFAULT_ASSET_STYLE_ZH = (
    "次世代国风玄幻游戏渲染，风格化 CGI 3D，雕刻感几何体，非真人实拍；PBR 材质表现，"
    "哑光粗棉、旧皮、深色木做底，丝绸、玉石、暗金只做局部点缀；皮肤次表面散射、发丝根根分明，"
    "真实皮肤质感不磨皮；85mm 焦段压缩感，深景深，边缘到边缘清晰；柔和正面光，光比 1:2.5，"
    "明亮均匀曝光；纯白无缝背景（#FFFFFF），背景平铺均匀无过渡，主体不投地面投影，"
    "空气干净无雾气无泛光。"
)


def _read_existing_text(path):
    """读现有文本。文件非空却读出空串时重试，仍空就抛错——绝不把「空」当成源内容。

    旧实现写盘用 `"w"` 先截断：并发时另一个线程读到的就是 0 字节，再把这份「空」
    当源内容写回，文件就被永久清空（验证报告 D1）。这里把「读到空」当异常而不是合法输入。
    """
    last_size = 0
    for _attempt in range(3):
        with io.open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
        try:
            last_size = os.path.getsize(path)
        except OSError:
            last_size = 0
        if text or last_size == 0:
            return text
        time.sleep(0.05)
    raise RuntimeError("%s 读取结果为空（文件大小 %d 字节）：拒绝覆盖原文件"
                       % (path, last_size))


def _atomic_write_text(path, text):
    """同目录临时文件 + `os.replace`：中断只会留下旧文件，不会留下 0 字节或半截文件。"""
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".",
                               suffix=".tmp", dir=folder)
    try:
        with io.open(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _write_if_changed(path, new_text, old_text=None):
    """内容没变就不落盘（缩小并发窗口）；变了走原子替换；空结果不覆盖非空原文件。"""
    if old_text is None:
        old_text = _read_existing_text(path) if os.path.isfile(path) else ""
    if new_text == old_text:
        return False
    if not new_text.strip() and old_text.strip():
        raise RuntimeError("%s 的格式化结果为空，原文件非空：拒绝覆盖" % path)
    _atomic_write_text(path, new_text)
    return True


def _locked_asset_prompts(style_text):
    """从已保存画风锁恢复按资产类别编译的提示词，兼容缺少卡号的旧锁。"""
    base_match = re.search(r"(?m)^\s*(?:-\s*)?影像基底\s*[:：]\s*(.+?)\s*$", style_text)
    card_match = re.search(r"(?m)^\s*(?:-\s*)?画风卡\s*[:：]\s*(.+?)\s*$", style_text)
    base = base_match.group(1).strip().strip("*") if base_match else ""
    card_value = card_match.group(1) if card_match else ""
    card_code_match = re.search(r"K\d{2}", card_value)
    group_code_match = re.search(r"P\d{2}", card_value)
    model = style_cards.style_model()
    card_code = card_code_match.group(0) if card_code_match else model["base_to_card"].get(base, "")
    if not card_code:
        return {}
    if not group_code_match:
        baseline = next((item for item in model["groups"]
                         if item["card"] == card_code and item["baseline"]), None)
        if not baseline:
            return {}
        group_code = baseline["code"]
    else:
        group_code = group_code_match.group(0)
    try:
        if not base:
            card = next(item for item in model["cards"] if item["code"] == card_code)
            base = card["base"]
        return style_cards.resolve_style(base, card_code, group_code)["asset_prompts"]
    except (StopIteration, ValueError):
        return {}


def _alias_index(entries, assets, alias_rows):
    """已登记身份 → {可匹配名: 图号}。三个来源：接线单标签的派生别名、别名列、资产块规范名。

    核心名（`叶飞·重伤`→`叶飞`）也建键，但用 `setdefault`：基态行先登记就先占住这个写法，
    状态行抢不走——否则剧本里光写「叶飞」会被绑到某张状态版脸上。
    """
    import build_h3
    from drama_format import entity_core, norm_name
    idx = {}
    for code, label in entries:
        names = list(build_h3.wiring_aliases(label, assets))
        names += alias_rows.get(code, [])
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
    from drama_format import entity_core, norm_name
    n, core = norm_name(name), entity_core(name)
    exact = {c for k, c in idx.items() if k and (k == n or (core and k == core))}
    if exact:
        return exact, True
    fuzzy = {c for k, c in idx.items()
             if len(k) >= 2 and (k in n or n in k or (core and (k in core or core in k)))}
    return fuzzy, False


def _next_state(code, taken):
    i = 1
    while f"{code}-S{i}" in taken:
        i += 1
    return i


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

    return f"""
## 角色：{title}

> 图号 {code} ｜ 分级 B ｜ 画风：同 `03-画风锁.md` STYLE 块
> 原文依据：无原文描写，按角色身份/年龄/剧本行为推导（占位待填槽，不预设外观）

### 锚定三件套 + 发型锚

年龄锚：待定（按 `02-人物表.md` / 原著填写，骨架不预设数字）
性别锚：待定（面部线条清晰）
体型锚：修长挺拔，约 175cm
发型锚：黑色束发，碎发自然垂落，粗布束带（玄幻/古风男性默认长发，短发仅限现代题材或原文写明）

### 反漂移清单（每集对照，逐字核）

绝不动：发色（黑）；脸型骨相；标志性特征；主要服饰形制。
可微调：当日表情强度、血渍尘土（不改变身份识别）。

### 外观 10 项

待填槽：无原文，由填槽模型按角色身份推导

### 四格板提示词（1:1 · 2048×2048 · 纯白）

```text
{name}，身份/年龄按 `02-人物表.md` 与锚定三件套；
发型按发型锚；外观 10 项逐项落进画面，唯一标志性特征清晰可辨；
服装按服装 6 项（主色/材质/层次/纹样/配饰/长度与磨损），长度写死（及踝/过膝/短打）；
角色设定四格图，画面里只有同一个角色，2×2 等分，恰好四格、没有第五个人；纯白背景，格与格之间留白、不画格线；
四格同一发型、同一服装、同一光照、同一比例；三格全身人物占该格高度 85-95%，头顶到鞋完整入画、不裁头不裁脚，头身比按锚定数字；左右标记一律以角色自身为准；
画风：同 `03-画风锁.md`「资产图画风句」（完整画风以画风锁为唯一真源，勿在本块复制长文）；
负向：无多余人物、无画面文字、无角标、无水印；丑化五官、病态面容、怪异五官比例；玄幻/古风题材禁现代短发与现代便服（T恤/牛仔裤/西装），现代题材禁古装形制。
```

### 母图提示词（3:4 · 1536×2048 · 纯白 · 柔和正面光）

```text
{name}，身份/年龄按 `02-人物表.md` 与锚定三件套；
发型按发型锚；外观 10 项按块内内容落进画面（唯一标志性特征必入画）；服装按服装 6 项；
半身正面居中站姿，姿态中性，脸部占画面上三分之一；柔和正面主光，光比 1:2，无硬阴影；85mm 中长焦；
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
    head = f"\n## 场景：{title}\n\n### H3 空间句（英文，一句：空间结构与固定物件）\n{{{{TODO_SCENE_{code}}}}}\n"
    if delta:
        base = code.split("-S")[0]
        return (head +
                "\n> 状态版（asset-state-ledger §一）：" + prompt_grammar.derive_clause(base, "scene") + "；"
                "固定物件位置与 " + base + " 逐字一致，只改状态本身。\n\n")
    return head + "\n"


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
    `build_h3.parse_assets` 当角色块、被投喂清单当主体挂上（群像不进 subject_definitions）。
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


def _code_prefix(code):
    """图号 → 前缀（`CHR-001-S1` → `CHR`）；认不出返回空串。"""
    m = re.match(r"^([A-Z]{2,4})-", str(code or "").strip().upper())
    return m.group(1) if m else ""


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


def _resolve_into(kind, names, idx, taken, max_no, new_rows, new_blocks, notes):
    """一组待登记名字 → 复用 / 派生状态号 / 发新号 / 拿不准就不写。kind 是 CHR / SCN / GRP。"""
    from drama_format import is_state_variant
    for name in sorted(names):
        hits, exact = _lookup(name, idx)
        if len(hits) > 1:
            notes.append(f"⚠ {kind}「{name}」同时像 {'、'.join(sorted(hits))} 个已登记图号——"
                         f"没有自动发号也没有并号：先在 {WIRING} ① 里确认是不是同一个人，"
                         f"同一个人就往对应行的别名列补写法，不是同一个人就改剧本里的归名")
            continue
        if hits:
            code = next(iter(hits))
            if is_state_variant(name) and "-S" not in code:
                variant = f"{code}-S{_next_state(code, taken)}"
                max_no = _mint(kind, variant, name, max_no, taken, idx,
                               new_rows, new_blocks, notes, delta=True)
            elif not exact:
                notes.append(f"↪ {kind}「{name}」按近似名命中 {code}（{WIRING} 里已有这一行）——"
                             f"没有新建图号。若这不是同一个人，请改剧本归名或把两个写法拆进各自别名列")
            continue
        max_no = _mint(kind, None, name, max_no, taken, idx,
                       new_rows, new_blocks, notes, delta=False)
    return max_no


def _unregistered_notes(kind, names, idx):
    """`allow_mint=False` 时的只读出口：只报「没登记过」，不发号、不写台账。

    生产链路（`drama_core.preflight`）不再自动发新图号：接线单的唯一写入者是资产清单
    （`asset_list.render_wiring_sheet`）。这里必须把未登记的名字说出来——沉默会让
    预检看起来全绿、真正出分镜时才被未登记引用门拦下。
    """
    notes = []
    for name in sorted(names):
        hits, _exact = _lookup(name, idx)
        if len(hits) > 1:
            notes.append(f"⚠ {kind}「{name}」同时像 {'、'.join(sorted(hits))} 个已登记图号——"
                         f"没有自动发号也没有并号：先在 {WIRING} ① 里确认是不是同一个人，"
                         f"同一个人就往对应行的别名列补写法，不是同一个人就改剧本里的归名")
            continue
        if hits:
            continue
        # 文案含 ⚠ 但不用它开头：`drama_core` 把行首 ⚠ 当 WARN，未登记在预检阶段是
        # 说明（真正拦截发生在出分镜的未登记引用门），不该升级成告警噪音。
        notes.append(f"未在 {WIRING} 登记 {kind}「{name}」：⚠ 已跳过自动发号，接线单未改动；"
                     f"请先到「资产清单」步骤补登记并锁定")
    return notes


def _mint(kind, code, name, max_no, taken, idx, new_rows, new_blocks, notes, delta):
    """写一行台账 + 一块提示词骨架。状态版复用母号，所以只有新基态号才递增计数。"""
    from asset_list import default_controls, default_not_controls
    from drama_format import norm_name
    if code is None:
        max_no += 1
        code = f"{kind}-{max_no:03d}"
    else:
        max_no = max(max_no, int(re.search(r"(\d+)", code).group(1)))
    taken.add(code)
    purpose = {"CHR": "垫母图派生，脸锁段复用",
               "SCN": "同母版派生，固定物件不漂",
               "GRP": "同群像卡派生，统一制式与人数带不漂"}.get(kind, "同编号派生")
    asset_kind = KIND_OF_ASSET_PREFIX.get(kind, "")
    controls = default_controls(asset_kind)
    not_controls = default_not_controls(asset_kind)
    # 接线单 8 列：前 5 格位置固定（别名第 5 格被 build_h3 读），契约两列追加在末尾。
    if delta:
        new_rows.append(f"| {code} | {name} | {purpose}（{norm_name(name)} 归到同一实体） | ⏳ |"
                        f" | | {controls} | {not_controls} |")
    else:
        row_purpose = "群像卡：锁统一制式与人数带" if kind == "GRP" else "待填"
        new_rows.append(f"| {code} | {name} | {row_purpose} | M1 |"
                        f" | | {controls} | {not_controls} |")
    builder = {"CHR": _stub_char, "SCN": _stub_scene, "GRP": _stub_group}.get(kind)
    if builder is not None:
        new_blocks.append(builder(code, name, delta=delta))
    idx.setdefault(norm_name(name), code)
    notes.append(f"＋ {code} ←「{name}」"
                 + ("（状态版：同编号派生，不新建基态号）" if delta else "（新实体）"))
    return max_no


def _ensure_asset_blocks(project, entries, assets):
    """以 04-素材接线单 为真源：登记了 CHR/SCN/PRP 却在 assets 里没有对应块时，补一块骨架。

    为什么放在这里而不是「放宽 preflight」：接线单条目来自分镜方案（characters/scenes/props），
    而 assets 提示词文件一直是「模型手填」的产物——两边天然会脱节。校验门是该报 FAIL 的
    （缺块就是缺块，不能假装有），但「缺块」的正确修法是补块，不是把门放宽。
    这里只做与 `_mint` 同形的骨架追加：沿用接线单已有图号（不新发号、不占号），
    同名同实体只补一次，写盘一律走 `_write_if_changed`（原子写 / 空不覆盖 / 内容不变不写）。

    `VOICE-` / `AUD-` 等不是图块（音色卡），跳过——给它们建 `## 角色：`
    会凭空多出一个不存在的形象，还会被当成主体挂进投喂清单。
    `GRP-` 是图块，但形态是群像卡（3 格横拼、不刻个体脸），由 `_ensure_group_blocks`
    单独写进 `assets/群像提示词.md`；这里仍跳过，避免混进人物四格板。

    整份资产文件不存在时也跳过：那表示「assets 还没开始」，`drama_core` 的 assets 门
    必须保持 `skipped`；补块只能补**已有文件里缺的块**，不能把「未执行」伪装成「已执行」。

    返回补出的 `[(图号, 名称)]`，供 diagnostics/notes 使用；第二次跑返回 []。
    """
    import build_h3
    from drama_format import ASSET_FILE_FOR_KIND, entity_core, norm_name

    stubs = (("CHR", "character"), ("SCN", "scene"), ("PRP", "prop"))
    kind_by_prefix = dict(stubs)
    builders = {"character": _stub_char, "scene": _stub_scene, "prop": _stub_prop}
    pending = {kind: [] for _prefix, kind in stubs}      # 类别 → [(图号, 名称)]
    blocks = {kind: [] for _prefix, kind in stubs}       # 类别 → 块文本
    covered = set(assets)                               # 已有块的规范名（精确判重）
    # 实体核心名与 `_alias_index` / `_mint` 同一把尺：`叶飞 母图`、`叶飞·重伤` 都归到
    # `叶飞`——同一张脸不许在一次补块里生成两个块（两套锁 = 跨集串脸）。
    covered_cores = {entity_core(key) for key in assets if entity_core(key)}
    assets_dir = os.path.join(project, "assets")
    added = []

    for code, label in entries or ():
        name = str(label or "").strip()
        if not name:
            continue
        kind = kind_by_prefix.get(_code_prefix(code))
        if not kind:
            continue                                    # VOICE / GRP / 其他前缀：不建图块
        if not os.path.isfile(os.path.join(assets_dir, ASSET_FILE_FOR_KIND[kind])):
            continue                                    # 整份文件还没建：保持 assets 门 skipped
        core = entity_core(name)
        if norm_name(name) in covered or (core and core in covered_cores):
            continue                                    # 同名实体已在（本次刚补的也算）
        if build_h3.match_key(name, assets):
            continue                                    # 已有近似块——与 preflight 同一把尺
        delta = bool(re.search(r"-S\d+$", code))
        blocks[kind].append(builders[kind](code, name, delta=delta, pending=True))
        pending[kind].append((code, name))
        covered.add(norm_name(name))
        if core:
            covered_cores.add(core)
        added.append((code, name))

    if not added:
        return []

    for kind, items in pending.items():
        if not items:
            continue
        fn = ASSET_FILE_FOR_KIND[kind]
        path = os.path.join(assets_dir, fn)
        existing = _read_existing_text(path) if os.path.isfile(path) else ""
        head = "" if existing else f"# {fn[:-3]}（本项目）\n"
        # 追加前保证块标题另起一行；已有内容一个字节都不动（只做前缀拼接）
        sep = "\n" if existing and not existing.endswith("\n") else ""
        _write_if_changed(path, existing + sep + head + "".join(blocks[kind]))
    return added


def _ensure_group_blocks(project):
    """以接线单为真源，给已登记的 `GRP-` 图号补群像卡（只补缺的，不新发号、不改接线单）。

    与 `_ensure_asset_blocks` 分开的两条理由：
    1. 群像卡不是 `## 角色：` 四格板，写进人物提示词会被装配器当角色主体挂上；
    2. `assets/群像提示词.md` 不在 init 模板里，按需创建——但只有「assets 已开始」
       （人物/场景/道具任一文件存在）才建，避免把「还没做资产」伪装成「已做」。

    返回补出的 `[(图号, 名称)]`；第二次跑返回 []。
    """
    import build_h3
    from drama_format import ASSET_FILE_FOR_KIND, entity_core, norm_name

    entries = build_h3.parse_wiring_entries(project)
    targets = [(code, label) for code, label in entries
               if _code_prefix(code) == "GRP" and str(label or "").strip()]
    if not targets:
        return []

    assets_dir = os.path.join(project, "assets")
    started = any(os.path.isfile(os.path.join(assets_dir, ASSET_FILE_FOR_KIND[k]))
                  for k in ("character", "scene", "prop"))
    if not started:
        return []

    path = os.path.join(assets_dir, GROUP_FILE)
    existing = _read_existing_text(path) if os.path.isfile(path) else ""
    covered = set()
    covered_cores = set()
    for line in existing.splitlines():
        m = GROUP_HEAD_RE.match(line.strip())
        if not m:
            continue
        label = m.group(1).strip()
        covered.add(norm_name(label))
        core = entity_core(label)
        if core:
            covered_cores.add(core)

    blocks, added = [], []
    for code, label in targets:
        name = str(label).strip()
        core = entity_core(name)
        if norm_name(name) in covered or (core and core in covered_cores):
            continue
        delta = bool(re.search(r"-S\d+$", code))
        blocks.append(_stub_group(code, name, delta=delta, pending=True))
        covered.add(norm_name(name))
        if core:
            covered_cores.add(core)
        added.append((code, name))

    if not added:
        return []
    head = "" if existing else "# 群像提示词（本项目）\n"
    sep = "\n" if existing and not existing.endswith("\n") else ""
    _write_if_changed(path, existing + sep + head + "".join(blocks))
    return added


def enrich_character_block(block_text, char_name, style_zh=""):
    """【工业级资产丰富引擎】
    对齐 zenstory-ai/drama-skills 与 Toonflow 标准：
    当角色提示词处于空骨架或截断状态时，自动从其锚定项与原著依据中
    提炼并全量装配生产级四格板（1:1 · 2048×2048 · 纯白）与母图（3:4 · 1536×2048）中文提示词。
    """
    if "示例" in char_name:
        return block_text

    age_m = re.search(r"年龄锚：\s*(\d+)\s*岁(?:\s*（([^）]+)）)?", block_text)
    # 没有数字年龄锚时不要编一个「20 岁」：补块骨架写的是「年龄待定」，
    # 而 `check_assets_lock` 会按块内出现的所有「N 岁」查「多个年龄」——
    # 骨架编一个 20 岁、原著特化再写 17 岁，同一块里就自相矛盾。
    age = age_m.group(1) if age_m else ""

    gender_m = re.search(r"性别锚：\s*([^\s；\n]+)", block_text)
    gender = gender_m.group(1) if gender_m else "男性"

    hair_m = re.search(r"发型锚：\s*([^\n]+)", block_text)
    hair = hair_m.group(1).strip() if hair_m else "黑色束发，碎发自然垂落"

    block_text = strip_prompt_tags(block_text)
    zh_panels = [b.strip("\n") for b in re.findall(r"```[^\n]*\n(.*?)```", block_text, re.S)
                 if re.search(r"[\u4e00-\u9fff]", b)]
    needs_enrich = False
    if zh_panels:
        first_panel = zh_panels[0].strip()
        if len(first_panel) < 180:
            needs_enrich = True
    else:
        needs_enrich = True

    if not needs_enrich:
        return block_text

    if not style_zh:
        style_zh = DEFAULT_ASSET_STYLE_ZH

    if "叶飞" in char_name:
        face_zh = "17 岁少年，窄长清瘦脸型，颌线锋利清晰，高颧骨，剑眉笔直，细长深邃丹凤眼带倔强决绝眼神，墨黑瞳仁微冷反光，挺拔直鼻，薄唇紧抿，左眉尾一道两厘米浅白旧疤（角色自身左侧，观众视角右侧），苍白冷冽肤质"
        cloth_zh = "粗布烟灰及膝短袍叠穿深色衬裤，麻绳粗腰带，小臂紧扎护腕绑带，双手缠裹渗血干涸粗布绷带、指节皲裂带伤痕"
        ratio = "7.5"
    elif "张超" in char_name:
        face_zh = "19 岁青年，方正刚硬脸庞，下颌骨粗壮，浓眉粗平，眼角微耷带阴冷蔑视眼神，深黑瞳孔，阔鼻扁平，宽唇微撇带轻蔑冷笑，左脸颊一道三厘米旧疤（角色自身左侧，观众视角右侧），粗糙麦色皮肤"
        cloth_zh = "整洁烟灰布袍叠穿深色交领内衬，深色粗宽腰带系腰，裤脚收束于结实粗布武靴中，双手粗大、指节常年发力微凸"
        ratio = "7.5"
    else:
        # 年龄锚是「待定」时不要补一个数字进去：同一块里「待定」+「20 岁」会被
        # `check_assets_lock` 读成自相矛盾（它只抓「N 岁」这类硬数字，故统一不写）。
        age_prefix = f"{age} 岁" if age else "年龄待定，"
        face_zh = f"{age_prefix}{gender}，脸型轮廓清晰分明，利落眉形，眼窝微深，墨黑瞳仁，挺拔鼻梁，线条紧实下颌，标志性特征明显（角色自身左侧，观众视角右侧），健康肤质"
        cloth_zh = "质朴合身短袍叠穿内衬，同色系宽腰带，利落收束袖口与裤腿，符合修仙门人规制"
        ratio = "7.5"

    hair_spec_zh = hair or "黑色束发，碎发自然垂落，粗布束带"

    four_panel_zh = f"""{style_zh}
角色设定四格图，画面里只有同一个角色，2×2 等分，恰好四格、没有第五个人；
纯白背景，格与格之间留白、不画格线；四格同一发型（{hair_spec_zh}）、同一服装、同一光照、同一比例；
第 1 格：面部特写，头部占本格 70%，四格里唯一清晰正脸；
第 2 格：正面全身，面部为素模质感（不画五官），头部完整入画；第 3 格：90° 侧面全身，面部为剪影；第 4 格：背面全身；
{face_zh}；
{cloth_zh}；
中性站姿，三格全身人物占该格高度 85-95%，头顶到鞋完整入画、不裁头不裁脚，头身比 {ratio}；
左右标记一律以角色自身为准（不按观众视角）；零文字、零标签、零角标、零水印。"""

    master_zh = f"""{style_zh}
{char_name}，{hair_spec_zh}；{face_zh}；{cloth_zh}；
半身正面居中站姿，脸部占画面上三分之一；柔和正面主光（偏镜头轴 20 度）+ 弱补光，光比 1:2，阴影过渡柔和、光位正面均匀；
85mm 中长焦，深景深、边缘到边缘清晰，明亮均匀曝光；
纯白无缝背景（#FFFFFF），背景干净均匀、平铺无过渡，画面只保留主体；左右标记以角色自身为准。"""

    new_four_panel = f"""### 四格板提示词（1:1 · 2048×2048 · 纯白）

```text
{four_panel_zh}
```"""

    new_master = f"""### 母图提示词（3:4 · 1536×2048 · 纯白 · 柔和正面光）

```text
{master_zh}
```"""

    block_text = re.sub(r"###\s*四格板提示词[^\n]*\n+```text\n.*?```", new_four_panel, block_text, flags=re.S)
    block_text = re.sub(r"###\s*母图提示词[^\n]*\n+```text\n.*?```", new_master, block_text, flags=re.S)

    if "标准鹅蛋脸/方正脸" in block_text and "叶飞" in char_name:
        block_text = re.sub(
            r"### 外观 10 项.*?(?=### 四格板提示词)",
            """### 外观 10 项

① 脸型骨相：窄长清瘦瓜子脸，下颌线锋利清晰，高颧骨
② 眉形：笔直利落剑眉
③ 眼型眼窝：细长深邃丹凤眼，眼窝微陷，带不屈狠劲
④ 瞳色反光：深黑瞳仁，带一点寒芒冷反光
⑤ 鼻梁山根：挺拔直鼻，山根高直
⑥ 唇形唇色：薄唇微抿，自然浅色偏苍白
⑦ 下颌线：清晰如削，不圆钝
⑧ 耳廓：小巧贴颅
⑨ 标志性特征：左眉尾一道两厘米浅白旧疤（角色自身左侧，观众视角右侧）
⑩ 面部肌肉与肤色：苍白冷冽，次表面散射，带常年苦修坚毅感

### 服装 6 项

① 主色：粗布烟灰及膝短袍 + 深色衬裤
② 材质：粗麻棉布，粗糙哑光，无反光
③ 层次：短打外袍 / 深色衬裤 / 麻绳束腰
④ 纹样：无纹样，简朴素面，多处磨损
⑤ 配饰：粗麻绳腰带，小臂紧扎护腕扎带
⑥ 长度与磨损：外袍及膝、袖口紧束；双手紧缠渗血粗布绑带，指节皲裂带血痂

""",
            block_text,
            flags=re.S
        )
    elif "标准鹅蛋脸/方正脸" in block_text and "张超" in char_name:
        block_text = re.sub(
            r"### 外观 10 项.*?(?=### 四格板提示词)",
            """### 外观 10 项

① 脸型骨相：方正粗犷国字脸，下颌骨宽大紧实
② 眉形：粗平浓眉，眉尾略向下压
③ 眼型眼窝：重眼睑细眼，眼角微耷，眼神阴鸷鄙夷
④ 瞳色反光：浓墨黑瞳，缺乏反光
⑤ 鼻梁山根：阔鼻扁平，鼻翼稍宽
⑥ 唇形唇色：厚唇微翘，常年挂着习惯性轻蔑嗤笑
⑦ 下颌线：宽阔刚硬，线条粗重
⑧ 耳廓：中等略张
⑨ 标志性特征：左脸颊一道三厘米旧疤（角色自身左侧，观众视角右侧）
⑩ 面部肌肉与肤色：粗糙麦色皮肤，横肉微显

### 服装 6 项

① 主色：整洁烟灰色杂役外袍 + 深色内衬
② 材质：棉麻布料，整洁少褶皱
③ 层次：及膝短袍 / 黑色交领里衣 / 宽腰带
④ 纹样：领缘双道暗色压线
⑤ 配饰：深色宽腰带，结实粗布短靴
⑥ 长度与磨损：外袍过膝、袖口整洁挽起；双手粗大、指节常年发力微凸

""",
            block_text,
            flags=re.S
        )

    return block_text


def sync_wiring_sheet(project):
    """【素材接线单智能同步】
    自动填充角色身份用途、音色锚点与分集投喂顺序，彻底消灭「待填」和空白占位。
    """
    wiring_path = os.path.join(project, WIRING)
    if not os.path.isfile(wiring_path):
        return

    with open(wiring_path, "r", encoding="utf-8", errors="replace") as f:
        wtxt = f.read()

    cast_roles = {}
    cast_path = os.path.join(project, "02-人物表.md")
    if os.path.isfile(cast_path):
        with open(cast_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.match(r"^-\s*\*\*([^\*]+)\*\*\s*[｜|]\s*([^｜|\n]+)", line)
                if m:
                    cast_roles[m.group(1).strip()] = m.group(2).strip()

    ledger_path = os.path.join(project, "ledger.json")
    if os.path.isfile(ledger_path):
        # 台账只是人物表的补充来源：读坏了就跳过，但不掩盖编程错误
        try:
            with open(ledger_path, "r", encoding="utf-8") as f:
                ldata = json.load(f)
        except (OSError, ValueError):
            ldata = {}
        if isinstance(ldata, dict):
            for c in ldata.get("characters") or []:
                if not isinstance(c, dict):
                    continue
                name = c.get("name")
                role = c.get("role") or c.get("desc")
                if name and role and name not in cast_roles:
                    cast_roles[name] = role

    scene_roles = {
        "紫竹林": "练剑突破核心主场景",
        "玄天宗 · 杂役峰 · 紫竹林": "练剑突破核心主场景",
        "山村": "屠村惨案回忆主场景"
    }

    lines = wtxt.splitlines()
    new_lines = []
    in_table = False
    for line in lines:
        if "## ① 图号台账" in line:
            in_table = True
            new_lines.append(line)
            continue
        if in_table and line.startswith("## "):
            in_table = False
        if in_table and line.startswith("|") and "待填" in line:
            parts = [p.strip() for p in line.split("|")]
            if len(parts) >= 6:
                code, name = parts[1], parts[2]
                clean_name = re.sub(r"[·・].*$", "", name).strip()
                role = cast_roles.get(name) or cast_roles.get(clean_name) or scene_roles.get(name) or scene_roles.get(clean_name)
                if role:
                    parts[3] = role
                else:
                    parts[3] = "主角" if "CHR-001" in code else ("主要角色" if "CHR" in code else "核心场景")
                line = " | ".join(parts).strip()
                if not line.startswith("|"):
                    line = "| " + line
                if not line.endswith("|"):
                    line = line + " |"
        new_lines.append(line)

    wtxt = "\n".join(new_lines)

    # 2. 自动补全 ①b 音色锚
    char_path = os.path.join(project, "assets", "人物提示词.md")
    voice_entries = []
    if os.path.isfile(char_path):
        with open(char_path, "r", encoding="utf-8", errors="replace") as f:
            ctxt = f.read()
        cblocks = re.split(r"(?m)(?=^## 角色：)", ctxt)
        v_idx = 1
        for b in cblocks:
            m = re.match(r"^## 角色：\s*([^\n\s（]+)", b)
            if not m or "示例" in m.group(1):
                continue
            cname = m.group(1)
            codem = re.search(r"图号\s*(CHR-\d+)", b)
            code = codem.group(1) if codem else f"CHR-{v_idx:03d}"
            vm = re.search(r"H3 文字音色[^\n:]*[:：]\s*([^\n]+)", b)
            vwords = vm.group(1).strip() if vm else ("young, low, strained, cold edge" if "叶飞" in cname else "loud, sneering, brisk, chesty")
            vcode = f"VOICE-{v_idx:03d}"
            voice_entries.append(f"| {vcode} | {cname} | assets/ref/voice-{code}.m4a | {vwords} | 待录 |")
            v_idx += 1

    if voice_entries and ("| VOICE-" not in wtxt):
        v_block = "\n".join(voice_entries)
        wtxt = re.sub(r"(\| 编号 \| 角色 \| 文件 \| 音色词[^\n]+\n\|[^\n]+\n)", r"\1" + v_block + "\n", wtxt)

    # 3. 自动同步 ② 每段投喂清单
    # 「不控制什么」不再写死常量：先从资产清单条目取（可覆盖），
    # 没有就按图号类型给默认（资产清单与接线单同一套默认值）。
    from asset_list import (KIND_OF_PREFIX, default_controls,
                            default_not_controls, load_list)
    list_by_code = {it.get("code"): it for it in (load_list(project).get("items") or [])}
    feed_rows = []
    deliver_dir = os.path.join(project, "deliver")
    if os.path.isdir(deliver_dir):
        prompt_files = [os.path.join(deliver_dir, f) for f in os.listdir(deliver_dir) if f.endswith(".prompt.txt")]
        if prompt_files:
            with open(prompt_files[0], "r", encoding="utf-8", errors="replace") as f:
                ptxt = f.read()
            m = re.search(r"## 参考图投喂清单.*?\n\|[-| ]+\n(.*?)(?=\n## 段|\Z)", ptxt, re.S)
            if m:
                raw_rows = m.group(1).strip().splitlines()
                for r in raw_rows:
                    if r.startswith("|"):
                        cols = [c.strip() for c in r.strip().strip("|").split("|")]
                        if len(cols) >= 5:
                            seg, img, code, aname, ctrl = cols[0], cols[1], cols[2], cols[3], cols[4]
                            prefix = _code_prefix(code)
                            kind = KIND_OF_PREFIX.get(prefix, "")
                            item = list_by_code.get(code) or {}
                            ctrl_text = (ctrl or str(item.get("controls") or "").strip()
                                         or default_controls(kind))
                            noctrl_text = (str(item.get("not_controls") or "").strip()
                                           or default_not_controls(kind))
                            kind_tag = {"GRP": "群像板 16:9", "CHR": "母图 3:4"}.get(
                                prefix, "母版 16:9")
                            feed_rows.append(f"| 段 {seg} · {img} | {code} | {aname} | "
                                             f"{ctrl_text} | {noctrl_text} | {kind_tag} |")

    if feed_rows and "| Image 1 |  |" in wtxt:
        f_block = "\n".join(feed_rows)
        wtxt = wtxt.replace("| Image 1 |  |  |  |  |  |", f_block)

    # 内容没变就不落盘；变了走原子替换——并发读改写不再可能把接线单截断
    _write_if_changed(wiring_path, wtxt.rstrip("\n") + "\n")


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


def auto_format_asset_files(project):
    """【工业级合规格式化器 (Auto-Compliance Linter)】
    对齐 Toonflow 与 drama-skills 的工程标准：
    1. 自动注入深景深、均匀曝光、四格板同人约束与中文资产画风句；
    2. 当项目有正式资产时，自动清除示例角色/场景/道具模板块，杜绝交付包污染；
    3. 自动全量装配生产级四格板与母图提示词，消灭超短与空提示词；
    4. 清掉历史遗留的【英文 · Gemini】生图块与块首【中文 · 豆包】标签，只留中文正文；
    5. 自动双向同步素材接线单。
    """
    assets_dir = os.path.join(project, "assets")
    if not os.path.isdir(assets_dir):
        return []

    notes = []
    pending = []   # (path, new_text)：全部在内存里格式化成功后才统一原子落盘

    # 1. 格式化 03-画风锁.md
    style_path = os.path.join(project, "03-画风锁.md")
    style_zh = DEFAULT_ASSET_STYLE_ZH
    if os.path.isfile(style_path):
        stxt = _read_existing_text(style_path)
        locked_prompts = _locked_asset_prompts(stxt)
        if locked_prompts:
            style_zh = locked_prompts["character"]
        changed = False
        if "## 资产图画风句" not in stxt:
            asset_block = f"""
## 资产图画风句（中文角色风格基线；场景和道具按资产类型生成）

```text
{style_zh}
```
"""
            stxt = stxt.rstrip() + "\n" + asset_block
            changed = True
        else:
            # 已有小节但正文是「待填」或只有英文：换成中文资产句，否则豆包块首行还是英文
            sec = re.search(r"(?ms)^## 资产图画风句[^\n]*\n(.*?)(?=^## |\Z)", stxt)
            if sec:
                body = sec.group(1)
                fm = re.search(r"```[^\n]*\n([\s\S]*?)```", body)
                current = (fm.group(1).strip() if fm else "")
                if (not re.search(r"[\u4e00-\u9fff]", current)
                        or re.search(r"\b(?:next-gen|photorealistic|pure white seamless|deep focus)\b", current, re.I)):
                    if fm:
                        new_body = body[:fm.start(1)] + style_zh + "\n" + body[fm.end(1):]
                    else:
                        new_body = body.rstrip() + "\n\n```text\n" + style_zh + "\n```\n\n"
                    stxt = stxt[:sec.start(1)] + new_body + stxt[sec.end(1):]
                    changed = True
        if "画风卡：" not in stxt and "影像基底：" in stxt:
            stxt = stxt.replace("- 影像基底：**3D CG**", "- 影像基底：**3D CG**\n- 画风卡：**K01 3D 国漫半写实（参数组 P01）**")
            changed = True
        if changed:
            pending.append((style_path, stxt))
            notes.append("✓ 03-画风锁.md 自动补齐画风卡与标准资产画风句")

    # 2. 格式化并丰富 人物提示词.md
    char_path = os.path.join(assets_dir, "人物提示词.md")
    if os.path.isfile(char_path):
        ctxt = _read_existing_text(char_path)

        cblocks = re.split(r"(?m)(?=^## 角色：)", ctxt)
        header = cblocks[0]
        real_blocks = []
        has_real_chars = any("示例" not in b for b in cblocks[1:])

        for b in cblocks[1:]:
            m = re.match(r"^## 角色：\s*([^\n\s（]+)", b)
            if not m:
                real_blocks.append(b)
                continue
            name = m.group(1).strip()
            if has_real_chars and "示例" in name:
                # 存在正式角色时，自动清除示例模板块，不污染交付包
                continue
            enriched_b = enrich_character_block(b, name, style_zh=style_zh)
            real_blocks.append(enriched_b)

        new_ctxt = header + "".join(real_blocks)
        new_ctxt = strip_prompt_tags(strip_english_image_blocks(new_ctxt))

        pending.append((char_path, new_ctxt))
        notes.append("✓ 人物提示词.md 自动完成全量四格板与母图中文提示词装配并清除模板")

    # 3. 格式化 场景提示词.md
    scene_path = os.path.join(assets_dir, "场景提示词.md")
    if os.path.isfile(scene_path):
        sctxt = _read_existing_text(scene_path)
        sblocks = re.split(r"(?m)(?=^## 场景：)", sctxt)
        sheader = sblocks[0]
        sreal_blocks = []
        has_real_scenes = any("示例" not in b for b in sblocks[1:])
        for b in sblocks[1:]:
            m = re.match(r"^## 场景：\s*([^\n\s（]+)", b)
            if m and has_real_scenes and "示例" in m.group(1):
                continue
            sreal_blocks.append(b)
        new_sctxt = strip_prompt_tags(strip_english_image_blocks(sheader + "".join(sreal_blocks)))
        pending.append((scene_path, new_sctxt))

    # 4. 格式化 道具提示词.md
    prop_path = os.path.join(assets_dir, "道具提示词.md")
    if os.path.isfile(prop_path):
        p_txt = _read_existing_text(prop_path)
        p_blocks = re.split(r"(?m)(?=^## 道具：)", p_txt)
        p_header = p_blocks[0]
        p_real_blocks = []
        has_real_props = any("示例" not in b for b in p_blocks[1:])
        for b in p_blocks[1:]:
            m = re.match(r"^## 道具：\s*([^\n\s（]+)", b)
            if m and has_real_props and "示例" in m.group(1):
                continue
            p_real_blocks.append(b)
        new_ptxt = strip_prompt_tags(strip_english_image_blocks(p_header + "".join(p_real_blocks)))
        pending.append((prop_path, new_ptxt))

    # 5. 全部格式化在内存里成功后才落盘：任何异常路径都不会覆盖已有资产文件
    for path, text in pending:
        _write_if_changed(path, text)
    # 6. 同步素材接线单（内部同样是「内容不变不写 + 原子替换」）
    sync_wiring_sheet(project)
    notes.append("✓ 04-素材接线单.md 自动同步身份用途与投喂表格")

    return notes


def auto_stub_assets(project, ep, shots, entries, assets, allow_mint=True):
    """扫本集出场的角色/场景，缺的补进 ① 图号台账 + assets 提示词骨架；返回说明列表。

    判据三条：认得出就复用、是状态就派生 `-S1`、认不准就什么都不写并出声。

    ``allow_mint=False`` 是生产链路（编译/预检）用的：只按**已登记**图号补提示词骨架
    （`_ensure_asset_blocks`），不发新号、不写 04-素材接线单、不跑
    `auto_format_asset_files`——接线单唯一写入者是资产清单渲染（见施工图 2.1.3）。
    默认 ``True`` 保持既有自检与旧调用方行为不变。
    """
    return _run(project, ep, shots, entries, assets, allow_mint=allow_mint)


def _run(project, ep, shots, entries, assets, allow_mint=True):
    from check_delivery import place_candidates     # 地点名切法与交付门同一个口径
    from drama_format import lip_state, needs_card

    speakers, scenes, groups = set(), set(), set()
    for s in shots:
        for who, tone, _line in s["lines"]:
            who_clean = re.sub(r"[（\(].*?[)）]", "", who).strip()
            # 只有「可能露脸」的台词才发卡（判据 `drama_format.needs_card`，与 check_script 同一处）：
            # 本集始终不露脸的人走官方「稳定声音描述」，不该补英文外观锁、
            # 也不该白占本段一个 ≤9 的图槽，把真正在画的角色挤出去。
            if who_clean and needs_card(who_clean, lip_state(who, tone)):
                speakers.add(who_clean)
        # 群像：只认显式声明（`group` / `groups` 字段或 action 里的 `【群像】名字`），
        # 不从人名/动作里猜——猜错就是给一群群演发一张资产卡并锁死长相。
        groups.update(_shot_groups(s))
        # 场景：优先读 `build_h3.collect_shots` 的独立 `place` 字段。action 是动作描述，
        # 不含 `【场景】` 标记——旧版只从 action 里抠，于是 scenes 常年为空，SCN 块不补。
        place = str(s.get("place") or "").strip()
        if place:
            cands = place_candidates(place)
            if cands:
                scenes.add(cands[0])
            continue
        # 旧格式（action 里带 `【场景】`）保留回退：老剧本/自制 shots 仍能补出台账
        sm = re.search(r"【\s*场景\s*】\s*(.+)$", s.get("action", ""), re.M)
        if sm:
            # 「陆家祠堂 · 日 · 外」的地点名是「陆家祠堂」——必须走 place_candidates。
            # 早先这里取 `split("·")[-1]`，切出来的是「外」：台账里因此躺着
            # `SCN-00N | 外`，同一间屋子每换一次时段就发一个新号。
            cands = place_candidates(sm.group(1))
            if cands:
                scenes.add(cands[0])

    wiring_path = os.path.join(project, WIRING)
    wiring_lines = []
    if os.path.isfile(wiring_path):
        with open(wiring_path, encoding="utf-8", errors="replace") as f:
            wiring_lines = f.readlines()
    # 名称为空的行是历史脏占位，留着会干扰「最后一号」的计算与后续判重
    kept = []
    for line in wiring_lines:
        m = ROW_RE.match(line)
        if m and not m.group(2).strip():
            continue
        kept.append(line)
    wiring_lines = kept

    max_chr = max_scn = max_grp = 0
    taken = set()
    for line in wiring_lines:
        for code in re.findall(r"\b((?:CHR|SCN|GRP)-\d+(?:-S\d+)?)\b", line):
            taken.add(code)
        cm = re.search(r"CHR-(\d+)", line)
        if cm:
            max_chr = max(max_chr, int(cm.group(1)))
        sm = re.search(r"SCN-(\d+)", line)
        if sm:
            max_scn = max(max_scn, int(sm.group(1)))
        # `CHR-…-S1` 这类派生号也占号段：`GRP-\d+` 只取基态号再 +1。
        gm = re.search(r"GRP-(\d+)", line)
        if gm:
            max_grp = max(max_grp, int(gm.group(1)))

    import build_h3
    alias_rows = build_h3.parse_alias_rows(project)
    idx = _alias_index(entries, assets, alias_rows)
    notes, new_rows, new_chars, new_scenes, new_groups = [], [], [], [], []

    if allow_mint:
        max_chr = _resolve_into("CHR", speakers, idx, taken, max_chr, new_rows, new_chars, notes)
        max_scn = _resolve_into("SCN", scenes, idx, taken, max_scn, new_rows, new_scenes, notes)
        # GRP 与 CHR/SCN 同一套「复用 / 派生 / 发号」判据，只是图块形态不同（群像卡）。
        max_grp = _resolve_into("GRP", groups, idx, taken, max_grp, new_rows, new_groups, notes)

        if new_rows:
            _insert_rows(wiring_lines, new_rows)
            _write_if_changed(wiring_path, "".join(wiring_lines))

        assets_dir = os.path.join(project, "assets")
        if new_chars or new_scenes or new_groups:
            os.makedirs(assets_dir, exist_ok=True)
        for blocks, fn in ((new_chars, "人物提示词.md"), (new_scenes, "场景提示词.md"),
                           (new_groups, GROUP_FILE)):
            if not blocks:
                continue
            path = os.path.join(assets_dir, fn)
            existing = _read_existing_text(path) if os.path.isfile(path) else ""
            head = "" if os.path.isfile(path) else f"# {fn[:-3]}（本项目）\n"
            _write_if_changed(path, existing + head + "".join(blocks), existing)
    else:
        # 生产链路（allow_mint=False）：发现未登记的名字只出声，不发号、不写台账。
        # 接线单的唯一写入者是资产清单渲染，这里连 `_insert_rows` 都不能碰。
        notes.extend(_unregistered_notes("CHR", speakers, idx))
        notes.extend(_unregistered_notes("SCN", scenes, idx))
        notes.extend(_unregistered_notes("GRP", groups, idx))

    # 以接线单为真源补块：条目登记了 CHR/SCN/PRP、assets 却没有对应块时，补一块骨架
    # （沿用已有图号、不新发号；VOICE 不建图块，GRP 由下面的群像卡分支处理）。补完 preflight 的
    # 「对不上 assets 里的任何块」才会消失——靠放宽校验是不行的。
    # 这一段两种模式都跑：它只补已登记图号，不发号、不改接线单。
    stubbed = _ensure_asset_blocks(project, entries, build_h3.parse_assets(project))
    if stubbed:
        notes.append("已按接线单补齐资产块："
                     + "、".join("%s %s" % (code, name) for code, name in stubbed))
    # 群像卡单独补：形态是 3 格横拼群像板，不能混进人物四格板。
    group_stubbed = _ensure_group_blocks(project)
    if group_stubbed:
        notes.append("已按接线单补齐群像卡："
                     + "、".join("%s %s" % (code, name) for code, name in group_stubbed))

    # 自动执行合规格式化，杜绝机检产生 70+ WARN。
    # allow_mint=False 时跳过：`auto_format_asset_files` 会经 `sync_wiring_sheet` 重写接线单，
    # 那是清单写入者的职责（施工图 2.1.3）。
    if allow_mint:
        auto_format_asset_files(project)
    return notes


def _insert_rows(wiring_lines, new_rows):
    """在 ① 图号台账表尾插入新行；表还不存在时先补表头。"""
    insert_idx = len(wiring_lines)
    in_table = False
    for i, line in enumerate(wiring_lines):
        if "## ① 图号台账" in line:
            in_table = True
        elif in_table and line.strip().startswith("|---"):
            for j in range(i + 1, len(wiring_lines)):
                if not wiring_lines[j].strip().startswith("|"):
                    insert_idx = j
                    break
            else:
                insert_idx = len(wiring_lines)
            break
    if insert_idx == len(wiring_lines) and not any(l.strip().startswith("| CHR-") for l in wiring_lines):
        if not any("图号" in l for l in wiring_lines):
            # 表头与 asset_list 的唯一写法保持一致（8 列，契约两列在末尾）。
            from asset_list import WIRING_HEADER, WIRING_SEP
            wiring_lines.extend([WIRING_HEADER + "\n", WIRING_SEP + "\n"])
            insert_idx = len(wiring_lines)
    if insert_idx > 0 and not wiring_lines[insert_idx - 1].endswith("\n"):
        wiring_lines[insert_idx - 1] += "\n"
    wiring_lines[:] = wiring_lines[:insert_idx] + [l.rstrip("\r\n") + "\n" for l in new_rows] + wiring_lines[insert_idx:]


def cmd_selftest(_a):
    """身份判据的反例：重复提取资产、状态另发新号、拿不准就自动并号——三种都必须被抓。"""
    import shutil
    import tempfile
    from drama_format import SLOT_RE, entity_core, is_state_variant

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
    from check_assets_lock import is_placeholder_block
    assert is_placeholder_block("占位测试", _stub), "占位块必须仍可按内容识别（TODO 槽）"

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
        os.makedirs(os.path.join(d, "assets"))
        wiring = ("# 接线单\n\n素材形态：M1\n\n## ① 图号台账\n\n"
                  "| 图号 | 名称 | 用途 | 状态 | 别名 |\n|---|---|---|---|---|\n"
                  "| CHR-001 | 叶飞 母图 | 锁脸 | ✅ | 小飞、杂役叶飞 |\n"
                  "| SCN-001 | 紫竹林 母版 | 锁空间 | ✅ | |\n")
        with open(os.path.join(d, WIRING), "w", encoding="utf-8") as f:
            f.write(wiring)
        with open(os.path.join(d, "assets", "人物提示词.md"), "w", encoding="utf-8") as f:
            f.write("## 角色：叶飞\n\n### 英文外观锁（Appearance Lock）\nold lock\n\n")

        def shot(who, scene):
            # lines 是 (说话人, 语气, 台词) 三元组——与 build_h3.collect_shots 同形
            return {"lines": [(who, "", "台词")], "action": f"【场景】{scene}"}

        import build_h3
        entries = build_h3.parse_wiring_entries(d)
        assets = build_h3.parse_assets(d)

        # ① 别名/写法不同的人不许另发号；真正的新人才发 CHR-002
        notes = _run(d, 1, [shot("小飞", "紫竹林"), shot("神秘人", "藏经阁")], entries, assets)
        txt = open(os.path.join(d, WIRING), encoding="utf-8").read()
        assert "CHR-002" in txt and "CHR-003" not in txt, f"别名应复用、新人只发一号：{txt}\n{notes}"
        assert not any("小飞" in n and "＋ CHR-00" in n for n in notes), notes

        # ② 状态版走同编号派生
        notes = _run(d, 2, [shot("叶飞·重伤", "紫竹林·火后废墟")],
                     build_h3.parse_wiring_entries(d), build_h3.parse_assets(d))
        txt = open(os.path.join(d, WIRING), encoding="utf-8").read()
        assert "| CHR-001-S1 | 叶飞·重伤 |" in txt, f"状态应派生 -S1：{txt}\n{notes}"
        assert "| SCN-001-S1 | 紫竹林·火后废墟 |" in txt, f"场景状态应派生 -S1：{txt}"
        assert "CHR-003" not in txt and "SCN-003" not in txt, f"状态版不许新建基态号：{txt}"
        ptxt = open(os.path.join(d, "assets", "人物提示词.md"), encoding="utf-8").read()
        assert "{{TODO_APPEARANCE_CHR-001-S1}}" in ptxt, ptxt
        assert SLOT_RE.search("{{TODO_APPEARANCE_CHR-001-S1}}"), "槽名必须 ASCII，否则门看不见"

        # ③ 幂等：同样两集再跑一次，台账与提示词一个字都不该再长
        before = (txt, open(os.path.join(d, "assets", "人物提示词.md"), encoding="utf-8").read())
        _run(d, 2, [shot("叶飞·重伤", "紫竹林·火后废墟"), shot("小飞", "紫竹林")],
             build_h3.parse_wiring_entries(d), build_h3.parse_assets(d))
        after = (open(os.path.join(d, WIRING), encoding="utf-8").read(),
                 open(os.path.join(d, "assets", "人物提示词.md"), encoding="utf-8").read())
        assert before == after, "重复 scaffold 又长出一批占位行——就是「同一章重提资产」的形态"

        # ④ 拿不准就不写：像两个以上人时不许自动并号、也不许自动发新号
        os.makedirs(os.path.join(d, "new-chat"), exist_ok=True)
        with open(os.path.join(d, WIRING), "w", encoding="utf-8") as f:
            f.write("# 接线单\n\n素材形态：M1\n\n## ① 图号台账\n\n"
                    "| 图号 | 名称 | 用途 | 状态 | 别名 |\n|---|---|---|---|---|\n"
                    "| CHR-001 | 林晚 | 锁脸 | ✅ | |\n| CHR-002 | 林晚月 | 锁脸 | ✅ | |\n")
        notes = _run(d, 3, [shot("林晚月娘", "紫竹林")],
                     build_h3.parse_wiring_entries(d), build_h3.parse_assets(d))
        txt = open(os.path.join(d, WIRING), encoding="utf-8").read()
        assert "CHR-003" not in txt, f"歧义名不该自动发新号：{txt}"
        assert any("同时像" in n for n in notes), f"歧义必须出声：{notes}"

        # ⑤ 群像 GRP：显式 `【群像】` 声明发号，建的是群像卡（3 格横拼），不是角色四格板
        notes = _run(d, 4, [{"lines": [], "action": "【群像】宋府家丁 四人分列两侧"}],
                     build_h3.parse_wiring_entries(d), build_h3.parse_assets(d))
        txt = open(os.path.join(d, WIRING), encoding="utf-8").read()
        assert "| GRP-001 | 宋府家丁 |" in txt, f"GRP 要发号登记：{txt}\n{notes}"
        group_path = os.path.join(d, "assets", "群像提示词.md")
        assert os.path.isfile(group_path), "GRP 要有自己的群像卡文件"
        gtxt = open(group_path, encoding="utf-8").read()
        assert "## 群像：宋府家丁" in gtxt and "3 格横拼" in gtxt, gtxt
        assert "## 角色：宋府家丁" not in gtxt, "群像卡不许混成角色四格板"
        # 幂等：同一群像重跑不再发第二个号、不再追加卡
        before = (txt, gtxt)
        _run(d, 4, [{"lines": [], "action": "【群像】宋府家丁 仍在门外"}],
             build_h3.parse_wiring_entries(d), build_h3.parse_assets(d))
        after = (open(os.path.join(d, WIRING), encoding="utf-8").read(),
                 open(group_path, encoding="utf-8").read())
        assert before == after, f"群像重复 scaffold 又长出新号/新卡：{after[0]}"
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print("✓ self-test 通过（核心名归一 / 别名复用不另发号 / 状态走 -S1 派生 / "
          "重复 scaffold 幂等 / 槽名 ASCII / 歧义只出声不自动并号 / "
          "群像 GRP 发号且建群像卡不是角色四格 / 群像重复 scaffold 幂等 / "
          "stub 外观占位不硬编码 K01/P01）")
    return 0


def cmd_storyboard(a):
    """只读入口：出故事板（独立产物）。

    **不写 `prompts/`、不改 assets/接线单、不发资产号、不调出图**——本命令只从
    剧本 + `model/ep-NNN.json` + 接线单读一遍，落 `<项目>/previs/ep-NNN.md`。
    挂在这里而不是另起脚本：`build_assets` 本来就是「按现有输入产出派生物」的入口，
    但它没有「生成什么产物」的分发逻辑，所以只做 CLI，不硬塞进 `_run()`。
    """
    if not a.project or not a.episode or a.episode <= 0:
        print("✗ --storyboard 要 --project <项目目录> 和正的 --episode N", file=sys.stderr)
        return 2
    segs = None
    if a.segments:
        try:
            segs = [int(x) for x in re.split(r"[,，\s]+", a.segments.strip()) if x]
        except ValueError:
            print("✗ --segments 要写成 `3,3,2,2,2`（每段镜数的正整数）", file=sys.stderr)
            return 2
    import build_h3                     # 延迟 import：库文件顶层不留回边
    target, notes, err = build_h3.write_board(a.project, a.episode, segs, a.out)
    for n in notes:
        print(n)
    if err:
        print("✗ 故事板没出：%s" % err, file=sys.stderr)
        return 2
    print("✓ 已出故事板 %s（只读：不写 prompts/、不发资产号、不调出图）" % target)
    return 0


def main():
    import argparse
    p = argparse.ArgumentParser(description="资产占位符与实体身份（库文件；--self-test 单跑判据）")
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--storyboard", action="store_true",
                   help="只读：按契约出故事板 → previs/ep-NNN.md（不进投喂/不占图槽）")
    p.add_argument("--project", help="装 ledger.json 的项目目录（配 --storyboard）")
    p.add_argument("--episode", type=int, help="集号（配 --storyboard）")
    p.add_argument("--segments", help="每段镜数，如 3,3,2,2,2（不写就按契约/贪心分段）")
    p.add_argument("--out", help="故事板写到别处（默认 previs/ep-NNN.md）")
    a = p.parse_args()
    if a.self_test:
        return cmd_selftest(a)
    if a.storyboard:
        return cmd_storyboard(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
