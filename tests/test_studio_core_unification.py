# -*- coding: utf-8 -*-
"""tests/test_studio_core_unification.py — 验证单核架构 A1+A2 收口与 Web IR 直编链路。"""

from __future__ import annotations

import json
import os
import pathlib
import time

from fastapi.testclient import TestClient

from server.app import create_app


ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_studio_core_packaging_and_zero_legacy_wiring():
    import studio_core
    from studio_core import asset_wiring, compilers, content_gate, contracts, script_structure, shot_planner, storyboard_compiler

    assert studio_core.__file__ is not None
    assert contracts.RefPlanModel.model_validate({"chapter": 1, "segment": 1, "model": "seedance20"}).chapter == 1
    assert contracts.CompiledSegmentBundle(chapter=1, segment_id=1, duration_sec=8).segment_id == 1

    # 兼容垫片已删除：server/core 不再提供第二套模块身份
    for shim in ("storyboard_compiler", "compilers", "asset_manager", "style_lock"):
        assert not (ROOT / "server" / "core" / f"{shim}.py").exists(), f"残留 alias 垫片 {shim}.py"
    assert callable(storyboard_compiler.compile_chapter_text)
    assert callable(compilers.segments_from_storyboard_json)
    assert callable(asset_wiring.parse_wiring_entries)
    assert callable(shot_planner.plan_groups)
    assert callable(script_structure.collect_shots)
    assert callable(content_gate.check_chapter)
    assert not hasattr(script_structure, "main")

    # 确认 CLI 兼容垫片与旧单脚本已经彻底清理
    scripts_py = sorted(p.name for p in (ROOT / "scripts").glob("*.py"))
    assert scripts_py == [
        "check_import_layers.py",
        "clean_workspace.py",
        "export_openapi.py",
        "set_auth_password.py",
        "studio_rules_lint.py",
        "verify_all.py",
    ], f"scripts/ 只允许保留 6 个运维与门禁脚本，实际={scripts_py}"
    assert not (ROOT / "scripts" / "rules").exists()
    assert not (ROOT / "studio_core" / "legacy_h3.py").exists()

    import ast

    offenders: list[str] = []
    for sub in ("server", "studio_core"):
        for py in sorted((ROOT / sub).rglob("*.py")):
            text = py.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        if top in ("build_h3", "legacy_h3", "gate_engine", "rules"):
                            offenders.append(f"{py.relative_to(ROOT)}:{node.lineno}: import {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    top = mod.split(".")[0]
                    names = {a.name for a in node.names}
                    if top in ("build_h3", "legacy_h3", "gate_engine", "rules") or (
                        top == "studio_core" and bool(names & {"build_h3", "legacy_h3"})
                    ) or "legacy_h3" in mod:
                        offenders.append(f"{py.relative_to(ROOT)}:{node.lineno}: from {mod} import {sorted(names)}")
                elif isinstance(node, ast.Attribute) and node.attr == "path":
                    if isinstance(node.value, ast.Name) and node.value.id == "sys":
                        offenders.append(f"{py.relative_to(ROOT)}:{node.lineno}: sys.path")

    assert not offenders, f"server/ 与 studio_core/ 不允许残留 scripts sys.path 或 legacy build_h3 依赖: {offenders}"


def _seed_ir_project(tmp_path: pathlib.Path, *, write_prompt_md: bool = False) -> pathlib.Path:
    import io
    from PIL import Image
    from studio_core import asset_media, asset_store, project_meta

    def _png(color):
        buf = io.BytesIO()
        Image.new("RGB", (16, 9), color).save(buf, format="PNG")
        return buf.getvalue()

    proj = tmp_path / "ir_drama"
    (proj / "storyboard").mkdir(parents=True)
    asset_store.ensure_empty_v2(str(proj))
    project_meta.update(str(proj), {"asset_material_mode": "M1", "video_model": "seedance25", "aspect_ratio": "16:9"})
    asset_store.mutate_batch(
        str(proj),
        expected_revision=0,
        ops=[
            {
                "op": "add_identity",
                "entity_id": "ENT-CHR-001",
                "base_code": "CHR-001",
                "kind": "character",
                "canonical_name": "叶飞",
                "prompt_locks": {
                    "outfit_detail": "Ye Fei: 17-year-old Chinese youth in coarse grey robe",
                    "voice": "Voice: low and calm; measured pace; composed.",
                    "fact_status": "confirmed",
                },
            },
            {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base", "label": "常服", "from": {"chapter": 1}, "design_text": "17岁青年"},
            {
                "op": "add_identity",
                "entity_id": "ENT-SCN-001",
                "base_code": "SCN-001",
                "kind": "scene",
                "canonical_name": "紫竹林",
                "prompt_locks": {
                    "outfit_detail": "Quiet purple bamboo grove under cool morning mist with stone path.",
                    "outfit_form": "16:9 场景母版，深景深，清晰，画面绝对无人",
                    "fact_status": "confirmed",
                },
            },
            {"op": "add_look", "entity_id": "ENT-SCN-001", "variant_type": "base", "label": "主场景", "from": {"chapter": 1}, "design_text": "幽静紫竹林"},
        ],
    )
    reg = asset_store.load_registry(str(proj), strict=True)
    chr_uid = next(u for u, lk in reg.looks.items() if lk.entity_id == "ENT-CHR-001")
    scn_uid = next(u for u, lk in reg.looks.items() if lk.entity_id == "ENT-SCN-001")

    c_res = asset_media.ingest(str(proj), _png((10, 20, 30)), chr_uid, "appearance", provider_policy="anime")
    asset_media.review(str(proj), chr_uid, c_res["media_id"], "approved")
    # 第二张未审图的 full_body_proportion，测试 ref_plan 只选 approved hero
    asset_media.ingest(str(proj), _png((15, 25, 35)), chr_uid, "full_body_proportion", provider_policy="anime")
    s_res = asset_media.ingest(str(proj), _png((40, 50, 60)), scn_uid, "location", provider_policy="anime")
    asset_media.review(str(proj), scn_uid, s_res["media_id"], "approved")

    sb_data = {
        "version": 1,
        "chapter": 1,
        "style_en": "",
        "segments": [
            {
                "segment_id": 1,
                "duration_sec": 6,
                "frame_mode": "reference",
                "summary_cn": "叶飞在紫竹林中挥剑蓄势。",
                "summary_en": "Ye Fei raises his sword inside the purple bamboo grove.",
                "subjects": [
                    {"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": chr_uid, "look_id": "CHR-001", "name": "叶飞"},
                    {"slot": 2, "entity_id": "ENT-SCN-001", "look_uid": scn_uid, "look_id": "SCN-001", "name": "紫竹林"},
                ],
                "shots": [
                    {
                        "no": 1,
                        "size": "中景",
                        "move": "缓推",
                        "dur_sec": 3.0,
                        "action_cn": "叶飞双手握剑沉腰蓄力，竹叶在晨雾中轻颤。",
                        "action_en": "Ye Fei holds his sword low in the mist as bamboo leaves tremble.",
                        "cast_overrides": [],
                        "dialogue": [
                            {"speaker": "叶飞", "line": "今天必须斩断这根紫竹。", "mode": "on_screen"}
                        ],
                    },
                    {
                        "no": 2,
                        "size": "特写",
                        "move": "固定",
                        "dur_sec": 3.0,
                        "action_cn": "叶飞眼神锐利如刃，手腕震颤发力。",
                        "action_en": "Close-up of Ye Fei tightening his grip with fierce focus.",
                        "cast_overrides": [],
                        "dialogue": [],
                    },
                ],
                "soundscape_cn": "山风穿林与衣袂摩擦声。",
                "soundscape_en": "Mountain wind rustling bamboo leaves and coarse cloth.",
                "music_cn": "低沉紧张弦乐铺底。",
                "music_en": "Low tense orchestral strings.",
                "compile_issues": [],
                "prompt_override": None,
                "seedance_override": None,
            }
        ],
    }
    sb_path = proj / "storyboard" / "ch-001.json"
    sb_path.write_text(json.dumps(sb_data, ensure_ascii=False, indent=2), encoding="utf-8")

    if write_prompt_md:
        (proj / "prompts").mkdir(parents=True, exist_ok=True)
        md_path = proj / "prompts" / "ch-001.md"
        md_path.write_text("## 段 1 · 9s\nLEGACY_MD_MARKER_DO_NOT_PARSE\n", encoding="utf-8")
        now_ns = time.time_ns() + 1_000_000_000
        os.utime(md_path, ns=(now_ns, now_ns))

    return proj


def test_web_publish_writes_ref_plan_and_compiles_from_ir_without_md_reparse(tmp_path):
    from server.routers.storyboard import _publish_storyboard_artifacts
    from studio_core.compilers import get_h3_segments_response
    from studio_core.contracts import RefPlan
    from studio_core.storyboard_compiler import load_storyboard

    proj = _seed_ir_project(tmp_path, write_prompt_md=True)
    data = load_storyboard(str(proj), 1)
    assert data is not None

    # Verify segments_from_storyboard_json ignores Markdown text when timestamps are fresh
    resp = get_h3_segments_response(str(proj), 1)
    assert resp["ok"] is True
    assert resp["source"] == "storyboard_json"
    assert resp["count"] == 1
    seg = resp["segments"][0]
    assert "LEGACY_MD_MARKER_DO_NOT_PARSE" not in seg["full_prompt"]
    assert "Image 1 = CHR-001" in seg["full_prompt"]
    assert "@图片1" in seg["seedance_prompt"]

    # Primary image prioritizes video_ready=True via /assets/objects/
    chr_ref = next(r for r in seg["ref_images"] if r["code"] == "CHR-001")
    assert chr_ref["image_url"].startswith("/assets/objects/")

    # Publishing artifacts auto-persists .studio/ref-plans (ref-plan@2) for all target models
    _publish_storyboard_artifacts(
        str(proj),
        1,
        data,
        "## 段 1 · 6s\n[subject_definitions]\nImage 1 = CHR-001\n",
        "## 段 1 · 6s\n[提示词]\nYe Fei (@图片1)\n",
    )
    for model_name in ("h3", "seedance20", "seedance25", "seedance25_flash"):
        plan_file = proj / ".studio" / "ref-plans" / f"ch-001-seg-01-{model_name}.json"
        assert plan_file.is_file(), f"缺少自动落盘的 ref_plan: {plan_file}"
        validated = RefPlan.model_validate_json(plan_file.read_text(encoding="utf-8"))
        assert validated.slots and validated.slots[0].look_id == "CHR-001"
        assert validated.slots[0].video_ready is True


def test_preview_compiled_from_ir_without_prompt_md_or_build_h3(tmp_path):
    proj = _seed_ir_project(tmp_path, write_prompt_md=False)
    assert not (proj / "prompts" / "ch-001.md").exists()
    assert not (proj / ".studio" / "ref-plans").exists()

    client = TestClient(create_app())
    for target in ("h3", "seedance20", "seedance25"):
        res = client.post(
            "/api/prompts/preview-compiled",
            json={
                "stage": "storyboard",
                "target_model": target,
                "scene_type": "combat",
                "style_card": "K01",
                "style_group": "P01",
                "chapter": 1,
                "project_dir": str(proj),
            },
        )
        assert res.status_code == 200, f"{target} preview 失败: {res.text}"
        body = res.json()
        assert body["ok"] is True
        assert "build_h3" not in json.dumps(body, ensure_ascii=False)
        sections = {s["id"]: s for s in body["sections"]}
        assert "storyboard_compiled" in sections
        assert "ref_plan" in sections
        assert "assets/objects/" in sections["ref_plan"]["content"]
        assert "storyboard/ch-001.json" in sections["storyboard_compiled"]["description"]


def test_preview_compiled_incomplete_ir_returns_structured_error_without_build_h3(tmp_path):
    proj = _seed_ir_project(tmp_path, write_prompt_md=False)
    # 清空 SCN-001 空间句锁，模拟未就绪创作草稿
    from studio_core import asset_store
    reg = asset_store.load_registry(str(proj), strict=True)
    asset_store.mutate_batch(
        str(proj),
        expected_revision=reg.revision,
        ops=[{"op": "update_identity", "entity_id": "ENT-SCN-001", "patch": {"prompt_locks": {"outfit_detail": ""}}}],
    )

    client = TestClient(create_app())
    res = client.post(
        "/api/prompts/preview-compiled",
        json={
            "stage": "storyboard",
            "target_model": "seedance20",
            "chapter": 1,
            "project_dir": str(proj),
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is False
    assert "build_h3" not in body["error"]
    assert body["error"]

