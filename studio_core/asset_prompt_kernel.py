#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""asset_prompt_kernel.py — 资产提示词编译器 v2（角色 / 场景 / 道具 / 群像）。

输入 `AssetFacts`，输出 `PromptPack`：
- 纯函数、零网络、零付费；同样的 facts + profile 必得同样的文本；
- 五段式：用途/画幅 → 画风/材质 → 主体锚点 → 可见细节 → 布光/景深/收束；
- 只写「当前机位看得见」的事实；瞬时状态进状态图，不进母图；
- 下游视角只写 delta（机位/姿态/光），身份交给 `reference_roles`；
- 一份 facts 可编出 seedream / gpt_image / gemini / generic 四种方言。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from studio_core.asset_facts import (
    FACE_ITEMS,
    FACE_LABEL_BY_KEY,
    COSTUME_ITEMS,
    AssetFacts,
    VIS_CLOSE,
    VIS_FULL,
    VIS_HALF,
    VIS_HAND,
    VIS_PROFILE,
    VIS_WIDE,
    dedupe_clauses,
    has_negative_soup,
    sanitize_readable_text,
)
from studio_core.scene_layout import (
    SceneLayout,
    high_angle_delta_sentences,
    reverse_delta_sentences,
)

PROFILES: Dict[str, Dict[str, Any]] = {
    "generic": {"key": "generic", "max_chars": 420, "view_max": 340, "ref_style": "zh", "segments": False},
    "seedream": {"key": "seedream", "max_chars": 380, "view_max": 300, "ref_style": "zh", "segments": False},
    "gpt_image": {"key": "gpt_image", "max_chars": 400, "view_max": 310, "ref_style": "en", "segments": True},
    "gemini": {"key": "gemini", "max_chars": 360, "view_max": 290, "ref_style": "image", "segments": False},
}

LABEL_LEAK_RE = re.compile(
    r"(脸型骨相|眉形眉势|眼型眼窝|瞳色眼神|鼻型鼻梁|唇形唇色|下颌轮廓|耳型耳廓|"
    r"唯一标志性特征|面部肌肉与肤色|主色|材质|层次|纹样|配饰|磨损)\s*[：:]"
)
DUP_TOKEN_RE = re.compile(r"(身高\s*[，,]\s*身高|(\b[\u4e00-\u9fa5]{2,6})\s*[，,]\s*\2)")
EMPTY_SLOT_RE = re.compile(r"[：:]\s*[；;。]|[，,]\s*[，,]")
ZERO_COUNT_RE = re.compile(r"\b0\s*人")
CONTRADICTION_RE = re.compile(
    r"(红光[^。；]{0,12}平静|平静[^。；]{0,12}红光|怒意[^。；]{0,12}中性|中性[^。；]{0,12}怒意|"
    r"血污[^。；]{0,12}干净|干净[^。；]{0,12}血污)"
)
READABLE_SCENE_RE = re.compile(r"(三字|可读汉字|牌匾|匾额|刻字|碑文)")


@dataclass
class PromptPack:
    code: str
    name: str
    kind: str
    role: str
    profile: str
    text: str
    reference_roles: List[Dict[str, Any]] = field(default_factory=list)
    must_keep: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    needs_facts: bool = False
    issues: List[str] = field(default_factory=list)
    prompt_hash: str = ""

    def to_json(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "kind": self.kind,
            "role": self.role,
            "profile": self.profile,
            "text": self.text,
            "reference_roles": self.reference_roles,
            "must_keep": self.must_keep,
            "missing": self.missing,
            "needs_facts": self.needs_facts,
            "issues": self.issues,
            "prompt_hash": self.prompt_hash,
        }


# ─────────────────────────── 通用工具 ───────────────────────────


def _num(text: str, default: str = "") -> str:
    t = str(text or "")
    m = re.search(r"\d+(?:\.\d+)?", t)
    return m.group(0) if m else default


def _age(facts: AssetFacts) -> int:
    return int(_num(facts.get("age"), "0") or 0)


def _height(facts: AssetFacts) -> int:
    return int(_num(facts.get("height_cm"), "0") or 0)


def _ratio(facts: AssetFacts) -> str:
    return str(facts.get("head_ratio")).rstrip("0").rstrip(".") if facts.get("head_ratio") else ""


def _gender_cn(facts: AssetFacts) -> str:
    g = facts.get("gender")
    if g == "男":
        return "少年" if _age(facts) < 25 else "男子"
    if g == "女":
        return "少女" if _age(facts) < 25 else "女子"
    return "人物"


def _ensure_end(text: str, mark: str = "。") -> str:
    text = text.strip()
    if not text:
        return ""
    return text if text[-1] in "。！？；" else text + mark


def _join(parts: Sequence[str], sep: str = " ") -> str:
    return sep.join(p.strip() for p in parts if p and p.strip())


def _clean_costume_wear(text: str) -> str:
    text = str(text or "")
    text = text.replace("血渍", "深色旧渍").replace("鲜血", "深色旧渍").replace("血污", "深色旧渍")
    return text


def _compact_colors(text: str) -> str:
    text = re.sub(r"#[0-9A-Fa-f]{3,8}", "", text or "")
    text = text.replace("+", "、").replace("＋", "、")
    text = re.sub(r"[，,、\s]+", "、", text).strip("、 ")
    return text


_STYLE_CACHE: Dict[str, str] = {}


def compact_style(style_zh: str, kind: str = "character") -> str:
    """把 300 字画风锁压成 70–110 字的可执行画风句，去掉 hex / 括号 / 无关材质。"""
    key = f"{kind}:{style_zh}"
    if key in _STYLE_CACHE:
        return _STYLE_CACHE[key]

    raw = str(style_zh or "").strip()
    if raw:
        # 允许直接传 03-画风锁.md 全文：只取含「国风 / 风格化 / PBR / CGI」的那一行
        lines = []
        for line in raw.splitlines():
            s = line.strip().strip("`").strip()
            if not s or s.startswith("#") or s.startswith(">"):
                continue
            if any(k in s for k in ("国风", "风格化", "PBR", "CGI", "次世代")):
                lines.append(s)
        raw = max(lines, key=len) if lines else raw
    if not raw:
        raw = "国风玄幻游戏美术，风格化 CGI 三维半写实渲染，雕塑感造型与物理材质（PBR）；低饱和色彩"

    first = re.split(r"；|色彩\s*[：:]|材质表现\s*[：:]", raw)[0].strip("；。 ")
    base = re.search(r"基础\s*[：:]\s*([^；;]+)", raw)
    accent = re.search(r"点缀\s*[：:]\s*([^；;]+)", raw)
    material = re.search(r"材质表现\s*[：:]\s*([^；;]+)", raw)

    parts = [first]
    if base:
        parts.append("低饱和" + _compact_colors(base.group(1)) + "为基底")
    if accent:
        parts.append(_compact_colors(accent.group(1)) + "仅作局部点缀")
    if kind == "character":
        parts.append("皮肤次表面散射、单根发丝可见")
    elif kind == "group":
        parts.append("群像统一制式、个体五官弱化")
    elif kind == "scene":
        parts.append("场景空间完整、边缘到边缘清晰")
    elif kind == "prop":
        parts.append("单件道具展示、材质微观可读")

    out = "，".join(p for p in parts if p)
    out = re.sub(r"，{2,}", "，", out)
    if kind == "character":
        # 角色母图只保留色名；hex 色值是场景/画风环境参数，写进角色会覆盖服装主色
        out = re.sub(r"#[0-9A-Fa-f]{3,8}", "", out)
        out = re.sub(r"\s+", " ", out).strip(" ，")
    _STYLE_CACHE[key] = out
    return out


def _style_for(facts: AssetFacts) -> str:
    return compact_style(facts.style_zh, facts.kind)


def _profile(profile: str) -> Dict[str, Any]:
    return PROFILES.get(profile) or PROFILES["generic"]


def _ref_clause(facts: AssetFacts, profile: str, ref_code: str, role: str = "身份") -> str:
    p = _profile(profile)
    code = ref_code or facts.code
    if p["ref_style"] == "en":
        return (
            f"Use Image 1 ({code} appearance) as the identity reference. "
            f"Keep face, brows, eyes, iris color, nose, lips, hairstyle and costume unchanged; "
            f"change only the camera angle, pose and lighting."
        )
    if p["ref_style"] == "image":
        return (
            f"Image 1: identity reference ({code} appearance). "
            f"Keep face, brows, eyes, iris color, nose, lips, hairstyle and costume unchanged; "
            f"change only the camera angle, pose and lighting."
        )
    return (
        f"以图 1（{code} 母图）为唯一{role}参考：保持脸型、眉形、眼型、瞳色、鼻唇、发型、"
        f"服制主色与磨损不变，只改变机位、姿态与光照。"
    )


def _ref_clause_full_body(facts: AssetFacts, profile: str) -> str:
    """全身衍生视角（side/back）双参考声明：半身母图锁脸，正面全身锁服制与鞋履。

    半身母图里没有下半身，单参考时模型只能编造裤装/鞋履——这是 side/back
    与 back 同源的信息量缺口，统一用双参考补齐（image_runner 同步强制双图）。
    """
    p = _profile(profile)
    if p["ref_style"] in ("en", "image"):
        return (
            f"Image 1 ({facts.code} appearance) locks face and hairstyle; "
            f"Image 2 ({facts.code} full body) locks full costume, hem length and shoes. "
            "Keep identity, hairstyle and costume unchanged; change only the camera position."
        )
    return (
        f"以图 1（{facts.code} 母图）锁脸与发型、图 2（{facts.code} 正面全身）锁服制与鞋履，只改变相机机位。"
    )


def _ref_roles(facts: AssetFacts, role: str) -> List[Dict[str, Any]]:
    if role in ("appearance", "location", "prop_form", "crowd_uniform"):
        return []
    if facts.kind == "character":
        refs = [{
            "image": f"{facts.code}/appearance",
            "role": "face+hair+costume",
            "must_keep": [x for x in (facts.get("bone"), facts.get("hair"), facts.get("primary_color")) if x],
        }]
        if role in ("side", "back"):
            refs.append({
                "image": f"{facts.code}/full_body_proportion",
                "role": "full costume+hem+shoes",
                "must_keep": [x for x in (facts.get("layer"), facts.get("primary_color")) if x],
            })
        return refs
    if facts.kind == "scene":
        parent = facts.parent_code or facts.code
        layout = facts.scene_layout
        keep = [x for x in (facts.get("coord"), facts.get("fixed_objects")) if x]
        if layout is not None and layout.camera_facing:
            keep.append(f"母版主视角朝{layout.camera_facing}")
        return [{
            "image": f"{parent}/location",
            "role": "space+fixed_objects",
            "must_keep": keep,
        }]
    if facts.kind == "prop":
        return [{
            "image": f"{facts.code}/prop_form",
            "role": "shape+material+unique_mark",
            "must_keep": [x for x in (facts.get("material"), facts.get("unique")) if x],
        }]
    return []


# ─────────────────────────── 角色 ───────────────────────────


def _shorten(text: str, max_clauses: int = 2, max_chars: int = 42) -> str:
    """把一条外观事实压到 1–3 个分句；去掉「衬出 / 透出 / 显得」这类解释。"""
    clauses = [c.strip() for c in re.split(r"[，,；;]", str(text or "")) if c.strip()]
    keep: List[str] = []
    for clause in clauses:
        if re.search(r"(衬出|透出|显得|带着|透着|隐忍|坚韧|不驯|焦灼|怒意|执拗)", clause):
            continue
        keep.append(clause)
        if len(keep) >= max_clauses or len("，".join(keep)) >= max_chars:
            break
    return "，".join(keep)


def _face_parts(facts: AssetFacts, visibility: str) -> List[str]:
    out: List[str] = []
    for key, label, visible, _desc in FACE_ITEMS:
        if visibility not in visible:
            continue
        text = facts.get(key)
        if not text:
            continue
        limit = 3 if key in ("bone", "skin") else 2
        out.append(_shorten(text, limit, 46 if limit == 3 else 40))
    return out


def _short_style(facts: AssetFacts) -> str:
    """视角图只保留画风骨架 + 基础色，细节交给参考图。"""
    parts = [p.strip() for p in compact_style(facts.style_zh, facts.kind).split("，") if p.strip()]
    keep = [parts[0]] if parts else []
    for p in parts[1:]:
        if "基底" in p or "点缀" in p:
            keep.append(p)
    return "，".join(keep)


def _costume_sentence(facts: AssetFacts) -> str:
    primary = facts.get("primary_color")
    material = facts.get("material")
    layer = facts.get("layer")
    pattern = facts.get("pattern")
    acc = facts.get("accessories")
    wear = _clean_costume_wear(facts.get("wear"))

    head = "".join(x for x in (primary, material, layer) if x)
    bits = [head] if head else []
    if pattern:
        bits.append("无纹饰" if pattern.strip() in ("无", "无纹饰", "素面") else pattern)
    if acc:
        bits.append("无配饰" if acc.strip() in ("无", "无配饰", "没有") else acc)
    if wear:
        bits.append(wear)
    sentence = "，".join(b for b in bits if b)
    if primary:
        sentence += f"；服装主色以「{primary}」为唯一准绳，画风底色不得覆盖或改写服装主色"
    return sentence


def _costume_rule(facts: AssetFacts) -> str:
    primary = facts.get("primary_color")
    return f"服装主色以「{primary}」为唯一准绳，画风底色不得覆盖或改写服装主色" if primary else ""


def _lead_sentence(facts: AssetFacts) -> str:
    age = _age(facts)
    height = _height(facts)
    ratio = _ratio(facts)
    build = facts.get("build")
    hair = facts.get("hair")
    bits = []
    if age:
        bits.append(f"{facts.name}，{age}岁{_gender_cn(facts)}")
    elif facts.name:
        bits.append(facts.name)
    if height:
        bits.append(f"身高约 {height}cm")
    if ratio:
        bits.append(f"头身比 {ratio}")
    if build:
        bits.append(build)
    lead = "，".join(bits)
    if hair:
        lead = f"{lead}；{hair}" if lead else hair
    return _ensure_end(lead)


def _tail_character(view: str = "appearance") -> str:
    if view in ("full_body_proportion", "back", "side"):
        return "柔和正面平光，光比 1:2，深景深，边缘到边缘清晰，纯白背景（#FFFFFF），无地面投影、无文字、无水印。"
    return "柔和正面主光，光比 1:2，85mm 中长焦，深景深，纯白背景（#FFFFFF），无渐变、无投影、无文字、无水印。"


def compile_character(facts: AssetFacts, role: str = "appearance", profile: str = "generic") -> PromptPack:
    name = facts.name
    style = _style_for(facts)
    style_view = _short_style(facts)
    lead = _lead_sentence(facts)
    costume = _costume_sentence(facts)
    costume_rule = _costume_rule(facts)
    face = _join(_face_parts(facts, VIS_HALF), "；")

    if role == "appearance":
        text = _join([
            "3:4 正面半身定妆照，角色母图，胸腰以上居中，脸部占画面上三分之一，头顶留白。",
            style + "。",
            lead,
            _ensure_end(face),
            _ensure_end(costume),
            _tail_character("appearance"),
        ], " ")
        refs: List[Dict[str, Any]] = []
    elif role == "full_body_proportion":
        sig = facts.get("signature")
        parts = [
            "3:4 竖版全身立姿，头顶到鞋完整入画，人物占画面高度 85–95%。",
            style_view + "。",
            lead,
            _ref_clause(facts, profile, facts.code),
            _ensure_end(costume),
        ]
        if sig:
            parts.append(f"{sig}清晰可见。")
        parts.append(_tail_character("full_body_proportion"))
        text = _join(parts, " ")
        refs = _ref_roles(facts, role)
    elif role == "three_quarter":
        text = _join([
            "3:4 竖版 3/4 侧机位半身：相机绕人物向左移 30–45 度，人物保持母图站姿不转身，脸部仍占画面上三分之一。",
            style_view + "。",
            lead,
            _ref_clause(facts, profile, facts.code),
            "这是相机机位变化，不是让人物转动；面部骨相、眉形、眼型、瞳色、鼻唇、发型与服制不变。",
            _ensure_end(costume_rule),
            _tail_character("three_quarter"),
        ], " ")
        refs = _ref_roles(facts, role)
    elif role == "side":
        text = _join([
            "3:4 竖版正侧 90 度全身：相机绕人物移到正侧面，人物不转身，鼻尖、下颌与耳廓轮廓完整入画。",
            style_view + "。",
            lead,
            _ref_clause_full_body(facts, profile),
            "保持鼻梁高度、下颌线、耳廓形状、束发与服制不变。",
            "不要求正脸完整可见，允许发丝与肩线自然遮挡；禁止镜像或左右特征互换。",
            _ensure_end(costume_rule),
            _tail_character("side"),
        ], " ")
        refs = _ref_roles(facts, role)
    elif role == "back":
        text = _join([
            "3:4 竖版背面全身：相机绕人物移到正后方，人物不转身，后脑、肩背与衣摆完整入画，不出现面部。",
            style_view + "。",
            lead,
            _ref_clause_full_body(facts, profile),
            "保持束发、发带、衣背磨损与服制主色不变。",
            "允许后脑与肩背自然遮挡；禁止把头转向镜头或把正面五官复制到背面。",
            _ensure_end(costume_rule),
            _tail_character("back"),
        ], " ")
        refs = _ref_roles(facts, role)
    elif role == "state_view":
        states = _render_states(facts)
        text = _join([
            "3:4 状态变体单图（1536×2048），半身，胸腰以上居中，脸部占画面上三分之一。",
            style_view + "。",
            lead,
            _ref_clause(facts, profile, facts.code),
            _ensure_end(states) if states else "状态：本章无额外状态，保持母图中性外观，神情平静、眼神中性。",
            "身份、骨相、发型与服制不变。",
            _tail_character("state_view"),
        ], " ")
        refs = _ref_roles(facts, role)
    elif role == "master_sheet":
        text = _join([
            "1:1 2×2 角色四格设定板，四格分别为正面半身、3/4 侧、正侧 90 度、背面。",
            style + "。",
            lead,
            _ensure_end(face),
            _ensure_end(costume),
            "四格同比例、同光照、同纯白背景，格与格之间无框线、无文字、无水印。",
        ], " ")
        refs = []
    else:
        raise ValueError(f"未知角色视图: {role}")

    return _pack(facts, role, profile, text, refs)


def _render_states(facts: AssetFacts) -> str:
    if not facts.states:
        return ""
    out: List[str] = []
    for s in facts.states:
        t = s.text
        if s.key == "state_cue":
            out.append(t)
        elif "红光" in t:
            out.append("眼底透出红光")
        elif "怒意" in t or "焦灼" in t:
            out.append("薄唇紧抿，压抑的怒意浮在眼底")
        elif "狠戾" in t or "不驯" in t:
            out.append("眉峰压低，目光狠戾不驯")
        else:
            out.append(t)
    return "；".join(dict.fromkeys(out))


# ─────────────────────────── 场景 ───────────────────────────


def _strip_people(text: str) -> str:
    text = str(text or "")
    text = re.sub(r"(杂役弟子|少年|少女|人物|人影)", "空间中心", text)
    return text


def _scene_scale(text: str) -> str:
    """尺度参照里「人在殿中占画面 1/8」这类句子对无人场景是矛盾，直接删掉该分句。"""
    clauses = [c.strip() for c in re.split(r"[，,；;]", str(text or "")) if c.strip()]
    keep = [c for c in clauses if not re.search(r"人[^，,；;]{0,10}(占|画面|高|大)", c)]
    return "，".join(keep)


def _scene_variant_sentence(facts: AssetFacts) -> str:
    if not facts.variant:
        return ""
    if facts.variant == "前":
        return "机位改为场景入口外侧正面低机位，入口与中央地标同轴，门槛与台基进入前景。"
    if facts.variant == "内":
        return "机位改为场景内部中轴，中央地标位于前景，四壁与地面形成环绕纵深。"
    if facts.variant == "外":
        return "机位改为场景外部远景，场景主体完整入画，基座与周围环境可见。"
    return "变体语义未定义：保持母版空间，机位待补。"


def compile_scene(facts: AssetFacts, role: str = "location", profile: str = "generic") -> PromptPack:
    style = _style_for(facts)
    coord = _strip_people(facts.get("coord"))
    scale = _scene_scale(_strip_people(facts.get("scale")))
    ground = _strip_people(facts.get("ground"))
    medium = _strip_people(facts.get("medium"))
    objects = sanitize_readable_text(facts.get("fixed_objects"))
    variant = _scene_variant_sentence(facts)

    if role == "location":
        if facts.variant and facts.parent_code:
            # 变体场景：参考母版 + 只写机位 delta
            parts = [
                f"16:9 横版场景变体：{facts.name}。",
                style + "。",
                _ref_clause_scene(facts, profile, facts.parent_code),
                variant,
                f"母版固定物件：{objects}。",
                "16:9 横构图，深景深，边缘到边缘清晰，明亮均匀曝光；画面无人、无人体；零文字、零标签、零水印。",
            ]
        else:
            parts = [
                "16:9 横版场景母版，画面只保留空间、地面、空气介质与固定物件。",
                style + "。",
                f"{facts.name}：{_ensure_end(coord)}",
                _ensure_end(scale),
                _ensure_end(ground),
                _ensure_end(medium),
                f"固定物件：{_ensure_end(objects)}",
                "16:9 横构图，深景深，边缘到边缘清晰，明亮均匀曝光；画面无人、无人体；零文字、零标签、零水印。",
            ]
        text = _join([p for p in parts if p], " ")
    elif role == "location_reverse":
        parent = facts.parent_code or facts.code
        layout = facts.scene_layout or SceneLayout()
        text = _join([
            "16:9 横版场景反打机位。",
            style + "。",
            _ref_clause_scene(facts, profile, parent),
            *reverse_delta_sentences(layout),
            "画面仍无人、无人体；16:9 横构图，深景深，边缘到边缘清晰，明亮均匀曝光；零文字、零标签、零水印。",
        ], " ")
    elif role == "location_high":
        parent = facts.parent_code or facts.code
        layout = facts.scene_layout or SceneLayout()
        text = _join([
            "16:9 横版场景高位全景机位。",
            style + "。",
            _ref_clause_scene(facts, profile, parent),
            *high_angle_delta_sentences(layout),
            "画面仍无人、无人体；16:9 横构图，深景深，边缘到边缘清晰，明亮均匀曝光；零文字、零标签、零水印。",
        ], " ")
    elif role == "master_sheet":
        text = _join([
            "2×2 场景结构设定板（asset_only：只做资产 QA，不投视频）：俯视坐标系、主视、反打机位、固定物件微距。",
            style + "。",
            f"{facts.name}：{_ensure_end(coord)}",
            f"固定物件：{_ensure_end(objects)}",
            "四格同空间、同光照、同比例；画面无人、无人体；格与格之间无框线、无文字、无水印。",
        ], " ")
    else:
        raise ValueError(f"未知场景视图: {role}")

    refs = [] if role in ("location", "master_sheet") and not facts.parent_code else _ref_roles(facts, role)
    return _pack(facts, role, profile, text, refs)


def _ref_clause_scene(facts: AssetFacts, profile: str, parent: str) -> str:
    p = _profile(profile)
    if p["ref_style"] == "en":
        return f"Use Image 1 ({parent} location) as the spatial reference. Keep floor, fixed objects and their relative positions unchanged; change only camera position."
    if p["ref_style"] == "image":
        return f"Image 1: spatial reference ({parent} location). Keep floor, fixed objects and their relative positions unchanged; change only camera position."
    return f"以图 1（{parent} 母版）为空间参考：保持地面材质、固定物件与相对位置不变，只改变机位。"


# ─────────────────────────── 道具 ───────────────────────────


def compile_prop(facts: AssetFacts, role: str = "prop_form", profile: str = "generic") -> PromptPack:
    style = _style_for(facts)
    material = facts.get("material")
    size = facts.get("size")
    wear = facts.get("wear")
    unique = facts.get("unique")
    kind = facts.prop_kind or "physical_object"

    if kind == "vfx_energy_sigil":
        bg = "纯黑哑光虚空暗底 #0E1116，背景无渐变、无投影"
        light = "单枚结构悬浮居中，密度光核与体积自发光边光；符纹为抽象几何，不可读、无文字"
        shadows = "无实体台面、无接触影"
    elif kind == "worn_accessory":
        bg = "纯白无缝背景 #FFFFFF"
        light = "柔和三点光与轮廓边光，织物/皮革纹理清晰"
        shadows = "轻微接触影"
    else:
        bg = "纯白无缝背景 #FFFFFF"
        light = "柔和三点光与轮廓边光，材质微观细节清晰"
        shadows = "底部轻微物理接触影"

    detail = _join([x for x in (material, size, wear) if x], "，")
    if role == "prop_form":
        text = _join([
            f"1:1 单件道具母图，{bg}。",
            style + "。",
            f"{facts.name}：{_ensure_end(detail)}",
            "单件居中展示于无缝台面。" if kind != "vfx_energy_sigil" else "单枚结构悬浮居中。",
            _ensure_end(f"唯一识别点：{unique}" if unique else ""),
            light + "。",
            f"1:1 方构图，深景深，边缘到边缘清晰；画面无手持、无人物、无文字、零水印；{shadows}。",
        ], " ")
        refs: List[Dict[str, Any]] = []
    elif role == "master_sheet":
        text = _join([
            f"1:1 道具三向局部设定板（asset_only：只做资产 QA，不投视频），{bg}：正面全貌、侧面轮廓、唯一识别点微距。",
            style + "。",
            f"{facts.name}：{_ensure_end(detail)}",
            "单件居中展示于无缝台面。" if kind != "vfx_energy_sigil" else "单枚结构悬浮居中。",
            _ensure_end(f"唯一识别点：{unique}" if unique else ""),
            light + "。",
            "三格同材质、同光照、同比例；无人、无手持、无文字、零水印。",
        ], " ")
        refs = _ref_roles(facts, role)
    else:
        raise ValueError(f"未知道具视图: {role}")

    return _pack(facts, role, profile, text, refs)


# ─────────────────────────── 群像 ───────────────────────────


def compile_group(facts: AssetFacts, role: str = "crowd_uniform", profile: str = "generic") -> PromptPack:
    style = _style_for(facts)
    count = facts.group_count
    count_text = facts.extra.get("count_range") or (f"{count} 人" if count else "数名")
    uniform = facts.get("uniform") or facts.design_text or "制式待补"
    formation = facts.get("formation")
    if role == "crowd_uniform":
        text = _join([
            "16:9 横版群像母版，群像作为整体入画。",
            style + "。",
            f"{facts.name}：{count_text}，{_ensure_end(uniform)}",
            _ensure_end(formation) if formation else "",
            "人物按统一制式排列；不刻画个体五官，避免与主角撞脸；画面无文字、零水印。",
        ], " ")
    elif role == "state_view":
        text = _join([
            "16:9 横版群像状态变体，保持统一制式、人数与个体辨识等级。",
            style + "。",
            f"{facts.name}：{count_text}，{_ensure_end(uniform)}",
            "阵列集结警戒态，统一目光方向、步调与制式保持一致；不刻画个体五官。",
            "16:9 横构图，深景深，边缘到边缘清晰；画面无文字、零水印。",
        ], " ")
    elif role == "master_sheet":
        text = _join([
            "16:9 群像设定板（asset_only：只做资产 QA，不投视频）：正面群像、侧面群像、队形俯视。",
            style + "。",
            f"{facts.name}：{count_text}，{_ensure_end(uniform)}",
            "三格同制式、同比例；不刻画个体五官；无人脸大特写、无文字、零水印。",
        ], " ")
    else:
        raise ValueError(f"未知群像视图: {role}")
    return _pack(facts, role, profile, text, [])


# ─────────────────────────── 出口 ───────────────────────────


def _pack(facts: AssetFacts, role: str, profile: str, text: str, refs: List[Dict[str, Any]]) -> PromptPack:
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"[，,]\s*[，,]", "，", text)
    text = re.sub(r"[；;]\s*[；;]", "；", text)
    p = _profile(profile)
    if role == "master_sheet":
        max_chars = 460
    else:
        max_chars = p["max_chars"] if role in ("appearance", "location", "prop_form", "crowd_uniform") else p["view_max"]
    issues = audit_prompt(text, facts.kind, role)
    if len(text) > max_chars:
        issues.append(f"超预算：{len(text)} > {max_chars}")
    needs = facts.needs_facts or bool(issues)
    digest = hashlib.sha256(
        json.dumps({"facts": facts.to_json(), "role": role, "profile": profile}, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    return PromptPack(
        code=facts.code,
        name=facts.name,
        kind=facts.kind,
        role=role,
        profile=profile,
        text=text,
        reference_roles=refs,
        must_keep=list(facts.must_keep),
        missing=list(facts.missing),
        needs_facts=needs,
        issues=issues,
        prompt_hash=digest,
    )


def compile_blockers(locks: Any) -> List[str]:
    """从持久化编译结论提取 G1 阻断项；success + issues-only 也必须失败。"""
    status = str(getattr(locks, "compile_status", "unknown") or "unknown")
    issues = list(getattr(locks, "issues", []) or [])
    needs = list(getattr(locks, "needs_facts", []) or [])
    if status == "failed":
        error = str(getattr(locks, "compile_error", "") or "")
        return list(dict.fromkeys([*([f"编译异常：{error}"] if error else []), *issues, *needs]))
    if status == "success":
        return list(dict.fromkeys([*issues, *needs]))
    if str(getattr(locks, "prompt_version", "") or "") == "kernel-v2":
        return list(dict.fromkeys(["编译状态未知：kernel-v2 快照缺少成功结论", *issues, *needs]))
    # 未迁移的旧快照仍由 A1–A11 校验；显式 issues/needs_facts 必须继续阻断。
    return list(dict.fromkeys([*issues, *needs]))


def compilation_summary(facts: AssetFacts, packs: Dict[str, PromptPack]) -> Dict[str, Any]:
    """把每个 PromptPack 的同一编译结论聚合为可持久化 QA 摘要。"""
    issues = [f"{role}: {issue}" for role, pack in packs.items() for issue in pack.issues]
    issues = list(dict.fromkeys(issues))
    needs_facts = list(dict.fromkeys([*facts.missing, *issues]))
    for role, pack in packs.items():
        if pack.needs_facts and not pack.issues and not facts.missing:
            needs_facts.append(f"{role}: PromptPack.needs_facts")
    return {
        "compile_status": "success",
        "issues": issues,
        "needs_facts": needs_facts,
        "compile_error": "",
    }


def audit_prompt(text: str, kind: str, role: str = "") -> List[str]:
    issues: List[str] = []
    if LABEL_LEAK_RE.search(text):
        issues.append("标签泄漏：" + LABEL_LEAK_RE.search(text).group(0))
    if DUP_TOKEN_RE.search(text):
        issues.append("重复 token：" + DUP_TOKEN_RE.search(text).group(0))
    if EMPTY_SLOT_RE.search(text):
        issues.append("空槽/标点粘连")
    if ZERO_COUNT_RE.search(text):
        issues.append("群像人数为 0")
    if CONTRADICTION_RE.search(text):
        issues.append("语义矛盾：" + CONTRADICTION_RE.search(text).group(0))
    if has_negative_soup(text):
        issues.append("负向词汤")
    if kind == "scene" and READABLE_SCENE_RE.search(text):
        issues.append("场景含可读文字")
    if kind == "scene":
        people_text = re.sub(
            r"(?:画面)?(?:绝对)?无人|无人体|无人物|不出现(?:任何)?(?:人物|人体|人影)|没有(?:人物|人体|人影)",
            "", text,
        )
        if re.search(r"(少年|少女|人物|人影)", people_text):
            issues.append("场景含人物")
    needs_ref = role in ("full_body_proportion", "three_quarter", "side", "back", "state_view",
                         "location_reverse", "location_high")
    if needs_ref and "参考" not in text and "Image 1" not in text and "图 1" not in text:
        issues.append("缺参考图声明")
    # 反打/俯瞰必须是几何机位指令，不能只是「换个角度」的祈使句（镜像根因防线）
    if role == "location_reverse" and not re.search(r"180\s*度|180 degrees", text):
        issues.append("反打缺 180 度公转语义")
    if role in ("location_reverse", "location_high") and not re.search(r"镜像|mirror", text, re.I):
        issues.append("机位图缺反镜像约束")
    if role == "location_high" and re.search(r"180\s*度反打|正对面", text):
        issues.append("俯瞰机位混入反打语义")
    return list(dict.fromkeys(issues))


def compile_pack(facts: AssetFacts, role: str, profile: str = "generic") -> PromptPack:
    if facts.kind == "character":
        return compile_character(facts, role, profile)
    if facts.kind == "scene":
        return compile_scene(facts, role, profile)
    if facts.kind == "prop":
        return compile_prop(facts, role, profile)
    if facts.kind == "group":
        return compile_group(facts, role, profile)
    raise ValueError(f"未知资产类型: {facts.kind}")


ROLE_SETS: Dict[str, Tuple[str, ...]] = {
    "character": ("appearance", "full_body_proportion", "three_quarter", "side", "back", "state_view", "master_sheet"),
    "scene": ("location", "location_reverse", "location_high", "master_sheet"),
    "prop": ("prop_form", "master_sheet"),
    "group": ("crowd_uniform", "state_view", "master_sheet"),
}


def compile_all(facts: AssetFacts, profile: str = "generic") -> Dict[str, PromptPack]:
    if facts.kind not in ROLE_SETS:
        raise ValueError(f"未知资产类型: {facts.kind}")
    return {role: compile_pack(facts, role, profile) for role in ROLE_SETS[facts.kind]}
