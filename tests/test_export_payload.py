#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""C-EXPORT-PAYLOAD@1 — 平台无关 H3 交付载荷回归（剥壳/图槽/清单 + drama.py 子命令）。

运行：python -m pytest tests/test_export_payload.py --noconftest
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import export_payload as xp  # noqa: E402


def test_strip_markdown_removes_symbols():
    plain = xp.strip_markdown("# 标题\n\n**粗**体与`码`。\n\n| a | b |\n|---|---|\n| 1 | 2 |\n")
    assert plain.splitlines()[0] == "标题"
    assert "**" not in plain and "`" not in plain and "|---|" not in plain
    assert "1 ｜ 2" in plain


def test_parse_and_manifest(tmp_path):
    project = tmp_path / "proj"
    (project / "prompts").mkdir(parents=True)
    (project / "prompts" / "ep-001.md").write_text(xp._SAMPLE, encoding="utf-8")
    outs = xp.export_payload_files(str(project), 1)
    manifest = json.loads(open(outs["manifest"], encoding="utf-8").read())
    assert manifest["schema"] == "h3-payload@1"
    assert manifest["counts"]["segments"] == 2
    assert [s["code"] for s in manifest["segments"][0]["subjects"]] == ["CHR-001", "SCN-001"]
    assert os.path.isfile(outs["plain_text"]) and os.path.isfile(outs["image_slots"])


def test_drama_cli_registers_payload():
    """drama.py build_parser 必须注册 payload 子命令（CLI 入口回归）。"""
    import drama
    parser = drama.build_parser()
    args = parser.parse_args(["payload", "--project", "proj", "--episode", "1"])
    assert args.func is drama.cmd_payload
    assert args.episode == 1 and args.project == "proj"


def test_missing_prompt_errors(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    try:
        xp.export_payload_files(str(project), 3)
        raise AssertionError("缺编译产物应当报 FileNotFoundError")
    except FileNotFoundError as exc:
        assert "drama.py apply" in str(exc)
