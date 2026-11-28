# -*- coding: utf-8 -*-
"""tests/test_asset_media_store.py — Task 3.1 `asset_media` store 单元测试。"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys

import pytest
from PIL import Image

from studio_core import asset_media, asset_store, contracts, fsio, init_ref_manifest, ref_manifest


def _png_bytes(width: int = 8, height: int = 8, color=(20, 40, 80), pattern: bool = False) -> bytes:
    img = Image.new("RGB", (width, height), color)
    if pattern:
        for y in range(height):
            for x in range(width):
                img.putpixel((x, y), (255 if (x + y) % 2 == 0 else 0, x * 20 % 255, y * 20 % 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _setup_project(tmp_path):
    proj = str(tmp_path / "media_proj")
    os.makedirs(proj, exist_ok=True)
    asset_store.mutate_batch(
        proj,
        expected_revision=0,
        ops=[
            {
                "op": "add_identity",
                "entity_id": "ENT-CHR-001",
                "base_code": "CHR-001",
                "kind": "character",
                "canonical_name": "林渊",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "base",
                "label": "常服",
                "from": {"chapter": 1},
                "design_text": "青衣",
            },
            {
                "op": "add_identity",
                "entity_id": "ENT-SCN-001",
                "base_code": "SCN-001",
                "kind": "scene",
                "canonical_name": "客栈",
            },
            {
                "op": "add_look",
                "entity_id": "ENT-SCN-001",
                "variant_type": "base",
                "label": "日景",
                "from": {"chapter": 1},
                "design_text": "木质二楼",
            },
            {
                "op": "add_identity",
                "entity_id": "ENT-VOICE-001",
                "base_code": "VOICE-001",
                "kind": "voice",
                "canonical_name": "旁白",
                "no_portrait": True,
            },
        ],
    )
    reg = asset_store.load_registry(proj, strict=True)
    chr_base = next(
        u for u, lk in reg.looks.items() if lk.entity_id == "ENT-CHR-001" and lk.variant_type == "base"
    )
    scn_base = next(
        u for u, lk in reg.looks.items() if lk.entity_id == "ENT-SCN-001" and lk.variant_type == "base"
    )
    asset_store.mutate_batch(
        proj,
        expected_revision=reg.revision,
        ops=[
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "outfit",
                "label": "战损",
                "from": {"chapter": 2},
                "parent_uid": chr_base,
                "variation_text": "黑袍染血",
            }
        ],
    )
    reg2 = asset_store.load_registry(proj, strict=True)
    chr_outfit = next(
        u for u, lk in reg2.looks.items() if lk.entity_id == "ENT-CHR-001" and lk.variant_type == "outfit"
    )
    return proj, chr_base, chr_outfit, scn_base


def test_ingest_same_and_different_bytes_and_role_kind_validation(tmp_path):
    proj, chr_base, _chr_outfit, scn_base = _setup_project(tmp_path)
    b1 = _png_bytes(16, 9, (10, 20, 30))
    b2 = _png_bytes(16, 9, (200, 120, 40))

    r1 = asset_media.ingest(proj, b1, chr_base, "appearance", provider_policy="anime")
    assert r1["status"] == "needs_review"
    assert r1["version"] == 1
    assert r1["aspect_ratio"] == "16:9"
    assert r1["reused_object"] is False
    assert os.path.isfile(os.path.join(proj, r1["file"].replace("/", os.sep)))
    assert asset_media.video_ready(proj, chr_base) is False

    # 同字节复用 objects 文件，但新建 media_id 且 version+1
    r1_dup = asset_media.ingest(proj, b1, chr_base, "appearance", provider_policy="anime")
    assert r1_dup["media_id"] != r1["media_id"]
    assert r1_dup["sha256"] == r1["sha256"]
    assert r1_dup["file"] == r1["file"]
    assert r1_dup["version"] == 2
    assert r1_dup["reused_object"] is True

    # 不同字节产生不同 sha256 与不同 file
    r2 = asset_media.ingest(proj, b2, chr_base, "appearance", provider_policy="unknown")
    assert r2["sha256"] != r1["sha256"]
    assert r2["file"] != r1["file"]
    assert r2["version"] == 3
    assert any(f["code"] == "asset.provider.policy" and f["level"] == "WARN" for f in r2["findings"])

    # 非法 look_uid / role_kind / voice / real_face_unauthorized
    with pytest.raises(asset_media.AssetMediaError) as exc_uk:
        asset_media.ingest(proj, b1, "LK-NOTEXIST", "appearance")
    assert exc_uk.value.code == "asset.media.look_unknown"

    with pytest.raises(asset_media.AssetMediaError) as exc_rk:
        asset_media.ingest(proj, b1, scn_base, "appearance")
    assert exc_rk.value.code == "asset.media.role_kind"

    # VOICE 不允许有任何 look/media（即使绕过 Look 构造给 voice 强塞 look 也会被 role_kind 拒）
    voice_look = asset_store.Look.model_construct(
        uid="LK-999001",
        entity_id="ENT-VOICE-001",
        look_id="VOICE-001",
        variant_type="base",
        label="声音",
        from_point=contracts.FromPoint(chapter=1),
        status="active",
    )
    reg_cur = asset_store.load_registry(proj, strict=True)
    with pytest.raises(asset_media.AssetMediaError) as exc_v:
        asset_media.ingest(
            proj,
            b1,
            "LK-999001",
            "appearance",
            registry=reg_cur.model_copy(update={"looks": {**reg_cur.looks, "LK-999001": voice_look}}),
        )
    assert exc_v.value.code == "asset.media.role_kind"

    with pytest.raises(asset_media.AssetMediaError) as exc_pol:
        asset_media.ingest(proj, b1, chr_base, "appearance", provider_policy="real_face_unauthorized")
    assert exc_pol.value.code == "asset.provider.policy"

    with pytest.raises(asset_media.AssetMediaError):
        asset_media.ingest(proj, b"not-an-image", chr_base, "appearance")

    # frame_key 仅 first_frame / last_frame 允许且必填
    with pytest.raises(asset_media.AssetMediaError):
        asset_media.ingest(proj, b1, chr_base, "first_frame")
    with pytest.raises(asset_media.AssetMediaError):
        asset_media.ingest(proj, b1, chr_base, "appearance", frame_key={"chapter": 1, "segment": 1, "kind": "first_frame"})

    ff = asset_media.ingest(proj, b1, chr_base, "first_frame", frame_key={"chapter": 1, "segment": 1, "kind": "first_frame"})
    assert ff["frame_key"] == {"chapter": 1, "segment": 1, "kind": "first_frame"}


def test_review_hero_uniqueness_reject_set_hero_and_dhash_ar5(tmp_path):
    proj, chr_base, chr_outfit, scn_base = _setup_project(tmp_path)
    base_img = _png_bytes(32, 32, (20, 20, 20), pattern=False)
    # 构造带明显梯度条纹的图片，使得 8x8 dHash 汉明距离拉大
    outfit_img_buf = io.BytesIO()
    im = Image.new("RGB", (32, 32))
    for y in range(32):
        for x in range(32):
            v = 250 if (x % 4 < 2) ^ (y % 4 < 2) else 5
            im.putpixel((x, y), (v, v, v))
    im.save(outfit_img_buf, format="PNG")
    outfit_img = outfit_img_buf.getvalue()

    e1 = asset_media.ingest(proj, base_img, chr_base, "appearance", provider_policy="anime")
    e2 = asset_media.ingest(proj, _png_bytes(32, 32, (80, 90, 100)), chr_base, "appearance", provider_policy="anime")

    rev1 = asset_media.review(proj, chr_base, e1["media_id"], "approved", expected_sha256=e1["sha256"])
    assert rev1["status"] == "approved"
    assert rev1["hero_media_id"] == e1["media_id"]
    assert asset_media.video_ready(proj, chr_base) is True

    # appearance 新 approve -> 旧 hero superseded
    rev2 = asset_media.review(proj, chr_base, e2["media_id"], "approved")
    assert rev2["hero_media_id"] == e2["media_id"]
    mf = asset_media.load_manifest_v2(proj)
    old_e1 = next(x for x in mf.looks[chr_base].roles["appearance"] if x.media_id == e1["media_id"])
    assert old_e1.status == "superseded"

    # outfit appearance review 计算 dHash 并记录 AR5 到 qa_digest / findings（P2 只 WARN，不阻断）
    eo = asset_media.ingest(proj, outfit_img, chr_outfit, "appearance", provider_policy="anime")
    revo = asset_media.review(proj, chr_outfit, eo["media_id"], "approved")
    assert revo["perceptual"] is not None
    assert revo["perceptual"]["base_look_uid"] == chr_base
    assert isinstance(revo["perceptual"]["distance"], int)
    digest = asset_media.qa_digest(proj, [chr_outfit])
    assert any(d.get("kind") == "perceptual" and d.get("look_uid") == chr_outfit for d in digest)

    # reject 当前 hero 清空 hero_media_id 与 video_ready
    rej = asset_media.review(proj, chr_base, e2["media_id"], "rejected", reason="穿帮")
    assert rej["hero_media_id"] is None
    assert asset_media.video_ready(proj, chr_base) is False

    # set_hero 只接受 approved hero-bearing role 且可互换（scene location 两个 approved 版本）
    s1 = asset_media.ingest(proj, base_img, scn_base, "location", provider_policy="anime")
    s2 = asset_media.ingest(proj, _png_bytes(16, 9, (120, 60, 30)), scn_base, "location", provider_policy="anime")
    with pytest.raises(asset_media.AssetMediaError) as exc_na:
        asset_media.set_hero(proj, scn_base, s1["media_id"])
    assert exc_na.value.code == "asset.media.hero_requires_approved"

    asset_media.review(proj, scn_base, s1["media_id"], "approved")
    asset_media.review(proj, scn_base, s2["media_id"], "approved")
    sw = asset_media.set_hero(proj, scn_base, s2["media_id"])
    assert sw["hero_media_id"] == s2["media_id"]
    sw_back = asset_media.set_hero(proj, scn_base, s1["media_id"])
    assert sw_back["hero_media_id"] == s1["media_id"]

    # non-hero role 不能 set_hero
    ff = asset_media.ingest(
        proj, base_img, scn_base, "first_frame", frame_key={"chapter": 1, "segment": 1, "kind": "first_frame"}
    )
    asset_media.review(proj, scn_base, ff["media_id"], "approved")
    with pytest.raises(asset_media.AssetMediaError) as exc_nh:
        asset_media.set_hero(proj, scn_base, ff["media_id"])
    assert exc_nh.value.code == "asset.media.role_kind"


def test_repair_check_gc_report_and_gc(tmp_path):
    proj, chr_base, _chr_outfit, scn_base = _setup_project(tmp_path)
    img1 = _png_bytes(8, 8, (11, 22, 33))
    img2 = _png_bytes(8, 8, (44, 55, 66))

    e1 = asset_media.ingest(proj, img1, chr_base, "appearance", provider_policy="anime")
    asset_media.review(proj, chr_base, e1["media_id"], "approved")

    # 放入一个未被引用的 dangling object
    dangling_sha = asset_media.sha256_bytes(img2)
    dangling_abs = asset_media.objects_path(proj, dangling_sha, "png")
    fsio.write_bytes_atomic(dangling_abs, img2)

    # 删除 e1 物理文件制造 missing，并注入注册表外 look_uid（引用 img3）
    os.remove(os.path.join(proj, e1["file"].replace("/", os.sep)))
    img3 = _png_bytes(8, 8, (77, 88, 99))
    sha3 = asset_media.sha256_bytes(img3)
    fsio.write_bytes_atomic(asset_media.objects_path(proj, sha3, "png"), img3)
    mf_extra = asset_media.load_manifest_v2(proj)
    mf_extra.looks["LK-GHOST-999"] = asset_media.LookMedia(
        hero_media_id=None,
        roles={
            "appearance": [
                asset_media.MediaEntry(
                    media_id="MED-999001",
                    object_id=f"OBJ-{sha3}",
                    version=1,
                    sha256=sha3,
                    file=asset_media.objects_rel_path(sha3, "png"),
                    role="appearance",
                    slot_eligible=True,
                    aspect_ratio="1:1",
                    status="needs_review",
                    integrity="ok",
                    created_at="2026-11-26T00:00:00+08:00",
                )
            ]
        },
    )
    asset_media.save_manifest_v2(proj, mf_extra)

    chk = asset_media.check(proj)
    assert chk["ok"] is False
    assert len(chk["missing"]) == 1
    assert chk["dangling_objects"] == [f"assets/objects/{dangling_sha}.png"]

    # gc_report 只报不删
    rep_gc = asset_media.gc_report(proj)
    assert len(rep_gc["unreferenced_objects"]) == 1
    assert os.path.isfile(dangling_abs)

    unconfirmed = asset_media.gc(proj, confirm=False)
    assert unconfirmed["confirmed"] is False
    assert unconfirmed["deleted"] == []
    assert os.path.isfile(dangling_abs)

    # repair 标记 missing、清 hero、把 dangling 收进 orphans，并把注册表外 look_uid 迁入 orphans
    rep_dry = asset_media.repair(proj, dry_run=True)
    assert rep_dry["changed"] is True
    assert len(rep_dry["repaired_missing"]) == 1
    assert len(rep_dry["quarantined_objects"]) == 1
    assert rep_dry["orphaned_looks"] == ["LK-GHOST-999"]

    rep_apply = asset_media.repair(proj, dry_run=False)
    assert rep_apply["changed"] is True
    assert rep_apply["orphaned_looks"] == ["LK-GHOST-999"]
    mf = asset_media.load_manifest_v2(proj)
    assert "LK-GHOST-999" not in mf.looks
    assert mf.looks[chr_base].hero_media_id is None
    assert mf.looks[chr_base].roles["appearance"][0].integrity == "missing"
    assert any(o.reason == "unreferenced_object" and o.sha256 == dangling_sha for o in mf.orphans)
    assert any(o.reason == "look_uid_missing" and o.look_uid == "LK-GHOST-999" for o in mf.orphans)

    # gc(confirm=True) 仅清理 unreferenced_object，真正释放空间
    done_gc = asset_media.gc(proj, confirm=True)
    assert done_gc["confirmed"] is True
    assert f"assets/objects/{dangling_sha}.png" in done_gc["deleted"]
    assert not os.path.isfile(dangling_abs)


def test_ref_manifest_v2_roles_retired_save_and_no_approve_cli(tmp_path):
    assert "state_view" in ref_manifest.ROLES
    assert "master_sheet" in ref_manifest.ROLES
    assert "frame" not in ref_manifest.ROLES
    assert "state" not in ref_manifest.ROLES
    assert len(ref_manifest.ROLES) == 13

    with pytest.raises(RuntimeError):
        ref_manifest.save_manifest(str(tmp_path), {})

    proc = subprocess.run(
        [sys.executable, "-m", "studio_core.init_ref_manifest", "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0
    assert "--approve" not in proc.stdout

    proj = tmp_path / "legacy_p"
    (proj / "assets" / "ref").mkdir(parents=True)
    (proj / "04-素材接线单.md").write_text("| CHR-001 | 林渊 |\n", encoding="utf-8")
    (proj / "assets" / "ref" / "CHR-001.png").write_bytes(_png_bytes())
    scanned = init_ref_manifest.scan(str(proj))
    assert scanned["assets"]["CHR-001"]["master"]["status"] == "needs_review"
    assert scanned["assets"]["CHR-001"]["master"]["video_ready"] is False
