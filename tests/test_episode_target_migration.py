import json
import tempfile

from pathlib import Path

import sys

sys.path.insert(0, "scripts")

import migrate_episode_targets
import episode_plan


def test_target_migration_upgrades_legacy_episode_plan_schema():
    with tempfile.TemporaryDirectory(prefix="target-migration-") as root:
        project = Path(root) / "projects" / "sample"
        project.mkdir(parents=True)
        source = "第一章 标题\n甲\n乙"
        (project / "00-原著全文.txt").write_text(source, encoding="utf-8")
        plan = episode_plan.build_semantic_plan(source, {"episodes": [{
            "ep": 1, "episode_id": "EP-001", "title": "第一集",
            "entering_state": "进入", "hook": "钩子", "goal": "目标",
            "opposition": "阻力", "first_strategy": "策略", "turn": "转折",
            "local_payoff": "兑现", "exit_state": "出口", "next_episode_first_action": "下一集",
            "source_spans": [{"chapter": 1, "start_line": 1, "end_line": 3, "source_refs": ["CH-001"]}],
        }]})
        plan["schema_version"] = 1
        plan["target_episodes"] = 90
        plan["capacity"] = {"requested_episodes": 90}
        plan.pop("episode_count", None)
        for chapter in plan["source_index"]:
            chapter.pop("source_hash", None)
        plan_path = project / "episode_plan.json"
        plan_path.write_text(json.dumps(plan), encoding="utf-8")

        migrate_episode_targets.migrate_workspace(root, apply=True)
        migrated = json.loads(plan_path.read_text(encoding="utf-8"))

        assert migrated["schema_version"] == 2
        assert migrated["episode_count"] == 1
        assert migrated["source_index"][0]["source_hash"]


def test_target_migration_uses_archived_source_to_preserve_append_eligibility():
    with tempfile.TemporaryDirectory(prefix="target-migration-") as root:
        project = Path(root) / "projects" / "sample"
        source_archive = project / "sources" / "novel" / "original.txt"
        source_archive.parent.mkdir(parents=True)
        project.mkdir(exist_ok=True)
        old_source = "第一章 旧章\n甲\n乙"
        current_source = old_source + "\n\n第二章 新章\n丙\n丁"
        source_archive.write_text(old_source, encoding="utf-8")
        (project / "00-原著全文.txt").write_text(current_source, encoding="utf-8")
        plan = episode_plan.build_semantic_plan(old_source, {"episodes": [{
            "ep": 1, "episode_id": "EP-001", "title": "旧集",
            "entering_state": "进入", "hook": "钩子", "goal": "目标",
            "opposition": "阻力", "first_strategy": "策略", "turn": "转折",
            "local_payoff": "兑现", "exit_state": "出口", "next_episode_first_action": "下一集",
            "source_spans": [{"chapter": 1, "start_line": 1, "end_line": 3,
                              "source_refs": ["CH-001"]}],
        }]})
        plan["schema_version"] = 1
        plan.pop("episode_count", None)
        for chapter in plan["source_index"]:
            chapter.pop("source_hash", None)
        (project / "episode_plan.json").write_text(json.dumps(plan), encoding="utf-8")

        migrate_episode_targets.migrate_workspace(root, apply=True)
        migrated = json.loads((project / "episode_plan.json").read_text(encoding="utf-8"))
        append = episode_plan.append_source_scope(migrated, current_source)

        assert migrated.get("migration_state") is None, migrated
        assert append["ok"] and len(append["new_chapters"]) == 1, append
        assert "target_episodes" not in migrated
        assert "capacity" not in migrated


def test_target_migration_dry_run_does_not_modify_existing_data():
    with tempfile.TemporaryDirectory(prefix="target-migration-") as root:
        project = Path(root) / "projects" / "sample"
        project.mkdir(parents=True)
        meta = project / "drama_meta.json"
        meta.write_text(json.dumps({"name": "sample", "target_episodes": 90}), encoding="utf-8")

        report = migrate_episode_targets.migrate_workspace(root, apply=False)

        assert len(report["changed"]) == 1, report
        assert json.loads(meta.read_text(encoding="utf-8"))["target_episodes"] == 90
        assert list(project.glob("drama_meta.json.target-count.bak.*")) == []


def test_target_migration_backs_up_then_removes_fields_from_projects_and_fixtures():
    with tempfile.TemporaryDirectory(prefix="target-migration-") as root:
        project = Path(root) / "projects" / "sample"
        fixture = Path(root) / "tests" / "fixtures" / "golden"
        project.mkdir(parents=True)
        fixture.mkdir(parents=True)
        meta = project / "drama_meta.json"
        ledger = project / "ledger.json"
        fixture_ledger = fixture / "ledger.json"
        meta.write_text(json.dumps({"name": "sample", "target_episodes": 90, "style": "K01"}), encoding="utf-8")
        ledger.write_text(json.dumps({"project": "sample", "target_episodes": 90, "episodes_done": [1]}), encoding="utf-8")
        fixture_ledger.write_text(json.dumps({"project": "fixture", "target_episodes": 3}), encoding="utf-8")

        report = migrate_episode_targets.migrate_workspace(root, apply=True)

        assert len(report["changed"]) == 3, report
        assert json.loads(meta.read_text(encoding="utf-8")) == {"name": "sample", "style": "K01"}
        assert json.loads(ledger.read_text(encoding="utf-8")) == {"project": "sample", "episodes_done": [1]}
        assert json.loads(fixture_ledger.read_text(encoding="utf-8")) == {"project": "fixture"}
        assert json.loads(next(project.glob("drama_meta.json.target-count.bak.*")).read_text(encoding="utf-8"))["target_episodes"] == 90
        assert json.loads(next(project.glob("ledger.json.target-count.bak.*")).read_text(encoding="utf-8"))["target_episodes"] == 90
        assert json.loads(next(fixture.glob("ledger.json.target-count.bak.*")).read_text(encoding="utf-8"))["target_episodes"] == 3


def test_target_migration_ignores_json_without_legacy_field():
    with tempfile.TemporaryDirectory(prefix="target-migration-") as root:
        project = Path(root) / "projects" / "sample"
        project.mkdir(parents=True)
        meta = project / "drama_meta.json"
        meta.write_text(json.dumps({"name": "sample"}), encoding="utf-8")

        report = migrate_episode_targets.migrate_workspace(root, apply=True)

        assert report["changed"] == [], report
        assert list(project.glob("*.bak.*")) == []
