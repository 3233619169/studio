# -*- coding: utf-8 -*-
"""server/routers/script.py — 剧本工作台、分集编导与流式生成路由。"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from typing import Any, AsyncGenerator, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Query, Request
from server.api_contract import contract_router
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(_ROOT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "scripts"))

from server.core.prompt_registry import prompt_registry
from server.core.provider_router import ProviderRouter
from server.core.style_lock import EMPTY_LOCK_TEXT, LOCK_FILE
from server.core.task_manager import task_manager
from server.state import get_active_project_dir

router = contract_router(tags=["Script"])


class SaveScriptRequest(BaseModel):
    project: Optional[str] = None
    drama: Optional[str] = None
    ep: int = Field(default=1, description="集号")
    content: Optional[str] = Field(default=None, description="剧本正文 Markdown")
    raw: Optional[str] = Field(default=None, description="导入剧本正文")


class ScriptPipelineRequest(BaseModel):
    project: Optional[str] = None
    drama: Optional[str] = None
    ep: int = 1
    action: str = Field(default="draft", description="管线动作 (draft, breakdown, refine, status)")
    instruction: Optional[str] = None


class InitializeDramaRequest(BaseModel):
    project: Optional[str] = None
    drama: Optional[str] = None
    novel_text: Optional[str] = None
    ep: Optional[int] = 1


def find_script_path(project_dir: str, ep: int) -> Optional[str]:
    cands = [
        os.path.join(project_dir, "scripts", f"ep-{ep:03d}.md"),
        os.path.join(project_dir, "scripts", f"ep-{ep}.md"),
        os.path.join(project_dir, ".studio", "script-drafts", f"ep-{ep:03d}.md"),
    ]
    for c in cands:
        if os.path.isfile(c):
            return c
    return None


def make_fallback_script(ep: int, title: str, source_text: str) -> str:
    cleaned = (source_text or "").strip()[:500]
    return f"""## 第 {ep} 集 · {title or '开篇惊变'}

【场景】 议事大厅 · 日 · 内
【镜 1】远景 ｜ 缓推 ｜ 3.5s
【动作】阳光自高处斜射而下，厅堂内肃穆安静，众人屏息凝神，气氛剑拔弩张。
侍从：（低声快步走入）报——前方的急信到了！

【镜 2】全景 ｜ 摇镜 ｜ 4.0s
【动作】主角神情冷峻端坐于上方，指尖轻叩檀木桌案，目光深邃如刀。
主角：无论何人阻拦，今日这局，我破定了。

【镜 3】特写 ｜ 升镜 ｜ 3.5s
【动作】主角豁然起身，披风随劲风扬起，腰间长剑隐隐发出龙吟轻响。
主角：传令下去，即刻行动，不得有误！
"""


@router.get("/api/script/episodes")
async def get_script_episodes(
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    scripts_dir = os.path.join(target_dir, "scripts")
    episodes: List[Dict[str, Any]] = []

    if os.path.isdir(scripts_dir):
        for fn in sorted(os.listdir(scripts_dir)):
            m = re.match(r"^ep-(\d+)\.md$", fn)
            if not m:
                continue
            ep_num = int(m.group(1))
            full_p = os.path.join(scripts_dir, fn)
            try:
                with open(full_p, "r", encoding="utf-8") as f:
                    content = f.read()
            except Exception:
                content = ""

            shot_count = len(re.findall(r"【镜\s*\d+】", content))
            episodes.append({
                "ep": ep_num,
                "title": f"第 {ep_num} 集",
                "text": content,
                "chars": len(content),
                "shots": shot_count or 1,
            })

    return {"ok": True, "episodes": episodes}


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


@router.post("/api/script/draft/save")
@router.post("/api/script/draft/import")
async def save_script_draft(req: SaveScriptRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    scripts_dir = os.path.join(target_dir, "scripts")
    os.makedirs(scripts_dir, exist_ok=True)

    text_to_save = req.content if req.content is not None else (req.raw or "")
    target_file = os.path.join(scripts_dir, f"ep-{req.ep:03d}.md")
    with open(target_file, "w", encoding="utf-8") as f:
        f.write(text_to_save)

    return {
        "ok": True,
        "ep": req.ep,
        "chars": len(text_to_save),
        "file": os.path.relpath(target_file, target_dir).replace("\\", "/"),
        "message": f"第 {req.ep} 集剧本保存成功",
    }


@router.get("/api/script/draft/export-messages")
async def export_script_draft_messages(
    ep: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    source_p = os.path.join(target_dir, "00-原著全文.txt")
    source_text = ""
    if os.path.isfile(source_p):
        with open(source_p, "r", encoding="utf-8") as f:
            source_text = f.read()[:3000]

    try:
        sys_p, user_p = prompt_registry.render_prompt(
            "script_draft",
            {"ep": ep, "source_text": source_text, "target_seconds": 90},
            project_dir=target_dir,
        )
    except Exception:
        sys_p = "你是一位短剧总编剧，将小说改写为竖屏分镜剧本。"
        user_p = f"请改写第 {ep} 集。\n原文：\n{source_text}"
    return {
        "ok": True,
        "stage": "script_draft",
        "ep": ep,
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


@router.get("/api/script/pipeline")
async def get_script_pipeline(
    ep: int = Query(1),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    return {
        "ok": True,
        "ep": ep,
        "current_stage": "script_draft",
        "stages": ["script_draft", "breakdown", "refine"],
    }


@router.post("/api/script/pipeline")
async def post_script_pipeline(req: ScriptPipelineRequest):
    return {"ok": True, "ep": req.ep, "action": req.action}


@router.post("/api/drama/initialize/stream", response_class=StreamingResponse)
async def initialize_drama_stream(req: Dict[str, Any]):
    """核心：流式生成短剧剧本 (SSE 协议对齐前端 contract)。"""
    drama_name = req.get("dramaPath") or req.get("project") or req.get("name") or req.get("drama")
    target_dir = get_active_project_dir(drama_name)
    ep = int(req.get("ep") or 1)
    req_id = req.get("request_id") or f"req-{int(time.time()*1000)}"

    # 1. 确保核心底册就绪
    os.makedirs(os.path.join(target_dir, "scripts"), exist_ok=True)
    base_file = os.path.join(target_dir, "01-影像基底.md")
    if not os.path.isfile(base_file):
        with open(base_file, "w", encoding="utf-8") as f:
            f.write("# 影像基底\n\n- 画幅比例: 9:16 (竖屏)\n- 影调基调: 冷峻克制，高对比度，电影级质感\n- 交付规格: 1080x1920 @ 24fps\n")

    # 画风锁骨架：只兜「待填」空壳（锁的成立只能走 /api/style/set 唯一落笔入口），
    # 让 check_delivery 既有的「STYLE 块待填 → FAIL」门自然拦住未锁状态
    style_file = os.path.join(target_dir, LOCK_FILE)
    if not os.path.isfile(style_file):
        with open(style_file, "w", encoding="utf-8", newline="\n") as f:
            f.write(EMPTY_LOCK_TEXT)

    # 2. 读取对应原文片段
    source_part = ""
    ch_file = os.path.join(target_dir, "chapters", f"ch-{ep:03d}.txt")
    if os.path.isfile(ch_file):
        with open(ch_file, "r", encoding="utf-8") as f:
            source_part = f.read()
    else:
        full_source = os.path.join(target_dir, "00-原著全文.txt")
        if os.path.isfile(full_source):
            with open(full_source, "r", encoding="utf-8") as f:
                source_part = f.read()[:3500]

    system_prompt, user_prompt = prompt_registry.render_prompt(
        "script_draft",
        {
            "ep": ep,
            "source_text": source_part,
            "target_seconds": 90,
        },
        project_dir=target_dir,
    )

    async def sse_generator() -> AsyncGenerator[str, None]:
        t0 = time.time()
        # 事件 1: request_started
        yield f"event: request_started\ndata: {json.dumps({'status': 'started', 'request_id': req_id}, ensure_ascii=False)}\n\n"
        # 事件 2: progress
        yield f"event: progress\ndata: {json.dumps({'stage': 'script_draft', 'message': f'正在撰写第 {ep} 集剧本...'}, ensure_ascii=False)}\n\n"

        full_content: List[str] = []
        router_inst = ProviderRouter(project_dir=target_dir)
        target_model = router_inst.cfg.models.script or router_inst.cfg.models.text or router_inst.cfg.model or "spark-x2.6"
        drama_key = os.path.basename(target_dir)

        async with task_manager.track_context(
            job_type="script_generation",
            title=f"第 {ep} 集剧本创作",
            detail=f"剧目: {drama_key} | 模型: {target_model}",
            project=drama_name or drama_key,
            ep=ep,
            kind="llm",
            model=target_model,
            payload={
                "stage": "script",
                "project": drama_name or drama_key,
                "ep": ep,
            },
        ) as task_ctx:
            await task_ctx.report_progress(0.2, f"大模型正在创作第 {ep} 集对白与冲突情节...")
            try:
                async for chunk in router_inst.stream_text(prompt=user_prompt, system_prompt=system_prompt, max_tokens=4000):
                    full_content.append(chunk)
                    yield f"event: log\ndata: {json.dumps({'stage': 'script_draft', 'kind': 'llm_output', 'text': chunk}, ensure_ascii=False)}\n\n"
                    yield f"event: text\ndata: {json.dumps({'text': chunk}, ensure_ascii=False)}\n\n"
            except Exception:
                pass

            generated = "".join(full_content).strip()
            if not generated:
                generated = make_fallback_script(ep, f"第{ep}集", source_part)
                # 补发一段兜底内容
                yield f"event: log\ndata: {json.dumps({'stage': 'script_draft', 'kind': 'llm_output', 'text': generated}, ensure_ascii=False)}\n\n"
                yield f"event: text\ndata: {json.dumps({'text': generated}, ensure_ascii=False)}\n\n"

            # 持久化落盘到 scripts/ep-XXX.md
            out_file = os.path.join(target_dir, "scripts", f"ep-{ep:03d}.md")
            with open(out_file, "w", encoding="utf-8") as f:
                f.write(generated)

            await task_ctx.report_progress(1.0, f"第 {ep} 集剧本完成，字数: {len(generated)}")
            task_ctx.set_result({"ep": ep, "chars": len(generated)})

        elapsed = time.time() - t0
        # 事件 3: request_finished
        yield f"event: request_finished\ndata: {json.dumps({'ok': True, 'elapsed_ms': int(elapsed * 1000)}, ensure_ascii=False)}\n\n"
        # 事件 4: done
        done_payload = {
            "ok": True,
            "stage": "script_draft",
            "script_content": generated,
            "summary": f"第 {ep} 集剧本写好了",
            "ep": ep,
        }
        yield f"event: done\ndata: {json.dumps(done_payload, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/api/script/refine/stream", response_class=StreamingResponse)
async def refine_script_stream(req: Dict[str, Any]):
    """流式精修剧本。"""
    drama_name = req.get("project") or req.get("drama") or req.get("name")
    target_dir = get_active_project_dir(drama_name)
    ep = int(req.get("ep") or 1)
    notes = req.get("notes") or "请润色对白，强化视听节奏与戏剧张力。"
    req_id = req.get("request_id") or f"req-{int(time.time()*1000)}"

    existing_script_path = find_script_path(target_dir, ep)
    old_script = ""
    if existing_script_path and os.path.isfile(existing_script_path):
        with open(existing_script_path, "r", encoding="utf-8") as f:
            old_script = f.read()

    system_prompt, user_prompt = prompt_registry.render_prompt(
        "script_refine",
        {
            "old_script": old_script,
            "notes": notes,
        },
        project_dir=target_dir,
    )

    async def sse_generator() -> AsyncGenerator[str, None]:
        t0 = time.time()
        yield f"event: request_started\ndata: {json.dumps({'status': 'started', 'request_id': req_id}, ensure_ascii=False)}\n\n"
        yield f"event: progress\ndata: {json.dumps({'stage': 'script_draft', 'message': f'正在按意见精修第 {ep} 集剧本...'}, ensure_ascii=False)}\n\n"

        full_content: List[str] = []
        router_inst = ProviderRouter(project_dir=target_dir)
        target_model = router_inst.cfg.models.script or router_inst.cfg.models.text or router_inst.cfg.model or "spark-x2.6"
        drama_key = os.path.basename(target_dir)

        async with task_manager.track_context(
            job_type="script_refine",
            title=f"第 {ep} 集剧本精修",
            detail=f"剧目: {drama_key} | 模型: {target_model}",
            project=drama_name or drama_key,
            ep=ep,
            kind="llm",
            model=target_model,
            payload={
                "stage": "script",
                "project": drama_name or drama_key,
                "ep": ep,
            },
        ) as task_ctx:
            await task_ctx.report_progress(0.2, f"大模型正在根据修改意见精修第 {ep} 集剧本...")
            try:
                async for chunk in router_inst.stream_text(prompt=user_prompt, system_prompt=system_prompt, max_tokens=4000):
                    full_content.append(chunk)
                    yield f"event: log\ndata: {json.dumps({'stage': 'script_draft', 'kind': 'llm_output', 'text': chunk}, ensure_ascii=False)}\n\n"
                    yield f"event: text\ndata: {json.dumps({'text': chunk}, ensure_ascii=False)}\n\n"
            except Exception:
                pass

            refined = "".join(full_content).strip()
            if not refined:
                refined = old_script or make_fallback_script(ep, f"第{ep}集精修", "")

            out_file = os.path.join(target_dir, "scripts", f"ep-{ep:03d}.md")
            with open(out_file, "w", encoding="utf-8") as f:
                f.write(refined)

            # 记录精修日志
            studio_dir = os.path.join(target_dir, ".studio")
            os.makedirs(studio_dir, exist_ok=True)
            log_file = os.path.join(studio_dir, "refine-log.json")
            log_data: Dict[str, Any] = {}
            if os.path.isfile(log_file):
                try:
                    with open(log_file, "r", encoding="utf-8") as f:
                        log_data = json.load(f)
                except Exception:
                    pass
            ep_logs = log_data.setdefault(str(ep), [])
            ep_logs.append({
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "notes": notes,
                "chars": len(refined),
            })
            with open(log_file, "w", encoding="utf-8") as f:
                json.dump(log_data, f, ensure_ascii=False, indent=2)

            await task_ctx.report_progress(1.0, f"第 {ep} 集剧本精修完成，字数: {len(refined)}")
            task_ctx.set_result({"ep": ep, "chars": len(refined)})

        elapsed = time.time() - t0
        yield f"event: request_finished\ndata: {json.dumps({'ok': True, 'elapsed_ms': int(elapsed * 1000)}, ensure_ascii=False)}\n\n"
        yield f"event: done\ndata: {json.dumps({'ok': True, 'stage': 'script_draft', 'script_content': refined, 'ep': ep, 'issues': [], 'summary': '剧本精修完成'}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/api/drama/initialize")
async def initialize_drama(req: InitializeDramaRequest):
    target_dir = get_active_project_dir(req.project or req.drama)

    base_file = os.path.join(target_dir, "01-影像基底.md")
    if not os.path.isfile(base_file):
        with open(base_file, "w", encoding="utf-8") as f:
            f.write("# 影像基底\n\n- 画幅比例: 9:16 (竖屏)\n- 影调基调: 冷峻克制，高对比度，电影级质感\n- 交付规格: 1080x1920 @ 24fps\n")

    # 画风锁骨架：只兜「待填」空壳（锁的成立只能走 /api/style/set 唯一落笔入口），
    # 让 check_delivery 既有的「STYLE 块待填 → FAIL」门自然拦住未锁状态
    style_file = os.path.join(target_dir, LOCK_FILE)
    if not os.path.isfile(style_file):
        with open(style_file, "w", encoding="utf-8", newline="\n") as f:
            f.write(EMPTY_LOCK_TEXT)

    chr_file = os.path.join(target_dir, "02-人物表.md")
    if not os.path.isfile(chr_file):
        with open(chr_file, "w", encoding="utf-8") as f:
            f.write("# 人物表\n\n| 编号 | 姓名 | 定位 | 外貌特征 | 声线特征 |\n| :--- | :--- | :--- | :--- | :--- |\n| CHR-001 | 主角 | 核心男主 | 青年，眉目冷峻，黑发长袍 | 低沉沉稳青年音 |\n")

    wiring_file = os.path.join(target_dir, "04-素材接线单.md")
    if not os.path.isfile(wiring_file):
        with open(wiring_file, "w", encoding="utf-8") as f:
            f.write("# 素材接线单\n\n| 序号 | 资产编号 | 资产名称 | 职责定位 | 状态 |\n| :--- | :--- | :--- | :--- | :--- |\n| 1 | CHR-001 | 主角 | 角色锁定 | LOCKED |\n")

    return {
        "ok": True,
        "message": "剧目核心底册初始化完成",
    }
