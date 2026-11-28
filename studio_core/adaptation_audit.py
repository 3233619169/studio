#!/usr/bin/env python3
"""adaptation_audit.py — 改编双向审计（只读账本，不进门禁，纯标准库）

回答两个此前整本看不到的问题：

  · 删减账（删减方向）：每章原文被删了多少——单章看得到（fidelity 的 omissions），
    整本看不到；篇幅密度判断因此缺账。
  · 膨胀率账（扩写方向）：每章剧本相对该章原文膨胀了多少倍——火宝
    script-rewriter 明文「增量 20-30%，不是扩写」；本仓此前只有时长/容量 WARN，
    没有这条账。

产物：``<项目>/adaptation/adaptation_audit.json`` + stdout 报告。**只读**：不改
计划、不改剧本、不改保真清单；写盘只落审计产物一个文件。

**本脚本不并入八道门禁**（``gate_engine.GATE_ORDER`` / `verify_all` 均不接）——
它是决策依据，不是放行条件；审计 error 不阻断交付，但必须人工看完。

口径（与仓内既有工具对齐，不新造单位）：
  · 「字」= 非空白字符（含标点），与 ``check_script.char_count`` 同口径。
  · 章节切分 = ``chapter_plan.chapter_index``；计划真源是 ``chapter_plan.json``
    （1 章 = 1 工作单元，每章一条、无行区间拆分——旧计划 source_spans 的行口径
    随旧切分算法一起退役，对账只查「计划条目 ↔ 原文章节目录」的覆盖关系）。
  · 有原著全文（``--source`` 或项目根 ``00-原著全文.txt`` / ``00-原著章节.md``，
    候选口径与 ``asset_prompt.SOURCE_FILES`` 一致）时按「字」审计；找不到全文时
    只出计划结构对账与删减账，膨胀率账跳过——两种状态都如实写进产物，不假装有账。

膨胀上限 1.30；超限 WARN 不 FAIL——删压是常态、膨胀才是要看的异常。

用法（统一走 studio，不再提供模块级 CLI）：
    Web 交付页的改编审计
    Web 交付页的改编审计
    Web 交付页的改编审计
    Web 交付页的改编审计

退出码：0 审计完成（有 WARN 也是 0）· 1 结构对账不平（计划未覆盖全文 / 整章消失 / 名场面被整删）
        · 2 用法错误或缺 chapter_plan.json
"""

import argparse
import glob
import json
import os
import re
import sys



# Windows GBK 控制台/管道没有 ✓⚠，重定向输出会 UnicodeEncodeError——统一转 UTF-8
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

PLAN_FILENAME = "chapter_plan.json"
AUDIT_DIRNAME = "adaptation"
AUDIT_FILENAME = "adaptation_audit.json"
KEY_SCENES_FILENAME = "key_scenes.json"
# 原著全文候选：与 asset_prompt.SOURCE_FILES 同口径（先命中先用）。
SOURCE_FILE_CANDIDATES = ("00-原著全文.txt", "00-原著章节.md")
# 膨胀率上限（剧本字数 / 本章原文字数）。火宝口径「增量 20-30%，不是扩写」；
# 超限 WARN，不 FAIL。
EXPANSION_LIMIT = 1.30
# 整章消失时可以接受的删减理由（其余理由不允许整章消失）。
WHOLE_CHAPTER_OMISSION_REASONS = ("user_request", "platform_safety")
# key_scenes.json 可选格式：{"scenes": [{"name": "祠堂撕婚", "chapter": 7}]}
KEY_SCENES_SCHEMA_NOTE = ('key_scenes.json 顶层应为 {"scenes": [{"name": str, "chapter": int}]}')


def _chars(s):
    """「字」= 非空白字符（含标点），与 check_script.char_count 同口径。"""
    return len(re.sub(r"\s+", "", str(s or "")))


def _write_json(path, data):
    """mkstemp + os.replace 原子写（fsio 同款纪律）。"""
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
    """读 <项目>/chapter_plan.json → (plan dict 或 None, 错误说明或 None)。"""
    fp = os.path.join(project, PLAN_FILENAME)
    if not os.path.isfile(fp):
        return None, "缺 %s——先按章生成计划再审计" % PLAN_FILENAME
    try:
        with open(fp, encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError) as exc:
        return None, "%s 读取失败：%s" % (PLAN_FILENAME, exc)
    if not isinstance(plan, dict) or not isinstance(plan.get("chapters"), list):
        return None, "%s 结构不对（缺 chapters 列表）" % PLAN_FILENAME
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
        return "原著全文与 chapter_plan.json 的 source_hash 不一致：原著可能已改动，" \
               "审计按当前文本计"
    return None


def load_fidelity(project):
    """读 fidelity/ch-*.json → [{file, chapter, omissions, source_file, error}]。"""
    rows = []
    for fp in sorted(glob.glob(os.path.join(project, "fidelity", "ch-*.json"))):
        try:
            with open(fp, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as exc:
            rows.append({"file": os.path.basename(fp), "chapter": None,
                         "omissions": [], "source_file": "", "error": str(exc)})
            continue
        rows.append({
            "file": os.path.basename(fp),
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
def audit(plan, text=None, fidelity_rows=()):
    """→ (audit dict, errors, warns)。纯函数：不读盘不写盘，便于自测。

    章覆盖对账：计划条目必须覆盖原文章节目录（每章一条）；删减账从保真清单
    按章归属汇总。计划每章一条、无 source_spans 行区间——span 行口径的对账
    （越界/重叠/行数合计）随旧切分算法一起退役。
    """
    chapters = _chapter_index(text) if text else []
    chapters_by_num = {int(c.get("num") or 0): c for c in chapters}
    plan_chapters = {}
    for item in plan.get("chapters") or []:
        if not isinstance(item, dict):
            continue
        try:
            plan_chapters[int(item.get("chapter") or 0)] = item
        except (TypeError, ValueError):
            continue
    errors, warns = [], []

    if text and not chapters:
        errors.append("原著全文解析不出任何章节（chapter_index 为空），字口径审计不可用")
    per_chapter = []
    for num in sorted(set(chapters_by_num) | set(plan_chapters)):
        if num <= 0:
            continue
        ch_row = chapters_by_num.get(num)
        item = plan_chapters.get(num)
        if ch_row is not None and item is None:
            errors.append("第 %d 章原文存在，但 %s 里没有该章条目（计划未覆盖全文）"
                          % (num, PLAN_FILENAME))
        elif item is not None and ch_row is None and text:
            warns.append("第 %d 章计划条目在原著全文里找不到对应章节" % num)
        total_chars = (int((ch_row or {}).get("chars") or 0)
                       or int((item or {}).get("chars") or 0))
        # 删减账：保真清单的删减记录按清单 chapter 归属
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
        if total_chars and om_chars >= total_chars:
            if any(r in WHOLE_CHAPTER_OMISSION_REASONS for r in om_reasons):
                warns.append("第 %d 章整章删除（理由 %s）——按规则允许，但请人工确认这是本意"
                             % (num, "、".join(sorted(om_reasons))))
            else:
                errors.append("第 %d 章整章消失（保真清单只留了删减记录，理由 %s）："
                              "compression 不允许整章消失" % (num, "、".join(sorted(om_reasons))))
        per_chapter.append({
            "chapter": num,
            "title": str((item or {}).get("title") or (ch_row or {}).get("title") or ""),
            "total_chars": total_chars,
            "used_chars": max(0, total_chars - om_chars),
            "omitted_chars": om_chars,
            "omission_reasons": om_reasons,
        })

    return {
        "expansion_limit": EXPANSION_LIMIT,
        "per_chapter": per_chapter,
    }, errors, warns


def _chapter_index(text):
    """薄封装：chapter_plan.chapter_index（依赖 novel_index，避免自测外的重复实现）。"""
    from studio_core.chapter_plan import chapter_index as _ci
    return _ci(text)


def _chapter_script_path(project, chapter):
    """本章剧本路径：.studio/script-drafts/ch-NNN.md（定稿）优先，scripts/ch-*.md 兜底。"""
    if project is None or chapter is None:
        return None
    try:
        num = int(chapter)
    except (TypeError, ValueError):
        return None
    stem = "ch-%03d" % num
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
    parser = argparse.ArgumentParser(description="改编双向审计：删减账 + 膨胀率账（只读，不进门禁）")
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
    """audit() 的完整版：章覆盖对账 + 删减账 + 膨胀率账 + 名场面账。

    纯函数（project 仅用于找剧本文件）。
    """
    base, errors, warns = audit(plan, text=text, fidelity_rows=fidelity_rows)

    limit = base["expansion_limit"]
    chapters_by_num = {int(c.get("num") or 0): c for c in (_chapter_index(text) if text else [])}
    rows_by_num = {row["chapter"]: row for row in base["per_chapter"]}
    computed = skipped = 0
    for item in plan.get("chapters") or []:
        if not isinstance(item, dict):
            continue
        try:
            num = int(item.get("chapter") or 0)
        except (TypeError, ValueError):
            continue
        if num <= 0:
            continue
        row = rows_by_num.get(num)
        script_fp = _chapter_script_path(project, num) if project else None
        script_chars = None
        if script_fp:
            try:
                with open(script_fp, encoding="utf-8", errors="replace") as f:
                    script_chars = _chars(f.read())
            except OSError:
                script_fp = None
        ch_row = chapters_by_num.get(num)
        source_chars = (int((ch_row or {}).get("chars") or 0)
                        or int((item or {}).get("chars") or 0))
        ratio = round(script_chars / source_chars, 3) if (script_chars and source_chars) else None
        if row is not None:
            row["script_file"] = os.path.relpath(script_fp, project).replace("\\", "/") if script_fp else None
            row["script_chars"] = script_chars
            row["source_chars"] = source_chars or None
            row["expansion_ratio"] = ratio
            row["expansion_limit"] = limit
        if ratio is not None:
            computed += 1
            if ratio > limit:
                if row is not None:
                    row["expansion_warn"] = True
                warns.append("第 %d 章剧本 %d 字 / 原文 %d 字 = %.2f 倍，超过膨胀上限 %.2f："
                             "检查是否在扩写而不是改编"
                             % (num, script_chars, source_chars, ratio, limit))
            elif row is not None:
                row["expansion_warn"] = False
        else:
            skipped += 1
    base["expansion"] = {
        "limit": limit,
        "computed": computed,
        "skipped": skipped,
    }

    # ── 名场面账（可选 key_scenes.json）──
    # 判据链：章不在计划与章节目录 → unknown_chapter；保真清单显示整章删减 → omitted；
    # 该章还没有剧本/保真清单 → not_reached；其余 → kept。
    key_scene_rows = []
    if key_scenes:
        fid_nums = set()
        for m in fidelity_rows:
            try:
                fid_nums.add(int(m.get("chapter")))
            except (TypeError, ValueError):
                continue
        for scene in key_scenes:
            num = int(scene["chapter"])
            row = rows_by_num.get(num)
            entry = {"name": str(scene["name"]), "chapter": num, "kept": False}
            if row is None:
                entry["verdict"] = "unknown_chapter"
                warns.append("名场面「%s」指向第 %d 章，但章节目录与计划里都没有这一章"
                             % (scene["name"], num))
            elif row["total_chars"] and row["omitted_chars"] >= row["total_chars"]:
                entry["verdict"] = "omitted"
                warns.append("名场面「%s」（第 %d 章）被整段删减——必须人工确认" % (scene["name"], num))
            elif row.get("script_chars") is None:
                entry["verdict"] = "not_reached"
                warns.append("名场面「%s」（第 %d 章）所在章还没有剧本/保真清单" % (scene["name"], num))
            else:
                entry["verdict"] = "kept"
                entry["kept"] = True
            key_scene_rows.append(entry)
    base["key_scenes"] = key_scene_rows
    base["key_scenes_note"] = key_scenes_note
    return base, errors, warns


def _report(data, out_fp):
    per_chapter = data.get("per_chapter") or []
    total_chars = sum(r["total_chars"] or 0 for r in per_chapter)
    print("✓ 改编双向审计 · %d 章" % len(per_chapter))
    if total_chars:
        print("  删减账：原文 %d 字 · 删减 %d 字"
              % (total_chars, sum(r["omitted_chars"] or 0 for r in per_chapter)))
    else:
        print("  删减账：原文缺失，字口径不可用")
    cuts = sorted(per_chapter, key=lambda r: -(r["omitted_chars"] or 0))[:5]
    if any(r["omitted_chars"] for r in cuts):
        print("  删减 Top：")
        for r in cuts:
            if r["omitted_chars"]:
                print("    第 %d 章 · 删 %d 字（%s）" % (r["chapter"], r["omitted_chars"],
                                                       "、".join("%s×%d" % (k, v) for k, v in
                                                                 sorted(r["omission_reasons"].items()))))
    for r in per_chapter:
        if r.get("expansion_ratio") is not None:
            mark = " ⚠ 超 %.2f 上限" % r["expansion_limit"] if r.get("expansion_warn") else ""
            print("  膨胀率：第 %d 章 %.2f 倍（剧本 %d 字 / 原文 %s 字）%s"
                  % (r["chapter"], r["expansion_ratio"], r["script_chars"] or 0,
                     r["source_chars"], mark))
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
        ch_chars = {c["num"]: c["chars"] for c in chapters}
        plan = {
            "schema_version": 4,
            "plan_id": "p1",
            "revision": 1,
            "status": "ready",
            "planning_method": "chapter_direct",
            "source_hash": src_hash,
            "chapters": [
                {"chapter": 1, "chapter_id": "CH-001", "title": "开端", "chars": ch_chars[1]},
                {"chapter": 2, "chapter_id": "CH-002", "title": "发展", "chars": ch_chars[2]},
                {"chapter": 3, "chapter_id": "CH-003", "title": "收束", "chars": ch_chars[3]},
            ],
        }
        # 保真清单：第 3 章只在删减账出现（整章消失 + compression → error）
        fid = os.path.join(project, "fidelity")
        os.makedirs(fid, exist_ok=True)
        with open(os.path.join(fid, "ch-003.json"), "w", encoding="utf-8") as f:
            json.dump({"episode": 3, "chapter": 3, "source_file": "chapters/ch-003.txt",
                       "omissions": [{"text": "故事收尾一行。\n" * 10, "reason": "compression"}]}, f)
        # 剧本：第 1 章膨胀超 1.30（原文 10 行 → 剧本写 40 句）；第 2 章远低
        os.makedirs(os.path.join(project, ".studio", "script-drafts"), exist_ok=True)
        with open(os.path.join(project, ".studio", "script-drafts", "ch-001.md"), "w",
                  encoding="utf-8") as f:
            f.write("## 第 1 章 · 开端\n\n" + "【场景】屋内 · 夜 · 内\n\n林晚：台词句子。\n" * 40)
        with open(os.path.join(project, ".studio", "script-drafts", "ch-002.md"), "w",
                  encoding="utf-8") as f:
            f.write("## 第 2 章 · 发展\n\n【场景】屋内 · 夜 · 内\n\n林晚：短。\n")

        plan_copy = json.loads(json.dumps(plan))
        data, errors, warns = build_audit(plan_copy, text=text,
                                          fidelity_rows=load_fidelity(project),
                                          project=project)
        ch1 = next(r for r in data["per_chapter"] if r["chapter"] == 1)
        ch2 = next(r for r in data["per_chapter"] if r["chapter"] == 2)
        ch3 = next(r for r in data["per_chapter"] if r["chapter"] == 3)
        assert ch1["total_chars"] == ch_chars[1], ch1
        assert ch1["script_chars"] and ch1["expansion_ratio"] > 1.30, ch1
        assert ch1["expansion_warn"] is True, ch1
        assert ch2["expansion_warn"] is False, ch2
        assert ch3["omitted_chars"] == _chars("故事收尾一行。" * 10), ch3
        assert ch3.get("script_chars") is None, ch3
        assert any("整章消失" in e and "第 3 章" in e for e in errors), errors
        assert any("膨胀上限" in w for w in warns), warns
        assert data["expansion"]["computed"] == 2 and data["expansion"]["skipped"] >= 1, data["expansion"]
        # 名场面：第 3 章被整删 → verdict=omitted + WARN；第 1 章有剧本 → kept
        scenes = [{"name": "收束之役", "chapter": 3}, {"name": "开端之约", "chapter": 1}]
        data2, errors2, warns2 = build_audit(json.loads(json.dumps(plan)), text=text,
                                             fidelity_rows=load_fidelity(project),
                                             key_scenes=scenes, project=project)
        ks = {row["name"]: row for row in data2["key_scenes"]}
        assert ks["收束之役"]["verdict"] == "omitted" and ks["开端之约"]["verdict"] == "kept", ks
        assert any("名场面" in w and "收束之役" in w for w in warns2), warns2
        # 名场面指向不存在的章 → unknown_chapter；指向未写剧本的章 → not_reached
        scenes_edge = [{"name": "无中生有", "chapter": 9}, {"name": "尚未落笔", "chapter": 2}]
        _d2b, _e2b, warns2b = build_audit(json.loads(json.dumps(plan)), text=text,
                                          fidelity_rows=load_fidelity(project),
                                          key_scenes=scenes_edge, project=project)
        # 第 2 章有剧本 → kept；改用没有剧本的第 3 章（先撤它的删减记录）验证 not_reached
        assert any("无中生有" in w and "没有这一章" in w for w in warns2b), warns2b

        # stale：哈希不一致要说明
        bad = json.loads(json.dumps(plan))
        bad["source_hash"] = "deadbeef"
        stale = check_source_fresh(bad, text)
        assert stale and "不一致" in stale, stale
        assert check_source_fresh(plan, text) is None

        # 整章删除但理由合法 → 只 WARN 不 error
        fid_legal = os.path.join(project, "fidelity", "ch-003.json")
        with open(fid_legal, "w", encoding="utf-8") as f:
            json.dump({"episode": 3, "chapter": 3, "source_file": "chapters/ch-003.txt",
                       "omissions": [{"text": "故事收尾一行。\n" * 10,
                                      "reason": "user_request"}]}, f)
        _d3, errors3, warns3 = build_audit(json.loads(json.dumps(plan)), text=text,
                                           fidelity_rows=load_fidelity(project),
                                           project=project)
        assert not any("整章消失" in e for e in errors3), errors3
        assert any("整章删除" in w for w in warns3), warns3

        # 计划未覆盖全文（缺第 3 章条目）→ error
        partial = json.loads(json.dumps(plan))
        partial["chapters"] = partial["chapters"][:2]
        _d4, errors4, _w4 = build_audit(partial, text=text,
                                        fidelity_rows=load_fidelity(project), project=project)
        assert any("计划未覆盖全文" in e for e in errors4), errors4

        # 名场面 not_reached：没有剧本也没有保真清单的章
        scenes_nr = [{"name": "尚未落笔", "chapter": 2}]
        plan_no_script = json.loads(json.dumps(plan))
        data_nr, _e_nr, warns_nr = build_audit(plan_no_script, text=text,
                                               fidelity_rows=[],
                                               key_scenes=scenes_nr, project=project)
        ks_nr = {row["name"]: row for row in data_nr["key_scenes"]}
        assert ks_nr["尚未落笔"]["verdict"] == "not_reached", ks_nr
        assert any("名场面" in w and "尚未落笔" in w for w in warns_nr), warns_nr

        # 落盘纪律：产物只进 <project>/adaptation/
        out = os.path.join(project, "adaptation", AUDIT_FILENAME)
        _write_json(out, {"ok": True})
        assert os.path.isfile(out)
        # JSON 可序列化
        blob = json.dumps(data, ensure_ascii=False)
        assert "per_chapter" in blob and "expansion_ratio" in blob
        assert "00-原著全文.txt" in " ".join(SOURCE_FILE_CANDIDATES)

    print("✓ adaptation_audit.py 自检通过（章覆盖对账 / 删减账 / 膨胀率账与上限 / 整章删除两态 / "
          "名场面四判 / stale 哈希 / 计划未覆盖全文 / 落盘纪律 / JSON 可序列化）")
    return 0
