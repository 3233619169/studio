# -*- coding: utf-8 -*-
"""signals.py — 七个确定性信号（不调 LLM，判不准默认不挂）。

| 信号 | 判定 |
|---|---|
| combat | combat_router 命中战斗领域/动作动词 |
| group | 段内有名主体 ≥3 |
| prop_chain | 同一道具名/图号出现在 ≥2 镜或换手 |
| vo | 剧本含（画外音）/（心声） |
| dialogue_heavy | 台词行达到阈值 |
| emotion | 情绪词命中或特写占比超阈值 |
| dialogue_flags | check_dialogue 命中 A/B/C/D |

输出是 {signal: {"hit": bool, "evidence": str}}，只用于选片段，不参与门禁。
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, List, Optional

from studio_core import check_dialogue, combat_router

SIGNALS = ("combat", "group", "prop_chain", "vo", "dialogue_heavy", "emotion", "dialogue_flags")
DIALOGUE_RE = re.compile(r"(?m)^\s*(?:[\u4e00-\u9fffA-Za-z0-9_（）()]{1,20})[：:]\s*")
VO_RE = re.compile(r"（\s*(?:画外音|心声|内心)\s*）|\(\s*(?:VO|voiceover)\s*\)", re.I)
EMOTION_RE = re.compile(r"(" + "|".join([
    "愤怒", "悲愤", "委屈", "震惊", "愣住", "愕然", "心虚", "恐惧", "绝望",
    "狂喜", "心痛", "咬牙", "泪", "颤", "沉默", "冷笑", "苦笑", "脸色一沉",
]) + r")")
COMBAT_VERBS = ("劈", "斩", "刺", "拳", "踢", "撞", "挥剑", "出剑", "擒", "摔",
                "格挡", "闪避", "爆发", "轰", "炸")
PROP_RE = re.compile(r"\b(?:PRP|PROP)-\d{1,3}(?:-S\d+)?\b")
CODE_RE = re.compile(r"\b(?:CHR|SCN|PRP|GRP|PROP)-\d{1,3}(?:-S\d+)?\b")


def _out(hit: bool, evidence: str = "") -> Dict[str, Any]:
    return {"hit": bool(hit), "evidence": evidence}


def _script_text(project_dir: str, chapter: int) -> str:
    cands = [os.path.join(project_dir, "scripts", "ch-%03d.md" % int(chapter)),
             os.path.join(project_dir, "scripts", "ch-%d.md" % int(chapter))]
    for p in cands:
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    return f.read()
            except OSError:
                pass
    return ""


def detect_text(text: str) -> Dict[str, Dict[str, Any]]:
    text = text or ""
    out: Dict[str, Dict[str, Any]] = {}
    # combat
    try:
        domain = combat_router.detect_domain(text)
    except Exception:
        domain = "general"
    verbs = [v for v in COMBAT_VERBS if v in text]
    out["combat"] = _out(domain != "general" or len(verbs) >= 2,
                         "domain=%s; verbs=%s" % (domain, ",".join(verbs[:4])))
    # group：按段统计图号，段内 ≥3 个不同主体
    group_hit, group_ev = False, ""
    for seg in re.split(r"(?m)^#{0,2}\s*段\s+", text)[1:]:
        codes = set(CODE_RE.findall(seg.split("\n", 1)[0] + "\n" + seg[:400]))
        chr_codes = {c for c in codes if c.upper().startswith("CHR-")}
        if len(chr_codes) >= 3:
            group_hit, group_ev = True, "段内主体 %s" % ",".join(sorted(chr_codes))
            break
    out["group"] = _out(group_hit, group_ev)
    # prop_chain：同一道具图号在至少两镜出现，或同段多次
    props = PROP_RE.findall(text)
    counts = {p: props.count(p) for p in set(props)}
    chain = [p for p, n in counts.items() if n >= 2]
    out["prop_chain"] = _out(bool(chain), ",".join(sorted(chain)))
    # vo
    m = VO_RE.search(text)
    out["vo"] = _out(bool(m), (m.group(0) if m else ""))
    # dialogue_heavy
    n_lines = len(DIALOGUE_RE.findall(text))
    out["dialogue_heavy"] = _out(n_lines >= 8, "台词行 %d" % n_lines)
    # emotion
    emo = EMOTION_RE.findall(text)
    closeups = len(re.findall(r"特写|close[- ]?up", text, re.I))
    out["emotion"] = _out(bool(emo) or closeups >= 3,
                          "情绪词 %s；特写 %d" % (",".join(sorted(set(emo))[:5]), closeups))
    # dialogue_flags（A/B/C/D）交给 check_dialogue，判不准不挂
    out["dialogue_flags"] = _out(False, "")
    return out


def detect(project_dir: str, chapter: int, text: Optional[str] = None,
           segments: Optional[Iterable[Dict[str, Any]]] = None) -> Dict[str, Dict[str, Any]]:
    text = text if text is not None else _script_text(project_dir, chapter)
    out = detect_text(text)
    if segments:
        max_subjects = max((len(s.get("subjects") or []) for s in segments), default=0)
        if max_subjects >= 3:
            out["group"] = _out(True, "分镜卡段内主体 %d" % max_subjects)
        prop_codes = set()
        for seg in segments:
            for shot in seg.get("shots") or []:
                prop_codes |= set(PROP_RE.findall(str(shot)))
        if prop_codes:
            out["prop_chain"] = _out(True, ",".join(sorted(prop_codes)))
    if project_dir and chapter:
        try:
            path = os.path.join(project_dir, "scripts", "ch-%03d.md" % int(chapter))
            episodes, address, _unreg, _miss, _unparse = check_dialogue.scan_files([path])
            codes = {"A": 0, "B": 0, "C": 0, "D": len(address)}
            for e in episodes:
                for w in e.get("warns") or []:
                    codes[w["code"]] = codes.get(w["code"], 0) + 1
            total = sum(codes.values())
            out["dialogue_flags"] = _out(total > 0, "A/B/C/D=%s" % codes)
        except Exception:
            pass
    return out


def active(signals: Dict[str, Dict[str, Any]]) -> List[str]:
    return [k for k in SIGNALS if (signals.get(k) or {}).get("hit")]
