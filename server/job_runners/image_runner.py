# -*- coding: utf-8 -*-
"""Asset image runner: provider call + ``asset_media.ingest`` single write path.

The heavy work was already in ``server/worker.py``; this module only adds the
durable event contract (progress frames + one terminal ``done`` carrying the
media entry) so the gallery can show "generating" instead of a fake success.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from server.job_runners.base import JobContext, register_handler

logger = logging.getLogger("studio.runner.asset_image")


@register_handler("asset_image")
async def run_asset_image(ctx: JobContext) -> Dict[str, Any]:
    from server.core.provider_router import ProviderRouter
    from studio_core import asset_media
    from studio_core.contracts import AssetMediaItemResponse

    payload = ctx.payload
    project_dir = str(payload.get("project_dir") or "")
    look_uid = str(payload.get("look_uid") or "")
    role = str(payload.get("role") or "")
    if not project_dir or not look_uid or not role:
        return ctx.fail(
            "asset_image payload 缺少 project_dir / look_uid / role",
            stage="asset_image",
        )

    prompt = str(payload.get("prompt") or "")
    model = str(payload.get("model") or "")
    ctx.progress(0.1, "正在调用生图模型渲染视觉形象", stage="asset_image", look_uid=look_uid, role=role)

    router_inst = ProviderRouter(project_dir=project_dir)
    image = await router_inst.generate_image(prompt=prompt, model=model or None)

    ctx.progress(0.8, "正在入库媒体文件", stage="asset_image", look_uid=look_uid, role=role)
    row = asset_media.ingest(
        project_dir,
        image,
        look_uid,
        role,
        provider_policy=str(payload.get("provider_policy") or "unknown"),
        provider="provider",
        model=model,
        prompt=prompt,
        provenance_request_id=ctx.job_id,
        actor="worker",
    )
    entry = next(
        (
            e
            for e in (asset_media.index(project_dir).get(look_uid) or {}).get(role) or []
            if e.get("media_id") == row.get("media_id")
        ),
        None,
    )
    data = dict(entry or row)
    data.update({"look_uid": look_uid, "role": role})
    fields = AssetMediaItemResponse.model_fields
    media = AssetMediaItemResponse.model_validate(
        {key: data.get(key) for key in fields if key in data}
    ).model_dump(mode="json")
    result = {"ok": True, "media": media, "job_id": ctx.job_id, "look_uid": look_uid, "role": role}
    ctx.progress(1.0, "视觉形象已生成并入库", stage="asset_image", look_uid=look_uid, role=role)
    return ctx.finish(result, result=result)
