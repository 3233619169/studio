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
from studio_core import chapter_budget, continuity_ledger, fsio, llm_trace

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
            return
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


def story_prompt_context(project_dir: str, chapter: int) -> str:
    """Render prior-chapter continuity context for the script prompt."""
    if not project_dir:
        return ""
    parts: List[str] = []
    try:
        context_text = continuity_ledger.context_text(project_dir, chapter)
        if context_text.strip():
            parts.append("【前情账】\n" + context_text)
    except Exception as exc:
        logger.warning("story_context 前情账读取失败（回退空，不阻断）: %s", exc)
    if not parts:
        return ""
    return "\n\n".join(parts) + "\n\n"


def save_draft(target_dir: str, chapter: int, text: str, *, gate: bool) -> Dict[str, Any]:
    target_file = os.path.join(target_dir, "scripts", f"ch-{chapter:03d}.md")
    state_file = os.path.join(target_dir, script_state.STATE_REL)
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
