# -*- coding: utf-8 -*-
"""台账遗留目标清理的回归：ledger 不再有「总章数目标」概念。

历史遗留：旧链路曾支持「指定总目标数」的记账口径，后来被移除；本文件锁死
「schema 与模块入口都不再暴露总量目标」，防止它在章口径下以新名字回流。
"""

from studio_core import ledger


def test_ledger_schema_and_module_entry_no_longer_expose_total_chapter_goal():
    assert "target_chapters" not in ledger.EMPTY

    # Web-only：台账只暴露 cmd_* / verify_project 纯函数，不再有 CLI main()。
    assert not hasattr(ledger, "main")
    assert not hasattr(ledger, "build_parser")