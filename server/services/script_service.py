"""Script draft persistence and generation-support use cases."""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, List, Optional

from server.config import StudioConfig
from server.core import script_state
from server.services.errors import ServiceError
from studio_core import asset_list, chapter_budget, continuity_ledger, fsio, llm_trace

logger = logging.getLogger("studio.script")

# Includes thinking, validation retries and overflow upgrades. The runner and the
# HTTP compatibility surface share this transport-neutral budget.
SCRIPT_STREAM_TOTAL_TIMEOUT: float = float(os.environ.get("STUDIO_SCRIPT_TOTAL_TIMEOUT", "1800"))


def find_script_path(project_dir: str, chapter: int) -> Optional[str]:
    candidates = [
        os.path.join(project_dir, "scripts", f"ch-{chapter:03d}.md"),
        os.path.join(project_dir, "scripts", f"ch-{chapter}.md"),
        os.path.join(project_dir, ".studio", "script-drafts", f"ch-{chapter:03d}.md"),
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return None


def load_source_slice(target_dir: str, chapter: int) -> str:
    """本章原文切片：chapters/ch-NNN.txt 全文优先，缺失回退原著全文前 3500 字，都没有返回空串。"""
    ch_file = os.path.join(target_dir, "chapters", f"ch-{chapter:03d}.txt")
    if os.path.isfile(ch_file):
        with open(ch_file, "r", encoding="utf-8") as f:
            return f.read()
    full_source = os.path.join(target_dir, "00-原著全文.txt")
    if os.path.isfile(full_source):
        with open(full_source, "r", encoding="utf-8") as f:
            return f.read()[:3500]
    return ""


def backup_script_before_write(project_dir: str, chapter: int) -> None:
    """Back up an existing final script before generation replaces it."""
    out_file = os.path.join(project_dir, "scripts", f"ch-{chapter:03d}.md")
    if not os.path.isfile(out_file):
        return
    try:
        versions_dir = os.path.join(project_dir, "deliver", ".versions", f"ch-{chapter:03d}")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        with open(out_file, "rb") as handle:
            fsio.write_bytes_atomic(
                os.path.join(versions_dir, f"ch-{chapter:03d}.md.scriptgen.{stamp}"), handle.read()
            )
    except Exception as exc:
        logger.warning("第 %d 章旧稿备份失败（不阻断生成）: %s", chapter, exc)


def _load_chapter_plan_item(project_dir: str, chapter: int) -> Dict[str, Any]:
    """Return the matching chapter card, or an empty mapping when unavailable."""
    plan_path = os.path.join(project_dir, "chapter_plan.json")
    if not os.path.isfile(plan_path):
        return {}
    try:
        with open(plan_path, "r", encoding="utf-8") as handle:
            plan = json.load(handle)
    except (OSError, ValueError):
        return {}
    for row in ((plan or {}).get("chapters") or []):
        if not isinstance(row, dict):
            continue
        try:
            if int(row.get("chapter") or 0) == int(chapter):
                return row
        except (TypeError, ValueError):
            continue
    return {}


def chapter_target_seconds(project_dir: str, chapter: int, source_chars: int = 0) -> float:
    """Resolve the chapter duration through the shared chapter-budget truth source."""
    plan_path = os.path.join(project_dir, "chapter_plan.json")
    if os.path.isfile(plan_path):
        try:
            with open(plan_path, "r", encoding="utf-8") as handle:
                plan = json.load(handle)
        except (OSError, ValueError):
            plan = {}
        if isinstance(plan, dict) and plan.get("chapters"):
            return float(chapter_budget.target_seconds_for(plan, chapter))
    return float(chapter_budget.seconds_for_chars(source_chars))


def script_output_mode(cfg: StudioConfig) -> str:
    """Normalize script output mode to tool/text, retaining the safe text fallback."""
    raw = (cfg.script_output_mode or "").strip()
    if raw in ("tool", "text"):
        return raw
    if raw:
        logger.warning("未知 script_output_mode=%r，按 text 模式处理（既有逐字流回退）", raw)
    return "text"


def record_chapter_ledger(project_dir: str, chapter: int) -> None:
    """Best-effort continuity-ledger update after a script is persisted."""
    try:
        plan_item = _load_chapter_plan_item(project_dir, chapter)
        if not plan_item:
            plan_item = {"chapter": int(chapter), "title": f"第 {int(chapter)} 章"}
        draft_text = ""
        draft_path = continuity_ledger.draft_path(project_dir, chapter)
        if os.path.isfile(draft_path):
            try:
                with open(draft_path, "r", encoding="utf-8") as handle:
                    draft_text = handle.read()
            except OSError:
                draft_text = ""
        continuity_ledger.record_chapter(project_dir, chapter, plan_item, draft_text)
    except Exception as exc:
        logger.warning("continuity_ledger 入账失败（不阻断剧本主链路）: %s", exc)


def _asset_roster_context(project_dir: str, limit: int = 1500) -> str:
    """从 registry v2 构建已建档核心资产名表（人物/场景/势力，≤ 1500 字），无资产时返回空串。"""
    from studio_core import asset_names, asset_store

    try:
        reg = asset_store.load_registry(project_dir, strict=False)
    except Exception:
        return ""
    if not reg.identities and not reg.organizations:
        return ""

    char_lines: List[str] = []
    scene_lines: List[str] = []
    for ident in sorted(reg.identities.values(), key=lambda item: item.base_code):
        if ident.status != "active" or ident.merged_into:
            continue
        aliases = [
            n.text
            for n in ident.names
            if n.kind == "alias"
            and n.text != ident.canonical_name
            and not asset_names.is_generic_epithet(n.text)
        ]
        alias_txt = f"（别名：{'、'.join(aliases[:4])}）" if aliases else ""
        if ident.kind == "character":
            org_txt = ""
            if ident.affiliation is not None:
                org = reg.organizations.get(ident.affiliation.org_id or "")
                org_name = ident.affiliation.org_name or (org.name if org else "")
                rank = ident.affiliation.rank or ""
                if org_name or rank:
                    org_txt = f"｜{org_name}/{rank}".rstrip("/")
            char_lines.append(f"- {ident.base_code} {ident.canonical_name}{alias_txt}{org_txt}")
        elif ident.kind == "scene":
            scene_lines.append(f"- {ident.base_code} {ident.canonical_name}{alias_txt}")

    org_lines: List[str] = []
    for org in sorted(reg.organizations.values(), key=lambda item: item.org_id):
        org_lines.append(f"- {org.org_id} {org.name}")

    sections: List[str] = []
    if char_lines:
        sections.append("角色：" + "；".join(char_lines))
    if scene_lines:
        sections.append("场景：" + "；".join(scene_lines))
    if org_lines:
        sections.append("势力：" + "；".join(org_lines))
    if not sections:
        return ""
    text = "【已建档核心资产名表（写人名/地名必须严格沿用以下规范名）】\n" + "\n".join(sections)
    return text[:limit]


def story_prompt_context(project_dir: str, chapter: int) -> str:
    """Render prior-chapter continuity context and registered asset roster for the script prompt."""
    if not project_dir:
        return ""
    parts: List[str] = []
    try:
        context_text = continuity_ledger.context_text(project_dir, chapter)
        if context_text.strip():
            parts.append("【前情账】\n" + context_text)
    except Exception as exc:
        logger.warning("story_context 前情账读取失败（回退空，不阻断）: %s", exc)
    roster_text = _asset_roster_context(project_dir)
    if roster_text:
        parts.append(roster_text)
    if not parts:
        return ""
    return "\n\n".join(parts) + "\n\n"


def save_draft(target_dir: str, chapter: int, text: str, *, gate: bool) -> Dict[str, Any]:
    target_file = os.path.join(target_dir, "scripts", f"ch-{chapter:03d}.md")
    state_file = os.path.join(target_dir, script_state.STATE_REL)
    backup_script_before_write(target_dir, chapter)
    with fsio.transaction(target_dir) as tx:
        fsio.write_atomic(target_file, text)
        # Flush the script before diagnostics hash it; replacements remain rollbackable.
        tx.flush()
        if gate:
            tx.watch(state_file)
            record = script_state.run_gate(target_dir, chapter, use_cache=False)
            gate_status = record["status"]
            issues = record["issues"]
            source_hash = record["source_hash"]
            gate_at = record["gate_at"]
            gate_trace_id = llm_trace.current_trace_id()
            if gate_trace_id:
                llm_trace.attach_gate(
                    gate_trace_id, "script_gate", str(record.get("status")) in ("pass", "ok"),
                    [str(x) for x in (record.get("issues") or [])],
                )
        else:
            gate_status, issues, source_hash, gate_at = "not_run", [], script_state.source_hash(target_dir, chapter), ""
    asset_list.mark_stale(target_dir, chapter, reason="script_updated")
    record_chapter_ledger(target_dir, chapter)
    return {
        "ok": True,
        "ep": chapter,
        "chars": len(text),
        "file": os.path.relpath(target_file, target_dir).replace("\\", "/"),
        "gate_status": gate_status,
        "issues": issues,
        "source_hash": source_hash,
        "gate_at": gate_at,
        "message": f"第 {chapter} 章剧本已保存（草稿）；交付门状态 {gate_status}",
    }
