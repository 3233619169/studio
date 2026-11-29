#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cast_lock.py — 选角身份记录（一张脸的唯一真源）+ 三份成品的渲染器 + 四条选角判据

为什么要有这个文件
------------------
`assets/人物提示词.md` 里同一个人有两份成品（豆包中文生图块、H3 英文外观锁），
过去全靠模型手抄两遍。手抄的两个后果都在这轮被用户抓到：

1. **脸被画成外国人**。英文外观锁里逐个器官写「high cheekbones / deep-set eyes / sharply
   defined jawline」——这些词在训练集里挂在西方人像照片簇上，写得越细越像欧美脸；
   而 `Chinese man` 说的是国籍不是长相，模型不会从中反推出骨相。真正压得住的是
   **族裔簇显式落在最前 + L1 垫图**；反漂移禁止项是**给人逐章核对的账**，不是投喂句
   （挂着「禁」的词根照样被当画面词读——见下面 L3 与 `caption_leaks`）。
2. **成品互相漂移**。改外观要改两处，漏一处就是「四格板一张脸、H3 锁另一张脸」。

所以这里把身份收成**一条记录**，两份成品都是它的函数：
`ledger.json` 的 `characters[].cast` 是唯一真源，渲染器出文本，判据查结构。
判据只查结构（簇与簇矛不矛盾、特征配额超没超、卡司两两分不分得开），
不查词藻——词藻的好坏要靠 `references/casting-evidence.md` 里的实测证据说话。

杠杆顺序（越靠前越有效，写提示词时也按这个顺序落纸）：
    L1 参考图 / 续跑句（官方 Nano Banana 没有 seed，一致性只有这条路）
    L2 族裔簇 + 画风卡（同一文化簇，别自相矛盾）
    L3 反漂移禁止项——**受众是作者与门，不是模型**：它写在 `### 身份记录（渲染自台账）`，
       逐章核对用；不进围栏里的成品块（2026-10-29 P1d 受众分层，`caption_leaks` 逐块拦）
    L4 逐器官列举（只用于角色之间的区分，配额 ≤3，写多了反而把脸拉进西方照片簇）

注（2026-10-28，官方口径核对后补）：**提示词用哪种语言，本身也是一根杠杆**。官方把 zh-CN
列在图像模型「为获得最佳性能，请使用以下语言」那张表里，所以中文块不是降级方案；
同一条记录实测中文块更贴国漫画风（`casting-evidence.md` 第 1 轮，非受控单点）。
L2 那条纪律因此不止管骨相：**任何**带强视觉簇的英文词（headband / weathered / plastic…）
都会把道具、材质、年龄往它自己的簇上带，判据 `DRIFT_EN_WORDS` 管的就是这一层。
"""

import json
import os
import re
import sys


from studio_core import prompt_grammar # noqa: E402  派生纪律唯一写法

# Windows GBK 控制台没有 ✓✗⚠⛔，重定向输出会 UnicodeEncodeError——统一转 UTF-8
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

FAIL, WARN = "FAIL", "WARN"

# ─── L2：族裔/文化簇词表（唯一一份）────────────────────────────────────
# 中英对照写死在这里，是为了让「种族锚」成为**必填槽**而不是模型临场发挥的形容词。
# 只列常用簇；用户写别的说法时走 CLUSTER_ALIAS 归一，归不出来就出 WARN，不猜。
CLUSTERS = {
    "cn": ("中国面孔（东亚汉族骨相）", "East Asian Chinese face"),
    "jp": ("日本面孔（东亚）", "Japanese East Asian face"),
    "kr": ("朝鲜半岛面孔（东亚）", "Korean East Asian face"),
    "sea": ("东南亚面孔", "Southeast Asian face"),
    "sa": ("南亚面孔", "South Asian face"),
    "me": ("中东面孔", "Middle Eastern face"),
    "af": ("非洲面孔", "African face"),
    "eu": ("欧洲面孔（白人骨相）", "European Caucasian face"),
    "la": ("拉丁美洲面孔", "Latin American face"),
}
CLUSTER_ALIAS = {
    "中国": "cn", "汉族": "cn", "唐人": "cn", "东亚": "cn", "国内": "cn", "中式": "cn",
    "日本": "jp", "大和": "jp", "韩国": "kr", "朝鲜": "kr",
    "东南亚": "sea", "泰国": "sea", "越南": "sea", "印尼": "sea", "菲律宾": "sea",
    "南亚": "sa", "印度": "sa", "巴基斯坦": "sa", "中东": "me", "阿拉伯": "me",
    "波斯": "me", "非洲": "af", "欧美": "eu", "欧洲": "eu", "白人": "eu",
    "高加索": "eu", "斯拉夫": "eu", "拉丁": "la", "拉美": "la", "墨西哥": "la",
}
# 画风卡的文化出身（style-cards.md §一：K01/K02/K03/K05 都是东亚原生的画风簇）。
# K04 真人写实话言体系是中立的——任何族裔都拍得出，但**必须**带族裔/骨相锚，
# 否则 photoreal 路径会被训练集里占多数的西方脸补平（style-cards.md §二 不变量）。
CARD_ORIGIN = {"K01": "东亚", "K02": "东亚", "K03": "东亚", "K05": "东亚", "K04": None}
CLUSTER_ORIGIN = {"cn": "东亚", "jp": "东亚", "kr": "东亚",
                  "sea": "其他", "sa": "其他", "me": "其他",
                  "af": "其他", "eu": "其他", "la": "其他"}

MARK_QUOTA = 3             # L4 逐器官列举的配额：超过就把脸推进西方照片簇，且区分度并不涨
DISTINCT_AXES = 3          # 主卡司两两之间至少差 3 根轴，否则观众认不出谁是谁
AXIS_KEYS = ("cluster", "sex", "age_band", "build", "hair")

# 记录里的槽。`req` = 缺了会出 WARN（不是 FAIL：老项目的台账没有这一段，得能续跑）。
SLOTS = (
    ("cluster", True, "种族锚"),
    ("sex", True, "性别锚"),
    ("age_band", True, "年龄锚"),
    ("build", True, "体型锚"),
    ("head_ratio", True, "头身比"),
    ("hair", True, "发型锚"),
    ("marks", True, "辨识特征"),
    ("wardrobe", True, "穿戴基线"),
    ("wardrobe_upper", False, "上装（母图档）"),
    # 神情（2026-10-29 P1e）：**只有写实定妆档读它**，四格板/母图/外观锁都不看这个槽——
    # 所以填它不会动到已经定稿的图。母图要当中性锁脸源，把情绪写进母图反而逐章锁死一个表情。
    ("expression", False, "神情"),
    ("anti_drift", True, "反漂移清单"),
)


# ─── 读取：从 ledger.json 的 characters[].cast 归一成记录 ───────────────

def resolve_cluster(text):
    """用户写法 → 簇码。归不出来返回 None（由调用方出 WARN，绝不猜一个塞进去）。"""
    s = re.sub(r"\s", "", str(text or ""))
    if not s:
        return None
    if s in CLUSTERS:
        return s
    for key in sorted(CLUSTER_ALIAS, key=len, reverse=True):
        if key in s:
            return CLUSTER_ALIAS[key]
    for key, (zh, _en) in CLUSTERS.items():
        if s in zh:
            return key
    return None


def cluster_words(code):
    """→ (中文写法, 英文写法)。簇码没落纸时返回两个空串，由渲染器插待填槽。"""
    return CLUSTERS.get(code, ("", ""))


def _as_list(v):
    if not v:
        return []
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    s = str(v).strip()
    return [p.strip() for p in re.split(r"[、，,;；\n]+", s) if p.strip()] if s else []


def _flat(v, sep="、"):
    """槽值 → 一句画面语言（`marks` 在台账里是数组，`str()` 会把 `['左眉尾疤']` 连方括号投进块里；
    口径与 `face_zh` 的 `g()` 一致：只有 list/tuple 才拼接，字符串原样保留、不按逗号二次拆碎）。"""
    if isinstance(v, (list, tuple)):
        return sep.join(_as_list(v))
    return str(v or "").strip()


def record(entry, code=None):
    """ledger.json 的一条 characters → 身份记录。老台账没有 `cast` 也能读（全空 → 渲染成待填）。"""
    if not isinstance(entry, dict):
        entry = {"name": str(entry)}
    raw = entry.get("cast") or entry.get("选角") or {}
    rec = {"name": str(entry.get("name") or "").strip(),
           "code": code or "",
           "evidence": str(entry.get("evidence") or entry.get("原文依据") or "").strip(),
           "voice": str(entry.get("voice") or raw.get("voice") or "").strip(),
           "voice_short": str(entry.get("voice_short") or raw.get("voice_short") or "").strip(),
           "pinyin": str(entry.get("pinyin") or raw.get("pinyin") or "").strip(),
           # 持久行为锁透传（不进 SLOTS：缺省不触发任何门禁检查）
           "behavior_cn": str(raw.get("behavior_cn") or entry.get("behavior_cn") or "").strip(),
           "behavior_en": str(raw.get("behavior_en") or entry.get("behavior_en") or "").strip(),
           "states": [], "lock_lang": "en"}
    for key, _req, _label in SLOTS:
        rec[key] = raw.get(key) if key in ("marks", "anti_drift") else raw.get(key, "")
    if isinstance(entry.get("states"), list):
        rec["states"] = entry["states"]
    if isinstance(raw.get("states"), list):
        rec["states"] = raw["states"]
    rec["cluster_code"] = resolve_cluster(rec.get("cluster"))
    # 英文外观锁不能靠机翻：自由文本四项（体型/发型/穿戴/辨识特征）只有作者给的英文镜像
    # 才准进 H3 英文外观锁——把中文糊进英文锁，H3 拿到的就是半中半英的正文。
    rec["cast_en"] = raw.get("en") if isinstance(raw.get("en"), dict) else {}
    return rec


def canonical_hash(value):
    """与 media_provenance.canonical_hash 同口径的规范 JSON SHA256。"""
    import hashlib
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def record_from_ledger(project, cast_ref):
    """只读 ledger.json 提取指定角色的选角记录（不读 registry，无循环依赖）。"""
    ref = str(cast_ref or "").strip()
    if not ref or not project:
        return None
    path = os.path.join(str(project), "ledger.json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    for entry in (data or {}).get("characters") or []:
        name = (entry.get("name") if isinstance(entry, dict) else str(entry)) or ""
        if name.strip() == ref:
            return record(entry)
    return None


def render_lock(project, identity, registry=None):
    """从 identity + ledger.cast + prompt_locks 渲染 `[Frozen]` 段英文外观/空间/形制锁。"""
    if isinstance(identity, dict):
        kind = str(identity.get("kind") or "character")
        base_code = str(identity.get("base_code") or "")
        cast_ref = identity.get("cast_ref")
        canon = str(identity.get("canonical_name") or "")
        pl = identity.get("prompt_locks") or {}
        gc = identity.get("group_count")
    else:
        kind = str(getattr(identity, "kind", "character"))
        base_code = str(getattr(identity, "base_code", ""))
        cast_ref = getattr(identity, "cast_ref", None)
        canon = str(getattr(identity, "canonical_name", ""))
        pl_obj = getattr(identity, "prompt_locks", None)
        pl = pl_obj.model_dump() if pl_obj is not None else {}
        gc_obj = getattr(identity, "group_count", None)
        gc = gc_obj.model_dump() if gc_obj is not None else None

    if kind == "voice":
        return str(pl.get("voice") or "").strip()

    parts = []
    if kind == "character":
        # Registry v2 的英文外观锁是当前真源；ledger.cast 只在没有 v2 锁时兜底，
        # 否则 H3 会继续引用旧的 17 岁 / 高马尾 / 佩剑身份。
        lock_fields = [
            str(pl.get(k) or "").strip()
            for k in ("outfit_detail", "silhouette", "face", "body", "outfit_form")
            if str(pl.get(k) or "").strip() and not re.search(r"[\u4e00-\u9fa5]", str(pl.get(k) or ""))
        ]
        if lock_fields:
            ascii_canon = canon if (canon and not re.search(r"[\u4e00-\u9fa5]", canon)) else ""
            joined = lock_fields[0]
            prefix = f"{ascii_canon}: " if (ascii_canon and not joined.lower().startswith(ascii_canon.lower())) else ""
            return prefix + joined
        rec = record_from_ledger(project, cast_ref) if cast_ref else None
        if rec and not is_empty(rec):
            en_rendered = lock_en(rec, base_code)
            if en_rendered and "{{TODO_" not in en_rendered:
                return en_rendered
        return ""

    if kind == "group":
        group_fields = [
            str(pl.get(k) or "").strip()
            for k in ("silhouette", "outfit_form", "outfit_detail", "body", "hair", "face")
            if str(pl.get(k) or "").strip()
        ]
        if gc and isinstance(gc, dict):
            group_fields.append(f"group count {gc.get('script', 2)} ({gc.get('sample', '')})".strip())
        return "; ".join(group_fields)

    # scene / prop
    fields = [
        str(pl.get(k) or "").strip()
        for k in ("silhouette", "outfit_form", "outfit_detail", "body", "face")
        if str(pl.get(k) or "").strip()
    ]
    return "; ".join(fields)


def load(project):
    """→ (记录列表, 问题列表)。台账缺失/损坏时返回空列表 + 一条 WARN，绝不让交付门崩。"""
    path = os.path.join(project, "ledger.json")
    if not os.path.isfile(path):
        return [], []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        return [], [(WARN, f"选角：ledger.json 读不出来（{type(e).__name__}）——"
                           f"身份记录这一层没核对，先修台账再投图")]
    entries = data.get("characters") or []
    codes = wiring_codes(project)
    recs = []
    for e in entries:
        name = e.get("name") if isinstance(e, dict) else str(e)
        recs.append(record(e, code=codes.get(str(name or "").strip(), "")))
    return recs, []


def wiring_codes(project):
    """归名核心 → base_code：只读 `.asset_list.json` v2（不再读 04-素材接线单.md）。"""
    from studio_core.drama_format import entity_core

    out = {}
    reg_path = os.path.join(str(project or ""), "assets", ".asset_list.json")
    if not os.path.isfile(reg_path):
        return out
    try:
        with open(reg_path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return out
    if not isinstance(raw, dict) or raw.get("version") != 2:
        return out
    for ident in (raw.get("identities") or {}).values():
        if not isinstance(ident, dict) or ident.get("merged_into"):
            continue
        code = str(ident.get("base_code") or "").strip()
        canon = str(ident.get("canonical_name") or "").strip()
        if not code:
            continue
        if canon:
            core = entity_core(canon)
            if core:
                out.setdefault(core, code)
            out.setdefault(canon, code)
        for nm in ident.get("names") or []:
            if isinstance(nm, dict) and nm.get("confirmed") and nm.get("text"):
                txt = str(nm["text"]).strip()
                out.setdefault(txt, code)
                c = entity_core(txt)
                if c:
                    out.setdefault(c, code)
    return out


def style_card(project):
    """→ (卡号 K0x 或 "", 英文资产句, 中文资产句)。判据要知道画风簇出身，渲染器要逐字贴画风句。

    「资产图画风句」小节写**一段**则两块共用；写**两段**则含汉字的那段进豆包块。
    2026-10-28 用户实测点名：共用英文那段时，投豆包的中文提示词首行整段是英文——
    所以中文生图块只取中文那句（没有中文句时退回英文，但 `build_assets` 会自动补中文句）。
    """
    from studio_core import check_delivery as D
    text = _read(os.path.join(project, "03-画风锁.md"))
    if not text:
        return "", "", ""
    ok, val = D.field_value(text, "画风卡")
    card = ""
    cm = re.search(r"\bK\s*(\d{2})\b", val or "", re.I)
    if cm:
        card = f"K{cm.group(1)}"
    head = D.ASSET_HEAD_RE.search(text)
    if not head:
        return card, "", ""
    section = text[head.end():]
    stop = re.search(r"^#{1,6}\s", section, re.M)
    if stop:
        section = section[:stop.start()]
    fences = [f.strip() for f in re.findall(r"```[^\n]*\n(.*?)```", section, re.S) if f.strip()]
    if not fences:
        return card, "", ""
    en = next((f for f in fences if not CJK_RE.search(f)), "")
    zh = next((f for f in fences if CJK_RE.search(f)), "")
    return card, en or fences[0], zh or fences[0]


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


# ─── 判据：只查结构（簇矛不矛盾 / 槽与数字 / 特征配额 / 状态不变集 / 镜像与簇污染词 / 两两区分）
# 消息一律以「选角：」开头（gate_waivers 的 `delivery.casting` 靠它命中），
# 需要更细的码时在消息里带上「辨识轴」「漂移清单」这些关键词。

def _digit_needed(v):
    return not re.search(r"\d", str(v or ""))


def check_record(rec, card=""):
    """一条记录的结构性判据。缺槽只 WARN——老项目要能续跑。"""
    issues = []
    who = rec.get("name") or rec.get("code") or "（无名角色）"
    cc = rec.get("cluster_code")

    # ① FAIL：画风簇与选角簇来自不同文化。K01/K02/K03/K05 是东亚原生画风，
    #    配欧美/非洲/中东脸等于自己跟自己打架——正向词压不住，出图必花。
    #    K04 真人写实的出身值是 None = 文化中立（任何族裔都拍得出，但必须写死族裔锚）。
    if card and cc:
        if card not in CARD_ORIGIN:
            issues.append((WARN, f"选角：「{who}」的画风卡 {card} 不在文化出身表里——"
                                 f"判据没法核对簇是否矛盾，补 CARD_ORIGIN 或改回 K01~K05"))
        elif CARD_ORIGIN[card] == "东亚" and CLUSTER_ORIGIN.get(cc) != "东亚":
            zh, _en = cluster_words(cc)
            issues.append((FAIL, f"选角：「{who}」的种族锚「{zh}」与画风卡 {card}（东亚原生画风簇）"
                                 f"来自不同文化——两套词在模型里互相拉扯，脸和材质都会漂。"
                                 f"要么把画风卡换成 K04 真人写实（文化中立，但必须写死族裔骨相），"
                                 f"要么把角色改成东亚面孔；改台账 characters[].cast.cluster，别改图"))
    if card == "K04" and not str(rec.get("cluster") or "").strip():
        issues.append((FAIL, f"选角：「{who}」用 K04 真人写实却没写种族锚——"
                             f"photoreal 路径没有族裔锚时会被训练集里占多数的西方脸补平，"
                             f"这是「生成的都是外国人」最直接的一条成因。"
                             f"补 characters[].cast.cluster（如「中国面孔（东亚汉族骨相）」）"))
    if str(rec.get("cluster") or "").strip() and not cc:
        issues.append((WARN, f"选角：「{who}」的种族锚「{rec['cluster']}」不在词表里——"
                             f"判据认不出它属于哪个文化簇，跨文化矛盾这道 FAIL 就查不到。"
                             f"照 CLUSTERS 的写法落纸（如「中国面孔（东亚汉族骨相）」）"))

    # ② WARN：必填槽缺失 / 写了但没数字。数字这条抄上游 C26c 的口径——
    #    「青年/高大」这类概括模型没法复述，跨章必然被自我发挥。
    miss = []
    for key, req, label in SLOTS:
        if not req:
            continue
        v = rec.get(key)
        if v in (None, "", []):
            miss.append(label)
            continue
        if key == "age_band" and _digit_needed(v):
            issues.append((WARN, f"选角：「{who}」年龄锚「{v}」没有数字——"
                                 f"写年龄段（如 24~28 岁），「年轻/中年」模型不复述、跨章改脸"))
        if key == "build" and _digit_needed(v):
            issues.append((WARN, f"选角：「{who}」体型锚「{v}」没有数字——"
                                 f"写「178cm 精瘦」这种可复述的写法，「高大/健壮」是空话"))
    if miss:
        issues.append((WARN, f"选角：「{who}」缺 {'、'.join(miss)}——"
                             f"三份成品都从这条记录渲染，缺一项就是三处同时缺；"
                             f"补 ledger.json 的 characters[].cast，别去资产文件里手补"))

    # ③ WARN：辨识特征超配额。L4 是区分用的杠杆，不是越细越像本人——
    #    逐项列到十项时，英文器官词会把脸拉进西方照片簇。
    marks = _as_list(rec.get("marks"))
    if len(marks) > MARK_QUOTA:
        issues.append((WARN, f"选角：「{who}」辨识特征写了 {len(marks)} 项，超过配额 {MARK_QUOTA}"
                             f"（{'、'.join(marks)}）——逐器官罗列越多，英文词越把脸往西方照片簇带，"
                             f"区分度却不涨。只留观众一眼认人的那几项，其余交给种族锚 + 发型锚 + 穿戴基线"))

    # ④ WARN：状态版没声明「哪些绝不变」。上游换装模板的核心句就是「保持脸型五官肤色不变，只改 X」；
    #    不写不变集，模型会做加法（头上一个头盔 + 手里一个头盔）。
    for st in rec.get("states") or []:
        if not isinstance(st, dict):
            continue
        label = str(st.get("label") or st.get("状态") or "").strip()
        if not label:
            issues.append((WARN, f"选角：「{who}」有一条状态记录没写 label——"
                                 f"分镜引用不到它，等于没登记"))
        elif not _as_list(st.get("unchanged") or st.get("不变")):
            issues.append((WARN, f"选角：「{who}」状态「{label}」没声明不变集（unchanged）——"
                                 f"状态版要靠「绝不变：脸型五官/肤色/发色发长/服装形制」这句话兜底，"
                                 f"漏了模型会叠加而不是替换"))

    # ⑤ WARN：中文槽填了、英文镜像没填。渲染器不会把中文抄进英文外观锁，所以锁会一直
    #    停在待填槽——不点名的话，人要等到装配 H3 才发现锁是空的。
    if not is_empty(rec):
        _parts, gap = en_parts(rec)
        if gap:
            issues.append((WARN, f"选角：「{who}」的英文镜像缺 {'、'.join(gap)}——"
                                 f"H3 英文外观锁这一版只能给待填槽。"
                                 f"补 ledger.json 的 characters[].cast.en（build/hair/wardrobe/marks 四项；"
                                 f"`wardrobe_upper` 只有中文槽填了才要求镜像；"
                                 f"族裔、年龄数字、性别、头身比由渲染器从中文槽确定性推导，不用重复写）"))

    # ⑤b WARN：穿戴基线里全是下半身的词，却没给母图档的 `wardrobe_upper`。
    #     母图是半身幅，模型为了画裤子与鞋会把镜头拉远（shuohao `core.mjs:177-182` 实测：
    #     一致性清单带上全部服装和四个细节，大头照出成了半身；细节图列了整套衣服，8/8 失败）。
    #     取层是**加槽不改写**：`wardrobe` 仍是整份穿戴（四格板与英文外观锁照旧用它），
    #     `wardrobe_upper` 只给母图——老项目一条不动也不会有任何成品变化，只是门会提醒。
    up = str(rec.get("wardrobe_upper") or "").strip()
    wr = str(rec.get("wardrobe") or "").strip()
    if wr and not up:
        hit = LOWER_BODY_RE.findall(wr)
        if hit:
            issues.append((WARN, f"选角：「{who}」穿戴基线里写了下装/鞋（{'、'.join(sorted(set(hit)))}），"
                                 f"但没给 characters[].cast.wardrobe_upper——母图是半身幅（55-65% 高、"
                                 f"脸部占上三分之一），把整件袍裙裤鞋复述进母图块，模型会为了画它们把镜头拉远。"
                                 f"改：补一句只含上半身可见项的 `wardrobe_upper`（连同英文镜像 cast.en.wardrobe_upper），"
                                 f"`wardrobe` 整份不动，四格板与外观锁照旧用它"))

    # ⑤c WARN：写实定妆档的神情给了中文、没给英文镜像（2026-10-29 P1e）。
    #     这一档中英必须同序同信息；缺镜像时英文块退回默认神情，两块就不是一个表情了。
    #     它**不进** `OPTIONAL_EN_SLOTS`：那个元组会喂给 `en_parts` 的 missing，
    #     一旦缺项就把母图英文块与外观锁整段收成待填槽——一个只被追加档读的槽，
    #     不该有能力砸掉已定稿的主档成品。
    if str(rec.get("expression") or "").strip() and \
            not str((rec.get("cast_en") or {}).get("expression") or "").strip():
        issues.append((WARN, f"选角：「{who}」给了 `cast.expression`（神情）但没给 "
                             f"`cast.en.expression`——写实定妆档的英文块会退回默认神情，"
                             f"中英两块就不是同一个表情了。改：在 characters[].cast.en 补 "
                             f"`expression`（只影响这一档，母图与外观锁不动）"))

    # ⑥ WARN：英文镜像里的簇污染词。命中就点名，并给替代写法——只说「不许」模型不知道该写什么。
    en_src = rec.get("cast_en") or {}
    for key in EN_MIRROR_SLOTS:
        txt = str(en_src.get(key) or "")
        if not txt:
            continue
        for word, why, fix in DRIFT_EN_WORDS:
            if re.search(r"\b" + re.escape(word) + r"\b", txt, re.I):
                issues.append((WARN, f"选角：「{who}」英文镜像 {key} 里的「{word}」会带偏画面——{why}。"
                                     f"改：{fix}（台账 characters[].cast.en.{key}）"))
    return issues


def distinct_axes(a, b):
    """两条记录在几根轴上不同（同一文化簇内观众靠这几根轴分人）。"""
    diff = 0
    for k in AXIS_KEYS:
        va = a.get("cluster_code") if k == "cluster" else a.get(k)
        vb = b.get("cluster_code") if k == "cluster" else b.get(k)
        na = re.sub(r"\s", "", str(va or ""))
        nb = re.sub(r"\s", "", str(vb or ""))
        if na and nb and na != nb:
            diff += 1
    return diff


def check_cast(project):
    """整个项目的选角判据 → [(LEVEL, 消息)]。缺 cast 的老台账只出 WARN。"""
    recs, issues = load(project)
    card, _en, _zh = style_card(project)
    named = [r for r in recs if r.get("name")]
    for rec in named:
        issues.extend(check_record(rec, card))
    filled = [r for r in named if any(r.get(k) for k in AXIS_KEYS)]
    if len(filled) > 1:
        for i in range(len(filled)):
            for j in range(i + 1, len(filled)):
                a, b = filled[i], filled[j]
                d = distinct_axes(a, b)
                if d < DISTINCT_AXES:
                    issues.append((WARN, f"选角：「{a['name']}」与「{b['name']}」只有 {d} 根轴"
                                         f"（{'/'.join(AXIS_KEYS)}）上不同，低于 {DISTINCT_AXES}"
                                         f"——同框时观众认不出谁是谁，容易被出成同一张脸的两个人。"
                                         f"给其中一个换发型锚/年龄段/体型，或让族裔簇不同"))
    return issues


# ─── 渲染器：一份记录 → 三份成品 ──────────────────────────────────────
# 工艺段（光/材质/背景/格纪律）在这里写死，是为了让三份成品**只有身份段来自记录**：
# 身份改一次，三处一起变，不再出现「四格板改了母图没改」。
# 这些字符串与 ledger.PEOPLE_TMPL 的成品块同源，改词表要同步 references/asset-prompts.md，
# pytest 契约测试 会拿这道渲染器与文档对账。
#
# **工艺段不再自带任何数值，也不再堆负向词**（2026-10-28 按官方口径重写）。官方明文两条：
#   ① 用语义负面提示——不要说「没有汽车」，而是正面描述「一条空旷的街道」；
#   ② 避免矛盾的提示——互相冲突的细节会让模型自己挑一个，诱发幻觉。
# 旧版 CRAFT 把 `03-画风锁.md` 槽 3 已经管着的事（焦段/光比/曝光/白底）又抄了一遍，于是
# 同一条提示词里同时出现「光比 1:2.5」和「光比 1:2」两个数，还挂着 7 个 `no X`——
# 其中 `no plastic look` 直接与「3D 国漫半写实 CG」的画风句对着干，把渲染往照片级皮肤拉。
# 现在：数值归画风句（唯一真源），渲染器**只补画风句里没出现的那几项**，且一律写正向。

CRAFT_ITEMS = (
    # (项名, 画风句里出现什么算「已经写过」, 中文补句, 英文补句)
    ("lens", r"85mm|焦段|中长焦|深景深|大景深|全画面清晰|deep focus|edge[- ]to[- ]edge",
     "85mm 中长焦，深景深，画面边缘到边缘同样清晰；",
     "85mm medium telephoto, deep focus, sharp edge to edge; "),
    ("light", r"光比|柔和正面光|柔和主光|正面主光|均匀曝光|明亮均匀|soft frontal|bright even",
     "柔和正面主光 + 弱补光，阴影过渡柔和，明亮均匀曝光；",
     "soft frontal key light with a gentle fill, smooth shadow transitions, "
     "bright even exposure; "),
    ("bg", r"纯白|白底|无缝背景|seamless background|pure white",
     "纯白无缝影棚背景（#FFFFFF），白底均匀铺到画面四边，主体与背景干净分离；",
     "an evenly lit pure white seamless studio backdrop (#FFFFFF), the white continuing flat to "
     "all four edges so the subject stands cleanly off it; "),
)
GRID_ZH = ("角色设定四格图，画面里只有同一个角色，2×2 等分，恰好四格、没有第五个人；"
           "纯白背景，格与格之间留白、不画格线；四格同一发型、同一服装、同一光照、同一比例；"
           "第 1 格：面部特写，头部占本格 70%，四格里唯一清晰正脸；"
           "第 2 格：正面全身，面部为素模质感（不画五官），头部完整入画；"
           "第 3 格：90° 侧面全身，面部为剪影；第 4 格：背面全身；"
           "中性站姿，三格全身人物占该格高度 85-95%，头顶到鞋完整入画、不裁头不裁脚；"
           "左右标记一律以角色自身为准（不按观众视角）；{skin}零文字、零标签、零角标、零水印。")
MASTER_ZH = ("3:4 竖幅（1536×2048），半身像，正面按几何定死：躯干中轴竖直，双肩落在同一水平线"
             "且左右等宽，鼻尖与胸口中线对齐（不微侧、不转身），双臂自然垂于体侧、重心均分两腿，"
             "表情中性、不锁动作；人物占画面高度 55-65%，脸部占画面上三分之一；"
             "画面里只有这一个主体，零文字、零水印、零道具。"
             "取景重申：同一 3:4 竖幅半身，双肩等高、鼻胸对齐的正脸，人物占画面高度 55-65%。")

# ─── 写实定妆档（2026-10-29 P1e）：**追加**在母图之后的一档，不替换上面任何一块 ─────────
# 用户拿一条外部提示词在 Gemini 上跑出过一张「样貌对味」的定妆图，回来问为什么。量下来的差
# **不在词表**：那条 142 词、族裔簇出现在第 28 词；我方英文母图块 300 词、族裔簇排在第 86 词
# （画风句把材质/色板/镜头/光比全写在前头）。同一条 L2 规矩「族裔簇正向放在最前」，
# 被自家画风句挤到了第八十六个词——这是块序的账，不是词的账。所以这一档只搬四件机制：
#   ① 身份句打头（族裔簇 → 年龄 → 性别 → 神情 → 体型 → 发型 → 穿戴 → 辨识特征）；
#   ② 短（工艺段只留材质/光/底三件，色板与焦段归 `03-画风锁.md`，不在这里复述）；
#   ③ 神情给**画得出来的具体值**（`cast.expression`）——`neutral expression`／「表情中性」正是
#      P1b 自己判过的评价词，留真空模型自己填，第 4 轮豆包那张填出来的是瞪视（§二·E）；
#   ④ 取景用**命名式**（半身像、居中构图、头顶到腰胯入画），不写百分比——第 4 轮 `55-65%`
#      两个渠道 0/2 没执行，块尾用同一组数字重申也救不回来，那笔账在 L1 与后期裁幅。
# 没搬的两件，理由写进 `asset-prompts.md` §二 第 12 条：引擎名（`UE5`——自家门 WARN，
# 实测出游戏宣传感，而那张图确实带宣传感）与骨相器官词根（`delicate bone structure` /
# `sharp narrow jawline`——L4 配额内的器官词，1 个样本不足以翻 `DRIFT_EN_WORDS` 的案）。
# 这一档的画风簇是「电影级写实定妆」，**与 K01 那批半写实卡不同簇**：拿它当母图等于换卡，
# 不换卡就只当审美与取景的备选。所以 `check_delivery` 的「族裔簇到达位置」判据**只扫这一档**——
# 主档按用户要求一字不动，等第 5 轮实测再决定要不要把主档也倒过来。
PHOTO_STYLE_ZH = ("电影级角色定妆摄影，真人质感皮肤，粗布织纹与磨损边缘清晰；物理材质渲染；"
                  "皮肤次表面散射，发丝根根分明；五官上镜、比例理想；"
                  "柔和正面主光加弱补光，明亮均匀曝光，发丝边缘一层弱轮廓光；"
                  "深景深，画面边缘到边缘同样清晰；纯白无缝背景（#FFFFFF）均匀铺到画面四边。")
PHOTO_LAYOUT_ZH = ("半身像，居中构图，头顶到腰胯完整入画；躯干中轴竖直，双肩落在同一水平线"
                   "且左右等宽，双臂自然垂于体侧；画面里只有这一个主体，零文字、零水印。")
DEFAULT_EXPRESSION_ZH = "神情平和"


def _age_phrase(age_band):
    """→ 中文年龄参照半句，没有数字年龄时给空串。

    出处：shuohao-skills `core.mjs:225-235` + `prompting.md:73-75`——细节图（领口 / 袖口 / 脚踝）
    没有脸当参照，模型失去年龄信号就把露出的皮肤画老，那句 `Any visible skin is the skin of a
    <age>-year-old.` 在 16 岁样例上把袖口与脚踝的皮肤拉回来了。我们这边对得上的是**四格板的
    第 2/3/4 格**（素模脸、侧面剪影、背面——三格都没有可读的脸）；母图有脸，前提不成立，所以不加。
    """
    nums = re.findall(r"\d+", str(age_band or ""))
    if not nums:
        return ""
    return f"画面里任何可见皮肤都属于{'~'.join(nums[:2]) if len(nums) > 1 else nums[0]} 岁的角色；"


def grid_zh(rec):
    return GRID_ZH.replace("{skin}", _age_phrase(rec.get("age_band")))


def craft(style_sentence, lang="zh"):
    """画风句里已经写过的项不再重复。两处各写一个数，就是官方点名的「矛盾提示」。"""
    s = str(style_sentence or "")
    idx = 2 if lang == "zh" else 3
    return "".join(it[idx] for it in CRAFT_ITEMS if not re.search(it[1], s, re.I))


def craft_zh(style_sentence):
    return craft(style_sentence, "zh")
# L1：一致性只有「参考图垫图」这一条可执行的路。
# 原来的写法还承诺了「同一会话续跑 `previous_interaction_id`」——本项目的生图请求体
# （`ProviderRouter.generate_image`，server/core/provider_router.py）只有
# model/prompt/size/n/quality/stream/partial_images，
# 没有任何会话续跑字段，那和「同 seed」是同一类空头承诺，一起删掉。
CONSISTENCY_ZH = ("一致性（L1，优先于任何文字描述）：先出四格板，挑一张满意的当参考图垫图出母图；"
                  "母图定稿后它才是投给 H3 的那张。之后每一次派生都重新上传上一张定稿图当参考图——"
                  "接口" + prompt_grammar.NO_SEED_FACT + "，任何按种子派生的说法都落不了地。")


def _slot(key, code):
    """待填槽：ASCII-only（drama_format.SLOT_RE），否则装配器与门都看不见它。"""
    return "{{TODO_%s_%s}}" % (str(key).upper(), code or "NEW")


def face_zh(rec, code="", tier="full", channel="record"):
    """身份段（中文）：种族锚在最前，器官词只在辨识特征配额内出现。

    `channel`（受众分层，2026-10-29 P1d）：这条记录有两个读者。
    `record` 是给**作者与门**看的设定层——保留槽名标签、`≤3 项` 配额、`反漂移清单` 与禁写词，
    它们是人逐章核对时要复述的东西，也是 `check_delivery` 的 WARN 锚。
    `caption` 是给**出图模型**看的成品块——只留画面语言：标签、配额、`（族裔锚定优先于一切器官描述）`
    这类规则原文一概不进围栏。依据三条：manju-laoli `engineering-language-cleanup.md:85`
    「代码框内的最终提示词必须翻译成自然语言」+ `character-portrait-templates.md:70`
    「『视角』列只用于自检核对，不得写进图」+ shuohao `prompting.md:3`「说明进不了提示词，
    代码拼装」；同行的两块成品确实是零标签的自然语言长句（drama `分镜.md:70`）。
    顺带一条：`禁欧美骨相、禁深眼窝高鼻梁` 整句退回设定层——上游 `prompt-feeding-checklist.md:25`
    与 `combat-iron-laws.md:432` 的粉色大象效应说得很直白，挂着「禁」字的词根照样被当画面词读，
    而这两个词根本就在我方 `DRIFT_EN_WORDS` 里（deep-set / high cheekbones）。

    `tier`（按视图取层，2026-10-29 P1a）：母图是半身幅（`MASTER_ZH` 写死「人物占画面高度
    55-65%、脸部占上三分之一」），把裤、裙、鞋也复述进去，模型会为了画它们把镜头拉远——
    shuohao `core.mjs:177-182` 实测「一致性清单带上全部服装和四个细节，大头照出成了半身」，
    细节图列了整套衣服 8/8 失败。所以 `upper` 档（母图）用 `wardrobe_upper`（没给就退回
    `wardrobe`，老项目行为不变），`full` 档（四格板的三格全身与 H3 外观锁）用整份 `wardrobe`。
    """
    def g(key, label):
        v = rec.get(key)
        if isinstance(v, (list, tuple)):
            v = "、".join(_as_list(v))
        return str(v).strip() if str(v or "").strip() else _slot(key, code)
    # 头身比只在体型锚没写时补一次——写两遍是官方点名的「矛盾提示」，
    # 两个数不一样时模型自己挑，一样时白占字。
    body = f"体型锚：{g('build', '体型锚')}"
    if not _ratio_present(rec.get("build")):
        body += f"，头身比 {g('head_ratio', '头身比')}"
    wear_key, wear_label = ("wardrobe_upper", "上装（母图只画得到这些）") \
        if tier == "upper" and str(rec.get("wardrobe_upper") or "").strip() \
        else ("wardrobe", "穿戴基线")
    if channel == "caption":
        return ("，".join([
            g("cluster", "种族锚"), g("age_band", "年龄锚"), g("sex", "性别锚"),
            body.replace("体型锚：", ""),
        ]) + "；" + g("hair", "发型锚") + "；" + g(wear_key, wear_label) + "；"
            + g("marks", "辨识特征") + "。")
    lines = [
        f"种族锚：{g('cluster', '种族锚')}（族裔锚定优先于一切器官描述）；",
        f"年龄锚：{g('age_band', '年龄锚')}；性别锚：{g('sex', '性别锚')}；{body}；",
        f"发型锚：{g('hair', '发型锚')}（长度/颜色/束法/发饰逐章固定）；",
        f"辨识特征（≤{MARK_QUOTA} 项，只写观众一眼认人的）：{g('marks', '辨识特征')}；",
        f"{wear_label}：{g(wear_key, wear_label)}；",
    ]
    drift = _as_list(rec.get("anti_drift"))
    drift_txt = "、".join(drift) if drift else _slot("anti_drift", code)
    lines.append(f"反漂移清单：绝不动——种族骨相、发色发长、辨识特征位置与朝向、服装形制与叠压方向；"
                 f"禁写成——{drift_txt}（禁欧美骨相、禁深眼窝高鼻梁、禁改变种族与性别特征——"
                 f"这一句是**设定层逐章核对项**，2026-10-29 受众分层起不写进出图块：挂着「禁」的词根"
                 f"照样被模型当画面词读，见 `cast_lock.caption_leaks`）")
    return "\n".join(lines)


CJK_RE = re.compile(r"[㐀-鿿]")
SEX_EN = {"男": "man", "女": "woman"}
# 自由文本槽：英文侧只认台账 `cast.en` 的镜像，缺一项就不出英文成品。
EN_MIRROR_SLOTS = ("build", "hair", "wardrobe", "marks")
# 选填镜像：老台账没有这一项，不许因为缺它就把整块英文成品收成待填槽；
# 但**中文槽填了、镜像没填**就必须报——那会让母图的中英两块一个只写上装、一个写了整件袍裙，
# 而这两块本该是同一张脸的两种语言。
OPTIONAL_EN_SLOTS = ("wardrobe_upper",)

# 穿戴基线里的「画面 below the frame」词根。命中且没给 `wardrobe_upper` 就 WARN（判据 ⑤b）。
# 袍/裙这种一体式**算**命中：半身母图照样画不到摆，作者给一句上半身可见项就闭。
# 只收观众一眼看得见的衣物词，不收「及踝/过膝」这类裸长度词——它们跟着袍裙走，
# 单独立条会把古装项目全量误伤，而门要管的是「半身幅里复述了画面拍不到的那件衣物」。
LOWER_BODY_RE = re.compile(
    r"裤|裙|鞋|靴|袜|鞋履|缠腿|袍|长衫|trousers|pants|skirt|shoes?|boots?|sneakers|socks|"
    r"stockings|leg\s*wear|greaves|robe", re.I)

# 英文镜像的「簇污染词」。每个词在英文语料里各自挂着一个强视觉簇，直译进来会把材质、
# 道具位置或年龄带偏——和器官词把脸拉进西方照片簇是**同一个机制**，只是发生在道具层。
# 2026-10-28 用户实测：同一条记录，中文「灰布发带」出成马尾飘带，英文 grey cloth headband
# 出成额前束带；中文块是国漫美型脸，英文块偏写实硬汉脸。
# 只 WARN 不 FAIL：原著真写了络腮胡/雀斑就该写——判据管的是「没依据也别被词自己长出来」。
DRIFT_EN_WORDS = (
    ("headband", "英文语料里最强共现是额前束带，不是束发的带子",
     "a strip of grey cloth wound around the base of the ponytail, its two long ends hanging down"),
    ("band", "同一条链路的第二轮实测（2026-10-28，用户实跑项目）：把 headband 换成 "
             "cloth band knotted at the base of the ponytail 后，Gemini 仍出额前束带——"
             "漂的是 band 这个名词本身，它自带头饰簇",
     "删掉名词，改写动作与位置：a strip of cloth wound around the base of the ponytail"),
    ("plastic", "反塑料感会把渲染拉向照片级皮肤，与半写实 CG 画风句对着干",
     "要防塑料感就写 stylized CGI 3D, sculpted geometry, not a photograph"),
    ("weathered", "挂在欧美户外照片簇上，且显老", "写具体物：mud dried at the hem"),
    ("rugged", "欧美硬汉簇", "换成可核对的体型词：lean and wiry"),
    ("chiseled", "西方雕塑骨相簇", "删掉，骨相交给族裔簇"),
    ("striking", "评价词不是画面词", "换成观众看得见的一项具体特征"),
    ("deep-set", "西方眼窝簇（L4 器官词，超出配额）", "删掉"),
    ("high cheekbones", "西方颧骨簇", "删掉"),
    ("jawline", "西方下颌簇", "删掉"),
    ("freckles", "欧美/中东簇常见，东亚角色写了会自己长出来", "原著明写再写"),
    ("stubble", "欧美男性簇且显老", "原著明写再写，并给长度"),
    ("tousled", "西方造型词，会把中式束发吹乱", "写束法与垂落位置"),
)


LEGACY_ZH_TAG_RE = re.compile(r"(?m)^[ \t]*【中文[^】\n]*】[ \t]*\r?\n?")
LEGACY_EN_TAG_RE = re.compile(r"(?m)^[ \t]*【英文[^】\n]*】[ \t]*\r?\n?")
FENCE_RE = re.compile(r"```[^\n]*\n(.*?)```", re.S)


def strip_prompt_tags(text):
    """兼容老数据：成品块首行不再带语言/平台标签，迁移时逐行去掉。"""
    return LEGACY_EN_TAG_RE.sub("", LEGACY_ZH_TAG_RE.sub("", text))


def fenced_blocks(text):
    """取围栏里的**全部**成品块正文 → [(语言, 正文)]。
    围栏即生图成品；语言按正文有无汉字判定，毒词不分语言。"""
    text = strip_prompt_tags(text)
    out = []
    for fence in FENCE_RE.findall(text):
        body = fence.strip("\n")
        if body:
            out.append(("zh" if re.search(r"[\u4e00-\u9fff]", body) else "en", body))
    return out


def _digits(text):
    return re.findall(r"\d+(?:\.\d+)?", str(text or ""))


RATIO_PRESENT_RE = re.compile(r"头身|heads?\s+tall|head\s*-?\s*to\s*-?\s*body", re.I)


def _ratio_present(text):
    """体型锚/镜像里已经自带比例说法时，渲染器不再补第二遍（同一件事写两次 = 矛盾提示的入口）。"""
    return bool(RATIO_PRESENT_RE.search(str(text or "")))


def en_parts(rec):
    """→ (英文片段 dict, 缺项 list)。年龄/性别/头身比从中文值确定性推导（数字就是数字，
    男女只有两个词），体型/发型/穿戴/辨识特征必须由 `cast.en` 提供镜像。"""
    en = rec.get("cast_en") or {}
    cc = rec.get("cluster_code")
    nums = _digits(rec.get("age_band"))
    out = {
        "cluster": CLUSTERS[cc][1] if cc else "",
        "age": ("%s to %s years old" % (nums[0], nums[1])) if len(nums) >= 2
               else (f"{nums[0]} years old" if nums else ""),
        "sex": next((v for k, v in SEX_EN.items() if k in str(rec.get("sex") or "")), ""),
        "ratio": (f"{_digits(rec.get('head_ratio'))[0]} heads tall"
                  if _digits(rec.get("head_ratio")) else ""),
    }
    for k in EN_MIRROR_SLOTS:
        out[k] = str(en.get(k) or "").strip()
    for k in OPTIONAL_EN_SLOTS:
        out[k] = str(en.get(k) or "").strip()
    missing = [k for k in ("cluster", "age", "sex") if not out[k]]
    if _ratio_present(out["build"]):
        out["ratio"] = ""          # 镜像自带比例就不再补第二遍
    elif not out["ratio"]:
        missing.append("ratio")
    missing += [k for k in EN_MIRROR_SLOTS if not out[k]]
    missing += [k for k in OPTIONAL_EN_SLOTS
                if str(rec.get(k) or "").strip() and not out[k]]
    return out, missing


def identity_en(rec, code="", tier="full"):
    """身份段（英文成品·纯画面语言）：族裔簇 + 数字锚 + 镜像四项，零槽名标签、零「禁+词根」。

    任一必需片段没有英文来源时，整段退化成单个 `{{TODO_APPEARANCE_<code>}}`——
    半中半英的英文块比空块更坏：它会被当成合法锁投给 H3，而中文部分模型只会当噪声。
    `tier="upper"`（母图）用 `cast.en.wardrobe_upper`，没给就退回整份 `wardrobe`，
    与 `face_zh` 同档位、同取舍。
    2026-10-29 P1d 受众分层：旧版这里挂着 `identifying marks:` 标签与
    `do not westernize the bone structure / do not change ethnicity or gender features /
    do not add features beyond the listed marks` 三句否定兜底，同行的高 star 仓库都不这么写
    （drama `common-recipe.md` 与 shuohao `core.mjs:216` 的成品是零标签自然语言长句，
    族裔按 `分镜.md:70` 的写法**正向放在最前**），且 `render-adapters.md §六` 明文
    「被禁词根挂着『禁』字照样被当画面词读，长清单 = 亲手给模型递画面词表」——
    而 `bone structure` / `deep-set` / `high cheekbones` 正在我方 `DRIFT_EN_WORDS` 里。
    禁写清单退回 `### 身份记录（渲染自台账）`，那里才是作者与门读的地方。
    """
    parts, missing = en_parts(rec)
    if missing:
        return _slot("appearance", code)
    pn = "her" if parts["sex"] == "woman" else "his"
    head = ", ".join(p for p in (parts["cluster"], parts["age"], parts["sex"],
                                 parts["build"], parts["ratio"]) if p)
    wear = (parts["wardrobe_upper"] or parts["wardrobe"]) if tier == "upper" \
        else parts["wardrobe"]
    return (f"{head}, {parts['hair']}; {wear}; {parts['marks']} "
            f"(all left/right are {pn} own side, not the viewer's).")


def is_empty(rec):
    """这条记录是不是「只有名字」——老项目刚登记的新角色就是这种，骨架必须退化成一句待填，
    而不是铺出一地 `{{TODO_*}}` 让模型以为要逐槽手填（正解是回台账填 `cast`）。"""
    return not any(str(rec.get(k) or "").strip() for k, _req, _label in SLOTS)


def lock_en(rec, code=""):
    """英文外观锁（H3 正文唯一真源）：一句人设，纯画面语言，不含工艺词、不含设定层规则原文。

    来源不齐时退回单个 `{{TODO_APPEARANCE_<code>}}`：这个槽名是 `build_h3.py` 与
    `check_delivery.py` 认了几十版的既有约定，改成八个小槽会让老夹具和装配器同时瞎；
    而半中半英的锁比空锁更坏——它会带着中文被投进 H3 正文。
    """
    parts, missing = en_parts(rec)
    if missing:
        return _slot("appearance", code)
    body = identity_en(rec, code)
    pinyin = str(rec.get("pinyin") or "").strip()
    return (f"{pinyin}: " if pinyin else "") + body


def grid_block(rec, code="", style_en="", style_zh=""):
    """### 四格板提示词 小节的中文单块（1:1 · 2048×2048 · 纯白）。

    生图词只产中文；英文只保留 H3 用的外观锁（`lock_en`），不进生图块。
    画风句取 `style_zh`，缺省时退回 `style_en`，兼容只写一段的旧项目。
    """
    s_zh = style_zh or style_en
    return (f"{s_zh or ''}\n{face_zh(rec, code, channel='caption')}\n"
            f"{craft_zh(s_zh)}{grid_zh(rec)}".replace("\n\n", "\n"))


def master_block(rec, code="", style_en="", style_zh=""):
    """### 母图提示词 小节的中文单块（3:4 · 1536×2048 · 纯白）。

    身份段走 `upper` 档：母图是半身幅，下装与鞋留给四格板的三格全身（按视图取层，见 `face_zh`）。
    """
    s_zh = style_zh or style_en
    return (f"{s_zh or ''}\n{face_zh(rec, code, tier='upper', channel='caption')}\n"
            f"{craft_zh(s_zh)}{MASTER_ZH}".replace("\n\n", "\n"))


def _photo_identity_zh(rec, code=""):
    """定妆档的身份句（中文）：**族裔簇在第 1 个词**，神情紧跟在性别后面。

    与 `face_zh(channel="caption")` 的差别只有两处——把神情插进首句、把画风句让到后面。
    值仍然全部来自台账那一条记录，所以这一档不可能长成另一张脸。
    """
    expr = _flat(rec.get("expression")) or DEFAULT_EXPRESSION_ZH
    body = _flat(rec.get("build"))
    ratio = _flat(rec.get("head_ratio"))
    if body and ratio and not _ratio_present(body):
        body = f"{body}，{ratio}"
    wear = _flat(rec.get("wardrobe_upper")) or _flat(rec.get("wardrobe"))
    parts = [_flat(rec.get("cluster")), _flat(rec.get("age_band")),
             _flat(rec.get("sex")), expr, body,
             _flat(rec.get("hair")), wear, _flat(rec.get("marks"))]
    return "；".join(p for p in parts if p) + "。"


def photo_block(rec, code="", style_en="", style_zh=""):
    """### 母图提示词 · 写实定妆档 小节的中文单块（追加档，见 `PHOTO_STYLE_ZH` 上面那段账）。

    只产中文生图词。身份句 → 画风与工艺句 → 版式句。`style_en`/`style_zh` 这一档不取——
    它用的就是定妆档自己那句写实画风句，项目画风卡管不着它（也正因如此，拿它当母图要先换卡）。
    """
    return (f"{_photo_identity_zh(rec, code)}\n"
            f"{PHOTO_STYLE_ZH}\n{PHOTO_LAYOUT_ZH}")


PHOTO_HEADING = "### 母图提示词 · 写实定妆档"


def _skeleton(rec, code):
    """台账里 `cast` 还是空时给的骨架：保留 build_h3 的锚点与既有槽名，把补全指回台账。"""
    name = rec.get("name") or "新角色"
    return (
        f"\n## 角色：{name}\n\n"
        "> 身份还是空的，所以这里只给骨架。**去 `ledger.json` 的 characters[].cast 填十个槽**"
        "（cluster / sex / age_band / build / head_ratio / hair / marks / wardrobe / anti_drift / states），"
        "外加 `cast.en` 的英文镜像（build / hair / wardrobe / marks 四项）——英文成品只从镜像编译，"
        "不会把中文抄进英文块。母图是半身幅，穿戴基线里全是裤/裙/鞋时再补一个选填档 "
        "`wardrobe_upper`（+ `cast.en.wardrobe_upper`），四格板与外观锁照旧用整份 `wardrobe`。填完再在"
        "工作台资产页重新生成角色卡（同一套 `cast_lock` 渲染），取成品块整段替换——"
        "在资产文件里手补一份是「三份成品各自漂移」的起点。\n\n"
        f"{CONSISTENCY_ZH}\n\n"
        "### 英文外观锁（Appearance Lock）\n\n"
        f"{_slot('appearance', code)}\n\n"
        "### H3 音色句（英文，一句：音色、语速、气质）\n\n"
        f"{rec.get('voice') or _slot('voice', code)}\n"
    )


def render_state(code, name, base, kind="CHR"):
    """状态版（`-S1`）骨架：不复述脸，只写变化项 + 不变集 + 垫图派生的正确说法。

    派生句不在这里重述——真源是 `prompt_grammar.derive_clause`（「同 seed」是空头承诺，
    出图接口没有 seed 参数，也没有会话续跑字段；能落地的只有母图垫图重出）。
    """
    head = f"\n## {'角色' if kind == 'CHR' else '场景'}：{name}\n"
    if kind == "CHR":
        return (head + "\n" + "### 英文外观锁（Appearance Lock）\n\n"
                f"{_slot('appearance', code)}\n\n"
                "> 状态版（asset-state-ledger §二）："
                + prompt_grammar.derive_clause(base, "character") + "；"
                "脸型/五官/肤色/发色发长逐字沿用 " + base + "，本块只写**变化项**（伤、姿态、可动度），"
                "并写「绝不变：" + base + " 的种族骨相、发型、服装形制」——漏了不变集，模型会叠加而不是替换。\n\n")
    return (head + "\n" + "### H3 空间句（英文，一句：空间结构与固定物件）\n\n"
            f"{_slot('scene', code)}\n\n"
            "> 状态版（asset-state-ledger §一）：" + prompt_grammar.derive_clause(base, "scene") + "；"
            "固定物件的位置与 " + base + " 逐字一致，只改状态本身。\n\n")


def render_char(rec, code="", style_en="", style_zh=""):
    """一条记录 → 完整角色块（与 ledger.PEOPLE_TMPL 的段落锚点逐字一致，改动要过门）。

    台账里 `cast` 还没填时**只给骨架**：铺八个 `{{TODO_*}}` 是在教模型去资产文件里手补，
    而这套东西的全部意义就是「身份只在台账维护一次」。
    """
    if is_empty(rec):
        return _skeleton(rec, code)
    name = rec.get("name") or "新角色"
    ev = rec.get("evidence") or "原著无外形描写，按 03-画风锁.md 的画风卡默认骨相补全"
    _p, gap = en_parts(rec)
    gap_note = (f"> 英文外观锁缺镜像：`ledger.json` 的 `characters[].cast.en` 没写 "
                f"{'、'.join(gap)}——所以外观锁这一版只有待填槽。"
                f"**别把中文抄进英文锁**，补完 `cast.en` 再重新渲染这一段。\n"
                if gap else "")
    return (
        f"\n## 角色：{name}\n\n"
        f"原文依据：{ev}\n\n"
        "> 这一块的每一句都由 `ledger.json` 的 `characters[].cast` 渲染。"
        "要改脸就改台账那条记录，再在工作台资产页重新生成角色卡，取新的成品块整段替换；"
        "**不要在本文件里手补一句、台账留空**——那样下一次的渲染会把这句话冲掉，"
        "三份成品又会各自漂移（`cast_lock.py` 模块头记着这条病灶）。\n"
        "> 还带 `{{TODO_*}}` 的槽 = 台账里那个槽没填；填完台账再同步一次。\n"
        + gap_note + "\n"
        f"{CONSISTENCY_ZH}\n\n"
        "### 身份记录（渲染自台账）\n\n"
        f"{face_zh(rec, code)}\n\n"
        f"> 这一节是**设定层**：槽名标签、`≤{MARK_QUOTA} 项` 配额与「反漂移清单/禁写成」都只写在这里，"
        f"给人逐章核对、给门当锚。下面两个围栏是**投喂层**，走同一批内容的自然语言版，"
        f"不含这些规则原文（`cast_lock.caption_leaks` 逐块拦）。要改脸改台账，不改这一节以下的任何一句。\n\n"
        "### 四格板提示词（1:1 · 2048×2048 · 纯白）\n\n"
        f"```text\n{grid_block(rec, code, style_en, style_zh)}\n```\n\n"
        "### 母图提示词（3:4 · 1536×2048 · 纯白 · 柔和正面光）\n\n"
        f"```text\n{master_block(rec, code, style_en, style_zh)}\n```\n\n"
        f"{PHOTO_HEADING}（3:4 · 追加备选，不改上面两块）\n\n"
        "> 这一档**追加**在母图后面，与上面那块同时存在，块序反过来：先说人、再说相机，长度只有三分之一，\n"
        "> 神情给具体值，取景用命名式（不写百分比）。它只读上面那条身份记录，所以不会长成另一张脸。\n"
        "> ⚠️ 它的画风簇是「电影级写实定妆」，**与 `03-画风锁.md` 的卡不是同一簇**——拿它当母图等于换卡，\n"
        "> 要先改画风锁再同步全部资产；不换卡就只把它当审美与取景的备选。\n"
        "> 神情取台账 `characters[].cast.expression`（英文取 `cast.en.expression`），**只有这一档读它**，\n"
        "> 四格板、母图与英文外观锁都不看这个槽，所以填它不会动到已定稿的图。\n"
        "> 手部识别点（茧、戒指、缠绳）在半身幅里通常画不到——那几项要到四格板或特写档核，\n"
        "> 别把「画不到」记成「画丢了」。\n\n"
        f"```text\n{photo_block(rec, code, style_en, style_zh)}\n```\n\n"
        "> **英文外观锁 = H3 正文唯一真源**：`build_h3.py` 把下面标题**以下**逐字搬进 "
        "`subject_definitions`，所以标题以下只能有英文，不许中文、不许标签前缀。\n\n"
        "### 英文外观锁（Appearance Lock）\n\n"
        f"{lock_en(rec, code)}\n\n"
        "### 音色（不入图，零张图）\n\n"
        f"- H3 文字音色（≤8 词）：{rec.get('voice_short') or _slot('voice_short', code)}\n\n"
        "### H3 音色句（英文，一句：音色、语速、气质）\n\n"
        f"{rec.get('voice') or _slot('voice', code)}\n"
    )
