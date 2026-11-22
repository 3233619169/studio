import contextlib
import io
import json
import os
import sys
import tempfile

sys.path.insert(0, "scripts")

import ledger


def test_ledger_schema_and_cli_no_longer_expose_total_episode_goal():
    assert "target_episodes" not in ledger.EMPTY

    output = io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        old_argv = sys.argv
        try:
            sys.argv = ["ledger.py", "init", "--help"]
            ledger.main()
        except SystemExit as error:
            assert error.code == 0
        finally:
            sys.argv = old_argv

    assert "--episodes" not in output.getvalue()


def test_ledger_plan_uses_actual_completed_episodes_not_character_quota_for_numbering():
    with tempfile.TemporaryDirectory(prefix="ledger-no-target-") as project:
        with open(os.path.join(project, "ledger.json"), "w", encoding="utf-8") as stream:
            json.dump({
                "project": "no-target",
                "chars_per_episode": 600,
                "chapters": [{"num": 1, "chars": 5000, "episode": 1}],
                "episodes_done": [1, 2],
            }, stream)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            rc = ledger.cmd_plan(ledger.argparse.Namespace(
                project=project, new_chapter=2, chapter_chars=5000
            ))

        assert rc == 0
        assert "建议从第 3 集继续" in output.getvalue()
        assert "目标 90 集" not in output.getvalue()
        assert "横跨第" not in output.getvalue()


def test_legacy_ledger_target_is_ignored_and_removed_on_save():
    with tempfile.TemporaryDirectory(prefix="ledger-no-target-") as project:
        path = os.path.join(project, "ledger.json")
        with open(path, "w", encoding="utf-8") as stream:
            json.dump({"project": "legacy", "target_episodes": 90}, stream)

        data = ledger.load(project)
        ledger.save(project, data)

        assert "target_episodes" not in ledger.load(project)
        with open(path, encoding="utf-8") as stream:
            assert "target_episodes" not in json.load(stream)
