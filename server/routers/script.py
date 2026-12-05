# -*- coding: utf-8 -*-
"""server/routers/script.py — 剧本工作台、分章编导与流式生成路由。"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from typing import Any, AsyncGenerator, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Query, Request
from server.api_contract import contract_router
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from studio_core import (
    action_repeat,  # 动作拍重复/语料单一判据（C-ACTION-REPORT@1）
    script_source_map,  # 剧本场景 ↔ 原文段落映射（确定性、零模型调用）
)

from server.core.prompt_registry import prompt_registry
from server.core.script_state import run_gate as run_script_gate, status as script_status
from studio_core import fsio
from studio_core.style_lock import EMPTY_LOCK_TEXT, LOCK_FILE
from server.core.job_submit import project_key, submit_job
from server.core.task_manager import task_manager
from server.schemas import (
    JobSubmitResponse,
    ScriptGateRequest,
    ScriptGateResult,
    ScriptSaveResponse,
    ScriptSourceMapResponse,
    ScriptStatusResponse,
)
from server.state import get_active_project_dir
from server.services import script_service

router = contract_router(tags=["Script"])
logger = logging.getLogger("studio.script")

# 剧本生成/精修单次 SSE 总时长兜底（C-TOTAL-BUDGET@1）：含思考、校验重试、提档轮在内的
# 整次流式总耗时超过该秒数即停止模型迭代，走既有显式失败路径（不落盘、SSE error、
# 终态 failed）；环境变量 STUDIO_SCRIPT_TOTAL_TIMEOUT 可覆盖
SCRIPT_STREAM_TOTAL_TIMEOUT: float = script_service.SCRIPT_STREAM_TOTAL_TIMEOUT


class SaveScriptRequest(BaseModel):
    project: Optional[str] = None
    drama: Optional[str] = None
    ep: int = Field(default=1, description="章号")
    chapter: Optional[int] = Field(default=None, description="章号别名，优先于默认 ep=1")
    content: Optional[str] = Field(default=None, description="剧本正文 Markdown")
    raw: Optional[str] = Field(default=None, description="导入剧本正文")
    gate: bool = Field(default=True, description="保存后是否同步跑剧本门；大项目可关掉")


class InitializeDramaRequest(BaseModel):
    project: Optional[str] = None
    drama: Optional[str] = None
    novel_text: Optional[str] = None
    ep: Optional[int] = 1
    client_request_id: Optional[str] = None


class RepeatCheckRequest(BaseModel):
    drama: Optional[str] = None
    analysis: Dict[str, Any] = Field(
        default_factory=dict,
        description="script_draft 的 analysis JSON（scenes[].beats[]）",
    )


def _backup_script_before_write(project_dir: str, chapter: int) -> None:
    return script_service.backup_script_before_write(project_dir, chapter)


def _chapter_target_seconds(project_dir: str, chapter: int, source_chars: int = 0) -> float:
    return script_service.chapter_target_seconds(project_dir, chapter, source_chars)


def _script_output_mode(cfg: Any) -> str:
    return script_service.script_output_mode(cfg)


def _record_chapter_ledger(project_dir: str, chapter: int) -> None:
    return script_service.record_chapter_ledger(project_dir, chapter)


def _story_prompt_context(project_dir: str, chapter: int) -> str:
    return script_service.story_prompt_context(project_dir, chapter)


@router.get("/api/script/chapters")
async def get_script_chapters(
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    try:
        from server.core.plan_migration import ensure_migrated

        ensure_migrated(target_dir)
    except Exception as exc:
        logger.warning("旧数据迁移失败（不阻断剧本列表读取）: %s", exc)

    scripts_dir = os.path.join(target_dir, "scripts")
    chapters: List[Dict[str, Any]] = []

    if os.path.isdir(scripts_dir):
        for fn in sorted(os.listdir(scripts_dir)):
            m = re.match(r"^ch-(\d+)\.md$", fn)
            if not m:
                continue
            chapter_num = int(m.group(1))
            full_p = os.path.join(scripts_dir, fn)
            try:
                with open(full_p, "r", encoding="utf-8") as f:
                    content = f.read()
            except Exception:
                content = ""

            shot_count = len(re.findall(r"【镜\s*\d+】", content))
            chapters.append({
                "chapter": chapter_num,
                "title": f"第 {chapter_num} 章",
                "text": content,
                "chars": len(content),
                "shots": shot_count or 1,
            })

    return {"ok": True, "chapters": chapters}


def find_script_path(project_dir: str, chapter: int) -> Optional[str]:
    return script_service.find_script_path(project_dir, chapter)


@router.get("/api/script/get")
async def get_script_content(
    ep: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    path = find_script_path(target_dir, ep)

    if not path or not os.path.isfile(path):
        return {
            "ok": True,
            "ep": ep,
            "text": "",
            "script_content": "",
            "has_script": False,
            "chars": 0,
            "shots": 0,
            "exists": False,
        }

    with open(path, "r", encoding="utf-8") as f:
        text = f.read()

    shot_count = len(re.findall(r"【镜\s*\d+】", text))
    dialogues_count = len(re.findall(r"(?m)^[\u4e00-\u9fa5A-Za-z0-9_（）\(\)]+[:：]", text))

    return {
        "ok": True,
        "ep": ep,
        "text": text,
        "script_content": text,
        "has_script": bool(text.strip()),
        "chars": len(text),
        "shots": shot_count,
        "dialogues": dialogues_count,
        "path": os.path.relpath(path, target_dir).replace("\\", "/"),
        "exists": True,
    }


def _read_chapter_source(project_dir: str, chapter: int) -> str:
    """章节正文：候选序与 novel.get_novel_source 保持一致——映射的段落序号
    必须对着对照栏渲染的同一份正文（GET /api/novel/source 也是这一候选序）。"""
    for name in (f"ch-{chapter:03d}.txt", f"ch-{chapter}.txt",
                 f"ch-{chapter:02d}.txt", f"ch-{chapter:04d}.txt"):
        path = os.path.join(project_dir, "chapters", name)
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
    return ""


def _load_fidelity_manifest(project_dir: str, chapter: int) -> Optional[Dict[str, Any]]:
    """保真清单（fidelity/ch-NNN.json，编号口径与 check_fidelity/gate_engine 一致）。"""
    for name in (f"ch-{chapter:03d}.json", f"ch-{chapter}.json"):
        path = os.path.join(project_dir, "fidelity", name)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except Exception as exc:
            logger.warning("fidelity 清单读取失败（映射降级为台词逐字锚点）: %s", exc)
            return None
    return None


@router.get("/api/script/source-map", response_model=ScriptSourceMapResponse)
async def get_script_source_map(
    ep: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    """剧本场景 ↔ 原文段落映射：只读、确定性、零模型调用。

    锚点 = 保真清单里逐字核验过的 source_quote + 台词行逐字回原文命中；
    转述/改写的场景如实 mapped=false（判据在 studio_core.script_source_map）。
    """
    target_dir = get_active_project_dir(project or drama)
    source_text = _read_chapter_source(target_dir, ep)
    script_path = find_script_path(target_dir, ep)
    script_text = ""
    if script_path and os.path.isfile(script_path):
        with open(script_path, "r", encoding="utf-8") as f:
            script_text = f.read()
    manifest = _load_fidelity_manifest(target_dir, ep)

    result = script_source_map.build_source_map(source_text, script_text, manifest)
    if not source_text.strip():
        message = "章节正文不存在，无法建立段落映射"
    elif not script_text.strip():
        message = "剧本正稿不存在，无法建立场景映射"
    else:
        message = ""
    return ScriptSourceMapResponse(
        ok=True,
        ep=ep,
        chapter=ep,
        has_source=bool(source_text.strip()),
        has_script=bool(script_text.strip()),
        message=message,
        **result,
    )


@router.post("/api/script/draft/save", response_model=ScriptSaveResponse)
@router.post("/api/script/draft/import", response_model=ScriptSaveResponse)
async def save_script_draft(req: SaveScriptRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    text_to_save = req.content if req.content is not None else (req.raw or "")
    resolved_ep = int(req.chapter) if req.chapter is not None else int(req.ep)
    try:
        return script_service.save_draft(target_dir, resolved_ep, text_to_save, gate=req.gate)
    except OSError as exc:
        logger.error("剧本保存失败 ep=%s: %s", resolved_ep, exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"剧本保存失败，已回滚：{exc}") from exc


@router.post("/api/script/draft/gate", response_model=ScriptGateResult)
async def gate_script_draft(req: ScriptGateRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    record = run_script_gate(target_dir, req.ep, use_cache=req.use_cache)
    return {
        "ok": True,
        "status": record["status"],
        "counts": record["counts"],
        "issues": record["issues"],
        "source_hash": record["source_hash"],
        "gate_at": record["gate_at"],
        "stale": False,
        "enforcement": record.get("enforcement", {}),
    }


@router.get("/api/script/draft/status", response_model=ScriptStatusResponse)
async def get_script_draft_status(
    ep: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    state = script_status(target_dir, ep)
    record = state.get("counts") or {}
    return {
        "ok": True,
        "status": state["status"],
        "counts": record,
        "issues": [],
        "source_hash": state["source_hash"],
        "gate_at": state["gate_at"],
        "stale": state["stale"],
        "previous_status": state["previous_status"],
        "enforcement": state["enforcement"],
    }


@router.get("/api/script/draft/export-messages")
async def export_script_draft_messages(
    ep: int = Query(1),
    chapter: Optional[int] = Query(None),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    resolved_ep = int(chapter) if chapter is not None else int(ep)
    source_text = script_service.load_source_slice(target_dir, resolved_ep)
    target_seconds = script_service.chapter_target_seconds(target_dir, resolved_ep, len(source_text))
    story_ctx = script_service.story_prompt_context(target_dir, resolved_ep)

    try:
        res = prompt_registry.render_prompt_ex(
            "script_draft",
            {
                "ep": resolved_ep,
                "source_text": source_text,
                "target_seconds": int(target_seconds),
                "story_context": story_ctx,
            },
            project_dir=target_dir,
            target="script_draft",
            signals=[],
        )
        sys_p, user_p = res["system"], res["user"]
    except Exception:
        sys_p = "你是一位短剧总编剧，将小说改写为竖屏分镜剧本。"
        user_p = f"请改写第 {resolved_ep} 章。\n原文：\n{source_text}"
    return {
        "ok": True,
        "stage": "script_draft",
        "ep": resolved_ep,
        "messages": [
            {"role": "system", "content": sys_p},
            {"role": "user", "content": user_p},
        ],
        "chars": {
            "system": len(sys_p),
            "user": len(user_p),
            "total": len(sys_p) + len(user_p),
        },
        "source_chars": len(source_text),
        "source_included_chars": len(source_text),
        "source_truncated": False,
        "style_locked": True,
        "note": "ok",
    }


@router.get("/api/script/refine-log")
async def get_script_refine_log(
    ep: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    log_file = os.path.join(target_dir, ".studio", "refine-log.json")
    if os.path.isfile(log_file):
        try:
            with open(log_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return {"ok": True, "ep": ep, "refinements": data.get(str(ep), []), "stale": False}
        except Exception:
            pass
    return {"ok": True, "ep": ep, "refinements": [], "stale": False}


@router.post("/api/drama/initialize/jobs", response_model=JobSubmitResponse)
async def submit_drama_initialize_jobs(req: InitializeDramaRequest):
    """投递「第 ep 章剧本生成」任务：立即返回 job_id + SSE 端点。

    同一剧目同一章并发提交只会有一次真实付费调用（active_dedupe_key 去重），
    页面刷新 / 换标签页只会重新订阅同一条任务。
    """
    project = req.project or req.drama
    ep = int(req.ep or 1)
    return submit_job(
        job_type="script_generation",
        handler="script_generation",
        project=project,
        ep=ep,
        client_request_id=req.client_request_id,
        dedupe_key=f"script_gen:{project_key(project)}:{ep}",
        kind="llm",
        message=f"第 {ep} 章剧本生成任务已入队",
        # meta.stage 是前端 F5 重附着（useActiveJobAttach）的唯一判据，必须显式落进载荷
        payload={"output_mode": "stream", "stage": "script_draft"},
    )


@router.post("/api/script/refine/jobs", response_model=JobSubmitResponse)
async def submit_script_refine_jobs(req: Dict[str, Any]):
    """投递「按修改意见精修」任务（付费模型调用，max_attempts=1）。"""
    project = req.get("dramaPath") or req.get("project") or req.get("drama")
    ep = int(req.get("ep") or 1)
    notes = str(req.get("notes") or "")
    request_id = req.get("client_request_id") or req.get("request_id")
    return submit_job(
        job_type="script_refine",
        handler="script_refine",
        project=project,
        ep=ep,
        client_request_id=request_id,
        dedupe_key=f"script_refine:{project_key(project)}:{ep}",
        kind="llm",
        message=f"第 {ep} 章剧本精修任务已入队",
        # 与 script_generation 同口径：精修也是 script_draft 阶段，缺了它 F5 后无法重附着
        payload={"notes": notes, "stage": "script_draft"},
    )






@router.post("/api/drama/initialize")
async def initialize_drama(req: InitializeDramaRequest):
    target_dir = get_active_project_dir(req.project or req.drama)

    # 画风锁只兜「待填」空壳；锁的成立仍只能走 /api/style/set。
    defaults = {
        base_file: "# 影像基底\n\n- 画幅比例: 9:16 (竖屏)\n- 影调基调: 冷峻克制，高对比度，电影级质感\n- 交付规格: 1080x1920 @ 24fps\n",
        style_file: EMPTY_LOCK_TEXT,
        chr_file: "# 人物表\n\n| 编号 | 姓名 | 定位 | 外貌特征 | 声线特征 |\n| :--- | :--- | :--- | :--- | :--- |\n| CHR-001 | 主角 | 核心男主 | 青年，眉目冷峻，黑发长袍 | 低沉沉稳青年音 |\n",
        wiring_file: "# 素材接线单\n\n| 序号 | 资产编号 | 资产名称 | 职责定位 | 状态 |\n| :--- | :--- | :--- | :--- | :--- |\n| 1 | CHR-001 | 主角 | 角色锁定 | LOCKED |\n",
    }
    with fsio.transaction(target_dir):
        for path, content in defaults.items():
            if not os.path.isfile(path):
                fsio.write_atomic(path, content)

    return {
        "ok": True,
        "message": "剧目核心底册初始化完成",
    }

@router.post("/api/script/repeat-check")
async def repeat_check_script(req: RepeatCheckRequest):
    """动作拍重复与语料单一检测（C-BIBLE-INJECT@1；无状态、非流式）。

    analysis 字段契约（action_repeat._scene_entries 的消费面，固化）：
    {"scenes": [{"beats": [{"type": "action", "text": "动作文本"}]}]}。
    只统计 type=="action" 的节拍，text 为动作描述原文；scenes/beats 缺失
    或结构非法时 action_repeat_report 返回空报告（window_repeats/
    verb_share/flat_runs/budget 四键），不抛错。
    """
    return {"ok": True, "report": action_repeat.action_repeat_report(req.analysis)}
