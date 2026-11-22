# -*- coding: utf-8 -*-
"""reflow_shots 的验收用例：只守三件事——不丢台词、不吞预算、段必合规。"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts"))

import reflow_shots as rf
import video_model
import pytest


def shot(no, dur, lines=None, scene="紫竹林", action="叶飞挥剑。"):
    return {"no": no, "dur": dur, "scene": scene, "action": action,
            "size": "中景", "angle": "平视", "move": "固定",
            "lines": lines or []}


def line(speaker, text):
    return {"speaker": speaker, "text": text}


def speakers(shots):
    return [l["speaker"] for s in shots for l in s["lines"]]


def chars(shots):
    return sum(len(l["text"]) for s in shots for l in s["lines"])


# ── 用例 1：尾部超载镜拆开，台词整句守恒 ───────────────────────────────────
def test_tail_overflow_splits_and_conserves_dialogue():
    tail = shot(24, 4.0, [line("叶飞", "混沌古神像在识海中睁开眼，他知道这一刻终于来了。"),
                          line("叶飞", "从今天起，再没有人能踩在他头上。")])
    src = [shot(i, 4.0) for i in range(1, 24)] + [tail]
    before_need = rf.speech_metrics(tail["lines"])[1]
    assert before_need > rf.MAX_SHOT_DUR          # 前提：这一镜按 6 字/秒念不完

    out, report = rf.reflow(src)
    after = rf.audit(out)
    assert after["overflow"] == [], after["overflow"]
    assert chars(out) == chars(src)                # 不丢字、不重复
    assert speakers(out) == speakers(src)          # 说话人顺序不变
    tail_parts = [s for s in out if s.get("_split_from") == 24]
    assert tail_parts, "尾部超载镜没有被拆"
    assert report["splits"] and report["splits"][0]["into"] >= 2
    for s in out:
        need = rf.speech_metrics(s["lines"])[1]
        assert need <= s["dur"] + 1e-9


# ── 用例 2：24 镜重切段后，每段整数秒、2~5 镜、4~15 秒 ─────────────────────
def test_pack_makes_every_segment_integer_and_in_range():
    shots = [shot(i, 4.0) for i in range(1, 24)] + [
        shot(24, 4.0, [line("叶飞", "混沌古神像在识海中睁开眼，他知道这一刻终于来了。"),
                       line("叶飞", "从今天起，再没有人能踩在他头上。")])]
    rule = video_model.segment_rule("h3")
    out, _ = rf.reflow(shots, rule=rule)

    segs = rf.group_segments(out)
    assert segs, "没有分段"
    for gi, seg in enumerate(segs, 1):
        total = sum(int(s["dur"]) for s in seg)
        assert rule.min_seconds <= total <= rule.max_seconds, (gi, total)
        assert rule.shot_min <= len(seg) <= rule.shot_max, (gi, len(seg))
        for s in seg:
            assert float(s["dur"]).is_integer(), (gi, s["no"], s["dur"])
    assert len(out) >= 24
    assert rf.audit(out)["bad_segments"] == []


# ── 用例 3：0.5 秒归整不吞预算（复现 drama_core int(round(sum)) 的坑）──────
def test_half_second_never_eats_dialogue_budget():
    # 四个 4.5s 镜：旧实现 int(round(13.5))=14 / int(round(12.5))=12，
    # 于是编译稿声称 12 秒、镜头实际占 12.5 秒。这里要求归整后逐镜装得下。
    shots = [shot(1, 4.5), shot(2, 4.5),
             shot(3, 4.5, [line("叶飞", "一个月！只剩一个月！")]),
             shot(4, 4.5, [line("叶飞", "不能突破炼气四重，我就会被逐出宗门！")])]
    out, _ = rf.reflow(shots, rule=video_model.segment_rule("h3"))

    for s in out:
        assert float(s["dur"]).is_integer()
        need = rf.speech_metrics(s["lines"])[1]
        assert need <= s["dur"] + 1e-9, (s["no"], need, s["dur"])
    for gi, seg in enumerate(rf.group_segments(out), 1):
        declared = int(sum(int(s["dur"]) for s in seg))   # drama_core 的写法
        actual = sum(float(s["dur"]) for s in seg)
        assert declared == actual, (gi, declared, actual)  # 不再有 0.5s 静默丢失
        assert declared >= 4 and declared <= 15


# ── 用例 4：幂等 ───────────────────────────────────────────────────────────
def test_reflow_is_idempotent():
    shots = [shot(i, 4.0) for i in range(1, 5)] + [
        shot(5, 4.0, [line("甲", "这句话一共有三十二个字用来验证拆分之后不会再次被拆开吧。")])]
    once, _ = rf.reflow(shots)
    twice, _ = rf.reflow(once)
    assert [s["dur"] for s in once] == [s["dur"] for s in twice]
    assert [len(s["lines"]) for s in once] == [len(s["lines"]) for s in twice]
    assert rf.audit(once) == rf.audit(twice)


# ── 用例 5：长句硬切也不丢字 ───────────────────────────────────────────────
def test_split_text_without_punctuation_keeps_every_character():
    text = "一" * 60
    pieces = rf.split_text(text)
    assert "".join(pieces) == text
    for piece in pieces:
        assert rf.speech_metrics([{"text": piece}])[1] <= rf.MAX_SHOT_DUR


# ── 用例 6：口径与 studio_server 交叉断言，防第四套语速 ────────────────────
@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_rate_and_pause_match_studio_server():
    import studio_server

    assert rf.SPEECH_FAST_RATE == studio_server._SPEECH_FAST_RATE
    sample = ["一个月！只剩一个月！", "不能突破炼气四重，我就会被逐出宗门！",
              "等等……你再说一遍。", "他走了...没有回头。"]
    for text in sample:
        assert abs(rf.pause_seconds(text) - studio_server._speech_pause_seconds(text)) < 1e-9, text
