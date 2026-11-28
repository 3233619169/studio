#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""studio_rules_lint.py — 规则主表的十条硬判据

一条规则册最容易烂的方式不是写错，而是**悄悄和服务端/文档脱节**：
文档改了片段没改、片段里的数字和 check_script 常量对不上、同一条规则在两个
target 里各写一遍。这里把这十件事做成退出码。

用法：
    python scripts/studio_rules_lint.py
    python scripts/studio_rules_lint.py --verbose
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from studio_core import compile_studio_rules as compiler  # noqa: E402

PLACEHOLDER_RE = re.compile(r"\{\{([a-z_]+)(?::(\d+))?\}\}")
ALLOWED_PLACEHOLDERS = {
    "shot_total_range", "shot_min_for", "speech_rate", "chars_max",
    "episode_target_sec", "episode_max_sec",
}
MAX_FRAGMENT_CHARS = 800
MAX_TARGET_CHARS = 1500
NGRAM = 8


def _fail(problems, msg):
    problems.append(msg)


def _strip_placeholders(text):
    return PLACEHOLDER_RE.sub("", text)


def _ngrams(text, n=NGRAM):
    clean = re.sub(r"\s+", "", text)
    return {clean[i:i + n] for i in range(0, max(0, len(clean) - n + 1))}


def _target_text(target):
    """尽力取目标 prompt 的现有正文；取不到就返回 ""（不做重叠判定）。"""
    try:
        from server.core.prompt_registry import registry  # type: ignore
        item = registry.get_prompt(target)
        if isinstance(item, dict):
            return "\n".join(str(item.get(k) or "") for k in ("system_prompt", "user_template"))
    except Exception:
        pass
    try:  # 兼容模块级单例命名差异
        import prompt_registry  # type: ignore
        item = prompt_registry.get_prompt(target)
        if isinstance(item, dict):
            return "\n".join(str(item.get(k) or "") for k in ("system_prompt", "user_template"))
    except Exception:
        pass
    return ""


def _project_globs(root):
    projects = [p for p in glob.glob(os.path.join(root, "projects", "*")) if os.path.isdir(p)]
    return projects


def lint(root=ROOT, verbose=False):
    data = compiler.load_source(os.path.join(root, "references", "studio_rules.toml"))
    payload, _ = compiler.build(data, root=root)
    body = json.loads(payload)
    rules = body["gate_rules"]
    frags = body["fragments"]
    lint_cfg = data.get("lint") or {}
    literal_allow = [str(x) for x in (lint_cfg.get("literal_allow") or [])]
    problems = []

    # 1. id / legacy_code 唯一
    ids = set(rules) | set(frags)
    legacy = {}
    for rid, r in rules.items():
        for code in r.get("legacy_code") or ():
            if code in legacy:
                _fail(problems, "legacy_code 重复：%s 同时属于 %s 与 %s" % (code, legacy[code], rid))
            legacy[code] = rid
        if not r.get("gates"):
            _fail(problems, "%s: gates 为空" % rid)
        if r.get("severity") == "blocker" and not (r.get("match_any") or r.get("code_any")):
            _fail(problems, "%s: blocker 没有选择器" % rid)

    # 2. 枚举
    for fid, f in frags.items():
        if f["target"] not in compiler.FRAGMENT_TARGETS:
            _fail(problems, "%s: target 非法" % fid)
        if f["trigger"] not in compiler.FRAGMENT_TRIGGERS:
            _fail(problems, "%s: trigger 非法" % fid)

    # 3. 长度
    per_target = {}
    for fid, f in frags.items():
        text = f["text"]
        if len(text) > MAX_FRAGMENT_CHARS:
            _fail(problems, "%s: 正文 %d 字，超过单片段上限 %d" % (fid, len(text), MAX_FRAGMENT_CHARS))
        per_target[f["target"]] = per_target.get(f["target"], 0) + len(text)
    for target, total in per_target.items():
        if total > MAX_TARGET_CHARS:
            _fail(problems, "%s: 片段合计 %d 字，超过单请求上限 %d" % (target, total, MAX_TARGET_CHARS))

    # 4. 裸数字
    for fid, f in frags.items():
        bare = re.findall(r"\d+", _strip_placeholders(f["text"]))
        bad = [n for n in bare if n not in literal_allow]
        if bad:
            _fail(problems, "%s: 裸数字 %s——改用 {{}} 占位符或加进 literal_allow 并附理由"
                  % (fid, "、".join(bad[:6])))

    # 5. 占位符白名单
    for fid, f in frags.items():
        for name, _arg in PLACEHOLDER_RE.findall(f["text"]):
            if name not in ALLOWED_PLACEHOLDERS:
                _fail(problems, "%s: 未知占位符 {{%s}}" % (fid, name))

    # 6. 8-gram 重叠
    for fid, f in frags.items():
        target_text = _target_text(f["target"])
        if not target_text:
            if verbose:
                print("· %s: 取不到 target=%s 的正文，跳过重叠检查" % (fid, f["target"]))
            continue
        a, b = _ngrams(f["text"]), _ngrams(target_text)
        if not a or not b:
            continue
        overlap = len(a & b) / float(len(a))
        if overlap >= float(lint_cfg.get("overlap_reject") or 0.8):
            _fail(problems, "%s: 与 %s 的 8-gram 重叠 %.2f ≥ 阈值——同一规则不要写两遍"
                  % (fid, f["target"], overlap))

    # 7. 源 hash 新鲜度（compiler 已按当前文件算；这里独立复算一次）
    for fid, f in frags.items():
        path = os.path.join(root, f["doc"].replace("/", os.sep))
        if not os.path.isfile(path):
            _fail(problems, "%s: 源文档不存在 %s" % (fid, f["doc"]))
            continue
        actual = compiler._file_sha(path)
        if actual != f.get("source_sha"):
            _fail(problems, "%s: 源文档已变（%s），重新 compile 并复核片段" % (fid, f["doc"]))

    # 8. depends_on glob 至少在一个项目里命中
    projects = _project_globs(root)
    for rid, r in rules.items():
        for pattern in r.get("depends_on") or ():
            if not projects:
                continue
            hit = any(glob.glob(os.path.join(p, pattern.replace("/", os.sep))) for p in projects)
            if not hit:
                _fail(problems, "%s: depends_on 模式 %s 在所有 projects/* 里都命中不到" % (rid, pattern))

    # 9. blocker 必须有 fixture
    test_file = os.path.join(root, "tests", "test_rule_blockers.py")
    for rid, r in rules.items():
        if r.get("severity") != "blocker":
            continue
        func = "test_rule_" + re.sub(r"[^0-9a-zA-Z]+", "_", rid).strip("_")
        if not os.path.isfile(test_file):
            _fail(problems, "%s: 缺 fixture 文件 tests/test_rule_blockers.py" % rid)
            continue
        with open(test_file, encoding="utf-8") as f:
            src = f.read()
        if ("def %s(" % func) not in src:
            _fail(problems, "%s: 缺 fixture 函数 %s()" % (rid, func))

    # 10. 生成物一致
    ok, msg = compiler.compile_file(check=True)
    if not ok:
        _fail(problems, msg)

    return problems, {"rules": len(rules), "fragments": len(frags),
                      "blockers": len([1 for r in rules.values() if r["severity"] == "blocker"]),
                      "catalog_sha": body["catalog_sha"]}


def main():
    ap = argparse.ArgumentParser(description="规则主表十条判据")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    problems, stats = lint(a.root, verbose=a.verbose)
    if problems:
        for p in problems:
            print("✗ %s" % p, file=sys.stderr)
        print("规则 %d · 片段 %d · blocker %d；%d 条不合格"
              % (stats["rules"], stats["fragments"], stats["blockers"], len(problems)), file=sys.stderr)
        return 1
    print("✓ 规则 %d · 片段 %d · blocker %d · catalog %s"
          % (stats["rules"], stats["fragments"], stats["blockers"], stats["catalog_sha"][:19]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
