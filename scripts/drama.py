#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""短剧产线统一入口：预检 → 填一份 JSON → 编译 → 统一诊断 → 打包。

旧脚本仍是判据真源；这个入口只做三件事：
  1. 把「改产物—重跑门—再改」的循环，换成「改 model/ep-NNN.json—重编译」；
  2. 把六道门的报错收成一份带 file:line / 段 / 镜 的清单；
  3. 交付前打原始字节包并在包内复检，避免聊天窗口转义掉 `[` 和 `<d>`。

常用：
  python drama.py preflight --project <项目> --episode 1
  python drama.py scaffold  --project <项目> --episode 1
  # 填 model/ep-001.json（summary/shots/sound/music）
  python drama.py apply     --project <项目> --episode 1
  python drama.py check     --project <项目> --episode 1 --json
  python drama.py package   --project <项目> --episode 1
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

# Windows GBK 控制台/管道没有 ✓✗⚠⛔，重定向会 UnicodeEncodeError
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import drama_core as core
import compile_manifest

HERE = os.path.dirname(os.path.abspath(__file__))


def _common(sp, episode=True):
    sp.add_argument("--project", required=True, help="项目目录（含 ledger.json）")
    if episode:
        sp.add_argument("--episode", type=int, required=True, help="集号")
    sp.add_argument("--json", action="store_true", dest="as_json",
                    help="输出结构化 JSON（稳定的 diagnostics schema）")


def _need_ep(args):
    if not args.episode or args.episode <= 0:
        print("✗ --episode 要一个正整数集号", file=sys.stderr)
        return False
    return True


def _print_warns(diags, limit=8):
    warns = [d for d in diags if d["level"] == "WARN"]
    for d in warns[:limit]:
        print("  △ %s" % d["message"])
    if len(warns) > limit:
        print("  … 另有 %d 条 WARN（`check --json` 看全部）" % (len(warns) - limit))


def cmd_preflight(args):
    if not _need_ep(args):
        return 2
    diags = core.preflight(args.project, args.episode)
    return core.print_diagnostics(diags, args.as_json, args.project, args.episode)


def cmd_scaffold(args):
    if not _need_ep(args):
        return 2
    segs = None
    if args.segments:
        try:
            segs = [int(x) for x in args.segments.replace("，", ",").split(",") if x.strip()]
        except ValueError:
            print("✗ --segments 要写成 `3,3,2,2,2`", file=sys.stderr)
            return 2
    path, err, note = core.scaffold_model(args.project, args.episode, segs, args.force)
    if err:
        print("✗ %s" % err, file=sys.stderr)
        return 2
    with open(path, encoding="utf-8") as f:
        model = json.load(f)
    n_shots = len(model.get("shots") or {})
    n_segs = len(model.get("segments") or [])
    print("✓ %s %s" % ("已刷新" if note else "已生成", core.rel(args.project, path)))
    if note:
        print("  %s" % note)
    print("  %d 段 · %d 镜：填 summary(%d) / sound(%d) / music(%d) / shots(%d) / voiceover(%d)"
          % (n_segs, n_shots, n_segs, n_segs, n_segs, n_shots,
             len(model.get("voiceover") or {})))
    print("  `_context` 已带剧本动作、台词、主体与画风句——不用回读剧本")
    print("  填完：python drama.py apply --project \"%s\" --episode %d"
          % (args.project, args.episode))
    return 0


def cmd_apply(args):
    if not _need_ep(args):
        return 2
    changed_only = bool(getattr(args, "changed_only", False))
    ok, diags, target = core.apply_model(args.project, args.episode, args.file,
                                         changed_only=changed_only)
    if args.as_json:
        print(json.dumps(core.payload(args.project, args.episode, diags),
                         ensure_ascii=False, indent=2))
    if not ok:
        if not args.as_json:
            core.print_diagnostics(diags, False, args.project, args.episode)
            print("\n模型已保存：改 model/ep-%03d.json 后重跑 apply，不必重填全部字段"
                  % args.episode, file=sys.stderr)
        return 1
    if not args.as_json:
        status, why = core.lock_status(args.project, args.episode)
        text = core.read(target)
        print("✓ 已编译 %s（%d 字符 · %d 段 · sha256 %s…）"
              % (core.rel(args.project, target), len(text),
                 text.count("[subject_definitions]"), core.sha256_text(text)[:12]))
        if changed_only:
            # 台账里的报告就是这一次的结论：哪段重编、哪段复用、哪段是级联带下来的
            report = compile_manifest.last_report(args.project, args.episode)
            print("  " + compile_manifest.summary_line(report))
            for row in (report or {}).get("recompiled") or []:
                print("   · 段 %-2s %s" % (row.get("index"), "；".join(row.get("reasons") or [])))
        _print_warns(diags)
        print("  编译锁：%s" % why)
        print("  下一步：python drama.py check --project \"%s\" --episode %d"
              % (args.project, args.episode))
    return 0


def cmd_compile(args):
    if not _need_ep(args):
        return 2
    model, err = core.load_model(args.project, args.episode)
    if err:
        print("✗ 没有可编译的 H3 模型：%s\n  先跑 scaffold" % err, file=sys.stderr)
        return 2
    ok, diags, target = core.compile_model(args.project, args.episode, model,
                                           allow_incomplete=getattr(args, "allow_incomplete", False))
    if args.as_json:
        print(json.dumps(core.payload(args.project, args.episode, diags),
                         ensure_ascii=False, indent=2))
    if not ok:
        if not args.as_json:
            core.print_diagnostics(diags, False, args.project, args.episode)
        return 1
    if not args.as_json:
        print("✓ 已编译 %s" % core.rel(args.project, target))
        _print_warns(diags)
    return 0


def cmd_check(args):
    if not _need_ep(args):
        return 2
    gates = None
    if args.gates:
        gates = [g.strip() for g in args.gates.replace("，", ",").split(",") if g.strip()]
        bad = [g for g in gates if g not in core.GATE_ORDER]
        if bad:
            print("✗ 未知 gate：%s（可选 %s）"
                  % ("、".join(bad), "、".join(core.GATE_ORDER)), file=sys.stderr)
            return 2
    diags, coverage = core.collect_diagnostics(args.project, args.episode,
                                               include_preflight=not args.no_preflight,
                                               gates=gates)
    return core.print_diagnostics(diags, args.as_json, args.project, args.episode,
                                  coverage=coverage)


def cmd_package(args):
    if not _need_ep(args):
        return 2
    ok, diags = core.package_episode(args.project, args.episode, args.out)
    if args.as_json:
        print(json.dumps(core.payload(args.project, args.episode, diags),
                         ensure_ascii=False, indent=2))
        return 0 if ok else 1
    if not ok:
        core.print_diagnostics(diags, False, args.project, args.episode)
        return 1
    out = args.out or os.path.join(args.project, core.DELIVER_DIR,
                                   "ep-%03d.zip" % args.episode)
    print("✓ 已打包 %s（%d 字节 · sha256 %s…）"
          % (core.rel(args.project, out), os.path.getsize(out),
             core.sha256_file(out)[:12]))
    print("  包内复检：提示词原始字节哈希一致，H3 判据 FAIL 0")
    print("  纯文本副本：%s" % core.rel(
        args.project, os.path.splitext(out)[0] + ".prompt.txt"))
    print("  ⛔ 不要从渲染后的 Markdown 复制提示词——`[`、`_`、`<d>` 会被转义/剥掉")
    return 0


def cmd_cutlist(args):
    if not _need_ep(args):
        return 2
    cmd = [sys.executable, os.path.join(HERE, "export_cutlist.py"),
           "--project", args.project, "--episode", str(args.episode),
           "--audio-mode", getattr(args, "audio_mode", "native")]
    if getattr(args, "out", None):
        cmd += ["--out", args.out]
    if getattr(args, "cutlist_json", None):
        cmd += ["--json", args.cutlist_json]
    elif getattr(args, "as_json", False):
        cmd += ["--json", os.path.join(args.project, "deliver", "ep-%03d_cutlist.json" % args.episode)]
    if getattr(args, "render", False):
        cmd.append("--render")
    return subprocess.call(cmd)


def cmd_render(args):
    if not _need_ep(args):
        return 2
    cmd = [sys.executable, os.path.join(HERE, "export_cutlist.py"),
           "--project", args.project, "--episode", str(args.episode), "--render",
           "--audio-mode", getattr(args, "audio_mode", "native")]
    return subprocess.call(cmd)


def cmd_delivery(args):
    if not _need_ep(args):
        return 2
    cmd = [sys.executable, os.path.join(HERE, "rebuild_delivery.py"),
           "--project", args.project, "--episode", str(args.episode)]
    if getattr(args, "out", None):
        cmd += ["--out", args.out]
    return subprocess.call(cmd)


def cmd_jianying(args):
    if not _need_ep(args):
        return 2
    cmd = [sys.executable, os.path.join(HERE, "export_jianying.py"),
           "--project", args.project, "--episode", str(args.episode)]
    if getattr(args, "out", None):
        cmd += ["--out", args.out]
    if getattr(args, "install", False):
        cmd.append("--install")
    return subprocess.call(cmd)


def cmd_scenes(args):
    """分场轻门禁：定稿 → 逐镜之间的一次确认（场景结构 + 分场指纹）。"""
    if not _need_ep(args):
        return 2
    cmd = [sys.executable, os.path.join(HERE, "scene_gate.py"),
           "--project", args.project, "--episode", str(args.episode)]
    if getattr(args, "as_json", False):
        cmd.append("--json")
    return subprocess.call(cmd)


def cmd_payload(args):
    """平台无关 H3 交付载荷（剥壳 .txt + 图槽表 + 清单 JSON），与剪映链路并列。"""
    if not _need_ep(args):
        return 2
    cmd = [sys.executable, os.path.join(HERE, "export_payload.py"),
           "--project", args.project, "--episode", str(args.episode)]
    if getattr(args, "out", None):
        cmd += ["--out", args.out]
    if getattr(args, "stdout", False):
        cmd.append("--stdout")
    return subprocess.call(cmd)


def cmd_produce(args):
    if not _need_ep(args):
        return 2
    cmd = [sys.executable, os.path.join(HERE, "producer.py"),
           "--project", args.project, "--episode", str(args.episode)]
    if getattr(args, "confirm", False):
        cmd.append("--confirm")
    return subprocess.call(cmd)


def cmd_next(args):
    cmd = [sys.executable, os.path.join(HERE, "ledger.py"), "next",
           "--project", args.project]
    if getattr(args, "episode", None):
        cmd += ["--episode", str(args.episode)]
    if getattr(args, "chapter", None):
        cmd += ["--chapter", str(args.chapter)]
    return subprocess.call(cmd)


def cmd_stats(args):
    data = core.stats(args.project, getattr(args, "episode", None))
    if args.as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    print(data.get("note", ""))
    rows = data.get("episodes") or []
    if not rows:
        return 0
    print("%-6s %-8s %-12s %-14s %s" % ("集", "轮次", "工具调用", "上下文字符", "FAIL 轮"))
    for r in rows:
        print("%-6s %-8d %-12d %-14d %d" % (
            r["episode"], r["rounds"], r["tool_calls"], r["context_chars"], r["fails"]))
    print("\n注：tool_calls 只含显式记账；模型 Write/Edit 不入账时会偏低，"
          "别拿它当唯一速度指标。")
    return 0


def cmd_selftest(_args):
    import build_h3
    import check_delivery

    # 1. 归名：接线单后缀不再让主体解析全灭
    aliases = build_h3.wiring_aliases("叶飞 四格板 + 母图", {"叶飞": {}, "柳轻眉": {}})
    assert "叶飞" in aliases, aliases

    # 2. 素材形态：引用块里的用法说明不能被当成声明
    assert not check_delivery.MODE_RE.search("> 素材形态：M0 / M1 / M2")
    m = check_delivery.MODE_RE.search("素材形态：M1")
    assert m and m.group(1) == "M1"

    # 3. 年龄锚：中文数字也算
    assert check_delivery.AGE_RE.search("年龄锚：十八岁")
    assert check_delivery.AGE_RE.search("26 岁")
    assert not check_delivery.AGE_RE.search("年龄：青年")

    # 4. --segments 成功路径必须回 list 而不是 None（render 会 extend）
    shots = [{"no": i, "dur": 5, "place": "堂", "lines": [], "action": "x"}
             for i in range(1, 6)]
    groups, notes, err = build_h3.plan_groups(shots, [2, 3])
    assert not err and notes == [] and len(groups) == 2, (groups, notes, err)

    # 5. 缺字段一次报全（镜头级看契约的六个必填判断位，不是一个 action 字符串）
    import shot_contract
    empty = {"summary": {"1": ""}, "shots": {"1": shot_contract.empty_slots()},
             "sound": {"1": ""}, "music": {"1": ""}}
    assert set(core.missing_model_fields(empty)) == (
        {"summary.1", "sound.1", "music.1"}
        | {"shots.1.%s" % k for k in shot_contract.REQUIRED_SLOTS}
    ), core.missing_model_fields(empty)

    # 旧版一个 action 字符串不能再当成「填好了」：它连景别/停点都没有
    legacy = {"summary": {}, "shots": {"1": {"action": "he turns and stops."}},
              "sound": {}, "music": {}}
    gaps = core.missing_model_fields(legacy)
    assert "shots.1.subject" in gaps and "shots.1.stop" in gaps, gaps

    # 6. 端到端：金样例 → scaffold → 填契约 → apply → package
    tmp = tempfile.mkdtemp(prefix="drama-selftest-")
    try:
        golden = os.path.join(os.path.dirname(HERE), "tests", "fixtures", "golden")
        shutil.copytree(golden, tmp, dirs_exist_ok=True)
        # 金样例自带成品契约（它是范本）；自检要验「新项目从零开始」那条路，先把模型挪开
        shutil.rmtree(os.path.join(tmp, "model"), ignore_errors=True)

        mp, err, _note = core.scaffold_model(tmp, 1, None)
        assert mp, err
        model = json.loads(core.read(mp))

        # 旧骨架的分段已过期（与当前剧本镜数对不上）时，--force 必须按剧本重排；
        # check 与 scaffold 读同一份模型，不能被旧分段挡住。
        model["segments"] = [1]
        core.write_atomic(mp, json.dumps(model, ensure_ascii=False, indent=2) + "\n")
        mp, err, _note = core.scaffold_model(tmp, 1, force=True)
        assert mp, err
        model = json.loads(core.read(mp))
        assert sum(model["segments"]) == 15, model["segments"]

        # 剧本一改（多一句心声/多一个不挂图的说话人），scaffold 必须**保填刷新**：
        # 已填的槽一个字不动，只补新键，并把已不在剧本里的键报成「可删」。
        # 旧版在这里直接拒绝，逼人 `--force` 重填——那才是真丢内容的一条路。
        model["shots"]["1"]["stop"] = "he holds still, hand on the frame"
        model["voiceover"]["9"] = "A low, hoarse male voice"
        core.write_atomic(mp, json.dumps(model, ensure_ascii=False, indent=2) + "\n")
        mp, err, note = core.scaffold_model(tmp, 1, None)
        assert mp and note, (err, note)
        model = json.loads(core.read(mp))
        assert model["shots"]["1"]["stop"] == "he holds still, hand on the frame", note
        assert model["voiceover"].get("9") == "A low, hoarse male voice", note
        assert "voiceover.9" in note and "可删" in note, note
        assert "原样保留" in note, note

        for k in model["summary"]:
            model["summary"][k] = "The hall falls silent as the two face each other."
            model["sound"][k] = "Wind moves through the paper ash; cloth shifts."
            model["music"][k] = "Low strings hold a tense sustained note."
        # 镜头级：填契约的判断位。景别/运镜是事实位，由剧本派生，模型不碰。
        for v in model["shots"].values():
            v["subject"] = "CHR-002"
            v["facing"] = "center"
            v["start"] = "turns toward the door and stops with one hand on the frame"
            v["change"] = "his shoulders settle as the latch lifts"
            v["stop"] = "he holds still, hand on the frame"
            v["background"] = "Torchlight behind him, the courtyard doors open"
            v["prop"] = "none"
        for seg in model["_context"]["segments"]:
            last = str(seg["shots"][-1]["no"])
            model["shots"][last]["end_frame"] = (
                "He stands at the door, hand on the frame, torchlight behind him.")
        core.write_atomic(mp, json.dumps(model, ensure_ascii=False, indent=2) + "\n")

        ok, diags, prompt = core.compile_model(tmp, 1, model)
        assert ok, core.summarize(diags)
        text = core.read(prompt)
        assert "<d>" in text and "[subject_definitions]" in text
        assert not core.ESCAPE_RE.search(text), core.ESCAPE_RE.findall(text)

        ok, diags = core.package_episode(tmp, 1)
        assert ok, core.summarize(diags)
        zpath = os.path.join(tmp, core.DELIVER_DIR, "ep-001.zip")
        with zipfile.ZipFile(zpath) as z:
            names = z.namelist()
            assert "prompts/ep-001.md" in names and "model/ep-001.json" in names
            raw = z.read("prompts/ep-001.md").decode("utf-8")
            assert "<d>" in raw and "\\[" not in raw

        sanitized = text.replace("[", "\\[").replace("<d>", "")
        bad = core.check_text_integrity(
            sanitized, 1, core._expected_dialogue(tmp, 1))
        assert any(d["code"] == "h3.sanitized" for d in bad), bad

        # 剪辑单与 FFmpeg 脚本生成
        import export_cutlist
        import export_shotlist as es
        cut_data = export_cutlist.build_cutlist_data(
            es.parse(core.read(os.path.join(tmp, "scripts", "ep-001-003.md")))[0])
        assert cut_data["total_shots"] > 0
        export_cutlist.generate_ffmpeg_scripts(cut_data, tmp)
        assert os.path.isfile(os.path.join(tmp, "concat_ep-001.txt"))
        assert os.path.isfile(os.path.join(tmp, "render_ep-001.bat"))

        # 反例（D18）：本段没有主体图的说话人欠一条「稳定声音描述」。模型里的声音表少了键，
        # preflight 必须点名 FAIL——否则要等到 apply 才报「装配器内部不一致」，而产物里已经
        # 躺着一个没人填的 {{TODO_VOICEOVER_*}}。用第 2 集的成品契约测，只断言这一条码的增减。
        src2 = os.path.join(golden, "model", "ep-002.json")
        dst2 = os.path.join(tmp, "model", "ep-002.json")
        assert os.path.isfile(src2), "金样例没有 model/ep-002.json，这道反例是空的"
        shutil.copyfile(src2, dst2)
        m2 = json.loads(core.read(dst2))
        assert m2.get("voiceover"), "金样例第 2 集没有声音表键，这道反例是空的"

        def _vo_fails():
            return [d for d in core.preflight(tmp, 2)
                    if d["code"] == "preflight.voiceover" and d["level"] == "FAIL"]

        base = _vo_fails()
        m2["voiceover"] = {}
        core.write_atomic(dst2, json.dumps(m2, ensure_ascii=False, indent=2) + "\n")
        lost = _vo_fails()
        assert not base and lost, "声音表缺键没被 preflight 抓住（基线 %d 条 / 删后 %d 条）" % (
            len(base), len(lost))
        assert "scaffold" in lost[0]["hint"], lost[0]["hint"]
        shutil.copyfile(src2, dst2)
        assert not _vo_fails(), "补回键后 preflight 仍报缺键：判据不认现算的声音表"

        # 锚点缺失必须指到文件 + 行 + 块名
        ap = os.path.join(tmp, "assets", "人物提示词.md")
        core.write_atomic(ap, core.read(ap).replace(
            "### H3 音色句（英文，一句：音色、语速、气质）", "", 1))
        hit = [d for d in core.preflight(tmp, 1)
               if "林晚" in d["message"] and "H3 音色句" in d["message"]]
        assert hit and hit[0]["location"]["line"], hit
        assert hit[0]["location"]["file"].endswith("人物提示词.md")
        assert hit[0]["location"]["block"] == "林晚"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("✓ self-test 通过（归名别名 / 素材形态 / 中文年龄 / --segments 不崩 / "
          "缺字段一次报全 / 旧分段重排 / scaffold 保填刷新不丢槽 / scaffold→apply→package 原始字节 / "
          "清洗痕迹 / 声音表缺键 / 锚点定位）")
    return 0


def cmd_auto(args):
    """全自动工业级串联：digest -> preflight -> scaffold -> dedup -> check -> export"""
    if not _need_ep(args):
        return 2
    proj = args.project
    ep = args.episode
    ch = args.chapter or ep

    print("=== [1/5] 提取章节结构化数据 (digest.py) ===")
    import digest
    ch_path = os.path.join(proj, "chapters", "ch-%03d.txt" % ch)
    if os.path.isfile(ch_path):
        out_digest = os.path.join(proj, "chapters", "ch-%03d.digest.json" % ch)
        digest.process_chapter_file(ch_path, out_digest)
        print("✓ 已提取结构化摘要: ch-%03d.digest.json" % ch)
    else:
        print("- 跳过（未找到 %s）" % ch_path)

    print("\n=== [2/5] 运行前置体检 (preflight) ===")
    diags = core.preflight(proj, ep)
    fails = [d for d in diags if d["level"] == "FAIL"]
    if fails:
        print("✗ 发现 %d 处阻断问题，请先处理：" % len(fails))
        core.print_diagnostics(fails, False, proj, ep)
        return 1
    print("✓ 前置体检通过！")

    print("\n=== [3/5] 自动脚手架与分镜骨架装配 (scaffold) ===")
    mp = core.model_path(proj, ep)
    _p, err, note = core.scaffold_model(proj, ep, force=args.force)
    if err:
        print("✗ %s" % err, file=sys.stderr)
        return 1
    print("✓ %s模型骨架: %s" % ("已保填刷新" if note else "已生成", core.rel(proj, mp)))
    if note:
        print("  %s" % note)

    pp = core.prompt_path(proj, ep)
    if os.path.isfile(pp):
        import quality_score
        print("\n=== [4/5] %s (quality_score.py：检查清单，不打分) ===" % quality_score.GATE_TITLE)
        issues = quality_score.check_episode(proj, ep)
        for line in quality_score.render_report(issues):
            print(line)
        if any(i["level"] == "FAIL" for i in issues):
            print("✗ 内容门没过：上面每条的「改法」就是下一步。分数只留给 judge（见 §5）。")
            return 1

        print("\n=== [5/5] 导出工业级生产对账单与配音单 (export_production.py) ===")
        import export_production
        p_res, err = export_production.generate_batch_and_tts(proj, ep)
        if not err:
            print("✓ 导出成功：已生成 deliver/ep-%03d-tts.csv 及 production.json" % ep)
    else:
        print("\n💡 骨架已就绪，请在 model/ 填写相应槽位后执行 `python drama.py apply` 进行编译！")

    return 0


def build_parser():
    p = argparse.ArgumentParser(
        prog="drama.py", description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--self-test", action="store_true", help="跑核心自检（不读写真实项目）")
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("preflight", help="装配前体检：归名/锚点/分段/单镜台词预算/模型就绪度")
    _common(sp)
    sp.add_argument("--segments", help="按这个镜数分段检查，如 3,3,2,2,2")
    sp.set_defaults(func=cmd_preflight)

    sp = sub.add_parser("scaffold", help="生成一次性填写的 model/ep-NNN.json")
    _common(sp)
    sp.add_argument("--segments", help="每段镜数，如 3,3,2,2,2")
    sp.add_argument("--force", action="store_true", help="覆盖已有模型（会丢已填内容）")
    sp.set_defaults(func=cmd_scaffold)

    sp = sub.add_parser("apply", help="补丁合并进模型并整份编译；FAIL 不落盘")
    _common(sp)
    sp.add_argument("--file", help="补丁 JSON（只写要改的字段）；不传=用现有模型")
    sp.add_argument("--changed-only", action="store_true",
                    help="镜级增量：只重编指纹变了的段，其余段沿用上次字节（门禁仍全量跑）")
    sp.set_defaults(func=cmd_apply)

    sp = sub.add_parser("compile", help="按现有模型重编译（不合并补丁）")
    _common(sp)
    sp.add_argument("--allow-incomplete", action="store_true",
                    help="缺创作内容也出占位稿（占位符原样保留，严格门降级为提醒）")
    sp.set_defaults(func=cmd_compile)

    sp = sub.add_parser("check", help="跑预检+剧本+保真+H3+交付，输出一份带定位的诊断")
    _common(sp)
    sp.add_argument("--no-preflight", action="store_true", help="跳过装配前体检")
    sp.add_argument("--gates", help="只跑这几道：%s（逗号分隔）" % ",".join(core.GATE_ORDER))
    sp.set_defaults(func=cmd_check)

    sp = sub.add_parser("package", help="打原始字节 zip，并在包内复检 H3")
    _common(sp)
    sp.add_argument("--out", help="输出 zip 路径（默认 deliver/ep-NNN.zip）")
    sp.set_defaults(func=cmd_package)

    sp = sub.add_parser("cutlist", help="生成工业级短剧剪辑单（对轨时间码、转场、音效、FFmpeg脚本）")
    _common(sp)
    sp.add_argument("--out", help="输出剪辑单 Markdown 路径")
    sp.add_argument("--cutlist-json", help="输出结构化 cutlist.json 路径")
    sp.add_argument("--audio-mode", choices=("native", "external"), default="native",
                    help="native 保留原生音轨；external 使用已验收实测配音")
    sp.add_argument("--render", action="store_true", help="调用 FFmpeg 尝试自动合成成片")
    sp.set_defaults(func=cmd_cutlist)

    sp = sub.add_parser("render", help="调用 FFmpeg 一键拼接镜头并对轨成片")
    _common(sp)
    sp.add_argument("--audio-mode", choices=("native", "external"), default="native",
                    help="native 保留原生音轨；external 使用已验收实测配音")
    sp.set_defaults(func=cmd_render)

    sp = sub.add_parser("delivery", help="从已验收 manifest 重建并校验最终交付包")
    _common(sp)
    sp.add_argument("--out", help="交付 ZIP 输出路径（默认 deliver/ep-NNN_delivery.zip）")
    sp.set_defaults(func=cmd_delivery)

    sp = sub.add_parser("jianying", help="导出剪映专业版原生草稿工程与 FCPXML 工业级交换协议")
    _common(sp)
    sp.add_argument("--out", help="输出草稿工程目录（默认 deliver/ep-NNN_jianying）")
    sp.add_argument("--install", action="store_true", help="一键同步/注册至本机剪映草稿库")
    sp.set_defaults(func=cmd_jianying)

    sp = sub.add_parser("scenes", help="分场轻门禁：拆镜头前先把这一集有哪几场确认一遍")
    _common(sp)
    sp.set_defaults(func=cmd_scenes)

    sp = sub.add_parser("payload", help="导出平台无关 H3 交付载荷：剥壳 .txt + 图槽表 + 清单 JSON")
    _common(sp)
    sp.add_argument("--out", help="输出目录（默认 deliver/payload/ep-NNN/）")
    sp.add_argument("--stdout", action="store_true", help="剥壳正文同时打到 stdout")
    sp.set_defaults(func=cmd_payload)

    sp = sub.add_parser("produce", help="影视级 AIGC 资产生产调度器与安全预览门禁 (Preview-Gate)")
    _common(sp)
    sp.add_argument("--confirm", action="store_true", help="确认调度并正式落盘工单（默认安全预览）")
    sp.set_defaults(func=cmd_produce)

    sp = sub.add_parser("next", help="透传 ledger.py next：问下一步该干什么")
    sp.add_argument("--project", required=True)
    sp.add_argument("--episode", type=int)
    sp.add_argument("--chapter", type=int)
    sp.set_defaults(func=cmd_next)

    sp = sub.add_parser("stats", help="按集汇总 run-log 的轮次/工具调用/字符")
    sp.add_argument("--project", required=True)
    sp.add_argument("--episode", type=int)
    sp.add_argument("--json", action="store_true", dest="as_json")
    sp.set_defaults(func=cmd_stats)

    sp = sub.add_parser("auto", help="一键全自动流水线：结构化提取、体检、骨架装配与质检")
    _common(sp)
    sp.add_argument("--chapter", type=int, help="对应小说章号（默认同集号）")
    sp.add_argument("--force", action="store_true", help="强制重新生成骨架")
    sp.set_defaults(func=cmd_auto)

    return p


def _update_run_heartbeat(proj_dir, action_name, is_running=True, step="", progress=0):
    if not proj_dir or not os.path.isdir(proj_dir):
        return
    try:
        sf = os.path.join(proj_dir, ".run_state.json")
        data = {
            "project_id": os.path.basename(proj_dir),
            "is_running": is_running,
            "agent_source": os.environ.get("AGENT_SOURCE") or "Headless-Agent",
            "action": action_name,
            "stage": f"CLI Pipeline: {action_name}",
            "current_step": step or ("执行中: " + action_name if is_running else "执行完成"),
            "progress_percent": progress,
            "updated_at": time.time()
        }
        with open(sf, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        # 心跳只是旁路信号：目录不可写时静默跳过，但不吞掉编程错误
        pass


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        return cmd_selftest(args)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2

    # 外部 Agent / CLI 执行状态自动同步到工作台
    proj_dir = getattr(args, "project", None)
    func_name = getattr(args.func, "__name__", "cmd")
    if proj_dir:
        _update_run_heartbeat(proj_dir, func_name, is_running=True, step=f"Agent 正在执行 {func_name}...", progress=30)
    
    try:
        rc = args.func(args)
        if proj_dir:
            _update_run_heartbeat(proj_dir, func_name, is_running=False, step=f"{func_name} 闭环执行成功", progress=100)
        return rc
    except Exception as e:
        if proj_dir:
            _update_run_heartbeat(proj_dir, func_name, is_running=False, step=f"{func_name} 异常终止: {str(e)[:40]}", progress=0)
        raise


if __name__ == "__main__":
    sys.exit(main())
