"""Test that user requested target_episodes are not collapsed by normalize_episode_durations."""
import json
import os
import sys

sys.path.insert(0, "scripts")

import episode_plan


def test_target_episodes_preserved_when_durations_below_minimum():
    source_file = "projects/2/.bak/00-原著全文.txt.20261116_164142.bak"
    if not os.path.exists(source_file):
        source_file = "projects/2/00-原著全文.txt"
    with open(source_file, "r", encoding="utf-8") as f:
        text = f.read()

    batch_file = "projects/2/.studio/episode-plan-jobs/77a1401ff0e5409ba12c9f0cd2d31e5b/batches/batch-001.json"
    with open(batch_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    boundaries = data.get("boundaries") or []
    assert len([b for b in boundaries if b.get("decision") == "accept"]) == 3

    # Without target_episodes, it merges into 1 episode (since total is 64.8s)
    default_plan = episode_plan.build_plan_from_boundaries(text, boundaries, 90.0)
    assert len(default_plan["episodes"]) == 1

    # With target_episodes=3, it preserves all 3 episodes
    plan = episode_plan.build_plan_from_boundaries(text, boundaries, 90.0, target_episodes=3)
    assert len(plan["episodes"]) == 3
    assert [ep["ep"] for ep in plan["episodes"]] == [1, 2, 3]

    # build_semantic_plan with target_episodes=3 preserves all 3 episodes
    sem = episode_plan.build_semantic_plan(
        text, {"episodes": plan["episodes"], "boundaries": boundaries}, 90.0, target_episodes=3)
    assert sem["episode_count"] == 3
    assert len(sem["episodes"]) == 3

    # validate_plan accepts the 3 episodes without error
    sem["requested_episode_count"] = 3
    val = episode_plan.validate_plan(sem, text)
    assert val["ok"] is True
    assert len(val["errors"]) == 0
