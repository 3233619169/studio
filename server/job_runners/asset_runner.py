# -*- coding: utf-8 -*-
"""Asset extraction runner (migrated from ``/api/assets/list/extract``).

Rule extraction + model extraction + prompt filling + pruning keep their exact
order and messages; event names match the old SSE contract so the existing
``novelFlow`` reducer can consume ledger frames unchanged.
"""

from __future__ import annotations

import inspect
import json
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from server.job_runners.base import JobContext, register_handler

logger = logging.getLogger("studio.runner.assets")


@register_handler("asset_extract")
async def run_asset_extract(ctx: JobContext) -> Dict[str, Any]:
    from server.core.provider_router import ProviderRouter
    from server.core.prompt_registry import prompt_registry
    from server.core.structured_llm import build_text_agent, run_agent_stream
    from server.services import asset_service
    from server.state import get_active_project_dir
    from studio_core import asset_extract, asset_list, asset_migrate, asset_render, asset_store, llm_trace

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
    updated_at = ""
    effort: Optional[str] = None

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

            # 双通道提取源：原著全文优先（不分段截断），剧本作为规则提取与补白上下文
            sources = asset_service.load_extraction_sources(target_dir, current_chapter)
            script_content = sources["script"]
            novel_content = sources["novel"]
            primary_text = novel_content or script_content
            if not primary_text:
                err_text = f"第 {current_chapter} 章原著切片与剧本均未生成，请先导入原著或生成本章剧本"
                ctx.emit("error", {"stage": "asset_extract", "error": err_text, "chapter": current_chapter})
                failed_count += 1
                continue

            chapter_before_sig = asset_list.chapter_signature(current_data, current_chapter)

            registry_snapshot = asset_store.load_registry(target_dir, strict=False)
            known_entities = asset_store.known_entity_index(registry_snapshot)
            known_scene_lines: List[str] = []
            known_prop_lines: List[str] = []
            for ident in registry_snapshot.identities.values():
                if ident.status != "active" or ident.merged_into:
                    continue
                aliases = [
                    n.text for n in ident.names
                    if n.kind != "canonical" and n.text != ident.canonical_name
                ]
                label = ident.base_code + " " + ident.canonical_name + (
                    "（别名：%s）" % "、".join(aliases[:4]) if aliases else ""
                )
                if ident.kind == "scene":
                    known_scene_lines.append(label)
                elif ident.kind == "prop":
                    known_prop_lines.append(label)
            # 已建档角色名表（canonical_name + aliases）：帮助模型把「小李/黑衣人/他」
            # 正确归属到已有角色，或识别出需要保留的体征归属
            roster_lines: List[str] = []
            hint_name_pool: List[str] = []
            for ident in registry_snapshot.identities.values():
                if ident.kind != "character" or ident.status != "active" or ident.merged_into:
                    continue
                aliases = [
                    n.text for n in ident.names
                    if n.kind != "canonical" and n.text != ident.canonical_name
                ]
                roster_lines.append(
                    ident.canonical_name + ("（别名：%s）" % "、".join(aliases[:4]) if aliases else "")
                )
                hint_name_pool.append(ident.canonical_name)
                hint_name_pool.extend(n.text for n in ident.names if n.text)
            org_lines: List[str] = []
            for org in registry_snapshot.organizations.values():
                org_lines.append(json.dumps(org.model_dump(mode="json"), ensure_ascii=False))
            org_context = "\n".join(org_lines) if org_lines else "暂无"

            rule_assets = asset_extract.extract_rule_assets(script_content, current_chapter, known_entities)

            model_assets: Dict[str, Any] = {"characters": [], "scenes": [], "props": [], "organizations": []}

            try:
                router_inst = ProviderRouter(project_dir=target_dir)
                effort = str(getattr(router_inst.cfg, "script_reasoning_effort", "") or "").strip() or None

                def _validate_extract_json(raw_text: str) -> Tuple[bool, List[str]]:
                    obj = asset_service.extract_json_object(raw_text)
                    if obj is None:
                        return False, ["输出中未找到合法的 JSON 对象，请严格按规范只输出 JSON"]
                    try:
                        parsed = asset_extract.ExtractedAssetBatchSchema.model_validate(obj)
                    except Exception as exc:
                        return False, [str(exc)]
                    _validate_extract_json.parsed = parsed.model_dump(mode="json")
                    return True, []

                _validate_extract_json.parsed = None

                agent = build_text_agent(
                    router_inst.cfg,
                    validate_fn=_validate_extract_json,
                    output_schema=asset_extract.ExtractedAssetBatchSchema,
                    trace_stage="asset_extract",
                    reasoning_effort=effort,
                )

                system_prompt, _ = prompt_registry.render_prompt(
                    "asset_extract_chapter", {}, project_dir=target_dir,
                )

                chunks = asset_extract.split_extraction_chunks(primary_text)
                chunk_results: List[Dict[str, Any]] = []
                total_chunks = max(1, len(chunks))
                hint_name_pool_sorted = sorted(set(hint_name_pool), key=len, reverse=True)
                prop_names = [
                    ident.canonical_name for ident in registry_snapshot.identities.values()
                    if ident.kind == "prop" and ident.status == "active" and not ident.merged_into
                ]
                script_context = "\n".join(
                    line.strip() for line in script_content.splitlines()
                    if asset_extract.check_script.SCENE_RE.match(line)
                    or any(name and name in line for name in prop_names)
                ) or "无"
                for chunk_idx, chunk_text in enumerate(chunks or [primary_text], 1):
                    ctx.heartbeat(
                        f"正在提取第 {current_chapter} 章特征（分块 {chunk_idx}/{total_chunks}）",
                        force=True,
                    )
                    ctx.emit(
                        "progress",
                        {
                            "stage": "asset_extract",
                            "message": f"正在提取第 {current_chapter} 章特征（分块 {chunk_idx}/{total_chunks}）...",
                            "chapter": current_chapter,
                        },
                    )
                    chunk_hints = asset_extract.scan_trait_hints(chunk_text, hint_name_pool_sorted)
                    hint_lines = [
                        "- [关键词:%s] %s%s" % (
                            h["keyword"], h["evidence"],
                            ("（提到：%s）" % "、".join(h["names"][:3])) if h["names"] else "",
                        )
                        for h in chunk_hints[:40]
                    ]
                    hints_block = "\n".join(hint_lines) if hint_lines else "无"
                    _system, user_prompt = prompt_registry.render_prompt(
                        "asset_extract_chapter",
                        {
                            "chapter": current_chapter,
                            "chunk_index": chunk_idx,
                            "chunk_total": total_chunks,
                            "chunk_text": chunk_text,
                            "script_context": script_context,
                            "known_characters": "\n".join(roster_lines) if roster_lines else "暂无",
                            "known_scenes": "\n".join(known_scene_lines) if known_scene_lines else "暂无",
                            "known_props": "\n".join(known_prop_lines) if known_prop_lines else "暂无",
                            "organization_context": org_context,
                            "hints_block": hints_block,
                        },
                        project_dir=target_dir,
                    )

                    async for kind, chunk in run_agent_stream(agent, system_prompt, user_prompt):
                        ctx.heartbeat("资产提取流式输出中", force=True)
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

                    chunk_results.append(
                        _validate_extract_json.parsed
                        or {"characters": [], "scenes": [], "props": [], "organizations": []}
                    )

                if total_chunks > 1:
                    model_assets = asset_extract.merge_chunk_extractions(chunk_results)
                elif chunk_results:
                    model_assets = chunk_results[0]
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
            pending_proposals = list(applied.get("pending_proposals") or [])
            if pending_proposals:
                upsert_res = asset_store.upsert_proposals(
                    target_dir,
                    int(applied.get("revision") or 0),
                    pending_proposals,
                )
                applied["revision"] = int(upsert_res.revision)
                conflict_msg = (
                    f"发现 {len(pending_proposals)} 条疑似重名/泛指称谓冲突，"
                    "请在资产提案队列确认是否合并或标记不同人"
                )
                ctx.progress(
                    0.62,
                    conflict_msg,
                    stage="assets",
                    chapter=current_chapter,
                    phase="extract",
                )
                notes.append(conflict_msg)
            current_data = asset_list._project_registry(target_dir)
            revision = int(applied.get("revision") or 0)
            chapter_notes = list(applied.get("notes") or [])
            if force and applied.get("removed"):
                notes.append("第 %d 章重新提取：已清除旧资产 %d 条"
                             % (current_chapter, len(applied["removed"])))
            removed_items_all.extend(applied.get("removed") or [])
            notes.extend(chapter_notes)
            if force:
                after_sig = asset_list.chapter_signature(current_data, current_chapter)
                last_impact = asset_list.change_impact(
                    target_dir, current_chapter, chapter_before_sig, after_sig, revision)

            ctx.progress(
                0.65,
                f"第 {current_chapter} 章清单已写回，正在生成资产提示词...",
                stage="assets",
                chapter=current_chapter,
                phase="prompt",
            )

            def _forward_prompt_event(kind: str, payload: Any) -> None:
                if kind == "thinking" and isinstance(payload, str) and payload:
                    ctx.emit_delta(
                        "thinking", payload,
                        chapter=current_chapter, phase="prompt",
                    )
                elif kind == "progress":
                    body = payload if isinstance(payload, dict) else {}
                    msg = body.get("message") or body.get("msg") or ""
                    prog = body.get("progress") or 0.7
                    ctx.progress(
                        float(prog), msg,
                        stage="assets", chapter=current_chapter, phase="prompt",
                    )
                elif kind == "heartbeat":
                    msg = payload.get("message") if isinstance(payload, dict) else payload
                    ctx.heartbeat(str(msg or ""), force=True)

            fill_kwargs: Dict[str, Any] = {}
            if "on_event" in inspect.signature(asset_service.fill_prompts).parameters:
                fill_kwargs = {"on_event": _forward_prompt_event, "reasoning_effort": effort}
            prompt_counts, prompt_notes = await asset_service.fill_prompts(
                target_dir, current_chapter, current_data, force=force, **fill_kwargs)
            updated_registry = asset_store.load_registry(target_dir, strict=False)
            current_data = asset_list._project_registry(target_dir)
            for projection_kind in ("character", "scene", "prop", "group", "costume"):
                asset_render.render_prompt_md(
                    target_dir, projection_kind, registry=updated_registry, write=True,
                )
            asset_render.render_wiring_projection(target_dir, registry=updated_registry, write=True)
            updated_at = asset_store._now_iso()
            ctx.progress(
                0.85,
                f"第 {current_chapter} 章资产提示词补全完成",
                stage="assets",
                chapter=current_chapter,
                phase="prompt",
            )
            total_prompt_counts["ok"] += prompt_counts.get("ok", 0)
            total_prompt_counts["failed"] += prompt_counts.get("failed", 0)
            notes.extend(f"[第 {current_chapter} 章] {note}" for note in prompt_notes)

            raw_views = asset_list.list_item_views(target_dir, current_data, current_chapter)
            enriched_items = [asset_service.enrich_item_view(target_dir, v) for v in raw_views]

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
            notes.extend(asset_service.prune_removed_assets(target_dir, removed_items_all, current_data))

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
                    "updated_at": updated_at,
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
                    "updated_at": updated_at,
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
            "updated_at": updated_at,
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
