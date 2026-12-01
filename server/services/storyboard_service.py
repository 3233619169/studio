"""Storyboard generation, validation and transactional publication use cases."""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from studio_core import asset_codes, asset_store, fsio, source_manifest, video_model
from studio_core.asset_manager import list_assets
from studio_core.compilers import (
    ensure_chapter_ref_plans,
    find_prompt_file,
    resolve_segment_ref_plan,
)
from studio_core.shot_planner import SHOT_MAX, SHOT_MIN, plan_groups
from studio_core.storyboard_compiler import (
    STORYBOARD_VERSION,
    batch_coverage_gate,
    chapter_card_sys_prompt,
    compile_chapter_seedance,
    compile_chapter_text,
    load_storyboard,
    parse_storyboard_card,
    prompt_override_issues,
    require_valid_storyboard_source,
    resolve_speaker_codes,
    seg_duration_range_for,
    segment_card_sys_prompt,
    split_oversized_segments,
    storyboard_business_issues,
    storyboard_path,
    validate_compiled_text,
)

logger = logging.getLogger("storyboard")


def find_script_text(project_dir: str, chapter: int) -> str:
    """Return the first non-empty script candidate in canonical order."""
    candidates = [
        os.path.join(project_dir, "scripts", f"ch-{chapter:03d}.md"),
        os.path.join(project_dir, "scripts", f"ch-{chapter}.md"),
        os.path.join(project_dir, ".studio", "script-drafts", f"ch-{chapter:03d}.md"),
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            try:
                with open(candidate, "r", encoding="utf-8") as handle:
                    text = handle.read().strip()
                if text:
                    return text
            except Exception:
                pass
    return ""


def signals_for(target_dir: str, chapter: int) -> List[str]:
    try:
        from server.core import signals

        return signals.active(signals.detect(target_dir, chapter))
    except Exception:
        return []


def record_rule_usage(
    target_dir: str,
    chapter: int,
    stage: str,
    gate: str,
    system_prompt: str,
    signals: Optional[List[str]],
    job_id: Optional[str] = None,
) -> None:
    """Record only rule ids/hashes for the prompt actually used by this job."""
    try:
        from server.core import studio_rules

        studio_rules.record_prompt(
            target_dir,
            chapter,
            stage,
            gate,
            "storyboard_card_director",
            system_prompt,
            signals=signals or [],
            job_id=job_id,
        )
    except Exception as exc:
        logger.warning("rule_usage 记录失败（不阻断生成）: %s", exc)


def chapter_card_system_prompt(
    target_dir: Optional[str] = None, signals: Optional[List[str]] = None
) -> str:
    if target_dir:
        try:
            from server.core.prompt_registry import prompt_registry

            rendered = prompt_registry.render_prompt_ex(
                "storyboard_card_director",
                {},
                target_dir,
                target="storyboard_card_director",
                signals=signals or [],
            )
            if rendered.get("system"):
                return rendered["system"]
        except Exception:
            pass
    return chapter_card_sys_prompt(project_dir=target_dir)


def segment_card_system_prompt(
    seg_id: int, target_dir: Optional[str] = None, signals: Optional[List[str]] = None
) -> str:
    if target_dir:
        try:
            from server.core.prompt_registry import prompt_registry

            rendered = prompt_registry.render_prompt_ex(
                "segment_card_refine",
                {},
                target_dir,
                target="storyboard_card_director",
                signals=signals or [],
            )
            if rendered.get("system"):
                return rendered["system"]
        except Exception:
            pass
    return segment_card_sys_prompt(seg_id, project_dir=target_dir)


def segment_card_user_prompt(
    seg_id: int,
    script_text: str,
    assets_hint: str,
    current_ref: str,
    target_dir: Optional[str] = None,
) -> str:
    if target_dir:
        try:
            from server.core.prompt_registry import prompt_registry

            _system, user_prompt = prompt_registry.render_prompt(
                "segment_card_refine",
                {
                    "script_text": (script_text[:1200] if script_text else "主角遭遇关键剧情转折"),
                    "assets_hint": assets_hint,
                    "current_ref": (current_ref[:900] if current_ref else ""),
                },
                project_dir=target_dir,
            )
            if user_prompt:
                return user_prompt
        except Exception:
            pass
    parts = [f"【剧本剧情参考】\n{script_text[:1200] if script_text else '主角遭遇关键剧情转折'}\n"]
    if assets_hint:
        parts.append(f"【可用资产库】\n{assets_hint}\n")
    if current_ref:
        parts.append(
            f"【上一版分镜（请在此基础上进行镜头升级，强化运镜张力与冲突）】\n{current_ref[:900]}\n"
        )
    parts.append(f"请立即重新生成第 {seg_id} 段的全新中文分镜卡：")
    return "\n".join(parts)


def seg_card_reference_text(target_dir: str, chapter: int, seg_id: int) -> str:
    """Return the current Chinese card, falling back to a legacy protocol block."""
    data = load_storyboard(target_dir, chapter)
    if data:
        segment = next((s for s in data.get("segments", []) if s.get("segment_id") == seg_id), None)
        if segment:
            lines = [f"【概括】 {segment.get('summary_cn', '')}"]
            for shot in segment.get("shots", []):
                lines.append(
                    f"【镜 {shot.get('no')}】 {shot.get('size')}｜{shot.get('move')}｜{shot.get('dur_sec'):g}s"
                )
                if shot.get("action_cn"):
                    lines.append(f"画面：{shot['action_cn']}")
                for dialogue in shot.get("dialogue", []):
                    label = {"inner": "心声", "voiceover": "画外音"}.get(dialogue.get("mode"), "")
                    head = (
                        f"{dialogue.get('speaker')}（{label}）"
                        if label
                        else dialogue.get("speaker", "")
                    )
                    lines.append(f"台词 {head}：{dialogue.get('line', '')}")
            return "\n".join(lines)
    prompt_file = find_prompt_file(target_dir, chapter)
    if prompt_file and os.path.isfile(prompt_file):
        try:
            with open(prompt_file, "r", encoding="utf-8") as handle:
                full_text = handle.read()
            match = re.search(
                rf"(?m)^##?\s*段\s+{seg_id}\s*[·:：]\s*\d+\s*s\s*$.*?(?=(?:^##?\s*段\s+\d+\s*[·:：]\s*\d+\s*s\s*$)|\Z)",
                full_text,
                re.DOTALL,
            )
            if match:
                return match.group(0).strip()
        except Exception:
            pass
    return ""


def card_output_usable(data: Optional[Dict[str, Any]]) -> bool:
    """Require at least one segment and at least one shot across the result."""
    return bool(data and data.get("segments")) and any(s.get("shots") for s in data["segments"])


def _name_by_code(project_dir: str) -> Dict[str, str]:
    return {a.get("code", ""): a.get("name", "") for a in list_assets(project_dir) if a.get("code")}


def make_batch_validator(
    target_dir: str, chapter: int, project_dir: Optional[str] = None
) -> Callable[[str], Tuple[bool, List[str]]]:
    """Build the structured-LLM batch validator and its produced-count state."""
    name_map = _name_by_code(target_dir)
    parse_dir = project_dir or target_dir
    produced = {"count": 0}

    def validate_fn(raw: str) -> Tuple[bool, List[str]]:
        validate_fn.batch_data = None
        try:
            data, parse_issues = parse_storyboard_card(
                raw,
                chapter,
                name_map,
                project_dir=parse_dir,
                is_final=bool(getattr(validate_fn, "batch_is_final", False)),
            )
        except Exception as exc:
            return False, [f"ERROR: 分镜卡解析异常: {exc}"]
        if not card_output_usable(data):
            return False, list(parse_issues) + ["ERROR: 分镜卡没有任何段"]
        if any(issue.startswith("ERROR:") for issue in parse_issues):
            return False, list(parse_issues)
        business_issues = storyboard_business_issues(data, parse_dir, stage="authoring")
        if business_issues:
            return False, list(parse_issues) + business_issues
        gate = batch_coverage_gate(data, validate_fn.batch_script, parse_dir)
        gate_messages = [f"{level}: {message}" for level, message in gate]
        if any(level == "ERROR" for level, _ in gate):
            return False, gate_messages + list(parse_issues)
        produced["count"] += len((data or {}).get("segments") or [])
        validate_fn.batch_data = data
        return True, gate_messages + list(parse_issues)

    validate_fn.batch_data = None
    validate_fn.batch_script = ""
    validate_fn.batch_produced = produced
    return validate_fn


def validate_segment_card(
    target_dir: str, chapter: int, seg_id: int, card_text: str
) -> Tuple[bool, List[str], Optional[Dict[str, Any]]]:
    """Validate one card without writing, returning its normalized segment."""
    current = load_storyboard(target_dir, chapter) or {}
    current_segments = current.get("segments") or []
    last_segment_id = max(
        (int(s.get("segment_id") or 0) for s in current_segments if isinstance(s, dict)),
        default=seg_id,
    )
    try:
        parsed, issues = parse_storyboard_card(
            card_text,
            chapter,
            _name_by_code(target_dir),
            project_dir=target_dir,
            is_final=(seg_id == last_segment_id),
        )
    except Exception as exc:
        return False, [f"ERROR: 分镜卡解析异常: {exc}"], None
    segment_list = (parsed or {}).get("segments", [])
    new_segment = next((s for s in segment_list if s.get("segment_id") == seg_id), None) or (
        segment_list[0] if segment_list else None
    )
    if not new_segment or not new_segment.get("shots"):
        return (
            False,
            list(issues) + [f"ERROR: 第 {seg_id} 段输出未按中文分镜卡格式解析成功"],
            None,
        )
    if any(issue.startswith("ERROR:") for issue in issues):
        return False, list(issues), None
    business_issues = storyboard_business_issues(
        {"segments": [new_segment]}, target_dir, stage="authoring"
    )
    if business_issues:
        return False, list(issues) + business_issues, None
    new_segment["segment_id"] = seg_id
    new_segment["prompt_override"] = None
    new_segment["seedance_override"] = None
    return True, list(issues), new_segment


def build_fallback_storyboard_text(
    script_text: str,
    chapter: int,
    assets: List[Dict[str, Any]],
    video_model_value: Optional[str] = None,
) -> str:
    """Build the legacy protocol text used only by unmigrated projects."""
    chr_assets = [a for a in assets if a.get("kind") == "character"]
    scn_assets = [a for a in assets if a.get("kind") == "scene"]

    c1 = chr_assets[0]["code"] if chr_assets else "CHR-001"
    c1_name = chr_assets[0].get("name", "主角") if chr_assets else "主角"
    c2 = chr_assets[1]["code"] if len(chr_assets) > 1 else (chr_assets[0]["code"] if chr_assets else "CHR-002")
    c2_name = chr_assets[1].get("name", "配角") if len(chr_assets) > 1 else (chr_assets[0].get("name", "配角") if chr_assets else "配角")
    s1 = scn_assets[0]["code"] if scn_assets else "SCN-001"
    s1_name = scn_assets[0].get("name", "主场景") if scn_assets else "主场景"

    shot_blocks = re.findall(
        r"(?:【镜\s*\d+】|\[Shot\s*\d+\])(.*?)(?=(?:【镜\s*\d+】|\[Shot\s*\d+\]|$))",
        script_text,
        re.DOTALL,
    )

    segments_raw = []
    if shot_blocks:
        chunk_size = 4
        for idx in range(0, len(shot_blocks), chunk_size):
            segments_raw.append(shot_blocks[idx:idx + chunk_size])
    else:
        lines = [ln.strip() for ln in script_text.splitlines() if ln.strip() and not ln.startswith("#")]
        chunk_size = max(2, len(lines) // 4) or 2
        for idx in range(0, len(lines), chunk_size):
            segments_raw.append(lines[idx:idx + chunk_size])

    if not segments_raw:
        segments_raw = [
            ["开场环境渲染与人物登场"],
            ["核心冲突爆发与对话对峙"],
            ["危机加剧与情绪高潮"],
            ["章末悬念与转折反转"],
        ]

    out_lines = []
    rule = video_model.segment_rule(video_model_value)
    duration = int(rule.target_seconds or rule.preferred_min_seconds)
    for s_idx, segment in enumerate(segments_raw[:6], 1):
        out_lines.append(f"## 段 {s_idx} · {duration}s\n")
        out_lines.append("[subject_definitions]")
        out_lines.append(f"Image 1 = {c1} ({c1_name})")
        if c2 != c1:
            out_lines.append(f"Image 2 = {c2} ({c2_name})")
        out_lines.append(f"Image 3 = {s1} ({s1_name})\n")

        out_lines.append("[summary]")
        summary_text = f"第 {s_idx} 幕：围绕剧情展开交锋，视听紧凑呈现冲突与反转。"
        out_lines.append(summary_text + "\n")

        out_lines.append("[detailed_description]")
        for sh_idx, sh_content in enumerate(segment[:4], 1):
            clean_sh = sh_content.strip()
            sh_size = "中景" if sh_idx % 2 == 1 else "特写"
            sh_move = "缓推" if sh_idx % 2 == 1 else "固定"
            out_lines.append(f"[Shot {sh_idx}] {sh_size} {sh_move} {duration // max(1, len(segment[:4]))}s")
            desc_text = clean_sh[:120] if clean_sh else "神色肃穆，动作张力十足。"
            out_lines.append(f"画面聚焦 Image 1 与 Image 2，{desc_text}")
            out_lines.append(f"<d> {c1_name}：绝不退让半步！\n")

        out_lines.append("[overall_soundscape]")
        out_lines.append("环境音肃穆回荡，脚步声与动作声效清脆有力。\n")

        out_lines.append("[non_diegetic_music]")
        out_lines.append("节奏紧凑的管弦乐推进，在关键动作节点出现重音卡点。\n")

        out_lines.append("\n")

    return "\n".join(out_lines)


_SCRIPT_SHOT_RE = re.compile(r"【镜\s*(\d+)\s*】(.*)$")
_SCRIPT_ACTION_RE = re.compile(r"【动作】([^\n]*)")
_SCRIPT_LINE_RE = re.compile(r"(?:（(画外音|心声)）)?([\u4e00-\u9fa5A-Za-z0-9_·]{1,12})[:：]([^\n]+)")


def _parse_shot_head(rest: str) -> Optional[Tuple[str, str, float]]:
    """Parse both official pipe-delimited and legacy whitespace shot headers."""
    rest = rest.strip()
    match = re.match(r"([^｜|\n]*?)\s*[｜|]\s*([^｜|\n]*?)\s*[｜|]\s*([\d.]+)\s*s", rest)
    if match:
        return (
            match.group(1).strip() or "中景",
            match.group(2).strip() or "固定机位",
            float(match.group(3)),
        )
    tokens = rest.split()
    if tokens:
        duration_match = re.fullmatch(r"([\d.]+)\s*s?", tokens[-1])
        if duration_match and len(tokens) >= 2:
            return tokens[0], tokens[1], float(duration_match.group(1))
        if duration_match and len(tokens) == 1:
            return "中景", "固定机位", float(duration_match.group(1))
    return None


def _resolve_fallback_subject(
    asset: Optional[Dict[str, Any]],
    slot: int,
    default_code: str,
    default_name: str,
    reg: Any = None,
) -> Dict[str, Any]:
    raw_code = str(
        (asset or {}).get("look_id") or (asset or {}).get("code") or default_code
    ).strip().upper()
    base_code = default_code
    try:
        _normalized, base_code, _kind, _variant = asset_codes.normalize(raw_code)
    except ValueError:
        pass
    entity_id = str((asset or {}).get("entity_id") or "").strip()
    look_uid = str((asset or {}).get("look_uid") or "").strip() or None
    look_id = str((asset or {}).get("look_id") or raw_code or default_code).strip().upper()
    name = str((asset or {}).get("name") or default_name)

    if reg is not None and getattr(reg, "identities", None):
        identity = reg.identities.get(entity_id) if entity_id else None
        if identity is None:
            identity = next(
                (
                    item
                    for item in reg.identities.values()
                    if item.status == "active" and not item.merged_into and item.base_code.upper() == base_code
                ),
                None,
            )
        if identity is not None:
            entity_id = identity.entity_id
            base_look = next(
                (
                    look
                    for look in reg.looks.values()
                    if look.entity_id == identity.entity_id
                    and look.variant_type == "base"
                    and look.status != "retired"
                ),
                None,
            ) or next((look for look in reg.looks.values() if look.entity_id == identity.entity_id), None)
            if base_look is not None:
                look_uid = base_look.uid
                look_id = base_look.look_id
            else:
                look_id = identity.base_code
            if not (asset or {}).get("name"):
                name = identity.canonical_name
    if not entity_id:
        entity_id = (
            asset_codes.entity_id_for(base_code)
            if asset_codes.BASE_RE.fullmatch(base_code)
            else f"ENT-{base_code}"
        )

    return {
        "slot": slot,
        "entity_id": entity_id,
        "look_uid": look_uid,
        "look_id": look_id,
        "name": name,
        "casting_evidence": {"source": "fallback"},
    }


def build_fallback_storyboard_json(
    script_text: str,
    chapter: int,
    assets: List[Dict[str, Any]],
    seg_lo: Optional[float] = None,
    seg_hi: Optional[float] = None,
    seg_id_offset: int = 0,
    *,
    is_final: bool = True,
    video_model_value: Optional[str] = None,
    project_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Deterministically derive Chinese storyboard cards from script shot lines."""
    if seg_lo is None or seg_hi is None:
        seg_lo, seg_hi = video_model.segment_dur_range(None)
    registry = asset_store.load_registry(project_dir) if project_dir else None
    chr_assets = [a for a in assets if a.get("kind") == "character"]
    scn_assets = [a for a in assets if a.get("kind") == "scene"]
    subjects = [
        _resolve_fallback_subject(
            chr_assets[0] if chr_assets else None, 1, "CHR-001", "主角", reg=registry
        )
    ]
    if scn_assets:
        subjects.append(
            _resolve_fallback_subject(scn_assets[0], 2, "SCN-001", "", reg=registry)
        )

    shots: List[Dict[str, Any]] = []
    current_shot: Optional[Dict[str, Any]] = None
    for line in (script_text or "").splitlines():
        match = _SCRIPT_SHOT_RE.search(line)
        if match:
            head = _parse_shot_head(match.group(2))
            if head:
                size, move, duration = head
                current_shot = {
                    "no": len(shots) + 1,
                    "size": size,
                    "move": move,
                    "dur_sec": duration,
                    "action_cn": "",
                    "action_en": "",
                    "dialogue": [],
                    "cast_overrides": [],
                }
                shots.append(current_shot)
            continue
        match = _SCRIPT_ACTION_RE.search(line)
        if match and current_shot is not None:
            current_shot["action_cn"] = match.group(1).strip()
            continue
        match = _SCRIPT_LINE_RE.search(line)
        if match and current_shot is not None:
            current_shot["dialogue"].append(
                {
                    "speaker": match.group(2).strip(),
                    "speaker_code": None,
                    "mode": (
                        "voiceover"
                        if match.group(1) == "画外音"
                        else ("inner" if match.group(1) == "心声" else "on_screen")
                    ),
                    "line": match.group(3).strip(),
                }
            )
            continue
        stripped = line.strip()
        if stripped and not stripped.startswith("【") and current_shot is not None:
            current_shot["action_cn"] = (current_shot["action_cn"] + " " + stripped).strip()

    if not shots:
        shots = [
            {
                "no": index,
                "size": "中景",
                "move": "缓推",
                "dur_sec": 3.0,
                "action_cn": "主角登场，遭遇关键剧情转折，情绪推向冲突高点。",
                "action_en": "",
                "dialogue": [],
                "cast_overrides": [],
            }
            for index in range(1, 6)
        ]

    def segment_summary(chunk_shots: List[Dict[str, Any]]) -> str:
        first = (chunk_shots[0].get("action_cn") or "").strip()
        return (first[:32] + "…") if len(first) > 32 else (first or "剧情按剧本镜头推进")

    rule = video_model.segment_rule(video_model_value)
    if rule.target_seconds is not None:
        plan_shots = [
            {"no": shot["no"], "place": "", "dur": float(shot["dur_sec"]),
             "action": shot.get("action_cn", ""), "lines": []}
            for shot in shots
        ]
        groups, plan_notes, plan_error = plan_groups(
            plan_shots, video_model=video_model_value, allow_short_final=is_final
        )
        if not plan_error:
            source_by_no = {shot["no"]: shot for shot in shots}
            segments: List[Dict[str, Any]] = []
            for group in groups:
                chunk = []
                for planned in group:
                    copied = dict(source_by_no[planned["no"]])
                    copied["dur_sec"] = planned["dur"]
                    chunk.append(copied)
                segments.append(
                    {
                        "segment_id": len(segments) + 1 + seg_id_offset,
                        "duration_sec": int(round(sum(shot["dur_sec"] for shot in chunk))),
                        "frame_mode": "reference",
                        "summary_cn": segment_summary(chunk),
                        "summary_en": "",
                        "subjects": [dict(subject) for subject in subjects],
                        "shots": chunk,
                        "soundscape_cn": "",
                        "soundscape_en": "",
                        "music_cn": "",
                        "music_en": "",
                        "compile_issues": [],
                        "prompt_override": None,
                        "seedance_override": None,
                    }
                )
            return {
                "version": 1,
                "chapter": chapter,
                "style_en": "",
                "segments": segments,
                "issues": ["WARN: " + note for note in plan_notes],
            }
        return {
            "version": 1,
            "chapter": chapter,
            "style_en": "",
            "segments": [],
            "issues": ["ERROR: " + plan_error],
        }

    segments = []
    chunk: List[Dict[str, Any]] = []
    for shot in shots:
        chunk.append(shot)
        total = sum(item["dur_sec"] for item in chunk)
        if len(chunk) >= 3 or total >= 12:
            segment_id = len(segments) + 1 + seg_id_offset
            segments.append(
                {
                    "segment_id": segment_id,
                    "duration_sec": int(min(int(seg_hi), max(int(seg_lo), round(total)))),
                    "frame_mode": "reference",
                    "summary_cn": segment_summary(chunk),
                    "summary_en": "",
                    "subjects": [dict(subject) for subject in subjects],
                    "shots": chunk,
                    "soundscape_cn": "",
                    "soundscape_en": "",
                    "music_cn": "",
                    "music_en": "",
                    "compile_issues": [],
                    "prompt_override": None,
                    "seedance_override": None,
                }
            )
            chunk = []
    if chunk:
        segment_id = len(segments) + 1 + seg_id_offset
        segments.append(
            {
                "segment_id": segment_id,
                "duration_sec": int(
                    min(int(seg_hi), max(int(seg_lo), round(sum(item["dur_sec"] for item in chunk))))
                ),
                "frame_mode": "reference",
                "summary_cn": segment_summary(chunk),
                "summary_en": "",
                "subjects": [dict(subject) for subject in subjects],
                "shots": chunk,
                "soundscape_cn": "",
                "soundscape_en": "",
                "music_cn": "",
                "music_en": "",
                "compile_issues": [],
                "prompt_override": None,
                "seedance_override": None,
            }
        )

    return {"version": 1, "chapter": chapter, "style_en": "", "segments": segments}


def _source_payload(
    target_dir: str, chapter: int, data: Dict[str, Any], model: Optional[str], stage: str
) -> Dict[str, Any]:
    require_valid_storyboard_source(data, target_dir, stage=stage)
    payload = dict(data)
    payload.setdefault("version", STORYBOARD_VERSION)
    payload.pop("ep", None)
    payload["chapter"] = chapter
    payload["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    if model:
        payload["model"] = model
    return payload


def save_source(
    target_dir: str,
    chapter: int,
    data: Dict[str, Any],
    model: Optional[str] = None,
    *,
    stage: str = "delivery",
    commit_manifest: bool = False,
) -> str:
    """真源落盘。默认不提交 source_manifest（草稿保存需保留旧清单让交付门禁判 stale）；
    手改稿保存（override 轨）传 commit_manifest=True，与 publish_artifacts 同口径提交清单。"""
    path = storyboard_path(target_dir, chapter)
    payload = _source_payload(target_dir, chapter, data, model, stage)
    with fsio.transaction(target_dir) as tx:
        fsio.write_atomic(path, json.dumps(payload, ensure_ascii=False, indent=1))
        if commit_manifest:
            tx.flush()
            source_manifest.write(target_dir, chapter, "storyboard")
    return path


def publish_artifacts(
    target_dir: str,
    chapter: int,
    data: Dict[str, Any],
    h3_text: str,
    seedance_text: str,
    model: Optional[str] = None,
    *,
    write_source: bool = True,
) -> None:
    """Publish all primary and dependent files or restore the previous complete set."""
    writes: Dict[str, str] = {
        os.path.join(target_dir, "prompts", f"ch-{chapter:03d}.md"): h3_text,
        os.path.join(target_dir, "h3", f"h3-prompts-ch{chapter}.md"): h3_text,
        os.path.join(target_dir, "prompts", f"ch-{chapter:03d}.seedance.md"): seedance_text,
    }
    source_payload = _source_payload(target_dir, chapter, data, model, "delivery") if write_source else None
    with fsio.transaction(target_dir) as tx:
        if source_payload is not None:
            # Source first, derived prompts last: freshness checks use mtime ordering.
            fsio.write_atomic(
                storyboard_path(target_dir, chapter),
                json.dumps(source_payload, ensure_ascii=False, indent=1),
            )
        for path, text in writes.items():
            fsio.write_atomic(path, text)
        tx.flush()
        # Dependencies write through fsio and are staged until transaction exit.
        source_manifest.write(target_dir, chapter, "storyboard")
        ensure_chapter_ref_plans(target_dir, data, write=True)


def save_prompts(target_dir: str, chapter: int, text: str) -> str:
    prompt_file = os.path.join(target_dir, "prompts", f"ch-{chapter:03d}.md")
    h3_file = os.path.join(target_dir, "h3", f"h3-prompts-ch{chapter}.md")
    with fsio.transaction(target_dir) as tx:
        fsio.write_atomic(prompt_file, text)
        fsio.write_atomic(h3_file, text)
        tx.flush()
        source_manifest.write(target_dir, chapter, "storyboard")
    return prompt_file


def save_seedance(target_dir: str, chapter: int, text: str) -> str:
    path = os.path.join(target_dir, "prompts", f"ch-{chapter:03d}.seedance.md")
    with fsio.transaction(target_dir):
        fsio.write_atomic(path, text)
    return path


def compile_candidate(
    target_dir: str,
    chapter: int,
    data: Dict[str, Any],
    model: Optional[str] = None,
    *,
    authoring: bool = False,
) -> Tuple[Dict[str, Any], str, str, List[str], List[Tuple[str, str]]]:
    resolve_speaker_codes(data, target_dir)
    data, split_issues = split_oversized_segments(data, target_dir)
    split_errors = [issue for issue in split_issues if issue.startswith("ERROR:")]
    if split_errors:
        raise ValueError("；".join(split_errors))
    if authoring:
        delivery_issues = storyboard_business_issues(data, target_dir)
        if delivery_issues:
            notes = ["WARN: 分镜草稿已保存；补齐出片字段与参考图后可重新编译"]
            notes.extend("WARN: " + issue.removeprefix("ERROR: ") for issue in delivery_issues)
            return data, "", "", split_issues + notes, []
    h3_text, compile_issues = compile_chapter_text(data, target_dir)
    # 逐段预取参考槽计划（项目实际出片模型），整章一次传入 Seedance 编译
    seedance_target_model = video_model.read_video_model(target_dir)
    seedance_ref_plans = {
        int(seg.get("segment_id") or 1): resolve_segment_ref_plan(
            target_dir, int(data.get("chapter") or 1), int(seg.get("segment_id") or 1),
            seedance_target_model, data=data,
        )
        for seg in data.get("segments", [])
        if isinstance(seg, dict)
    }
    seedance_text = compile_chapter_seedance(data, target_dir, ref_plans=seedance_ref_plans)
    validate_issues = validate_compiled_text(h3_text, project_dir=target_dir)
    seedance_issues = [
        ("ERROR", issue.removeprefix("ERROR: "))
        for issue in prompt_override_issues(seedance_text, "Seedance 编译产物")
    ]
    blockers = [issue for issue in compile_issues if issue.startswith("ERROR:")]
    blockers.extend(
        f"{level}: {message}"
        for level, message in validate_issues + seedance_issues
        if level in ("ERROR", "FAIL")
    )
    if blockers:
        raise ValueError("；".join(blockers))
    return data, h3_text, seedance_text, split_issues + compile_issues, validate_issues


def persist_chapter(
    target_dir: str,
    chapter: int,
    data: Dict[str, Any],
    model: Optional[str] = None,
) -> Tuple[List[str], List[Tuple[str, str]], bool]:
    """Save authoring source; publish bilingual prompts only when delivery-ready."""
    data, h3_text, seedance_text, compile_issues, validate_issues = compile_candidate(
        target_dir, chapter, data, model=model, authoring=True
    )
    recompiled = bool(h3_text)
    if recompiled:
        publish_artifacts(target_dir, chapter, data, h3_text, seedance_text, model=model)
    else:
        for segment in data.get("segments", []):
            if isinstance(segment, dict):
                segment["compile_issues"] = compile_issues[:4]
        save_source(target_dir, chapter, data, model=model, stage="authoring")
        # Keep an older manifest so changed source naturally makes delivery stale.
    return compile_issues, validate_issues, recompiled


def recompile_segment(
    target_dir: str,
    chapter: int,
    seg_id: int,
    data: Dict[str, Any],
    model: Optional[str] = None,
) -> Tuple[List[str], List[Tuple[str, str]], bool]:
    if not any(segment.get("segment_id") == seg_id for segment in data.get("segments", [])):
        raise ValueError(f"真源里没有段 {seg_id}")
    return persist_chapter(target_dir, chapter, data, model=model)


def persist_regenerated_segment(
    target_dir: str,
    chapter: int,
    seg_id: int,
    new_segment: Dict[str, Any],
    model: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[str], bool]:
    """Replace one validated segment and persist the complete chapter atomically."""
    data = load_storyboard(target_dir, chapter)
    if not data:
        data = build_fallback_storyboard_json(
            find_script_text(target_dir, chapter),
            chapter,
            list_assets(target_dir),
            video_model_value=video_model.read_video_model(target_dir),
            project_dir=target_dir,
        )
    segments = [s for s in data.get("segments", []) if s.get("segment_id") != seg_id]
    segments.append(new_segment)
    segments.sort(key=lambda s: s.get("segment_id") or 0)
    data["segments"] = segments

    resolve_speaker_codes(data, target_dir)
    compile_issues, validate_issues, recompiled = recompile_segment(
        target_dir, chapter, seg_id, data, model=model
    )
    return data, compile_issues + [f"{level}: {message}" for level, message in validate_issues], recompiled


def apply_regenerated_segment_card(
    target_dir: str,
    chapter: int,
    seg_id: int,
    card_text: str,
    model: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], List[str], bool]:
    """Validate first, then persist once; rejection never writes artifacts."""
    ok, issues, new_segment = validate_segment_card(target_dir, chapter, seg_id, card_text)
    if not ok or new_segment is None:
        return None, issues, False
    data, persist_issues, recompiled = persist_regenerated_segment(
        target_dir, chapter, seg_id, new_segment, model=model
    )
    return data, issues + persist_issues, recompiled


def ensure_compile_chapter(target_dir: str, chapter: int) -> Dict[str, Any]:
    """Compile existing source, or derive a deterministic source from the script."""
    data = load_storyboard(target_dir, chapter)
    if not data:
        script_text = find_script_text(target_dir, chapter)
        data = build_fallback_storyboard_json(
            script_text,
            chapter,
            list_assets(target_dir),
            video_model_value=video_model.read_video_model(target_dir),
            project_dir=target_dir,
        )
    data, h3_text, seedance_text, issues, _validate = compile_candidate(target_dir, chapter, data)
    publish_artifacts(target_dir, chapter, data, h3_text, seedance_text)
    return {"data": data, "issues": issues}
