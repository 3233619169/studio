# -*- coding: utf-8 -*-
"""tests/test_asset_list_projection.py — Task 1.5：v2 registry 唯一读源与 legacy 投影。"""
import asyncio
import hashlib
import io
import json
import os
import zipfile

from studio_core import asset_list, asset_manager, asset_media, asset_store
from studio_core.contracts import (
    AssetRegistry,
    LookMedia,
    MediaEntry,
    RefManifest,
    RefSlotModel,
)


def _seed_v2_with_objects(tmp_path):
    project = str(tmp_path / "drama_proj")
    os.makedirs(os.path.join(project, "assets", "objects"), exist_ok=True)
    asset_store.ensure_empty_v2(project)
    res = asset_store.mutate_batch(
        project,
        expected_revision=0,
        ops=[
            {
                "op": "add_identity",
                "entity_id": "ENT-CHR-001",
                "base_code": "CHR-001",
                "kind": "character",
                "canonical_name": "叶飞",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "base",
                "label": "常服",
                "from": {"chapter": 1, "segment": 1},
                "design_text": "青衫长剑",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "outfit",
                "label": "黑甲",
                "from": {"chapter": 2, "segment": 1},
                "variation_text": "玄铁重甲",
            },
        ],
    )
    base_uid = res.created[1]["look_uid"]
    outfit_uid = res.created[2]["look_uid"]

    # Objects-only media (no assets/ref directory at all)
    png_bytes = b"\x89PNG\r\n\x1a\nFAKEOBJECTBYTES"
    sha = hashlib.sha256(png_bytes).hexdigest()
    obj_rel = f"assets/objects/{sha}.png"
    with open(os.path.join(project, obj_rel.replace("/", os.sep)), "wb") as fh:
        fh.write(png_bytes)

    manifest = RefManifest(
        schema_version=2,
        looks={
            base_uid: LookMedia(
                hero_media_id="MED-000000000001",
                roles={
                    "appearance": [
                        MediaEntry(
                            media_id="MED-000000000001",
                            object_id=f"OBJ-{sha}",
                            version=1,
                            sha256=sha,
                            file=obj_rel,
                            role="appearance",
                            status="approved",
                            integrity="ok",
                            aspect_ratio="3:4",
                            created_at="2026-11-26T00:00:00Z",
                            slot_eligible=True,
                        )
                    ]
                },
            )
        },
    )
    with open(asset_media.manifest_path(project), "w", encoding="utf-8") as fh:
        json.dump(manifest.model_dump(), fh, ensure_ascii=False, indent=2)

    return project, base_uid, outfit_uid, sha, obj_rel


def test_registry_is_only_source_and_private_projection(tmp_path):
    project, base_uid, outfit_uid, _sha, _rel = _seed_v2_with_objects(tmp_path)
    assert asset_list.load_registry is asset_store.load_registry
    assert not hasattr(asset_list, "save_list")
    assert not hasattr(asset_list, "has_asset_image")
    assert not hasattr(asset_list, "load_list")

    projected = asset_list._project_registry(project)
    assert projected["revision"] == 1
    codes = {it["code"]: it for it in projected["items"]}
    assert "CHR-001" in codes
    assert "CHR-001-O1" in codes
    assert codes["CHR-001"]["look_uid"] == base_uid
    assert codes["CHR-001-O1"]["look_uid"] == outfit_uid
    assert codes["CHR-001"]["chapters"] == [1, 2]

    views = asset_list.list_item_views(project, projected, 1)
    by_code = {v["code"]: v for v in views}
    assert by_code["CHR-001"]["has_image"] is True
    assert by_code["CHR-001"]["state"] == "ready"
    assert by_code["CHR-001-O1"]["has_image"] is False


def test_asset_manager_list_has_no_images_and_server_joins_objects(tmp_path):
    from server.routers.assets import get_assets_list

    project, base_uid, _outfit_uid, sha, obj_rel = _seed_v2_with_objects(tmp_path)
    assert not hasattr(asset_manager, "get_asset_images")

    raw = asset_manager.list_assets(project)
    assert len(raw) == 1
    assert raw[0]["entity_id"] == "ENT-CHR-001"
    assert raw[0]["look_uid"] == base_uid
    assert len(raw[0]["looks"]) == 2
    assert "images" not in raw[0]
    assert "image_url" not in raw[0]

    # Server layer returns registry/media truth only; legacy items projection is gone.
    resp = asyncio.run(get_assets_list(chapter=1, project=project))
    resp_data = resp.model_dump(by_alias=True) if hasattr(resp, "model_dump") else resp
    assert "items" not in resp_data
    entries = resp_data["media_index"][base_uid]["appearance"]
    assert entries[0]["file"].endswith(f"/assets/objects/{sha}.png")
    assert entries[0]["video_ready"] is True


def test_package_segment_reference_images_reads_ref_plan_slots(tmp_path):
    project, base_uid, _outfit_uid, sha, obj_rel = _seed_v2_with_objects(tmp_path)
    slot = RefSlotModel(
        slot=1,
        subject=1,
        name="叶飞",
        look_uid=base_uid,
        look_id="CHR-001",
        ref="@Image1",
        role="appearance",
        media_id="MED-000000000001",
        version=1,
        sha256=sha,
        file=obj_rel,
        video_ready=True,
        source="hero",
    )
    zip_bytes, filename = asset_manager.package_segment_reference_images(
        project_dir=project,
        ep=1,
        segment_id=1,
        ref_images=[slot],
        video_model="seedance20",
    )
    assert filename == "ep-001_seg-01_seedance20_refs.zip"
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "@图片1.png" in names
        assert zf.read("@图片1.png").startswith(b"\x89PNG")
        assert "README.txt" in names
