# -*- coding: utf-8 -*-
"""tests/test_ref_manifest_m1.py — M1 编号占位不按「假图」阻断。"""
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from studio_core import check_ref_manifest  # noqa: E402


def _project(tmp_path, form):
    root = tmp_path / "drama"
    for sub in ("prompts", "assets"):
        (root / sub).mkdir(parents=True)
    (root / "04-素材接线单.md").write_text("素材形态：%s\n" % form, encoding="utf-8")
    (root / "assets" / "ref_manifest.json").write_text(
        json.dumps({"schema": "ref-manifest@1", "assets": {}}), encoding="utf-8")
    (root / "prompts" / "ch-001.md").write_text("Image 1 = CHR-002\n", encoding="utf-8")
    return str(root)


def test_m1_missing_ref_is_warn(tmp_path):
    p = _project(tmp_path, "M1")
    issues = check_ref_manifest.check_prompts(p, 1)
    assert issues and issues[0][0] == "WARN"
    assert "不在 ref_manifest" in issues[0][2]


def test_m2_missing_ref_is_fail(tmp_path):
    p = _project(tmp_path, "M2")
    issues = check_ref_manifest.check_prompts(p, 1)
    assert issues and issues[0][0] == "FAIL"
