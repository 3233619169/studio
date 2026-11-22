#!/usr/bin/env python3
"""C-ADAPT-AUDIT@1 — adaptation_audit 双向审计回归（pytest 层；脚本内 --self-test 的互补）。

运行：python -m pytest tests/test_adaptation_audit.py --noconftest
契约：
  T1 保留率账（字口径）：used/deferred/omitted 与 span、保真清单逐字对账
  T2 膨胀率账：adapted 1.30 / faithful 1.20 两档阈值，只 WARN 不 FAIL
  T3 结构对账：span 越界 error、整章消失两态（合法理由 WARN / 其余 error）
  T4 名场面三判（kept / omitted / not_reached）
  T5 stale 哈希说明 + 落盘纪律（产物只进 <project>/adaptation/）
"""

import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.normpath(os.path.join(HERE, "..", "scripts"))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import adaptation_audit as aa  # noqa: E402


_BODIES = ("正文句子第几行。", "情节继续推进。", "故事收尾一行。", "番外闲笔一行。")


def _novel(n=3):
    return "\n".join(
        "\n".join(["第%s章 %s" % ("一二三四"[i], "开端发展收束番外"[i] * 2)] + [_BODIES[i]] * 10)
        for i in range(n)) + "\n"


def _plan(mode="adapted", n=3):
    chapters = aa._chapter_index(_novel(n))
    return {
        "schema_version": 5,
        "mode": mode,
        "source_hash": "",
        "source_index": [{"num": c["num"], "title": c["title"], "chars": c["chars"],
                          "line_count": c["line_count"]} for c in chapters],
        "episodes": [
            {"ep": 1, "title": "开端", "source_spans": [
                {"chapter": 1, "start_line": 2, "end_line": 11, "kind": "used"}]},
            {"ep": 2, "title": "发展", "source_spans": [
                {"chapter": 2, "start_line": 2, "end_line": 7, "kind": "used"},
                {"chapter": 2, "start_line": 8, "end_line": 11, "kind": "deferred",
                 "reason": "compression"}]},
        ],
    }


def _project(tmp_path, plan, omissions=None, scripts=None, write_fid=True):
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "episode_plan.json").write_text(
        json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    if write_fid:
        fid = tmp_path / "fidelity"
        fid.mkdir(exist_ok=True)
        (fid / "ep-003.json").write_text(json.dumps({
            "episode": 3, "chapter": 3, "source_file": "chapters/ch-003.txt",
            "omissions": omissions or []}, ensure_ascii=False), encoding="utf-8")
    drafts = tmp_path / ".studio" / "script-drafts"
    drafts.mkdir(parents=True, exist_ok=True)
    for ep, body in (scripts or {}).items():
        (drafts / ("ep-%03d.md" % ep)).write_text(body, encoding="utf-8")
    return tmp_path


def test_t1_retention_chars(tmp_path):
    """T1 保留率账：used/deferred/omitted 与 span、保真清单逐字对账。"""
    proj = _project(tmp_path, _plan(),
                    omissions=[{"text": "故事收尾一行。\n" * 10, "reason": "compression"}])
    rows = aa.load_fidelity(str(proj))
    data, errors, warns = aa.build_audit(_plan(), text=_novel(), fidelity_rows=rows,
                                         project=str(proj))
    ch = {r["chapter"]: r for r in data["per_chapter"]}
    assert ch[1]["used_chars"] == aa._chars("正文句子第几行。" * 10)
    assert ch[2]["deferred_chars"] == aa._chars("情节继续推进。" * 4)
    assert ch[2]["retention"] and 0 < ch[2]["retention"] < 1
    assert ch[3]["omitted_chars"] == aa._chars("故事收尾一行。" * 10)
    # 整章消失 + compression → error（T3 一并覆盖）
    assert any("整章消失" in e and "第 3 章" in e for e in errors), errors


def test_t2_expansion_thresholds(tmp_path):
    """T2 膨胀率账：adapted 1.30 / faithful 1.20 两档阈值，只 WARN。

    用同一份剧本（98 字 / 原文 80 字 = 1.225 倍）证明两档阈值真的分叉：
    faithful 报、adapted 不报。
    """
    novel2 = _novel(2)
    scripts = {1: "林晚：台词句子一定不止一句。\n" * 7}   # 14 字 × 7 = 98
    proj_a = _project(tmp_path / "adapted", _plan("adapted", n=2),
                      scripts=scripts, write_fid=False)
    data_a, errors_a, warns_a = aa.build_audit(_plan("adapted", n=2), text=novel2,
                                               project=str(proj_a))
    assert not errors_a, errors_a
    ep1 = data_a["per_episode"][0]
    assert ep1["expansion_ratio"] == 1.225, ep1
    assert ep1["expansion_warn"] is False
    assert not any("膨胀上限" in w for w in warns_a)

    proj_f = _project(tmp_path / "faithful", _plan("faithful", n=2),
                      scripts=scripts, write_fid=False)
    data_f, errors_f, warns_f = aa.build_audit(_plan("faithful", n=2), text=novel2,
                                               project=str(proj_f))
    assert not errors_f, errors_f
    assert data_f["expansion_limit"] == 1.20
    assert data_f["per_episode"][0]["expansion_warn"] is True
    assert any("膨胀上限" in w for w in warns_f), warns_f


def test_t3_whole_chapter_two_states(tmp_path):
    """T3 整章消失两态：user_request 只 WARN；compression error。"""
    rows_ok = [{"episode": "ep-003.json", "chapter": 3,
                "omissions": [{"text": "故事收尾一行。\n" * 10, "reason": "user_request"}],
                "source_file": "", "error": None}]
    _d, errors, warns = aa.build_audit(_plan(), text=_novel(), fidelity_rows=rows_ok,
                                       project=str(tmp_path))
    assert not any("整章消失" in e for e in errors), errors
    assert any("整章删除" in w for w in warns), warns


def test_t4_key_scenes_three_verdicts(tmp_path):
    """T4 名场面四判（kept / omitted / not_reached / unknown_chapter）。"""
    rows = [{"episode": "ep-003.json", "chapter": 3,
             "omissions": [{"text": "故事收尾一行。\n" * 10, "reason": "compression"}],
             "source_file": "", "error": None}]
    scenes = [{"name": "开端之约", "chapter": 1},
              {"name": "收束之役", "chapter": 3},
              {"name": "悬空之地", "chapter": 4},
              {"name": "鬼牌之章", "chapter": 9}]
    data, _e, warns = aa.build_audit(_plan("adapted", n=4), text=_novel(4),
                                     fidelity_rows=rows, key_scenes=scenes,
                                     project=str(tmp_path))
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


@pytest.mark.parametrize("limit,mode", [(1.30, "adapted"), (1.20, "faithful")])
def test_t6_limits_single_source(limit, mode):
    """T6 阈值口径唯一：plan_mode 缺省回退 adapted，阈值表不新增第二份。"""
    assert aa.EXPANSION_LIMITS[mode] == limit
    from episode_plan import plan_mode
    assert plan_mode({"mode": mode}) == mode
    assert plan_mode({}) == "adapted"
