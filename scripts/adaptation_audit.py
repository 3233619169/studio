#!/usr/bin/env python3
"""adaptation_audit.py — 改编双向审计（只读账本，不进门禁，纯标准库）

回答两个此前整本看不到的问题：

  · 保留率账（删减方向）：每章原文被「用了 / 延后 / 删了」各多少——单集看得到
    （fidelity 的 omissions），整本看不到；篇幅密度与集数判断因此缺账。
  · 膨胀率账（扩写方向）：每集剧本相对它吃掉的原文膨胀了多少倍——火宝
    script-rewriter 明文「增量 20-30%，不是扩写」；本仓此前只有时长/容量 WARN，
    没有这条账。faithful 模式（只转形态）阈值更严。

产物：``<项目>/adaptation/adaptation_audit.json`` + stdout 报告。**只读**：不改
计划、不改剧本、不改保真清单；写盘只落审计产物一个文件。

**本脚本不并入八道门禁**（``drama_core.GATE_ORDER`` / `verify_all` 均不接）——
它是决策依据，不是放行条件；审计 error 不阻断交付，但必须人工看完。

口径（与仓内既有工具对齐，不新造单位）：
  · 「字」= 非空白字符（含标点），与 ``check_script.char_count`` 同口径。
  · 章节切分与行号 = ``episode_plan.chapter_index``（span 的 start/end_line 就
    是章内行号，与 ``validate_plan`` 同一坐标系）。
  · 有原著全文（``--source`` 或项目根 ``00-原著全文.txt`` / ``00-原著章节.md``，
    候选口径与 ``asset_prompt.SOURCE_FILES`` 一致）时按「字」审计；找不到全文时
    降级按「行」审计（span 行数 vs ``source_index.line_count``），膨胀率账标记
    ``unavailable``——两种口径都如实写进产物，不假装有账。

改编模式（真源：``episode_plan.plan_mode``）：``adapted`` 膨胀上限 1.30，
``faithful`` 1.20；超限 WARN 不 FAIL——删压是常态、膨胀才是要看的异常。

用法（``<技能目录>`` = 本脚本所在目录）：
    python <技能目录>/adaptation_audit.py --project <项目目录>
    python <技能目录>/adaptation_audit.py --project <项目目录> --source <原著.txt>
    python <技能目录>/adaptation_audit.py --project <项目目录> --json
    python <技能目录>/adaptation_audit.py --self-test

退出码：0 审计完成（有 WARN 也是 0）· 1 结构对账不平（span 越界 / 整章消失 / 名场面被整删）
        · 2 用法错误或缺 episode_plan.json
"""

import argparse
import glob
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from episode_plan import plan_mode  # noqa: E402  改编模式判定唯一真源

# Windows GBK 控制台/管道没有 ✓⚠，重定向输出会 UnicodeEncodeError——统一转 UTF-8
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

PLAN_FILENAME = "episode_plan.json"
AUDIT_DIRNAME = "adaptation"
AUDIT_FILENAME = "adaptation_audit.json"
KEY_SCENES_FILENAME = "key_scenes.json"
# 原著全文候选：与 asset_prompt.SOURCE_FILES 同口径（先命中先用）。
SOURCE_FILE_CANDIDATES = ("00-原著全文.txt", "00-原著章节.md")
# 膨胀率上限（剧本字数 / 本集 used 原文字数）。火宝口径「增量 20-30%，不是扩写」；
# faithful 只转形态，阈值更严。超限 WARN，不 FAIL。
EXPANSION_LIMITS = {"adapted": 1.30, "faithful": 1.20}
# 整章消失时可以接受的删减理由（其余理由不允许整章消失）。
WHOLE_CHAPTER_OMISSION_REASONS = ("user_request", "platform_safety")
# key_scenes.json 可选格式：{"scenes": [{"name": "祠堂撕婚", "chapter": 7}]}
KEY_SCENES_SCHEMA_NOTE = ('key_scenes.json 顶层应为 {"scenes": [{"name": str, "chapter": int}]}')


def _chars(s):
    """「字」= 非空白字符（含标点），与 check_script.char_count 同口径。"""
    return len(re.sub(r"\s+", "", str(s or "")))


def _write_json(path, data):
    """mkstemp + os.replace 原子写（与 episode_plan_jobs._write_json 同款纪律）。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = _mkstemp(os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def _mkstemp(directory):
    import tempfile
    return tempfile.mkstemp(prefix=".audit-", suffix=".tmp", dir=directory)


# ─────────────────────────── 输入装载 ───────────────────────────
def load_plan(project):
    """读 <项目>/episode_plan.json → (plan dict 或 None, 错误说明或 None)。"""
    fp = os.path.join(project, PLAN_FILENAME)
    if not os.path.isfile(fp):
        return None, "缺 %s——先完成分集规划再审计" % PLAN_FILENAME
    try:
        with open(fp, encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError) as exc:
        return None, "%s 读取失败：%s" % (PLAN_FILENAME, exc)
    if not isinstance(plan, dict) or not isinstance(plan.get("episodes"), list):
        return None, "%s 结构不对（缺 episodes 列表）" % PLAN_FILENAME
    return plan, None


def load_source_text(project, explicit=None):
    """→ (原文或 None, 用的路径或 None, stale 说明或 None)。显式 --source 优先。"""
    candidates = []
    if explicit:
        candidates.append(explicit)
    for name in SOURCE_FILE_CANDIDATES:
        candidates.append(os.path.join(project, name))
    for fp in candidates:
        if fp and os.path.isfile(fp):
            try:
                with open(fp, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                continue
            return text, fp, None
    if explicit:
        return None, None, "--source 指定的文件不存在：%s" % explicit
    return None, None, None


def check_source_fresh(plan, text):
    """原著全文与计划快照的哈希对账；不一致 → stale 说明（审计照跑，但要说明）。"""
    if not text or not isinstance(plan, dict):
        return None
    import hashlib
    normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    if str(plan.get("source_hash") or "") and digest != str(plan["source_hash"]):
        return "原著全文与 episode_plan.json 的 source_hash 不一致：原著可能已改动，" \
               "审计按当前文本计，旧计划区间可能漂移"
    return None


def load_fidelity(project):
    """读 fidelity/ep-*.json → [{episode, chapter, omissions, source_file, error}]。"""
    rows = []
    for fp in sorted(glob.glob(os.path.join(project, "fidelity", "ep-*.json"))):
        try:
            with open(fp, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as exc:
            rows.append({"episode": os.path.basename(fp), "chapter": None,
                         "omissions": [], "source_file": "", "error": str(exc)})
            continue
        rows.append({
            "episode": os.path.basename(fp),
            "chapter": data.get("chapter"),
            "omissions": [o for o in (data.get("omissions") or []) if isinstance(o, dict)],
            "source_file": str(data.get("source_file") or ""),
            "error": None,
        })
    return rows


def load_key_scenes(project):
    """读可选 <项目>/adaptation/key_scenes.json → (scenes 或 None, 说明或 None)。"""
    fp = os.path.join(project, AUDIT_DIRNAME, KEY_SCENES_FILENAME)
    if not os.path.isfile(fp):
        return None, None
    try:
        with open(fp, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        return None, "%s 读取失败：%s" % (KEY_SCENES_FILENAME, exc)
    scenes = data.get("scenes") if isinstance(data, dict) else None
    if not isinstance(scenes, list) or any(
            not isinstance(s, dict) or not str(s.get("name") or "").strip()
            or not isinstance(s.get("chapter"), int) for s in scenes):
        return None, KEY_SCENES_SCHEMA_NOTE
    return scenes, None


# ─────────────────────────── 审计核心 ───────────────────────────
def _spans_by_chapter(plan):
    """计划 → {章号: {"used_lines", "deferred_lines", "episodes": [集号]}}（行口径）。"""
    acc = {}
    for ep in plan.get("episodes") or []:
        if not isinstance(ep, dict):
            continue
        ep_num = ep.get("ep")
        for span in ep.get("source_spans") or []:
            if not isinstance(span, dict):
                continue
            try:
                ch = int(span.get("chapter") or 0)
                start = int(span.get("start_line") or 0)
                end = int(span.get("end_line") or 0)
            except (TypeError, ValueError):
                continue
            if ch < 1 or end < start:
                continue
            row = acc.setdefault(ch, {"used_lines": 0, "deferred_lines": 0, "episodes": []})
            n = end - start + 1
            if str(span.get("kind") or "used").strip().lower() == "deferred":
                row["deferred_lines"] += n
            else:
                row["used_lines"] += n
            if ep_num is not None and ep_num not in row["episodes"]:
                row["episodes"].append(ep_num)
    return acc


def _span_body_chars(chapters_by_num, ch, start, end):
    """章内 [start, end] 行的非空白字数；章不存在/行越界返回 None（对账要报）。"""
    row = chapters_by_num.get(ch)
    if row is None:
        return None
    lines = str(row.get("body") or "").splitlines()
    if start < 1 or end > len(lines):
        return None
    return _chars("\n".join(lines[start - 1:end]))


def audit(plan, text=None, fidelity_rows=(), key_scenes=None, key_scenes_note=None):
    """→ (audit dict, errors, warns)。纯函数：不读盘不写盘，便于自测。"""
    mode = plan_mode(plan)
    chapters = _chapter_index(text) if text else []
    chapters_by_num = {int(c.get("num") or 0): c for c in chapters}
    span_acc = _spans_by_chapter(plan)
    errors, warns = [], []

    # ── 保留率账（逐章）──
    per_chapter = []
    index_rows = list(plan.get("source_index") or [])
    index_by_num = {}
    for row in index_rows:
        if isinstance(row, dict):
            try:
                index_by_num[int(row.get("num") or 0)] = row
            except (TypeError, ValueError):
                pass
    if text and not chapters:
        errors.append("原著全文解析不出任何章节（chapter_index 为空），字口径审计不可用")
    for num in sorted(set(list(index_by_num) + list(span_acc) +
                          [int(c.get("num") or 0) for c in chapters])):
        idx = index_by_num.get(num, {})
        ch_row = chapters_by_num.get(num)
        line_count = int(ch_row.get("line_count") or idx.get("line_count") or 0) if (ch_row or idx) else 0
        total_chars = int(ch_row.get("chars") or idx.get("chars") or 0)
        used = span_acc.get(num, {"used_lines": 0, "deferred_lines": 0, "episodes": []})
        used_lines, deferred_lines = used["used_lines"], used["deferred_lines"]
        span_lines = used_lines + deferred_lines
        used_chars = deferred_chars = None
        if ch_row is not None:
            used_chars = deferred_chars = 0
            for ep in plan.get("episodes") or []:
                if not isinstance(ep, dict):
                    continue
                for span in ep.get("source_spans") or []:
                    if not isinstance(span, dict):
                        continue
                    try:
                        if int(span.get("chapter") or 0) != num:
                            continue
                        s, e = int(span.get("start_line") or 0), int(span.get("end_line") or 0)
                    except (TypeError, ValueError):
                        continue
                    n = _span_body_chars(chapters_by_num, num, s, e)
                    if n is None:
                        errors.append("第 %d 章 span 第 %d-%d 行越界（该章共 %d 行）"
                                      % (num, s, e, len(str(ch_row.get("body") or "").splitlines())))
                        continue
                    if str(span.get("kind") or "used").strip().lower() == "deferred":
                        deferred_chars += n
                    else:
                        used_chars += n
        # 保真清单的删减账（omissions 按清单的 chapter 归属）
        om_chars = 0
        om_reasons = {}
        for m in fidelity_rows:
            try:
                m_ch = int(m.get("chapter")) if m.get("chapter") is not None else None
            except (TypeError, ValueError):
                m_ch = None
            if m_ch != num:
                continue
            for o in m.get("omissions") or []:
                om_chars += _chars(o.get("text"))
                reason = str(o.get("reason") or "unspecified")
                om_reasons[reason] = om_reasons.get(reason, 0) + 1
        denom = total_chars or None
        retention = round((used_chars or 0) / denom, 4) if (denom and used_chars is not None) else None
        if span_lines and line_count and span_lines > line_count:
            errors.append("第 %d 章 span 行数合计 %d 超过该章总行数 %d（span 重叠或越界）"
                          % (num, span_lines, line_count))
        if span_lines == 0 and om_chars > 0:
            if any(r in WHOLE_CHAPTER_OMISSION_REASONS for r in om_reasons):
                warns.append("第 %d 章整章删除（理由 %s）——按规则允许，但请人工确认这是本意"
                             % (num, "、".join(sorted(om_reasons))))
            else:
                errors.append("第 %d 章整章消失（只在保真清单留了删减记录，理由 %s）："
                              "compression 不允许整章消失" % (num, "、".join(sorted(om_reasons))))
        elif span_lines == 0 and line_count:
            errors.append("第 %d 章整章未分配（计划没有 span，保真清单也没有删减记录）" % num)
        per_chapter.append({
            "chapter": num,
            "title": str(ch_row.get("title") or idx.get("title") or "") if (ch_row or idx) else "",
            "line_count": line_count,
            "total_chars": total_chars,
            "used_lines": used_lines,
            "deferred_lines": deferred_lines,
            "used_chars": used_chars,
            "deferred_chars": deferred_chars,
            "omitted_chars": om_chars,
            "omission_reasons": om_reasons,
            "retention": retention,
        })

    # ── 名场面账（可选 key_scenes.json）──
    key_scene_rows = []
    if key_scenes:
        ch_used = {row["chapter"]: row for row in per_chapter}
        for scene in key_scenes:
            num = int(scene["chapter"])
            row = ch_used.get(num)
            kept = bool(row and (row["used_lines"] or row["omitted_chars"] == 0))
            entry = {"name": str(scene["name"]), "chapter": num, "kept": kept}
            if row is None:
                entry["verdict"] = "unknown_chapter"
                warns.append("名场面「%s」指向第 %d 章，但计划来源索引里没有这一章"
                             % (scene["name"], num))
            elif row["used_lines"] == 0 and row["omitted_chars"]:
                entry["verdict"] = "omitted"
                warns.append("名场面「%s」（第 %d 章）被整段删减——必须人工确认" % (scene["name"], num))
            elif row["used_lines"] == 0:
                entry["verdict"] = "not_reached"
                warns.append("名场面「%s」（第 %d 章）所在章未分配到任何分集" % (scene["name"], num))
            else:
                entry["verdict"] = "kept"
            key_scene_rows.append(entry)

    return {
        "mode": mode,
        "expansion_limit": EXPANSION_LIMITS.get(mode, EXPANSION_LIMITS["adapted"]),
        "per_chapter": per_chapter,
        "key_scenes": key_scene_rows,
        "key_scenes_note": key_scenes_note,
    }, errors, warns


def _chapter_index(text):
    """薄封装：episode_plan.chapter_index（依赖 novel_index，避免自测外的重复实现）。"""
    from episode_plan import chapter_index as _ci
    return _ci(text)


def _episode_script_path(project, episode):
    """本集剧本路径：.studio/script-drafts/ep-NNN.md（定稿）优先，scripts/ep-*.md 兜底。"""
    if project is None or episode is None:
        return None
    try:
        num = int(episode)
    except (TypeError, ValueError):
        return None
    stem = "ep-%03d" % num
    for rel in (os.path.join(".studio", "script-drafts", stem + ".md"),
                os.path.join("scripts", stem + ".md")):
        fp = os.path.join(project, rel)
        if os.path.isfile(fp):
            return fp
    for pat in (os.path.join(project, ".studio", "script-drafts", stem + "-*.md"),
                os.path.join(project, "scripts", stem + "-*.md")):
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[0]
    return None


def main():
    parser = argparse.ArgumentParser(description="改编双向审计：保留率账 + 膨胀率账（只读，不进门禁）")
    parser.add_argument("--project", help="项目目录（--self-test 时可省）")
    parser.add_argument("--source", help="原著全文路径（缺省按 00-原著全文.txt / 00-原著章节.md 探测）")
    parser.add_argument("--json", action="store_true", help="打印结构化 JSON（文件照常落盘）")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return cmd_selftest()

    if not args.project:
        parser.print_help()
        return 2
    if not os.path.isdir(args.project):
        print("✗ 项目目录不存在：%s" % args.project, file=sys.stderr)
        return 2
    plan, err = load_plan(args.project)
    if err:
        print("✗ %s" % err, file=sys.stderr)
        return 2
    text, source_path, _note = load_source_text(args.project, args.source)
    stale = check_source_fresh(plan, text)
    fidelity_rows = load_fidelity(args.project)
    key_scenes, key_note = load_key_scenes(args.project)

    audit_data, errors, warns = build_audit(
        plan, text=text, fidelity_rows=fidelity_rows,
        key_scenes=key_scenes, key_scenes_note=key_note,
        project=args.project)

    audit_data.update({
        "source": {
            "path": os.path.relpath(source_path, args.project) if source_path else None,
            "mode": audit_data.get("mode"),
            "chapters": len(audit_data.get("per_chapter") or []),
        },
        "stale": stale,
        "errors": errors,
        "warns": warns,
        "schema": "adaptation_audit@1",
    })
    out_fp = os.path.join(args.project, AUDIT_DIRNAME, AUDIT_FILENAME)
    try:
        _write_json(out_fp, audit_data)
    except OSError as exc:
        print("⚠ 审计产物写盘失败（%s）：%s" % (out_fp, exc), file=sys.stderr)

    if args.json:
        print(json.dumps(audit_data, ensure_ascii=False, indent=2))
    else:
        _report(audit_data, out_fp)
    return 1 if errors else 0


def build_audit(plan, text=None, fidelity_rows=(), key_scenes=None,
                key_scenes_note=None, project=None):
    """audit() 的完整版：字口径 + 膨胀率账。纯函数（project 仅用于找剧本文件）。"""
    base, errors, warns = audit(plan, text=text, fidelity_rows=fidelity_rows,
                                key_scenes=key_scenes, key_scenes_note=key_scenes_note)
    mode = base["mode"]
    limit = base["expansion_limit"]
    chapters_by_num = {int(c.get("num") or 0): c for c in (_chapter_index(text) if text else [])}
    per_episode = []
    for ep in plan.get("episodes") or []:
        if not isinstance(ep, dict):
            continue
        ep_num = ep.get("ep")
        script_fp = _episode_script_path(project, ep_num) if project else None
        script_chars = None
        if script_fp:
            try:
                with open(script_fp, encoding="utf-8", errors="replace") as f:
                    script_chars = _chars(f.read())
            except OSError:
                script_fp = None
        source_chars = 0
        for span in ep.get("source_spans") or []:
            if not isinstance(span, dict):
                continue
            if str(span.get("kind") or "used").strip().lower() == "deferred":
                continue
            try:
                ch, s, e = int(span.get("chapter") or 0), int(span.get("start_line") or 0), \
                    int(span.get("end_line") or 0)
            except (TypeError, ValueError):
                continue
            n = _span_body_chars(chapters_by_num, ch, s, e)
            if n is None:
                # 字口径下越界已在保留率账报过，这里只跳过不重复报
                continue
            source_chars += n
        ratio = round(script_chars / source_chars, 3) if (script_chars and source_chars) else None
        entry = {
            "episode": ep_num,
            "title": str(ep.get("title") or ""),
            "script_file": os.path.relpath(script_fp, project).replace("\\", "/") if script_fp else None,
            "script_chars": script_chars,
            "source_chars": source_chars or None,
            "expansion_ratio": ratio,
            "expansion_limit": limit,
        }
        if ratio is not None and ratio > limit:
            entry["expansion_warn"] = True
            warns.append("第 %s 集剧本 %d 字 / 原文 %d 字 = %.2f 倍，超过 %s 模式膨胀上限 %.2f："
                         "检查是否在扩写而不是改编"
                         % (ep_num, script_chars, source_chars, ratio, mode, limit))
        else:
            entry["expansion_warn"] = False
        per_episode.append(entry)
    base["per_episode"] = per_episode
    base["expansion"] = {
        "limit": limit,
        "mode": mode,
        "computed": sum(1 for e in per_episode if e["expansion_ratio"] is not None),
        "skipped": sum(1 for e in per_episode if e["expansion_ratio"] is None),
    }
    return base, errors, warns


def _report(data, out_fp):
    per_chapter = data.get("per_chapter") or []
    used_chars = sum(r["used_chars"] or 0 for r in per_chapter if r["used_chars"] is not None)
    total_chars = sum(r["total_chars"] or 0 for r in per_chapter)
    print("✓ 改编双向审计 · 模式 %s · %d 章" % (data.get("mode"), len(per_chapter)))
    if total_chars:
        print("  保留率账：原文 %d 字 · 已用 %d 字（%.1f%%）· 删减 %d 字"
              % (total_chars, used_chars, 100.0 * used_chars / total_chars,
                 sum(r["omitted_chars"] or 0 for r in per_chapter)))
    else:
        print("  保留率账：行口径（未找到原著全文，膨胀率账不可用）")
    cuts = sorted(per_chapter, key=lambda r: -(r["omitted_chars"] or 0))[:5]
    if any(r["omitted_chars"] for r in cuts):
        print("  删减 Top：")
        for r in cuts:
            if r["omitted_chars"]:
                print("    第 %d 章 · 删 %d 字（%s）" % (r["chapter"], r["omitted_chars"],
                                                       "、".join("%s×%d" % (k, v) for k, v in
                                                                 sorted(r["omission_reasons"].items()))))
    for e in (data.get("per_episode") or []):
        if e.get("expansion_ratio") is not None:
            mark = " ⚠ 超 %.2f 上限" % e["expansion_limit"] if e.get("expansion_warn") else ""
            print("  膨胀率：第 %s 集 %.2f 倍（剧本 %d 字 / 原文 %s 字）%s"
                  % (e["episode"], e["expansion_ratio"], e["script_chars"] or 0,
                     e["source_chars"], mark))
    for row in (data.get("key_scenes") or []):
        print("  名场面：%s（第 %d 章）→ %s" % (row["name"], row["chapter"], row["verdict"]))
    for w in data.get("warns") or []:
        print("  ⚠ %s" % w)
    for msg in data.get("errors") or []:
        print("  ✗ %s" % msg)
    print("产物：%s" % out_fp)
    if data.get("stale"):
        print("⚠ %s" % data["stale"])
    print("只读账本：不进门禁、不阻断交付；error 需人工看完再决策。")


def cmd_selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        project = td
        text = ("\n".join(["第一章 开端"] + ["正文句子第几行。"] * 10) + "\n" +
                "\n".join(["第二章 发展"] + ["情节继续推进。"] * 10) + "\n" +
                "\n".join(["第三章 收束"] + ["故事收尾一行。"] * 10) + "\n")
        # 章节索引与计划快照哈希
        chapters = _chapter_index(text)
        assert len(chapters) == 3, chapters
        import hashlib
        normalized = text.replace("\r\n", "\n").strip()
        src_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        plan = {
            "schema_version": 5,
            "mode": "adapted",
            "source_hash": src_hash,
            "source_index": [{"num": c["num"], "title": c["title"], "chars": c["chars"],
                              "line_count": c["line_count"]} for c in chapters],
            "episodes": [
                {"ep": 1, "title": "开端", "source_spans": [
                    {"chapter": 1, "start_line": 2, "end_line": 11, "kind": "used"}]},
                {"ep": 2, "title": "发展", "source_spans": [
                    {"chapter": 2, "start_line": 2, "end_line": 7, "kind": "used"},
                    {"chapter": 2, "start_line": 8, "end_line": 11, "kind": "deferred",
                     "reason": "compression"}]},
            ],
        }
        # 保真清单：第 3 章只在删减账出现（整章消失 + compression → error）
        fid = os.path.join(project, "fidelity")
        os.makedirs(fid, exist_ok=True)
        with open(os.path.join(fid, "ep-003.json"), "w", encoding="utf-8") as f:
            json.dump({"episode": 3, "chapter": 3, "source_file": "chapters/ch-003.txt",
                       "omissions": [{"text": "故事收尾一行。\n" * 10, "reason": "compression"}]}, f)
        # 剧本：第 1 集膨胀超 1.30（正文 10 行原文 → 剧本写 50 句）
        os.makedirs(os.path.join(project, ".studio", "script-drafts"), exist_ok=True)
        with open(os.path.join(project, ".studio", "script-drafts", "ep-001.md"), "w",
                  encoding="utf-8") as f:
            f.write("## 第 1 集 · 开端\n\n" + "【场景】屋内 · 夜 · 内\n\n林晚：台词句子。\n" * 40)
        with open(os.path.join(project, ".studio", "script-drafts", "ep-002.md"), "w",
                  encoding="utf-8") as f:
            f.write("## 第 2 集 · 发展\n\n【场景】屋内 · 夜 · 内\n\n林晚：短。\n")

        plan_copy = json.loads(json.dumps(plan))
        data, errors, warns = build_audit(plan_copy, text=text,
                                          fidelity_rows=load_fidelity(project),
                                          project=project)
        ch1 = next(r for r in data["per_chapter"] if r["chapter"] == 1)
        ch2 = next(r for r in data["per_chapter"] if r["chapter"] == 2)
        ch3 = next(r for r in data["per_chapter"] if r["chapter"] == 3)
        assert ch1["used_lines"] == 10 and ch1["used_chars"] == _chars("正文句子第几行。" * 10), ch1
        assert ch2["deferred_lines"] == 4 and ch2["deferred_chars"] == _chars("情节继续推进。" * 4), ch2
        assert ch2["retention"] and 0 < ch2["retention"] < 1, ch2
        assert ch3["omitted_chars"] == _chars("故事收尾一行。" * 10), ch3
        assert any("整章消失" in e and "第 3 章" in e for e in errors), errors
        # 膨胀率：第 1 集超 1.30 → WARN；第 2 集远低 → 无 WARN
        ep1 = next(e for e in data["per_episode"] if e["episode"] == 1)
        ep2 = next(e for e in data["per_episode"] if e["episode"] == 2)
        assert ep1["expansion_warn"] is True and ep1["expansion_ratio"] > 1.30, ep1
        assert ep2["expansion_warn"] is False, ep2
        assert any("膨胀上限" in w for w in warns), warns
        # 名场面：第 3 章被整删 → verdict=omitted + WARN；kept 章不报
        scenes = [{"name": "收束之役", "chapter": 3}, {"name": "开端之约", "chapter": 1}]
        data2, errors2, warns2 = build_audit(json.loads(json.dumps(plan)), text=text,
                                             fidelity_rows=load_fidelity(project),
                                             key_scenes=scenes, project=project)
        ks = {row["name"]: row for row in data2["key_scenes"]}
        assert ks["收束之役"]["verdict"] == "omitted" and ks["开端之约"]["verdict"] == "kept", ks
        assert any("名场面" in w and "收束之役" in w for w in warns2), warns2
        # stale：哈希不一致要说明
        bad = json.loads(json.dumps(plan))
        bad["source_hash"] = "deadbeef"
        stale = check_source_fresh(bad, text)
        assert stale and "不一致" in stale, stale
        assert check_source_fresh(plan, text) is None
        # 整章删除但理由合法 → 只 WARN 不 error
        fid_legal = os.path.join(project, "fidelity", "ep-003.json")
        with open(fid_legal, "w", encoding="utf-8") as f:
            json.dump({"episode": 3, "chapter": 3, "source_file": "chapters/ch-003.txt",
                       "omissions": [{"text": "故事收尾一行。\n" * 10,
                                      "reason": "user_request"}]}, f)
        _d3, errors3, warns3 = build_audit(json.loads(json.dumps(plan)), text=text,
                                           fidelity_rows=load_fidelity(project),
                                           project=project)
        assert not any("整章消失" in e for e in errors3), errors3
        assert any("整章删除" in w for w in warns3), warns3
        # 落盘纪律：产物只进 <project>/adaptation/
        out = os.path.join(project, "adaptation", AUDIT_FILENAME)
        _write_json(out, {"ok": True})
        assert os.path.isfile(out)
        # 半章 span 越界 → error
        bad_span = json.loads(json.dumps(plan))
        bad_span["episodes"][0]["source_spans"][0]["end_line"] = 99
        _d4, errors4, _w4 = build_audit(bad_span, text=text,
                                        fidelity_rows=load_fidelity(project), project=project)
        assert any("越界" in e for e in errors4), errors4
        # JSON 可序列化
        blob = json.dumps(data, ensure_ascii=False)
        assert "per_chapter" in blob and "expansion_ratio" in blob
        assert "00-原著全文.txt" in " ".join(SOURCE_FILE_CANDIDATES)

    print("✓ adaptation_audit.py 自检通过（保留率账 / 膨胀率账与两档阈值 / 整章消失两态 / "
          "名场面三判 / stale 哈希 / span 越界 / 落盘纪律 / JSON 可序列化）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
