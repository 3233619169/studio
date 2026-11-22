#!/usr/bin/env python3
"""e2e_budget.py — 一章的**流程预算**回归（纯标准库，离线，不烧模型一轮）

为什么要有这个文件：上一轮的账很难看——2,626 字的一章跑了约 50 分钟、零交付。
慢的不是 Python（全套门禁实测 <0.3 秒），是**模型侧的轮次**：一条命令一轮，
一轮就要重述一遍状态、重想一遍下一步。这类退化用「门禁有没有 FAIL」测不出来
（判据全绿但流程走了 60 轮照样绿），所以这里量的只有两件事：

  · 七步走完一章要**几条命令**（tool calls）
  · 每条命令往上下文里**回灌多少字符**（读进去的都要付 token）

超预算直接 FAIL。判据数值与 run_log 的 SLO 同源（`import run_log`），这里不抄第二份。
产物内容用 `tests/fixtures/golden` 的真样例顶上「作者落盘」那三步——
本测试测的是流程形状，不是文笔；形状一变（比如切片器开始吐整本）立刻红。

用法：
    python scripts/e2e_budget.py                 # 跑一遍，出预算表
    python scripts/e2e_budget.py --verbose       # 连每步回灌的字符一起打
    python scripts/e2e_budget.py --self-test     # 反例：证明超标真的会被抓
    python scripts/e2e_budget.py --keep          # 保留临时项目目录（排障用）

退出码：0 预算内 · 1 超预算（或某一步该绿却红了）· 2 用法/材料缺失
"""

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")
GOLDEN = os.path.join(ROOT, "tests", "fixtures", "golden")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

TARGET_NOVEL_CHARS = 2626      # 上一轮那一章的真实体量：预算要按它标定，不按玩具标定


def episode_calls():
    """一集真实流程的调用数上限——数值只在 run_log 一处定义，这里 import，不抄第二份。"""
    import run_log
    return run_log.SLO_TOOL_CALLS_EPISODE


# 本走法比真实一章多付的行数，两条尺子各管各的：
#   · EPISODE_CALLS：模型侧一集真跑的条数（折叠后实测 13 条：建索引/建台账/①② preflight/
#     ③ 切章/③ 取证整取/④ 写法整取（含判据表）/③④ fill 装配清单/⑥ 分镜整取/
#     ⑥ scaffold（内含体检）/⑥ apply/⑥ check/⑦ record --verify/⑦ next）——超了就是流程真的变长了。
#   · WALK_CALLS = EPISODE_CALLS + 热路探针 3 条 + 头寸 3 条。3 条探针（同一命令第二次跑，
#     只许说「都登记过了」）真实一章不会跑，删掉就测不出热路退化，所以记在走法预算里；
#     头寸 3 条给打戏章（多一次 combat-index 路由 + 招式切片）与一次跨集拆分——
#     按最贵的那种章留，不是按平均，也不是给放宽留口子。
HOT_PROBE_ROWS = 3
MAX_COMMANDS = episode_calls() + HOT_PROBE_ROWS + 3
AUX_LABELS = ("作者", "反例", "复原")   # 不计入条数与字符的三种行（见 judge()）


def slo():
    """SLO 数值只在 run_log 一处定义——这里 import，不抄第二份。"""
    import run_log
    return (run_log.SLO_CONTEXT_CHARS_ROUND, run_log.SLO_CONTEXT_CHARS_EPISODE)


PER_ROUND_CAP, EPISODE_CAP = None, None      # main() 里赋值；--self-test 也要用同一份


def sh(argv, cwd=None):
    """跑一条命令，返回 (退出码, 回灌字符数, 正文)。"""
    try:
        r = subprocess.run([sys.executable] + argv, cwd=cwd, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=180)
    except subprocess.TimeoutExpired:
        return 99, 0, "超时 180 秒"
    out = (r.stdout or "") + (r.stderr or "")
    return r.returncode, len(out), out


def _padding(n):
    """把原著凑到 TARGET_NOVEL_CHARS 的填充段（落在第 3 章末尾，不参与本章取证）。"""
    unit = ("山门外雪落了一层，值守弟子把灯笼换了新的，"
            "听说内门今年要开试剑大会，名字都还没报上去。")
    s = ""
    while len(s) < n:
        s += unit
    return s[:n]


def build_novel():
    """金样例的三章原文 + 凑量填充 = 一部 2,626 字、单章取证可核对的原著。"""
    chs = []
    for p in sorted(glob.glob(os.path.join(GOLDEN, "chapters", "ch-*.txt")))[:3]:
        with open(p, encoding="utf-8") as f:
            chs.append(f.read().strip())
    if len(chs) < 3:
        return None
    text = "\n\n".join(chs)
    need = TARGET_NOVEL_CHARS - len(text) - 2
    if need > 0:
        text = text + "\n" + _padding(need)
    return text


def fill_judgement_slots(project, ep=1):
    """作者落盘（不占命令）：把金样例的判断位内容填进 `ledger.py fill` 出的骨架。

    骨架里的台词逐字出处由 fill 定位，这里只补场次意图/节拍/事实——
    也就是模型真正要写的部分。用金样例顶替，测的是流程形状，不是文笔。
    """
    from drama_format import SLOT_RE
    path = os.path.join(project, "fidelity", "ep-%03d.json" % ep)
    with open(path, encoding="utf-8") as f:
        skel = json.load(f)
    with open(os.path.join(GOLDEN, "fidelity", "ep-%03d.json" % ep), encoding="utf-8") as f:
        gold = json.load(f)
    gscenes = gold.get("scenes") or []
    by_name = {str(g.get("script_scene") or "").strip(): g for g in gscenes}
    for i, sc in enumerate(skel.get("scenes") or []):
        g = by_name.get(str(sc.get("script_scene") or "").strip()) or \
            (gscenes[i] if i < len(gscenes) else {})
        for k in list(sc.keys()):
            if k in g:
                sc[k] = g[k]
    if isinstance(skel.get("facts"), list) and gold.get("facts"):
        skel["facts"] = gold["facts"][:len(skel["facts"])] or skel["facts"]
    for k in ("source_span", "source_file", "chapter", "chapter_title"):
        if SLOT_RE.search(json.dumps(skel.get(k) or "", ensure_ascii=False)) and k in gold:
            skel[k] = gold[k]
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(skel, f, ensure_ascii=False, indent=2)
        f.write("\n")


def fill_model_slots(project, ep=1):
    """作者落盘（不占命令）：把模型里要判断的五个字典填上——画面/声音/音乐的正文。"""
    path = os.path.join(project, "model", "ep-%03d.json" % ep)
    with open(path, encoding="utf-8") as f:
        model = json.load(f)
    with open(os.path.join(GOLDEN, "model", "ep-%03d.json" % ep), encoding="utf-8") as f:
        golden = json.load(f)
    for g in model.get("summary") or {}:
        model["summary"][g] = "The hall falls silent as the two face each other."
        model["sound"][g] = "Wind moves through the paper ash; cloth shifts."
        model["music"][g] = "Low strings hold a tense sustained note."
    for shot in (model.get("shots") or {}).values():
        if isinstance(shot, dict):
            shot["action"] = "He turns toward the door and stops."
    for shot_no, shot in (model.get("shots") or {}).items():
        sample = (golden.get("shots") or {}).get(str(shot_no))
        if not isinstance(shot, dict) or not isinstance(sample, dict):
            continue
        for key, value in sample.items():
            if key != "action":
                shot[key] = value
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(model, f, ensure_ascii=False, indent=2)
        f.write("\n")


def author_script(project, ep=1):
    """④ 落盘：本集剧本（金样例只取第 1 集那一节——多出来的集会让台账对不上）。"""
    os.makedirs(os.path.join(project, "scripts"), exist_ok=True)
    with open(os.path.join(GOLDEN, "scripts", "ep-001-003.md"), encoding="utf-8") as f:
        whole = f.read()
    first = whole.split("\n## 第 2 集")[0].rstrip() if "\n## 第 2 集" in whole else whole.rstrip()
    path = os.path.join(project, "scripts", "ep-%03d.md" % ep)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(first + "\n")
    return first


def author_assets(project, ep=1):
    """⑥a 落盘：画风锁 + 接线单 + 资产（图号与英文锚点都在资产里，每项目一次）。

    02-人物表.md 不在这里——它是 `build_cast.py` 从台账生成的，拷进来等于绕过「台账是源」。
    prompts/ep-NNN.md 也不在这里——⑥b 由 `drama.py apply` 从 model 编译，拷进来等于测不到编译器。
    """
    # 测试夹具替代了交互式创作步骤，因此把项目级制作选择明确写入临时项目。
    meta_path = os.path.join(project, "drama_meta.json")
    try:
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        meta = {}
    meta.update({
        "seam_strategy": "末帧回流",
    })
    with open(meta_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
        f.write("\n")

    os.makedirs(os.path.join(project, "prompts"), exist_ok=True)
    for fn in ("03-画风锁.md", "04-素材接线单.md"):
        shutil.copy2(os.path.join(GOLDEN, fn), os.path.join(project, fn))
    os.makedirs(os.path.join(project, "assets"), exist_ok=True)
    for fn in glob.glob(os.path.join(GOLDEN, "assets", "*.md")):
        shutil.copy2(fn, os.path.join(project, "assets"))


def break_layer(project, ep=1):
    """反例材料：把本集剧本的**第一句台词**改一个说法，让它对不上原文出处。

    折叠命令最坏的退化不是慢，是「登记了却没核对」——所以三层齐了以后再改坏一次，
    `record --verify` 必须退 3 并且说出是哪一道门拦的。
    """
    from drama_format import DIALOGUE_RE
    sp = os.path.join(project, "scripts", "ep-%03d.md" % ep)
    with open(sp, encoding="utf-8") as f:
        lines = f.read().splitlines()
    for i, ln in enumerate(lines):
        m = DIALOGUE_RE.match(ln.strip())
        if not m:
            continue
        bad = m.group("line").rstrip("。？！") + "，这话原文里没有。"
        lines[i] = ln.replace(m.group("line"), bad, 1)
        break
    with open(sp, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


def restore_layer(project, ep=1):
    """把剧本还原成金样例那一版（反例只测门禁还红不红，不留脏材料）。"""
    author_script(project, ep)


def golden_characters():
    """金样例台账里的人物（⑦ 登记时按 `--character` 报给台账，台账才是人物表的源）。"""
    try:
        with open(os.path.join(GOLDEN, "ledger.json"), encoding="utf-8") as f:
            cast = json.load(f).get("characters") or []
    except (OSError, ValueError):
        return []
    out = []
    for c in cast:
        if isinstance(c, dict):
            out.append("|".join([c.get("name", ""), c.get("role", ""),
                                  c.get("relation", ""), c.get("voice", "")]))
        else:
            out.append(str(c))
    return out


def walk(project, novel):
    """照 SKILL.md 的七步走一遍，返回每步的 (步, 命令, 退出码, 回灌字符)。

    形状是「折叠后」的那一套：①② 一条 preflight、清单骨架由 `ledger.py fill` 装配、
    ⑥ 由 `drama.py scaffold`（内含体检）→ 填模型 → `apply` 编译、`check` 收诊断，
    ⑦ 由 `record --verify` 收尾。判据一条没少——fill 末尾自带剧本机检，六道门在 record 里照旧全跑。
    """
    s = lambda n: os.path.join(SCRIPTS, n)          # noqa: E731
    rows = []

    def step(label, argv, expect_rc=0):
        rc, chars, out = sh(argv, cwd=project)
        rows.append({"label": label, "argv": argv, "rc": rc, "chars": chars,
                     "expect": expect_rc, "out": out})
        return rc, out

    step("开工 建索引", [s("novel_index.py"), novel, "--out", project])
    step("开工 建台账", [s("ledger.py"), "init", "--project", project,
                         "--name", "预算试跑", "--total-chars", str(TARGET_NOVEL_CHARS)])
    step("①② 开工一条", [s("ledger.py"), "preflight", "--project", project,
                          "--chapter", "1"])
    step("③ 切本章", [s("novel_index.py"), "--slice", project, "--from", "1", "--to", "1"])
    step("③ 取证判据整取", [s("stage_plan.py"), "--stage", "evidence",
                            "--emit-required", "--project", project])
    step("④ 写法判据整取", [s("stage_plan.py"), "--stage", "write",
                            "--emit-required", "--project", project])
    author_script(project)
    step("③④ 装配清单骨架", [s("ledger.py"), "fill", "--project", project,
                              "--episode", "1"])
    fill_judgement_slots(project)
    step("⑥ 分镜判据整取", [s("stage_plan.py"), "--stage", "h3",
                            "--emit-required", "--project", project])
    author_assets(project)
    step("⑥ 生成模型骨架", [s("drama.py"), "scaffold", "--project", project,
                            "--episode", "1"])
    fill_model_slots(project)
    step("⑥ 编译镜头提示词", [s("drama.py"), "apply", "--project", project,
                              "--episode", "1"])
    step("⑥ 全量诊断", [s("drama.py"), "check", "--project", project,
                        "--episode", "1"])
    rec = [s("ledger.py"), "record", "--verify", "--project", project, "--episode", "1",
           "--chapter", "1", "--events", "祠堂撕婚·旧照片现形",
           "--emotion-beat", "3|反转·揭示|照片背面的字"]
    for c in golden_characters():
        rec += ["--character", c]
    step("⑦ 登记并收尾", rec)
    step("⑦ 收尾问下一步", [s("ledger.py"), "next", "--project", project])
    # 折叠的坏味道不是慢，是「登记了却没核对」：改坏本集产物再收尾一次，必须退 3 并说出原因
    break_layer(project)
    step("反例 改坏再收尾", rec, expect_rc=3)
    restore_layer(project)
    step("复原 再收尾", rec)
    # 稳定章不该再付冷启动的钱：同一条整取命令第二次跑只许说「都登记过了」
    step("热路 取证整取二次", [s("stage_plan.py"), "--stage", "evidence",
                                "--emit-required", "--project", project])
    step("热路 写法整取二次", [s("stage_plan.py"), "--stage", "write",
                                "--emit-required", "--project", project])
    step("热路 分镜整取二次", [s("stage_plan.py"), "--stage", "h3",
                                "--emit-required", "--project", project])
    return rows


def judge(rows):
    """预算判定 → [(✗/⚠, 文案)]；红牌让调用方退 1。"""
    round_cap, episode_cap = PER_ROUND_CAP, EPISODE_CAP
    issues = []
    # 「作者/反例/复原」不是这一章真跑的命令：前者是 python 侧顶替模型落盘，
    # 后两条是故意改坏再还原的门禁探针——把它们算进条数会让尺子量错东西。
    cmds = [r for r in rows if not r["label"].startswith(AUX_LABELS)]
    probes = [r for r in cmds if r["label"].startswith("热路")]
    real = len(cmds) - len(probes)
    total = sum(r["chars"] for r in cmds)
    hot = sum(r["chars"] for r in probes)
    cold = total - hot
    if len(cmds) > MAX_COMMANDS:
        issues.append(("✗", f"一章走了 {len(cmds)} 条命令（走法预算 {MAX_COMMANDS}）——"
                            f"多出来的是哪一步：按回灌字符排序看最贵的前三条"))
    if real > episode_calls():
        issues.append(("✗", f"真实流程 {real} 条命令 > 每集调用预算 {episode_calls()}"
                            f"（热路探针 {len(probes)} 条没算进来）——"
                            f"要么某一步又拆回多条了，要么该折叠的没折叠：看 labels 里有没有"
                            f"同一阶段连着两条整取/两条状态命令"))
    for r in rows:
        if r["rc"] != r["expect"]:
            issues.append(("✗", f"{r['label']} 退出码 {r['rc']}（应为 {r['expect']}）："
                                 f"{r['out'].strip().splitlines()[-1][:120] if r['out'].strip() else '无输出'}"))
    for r in cmds:
        if r["chars"] > round_cap:
            issues.append(("✗", f"{r['label']} 单条回灌 {r['chars']:,} 字符 > 单轮预算 "
                                f"{round_cap:,}——这一步在往上下文里灌整本，改切片"))
    if cold > episode_cap:
        issues.append(("✗", f"一章（不含热路复跑）回灌 {cold:,} 字符 > 每集预算 "
                            f"{episode_cap:,}——上一轮就是在这条上把一章跑不完的"))
    if hot and cold:
        if hot >= cold * 0.35:
            issues.append(("⚠", f"热路复跑合计 {hot:,} 字符，已达冷启动 {cold:,} 的 "
                                f"{hot * 100 // max(1, cold)}%——登记过的节还在重读，"
                                f"refs_read 那条链没接上"))
    for r in cmds:
        if ("问下一步" in r["label"] or "开工一条" in r["label"]) and r["chars"] > 1200:
            issues.append(("⚠", f"{r['label']} 一次回灌 {r['chars']:,} 字符——"
                                f"状态机该给一条命令，不该给一份小作文"))
    return issues, len(cmds), total


def budget_report(rows, verbose=False):
    issues, n_cmds, total = judge(rows)
    real = len([r for r in rows if not r["label"].startswith(AUX_LABELS)
                and not r["label"].startswith("热路")])
    round_cap, episode_cap = PER_ROUND_CAP, EPISODE_CAP
    print(f"一章 {n_cmds} 条命令（真实流程 {real} 条 · 调用预算 {episode_calls()}）· "
          f"回灌合计 {total:,} 字符"
          f"（每集预算 {episode_cap:,} · 单条 {round_cap:,}）")
    if verbose:
        for r in rows:
            print(f"  {r['label']:　<12} rc={r['rc']}  {r['chars']:>6,} 字符  "
                  + " ".join(os.path.basename(x) if x.endswith(".py") else x
                             for x in r["argv"][1:4]))
    for mark, msg in issues:
        print(f"{mark} {msg}")
    return 1 if any(m == "✗" for m, _ in issues) else 0, issues


def cmd_self_test(_a):
    global PER_ROUND_CAP, EPISODE_CAP
    PER_ROUND_CAP, EPISODE_CAP = slo()
    # 反例：造三种超标形状，判定必须每种都点出来
    fake = [{"label": "③ 取证判据整取", "rc": 0, "expect": 0, "out": "x", "argv": [],
             "chars": PER_ROUND_CAP + 1}]
    assert any("单条回灌" in m for _mk, m in judge(fake)[0]), "单条超上下文预算必须被抓"
    fake2 = [{"label": "步 %d" % i, "rc": 0, "expect": 0, "out": "x", "argv": [],
              "chars": 100} for i in range(MAX_COMMANDS + 1)]
    assert any("走了" in m for _mk, m in judge(fake2)[0]), "命令条数超预算必须被抓"
    fake3 = [{"label": "步 %d" % i, "rc": 0, "expect": 0, "out": "x", "argv": [],
              "chars": EPISODE_CAP // MAX_COMMANDS + 1} for i in range(MAX_COMMANDS)]
    assert any("每集预算" in m for _mk, m in judge(fake3)[0]), "整章回灌超每集预算必须被抓"
    # 走法预算（含探针与头寸）没超，但真跑的条数超了每集调用预算——这条必须单独抓得住：
    # 否则「折叠」只在这张测试表里省了轮次，真实一章一条没少。
    fake4 = ([{"label": "步 %d" % i, "rc": 0, "expect": 0, "out": "x", "argv": [],
               "chars": 100} for i in range(episode_calls() + 1)] +
             [{"label": "热路 步 %d" % i, "rc": 0, "expect": 0, "out": "x", "argv": [],
               "chars": 100} for i in range(HOT_PROBE_ROWS)])
    assert len(fake4) <= MAX_COMMANDS, "反例本身要落在走法预算内，才测得到第二条尺子"
    assert any("真实流程" in m for _mk, m in judge(fake4)[0]), \
        "真跑条数超每集调用预算必须被抓（走法预算挡不住的那一部分）"
    assert any("退出码" in m for _mk, m in judge([{"label": "⑤ 机检本集", "rc": 1,
                                                   "expect": 0, "out": "FAIL\n", "argv": [],
                                                   "chars": 10}])[0]), \
        "该绿却红了必须算红牌（预算内的失败也是没交付）"
    warm = ([{"label": "冷启 取证", "rc": 0, "expect": 0, "out": "x", "argv": [],
              "chars": 12000}] +
            [{"label": "热路 取证", "rc": 0, "expect": 0, "out": "x", "argv": [],
              "chars": 6000}])
    assert any("重读" in m or "热路" in m for _mk, m in judge(warm)[0]), \
        "热路复跑还在大量回灌必须被抓（登记机制失灵）"
    print("✓ self-test 通过（单条超标 / 条数超标 / 整章超标 / 真跑条数超调用预算 / "
          "退出码不对 / 热路没变便宜）")
    return 0


def main():
    global PER_ROUND_CAP, EPISODE_CAP
    p = argparse.ArgumentParser(description="一章的流程预算回归")
    p.add_argument("--verbose", action="store_true", help="列出每一步的回灌字符")
    p.add_argument("--keep", action="store_true", help="保留临时项目目录")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    if a.self_test:
        return cmd_self_test(a)
    if not os.path.isdir(SCRIPTS):
        print(f"✗ 找不到 scripts/（应在 {ROOT}）——用 --self-test 排查", file=sys.stderr)
        return 2
    if not os.path.isdir(GOLDEN):
        print(f"✗ 金样例缺失：{GOLDEN}——本测试要用它顶替「作者落盘」三层；"
              f"跑 python {os.path.join(SCRIPTS, 'verify_all.py')} --self-test 先看 fixture 是否完好",
              file=sys.stderr)
        return 2
    PER_ROUND_CAP, EPISODE_CAP = slo()
    novel_text = build_novel()
    if not novel_text:
        print(f"✗ {GOLDEN} 里凑不出三章原文——本测试的原著来自金样例", file=sys.stderr)
        return 2
    tmp = tempfile.mkdtemp(prefix="e2e_budget_")
    project = os.path.join(tmp, "预算试跑")
    os.makedirs(project, exist_ok=True)
    novel = os.path.join(tmp, "原著.txt")
    with open(novel, "w", encoding="utf-8", newline="\n") as f:
        f.write(novel_text)
    print(f"原著 {len(novel_text):,} 字符（目标 {TARGET_NOVEL_CHARS:,}）· 临时项目 {project}")
    try:
        rows = walk(project, novel)
        rc, issues = budget_report(rows, a.verbose)
    finally:
        if a.keep:
            print(f"· 临时目录留着：{project}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    if rc == 0:
        print("✓ 一章的流程形状在预算内——跑慢的三种形态（整本灌、逐节问、复述接力）都没回来")
    else:
        print("⛔ 预算破了：上面每条都指出是哪一步变贵了。修流程形状，别放宽这里的上限。")
    return rc


if __name__ == "__main__":
    sys.exit(main())
