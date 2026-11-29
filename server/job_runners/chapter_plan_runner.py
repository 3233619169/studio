# -*- coding: utf-8 -*-
"""Chapter plan runner — replaces the old fake ``plan-job-<ts>`` stub.

The plan itself is a deterministic fallback derivation today (``chapter_plan``
core); what changed is that it is a real ledger job: it can be cancelled, it
survives a page refresh and its events follow the same envelope as every other
stage.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from server.job_runners.base import JobContext, register_handler

logger = logging.getLogger("studio.runner.chapter_plan")


@register_handler("chapter_plan")
async def run_chapter_plan(ctx: JobContext) -> Dict[str, Any]:
    from server.services.novel_service import compute_or_load_chapter_plan
    from server.state import get_active_project_dir

    payload = ctx.payload
    target_dir = get_active_project_dir(payload.get("project") or payload.get("drama"))

    ctx.emit("job_queued", {"job_id": ctx.job_id, "status": "queued"})
    ctx.progress(0.05, "正在按章直出章节计划...", stage="chapter_direct")

    if ctx.cancelled:
        return {"ok": False, "cancelled": True}

    plan_obj = compute_or_load_chapter_plan(target_dir)
    chapters = plan_obj.get("chapters", [])
    ctx.progress(0.95, f"章节计划已生成，共 {len(chapters)} 章", stage="chapter_direct")

    ctx.emit("plan_saved", {"plan": plan_obj, "chapters": chapters})
    ctx.emit("job_completed", {"job_id": ctx.job_id, "plan": plan_obj, "chapters": chapters})
    result = {"ok": True, "chapters": len(chapters)}
    ctx.finish(
        {
            "ok": True,
            "stage": "chapter_direct",
            "job_id": ctx.job_id,
            "plan": plan_obj,
            "chapters": chapters,
            "summary": f"章节计划已生成，共 {len(chapters)} 章",
        },
        result=result,
    )
    return result
