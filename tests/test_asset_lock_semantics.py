# -*- coding: utf-8 -*-
"""旧章节锁定接口（/lock & /unlock）已按 v2 架构下线为 410，并移除 save_list/mark_referenced。"""

import pytest
from fastapi import HTTPException

from server.routers.assets import LockAssetRequest, lock_asset, unlock_asset
from studio_core import asset_list, asset_store


@pytest.mark.anyio
async def test_legacy_lock_unlock_return_410_and_save_list_removed(tmp_path):
    project = str(tmp_path)
    assert asset_list.load_registry is asset_store.load_registry
    assert not hasattr(asset_list, "save_list")
    assert not hasattr(asset_list, "mark_referenced")
    assert not hasattr(asset_list, "has_asset_image")

    with pytest.raises(HTTPException) as exc1:
        await lock_asset(LockAssetRequest(chapter=1, project=project))
    assert exc1.value.status_code == 410

    with pytest.raises(HTTPException) as exc2:
        await unlock_asset(LockAssetRequest(chapter=1, project=project))
    assert exc2.value.status_code == 410
