#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_delivery_spec.py — 草稿级平台规格检查 + 交付清单（D11/D12）

真源：
- 画幅/分辨率：`drama_meta.json` 的 `aspect_ratio`（不猜、不新造 format）；
- 时长/字幕/AI 标识/片头：`studio_config.json` 的 `delivery` 段（缺省按统一方案默认）；
- 草稿：`deliver/ch-NNN_jianying/draft_content.json` + `.srt`。

不查码率/响度/黑帧：草稿里没有成片媒体，P6 出 MP4 后由 ffprobe 负责。

用法（统一走 studio，不再提供模块级 CLI）：
    Web 交付页的平台规格检查
    Web 交付页的平台规格检查
    Web 交付页的平台规格检查
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple


from studio_core import export_cutlist # noqa: E402
from studio_core import export_shotlist # noqa: E402
from studio_core import media_provenance # noqa: E402

CODE = "platform.spec"
MESSAGE_PREFIX = "平台规格："

DEFAULTS = {
    "profile": "jianying_draft",
    "target_platform": "douyin",
    "episode_max_sec": 180,
    "episode_target_sec": 90,
    "subtitle_mode": "srt",
    "require_ai_label": True,
    "require_title_card": True,
    "min_resolution": "720p",
    "enforcement": "block",
    "enforcement_reason": "",
}


def _read_json(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def config(project: str) -> Dict[str, Any]:
    raw = _read_json(os.path.join(project, "studio_config.json"))
    section = raw.get("delivery") if isinstance(raw.get("delivery"), dict) else {}
    merged = dict(DEFAULTS)
    merged.update({k: section[k] for k in DEFAULTS if k in section})
    return merged


def draft_dir(project: str, chapter: int) -> str:
    return os.path.join(project, "deliver", "ch-%03d_jianying" % int(chapter))


def manifest_path(project: str, chapter: int) -> str:
    return os.path.join(draft_dir(project, chapter), "manifest.json")


def _expected_frame(project: str) -> Tuple[str, int, int]:
    ratio = str(_read_json(os.path.join(project, "drama_meta.json")).get("aspect_ratio") or "16:9")
    return export_cutlist.aspect_frame(ratio)


def _load_chapter(project: str, chapter: int) -> Dict[str, Any]:
    for path in sorted(glob.glob(os.path.join(project, "scripts", "ch-%03d*.md" % int(chapter)))):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                for item in export_shotlist.parse(fh.read()):
                    if int(item.get("num") or 0) == int(chapter):
                        return item
        except OSError:
            continue
    return {}


def _dialogue_count(chapter: Dict[str, Any]) -> int:
    return sum(len(shot.get("lines") or [])
               for scene in chapter.get("scenes", [])
               for shot in scene.get("shots", []))


def _srt_cue_count(path: str) -> int:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read().count(" --> ")
    except OSError:
        return 0


def _text_values(draft: Dict[str, Any]) -> List[str]:
    out = []
    for material in ((draft.get("materials") or {}).get("texts") or []):
        value = material.get("base_content")
        if value:
            out.append(str(value))
    return out


def _add(issues: List[Tuple[str, str]], level: str, message: str) -> None:
    issues.append((level, MESSAGE_PREFIX + message))


def check(project: str, chapter: int) -> Tuple[List[Tuple[str, str]], Dict[str, Any]]:
    """→ (issues, details)。issues 是 check_delivery 的 (level, message) 口径。"""
    cfg = config(project)
    ratio, width, height = _expected_frame(project)
    details: Dict[str, Any] = {"profile": cfg.get("profile"), "expected": {
        "ratio": ratio, "width": width, "height": height,
        "episode_max_sec": cfg.get("episode_max_sec")}}
    issues: List[Tuple[str, str]] = []

    out = draft_dir(project, chapter)
    draft_path = os.path.join(out, "draft_content.json")
    if not os.path.isfile(draft_path):
        if str(cfg.get("profile") or "") == "jianying_draft":
            _add(issues, "WARN", "草稿尚未导出（%s 缺失），规格检查未执行"
                 % os.path.relpath(draft_path, project).replace("\\", "/"))
        details["status"] = "missing"
        return issues, details

    draft = _read_json(draft_path)
    if not draft:
        _add(issues, "FAIL", "draft_content.json 读不出来，无法核对平台规格")
        details["status"] = "unreadable"
        return issues, details

    canvas = draft.get("canvas_config") if isinstance(draft.get("canvas_config"), dict) else {}
    draft_ratio = str(canvas.get("ratio") or "").strip()
    draft_w, draft_h = canvas.get("width"), canvas.get("height")
    details["draft"] = {"ratio": draft_ratio, "width": draft_w, "height": draft_h}
    if draft_ratio != ratio:
        _add(issues, "FAIL", "画布比例 %s 与 drama_meta.aspect_ratio=%s 不一致"
             % (draft_ratio or "?", ratio))
    if (draft_w, draft_h) != (width, height):
        _add(issues, "FAIL", "画布分辨率 %sx%s 与素材标准 %sx%s 不一致（比例 %s）"
             % (draft_w, draft_h, width, height, ratio))

    min_side = int(str(cfg.get("min_resolution") or "720p").lower().replace("p", "") or 720)
    try:
        if min(int(draft_w or 0), int(draft_h or 0)) < min_side:
            _add(issues, "FAIL", "分辨率低于 %sp 下限（当前 %sx%s）"
                 % (min_side, draft_w, draft_h))
    except (TypeError, ValueError):
        _add(issues, "FAIL", "画布宽高不是整数：%r/%r" % (draft_w, draft_h))

    max_sec = float(cfg.get("episode_max_sec") or 180)
    try:
        duration = float(draft.get("duration") or 0) / 1000000.0
    except (TypeError, ValueError):
        duration = 0.0
    details["duration_sec"] = round(duration, 3)
    if duration > max_sec + 0.5:
        _add(issues, "FAIL", "总时长 %.2fs 超过 episode_max_sec=%ss" % (duration, max_sec))

    video_track = next((t for t in (draft.get("tracks") or []) if t.get("type") == "video"), {})
    edl_sec = sum(float((seg.get("target_timerange") or {}).get("duration") or 0)
                  for seg in (video_track.get("segments") or [])) / 1000000.0
    details["edl_sec"] = round(edl_sec, 3)
    if duration and abs(duration - edl_sec) > 0.5:
        _add(issues, "FAIL", "总时长 %.2fs 与视频轨 EDL 求和 %.2fs 不一致"
             % (duration, edl_sec))

    srt_path = os.path.join(out, "ch-%03d.srt" % int(chapter))
    voice_lines = _dialogue_count(_load_chapter(project, chapter))
    srt_cues = _srt_cue_count(srt_path)
    details.update({"srt": os.path.isfile(srt_path), "srt_cues": srt_cues,
                    "dialogue_lines": voice_lines})
    if str(cfg.get("subtitle_mode") or "srt") == "srt":
        if not os.path.isfile(srt_path):
            _add(issues, "FAIL", "SRT 字幕缺失（%s）" % os.path.relpath(srt_path, project).replace("\\", "/"))
        elif voice_lines != srt_cues:
            _add(issues, "FAIL", "SRT 句数 %s 与台词数 %s 对不上" % (srt_cues, voice_lines))

    texts = _text_values(draft)
    if bool(cfg.get("require_ai_label")) and not any(re.search(r"AI\s*生成|AI生成", t, re.I) for t in texts):
        _add(issues, "FAIL", "文本轨缺少「AI 生成」提示标识")
    title_re = re.compile(r"EP\s*0*%s\b|第\s*0*%s\s*章" % (int(chapter), int(chapter)))
    if bool(cfg.get("require_title_card")) and not any(title_re.search(t) for t in texts):
        _add(issues, "FAIL", "文本轨缺少片头剧名/章号占位（EP%03d）" % int(chapter))

    details["status"] = "checked"
    return issues, details


# --------------------------------------------------------------------------- #
# D12 交付清单：与报告同源，记录产物哈希与门禁结果
# --------------------------------------------------------------------------- #
def _artifact(project: str, path: str, role: str) -> Optional[Dict[str, Any]]:
    if not os.path.isfile(path):
        return None
    return {
        "path": os.path.relpath(path, project).replace("\\", "/"),
        "sha256": media_provenance.sha256_file(path) or "",
        "role": role,
    }


def _gate_rows(project: str, chapter: int) -> List[Dict[str, Any]]:
    try:
        from studio_core import delivery_report
        rep = delivery_report.build(project, chapter)
    except Exception:
        return []
    rows = []
    for group in rep.get("groups") or []:
        for item in group.get("items") or []:
            level = str(item.get("level") or "")
            if level in ("PASS", "SKIPPED"):
                continue
            rows.append({
                "id": item.get("rule_id") or item.get("code") or "",
                "severity": item.get("severity") or "advisory",
                "status": ("waived" if level == "WAIVED" else
                           "fail" if level == "FAIL" else "warn"),
                "reason": (item.get("hint") or item.get("message") or "")[:300],
            })
    return rows


def build_manifest(project: str, chapter: int) -> Dict[str, Any]:
    """生成并写入 `deliver/ch-NNN_jianying/manifest.json`（不覆盖无关文件）。"""
    from studio_core import rule_registry
    from studio_core import source_manifest

    cfg = config(project)
    out = draft_dir(project, chapter)
    if not os.path.isfile(os.path.join(out, "draft_content.json")):
        raise FileNotFoundError("草稿不存在：%s" % out)

    candidates = [
        (os.path.join(project, "scripts", "ch-%03d.md" % int(chapter)), "script"),
        (os.path.join(project, "prompts", "ch-%03d.md" % int(chapter)), "prompt"),
        (os.path.join(project, "assets", ".asset_list.json"), "registry"),
        (os.path.join(project, "drama_meta.json"), "project_meta"),

        (os.path.join(project, "assets", "ref_manifest.json"), "refs"),
        (os.path.join(out, "draft_content.json"), "draft"),
        (os.path.join(out, "draft_meta_info.json"), "draft_meta"),
        (os.path.join(out, "ch-%03d.srt" % int(chapter)), "subtitle"),
        (os.path.join(out, "ch-%03d.fcpxml" % int(chapter)), "timeline"),
    ]
    artifacts = [row for row in (_artifact(project, p, r) for p, r in candidates) if row]

    rec = source_manifest.chapter_record(project, chapter)
    if rec.get("aggregate"):
        source_hash = rec["aggregate"]
    else:
        files = source_manifest.compile_inputs(source_manifest.current_files(project, chapter))
        source_hash = source_manifest.aggregate(files)

    manifest = {
        "schema_version": 1,
        "project": os.path.basename(os.path.normpath(project)),
        "chapter": int(chapter),
        "created_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "source_hash": source_hash,
        "delivery_profile": cfg.get("profile") or "jianying_draft",
        "enforcement": cfg.get("enforcement") or "block",
        "rule_catalog_version": rule_registry.catalog_version(),
        "catalog_sha": rule_registry.catalog_sha(),
        "artifacts": artifacts,
        "gates": _gate_rows(project, chapter),
        "tool_version": "studio-delivery@1",
    }
    path = manifest_path(project, chapter)
    os.makedirs(out, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)
    return manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="check_delivery_spec.py",
                                 description="草稿级平台规格检查（D11）/ 交付清单（D12）")
    ap.add_argument("--project", required=True)
    ap.add_argument("--chapter", type=int, required=True)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--write-manifest", action="store_true")
    args = ap.parse_args(argv)

    issues, details = check(args.project, args.chapter)
    failed = sum(1 for level, _ in issues if level == "FAIL")
    warned = sum(1 for level, _ in issues if level == "WARN")
    manifest = None
    if args.write_manifest and not failed and details.get("status") == "checked":
        manifest = build_manifest(args.project, args.chapter)

    if args.json:
        print(json.dumps({
            "ok": failed == 0,
            "gate": "delivery",
            "chapter": args.chapter,
            "status": "fail" if failed else ("warn" if warned else "pass"),
            "details": details,
            "issues": [{"level": lv, "code": CODE, "message": msg} for lv, msg in issues],
            "manifest": manifest,
        }, ensure_ascii=False, indent=2))
    else:
        print("平台规格 第 %s 章：%s（FAIL %s / WARN %s）"
              % (args.chapter, "FAIL" if failed else ("WARN" if warned else "PASS"), failed, warned))
        for level, message in issues:
            print("  [%s] %s" % (level, message))
        if manifest:
            print("✓ 已写交付清单 %s（%s 个产物）"
                  % (manifest_path(args.project, args.chapter), len(manifest["artifacts"])))
    return 1 if failed else 0
