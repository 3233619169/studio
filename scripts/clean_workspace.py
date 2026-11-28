#!/usr/bin/env python3
# no-self-test：运维工具脚本，判据由 test_workspace_hygiene 覆盖
"""Workspace hygiene and debris cleanup tool.

Removes temporary test directories, logs, and build artifacts from the workspace root.
Usage:
    python scripts/clean_workspace.py           # Clean debris
    python scripts/clean_workspace.py --dry-run # Preview debris without deleting
"""

import argparse
import fnmatch
import os
import shutil
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DIR_PATTERNS = [
    "deliver-route-*",
    "chapter-*",
    "w32-export-*",
    "script-external-*",
    "script-repair-*",
    "script-long-line-*",
    "script-review-*",
    "studio-approve-*",
    "studio-long-line-*",
    "studio-media-test-*",
    "studio-process-*",
    "studio-restart-*",
    "studio-script-draft-*",
    "studio-segment-audio-*",
    "studio-upload-test-*",
    "storyboard-*",
    # Test scratch prefixes used by domain suites. These are random-suffixed
    # directories created by `tempfile.mkdtemp`, never user deliverables.
    "asset-blocks-*",
    "asset-list-*",
    "cost-agg-test-*",
    "deliver-versions-*",
    "ledger-no-target-*",
    "media-provenance-test-*",
    "ntsd-*",
    "pipeline-run-test-*",
    "render-gate-test-*",
    "split-gate-*",
    "studio-batch-*",
    "target-migration-*",
    "tmp*",
    "vm-*",
    "w31-storyboard-*",
    "pytest-of-*",
    ".bak-*",
    ".bak-*",
    # 2026-11-08 那批 31 目录/42MB 根目录快照清掉后加防回归：铁律禁止根目录备份，
    # 临时快照只许进 .tmp/backups（AGENTS.md §1）
    ".backups",
    ".tmp-*",
    ".trash",
    ".studio-trash",
]

# .tmp 下的运行期临时缓存目录列表（如临时测试输出）。
# 核心持久留痕存放在 .studio/llm_trace，不作为临时碎片清理。
TMP_FIXED_DIRS = []

FILE_PATTERNS = [
    "*.log",
    "*.out",
    ".tmp-*.json",
    "*.db",
    "*.db-journal",
    "*.db-shm",
    "*.db-wal",
    "test_new_file.txt",
]


def find_debris(root=_ROOT):
    dirs_to_clean = []
    files_to_clean = []

    try:
        entries = os.listdir(root)
    except Exception as e:
        print(f"Error listing {root}: {e}", file=sys.stderr)
        return dirs_to_clean, files_to_clean

    for name in entries:
        full_path = os.path.join(root, name)
        if os.path.isdir(full_path):
            if any(fnmatch.fnmatch(name, pat) for pat in DIR_PATTERNS):
                dirs_to_clean.append(full_path)
        elif os.path.isfile(full_path):
            if any(fnmatch.fnmatch(name, pat) for pat in FILE_PATTERNS):
                files_to_clean.append(full_path)

    # .tmp 固定子目录（缓存/留痕）与根目录 debris 同批清理
    for name in TMP_FIXED_DIRS:
        full_path = os.path.join(root, ".tmp", name)
        if os.path.isdir(full_path):
            dirs_to_clean.append(full_path)

    return dirs_to_clean, files_to_clean


def get_dir_size(path):
    total = 0
    for dirpath, _, filenames in os.walk(path):
        for f in filenames:
            fp = os.path.join(dirpath, f)
            try:
                total += os.path.getsize(fp)
            except OSError:
                pass
    return total


def main():
    parser = argparse.ArgumentParser(description="Clean workspace test debris and logs.")
    parser.add_argument("--dry-run", action="store_true", help="List debris without deleting")
    args = parser.parse_args()

    dirs, files = find_debris()

    if not dirs and not files:
        print(" Workspace is already clean! No debris found.")
        return 0

    print(f"Found {len(dirs)} directories and {len(files)} files to clean.")

    total_bytes = 0
    for d in dirs:
        total_bytes += get_dir_size(d)
    for f in files:
        try:
            total_bytes += os.path.getsize(f)
        except OSError:
            pass

    size_mb = total_bytes / (1024 * 1024)
    print(f"Total space reclaimable: {size_mb:.2f} MB")

    if args.dry_run:
        print("\n[Dry-run mode] Entries that would be deleted:")
        for d in dirs:
            print(f"  [DIR]  {os.path.basename(d)}")
        for f in files:
            print(f"  [FILE] {os.path.basename(f)}")
        return 0

    deleted_dirs = 0
    deleted_files = 0

    for d in dirs:
        try:
            shutil.rmtree(d, ignore_errors=True)
            deleted_dirs += 1
        except Exception as e:
            print(f"Failed to remove {d}: {e}", file=sys.stderr)

    for f in files:
        try:
            os.remove(f)
            deleted_files += 1
        except Exception as e:
            print(f"Failed to remove {f}: {e}", file=sys.stderr)

    print(f" Successfully cleaned {deleted_dirs} directories and {deleted_files} files ({size_mb:.2f} MB freed).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
