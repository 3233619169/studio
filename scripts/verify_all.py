# AI生成
#!/usr/bin/env python3
"""verify_all.py — 一条命令跑完整套门禁（台账 / 人物表 / 剧本 / 保真 / 分镜 / 交付）

把原来散在五个脚本里的检查串成一条命令，避免「漏跑一道就当交齐了」。

用法：
    python verify_all.py --project ./我的项目              # 交付前全跑（默认并行）
    python verify_all.py --project ./我的项目 --draft       # 写作中途：只跑台账/人物/剧本/分镜
    python verify_all.py --project ./我的项目 --all         # 交付门禁逐集全查
    python verify_all.py --project ./我的项目 --episode 7 --brief        # 单集迭代：只查第 7 集、无问题不展开
    python verify_all.py --project ./我的项目 --episode 7 --segment 3    # 只重跑第 7 集第 3 段
    python verify_all.py --project ./我的项目 --episode 7
    python verify_all.py --project ./我的项目 --duration 12   # 段头没写秒数时的兜底值（秒数优先写在段头）
    python verify_all.py --project ./我的项目 --inproc      # 最快：同进程跑，不起子进程
    python verify_all.py --project ./我的项目 --jobs 1      # 排错用：串行、逐段输出
    python verify_all.py --project ./我的项目 --no-log      # 本轮不往 docs/run-log.jsonl 记
    python verify_all.py --project ./我的项目 --skill       # 改了 references/ 或检查器常量：顺带查文档↔机检一致性
    python verify_all.py --project ./我的项目 --allow-dissolve            # 剧本确有叠化要求时透传给 check_h3
    python verify_all.py --project ./我的项目 --allow-unverified-source   # 确实拿不到原著原文时透传给 check_fidelity
    python verify_all.py --self-test

速度说明（实测 130 集）：
    串行子进程 ≈ 4.0s（5 次解释器启动占 3.5s）
    并行子进程 ≈ 1.2s（默认；各道互不依赖，输出仍按顺序）
    同进程     ≈ 0.3s（--inproc；不再启动子进程）
  子进程默认加 -S：本机 site 初始化要 ~0.5s/次，而本技能脚本全是标准库。
  若以后引入三方依赖，设环境变量 N2SD_NO_S=1 关掉 -S。

退出码：0 全过 · 1 有 FAIL · 2 用法错误或项目不存在
"""

import argparse
import contextlib
import importlib
import io
import json
import os
import sys
import time

# Windows GBK 控制台/管道没有 ✓✗⚠⛔，重定向输出会 UnicodeEncodeError——统一转 UTF-8（3.7+）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
# 内置 python（OfficeAce 自带 3.13 embeddable）脚本模式 sys.path 不含脚本目录：
# inproc 模式靠 importlib.import_module 加载同目录脚本（ledger/build_cast 等），
# 目录不在 path 会 ModuleNotFoundError——显式兜底（正常环境幂等）。
if HERE not in sys.path:
    sys.path.insert(0, HERE)
BAR = 62


def child_cmd(script):
    cmd = [sys.executable]
    if not os.environ.get("N2SD_NO_S"):
        cmd.append("-S")          # 跳过 site 初始化：本技能脚本纯标准库
    cmd.append(os.path.join(HERE, script))
    return cmd


def run_subprocess(script, args):
    import subprocess                     # 只为子进程模式导入：--inproc 时省 ~70ms
    path = os.path.join(HERE, script)
    if not os.path.isfile(path):
        return 2, "", f"✗ 找不到脚本：{script}"
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    p = subprocess.run(child_cmd(script) + args, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", env=env)
    out, err = (p.stdout or "").strip(), (p.stderr or "").strip()
    rc = p.returncode
    # 脚本自己崩了（KeyError 等）不能当成「机检未通过」：1 = 有 FAIL，2 = 脚本崩/用法错
    if rc == 1 and "Traceback (most recent call last)" in err:
        rc = 2
    return rc, out, err


def run_inproc(script, args):
    """同进程执行：省掉解释器启动，但少一层故障隔离（排错时用子进程）。"""
    mod = importlib.import_module(script[:-3])
    old_argv = sys.argv
    sys.argv = [script] + list(args)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = mod.main()
    except SystemExit as e:                     # argparse 出错时会 sys.exit
        rc = e.code if isinstance(e.code, int) else 2
    finally:
        sys.argv = old_argv
    return (rc or 0), buf.getvalue().strip(), ""


def has_episode_files(path):
    """目录里有没有真稿件（`_模板.md` 不算，否则 init 完就误判成有内容）。"""
    if not os.path.isdir(path):
        return False
    return any(f.endswith(".md") and not f.startswith("_") for f in os.listdir(path))


def plan_steps(project, duration=None, all_eps=False, episode=None, draft=False, skill=False,
               allow_dissolve=False, allow_unverified_source=False, brief=False, segment=None):
    """按执行顺序列出五道门禁。why 非空表示跳过。

    episode/segment 是「集号串」（"7" 或 "7,8"）：作用域只决定这次核对哪些集，
    判据一条不放宽——交付日仍须 `--all` 全量跑一次真门。brief=True 时各道折叠输出，
    全绿的集不展开（单集迭代时一屏看完，不必回灌 30 集的 warn 明细）。
    """
    steps = []
    ep_args = ["--episode", str(episode)] if episode else []
    brief_args = ["--summary-only"] if brief else []
    has_ledger = os.path.isfile(os.path.join(project, "ledger.json"))

    if has_ledger:
        steps.append({"title": "台账 ↔ 剧本", "script": "ledger.py",
                      "args": ["verify", "--project", project], "why": ""})
        steps.append({"title": "人物表 ↔ 台账", "script": "build_cast.py",
                      "args": ["--project", project, "--check"], "why": ""})
    else:
        steps.append({"title": "台账 ↔ 剧本", "script": "", "args": [], "why": "没有 ledger.json"})

    scripts_dir = os.path.join(project, "scripts")
    # 资产锁先跑：中文 16 项 ↔ 英文锁覆盖、比例单源、音色三元组、短锁预算。
    # 它判的是"投给模型的那段字"，比剧本更上游——这里错了，后门全绿也没用。
    assets_dir = os.path.join(project, "assets")
    if any(os.path.isfile(os.path.join(assets_dir, fn))
           for fn in ("人物提示词.md", "场景提示词.md", "道具提示词.md")):
        steps.append({"title": "资产锁 ↔ 中英同源", "script": "check_assets_lock.py",
                      "args": ["--project", project], "why": ""})
    else:
        steps.append({"title": "资产锁 ↔ 中英同源", "script": "", "args": [],
                      "why": "assets/ 里还没有资产提示词"})

    if has_episode_files(scripts_dir):
        steps.append({"title": "剧本机检", "script": "check_script.py",
                      "args": [scripts_dir, "--project", project] + ep_args + brief_args, "why": ""})
        fid_args = ["--project", project] + ep_args + brief_args
        if allow_unverified_source:
            fid_args.append("--allow-unverified-source")
        steps.append({"title": "改编保真", "script": "check_fidelity.py",
                      "args": fid_args, "why": ""})
    else:
        steps.append({"title": "剧本机检", "script": "", "args": [], "why": "scripts/ 里还没有剧本"})
        steps.append({"title": "改编保真", "script": "", "args": [], "why": "scripts/ 里还没有剧本"})

    prompts_dir = os.path.join(project, "prompts")
    if has_episode_files(prompts_dir):
        # 段时长优先读段头（`## 段 1 · 13s`）；--duration 只在用户显式传时作为兜底透传
        h3_args = [prompts_dir] + ep_args + brief_args
        if segment:
            h3_args += ["--segment", str(segment)]
        if duration:
            h3_args += ["--duration", str(duration)]
        if allow_dissolve:
            h3_args.append("--allow-dissolve")
        steps.append({"title": "分镜机检", "script": "check_h3.py",
                      "args": h3_args, "why": ""})
    else:
        steps.append({"title": "分镜机检", "script": "", "args": [], "why": "prompts/ 里还没有分镜（只有模板不算）"})

    # 内容门：格式全绿不等于内容能拍（景别全一样 / 代词写反 / 台词念不完 / 心声张嘴）
    # 门的名字从 `quality_score.CODES` 生成（GATE_TITLE）：这里再抄一份「C1-C14」，
    # 加判据时 run-log 的键就和实际判据分家了。
    qc_title = importlib.import_module("quality_score").GATE_TITLE
    prompts_ready = has_episode_files(os.path.join(project, "prompts"))
    if prompts_ready and has_episode_files(os.path.join(project, "scripts")):
        qc_args = ["--project", project]
        if all_eps:
            qc_args.append("--all")
        elif episode:
            qc_args += ["--episode", str(episode)]
        steps.append({"title": qc_title, "script": "quality_score.py",
                      "args": qc_args, "why": ""})
    else:
        steps.append({"title": qc_title, "script": "", "args": [],
                      "why": "剧本或分镜没齐，内容门无输入"})

    if draft:
        steps.append({"title": "交付门禁", "script": "", "args": [], "why": "--draft 模式不查"})
    else:
        args = ["--project", project] + (["--summary-only"] if brief else [])
        if all_eps:
            args.append("--all")
        elif episode:
            args += ["--episode", str(episode)]
        steps.append({"title": "交付门禁", "script": "check_delivery.py", "args": args, "why": ""})
    if skill:
        # 改 skill 本体（references/ 或 check_*.py 常量）时才有意义：查文档与机检是否还同一套口径
        steps.append({"title": "文档 ↔ 机检 一致性", "script": "check_consistency.py",
                      "args": ["--quiet"], "why": ""})
        # 分发前最后一道：清单外的顶层条目别带走，包内点名的文件必须都在包里
        steps.append({"title": "打包清单 ↔ 包内引用", "script": "package_skill.py",
                      "args": ["--check"], "why": ""})
    return steps


def execute(steps, inproc=False, jobs=0):
    def one(st):
        if st["why"]:
            return {"rc": 0, "skipped": True, "secs": 0.0, "out": "", "err": ""}
        t0 = time.perf_counter()
        try:
            if inproc:
                rc, out, err = run_inproc(st["script"], st["args"])
            else:
                rc, out, err = run_subprocess(st["script"], st["args"])
        except Exception as e:                  # 单道崩掉不能带崩整轮
            rc, out, err = 2, "", f"✗ {st['script']} 执行异常：{type(e).__name__}: {e}"
        return {"rc": rc, "skipped": False, "secs": time.perf_counter() - t0,
                "out": out, "err": err}

    live = [s for s in steps if not s["why"]]
    workers = jobs if jobs > 0 else min(len(live), os.cpu_count() or 4)
    if inproc or workers <= 1 or len(live) <= 1:
        return [one(s) for s in steps]
    # 延迟导入：concurrent.futures 会连带拉进 multiprocessing，纯 --inproc 时白付 ~150ms
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(one, steps))         # map 保序，输出仍按门禁顺序


def run_all(project, duration=None, all_eps=False, episode=None, draft=False,
            inproc=False, jobs=0, skill=False, allow_dissolve=False,
            allow_unverified_source=False, brief=False, segment=None, log=True,
            stage=None, tool_calls=0, context_chars=0, skill_edits=0):
    """跑完并打印；返回 [(标题, 退出码, 是否跳过)]，顺序固定。

    log=True 时顺手往 docs/run-log.jsonl 记一轮（回灌字符数 + 连续 FAIL 轮数）：
    这套流程的瓶颈不在脚本而在「模型读了多少、返工了几轮」，不记下来就永远是体感。
    """
    steps = plan_steps(project, duration, all_eps, episode, draft, skill,
                       allow_dissolve, allow_unverified_source, brief, segment)
    if not log:
        return _emit_steps(steps, inproc, jobs, print)
    buf = io.StringIO()
    real_print = print

    def emit(s=""):
        real_print(s)
        buf.write(s + "\n")

    results = _emit_steps(steps, inproc, jobs, emit)
    _log_round(project, results, buf.getvalue(), episode, segment, all_eps, stage, tool_calls, context_chars, skill_edits)
    return results


def _emit_steps(steps, inproc, jobs, emit):
    """统一的「跑一遍 + 按门禁顺序输出」；emit 决定这份输出只进屏幕还是同时进尺子。"""
    results = execute(steps, inproc, jobs)
    for st, r in zip(steps, results):
        tag = f"  {r['secs']:.2f}s" if not r["skipped"] else ""
        emit(f"\n── {st['title']} " + "─" * max(0, BAR - len(st["title"])) + tag)
        if r["skipped"]:
            emit(f"跳过：{st['why']}")
        else:
            if r["out"]:
                emit(r["out"])
            if r["err"]:
                emit(r["err"])
    return [(st["title"], r["rc"], r["skipped"]) for st, r in zip(steps, results)]


RUN_LOG_REL = os.path.join("docs", "run-log.jsonl")
STOP_LOSS_ROUNDS = 3       # 同一集连续这么多轮仍未过同一套门 → 停下问人，别再自动重写


def _run_log_path(project):
    return os.path.join(project, RUN_LOG_REL)


def _append_run_entry(project, entry):
    """往本轮指标账追加一行；任何磁盘/序列化失败都只返回 False，绝不上抛。"""
    try:
        path = _run_log_path(project)
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
        with open(path, "a", encoding="utf-8", newline="\n") as stream:
            stream.write(line)
            stream.flush()
        return True
    except (OSError, TypeError, ValueError):
        return False


def read_entries(project):
    """读回本轮指标账：返回 (rows, 坏行数)；没有文件就是空账。

    只解析 JSON 对象行，坏行计数但不抛异常（旧记录损坏不能拖垮止损判断）。
    """
    rows, bad = [], 0
    try:
        with open(_run_log_path(project), "r", encoding="utf-8") as stream:
            for line in stream:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    bad += 1
                    continue
                if isinstance(row, dict):
                    rows.append(row)
                else:
                    bad += 1
    except FileNotFoundError:
        return [], 0
    except OSError:
        return [], 0
    return rows, bad


def _entry_failed(row):
    """一行指标账是否算「没过」：优先显式 exit，其次看 gates 里有没有非 0。"""
    rc = row.get("exit")
    if rc is None:
        gates = row.get("gates")
        if isinstance(gates, dict):
            rc = 0 if all(v in (0, None) for v in gates.values()) else 1
    return rc not in (0, None)


def _entry_covers_episode(row, ep):
    """这一轮的记录覆盖了第 ep 集吗（episode 可能是 None/"1"/"7,8"）。"""
    value = row.get("episode")
    if value is None:
        return False
    parts = [piece.strip() for piece in str(value).replace("，", ",").split(",")]
    return str(ep) in parts


def consecutive_fail_rounds(rows, ep):
    """同一集从最近往回数：连续多少轮未过；遇到通过的轮次即停。"""
    rounds = 0
    for row in reversed(rows):
        if not _entry_covers_episode(row, ep):
            continue
        if _entry_failed(row):
            rounds += 1
        else:
            break
    return rounds


def _log_round(project, results, text, episode, segment, all_eps, stage=None, tool_calls=0, context_chars=0, skill_edits=0):
    """记一轮指标账（门禁回灌字符 + 连续 FAIL 轮数）；记录失败不能带崩门禁。"""
    try:
        gates = {t: rc for t, rc, skipped in results if not skipped}
        scope = episode if not all_eps else "all"
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "gates": gates,
            "out_bytes": len(text),
            "episode": episode,
            "scope": scope,
            "segment": segment,
            "note": "all" if all_eps else "",
            "stage": stage,
            "tool_calls": tool_calls,
            "context_chars": len(text) + context_chars,
            "skill_edits": skill_edits,
            # 旧读者（drama.py stats）按 exit 统计 FAIL 轮；空 gates 视为通过。
            "exit": 0 if all(rc in (0, None) for rc in gates.values()) else 1,
        }
        _append_run_entry(project, entry)
    except Exception:
        return                      # 尺子失灵不能带崩门禁



def summarize(results, secs=None):
    ran = [r for r in results if not r[2]]
    bad = [(t, rc) for t, rc, _ in results if rc == 1]
    broken = [(t, rc) for t, rc, _ in results if rc not in (0, 1)]
    print("\n" + "=" * BAR)
    for title, rc, skipped in results:
        mark = "·" if skipped else ("✓" if rc == 0 else ("✗" if rc == 1 else "!"))
        print(f"{mark} {title}")
    tail = f"（{secs:.2f}s）" if secs is not None else ""
    if not ran:
        print("\n✗ 没有任何可检查的内容（scripts/ 与 prompts/ 都是空的）——先写本集剧本，"
          "下一步问一条命令：python \"<技能目录>/ledger.py\" next --project \"<项目目录>\"")
        return 1
    if bad or broken:
        print(f"\n✗ 未通过 {len(bad) + len(broken)} 项，修到全 ✓ 再交付。{tail}")
        return 1
    print(f"\n✓ 全套门禁通过。{tail}")
    return 0


def cmd_selftest(_a):
    import tempfile

    d = tempfile.mkdtemp()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = summarize(run_all(d, draft=True))
    text = buf.getvalue()
    assert rc == 1, "空项目应判失败（没剧本没分镜）"
    assert "台账 ↔ 剧本" in text and "分镜机检" in text and "改编保真" in text, "六道门禁分段都应出现"
    assert "--draft 模式不查" in text, "draft 模式应跳过交付门禁"

    # 有台账但人物表没生成 → 配对检查应抓到
    with open(os.path.join(d, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump({"project": "测试", "characters": ["叶飞"]}, f, ensure_ascii=False)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        results = run_all(d, draft=True)
    cast_rc = {t: rc for t, rc, _ in results}.get("人物表 ↔ 台账")
    assert cast_rc == 1, f"缺 02-人物表.md 时应失败，实际 {cast_rc}"
    assert "build_cast" in buf.getvalue(), "应提示跑 build_cast 生成"

    # 同进程 / 并行 / 串行三种执行方式结论必须一致
    with contextlib.redirect_stdout(io.StringIO()):
        serial = run_all(d, draft=True, jobs=1)
        par = run_all(d, draft=True, jobs=0)
        inp = run_all(d, draft=True, inproc=True)
    assert [r[1] for r in serial] == [r[1] for r in par] == [r[1] for r in inp], \
        "串行/并行/同进程的门禁结论不一致"
    assert [r[0] for r in par] == [r[0] for r in inp], "同进程模式的门禁顺序变了"
    assert any(r[0] == "人物表 ↔ 台账" and r[1] == 1 for r in inp), "同进程模式应抓到缺人物表"

    # 金样例回归：tests/fixtures/golden 必须五道全绿（防口径/规则改动悄悄打破合规样例）
    golden = os.path.normpath(os.path.join(HERE, os.pardir, "tests", "fixtures", "golden"))
    if os.path.isdir(golden):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            gresults = run_all(golden, all_eps=True)
        bad = [(t, rc) for t, rc, _ in gresults if rc != 0]
        assert not bad, f"金样例应五道全绿：{bad}\n{buf.getvalue()[-2500:]}"

    # 文档 ↔ 机检 一致性门：改 skill 本体时这道门必须全绿，且 --skill 能把它挂进流水线
    rc_c, out_c, err_c = run_subprocess("check_consistency.py", [])
    assert rc_c == 0, f"文档与机检已分叉（rc={rc_c}）：\n{out_c[-1800:]}\n{err_c[-600:]}"
    rc_s, out_s, err_s = run_subprocess("check_consistency.py", ["--self-test"])
    assert rc_s == 0, f"一致性门的反例覆盖没通过：\n{out_s[-800:]}\n{err_s[-600:]}"
    with contextlib.redirect_stdout(io.StringIO()):
        sk = run_all(golden if os.path.isdir(golden) else d, draft=True, skill=True)
    assert any(t == "文档 ↔ 机检 一致性" and code == 0 for t, code, _ in sk), \
        f"--skill 没把一致性门挂进流水线：{[t for t, _, _ in sk]}"
    assert any(t == "打包清单 ↔ 包内引用" and code == 0 for t, code, _ in sk), \
        f"--skill 没把打包门挂进流水线：{[t for t, _, _ in sk]}"
    rc_p, out_p, err_p = run_subprocess("package_skill.py", ["--self-test"])
    assert rc_p == 0, f"打包清单自检查不过：\n{out_p[-600:]}\n{err_p[-400:]}"

    # 两个「显式放行」开关必须真的透传到子检查器——以前 --allow-dissolve 只有文档里有，
    # verify_all 传不出去，用户只能绕开门单跑 check_h3。（用金样例：只有它 scripts/ 与 prompts/ 都有内容）
    def args_of(steps, title):
        return next(s["args"] for s in steps if s["title"] == title)
    if os.path.isdir(golden):
        base = plan_steps(golden)
        assert "--allow-dissolve" not in args_of(base, "分镜机检")
        assert "--allow-unverified-source" not in args_of(base, "改编保真")
        loosened = plan_steps(golden, allow_dissolve=True, allow_unverified_source=True)
        assert "--allow-dissolve" in args_of(loosened, "分镜机检"), \
            "verify_all 没把 --allow-dissolve 传给 check_h3"
        assert "--allow-unverified-source" in args_of(loosened, "改编保真"), \
            "verify_all 没把 --allow-unverified-source 传给 check_fidelity"

        # 作用域与折叠必须真的透传到每一道门——只在 verify_all 层收下参数、子检查器照样全项目扫，
        # 就等于「省回灌」是句空话。
        scoped = plan_steps(golden, episode="7,8", brief=True, segment="3")
        for title in ("剧本机检", "改编保真", "分镜机检", "交付门禁"):
            a = args_of(scoped, title)
            assert "--episode" in a and "7,8" in a, f"{title} 没收到 --episode：{a}"
            assert "--summary-only" in a, f"{title} 在 --brief 下没折叠：{a}"
        assert "--segment" in args_of(scoped, "分镜机检"), "check_h3 没收到 --segment"
        assert "--episode" not in args_of(plan_steps(golden), "剧本机检"), \
            "不传作用域时必须保持全项目扫（旧用法不能被悄悄改掉）"

    # 尺子：跑一轮就该有一条记录，字符数就是本轮回灌量；--no-log 那条路不该写文件。
    # 用临时项目，别把日志写进金样例（金样例目录是只读基线）。
    with contextlib.redirect_stdout(io.StringIO()):
        run_all(d, draft=True, episode="1", log=True)
    rows, bad = read_entries(d)
    assert bad == 0 and rows, f"run-log 没记上这一轮：{len(rows)}/{bad}"
    assert rows[-1]["episode"] == "1" and rows[-1]["out_bytes"] > 0, f"记录内容不对：{rows[-1]}"
    before = len(read_entries(d)[0])
    with contextlib.redirect_stdout(io.StringIO()):
        run_all(d, draft=True, episode="1", log=False)
    assert len(read_entries(d)[0]) == before, "log=False 也写了记录——--no-log 是假的"

    print("✓ self-test 通过（分段编排 / draft 跳过 / 人物表缺失 / 并行与同进程结论一致 / 金样例全绿 / "
          "文档↔机检一致性门及其反例 / 两个放行开关透传 / 作用域与折叠透传 / run-log 记账）")
    return 0


def main():
    p = argparse.ArgumentParser(description="一条命令跑完整套门禁")
    p.add_argument("--project", default=".", help="项目目录（默认当前目录）")
    p.add_argument("--duration", type=float,
                   help="段时长兜底值：只给没有段头秒数的段用（秒数应写在段头 `## 段 1 · 13s`，"
                        "一集各段时长不同，用同一个值检查全部段会漏判末镜超时）")
    p.add_argument("--episode", help="只查这些集（逗号分隔，如 7 或 7,8）；透传给剧本/保真/分镜/交付四道门。"
                                    "交付日的真门是 --all 全量跑，单集迭代期用这个省回灌")
    p.add_argument("--segment", help="只重跑本集这几段（逗号分隔）：透传给 check_h3，段级 FAIL 不必重吐全篇")
    p.add_argument("--brief", action="store_true",
                   help="各道门折叠输出：无问题的集不展开，FAIL 明细照打（判定与退出码不变）")
    p.add_argument("--all", action="store_true", help="交付门禁逐集全查")
    p.add_argument("--draft", action="store_true", help="写作中途：跳过交付门禁")
    p.add_argument("--no-log", action="store_true", help="本轮不往 docs/run-log.jsonl 记（默认为 1 次自动记）")
    p.add_argument("--inproc", action="store_true", help="同进程执行，最快（少一层故障隔离）")
    p.add_argument("--jobs", type=int, default=0, help="并行进程数：0=自动，1=串行排错")
    p.add_argument("--skill", action="store_true",
                   help="顺带跑「文档 ↔ 机检」一致性自检（改 references/ 或检查器常量时用）")
    p.add_argument("--allow-dissolve", action="store_true",
                   help="透传给 check_h3：本集剧本确有「【转场】叠化」要求时放行叠化（降为 WARN）")
    p.add_argument("--allow-unverified-source", action="store_true",
                   help="透传给 check_fidelity：确实拿不到原文时放行「无从核对」的出处（降为 WARN，报表仍记未核对）")
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--stage", help="当前所处的阶段（如 write, plan 等）")
    p.add_argument("--tool-calls", type=int, default=0, help="本轮调用工具的次数")
    p.add_argument("--context-chars", type=int, default=0, help="本轮烧掉的总上下文（除输出外）")
    p.add_argument("--skill-edits", type=int, default=0, help="是否修改了技能本体")
    a = p.parse_args()

    if a.self_test:
        return cmd_selftest(a)
    if not os.path.isdir(a.project):
        print(f"✗ 项目目录不存在：{a.project}", file=sys.stderr)
        import ledger                                 # 先指回上级项目根/近邻同名项目，别让盲 init 废掉老进度
        ledger.no_ledger(a.project)
        return 2
    t0 = time.perf_counter()
    results = run_all(a.project, a.duration, a.all, a.episode, a.draft, a.inproc, a.jobs, a.skill,
                      a.allow_dissolve, a.allow_unverified_source, a.brief, a.segment, not a.no_log,
                      a.stage, a.tool_calls, a.context_chars, a.skill_edits)
    rc = summarize(results, time.perf_counter() - t0)
    if rc == 1 and a.episode:
        _stop_loss(a.project, a.episode)
    return rc


def _stop_loss(project, episode):
    """同一集连续 N 轮还带 FAIL 就停下：继续自动重写只会越改越离原著远。"""
    try:
        rows, _bad = read_entries(project)
    except Exception:
        return                          # 止损是提示，读不到账不能带崩门禁
    eps = [int(x) for x in str(episode).replace("，", ",").split(",") if x.strip().isdigit()]
    for ep in eps[:1]:
        rounds = consecutive_fail_rounds(rows, ep)
        if rounds >= STOP_LOSS_ROUNDS:
            print(f"⛔ 第 {ep} 集已连续 {rounds} 轮未过同一套门。别再自动重写了——"
                  f"要么这条判据与本集内容真的冲突，要么引错了稿："
                  f"跑 `check_*.py --episode {ep} --explain` 拿到命中的原文行，"
                  f"把冲突原样摆给用户拍板（记进 open_questions），"
                  f"⛔ 不许改判据、不许删 source_quote、不许放宽门禁来关门。")


if __name__ == "__main__":
    sys.exit(main())
