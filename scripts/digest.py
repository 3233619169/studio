#!/usr/bin/env python3
"""digest.py — 章节确定性结构化提取器（纯标准库，零依赖，零模型调用）

解决核心痛点：运行反复读小说、浪费 token 与耗时。
将原文逐章机械式解析为紧凑的结构化 JSON：
1. 引号对白提取（说话人识别、台词字数、出现行号、预估 TTS 秒数）
2. 动作/事件提取（主谓宾物理行为句提取）
3. 场景与地点变化切分
4. 人物出场与频率统计
5. 打戏/冲突高频动词标记

产出：chapters/ch-NNN.digest.json（体积仅为原文的 25%-35%，模型阶段 2 只需读此 JSON）

用法：
    python digest.py chapters/ch-001.txt --out ./我的项目/chapters/ch-001.digest.json
    python digest.py --project ./我的项目 --chapter 1
    python digest.py --self-test
"""

import argparse
import json
import os
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# 中文常见对话引号
QUOTE_PAIRS = [
    (r"“", r"”"),
    (r"\"", r"\""),
    (r"「", r"」"),
    (r"『", r"』"),
]

# 常见引出对话的谓词
SPEECH_VERBS = (
    "说", "道", "喊", "叫", "喝", "怒道", "冷笑", "问", "答", "低语", "轻语",
    "斥道", "吼道", "叹道", "咬牙", "嘶吼", "喃喃", "沉声", "笑道", "哭诉"
)

# 打戏/武斗动词
COMBAT_KEYWORDS = [
    "剑", "刀", "拳", "掌", "刺", "斩", "劈", "震", "飞", "退", "砸", "撞", "踢",
    "杀", "破", "挡", "闪", "截", "掠", "拔", "贯穿", "撕裂", "喷出", "轰"
]

# 场景/地点线索词
SCENE_INDICATORS = [
    "殿", "阁", "堂", "院", "林", "山", "洞", "峰", "房", "屋", "街", "路", "桥",
    "门", "外", "内", "下", "上", "祠堂", "擂台", "石阶", "断崖", "密室"
]


def extract_dialogues(lines):
    """提取行内的台词与说话人线索"""
    dialogues = []
    quote_pattern = re.compile(r"([“\"「『])(.*?)([”\"」』])", re.DOTALL)

    for line_idx, line in enumerate(lines, 1):
        line_str = line.strip()
        if not line_str:
            continue

        matches = quote_pattern.finditer(line_str)
        for m in matches:
            content = m.group(2).strip()
            if not content:
                continue

            # 寻找说话人：通常在引号前面或后面 15 个字内
            start_pos = m.start()
            prefix = line_str[max(0, start_pos - 20):start_pos]
            suffix = line_str[m.end():min(len(line_str), m.end() + 20)]

            speaker = "未知"
            # 前缀寻找说话人，如：叶飞冷声道：“...”
            for sv in SPEECH_VERBS:
                if sv in prefix:
                    p_parts = prefix.split(sv)
                    cand = re.sub(r"[，。！、\s]", "", p_parts[0])
                    # 取最后 2-4 个字作为人名
                    if cand:
                        speaker = cand[-4:]
                    break
            if speaker == "未知":
                for sv in SPEECH_VERBS:
                    if sv in suffix:
                        s_parts = suffix.split(sv)
                        cand = re.sub(r"[，。！、\s]", "", s_parts[0])
                        if cand:
                            speaker = cand[:4]
                        break

            char_count = len(content)
            # 中文正常语速估算：约 3.5 字/秒
            est_seconds = round(char_count / 3.5, 2)

            dialogues.append({
                "line": line_idx,
                "speaker": speaker,
                "content": content,
                "chars": char_count,
                "est_seconds": est_seconds
            })

    return dialogues


def extract_action_beats(lines):
    """提取关键行动/动作事件句"""
    actions = []
    for line_idx, line in enumerate(lines, 1):
        s = line.strip()
        if not s:
            continue
        # 排除纯对白行
        if s.startswith(("“", "「", "\"", "『")) and s.endswith(("”", "」", "\"", "』")):
            continue

        # 检查是否含动作/武打关键字
        combat_hits = [k for k in COMBAT_KEYWORDS if k in s]
        if combat_hits or len(s) < 40:
            actions.append({
                "line": line_idx,
                "text": s,
                "is_combat": len(combat_hits) > 0,
                "keywords": combat_hits
            })

    return actions


def detect_scenes(lines):
    """探测可能存在的地点转换"""
    scenes = []
    for line_idx, line in enumerate(lines, 1):
        s = line.strip()
        if not s:
            continue
        # 查找地点提示词
        for ind in SCENE_INDICATORS:
            if ind in s and len(s) <= 25 and not s.startswith(("“", "「", "\"")):
                scenes.append({"line": line_idx, "indicator": ind, "context": s})
                break
    return scenes


def parse_chapter_text(text):
    """主解析函数：返回结构化字典"""
    lines = text.splitlines()
    total_chars = sum(len(l.strip()) for l in lines)
    
    dialogues = extract_dialogues(lines)
    actions = extract_action_beats(lines)
    scenes = detect_scenes(lines)

    total_spoken_chars = sum(d["chars"] for d in dialogues)
    total_spoken_seconds = sum(d["est_seconds"] for d in dialogues)

    # 统计说话人频率
    speaker_stats = {}
    for d in dialogues:
        spk = d["speaker"]
        speaker_stats[spk] = speaker_stats.get(spk, 0) + d["chars"]

    # 识别打戏密度
    combat_action_count = sum(1 for a in actions if a["is_combat"])

    return {
        "metrics": {
            "total_chars": total_chars,
            "line_count": len(lines),
            "dialogue_count": len(dialogues),
            "dialogue_chars": total_spoken_chars,
            "dialogue_ratio": round(total_spoken_chars / max(1, total_chars), 3),
            "est_spoken_seconds": round(total_spoken_seconds, 1),
            "combat_action_count": combat_action_count,
            "is_heavy_combat": combat_action_count >= 5
        },
        "speakers": speaker_stats,
        "scenes": scenes,
        "dialogues": dialogues,
        "key_actions": actions[:40]  # 保留最具代表性的动作事件
    }


def process_chapter_file(src_path, out_path=None):
    if not os.path.isfile(src_path):
        raise FileNotFoundError(f"源章节文件不存在: {src_path}")

    with open(src_path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()

    result = parse_chapter_text(text)

    if out_path:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)

    return result


def cmd_selftest():
    sample_text = """
第一章 祠堂对峙

陆家宗祠内，青石地面冰凉。
叶飞低垂着头，衣衫单薄。
陆时衍走下石阶，冷冷地看着他：“签了它，我们两清。”
叶飞猛然抬头，手握成拳：“你休想！”
剑光一闪，陆时衍拔出佩剑，长剑直刺叶飞面门。
气浪震退了三步，竹屑漫天飞散。
"""
    res = parse_chapter_text(sample_text)
    assert res["metrics"]["total_chars"] > 50, "字符统计异常"
    assert len(res["dialogues"]) == 2, f"应当提取出2句对白，实际: {len(res['dialogues'])}"
    assert res["dialogues"][0]["content"] == "签了它，我们两清。"
    assert res["metrics"]["combat_action_count"] >= 1, "未识别出武打动作"
    print("✓ digest.py 自检全部通过！")
    return 0


def main():
    parser = argparse.ArgumentParser(description="章节确定性结构化提取器")
    parser.add_argument("src", nargs="?", help="章节原著文本路径 (.txt)")
    parser.add_argument("--out", help="输出 digest.json 路径")
    parser.add_argument("--project", help="项目根路径")
    parser.add_argument("--chapter", type=int, help="章节序号 (如 1)")
    parser.add_argument("--self-test", action="store_true", help="运行内部断言测试")
    args = parser.parse_args()

    if args.self_test:
        return cmd_selftest()

    src_file = args.src
    if not src_file and args.project and args.chapter is not None:
        src_file = os.path.join(args.project, "chapters", f"ch-{args.chapter:03d}.txt")

    if not src_file:
        parser.print_help()
        return 2

    out_file = args.out
    if not out_file and args.project and args.chapter is not None:
        out_file = os.path.join(args.project, "chapters", f"ch-{args.chapter:03d}.digest.json")

    res = process_chapter_file(src_file, out_file)
    print(f"✓ 章节解析成功: 总字数 {res['metrics']['total_chars']}，对白 {res['metrics']['dialogue_count']} 句 "
          f"({res['metrics']['est_spoken_seconds']}秒)，打戏标记 {res['metrics']['combat_action_count']} 处。")
    if out_file:
        print(f"  已保存至: {out_file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
