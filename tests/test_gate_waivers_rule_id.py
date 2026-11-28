# -*- coding: utf-8 -*-
"""tests/test_gate_waivers_rule_id.py — D4 rule_id 豁免 / scope_hash 过期。"""
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from studio_core import gate_engine  # noqa: E402
from studio_core import gate_waivers as gw  # noqa: E402
from studio_core import source_manifest as sm  # noqa: E402


def _project(tmp_path):
    root = tmp_path / "drama"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "ch-001.md").write_text(
        "## 第 1 章 · 试镜\n\n【场景】竹坡\n\n【镜 1】全景 ｜ 固定 ｜ 4s\n【动作】雾压着地面。\n",
        encoding="utf-8")
    (root / "ledger.json").write_text(json.dumps({"chapters_done": [], "overrides": []}),
                                      encoding="utf-8")
    return str(root)


def _with_waiver(project, **row):
    path = os.path.join(project, "ledger.json")
    data = json.loads(open(path, encoding="utf-8").read())
    data["overrides"] = [dict({"code": "dialogue.long_line", "episode": 1,
                               "reason": "审片确认保留"}, **row)]
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    return data["overrides"][0]


def test_match_by_rule_id_and_legacy_code(tmp_path):
    p = _project(tmp_path)
    rows = [{"code": "dialogue.long_line", "rule_id": "dialogue.long_line",
             "episode": 1, "reason": "保留"}]
    assert gw.match(rows, "", 1, rule_id="dialogue.long_line", project=p)
    assert gw.match(rows, "dialogue.long_line", 1, project=p)
    assert gw.match(rows, "dialogue.long_line", 2, project=p) is None


def test_scope_hash_invalidates_waiver(tmp_path):
    p = _project(tmp_path)
    scope = sm.scope_hash(p, 1, ["scripts/*.md"])
    row = _with_waiver(p, rule_id="dialogue.long_line", scope_hash=scope)
    rows = gw.load(p)
    assert gw.match(rows, "dialogue.long_line", 1, rule_id="dialogue.long_line", project=p)
    assert gw.expired_match(rows, "dialogue.long_line", 1,
                            rule_id="dialogue.long_line", project=p) is None

    with open(os.path.join(p, "scripts", "ch-001.md"), "a", encoding="utf-8") as fh:
        fh.write("\n【镜 2】特写 ｜ 固定 ｜ 3s\n【动作】剑停在竹前。\n")
    assert gw.match(rows, "dialogue.long_line", 1, rule_id="dialogue.long_line", project=p) is None
    assert gw.expired_match(rows, "dialogue.long_line", 1,
                            rule_id="dialogue.long_line", project=p)


def test_gate_engine_apply_waivers_restores_level_and_marks_expired(tmp_path):
    p = _project(tmp_path)
    scope = sm.scope_hash(p, 1, ["scripts/*.md"])
    _with_waiver(p, rule_id="dialogue.long_line", scope_hash=scope)
    d = gate_engine.diag("content", "FAIL", "第 1 章单句台词过长：张超(38字)",
                        {"chapter": 1}, code="dialogue.long_line",
                        rule_id="dialogue.long_line")
    fresh = gate_engine.apply_waivers(p, [d])
    assert fresh[0]["level"] == "WAIVED"

    with open(os.path.join(p, "scripts", "ch-001.md"), "a", encoding="utf-8") as fh:
        fh.write("\n【镜 2】特写 ｜ 固定 ｜ 3s\n【动作】剑停在竹前。\n")
    expired = gate_engine.apply_waivers(p, [dict(d)])
    assert expired[0]["level"] == "FAIL"
    assert expired[0]["expired"] is True
    assert "豁免已过期" in expired[0]["message"]


def test_platform_spec_warn_can_be_waived_by_code(tmp_path):
    p = _project(tmp_path)
    _with_waiver(p, code="platform.spec", rule_id="platform.spec",
                 reason="M1 项目草稿尚未导出")
    issues = [("WARN", "平台规格：草稿尚未导出（deliver/ch-001_jianying/draft_content.json 缺失）")]
    out = gw.apply(p, "delivery", issues)
    assert out[0][0] == "WAIVED"
    assert "已豁免" in out[0][1]
