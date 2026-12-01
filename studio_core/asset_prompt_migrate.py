"""资产提示词迁移 / 审计 API（Prompt Kernel v2）。

运行时与运维脚本共用 ``audit_project`` / ``rebuild_project`` / ``sync_h3_subjects``；
本模块不提供命令行入口，避免 Web 运行路径加载 ``argparse``。

设计原则：
- 真源仍是 `assets/.asset_list.json`；本模块只把「事实」编译成 `PromptLocks`。
- 默认只读；``rebuild_project(..., apply=True)`` 才走 `asset_store.mutate` 一次原子提交，并重投影四类提示词 MD。
- 缺事实的资产照样编译草稿，但 `needs_facts` 会记录缺口，门禁可据此拦「假绿」。
"""
from __future__ import annotations

import hashlib
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from . import asset_facts, asset_prompt_kernel as kernel, asset_render, asset_store
from .asset_facts import AssetFacts, COSTUME_ITEMS, FACE_ITEMS, FACE_MARKERS
from .contracts import PromptLocks, UpdateIdentityOp

KIND_FILES = {
    "character": "人物提示词.md",
    "scene": "场景提示词.md",
    "prop": "道具提示词.md",
    "group": "群像提示词.md",
}
PLACEHOLDER_RE = re.compile(r"(TODO|待补|唯一识别点：\s*[；;]|唯一识别点\(必填\)：\s*[；;]|\{\{|\}\})")


def _sha(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()[:16]


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _project(path: str | os.PathLike[str]) -> str:
    return str(Path(path).resolve())


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def load_style(project: str) -> tuple[str, str]:
    """从 `03-画风锁.md` 取代码围栏里的中文画风句与英文 STYLE 块。"""
    raw = _read(Path(project) / "03-画风锁.md")
    zh = ""
    en = ""
    for block in re.findall(r"```(?:text)?\s*(.*?)```", raw, flags=re.S):
        text = block.strip()
        if not text:
            continue
        if text.upper().startswith("STYLE") or "STYLE:" in text.upper():
            en = text
        elif not zh:
            zh = text
    if not zh:
        # 退化：取「资产图画风句」后的第一段非标题文本
        m = re.search(r"资产图画风句[^\n]*\n+([^\n#][^\n]+)", raw)
        zh = (m.group(1).strip() if m else raw.strip().splitlines()[0] if raw.strip() else "")
    return zh, en


def _fact_items(facts: AssetFacts, keys: Iterable[str]) -> List[str]:
    return [facts.get(k) for k in keys if facts.get(k)]


def _face_lines(facts: AssetFacts) -> str:
    lines: List[str] = []
    for idx, (key, label, _visible, _desc) in enumerate(FACE_ITEMS):
        text = facts.get(key) or "待补"
        lines.append(f"{FACE_MARKERS[idx]} {label}：{text}")
    return "\n".join(lines)


def _costume_lines(facts: AssetFacts) -> str:
    lines: List[str] = []
    markers = "①②③④⑤⑥"
    for idx, (key, label) in enumerate(COSTUME_ITEMS):
        text = facts.get(key) or "待补"
        lines.append(f"{markers[idx]} {label}：{text}")
    return "\n".join(lines)


def _group_card(facts: AssetFacts) -> str:
    uniform = facts.get("uniform") or facts.design_text or "灰褐色粗布简陋灰衣，无纹饰"
    count = facts.group_count
    band = f"同框 {count}~{count + 2} 人，最多 10 人" if count else "同框 3~5 人，最多 10 人"
    return "\n".join([
        f"① 统一制式：{uniform}",
        "② 年龄性别构成：少年男性为主",
        "③ 体态身高带：165~175cm，偏瘦（暂定，待原著确认）",
        "④ 可辨识度分级：B 级（无个体脸）",
        f"⑤ 数量与密度基准：{band}",
        "⑥ 场景绑定：随章节场景切换",
        "⑦ 状态轨迹：无状态变化",
    ])


def _scene_english_fallback(facts: AssetFacts) -> str:
    return "A cinematic environment with a clear central axis, readable floor and background layers, natural materials, and atmospheric depth."


def _anchor_lines(facts: AssetFacts) -> str:
    lines: List[str] = []
    if facts.get("age"):
        lines.append(f"年龄锚：{facts.get('age')} 岁")
    if facts.get("height_cm") or facts.get("height"):
        height = facts.get("height_cm") or facts.get("height")
        ratio = facts.get("head_ratio") or facts.get("proportion") or "未知"
        try:
            ratio = f"{float(ratio):g}"
        except (TypeError, ValueError):
            pass
        build = facts.get("build") or ""
        lines.append(f"体型锚：身高约 {height}cm，头身比 {ratio}，{build}".rstrip("，"))
    if facts.get("hair"):
        lines.append(f"发型锚：{facts.get('hair')}")
    return "\n".join(lines)


def _scene_face_block(facts: AssetFacts, old_face: str = "") -> str:
    old_match = re.search(r"原文依据[：:]\s*([^\n]+)", old_face or "")
    evidence = old_match.group(1).strip() if old_match else (facts.extra.get("原文依据") or facts.design_text[:160])
    scale = facts.get("scale") or ""
    scale = re.sub(r"[，,；;]?\s*人在[^，,；;。]*?(?:占|约)[^，,；;。]*", "", scale)
    rows = [
        ("坐标系", facts.get("coord")),
        ("尺度参照", scale),
        ("地面", facts.get("ground")),
        ("空气介质", facts.get("medium")),
        ("固定物件", facts.get("fixed_objects")),
    ]
    lines = [f"原文依据：{evidence}" if evidence else "原文依据：待补"]
    detail = "；".join(f"{label}：{text or '待补'}" for label, text in rows)
    lines.append(f"母版五件事：{detail}")
    return "\n".join(lines)


def _prop_face(facts: AssetFacts, old_face: str = "") -> str:
    old_match = re.search(r"原文依据[：:]\s*([^\n]+)", old_face or "")
    evidence = old_match.group(1).strip() if old_match else ""
    return f"原文依据：{evidence}" if evidence else ""


def _prop_detail(facts: AssetFacts) -> str:
    rows = [
        ("材质/颜色", facts.get("material")),
        ("尺寸参照", facts.get("size")),
        ("磨损状态", facts.get("wear")),
        ("唯一识别点（必填）", facts.get("unique")),
    ]
    return "\n".join(f"- {label}：{text or '待补'}" for label, text in rows)


def _sanitize_scene_english(text: str) -> str:
    """英文空间锁去「可读文字」；这是 H3 主体定义的上游。"""
    text = str(text or "").strip()
    if not text:
        return ""
    text = re.sub(r",?\s*with (?:the )?floating text[^,;.]*", "", text, flags=re.I)
    text = re.sub(r",?\s*with (?:the )?(?:readable|carved) (?:text|words|inscription)[^,;.]*", "", text, flags=re.I)
    text = re.sub(r"floating text[^,;.]*", "abstract golden sigils", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip(" ,;.")


def _view_map(packs: Dict[str, kernel.PromptPack], roles: Iterable[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for role in roles:
        pack = packs.get(role)
        if pack:
            out[role] = pack.text
    return out


def build_failed_locks(old: PromptLocks, error: Exception, *, profile: str = "generic", kind: str = "") -> PromptLocks:
    """编译异常快照：保留事实字段，清除未验证输出，并持久化可门禁的失败结论。"""
    locks = old.model_copy(deep=True)
    locks.prompt_version = "kernel-v2"
    locks.prompt_profile = profile
    locks.compile_status = "failed"
    message = f"{type(error).__name__}: {error}"
    locks.compile_error = message
    locks.issues = [f"compile: {message}"]
    locks.needs_facts = [f"编译失败：{message}"]
    locks.fact_status = "script"
    locks.master_prompt = ""
    locks.four_panel_prompt = ""
    locks.view_prompts = {}
    locks.prompt_hash = ""
    locks.facts_digest = ""
    if kind != "character":
        locks.outfit_form = ""
    locks.updated_at = _now()
    return locks


def compile_identity_locks(
    registry: Any,
    ident: Any,
    old: PromptLocks,
    *,
    style_zh: str = "",
    style_en: str = "",
    profile: str = "generic",
) -> PromptLocks:
    facts = asset_facts.resolve_facts(registry, ident, style_zh=style_zh, style_en=style_en)
    packs = kernel.compile_all(facts, profile=profile)
    return build_locks(facts, packs, old, profile=profile)


def build_locks(facts: AssetFacts, packs: Dict[str, kernel.PromptPack], old: PromptLocks, *, profile: str = "generic") -> PromptLocks:
    """把事实编译结果落成 `PromptLocks`；保留旧英文锁与画风无关字段。"""
    expected_roles = set(kernel.ROLE_SETS.get(facts.kind, ()))
    if set(packs) != expected_roles:
        raise ValueError(f"编译角色不完整：expected={sorted(expected_roles)}, actual={sorted(packs)}")
    locks = old.model_copy(deep=True)
    locks.prompt_version = "kernel-v2"
    locks.prompt_profile = profile
    locks.facts_digest = _sha(json.dumps(facts.to_json(), ensure_ascii=False, sort_keys=True))
    summary = kernel.compilation_summary(facts, packs)
    for key, value in summary.items():
        setattr(locks, key, value)
    if locks.needs_facts:
        locks.fact_status = "script"
    texts: List[str] = []

    if facts.kind == "character":
        locks.hair = _anchor_lines(facts) or locks.hair
        locks.body = ""  # 防止 asset_render 先输出 hair 再输出 body 造成重复行
        locks.face = _face_lines(facts) or locks.face
        locks.outfit_form = _costume_lines(facts) or locks.outfit_form
        locks.master_prompt = packs["appearance"].text
        locks.four_panel_prompt = packs["master_sheet"].text
        locks.view_prompts = _view_map(
            packs, ("appearance", "full_body_proportion", "three_quarter", "side", "back", "state_view", "master_sheet")
        )
        # 显式「本章状态」提示词优先于确定性状态句；否则用户手写的战损/情绪状态会被覆盖
        old_state = str((old.view_prompts or {}).get("state_view") or "")
        if old_state and any(k in old_state for k in ("本章", "战损", "自定义", "当前状态")):
            locks.view_prompts["state_view"] = old_state
        texts = [locks.master_prompt, locks.four_panel_prompt, *locks.view_prompts.values()]
    elif facts.kind == "scene":
        locks.face = _scene_face_block(facts, locks.face)
        clean_space = _sanitize_scene_english(locks.outfit_detail)
        if not clean_space or "consistent spatial layout" in clean_space:
            clean_space = _scene_english_fallback(facts)
        locks.outfit_detail = clean_space
        locks.outfit_form = packs["location"].text
        locks.master_prompt = packs["location"].text
        locks.four_panel_prompt = packs["master_sheet"].text
        locks.view_prompts = _view_map(packs, ("location", "location_reverse", "location_high", "master_sheet"))
        if facts.scene_layout is not None:
            locks.scene_layout = facts.scene_layout.model_copy(deep=True)
        texts = [locks.master_prompt, locks.four_panel_prompt, *locks.view_prompts.values()]
        # 布局缺口的轻缺口规则（与角色 build 同类）：朝向与带方位锚点二者有其一，
        # 反打/俯瞰就仍有可执行的几何断言（对侧机位或逐件左右互换）+ 反镜像约束，
        # 可出图不阻断；两者全缺才保留 needs_facts 阻断，防止纯「换角度」祈使句进付费生图。
        layout = facts.scene_layout
        has_facing = bool(layout and layout.camera_facing)
        has_anchor_pos = bool(layout and any(a.position for a in layout.anchors))
        if has_facing != has_anchor_pos:
            locks.needs_facts = [
                x for x in locks.needs_facts if x not in ("母版主视角朝向", "固定物件方位")
            ]
            if not locks.needs_facts and not locks.issues:
                locks.fact_status = old.fact_status
    elif facts.kind == "prop":
        locks.face = _prop_face(facts, locks.face)
        locks.outfit_detail = _prop_detail(facts)
        locks.outfit_form = packs["prop_form"].text
        locks.master_prompt = packs["prop_form"].text
        locks.four_panel_prompt = packs["master_sheet"].text
        locks.view_prompts = _view_map(packs, ("prop_form", "master_sheet"))
        locks.prop_kind = facts.prop_kind or locks.prop_kind
        texts = [locks.master_prompt, locks.four_panel_prompt, *locks.view_prompts.values()]
    elif facts.kind == "group":
        locks.face = _group_card(facts)
        locks.outfit_form = packs["crowd_uniform"].text
        locks.master_prompt = packs["crowd_uniform"].text
        locks.four_panel_prompt = packs["master_sheet"].text
        locks.view_prompts = _view_map(packs, ("crowd_uniform", "state_view", "master_sheet"))
        texts = [locks.master_prompt, locks.four_panel_prompt, *locks.view_prompts.values()]
    else:
        raise ValueError(f"未知资产类型: {facts.kind}")

    locks.prompt_hash = _sha("\n\n".join(t for t in texts if t))
    locks.updated_at = _now()
    return locks


def _old_prompt_issues(ident: Any, locks: PromptLocks, kind: str = "") -> List[str]:
    kind = kind or ident.kind
    issues: List[str] = []
    fields = {
        "母图": locks.master_prompt,
        "四格/设定板": locks.four_panel_prompt,
        **{f"view:{k}": v for k, v in (locks.view_prompts or {}).items()},
    }
    for label, text in fields.items():
        if not str(text or "").strip():
            issues.append(f"{label} 为空")
            continue
        audit = kernel.audit_prompt(text, kind, label.split(":")[-1])
        issues.extend(f"{label}: {x}" for x in audit)
    if kind == "scene" and re.search(r"\n\s*\|", locks.face or ""):
        issues.append("face 字段塞了整段 Markdown 表格")
    if kind == "group" and not (locks.master_prompt or "").strip():
        issues.append("群像提示词为空")
    if kind == "prop" and re.search(r"唯一识别点：\s*[；;]", locks.outfit_detail or ""):
        issues.append("道具唯一识别点空槽")
    if PLACEHOLDER_RE.search(json.dumps(locks.model_dump(), ensure_ascii=False)):
        issues.append("含 TODO/待补/未替换模板")
    return issues


def suggest_rekind(ident: Any) -> Dict[str, str]:
    """只读审计建议：依据显式结构化字段发现历史错型，绝不改变运行时类型。"""
    locks = ident.prompt_locks
    face = str(getattr(locks, "face", "") or "") if locks else ""
    suggested = ""
    evidence = ""
    if getattr(ident, "group_count", None) is not None or ("① 统一制式：" in face and "⑤ 数量与密度基准：" in face):
        suggested, evidence = "group", "显式群像人数/七字段卡"
    elif locks and getattr(locks, "prop_kind", "") and ident.kind != "prop":
        suggested, evidence = "prop", "显式 prop_kind"
    elif "母版五件事" in face and ident.kind != "scene":
        suggested, evidence = "scene", "显式场景五件事结构"
    if suggested and suggested != ident.kind:
        return {"from_kind": ident.kind, "to_kind": suggested, "evidence": evidence}
    return {}


@dataclass
class AuditRow:
    code: str
    kind: str
    registry_kind: str
    name: str
    missing: List[str]
    issues: List[str]
    duplicate_of: str = ""
    kind_issue: str = ""
    rekind_suggestion: Dict[str, str] = field(default_factory=dict)


def _duplicate_map(registry: Any, facts_list: List[AssetFacts]) -> Dict[str, str]:
    """同名/同别名且同 registry.kind 的记录，标记为重复。"""
    seen: Dict[tuple[str, str], str] = {}
    dup: Dict[str, str] = {}
    for facts in facts_list:
        key = (facts.kind, asset_facts._alias_key(facts.name))
        if key in seen and seen[key] != facts.code:
            dup[facts.code] = seen[key]
        else:
            seen[key] = facts.code
    return dup


def _h3_drift(project: str, facts_list: List[AssetFacts]) -> List[str]:
    issues: List[str] = []
    h3_dir = Path(project) / "h3"
    if not h3_dir.exists():
        return issues
    seen: set[tuple[str, str, str]] = set()

    def add(file: str, name: str, kind: str, detail: str) -> None:
        key = (file, name, kind)
        if key in seen:
            return
        seen.add(key)
        issues.append(detail)

    for md in sorted(h3_dir.glob("*.md")):
        text = _read(md)
        if not text:
            continue
        for facts in facts_list:
            if facts.kind != "character":
                continue
            english = facts.english_lock or ""
            m = re.search(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\b", english)
            name_en = m.group(1) if m else ""
            if not name_en:
                continue
            for line_no, line in enumerate(text.splitlines(), 1):
                if " is " not in line or name_en.split()[0] not in line:
                    continue
                if facts.get("age"):
                    age_match = re.search(r"(\d+)\s*-\s*year-old", line)
                    if age_match and age_match.group(1) != str(facts.get("age")):
                        add(md.name, name_en, "age", f"{md.name}:{line_no} H3 年龄 {age_match.group(1)} ≠ 事实 {facts.get('age')}")
                if "束发" in facts.get("hair", "") and re.search(r"ponytail|long hair", line, re.I):
                    add(md.name, name_en, "hair", f"{md.name}:{line_no} H3 发型与事实「束发」冲突")
                if re.search(r"sword|blade", line, re.I) and "无佩剑" in (facts.get("outfit_accessory", "") + facts.get("costume_accessory", "")):
                    add(md.name, name_en, "sword", f"{md.name}:{line_no} H3 佩剑与事实「无配饰」冲突")
            n = len(re.findall(rf"is\s+[^,，\n]*,\s*{re.escape(facts.name)}", text))
            if n > 1:
                add(md.name, facts.name, "dup", f"{md.name} 角色「{facts.name}」重复占槽 {n} 次")
    return issues


def audit_project(project: str) -> Dict[str, Any]:
    project = _project(project)
    registry = asset_store.load_registry(project, strict=False)
    style_zh, style_en = load_style(project)
    rows: List[AuditRow] = []
    facts_list: List[AssetFacts] = []
    for ident in registry.identities.values():
        if ident.status != "active" or ident.merged_into:
            continue
        facts = asset_facts.resolve_facts(registry, ident, style_zh=style_zh, style_en=style_en)
        facts_list.append(facts)
        old = ident.prompt_locks or PromptLocks()
        issues = list(facts.missing)
        issues.extend(kernel.compile_blockers(old))
        issues.extend(_old_prompt_issues(ident, old, facts.kind))
        suggestion = suggest_rekind(ident)
        if suggestion:
            issues.append(
                f"历史类型建议显式 rekind_identity: {suggestion['from_kind']} → {suggestion['to_kind']}（{suggestion['evidence']}）"
            )
        issues = list(dict.fromkeys(issues))
        rows.append(
            AuditRow(
                code=facts.code,
                kind=facts.kind,
                registry_kind=facts.registry_kind,
                name=facts.name,
                missing=list(facts.missing),
                issues=issues,
                kind_issue="",
                rekind_suggestion=suggestion,
            )
        )
    dup = _duplicate_map(registry, facts_list)
    for row in rows:
        row.duplicate_of = dup.get(row.code, "")
    h3 = _h3_drift(project, facts_list)
    summary = {
        "identities": len(rows),
        "with_missing_facts": sum(1 for r in rows if r.missing),
        "with_prompt_issues": sum(1 for r in rows if r.issues),
        "kind_mismatch": sum(1 for r in rows if r.rekind_suggestion),
        "duplicates": len(dup),
        "h3_drift": len(h3),
    }
    return {
        "project": project,
        "revision": registry.revision,
        "summary": summary,
        "rows": [r.__dict__ for r in rows],
        "h3_drift": h3,
        "generated_at": _now(),
    }


def rebuild_project(project: str, apply: bool = False, profile: str = "generic") -> Dict[str, Any]:
    project = _project(project)
    registry = asset_store.load_registry(project, strict=False)
    style_zh, style_en = load_style(project)
    plans: List[Dict[str, Any]] = []
    patches: List[tuple[Any, PromptLocks]] = []
    for ident in registry.identities.values():
        if ident.status != "active" or ident.merged_into:
            continue
        old = ident.prompt_locks or PromptLocks()
        try:
            facts = asset_facts.resolve_facts(registry, ident, style_zh=style_zh, style_en=style_en)
            packs = kernel.compile_all(facts, profile=profile)
            new = build_locks(facts, packs, old, profile=profile)
        except Exception as exc:
            new = build_failed_locks(old, exc, profile=profile, kind=ident.kind)
        patches.append((ident, new))
        before = len(old.master_prompt or "") + len(old.four_panel_prompt or "") + sum(len(v) for v in (old.view_prompts or {}).values())
        after = len(new.master_prompt or "") + len(new.four_panel_prompt or "") + sum(len(v) for v in (new.view_prompts or {}).values())
        plans.append(
            {
                "code": ident.base_code,
                "kind": facts.kind,
                "registry_kind": facts.registry_kind,
                "name": ident.canonical_name,
                "before_chars": before,
                "after_chars": after,
                "needs_facts": list(new.needs_facts),
                "issues": list(new.issues),
                "compile_status": new.compile_status,
                "compile_error": new.compile_error,
                "master_preview": new.master_prompt[:80],
            }
        )

    result: Dict[str, Any] = {
        "project": project,
        "revision": registry.revision,
        "profile": profile,
        "apply": apply,
        "plans": plans,
        "ok": all(plan["compile_status"] == "success" and not plan["needs_facts"] for plan in plans),
        "applied_revision": None,
    }
    if not apply:
        return result

    ops = [
        UpdateIdentityOp(op="update_identity", entity_id=ident.entity_id, patch={"prompt_locks": new.model_dump()})
        for ident, new in patches
    ]
    if not ops:
        result["applied_revision"] = registry.revision
        return result

    resp = asset_store.mutate(project, registry.revision, ops, actor="ops:prompt-kernel")
    new_reg = asset_store.load_registry(project, strict=True)
    for kind in ("character", "scene", "prop", "group"):
        asset_render.render_prompt_md(project, kind, registry=new_reg, write=True)
    result["applied_revision"] = new_reg.revision
    result["mutation"] = resp.model_dump() if hasattr(resp, "model_dump") else str(resp)

    out_dir = Path(project) / ".tmp"
    out_dir.mkdir(parents=True, exist_ok=True)
    audit_path = out_dir / f"asset-prompt-audit-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    audit_path.write_text(json.dumps(audit_project(project), ensure_ascii=False, indent=2), encoding="utf-8")
    result["audit_path"] = str(audit_path)
    return result


def sync_h3_subjects(project: str, apply: bool = False) -> Dict[str, Any]:
    """把 H3 的 `<Subject N> is X, ...` 主体定义同步为当前英文锁。

    H3 是编译产物，但历史文件可能残留旧身份（17 岁 / 高马尾 / 佩剑）。
    这里只替换 subject_definitions 的定义行，不动镜头描述与声音段。
    """
    project = _project(project)
    registry = asset_store.load_registry(project, strict=False)
    style_zh, style_en = load_style(project)
    by_code: Dict[str, AssetFacts] = {}
    for ident in registry.identities.values():
        by_code[ident.base_code] = asset_facts.resolve_facts(
            registry, ident, style_zh=style_zh, style_en=style_en
        )

    files = sorted((Path(project) / "h3").glob("*.md"))
    plans: List[Dict[str, Any]] = []
    replacements: List[tuple[Path, str]] = []
    for path in files:
        lines = _read(path).splitlines()
        slot: Dict[str, str] = {}
        changed = 0
        new_lines: List[str] = []
        for line in lines:
            m_img = re.match(r"Image\s+(\d+)\s*=\s*([A-Z]{3}-\d{3})(?:\s*\([A-Z]\))?", line)
            if m_img:
                for hit in re.finditer(r"Image\s+(\d+)\s*=\s*([A-Z]{3}-\d{3})", line):
                    slot[hit.group(1)] = hit.group(2)
            m_sub = re.match(r"(<Subject\s+(\d+)>\s+is\s+([A-Z]),\s*)(.*)$", line)
            if m_sub:
                code = slot.get(m_sub.group(2), "")
                facts = by_code.get(code)
                if facts:
                    if facts.kind == "character" and facts.english_lock:
                        body = facts.english_lock
                    elif facts.kind == "scene":
                        body = "The location: " + (
                            facts.extra.get("english_space")
                            or _sanitize_scene_english(facts.get("outfit_detail"))
                            or _scene_english_fallback(facts)
                        )
                    elif facts.kind == "prop":
                        body = "The prop: " + (
                            facts.extra.get("english_shape") or facts.get("outfit_detail") or "a distinct fixed-form prop"
                        )
                    else:
                        body = ""
                    if body:
                        line = m_sub.group(1) + body
                        changed += 1
            new_lines.append(line)
        if changed:
            plans.append({"file": path.name, "replacements": changed})
            replacements.append((path, "\n".join(new_lines).rstrip() + "\n"))

    result = {"project": project, "apply": apply, "files": plans}
    if not apply:
        return result

    backup_dir = Path(project) / ".tmp" / f"h3-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    for path, text in replacements:
        backup = backup_dir / path.name
        backup.write_text(_read(path), encoding="utf-8")
        path.write_text(text, encoding="utf-8")
    result["backup_dir"] = str(backup_dir)
    return result
