#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pipeline_spec.py — Web 展示契约快照（数字 / 画风 / 槽位）。

阶段、锁、CLI 命令注册表已退役：
- Web 工作台不再渲染 CLI 流水线，`/api/pipeline/manifest` 只返回展示所需字段；
- 阶段真源回到 `docs/production-rules.md` 与 Web 工作台，不再在代码里维护第二份；
- 数字只从门禁真源（`check_script` / `chapter_budget` / `prompt_rules`）import 或派生，
  不许在这里重述时长/字数；画风卡从 `references/style-cards.md` 解析。

用法：
    Web 交付页的流水线规格
    Web 交付页的流水线规格
"""

import argparse
import json
import os
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from studio_core import chapter_budget, check_script, prompt_rules, shot_contract, video_model
from studio_core.style_cards import resolve_style, style_model  # noqa: F401  (再导出)


def _read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def app_version():
    """Application version from server/version.py (single source)."""
    path = os.path.join(ROOT, "server", "version.py")
    if os.path.isfile(path):
        match = re.search(r'(?m)^__version__\s*=\s*["\']([0-9][0-9A-Za-z.\-]*)["\']', _read(path))
        if match:
            return match.group(1)
    return "2.1.0"


def numbers(target_seconds=None):
    """契约数字快照（不参与任何判定）。

    段长 / 段内镜数按默认档（`seedance20`）渲染：给文档与前端展示用，
    实际判定读 `video_model.segment_rule(项目当前模型)`。
    """
    sec = chapter_budget.normalize_target_seconds(target_seconds)
    lo, hi = check_script.shot_total_range(sec)
    s_lo, s_hi = prompt_rules.SHOT_DUR
    default_rule = video_model.segment_rule(video_model.DEFAULT_VIDEO_MODEL)
    d_lo, d_hi = prompt_rules.speech_chars(sec)
    return {
        "chapter_seconds": sec,
        "shot_total_seconds": [lo, hi],
        "shot_min": check_script.shot_min_for(sec),
        "shot_seconds": [s_lo, s_hi],
        "segment_seconds": [default_rule.min_seconds, default_rule.max_seconds],
        "segment_shots": [default_rule.shot_min, default_rule.shot_max],
        "speech_chars": [d_lo, d_hi],
        "speech_rate": prompt_rules.SPEECH_RATE,
        "speech_min_ratio": prompt_rules.SPEECH_MIN_RATIO,
        "speech_max_ratio": prompt_rules.SPEECH_MAX_RATIO,
    }


def manifest(project=None, ch=None, target_seconds=None):
    """只返回 Web 展示所需字段；不再返回 stages / commands / runs / locks / read_slices。"""
    return {
        "ok": True,
        "spec_version": app_version(),
        "project": project or "",
        "numbers": numbers(target_seconds),
        "styles": style_model(),
        "slots": shot_contract.slot_spec(),
        # 老骨架的文本占位符：判断位里留着它仍算没填；词面只在这里出一次
        "slot_placeholder": shot_contract.SLOT_PLACEHOLDER,
    }


def validate():
    problems = []
    try:
        model = style_model()
        if model["source"] != "references/style-cards.md":
            problems.append("画风表来源不对")
    except Exception as e:
        problems.append(str(e))
    nums = numbers()
    if tuple(nums["shot_total_seconds"]) != tuple(check_script.shot_total_range(None)):
        problems.append("数字与 check_script.shot_total_range 不一致")
    if nums["shot_min"] != check_script.shot_min_for(None):
        problems.append("镜数下限与 check_script.shot_min_for 不一致")
    if float(nums["chapter_seconds"]) != chapter_budget.normalize_target_seconds(None):
        problems.append("单章秒数与 chapter_budget.normalize_target_seconds 不一致")
    slots = shot_contract.slot_spec()
    if [x["key"] for x in slots] != list(shot_contract.REQUIRED_SLOTS +
                                          shot_contract.OPTIONAL_SLOTS):
        problems.append("槽位清单与 shot_contract 不一致")
    if {x["key"] for x in slots if x["required"]} != set(shot_contract.REQUIRED_SLOTS):
        problems.append("带 required 标记的槽位不等于 REQUIRED_SLOTS")
    if set(shot_contract.empty_slots()) != set(shot_contract.REQUIRED_SLOTS +
                                                shot_contract.OPTIONAL_SLOTS +
                                                shot_contract.CARD_SLOTS):
        problems.append("骨架空槽与契约清单不一致")
    if not app_version() or app_version() == "unknown":
        problems.append("server/version.py 没有可解析的 __version__")
    return problems


def selftest():
    problems = validate()
    if problems:
        print("✗ pipeline_spec 自检失败：")
        for p in problems:
            print("  - " + p)
        return 1
    m = manifest()
    print("✓ pipeline_spec 自检通过")
    print("  画风卡 %d / 参数组 %d" % (len(m["styles"]["cards"]), len(m["styles"]["groups"])))
    print("  槽位 %d：%s" % (len(m["slots"]), ", ".join(x["key"] for x in m["slots"])))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Web 展示契约：数字 / 画风 / 槽位")
    ap.add_argument("--json", action="store_true", help="输出 manifest")
    ap.add_argument("--project", default="", help="项目目录（仅回填 project 字段）")
    ap.add_argument("--chapter", type=int, default=0)
    ap.add_argument("--seconds", type=float, default=None,
                    help="按该章目标秒数派生数字快照（纯数值清洗，无全局默认）")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv if argv is not None else sys.argv[1:])
    if args.self_test:
        return selftest()
    print(json.dumps(manifest(args.project, args.chapter or None, args.seconds),
                     ensure_ascii=False, indent=2))
    return 0

