#!/usr/bin/env python3
"""token_budget.py — Token 预算与消耗预估分析器（纯标准库）

解决核心痛点：运行过程中上下文膨胀、重复阅读导致高额 token 浪费。
功能：
1. 预估小说章节输入及输出 Token 规模
2. 对比结构化提取前后节省的 Token
3. 统计全剧各集平均 Token 开销趋势

用法：
    python token_budget.py --project ./我的项目 --chapter 1
    python token_budget.py --self-test
"""

import argparse
import os
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def estimate_tokens(chinese_chars, english_words=0):
    """预估 Token 数量（中文汉字约 0.7~0.85 token/字，英文约 1.3 token/词）"""
    return int(chinese_chars * 0.8 + english_words * 1.3)


def analyze_chapter_budget(project_dir, chapter_no):
    ch_file = os.path.join(project_dir, "chapters", f"ch-{chapter_no:03d}.txt")
    digest_file = os.path.join(project_dir, "chapters", f"ch-{chapter_no:03d}.digest.json")

    if not os.path.isfile(ch_file):
        return None, f"未找到章节文件: {ch_file}"

    with open(ch_file, "r", encoding="utf-8", errors="replace") as f:
        raw_text = f.read()

    raw_len = len(raw_text)
    raw_tokens = estimate_tokens(raw_len)

    digest_len = 0
    digest_tokens = 0
    if os.path.isfile(digest_file):
        with open(digest_file, "r", encoding="utf-8", errors="replace") as f:
            digest_text = f.read()
        digest_len = len(digest_text)
        digest_tokens = estimate_tokens(digest_len)

    savings = max(0, raw_tokens - digest_tokens) if digest_len else 0
    savings_pct = (savings / max(1, raw_tokens)) * 100 if digest_len else 0.0

    return {
        "chapter": chapter_no,
        "raw_chars": raw_len,
        "raw_tokens_est": raw_tokens,
        "digest_chars": digest_len,
        "digest_tokens_est": digest_tokens,
        "saved_tokens_est": savings,
        "savings_percentage": round(savings_pct, 1)
    }, None


def cmd_selftest():
    tok = estimate_tokens(1000, 100)
    assert tok > 800, f"Token 估算偏离过大: {tok}"
    print("✓ token_budget.py 自检全部通过！")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Token 预算与消耗预估分析器")
    parser.add_argument("--project", help="项目根路径")
    parser.add_argument("--chapter", type=int, help="章节编号")
    parser.add_argument("--self-test", action="store_true", help="自检")
    args = parser.parse_args()

    if args.self_test:
        return cmd_selftest()

    if not args.project or args.chapter is None:
        parser.print_help()
        return 2

    res, err = analyze_chapter_budget(args.project, args.chapter)
    if err:
        print(f"✗ 错误: {err}")
        return 1

    print(f"=== 第 {args.chapter} 章 Token 消耗预算分析 ===")
    print(f"  - 原著全文字数: {res['raw_chars']} 字 (~{res['raw_tokens_est']} tokens)")
    if res['digest_chars'] > 0:
        print(f"  - 结构化摘要: {res['digest_chars']} 字 (~{res['digest_tokens_est']} tokens)")
        print(f"  - 每轮单步节省: ~{res['saved_tokens_est']} tokens ({res['savings_percentage']}%) 🚀")
    else:
        print("  - 提示: 尚未生成 digest.json，建议运行 `python scripts/digest.py` 进行预提取。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
