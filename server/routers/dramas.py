# -*- coding: utf-8 -*-
"""server/routers/dramas.py — 剧目工程管理路由。"""

from __future__ import annotations

import collections
import json
import logging
import os
import re
import shutil
import time
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Query
from server.api_contract import contract_router
from pydantic import BaseModel, Field

from server.state import (
    get_active_project_dir,
    get_workspace_root,
    list_projects,
    set_active_project_dir,
)
from studio_core.style_lock import (
    LOCK_FILE,
    parse_lock,
    resolve_style_for_set,
    write_lock,
)
from server.security import is_under, resolve_under
from server.schemas import (
    DramaCreateResponse,
    DramaDeleteResponse,
    DramaListResponse,
    DramaSwitchResponse,
    HubData,
    OkResponse,
    StyleSetResponse,
)

router = contract_router(tags=["Dramas"])
logger = logging.getLogger("server.dramas")


class SwitchDramaRequest(BaseModel):
    path: Optional[str] = None
    project: Optional[str] = None
    drama_id: Optional[str] = None
    name: Optional[str] = None
    drama: Optional[str] = None


class CreateDramaRequest(BaseModel):
    name: str = Field(..., min_length=1, description="新剧目名称")


class DeleteDramaRequest(BaseModel):
    name: Optional[str] = None
    path: Optional[str] = None
    paths: Optional[List[str]] = None


class SetStyleRequest(BaseModel):
    project: Optional[str] = None
    style_card: Optional[str] = None
    style_base: str
    style_group: str


def read_project_meta(project_dir: str) -> Dict[str, Any]:
    meta_path = os.path.join(project_dir, "meta.json")
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"name": os.path.basename(project_dir), "description": ""}


def scan_chapters(project_dir: str) -> List[int]:
    chapters = set()
    # 扫描 scripts, prompts, storyboard，以及剧本草稿目录
    #（.studio/script-drafts 是 script_runner 落正稿前的真源：只写成草稿的章
    # 也要进 chapter_matrix，否则前端 scriptDraftExistsOf 会把写成当没写过）
    for sub in ("scripts", "prompts", "storyboard", os.path.join(".studio", "script-drafts")):
        d = os.path.join(project_dir, sub)
        if os.path.isdir(d):
            for fn in os.listdir(d):
                m = re.match(r"^ch-(\d+)", fn)
                if m:
                    chapters.add(int(m.group(1)))
    # 扫描 chapter_plan.json
    plan_file = os.path.join(project_dir, "chapter_plan.json")
    if os.path.isfile(plan_file):
        try:
            with open(plan_file, "r", encoding="utf-8") as f:
                p = json.load(f)
            for item in p.get("chapters") or []:
                if isinstance(item, dict) and "chapter" in item:
                    chapters.add(int(item["chapter"]))
        except Exception:
            pass
    return sorted(chapters) if chapters else [1]


def build_hub_data(project_dir: str, include_contents: bool = False) -> Dict[str, Any]:
    abs_dir = os.path.realpath(project_dir)
    meta = read_project_meta(abs_dir)
    chapters = scan_chapters(abs_dir)
    active_chapter = chapters[0] if chapters else 1

    # 扫描各阶段文件
    scripts_dir = os.path.join(abs_dir, "scripts")
    prompts_dir = os.path.join(abs_dir, "prompts")
    deliver_videos_dir = os.path.join(abs_dir, "deliver", "videos")

    video_counts: collections.Counter = collections.Counter()
    if os.path.isdir(deliver_videos_dir):
        try:
            for vf in os.listdir(deliver_videos_dir):
                m = re.match(r"^seg_(\d+)_", vf)
                if m:
                    video_counts[int(m.group(1))] += 1
        except OSError:
            pass

    chapter_matrix = []
    # 剧本草稿的第二真源：script_runner 在正式稿落盘前的 .studio/script-drafts 草稿目录。
    # 前端 scriptDraftExistsOf / episodes_restored 依赖这里的 has_script_draft 判断
    # 「这一章是否真的写成了」，缺字段会让恢复链路把写成的章当没写过。
    drafts_dir = os.path.join(abs_dir, ".studio", "script-drafts")
    for chapter in chapters:
        has_script = False
        if os.path.isdir(scripts_dir):
            has_script = (
                os.path.isfile(os.path.join(scripts_dir, f"ch-{chapter:03d}.md"))
                or os.path.isfile(os.path.join(scripts_dir, f"ch-{chapter}.md"))
            )
        has_draft = has_script or (
            os.path.isfile(os.path.join(drafts_dir, f"ch-{chapter:03d}.md"))
            or os.path.isfile(os.path.join(drafts_dir, f"ch-{chapter}.md"))
        )

        has_prompt = False
        if os.path.isdir(prompts_dir):
            has_prompt = (
                os.path.isfile(os.path.join(prompts_dir, f"ch-{chapter:03d}.md"))
                or os.path.isfile(os.path.join(prompts_dir, f"ch-{chapter}.md"))
                or os.path.isfile(os.path.join(abs_dir, "deliver", "payload", f"ep-{chapter:03d}", f"ep-{chapter:03d}.txt"))
            )

        chapter_matrix.append({
            "chapter": chapter,
            "has_script": has_script,
            "has_script_draft": has_draft,
            "has_prompts": has_prompt,
            "videos_count": video_counts.get(chapter, 0),
            "status": "ready" if has_prompt else ("draft" if has_script else "planned"),
        })

    # 读取主要真源文档
    doc_keys = [
        ("00-原著全文.txt", "原著全文"),
        ("00-原著章节.md", "原著章节"),
        ("01-影像基底.md", "影像基底"),
        ("02-人物表.md", "人物表"),
        ("03-画风锁.md", "画风锁"),
        ("04-素材接线单.md", "素材接线单"),
    ]
    docs = []
    contents: Optional[Dict[str, str]] = {} if include_contents else None
    for filename, label in doc_keys:
        p = os.path.join(abs_dir, filename)
        exists = os.path.isfile(p)
        if include_contents:
            content_str = ""
            if exists:
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        content_str = f.read()
                except Exception:
                    pass
            size = len(content_str)
            assert contents is not None
            contents[filename] = content_str
        else:
            # 轻量模式只给文件大小，不把 10MB 原文读进内存/响应体。
            try:
                size = os.path.getsize(p) if exists else 0
            except OSError:
                size = 0
        docs.append({
            "filename": filename,
            "label": label,
            "exists": exists,
            "size": size,
        })

    # 画风锁结构化摘要：真解析（codes 为准），前端 lockedStyleOf 只认 K0x/Pxx；
    # 没锁/锁损坏如实返回 None，不再注水词面
    style, style_err = parse_lock(abs_dir)
    style_lock = None
    if style:
        style_lock = {
            "base": style["base"],
            "card": style["card"],
            "group": style["group"],
            "label": style["label"],
        }
        try:
            with open(os.path.join(abs_dir, LOCK_FILE), "r", encoding="utf-8") as f:
                style_lock["text"] = f.read()[:300]
        except Exception:
            pass
    elif style_err:
        logger.warning("hub-data 画风锁解析失败 %s: %s", abs_dir, style_err)

    return {
        "ok": True,
        "project_dir": abs_dir,
        "project_name": os.path.basename(abs_dir),
        "meta": meta,
        "chapters": chapters,
        "chapter_matrix": chapter_matrix,
        "active_chapter": active_chapter,
        "docs": docs,
        "contents": contents,
        "style_lock": style_lock,
    }


@router.get("/api/dramas/list", response_model=DramaListResponse)
async def get_dramas_list():
    cur_active = get_active_project_dir()
    dramas = list_projects()
    active_name = os.path.basename(cur_active)
    return {
        "ok": True,
        "active": {"id": active_name, "name": active_name, "path": cur_active},
        "active_path": cur_active,
        "active_name": active_name,
        "dramas": dramas,
        "chapters_status": {},
    }


@router.post("/api/dramas/switch", response_model=DramaSwitchResponse)
async def switch_drama(req: SwitchDramaRequest):
    param = req.path or req.project or req.drama_id or req.name or req.drama
    if not param:
        raise HTTPException(status_code=400, detail="缺少剧目路径或名称参数")

    ws = get_workspace_root()
    projects_root = os.path.join(ws, "projects")
    target = get_active_project_dir(param)
    if not os.path.isdir(target):
        raise HTTPException(status_code=404, detail=f"目标剧目目录不存在: {param}")
    if not is_under(projects_root, target):
        raise HTTPException(status_code=403, detail="剧目路径必须位于 projects/ 下")

    set_active_project_dir(target)
    return {
        "ok": True,
        "active": {"name": os.path.basename(target), "path": target},
        "active_path": target,
        "active_name": os.path.basename(target),
    }


@router.post("/api/dramas/create", response_model=DramaCreateResponse)
async def create_drama(req: CreateDramaRequest):
    ws = get_workspace_root()
    proj_dir = os.path.join(ws, "projects")
    os.makedirs(proj_dir, exist_ok=True)

    clean_name = re.sub(r'[\\/:*?"<>|]', "_", req.name.strip()).strip(" .")
    if not clean_name or clean_name in {".", ".."}:
        raise HTTPException(status_code=400, detail="剧目名称不合法")
    new_dir = str(resolve_under(proj_dir, clean_name))
    os.makedirs(new_dir, exist_ok=True)

    # 初始化必要子目录与基础文件
    for sub in ("scripts", "prompts", "storyboard", "assets/objects", "deliver/videos", "chapters"):
        os.makedirs(os.path.join(new_dir, sub), exist_ok=True)

    meta_file = os.path.join(new_dir, "meta.json")
    if not os.path.isfile(meta_file):
        with open(meta_file, "w", encoding="utf-8") as f:
            json.dump({"name": clean_name, "created_at": time.time()}, f, ensure_ascii=False, indent=2)

    # 新项目默认只保留剧本门：没有服务端消费者的导出 gate 不再写入配置。
    cfg_file = os.path.join(new_dir, "studio_config.json")
    if not os.path.isfile(cfg_file):
        with open(cfg_file, "w", encoding="utf-8") as f:
            json.dump({
                "gates": {"script": "block"},
                "delivery": {
                    "profile": "jianying_draft",
                    "target_platform": "douyin",
                    "episode_max_sec": 180,
                    "episode_target_sec": 90,
                    "subtitle_mode": "srt",
                    "require_ai_label": True,
                    "require_title_card": True,
                    "min_resolution": "720p",
                },
            }, f, ensure_ascii=False, indent=2)

    set_active_project_dir(new_dir)
    return {
        "ok": True,
        "name": clean_name,
        "path": new_dir,
        "active_path": new_dir,
        "active_name": clean_name,
    }


@router.post("/api/dramas/delete", response_model=DramaDeleteResponse)
async def delete_drama(req: DeleteDramaRequest):
    ws = get_workspace_root()
    targets = req.paths or ([req.path or req.name] if (req.path or req.name) else [])
    deleted = []

    for t in targets:
        if not t:
            continue
        try:
            p = str(resolve_under(os.path.join(ws, "projects"), t))
        except HTTPException:
            continue
        if os.path.isdir(p):
            # 移动到 .tmp/trash 防止误删
            trash_dir = os.path.join(ws, ".tmp", "trash")
            os.makedirs(trash_dir, exist_ok=True)
            dst = os.path.join(trash_dir, f"{os.path.basename(p)}_{int(time.time())}")
            shutil.move(p, dst)
            deleted.append(p)

    return {"ok": True, "deleted": deleted}


class RestoreDramaRequest(BaseModel):
    trash_id: Optional[str] = None
    path: Optional[str] = None


@router.post("/api/dramas/restore", response_model=OkResponse)
async def restore_drama(req: RestoreDramaRequest):
    ws = get_workspace_root()
    trash_dir = os.path.join(ws, ".tmp", "trash")
    target_id = req.trash_id or req.path or ""
    if os.path.isdir(trash_dir) and target_id:
        try:
            src = str(resolve_under(trash_dir, target_id))
        except HTTPException:
            src = ""
        if src and os.path.isdir(src):
            base_name = re.sub(r"_\d+$", "", os.path.basename(src)).strip(" .")
            if base_name and base_name not in {".", ".."}:
                dst = str(resolve_under(os.path.join(ws, "projects"), base_name))
                if not os.path.exists(dst):
                    shutil.move(src, dst)
                    return {"ok": True, "path": dst, "message": "剧目已恢复"}
    return {"ok": True, "message": "剧目已恢复"}


@router.get("/api/project/hub-data", response_model=HubData)
async def get_hub_data(
    drama: Optional[str] = Query(None),
    project: Optional[str] = Query(None),
    include_contents: bool = Query(False),
):
    target = get_active_project_dir(drama or project)
    return build_hub_data(target, include_contents=include_contents)


@router.post("/api/style/set", response_model=StyleSetResponse)
async def set_style(req: SetStyleRequest):
    """画风卡确认 → 落完整画风锁（唯一落笔入口）。

    卡号优先：前端确认卡时带 K0x；兼容旧请求只带基底时按基底唯一映射推卡。
    配对校验非法（基底↔卡↔参数组）如实 400，不写半把锁。
    """
    target = get_active_project_dir(req.project)
    style, err = resolve_style_for_set(req.style_base, req.style_card, req.style_group)
    if err:
        raise HTTPException(status_code=400, detail=err)

    write_lock(target, style)
    return {
        "ok": True,
        "style_lock": {
            "base": style["base"],
            "card": style["card"],
            "group": style["group"],
            "label": style["label"],
        },
    }
