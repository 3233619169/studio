# -*- coding: utf-8 -*-
"""server/routers/novel.py — 原著上传、章节解析、分集规划与流式任务路由。"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from typing import Any, AsyncGenerator, Dict, List, Optional
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from server.api_contract import contract_router
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(_ROOT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "scripts"))

try:
    import novel_index
    import episode_plan
except ImportError:
    novel_index = None
    episode_plan = None

from server.state import get_active_project_dir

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
    target_seconds: int = 120
    plan_mode: str = "faithful"
    scope: Optional[str] = "all"
    episode_count: Optional[int] = None
    confirm_capacity_override: Optional[bool] = None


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
        target_text = hit["text"] if hit else content
        return {
            "ok": True,
            "project": proj_name,
            "source": os.path.basename(source_file),
            "chapter": ch_int,
            "text": target_text,
            "chars": len(target_text),
            "total_chapters": 1,
            "chapter_count": 1,
            "chapters": [hit or {
                "no": ch_int,
                "title": f"第 {ch_int} 章",
                "chars": len(target_text),
                "text": target_text,
                "truncated": False,
            }],
            "truncated": False,
            "truncated_chapters": [],
            "omitted_chapters": 0,
            "notes": [],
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


@router.post("/api/novel/parse-chapters")
async def parse_chapters(payload: Dict[str, Any]):
    target_dir = get_active_project_dir(payload.get("project") or payload.get("drama"))
    source_file = os.path.join(target_dir, "00-原著全文.txt")
    if not os.path.isfile(source_file):
        raise HTTPException(status_code=404, detail="未找到 00-原著全文.txt，请先上传原著")

    with open(source_file, "r", encoding="utf-8") as f:
        text = f.read()

    chapters_out: List[Dict[str, Any]] = []
    chapters_dir = os.path.join(target_dir, "chapters")
    os.makedirs(chapters_dir, exist_ok=True)

    if novel_index:
        try:
            _pattern, hits, lines = novel_index.detect_chapters(text)
            built = novel_index.build_chapters(hits, lines)
            for ch in built:
                ch_num = int(ch["num"])
                ch_text = ch["body"]
                ch_path = os.path.join(chapters_dir, f"ch-{ch_num:03d}.txt")
                with open(ch_path, "w", encoding="utf-8") as cf:
                    cf.write(ch_text)
                chapters_out.append({
                    "num": ch_num,
                    "chapter": ch_num,
                    "title": ch["title"],
                    "chars": ch["chars"],
                    "line_count": ch["end"] - ch["start"],
                    "start_line": ch["start"] + 1,
                })
        except Exception:
            pass

    if not chapters_out:
        ch_path = os.path.join(chapters_dir, "ch-001.txt")
        with open(ch_path, "w", encoding="utf-8") as cf:
            cf.write(text)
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

    return {
        "ok": True,
        "count": len(chapters_out),
        "chapters_count": len(chapters_out),
        "total_chars": sum(c["chars"] for c in chapters_out),
        "recommended_chapter": chapters_out[0]["num"],
        "chapters": chapters_out,
    }


def compute_or_load_plan(target_dir: str, target_seconds: int = 120) -> Dict[str, Any]:
    plan_file = os.path.join(target_dir, "episode_plan.json")
    if os.path.isfile(plan_file):
        try:
            with open(plan_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass

    source_file = os.path.join(target_dir, "00-原著全文.txt")
    text = ""
    if os.path.isfile(source_file):
        with open(source_file, "r", encoding="utf-8") as f:
            text = f.read()

    if episode_plan and text:
        try:
            plan_obj = episode_plan.build_chapter_direct_plan(text, target_seconds)
            if plan_obj and plan_obj.get("episodes"):
                with open(plan_file, "w", encoding="utf-8") as pf:
                    json.dump(plan_obj, pf, ensure_ascii=False, indent=2)
                return plan_obj
        except Exception:
            pass

    fallback_plan = {
        "schema_version": "3.0",
        "target_seconds": target_seconds,
        "episodes": [
            {
                "ep": 1,
                "title": "第 1 集",
                "target_seconds": target_seconds,
                "chars": len(text),
                "summary": "原著开篇",
                "hook": "悬念铺垫",
            }
        ],
    }
    with open(plan_file, "w", encoding="utf-8") as pf:
        json.dump(fallback_plan, pf, ensure_ascii=False, indent=2)
    return fallback_plan


@router.get("/api/episode-plan")
async def get_episode_plan(
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    plan_file = os.path.join(target_dir, "episode_plan.json")
    if os.path.isfile(plan_file):
        try:
            with open(plan_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            # exists 是前端挂载注水的开关字段（NovelFlowPage 恢复逻辑按它判定盘上有没有计划）
            return {"ok": True, "exists": True, "plan": data, "episodes": data.get("episodes", [])}
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"读取分集计划失败: {e}")
    return {"ok": True, "exists": False, "plan": None, "episodes": []}


@router.post("/api/episode-plan/jobs")
@router.post("/api/novel/plan")
async def generate_episode_plan_job(req: PlanJobRequest):
    drama_name = req.project or req.drama or req.dramaPath
    target_dir = get_active_project_dir(drama_name)
    job_id = f"plan-job-{int(time.time()*1000)}"

    plan_obj = compute_or_load_plan(target_dir, req.target_seconds)
    return {
        "ok": True,
        "job": {
            "job_id": job_id,
            "status": "running",
            "progress": 0,
        },
        "plan": plan_obj,
        "episodes": plan_obj.get("episodes", []),
        "message": "分集规划任务已启动",
    }


@router.get("/api/episode-plan/jobs/{job_id}/events")
@router.post("/api/episode-plan/jobs/{job_id}/events")
async def stream_episode_plan_events(
    job_id: str,
    project: Optional[str] = Query(None),
    after: int = Query(0),
):
    target_dir = get_active_project_dir(project)

    async def sse_generator() -> AsyncGenerator[str, None]:
        yield f"event: job_queued\ndata: {json.dumps({'job_id': job_id}, ensure_ascii=False)}\n\n"
        yield f"event: progress\ndata: {json.dumps({'stage': 'source_indexing', 'message': '正在分析原著章节与断点...'}, ensure_ascii=False)}\n\n"

        plan_obj = compute_or_load_plan(target_dir)

        yield f"event: plan_saved\ndata: {json.dumps({'plan': plan_obj}, ensure_ascii=False)}\n\n"
        yield f"event: job_completed\ndata: {json.dumps({'job_id': job_id, 'plan': plan_obj}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/api/episode-plan/jobs/{job_id}/cancel")
async def cancel_episode_plan_job(job_id: str, payload: Optional[Dict[str, Any]] = None):
    return {"ok": True, "job_id": job_id, "status": "cancelled"}


@router.get("/api/episode-plan/source")
async def get_episode_plan_source(
    ep: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    plan_file = os.path.join(target_dir, "episode_plan.json")
    all_file = os.path.join(target_dir, "00-原著全文.txt")
    source_text = ""
    ch_nums = [ep]

    if os.path.isfile(plan_file) and os.path.isfile(all_file) and episode_plan:
        try:
            with open(plan_file, "r", encoding="utf-8") as f:
                plan = json.load(f)
            ep_item = episode_plan.episode_for(plan, ep)
            if ep_item:
                with open(all_file, "r", encoding="utf-8") as f:
                    all_text = f.read()
                ep_text, extracted_chs = episode_plan.extract_episode_text(all_text, ep_item)
                if ep_text:
                    source_text = ep_text
                    if extracted_chs:
                        ch_nums = extracted_chs
        except Exception:
            pass

    if not source_text:
        cand_files = [
            os.path.join(target_dir, "chapters", f"ch-{ep:03d}.txt"),
            os.path.join(target_dir, "chapters", f"ch-{ep}.txt"),
            os.path.join(target_dir, "chapters", f"ch-{ep:02d}.txt"),
            os.path.join(target_dir, "chapters", f"ch-{ep:04d}.txt"),
        ]
        ch_file = next((f for f in cand_files if os.path.isfile(f)), None)
        if ch_file:
            with open(ch_file, "r", encoding="utf-8") as f:
                source_text = f.read()
        elif os.path.isfile(all_file):
            with open(all_file, "r", encoding="utf-8") as f:
                source_text = f.read()[:3500]

    return {
        "ok": True,
        "ep": ep,
        "text": source_text,
        "chapters": ch_nums,
        "missing": [],
        "chars": len(source_text),
    }


@router.get("/api/episode-plan/export-messages")
async def export_episode_plan_messages(
    project: Optional[str] = Query(None),
    batch: Optional[int] = Query(None),
    target_seconds: Optional[int] = Query(120),
):
    target_dir = get_active_project_dir(project)
    source_path = os.path.join(target_dir, "00-原著全文.txt")
    text = ""
    if os.path.isfile(source_path):
        try:
            with open(source_path, "r", encoding="utf-8") as f:
                text = f.read()
        except Exception:
            pass

    from server.core.prompt_registry import prompt_registry
    sys_p, user_p = prompt_registry.render_prompt(
        "episode_plan",
        {
            "source_text": text[:3000] if text else "【原著内容切片...】",
            "target_seconds": target_seconds or 120,
        },
        project_dir=target_dir,
    )

    batch_entry = {
        "batch_index": 1,
        "batch_total": 1,
        "first_ep": 1,
        "prior_episodes": 0,
        "prior_exit": "",
        "chapters": [1],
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
        "prior_episodes": 0,
        "prior_exit": "",
        "target_seconds": target_seconds or 120,
        "note": "ok",
        "batches": [batch_entry],
    }


@router.post("/api/episode-plan/save")
async def save_episode_plan(req: SavePlanRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    plan_file = os.path.join(target_dir, "episode_plan.json")
    to_save = req.plan or {}
    if req.raw:
        try:
            to_save = json.loads(req.raw)
        except Exception:
            pass
    with open(plan_file, "w", encoding="utf-8") as f:
        json.dump(to_save, f, ensure_ascii=False, indent=2)
    return {"ok": True, "message": "分集计划保存成功"}
