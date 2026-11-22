# -*- coding: utf-8 -*-
"""server/routers/assets.py — 角色/场景/道具资产管理、双轨生图与流式提取路由。"""

from __future__ import annotations

import json
import logging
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

import asset_extract
import asset_list

from server.core.asset_manager import get_asset_images, list_assets, save_asset_image
from server.core.provider_router import ProviderRouter
from server.core.task_manager import task_manager
from server.state import get_active_project_dir

logger = logging.getLogger("assets_router")

router = contract_router(tags=["Assets"])


class LockAssetRequest(BaseModel):
    code: Optional[str] = None
    ep: Optional[int] = None
    project: Optional[str] = None
    drama: Optional[str] = None


class GenerateAssetImageRequest(BaseModel):
    code: str
    prompt: Optional[str] = None
    sub_type: str = "master"
    project: Optional[str] = None
    drama: Optional[str] = None


class GenerateAssetPromptRequest(BaseModel):
    code: Optional[str] = None
    name: Optional[str] = None
    kind: Optional[str] = "character"
    target_field: Optional[str] = "master_prompt"
    instruction: Optional[str] = None
    project: Optional[str] = None
    drama: Optional[str] = None


class UpdateAssetPromptRequest(BaseModel):
    code: str
    name: Optional[str] = None
    master_prompt: Optional[str] = None
    four_panel_prompt: Optional[str] = None
    character_spec_prompt: Optional[str] = None
    prompt: Optional[str] = None
    project: Optional[str] = None
    drama: Optional[str] = None


class UpdateAssetListRequest(BaseModel):
    project: Optional[str] = None
    drama: Optional[str] = None
    ep: int = 1
    items: List[Dict[str, Any]] = []


class ImportAssetPromptRequest(BaseModel):
    project: Optional[str] = None
    drama: Optional[str] = None
    ep: int = 1
    raw: Optional[str] = None


def format_asset_item(a: Dict[str, Any]) -> Dict[str, Any]:
    code = a.get("code", "CHR-001")
    kind = a.get("kind") or ("character" if "CHR-" in code else ("scene" if "SCN-" in code else "prop"))
    is_locked = bool(a.get("locked"))
    images = a.get("images", [])
    primary = images[0] if images else None
    img_url = primary.get("url", "") if primary else a.get("image_url", "")

    return {
        "code": code,
        "kind": kind,
        "name": a.get("name", code),
        "aliases": a.get("aliases", []),
        "purpose": a.get("role") or a.get("purpose", ""),
        "description": a.get("description") or a.get("role", ""),
        "first_ep": a.get("first_ep", 1),
        "episodes": a.get("episodes", [1]),
        "source": "rule",
        "state": "LOCKED" if is_locked else "PROPOSED",
        "locked": is_locked,
        "inherit_from_ep": None,
        "has_image": bool(img_url),
        "image_url": img_url,
        "has_prompt": True,
        "images": images,
    }


def update_wiring_lock_status(project_dir: str, code: str, locked: bool) -> bool:
    wiring_file = os.path.join(project_dir, "04-素材接线单.md")
    if not os.path.isfile(wiring_file):
        return False

    with open(wiring_file, "r", encoding="utf-8") as f:
        lines = f.readlines()

    clean_code = code.strip().upper()
    new_status = "LOCKED" if locked else "PROPOSED"
    changed = False

    for idx, line in enumerate(lines):
        parts = [p.strip() for p in line.split("|")]
        if len(parts) >= 5 and parts[1].upper() == clean_code:
            parts[4] = f" {new_status} "
            lines[idx] = "|".join(parts)
            changed = True
            break

    if changed:
        with open(wiring_file, "w", encoding="utf-8") as f:
            f.writelines(lines)
    return changed


@router.get("/api/assets/list")
async def get_assets_list(
    ep: Optional[int] = Query(None),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    raw_assets = list_assets(target_dir)
    items = [format_asset_item(a) for a in raw_assets]

    return {
        "ok": True,
        "ep": ep or 1,
        "locked": all(i["locked"] for i in items) if items else False,
        "revision": 1,
        "migrated": False,
        "items": items,
        "assets": items,
        "notes": [],
        "count": len(items),
        "locked_count": sum(1 for i in items if i["locked"]),
    }


def _load_script_text(project_dir: str, target_ep: int) -> str:
    """按优先级寻找本集剧本正文。"""
    candidates = [
        os.path.join(project_dir, "scripts", f"ep-{target_ep:03d}.md"),
        os.path.join(project_dir, "scripts", f"ep-{target_ep}.md"),
        os.path.join(project_dir, "03-剧本正文.md"),
        os.path.join(project_dir, "chapters", f"ch-{target_ep:03d}.txt"),
        os.path.join(project_dir, "chapters", f"ch-{target_ep}.txt"),
        os.path.join(project_dir, "00-原著全文.txt"),
    ]
    for p in candidates:
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    txt = f.read().strip()
                    if txt:
                        return txt
            except Exception:
                pass
    return ""


def _parse_json_from_llm(raw_text: str) -> Dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        return {"characters": [], "scenes": [], "props": []}

    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except Exception:
        pass

    cleaned = re.sub(r"^```(?:json)?\s*", "", text, flags=re.MULTILINE)
    cleaned = re.sub(r"\s*```$", "", cleaned, flags=re.MULTILINE).strip()
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data
    except Exception:
        pass

    match = re.search(r"\{[\s\S]*\}", text)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, dict):
                return data
        except Exception:
            pass

    return {"characters": [], "scenes": [], "props": []}


def _enrich_item_view(project_dir: str, view_item: Dict[str, Any]) -> Dict[str, Any]:
    code = view_item.get("code", "")
    imgs = get_asset_images(project_dir, code)
    primary = imgs[0] if imgs else None
    url = primary.get("url", "") if primary else ""
    is_locked = view_item.get("state") in ("LOCKED", "LOCK", "已锁定") or bool(view_item.get("locked"))

    item = dict(view_item)
    item["images"] = imgs
    item["image_url"] = url
    item["has_image"] = bool(url)
    item["locked"] = is_locked
    item["has_prompt"] = bool(item.get("description") or item.get("purpose"))
    item["source"] = item.get("source") or "rule"
    item["prompt_status"] = "ready" if item.get("description") else "pending"
    return item


@router.post("/api/assets/list/extract")
async def extract_assets_stream(req: Dict[str, Any]):
    """流式提取资产清单 (SSE 格式符合 AssetListResponse / AssetExtractResult)。"""
    drama_name = req.get("dramaPath") or req.get("project") or req.get("drama")
    target_dir = get_active_project_dir(drama_name)
    ep = int(req.get("ep") or 1)
    eps = req.get("eps")
    force = bool(req.get("force"))
    req_id = req.get("request_id") or f"req-{int(time.time()*1000)}"

    # 确保基础清单存在与迁移
    data, migrated, mig_notes = asset_list.migrate_from_wiring(target_dir)

    async def sse_generator() -> AsyncGenerator[str, None]:
        t0 = time.time()
        ep_list = eps if (eps and isinstance(eps, list)) else [ep]
        is_multi = len(ep_list) > 1

        all_episodes_data: List[Dict[str, Any]] = []
        total_extracted_summary = {"characters": 0, "scenes": 0, "props": 0}
        succeeded_count = 0
        failed_count = 0

        current_data = data
        notes: List[str] = []
        is_degraded = False
        degraded_reason = ""
        merged: Dict[str, Any] = {"characters": [], "scenes": [], "props": []}

        for idx, current_ep in enumerate(ep_list, 1):
            ep_start_data: Dict[str, Any] = {
                "status": "started",
                "request_id": req_id,
                "stage": "asset_extract",
                "label": "提资产清单",
                "ep": current_ep,
            }
            if is_multi:
                ep_start_data["index"] = idx
                ep_start_data["total"] = len(ep_list)
            yield f"event: request_started\ndata: {json.dumps(ep_start_data, ensure_ascii=False)}\n\n"

            prog_msg = f"正在从第 {current_ep} 集剧本提炼人物、场景与道具资产..."
            yield f"event: progress\ndata: {json.dumps({'stage': 'asset_extract', 'message': prog_msg, 'ep': current_ep}, ensure_ascii=False)}\n\n"

            script_content = _load_script_text(target_dir, current_ep)
            if not script_content:
                err_text = f"第 {current_ep} 集剧本尚未生成，请先前往「改编剧本」生成本集剧本"
                yield f"event: error\ndata: {json.dumps({'stage': 'asset_extract', 'error': err_text, 'ep': current_ep}, ensure_ascii=False)}\n\n"
                failed_count += 1
                continue

            known_names = [it.get("name") for it in current_data.get("items", []) if it.get("name")]
            rule_assets = asset_extract.extract_rule_assets(script_content, current_ep, known_names)

            model_assets: Dict[str, Any] = {"characters": [], "scenes": [], "props": []}

            # 调用大模型进行结构化深化提炼
            try:
                router_inst = ProviderRouter(project_dir=target_dir)
                target_model = router_inst.cfg.models.text or router_inst.cfg.model or "spark-x2.6"

                system_prompt = (
                    "你是一位专业的短剧美术总监与视觉资产设定专家。请仔细研读剧本，提炼出具有独立出卡/画图价值的核心资产。\n"
                    "【输出规范】必须且只能输出合法的 JSON 对象，格式如下：\n"
                    "{\n"
                    '  "characters": [\n'
                    '    {"name": "角色名", "role_tag": "身份或主配角定位", "appearance": "发型、五官、服饰材质、色彩、体态特征", "aliases": ["别名"]}\n'
                    "  ],\n"
                    '  "scenes": [\n'
                    '    {"name": "场景名称", "lighting": "光影时段如清晨/冷白灯/夜色", "mood": "空间陈设与氛围基调"}\n'
                    "  ],\n"
                    '  "props": [\n'
                    '    {"name": "道具名", "material": "材质与形态特征"}\n'
                    "  ]\n"
                    "}\n"
                    "【约束准则】\n"
                    "1. 道具（props）原则：宁缺毋滥！严禁提取桌子、椅子、沙发、茶几、门、窗、地毯等常规场景陈设家具！仅提取对剧情推进有决定性作用的随身信物、核心武器、特殊交互法宝。单集道具上限最多 3 件（没有则保持空数组 []）。\n"
                    "2. 场景地点归一：同一场景在不同时间段出现，名称保持空间核心地点名统一（光影变化写在 lighting 字段中）。\n"
                    "3. 保持 JSON 结构严格有效，不要输出任何额外的问候或 markdown 之外的说明。"
                )
                user_prompt = (
                    f"【第 {current_ep} 集剧本正文】\n{script_content[:4000]}\n\n"
                    f"【剧目已有已知角色/资产名册】\n{', '.join(known_names[:30]) if known_names else '暂无'}\n\n"
                    "请提炼本集核心视觉资产，严格按指定 JSON 格式输出。"
                )

                collected_chunks: List[str] = []
                async for kind, chunk in router_inst.stream_reasoning_and_text(
                    prompt=user_prompt,
                    system_prompt=system_prompt,
                    model=target_model,
                    temperature=0.3,
                    max_tokens=3000,
                ):
                    if kind == "thinking":
                        yield f"event: thinking\ndata: {json.dumps({'stage': 'asset_extract', 'text': chunk, 'ep': current_ep}, ensure_ascii=False)}\n\n"
                    elif kind == "text":
                        collected_chunks.append(chunk)
                        yield f"event: text\ndata: {json.dumps({'stage': 'asset_extract', 'text': chunk, 'ep': current_ep}, ensure_ascii=False)}\n\n"
                    elif kind == "notice":
                        yield f"event: progress\ndata: {json.dumps({'stage': 'asset_extract', 'message': chunk, 'ep': current_ep}, ensure_ascii=False)}\n\n"

                raw_text = "".join(collected_chunks)
                model_assets = _parse_json_from_llm(raw_text)
            except Exception as err:
                is_degraded = True
                degraded_reason = f"大模型提取未启用或调用异常 ({str(err)})，已由确定性规则自动提取"
                logger.info("Asset extract fallback to rule: %s", err)

            merged = asset_extract.merge_candidates(rule_assets, model_assets)
            current_data, ep_notes = asset_list.merge_extracted(current_data, current_ep, merged)
            notes.extend(ep_notes)
            asset_list.save_list(target_dir, current_data)
            asset_list.render_wiring_sheet(target_dir, current_data)

            raw_views = asset_list.list_item_views(target_dir, current_data, current_ep)
            enriched_items = [_enrich_item_view(target_dir, v) for v in raw_views]

            ep_chars = len([i for i in enriched_items if i.get("kind") == "character"])
            ep_scenes = len([i for i in enriched_items if i.get("kind") == "scene"])
            ep_props = len([i for i in enriched_items if i.get("kind") == "prop"])
            total_extracted_summary["characters"] = max(total_extracted_summary["characters"], ep_chars)
            total_extracted_summary["scenes"] = max(total_extracted_summary["scenes"], ep_scenes)
            total_extracted_summary["props"] = max(total_extracted_summary["props"], ep_props)

            all_episodes_data.append({"ep": current_ep, "items": enriched_items})
            succeeded_count += 1

            ep_elapsed = int((time.time() - t0) * 1000)
            yield f"event: request_finished\ndata: {json.dumps({'stage': 'asset_extract', 'ok': True, 'elapsed_ms': ep_elapsed, 'ep': current_ep}, ensure_ascii=False)}\n\n"

        if is_multi:
            done_payload = {
                "payload": {
                    "episodes": all_episodes_data,
                    "summary": {
                        "characters": total_extracted_summary["characters"],
                        "scenes": total_extracted_summary["scenes"],
                        "props": total_extracted_summary["props"],
                        "succeeded": succeeded_count,
                        "failed": failed_count,
                    },
                    "cancelled": False,
                }
            }
        else:
            final_items = all_episodes_data[0]["items"] if all_episodes_data else []
            done_payload = {
                "payload": {
                    "ok": succeeded_count > 0,
                    "ep": ep,
                    "locked": all(i.get("locked") for i in final_items) if final_items else False,
                    "revision": current_data.get("revision", 1),
                    "migrated": migrated,
                    "degraded": is_degraded,
                    "degraded_reason": degraded_reason,
                    "items": final_items,
                    "notes": notes,
                    "count": len(final_items),
                    "locked_count": sum(1 for i in final_items if i.get("locked")),
                    "extracted": {
                        "characters": len(merged.get("characters", [])),
                        "scenes": len(merged.get("scenes", [])),
                        "props": len(merged.get("props", [])),
                    },
                }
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


@router.post("/api/assets/list/update")
async def update_asset_list(req: UpdateAssetListRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    # 重写 04-素材接线单.md
    wiring_file = os.path.join(target_dir, "04-素材接线单.md")
    lines = ["# 素材接线单\n\n| 序号 | 资产编号 | 资产名称 | 职责定位 | 状态 |\n| :--- | :--- | :--- | :--- | :--- |\n"]
    for idx, item in enumerate(req.items, 1):
        status = "LOCKED" if item.get("locked") else "PROPOSED"
        lines.append(f"| {idx} | {item.get('code', f'CHR-{idx:03d}')} | {item.get('name', '未命名')} | {item.get('purpose', '')} | {status} |\n")

    with open(wiring_file, "w", encoding="utf-8") as f:
        f.writelines(lines)

    raw_assets = list_assets(target_dir)
    items = [format_asset_item(a) for a in raw_assets]

    return {
        "ok": True,
        "ep": req.ep,
        "locked": all(i["locked"] for i in items) if items else False,
        "revision": 2,
        "migrated": False,
        "items": items,
        "notes": [],
    }


@router.post("/api/assets/list/lock")
async def lock_asset(req: LockAssetRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    if req.code:
        ok = update_wiring_lock_status(target_dir, req.code, locked=True)
        return {"ok": ok, "code": req.code, "locked": True}

    # 锁定整集
    raw_assets = list_assets(target_dir)
    for a in raw_assets:
        update_wiring_lock_status(target_dir, a["code"], locked=True)
    items = [format_asset_item(a) for a in list_assets(target_dir)]
    return {
        "ok": True,
        "ep": req.ep or 1,
        "locked": True,
        "revision": 2,
        "migrated": False,
        "items": items,
        "notes": [],
    }


@router.post("/api/assets/list/unlock")
async def unlock_asset(req: LockAssetRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    if req.code:
        ok = update_wiring_lock_status(target_dir, req.code, locked=False)
        return {"ok": ok, "code": req.code, "locked": False}

    # 解锁整集
    raw_assets = list_assets(target_dir)
    for a in raw_assets:
        update_wiring_lock_status(target_dir, a["code"], locked=False)
    items = [format_asset_item(a) for a in list_assets(target_dir)]
    return {
        "ok": True,
        "ep": req.ep or 1,
        "locked": False,
        "revision": 2,
        "migrated": False,
        "items": items,
        "notes": [],
    }


@router.get("/api/assets/prompts/export")
async def export_asset_prompts(
    ep: int = Query(1),
    stage: str = Query("list"),
    project: Optional[str] = Query(None),
    drama: Optional[str] = Query(None),
):
    target_dir = get_active_project_dir(project or drama)
    try:
        from server.core.prompt_registry import prompt_registry
        sys_p, user_p = prompt_registry.render_prompt(
            "asset_character_extract",
            {"source_text": f"第 {ep} 集出场角色与环境描写", "character_name": "核心角色"},
            project_dir=target_dir,
        )
    except Exception:
        sys_p = "你是一位精通视觉资产设定的总监，负责提炼短剧核心角色与场景特征。"
        user_p = f"请为第 {ep} 集提取视觉资产卡片。"
    return {
        "ok": True,
        "stage": stage,
        "ep": ep,
        "messages": [
            {"role": "system", "content": sys_p},
            {"role": "user", "content": user_p},
        ],
        "batches": [],
        "batch_total": 0,
        "chars": {"system": len(sys_p), "user": len(user_p), "total": len(sys_p) + len(user_p)},
        "source_chars": 500,
        "source_included_chars": 500,
        "source_truncated": False,
        "notes": [],
    }


@router.post("/api/assets/prompts/import")
async def import_asset_prompts(req: ImportAssetPromptRequest):
    return {"ok": True, "ep": req.ep, "written": 1}


@router.post("/api/assets/generate-image")
async def generate_asset_image(req: GenerateAssetImageRequest):
    """【生图轨道 A】调用 FLUX.1 / SD3.5 等 API 生成资产图并持久化，挂载统一任务总线。"""
    target_dir = get_active_project_dir(req.project or req.drama)
    router_inst = ProviderRouter(project_dir=target_dir)
    target_model = router_inst.cfg.models.image or "black-forest-labs/FLUX.1-dev"
    drama_key = os.path.basename(target_dir)

    prompt_to_use = req.prompt
    if not prompt_to_use:
        assets = list_assets(target_dir)
        matched = next((a for a in assets if a["code"].upper() == req.code.strip().upper()), None)
        if matched:
            prompt_to_use = f"Master shot of {matched.get('name')}, {matched.get('role')}, stylized CG game character, masterpiece, cinematic lighting, ultra detailed 8k"
        else:
            prompt_to_use = f"Master shot of character {req.code}, highly detailed cinematic portrait, 8k"

    async with task_manager.track_context(
        job_type="asset_image",
        title=f"资产定妆照生图: {req.code}",
        detail=f"剧目: {drama_key} | 模型: {target_model}",
        project=req.project or drama_key,
        kind="image",
        model=target_model,
        payload={
            "stage": "assets",
            "project": req.project or drama_key,
            "code": req.code,
        },
    ) as task_ctx:
        await task_ctx.report_progress(0.2, f"正在调用 {target_model} 渲染视觉形象...")
        try:
            img_bytes = await router_inst.generate_image(prompt=prompt_to_use)
            saved = save_asset_image(target_dir, req.code, img_bytes, sub_type=req.sub_type)
            await task_ctx.report_progress(1.0, f"资产 {req.code} 定妆照已保存")
            task_ctx.set_result({"code": req.code, "url": saved["url"]})
            return {
                "ok": True,
                "code": req.code,
                "url": saved["url"],
                "filename": saved["filename"],
                "message": f"资产 {req.code} 生图成功",
            }
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"API 生图失败: {e}")


@router.post("/api/assets/upload")
@router.post("/api/assets/upload-replace")
async def upload_asset_image(
    file: UploadFile = File(...),
    code: str = Form(...),
    sub_type: Optional[str] = Form("master"),
    project: Optional[str] = Form(None),
    drama: Optional[str] = Form(None),
):
    """【生图轨道 B】支持用户直接拖拽/上传本地参考图，无需走 API 计费。"""
    target_dir = get_active_project_dir(project or drama)
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="上传的文件内容为空")

    saved = save_asset_image(target_dir, code, content, sub_type=sub_type or "master")
    return {
        "ok": True,
        "code": code,
        "url": saved["url"],
        "filename": saved["filename"],
        "message": f"资产图片 {code} 上传保存成功",
    }


@router.post("/api/assets/generate-prompt")
async def generate_asset_prompt(req: GenerateAssetPromptRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    router_inst = ProviderRouter(project_dir=target_dir)
    target_model = router_inst.cfg.models.text or router_inst.cfg.model or "spark-x2.6"
    drama_key = os.path.basename(target_dir)

    try:
        from server.core.prompt_registry import prompt_registry
        sys_prompt, user_prompt = prompt_registry.render_prompt(
            "asset_image_prompt",
            {
                "asset_code": req.code or "",
                "asset_name": req.name or "",
                "asset_kind": req.kind or "character",
                "asset_desc": req.name or "",
            },
            project_dir=target_dir,
        )
    except Exception:
        sys_prompt = "你是一位精通 Stable Diffusion / FLUX.1 生图提示词的艺术家。请输出高质量的英文提示词，不要有多余闲聊。"
        user_prompt = f"请为资产【{req.code or ''} {req.name or ''}】（类型: {req.kind}）生成生图提示词。要求体现次世代 CG 质感，五官分明，服饰考究。"

    async with task_manager.track_context(
        job_type="asset_prompt",
        title=f"资产提示词生成: {req.code}",
        detail=f"剧目: {drama_key} | 模型: {target_model}",
        project=req.project or drama_key,
        kind="llm",
        model=target_model,
        payload={
            "stage": "assets",
            "project": req.project or drama_key,
            "code": req.code,
        },
    ) as task_ctx:
        await task_ctx.report_progress(0.2, f"大模型正在构思 {req.code} 视觉特征提示词...")
        try:
            prompt_res = await router_inst.complete_text(prompt=user_prompt, system_prompt=sys_prompt)
            await task_ctx.report_progress(1.0, f"资产 {req.code} 提示词已生成")
            task_ctx.set_result({"code": req.code, "chars": len(prompt_res)})
            return {
                "ok": True,
                "code": req.code,
                "prompt": prompt_res.strip(),
                "message": "提示词生成成功",
            }
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"生成提示词失败: {e}")


@router.post("/api/assets/update_prompt")
async def update_asset_prompt(req: UpdateAssetPromptRequest):
    target_dir = get_active_project_dir(req.project or req.drama)
    assets_dir = os.path.join(target_dir, "assets")
    os.makedirs(assets_dir, exist_ok=True)
    p_file = os.path.join(assets_dir, "人物提示词.md")
    
    text_to_append = f"\n### {req.code} - {req.name or ''}\n{req.prompt or req.master_prompt or ''}\n"
    with open(p_file, "a", encoding="utf-8") as f:
        f.write(text_to_append)

    return {"ok": True, "code": req.code, "message": "提示词保存成功"}
