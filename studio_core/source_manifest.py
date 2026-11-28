#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""source_manifest.py — 章节级源清单 v2（files + asset_deps + prompt_sha256）。

`.studio/source_manifest.json` 记录每章编译时的源文件哈希、资产闭包摘要与产物摘要：
- 编译锁、preflight 缓存、豁免过期、stale 状态、追溯都读这一份；
- `files` 只收 `scripts/ch-*.md`、`storyboard/ch-*.json`、`03-画风锁.md` 与 `project_meta`（sha 字符串）；
- `asset_deps` 由 `asset_timeline.chapter_asset_deps` 计算，`qa_digest` 单列在 `ChapterRecord` 中，不进 `asset_digest`。
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from studio_core import fsio, project_meta
from studio_core.contracts import AssetDeps, ChapterRecord

SCHEMA_VERSION = 2
MANIFEST_REL = os.path.join(".studio", "source_manifest.json")
SOURCE_GLOBS = (
    "scripts/ch-*.md",
    "storyboard/ch-*.json",
    "03-画风锁.md",
)


def manifest_path(project: str) -> str:
    return os.path.join(project, MANIFEST_REL)


def _sha(data: str) -> str:
    return "sha256:" + hashlib.sha256(data.encode("utf-8")).hexdigest()


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _rel(project: str, path: str) -> str:
    return os.path.relpath(path, project).replace("\\", "/")


def _normalize_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _hash_file(project: str, path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    return _sha(text)


def _in_chapter_scope(rel_path: str, chapter: int) -> bool:
    """scripts/ch-001-003.md / storyboard/ch-001.json 只属于其覆盖的章。"""
    name = os.path.basename(rel_path)
    match = re.match(r"ch-(\d+)(?:-(\d+))?\.(?:md|json)$", name)
    if not match:
        return True
    start = int(match.group(1))
    end = int(match.group(2) or start)
    return start <= chapter <= end


def _expand(project: str, patterns: Iterable[str]) -> List[str]:
    out = []
    for pat in patterns:
        full = os.path.join(project, pat)
        if any(ch in pat for ch in "*?["):
            out.extend(sorted(glob.glob(full, recursive=True)))
        elif os.path.isfile(full):
            out.append(full)
    return sorted({p for p in out if os.path.isfile(p)})


def current_files(
    project: str,
    chapter: Optional[int] = None,
    patterns: Optional[Iterable[str]] = None,
) -> Dict[str, str]:
    """→ {源键: sha256}。

    默认只收 `SOURCE_GLOBS`（剧本、分镜、画风锁）与 `project_meta`（三键摘要 sha256）；
    指定 `patterns` 时按 glob 展开计算这些文件（供豁免 scope_hash 使用）。
    """
    if patterns:
        return {
            _rel(project, p): _hash_file(project, p)
            for p in _expand(project, patterns)
        }
    files: Dict[str, str] = {}
    chapter_num = int(chapter) if chapter else None
    for pat in SOURCE_GLOBS:
        for p in _expand(project, [pat]):
            rel_path = _rel(project, p)
            if (
                chapter_num
                and pat in ("scripts/ch-*.md", "storyboard/ch-*.json")
                and not _in_chapter_scope(rel_path, chapter_num)
            ):
                continue
            files[rel_path] = _hash_file(project, p)
    files["project_meta"] = project_meta.digest(project)["sha256"]
    return dict(sorted(files.items()))


def compile_inputs(files: Dict[str, str]) -> Dict[str, str]:
    """返回参与编译判鲜的有序文件哈希映射。"""
    return dict(sorted((files or {}).items()))


def aggregate(files: Dict[str, str]) -> str:
    payload = "\n".join("%s=%s" % (k, files[k]) for k in sorted(files))
    return _sha(payload)


def read(project: str) -> Dict[str, Any]:
    data = fsio.read_json(manifest_path(project), default={})
    return data if isinstance(data, dict) else {}


def chapter_record(project: str, chapter: int) -> Dict[str, Any]:
    return ((read(project).get("chapters") or {}).get(str(int(chapter))) or {})


def _read_prompt_text(project: str, chapter: int) -> Optional[str]:
    prompt_path = os.path.join(project, "prompts", "ch-%03d.md" % int(chapter))
    if not os.path.isfile(prompt_path):
        return None
    with open(prompt_path, "r", encoding="utf-8", errors="replace") as handle:
        return handle.read()


def _is_v2_record(manifest_data: Dict[str, Any], rec: Dict[str, Any]) -> bool:
    if int(manifest_data.get("schema_version") or 1) < SCHEMA_VERSION:
        return False
    deps = rec.get("asset_deps")
    if not isinstance(deps, dict):
        return False
    return int(deps.get("schema_version") or 0) == SCHEMA_VERSION


def status(
    project: str,
    chapter: int,
    current_asset_deps: Optional[Dict[str, Any]] = None,
) -> Tuple[str, List[str]]:
    """→ (fresh|stale|missing, 变化项列表)。

    比较 `files`、`asset_deps` 规范化 JSON 与 `prompt_sha256`；
    旧 schema v1 记录返回 `("stale", ["schema_upgrade"])`，重编译一次后转 `fresh`。
    """
    data = read(project)
    rec = ((data.get("chapters") or {}).get(str(int(chapter))) or {})
    if not rec:
        return "missing", []
    if not _is_v2_record(data, rec):
        return "stale", ["schema_upgrade"]

    saved_files = rec.get("files") if isinstance(rec.get("files"), dict) else {}
    cur_files = current_files(project, chapter)
    changed = [
        k for k in sorted(set(saved_files) | set(cur_files))
        if saved_files.get(k) != cur_files.get(k)
    ]

    if current_asset_deps is None:
        from studio_core import asset_timeline

        current_asset_deps = asset_timeline.chapter_asset_deps(project, int(chapter))
    saved_deps = rec.get("asset_deps") or {}
    if _canonical_json(saved_deps) != _canonical_json(current_asset_deps):
        changed.append("asset_deps")

    prompt_rel = "prompts/ch-%03d.md" % int(chapter)
    prompt_path = os.path.join(project, "prompts", "ch-%03d.md" % int(chapter))
    saved_prompt = str(rec.get("prompt_sha256") or "")
    if not os.path.isfile(prompt_path):
        changed.append(prompt_rel)
    elif _hash_file(project, prompt_path) != saved_prompt:
        changed.append(prompt_rel)

    return ("stale" if changed else "fresh"), changed


def commit_chapter(
    project: str,
    chapter: int,
    files: Dict[str, str],
    asset_deps: Dict[str, Any],
    compiler_version: str = "web-only",
    qa_digest: Optional[List[Dict[str, Any]]] = None,
    prompt_text: Optional[str] = None,
) -> Dict[str, Any]:
    """单写入口：持有 `source_manifest` 锁，原子提交章节记录 v2。"""
    chapter_num = int(chapter)
    if prompt_text is None:
        disk_text = _read_prompt_text(project, chapter_num)
        norm_prompt = disk_text if disk_text is not None else ""
    else:
        norm_prompt = _normalize_text(prompt_text)

    deps_model = AssetDeps.model_validate(asset_deps)
    record_model = ChapterRecord(
        files=dict(sorted((files or {}).items())),
        asset_deps=deps_model,
        prompt_sha256=_sha(norm_prompt),
        prompt_chars=len(norm_prompt),
        qa_digest=list(qa_digest or []),
        compiled_at=datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        compiler_version=compiler_version or "web-only",
    )
    record = record_model.model_dump()

    path = manifest_path(project)
    with fsio.lock_file(project, "source_manifest"):
        existing = read(project)
        chapters = dict(existing.get("chapters") or {}) if isinstance(existing.get("chapters"), dict) else {}
        chapters[str(chapter_num)] = record
        payload = {
            "schema_version": SCHEMA_VERSION,
            "compiler_version": compiler_version or "web-only",
            "chapters": chapters,
        }
        fsio.atomic_json(path, payload)
    return record


def write(project: str, chapter: int, compiler_version: str = "studio") -> Dict[str, Any]:
    """薄 wrapper：按当前源文件与资产依赖提交 v2 章节记录。"""
    from studio_core import asset_timeline

    chapter_num = int(chapter)
    files = current_files(project, chapter_num)
    deps = asset_timeline.chapter_asset_deps(project, chapter_num)
    return commit_chapter(
        project,
        chapter_num,
        files=files,
        asset_deps=deps,
        compiler_version=compiler_version or "web-only",
    )


def mark_stale(project: str, chapter: int) -> None:
    """主动将该章标记为需重编译（保留记录以便编译锁识别）。"""
    path = manifest_path(project)
    with fsio.lock_file(project, "source_manifest"):
        data = read(project)
        chapters = data.get("chapters") if isinstance(data.get("chapters"), dict) else None
        if not chapters:
            return
        rec = chapters.get(str(int(chapter)))
        if not isinstance(rec, dict):
            return
        rec["prompt_sha256"] = "sha256:stale"
        fsio.atomic_json(path, data)


def scope_hash(project: str, chapter: Optional[int], depends_on: Iterable[str]) -> str:
    """豁免 scope_hash：按依赖文件模式汇总计算摘要。"""
    patterns = [p for p in (depends_on or []) if p]
    if not patterns:
        return ""
    files = current_files(project, None, patterns=patterns)
    return aggregate(files)


def ensure(project: str, chapter: int, compiler_version: str = "studio") -> Dict[str, Any]:
    """没有清单时补写；已有记录原样返回。"""
    rec = chapter_record(project, chapter)
    if rec:
        return rec
    return write(project, chapter, compiler_version)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="source_manifest.py",
                                 description="章节级源清单 v2：写 / 读 / 判 stale")
    ap.add_argument("--project", required=True)
    ap.add_argument("--chapter", type=int, required=True)
    ap.add_argument("--write", action="store_true", help="按当前源提交 v2 清单")
    ap.add_argument("--status", action="store_true", help="只读判 fresh/stale")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.write:
        rec = write(a.project, a.chapter)
        digest = ((rec.get("asset_deps") or {}).get("asset_digest") or "")[:19]
        print(("✓ 已提交 %s（asset_deps %s）" % (manifest_path(a.project), digest))
              if not a.json else json.dumps(rec, ensure_ascii=False, indent=2))
        return 0
    st, changed = status(a.project, a.chapter)
    if a.json:
        print(json.dumps({"status": st, "changed": changed}, ensure_ascii=False, indent=2))
    else:
        print("%s 第 %s 章：%s%s" % (os.path.basename(os.path.normpath(a.project)), a.chapter, st,
                                    ("（" + "、".join(changed) + "）") if changed else ""))
    return 0 if st in ("fresh", "missing") else 1
