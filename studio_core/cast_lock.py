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
FIELD_EN = {          # 渲染进英文外观锁时每个槽的头衔（只为报错/自检好读，不进成品句子）
    "cluster": "cluster", "sex": "gender", "age_band": "age", "build": "build",
    "head_ratio": "proportions", "hair": "hair", "marks": "marks",
    "wardrobe": "wardrobe", "wardrobe_upper": "upper body", "anti_drift": "anti-drift",
}


class CastBroken(Exception):
    """台账读不出来。message 已是可读中文。"""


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
        rec = record_from_ledger(project, cast_ref) if cast_ref else None
        if rec and not is_empty(rec):
            en_rendered = lock_en(rec, base_code)
            if en_rendered and "{{TODO_" not in en_rendered:
                parts.append(en_rendered)
        lock_fields = [
            str(pl.get(k) or "").strip()
            for k in ("outfit_detail", "silhouette", "face", "hair", "body", "outfit_form")
            if str(pl.get(k) or "").strip() and not re.search(r"[\u4e00-\u9fa5]", str(pl.get(k) or ""))
        ]
        if lock_fields:
            ascii_canon = canon if (canon and not re.search(r"[\u4e00-\u9fa5]", canon)) else ""
            joined = "; ".join(lock_fields)
            prefix = f"{ascii_canon}: " if (ascii_canon and not parts and not joined.lower().startswith(ascii_canon.lower())) else ""
            if not parts:
                parts.append(prefix + joined)
            elif joined not in parts[0]:
                parts.append(joined)
        return " ".join(parts).strip()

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
CONSISTENCY_EN = ("consistency: no seed parameter exists in the image API; carry the accepted "
                  "panel sheet into the master shot as a reference image, and reuse the master "
                  "as the reference for every later chapter.")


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

# 中文生图块里混进的英文风格词——上面那张表的反面，同一个机制的另一侧。
# 2026-10-28 用户点名的「豆包提示词还有英文」就是这个：中文块是要整段复制投给中文渠道的
# 成品，块首留着英文词，等于把上一条抱怨原样交回去。角色块走渲染器（已按块取语言）；
# **场景与道具块不过渲染器，是从骨架模板手抄的**——所以词表必须同时管住模板和门禁，
# 否则修好一半、另一半在每个新项目里自动复现。
# CGI / PBR / 3D / mm / #FFFFFF 这类技术缩写与单位不算污染，只列「有中文对应说法」的风格词。
MIXED_EN_TOKENS = (
    ("next-gen", "次世代"),
    ("stylized", "风格化"),
    ("sculpted", "雕塑感"),
    ("photograph", "实拍照片"),
    ("render", "渲染"),
    ("deep focus", "深景深"),
    ("edge to edge", "边缘到边缘"),
    ("bright even exposure", "明亮均匀曝光"),
    ("soft frontal light", "柔和正面光"),
    ("seamless", "无缝"),
    ("matte", "哑光"),
    ("cast shadow", "地面投影"),
    ("character sheet", "角色设定图"),
    ("half-body", "半身"),
)

LEGACY_ZH_TAG_RE = re.compile(r"(?m)^[ \t]*【中文[^】\n]*】[ \t]*\r?\n?")
LEGACY_EN_TAG_RE = re.compile(r"(?m)^[ \t]*【英文[^】\n]*】[ \t]*\r?\n?")
FENCE_RE = re.compile(r"```[^\n]*\n(.*?)```", re.S)


def strip_prompt_tags(text):
    """兼容老数据：成品块首行不再带语言/平台标签，迁移时逐行去掉。"""
    return LEGACY_EN_TAG_RE.sub("", LEGACY_ZH_TAG_RE.sub("", text))


def zh_blocks(text):
    """取**围栏里**的中文成品块正文（块首无标签）。
    只认带汉字的围栏：英文外观锁不入围栏，正文里提一句标签也只是说明文字。"""
    text = strip_prompt_tags(text)
    bodies = [f.strip("\n") for f in FENCE_RE.findall(text)]
    return [b for b in bodies if b and re.search(r"[\u4e00-\u9fff]", b)]


def mixed_en_in_zh(text):
    """→ [(英文词, 中文写法)]：中文块里混进的英文风格词，逐个点名并给中文说法。"""
    return [(w, fix) for w, fix in MIXED_EN_TOKENS
            if re.search(r"\b" + re.escape(w) + r"\b", text, re.I)]


# 画风毒词：出现在成品块里就自相矛盾、或自带相反视觉簇的**短语**。
# 与 DRIFT_EN_WORDS 的分工：那张表管「人填的英文镜像值」（hair/wardrobe 之类），
# 这张表管「块里的整句工艺描述」——场景块与道具块不过渲染器、是从 ledger.py 骨架手抄的，
# 所以门必须扫成品块，骨架自查也必须扫同一张表。上一轮只给骨架加了语言纯度扫描，
# 于是 `no plastic look` 在模板、金样例和用户项目里各活了三处，而 cast_lock 的自测
# 早就明文禁它（只在角色块上跑）——**这就是「判据只管渲染器路径」的代价**。
# 依据：① 官方口径「要排除什么就正面描述想要的样子」；② 同行实测「被禁词根哪怕挂着『不/禁』
# 也会被当画面词渲染」；③ 用户实测 `no plastic look` 与「半写实 CG」画风句对着干，
# 把渲染往照片级皮肤拉。
# 第四列 `need` 是**生效前提**：短语本身不错，错的是它和画风句互相矛盾。
# P04-P10 那批真人写实卡的材质槽里 `real skin texture` 是对的说法（照片级皮肤正是目标），
# 所以它只在同一块自带「非真人实拍 / stylized CGI」这类半写实画风句时才算毒词。
# `no plastic` 无条件：plastic 词根的反弹跟画风无关。
CGI_STYLE_RE = re.compile(
    r"非真人实拍|not a photograph|stylized\s+CGI|风格化\s*CGI|半写实|semi-?realistic", re.I)
POISON_PHRASES = (
    (r"no plastic look|无塑料光泽|无塑料感|no plastic",
     "plastic 词根一进提示词，模型收到的就是「塑料」，挂不挂「无」都一样",
     "正面写想要的质感：`表面呈哑光漫反射 / a matte diffuse surface`、"
     "`金属颗粒感可见 / visible metal grain`", None),
    (r"real skin texture|真实皮肤纹理",
     "与「风格化 CGI 3D、非真人实拍」互相矛盾，官方点名的矛盾提示",
     "半写实档要质感就写工艺名词本身：`subsurface scattering`（且仅在 photographed 档写）；"
     "真人写实档（photorealistic）本就允许这句，见词表第四列", CGI_STYLE_RE),
)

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


def poison_in_text(text):
    """→ [(命中原文, 为什么是毒, 改法)]。带前提的词只在前提成立时才算毒。"""
    hits = []
    for rx, why, fix, need in POISON_PHRASES:
        if need is not None and not need.search(text):
            continue
        m = re.search(rx, text, re.I)
        if m:
            hits.append((m.group(0), why, fix))
    return hits


# 受众分层判据（2026-10-29 P1d）：围栏里的成品块只有出图模型一个读者，`### 身份记录` 与台账
# 才是作者/门的读者。上一轮之前渲染器把这两个读者当成同一份——于是「（族裔锚定优先于一切器官描述）」
# 「（长度/颜色/束法/发饰逐章固定）」「（≤3 项，只写观众一眼认人的）」「反漂移清单：绝不动——…」
# 整批**生成规则原文**被抄进投给豆包/Gemini 的成品块，用户直接问「生成后的资产提示词为什么会照抄生成规则」。
# 根因在 `ledger.py` 骨架的教学句「正向描述禁不住漂移，必须写『禁写成什么』」被折叠成了渲染器常量。
# 依据：manju-laoli `engineering-language-cleanup.md:85`（代码框内的最终提示词必须翻译成自然语言）、
# `character-portrait-templates.md:70`（「视角」列只用于自检核对，不得写进图）、
# shuohao `prompting.md:3`（作者说明物理上进不了提示词，代码拼装）、
# 以及 `render-adapters.md §六` + `combat-iron-laws.md:432` 的粉色大象效应（挂着「禁」字的词根照样被当画面词读）。
# 第三类只拦「否定 + 骨相词根」这一种：`freckles`/`stubble` 这类原著真写了的词仍由 `DRIFT_EN_WORDS`
# 走 WARN，一行器官描写不该被硬拦；硬拦会打脸 drama `分镜.md:70` 自己在正向句里用 deep-set eyes 的写法。
RULE_TEXT_LEAKS = (
    (r"族裔锚定优先于|逐章固定|只写观众一眼认人的|母图只画得到这些|兜底句|反漂移清单|"
     r"绝不动|禁写成|反西方化|每格只改|唯一识别点",
     "这是给作者看的规则原文，模型读到只会当噪声（同行成品块是零规则句的自然语言长句）",
     "围栏里只留画面语言；规则与禁写清单写在 `### 身份记录（渲染自台账）` 那一节"),
    (r"(?:种族|年龄|性别|体型|发型)锚[：:]|穿戴基线[：:]|辨识特征[：:]|identifying\s+marks\s*[:：]",
     "槽名标签属于设定层记账，不属于投喂句",
     "删掉标签，按 种族簇 → 年龄 → 性别 → 体型 → 发型 → 穿戴 → 辨识特征 的顺序写成自然语言"),
    (r"(?:禁|不要|不得|不可|勿|\b(?:no|not|without)\b)[^\n，。；]{0,8}?"
     r"(?:欧美骨相|西方骨相|深眼窝|高鼻梁|高颧骨|骨相|bone\s+structure|westerniz\w*|"
     r"deep[- ]set|high\s+cheekbones|jawline)",
     "被禁词根哪怕挂着「禁」也会被当画面词读——长否定清单等于亲手给模型递一张画面词表",
     "正向放在最前（`中国面孔（东亚汉族骨相）` / `East Asian Chinese face`），要防什么写在设定层"),
)


def caption_leaks(text):
    """→ [(命中原文, 为什么是漏, 改法)]。只该在围栏内的成品块上跑。"""
    return [(re.search(rx, text, re.I).group(0), why, fix)
            for rx, why, fix in RULE_TEXT_LEAKS if re.search(rx, text, re.I)]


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


def late_cluster(text, lang="en"):
    """→ (命中的簇词, 它前面有多少词/字符, 阈值) 或 None。只该在围栏内的成品块上跑。

    出处是 2026-10-29 那条外部提示词的对照：它 142 词、族裔簇在第 28 词；我方英文母图块 300 词、
    族裔簇在第 86 词。L2 那条「正向放在最前」不写成就近检查就会静默退化——画风句一年加一句，
    簇名一年比一年靠后，谁都不会去数。阈值按「同行成品 ≤30 词、定妆档实测 12 词」留一倍余量，
    是**哨兵不是科学拐点**（`casting-evidence.md` §二·F 记着这条弱项）。
    """
    rx = "|".join(re.escape(v) for pair in CLUSTERS.values() for v in pair if v)
    m = re.search(rx, str(text or ""), re.I)
    if not m:
        return None
    if lang == "en":
        n, limit = len(text[:m.start()].split()), 40
    else:
        n, limit = len(text[:m.start()]), 120
    return (m.group(0), n, limit) if n > limit else None


PHOTO_HEADING = "### 母图提示词 · 写实定妆档"


def photo_subsections(text):
    """→ [str] 每条「写实定妆档」小节正文（含围栏）。交付门按小节切出来扫「簇名到达位置」。

    为什么只扫这一档：主档（四格板/母图）2026-10-29 按用户口径**逐字不动**，而它现在的块序
    恰好就是这条判据要报的形态（英文簇在第 86 词）。把主档也判成待修，等于逼人在
    「改已定稿的块」和「关掉门」之间二选一——那两条都不是我们要的结果。
    """
    out, cur = [], None
    for line in str(text or "").splitlines(True):
        if line.startswith(PHOTO_HEADING):
            cur = [line]
            out.append(cur)
        elif cur is not None:
            if re.match(r"^#{2,3} ", line):
                cur = None            # 下一个小节标题：这一档到此为止，不把外观锁卷进来
            else:
                cur.append(line)
    return ["".join(buf) for buf in out]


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


# ─── 项目级取块：CLI 与自检走同一条路径（别让 --emit 成为没测过的分支）────

def emit(project, name):
    """→ (成品块文本, 错误消息)。台账里查无此人时不猜、不新建，只回一句人话。"""
    recs, errs = load(project)
    hit = [r for r in recs if r.get("name") == name]
    if not hit:
        have = "、".join(r["name"] for r in recs if r.get("name")) or "（台账 characters 是空的）"
        return "", (errs[0][1] if errs else
                    f"台账 characters 里没有「{name}」；现有：{have}")
    _card, sentence, sentence_zh = style_card(project)
    return render_char(hit[0], code=hit[0].get("code") or "",
                       style_en=sentence, style_zh=sentence_zh), ""


# ─── 自检 ────────────────────────────────────────────────────────────

def cmd_selftest(_a):
    """反例：跨文化簇必须 FAIL、缺槽只 WARN、特征超配额必须被拦、渲染里不许再出现 seed。"""
    import shutil
    import tempfile

    base = {"name": "陈舟", "code": "CHR-001", "cluster": "中国面孔（东亚汉族骨相）",
            "sex": "男", "age_band": "28~32 岁", "build": "178cm 精瘦", "head_ratio": "7.0",
            "hair": "黑色短发，额前压平", "marks": ["右肩偏低（常年骑车）"],
            "wardrobe": "橙色骑手冲锋衣，尼龙面料，袖口磨白", "anti_drift": ["协警警服", "西装公文包"],
            "states": [{"label": "雨夜湿透", "unchanged": ["脸型五官", "发色发长", "服装形制"]}],
            "en": {"build": "178cm lean, narrow shoulders",
                   "hair": "short black hair flattened at the forehead",
                   "wardrobe": "orange delivery windbreaker, nylon shell, worn cuffs",
                   "marks": "right shoulder sits lower, years of cycling (his own right)"},
            "evidence": "第 1 章「他把头盔挂在车把上」", "pinyin": "Chen Zhou",
            "voice": "low, hoarse, clipped sentences, a cold undertone",
            "voice_short": "low, hoarse, clipped, cold"}
    rec = record({"name": base["name"], "cast": {k: v for k, v in base.items()
                                               if k not in ("name", "code")}})
    rec["code"] = "CHR-001"

    # ① 东亚簇 + K01 → 通过；欧美簇 + K01 → FAIL；K04 无族裔锚 → FAIL
    assert not [i for i in check_record(rec, "K01") if i[0] == FAIL], check_record(rec, "K01")
    bad = record({"name": "陈舟", "cast": dict(rec, cluster="欧洲面孔（白人骨相）")})
    got = check_record(bad, "K01")
    assert any(lv == FAIL and "不同文化" in m for lv, m in got), f"跨文化簇必须 FAIL：{got}"
    k04 = record({"name": "陈舟", "cast": {k: v for k, v in rec.items() if k != "cluster"}})
    assert any(lv == FAIL and "没写种族锚" in m for lv, m in check_record(k04, "K04")), \
        "真人写实没族裔锚必须 FAIL（这是西化的最直接成因）"

    # ② 老台账（只有 name/role）只出 WARN，绝不 FAIL——不然历史项目全部交付不了
    legacy = record({"name": "林晚", "role": "长女"})
    lv = [l for l, _ in check_record(legacy, "K01")]
    assert WARN in lv and FAIL not in lv, f"缺 cast 的老记录要 WARN 不要 FAIL：{lv}"

    # ③ 年龄/体型写了概括词 → 必须被要点名（数字口径抄上游 C26c）
    vague = record({"name": "陈舟", "cast": dict(rec, age_band="年轻", build="高大")})
    msgs = " ".join(m for _, m in check_record(vague, "K01"))
    assert "年龄锚「年轻」没有数字" in msgs, msgs
    assert "体型锚「高大」没有数字" in msgs, msgs

    # ④ 辨识特征配额：4 项必被拦（逐项罗列会把脸推进西方照片簇）
    many = record({"name": "陈舟", "cast": dict(rec, marks=["a", "b", "c", "d"])})
    assert any("超过配额" in m for _, m in check_record(many, "K01")), "超配额必须出声"

    # ⑤ 状态版漏不变集 → 模型会叠加而非替换，必须 WARN
    st = record({"name": "陈舟", "cast": dict(rec, states=[{"label": "重伤"}])})
    assert any("没声明不变集" in m for _, m in check_record(st, "K01")), "状态版缺 unchanged 必须 WARN"

    # ⑥ 主卡司区分度：两根轴都一样的两个人 → WARN
    d1 = record({"name": "甲", "cast": {k: v for k, v in rec.items()
                                       if k not in ("name", "code", "states", "evidence", "pinyin")}})
    d2 = record({"name": "乙", "cast": {k: v for k, v in d1.items() if k != "name"}})
    assert distinct_axes(d1, d2) == 0
    d3 = record({"name": "丙", "cast": dict(d1, hair="白色齐肩卷发", age_band="55~60 岁",
                                          build="160cm 圆润", sex="女")})
    assert distinct_axes(d1, d3) >= DISTINCT_AXES, distinct_axes(d1, d3)

    # ⑦ 渲染器：没填的槽还是 ASCII、成品不再拿 seed 当一致性说法、设定层留全禁写清单而围栏内不留
    from studio_core.drama_format import SLOT_RE
    half = record({"name": "甲", "cast": {"cluster": "中国面孔（东亚汉族骨相）"}})
    out = render_char(half, code="CHR-009")
    assert SLOT_RE.search(out), "没填的槽必须还是 TODO_*，否则模型不知道哪里要补"
    assert "同 seed" not in out and "same seed" not in out.lower(), \
        "官方没有 seed 参数——写「同 seed 派生」是空头承诺，一致性只有参考图/续跑这一条路"
    assert "没有 seed 参数" in out, "要正面说明为什么锁不了种子，否则下一轮又被抄回去"
    assert "禁欧美骨相" in out and "种族锚" in out, \
        "设定层（身份记录）仍要留着禁写清单与标签——受众分层不是把审计信息删掉，是不让它进围栏"
    for anchor in ("### 英文外观锁（Appearance Lock）", "### H3 音色句（英文，一句：音色、语速、气质）",
                   "### 四格板提示词", "### 母图提示词"):
        assert anchor in out, f"锚点 {anchor} 丢了——build_h3 / check_delivery / 门都要按它定位"
    assert "【中文 · 豆包】" not in out, "成品块首不许再带语言/平台标签"
    assert "【英文 · Gemini】" not in out, "生图块只产中文，不许再出 Gemini 英文块"
    filled = render_char(rec, code="CHR-001")
    assert not SLOT_RE.search(filled), [l for l in filled.splitlines() if SLOT_RE.search(l)]
    assert "East Asian Chinese face" in filled and "28~32 岁" in filled
    assert "Chen Zhou:" in filled, "拼音名要能进锁（H3 里唯一的人名）"
    assert "do not westernize" not in filled, \
        "反西方化那句挂在英文成品里 = 给模型递 `bone structure` 词根（粉色大象），退回设定层"

    # ⑦b 生图块只产中文；英文只保留 H3 用的外观锁（逐字来自 `cast.en` 镜像）。
    #     镜像缺一项就整锁退化成待填槽，绝不把中文抄进英文锁（半中半英的锁会被当合法正文投给 H3）。
    assert not CJK_RE.search(identity_en(rec, "CHR-001")), identity_en(rec, "CHR-001")
    assert "【英文 · Gemini】" not in filled, "四格板/母图/定妆档都只许有中文块"
    no_en = record({"name": "陈舟", "cast": {k: v for k, v in base.items()
                                             if k not in ("name", "code", "en")}})
    assert lock_en(no_en, "CHR-001") == "{{TODO_APPEARANCE_CHR-001}}", \
        "缺英文镜像时锁必须是单个待填槽，不是中文混进英文正文"
    gap_out = render_char(no_en, code="CHR-001")
    assert "英文外观锁缺镜像" in gap_out, "必须点名缺哪几项镜像，否则下一轮又被抄中文"
    assert "wardrobe" in gap_out and "marks" in gap_out, gap_out
    assert any("英文镜像缺" in m for _, m in check_record(no_en, "K01")), \
        "镜像缺失要在判据里出声，不能只藏在渲染说明里"
    assert not [m for lv, m in check_record(rec, "K01") if "英文镜像缺" in m], \
        "镜像齐了不该再报"
    assert "【英文 · Gemini】" not in gap_out, "缺镜像也不许退回英文生图块"

    # ⑦h 按视图取层（2026-10-29 P1a，shuohao `core.mjs:177-182` 实测「清单里写了下装和鞋，
    #     模型就把镜头拉远去画它们」，细节图列了整套衣服 8/8 失败）：母图是半身幅，只让它写上装；
    #     四格板（三格全身）与 H3 外观锁照旧用整份 `wardrobe`。取层是**加槽不改写**——
    #     老项目一条不动也不改任何成品，只是门会提醒。
    _FULL_W = "橙色骑手冲锋衣，深灰工装裤，鞋头磨破的运动鞋，尼龙面料，袖口磨白"
    _UP_W = "橙色骑手冲锋衣，立领拉到颧骨，袖口磨白"
    tiered = record({"name": "陈舟", "cast": dict(
        rec, wardrobe=_FULL_W, wardrobe_upper=_UP_W,
        en=dict(rec["cast_en"], wardrobe="orange delivery windbreaker, dark grey work trousers, "
                                         "scuffed sports shoes, nylon shell, worn cuffs",
                wardrobe_upper="orange delivery windbreaker, collar pulled to the cheekbone, "
                               "worn cuffs"))})
    t_out = render_char(tiered, code="CHR-001")
    _grid, _rest = t_out.split("### 母图提示词", 1)
    _master, _lock = _rest.split("### 英文外观锁", 1)
    assert "工装裤" in _grid, \
        "四格板有全身格，整份穿戴必须留在它那里"
    assert "立领拉到颧骨" in _master and "上装（母图只画得到这些）" not in _master, \
        "母图要落到 wardrobe_upper（取层），但标签本身属设定层、不进围栏"
    assert "工装裤" not in _master and "运动鞋" not in _master, \
        "母图（半身幅）里还复述裤子与鞋，就是把镜头拉远的原句"
    assert "dark grey work trousers" in _lock, \
        "外观锁是投给 H3 视频正文的，全身都在画面里——取层只发生在生图块，不许动锁"
    # 没给 `wardrobe_upper` 时母图退回整份穿戴：老项目重跑必须一个字节都不变
    assert "橙色骑手冲锋衣，尼龙面料，袖口磨白" in master_block(rec, "CHR-001"), \
        "老记录没有上装档就该退回 wardrobe 原文，不许渲染出空穿戴"
    mix = record({"name": "陈舟", "cast": dict(rec, wardrobe=_FULL_W)})
    msgs = " ".join(m for _lv, m in check_record(mix, "K01"))
    assert "没给 characters[].cast.wardrobe_upper" in msgs, f"下装词根满篇却没上装档要 WARN：{msgs}"
    assert "裤" in msgs and "鞋" in msgs, f"要点名命中的词根，让作者知道剪哪几句：{msgs}"
    assert not [m for _lv, m in check_record(tiered, "K01") if "wardrobe_upper" in m], \
        "给了上装档、镜像也给了还报，就是门自己不肯闭"
    assert not [m for _lv, m in check_record(rec, "K01") if "wardrobe_upper" in m], \
        "上装型穿戴基线（冲锋衣一句）不该被牵连"
    zh_only = record({"name": "陈舟", "cast": dict(
        tiered, wardrobe_upper="橙色骑手冲锋衣",
        en={k: v for k, v in tiered["cast_en"].items() if k != "wardrobe_upper"})})
    assert en_parts(zh_only)[1] == ["wardrobe_upper"], \
        f"四项镜像齐了，缺项就该只剩这一项：{en_parts(zh_only)[1]}"
    assert any("英文镜像缺 wardrobe_upper——" in m for _lv, m in check_record(zh_only, "K01")), \
        "只填中文会让 H3 外观锁缺上装档，必须点名（两边都空不许牵连）"

    # ⑦i 取景重申 + 几何正面（2026-10-29 P1b，shuohao `core.mjs:183-204`：正面要写成几何，
    #     否则动漫画风自己微侧；取景写在前面并在块尾重申一次）。判据是可数的，不是形容词：
    #     「中性站姿」这种评价词一条不许留，块尾必须再出现一次同一组比例数字。
    m_out = master_block(tiered, "CHR-001")
    _m_zh = m_out
    assert "中性站姿" not in _m_zh, "母图中文块还写着评价词「中性站姿」——几何没落地"
    assert "双肩落在同一水平线" in _m_zh and "鼻尖与胸口中线对齐" in _m_zh, \
        "中文块要给出可核对的正面几何（肩等高 + 鼻胸对齐），否则微侧身没人拦"
    assert _m_zh.count("55-65%") == 2 and "3:4 竖幅" in _m_zh.split("取景重申", 1)[1], \
        "块尾重申必须是同一组数字与画幅，只换词不复述数字等于没重申"
    assert "中性站姿" in grid_block(tiered, "CHR-001"), \
        "四格板本轮不动（三格里两格是无脸/剪影，微侧不损害取层），但它坏在母图上不许牵连它"

    # ⑦j 露肤年龄句（2026-10-29 P1b，shuohao `core.mjs:225-235`：细节图没有脸当参照，模型丢了
    #     年龄信号就把露出的皮肤画老；那句年龄照抄角色字段）。**只加在有脸的参照缺失处**：
    #     四格板的 2/3/4 格是素模脸 + 剪影 + 背面，母图有清晰正脸，前提不成立就不加——
    #     抄句子不抄前提是同行词表最常见的失效方式。
    g_out = grid_block(tiered, "CHR-001")
    g_zh = g_out
    assert "任何可见皮肤都属于28~32 岁的角色" in g_zh, f"三格无脸要补年龄参照：{g_zh[-260:]}"
    assert "中性站姿" in g_zh and "零文字、零标签" in g_zh, \
        "插句不许吃掉四格板原有的收束句"
    assert "任何可见皮肤" not in _m_zh, \
        "母图有清晰正脸，年龄参照就在图上——把这句抄进母图块是无前提的加码"
    single = record({"name": "陈舟", "cast": dict(rec, age_band="18 岁")})
    s_zh = grid_block(single, "CHR-001")
    assert "都属于18 岁的角色" in s_zh, \
        "单词年龄要落地"
    noage = record({"name": "陈舟", "cast": dict(rec, age_band="年轻")})
    n_out = grid_block(noage, "CHR-001")
    assert "可见皮肤" not in n_out, \
        "年龄锚没有数字时不许凭空编一个年龄进成品块"

    # ⑦k 受众分层（2026-10-29 P1d）：这条记录有两个读者——作者/门 与 出图模型。
    # 旧渲染器只有一份输出，于是「（族裔锚定优先于一切器官描述）」「（…逐章固定）」
    #     「（≤3 项，只写观众一眼认人的）」「反漂移清单：绝不动——…禁欧美骨相、禁深眼窝高鼻梁」
    #     整批生成规则原文被抄进要复制去生图的围栏里（用户原话：「生成后的资产提示词为什么会照抄生成规则」）。
    #     同行的高 star 仓库都是两通道：说明留元数据，围栏内是零标签的自然语言 caption
    #     （manju-laoli `engineering-language-cleanup.md:85`、`character-portrait-templates.md:70`、
    #     shuohao `prompting.md:3` + `core.mjs:264`、drama `common-recipe.md` / `分镜.md:70`）。
    for _tag, _txt in (("角色成品", filled), ("按视图取层成品", t_out), ("半成品", out)):
        for _lang, blk in fenced_blocks(_txt):
            assert not caption_leaks(blk), \
                f"围栏里的成品块带着设定层规则原文（{_tag}·{_lang}）：{caption_leaks(blk)}"
    _rec_sec = t_out.split("### 四格板提示词", 1)[0]
    assert "种族锚：" in _rec_sec and "反漂移清单" in _rec_sec and "禁欧美骨相" in _rec_sec, \
        "分层不是删信息：标签、配额与禁写清单必须仍然完整留在身份记录里，门与人都靠它们"
    assert "中国面孔（东亚汉族骨相）" in fenced_blocks(t_out)[0][1] \
        and _UP_W in fenced_blocks(t_out)[2][1], \
        "去掉标签之后，槽的**内容**仍要逐项进块——少一项就是一次静默丢档"
    assert not caption_leaks(_lock.split("### 音色", 1)[0]), \
        "外观锁逐字进 H3 正文，与成品块同一个读者，同理不许带规则原文与词根否定"
    for bad in ("种族锚：中国面孔（族裔锚定优先于一切器官描述）；",
                "发型锚：黑色长发（长度/颜色/束法/发饰逐章固定）；",
                "辨识特征（≤3 项，只写观众一眼认人的）：左眉尾小痣；",
                "反漂移清单：绝不动——种族骨相；禁写成——现代装（禁欧美骨相、禁深眼窝高鼻梁）",
                "keep this face explicitly - do not westernize the bone structure",
                "identifying marks: a small mole at the tail of his left brow"):
        assert caption_leaks(bad), f"这类句子会进围栏，判据必须点名它：{bad}"
    for good in ("中国面孔（东亚汉族骨相），26 岁，女，165cm 偏瘦；黑色长发及腰；玄色棉袍；左眉尾一颗小痣。",
                 "East Asian Chinese face, 26 years old, woman, 7.0 heads tall; no text, no watermark, no props.",
                 "a small mole and, because chapter 3 says so, deep-set eyes"):
        assert not caption_leaks(good), f"画面语言与短兜底禁句被误伤了：{caption_leaks(good)}"

    # ⑦l 写实定妆档（2026-10-29 P1e）：那条外部提示词量下来的差是**块序与长度**，不是词表
    #     （它 142 词、族裔簇在第 28 词；我方英文母图块 300 词、族裔簇在第 86 词）。
    #     这一档只搬机制，而且是**追加**——用户点名「不影响原来的」，所以母图/四格板/外观锁
    #     必须逐字不动；`cast.expression` 这个槽只许被定妆档读。
    _pinned = (grid_block(rec, "CHR-001"), master_block(rec, "CHR-001"), lock_en(rec, "CHR-001"))
    expr_rec = record({"name": "陈舟", "cast": dict(
        base, expression="冷峻淡漠",
        en=dict(base["en"], expression="a cold and indifferent expression"))})
    e_out = render_char(expr_rec, code="CHR-001")
    assert (grid_block(expr_rec, "CHR-001"), master_block(expr_rec, "CHR-001"),
            lock_en(expr_rec, "CHR-001")) == _pinned, \
        "填了神情就动到母图/四格板/外观锁——那等于把用户已定稿的图冲掉，这一档必须是纯追加"
    assert "### 母图提示词 · 写实定妆档" in filled and "### 母图提示词 · 写实定妆档" in e_out, \
        "定妆档要随每条记录一起出（不依赖台账填没填神情），缺了它这层就是没落地"
    _ph_zh = photo_block(expr_rec, "CHR-001")
    assert _ph_zh.split("\n")[0].startswith("中国面孔（东亚汉族骨相）"), \
        "定妆档的中文首行第一个词就是族裔簇：先说人、再说相机，这是这一档存在的全部理由"
    assert "冷峻淡漠" in _ph_zh, \
        "神情要落地"
    assert "55-65%" not in _ph_zh and "半身像，居中构图" in _ph_zh, \
        "取景这一档用命名式：第 4 轮 `55-65%` 两渠道 0/2 没执行（§二·E），再写百分比就是词表膨胀"
    assert DEFAULT_EXPRESSION_ZH in photo_block(rec, "CHR-001"), \
        "没填神情的老台账要退回默认神情，不许留空、更不许替角色编一个情绪"
    # 台账的 `marks` **本来就是数组**（`ledger.py` 骨架这么发的），拼句时不展开就会把
    # Python 字面量投进成品块——模型读到的是方括号和引号，不是疤。这一坑在写这一档时真踩到了。
    _lm = photo_block(record({"name": "陈舟", "cast": dict(
        base, marks=["左眉尾一道两厘米旧疤", "右手虎口茧"])}), "CHR-001")
    assert "左眉尾一道两厘米旧疤、右手虎口茧" in _lm and "[" not in _lm, \
        f"数组辨识特征要展开成顿号连接的画面语言：{_lm[:160]}"
    for _kw_zh in ("深景深", "明亮均匀曝光", "柔和正面主光", "纯白无缝"):
        assert _kw_zh in _ph_zh, \
            f"定妆档也要过交付门的画风句要素（{_kw_zh}）——少一项就是一条 WARN"
    for _lang, blk in fenced_blocks(e_out):
        assert not caption_leaks(blk) and not poison_in_text(blk) \
            and not (_lang == "zh" and mixed_en_in_zh(blk)), \
            f"定妆档是围栏内的成品块，规则原文/毒词/中文块混英文一条不许带（{_lang}）"
    half_expr = record({"name": "陈舟", "cast": dict(base, expression="冷峻淡漠")})
    assert any("cast.en.expression" in m for _lv, m in check_record(half_expr, "K01")), \
        "给了中文神情没给英文镜像，英文块会偷偷退回默认神情——必须点名"
    assert master_block(half_expr, "CHR-001") == _pinned[1] and lock_en(half_expr, "CHR-001") \
        == _pinned[2], "缺镜像的 WARN 只许出声，不许把主档与外观锁收成待填槽"
    assert late_cluster(_ph_zh.split("\n")[1], "zh") is None, \
        "定妆档本身要过它自己的判据，否则门是死的"
    _late = late_cluster("style " * 45 + "East Asian Chinese face, 26 years old", "en")
    assert _late and _late[0] == "East Asian Chinese face" and _late[1] > 40, \
        f"簇名被挤到 45 词之后必须报得出（这正是主档那 86 词的形态）：{_late}"
    assert late_cluster("一" * 130 + "中国面孔（东亚汉族骨相），26 岁", "zh") is not None, \
        "中文块按字符数同一把尺，别只拦英文"
    assert late_cluster("纯白背景，半身像，零文字", "zh") is None, \
        "场景/道具块没有族裔簇，不该被这条判据牵连"
    # 交付门靠 `photo_subsections` 找这一档，所以切块本身也要有正反控制：
    # 切不出 = 门瞎；把主档或外观锁卷进来 = 门会去判「不许改」的块（用户 2026-10-29 的口径）。
    _subs = photo_subsections(e_out)
    assert len(_subs) == 1 and PHOTO_HEADING in _subs[0] and fenced_blocks(_subs[0]), \
        f"每条角色应恰好切出一个定妆档小节：{len(_subs)}"
    assert "电影级角色定妆摄影" in _subs[0] and "Appearance Lock" not in _subs[0] \
        and "3D 国漫半写实" not in _subs[0], \
        "定妆档小节只许包含它自己那一档：主档画风句与英文外观锁被卷进来，交付门就会判到不许改的块"

    # ⑦c 官方口径两条：① 别给模型互相冲突的细节；② 要排除什么就正面描述想要的样子。
    #     落到渲染器上 = 工艺段不自带数值、不重复画风句已经写过的项、不堆 `no X`。
    assert CJK_RE.search("中") and not CJK_RE.search("pure white"), \
        "CJK_RE 字符类坏了——「英文块不许有中文」那几条检查会集体变哑"
    assert "85mm" in craft("3D 国漫半写实 CG", "zh") and "seamless" in craft("3D 国漫半写实 CG", "en"), \
        "画风句没写工艺时，渲染器必须补上默认工艺，否则白底/深景深这些底线没人守"
    _full = ("next-gen Chinese fantasy game character render, stylized CGI 3D, 85mm 焦段压缩感，"
             "深景深，边缘到边缘清晰，柔和正面光，光比 1:2.5，明亮均匀曝光，纯白背景均匀平铺")
    assert craft(_full, "zh") == "" and craft(_full, "en") == "", \
        "画风句已经写过的项，渲染器不许再抄第二遍（两处各写一个光比 = 官方点名的矛盾提示）"
    _zh_craft = [b for b in re.findall(r"```text\n(.*?)```", filled, re.S)
                 if "85mm" in b]
    assert len(_zh_craft) == 2, f"带工艺段的成品块应有母图 + 四格板两块：{len(_zh_craft)}"
    for blk in _zh_craft:
        assert "plastic" not in blk, \
            "塑料感词根与「半写实 CG」画风句互相矛盾（用户实测）"
        assert not re.search(r"光比", blk), "光比数值归画风锁，渲染器再写就是两个数打架"
        assert blk.index("中国面孔") < blk.index("85mm"), (
            "先定脸再定光（取的是簇**值**的位置，不是「种族锚」这个标签——"
            "标签属设定层，2026-10-29 P1d 起不进围栏）")

    # ⑦d 头身比去重：体型锚自带比例时不许再补一遍（用户实跑的提示词里出现过两个 7.5）
    dup = record({"name": "陈舟", "cast": dict(rec, build="178cm 精瘦，头身比 7.0")})
    assert face_zh(dup, "CHR-001").count("头身比") == 1, face_zh(dup, "CHR-001")
    dup_en = record({"name": "陈舟", "cast": dict(rec, en=dict(base["en"],
                   build="178cm lean, 7.0 heads tall"))})
    assert identity_en(dup_en, "CHR-001").count("heads tall") == 1, identity_en(dup_en, "CHR-001")
    assert not [m for _l, m in check_record(dup_en, "K01") if "英文镜像缺" in m], \
        "镜像自带比例时不该报「缺头身比」——那是渲染器推导的项，不是人要填的项"

    # ⑦e 英文镜像的簇污染词：命中必须点名并给替代写法；干净记录不许报（否则 WARN 变噪音）
    dirty = record({"name": "陈舟", "cast": dict(rec, en=dict(base["en"],
                    hair="short black hair with a grey cloth headband"))})
    got = check_record(dirty, "K01")
    assert any(lv == WARN and "headband" in m and "额前束带" in m for lv, m in got), \
        f"英文镜像的簇污染词必须点名：{got}"
    assert not [m for _l, m in check_record(rec, "K01") if "会带偏画面" in m], \
        f"镜像干净不该报簇污染：{[m for _l, m in check_record(rec, 'K01') if '带偏' in m]}"

    # ⑦e-2 裸 `band`：第二轮实测证明漂的是这个名词本身，不是 headband 复合词
    band = record({"name": "陈舟", "cast": dict(rec, en=dict(base["en"],
                  hair="long black hair in a high ponytail, a grey cloth band knotted at its base"))})
    got = check_record(band, "K01")
    assert any(lv == WARN and re.search(r"「band」", m) for lv, m in got), \
        f"cloth band 这种「把 headband 拆开写」的规避必须还是被抓到：{got}"
    # ⑦e-3 替代写法自己不许再命中词表——上一版给 headband 的替代句里就写着 band，等于教人踩同一个坑
    for word, _why, fix in DRIFT_EN_WORDS:
        for other, _w2, _f2 in DRIFT_EN_WORDS:
            assert not re.search(r"\b" + re.escape(other) + r"\b", fix, re.I), \
                f"「{word}」的替代写法里又出现了簇污染词「{other}」：{fix}"

    # ⑦f 中文块语言纯度（反面词表）：渲染器出的中文块必须整块是中文（技术缩写除外）；
    #     词表本身要能命中，否则「豆包提示词还有英文」这道门是哑的。
    for blk in zh_blocks(filled):
        assert not mixed_en_in_zh(blk), f"渲染器的中文块混进英文风格词：{mixed_en_in_zh(blk)}"
    assert len(zh_blocks(filled)) >= 2, "中文块至少要抓到四格板与母图两块，抓不到说明切块正则坏了"
    hit = mixed_en_in_zh("next-gen 国风玄幻游戏场景渲染，风格化 CGI 3D；深景深")
    assert hit == [("next-gen", "次世代")], f"词表命中不符：{hit}"
    assert zh_blocks("说明：正文里提一句【中文 · 豆包】+【英文 · Gemini】双块，"
                     "块首画风句要跟着画风锁走（next-gen 这类词别留在中文块里）。\n") == [], \
        "文档正文不是成品块——扫它会把说明文字当越界，误报一大片"
    fenced = zh_blocks("```text\n国风玄幻角色三维渲染，深景深。\n```")
    assert len(fenced) == 1 and "深景深" in fenced[0], \
        f"围栏里的块必须抓到：{fenced}"
    legacy = zh_blocks("```text\n【中文 · 豆包】\n国风玄幻角色三维渲染，深景深。\n```")
    assert legacy == ["国风玄幻角色三维渲染，深景深。"], \
        f"老数据的块首标签要当场剥掉，不能混进成品：{legacy}"
    for word, fix in MIXED_EN_TOKENS:
        assert CJK_RE.search(fix), f"「{word}」的中文写法里没有汉字：{fix}"
        assert not mixed_en_in_zh(fix), f"「{word}」的中文写法里又混进英文词：{fix}"
    from studio_core import ledger # 延迟导入：ledger 顶层就 import 了本模块
    for tmpl_name in ("PEOPLE_TMPL", "SCENES_TMPL", "PROPS_TMPL"):
        blocks = zh_blocks(getattr(ledger, tmpl_name))
        assert blocks, f"骨架 {tmpl_name} 里抓不到中文块——门再严也管不到模板"
        for bi, blk in enumerate(blocks, 1):
            assert not mixed_en_in_zh(blk), \
                f"骨架 {tmpl_name} 第 {bi} 个中文块混进英文风格词 {mixed_en_in_zh(blk)}——"\
                f"每个新项目都从这份骨架抄一遍，模板脏了门就只能天天报"

    # ⑦g 画风毒词：渲染器成品 + 三份骨架的中**英**成品块都扫。上一轮只给骨架加了语言纯度扫描，
    #     于是 `no plastic look` 在模板、金样例和用户项目里各活了三处却没人报——
    #     判据只管渲染器路径，手抄路径（场景与道具）就是漏口。词表与门同源，加词即加判据。
    for _lang, blk in fenced_blocks(filled):
        assert not poison_in_text(blk), f"渲染器成品块含画风毒词：{poison_in_text(blk)}"
        assert not caption_leaks(blk), f"渲染器成品块含设定层规则原文：{caption_leaks(blk)}"
    for tmpl_name in ("PEOPLE_TMPL", "SCENES_TMPL", "PROPS_TMPL"):
        got = fenced_blocks(getattr(ledger, tmpl_name))
        assert got, f"骨架 {tmpl_name} 抓不到成品块"
        for bi, (lang, blk) in enumerate(got, 1):
            assert not poison_in_text(blk), \
                f"骨架 {tmpl_name} 第 {bi} 个{lang}块含画风毒词：{poison_in_text(blk)}"
            assert not caption_leaks(blk), \
                f"骨架 {tmpl_name} 第 {bi} 个{lang}块含设定层规则原文：{caption_leaks(blk)}——"\
                f"骨架是每个项目抄的第一份，围栏里留着规则原文就等于教所有人「提示词该写规则」"
    assert poison_in_text("a matte silver ring with no plastic look")[0][0] == "no plastic look", \
        "毒词表命中坏了——这条门是哑的，场景/道具块里的塑料感会一路带到交付"
    assert not poison_in_text("a matte diffuse silver surface, visible metal grain"), \
        "正向写法不该命中毒词表，否则门会把改法本身判成毒"
    # 前提列：`real skin texture` 只对半写实/CGI 块是毒。P04-P10 那批真人写实卡的材质槽
    # 明文写着这句（照片级皮肤正是目标），无条件拦等于把别人的画风卡判成违规，
    # 第一个真人写实项目就会在交付门上红一片。
    assert poison_in_text("风格化 CGI 3D，非真人实拍；哑光银面，真实皮肤纹理"), \
        "半写实块里写真实皮肤纹理要命中——这正是把渲染拉向照片级的那句"
    assert not poison_in_text("Photorealistic, 85mm, wool with visible weave, real skin texture"), \
        "真人写实块里的 real skin texture 是对的说法，不该报——前提列不管住就是误伤"

    # ⑧ 项目级：写一份临时台账 + 画风锁，跑 check_cast 的真路径
    d = tempfile.mkdtemp()
    try:
        with open(os.path.join(d, "ledger.json"), "w", encoding="utf-8") as f:
            json.dump({"project": "t", "characters": [
                {"name": "陈舟", "voice": rec["voice"], "voice_short": rec["voice_short"],
                 "pinyin": rec["pinyin"],
                 "cast": dict({k: v for k, v in rec.items() if k in {s[0] for s in SLOTS}
                               or k == "states"}, en=base["en"])},
                {"name": "老角色", "role": "路人"}]}, f, ensure_ascii=False)
        with open(os.path.join(d, "03-画风锁.md"), "w", encoding="utf-8") as f:
            f.write("# 画风锁\n\n影像基底：3D CG\n画风卡：K01 3D 国漫半写实（参数组 P01）\n\n"
                    "## 资产图画风句（白底角色/道具图专用）\n\n```\nnext-gen Chinese fantasy "
                    "game character render, stylized CGI 3D; deep focus, bright even exposure; "
                    "soft frontal light; pure white seamless background.\n```\n")
        os.makedirs(os.path.join(d, "assets"), exist_ok=True)
        with open(os.path.join(d, "assets", ".asset_list.json"), "w", encoding="utf-8") as f:
            json.dump({
                "version": 2,
                "revision": 1,
                "identities": {
                    "ENT-CHR-001": {
                        "entity_id": "ENT-CHR-001",
                        "base_code": "CHR-001",
                        "kind": "character",
                        "canonical_name": "陈舟",
                    }
                },
                "looks": {},
            }, f, ensure_ascii=False)
        card, sentence, sentence_zh = style_card(d)
        assert card == "K01" and "stylized CGI 3D" in sentence, (card, sentence)
        assert sentence_zh == sentence, \
            "只写一段画风句时必须两块共用——历史项目一条都没改，行为不许变"
        recs, _ = load(d)
        assert [r["code"] for r in recs] == ["CHR-001", ""], [r["code"] for r in recs]
        issues = check_cast(d)
        assert not [m for lv, m in issues if lv == FAIL], f"合规台账不该 FAIL：{issues}"
        assert any("老角色" in m and "种族锚" in m for _, m in issues), \
            f"缺 cast 的老记录必须点名补槽：{issues}"

        # ⑨ 取块走的是 CLI 同一条路径：填全了不留槽，查无本人不猜不建
        text, err = emit(d, "陈舟")
        assert not err and text.startswith("\n## 角色：陈舟"), err
        assert not SLOT_RE.search(text), [l for l in text.splitlines() if SLOT_RE.search(l)]
        assert "next-gen Chinese fantasy game character render" in text, "画风句要逐字贴进块首"
        missing, err = emit(d, "没有这个人")
        assert not missing and "没有「没有这个人」" in err, err

        # ⑨b 画风句写两段（含汉字那段是中文资产句）：
        #     2026-10-28 用户实测点名「豆包提示词还有英文」——共用英文句时投豆包的首行整段是英文。
        zh_sentence = ("3D 国漫半写实角色渲染，程序化物理材质，皮肤次表面散射；深景深，边缘到边缘清晰；"
                       "明亮均匀曝光，柔和正面主光配弱补光；纯白无缝背景，白底均匀铺到画面四边。")
        with open(os.path.join(d, "03-画风锁.md"), "a", encoding="utf-8") as f:
            f.write(f"\n```\n{zh_sentence}\n```\n")
        _c2, en2, zh2 = style_card(d)
        assert en2 == sentence and zh2 == zh_sentence, \
            f"两段时含汉字的那段必须是中文资产句、不含汉字的必须是英文：{en2!r} / {zh2!r}"
        text2, err = emit(d, "陈舟")
        assert not err, err
        # 主档（四格板 + 母图）：块首逐字是项目画风句——这条规矩本轮没动。
        _main2 = text2.split("### 母图提示词 · 写实定妆档", 1)[0]
        _main_blocks = re.findall(r"```text\n(.*?)```", _main2, re.S)
        assert len(_main_blocks) == 2, f"主档应有四格板 + 母图两块：{len(_main_blocks)}"
        for blk in _main_blocks:
            assert blk.splitlines()[0] == zh_sentence, \
                f"豆包块首行要逐字是中文画风句：{blk.splitlines()[0]}"
            assert "stylized CGI 3D" not in blk, "英文画风句不许再出现在豆包块里"
        assert "【英文 · Gemini】" not in text2, "生图块只产中文"
        # 定妆档**反过来**（2026-10-29 P1e）：首行是身份句、画风句退到第二行，
        # 且用的是档级写实定妆句而不是项目画风卡——外部提示词实测族裔簇在第 28 词有效、
        # 我方主档排在第 86 词，这一档就是把「先说人」这条规矩单独立出来跑。
        _ph2 = text2.split("### 母图提示词 · 写实定妆档", 1)[1]
        _pz = re.findall(r"```text\n(.*?)```", _ph2, re.S)
        assert len(_pz) == 1, f"定妆档应有一块中文成品：{len(_pz)}"
        assert _pz[0].splitlines()[0].startswith("中国面孔"), \
            f"定妆档中文首行必须是身份句（族裔簇打头）：{_pz[0].splitlines()[0][:40]}"
        assert zh_sentence not in _pz[0], \
            "定妆档是**另一簇**（电影级写实定妆），不许把项目半写实画风句抄进来"
        assert PHOTO_STYLE_ZH in _pz[0], \
            "定妆档的档级画风句要真的落地，否则这一档只是把主档改了个顺序"
        assert craft(zh_sentence, "zh") == "", \
            "中文画风句写全了工艺项，工艺段就不许再抄第二遍（跟英文侧同一条去重规则）"
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # ⑩ 空记录只给骨架（不铺八个槽教人手填）；状态版不复述脸、也不再说锁种子
    sk = render_char(record({"name": "新人"}), code="CHR-007")
    assert "{{TODO_APPEARANCE_CHR-007}}" in sk, sk
    assert "### H3 音色句（英文，一句：音色、语速、气质）" in sk, "build_h3 的定位锚不能丢"
    assert sk.count("{{TODO_") <= 2, "空记录该退化成一句待填，不是满地槽"
    for kind in ("CHR", "SCN"):
        base = "CHR-001" if kind == "CHR" else "SCN-001"
        name = "陈舟·重伤" if kind == "CHR" else "出租屋·火后废墟"
        txt = render_state(f"{base}-S1", name, base, kind=kind)
        want = ("{{TODO_APPEARANCE_%s-S1}}" if kind == "CHR" else "{{TODO_SCENE_%s-S1}}") % base
        assert want in txt, txt
        assert "同 seed" not in txt and "参考图垫图" in txt, txt
        assert SLOT_RE.search(txt), "状态版的待填槽必须 ASCII，否则门看不见"

    print("✓ self-test 通过（跨文化簇 FAIL / K04 缺族裔锚 FAIL / 缺 cast 只 WARN / "
          "数字锚口径 / 特征配额 / 状态不变集 / 卡司辨识轴 / 渲染无 seed 且锚点齐全 / "
          "英文成品只从 cast.en 镜像编译（缺镜像 WARN + 待填槽）/ 空记录只给骨架 / 状态版不复述脸 / "
          "工艺段不重复画风句且不堆 no X / 身份段前置于工艺段 / 头身比去重 / 英文簇污染词点名（含裸 band 与替代句自纠）/ "
          "中文块混进英文风格词点名（含骨架模板自查）/ 成品块画风毒词点名（中文块·生成器只产中文）/ 画风句一段共用·两段按块取语言 / 按视图取层（母图落 wardrobe_upper·四格板与外观锁照旧整份·没给上装档 WARN·老记录退回原文零变化）/ 母图正面几何与块尾重申（两块都不许留「中性站姿」·复述同一组 55-65% 与 3:4·四格板不牵连）/ 露肤年龄句只落在无脸的三格（母图有正脸不许加·年龄没数字不许编）/ "
          "受众分层（围栏内零标签零规则原文·「禁+骨相词根」点名·设定层原样留着·外观锁同扫·短兜底禁句不误伤）"
          "/ 写实定妆档（追加不改主档·族裔簇首词·命名式取景无百分比·神情只被这一档读·数组辨识特征展开成顿号不留列表字面量·缺英文镜像出声）")
    return 0


def main():
    import argparse
    p = argparse.ArgumentParser(description="选角身份记录：单一真源、渲染器与结构判据")
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--project", help="跑一遍该项目的选角判据并打印")
    p.add_argument("--emit", metavar="角色名", help="把这条记录的成品块打到标准输出（整段可替换 assets/人物提示词.md 里的旧块）")
    a = p.parse_args()
    if a.self_test:
        return cmd_selftest(a)
    if a.project and a.emit:
        text, err = emit(a.project, a.emit)
        if err:
            print(f"✗ {err}")
            return 1
        print(text)
        return 0
    if a.project:
        outs = check_cast(a.project)
        for lv, m in outs:
            print(f"{lv}  {m}")
        return 1 if any(lv == FAIL for lv, _ in outs) else 0
    p.error("--self-test / --project / --emit 至少给一个")
    return 2
