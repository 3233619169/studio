# -*- coding: utf-8 -*-
"""Asset extraction runner (migrated from ``/api/assets/list/extract``).

Rule extraction + model extraction + prompt filling + pruning keep their exact
order and messages; event names match the old SSE contract so the existing
``novelFlow`` reducer can consume ledger frames unchanged.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from server.job_runners.base import JobContext, register_handler

logger = logging.getLogger("studio.runner.assets")


@register_handler("asset_extract")
async def run_asset_extract(ctx: JobContext) -> Dict[str, Any]:
    from server.core.provider_router import ProviderRouter
    from server.core.structured_llm import build_text_agent, run_agent_stream
    from server.routers.assets import (
        _enrich_item_view,
        _extract_json_object,
        _fill_prompts,
        _load_script_text,
        _prune_removed_assets,
    )
    from server.state import get_active_project_dir
    from studio_core import asset_extract, asset_list, asset_migrate, asset_store, llm_trace

    payload = ctx.payload
    target_dir = get_active_project_dir(
        payload.get("project") or payload.get("drama") or payload.get("dramaPath")
    )
    chapter = int(payload.get("chapter") or 1)
    chapters_param = payload.get("chapters")
    force = bool(payload.get("force"))
    req_id = str(payload.get("request_id") or f"req-{int(time.time() * 1000)}")

    # v1 旧项目首次提取时在内部自动重建 v2，用户不再需要迁移向导；失败即终止。
    if asset_store.is_legacy_v1(target_dir):
        try:
            report = asset_migrate.dry_run(target_dir)
            asset_migrate.apply(target_dir, plan_hash=report.get("plan_hash"), confirm=True)
        except Exception as exc:
            logger.exception("v1→v2 资产自动重建失败: %s", exc)
            return ctx.fail(
                f"旧项目资产自动重建失败：{str(exc)[:200]}",
                stage="asset_extract",
                chapter=chapter,
            )

    data, migrated, _mig_notes = asset_list.migrate_from_wiring(target_dir)

    t0 = time.time()
    chapter_list = chapters_param if isinstance(chapters_param, list) else [chapter]
    is_multi = len(chapter_list) > 1

    all_chapters_data: List[Dict[str, Any]] = []
    total_extracted_summary = {"characters": 0, "scenes": 0, "props": 0}
    total_prompt_counts = {"ok": 0, "failed": 0}
    succeeded_count = 0
    failed_count = 0

    current_data = data
    notes: List[str] = []
    is_degraded = False
    degraded_reason = ""
    merged: Dict[str, Any] = {"characters": [], "scenes": [], "props": []}
    removed_items_all: List[Dict[str, Any]] = []
    last_impact: Optional[Dict[str, Any]] = None

    try:
        for idx, current_chapter in enumerate(chapter_list, 1):
            ctx.progress(
                (idx - 1) / max(1, len(chapter_list)),
                f"正在提取第 {current_chapter} 章资产清单...",
                stage="asset_extract",
                chapter=current_chapter,
            )
            chapter_start_data: Dict[str, Any] = {
                "status": "started",
                "request_id": req_id,
                "stage": "asset_extract",
                "label": "提资产清单",
                "chapter": current_chapter,
            }
            if is_multi:
                chapter_start_data["index"] = idx
                chapter_start_data["total"] = len(chapter_list)
            ctx.emit("request_started", chapter_start_data)

            ctx.emit(
                "progress",
                {
                    "stage": "asset_extract",
                    "progress": (idx - 1) / max(1, len(chapter_list)),
                    "message": f"正在从第 {current_chapter} 章剧本提炼人物、场景与道具资产...",
                    "chapter": current_chapter,
                },
            )

            script_content = _load_script_text(target_dir, current_chapter)
            if not script_content:
                err_text = f"第 {current_chapter} 章剧本尚未生成，请先前往「改编剧本」生成本章剧本"
                ctx.emit("error", {"stage": "asset_extract", "error": err_text, "chapter": current_chapter})
                failed_count += 1
                continue

            chapter_before_sig = asset_list.chapter_signature(current_data, current_chapter)

            registry_snapshot = asset_store.load_registry(target_dir, strict=False)
            known_entities = asset_store.known_entity_index(registry_snapshot)
            known_names = []
            for entry in known_entities:
                canonical = str(entry.get("canonical_name") or entry.get("name") or "").strip()
                if not canonical:
                    continue
                aliases = [
                    str(alias).strip()
                    for alias in entry.get("names") or entry.get("aliases") or []
                    if str(alias).strip() and str(alias).strip() != canonical
                ]
                known_names.append(
                    canonical + ("（别名：%s）" % "、".join(aliases[:4]) if aliases else "")
                )
            rule_assets = asset_extract.extract_rule_assets(script_content, current_chapter, known_entities)

            model_assets: Dict[str, Any] = {"characters": [], "scenes": [], "props": []}

            try:
                router_inst = ProviderRouter(project_dir=target_dir)

                def _validate_extract_json(raw_text: str) -> Tuple[bool, List[str]]:
                    """JSON 结构校验进 validator：可提取、可解析、条目必需字段齐备。"""
                    obj = _extract_json_object(raw_text)
                    if obj is None:
                        return False, ["输出中未找到合法的 JSON 对象，请严格按规范只输出 JSON"]
                    errors: List[str] = []
                    for cat_key, label in (("characters", "角色"), ("scenes", "场景"), ("props", "道具")):
                        entries = obj.get(cat_key)
                        if entries is None:
                            continue
                        if not isinstance(entries, list):
                            errors.append(f"{label}（{cat_key}）必须是数组")
                            continue
                        for entry_index, entry in enumerate(entries, 1):
                            if not isinstance(entry, dict):
                                errors.append(f"{label}第 {entry_index} 条必须是对象")
                                continue
                            if not str(entry.get("name") or "").strip():
                                errors.append(f"{label}第 {entry_index} 条缺少 name 字段")
                            if cat_key == "characters" and not str(
                                entry.get("cast") if entry.get("cast") is not None
                                else (entry.get("appearance") or "")
                            ).strip():
                                errors.append(f"{label}第 {entry_index} 条缺少 cast 字段")
                    if errors:
                        return False, errors
                    _validate_extract_json.parsed = obj
                    return True, []

                _validate_extract_json.parsed = None

                agent = build_text_agent(
                    router_inst.cfg, max_tokens=8000,
                    validate_fn=_validate_extract_json, trace_stage="asset_extract",
                )

                system_prompt = (
                    "你是一位专业的短剧美术总监与视觉资产设定专家。请仔细研读剧本，提炼出具有独立出卡/画图价值的核心资产。\n"
                    "【输出规范】必须且只能输出合法的 JSON 对象，格式如下：\n"
                    "{\n"
                    '  "characters": [\n'
                    '    {"name": "角色名", "role_tag": "身份或主配角定位", "cast": "发型、五官、服饰材质、色彩、体态特征", "aliases": ["别名"]}\n'
                    "  ],\n"
                    '  "scenes": [\n'
                    '    {"name": "场景名称", "lighting": "光影时段如清晨/冷白灯/夜色", "mood": "空间陈设与氛围基调"}\n'
                    "  ],\n"
                    '  "props": [\n'
                    '    {"name": "道具名", "material": "材质与形态特征"}\n'
                    "  ]\n"
                    "}\n"
                    "【约束准则】\n"
                    "1. 道具（props）原则：宁缺毋滥！严禁提取桌子、椅子、沙发、茶几、门、窗、地毯等常规场景陈设家具！仅提取对剧情推进有决定性作用的随身信物、核心武器、特殊交互法宝。单章道具上限最多 3 件（没有则保持空数组 []）。\n"
                    "2. 场景地点归一：同一场景在不同时间段出现，名称保持空间核心地点名统一（光影变化写在 lighting 字段中）。\n"
                    "3. 保持 JSON 结构严格有效，不要输出任何额外的问候或 markdown 之外的说明。\n"
                    "4. 同一人改名/揭示真名：本章若给前章只有代称（如黑衣人/白衣人/少年/神秘人/杂役弟子）的角色揭示真名，"
                    "name 写真名，aliases 必须列出旧代称；同一人只输出一条，严禁把真名和旧代称拆成两个角色。\n"
                )
                user_prompt = (
                    f"【第 {current_chapter} 章剧本正文】\n{script_content[:4000]}\n\n"
                    f"【剧目已有已知角色/资产名册】\n{', '.join(known_names[:30]) if known_names else '暂无'}\n\n"
                    "请提炼本章核心视觉资产，严格按指定 JSON 格式输出。"
                )

                async for kind, chunk in run_agent_stream(agent, system_prompt, user_prompt):
                    if ctx.cancelled:
                        raise _Cancelled()
                    if kind == "thinking":
                        ctx.emit_delta("thinking", chunk, stage="asset_extract", chapter=current_chapter)
                    elif kind == "text":
                        ctx.emit_delta("text", chunk, stage="asset_extract", chapter=current_chapter)
                    elif kind == "notice":
                        ctx.emit(
                            "progress",
                            {"stage": "asset_extract", "message": chunk, "chapter": current_chapter},
                        )

                model_assets = _validate_extract_json.parsed or {"characters": [], "scenes": [], "props": []}
            except _Cancelled:
                raise
            except Exception as err:
                is_degraded = True
                degraded_reason = f"大模型提取未启用或调用异常 ({str(err)})，已由确定性规则自动提取"
                logger.info("Asset extract fallback to rule: %s", err)
                if llm_trace is not None:
                    target_model = getattr(router_inst.cfg.models, "text", None) or router_inst.cfg.model or "default"
                    llm_trace.record_preflight_error(
                        "asset_extract", target_model, degraded_reason, job_id=ctx.job_id,
                    )

            merged = asset_extract.merge_candidates(rule_assets, model_assets)
            applied = asset_extract.apply_extracted_assets(
                target_dir, current_chapter, merged, force=force)
            current_data = asset_list._project_registry(target_dir)
            revision = int(applied.get("revision") or 0)
            chapter_notes = list(applied.get("notes") or [])
            if force and applied.get("removed"):
                notes.append("第 %d 章重新提取：已清除旧资产 %d 条"
                             % (current_chapter, len(applied["removed"])))
            removed_items_all.extend(applied.get("removed") or [])
            notes.extend(chapter_notes)
            asset_list.render_wiring_sheet(target_dir, current_data)
            if force:
                after_sig = asset_list.chapter_signature(current_data, current_chapter)
                last_impact = asset_list.change_impact(
                    target_dir, current_chapter, chapter_before_sig, after_sig, revision)

            ctx.emit(
                "progress",
                {
                    "stage": "asset_extract",
                    "message": f"第 {current_chapter} 章清单已合并，正在生成资产提示词...",
                    "chapter": current_chapter,
                },
            )
            prompt_counts, prompt_notes = await _fill_prompts(
                target_dir, current_chapter, current_data, force=force)
            total_prompt_counts["ok"] += prompt_counts.get("ok", 0)
            total_prompt_counts["failed"] += prompt_counts.get("failed", 0)
            notes.extend(f"[第 {current_chapter} 章] {note}" for note in prompt_notes)

            raw_views = asset_list.list_item_views(target_dir, current_data, current_chapter)
            enriched_items = [_enrich_item_view(target_dir, v) for v in raw_views]

            chapter_chars = len([i for i in enriched_items if i.get("kind") == "character"])
            chapter_scenes = len([i for i in enriched_items if i.get("kind") == "scene"])
            chapter_props = len([i for i in enriched_items if i.get("kind") == "prop"])
            total_extracted_summary["characters"] = max(total_extracted_summary["characters"], chapter_chars)
            total_extracted_summary["scenes"] = max(total_extracted_summary["scenes"], chapter_scenes)
            total_extracted_summary["props"] = max(total_extracted_summary["props"], chapter_props)

            all_chapters_data.append({"chapter": current_chapter, "items": enriched_items})
            succeeded_count += 1
            ctx.progress(
                idx / max(1, len(chapter_list)),
                f"第 {current_chapter} 章资产清单与提示词已写入",
                stage="asset_extract",
                chapter=current_chapter,
            )

            chapter_elapsed = int((time.time() - t0) * 1000)
            ctx.emit(
                "request_finished",
                {"stage": "asset_extract", "ok": True, "elapsed_ms": chapter_elapsed,
                 "chapter": current_chapter},
            )

        if force and removed_items_all:
            notes.extend(_prune_removed_assets(target_dir, removed_items_all, current_data))

        if is_multi:
            done_payload: Dict[str, Any] = {
                "payload": {
                    "chapters": all_chapters_data,
                    "summary": {
                        "characters": total_extracted_summary["characters"],
                        "scenes": total_extracted_summary["scenes"],
                        "props": total_extracted_summary["props"],
                        "succeeded": succeeded_count,
                        "failed": failed_count,
                        "prompts": total_prompt_counts,
                    },
                    "cancelled": False,
                },
                "degraded": is_degraded,
                "degraded_reason": degraded_reason if is_degraded else "",
            }
        else:
            final_items = all_chapters_data[0]["items"] if all_chapters_data else []
            done_payload = {
                "payload": {
                    "ok": succeeded_count > 0,
                    "chapter": chapter,
                    "locked": all(i.get("locked") for i in final_items) if final_items else False,
                    "revision": current_data.get("revision", 1),
                    "migrated": migrated,
                    "degraded": is_degraded,
                    "degraded_reason": degraded_reason,
                    "items": final_items,
                    "notes": notes,
                    "count": len(final_items),
                    "locked_count": sum(1 for i in final_items if i.get("locked")),
                    "prompts": total_prompt_counts,
                    "prompts_pending": sum(1 for i in final_items if i.get("prompt_status") != "ready"),
                    "impact": last_impact,
                    "extracted": {
                        "characters": len(merged.get("characters", [])),
                        "scenes": len(merged.get("scenes", [])),
                        "props": len(merged.get("props", [])),
                    },
                },
                "degraded": is_degraded,
                "degraded_reason": degraded_reason if is_degraded else "",
            }

        ledger_result = {
            "ok": succeeded_count > 0 and failed_count == 0,
            "chapter": chapter,
            "chapters": chapter_list,
            "succeeded": succeeded_count,
            "failed": failed_count,
            "prompts": total_prompt_counts,
            "items": sum(len(entry.get("items") or []) for entry in all_chapters_data),
            "degraded": is_degraded,
            "degraded_reason": degraded_reason if is_degraded else "",
        }
        return ctx.finish(done_payload, result=ledger_result)
    except _Cancelled:
        # 停止键不是失败：把已经完成的章原样交回（与旧 SSE 的 cancelled 语义一致），
        # 页面据此保留已提取的资产，而不是把整块清空。
        partial: Dict[str, Any] = {
            "payload": {
                "chapters": all_chapters_data,
                "summary": {
                    "characters": total_extracted_summary["characters"],
                    "scenes": total_extracted_summary["scenes"],
                    "props": total_extracted_summary["props"],
                    "succeeded": succeeded_count,
                    "failed": failed_count,
                    "prompts": total_prompt_counts,
                },
                "cancelled": True,
            }
        }
        if not is_multi:
            partial = {"payload": {
                "ok": succeeded_count > 0,
                "chapter": chapter,
                "items": all_chapters_data[0]["items"] if all_chapters_data else [],
                "notes": notes + ["任务已取消"],
                "cancelled": True,
                "count": len(all_chapters_data[0]["items"]) if all_chapters_data else 0,
                "locked_count": 0,
                "prompts": total_prompt_counts,
                "prompts_pending": 0,
                "impact": last_impact,
                "extracted": {
                    "characters": len(merged.get("characters", [])),
                    "scenes": len(merged.get("scenes", [])),
                    "props": len(merged.get("props", [])),
                },
            }}
        ctx.cancel_with(partial)
        return {"ok": False, "cancelled": True}
    except Exception as exc:
        logger.exception("资产提取任务异常中断: %s", exc)
        error = str(exc).strip() or type(exc).__name__
        return ctx.fail(
            error,
            stage="asset_extract",
            chapter=chapter,
            chapters=chapter_list,
        )


class _Cancelled(Exception):
    """Internal signal: the job's cancel flag flipped mid-stream."""
