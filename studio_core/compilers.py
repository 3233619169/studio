# -*- coding: utf-8 -*-
"""studio_core/compilers.py — Web 单核分镜读取、参考槽计划（ref_plan）与多模型编译核心。

统一 Web 端分镜编译链路：
- 有结构化真源 `storyboard/ch-NNN.json` 时，直接由结构化 IR 编译 H3 / Seedance 2.0 / 2.5
  提示词并确定性产出 `ref_plan`，不再经由 `prompts/ch-NNN.md` 正则反解析或提示运行 `build_h3`；
- 无结构化真源的遗留项目只读保留 prompts/deliver 的 Markdown 回退。
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

from studio_core import asset_media, asset_store, asset_timeline, build_seedance, source_manifest
from studio_core.asset_manager import list_assets
from studio_core.contracts import RefPlan, RefPlanModel
from studio_core.storyboard_compiler import (
    _SEEDANCE_STYLE_FALLBACK,
    asset_entry_map,
    compile_chapter_seedance,
    compile_chapter_text,
    compile_h3_segment,
    compile_seedance_segment,
    dialogue_plain_text,
    load_storyboard,
    read_anchor_sections,
    resolve_project_format,
    resolve_style_sentence,
    resolve_video_style_zh,
)


def find_prompt_file(project_dir: str, chapter: int) -> Optional[str]:
    """寻找指定章的提示词投影文件（兼容遗留目录顺位）。"""
    candidates = [
        os.path.join(project_dir, "prompts", f"ch-{chapter:03d}.md"),
        os.path.join(project_dir, "prompts", f"ch-{chapter:02d}.md"),
        os.path.join(project_dir, "deliver", "payload", f"ep-{chapter:03d}", f"ep-{chapter:03d}.txt"),
        os.path.join(project_dir, "deliver", "payload", f"ep-{chapter:02d}", f"ep-{chapter:02d}.txt"),
    ]
    for c in candidates:
        if os.path.isfile(c) and os.path.getsize(c) > 0:
            return c
    return None


def _segment_codes_from_h3(h3_text: str, segment_id: int) -> List[str]:
    """遗留回退：仅在无 storyboard JSON 时从 H3 Markdown 段内解析 `Image N = CODE`。"""
    pattern = re.compile(r"(?m)^#{0,2}\s*段\s+(\d+)\s*[·:：]\s*(\d+)\s*s\s*$")
    hits = list(pattern.finditer(h3_text or ""))
    for i, hit in enumerate(hits):
        if int(hit.group(1)) != int(segment_id):
            continue
        end = hits[i + 1].start() if i + 1 < len(hits) else len(h3_text)
        body = h3_text[hit.end():end]
        codes: List[str] = []
        for m in re.finditer(r"\bImage\s+\d+\s*=\s*([A-Z]{2,5}-\d+(?:-[A-Z]\d+)?)", body):
            code = m.group(1).strip().upper()
            if code not in codes:
                codes.append(code)
        return codes
    return []


def _empty_ref_plan(
    project_dir: str,
    chapter: int,
    segment_id: int,
    model_key: str,
    *,
    reason: str = "",
) -> Dict[str, Any]:
    plan = RefPlan(
        project=os.path.basename(os.path.abspath(str(project_dir or ""))),
        chapter=max(1, int(chapter)),
        segment=max(1, int(segment_id)),
        model=model_key,
        route="reference",
        slots=[],
        dropped=[{"look_uid": "*", "role": "appearance", "reason": reason}] if reason else [],
        route_exclusive="no first_frame/last_frame",
    )
    return plan.model_dump(by_alias=True, mode="json")


def _segment_force_full_body(
    reg: Any,
    chapter: int,
    seg: Dict[str, Any],
) -> bool:
    """本段主体是否携带 `requires_full_body=True` 的活跃 trait。

    涉下半身残障/步态/拐杖/轮椅/义肢的主体，移动/站立镜必须索取
    `full_body_proportion`（R2 全身参考），R1 半身图会默认补全健康双腿。
    """
    if reg is None or not getattr(reg, "identities", None):
        return False
    chapter_no = max(1, int(chapter or 1))
    try:
        seg_id = int(seg.get("segment_id") or 1)
    except (TypeError, ValueError):
        seg_id = 1
    for subj in seg.get("subjects") or []:
        if not isinstance(subj, dict) or subj.get("text_only"):
            continue
        eid = asset_timeline._resolve_subject_entity_id(reg, subj)
        if not eid:
            continue
        ident = reg.identities.get(eid)
        if ident is None:
            continue
        for t in asset_timeline.resolve_active_traits_for_entity(ident, chapter_no, seg_id):
            if t.requires_full_body:
                return True
    return False


def _attach_costume_metadata(plan: Dict[str, Any], reg: Any) -> Dict[str, Any]:
    """为角色槽位附带绑定的 costume_look_uid 元数据（不额外占用视频模型主参考槽位）。"""
    looks = getattr(reg, "looks", None) or {}
    for slot in plan.get("slots") or ():
        if not isinstance(slot, dict):
            continue
        lk = looks.get(slot.get("look_uid") or "")
        cos_uid = getattr(lk, "costume_look_uid", None) if lk is not None else None
        if cos_uid:
            slot["costume_look_uid"] = str(cos_uid)
    return plan


def ensure_chapter_ref_plans(
    project_dir: str,
    data: Dict[str, Any],
    *,
    write: bool = True,
) -> Dict[str, Dict[int, Dict[str, Any]]]:
    """为全章各分段及全部目标模型确定性生成并落盘 `ref_plan`（v2 真源直出）。"""
    if not project_dir or not isinstance(data, dict):
        return {}
    chapter = int(data.get("chapter") or 1)
    reg = asset_store.load_registry(project_dir, strict=False)
    media_idx = asset_media.index(project_dir)
    out: Dict[str, Dict[int, Dict[str, Any]]] = {m: {} for m in asset_media.MODELS}

    for seg in data.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        try:
            seg_id = int(seg.get("segment_id") or 0)
        except (TypeError, ValueError):
            continue
        if seg_id < 1:
            continue
        needs = asset_timeline.derive_ref_needs(
            project_dir, chapter, seg_id, storyboard=data, registry=reg, media_index=media_idx,
            force_full_body_for_motion=_segment_force_full_body(reg, chapter, seg),
        )
        for feed_model in asset_media.MODELS:
            if not reg.looks:
                plan = _empty_ref_plan(
                    project_dir, chapter, seg_id, feed_model, reason="资产注册表尚未初始化造型"
                )
            else:
                plan_obj = asset_media.build_ref_plan(
                    project_dir,
                    chapter,
                    seg_id,
                    feed_model,
                    storyboard=data,
                    storyboard_seg=seg,
                    needs=needs,
                    registry=reg,
                    media_index=media_idx,
                )
                plan = _attach_costume_metadata(
                    plan_obj.model_dump(by_alias=True, mode="json"),
                    reg,
                )
                if write:
                    asset_media.write_ref_plan(project_dir, plan)
            RefPlan.model_validate(plan)
            out[feed_model][seg_id] = plan
    return out


def resolve_segment_ref_plan(
    project_dir: Optional[str],
    chapter: int,
    segment_id: int,
    target_model: str = "seedance20",
    *,
    data: Optional[Dict[str, Any]] = None,
    h3_text: str = "",
    persist: bool = False,
) -> Dict[str, Any]:
    """确定性获取/合成单段 `ref-plan@2` 参考槽计划，永不回退旧目录扫描。"""
    model_key = (target_model or "seedance20").strip().lower()
    if model_key == "seedance":
        model_key = "seedance20"
    if model_key not in asset_media.MODELS:
        model_key = "seedance20"

    if not project_dir:
        return _empty_ref_plan("", chapter, segment_id, model_key, reason="未指定项目目录，参考槽按文字降级")

    sb_data = data if data is not None else load_storyboard(project_dir, chapter)
    reg = asset_store.load_registry(project_dir, strict=False)
    media_idx = asset_media.index(project_dir)

    if sb_data and isinstance(sb_data.get("segments"), list):
        target_seg = next(
            (s for s in sb_data["segments"] if isinstance(s, dict) and s.get("segment_id") == segment_id),
            None,
        )
        if target_seg is not None and reg.looks:
            needs = asset_timeline.derive_ref_needs(
                project_dir, chapter, segment_id, storyboard=sb_data, registry=reg, media_index=media_idx,
                force_full_body_for_motion=_segment_force_full_body(reg, chapter, target_seg),
            )
            plan_obj = asset_media.build_ref_plan(
                project_dir,
                chapter,
                segment_id,
                model_key,
                storyboard=sb_data,
                storyboard_seg=target_seg,
                needs=needs,
                registry=reg,
                media_index=media_idx,
            )
            plan = _attach_costume_metadata(
                plan_obj.model_dump(by_alias=True, mode="json"),
                reg,
            )
            if persist:
                asset_media.write_ref_plan(project_dir, plan)
            return plan

    cached = asset_media.load_ref_plan(project_dir, chapter, segment_id, model_key)
    if cached:
        return cached

    return _empty_ref_plan(
        project_dir,
        chapter,
        segment_id,
        model_key,
        reason="本段尚未绑定可视化造型或媒体尚未入库",
    )


def compile_preview_bundle(
    project_dir: Optional[str],
    chapter: int,
    target_model: str = "seedance20",
) -> Dict[str, Any]:
    """统一分镜预览编译：有真源直接编译 JSON + ref_plan；无真源兼容读取 prompts/ch-NNN.md。"""
    target = (target_model or "seedance20").strip().lower()
    if target == "seedance":
        target = "seedance20"
    if target not in ("h3", "seedance20", "seedance25", "seedance25_flash"):
        return {"ok": False, "error": f"未知目标引擎：{target_model}（只支持 seedance25 / seedance25_flash / seedance20 / h3）"}

    sb_json = load_storyboard(project_dir, chapter) if project_dir and os.path.isdir(project_dir) else None
    if sb_json and isinstance(sb_json.get("segments"), list) and sb_json["segments"]:
        segs = sb_json["segments"]
        seg = segs[0]
        plan = resolve_segment_ref_plan(project_dir, chapter, 1, target, data=sb_json)
        all_plans = {}
        try:
            all_plans = ensure_chapter_ref_plans(project_dir or "", sb_json, write=False).get(target, {})
        except asset_media.AssetMediaError as exc:
            return {"ok": False, "error": f"参考槽预算/路线校验未通过：{exc}", "code": exc.code}
        try:
            h3_text, _issues = compile_chapter_text(sb_json, project_dir or "")
            if target == "h3":
                compiled_text = h3_text
                engine_label = "MiniMax H3 官方六段式协议"
                source_rule = f"storyboard/ch-{chapter:03d}.json + studio_core.storyboard_compiler"
            else:
                fmt = resolve_project_format(project_dir)
                plan_arg = all_plans or plan
                compiled_text, err = build_seedance.adapt(
                    h3_text,
                    chapter,
                    video_model=target,
                    ratio=fmt["ratio"],
                    resolution=fmt["resolution"],
                    ref_plan=plan_arg,
                    storyboard_seg=sb_json,
                )
                if err:
                    return {"ok": False, "error": f"Seedance 适配失败：{err}"}
                engine_label = (
                    f"{build_seedance.MODEL_LABELS.get(target, target)} 中文 @图片N"
                    if target == "seedance20"
                    else f"{build_seedance.MODEL_LABELS.get(target, target)} 英文 @ImageN"
                )
                source_rule = f"storyboard/ch-{chapter:03d}.json + studio_core.build_seedance"
        except ValueError as exc:
            return {"ok": False, "error": f"分镜 IR 编译校验未通过：{exc}"}
        return {
            "ok": True,
            "source_kind": "storyboard_json",
            "compiled_text": compiled_text,
            "h3_text": h3_text,
            "seg": seg,
            "plan": plan,
            "engine_label": engine_label,
            "source_rule": source_rule,
        }

    # 遗留项目回退：无 storyboard/ch-NNN.json，但磁盘存在 prompts/ch-NNN.md
    prompt_file = os.path.join(project_dir, "prompts", f"ch-{chapter:03d}.md") if project_dir else ""
    h3_text = ""
    if prompt_file and os.path.isfile(prompt_file):
        with open(prompt_file, "r", encoding="utf-8", errors="replace") as f:
            h3_text = f.read()
    if not h3_text:
        return {
            "ok": False,
            "error": f"当前项目没有第 {chapter} 章分镜真源或提示词；请先生成并编译分镜",
        }

    plan = resolve_segment_ref_plan(project_dir, chapter, 1, target, h3_text=h3_text)
    if target == "h3":
        compiled_text = h3_text
        engine_label = "MiniMax H3 官方六段式协议"
        source_rule = f"prompt_registry: h3_compiler_rules + prompts/ch-{chapter:03d}.md"
    else:
        fmt = resolve_project_format(project_dir)
        compiled_text, err = build_seedance.adapt(
            h3_text, chapter, video_model=target, ratio=fmt["ratio"],
            resolution=fmt["resolution"], ref_plan=plan
        )
        if err:
            return {"ok": False, "error": f"Seedance 适配失败：{err}"}
        engine_label = "Seedance 2.5 英文 @ImageN" if target == "seedance25" else "Seedance 2.0 中文 @图片N"
        source_rule = f"prompt_registry: seedance_compiler_rules + prompts/ch-{chapter:03d}.md"

    return {
        "ok": True,
        "source_kind": "legacy_prompt_file",
        "compiled_text": compiled_text,
        "h3_text": h3_text,
        "seg": None,
        "plan": plan,
        "engine_label": engine_label,
        "source_rule": source_rule,
    }


def _media_url(file_rel: str) -> str:
    rel = str(file_rel or "").replace("\\", "/").lstrip("/")
    if rel.startswith("assets/objects/"):
        return f"/assets/objects/{os.path.basename(rel)}"
    return f"/{rel}" if rel else ""


def _resolve_code_media(
    project_dir: str,
    code: str,
    reg: Any,
    media_idx: Dict[str, Any],
    *,
    look_uid: str = "",
) -> List[Dict[str, Any]]:
    """只从 `asset_media.index` 读取该 `look_uid` / `look_id` / `base_code` 的媒体条目（零目录扫描）。"""
    clean_code = str(code or "").strip().upper()
    target_uid = str(look_uid or "").strip()
    if not target_uid and reg is not None and clean_code:
        for lk in getattr(reg, "looks", {}).values():
            if lk.look_id == clean_code:
                target_uid = lk.uid
                break
        if not target_uid:
            for ident in getattr(reg, "identities", {}).values():
                if ident.base_code == clean_code:
                    base = next(
                        (l for l in reg.looks.values() if l.entity_id == ident.entity_id and l.variant_type == "base"),
                        None,
                    )
                    if base:
                        target_uid = base.uid
                    break

    out: List[Dict[str, Any]] = []
    if target_uid and target_uid in media_idx:
        for role, entries in (media_idx.get(target_uid) or {}).items():
            for entry in entries:
                file_rel = str(entry.get("file") or "")
                out.append({
                    "id": entry.get("media_id") or "",
                    "sub_type": role,
                    "label": role,
                    "filename": os.path.basename(file_rel),
                    "url": _media_url(file_rel),
                    "path": file_rel,
                    "role": role,
                    "video_ready": bool(entry.get("video_ready")),
                    "asset_only": not bool(entry.get("slot_eligible", True)),
                })
        out.sort(key=lambda x: (0 if x.get("video_ready") else 1, str(x.get("role"))))
    return out


def parse_prompt_text_to_segments(
    text: str,
    chapter: int,
    project_dir: str,
) -> List[Dict[str, Any]]:
    """遗留回退：从纯提示词文本拆解分段结构（仅在无 `storyboard/ch-NNN.json` 时启用）。"""
    pattern = re.compile(r"(?m)^#{0,2}\s*段\s+(\d+)\s*[·:：]\s*(\d+)\s*s\s*$")
    hits = list(pattern.finditer(text))
    if not hits:
        return []

    all_assets = list_assets(project_dir)
    asset_by_code: Dict[str, Dict[str, Any]] = {a["code"]: a for a in all_assets}

    norm_text = re.sub(
        r"(?m)^(?<!#)\s*段\s+(\d+)\s*[·:：]\s*(\d+)\s*s\s*$",
        r"## 段 \1 · \2s",
        text,
    )
    seedance_segments: Dict[int, str] = {}
    try:
        fmt = resolve_project_format(project_dir)
        adapted, err = build_seedance._adapt_seedance20(
            norm_text, chapter, None, fmt["ratio"], fmt["resolution"]
        )
        if adapted and not err:
            s_hits = list(re.finditer(r"(?m)^##\s*段\s+(\d+)\s*[·:：]\s*(\d+)\s*s\s*$", adapted))
            for idx, sh in enumerate(s_hits):
                s_no = int(sh.group(1))
                s_end = s_hits[idx + 1].start() if idx + 1 < len(s_hits) else len(adapted)
                s_block = adapted[sh.end():s_end].strip()
                if "### 提示词" in s_block:
                    seedance_segments[s_no] = s_block.split("### 提示词", 1)[1].strip()
                else:
                    seedance_segments[s_no] = s_block
    except Exception:
        pass

    segments_out: List[Dict[str, Any]] = []
    for i, hit in enumerate(hits):
        seg_id = int(hit.group(1))
        duration_sec = int(hit.group(2))
        end_pos = hits[i + 1].start() if i + 1 < len(hits) else len(text)
        seg_body = text[hit.end():end_pos].strip()

        shots: List[Dict[str, Any]] = []
        shot_hits = list(re.finditer(r"(?m)^\[Shot\s+(\d+)\]\s*(.*)$", seg_body))
        for s_idx, sh in enumerate(shot_hits):
            sh_num = int(sh.group(1))
            sh_start = sh.start()
            sh_end = shot_hits[s_idx + 1].start() if s_idx + 1 < len(shot_hits) else len(seg_body)
            shots.append({"shot_id": sh_num, "text": seg_body[sh_start:sh_end].strip()})

        ref_images: List[Dict[str, Any]] = []
        subj_defs_m = re.search(
            r"\[subject_definitions\](.*?)(?:\[summary\]|\[retention_analysis\]|\[detailed_description\])",
            seg_body,
            re.DOTALL,
        )
        reg = asset_store.load_registry(project_dir, strict=False)
        media_idx = asset_media.index(project_dir)
        if subj_defs_m:
            defs_text = subj_defs_m.group(1)
            for slot_m in re.finditer(r"\bImage\s+(\d+)\s*=\s*([A-Za-z0-9_\-]+)", defs_text):
                slot_num = int(slot_m.group(1))
                code = slot_m.group(2).strip().upper()
                asset_info = asset_by_code.get(code)
                imgs = _resolve_code_media(project_dir, code, reg, media_idx)
                primary = next((im for im in imgs if im.get("video_ready")), None) or (
                    imgs[0] if imgs else None
                )
                ref_images.append(
                    {
                        "slot": f"Image {slot_num}",
                        "code": code,
                        "name": asset_info.get("name", code) if asset_info else code,
                        "role": asset_info.get("role", "") if asset_info else "",
                        "kind": asset_info.get("kind", "character") if asset_info else "character",
                        "file": primary["path"] if primary else "",
                        "video_ready": bool(primary and primary.get("video_ready")),
                        "image_url": primary["url"] if primary else "",
                        "images": imgs,
                    }
                )

        video_url = ""
        video_dir = os.path.join(project_dir, "deliver", "videos")
        for v_path in (
            os.path.join(video_dir, f"seg_{chapter:03d}_{seg_id:02d}.mp4"),
            os.path.join(video_dir, f"seg_{chapter}_{seg_id}.mp4"),
            os.path.join(video_dir, f"ep-{chapter:03d}_seg-{seg_id:02d}.mp4"),
            os.path.join(video_dir, f"ep{chapter}_seg{seg_id}.mp4"),
        ):
            if os.path.isfile(v_path):
                rel_v = os.path.relpath(v_path, project_dir).replace("\\", "/")
                video_url = f"/{rel_v}?v={int(os.path.getmtime(v_path))}"
                break

        summary = ""
        sum_m = re.search(r"\[summary\]\s*(.*?)(?:\[retention_analysis\]|\[detailed_description\])", seg_body, re.DOTALL)
        if sum_m:
            summary = sum_m.group(1).strip()

        desc = ""
        desc_m = re.search(r"\[detailed_description\]\s*(.*?)(?:\[overall_soundscape\]|$)", seg_body, re.DOTALL)
        if desc_m:
            desc = desc_m.group(1).strip()

        segments_out.append(
            {
                "segment_id": seg_id,
                "chapter": chapter,
                "duration_label": f"{duration_sec}s",
                "duration_sec": duration_sec,
                "shot_count": len(shots) or 1,
                "full_prompt": seg_body,
                "seedance_prompt": seedance_segments.get(seg_id, ""),
                "seedance_issues": [],
                "summary": summary,
                "detailed_description": desc,
                "prompt_state": "ready",
                "ref_images": ref_images,
                "video_url": video_url,
                "shots": shots,
            }
        )

    return segments_out


def segments_from_storyboard_json(project_dir: str, chapter: int) -> List[Dict[str, Any]]:
    """从真源 `storyboard/ch-NNN.json` 直接编译生成分段视图，不再二次正则反解析 Markdown。"""
    data = load_storyboard(project_dir, chapter)
    if not data:
        return []

    asset_map = asset_entry_map(project_dir)
    canonical = os.path.join(project_dir, "prompts", f"ch-{chapter:03d}.md")
    # 判鲜统一走 source_manifest v2（内容哈希 + asset_deps），mtime 不再参与判定；
    # manifest 无记录的存量项目只在 canonical 产物也缺失时才视为待编译（legacy 兜底）。
    manifest_status, _manifest_changed = source_manifest.status(project_dir, chapter)
    canonical_ready = os.path.isfile(canonical) and os.path.getsize(canonical) > 0
    prompts_outdated = manifest_status == "stale" or (
        manifest_status == "missing" and not canonical_ready
    )

    from studio_core import project_meta

    # 项目实际出片模型只读一次：段级 ref_plan 与 build_ref_plan 共用同一份
    target_model = str(project_meta.read(project_dir).get("video_model") or "seedance25")

    compiled_h3: Dict[int, str] = {}
    compiled_sd: Dict[int, str] = {}
    if not prompts_outdated:
        # 真源与编译投影同鲜时，直接从结构化 JSON 编译段级正文（单一 IR 链路，零 MD 正则解析）
        anchors = read_anchor_sections(project_dir)
        style = resolve_style_sentence(data, project_dir)
        style_zh = resolve_video_style_zh(project_dir) or _SEEDANCE_STYLE_FALLBACK
        fmt = resolve_project_format(project_dir)
        for seg in data.get("segments", []):
            if not isinstance(seg, dict):
                continue
            seg_id = seg.get("segment_id", 0)
            try:
                h3_body, _h3_issues = compile_h3_segment(
                    seg, anchors, style, asset_map, project_dir=project_dir,
                    chapter=chapter,
                )
                sd_body, _sd_issues = compile_seedance_segment(
                    seg, asset_map, project_dir, style_zh=style_zh, fmt=fmt,
                    ref_plan=resolve_segment_ref_plan(project_dir, chapter, int(seg_id or 1), target_model, data=data),
                    chapter=chapter,
                )
                if h3_body:
                    compiled_h3[seg_id] = h3_body
                if sd_body:
                    compiled_sd[seg_id] = sd_body
            except Exception:
                continue

    reg = asset_store.load_registry(project_dir, strict=False)
    media_idx = asset_media.index(project_dir)
    segments_out: List[Dict[str, Any]] = []
    for seg in data.get("segments", []):
        seg_id = seg.get("segment_id", 0)
        subjects = seg.get("subjects", [])
        ref_images: List[Dict[str, Any]] = []
        plan: Optional[Dict[str, Any]] = None
        if reg.looks and seg_id >= 1:
            try:
                needs = asset_timeline.derive_ref_needs(
                    project_dir, chapter, int(seg_id), storyboard=data, registry=reg, media_index=media_idx,
                    force_full_body_for_motion=_segment_force_full_body(reg, chapter, seg),
                )
                plan_obj = asset_media.build_ref_plan(
                    project_dir,
                    chapter,
                    int(seg_id),
                    target_model,
                    storyboard=data,
                    storyboard_seg=seg,
                    needs=needs,
                    registry=reg,
                    media_index=media_idx,
                )
                plan = plan_obj.model_dump(by_alias=True, mode="json")
            except asset_media.AssetMediaError:
                plan = None

        if plan and plan.get("slots"):
            for sl in plan["slots"]:
                uid = str(sl.get("look_uid") or "")
                lk = reg.looks.get(uid)
                ident = reg.identities.get(lk.entity_id) if lk else None
                file_rel = str(sl.get("file") or "")
                imgs = _resolve_code_media(project_dir, lk.look_id if lk else "", reg, media_idx, look_uid=uid)
                ref_images.append(
                    {
                        "slot": f"Image {sl.get('slot')}",
                        "slot_no": int(sl.get("slot") or 1),
                        "code": lk.look_id if lk else "",
                        "look_uid": uid or None,
                        "look_id": sl.get("look_id"),
                        "name": sl.get("name") or (ident.canonical_name if ident else uid),
                        "role": sl.get("role") or "",
                        "lineage": sl.get("lineage"),
                        "kind": ident.kind if ident else "character",
                        "file": file_rel,
                        "media_id": sl.get("media_id"),
                        "video_ready": bool(sl.get("video_ready")),
                        "image_url": _media_url(file_rel),
                        "images": imgs,
                    }
                )
        else:
            for s in subjects:
                code = str(s.get("look_id") or s.get("code") or "").strip().upper()
                look_uid = str(s.get("look_uid") or "")
                info = asset_map.get(code) or {}
                imgs = _resolve_code_media(project_dir, code, reg, media_idx, look_uid=look_uid)
                primary = next((im for im in imgs if im.get("video_ready")), None) or (
                    imgs[0] if imgs else None
                )
                ref_images.append(
                    {
                        "slot": f"Image {s.get('slot')}",
                        "code": code,
                        "look_uid": look_uid or None,
                        "name": s.get("name") or info.get("name", code),
                        "role": info.get("role", ""),
                        "kind": info.get("kind", "character"),
                        "file": primary["path"] if primary else "",
                        "video_ready": bool(primary and primary.get("video_ready")),
                        "image_url": primary["url"] if primary else "",
                        "images": imgs,
                    }
                )

        shots_out: List[Dict[str, Any]] = []
        for sh in seg.get("shots", []):
            shots_out.append(
                {
                    "local_id": sh.get("no"),
                    "header": f"{sh.get('size', '')}｜{sh.get('move', '')}｜{sh.get('dur_sec', 0):g}s".replace(
                        "｜0s", "s"
                    ),
                    "description": sh.get("action_cn", ""),
                    "dialogue": dialogue_plain_text([sh]),
                    "dur_sec": sh.get("dur_sec"),
                    "size": sh.get("size", ""),
                    "move": sh.get("move", ""),
                    "cast_overrides": list(sh.get("cast_overrides") or []),
                }
            )

        video_url = ""
        video_dir = os.path.join(project_dir, "deliver", "videos")
        for v_path in (
            os.path.join(video_dir, f"seg_{chapter:03d}_{seg_id:02d}.mp4"),
            os.path.join(video_dir, f"seg_{chapter}_{seg_id}.mp4"),
            os.path.join(video_dir, f"ep-{chapter:03d}_seg-{seg_id:02d}.mp4"),
            os.path.join(video_dir, f"ep{chapter}_seg{seg_id}.mp4"),
        ):
            if os.path.isfile(v_path):
                rel_v = os.path.relpath(v_path, project_dir).replace("\\", "/")
                video_url = f"/{rel_v}?v={int(os.path.getmtime(v_path))}"
                break

        override = seg.get("prompt_override")
        sd_override = seg.get("seedance_override")
        prompt_stale = prompts_outdated or not compiled_h3.get(seg_id)
        prompt_note = "；".join(seg.get("compile_issues", [])[:4])
        if prompt_stale and not prompt_note:
            prompt_note = "分镜草稿已更新，出片提示词待补齐字段与参考图后重新编译"
        segments_out.append(
            {
                "segment_id": seg_id,
                "chapter": chapter,
                "duration_label": f"{seg.get('duration_sec')}s",
                "duration_sec": seg.get("duration_sec"),
                "shot_count": len(shots_out) or 1,
                "full_prompt": override if override else compiled_h3.get(seg_id, ""),
                "seedance_prompt": sd_override if sd_override else compiled_sd.get(seg_id, ""),
                "seedance_issues": [],
                "summary": seg.get("summary_cn", ""),
                "detailed_description": seg.get("summary_cn", ""),
                "soundscape_cn": seg.get("soundscape_cn", ""),
                "music_cn": seg.get("music_cn", ""),
                "prompt_state": (
                    "modified"
                    if (override or sd_override)
                    else ("stale" if prompt_stale else "ready")
                ),
                "prompt_note": prompt_note,
                "frame_mode": seg.get("frame_mode") or "reference",
                "subjects": list(subjects),
                "ref_images": ref_images,
                "video_url": video_url,
                "shots": shots_out,
            }
        )

    return segments_out


def get_h3_segments_response(project_dir: str, chapter: int) -> Dict[str, Any]:
    """获取分段工作坊所需的标准响应格式。真源（storyboard JSON）优先，无真源走 legacy 解析。"""
    if load_storyboard(project_dir, chapter):
        segments = segments_from_storyboard_json(project_dir, chapter)
        return {
            "ok": True,
            "chapter": chapter,
            "segments": segments,
            "count": len(segments),
            "total_shots": sum(s["shot_count"] for s in segments),
            "total_sec": sum(s.get("duration_sec") or 0 for s in segments),
            "source": "storyboard_json",
        }

    prompt_file = find_prompt_file(project_dir, chapter)
    if not prompt_file:
        return {
            "ok": True,
            "chapter": chapter,
            "segments": [],
            "count": 0,
            "total_shots": 0,
            "total_sec": 0,
            "message": "未找到提示词文件，请先点击【编译镜头提示词】",
        }

    with open(prompt_file, "r", encoding="utf-8") as f:
        text = f.read()

    segments = parse_prompt_text_to_segments(text, chapter, project_dir)
    total_shots = sum(s["shot_count"] for s in segments)
    total_sec = sum(s["duration_sec"] for s in segments)

    return {
        "ok": True,
        "chapter": chapter,
        "segments": segments,
        "count": len(segments),
        "total_shots": total_shots,
        "total_sec": total_sec,
        "source": "legacy_parse",
    }
