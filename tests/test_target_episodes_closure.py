"""Target episode counts must not be collapsed by duration normalization."""

from __future__ import annotations

import sys

sys.path.insert(0, "scripts")

import episode_plan


def _three_short_episodes():
    return [
        {"ep": 1, "estimated_seconds": 20, "title": "第一集"},
        {"ep": 2, "estimated_seconds": 20, "title": "第二集"},
        {"ep": 3, "estimated_seconds": 25, "title": "第三集"},
    ]


def test_target_episodes_preserved_when_durations_below_minimum():
    default_plan = episode_plan.normalize_episode_durations(
        _three_short_episodes(), [], per_ep=60, seconds=90
    )
    assert len(default_plan) == 1

    target_plan = episode_plan.normalize_episode_durations(
        _three_short_episodes(), [], per_ep=60, seconds=90, target_episodes=3
    )
    assert len(target_plan) == 3
    assert [ep["ep"] for ep in target_plan] == [1, 2, 3]
    assert [ep["episode_id"] for ep in target_plan] == ["EP-001", "EP-002", "EP-003"]
