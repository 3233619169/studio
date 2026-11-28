# -*- coding: utf-8 -*-
"""tests/test_script_floor_gate.py — 剧本正文下限门的可达性回归（C-FLOOR）。

事故形态：``min_chars = max(int(target_seconds * 20), len(source)//2)``——
476 秒的章（原文 2666 字）被要求写 9521 字，模型三写三败，整轮「没跑完」。
20 字/秒 是 5.6 字/秒（``chapter_budget.SPEECH_RATE``）的 3.57 倍：不是门槛
高低，是「字数」被当成了配额外加另一套换算，两个物理模型打架。

本文件锁三件事：
1. 下限与语速同源，且对任何章都可满足（在「台词下限门」与「台词上限门」之间留得下）；
2. 事故数值不回流（476 秒 → 1503，不是 9521）；
3. 回喂文案说清「按多少秒、多少字/秒折算」，不再甩「思考挤占输出预算」。
"""

import json
import os
import sys


from studio_core import chapter_budget as cb  # noqa: E402
from studio_core import check_script as cs  # noqa: E402
from studio_core import draft_to_text  # noqa: E402
import pytest  # noqa: E402


def _max_body_at_min_dialogue_share(sec: float) -> float:
    """满足「台词占比 ≥ SPEECH_MIN_RATIO」时正文的理论上限。

    台词最多占满 SPEECH_MAX_RATIO 的时长 → 台词字数上限 = sec×rate×max_ratio；
    正文里台词至少占 min_ratio → 正文上限 = 台词上限 / min_ratio。
    下限一旦超过这个上限，任何稿都会在「字数门」与「台词占比门」之间互锁。
    """
    return sec * cb.SPEECH_RATE * cs.SPEECH_MAX_RATIO / cs.SPEECH_MIN_RATIO


@pytest.mark.parametrize("chars", [600, 1200, 2666, 5000, 12000])
def test_floor_is_satisfiable_for_any_chapter(chars):
    sec = cb.seconds_for_chars(chars)
    floor = cb.script_body_floor(sec, chars)
    assert floor <= _max_body_at_min_dialogue_share(sec), (
        "下限 %d 字超过可满足上限 %.0f 字（原文 %d 字 / %.0f 秒）：门与门会互锁"
        % (floor, _max_body_at_min_dialogue_share(sec), chars, sec))


def test_incident_numbers_do_not_come_back():
    """476 秒 / 原文 3007 字：旧口径 9521，新口径 1503。"""
    sec = 2666 / cb.SPEECH_RATE
    floor = cb.script_body_floor(sec, 3007)
    assert floor == 1503, floor
    assert floor < int(sec * 20), "20 字/秒 口径不得回流"
    # 这一轮模型实际写了 5189 字：新口径必须放行，旧口径必然拦截。
    assert 5189 >= floor


def test_floor_without_seconds_uses_source_half_only():
    assert cb.script_body_floor(0, 3007) == 1503
    assert cb.script_body_floor(None, 0) == 0


def _short_raw_json() -> str:
    return json.dumps({
        "title": "短稿",
        "scenes": [{
            "name": "屋内 · 夜 · 内",
            "beats": [
                {"type": "action", "text": "他坐下。"},
                {"type": "dialogue", "speaker": "林晚", "text": "你走吧"},
            ],
        }],
        "hook": {"trigger": "门开了", "question": "谁来了？"},
    }, ensure_ascii=False)


def test_floor_message_names_the_conversion():
    v = draft_to_text.DraftRenderValidator(ep=1, min_chars=1800, target_seconds=90)
    ok, errors = v(_short_raw_json())
    assert ok is False and errors
    msg = errors[-1]
    assert "低于下限 1800 字" in msg
    assert "按本章 90 秒 × 5.6 字/秒折算" in msg, msg
    assert "请按原文逐段覆盖重写" in msg
    assert "不要注水" in msg
    assert "思考挤占" not in msg, "不设输出上限时思考不会挤占输出，这句会把人引向错的修法"


def test_floor_message_without_seconds_is_generic():
    v = draft_to_text.DraftRenderValidator(ep=1, min_chars=1800)
    ok, errors = v(_short_raw_json())
    assert ok is False and "正文内容不足" in errors[-1]
    assert "字/秒" not in errors[-1]
