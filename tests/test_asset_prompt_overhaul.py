# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from server.app import create_app
from server.core import db
from server.core.provider_router import ProviderRouter
from server.job_runners.base import JobContext
from server.job_runners.asset_runner import run_asset_extract
from studio_core import (
    asset_extract,
    asset_prompt,
    asset_render,
    asset_store,
)


def _character_row(**overrides):
    row = {
        "code": "CHR-001", "kind": "character",
        "appearance": [
            "① 脸型骨相：窄长脸，下颌线清晰", "② 眉形：剑眉",
            "③ 眼型眼窝：细长丹凤眼", "④ 瞳色反光：深褐色瞳仁，清亮平和",
            "⑤ 鼻梁山根：挺拔", "⑥ 唇形唇色：薄唇", "⑦ 下颌线：清晰",
            "⑧ 耳廓：贴颅", "⑨ 标志性特征：左眉尾一颗小痣", "⑩ 面部肌肉与肤色：冷白",
        ],
        "costume": [
            "① 主色：灰", "② 材质：粗布", "③ 层次：短打/腰带/布鞋",
            "④ 纹样：无", "⑤ 配饰：木牌", "⑥ 磨损：袖口轻度起毛",
        ],
        "height_cm": 175, "head_ratio": 7.5, "age": 17,
        "appearance_lock": (
            "Ye Fei: a 17-year-old Chinese man, narrow face with defined jawline, sword brows, "
            "almond eyes, deep brown irises, straight nose, thin pale lips, close-set ears, "
            "a small mole at the end of his left brow, cool pale skin; grey coarse cloth short jacket, "
            "cotton, outer layer over inner garment with waist sash, plain pattern, wooden token, "
            "slightly frayed cuffs. 175cm."
        ),
        "short_lock": "Ye Fei: black tied hair; narrow face; grey coarse cloth.",
        "voice": "Voice: low and clear; measured pace; restrained temperament.",
    }
    row.update(overrides)
    return row


def _scene_row(**overrides):
    row = {
        "code": "SCN-001", "kind": "scene",
        "source_basis": "第 1 章古神塔；空间层级按剧情调度定死。",
        "coordinate": "东西向塔殿，中央主轴线，东侧入口，西侧石柱",
        "scale": "殿高约十二米，人物占画面五分之一",
        "ground": "风化石材地面与浅浮雕纹样",
        "air": "微弱金色光尘与体积侧光",
        "fixed_objects": "东侧入口/中央古塔/西侧石柱",
        "master_prompt": (
            "国风玄幻游戏美术，风格化 CGI 三维半写实渲染与 PBR 材质；古神塔内为前景石门、"
            "中景中央古塔、远景旋转楼梯组成的 16:9 无人全景；东侧入口、中央古塔、西侧石柱"
            "相对坐标固定；柔和侧顺光与弱补光，深景深，边缘到边缘清晰，明亮均匀曝光；"
            "画面绝对无人，零文字零符号。"
        ),
        "space": "An ancient tower hall with an east entrance, a central tower and a west stone pillar.",
    }
    row.update(overrides)
    return row


def _seed(project: str, rows):
    ops = []
    for code, kind, name, locks in rows:
        ops.extend([
            {"op": "add_identity", "entity_id": "ENT-" + code, "base_code": code,
             "kind": kind, "canonical_name": name, "prompt_locks": locks},
            {"op": "add_look", "entity_id": "ENT-" + code, "variant_type": "base",
             "label": "默认", "from": {"chapter": 1}, "design_text": name},
        ])
    asset_store.mutate_batch(project, expected_revision=0, ops=ops)


def test_batch_output_schemas_require_every_view_field():
    schema = json.dumps(asset_prompt.CharacterPromptBatchSchema.model_json_schema(), ensure_ascii=False)
    for field in ("full_body_prompt", "three_quarter_prompt", "side_prompt", "back_prompt",
                  "state_prompt", "master_sheet_prompt", "appearance_lock", "short_lock", "voice"):
        assert field in schema
    with pytest.raises(ValidationError):
        asset_prompt.CharacterPromptBatchSchema.model_validate([{"code": "CHR-001", "kind": "character"}])
    scene_schema = json.dumps(asset_prompt.ScenePropPromptBatchSchema.model_json_schema(), ensure_ascii=False)
    assert "location_reverse_prompt" in scene_schema and "scene_sheet_prompt" in scene_schema
    with pytest.raises(ValidationError):
        asset_prompt.ScenePropPromptBatchSchema.model_validate([{"code": "SCN-001", "kind": "scene"}])


def test_chapter_source_slice_excludes_book_intro(tmp_path):
    project = tmp_path / "drama"
    (project / "chapters").mkdir(parents=True)
    (project / "chapters" / "ch-001.txt").write_text("第一章 叶飞入塔\n叶飞走进古神塔。", encoding="utf-8")
    (project / "00-原著全文.txt").write_text(
        "简介：【神通者】有缘人终成混沌古神！\n\n第一章 叶飞入塔\n叶飞走进古神塔。\n\n第二章 远行\n叶飞离开。",
        encoding="utf-8",
    )
    sliced = asset_prompt._load_chapter_source_text(str(project), 1)
    assert "叶飞入塔" in sliced
    assert "简介" not in sliced and "混沌古神" not in sliced
    (project / "chapters" / "ch-001.txt").unlink()
    sliced = asset_prompt._load_chapter_source_text(str(project), 1)
    assert "叶飞入塔" in sliced and "第二章" not in sliced and "简介" not in sliced


def test_scene_placeholders_merge_and_structured_batch_contract():
    script = "## 第 1 章\n\n【场景】古神塔 · 不明 · 内\n\n【动作】叶飞进入古神塔。\n"
    assets = asset_extract.extract_rule_assets(script, 1)
    assert [item["name"] for item in assets["scenes"]] == ["古神塔"]
    parsed = asset_extract.ExtractedAssetBatchSchema.model_validate({
        "characters": [{
            "name": "叶飞", "age_hint": "17-18岁少年", "gender": "男",
            "hair_canonical": "黑长发高束马尾", "appearance_canonical": "窄长脸，深褐瞳仁",
            "costume_canonical": "灰色粗布短打", "transient_states": ["战斗时双目泛红"],
            "aliases": [], "voice": "", "affiliation": None, "traits": [], "marks": [],
        }],
        "scenes": [{"name": "古神塔 · 不明 · 内", "lighting": "清晨", "mood": "肃穆"}],
        "props": [{"name": "古神印", "prop_type": "vfx_energy_sigil", "material": "金色灵力"}],
        "organizations": [],
    })
    character = asset_extract._clean_candidates([parsed.characters[0].model_dump()], "character")[0]
    assert character["cast"] == "黑长发高束马尾；窄长脸，深褐瞳仁；灰色粗布短打"
    assert character["transient_states"] == ["战斗时双目泛红"]
    scene = asset_extract._clean_candidates([parsed.scenes[0].model_dump()], "scene")[0]
    assert scene["name"] == "古神塔" and scene["sub_zone"] == ""
    assert parsed.props[0].prop_type == "vfx_energy_sigil"


def test_chunk_merge_keeps_organization_affiliation_and_new_fields():
    merged = asset_extract.merge_chunk_extractions([
        {
            "characters": [{"name": "张超", "cast": "灰布短打", "aliases": [],
                            "affiliation": {"org_name": "玄天宗", "rank": "杂役弟子",
                                           "membership_status": "member", "evidence": "原文"}}],
            "scenes": [{"name": "古神塔", "lighting": "清晨", "mood": "肃穆",
                        "spatial_layout": "东西轴线", "fixed_objects_hint": ["东门"]}],
            "props": [{"name": "古神印", "prop_type": "vfx_energy_sigil", "material": "金光",
                       "craftsmanship_and_shape": "环形符纹", "scale_cm": "直径12厘米", "unique_mark": "双环"}],
            "organizations": [{"name": "玄天宗", "aliases": [], "category": "sect",
                               "rank_uniforms": [{"rank": "杂役弟子", "palette": "粗布灰衣"}]}],
        },
        {
            "characters": [{"name": "张超", "cast": "黑布鞋", "aliases": [],
                            "transient_states": ["掌心沾泥"]}],
            "scenes": [{"name": "古神塔", "lighting": "", "mood": "",
                        "fixed_objects_hint": ["西柱"]}],
            "props": [], "organizations": [],
        },
    ])
    assert merged["organizations"][0]["rank_uniforms"][0]["palette"] == "粗布灰衣"
    assert merged["characters"][0]["affiliation"]["rank"] == "杂役弟子"
    assert merged["characters"][0]["transient_states"] == ["掌心沾泥"]
    assert merged["scenes"][0]["fixed_objects_hint"] == [
        {"name": "东门", "position": ""}, {"name": "西柱", "position": ""},
    ]
    assert merged["props"][0]["craftsmanship_and_shape"] == "环形符纹"


def test_marks_dedupe_and_transient_states_never_enter_base_look(tmp_path):
    project = str(tmp_path / "drama")
    asset_store.ensure_empty_v2(project)
    extracted = {
        "characters": [{
            "name": "叶飞", "role_tag": "杂役弟子", "aliases": [],
            "hair_canonical": "黑色高马尾", "appearance_canonical": "窄长脸，深褐瞳仁",
            "costume_canonical": "灰色粗布短打", "transient_states": ["双手崩裂，红光逼人"],
            "marks": [
                {"state_op": "add", "target": "body", "zone": "双手", "kind": "伤",
                 "label": "双手崩裂", "severity": "medium", "evidence": "原文"},
                {"state_op": "add", "target": "body", "zone": "双手握剑处", "kind": "伤",
                 "label": "双手握剑处多处崩裂", "severity": "medium", "evidence": "原文"},
                {"state_op": "add", "target": "body", "zone": "双手", "kind": "伤",
                 "label": "双手崩裂伤", "severity": "medium", "evidence": "原文"},
            ],
        }],
        "scenes": [], "props": [], "organizations": [],
    }
    asset_extract.apply_extracted_assets(project, 1, extracted)
    asset_extract.apply_extracted_assets(project, 1, extracted)
    registry = asset_store.load_registry(project, strict=True)
    ident = registry.identities["ENT-CHR-001"]
    look = next(item for item in registry.looks.values() if item.variant_type == "base")
    assert len(ident.marks) == 1
    assert "红光" not in look.design_text and "崩裂" not in look.design_text
    assert ident.prompt_locks.state_cues == "双手崩裂，红光逼人"


def test_force_refresh_replaces_polluted_unlocked_design(tmp_path):
    project = str(tmp_path / "drama")
    asset_store.ensure_empty_v2(project)
    asset_extract.apply_extracted_assets(project, 1, {
        "characters": [{"name": "张超", "cast": "灰色粗布短打", "aliases": []}],
        "scenes": [], "props": [],
    })
    asset_extract.apply_extracted_assets(project, 1, {
        "characters": [{"name": "张超", "cast": "灰色粗布短打与黑布鞋", "aliases": []}],
        "scenes": [], "props": [],
    }, force=True)
    look = next(item for item in asset_store.load_registry(project, strict=True).looks.values())
    assert look.design_text == "灰色粗布短打与黑布鞋"


def test_measure_cleaning_is_idempotent_and_prop_layout_is_preserved():
    value = "身高约 170cm，头身比 7，身高，身高，修长挺拔"
    expected = "修长挺拔"
    for _ in range(5):
        value = asset_prompt._strip_measure(value)
        assert value == expected
    raw = "纯白无缝背景（#FFFFFF），深景深，边缘到边缘清晰，明亮均匀曝光，光比 1:2.5，柔和正面主光与弱补光"
    assert asset_prompt._strip_rules_preserving_canonical_layout(raw) == raw
    block = "### 形态与材质\n- 材质/颜色：青铜\n- 尺寸参照：全长约90厘米\n- 唯一识别点（必填）：刃口三道缺口\n"
    match = __import__("re").search(
        r"[-*]\s*唯一识别点(?:\s*[（(][^）)]*[）)])?\s*[：:]\s*(.+)", block,
    )
    assert match and match.group(1) == "刃口三道缺口"


def test_transient_filter_has_no_double_commas_and_scene_contradictions_are_removed():
    cleaned, cues = asset_prompt._extract_transient_state_phrases("③ 眼型眼窝：眼窝深陷，眼裂狭长，，红光逼人")
    assert "，，" not in cleaned and "红光" not in cleaned
    assert cues == ["红光逼人"]
    text = asset_prompt._sanitize_scene_text_contradictions("悬浮古神塔三字，零文字、零标签")
    assert "悬浮古神塔三字" not in text
    assert "无任何可读汉字或字母文字" in text and "零文字" in text


def test_all_character_scene_and_prop_views_meet_quality_gate(tmp_path):
    project = str(tmp_path / "drama")
    Path(project).mkdir(parents=True)
    Path(project, "03-画风锁.md").write_text(
        "# 画风锁\n\n## 资产图画风句\n\n```\n"
        "国风玄幻游戏美术，风格化 CGI 三维半写实渲染，雕塑感造型与物理材质（PBR），"
        "低饱和配色与次表面散射材质，整体底色灰蓝 #656F71，深景深，明亮均匀曝光，纯白背景。\n```",
        encoding="utf-8",
    )
    character = asset_prompt.build_view_prompts_for_character(
        project, "CHR-001", "叶飞", 17, "男", "身高约175cm，头身比7.5，修长",
        "黑色高马尾", _character_row()["appearance"], _character_row()["costume"],
        row={"side_prompt": "一句残稿", "state_prompt": "静态展示状态：只在分镜中体现。",
             "master_sheet_prompt": "按锚定三件套与设定"},
    )
    for role, prompt in character.items():
        assert asset_prompt.validate_view_prompt_quality("character", role, prompt)[0], (role, prompt)
    assert "#656F71" not in character["appearance"]
    scene = asset_prompt.build_view_prompts_for_scene(
        project, "SCN-003", "古神塔", "悬浮古神塔三字，深景深，画面绝对无人。",
        "东西轴线", "石材地面", "东门/中央塔/西柱", "A tower hall.",
        row={"location_reverse_prompt": "low quality, blurry, extra objects"},
    )
    for role, prompt in scene.items():
        assert asset_prompt.validate_view_prompt_quality("scene", role, prompt)[0], (role, prompt)
    assert "悬浮古神塔三字" not in scene["location"]
    physical = asset_prompt.build_view_prompts_for_prop("短句", "青铜", "全长90厘米", "刃口缺口")
    energy = asset_prompt.build_view_prompts_for_prop("短句", "金色灵力", "直径12厘米", "双环", prop_kind="vfx_energy_sigil")
    for role, prompt in physical.items():
        assert asset_prompt.validate_view_prompt_quality("prop", role, prompt)[0]
        assert "纯白" in prompt and "深景深" in prompt
    for role, prompt in energy.items():
        assert asset_prompt.validate_view_prompt_quality("prop", role, prompt)[0]
        assert "#0E1116" in prompt and "纯白背景（#FFFFFF）" not in prompt


def test_parse_jsonl_accepts_glued_objects_and_identity_context_keeps_voice(tmp_path):
    rows = asset_prompt.parse_jsonl('{"code":"CHR-001"}{"code":"SCN-001"}\n```json\n{"code":"PRP-001"}\n```')
    assert [row["code"] for row in rows] == ["CHR-001", "SCN-001", "PRP-001"]
    project = str(tmp_path / "drama")
    _seed(project, [("CHR-001", "character", "叶飞", {
        "voice": "Voice: low; measured; restrained.",
        "master_prompt": "叶飞，" + "静态外貌描述" * 80,
    })])
    registry = asset_store.load_registry(project, strict=True)
    look = next(item for item in registry.looks.values())
    asset_store.mutate_batch(project, expected_revision=registry.revision, ops=[{
        "op": "update_look", "look_uid": look.uid,
        "patch": {"design_text": "角色静态外貌描述" * 80},
    }])
    registry = asset_store.load_registry(project, strict=True)
    line = asset_prompt._identity_context_line(registry, "CHR-001", "叶飞")
    assert line.endswith("音色：Voice: low; measured; restrained.）")


def test_targets_self_heal_short_negative_and_template_leaks(tmp_path):
    project = str(tmp_path / "drama")
    _seed(project, [
        ("CHR-001", "character", "叶飞", {"master_prompt": "短句", "view_prompts": {}}),
        ("SCN-001", "scene", "古神塔", {
            "master_prompt": "16:9 无人场景，深景深。",
            "view_prompts": {"location_reverse": "low quality, blurry, extra objects"},
        }),
        ("PRP-001", "prop", "古神印", {
            "master_prompt": "按锚定三件套与设定", "four_panel_prompt": "按块内内容",
            "view_prompts": {},
        }),
    ])
    targets, _missing = asset_prompt._targets_detail(project, {"items": []}, 1, force=False)
    assert {item["code"] for item in targets} == {"CHR-001", "SCN-001", "PRP-001"}


def test_repair_is_dry_run_then_atomic_idempotent_and_offline(tmp_path):
    project = str(tmp_path / "drama")
    _seed(project, [
        ("CHR-001", "character", "叶飞", {
            "body": "身高约 170cm，头身比 7，身高，身高，修长挺拔",
            "hair": "年龄锚：17 岁\n体型锚：身高约 170cm，头身比 7，修长\n发型锚：黑色高马尾",
            "face": "① 脸型骨相：窄长脸，，红光逼人",
            "outfit_form": "① 主色：灰\n② 材质：粗布\n⑥ 磨损：暗血与泥污",
            "master_prompt": "按锚定三件套与设定",
            "four_panel_prompt": "勿在本块复制长文",
            "view_prompts": {"appearance": "low quality, blurry"},
        }),
        ("SCN-001", "scene", "古神塔", {
            "master_prompt": "悬浮古神塔三字，16:9，深景深，画面绝对无人。",
            "view_prompts": {"location_reverse": "low quality, blurry, extra objects"},
        }),
        ("PRP-001", "prop", "古神印", {
            "prop_kind": "vfx_energy_sigil",
            "master_prompt": "", "four_panel_prompt": "", "view_prompts": {},
            "outfit_detail": "- 材质/颜色：金色灵力\n- 尺寸参照：直径12厘米\n- 唯一识别点（必填）：双环",
        }),
    ])
    before = asset_store.load_registry(project, strict=True).revision
    dry = asset_prompt.repair_registry_prompts(project, apply_write=False)
    assert dry["changed"] == 3 and dry["ops"] > 0
    assert asset_store.load_registry(project, strict=True).revision == before
    applied = asset_prompt.repair_registry_prompts(project, apply_write=True)
    assert applied["changed"] == 3
    registry = asset_store.load_registry(project, strict=True)
    for ident in registry.identities.values():
        for role, prompt in ident.prompt_locks.view_prompts.items():
            assert asset_prompt.validate_view_prompt_quality(ident.kind, role, prompt)[0], (ident.base_code, role, prompt)
    assert "红光" not in registry.identities["ENT-CHR-001"].prompt_locks.face
    assert "，，" not in registry.identities["ENT-CHR-001"].prompt_locks.face
    assert "悬浮古神塔三字" not in registry.identities["ENT-SCN-001"].prompt_locks.master_prompt
    assert registry.identities["ENT-PRP-001"].prompt_locks.prop_kind == "vfx_energy_sigil"
    second = asset_prompt.repair_registry_prompts(project, apply_write=True)
    assert second["changed"] == 0 and second["ops"] == 0
    revision = registry.revision
    for kind, filename in (("character", "人物提示词.md"), ("scene", "场景提示词.md"), ("prop", "道具提示词.md")):
        text = Path(project, "assets", filename).read_text(encoding="utf-8")
        assert f"revision={revision}" in text
        assert not asset_prompt._TEMPLATE_META_LEAK_RE.search(text.replace("{{TODO_", ""))
        assert not asset_prompt._NEGATIVE_SOUP_RE.search(text)


def test_export_import_are_real_and_refresh_registry(tmp_path):
    project = str(tmp_path / "drama")
    _seed(project, [("CHR-001", "character", "叶飞", {})])
    with TestClient(create_app()) as client:
        exported = client.get("/api/assets/prompts/export", params={"project": project, "chapter": 1, "stage": "prompt"})
        assert exported.status_code == 200, exported.text
        payload = exported.json()
        assert payload["batch_total"] == 1 and payload["batches"][0]["items"][0]["code"] == "CHR-001"
        assert "第 N 章出场角色与环境描写" not in json.dumps(payload, ensure_ascii=False)
        imported = client.post("/api/assets/prompts/import", json={
            "project": project, "chapter": 1,
            "raw": json.dumps(_character_row(), ensure_ascii=False),
        })
        assert imported.status_code == 200, imported.text
        assert imported.json()["written"] == 1 and imported.json()["failed"] == 0
    registry = asset_store.load_registry(project, strict=True)
    assert registry.identities["ENT-CHR-001"].prompt_locks.master_prompt
    projected = Path(project, "assets", "人物提示词.md").read_text(encoding="utf-8")
    assert f"revision={registry.revision}" in projected and "{{TODO_" not in projected


def test_provider_blocks_empty_prompt_and_sets_high_fidelity(monkeypatch):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(b"image").decode("ascii")}]})

    real_client = httpx.AsyncClient

    def client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    cfg = SimpleNamespace(
        image_api_base="https://example.test/v1", api_base="https://example.test/v1",
        image_api_key="key", api_key="key", models=SimpleNamespace(image="gpt-image-2"),
        image_size="1024x1024", image_quality="high",
    )
    router = ProviderRouter(cfg=cfg)
    with pytest.raises(ValueError, match="生图提示词为空"):
        asyncio.run(router.generate_image("   "))
    assert requests == []
    assert asyncio.run(router.generate_image("完整提示词", reference_images=["data:image/png;base64,AAA"])) == b"image"
    payload = json.loads(requests[-1].content)
    assert payload["input_fidelity"] == "high" and payload["quality"] == "high"


def test_asset_extract_runner_uses_structured_output_and_syncs_projections(tmp_path, monkeypatch):
    project = str(tmp_path / "drama")
    Path(project, "chapters").mkdir(parents=True)
    Path(project, "scripts").mkdir(parents=True)
    Path(project, "chapters", "ch-001.txt").write_text("第一章 入塔\n叶飞走进古神塔。", encoding="utf-8")
    Path(project, "scripts", "ch-001.md").write_text(
        "## 第 1 章\n\n【场景】古神塔 · 不明 · 内\n\n【动作】叶飞进入古神塔。\n\n叶飞：塔醒了。\n",
        encoding="utf-8",
    )
    Path(project, "00-原著全文.txt").write_text("简介：【神通者】混沌古神\n第一章 入塔\n叶飞走进古神塔。", encoding="utf-8")
    asset_store.ensure_empty_v2(project)
    captured = {}

    class FakeRouter:
        def __init__(self, project_dir=None):
            self.cfg = SimpleNamespace(models=SimpleNamespace(text="fake"), script_reasoning_effort="")

    def fake_build_agent(*args, **kwargs):
        captured["output_schema"] = kwargs.get("output_schema")
        return SimpleNamespace()

    async def fake_stream(agent, system_prompt, user_prompt):
        assert "混沌古神" not in user_prompt
        yield "text", json.dumps({
            "characters": [{"name": "叶飞", "role_tag": "少年", "aliases": [],
                            "hair_canonical": "黑色高马尾", "appearance_canonical": "窄长脸，深褐瞳仁",
                            "costume_canonical": "灰色粗布短打", "transient_states": []}],
            "scenes": [], "props": [], "organizations": [],
        }, ensure_ascii=False)

    monkeypatch.setattr("server.core.provider_router.ProviderRouter", FakeRouter)
    monkeypatch.setattr("server.core.structured_llm.build_text_agent", fake_build_agent)
    monkeypatch.setattr("server.core.structured_llm.run_agent_stream", fake_stream)
    monkeypatch.setattr("server.state.get_active_project_dir", lambda _value=None: project)

    async def fake_fill(target_dir, chapter, data, force=False, **kwargs):
        registry = asset_store.load_registry(target_dir, strict=True)
        for ident in registry.identities.values():
            if ident.kind == "character":
                row = _character_row(code=ident.base_code, name=ident.canonical_name)
            elif ident.kind == "scene":
                row = _scene_row(code=ident.base_code, name=ident.canonical_name)
            else:
                continue
            ok, reason = asset_prompt._write_one(
                target_dir, {"code": ident.base_code, "kind": ident.kind, "name": ident.canonical_name}, row,
            )
            assert ok, reason
        return {"ok": len(registry.identities), "failed": 0}, []

    monkeypatch.setattr("server.services.asset_service.fill_prompts", fake_fill)
    job = db.create_job(
        "asset_extract",
        payload={"handler": "asset_extract", "project": project, "chapter": 1},
        db_path=str(tmp_path / "jobs.db"),
    )
    ctx = JobContext(job["id"], payload=job["payload"], db_path=str(tmp_path / "jobs.db"),
                    job_type="asset_extract", project=project)
    try:
        result = asyncio.run(run_asset_extract(ctx))
    finally:
        ctx.close()
    assert result["ok"] is True
    assert captured["output_schema"] is asset_extract.ExtractedAssetBatchSchema
    registry = asset_store.load_registry(project, strict=True)
    for filename in ("人物提示词.md", "场景提示词.md", "道具提示词.md"):
        text = Path(project, "assets", filename).read_text(encoding="utf-8")
        assert f"revision={registry.revision}" in text and "{{TODO_" not in text
