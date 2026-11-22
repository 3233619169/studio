#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""镜级增量编译台账（P1-2）：把「这一集哪几段、哪几镜变了」算成确定性结论。

为什么需要它：`drama.py apply` 每次都是整集重排、整份重写。改第 5 镜一句动作，
产物里其它段也会被重新拼一遍——只要拼装逻辑哪天动了（措辞、空白、锚点裁剪），
用户就会看到「我只改了一个字，其它段却变了」，无从判断是不是自己弄坏的。
本模块给出三件事：

  1. **指纹**：每镜编译输入（契约判断位 + 剧本事实位 + 台词 + 解析出的图号）算一个
     sha256，每段再记一份段内主体表、首现集合、用到的资产正文摘要；
  2. **差分**：与 `.studio/compile_manifest.json` 比对，报「哪段变了、因为哪镜的哪个字段、
     哪些段是被首现锁级联带下来的」；
  3. **字节复用**：没变的段直接沿用上一次产物里的那一段字节（先校验它确实没被外部改过），
     于是「没改的段逐字节不变」是构造保证，不是巧合。

门禁不归这里管：调用方仍是全量跑六道门，"没改"不等于"可以跳过校验"。

**指纹漏字段是最危险的失败模式**（改了却没进指纹 → 判成没变 → 复用旧段 → 改动丢失）。
两道防线：`_shot_payload` 直接吃整份契约镜 dict 与整份 facts dict（新增字段天然进来）；
复用前再比一次字节，指纹说没变而字节有变时记 `compile.fingerprint_gap` 并**采用新字节**。
"""
import hashlib
import json
import os
import re

MANIFEST_DIR = ".studio"
MANIFEST_NAME = "compile_manifest.json"
VERSION = 1
SEG_RE = re.compile(r"(?m)^## 段 (\d+) · ")


def manifest_path(project):
    return os.path.join(project, MANIFEST_DIR, MANIFEST_NAME)


def _sha(value):
    raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False,
                                                          sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _text_sha(path):
    with open(path, encoding="utf-8", newline="") as f:
        return hashlib.sha256(f.read().encode("utf-8")).hexdigest()


def _canon_lines(lines):
    """台词三元组统一转成可比较的列表（JSON 存不了 tuple，比较口径要一致）。"""
    out = []
    for item in lines or ():
        row = list(item) + [""] * (3 - len(item))
        out.append([str(x) for x in row[:3]])
    return out


def _flatten(prefix, value, out):
    """把一条镜的输入摊成「字段路径 → 值」：契约/facts 各拆一层，报告才说得清改的是哪一位。"""
    if isinstance(value, dict) and prefix in ("contract", "facts"):
        for key in value:
            out["%s.%s" % (prefix, key)] = value[key]
        return
    out[prefix] = value


def field_hashes(payload):
    """→ {字段路径: sha256}。台账只存这个，不存 payload 本身（台账不是产物的第二份）。"""
    flat = {}
    for key, value in (payload or {}).items():
        _flatten(key, value, flat)
    return {key: _sha(value) for key, value in flat.items()}


# ─────────────────────────── 当前编译的台账 ───────────────────────────

def describe(project, ep, build_h3=None):
    """→ (台账 dict, 错误)。错误非空表示这一集现在算不出台账（如缺契约）。"""
    if build_h3 is None:
        import build_h3
    import video_model as video_model_rules

    shots, _place, err = build_h3.collect_shots(project, ep)
    if err:
        return None, err
    contract, cerr = build_h3.load_contract(project, ep)
    if cerr:
        return None, cerr
    segments = contract.get("segments")
    if (not isinstance(segments, list) or not segments
            or any(type(n) is not int or n <= 0 for n in segments)):
        return None, "segments 必须是非空正整数镜数数组"
    project_model = video_model_rules.read_video_model(project)
    groups, _notes, gerr = build_h3.plan_groups(shots, segments, project_model)
    if gerr:
        return None, gerr
    wiring_by_name, order = build_h3.parse_wiring(project)
    assets = build_h3.parse_assets(project)
    style = build_h3.style_line(project)
    meta = contract.get("_meta") if isinstance(contract.get("_meta"), dict) else {}
    try:
        card_schema = int(meta.get("card_schema") or 0)
    except (TypeError, ValueError):
        card_schema = 0

    # name_of 的口径必须与 build_h3.render 一致：一句「接线单资产名 → 资产卡名」的解析
    name_of = {}
    planned = []
    for group in groups:
        codes, _scene, _dropped = build_h3.segment_subjects(
            group, wiring_by_name, order, contract)
        planned.append(codes)
        for c in codes:
            if c not in name_of:
                raw = next((k for k, v in wiring_by_name.items() if v == c), "")
                name_of[c] = build_h3.match_key(raw, assets) or raw

    rows = []
    seen = set()
    for gi, group in enumerate(groups, 1):
        codes = planned[gi - 1]
        first = [c for c in codes if c not in seen]
        shot_rows = []
        for s in group:
            shot = build_h3.contract_shot(contract, s["no"]) or {}
            code = build_h3.resolve_code(shot.get("subject"), wiring_by_name, order)
            payload = {
                # 整份吃进去：契约里新加的判断位自动进指纹，不需要在这里维护字段清单
                "contract": shot,
                "facts": s["facts"],
                "dur": s["dur"],
                "place": s["place"],
                "scene_head": s["scene_head"],
                "lines": _canon_lines(s["lines"]),
                "action": s["action"],
                "code": code,
            }
            shot_rows.append({"no": s["no"], "fp": _sha(payload),
                              "fields": field_hashes(payload)})
        asset_row = {}
        for c in codes:
            art = build_h3.asset_entry(assets, name_of.get(c, ""), c)
            kind = build_h3.image_kind_from_code(c)
            # 只摘**本段真正用到**的那几栏：首现读全锁、复现读短锁，
            # 场景/道具读空间句。否则改一条短锁会把「只用全锁」的段也判成受影响。
            if kind in ("scene", "prop"):
                used = ("space_en",)
            elif kind == "group":
                used = ()
            else:
                used = (("lock" if c in first else "short"), "voice_en")
            asset_row[c] = _sha({k: art.get(k) or "" for k in used}) if used else _sha("")
        rows.append({
            "index": gi,
            "shots": shot_rows,
            "codes": list(codes),
            "first": first,
            "assets": asset_row,
            "chars": len(" ".join(str(c) for c in codes)),
        })
        seen.update(codes)

    manifest = {
        "version": VERSION,
        "episode": int(ep),
        "global": {
            "style": _sha(style),
            "video_model": project_model,
            "segments": [len(g) for g in groups],
            "card_schema": card_schema,
        },
        "segments": rows,
        "shot_count": len(shots),
    }
    return manifest, ""


# ─────────────────────────── 差分 ───────────────────────────

def _seg_reasons(prev_seg, cur_seg):
    """→ (理由列表, 是否有「本段自己的镜变了」)。理由带镜号与字段名，便于直接看结论。"""
    reasons = []
    own_change = False
    prev_shots = prev_seg.get("shots") or []
    cur_shots = cur_seg.get("shots") or []
    if [s.get("no") for s in prev_shots] != [s.get("no") for s in cur_shots]:
        return (["structure：本段镜号构成变了（加镜/删镜/被重切）"], True)
    for before, after in zip(prev_shots, cur_shots):
        if before.get("fp") == after.get("fp"):
            continue
        own_change = True
        old = before.get("fields") or {}
        new = after.get("fields") or {}
        # 台账里存的是字段级哈希，所以变了的字段能直接点名到「contract.start」这一层
        fields = [key for key in sorted(set(old) | set(new)) if old.get(key) != new.get(key)]
        reasons.append("镜 %d：%s 变了" % (after.get("no"), "、".join(fields) or "输入"))
    if prev_seg.get("codes") != cur_seg.get("codes"):
        reasons.append("subjects：本段主体表变了（%s → %s）" % (
            ",".join(prev_seg.get("codes") or []) or "空",
            ",".join(cur_seg.get("codes") or []) or "空"))
    if prev_seg.get("first") != cur_seg.get("first"):
        reasons.append("first_appearance：首现集合变了（%s → %s），全锁/短锁会跟着换" % (
            ",".join(prev_seg.get("first") or []) or "空",
            ",".join(cur_seg.get("first") or []) or "空"))
    if prev_seg.get("assets") != cur_seg.get("assets"):
        changed = [c for c in sorted(set(prev_seg.get("assets") or {})
                                     | set(cur_seg.get("assets") or {}))
                   if (prev_seg.get("assets") or {}).get(c)
                   != (cur_seg.get("assets") or {}).get(c)]
        reasons.append("assets：本段资产正文变了（%s）" % ",".join(changed))
    return reasons, own_change


def diff(prev, cur):
    """→ 报告 dict。prev 为空时视为首次编译（全段重编，不报理由）。"""
    report = {"version": VERSION, "episode": cur.get("episode"),
              "total_segments": len(cur.get("segments") or []),
              "first_run": not prev, "recompiled": [], "reused": [], "cascaded": [],
              "global_changed": [], "gaps": []}
    if not prev:
        report["recompiled"] = [{"index": s["index"], "shots": [r["no"] for r in s["shots"]],
                                 "reasons": ["首次编译：还没有台账，整集重编"]}
                                for s in cur.get("segments") or []]
        return report

    pg = prev.get("global") or {}
    cg = cur.get("global") or {}
    for key, label in (("style", "画风锁 STYLE 变了"), ("video_model", "出片模型变了"),
                       ("segments", "分段方案变了（镜数分配不同，整集重切）"),
                       ("card_schema", "镜头卡模式变了")):
        if pg.get(key) != cg.get(key):
            report["global_changed"].append(label)

    prev_segs = {s["index"]: s for s in prev.get("segments") or []}
    for seg in cur.get("segments") or []:
        idx = seg["index"]
        before = prev_segs.get(idx)
        shot_nos = [r["no"] for r in seg["shots"]]
        if before is None:
            report["recompiled"].append({"index": idx, "shots": shot_nos,
                                         "reasons": ["structure：新增了一段"]})
            continue
        reasons, own_change = _seg_reasons(before, seg)
        if report["global_changed"]:
            reasons = report["global_changed"] + reasons
            own_change = True
        if not reasons:
            report["reused"].append(idx)
        elif own_change:
            report["recompiled"].append({"index": idx, "shots": shot_nos, "reasons": reasons})
        else:
            # 自己的镜没动，只是被上游的首现/主体表/资产变化带下来的
            report["cascaded"].append({"index": idx, "shots": shot_nos, "reasons": reasons})
            report["recompiled"].append({"index": idx, "shots": shot_nos,
                                         "reasons": ["级联：" + r for r in reasons]})
    for idx in sorted(set(prev_segs) - {s["index"] for s in cur.get("segments") or []}):
        report["recompiled"].append({"index": idx, "shots": [],
                                     "reasons": ["structure：这一段没了（集数被重切或缩短）"]})
    report["recompiled"].sort(key=lambda row: row["index"])
    return report


# ─────────────────────────── 切段与复用 ───────────────────────────

def split_segments(text):
    """→ (前言, [(段号, 段字节)])。切不准（拼回去不等于原文）就返回 (None, [])，别硬切。"""
    hits = list(SEG_RE.finditer(text))
    if not hits:
        return None, []
    preamble = text[:hits[0].start()]
    blocks = []
    for i, m in enumerate(hits):
        end = hits[i + 1].start() if i + 1 < len(hits) else len(text)
        blocks.append((int(m.group(1)), text[m.start():end]))
    return preamble, blocks


def _read_prev_prompt(project, ep):
    import drama_core as core
    path = core.prompt_path(project, ep)
    if not os.path.isfile(path):
        return None, None
    try:
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
    except OSError:
        return None, None
    return text, _sha(text)


def load(project, ep):
    path = manifest_path(project)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("episode") != int(ep):
        return None
    if data.get("version") != VERSION:
        return None
    return data


def reconcile(project, ep, text, build_h3=None):
    """→ (最终文本, 报告)。报告里 `gaps` 非空表示「指纹说没变、字节却变了」。

    复用来源是**磁盘上现有的产物**（不是台账里存的副本）：先校验它确实还等于台账记的
    那一段哈希，才敢整段沿用；产物被手改过就一律重编，不拿旧字节覆盖新结论。
    """
    import drama_core as core

    report = {"version": VERSION, "episode": int(ep), "total_segments": 0,
              "first_run": False, "recompiled": [], "reused": [], "cascaded": [],
              "global_changed": [], "gaps": [], "skipped": ""}
    cur, err = describe(project, ep, build_h3)
    if err:
        report["skipped"] = "台账算不出来：%s" % err
        return text, report
    prev = load(project, ep)
    report = diff(prev, cur)
    report["gaps"] = []
    report["skipped"] = ""

    preamble, blocks = split_segments(text)
    if preamble is None:
        report["skipped"] = "产物里没有 `## 段 N` 分段头，无法按段复用"
        report["recompiled"] = [{"index": s["index"], "shots": [r["no"] for r in s["shots"]],
                                 "reasons": ["structure：产物无分段头"]}
                                for s in cur.get("segments") or []]
        report["reused"] = []
        _save(project, cur, report, [])
        return text, report

    prev_text, prev_sha = _read_prev_prompt(project, ep)
    prev_blocks = {}
    prev_seg_sha = {s["index"]: s.get("sha256") for s in (prev or {}).get("segments") or []}
    if prev_text:
        _pp, pb = split_segments(prev_text)
        if _pp is not None:
            prev_blocks = dict(pb)

    reused = set(report.get("reused") or [])
    final_blocks = []
    for idx, block in blocks:
        kept = prev_blocks.get(idx)
        if idx not in reused:
            final_blocks.append(block)
            continue
        if kept is None:
            # 台账说有这一段、产物里却分不出来：只可能是产物被整体重写过
            final_blocks.append(block)
            report["gaps"].append({"index": idx,
                                   "reason": "台账记着这一段，产物里却找不到对应字节（产物被重写）"})
            continue
        if _sha(kept) != prev_seg_sha.get(idx):
            # 产物这一段被外部改过：不能拿它当复用来源，也不该悄悄按台账改回去
            final_blocks.append(block)
            report["gaps"].append({
                "index": idx,
                "reason": "产物这一段的字节与台账不符（被手改或外部重写），本次按台账重编",
            })
            if idx in report["reused"]:
                report["reused"].remove(idx)
            if idx not in [r["index"] for r in report["recompiled"]]:
                report["recompiled"].append({"index": idx, "shots": [],
                                             "reasons": ["fingerprint_gap：产物被改过"]})
            continue
        if kept != block:
            # 指纹说没变，字节却不一样：唯一解释是指纹漏了字段。采用新字节（改动不能丢）。
            final_blocks.append(block)
            report["gaps"].append({
                "index": idx,
                "reason": "指纹判定未变，但重新拼装的字节与上次不同（疑指纹漏字段）",
            })
            if idx in report["reused"]:
                report["reused"].remove(idx)
            if idx not in [r["index"] for r in report["recompiled"]]:
                report["recompiled"].append({"index": idx, "shots": [],
                                             "reasons": ["fingerprint_gap：指纹漏字段"]})
            continue
        final_blocks.append(kept)

    rebuilt = preamble + "".join(final_blocks)
    _, rebuilt_blocks = split_segments(rebuilt)
    if [i for i, _ in rebuilt_blocks] != [i for i, _ in blocks]:
        report["skipped"] = "切段拼回后段号对不上，放弃复用"
        final_blocks, rebuilt = blocks, text
    report["total_segments"] = len(final_blocks)

    seg_sha = []
    for idx, block in rebuilt_blocks:
        seg_sha.append({"index": idx, "sha256": _sha(block), "chars": len(block)})
    _save(project, cur, report, seg_sha)
    return rebuilt, report


def _save(project, cur, report, seg_sha):
    manifest = dict(cur)
    segs = []
    sha_map = {row["index"]: row for row in seg_sha}
    for seg in cur.get("segments") or []:
        row = dict(seg)
        row["sha256"] = (sha_map.get(seg["index"]) or {}).get("sha256", "")
        # 每镜只留指纹与字段级哈希：台账要能当账本看，不是产物的第二份
        row["shots"] = [{"no": s["no"], "fp": s["fp"], "fields": s.get("fields") or {}}
                        for s in seg.get("shots") or []]
        segs.append(row)
    manifest["segments"] = segs
    manifest["report"] = report
    import drama_core as core
    path = manifest_path(project)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    core.write_atomic(path, json.dumps(manifest, ensure_ascii=False, indent=2,
                                       sort_keys=True) + "\n")


def last_report(project, ep):
    data = load(project, ep)
    if not data:
        return None
    rep = data.get("report")
    return rep if isinstance(rep, dict) else None


def summary_line(report):
    """一行给人看的结论：重编几段、复用几段、级联几段、缺口几条。"""
    if not report:
        return "增量编译：无台账"
    if report.get("skipped"):
        return "增量编译未启用：%s" % report["skipped"]
    head = "首次编译" if report.get("first_run") else "增量编译"
    parts = ["重编 %d 段" % len([r for r in report.get("recompiled") or []
                                 if not str((r.get("reasons") or [""])[0]).startswith("级联")]),
             "复用 %d 段" % len(report.get("reused") or [])]
    if report.get("cascaded"):
        parts.append("级联 %d 段（%s）" % (
            len(report["cascaded"]),
            "、".join(str(r["index"]) for r in report["cascaded"])))
    if report.get("gaps"):
        parts.append("指纹缺口 %d 条" % len(report["gaps"]))
    return "%s：%d 段，%s" % (head, report.get("total_segments") or 0, " · ".join(parts))


# ─────────────────────────── 自检 ───────────────────────────

def _selftest():
    ok = True

    def check(name, cond, detail=""):
        nonlocal ok
        print("  %s %s%s" % ("✓" if cond else "✗", name, ("：" + detail) if detail and not cond else ""))
        ok = ok and bool(cond)

    text = "前言\n\n## 段 1 · 6s\nA\n\n## 段 2 · 5s\nB\n"
    pre, blocks = split_segments(text)
    check("切段：拼回去逐字节等于原文", pre is not None and pre + "".join(b for _, b in blocks) == text)
    check("切段：段号从 1 递增", [i for i, _ in blocks] == [1, 2])
    check("切段：无分段头时不硬切", split_segments("没有分段头\n") == (None, []))

    def seg(index, shots, codes, first, assets=None):
        # shots: (镜号, 指纹, {字段路径: 值})——字段级哈希才是落盘口径，自检按同一口径造数据
        return {"index": index,
                "shots": [{"no": n, "fp": fp, "fields": field_hashes(fields)}
                          for n, fp, fields in shots],
                "codes": codes, "first": first, "assets": assets or {}}

    base = {"version": VERSION, "episode": 1,
            "global": {"style": "s", "video_model": "h3", "segments": [2, 2], "card_schema": 0},
            "segments": [seg(1, [(1, "a", {"contract.stop": "站"}),
                                 (2, "b", {"contract.stop": "走"})], ["CHR-001", "SCN-001"],
                            ["CHR-001", "SCN-001"]),
                         seg(2, [(3, "c", {"contract.stop": "回头"}),
                                 (4, "d", {"contract.stop": "走"})],
                             ["CHR-001", "CHR-002"], ["CHR-002"])]}
    same = json.loads(json.dumps(base))
    rep = diff(base, same)
    check("差分：完全没改 → 两段全复用", rep["reused"] == [1, 2] and not rep["recompiled"],
          str(rep["reused"]))

    changed = json.loads(json.dumps(base))
    changed["segments"][1]["shots"][0]["fp"] = "c2"
    changed["segments"][1]["shots"][0]["fields"]["contract.stop"] = _sha("回身")
    rep = diff(base, changed)
    check("差分：改第 3 镜 → 只第 2 段重编，理由点到字段",
          rep["reused"] == [1] and [r["index"] for r in rep["recompiled"]] == [2]
          and "contract.stop" in rep["recompiled"][0]["reasons"][0],
          str(rep["recompiled"]))

    cascade = json.loads(json.dumps(base))
    cascade["segments"][0]["codes"] = ["CHR-001", "SCN-001", "CHR-002"]
    cascade["segments"][0]["first"] = ["CHR-001", "SCN-001", "CHR-002"]
    # 上游把 CHR-002 的首次出场提前了：下游段里它就从「首现（全锁）」变成「复现（短锁）」
    cascade["segments"][1]["first"] = []
    rep = diff(base, cascade)
    check("差分：上游首现集合变了 → 下游记成级联而不是自己的改动",
          any(r["index"] == 2 for r in rep["cascaded"]), str(rep["cascaded"]))

    global_changed = json.loads(json.dumps(base))
    global_changed["global"]["style"] = "s2"
    rep = diff(base, global_changed)
    check("差分：画风锁变了 → 全段重编并点名原因",
          [r["index"] for r in rep["recompiled"]] == [1, 2]
          and "画风锁 STYLE 变了" in rep["global_changed"], str(rep))

    rep = diff(None, base)
    check("差分：首次编译 → 全段重编且不报理由为『没变』", rep["first_run"] and len(rep["recompiled"]) == 2)

    check("摘要：一行说得清重编/复用/级联/缺口",
          "重编" in summary_line(rep) and "复用 0 段" in summary_line(rep))
    return 0 if ok else 1


def main(argv=None):
    import argparse
    import sys
    ap = argparse.ArgumentParser(description="镜级增量编译台账（查/看，不改产物）")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--project")
    ap.add_argument("--episode", type=int)
    ap.add_argument("--describe", action="store_true", help="打印当前可算出的台账摘要")
    a = ap.parse_args(argv)
    if a.self_test:
        return _selftest()
    if not a.project or not a.episode:
        print("✗ 需要 --project 与 --episode（或用 --self-test）", file=sys.stderr)
        return 2
    cur, err = describe(a.project, a.episode)
    if err:
        print("✗ %s" % err, file=sys.stderr)
        return 1
    print("第 %d 集：%d 段 / %d 镜" % (cur["episode"], len(cur["segments"]), cur["shot_count"]))
    for seg in cur["segments"]:
        print("  段 %d · %d 镜 · 主体 %s" % (
            seg["index"], len(seg["shots"]), ",".join(seg["codes"]) or "无"))
    rep = last_report(a.project, a.episode)
    if rep:
        print(summary_line(rep))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
