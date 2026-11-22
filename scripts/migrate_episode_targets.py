#!/usr/bin/env python3
# no-self-test：迁移器，判据由 tests/test_episode_target_migration.py 覆盖
"""Back up and remove legacy project-wide episode-count goals from JSON data."""

from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import sys
import time
from typing import Any, Dict, List

import episode_plan


def _candidate_files(workspace: str) -> List[str]:
    patterns = (
        os.path.join(workspace, "projects", "*", "drama_meta.json"),
        os.path.join(workspace, "projects", "*", "ledger.json"),
        os.path.join(workspace, "projects", "*", "episode_plan.json"),
        os.path.join(workspace, "tests", "fixtures", "**", "drama_meta.json"),
        os.path.join(workspace, "tests", "fixtures", "**", "ledger.json"),
        os.path.join(workspace, "tests", "fixtures", "**", "episode_plan.json"),
    )
    return sorted({path for pattern in patterns for path in glob.glob(pattern, recursive=True)})


def _plan_source_candidates(project: str) -> List[str]:
    paths = [os.path.join(project, "00-原著全文.txt"), os.path.join(project, "00-原著章节.md")]
    paths.extend(glob.glob(os.path.join(project, ".bak", "00-原著全文.txt.*.bak")))
    paths.extend(glob.glob(os.path.join(project, "sources", "novel", "*.txt")))
    return [path for path in paths if os.path.isfile(path)]


def migrate_workspace(workspace: str, apply: bool = False) -> Dict[str, Any]:
    """Remove the legacy root field while preserving an exact backup per changed file."""
    root = os.path.abspath(workspace)
    changed: List[str] = []
    backups: List[str] = []
    errors: List[str] = []
    for path in _candidate_files(root):
        try:
            with open(path, "r", encoding="utf-8") as stream:
                data = json.load(stream)
            if not isinstance(data, dict):
                continue
            is_plan = os.path.basename(path) == "episode_plan.json"
            needs_plan_upgrade = is_plan and int(data.get("schema_version") or 0) < episode_plan.SCHEMA_VERSION
            if not ("target_episodes" in data or "capacity" in data or needs_plan_upgrade):
                continue
            changed.append(os.path.relpath(path, root).replace(os.sep, "/"))
            if not apply:
                continue
            stamp = "%s_%09d" % (time.strftime("%Y%m%d_%H%M%S"), time.time_ns() % 1000000000)
            backup = path + ".target-count.bak." + stamp
            shutil.copy2(path, backup)
            if is_plan:
                source = ""
                old_hash = str(data.get("source_hash") or "")
                for source_path in _plan_source_candidates(os.path.dirname(path)):
                    with open(source_path, "r", encoding="utf-8") as source_stream:
                        candidate = source_stream.read()
                    if episode_plan.source_hash(candidate) == old_hash:
                        source = candidate
                        break
                data = episode_plan.migrate_legacy_plan(data, source)
            else:
                data.pop("target_episodes", None)
            temp = path + ".target-count.tmp"
            with open(temp, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            os.replace(temp, path)
            backups.append(os.path.relpath(backup, root).replace(os.sep, "/"))
        except Exception as error:
            errors.append("%s: %s" % (os.path.relpath(path, root), error))
    return {
        "workspace": root,
        "applied": bool(apply),
        "changed": changed,
        "backups": backups,
        "errors": errors,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    parser.add_argument("--apply", action="store_true", help="备份后移除字段；默认只预览")
    args = parser.parse_args(argv)
    report = migrate_workspace(args.workspace, apply=args.apply)
    action = "已备份并移除" if args.apply else "将备份并移除"
    print("%s %d 个文件中的旧 target_episodes 字段" % (action, len(report["changed"])))
    for path in report["changed"]:
        print("  · " + path)
    for error in report["errors"]:
        print("✗ " + error, file=sys.stderr)
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
