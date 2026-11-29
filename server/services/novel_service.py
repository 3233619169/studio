"""Novel source upload and materialized chapter split use cases."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional

from server.core import chapter_catalog
from server.services.errors import ServiceError
from studio_core import chapter_plan, fsio, novel_index

CHAPTER_SPLIT_VERSION = 1
_SPLIT_MANIFEST_REL = os.path.join(".studio", "chapter-split.json")
SOURCE_FILE = "00-原著全文.txt"
CHAPTER_INDEX_FILE = "00-原著章节.md"


def compute_or_load_chapter_plan(target_dir: str) -> Dict[str, Any]:
    """Read the canonical plan or atomically publish the deterministic fallback."""
    plan_file = os.path.join(target_dir, "chapter_plan.json")
    if os.path.isfile(plan_file):
        try:
            with open(plan_file, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict) and data.get("chapters") is not None:
                return data
        except Exception:
            pass

    source_file = os.path.join(target_dir, SOURCE_FILE)
    text = ""
    if os.path.isfile(source_file):
        with open(source_file, "r", encoding="utf-8") as handle:
            text = handle.read()

    plan_obj = chapter_plan.build_fallback_plan(text)
    try:
        fsio.atomic_json(plan_file, plan_obj)
    except OSError as exc:
        raise ServiceError(500, f"章节计划落盘失败: {exc}") from exc
    return plan_obj


def chapter_index_payload(catalog: Dict[str, Any]) -> Dict[str, Any]:
    plan_meta = catalog.get("plan") or {}
    stats = catalog.get("stats") or {}
    chapters = catalog.get("chapters") or []
    return {
        "ok": True,
        "schema_version": int(catalog.get("schema_version") or chapter_catalog.SCHEMA_VERSION),
        "count": int(stats.get("chapters_count") or len(chapters)),
        "chapters_count": int(stats.get("chapters_count") or len(chapters)),
        "total_chars": int(stats.get("total_chars") or 0),
        "recommended_chapter": int(stats.get("recommended_chapter") or 1),
        "planning_method": plan_meta.get("planning_method"),
        "stale": plan_meta.get("status") == "stale",
        "chapters": chapters,
        "stats": stats,
    }


def upload_source(target_dir: str, text: str) -> Dict[str, Any]:
    """Create the canonical source once; replacing it requires a separate explicit workflow."""
    source_file = os.path.join(target_dir, SOURCE_FILE)
    with fsio.transaction(target_dir):
        if os.path.lexists(source_file):
            raise ServiceError(409, "原著真源已存在，上传不会覆盖它；请新建剧目或使用明确的换书流程")
        fsio.write_atomic(source_file, text)
    return {
        "ok": True,
        "chars": len(text),
        "filename": SOURCE_FILE,
        "message": f"原著全文上传成功，共 {len(text)} 字",
    }


def _source_signature(source_file: str) -> Dict[str, Any]:
    st = os.stat(source_file)
    return {"name": os.path.basename(source_file), "size": int(st.st_size), "mtime_ns": int(st.st_mtime_ns)}


def _split_manifest_path(target_dir: str) -> str:
    return os.path.join(target_dir, _SPLIT_MANIFEST_REL)


def _split_reusable(chapters_dir: str, source_sig: Dict[str, Any], manifest: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(manifest, dict):
        return False
    if int(manifest.get("schema_version") or 0) != 1:
        return False
    if int(manifest.get("splitter_version") or 0) != CHAPTER_SPLIT_VERSION:
        return False
    if manifest.get("source") != source_sig:
        return False
    items = manifest.get("chapters")
    if not isinstance(items, list) or not items:
        return False
    try:
        actual = {entry.name: int(entry.stat().st_size) for entry in os.scandir(chapters_dir) if entry.is_file()}
    except OSError:
        return False
    for item in items:
        if not isinstance(item, dict):
            return False
        name, size = item.get("file"), item.get("size")
        if not isinstance(name, str) or not isinstance(size, int) or actual.get(name) != size:
            return False
    return True


def _detect_chapters(text: str) -> List[Dict[str, Any]]:
    """Only a successful parse with no headings may use the intentional single-chapter fallback."""
    try:
        _pattern, hits, lines = novel_index.detect_chapters(text)
        built = novel_index.build_chapters(hits, lines)
    except Exception as exc:
        raise ServiceError(500, f"章节解析失败，未写入切片或 manifest：{exc}") from exc
    if built:
        return [
            {
                "num": seq,
                "chapter": seq,
                "title": ch["title"],
                "chars": ch["chars"],
                "line_count": ch["end"] - ch["start"],
                "start_line": ch["start"] + 1,
                "body": ch["body"],
            }
            for seq, ch in enumerate(built, start=1)
        ]
    return [{
        "num": 1,
        "chapter": 1,
        "title": "第1章 全文",
        "chars": len(re.sub(r"\s", "", text)),
        "line_count": text.count("\n") + 1,
        "start_line": 1,
        "body": text,
    }]


def _catalog_without_write(target_dir: str, parsed: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compose the catalog through its pure core helpers and stage it with the split.

    Reusing the already parsed rows avoids a second parser invocation (and a second,
    silently swallowed failure mode). The catalog module remains the schema owner.
    """
    signatures = chapter_catalog._signatures(target_dir)
    plan_path = os.path.join(target_dir, chapter_catalog.PLAN_FILE)
    plan = chapter_catalog._read_json(plan_path) if os.path.isfile(plan_path) else None
    rows = [{
        "num": int(chapter["num"]),
        "title": str(chapter["title"]),
        "chars": int(chapter["chars"]),
        "line_count": int(chapter["line_count"]),
    } for chapter in parsed]
    done = signatures["scripts"]["done_chapters"]
    chapters = chapter_catalog._compose_chapters(rows, done, bool(plan))
    chapter_catalog._apply_status(chapters, done)
    return {
        "schema_version": chapter_catalog.SCHEMA_VERSION,
        "fingerprint": chapter_catalog._fingerprint(signatures),
        "built_at": time.time(),
        "source": signatures["source"],
        "plan": {
            **signatures["plan"],
            "plan_id": (plan or {}).get("plan_id"),
            "revision": (plan or {}).get("revision"),
            "status": (plan or {}).get("status"),
            "planning_method": (plan or {}).get("planning_method"),
            "chapter_count": len((plan or {}).get("chapters") or []),
        },
        "scripts": signatures["scripts"],
        "chapters": chapters,
        "stats": {
            "chapters_count": len(chapters),
            "total_chars": sum(int(item.get("chars") or 0) for item in chapters),
            "recommended_chapter": chapters[0]["num"] if chapters else 1,
            "done_chapters": sum(1 for item in chapters if item.get("status") == "done"),
        },
    }


def parse_chapters(target_dir: str, *, force: bool = False) -> Dict[str, Any]:
    source_file = os.path.join(target_dir, SOURCE_FILE)
    if not os.path.isfile(source_file):
        raise ServiceError(404, "未找到 00-原著全文.txt，请先上传原著")
    source_sig = _source_signature(source_file)
    chapters_dir = os.path.join(target_dir, "chapters")
    manifest_path = _split_manifest_path(target_dir)
    if not force and _split_reusable(chapters_dir, source_sig, fsio.read_json(manifest_path)):
        catalog, _etag = chapter_catalog.load_catalog(target_dir)
        return chapter_index_payload(catalog)

    try:
        text = fsio.read_text(source_file)
    except UnicodeDecodeError as exc:
        raise ServiceError(500, f"原著编码损坏，未写入切片或 manifest：{exc}") from exc
    parsed = _detect_chapters(text)  # Parse fully before opening the write transaction.
    md_content = "# 原著章节索引\n\n| 章节 | 标题 | 字数 |\n| :--- | :--- | :--- |\n"
    md_content += "".join(f"| {c['num']} | {c['title']} | {c['chars']} |\n" for c in parsed)
    manifest_files = []
    for chapter in parsed:
        name = f"ch-{chapter['num']:03d}.txt"
        manifest_files.append({"num": chapter["num"], "file": name, "size": len(chapter["body"].encode("utf-8"))})

    catalog = _catalog_without_write(target_dir, parsed)
    with fsio.transaction(target_dir):
        for chapter, item in zip(parsed, manifest_files):
            fsio.write_atomic(os.path.join(chapters_dir, item["file"]), chapter["body"])
        fsio.write_atomic(os.path.join(target_dir, CHAPTER_INDEX_FILE), md_content)
        fsio.atomic_json(manifest_path, {
            "schema_version": 1,
            "splitter_version": CHAPTER_SPLIT_VERSION,
            "built_at": time.time(),
            "source": source_sig,
            "chapters": manifest_files,
        })
        fsio.atomic_json(chapter_catalog.catalog_path(target_dir), catalog)
    chapter_catalog._MEMORY[os.path.realpath(target_dir).lower()] = (catalog["fingerprint"], catalog)
    return chapter_index_payload(catalog)
