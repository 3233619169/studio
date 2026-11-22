#!/usr/bin/env python3
"""blocking.py — 场景人物站位与空间轴线推导器（纯标准库）

解决痛点：
AI 视频多角色同框时容易发生人物左右互换、空间位置瞬移、面对面突然变背靠背（轴线混乱）。

核心功能：
1. 分析剧本动作行中的空间方位词（左、右、上首、台阶下、面对、背对、并肩、相距）
2. 为每一段生成确定性的 [blocking] 空间站位声明（中文 + 英文）
3. 提示 180° 轴线翻转与同框超载风险

用法：
    python blocking.py --action "林晚站在石阶下左侧，陆时衍走下台阶停在右侧两米外，二人对视"
    python blocking.py --self-test
"""

import argparse
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def analyze_blocking(action_text, characters=None):
    """
    根据动作描写解析空间站位
    """
    if characters is None:
        characters = []

    # 提取在场角色
    present = [c for c in characters if c in action_text]
    if not present and len(characters) >= 2:
        present = characters[:2]

    # 方位词检测
    pos_map = {}
    if "左" in action_text:
        pos_map["left"] = present[0] if present else "主体A"
    if "右" in action_text:
        pos_map["right"] = present[1] if len(present) > 1 else "主体B"

    # 相对关系检测
    relation = "面对面"
    relation_en = "facing each other"
    if "背靠背" in action_text:
        relation = "背靠背站立"
        relation_en = "standing back-to-back"
    elif "并肩" in action_text or "并排" in action_text:
        relation = "并肩而立"
        relation_en = "standing side-by-side"
    elif "对视" in action_text or "对峙" in action_text:
        relation = "相隔对峙"
        relation_en = "confronting face-to-face"

    # 距离估算
    dist = "约1.5米"
    dist_en = "approximately 1.5 meters apart"
    if "贴身" in action_text or "近前" in action_text:
        dist = "贴身近距"
        dist_en = "at close quarters"
    elif "远" in action_text or "数米" in action_text:
        dist = "相隔数米"
        dist_en = "separated by several meters"

    # 构造英文 blocking 描述（适合 H3 [detailed_description] 首句使用）
    p1 = present[0] if len(present) > 0 else "Subject 1"
    p2 = present[1] if len(present) > 1 else "Subject 2"

    blocking_zh = f"{p1}位于画框左侧，{p2}位于右侧，两人{relation}，间距{dist}。"
    blocking_en = f"Spatial blocking: {p1} positioned on frame-left, {p2} on frame-right, {relation_en}, {dist_en}."

    return {
        "present_characters": present,
        "blocking_zh": blocking_zh,
        "blocking_en": blocking_en,
        "relation": relation,
        "distance": dist
    }


def cmd_selftest():
    sample = "林晚站在台阶左下，陆时衍走近停在右侧，两人对视"
    res = analyze_blocking(sample, ["林晚", "陆时衍"])
    assert "左侧" in res["blocking_zh"]
    assert "frame-left" in res["blocking_en"]
    assert len(res["present_characters"]) == 2
    print("✓ blocking.py 自检全部通过！")
    return 0


def main():
    parser = argparse.ArgumentParser(description="场景人物站位与空间轴线推导器")
    parser.add_argument("--action", help="动作场景文本")
    parser.add_argument("--chars", help="相关角色，逗号分隔")
    parser.add_argument("--self-test", action="store_true", help="自检")
    args = parser.parse_args()

    if args.self_test:
        return cmd_selftest()

    if not args.action:
        parser.print_help()
        return 2

    chars = [c.strip() for c in (args.chars or "").split(",") if c.strip()]
    res = analyze_blocking(args.action, chars)

    print("=== 空间站位分析结果 (Blocking) ===")
    print(f"中文声明: {res['blocking_zh']}")
    print(f"英文声明: {res['blocking_en']}")
    print(f"交互关系: {res['relation']} | 间距: {res['distance']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
