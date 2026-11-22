# AI生成
#!/usr/bin/env python3
"""emotion_curve.py — 从 ledger.json 的 emotion_beats 生成全剧情绪张力曲线 SVG

按本项目口径实现：
  - 纯标准库，输出单文件 SVG，浏览器直开；
  - 数据源是台账 emotion_beats（episode/tension/beat/note）+ big_beats，
    不再吃外来 beats.json——台账是唯一真源；
  - 只按已记录集数绘制实际张力折线与中爆点，不推算未规划的全剧长度；
  - 出图同时打印局部提醒：平铺（最近 3 次记录峰值差 ≤1）、距上次中爆点 ≥9 集。

用法：
    python emotion_curve.py --project ./我的项目              # 生成 <项目>/情绪曲线.svg
    python emotion_curve.py --project ./我的项目 --out x.svg # 指定输出
    python emotion_curve.py --self-test
"""

import argparse
import html
import json
import math
import os
import sys
import tempfile

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── 与 ledger.py / emotion-beat.md 同源的局部常量 ──
BEAT_INTERVAL = 9        # 台账铁律：每 9 集左右一个中爆点
PLATEAU_DIFF = 1         # 最近 3 集张力峰值差 ≤1 判平铺
TENSION_MIN, TENSION_MAX = 0, 10

# 12 个叙事节拍参考：名称 + 参考张力，不绑定总集数或百分比位置。
BEATS = [
    ("1", "悬疑·起势", 3.5),
    ("2", "冲突破局", 5.2),
    ("3", "动作·硬刚", 6.8),
    ("4", "极限对峙", 6.8),
    ("5", "惊悚·发酵", 4.2),
    ("6", "危机·陷阱", 8.3),
    ("7", "搏杀·高潮", 9.1),
    ("8", "绝境边缘", 6.3),
    ("9", "反击·反杀", 9.6),
    ("10", "终局清算", 8.2),
    ("11", "余波震荡", 6.8),
    ("12", "悬念·收尾", 4.8),
]

# 画布（viewBox 坐标）
W, H = 960, 560
ML, MR, MT, MB = 56, 28, 92, 76
PX0, PX1 = ML, W - MR          # 绘图区 x
PY0, PY1 = MT, H - MB          # 绘图区 y（PY0 顶）
PW, PH = PX1 - PX0, PY1 - PY0

C_LINE = "#185FA5"     # 折线
C_DOT = "#185FA5"      # 数据点
C_BIG = "#C23B22"      # 中爆点
C_GRID = "#D8D6CE"     # 网格
C_TEXT = "#2C2C2A"     # 正文
C_MUTED = "#5F5E5A"    # 次要文字
C_ZONE = ("#E6F1FB", "#FAEEDA", "#FCEBEB")   # 发展 / 对峙 / 高潮 三区浅底


class CurveError(Exception):
    """台账损坏等可读错误（不抛栈）。"""


def load_ledger(project):
    """复用 ledger.load 的字段兜底与损坏友好报错。"""
    _here = os.path.dirname(os.path.abspath(__file__))
    if _here not in sys.path:
        sys.path.insert(0, _here)
    import ledger
    try:
        data = ledger.load(project)
    except ledger.LedgerBroken as e:
        raise CurveError(str(e))
    if not data:
        ledger.no_ledger(project)                     # 先指回老项目再谈 init：曲线的数据源就是台账
        raise CurveError(f"{project} 里没有 ledger.json（或台账是空的）——曲线的数据源就是台账；"
                         f"上面已列出可续跑的项目，确实是新书才 init")
    return data


def _is_int(x):
    try:
        int(x)
        return True
    except (TypeError, ValueError):
        return False




def norm_beats(data):
    """emotion_beats → 按集号排序的 [(ep, tension, beat, note)]，越界值钳回 0-10 并告警。"""
    out, warns = [], []
    for b in data.get("emotion_beats") or []:
        if not isinstance(b, dict):
            warns.append(f"emotion_beats 有条目不是对象，已跳过：{b!r}")
            continue
        try:
            ep = int(b.get("episode", 0))
            t = float(b.get("tension", 0))
        except (TypeError, ValueError):
            warns.append(f"emotion_beats 有条目集号/张力不是数字，已跳过：{b!r}")
            continue
        if t < TENSION_MIN or t > TENSION_MAX:
            warns.append(f"第 {ep} 集张力 {t} 越界（0-10），已钳回 "
                         f"{min(max(t, TENSION_MIN), TENSION_MAX)}——张力是创作读数，别为凑数乱填")
            t = min(max(t, TENSION_MIN), TENSION_MAX)
        out.append((ep, t, str(b.get("beat") or ""), str(b.get("note") or "")))
    out.sort(key=lambda x: x[0])
    return out, warns


def x_of(ep, xmax):
    if xmax <= 1:
        return PX0 + PW / 2
    return PX0 + (ep - 1) / (xmax - 1) * PW


def y_of(t):
    return PY1 - (t - TENSION_MIN) / (TENSION_MAX - TENSION_MIN) * PH


def esc(s):
    return html.escape(str(s), quote=True)


def render_svg(data, beats, big, warns):
    """生成 SVG 字符串。beats 为空时只画 12 节拍参考线 + 无数据提示。"""
    project = esc(data.get("project") or "未命名项目")
    max_ep = max([b[0] for b in beats] + big + [1])
    xmax = max_ep + 1
    parts = []
    add = parts.append

    add(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
        f'width="{W}" height="{H}" font-family="PingFang SC, Microsoft YaHei, sans-serif">')
    add(f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>')
    add(f'<text x="{ML}" y="34" font-size="17" font-weight="500" fill="{C_TEXT}">'
        f'《{project}》情绪张力曲线</text>')
    sub = f"已记录 {len(beats)} 集 · 红点 = 中爆点（big_beats）· 节拍表仅作叙事参考"
    add(f'<text x="{ML}" y="54" font-size="11" fill="{C_MUTED}">{esc(sub)}</text>')

    # 三区浅底（发展 / 对峙 / 高潮）
    zones = [(TENSION_MIN, 6.5, C_ZONE[0], "发展·蓄势"),
             (6.5, 8.5, C_ZONE[1], "动作·对峙"),
             (8.5, TENSION_MAX, C_ZONE[2], "高潮·反杀")]
    for lo, hi, color, name in zones:
        y_hi, y_lo = y_of(hi), y_of(lo)
        add(f'<rect x="{PX0}" y="{y_hi:.1f}" width="{PW}" height="{y_lo - y_hi:.1f}" fill="{color}"/>')
        add(f'<text x="{PX0 + 6}" y="{(y_hi + y_lo) / 2 + 3:.1f}" font-size="9" fill="{C_MUTED}" '
            f'opacity="0.9">{name}</text>')

    # y 轴网格 + 刻度
    for t in range(0, 11, 1):
        y = y_of(t)
        add(f'<line x1="{PX0}" y1="{y:.1f}" x2="{PX1}" y2="{y:.1f}" stroke="{C_GRID}" '
            f'stroke-width="0.5" stroke-dasharray="{"2 3" if t else ""}"/>')
        add(f'<text x="{PX0 - 8}" y="{y + 3:.1f}" font-size="10" fill="{C_MUTED}" '
            f'text-anchor="end">{t}</text>')

    # x 轴刻度（智能步长，约 8-12 个）
    step = max(1, math.ceil(xmax / 10))
    ep = 1
    while ep <= xmax:
        x = x_of(ep, xmax)
        add(f'<line x1="{x:.1f}" y1="{PY1}" x2="{x:.1f}" y2="{PY1 + 5}" stroke="{C_GRID}" stroke-width="0.5"/>')
        add(f'<text x="{x:.1f}" y="{PY1 + 17}" font-size="10" fill="{C_MUTED}" '
            f'text-anchor="middle">{ep}</text>')
        ep += step

    if beats:
        # 折线
        pts = " ".join(f"{x_of(ep, xmax):.1f},{y_of(t):.1f}" for ep, t, _b, _n in beats)
        add(f'<polyline points="{pts}" fill="none" stroke="{C_LINE}" stroke-width="2" '
            f'stroke-linejoin="round" stroke-linecap="round"/>')
        # 数据点（>20 集时只标注中爆点 / 最高峰 / 末集，避免叠字）
        dense = len(beats) > 20
        top_ep = max(beats, key=lambda b: b[1])[0]
        last_ep = beats[-1][0]
        for ep, t, beat, note in beats:
            x, y = x_of(ep, xmax), y_of(t)
            is_big = ep in big
            if is_big:
                add(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6.5" fill="{C_BIG}" '
                    f'stroke="#FFFFFF" stroke-width="1.5"/>')
            else:
                add(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="{C_DOT}"/>')
            if dense and not (is_big or ep in (top_ep, last_ep)):
                continue
            add(f'<text x="{x:.1f}" y="{y - 9:.1f}" font-size="10" fill="{C_TEXT}" '
                f'text-anchor="middle">{t:g}</text>')
            if is_big and beat:
                add(f'<text x="{x:.1f}" y="{y + 18:.1f}" font-size="9" fill="{C_BIG}" '
                    f'text-anchor="middle">{esc(beat)}</text>')
    else:
        add(f'<text x="{PX0 + PW / 2}" y="{(PY0 + PY1) / 2}" font-size="13" fill="{C_MUTED}" '
            f'text-anchor="middle">尚未记录 emotion_beats——每集处理完记一行（episode/tension/beat/note）</text>')

    # 轴题 + 脚注
    add(f'<text x="{PX0 + PW / 2}" y="{PY1 + 36}" font-size="11" fill="{C_MUTED}" '
        f'text-anchor="middle">集号</text>')
    add(f'<text x="16" y="{PY0 + PH / 2}" font-size="11" fill="{C_MUTED}" '
        f'text-anchor="middle" transform="rotate(-90 16 {PY0 + PH / 2})">张力 0-10</text>')
    foot = "emotion_curve.py · 数据源 ledger.json · 横轴仅展示已记录集数"
    add(f'<text x="{ML}" y="{H - 14}" font-size="10" fill="{C_MUTED}">{esc(foot)}</text>')
    if warns:
        wy = H - 30
        add(f'<text x="{ML}" y="{wy}" font-size="10" fill="#A32D2D">⚠ {esc("；".join(warns[:3]))}'
            f'{" 等 %d 条" % len(warns) if len(warns) > 3 else ""}</text>')
    add('</svg>')
    return "\n".join(parts)


def audit(data, beats, big):
    """打印摘要 + 三类提醒。返回告警条数。"""
    warns = []
    print(f"《{data.get('project') or '未命名项目'}》情绪曲线：已记录 {len(beats)} 集")
    if not beats:
        print("  未记录任何 emotion_beats——每集处理完记一行（SKILL.md ⑦，字段见 emotion-beat.md §三）")
        return len(warns)

    top = max(beats, key=lambda b: b[1])
    print(f"  当前最高峰：第 {top[0]} 集 张力 {top[1]:g}（{top[2] or top[3] or '无 beat 名'}）")

    # ① 平铺（与 ledger.py status 同口径：最近 3 集峰值差 ≤1）
    recent = beats[-3:]
    if len(recent) == 3:
        ts = [b[1] for b in recent]
        if max(ts) - min(ts) <= PLATEAU_DIFF:
            msg = (f"最近 3 集张力峰值差 ≤{PLATEAU_DIFF:g}，判平铺——下一集必须换钩子类型加压"
                   f"（判据见 emotion-beat.md）")
            print(f"  ⚠ {msg}")
            warns.append(msg)

    # ② 距上次中爆点（台账铁律 9 集）
    if big:
        last_big = max(big)
        gap = beats[-1][0] - last_big
        if gap >= BEAT_INTERVAL:
            msg = f"距上次中爆点（第 {last_big} 集）已 {gap} 集，下一集必须安排爆点（台账铁律 {BEAT_INTERVAL} 集）"
            print(f"  ⚠ {msg}")
            warns.append(msg)
        orphans = [b for b in big if b not in {x[0] for x in beats}]
        if orphans:
            msg = f"big_beats 有集号没记 emotion_beats：{orphans[:6]}——补上张力读数，曲线画不出爆点"
            print(f"  ⚠ {msg}")
            warns.append(msg)
    else:
        print(f"  ⚠ 尚未安排任何中爆点（big_beats 为空）——每 {BEAT_INTERVAL} 集左右一个")

    return len(warns)


def generate(project, out=None):
    data = load_ledger(project)
    beats, warns = norm_beats(data)
    big = sorted({int(b) for b in (data.get("big_beats") or []) if _is_int(b)})
    if any(not _is_int(b) for b in (data.get("big_beats") or [])):
        warns.append(f"big_beats 里有读不出集号的条目，已跳过：{data.get('big_beats')}")
    svg = render_svg(data, beats, big, warns)
    out = out or os.path.join(project.rstrip("/\\"), "情绪曲线.svg")
    out_dir = os.path.dirname(os.path.abspath(out))
    if not os.path.isdir(out_dir):
        raise CurveError(f"输出目录不存在：{out_dir}")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(svg)
    print(f"✓ 已生成情绪曲线：{out}")
    for w in warns:
        print(f"  ⚠ {w}")
    audit(data, beats, big)
    return 0  # 告警不失败：曲线是给人看的提醒，不是门禁


def _selftest():
    """自检：正常数据 / 平铺 / 爆点间隔 / 峰值错位 / 越界钳回 / 空数据 / 坏台账 / 无台账 / 脏值。"""
    ok = []

    def run(ledger_obj):
        with tempfile.TemporaryDirectory() as td:
            proj = os.path.join(td, "p")
            os.makedirs(proj)
            with open(os.path.join(proj, "ledger.json"), "w", encoding="utf-8") as f:
                json.dump(ledger_obj, f, ensure_ascii=False)
            import io
            import contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = generate(proj, out=os.path.join(proj, "c.svg"))
            svg = open(os.path.join(proj, "c.svg"), encoding="utf-8").read()
            return rc, buf.getvalue(), svg

    base = {"project": "自检", "chars_per_episode": 3000,
            "big_beats": [9], "emotion_beats": [
                {"episode": 1, "tension": 3, "beat": "悬疑·起势", "note": "抛照片"},
                {"episode": 5, "tension": 4.5, "beat": "惊悚·发酵", "note": "谷底"},
                {"episode": 9, "tension": 9.6, "beat": "反击·反杀", "note": "中爆点"},
                {"episode": 12, "tension": 5, "beat": "悬念·收尾", "note": "季钩"}]}
    rc, out, svg = run(base)
    ok.append(("正常数据 rc=0", rc == 0))
    ok.append(("折线 4 点", svg.count("<circle") == 4))
    ok.append(("中爆点红圈", 'fill="#C23B22"' in svg))
    ok.append(("不推算全剧集数", '12 节拍参考线' not in svg and '目标 90 集' not in svg))
    ok.append(("无告警文案", "⚠" not in svg))

    plateau = dict(base, emotion_beats=[
        {"episode": 10, "tension": 6, "beat": "", "note": "a"},
        {"episode": 11, "tension": 6.4, "beat": "", "note": "b"},
        {"episode": 12, "tension": 6.8, "beat": "", "note": "c"}])
    rc, out, svg = run(plateau)
    ok.append(("平铺告警", "判平铺" in out))

    gap = dict(base, big_beats=[3], emotion_beats=[
        {"episode": 1, "tension": 9, "beat": "起势", "note": "早爆"},
        {"episode": 12, "tension": 6, "beat": "收尾", "note": "x"}])
    rc, out, svg = run(gap)
    ok.append(("爆点间隔告警", "距上次中爆点" in out))
    ok.append(("孤爆点提示", "big_beats 有集号没记" in out))

    offpeak = dict(base, target_episodes=90, emotion_beats=[
        {"episode": 1, "tension": 9.8, "beat": "起势", "note": "峰太早"},
        {"episode": 12, "tension": 5, "beat": "收尾", "note": "x"}])
    rc, out, svg = run(offpeak)
    ok.append(("忽略旧目标字段", "目标 90 集" not in out and "不在反杀位" not in out))

    oor = dict(base, emotion_beats=[
        {"episode": 1, "tension": 12, "beat": "", "note": "越界"},
        {"episode": 12, "tension": -1, "beat": "", "note": "负值"}])
    rc, out, svg = run(oor)
    ok.append(("越界钳回+告警", "已钳回" in out))

    empty = dict(base, emotion_beats=[], big_beats=[])
    rc, out, svg = run(empty)
    ok.append(("空数据仍出图", "尚未记录 emotion_beats" in svg and rc == 0))

    with tempfile.TemporaryDirectory() as td:
        proj = os.path.join(td, "bad")
        os.makedirs(proj)
        with open(os.path.join(proj, "ledger.json"), "w", encoding="utf-8") as f:
            f.write("{ 坏 json")
        try:
            generate(proj)
            ok.append(("坏台账报错", False))
        except CurveError:
            ok.append(("坏台账报错", True))

    # 没有台账：曲线的数据源就是台账，必须中文报错退出 2，不能抛 AttributeError
    with tempfile.TemporaryDirectory() as td:
        proj = os.path.join(td, "noleger")
        os.makedirs(proj)
        try:
            generate(proj)
            ok.append(("无台账友好报错", False))
        except CurveError as e:
            ok.append(("无台账友好报错", "ledger.json" in str(e)))

    # 脏值（中文数字 / 字符串条目 / 混排 big_beats）：跳过并告警，不抛栈
    dirty = dict(base, target_episodes="十二", big_beats=[9, "十", None],
                 emotion_beats=["不是对象", {"episode": "3", "tension": "8", "beat": "x"}])
    try:
        rc, out, svg = run(dirty)
        ok.append(("脏值不崩仍出图", rc == 0 and "<svg" in svg))
        ok.append(("脏值有告警", "读不出集号" in out and "不是对象" in out))
    except Exception as e:
        ok.append((f"脏值不崩（{type(e).__name__}: {e}）", False))

    bad = [name for name, passed in ok if not passed]
    for name, passed in ok:
        print(f"  {'✓' if passed else '✗'} {name}")
    if bad:
        print(f"✗ self-test 失败：{bad}")
        return 1
    print(f"✓ self-test 通过（{len(ok)} 项：正常曲线/不推算集数/平铺/爆点间隔/孤爆点/忽略旧目标/越界钳回/空数据/"
          f"坏台账/无台账/脏值不崩）")
    return 0


def main():
    p = argparse.ArgumentParser(description="台账 emotion_beats → 情绪张力曲线 SVG")
    p.add_argument("--project", help="项目目录（含 ledger.json）")
    p.add_argument("--out", help="输出 SVG 路径（默认 <项目>/情绪曲线.svg）")
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args()
    if args.self_test:
        sys.exit(_selftest())
    if not args.project:
        p.error("必须给 --project（或用 --self-test）")
    try:
        sys.exit(generate(args.project, args.out))
    except CurveError as e:
        print(f"✗ {e}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
