# -*- coding: utf-8 -*-
"""server/routers/novel.py — 原著上传、章节解析、章节规划与流式任务路由。"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from typing import Any, AsyncGenerator, Dict, List, Optional
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from server.api_contract import contract_router
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

logger = logging.getLogger("studio.novel")

try:
    from studio_core import novel_index
except ImportError:
    novel_index = None

# 章节计划引擎真源（chapter_plan）与提示词真源（prompt_rules）
from studio_core import chapter_plan, prompt_rules

from server.state import get_active_project_dir
from server.core import chapter_catalog
from server.schemas import ChapterIndexResponse

router = contract_router(tags=["Novel"])


class SavePlanRequest(BaseModel):
    project: Optional[str] = None
    drama: Optional[str] = None
    plan: Optional[Dict[str, Any]] = None
    raw: Optional[str] = None


class PlanJobRequest(BaseModel):
    project: Optional[str] = None
    drama: Optional[str] = None
    dramaPath: Optional[str] = None

    scope: Optional[str] = "all"
    client_request_id: Optional[str] = None


def _ensure_migrated_safe(target_dir: str) -> None:
    """读路径入口的旧数据惰性迁移（C-MIGRATE@1 调用点 1）。

    迁移失败不阻断读取，只记 warning；下次重入由 ensure_migrated 的
    短路规则重新判定。
    """
    try:
        from server.core.plan_migration import ensure_migrated

        ensure_migrated(target_dir)
    except Exception as exc:
        logger.warning("旧数据迁移失败（不阻断章节计划读取）: %s", exc)


def _atomic_write_json(path: str, data: Dict[str, Any]) -> None:
    """计划读写一律临时文件 + os.replace 原子替换（C-STORE@1）。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# 章节切片拆分器版本：切分算法（novel_index.detect_chapters 口径）变化时 +1，
# 旧切片会在下次解析时自动重建，而不是继续复用错误边界。
CHAPTER_SPLIT_VERSION = 1
_SPLIT_MANIFEST_REL = os.path.join(".studio", "chapter-split.json")


def _source_signature(source_file: str) -> Dict[str, Any]:
    st = os.stat(source_file)
    return {
        "name": os.path.basename(source_file),
        "size": int(st.st_size),
        "mtime_ns": int(st.st_mtime_ns),
    }


def _split_manifest_path(target_dir: str) -> str:
    return os.path.join(target_dir, _SPLIT_MANIFEST_REL)


def _read_split_manifest(path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _split_reusable(
    chapters_dir: str,
    source_sig: Dict[str, Any],
    manifest: Optional[Dict[str, Any]],
) -> bool:
    """切片只在「源文件未变 + 拆分器版本未变 + 文件齐全」时复用。

    这是「拆一次就固定」的判据：不拿 mtime 猜内容，也不在每次进列表时重写 N 个文件。
    """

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
        actual = {
            entry.name: int(entry.stat().st_size)
            for entry in os.scandir(chapters_dir)
            if entry.is_file()
        }
    except OSError:
        return False
    for item in items:
        if not isinstance(item, dict):
            return False
        name = item.get("file")
        size = item.get("size")
        if not isinstance(name, str) or not isinstance(size, int):
            return False
        if actual.get(name) != size:
            return False
    return True


@router.post("/api/novel/upload")
async def upload_novel(
    project: Optional[str] = Form(None),
    drama: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
    text: Optional[str] = Form(None),
):
    target_dir = get_active_project_dir(project or drama)
    source_file = os.path.join(target_dir, "00-原著全文.txt")

    if file:
        content = await file.read()
        try:
            text_str = content.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text_str = content.decode("gb18030")
            except UnicodeDecodeError:
                text_str = content.decode("utf-8", errors="replace")
    elif text:
        text_str = text
    else:
        raise HTTPException(status_code=400, detail="未提供小说文本或文件")

    with open(source_file, "w", encoding="utf-8") as f:
        f.write(text_str)

    return {
        "ok": True,
        "chars": len(text_str),
        "filename": "00-原著全文.txt",
        "message": f"原著全文上传成功，共 {len(text_str)} 字",
    }


@router.get("/api/novel/source")
async def get_novel_source(
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
    chapter: Optional[int] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    proj_name = os.path.basename(target_dir)

    ch_int = None
    if chapter is not None:
        try:
            ch_int = int(chapter)
        except (ValueError, TypeError):
            ch_int = None

    if ch_int is not None:
        cand_files = [
            os.path.join(target_dir, "chapters", f"ch-{ch_int:03d}.txt"),
            os.path.join(target_dir, "chapters", f"ch-{ch_int}.txt"),
            os.path.join(target_dir, "chapters", f"ch-{ch_int:02d}.txt"),
            os.path.join(target_dir, "chapters", f"ch-{ch_int:04d}.txt"),
        ]
        ch_file = next((f for f in cand_files if os.path.isfile(f)), None)
        if ch_file:
            with open(ch_file, "r", encoding="utf-8") as f:
                content = f.read()
            return {
                "ok": True,
                "project": proj_name,
                "source": os.path.basename(ch_file),
                "chapter": ch_int,
                "text": content,
                "chars": len(content),
                "total_chapters": 1,
                "chapter_count": 1,
                "chapters": [
                    {
                        "no": ch_int,
                        "title": f"第 {ch_int} 章",
                        "chars": len(content),
                        "text": content,
                        "truncated": False,
                    }
                ],
                "truncated": False,
                "truncated_chapters": [],
                "omitted_chapters": 0,
                "notes": [],
            }

    source_file = os.path.join(target_dir, "00-原著全文.txt")
    if not os.path.isfile(source_file):
        source_file = os.path.join(target_dir, "00-原著章节.md")

    if not os.path.isfile(source_file):
        return {
            "ok": True,
            "project": proj_name,
            "source": "",
            "chars": 0,
            "text": "",
            "total_chapters": 0,
            "chapter_count": 0,
            "chapters": [],
            "truncated": False,
            "truncated_chapters": [],
            "omitted_chapters": 0,
            "notes": ["项目里没有可读的原著正文"],
        }

    with open(source_file, "r", encoding="utf-8") as f:
        content = f.read()

    chapters_data: List[Dict[str, Any]] = []
    if novel_index:
        try:
            _name, hits, lines = novel_index.detect_chapters(content)
            built = novel_index.build_chapters(hits, lines)
            for k, b in enumerate(built):
                no = int(b.get("num", k + 1))
                title = str(hits[k].get("title") or "").strip() if k < len(hits) else ""
                body = "\n".join(lines[b["start"] + 1 : b["end"]]).strip("\n")
                chapters_data.append({
                    "no": no,
                    "title": title or f"第 {no} 章",
                    "chars": len(body),
                    "text": body,
                    "truncated": False,
                })
        except Exception:
            pass

    if not chapters_data:
        chapters_data = [{
            "no": ch_int or 1,
            "title": f"第 {ch_int or 1} 章",
            "chars": len(content),
            "text": content,
            "truncated": False,
        }]

    if ch_int is not None:
        hit = next((c for c in chapters_data if c["no"] == ch_int), None)
        # 找不到指定章号时绝不回退整本正文：19MB 的响应会把页面卡死（实测 1.6s / 19.3MB）。
        target_text = hit["text"] if hit else ""
        notes = [] if hit else [
            f"第 {ch_int} 章没有切片文件，原文中也没有这个章号；请核对章号或重新拆章"
        ]
        return {
            "ok": True,
            "project": proj_name,
            "source": os.path.basename(source_file),
            "chapter": ch_int,
            "text": target_text,
            "chars": len(target_text),
            "total_chapters": 1 if hit else 0,
            "chapter_count": 1 if hit else 0,
            "chapters": [hit] if hit else [],
            "truncated": False,
            "truncated_chapters": [],
            "omitted_chapters": 0,
            "notes": notes,
        }

    return {
        "ok": True,
        "project": proj_name,
        "source": os.path.basename(source_file),
        "chars": len(content),
        "text": content,
        "total_chapters": len(chapters_data),
        "chapter_count": len(chapters_data),
        "chapters": chapters_data,
        "truncated": False,
        "truncated_chapters": [],
        "omitted_chapters": 0,
        "notes": [],
    }


def _chapter_index_payload(catalog: Dict[str, Any]) -> Dict[str, Any]:
    """目录 → 章节列表响应：状态在服务端已算好（章为唯一工作单元）。"""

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


def _parse_chapters_sync(payload: Dict[str, Any]) -> Dict[str, Any]:
    """导入/解析的写路径：只在这里落章节切片，然后重建目录。

    幂等：源文件指纹（name/size/mtime_ns）、拆分器版本、每个切片文件大小都对得上时
    直接返回现有目录，不再重读 10MB 原著、不再重写 N 个文件。``force=True`` 才强制重拆。
    """

    target_dir = get_active_project_dir(payload.get("project") or payload.get("drama"))
    source_file = os.path.join(target_dir, "00-原著全文.txt")
    if not os.path.isfile(source_file):
        raise HTTPException(status_code=404, detail="未找到 00-原著全文.txt，请先上传原著")

    force = bool(payload.get("force"))
    chapters_dir = os.path.join(target_dir, "chapters")
    manifest_path = _split_manifest_path(target_dir)
    source_sig = _source_signature(source_file)
    if not force and _split_reusable(chapters_dir, source_sig, _read_split_manifest(manifest_path)):
        catalog, _etag = chapter_catalog.load_catalog(target_dir)
        return _chapter_index_payload(catalog)

    with open(source_file, "r", encoding="utf-8") as f:
        text = f.read()

    chapters_out: List[Dict[str, Any]] = []
    manifest_files: List[Dict[str, Any]] = []
    os.makedirs(chapters_dir, exist_ok=True)

    if novel_index:
        try:
            _pattern, hits, lines = novel_index.detect_chapters(text)
            built = novel_index.build_chapters(hits, lines)
            # 章号必须用「顺序位次」：源文标题号会重复/跳号（本书 1453 个标题里
            # 有 20 个重复号），按标题号落盘会互相覆盖，只剩 1433 个文件，
            # 且 ch-N 与计划第 N 章错位。顺序编号才是编号恒等式的真源。
            for seq, ch in enumerate(built, start=1):
                ch_text = ch["body"]
                ch_name = f"ch-{seq:03d}.txt"
                ch_path = os.path.join(chapters_dir, ch_name)
                with open(ch_path, "w", encoding="utf-8") as cf:
                    cf.write(ch_text)
                manifest_files.append({
                    "num": seq,
                    "file": ch_name,
                    "size": os.path.getsize(ch_path),
                })
                chapters_out.append({
                    "num": seq,
                    "chapter": seq,
                    "title": ch["title"],
                    "chars": ch["chars"],
                    "line_count": ch["end"] - ch["start"],
                    "start_line": ch["start"] + 1,
                })
        except Exception:
            pass

    if not chapters_out:
        ch_name = "ch-001.txt"
        ch_path = os.path.join(chapters_dir, ch_name)
        with open(ch_path, "w", encoding="utf-8") as cf:
            cf.write(text)
        manifest_files.append({
            "num": 1,
            "file": ch_name,
            "size": os.path.getsize(ch_path),
        })
        chapters_out.append({
            "num": 1,
            "chapter": 1,
            "title": "第1章 全文",
            "chars": len(re.sub(r"\s", "", text)),
            "line_count": text.count("\n") + 1,
            "start_line": 1,
        })

    md_content = "# 原著章节索引\n\n| 章节 | 标题 | 字数 |\n| :--- | :--- | :--- |\n"
    for c in chapters_out:
        md_content += f"| {c['num']} | {c['title']} | {c['chars']} |\n"

    with open(os.path.join(target_dir, "00-原著章节.md"), "w", encoding="utf-8") as mf:
        mf.write(md_content)

    _atomic_write_json(manifest_path, {
        "schema_version": 1,
        "splitter_version": CHAPTER_SPLIT_VERSION,
        "built_at": time.time(),
        "source": source_sig,
        "chapters": manifest_files,
    })

    catalog, _etag = chapter_catalog.rebuild_catalog(target_dir)
    return _chapter_index_payload(catalog)


@router.post("/api/novel/parse-chapters")
async def parse_chapters(payload: Dict[str, Any]):
    """显式重建章节目录（导入/换书时调用），不是读路径。"""

    return await run_in_threadpool(_parse_chapters_sync, payload)


@router.get("/api/novel/chapters", response_model=ChapterIndexResponse)
async def get_chapter_index(
    request: Request,
    response: Response,
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    """章节列表读路径：物化目录 + ETag/304，不再每次全量解析原著。"""

    target_dir = get_active_project_dir(project or drama)
    catalog, fingerprint = await run_in_threadpool(chapter_catalog.load_catalog, target_dir)
    etag = '"%s"' % fingerprint
    cache_control = "private, no-cache"
    headers = {"ETag": etag, "Cache-Control": cache_control}
    inm = (request.headers.get("if-none-match") or "").strip()
    if inm and inm == etag:
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return _chapter_index_payload(catalog)


def compute_or_load_chapter_plan(target_dir: str) -> Dict[str, Any]:
    """章节计划读取/兜底（C-API@1）：读 chapter_plan.json；缺失时走
    chapter_plan.build_fallback_plan 按章直出（无 LLM 兜底唯一路径）并原子落盘。
    计划已存在直接返回（幂等：重复请求同计划）。"""

    plan_file = os.path.join(target_dir, "chapter_plan.json")
    if os.path.isfile(plan_file):
        try:
            with open(plan_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data.get("chapters") is not None:
                return data
        except Exception:
            pass

    source_file = os.path.join(target_dir, "00-原著全文.txt")
    text = ""
    if os.path.isfile(source_file):
        with open(source_file, "r", encoding="utf-8") as f:
            text = f.read()

    plan_obj = chapter_plan.build_fallback_plan(text)
    try:
        _atomic_write_json(plan_file, plan_obj)
    except OSError:
        pass
    return plan_obj


_PLAN_SUMMARY_CHAPTER_KEYS = (
    "chapter",
    "chapter_id",
    "title",
    "summary",
    "entering_state",
    "hook",
    "goal",
    "opposition",
    "first_strategy",
    "turn",
    "chars",
)


def _plan_summary(plan: Dict[str, Any]) -> Dict[str, Any]:
    """计划摘要：保留流程需要的元数据，丢掉每章 state_changes 的 evidence 大文本。

    长篇完整计划可达数 MB；摘要约百 KB，进入页面不再全量传输。
    """

    summary = {key: value for key, value in plan.items() if key != "chapters"}
    chapters = []
    for item in plan.get("chapters") or []:
        if not isinstance(item, dict):
            continue
        chapters.append({key: item[key] for key in _PLAN_SUMMARY_CHAPTER_KEYS if key in item})
    summary["chapters"] = chapters
    summary["summary"] = True
    return summary


@router.get("/api/chapter-plan")
async def get_chapter_plan(
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
    summary: bool = Query(False),
):
    target_dir = get_active_project_dir(project or drama)
    _ensure_migrated_safe(target_dir)
    plan_file = os.path.join(target_dir, "chapter_plan.json")
    if os.path.isfile(plan_file):
        try:
            with open(plan_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            payload = _plan_summary(data) if summary else data
            # exists 是前端挂载注水的开关字段（NovelFlowPage 恢复逻辑按它判定盘上有没有计划）
            return {"ok": True, "exists": True, "plan": payload, "chapters": payload.get("chapters", [])}
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"读取章节计划失败: {e}")
    return {"ok": True, "exists": False, "plan": None, "chapters": []}


@router.post("/api/chapter-plan/jobs")
@router.post("/api/novel/plan")
async def generate_chapter_plan_job(req: PlanJobRequest):
    """真实入队章节规划任务（旧实现返回的是永远查不到的 ``plan-job-<ts>`` 假 id）。"""
    from server.core.job_submit import project_key, submit_job

    drama_name = req.project or req.drama or req.dramaPath
    envelope = submit_job(
        job_type="chapter_plan",
        handler="chapter_plan",
        project=drama_name,
        client_request_id=req.client_request_id,
        dedupe_key=f"chapter_plan:{project_key(drama_name)}",
        kind="llm",
        max_attempts=1,
        message="章节规划任务已入队",
        payload={"scope": req.scope or "all"},
    )
    job = dict(envelope.get("job") or {})
    job["job_id"] = envelope["job_id"]
    return {
        **envelope,
        "job": job,
        "chapters": [],
        "message": "章节规划任务已启动",
    }


@router.get("/api/chapter-plan/jobs/{job_id}/events", response_class=EventSourceResponse)
# POST 版本只为旧调用方灰度保留：标记 deprecated（OpenAPI 可见），新调用一律走 GET。
@router.post("/api/chapter-plan/jobs/{job_id}/events", response_class=EventSourceResponse, deprecated=True)
async def stream_chapter_plan_events(
    job_id: str,
    request: Request,
    project: Optional[str] = Query(None),
    # 与 /api/tasks/{job_id}/events 完全对齐：负游标直接 422，不静默归零
    after: int = Query(0, ge=0),
) -> EventSourceResponse:
    """旧路径兼容：语义与 ``/api/tasks/{id}/events`` 完全一致（同一账本、同一游标）。"""
    from server.routers.tasks import stream_task_events

    return await stream_task_events(job_id, request, after)


@router.post("/api/chapter-plan/jobs/{job_id}/cancel")
async def cancel_chapter_plan_job(job_id: str, payload: Optional[Dict[str, Any]] = None):
    from server.core.db import cancel_by_id_or_request_id

    client_request_id = (payload or {}).get("client_request_id") if isinstance(payload, dict) else None
    result = cancel_by_id_or_request_id(client_request_id or job_id, "用户取消章节规划", record_pending=False)
    return {
        "ok": True,
        "job_id": result.get("job_id") or job_id,
        "status": result.get("status") or "unknown",
        "cancelled": bool(result.get("cancelled")),
    }


@router.get("/api/chapter-plan/source")
async def get_chapter_plan_source(
    chapter: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    source_text = ""

    # 1) 物化切片优先（导入/解析时已按章落盘 chapters/ch-NNN.txt）
    cand_files = [
        os.path.join(target_dir, "chapters", f"ch-{chapter:03d}.txt"),
        os.path.join(target_dir, "chapters", f"ch-{chapter}.txt"),
        os.path.join(target_dir, "chapters", f"ch-{chapter:02d}.txt"),
        os.path.join(target_dir, "chapters", f"ch-{chapter:04d}.txt"),
    ]
    ch_file = next((f for f in cand_files if os.path.isfile(f)), None)
    if ch_file:
        with open(ch_file, "r", encoding="utf-8") as f:
            source_text = f.read()

    # 2) 原著全文按章目录取该章 body（编号恒等式：章号 N = 章目录第 N 条）
    all_file = os.path.join(target_dir, "00-原著全文.txt")
    if not source_text and os.path.isfile(all_file):
        try:
            with open(all_file, "r", encoding="utf-8") as f:
                all_text = f.read()
            for row in chapter_plan.chapter_index(all_text):
                try:
                    if int(row.get("num") or 0) == int(chapter):
                        source_text = str(row.get("body") or "")
                        break
                except (TypeError, ValueError):
                    continue
        except Exception:
            source_text = ""

    # 3) 兜底：全文开头切片
    if not source_text and os.path.isfile(all_file):
        with open(all_file, "r", encoding="utf-8") as f:
            source_text = f.read()[:3500]

    return {
        "ok": True,
        "chapter": chapter,
        "text": source_text,
        "chapters": [chapter],
        "missing": [],
        "chars": len(source_text),
    }


@router.get("/api/chapter-plan/export-messages")
async def export_chapter_plan_messages(
    project: Optional[str] = Query(None),
    chapter: int = Query(1),
):
    target_dir = get_active_project_dir(project)

    chapter_text = ""
    source_path = os.path.join(target_dir, "00-原著全文.txt")
    if os.path.isfile(source_path):
        try:
            with open(source_path, "r", encoding="utf-8") as f:
                text = f.read()
            for row in chapter_plan.chapter_index(text):
                try:
                    if int(row.get("num") or 0) == int(chapter):
                        chapter_text = str(row.get("body") or "")
                        break
                except (TypeError, ValueError):
                    continue
            if not chapter_text:
                chapter_text = text[:3000]
        except Exception:
            pass

    # system 提示词直接从 prompt_rules 真源渲染（章节要素提取规则段，C-SKILL@1），
    # 不取 registry 手抄口径；user 侧仍由 registry 模板渲染（模板收敛为单章要素
    # 提取由 prompt_registry 条目 planner_plan 负责）。
    sys_p = prompt_rules.chapter_plan_system_prompt()

    from server.core.prompt_registry import prompt_registry
    _, user_p = prompt_registry.render_prompt(
        "planner_plan",
        {
            "chapter_num": chapter,
            "chapter_text": chapter_text or "【单章原文切片...】",
        },
        project_dir=target_dir,
    )

    batch_entry = {
        "batch_index": 1,
        "batch_total": 1,
        "first_chapter": chapter,
        "prior_chapters": 0,
        "chapters": [chapter],
        "messages": [
            {"role": "system", "content": sys_p},
            {"role": "user", "content": user_p},
        ],
        "chars": {
            "system": len(sys_p),
            "user": len(user_p),
            "total": len(sys_p) + len(user_p),
        },
    }
    return {
        "ok": True,
        "batch_total": 1,
        "prior_chapters": 0,
        "note": "ok",
        "batches": [batch_entry],
    }


@router.post("/api/chapter-plan/save")
async def save_chapter_plan(req: SavePlanRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    plan_file = os.path.join(target_dir, "chapter_plan.json")
    to_save = req.plan or {}
    if req.raw:
        try:
            to_save = json.loads(req.raw)
        except Exception:
            pass

    # 导入前必须过 chapter_plan 的公开校验（C-CHAPTER-PLAN@1 validate_plan）；
    # 任何校验失败都 400 返回明确错误且不落盘。
    if not isinstance(to_save, dict):
        raise HTTPException(status_code=400, detail="章节计划必须是 JSON 对象")

    source_file = os.path.join(target_dir, "00-原著全文.txt")
    text = ""
    if os.path.isfile(source_file):
        try:
            with open(source_file, "r", encoding="utf-8") as f:
                text = f.read()
        except Exception:
            pass

    validation = chapter_plan.validate_plan(to_save, text)
    errors = [str(item) for item in (validation.get("errors") or [])]
    if errors:
        raise HTTPException(
            status_code=400,
            detail="章节计划未通过校验，未落盘：" + "；".join(errors),
        )

    to_save.setdefault("schema_version", chapter_plan.SCHEMA_VERSION)
    _atomic_write_json(plan_file, to_save)
    return {
        "ok": True,
        "message": "章节计划保存成功",
        "chapter_count": len(to_save.get("chapters") or []),
        "status": to_save.get("status"),
    }
