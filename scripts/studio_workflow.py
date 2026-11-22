# no-self-test：库文件，工作流状态无独立 CLI；判据由 tests/test_studio_workflow.py 覆盖
"""Durable single-chain Studio workflow.

唯一链路：原著 → 分集 → 正式剧本（script-drafts）→ 逐镜稿（scripts）
→ 分镜模型（model）→ 提示词（prompts）。

审核/审批状态机已废除：不存在 approved-scripts、不存在 approve/reopen、
也不存在“剧本待审核”阶段。这里只回答“这一集走到链路哪一步、是否过期、
当前有没有生成任务”。
"""

import hashlib
import json
import os
import threading
import time
from contextlib import contextmanager

import drama_core as core

_LOCK = threading.RLock()


@contextmanager
def transaction():
    # 状态与产物编辑不能与生成任务收尾互相穿插。
    with _LOCK:
        yield


def _path(project, ep):
    return os.path.join(project, ".studio", "workflow", "ep-%03d.json" % int(ep))


def _text(path):
    try:
        return core.read(path)
    except OSError:
        return ""


def _json(path):
    text = _text(path)
    if not text.strip():
        return {}
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        # 损坏的工作流记录不能被当成“从未开始”。
        return {"invalid": True}
    return value if isinstance(value, dict) else {"invalid": True}


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _write(project, ep, record):
    record["updated_at"] = time.time()
    core.write_atomic(_path(project, ep), json.dumps(record, ensure_ascii=False, indent=2) + "\n")


def draft_path(project, ep):
    return os.path.join(project, ".studio", "script-drafts", "ep-%03d.md" % int(ep))


def final_path(project, ep):
    return os.path.join(project, "scripts", "ep-%03d.md" % int(ep))


def model_path(project, ep):
    return os.path.join(project, "model", "ep-%03d.json" % int(ep))


def prompts_path(project, ep):
    return os.path.join(project, "prompts", "ep-%03d.md" % int(ep))


def context_hash(project, ep):
    # 原著、分集计划、视觉设置变化会让当前产物过期；只读，不写盘。
    source = _text(os.path.join(project, "00-原著全文.txt")) or _text(os.path.join(project, "00-原著章节.md"))
    plan = _json(os.path.join(project, "episode_plan.json"))
    item = next((x for x in plan.get("episodes", []) if int(x.get("ep", 0)) == int(ep)), {})
    meta = _json(os.path.join(project, "drama_meta.json"))
    value = {"source": source, "plan_id": plan.get("plan_id"), "revision": plan.get("revision"),
             "item": item, "visual": {k: meta.get(k) for k in ("style_base", "style_group", "seam_strategy")}}
    return _hash(json.dumps(value, ensure_ascii=False, sort_keys=True))


def snapshot(project, ep):
    with _LOCK:
        record = _json(_path(project, ep))
        draft = _text(draft_path(project, ep))
        final = _text(final_path(project, ep))
        model = _text(model_path(project, ep))
        prompts = _text(prompts_path(project, ep))
        source = _text(os.path.join(project, "00-原著全文.txt")) or _text(os.path.join(project, "00-原著章节.md"))
        current_context = context_hash(project, ep)
        generated = record.get("generated") or {}

        has_draft = bool(draft.strip())
        has_final = bool(final.strip())
        has_model = bool(model.strip())
        has_prompts = bool(prompts.strip())
        has_artifacts = has_final or has_model or has_prompts

        # 老项目只有逐镜稿/模型/提示词、没有 script-drafts：保留只读迁移口径，
        # 不让历史项目在状态页突然变成“从未开始”；一旦重新生成剧本就走新链路。
        # snapshot 是只读查询，不在这里补写 workflow 文件。
        legacy = bool(has_artifacts and not has_draft)

        # 新链路只认“四件产物都来自同一版正式剧本”：draft / final / model 三个哈希
        # 与收尾时记录的一致；提示词存在即视为已完成。
        generated_draft_hash = generated.get("draft_hash") or ""
        generated_final_hash = generated.get("final_hash") or ""
        generated_model_hash = generated.get("model_hash") or ""
        generated_context = generated.get("context_hash") or current_context
        chain_bound = bool(
            has_draft and has_final and has_model
            and generated_draft_hash and generated_final_hash and generated_model_hash
            and generated_draft_hash == _hash(draft)
            and generated_final_hash == _hash(final)
            and generated_model_hash == _hash(model)
            and generated_context == current_context
        )
        production_ready = bool(legacy or (chain_bound and has_prompts))
        storyboard_ready = bool(legacy or has_final and has_model)
        stale = bool(has_artifacts and not (legacy or chain_bound))

        task = dict(record.get("task") or {})
        if task.get("status") == "running" and task.get("pid") != os.getpid():
            task.update(status="interrupted", message="服务已重启，请检查结果后重试")
        running = task.get("status") == "running"

        if production_ready:
            stage = 4
        elif storyboard_ready:
            stage = 3
        elif has_draft:
            stage = 2
        elif source.strip():
            stage = 1
        else:
            stage = 0

        if running and task.get("kind") == "script":
            state = "script_generating"
        elif running and task.get("kind") == "storyboard":
            state = "storyboard_generating"
        elif production_ready:
            state = "production_ready"
        elif storyboard_ready:
            state = "storyboard_ready"
        elif has_draft:
            state = "script_ready"
        elif source.strip():
            state = "source_ready"
        else:
            state = "source_missing"

        labels = {
            "script_generating": "剧本生成中",
            "storyboard_generating": "分镜生成中",
            "production_ready": "分镜与视频制作",
            "storyboard_ready": "分镜已生成，待编译提示词" if not has_prompts else "分镜已生成",
            "script_ready": "剧本已生成，待出分镜",
            "source_ready": "待生成剧本",
            "source_missing": "待导入原著",
        }
        if running:
            reason = "当前集正在生成，请等待完成或取消"
        elif stale:
            reason = "剧本或逐镜稿已变化，下游分镜已过期，请重新生成分镜"
        elif not has_draft and legacy:
            reason = ""
        elif not has_draft:
            reason = "请先生成并保存剧本"
        elif not has_final:
            reason = "剧本已就绪，可以生成分镜"
        elif not has_prompts:
            reason = "分镜稿已生成，请编译提示词"
        else:
            reason = ""

        actions = []
        if not running:
            if stage == 0 or stage == 1:
                actions = ["plan", "generate_script"]
            elif stage == 2:
                actions = ["edit_script", "generate_storyboard"]
            elif stage == 3:
                actions = ["compile_prompts", "regenerate_storyboard"]
            elif stage == 4:
                actions = ["view_production", "generate_video"]

        return {
            "episode": int(ep),
            "stage": stage,
            "state": state,
            "label": labels[state],
            "has_source": bool(source.strip()),
            "has_draft": has_draft,
            "has_final": has_final,
            "has_model": has_model,
            "has_prompts": has_prompts,
            "production_ready": production_ready,
            "storyboard_ready": storyboard_ready,
            "stale": stale,
            "legacy": legacy,
            "allowed_actions": actions,
            "reason": reason,
            "script_hash": _hash(draft) if has_draft else "",
            "task": task or None,
        }


def begin(project, ep, kind):
    with _LOCK:
        state = snapshot(project, ep)
        if state["task"] and state["task"].get("status") == "running":
            raise ValueError("当前集已有生成任务，请勿重复提交")
        record = _json(_path(project, ep))
        record.pop("legacy_baseline", None)
        record["task"] = {"kind": kind, "status": "running", "pid": os.getpid(), "started_at": time.time()}
        _write(project, ep, record)


def finish(project, ep, success=False, cancelled=False):
    with _LOCK:
        record = _json(_path(project, ep))
        if not record.get("task"):
            return
        kind = record["task"]["kind"]
        if success and kind == "storyboard":
            # 记录这一版分镜是从哪一版正式剧本拆出来的：剧本再改，snapshot 立刻
            # 判 stale；逐镜稿/模型被手改，也同样对不上。
            record["generated"] = {
                "draft_hash": _hash(_text(draft_path(project, ep))),
                "final_hash": _hash(_text(final_path(project, ep))),
                "model_hash": _hash(_text(model_path(project, ep))),
                "context_hash": context_hash(project, ep),
            }
        record["task"].update(status="completed" if success else "cancelled" if cancelled else "failed",
                              finished_at=time.time())
        _write(project, ep, record)
