#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gate_criteria.py — 把门禁阈值导成一张**机器可读的判据表**

为什么需要它
------------
上一轮实测：写一集要读 13 次门禁源码才敢落笔（`check_script.py` 的台词占比
算法、`check_fidelity.py` 的引文校验、`check_delivery.py` 的资产匹配……）。
判据明明是**数值**（镜数下限、时长区间、字数带、占比区间），却只存在于
py 文件里——AI 只能靠读源码来问「这集要多少字」。

本脚本**直接 import 门禁模块的常量**（不是抄一份），所以：
  · 阈值永远是真的（改了门禁，这里跟着变，不会漂）
  · AI 跑一次就拿到全部判据，不用读源码

用法：
    python gate_criteria.py                    # 人读的判据表
    python gate_criteria.py --json             # 机器可读
    python gate_criteria.py --episode 1        # 附带本集该怎么填的提示
    python gate_criteria.py --self-test
"""

import argparse
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


def _load(mod_name):
    """import 门禁模块（它们 import drama_format，需要同目录在 sys.path）。"""
    import importlib
    return importlib.import_module(mod_name)


def collect(target_seconds=None):
    """从各门禁模块里把判据常量抠出来。全部是 import，不是抄写。

    ``target_seconds=None`` → 默认单集 90 秒。镜数下限 / 镜头时长合计 / 正文
    字数带 / 单集对白容量都按该集 target 派生（`check_script.shot_min_for` /
    `shot_total_range` / `shot_mode_chars_range`），不再把 60 秒基准值当成当前口径。
    台词占比是比例口径，不随时长变化。
    """
    cs = _load("check_script")
    cf = _load("check_fidelity")
    cd = _load("check_delivery")
    ch = _load("check_h3")
    fl = _load("drama_format")
    eb = _load("episode_budget")

    sec = eb.normalize_target_seconds(target_seconds)
    total_lo, total_hi = cs.shot_total_range(sec)
    mode_lo, mode_hi = cs.shot_mode_chars_range(sec)

    script = {
        "镜头数下限": cs.shot_min_for(sec),
        "单镜时长下限(秒)": cs.SHOT_SEC_MIN,
        "单镜时长上限(秒)": cs.SHOT_SEC_MAX,
        "全集时长下限(秒)": total_lo,
        "全集时长上限(秒)": total_hi,
        "单集标称秒数": sec,
        "正文字数下限": mode_lo,
        "正文字数上限": mode_hi,
        "台词秒数下限占比(文戏)": cs.SPEECH_MIN_RATIO,
        "台词秒数下限占比(打戏)": cs.SPEECH_MIN_RATIO_ACTION,
        "台词秒数上限占比": cs.SPEECH_MAX_RATIO,
        "对白语速(字/秒,门禁折算用)": cs.SPEECH_RATE,
        # 单镜台词语速上限与容差的唯一真源（preflight / 剧本机检 / 内容门 C7 共用）
        "单句台词语速上限(字/秒)": cs.CHARS_PER_SECOND_MAX,
        "台词时长容差(秒)": cs.DIALOGUE_TOLERANCE_SEC,
        "场景数上限": cs.DEFAULTS["max_scenes"],
        "单句台词字数上限": cs.DEFAULTS["max_line"],
        "首镜时长上限(秒)": cs.FIRST_SHOT_MAX,
        "同景别连用上限": cs.NEAR_RUN_MAX,
        "节奏单调阈值": cs.MONOTONY_RATIO,
    }
    fidelity = {
        "引文最短字数": cf.MIN_QUOTE,
        "事实类型": sorted(cf.FACT_TYPES),
        "事实保真档": sorted(cf.FIDELITY_MODES),
        "台词出处模式": sorted(cf.DIALOGUE_MODES),
        "台词来源类型": sorted(cf.SOURCE_TYPES),
        "补足项类型": sorted(cf.ADDITION_TYPES),
        "省略原因": sorted(cf.OMISSION_REASONS),
        "主要角色台词句数门槛": cd.MAIN_LINES,
    }
    h3 = {
        "单段时长下限(秒)": ch.SEG_MIN_DUR,
        "单段时长上限(秒)": ch.SEG_MAX_DUR,
        "段内镜数预算(秒下限,秒上限,镜数下限,镜数上限)": [list(x) for x in ch.SEG_SHOT_BUDGET],
        "图片上限": ch.IMG_MAX,
        "视频上限": ch.VIDEO_MAX,
        "音频上限": ch.AUDIO_MAX,
        "素材总数上限": ch.TOTAL_MAX,
        "单条提示词字符上限": ch.PROMPT_CHAR_CAP,
        "主体软上限": ch.SUBJECT_SOFT_CAP,
        "切镜动词白名单": list(ch.CUT_VERBS),
    }
    budget = {
        "对白语速(字/秒,行业口径)": eb.SPEECH_RATE,
        "单集标称秒数(行业口径)": sec,
        "对白占片长下限": eb.SPEECH_SHARE_LO,
        "对白占片长上限": eb.SPEECH_SHARE_HI,
        "单集对白容量下限(字)": round(sec * eb.SPEECH_SHARE_LO * eb.SPEECH_RATE),
        "单集对白容量上限(字)": round(sec * eb.SPEECH_SHARE_HI * eb.SPEECH_RATE),
    }
    fmt = {
        "集标题正则": fl.EP_RE.pattern,
        "台词正则": fl.DIALOGUE_RE.pattern,
        "时间词(不算地点)": sorted(fl.TIME_WORDS),
        "无角色卡的声音来源": sorted(fl.VOICE_ONLY),
    }
    return {"剧本机检": script, "保真机检": fidelity, "H3机检": h3,
            "集数预算": budget, "格式契约": fmt}


def episode_notes(ep=None, target_seconds=None):
    """本集该怎么填——把「判据」翻译成「动作」。

    ① ② 里的语速数字**一律从真源渲染**（episode_budget.SPEECH_RATE / 占比常量），
    不手写：这两条说的是同一个量（整集对白折算语速），手写两遍就是两个值，
    用户按容量写满、却被占比校验判「台词不足」——历史假失败就是这么来的。
    正文/容量数字按该集 target 派生（缺省 90 秒）。
    """
    cs = _load("check_script")
    eb = _load("episode_budget")
    sec = eb.normalize_target_seconds(target_seconds)
    rate = eb.SPEECH_RATE
    cap_lo = round(sec * eb.SPEECH_SHARE_LO * rate)
    cap_hi = round(sec * eb.SPEECH_SHARE_HI * rate)
    mode_lo, mode_hi = cs.shot_mode_chars_range(sec)
    notes = {
        "① 每集先算对白容量": "容量口径：单集对白字 = %g 秒 × %g%%~%g%% × %g 字/秒"
                        " = %d~%d 字。一章对白总量 ÷ 这个容量 = 该章可撑几集"
                        "（用 episode_budget.py 算）。"
                        % (sec, eb.SPEECH_SHARE_LO * 100, eb.SPEECH_SHARE_HI * 100,
                           rate, cap_lo, cap_hi),
        "② 台词占比按秒数算": "占比校验：台词字数 ÷ %g 字/秒 = 说话秒数；说话秒数 ÷ 全集时长要在 "
                        "%g%%~%g%%（打戏集下限 %g%%）。这里的 %g 字/秒**与①是同一个语速**"
                        "（真源 episode_budget.SPEECH_RATE），不是单镜语速上限 %g 字/秒。"
                        "写之前先估台词总字数，别写完再改。"
                        % (rate, cs.SPEECH_MIN_RATIO * 100, cs.SPEECH_MAX_RATIO * 100,
                           cs.SPEECH_MIN_RATIO_ACTION * 100, rate, cs.CHARS_PER_SECOND_MAX),
        "③ 每句台词都要有出处": "fidelity/ep-NNN.json 的 dialogue[] 逐句登记，"
                        "source_quote 必须是原文里**逐字**能找到的片段（≥6 字）。",
        "④ 正文 %d~%d 字" % (mode_lo, mode_hi):
            "只算【动作】行与台词行，不算【镜】行。低于 %d 撑不满，"
            "高于 %d 一镜装不下（按该集 %g 秒派生）。" % (mode_lo, mode_hi, sec),
        "⑤ 场景 ≤3 个，同框 ≤5 人": "超了要拆镜或合并，别硬塞。",
        "⑥ 集末钩子恰好 1 个且在最后": "钩子要造**新**的信息缺口，不是重复本集已知。",
        "⑦ H3 每段一个场景": "一段只演一个场景；跨场就换段。段内节拍从 scenes[].beats 来。",
        "⑧ 台词必须在 H3 的 <d> 里一字不差": "漏投 = 改戏，交付门 FAIL。拆句跨镜的，"
                        "在 fidelity 里标 mode=split。",
    }
    return notes


def report_text(target_seconds=None):
    """判据表正文（纯函数）——`stage_plan.py --emit-required` 直接嵌这一段，
    模型少跑一条命令、少付一轮复述。数字按 target 派生（缺省 90 秒）。"""
    out = ["门禁判据表（数值直接 import 自门禁模块，改了门禁这里自动跟着变）", ""]
    for sec, items in collect(target_seconds).items():
        out.append(f"【{sec}】")
        for k, v in items.items():
            if isinstance(v, list) and len(v) > 8:
                v = "、".join(str(x) for x in v[:8]) + f" …共{len(v)}项"
            elif isinstance(v, list):
                v = "、".join(str(x) for x in v)
            out.append(f"  {k}：{v}")
        out.append("")
    out.append("【本集该怎么填】")
    for k, v in episode_notes(target_seconds=target_seconds).items():
        out.append(f"  {k}\n      {v}")
    return "\n".join(out)


def cmd_report(args):
    seconds = getattr(args, "seconds", None)
    data = collect(seconds)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    print(report_text(seconds))
    return 0


def cmd_selftest(_args):
    # 阈值必须真的来自门禁模块，不是抄的（按默认单集 target 90 秒派生）
    cs = _load("check_script")
    eb = _load("episode_budget")
    sec = eb.normalize_target_seconds(None)
    d = collect(sec)
    assert d["剧本机检"]["镜头数下限"] == cs.shot_min_for(sec)
    assert d["剧本机检"]["全集时长下限(秒)"] == cs.shot_total_range(sec)[0]
    assert d["剧本机检"]["单集标称秒数"] == sec
    assert d["剧本机检"]["台词秒数下限占比(文戏)"] == cs.SPEECH_MIN_RATIO
    # 台词语速上限只有一个真源：preflight / 剧本机检 / 内容门 C7 都取这个数
    assert d["剧本机检"]["单句台词语速上限(字/秒)"] == cs.CHARS_PER_SECOND_MAX == 5.6
    assert d["剧本机检"]["台词时长容差(秒)"] == cs.DIALOGUE_TOLERANCE_SEC == 0.5
    # 关键口径不许漂：4.5 字/秒是行业收敛值，门禁与预算脚本必须一致
    assert d["集数预算"]["对白语速(字/秒,行业口径)"] == eb.SPEECH_RATE == 4.5
    assert d["集数预算"]["单集对白容量下限(字)"] == round(
        sec * eb.SPEECH_SHARE_LO * eb.SPEECH_RATE)
    assert d["集数预算"]["单集对白容量上限(字)"] == round(
        sec * eb.SPEECH_SHARE_HI * eb.SPEECH_RATE)
    # 每集必填项要齐（枚举名按判据表里的中文键）
    for k in ("事实类型", "台词出处模式", "补足项类型", "省略原因"):
        assert k in d["保真机检"], f"保真枚举缺 {k}"
        assert d["保真机检"][k], f"保真枚举 {k} 是空的"
    # H3 段预算与官方上限要真的取到
    assert d["H3机检"]["段内镜数预算(秒下限,秒上限,镜数下限,镜数上限)"], "段内镜数预算没导出来"
    assert d["H3机检"]["切镜动词白名单"], "切镜动词白名单没导出来"
    # 判据表要能 JSON 化（下游要拿去喂别的工具）
    json.dumps(d, ensure_ascii=False)
    print("✓ self-test 通过（阈值确实 import 自门禁模块 / 4.5 字/秒口径一致 / "
          "枚举齐 / 可 JSON 化）")
    return 0


def main():
    p = argparse.ArgumentParser(description="导出门禁判据表")
    p.add_argument("--json", action="store_true")
    p.add_argument("--episode", type=int, help="附本集填写提示")
    p.add_argument("--seconds", type=float, default=None,
                   help="按该集目标秒数派生判据（缺省 90，区间 60~180）")
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args()
    if args.self_test:
        return cmd_selftest(args)
    return cmd_report(args)


if __name__ == "__main__":
    sys.exit(main())
