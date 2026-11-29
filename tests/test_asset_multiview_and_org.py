# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from server.app import create_app
from server.core import db
from server.core.provider_router import ProviderRouter
from server.job_runners.base import JobContext
from server.job_runners.image_runner import run_asset_image
from studio_core import (
    asset_extract,
    asset_media,
    asset_prompt,
    asset_render,
    asset_store,
    check_assets_lock,
    project_meta,
)
from studio_core.contracts import RefNeeds


def _png_bytes(width: int = 24, height: int = 32, color=(20, 40, 80)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return buffer.getvalue()


def _seed(project: str, rows: list[tuple[str, str, str, dict]]) -> dict[str, str]:
    ops = []
    for code, kind, name, locks in rows:
        ops.extend([
            {
                "op": "add_identity", "entity_id": "ENT-" + code, "base_code": code,
                "kind": kind, "canonical_name": name, "prompt_locks": locks,
            },
            {
                "op": "add_look", "entity_id": "ENT-" + code, "variant_type": "base",
                "label": "默认", "from": {"chapter": 1}, "design_text": name,
            },
        ])
    asset_store.mutate_batch(project, expected_revision=0, ops=ops)
    reg = asset_store.load_registry(project, strict=True)
    return {lk.look_id: uid for uid, lk in reg.looks.items()}


def _character_row(**overrides):
    row = {
        "code": "CHR-001", "kind": "character",
        "appearance": [
            "① 脸型骨相：窄长脸，下颌线清晰", "② 眉形：剑眉",
            "③ 眼型眼窝：细长丹凤眼", "④ 瞳色反光：杀意起时双目赤红",
            "⑤ 鼻梁山根：挺拔", "⑥ 唇形唇色：薄唇", "⑦ 下颌线：清晰",
            "⑧ 耳廓：贴颅", "⑨ 标志性特征：左眉尾一颗小痣", "⑩ 面部肌肉与肤色：冷白",
        ],
        "costume": [
            "① 主色：灰", "② 材质：粗布", "③ 层次：短打/腰带",
            "④ 纹样：无", "⑤ 配饰：木牌", "⑥ 磨损：局部暗血与泥污染",
        ],
        "height_cm": 175, "head_ratio": 7.5, "age": 17,
        "appearance_lock": (
            "Ye Fei: a 17-year-old Chinese man, narrow face with a defined jawline, sword brows, "
            "almond eyes, deep black irises, straight nose, thin pale lips, close-set ears, "
            "a small mole at the end of his left brow, cool pale skin; grey coarse cloth short jacket, "
            "cotton, outer layer over inner garment with a waist sash, plain pattern, wooden token, "
            "slightly frayed cuffs. 175cm."
        ),
        "short_lock": "Ye Fei: low black hair; narrow face; grey coarse cloth.",
        "voice": "Voice: low and clear; measured pace.",
    }
    row.update(overrides)
    return row


def _scene_row(**overrides):
    row = {
        "code": "SCN-001", "kind": "scene",
        "source_basis": "第 1 章「浓雾弥漫的紫竹林」；方位、地面、固定物件为剧情调度定死。",
        "coordinate": "东西向竹坡，西侧上坡，东侧下坡；窄径自南向北",
        "scale": "竹高 8~12 米，人在林中占画面 1/5",
        "ground": "湿青苔与落叶铺底，踩出的一米宽石板窄径",
        "air": "贴地薄雾 1.5 米以下，逆光可见晨曦光柱",
        "fixed_objects": "径边青石（东侧径边）/ 枯倒断竹（中段北侧）/ 西坡歪颈老竹（西坡顶）",
        "master_prompt": (
            "次世代国风玄幻游戏场景渲染，PBR 材质；紫竹林，清晨，空场，画面只保留竹坡、窄径与固定陈设；"
            "东西向竹坡，西高东低；窄径宽约 1 米，两侧湿青苔与落叶；径边一块青石、一截枯倒断竹、"
            "西坡一株歪颈老竹，三者相对位置固定；贴地薄雾 1.5 米以下，逆光可见晨曦光柱；"
            "16:9 横构图，深景深，边缘到边缘清晰，明亮均匀曝光；画面绝对无人，不出现任何角色或人体；零文字、零标签、零水印。"
        ),
        "space": "A misty bamboo grove with a stone path, fallen bamboo and an old crooked bamboo.",
    }
    row.update(overrides)
    return row


def _approve(project: str, look_uid: str, role: str, color=(20, 40, 80)) -> dict:
    entry = asset_media.ingest(project, _png_bytes(color=color), look_uid, role, provider_policy="anime")
    return asset_media.review(project, look_uid, entry["media_id"], "approved")


def _run_image(project: str, look_uid: str, role: str, tmp_path) -> dict:
    path = str(tmp_path / "jobs.db")
    job = db.create_job(
        "asset_image",
        payload={
            "handler": "asset_image", "project_dir": project, "look_uid": look_uid,
            "role": role, "prompt": "", "model": "", "attempt": 1,
            "provider_policy": "trusted_model_output",
        },
        db_path=path,
    )
    ctx = JobContext(job["id"], payload=job["payload"], db_path=path, job_type="asset_image", project=project)
    try:
        return asyncio.run(run_asset_image(ctx))
    finally:
        ctx.close()


def test_neutral_master_cleanup_and_transient_state_routing(tmp_path):
    project = str(tmp_path / "drama")
    _seed(project, [("CHR-001", "character", "张超", {})])
    ok, reason = asset_prompt._write_one(
        project, {"code": "CHR-001", "kind": "character", "name": "张超"}, _character_row(),
    )
    assert ok, reason
    ident = asset_store.load_registry(project, strict=True).identities["ENT-CHR-001"]
    locks = ident.prompt_locks
    assert locks is not None
    assert locks.master_prompt == locks.view_prompts["appearance"]
    assert "3:4 正面半身定妆照" in locks.master_prompt
    assert "深景深" in locks.master_prompt
    assert "纯白背景（#FFFFFF）" in locks.master_prompt
    assert locks.master_prompt.count("光比") == 1
    assert "3:4 状态变体单图（1536×2048）" in locks.view_prompts["state_view"]
    assert locks.view_prompts["back"] == (
        "张超，17岁，面部线条清晰，身高约 175cm，头身比 7.5，修长挺拔，黑色束发，发丝轮廓清晰；"
        "服装主色以「灰」为唯一准绳；画风整体底色仅作用于环境、光影与整体色调，"
        "不得覆盖或改写服装主色，不另出与服装主色冲突的蓝衣；"
        "① 主色：灰；② 材质：粗布；③ 层次：短打/腰带；④ 纹样：无；⑤ 配饰：木牌；⑥ 磨损：日常轻度穿着痕迹，整洁如新。"
        "3:4 背面全身立姿单图（1536×2048），严格串联参照正面半身母图与正面全身图："
        "完整衔接后脑发束、肩背剪裁、腰带/腰封后结、衣摆长度与鞋履配色；严禁自由换装或出现无光黑剪影/五官，"
        "深景深，纯白背景（#FFFFFF），零文字零水印。"
    )
    for forbidden in ("杀意", "赤红", "发狠", "暗血", "持无鞘", "（玄幻/古风"):
        assert forbidden not in locks.master_prompt
    assert "杀意" in locks.view_prompts["state_view"]
    assert "暗血" in locks.view_prompts["state_view"]

    rendered = asset_render.render_asset_block(project, ident)
    polluted = rendered.replace(locks.master_prompt, locks.master_prompt + "杀意", 1)
    assert any(code == "A10" and level == "FAIL" for code, level, _ in check_assets_lock.check_block("角色", "张超", polluted))


def test_neutral_views_reject_red_glow_and_enforce_costume_primary(tmp_path):
    project = str(tmp_path / "drama")
    _seed(project, [("CHR-001", "character", "叶飞", {})])
    Path(project, "03-画风锁.md").write_text(
        "# 画风锁\n\n## 资产图画风句\n\n```\n"
        "国风玄幻游戏美术，整体底色灰蓝 #656F71，深景深，明亮均匀曝光，纯白背景。\n"
        "```\n",
        encoding="utf-8",
    )
    row = _character_row(
        appearance=[
            "① 脸型骨相：窄长脸，下颌线清晰", "② 眉形：剑眉",
            "③ 眼型眼窝：细长丹凤眼", "④ 瞳色反光：深黑瞳仁，清亮平和，激动时红光逼人",
            "⑤ 鼻梁山根：挺拔", "⑥ 唇形唇色：薄唇", "⑦ 下颌线：清晰",
            "⑧ 耳廓：贴颅", "⑨ 标志性特征：左眉尾一颗小痣", "⑩ 面部肌肉与肤色：冷白",
        ],
        costume=[
            "① 主色：灰褐色", "② 材质：粗布", "③ 层次：短打/腰带",
            "④ 纹样：无", "⑤ 配饰：木牌", "⑥ 磨损：局部泥污染",
        ],
    )
    ok, reason = asset_prompt._write_one(
        project, {"code": "CHR-001", "kind": "character", "name": "叶飞"}, row,
    )
    assert ok, reason
    locks = asset_store.load_registry(project, strict=True).identities["ENT-CHR-001"].prompt_locks
    neutral_roles = ("appearance", "full_body_proportion", "three_quarter", "side", "back", "master_sheet")
    for role in neutral_roles:
        prompt = locks.view_prompts[role]
        assert "红光逼人" not in prompt
        assert "红光" not in prompt
        assert "猩红" not in prompt
        assert "服装主色以「灰褐色」为唯一准绳" in prompt
        assert "不得覆盖或改写服装主色" in prompt
    assert "国风玄幻游戏美术" in locks.view_prompts["appearance"]
    assert "#656F71" not in locks.view_prompts["appearance"]
    assert "红光逼人" in locks.view_prompts["state_view"]

    polluted = asset_render.render_asset_block(project, asset_store.load_registry(project, strict=True).identities["ENT-CHR-001"])
    polluted = polluted.replace(locks.master_prompt, locks.master_prompt + "红光逼人", 1)
    assert any(code == "A10" and level == "FAIL" for code, level, _ in check_assets_lock.check_block("角色", "叶飞", polluted))


def test_legacy_neutral_prompts_are_cleaned_on_read_but_state_is_preserved(tmp_path):
    project = str(tmp_path / "drama")
    _seed(project, [("CHR-001", "character", "叶飞", {
        "master_prompt": "叶飞，深黑瞳仁，激动时红光逼人，纯白背景（#FFFFFF）。",
        "outfit_form": "① 主色：灰褐色\n② 材质：粗布",
        "view_prompts": {
            "appearance": "叶飞，深黑瞳仁，激动时红光逼人，纯白背景（#FFFFFF）。",
            "state_view": "叶飞，激动时红光逼人，纯白背景（#FFFFFF）。",
        },
    })])
    reg = asset_store.load_registry(project, strict=True)
    appearance = asset_prompt.resolve_view_prompt(reg, "CHR-001", role="appearance", project=project)
    state = asset_prompt.resolve_view_prompt(reg, "CHR-001", role="state_view", project=project)
    prompt_state = asset_prompt.prompt_state(project, "CHR-001", "叶飞", "character")
    assert "红光逼人" not in appearance
    assert "纯白背景（#FFFFFF）" in appearance
    assert "服装主色以「灰褐色」为唯一准绳" in appearance
    assert "红光逼人" in state
    assert "服装主色以「灰褐色」为唯一准绳" in state
    assert "红光逼人" not in prompt_state["master_prompt"]
    assert "服装主色以「灰褐色」为唯一准绳" in prompt_state["master_prompt"]


def test_explicit_state_prompt_overrides_extracted_cues(tmp_path):
    project = str(tmp_path / "drama")
    _seed(project, [("CHR-001", "character", "张超", {})])
    state_prompt = (
        "3:4 本章自定义战损状态单图，张超保留窄长脸、剑眉、深色瞳仁与黑色束发，"
        "继续穿着灰色粗布短打、腰带与木牌，衣摆长度和鞋履与基准母图完全一致；"
        "神情冷峻戒备，眼神向下紧盯剑锋，身体微侧、双肩收紧，掌心有可见暗红擦伤，"
        "衣角沾少量泥点；柔和侧顺光与弱补光，深景深，纯白背景（#FFFFFF），零文字零水印。"
    )
    ok, reason = asset_prompt._write_one(
        project, {"code": "CHR-001", "kind": "character", "name": "张超"},
        _character_row(state_prompt=state_prompt),
    )
    assert ok, reason
    locks = asset_store.load_registry(project, strict=True).identities["ENT-CHR-001"].prompt_locks
    assert "本章自定义战损状态单图" in locks.view_prompts["state_view"]
    assert asset_prompt.validate_view_prompt_quality("character", "state_view", locks.view_prompts["state_view"])[0]


def test_all_views_persist_and_single_view_update_does_not_pollute_master(tmp_path):
    project = str(tmp_path / "drama")
    uids = _seed(project, [
        ("CHR-001", "character", "张超", {}),
        ("SCN-001", "scene", "紫竹林", {}),
    ])
    assert asset_prompt._write_one(project, {"code": "CHR-001", "kind": "character", "name": "张超"}, _character_row())[0]
    assert asset_prompt._write_one(project, {"code": "SCN-001", "kind": "scene", "name": "紫竹林"}, _scene_row())[0]
    reg = asset_store.load_registry(project, strict=True)
    char_views = reg.identities["ENT-CHR-001"].prompt_locks.view_prompts
    scene_views = reg.identities["ENT-SCN-001"].prompt_locks.view_prompts
    assert set(char_views) == {"appearance", "full_body_proportion", "three_quarter", "side", "back", "state_view", "master_sheet"}
    assert set(scene_views) == {"location", "location_reverse", "master_sheet"}
    assert set(asset_prompt.build_view_prompts_for_prop("道具主图", "青铜", "一尺", "缺口")) == {"prop_form", "master_sheet"}
    assert set(asset_prompt.build_view_prompts_for_group("群像板", "群像单幅", "灰布")) == {"crowd_uniform", "state_view", "master_sheet"}
    old_master = reg.identities["ENT-CHR-001"].prompt_locks.master_prompt

    with TestClient(create_app()) as client:
        response = client.post("/api/assets/update_prompt", json={
            "project": project, "code": "CHR-001", "name": "张超", "kind": "character",
            "role": "full_body_proportion", "look_uid": uids["CHR-001"],
            "prompt": "3:4 正面全身立姿单图，头顶到鞋底完整入画，纯白背景。",
        })
    assert response.status_code == 200, response.text
    updated = asset_store.load_registry(project, strict=True).identities["ENT-CHR-001"].prompt_locks
    assert updated.master_prompt == old_master
    assert "头顶到鞋底完整入画" in updated.view_prompts["full_body_proportion"]

    with TestClient(create_app()) as client:
        response = client.post("/api/assets/update_prompt", json={
            "project": project, "code": "CHR-001", "name": "张超", "kind": "character",
            "role": "appearance", "look_uid": uids["CHR-001"],
            "force_fields": ["原文依据", "年龄锚"],
            "prompt": "3:4 正面半身定妆照，神情中性，纯白背景。",
        })
    assert response.status_code == 200, response.text
    updated = asset_store.load_registry(project, strict=True).identities["ENT-CHR-001"].prompt_locks
    assert updated.master_prompt == updated.view_prompts["appearance"]
    assert "神情中性" in updated.master_prompt


def test_master_sheet_never_enters_video_ref_plan(tmp_path):
    project = str(tmp_path / "drama")
    uids = _seed(project, [("CHR-001", "character", "张超", {})])
    look_uid = uids["CHR-001"]
    _approve(project, look_uid, "appearance", (10, 10, 10))
    _approve(project, look_uid, "full_body_proportion", (20, 20, 20))
    sheet = _approve(project, look_uid, "master_sheet", (30, 30, 30))
    assert sheet["slot_eligible"] is False
    project_meta.update(project, {"asset_material_mode": "M1", "video_model": "seedance20", "aspect_ratio": "16:9"})
    storyboard = {
        "chapter": 1,
        "segments": [{
            "segment_id": 1, "frame_mode": "reference",
            "subjects": [{"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": look_uid, "look_id": "CHR-001"}],
            "shots": [{"no": 1, "size": "全景", "move": "横移", "action_cn": "张超侧身站立", "cast_overrides": []}],
        }],
    }
    needs = RefNeeds(full=True)
    for model in ("seedance20", "h3"):
        plan = asset_media.build_ref_plan(project, 1, 1, model, storyboard=storyboard, needs=needs)
        roles = {slot.role for slot in plan.slots}
        assert "master_sheet" not in roles
        assert "appearance" in roles
        assert "full_body_proportion" in roles


def test_organization_uniform_inheritance_outsider_contrast_and_extraction_roundtrip(tmp_path):
    project = str(tmp_path / "drama")
    asset_store.ensure_empty_v2(project)
    result = asset_extract.apply_extracted_assets(project, 1, {
        "organizations": [{
            "name": "玄天宗", "aliases": [], "category": "sect", "visual_palette": "灰青",
            "insignia": "玄天木牌", "outsider_contrast_rule": "外来者禁用玄天宗灰青粗布袍与玄天木牌，改穿亮色或深色异宗门衣袍",
            "rank_uniforms": [{
                "rank": "杂役弟子", "palette": "粗布灰衣", "fabric": "粗布",
                "silhouette": "短打杂役袍", "accessories": "杂役木牌", "evidence": "原文",
            }],
        }],
        "characters": [
            {"name": "张超", "role_tag": "杂役弟子", "cast": "灰衣粗布短打", "aliases": [],
             "affiliation": {"org_name": "玄天宗", "rank": "杂役弟子", "membership_status": "member", "evidence": "原文"}},
            {"name": "林客", "role_tag": "外来者", "cast": "深色异宗门衣袍", "aliases": [],
             "affiliation": {"org_name": "青云门", "rank": "访客", "membership_status": "outsider", "evidence": "原文"}},
        ],
        "scenes": [], "props": [],
    })
    assert result["created"]
    reg = asset_store.load_registry(project, strict=True)
    assert reg.organizations["ORG-001"].rank_uniforms[0].palette == "粗布灰衣"
    with TestClient(create_app()) as client:
        listed = client.get("/api/assets/list", params={"project": project, "ep": 1})
    assert listed.status_code == 200, listed.text
    assert listed.json()["organizations"]["ORG-001"]["name"] == "玄天宗"
    assert reg.identities["ENT-CHR-001"].affiliation.membership_status == "member"
    assert reg.identities["ENT-CHR-002"].affiliation.membership_status == "outsider"
    data = {"items": [
        {"code": "CHR-001", "name": "张超", "kind": "character", "first_chapter": 1},
        {"code": "CHR-002", "name": "林客", "kind": "character", "first_chapter": 1},
    ]}
    member_prompt = asset_prompt._batch_user_prompt(project, 1, "character", [data["items"][0]], data)
    outsider_prompt = asset_prompt._batch_user_prompt(project, 1, "character", [data["items"][1]], data)
    assert "同宗同阶制式继承" in member_prompt
    assert "粗布灰衣" in member_prompt
    assert "外来访客视觉排异" in outsider_prompt


def test_provider_dual_endpoint_and_fail_loud(monkeypatch):
    real_client = httpx.AsyncClient
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(b"image").decode("ascii")}]})

    def client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    cfg = SimpleNamespace(
        image_api_base="https://example.test/v1", api_base="https://example.test/v1",
        image_api_key="key", api_key="key", models=SimpleNamespace(image="image-model"), image_size="1024x1024",
    )
    router = ProviderRouter(cfg=cfg)
    assert asyncio.run(router.generate_image("hero", size="1536x2048")) == b"image"
    assert requests[-1].url.path == "/v1/images/generations"
    assert "images" not in json.loads(requests[-1].content)

    ref = "data:image/png;base64,AAA"
    assert asyncio.run(router.generate_image("derived", size="1536x2048", reference_images=[ref])) == b"image"
    assert requests[-1].url.path == "/v1/images/edits"
    assert json.loads(requests[-1].content)["images"] == [{"image_url": ref}]

    def error_handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(400, json={"error": "unsupported image"})

    def error_client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(error_handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", error_client_factory)
    before = len(requests)
    with pytest.raises(RuntimeError, match="已禁止自动回退"):
        asyncio.run(router.generate_image("derived", reference_images=[ref]))
    assert len(requests) == before + 1
    assert requests[-1].url.path == "/v1/images/edits"


def test_image_runner_uses_view_size_hero_reference_and_blocks_missing_hero(tmp_path, monkeypatch):
    project = str(tmp_path / "drama")
    uids = _seed(project, [
        ("CHR-001", "character", "张超", {"master_prompt": "英雄母图", "view_prompts": {
            "appearance": "英雄母图", "full_body_proportion": "全身比例提示词", "back": "背面提示词",
        }}),
        ("SCN-001", "scene", "紫竹林", {"master_prompt": "场景母版", "view_prompts": {
            "location": "场景母版", "location_reverse": "反打场景提示词",
        }}),
        ("CHR-002", "character", "李四", {"master_prompt": "另一角色母图", "view_prompts": {
            "appearance": "另一角色母图", "full_body_proportion": "另一角色全身提示词",
        }}),
    ])
    _approve(project, uids["CHR-001"], "appearance", (10, 20, 30))
    _approve(project, uids["CHR-001"], "full_body_proportion", (20, 30, 40))
    _approve(project, uids["CHR-002"], "appearance", (30, 40, 50))
    _approve(project, uids["SCN-001"], "location", (40, 50, 60))
    calls: list[dict] = []

    async def fake_generate(self, prompt, size="1024x1024", model=None, reference_images=None):
        calls.append({"prompt": prompt, "size": size, "reference_images": reference_images})
        return _png_bytes()

    monkeypatch.setattr(ProviderRouter, "generate_image", fake_generate)
    char_result = _run_image(project, uids["CHR-001"], "full_body_proportion", tmp_path)
    assert char_result["ok"] is True
    assert calls[-1]["prompt"] == "全身比例提示词"
    assert calls[-1]["size"] == "1536x2048"
    assert calls[-1]["reference_images"][0].startswith("data:image/png;base64,")
    assert char_result["media"]["aspect_ratio"] == "3:4"

    back_result = _run_image(project, uids["CHR-001"], "back", tmp_path)
    assert back_result["ok"] is True
    assert calls[-1]["prompt"] == "背面提示词"
    assert calls[-1]["size"] == "1536x2048"
    assert len(calls[-1]["reference_images"]) == 2
    assert all(uri.startswith("data:image/png;base64,") for uri in calls[-1]["reference_images"])
    assert calls[-1]["reference_images"][0] != calls[-1]["reference_images"][1]

    scene_result = _run_image(project, uids["SCN-001"], "location_reverse", tmp_path)
    assert scene_result["ok"] is True
    assert calls[-1]["prompt"] == "反打场景提示词"
    assert calls[-1]["size"] == "2048x1152"
    assert calls[-1]["reference_images"][0].startswith("data:image/png;base64,")
    assert scene_result["media"]["aspect_ratio"] == "16:9"

    before = len(calls)
    blocked = _run_image(project, uids["CHR-002"], "back", tmp_path)
    assert blocked["ok"] is False
    assert blocked["error"] == (
        "生成背面全身（back）前需同时存在「母图 · 半身锁脸（appearance）」与「全身正面（full_body_proportion）」，"
        "防止服化道正反穿帮；请先补齐全身正面或外部手工图生图上传"
    )
    assert len(calls) == before

    with TestClient(create_app()) as client:
        uploaded = client.post(
            "/api/assets/upload-replace",
            files={"file": ("back.png", _png_bytes(), "image/png")},
            data={"look_uid": uids["CHR-002"], "role": "back", "project": project, "provider_policy": "anime"},
        )
        assert uploaded.status_code == 200, uploaded.text
        media_id = uploaded.json()["media_id"]
        reviewed = client.post("/api/assets/review", json={
            "project": project, "look_uid": uids["CHR-002"], "media_id": media_id,
            "role": "back", "decision": "approve",
        })
        assert reviewed.status_code == 200, reviewed.text
        assert reviewed.json()["status"] == "approved"
        assert reviewed.json()["video_ready"] is True
