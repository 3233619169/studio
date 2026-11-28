# -*- coding: utf-8 -*-
"""server/routers/script.py — 剧本工作台、分章编导与流式生成路由。"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
import time
from typing import Any, AsyncGenerator, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Query, Request
from server.api_contract import contract_router
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from studio_core import (
    action_repeat,  # 动作拍重复/语料单一判据（C-ACTION-REPORT@1）
    chapter_budget,  # 单章时长真源（target_seconds_for 唯一实现）
    continuity_ledger,  # 跨章三本账
    draft_to_text,  # 整稿 JSON → 剧本正文转换器
    llm_trace,  # 留痕内核
    script_draft_schema,  # 剧本整稿 schema
    script_source_map,  # 剧本场景 ↔ 原文段落映射（确定性、零模型调用）
)

from server.config import StudioConfig
from server.core.prompt_registry import prompt_registry
from server.core.provider_router import ProviderRouter
from server.core.script_state import run_gate as run_script_gate, status as script_status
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

router = contract_router(tags=["Script"])
logger = logging.getLogger("studio.script")

# 剧本生成/精修单次 SSE 总时长兜底（C-TOTAL-BUDGET@1）：含思考、校验重试、提档轮在内的
# 整次流式总耗时超过该秒数即停止模型迭代，走既有显式失败路径（不落盘、SSE error、
# 终态 failed）；环境变量 STUDIO_SCRIPT_TOTAL_TIMEOUT 可覆盖
SCRIPT_STREAM_TOTAL_TIMEOUT: float = float(os.environ.get("STUDIO_SCRIPT_TOTAL_TIMEOUT", "1800"))


class SaveScriptRequest(BaseModel):
    project: Optional[str] = None
    drama: Optional[str] = None
    ep: int = Field(default=1, description="章号")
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
    """重转落盘前备份旧稿到 deliver/.versions/ch-XXX/（C-BACKUP@1）。

    仅当 scripts/ch-XXX.md 已存在时备份为 ch-XXX.md.scriptgen.<YYYYmmdd-HHMMSS>；
    任何异常只告警不阻断（旧稿已在手，生成继续）；不动 deliver/.versions 既有
    recompile 等备份的命名与清理逻辑。
    """
    out_file = os.path.join(project_dir, "scripts", f"ch-{chapter:03d}.md")
    if not os.path.isfile(out_file):
        return
    try:
        versions_dir = os.path.join(project_dir, "deliver", ".versions", f"ch-{chapter:03d}")
        os.makedirs(versions_dir, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        shutil.copy2(out_file, os.path.join(versions_dir, f"ch-{chapter:03d}.md.scriptgen.{stamp}"))
    except Exception as exc:
        logger.warning("第 %d 章旧稿备份失败（不阻断生成）: %s", chapter, exc)


def _load_chapter_plan_item(project_dir: str, chapter: int) -> Dict[str, Any]:
    """chapter_plan.json chapters 中 "chapter": chapter 的章节卡；缺失返回空 dict。"""
    plan_path = os.path.join(project_dir, "chapter_plan.json")
    if not os.path.isfile(plan_path):
        return {}
    try:
        with open(plan_path, "r", encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError):
        return {}
    for row in ((plan or {}).get("chapters") or []):
        if not isinstance(row, dict):
            continue
        try:
            if int(row.get("chapter") or 0) == int(chapter):
                return row
        except (TypeError, ValueError):
            continue
    return {}


def _chapter_target_seconds(project_dir: str, chapter: int, source_chars: int = 0) -> float:
    """单章目标时长真源（C-CHAPTER-BUDGET@1）：chapter_plan.json 该章 target_seconds。

    target_seconds_for 唯一实现在 chapter_budget（章缺失退按该章字数折算，
    无字数退 fallback）；计划文件缺失/坏 JSON 时按章节原文以 SPEECH_RATE
    字/秒折算（R6 剧本内部自洽口径），不再引用 90 秒默认值。
    """
    plan_path = os.path.join(project_dir, "chapter_plan.json")
    if os.path.isfile(plan_path):
        try:
            with open(plan_path, "r", encoding="utf-8") as f:
                plan = json.load(f)
        except (OSError, ValueError):
            plan = {}
        if isinstance(plan, dict) and plan.get("chapters"):
            return float(chapter_budget.target_seconds_for(plan, chapter))
    return float(chapter_budget.seconds_for_chars(source_chars))


def _script_output_mode(cfg: StudioConfig) -> str:
    """script_output_mode 归一（C-OUTMODE@1）：值域 tool/text。

    未知值按 text 处理（既有逐字流是安全的应急回退），非空未知值 log.warning；
    空串静默按 text（与 script_protocol 未知值的既有处理口径一致）。
    """
    raw = (cfg.script_output_mode or "").strip()
    if raw in ("tool", "text"):
        return raw
    if raw:
        logger.warning("未知 script_output_mode=%r，按 text 模式处理（既有逐字流回退）", raw)
    return "text"


def _record_chapter_ledger(project_dir: str, chapter: int) -> None:
    """剧本定稿落盘成功后的跨章入账（C-BIBLE-INJECT@1）。

    账本入账是尽力而为的增强：章节卡缺失跳过、任何失败仅 log warning，
    绝不阻断剧本主链路；record 自身按章号/钩子 id 幂等合并。
    """
    try:
        plan_item = _load_chapter_plan_item(project_dir, chapter)
        if not plan_item:
            return
        # record_chapter 是台账唯一入账入口（record_episode 为早已不存在的旧名，
        # 之前被 try/except 静默吞掉，跨章台账从未真正入账）
        draft_text = ""
        draft_path = continuity_ledger.draft_path(project_dir, chapter)
        if os.path.isfile(draft_path):
            try:
                with open(draft_path, "r", encoding="utf-8") as handle:
                    draft_text = handle.read()
            except OSError:
                draft_text = ""
        continuity_ledger.record_chapter(project_dir, chapter, plan_item, draft_text)
    except Exception as exc:
        logger.warning("continuity_ledger 入账失败（不阻断剧本主链路）: %s", exc)


def _story_prompt_context(project_dir: str, chapter: int) -> str:
    """写剧本 user prompt 的跨章上下文段（C-BIBLE-INJECT@1）。

    continuity_ledger.context_text 是唯一来源；为空返回空串——模板
    {{story_context}} 槽位于原文块之前，空值渲染零附加（不改变无前情项目的
    既有提示词）。注入失败 log warning 回退空，绝不阻断剧本生成。
    """
    if not project_dir:
        return ""
    parts: List[str] = []
    try:
        context_text = continuity_ledger.context_text(project_dir, chapter)
        if context_text.strip():
            parts.append("【前情账】\n" + context_text)
    except Exception as exc:
        logger.warning("story_context 前情账读取失败（回退空，不阻断）: %s", exc)
    if not parts:
        return ""
    return "\n\n".join(parts) + "\n\n"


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
    cands = [
        os.path.join(project_dir, "scripts", f"ch-{chapter:03d}.md"),
        os.path.join(project_dir, "scripts", f"ch-{chapter}.md"),
        os.path.join(project_dir, ".studio", "script-drafts", f"ch-{chapter:03d}.md"),
    ]
    for c in cands:
        if os.path.isfile(c):
            return c
    return None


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
    scripts_dir = os.path.join(target_dir, "scripts")
    os.makedirs(scripts_dir, exist_ok=True)

    text_to_save = req.content if req.content is not None else (req.raw or "")
    target_file = os.path.join(scripts_dir, f"ch-{req.ep:03d}.md")
    with open(target_file, "w", encoding="utf-8") as f:
        f.write(text_to_save)

    # 保存的是草稿，不是可开工稿；默认同步跑一次 gate，把状态一起返回。
    # `gate=false` 只落盘，状态保持 draft，后续由 /draft/gate 显式触发。
    if req.gate:
        gate = run_script_gate(target_dir, req.ep, use_cache=False)
        gate_status = gate["status"]
        issues = gate["issues"]
        source_hash = gate["source_hash"]
        gate_at = gate["gate_at"]
        # 门禁结果补笔（C-TRACE-GATE-HOOK@1 接入点 2）：trace_id 取当前上下文最近
        # 一次 begin（仅流式生成路径非空；/draft/gate 手动触发端点无上下文不补笔）。
        # attach_gate 自身绝不抛错，补笔失败不影响门禁结果与流程。
        gate_trace_id = llm_trace.current_trace_id()
        if gate_trace_id:
            llm_trace.attach_gate(
                gate_trace_id, "script_gate",
                str(gate.get("status")) in ("pass", "ok"),
                [str(x) for x in (gate.get("issues") or [])],
            )
    else:
        from server.core.script_state import source_hash as _source_hash
        gate_status, issues, source_hash, gate_at = "not_run", [], _source_hash(target_dir, req.ep), ""
    return {
        "ok": True,
        "ep": req.ep,
        "chars": len(text_to_save),
        "file": os.path.relpath(target_file, target_dir).replace("\\", "/"),
        "gate_status": gate_status,
        "issues": issues,
        "source_hash": source_hash,
        "gate_at": gate_at,
        "message": f"第 {req.ep} 章剧本已保存（草稿）；交付门状态 {gate_status}",
    }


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
            {"ep": ep, "source_text": source_text, "target_seconds": 90,
             "story_context": _story_prompt_context(target_dir, ep)},
            project_dir=target_dir,
        )
    except Exception:
        sys_p = "你是一位短剧总编剧，将小说改写为竖屏分镜剧本。"
        user_p = f"请改写第 {ep} 章。\n原文：\n{source_text}"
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
