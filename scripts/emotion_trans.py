#!/usr/bin/env python3
"""emotion_trans.py — FACS 生理微表情与表演物理化转译引擎（纯标准库）

工业级原理（影视工业微表情规范）：
视频模型（MiniMax H3 / Seedance / Kling 等）无法理解“愤怒”、“冷笑”、“悲伤”等抽象形容词，
此类词汇会导致模型输出呆滞面孔（面瘫）。
本脚本基于 FACS (Facial Action Coding System) 动作单元与生理动力学，
将抽象情绪转化为高保真、可物理拍摄的英文动作与微表情描述。

涵盖核心情绪单元：
- 冷笑/蔑视 (AU12/AU14): 单侧嘴角挑起、下眼睑微缩、下巴微扬
- 压抑怒火 (AU4/AU24): 眉心深锁、下颌咬肌收紧、鼻翼微张、呼吸急促
- 惊骇/震悚 (AU1/AU2/AU5/AU26): 瞳孔收缩、眼眶张大、呼吸骤停、咽喉微动
- 哀戚/绝望 (AU1/AU4/AU15): 眉头向上蹙起、眼眶泛红湿润、视线无焦点下垂
- 阴鸷/算计 (AU7/AU9): 视线微斜、双目微眯、嘴角紧抿、下颌内收

对外只暴露两个查询函数（**只给改写建议，不改稿**）：
- `query_facs(text)` → 命中的 FACS 词与肌肉级中文描述；
- `find_vague(text)` → 神态位里的空泛结果词及其建议改写。
`quality_score.check_acting()` 用它们出 WARN 建议；本模块不写任何文件。

用法：
    python emotion_trans.py --text "陆时衍冷笑一声，眼中满是愤怒"
    python emotion_trans.py --self-test
"""

import argparse
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# FACS 映射知识库
FACS_MAP = [
    {
        "patterns": [r"冷笑", r"嗤笑", r"讥笑", r"嘲笑", r"不屑", r"轻蔑", r"嘲弄",
                     r"邪魅", r"得意"],
        "zh_desc": "一侧嘴角短促上挑5毫米，下眼睑轻微收紧，下颌微扬，带着居高临下的审视",
        "en_action": "a subtle unilateral sneer twitching the corner of the lip upward, lower eyelids slightly tightening, chin tilting up with cold dismissive gaze"
    },
    {
        "patterns": [r"愤怒", r"暴怒", r"怒目", r"咬牙", r"怒视", r"怒火",
                     r"生气", r"发怒", r"恼火", r"恶狠", r"恨意", r"怨毒", r"悲愤"],
        "zh_desc": "双眉紧压深锁，下颌咬肌凸起硬结，鼻翼轻张，胸口剧烈起伏一拍",
        "en_action": "brows knit sharply downward, masseter muscle tensing visibly along the jawline, nostrils flaring slightly, chest heaving with contained breath"
    },
    {
        "patterns": [r"震惊", r"惊骇", r"大惊", r"错愕", r"骇然", r"不可置信"],
        "zh_desc": "瞳孔骤然微缩，双眼蓦地睁大，喉结滚动一下，身体本能微滞半拍",
        "en_action": "pupils contracting sharply, eyes widening in shock, Adam's apple bobbing involuntarily, freezing in place for half a beat"
    },
    {
        "patterns": [r"悲伤", r"痛苦", r"绝望", r"眼眶通红", r"哽咽", r"凄凉",
                     r"哀伤", r"苦涩"],
        "zh_desc": "眉头中央向上蹙起，眼眶湿润泛出水光，视线低垂颤动，下唇紧抿以克制发颤",
        "en_action": "inner brows pulling upward together in distress, moisture gathering along the lower eyelid, trembling downward gaze, lips pressed tightly against quivering"
    },
    {
        "patterns": [r"阴险", r"杀意", r"杀气", r"狠毒", r"凶狠", r"算计", r"沉鹜",
                     r"森冷", r"阴沉"],
        "zh_desc": "双眼微眯成狭缝，目光阴沉锁定对方脖颈，呼吸极为缓慢平缓，嘴角毫无波澜",
        "en_action": "eyes narrowing into cold slits, dead gaze locked steadily onto the opponent, unhurried shallow breathing with completely flat lips"
    },
    {
        "patterns": [r"慌张", r"心虚", r"害怕", r"恐惧", r"惊恐", r"颤抖", r"紧张"],
        "zh_desc": "视线在对方与侧面之间快速游移两次，手指不自觉收紧，脚跟微向后撤半分",
        "en_action": "eyes darting rapidly between the opponent and the exit twice, fingers clenching defensively, weight shifting subtly onto the back heel"
    },
    {
        "patterns": [r"坚定", r"决绝", r"刚毅", r"无畏", r"冷酷", r"冷漠", r"凌厉"],
        "zh_desc": "下颌骨线条如刀刻般绷紧，双眼直视镜头毫无眨动，身形如古松立定",
        "en_action": "jawline set firmly like chiseled stone, eyes staring forward unblinking with rigid intensity, posture locked with absolute stability"
    },
    {
        "patterns": [r"开心", r"高兴", r"喜悦", r"欣慰", r"兴奋", r"激动", r"笑意"],
        "zh_desc": "眼尾先眯起挤出细纹，嘴角随之对称上扬，笑意先到眼再到嘴",
        "en_action": "eyes crinkling at the outer corners first, mouth corners lifting naturally after, a smile that reaches the eyes"
    }
]

# 空泛结果词：写的是「情绪结论」，不是可拍信号。视频模型拿到它们只会给一张通用脸，
# 所以判据要求换成本文件 FACS_MAP 的肌肉级描述（只建议，不改稿）。
# 刻意不放「咬牙 / 怒目 / 眼眶通红 / 颤抖」：它们已经是可见的肌肉/身体信号。
VAGUE_TERMS = (
    "开心", "高兴", "快乐", "难过", "悲伤", "伤心", "痛苦", "绝望", "愤怒", "生气",
    "发怒", "暴怒", "怒火", "恼火", "冷漠", "冷淡", "邪魅", "邪气", "阴险", "狠毒",
    "凶狠", "恶狠", "冷笑", "讥笑", "嘲笑", "嗤笑", "不屑", "轻蔑", "嘲弄", "得意",
    "嚣张", "紧张", "慌张", "心虚", "害怕", "恐惧", "惊恐", "震惊", "惊骇", "骇然",
    "错愕", "大惊", "深情", "暧昧", "复杂", "无奈", "尴尬", "疑惑", "困惑", "兴奋",
    "激动", "怨毒", "阴沉", "凌厉", "悲愤", "哀伤", "凄凉", "苦涩", "恨意", "杀气",
    "杀意",
)
_VAGUE_FALLBACK = "换成眉/眼/颧颊/嘴下颌四区之一的肌肉动作，或写明明确目光落点"


def query_facs(text):
    """公共查询：文本命中的 FACS 情绪单元 → [{term, zh, en}]。

    只读、无副作用；供 `quality_score.check_acting()` 出「建议改写」。
    没有命中时返回空列表（不返回兜底描述——兜底只属于 `translate_emotions`）。
    """
    out, seen = [], set()
    for item in FACS_MAP:
        for p in item["patterns"]:
            m = re.search(p, text or "")
            if m and m.group(0) not in seen:
                seen.add(m.group(0))
                out.append({"term": m.group(0), "zh": item["zh_desc"],
                            "en": item["en_action"]})
                break
    return out


def find_vague(text, terms=None):
    """神态位里的空泛结果词 → [(term, 建议改写)]，按原文出现顺序、去重。

    有 FACS 映射的给出肌肉级中文描述；没有的给四区兜底骨架。
    `terms` 允许调用方并入剧本层已有的词表（`check_script.EMOTION_WORDS` /
    `VAGUE_TONE_WORDS`），避免同一个词在两层各维护一份。
    本函数只给建议，**不改稿**。
    """
    text = text or ""
    hits = []
    for term in (terms or VAGUE_TERMS):
        pos = text.find(term)
        if pos < 0:
            continue
        facs = query_facs(term)
        sug = facs[0]["zh"] if facs and facs[0]["term"] == term else _VAGUE_FALLBACK
        hits.append((pos, term, sug))
    out = []
    for _pos, term, sug in sorted(hits):
        if term not in [t for t, _s in out]:
            out.append((term, sug))
    return out


def translate_emotions(chinese_text):
    """将文本中的抽象情绪翻译为 FACS 生理微表情"""
    matched_zh = []
    matched_en = []

    for item in FACS_MAP:
        for p in item["patterns"]:
            if re.search(p, chinese_text):
                matched_zh.append(item["zh_desc"])
                matched_en.append(item["en_action"])
                break

    if not matched_zh:
        matched_zh.append("面部轮廓沉静，眼神聚焦，呼吸节奏平稳")
        matched_en.append("composed facial expression, steady focused gaze, measured breathing")

    return {
        "source": chinese_text,
        "facs_zh": "；".join(matched_zh),
        "facs_en": ", ".join(matched_en)
    }


def cmd_selftest():
    test_1 = "陆时衍冷笑一声，面露不屑"
    res1 = translate_emotions(test_1)
    assert "嘴角" in res1["facs_zh"]
    assert "sneer" in res1["facs_en"]

    test_2 = "叶飞心中无比愤怒与震惊"
    res2 = translate_emotions(test_2)
    assert "咬肌" in res2["facs_zh"]
    assert "pupils" in res2["facs_en"]

    # —— 公共查询：命中情绪词给肌肉级建议（只建议，不改稿）——
    hits = query_facs("他冷笑一声，眼中满是愤怒")
    terms = [h["term"] for h in hits]
    assert terms == ["冷笑", "愤怒"], terms
    assert "嘴角" in hits[0]["zh"] and "咬肌" in hits[1]["zh"], hits
    assert not query_facs("他站在门口"), "没有情绪词时不该编造命中"

    # —— 空泛结果词：命中即给改写建议 ——
    vague = find_vague("她冷笑一声，慢慢靠过来")
    assert vague and vague[0][0] == "冷笑", vague
    assert "嘴角" in vague[0][1], vague
    vague = find_vague("他愤怒地把杯子放下")
    assert vague and vague[0][0] == "愤怒", vague
    assert "咬肌" in vague[0][1], vague
    # 已经是肌肉级描述 → 不报空泛
    assert not find_vague("他嘴角下压、下颌绷紧地说"), "肌肉级描述不该判成空泛"
    # 多个空泛词按原文出现顺序返回，且不重复
    vague = find_vague("先高兴，后愤怒，最后还是高兴")
    assert [t for t, _s in vague] == ["高兴", "愤怒"], vague

    print("✓ emotion_trans.py 自检全部通过（FACS 转译 + query_facs + find_vague）！")
    return 0


def main():
    parser = argparse.ArgumentParser(description="FACS 生理微表情与动作解构引擎")
    parser.add_argument("--text", help="包含情绪描写的中文文本")
    parser.add_argument("--self-test", action="store_true", help="运行自检")
    args = parser.parse_args()

    if args.self_test:
        return cmd_selftest()

    if not args.text:
        parser.print_help()
        return 2

    res = translate_emotions(args.text)
    print("=== 原文情绪 ===")
    print(res["source"])
    print("\n=== FACS 物理微表情 (中文) ===")
    print(res["facs_zh"])
    print("\n=== Video Model Micro-Action (English) ===")
    print(res["facs_en"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
