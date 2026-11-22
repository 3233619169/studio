#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""studio_contract.py — 前端读模型的唯一装配层（纯标准库）

前端此前各页各拼一套：阶段靠文件存在性猜、镜头靠正则拆 prompts、数字各抄一份。
这里只做三件事：
1. 从真源读：剧本用 `check_script.parse_episodes`，模型用 `drama_core.load_model`，
   诊断用 `drama_core.collect_diagnostics`，阶段/门禁/锁用 `pipeline_spec`。
2. 输出稳定 JSON：阶段状态、产物清单、镜头时间线、门禁汇总。
3. 不写产物、不改台账（collect_diagnostics 的台账说明是诊断的一部分，不在此层引入）。

用法：
    python studio_contract.py --project ./projects/xxx --episode 1 --json
    python studio_contract.py --project ./projects/xxx --hub --json
    python studio_contract.py --project ./projects/xxx --episode 1 --gates --json
    python studio_contract.py --self-test
"""

import argparse
import glob
import hashlib
import json
import os
import re
import sys
import studio_workflow

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import check_script
import drama_core
import pipeline_spec
import prompt_rules
import shot_contract


def _read(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def _meta(project):
    path = os.path.join(project, "drama_meta.json")
    if not os.path.isfile(path):
        return {}
    try:
        data = json.loads(_read(path))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _ledger(project):
    path = os.path.join(project, "ledger.json")
    if not os.path.isfile(path):
        return {}
    try:
        data = json.loads(_read(path))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _script_path(project, ep):
    try:
        return drama_core.script_path(project, ep)
    except Exception:
        return None


def _script_draft_path(project, ep):
    return os.path.join(project, ".studio", "script-drafts", "ep-%03d.md" % int(ep))


def _workspace_state(project):
    path = os.path.join(project, ".studio_workspace_state.json")
    if not os.path.isfile(path):
        return {}
    try:
        data = json.loads(_read(path))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _hash_files(paths):
    digest = hashlib.sha256()
    found = False
    for path in paths:
        if not path or not os.path.isfile(path):
            continue
        found = True
        digest.update(os.path.relpath(path).replace(os.sep, "/").encode("utf-8"))
        digest.update(b"\0")
        with open(path, "rb") as stream:
            digest.update(stream.read())
        digest.update(b"\0")
    return digest.hexdigest() if found else ""


def _script_episodes(project):
    nums = set()
    for fp in sorted(glob.glob(os.path.join(project, "scripts", "ep-*.md"))):
        try:
            for ep in check_script.parse_episodes(_read(fp)):
                nums.add(int(ep["num"]))
        except Exception:
            continue
    return nums


def discover_episodes(project):
    nums = set()
    for sub in ("scripts", "model", "prompts", "fidelity", "deliver", "chapters"):
        d = os.path.join(project, sub)
        if not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            m = re.match(r"^(?:ep|ch)-(\d+)", name, re.I)
            if m:
                nums.add(int(m.group(1)))
    nums |= _script_episodes(project)
    ledger = _ledger(project)
    nums |= {int(x) for x in ledger.get("episodes_done") or [] if str(x).isdigit()}
    for ch in ledger.get("chapters") or []:
        if str(ch.get("episode") or "").isdigit():
            nums.add(int(ch["episode"]))
    # A locked or draft episode plan is itself a first-class source of future
    # episode identities.  Include it before any script artifacts exist so the
    # workbench can switch to EP-002 immediately after planning and the hub can
    # show the full planned matrix.
    plan_path = os.path.join(project, "episode_plan.json")
    if os.path.isfile(plan_path):
        try:
            plan = json.loads(_read(plan_path))
            if isinstance(plan, dict):
                for item in plan.get("episodes") or []:
                    if isinstance(item, dict) and str(item.get("ep", "")).isdigit():
                        ep = int(item["ep"])
                        if ep > 0:
                            nums.add(ep)
        except (OSError, ValueError, TypeError):
            pass
    return sorted(nums)


def _episode_script(project, ep):
    path = _script_path(project, ep)
    if not path or not os.path.isfile(path):
        return None, ""
    text = _read(path)
    for parsed in check_script.parse_episodes(text):
        if int(parsed["num"]) == int(ep):
            return parsed, path
    return None, path


def _deliver_zip(project, ep):
    hits = sorted(glob.glob(os.path.join(project, "deliver", "ep-%03d*.zip" % ep)))
    return hits[0] if hits else ""


def artifacts(project, ep):
    script_file = _script_path(project, ep) or ""
    return {
        "script": script_file,
        "script_exists": bool(script_file and os.path.isfile(script_file)),
        "fidelity": os.path.join(project, "fidelity", "ep-%03d.json" % ep),
        "fidelity_exists": os.path.isfile(
            os.path.join(project, "fidelity", "ep-%03d.json" % ep)),
        "model": drama_core.model_path(project, ep),
        "model_exists": os.path.isfile(drama_core.model_path(project, ep)),
        "model_lock": drama_core.lock_path(project, ep),
        "model_lock_exists": os.path.isfile(drama_core.lock_path(project, ep)),
        "prompts": os.path.join(project, "prompts", "ep-%03d.md" % ep),
        "prompts_exists": os.path.isfile(
            os.path.join(project, "prompts", "ep-%03d.md" % ep)),
        "package": _deliver_zip(project, ep),
        "package_exists": bool(_deliver_zip(project, ep)),
        "style_lock": os.path.join(project, "03-画风锁.md"),
        "style_lock_exists": os.path.isfile(
            os.path.join(project, "03-画风锁.md")),
        "wiring": os.path.join(project, "04-素材接线单.md"),
        "wiring_exists": os.path.isfile(
            os.path.join(project, "04-素材接线单.md")),
        "ledger": os.path.join(project, "ledger.json"),
        "ledger_exists": os.path.isfile(os.path.join(project, "ledger.json")),
    }


def script_stats(project, ep):
    parsed, _ = _episode_script(project, ep)
    lo, hi = prompt_rules.speech_chars()
    base = {
        "shots_count": 0,
        "dialogue_chars": 0,
        "script_chars": 0,
        "duration_seconds": 0.0,
        "scenes": 0,
        "hooks": 0,
        "dialogue_budget": {"min": lo, "max": hi},
        "is_dialogue_valid": False,
    }
    if not parsed:
        return base
    durs = [s["dur"] for s in parsed["shots"] if s.get("dur")]
    chars = 0
    for row in parsed.get("dialogues") or []:
        say = row[1] if isinstance(row, (list, tuple)) and len(row) > 1 else row
        chars += len(str(say or "").strip())
    if not chars:
        chars = int(parsed.get("dialogue_chars") or 0)
    duration = round(sum(durs), 1)
    speech_sec = chars / prompt_rules.SPEECH_RATE if chars else 0.0
    ratio = (speech_sec / duration) if duration else 0.0
    if duration:
        lo, hi = prompt_rules.speech_chars(duration)
    body = "".join(parsed.get("lines") or [])
    base.update({
        "title": parsed.get("title") or "",
        "shots_count": len(parsed["shots"]),
        "dialogue_chars": chars,
        "script_chars": len("".join(body.split())),
        "duration_seconds": duration,
        "scenes": parsed.get("scenes") or 0,
        "hooks": parsed.get("hooks") or 0,
        "speech_seconds": round(speech_sec, 1),
        "dialogue_ratio": round(ratio, 3),
        "dialogue_budget": {"min": lo, "max": hi},
        # 与 check_script 同口径：台词念完所需秒数 / 本集镜头总时长
        "is_dialogue_valid": bool(
            duration and prompt_rules.SPEECH_MIN_RATIO <= ratio
            <= prompt_rules.SPEECH_MAX_RATIO),
    })
    return base


def model_view(project, ep):
    data, err = drama_core.load_model(project, ep)
    if not data:
        return {"exists": False, "error": err, "segments": [], "shots": [],
                "missing": [], "missing_total": 0}
    shots = data.get("shots") or {}
    if isinstance(shots, list):
        shots = {str(s.get("shot_id", i + 1)): s for i, s in enumerate(shots)}
    rows = []
    for no, shot in shots.items():
        gaps = shot_contract.contract_gaps(shot) if isinstance(shot, dict) else ["<旧版字符串>"]
        rows.append({
            "no": int(no) if str(no).isdigit() else no,
            "filled": len(shot_contract.REQUIRED_SLOTS) - len(gaps),
            "required": len(shot_contract.REQUIRED_SLOTS),
            "gaps": gaps,
            "subject": (shot or {}).get("subject", "") if isinstance(shot, dict) else "",
        })
    rows.sort(key=lambda x: x["no"] if isinstance(x["no"], int) else 0)
    segments = (data.get("_context") or {}).get("segments") or []
    return {
        "exists": True,
        "error": "",
        "segments": segments,
        "shots": rows,
        "missing": drama_core.missing_model_fields(data),
        "missing_total": len(drama_core.missing_model_fields(data)),
        "compiled": bool(data.get("_compiled")),
        "episode": data.get("episode"),
    }


def _render_ep(token, ep):
    return token.replace("{ep}", "%03d" % int(ep))


def _input_present(project, ep, token):
    token = _render_ep(token, ep)
    if token.startswith("scripts/ep-") and token.endswith(".md"):
        return bool(_script_path(project, ep))
    if token == "00-原著章节.md":
        if os.path.isfile(os.path.join(project, token)):
            return True
        chapters = os.path.join(project, "chapters")
        if os.path.isdir(chapters) and any(
                os.path.isfile(os.path.join(chapters, x))
                for x in os.listdir(chapters)):
            return True
        return os.path.isfile(os.path.join(project, "00-原著全文.txt"))
    if "/" not in token and "." not in token:
        return True
    return os.path.isfile(os.path.join(project, token))


def _done_flags(project, ep, arts):
    recorded = int(ep) in {
        int(x) for x in _ledger(project).get("episodes_done") or []
        if str(x).isdigit()
    }
    script_done = bool(arts["script_exists"] and _episode_script(project, ep)[0])
    apply_done = False
    if arts["prompts_exists"] and arts["model_lock_exists"]:
        # 产物在、锁也在还不够：锁里的 prompt_sha256 与 inputs 必须对得上当前产物/模型/源文件。
        apply_done = drama_core.lock_status(project, ep)[0] == "ok"
    return {
        "init": bool(arts["ledger_exists"] and arts["style_lock_exists"]
                     and arts["wiring_exists"]),
        "preflight": bool(script_done or recorded),
        "write": script_done,
        "check": bool(script_done and arts["fidelity_exists"]),
        "scaffold": bool(arts["model_exists"]),
        "apply": apply_done,
        "record": recorded,
        "package": bool(arts["package_exists"]),
    }


def stage_states(project, ep):
    arts = artifacts(project, ep)
    done = _done_flags(project, ep, arts)
    blocking = pipeline_spec.blocking_locks(project)
    blocking_keys = [x["key"] for x in blocking]
    out = []
    current = None
    for st in pipeline_spec.STAGES:
        key = st["key"]
        missing = []
        if not done[key] and key != "init":
            missing = [_render_ep(x, ep) for x in st["inputs_hard"]
                       if not _input_present(project, ep, x)]
        if done[key]:
            status, reason = "done", ""
        elif key == "apply" and arts["prompts_exists"] and arts["model_lock_exists"]:
            status, reason = "stale", drama_core.lock_status(project, ep)[1]
        elif key != "init" and blocking:
            status = "blocked"
            reason = "锁未定：" + "、".join(blocking_keys)
        elif missing:
            status, reason = "blocked", "缺：" + "、".join(missing)
        else:
            status, reason = "ready", ""
        out.append({
            "key": key,
            "no": st["no"],
            "title": st["title"],
            "kind": st["kind"],
            "do": st["do"],
            "status": status,
            "reason": reason,
            "missing": missing,
            "commands": [c.replace("{ep}", str(ep)) for c in st["commands"]],
            "produces": [_render_ep(x, ep) for x in st["produces"]],
            "gates": list(st["gates"]),
        })
        if current is None and not done[key]:
            current = key
    # 正式剧本是一个真实的工作阶段，但它不产生最终 scripts/ 产物。
    # 只看 STAGES 的最终文件会把一个剧本已就绪的项目误报回 preflight。
    if (os.path.isfile(_script_draft_path(project, ep))
            and not arts["script_exists"]):
        current = "script_draft"
    return out, current


def episode_view(project, ep, include_gates=False):
    meta = _meta(project)
    arts = artifacts(project, ep)
    stages, current = stage_states(project, ep)
    locks = pipeline_spec.lock_values(project)
    view = {
        "ok": True,
        "project": os.path.abspath(project),
        "episode": int(ep),
        "meta": meta,
        "title": meta.get("name") or os.path.basename(os.path.abspath(project)),
        "style": {
            "lock": pipeline_spec.style_lock_state(project),
            "style": meta.get("style") or "",
        },
        "locks": locks,
        "blocking_locks": [x["key"] for x in locks
                           if x["required"] and x["status"] != "ok"],
        "artifacts": arts,
        "stages": stages,
        "current_stage": current,
        "stats": script_stats(project, ep),
        "model": model_view(project, ep),
        "numbers": pipeline_spec.numbers(),
    }
    if include_gates:
        view["gates"] = gate_view(project, ep)
    return view


def _gate_state(summary, coverage):
    if summary.get("FAIL", 0):
        return "fail", True
    if summary.get("SKIPPED", 0):
        return "pending", True
    if summary.get("WARN", 0):
        return "warn", False
    return "passed", False


def _script_draft_gate_view(project, ep):
    draft = _script_draft_path(project, ep)
    coverage = {gate: "deferred" for gate in drama_core.GATE_ORDER}
    coverage["script"] = "executed"
    if not os.path.isfile(draft):
        diags = [drama_core.diag(
            "script", "SKIPPED", "第 %d 集剧本不存在：%s" % (
                ep, os.path.relpath(draft, project).replace(os.sep, "/")),
            {"episode": int(ep), "file": os.path.relpath(draft, project).replace(os.sep, "/")},
            "先生成或保存剧本", "script.draft.missing")]
        coverage["script"] = "skipped"
    else:
        # 延迟导入避免 studio_contract 与 studio_server 的顶层循环依赖。
        from studio_server import script_draft_text_diagnostics
        diags = script_draft_text_diagnostics(project, ep, _read(draft))

    summary = drama_core.summarize(diags)
    state, blocking = _gate_state(summary, coverage)
    by_gate = []
    for gate in drama_core.GATE_ORDER:
        rows = [d for d in diags if d.get("gate") == gate]
        gate_status = coverage.get(gate, "deferred")
        by_gate.append({
            "gate": gate,
            "status": gate_status,
            "fail": len([d for d in rows if d["level"] == "FAIL"]),
            "warn": len([d for d in rows if d["level"] == "WARN"]),
            "waived": len([d for d in rows if d["level"] == "WAIVED"]),
            "skipped": len([d for d in rows if d["level"] == "SKIPPED"]),
            "passed": gate_status == "executed" and not any(
                d["level"] == "FAIL" for d in rows),
        })
    return {
        "version": drama_core.VERSION,
        "tool": drama_core.TOOL,
        "generated_at": drama_core.now(),
        "project": os.path.abspath(project),
        "episode": int(ep),
        "profile": "script_draft",
        "source": "draft",
        "status": state,
        "blocking": blocking,
        "input_hash": _hash_files([draft]),
        "summary": summary,
        "diagnostics": diags,
        "coverage": coverage,
        "ok": not blocking,
        "gates": by_gate,
    }


def _partial_gate_view(project, ep, profile, wanted, source="final"):
    diags, executed = drama_core.collect_diagnostics(
        project, ep, gates=tuple(wanted))
    coverage = {
        gate: (executed.get(gate, "deferred") if gate in wanted else "deferred")
        for gate in drama_core.GATE_ORDER
    }
    summary = drama_core.summarize(diags)
    state, blocking = _gate_state(summary, coverage)
    by_gate = []
    for gate in drama_core.GATE_ORDER:
        rows = [d for d in diags if d.get("gate") == gate]
        gate_status = coverage[gate]
        by_gate.append({
            "gate": gate,
            "status": gate_status,
            "fail": len([d for d in rows if d["level"] == "FAIL"]),
            "warn": len([d for d in rows if d["level"] == "WARN"]),
            "waived": len([d for d in rows if d["level"] == "WAIVED"]),
            "skipped": len([d for d in rows if d["level"] == "SKIPPED"]),
            "passed": gate_status == "executed" and not any(
                d["level"] == "FAIL" for d in rows),
        })
    payload = drama_core.payload(project, ep, diags, coverage=coverage)
    payload.update({
        "profile": profile,
        "source": source,
        "status": state,
        "blocking": blocking,
        "input_hash": _hash_files([
            _script_path(project, ep),
            os.path.join(project, "fidelity", "ep-%03d.json" % int(ep)),
        ]),
        "ok": not blocking,
        "gates": by_gate,
    })
    return payload


def gate_view(project, ep, gates=None, profile=None):
    if profile is None:
        state = _workspace_state(project).get("status")
        if (os.path.isfile(_script_draft_path(project, ep))
                and not os.path.isfile(_script_path(project, ep))
                and state in (None, "script_draft", "initializing")):
            profile = "script_draft"
        elif (os.path.isfile(_script_path(project, ep))
              and not os.path.isfile(drama_core.prompt_path(project, ep))):
            profile = "storyboard_handoff"
        else:
            profile = "delivery"
    if profile == "script_draft":
        return _script_draft_gate_view(project, ep)
    if profile == "storyboard_handoff":
        return _partial_gate_view(
            project, ep, "storyboard_handoff", ("script", "fidelity"))

    diags, coverage = drama_core.collect_diagnostics(project, ep, gates=gates)
    payload = drama_core.payload(project, ep, diags, coverage=coverage)
    summary = payload["summary"]
    by_gate = []
    for gate in drama_core.GATE_ORDER:
        rows = [d for d in diags if d.get("gate") == gate]
        status = coverage.get(gate)
        by_gate.append({
            "gate": gate,
            "status": status,
            "fail": len([d for d in rows if d["level"] == "FAIL"]),
            "warn": len([d for d in rows if d["level"] == "WARN"]),
            "waived": len([d for d in rows if d["level"] == "WAIVED"]),
            "skipped": len([d for d in rows if d["level"] == "SKIPPED"]),
            "passed": status == "executed" and not any(d["level"] == "FAIL" for d in rows),
        })
    state, blocking = _gate_state(summary, coverage)
    payload.update({
        "profile": "delivery",
        "source": "final",
        "status": state,
        "blocking": blocking,
        "input_hash": _hash_files([
            _script_path(project, ep),
            os.path.join(project, "fidelity", "ep-%03d.json" % int(ep)),
        ]),
    })
    payload["ok"] = not blocking
    payload["gates"] = by_gate
    return payload


def episode_summary(project, ep):
    stats = script_stats(project, ep)
    stages, current = stage_states(project, ep)
    arts = artifacts(project, ep)
    return {
        "episode": int(ep),
        "title": stats.get("title") or "",
        "current_stage": current,
        "done": [s["key"] for s in stages if s["status"] == "done"],
        "shots": stats["shots_count"],
        "dialogue_chars": stats["dialogue_chars"],
        "duration_seconds": stats["duration_seconds"],
        "has_script": arts["script_exists"],
        "has_script_draft": (
            os.path.isfile(os.path.join(project, ".studio", "script-drafts", "ep-%03d.md" % int(ep)))
            and os.path.getsize(os.path.join(project, ".studio", "script-drafts", "ep-%03d.md" % int(ep))) > 0
        ),
        "has_model": arts["model_exists"],
        "has_prompts": arts["prompts_exists"],
        "has_package": arts["package_exists"],
        "workflow": studio_workflow.snapshot(project, ep),
    }


def hub_view(project):
    meta = _meta(project)
    eps = discover_episodes(project)
    summaries = [episode_summary(project, ep) for ep in eps]
    locks = pipeline_spec.lock_values(project)
    current = next((x["episode"] for x in summaries
                    if x["current_stage"] not in (None, "package")), None)
    if current is None:
        current = (eps[-1] if eps else 1)
    return {
        "ok": True,
        "project": os.path.abspath(project),
        "meta": meta,
        "title": meta.get("name") or os.path.basename(os.path.abspath(project)),
        "locks": locks,
        "blocking_locks": [x["key"] for x in locks
                           if x["required"] and x["status"] != "ok"],
        "episodes": summaries,
        "current_episode": current,
        "counts": {
            "episodes": len(eps),
            "recorded": len([x for x in summaries if "record" in x["done"]]),
            "packaged": len([x for x in summaries if x["has_package"]]),
        },
        "numbers": pipeline_spec.numbers(),
    }


def selftest():
    problems = []
    golden = os.path.join(os.path.dirname(HERE), "tests", "fixtures", "golden")
    if not os.path.isdir(golden):
        print("✗ 找不到金标准夹具：%s" % golden)
        return 1
    view = episode_view(golden, 1)
    if view["stats"]["shots_count"] <= 0:
        problems.append("金标准第 1 集没有解析出镜头")
    if not view["model"]["exists"] or view["model"]["missing_total"]:
        problems.append("金标准第 1 集模型缺失或槽位未填满")
    if view["blocking_locks"]:
        problems.append("金标准夹具锁未定：%s" % view["blocking_locks"])
    if view["current_stage"] != "package":
        problems.append("金标准第 1 集当前阶段应为 package，实际 %s"
                        % view["current_stage"])
    if view["stats"]["is_dialogue_valid"] is False:
        problems.append("金标准第 1 集台词预算未通过")
    hub = hub_view(golden)
    if [x["episode"] for x in hub["episodes"]] != [1, 2, 3]:
        problems.append("金标准集号发现错误：%s"
                        % [x["episode"] for x in hub["episodes"]])
    if problems:
        print("✗ studio_contract 自检失败：")
        for p in problems:
            print("  - " + p)
        return 1
    print("✓ studio_contract 自检通过")
    print("  第 1 集：%d 镜 / %d 字台词 / 当前阶段 %s"
          % (view["stats"]["shots_count"], view["stats"]["dialogue_chars"],
             view["current_stage"]))
    print("  集号：%s" % [x["episode"] for x in hub["episodes"]])
    return 0


def main():
    ap = argparse.ArgumentParser(description="前端读模型装配层")
    ap.add_argument("--project", default=".")
    ap.add_argument("--episode", type=int, default=1)
    ap.add_argument("--hub", action="store_true")
    ap.add_argument("--gates", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return selftest()
    data = hub_view(args.project) if args.hub else episode_view(
        args.project, args.episode, include_gates=args.gates)
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
