"""Service-layer transaction and failure-semantics regressions."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from server.services import novel_service, script_service, storyboard_service
from studio_core import fsio


def _snapshot(project: Path) -> dict[str, bytes]:
    return {
        path.relative_to(project).as_posix(): path.read_bytes()
        for path in project.rglob("*")
        if path.is_file() and ".studio/locks" not in path.relative_to(project).as_posix()
    }


def test_artifact_transaction_rolls_back_replaced_and_new_files(tmp_path, monkeypatch):
    old = tmp_path / "old.txt"
    old.write_bytes(b"old")
    old_mtime_ns = old.stat().st_mtime_ns
    real_replace = os.replace
    failed = False

    def fail_new_once(src, dst):
        nonlocal failed
        if str(dst).endswith("new.txt") and not failed:
            failed = True
            raise OSError("injected replace failure")
        return real_replace(src, dst)

    monkeypatch.setattr(fsio.os, "replace", fail_new_once)
    with pytest.raises(OSError, match="injected"):
        with fsio.transaction(str(tmp_path)):
            fsio.write_atomic(str(old), "new")
            fsio.write_atomic(str(tmp_path / "new.txt"), "half")
    assert old.read_bytes() == b"old"
    assert old.stat().st_mtime_ns == old_mtime_ns
    assert not (tmp_path / "new.txt").exists()


def test_script_gate_failure_rolls_back_script_and_runtime_state(tmp_path, monkeypatch):
    script = tmp_path / "scripts" / "ch-001.md"
    state = tmp_path / ".studio" / "script-state.json"
    script.parent.mkdir()
    state.parent.mkdir()
    script.write_text("old script", encoding="utf-8")
    state.write_text('{"old": true}', encoding="utf-8")

    def broken_gate(*_args, **_kwargs):
        state.write_text('{"partial": true}', encoding="utf-8")
        raise OSError("gate state write failed")

    monkeypatch.setattr(script_service.script_state, "run_gate", broken_gate)
    with pytest.raises(OSError, match="gate state"):
        script_service.save_draft(str(tmp_path), 1, "new script", gate=True)
    assert script.read_text(encoding="utf-8") == "old script"
    assert state.read_text(encoding="utf-8") == '{"old": true}'


def test_chapter_write_failure_rolls_back_slices_index_and_manifest(tmp_path, monkeypatch):
    source = tmp_path / "00-原著全文.txt"
    source.write_text("第1章 新一\n正文一\n第2章 新二\n正文二", encoding="utf-8")
    chapters = tmp_path / "chapters"
    chapters.mkdir()
    (chapters / "ch-001.txt").write_text("old slice", encoding="utf-8")
    (tmp_path / "00-原著章节.md").write_text("old index", encoding="utf-8")
    (tmp_path / ".studio").mkdir()
    (tmp_path / ".studio" / "chapter-split.json").write_text('{"old": true}', encoding="utf-8")
    before = _snapshot(tmp_path)
    real_replace = os.replace
    failed = False

    def fail_manifest_once(src, dst):
        nonlocal failed
        if str(dst).endswith("chapter-split.json") and not failed:
            failed = True
            raise OSError("manifest replace failed")
        return real_replace(src, dst)

    monkeypatch.setattr(fsio.os, "replace", fail_manifest_once)
    with pytest.raises(OSError, match="manifest replace"):
        novel_service.parse_chapters(str(tmp_path), force=True)
    assert _snapshot(tmp_path) == before


def test_upload_never_overwrites_canonical_source(tmp_path):
    source = tmp_path / "00-原著全文.txt"
    source.write_text("canonical", encoding="utf-8")
    from server.services.errors import ServiceError

    with pytest.raises(ServiceError) as exc_info:
        novel_service.upload_source(str(tmp_path), "replacement")
    assert exc_info.value.status_code == 409
    assert source.read_text(encoding="utf-8") == "canonical"


@pytest.mark.parametrize("dependency", ["source_manifest", "ref_plan"])
def test_storyboard_dependent_failure_rolls_back_primary_commit(tmp_path, monkeypatch, dependency):
    from tests.test_studio_core_unification import _seed_ir_project
    from studio_core.storyboard_compiler import load_storyboard

    project = _seed_ir_project(tmp_path, write_prompt_md=True)
    # Establish a complete previous publication, including manifest and ref plans.
    data = load_storyboard(str(project), 1)
    storyboard_service.publish_artifacts(str(project), 1, data, "old h3", "old seedance")
    before = _snapshot(project)
    before_mtimes = {
        path.relative_to(project).as_posix(): path.stat().st_mtime_ns
        for path in project.rglob("*") if path.is_file() and ".studio/locks" not in path.relative_to(project).as_posix()
    }

    def fail(*_args, **_kwargs):
        raise OSError(f"{dependency} write failed")

    if dependency == "source_manifest":
        monkeypatch.setattr(storyboard_service.source_manifest, "write", fail)
    else:
        monkeypatch.setattr(storyboard_service, "ensure_chapter_ref_plans", fail)
    with pytest.raises(OSError, match=f"{dependency} write failed"):
        storyboard_service.publish_artifacts(str(project), 1, data, "new h3", "new seedance")
    assert _snapshot(project) == before
    assert {
        path.relative_to(project).as_posix(): path.stat().st_mtime_ns
        for path in project.rglob("*") if path.is_file() and ".studio/locks" not in path.relative_to(project).as_posix()
    } == before_mtimes


def test_script_save_without_gate_keeps_response_shape(tmp_path):
    result = script_service.save_draft(str(tmp_path), 2, "draft", gate=False)
    assert result["ok"] is True
    assert result["file"] == "scripts/ch-002.md"
    assert result["gate_status"] == "not_run"
    assert result["source_hash"].startswith("sha256:")
    assert set(result) == {
        "ok", "ep", "chars", "file", "gate_status", "issues", "source_hash", "gate_at", "message"
    }
