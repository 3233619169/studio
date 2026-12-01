#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""asset_facts.py — 资产事实层（Asset Facts）唯一真源。

为什么要有这一层：
- `PromptLocks` 是自由文本快照，同一句话既可能是永久骨相，也可能是本章红光；
- 角色 / 场景 / 道具 / 群像的字段语义不同，`face` 在角色是 10 项外观，在场景却是
  「母版五件事」表格，在道具却是「形态与材质」；
- LLM 提取与人工补写会把同一实体拆成多行（同一物品同时登记为角色与道具），
  提示词编译器不能按行号取事实，必须按「有效类型 + 归一名称」解析。

本模块只做解析与归一，不生成任何提示词、不写盘、不调用模型。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from studio_core.drama_format import norm_name
from studio_core.scene_layout import (
    SceneLayout,
    anchors_from_objects_text,
    merge_layout,
    parse_layout_text,
)

# ─────────────────────────── 基础模型 ───────────────────────────

PERSIST_PERMANENT = "permanent"
PERSIST_CHAPTER = "chapter"
PERSIST_SCENE = "scene"

VIS_HALF = "half_body"
VIS_FULL = "full_body"
VIS_PROFILE = "profile"
VIS_HAND = "hand_insert"
VIS_WIDE = "wide"
VIS_CLOSE = "closeup"


@dataclass
class Fact:
    key: str
    label: str
    text: str
    persistence: str = PERSIST_PERMANENT
    visible_in: Tuple[str, ...] = ()
    evidence: str = ""
    confidence: float = 1.0

    @property
    def is_state(self) -> bool:
        return self.persistence in (PERSIST_CHAPTER, PERSIST_SCENE)

    def to_json(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "text": self.text,
            "persistence": self.persistence,
            "visible_in": list(self.visible_in),
            "evidence": self.evidence,
            "confidence": self.confidence,
        }


@dataclass
class AssetFacts:
    code: str
    name: str
    kind: str                 # registry.kind：运行时唯一类型真源
    registry_kind: str        # .asset_list.json 里登记的 kind
    facts: Dict[str, Fact] = field(default_factory=dict)
    states: List[Fact] = field(default_factory=list)
    must_keep: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    english_lock: str = ""
    style_zh: str = ""
    style_en: str = ""
    source: str = "locks"
    alias_of: str = ""
    parent_code: str = ""
    variant: str = ""
    group_count: int = 0
    design_text: str = ""
    prop_kind: str = ""
    extra: Dict[str, str] = field(default_factory=dict)
    scene_layout: Optional[SceneLayout] = None

    def get(self, key: str, default: str = "") -> str:
        fact = self.facts.get(key)
        return fact.text if fact else default

    def add(self, fact: Fact) -> None:
        if fact.text.strip():
            self.facts[fact.key] = fact

    @property
    def needs_facts(self) -> bool:
        return bool(self.missing)

    def to_json(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "kind": self.kind,
            "registry_kind": self.registry_kind,
            "facts": {k: v.to_json() for k, v in self.facts.items()},
            "states": [s.to_json() for s in self.states],
            "must_keep": list(self.must_keep),
            "missing": list(self.missing),
            "english_lock": self.english_lock,
            "source": self.source,
            "alias_of": self.alias_of,
            "parent_code": self.parent_code,
            "variant": self.variant,
            "group_count": self.group_count,
            "prop_kind": self.prop_kind,
            "design_text": self.design_text,
            "style_zh": self.style_zh,
            "style_en": self.style_en,
            "must_keep": list(self.must_keep),
            "extra": dict(self.extra),
            "scene_layout": self.scene_layout.to_json() if self.scene_layout else None,
        }


# ─────────────────────────── 角色 10 项 / 服装 6 项 ───────────────────────────

FACE_MARKERS = "①②③④⑤⑥⑦⑧⑨⑩"

FACE_ITEMS: Tuple[Tuple[str, str, Tuple[str, ...], str], ...] = (
    ("bone", "脸型骨相", (VIS_HALF, VIS_FULL, VIS_PROFILE), "骨骼与脸型"),
    ("brows", "眉形眉势", (VIS_HALF, VIS_FULL, VIS_PROFILE), "眉形"),
    ("eyes", "眼型眼窝", (VIS_HALF, VIS_FULL, VIS_PROFILE), "眼型"),
    ("iris", "瞳色眼神", (VIS_HALF, VIS_FULL, VIS_PROFILE), "瞳色"),
    ("nose", "鼻型鼻梁", (VIS_HALF, VIS_FULL, VIS_PROFILE), "鼻型"),
    ("lips", "唇形唇色", (VIS_HALF, VIS_FULL, VIS_PROFILE), "唇形"),
    ("jaw", "下颌轮廓", (VIS_HALF, VIS_FULL, VIS_PROFILE), "下颌"),
    ("ears", "耳型耳廓", (VIS_HALF, VIS_FULL, VIS_PROFILE), "耳型"),
    ("signature", "唯一标志性特征", (VIS_FULL, VIS_HAND), "标志性特征"),
    ("skin", "面部肌肉与肤色", (VIS_HALF, VIS_FULL), "肤色与面部肌肉"),
)

FACE_BY_MARKER = {FACE_MARKERS[i]: item for i, item in enumerate(FACE_ITEMS)}
FACE_LABEL_BY_KEY = {item[0]: item[1] for item in FACE_ITEMS}

# 模型与人工实际写出来的短标签（`眉形` / `瞳色反光` / `鼻梁山根` / `下颌线`…）
FACE_LABEL_ALIASES: Dict[str, str] = {
    "脸型骨相": "bone", "脸型": "bone", "骨相": "bone",
    "眉形眉势": "brows", "眉形": "brows", "眉势": "brows",
    "眼型眼窝": "eyes", "眼型": "eyes", "眼窝": "eyes",
    "瞳色眼神": "iris", "瞳色": "iris", "瞳色反光": "iris", "眼神": "iris",
    "鼻型鼻梁": "nose", "鼻型": "nose", "鼻梁": "nose", "鼻梁山根": "nose",
    "唇形唇色": "lips", "唇形": "lips", "唇色": "lips",
    "下颌轮廓": "jaw", "下颌": "jaw", "下颌线": "jaw",
    "耳型耳廓": "ears", "耳型": "ears", "耳廓": "ears",
    "唯一标志性特征": "signature", "标志性特征": "signature", "唯一识别点": "signature",
    "面部肌肉与肤色": "skin", "肤色": "skin", "面部肌肉": "skin",
}
FACE_ALIAS_RE = re.compile(r"^(%s)\s*[：:]\s*(.*)$" % "|".join(
    re.escape(k) for k in sorted(FACE_LABEL_ALIASES, key=len, reverse=True)
))

COSTUME_ITEMS: Tuple[Tuple[str, str], ...] = (
    ("primary_color", "主色"),
    ("material", "材质"),
    ("layer", "层次"),
    ("pattern", "纹样"),
    ("accessories", "配饰"),
    ("wear", "磨损"),
)
COSTUME_BY_LABEL = {label: key for key, label in COSTUME_ITEMS}

# 这些词是「本章 / 本场状态」，不是永久外观。命中即从母图移出，进状态图。
STATE_WORDS = (
    "红光", "怒意", "杀意", "狠戾", "不驯", "焦灼", "压抑", "执拗", "紧张",
    "紧绷", "紧抿", "咬牙", "冷笑", "讥讽", "惊恐", "慌张", "得意", "嚣张",
    "阴狠", "怨毒", "疯狂", "狰狞", "疲惫", "虚弱", "痛苦", "悲伤", "流泪",
    "血污", "鲜血", "伤口", "流血", "染血", "喘", "颤抖", "青筋暴起",
)
STATE_RE = re.compile("|".join(re.escape(w) for w in STATE_WORDS))

GENERIC_SIGNATURE_RE = re.compile(
    r"^(?:常态中性|中性|无|无特征|无标志|普通|随从|随众|路人脸|大众脸|平常)$"
)

CLAUSE_SPLIT_RE = re.compile(r"[，,、；;]")

# 场景五件事
SCENE_ROWS = ("坐标系", "尺度参照", "地面", "空气介质", "固定物件")
SCENE_TABLE_RE = re.compile(r"^\s*\|\s*(%s)\s*\|\s*(.*?)\s*\|" % "|".join(SCENE_ROWS))

# 道具四件事
PROP_FIELDS = ("材质/颜色", "尺寸参照", "磨损状态", "唯一识别点（必填）")
PROP_BULLET_RE = re.compile(r"^\s*[-*]\s*(%s)\s*[：:]\s*(.*)$" % "|".join(re.escape(f) for f in PROP_FIELDS))

# 可读文字 / 牌匾：场景母图一律不许出现
READABLE_TEXT_RE = re.compile(r"(悬浮[^，。；]{0,16}三字|可读汉字|牌匾|匾额|刻字|碑文|文字)")
ABSTRACT_MARK = "抽象金色符纹"

# 负向词汤
NEGATIVE_SOUP_RE = re.compile(
    r"(low\s*quality|blurry|watermark|extra\s*objects|low\s*depth\s*of\s*field|"
    r"overexpos|8k|ue5|masterpiece|cinematic\s*look|gray\s*haze|human\s*body)",
    re.I,
)


# ─────────────────────────── 文本清洗 ───────────────────────────


def _clean_punct(text: str) -> str:
    text = re.sub(r"[，,]{2,}", "，", text or "")
    text = re.sub(r"[；;]{2,}", "；", text)
    text = re.sub(r"\s+", "", text)
    return text.strip("，,、；;。 ")


def _strip_measure(text: str) -> str:
    """剥掉身高 / 头身比 / 重复「身高」，保留体型描述。"""
    text = str(text or "")
    text = re.sub(r"身高\s*约?\s*\d{2,3}\s*(?:cm|CM|厘米)", "", text)
    text = re.sub(r"头身比\s*\d+(?:\s*\.\s*\d+)?", "", text)
    text = re.sub(r"(?:[，,、]?\s*身高\s*[，,、]?)", "", text)
    text = re.sub(r"(?:[，,、]?\s*(?:cm|CM|厘米)\s*[，,、]?)", "", text)
    return _clean_punct(text)


def _split_clauses(text: str) -> List[str]:
    return [c.strip() for c in CLAUSE_SPLIT_RE.split(text or "") if c.strip()]


def _drop_state_clauses(text: str) -> Tuple[str, List[str]]:
    """把一句外观拆成「永久视觉」与「状态词」两半。"""
    keep: List[str] = []
    states: List[str] = []
    for clause in _split_clauses(text):
        if STATE_RE.search(clause):
            states.append(clause)
        else:
            keep.append(clause)
    return _clean_punct("，".join(keep)), states


def sanitize_readable_text(text: str) -> str:
    """把场景里的可读文字改成抽象符纹；保留其余空间描述。"""
    text = str(text or "")
    text = READABLE_TEXT_RE.sub(ABSTRACT_MARK, text)
    text = re.sub(r"(%s)(?:、|，|。|；)+%s" % (re.escape(ABSTRACT_MARK), re.escape(ABSTRACT_MARK)), ABSTRACT_MARK, text)
    return _clean_punct(text)


def strip_labels(text: str) -> str:
    """去掉 `脸型骨相：` / `①` 这类内部 schema 标记。"""
    text = str(text or "")
    text = re.sub(r"^[%s]\s*" % re.escape(FACE_MARKERS), "", text)
    text = re.sub(r"^(?:%s)\s*[：:]\s*" % "|".join(re.escape(k) for k in FACE_LABEL_BY_KEY.values()), "", text)
    text = re.sub(r"^(?:%s)\s*[：:]\s*" % "|".join(re.escape(k) for k, _ in COSTUME_ITEMS), "", text)
    return text.strip()


def dedupe_clauses(text: str) -> str:
    seen: set[str] = set()
    out: List[str] = []
    for clause in _split_clauses(text):
        key = re.sub(r"\s+", "", clause)
        if key in seen:
            continue
        seen.add(key)
        out.append(clause)
    return "，".join(out)


def has_negative_soup(text: str) -> bool:
    return bool(NEGATIVE_SOUP_RE.search(text or ""))


# ─────────────────────────── 角色解析 ───────────────────────────


def _parse_face(face_text: str) -> Tuple[Dict[str, Fact], List[Fact], List[str]]:
    facts: Dict[str, Fact] = {}
    states: List[Fact] = []
    missing: List[str] = []
    lines = [ln.strip() for ln in str(face_text or "").splitlines() if ln.strip()]

    for line in lines:
        marker = line[0] if line and line[0] in FACE_MARKERS else ""
        item = FACE_BY_MARKER.get(marker)
        body = line
        if item:
            body = re.sub(r"^[%s]\s*" % re.escape(marker), "", body)
        # 标签式 `脸型骨相：...` / `眉形：...`
        label_hit = FACE_ALIAS_RE.match(body)
        if label_hit:
            key = FACE_LABEL_ALIASES.get(label_hit.group(1))
            if key:
                item = next((x for x in FACE_ITEMS if x[0] == key), item)
            body = label_hit.group(2)
        if not item:
            continue

        key, label, visible, _ = item
        body = _clean_punct(body)
        if key == "lips":
            body = body.replace("紧抿", "").replace("紧咬", "").replace("微抿", "")
        if key == "skin":
            body = body.replace("隐忍的", "").replace("紧绷", "线条紧实").replace("带压抑的", "")
        if key == "brows":
            body = body.replace("透出", "").replace("带着", "")

        kept, dropped = _drop_state_clauses(body)
        kept = _clean_punct(kept)
        if kept:
            facts[key] = Fact(
                key=key,
                label=label,
                text=kept,
                persistence=PERSIST_PERMANENT,
                visible_in=visible,
                evidence="PromptLocks.face",
            )
        for clause in dropped:
            states.append(Fact(
                key="state_" + key,
                label=label,
                text=clause,
                persistence=PERSIST_SCENE,
                visible_in=visible,
                evidence="PromptLocks.face",
            ))
        if not kept:
            missing.append(label)

    # ⑨ 标志性特征不能是空话
    sig = facts.get("signature")
    if not sig or GENERIC_SIGNATURE_RE.match(sig.text) or len(sig.text) < 4:
        facts.pop("signature", None)
        if "唯一标志性特征" not in missing:
            missing.append("唯一标志性特征")

    # 10 项按固定顺序补 missing
    for key, label, _visible, _desc in FACE_ITEMS:
        if key not in facts and label not in missing:
            missing.append(label)
    return facts, states, missing


def _parse_hair(hair_text: str) -> str:
    raw = str(hair_text or "")
    m = re.search(r"发型锚\s*[：:]\s*(.*?)(?:$|\n|；)", raw, re.S)
    if m:
        return _clean_punct(m.group(1))
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    for line in lines:
        if "锚" not in line and "身高" not in line and "头身比" not in line:
            return _clean_punct(strip_labels(line))
    return ""


def _parse_body(body_text: str, hair_text: str) -> Tuple[int, float, str]:
    raw = f"{body_text or ''}\n{hair_text or ''}"
    m_height = re.search(r"身高\s*约?\s*(\d{2,3})\s*(?:cm|CM|厘米)", raw)
    height = int(m_height.group(1)) if m_height else 0
    m_ratio = re.search(r"头身比\s*(\d+(?:\s*\.\s*\d+)?)", raw)
    ratio = float(m_ratio.group(1).replace(" ", "")) if m_ratio else 0.0
    build = _strip_measure(body_text)
    build = re.sub(r"^体型锚\s*[：:]\s*", "", build)
    build = strip_labels(build)
    return height, ratio, build


def _clothing_clause(text: str) -> str:
    """从设计描述里挑出服装分句，避免把「面容/体格」误当服装六项。"""
    segments = [s.strip() for s in re.split(r"[；;]", str(text or "")) if s.strip()]
    best, best_score = "", 0
    face_words = re.compile(r"面容|眉|眼|鼻|唇|肤色|骨相|下颌|颧|脸型|发")
    cloth_words = re.compile(r"布|衣|袍|衫|裙|裤|短打|长衫|甲|披风|大氅|腰带|束带|靴|鞋|履|袖|襟|领|纹|佩|牌|簪|冠")
    for seg in segments:
        score = len(cloth_words.findall(seg)) - len(face_words.findall(seg))
        if score > best_score:
            best, best_score = seg, score
    return best if best_score > 0 else ""


def _parse_costume_from_design(design_text: str) -> Dict[str, Fact]:
    seg = _clothing_clause(design_text)
    if not seg:
        return {}
    out: Dict[str, Fact] = {}
    clauses = [_clean_punct(x) for x in re.split(r"[，,、]", seg) if _clean_punct(x)]
    color_re = re.compile(r"^(?:灰|黑|白|青|蓝|红|褐|棕|墨|银|金|紫|暗|浅|深|米|赭|玄|素|赤|黄|绿)")
    fabric_re = re.compile(r"布|绸|麻|纱|棉|丝|皮|革|毛|锦|缎|铁|铜|木|玉|草")
    garment_re = re.compile(r"衣|袍|衫|裙|裤|短打|长衫|甲|披风|大氅|腰带|束带|靴|鞋|履|袖|襟|领")
    pattern_re = re.compile(r"纹|素面|无花|无饰")
    accessory_re = re.compile(r"佩|牌|簪|冠|戒|镯|链|坠|袋|囊|腰带|束带")
    wear_re = re.compile(r"磨损|破损|污渍|血迹|补丁|旧|新|整洁|褶皱|起毛|磨破")
    for clause in clauses:
        if "primary_color" not in out and color_re.search(clause) and not fabric_re.fullmatch(clause):
            out["primary_color"] = Fact("primary_color", "主色", clause, evidence="Look.design_text")
        elif "material" not in out and fabric_re.search(clause) and not garment_re.search(clause):
            out["material"] = Fact("material", "材质", clause, evidence="Look.design_text")
        elif "pattern" not in out and pattern_re.search(clause):
            out["pattern"] = Fact("pattern", "纹样", clause, evidence="Look.design_text")
        elif "layer" not in out and garment_re.search(clause):
            out["layer"] = Fact("layer", "层次", clause, evidence="Look.design_text")
        elif "accessories" not in out and accessory_re.search(clause):
            out["accessories"] = Fact("accessories", "配饰", clause, evidence="Look.design_text")
        elif "wear" not in out and wear_re.search(clause):
            out["wear"] = Fact("wear", "磨损", clause, evidence="Look.design_text")
    return out


def _parse_costume_english(text: str) -> Dict[str, str]:
    """从英文外观锁回填服装六项；只翻译已知短语，未知不猜。"""
    t = str(text or "")
    fields = {
        "primary_color": r"costume main color:\s*([^;]+)",
        "material": r"fabric:\s*([^;]+)",
        "layer": r"garment layering:\s*([^;]+)",
        "pattern": r"pattern:\s*([^;]+)",
        "accessories": r"accessories:\s*([^;]+)",
        "wear": r"wear:\s*([^;.]+)",
    }
    raw = {k: (re.search(p, t, re.I).group(1).strip().lower() if re.search(p, t, re.I) else "") for k, p in fields.items()}
    colors = {
        "grey-brown": "灰褐色", "gray-brown": "灰褐色", "grey": "灰色", "gray": "灰色",
        "black": "黑色", "white": "白色", "dark brown": "深褐色", "crimson": "深红色",
        "deep crimson": "深赤色", "dark brown": "深褐色",
    }
    fabrics = {
        "coarse cloth": "粗布", "linen": "麻布", "silk": "丝绸", "leather": "皮革",
        "cotton": "棉布", "brocade": "锦缎", "fur": "毛皮",
    }
    patterns = {"plain, no pattern": "无纹饰", "no pattern": "无纹饰", "cloud pattern": "云纹", "floral pattern": "花鸟纹"}
    accessories = {"none": "无", "wooden tag": "木牌", "sash": "腰带", "belt": "腰带", "jade pendant": "玉佩"}
    wears = {
        "frayed, rubbed and torn edges of the garment": "衣缘磨破、起毛、有撕裂",
        "frayed, rubbed and dusty hem and edges": "衣摆与衣缘磨破、起毛、沾尘",
        "frayed": "边缘磨破、起毛", "worn": "有穿着磨损",
    }
    out: Dict[str, str] = {}
    if colors.get(raw["primary_color"]):
        out["primary_color"] = colors[raw["primary_color"]]
    if fabrics.get(raw["material"]):
        out["material"] = fabrics[raw["material"]]
    if raw["layer"]:
        layer = raw["layer"]
        if "single simple crude grey garment" in layer:
            out["layer"] = "单层简陋灰衣" + ("，无层叠袍服" if "no layered robe" in layer else "")
        elif "robe" in layer:
            out["layer"] = "袍服"
    if patterns.get(raw["pattern"]):
        out["pattern"] = patterns[raw["pattern"]]
    if accessories.get(raw["accessories"]):
        out["accessories"] = accessories[raw["accessories"]]
    if wears.get(raw["wear"]):
        out["wear"] = wears[raw["wear"]]
    return out


def _costume_value_valid(key: str, text: str) -> bool:
    t = str(text or "").strip()
    if not t or re.search(r"面容|眉|眼|鼻|唇|肤色|骨相|下颌|颧|脸型|体格|少年", t):
        return False
    checks = {
        "primary_color": r"灰|黑|白|青|蓝|红|褐|棕|墨|银|金|紫|米|赭|玄|赤|黄|绿",
        "material": r"布|绸|麻|纱|棉|丝|皮|革|毛|锦|缎|铁|铜|木|玉|草",
        "layer": r"衣|袍|衫|裙|裤|短打|长衫|甲|披风|大氅|腰带|束带|靴|鞋|履|袖|襟|领",
        "pattern": r"纹|素面|无花|无饰|压线|领缘|^无$",
        "accessories": r"佩|牌|簪|冠|戒|镯|链|坠|袋|囊|腰带|束带|护腕|绑带|腕|无",
        "wear": r"磨损|破损|污渍|血迹|血|污染|补丁|旧|新|整洁|褶皱|起毛|磨破",
    }
    return bool(re.search(checks.get(key, r"."), t))


def _parse_costume(outfit_form: str, design_text: str, english_lock: str = "", traits_text: str = "") -> Dict[str, Fact]:
    facts: Dict[str, Fact] = {}
    lines = [ln.strip() for ln in str(outfit_form or "").splitlines() if ln.strip()]
    for line in lines:
        marker = line[0] if line and line[0] in FACE_MARKERS else ""
        if not marker:
            continue
        body = re.sub(r"^[%s]\s*" % re.escape(marker), "", line)
        m = re.match(r"^(%s)\s*[：:]\s*(.*)$" % "|".join(
            re.escape(label) for _key, label in COSTUME_ITEMS
        ), body)
        if m:
            key = COSTUME_BY_LABEL.get(m.group(1))
            value = _clean_punct(m.group(2))
            if key and _costume_value_valid(key, value):
                facts[key] = Fact(key=key, label=m.group(1), text=value, evidence="PromptLocks.outfit_form")
    if len(facts) == len(COSTUME_ITEMS):
        result = facts
    else:
        result = _parse_costume_from_design(design_text)
        en = _parse_costume_english(english_lock)
        for key, label in COSTUME_ITEMS:
            if key not in result and en.get(key):
                result[key] = Fact(key=key, label=label, text=en[key], evidence="PromptLocks.outfit_detail")
    # 原著动作特征里明确出现的腰间令牌/玉佩等，优先于外观锁的「无配饰」
    m = re.search(r"(?:腰间|腰侧|佩戴|悬)[^，；。]{0,12}(?:令牌|腰牌|玉佩|护符|香囊|荷包)", str(traits_text or ""))
    if m:
        result["accessories"] = Fact("accessories", "配饰", m.group(0), evidence="CharacterTrait.visual_cue_cn")
    return result


def _english_lock_valid(text: str) -> bool:
    t = str(text or "")
    if len(t) < 120 or not re.search(r"\b\d{1,2}-year-old\b", t):
        return False
    keys = ("face", "brow", "eye", "nose", "lip", "jaw", "ear", "skin", "costume", "hair")
    return sum(1 for k in keys if re.search(k, t, re.I)) >= 6


# ─────────────────────────── 场景解析 ───────────────────────────


def _parse_scene_table(face_text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for line in str(face_text or "").splitlines():
        m = SCENE_TABLE_RE.match(line)
        if m:
            out[m.group(1)] = _clean_punct(m.group(2))
    return out


def _parse_scene_prose(face_text: str) -> Dict[str, str]:
    """解析编译器写的「母版五件事：坐标系：…；地面：…」散文，避免退回设计文时错配。"""
    m = re.search(r"母版五件事[：:]\s*(.+)", str(face_text or ""), re.S)
    if not m:
        return {}
    out: Dict[str, str] = {}
    labels = "坐标系|尺度参照|地面|空气介质|固定物件"
    for seg in re.split(r"[；;]\s*", m.group(1).replace("\n", " ")):
        mm = re.match(rf"(?:{labels})[：:]\s*(.+)", seg.strip())
        if not mm:
            continue
        label = re.match(rf"({labels})[：:]", seg.strip())
        if label:
            out[label.group(1)] = _clean_punct(mm.group(1))
    return out


def _parse_scene_from_design(design_text: str) -> Dict[str, str]:
    """设计描述通常按 `；` 写「坐标系；光线；物件；氛围」。"""
    parts = [p.strip() for p in re.split(r"[；;]", str(design_text or "")) if p.strip()]
    out: Dict[str, str] = {}
    for p in parts:
        if "光" in p and "空气介质" not in out:
            out["空气介质"] = _clean_punct(p)
        elif ("、" in p or "／" in p or "/" in p) and "固定物件" not in out and not p.startswith("以"):
            out["固定物件"] = _clean_punct(p)
        elif p.startswith("以") and "坐标系" not in out:
            out["坐标系"] = _clean_punct(p)
    if parts and "坐标系" not in out:
        out["坐标系"] = _clean_punct(parts[0])
    return out


def _split_objects(text: str) -> List[str]:
    text = sanitize_readable_text(text)
    parts = re.split(r"[／/、，,]|以及|和", text)
    # 场景固定物件只保留环境物；角色/主角/人影及其手持物属于前景人物层，不属于场景母版
    return [
        _clean_punct(p) for p in parts
        if _clean_punct(p) and not re.search(r"(主角|少年|少女|人物|人影|手中|持剑)", p)
    ]


def _scene_variant(name: str) -> Tuple[str, str]:
    """通用「父场景名 + 前/内/外/不明」命名约定；父名必须来自项目 registry。"""
    n = norm_name(name)
    m = re.match(r"^(.{2,}?)(前|内|外|不明)$", n)
    if m and m.group(1) != n:
        return m.group(1), m.group(2)
    return n, ""


# ─────────────────────────── 道具解析 ───────────────────────────


def _parse_prop_detail(outfit_detail: str, design_text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for line in str(outfit_detail or "").splitlines():
        m = PROP_BULLET_RE.match(line)
        if m:
            out[m.group(1)] = _clean_punct(m.group(2))
    if not out and design_text:
        out["材质/颜色"] = _clean_punct(design_text)
    return out


def _resolve_prop_kind(explicit: str = "") -> str:
    """道具子类型只接受显式登记；未知时使用通用实体道具，不按名称/文案猜测。"""
    return explicit if explicit in ("physical_object", "vfx_energy_sigil", "worn_accessory") else "physical_object"


# ─────────────────────────── 主解析入口 ───────────────────────────


def _base_look(identity: Any, registry: Any) -> Any:
    if registry is None:
        return None
    looks = getattr(registry, "looks", {}) or {}
    candidates = [lk for lk in looks.values() if getattr(lk, "entity_id", "") == identity.entity_id]
    if not candidates:
        return None
    return next((lk for lk in candidates if getattr(lk, "variant_type", "") == "base"), candidates[0])


def registry_kind(identity: Any) -> str:
    """运行时唯一类型真源；历史错型只能由显式 rekind_identity 迁移改变。"""
    return str(getattr(identity, "kind", "") or "")


def _parse_identity(identity: Any, registry: Any, kind: str, design_text: str) -> AssetFacts:
    locks = getattr(identity, "prompt_locks", None)
    facts = AssetFacts(
        code=str(getattr(identity, "base_code", "") or ""),
        name=str(getattr(identity, "canonical_name", "") or ""),
        kind=kind,
        registry_kind=str(getattr(identity, "kind", "") or ""),
        design_text=str(design_text or ""),
    )
    if kind == "character":
        face_text = str(getattr(locks, "face", "") or "")
        hair_text = str(getattr(locks, "hair", "") or "")
        body_text = str(getattr(locks, "body", "") or "")
        outfit_form = str(getattr(locks, "outfit_form", "") or "")
        outfit_detail = str(getattr(locks, "outfit_detail", "") or "")
        if not face_text and design_text:
            face_text = design_text
        face_facts, face_states, face_missing = _parse_face(face_text)
        facts.facts.update(face_facts)
        facts.states.extend(face_states)
        facts.missing.extend(face_missing)
        state_cues = str(getattr(locks, "state_cues", "") or "")
        for cue in (x.strip() for x in re.split(r"[；;、]", state_cues)):
            if cue and not any(cue == s.text for s in facts.states):
                facts.states.append(Fact("state_cue", "状态", cue, visible_in=(VIS_HALF, VIS_CLOSE)))
        height, ratio, build = _parse_body(body_text, hair_text)
        if height:
            facts.facts["height_cm"] = Fact("height_cm", "身高", str(height), visible_in=(VIS_FULL, VIS_HALF))
        else:
            facts.missing.append("身高")
        if ratio:
            facts.facts["head_ratio"] = Fact("head_ratio", "头身比", str(ratio), visible_in=(VIS_FULL, VIS_HALF))
        else:
            facts.missing.append("头身比")
        if build:
            facts.facts["build"] = Fact("build", "体型", build, visible_in=(VIS_HALF, VIS_FULL))
        else:
            facts.missing.append("体型")
        hair = _parse_hair(hair_text)
        if hair:
            facts.facts["hair"] = Fact("hair", "发型", hair, visible_in=(VIS_HALF, VIS_FULL, VIS_PROFILE))
        else:
            facts.missing.append("发型")
        costume = _parse_costume(
            outfit_form, design_text, outfit_detail,
            traits_text="；".join(str(t.visual_cue_cn or "") for t in getattr(identity, "traits", []) or []),
        )
        facts.facts.update(costume)
        for key, label in COSTUME_ITEMS:
            if key not in costume:
                facts.missing.append(label)
        if _english_lock_valid(outfit_detail):
            facts.english_lock = outfit_detail.strip()
            age_m = re.search(r"\b(\d{1,2})-year-old\b", outfit_detail)
            if age_m:
                facts.facts["age"] = Fact("age", "年龄", age_m.group(1), visible_in=(VIS_HALF, VIS_FULL))
            # 中文 ⑨ 常被写成「常态中性」；英文锁里的 signature 才是真事实
            if not facts.get("signature"):
                sig_m = re.search(r"signature:\s*([^;]+)", outfit_detail, re.I)
                if sig_m:
                    zh_sig = {
                        "a habitual sneering lift at the corners of the mouth": "习惯性嘴角上扬，带讥讽",
                    }.get(sig_m.group(1).strip().lower(), "")
                    if zh_sig:
                        facts.facts["signature"] = Fact(
                            "signature", "唯一标志性特征", zh_sig,
                            visible_in=(VIS_HALF, VIS_FULL, VIS_PROFILE, VIS_CLOSE),
                        )
        else:
            age_m = re.search(r"(\d{1,2})\s*岁", f"{body_text}\n{hair_text}\n{design_text}")
            if age_m:
                facts.facts["age"] = Fact("age", "年龄", age_m.group(1), visible_in=(VIS_HALF, VIS_FULL))
            else:
                facts.missing.append("年龄")
        if re.search(r"\bmale\b", outfit_detail, re.I):
            facts.facts["gender"] = Fact("gender", "性别", "男")
        elif re.search(r"\bfemale\b", outfit_detail, re.I):
            facts.facts["gender"] = Fact("gender", "性别", "女")

    elif kind == "scene":
        face_text = str(getattr(locks, "face", "") or "")
        table = _parse_scene_table(face_text) or _parse_scene_prose(face_text)
        if not table:
            table = _parse_scene_from_design(design_text)
        coord = table.get("坐标系", "")
        scale = table.get("尺度参照", "")
        ground = table.get("地面", "")
        medium = table.get("空气介质", "")
        objects = _split_objects(table.get("固定物件", ""))
        if coord:
            facts.facts["coord"] = Fact("coord", "坐标系", sanitize_readable_text(coord))
        else:
            facts.missing.append("坐标系")
        if scale:
            facts.facts["scale"] = Fact("scale", "尺度参照", scale)
        if ground:
            facts.facts["ground"] = Fact("ground", "地面", sanitize_readable_text(ground))
        else:
            facts.missing.append("地面")
        if medium:
            facts.facts["medium"] = Fact("medium", "空气介质", medium)
        if objects:
            facts.facts["fixed_objects"] = Fact("fixed_objects", "固定物件", "、".join(objects))
        else:
            facts.missing.append("固定物件")
        if len(objects) < 2:
            facts.missing.append("固定物件不足 2 件")
        english = str(getattr(locks, "outfit_detail", "") or "")
        if english and re.search(r"[A-Za-z]{5,}", english):
            facts.extra["english_space"] = english.strip()
        # 结构化布局：显式 scene_layout 优先；旧快照从坐标系/固定物件文本确定性回填，
        # 不猜罗盘朝向——解析不出来就保持空，由布局门禁提示补写。
        stored_layout = getattr(locks, "scene_layout", None)
        layout = stored_layout.model_copy(deep=True) if stored_layout else SceneLayout()
        if not layout.layout_text:
            layout.layout_text = coord
        text_parsed = parse_layout_text(coord)
        layout = merge_layout(layout, text_parsed)
        if not layout.anchors:
            layout.anchors = anchors_from_objects_text("、".join(objects))
        else:
            known = {norm_name(a.name) for a in layout.anchors}
            for anchor in anchors_from_objects_text("、".join(objects)):
                if norm_name(anchor.name) not in known:
                    layout.anchors.append(anchor)
        facts.scene_layout = layout
        variant = _scene_variant(facts.name)[1]
        if variant:
            facts.variant = variant

    elif kind == "prop":
        detail = _parse_prop_detail(str(getattr(locks, "outfit_detail", "") or ""), design_text)
        props = {
            "material": ("材质与颜色", detail.get("材质/颜色", "")),
            "size": ("尺寸参照", detail.get("尺寸参照", "")),
            "wear": ("磨损状态", detail.get("磨损状态", "")),
            "unique": ("唯一识别点", detail.get("唯一识别点（必填）", "")),
        }
        for key, (label, text) in props.items():
            if text:
                facts.facts[key] = Fact(key, label, text)
            else:
                facts.missing.append(label)
        if facts.get("unique") and GENERIC_SIGNATURE_RE.match(facts.get("unique")):
            facts.facts.pop("unique", None)
            facts.missing.append("唯一识别点")
        facts.prop_kind = _resolve_prop_kind(str(getattr(locks, "prop_kind", "") or ""))
        english = str(getattr(locks, "silhouette", "") or "")
        if english and re.search(r"[A-Za-z]{5,}", english):
            facts.extra["english_shape"] = english.strip()

    elif kind == "group":
        face_text = str(getattr(locks, "face", "") or "")
        outfit = str(getattr(locks, "outfit_form", "") or "")
        # 群像卡 ① 统一制式是唯一真源；不要把整张 7 字段卡或单幅提示词塞进 uniform
        m = re.search(r"①\s*统一制式[：:]\s*([^\n]+)", face_text)
        uniform = m.group(1).strip() if m else ""
        if not uniform:
            uniform = design_text
        if uniform:
            facts.facts["uniform"] = Fact("uniform", "统一制式", uniform)
        else:
            facts.missing.append("统一制式")
        gc = getattr(identity, "group_count", None)
        count = int(getattr(gc, "script", 0) or getattr(gc, "count", 0) or 0) if gc else 0
        if not count:
            m = re.search(r"(\d+)\s*人", design_text)
            count = int(m.group(1)) if m else 0
        if not count:
            # 群像卡 ⑤ 已写「同框 3~5 人」时，取下界作为基准人数，并保留原始区间供编译
            m = re.search(r"(?:同框|数量与密度基准[：:][^0-9]*)\s*(\d+)\s*[~～\-—至]\s*(\d+)\s*人", face_text)
            if m:
                count = int(m.group(1))
                facts.extra["count_range"] = f"{m.group(1)}~{m.group(2)} 人"
        facts.group_count = count
        if not count:
            facts.missing.append("人数")
        text = "；".join(x for x in (uniform, face_text, outfit, design_text) if x)
        m = re.search(r"(列队|散开|环形|前后|左右|方阵|堵路|围)", text)
        if m:
            facts.facts["formation"] = Fact("formation", "队形", m.group(1))

    facts.must_keep = _derive_must_keep(facts)
    return facts


def _derive_must_keep(facts: AssetFacts) -> List[str]:
    if facts.kind == "character":
        keys = ("bone", "hair", "primary_color", "material")
        out = [facts.get(k) for k in keys if facts.get(k)]
        return [x for x in out if x]
    if facts.kind == "scene":
        return [facts.get("coord"), facts.get("fixed_objects")] if facts.get("coord") else []
    if facts.kind == "prop":
        return [facts.get("unique")] if facts.get("unique") else []
    if facts.kind == "group":
        return [facts.get("uniform")] if facts.get("uniform") else []
    return []


def _alias_key(name: str) -> str:
    return norm_name(name)


def _fact_score(f: AssetFacts) -> float:
    score = len([x for x in f.facts.values() if x.text])
    score += 20 if f.english_lock else 0
    score += 10 if f.extra.get("english_space") or f.extra.get("english_shape") else 0
    score += min(len(f.design_text), 200) / 100.0
    return score


def _merge_facts(target: AssetFacts, source: AssetFacts) -> None:
    for key, fact in source.facts.items():
        if key not in target.facts and fact.text:
            target.facts[key] = fact
    if not target.english_lock and source.english_lock:
        target.english_lock = source.english_lock
    if not target.design_text and source.design_text:
        target.design_text = source.design_text
    for key, value in source.extra.items():
        target.extra.setdefault(key, value)
    if source.scene_layout is not None:
        target.scene_layout = merge_layout(target.scene_layout, source.scene_layout)


def _replace_facts(target: AssetFacts, source: AssetFacts) -> None:
    """同类型同名/变体：采用更完整的一份事实，但保留自身名称与变体标记。"""
    own_layout = target.scene_layout
    target.facts = dict(source.facts)
    target.states = list(source.states)
    target.english_lock = source.english_lock
    if not target.design_text:
        target.design_text = source.design_text
    target.extra.update(source.extra)
    target.prop_kind = source.prop_kind or target.prop_kind
    target.group_count = source.group_count or target.group_count
    # 自身显式布局字段优先，父/别名候选只补空
    target.scene_layout = merge_layout(own_layout, source.scene_layout)


def _recompute_missing(facts: AssetFacts) -> None:
    missing: List[str] = []
    if facts.kind == "character":
        for key in ("height_cm", "head_ratio", "build", "hair", "age"):
            if not facts.get(key):
                # 身高 + 头身比已经能锁比例；体型描述缺失只作为轻缺口，不阻断出图
                if key == "build" and facts.get("height_cm") and facts.get("head_ratio"):
                    continue
                missing.append({
                    "height_cm": "身高", "head_ratio": "头身比", "build": "体型",
                    "hair": "发型", "age": "年龄",
                }[key])
        face_count = len([k for k in FACE_LABEL_BY_KEY if k in facts.facts])
        if face_count < 6:
            missing.append(f"外观不足（{face_count}/10）")
        for key, label in COSTUME_ITEMS:
            if not facts.get(key):
                missing.append(label)
        if not facts.get("signature"):
            missing.append("唯一标志性特征")
    elif facts.kind == "scene":
        for key, label in (("coord", "坐标系"), ("ground", "地面")):
            if not facts.get(key):
                missing.append(label)
        objs = _split_objects(facts.get("fixed_objects"))
        if len(objs) < 2:
            missing.append("固定物件不足 2 件")
        # 布局门禁：反打/俯瞰要几何编译，缺主视角朝向或缺带方位锚点时提示补写。
        layout = facts.scene_layout
        if layout is None or not layout.camera_facing:
            missing.append("母版主视角朝向")
        if layout is None or not any(a.position for a in layout.anchors):
            missing.append("固定物件方位")
    elif facts.kind == "prop":
        for key, label in (("material", "材质与颜色"), ("size", "尺寸参照"), ("unique", "唯一识别点")):
            if not facts.get(key):
                missing.append(label)
    elif facts.kind == "group":
        if not facts.get("uniform"):
            missing.append("统一制式")
        if not facts.group_count:
            missing.append("人数")
    if facts.kind == "scene" and facts.variant and facts.variant not in ("前", "内", "外"):
        missing.append(f"变体语义（{facts.variant}）")
    facts.missing = _dedupe_list(missing)


def resolve_facts(registry: Any, identity: Any, *, style_zh: str = "", style_en: str = "") -> AssetFacts:
    """按 registry.kind + 归一名称解析事实；只借用同类型候选，绝不跨类型猜真源。"""
    base_look = _base_look(identity, registry)
    design = str(getattr(base_look, "design_text", "") or "") if base_look else ""
    kind = registry_kind(identity)
    facts = _parse_identity(identity, registry, kind, design)
    facts.style_zh = style_zh
    facts.style_en = style_en

    # 同名 / 同父名候选
    key = _alias_key(facts.name)
    parent, variant = _scene_variant(facts.name)
    candidates: List[AssetFacts] = []
    for other in getattr(registry, "identities", {}).values():
        if other.entity_id == identity.entity_id:
            continue
        other_design = ""
        other_look = _base_look(other, registry)
        if other_look:
            other_design = str(getattr(other_look, "design_text", "") or "")
        other_kind = registry_kind(other)
        if other_kind != kind:
            continue
        other_key = _alias_key(getattr(other, "canonical_name", "") or "")
        if other_key != key and not (parent and other_key == parent):
            continue
        candidates.append(_parse_identity(other, registry, other_kind, other_design))

    if kind == "scene" and variant and parent:
        scene_parents = [c for c in candidates if c.registry_kind == "scene"]
        facts.parent_code = next(
            (c.code for c in scene_parents if _alias_key(c.name) == parent and not c.variant),
            "",
        )
        if not facts.parent_code:
            facts.parent_code = next((c.code for c in scene_parents if _alias_key(c.name) == parent), "")

    if candidates:
        candidates.sort(key=lambda c: (_fact_score(c), c.registry_kind == kind))
        best = candidates[-1]
        own_score = _fact_score(facts)
        best_score = _fact_score(best)
        # 同类型的「正确记录」更完整时采用；类型始终以 registry.kind 为准
        if best_score > own_score + 3 or best_score > own_score:
            _replace_facts(facts, best)
            facts.alias_of = best.code
            facts.source = f"alias:{best.code}"
            if kind == "scene" and variant:
                facts.parent_code = facts.parent_code or best.code
        elif best_score > own_score:
            _merge_facts(facts, best)
            facts.alias_of = best.code
            facts.source = f"alias:{best.code}"

    if kind == "scene" and facts.variant and facts.variant not in ("前", "内", "外"):
        facts.missing.append(f"变体语义（{facts.variant}）")

    facts.missing = _dedupe_list(facts.missing)
    _recompute_missing(facts)
    facts.must_keep = _derive_must_keep(facts)
    return facts


def _dedupe_list(items: Iterable[str]) -> List[str]:
    out: List[str] = []
    for item in items:
        if item and item not in out:
            out.append(item)
    return out
