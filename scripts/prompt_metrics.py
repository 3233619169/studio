# -*- coding: utf-8 -*-
"""Compute prompt and media production quality metrics from durable provenance."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import media_provenance as mp


def _rows(manifest: Dict[str, Any], assets: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for group in ("images", "videos", "voices"):
        for task in (manifest.get("tasks") or {}).get(group, []) or []:
            provenance = task.get("provenance") or {}
            attempts = list(provenance.get("attempts") or [])
            current = {"kind": group[:-1], "id": task.get("task_id"),
                       "status": task.get("status"),
                       "review": task.get("review") or {},
                       "attempts": attempts,
                       "current_request_id": provenance.get("request_id"),
                       "prompt_hash": task.get("prompt_hash"),
                       "first_attempt": attempts[0] if attempts else provenance,
                       "source": "episode"}
            rows.append(current)
    # One asset code/view is one production sequence.  Each provenance row is
    # an immutable request attempt; grouping by prompt hash would hide retries
    # whenever a targeted prompt revision changes the hash.
    asset_groups = defaultdict(list)
    for asset in assets:
        key = (asset.get("asset_code"), asset.get("view"))
        asset_groups[key].append(asset)
    for key, versions in asset_groups.items():
        versions.sort(key=lambda row: row.get("created_at") or "")
        attempts = [{"request_id": row.get("request_id"),
                     "status": row.get("status"),
                     "failure_label": (row.get("review") or {}).get("failure_label"),
                     "created_at": row.get("created_at")} for row in versions]
        latest = versions[-1]
        rows.append({"kind": "asset", "id": "%s|%s" % (key[0], key[1]),
                     "status": latest.get("status"),
                     "review": latest.get("review") or {},
                     "attempts": attempts,
                     "current_request_id": latest.get("request_id"),
                     "prompt_hash": latest.get("prompt_sha256"),
                     "first_attempt": attempts[0], "source": "asset"})
    return rows


def summarize(manifest: Dict[str, Any], assets: Iterable[Dict[str, Any]] = ()) -> Dict[str, Any]:
    rows = _rows(manifest, assets)
    eligible = [row for row in rows if row.get("first_attempt")]
    first_pass = sum(1 for row in eligible
                     if (row.get("first_attempt") or {}).get("status") in ("accepted", "succeeded")
                     or (row.get("review") or {}).get("decision") == "accepted"
                     and len(row.get("attempts") or []) <= 1)
    accepted = sum(1 for row in rows if row.get("status") == "accepted"
                   or (row.get("review") or {}).get("decision") == "accepted")
    retries = sum(1 for row in rows if len(row.get("attempts") or []) > 1)
    failures = Counter()
    for row in rows:
        attempts = row.get("attempts") or []
        review = row.get("review") or {}
        label = review.get("failure_label")
        for attempt in attempts:
            if attempt.get("failure_label"):
                failures[str(attempt["failure_label"])] += 1
        duplicate_current_review = any(
            attempt.get("failure_label") == label
            and attempt.get("status") == row.get("status")
            and (not row.get("current_request_id")
                 or not attempt.get("request_id")
                 or attempt.get("request_id") == row.get("current_request_id"))
            for attempt in attempts
        )
        if label and not duplicate_current_review:
            failures[str(label)] += 1
    denominator = len(eligible)
    return {
        "schema_version": "1.0",
        "sample_count": len(rows),
        "eligible_count": denominator,
        "first_pass_rate": round(first_pass / denominator, 4) if denominator else None,
        "retry_rate": round(retries / len(rows), 4) if rows else None,
        "acceptance_rate": round(accepted / len(rows), 4) if rows else None,
        "failure_labels": dict(sorted(failures.items())),
    }


def compute(project: str, episode: int) -> Dict[str, Any]:
    manifest_path = mp.episode_manifest_path(project, episode)
    with open(manifest_path, "r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    asset_path = os.path.join(project, "assets", "asset_provenance.json")
    assets = []
    if os.path.isfile(asset_path):
        with open(asset_path, "r", encoding="utf-8") as handle:
            assets = json.load(handle).get("artifacts", [])
    result = summarize(manifest, assets)
    result["project"] = os.path.abspath(project)
    result["episode"] = int(episode)
    return result


def _self_test() -> int:
    manifest = {"tasks": {"videos": [{
        "task_id": "V1", "status": "accepted",
        "review": {"decision": "accepted"},
        "provenance": {"attempts": [{"status": "accepted"}]},
    }]}}
    result = summarize(manifest, [{
        "request_id": "A1", "status": "rejected",
        "review": {"decision": "rejected", "failure_label": "identity"},
        "attempts": [{"status": "rejected"}, {"status": "accepted", "failure_label": "identity"}],
        "prompt_sha256": "sha256:test",
        "asset_code": "CHR-001",
        "view": "front",
        "created_at": "2026-01-01T00:00:00+00:00",
    }, {
        "request_id": "A2", "status": "accepted",
        "review": {"decision": "accepted"},
        "prompt_sha256": "sha256:revised",
        "asset_code": "CHR-001",
        "view": "front",
        "created_at": "2026-01-01T00:01:00+00:00",
    }])
    assert result["sample_count"] == 2
    assert result["first_pass_rate"] == 0.5
    assert result["retry_rate"] == 0.5
    assert result["failure_labels"]["identity"] == 1

    failed_task = {"tasks": {"videos": [{
        "task_id": "V2", "status": "rejected",
        "review": {"decision": "rejected", "failure_label": "motion"},
        "provenance": {"request_id": "req_v2", "attempts": [{
            "request_id": "req_v2", "status": "rejected", "failure_label": "motion"}]},
    }]}}
    assert summarize(failed_task)["failure_labels"]["motion"] == 1
    print("prompt_metrics.py self-test passed")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Prompt/media quality metrics")
    parser.add_argument("--project", default=".")
    parser.add_argument("--episode", type=int, default=1)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return _self_test()
    try:
        print(json.dumps(compute(args.project, args.episode), ensure_ascii=False, indent=2))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print("prompt metrics failed: %s" % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
