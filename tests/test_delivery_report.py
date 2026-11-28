# -*- coding: utf-8 -*-
"""tests/test_delivery_report.py — 交付报告层：形状、计数、缓存与分组。"""
import json
import os

from studio_core import delivery_report as dr  # noqa: E402


def _project(tmp_path):
    root = tmp_path / "drama"
    (root / "scripts").mkdir(parents=True)
    (root / "prompts").mkdir()
    (root / "assets").mkdir()
    (root / "ledger.json").write_text(json.dumps({"chapters_done": []}), encoding="utf-8")
    (root / "drama_meta.json").write_text(json.dumps({"aspect_ratio": "9:16"}), encoding="utf-8")
    (root / "studio_config.json").write_text(json.dumps({"gates": {"script": "block"}}),
                                             encoding="utf-8")
    return str(root)


def test_from_issues_classifies_and_counts():
    report = dr.from_issues(
        "/tmp/drama", 1,
        [("FAIL", "scripts/ 里找不到第 1 章的剧本"),
         ("WARN", "单句台词过长：张超(38字)"),
         ("WARN", "某个没人登记过的新问题")],
        "script",
    )
    assert report["status"] == "blocked"
    assert report["counts"]["blocker"] == 1
    assert report["counts"]["advisory"] == 2
    assert report["counts"]["unmapped"] == 1
    ids = [i["rule_id"] for g in report["groups"] for i in g["items"]]
    assert "script.missing_chapter" in ids
    assert "dialogue.long_line" in ids
    assert "export" not in report


def test_build_cache_hits_and_invalidates_on_source_change(tmp_path):
    p = _project(tmp_path)
    first = dr.build(p, 1, gates=["script"], include_preflight=False, fresh=True)
    second = dr.build(p, 1, gates=["script"], include_preflight=False)
    assert second["report_id"] == first["report_id"]

    script = os.path.join(p, "scripts", "ch-001.md")
    with open(script, "w", encoding="utf-8") as fh:
        fh.write("## 第 1 章 · 测试\n")
    third = dr.build(p, 1, gates=["script"], include_preflight=False)
    assert third["report_id"] != first["report_id"]
    assert third["source_hash"] != first["source_hash"]


def test_group_order_and_labels_are_stable():
    fake = [
        {"gate": "delivery", "level": "FAIL", "message": "编译锁：源文件已变"},
        {"gate": "script", "level": "WARN", "message": "单句过长"},
        {"gate": "consistency", "level": "WARN", "message": "缺 年龄锚"},
    ]
    groups = dr._groups([dr._normalize_item(x) for x in fake])
    assert [g["namespace"] for g in groups] == ["asset", "dialogue", "contract"]
    assert groups[2]["label"] == "契约 / 接线"


def test_compile_lock_is_deduped_per_chapter():
    rows = [dr._normalize_item(x) for x in (
        {"gate": "delivery", "level": "FAIL", "message": "第 1 章编译锁：源文件已变"},
        {"gate": "delivery", "level": "FAIL", "message": "编译锁：源文件已变"},
        {"gate": "script", "level": "FAIL", "message": "C7 台词超速"},
    )]
    out = dr._dedupe_items(rows)
    assert [r["rule_id"] for r in out].count("contract.compile_lock") == 1
    lock = next(r for r in out if r["rule_id"] == "contract.compile_lock")
    assert lock["message"].startswith("第 1 章")
