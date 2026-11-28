#!/usr/bin/env python3
"""tts_budget.py — 台词 TTS 时长精算与镜头时长推荐器（纯标准库）

解决痛点：
单纯按字数算时长会让切镜吃字；这里统一用实测语速均值（含停顿）做规划。

计算模型：
- 基础语速：模块内常量 `TTS_SPEECH_RATE = 4.50`（实测 CosyVoice2 alex = 4.50 字/秒，
  该均值已包含标点停顿，因此不再单独叠加停顿秒数；TTS 实测朗读语速与剧本字数
  折算率 `chapter_budget.SPEECH_RATE` = 5.6 语义不同，不得混用）
- 安全呼吸窗（Breath Buffer）：每个镜头末尾必须留 0.5 秒安全期，防切镜吃音

用法：
    python tts_budget.py --line "签了它……我们两清！"
    python tts_budget.py --line "三年前的事，一个字都不许改。" --shot-dur 4.0
    python tts_budget.py --self-test
"""

import argparse
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# TTS 实测朗读语速（CosyVoice2 alex，含标点停顿）。刻意不引 chapter_budget.SPEECH_RATE
# （5.6 是剧本字数折算率），两个口径语义不同，混用会失真 TTS 时长估算。
TTS_SPEECH_RATE = 4.50
BASE_RATE_CHARS_PER_SEC = TTS_SPEECH_RATE
BREATH_BUFFER_SEC = 0.5        # 镜头尾部呼吸余量


def calculate_tts_duration(line):
    """
    精算单句台词的 TTS 耗时与建议镜头长度
    """
    clean_line = re.sub(r"\s+", "", line)

    # 纯文字字数（剔除标点）
    pure_words = re.sub(r"[，、；。！？\.\!\?…—,;\"'“”「」『』]", "", clean_line)
    char_count = len(pure_words)

    # 基础朗读耗时
    speaking_sec = char_count / BASE_RATE_CHARS_PER_SEC

    # 标点停顿不再二次叠加：4.50 字/秒的实测均值本身已包含停顿
    pause_sec = 0.0
    total_audio_sec = round(speaking_sec + pause_sec, 2)

    # 推荐镜头时长 (配音时长 + 呼吸缓冲，向上取 0.5 秒步长)
    recommended_shot_sec = round(total_audio_sec + BREATH_BUFFER_SEC, 1)

    return {
        "raw_line": line,
        "char_count": char_count,
        "pure_speaking_seconds": round(speaking_sec, 2),
        "pause_seconds": round(pause_sec, 2),
        "total_tts_seconds": total_audio_sec,
        "recommended_shot_duration": recommended_shot_sec
    }


def check_shot_fit(line, shot_duration):
    """检查台词是否能塞进指定时长的镜头"""
    res = calculate_tts_duration(line)
    audio_dur = res["total_tts_seconds"]
    diff = round(shot_duration - audio_dur, 2)

    is_fit = diff >= 0
    is_safe = diff >= BREATH_BUFFER_SEC

    status = "OK" if is_safe else ("TIGHT" if is_fit else "OVERFLOW")
    message = (
        f"时间充裕（余量 {diff}s）" if is_safe else
        (f"时间紧绷（仅余 {diff}s，易吞字）" if is_fit else f"台词超时！超出了 {abs(diff)}s，切镜必吃字！")
    )

    return {
        "status": status,
        "is_safe": is_safe,
        "message": message,
        "tts_details": res
    }


def cmd_selftest():
    line = "三年前的事，一个字都不许改。"
    res = calculate_tts_duration(line)
    # 12 个可念字符 / 4.50 ≈ 2.67 秒（旧断言按 3.5 字/秒 + 停顿写的，随语速校准更新）
    assert res["char_count"] == 12, res["char_count"]
    assert res["total_tts_seconds"] == round(12 / 4.5, 2), res["total_tts_seconds"]
    
    check_fit = check_shot_fit(line, 5.0)
    assert check_fit["is_safe"] is True, "5 秒镜头应当能充裕装下该台词"

    check_overflow = check_shot_fit("签了这纸婚书，从今往后你我两家再无半点瓜葛，生死各安天命！", 2.0)
    assert check_overflow["status"] == "OVERFLOW", "2 秒长台词应报溢出"
    print("✓ tts_budget.py 自检全部通过！")
    return 0


def main():
    parser = argparse.ArgumentParser(description="台词 TTS 时长精算与镜头时长推荐器")
    parser.add_argument("--line", help="台词文本")
    parser.add_argument("--shot-dur", type=float, help="当前镜头分配的时长(秒)")
    parser.add_argument("--self-test", action="store_true", help="自检")
    args = parser.parse_args()

    if args.self_test:
        return cmd_selftest()

    if not args.line:
        parser.print_help()
        return 2

    if args.shot_dur is not None:
        check = check_shot_fit(args.line, args.shot_dur)
        d = check["tts_details"]
        print(f"台词: 「{args.line}」")
        print(f"字数: {d['char_count']} 字 | 预计配音耗时: {d['total_tts_seconds']}s (纯朗读 {d['pure_speaking_seconds']}s + 停顿 {d['pause_seconds']}s)")
        print(f"镜头分配: {args.shot_dur}s ➔ 状态: [{check['status']}] {check['message']}")
        if not check["is_safe"]:
            print(f"💡 建议镜头时长调整为: ≥ {d['recommended_shot_duration']}s")
    else:
        d = calculate_tts_duration(args.line)
        print(f"台词: 「{args.line}」")
        print(f"字数: {d['char_count']} 字")
        print(f"预计配音时长: {d['total_tts_seconds']}s (朗读 {d['pure_speaking_seconds']}s + 停顿 {d['pause_seconds']}s)")
        print(f"💡 推荐镜头保底时长: ≥ {d['recommended_shot_duration']}s (含 {BREATH_BUFFER_SEC}s 呼吸窗)")

    return 0
