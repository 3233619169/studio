#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""studio_core/asset_ops.py — registry 与 media 跨域编排（split / merge-cast）。

锁顺序规范（§14）：严格先获取/释放 `registry` 锁，再获取/释放 `media` 锁；绝不嵌套持锁。
`apply_merge_cast` 对所有 `slot_eligible` role（包括 appearance、state_view、full_body_proportion、
three_quarter、back、side、first_frame、last_frame、location、location_reverse、location_high、
prop_form、crowd_uniform）统一置 `stale` 并清 `hero_media_id`，失败时保留 `merge_media_pending` 由 AR7 阻断。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from studio_core import asset_media, asset_store, fsio


def apply_split(
    project: str,
    expected_revision: int,
    source_entity_id: str,
    new_canonical: str,
    look_uids: Sequence[str],
    *,
    plan_hash: Optional[str] = None,
    actor: str = "ops",
) -> Dict[str, Any]:
    """执行跨身份拆分：先写 registry（new identity + base + 克隆 looks），再在 media 锁克隆视觉指针。"""
    split_res = asset_store.apply_split_plan(
        project,
        expected_revision=expected_revision,
        source_entity_id=source_entity_id,
        new_canonical=new_canonical,
        look_uids=look_uids,
        plan_hash=plan_hash,
        actor=actor,
    )
    clone_map = dict(split_res.get("clone_map") or {})
    media_key = f"split:{split_res['plan_hash']}" if split_res.get("plan_hash") else None
    cloned_media = asset_media.clone_pointers(
        project,
        clone_map,
        idempotency_key=media_key,
        actor=actor,
    )
    return {
        **split_res,
        "cloned_media": cloned_media,
    }


def apply_merge_cast(
    project: str,
    merge_id: str,
    target_look_uids: Optional[Sequence[str]] = None,
    *,
    actor: str = "ops",
) -> Dict[str, Any]:
    """完成换角媒体失效与 pending 清理；媒体失效若抛错则保留 `merge_media_pending` 让 AR7 持续阻断。"""
    reg = asset_store.load_registry(project, strict=True)
    pending = next((p for p in reg.merge_media_pending if p.merge_id == merge_id), None)
    if pending is None:
        return {
            "merge_id": merge_id,
            "target_look_uids": list(target_look_uids or ()),
            "invalidated": [],
            "pending_cleared": False,
            "idempotent": True,
        }

    uids = list(target_look_uids) if target_look_uids is not None else list(pending.target_look_uids)
    media_res = asset_media.invalidate_for_cast_change(
        project,
        uids,
        merge_id=merge_id,
        actor=actor,
    )
    cleared = asset_store.clear_merge_media_pending(project, merge_id, actor=actor)
    return {
        "merge_id": merge_id,
        "target_look_uids": uids,
        "invalidated": media_res.get("invalidated", []),
        "media_revision": media_res.get("media_revision"),
        "pending_cleared": cleared,
        "idempotent": bool(media_res.get("idempotent")),
    }


def apply_merge(
    project: str,
    expected_revision: int,
    source_entity_id: str,
    target_entity_id: str,
    cast_choice: str = "target",
    *,
    plan_hash: Optional[str] = None,
    actor: str = "ops",
) -> Dict[str, Any]:
    """执行合并：`cast_choice=target` 不动媒体；`cast_choice=source` 写入 pending 后失效 target 全量 slot_eligible 媒体。"""
    if plan_hash:
        for ev in reversed(asset_store.read_events(project)):
            if ev.get("type") == "identity.merge" and (ev.get("payload") or {}).get("plan_hash") == plan_hash:
                cur = asset_store.load_registry(project, strict=True)
                cached = dict(ev.get("payload") or {})
                cast_res: Optional[Dict[str, Any]] = None
                if cached.get("cast_choice") == "source" and cached.get("merge_id"):
                    cast_res = apply_merge_cast(
                        project,
                        cached["merge_id"],
                        target_look_uids=cached.get("target_orig_look_uids"),
                        actor=actor,
                    )
                return {"revision": cur.revision, "idempotent": True, **cached, "cast_invalidation": cast_res}

    merge_res = asset_store.apply_merge_plan(
        project,
        expected_revision=expected_revision,
        source_entity_id=source_entity_id,
        target_entity_id=target_entity_id,
        cast_choice=cast_choice,
        actor=actor,
    )
    cast_res = None
    if cast_choice == "source" and merge_res.get("merge_id"):
        cast_res = apply_merge_cast(
            project,
            merge_res["merge_id"],
            target_look_uids=merge_res.get("target_orig_look_uids"),
            actor=actor,
        )
    return {**merge_res, "idempotent": False, "cast_invalidation": cast_res}
