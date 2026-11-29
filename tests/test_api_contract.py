from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel

from server.api_contract import contract_router


class Payload(BaseModel):
    ok: bool


def test_allowlisted_dynamic_response_keeps_compatibility():
    router = contract_router()

    @router.get("/api/assets/check")
    async def dynamic_payload():
        return {"ok": True}

    route = router.routes[0]
    assert route.response_model is not None


def test_unlisted_generic_response_is_rejected_at_registration():
    router = contract_router()

    with pytest.raises(ValueError, match="must declare a concrete response_model"):

        @router.get("/api/new/unmodeled")
        async def unmodeled():
            return {"ok": True}


def test_explicit_generic_response_is_also_rejected():
    router = contract_router()

    with pytest.raises(ValueError, match="must declare a concrete response_model"):

        @router.get("/api/new/explicit-generic", response_model=dict[str, Any])
        async def explicit_generic():
            return {"ok": True}


def test_explicit_response_model_is_accepted():

    @contract_router().get("/api/new/modeled", response_model=Payload)
    async def modeled() -> Payload:
        return Payload(ok=True)
