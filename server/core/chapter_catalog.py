"""章节目录物化视图（Project Chapter Catalog）。

职责边界：

- **写路径**：导入/解析时由 ``parse-chapters`` 落章节切片与目录；
  计划变更、剧本落盘只改各自的真源文件，目录按指纹增量刷新。
- **读路径**：``GET /api/novel/chapters`` 只读这份目录，不重读原著、
  不重写任何章节文件、不做 N 份数据的渲染期 join。

目录由三个指纹决定：原著文件、章节计划、剧本目录。指纹不变直接复用，
因此每次进入章节列表的代价是「三次 stat + 一次读取小 JSON」，而不是
「解析 348 万字 + 重写 1453 个文件」。

设计取舍：
- 章节元数据优先取 ``chapter_plan.json`` 的 ``chapters``；没有计划
  时才回退到原著解析。解析只用于生成目录，不落盘切片（切片是导入的产物）。
- 章号为唯一工作单元（编号恒等式：章号 N = ch-NNN 文件 = 计划条目），
  剧本完成态在服务端聚合，前端不再用多份异步数据拼状态。
- 读路径入口先做旧数据惰性迁移（plan_migration.ensure_migrated），
  迁移失败只告警不阻断目录读取。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import threading
import time
from typing import Any

logger = logging.getLogger("studio.chapter_catalog")

try:  # pragma: no cover - 由测试/路由导入时必然可用
    from studio_core import novel_index  # type: ignore
except Exception:  # pragma: no cover
    novel_index = None  # type: ignore

# catalog 自身格式版本：bump 到 2 以强制章口径条目结构（chapter/chapters/
# chapter_count/chapter_source/done_chapters）重建，避免旧 ep 口径缓存被指纹复用。
SCHEMA_VERSION = 2
CATALOG_REL = os.path.join(".studio", "chapter-catalog.json")
SOURCE_CANDIDATES = ("00-原著全文.txt", "00-原著章节.md")
PLAN_FILE = "chapter_plan.json"
SCRIPTS_DIR = "scripts"

_LOCK_GUARD = threading.Lock()
_LOCKS: dict[str, threading.Lock] = {}
_MEMORY: dict[str, tuple[str, dict[str, Any]]] = {}


def catalog_path(project_dir: str) -> str:
    return os.path.join(os.path.realpath(project_dir), CATALOG_REL)


def _lock_for(project_dir: str) -> threading.Lock:
    key = os.path.realpath(project_dir).lower()
    with _LOCK_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def _stat_pair(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (int(st.st_mtime_ns), int(st.st_size))


def _source_path(project_dir: str) -> str | None:
    for name in SOURCE_CANDIDATES:
        path = os.path.join(project_dir, name)
        if os.path.isfile(path):
            return path
    return None


def _ensure_migrated_safe(project_dir: str) -> None:
    """读路径入口的旧数据惰性迁移（C-MIGRATE@1 调用点 3）。

    迁移失败不阻断目录读取，只记 warning；下次重入由 ensure_migrated
    的短路规则重新判定。
    """
    try:
        from server.core.plan_migration import ensure_migrated

        ensure_migrated(project_dir)
    except Exception as exc:
        logger.warning("旧数据迁移失败（不阻断章节目录读取）: %s", exc)


def _scripts_signature(project_dir: str) -> tuple[str, list[int]]:
    """剧本目录指纹：文件名 + 大小 + mtime，一次 scandir 完成。

    只有真实存在且非空的 ``ch-*.md`` 才算「已生成剧本」，与
    ``GET /api/script/chapters`` 的判据保持一致。
    """

    scripts_dir = os.path.join(project_dir, SCRIPTS_DIR)
    parts: list[str] = []
    done_chapters: list[int] = []
    try:
        entries = list(os.scandir(scripts_dir))
    except OSError:
        entries = []
    for entry in entries:
        name = entry.name
        if not name.startswith("ch-") or not name.endswith(".md"):
            continue
        stem = name[3:-3]
        if not stem.isdigit():
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        chapter = int(stem)
        parts.append(f"{name}:{int(st.st_size)}:{int(st.st_mtime_ns)}")
        if st.st_size > 0:
            done_chapters.append(chapter)
    parts.sort()
    done_chapters.sort()
    digest = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest() if parts else ""
    return digest, done_chapters


def _signatures(project_dir: str) -> dict[str, Any]:
    source_path = _source_path(project_dir)
    source_stat = _stat_pair(source_path) if source_path else None
    plan_path = os.path.join(project_dir, PLAN_FILE)
    plan_stat = _stat_pair(plan_path)
    scripts_sig, done_chapters = _scripts_signature(project_dir)
    return {
        "source": {
            "path": os.path.basename(source_path) if source_path else "",
            "mtime_ns": source_stat[0] if source_stat else 0,
            "size": source_stat[1] if source_stat else 0,
        },
        "plan": {
            "mtime_ns": plan_stat[0] if plan_stat else 0,
            "size": plan_stat[1] if plan_stat else 0,
        },
        "scripts": {"signature": scripts_sig, "done_chapters": done_chapters},
    }


def _fingerprint(signatures: dict[str, Any]) -> str:
    payload = json.dumps(signatures, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:20]


def _read_json(path: str) -> dict[str, Any] | None:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _atomic_write(path: str, data: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def _chapter_rows_from_plan(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """计划条目（C-STORE@1 ChapterPlanItem）→ 章节元数据行。"""

    rows: list[dict[str, Any]] = []
    for item in plan.get("chapters") or []:
        if not isinstance(item, dict):
            continue
        try:
            num = int(item.get("chapter"))
        except (TypeError, ValueError):
            continue
        rows.append(
            {
                "num": num,
                "title": str(item.get("title") or f"第{num}章"),
                "chars": int(item.get("chars") or 0),
                "line_count": None,
            }
        )
    return rows


def _chapter_rows_from_source(project_dir: str) -> list[dict[str, Any]]:
    """没有可用计划时，从原著现算章节元数据；不写切片文件。"""

    if novel_index is None:
        return []
    source_path = _source_path(project_dir)
    if not source_path:
        return []
    try:
        text, _encoding = novel_index.read_text(source_path)
        _pattern, hits, lines = novel_index.detect_chapters(text)
        built = novel_index.build_chapters(hits, lines)
    except Exception:
        return []
    rows: list[dict[str, Any]] = []
    # 与切片落盘同口径：用顺序位次而不是源文标题号（标题号可能重复/跳号，
    # 直接当章号会让目录出现重复 num，与 ch-NNN 文件错位）。
    for seq, chapter in enumerate(built, start=1):
        rows.append(
            {
                "num": seq,
                "title": str(
                    chapter.get("title") or f"第{seq}章"
                ),
                "chars": int(chapter.get("chars") or 0),
                "line_count": int(chapter.get("end", 0)) - int(chapter.get("start", 0)),
            }
        )
    if not rows:
        # 与 parse-chapters 的单章兜底同口径：没有可识别的章节标题时整本算一章。
        rows = [
            {
                "num": 1,
                "title": "第1章 全文",
                "chars": len("".join(ch for ch in text if not ch.isspace())),
                "line_count": text.count("\n") + 1,
            }
        ]
    return rows


def _compose_chapters(
    rows: list[dict[str, Any]],
    done_chapters: list[int],
    has_plan: bool,
) -> list[dict[str, Any]]:
    """章为唯一工作单元：一章一条，章号即编号恒等式，不再做跨单元映射。"""

    done_set = set(done_chapters)
    chapters: list[dict[str, Any]] = []
    for row in rows:
        num = int(row["num"])
        done_for_chapter = [num] if num in done_set else []
        chapters.append(
            {
                "num": num,
                "title": row["title"],
                "chars": row["chars"],
                "line_count": row.get("line_count"),
                "chapter": num,
                "chapters": [num],
                "chapter_count": 1,
                "chapter_source": "plan" if has_plan else "unmapped",
                "done_chapters": done_for_chapter,
                "has_script": bool(done_for_chapter),
                "status": "done" if done_for_chapter else "pending",
            }
        )
    return chapters


def _apply_status(chapters: list[dict[str, Any]], done_chapters: list[int]) -> None:
    done_set = set(done_chapters)
    for chapter in chapters:
        num = int(chapter["num"])
        done_for_chapter = [num] if num in done_set else []
        chapter["done_chapters"] = done_for_chapter
        chapter["has_script"] = bool(done_for_chapter)
        chapter["status"] = "done" if done_for_chapter else "pending"


def _build(
    project_dir: str,
    signatures: dict[str, Any],
    previous: dict[str, Any] | None,
    force: bool,
    prefer_source: bool,
) -> dict[str, Any]:
    previous_chapters = previous.get("chapters") if previous else None
    same_inputs = bool(
        previous
        and previous.get("source") == signatures["source"]
        and previous.get("plan") == signatures["plan"]
    )
    same_chapters = isinstance(previous_chapters, list) and same_inputs

    plan_path = os.path.join(project_dir, PLAN_FILE)
    plan = _read_json(plan_path) if os.path.isfile(plan_path) else None

    if not force and same_chapters:
        chapters = [dict(item) for item in previous_chapters]  # type: ignore[union-attr]
    else:
        if prefer_source:
            rows = _chapter_rows_from_source(project_dir)
            if not rows:
                rows = _chapter_rows_from_plan(plan) if plan else []
        else:
            rows = _chapter_rows_from_plan(plan) if plan else []
            if not rows:
                rows = _chapter_rows_from_source(project_dir)
        chapters = _compose_chapters(rows, signatures["scripts"]["done_chapters"], bool(plan))

    _apply_status(chapters, signatures["scripts"]["done_chapters"])
    total_chars = sum(int(item.get("chars") or 0) for item in chapters)
    recommended = int(chapters[0]["num"]) if chapters else 1
    return {
        "schema_version": SCHEMA_VERSION,
        "fingerprint": _fingerprint(signatures),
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
            "total_chars": total_chars,
            "recommended_chapter": recommended,
            "done_chapters": sum(1 for item in chapters if item.get("status") == "done"),
        },
    }


def load_catalog(
    project_dir: str,
    force: bool = False,
    prefer_source: bool = False,
) -> tuple[dict[str, Any], str]:
    """读取（必要时刷新）章节目录。

    返回 ``(catalog, fingerprint)``；fingerprint 直接用作 ETag。
    刷新在同一剧目的进程锁内完成，避免并发 GET 重复构建。
    入口先做旧数据惰性迁移（失败只告警，不阻断读取）。
    """

    project_dir = os.path.realpath(project_dir)
    _ensure_migrated_safe(project_dir)
    signatures = _signatures(project_dir)
    fingerprint = _fingerprint(signatures)

    if not force:
        cached = _MEMORY.get(project_dir.lower())
        if cached and cached[0] == fingerprint:
            return cached[1], fingerprint

    with _lock_for(project_dir):
        # 等锁期间别的线程可能已经刷新过，重新做一次指纹判定
        signatures = _signatures(project_dir)
        fingerprint = _fingerprint(signatures)
        cached = _MEMORY.get(project_dir.lower())
        if not force and cached and cached[0] == fingerprint:
            return cached[1], fingerprint

        previous = _read_json(catalog_path(project_dir))
        if (
            previous
            and not force
            and previous.get("schema_version") == SCHEMA_VERSION
            and previous.get("fingerprint") == fingerprint
        ):
            _MEMORY[project_dir.lower()] = (fingerprint, previous)
            return previous, fingerprint

        catalog = _build(project_dir, signatures, previous, force, prefer_source)
        try:
            _atomic_write(catalog_path(project_dir), catalog)
        except OSError:
            pass
        _MEMORY[project_dir.lower()] = (fingerprint, catalog)
        return catalog, fingerprint


def rebuild_catalog(project_dir: str) -> tuple[dict[str, Any], str]:
    """显式重建：导入/解析完成后以原著为准重算章节边界。"""

    return load_catalog(project_dir, force=True, prefer_source=True)
