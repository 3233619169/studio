#!/usr/bin/env python3
"""release.py — 发布闸门：回归全绿才有版本号与安装副本（纯标准库）

为什么要有这个文件：上一轮「跑慢」的一半时间，是产线会话顺手改技能本体改出来的——
改完没人判定「这版能不能算发出去」，于是开发副本和安装副本长期不一致、
SKILL.md 里的版本号与 CHANGELOG 也各说各话（这次接手时就是 1.19.0 对 1.21.0）。
发布这件事需要一条**只认证据**的命令：全绿 → 才让你 bump 与安装；有一红 → 什么都不改。

用法：
    python scripts/release.py --check                      # 只跑回归 + 版本对账，不落任何改动
    python scripts/release.py --bump minor --note "修了什么"          # 回归全绿才改号、才写 CHANGELOG
    python scripts/release.py --bump patch --note "…" --install <安装目录>
    python scripts/release.py --install <安装目录>           # 只同步安装副本（不改号，回归仍须全绿）
    python scripts/release.py --self-test                  # 反例：证明它会拒

版本对账是唯一真源规则：SKILL.md 的 metadata.version 与 CHANGELOG 顶端必须同号。
--check 见漂就拒发；--bump 是**唯一**能收尾漂移的动作（以两边较高的号为基准，把两边写齐）——
因为 CHANGELOG 顶端才是「已经发出去的最高版」，落后的 SKILL.md 只是漏登记。

退出码：0 全绿（或发布完成）· 1 有回归没过 / 版本对不上 · 2 用法错误
"""

import argparse
import datetime
import glob
import os
import re
import subprocess
import sys
import time

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SKILL_MD = os.path.join(ROOT, "SKILL.md")
CHANGELOG = os.path.join(ROOT, "CHANGELOG.md")
VER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
CHANGE_HEAD_RE = re.compile(r"^##\s+(\d+\.\d+\.\d+)", re.M)
SKILL_VER_RE = re.compile(r"(?m)^(\s*version:\s*)(\d+\.\d+\.\d+)\s*$")


def sh(argv, cwd=None):
    """跑一条命令，返回 (退出码, 耗时秒, 合并输出)。"""
    t0 = time.perf_counter()
    try:
        r = subprocess.run([sys.executable] + argv, cwd=cwd or ROOT, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=900)
    except subprocess.TimeoutExpired:
        return 99, time.perf_counter() - t0, "超时 900 秒"
    return r.returncode, time.perf_counter() - t0, (r.stdout or "") + (r.stderr or "")


def regression_suite():
    """回归清单从源码里长出来：凡是有 `--self-test` 的脚本都算一条，
    再加两条「不以自检查形式存在」的：打包清单与一章流程预算。
    新增脚本自带 --self-test 就自动进闸门，不用改这里（改这里就会忘）。"""
    suite = []
    for path in sorted(glob.glob(os.path.join(HERE, "*.py"))):
        name = os.path.basename(path)
        with open(path, encoding="utf-8") as f:
            src = f.read()
        if re.search(r'add_argument\(\s*[\'"]--self-test[\'"]', src):
            suite.append((name, [path, "--self-test"]))
    suite.append(("package_skill --check", [os.path.join(HERE, "package_skill.py"), "--check"]))
    suite.append(("e2e_budget 一章预算", [os.path.join(HERE, "e2e_budget.py")]))
    tests_dir = os.path.join(ROOT, "tests")
    for name in ("test_modular_pipeline.py", "test_pipeline_contract.py", "test_media_provenance.py"):
        path = os.path.join(tests_dir, name)
        if os.path.isfile(path):
            suite.append((name, [path]))
    return suite


def run_suite():
    rows = []
    for label, argv in regression_suite():
        rc, secs, out = sh(argv)
        rows.append({"label": label, "rc": rc, "secs": secs, "out": out})
    return rows


def print_suite(rows):
    print(f"全量回归（{len(rows)} 条）")
    bad = []
    for r in rows:
        mark = "✓" if r["rc"] == 0 else "✗"
        print(f"  {mark} {r['label']:　<24} {r['secs']:5.2f}s  rc={r['rc']}")
        if r["rc"] != 0:
            tail = [l for l in r["out"].splitlines() if l.strip()][-3:]
            bad.append((r["label"], tail))
            for l in tail:
                print(f"      {l[:160]}")
    return bad


def skill_version():
    with open(SKILL_MD, encoding="utf-8") as f:
        m = SKILL_VER_RE.search(f.read())
    return m.group(2) if m else None


def changelog_version():
    if not os.path.isfile(CHANGELOG):
        return None
    with open(CHANGELOG, encoding="utf-8") as f:
        m = CHANGE_HEAD_RE.search(f.read())
    return m.group(1) if m else None


def parse_ver(v):
    m = VER_RE.match(v or "")
    return tuple(int(x) for x in m.groups()) if m else None


def bump_ver(v, kind):
    a, b, c = parse_ver(v)
    return "%d.%d.%d" % ((a + 1, 0, 0) if kind == "major"
                         else (a, b + 1, 0) if kind == "minor" else (a, b, c + 1))


def changelog_headings():
    if not os.path.isfile(CHANGELOG):
        return []
    with open(CHANGELOG, encoding="utf-8") as f:
        return CHANGE_HEAD_RE.findall(f.read())


def higher(a, b):
    """两个号里较高的那个；任一边读不出来就返回另一边。"""
    pa, pb = parse_ver(a), parse_ver(b)
    if not pa:
        return b
    if not pb:
        return a
    return a if pa >= pb else b


def version_state():
    """→ (SKILL.md 的号, CHANGELOG 顶端的号, 是否漂移, 结构性毛病)。
    结构性毛病（找不到版本行/标题行）与漂移是两回事：漂移能靠 --bump 写齐，
    结构性毛病不能——那是要人去补真源，不是让脚本替你编一个号。"""
    sk, cl = skill_version(), changelog_version()
    if sk is None:
        return sk, cl, False, "SKILL.md 前言里找不到 `version: X.Y.Z`——版本号没有唯一真源"
    if cl is None:
        return sk, cl, False, f"CHANGELOG.md 找不到 `## X.Y.Z` 的标题行（{CHANGELOG}）——" \
                              f"发布记录与版本号分家了"
    return sk, cl, sk != cl, None


def version_check():
    """SKILL.md 的 metadata.version 与 CHANGELOG 顶端必须是同一个号——漂移就是「没发布过」。"""
    sk, cl, drift, structural = version_state()
    if structural:
        return [(False, structural)]
    if drift:
        return [(False, f"版本对不上：SKILL.md 写 {sk}，CHANGELOG 顶端是 {cl}——"
                        f"有人写完活只记了流水没登记发布。只有 --bump 能收尾：它以较高的 "
                        f"{higher(sk, cl)} 为基准升号并把两边写齐")]
    return []


def write_versions(new_ver, note_lines):
    with open(SKILL_MD, encoding="utf-8") as f:
        text = f.read()
    text2, n = SKILL_VER_RE.subn(lambda m: m.group(1) + new_ver, text, count=1)
    if n != 1:
        return "SKILL.md 的 version 行没写进去（正则没命中）"
    with open(SKILL_MD, "w", encoding="utf-8", newline="\n") as f:
        f.write(text2)
    head = "## %s — %s\n\n" % (new_ver, datetime.date.today().isoformat())
    body = head + "\n".join(note_lines) + "\n\n"
    old = ("# Changelog\n\n" if not os.path.isfile(CHANGELOG)
           else open(CHANGELOG, encoding="utf-8").read())
    if old.startswith("# Changelog"):
        first_nl = old.find("\n")
        title, rest = old[:first_nl + 1], old[first_nl + 1:]
        rest = rest.lstrip("\n")
        new = title + "\n" + body + rest
    else:
        new = "# Changelog\n\n" + body + old
    with open(CHANGELOG, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)
    return None


def plan_bump(kind):
    """算出这次 --bump 该写到哪个号。→ (新号 或 None, 出声信息列表)。
    基准取两边较高的号：CHANGELOG 顶端才是「已经发出去的最高版」，落后的 SKILL.md
    只是漏登记。拿落后号当基准会升出一个 CHANGELOG 里已有的标题（1.19.0 + minor = 1.20.0
    就是重复），发布记录从此分不清哪条是哪版。"""
    msgs = []
    sk, cl, drift, structural = version_state()
    if structural:
        return None, [structural]
    if drift:
        msgs.append(f"· 版本本来是漂的（SKILL.md {sk} / CHANGELOG {cl}）——"
                    f"以较高的 {higher(sk, cl)} 为基准，两边写齐")
    new_ver = bump_ver(higher(sk, cl), kind)
    if new_ver in changelog_headings():
        return None, [f"升出来的 {new_ver} 在 CHANGELOG 里已经有标题了——"
                      f"说明 {higher(sk, cl)} 这个基准不对，先人工核对发布记录再 bump"]
    return new_ver, msgs


def note_lines(raw):
    """发布说明切成行，**保留段间空行**（只裁首尾）。
    第一版在这里 `[l for l in … if l.strip()]` 滤空行，结果整条 CHANGELOG 新条目的
    段落与 `###` 标题被黏成一坨——发布记录本身成了这轮唯一没落盘的产物。"""
    lines = (raw or "").splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines or ["（发布说明待补）"]


def ok_to_release(bad, vissues):
    """发布许可的唯一判据：回归零红 + 版本零漂。任何一条不成立，本脚本不改任何文件。"""
    return not bad and not vissues


def cmd_self_test(_a):
    import tempfile
    global SKILL_MD, CHANGELOG
    assert parse_ver("1.21.0") == (1, 21, 0)
    assert bump_ver("1.21.0", "patch") == "1.21.1"
    assert bump_ver("1.21.9", "minor") == "1.22.0"
    assert bump_ver("1.21.9", "major") == "2.0.0"
    keep_skill, keep_log = SKILL_MD, CHANGELOG
    d = tempfile.mkdtemp()
    SKILL_MD = os.path.join(d, "SKILL.md")
    CHANGELOG = os.path.join(d, "CHANGELOG.md")
    try:
        with open(SKILL_MD, "w", encoding="utf-8") as f:
            f.write("---\nname: x\nmetadata:\n  version: 1.0.0\n---\n\n# 正文\n")
        with open(CHANGELOG, "w", encoding="utf-8") as f:
            f.write("# Changelog\n\n## 1.0.0 — 2026-01-01\n\n旧条目\n")
        assert version_check() == [], "两边同号该判过"
        with open(CHANGELOG, "w", encoding="utf-8") as f:
            f.write("# Changelog\n\n## 9.9.9 — 2026-01-01\n\n旧条目\n")
        assert any("版本对不上" in m for _ok, m in version_check()), \
            "CHANGELOG 漂一位必须被拒（这次接手就是 1.19.0 对 1.21.0）"
        with open(SKILL_MD, "w", encoding="utf-8") as f:
            f.write("---\nname: x\nmetadata:\n  version: 1.19.0\n---\n")
        assert any("找不到 `## X.Y.Z`" in m or "版本对不上" in m
                   for _ok, m in version_check()), "CHANGELOG 标题格式变了也要出声"
        with open(CHANGELOG, "w", encoding="utf-8") as f:
            f.write("# Changelog\n\n## 1.19.0 — 2026-01-01\n\n旧条目\n")
        err = write_versions("1.20.0", ["**修了什么**", "- 一条"])
        assert err is None, f"写版本号不该失败：{err}"
        assert skill_version() == "1.20.0" and changelog_version() == "1.20.0", \
            "bump 要两边同时写齐，只写一边就是下一次漂移"
        with open(CHANGELOG, encoding="utf-8") as f:
            log = f.read()
        assert log.startswith("# Changelog\n\n## 1.20.0 — "), f"新条目要插在顶端：{log[:60]}"
        assert "旧条目" in log, "写新条目不许吃掉历史"
        assert ok_to_release([], []) and not ok_to_release([("x", [])], []) \
            and not ok_to_release([], [(False, "漂")]), "有一条红就不许发"
        assert not ok_to_release([], [(False, "版本漂")]), "版本漂移同样拒发布"

        # ── 发布说明的排版：段间空行是 markdown 的结构，不是可滤的噪音 ──
        assert note_lines("\n\n甲\n\n### 乙\n\n\n") == ["甲", "", "### 乙"], \
            f"要保留段间空行、只裁首尾：{note_lines(chr(10) * 2 + '甲')}"
        assert note_lines("") == ["（发布说明待补）"], "没给说明要出声，不许写空条目"
        err = write_versions("2.0.0", note_lines("甲\n\n### 乙"))
        assert err is None, err
        with open(CHANGELOG, encoding="utf-8") as f:
            log = f.read()
        assert "\n\n### 乙" in log, f"标题被黏在段落后面就不算发布记录：{log[:80]!r}"

        # ── 漂移的收尾：只有 --bump 能写齐，且基准取较高的号 ──
        assert higher("1.19.0", "1.21.0") == "1.21.0" and higher(None, "1.2.0") == "1.2.0"
        with open(SKILL_MD, "w", encoding="utf-8") as f:
            f.write("---\nmetadata:\n  version: 1.19.0\n---")
        with open(CHANGELOG, "w", encoding="utf-8") as f:
            f.write("# Changelog\n\n## 1.21.0 — 2026-01-02\n\n新条目\n\n"
                    "## 1.20.0 — 2026-01-01\n\n旧条目\n")
        assert any("版本对不上" in m for _ok, m in version_check()), "漂着就不许 --check 放行"
        nv, msgs = plan_bump("minor")
        assert nv == "1.22.0", f"漂移时基准要取较高的 1.21.0，不能升成已有的 1.20.0：{nv}"
        assert any("版本本来是漂的" in m for m in msgs), "收尾漂移必须出声，不许静默改号"
        write_versions(nv, ["一条"])
        assert skill_version() == "1.22.0" and changelog_version() == "1.22.0", \
            "bump 要把 SKILL.md 与 CHANGELOG 同时写齐"
        assert "旧条目" in open(CHANGELOG, encoding="utf-8").read(), "补发布不许吞历史"
        with open(SKILL_MD, "w", encoding="utf-8") as f:
            f.write("---\nmetadata:\n  version: 1.19.0\n---")
        # CHANGELOG 里同时躺着 1.20.0 与 1.21.0（顶端是 1.20.0）：升 minor 会撞已有标题
        with open(CHANGELOG, "w", encoding="utf-8") as f:
            f.write("# Changelog\n\n## 1.20.0 — 2026-01-02\n\n较新\n\n"
                    "## 1.21.0 — 2026-01-01\n\n更旧却号更大\n")
        nv2, msgs2 = plan_bump("minor")
        assert nv2 is None and any("已经有标题" in m for m in msgs2), \
            "升出来的号在 CHANGELOG 里已经存在时必须被拒——静默写就发布记录有两个 1.21.0"
        assert skill_version() == "1.19.0", "bump 被拒时一个字节都不许改"

        # ── --install 只装机，不许顺手升号（第一版把 bump 档位兜底成 patch，栽过一次）──
        src = open(os.path.join(HERE, "release.py"), encoding="utf-8").read()
        forbid = "a.bump " + "or "          # 拼出来写：整条串会命中这条断言自己
        assert "plan_bump(a.bump)" in src and forbid not in src, \
            "--install 不给 --bump 时也走了 bump，会把装一次机变成发一个补丁版"
    finally:
        SKILL_MD, CHANGELOG = keep_skill, keep_log
    print("✓ self-test 通过（三档 bump / 版本漂移被拒 / bump 以较高号为基准两边写齐且不吞历史 / "
          "升出已有标题则拒 / 回归红或版本漂则不改文件）")
    return 0


def main():
    p = argparse.ArgumentParser(description="技能发布闸门")
    p.add_argument("--check", action="store_true", help="只跑回归与版本对账")
    p.add_argument("--bump", choices=("patch", "minor", "major"), help="全绿才升版本号")
    p.add_argument("--note", default="", help="这一版改了什么（写进 CHANGELOG 新条目）")
    p.add_argument("--install", metavar="目录",
                   help="把打包清单同步到这个安装目录（只装机，不改号；回归仍须全绿）")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    if a.self_test:
        return cmd_self_test(a)
    if not a.check and not a.bump and not a.install:
        p.print_help()
        print("· 什么都不改时请显式给 --check；要发布给 --bump <档位> --note \"…\"")
        return 2

    rows = run_suite()
    bad = print_suite(rows)
    vissues = version_check()
    for _ok, msg in vissues:
        print(f"✗ 版本对账：{msg}")
    total_secs = sum(r["secs"] for r in rows)
    # 只有 --bump 撞上「纯漂移」（两边号都在、只是不等）时，那条不算红：
    # 它就是来收尾这个的。回归红与结构性毛病（读不到号）永远算红。
    sk, cl, drift, structural = version_state()
    resolving = bool(a.bump) and drift and not structural and not bad
    print(f"合计 {len(rows)} 条 · 红 {len(bad) + (0 if resolving else len(vissues))}"
          + (" · 漂移 1 项待 --bump 收尾" if resolving else "")
          + f" · 用时 {total_secs:.1f}s")
    # --bump 是唯一能把「版本漂移」收尾的动作（回归红永远不许写文件）；
    # --check 只认证据，漂着就是不发。
    if bad or (vissues and not a.bump):
        print("⛔ 发布被拒：上面每一条都要先修绿。本脚本一个字节都没改。")
        if bad:
            print("   重跑单条：python \"%s\"" % os.path.join(HERE, bad[0][0].split()[0] + ".py")
                  .replace("\\", "/") + "\" --self-test")
        return 1
    if a.check and not a.bump and not a.install:
        print("✓ 全绿：这一版随时可以发（--bump minor --note \"…\"）")
        return 0

    if a.bump:
        new_ver, bump_msgs = plan_bump(a.bump)
        for m in bump_msgs:
            print(m)
        if new_ver is None:
            print("⛔ bump 被拒：基准号不对，本脚本一个字节都没改。")
            return 1
        cur = skill_version()
        err = write_versions(new_ver, note_lines(a.note))
        if err:
            print(f"✗ {err}", file=sys.stderr)
            return 1
        print(f"✓ 版本号 {cur} → {new_ver}（SKILL.md 与 CHANGELOG 同时写齐）")

    if a.install:
        rc, _secs, out = sh([os.path.join(HERE, "package_skill.py"), "--install", a.install])
        sys.stdout.write(out)
        if rc != 0:
            print("⛔ 安装副本没同步成功——版本号改了但装不过去，先修这个。"
                  "重跑：python \"%s\" --install \"%s\""
                  % (os.path.join(HERE, "package_skill.py").replace("\\", "/"), a.install))
            return 1
    print("· 发布后自查一遍：python \"%s\""
          % os.path.join(HERE, "check_consistency.py").replace("\\", "/"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
