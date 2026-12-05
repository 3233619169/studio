#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""asset_names.py — 名称/伤衣标记归一、摘要、blocking 候选召回与 merge/split 规划。

只允许依赖标准库与 `asset_codes`；禁止 import `asset_store` / `asset_media`。
"""

from __future__ import annotations

import hashlib

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from studio_core import asset_codes
from studio_core.helpers import canonical_json as _canonical_json


def normalize_name(s: str) -> str:
    """NFKC + 小写 + 标点分隔符转空格 + 合并空白。"""
    text = unicodedata.normalize("NFKC", str(s or "")).strip().lower()
    text = re.sub(r"[·/—_()（）\[\]【】]", " ", text)
    text = re.sub(r"[^\w\u4e00-\u9fff]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


_GENERIC_EPITHET_WORDS_RE = re.compile(
    r"^(?:(?:蒙面|持剑|持刀|神秘)?(?:黑衣人|白衣人|灰衣人|青衣人|红衣人|紫衣人)|"
    r"蒙面人|神秘人|陌生人|少年|少女|青年|老者|老人|老妪|老妇|男子|女子|大汉|壮汉|"
    r"中年人|青年人|来人|身影|人影|声音|路人|弟子|杂役弟子|外门弟子|内门弟子|"
    r"核心弟子|执事|长老|护卫|侍卫|士兵|村民|掌柜|小二|书童|丫鬟|侍女|家丁|仆人)$"
)
_GENERIC_EPITHET_COMPOUND_RE = re.compile(
    r"^(?:[黑白色灰青红蓝紫金银绿黄玄素锦粗布破旧]?[衣袍衫裙甲纱发须眉眼面]|"
    r"高大|瘦高|矮胖|肥硕|枯瘦|年轻|年迈|中年|俊美|阴鸷|冷峻|独臂|独眼|蒙面|"
    r"持剑|持刀|外门|内门|核心|杂役|执事|宗门|家族){1,3}"
    r"(?:少年|少女|青年|男子|女子|男人|女人|老者|老人|老头|老妪|修士|弟子|长老|"
    r"执事|公子|小姐|少爷|姑娘|大汉|护卫|侍卫|杀手|刺客|来人|身影|人影)$"
)


def is_generic_epithet(text: str) -> bool:
    """判断名称是否为外观代称或泛指身份称谓（全仓唯一真源）。"""
    cleaned = normalize_name(text).replace(" ", "")
    if not cleaned:
        return False
    return bool(
        _GENERIC_EPITHET_WORDS_RE.match(cleaned)
        or _GENERIC_EPITHET_COMPOUND_RE.match(cleaned)
    )



def names_digest(names: Iterable[Any]) -> str:
    """只对 `confirmed=true` 的名称条目求摘要（未确认提案不触发章节 stale）。"""
    rows: List[Dict[str, Any]] = []
    for entry in names or ():
        if isinstance(entry, dict):
            confirmed = bool(entry.get("confirmed", False))
            text = str(entry.get("text") or "")
            kind = str(entry.get("kind") or "")
            chapter = int(entry.get("chapter") or 1)
        else:
            confirmed = bool(getattr(entry, "confirmed", False))
            text = str(getattr(entry, "text", "") or "")
            kind = str(getattr(entry, "kind", "") or "")
            chapter = int(getattr(entry, "chapter", 1) or 1)
        if not confirmed or not text:
            continue
        rows.append(
            {
                "text": text,
                "norm": normalize_name(text),
                "kind": kind,
                "chapter": chapter,
            }
        )
    rows.sort(key=lambda r: (r["kind"], r["norm"], r["text"], r["chapter"]))
    h = hashlib.sha256(_canonical_json(rows).encode("utf-8")).hexdigest()
    return f"sha256:{h}"


def _entry_dict(ident: Any) -> Dict[str, Any]:
    if isinstance(ident, dict):
        return ident
    return ident.model_dump()


def known_entity_index(
    registry: Any,
    chapter_text: str = "",
    *,
    kinds: Optional[Sequence[str]] = None,
    active_only: bool = True,
    limit: int = 30,
) -> Dict[str, Any]:
    """从 AssetRegistryView + 章节正文派生 top-K blocking 候选。

    只返回 `candidates`（含 `why`）与 `candidates_truncated: bool`。
    """
    identities = getattr(registry, "identities", None)
    if identities is None and isinstance(registry, dict):
        identities = registry.get("identities") or {}
    identities = identities or {}

    allowed_kinds = set(kinds) if kinds else {"character", "scene", "prop", "group", "voice"}
    norm_chapter = normalize_name(chapter_text) if chapter_text else ""

    scored: List[Tuple[int, str, Dict[str, Any]]] = []
    for eid, raw_ident in sorted(identities.items()):
        ident = _entry_dict(raw_ident)
        if active_only and ident.get("status", "active") != "active":
            continue
        if ident.get("merged_into"):
            continue
        kind = str(ident.get("kind") or "")
        if kind not in allowed_kinds:
            continue

        canonical = str(ident.get("canonical_name") or "").strip()
        all_names: List[str] = []
        if canonical:
            all_names.append(canonical)
        for ne in ident.get("names") or []:
            t = str(ne.get("text") if isinstance(ne, dict) else getattr(ne, "text", "") or "").strip()
            if t and t not in all_names:
                all_names.append(t)

        why: List[str] = []
        score = 0
        if norm_chapter:
            for nm in all_names:
                n = normalize_name(nm)
                if not n:
                    continue
                if n in norm_chapter:
                    why.append(f"正文命中:{nm}")
                    score += 10
                    break
        else:
            why.append("registry")
            score = 1

        if norm_chapter and not why:
            continue

        pl = ident.get("prompt_locks") or {}
        anchor = ""
        if isinstance(pl, dict):
            anchor = (
                str(pl.get("silhouette") or "")
                or str(pl.get("face") or "")
                or str(pl.get("outfit_form") or "")
                or str(pl.get("voice") or "")
            )[:80]

        scored.append(
            (
                -score,
                str(ident.get("base_code") or eid),
                {
                    "entity_id": eid,
                    "base_code": ident.get("base_code", ""),
                    "kind": kind,
                    "canonical_name": canonical,
                    "names": all_names,
                    "anchor": anchor or canonical,
                    "why": "、".join(why) if why else "registry",
                },
            )
        )

    scored.sort(key=lambda row: (row[0], row[1]))
    truncated = len(scored) > max(1, int(limit))
    candidates = [row[2] for row in scored[: max(1, int(limit))]]
    return {
        "candidates": candidates,
        "candidates_truncated": truncated,
    }


def _shared_bigram(a: str, b: str) -> bool:
    if len(a) < 2 or len(b) < 2:
        return False
    bigrams_a = {a[i : i + 2] for i in range(len(a) - 1)}
    for i in range(len(b) - 1):
        if b[i : i + 2] in bigrams_a:
            return True
    return False


def find_possible_duplicates(
    registry: Any,
    candidate_name: str,
    kind: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """blocking 漏召回兜底：子串或 >=2 字连续片段命中现有 active identity 名称。"""
    norm_cand = normalize_name(candidate_name).replace(" ", "")
    if not norm_cand:
        return []
    identities = getattr(registry, "identities", None)
    if identities is None and isinstance(registry, dict):
        identities = registry.get("identities") or {}
    hits: List[Dict[str, Any]] = []
    for eid, raw_ident in sorted((identities or {}).items()):
        ident = _entry_dict(raw_ident)
        if ident.get("status", "active") != "active" or ident.get("merged_into"):
            continue
        if kind and ident.get("kind") != kind:
            continue
        names = [ident.get("canonical_name", "")] + [
            str(n.get("text") if isinstance(n, dict) else getattr(n, "text", "") or "")
            for n in (ident.get("names") or [])
        ]
        for nm in names:
            n = normalize_name(nm).replace(" ", "")
            if not n:
                continue
            if norm_cand == n or norm_cand in n or n in norm_cand or _shared_bigram(norm_cand, n):
                hits.append({"entity_id": eid, "canonical_name": ident.get("canonical_name", ""), "matched": nm})
                break
    return hits


def resolve_name(
    registry: Any,
    text: str,
    kind: Optional[str] = None,
    *,
    fuzzy_en_threshold: float = 0.90,
) -> Dict[str, Any]:
    """解析名称到 active identity：仅专属 canonical/alias 允许 exact 唯一命中；epithet 绝不 exact 命中。"""
    target_norm = normalize_name(text)
    if not target_norm:
        return {"status": "empty", "entity_id": None, "candidates": []}

    identities = getattr(registry, "identities", None)
    if identities is None and isinstance(registry, dict):
        identities = registry.get("identities") or {}

    exact_hits: List[str] = []
    epithet_hits: List[str] = []
    fuzzy_hits: List[Tuple[float, str]] = []
    is_ascii = all(ord(ch) < 128 for ch in target_norm)

    for eid, raw_ident in sorted((identities or {}).items()):
        ident = _entry_dict(raw_ident)
        if ident.get("status", "active") != "active" or ident.get("merged_into"):
            continue
        if kind and ident.get("kind") != kind:
            continue
        matched_exact = False
        matched_epithet = False
        for ne in ident.get("names") or []:
            nm = str(ne.get("text") if isinstance(ne, dict) else getattr(ne, "text", "") or "")
            ne_kind = str(ne.get("kind") if isinstance(ne, dict) else getattr(ne, "kind", "") or "alias")
            n = normalize_name(nm)
            if not n:
                continue
            is_ep = ne_kind == "epithet" or is_generic_epithet(nm)
            if is_ep:
                if n == target_norm:
                    matched_epithet = True
                continue
            if ne_kind in ("canonical", "alias"):
                if n == target_norm:
                    matched_exact = True
                    break
                if is_ascii and all(ord(ch) < 128 for ch in n):
                    ratio = SequenceMatcher(None, target_norm, n).ratio()
                    if ratio >= fuzzy_en_threshold:
                        fuzzy_hits.append((ratio, eid))
        if not matched_exact:
            canonical = str(ident.get("canonical_name") or "")
            canon_norm = normalize_name(canonical)
            if canon_norm and canon_norm == target_norm:
                if is_generic_epithet(canonical):
                    matched_epithet = True
                else:
                    matched_exact = True
        if matched_exact:
            if eid not in exact_hits:
                exact_hits.append(eid)
        elif matched_epithet:
            if eid not in epithet_hits:
                epithet_hits.append(eid)

    if len(exact_hits) == 1:
        return {"status": "exact", "entity_id": exact_hits[0], "candidates": exact_hits}
    if len(exact_hits) > 1:
        return {"status": "ambiguous", "entity_id": None, "candidates": exact_hits}
    if epithet_hits:
        return {"status": "ambiguous_epithet", "entity_id": None, "candidates": epithet_hits}

    fuzzy_hits.sort(reverse=True)
    fuzzy_ids = []
    for _r, eid in fuzzy_hits:
        if eid not in fuzzy_ids:
            fuzzy_ids.append(eid)
    if fuzzy_ids:
        return {"status": "proposal", "entity_id": None, "candidates": fuzzy_ids}
    return {"status": "unmatched", "entity_id": None, "candidates": []}


def from_key(from_point: Any) -> Tuple[int, int]:
    """比较键 `(chapter, segment or 1)`。"""
    if isinstance(from_point, dict):
        ch = int(from_point.get("chapter") or 1)
        seg = int(from_point.get("segment") or 1)
    else:
        ch = int(getattr(from_point, "chapter", 1) or 1)
        seg = int(getattr(from_point, "segment", None) or 1)
    return (ch, seg)


def merge_plan(
    registry: Any,
    source_entity_id: str,
    target_entity_id: str,
    cast_choice: str = "target",
) -> Dict[str, Any]:
    """纯函数计算 merge 方案（含冲突检测、uid 归属、look_id 重命名、from 下限、plan_hash）。"""
    if source_entity_id == target_entity_id:
        raise ValueError("source_entity_id 与 target_entity_id 不能相同")
    if cast_choice not in ("target", "source"):
        raise ValueError(f"非法 cast_choice: {cast_choice!r}")

    identities = getattr(registry, "identities", None)
    looks = getattr(registry, "looks", None)
    if identities is None and isinstance(registry, dict):
        identities = registry.get("identities") or {}
        looks = registry.get("looks") or {}

    src_raw = (identities or {}).get(source_entity_id)
    tgt_raw = (identities or {}).get(target_entity_id)
    if not src_raw or not tgt_raw:
        raise ValueError("source 或 target identity 不存在")

    src = _entry_dict(src_raw)
    tgt = _entry_dict(tgt_raw)

    if src.get("merged_into"):
        raise ValueError(f"{source_entity_id} 已被合并至 {src['merged_into']}")
    if tgt.get("merged_into"):
        raise ValueError(f"{target_entity_id} 已被合并至 {tgt['merged_into']}")
    if tgt.get("status") == "retired":
        raise ValueError(f"target {target_entity_id} 已退场，不可作为合并目标")
    if src.get("kind") != tgt.get("kind"):
        raise ValueError(f"不同类别不可直接合并: {src.get('kind')} vs {tgt.get('kind')}")
    if target_entity_id in (src.get("distinct_from") or []) or source_entity_id in (tgt.get("distinct_from") or []):
        raise ValueError("存在 distinct_from 标记，禁止自动合并")

    all_looks = [_entry_dict(l) for l in (looks or {}).values()]
    tgt_looks = [l for l in all_looks if l["entity_id"] == target_entity_id]
    src_looks = sorted(
        [l for l in all_looks if l["entity_id"] == source_entity_id],
        key=lambda l: (from_key(l.get("from") or l.get("from_point")), l["uid"]),
    )

    tgt_base = next((l for l in tgt_looks if l.get("variant_type") == "base" and l.get("status") == "active"), None)
    if tgt.get("kind") != "voice" and not tgt.get("no_portrait") and tgt_base is None:
        raise ValueError(f"target {target_entity_id} 缺少 active base look")

    existing_ids = {l["look_id"] for l in tgt_looks}
    look_moves: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []

    target_base_uid = tgt_base["uid"] if tgt_base else None
    target_base_from = (tgt_base.get("from") or tgt_base.get("from_point")) if tgt_base else {"chapter": 1}

    for lk in src_looks:
        old_vtype = lk["variant_type"]
        new_vtype = "outfit" if old_vtype == "base" else old_vtype
        new_look_id = asset_codes.alloc_look_id(tgt, new_vtype, existing_ids)
        existing_ids.add(new_look_id)

        old_from = lk.get("from") or lk.get("from_point") or {"chapter": 1}
        new_from = dict(old_from)
        from_clamped = False
        if tgt_base and from_key(old_from) < from_key(target_base_from):
            new_from = dict(target_base_from)
            from_clamped = True
            conflicts.append(
                {
                    "type": "from_clamped",
                    "look_uid": lk["uid"],
                    "original_from": old_from,
                    "clamped_from": new_from,
                }
            )

        look_moves.append(
            {
                "uid": lk["uid"],
                "old_look_id": lk["look_id"],
                "new_look_id": new_look_id,
                "old_variant_type": old_vtype,
                "new_variant_type": new_vtype,
                "new_parent_uid": target_base_uid,
                "original_from": old_from if from_clamped else None,
                "new_from": new_from,
            }
        )

    target_orig_look_uids = [l["uid"] for l in tgt_looks]
    plan_core = {
        "source_entity_id": source_entity_id,
        "target_entity_id": target_entity_id,
        "cast_choice": cast_choice,
        "look_moves": [
            {k: m[k] for k in ("uid", "new_look_id", "new_variant_type", "new_from")}
            for m in look_moves
        ],
    }
    plan_hash = "sha256:" + hashlib.sha256(_canonical_json(plan_core).encode("utf-8")).hexdigest()
    return {
        "source_entity_id": source_entity_id,
        "target_entity_id": target_entity_id,
        "cast_choice": cast_choice,
        "look_moves": look_moves,
        "target_orig_look_uids": target_orig_look_uids,
        "conflicts": conflicts,
        "plan_hash": plan_hash,
    }
