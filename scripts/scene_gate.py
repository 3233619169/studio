#!/usr/bin/env python3
"""scene_gate.py — 分场轻门禁（定稿 → 逐镜之间唯一的检查点）

为什么需要它
------------
写本阶段一口气交定稿、逐镜稿与保真表，`script`/`fidelity` 门禁都在逐镜稿写完之后
才统一跑：中间那一步「把定稿拆成镜头」没有任何检查，模型在拆镜头时才发现「这一集
压根没写场景头」「同一场被切成了两场」，返工代价是整集重来。

这道门只做**定稿这一刻必须成立的结构事实**，不评价剧本好坏：

  FAIL（交给拆镜头前必须成立）
    · 整集没有【场景】头              scene.missing
    · 场景头只有标记、没有地点        scene.no_place
    · 某场既没有动作也没有台词        scene.empty
    · 【集末钩子】之后还有场景/动作/台词  scene.after_hook

  WARN（提示，不拦）
    · 相邻两场地点+时段+内外完全相同  scene.mergeable（三者都已知时才判）
    · 某场有动作但一句台词都没有      scene.silent（哑场，多半漏了节拍）
    · 某场看不出情绪/动作反转迹象     scene.no_turn（「每场一个转折点」，只提示）

判据纪律
--------
· 语法常量（`【场景】`/`【动作】`/`【集末钩子】`/`【镜】`/台词行）**全部从
  `check_script` / `drama_format` 转引**，不在这里另立一套正则——写的人和查的人
  必须用同一批常量。
· 「转折迹象」是启发式，因此只 WARN；单词太短、太静的过场不该被误判成错。
· 本门**不并进八道门禁**（`drama_core.GATE_ORDER` 不接）：它只在拆镜头前做一次结构体检，
  不做人工确认——Studio 侧无 FAIL 即自动确认（2026-11-21 起，确认弹窗只在 FAIL 时出现）。
  `drama.py scenes` 与 Studio 的分场清单共用本模块。

用法
----
    python <技能目录>/scene_gate.py --project <项目目录> --episode 3
    python <技能目录>/scene_gate.py --project <项目目录> --episode 3 --json
    python <技能目录>/scene_gate.py --self-test

退出码：0 只 WARN 或全过（可直接拆镜头）· 1 有 FAIL（先改定稿）· 2 用法错误/找不到定稿
"""

import argparse
import hashlib
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from check_script import (SCENE_RE, ACTION_RE, HOOK_RE, SHOT_RE,  # noqa: E402
                          parse_episodes)
from drama_format import EP_RE, DIALOGUE_RE                       # noqa: E402

# Windows GBK 控制台/管道没有 ✓⚠，重定向输出会 UnicodeEncodeError——统一转 UTF-8
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

DRAFT_REL = os.path.join(".studio", "script-drafts", "ep-%03d.md")
SCRIPT_REL = os.path.join("scripts", "ep-%03d.md")

# 场景头分隔符：仓内在用的两种写法（`地点 · 日 · 外` / `地点｜日｜外`）
_SCENE_SPLIT = re.compile(r"\s*[·・｜|]\s*")
# 时段词：`未知空间`/`未知` 也算「写了时段」——非现实空间的戏本来就没有日/夜，
# 逼它写「夜」等于让模型编造一个它不知道的事实。
TIME_WORDS = ("清晨", "早晨", "上午", "中午", "午后", "下午", "黄昏", "傍晚", "入夜",
              "深夜", "凌晨", "黎明", "白天", "日", "夜", "阴", "雨", "雪", "晴",
              "未知空间", "未知时间", "未知")
INOUT_WORDS = ("内", "外", "内外", "内景", "外景")
# 转折迹象词：动作/情绪发生「变化」的显式信号。这是启发式，只用于 WARN。
TURN_WORDS = ("却", "但", "可是", "反而", "突然", "骤然", "竟", "居然", "没想到", "然而",
              "猛地", "忽然", "顿住", "愣", "僵", "沉默", "咬牙", "冷笑", "颤", "抖",
              "跪", "扑", "砸", "摔", "转身", "退", "逼近", "吼", "喊", "哭", "笑",
              "怒", "惊", "慌", "血", "崩", "裂", "止住", "停下")


def _diag(level, code, message, scene=None, hint=""):
    return {"level": level, "code": code, "message": message,
            "scene": scene, "hint": hint}


def _split_header(rest):
    """`玄天宗杂役峰紫竹林 · 日 · 外` → (地点, 时段, 内外)。"""
    bits = [b.strip() for b in _SCENE_SPLIT.split(rest.strip()) if b.strip()]
    place = bits[0] if bits else ""
    time_of_day = next((b for b in bits[1:] if b in TIME_WORDS or b.endswith("空间")), "")
    inout = next((b for b in bits[1:] if b in INOUT_WORDS), "")
    return place, time_of_day, inout


def parse_scenes(text):
    """按仓内语法常量切场，返回 (场景列表, 集末钩子之后的内容行数, 集号列表)。"""
    scenes, nums = [], []
    cur = None
    after_hook_lines = 0
    after_hook = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = EP_RE.match(line)
        if m:
            nums.append(int(m.group("num")))
            continue
        if SCENE_RE.match(line):
            rest = SCENE_RE.sub("", line).strip()
            place, time_of_day, inout = _split_header(rest)
            cur = {"index": len(scenes) + 1, "header": rest, "place": place,
                   "time": time_of_day, "inout": inout, "actions": 0,
                   "dialogues": 0, "shots": 0, "tones": [], "says": []}
            scenes.append(cur)
            after_hook = False
            continue
        if HOOK_RE.match(line):
            after_hook = True
            cur = None
            continue
        if after_hook and (ACTION_RE.match(line) or DIALOGUE_RE.match(line)
                           or SHOT_RE.match(line)):
            after_hook_lines += 1
            continue
        if SHOT_RE.match(line):
            if cur is not None:
                cur["shots"] += 1
            continue
        if ACTION_RE.match(line):
            if cur is not None:
                cur["actions"] += 1
            continue
        dm = DIALOGUE_RE.match(line)
        if dm:
            if cur is not None:
                cur["dialogues"] += 1
                cur["says"].append((dm.group("speaker") or "").strip())
                if dm.group("tone"):
                    cur["tones"].append(dm.group("tone").strip())
    return scenes, after_hook_lines, nums


def _has_turn(scene):
    """场内有没有情绪/动作反转迹象：≥2 种情绪标注，或命中转折词。"""
    if len(set(scene["tones"])) >= 2:
        return True
    blob = " ".join(scene["tones"]) + " " + " ".join(scene["says"])
    if any(w in blob for w in TURN_WORDS):
        return True
    return False


# 同码合并：一条根因常生成一串同类提示——时段全缺时，每对相邻场都会报「同场」，
# 逐条摆出来只会训练用户跳过提示。按 code 归组，一条根因只占一行。
_ROLLUP_LABELS = {
    "scene.no_time": ("场", "没写时段"),
    "scene.no_inout": ("场", "没写内外"),
    "scene.mergeable": ("处", "相邻两场地点/时段完全相同"),
    "scene.silent": ("处", "有动作但没有台词"),
    "scene.no_turn": ("处", "看不到情绪或动作反转的迹象"),
}


def rollup_diagnostics(diagnostics):
    """同级别同 code 的诊断并成一条；FAIL 逐条保留原话，不做归并。"""
    groups, summary = [], []
    for item in diagnostics:
        if item.get("level") == "FAIL":
            groups.append({
                "level": "FAIL", "code": item.get("code", ""), "count": 1,
                "scenes": [item["scene"]] if item.get("scene") else [],
                "message": item.get("message", ""), "hint": item.get("hint", ""),
            })
            continue
        for group in groups:
            if group["level"] == item.get("level") and group["code"] == item.get("code"):
                group["count"] += 1
                index = item.get("scene")
                if index and index not in group["scenes"]:
                    group["scenes"].append(index)
                break
        else:
            groups.append({
                "level": item.get("level", "WARN"), "code": item.get("code", ""),
                "count": 1,
                "scenes": [item["scene"]] if item.get("scene") else [],
                "message": item.get("message", ""), "hint": item.get("hint", ""),
            })
    for group in groups:
        unit, label = _ROLLUP_LABELS.get(group["code"], ("条", ""))
        if group["count"] <= 1 or not label:
            summary.append(group)
            continue
        message = "%d %s%s" % (group["count"], unit, label)
        if group["scenes"]:
            message += "（涉及第 %s 场）" % "、".join(str(i) for i in group["scenes"])
        summary.append(dict(group, message=message))
    return summary


def scene_plan_hash(ep, scenes):
    """分场清单指纹：确认点用它绑定「用户看到的那一版分场」。

    只覆盖拆镜头真正依赖的字段（场序/地点/时段/内外/动作数/台词数）——
    改一句台词不改变镜头结构，所以不该让确认失效；改地点或加减场次必须重新确认。
    """
    payload = {"ep": int(ep) if ep is not None else None,
               "scenes": [[s["index"], s["place"], s["time"], s["inout"],
                           s["actions"], s["dialogues"]] for s in scenes]}
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def check(text, ep=None):
    """跑分场轻门禁。返回 {ok, ep, scenes, diagnostics, scene_plan_hash}。"""
    scenes, after_hook_lines, nums = parse_scenes(text)
    diagnostics = []
    if ep is not None and nums and int(ep) not in nums:
        diagnostics.append(_diag("FAIL", "scene.ep_mismatch",
                                 "定稿里没有第 %s 集的集标题（写到别的集了？）" % ep))
    if not scenes:
        diagnostics.append(_diag("FAIL", "scene.missing",
                                 "整集没有【场景】头：拆镜头必须先有场次",
                                 hint="按 references/script-format.md 写 `【场景】地点 · 日 · 内`"))
    for scene in scenes:
        if not scene["place"]:
            diagnostics.append(_diag("FAIL", "scene.no_place",
                                     "第 %d 场只有【场景】标记、没有地点" % scene["index"],
                                     scene=scene["index"], hint="补上地点，如 `【场景】祠堂 · 夜 · 内`"))
        if not scene["time"]:
            diagnostics.append(_diag("WARN", "scene.no_time",
                                     "第 %d 场没写时段（日/夜）" % scene["index"],
                                     scene=scene["index"], hint="下游打光与色调按时段定，建议补上"))
        if not scene["inout"]:
            diagnostics.append(_diag("WARN", "scene.no_inout",
                                     "第 %d 场没写内外" % scene["index"],
                                     scene=scene["index"], hint="内外决定光比与空间声，建议补上"))
        if scene["actions"] == 0 and scene["dialogues"] == 0:
            diagnostics.append(_diag("FAIL", "scene.empty",
                                     "第 %d 场没有动作也没有台词：空场无法拆镜头" % scene["index"],
                                     scene=scene["index"]))
        if scene["actions"] >= 2 and scene["dialogues"] == 0:
            diagnostics.append(_diag("WARN", "scene.silent",
                                     "第 %d 场有动作但没有台词（哑场）" % scene["index"],
                                     scene=scene["index"], hint="多半漏了一个节拍：补一句台词或确认是纯动作场"))
        if scene["actions"] >= 2 and not _has_turn(scene):
            diagnostics.append(_diag("WARN", "scene.no_turn",
                                     "第 %d 场看不到情绪或动作反转的迹象" % scene["index"],
                                     scene=scene["index"], hint="每场至少一个转折点；这里只提示，不拦截"))
    # 相邻同场：地点+时段+内外完全相同，中间没有空镜/过渡标记。
    # 时段或内外未知时不判：空值 == 空值 会让「整集缺时段」的每一对相邻场都报同场，
    # 一条根因（没写时段）变成一串假警报（2026-11-21 复盘：9 条 WARN 里 8 条同源）。
    for prev, scene in zip(scenes, scenes[1:]):
        if not (prev["time"] and scene["time"] and prev["inout"] and scene["inout"]):
            continue
        if (prev["place"], prev["time"], prev["inout"]) == (scene["place"], scene["time"], scene["inout"]):
            diagnostics.append(_diag("WARN", "scene.mergeable",
                                     "第 %d 场与第 %d 场地点/时段完全相同（同一场被切成两场？）"
                                     % (prev["index"], scene["index"]),
                                     scene=scene["index"],
                                     hint="连续动作应合成一场；确实是时间跳跃就改时段或加过渡镜"))
    if after_hook_lines:
        diagnostics.append(_diag("FAIL", "scene.after_hook",
                                 "【集末钩子】之后还有 %d 行内容" % after_hook_lines,
                                 hint="钩子必须收尾：把后面的内容并进最后一场或删掉"))
    diagnostics.sort(key=lambda d: (d.get("scene") or 0, d["level"] != "FAIL"))
    public_scenes = [{k: s[k] for k in ("index", "place", "time", "inout",
                                        "actions", "dialogues", "shots")} for s in scenes]
    for s, raw in zip(public_scenes, scenes):
        s["tones"] = len(set(raw["tones"]))
    fails = [d for d in diagnostics if d["level"] == "FAIL"]
    return {"ok": not fails, "ep": int(ep) if ep is not None else None,
            "scenes": public_scenes, "diagnostics": diagnostics,
            "diagnostics_summary": rollup_diagnostics(diagnostics),
            "scene_plan_hash": scene_plan_hash(ep, scenes)}


# ───────────────────────────── 定稿定位 ─────────────────────────────
def draft_text(project, ep):
    """定稿优先、逐镜稿兜底：分场体检只看定稿，只有逐镜稿时也给一份可比对的清单。"""
    for rel in (DRAFT_REL % int(ep), SCRIPT_REL % int(ep)):
        path = os.path.join(project, rel)
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8-sig") as f:
                text = f.read()
            if text.strip():
                return text, path
    return "", ""


def report(project, ep):
    text, path = draft_text(project, ep)
    if not text:
        return None, "第 %s 集还没有定稿（%s / %s 都不存在或为空）" % (ep, DRAFT_REL % int(ep), SCRIPT_REL % int(ep))
    data = check(text, ep)
    data["source"] = os.path.basename(path)
    return data, None


def _print_report(data):
    print("第 %s 集 · 分场 %d 场 · %s（%s）" % (
        data["ep"], len(data["scenes"]),
        "结构没问题，可直接拆镜头" if data["ok"] else "先改定稿", data["source"]))
    for s in data["scenes"]:
        print("  第 %d 场  %s · %s · %s   动作 %d / 台词 %d" % (
            s["index"], s["place"] or "（缺地点）", s["time"] or "（缺时段）",
            s["inout"] or "（缺内外）", s["actions"], s["dialogues"]))
    for d in data["diagnostics"]:
        print("  [%s] %s %s%s" % (d["level"], d["code"], d["message"],
                                  ("  → " + d["hint"]) if d.get("hint") else ""))
    print("  分场指纹 %s" % data["scene_plan_hash"][:12])


# ───────────────────────────── 自检 ─────────────────────────────
_DRAFT_OK = """## 第 1 集 · 竹林的疯子

【场景】 紫竹林 · 日 · 外

【动作】叶飞一剑接一剑斩向紫竹，剑刃磕在竹身铿铿作响。
（心声）叶飞（咬牙）：一个月，只剩一个月！
【动作】他崩裂的手掌渗血，仍攥紧长剑继续斩竹。

【场景】 杂役峰山道 · 黄昏 · 外

【动作】张超晃着拳头逼近，两名弟子分站两侧堵住退路。
张超（轻蔑）：凝气丹拖欠三天，要老子帮你长记性？
叶飞（怒极）：我绝不交！
【动作】叶飞长剑出鞘猛斩，张超翻手横挡，双剑相撞爆出震响。

【集末钩子】古神塔究竟会给他什么能力
"""


def _selftest():
    ok = check(_DRAFT_OK, 1)
    assert ok["ok"], "干净定稿不该 FAIL：%s" % ok["diagnostics"]
    assert len(ok["scenes"]) == 2, "应切出 2 场"
    assert ok["scenes"][0]["place"] == "紫竹林" and ok["scenes"][0]["time"] == "日"
    assert ok["scenes"][0]["inout"] == "外", "内外解析错误"
    assert ok["scenes"][1]["time"] == "黄昏"

    missing = check("## 第 2 集 · 无场\n\n【动作】他一拳砸开门。\n\n【集末钩子】门倒了。\n", 2)
    assert not missing["ok"], "没有场景头必须 FAIL"
    assert any(d["code"] == "scene.missing" for d in missing["diagnostics"])

    noplace = check("## 第 3 集\n\n【场景】\n\n【动作】他推门进来。\n\n【集末钩子】门开了。\n", 3)
    assert any(d["code"] == "scene.no_place" for d in noplace["diagnostics"]), "空场景头应报缺地点"

    empty = check("## 第 4 集\n\n【场景】祠堂 · 夜 · 内\n\n【集末钩子】灯灭了。\n", 4)
    assert any(d["code"] == "scene.empty" for d in empty["diagnostics"]), "空场应 FAIL"

    after = check("## 第 5 集\n\n【场景】祠堂 · 夜 · 内\n\n【动作】他跪下。\n\n"
                  "【集末钩子】门外有脚步。\n【动作】他又站起来。\n", 5)
    assert any(d["code"] == "scene.after_hook" for d in after["diagnostics"]), "钩子后不该再有内容"

    merged = check("## 第 6 集\n\n【场景】祠堂 · 夜 · 内\n\n【动作】他跪下。\n【动作】他抬头。\n"
                   "（心声）他（颤）：爹……\n\n【场景】祠堂 · 夜 · 内\n\n【动作】他扑向灵位。\n"
                   "（心声）他（吼）：我不甘心！\n\n【集末钩子】灵位倒了。\n", 6)
    assert merged["ok"], "同场切两场只该 WARN，不该 FAIL"
    assert any(d["code"] == "scene.mergeable" for d in merged["diagnostics"])

    # 指纹：台词增删不改指纹，地点/场次变化必须改
    a = check(_DRAFT_OK, 1)["scene_plan_hash"]
    b = check(_DRAFT_OK.replace("我绝不交！", "我绝不交！我死也不交！"), 1)["scene_plan_hash"]
    assert a == b, "改台词不该让分场确认失效"
    c = check(_DRAFT_OK.replace("紫竹林", "山门"), 1)["scene_plan_hash"]
    assert a != c, "改地点必须让分场确认失效"

    # 集号不符
    wrong = check(_DRAFT_OK, 9)
    assert any(d["code"] == "scene.ep_mismatch" for d in wrong["diagnostics"])

    # 逐镜稿也能读（场次结构同一份语法），只是多出镜数
    shot = check("## 第 7 集\n\n【场景】竹坡 · 清晨 · 外\n\n【镜 1】全景 · 平视 ｜ 固定 ｜ 3s\n"
                 "【动作】他站在竹坡上。\n\n【集末钩子】远处有人来。\n", 7)
    assert shot["scenes"][0]["shots"] == 1, "逐镜稿的镜数应被计入"

    # parse_episodes 与这里对同一份文本的场数必须一致（两份解析不能说两句话）
    assert parse_episodes(_DRAFT_OK)[0]["scenes"] == len(ok["scenes"])

    print("✓ scene_gate self-test 通过（场次解析 / 空场 / 钩子越界 / 同场可合并 / 指纹 / 集号 / 逐镜稿）")


def main(argv=None):
    ap = argparse.ArgumentParser(description="分场轻门禁：定稿→逐镜之间的确认点")
    ap.add_argument("--project", required=False, help="项目目录")
    ap.add_argument("--episode", type=int, help="集号")
    ap.add_argument("--json", action="store_true", help="输出机器可读报告")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        _selftest()
        return 0
    if not args.project or not args.episode:
        print("用法：scene_gate.py --project <项目目录> --episode <集号>", file=sys.stderr)
        return 2
    data, error = report(args.project, args.episode)
    if error:
        print(error, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        _print_report(data)
    return 0 if data["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
