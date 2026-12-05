# -*- coding: utf-8 -*-
"""studio_core/storyboard_compiler.py — 中文分镜卡真源：解析、H3/Seedance 确定性编译与校验。

真源 = storyboard/ch-NNN.json（中文分镜卡 + [EN] 英文槽位，内部章号字段 ``chapter``）。
prompts/ch-NNN.md 是编译产物：英文外观锁逐字复制、切点时间码、(Sx) 发声编号、台词行
均由代码确定性生成（同 scripts/build_h3.py 的哲学：这些以前由模型手打，现在由代码保证），
可随时从真源幂等重编译；手改内容只进 JSON 的 *_override 字段，不污染编译产物。
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from studio_core import asset_codes, asset_names, asset_store, video_model
from studio_core.asset_manager import list_assets
from studio_core.style_lock import parse_lock, read_style_block
from studio_core.drama_format import MEDIA_SURFACE
from studio_core.build_seedance import _SEEDANCE20_CONSTRAINTS
from studio_core.shot_planner import SHOT_MAX, SHOT_MIN

_DICT_PROVIDER = None


def register_dictionary_provider(provider) -> None:
    """由上层（如 server.core.prompt_registry）注入运行时词典解析器，保持核心零 HTTP 依赖。"""
    global _DICT_PROVIDER
    _DICT_PROVIDER = provider


def _read_override_dictionary_items(project_dir: Optional[str], dict_id: str) -> Optional[List[Any]]:
    if not project_dir:
        return None
    path = os.path.join(project_dir, ".studio", "dictionaries_override.json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        raw = data.get(dict_id) if isinstance(data, dict) else None
        if isinstance(raw, list):
            return raw
        if isinstance(raw, dict) and isinstance(raw.get("items"), list):
            return raw["items"]
    except Exception:
        pass
    return None


def _resolve_moderation_pairs(project_dir: Optional[str], dict_id: str, fallback: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    if _DICT_PROVIDER is not None:
        try:
            getter = getattr(_DICT_PROVIDER, f"get_{dict_id}", None)
            if dict_id == "moderation_cn":
                res = _DICT_PROVIDER.get_moderation_replacements_cn(project_dir)
                if res:
                    return res
            elif dict_id == "moderation_en":
                res = _DICT_PROVIDER.get_moderation_replacements_en(project_dir)
                if res:
                    return res
            elif dict_id == "moderation_dialogue_cn":
                res = _DICT_PROVIDER.get_dialogue_moderation_replacements(project_dir)
                if res is not None:
                    return list(res)
        except Exception:
            pass
    items = _read_override_dictionary_items(project_dir, dict_id)
    if items is not None:
        return [(it["source"], it["target"]) for it in items if isinstance(it, dict) and "source" in it and "target" in it]
    return list(fallback)


def _resolve_seedance_constraints(project_dir: Optional[str]) -> List[str]:
    if _DICT_PROVIDER is not None:
        try:
            res = _DICT_PROVIDER.get_seedance_constraints(project_dir)
            if res:
                return list(res)
        except Exception:
            pass
    items = _read_override_dictionary_items(project_dir, "seedance_constraints")
    if items:
        res = []
        for x in items:
            if isinstance(x, str) and x.strip():
                res.append(x.strip())
            elif isinstance(x, dict) and str(x.get("source") or "").strip():
                res.append(str(x["source"]).strip())
        if res:
            return res
    return list(_SEEDANCE20_CONSTRAINTS)

# ---------------------------------------------------------------- 路径与常量

STORYBOARD_VERSION = 1

ASSET_MD_FILES = {
    "character": "人物提示词.md",
    "scene": "场景提示词.md",
    "prop": "道具提示词.md",
}
# 小标题不许改字（与 references/asset-prompts.md 的资产卡纪律一致）
ANCHOR_HEADINGS = {
    "lock": "### 英文外观锁（Appearance Lock）",
    "voice": "### H3 音色句（英文，一句：音色、语速、气质）",
    "space": "### H3 空间句（英文，一句：空间结构与固定物件）",
    "shape": "### H3 形制句（英文，一句：形制与材质）",
}
SECTION_PREFIXES = ("角色：", "场景：", "道具：")

EN_MARKER = "[EN]"

# 段时长硬区间：默认档（2.0/H3）兜底值；各档位区间一律由 video_model.segment_rule
# 派生（seg_duration_range_for），不得复制 12/30 等字面量另写判定分支。
SEG_DURATION_RANGE = (4, 15)
IMAGES_LIMIT = 9

# 中文卡 → 英文兜底转写（action_en 缺失时的降级用，不是主路径）
SIZE_EN = {
    "全景": "a full shot", "中景": "a medium shot", "中近景": "a medium close shot",
    "近景": "a close shot", "特写": "a close-up", "大特写": "an extreme close-up",
    "远景": "a long shot", "半身": "a medium shot",
}
MOVE_EN = {
    "固定机位": "the camera holds a static shot", "缓推": "the camera pushes in slowly",
    "急推": "the camera pushes in fast", "缓拉": "the camera pulls back slowly",
    "横移": "the camera tracks sideways", "跟拍": "the camera follows the subject",
    "摇镜": "the camera pans across the scene", "升降": "the camera cranes up",
}
MODE_LABEL_CN = {"inner": "心声", "voiceover": "画外音", "media": "电话", "on_screen": ""}


def seg_duration_range_for(project_dir: Optional[str] = None) -> Tuple[float, float]:
    """项目档位的段长硬区间（R1）：真源 = video_model.segment_rule。

    project_dir 缺失/无 drama_meta.json 时按 DEFAULT_VIDEO_MODEL（2.0）档，与存量行为一致。"""
    model = video_model.read_video_model(project_dir) if project_dir else None
    return video_model.segment_dur_range(model)


def _segment_rule_for(project_dir: Optional[str] = None) -> "video_model.SegmentRule":
    """项目档位的 SegmentRule（教学行与校验共用一次读取，不逐处另读盘）。"""
    model = video_model.read_video_model(project_dir) if project_dir else None
    return video_model.segment_rule(model)


def _seg_range_text(lo: float, hi: float) -> str:
    """区间文字：%g 格式化 12.0 仍是 `12`，教学行与 WARN 文案共用。"""
    return "%g~%g" % (lo, hi)


def segment_duration_issues(seg: Dict[str, Any], rule: "video_model.SegmentRule",
                            *, is_final: bool) -> List[str]:
    """固定目标模型的段头、镜头合计与单镜边界诊断；2.5 返回空列表。"""
    if rule.target_seconds is None:
        return []
    shots = [sh for sh in seg.get("shots") or [] if isinstance(sh, dict)]
    total = sum(_num_seconds(sh.get("dur_sec")) for sh in shots)
    head = _num_seconds(seg.get("duration_sec"))
    issues: List[str] = []
    if not video_model.duration_matches_rule(rule, total, is_final=is_final):
        expected = ("尾段 %g~%g 秒" % (rule.min_seconds, rule.target_seconds)
                    if is_final else "精确 %g 秒" % rule.target_seconds)
        issues.append("ERROR: 段 %s 镜头时长合计 %gs，当前模型要求%s" % (
            seg.get("segment_id"), total, expected))
    if abs(head - total) > 0.5 + 1e-9:
        issues.append("ERROR: 段 %s 标头 %gs 与镜头合计 %gs 不一致" % (
            seg.get("segment_id"), head, total))
    for shot in shots:
        duration = _num_seconds(shot.get("dur_sec"))
        if not SHOT_MIN - 1e-9 <= duration <= SHOT_MAX + 1e-9:
            issues.append("ERROR: 段 %s 镜 %s 时长 %gs，单镜须在 %g~%g 秒内" % (
                seg.get("segment_id"), shot.get("no"), duration, SHOT_MIN, SHOT_MAX))
    return issues


def storyboard_path(project_dir: str, chapter: int) -> str:
    return os.path.join(project_dir, "storyboard", f"ch-{chapter:03d}.json")


def load_storyboard(project_dir: str, chapter: int) -> Optional[Dict[str, Any]]:
    """读真源；不存在或损坏返回 None（调用方走 legacy 兜底）。"""
    path = storyboard_path(project_dir, chapter)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("segments") is not None:
            return data
    except Exception:
        pass
    return None


def save_storyboard(project_dir: str, chapter: int, data: Dict[str, Any], model: Optional[str] = None,
                    *, stage: str = "delivery") -> str:
    """原子写真源（tmp + replace），返回路径。

    产物自描述（溯源）：每次落盘自动盖 ``generated_at``（ISO 本地时间带时区），
    传入 ``model`` 时同时盖生成模型。不传 model 不抹掉已有值——单段重编译、
    手改保存等不知道模型的调用方保留原溯源。内部章号字段为 ``chapter``
    （编号恒等式：章号 N = storyboard/ch-NNN.json）。
    ``stage=authoring`` 允许未补全英文槽位和未就绪资产的草稿落盘；
    默认 ``delivery`` 仍执行完整出片门禁。"""
    path = storyboard_path(project_dir, chapter)
    require_valid_storyboard_source(data, project_dir, stage=stage)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = dict(data)
    data.setdefault("version", STORYBOARD_VERSION)
    data.pop("ep", None)
    data["chapter"] = chapter
    data["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    if model:
        data["model"] = model
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


# ---------------------------------------------------------------- 资产锚点与画风句

def _strip_section_prefix(name: str) -> str:
    for p in SECTION_PREFIXES:
        if name.startswith(p):
            return name[len(p):]
    return name


def read_anchor_sections(project_dir: str) -> Dict[str, Dict[str, str]]:
    """优先从 registry v2 (`prompt_locks` + `cast_lock`) 抽英文锚点小节；未迁项目兼容回退 MD。"""
    out: Dict[str, Dict[str, str]] = {}
    if project_dir and os.path.isdir(project_dir):
        try:
            from studio_core import asset_store, cast_lock

            reg = asset_store.load_registry(project_dir, strict=False)
            for ident in reg.identities.values():
                if ident.merged_into or ident.status != "active":
                    continue
                pl = ident.prompt_locks
                bucket: Dict[str, str] = {}
                if ident.kind == "character":
                    lock_txt = cast_lock.render_lock(project_dir, ident)
                    if not lock_txt and pl and pl.outfit_detail.strip():
                        if not re.search(r"[\u4e00-\u9fa5]", pl.outfit_detail):
                            lock_txt = pl.outfit_detail.strip()
                    if lock_txt:
                        bucket["lock"] = lock_txt
                    if pl and pl.voice.strip():
                        bucket["voice"] = pl.voice.strip()
                elif ident.kind == "scene" and pl:
                    sp = (pl.outfit_detail or pl.silhouette or "").strip()
                    if sp:
                        bucket["space"] = sp
                elif ident.kind == "prop" and pl:
                    sh = (pl.silhouette or pl.outfit_detail or "").strip()
                    if sh:
                        bucket["shape"] = sh
                elif ident.kind == "voice" and pl and pl.voice.strip():
                    bucket["voice"] = pl.voice.strip()
                if bucket:
                    out.setdefault(ident.canonical_name, {}).update(bucket)
                    for nm in ident.names:
                        if nm.confirmed and nm.text.strip():
                            out.setdefault(nm.text.strip(), {}).update(bucket)
        except Exception:
            pass

    for kind, fn in ASSET_MD_FILES.items():
        path = os.path.join(project_dir, "assets", fn)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except Exception:
            continue
        cur_name: Optional[str] = None
        cur_key: Optional[str] = None
        cur_buf: List[str] = []
        heading_to_key = {v: k for k, v in ANCHOR_HEADINGS.items()}

        def flush() -> None:
            nonlocal cur_key, cur_buf
            if cur_name and cur_key:
                body = "\n".join(cur_buf).strip()
                if body:
                    out.setdefault(cur_name, {}).setdefault(cur_key, body)
            cur_key = None
            cur_buf = []

        for line in text.splitlines():
            s = line.strip()
            if s.startswith("## "):
                flush()
                cur_name = _strip_section_prefix(s[3:].strip())
                # 去掉模板提示尾巴（如「示例角色（照它填，填完改名字和内容，或直接删掉）」）
                cur_name = re.sub(r"（.*$", "", cur_name).strip()
            else:
                m = heading_to_key.get(s)
                if m and cur_name:
                    flush()
                    cur_key = m
                elif cur_key is not None:
                    if s.startswith("### ") or s.startswith("> "):
                        # 下一个小节开始 / 注释行
                        if s.startswith("### "):
                            flush()
                        continue
                    if s:
                        cur_buf.append(s)
        flush()
    return out


def read_style_line(project_dir: str) -> str:
    """画风锁 STYLE 块正文；锁里没有已填的 STYLE 块时返回空串（不做兜底猜测）。

    取句优先级统一走 resolve_style_sentence：锁 STYLE 块 > 真源 style_en > 通用兜底。
    """
    return read_style_block(project_dir)


def resolve_style_sentence(data: Dict[str, Any], project_dir: str) -> str:
    """H3 编译的画风句唯一取值口。

    锁是画风真源（卡确认时把卡的 H3 段首句写进锁），所以锁 STYLE 块优先；
    真源 style_en（LLM 现编句）只兜「老项目有真源但锁还没升级」的场景；
    两头都没有才给通用兜底——每章重新发明画风就是跨章风格漂移，不许。
    """
    locked = read_style_block(project_dir)
    if locked:
        return locked
    from_source = (data.get("style_en") or "").strip()
    if from_source:
        return from_source
    return "Stylized cinematic CG, high contrast, shallow depth of field."


def asset_entry_map(project_dir: str) -> Dict[str, Dict[str, Any]]:
    """资产代码 → 资产条目（kind/name/controls + 按 look_uid join `asset_media.video_ready`）。"""
    try:
        items = list_assets(project_dir)
    except Exception:
        return {}
    from studio_core import asset_media, ref_manifest

    media_idx = asset_media.index(project_dir) if project_dir else {}
    v1_manifest = (ref_manifest.load_manifest(project_dir) or {}).get("assets") or {} if (project_dir and not media_idx) else {}
    out: Dict[str, Dict[str, Any]] = {}
    for a in items:
        code = a.get("code")
        if not code:
            continue
        row = dict(a)
        uid = str(row.get("look_uid") or "")
        if media_idx and uid and project_dir:
            row["video_ready"] = asset_media.video_ready(project_dir, uid, media_index=media_idx)
        elif not media_idx and code in v1_manifest:
            master = (v1_manifest.get(code) or {}).get("master") or {}
            rel = str(master.get("file") or "").replace("\\", "/")
            abs_p = os.path.join(project_dir, rel.replace("/", os.sep)) if rel else ""
            row["video_ready"] = bool(
                master.get("video_ready") is True
                and master.get("status") in (None, "approved")
                and abs_p
                and os.path.isfile(abs_p)
            )
        else:
            row["video_ready"] = False
        out[code] = row
    return out


def _subject_code(subject: Dict[str, Any]) -> str:
    """从主体槽位提取逻辑资产代码（look_id > legacy code > entity_id 剥离 ENT-）。"""
    raw = str(subject.get("look_id") or subject.get("code") or "").strip().upper()
    if raw:
        try:
            _eid, base, vt, n = asset_codes.normalize(raw)
            if vt == "base":
                return base
            rev_prefix = {"outfit": "O", "state": "S", "disguise": "D", "form": "F"}[vt]
            return f"{base}-{rev_prefix}{n}"
        except ValueError:
            return raw
    eid = str(subject.get("entity_id") or "").strip().upper()
    if eid.startswith("ENT-"):
        return eid[4:]
    return ""


def _lookup_asset_entry(
    asset_map: Dict[str, Dict[str, Any]], subject: Dict[str, Any]
) -> Tuple[str, Optional[Dict[str, Any]]]:
    """优先按 look_uid 匹配资产条目，再按 look_id/code -> base_code -> entity_id 匹配。"""
    uid = str(subject.get("look_uid") or "").strip()
    if uid:
        for k, v in asset_map.items():
            if isinstance(v, dict) and v.get("look_uid") == uid:
                return k, v
    code = _subject_code(subject)
    if code and code in asset_map:
        return code, asset_map[code]
    if code:
        try:
            _eid, base, _vt, _n = asset_codes.normalize(code)
            if base in asset_map:
                return base, asset_map[base]
        except ValueError:
            pass
    eid = str(subject.get("entity_id") or "").strip()
    if eid:
        for k, v in asset_map.items():
            if isinstance(v, dict) and v.get("entity_id") == eid:
                return k, v
    return code, None


def _resolve_subject_binding(
    raw_code: str,
    disp: str,
    reg: Any = None,
    *,
    source: str = "llm_card",
) -> Dict[str, Any]:
    """把分镜卡/对白中识别到的逻辑代码解析为 v2 subject dict（不再写入 legacy code 作为新真源）。"""
    cleaned = (raw_code or "").strip().upper()
    norm_code = cleaned
    base_code = cleaned
    try:
        _eid_hint, base_code, vt, n = asset_codes.normalize(cleaned)
        if vt == "base":
            norm_code = base_code
        else:
            rev_prefix = {"outfit": "O", "state": "S", "disguise": "D", "form": "F"}[vt]
            norm_code = f"{base_code}-{rev_prefix}{n}"
    except ValueError:
        pass

    entity_id = asset_codes.entity_id_for(base_code) if asset_codes.BASE_RE.fullmatch(base_code) else f"ENT-{base_code}"
    look_uid: Optional[str] = None
    look_id = norm_code
    name = (disp or "").strip()

    if reg is not None and getattr(reg, "identities", None):
        matched_look = next(
            (lk for lk in reg.looks.values() if lk.look_id.upper() == norm_code),
            None,
        )
        matched_ident = None
        if matched_look is not None:
            matched_ident = reg.identities.get(matched_look.entity_id)
        else:
            matched_ident = next(
                (ident for ident in reg.identities.values() if ident.base_code.upper() == base_code),
                None,
            )
            if matched_ident is not None:
                matched_look = next(
                    (
                        lk
                        for lk in reg.looks.values()
                        if lk.entity_id == matched_ident.entity_id
                        and lk.variant_type == "base"
                        and lk.status != "retired"
                    ),
                    None,
                ) or next(
                    (lk for lk in reg.looks.values() if lk.entity_id == matched_ident.entity_id),
                    None,
                )
        if matched_ident is not None:
            cur_eid = matched_ident.entity_id
            seen = {cur_eid}
            while cur_eid in reg.identities and reg.identities[cur_eid].merged_into:
                nxt = reg.identities[cur_eid].merged_into
                if not nxt or nxt in seen:
                    break
                seen.add(nxt)
                cur_eid = nxt
            target_ident = reg.identities.get(cur_eid, matched_ident)
            entity_id = target_ident.entity_id
            if matched_look is not None and matched_look.entity_id != target_ident.entity_id:
                re_lk = reg.looks.get(matched_look.uid)
                if re_lk and re_lk.entity_id == target_ident.entity_id:
                    matched_look = re_lk
                else:
                    matched_look = next(
                        (
                            lk
                            for lk in reg.looks.values()
                            if lk.entity_id == target_ident.entity_id
                            and lk.variant_type == "base"
                            and lk.status != "retired"
                        ),
                        None,
                    ) or next(
                        (lk for lk in reg.looks.values() if lk.entity_id == target_ident.entity_id),
                        None,
                    )
            if matched_look is not None:
                look_uid = matched_look.uid
                look_id = matched_look.look_id
            elif norm_code == base_code:
                look_id = target_ident.base_code
            if not name:
                name = target_ident.canonical_name

    return {
        "entity_id": entity_id,
        "look_uid": look_uid,
        "look_id": look_id,
        "name": name or look_id,
        "casting_evidence": {"source": source},
    }


def _asset_kind(code: str, entry: Optional[Dict[str, Any]]) -> str:
    if entry and entry.get("kind"):
        kind = entry["kind"]
        if kind in ("scene", "prop", "group"):
            return kind
    if code.startswith("SCN"):
        return "scene"
    if code.startswith(("PRP", "PROP")):
        return "prop"
    if code.startswith("GRP"):
        return "group"
    return "character"


_SPEAKER_MODIFIER_RE = re.compile(
    r"\s*[（(【\[]\s*(?:画外音|旁白|内心(?:独白)?|心声|电话音|OS|O\.S\.|"
    r"OFF[\s-]?SCREEN|V\.O\.|VOICE[\s-]?OVER)\s*[）)】\]]\s*$",
    re.IGNORECASE,
)


def _normalize_speaker_name(raw: str) -> str:
    text = str(raw or "").strip()
    while True:
        stripped = _SPEAKER_MODIFIER_RE.sub("", text).strip()
        if stripped == text:
            return text
        text = stripped


def _speaker_aliases(item: Dict[str, Any]) -> List[str]:
    aliases: List[Any] = []
    raw_aliases = item.get("aliases")
    if isinstance(raw_aliases, str):
        aliases.append(raw_aliases)
    elif isinstance(raw_aliases, (list, tuple)):
        aliases.extend(raw_aliases)
    raw_names = item.get("names")
    if isinstance(raw_names, (list, tuple)):
        aliases.extend(raw_names)
    out: List[str] = []
    for alias in aliases:
        if isinstance(alias, dict):
            if alias.get("kind") == "epithet":
                continue
            alias = alias.get("text") or alias.get("name") or alias.get("alias")
        else:
            kind_attr = getattr(alias, "kind", None)
            if kind_attr == "epithet":
                continue
            text_attr = getattr(alias, "text", None)
            if text_attr is not None:
                alias = text_attr
        text = str(alias or "").strip()
        if not text or asset_names.is_generic_epithet(text):
            continue
        out.append(text)
    return out


def _speaker_code_candidates(raw: Any) -> List[str]:
    text = str(raw or "").strip().upper()
    if not text:
        return []
    candidates = [text]
    if text.startswith("@"):
        candidates.append(text[1:])
    return list(dict.fromkeys(candidates))


def _find_speaker_code(
    raw: Any,
    subjects: List[Dict[str, Any]],
    asset_map: Dict[str, Any],
) -> str:
    for candidate in _speaker_code_candidates(raw):
        for subject in subjects:
            if not isinstance(subject, dict):
                continue
            code = _subject_code(subject)
            if code and code == candidate:
                return code
        for key, entry in asset_map.items():
            if not isinstance(entry, dict):
                continue
            entry_codes = {
                str(entry.get(field) or "").strip().upper()
                for field in ("code", "look_id", "base_code")
            }
            if candidate in entry_codes or candidate == str(key).strip().upper():
                return _subject_code({
                    "look_id": entry.get("look_id") or entry.get("code") or key,
                }) or str(key).strip().upper()
    return ""


def _speaker_name_matches(item: Dict[str, Any], normalized_name: str, *, include_epithets: bool = True) -> bool:
    item_name = str(item.get("name") or "")
    candidates: List[str] = []
    if item_name and (include_epithets or not asset_names.is_generic_epithet(item_name)):
        candidates.append(item_name)
    candidates.extend(_speaker_aliases(item))
    return any(_normalize_speaker_name(name) == normalized_name for name in candidates if name)


def resolve_dialogue_speaker(
    dialogue: Dict[str, Any],
    subjects: List[Dict[str, Any]],
    asset_map: Dict[str, Any],
) -> Tuple[str, Optional[str]]:
    raw_code = dialogue.get("speaker_code")
    code = _find_speaker_code(raw_code, subjects, asset_map)
    if code:
        return code, None

    speaker_name = _normalize_speaker_name(dialogue.get("speaker") or "")
    if speaker_name:
        subj_matches: List[str] = []
        for subject in subjects:
            if isinstance(subject, dict) and _speaker_name_matches(subject, speaker_name, include_epithets=True):
                subj_code = _subject_code(subject)
                if subj_code and subj_code not in subj_matches:
                    subj_matches.append(subj_code)
        if len(subj_matches) == 1:
            return subj_matches[0], None
        if len(subj_matches) > 1:
            return "", "ambiguous"

        if asset_names.is_generic_epithet(speaker_name):
            return "", "ambiguous_epithet"

        entries = sorted(
            asset_map.items(),
            key=lambda item: 0 if _asset_kind(str(item[0]), item[1]) == "character" else 1,
        )
        matched_codes: List[str] = []
        matched_bases: set[str] = set()
        for key, entry in entries:
            if not isinstance(entry, dict):
                continue
            if _asset_kind(str(key), entry) == "costume":
                continue
            if not _speaker_name_matches(entry, speaker_name, include_epithets=False):
                continue
            resolved_code = _subject_code({
                "look_id": entry.get("look_id") or entry.get("code") or key,
            }) or str(key).strip().upper()
            try:
                _eid, base, _vt, _n = asset_codes.normalize(resolved_code)
            except ValueError:
                base = resolved_code
            matched_bases.add(base)
            if resolved_code not in matched_codes:
                matched_codes.append(resolved_code)
        if len(matched_bases) == 1 and matched_codes:
            return matched_codes[0], None
        if len(matched_bases) > 1:
            return "", "ambiguous"
    return "", "unparsed"


def _ensure_speaker_subject(
    subjects: List[Dict[str, Any]],
    code: str,
    display_name: str,
    asset_map: Dict[str, Any],
    registry: Any = None,
) -> None:
    for subject in subjects:
        if not isinstance(subject, dict):
            continue
        subject_code = _subject_code(subject)
        if not subject_code:
            continue
        if subject_code == code:
            return
        try:
            _, subject_base, _, _ = asset_codes.normalize(subject_code)
            _, speaker_base, _, _ = asset_codes.normalize(code)
            if subject_base == speaker_base:
                return
        except ValueError:
            pass

    _matched_key, entry = _lookup_asset_entry(asset_map, {"look_id": code})
    if _asset_kind(code, entry) != "character":
        return
    used_slots = {
        subject.get("slot") for subject in subjects
        if isinstance(subject.get("slot"), int) and not isinstance(subject.get("slot"), bool)
    }
    slot = next((candidate for candidate in range(1, IMAGES_LIMIT + 1) if candidate not in used_slots), None)
    if slot is None:
        return
    binding = _resolve_subject_binding(code, display_name, registry, source="speaker_auto")
    if entry:
        binding["entity_id"] = entry.get("entity_id") or binding["entity_id"]
        binding["name"] = entry.get("name") or display_name or code
        if registry is None or code == str(entry.get("code") or "").upper():
            binding["look_uid"] = entry.get("look_uid")
    subjects.append({"slot": slot, **binding})


def normalize_storyboard_speakers(
    seg: Dict[str, Any],
    asset_map: Dict[str, Any],
    registry: Any = None,
) -> None:
    raw_subjects = seg.get("subjects")
    subjects = raw_subjects if isinstance(raw_subjects, list) else []
    seg["subjects"] = subjects
    for shot in seg.get("shots") or []:
        if not isinstance(shot, dict):
            continue
        for dialogue in shot.get("dialogue") or []:
            if not isinstance(dialogue, dict):
                continue
            code, _status = resolve_dialogue_speaker(dialogue, subjects, asset_map)
            dialogue["speaker_code"] = code
            if code:
                _ensure_speaker_subject(
                    subjects, code,
                    _normalize_speaker_name(dialogue.get("speaker") or ""),
                    asset_map, registry,
                )


_INTERNAL_CODE_RE = re.compile(r"(?:CHR|SCN|PRP|PROP|GRP|LOC|VOICE)-\d{2,4}(?:-[OSDF]\d{1,2})?", re.IGNORECASE)
_PLACEHOLDER_RE = re.compile(r"\{\{[^{}]+\}\}|<TODO\b[^>]*>|\bTODO\b", re.IGNORECASE)
_CONTROL_MARKER_RE = re.compile(r"\[EN\]|\[(?:subject_definitions|summary|retention_analysis|detailed_description|overall_soundscape|non_diegetic_music)\]|\[Shot\s+\d+\]", re.IGNORECASE)
_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_ASSET_CODE_RE = re.compile(r"[A-Z]{2,4}-\d{2,4}(?:-[OSDF]\d{1,2})?")


def _has_asset_registry(project_dir: str) -> bool:
    return any(os.path.isfile(os.path.join(project_dir, rel)) for rel in (
        "04-素材接线单.md", os.path.join("assets", ".asset_list.json"),
        *(os.path.join("assets", filename) for filename in ASSET_MD_FILES.values()),
    ))


def _text_hygiene_issues(text: Any, location: str, *, english: bool = False,
                         allow_na: bool = False, allow_empty: bool = False) -> List[str]:
    value = str(text or "").strip()
    if not value:
        if allow_empty:
            return []
        hint = "；无内容时显式填写 N/A" if allow_na else ""
        return [f"ERROR: {location} 不能为空{hint}"]
    if allow_na and value.upper() in ("N/A", "NA"):
        return []
    if not allow_na and value.upper() in ("N/A", "NA"):
        return [f"ERROR: {location} 不能填写 N/A"]
    issues: List[str] = []
    if _INTERNAL_CODE_RE.search(value):
        issues.append(f"ERROR: {location} 泄漏内部资产编号；正文只写人物/场景名称或模型协议标签")
    if _PLACEHOLDER_RE.search(value):
        issues.append(f"ERROR: {location} 含未完成占位符；必须替换为真实内容或 N/A")
    if _CONTROL_MARKER_RE.search(value):
        issues.append(f"ERROR: {location} 混入分镜卡控制标记；控制标记只能出现在卡片原始行首")
    if english and _CJK_RE.search(value):
        issues.append(f"ERROR: {location} 含中文；英文编译槽位必须是完整英文或 N/A")
    return issues


def prompt_override_issues(text: Any, location: str = "手改稿") -> List[str]:
    value = str(text or "").strip()
    if not value:
        return [f"ERROR: {location} 不能为空"]
    return [f"ERROR: {location} {message}" for _level, message in _compiled_prompt_hygiene_issues(value)]


def storyboard_business_issues(data: Dict[str, Any], project_dir: Optional[str] = None,
                               *, stage: str = "delivery") -> List[str]:
    """分镜业务校验：创作期允许不完整草稿，出片期要求字段与资产齐备。"""
    authoring = stage == "authoring"
    issues: List[str] = []
    segments = [seg for seg in (data.get("segments") or []) if isinstance(seg, dict)]
    if not segments:
        return ["ERROR: 分镜真源没有任何段"]
    registry_present = bool(project_dir and _has_asset_registry(project_dir))
    asset_map = asset_entry_map(project_dir) if registry_present else {}
    anchors = read_anchor_sections(project_dir) if registry_present else {}
    rule = _segment_rule_for(project_dir)
    if data.get("style_en"):
        issues.extend(_text_hygiene_issues(data.get("style_en"), "整章 style_en", english=True))

    for seg_index, seg in enumerate(segments, 1):
        seg_id = seg.get("segment_id")
        location = f"段 {seg_id}"
        is_final = seg_index == len(segments)
        normalize_storyboard_speakers(seg, asset_map)
        for field in ("summary_cn", "summary_en", "soundscape_cn", "soundscape_en", "music_cn", "music_en"):
            issues.extend(_text_hygiene_issues(
                seg.get(field), f"{location} {field}", english=field.endswith("_en"),
                allow_na=field.startswith(("soundscape_", "music_")), allow_empty=authoring))
        for override_field in ("prompt_override", "seedance_override"):
            override = str(seg.get(override_field) or "").strip()
            if not override:
                continue
            issues.extend(prompt_override_issues(override, f"{location} {override_field}"))
            if rule.target_seconds is not None:
                match = re.search(r"段\s*%s\s*[·:：]\s*(\d+(?:\.\d+)?)\s*s" % seg_id, override)
                duration = float(match.group(1)) if match else 0.0
                if not video_model.duration_matches_rule(rule, duration, is_final=is_final):
                    expected = ("尾段 %g~%g 秒" % (rule.min_seconds, rule.target_seconds)
                                if is_final else "精确 %g 秒" % rule.target_seconds)
                    issues.append(f"ERROR: {location} {override_field} 时长须为{expected}，当前 {duration:g}s")
        subjects = [s for s in (seg.get("subjects") or []) if isinstance(s, dict)]
        if not subjects:
            issues.append(f"ERROR: {location} 无主体槽位")
        slots: set = set()
        subject_codes: set = set()
        for index, subject in enumerate(subjects, 1):
            code = _subject_code(subject)
            slot = subject.get("slot") or index
            is_text_only_with_eid = bool(subject.get("text_only") and subject.get("entity_id") and not code)
            code_valid = is_text_only_with_eid
            if not is_text_only_with_eid and code:
                try:
                    asset_codes.normalize(code)
                    code_valid = bool(_ASSET_CODE_RE.fullmatch(code))
                except ValueError:
                    code_valid = False
            if not code_valid:
                issues.append(f"ERROR: {location} 主体 {index} 资产代码格式非法：{code or '空'}")
            if not isinstance(slot, int) or isinstance(slot, bool) or not 1 <= slot <= IMAGES_LIMIT:
                issues.append(f"ERROR: {location} 主体槽位非法：Image {slot}（须为 1~{IMAGES_LIMIT}）")
            if slot in slots:
                issues.append(f"ERROR: {location} 主体槽位重复：Image {slot}")
            slots.add(slot)
            if code:
                if code in subject_codes:
                    issues.append(f"ERROR: {location} 主体资产重复：{code}")
                subject_codes.add(code)
            issues.extend(_text_hygiene_issues(
                subject.get("name"), f"{location} 主体 {code or index} 名称", allow_empty=authoring))
            if not registry_present or (not code and not subject.get("entity_id")):
                continue
            matched_key, entry = _lookup_asset_entry(asset_map, subject)
            if entry is None:
                issues.append(f"ERROR: {location} 主体引用未知资产 {code or subject.get('entity_id')}")
                continue
            description = str(entry.get("description") or entry.get("role") or "")
            if not description and not authoring:
                issues.append(f"ERROR: {location} 资产 {code} 定义仍为空")
            elif _PLACEHOLDER_RE.search(description):
                issues.append(f"ERROR: {location} 资产 {code} 仍是 TODO，未完成资产定义")
            if not authoring and not subject.get("text_only") and not entry.get("video_ready"):
                issues.append(f"ERROR: {location} 资产 {code} 没有 approved/video_ready 参考图")
            if authoring:
                continue
            kind = _asset_kind(matched_key or code, entry)
            names = {subject.get("name", ""), entry.get("name", ""), code, matched_key}
            anchor_key = {"character": "lock", "scene": "space", "prop": "shape"}.get(kind)
            anchor_text = next((anchors.get(name, {}).get(anchor_key)
                                for name in names if name and anchors.get(name, {}).get(anchor_key)), "")
            if anchor_key and not anchor_text:
                issues.append(f"ERROR: {location} 资产 {code} 缺少{ANCHOR_HEADINGS[anchor_key]}")
            elif anchor_key:
                issues.extend(_text_hygiene_issues(
                    anchor_text, f"{location} 资产 {code} {ANCHOR_HEADINGS[anchor_key]}", english=True))

        subject_bases: set = set()
        for c in subject_codes:
            subject_bases.add(c)
            try:
                _, b, _, _ = asset_codes.normalize(c)
                subject_bases.add(b)
            except ValueError:
                pass

        shots = [sh for sh in (seg.get("shots") or []) if isinstance(sh, dict)]
        if not shots:
            issues.append(f"ERROR: {location} 无镜头")
        shot_numbers: set = set()
        for shot in shots:
            shot_no = shot.get("no")
            if shot_no in shot_numbers:
                issues.append(f"ERROR: {location} 镜号重复：{shot_no}")
            shot_numbers.add(shot_no)
            shot_location = f"{location} 镜 {shot_no}"
            issues.extend(_text_hygiene_issues(
                shot.get("action_cn"), f"{shot_location} action_cn", allow_empty=authoring))
            issues.extend(_text_hygiene_issues(
                shot.get("action_en"), f"{shot_location} action_en", english=True, allow_empty=authoring))
            for d_index, dialogue in enumerate(shot.get("dialogue") or [], 1):
                d_location = f"{shot_location} 台词 {d_index}"
                if not isinstance(dialogue, dict):
                    issues.append(f"ERROR: {d_location} 不是有效对象")
                    continue
                issues.extend(_text_hygiene_issues(dialogue.get("speaker"), f"{d_location} speaker"))
                issues.extend(_text_hygiene_issues(dialogue.get("line"), f"{d_location} line"))
                mode = dialogue.get("mode") or "on_screen"
                if mode not in ("on_screen", "inner", "voiceover", "media"):
                    issues.append(f"ERROR: {d_location} mode 非法：{mode}")
                if mode == "media":
                    issues.extend(_text_hygiene_issues(dialogue.get("media"), f"{d_location} media"))
                speaker_code = str(dialogue.get("speaker_code") or "").strip().upper()
                if mode != "on_screen":
                    continue
                if not speaker_code:
                    issues.append(f"ERROR: {d_location} 说话人未解析到资产代码，无法绑定口型")
                elif speaker_code not in subject_bases:
                    issues.append(f"ERROR: {d_location} 说话人 {speaker_code} 未挂入本段主体")
                if registry_present and speaker_code:
                    spk_entry = asset_map.get(speaker_code)
                    if spk_entry is None:
                        try:
                            _, spk_base, _, _ = asset_codes.normalize(speaker_code)
                            spk_entry = asset_map.get(spk_base)
                        except ValueError:
                            spk_entry = None
                    if spk_entry is None:
                        issues.append(f"ERROR: {d_location} 说话人引用未知资产 {speaker_code}")
    return issues


def storyboard_source_issues(data: Dict[str, Any], project_dir: Optional[str] = None,
                             *, stage: str = "delivery") -> List[str]:
    return storyboard_duration_issues(data, project_dir) + storyboard_business_issues(
        data, project_dir, stage=stage)


def require_valid_storyboard_source(data: Dict[str, Any], project_dir: str,
                                    *, stage: str = "delivery") -> None:
    issues = storyboard_source_issues(data, project_dir, stage=stage)
    if issues:
        raise ValueError("；".join(issues))


# ---------------------------------------------------------------- 中文分镜卡解析

_SEG_HEAD_RE = re.compile(r"(?m)^#{0,3}\s*\*{0,2}段\s*(\d+)\s*[·:：]\s*(\d+)\s*s?\s*\*{0,2}\s*$")
_SUBJ_ITEM_RE = re.compile(r"Image\s*(\d+)\s*[=＝]\s*([A-Za-z]{2,4}-\d{2,4}(?:-[OSDFosdf]\d{1,2})?)\s*[（(]([^）)]*)[）)]?")
_SHOT_HEAD_RE = re.compile(r"^【镜\s*(\d+)\s*[】］]\s*([^｜|\n]*)[｜|]([^｜|\n]*)[｜|](\d+(?:\.\d+)?)\s*s?\s*$")
_ACTION_RE = re.compile(r"^画面\s*[:：]\s*(.*)$")
_DIALOGUE_RE = re.compile(r"^台词\s*([^（(：:\n]+?)\s*(?:[（(]([^）)]*)[）)])?\s*[:：]\s*(.*)$")
_SOUND_RE = re.compile(r"^【声音】\s*(.*)$")
_MUSIC_RE = re.compile(r"^【配乐】\s*(.*)$")
_SUMMARY_RE = re.compile(r"^【概括】\s*(.*)$")
_EN_SLOT_RE = re.compile(r"^\[EN\]\s*(style|summary|shot\s*(\d+)|soundscape|music)\s*[:：]\s*(.*)$", re.IGNORECASE)


def _mode_from_label(label: str) -> str:
    label = label or ""
    if "心声" in label or "内心" in label or "独白" in label:
        return "inner"
    if "画外" in label or "旁白" in label:
        return "voiceover"
    if "电话" in label or "广播" in label or "录音" in label or "通话" in label:
        return "media"
    return "on_screen"


def _mode_and_emotion(label: str) -> Tuple[str, str]:
    """台词标注拆解：「心声，压抑」「画外音」「（颤抖）」→ (mode, emotion)。

    标注里含心声/画外音/旁白的段决定发声方式，其余段是情绪（Seedance 编译用）。
    四态（R8）：心声/内心/独白 → inner；画外/旁白 → voiceover；电话/广播/录音/通话
    → media（介质声，闭口）；其余 → on_screen。多态标注按 inner > voiceover > media
    优先级裁决（如「心声，电话」→ inner），不允许顺序覆盖。"""
    label = (label or "").strip()
    if not label:
        return "on_screen", ""
    mode_hits: List[str] = []
    emotion_parts: List[str] = []
    for part in re.split(r"[，,、]", label):
        part = part.strip()
        if not part:
            continue
        if "心声" in part or "内心" in part or "独白" in part:
            mode_hits.append("inner")
        elif "画外" in part or "旁白" in part:
            mode_hits.append("voiceover")
        elif "电话" in part or "广播" in part or "录音" in part or "通话" in part:
            mode_hits.append("media")
        else:
            emotion_parts.append(part)
    for mode in ("inner", "voiceover", "media"):
        if mode in mode_hits:
            return mode, "，".join(emotion_parts)
    return "on_screen", "，".join(emotion_parts)


def _media_word(label: str) -> str:
    """标注里的介质词（电话/广播/录音），media 态闭口标注与 H3 表面词共用。"""
    for w in ("电话", "广播", "录音"):
        if w in (label or ""):
            return w
    return "电话"


def parse_storyboard_card(raw: str, chapter: int, name_by_code: Dict[str, str],
                          project_dir: Optional[str] = None, *,
                          is_final: bool = True) -> Tuple[Dict[str, Any], List[str]]:
    """解析 LLM 双轨输出（中文分镜卡 + [EN] 槽位）为真源 JSON。

    project_dir 决定段长规则（R1）：2.0/H3 非尾段精确目标秒数、尾段允许平台下限到目标；
    2.5 保持 12~30s 区间校验。`is_final=False` 用于批级卡，避免把批尾误当章尾。
    缺省按 DEFAULT_VIDEO_MODEL（2.0）档。真源内部章号字段为 ``chapter``。

    返回 (storyboard_data, issues)。issues 为 ["WARN: ..." / "ERROR: ..."] 字符串列表，
    由调用方决定呈现方式（不自动重试，门禁哲学）。
    """
    issues: List[str] = []
    style_en = ""
    rule = _segment_rule_for(project_dir)
    seg_lo, seg_hi = rule.min_seconds, rule.max_seconds
    seg_range_text = _seg_range_text(seg_lo, seg_hi)
    seg_hits = list(_SEG_HEAD_RE.finditer(raw or ""))
    if not seg_hits:
        return {}, ["ERROR: 输出里没有「## 段 N · Xs」段头，无法解析分镜卡"]

    # [EN] style 全局槽：首个段头之前或任意位置的 style 槽都收
    style_m = re.search(r"^\[EN\]\s*style\s*[:：]\s*(.+)$", raw, re.MULTILINE | re.IGNORECASE)
    if style_m:
        style_en = style_m.group(1).strip()

    reg = asset_store.load_registry(project_dir) if project_dir else None

    segments: List[Dict[str, Any]] = []
    for i, hit in enumerate(seg_hits):
        seg_id = int(hit.group(1))
        duration = int(hit.group(2))
        body = raw[hit.end(): seg_hits[i + 1].start() if i + 1 < len(seg_hits) else len(raw)]
        lines = body.splitlines()

        seg: Dict[str, Any] = {
            "segment_id": seg_id,
            "duration_sec": duration,
            "frame_mode": "reference",
            "summary_cn": "",
            "summary_en": "",
            "subjects": [],
            "shots": [],
            "soundscape_cn": "",
            "soundscape_en": "",
            "music_cn": "",
            "music_en": "",
            "compile_issues": [],
            "prompt_override": None,
            "seedance_override": None,
        }

        cur_shot: Optional[Dict[str, Any]] = None
        en_mode: Optional[str] = None  # None | ("summary"|"soundscape"|"music"|"shot N")

        for ln in lines:
            s = ln.strip()
            if not s:
                en_mode = None if en_mode and en_mode != "shot" else en_mode
                continue
            # LLM 常给结构行加 markdown 加粗（**【镜 1】**）：剥掉再匹配，内容一并去噪
            if "*" in s:
                s = s.replace("*", "").strip()
                if not s:
                    continue

            en_m = _EN_SLOT_RE.match(s)
            if en_m:
                slot = re.sub(r"\s*\d+\s*$", "", en_m.group(1).lower())  # "shot 1" 归一成 "shot"
                shot_no = int(en_m.group(2)) if en_m.group(2) else None
                val = en_m.group(3).strip()
                if slot == "style":
                    en_mode = None
                    continue
                if slot == "shot":
                    en_mode = f"shot {shot_no}"
                    shot = next((x for x in seg["shots"] if x["no"] == shot_no), None)
                    if shot is not None:
                        shot["action_en"] = val
                else:
                    en_mode = slot
                    key = {"summary": "summary_en", "soundscape": "soundscape_en", "music": "music_en"}[slot]
                    seg[key] = val
                continue

            if en_mode == "summary":
                seg["summary_en"] = (seg["summary_en"] + " " + s).strip()
                continue
            if en_mode == "soundscape":
                seg["soundscape_en"] = (seg["soundscape_en"] + " " + s).strip()
                continue
            if en_mode == "music":
                seg["music_en"] = (seg["music_en"] + " " + s).strip()
                continue
            if en_mode and en_mode.startswith("shot "):
                no = int(en_mode.split()[1])
                shot = next((x for x in seg["shots"] if x["no"] == no), None)
                if shot is not None:
                    shot["action_en"] = (shot.get("action_en", "") + " " + s).strip()
                continue
            en_mode = None

            m = _SUMMARY_RE.match(s)
            if m:
                seg["summary_cn"] = m.group(1).strip()
                continue
            m = _SOUND_RE.match(s)
            if m:
                seg["soundscape_cn"] = m.group(1).strip()
                continue
            m = _MUSIC_RE.match(s)
            if m:
                seg["music_cn"] = m.group(1).strip()
                continue

            # 主体槽位行（【主体】Image 1 = CHR-001（叶飞）；...）
            if "Image" in s and "=" in s:
                for it in _SUBJ_ITEM_RE.finditer(s):
                    slot_no = int(it.group(1))
                    code = it.group(2).strip().upper()
                    disp = it.group(3).strip() or name_by_code.get(code, "")
                    binding = _resolve_subject_binding(code, disp, reg, source="llm_card")
                    seg["subjects"].append({"slot": slot_no, **binding})
                continue

            m = _SHOT_HEAD_RE.match(s)
            if m:
                cur_shot = {
                    "no": int(m.group(1)),
                    "size": m.group(2).strip() or "中景",
                    "move": m.group(3).strip() or "固定机位",
                    "dur_sec": float(m.group(4)),
                    "action_cn": "",
                    "action_en": "",
                    "dialogue": [],
                    "cast_overrides": [],
                }
                seg["shots"].append(cur_shot)
                continue

            m = _ACTION_RE.match(s)
            if m and cur_shot is not None:
                cur_shot["action_cn"] = (cur_shot["action_cn"] + " " + m.group(1).strip()).strip()
                continue

            m = _DIALOGUE_RE.match(s)
            if m:
                speaker = m.group(1).strip()
                mark = m.group(2) or ""
                mode, emotion = _mode_and_emotion(mark)
                line_text = m.group(3).strip()
                target = cur_shot if cur_shot is not None else (seg["shots"][0] if seg["shots"] else None)
                if target is None:
                    target = {"no": 1, "size": "中景", "move": "固定机位", "dur_sec": 4.0,
                              "action_cn": "", "action_en": "", "dialogue": [], "cast_overrides": []}
                    seg["shots"].append(target)
                    cur_shot = target
                target["dialogue"].append({
                    "speaker": speaker,
                    "speaker_code": None,  # 编译期按名字归到主体
                    "mode": mode,
                    "emotion": emotion,
                    "line": line_text,
                    # media 态的介质词（电话/广播/录音）：闭口标注与 H3 表面词都从它派生
                    "media": _media_word(mark) if mode == "media" else "",
                })
                continue

        # ---- 段级校验 ----
        if not seg["shots"]:
            issues.append(f"ERROR: 段 {seg_id} 没有【镜 N】镜头行")
        total = sum(float(x.get("dur_sec") or 0) for x in seg["shots"])
        if rule.target_seconds is not None:
            issues.extend(segment_duration_issues(
                seg, rule, is_final=(is_final and i == len(seg_hits) - 1)))
        elif seg["shots"] and not (seg_lo - 1 <= total <= seg_hi + 1):
            issues.append(f"WARN: 段 {seg_id} 镜头时长合计 {total:g}s 超出 {seg_range_text}s 建议区间")
        if not seg["subjects"]:
            issues.append(f"WARN: 段 {seg_id} 没有【主体】槽位行，参考图绑定将为空")
        for sh in seg["shots"]:
            if not sh.get("action_en"):
                issues.append(f"WARN: 段 {seg_id} 镜 {sh['no']} 缺 [EN] shot 行，将用中文卡直译兜底")
        if rule.target_seconds is None and seg["duration_sec"] \
                and not (seg_lo <= seg["duration_sec"] <= seg_hi):
            issues.append(f"WARN: 段 {seg_id} 标头时长 {seg['duration_sec']}s 超出 {seg_range_text}s")

        segments.append(seg)

    data = {"version": STORYBOARD_VERSION, "chapter": chapter, "style_en": style_en, "segments": segments}
    return data, issues


def resolve_speaker_codes(data: Dict[str, Any], project_dir: str) -> None:
    """就地回填台词资产代码，并把段外说话角色补入主体。"""
    entry_map = asset_entry_map(project_dir)
    reg = asset_store.load_registry(project_dir) if project_dir else None
    for seg in data.get("segments", []):
        if isinstance(seg, dict):
            normalize_storyboard_speakers(seg, entry_map, reg)


# ---------------------------------------------------------------- H3 英文六段编译

_KIND_ROLE_EN = {"scene": "the location", "prop": "the prop", "group": "the appearance", "character": "the appearance"}


def _letter(idx: int) -> str:
    return chr(65 + (idx % 26))


def _fallback_action_en(sh: Dict[str, Any], subject_slot: int) -> str:
    size = SIZE_EN.get((sh.get("size") or "").strip(), "a medium shot")
    move = MOVE_EN.get((sh.get("move") or "").strip(), "the camera holds a steady frame")
    return f"The camera frames <Subject {subject_slot}> in {size}; {move} as the staged action unfolds."


def _dialogue_en_lines(seg: Dict[str, Any], sh: Dict[str, Any], code_to_subject: Dict[str, int],
                       code_to_sx: Dict[str, str], issues: List[str],
                       project_dir: Optional[str] = None) -> List[str]:
    out: List[str] = []
    seg_id = seg.get("segment_id", 1)
    sh_no = sh.get("no", 1)
    for d in sh.get("dialogue", []):
        code = d.get("speaker_code")
        if not code:
            speaker_name = str(d.get("speaker") or "").strip()
            code = next((c for c, s in code_to_subject.items()
                         if s.get("name") == speaker_name), None)
        if not code or code not in code_to_subject:
            issues.append(f"WARN: 台词说话人「{d.get('speaker', '')}」未归到本段主体，挂到首个角色主体")
            code = next((c for c, s in code_to_subject.items() if s.get("_kind") == "character"), None) \
                or next(iter(code_to_subject), None)
            if not code:
                continue
        slot = code_to_subject[code]["slot"]
        sx = code_to_sx.get(code)
        if not sx:
            sx = f"S{len(code_to_sx) + 1}"
            code_to_sx[code] = sx
        # 台词等义改写（开关控制，默认关）发生在 <> 转义之前——改写词典是短语级映射，
        # 转义产生的 〈〉 不会参与匹配
        line = sanitize_dialogue_text(d.get("line", "").strip(), issues, seg_id, sh_no,
                                      project_dir=project_dir)
        line = line.replace("<", "〈").replace(">", "〉")
        mode = d.get("mode", "on_screen")
        if mode == "inner":
            out.append(f"<Subject {slot}> ({sx}) says in an off-screen voiceover as an inner monologue: "
                       f"<d>[Chinese] {line}</d> while their lips remain completely closed, no mouth movement.")
        elif mode == "voiceover":
            out.append(f"<Subject {slot}> ({sx}) says in an off-screen voiceover: "
                       f"<d>[Chinese] {line}</d> while their lips remain completely closed.")
        elif mode == "media":
            # 介质声（电话/广播/录音）：官方公式 `through the N speaker` + 闭口证据——
            # check_h3.PHONE_RE 认 phone/telephone/radio 三种写法，quality_score C15 同骨架
            surface = MEDIA_SURFACE.get((d.get("media") or "").strip(), "phone")
            out.append(f"<Subject {slot}> ({sx}) says through the {surface} speaker: "
                       f"<d>[Chinese] {line}</d> while their lips remain completely closed.")
        else:
            out.append(f"<Subject {slot}> ({sx}) says with active lip-sync: "
                       f"<d>[Chinese] {line}</d>")
    return out


def _retention_state(info: Dict[str, Any], asset_map: Dict[str, Dict[str, Any]]) -> str:
    entry = asset_map.get(info.get("code")) or {}
    if entry and not entry.get("video_ready"):
        return "weak_reference"
    if info["kind"] in ("scene", "group"):
        return "partially_preserved"
    anchor = {"character": "lock", "prop": "shape"}.get(info["kind"])
    if not entry or (anchor and not info.get(anchor)):
        return "partially_preserved"
    return "fully_preserved"


# ---- 人物持久体征双保险注入 ----------------------------------------------------
# 静态参考图只锁外貌与材质，运动轨迹必须独立注入（Seedance 双分支纪律：
# @图片N 锁静态外貌，主体与动作行写具体生物力学步态）。即使上游分镜大模型
# 偶发漏写体征，确定性编译器也在出片前把活跃 traits 的运动学锚点补回。
# 零破坏约定：角色无 traits / 无活跃 marks / 无 behavior_* 时所有产物逐字节不变。

# 中文声音/失语描述 → 确定性英文声纹标注（H3 正文严禁汉字）
# 注意：「哑」单字会误命中「沙哑/嘶哑」，失语只认「哑巴/喑哑/失声/失语」等完整词
_VOICE_CN_EN_HINTS: Tuple[Tuple[str, str], ...] = (
    (r"哑巴|喑哑|失声|失语|不能说话|无声", "mute, non-speaking"),
    (r"口吃|结巴", "stuttering voice"),
    (r"沙哑|嘶哑", "hoarse raspy voice"),
    (r"低沉", "low-pitched voice"),
    (r"气声|虚弱|漏气", "breathy weak voice"),
    (r"机械", "mechanical synthesized voice"),
    (r"温柔|轻柔|轻声", "soft gentle voice"),
    (r"洪亮|浑厚", "resonant full voice"),
    (r"尖细|高亢", "high-pitched voice"),
    (r"口音|方言", "thick regional accent"),
)

# 动作镜触发补强的 category 优先级（预算裁剪顺序：先保硬体征，后补微习惯）
_TRAIT_PRIORITY = {
    "gait_disability": 0,
    "prop_dependency": 1,
    "vocal_speech": 2,
    "sensory_limit": 3,
    "posture_body": 4,
    "micro_habit": 5,
}


def _resolve_segment_subject_constraints(
    project_dir: Optional[str],
    chapter: Optional[int],
    segment: Optional[int],
    subjects: List[Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """按主体解析持久约束（active_traits / active_marks / behavior_* / voice）。

    `project_dir` 为空或 `.asset_list.json` 不存在时立即返回 `{}`——无项目
    上下文的单测零开销、产物零变更。behavior_* 缺省时由活跃 traits 的
    kinematic_en / visual_cue_cn 去重拼接（各最多 2 条防膨胀）。
    """
    if not project_dir or chapter is None:
        return {}
    try:
        from studio_core import asset_store, asset_timeline

        reg = asset_store.load_registry(project_dir, strict=False)
    except Exception:
        return {}
    if not getattr(reg, "identities", None):
        return {}
    chapter_no = max(1, int(chapter))
    seg_no = max(1, int(segment or 1))
    out: Dict[str, Dict[str, Any]] = {}
    for s in subjects or []:
        if not isinstance(s, dict) or s.get("text_only"):
            continue
        eid = str(s.get("entity_id") or "").strip() or asset_timeline._resolve_subject_entity_id(reg, s)
        if not eid:
            continue
        ident = reg.identities.get(eid)
        if ident is None or ident.kind != "character":
            continue
        look = None
        try:
            res = asset_timeline.resolve_look(reg, eid, chapter_no, seg_no)
            look = res.look if res is not None else None
        except Exception:
            look = None
        traits = asset_timeline.active_traits(reg, eid, chapter_no, seg_no)
        marks = asset_timeline.active_marks(reg, eid, look, chapter_no, seg_no)
        pl = ident.prompt_locks
        behavior_cn = str(getattr(pl, "behavior_cn", "") or "").strip() if pl else ""
        behavior_en = str(getattr(pl, "behavior_en", "") or "").strip() if pl else ""
        voice = str(getattr(pl, "voice", "") or "").strip() if pl else ""
        if not (traits or marks or behavior_cn or behavior_en or voice):
            continue
        if not behavior_en:
            seen_en: List[str] = []
            for t in traits:
                en = str(getattr(t, "kinematic_en", "") or "").strip()
                if en and en not in seen_en:
                    seen_en.append(en)
                if len(seen_en) >= 2:
                    break
            behavior_en = "; ".join(seen_en)
        if not behavior_cn:
            seen_cn: List[str] = []
            for t in traits:
                cue = str(getattr(t, "visual_cue_cn", "") or "").strip() or str(getattr(t, "label_cn", "") or "").strip()
                if cue and cue not in seen_cn:
                    seen_cn.append(cue)
                if len(seen_cn) >= 2:
                    break
            behavior_cn = "；".join(seen_cn)
        out[str(s.get("slot"))] = {
            "slot": s.get("slot"),
            "entity_id": eid,
            "code": _subject_code(s),
            "name": str(s.get("name") or ident.canonical_name or ""),
            "canonical_name": ident.canonical_name,
            "traits": traits,
            "marks": marks,
            "behavior_cn": behavior_cn,
            "behavior_en": behavior_en,
            "voice": voice,
            "vocal_speech": any(getattr(t, "category", "") == "vocal_speech" for t in traits),
        }
    return out


def _voice_en_note(con: Dict[str, Any]) -> str:
    """中文 voice / 失语标签 → 确定性英文声纹标注；无映射返回空串。"""
    source = str(con.get("voice") or "")
    for t in con.get("traits") or []:
        if getattr(t, "category", "") == "vocal_speech":
            source += " " + str(getattr(t, "label_cn", "") or "") + " " + str(getattr(t, "visual_cue_cn", "") or "")
    notes: List[str] = []
    for pat, en in _VOICE_CN_EN_HINTS:
        if re.search(pat, source) and en not in notes:
            notes.append(en)
    return ", ".join(notes[:3])


def _physics_en_clause(con: Dict[str, Any]) -> str:
    """H3 subject 定义的 persistent physics 子句（无冒号格式，兼容 _clean_defs）。"""
    en = str(con.get("behavior_en") or "").strip().rstrip(".")
    return "persistent physics (%s)" % en if en else ""


def _subject_lock_cues(con: Dict[str, Any], max_items: int = 2, max_chars: int = 28) -> str:
    """Subject Lock 中文可视锚：traits（按触发优先级）+ 活跃 marks，总长 ≤ max_chars。"""
    cues: List[str] = []
    for t in sorted(
        con.get("traits") or [],
        key=lambda x: _TRAIT_PRIORITY.get(getattr(x, "category", ""), 9),
    ):
        cue = str(getattr(t, "visual_cue_cn", "") or "").strip() or str(getattr(t, "label_cn", "") or "").strip()
        if not cue:
            continue
        if len(cue) > 14:
            cue = cue[:14]
        if cue not in cues:
            cues.append(cue)
        if len(cues) >= max_items:
            break
    for m in con.get("marks") or []:
        if len(cues) >= max_items:
            break
        label = ("%s%s" % (str(getattr(m, "zone", "") or ""), str(getattr(m, "label", "") or ""))).strip()
        if label and label not in cues:
            cues.append(label[:12])
    text = "、".join(cues)
    return text[:max_chars] if text else ""


def _cue_keywords_present(cue: str, text: str) -> bool:
    """cue 的核心词（≥2 字 CJK 片段）是否已在文本中出现（去重防膨胀）。"""
    if not cue:
        return False
    tokens = [t for t in re.findall(r"[\u4e00-\u9fff]{2,}", cue)]
    if not tokens:
        return cue in text
    return any(t in text for t in tokens)


def _subject_cues_for_shot(con: Dict[str, Any], action_text: str, shot_size: str = "") -> str:
    """动作镜触发补强短语：trait_matches_action 命中且核心词未出现时给出（按优先级裁剪）。"""
    from studio_core import asset_timeline

    matched: List[Any] = []
    for t in con.get("traits") or []:
        if asset_timeline.trait_matches_action(t, action_text, shot_size):
            matched.append(t)
    if not matched:
        return ""
    matched.sort(key=lambda x: _TRAIT_PRIORITY.get(getattr(x, "category", ""), 9))
    cues: List[str] = []
    for t in matched[:2]:
        cue = str(getattr(t, "visual_cue_cn", "") or "").strip() or str(getattr(t, "label_cn", "") or "").strip()
        if not cue or _cue_keywords_present(cue, action_text):
            continue
        if len(cue) > 14:
            cue = cue[:14]
        cues.append(cue)
        if len(cues) >= 2:
            break
    return "、".join(cues)[:28]


def _inject_cn_kinematics(
    action: str,
    shot_subjects: List[Dict[str, Any]],
    constraints_by_slot: Dict[str, Dict[str, Any]],
    shot_size: str = "",
    budget: Optional[Dict[str, int]] = None,
) -> str:
    """中文动作镜（Seedance / Dreamina）体征补强：在主体锚点括号内补触发短语。

    优先 `（@图片N）` → `（@图片N，短语）`；无图号引用时在名字后补 `（短语）`。
    每镜每主体最多 1 条最高优先级短语；整段软预算（budget["chars"]）用尽后
    只保留 gait_disability / prop_dependency / vocal_speech 硬体征。
    """
    if not action or not constraints_by_slot:
        return action
    result = action
    for s in shot_subjects:
        if not isinstance(s, dict):
            continue
        con = constraints_by_slot.get(str(s.get("slot"))) or {}
        if not con:
            continue
        cue = _subject_cues_for_shot(con, result, shot_size)
        if not cue:
            continue
        if budget is not None and budget.get("chars", 0) <= 0:
            priorities = {
                _TRAIT_PRIORITY.get(getattr(t, "category", ""), 9)
                for t in (con.get("traits") or [])
                if cue and (str(getattr(t, "visual_cue_cn", "") or "").strip() or str(getattr(t, "label_cn", "") or "").strip())[:14] in cue
            }
            if priorities and min(priorities) > 2:
                continue
        anchor = "（@图片%s）" % s.get("slot")
        pos = result.find(anchor)
        if pos >= 0:
            result = result[:pos] + "（@图片%s，%s）" % (s.get("slot"), cue) + result[pos + len(anchor):]
        else:
            name = str(con.get("name") or "")
            if name and name in result:
                pos = result.find(name)
                result = result[:pos + len(name)] + "（%s）" % cue + result[pos + len(name):]
            else:
                continue
        if budget is not None:
            budget["chars"] = budget.get("chars", 0) - len(cue)
    return result


def _speaking_slots(seg: Dict[str, Any]) -> set:
    """本段有台词的说话人名集合（判定 H3 voice 标注是否携带）。"""
    speakers: set = set()
    for sh in seg.get("shots") or []:
        if not isinstance(sh, dict):
            continue
        for d in sh.get("dialogue") or []:
            if isinstance(d, dict) and str(d.get("speaker") or "").strip():
                speakers.add(str(d.get("speaker")).strip())
    return speakers


def _inject_en_kinematics(
    action_en: str,
    subj_infos: List[Dict[str, Any]],
    shot_size: str = "",
) -> str:
    """H3 英文动作镜体征补强：在 `<Subject N>` 首次出现后插入 `(kinematic_en)`。

    每镜每个主体最多 1 个最高优先级匹配短语；kinematic_en 核心词已在镜内时跳过；
    无约束主体的镜文本逐字节不变。
    """
    if not action_en:
        return action_en
    from studio_core import asset_timeline

    result = action_en
    for x in subj_infos:
        con = x.get("constraints") or {}
        traits = [t for t in (con.get("traits") or []) if asset_timeline.trait_matches_action(t, result, shot_size)]
        if not traits:
            continue
        traits.sort(key=lambda t: _TRAIT_PRIORITY.get(getattr(t, "category", ""), 9))
        inserted = False
        for t in traits:
            kin = str(getattr(t, "kinematic_en", "") or "").strip()
            if not kin:
                continue
            core_words = [w.lower() for w in re.findall(r"[A-Za-z]{4,}", kin)]
            if any(w in result.lower() for w in core_words):
                continue
            anchor = f"<Subject {x['slot']}>"
            pos = result.find(anchor)
            if pos < 0:
                name = str(con.get("name") or "")
                pos = result.find(name) if name else -1
                if pos < 0:
                    continue
                insert_at = pos + len(name)
            else:
                insert_at = pos + len(anchor)
            result = result[:insert_at] + " (" + kin.rstrip(".") + ")" + result[insert_at:]
            inserted = True
            break
        if not inserted:
            # trait 命中但全部核心词已在镜内：不追加（避免稀释）
            continue
    return result


def compile_h3_segment(seg: Dict[str, Any], anchors: Dict[str, Dict[str, str]],
                       style_line: str, asset_map: Dict[str, Dict[str, Any]],
                       fallback_style: str = "",
                       project_dir: Optional[str] = None,
                       chapter: Optional[int] = None) -> Tuple[str, List[str]]:
    """把一段真源编译成 H3 英文六段正文（六段顺序不可调换，模板句式对齐 build_h3 产物）。

    `chapter` 用于读取 Registry v2 的活跃 traits/marks：角色携带持久体征时，
    subject 定义补 `persistent physics (...)` 与 `voice (...)` 子句、动作镜在
    `<Subject N>` 后补运动学短语（双保险，分镜漏写也由编译器确定性补回）；
    无项目上下文或角色无约束时产物逐字节不变。
    """
    issues: List[str] = []
    seg_id = seg.get("segment_id", 1)
    subjects = seg.get("subjects", [])
    if not subjects:
        issues.append(f"ERROR: 段 {seg_id} 无主体槽位，跳过编译")
        return "", issues
    if len(subjects) > IMAGES_LIMIT:
        issues.append(f"WARN: 段 {seg_id} 主体数 {len(subjects)} 超过 {IMAGES_LIMIT}，截断")
        subjects = subjects[:IMAGES_LIMIT]

    constraints_by_slot = _resolve_segment_subject_constraints(
        project_dir, chapter, seg.get("segment_id"), subjects)

    # 主体归档：slot / 锚点 / 类型
    subj_infos: List[Dict[str, Any]] = []
    for idx, s in enumerate(subjects):
        code = _subject_code(s)
        matched_key, entry = _lookup_asset_entry(asset_map, s)
        entry = entry or {}
        kind = _asset_kind(matched_key or code, entry or None)
        entry_name = entry.get("name", "")
        name = s.get("name") or entry_name or code
        info = {"slot": s.get("slot", idx + 1), "code": code, "name": name, "kind": kind,
                "letter": _letter(idx), "_kind": kind, "entity_id": s.get("entity_id", ""),
                "constraints": constraints_by_slot.get(str(s.get("slot"))) or {}}
        # 锚点按资产库正式名优先（卡片【主体】里可能写简称），再退卡片名/代码
        anchor_names = [entry_name, name, code, matched_key]
        if kind == "character":
            info["lock"] = next((anchors.get(n, {}).get("lock") for n in anchor_names if anchors.get(n, {}).get("lock")), "")
            if not info["lock"]:
                issues.append(f"WARN: 段 {seg_id} 角色 {code}({name}) 缺英文外观锁，用占位句（先按 asset-prompts.md 补锁）")
        elif kind == "scene":
            info["space"] = next((anchors.get(n, {}).get("space") for n in anchor_names if anchors.get(n, {}).get("space")), "")
            if not info["space"]:
                issues.append(f"WARN: 段 {seg_id} 场景 {code}({name}) 缺英文空间句，用通用句兜底")
        elif kind == "prop":
            info["shape"] = next((anchors.get(n, {}).get("shape") for n in anchor_names if anchors.get(n, {}).get("shape")), "")
            if not info["shape"]:
                issues.append(f"WARN: 段 {seg_id} 道具 {code}({name}) 缺英文形制句，用通用句兜底")
        subj_infos.append(info)

    L = []
    # [subject_definitions]
    L.append("[subject_definitions]")
    L.append("; ".join(f"Image {x['slot']} = {x['code']} ({x['letter']})" for x in subj_infos) + ".")
    for x in subj_infos:
        if x["kind"] == "character":
            body = x.get("lock") or f"{x['name']}: appearance locked by Image {x['slot']}; detailed English appearance lock pending."
            L.append(f"<Subject {x['slot']}> is {x['letter']}, {body}")
        elif x["kind"] == "scene":
            space = x.get("space") or "an open cinematic space with balanced lighting and solid architecture"
            L.append(f"<Subject {x['slot']}> is {x['letter']}, The location: {space}")
        else:
            shape = x.get("shape") or "a distinct prop with fixed form and material"
            L.append(f"<Subject {x['slot']}> is {x['letter']}, The prop: {shape}")
    role_map = {"character": "the appearance", "scene": "the location", "prop": "the prop", "group": "the appearance"}
    L.append("Role: " + "; ".join(
        f"Image {x['slot']} locks {role_map[x['kind']]} of <Subject {x['slot']}>" for x in subj_infos) + ".")

    # 人物持久体征 Subject Lock：persistent physics / voice 子句（英文，无内部编码与汉字）
    speakers = _speaking_slots(seg)
    for x in subj_infos:
        if x["kind"] != "character":
            continue
        con = x.get("constraints") or {}
        if not con:
            continue
        body = x.get("lock") or ""
        add_ons = ""
        physics = _physics_en_clause(con)
        if physics:
            core_words = [w for w in re.findall(r"[a-z]{5,}", physics.lower())]
            if sum(1 for w in core_words if w in body.lower()) < 2:
                add_ons += "; " + physics
        voice_note = _voice_en_note(con)
        speaks = (
            con.get("vocal_speech")
            or (str(con.get("name") or "") in speakers)
            or (str(con.get("canonical_name") or "") in speakers)
        )
        if voice_note and speaks and voice_note.lower() not in body.lower():
            add_ons += "; voice (%s)" % voice_note
        if add_ons:
            idx_in_L = next(i for i, line in enumerate(L) if line.startswith(f"<Subject {x['slot']}> is "))
            L[idx_in_L] = L[idx_in_L] + add_ons

    # [summary]
    summary_en = sanitize_moderation_text(
        (seg.get("summary_en") or seg.get("summary_cn") or "").strip(), issues, seg_id, label="审核降敏(EN)",
        project_dir=project_dir)
    L.append("")
    L.append("[summary]")
    L.append(f"[reference generation] {summary_en or 'the staged action of this segment.'}")

    # [retention_analysis]（保留强度必须由参考图与资产锚点完成度决定）
    L.append("")
    L.append("[retention_analysis]")
    for x in subj_infos:
        L.append(f"<Subject {x['slot']}>: {_retention_state(x, asset_map)}")

    # [detailed_description]
    L.append("")
    L.append("[detailed_description]")
    style = (style_line or fallback_style or "").strip()
    if style:
        L.append(style)
    scene_subj = next((x for x in subj_infos if x["kind"] == "scene"), None)
    if scene_subj:
        L.append(f"Staged in <Subject {scene_subj['slot']}>.")

    code_to_subject: Dict[str, Dict[str, Any]] = {}
    for x in subj_infos:
        if x.get("code"):
            code_to_subject[x["code"]] = x
            try:
                _, base_c, _, _ = asset_codes.normalize(x["code"])
                code_to_subject.setdefault(base_c, x)
            except ValueError:
                pass
    code_to_sx: Dict[str, str] = {}
    t_cursor = 0.0
    shots = seg.get("shots", [])
    for i, sh in enumerate(shots):
        action_en = sanitize_moderation_text((sh.get("action_en") or "").strip(), issues, seg_id, project_dir=project_dir)
        action_en = _normalize_subject_refs(action_en, subj_infos, asset_map, issues, seg_id, style="h3")
        if not action_en:
            # 兜底镜也必须挂对话人/动作主体，不能永远写 <Subject 1>
            subj = None
            hint = str(sh.get("subject") or sh.get("subject_code") or "")
            for x in subj_infos:
                if hint and hint in (x.get("code"), x.get("name")):
                    subj = x
                    break
            if subj is None:
                cn = str(sh.get("action_cn") or "")
                subj = next((x for x in subj_infos
                             if (x.get("name") and x["name"] in cn) or
                             (x.get("code") and x["code"] in cn)), None)
            if subj is None:
                speaker_codes = [d.get("speaker_code") for d in (sh.get("dialogue") or [])]
                subj = next((code_to_subject[c] for c in speaker_codes
                             if c in code_to_subject), None)
            action_en = _fallback_action_en(sh, (subj or subj_infos[0])["slot"])
        # 人物持久体征运动学补强：分镜漏写时由编译器在 <Subject N> 后确定性补回
        action_en = _inject_en_kinematics(action_en, subj_infos, str(sh.get("size") or ""))
        # 防御：LLM 自带时间码前缀时剥掉，切点由代码统一生成
        action_en = re.sub(r"^At\s+\d+:\d+(?:\.\d+)?\s*,\s*(?:the\s+[\w-]+\s+cuts?\s+to\s+)?", "", action_en, flags=re.I).strip()
        if i == 0:
            L.append(f"[Shot {sh.get('no', i + 1)}] {action_en}")
        else:
            t = t_cursor
            L.append(f"[Shot {sh.get('no', i + 1)}] At 00:{int(t):02d}.{int(round((t - int(t)) * 1000)):03d}, "
                     f"the camera cuts to {action_en}")
        L.extend(_dialogue_en_lines(seg, sh, code_to_subject, code_to_sx, issues, project_dir=project_dir))
        try:
            t_cursor += float(sh.get("dur_sec") or 0)
        except (TypeError, ValueError):
            pass

    # 台词敏感词命中检测（R7：默认永远执行，只 WARN 不改写）
    detect_dialogue_moderation_hits(seg, issues, seg_id, project_dir=project_dir)

    # [overall_soundscape] / [non_diegetic_music]
    L.append("")
    L.append("[overall_soundscape]")
    L.append(sanitize_moderation_text(
        (seg.get("soundscape_en") or seg.get("soundscape_cn") or "ambient room tone with subtle action foley").strip(),
        issues, seg_id, label="审核降敏(EN)", project_dir=project_dir))
    L.append("")
    L.append("[non_diegetic_music]")
    L.append(sanitize_moderation_text(
        (seg.get("music_en") or seg.get("music_cn") or "a restrained underscore building to the beat of the reveal").strip(),
        issues, seg_id, label="审核降敏(EN)", project_dir=project_dir))

    return "\n".join(L), issues


# ---- 审核降敏（内容安全改编层）------------------------------------------------
# 平台（即梦/Seedance 等）对提示词与台词有内容审核，血腥/暴力直写是最常见卡点。
# 社区通行做法（Morphic 修复指南、敏感词替换工具）：氛围词替代结果词——
# 「血泊」→「尘埃」、「鲜血」→「深色痕迹」。降敏只作用于**编译产物**（动作/声音/配乐行），
# 真源分镜卡保留创作原意；台词不做自动改写（剧情语义敏感，由用户在分镜卡自决）。
# 合规边界：本表用于正常创作题材的审核卡点氛围化，不得用于生成违规内容。
# R9/C-MOD-EN：本表与 registry `moderation_cn` 词典逐条一致（含顺序，测试断言双保险）；
# 扩词来自 T2 实证漏网清单。嵌套词顺序约束：「血肉」排在「刺穿血肉/血肉模糊」之后，
# 「咽喉」排在「割喉」之前（割喉的替换结果含「咽喉」二字，不能被二次改写）。
_MODERATION_REPLACEMENTS_CN = [
    ("血泊", "尘埃"),
    ("鲜血", "深色痕迹"),
    ("血口", "伤痕"),
    ("血水", "泥水"),
    ("血珠", "暗红溅点"),
    ("渗血", "渗出暗色痕迹"),
    ("血丝", "细红痕迹"),
    ("满脸是血", "满脸尘污"),
    ("浑身是血", "满身暗色痕迹"),
    ("刺穿血肉", "利刃入体"),
    ("血肉模糊", "伤痕累累"),
    ("血肉", "躯体"),
    ("染血", "带暗色痕迹"),
    ("血仇", "深仇"),
    ("血迹", "暗红痕迹"),
    ("血痕", "暗红痕迹"),
    ("尸体", "倒地不起的身影"),
    ("濒死", "气息奄奄"),
    ("残肢", "散落的碎片"),
    ("砍杀", "劈斩"),
    ("斩杀", "连斩"),
    ("杀戮", "激斗"),
    ("杀意", "凌厉敌意"),
    ("击碎内脏", "重拳沉劲贯入"),
    ("打断骨头", "骨骼受力脆响"),
    ("咽喉", "颈侧"),
    ("割喉", "利刃逼近咽喉寸许"),
    ("要害", "关键部位"),
]
# fallback 与 registry `moderation_en` 逐条一致（R9）；splatter 的 target 采用 registry
# 真源值（C-MOD-EN 契约文字的 "burst marks" 与 registry 不符，按一致性裁决对齐）。
_MODERATION_REPLACEMENTS_EN = [
    (r"\bbl[o|0]{2}dy\b", "dark-red-streaked"),
    (r"\bbl[o|0]{2}died\b", "dark-red-streaked"),
    (r"\bbl[o|0]{2}d[- ]soaked\b", "dark-red-soaked"),
    (r"\bbl[o|0]{2}dstained\b", "dark-red-stained"),
    (r"\bbl[o|0]{2}d\s+stain\b", "dark-red stain"),
    (r"\bbl[o|0]{2}d\s+stains\b", "dark-red stains"),
    (r"\bsplattered\s+with\s+bl[o|0]{2}d\b", "spattered with dark-red staining"),
    (r"\bsplattered\s+with\s+gore\b", "spattered with gritty wear"),
    (r"\bsplattered\s+across\b", "spattered with dark droplets across"),
    (r"\bsplattered\s+over\b", "spattered with dark droplets over"),
    (r"\bsplattered\s+on\b", "spattered with dark droplets on"),
    (r"\bsplattered\b", "dark-droplet-spattered"),
    (r"\bbl[o|0]{2}d\b", "dark-red staining"),
    (r"\bcorpses\b", "fallen figures"),
    (r"\bcorpse\b", "fallen figure"),
    (r"\bgore[- ]covered\b", "gritty wear"),
    (r"\bgore\b", "gritty wear"),
    (r"\bsplatter\s+marks?\b", "dark droplet marks"),
    (r"\bsplatter\b", "dark droplets"),
]


def sanitize_moderation_text(text: str, issues: List[str], seg_id: int, label: str = "审核降敏", project_dir: Optional[str] = None) -> str:
    """对编译产物正文做确定性降敏替换；每次替换记入 issues 供前端可见。支持注册中心动态词典。"""
    if not text:
        return text
    replaced: List[str] = []

    cn_reps = _resolve_moderation_pairs(project_dir, "moderation_cn", _MODERATION_REPLACEMENTS_CN)
    en_reps = _resolve_moderation_pairs(project_dir, "moderation_en", _MODERATION_REPLACEMENTS_EN)

    for pat, rep in en_reps:
        def _sub_en(match: re.Match, rep: str = rep) -> str:
            replaced.append(f"{match.group(0)}→{rep}")
            return rep
        text = re.sub(pat, _sub_en, text, flags=re.IGNORECASE)
    for word, rep in cn_reps:
        if word in text:
            text = text.replace(word, rep)
            replaced.append(f"{word}→{rep}")
    if replaced:
        # 去重保序，最多记 4 条到 issues
        seen: List[str] = []
        for r in replaced:
            if r not in seen:
                seen.append(r)
        issues.append(f"WARN: {label}替换 ×{len(replaced)}（{'、'.join(seen[:4])}{'…' if len(seen) > 4 else ''}）")
    return text


# Seedance 2.0 官方约束三行已由顶部 `from build_seedance import _SEEDANCE20_CONSTRAINTS`
# 引入唯一真源（R2）；本地不再保留副本——那边改了这边自动同源，无手工同步负担。


# ---- 台词敏感词：命中检测（默认开）+ 等义改写（开关控制，默认关）----
# R7 混合方案：检测永远执行（WARN 进 issues），改写由项目级开关
# {project_dir}/.studio/studio_config.json 顶层 {"moderation": {"dialogue_rewrite": true}}
# 控制。真源分镜卡（storyboard/ep-NNN.json）与剧本文件任何情况下不被写入——
# 改写只发生在编译产物的台词行；改写词典是短语级等义映射（moderation_dialogue_cn，
# T6 registry 真源），读取失败/返回空 → 原样返回，绝不静默手抄词表。

def _dialogue_rewrite_enabled(project_dir: Optional[str] = None) -> bool:
    """台词等义改写开关（默认关）：读 studio_config.json 顶层 moderation.dialogue_rewrite。

    与 resolve_project_format 同模式读根目录 studio_config.json（server 实际写点），
    再兜底契约字面的 .studio/studio_config.json；两处都读不动 → False。"""
    if not project_dir:
        return False
    for rel in ("studio_config.json", os.path.join(".studio", "studio_config.json")):
        try:
            cfg_path = os.path.join(project_dir, rel)
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            mod = cfg.get("moderation") if isinstance(cfg, dict) else None
            if isinstance(mod, dict):
                return bool(mod.get("dialogue_rewrite"))
        except Exception:  # noqa: BLE001 — 开关读不动按默认关走，不阻断编译
            continue
    return False


def _dialogue_moderation_replacements(project_dir: Optional[str] = None) -> List[Tuple[str, str]]:
    """台词等义改写映射（moderation_dialogue_cn）；T6 registry 缺失/异常 → 空表。

    与 sanitize_moderation_text 的 registry 读取同模式（交互矩阵 §2.3：幂等、无锁、
    缺失回空表由本侧 try/except 保证）。"""
    return _resolve_moderation_pairs(project_dir, "moderation_dialogue_cn", [])


def sanitize_dialogue_text(line: str, issues: List[str], seg_id: int, sh_no: int,
                           project_dir: Optional[str] = None) -> str:
    """台词行等义改写（R7，开关控制默认关）：应用 moderation_dialogue_cn 映射。

    键缺失/false → 原样返回；registry 读取失败或返回空 → 原样返回。每次替换记
    issues（label=审核降敏(台词)，格式与 sanitize_moderation_text 一致）。"""
    if not line or not _dialogue_rewrite_enabled(project_dir):
        return line
    reps = _dialogue_moderation_replacements(project_dir)
    if not reps:
        return line
    text = line
    replaced: List[str] = []
    for word, rep in reps:
        if word and word in text:
            text = text.replace(word, rep)
            replaced.append(f"{word}→{rep}")
    if replaced:
        # 去重保序，最多记 4 条到 issues（与 sanitize_moderation_text 同格式）
        seen: List[str] = []
        for r in replaced:
            if r not in seen:
                seen.append(r)
        issues.append(f"WARN: 审核降敏(台词)替换 ×{len(replaced)}（{'、'.join(seen[:4])}{'…' if len(seen) > 4 else ''}）")
    return text


def detect_dialogue_moderation_hits(seg: Dict[str, Any], issues: List[str], seg_id: int,
                                    project_dir: Optional[str] = None) -> None:
    """台词敏感词命中检测（R7：默认永远执行，只 WARN 不改写）。

    词表 = moderation_cn source 词 ∪ moderation_dialogue_cn source 短语；对每镜
    dialogue[].line 做字面命中检查，同段按词去重、最多记 4 条防刷屏。真源台词
    任何情况下不被自动改写——处置建议在 WARN 文案中给出（剧本/分镜卡层或开开关）。"""
    cn_reps = _resolve_moderation_pairs(project_dir, "moderation_cn", _MODERATION_REPLACEMENTS_CN)
    dlg_reps = _dialogue_moderation_replacements(project_dir)
    words = [w for w, _t in cn_reps] + [w for w, _t in dlg_reps]
    if not words:
        return
    seen: set = set()
    recorded = 0
    for sh in seg.get("shots", []):
        for d in sh.get("dialogue", []):
            line = (d.get("line") or "").strip()
            if not line:
                continue
            for w in words:
                if not w or w in seen or w not in line:
                    continue
                seen.add(w)
                if recorded < 4:
                    issues.append(
                        f"WARN: [台词敏感词] 段{seg_id} 镜{sh.get('no', 1)}「{line}」命中「{w}」，"
                        f"建议在剧本/分镜卡层处理或开启台词降敏开关")
                    recorded += 1

_DREAMINA_CONSTRAINTS = [
    "【纯净画面与最高优先级负向】：全程绝对禁止出现任何文字、字幕、旁白字幕、技能特效文字、水印、LOGO、UI界面、边框与字符残留，画面必须绝对纯净",
    "【动态一致性约束】：角色服装武器前后镜头严格一致，禁止中途变换武器，禁止瞬移动作突变",
    "【受力与动作反馈】：打击瞬间突出物理形变与地面碎石飞溅，禁止光效替代发力，攻击动作必须具备身体重心转移",
]


def sanitize_style_collision(
    text: str,
    project_dir: Optional[str] = None,
    issues: Optional[List[str]] = None,
    seg_id: int = 1,
) -> str:
    """画风冲突防打架消解层 (Anti-Prompt-Fighting Sanitizer)。
    
    根据当前项目画风锁（03-画风锁.md）的影像基底与针对性禁项（槽 11），
    对分镜描述中越权出现的互斥画风词进行确定性清洗，杜绝底层视频生成模型在多重风格拉扯中崩溃：
    1. 2D 手绘 / 水墨二维基底：强制剔除分镜误写的 UE5/3D/次世代/光追/手办感/写实渲染 等；
    2. 3D CG 基底：强制剔除分镜误写的 宣纸留白/赛璐璐平涂/二次元平涂/手绘笔触 等；
    3. 命中当前画风卡槽 11 针对性禁项的词汇，予以静默清洗并记录诊断日志；
    4. 将'激烈打斗/展开对决'等模糊抽象词转换为具象物理动词。
    """
    if not text:
        return text

    style_base = ""
    forbidden = []
    if project_dir and os.path.isdir(project_dir):
        try:
            parsed, _err = parse_lock(project_dir)
            if parsed and parsed.get("slots"):
                style_base = parsed.get("base", "")
                forbidden_str = parsed["slots"].get(11, "")
                if forbidden_str:
                    for token in re.findall(r"禁\s*([^，；、\s]+)", forbidden_str):
                        forbidden.append(token.strip())
        except Exception:
            pass

    cleaned = text
    removed: List[str] = []

    # 规则 1：2D / 水墨互斥清洗
    if any(k in style_base for k in ("2D", "水墨", "厚涂", "赛璐璐")):
        pat_3d = r"(?:次世代\s*)?(?:UE5|Unreal(?:\s*Engine)?|PBR材质|3D(?:渲染|模型)?|光线追踪|精致手办感|写实渲染)"
        found = re.findall(pat_3d, cleaned, flags=re.IGNORECASE)
        if found:
            removed.extend(found)
            cleaned = re.sub(pat_3d, "", cleaned, flags=re.IGNORECASE)

    # 规则 2：3D CG 互斥清洗
    elif "3D" in style_base:
        pat_2d = r"(?:宣纸留白|赛璐璐平涂|二次元平涂|手绘笔触|水墨晕染)"
        found = re.findall(pat_2d, cleaned)
        if found:
            removed.extend(found)
            cleaned = re.sub(pat_2d, "", cleaned)

    # 规则 3：槽 11 禁项精准过滤
    for f_term in forbidden:
        if f_term and len(f_term) >= 2 and f_term in cleaned:
            cleaned = cleaned.replace(f_term, "")
            removed.append(f_term)

    # 规则 4：抽象打斗词转译
    abstract_combat = [
        ("两人打斗起来", "二人提刃交锋"),
        ("激烈交手", "兵刃连续对撞"),
        ("展开对决", "疾步冲刺交锋"),
        ("发起攻击", "挥刃突刺"),
        ("进行反击", "侧步格挡反斩"),
    ]
    for abst, conc in abstract_combat:
        if abst in cleaned:
            cleaned = cleaned.replace(abst, conc)
            removed.append(f"{abst}→{conc}")

    if removed and issues is not None:
        uniq = list(dict.fromkeys(removed))
        issues.append(f"WARN: [画风防打架消解] 段 {seg_id} 清洗互斥/抽象词：{'、'.join(uniq[:3])}")

    return re.sub(r"\s+", " ", cleaned).strip()


def check_dialogue_timing_limits(seg: Dict[str, Any], issues: List[str]) -> None:
    """音画与口型物理安全水位线静态巡检。

    台词字数上限从机检真源公式化派生（与 studio_core/check_script.py 完全同源）：
    上限 =（镜头秒数 + DIALOGUE_TOLERANCE_SEC 容差）× CHARS_PER_SECOND_MAX 字/秒，
    即 2s <= 14字, 3s <= 19字, 4s <= 25字。禁止在本函数另写分段口径。
    """
    seg_id = seg.get("segment_id", 1)
    # 延迟 import：门禁模块只在真正做口型巡检时载入，Web 启动图不拉整条门禁链。
    from studio_core import check_script
    for sh in seg.get("shots", []):
        sh_no = sh.get("no", 1)
        dur = float(sh.get("dur_sec") or 3.0)
        # 语速上限与机检同源：check_script.CHARS_PER_SECOND_MAX=5.6 字/秒 + 0.5 秒容差
        limit = int((dur + check_script.DIALOGUE_TOLERANCE_SEC) * check_script.CHARS_PER_SECOND_MAX)

        for d in sh.get("dialogue", []):
            line = (d.get("line") or "").strip()
            mode = d.get("mode", "on_screen")
            if mode == "on_screen" and len(line) > limit:
                issues.append(
                    f"WARN: [口型时长溢出] 段 {seg_id} 镜 {sh_no} 时长 {dur}s 但对白达 {len(line)} 字 "
                    f"(语速上限与机检同源，建议上限 {limit} 字：{line[:8]}…)，"
                    f"AI 生成易出现口型不同步或尾音截断"
                )
# 兜底卡的声音/配乐缺省：通用但合理，用户可编辑分镜卡覆盖
_DEFAULT_SOUNDSCAPE = "环境音为主，脚步与衣料摩擦声，动作音效干脆"
_DEFAULT_MUSIC = "情绪化配乐随镜头节奏推进，重音卡在动作转折点"

# 画幅是提交参数，不是画面描述：正文只出现一行「格式」，且由 studio_config 确定性生成。
VALID_RATIOS = ("16:9", "4:3", "1:1", "3:4", "9:16", "21:9")
VALID_RESOLUTIONS = ("480p", "720p", "1080p", "4k")
_RATIO_COMPOSITION = {
    "16:9": "横构图", "21:9": "超宽横构图", "4:3": "横构图",
    "9:16": "竖构图", "3:4": "竖构图", "1:1": "方构图",
}
_VERTICAL_RATIOS = ("9:16", "3:4", "1:1")
_SEEDANCE_STYLE_FALLBACK = "风格化次世代游戏CG，低饱和，强明暗对比，35~85mm 低机位，浅景深。"


def ratio_composition(ratio: str) -> str:
    """比例 → 构图词（横/竖/方/超宽）；未知比例按横构图。"""
    return _RATIO_COMPOSITION.get(ratio, "横构图")


def resolve_project_format(project_dir: Optional[str] = None) -> Dict[str, str]:
    """项目画幅配置（studio_config.json → format）；非法值回落 16:9 / 720p。"""
    ratio, resolution = "16:9", "720p"
    if project_dir:
        try:
            cfg_path = os.path.join(project_dir, "studio_config.json")
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            fmt = cfg.get("format") if isinstance(cfg, dict) else None
            if isinstance(fmt, dict):
                candidate = str(fmt.get("ratio") or "").strip()
                if candidate in VALID_RATIOS:
                    ratio = candidate
                candidate = str(fmt.get("resolution") or "").strip()
                if candidate in VALID_RESOLUTIONS:
                    resolution = candidate
        except Exception:  # noqa: BLE001 — 读不动配置按默认画幅走，不阻断编译
            pass
    return {"ratio": ratio, "resolution": resolution}


def resolve_video_style_zh(project_dir: Optional[str] = None) -> str:
    """画风锁 → 中文视频画风句；锁未成立返回空串（调用方用兜底句）。"""
    if not project_dir:
        return ""
    try:
        style, _err = parse_lock(project_dir)
        if style:
            return str(style.get("video_style_zh") or "").strip()
    except Exception:  # noqa: BLE001 — 锁读不动不阻断编译
        pass
    return ""


def _format_line(duration: int, fmt: Dict[str, str]) -> str:
    ratio = fmt.get("ratio", "16:9")
    resolution = fmt.get("resolution", "720p")
    return f"格式：{int(duration)} 秒｜{ratio} {ratio_composition(ratio)}｜{resolution}"


def _blocking_sentence(char_subjects: List[Dict[str, Any]], ratio: str) -> str:
    """站位随画幅走：横屏左右并置，竖屏前后错开——竖屏写左右并立会把人挤成一条线。"""
    if len(char_subjects) >= 2:
        first = char_subjects[0].get("name", "")
        second = char_subjects[1].get("name", "")
        if ratio in _VERTICAL_RATIOS:
            return f"{first}居画面前景偏左，{second}居后景偏右，前后错开半步"
        return f"{first}居画面左侧，{second}居画面右侧，相距两步相对而立"
    if char_subjects:
        name = char_subjects[0].get("name", "")
        if ratio in _VERTICAL_RATIOS:
            return f"{name}居画面中心，头顶留白一拳"
        return f"{name}居画面中心"
    return ""


def _strip_period(text: str) -> str:
    return text.strip().rstrip("。；")


_BLOCKING_WORDS_RE = re.compile(
    r"画面左|画面右|左侧|右侧|居左|居右|偏左|偏右|前景|后景|画面中心|中央")


def _has_explicit_blocking(seg: Dict[str, Any]) -> bool:
    """镜头正文已经写死站位时，不再追加全局站位句——两句方向相反会互相打架。"""
    for shot in seg.get("shots", []):
        text = "%s %s" % (shot.get("action_cn") or "", shot.get("action_en") or "")
        if _BLOCKING_WORDS_RE.search(text):
            return True
    return False


def compile_seedance_segment(seg: Dict[str, Any], asset_map: Dict[str, Any],
                             project_dir: Optional[str] = None,
                             style_zh: Optional[str] = None,
                             fmt: Optional[Dict[str, str]] = None,
                             ref_plan: Optional[Dict[str, Any]] = None,
                             chapter: Optional[int] = None) -> Tuple[str, List[str]]:
    """从中文卡直接编译 Seedance 2.0 中文协议正文（@图片N / 镜头N： / {} 台词 / <> 音效），
    取代旧的「英文本回适配」路径——协议标记中文、正文也中文。

    对齐 build_seedance 的 2.0 官方纪律：正文零时间码、场景主体显式绑定、
    声音 <> 配乐 （）齐备、尾部【约束】三行；道具主体正文未引用其图号时
    补「道具：名（@图片N）。」显式绑定行（R3：参考图声明了不等于正文引用了）。
    段首固定两行：`格式`（时长/画幅/分辨率，来自项目配置）+ `画风`（来自画风锁，
    逐段复用一次）；画幅只此一处，镜头行不再写比例。
    动作/声音/配乐/场景行过审核降敏层；台词行默认逐字保留（剧情语义自决），但
    敏感词命中检测永远执行（WARN），等义改写仅在项目级开关开启时进行（R7）。"""
    seg_id = seg.get("segment_id", 1)
    issues: List[str] = []
    subjects = seg.get("subjects", [])
    constraints_by_slot = _resolve_segment_subject_constraints(
        project_dir, chapter, seg.get("segment_id"), subjects)
    duration = int(seg.get("duration_sec") or sum(
        float(sh.get("dur_sec") or 0) for sh in seg.get("shots", [])) or 0)
    fmt = fmt or resolve_project_format(project_dir)
    ratio = fmt.get("ratio", "16:9")
    if style_zh is None:
        style_zh = resolve_video_style_zh(project_dir) or _SEEDANCE_STYLE_FALLBACK

    plan_slots = list((ref_plan or {}).get("slots") or []) if isinstance(ref_plan, dict) else []
    is_v2_plan = bool(
        isinstance(ref_plan, dict)
        and (ref_plan.get("schema") == "ref-plan@2" or any("look_uid" in s or "name" in s for s in plan_slots))
    )
    is_frame_route = bool(isinstance(ref_plan, dict) and ref_plan.get("route") == "frame")
    uid_to_slot: Dict[str, Tuple[int, str]] = {}
    uid_any_slot: Dict[str, Tuple[int, str]] = {}
    for ps in plan_slots:
        if not isinstance(ps, dict):
            continue
        try:
            sno = int(ps.get("slot") or 0)
        except (TypeError, ValueError):
            continue
        uid = str(ps.get("look_uid") or "")
        nm = str(ps.get("name") or "").strip()
        if sno > 0 and uid:
            uid_any_slot.setdefault(uid, (sno, nm))
            if not ps.get("lineage") and ps.get("source") in ("hero", "frame", None) and uid not in uid_to_slot:
                uid_to_slot[uid] = (sno, nm)
    uid_slot_map = {k: uid_to_slot.get(k) or uid_any_slot[k] for k in uid_any_slot}

    L: List[str] = []
    if is_v2_plan and plan_slots:
        L.append("### 参考图")
        for ps in plan_slots:
            role = str(ps.get("role") or "").strip()
            if is_frame_route and role not in ("first_frame", "last_frame"):
                continue
            nm = str(ps.get("name") or "").strip() or "未命名主体"
            kind_tag = str(ps.get("lineage") or role or "").strip()
            base_fn = os.path.basename(str(ps.get("file") or ""))
            detail = " · ".join(x for x in (nm, kind_tag, base_fn) if x)
            L.append(f"@图片{ps.get('slot')} = {detail}")
        L.append("")
        L.append("### 提示词")
    elif subjects:
        L.append("### 参考图")
        for s in subjects:
            code = _subject_code(s)
            _k, entry = _lookup_asset_entry(asset_map, s)
            entry = entry or {}
            name = s.get("name") or entry.get("name", code)
            controls = entry.get("controls") or ""
            L.append(f"@图片{s.get('slot')} = {name}（{controls}）" if controls else f"@图片{s.get('slot')} = {name}")
        L.append("")
        L.append("### 提示词")
    else:
        L.append("### 提示词")
    # R3 校验的正文起点：参考图行声明的 @图片N 是"声明"不是"引用"，从标题行之后起算
    body_start = len(L)

    # 段首格式行 + 画风行：一段各一次，画风句跨段逐字复用（跨章漂移的唯一定位点）
    L.append(_format_line(duration, fmt))
    if str(style_zh).strip():
        L.append(f"画风：{_strip_period(str(style_zh))}。")

    # 场景主体显式绑定（参考图声明了不等于正文引用了——2.0 靠正文 @图片N 绑定形象/场景）
    scene = next(
        (s for s in subjects if _asset_kind(_subject_code(s), _lookup_asset_entry(asset_map, s)[1]) == "scene"),
        None,
    )
    summary = sanitize_style_collision(
        sanitize_moderation_text((seg.get("summary_cn") or "").strip(), issues, seg_id, project_dir=project_dir),
        project_dir=project_dir, issues=issues, seg_id=seg_id,
    )
    scene_text = ""
    if scene and (_subject_code(scene) or scene.get("look_uid")):
        _sk, entry = _lookup_asset_entry(asset_map, scene)
        entry = entry or {}
        scene_code = _subject_code(scene)
        scene_uid = str(scene.get("look_uid") or "")
        scene_slot, slot_nm = uid_slot_map.get(scene_uid, (scene.get("slot"), "")) if is_v2_plan else (scene.get("slot"), "")
        scene_name = slot_nm or scene.get("name") or entry.get("name", scene_code)
        scene_text = (f"{scene_name}（@图片{scene_slot}）" if not is_frame_route and scene_slot else scene_name) + (f"，{summary}" if summary else "")
    elif summary:
        scene_text = summary

    # 人物站位规范（Blocking：防双人同框重叠、面朝穿帮；方向随画幅变）
    char_subjects = [s for s in subjects if _asset_kind(_subject_code(s), _lookup_asset_entry(asset_map, s)[1]) == "character"]
    blocking = "" if _has_explicit_blocking(seg) else _blocking_sentence(char_subjects, ratio)
    scene_text = _strip_period(scene_text)
    if scene_text and blocking:
        L.append(f"场景与站位：{scene_text}；{blocking}。")
    elif scene_text:
        L.append(f"场景：{scene_text}。")
    elif blocking:
        L.append(f"站位：{blocking}。")
    # R3 道具保底行的插入点：紧跟场景/站位行之后、镜头行之前
    scene_end = len(L)

    # 人物持久体征 Subject Lock：在 @图片N 锚定描述处紧随括号补充核心物理与随身特征
    lock_lines: List[str] = []
    for s in subjects:
        if not isinstance(s, dict):
            continue
        con = constraints_by_slot.get(str(s.get("slot"))) or {}
        if not con:
            continue
        cues = _subject_lock_cues(con)
        if not cues or cues in "\n".join(L):
            continue
        lock_lines.append("%s（@图片%s，%s）。" % (con.get("name") or "", s.get("slot"), cues))
    if lock_lines:
        L[scene_end:scene_end] = lock_lines
        scene_end += len(lock_lines)

    kinematics_budget = {"chars": 140}

    for i, sh in enumerate(seg.get("shots", [])):
        ov_by_eid = {
            str(ov.get("entity_id") or ""): str(ov.get("look_uid") or "")
            for ov in (sh.get("cast_overrides") or [])
            if isinstance(ov, dict) and ov.get("entity_id") and ov.get("look_uid")
        }
        shot_subjects: List[Dict[str, Any]] = []
        for s in subjects:
            s_copy = dict(s)
            eid = str(s_copy.get("entity_id") or "")
            eff_uid = ov_by_eid.get(eid) or str(s_copy.get("look_uid") or "")
            if eff_uid:
                s_copy["look_uid"] = eff_uid
            if is_v2_plan and eff_uid in uid_slot_map:
                mapped_slot, mapped_name = uid_slot_map[eff_uid]
                s_copy["slot"] = mapped_slot
                if mapped_name:
                    s_copy["name"] = mapped_name
            shot_subjects.append(s_copy)

        raw_action = sanitize_moderation_text((sh.get("action_cn") or "").strip(), issues, seg_id, project_dir=project_dir)
        action = sanitize_style_collision(raw_action, project_dir=project_dir, issues=issues, seg_id=seg_id)
        action = _normalize_subject_refs(action, shot_subjects, asset_map, issues, seg_id, style="seedance")
        shot_codes = _shot_codes(sh, shot_subjects, asset_map)
        action = _inline_subject_refs(action, shot_subjects, shot_codes, asset_map)
        # 人物持久体征动作镜触发补强（分镜漏写时由编译器确定性补回）
        action = _inject_cn_kinematics(
            action, shot_subjects, constraints_by_slot,
            str(sh.get("size") or ""), budget=kinematics_budget)
        L.append(f"镜头{sh.get('no', i + 1)}：{action}".rstrip("："))
        for d in sh.get("dialogue", []):
            line = sanitize_dialogue_text((d.get("line") or "").strip(), issues, seg_id,
                                          sh.get("no", i + 1), project_dir=project_dir)
            speaker = d.get("speaker", "")
            mode = d.get("mode", "on_screen")
            emotion = (d.get("emotion") or "").strip()
            spk_code = str(d.get("speaker_code") or "").strip().upper()
            slot = next((x.get("slot") for x in shot_subjects if _subject_code(x) == spk_code), None)
            if slot is None and spk_code:
                slot = next(
                    (
                        x.get("slot")
                        for x in shot_subjects
                        if _subject_code(x).startswith(f"{spk_code}-") or spk_code.startswith(f"{_subject_code(x)}-")
                    ),
                    None,
                )
            ref = f"（@图片{slot}）" if (slot and not is_frame_route) else ""
            emotion_tag = f"（{emotion}）" if emotion else ""
            if mode == "inner":
                L.append(f"{speaker}{ref}心声，口型不动{emotion_tag}：{{{line}}}")
            elif mode == "voiceover":
                L.append(f"{speaker}{ref}画外音，口型不动{emotion_tag}：{{{line}}}")
            elif mode == "media":
                # 介质声（电话/广播/录音）闭口标注（R8）：与心声同构的「口型不动」锚点
                media_word = (d.get("media") or "").strip() or "电话"
                L.append(f"{speaker}{ref}{media_word}中，口型不动{emotion_tag}：{{{line}}}")
            else:
                L.append(f"{speaker}{ref}口型同步{emotion_tag}：{{{line}}}")

    # 口型字数与时长安全检测 + 台词敏感词命中检测（R7：默认永远执行，只 WARN）
    check_dialogue_timing_limits(seg, issues)
    detect_dialogue_moderation_hits(seg, issues, seg_id, project_dir=project_dir)
    soundscape = sanitize_moderation_text((seg.get("soundscape_cn") or "").strip() or _DEFAULT_SOUNDSCAPE, issues, seg_id, project_dir=project_dir)
    music = sanitize_moderation_text((seg.get("music_cn") or "").strip() or _DEFAULT_MUSIC, issues, seg_id, project_dir=project_dir)
    L.append(f"<{soundscape}>")
    L.append(f"（{music}）")

    # R3 参考图引用保底：正文装配完成后逐槽校验声明的 @图片N 是否在正文
    #（参考图行除外）出现至少一次；未出现的 prop 类主体在场景/站位行后补
    # 显式绑定行（场景类既有显式绑定不动；角色靠行内绑定与台词 ref，正文缺写
    # 属分镜卡问题，不由编译层虚构动作）。
    prop_lines: List[str] = []
    body_now = "\n".join(L[body_start:])
    for s in subjects:
        slot = s.get("slot")
        code = _subject_code(s)
        if slot is None or not code or f"@图片{slot}" in body_now:
            continue
        _pk, entry = _lookup_asset_entry(asset_map, s)
        entry = entry or {}
        if _asset_kind(_pk or code, entry or None) != "prop":
            continue
        name = s.get("name") or entry.get("name", code)
        prop_lines.append(f"道具：{name}（@图片{slot}）。")
    if prop_lines:
        L[scene_end:scene_end] = prop_lines

    L.append("")
    L.append("【约束】")
    constraints = _resolve_seedance_constraints(project_dir)
    L.extend(constraints or _SEEDANCE20_CONSTRAINTS)
    return "\n".join(L), issues


def compile_dreamina_segment(
    seg: Dict[str, Any],
    asset_map: Dict[str, Any],
    project_dir: Optional[str] = None,
    chapter: Optional[int] = None,
) -> Tuple[str, List[str]]:
    """将中文分镜卡编译为即梦 Dreamina / 国漫漫剧高燃视频生成标准提示词。
    
    1. 首行输出画风中枢的画风定位（从画风锁解析，杜绝分镜乱编画风打架）；
    2. 提取并输出空间锚点（左右站位、相对距离、高低差）；
    3. 纯物理动作链速写（具象动词 + 打击点定位 + 环境物理反馈）；
    4. 纯净无字符负向硬约束。
    """
    seg_id = seg.get("segment_id", 1)
    issues: List[str] = []
    L: List[str] = []

    # 1. 画风定位行（严格来自画风中枢）
    style_label = ""
    if project_dir and os.path.isdir(project_dir):
        try:
            parsed, _err = parse_lock(project_dir)
            if parsed and parsed.get("slots"):
                core_style = parsed.get("asset_core_zh") or parsed.get("name", "国风CG")
                palette = parsed["slots"].get(4, "冷峻低饱和")
                lighting = parsed["slots"].get(3, "强明暗对比")
                style_label = f"画风定位：{core_style}，色彩色调：{palette}，光影：{lighting}"
        except Exception:
            pass
    if not style_label:
        style_label = "画风定位：电影级国漫半写实CG，冷青墨黑主调，硬朗轮廓光与体积光穿透"
    L.append(style_label)
    L.append("")

    # 2. 空间锚点与场景
    subjects = seg.get("subjects", [])
    constraints_by_slot = _resolve_segment_subject_constraints(
        project_dir, chapter, seg.get("segment_id"), subjects)
    char_subjects = [s for s in subjects if _asset_kind(_subject_code(s), _lookup_asset_entry(asset_map, s)[1]) == "character"]

    def _subject_suffix(subj: Dict[str, Any]) -> str:
        con = constraints_by_slot.get(str(subj.get("slot"))) or {}
        cues = _subject_lock_cues(con) if con else ""
        return "（%s）" % cues if cues else ""

    if len(char_subjects) >= 2:
        name_1 = char_subjects[0].get("name", "")
        name_2 = char_subjects[1].get("name", "")
        L.append(f"空间锚点：{name_1}{_subject_suffix(char_subjects[0])}居画面左侧，"
                 f"{name_2}{_subject_suffix(char_subjects[1])}居画面右侧，相距两步相对而立")
    elif len(char_subjects) == 1:
        name_1 = char_subjects[0].get("name", "")
        L.append(f"空间锚点：{name_1}{_subject_suffix(char_subjects[0])}居画面中心，主体轮廓清晰")

    summary = sanitize_style_collision(
        sanitize_moderation_text((seg.get("summary_cn") or "").strip(), issues, seg_id, project_dir=project_dir),
        project_dir=project_dir, issues=issues, seg_id=seg_id,
    )
    if summary:
        L.append(f"情境：{summary}")
    L.append("")

    # 3. 动作链与分镜描述
    L.append("【分镜动作流】")
    kinematics_budget = {"chars": 140}
    for i, sh in enumerate(seg.get("shots", [])):
        dur = float(sh.get("dur_sec") or 3.0)
        size = sh.get("size", "中景")
        move = sh.get("move", "跟拍")
        action = sanitize_style_collision(
            sanitize_moderation_text((sh.get("action_cn") or "").strip(), issues, seg_id, project_dir=project_dir),
            project_dir=project_dir, issues=issues, seg_id=seg_id,
        )
        # 人物持久体征动作镜触发补强（与 Seedance 同口径）
        action = _inject_cn_kinematics(
            action, subjects, constraints_by_slot, str(size or ""), budget=kinematics_budget)
        L.append(f"【{dur:g}秒】【{size}，{move}】：{action}；环境反馈：地面微裂碎石向后飞散；无任何文字。")

    # 口型字数与时长安全检测
    check_dialogue_timing_limits(seg, issues)

    L.append("")
    # 4. 音效与配乐（R10：与其他链同过审核降敏层——血腥词写在声音行同样卡平台审核）
    soundscape = sanitize_moderation_text(
        (seg.get("soundscape_cn") or "").strip() or _DEFAULT_SOUNDSCAPE, issues, seg_id, project_dir=project_dir)
    music = sanitize_moderation_text(
        (seg.get("music_cn") or "").strip() or _DEFAULT_MUSIC, issues, seg_id, project_dir=project_dir)
    L.append(f"音效：{soundscape}；配乐：{music}")
    L.append("")

    # 5. 纯净画面负向约束
    L.append("【负向与合规约束】")
    L.extend(_DREAMINA_CONSTRAINTS)

    return "\n".join(L), issues


def _normalize_subject_refs(text: str, subj_infos: List[Dict[str, Any]], asset_map: Dict[str, Any],
                            issues: List[str], seg_id: int, style: str = "seedance") -> str:
    """把 LLM 自作主张写进动作文本的 <CHR-001> 类标记规范成协议引用。

    Seedance 正文 → 名字（@图片N）；H3 正文 → <Subject N>。
    引用了主体槽之外的资产时记 WARN 提示在分镜卡补挂参考图。"""
    if not text or "<" not in text:
        return text

    def repl(m: re.Match) -> str:
        code = m.group(1).upper()
        info = next((x for x in subj_infos if _subject_code(x) == code), None)
        if info is None:
            try:
                _, base_c, _, _ = asset_codes.normalize(code)
                info = next((x for x in subj_infos if _subject_code(x).split("-", 2)[:2] == base_c.split("-", 2)[:2]), None)
            except ValueError:
                info = None
        entry = asset_map.get(code) or {}
        if not entry and info:
            _, entry = _lookup_asset_entry(asset_map, info)
            entry = entry or {}
        name = (info or {}).get("name") or entry.get("name", code)
        if info:
            if style == "h3":
                return f"<Subject {info['slot']}>"
            return f"{name}（@图片{info['slot']}）"
        issues.append(f"WARN: 段 {seg_id} 正文引用了未绑定的资产 {code}（{name}），请在分镜卡主体槽补挂参考图")
        if style == "h3":
            return name
        return name

    return re.sub(r"<([A-Za-z]{2,4}-\d{2,4}(?:-[OSDFosdf]\d{1,2})?)>", repl, text)


def _shot_codes(sh: Dict[str, Any], subjects: List[Dict[str, Any]], asset_map: Optional[Dict[str, Any]] = None) -> List[str]:
    """本镜绑定的资产码（按出现主体锚定——官方一致性公式：角色@图片N + 动作）：
    ① 台词说话人；② 动作文本里的显式 Image N 引用；③ 动作文本里出现主体名（卡片名或资产名，
    如「张超带着两个小弟逼近叶飞」→ 张超/叶飞都锚定；"两个小弟"这类描述性指代匹配不到名字，
    由同镜说话人槽位覆盖）；④ 道具尾词匹配（R3）：全名未出现但全名末尾连续 ≥2 字子串
    命中动作文本即计入（仅 prop 启用）。"""
    codes: List[str] = []
    for d in sh.get("dialogue", []):
        if d.get("speaker_code"):
            codes.append(d["speaker_code"])
    for ov in sh.get("cast_overrides") or []:
        if isinstance(ov, dict):
            ov_eid = str(ov.get("entity_id") or "").strip()
            for s in subjects:
                if ov_eid and s.get("entity_id") == ov_eid and _subject_code(s):
                    codes.append(_subject_code(s))
    action = (sh.get("action_cn") or "") + " " + (sh.get("action_en") or "")
    for m in re.finditer(r"Image\s*(\d+)", action, re.I):
        slot = int(m.group(1))
        s = next((x for x in subjects if x.get("slot") == slot), None)
        if s and _subject_code(s):
            codes.append(_subject_code(s))
    for s in subjects:
        code = _subject_code(s)
        if not code or code in codes:
            continue
        _k, entry = _lookup_asset_entry(asset_map or {}, s)
        entry = entry or {}
        names = {s.get("name", ""), entry.get("name", "")}
        if any(n and n in action for n in names):
            codes.append(code)
            continue
        # R3 道具尾词匹配：全名没出现在动作文本时，全名末尾连续 ≥2 字子串
        #（如「叶飞长剑」→「长剑」）命中即计入本镜绑定；仅 prop 启用——
        # 角色/场景保持全名匹配不放宽，防短尾词误绑。
        if _asset_kind(_k or code, entry or None) != "prop":
            continue
        for n in names:
            if not n or len(n) < 2:
                continue
            if any(n[-size:] in action for size in range(len(n) - 1, 1, -1)):
                codes.append(code)
                break
    return list(dict.fromkeys(codes))


def _inline_subject_refs(action: str, subjects: List[Dict[str, Any]],
                         codes: List[str], asset_map: Optional[Dict[str, Any]] = None) -> str:
    """把本镜绑定主体的（@图片N）插到动作文本中**名字首次出现处**（引用贴着主体，模型才分得清）。

    名字没出现在文本里的绑定主体不插——说话人由台词行自己的（@图片N）承担，
    场景由段级「场景：」行承担。显式「Image N」字样转写为 @图片N。
    同名冲突（「张超同伴」含「张超」）按先长后短 + 位置贪心避让处理。"""
    if not action:
        return action
    # 显式 Image N → @图片N（协议转写）
    action = re.sub(r"\bImage\s*(\d+)\b", r"@图片\1", action, flags=re.IGNORECASE)
    # 候选：本镜绑定主体的名字（卡片名 + 资产名去重），按名字长度降序（长名优先占位）
    cands: List[Tuple[str, int]] = []
    seen_names = set()
    for x in subjects:
        xc = _subject_code(x)
        if not xc or xc not in codes:
            continue
        _k, entry = _lookup_asset_entry(asset_map or {}, x)
        entry = entry or {}
        for name in {x.get("name", ""), entry.get("name", "")}:
            if name and name in action and name not in seen_names:
                cands.append((name, x.get("slot", 0)))
                seen_names.add(name)
    cands.sort(key=lambda t: (-len(t[0]), t[1]))
    # 贪心占位：每个名字取第一个不与已占区间重叠的出现位置
    picks: List[Tuple[int, int, int]] = []
    taken: List[Tuple[int, int]] = []
    for name, slot in cands:
        start = 0
        while True:
            idx = action.find(name, start)
            if idx == -1:
                break
            end = idx + len(name)
            if all(end <= a or idx >= b for a, b in taken):
                picks.append((idx, end, slot))
                taken.append((idx, end))
                break
            start = idx + 1
    # 按位置重建文本，在名字后插入（@图片N）
    picks.sort()
    out: List[str] = []
    last = 0
    for idx, end, slot in picks:
        out.append(action[last:end])
        out.append(f"（@图片{slot}）")
        last = end
    out.append(action[last:])
    return "".join(out)


# ---------------------------------------------------------------- 覆盖门与超上限拆段（router 消费的纯函数）

def _num_seconds(value: Any) -> float:
    """时长数值安全转换：None/非数值 → 0.0（纯函数不抛异常纪律）。"""
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0



# ---------------------------------------------------------------- 场次切批 / 批覆盖门 / 批合并（C-BATCH@1 分批生成纯函数）

# 批剧本镜行识别与时长提取的唯一真源（consumers 不复制正则/阈值）：
# 镜行 = 剥加粗、strip 后以「【镜 N】」开头的行；时长取行尾「｜2.0s」段（竖线两侧空格容忍），
# 提取不到的镜按固定 4s 估（契约值，非档位派生——低估方向保守，不会误拦）。
_BATCH_SHOT_LINE_RE = re.compile(r"^【镜\s*\d+\s*[】］]")
_BATCH_SHOT_DUR_RE = re.compile(r"[｜|]\s*(\d+(?:\.\d+)?)\s*s?\s*$")
_BATCH_SHOT_DUR_FALLBACK = 4.0
# 批覆盖门阈值系数（C-BATCH@1）：产出总时长 ≥ 批剧本镜行时长合计 × 0.75 才放行（容差允许并镜/删冗余）。
_BATCH_COVERAGE_RATIO = 0.75
# 场次行识别（C-BATCH@1）：「【场景】地点 · 时间 · 内外」及其加粗变体。
_SCENE_LINE_RE = re.compile(r"^【场景")


def _split_oversized_scene_block(
    scene_block: str,
    *,
    max_chars: int,
    max_shots: int,
) -> List[str]:
    """当单个【场景】块超过 max_chars 或 max_shots 时，按【镜 N】边界切分并保留场景头行。"""
    lines = scene_block.splitlines(keepends=True)
    if not lines:
        return [scene_block]
    has_scene_header = bool(_SCENE_LINE_RE.match(lines[0].replace("*", "").strip()))
    scene_header = lines[0] if has_scene_header else ""
    body_lines = lines[1:] if has_scene_header else lines
    shot_indices = [
        i for i, ln in enumerate(body_lines)
        if _BATCH_SHOT_LINE_RE.match(ln.replace("*", "").strip())
    ]
    if len(shot_indices) <= 1:
        return [scene_block]

    # intro lines before first shot attach to the first shot unit
    units: List[str] = []
    first_start = 0
    for idx, start in enumerate(shot_indices):
        end = shot_indices[idx + 1] if idx + 1 < len(shot_indices) else len(body_lines)
        unit_start = first_start if idx == 0 else start
        units.append("".join(body_lines[unit_start:end]))

    chunks: List[str] = []
    cur_units: List[str] = []
    cur_chars = len(scene_header)
    for unit in units:
        u_len = len(unit)
        if cur_units and (len(cur_units) + 1 > max_shots or cur_chars + u_len > max_chars):
            chunks.append(scene_header + "".join(cur_units))
            cur_units = [unit]
            cur_chars = len(scene_header) + u_len
        else:
            cur_units.append(unit)
            cur_chars += u_len
    if cur_units:
        chunks.append(scene_header + "".join(cur_units))
    return chunks or [scene_block]


def split_script_into_batches(
    script_content: str,
    max_scenes: int = 2,
    max_batches: int = 8,
    max_chars: int = 2400,
    max_shots: int = 18,
) -> List[str]:
    """按剧本【场景】行与【镜 N】边界把整章剧本切成批次文本（C-BATCH@1 纯函数，R2）。

    - 小剧本（场次数 ≤ 4 且总字数 ≤ max_chars 且镜头数 ≤ max_shots）→ 整章单批返回；
    - 超长单场或少场景剧本超过 max_chars / max_shots → 按【镜 N】边界安全切分并在每批保留所属【场景】行；
    - 多场次（> 4）→ 每批 ≤ max_scenes 个场景、批数 ≤ max_batches，超长场景先按镜头切分。
    """
    text = script_content or ""
    lines = text.splitlines(keepends=True)
    scene_idx = [i for i, ln in enumerate(lines) if _SCENE_LINE_RE.match(ln.replace("*", "").strip())]
    shot_idx = [i for i, ln in enumerate(lines) if _BATCH_SHOT_LINE_RE.match(ln.replace("*", "").strip())]
    mc = max(200, int(max_chars))
    mshots = max(1, int(max_shots))
    if len(scene_idx) <= 4 and len(text) <= mc and len(shot_idx) <= mshots:
        return [text]

    head = "".join(lines[:scene_idx[0]]) if scene_idx else ""
    if scene_idx:
        bounds = scene_idx + [len(lines)]
        raw_blocks = ["".join(lines[bounds[k]:bounds[k + 1]]) for k in range(len(scene_idx))]
    else:
        raw_blocks = [text]

    chunks: List[tuple[int, str]] = []
    for scene_no, block in enumerate(raw_blocks):
        b_shots = sum(
            1 for ln in block.splitlines()
            if _BATCH_SHOT_LINE_RE.match(ln.replace("*", "").strip())
        )
        if len(block) > mc or b_shots > mshots:
            for sub in _split_oversized_scene_block(block, max_chars=mc, max_shots=mshots):
                chunks.append((scene_no, sub))
        else:
            chunks.append((scene_no, block))

    ms = max(1, int(max_scenes))
    mb = max(1, int(max_batches))
    batches: List[str] = []
    cur_parts: List[str] = []
    cur_scenes: set[int] = set()
    cur_chars = len(head)
    cur_shots = 0

    for scene_no, chunk_text in chunks:
        c_shots = sum(
            1 for ln in chunk_text.splitlines()
            if _BATCH_SHOT_LINE_RE.match(ln.replace("*", "").strip())
        )
        c_len = len(chunk_text)
        next_scenes = cur_scenes | {scene_no}
        would_exceed = (
            bool(cur_parts)
            and (
                len(next_scenes) > ms
                or cur_chars + c_len > mc
                or cur_shots + c_shots > mshots
                or (scene_no in cur_scenes)
            )
        )
        if would_exceed and len(batches) + 1 < mb:
            prefix = head if not batches else ""
            batches.append(prefix + "".join(cur_parts))
            cur_parts = [chunk_text]
            cur_scenes = {scene_no}
            cur_chars = c_len
            cur_shots = c_shots
        else:
            cur_parts.append(chunk_text)
            cur_scenes = next_scenes
            cur_chars += c_len
            cur_shots += c_shots

    if cur_parts:
        prefix = head if not batches else ""
        batches.append(prefix + "".join(cur_parts))
    return batches or [text]


def batch_coverage_gate(data: Dict[str, Any], batch_script: str, project_dir: Optional[str] = None) -> List[Tuple[str, str]]:
    """批级覆盖门（C-BATCH@1 纯函数）：批产出段总时长是否铺到批剧本镜头时长下限。

    下限 = 批剧本【镜 N】行时长合计（行尾「｜2.0s」提取，无时长镜按 4s 估）× 0.75；
    产出总时长按各段 shots dur_sec 合计（段头时长可能虚标，镜头合计才暴露半张卡）。
    批剧本无镜行 → 仅 WARN 不拦（下限不可估）。
    返回 [(level, message)]，同输入重复调用结果逐字一致。
    """
    script_seconds = 0.0
    shot_count = 0
    for ln in (batch_script or "").splitlines():
        s = ln.replace("*", "").strip()
        if not _BATCH_SHOT_LINE_RE.match(s):
            continue
        shot_count += 1
        m = _BATCH_SHOT_DUR_RE.search(s)
        script_seconds += float(m.group(1)) if m else _BATCH_SHOT_DUR_FALLBACK
    total = 0.0
    segments = data.get("segments") if isinstance(data, dict) else None
    if isinstance(segments, list):
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            for sh in seg.get("shots") or []:
                if isinstance(sh, dict):
                    total += _num_seconds(sh.get("dur_sec"))
    if shot_count == 0:
        return [("WARN", "批剧本没有【镜 N】镜头行，本批时长下限不可估，跳过批覆盖校验")]
    threshold = script_seconds * _BATCH_COVERAGE_RATIO
    if total < threshold:
        return [("ERROR", "本批分镜总时长 %gs 低于该批剧本镜头时长下限 %gs，疑似漏拍" % (total, threshold))]
    return []


def storyboard_duration_issues(data: Dict[str, Any], project_dir: Optional[str] = None) -> List[str]:
    """整章真源段长诊断；只有最后一段可使用尾段例外。"""
    rule = _segment_rule_for(project_dir)
    if rule.target_seconds is None:
        return []
    segments = [seg for seg in data.get("segments") or [] if isinstance(seg, dict)]
    issues: List[str] = []
    for index, seg in enumerate(segments, 1):
        issues.extend(segment_duration_issues(seg, rule, is_final=(index == len(segments))))
    return issues


def merge_batch_cards(batch_data_list: List[Dict[str, Any]], project_dir: Optional[str] = None) -> Tuple[Dict[str, Any], List[str]]:
    """逐批合并分镜卡为整章真源（C-BATCH@1 纯函数）。

    segments 按批顺序拼接、全章 segment_id 重编 1..N（镜头行不丢不重）；issues 从
    各批 data["issues"]（由批次编排方 C-AGENT@1 写入）顺序合并去重；model 与
    generated_at 等元数据取末批。空批列表 → 空集 + ERROR 文案。不就地改输入批 data。
    """
    if not batch_data_list:
        return {"model": "", "segments": []}, ["ERROR: 没有任何批次产出"]
    merged_segments: List[Dict[str, Any]] = []
    all_issues: List[str] = []
    last: Optional[Dict[str, Any]] = None
    for d in batch_data_list:
        if not isinstance(d, dict):
            continue
        segs = d.get("segments")
        if isinstance(segs, list):
            for s in segs:
                if isinstance(s, dict):
                    merged_segments.append(dict(s))
        batch_issues = d.get("issues")
        if isinstance(batch_issues, list):
            all_issues.extend(str(x) for x in batch_issues)
        last = d
    for i, s in enumerate(merged_segments):
        s["segment_id"] = i + 1
    merged: Dict[str, Any] = dict(last) if last else {"model": "", "version": STORYBOARD_VERSION}
    merged.pop("issues", None)
    merged["segments"] = merged_segments
    return merged, list(dict.fromkeys(all_issues + storyboard_duration_issues(merged, project_dir)))


def _chunk_shots_by_budget(shots: List[Dict[str, Any]], seg_hi: float) -> List[List[Dict[str, Any]]]:
    """按镜头边界把 shots 切块：累计时长将超过 seg_hi 的镜头之前切段，每块至少 1 镜。"""
    chunks: List[List[Dict[str, Any]]] = []
    cur: List[Dict[str, Any]] = []
    cur_total = 0.0
    for sh in shots:
        dur = _num_seconds(sh.get("dur_sec"))
        if cur and cur_total + dur > seg_hi:
            chunks.append(cur)
            cur = [sh]
            cur_total = dur
        else:
            cur.append(sh)
            cur_total += dur
    if cur:
        chunks.append(cur)
    return chunks


def split_oversized_segments(data: Dict[str, Any], project_dir: Optional[str] = None) -> Tuple[Dict[str, Any], List[str]]:
    """超上限段确定性拆段（R2 / C-SPLIT@1 纯函数）：router 落盘真源前调用。

    2.5 对标头时长或镜头合计超出档位上限的段按镜头边界确定性拆段；2.0/H3 不静默
    重切，直接返回固定目标诊断，由生成/保存门禁要求显式修正。
    声音/配乐随原段继承；summary_cn 按块首镜动作前 32 字派生（空则
    「剧情按剧本镜头推进」）、summary_en 优先取块首镜英文动作、缺失时继承原段；新段时长 = 镜头合计取整、
    不 clamp（单镜自身超上限无法拆 → 保留该镜所在段并 WARN 请在分镜卡拆镜）；
    实际拆分后全章 segment_id 重编 1..N。data/segments 形状非法时原样返回空 issues。"""
    issues: List[str] = []
    if not isinstance(data, dict):
        return data, issues
    segments = data.get("segments")
    if not isinstance(segments, list) or not segments:
        return data, issues
    _seg_lo, seg_hi = seg_duration_range_for(project_dir)
    rule = _segment_rule_for(project_dir)
    if rule.target_seconds is not None:
        return data, storyboard_duration_issues(data, project_dir)
    rebuilt: List[Any] = []
    split_happened = False
    for seg in segments:
        if not isinstance(seg, dict) or not isinstance(seg.get("shots"), list) \
                or not seg["shots"] or not all(isinstance(sh, dict) for sh in seg["shots"]):
            rebuilt.append(seg)
            continue
        shots: List[Dict[str, Any]] = seg["shots"]
        shots_total = sum(_num_seconds(sh.get("dur_sec")) for sh in shots)
        head_dur = _num_seconds(seg.get("duration_sec"))
        if not (head_dur > seg_hi or shots_total > seg_hi):
            rebuilt.append(seg)
            continue
        chunks = _chunk_shots_by_budget(shots, seg_hi)
        if len(chunks) <= 1:
            # 拆不出多段：标头虚高（镜头合计合规）或单镜自身超上限——段保留原样
            rebuilt.append(seg)
            if len(shots) == 1 and shots_total > seg_hi:
                issues.append("WARN: 段 %s 镜 %s 单镜时长 %g 秒超出上限 %g 秒，请在分镜卡拆镜"
                              % (seg.get("segment_id"), shots[0].get("no"), shots_total, seg_hi))
            continue
        split_happened = True
        issues.append("WARN: 段 %s 时长 %g 秒超出上限 %g 秒，已按镜头边界拆成 %d 段"
                      % (seg.get("segment_id"), max(head_dur, shots_total), seg_hi, len(chunks)))
        raw_subjects = seg.get("subjects")
        subject_src = [s for s in raw_subjects if isinstance(s, dict)] if isinstance(raw_subjects, list) else []
        first_summary_en = str(seg.get("summary_en") or "")
        first_soundscape_cn = str(seg.get("soundscape_cn") or "")
        first_soundscape_en = str(seg.get("soundscape_en") or "")
        first_music_cn = str(seg.get("music_cn") or "")
        first_music_en = str(seg.get("music_en") or "")
        for chunk in chunks:
            chunk_total = sum(_num_seconds(sh.get("dur_sec")) for sh in chunk)
            first_action = str(chunk[0].get("action_cn") or "").strip()
            chunk_action_en = str(chunk[0].get("action_en") or "").strip()
            summary_cn = (first_action[:32] + "…") if first_action else "剧情按剧本镜头推进"
            summary_en = (chunk_action_en if chunk_action_en else first_summary_en).strip()
            rebuilt.append({
                "segment_id": 0,  # 占位：实际拆分发生后全章统一重编 1..N
                "duration_sec": int(round(chunk_total)),
                "summary_cn": summary_cn,
                "summary_en": summary_en,
                "subjects": [dict(s) for s in subject_src],
                "shots": chunk,
                "soundscape_cn": first_soundscape_cn,
                "soundscape_en": first_soundscape_en,
                "music_cn": first_music_cn,
                "music_en": first_music_en,
                "compile_issues": [],
                "prompt_override": None,
                "seedance_override": None,
            })
            if len(chunk) == 1 and chunk_total > seg_hi:
                issues.append("WARN: 段 %s 镜 %s 单镜时长 %g 秒超出上限 %g 秒，请在分镜卡拆镜"
                              % (seg.get("segment_id"), chunk[0].get("no"), chunk_total, seg_hi))
    if split_happened:
        for i, s in enumerate(rebuilt):
            if isinstance(s, dict):
                s["segment_id"] = i + 1
        data["segments"] = rebuilt
    return data, issues


# ---------------------------------------------------------------- 章级装配与段块替换

def _require_valid_storyboard_source(data: Dict[str, Any], project_dir: str) -> None:
    require_valid_storyboard_source(data, project_dir)


def compile_chapter_text(data: Dict[str, Any], project_dir: str) -> Tuple[str, List[str]]:  # project_dir 已在参数中
    """整章编译：返回 (H3 协议全文, issues)。格式与既有 prompts/ch-NNN.md 一致（段头 + 六段）。"""
    _require_valid_storyboard_source(data, project_dir)
    asset_map = asset_entry_map(project_dir)
    anchors = read_anchor_sections(project_dir)
    style = resolve_style_sentence(data, project_dir)
    issues: List[str] = []
    out: List[str] = [f"第 {data.get('chapter', 1)} 章 · H3 镜头提示词（Studio 中文分镜卡编译产物）", ""]
    for seg in data.get("segments", []):
        body, seg_issues = compile_h3_segment(
            seg, anchors, style, asset_map, project_dir=project_dir,
            chapter=int(data.get("chapter") or 1))
        issues.extend(seg_issues)
        if not body:
            continue
        out.append(f"## 段 {seg.get('segment_id')} · {int(seg.get('duration_sec') or 0)}s")
        out.append("")
        out.append(body)
        out.append("")
    return "\n".join(out).rstrip() + "\n", issues


def compile_chapter_seedance(
    data: Dict[str, Any],
    project_dir: str,
    ref_plans: Optional[Dict[int, Dict[str, Any]]] = None,
) -> str:  # project_dir 已在参数中
    """整章 Seedance 2.0 中文协议全文（段头 + 参考图 + 提示词）。

    `ref_plans`：段号 → 参考槽计划（调用方预取 `resolve_segment_ref_plan` 结果）；
    不传或该段缺计划时行为与旧版逐字一致。
    """
    _require_valid_storyboard_source(data, project_dir)
    asset_map = asset_entry_map(project_dir)
    style_zh = resolve_video_style_zh(project_dir) or _SEEDANCE_STYLE_FALLBACK
    fmt = resolve_project_format(project_dir)
    out: List[str] = [f"第 {data.get('chapter', 1)} 章 · Seedance 2.0 提示词（Studio 中文分镜卡编译产物）", ""]
    for seg in data.get("segments", []):
        seg_id = int(seg.get("segment_id") or 1)
        ref_plan = (ref_plans or {}).get(seg_id)
        out.append(f"## 段 {seg.get('segment_id')} · {int(seg.get('duration_sec') or 0)}s")
        out.append("")
        out.append(compile_seedance_segment(
            seg, asset_map, project_dir, style_zh=style_zh, fmt=fmt,
            ref_plan=ref_plan,
            chapter=int(data.get("chapter") or 1))[0])
        out.append("")
        out.append("---")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def compile_chapter_dreamina(data: Dict[str, Any], project_dir: str) -> str:
    """整章即梦 Dreamina / 国漫漫剧高燃打斗提示词全文（画风中枢统领 + 纯净画面）。"""
    asset_map = asset_entry_map(project_dir)
    out: List[str] = [f"第 {data.get('chapter', 1)} 章 · 即梦 Dreamina 漫剧提示词（Studio 分镜真源确定性编译产物）", ""]
    for seg in data.get("segments", []):
        out.append(f"## 段 {seg.get('segment_id')} · {int(seg.get('duration_sec') or 0)}s")
        out.append("")
        out.append(compile_dreamina_segment(
            seg, asset_map, project_dir, chapter=int(data.get("chapter") or 1))[0])
        out.append("")
        out.append("---")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def compile_segment_text(data: Dict[str, Any], seg_id: int, project_dir: str) -> Tuple[str, str, List[str]]:  # project_dir 已在参数中
    """单段编译（卡片编辑保存后重编译用）。返回 (h3_body, seedance_body, issues)。"""
    _require_valid_storyboard_source(data, project_dir)
    seg = next((s for s in data.get("segments", []) if s.get("segment_id") == seg_id), None)
    if seg is None:
        return "", "", [f"ERROR: 真源里没有段 {seg_id}"]
    asset_map = asset_entry_map(project_dir)
    anchors = read_anchor_sections(project_dir)
    style = resolve_style_sentence(data, project_dir)
    style_zh = resolve_video_style_zh(project_dir) or _SEEDANCE_STYLE_FALLBACK
    fmt = resolve_project_format(project_dir)
    h3_body, issues = compile_h3_segment(
        seg, anchors, style, asset_map, project_dir=project_dir,
        chapter=int(data.get("chapter") or 1))
    seed_body, seed_issues = compile_seedance_segment(
        seg, asset_map, project_dir, style_zh=style_zh, fmt=fmt,
        chapter=int(data.get("chapter") or 1))
    return h3_body, seed_body, issues + seed_issues


def replace_segment_block(full_text: str, seg_id: int, new_block: str) -> str:
    """替换「## 段 N · Xs」段块；段不存在时追加到末尾（沿用旧路由的替换纪律）。"""
    pattern = re.compile(
        rf"(?m)^(##?\s*段\s+{seg_id}\s*[·:：]\s*\d+\s*s\s*$.*?)(?=(?:^##?\s*段\s+\d+\s*[·:：]\s*\d+\s*s\s*$)|\Z)",
        re.DOTALL,
    )
    if pattern.search(full_text):
        return pattern.sub(new_block.strip() + "\n\n", full_text, count=1)
    if not full_text.strip():
        return new_block.strip() + "\n"
    return full_text.rstrip() + f"\n\n{new_block.strip()}\n\n"


# ---------------------------------------------------------------- 编译产物校验

def _compiled_prompt_hygiene_issues(text: str) -> List[Tuple[str, str]]:
    issues: List[Tuple[str, str]] = []
    prose_lines = []
    for line in text.splitlines():
        if re.fullmatch(r"(?:Image\s+\d+\s*=\s*[A-Z]{2,4}-\d{2,4}\s*\([^()\r\n]+\)[;.]?\s*)+", line.strip()):
            continue
        prose_lines.append(line)
    prose = "\n".join(prose_lines)
    if _INTERNAL_CODE_RE.search(prose):
        issues.append(("FAIL", "编译产物正文泄漏内部资产编号"))
    if _PLACEHOLDER_RE.search(prose):
        issues.append(("FAIL", "编译产物含未完成占位符"))
    if re.search(r"\[EN\]", prose, re.IGNORECASE):
        issues.append(("FAIL", "编译产物混入 [EN] 控制标记"))
    return issues


def validate_compiled_text(text: str, project_dir: Optional[str] = None) -> List[Tuple[str, str]]:
    """对编译产物跑 check_h3 纯函数校验；scripts 不可导入时退化为内联要点检查。

    project_dir 决定段时长判定的出片模型档位（R1 收口：2.5 档 25~30s 推荐段不再被
    默认档 4~15s 判越界）；缺省（无 project_dir）走 check_h3 默认档，存量行为逐字不变。"""
    issues: List[Tuple[str, str]] = list(_compiled_prompt_hygiene_issues(text))
    video_model_arg = video_model.read_video_model(project_dir) if project_dir else None
    # 延迟 import：只有真正做产物机检时载入 check_h3，编译链路本身不拖门禁图。
    from studio_core import check_h3
    try:
        segs = check_h3.split_segments(text)
        for index, sg in enumerate(segs, 1):
            duration, source = check_h3.seg_duration(sg, None, video_model_arg)
            res = check_h3.check_segment(
                sg, duration, duration_from=source, video_model=video_model_arg,
                is_final=(index == len(segs)))
            for level, msg in (res.get("issues") or []):
                issues.append((level, msg))
    except Exception:
        if "[subject_definitions]" not in text:
            issues.append(("FAIL", "缺 [subject_definitions] 段"))
        if "[Shot 1]" not in text:
            issues.append(("FAIL", "缺 [Shot 1] 镜头行"))
        for m in re.finditer(r"Image\s+(\d+)", text):
            if int(m.group(1)) > IMAGES_LIMIT:
                issues.append(("FAIL", f"Image {m.group(1)} 超出 {IMAGES_LIMIT} 上限"))
                break
    return issues


# ---------------------------------------------------------------- SSE 中文过滤器

class ChineseStreamFilter:
    """SSE 流式过滤器：只把中文分镜卡转发给前端，[EN] 槽位静默吞掉。

    进 EN 模式的条件是出现 `[EN]` 标记；退出条件是新的 `## 段` 段头或 `【` 卡片行。
    按字符增量 feed，内部处理跨 chunk 的半截标记，返回本次可安全下发的文本。
    """

    def __init__(self) -> None:
        self._buf = ""
        self._en_mode = False

    def feed(self, chunk: str) -> str:
        self._buf += chunk
        out: List[str] = []
        marker = EN_MARKER
        while self._buf:
            if self._en_mode:
                m = re.search(r"(?m)^(?:(?:#{1,3}\s*段)|(?:【))", self._buf)
                if m:
                    self._buf = self._buf[m.start():]
                    self._en_mode = False
                    continue
                keep = 4  # 防止「## 段」/「【」跨 chunk 被截；EN 内容一律丢弃不下发
                if len(self._buf) > keep:
                    self._buf = self._buf[-keep:]
                break
            idx = self._buf.find(marker)
            if idx >= 0:
                out.append(self._buf[:idx])
                self._buf = self._buf[idx + len(marker):]
                self._en_mode = True
                continue
            # 尾部可能是半截 "[EN]"，扣住不下发
            hold = 0
            for k in range(min(len(marker) - 1, len(self._buf)), 0, -1):
                if marker.startswith(self._buf[-k:]):
                    hold = k
                    break
            if hold:
                out.append(self._buf[:-hold])
                self._buf = self._buf[-hold:]
            else:
                out.append(self._buf)
                self._buf = ""
            break
        return "".join(out)

    def flush(self) -> str:
        """流结束时调用；EN 模式下剩余内容丢弃，否则放行。"""
        rest, self._buf = self._buf, ""
        if self._en_mode:
            return ""
        return rest


def dialogue_plain_text(shots: List[Dict[str, Any]]) -> str:
    """把真源镜头台词压成「叶飞（心声，压抑）：一个月！」多行文本（segments 契约的 dialogue 字段）。

    带情绪时并入括号标注；该格式可被前端 parseDialogueText 无损解析回结构化台词。"""
    lines: List[str] = []
    for sh in shots or []:
        for d in sh.get("dialogue", []):
            mode = d.get("mode", "on_screen")
            label = MODE_LABEL_CN.get(mode, "")
            if mode == "media":
                # media 态回填真实介质词（电话/广播/录音），前端按同一标注解析回 media
                label = (d.get("media") or "").strip() or "电话"
            emotion = (d.get("emotion") or "").strip()
            parts = [p for p in (label, emotion) if p]
            speaker = d.get("speaker", "")
            head = f"{speaker}（{'，'.join(parts)}）" if parts else speaker
            lines.append(f"{head}：{d.get('line', '')}")
    return "\n".join(lines)


# ---- 分镜导演指令（流水线与指令中心 prompt_registry 共用的单一真源）----

def _segment_length_teaching(rule: "video_model.SegmentRule") -> str:
    """分镜卡段长教学行：2.0/H3 固定目标与尾段例外，2.5 推荐区间与碎段提醒。"""
    if rule.target_seconds is not None:
        return ("按剧情推进划分分段，非尾段每段精确 %g 秒，尾段允许 %g~%g 秒；"
                "平台硬区间仍为 %s，非尾段每段 %d~%d 镜、尾段可 1~%d 镜；"
                "允许跨场景，但镜行必须写明确转场，不得为凑时长注水"
                % (rule.target_seconds, rule.min_seconds, rule.target_seconds,
                   _seg_range_text(rule.min_seconds, rule.max_seconds),
                   rule.shot_min, rule.shot_max, rule.shot_max))
    return ("分段按剧情自然推进，每段 %s 秒（推荐，硬区间 %g~%g 秒），每段 %d~%d 镜；"
            "避免 %s 秒的碎段，段数越少越好"
            % (_seg_range_text(rule.preferred_min_seconds, rule.preferred_max_seconds),
               rule.min_seconds, rule.max_seconds, rule.shot_min, rule.shot_max,
               _seg_range_text(rule.fragment_min_seconds, rule.fragment_max_seconds)))


def chapter_card_sys_prompt(project_dir: Optional[str] = None) -> str:
    """全章中文分镜卡双轨输出规范（审阅层中文 + [EN] 编译槽位）。

    project_dir 决定段长教学行口径（R1：按项目视频模型档位从 video_model 真源派生）。"""
    rule = _segment_rule_for(project_dir)
    return (
        "你是一位顶尖的短剧总导演与视听分镜总监。请根据提供的短剧剧本与可用资产列表，"
        "将其拆解为符合现代短剧（竖屏、快节奏）的标准分段视听分镜（中文分镜卡），"
        "并为每段附上英文编译槽位（供 AI 视频提示词编译器使用）。\n\n"
        f"【输出格式严格规范】{_segment_length_teaching(rule)}。每个分段的格式如下（不要加别的标签）：\n\n"
        "## 段 N · XXs\n\n"
        "【主体】 Image 1 = 资产代码（资产名）；Image 2 = 资产代码（资产名）\n"
        "【概括】 本段核心情节与视听冲突一句话（中文）。\n"
        "【镜 1】 景别｜运镜｜时长s\n"
        "画面：角色动作、微表情、环境细节（中文，具体到可拍摄）。\n"
        "台词 角色名（心声）：台词内容（心理活动标心声，画外音标画外音，电话/广播/录音标介质声，正常对白不加括号标注；可附情绪，如「心声，压抑」「画外音，颤抖」「电话，急促」）。\n"
        "【镜 2】 景别｜运镜｜时长s\n"
        "画面：……\n"
        "【声音】 环境音、拟音与动作音效（中文短语）。\n"
        "【配乐】 情绪配乐风格与重音卡点（中文短语）。\n\n"
        "[EN] summary: one English sentence describing this segment's action and conflict.\n"
        "[EN] shot 1: A low-angle medium full shot of <Subject 1>, centred in frame. <Subject 1> stands in ... The camera holds a static shot. （完整英文镜头行：景别+机位+主体动作，引用 <Subject N>，不要写时间码前缀，不要写台词）\n"
        "[EN] shot 2: ...\n"
        "[EN] soundscape: bamboo blade strikes, light morning wind（英文短语列表）\n"
        "[EN] music: low tension strings with a slow pulse（英文短语）\n\n"
        "整章输出最前面加一行：\n"
        "[EN] style: Stylized next-gen game CG, ...(一句统一英文画风句，全段复用)\n\n"
        "注意（工业级视听与防打架铁律）：\n"
        "1. 务必引用真实的资产/造型代码（look_id，如 CHR-001、CHR-001-O1、SCN-001），主体槽位与台词说话人都要能对上；同一实体在段内使用不同造型时，优先通过逐镜可选的 cast_overrides 覆盖，不要在同段【主体】重复挂载同一实体。\n"
        "2. 站位规范（Blocking）：双人及以上场景在画面中必须明确左右站位与朝向（如「张超在画面左侧逼近，叶飞在右侧相对而立」），严禁站位模糊导致生成人物重叠穿模。\n"
        "3. 动作写法四则（提升出片稳定性与打击感）：①严禁使用「两人打斗起来」「展开激烈交锋」等抽象虚词，强制使用具象动词（劈/斩/挑/撩/格/架/锁/卸/蹬/踏/滑铲）；②力量感物理反馈优先级：肢体受力形变 > 地面塌陷与碎石飞溅 > 冲击波气环 > 光效爆发，禁止光效替代发力；③写动作衔接惯性与收势；④情绪具象外化——写咬紧牙关、指尖微颤、喉结滚动。\n"
        "4. 台词忠实铁律：每镜台词必须逐字照抄剧本中该角色的对应台词行（含语气词与标点），严禁改写、缩写、删字、合并多句或更换说话人；台词按语速放不进单镜时，必须拆成多个镜头承接或拉长该镜时长，任何情况下不得改动台词文字。台词字数-秒数红线：单镜台词字数 ≤（镜头秒数+0.5秒容差）×5.6字（即 2s≤14字、3s≤19字、4s≤25字，与机检口径一致）；心声严格标注「心声」，画外音标注「画外音」，严禁让心声角色对口型。心声/内心独白必须第一人称（我/俺/咱/吾/在下/本座），禁止第三人称解说自己的名字或照搬原文第三人称叙事；心声由编译层自动派生闭口，不写「张嘴/喊」。\n"
        "5. 画风中枢统领与防打架铁律：画面描述中严禁大模型擅自添加 UE5、3D模型、8K、光追、宣纸留白、赛璐璐等全局画风介质词，画风完全由系统画风中枢通过 [EN] style 接管，分镜只专注物理动作与空间调度。\n"
        "6. 奇观调度（异象/强者首次出场/法相神兽/巨物同框/双角色特效对撞时启用）：①天地异象只选「背景/环境/身体/规则」一等为主，并给一个可见证据与一次人物-环境物理交互，禁「天地变色」类抽象词；②强者首次登场走三拍——环境先反应、局部先到、全貌+权力几何（众人退/让/跪/抬头），必须给独立建立镜；③巨物与人同框锁人物占画幅比例并给前景参照物，禁同一角色无原因忽大忽小；④双角色特效按「本体主色/武器色/特效色/残影色/冲击帧色/爆裂粒子色」六维同源派生，对立色相、全片不互换；⑤一段一主构图（三分/中心对称/对角线/框架/引导线/三角形/低角度巨物），构图与运镜配对，段内不换主构图。细则见 references/spectacle-direction.md，数值真源仍回各机检脚本。\n"
        "7. 字段卫生铁律：CHR-001/SCN-001/PRP-001 等内部编号只能出现在【主体】与台词说话人映射，画面和 [EN] 正文严禁出现；英文槽位必须写完整英文，禁止中文回退、空值、TODO、[EN]/[Shot N] 等控制标记；没有环境声或配乐时显式写 N/A。\n"
        "8. 人物持久体征与动作继承铁律：只要【主体/资产信息】中的人物带有持久特征（如瘸腿、拄拐、轮椅、独臂、失明、失语、左撇子、伤痕）或音色限制，无论对应剧本片段是否重复写出，只要该镜涉及对应动作/状态，中文 `画面：` 与英文 `[EN] shot k:` 必须写出具体可见的身体力学细节（如左腿发力滞后拖拽、重心压在木拐上、侧耳倾听不直视对方），严禁退化成普通的「大步走来/直视对方/开口回答」。\n"
    )


def segment_card_sys_prompt(seg_id: int, project_dir: Optional[str] = None) -> str:
    """单段重出/精修的中文分镜卡输出规范。

    project_dir 决定段长提示口径（R1：按项目视频模型档位从 video_model 真源派生）。"""
    rule = _segment_rule_for(project_dir)
    return (
        "你是一位顶尖短剧视听总监兼分镜导演。请专门为本短剧的单段重新精修中文分镜卡，"
        "并附英文编译槽位。段长规则：%s。不得包含任何开场白或多余闲聊，输出格式（不要加别的标签）：\n\n"
        % _segment_length_teaching(rule)
    ) + (
        f"## 段 {seg_id} · XXs\n\n"
        "【主体】 Image 1 = 资产代码（资产名）；……\n"
        "【概括】 本段核心情节与视听冲突一句话（中文）。\n"
        "【镜 1】 景别｜运镜｜时长s\n"
        "画面：……\n"
        "台词 角色名（心声|画外音|电话，可附情绪如「压抑」）：台词内容\n"
        "【声音】 ……\n"
        "【配乐】 ……\n\n"
        "[EN] summary: ...\n"
        "[EN] shot 1: A ... shot of <Subject 1>, ... The camera ...（完整英文镜头行，引用 <Subject N>，不带时间码，不带台词）\n"
        "[EN] shot 2: ...\n"
        "[EN] soundscape: ...\n"
        "[EN] music: ...\n\n"
        "注意（本段重出同样适用）：①台词必须逐字照抄剧本该角色的对应台词行，严禁改写、缩写、删字、合并或换说话人；镜头可重排升级，但台词文字一个字都不能动；单镜台词 ≤（镜头秒数+0.5秒容差）×5.6字（2s≤14字、3s≤19字、4s≤25字），放不下就拆镜或拉长时长。\n"
        "②心声必须第一人称，禁第三人称解说自己的名字；心声自动闭口，不写张嘴。\n"
        "③天地异象只选背景/环境/身体/规则一等为主并给可见证据；强者首次登场给独立建立镜+环境反应+众人反应。\n"
        "④巨物与人同框锁人物占画幅比例并给前景参照物；双角色特效按本体/武器/特效/残影/冲击帧/粒子六维同源、全片不互换；一段一主构图并与运镜配对。\n"
        "⑤内部资产编号（look_id，如 CHR-001、CHR-001-O1）只能出现在【主体】，画面和 [EN] 正文只写名称或 <Subject N>；英文槽位不得为空、不得中文回退、不得含 TODO 或控制标记，无内容写 N/A。\n"
        "⑥人物持久体征与动作继承铁律：只要【主体/资产信息】中的人物带有持久特征（如瘸腿、拄拐、轮椅、独臂、失明、失语、左撇子、伤痕）或音色限制，只要该镜涉及对应动作/状态，中文 `画面：` 与英文 `[EN] shot k:` 必须写出具体可见的身体力学细节，严禁退化成普通的「大步走来/直视对方/开口回答」。\n"
    )





def card_retry_feedback(issues: List[str]) -> str:
    """解析失败后喂回模型的纠正反馈（有界重试：只重试一次——事故驱动项，非投机重试）。"""
    return (
        "【上一次输出未达格式标准，请修正后重新输出完整内容】\n"
        "解析器报告的问题：\n- " + "\n- ".join(issues[:5]) + "\n"
        "请严格按最初给出的格式重新输出：每段以「## 段 N · Xs」开头；"
        "镜头行必须是「【镜 k】景别｜运镜｜时长s」三段式；"
        "每镜配一行「[EN] shot k: 」开头的完整英文镜头行（引用 <Subject N>，不带时间码）；"
        "台词行以「台词 角色名」开头。不要输出任何别的说明文字，不要用代码块围栏包住正文。"
    )
