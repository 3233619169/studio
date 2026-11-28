# -*- coding: utf-8 -*-
"""Run a registered stage runner through the real worker path in-process.

Migrated route tests used to consume a POST-SSE body; the pipeline is now
"enqueue job + worker + GET /events", so asserting on the ledger frames the
worker leaves behind is the honest equivalent of that old harness.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

from server.core import db

_STAGE_MAP = {
    "script_generation": "script_draft",
    "script_refine": "script_draft",
    "asset_extract": "assets",
    "storyboard_stream": "storyboard",
    "storyboard_segment": "storyboard",
    "chapter_plan": "chapter_direct",
    "asset_image": "asset_image",
}


def _project_name(value: Any) -> Optional[str]:
    if not value:
        return None
    return os.path.basename(str(value).replace("\\", "/").rstrip("/"))


async def run_stage_events(
    handler: str,
    payload: Dict[str, Any],
    *,
    project: Optional[str] = None,
    db_path: Optional[str] = None,
    job_type: Optional[str] = None,
) -> Tuple[List[Tuple[str, Dict[str, Any]]], Dict[str, Any], Dict[str, Any]]:
    """Enqueue one job, execute it via ``server.worker.execute_job``, replay frames.

    Returns ``([(event, data)], ledger_result, job_row)``.
    """
    from server.worker import execute_job

    project_name = _project_name(project or payload.get("project") or payload.get("drama"))
    full_payload = {
        "handler": handler,
        "stage": _STAGE_MAP.get(handler, handler),
        "kind": "llm",
        "title": handler,
        **payload,
    }
    if project_name:
        full_payload.setdefault("project", project_name)
    job = db.create_job(
        job_type or handler,
        project=project_name,
        ep=payload.get("chapter") or payload.get("ep"),
        payload=full_payload,
        db_path=db_path,
        max_attempts=1,
    )
    await execute_job(job, "test-inline", db_path=db_path)
    row = db.get_job(job["id"], db_path=db_path) or job
    raw = db.list_job_events(job["id"], db_path=db_path)
    events = [(item["event_type"], item.get("data") or {}) for item in raw]
    return events, row.get("result") or {}, row
