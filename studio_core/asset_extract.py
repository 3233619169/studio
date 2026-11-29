#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""asset_extract.py — 从剧本提取人物 / 场景 / 道具三清单。

口径（`C-ASSET-EXTRACT@1` + 火宝 extractor 判据移植 `C-ASSET-EXTRACT@2`）：
- 场景与人物用确定性规则提取，不依赖模型；
- 道具规则不猜，交给一次模型调用或用户手动补；模型候选过「火宝三问」的**机检部分**
  （场景陈设直接弃、单章 ≤3 件按序截断，见 `PROPS_MAX_PER_CHAPTER`）；
  问①（删掉剧情仍成立？）问②（日常随手物？）无法机检，落在提取提示词与人工过站；
- 近名去重（括号前主体比较）由 `drama_format.entity_core` 承担——`林小雨（主角）`
  与 `林小雨` 归并到同一核心，回归用例锁在 `cmd_selftest`；
- 模型只做「结构化补充」，其结果与规则结果按实体核心名合并。

**不采纳**（防止回炉）：火宝 extractor 的场景唯一键是「地点+时段」（同地点不同时段
算新场景）；本仓不采纳——接线单与 `build_h3.segment_subjects` 是「一地一张一致性
参考图」模型，时段差异走 `lighting` 字段与 H3 氛围层，按「地点+时段」拆键会造成
同景双图号与一致性风险。

本模块的规则提取 / 候选扫描是纯函数，不写盘、不调网络；唯一写盘入口是
`apply_extracted_assets()`，它在 registry v2 上做增量 mutation（同 kind 匹配、
跨 kind 同名拒绝、场景方位后缀归并），不再经过 legacy `asset_list` items 中转。
模型调用仍发生在 `server` 的接口层。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

_HERE = __import__("os").path.dirname(__import__("os").path.abspath(__file__))

from studio_core import asset_codes, asset_names, asset_store, check_script  # noqa: E402
from studio_core.contracts import (  # noqa: E402
    AssetBatchMutationResponse,
    AssetExtractProposalSchema,
    AssetRegistry,
    Proposal,
)
from studio_core.drama_format import entity_core, needs_card, norm_name  # noqa: E402

ASSET_EXTRACT_STAGE = "asset_extract"

# 降级文案的唯一来源：接口层只引用，不再各写一份（C-ASSET-EXTRACT@1 (e)）。
# 文案要求用户能看懂、能照做：说清「只列出了什么」和「还需要自己补什么」。
DEGRADED_NO_KEY = ("未配置大模型，本次只列出了规则能识别的场景与出场人物；"
                   "道具与少数人物请手动补充")
DEGRADED_CANCELLED = "提取已停止，已保留规则能识别的部分"
DEGRADED_MODEL_FAILED = "模型提取失败，本次只列出规则能识别的部分：%s"
DEGRADED_NOTE = "本次只列出规则能识别的部分，道具与少数人物需手动补充"
EMPTY_MODEL_NOTE = "模型没有补充到新资产：请确认这一章是否已有可提取的人物、场景或道具"

# 严格结构化输出：required 覆盖全部属性、additionalProperties=false、不设 minItems
# （模型完全可能认为这一章没有道具，强制 minItems 会逼它编造）。
ASSET_EXTRACT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "characters": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 1},
                "role_tag": {"type": "string"},
                "cast": {"type": "string"},
                "aliases": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["name", "role_tag", "cast", "aliases"],
            "additionalProperties": False,
        }},
        "scenes": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 1},
                "lighting": {"type": "string"},
                "mood": {"type": "string"},
            },
            "required": ["name", "lighting", "mood"],
            "additionalProperties": False,
        }},
        "props": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 1},
                "material": {"type": "string"},
            },
            "required": ["name", "material"],
            "additionalProperties": False,
        }},
    },
    "required": ["characters", "scenes", "props"],
    "additionalProperties": False,
}

_GROUPS = (("character", "characters"), ("scene", "scenes"), ("prop", "props"))


# V2 扩展 schema：在 V1 的 4 字段人物基础上追加 voice / traits / marks。
# 保持「required 覆盖全部属性、additionalProperties=false」的严格口径；
# 可缺省语义由空值承担（voice=""、traits=[]、marks=[]），不设 minItems 不逼模型编造。
_TRAIT_CATEGORIES = (
    "gait_disability", "posture_body", "micro_habit",
    "vocal_speech", "prop_dependency", "sensory_limit",
)
_TRAIT_TRIGGERS = (
    "locomotion", "standing", "hand_action",
    "speaking", "listening", "closeup_face", "always",
)
_MARK_TARGETS = ("body", "outfit")
_MARK_SEVERITIES = ("light", "medium", "heavy")

_CHARACTER_TRAIT_ITEM_SPEC: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "enum": list(_TRAIT_CATEGORIES)},
        "label_cn": {"type": "string", "minLength": 1},
        "visual_cue_cn": {"type": "string"},
        "kinematic_en": {"type": "string"},
        "triggers": {"type": "array", "items": {"type": "string", "enum": list(_TRAIT_TRIGGERS)}},
        "requires_full_body": {"type": "boolean"},
        "evidence": {"type": "string"},
    },
    "required": ["category", "label_cn", "visual_cue_cn", "kinematic_en",
                 "triggers", "requires_full_body", "evidence"],
    "additionalProperties": False,
}

_CHARACTER_MARK_ITEM_SPEC: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "state_op": {"type": "string", "enum": ["add", "clear"]},
        "target": {"type": "string", "enum": list(_MARK_TARGETS)},
        "zone": {"type": "string"},
        "kind": {"type": "string"},
        "label": {"type": "string"},
        "severity": {"type": "string", "enum": list(_MARK_SEVERITIES)},
        "evidence": {"type": "string"},
    },
    "required": ["state_op", "target", "zone", "kind", "label", "severity", "evidence"],
    "additionalProperties": False,
}

_AFFILIATION_SPEC: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "org_name": {"type": "string"},
        "rank": {"type": "string"},
        "membership_status": {
            "type": "string",
            "enum": ["member", "outsider", "disguised", "former", "unknown"],
        },
        "evidence": {"type": "string"},
    },
    "required": ["org_name", "rank", "membership_status", "evidence"],
    "additionalProperties": False,
}

_ORGANIZATION_RANK_SPEC: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "rank": {"type": "string", "minLength": 1},
        "palette": {"type": "string"},
        "fabric": {"type": "string"},
        "silhouette": {"type": "string"},
        "accessories": {"type": "string"},
        "evidence": {"type": "string"},
    },
    "required": ["rank", "palette", "fabric", "silhouette", "accessories", "evidence"],
    "additionalProperties": False,
}

_ORGANIZATION_ITEM_SPEC: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "minLength": 1},
        "aliases": {"type": "array", "items": {"type": "string"}},
        "category": {"type": "string", "enum": ["sect", "clan", "institution", "faction"]},
        "visual_palette": {"type": "string"},
        "insignia": {"type": "string"},
        "outsider_contrast_rule": {"type": "string"},
        "rank_uniforms": {"type": "array", "items": _ORGANIZATION_RANK_SPEC},
    },
    "required": [
        "name", "aliases", "category", "visual_palette",
        "insignia", "outsider_contrast_rule", "rank_uniforms",
    ],
    "additionalProperties": False,
}

class ExtractedTraitSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal[
        "gait_disability", "posture_body", "micro_habit",
        "vocal_speech", "prop_dependency", "sensory_limit",
    ]
    label_cn: str = Field(min_length=1)
    visual_cue_cn: str = ""
    kinematic_en: str = ""
    triggers: List[Literal[
        "locomotion", "standing", "hand_action",
        "speaking", "listening", "closeup_face", "always",
    ]] = Field(default_factory=list)
    requires_full_body: bool = False
    evidence: str = ""


class ExtractedMarkSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state_op: Literal["add", "clear"]
    target: Literal["body", "outfit"]
    zone: str
    kind: str = ""
    label: str
    severity: Literal["light", "medium", "heavy"] = "medium"
    evidence: str = ""


class ExtractedAffiliationSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_name: str = ""
    rank: str = ""
    membership_status: Literal["member", "outsider", "disguised", "former", "unknown"] = "unknown"
    evidence: str = ""


class ExtractedOrganizationRankSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rank: str = Field(min_length=1)
    palette: str = ""
    fabric: str = ""
    silhouette: str = ""
    accessories: str = ""
    evidence: str = ""


class ExtractedOrganizationSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    aliases: List[str] = Field(default_factory=list)
    category: Literal["sect", "clan", "institution", "faction"] = "sect"
    visual_palette: str = ""
    insignia: str = ""
    outsider_contrast_rule: str = ""
    rank_uniforms: List[ExtractedOrganizationRankSchema] = Field(default_factory=list)


class ExtractedCharacterSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    role_tag: str = ""
    age_hint: str = ""
    gender: str = ""
    height_hint: str = ""
    hair_canonical: str = ""
    appearance_canonical: str = ""
    costume_canonical: str = ""
    transient_states: List[str] = Field(default_factory=list)
    cast: str = ""
    aliases: List[str]
    voice: str
    affiliation: Optional[ExtractedAffiliationSchema]
    traits: List[ExtractedTraitSchema]
    marks: List[ExtractedMarkSchema]


class ExtractedSceneSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    canonical_location: str = ""
    sub_zone: str = ""
    time_of_day: str = ""
    lighting: str
    spatial_layout: str = ""
    fixed_objects_hint: List[str] = Field(default_factory=list)
    mood: str


class ExtractedPropSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    prop_type: Literal["physical_object", "vfx_energy_sigil", "worn_accessory"] = "physical_object"
    material: str
    craftsmanship_and_shape: str = ""
    scale_cm: str = ""
    unique_mark: str = ""


class ExtractedAssetBatchSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    characters: List[ExtractedCharacterSchema]
    scenes: List[ExtractedSceneSchema]
    props: List[ExtractedPropSchema]
    organizations: List[ExtractedOrganizationSchema]


ASSET_EXTRACT_V2_SCHEMA: Dict[str, Any] = ExtractedAssetBatchSchema.model_json_schema()


# 整章显性生理/行为/助行线索关键字（高召回，交给提取 Prompt 做归属与结构化）
_TRAIT_HINT_RE = re.compile(
    r"瘸|跛|拐杖|单拐|双拐|轮椅|义肢|假肢|断臂|独臂|断腿|断指|独眼|盲|瞎|失明|"
    r"哑巴|失声|不能说话|口吃|结巴|驼背|左撇子|纱布|石膏|绷带|伤疤|疤痕|刺青|纹身|"
    r"高低肩|偏瘫|治愈|痊愈|康复|拆石膏|恢复行走"
)


def scan_trait_hints(text: str, known_names: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """整章确定性正则扫描显性生理/行为/助行线索句（纯函数，不写盘、不调模型）。

    每个命中截取前后 40 字作为「高召回候选证据段」，防止大模型遗漏藏在长文
    中段的单句体征描写；`known_names` 用于标注该证据段提到的已建档角色名。
    """
    text = str(text or "")
    if not text.strip():
        return []
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for m in _TRAIT_HINT_RE.finditer(text):
        kw = m.group(0)
        start = max(0, m.start() - 40)
        end = min(len(text), m.end() + 40)
        context = text[start:end].replace("\n", " ").strip()
        key = (kw, context)
        if key in seen:
            continue
        seen.add(key)
        hit_names = [str(n) for n in (known_names or ()) if str(n or "").strip() and str(n).strip() in context]
        out.append({"keyword": kw, "evidence": context, "position": m.start(), "names": hit_names})
    return out


def split_extraction_chunks(text: str, chunk_size: int = 3500, overlap: int = 300) -> List[str]:
    """按自然段边界把整章文本切块（带 overlap），彻底消除 `[:4000]` 截断漏洞。"""
    text = str(text or "")
    if not text.strip():
        return []
    if len(text) <= chunk_size:
        return [text]
    lines = text.splitlines(keepends=True)
    chunks: List[str] = []
    cur: List[str] = []
    cur_len = 0
    for line in lines:
        if cur and cur_len + len(line) > chunk_size:
            chunks.append("".join(cur))
            tail: List[str] = []
            tail_len = 0
            for prev in reversed(cur):
                if tail_len + len(prev) > overlap:
                    break
                tail.insert(0, prev)
                tail_len += len(prev)
            cur = list(tail)
            cur_len = tail_len
        cur.append(line)
        cur_len += len(line)
    if cur:
        chunks.append("".join(cur))
    return [c for c in chunks if c.strip()]


def _append_clauses(target_value: str, source_value: str) -> str:
    """把 source 中 target 尚未覆盖的短句追加进 target（不重复、不覆盖）。"""
    base = str(target_value or "").strip()
    base_norm = norm_name(base)
    for clause in re.split(r"[；;。;\n]+", str(source_value or "")):
        clause = clause.strip()
        if not clause:
            continue
        clause_norm = norm_name(clause)
        if clause_norm and clause_norm in base_norm:
            continue
        base = (base + "；" + clause) if base else clause
        base_norm = norm_name(base)
    return base


_TRANSIENT_CANONICAL_RE = re.compile(
    r"红光|猩红|赤红|血瞳|鲜血|血污|血渍|泥污|伤口|崩裂|扭曲|狰狞|发狠|冷笑|狞笑|"
    r"杀意|凶相|狂戾|暴怒|吐血|濒死|踉跄|虚弱|充血|红眼|怒容|战斗时|打斗时|泥血"
)
_SCENE_PLACEHOLDERS = {"不明", "未知", "待定", "内景", "外景", "内", "外", "日", "夜", "晨", "昏", "未知异空间"}


def _strip_transient_from_canonical(text: str) -> str:
    """只保留平静常态可复用语义；章内战损、情绪与血污不得进入母图基线。"""
    clauses = [part.strip(" ，,；;。") for part in re.split(r"[，,；;。\n]+", str(text or ""))]
    kept = [part for part in clauses if part and not _TRANSIENT_CANONICAL_RE.search(part)]
    return "，".join(dict.fromkeys(kept))


def _canonical_character_description(candidate: Dict[str, Any]) -> str:
    canonical = [str(candidate.get(key) or "").strip() for key in (
        "hair_canonical", "appearance_canonical", "costume_canonical",
    )]
    canonical = [_strip_transient_from_canonical(part) for part in canonical]
    description = "；".join(part for part in canonical if part)
    if not description:
        description = _strip_transient_from_canonical(
            str(candidate.get("cast") or candidate.get("appearance") or "")
        )
    return description


def _canonical_scene_parts(name: str, sub_zone: str = "") -> tuple[str, str]:
    raw = str(name or "").strip()
    tokens = [part.strip(" ，,。;；") for part in re.split(r"[·｜|,，/—–]+", raw)]
    meaningful = [part for part in tokens if part and part not in _SCENE_PLACEHOLDERS]
    canonical = meaningful[0] if meaningful else norm_name(raw)
    zone = str(sub_zone or "").strip()
    if zone in _SCENE_PLACEHOLDERS:
        zone = ""
    if not zone and len(meaningful) > 1:
        zone = "·".join(meaningful[1:])
    return canonical, zone


def _mark_canonical_stem(zone: str, label: str) -> tuple[str, str]:
    zone_norm = norm_name(zone)
    if "手" in zone_norm and any(word in zone_norm for word in ("双", "两", "握剑")):
        zone_norm = "双手"
    label_norm = norm_name(label)
    for zone_word in ("双手握剑处", "双手握剑", "双手", "两手掌", "掌心", "手部"):
        label_norm = label_norm.replace(zone_word, "")
    label_norm = re.sub(r"多处|握剑处|处|上|的|伤|伤痕|伤口|痕迹", "", label_norm)
    if any(word in label_norm for word in ("崩裂", "裂开", "撕裂")):
        label_norm = "崩裂伤"
    return zone_norm, label_norm


def _merge_organizations_into(target: List[Dict[str, Any]], source: Any) -> None:
    for org in _clean_org_items(source):
        key = norm_name(org["name"])
        current = next((item for item in target if norm_name(item.get("name")) == key), None)
        if current is None:
            target.append(org)
            continue
        current["aliases"] = list(dict.fromkeys(current.get("aliases", []) + org.get("aliases", [])))
        ranks = {norm_name(rank["rank"]): rank for rank in current.get("rank_uniforms", [])}
        for rank in org.get("rank_uniforms", []):
            rank_key = norm_name(rank["rank"])
            if rank_key not in ranks:
                current.setdefault("rank_uniforms", []).append(rank)
                ranks[rank_key] = rank
            else:
                for field, value in rank.items():
                    if not ranks[rank_key].get(field) and value:
                        ranks[rank_key][field] = value
        for field in ("visual_palette", "insignia", "outsider_contrast_rule"):
            if not current.get(field) and org.get(field):
                current[field] = org[field]



def _merge_traits_into(target: Dict[str, Any], source: Dict[str, Any]) -> None:
    """traits 按 (category, 规范化 label_cn) 去重合并；重复项合并 triggers 并补空字段。"""
    traits = target.setdefault("traits", [])
    for t in _clean_trait_items(source.get("traits")):
        key = (t["category"], norm_name(t["label_cn"]))
        if not key[1]:
            continue
        existing = next(
            (x for x in traits
             if x.get("category") == key[0] and norm_name(x.get("label_cn") or "") == key[1]),
            None,
        )
        if existing is None:
            traits.append(t)
            continue
        for trig in t["triggers"]:
            if trig not in existing["triggers"]:
                existing["triggers"].append(trig)
        for field in ("visual_cue_cn", "kinematic_en", "evidence"):
            if not str(existing.get(field) or "").strip() and str(t.get(field) or "").strip():
                existing[field] = t[field]
        if t.get("requires_full_body"):
            existing["requires_full_body"] = True


def _merge_marks_into(target: Dict[str, Any], source: Dict[str, Any]) -> None:
    """marks 按操作、同部位与同动作词干去重合并。"""
    marks = target.setdefault("marks", [])
    for mk in _clean_mark_items(source.get("marks")):
        if not norm_name(mk["label"]):
            continue
        key = (mk["state_op"], *_mark_canonical_stem(mk["zone"], mk["label"]))
        if any((x.get("state_op"), *_mark_canonical_stem(x.get("zone", ""), x.get("label", ""))) == key for x in marks):
            continue
        marks.append(mk)


def merge_chunk_extractions(chunk_results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """多块提取结果归并：实体去重，静态造型、瞬时状态、组织与空间字段全部保留。"""
    merged: Dict[str, Any] = {"characters": [], "scenes": [], "props": [], "organizations": []}
    char_index: Dict[str, Dict[str, Any]] = {}
    scene_index: Dict[str, Dict[str, Any]] = {}
    prop_index: Dict[str, Dict[str, Any]] = {}
    for res in chunk_results or []:
        if not isinstance(res, dict):
            continue
        _merge_organizations_into(merged["organizations"], res.get("organizations"))
        for item in _clean_candidates(res.get("characters"), "character"):
            key = norm_name(item["name"])
            if not key:
                continue
            aliases = list(item.get("aliases") or [])
            hit = char_index.get(key)
            if hit is None:
                for alias_norm in (norm_name(a) for a in aliases):
                    if alias_norm and alias_norm in char_index:
                        hit = char_index[alias_norm]
                        break
            if hit is None:
                hit = item
                char_index[key] = hit
                for alias in aliases:
                    alias_norm = norm_name(alias)
                    if alias_norm:
                        char_index.setdefault(alias_norm, hit)
                merged["characters"].append(hit)
                continue
            for field in ("hair_canonical", "appearance_canonical", "costume_canonical", "cast"):
                hit[field] = _append_clauses(hit.get(field), item.get(field))
            _fill_empty(hit, item, (
                "role_tag", "aliases", "voice", "age_hint", "gender", "height_hint", "affiliation",
            ))
            hit["transient_states"] = list(dict.fromkeys(
                list(hit.get("transient_states") or []) + list(item.get("transient_states") or [])
            ))
            _merge_traits_into(hit, item)
            _merge_marks_into(hit, item)
        for res_key, kind, index in (("scenes", "scene", scene_index), ("props", "prop", prop_index)):
            for item in _clean_candidates(res.get(res_key), kind):
                core = entity_core(item.get("name"))
                if not core:
                    continue
                target = index.get(core)
                if target is None:
                    index[core] = item
                    merged[res_key].append(item)
                    continue
                if kind == "scene":
                    _fill_empty(target, item, (
                        "sub_zone", "time_of_day", "lighting", "mood", "spatial_layout",
                    ))
                    target["fixed_objects_hint"] = list(dict.fromkeys(
                        list(target.get("fixed_objects_hint") or []) + list(item.get("fixed_objects_hint") or [])
                    ))
                else:
                    _fill_empty(target, item, (
                        "prop_type", "material", "craftsmanship_and_shape", "scale_cm", "unique_mark",
                    ))
    for character in merged["characters"]:
        character["cast"] = _canonical_character_description(character)
    return merged


def _empty_result() -> Dict[str, Any]:
    return {"characters": [], "scenes": [], "props": []}


def _append_unique(bucket: List[Dict[str, Any]], seen: set, kind: str,
                   name: str, **extra: Any) -> None:
    """按实体核心名去重：同一实体只留最早出现的一条。"""
    text = str(name or "").strip()
    if kind == "scene":
        text, _sub_zone = _canonical_scene_parts(text)
    core = entity_core(text)
    if not core or core in seen:
        return
    seen.add(core)
    if kind == "character":
        item = {"name": text, "role_tag": "", "cast": "", "aliases": []}
    elif kind == "scene":
        item = {"name": text, "lighting": "", "mood": ""}
    else:
        item = {"name": text, "material": ""}
    item.update(extra)
    bucket.append(item)


def _scene_text(line: str) -> str:
    """`【场景】民政局门口 · 夜 · 外` → `民政局门口 · 夜 · 外`。"""
    if "】" in line:
        return line.split("】", 1)[1].strip()
    match = check_script.SCENE_RE.match(line)
    return line[match.end():].strip() if match else ""


def _action_text(line: str) -> str:
    if "】" in line:
        return line.split("】", 1)[1].strip()
    match = check_script.ACTION_RE.match(line)
    return line[match.end():].strip() if match else ""


def extract_rule_assets(script_text: str, chapter: int,
                        known_entities: Iterable[Dict[str, Any]] = ()) -> Dict[str, Any]:
    """剧本 → 三清单（规则部分）。

    - 场景：逐行 `【场景】`，地点名取 `place_candidates` 首个候选；
    - 人物：全部需出卡的台词说话人 + 动作行里出现的**已知角色名**；
    - 道具：恒为空（没有稳定标记行，正则只能靠动词碰运气，宁缺毋滥）。

    `known_entities` 必须带 `kind`（`asset_store.known_entity_index()` 的形状）。
    动作行命中只允许补同类别：旧实现把场景名/道具名也塞进 characters，
    会让「古神塔」同时生成场景和人物两张卡，这是重复资产名的根因。
    """
    result = _empty_result()
    try:
        target_chapter = int(chapter)
    except (TypeError, ValueError):
        return result
    text = str(script_text or "")
    if not text.strip():
        return result
    chapters = check_script.parse_chapters(text)
    current = next((item for item in chapters if item.get("chapter") == target_chapter), None)
    if current is None:
        return result

    scene_seen: set = set()
    for line in current.get("lines") or []:
        if not check_script.SCENE_RE.match(line):
            continue
        from studio_core.check_delivery import place_candidates  # 延迟 import：交付门不进启动图
        candidates = place_candidates(_scene_text(line))
        if candidates:
            _append_unique(result["scenes"], scene_seen, "scene", candidates[0])

    char_seen: set = set()
    for speaker, _say, state in current.get("dialogues") or []:
        if needs_card(speaker, state):
            _append_unique(result["characters"], char_seen, "character", speaker)

    # 动作行里出现的已知角色名：最长名优先，命中的片段先抹掉，
    # 免得「林晚月」同时把「林晚」也算进来。
    known_characters: set = set()
    for entry in known_entities or ():
        if not isinstance(entry, dict) or str(entry.get("kind") or "") != "character":
            continue
        name = str(entry.get("name") or entry.get("canonical_name") or "").strip()
        if name:
            known_characters.add(name)
        for alias in entry.get("aliases") or entry.get("names") or ():
            alias_text = str(alias.get("text") if isinstance(alias, dict) else alias or "").strip()
            if alias_text:
                known_characters.add(alias_text)
    known = sorted(known_characters, key=len, reverse=True)
    if known:
        for line in current.get("lines") or []:
            if not check_script.ACTION_RE.match(line):
                continue
            remaining = norm_name(_action_text(line))
            if not remaining:
                continue
            for name in known:
                key = norm_name(name)
                if key and key in remaining:
                    _append_unique(result["characters"], char_seen, "character", name)
                    remaining = remaining.replace(key, "\x00" * len(key))
    return result


# ─────────────── 章内候选扫描（C-ASSET-CAND@1） ───────────────
# 增量提取的前半段：规则先扫出「已知实体命中 / 新增候选 / 状态线索」，
# 模型只判候选里的增量。纯函数，不调模型、不写盘。

_STATE_HINT_WORDS = ("重伤", "流血", "血泊", "伤口", "断剑", "断裂", "湿透", "浑身湿",
                     "换装", "脱下", "穿上", "打开", "关上", "熄灭", "点燃", "碎裂")
_CANDIDATE_KINDS = ("character", "scene", "prop")
_ANCHOR_LIMIT = 120
_MASK_CHAR = "\x00"
# 动作行主语的右锚：动作行多以「谁 + 动词」起头，取到的 2~4 字前缀必须紧跟这类动词，
# 否则「台阶上」「一阵风」也会被当成人名候选，把增量提示喂成噪声。
_ACTION_VERB_CHARS = set(
    "推拉转抬低握拿捏冲跑坐跪盯看笑哭吼喊说问答点摇扶抱扯甩扔按踢敲扑抓递接"
    "塞掀撞叹咬捂拍插倒退挡躲迎跳爬滚躺靠蹲站走跨踩扭俯凑掏翻卷披抖挥"
    "道喝怒问骂唤应愣瞪瞥劈刺闪夺")
# 双字动词单独成表：人名后接「冷笑」「怒道」时，第二个字不在单字表里，
# 只靠单字判断会把「李掌柜冷笑」切成 4 字人名「李掌柜冷」。
_COMPOUND_VERBS = (
    "冷笑", "怒道", "喝道", "骂道", "叫道", "问道", "答道", "叹道", "笑道", "沉声",
    "厉声", "低声", "大声", "皱眉", "抱拳", "拱手", "躬身", "推门", "抬手", "走入",
    "转身", "起身", "低头", "抬头")

# 方位词与处所词结尾：绝不可作为角色名（如「雾气中」「台阶上」「人群里」）
_LOCATIVE_ENDINGS = ("中", "里", "内", "外", "上", "下", "前", "后", "旁", "边", "处", "间", "底", "端", "面", "侧")
# 介词与虚词起头：绝不可作为角色名（如「在紫竹林」「从阴影」）
_PREPOSITION_PREFIXES = ("在", "从", "自", "向", "往", "朝", "由", "沿", "随", "被", "把", "给", "跟", "和", "同")
# 环境、天气、自然物、场景词根：绝不可作为角色名
_NON_CHARACTER_WORDS = (
    "雾", "浓雾", "大雾", "迷雾", "烟雾", "雾气",
    "风", "微风", "狂风", "暴风", "疾风", "风雪",
    "雨", "大雨", "暴雨", "细雨", "雷雨", "雨水",
    "雪", "风雪", "暴雪", "残雪", "雪花",
    "雷", "闪电", "雷电", "惊雷",
    "云", "黑云", "白云", "残云",
    "光", "火光", "月光", "日光", "阳光", "剑光", "刀光", "寒光",
    "影", "黑影", "人影", "残影", "倒影", "阴影",
    "火", "烈火", "大火", "火焰", "火苗",
    "气", "杀气", "灵气", "寒气", "剑气", "真气",
    "血", "鲜血", "血迹", "血泊",
    "水", "河水", "溪水", "湖水", "池水",
    "声", "脚步声", "风声", "雷声", "剑鸣",
    "角落", "半空", "空中", "深处", "远处", "近处", "四周", "周围", "虚空", "天地", "台阶", "地面", "房顶", "门外", "门内", "院中", "林中"
)


def _is_invalid_character_name(name: str) -> bool:
    """过滤被误判为角色的方位状语、环境天气词或代词量词短语。"""
    if not name or len(name) < 2:
        return True
    if name.endswith(_LOCATIVE_ENDINGS):
        return True
    if name.startswith(_PREPOSITION_PREFIXES):
        return True
    if re.match(r"^[一二两三四五六七八九十百千万几这那某每各此彼][个名只道阵匹头条位片团簇股束重场度人]", name):
        return True
    if any(word in name for word in _NON_CHARACTER_WORDS):
        return True
    return False


def _as_chapter(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 1


def _anchor_of(lines: Sequence[str], index: int) -> str:
    """命中行的前一 / 本 / 后一行拼接，截断到 120 字。"""
    return "\n".join(lines[max(0, index - 1):index + 2])[:_ANCHOR_LIMIT]


def _mask_known(text: str, names: Sequence[str]) -> str:
    """把已登记的名字从动作行里抹掉（占位符长度与原名一致，不影响定位）。

    不抹的话「叶飞低头」整段会被当成人名候选：已知人物在动作行开头就必然误报。
    """
    remaining = text
    for key in names:
        if key and key in remaining:
            remaining = remaining.replace(key, _MASK_CHAR * len(key))
    return remaining


def _leading_action_name(text: str) -> str:
    """动作行开头的 2~4 字主语；后面不接动作就不猜（宁缺毋滥）。

    最短优先：人名与称呼多是 2~3 字，先前按最长匹配会把「李掌柜冷笑」
    切成「李掌柜冷」；4 字只在 2、3 字都判不出来时兜底。
    """
    head = re.match(r"[\u4e00-\u9fa5]+", str(text or "").strip())
    if not head:
        return ""
    seg = head.group(0)
    for size in (2, 3, 4):
        if len(seg) <= size:
            continue
        if seg[size] in _ACTION_VERB_CHARS or seg[size:size + 2] in _COMPOUND_VERBS:
            candidate = seg[:size]
            if not _is_invalid_character_name(candidate):
                return candidate
    return ""


def _known_groups(known: Any) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """台账索引 → `{kind: {core: {core, code, name, names}}}`（按 core 合并别名）。"""
    groups: Dict[str, Dict[str, Dict[str, Any]]] = {kind: {} for kind in _CANDIDATE_KINDS}
    try:
        entries = list(known or ())
    except TypeError:
        return groups
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        kind = str(entry.get("kind") or "").strip()
        if kind not in groups:
            continue
        name = str(entry.get("name") or "").strip()
        core = entity_core(name)
        if not core:
            continue
        item = groups[kind].get(core)
        if item is None:
            item = {"core": core, "code": str(entry.get("code") or "").strip(),
                    "name": name, "names": set()}
            groups[kind][core] = item
        names = {norm_name(name)}
        for alias in entry.get("aliases") or ():
            names.add(norm_name(alias))
        item["names"].update(x for x in names if x)
    return groups


def _scan_candidates(script_text: str, chapter: int, known: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"chapter": chapter, "known_hits": [], "new_candidates": [], "state_hints": []}
    if not script_text.strip():
        return out
    current = next((item for item in check_script.parse_chapters(script_text)
                    if item.get("chapter") == chapter), None)
    if current is None:
        return out

    lines = [str(line or "") for line in current.get("lines") or []]
    groups = _known_groups(known)
    carded = {norm_name(speaker) for speaker, _say, state in current.get("dialogues") or []
              if needs_card(speaker, state)}
    hits_seen: set = set()
    new_seen: set = set()
    known_names = sorted({name for bucket in groups.values()
                          for item in bucket.values() for name in item["names"]},
                         key=len, reverse=True)

    def add_hit(kind: str, entry: Dict[str, Any], index: int) -> None:
        if (kind, entry["core"]) in hits_seen:
            return
        hits_seen.add((kind, entry["core"]))
        out["known_hits"].append({"kind": kind, "code": entry["code"], "name": entry["name"],
                                  "line": index + 1, "anchor": _anchor_of(lines, index)})

    def add_new(kind_hint: str, name: str, index: int) -> None:
        if kind_hint == "character" and _is_invalid_character_name(name):
            return
        core = entity_core(name)
        if not core or (kind_hint, core) in new_seen:
            return
        new_seen.add((kind_hint, core))
        out["new_candidates"].append({"kind_hint": kind_hint, "name": name,
                                      "line": index + 1, "context": _anchor_of(lines, index)})

    for index, line in enumerate(lines):
        if check_script.SCENE_RE.match(line):
            from studio_core.check_delivery import place_candidates  # 延迟 import：交付门不进启动图
            places = place_candidates(_scene_text(line))
            if not places:
                continue
            place = _canonical_scene_parts(places[0])[0]
            entry = groups["scene"].get(entity_core(place))
            if entry:
                add_hit("scene", entry, index)
            else:
                add_new("scene", place, index)
            continue
        dialogue = check_script.DIALOGUE_RE.match(line)
        if dialogue:
            speaker = dialogue.group("speaker")
            if norm_name(speaker) in carded:
                entry = groups["character"].get(entity_core(speaker))
                if entry:
                    add_hit("character", entry, index)
                else:
                    add_new("character", speaker, index)
            continue
        if not check_script.ACTION_RE.match(line):
            continue
        action = norm_name(_action_text(line))
        if not action:
            continue
        # 道具只认台账里已有的名字：没有稳定标记行，正则碰不出的宁可空着。
        for entry in groups["prop"].values():
            if any(name and name in action for name in entry["names"]):
                add_hit("prop", entry, index)
        masked = _mask_known(action, known_names)
        name = _leading_action_name(masked) if masked.replace(_MASK_CHAR, "").strip() else ""
        if name and not groups["character"].get(entity_core(name)):
            add_new("character", name, index)

    hint_seen: set = set()
    for index, line in enumerate(lines):
        text = norm_name(line)
        word = next((w for w in _STATE_HINT_WORDS if w in text), "")
        if not word:
            continue
        for kind in _CANDIDATE_KINDS:
            for core, entry in groups[kind].items():
                if not any(name and name in text for name in entry["names"]):
                    continue
                if (core, word) in hint_seen:
                    continue
                hint_seen.add((core, word))
                out["state_hints"].append({"name": entry["name"], "code": entry["code"],
                                           "word": word, "line": index + 1})
    return out


def build_asset_candidates(script_text: str, chapter: int,
                           known: Sequence[Dict[str, Any]] = ()) -> Dict[str, Any]:
    """剧本一章 → 增量候选（`C-ASSET-CAND@1`）：已知命中 / 新增候选 / 状态线索。

    纯函数：不调模型、不写盘。空文本、章号非法或不存在一律返回四个空列表；
    任何异常都降级为空候选，由接口层回退整章提示词（R4）。
    """
    target_chapter = _as_chapter(chapter)
    empty = {"chapter": target_chapter, "known_hits": [], "new_candidates": [], "state_hints": []}
    try:
        return _scan_candidates(str(script_text or ""), target_chapter, known)
    except Exception:
        return empty


def _clean_trait_items(raw: Any) -> List[Dict[str, Any]]:
    """模型输出的 traits 列表 → 合法 trait 候选（category/label 非法直接丢弃，不抛错）。"""
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        label = str(entry.get("label_cn") or "").strip()
        category = str(entry.get("category") or "").strip()
        if not label or category not in _TRAIT_CATEGORIES:
            continue
        triggers = [str(t).strip() for t in (entry.get("triggers") or [])
                    if str(t).strip() in _TRAIT_TRIGGERS]
        out.append({
            "category": category,
            "label_cn": label,
            "visual_cue_cn": str(entry.get("visual_cue_cn") or "").strip(),
            "kinematic_en": str(entry.get("kinematic_en") or "").strip(),
            "triggers": triggers or ["always"],
            "requires_full_body": bool(entry.get("requires_full_body")),
            "evidence": str(entry.get("evidence") or "").strip(),
        })
    return out


def _clean_mark_items(raw: Any) -> List[Dict[str, Any]]:
    """模型输出的 marks 列表 → 合法 mark 候选（state_op/target/zone/label 非法丢弃）。"""
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        state_op = str(entry.get("state_op") or "").strip()
        target = str(entry.get("target") or "").strip()
        zone = str(entry.get("zone") or "").strip()
        label = str(entry.get("label") or "").strip()
        if state_op not in ("add", "clear"):
            continue
        if target not in _MARK_TARGETS:
            continue
        if not zone or not label:
            continue
        severity = str(entry.get("severity") or "").strip()
        out.append({
            "state_op": state_op,
            "target": target,
            "zone": zone,
            "kind": str(entry.get("kind") or "").strip() or label,
            "label": label,
            "severity": severity if severity in _MARK_SEVERITIES else "medium",
            "evidence": str(entry.get("evidence") or "").strip(),
        })
    return out


def _normalize_affiliation(raw: Any) -> Optional[Dict[str, str]]:
    if not isinstance(raw, dict):
        return None
    org_name = str(raw.get("org_name") or "").strip()
    rank = str(raw.get("rank") or "").strip()
    status = str(raw.get("membership_status") or "unknown").strip()
    if status not in ("member", "outsider", "disguised", "former", "unknown"):
        status = "unknown"
    if not org_name and not rank and status != "outsider":
        return None
    return {
        "org_name": org_name,
        "rank": rank,
        "membership_status": status,
        "evidence": str(raw.get("evidence") or "").strip(),
    }


def _clean_org_items(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        key = norm_name(name)
        category = str(entry.get("category") or "sect")
        if not key or key in seen or category not in ("sect", "clan", "institution", "faction"):
            continue
        ranks: List[Dict[str, str]] = []
        rank_keys: set[str] = set()
        raw_ranks = entry.get("rank_uniforms")
        if isinstance(raw_ranks, list):
            for rank in raw_ranks:
                if not isinstance(rank, dict):
                    continue
                rank_name = str(rank.get("rank") or "").strip()
                rank_key = norm_name(rank_name)
                if not rank_key or rank_key in rank_keys:
                    continue
                rank_keys.add(rank_key)
                ranks.append({
                    "rank": rank_name,
                    "palette": str(rank.get("palette") or "").strip(),
                    "fabric": str(rank.get("fabric") or "").strip(),
                    "silhouette": str(rank.get("silhouette") or "").strip(),
                    "accessories": str(rank.get("accessories") or "").strip(),
                    "evidence": str(rank.get("evidence") or "").strip(),
                })
        seen.add(key)
        out.append({
            "name": name,
            "aliases": [str(a).strip() for a in (entry.get("aliases") or [])
                        if isinstance(a, str) and a.strip()],
            "category": category,
            "visual_palette": str(entry.get("visual_palette") or "").strip(),
            "insignia": str(entry.get("insignia") or "").strip(),
            "outsider_contrast_rule": str(entry.get("outsider_contrast_rule") or "").strip(),
            "rank_uniforms": ranks,
        })
    return out


def _clean_candidates(raw: Any, kind: str) -> List[Dict[str, Any]]:
    """模型输出的一段清单 → 合法候选；静态造型与瞬时状态在此分流。"""
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        aliases_value = entry.get("aliases")
        aliases = [str(x).strip() for x in aliases_value if str(x).strip()] if isinstance(aliases_value, list) else []
        if kind == "character":
            canonical = {
                "name": name,
                "role_tag": str(entry.get("role_tag") or ""),
                "age_hint": str(entry.get("age_hint") or ""),
                "gender": str(entry.get("gender") or ""),
                "height_hint": str(entry.get("height_hint") or ""),
                "hair_canonical": str(entry.get("hair_canonical") or ""),
                "appearance_canonical": str(entry.get("appearance_canonical") or ""),
                "costume_canonical": str(entry.get("costume_canonical") or ""),
                "transient_states": [str(x).strip() for x in (entry.get("transient_states") or [])
                                     if str(x).strip()],
                "aliases": aliases,
                "voice": str(entry.get("voice") or "").strip(),
                "traits": _clean_trait_items(entry.get("traits")),
                "marks": _clean_mark_items(entry.get("marks")),
                "affiliation": _normalize_affiliation(entry.get("affiliation")),
            }
            canonical["cast"] = _canonical_character_description({**entry, **canonical})
            out.append(canonical)
        elif kind == "scene":
            canonical, sub_zone = _canonical_scene_parts(name, str(entry.get("sub_zone") or ""))
            fixed = entry.get("fixed_objects_hint")
            out.append({
                "name": canonical,
                "canonical_location": str(entry.get("canonical_location") or canonical),
                "sub_zone": sub_zone,
                "time_of_day": str(entry.get("time_of_day") or ""),
                "lighting": str(entry.get("lighting") or ""),
                "spatial_layout": str(entry.get("spatial_layout") or ""),
                "fixed_objects_hint": [str(x).strip() for x in fixed if str(x).strip()] if isinstance(fixed, list) else [],
                "mood": str(entry.get("mood") or ""),
            })
        else:
            prop_type = str(entry.get("prop_type") or "physical_object")
            out.append({
                "name": name,
                "prop_type": prop_type if prop_type in ("physical_object", "vfx_energy_sigil", "worn_accessory") else "physical_object",
                "material": str(entry.get("material") or ""),
                "craftsmanship_and_shape": str(entry.get("craftsmanship_and_shape") or ""),
                "scale_cm": str(entry.get("scale_cm") or ""),
                "unique_mark": str(entry.get("unique_mark") or ""),
            })
    return out


def _fill_empty(target: Dict[str, Any], source: Dict[str, Any], keys: Sequence[str]) -> None:
    for key in keys:
        if key == "aliases":
            target_keys = {norm_name(x) for x in target.get("aliases") or [] if norm_name(x)}
            merged = list(target.get("aliases") or [])
            for alias in source.get("aliases") or []:
                if norm_name(alias) and norm_name(alias) not in target_keys:
                    target_keys.add(norm_name(alias))
                    merged.append(alias)
            target["aliases"] = merged
        elif not str(target.get(key) or "").strip() and str(source.get(key) or "").strip():
            target[key] = source[key]


# ── 火宝 extractor 判据移植（C-ASSET-EXTRACT@2）：道具「宁可少提，不要多提」──
# 道具是高成本白底单品图资产。三问里能机检的只有问③（场景陈设归场景，不是道具）；
# 问①②留给提示词（server._ASSET_EXTRACT_SYSTEM_PROMPT）与人工过站。
# 数量上限：一章最多 3 件，超限按模型给出的顺序（即剧情重要性序）截断。
PROPS_MAX_PER_CHAPTER = 3
# 只收「几乎必然是陈设」的词根（**结尾匹配**，不做包含）。宁缺毋滥的反面是误杀——
# 「信号灯/红灯笼/车窗」这类剧情道具不能因「灯/门/窗」被丢，所以不收这三个单字。
_FURNISHING_WORDS = ("桌", "椅", "凳", "沙发", "茶几", "床", "柜", "橱",
                     "窗帘", "门帘", "地板", "地毯", "楼梯", "柜台", "屏风", "窗户")


def _prune_props(props: List[Dict[str, Any]],
                 max_n: int = PROPS_MAX_PER_CHAPTER) -> List[Dict[str, Any]]:
    """道具候选的机检闸：场景陈设直接弃；上限 3 件按序截断（宁缺毋滥）。"""
    kept: List[Dict[str, Any]] = []
    for item in props:
        core = entity_core(item.get("name"))
        if any(core.endswith(w) for w in _FURNISHING_WORDS):
            continue
        kept.append(item)
        if len(kept) >= max_n:
            break
    return kept


def merge_candidates(rule: Dict[str, Any], model: Dict[str, Any]) -> Dict[str, Any]:
    """规则结果 + 模型结果 → 一份三清单（规则为基底，模型只补空字段）。"""
    base = rule if isinstance(rule, dict) else {}
    extra = model if isinstance(model, dict) else {}
    merged: Dict[str, Any] = {}
    for kind, key in _GROUPS:
        rule_items = _clean_candidates(base.get(key), kind)
        model_items = _clean_candidates(extra.get(key), kind)
        index: Dict[str, Dict[str, Any]] = {}
        ordered: List[Dict[str, Any]] = []
        for item in rule_items:
            core = entity_core(item.get("name"))
            if not core or core in index:
                continue
            item["source"] = "rule"
            index[core] = item
            ordered.append(item)
        fill_keys = {
            "character": (
                "role_tag", "cast", "aliases", "voice", "age_hint", "gender", "height_hint",
                "hair_canonical", "appearance_canonical", "costume_canonical",
            ),
            "scene": ("canonical_location", "sub_zone", "time_of_day", "lighting", "mood", "spatial_layout"),
            "prop": ("prop_type", "material", "craftsmanship_and_shape", "scale_cm", "unique_mark"),
        }[kind]
        appended_cores = set()
        for item in model_items:
            core = entity_core(item.get("name"))
            if not core:
                continue
            if core in index:
                _fill_empty(index[core], item, fill_keys)
                if kind == "character":
                    if not index[core].get("affiliation") and item.get("affiliation"):
                        index[core]["affiliation"] = item["affiliation"]
                    index[core]["transient_states"] = list(dict.fromkeys(
                        list(index[core].get("transient_states") or []) + list(item.get("transient_states") or [])
                    ))
                    index[core]["cast"] = _canonical_character_description(index[core])
                    _merge_traits_into(index[core], item)
                    _merge_marks_into(index[core], item)
                elif kind == "scene":
                    index[core]["fixed_objects_hint"] = list(dict.fromkeys(
                        list(index[core].get("fixed_objects_hint") or []) + list(item.get("fixed_objects_hint") or [])
                    ))
                continue
            if core in appended_cores:
                continue
            item["name"] = str(item.get("name") or "").strip() or core
            item["source"] = "model"
            appended_cores.add(core)
            index[core] = item
            ordered.append(item)
        if kind == "prop":
            ordered = _prune_props(ordered)
        merged[key] = ordered
    orgs: Dict[str, Dict[str, Any]] = {}
    for raw_org in list(base.get("organizations") or []) + list(extra.get("organizations") or []):
        for org in _clean_org_items([raw_org]):
            key = norm_name(org["name"])
            if key not in orgs:
                orgs[key] = org
                continue
            current = orgs[key]
            current["aliases"] = list(dict.fromkeys(current["aliases"] + org["aliases"]))
            rank_index = {norm_name(rank["rank"]): rank for rank in current["rank_uniforms"]}
            for rank in org["rank_uniforms"]:
                rank_key = norm_name(rank["rank"])
                if rank_key not in rank_index:
                    current["rank_uniforms"].append(rank)
                    rank_index[rank_key] = rank
                else:
                    for field, value in rank.items():
                        if not rank_index[rank_key].get(field) and value:
                            rank_index[rank_key][field] = value
            for field in ("visual_palette", "insignia", "outsider_contrast_rule"):
                if not current.get(field) and org.get(field):
                    current[field] = org[field]
    if orgs:
        merged["organizations"] = list(orgs.values())
    return merged


# ─────────────── v2 直写：提取结果 → registry ───────────────
# 旧链路 `asset_list.merge_extracted → _sync_legacy_items_to_registry` 会重建
# Identity 对象、丢掉 prompt_locks/cast_ref，并把场景名/道具名误当人物名。
# 这里改为在 registry v2 上做增量 mutation：同 kind 精确匹配、跨 kind 同名拒绝、
# 场景方位后缀归并到父场景，已有身份只补别名/造型，不重建任何对象。

_SCENE_LOCATIVE_SUFFIXES = ("前", "后", "内", "外", "上", "下", "左", "右", "旁", "边", "中", "里")

# 外观部位词：design_text 只补「原值缺失的部位词短句」，绝不整体覆盖
_APPEARANCE_PART_RE = re.compile(
    r"发|眼|眉|鼻|唇|嘴|齿|牙|脸|面|颊|额|耳|手|指|掌|臂|腿|脚|肤|身|腰|肩|颈|"
    r"疤|痣|胎记|刺青|纹身|胡|须|瞳|眸")


def _missing_appearance_clauses(design_text: str, description: str) -> List[str]:
    """候选描述里含外观部位词、且现有设计描述尚未覆盖该部位的短句。"""
    base_norm = norm_name(str(design_text or ""))
    base_parts = set(_APPEARANCE_PART_RE.findall(base_norm))
    out: List[str] = []
    for clause in re.split(r"[；;。;\n]+", str(description or "")):
        clause = clause.strip()
        if len(clause) < 2:
            continue
        clause_norm = norm_name(clause)
        clause_parts = set(_APPEARANCE_PART_RE.findall(clause_norm))
        if not clause_parts or clause_parts <= base_parts:
            continue
        if clause_norm in base_norm:
            continue
        out.append(clause)
    return out


def _scene_family_base(name: str) -> str:
    """占位修饰与方位后缀归一到核心空间名。"""
    normalized = norm_name(_canonical_scene_parts(name)[0])
    for suffix in _SCENE_LOCATIVE_SUFFIXES:
        if len(normalized) > len(suffix) + 1 and normalized.endswith(suffix):
            return normalized[: -len(suffix)]
    return normalized


def _candidate_description(kind: str, candidate: Dict[str, Any]) -> str:
    if kind == "character":
        return _canonical_character_description(candidate)
    if kind == "scene":
        parts = [
            str(candidate.get("spatial_layout") or "").strip(),
            str(candidate.get("lighting") or "").strip(),
            "、".join(str(x).strip() for x in (candidate.get("fixed_objects_hint") or []) if str(x).strip()),
            str(candidate.get("mood") or "").strip(),
        ]
        return "；".join(part for part in parts if part)
    parts = [str(candidate.get(key) or "").strip() for key in (
        "material", "craftsmanship_and_shape", "scale_cm", "unique_mark",
    )]
    return "；".join(part for part in parts if part)


def _rank_uniform_description(candidate: Dict[str, Any], organizations: Any) -> str:
    affiliation = candidate.get("affiliation") or {}
    if affiliation.get("membership_status") == "outsider":
        return ""
    org_name = norm_name(affiliation.get("org_name"))
    rank_name = norm_name(affiliation.get("rank"))
    if not org_name or not rank_name:
        return ""
    for org in _clean_org_items(organizations):
        names = {norm_name(org["name"]), *(norm_name(alias) for alias in org.get("aliases", []))}
        if org_name not in names:
            continue
        uniform = next((item for item in org.get("rank_uniforms", [])
                        if norm_name(item.get("rank")) == rank_name), None)
        if uniform:
            return "；".join(str(uniform.get(key) or "").strip() for key in (
                "palette", "fabric", "silhouette", "accessories",
            ) if str(uniform.get(key) or "").strip())
    return ""



def _name_index(reg: AssetRegistry) -> tuple[Dict[tuple[str, str], str], Dict[str, set[str]]]:
    exact: Dict[tuple[str, str], str] = {}
    cross: Dict[str, set[str]] = {}
    for ident in sorted(reg.identities.values(), key=lambda item: item.base_code):
        if ident.status != "active" or ident.merged_into:
            continue
        names = [ident.canonical_name] + [entry.text for entry in ident.names]
        for text in names:
            key = asset_names.normalize_name(text)
            if not key:
                continue
            exact.setdefault((ident.kind, key), ident.entity_id)
            cross.setdefault(key, set()).add(ident.entity_id)
    return exact, cross


def _identity_chapters(reg: AssetRegistry, entity_id: str) -> set[int]:
    ident = reg.identities.get(entity_id)
    if ident is None:
        return set()
    chapters = {int(entry.chapter) for entry in ident.names if int(entry.chapter or 0) >= 1}
    chapters |= {
        int(look.from_point.chapter)
        for look in reg.looks.values()
        if look.entity_id == entity_id and int(look.from_point.chapter or 0) >= 1
    }
    return chapters or {1}


def _find_extract_target(
    reg: AssetRegistry,
    name: str,
    kind: str,
    exact: Dict[tuple[str, str], str],
    cross: Dict[str, set[str]],
    aliases: Sequence[str] = (),
) -> tuple[Optional[str], str]:
    """返回 (目标 entity_id, 命中方式)。跨 kind 同名返回 (None, "cross_kind")。

    `aliases` 是**本次候选**的别名：第 1 章只有代称「黑衣人」，第 2 章真名「叶飞」
    并以 `aliases=["黑衣人"]` 出现时，必须命中原身份，不能再发一张 CHR。
    """
    normalized = asset_names.normalize_name(name)
    if not normalized:
        return None, "empty"
    hit = exact.get((kind, normalized))
    if hit:
        return hit, "exact"
    for alias in aliases or ():
        alias_norm = asset_names.normalize_name(alias)
        if not alias_norm or alias_norm == normalized:
            continue
        hit = exact.get((kind, alias_norm))
        if hit:
            return hit, "alias"
    if kind == "scene":
        family = _scene_family_base(name)
        if family != normalized:
            hit = exact.get(("scene", family))
            if hit:
                return hit, "scene_family"
    other_ids = cross.get(normalized) or set()
    other_kinds = {reg.identities[eid].kind for eid in other_ids if eid in reg.identities}
    if other_kinds and kind not in other_kinds:
        return None, "cross_kind"
    return None, "new"


_GENERIC_CHARACTER_NAME_RE = re.compile(
    r"^(?:黑衣人|白衣人|蒙面人|神秘人|陌生人|少年|少女|老者|老人|男子|女子|大汉|"
    r"中年人|青年人|来人|身影|人影|声音|路人|弟子|杂役弟子|护卫|侍卫|士兵|村民|掌柜)$")


def _is_generic_character_name(name: str) -> bool:
    """没有揭示真名时的代称/身份标签，不应覆盖已经揭示的真名。"""
    return bool(_GENERIC_CHARACTER_NAME_RE.match(norm_name(name)))


def apply_extracted_assets(
    project: str,
    chapter: int = 1,
    extracted: Optional[Dict[str, Any]] = None,
    *,
    force: bool = False,
    actor: str = "asset_extract",
) -> Dict[str, Any]:
    """把一次提取结果直接写入 registry v2（不再经过 legacy items 中转）。

    语义：
    - 同 kind 精确名称/别名命中 → 复用原身份，只补别名与造型，绝不重建；
    - 跨 kind 精确同名（场景名被模型当人物） → 跳过并记 note，不生成第二张卡；
    - 场景方位后缀（古神塔前/古神塔内）→ 归并到父场景，作为 look 保留；
    - `force=True` 时，只退休「仅在本章出现且本次未再命中」的身份，保留跨章资产。
    """
    target_chapter = max(1, int(chapter or 1))
    reg = asset_store.load_registry(project, strict=False)
    if reg.revision == 0 and not reg.identities:
        reg = asset_store.ensure_empty_v2(project)

    exact, cross = _name_index(reg)
    ops: List[Dict[str, Any]] = []
    notes: List[str] = []
    created: List[Dict[str, Any]] = []
    removed: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    reserved_codes: set[str] = set()
    matched_eids: set[str] = set()
    processed: set[tuple[str, str]] = set()
    look_labels: Dict[str, set[str]] = {}

    def _look_label_set(entity_id: str) -> set[str]:
        if entity_id not in look_labels:
            look_labels[entity_id] = {
                asset_names.normalize_name(look.label)
                for look in reg.looks.values()
                if look.entity_id == entity_id
            }
        return look_labels[entity_id]

    org_id_by_name: Dict[str, str] = {}
    for org_id, org in reg.organizations.items():
        for org_name in [org.name, *org.aliases]:
            key = norm_name(org_name)
            if key:
                org_id_by_name[key] = org_id
    max_org_no = 0
    for org_id in reg.organizations:
        match = re.fullmatch(r"ORG-(\d+)", org_id)
        if match:
            max_org_no = max(max_org_no, int(match.group(1)))
    pending_orgs: Dict[str, Dict[str, Any]] = {}
    for raw_org in _clean_org_items((extracted or {}).get("organizations")):
        org_name = raw_org["name"]
        org_id = next((org_id_by_name[norm_name(alias)] for alias in [org_name, *raw_org["aliases"]]
                       if norm_name(alias) in org_id_by_name), "")
        if not org_id:
            max_org_no += 1
            org_id = f"ORG-{max_org_no:03d}"
            pending_orgs[org_id] = {"org_id": org_id, "chapter": target_chapter, **raw_org}
        else:
            current = pending_orgs.get(org_id)
            if current is None:
                stored = reg.organizations[org_id]
                current = stored.model_dump()
                pending_orgs[org_id] = current
            current["aliases"] = list(dict.fromkeys(current.get("aliases", []) + raw_org["aliases"]))
            for field in ("visual_palette", "insignia", "outsider_contrast_rule"):
                if not current.get(field) and raw_org.get(field):
                    current[field] = raw_org[field]
            rank_index = {norm_name(rank["rank"]): rank for rank in current.get("rank_uniforms", [])}
            for rank in raw_org["rank_uniforms"]:
                rank_key = norm_name(rank["rank"])
                if rank_key not in rank_index:
                    current.setdefault("rank_uniforms", []).append(rank)
                    rank_index[rank_key] = rank
                else:
                    for field, value in rank.items():
                        if not rank_index[rank_key].get(field) and value:
                            rank_index[rank_key][field] = value
        for alias in [org_name, *raw_org["aliases"]]:
            key = norm_name(alias)
            if key:
                org_id_by_name[key] = org_id
        ops.append({"op": "upsert_organization", "organization": pending_orgs[org_id]})
        notes.append("更新势力制式：%s（%s）" % (org_name, org_id))

    scene_variant_seq: Dict[str, int] = {}

    def _next_scene_segment(entity_id: str) -> int:
        if entity_id not in scene_variant_seq:
            max_seg = 1
            for look in reg.looks.values():
                if look.entity_id != entity_id or look.variant_type == "base":
                    continue
                if int(look.from_point.chapter) == target_chapter:
                    max_seg = max(max_seg, int(look.from_point.segment or 1))
            scene_variant_seq[entity_id] = max_seg
        scene_variant_seq[entity_id] += 1
        return scene_variant_seq[entity_id]

    # traits / marks / voice 落盘：同批内顺序 apply，编号与去重都按「registry 现状 + 本批已发」计
    pending_trait_seq: Dict[str, int] = {}
    pending_mark_seq: Dict[str, int] = {}
    batch_trait_labels: Dict[str, set] = {}
    batch_mark_sigs: Dict[str, set] = {}

    _TRAIT_HEAL_WORDS = ("拐", "轮椅", "石膏", "瘸")
    _HEAL_EVIDENCE_WORDS = ("康复", "痊愈", "拆石膏", "恢复行走", "恢复正常", "愈合", "治好")

    def _next_trait_no(eid: str) -> int:
        if eid not in pending_trait_seq:
            max_no = 0
            ident0 = reg.identities.get(eid)
            if ident0:
                for t in ident0.traits:
                    m = re.fullmatch(r"T-(\d+)", t.trait_id)
                    if m:
                        max_no = max(max_no, int(m.group(1)))
            pending_trait_seq[eid] = max_no
        pending_trait_seq[eid] += 1
        return pending_trait_seq[eid]

    def _next_mark_no(eid: str) -> int:
        if eid not in pending_mark_seq:
            max_no = 0
            ident0 = reg.identities.get(eid)
            if ident0:
                for m in ident0.marks:
                    mm = re.fullmatch(r"M-(\d+)", m.mark_id)
                    if mm:
                        max_no = max(max_no, int(mm.group(1)))
            pending_mark_seq[eid] = max_no
        pending_mark_seq[eid] += 1
        return pending_mark_seq[eid]

    def _emit_voice_op(eid: str, voice: str) -> None:
        if not voice:
            return
        ident0 = reg.identities.get(eid)
        pl = ident0.prompt_locks if ident0 else None
        if pl is not None:
            if pl.voice.strip() or pl.fact_status == "confirmed":
                return
            patch = {**pl.model_dump(), "voice": voice}
        else:
            patch = {"voice": voice}
        ops.append({
            "op": "update_identity",
            "entity_id": eid,
            "patch": {"prompt_locks": patch},
        })
        notes.append("补写音色特征：%s" % voice[:40])

    def _emit_prompt_lock_fields(eid: str, fields: Dict[str, str]) -> None:
        if not fields:
            return
        ident0 = reg.identities.get(eid)
        pl = ident0.prompt_locks if ident0 else None
        if pl is not None and pl.fact_status == "confirmed":
            return
        patch = {**(pl.model_dump() if pl else {})}
        changed = False
        for key, value in fields.items():
            if not value:
                continue
            if key == "state_cues":
                existing = [x.strip() for x in str(patch.get(key) or "").split("；") if x.strip()]
                value = "；".join(dict.fromkeys(existing + [x.strip() for x in value.split("；") if x.strip()]))
            if str(patch.get(key) or "").strip() != value.strip():
                patch[key] = value
                changed = True
        if changed:
            ops.append({"op": "update_identity", "entity_id": eid, "patch": {"prompt_locks": patch}})


    def _emit_trait_ops(eid: str, traits: List[Dict[str, Any]], chapter_no: int) -> None:
        labels = batch_trait_labels.setdefault(eid, set())
        ident0 = reg.identities.get(eid)
        if ident0:
            for t in ident0.traits:
                labels.add(norm_name(t.label_cn) or t.label_cn.strip())
        for tr in traits:
            norm_label = norm_name(tr["label_cn"]) or tr["label_cn"]
            if not norm_label or norm_label in labels:
                continue
            labels.add(norm_label)
            num = _next_trait_no(eid)
            trait_id = "T-%02d" % num
            ops.append({
                "op": "add_trait",
                "entity_id": eid,
                "trait": {
                    "trait_id": trait_id,
                    "category": tr["category"],
                    "label_cn": tr["label_cn"],
                    "visual_cue_cn": tr["visual_cue_cn"],
                    "kinematic_en": tr["kinematic_en"],
                    "triggers": list(tr["triggers"]),
                    "requires_full_body": bool(tr["requires_full_body"]),
                    "since": {"chapter": chapter_no, "segment": None},
                    "evidence": tr["evidence"],
                    "fact_status": "script",
                },
            })
            notes.append("新增持久特征 %s：%s" % (trait_id, tr["label_cn"]))

    def _emit_mark_ops(eid: str, marks: List[Dict[str, Any]], chapter_no: int) -> None:
        ident0 = reg.identities.get(eid)
        sigs = batch_mark_sigs.setdefault(eid, set())
        active_marks = [m for m in (ident0.marks if ident0 else []) if m.clear is None]
        healable_traits = [
            t for t in (ident0.traits if ident0 else [])
            if t.clear is None and any(w in t.label_cn for w in _TRAIT_HEAL_WORDS)
        ]
        for mk in marks:
            if mk["state_op"] == "add":
                sig = _mark_canonical_stem(mk["zone"], mk["label"])
                if sig in sigs or any(_mark_canonical_stem(m.zone, m.label) == sig for m in active_marks):
                    continue
                sigs.add(sig)
                num = _next_mark_no(eid)
                mark_id = "M-%02d" % num
                ops.append({
                    "op": "add_mark",
                    "entity_id": eid,
                    "mark": {
                        "mark_id": mark_id,
                        "target": mk["target"],
                        "zone": mk["zone"],
                        "kind": mk["kind"],
                        "label": mk["label"],
                        "severity": mk["severity"],
                        "since": {"chapter": chapter_no, "segment": None},
                    },
                })
                notes.append("新增状态痕迹 %s：%s(%s)" % (mark_id, mk["zone"], mk["label"]))
                continue
            label_norm = norm_name(mk["label"])
            matched = [
                m for m in active_marks
                if norm_name(m.label) == label_norm
                or (m.zone == mk["zone"] and m.kind == mk["kind"])
            ]
            for m in matched:
                ops.append({
                    "op": "clear_mark",
                    "entity_id": eid,
                    "mark_id": m.mark_id,
                    "clear": {
                        "event": mk["evidence"][:20] or ("清除 " + mk["label"]),
                        "chapter": chapter_no,
                        "segment": None,
                        "evidence": mk["evidence"],
                    },
                })
                notes.append("关闭状态痕迹 %s：%s" % (m.mark_id, m.label))
            # 本章明确写康复/拆石膏时，同步关闭可治愈 trait（拄拐/轮椅/石膏/跛行）
            heal_text = mk["evidence"] + mk["label"]
            if any(w in heal_text for w in _HEAL_EVIDENCE_WORDS):
                for t in healable_traits:
                    ops.append({
                        "op": "clear_trait",
                        "entity_id": eid,
                        "trait_id": t.trait_id,
                        "clear": {
                            "event": mk["evidence"][:20] or ("痊愈 " + mk["label"]),
                            "chapter": chapter_no,
                            "segment": None,
                            "evidence": mk["evidence"],
                        },
                    })
                    notes.append("关闭持久特征 %s：%s（本章已痊愈）" % (t.trait_id, t.label_cn))

    candidates: List[Dict[str, Any]] = []
    batch_kinds: Dict[str, set[str]] = {}
    all_organizations = [org.model_dump() for org in reg.organizations.values()] + list(
        (extracted or {}).get("organizations") or []
    )
    for kind, key in _GROUPS:
        raw_items = extracted.get(key) if isinstance(extracted, dict) else None
        if not isinstance(raw_items, list):
            continue
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            normalized = asset_names.normalize_name(name)
            if not normalized or (kind, normalized) in processed:
                continue
            processed.add((kind, normalized))
            source = str(item.get("source") or "rule").strip().lower() or "rule"
            cleaned_items = _clean_candidates([item], kind)
            if not cleaned_items:
                continue
            item = cleaned_items[0]
            name = item["name"]
            normalized = asset_names.normalize_name(name)
            aliases = list(item.get("aliases") or [])
            target_eid, reason = _find_extract_target(
                reg, name, kind, exact, cross, aliases=aliases)
            if target_eid:
                matched_eids.add(target_eid)
            description_item = dict(item)
            if kind == "character":
                uniform = _rank_uniform_description(item, all_organizations)
                if uniform:
                    description_item["costume_canonical"] = uniform
            candidates.append({
                "kind": kind,
                "name": name,
                "normalized": normalized,
                "target_eid": target_eid,
                "reason": reason,
                "aliases": aliases,
                "description": _candidate_description(kind, description_item),
                "state_cues": "；".join(item.get("transient_states") or []) if kind == "character" else "",
                "prop_kind": item.get("prop_type", "") if kind == "prop" else "",
                "source": source,
                "voice": str(item.get("voice") or "").strip() if kind == "character" else "",
                "traits": _clean_trait_items(item.get("traits")) if kind == "character" else [],
                "marks": _clean_mark_items(item.get("marks")) if kind == "character" else [],
                "affiliation": _normalize_affiliation(item.get("affiliation")) if kind == "character" else None,
            })
            batch_kinds.setdefault(normalized, set()).add(kind)

    # 场景方位后缀的父名也要参与同批跨类别判重：模型可能把「古神塔」
    # 报成人物、把「古神塔前」报成场景，两者 normalized 不同但同属一个场景族。
    batch_scene_families = {
        family
        for candidate in candidates
        if candidate["kind"] == "scene"
        for family in (_scene_family_base(candidate["name"]), candidate["normalized"])
    }

    # force：先退休「仅本章出现、且本次未再命中」的旧身份。
    if force:
        for ident in sorted(reg.identities.values(), key=lambda item: item.base_code):
            if ident.status != "active" or ident.merged_into:
                continue
            if ident.entity_id in matched_eids:
                continue
            if _identity_chapters(reg, ident.entity_id) != {target_chapter}:
                continue
            ops.append({
                "op": "update_identity",
                "entity_id": ident.entity_id,
                "patch": {"status": "retired", "retired_at_chapter": target_chapter},
            })
            removed.append({
                "code": ident.base_code,
                "kind": ident.kind,
                "name": ident.canonical_name,
            })
            notes.append("retire 同章旧资产 %s %s" % (ident.base_code, ident.canonical_name))

    for candidate in candidates:
        kind = candidate["kind"]
        name = candidate["name"]
        normalized = candidate["normalized"]
        target_eid = candidate["target_eid"]

        if candidate["reason"] == "cross_kind" and not target_eid:
            skipped.append({"kind": kind, "name": name, "reason": "cross_kind"})
            notes.append("跳过跨类别同名资产 %s（已存在其它类别，不重复发号）" % name)
            continue

        # 同一批里模型同时把同一个名字报成人物和场景/道具：人物是误判，
        # 先丢掉人物候选，避免空 registry 首提就裂出 CHR/SCN 两张卡。
        other_kinds = batch_kinds.get(normalized, set()) - {kind}
        scene_family_hit = (
            candidate["source"] == "model"
            and normalized in batch_scene_families
        )
        if kind == "character" and not target_eid and (
            (other_kinds & {"scene", "prop"}) or scene_family_hit
        ):
            skipped.append({"kind": kind, "name": name, "reason": "cross_kind_batch"})
            notes.append("跳过同批跨类别同名人物 %s（保留场景/道具，不重复发号）" % name)
            continue

        if target_eid:
            ident = reg.identities[target_eid]
            canonical_norm = asset_names.normalize_name(ident.canonical_name)
            # 第 1 章只有代称「黑衣人/少年」，本章真名「叶飞」并通过 aliases 带出旧代称：
            # 同一身份内改名，旧代称降级别名；绝不新发 CHR 让同一人裂成两张卡。
            if (
                kind == "character"
                and candidate["reason"] == "alias"
                and normalized != canonical_norm
                and not _is_generic_character_name(name)
            ):
                old_name = ident.canonical_name
                ops.append({
                    "op": "add_name",
                    "entity_id": target_eid,
                    "name": {
                        "text": old_name,
                        "kind": "alias",
                        "source": "script",
                        "chapter": target_chapter,
                        "confirmed": True,
                    },
                })
                ops.append({
                    "op": "update_identity",
                    "entity_id": target_eid,
                    "patch": {"canonical_name": name},
                })
                exact[(kind, normalized)] = target_eid
                cross.setdefault(normalized, set()).add(target_eid)
                canonical_norm = normalized
                notes.append("角色改名：%s → %s（旧名保留为别名）" % (old_name, name))

            aliases = [name] + list(candidate["aliases"])
            for alias in aliases:
                alias_norm = asset_names.normalize_name(alias)
                if not alias_norm or alias_norm == canonical_norm:
                    continue
                ops.append({
                    "op": "add_name",
                    "entity_id": target_eid,
                    "name": {
                        "text": alias,
                        "kind": "alias",
                        "source": "script",
                        "chapter": target_chapter,
                        "confirmed": False,
                    },
                })
                exact.setdefault((kind, alias_norm), target_eid)
                cross.setdefault(alias_norm, set()).add(target_eid)

            ent_looks = [look for look in reg.looks.values() if look.entity_id == target_eid]
            base_look = next(
                (look for look in ent_looks
                 if look.variant_type == "base" and look.status == "active"),
                None,
            )
            if base_look is None:
                ops.append({
                    "op": "add_look",
                    "entity_id": target_eid,
                    "variant_type": "base",
                    "label": "常服" if kind == "character" else ("主景" if kind == "scene" else "默认"),
                    "from": {"chapter": target_chapter, "segment": 1},
                    "design_text": candidate["description"],
                    "fact_status": "script",
                })
                _look_label_set(target_eid).add(
                    asset_names.normalize_name("常服" if kind == "character"
                                               else ("主景" if kind == "scene" else "默认")))
            elif candidate["description"] and (
                force or not str(base_look.design_text or "").strip()
            ) and base_look.fact_status != "confirmed":
                ops.append({
                    "op": "update_look",
                    "look_uid": base_look.uid,
                    "patch": {"design_text": candidate["description"]},
                })
                notes.append("刷新静态造型 %s：%s" % (target_eid, candidate["description"][:60]))
            elif (
                kind == "character"
                and base_look is not None
                and base_look.fact_status != "confirmed"
                and candidate["description"]
            ):
                extra_clauses = _missing_appearance_clauses(str(base_look.design_text or ""), candidate["description"])
                if extra_clauses:
                    ops.append({
                        "op": "update_look",
                        "look_uid": base_look.uid,
                        "patch": {
                            "design_text": _strip_transient_from_canonical(
                                str(base_look.design_text or "").rstrip() + "；" + "；".join(extra_clauses)
                            )
                        },
                    })
                    notes.append("补写外观部位描写 %s：%s" % (target_eid, "；".join(extra_clauses)[:60]))

            if kind == "character":
                affiliation = candidate.get("affiliation")
                if affiliation:
                    affiliation = dict(affiliation)
                    affiliation["org_id"] = org_id_by_name.get(norm_name(affiliation.get("org_name", "")))
                    if ident.affiliation is None or ident.prompt_locks is None or ident.prompt_locks.fact_status != "confirmed":
                        ops.append({"op": "update_identity", "entity_id": target_eid,
                                    "patch": {"affiliation": affiliation}})
                _emit_voice_op(target_eid, candidate["voice"])
                _emit_prompt_lock_fields(target_eid, {"state_cues": candidate.get("state_cues", "")})
                _emit_trait_ops(target_eid, candidate["traits"], target_chapter)
                _emit_mark_ops(target_eid, candidate["marks"], target_chapter)
            elif kind == "prop":
                _emit_prompt_lock_fields(target_eid, {"prop_kind": candidate.get("prop_kind", "")})

            # 场景子空间：父场景下生成 look，不再新发 SCN 号。
            if kind == "scene" and normalized != canonical_norm:
                label_norm = asset_names.normalize_name(name)
                if label_norm not in _look_label_set(target_eid):
                    ops.append({
                        "op": "add_look",
                        "entity_id": target_eid,
                        "variant_type": "state",
                        "label": name,
                        "from": {"chapter": target_chapter,
                                 "segment": _next_scene_segment(target_eid)},
                        "design_text": candidate["description"],
                        "variation_text": name,
                        "fact_status": "script",
                    })
                    _look_label_set(target_eid).add(label_norm)
            continue

        # 新身份：发号 + base look，同批写入。
        base_code = _next_base_code_for_kind(reg, kind, reserved_codes)
        entity_id = asset_codes.entity_id_for(base_code)
        canonical_name = name
        canonical_norm = normalized
        # 首次就出现「古神塔前」时，把父场景名定为「古神塔」，全名降为别名，
        # 避免下一章再出现「古神塔内」时裂成两个 SCN 号。
        if kind == "scene":
            family = _scene_family_base(name)
            if family != normalized:
                canonical_name = family
                canonical_norm = family
        names = [{
            "text": canonical_name,
            "kind": "canonical",
            "source": "script",
            "chapter": target_chapter,
            "confirmed": True,
        }]
        if normalized != canonical_norm:
            names.append({
                "text": name,
                "kind": "alias",
                "source": "script",
                "chapter": target_chapter,
                "confirmed": False,
            })
        for alias in candidate["aliases"]:
            alias_norm = asset_names.normalize_name(alias)
            if alias_norm and alias_norm != canonical_norm:
                names.append({
                    "text": alias,
                    "kind": "alias",
                    "source": "script",
                    "chapter": target_chapter,
                    "confirmed": False,
                })
        add_identity_payload: Dict[str, Any] = {
            "op": "add_identity",
            "entity_id": entity_id,
            "base_code": base_code,
            "kind": kind,
            "canonical_name": canonical_name,
            "names": names,
        }
        if kind == "character" and candidate.get("affiliation"):
            affiliation = dict(candidate["affiliation"])
            affiliation["org_id"] = org_id_by_name.get(norm_name(affiliation.get("org_name", "")))
            add_identity_payload["affiliation"] = affiliation
        if kind == "character" and (candidate["voice"] or candidate.get("state_cues")):
            add_identity_payload["prompt_locks"] = {
                "voice": candidate["voice"],
                "state_cues": candidate.get("state_cues", ""),
            }
        elif kind == "prop" and candidate.get("prop_kind"):
            add_identity_payload["prompt_locks"] = {"prop_kind": candidate["prop_kind"]}
        ops.append(add_identity_payload)
        ops.append({
            "op": "add_look",
            "entity_id": entity_id,
            "variant_type": "base",
            "label": "常服" if kind == "character" else ("主景" if kind == "scene" else "默认"),
            "from": {"chapter": target_chapter, "segment": 1},
            "design_text": candidate["description"],
            "fact_status": "script",
        })
        if kind == "character":
            _emit_trait_ops(entity_id, candidate["traits"], target_chapter)
            _emit_mark_ops(entity_id, candidate["marks"], target_chapter)
        created.append({"code": base_code, "kind": kind, "name": canonical_name})
        exact[(kind, canonical_norm)] = entity_id
        exact.setdefault((kind, normalized), entity_id)
        cross.setdefault(canonical_norm, set()).add(entity_id)
        cross.setdefault(normalized, set()).add(entity_id)
        for alias in candidate["aliases"]:
            alias_norm = asset_names.normalize_name(alias)
            if alias_norm:
                exact.setdefault((kind, alias_norm), entity_id)
                cross.setdefault(alias_norm, set()).add(entity_id)
        notes.append("新增 %s %s" % (base_code, canonical_name))

    revision = int(reg.revision)
    if ops:
        resp = asset_store.mutate_batch(
            project,
            expected_revision=reg.revision,
            ops=ops,
            actor=actor,
        )
        revision = int(resp.revision)
    return {
        "revision": revision,
        "created": created,
        "removed": removed,
        "skipped": skipped,
        "notes": notes,
    }





# ─────────────── §3.8 Proposal Key / Group ID / Apply ───────────────

VOLATILE_PROPOSAL_KEYS = frozenset({"client_ref", "proposed_identity_ref", "group_id"})


def compute_group_id(
    kind: str,
    chapter: int,
    name_or_entity: str,
    *,
    passed_group_id: Optional[str] = None,
) -> str:
    """§3.8 group_id 计算：已传则复用，否则按 `kind|chapter|norm(name_or_entity)` 哈希。"""
    if passed_group_id:
        return str(passed_group_id).strip()
    norm_val = norm_name(name_or_entity) or str(name_or_entity or "").strip().lower()
    digest = hashlib.sha256(f"{kind}|{int(chapter)}|{norm_val}".encode("utf-8")).hexdigest()[:16]
    return f"G-{digest}"


def compute_proposal_key(
    kind: str,
    chapter: int,
    segment: Optional[int],
    entity_or_canonical: str,
    variant_type: Optional[str],
    payload: Dict[str, Any],
) -> str:
    """§3.8 proposal_key 计算：剥离 `client_ref` / `proposed_identity_ref` / `group_id` 后对 canonical payload 求哈希。"""
    cleaned = {k: v for k, v in (payload or {}).items() if k not in VOLATILE_PROPOSAL_KEYS}
    canonical_str = json.dumps(cleaned, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    payload_sha = hashlib.sha256(canonical_str.encode("utf-8")).hexdigest()
    seg = int(segment or 1)
    ch = max(1, int(chapter or 1))
    norm_target = norm_name(entity_or_canonical) or str(entity_or_canonical or "").strip().lower()
    raw = f"{kind}|{ch}|{seg}|{norm_target}|{variant_type or ''}|c{ch}s{seg}|{payload_sha}"
    return "PK-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _next_base_code_for_kind(reg: AssetRegistry, kind: str, reserved: set[str]) -> str:
    prefix = asset_codes.prefix_for_kind(kind)
    max_num = 0
    for ident in reg.identities.values():
        if ident.base_code.startswith(prefix + "-"):
            max_num = max(max_num, int(ident.base_code.split("-")[1]))
    for code in reserved:
        if code.startswith(prefix + "-"):
            max_num = max(max_num, int(code.split("-")[1]))
    cand = f"{prefix}-{max_num + 1:03d}"
    reserved.add(cand)
    return cand


def build_proposals(
    extracted: AssetExtractProposalSchema | Dict[str, Any],
    *,
    chapter: int = 1,
    registry: Optional[AssetRegistry] = None,
    created_at: Optional[str] = None,
) -> List[Proposal]:
    """把 `AssetExtractProposalSchema` 转为 `Proposal` 列表（去 client_ref、同组共享 group_id、跳过已决 key）。"""
    schema = (
        extracted
        if isinstance(extracted, AssetExtractProposalSchema)
        else AssetExtractProposalSchema.model_validate(extracted)
    )
    now_iso = created_at or datetime.now(timezone.utc).isoformat()
    decided_keys = {
        p.proposal_key
        for p in (registry.proposals if registry is not None else [])
        if p.status in ("accepted", "rejected")
    }
    by_ref = {item.client_ref: item for item in schema.proposed_identities if item.client_ref}
    proposals: List[Proposal] = []
    seen_keys: set[str] = set()

    def _emit(
        *,
        kind: str,
        ch: int,
        seg: Optional[int],
        target_ref: str,
        variant_type: Optional[str],
        payload: Dict[str, Any],
        evidence: str,
        confidence: float,
        group_id: Optional[str],
    ) -> None:
        key = compute_proposal_key(kind, ch, seg, target_ref, variant_type, payload)
        if key in decided_keys or key in seen_keys:
            return
        seen_keys.add(key)
        proposals.append(
            Proposal(
                proposal_id=f"PROP-{key[3:]}",
                proposal_key=key,
                kind=kind,  # type: ignore[arg-type]
                status="proposed",
                payload=payload,
                evidence=evidence,
                confidence=confidence,
                group_id=group_id,
                created_at=now_iso,
            )
        )

    for id_item in schema.proposed_identities:
        ch = max(1, int(id_item.chapter or chapter))
        gid = compute_group_id("entity_group", ch, id_item.canonical_name, passed_group_id=id_item.group_id)
        payload: Dict[str, Any] = {
            "client_ref": id_item.client_ref,
            "canonical_name": id_item.canonical_name,
            "kind": id_item.kind,
            "role_tag": id_item.role_tag,
            "cast": id_item.cast,
            "aliases": list(id_item.aliases),
            "label": id_item.label,
            "chapter": ch,
            "segment": id_item.segment or 1,
        }
        _emit(
            kind="new_identity",
            ch=ch,
            seg=id_item.segment,
            target_ref=id_item.canonical_name,
            variant_type="base" if id_item.kind != "voice" else "",
            payload=payload,
            evidence=id_item.evidence,
            confidence=id_item.confidence,
            group_id=gid,
        )

    for lk_item in schema.proposed_looks:
        ch = max(1, int(lk_item.chapter or chapter))
        seg = lk_item.segment or (lk_item.from_point.segment if lk_item.from_point else None) or 1
        paired_id = by_ref.get(lk_item.proposed_identity_ref or "")
        if paired_id is not None:
            target_ref = paired_id.canonical_name
            gid = compute_group_id(
                "entity_group",
                max(1, int(paired_id.chapter or ch)),
                paired_id.canonical_name,
                passed_group_id=lk_item.group_id or paired_id.group_id,
            )
        else:
            target_ref = lk_item.entity_id or lk_item.proposed_identity_ref or lk_item.label
            gid = lk_item.group_id
        from_dict = (
            lk_item.from_point.model_dump(by_alias=True)
            if lk_item.from_point is not None
            else {"chapter": ch, "segment": seg}
        )
        payload = {
            "entity_id": lk_item.entity_id,
            "proposed_identity_ref": lk_item.proposed_identity_ref,
            "variant_type": lk_item.variant_type,
            "label": lk_item.label,
            "from": from_dict,
            "design_text": lk_item.design_text,
            "variation_text": lk_item.variation_text,
            "era": lk_item.era,
            "chapter": ch,
            "segment": seg,
        }
        _emit(
            kind="new_look",
            ch=ch,
            seg=seg,
            target_ref=target_ref,
            variant_type=lk_item.variant_type,
            payload=payload,
            evidence=lk_item.evidence,
            confidence=lk_item.confidence,
            group_id=gid,
        )

    for nm_item in schema.proposed_names:
        ch = max(1, int(nm_item.chapter or chapter))
        payload = {
            "entity_id": nm_item.entity_id,
            "text": nm_item.text,
            "name_kind": nm_item.name_kind,
            "chapter": ch,
        }
        gid = compute_group_id("name", ch, nm_item.entity_id, passed_group_id=nm_item.group_id)
        _emit(
            kind="name",
            ch=ch,
            seg=1,
            target_ref=nm_item.entity_id,
            variant_type="",
            payload=payload,
            evidence=nm_item.evidence,
            confidence=nm_item.confidence,
            group_id=gid,
        )

    for mg_item in schema.proposed_merges:
        ch = max(1, int(mg_item.chapter or chapter))
        payload = {
            "source_entity_id": mg_item.source_entity_id,
            "target_entity_id": mg_item.target_entity_id,
            "cast_choice": mg_item.cast_choice,
            "chapter": ch,
        }
        gid = compute_group_id("merge", ch, mg_item.target_entity_id, passed_group_id=mg_item.group_id)
        _emit(
            kind="merge",
            ch=ch,
            seg=1,
            target_ref=f"{mg_item.source_entity_id}->{mg_item.target_entity_id}",
            variant_type="",
            payload=payload,
            evidence=mg_item.evidence,
            confidence=mg_item.confidence,
            group_id=gid,
        )

    for kc_item in schema.proposed_kind_changes:
        ch = max(1, int(kc_item.chapter or chapter))
        payload = {
            "entity_id": kc_item.entity_id,
            "from_kind": kc_item.from_kind,
            "to_kind": kc_item.to_kind,
            "chapter": ch,
        }
        gid = compute_group_id("kind_change", ch, kc_item.entity_id, passed_group_id=kc_item.group_id)
        _emit(
            kind="kind_change",
            ch=ch,
            seg=1,
            target_ref=kc_item.entity_id,
            variant_type=kc_item.to_kind,
            payload=payload,
            evidence=kc_item.evidence,
            confidence=kc_item.confidence,
            group_id=gid,
        )

    return proposals


def is_low_risk_auto_proposal(proposal: Proposal, registry: AssetRegistry) -> bool:
    """低风险自动应用判定：new_identity 100% 人审；仅当 new_look 有 from/variation/evidence 且指向已有活跃实体时自动。"""
    if proposal.status != "proposed" or proposal.kind != "new_look":
        return False
    payload = dict(proposal.payload or {})
    eid = str(proposal.resolved_identity_ref or payload.get("entity_id") or "").strip()
    if not eid or eid not in registry.identities:
        return False
    ident = registry.identities[eid]
    if ident.status != "active" or ident.merged_into:
        return False
    from_val = payload.get("from")
    if not isinstance(from_val, dict) or not from_val.get("chapter"):
        return False
    if not str(payload.get("variation_text") or "").strip():
        return False
    if not str(proposal.evidence or "").strip():
        return False
    return True


def apply_proposals(
    project: str,
    *,
    expected_revision: int,
    proposal_keys: Optional[Sequence[str]] = None,
    decision: Literal["accepted", "rejected"] = "accepted",
    resolved_identity_ref: Optional[str] = None,
    auto_low_risk: bool = False,
    actor: str = "api",
) -> AssetBatchMutationResponse:
    """应用或拒绝提取提案：强制同组 accept/解析、禁止 `kind_change` 自动应用（422 `asset.kind_change.manual_only`）。"""
    reg = asset_store.load_registry(project, strict=True)
    if int(expected_revision) != int(reg.revision):
        raise asset_store.AssetRevisionConflict(
            f"资产注册表版本冲突: expected={expected_revision}, actual={reg.revision}"
        )

    if auto_low_risk and proposal_keys is None:
        selected_keys = [
            p.proposal_key
            for p in reg.proposals
            if is_low_risk_auto_proposal(p, reg)
        ]
        if not selected_keys:
            return AssetBatchMutationResponse(revision=int(reg.revision), created=[], findings=[])
    else:
        selected_keys = list(proposal_keys or ())
        if not selected_keys:
            raise asset_store.AssetValidationError("proposal_keys 不能为空", code="asset.validation.failed")

    by_key = {p.proposal_key: p for p in reg.proposals}
    missing = [k for k in selected_keys if k not in by_key]
    if missing:
        raise asset_store.AssetValidationError(f"未知 proposal_key: {missing}", code="asset.proposal.unknown")

    selected = [by_key[k] for k in selected_keys]
    if decision == "rejected":
        for p in selected:
            if p.kind == "kind_change":
                raise asset_store.AssetValidationError(
                    "kind_change 仅支持迁移或人工处理，禁止通过提案接口流转",
                    code="asset.kind_change.manual_only",
                )
        ops = [{"op": "set_proposal", "proposal_key": p.proposal_key, "status": "rejected"} for p in selected]
        return asset_store.mutate_batch(project, expected_revision=expected_revision, ops=ops, actor=actor)

    expanded: List[Proposal] = list(selected)
    seen_keys = {p.proposal_key for p in expanded}
    group_ids = {p.group_id for p in selected if p.group_id}
    if group_ids:
        for p in reg.proposals:
            if p.group_id in group_ids and p.status == "proposed" and p.proposal_key not in seen_keys:
                expanded.append(p)
                seen_keys.add(p.proposal_key)

    for p in expanded:
        if p.kind == "kind_change":
            raise asset_store.AssetValidationError(
                "kind_change 仅支持迁移或人工处理，禁止自动提案应用",
                code="asset.kind_change.manual_only",
            )

    ops_out: List[Dict[str, Any]] = []
    reserved_codes: set[str] = set()
    created_eid_by_group: Dict[str, str] = {}
    created_eid_by_ref: Dict[str, str] = {}

    # 1. 先处理 new_identity，使同组或同 ref 的 new_look 在同一批 mutate_batch 内解析宿主
    for p in expanded:
        if p.kind != "new_identity":
            continue
        payload = dict(p.payload or {})
        kind = str(payload.get("kind") or "character").lower()
        canonical_name = str(payload.get("canonical_name") or payload.get("name") or "").strip()
        if not canonical_name:
            raise asset_store.AssetValidationError("new_identity 缺少 canonical_name", code="asset.validation.failed")

        target_eid = resolved_identity_ref or p.resolved_identity_ref
        if target_eid and target_eid in reg.identities:
            eid = target_eid
        else:
            base_code = str(payload.get("base_code") or "").strip().upper()
            if base_code:
                asset_codes.normalize(base_code)
            else:
                base_code = _next_base_code_for_kind(reg, kind, reserved_codes)
            eid = asset_codes.entity_id_for(base_code)
            ch = max(1, int(payload.get("chapter") or 1))
            names_ops = [
                {"text": canonical_name, "kind": "canonical", "source": "script", "chapter": ch, "confirmed": True}
            ]
            for al in payload.get("aliases") or []:
                al_s = str(al or "").strip()
                if al_s and al_s != canonical_name:
                    names_ops.append({"text": al_s, "kind": "alias", "source": "script", "chapter": ch, "confirmed": False})
            ops_out.append({
                "op": "add_identity",
                "entity_id": eid,
                "base_code": base_code,
                "kind": kind,
                "canonical_name": canonical_name,
                "names": names_ops,
            })
            if kind != "voice":
                ops_out.append({
                    "op": "add_look",
                    "entity_id": eid,
                    "variant_type": "base",
                    "label": str(payload.get("label") or ("常服" if kind == "character" else canonical_name)),
                    "from": {"chapter": ch, "segment": int(payload.get("segment") or 1)},
                    "design_text": str(payload.get("design_text") or payload.get("cast") or payload.get("appearance") or ""),
                    "fact_status": "script",
                })
        if p.group_id:
            created_eid_by_group[p.group_id] = eid
        if payload.get("client_ref"):
            created_eid_by_ref[str(payload["client_ref"])] = eid
        ops_out.append({
            "op": "set_proposal",
            "proposal_key": p.proposal_key,
            "status": "accepted",
            "resolved_identity_ref": eid,
        })

    # 2. 处理 new_look / name / merge
    for p in expanded:
        if p.kind == "new_identity":
            continue
        payload = dict(p.payload or {})
        if p.kind == "new_look":
            eid = (
                resolved_identity_ref
                or p.resolved_identity_ref
                or (created_eid_by_group.get(p.group_id) if p.group_id else None)
                or (created_eid_by_ref.get(str(payload.get("proposed_identity_ref"))) if payload.get("proposed_identity_ref") else None)
                or payload.get("entity_id")
            )
            if not eid:
                raise asset_store.AssetValidationError(
                    f"new_look 提案 {p.proposal_key} 缺少宿主 identity",
                    code="asset.proposal.unresolved_identity",
                )
            ch = max(1, int(payload.get("chapter") or 1))
            seg = payload.get("segment")
            from_dict = payload.get("from") if isinstance(payload.get("from"), dict) else {"chapter": ch, "segment": int(seg) if seg else 1}
            ops_out.append({
                "op": "add_look",
                "entity_id": eid,
                "variant_type": str(payload.get("variant_type") or "state"),
                "label": str(payload.get("label") or "新造型"),
                "from": from_dict,
                "design_text": str(payload.get("design_text") or ""),
                "variation_text": str(payload.get("variation_text") or payload.get("label") or ""),
                "era": payload.get("era"),
                "fact_status": "script",
            })
            ops_out.append({
                "op": "set_proposal",
                "proposal_key": p.proposal_key,
                "status": "accepted",
                "resolved_identity_ref": eid,
            })
        elif p.kind == "name":
            eid = resolved_identity_ref or p.resolved_identity_ref or payload.get("entity_id")
            if not eid:
                raise asset_store.AssetValidationError("name 提案缺少 entity_id", code="asset.proposal.unresolved_identity")
            raw_nk = str(payload.get("name_kind") or "alias")
            nk = raw_nk if raw_nk in ("canonical", "alias", "disguise", "title") else "alias"
            ops_out.append({
                "op": "add_name",
                "entity_id": eid,
                "name": {
                    "text": str(payload.get("text") or ""),
                    "kind": nk,
                    "source": "script",
                    "chapter": max(1, int(payload.get("chapter") or 1)),
                    "evidence": str(p.evidence or ""),
                    "confidence": float(p.confidence or 0.0),
                    "confirmed": True,
                },
            })
            ops_out.append({"op": "set_proposal", "proposal_key": p.proposal_key, "status": "accepted", "resolved_identity_ref": eid})
        elif p.kind == "merge":
            src = payload.get("source_entity_id")
            tgt = payload.get("target_entity_id")
            if not src or not tgt:
                raise asset_store.AssetValidationError(
                    "merge 提案缺少 source_entity_id/target_entity_id",
                    code="asset.validation.failed",
                )
            ops_out.append({
                "op": "merge_identity",
                "source_entity_id": src,
                "target_entity_id": tgt,
                "cast_choice": str(payload.get("cast_choice") or "target"),
            })
            ops_out.append({"op": "set_proposal", "proposal_key": p.proposal_key, "status": "accepted", "resolved_identity_ref": str(tgt)})

    return asset_store.mutate_batch(project, expected_revision=expected_revision, ops=ops_out, actor=actor)


# ─────────────── 自检 ───────────────
SAMPLE_SCRIPT = """## 第 1 章 · 雨夜归人

【场景】民政局门口 · 夜 · 外

【动作】林晚把一个牛皮纸袋塞进包里，指节发白。

【动作】林晚月站在台阶上，冷冷看着她。

林晚（低声）：字我签了，你也该放手了。

陆时衍：等等。

【场景】民政局门口 · 日 · 内

【动作】叶飞推门进来。

旁白：多年以后，她仍记得那场雨。

## 第 2 章 · 旧账

【场景】林宅西厢 · 夜 · 内

林晚：你早就知道，对不对？
"""


def cmd_selftest(_args: Any = None) -> int:
    """规则提取与合并的确定性判据（零网络、零写盘）。"""
    rule = extract_rule_assets(SAMPLE_SCRIPT, 1, known_entities=[
        {"kind": "character", "name": "林晚", "aliases": []},
        {"kind": "character", "name": "林晚月", "aliases": []},
        {"kind": "character", "name": "陆时衍", "aliases": []},
        {"kind": "character", "name": "叶飞", "aliases": []},
        {"kind": "scene", "name": "民政局门口", "aliases": []},
        {"kind": "prop", "name": "牛皮纸袋", "aliases": []},
    ])
    scene_names = [x["name"] for x in rule["scenes"]]
    assert scene_names == ["民政局门口"], scene_names
    char_names = [x["name"] for x in rule["characters"]]
    assert "林晚" in char_names and "陆时衍" in char_names and "叶飞" in char_names, char_names
    # 旁白是画外音（VOICE_ONLY），不出角色卡
    assert "旁白" not in char_names, char_names
    # 动作行里「林晚月」命中后不应把「林晚」重复算一次
    assert char_names.count("林晚") == 1, char_names
    assert "林晚月" in char_names, char_names
    assert rule["props"] == [], rule["props"]

    # 章号不存在 → 全空三清单，不抛错
    missing = extract_rule_assets(SAMPLE_SCRIPT, 99)
    assert missing == _empty_result(), missing
    assert extract_rule_assets("", 1) == _empty_result()

    model = {
        "characters": [
            {"name": "林晚", "role_tag": "主角", "cast": "清瘦，深灰风衣",
             "aliases": ["小晚"]},
            {"name": "神秘人", "role_tag": "反派", "appearance": "看不清脸", "aliases": []},
            {"name": "", "role_tag": "", "cast": "", "aliases": []},
        ],
        "scenes": [
            {"name": "民政局门口", "lighting": "冷白路灯", "mood": "压抑"},
        ],
        "props": [
            {"name": "牛皮纸袋", "material": "牛皮纸"},
            {"name": "户口本", "material": "纸质"},
        ],
    }
    merged = merge_candidates(rule, model)
    by_name = {x["name"]: x for x in merged["characters"]}
    assert by_name["林晚"]["role_tag"] == "主角", by_name["林晚"]
    assert by_name["林晚"]["cast"] == "清瘦，深灰风衣"
    assert by_name["林晚"]["aliases"] == ["小晚"]
    assert by_name["林晚"]["source"] == "rule", by_name["林晚"]
    assert by_name["神秘人"]["source"] == "model", by_name["神秘人"]
    assert by_name["神秘人"]["cast"] == "看不清脸", by_name["神秘人"]
    assert [x["name"] for x in merged["scenes"]] == ["民政局门口"]
    assert merged["scenes"][0]["lighting"] == "冷白路灯"
    assert [x["name"] for x in merged["props"]] == ["牛皮纸袋", "户口本"]

    # 模型形状不符 → 按空结果处理，不抛错
    assert merge_candidates(rule, None)["characters"][0]["source"] == "rule"
    assert merge_candidates(rule, {"characters": "坏形状"})["characters"]
    assert merge_candidates({}, {"props": [{"name": "钥匙"}]})["props"] == [
        {"name": "钥匙", "material": "", "source": "model"}]

    # 规则重提不覆盖、不重复：同输入再合并仍是同一批实体
    again = merge_candidates(rule, {})
    assert [x["name"] for x in again["characters"]] == char_names, again["characters"]

    # ── 火宝 extractor 判据移植（C-ASSET-EXTRACT@2）──
    # 道具三问的机检部分：场景陈设直接弃；一章最多 3 件按序截断
    props_model = {"props": [
        {"name": "牛皮纸袋", "material": "牛皮纸"},
        {"name": "定情玉佩", "material": "玉"},
        {"name": "公堂案桌", "material": "红木"},   # 场景陈设 → 弃
        {"name": "信件", "material": "纸质"},
        {"name": "第四件道具", "material": ""},     # 超出 3 件 → 截断
    ]}
    m_props = merge_candidates({}, props_model)["props"]
    assert [x["name"] for x in m_props] == ["牛皮纸袋", "定情玉佩", "信件"], m_props
    # 剧情道具不因相近字根误杀（灯/门/窗不在陈设词表里）
    m_lamp = merge_candidates({}, {"props": [{"name": "信号灯", "material": "铁"}]})["props"]
    assert [x["name"] for x in m_lamp] == ["信号灯"], m_lamp
    # 近名去重（括号前主体）：「林小雨（主角）」与「林小雨」是同一实体
    nm = merge_candidates({}, {"characters": [
        {"name": "林小雨", "role_tag": "主角", "cast": "A", "aliases": []},
        {"name": "林小雨（主角）", "role_tag": "", "cast": "B", "aliases": []},
    ]})["characters"]
    assert len(nm) == 1 and nm[0]["cast"] == "A", nm

    # schema 形状（严格模式要求：required 覆盖全部属性、不许多余属性）
    for key in ("characters", "scenes", "props"):
        spec = ASSET_EXTRACT_SCHEMA["properties"][key]["items"]
        assert set(spec["required"]) == set(spec["properties"]), key
        assert spec["additionalProperties"] is False, key
    assert set(ASSET_EXTRACT_SCHEMA["required"]) == {"characters", "scenes", "props"}

    print("✓ asset_extract self-test 通过（场景去重 / 需出卡说话人 / 名册动作行匹配 / "
          "道具恒空 / 模型补空字段 / 模型独有追加 / 形状异常不抛 / "
          "道具陈设弃与 3 件上限 / 近名括号归一）")
    return 0


def main(argv: List[str] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        description="剧本三清单提取（库文件；--self-test 单跑判据）")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    return cmd_selftest(args) if args.self_test else 0
