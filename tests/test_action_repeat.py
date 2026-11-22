import sys

sys.path.insert(0, "scripts")

import action_repeat


def _draft(*scenes):
    return {"scenes": [{"beats": list(beats)} for beats in scenes]}


def test_action_repeat_report_detects_sliding_window_duplicate():
    draft = _draft([
        {"type": "action", "text": "他一刀砍肩头"},
        {"type": "dialogue", "text": "退下"},
        {"type": "action", "text": "他一刀砍肩头"},
    ])

    report = action_repeat.action_repeat_report(draft)

    assert report["window_repeats"] == [
        {"scene": 1, "index": 2, "verb": "砍", "text": "他一刀砍肩头"},
    ]


def test_action_repeat_report_detects_verb_share():
    draft = _draft([
        {"type": "action", "text": "砍肩头"},
        {"type": "action", "text": "砍手臂"},
        {"type": "action", "text": "转身就跑"},
    ])

    report = action_repeat.action_repeat_report(draft)

    assert report["verb_share"] == {"砍": 0.67}
    assert report["window_repeats"] == []


def test_action_repeat_report_detects_five_flat_beats():
    draft = _draft([
        {"type": "action", "text": "砍肩头"},
        {"type": "action", "text": "砍肩头"},
        {"type": "action", "text": "砍肩头"},
        {"type": "action", "text": "砍肩头"},
        {"type": "action", "text": "砍肩头"},
    ])

    report = action_repeat.action_repeat_report(draft)

    assert {"scene": 1, "dimension": "verb", "start": 1, "length": 5} in report["flat_runs"]
    assert {"scene": 1, "dimension": "object", "start": 1, "length": 5} in report["flat_runs"]


def test_action_repeat_report_budget_uses_two_point_five_seconds():
    draft = _draft([
        {"type": "action", "text": "砍肩头"},
        {"type": "action", "text": "刺心口"},
        {"type": "action", "text": "挡一刀"},
        {"type": "action", "text": "扫下盘"},
        {"type": "action", "text": "挑手腕"},
        {"type": "action", "text": "砸肩头"},
        {"type": "action", "text": "撞胸口"},
        {"type": "action", "text": "推后背"},
    ])

    report = action_repeat.action_repeat_report(draft)

    assert report["budget"] == {"action_beats": 8, "estimated_seconds": 20.0}


def test_action_repeat_report_returns_empty_structure_for_invalid_input():
    expected = {
        "window_repeats": [],
        "verb_share": {},
        "flat_runs": [],
        "budget": {"action_beats": 0, "estimated_seconds": 0.0},
    }

    assert action_repeat.action_repeat_report(None) == expected
    assert action_repeat.action_repeat_report({}) == expected
    assert action_repeat.action_repeat_report({"scenes": "不是列表"}) == expected
    assert action_repeat.action_repeat_report({"scenes": [{"beats": "不是列表"}]}) == expected