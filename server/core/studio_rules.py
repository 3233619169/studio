# -*- coding: utf-8 -*-
"""studio_rules.py — 服务端规则门面：加载生成物 + prevent/repair/record。

不重复判据：规则主表只提供元数据；本模块只做三件事：
- `fragments_for(target, signals)`：按 target/trigger 选片段，always 常驻；
- `render_fragment_text`：把 {{shot_total_range}} 等占位符解析成当前项目数值；
- `prevent` / `repair`：把 blocker 过滤与 fix_action 暴露给 API 层。
"""
from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Optional

from studio_core import chapter_budget, check_script, rule_registry

MAX_FRAGMENT_BYTES = 1024


def catalog_sha() -> str:
    return rule_registry.catalog_sha()


def _read_config(project_dir: str) -> Dict[str, Any]:
    import json
    path = os.path.join(project_dir, "studio_config.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def numeric_values(project_dir: str = "") -> Dict[str, Any]:
    cfg = _read_config(project_dir) if project_dir else {}
    delivery = cfg.get("delivery") if isinstance(cfg.get("delivery"), dict) else {}
    target = delivery.get("episode_target_sec") or 90
    max_sec = delivery.get("episode_max_sec") or 180
    rng = check_script.shot_total_range(target)
    return {
        "shot_total_range": "%d–%d 秒" % (round(rng[0]), round(rng[1])),
        "shot_min_for": str(check_script.shot_min_for(target)),
        "speech_rate": str(chapter_budget.SPEECH_RATE),
        "chars_max": str(check_script.CHARS_PER_SECOND_MAX),
        "episode_target_sec": str(target),
        "episode_max_sec": str(max_sec),
    }


def render_fragment_text(text: str, project_dir: str = "") -> str:
    import re
    vals = numeric_values(project_dir)
    out = text or ""
    for key, val in vals.items():
        out = out.replace("{{%s}}" % key, str(val))
    # 带参数形式 {{shot_total_range:12}} / {{shot_min_for:12}} 走函数，不另写数字
    def _arg(m):
        key, sec = m.group(1), m.group(2)
        if key == "shot_total_range":
            r = check_script.shot_total_range(int(sec))
            return "%d–%d 秒" % (round(r[0]), round(r[1]))
        if key == "shot_min_for":
            return str(check_script.shot_min_for(int(sec)))
        return m.group(0)
    return re.sub(r"\{\{(shot_total_range|shot_min_for):([0-9]+)\}\}", _arg, out)


def rules_mode() -> str:
    """灰度开关：off 完全回旧行为；shadow 只统计不注入；on 正常注入。"""
    mode = os.environ.get("STUDIO_RULES_MODE", "on").strip().lower()
    return mode if mode in ("off", "shadow", "on") else "on"


def fragments_for(target: str, signals: Optional[Iterable[str]] = None,
                  project_dir: str = "") -> List[Dict[str, Any]]:
    if rules_mode() != "on":
        return []
    active = set(signals or [])
    rows = [f for f in rule_registry.fragments(target=target)
            if f.get("trigger") == "always" or f.get("trigger") in active]
    rows.sort(key=lambda r: ({"P0": 0, "P1": 1, "P2": 2}.get(r.get("priority"), 3),
                             r.get("id", "")))
    out, total = [], 0
    for f in rows:
        text = render_fragment_text(f.get("text", ""), project_dir).strip()
        n = len(text.encode("utf-8"))
        if total + n > MAX_FRAGMENT_BYTES:
            continue
        total += n
        out.append({**f, "text": text})
    # 纯对白段落不挂非 always 片段：signals 为空且无 combat/group/prop/vo 等
    return out


def prevent(diags: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """只返回 blocker（导出/进分镜的阻断判据），其余给 UI 折叠。"""
    return [d for d in diags if rule_registry.severity_of(d.get("rule_id", "")) == "blocker"]


def repair(diag: Dict[str, Any]) -> str:
    return rule_registry.fix_action_of(diag.get("rule_id", ""))


def record(project_dir: str, chapter: int, stage: str, gate: str,
           job_id: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    from server.core import rule_usage
    return rule_usage.record(project_dir, chapter, stage, gate, job_id=job_id, **kwargs)


def record_prompt(project_dir: str, chapter: int, stage: str, gate: str, target: str,
                  system_prompt: str, signals: Optional[Iterable[str]] = None,
                  job_id: Optional[str] = None) -> Dict[str, Any]:
    """记录一次生成任务实际挂载的片段（只存 id/hash，不存正文）。"""
    frags = fragments_for(target, signals or [], project_dir)
    ids = [f.get("id") for f in frags if f.get("id")]
    return record(project_dir, chapter, stage, gate, job_id=job_id,
                  rule_ids=ids, fragments=ids,
                  signals=list(signals or []), chars=len(system_prompt or ""))
