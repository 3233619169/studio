# -*- coding: utf-8 -*-
"""P6 运行记录归档：判据、dry-run、幂等、恢复与读取侧。"""

import json
import os
import sys
import time
from datetime import datetime

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import episode_plan_jobs  # noqa: E402
import pipeline_run  # noqa: E402
import run_archive  # noqa: E402


def _iso(days_ago):
    return datetime.fromtimestamp(time.time() - days_ago * 86400).astimezone() \
        .isoformat(timespec="seconds")


def _write_run(project, name, status, updated, schema_version=2):
    directory = os.path.join(str(project), ".studio", "runs")
    os.makedirs(directory, exist_ok=True)
    payload = {"id": name, "project": str(project), "ep": 1, "style": "v",
               "status": status, "stages": [], "current_ep": 1, "needs_input": None,
               "created_at": updated, "updated_at": updated}
    if schema_version is not None:
        payload["schema_version"] = schema_version
    with open(os.path.join(directory, name + ".json"), "w", encoding="utf-8") as stream:
        json.dump(payload, stream)


def _write_job(project, job_id, status, updated):
    directory = os.path.join(str(project), ".studio", "episode-plan-jobs", job_id)
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, "state.json"), "w", encoding="utf-8") as stream:
        json.dump({"job_id": job_id, "status": status, "updated_at": updated}, stream)
    with open(os.path.join(directory, "events.jsonl"), "w", encoding="utf-8") as stream:
        stream.write('{"sequence":1}\n')
    os.utime(directory, (updated, updated))


def _write_history(project, name, content, mtime):
    directory = os.path.join(str(project), "assets", "ref", ".history")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, name)
    with open(path, "wb") as stream:
        stream.write(content)
    os.utime(path, (mtime, mtime))
    return path


def _tree(root):
    return run_archive._tree_state(str(root))


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("DRAMA_STUDIO_RUNS_DIR", raising=False)
    monkeypatch.delenv("DRAMA_RUN_ARCHIVE_AUTO", raising=False)


@pytest.fixture
def project(tmp_path):
    directory = tmp_path / "projects" / "demo"
    directory.mkdir(parents=True)
    return directory


def _runs_fixture(project):
    for index in range(5):
        _write_run(project, "run_old_%d" % index, "done", _iso(90))
    _write_run(project, "run_new", "done", _iso(0))
    _write_run(project, "run_running", "running", _iso(0))
    _write_run(project, "run_failed_old", "failed", _iso(90))


def test_runs_archive_keeps_running_and_latest(project):
    _runs_fixture(project)
    plan = run_archive.archive_project(project, before_days=30, dry_run=False)

    assert plan["applied"] is True
    assert plan["changed"] == 5
    hot = sorted(name for name in os.listdir(os.path.join(str(project), ".studio", "runs")))
    assert hot == ["run_failed_old.json", "run_new.json", "run_running.json"]
    index = run_archive.load_index(project)
    assert index["totals"]["run_count"] == 5
    assert sum(item["run_count"] for item in index["bundles"]) == 5


def test_dry_run_does_not_touch_disk(project):
    _runs_fixture(project)
    before = _tree(project)
    plan = run_archive.archive_project(project, before_days=30, dry_run=True)
    after = _tree(project)

    assert plan["dry_run"] is True and plan["changed"] == 0
    assert len(plan["candidates"]) == 5
    assert before == after
    assert not os.path.isdir(run_archive.archive_dir(project))


def test_second_run_is_noop(project):
    _runs_fixture(project)
    run_archive.archive_project(project, before_days=30, dry_run=False)
    first = _tree(project)
    index_path = os.path.join(run_archive.archive_dir(project), "index.json")
    with open(index_path, encoding="utf-8") as stream:
        first_index = stream.read()
    second = run_archive.archive_project(project, before_days=30, dry_run=False)
    with open(index_path, encoding="utf-8") as stream:
        second_index = stream.read()

    assert second["changed"] == 0
    assert _tree(project) == first
    assert second_index == first_index
    assert len(run_archive.load_index(project)["bundles"]) == 1


def test_interrupted_and_needs_input_never_archived(project):
    _write_run(project, "run_done_old", "done", _iso(90))
    _write_run(project, "run_done_new", "done", _iso(0))
    _write_run(project, "run_interrupted", "interrupted", _iso(90))
    _write_run(project, "run_needs", "needs_input", _iso(90))
    run_archive.archive_project(project, before_days=30, dry_run=False)

    hot = set(os.listdir(os.path.join(str(project), ".studio", "runs")))
    assert hot == {"run_done_new.json", "run_interrupted.json", "run_needs.json"}


def test_read_side_after_archive(project, tmp_path):
    _runs_fixture(project)
    run_archive.archive_project(project, before_days=30, dry_run=False)

    listed = pipeline_run.list_runs(root=str(tmp_path), status="all", limit=20)
    names = {row["run_id"] for row in listed["runs"]}
    assert names == {"run_new", "run_running", "run_failed_old"}
    assert not any(run_archive.ARCHIVE_DIRNAME in path
                   for path in pipeline_run._iter_run_files(str(tmp_path)))
    recovered = pipeline_run.recover_all(root=str(tmp_path))
    assert recovered == ["run_running"]


def test_jobs_archive_keeps_active_interrupted_and_latest_failed(project, tmp_path):
    _write_job(project, "aa0001", "completed", time.time() - 90 * 86400)
    _write_job(project, "aa0002", "completed", time.time() - 91 * 86400)
    _write_job(project, "ab0001", "failed", time.time() - 90 * 86400)
    _write_job(project, "ab0002", "failed", time.time())
    _write_job(project, "ac0001", "queued", time.time())
    _write_job(project, "ad0001", "interrupted", time.time() - 90 * 86400)

    plan = run_archive.archive_project(project, before_days=30, dry_run=False)

    hot = set(os.listdir(os.path.join(str(project), ".studio", "episode-plan-jobs")))
    assert hot == {"ab0002", "ad0001", "ac0001"}
    assert plan["counts"]["jobs"] == 3
    assert episode_plan_jobs.recover_jobs(str(tmp_path)) == ["ac0001"]


def test_asset_history_keeps_referenced_and_latest_three(project):
    base = time.time() - 90 * 86400
    for index in range(5):
        _write_history(project, "CHR-001_2024010%d_010101.png" % index,
                       b"asset-%d" % index, base)
    os.makedirs(os.path.join(str(project), "assets"), exist_ok=True)
    with open(os.path.join(str(project), "assets", "asset_provenance.json"), "w",
              encoding="utf-8") as stream:
        json.dump({"artifacts": [{"artifact": {
            "path": "assets/ref/.history/CHR-001_20240100_010101.png"}}]}, stream)

    run_archive.archive_project(project, before_days=30, dry_run=False)

    hot = sorted(os.listdir(os.path.join(str(project), "assets", "ref", ".history")))
    assert hot == ["CHR-001_20240100_010101.png", "CHR-001_20240102_010101.png",
                   "CHR-001_20240103_010101.png", "CHR-001_20240104_010101.png"]
    assert run_archive._history_key(hot[0]) == ("CHR-001", "", "20240100010101")


def test_restore_is_byte_identical_and_idempotent(project):
    _runs_fixture(project)
    with open(os.path.join(str(project), ".studio", "runs", "run_old_0.json"),
              encoding="utf-8") as stream:
        original = stream.read()
    plan = run_archive.archive_project(project, before_days=30, dry_run=False)

    first = run_archive.restore(project, plan["bundle"], dry_run=False)
    with open(os.path.join(str(project), ".studio", "runs", "run_old_0.json"),
              encoding="utf-8") as stream:
        restored = stream.read()
    second = run_archive.restore(project, plan["bundle"], dry_run=False)

    assert first["restored"] == 5
    assert restored == original
    assert second["restored"] == 0
    assert second["skipped"] == 5


def test_restore_refuses_conflicting_target(project):
    _runs_fixture(project)
    plan = run_archive.archive_project(project, before_days=30, dry_run=False)
    target = os.path.join(str(project), ".studio", "runs", "run_old_0.json")
    with open(target, "w", encoding="utf-8") as stream:
        stream.write("different")

    with pytest.raises(ValueError, match="拒绝覆盖"):
        run_archive.restore(project, plan["bundle"], dry_run=False)


def test_load_index_falls_back_to_manifests(project):
    _runs_fixture(project)
    plan = run_archive.archive_project(project, before_days=30, dry_run=False)
    index_path = os.path.join(run_archive.archive_dir(project), "index.json")
    with open(index_path, "w", encoding="utf-8") as stream:
        stream.write("{broken")

    index = run_archive.load_index(project)
    assert [item["bundle_id"] for item in index["bundles"]] == [plan["bundle"]]
    assert index["totals"]["run_count"] == 5


def test_maybe_archive_defaults_to_dry_run(project, monkeypatch):
    _runs_fixture(project)
    result = run_archive.maybe_archive(str(project))
    assert result["dry_run"] is True and result["changed"] == 0
    assert not os.path.isdir(run_archive.archive_dir(project))

    monkeypatch.setenv("DRAMA_RUN_ARCHIVE_AUTO", "1")
    result = run_archive.maybe_archive(str(project))
    assert result["applied"] is True and result["changed"] == 5
