#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_continuity.py — 分镜衔接：轴线连续性 + 镜间接续（纯标准库）

为什么不用 `blocking.analyze_blocking()`：那个函数只把中文动作串转成一句站位描述，
左右按角色列表顺序硬塞、关系/距离是写死的默认值，没有 axis/working_side 结构，
也不读镜头契约的 `facing` 枚举——拿它判越轴会把「假设」当「证据」。这里直接从
`model/ep-NNN.json` 的 `facing` 判，词表与 `shot_contract.FACING_EN` 同源。

判据一 · 轴线（continuity_breaks，只在同一场、相邻镜、不同主体之间比）：
  · 站位族：left_third / right_third 同侧 → 两人左右顺序被翻到同一侧（越轴）
  · 朝向族：profile_left / profile_right 同向 → 两人视线不交汇（越轴）

判据二 · 接续（transition_breaks，只在同一场、相邻镜、同一主体之间比）：
  · 上一镜 `stop` 与下一镜 `start` 在同一物理槽位上出现互斥静态度量：
    手部占用 empty↔occupied、武器状态 sheathed↔drawn、身姿 down↔up
  · 只认静态词（still/locked/empty/sheathed/on his knees…），动作动词
    （grabs/clamps/rises/draws）不算状态——start 可以合法地改变状态
  · 不判语义/情绪/意图/修辞/距离接触/视线方向（后者归判据一）
  · 时间跳跃/闪回/跳切标记、状态迁移动词、跨场景 → 不报

判据三 · 武器状态链（weapon_state_chain，同一场、同一主体、同一把剑跨镜累计）：
  · 挥/劈/刺/持剑/剑仍在手 → drawn；拔/出鞘需要前置 sheathed；
    收/入鞘需要前置 drawn。前置不成立才报 `shot.weapon_chain_break`
  · 只认明确动作词（白名单见 `_CHAIN_EVENT_RE`），不做自由文本推断
  · 跨场景、时间跳转（later/flashback/jump cut）→ 状态链重置，不报
  · 无法判断主体/道具/前置状态 → 不报（宁可漏，不可噪）

必不报（宁可漏，不可噪）：
  · 跨场景（`place` 不同或取不到）
  · 镜本身没有朝向信息：facing 空、center/back/over_shoulder、或景别属 NO_FACE_SIZES
  · 轴线判据同一主体（运动镜/跟随镜，人物自己走过去）
  · 接续判据不同主体（无法确定性归属「his/her」给谁）
  · 非相邻（中间插了别的镜，插入镜视为重开轴/重开状态链）

为什么都只出 WARN：真实创作里中性镜、运动镜、跨场景切、故意越轴、时间省略都合法，
一刀切 FAIL 会拦掉正常产出。要确认是有意的，用台账 `overrides` 登记理由（既有豁免机制）。

用法：
    python check_continuity.py --project projects/12 --episode 1
    python check_continuity.py --project projects/12 --episode 1 --json
    python check_continuity.py --self-test
"""

import argparse
import json
import os
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# 与 shot_contract.FACING_EN 同一组枚举；改枚举要两边一起改。
POS_SIDE = {"left_third": "left", "right_third": "right"}
DIR_SIDE = {"profile_left": "left", "profile_right": "right"}
# 宽景/空镜是插入镜与建立镜，不承担轴线判断；与 shot_contract.NO_FACE_SIZES 同源。
NO_FACE_SIZES = ("大远景", "远景", "大全景", "全景", "空镜")

CODE = "shot.continuity_break"
HINT = ("只报 WARN：中性镜/运动镜/跨场景切/故意越轴都合法；"
        "确认是有意的就在台账 overrides 登记理由")

TRANS_CODE = "shot.transition_break"
TRANS_HINT = ("只报 WARN：时间跳跃/闪回/跳切/角色主动改变状态都是合法切换；"
              "确认是有意的就在台账 overrides 登记理由")

CHAIN_CODE = "shot.weapon_chain_break"
CHAIN_HINT = ("只报 WARN：拔/收鞘必须是明确动作词，跨场景/时间跳跃/跳切都会重置状态链；"
              "确认是有意的就在台账 overrides 登记理由")

# 武器状态链：只认明确动作词，按文本出现顺序消费事件。
# 剑/刀同一把道具按 (主体, sword) 归并；不做自由文本推断。
_SWORD = r"(?:long\s+)?(?:sword|blade)"
_CHAIN_EVENT_RE = re.compile(
    r"(?P<unsheathe>"
    r"\bunsheathe(?:s|d)?\b"
    r"|\bdraw(?:s|ing)?\s+(?:his|her|the)\s+{S}\b"
    r"|\bdrew\s+(?:his|her|the)\s+{S}\b"
    r"|\bpull(?:s|ed|ing)?\s+(?:out|free)\s+(?:his|her|the)\s+{S}\b"
    r"|拔剑|拔刀|出鞘)"
    r"|(?P<sheathe>"
    r"\bsheathe(?:s|d|ing)?\s+(?:his|her|the)\s+{S}\b"
    r"|\bstow(?:s|ed)?\s+(?:his|her|the)\s+{S}\b"
    r"|\bput(?:s)?\s+(?:his|her|the)\s+{S}\s+away\b"
    r"|\bblades?\s+(?:drop|drops|slide|slides|fall|falls)\s+(?:back\s+)?into\s+"
    r"(?:their|its|the)?\s*(?:sheaths?|scabbards?)\b"
    r"|\b{S}\s+(?:is|was|lies|rests)\s+(?:back\s+)?(?:in|inside)\s+"
    r"(?:its|his|her)\s+(?:scabbard|sheath)\b"
    r"|收剑|入鞘|归鞘)"
    r"|(?P<drawn>"
    r"\b{S}\s+(?:still\s+)?in\s+(?:his|her)\s+hand\b"
    r"|\bstill\s+holding\s+(?:the|his|her)\s+{S}\b"
    r"|\bhold(?:s|ing)?\s+(?:the|his|her)\s+{S}\b"
    r"|(?:sword|blade)\s+in\s+hand\b"
    r"|\bgrip\s+locked\s+on\s+the\s+(?:blade|hilt|sword)\b"
    r"|\bswing(?:s|ing)?\s+(?:the|his|her)\s+{S}\b"
    r"|\bslash(?:es)?\s+(?:the|his|her)\s+{S}\b"
    r"|持剑|握剑|攥紧剑柄|握紧剑柄|剑仍在手|剑在手|长剑在手"
    r"|挥剑|挥舞|长剑横扫|劈下|劈斩|劈在|剑劈|刺出|直刺|剑刺)"
    .format(S=_SWORD),
    re.IGNORECASE)
_CHAIN_STATE_CN = {"drawn": "持在手中", "sheathed": "已入鞘"}

# 接续判据只认「静态度量」——动作动词留给创作，不算冲突值。
_STATE_PATTERNS = {
    "hands": {
        "empty": (r"\bempty-handed\b", r"\bhands?\s+(?:hang|hangs|are)\s+empty\b",
                  r"\bhands?\s+hang\b"),
        "occupied": (r"\bgrip\s+(?:still|locked|firm)\b", r"\bfist\s+still\b",
                     r"\b(?:still|firmly)\s+(?:gripping|holding|clutching|grasping)\b",
                     r"\bstill\s+holds?\b", r"\bhands?\s+still\s+on\b"),
    },
    "weapon": {
        "sheathed": (r"\bsheathed\b", r"\bin\s+(?:its|his|her)\s+(?:scabbard|sheath)\b",
                     r"\b(?:sword|blade)\s+(?:at|on)\s+his\s+waist\b",
                     r"\bsword\s+slung\b", r"\bstowed\b"),
        "drawn": (r"\b(?:sword|blade)\s+still\s+in\s+(?:his|her)\s+hand\b",
                  r"\bstill\s+holding\s+the\s+(?:sword|blade)\b",
                  r"\bgrip\s+locked\s+on\s+the\s+(?:blade|hilt|sword)\b",
                  r"\b(?:sword|blade)\s+in\s+hand\b"),
    },
    "posture": {
        "down": (r"\b(?:on|onto)\s+(?:his|her|their)\s+knees\b", r"\bkneeling\b",
                 r"\blies?\s+(?:on|in)\b", r"\bsprawled\b", r"\bprone\b",
                 r"\b(?:collapses?|collapsed)\b"),
        "up": (r"\bstill\s+standing\b", r"\bon\s+(?:his|her|their)\s+feet\b",
               r"\bupright\b", r"\b(?:he|she|they)\s+(?:still\s+)?stands?\b"),
    },
}

# 合法切换标记：出现就不判（识别不了的一律不硬报）。
_TRANSITION_MARKERS = re.compile(
    r"\b(?:later|afterwards?|after\s+(?:a|an|several|two|three|many|some)\s+"
    r"(?:hours?|days?|minutes?|moments?|years?)|next\s+(?:morning|day|night)|"
    r"meanwhile|elsewhere|flashback|jump\s*cut|cut\s+to|in\s+the\s+past)\b",
    re.IGNORECASE)
# 状态迁移动词：start 主动改变状态，不是「与 stop 矛盾」。
_SLOT_CHANGE = {
    "posture": re.compile(
        r"\b(?:rises?|rose|gets?\s+up|got\s+up|stands?\s+up|stood\s+up|"
        r"lifts?\s+(?:himself|herself|themselves)|"
        r"pushes?\s+(?:himself|herself)\s+up|straightens?)\b", re.IGNORECASE),
    "weapon": re.compile(
        r"\b(?:draws?|drew|unsheathes?|sheathes?|"
        r"pulls?\s+(?:out|free)\s+the\s+(?:sword|blade))\b", re.IGNORECASE),
}
_SLOT_CN = {"hands": "手部占用", "weapon": "武器状态", "posture": "身姿"}
_VAL_CN = {"empty": "空手", "occupied": "手被占用", "sheathed": "已入鞘",
           "drawn": "持在手中", "down": "倒地/跪地", "up": "站立"}


def _layout(model):
    """→ [{no, subject, facing, place, size}]，按镜号排序。

    场景/景别只存在于 `_context.segments[].shots[]`；取不到 place 的镜不参与判断
    （无法证明「同一场」，宁可漏报）。
    """
    shots = model.get("shots") or {}
    ctx = {}
    for seg in (model.get("_context") or {}).get("segments") or []:
        for s in seg.get("shots") or []:
            if isinstance(s, dict) and s.get("no") is not None:
                ctx[str(s.get("no"))] = s
    rows = []
    for key, shot in shots.items():
        try:
            no = int(key)
        except (TypeError, ValueError):
            continue
        shot = shot or {}
        info = ctx.get(str(no)) or {}
        rows.append({
            "no": no,
            "subject": str(shot.get("subject") or "").strip(),
            "facing": str(shot.get("facing") or "").strip(),
            "place": str(info.get("place") or "").strip(),
            "size": str(info.get("size") or "").strip(),
            "start": str(shot.get("start") or "").strip(),
            "stop": str(shot.get("stop") or "").strip(),
            "intent": str(shot.get("intent") or "").strip(),
        })
    rows.sort(key=lambda r: r["no"])
    return rows


def _axis(row):
    """→ (族, 侧/向) 或 None。None = 这镜没有可判的朝向信息。"""
    if not row["subject"]:
        return None
    if row["size"] in NO_FACE_SIZES:
        return None
    if row["facing"] in POS_SIDE:
        return ("pos", POS_SIDE[row["facing"]])
    if row["facing"] in DIR_SIDE:
        return ("dir", DIR_SIDE[row["facing"]])
    return None


def continuity_breaks(model):
    """→ [{shot, prev_shot, code, message, hint}]；只报同场相邻、不同主体的同侧/同向。"""
    rows = _layout(model or {})
    out = []
    prev = None
    for row in rows:
        cur = _axis(row)
        if prev is not None:
            p, prow = prev
            if (cur and p and prow["no"] + 1 == row["no"]
                    and prow["place"] and prow["place"] == row["place"]
                    and prow["subject"] != row["subject"]
                    and p[0] == cur[0] and p[1] == cur[1]):
                side = "左" if cur[1] == "left" else "右"
                if cur[0] == "pos":
                    what = "站位都在画面%s（%s/%s）" % (side, prow["facing"], row["facing"])
                else:
                    what = "两人都朝画面%s（%s/%s）" % (side, prow["facing"], row["facing"])
                out.append({
                    "shot": row["no"],
                    "prev_shot": prow["no"],
                    "code": CODE,
                    "message": ("镜 %d 与镜 %d 同场相邻（%s→%s），%s："
                                "疑似 180° 越轴，两人左右/视线关系对不上"
                                % (row["no"], prow["no"], prow["subject"], row["subject"], what)),
                    "hint": HINT,
                })
        prev = (cur, row)
    return out


def _states(text):
    """→ {(槽位, 值)}；只匹配静态词，动作动词不产生状态。"""
    found = set()
    for slot, values in _STATE_PATTERNS.items():
        for val, pats in values.items():
            if any(re.search(p, text, re.IGNORECASE) for p in pats):
                found.add((slot, val))
    return found


def transition_breaks(model):
    """→ [{shot, prev_shot, code, message, hint}]；stop 与下一镜 start 的明确状态冲突。

    只比同一主体：`stop`/`start` 用 his/her 描述本镜主体，换主体无法确定性归属。
    """
    rows = _layout(model or {})
    out = []
    prev = None
    for row in rows:
        if prev is not None:
            stop, start = prev.get("stop") or "", row.get("start") or ""
            if (prev["no"] + 1 == row["no"]
                    and prev["place"] and prev["place"] == row["place"]
                    and prev["subject"] and prev["subject"] == row["subject"]
                    and stop and start):
                blob = " ".join((stop, start, row.get("intent") or ""))
                if not _TRANSITION_MARKERS.search(blob):
                    a = _states(stop)
                    b = _states(start)
                    for slot in ("hands", "weapon", "posture"):
                        va = {v for s, v in a if s == slot}
                        vb = {v for s, v in b if s == slot}
                        # 两端都得取到、且没有交集，才算互斥
                        if not va or not vb or (va & vb):
                            continue
                        chg = _SLOT_CHANGE.get(slot)
                        if chg and chg.search(start):
                            continue
                        out.append({
                            "shot": row["no"],
                            "prev_shot": prev["no"],
                            "code": TRANS_CODE,
                            "message": (
                                "镜 %d→%d（%s）：上一镜 stop 是「%s」，下一镜 start 是「%s」，"
                                "%s槽位 %s↔%s 明确互斥"
                                % (prev["no"], row["no"], prev["subject"], stop, start,
                                   _SLOT_CN[slot],
                                   "/".join(sorted(_VAL_CN[v] for v in va)),
                                   "/".join(sorted(_VAL_CN[v] for v in vb)))
                            ),
                            "hint": TRANS_HINT,
                        })
        prev = row
    return out


def _weapon_rows(model):
    """→ [{no, subject, place, text}]，按镜号排序。

    text 只取镜头契约里的明确描述位（start/change/stop/intent + combat 三栏），
    不读 `_context.action_raw`：那是剧本原文，不是模型对画面的最终承诺。
    """
    shots = (model or {}).get("shots") or {}
    ctx = {}
    for seg in ((model or {}).get("_context") or {}).get("segments") or []:
        for s in seg.get("shots") or []:
            if isinstance(s, dict) and s.get("no") is not None:
                ctx[str(s.get("no"))] = s
    rows = []
    for key, shot in shots.items():
        try:
            no = int(key)
        except (TypeError, ValueError):
            continue
        shot = shot or {}
        info = ctx.get(str(no)) or {}
        combat = shot.get("combat") or {}
        parts = [shot.get("start"), shot.get("change"), shot.get("stop"), shot.get("intent")]
        if isinstance(combat, dict):
            parts += [combat.get("initiation"), combat.get("path"), combat.get("impact")]
        rows.append({
            "no": no,
            "subject": str(shot.get("subject") or "").strip(),
            "place": str(info.get("place") or "").strip(),
            "text": " ".join(str(p).strip() for p in parts if p),
        })
    rows.sort(key=lambda r: r["no"])
    return rows


def _chain_events(text):
    """→ [(kind, evidence)]，按文本出现顺序；kind ∈ unsheathe/sheathe/drawn。"""
    out = []
    for m in _CHAIN_EVENT_RE.finditer(text or ""):
        out.append((m.lastgroup, m.group(0)))
    return out


def _chain_diag(row, state, evidence, action_cn, need_cn):
    return {
        "shot": row["no"],
        "prev_shot": state["shot"],
        "code": CHAIN_CODE,
        "message": (
            "镜 %d（%s）出现「%s」（%s），但镜 %d 之后同一把剑仍是「%s」，"
            "中间没有「%s」——武器状态链断了"
            % (row["no"], row["subject"], evidence[:60], action_cn,
               state["shot"], _CHAIN_STATE_CN[state["state"]], need_cn)
        ),
        "hint": CHAIN_HINT,
    }


def weapon_state_chain(model):
    """→ [{shot, prev_shot, code, message, hint}]；跨镜累计同一主体、同一把剑的状态。

    只报两类前置不成立：拔/出鞘时上一状态是 drawn；收/入鞘时上一状态是 sheathed。
    前置状态取不到（unknown）不报。跨场景/时间跳转/跳切 → 状态链重置。
    """
    rows = _weapon_rows(model or {})
    states = {}
    out = []
    prev_place = ""
    for row in rows:
        place = row["place"]
        if not place:
            # 取不到场景就无法证明「同一场」，重置并跳过这一镜（宁可漏，不可噪）。
            states = {}
            prev_place = ""
            continue
        if (prev_place and place != prev_place) or _TRANSITION_MARKERS.search(row["text"]):
            states = {}
        prev_place = place
        subject = row["subject"]
        if not subject:
            continue
        key = (subject, "sword")
        state = states.get(key) or {"state": None, "shot": 0, "text": ""}
        for kind, evidence in _chain_events(row["text"]):
            if kind == "unsheathe":
                if state["state"] == "drawn":
                    out.append(_chain_diag(row, state, evidence, "拔/出鞘", "收/入鞘"))
                state = {"state": "drawn", "shot": row["no"], "text": evidence}
            elif kind == "sheathe":
                if state["state"] == "sheathed":
                    out.append(_chain_diag(row, state, evidence, "收/入鞘", "拔/出鞘"))
                state = {"state": "sheathed", "shot": row["no"], "text": evidence}
            else:
                state = {"state": "drawn", "shot": row["no"], "text": evidence}
        states[key] = state
    return out


def _selftest_model(rows):
    seg = {"index": 1, "scene": "SCN-001", "shots": []}
    shots = {}
    for no, subject, facing, place, size in rows:
        shots[str(no)] = {"subject": subject, "facing": facing}
        seg["shots"].append({"no": no, "place": place, "size": size})
    return {"episode": 1, "shots": shots, "_context": {"segments": [seg]}}


def _selftest_seq(rows):
    """rows = [(no, subject, stop, start)]，同场同景别。"""
    shots = {}
    seg = {"index": 1, "scene": "SCN-001", "shots": []}
    for no, subject, stop, start in rows:
        shots[str(no)] = {"subject": subject, "stop": stop, "start": start}
        seg["shots"].append({"no": no, "place": "客厅", "size": "中景"})
    return {"episode": 1, "shots": shots, "_context": {"segments": [seg]}}


def cmd_selftest():
    cases = (
        ("两人同侧要报", [(1, "CHR-001", "left_third", "紫竹林", "中景"),
                        (2, "CHR-002", "left_third", "紫竹林", "中景")], 1),
        ("两人同向要报", [(1, "CHR-001", "profile_right", "紫竹林", "中景"),
                        (2, "CHR-002", "profile_right", "紫竹林", "中景")], 1),
        ("切场景不报", [(1, "CHR-001", "left_third", "客厅", "中景"),
                      (2, "CHR-002", "left_third", "卧室", "中景")], 0),
        ("插入特写不报", [(1, "CHR-001", "left_third", "紫竹林", "中景"),
                        (2, "PRP-001", "center", "紫竹林", "特写"),
                        (3, "CHR-002", "left_third", "紫竹林", "中景")], 0),
        ("facing 空不报", [(1, "CHR-001", "", "紫竹林", "中景"),
                         (2, "CHR-002", "left_third", "紫竹林", "中景")], 0),
        ("同一主体运动不报", [(1, "CHR-001", "left_third", "紫竹林", "中景"),
                          (2, "CHR-001", "right_third", "紫竹林", "中景")], 0),
    )
    for name, rows, want in cases:
        got = continuity_breaks(_selftest_model(rows))
        assert len(got) == want, "%s：期望 %d 条，实际 %d 条" % (name, want, len(got))

    seq_cases = (
        ("手部互斥要报", [(1, "CHR-001", "his hands hang empty", ""),
                        (2, "CHR-001", "", "his grip still locked on the hilt")], 1),
        ("武器互斥要报", [(1, "CHR-001", "his sword is sheathed", ""),
                        (2, "CHR-001", "", "the sword still in his hand")], 1),
        ("身姿互斥要报", [(1, "CHR-001", "he collapses onto his knees", ""),
                        (2, "CHR-001", "", "he stands upright")], 1),
        ("动作改变状态不报", [(1, "CHR-001", "he collapses onto his knees", ""),
                           (2, "CHR-001", "", "he rises to his feet")], 0),
        ("时间跳跃不报", [(1, "CHR-001", "his hands hang empty", ""),
                        (2, "CHR-001", "", "hours later, his grip still locked")], 0),
        ("跳切不报", [(1, "CHR-001", "his hands hang empty", ""),
                     (2, "CHR-001", "", "jump cut to his grip still locked")], 0),
        ("换主体不报", [(1, "CHR-001", "his hands hang empty", ""),
                       (2, "CHR-002", "", "his grip still locked on the hilt")], 0),
    )
    for name, rows, want in seq_cases:
        got = transition_breaks(_selftest_seq(rows))
        assert len(got) == want, "%s：期望 %d 条，实际 %d 条" % (name, want, len(got))

    chain_cases = (
        ("矛盾拔剑要报", [(1, "CHR-001", "the sword still in his hand", ""),
                       (2, "CHR-001", "", "unsheathes his sword")], 1),
        ("合法拔→收→拔不报", [(1, "CHR-001", "", "unsheathes his sword"),
                          (2, "CHR-001", "", "sheathes his sword"),
                          (3, "CHR-001", "", "unsheathes his sword")], 0),
        ("跳切重置不报", [(1, "CHR-001", "the sword still in his hand", ""),
                       (2, "CHR-001", "", "jump cut to him as he unsheathes his sword")], 0),
        ("闪回重置不报", [(1, "CHR-001", "the sword still in his hand", ""),
                       (2, "CHR-001", "", "flashback: he unsheathes his sword")], 0),
        ("无前置状态不报", [(1, "CHR-001", "", ""),
                        (2, "CHR-001", "", "unsheathes his sword")], 0),
        ("收鞘无拔剑前置要报", [(1, "CHR-001", "his sword is in its scabbard", ""),
                          (2, "CHR-001", "", "sheathes his sword")], 1),
    )
    for name, rows, want in chain_cases:
        got = weapon_state_chain(_selftest_seq(rows))
        assert len(got) == want, "%s：期望 %d 条，实际 %d 条" % (name, want, len(got))

    scene = _selftest_seq([(1, "CHR-001", "the sword still in his hand", ""),
                           (2, "CHR-001", "", "unsheathes his sword")])
    scene["_context"]["segments"][0]["shots"][1]["place"] = "卧室"
    assert weapon_state_chain(scene) == [], "跨场景重置：期望 0 条"

    print("✓ check_continuity.py 自检全部通过！")
    return 0


def load_episode(project, episode):
    path = os.path.join(project, "model", "ep-%03d.json" % int(episode))
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except OSError:
        return None, "找不到 %s" % path
    except ValueError as e:
        return None, "JSON 损坏：%s" % e
    if not isinstance(data, dict):
        return None, "根节点应是对象"
    return data, ""


def main():
    ap = argparse.ArgumentParser(description="同场相邻镜的轴线/接续连续性（只报 WARN）")
    ap.add_argument("--project")
    ap.add_argument("--episode", type=int)
    ap.add_argument("--json", action="store_true", help="输出结构化结果")
    ap.add_argument("--self-test", action="store_true", help="自检")
    args = ap.parse_args()

    if args.self_test:
        return cmd_selftest()
    if not args.project or args.episode is None:
        ap.print_help()
        return 2

    model, err = load_episode(args.project, args.episode)
    if err:
        print("✗ %s" % err, file=sys.stderr)
        return 2
    breaks = continuity_breaks(model)
    trans = transition_breaks(model)
    chain = weapon_state_chain(model)
    if args.json:
        print(json.dumps({"episode": args.episode,
                          "code": CODE, "breaks": breaks,
                          "transition_code": TRANS_CODE, "transition_breaks": trans,
                          "chain_code": CHAIN_CODE, "chain_breaks": chain},
                         ensure_ascii=False, indent=2))
    else:
        print("第 %d 集 · 轴线连续性 WARN %d 条" % (args.episode, len(breaks)))
        for item in breaks:
            print("  ⚠ %s" % item["message"])
            print("     %s" % item["hint"])
        print("第 %d 集 · 镜间接续 WARN %d 条" % (args.episode, len(trans)))
        for item in trans:
            print("  ⚠ %s" % item["message"])
            print("     %s" % item["hint"])
        print("第 %d 集 · 武器状态链 WARN %d 条" % (args.episode, len(chain)))
        for item in chain:
            print("  ⚠ %s" % item["message"])
            print("     %s" % item["hint"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
