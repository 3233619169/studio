#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gate_scope.py — 门禁的「本章作用域」与「输出收敛」（纯标准库，无副作用）

为什么要有这个文件：五道门原先一律全项目扫，每章固定回灌 ~750 字符/章。
项目跑到 30 章时，写第 30 章的一章要看回 30 章的报告——里面 29 章是上周过过的，
一个字没变。慢不在脚本（全扫实测 <0.3 秒），慢在那些字符要进模型上下文、
还要被逐条读一遍。本模块把「查哪些章」「印多少」变成显式参数：

  --chapter 7        只查第 7 章（逗号可列多章：--chapter 7,8）
  --summary-only     通过的章不展开；只有 FAIL/WARN 章出详情，末行合计照打
  --fail-only        连 WARN 都不展开，只出 FAIL（排错用，判据不变）

**判据一条都没放宽**：作用域只是「这次要看哪些章」，不在作用域里的章照样
被 `verify_all.py --all` 的全量真门覆盖；`--summary-only` 不改变退出码，
FAIL 章照常逐条展开。默认值 = 旧行为（全扫 + 全展开），存量用法不受影响。

用法（各 checker 共用）：
    from gate_scope import add_scope_args, in_scope, chapter_of_file, emit_summary
"""
# no-self-test：库文件，本文件没有独立自检；判据由 check_h3/check_script --self-test（--chapter 作用域）覆盖

import re

# 产物文件名里的章号：ch-007.md / ch-7.md 都认；_模板.md 一类下划线开头的不算产物。
CH_FILE_RE = re.compile(r"(?:^|[^\d])ch[-_]?(\d{1,4})(?:[^\d]|$)", re.IGNORECASE)


def add_scope_args(p, note=None):
    """给 ArgumentParser 挂上三个作用域参数；note 用来交代该脚本特有的差异。"""
    p.add_argument("--chapter",
                   help="只查这些章（逗号分隔，如 7 或 7,8）；不传=全项目扫。"
                        "交付日的真门是 verify_all.py --all 全量跑，单章迭代期用它")
    p.add_argument("--summary-only", action="store_true",
                   help="通过的章不展开，只印有问题章与末行合计（判定与退出码不变）")
    p.add_argument("--fail-only", action="store_true",
                   help="在 --summary-only 基础上连 WARN 章也不展开，只出 FAIL")
    if note:
        p.epilog = note
    return p


def parse_chapters_arg(value):
    """`"7,8"` -> {7, 8}；空/None -> None（表示不限作用域）。"""
    if not value:
        return None
    want = set()
    for part in re.split(r"[,，;；\s]+", str(value).strip()):
        if not part:
            continue
        m = re.search(r"\d{1,4}", part)
        if m:
            want.add(int(m.group(0)))
    return want or None


def chapter_of_file(path):
    """从产物文件名取章号；取不到返回 None（模板、说明性 md 等）。"""
    m = CH_FILE_RE.search(str(path).replace("\\", "/").rsplit("/", 1)[-1])
    return int(m.group(1)) if m else None


def in_scope(want, num):
    """num 解析不出章号时**留在作用域里**——宁可多查也不能漏查（诚实原则）。"""
    if want is None:
        return True
    if num is None:
        return True
    return num in want


def count(issues):
    fails = sum(1 for lv, _ in issues if lv == "FAIL")
    warns = sum(1 for lv, _ in issues if lv != "FAIL")
    return fails, warns
