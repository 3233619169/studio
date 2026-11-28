#!/usr/bin/env python3
"""C-ADAPT-AUDIT@1 — adaptation_audit 双向审计回归（pytest 层；脚本内 --self-test 的互补）。

运行：python -m pytest tests/test_adaptation_audit.py --noconftest
契约：
  T1 保留率账（字口径）：used/omitted 与保真清单逐字对账
  T2 膨胀率账：膨胀上限 1.30（火宝口径「增量 20-30%」），只 WARN 不 FAIL
  T3 结构对账：整章消失两态（合法理由 WARN / 其余 error）
  T4 名场面三判（kept / omitted / not_reached）
  T5 stale 哈希说明 + 落盘纪律（产物只进 <project>/adaptation/）
"""

import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))

from studio_core import adaptation_audit as aa  # noqa: E402


_BODIES = ("正文句子第几行。", "情节继续推进。", "故事收尾一行。", "番外闲笔一行。")


def _novel(n=3):
    return "\n".join(
        "\n".join(["第%s章 %s" % ("一二三四"[i], "开端发展收束番外"[i] * 2)] + [_BODIES[i]] * 10)
        for i in range(n)) + "\n"


def _plan(n=3):
    chapters = aa._chapter_index(_novel(n))
    return {
        "schema_version": 4,
        "plan_id": "plan-audit",
        "revision": 1,
        "status": "ready",
        "planning_method": "chapter_direct",
        "source_hash": "",
        "source_index": [{"num": c["num"], "title": c["title"], "chars": c["chars"],
                          "line_count": c["line_count"]} for c in chapters],
        "chapters": [
            {
                "chapter": c["num"],
                "chapter_id": "CH-%03d" % int(c["num"]),
                "title": str(c["title"]),
                "summary": "",
                "entering_state": "",
                "hook": "",
                "goal": "",
                "opposition": "",
                "first_strategy": "",
                "turn": "",
                "state_changes": [],
                "chars": int(c["chars"]),
            }
            for c in chapters
        ],
    }


def _project(tmp_path, plan, omissions=None, scripts=None, write_fid=True):
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "chapter_plan.json").write_text(
        json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    if write_fid:
        fid = tmp_path / "fidelity"
        fid.mkdir(exist_ok=True)
        (fid / "ch-003.json").write_text(json.dumps({
            "chapter": 3, "source_file": "chapters/ch-003.txt",
            "omissions": omissions or []}, ensure_ascii=False), encoding="utf-8")
    drafts = tmp_path / ".studio" / "script-drafts"
    drafts.mkdir(parents=True, exist_ok=True)
    for chapter, body in (scripts or {}).items():
        (drafts / ("ch-%03d.md" % chapter)).write_text(body, encoding="utf-8")
    return tmp_path


def test_t1_retention_chars(tmp_path):
    """T1 保留率账：used/omitted 与保真清单逐字对账。"""
    proj = _project(tmp_path, _plan(),
                    omissions=[{"text": "故事收尾一行。\n" * 11, "reason": "compression"}])
    rows = aa.load_fidelity(str(proj))
    data, errors, warns = aa.build_audit(_plan(), text=_novel(), fidelity_rows=rows,
                                         project=str(proj))
    ch = {r["chapter"]: r for r in data["per_chapter"]}
    assert ch[1]["used_chars"] == ch[1]["total_chars"]
    assert ch[3]["omitted_chars"] == aa._chars("故事收尾一行。\n" * 11)
    # 整章消失 + compression → error（T3 一并覆盖）
    assert any("整章消失" in e and "第 3 章" in e for e in errors), errors


def test_t2_expansion_threshold(tmp_path):
    """T2 膨胀率账：上限 1.30，只 WARN 不 FAIL。

    1.225 倍低于上限 → 不 WARN；超过 1.30 → WARN。
    """
    novel2 = _novel(2)
    scripts_ok = {1: "林晚：台词句子一定不止一句。\n" * 7}   # 98 字脚本 / 85 字原文（含章标题）
    proj = _project(tmp_path, _plan(n=2), scripts=scripts_ok, write_fid=False)
    data, errors, warns = aa.build_audit(_plan(n=2), text=novel2,
                                         project=str(proj))
    assert not errors, errors
    ch1 = data["per_chapter"][0]
    assert ch1["expansion_ratio"] == 1.153, ch1
    assert ch1["expansion_warn"] is False
    assert data["expansion_limit"] == 1.30
    assert not any("膨胀上限" in w for w in warns)

    scripts_over = {1: "林晚：台词句子一定不止一句。\n" * 10}   # 140 / 85 = 1.647
    proj2 = _project(tmp_path / "over", _plan(n=2), scripts=scripts_over, write_fid=False)
    data2, errors2, warns2 = aa.build_audit(_plan(n=2), text=novel2,
                                            project=str(proj2))
    assert not errors2, errors2
    assert data2["per_chapter"][0]["expansion_warn"] is True
    assert any("膨胀上限" in w for w in warns2), warns2


def test_t3_whole_chapter_two_states(tmp_path):
    """T3 整章消失两态：user_request 只 WARN；compression error。"""
    rows_ok = [{"chapter": 3, "chapter_number": 3,
                "omissions": [{"text": "故事收尾一行。\n" * 11, "reason": "user_request"}],
                "source_file": "", "error": None}]
    _d, errors, warns = aa.build_audit(_plan(), text=_novel(), fidelity_rows=rows_ok,
                                       project=str(tmp_path))
    assert not any("整章消失" in e for e in errors), errors
    assert any("整章删除" in w for w in warns), warns


def test_t4_key_scenes_three_verdicts(tmp_path):
    """T4 名场面四判（kept / omitted / not_reached / unknown_chapter）。"""
    rows = [{"chapter": 3, "chapter_number": 3,
             "omissions": [{"text": "故事收尾一行。\n" * 11, "reason": "compression"}],
             "source_file": "", "error": None}]
    scenes = [{"name": "开端之约", "chapter": 1},
              {"name": "收束之役", "chapter": 3},
              {"name": "悬空之地", "chapter": 4},
              {"name": "鬼牌之章", "chapter": 9}]
    project = _project(tmp_path, _plan(n=4), scripts={1: "林晚：开端。\n"}, write_fid=False)
    data, _e, warns = aa.build_audit(_plan(n=4), text=_novel(4),
                                     fidelity_rows=rows, key_scenes=scenes,
                                     project=str(project))
    verdicts = {r["name"]: r["verdict"] for r in data["key_scenes"]}
    assert verdicts == {"开端之约": "kept", "收束之役": "omitted",
                        "悬空之地": "not_reached", "鬼牌之章": "unknown_chapter"}, verdicts
    assert any("收束之役" in w for w in warns) and any("悬空之地" in w for w in warns)
    assert any("鬼牌之章" in w and "没有这一章" in w for w in warns)


def test_t5_stale_and_disk(tmp_path):
    """T5 stale 哈希说明 + 落盘纪律（产物只进 <project>/adaptation/）。"""
    stale = aa.check_source_fresh({"source_hash": "deadbeef"}, _novel())
    assert stale and "不一致" in stale
    proj = _project(tmp_path, _plan())
    out = str(proj / "adaptation" / aa.AUDIT_FILENAME)
    aa._write_json(out, {"ok": True})
    assert os.path.isfile(out)
    blob = json.loads(open(out, encoding="utf-8").read())
    assert blob == {"ok": True}

# ─────────────────────────────────────────────────────────────────────────────
