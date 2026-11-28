# -*- coding: utf-8 -*-
"""studio_core/shot_planner.py — 镜头分组与段时长确定性规划器。

从原 CLI 装配器 `scripts/build_h3.py` 剥离的纯规划算法，严格引用 `check_h3` /
`check_script` / `video_model` 单一阈值，供 Web 分镜路线与校验共用。
"""

from __future__ import annotations

import math
import re

from studio_core import video_model as video_model_rules
from studio_core.chapter_budget import SPEECH_RATE
from studio_core.limits import (
    IMG_MAX, SEG_MIN_DUR, SEG_MAX_DUR, SEG_SEC_MIN, SEG_SEC_MAX,
    TOTAL_MAX, SPEECH_MAX_RATIO,
)

SHOT_MIN = SEG_SEC_MIN
SHOT_MAX = SEG_SEC_MAX
SPEECH_SHARE_HI = SPEECH_MAX_RATIO

SEG_SOFT_MAX = 6
DUR_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:s|S|秒)")


def timecode(sec):
    ms = int(round(sec * 1000.0))
    return "%02d:%02d.%03d" % (ms // 60000, (ms // 1000) % 60, ms % 1000)


def facts_issues(shots):
    """把每镜的事实位错误汇总成一份清单。"""
    out = []
    for s in shots:
        for msg in s.get("fact_errors") or ():
            out.append("镜 %d：%s" % (s["no"], msg))
    return out


def dialogue_chars(shot):
    return sum(len(re.sub(r"\s", "", t)) for _sp, _tn, t in shot.get("lines") or ())


def _fixed_group_target(rule, total, is_final):
    if not is_final or total >= rule.target_seconds - 1e-9:
        return rule.target_seconds
    if total < rule.min_seconds - 1e-9:
        return None
    return float(
        min(
            rule.target_seconds,
            max(rule.min_seconds, math.floor(total + 0.5)),
        )
    )


def _fit_fixed_groups(groups, rule, notes, allow_short_final=True):
    fitted = []
    for index, group in enumerate(groups, 1):
        if len(group) > rule.shot_max:
            return (
                [],
                None,
                "段 %d 有 %d 镜，超过当前模型每段 %d 镜上限"
                % (index, len(group), rule.shot_max),
            )
        total = sum(float(shot["dur"]) for shot in group)
        target = _fixed_group_target(
            rule, total, allow_short_final and index == len(groups)
        )
        if target is None:
            segment_kind = (
                "尾段" if allow_short_final and index == len(groups) else "当前段"
            )
            return (
                [],
                None,
                "%s内容仅 %.4g 秒，低于平台下限 %g 秒；请调整分段，装配器不会注水补齐"
                % (segment_kind, total, rule.min_seconds),
            )
        durations = video_model_rules.allocate_fixed_durations(
            [float(shot["dur"]) for shot in group], target, SHOT_MIN, SHOT_MAX
        )
        if durations is None:
            return (
                [],
                None,
                "段 %d 的 %d 镜无法在单镜 %g~%g 秒内配平到 %g 秒；请调整镜数或分段"
                % (index, len(group), SHOT_MIN, SHOT_MAX, target),
            )
        new_group = []
        for shot, duration in zip(group, durations):
            copied = dict(shot)
            copied["dur"] = duration
            new_group.append(copied)
        for previous, current in zip(new_group, new_group[1:]):
            if previous["place"] != current["place"]:
                notes.append(
                    "镜 %d 换到「%s」——跨场景包含在同一 %g 秒生成段，镜行必须写明确转场"
                    % (current["no"], current["place"], target)
                )
        fitted.append(new_group)
    return fitted, notes, ""


def _plan_fixed_groups(shots, rule, allow_short_final=True):
    count = len(shots)
    best = [None] * (count + 1)
    best[0] = (0.0, [])
    for start in range(count):
        if best[start] is None:
            continue
        base_cost, path = best[start]
        for end in range(start + 1, min(count, start + rule.shot_max) + 1):
            group = shots[start:end]
            total = sum(float(shot["dur"]) for shot in group)
            target = _fixed_group_target(
                rule, total, allow_short_final and end == count
            )
            if target is None:
                continue
            if (
                video_model_rules.allocate_fixed_durations(
                    [float(shot["dur"]) for shot in group], target, SHOT_MIN, SHOT_MAX
                )
                is None
            ):
                continue
            scene_changes = sum(
                left["place"] != right["place"] for left, right in zip(group, group[1:])
            )
            cost = (
                base_cost
                + 1.0
                + abs(total - target)
                + scene_changes * 0.1
                + (rule.shot_max - len(group)) * 0.001
            )
            if best[end] is None or cost < best[end][0]:
                best[end] = (cost, path + [(start, end)])
    if best[count] is None:
        return (
            [],
            None,
            "无法在每镜 %g~%g 秒、每段最多 %d 镜内规划固定 %g 秒分段；请调整镜头时长或镜数"
            % (SHOT_MIN, SHOT_MAX, rule.shot_max, rule.target_seconds),
        )
    return [shots[start:end] for start, end in best[count][1]], [], ""


def plan_groups(shots, segments=None, video_model=None, allow_short_final=True):
    """把镜头分成生成段。2.0/H3 固定15秒，尾段可短；2.5保持原区间策略。"""
    rule = video_model_rules.segment_rule(video_model)
    notes = []
    if segments:
        groups, i = [], 0
        for n in segments:
            if i + n > len(shots):
                return (
                    [],
                    None,
                    "--segments %s 超出本章 %d 镜" % (",".join(map(str, segments)), len(shots)),
                )
            groups.append(shots[i : i + n])
            i += n
        if i != len(shots):
            return (
                [],
                None,
                "--segments 合计 %d 镜，本章 %d 镜：少 %d 镜（不许留「其余同理」）"
                % (i, len(shots), len(shots) - i),
            )
        if rule.target_seconds is not None:
            return _fit_fixed_groups(groups, rule, notes, allow_short_final)
        return groups, notes, ""

    if rule.target_seconds is not None:
        groups, notes, error = _plan_fixed_groups(shots, rule, allow_short_final)
        if error:
            return [], None, error
        return _fit_fixed_groups(groups, rule, notes, allow_short_final)

    groups, cur, total = [], [], 0.0
    for sh in shots:
        if cur and (sh["place"] != cur[-1]["place"]):
            notes.append("镜 %d 换到「%s」——场景切换按段边界处理" % (sh["no"], sh["place"]))
            groups.append(cur)
            cur, total = [], 0.0
        cand_total = total + sh["dur"]
        cand_gaps_ok = cand_total / (len(cur) + 1) <= SHOT_MAX
        if cur and (
            cand_total > rule.max_seconds
            or len(cur) >= rule.shot_max
            or not cand_gaps_ok
        ):
            groups.append(cur)
            cur, total = [sh], sh["dur"]
        else:
            cur.append(sh)
            total = cand_total
    if cur:
        groups.append(cur)

    def _dur(group):
        return sum(shot["dur"] for shot in group)

    for i in range(1, len(groups)):
        if _dur(groups[i]) < rule.min_seconds:
            prev, cur_g = groups[i - 1], groups[i]
            same_place = prev[0]["place"] == cur_g[0]["place"]
            if (
                same_place
                and _dur(prev) + _dur(cur_g) <= rule.max_seconds
                and len(prev) + len(cur_g) <= rule.shot_max
            ):
                groups[i - 1] = prev + cur_g
                groups.pop(i)
                break
            elif same_place:
                while (
                    len(prev) > 1
                    and _dur(cur_g) < rule.min_seconds
                    and len(cur_g) < rule.shot_max
                ):
                    cand = prev[-1]
                    if cand["place"] != cur_g[0]["place"]:
                        break
                    new_prev = _dur(prev) - cand["dur"]
                    new_cur = _dur(cur_g) + cand["dur"]
                    if new_prev < rule.min_seconds or new_cur > rule.max_seconds:
                        break
                    prev.pop()
                    cur_g.insert(0, cand)
    return groups, notes, ""


def validate_groups(groups, video_model=None):
    """段秒数与切点可行性 → (硬伤, 提醒)。只读校验，不改 groups、不写盘。"""
    rule = video_model_rules.segment_rule(video_model)
    hard, soft = [], []
    for i, g in enumerate(groups, 1):
        total = sum(float(s.get("dur") or 0.0) for s in g if isinstance(s, dict))
        d = total
        chars = sum(dialogue_chars(s) for s in g)
        cap = SPEECH_SHARE_HI * SPEECH_RATE * d
        matches = video_model_rules.duration_matches_rule(
            rule, d, is_final=(i == len(groups))
        )
        if rule.target_seconds is not None:
            if not matches:
                hard.append(
                    "段 %d（镜 %s）合计 %.4g 秒不符合固定 %g 秒目标：%s"
                    % (
                        i,
                        "+".join(str(s["no"]) for s in g),
                        total,
                        rule.target_seconds,
                        "尾段允许 %g~%g 秒" % (rule.min_seconds, rule.target_seconds)
                        if i == len(groups)
                        else "非尾段必须精确等于 %g 秒" % (rule.target_seconds,),
                    )
                )
        elif d < rule.min_seconds - 1e-9:
            hard.append(
                "段 %d（镜 %s）合计 %.4g 秒过短，低于当前模型下限 %g 秒：和上一段并或加长镜头"
                % (i, "+".join(str(s["no"]) for s in g), total, rule.min_seconds)
            )
        elif d > rule.max_seconds + 1e-9:
            soft.append(
                "段 %d（镜 %s）合计 %.4g 秒超过单段上限 %g 秒：分镜可以先保存，编译前须显式拆段并补全受影响段资料"
                % (i, "+".join(str(s["no"]) for s in g), total, rule.max_seconds)
            )
        elif (
            rule.fragment_min_seconds is not None
            and rule.fragment_min_seconds - 1e-9
            <= d
            <= rule.fragment_max_seconds + 1e-9
        ):
            soft.append(
                "段 %d（镜 %s）合计 %.4g 秒偏碎，建议合并到 %g~%g 秒（不拦截；段数越少越好，合并后更好衔接）"
                % (
                    i,
                    "+".join(str(s["no"]) for s in g),
                    total,
                    rule.preferred_min_seconds,
                    rule.preferred_max_seconds,
                )
            )
        if len(g) > 1 and d / len(g) > SHOT_MAX:
            hard.append(
                "段 %d 是 %d 镜 / %.4g 秒，单镜 %.2f 秒 > 单镜上限 %g 秒：多切一镜（镜 %s）"
                % (
                    i,
                    len(g),
                    d,
                    d / len(g),
                    SHOT_MAX,
                    "+".join(str(s["no"]) for s in g),
                )
            )
        if chars > cap and d > 0:
            soft.append(
                "段 %d（镜 %s）台词 %d 字，%.4g 秒的建议台词容量 %.0f 字（按 %g 字/秒、%.0f%% 台词占比估算；实际密度 %.4g 字/秒）：建议调整时长或对白跨镜分配，保持剧本原文；本项仅提醒"
                % (
                    i,
                    "+".join(str(s["no"]) for s in g),
                    chars,
                    d,
                    cap,
                    SPEECH_RATE,
                    SPEECH_SHARE_HI * 100,
                    chars / d,
                )
            )
    return hard, soft
