#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_assets_lock.py — 资产锁：中英同源、比例单源、音色三元组、短锁预算

为什么需要这道门：长相是"写给人看的"，投喂是"发给模型的"。中文 10 项 + 服装 6 项
写在 `### 外观/服装` 里，真正投给 H3 的只有 `### 英文外观锁` 那一段——**中文写了、
英文没写，模型就看不见**；两边写了同一个数字但不一样（身高 165 / 170），模型就随机挑
一个。旧版没有任何机制核对这两侧，D7/D8/D9 正是这样漏出去的。

判据（全部无需模型）：
  A1 外观 10 项 / 服装 6 项齐全、编号连续（①..⑩ / ①..⑥）
  A2 英文锁覆盖 16 个类别：每类必须命中一个该类合法英文词（缺一类 = 模型看不见）
  A3 比例单源：同一块里身高/头身比/年龄不得出现两个不同值；中英年龄必须一致
  A4 短锁 ≤20 词且三段式（发型；骨相；服制主色）
  A5 音色三元组：音色 + 语速 + 交付气质（`Voice: …; …; …`）
  A6 场景必须有 `### H3 空间句`（镜头里要交代机位与光位，不能靠模型编）

用法：
    Web 资产页的「外观锁」自动检查，或 `verify_all` 调用纯函数 `run_gate(project)`。
    不再提供命令行入口。
"""
import difflib
import os
import re
import sys


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from studio_core.drama_format import ASSET_BLOCK_RE   # noqa: E402  标题词单源（`## 角色/群像/场景/道具：X`）

SHORT_LOCK_MAX_WORDS = 20
FACE_ITEMS = 10
COSTUME_ITEMS = 6
CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩"

# 16 个类别 → 合法英文词（命中任意一个即算"英文侧写了这一类"）。
# 这张表就是"中英同源"的可执行定义：中文写了哪一类，英文锁里就必须有对应词。
CATEGORY_EN = [
    ("脸型骨相", r"\b(face|facial|jawline|cheekbones?|chin)\b"),
    ("眉形", r"\b(eyebrows?|brows?)\b"),
    ("眼型", r"\b(eye(s|\s+shape|\s+socket)?)\b"),
    ("瞳色", r"\b(irises?|pupils?|eyes?)\b"),
    ("鼻梁", r"\bnose\b"),
    ("唇形", r"\b(lips?|lip\s+peaks?)\b"),
    ("下颌线", r"\b(jaw(line)?|chin)\b"),
    ("耳廓", r"\bears?\b"),
    ("标志性特征", r"\b(mole|scar|birthmark|freckles?|dimple|tattoo|notch|burn\s+mark|"
                  r"scabbard|hilt|emblem|sigil|earring|pin|mark|veins?|streak|bruise|"
                  r"wrinkle|callus|blind|limp|bandage|cane|wheelchair|signature)\b"),
    ("肤色", r"\bskin\b"),
    ("服装主色", r"\b(robe|dress|coat|gown|jacket|shirt|tunic|hanfu|cloak|trousers|"
                r"skirt|garment|outfit|attire|clothes|clothing|armor|armour|shorts?)\b"),
    ("材质", r"\b(silk|brocade|cotton|linen|wool|leather|satin|gauze|hemp|damask|"
              r"fabric|cloth|canvas|velvet|metal|steel|iron|fur|felt)\b"),
    ("层次", r"\b(layer(s|ed)?|single-layer|double-layer|over|under|sash|belt|inner|outer|waist|collar|sleeve)\b"),
    ("纹样", r"\b(embroidery|embroidered|pattern(ed)?|motif|jacquard|cloud|trim|"
              r"stitch(ed|ing)?|weave|woven|stripe[ds]?|plain|solid|unadorned|border|hem)\b"),
    ("配饰", r"\b(hairpin|crown|hook|pendant|jade|ring|bracelet|sash|buckle|necklace|"
              r"accessor(y|ies)|rope|tag|cord|belt|pouch|charm|talisman|sheath|scabbard|ornament|boots?)\b"),
    ("磨损", r"\b(frayed|worn|scuffed|patched|cracked|faded|tarnished|threadbare|"
              r"wear|clean|intact|pristine|unworn|neatly|scorch(ed)?|stain(s|ed)?|torn|tears?|mud|dirty|ragged|blood-stained)\b"),
]

VOICE_TIMBRE = r"\b(low|high|deep|bright|rough|smooth|clear|hoarse|husky|soft|cold|dry|warm|thin|nasal|gravelly)\b"
VOICE_PACE = r"\b(pace|measured|brisk|slow|quick|unhurried|clipped|even|rapid|deliberate)\b"

GROUP_KIND = "群像"
GROUP_FILE = "群像提示词.md"

# 群像卡的 7 个必填字段（顺序与 `build_assets._stub_group` 的骨架逐字对齐：
# 门的字段名与骨架的字段名一旦分叉，用户照着骨架填完还照样 FAIL）。
GROUP_FIELDS = (
    ("①", "统一制式"),
    ("②", "年龄性别构成"),
    ("③", "体态身高带"),
    ("④", "可辨识度分级"),
    ("⑤", "数量与密度基准"),
    ("⑥", "场景绑定"),
    ("⑦", "状态轨迹"),
)
GROUP_HEADCOUNT_BAND = re.compile(r"\d+\s*(?:[~～]|[-–—]|至)\s*\d+\s*人")
# 「不刻个体五官」类声明：允许「不刻画 / 不绘制 / 不发明 / 无个体脸」四种写法，
# 但必须**落在群像板正文里**——这句话是防「下一段群演变脸」的唯一约束。
GROUP_NO_FACE = re.compile(r"不[刻画绘][^。\n]{0,16}?(?:五官|脸)|无个体(?:脸|五官)")
GROUP_RATIO = re.compile(r"16\s*[:：x×]\s*9")
GROUP_PLATE_HEAD = re.compile(r"(?m)^###\s*群像板")
BASELINE_MARK = "BASELINE-PLACEHOLDER"
NEUTRAL_MASTER_FORBIDDEN_RE = re.compile(r"杀意|赤红|红光|猩红|血瞳|红眼|泛红|赤瞳|发狠|冷笑|狞笑|咆哮|暴怒|持剑劈|剑芒|满脸鲜血|吐血")

NAME_H2 = ASSET_BLOCK_RE   # 标题词单源（角色/群像/场景/道具），本文件不再另拼一份
H3_HEAD = re.compile(r"(?m)^###\s*(.+?)\s*$")


def split_blocks(text):
    """→ [(种类, 名称, 块正文)]。按 `## 角色/场景/道具/群像：X` 切。"""
    heads = list(NAME_H2.finditer(text))
    out = []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        kind = m.group(0).lstrip("#").split("：")[0].split(":")[0].strip()
        out.append((kind, m.group(1), text[m.start():end]))
    return out


def section(block, kw):
    """块里 `### 含 kw` 的那一节正文（到下一个 ### 为止）。"""
    heads = list(H3_HEAD.finditer(block))
    for i, m in enumerate(heads):
        if kw in m.group(1):
            end = heads[i + 1].start() if i + 1 < len(heads) else len(block)
            return block[m.end():end].strip()
    return ""


def _items(body):
    """『① 脸型骨相：…』→ [(序号字, 标签, 值)]。"""
    out = []
    for ch in CIRCLED:
        m = re.search(re.escape(ch) + r"\s*([^：:\n]+)[：:]\s*([^\n]+)", body)
        if m:
            val = m.group(2)
            # 值可能一直延伸到本行末尾（含下一项前的空格分隔），截到下一个圈号
            nxt = re.search("[" + CIRCLED + "]", val)
            if nxt:
                val = val[:nxt.start()]
            out.append((ch, m.group(1).strip(), val.strip().rstrip("　 ")))
    return out


def _group_body(block):
    """群像卡的 ①~⑦ 写在正文里（不在 `### ` 小节内）：取「### 群像板」之前的全部内容。

    骨架里 7 字段是裸行、群像板提示词是 `###` 小节，所以不能像角色那样 `section(block, "外观")`
    找小节——那样 7 字段一条都读不到，门会把填好的卡全判成「缺 7 项」。
    """
    head = GROUP_PLATE_HEAD.search(block)
    return block[:head.start()] if head else block


def _check_group(name, block):
    """群像卡门（A8）：7 字段齐 + 不刻个体五官声明 + 人数带 + 16:9。

    群像卡锁的是「这群人长得一样」，不是某个人的脸：缺统一制式 → 每段群演换装；
    缺「不刻个体五官」→ 模型给群演发明个体脸，下一段就变脸（`props-and-crowd.md` §二）。
    """
    issues = []
    body = _group_body(block)
    items = _items(body)
    missing = [label for _ch, label in GROUP_FIELDS
               if not any(label in label_in_block for _ch2, label_in_block, _val in items)]
    if missing:
        issues.append(("A8", "FAIL",
                       "%s 的群像卡缺这 %d 项：%s。照抄正例：① 统一制式：灰布短打+黑腰带+"
                       "同色布帽（逐项写颜色/版型/配饰）② 年龄性别构成：25~40 岁男性为主，"
                       "混 1~2 名中年女性 ③ 体态身高带：170~180cm，体格偏壮 "
                       "④ 可辨识度分级：B 级（无个体脸）⑤ 数量与密度基准：同框 3~5 人，最多 10 人 "
                       "⑥ 场景绑定：SCN-002 宋府正厅 ⑦ 状态轨迹：无状态变化"
                       % (name, len(missing), "、".join(missing))))
    if not any(GROUP_HEADCOUNT_BAND.search(val) for _ch, _label, val in items):
        issues.append(("A8", "FAIL",
                       "%s 的群像卡没有人数带：⑤ 数量与密度基准要写区间（如「同框 3~5 人，最多 10 人」），"
                       "只写「若干人」等于没锁人数" % name))
    if not GROUP_NO_FACE.search(section(block, "群像板") or block):
        issues.append(("A8", "FAIL",
                       "%s 的群像板没有「不刻个体五官」声明：在 `### 群像板提示词` 里写一句"
                       "「合影与远景格不刻画个体五官」，否则模型会给群演发明个体脸、下一段换脸" % name))
    if not GROUP_RATIO.search(block):
        issues.append(("A8", "FAIL",
                       "%s 的群像板没写 16:9：群像卡是 16:9 · 2048×1152 · 3 格横拼"
                       "（制式特写 / 3~5 人合影 / 远景群像），画幅不写死会被出成 1:1 方图" % name))
    return issues


def check_block(kind, name, block):
    if BASELINE_MARK in block:
        return [("A9", "FAIL",
                "%s（%s）是基线占位：未配置模型时只标记占位，不伪造外观/服装/音色/场景句；"
                "禁止出图、出分镜或编译视频提示词" % (name, kind))]
    issues = []
    lock = section(block, "英文外观锁")
    short = section(block, "短锁")
    voice = section(block, "音色句")

    if kind == GROUP_KIND:
        return _check_group(name, block)

    if kind == "角色":
        hit = NEUTRAL_MASTER_FORBIDDEN_RE.search(section(block, "母图"))
        if hit:
            issues.append(("A10", "FAIL", "%s 的角色母图提示词含瞬时情绪/战斗动作或血污词汇（%s），必须从中性母图剥离至状态图或分镜" % (name, hit.group(0))))
        if re.search(r"（(?:玄幻|古风|现代|按块|按锚)[^）\n]*$", block, re.M):
            issues.append(("A10", "WARN", "%s 的发型锚含未闭合规则括号残片" % name))
        face = _items(section(block, "外观"))
        wear = _items(section(block, "服装"))
        # A1
        if len(face) != FACE_ITEMS:
            issues.append(("A1", "FAIL", "%s 的外观项有 %d 条（要 %d）" % (name, len(face), FACE_ITEMS)))
        if len(wear) != COSTUME_ITEMS:
            issues.append(("A1", "FAIL", "%s 的服装项有 %d 条（要 %d）"
                           % (name, len(wear), COSTUME_ITEMS)))
        if not lock:
            issues.append(("A2", "FAIL", "%s 缺 `### 英文外观锁`：中文写了 16 项，投给模型的却是空的" % name))
            return issues
        # A2 覆盖 16 类
        missing = [label for label, pat in CATEGORY_EN if not re.search(pat, lock, re.I)]
        if missing:
            issues.append(("A2", "FAIL", "%s 的英文锁没覆盖这 %d 类：%s"
                           % (name, len(missing), "、".join(missing))))
        # A2b 英文锁只能是英文：名字用拼音，混进汉字会一路漏进 H3 提示词
        cjk = re.findall(r"[\u4e00-\u9fa5]", lock)
        if cjk:
            issues.append(("A2", "FAIL", "%s 的英文锁里有 %d 个汉字（%s…）——这段会原样进 H3 提示词，"
                           "名字必须写拼音" % (name, len(cjk), "".join(cjk[:6]))))
        # A4 短锁
        if not short:
            issues.append(("A4", "FAIL", "%s 缺 `### 短锁`：同章后续段只能整段复述全锁" % name))
        else:
            words = len(short.split())
            if words > SHORT_LOCK_MAX_WORDS:
                issues.append(("A4", "WARN", "%s 的短锁 %d 词（预算 ≤%d）"
                               % (name, words, SHORT_LOCK_MAX_WORDS)))
            if short.count(";") < 2:
                issues.append(("A4", "WARN", "%s 的短锁不是三段式（发型；骨相；服制主色）" % name))
        # A5 音色
        if not voice:
            issues.append(("A5", "FAIL", "%s 缺 `### H3 音色句`：台词没有音色依据，交付语只能瞎写" % name))
        else:
            parts = [p for p in re.split(r"[;；]", voice) if p.strip()]
            if len(parts) < 3:
                issues.append(("A5", "WARN", "%s 的音色句只有 %d 段（音色/语速/气质三段）"
                               % (name, len(parts))))
            if not re.search(VOICE_TIMBRE, voice, re.I):
                issues.append(("A5", "FAIL", "%s 的音色句没有音色词（low/rough/clear…）" % name))
            if not re.search(VOICE_PACE, voice, re.I):
                issues.append(("A5", "FAIL", "%s 的音色句没有语速（pace/measured/brisk…）" % name))
        # A3 比例单源：同一块里同一个量不得有两个值；中英年龄一致
        heights = set(re.findall(r"身高约?\s*(\d{2,3})\s*cm", block))
        if len(heights) > 1:
            issues.append(("A3", "FAIL", "%s 的身高在块内出现 %d 个值：%s——模型会随机挑一个"
                           % (name, len(heights), "/".join(sorted(heights)))))
        eh = set(re.findall(r"(\d{2,3})\s*cm", lock))
        if heights and eh and not heights & eh:
            issues.append(("A3", "FAIL", "%s 中文身高 %s cm，英文锁写 %s——两侧必须同一个数"
                           % (name, "/".join(sorted(heights)), "/".join(sorted(eh)))))
        ratios = set(re.findall(r"头身比\s*([\d.]+)", block))
        if len(ratios) > 1:
            issues.append(("A3", "FAIL", "%s 的头身比有 %d 个值：%s"
                           % (name, len(ratios), "/".join(sorted(ratios)))))
        ages_cn = set(re.findall(r"(\d{1,2})\s*岁", block))
        ages_en = set(re.findall(r"(\d{1,2})-year-old", lock))
        if ages_cn and ages_en and not ages_cn & ages_en:
            issues.append(("A3", "FAIL", "%s 中文年龄 %s，英文锁写 %s 岁"
                           % (name, "/".join(sorted(ages_cn)), "/".join(sorted(ages_en)))))
        if len(ages_cn) > 1:
            issues.append(("A3", "FAIL", "%s 块内出现多个年龄：%s"
                           % (name, "/".join(sorted(ages_cn)))))
    else:
        # 场景：空间句要有方位/结构锚点；道具：只要形制句
        space = section(block, "空间句") or section(block, "形制句")
        if not space:
            issues.append(("A6", "FAIL", "%s（%s）缺 `### H3 空间句`/`### H3 形制句`"
                           % (name, kind)))
        elif kind == "场景" and not re.search(
                r"\b(left|right|cent(er|re)|east|west|north|south|inner|outer|above|below|"
                r"behind|in front|beside|wall|floor|ceiling|window|door)\b", space, re.I):
            issues.append(("A6", "WARN",
                           "%s 的空间句缺少方位或结构锚点（如左/右、墙、门、窗）" % name))
        if kind == "场景":
            master = section(block, "母图提示词") or section(block, "母版提示词") or section(block, "母图")
            if master:
                if re.search(r"纯白无缝背景|角色资产采用|主体展示画面", master, re.I):
                    issues.append(("A10", "FAIL",
                                   "%s 的场景母图混入了角色资产/纯白展示句式：场景母版要拍空间，"
                                   "不能按白底角色卡出图" % name))
                if re.search(r"浅景深|shallow depth of field", master, re.I):
                    issues.append(("A10", "WARN",
                                   "%s 的场景母图包含「浅景深」：场景母版应为深景深以锁定空间固定陈设" % name))
                if not re.search(r"无人|no people", master, re.I):
                    issues.append(("A10", "WARN",
                                   "%s 的场景母图未声明「无人/no people」：场景母版必须是绝对空场" % name))
        elif kind == "道具":
            # 旧稿（金样例）只有「提示词 / H3 形制句」，没有 4 字段结构：
            # 缺结构不是 A11 的判据，交给 A6/A1 既有门；只有新结构才查唯一识别点。
            if "### 形态与材质" in block:
                unique = re.search(r"唯一识别点[^\n：:]*[：:]\s*([^\n]+)", block)
                unique_text = (unique.group(1) if unique else "").strip()
                if (not unique_text
                        or "刻有专属印记与标志" in unique_text
                        or "符合剧情设定" in unique_text
                        or "待定" in unique_text):
                    issues.append(("A11", "FAIL",
                                   "%s 的道具唯一识别点还是通用占位（%s）：必须写清材质/断口/"
                                   "铭文/尺寸参照，否则模型每章都会换一把" % (name, unique_text or "空")))
    return issues


def check_text(text, source=""):
    issues = []
    blocks = split_blocks(text)
    if not blocks:
        return [("A0", "FAIL", "%s 里一个 `## 角色/场景/道具/群像：` 都没有，资产文件是空壳"
                 % (source or "资产文件"))]
    for kind, name, block in blocks:
        issues.extend(check_block(kind, name, block))
    return issues


PLACEHOLDER_NAME = re.compile(r"(示例|照它填|占位|xxx)", re.I)
PLACEHOLDER_MARK = "{{TODO_"


def is_placeholder_block(name, block):
    """模板块 / 骨架块：内容里还有 ``{{TODO_`` 占位符，或标题仍是「示例/照它填」模板。

    骨架块只能靠**内容**识别，不能靠标题「（待填）」：
    用户把占位符逐条换成真实内容后，标题往往来不及改——按标题判会把已填好的块继续跳过。
    """
    return PLACEHOLDER_MARK in block or bool(PLACEHOLDER_NAME.search(name))


def _similarity(a, b):
    a = re.sub(r"\s+", " ", str(a or "")).strip()
    b = re.sub(r"\s+", " ", str(b or "")).strip()
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _character_fingerprint(block, names):
    """角色区分性指纹：外观 10 项 / 服装 6 项 / 英文锁（去掉名字前缀）/ 音色。"""
    face = " ".join(value for _ch, _label, value in _items(section(block, "外观")))
    wear = " ".join(value for _ch, _label, value in _items(section(block, "服装")))
    lock = re.sub(r"^[^:：]{1,48}[:：]", "", section(block, "英文外观锁").strip())
    voice = section(block, "音色句")
    cleaned = []
    for value in (face, wear, lock, voice):
        for name in names:
            value = value.replace(name, "")
        cleaned.append(value)
    return tuple(cleaned)


def _check_character_uniqueness(characters):
    """角色区分性门（A9）：换了名字但外观/服装/英文锁几乎相同 = 克隆人。

    阈值不是「美学判断」，而是「两个不同角色是否还能被观众/模型区分」：
    - 外观 ≥97%，或外观 ≥92% 且服装 ≥85%，或英文锁 ≥95% 且外观 ≥85% → FAIL；
    - 外观 ≥85%，或服装 ≥90% 且英文锁 ≥85% → WARN。
    同卵双胞胎/制服群像属于显式例外，需要在资产卡里写清「与 X 的差异点」，
    本门只看文本，不替用户猜设定。
    """
    issues = []
    for i in range(len(characters)):
        for j in range(i + 1, len(characters)):
            name_a, block_a = characters[i]
            name_b, block_b = characters[j]
            names = (name_a, name_b)
            face_a, wear_a, lock_a, voice_a = _character_fingerprint(block_a, names)
            face_b, wear_b, lock_b, voice_b = _character_fingerprint(block_b, names)
            face_r = _similarity(face_a, face_b)
            wear_r = _similarity(wear_a, wear_b)
            lock_r = _similarity(lock_a, lock_b)
            voice_r = _similarity(voice_a, voice_b)
            detail = ("外观 %.0f%% / 服装 %.0f%% / 英文锁 %.0f%% / 音色 %.0f%%"
                      % (face_r * 100, wear_r * 100, lock_r * 100, voice_r * 100))
            if ((face_r >= 0.97)
                    or (face_r >= 0.92 and wear_r >= 0.85)
                    or (lock_r >= 0.95 and face_r >= 0.85)):
                issues.append(("A9", "FAIL",
                               "角色 %s 与 %s 高度同质（%s）：这不是两个角色，是同一个人的克隆。"
                               "补唯一识别点（疤/痣/骨相差异/发型/服装形制/音色），"
                               "或明确写成同卵双胞胎并逐项列出差异" % (name_a, name_b, detail)))
            elif face_r >= 0.85 or (wear_r >= 0.90 and lock_r >= 0.85):
                issues.append(("A9", "WARN",
                               "角色 %s 与 %s 外观偏同质（%s）：至少拉开一项骨相/发型/"
                               "标志特征/服装形制" % (name_a, name_b, detail)))
    return issues


def _check_scene_uniqueness(scenes):
    """场景区分性门（A10）：三个场景共用一句空间句 = 模型会在三个地点之间漂移。"""
    issues = []
    for i in range(len(scenes)):
        for j in range(i + 1, len(scenes)):
            name_a, block_a = scenes[i]
            name_b, block_b = scenes[j]
            space_r = _similarity(section(block_a, "空间句"), section(block_b, "空间句"))
            if space_r >= 0.95:
                issues.append(("A10", "FAIL",
                               "场景 %s 与 %s 的 H3 空间句几乎相同（%.0f%%）："
                               "必须写各自的固定建筑/陈设/方位锚点，否则模型会把两个地点拍成同一个"
                               % (name_a, name_b, space_r * 100)))
    return issues


def _check_prop_uniqueness(props):
    """道具区分性门（A11）：多件道具的唯一识别点相同 = 模型每章换一把。"""
    issues = []
    for i in range(len(props)):
        for j in range(i + 1, len(props)):
            name_a, block_a = props[i]
            name_b, block_b = props[j]
            unique_a = section(block_a, "形态与材质")
            unique_b = section(block_b, "形态与材质")
            unique_r = _similarity(unique_a, unique_b)
            if unique_r >= 0.95:
                issues.append(("A11", "FAIL",
                               "道具 %s 与 %s 的形态/材质/唯一识别点几乎相同（%.0f%%）："
                               "至少写清材质、断口、铭文、尺寸参照中的三项差异"
                               % (name_a, name_b, unique_r * 100)))
    return issues


KIND_CN = {"character": "角色", "scene": "场景", "prop": "道具", "group": "群像"}
ASSET_FILES = ("人物提示词.md", "场景提示词.md", "道具提示词.md", GROUP_FILE)


def check_chapter_assets(project, chapter):
    """本章资产就绪门：优先读 registry v2 + `asset_render.render_asset_block` 内存块，兼容未迁移项目。"""
    from studio_core import asset_render, asset_store, asset_timeline

    try:
        target_chapter = int(chapter)
    except (TypeError, ValueError):
        return [("A0", "FAIL", "章号非法：%r" % (chapter,))]

    reg = asset_store.load_registry(project, strict=False)
    if reg.identities:
        apps = asset_timeline.appearances_for(project, target_chapter, registry=reg)
        used_eids = {lk.entity_id for lk, _s in apps}
        if not used_eids:
            used_eids = {
                lk.entity_id
                for lk in reg.looks.values()
                if int(lk.from_point.chapter) <= target_chapter and lk.status == "active"
            }
        issues = []
        selected = []
        for eid in sorted(used_eids):
            ident = reg.identities.get(eid)
            if not ident or ident.merged_into or ident.kind == "voice" or ident.no_portrait:
                continue
            kind_cn = KIND_CN.get(ident.kind, "")
            if not kind_cn:
                continue
            block = asset_render.render_asset_block(project, ident, registry=reg)
            fn = asset_render.PROMPT_FILENAME_BY_KIND.get(ident.kind, kind_cn)
            if BASELINE_MARK in block:
                issues.append(("A9", "FAIL", "%s：%s（%s）是基线占位：未配置模型时只标记占位，"
                               "不伪造外观/服装/音色/场景句；禁止出分镜/出片"
                               % (fn, ident.canonical_name, kind_cn)))
                continue
            if is_placeholder_block(ident.canonical_name, block):
                issues.append(("A9", "FAIL", "%s：%s（%s）还是模板占位，尚未完成；禁止出分镜/出片"
                               % (fn, ident.canonical_name, kind_cn)))
                continue
            for code_n, level, msg in check_block(kind_cn, ident.canonical_name, block):
                issues.append((code_n, level, "%s：%s" % (fn, msg)))
            selected.append((kind_cn, ident.canonical_name, block))

        characters = [(name, block) for kind, name, block in selected if kind == "角色"]
        scenes = [(name, block) for kind, name, block in selected if kind == "场景"]
        props = [(name, block) for kind, name, block in selected if kind == "道具"]
        for code_n, level, msg in (_check_character_uniqueness(characters)
                                   + _check_scene_uniqueness(scenes)
                                   + _check_prop_uniqueness(props)):
            issues.append((code_n, level, msg))
        return issues

    # registry 为空时跳过该检查：不回退读 02/04/提示词 MD。
    return []


def check_project(project):
    from studio_core import asset_prompt_kernel, asset_render, asset_store

    out, err = [], ""
    total = 0
    reg = asset_store.load_registry(project, strict=False)
    if os.path.isfile(asset_store.registry_path(project)) or reg.identities:
        by_kind: dict[str, list[tuple[str, str, str]]] = {}
        for eid in sorted(reg.identities.keys()):
            ident = reg.identities[eid]
            if ident.merged_into or ident.status != "active" or ident.kind == "voice" or ident.no_portrait:
                continue
            kind = ident.kind
            kind_cn = KIND_CN.get(kind, "")
            if not kind_cn:
                continue
            pl = ident.prompt_locks
            if pl:
                blockers = asset_prompt_kernel.compile_blockers(pl)
                if blockers:
                    out.append(("G1", "FAIL", "%s（%s）编译结论未通过：%s；禁止出图/编译"
                                % (ident.canonical_name, kind_cn, "；".join(blockers))))
            fn = asset_render.PROMPT_FILENAME_BY_KIND.get(kind, kind_cn)
            block = asset_render.render_asset_block(project, ident, registry=reg)
            by_kind.setdefault(fn, []).append((kind_cn, ident.canonical_name, block))

        for fn, blocks in by_kind.items():
            real, placeholders, baseline = [], [], []
            for kind, name, block in blocks:
                if BASELINE_MARK in block:
                    baseline.append((kind, name, block))
                elif is_placeholder_block(name, block):
                    placeholders.append(name)
                else:
                    real.append((kind, name, block))
            for kind, name, _block in baseline:
                out.append(("A9", "FAIL", "%s：%s（%s）是基线占位："
                            "未配置模型时只标记占位，不伪造外观/服装/音色/场景句；"
                            "禁止出图、出分镜或编译视频提示词" % (fn, name, kind)))
            if not real:
                if baseline:
                    continue
                if fn == GROUP_FILE:
                    continue
                out.append(("A7", "WARN", "%s：只有模板占位（%s），还没有真条目"
                            % (fn, "、".join(placeholders))))
                continue
            total += 1
            for kind, name, block in real:
                for code, level, msg in check_block(kind, name, block):
                    out.append((code, level, "%s：%s" % (fn, msg)))
            characters = [(name, block) for kind, name, block in real if kind == "角色"]
            scenes = [(name, block) for kind, name, block in real if kind == "场景"]
            props = [(name, block) for kind, name, block in real if kind == "道具"]
            for code, level, msg in (_check_character_uniqueness(characters)
                                     + _check_scene_uniqueness(scenes)
                                     + _check_prop_uniqueness(props)):
                out.append((code, level, "%s：%s" % (fn, msg)))
        if not total:
            err = "registry 里的角色/场景/道具/群像 prompt_locks 尚未填好"
        return out, err

    # 遗留黄金样例（无 .asset_list.json）只读回退
    for fn in asset_render.LEGACY_MD_FILES:
        path = os.path.join(project, "assets", fn)
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if not text.strip():
            continue
        blocks = split_blocks(text)
        if not blocks:
            continue
        real, placeholders, baseline = [], [], []
        for kind, name, block in blocks:
            if BASELINE_MARK in block:
                baseline.append((kind, name, block))
            elif is_placeholder_block(name, block):
                placeholders.append(name)
            else:
                real.append((kind, name, block))
        for kind, name, _block in baseline:
            out.append(("A9", "FAIL", "%s：%s（%s）是基线占位："
                        "未配置模型时只标记占位，不伪造外观/服装/音色/场景句；"
                        "禁止出图、出分镜或编译视频提示词" % (fn, name, kind)))
        if not real:
            if baseline:
                continue
            if fn == GROUP_FILE:
                continue
            out.append(("A7", "WARN", "%s：只有模板占位（%s），还没有真条目"
                        % (fn, "、".join(placeholders))))
            continue
        total += 1
        for kind, name, block in real:
            for code, level, msg in check_block(kind, name, block):
                out.append((code, level, "%s：%s" % (fn, msg)))
        characters = [(name, block) for kind, name, block in real if kind == "角色"]
        scenes = [(name, block) for kind, name, block in real if kind == "场景"]
        props = [(name, block) for kind, name, block in real if kind == "道具"]
        for code, level, msg in (_check_character_uniqueness(characters)
                                 + _check_scene_uniqueness(scenes)
                                 + _check_prop_uniqueness(props)):
            out.append((code, level, "%s：%s" % (fn, msg)))
    if not total:
        err = "assets/ 里还没有填好的角色/场景/道具/群像条目"
    return out, err


def run_gate(project):
    """门禁纯函数：返回 (退出码, 输出文本)，不解析 argv。"""
    issues, err = check_project(project)
    lines = []
    if err:
        lines.append("△ " + err)
        # 不提前返回：只有占位/基线占位时，A9 FAIL 仍然要落成非零退出码。
    # v4：资产锁只查卡不查图，必须并跑图片清单门禁，避免 0 FAIL 假绿。
    try:
        from studio_core import check_ref_manifest as _ref
        _ri = _ref.check_manifest(project)
        for _lv, _rule, _msg in _ri:
            if _lv == "FAIL":
                issues.append((_rule, "FAIL", _msg))
            elif _lv == "WARN":
                issues.append((_rule, "WARN", _msg))
    except Exception as _e:
        issues.append(("REF", "WARN", "ref_manifest 门禁未运行：%s" % _e))
    fails = [i for i in issues if i[1] == "FAIL"]
    for code, level, msg in issues:
        lines.append("%s %s %s" % ("✗" if level == "FAIL" else "△", code, msg))
    lines.append("%s FAIL %d · WARN %d" % ("✓" if not fails else "✗", len(fails),
                                           len(issues) - len(fails)))
    return (1 if fails else 0), "\n".join(lines)


def _selftest():
    good = """# 资产
## 角色：甲
### 外观 10 项
① 脸型骨相：瓜子脸，下颌线清晰　② 眉形：细长眉　③ 眼型：杏眼
④ 瞳色：深黑　⑤ 鼻梁：挺直　⑥ 唇形：薄唇
⑦ 下颌线：清晰　⑧ 耳廓：贴颅　⑨ 标志性特征：左眉尾一颗小痣　⑩ 肤色：冷白
### 服装 6 项
① 主色：月白长裙　② 材质：棉麻　③ 层次：外裙/里衣/腰带
④ 纹样：袖口暗纹　⑤ 配饰：木簪　⑥ 磨损：袖口起毛
### 体型锚
身高约 165cm。头身比 7。
### 英文外观锁（Appearance Lock）
Jia: a 26-year-old Chinese woman, oval face with a defined jawline, thin brows, almond eyes, deep black irises, straight nose, thin pale lips, close-set ears, a small mole at the end of her left brow, cool pale skin; moon-white cross-collar long dress, cotton-linen, outer robe over inner garment with a waist sash, dark embroidered cuffs, wooden hairpin, slightly frayed cuffs.
### 短锁
Jia: low black bun; oval face; moon-white cross-collar robe.
### H3 音色句
Voice: low and dry; speaks at a measured pace; blunt.
### 年龄锚 26 岁
"""
    assert not check_text(good), check_text(good)          # 正例必须全绿
    # 英文锁漏掉「耳廓」→ A2（中文写了 16 类，英文侧看不见就等于没写）
    bad = good.replace("close-set ears", "trimmed sideburns").replace("ears", "sideburns")
    assert any(c == "A2" for c, _l, _m in check_text(bad)), "英文锁漏一类必须被抓"
    # 中英身高不一致 → A3（英文锁也写了 cm，就必须是同一个数）
    assert any(c == "A3" for c, _l, _m in check_text(
        good.replace("cool pale skin", "cool pale skin, 170cm tall"))), \
        "中文 165 / 英文 170 必须被抓"
    assert any(c == "A3" for c, _l, _m in check_text(good + "\n### 备注\n身高约 170cm\n")), \
        "块内两个身高值必须被抓"
    assert any(c == "A3" for c, _l, _m in check_text(good.replace("26-year-old", "31-year-old"))), \
        "年龄中英不一致必须被抓"
    # 英文锁混进汉字 → A2（名字要拼音，否则汉字会漏进 H3 提示词）
    assert any(c == "A2" and "汉字" in m for c, _l, m in check_text(
        good.replace("Jia: a 26-year-old", "甲: a 26-year-old"))), "英文锁里出现汉字必须被抓"
    # 短锁超预算 → A4
    long_short = good.replace("Jia: low black bun; oval face; moon-white cross-collar robe.",
                              "Jia: " + " ".join(["word"] * 25) + "; a; b.")
    assert any(c == "A4" for c, _l, _m in check_text(long_short)), "短锁超 20 词必须被抓"
    # 音色缺语速 → A5
    assert any(c == "A5" for c, _l, _m in check_text(
        good.replace("speaks at a measured pace", "sounds good"))), "缺语速必须被抓"
    # 外观项缺一条 → A1
    assert any(c == "A1" for c, _l, _m in check_text(
        good.replace("⑩ 肤色：冷白", ""))), "外观项不足 10 条必须被抓"
    # 场景缺空间句 → A6
    assert any(c == "A6" for c, _l, _m in check_text("## 场景：堂\n### 母图\n平光\n")), \
        "场景缺空间句必须被抓"

    # ── A8 群像卡（本段在既有 A1~A6 断言之后执行，不影响它们的失败位置） ──
    group_good = """## 群像：宋府家丁

> 图号 GRP-001 ｜ 群像卡 B 级 ｜ 画风：同 `03-画风锁.md` STYLE 块

【群像资产 GRP-001】宋府家丁

① 统一制式：灰布短打+黑腰带+同色布帽
② 年龄性别构成：25~40 岁男性为主，混 1~2 名中年女性
③ 体态身高带：170~180cm，体格偏壮
④ 可辨识度分级：B 级
⑤ 数量与密度基准：同框 4~6 人，最多 10 人
⑥ 场景绑定：SCN-002 宋府正厅
⑦ 状态轨迹：无状态变化

### 群像板提示词（16:9 · 2048×1152 · 3 格横拼）

```text
群像定妆板，3 格横向并排：左格制式细节特写、中格 3~5 人合影、右格远景群像；
16:9 横构图，2048×1152，50mm 无畸变，深景深；
合影与远景格不刻画个体五官，只保留统一制式与配色；画面里禁止出现主角；
零文字、零标签、零水印。
```
"""
    assert not check_text(group_good, GROUP_FILE), check_text(group_good, GROUP_FILE)
    # 缺「不刻个体五官」声明 → A8（模型会给群演发明个体脸，下一段换脸）
    no_face = group_good.replace("合影与远景格不刻画个体五官", "合影与远景格保留统一制式")
    assert any(c == "A8" and "不刻个体五官" in m for c, _l, m in check_text(no_face)), \
        "群像板缺「不刻个体五官」声明必须被抓"
    # 缺人数带 → A8（只写「若干人」等于没锁人数）
    no_band = group_good.replace("同框 4~6 人，最多 10 人", "人数按剧情需要")
    assert any(c == "A8" and "人数带" in m for c, _l, m in check_text(no_band)), \
        "群像卡缺人数带必须被抓"
    # 缺 16:9 → A8
    no_ratio = group_good.replace("16:9 · 2048×1152 · 3 格横拼", "2048×1152 · 3 格横拼") \
                          .replace("16:9 横构图", "横构图")
    assert any(c == "A8" and "16:9" in m for c, _l, m in check_text(no_ratio)), \
        "群像卡缺 16:9 必须被抓"
    # 7 字段缺一条 → A8，且文案点名缺哪项
    assert any(c == "A8" and "统一制式" in m for c, _l, m in check_text(
        group_good.replace("① 统一制式：灰布短打+黑腰带+同色布帽\n", ""))), \
        "群像卡缺字段必须被抓并点名"

    # 骨架块（内容仍含 {{TODO_）→ check_project 跳过不报；旧项目无群像文件 → 零新增
    import shutil
    import tempfile
    root = tempfile.mkdtemp(prefix="assets-lock-group-")
    try:
        assets = os.path.join(root, "assets")
        os.makedirs(assets)
        with open(os.path.join(assets, "人物提示词.md"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(good)
        assert not check_project(root)[0], check_project(root)[0]   # 旧项目：无群像文件，零新增
        skeleton = ("## 群像：宋府家丁\n\n"
                    "① 统一制式：待填（逐项写颜色/版型/配饰）\n"
                    "② 年龄性别构成：待填\n"
                    "### 群像板提示词（16:9 · 2048×1152 · 3 格横拼）\n\n"
                    "```text\n群像定妆板…\n{{TODO_GROUP_GRP-001}}\n```\n")
        with open(os.path.join(assets, GROUP_FILE), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("# 群像提示词\n" + skeleton)
        assert not check_project(root)[0], check_project(root)[0]   # 骨架块跳过，不报 A8 也不报 A7
        # 真块 + 骨架块共存：只判真块，且消息按 群像提示词.md 归属
        with open(os.path.join(assets, GROUP_FILE), "a", encoding="utf-8", newline="\n") as fh:
            fh.write("\n" + group_good)
        assert not check_project(root)[0], check_project(root)[0]
        with open(os.path.join(assets, GROUP_FILE), "a", encoding="utf-8", newline="\n") as fh:
            fh.write("\n" + no_face)
        issues = check_project(root)[0]
        assert any(msg.startswith(GROUP_FILE + "：") and "不刻个体五官" in msg
                   for _c, _l, msg in issues), \
            "群像块的问题必须归属到 群像提示词.md"
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print("✓ check_assets_lock.py 自检通过（A1/A2/A3/A4/A5/A6/A8 反例全部命中；"
          "群像骨架跳过、旧项目零新增、群像消息归属 群像提示词.md）")
    return 0
