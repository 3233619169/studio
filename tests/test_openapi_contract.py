"""OpenAPI contract gate: every JSON route must declare a response schema."""

from __future__ import annotations

from typing import Any, Dict, Set

from server.app import create_app

JSON_METHODS = {"get", "post", "put", "patch", "delete"}


def _operations() -> Dict[str, Dict[str, Any]]:
    spec = create_app().openapi()
    operations: Dict[str, Dict[str, Any]] = {}
    for path, methods in spec["paths"].items():
        for method, operation in methods.items():
            if method in JSON_METHODS:
                operations[operation["operationId"]] = operation
    return operations


def test_every_json_operation_has_a_response_schema():
    missing = []
    for operation_id, operation in _operations().items():
        content = operation.get("responses", {}).get("200", {}).get("content", {})
        if not content:
            # Streaming/file routes are documented by their media type, not JSON.
            continue
        if set(content) - {"application/json"}:
            continue
        schema = content["application/json"].get("schema")
        if not schema:
            missing.append((operation_id, operation.get("tags")))
    assert missing == [], f"缺少 response schema: {missing}"


def test_operation_ids_are_unique():
    spec = create_app().openapi()
    seen: Set[str] = set()
    duplicates = []
    for path, methods in spec["paths"].items():
        for method, operation in methods.items():
            if method not in JSON_METHODS:
                continue
            op_id = operation.get("operationId")
            if op_id in seen:
                duplicates.append((op_id, path, method))
            seen.add(op_id)
    assert duplicates == []


def test_core_models_are_named_in_components():
    components = create_app().openapi()["components"]["schemas"]
    for name in (
        "DramaListResponse",
        "HubData",
        "SettingsResponse",
        "StudioTaskListResponse",
        "TaskQueryResponse",
        "HealthResponse",
        "AuthMeResponse",
        "PaidPreview",

        "GateIssue",
        "DramaCreateResponse",
    ):
        assert name in components


def test_application_version_has_one_source():
    """FastAPI metadata and the pipeline manifest must not drift."""
    from studio_core import pipeline_spec
    from server.version import __version__

    assert create_app().version == __version__
    assert pipeline_spec.app_version() == __version__
