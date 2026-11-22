#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：纯函数库 + 只读 CLI（--dry-run 不写盘）；判据由 tests/test_reflow_shots.py 覆盖
"""reflow_shots.py — 台词/镜长/分段的确定性重排算子（纯函数，不调模型、不写盘）。

为什么需要它：现有链路对「台词装不进镜头」「段内只有 1 镜」「段长非整数」只报不修，
而让人/模型手改又会撞上耦合约束（镜 ≤6s、段 4~15 整数秒、段内 2~5 镜），
改 A 必破 B。本模块把这件事做成一次可重放的装箱：

1. `reflow_dialogue(shots)`：按「句」为不可分单位重排台词；单镜需要的秒数
   （6 字/秒最快档 + 标点停顿）超过单镜上限时，把这一镜拆成多镜，
   台词按整句分配、不丢字、不改说话人顺序。
2. `Integerize`：把所有镜长归到整数秒，且保证归整后仍装得下该镜台词——
   杜绝 `drama_core` 侧 `int(round(sum(dur)))` 把 12.5 悄悄写成 12 的预算漂移。
3. `pack_segments(shots)`：在镜序列上做 DP 重新切段，切点优先落在场景边界，
   使每段 4~15 秒（整数）且 2~5 镜；单镜段只在 `allow_single=True` 时允许。
4. `reflow(shots)`：1→2→3 一趟跑完，返回 (新 shots, 报告)。幂等：同一输入跑两次结果一致。

口径：
- 镜级「念得完」用最快档 `SPEECH_FAST_RATE = 6.0` 字/秒 + 标点停顿（与
  `studio_server._SPEECH_FAST_RATE` / `_speech_pause_seconds` 同口径，
  由 tests 交叉断言防漂移）；
- 镜长区间取 `check_script.SHOT_SEC_MIN/MAX`；段规则取 `video_model.segment_rule()`。

分层：只 import `check_script` / `video_model`，**不** import `studio_server`（进程入口）。
"""

from __future__ import annotations

import copy
import json
import math
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import check_script
import video_model

# ── 口径常量（唯一实现在本模块；与 studio_server 的镜级判定交叉断言）──────────
SPEECH_FAST_RATE = 6.0   # 字/秒：单镜「最快档念得完」上限，不是整集折算口径
MIN_SHOT_DUR = float(check_script.SHOT_SEC_MIN)   # 1.5
MAX_SHOT_DUR = float(check_script.SHOT_SEC_MAX)   # 6.0


# ── 台词→秒数 ───────────────────────────────────────────────────────────────
_PAUSE = {
    "，": 0.2, ",": 0.2, "、": 0.2,
    "；": 0.2, ";": 0.2, "：": 0.2, ":": 0.2,
    "。": 0.4, "．": 0.4, ".": 0.4,
    "？": 0.4, "?": 0.4, "！": 0.4, "!": 0.4,
}
_ELLIPSIS = 0.8


def pause_seconds(text: str) -> float:
    """一句台词的标点停顿秒数（省略号只算一次；与 studio_server 同表）。"""
    if not isinstance(text, str):
        return 0.0
    total = 0.0
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "…":
            while i < n and text[i] == "…":
                i += 1
            total += _ELLIPSIS
            continue
        if ch == ".":
            j = i
            while j < n and text[j] == ".":
                j += 1
            total += _ELLIPSIS if j - i >= 2 else _PAUSE["."]
            i = j
            continue
        total += _PAUSE.get(ch, 0.0)
        i += 1
    return round(total, 3)


def line_text(line: Any) -> str:
    if isinstance(line, dict):
        return str(line.get("text") or "")
    if isinstance(line, (tuple, list)) and len(line) >= 3:
        return str(line[2] or "")
    return str(line or "")


def line_speaker(line: Any) -> str:
    if isinstance(line, dict):
        return str(line.get("speaker") or "")
    if isinstance(line, (tuple, list)) and line:
        return str(line[0] or "")
    return ""


def speech_metrics(lines: Sequence[Any], rate: float = SPEECH_FAST_RATE) -> Tuple[int, float]:
    """→ (字数, 按 rate 念完所需秒数)；所需秒数向上取整到 0.5。"""
    chars = sum(len(line_text(l)) for l in lines)
    if chars <= 0:
        return 0, 0.0
    pause = sum(pause_seconds(line_text(l)) for l in lines)
    raw = chars / float(rate) + pause
    return chars, math.ceil(round(raw * 2, 9)) / 2.0


# ── 单句切分（只在「一句自己就超过单镜上限」时使用）─────────────────────────
_BREAKS = "。！？；…，、,:;!?."


def split_text(text: str, max_seconds: float = MAX_SHOT_DUR,
               rate: float = SPEECH_FAST_RATE) -> List[str]:
    """把一句台词按标点切成若干段，使每段在 rate 下念 ≤ max_seconds。

    无标点的超长句按 `max_seconds × rate` 的字符预算硬切（宁可断句也不丢字）。
    """
    text = str(text or "")
    if not text or speech_metrics([{"text": text}], rate)[1] <= max_seconds:
        return [text] if text else []
    pieces, buf = [], ""
    for ch in text:
        buf += ch
        if ch in _BREAKS:
            pieces.append(buf)
            buf = ""
    if buf:
        pieces.append(buf)

    out, cur = [], ""
    budget = max(1, int(math.floor(max_seconds * rate)))
    for piece in pieces:
        cand = cur + piece
        if cur and speech_metrics([{"text": cand}], rate)[1] > max_seconds:
            out.append(cur)
            cur = piece
        else:
            cur = cand
        while len(cur) > budget:
            out.append(cur[:budget])
            cur = cur[budget:]
    if cur:
        out.append(cur)
    return [p for p in out if p]


def _group_lines(lines: Sequence[Any], max_seconds: float,
                 rate: float = SPEECH_FAST_RATE) -> List[List[Any]]:
    """台词行 → 若干组，每组在 rate 下 ≤ max_seconds；整句不跨组（除非单句本身超限）。"""
    groups: List[List[Any]] = []
    cur: List[Any] = []
    for line in lines:
        chunks = [line]
        if speech_metrics([line], rate)[1] > max_seconds:
            chunks = []
            for piece in split_text(line_text(line), max_seconds, rate):
                clone = copy.deepcopy(line)
                if isinstance(clone, dict):
                    clone["text"] = piece
                elif isinstance(clone, (tuple, list)) and len(clone) >= 3:
                    clone = list(clone[:2]) + [piece] + list(clone[3:])
                chunks.append(clone)
        for chunk in chunks:
            if cur and speech_metrics(cur + [chunk], rate)[1] > max_seconds:
                groups.append(cur)
                cur = [chunk]
            else:
                cur.append(chunk)
    if cur:
        groups.append(cur)
    return groups


def fit_duration(lines: Sequence[Any], fallback: float,
                 rate: float = SPEECH_FAST_RATE) -> int:
    """一镜台词的整数镜长：**只增不减**——先保住作者写的节奏，再保证装得下。

    `fallback` 是作者/上一轮给的镜长（可能是 4.5 秒这类非整数）：向上取整到整数秒，
    再与「台词需要的整数秒」取大；夹在 [MIN, MAX]。台词短不代表这一镜该变短——
    镜长还承载动作与呼吸，压短会毁节奏（这也是旧实现手改时最常被骂的地方）。
    """
    need = speech_metrics(lines, rate)[1]
    lo_int = int(math.ceil(MIN_SHOT_DUR - 1e-9))          # 1.5 → 2
    base = int(math.ceil(float(fallback or 0) - 1e-9))
    dur = max(lo_int, base, int(math.ceil(need - 1e-9)) if need > 0 else lo_int)
    return min(int(math.floor(MAX_SHOT_DUR)), dur)


# ── 1. 台词重排 ────────────────────────────────────────────────────────────
def reflow_dialogue(shots: Sequence[dict], rate: float = SPEECH_FAST_RATE) -> Tuple[List[dict], List[dict]]:
    """超载镜拆成多镜；未超载但镜长不够的，把镜长抬到「装得下」的整数秒。

    返回 (新镜头序列, 拆镜报告)。台词按整句分配：不丢字、不改说话人顺序。
    """
    out: List[dict] = []
    report: List[dict] = []
    for shot in shots or []:
        if not isinstance(shot, dict):
            continue
        lines = list(shot.get("lines") or [])
        need = speech_metrics(lines, rate)[1]
        groups = _group_lines(lines, MAX_SHOT_DUR, rate) if lines else [[]]
        if need > MAX_SHOT_DUR and len(groups) > 1:
            report.append({"no": shot.get("no"), "chars": len("".join(line_text(l) for l in lines)),
                           "need": need, "into": len(groups)})
        for idx, group in enumerate(groups):
            piece = copy.deepcopy(shot)
            piece["lines"] = copy.deepcopy(group)
            piece["dur"] = fit_duration(group, float(shot.get("dur") or 0), rate)
            if idx == 0:
                piece["_orig_dur"] = float(shot.get("dur") or 0)
            if idx > 0:
                piece["no"] = None            # 由 renumber 统一重排
                piece["_split_from"] = shot.get("no")
                piece["action"] = str(shot.get("action") or "") + "（同动作续拍）"
                piece["end_frame"] = ""
            out.append(piece)
    for i, shot in enumerate(out, 1):
        shot["no"] = i
    return out, report


# ── 2. 段重装箱（DP）────────────────────────────────────────────────────────
def _seg_cost(duration: float, at_scene_cut: bool, prefer: Tuple[float, float]) -> float:
    lo, hi = prefer
    cost = 2.0 * max(0.0, lo - duration) ** 2 + 2.0 * max(0.0, duration - hi) ** 2
    cost += 0.05 * max(0.0, hi - duration)          # 同等可行时优先吃满段
    if at_scene_cut:
        cost -= 2.0                                  # 切点落在场景边界更自然
    return cost


def pack_segments(shots: Sequence[dict], rule: Optional[video_model.SegmentRule] = None,
                  prefer: Tuple[float, float] = (12.0, 15.0),
                  allow_single: bool = False) -> Tuple[List[dict], List[dict]]:
    """DP 重切段：每段 min~max 秒（整数）且 shot_min~shot_max 镜，切点优先场景边界。

    返回 (重排后的 shots, 段报告)。不可行时报 ValueError（不静默降级）。
    """
    items = [copy.deepcopy(s) for s in (shots or []) if isinstance(s, dict)]
    if not items:
        return [], []
    rule = rule or video_model.segment_rule(None)
    durs = [int(s["dur"]) for s in items]
    n = len(items)
    inf = float("inf")
    dp: List[float] = [inf] * (n + 1)
    back: List[Optional[int]] = [None] * (n + 1)
    dp[0] = 0.0
    for i in range(1, n + 1):
        for k in range(int(rule.shot_min), int(rule.shot_max) + 1):
            j = i - k
            if j < 0:
                continue
            if k == 1 and not allow_single:
                continue
            dur = float(sum(durs[j:i]))
            if not (rule.min_seconds <= dur <= rule.max_seconds):
                continue
            cut = j > 0 and str(items[j].get("scene") or "") != str(items[j - 1].get("scene") or "")
            cand = dp[j] + _seg_cost(dur, bool(cut), prefer)
            if cand < dp[i]:
                dp[i], back[i] = cand, j
    if dp[n] == inf:
        raise ValueError(
            "无可行分段：%d 镜 / 共 %d 秒，段规则 %g~%g 秒、%d~%d 镜；"
            "先增删镜头或改片段时长" % (n, sum(durs), rule.min_seconds, rule.max_seconds,
                                    rule.shot_min, rule.shot_max))
    cuts, at = [], n
    while at > 0:
        j = back[at]
        cuts.append((j, at))
        at = j
    cuts.reverse()
    out: List[dict] = []
    report: List[dict] = []
    for si, (a, b) in enumerate(cuts, 1):
        seg = items[a:b]
        total = int(sum(int(s["dur"]) for s in seg))
        report.append({"seg": si, "shots": len(seg), "seconds": total,
                       "first_no": seg[0].get("no"), "last_no": seg[-1].get("no")})
        for s in seg:
            s["seg"] = si
            out.append(s)
    for i, s in enumerate(out, 1):
        s["no"] = i
    return out, report


# ── 3. 全局体检 ─────────────────────────────────────────────────────────────
def audit(shots: Sequence[dict], rule: Optional[video_model.SegmentRule] = None) -> Dict[str, Any]:
    """超载镜数 / 非整数镜长 / 非法段（秒数或镜数越界、单镜段）统计。"""
    rule = rule or video_model.segment_rule(None)
    over, non_int = [], []
    for s in shots or []:
        dur = float(s.get("dur") or 0)
        if abs(dur - round(dur)) > 1e-9:
            non_int.append({"no": s.get("no"), "dur": dur})
        need = speech_metrics(s.get("lines") or [])[1]
        if need > dur + 1e-9:
            over.append({"no": s.get("no"), "need": need, "dur": dur})
    segs = group_segments(shots)
    bad = []
    for si, seg in enumerate(segs, 1):
        total = float(sum(float(s.get("dur") or 0) for s in seg))
        if not (rule.min_seconds <= total <= rule.max_seconds) or not (rule.shot_min <= len(seg) <= rule.shot_max):
            bad.append({"seg": si, "shots": len(seg), "seconds": total})
    return {"overflow": over, "non_integer": non_int, "bad_segments": bad,
            "total_seconds": float(sum(float(s.get("dur") or 0) for s in shots or []))}


def group_segments(shots: Sequence[dict]) -> List[List[dict]]:
    """按 seg 字段分组（缺 seg 视为同一段）；顺序按首次出现。"""
    order: List[Any] = []
    groups: Dict[Any, List[dict]] = {}
    for s in shots or []:
        key = s.get("seg")
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(s)
    return [groups[k] for k in order]


# ── 4. 一趟跑完 ─────────────────────────────────────────────────────────────
def reflow(shots: Sequence[dict], rule: Optional[video_model.SegmentRule] = None,
           allow_single: bool = False) -> Tuple[List[dict], Dict[str, Any]]:
    """台词重排 → 归整整秒 → 段重装箱，返回 (新 shots, 前后对照报告)。"""
    before = audit(shots, rule)
    staged, splits = reflow_dialogue(shots)
    for s in staged:
        s["dur"] = int(round(float(s.get("dur") or 0)))
    packed, segs = pack_segments(staged, rule, allow_single=allow_single)
    dur_changes = []
    for s in packed:
        orig = s.pop("_orig_dur", None)
        if orig is not None and abs(float(orig) - float(s.get("dur") or 0)) > 1e-9:
            dur_changes.append({"no": s.get("no"), "from": float(orig),
                                "to": float(s.get("dur") or 0)})
    after = audit(packed, rule)
    report = {"splits": splits, "segments": segs, "duration_changes": dur_changes,
              "before": before, "after": after,
              "delta_seconds": after["total_seconds"] - before["total_seconds"],
              "shots_before": len(list(shots or [])), "shots_after": len(packed)}
    return packed, report


def from_collect_shots(collect: Sequence[dict]) -> List[dict]:
    """build_h3.collect_shots() 的元组台词 → 本模块的 dict 结构。"""
    out = []
    for s in collect or []:
        facts = s.get("facts") or {}
        out.append({
            "no": s.get("no"),
            "dur": float(s.get("dur") or 0),
            "scene": s.get("scene_head") or s.get("place") or "",
            "action": s.get("action") or "",
            "size": facts.get("size"), "angle": facts.get("angle"), "move": facts.get("move"),
            "lines": [{"speaker": sp, "mark": mk, "text": tx}
                      for sp, mk, tx in (s.get("lines") or [])],
        })
    return out


# ── CLI（只读）──────────────────────────────────────────────────────────────
def _print_table(report: Dict[str, Any]) -> None:
    print("拆镜：%d 处" % len(report["splits"]))
    for item in report["splits"]:
        print("  镜 %s 台词 %d 字需 %.1fs → 拆成 %d 镜" % (item["no"], item["chars"], item["need"], item["into"]))
    print("分段：")
    for seg in report["segments"]:
        print("  段%-2d %d 镜 %d 秒（镜 %s~%s）" % (seg["seg"], seg["shots"], seg["seconds"],
                                              seg["first_no"], seg["last_no"]))
    changes = report.get("duration_changes") or []
    if changes:
        print("镜长归整：%d 处" % len(changes))
        for c in changes:
            print("  镜 %s：%gs → %gs" % (c["no"], c["from"], c["to"]))
    for tag, label in (("before", "改前"), ("after", "改后")):
        a = report[tag]
        print("%s：超载 %d ｜ 非整数镜长 %d ｜ 非法段 %d ｜ 总时长 %.1fs"
              % (label, len(a["overflow"]), len(a["non_integer"]), len(a["bad_segments"]), a["total_seconds"]))
    print("镜头数：%d → %d ｜ 总时长变化 %+.1fs"
          % (report["shots_before"], report["shots_after"], report["delta_seconds"]))


def main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="台词/镜长/分段的确定性重排（只读预览，不写盘）")
    parser.add_argument("--project", required=True, help="项目目录（含 ledger.json）")
    parser.add_argument("--episode", type=int, required=True, help="集号")
    parser.add_argument("--json", action="store_true", help="输出结构化报告")
    parser.add_argument("--allow-single", action="store_true", help="允许单镜段")
    args = parser.parse_args(argv)

    import build_h3
    shots, _place, err = build_h3.collect_shots(args.project, args.episode)
    if err:
        print(err)
        return 2
    staged = from_collect_shots(shots)
    packed, report = reflow(staged, allow_single=args.allow_single)
    if args.json:
        print(json.dumps({"report": report, "shots": packed}, ensure_ascii=False, indent=2))
    else:
        _print_table(report)
        print("\n（只读预览：未写入任何文件；确认后再决定是否回写剧本）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
