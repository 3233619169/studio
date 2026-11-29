# -*- coding: utf-8 -*-
"""Shared API route class that guarantees every JSON route has a schema.

FastAPI emits ``{}`` for a handler with no ``response_model`` and no usable
return annotation, which makes generated clients fall back to ``unknown``.
Handlers that already declare a response model keep it; the rest get a JSON
object contract instead of an empty schema. Streaming and file responses are
exempt because they do not return JSON bodies.
"""

from __future__ import annotations

from typing import Any, Dict, get_args, get_origin

from fastapi import APIRouter
from fastapi.datastructures import DefaultPlaceholder
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute

JSONObject = Dict[str, Any]


def _is_generic_object(model: Any) -> bool:
    origin = get_origin(model) or model
    args = get_args(model)
    return origin is dict and len(args) == 2 and args[0] is str and args[1] is Any


_NON_JSON_PATHS = ("/api/storyboard/export-segment-assets",)

# Existing dynamic payloads are explicit technical debt. New JSON routes must
# declare a concrete response model instead of silently joining this list.
GENERIC_RESPONSE_ALLOWLIST = frozenset({
    "/api/assets/check",
    "/api/assets/gc",
    "/api/assets/gc-report",
    "/api/assets/generate-prompt",
    "/api/assets/list/lock",
    "/api/assets/list/unlock",
    "/api/assets/merge-cast",
    "/api/assets/prompts/export",
    "/api/assets/prompts/import",
    "/api/assets/repair",
    "/api/assets/split",
    "/api/assets/update_prompt",
    "/api/audio-video/generate-segment-video",
    "/api/chapter-plan",
    "/api/chapter-plan/export-messages",
    "/api/chapter-plan/jobs",
    "/api/chapter-plan/jobs/{job_id}/cancel",
    "/api/chapter-plan/save",
    "/api/chapter-plan/source",
    "/api/comfy/status",
    "/api/comfy/test",
    "/api/config/test-llm",
    "/api/delivery/preflight",
    "/api/drama/initialize",
    "/api/export/jianying",
    "/api/llm/cancel",
    "/api/novel/parse-chapters",
    "/api/novel/plan",
    "/api/novel/source",
    "/api/novel/upload",
    "/api/pipeline/manifest",
    "/api/project/format",
    "/api/project/video-model",
    "/api/prompts/preview-compiled",
    "/api/prompts/test-run",
    "/api/script/chapters",
    "/api/script/draft/export-messages",
    "/api/script/get",
    "/api/script/refine-log",
    "/api/script/repeat-check",
    "/api/storyboard/ensure-prompts",
    "/api/storyboard/export-messages",
    "/api/storyboard/h3-segments",
    "/api/storyboard/import",
    "/api/storyboard/preflight-prompts",
    "/api/storyboard/prompts-status",
    "/api/storyboard/recompile-prompts",
    "/api/storyboard/regenerate-segment",
    "/api/storyboard/segment-assets",
    "/api/storyboard/update-segment-card",
    "/api/storyboard/update-segment-prompt",
    "/api/storyboard/view",
    "/api/styles/test-run",
    "/api/video/import-segment",
})


class ContractRoute(APIRoute):
    """APIRoute with a non-empty JSON object fallback contract."""

    def __init__(self, path: str, endpoint: Any, **kwargs: Any) -> None:
        response_model = kwargs.get("response_model")
        is_default = isinstance(response_model, DefaultPlaceholder)
        response_class = kwargs.get("response_class")
        is_non_json = (
            isinstance(response_class, type)
            and issubclass(response_class, Response)
            and not issubclass(response_class, JSONResponse)
        )
        self.generic_response = False
        if not is_non_json and _returns_json(path, endpoint):
            candidate = JSONObject if is_default or response_model is None else response_model
            if _is_generic_object(candidate):
                if path not in GENERIC_RESPONSE_ALLOWLIST:
                    raise ValueError(
                        "JSON route %s must declare a concrete response_model; "
                        "generic Dict[str, Any] responses require an explicit allowlist entry" % path
                    )
                kwargs["response_model"] = JSONObject
                self.generic_response = True
        super().__init__(path, endpoint, **kwargs)


def _returns_json(path: str, endpoint: Any) -> bool:
    if "stream" in path or path in _NON_JSON_PATHS:
        return False
    annotation = getattr(endpoint, "__annotations__", {}).get("return")
    return annotation not in {"StreamingResponse", "Response", "FileResponse", "EventSourceResponse"}


def contract_router(**kwargs: Any) -> APIRouter:
    """Create an APIRouter whose routes always carry a response contract."""
    kwargs.setdefault("route_class", ContractRoute)
    return APIRouter(**kwargs)
