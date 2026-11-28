#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_ref_manifest.py — R1–R15 图片门禁与 ref_plan 机检。

用法：
    python check_ref_manifest.py --project ../projects/2
    python check_ref_manifest.py --project ../projects/2 --chapter 1 --segment 1 --model h3
    python check_ref_manifest.py --project ../projects/2 --self-test

级别口径：
- FAIL：会让视频模型拿到错图/假图/拼版图，或计划不可执行；
- WARN：规格偏低、近白而非纯白、缺 provenance 等可先上线但必须记录的问题；
- MANUAL：机器看不见（单主体、镜像、服装逐字一致性、场景无人），列出来交人核。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from studio_core import asset_media, asset_store, asset_validate, project_meta, ref_manifest as rm  # noqa: E402
from studio_core.contracts import RefPlan  # noqa: E402

try:
    from PIL import Image
except Exception:  # pragma: no cover - Pillow 缺失时降级为只查清单
    Image = None

_GRID_WORDS = ("四格", "三视图", "九宫格", "turnaround", "four_panel", "four-panel", "grid", "sheet")
_EXPECT_RATIO = {"character": (3, 4), "scene": (16, 9), "prop": (1, 1), "group": (16, 9)}
_MIN_SIZE = {"character": (1536, 2048), "scene": (2048, 1152), "prop": (1024, 1024), "group": (2048, 1152)}


def _issue(level: str, rule: str, msg: str) -> Tuple[str, str, str]:
    return level, rule, msg


def _rel(project_dir: str, file: str) -> str:
    return os.path.join(project_dir, str(file or "").replace("/", os.sep))


def _probe(project_dir: str, item: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    path = _rel(project_dir, item.get("file", ""))
    if Image is None or not os.path.isfile(path):
        return out
    try:
        with Image.open(path) as im:
            out["size"] = list(im.size)
            rgb = im.convert("RGB")
            w, h = rgb.size
            pts = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
            pixels = [rgb.getpixel(p) for p in pts]
            out["corner_min"] = min(min(p) for p in pixels)
            out["corner_avg"] = sum(sum(p) for p in pixels) / (len(pixels) * 3)
    except Exception:
        return out
    return out


def _check_item(project_dir: str, code: str, item: Dict[str, Any], kind: str,
                label: str, video_ready_required: bool) -> List[Tuple[str, str, str]]:
    issues: List[Tuple[str, str, str]] = []
    f = str(item.get("file") or "")
    if not f:
        return [_issue("FAIL", "R1", "%s 缺 file 字段" % label)]
    path = _rel(project_dir, f)
    if not os.path.isfile(path):
        issues.append(_issue("FAIL", "R1", "%s 文件不存在：%s" % (label, f)))
        return issues

    ready = item.get("video_ready") is True
    status = item.get("status")
    if ready and status not in (None, "approved"):
        issues.append(_issue("FAIL", "R2", "%s status=%s，不能 video_ready=true" % (label, status)))
    if video_ready_required and not ready:
        issues.append(_issue("FAIL", "R2", "%s 不是 video_ready，不得进 ref_plan" % label))
    if any(w in f.lower() for w in _GRID_WORDS) and ready:
        issues.append(_issue("FAIL", "R7", "%s 是拼版/工具图，禁止 video_ready=true" % label))

    probe = _probe(project_dir, item)
    size = probe.get("size") or item.get("size") or []
    if not size or len(size) != 2:
        issues.append(_issue("WARN", "R3", "%s 读不到像素尺寸（清单也没写 size）" % label))
    else:
        w, h = int(size[0]), int(size[1])
        exp = _EXPECT_RATIO.get(kind)
        if exp:
            want = exp[0] / exp[1]
            got = w / h if h else 0
            if abs(got - want) / want > 0.06:
                issues.append(_issue("FAIL" if ready else "WARN", "R3",
                                     "%s 比例 %d:%d，期望 %s（%s）" % (
                                         label, w, h, "%d:%d" % exp, f)))
        mn = _MIN_SIZE.get(kind)
        if mn and w * h < mn[0] * mn[1] * 0.75:
            issues.append(_issue("WARN", "R3", "%s 尺寸 %d×%d，低于规格 %d×%d 的 75%%" % (
                label, w, h, mn[0], mn[1])))

    if kind in ("character", "prop") and probe:
        if probe.get("corner_min", 255) < 245:
            issues.append(_issue("FAIL" if ready else "WARN", "R4",
                                 "%s 四角最暗通道 %d，不是白底" % (label, probe["corner_min"])))
        elif probe.get("corner_min", 255) < 250:
            issues.append(_issue("WARN", "R4", "%s 四角最暗通道 %d：近白而非 #FFFFFF" % (label, probe["corner_min"])))

    if not item.get("sha256"):
        issues.append(_issue("WARN", "R15", "%s 缺 sha256，无法防替换" % label))
    if item.get("status") not in ("approved",) and ready:
        issues.append(_issue("WARN", "R15", "%s 没有 approved 审核记录" % label))
    if ready:
        issues.append(_issue("MANUAL", "R5/R6/R11/R12/R13/R14",
                             "%s 需人核：单主体、无文字水印、投影、服装逐字一致、镜像、场景无人" % label))
    return issues


def check_manifest(project_dir: str, manifest: Optional[Dict[str, Any]] = None) -> List[Tuple[str, str, str]]:
    if manifest is None:
        raw_v2 = asset_media.load_manifest_v2(project_dir)
        has_reg = os.path.isfile(asset_store.registry_path(project_dir))
        if raw_v2.looks or has_reg:
            issues: List[Tuple[str, str, str]] = []
            chk = asset_media.check(project_dir)
            for f in chk.get("findings") or []:
                lvl = str(f.get("level") or "WARN")
                issues.append((lvl, str(f.get("code") or "asset.media"), str(f.get("message") or "")))
            if not raw_v2.looks and has_reg and material_form(project_dir) != "M0":
                reg = asset_store.load_registry(project_dir, strict=False)
                for uid, lk in sorted(reg.looks.items()):
                    ident = reg.identities.get(lk.entity_id)
                    if ident and not ident.no_portrait and ident.kind != "voice" and not ident.merged_into:
                        issues.append((
                            "WARN",
                            "asset.media.ready",
                            f"{lk.look_id} ({uid}) 尚无媒体记录，视频将文字降级",
                        ))
            return issues

    m = manifest if manifest is not None else rm.load_manifest(project_dir)
    if not m:
        return [_issue("WARN", "R1", "没有 ref_manifest v2；老项目可先按文字降级交付，"
                                     "新项目/投视频前需在媒体工作台入库并审图")]
    issues = []
    assets = m.get("assets") or {}
    if m.get("schema") != rm.SCHEMA_MANIFEST:
        issues.append(_issue("FAIL", "R0", "schema 应为 %s，实际 %r" % (rm.SCHEMA_MANIFEST, m.get("schema"))))
    for code, entry in sorted(assets.items()):
        kind = str(entry.get("kind") or rm.kinds_for_code(code)).lower()
        master = entry.get("master")
        if not master:
            issues.append(_issue("WARN", "R2", "%s 没有母图，正文必须文字降级" % code))
        else:
            issues.extend(_check_item(project_dir, code, master, kind, "%s master" % code, False))
        for ref in entry.get("refs") or []:
            issues.extend(_check_item(project_dir, code, ref, kind,
                                      "%s %s" % (code, ref.get("id") or "ref"), True))
            if str(ref.get("role") or "") not in rm.ROLES:
                issues.append(_issue("FAIL", "R9", "%s %s role=%r 不在枚举" % (
                    code, ref.get("id"), ref.get("role"))))
        for item in entry.get("asset_only") or []:
            if item.get("video_ready") is True:
                issues.append(_issue("FAIL", "R7", "%s %s 是 asset_only，不能 video_ready=true" % (
                    code, item.get("id") or item.get("file"))))
            if item.get("file") and not os.path.isfile(_rel(project_dir, item["file"])):
                issues.append(_issue("WARN", "R1", "%s asset_only 文件不存在：%s" % (
                    code, item["file"])))
    issues.extend(check_prompts(project_dir, manifest=m))
    return issues


def check_plan(project_dir: str, plan: Dict[str, Any],
               manifest: Optional[Dict[str, Any]] = None) -> List[Tuple[str, str, str]]:
    """AR6 + 422 口径校检：支持 `ref-plan@2`（严格对象 frame_key / route 互斥 / lineage 预算）与兼容 v1。"""
    issues: List[Tuple[str, str, str]] = []
    schema_name = str(plan.get("schema") or "")
    if schema_name == "ref-plan@2":
        meta_info = project_meta.read(project_dir)
        project_ar = str(meta_info.get("aspect_ratio") or "16:9")
        model = str(plan.get("model") or "")
        if model not in asset_media.MODEL_LIMITS:
            issues.append(_issue("FAIL", "asset.feed.model_unknown", f"ref_plan model={model!r} 不在允许档位（422）"))
        limit = asset_media.MODEL_LIMITS.get(model, 9)
        route = str(plan.get("route") or "")
        if route not in ("reference", "frame"):
            issues.append(_issue("FAIL", "asset.feed.route_conflict", f"非法 route={route!r}（422）"))

        slots = plan.get("slots") or []
        if len(slots) > limit:
            issues.append(_issue(
                "FAIL",
                "asset.feed.lineage_budget",
                f"模型 {model} 参考槽 {len(slots)} 超出上限 {limit}，lineage/主体预算溢出（422）",
            ))

        idx = asset_media.index(project_dir) if manifest is None else {}
        seen_slots, seen_files = set(), set()
        for raw_slot in slots:
            if not isinstance(raw_slot, dict):
                issues.append(_issue("FAIL", "asset.feed.budget", f"槽位条目必须是对象：{raw_slot!r}（422）"))
                continue
            no = raw_slot.get("slot")
            if not isinstance(no, int) or isinstance(no, bool):
                issues.append(_issue("FAIL", "asset.feed.budget", f"slot 必须是整数：{no!r}（422）"))
                continue
            if no in seen_slots:
                issues.append(_issue("FAIL", "asset.feed.budget", f"slot {no} 重复（422）"))
            seen_slots.add(no)
            role = str(raw_slot.get("role") or "")
            if role == "master_sheet":
                issues.append(_issue("FAIL", "asset.feed.budget", f"槽位 {no} 禁止放入 master_sheet（422）"))
            if role not in rm.ROLES:
                issues.append(_issue("FAIL", "asset.media.role_kind", f"槽位 {no} role={role!r} 不在允许枚举（422）"))
            if route == "frame" and role not in ("first_frame", "last_frame"):
                issues.append(_issue("FAIL", "asset.feed.route_conflict", f"route=frame 禁止混入参考图 role={role}（422）"))
            if route == "reference" and role == "first_frame":
                issues.append(_issue("FAIL", "asset.feed.route_conflict", "route=reference 禁止传入 first_frame（422）"))
            if role in ("first_frame", "last_frame"):
                fk = raw_slot.get("frame_key")
                if not isinstance(fk, dict) or not {"chapter", "segment", "kind"} <= set(fk.keys()):
                    issues.append(_issue(
                        "FAIL",
                        "asset.feed.budget",
                        f"帧槽位 {no} 的 frame_key 必须是 {{chapter, segment, kind}} 对象，禁止字符串（422）",
                    ))
            elif raw_slot.get("frame_key") is not None:
                issues.append(_issue("FAIL", "asset.feed.budget", f"非帧槽位 {no} ({role}) 不允许携带 frame_key（422）"))

            f = str(raw_slot.get("file") or "")
            if not f or not os.path.isfile(_rel(project_dir, f)):
                issues.append(_issue("FAIL", "asset.media.missing", f"槽位 {no} 对象文件不存在：{f}（422）"))
            if f in seen_files and raw_slot.get("lineage") is None:
                issues.append(_issue("FAIL", "asset.feed.budget", f"槽位 {no} 与前面同文件重复：{f}（422）"))
            seen_files.add(f)

        try:
            validated_plan = RefPlan.model_validate(plan)
            for vf in asset_validate.validate_ref_plan(validated_plan, project_aspect_ratio=project_ar, media_index=idx or None):
                msg = str(vf.get("message") or "")
                code = str(vf.get("code") or "asset.feed.budget")
                if not any(msg == m_existing for _lv, _c, m_existing in issues):
                    issues.append(_issue(str(vf.get("level") or "FAIL"), code, f"{msg}（422）"))
        except Exception as exc:
            issues.append(_issue("FAIL", "asset.feed.budget", f"ref-plan@2 契约校验失败：{exc}（422）"))

        if seen_slots and sorted(seen_slots) != list(range(1, len(seen_slots) + 1)):
            issues.append(_issue("FAIL", "asset.feed.budget", f"slot 必须连续 1..N，实际 {sorted(seen_slots)}（422）"))
        for d in plan.get("dropped") or []:
            if not d.get("reason"):
                issues.append(_issue("WARN", "asset.feed.budget", f"dropped 条目缺 reason：{d!r}"))
        return issues

    # v1 兼容校检
    m = manifest if manifest is not None else rm.load_manifest(project_dir)
    if schema_name != rm.SCHEMA_PLAN:
        issues.append(_issue("FAIL", "R0", "ref_plan schema 应为 ref-plan@2 或 %s" % rm.SCHEMA_PLAN))
    model = str(plan.get("model") or "")
    if model not in rm.MODELS:
        issues.append(_issue("FAIL", "R9", "ref_plan model=%r 不在档位" % model))
        limit = 10
    else:
        limit = rm.MODEL_LIMITS[model]
    route = str(plan.get("route") or "")
    if route not in ("reference", "frame", "text"):
        issues.append(_issue("FAIL", "R8", "route=%r 非法" % route))

    slots = plan.get("slots") or []
    if len(slots) > limit:
        issues.append(_issue("FAIL", "R10", "槽位 %d 超过 %s 上限 %d" % (len(slots), model, limit)))
    seen_slots, seen_files = set(), set()
    subject_of: Dict[int, str] = {}
    for slot in slots:
        try:
            no = int(slot.get("slot"))
        except (TypeError, ValueError):
            issues.append(_issue("FAIL", "R10", "slot 不是整数：%r" % slot.get("slot")))
            continue
        if no in seen_slots:
            issues.append(_issue("FAIL", "R10", "slot %d 重复" % no))
        seen_slots.add(no)
        code = str(slot.get("asset") or "")
        f = str(slot.get("file") or "")
        if not f or not os.path.isfile(_rel(project_dir, f)):
            issues.append(_issue("FAIL", "R1", "slot %d 文件不存在：%s" % (no, f)))
        if f in seen_files:
            issues.append(_issue("FAIL", "R10", "slot %d 与前面同文件：%s" % (no, f)))
        seen_files.add(f)
        if slot.get("video_ready") is not True:
            issues.append(_issue("FAIL", "R2", "slot %d 不是 video_ready" % no))
        if str(slot.get("role") or "") not in rm.ROLES:
            issues.append(_issue("FAIL", "R9", "slot %d role=%r 不在枚举" % (no, slot.get("role"))))
        try:
            sub = int(slot.get("subject"))
        except (TypeError, ValueError):
            issues.append(_issue("FAIL", "R9", "slot %d subject 不是整数" % no))
            continue
        prev = subject_of.setdefault(sub, code)
        if prev != code:
            issues.append(_issue("FAIL", "R9", "subject %d 同时绑定 %s 与 %s" % (sub, prev, code)))
        entry = rm.asset_entry(m, code)
        allowed = []
        if entry.get("master"):
            allowed.append(entry["master"])
        allowed.extend(entry.get("refs") or [])
        if not any(str(x.get("file") or "") == f and x.get("video_ready") is True for x in allowed):
            issues.append(_issue("FAIL", "R2", "slot %d 的图未在 manifest 标 video_ready：%s" % (no, f)))
        if route == "frame" and str(slot.get("role")) not in ("frame", "first_frame", "last_frame"):
            issues.append(_issue("FAIL", "R8", "frame 路线混入参考图 role=%s" % slot.get("role")))
        if route == "reference" and str(slot.get("role")) in ("frame", "first_frame", "last_frame"):
            issues.append(_issue("FAIL", "R8", "reference 路线混入帧锚 role=%s" % slot.get("role")))

    if sorted(seen_slots) != list(range(1, len(seen_slots) + 1)):
        issues.append(_issue("FAIL", "R10", "slot 必须连续 1..N，实际 %s" % sorted(seen_slots)))
    for d in plan.get("dropped") or []:
        if not d.get("reason"):
            issues.append(_issue("WARN", "R10", "dropped 条目缺 reason：%r" % d))
    return issues


def material_form(project_dir: str) -> str:
    """从唯一元信息真源 `project_meta` 读取素材形态（M0/M1/M2），不再读旧投影文件。"""
    return str(project_meta.read(project_dir).get("asset_material_mode") or "M1").upper()


def check_prompts(project_dir: str, chapter: Optional[int] = None,
                  manifest: Optional[Dict[str, Any]] = None) -> List[Tuple[str, str, str]]:
    """H3 产物里的 `Image N = CODE` 必须对得上清单里的 video_ready 母图。

    这是 v4 的 R1/R2 在产物层的落点：只查图号文本不够，必须把假图行判 FAIL。
    M1（编号占位）没有实际图片：未入库只判 WARN，不用「假图」口径阻断；
    M0/M2 仍然严格。
    """
    m = manifest if manifest is not None else rm.load_manifest(project_dir)
    relaxed = material_form(project_dir) == "M1"
    issues: List[Tuple[str, str, str]] = []
    pdir = os.path.join(project_dir, "prompts")
    if not os.path.isdir(pdir):
        return issues
    for fn in sorted(os.listdir(pdir)):
        if not fn.startswith("ch-") or not fn.endswith(".md") or fn.endswith(".seedance.md"):
            continue
        if chapter is not None and fn != "ch-%03d.md" % int(chapter):
            continue
        path = os.path.join(pdir, fn)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            issues.append(_issue("FAIL", "R1", "%s 读不了" % fn))
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            mm = re.search(r"Image\s+(\d+)\s*=\s*([A-Z]{2,4}-\d+(?:[-·]S\d+)?)", line)
            if not mm:
                continue
            num, code = int(mm.group(1)), mm.group(2)
            if not m:
                issues.append(_issue("WARN" if relaxed else "FAIL", "R1",
                                     "%s:%d Image %d = %s 没有 ref_manifest 可核%s" % (
                                         fn, lineno, num, code,
                                         "（M1 编号占位：未入库不阻断）" if relaxed else "")))
                continue
            entry = rm.asset_entry(m, code)
            if not entry:
                issues.append(_issue("WARN" if relaxed else "FAIL", "R1",
                                     "%s:%d Image %d = %s 不在 ref_manifest%s" % (
                                         fn, lineno, num, code,
                                         "（M1 编号占位：未入库不阻断）" if relaxed else "")))
                continue
            if not rm._ready(project_dir, entry.get("master")):
                issues.append(_issue("FAIL", "R2", "%s:%d Image %d = %s 母图不是 video_ready（假图行）" % (
                    fn, lineno, num, code)))
            if entry.get("kind") and str(entry.get("kind")).lower() in ("character", "scene", "prop", "group"):
                pass
    return issues


def print_issues(issues: List[Tuple[str, str, str]]) -> int:
    order = {"FAIL": 0, "WARN": 1, "MANUAL": 2}
    for lv, rule, msg in sorted(issues, key=lambda x: (order.get(x[0], 9), x[1])):
        print("  %-6s [%s] %s" % (lv, rule, msg))
    fails = sum(1 for lv, _r, _m in issues if lv == "FAIL")
    warns = sum(1 for lv, _r, _m in issues if lv == "WARN")
    manual = sum(1 for lv, _r, _m in issues if lv == "MANUAL")
    print("\n合计 FAIL %d · WARN %d · MANUAL %d" % (fails, warns, manual))
    return 1 if fails else 0


def cmd_selftest() -> int:
    import io
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "storyboard"), exist_ok=True)
        project_meta.update(d, {"asset_material_mode": "M1", "video_model": "h3", "aspect_ratio": "16:9"})
        asset_store.mutate_batch(
            d,
            expected_revision=0,
            ops=[
                {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001", "kind": "character", "canonical_name": "A"},
                {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base", "label": "常服", "from": {"chapter": 1}, "design_text": "A"},
                {"op": "add_identity", "entity_id": "ENT-SCN-001", "base_code": "SCN-001", "kind": "scene", "canonical_name": "B"},
                {"op": "add_look", "entity_id": "ENT-SCN-001", "variant_type": "base", "label": "日景", "from": {"chapter": 1}, "design_text": "B"},
            ],
        )
        reg = asset_store.load_registry(d, strict=True)
        u_chr = next(u for u, lk in reg.looks.items() if lk.entity_id == "ENT-CHR-001")
        u_scn = next(u for u, lk in reg.looks.items() if lk.entity_id == "ENT-SCN-001")
        from PIL import Image as I
        buf = io.BytesIO()
        I.new("RGB", (32, 18), (255, 255, 255)).save(buf, format="PNG")
        png = buf.getvalue()
        c_res = asset_media.ingest(d, png, u_chr, "appearance", provider_policy="anime")
        asset_media.review(d, u_chr, c_res["media_id"], "approved")
        s_res = asset_media.ingest(d, png, u_scn, "location", provider_policy="anime")
        asset_media.review(d, u_scn, s_res["media_id"], "approved")
        issues = check_manifest(d)
        assert not [x for x in issues if x[0] == "FAIL"], issues
        plan = asset_media.build_ref_plan(
            d,
            1,
            1,
            "h3",
            storyboard={
                "chapter": 1,
                "segments": [{"segment_id": 1, "subjects": [{"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": u_chr}, {"slot": 2, "entity_id": "ENT-SCN-001", "look_uid": u_scn}], "shots": []}],
            },
        ).model_dump(by_alias=True, mode="json")
        assert [s["slot"] for s in plan["slots"]] == [1, 2], plan
        assert not [x for x in check_plan(d, plan) if x[0] == "FAIL"]
        os.remove(os.path.join(d, c_res["file"].replace("/", os.sep)))
        bad = check_manifest(d)
        assert any(x[0] == "FAIL" for x in bad), bad
    print("✓ check_ref_manifest.py 自检通过（v2 清单/AR6计划）")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="ref_manifest / ref_plan R1–R15 机检")
    p.add_argument("--project", required=False, help="剧目目录")
    p.add_argument("--chapter", type=int, help="只查这一章的 ref_plan")
    p.add_argument("--segment", type=int, help="只查这一段")
    p.add_argument("--model", choices=rm.MODELS, help="只查这一档")
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--json", action="store_true", dest="as_json")
    args = p.parse_args()
    if args.self_test:
        return cmd_selftest()
    if not args.project:
        p.print_help()
        return 2
    project = os.path.abspath(args.project)
    issues = check_manifest(project)
    plans: List[Tuple[str, Dict[str, Any]]] = []
    pdir = rm.plan_dir(project)
    if os.path.isdir(pdir):
        for fn in sorted(os.listdir(pdir)):
            if not fn.endswith(".json"):
                continue
            if args.model and not fn.endswith("-%s.json" % args.model):
                continue
            try:
                with open(os.path.join(pdir, fn), "r", encoding="utf-8") as f:
                    plan = json.load(f)
            except (OSError, ValueError):
                issues.append(_issue("FAIL", "R0", "ref_plan 读不了：%s" % fn))
                continue
            if args.chapter and int(plan.get("chapter") or 0) != args.chapter:
                continue
            if args.segment and int(plan.get("segment") or 0) != args.segment:
                continue
            plans.append((fn, plan))
    for fn, plan in plans:
        if not args.as_json:
            print("\nref_plan %s" % fn)
        issues.extend(check_plan(project, plan))
    if args.as_json:
        fails = sum(1 for lv, _r, _m in issues if lv == "FAIL")
        warns = sum(1 for lv, _r, _m in issues if lv == "WARN")
        print(json.dumps({
            "ok": fails == 0,
            "project": project,
            "chapter": args.chapter,
            "issues": [{"level": lv, "code": code, "message": msg}
                       for lv, code, msg in issues],
            "counts": {"FAIL": fails, "WARN": warns,
                       "MANUAL": sum(1 for lv, _r, _m in issues if lv == "MANUAL")},
        }, ensure_ascii=False, indent=2))
        return 1 if fails else 0
    return print_issues(issues)
