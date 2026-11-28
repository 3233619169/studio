# -*- coding: utf-8 -*-
"""tests/test_asset_migrate.py — Task 1.6：v1→v2 迁移、-S/-O、legacy frame orphan、空 manifest 重建、幂等与回滚。"""

import json
import os
from pathlib import Path

from studio_core import asset_list, asset_manager, asset_media, asset_migrate, asset_store, source_manifest


_PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _create_v1_fixture(root: Path, *, empty_manifest: bool = False) -> Path:
    proj = root / "drama_v1"
    (proj / "assets" / "ref").mkdir(parents=True)
    (proj / "storyboard").mkdir()
    (proj / "scripts").mkdir()
    (proj / "prompts").mkdir()
    (proj / ".studio").mkdir()

    (proj / "scripts" / "ch-001.md").write_text("## 第 1 章\n叶飞持剑而立。\n", encoding="utf-8")
    (proj / "03-画风锁.md").write_text("STYLE: anime cel, 16:9\n", encoding="utf-8")
    (proj / "prompts" / "ch-001.md").write_text("## 段 1 · 5s\nYe Fei\n", encoding="utf-8")
    (proj / "04-素材接线单.md").write_text("# 04\n素材形态：M1\n", encoding="utf-8")
    (proj / "studio_config.json").write_text(
        json.dumps({"models": {"video": "seedance20"}, "format": {"ratio": "16:9"}}),
        encoding="utf-8",
    )

    (proj / "assets" / ".asset_list.json").write_text(
        json.dumps(
            {
                "version": 1,
                "revision": 7,
                "referenced_chapters": [1],
                "items": [
                    {
                        "code": "CHR-001",
                        "kind": "character",
                        "name": "叶飞",
                        "aliases": ["小飞"],
                        "description": "少年剑客",
                        "first_chapter": 1,
                        "chapters": [1],
                        "source": "rule",
                    },
                    {
                        "code": "CHR-001-S1",
                        "kind": "character",
                        "name": "叶飞·重伤",
                        "description": "肩头带血",
                        "first_chapter": 2,
                        "chapters": [2],
                        "source": "rule",
                    },
                    {
                        "code": "CHR-001-O1",
                        "kind": "character",
                        "name": "叶飞·夜行衣",
                        "description": "黑色紧身夜行衣",
                        "first_chapter": 3,
                        "chapters": [3],
                        "source": "rule",
                    },
                    {
                        "code": "PROP-001",
                        "kind": "prop",
                        "name": "残剑",
                        "description": "生锈断剑",
                        "first_chapter": 1,
                        "chapters": [1],
                        "source": "rule",
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    (proj / "storyboard" / "ch-001.json").write_text(
        json.dumps(
            {
                "version": 1,
                "chapter": 1,
                "style_en": "anime cel",
                "segments": [
                    {
                        "segment_id": 1,
                        "duration_sec": 5,
                        "subjects": [
                            {"slot": 1, "code": "CHR-001-S1", "name": "叶飞·重伤"},
                            {"slot": 2, "code": "PROP-001", "name": "残剑"},
                        ],
                        "shots": [{"no": 1, "dur_sec": 5, "action_cn": "站立", "action_en": "stands", "dialogue": []}],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Image files
    (proj / "assets" / "ref" / "CHR-001.png").write_bytes(_PNG_1X1)
    (proj / "assets" / "ref" / "CHR-001_side.png").write_bytes(_PNG_1X1 + b"side")
    (proj / "assets" / "ref" / "CHR-001_frame_misc.png").write_bytes(_PNG_1X1 + b"frame")
    (proj / "assets" / "ref" / "CHR-001_ch1_seg1_first.png").write_bytes(_PNG_1X1 + b"first")

    if empty_manifest:
        (proj / "assets" / "ref_manifest.json").write_text(
            json.dumps({"schema": "ref-manifest@1", "assets": {}}),
            encoding="utf-8",
        )
        (proj / "assets" / "asset_provenance.json").write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "regeneration": {"notes": "legacy regen"},
                    "artifacts": [
                        {
                            "asset_code": "CHR-001",
                            "view": "master",
                            "status": "accepted",
                            "artifact": {"path": "assets/ref/CHR-001.png"},
                        },
                        {
                            "asset_code": "CHR-001",
                            "view": "R2-SIDE",
                            "status": "accepted",
                            "artifact": {"path": "assets/ref/CHR-001_side.png"},
                        },
                        {
                            "asset_code": "CHR-001",
                            "view": "frame",
                            "status": "accepted",
                            "artifact": {"path": "assets/ref/CHR-001_frame_misc.png"},
                        },
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    else:
        (proj / "assets" / "ref_manifest.json").write_text(
            json.dumps(
                {
                    "schema": "ref-manifest@1",
                    "assets": {
                        "CHR-001": {
                            "kind": "character",
                            "master": {"id": "master", "file": "assets/ref/CHR-001.png", "role": "appearance", "status": "approved"},
                            "refs": [
                                {"id": "R2-SIDE", "file": "assets/ref/CHR-001_side.png", "role": "side", "status": "approved"},
                                {"id": "frame", "file": "assets/ref/CHR-001_frame_misc.png", "role": "frame", "status": "approved"},
                                {"id": "frame_ch1", "file": "assets/ref/CHR-001_ch1_seg1_first.png", "role": "frame", "status": "approved"},
                            ],
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (proj / "assets" / "asset_provenance.json").write_text(
            json.dumps({"schema_version": "1.0", "regeneration": {"notes": "legacy regen"}, "artifacts": []}),
            encoding="utf-8",
        )

    (proj / ".studio" / "source_manifest.json").write_text(
        json.dumps({"schema_version": 1, "chapters": {"1": {"files": {"scripts/ch-001.md": "sha256:old"}}}}),
        encoding="utf-8",
    )
    return proj


def test_dry_run_is_readonly_and_maps_variants_props_and_orphans(tmp_path):
    proj = _create_v1_fixture(tmp_path)
    p = str(proj)

    report = asset_migrate.dry_run(p)
    assert asset_store.is_legacy_v1(p) is True
    assert not (proj / ".studio" / "migration.json").exists()
    assert not (proj / ".tmp").exists()

    mapping = report["uid_mapping"]
    assert mapping["PROP-001"]["look_id"] == "PRP-001"
    assert mapping["CHR-001-S1"]["look_id"] == "CHR-001-S1"
    assert mapping["CHR-001-O1"]["look_id"] == "CHR-001-O1"
    assert report["project_meta"]["asset_material_mode"] == "M1"
    assert report["project_meta"]["video_model"] == "seedance20"
    assert any(o["reason"] == "legacy_frame_unmapped" for o in report["orphans"])


def test_apply_idempotent_and_rollback(tmp_path):
    proj = _create_v1_fixture(tmp_path)
    p = str(proj)

    report = asset_migrate.dry_run(p)
    res1 = asset_migrate.apply(p, plan_hash=report["plan_hash"], confirm=True)
    assert res1["ok"] is True
    assert res1["idempotent"] is False
    assert asset_migrate.status(p)["state"] == "done"

    reg = asset_store.load_registry(p, strict=True)
    assert reg.revision == 1
    assert "ENT-PRP-001" in reg.identities
    assert any(l.look_id == "CHR-001-S1" and l.variant_type == "state" for l in reg.looks.values())
    assert any(l.look_id == "CHR-001-O1" and l.variant_type == "outfit" for l in reg.looks.values())

    # Storyboard backfilled with look_uid, entity_id, cast_overrides, frame_mode
    sb = json.loads((proj / "storyboard" / "ch-001.json").read_text(encoding="utf-8"))
    s0 = sb["segments"][0]["subjects"][0]
    s1 = sb["segments"][0]["subjects"][1]
    assert s0["look_uid"].startswith("LK-") and s0["look_id"] == "CHR-001-S1"
    assert s1["look_id"] == "PRP-001"
    assert sb["segments"][0]["frame_mode"] == "reference"
    assert sb["segments"][0]["shots"][0]["cast_overrides"] == []

    # Media migrated to objects + hero + orphan frame
    mf = asset_media.load_manifest_v2(p)
    assert mf.schema_version == 2
    assert len(mf.orphans) == 1 and mf.orphans[0].reason == "legacy_frame_unmapped"
    chr_base = next(l.uid for l in reg.looks.values() if l.look_id == "CHR-001")
    assert asset_media.video_ready(p, chr_base) is True
    assert asset_media.get(p, chr_base, "first_frame") is not None

    # Projections & source_manifest v2 fresh
    assert asset_list._project_registry(p)["items"]
    assert asset_manager.list_assets(p)
    assert source_manifest.status(p, 1) == ("fresh", [])

    # Provenance renamed regeneration -> prompt_regeneration
    prov = json.loads((proj / "assets" / "asset_provenance.json").read_text(encoding="utf-8"))
    assert "prompt_regeneration" in prov and "regeneration" not in prov

    # Second apply is idempotent
    res2 = asset_migrate.apply(p, plan_hash=report["plan_hash"], confirm=True)
    assert res2["ok"] is True and res2["idempotent"] is True

    # Rollback restores v1 files while keeping objects & user ref images
    rb = asset_migrate.rollback(p)
    assert rb["ok"] is True
    assert asset_store.is_legacy_v1(p) is True
    assert asset_migrate.status(p)["state"] == "failed"
    assert (proj / "assets" / "ref" / "CHR-001.png").is_file()
    assert list((proj / "assets" / "objects").iterdir())


def test_empty_manifest_rebuilds_from_provenance(tmp_path):
    proj = _create_v1_fixture(tmp_path, empty_manifest=True)
    p = str(proj)

    report = asset_migrate.dry_run(p)
    res = asset_migrate.apply(p, plan_hash=report["plan_hash"], confirm=True)
    assert res["ok"] is True
    reg = asset_store.load_registry(p, strict=True)
    chr_base = next(l.uid for l in reg.looks.values() if l.look_id == "CHR-001")
    idx = asset_media.index(p)
    assert "appearance" in idx[chr_base]
    assert "side" in idx[chr_base]
    assert asset_media.video_ready(p, chr_base) is True
    assert any(o.reason == "legacy_frame_unmapped" for o in asset_media.load_manifest_v2(p).orphans)


def test_projects_2_dry_run_report_generates_without_mutating():
    proj2 = Path(__file__).resolve().parents[1] / "projects" / "2"
    if not proj2.is_dir():
        return
    report = asset_migrate.dry_run(str(proj2))
    assert report["counts"]["identities"] >= 9
    if asset_store.is_legacy_v1(str(proj2)):
        assert any(row.get("code") == "CHR-003" for row in report["warnings"])
        assert any(row.get("code") == "SCN-001" for row in report["warnings"])
        assert report["project_meta"]["asset_material_mode"] == "M1"
    else:
        # projects/2 已完成真实迁移：dry_run 仍须可生成且只读，返回 done/v2 状态。
        assert (report.get("migration_status") or {}).get("state") == "done"
        assert report.get("already_v2") or report["counts"]["looks"] >= 9
