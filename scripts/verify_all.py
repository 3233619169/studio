# AI生成
#!/usr/bin/env python3
"""verify_all.py — 一条命令跑完整套门禁（台账 / 人物表 / 剧本 / 保真 / 分镜 / 交付）

把八道门禁的纯函数串成一条命令，避免「漏跑一道就当交齐了」。

用法：
    python verify_all.py --project ./我的项目              # 交付前全跑
    python verify_all.py --project ./我的项目 --draft       # 写作中途：只跑台账/人物/剧本/分镜
    python verify_all.py --project ./我的项目 --all         # 交付门禁逐章全查
    python verify_all.py --project ./我的项目 --chapter 7 --brief        # 单章迭代：只查第 7 章、无问题不展开
    python verify_all.py --project ./我的项目 --chapter 7 --segment 3    # 只重跑第 7 章第 3 段
    python verify_all.py --project ./我的项目 --duration 12   # 段头没写秒数时的兜底值（秒数优先写在段头）
    python verify_all.py --project ./我的项目 --no-log      # 本轮不往 docs/run-log.jsonl 记
    python verify_all.py --project ./我的项目 --allow-dissolve            # 剧本确有叠化要求时透传给 check_h3
    python verify_all.py --project ./我的项目 --allow-unverified-source   # 确实拿不到原著原文时透传给 check_fidelity
    python verify_all.py --self-test

执行方式：门禁入口只暴露纯函数，本脚本按固定顺序直接调用，不再起子进程、
不再解析任何模块级 argv。

退出码：0 全过 · 1 有 FAIL · 2 用法错误或项目不存在
"""

import argparse
import contextlib
import functools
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
ROOT = os.path.dirname(HERE)
for _p in (ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)
BAR = 62

from studio_core import ledger, build_cast, check_assets_lock   # noqa: E402
from studio_core import check_script, check_fidelity, check_h3  # noqa: E402
from studio_core import check_delivery, content_gate           # noqa: E402


def _step(title, run, why="", **options):
    """一道门：run 是零参可调用（纯函数 + 参数在这里绑定），options 供自检核对透传。"""
    return {"title": title, "run": functools.partial(run, **options),
            "why": why, "options": options}


def has_chapter_files(path):
    """目录里有没有真稿件（`_模板.md` 不算，否则 init 完就误判成有内容）。"""
    if not os.path.isdir(path):
        return False
    return any(f.endswith(".md") and not f.startswith("_") for f in os.listdir(path))


def check_chapter_plan_gate(project):
    """章计划门（取代旧口径的容量/均衡项）：chapter_plan.json 存在且
    status=ready、章覆盖=章节目录。

    1 章 = 1 工作单元后，计划只需「按章节目录每章一条、状态就绪」——容量与
    单元间均衡不再是门禁判据。章切分消费 chapter_budget.chapter_split（换算真源）。
    """
    fp = os.path.join(project, "chapter_plan.json")
    if not os.path.isfile(fp):
        return 1, "✗ 缺 chapter_plan.json——按章直出计划是第一步（工作流的「按章生成」）"
    try:
        with open(fp, encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError) as e:
        return 1, f"✗ chapter_plan.json 读不出来（{e}）——别当成已通过"
    if not isinstance(plan, dict) or not isinstance(plan.get("chapters"), list) \
            or not plan["chapters"]:
        return 1, "✗ chapter_plan.json 结构不对（缺 chapters 列表或为空）"
    if plan.get("status") != "ready":
        return 1, f"✗ chapter_plan.json 的 status={plan.get('status')!r} 不是 ready——计划还没定稿"
    plan_nums = []
    for item in plan["chapters"]:
        try:
            plan_nums.append(int((item or {}).get("chapter")))
        except (TypeError, ValueError, AttributeError):
            return 1, "✗ chapter_plan.json 有读不出章号的条目"
    source_fp = None
    for name in ("00-原著全文.txt", "00-原著章节.md"):
        cand = os.path.join(project, name)
        if os.path.isfile(cand):
            source_fp = cand
            break
    if source_fp is None:
        return 0, f"✓ 章节计划就绪：status=ready · {len(plan_nums)} 章（原文缺失，章覆盖无从对账）"
    with open(source_fp, encoding="utf-8", errors="replace") as f:
        text = f.read()
    try:
        from studio_core import chapter_budget as cb
        index_nums = sorted({int(n) for n, _t, _b in cb.chapter_split(text)})
    except Exception as e:
        return 1, f"✗ 章节目录切分失败（{e}）——章覆盖无从对账，别当成已通过"
    missing = sorted(set(index_nums) - set(plan_nums))
    extra = sorted(set(plan_nums) - set(index_nums))
    if missing or extra:
        return 1, ("✗ 章覆盖与章节目录不一致：缺 %s · 多 %s——计划必须每章一条覆盖全文"
                   % (missing[:8] or "无", extra[:8] or "无"))
    return 0, f"✓ 章节计划就绪：status=ready · 章覆盖=章节目录（{len(plan_nums)} 章）"


def plan_steps(project, duration=None, all_eps=False, chapter=None, draft=False,
               allow_dissolve=False, allow_unverified_source=False, brief=False, segment=None):
    """按执行顺序列出门禁。why 非空表示跳过。

    chapter/segment 是「章号串」（"7" 或 "7,8"）：作用域只决定这次核对哪些章，
    判据一条不放宽——交付日仍须 `--all` 全量跑一次真门。brief=True 时各道折叠输出，
    全绿的章不展开（单章迭代时一屏看完，不必回灌 30 章的 warn 明细）。
    """
    steps = []
    has_ledger = os.path.isfile(os.path.join(project, "ledger.json"))
    scripts_dir = os.path.join(project, "scripts")
    prompts_dir = os.path.join(project, "prompts")

    # 章计划门是剧本的上游：draft 模式也要跑；scripts/ 与 prompts/ 全空的新项目
    # 跳过（与「没有任何可检查的内容」的空项目语义一致）。
    if not has_chapter_files(scripts_dir) and not has_chapter_files(prompts_dir):
        steps.append(_step("章节计划", check_chapter_plan_gate, project=project,
                           why="scripts/ 与 prompts/ 都还是空的"))
    else:
        steps.append(_step("章节计划", check_chapter_plan_gate, project=project))

    if has_ledger:
        steps.append(_step("台账 ↔ 剧本", ledger.verify_project, project=project))
        steps.append(_step("人物表 ↔ 台账", build_cast.run_gate, project=project))
    else:
        steps.append(_step("台账 ↔ 剧本", ledger.verify_project, why="没有 ledger.json"))

    # 资产锁先跑：中文 16 项 ↔ 英文锁覆盖、比例单源、音色三元组、短锁预算。
    # 它判的是"投给模型的那段字"，比剧本更上游——这里错了，后门全绿也没用。
    assets_dir = os.path.join(project, "assets")
    if any(os.path.isfile(os.path.join(assets_dir, fn))
           for fn in ("人物提示词.md", "场景提示词.md", "道具提示词.md")):
        steps.append(_step("资产锁 ↔ 中英同源", check_assets_lock.run_gate, project=project))
    else:
        steps.append(_step("资产锁 ↔ 中英同源", check_assets_lock.run_gate,
                           why="assets/ 里还没有资产提示词"))

    if has_chapter_files(scripts_dir):
        steps.append(_step("剧本机检", check_script.run_gate, project=project,
                           chapter=chapter, summary_only=brief))
        steps.append(_step("改编保真", check_fidelity.run_gate, project=project,
                           chapter=chapter, summary_only=brief,
                           allow_unverified_source=allow_unverified_source))
    else:
        steps.append(_step("剧本机检", check_script.run_gate, why="scripts/ 里还没有剧本"))
        steps.append(_step("改编保真", check_fidelity.run_gate, why="scripts/ 里还没有剧本"))

    if has_chapter_files(prompts_dir):
        # 段时长优先读段头（`## 段 1 · 13s`）；duration 只在用户显式传时作为兜底透传
        steps.append(_step("分镜机检", check_h3.run_gate, project=project,
                           chapter=chapter, segment=segment, duration=duration,
                           allow_dissolve=allow_dissolve, summary_only=brief))
    else:
        steps.append(_step("分镜机检", check_h3.run_gate,
                           why="prompts/ 里还没有分镜（只有模板不算）"))

    # 内容门：只读 storyboard IR，判分镜可拍性；旧 quality_score/contract 链已删除。
    qc_title = content_gate.GATE_TITLE
    if has_chapter_files(prompts_dir) and has_chapter_files(scripts_dir):
        steps.append(_step(qc_title, content_gate.run_gate, project=project,
                           chapter=chapter, all_eps=all_eps, summary_only=brief))
    else:
        steps.append(_step(qc_title, content_gate.run_gate,
                           why="剧本或分镜没齐，内容门无输入"))

    if draft:
        steps.append(_step("交付门禁", check_delivery.run_gate, why="--draft 模式不查"))
    else:
        steps.append(_step("交付门禁", check_delivery.run_gate, project=project,
                           chapter=chapter, all_eps=all_eps, summary_only=brief))
    return steps


def execute(steps):
    def one(st):
        if st["why"]:
            return {"rc": 0, "skipped": True, "secs": 0.0, "out": "", "err": ""}
        t0 = time.perf_counter()
        try:
            rc, out = st["run"]()
        except Exception as e:                  # 单道崩掉不能带崩整轮
            rc, out = 2, f"✗ {st['title']} 执行异常：{type(e).__name__}: {e}"
        return {"rc": int(rc or 0), "skipped": False, "secs": time.perf_counter() - t0,
                "out": out or "", "err": ""}

    return [one(s) for s in steps]


def run_all(project, duration=None, all_eps=False, chapter=None, draft=False,
            allow_dissolve=False, allow_unverified_source=False,
            brief=False, segment=None, log=True,
            stage=None, tool_calls=0, context_chars=0):
    """跑完并打印；返回 [(标题, 退出码, 是否跳过)]，顺序固定。

    log=True 时顺手往 docs/run-log.jsonl 记一轮（回灌字符数 + 连续 FAIL 轮数）：
    这套流程的瓶颈不在脚本而在「模型读了多少、返工了几轮」，不记下来就永远是体感。
    """
    steps = plan_steps(project, duration, all_eps, chapter, draft,
                       allow_dissolve, allow_unverified_source, brief, segment)
    if not log:
        return _emit_steps(steps, print)
    buf = io.StringIO()
    real_print = print

    def emit(s=""):
        real_print(s)
        buf.write(s + "\n")

    results = _emit_steps(steps, emit)
    _log_round(project, results, buf.getvalue(), chapter, segment, all_eps, stage, tool_calls, context_chars)
    return results


def _emit_steps(steps, emit):
    """统一的「跑一遍 + 按门禁顺序输出」；emit 决定这份输出只进屏幕还是同时进尺子。"""
    results = execute(steps)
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
STOP_LOSS_ROUNDS = 3       # 同一章连续这么多轮仍未过同一套门 → 停下问人，别再自动重写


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


def _entry_covers_chapter(row, ep):
    """这一轮的记录覆盖了第 ep 章吗（chapter 可能是 None/"1"/"7,8"）。"""
    value = row.get("chapter")
    if value is None:
        return False
    parts = [piece.strip() for piece in str(value).replace("，", ",").split(",")]
    return str(ep) in parts


def consecutive_fail_rounds(rows, ep):
    """同一章从最近往回数：连续多少轮未过；遇到通过的轮次即停。"""
    rounds = 0
    for row in reversed(rows):
        if not _entry_covers_chapter(row, ep):
            continue
        if _entry_failed(row):
            rounds += 1
        else:
            break
    return rounds


def _log_round(project, results, text, chapter, segment, all_eps, stage=None, tool_calls=0, context_chars=0):
    """记一轮指标账（门禁回灌字符 + 连续 FAIL 轮数）；记录失败不能带崩门禁。"""
    try:
        gates = {t: rc for t, rc, skipped in results if not skipped}
        scope = chapter if not all_eps else "all"
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "gates": gates,
            "out_bytes": len(text),
            "chapter": chapter,
            "scope": scope,
            "segment": segment,
            "note": "all" if all_eps else "",
            "stage": stage,
            "tool_calls": tool_calls,
            "context_chars": len(text) + context_chars,
            # exit 供止损逻辑 _entry_failed 判定轮次成败；空 gates 视为通过。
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
        print("\n✗ 没有任何可检查的内容（scripts/ 与 prompts/ 都是空的）——先写本章剧本，"
          "请在 Web 工作台创建或导入章节剧本，再回项目台查看「下一层缺什么」。")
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
    assert "生成人物表" in buf.getvalue(), "应提示到资产页生成人物表"

    # 纯函数执行必须可重复：同一项目连跑两轮，结论与顺序一致。
    with contextlib.redirect_stdout(io.StringIO()):
        first = run_all(d, draft=True)
        second = run_all(d, draft=True)
    assert [r[1] for r in first] == [r[1] for r in second], \
        "同一项目连跑两轮的门禁结论不一致"
    assert [r[0] for r in first] == [r[0] for r in second], "两轮门禁顺序变了"
    assert any(r[0] == "人物表 ↔ 台账" and r[1] == 1 for r in first), "应抓到缺人物表"

    # 历史 2.0 金样例（tests/fixtures/golden）保留给单元测试做输入样本，但它不是
    # 当前 Web 契约的验收基线：H3 固定 15 秒分段、storyboard 单 IR 都已换代，
    # 继续拿它要求「全套门禁全绿」等于让旧契约反向锁死新链路。当前链路的
    # 端到端验收由 pytest + 真项目门禁负责。
    golden = os.path.normpath(os.path.join(HERE, os.pardir, "tests", "fixtures", "golden"))

    # 两个「显式放行」开关必须真的绑定到纯函数的关键字参数——以前 --allow-dissolve 只有
    # 文档里有，verify_all 传不出去，用户只能绕开门单跑 check_h3。（用金样例只为拿一份
    # scripts/ 与 prompts/ 都有内容的路径：这里只核 plan_steps 的 options，不执行门禁。）
    def options_of(steps, title):
        return next(s["options"] for s in steps if s["title"] == title)
    if os.path.isdir(golden):
        base = plan_steps(golden)
        assert options_of(base, "分镜机检")["allow_dissolve"] is False
        assert options_of(base, "改编保真")["allow_unverified_source"] is False
        loosened = plan_steps(golden, allow_dissolve=True, allow_unverified_source=True)
        assert options_of(loosened, "分镜机检")["allow_dissolve"] is True, \
            "verify_all 没把 allow_dissolve 绑给 check_h3.run_gate"
        assert options_of(loosened, "改编保真")["allow_unverified_source"] is True, \
            "verify_all 没把 allow_unverified_source 绑给 check_fidelity.run_gate"

        # 作用域与折叠必须真的绑到每一道门——只在 verify_all 层收下参数、子检查器照样全项目扫，
        # 就等于「省回灌」是句空话。
        scoped = plan_steps(golden, chapter="7,8", brief=True, segment="3")
        for title in ("剧本机检", "改编保真", "分镜机检", "交付门禁"):
            opts = options_of(scoped, title)
            assert opts["chapter"] == "7,8", f"{title} 没收到 chapter：{opts}"
            assert opts["summary_only"] is True, f"{title} 在 --brief 下没折叠：{opts}"
        assert options_of(scoped, "分镜机检")["segment"] == "3", "check_h3 没收到 segment"
        assert options_of(plan_steps(golden), "剧本机检")["chapter"] is None, \
            "不传作用域时必须保持全项目扫（旧用法不能被悄悄改掉）"

    # 尺子：跑一轮就该有一条记录，字符数就是本轮回灌量；--no-log 那条路不该写文件。
    # 用临时项目，别把日志写进金样例（金样例目录是只读基线）。
    with contextlib.redirect_stdout(io.StringIO()):
        run_all(d, draft=True, chapter="1", log=True)
    rows, bad = read_entries(d)
    assert bad == 0 and rows, f"run-log 没记上这一轮：{len(rows)}/{bad}"
    assert rows[-1]["chapter"] == "1" and rows[-1]["out_bytes"] > 0, f"记录内容不对：{rows[-1]}"
    before = len(read_entries(d)[0])
    with contextlib.redirect_stdout(io.StringIO()):
        run_all(d, draft=True, chapter="1", log=False)
    assert len(read_entries(d)[0]) == before, "log=False 也写了记录——--no-log 是假的"

    print("✓ self-test 通过（分段编排 / draft 跳过 / 人物表缺失 / 纯函数重复执行一致 / "
          "两个放行开关透传 / 作用域与折叠透传 / run-log 记账）")
    return 0


def main():
    p = argparse.ArgumentParser(description="一条命令跑完整套门禁")
    p.add_argument("--project", default=".", help="项目目录（默认当前目录）")
    p.add_argument("--duration", type=float,
                   help="段时长兜底值：只给没有段头秒数的段用（秒数应写在段头 `## 段 1 · 13s`，"
                        "一章各段时长不同，用同一个值检查全部段会漏判末镜超时）")
    p.add_argument("--chapter", help="只查这些章（逗号分隔，如 7 或 7,8）；透传给剧本/保真/分镜/交付四道门。"
                                     "交付日的真门是 --all 全量跑，单章迭代期用这个省回灌")
    p.add_argument("--segment", help="只重跑本章这几段（逗号分隔）：透传给 check_h3，段级 FAIL 不必重吐全篇")
    p.add_argument("--brief", action="store_true",
                   help="各道门折叠输出：无问题的章不展开，FAIL 明细照打（判定与退出码不变）")
    p.add_argument("--all", action="store_true", help="交付门禁逐章全查")
    p.add_argument("--draft", action="store_true", help="写作中途：跳过交付门禁")
    p.add_argument("--no-log", action="store_true", help="本轮不往 docs/run-log.jsonl 记（默认为 1 次自动记）")
    p.add_argument("--allow-dissolve", action="store_true",
                   help="透传给 check_h3：本章剧本确有「【转场】叠化」要求时放行叠化（降为 WARN）")
    p.add_argument("--allow-unverified-source", action="store_true",
                   help="透传给 check_fidelity：确实拿不到原文时放行「无从核对」的出处（降为 WARN，报表仍记未核对）")
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--stage", help="当前所处的阶段（如 write, plan 等）")
    p.add_argument("--tool-calls", type=int, default=0, help="本轮调用工具的次数")
    p.add_argument("--context-chars", type=int, default=0, help="本轮烧掉的总上下文（除输出外）")
    a = p.parse_args()

    if a.self_test:
        return cmd_selftest(a)
    if not os.path.isdir(a.project):
        print(f"✗ 项目目录不存在：{a.project}", file=sys.stderr)
        from studio_core import ledger
        ledger.no_ledger(a.project)
        return 2
    t0 = time.perf_counter()
    results = run_all(a.project, duration=a.duration, all_eps=a.all, chapter=a.chapter,
                      draft=a.draft, allow_dissolve=a.allow_dissolve,
                      allow_unverified_source=a.allow_unverified_source, brief=a.brief,
                      segment=a.segment, log=not a.no_log,
                      stage=a.stage, tool_calls=a.tool_calls, context_chars=a.context_chars)
    rc = summarize(results, time.perf_counter() - t0)
    if rc == 1 and a.chapter:
        _stop_loss(a.project, a.chapter)
    return rc


def _stop_loss(project, chapter):
    """同一章连续 N 轮还带 FAIL 就停下：继续自动重写只会越改越离原著远。"""
    try:
        rows, _bad = read_entries(project)
    except Exception:
        return                          # 止损是提示，读不到账不能带崩门禁
    eps = [int(x) for x in str(chapter).replace("，", ",").split(",") if x.strip().isdigit()]
    for ep in eps[:1]:
        rounds = consecutive_fail_rounds(rows, ep)
        if rounds >= STOP_LOSS_ROUNDS:
            print(f"⛔ 第 {ep} 章已连续 {rounds} 轮未过同一套门。别再自动重写了——"
                  f"要么这条判据与本章内容真的冲突，要么引错了稿："
                  f"在 Web 分镜工作台打开第 {ep} 章查看诊断（原文命中行随报告给出），"
                  f"把冲突原样摆给用户拍板（记进 open_questions），"
                  f"⛔ 不许改判据、不许删 source_quote、不许放宽门禁来关门。")


if __name__ == "__main__":
    sys.exit(main())
