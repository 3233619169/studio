# -*- coding: utf-8 -*-
"""tests/test_source_manifest.py — source_manifest v2：asset_deps / project_meta / prompt_sha256 / schema upgrade."""
import json
import os

from studio_core import asset_store, project_meta, source_manifest as sm
from studio_core.contracts import SourceManifest


def _setup_v2_project(tmp_path):
    root = tmp_path / "drama"
    (root / "scripts").mkdir(parents=True)
    (root / "storyboard").mkdir()
    (root / "prompts").mkdir()
    (root / "scripts" / "ch-001.md").write_text(
        "## 第 1 章 · 试镜\n\n【场景】竹坡 · 清晨\n\n【镜 1】大全景 ｜ 固定 ｜ 4s\n【动作】雾压着地面。\n",
        encoding="utf-8",
    )
    (root / "03-画风锁.md").write_text("画风锁 V1\n", encoding="utf-8")
    (root / "prompts" / "ch-001.md").write_text("compiled prompt\n", encoding="utf-8")
    project = str(root)
    project_meta.update(project, {"video_model": "seedance20", "aspect_ratio": "16:9", "asset_material_mode": "M1"})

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
                "label": "战损",
                "from": {"chapter": 1, "segment": 1},
                "design_text": "破损青衫",
            },
        ],
    )
    look_uid = res.created[2]["look_uid"]
    (root / "storyboard" / "ch-001.json").write_text(
        json.dumps(
            {
                "version": 1,
                "chapter": 1,
                "style_en": "test style",
                "segments": [
                    {
                        "segment_id": 1,
                        "duration_sec": 5,
                        "summary_cn": "出场",
                        "summary_en": "intro",
                        "subjects": [{"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": look_uid, "name": "叶飞"}],
                        "shots": [{"no": 1, "size": "中景", "move": "固定", "dur_sec": 5, "action_cn": "站立", "action_en": "stand"}],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return project, look_uid


def test_commit_and_look_change_stales_but_rekey_stays_fresh(tmp_path):
    project, look_uid = _setup_v2_project(tmp_path)
    rec = sm.write(project, 1, "web-only")
    assert rec["files"]["project_meta"] == project_meta.digest(project)["sha256"]
    assert sm.status(project, 1) == ("fresh", [])

    # Validated strictly against SourceManifest schema
    SourceManifest.model_validate(sm.read(project))

    # Rekey look_id does NOT change asset_deps -> stays fresh
    rev = asset_store.load_registry(project).revision
    asset_store.mutate_batch(
        project,
        expected_revision=rev,
        ops=[{"op": "rekey_look", "look_uid": look_uid, "new_look_id": "CHR-001-O2"}],
    )
    assert sm.status(project, 1) == ("fresh", [])

    # Editing look design_text changes asset_deps -> stale
    rev = asset_store.load_registry(project).revision
    asset_store.mutate_batch(
        project,
        expected_revision=rev,
        ops=[{"op": "update_look", "look_uid": look_uid, "patch": {"design_text": "玄色长袍"}}],
    )
    st, reasons = sm.status(project, 1)
    assert st == "stale"
    assert "asset_deps" in reasons


def test_project_meta_and_missing_prompt_trigger_stale(tmp_path):
    project, _look_uid = _setup_v2_project(tmp_path)
    sm.write(project, 1, "web-only")
    assert sm.status(project, 1) == ("fresh", [])

    project_meta.update(project, {"aspect_ratio": "9:16"})
    st, reasons = sm.status(project, 1)
    assert st == "stale"
    assert "project_meta" in reasons

    # Recommitting refreshes, then removing prompts/ch-001.md triggers stale
    sm.write(project, 1, "web-only")
    assert sm.status(project, 1) == ("fresh", [])
    os.remove(os.path.join(project, "prompts", "ch-001.md"))
    st2, reasons2 = sm.status(project, 1)
    assert st2 == "stale"
    assert "prompts/ch-001.md" in reasons2


def test_qa_digest_excluded_from_asset_digest_and_files_exclude_legacy_sources(tmp_path):
    project, _look_uid = _setup_v2_project(tmp_path)
    # Create legacy files that must NOT enter v2 files map
    with open(os.path.join(project, "04-素材接线单.md"), "w", encoding="utf-8") as fh:
        fh.write("legacy wiring\n")
    with open(os.path.join(project, "studio_config.json"), "w", encoding="utf-8") as fh:
        fh.write("{}\n")
    with open(os.path.join(project, "ledger.json"), "w", encoding="utf-8") as fh:
        json.dump({"chapters_done": []}, fh)

    from studio_core import asset_timeline

    deps = asset_timeline.chapter_asset_deps(project, 1)
    files = sm.current_files(project, 1)
    assert "04-素材接线单.md" not in files
    assert "studio_config.json" not in files
    assert "ledger.json" not in files
    assert "project_meta" in files

    rec1 = sm.commit_chapter(project, 1, files, deps, "web-only", qa_digest=[{"issue": "ok"}])
    rec2 = sm.commit_chapter(project, 1, files, deps, "web-only", qa_digest=[{"issue": "changed"}])
    assert rec1["asset_deps"]["asset_digest"] == rec2["asset_deps"]["asset_digest"]
    assert sm.status(project, 1) == ("fresh", [])


def test_legacy_v1_schema_stales_once_then_becomes_fresh_after_recompile(tmp_path):
    project, _look_uid = _setup_v2_project(tmp_path)
    legacy_path = sm.manifest_path(project)
    os.makedirs(os.path.dirname(legacy_path), exist_ok=True)
    with open(legacy_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "schema_version": 1,
                "chapters": {
                    "1": {"files": {"scripts/ch-001.md": "sha256:old"}, "status": "fresh"},
                    "2": {"files": {"scripts/ch-002.md": "sha256:old"}, "status": "fresh"},
                },
            },
            fh,
        )

    st, reasons = sm.status(project, 1)
    assert st == "stale"
    assert reasons == ["schema_upgrade"]

    # Recompile chapter 1 -> chapter 1 turns fresh while untouched chapter 2 still flags schema_upgrade
    sm.write(project, 1, "web-only")
    assert sm.status(project, 1) == ("fresh", [])
    assert sm.status(project, 2) == ("stale", ["schema_upgrade"])


def test_scope_hash_and_missing_record(tmp_path):
    project, _ = _setup_v2_project(tmp_path)
    assert sm.status(project, 2) == ("missing", [])
    assert sm.chapter_record(project, 2) == {}

    from studio_core import rule_registry

    deps = rule_registry.depends_on("contract.compile_lock")
    first = sm.scope_hash(project, 1, deps)
    assert first.startswith("sha256:")
    with open(os.path.join(project, "scripts", "ch-001.md"), "a", encoding="utf-8") as fh:
        fh.write("\n【镜 2】特写 ｜ 固定 ｜ 3s\n【动作】剑动。\n")
    assert sm.scope_hash(project, 1, deps) != first
