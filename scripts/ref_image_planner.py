#!/usr/bin/env python3
"""ref_image_planner.py — MiniMax H3 参考图槽位分配器（给人对着排的清单，纯标准库）

注意：本模块**没有自动消费方**。产物侧真正决定投喂哪几张的是 `build_h3.segment_subjects`
按 `check_h3.IMG_MAX` 裁出来的主体表 + 接线单「② 每段投喂清单」。这里只是把同一套预算
排成一张人能读的表，所以额度一律**引用** `check_h3.IMG_MAX`，不再自己写一遍数字。

分配策略（优先级从高到低，与 `prompt_rules.CLOSEUP_RULE` 同向）：
1. 段间末帧锚点 (Previous Last Frame, 跨段连贯核心, 占1槽)
2. 核心主角母图 (CHR Main Mother, 3:4)
3. 当前场景母版 (SCN Master, 16:9)
4. 常驻配角母图 (CHR Secondary Mother, 3:4)
5. 核心叙事道具 (PRP Master, 1:1)
6. **五官特写 (CHR Closeup, 1:1) 排在最后**：它是同一个主体的第二张参考图，
   多一张就少一个主体；只有本段主体表排完仍有空槽、且调用方点名这个人在本段
   确实有近景/特写档镜头（`closeup_eligible`）才追加。
7. 超出额度：次要配角/道具自动降级为文字描述 (Prompt Text Only)

用法：
    python ref_image_planner.py --chars "叶飞,陆时衍,护卫甲" --scene "陆家宗祠" --has-prev-frame
    python ref_image_planner.py --self-test
"""

import argparse
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import check_h3                              # noqa: E402
import prompt_rules                          # noqa: E402

MAX_IMAGES_PER_SEGMENT = check_h3.IMG_MAX    # 额度只有一个真源，别在这里重述


def plan_reference_images(characters, scene=None, props=None, has_prev_frame=False,
                          priority_chars=None, closeup_eligible=None):
    """按 `check_h3.IMG_MAX` 预算排槽。

    `closeup_eligible`：本段**确有近景/特写档镜头**的角色名集合。默认空——
    没有这个证据就不该花槽去锁一张已经锁过的脸（`prompt_rules.CLOSEUP_RULE`）。
    """
    if props is None:
        props = []
    if priority_chars is None:
        priority_chars = characters[:1] if characters else []
    eligible = set(closeup_eligible or [])

    slots = []
    text_downgrades = []

    def _add(item):
        if len(slots) < MAX_IMAGES_PER_SEGMENT:
            slots.append(dict(item, slot=len(slots) + 1))
            return True
        return False

    # 1. 上段末帧锚点
    if has_prev_frame:
        _add({"type": "FRAME_ANCHOR", "name": "上一段末帧图",
              "role": "reference_image", "note": "锁定跨段光影、站位与服饰基准"})

    # 2. 主角母图 → 场景母版 → 配角母图 → 道具：每个槽先给"这段真的在画的那个东西"
    for c in characters:
        if c in priority_chars:
            if not _add({"type": "CHR_MOTHER", "name": f"{c} (母图)",
                         "aspect": "3:4", "note": "锁身形与基础服制"}):
                text_downgrades.append(f"主角「{c}」降级为提示词文字描述")

    if scene and not _add({"type": "SCN_MASTER", "name": f"{scene} (母版)",
                           "aspect": "16:9", "note": "锁空间透视与固定陈设"}):
        text_downgrades.append(f"场景「{scene}」降级为提示词文字描述")

    for c in characters:
        if c not in priority_chars:
            if not _add({"type": "CHR_MOTHER", "name": f"{c} (母图)",
                         "aspect": "3:4", "note": "配角身份锁定"}):
                text_downgrades.append(f"角色「{c}」降级为提示词文字描述")

    for p in props:
        if not _add({"type": "PRP_MASTER", "name": f"{p} (道具图)",
                     "aspect": "1:1", "note": "道具形制锁定"}):
            text_downgrades.append(f"道具「{p}」降级为提示词文字描述")

    # 3. 五官特写：主体表排完还剩空槽才追加，且只追加"这段真的拍到脸"的人
    for c in characters:
        if c in eligible and len(slots) < MAX_IMAGES_PER_SEGMENT:
            _add({"type": "CHR_CLOSEUP", "name": f"{c} (五官特写)",
                  "aspect": "1:1", "note": "锁面部与微表情（预算内追加的第二张参考图）"})
        elif c in eligible:
            text_downgrades.append(f"「{c}」的五官特写不追加：额度已被主体占满（{prompt_rules.NO_SEED_FACT}，同 seed 那条路不存在）")

    return {
        "total_images": len(slots),
        "limit": MAX_IMAGES_PER_SEGMENT,
        "slots": slots,
        "downgrades": text_downgrades
    }


def cmd_selftest():
    chars = ["叶飞", "陆时衍", "族老A", "族老B", "侍从甲", "侍从乙"]
    props = ["婚书", "古玉", "佩剑"]
    plan = plan_reference_images(chars, scene="宗祠", props=props, has_prev_frame=True,
                                 priority_chars=["叶飞"])
    assert plan["total_images"] <= MAX_IMAGES_PER_SEGMENT, f"槽位超出上限: {plan['total_images']}"
    assert len(plan["downgrades"]) > 0, "多实体时未发生降级"
    assert plan["slots"][0]["type"] == "FRAME_ANCHOR", "首槽非帧锚"
    # 反例 1：没给「这段拍到脸」的证据，就不许出现第二张同一张脸的参考图
    tight = plan_reference_images(chars, scene="宗祠", props=props, has_prev_frame=True,
                                  priority_chars=["叶飞"])
    assert not [s for s in tight["slots"] if s["type"] == "CHR_CLOSEUP"], \
        "默认就发五官特写：它把主角母图/场景/配角/道具全占满才轮到锁脸，顺序错了"
    assert [s["type"] for s in tight["slots"]][:4] == \
        ["FRAME_ANCHOR", "CHR_MOTHER", "SCN_MASTER", "CHR_MOTHER"], tight["slots"]
    # 反例 2：人少槽多 + 点名有特写 → 才追加
    room = plan_reference_images(["叶飞"], scene="宗祠", has_prev_frame=False,
                                 priority_chars=["叶飞"], closeup_eligible=["叶飞"])
    kinds = [s["type"] for s in room["slots"]]
    assert kinds == ["CHR_MOTHER", "SCN_MASTER", "CHR_CLOSEUP"], kinds
    # 反例 3：额度刚好被主体占满时，特写必须让位（不许挤掉别的主体去锁第二张脸）
    _saved = MAX_IMAGES_PER_SEGMENT
    try:
        globals()["MAX_IMAGES_PER_SEGMENT"] = 4   # 帧锚 + 3 个主体 = 满载
        full = plan_reference_images(["叶飞", "陆时衍", "族老A"], scene=None,
                                     has_prev_frame=True, priority_chars=["叶飞"],
                                     closeup_eligible=["叶飞"])
        assert not [s for s in full["slots"] if s["type"] == "CHR_CLOSEUP"], full["slots"]
        assert any("五官特写不追加" in d for d in full["downgrades"]), full["downgrades"]
    finally:
        globals()["MAX_IMAGES_PER_SEGMENT"] = _saved
    print("✓ ref_image_planner.py 自检全部通过！（额度引用 check_h3.IMG_MAX / "
          "五官特写排最后且要有特写证据 / 满载时特写让位）")
    return 0


def main():
    parser = argparse.ArgumentParser(description="MiniMax H3 参考图槽位智能分配器")
    parser.add_argument("--chars", help="角色列表，逗号分隔 (如: 叶飞,陆时衍)")
    parser.add_argument("--scene", help="当前场景名")
    parser.add_argument("--props", help="道具列表，逗号分隔")
    parser.add_argument("--has-prev-frame", action="store_true", help="是否继承上一段末帧")
    parser.add_argument("--priority", help="高优先级主角名，逗号分隔")
    parser.add_argument("--closeup-eligible",
                        help="本段确有近景/特写档镜头的角色名，逗号分隔（不给就不追加五官特写）")
    parser.add_argument("--out", help="输出 json 路径")
    parser.add_argument("--self-test", action="store_true", help="自检")
    args = parser.parse_args()

    if args.self_test:
        return cmd_selftest()

    if not args.chars and not args.scene:
        parser.print_help()
        return 2

    chars = [c.strip() for c in (args.chars or "").split(",") if c.strip()]
    props = [p.strip() for p in (args.props or "").split(",") if p.strip()]
    priority = [p.strip() for p in (args.priority or "").split(",") if p.strip()] if args.priority else None
    eligible = [c.strip() for c in (args.closeup_eligible or "").split(",") if c.strip()]

    plan = plan_reference_images(chars, args.scene, props, args.has_prev_frame, priority, eligible)

    print(f"=== MiniMax H3 素材槽位分配方案 (共 {plan['total_images']}/{plan['limit']} 张) ===")
    for item in plan["slots"]:
        print(f"  Image {item['slot']} [{item['type']}]: {item['name']} -> {item['note']}")
    if plan["downgrades"]:
        print("\n⚠ 额度满载，自动转为文字锁降级项：")
        for d in plan["downgrades"]:
            print(f"  - {d}")

    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)

    return 0


if __name__ == "__main__":
    sys.exit(main())
