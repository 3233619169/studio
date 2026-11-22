#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_fixture.py — 生成 `tests/fixtures/combat-group/model/ep-001.json`（群战故事板夹具）。

为什么要有这个脚本：故事板的 8/9 格只在「打戏集 + 段内 ≥3 人同框」时出现，
而金样例（golden）三集里没有群战稿。手写一份 JSON 直接喂 `render_board` 看起来能测，
但那不是**真稿**——它绕过了 `drama_core.scaffold_model` 的 preflight、`plan_groups` 的分段
和契约校验。这个脚本因此只做两件事：

1. 走真实管线出骨架：`drama_core.scaffold_model(project, 1, segments=[9, 9])`
   —— 里面的 preflight / plan_groups / validate_groups / voice_keys 一个都不跳过；
2. 按作者的填法把 9 个判断位填进骨架（判断位本来就是人填的，不是代码推的），
   填完立刻用 `shot_contract.shot_issues` + `drama_core.preflight` + `build_h3.render`
   复查一遍，任一处 FAIL 就抛错，不产出「跑得动但过不了门」的假夹具。

脚本是可重复执行的：已有骨架就保留，只重填判断位（幂等）。
它不调出图、不调付费 API，`render_board` 也一个字节都不写盘。

用法：
    python tests/fixtures/combat-group/make_fixture.py
"""

import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))
_SCRIPTS = os.path.join(_ROOT, "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import build_h3          # noqa: E402
import drama_core        # noqa: E402
import shot_contract     # noqa: E402
import video_model       # noqa: E402

PROJECT = _HERE
EP = 1
# 段 1 = 9 镜（3 人同框 → 群战 8 格）；段 2 = 9 镜（4 人同框 → 群战 9 格）。
# 2.5 档规则是 12~30 秒 / 5~10 镜，9 镜一段既满足「每段镜数 ≥ 格数」，也不越段长上限。
SEGMENTS = [9, 9]


# 每镜判断位。键 = 镜号；值 = 契约字段（英文）。写法约束由 shot_contract.shot_issues 复查：
# 段末镜（9 / 18）必须填 end_frame；远景档不许写五官；start 必须第三人称动词开头。
SHOTS = {
    1: {"subject": "CHR-003", "facing": "center",
        "start": "kicks the hall door open and steps through with a curved blade held low",
        "change": "two knife men fan out along the wall behind him, blades angled at the room",
        "stop": "plants both boots on the threshold, blade tip resting against the flagstone",
        "background": "Ancestral hall at night, offering table centred, candle stands either side, doors flung wide",
        "prop": "none"},
    2: {"subject": "CHR-003", "facing": "left_third",
        "start": "raises the curved blade and levels its tip at the man behind the table",
        "change": "his arm locks straight, the tip crossing the candle flame without wavering",
        "stop": "holds the blade level at chest height, weight on the front foot",
        "background": "Genealogy box on the offering table, a page lifting in the draught",
        "prop": "none"},
    3: {"subject": "CHR-003", "facing": "profile_left",
        "start": "presses the flat of the blade down on the corner of the offering table",
        "change": "drags the edge across the flagstone, throwing a line of sparks",
        "stop": "leans on the blade, shoulders squared, chin lifted at the two by the side door",
        "background": "Offering table pushed askew, candle flame guttering, flagstones scored with fresh metal marks",
        "prop": "none"},
    4: {"subject": "CHR-001", "facing": "center",
        "start": "snatches a candle stand from the table and raises it across her chest",
        "change": "the flame brushes the flat of the incoming blade and bends flat",
        "stop": "holds the stand two-handed, elbows locked, feet set wide",
        "background": "Blurred blade edge in the foreground, hall doors dark behind her",
        "prop": "candle stand lit -> flame bent but burning"},
    5: {"subject": "CHR-002", "facing": "right_third",
        "start": "clamps one hand on the table edge and lifts the board an inch",
        "change": "his knuckles pale as the wood grain presses into his palm",
        "stop": "holds the table tilted, the other hand already under the far leg",
        "background": "Candle stubs and scattered genealogy slips sliding across the tabletop",
        "prop": "none"},
    6: {"subject": "CHR-002", "facing": "left_third",
        "start": "heaves the offering table over and drops behind it",
        "change": "a blade bites into the tabletop and sticks there",
        "stop": "crouches behind the overturned table, one hand braced against its underside",
        "background": "Falling candle stand, flame dragging a bright line across the floor",
        "prop": "overturned table -> blade embedded in the top"},
    7: {"subject": "CHR-001", "facing": "profile_right",
        "start": "ducks around the corner of the table with the genealogy box against her ribs",
        "change": "she pivots toward the side door, box clutched tight, one shoulder low",
        "stop": "holds the box against her body and keeps her back to the wall",
        "background": "Side door ajar, cold night air pushing the candle flames sideways",
        "prop": "genealogy box closed -> clutched against her ribs"},
    8: {"subject": "CHR-003", "facing": "back",
        "start": "turns from the table and swings the blade in a flat arc",
        "change": "the edge sweeps through the candle stand, flame flattening to the floor",
        "stop": "completes the turn, blade extended, boots grinding on the flagstone",
        "background": "Knife men advancing from both sides, table on its side, candle wax spilling",
        "prop": "none"},
    # 段 1 末镜：end_frame 是下段入口帧的唯一锚点
    9: {"subject": "CHR-001", "facing": "left_third",
        "start": "drags Lu Shiyan toward the side door with one arm hooked under his",
        "change": "the door bar slides loose, both of them stumbling against the frame",
        "stop": "braces the bar across the doorway and sets her shoulder beneath it",
        "background": "Knife men closing on the threshold, candlelight spilling through the gap",
        "prop": "door bar loose -> braced across the doorway",
        "end_frame": "Lin Wan at the side door, shoulder under the bar, Lu Shiyan beside her, knife men held at the threshold"},
    # ── 段 2：院墙（4 人同框） ──
    10: {"subject": "CHR-004", "facing": "center",
         "start": "drops over the courtyard wall and lands in a crouch with a short staff",
         "change": "two knife men close in from either side, boots skidding on packed earth",
         "stop": "rises with the staff across his body, back to the gate",
         "background": "Courtyard wall at night, two torches on the wall top, a barred gate behind him",
         "prop": "none"},
    11: {"subject": "CHR-004", "facing": "right_third",
         "start": "swings the short staff into the first blade and knocks it wide",
         "change": "sparks scatter across the wall bricks as the blades grind past",
         "stop": "holds the staff level at chest height, weight shifting to the back foot",
         "background": "Wall bricks streaked with soot, torches guttering above the gate",
         "prop": "none"},
    12: {"subject": "CHR-001", "facing": "left_third",
         "start": "takes Lu Shiyan by the shoulder and pushes him against the wall",
         "change": "she steps across the gate opening, one hand flat on the door bar",
         "stop": "stands in the gateway with both feet planted, bar behind her",
         "background": "Gate posts and a low brick wall, torchlight swinging across the yard",
         "prop": "none"},
    13: {"subject": "CHR-002", "facing": "right_third",
         "start": "snatches the broken blade from the ground and jams its edge against the incoming sword",
         "change": "the notch catches the other edge and the blade stops dead",
         "stop": "bears down on the locked blades, wrists turned, elbows tucked",
         "background": "Two blades crossed close to the wall, torchlight flaring along the steel",
         "prop": "broken blade on the ground -> locked against the attacker's edge"},
    14: {"subject": "CHR-003", "facing": "center",
         "start": "flicks the curved blade up at the wall torch",
         "change": "the torch tips from its bracket, burning oil running down the brick",
         "stop": "the blade holds the torch at an angle, flame spilling toward the yard",
         "background": "Wall top and dark sky beyond, oil glinting on the bricks",
         "prop": "torch upright -> tipped from its bracket"},
    15: {"subject": "CHR-004", "facing": "left_third",
         "start": "jumps and brings the staff down across the attacker's wrist",
         "change": "the curved blade spins out of his grip and sticks in the wall seam",
         "stop": "lands with the staff low, one knee bent, blade buried beside him",
         "background": "Tilted wall and gate, torch flames leaning across the frame",
         "prop": "curved blade in hand -> stuck in the wall seam"},
    16: {"subject": "CHR-003", "facing": "over_shoulder",
         "start": "stands at the gate with his back to the camera, empty hands half raised",
         "change": "the two defenders close ranks behind the door bar, shoulder to shoulder",
         "stop": "holds his ground, breath visible, hands still open at his sides",
         "background": "Gate, door bar, and the two defenders framed beyond his shoulder",
         "prop": "none"},
    17: {"subject": "CHR-001", "facing": "center",
         "start": "sets the broken blade flat across the door bar with both hands",
         "change": "iron filings shake loose from the notch and drop onto her hand",
         "stop": "presses the blade down on the bar and locks her elbows",
         "background": "Door bar and gate planks, torchlight narrowing to a thin line",
         "prop": "broken blade locked against an enemy edge -> laid flat across the door bar"},
    # 段 2 末镜：end_frame = 全片末帧（剧终无下段，但契约仍要求段末必填）
    18: {"subject": "CHR-002", "facing": "right_third",
         "start": "plants both hands on the door bar and leans his weight into it",
         "change": "the bar settles into its brackets, gate planks pressing shut",
         "stop": "holds the bar down, feet braced apart, boots biting the packed earth",
         "background": "Gate shut, torches burning low, Lin Wan and Tang Jiu at either shoulder",
         "prop": "door bar braced -> bar seated in its brackets",
         "end_frame": "Lu Shiyan braced on the door bar, Lin Wan at his left, Tang Jiu at his right, gate shut, footsteps fading"},
}

SUMMARY = {
    "1": "Knife men break into the ancestral hall; three fighters hold the side door.",
    "2": "The fight spills to the courtyard wall; four defenders seal the gate.",
}
SOUND = {
    "1": "Door splintering, steel on flagstone, wax spitting, cloth tearing.",
    "2": "Staff blows on brick, torch guttering, boots on packed earth, a bar dropping.",
}
MUSIC = {
    "1": "Low drum pulse under rising strings, no melody while blades are drawn.",
    "2": "Drums double tempo, strings stab on each strike, cutoff when the gate shuts.",
}


def fill(model):
    """把判断位写进骨架（只碰契约字段，不动 `_context` / 分段）。"""
    for no, values in SHOTS.items():
        slot = model["shots"].setdefault(str(no), shot_contract.empty_slots())
        slot.update(values)
    for key in ("summary", "sound", "music"):
        table = {"summary": SUMMARY, "sound": SOUND, "music": MUSIC}[key]
        model[key] = dict(table)
    return model


def verify(model):
    """填完立刻复查：契约合规 / preflight 零 FAIL / render 能过。任何一条不满足就抛。"""
    shots, _place, err = build_h3.collect_shots(PROJECT, EP)
    if err:
        raise SystemExit("剧本读不出：%s" % err)
    wiring, order = build_h3.parse_wiring(PROJECT)
    groups, notes, err = build_h3.plan_groups(
        shots, model.get("segments"), video_model.read_video_model(PROJECT))
    if err:
        raise SystemExit("分段失败：%s" % err)
    bad = []
    for gi, group in enumerate(groups, 1):
        for si, s in enumerate(group, 1):
            shot = model["shots"].get(str(s["no"]))
            code = build_h3.resolve_code((shot or {}).get("subject"), wiring, order)
            person = None if not code else not code.startswith(("SCN", "PRP"))
            for level, msg in shot_contract.shot_issues(
                    s["no"], shot, s["facts"], seg_last=(si == len(group)), person=person):
                if level == "FAIL":
                    bad.append("[段 %d] %s" % (gi, msg))
    if bad:
        raise SystemExit("契约不合规：\n  " + "\n  ".join(bad))
    fails = [d for d in drama_core.preflight(PROJECT, EP, model.get("segments"),
                                             auto_stub=False) if d["level"] == "FAIL"]
    if fails:
        raise SystemExit("preflight 有 FAIL：\n  " + "\n  ".join(d["message"] for d in fails))
    text, _notes, rerr = build_h3.render(PROJECT, EP, allow_write=False)
    if rerr:
        raise SystemExit("render 装配失败：%s" % rerr)


def write_episode_plan():
    """写出本夹具的分集计划（单集 60 秒）。

    这一集是旧口径稿；`drama_core.preflight` 在 `target_seconds=None` 时先读项目自身的
    `episode_plan.json` 解析该集 target，拿不到才回退默认 90 秒。夹具缺这个文件时，
    60 秒口径的旧稿会被 78~120 秒窗口误判，因此计划文件属于夹具的一部分，
    必须由生成脚本一起产出（幂等覆盖）。
    """
    plan = {
        "schema_version": 2,
        "plan_id": "plan-combat-group-legacy-60",
        "revision": 1,
        "status": "ready",
        "target_seconds": 60,
        "episode_count": 1,
        "episodes": [{"ep": EP, "episode_id": "EP-%03d" % EP,
                      "title": "群战稿", "target_seconds": 60}],
    }
    path = os.path.join(PROJECT, "episode_plan.json")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
    return path


def main():
    # 夹具是**生成物**不是用户稿：每次都按当前剧本重出骨架，`_context` 里的事实位才不会
    # 跟着剧本漂。判断位随后由 SHOTS 一次填满——这是唯一一次「人写」的创作内容。
    write_episode_plan()
    # scaffold 只传 segments、不传 target：preflight 会按刚写好的计划取 60 秒口径，
    # 与生产链路（`episode_target_seconds` → `scaffold_model`）同一条路。
    path, err, _note = drama_core.scaffold_model(PROJECT, EP, segments=SEGMENTS, force=True)
    if err:
        raise SystemExit("scaffold 失败：%s" % err)
    mp = path
    with open(mp, encoding="utf-8") as f:
        model = json.load(f)
    model["segments"] = SEGMENTS
    fill(model)
    # 先落盘再复查：`preflight` / `render` 都从 model/ep-NNN.json 读契约（唯一真源），
    # 只改内存不写盘等于拿空骨架自检，报出来的 110 条缺位是假失败。
    with open(mp, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(model, ensure_ascii=False, indent=2) + "\n")
    verify(model)
    print("✓ 夹具契约已生成：%s（%d 段 / %d 镜 / 零 FAIL）"
          % (os.path.relpath(mp, _ROOT), len(SEGMENTS), len(SHOTS)))


if __name__ == "__main__":
    main()