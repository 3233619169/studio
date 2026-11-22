#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pipeline_spec.py — 阶段 / 锁 / 产物 / 门禁的唯一注册表（纯标准库）

为什么要有这个文件：阶段定义此前散在 SKILL.md、stage_plan.py、GeekConsoleModal、
EpisodeStage、build_hub_data、get_episodes_detailed_status 与 drama.py next 七处，
改一处必漏六处。这里把「一步是什么、吃什么、产什么、过哪些门」收成一份数据，
服务端 `/api/pipeline/manifest` 与前端阶段条都只读它。

约束：
- 门禁名只能来自 `drama_core.GATE_ORDER`，不许自造 `cast` 之类的名字。
- 读取切片只能来自 `stage_plan.STAGES`，不许另起一套 key。
- 数字只能从门禁真源（`check_script` / `episode_budget` / `prompt_rules`）import
  或经其派生函数计算，不许在这里重述时长/字数。
- 画风卡从 `references/style-cards.md` 的表格解析；解析不出一律报错，不做兜底猜测。

用法：
    python pipeline_spec.py --json
    python pipeline_spec.py --json --project ./projects/xxx
    python pipeline_spec.py --self-test
"""

import argparse
import json
import os
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import check_script
import drama_core
import episode_budget
import prompt_rules
import shot_contract
import stage_plan
import video_model
# resolve_style 在这里是**再导出**：studio_server 与 tests 都走 `pipeline_spec.resolve_style`，
# 不能因为本模块自己没调用就删掉（曾按 F401 误删过一次，58 个用例当场变红）。
from style_cards import resolve_style, style_model  # noqa: F401
from work_locks import (LOCKS, _field, _is_todo, _meta,  # noqa: F401
                         blocking_locks, lock_values, style_lock_state)


STAGE_ORDER = (
    "init", "preflight", "write", "check",
    "scaffold", "apply", "record", "package",
)

# 门禁中文名只在这里写一次；界面上「少一道门」比写错名字更难发现
# （旧的 health-check 自建 6 条表，assets / content 两道门被静默丢掉了）。
GATE_LABELS = {
    "preflight": "预检与锁",
    "script": "逐镜剧本与对白规约",
    "fidelity": "原著保真与改编溯源",
    "consistency": "角色与场景视觉一致性",
    "assets": "资产图与接线单",
    "h3": "分镜提示词三位一体",
    "content": "成片内容与配额",
    "delivery": "交付闭环",
}

# inputs_hard 缺一个就停；inputs_soft 缺了只降级，但要在 contract 里标出来。
# 每个可单步执行的阶段只有一个 HTTP 入口。前端极客控制台按 manifest 渲染，
# 不再自己维护「阶段号 → 端点」表——那张表以前和 STAGES 分叉过。
RUN_ENDPOINTS = {
    "init": "stage0-init",
    "preflight": "stage1-preflight",
    "check": "stage2-check",
    "scaffold": "stage3-scaffold",
    "apply": "stage3-apply",
    "record": "stage4-record",
    "package": "stage5-package",
}

STAGES = (
    {
        "key": "init",
        "no": "0",
        "title": "工作区初始化",
        "kind": "command",
        "do": "建台账与画风锁骨架；锁未定不得进入下一步",
        "commands": ['{s}/ledger.py init --project {p} --name {name}'],
        "inputs_hard": [],
        "inputs_soft": ["原著全文或分章文本"],
        "produces": ["ledger.json", "drama_meta.json", "03-画风锁.md",
                     "04-素材接线单.md"],
        "gates": [],
        "read_key": [],
    },
    {
        "key": "preflight",
        "no": "1",
        "title": "预检与分集",
        "kind": "command",
        "do": "读台账、算对白容量、算集号；六把锁未定即 FAIL",
        "commands": ['{s}/ledger.py preflight --project {p} --chapter {ch}'],
        "inputs_hard": ["ledger.json"],
        "inputs_soft": ["meta.json", "00-原著章节.md"],
        "produces": [],
        "gates": ["preflight"],
        "read_key": ["status", "plan"],
    },
    {
        "key": "write",
        "no": "2",
        "title": "写本集剧本",
        "kind": "authoring",
        "do": "按剧本格式逐镜写；落盘后装配保真清单骨架",
        "commands": [
            '{s}/ledger.py fill --project {p} --episode {ep}',
            '{s}/verify_all.py --project {p} --episode {ep} --brief',
        ],
        "inputs_hard": ["ledger.json", "00-原著章节.md"],
        "inputs_soft": ["fidelity/ep-{ep}.json", "03-画风锁.md"],
        "produces": ["scripts/ep-{ep}.md", "fidelity/ep-{ep}.json"],
        "gates": ["script", "fidelity"],
        "read_key": ["evidence", "write"],
    },
    {
        "key": "check",
        "no": "3",
        "title": "机检（只查本集）",
        "kind": "command",
        "do": "格式 FAIL 当场改；保真 FAIL 是改戏，不是排版",
        "commands": ['{s}/verify_all.py --project {p} --episode {ep} --brief'],
        "inputs_hard": ["scripts/ep-{ep}.md"],
        "inputs_soft": ["fidelity/ep-{ep}.json", "04-素材接线单.md"],
        "produces": ["docs/warn-ledger.md"],
        "gates": ["script", "fidelity", "consistency", "assets"],
        "read_key": ["check"],
    },
    {
        "key": "scaffold",
        "no": "4",
        "title": "生成分镜骨架",
        "kind": "command",
        "do": "先体检；有 FAIL 不出骨架。产出唯一需要人填的槽位表",
        "commands": ['{s}/drama.py scaffold --project {p} --episode {ep}'],
        "inputs_hard": ["scripts/ep-{ep}.md", "fidelity/ep-{ep}.json",
                        "04-素材接线单.md"],
        "inputs_soft": ["03-画风锁.md"],
        "produces": ["model/ep-{ep}.json"],
        "gates": ["preflight"],
        "read_key": ["assets", "h3"],
    },
    {
        "key": "apply",
        "no": "5",
        "title": "编译镜头提示词",
        "kind": "command",
        "do": "槽位填完一次编译；完整性或 H3 门 FAIL 不落 prompts",
        "commands": ['{s}/drama.py apply --project {p} --episode {ep}'],
        "inputs_hard": ["model/ep-{ep}.json"],
        "inputs_soft": [],
        "produces": ["prompts/ep-{ep}.md", "model/ep-{ep}.lock.json"],
        "gates": ["h3", "content"],
        "read_key": ["h3"],
    },
    {
        "key": "record",
        "no": "6",
        "title": "登记本集",
        "kind": "command",
        "do": "一条命令写台账并跑六道门；缺文件就报错，不许手改 JSON",
        "commands": ['{s}/ledger.py record --verify --project {p} --episode {ep} '
                     '--chapter {ch} --events "…"'],
        "inputs_hard": ["scripts/ep-{ep}.md", "fidelity/ep-{ep}.json",
                        "prompts/ep-{ep}.md"],
        "inputs_soft": ["model/ep-{ep}.json"],
        "produces": ["ledger.json"],
        "gates": list(drama_core.GATE_ORDER),
        "read_key": ["ledger"],
    },
    {
        "key": "package",
        "no": "7",
        "title": "打包交付",
        "kind": "command",
        "do": "打原始字节 zip，并在包内复检 H3",
        "commands": ['{s}/drama.py package --project {p} --episode {ep}'],
        "inputs_hard": ["prompts/ep-{ep}.md", "scripts/ep-{ep}.md"],
        "inputs_soft": ["04-素材接线单.md"],
        "produces": ["deliver/ep-{ep}-package.zip"],
        "gates": ["delivery"],
        "read_key": [],
    },
)

def _read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def skill_version():
    for candidate in ("CLAUDE.md", "SKILL.md", "CHANGELOG.md"):
        p = os.path.join(ROOT, candidate)
        if os.path.isfile(p):
            text = _read(p)
            m = re.search(r"(?m)^\s{0,4}version:\s*([0-9][0-9A-Za-z.\-]*)", text)
            if m:
                return m.group(1)
    return "4.3.0"


def numbers(target_seconds=None):
    """契约数字快照（不参与任何判定）。

    段长 / 段内镜数按**默认档**（`seedance20`）渲染：这里是给文档与前端展示的
    数字快照，实际判定读 `video_model.segment_rule(项目当前模型)`，不要在
    本文件或消费方拿这些数字做门禁。单集秒数 / 镜头合计 / 镜数下限 / 台词容量
    按该集 target 派生（缺省 90 秒），不再把 60 秒基准值当默认口径。
    """
    sec = episode_budget.normalize_target_seconds(target_seconds)
    lo, hi = check_script.shot_total_range(sec)
    s_lo, s_hi = prompt_rules.SHOT_DUR
    default_rule = video_model.segment_rule(video_model.DEFAULT_VIDEO_MODEL)
    d_lo, d_hi = prompt_rules.speech_chars(sec)
    return {
        "ep_seconds": sec,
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


def _render(value, project, ep, ch, name):
    return str(value).format(
        s=HERE, p=project or "<项目目录>", ep=ep or "N",
        ch=ch or "N", name=name or "<书名>",
    )


def manifest(project=None, ep=None, ch=None, target_seconds=None):
    meta = _meta(project) if project else {}
    stages = []
    for st in STAGES:
        item = dict(st)
        item["commands"] = [_render(c, project, ep, ch, meta.get("name"))
                            for c in st["commands"]]
        item["produces"] = [_render(x, project, ep, ch, meta.get("name"))
                            for x in st["produces"]]
        item["gates"] = list(st["gates"])
        stages.append(item)
    return {
        "ok": True,
        "spec_version": skill_version(),
        "stage_order": list(STAGE_ORDER),
        "gates": list(drama_core.GATE_ORDER),
        "stages": stages,
        "locks": lock_values(project),
        "blocking_locks": [x["key"] for x in blocking_locks(project)],
        "numbers": numbers(target_seconds),
        "styles": style_model(),
        "slots": shot_contract.slot_spec(),
        # 老骨架的文本占位符：判断位里留着它仍算没填；词面只在这里出一次，前端不复制
        "slot_placeholder": shot_contract.SLOT_PLACEHOLDER,
        "runs": {k: v for k, v in RUN_ENDPOINTS.items()
                 if k in STAGE_ORDER},
        "read_slices": list(stage_plan.ORDER),
    }


def validate():
    problems = []
    keys = [s["key"] for s in STAGES]
    if tuple(keys) != STAGE_ORDER:
        problems.append("STAGES 顺序与 STAGE_ORDER 不一致：%s" % keys)
    if len(set(keys)) != len(keys):
        problems.append("STAGES key 重复")
    gates = set(drama_core.GATE_ORDER)
    if set(GATE_LABELS) != gates:
        problems.append("GATE_LABELS 与 GATE_ORDER 不一致：缺 %s / 多 %s"
                        % (sorted(gates - set(GATE_LABELS)),
                           sorted(set(GATE_LABELS) - gates)))
    for st in STAGES:
        if st["kind"] not in ("command", "authoring"):
            problems.append("%s.kind 非法" % st["key"])
        if not st.get("do"):
            problems.append("%s 缺 do" % st["key"])
        bad = [g for g in st["gates"] if g not in gates]
        if bad:
            problems.append("%s 引用了不存在的门：%s" % (st["key"], bad))
        bad = [k for k in st["read_key"] if k not in stage_plan.STAGES]
        if bad:
            problems.append("%s 引用了不存在的读取切片：%s" % (st["key"], bad))
        for cmd in st["commands"]:
            m = re.match(r"^\{s\}/([\w.]+\.py)", cmd)
            if not m:
                problems.append("%s 命令未指向 scripts/*.py：%s" % (st["key"], cmd))
            elif not os.path.isfile(os.path.join(HERE, m.group(1))):
                problems.append("%s 引用了不存在的脚本：%s" % (st["key"], m.group(1)))
        for art in st["produces"]:
            if os.path.isabs(art) or ".." in art:
                problems.append("%s 产物路径越界：%s" % (st["key"], art))
    bad = [k for k in RUN_ENDPOINTS if k not in keys]
    if bad:
        problems.append("RUN_ENDPOINTS 引用了不存在的阶段：%s" % bad)
    need = [s["key"] for s in STAGES
            if s["kind"] == "command" and s["key"] not in RUN_ENDPOINTS]
    if need:
        problems.append("可执行阶段缺单步入口：%s" % need)
    extra = [s["key"] for s in STAGES
             if s["kind"] != "command" and s["key"] in RUN_ENDPOINTS]
    if extra:
        problems.append("非命令阶段不该有单步入口：%s" % extra)
    lock_keys = [x["key"] for x in LOCKS]
    if len(set(lock_keys)) != len(lock_keys):
        problems.append("锁 key 重复")
    for item in LOCKS:
        if item["required"] and not (item.get("fixed") or item.get("choices")):
            problems.append("锁 %s 必填但没有取值来源" % item["key"])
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
    if float(nums["ep_seconds"]) != episode_budget.normalize_target_seconds(None):
        problems.append("单集秒数与 episode_budget.normalize_target_seconds 不一致")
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
    if drama_core.SLOT_HINT != shot_contract.SLOT_PLACEHOLDER:
        problems.append("骨架占位符词面与 drama_core 分叉")
    if not skill_version() or skill_version() == "unknown":
        problems.append("SKILL.md 没有可解析的 version")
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
    print("  阶段 %d：%s" % (len(m["stages"]), " → ".join(m["stage_order"])))
    print("  门禁 %d：%s" % (len(m["gates"]), ", ".join(m["gates"])))
    print("  锁 %d / 画风卡 %d / 参数组 %d" % (
        len(m["locks"]), len(m["styles"]["cards"]),
        len(m["styles"]["groups"])))
    print("  单步入口 %d：%s" % (len(m["runs"]), ", ".join(sorted(m["runs"]))))
    print("  槽位 %d：%s" % (len(m["slots"]),
                            ", ".join(x["key"] for x in m["slots"])))
    return 0


def main():
    ap = argparse.ArgumentParser(description="阶段 / 锁 / 产物 / 门禁注册表")
    ap.add_argument("--json", action="store_true", help="输出 manifest")
    ap.add_argument("--project", default="", help="读取该项目的锁状态")
    ap.add_argument("--episode", type=int, default=0)
    ap.add_argument("--chapter", type=int, default=0)
    ap.add_argument("--seconds", type=float, default=None,
                    help="按该集目标秒数派生数字快照（缺省 90，区间 60~180）")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return selftest()
    print(json.dumps(manifest(args.project, args.episode or None,
                              args.chapter or None, args.seconds),
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
