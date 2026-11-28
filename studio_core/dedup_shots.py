#!/usr/bin/env python3
"""dedup_shots.py — 分镜去重与动作多样性检测器（纯标准库，零依赖）

解决核心痛点：分镜重复、动作单一、缺少招式、木桩站立。
检验规则：
1. 景别连续性检查：相邻镜头严禁连续使用相同景别（如全景接全景、特写接特写）
2. 动作动词重复度：相邻 3 镜内不得重复相同主谓动词（如连续“转身”、“看着”、“拔剑”）
3. 动态缺失判定：动作行只有短被动状态（站桩发呆）告警

输入是 storyboard IR 的 segments[].shots[]：
上游逐镜提供 `no / place / dur / size / angle / move / lens_mm /
script_action（压成一行的动作原文）/ action_raw（剧本【动作】原文）`。

用法：库函数 `audit_shots(shots)`；自检 `python -c ...` 或 pytest。
"""

import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# 短被动句的特征词。「站着 / 站立 / 僵立 / 呆立」这些词以前不在表里，
# 于是「他站着」这种最典型的木桩镜反而检不出来——判据是死的。
STAGNANT_PATTERNS = ["站立不动", "站着不动", "站立", "站着", "僵立", "呆立",
                     "看着", "对视", "面无表情", "沉默", "听着"]

# 主谓动词表：中文没有分词器，用「文本中出现位置最靠前」定主动词（同位置取最长）。
# 只收带身体位移或攻防的动词——这条判据问的是「相邻三镜有没有换过动作」，
# 收「着 / 的 / 在」这类虚词会让任意两句话都被判成重复。
ACTION_VERBS = (
    "转身", "回头", "低头", "抬头", "侧身", "后撤", "后退", "闪身", "闪避",
    "格挡", "拔剑", "拔刀", "出拳", "出刀", "抬手", "挥剑", "挥拳", "挥刀",
    "横扫", "劈下", "斩下", "刺出", "刺入", "推开", "扑向", "冲向", "冲上",
    "跃起", "跪倒", "倒下", "跌坐", "抓起", "拽住", "按住", "踹开", "踢开",
    "砸下", "挡下", "看着", "盯着", "望向", "坐下", "站起", "走近", "走到", "停在",
)

VERB_WINDOW = 3   # 相邻窗口长度：连续 3 镜同一个主动词 = 动作在原地打转


def _shot_id(shot, index):
    """镜头标识：上游 `_context` 用 `no`，旧的展平脚本用 `global_shot_id`。"""
    if shot.get("global_shot_id"):
        return shot["global_shot_id"]
    if shot.get("no") is not None:
        return "镜 %s" % shot["no"]
    return "Shot %d" % (index + 1)


def _action_text(shot):
    """动作原文。`action_raw` 是上游直接抄来的剧本【动作】行，优先读它；
    `script_action` 是同一句压成一行的副本，只在老数据缺 action_raw 时兜底。"""
    for key in ("action_raw", "script_action", "action", "summary"):
        value = shot.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _main_verb(text):
    """动作行里的主动词；认不出返回空串（空串会打断连续窗口，而不是假装重复）。"""
    if not text:
        return ""
    best_pos, best_verb = -1, ""
    for verb in ACTION_VERBS:
        pos = text.find(verb)
        if pos < 0:
            continue
        if best_pos < 0 or pos < best_pos or (pos == best_pos and len(verb) > len(best_verb)):
            best_pos, best_verb = pos, verb
    return best_verb


def audit_shots(shots_list):
    """审核镜头序列的多样性与重复度"""
    findings = []
    
    # 1. 景别连续性
    for i in range(len(shots_list) - 1):
        s1 = shots_list[i]
        s2 = shots_list[i + 1]
        sz1 = s1.get("size") or s1.get("camera_size")
        sz2 = s2.get("size") or s2.get("camera_size")
        if sz1 and sz2 and sz1 == sz2:
            findings.append({
                "level": "WARN",
                "code": "dedup.size_stagnant",
                "shot": s2.get("global_shot_id") or f"Shot {i+2}",
                "message": f"相邻两镜使用了相同景别 [{sz1}]，建议调整景别形成视觉节奏。"
            })

    # 2. 动作动词与静态检查
    recent_verbs = []
    for i, s in enumerate(shots_list):
        shot_id = _shot_id(s, i)
        action = _action_text(s)
        
        # 静态呆滞检查
        for sp in STAGNANT_PATTERNS:
            if sp in action and len(action) < 20:
                findings.append({
                    "level": "WARN",
                    "code": "dedup.action_passive",
                    "shot": shot_id,
                    "message": f"动作行仅描述了被动状态「{sp}」，缺少明确身体位移与战术动作。"
                })
                break

        # 3. 动词重复：连续 VERB_WINDOW 镜主动词相同 → 动作原地打转。
        # 认不出动词的镜（空串）会把窗口打断：没有动作不等于「动作重复」。
        recent_verbs.append(_main_verb(action))
        if len(recent_verbs) > VERB_WINDOW:
            recent_verbs.pop(0)
        if len(recent_verbs) == VERB_WINDOW and all(
                v and v == recent_verbs[0] for v in recent_verbs):
            findings.append({
                "level": "WARN",
                "code": "dedup.verb_repeat",
                "shot": shot_id,
                "message": f"连续 {VERB_WINDOW} 镜主动词都是「{recent_verbs[0]}」，动作在原地打转；换动作或换受力方向。"
            })
            recent_verbs = []      # 报一次就清窗：4 连镜只提醒一次，不刷屏

    return findings


def cmd_selftest():
    bad_shots = [
        {"global_shot_id": "Shot 1", "size": "close_up", "action": "叶飞站立不动，看着对方"},
        {"global_shot_id": "Shot 2", "size": "close_up", "action": "陆时衍看着叶飞"},
        {"global_shot_id": "Shot 3", "size": "medium", "action_raw": "陆时衍看着门口"},
    ]
    findings = audit_shots(bad_shots)
    codes = [f["code"] for f in findings]
    assert "dedup.size_stagnant" in codes, "未检出连续同景别"
    assert "dedup.action_passive" in codes, "未检出被动站立"
    assert "dedup.verb_repeat" in codes, "未检出相邻 3 镜同一动词"

    print("✓ dedup_shots.py 自检全部通过！")
    return 0
