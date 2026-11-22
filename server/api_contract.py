# -*- coding: utf-8 -*-
"""Shared API route class that guarantees every JSON route has a schema.

FastAPI emits ``{}`` for a handler with no ``response_model`` and no usable
return annotation, which makes generated clients fall back to ``unknown``.
Handlers that already declare a response model keep it; the rest get a JSON
object contract instead of an empty schema. Streaming and file responses are
exempt because they do not return JSON bodies.
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter
from fastapi.datastructures import DefaultPlaceholder
from fastapi.routing import APIRoute

JSONObject = Dict[str, Any]

_NON_JSON_PATHS = ("/api/storyboard/export-segment-assets",)

class ContractRoute(APIRoute):
    """APIRoute with a non-empty JSON object fallback contract."""

    def __init__(self, path: str, endpoint: Any, **kwargs: Any) -> None:
        response_model = kwargs.get("response_model")
        is_default = isinstance(response_model, DefaultPlaceholder)
        if (is_default or response_model is None) and _returns_json(path, endpoint):
            kwargs["response_model"] = JSONObject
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
