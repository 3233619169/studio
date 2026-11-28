# -*- coding: utf-8 -*-
"""tests/test_script_prompt_render.py — 剧本净稿提示词的渲染回归（C-PROMPT-RENDER）。

事故形态：registry 注册时无参调用 ``chapter_script_clean_system_prompt()``，
``target_duration=None → 0``，于是 system 里固化「本章参考时长 0 秒 / 台词合计
约 0~0 字」；user 消息里却是「476 秒」。模型收到的长度信号自相矛盾，只能按
自己的习惯写短稿。同时 user 模板的 ``{{chapter}}`` 没人填（调用方传的是 ep）。
"""

import os
import sys


from studio_core import prompt_rules  # noqa: E402
from server.core.prompt_registry import prompt_registry  # noqa: E402


def test_script_draft_system_carries_real_seconds():
    out = prompt_registry.render_prompt_ex(
        "script_draft",
        {"ep": 1, "source_text": "原文切片", "target_seconds": 476, "story_context": ""},
        include_contract=False,
    )
    system, user = out["system"], out["user"]
    assert "本章参考时长 476 秒" in system, "system 必须按本章真实秒数渲染"
    assert "0 秒" not in system and "0~0 字" not in system, "0 秒/0~0 字的固化不得回流"
    lo, hi = prompt_rules.speech_chars(476)
    assert "%d~%d 字" % (lo, hi) in system, "台词区间必须按同一秒数派生"


def test_user_template_renders_chapter_and_seconds():
    out = prompt_registry.render_prompt_ex(
        "script_draft",
        {"ep": 3, "source_text": "原文切片", "target_seconds": 210, "story_context": ""},
        include_contract=False,
    )
    user = out["user"]
    assert user.startswith("请为第 3 章生成短剧剧本"), user[:40]
    assert "{{chapter}}" not in user, "{{chapter}} 必须由 ep 别名填上"
    assert "{{target_seconds}}" not in user
    assert "本章参考时长：210 秒" in user


def test_template_keeps_slots_until_rendered():
    tpl = prompt_rules.chapter_script_clean_system_prompt()
    assert "{{target_seconds}}" in tpl
    assert "{{speech_lo}}" in tpl and "{{speech_hi}}" in tpl
    rendered = prompt_rules.chapter_script_clean_system_prompt(90)
    assert "本章参考时长 90 秒" in rendered
    assert "{{" not in rendered
