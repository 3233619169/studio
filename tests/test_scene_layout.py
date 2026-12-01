# -*- coding: utf-8 -*-
"""tests/test_scene_layout.py — 场景结构化布局与机位几何（反打/俯瞰拆分）测试。

对标判据：反打必须是「相机绕场景公转 180°、世界不动、左右互换」，
显式反镜像；俯瞰只抬俯仰角、左右不互换。两者是正交机位，各自成槽。
"""
from __future__ import annotations

import io
import json

from PIL import Image

from studio_core import (
    asset_extract,
    asset_facts,
    asset_media,
    asset_prompt,
    asset_prompt_kernel as kernel,
    asset_store,
    asset_timeline,
    scene_layout,
)
from studio_core.contracts import (
    AssetRegistry,
    FromPoint,
    Identity,
    Look,
    PromptLocks,
    RefNeeds,
)


def _png_bytes(width=24, height=16, color=(20, 40, 80)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return buffer.getvalue()


def _scene_registry(layout: scene_layout.SceneLayout | None = None) -> tuple[AssetRegistry, Identity]:
    pl = PromptLocks(
        face="| 坐标系 | 东西向庭院，相机朝北观察，入口在南 |\n| 地面 | 青石板 |\n| 固定物件 | 东侧石狮、西侧古槐 |",
        scene_layout=layout,
    )
    ident = Identity(
        entity_id="ENT-SCN-001", base_code="SCN-001", kind="scene",
        canonical_name="庭院", prompt_locks=pl,
    )
    look = Look(
        uid="LK-000001", entity_id=ident.entity_id, look_id="SCN-001",
        variant_type="base", label="主景", design_text="东西向庭院",
        from_point=FromPoint(chapter=1),
    )
    return AssetRegistry(revision=1, identities={ident.entity_id: ident}, looks={look.uid: look}), ident


def test_layout_parse_and_screen_side_geometry():
    layout = scene_layout.parse_layout_text("东西向庭院，相机朝北观察，入口在南侧")
    assert layout.camera_facing == "北"
    assert layout.entrance_direction == "南"
    # 相机朝北：东在画面右，西在画面左
    assert scene_layout.anchor_screen_side("东", "北") == "画面右侧"
    assert scene_layout.anchor_screen_side("西", "北") == "画面左侧"
    assert scene_layout.anchor_screen_side("南", "北") == "画面中央"
    anchors = scene_layout.anchors_from_objects_text("东侧石狮、西坡古槐、前景石阶")
    assert [a.position for a in anchors] == ["东", "西", "前景"]


def test_reverse_delta_is_orbit_not_mirror():
    layout = scene_layout.SceneLayout(
        camera_facing="北", entrance_direction="南",
        anchors=[
            scene_layout.SceneAnchor(name="石狮", position="东"),
            scene_layout.SceneAnchor(name="古槐", position="西"),
        ],
    )
    sentences = "".join(scene_layout.reverse_delta_sentences(layout))
    assert "180度反打" in sentences
    assert "站在场景南侧朝北观察" in sentences
    assert "石狮（世界东侧）由母版画面右侧转到画面左侧" in sentences
    assert "古槐（世界西侧）由母版画面左侧转到画面右侧" in sentences
    assert "禁止把母版水平镜像翻转" in sentences
    assert "光源位置全部不动" in sentences


def test_high_delta_keeps_azimuth_and_no_swap():
    layout = scene_layout.SceneLayout(camera_facing="北")
    sentences = "".join(scene_layout.high_angle_delta_sentences(layout))
    assert "60度" in sentences and "方位角不变（仍朝北观察）" in sentences
    assert "画面左右不互换" in sentences
    assert "不是反打" in sentences
    assert "180" not in sentences


def test_kernel_scene_roles_compile_with_layout_and_pass_quality_gate():
    layout = scene_layout.SceneLayout(
        camera_facing="北",
        anchors=[scene_layout.SceneAnchor(name="石狮", position="东")],
    )
    reg, ident = _scene_registry(layout)
    facts = asset_facts.resolve_facts(reg, ident, style_zh="国风玄幻")
    packs = kernel.compile_all(facts)
    assert set(packs) == {"location", "location_reverse", "location_high", "master_sheet"}
    reverse = packs["location_reverse"].text
    high = packs["location_high"].text
    assert "180度反打" in reverse and "镜像" in reverse
    assert "画面右侧转到画面左侧" in reverse
    assert "俯瞰" in high and "画面左右不互换" in high
    assert "180 度反打" not in high and "正对面" not in high
    for role, pack in packs.items():
        ok, reason = asset_prompt.validate_view_prompt_quality("scene", role, pack.text)
        assert ok, (role, reason, pack.text)
        assert pack.issues == [], (role, pack.issues)


def test_layout_missing_both_facing_and_positions_blocks_compile():
    reg, ident = _scene_registry(scene_layout.SceneLayout())
    # 坐标系文本也无方位词 → 朝向与锚点方位双缺
    ident.prompt_locks.face = "| 坐标系 | 中央大厅 |\n| 地面 | 青石板 |\n| 固定物件 | 大厅立柱、长桌 |"
    facts = asset_facts.resolve_facts(reg, ident, style_zh="国风玄幻")
    assert "母版主视角朝向" in facts.missing
    assert "固定物件方位" in facts.missing


def test_layout_partial_geometry_is_light_gap_not_blocker():
    from studio_core import asset_prompt_migrate as migrate

    # 只有锚点方位、缺相机朝向：仍有逐件左右互换断言 + 反镜像约束 → 轻缺口
    reg, ident = _scene_registry(scene_layout.SceneLayout(
        anchors=[scene_layout.SceneAnchor(name="石狮", position="画面左侧")],
    ))
    ident.prompt_locks.face = "| 坐标系 | 中央大厅 |\n| 地面 | 青石板 |\n| 固定物件 | 画面左侧石狮、长桌 |"
    old = ident.prompt_locks
    compiled = migrate.compile_identity_locks(reg, ident, old, style_zh="国风玄幻")
    assert "母版主视角朝向" not in compiled.needs_facts
    assert compiled.view_prompts["location_reverse"].count("镜像") >= 1


def test_extraction_persists_structured_layout_and_reuses_across_chapters(tmp_path):
    project = str(tmp_path / "drama")
    asset_store.ensure_empty_v2(project)
    extracted = {
        "characters": [], "props": [],
        "scenes": [{
            "name": "庭院", "lighting": "清晨", "mood": "肃穆",
            "spatial_layout": "东西向庭院，地势西高东低",
            "camera_facing": "北", "entrance_direction": "南",
            "fixed_objects_hint": [
                {"name": "石狮", "position": "东"},
                {"name": "古槐", "position": "西"},
                {"name": "石阶", "position": "前景"},
            ],
        }],
    }
    asset_extract.apply_extracted_assets(project, 1, extracted)
    reg = asset_store.load_registry(project, strict=True)
    ident = next(i for i in reg.identities.values() if i.kind == "scene")
    layout = ident.prompt_locks.scene_layout
    assert layout is not None
    assert layout.camera_facing == "北" and layout.entrance_direction == "南"
    assert {a.name: a.position for a in layout.anchors} == {"石狮": "东", "古槐": "西", "石阶": "前景"}

    # 第二章重提：只补空，不覆盖已确认方位
    asset_extract.apply_extracted_assets(project, 2, {
        "characters": [], "props": [],
        "scenes": [{
            "name": "庭院", "lighting": "黄昏", "mood": "",
            "camera_facing": "南",
            "fixed_objects_hint": [{"name": "石狮", "position": "西"}, {"name": "灯笼", "position": "画面右侧"}],
        }],
    })
    reg = asset_store.load_registry(project, strict=True)
    ident = next(i for i in reg.identities.values() if i.kind == "scene")
    layout = ident.prompt_locks.scene_layout
    assert layout.camera_facing == "北"  # 已有值不被覆盖
    anchors = {a.name: a.position for a in layout.anchors}
    assert anchors["石狮"] == "东" and anchors["灯笼"] == "画面右侧"


def test_legacy_string_hints_upgrade_to_anchors_with_parsed_positions():
    schema = asset_extract.ExtractedSceneSchema.model_validate({
        "name": "庭院", "lighting": "清晨", "mood": "肃穆",
        "fixed_objects_hint": ["东侧石狮", "西坡古槐"],
    })
    assert schema.fixed_objects_hint[0].name == "东侧石狮"
    layout = scene_layout.layout_from_extraction(schema.model_dump())
    assert {a.name: a.position for a in layout.anchors} == {"东侧石狮": "东", "西坡古槐": "西"}


def test_ref_needs_separates_reverse_and_high(tmp_path):
    project = str(tmp_path / "drama")
    asset_store.ensure_empty_v2(project)
    sb = {
        "chapter": 1,
        "segments": [
            {"segment_id": 1, "sub_area": "反打",
             "shots": [{"no": 1, "size": "中景", "move": "固定", "action_cn": "两人对视"}]},
            {"segment_id": 2, "sub_area": "俯瞰",
             "shots": [{"no": 1, "size": "全景", "move": "固定", "action_cn": "纵览全院"}]},
            {"segment_id": 3,
             "shots": [{"no": 1, "size": "全景", "move": "俯拍", "action_cn": "俯瞰人群"},
                       {"no": 2, "size": "中景", "move": "环绕", "action_cn": "绕人物环拍"}]},
        ],
    }
    n1 = asset_timeline.derive_ref_needs(project, 1, 1, storyboard=sb)
    n2 = asset_timeline.derive_ref_needs(project, 1, 2, storyboard=sb)
    n3 = asset_timeline.derive_ref_needs(project, 1, 3, storyboard=sb)
    assert n1.reverse and not n1.high
    assert n2.high and not n2.reverse
    assert n3.reverse and n3.high


def test_ref_plan_high_slot_only_with_need_and_approval(tmp_path):
    project = str(tmp_path / "drama")
    ops = [
        {"op": "add_identity", "entity_id": "ENT-SCN-001", "base_code": "SCN-001",
         "kind": "scene", "canonical_name": "庭院"},
        {"op": "add_look", "entity_id": "ENT-SCN-001", "variant_type": "base",
         "label": "主景", "from": {"chapter": 1}, "design_text": "庭院"},
    ]
    asset_store.mutate_batch(project, expected_revision=0, ops=ops)
    reg = asset_store.load_registry(project, strict=True)
    uid = next(iter(reg.looks))
    for role in ("location", "location_reverse", "location_high"):
        entry = asset_media.ingest(project, _png_bytes(), uid, role, provider_policy="anime")
        asset_media.review(project, uid, entry["media_id"], "approved")
    sb = {
        "chapter": 1,
        "segments": [{
            "segment_id": 1, "frame_mode": "reference",
            "subjects": [{"slot": 1, "entity_id": "ENT-SCN-001", "look_uid": uid}],
            "shots": [{"no": 1, "size": "全景", "move": "固定", "action_cn": "空镜"}],
        }],
    }
    plan = asset_media.build_ref_plan(project, 1, 1, "seedance25", storyboard=sb,
                                      needs=RefNeeds(reverse=True, high=True))
    roles = {s.role for s in plan.slots}
    assert "location_reverse" in roles and "location_high" in roles
    plan_none = asset_media.build_ref_plan(project, 1, 1, "seedance25", storyboard=sb, needs={})
    roles_none = {s.role for s in plan_none.slots}
    assert "location_reverse" not in roles_none and "location_high" not in roles_none


def test_character_side_requires_dual_reference_like_back(tmp_path):
    from server.job_runners import image_runner

    project = str(tmp_path / "drama")
    ops = [
        {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001",
         "kind": "character", "canonical_name": "叶飞"},
        {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base",
         "label": "常服", "from": {"chapter": 1}, "design_text": "灰衣少年"},
    ]
    asset_store.mutate_batch(project, expected_revision=0, ops=ops)
    reg = asset_store.load_registry(project, strict=True)
    uid = next(iter(reg.looks))
    entry = asset_media.ingest(project, _png_bytes(24, 32), uid, "appearance", provider_policy="anime")
    asset_media.review(project, uid, entry["media_id"], "approved")
    idx = asset_media.index(project)
    # 只有半身母图：side 与 back 一样只有 1 张参考
    assert len(image_runner._resolve_reference_data_uris(project, uid, "side", "character")) == 1
    full = asset_media.ingest(project, _png_bytes(24, 32, (80, 40, 20)), uid, "full_body_proportion",
                              provider_policy="anime")
    asset_media.review(project, uid, full["media_id"], "approved")
    refs = image_runner._resolve_reference_data_uris(project, uid, "side", "character")
    assert len(refs) == 2 and refs[0] != refs[1]


def test_side_and_back_prompts_are_camera_orbits_with_occlusion_allowance():
    face = "\n".join([
        "① 脸型骨相：窄长脸", "② 眉形眉势：剑眉", "③ 眼型眼窝：细长眼",
        "④ 瞳色眼神：深黑瞳", "⑤ 鼻型鼻梁：挺拔", "⑥ 唇形唇色：薄唇",
        "⑦ 下颌轮廓：清晰", "⑧ 耳型耳廓：贴颅", "⑨ 唯一标志性特征：左眉尾小痣",
        "⑩ 面部肌肉与肤色：冷白",
    ])
    outfit = "\n".join([
        "① 主色：灰褐色", "② 材质：粗布", "③ 层次：短打",
        "④ 纹样：无", "⑤ 配饰：木牌", "⑥ 磨损：磨白起毛",
    ])
    pl = PromptLocks(
        hair="年龄锚：17 岁\n体型锚：身高约 175cm，头身比 7.5，修长\n发型锚：黑色束发",
        face=face, outfit_form=outfit,
    )
    ident = Identity(entity_id="ENT-CHR-001", base_code="CHR-001", kind="character",
                     canonical_name="叶飞", prompt_locks=pl)
    look = Look(uid="LK-000001", entity_id=ident.entity_id, look_id="CHR-001",
                variant_type="base", label="常服", design_text="灰衣少年",
                from_point=FromPoint(chapter=1))
    reg = AssetRegistry(revision=1, identities={ident.entity_id: ident}, looks={look.uid: look})
    facts = asset_facts.resolve_facts(reg, ident, style_zh="国风玄幻")
    packs = kernel.compile_all(facts)
    for role in ("side", "back"):
        text = packs[role].text
        assert "相机绕人物" in text and "人物不转身" in text
        assert "图 2（CHR-001 正面全身）锁服制与鞋履" in text
        assert len(packs[role].reference_roles) == 2
        assert packs[role].issues == []
    assert "禁止把头转向镜头" in packs["back"].text
    assert "禁止镜像或左右特征互换" in packs["side"].text
    assert "相机绕人物向左移 30–45 度" in packs["three_quarter"].text
    assert "不是让人物转动" in packs["three_quarter"].text